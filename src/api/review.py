"""审批 API 的业务逻辑：检测建档、候选缓存、状态计算、目录与重置。

与 FastAPI 路由分离，便于脚本和测试直接调用。

关键约定：
  - prepare_image(image_id) 幂等：prepared_at 已写则直接返回；检出 0 个头也写
  - 自动标注只是 draft：pending 头只写候选与 pred_top1_*，不写 assigned_role
  - 只有确认才写 assigned_role / accepted / human_review 关联
  - approved / pending_review 用 src.db 的派生 SQL，不单独存列
  - 并发：per-image 锁 + 全局 inference_lock；裁图用临时文件原子替换
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

from PIL import Image

from src.api.service import INFERENCE_LOCK, RecognitionService
from src.db import (
    APPROVED_SQL,
    PENDING_REVIEW_SQL,
    connect,
    log,
    now_iso,
    stats,
)

from src.paths import CROPS_DIR, resolve_image_path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CROP_DIR = CROPS_DIR
CROP_DIR.mkdir(parents=True, exist_ok=True)

MIN_BOX_SIDE = 0.01  # 归一化最小边长

MAX_IMAGE_LOCKS = 256
_image_locks: "OrderedDict[int, threading.Lock]" = OrderedDict()
_locks_lock = threading.Lock()
# 与 service.predict_image 使用同一把可重入推理锁（prepare_image 持锁后还会嵌套调用 predict_image）
_inference_lock = INFERENCE_LOCK



def image_lock(image_id: int) -> threading.Lock:
    """按图片加锁；锁表按最近使用淘汰，避免跑久了无限增长。"""
    with _locks_lock:
        lk = _image_locks.get(image_id)
        if lk is None:
            lk = threading.Lock()
            _image_locks[image_id] = lk
        else:
            _image_locks.move_to_end(image_id)
        while len(_image_locks) > MAX_IMAGE_LOCKS:
            for old_id, old_lk in list(_image_locks.items()):
                if not old_lk.locked():
                    del _image_locks[old_id]
                    break
            else:
                break  # 全都在用，暂不淘汰
        return lk


# ---------------------------------------------------------------- 候选

def rank_crop(crop_path: Path, top_k: int = 5) -> list[dict]:
    """对裁图算 Top-K 候选。推理串行，避免 ONNX 并发问题。"""
    if not crop_path.exists():
        return []
    svc = RecognitionService.get()
    try:
        crop_img = Image.open(crop_path).convert("RGB")
        with _inference_lock:
            return svc._rank(svc.encoder.encode_one(crop_img), top_k)
    except Exception:
        return []


def candidates_from_row(row) -> list[dict]:
    """优先读 candidates_json 缓存；缺失则计算并回写。"""
    raw = row["candidates_json"] if "candidates_json" in row.keys() else None
    if raw:
        try:
            return json.loads(raw)
        except Exception:
            pass
    cands = rank_crop(CROP_DIR / row["crop_path"])
    if cands:
        save_candidates(row["id"], cands)
    return cands


def save_candidates(crop_id: int, cands: list[dict]) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE head_crop SET candidates_json=? WHERE id=?",
                     (json.dumps(cands, ensure_ascii=False), crop_id))
        conn.commit()
    finally:
        conn.close()


def crop_bbox_from_image(img: Image.Image, bbox: tuple[float, float, float, float]
                         ) -> Image.Image:
    W, H = img.size
    x, y, w, h = bbox
    x0, y0 = int(x * W), int(y * H)
    x1, y1 = int((x + w) * W), int((y + h) * H)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    return img.crop((x0, y0, x1, y1))


def validate_bbox(x: float, y: float, w: float, h: float) -> None:
    if w < MIN_BOX_SIDE or h < MIN_BOX_SIDE:
        raise ValueError(f"框太小（最小边长 {MIN_BOX_SIDE}）")
    if x < 0 or y < 0 or x + w > 1.0001 or y + h > 1.0001:
        raise ValueError("框超出图片边界")


def atomic_save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    img.save(tmp, format="PNG")
    os.replace(tmp, path)


# ---------------------------------------------------------------- 检测建档

def prepare_image(image_id: int, top_k: int = 5) -> bool:
    """若未检测则检测并建档。幂等、按图加锁。

    Returns: True 表示图片可用（已 prepared 或本次成功），False 表示失败（缺文件/解码错）。
    """
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM image WHERE id=?", (image_id,)).fetchone()
        if not row:
            return False
        if row["prepared_at"] is not None:
            return row["n_heads"] >= 0
    finally:
        conn.close()

    with image_lock(image_id):
        conn = connect()
        try:
            row = conn.execute("SELECT * FROM image WHERE id=?", (image_id,)).fetchone()
            if not row:
                return False
            if row["prepared_at"] is not None:
                return row["n_heads"] >= 0

            p = resolve_image_path(row["abs_path"])
            if not p.exists():
                conn.execute(
                    "UPDATE image SET prepared_at=?, n_heads=-1 WHERE id=?",
                    (now_iso(), image_id))
                log(conn, "prepare_failed", f"image={image_id} missing")
                conn.commit()
                return False

            svc = RecognitionService.get()
            try:
                img = Image.open(p).convert("RGB")
                with _inference_lock:
                    res = svc.predict_image(img, top_k=top_k)
            except Exception as e:
                conn.execute(
                    "UPDATE image SET prepared_at=?, n_heads=-1 WHERE id=?",
                    (now_iso(), image_id))
                log(conn, "prepare_failed", f"image={image_id} {type(e).__name__}")
                conn.commit()
                return False

            W, H = res["width"], res["height"]
            for h in res["heads"]:
                fn = f"img{image_id:05d}_h{h.head_index}.png"
                if h.crop is not None:
                    atomic_save(h.crop, CROP_DIR / fn)
                x, y, w, hh = h.bbox
                top1 = h.candidates[0] if h.candidates else None
                conn.execute(
                    "INSERT INTO head_crop(image_id, head_index, bbox_x, bbox_y, bbox_w,"
                    " bbox_h, crop_path, detector, area_ratio, review_status,"
                    " pred_top1_role_id, pred_top1_similarity, candidates_json,"
                    " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (image_id, h.head_index, x, y, w, hh, fn, "auto", h.area_ratio,
                     "pending",
                     top1["role_id"] if top1 else None,
                     top1["score_raw"] if top1 else None,
                     json.dumps(h.candidates, ensure_ascii=False),
                     now_iso()))
            conn.execute(
                "UPDATE image SET prepared_at=?, n_heads=?, width=?, height=? WHERE id=?",
                (now_iso(), res["n_heads"], W, H, image_id))
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


# ---------------------------------------------------------------- 组装返回

def build_payload(image_id: int, top_k: int = 5) -> dict:
    """组装审批页所需的整图 payload。会先 prepare（幂等）。"""
    ok = prepare_image(image_id, top_k=top_k)
    conn = connect()
    try:
        img_row = conn.execute("SELECT * FROM image WHERE id=?", (image_id,)).fetchone()
        if not img_row:
            return {"error": "图片不存在", "image_id": image_id}
        if not ok:
            return {"error": "图片无法读取", "image_id": image_id,
                    "file_name": img_row["file_name"]}

        # 原标注角色只取迁移进来的原始标注（1999 接口 role_ids / 本地文件命名 / vendor-r1999-wp）；
        # 审批产生的 human_review 是本次复核结果，不算原标注。
        role_rows = conn.execute(
            "SELECT role_id, role_name FROM image_role WHERE image_id=?"
            " AND source='label_migrated'",
            (image_id,)).fetchall()
        crop_rows = conn.execute(
            "SELECT * FROM head_crop WHERE image_id=? ORDER BY "
            "CASE WHEN head_index IS NULL THEN 1 ELSE 0 END, head_index, id",
            (image_id,)).fetchall()

        heads = []
        for c in crop_rows:
            cands = candidates_from_row(c)
            pred = cands[0] if cands else None
            heads.append({
                "crop_id": c["id"],
                "head_index": c["head_index"],
                "detector": c["detector"] or "auto",
                "bbox": [c["bbox_x"], c["bbox_y"], c["bbox_w"], c["bbox_h"]],
                "area_ratio": c["area_ratio"],
                "review_status": c["review_status"],
                "assigned_role_id": c["assigned_role_id"],
                "assigned_role_name": c["assigned_role_name"],
                "predicted_role": (
                    {"role_id": pred["role_id"], "role_name": pred["role_name"]}
                    if pred else None),
                "note": c["note"],
                "confidence": c["confidence"],
                "non_training": bool(c["non_training"]),
                "crop_url": f"/crops/{c['crop_path']}",
                "candidates": cands,
            })

        approved = conn.execute(
            f"SELECT {APPROVED_SQL} FROM image i WHERE i.id=?", (image_id,)).fetchone()[0]
        return {
            "done": False,
            "image_id": image_id,
            "image_url": f"/image/{image_id}",
            "file_name": img_row["file_name"],
            "source": img_row["source"],
            "category": img_row["category"],
            "width": img_row["width"],
            "height": img_row["height"],
            "n_heads": len(heads),
            "prepared": img_row["prepared_at"] is not None,
            "approved": bool(approved),
            "deferred": bool(img_row["deferred"]),
            "flagged": bool(img_row["flagged"]),
            "heads": heads,
            "declared_roles": [{"role_id": r["role_id"], "role_name": r["role_name"]}
                               for r in role_rows],
        }
    finally:
        conn.close()


# ---------------------------------------------------------------- 目录

def directory(conn=None) -> dict:
    """全部图片的紧凑列表 + 统计。一次查询完成。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        rows = conn.execute(f"""
            SELECT i.id, i.file_name, i.source, i.category, i.prepared_at,
                   i.deferred, i.flagged, i.n_heads,
                   {APPROVED_SQL} AS approved,
                   {PENDING_REVIEW_SQL} AS pending_review,
                   (SELECT COUNT(*) FROM head_crop h WHERE h.image_id=i.id) AS n_crops,
                   (SELECT COUNT(*) FROM head_crop h WHERE h.image_id=i.id
                     AND h.review_status='pending') AS n_pending,
                   (SELECT COUNT(*) FROM head_crop h WHERE h.image_id=i.id
                     AND h.review_status='accepted') AS n_accepted,
                   (SELECT COUNT(*) FROM head_crop h WHERE h.image_id=i.id
                     AND h.review_status='deleted') AS n_deleted
            FROM image i ORDER BY i.id
        """).fetchall()
        items = [{
            "id": r["id"],
            "file_name": r["file_name"],
            "source": r["source"],
            "category": r["category"],
            "prepared": r["prepared_at"] is not None,
            "failed": (r["n_heads"] is not None and r["n_heads"] < 0),
            "approved": bool(r["approved"]),
            "pending_review": bool(r["pending_review"]),
            "deferred": bool(r["deferred"]),
            "flagged": bool(r["flagged"]),
            "n_heads": r["n_heads"],
            "n_pending": r["n_pending"],
            "n_accepted": r["n_accepted"],
            "n_deleted": r["n_deleted"],
        } for r in rows]
        return {"total": len(items), "items": items, "stats": stats(conn)}
    finally:
        if own:
            conn.close()


# ---------------------------------------------------------------- 动作

def reset_image(image_id: int) -> tuple[bool, str]:
    """重置整张图的所有审批标记、备注与状态；保留迁移标注与检测几何。"""
    conn = connect()
    try:
        row = conn.execute("SELECT id FROM image WHERE id=?", (image_id,)).fetchone()
        if not row:
            return False, "图片不存在"
        conn.execute(
            "UPDATE head_crop SET review_status='pending', assigned_role_id=NULL,"
            " assigned_role_name=NULL, confidence=NULL, note=NULL, reviewed_at=NULL,"
            " non_training=0 WHERE image_id=?", (image_id,))
        conn.execute("UPDATE image SET deferred=0, flagged=0 WHERE id=?", (image_id,))
        conn.execute(
            "DELETE FROM image_role WHERE image_id=? AND source='human_review'",
            (image_id,))
        # 重置后若没有任何头，图片回到未审批（prepared 但无裁图 → pending_review 派生为真？
        # 注意：无头的已 prepared 图按 APPROVED_SQL 会算已审批。
        # 重置无头图需要显式让它回到待审，这里把 prepared_at 置回 NULL 以便重新检测。
        n_crops = conn.execute(
            "SELECT COUNT(*) FROM head_crop WHERE image_id=?", (image_id,)).fetchone()[0]
        if n_crops == 0:
            conn.execute("UPDATE image SET prepared_at=NULL, n_heads=0 WHERE id=?",
                         (image_id,))
        log(conn, "image_reset", f"image={image_id}")
        conn.commit()
        return True, ""
    finally:
        conn.close()


def set_head_non_training(crop_id: int, non_training: bool) -> tuple[bool, str]:
    """立即切换已有头框的「非训练数据」标记（不改审批状态，不走暂存提交）。"""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT review_status FROM head_crop WHERE id=?", (crop_id,)).fetchone()
        if not row:
            return False, "裁图不存在"
        if row["review_status"] == "deleted":
            return False, "已删除的框不能修改非训练标记"
        conn.execute("UPDATE head_crop SET non_training=? WHERE id=?",
                     (1 if non_training else 0, crop_id))
        log(conn, "head_non_training", f"crop={crop_id} non_training={int(non_training)}")
        conn.commit()
        return True, ""
    finally:
        conn.close()


def set_flags(image_id: int, deferred: bool | None, flagged: bool | None) -> bool:
    conn = connect()
    try:
        row = conn.execute("SELECT deferred, flagged FROM image WHERE id=?",
                           (image_id,)).fetchone()
        if not row:
            return False
        d = int(deferred) if deferred is not None else row["deferred"]
        f = int(flagged) if flagged is not None else row["flagged"]
        conn.execute("UPDATE image SET deferred=?, flagged=? WHERE id=?",
                     (d, f, image_id))
        log(conn, "image_flags", f"image={image_id} deferred={d} flagged={f}")
        conn.commit()
        return True
    finally:
        conn.close()


def has_review_data(conn, image_id: int) -> bool:
    """该图是否存在任何审批数据（用于重置按钮置灰判断）。"""
    r = conn.execute(
        "SELECT COUNT(*) FROM head_crop WHERE image_id=? AND ("
        " review_status IN ('accepted','deleted') OR note IS NOT NULL"
        " OR assigned_role_id IS NOT NULL)", (image_id,)).fetchone()[0]
    if r:
        return True
    r2 = conn.execute(
        "SELECT COUNT(*) FROM image_role WHERE image_id=? AND source='human_review'",
        (image_id,)).fetchone()[0]
    if r2:
        return True
    r3 = conn.execute(
        "SELECT COUNT(*) FROM image WHERE id=? AND (deferred=1 OR flagged=1)",
        (image_id,)).fetchone()[0]
    return bool(r3)


# ---------------------------------------------------------------- 批量提交

def _commit_bbox(raw) -> tuple[float, float, float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError("bbox 必须是 [x, y, w, h]")
    vals = tuple(float(v) for v in raw)
    validate_bbox(*vals)
    return vals


def commit_image_edits(image_id: int, edits: list[dict], top_k: int = 5) -> None:
    """一次性提交整张图的暂存审批结果：全部成功或全部失败。

    edits 每项：
      - 已有头：crop_id + status('accepted'|'deleted')；accepted 可带
        role_id / role_name / note / bbox（改框）
      - 新头（手动框选）：client_id + status='accepted' + role_id/role_name + bbox

    提交后图片仍有未处理的头（非 accepted/deleted）则整体拒绝；
    「已审批」由 src.db 的派生 SQL 自然得到，不单独写列。
    """
    if not edits:
        return

    with image_lock(image_id):
        conn = connect()
        try:
            img_row = conn.execute("SELECT * FROM image WHERE id=?", (image_id,)).fetchone()
            if not img_row:
                raise ValueError("图片不存在")
            if img_row["n_heads"] is None or img_row["n_heads"] < 0:
                raise ValueError("图片无法读取")
            rows = conn.execute(
                "SELECT * FROM head_crop WHERE image_id=? ORDER BY id", (image_id,)).fetchall()
            by_id = {int(r["id"]): r for r in rows}

            # ---- 1. 只校验，不写库/不写文件
            seen_crop: set[int] = set()
            seen_client: set[str] = set()
            ops: list[dict] = []
            for raw in edits:
                status = raw.get("status")
                if status not in ("accepted", "deleted"):
                    raise ValueError("status 只能是 accepted 或 deleted")
                cid = raw.get("crop_id")
                if cid is not None:
                    cid = int(cid)
                    if cid in seen_crop:
                        raise ValueError(f"重复提交裁图 {cid}")
                    seen_crop.add(cid)
                    if cid not in by_id:
                        raise ValueError(f"裁图 {cid} 不属于图片 {image_id}")
                    role_id = raw.get("role_id")
                    role_name = raw.get("role_name") or ""
                    bbox_raw = raw.get("bbox")
                    bbox = None
                    if status == "accepted":
                        if role_id is None:
                            raise ValueError(f"裁图 {cid} 缺少角色")
                        if bbox_raw is not None:
                            bbox = _commit_bbox(bbox_raw)
                        note = raw.get("note")
                    else:
                        if bbox_raw is not None:
                            raise ValueError(f"裁图 {cid} 已删除，不能同时修改框位置")
                        note = None
                    row = by_id[cid]
                    if status == "accepted":
                        if raw.get("non_training") is not None:
                            non_training = bool(raw["non_training"])
                        else:
                            non_training = bool(row["non_training"])
                    else:
                        non_training = False
                    ops.append({
                        "kind": "existing", "crop_id": cid, "status": status,
                        "role_id": int(role_id) if role_id is not None else None,
                        "role_name": role_name, "note": note, "bbox": bbox,
                        "non_training": non_training,
                        "row": row,
                    })
                else:
                    client_id = (raw.get("client_id") or "").strip()
                    if not client_id:
                        raise ValueError("新框缺少 client_id")
                    if client_id in seen_client:
                        raise ValueError(f"重复提交新框 {client_id}")
                    seen_client.add(client_id)
                    if status != "accepted":
                        raise ValueError("新添加的框必须已选择角色才能提交")
                    role_id = raw.get("role_id")
                    if role_id is None:
                        raise ValueError(f"新框 {client_id} 缺少角色")
                    bbox = _commit_bbox(raw.get("bbox"))
                    ops.append({
                        "kind": "new", "client_id": client_id, "status": "accepted",
                        "role_id": int(role_id), "role_name": raw.get("role_name") or "",
                        "note": raw.get("note"), "bbox": bbox,
                        "non_training": bool(raw.get("non_training") or False),
                    })

            # ---- 2. 提交后整张图不能残留待审头
            final_status = {int(r["id"]): r["review_status"] for r in rows}
            for op in ops:
                if op["kind"] == "existing":
                    final_status[op["crop_id"]] = op["status"]
            pending = sum(1 for s in final_status.values() if s not in ("accepted", "deleted"))
            if pending:
                raise ValueError(f"还有 {pending} 个待审头，请先确认或删除")

            # ---- 3. 应用（写裁图 + 写库，异常回滚）
            abs_path = resolve_image_path(img_row["abs_path"])
            img = None
            for op in ops:
                if op["kind"] == "new" or (op["status"] == "accepted" and op["bbox"]):
                    if img is None:
                        if not abs_path.exists():
                            raise ValueError(f"文件缺失: {abs_path}")
                        img = Image.open(abs_path).convert("RGB")

                if op["kind"] == "new":
                    x, y, w, h = op["bbox"]
                    crop_img = crop_bbox_from_image(img, op["bbox"])
                    fn = f"img{image_id:05d}_manual_{uuid.uuid4().hex[:8]}.png"
                    atomic_save(crop_img, CROP_DIR / fn)
                    cands = rank_crop(CROP_DIR / fn, top_k=top_k)
                    top1 = cands[0] if cands else None
                    now = now_iso()
                    conn.execute(
                        "INSERT INTO head_crop(image_id, head_index, bbox_x, bbox_y,"
                        " bbox_w, bbox_h, crop_path, detector, area_ratio, review_status,"
                        " assigned_role_id, assigned_role_name, confidence,"
                        " pred_top1_role_id, pred_top1_similarity, candidates_json,"
                        " non_training, note, reviewed_at, created_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (image_id, None, x, y, w, h, fn, "manual", w * h, "accepted",
                         op["role_id"], op["role_name"] or None, None,
                         top1["role_id"] if top1 else None,
                         top1["score_raw"] if top1 else None,
                         json.dumps(cands, ensure_ascii=False) if cands else None,
                         int(op["non_training"]),
                         op["note"], now, now))
                    conn.execute(
                        "UPDATE image SET prepared_at=COALESCE(prepared_at, ?) WHERE id=?",
                        (now, image_id))
                    continue

                row = op["row"]
                cid = op["crop_id"]
                if op["status"] == "deleted":
                    conn.execute(
                        "UPDATE head_crop SET review_status='deleted', assigned_role_id=NULL,"
                        " assigned_role_name=NULL, confidence=NULL, non_training=0,"
                        " reviewed_at=? WHERE id=?",
                        (now_iso(), cid))
                    continue

                if op["bbox"]:
                    x, y, w, h = op["bbox"]
                    crop_img = crop_bbox_from_image(img, op["bbox"])
                    crop_path = CROP_DIR / row["crop_path"]
                    atomic_save(crop_img, crop_path)
                    cands = rank_crop(crop_path, top_k=top_k)
                    top1 = cands[0] if cands else None
                    conn.execute(
                        "UPDATE head_crop SET bbox_x=?, bbox_y=?, bbox_w=?, bbox_h=?,"
                        " area_ratio=?, candidates_json=?, pred_top1_role_id=?,"
                        " pred_top1_similarity=?, review_status='accepted',"
                        " assigned_role_id=?, assigned_role_name=?,"
                        " confidence=COALESCE(?, confidence), non_training=?, note=?,"
                        " reviewed_at=? WHERE id=?",
                        (x, y, w, h, w * h,
                         json.dumps(cands, ensure_ascii=False) if cands else None,
                         top1["role_id"] if top1 else None,
                         top1["score_raw"] if top1 else None,
                         op["role_id"], op["role_name"] or None,
                         None, int(op["non_training"]), op["note"], now_iso(), cid))
                else:
                    conn.execute(
                        "UPDATE head_crop SET review_status='accepted', assigned_role_id=?,"
                        " assigned_role_name=?, confidence=COALESCE(?, confidence),"
                        " non_training=?, note=?, reviewed_at=? WHERE id=?",
                        (op["role_id"], op["role_name"] or None, None,
                         int(op["non_training"]), op["note"], now_iso(), cid))

            # ---- 4. 整图 human_review 关联按最终 accepted 头重算
            conn.execute(
                "DELETE FROM image_role WHERE image_id=? AND source='human_review'",
                (image_id,))
            role_rows = conn.execute(
                "SELECT assigned_role_id AS rid, assigned_role_name AS rname FROM head_crop"
                " WHERE image_id=? AND review_status='accepted' AND assigned_role_id IS NOT NULL"
                " ORDER BY id", (image_id,)).fetchall()
            seen_roles: set[int] = set()
            for rr in role_rows:
                rid = int(rr["rid"])
                if rid in seen_roles:
                    continue
                seen_roles.add(rid)
                conn.execute(
                    "INSERT OR IGNORE INTO image_role(image_id, role_id, role_name, source)"
                    " VALUES (?,?,?,?)",
                    (image_id, rid, rr["rname"] or "", "human_review"))
            log(conn, "review_commit", f"image={image_id} edits={len(ops)}")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
