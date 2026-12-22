"""FastAPI 应用：识别 API + 审批 API + 静态页面。

启动：
  python scripts/run_api.py
  → http://127.0.0.1:8000/

审批语义（v2）：
  - 图片级：待定(deferred) / 标记(flagged) / 重置(reset) 作用于整张图
  - 头部级：确认(角色+可选框位置) / 删除框选 作用于选中的头
  - 自动推荐只是 draft；只有 /api/review/confirm 成功才写 accepted 与 human_review

只监听本机，不做鉴权（按方案约定）。
"""

from __future__ import annotations

import io
import json
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from typing import List, Optional

from src.api import review as rv
from src.api.prefetch import get_worker
from src.api.review import (
    CROP_DIR,
    MIN_BOX_SIDE,
    atomic_save,
    build_payload,
    commit_image_edits,
    crop_bbox_from_image,
    image_lock,
    rank_crop,
    validate_bbox,
)
from src.api.service import RecognitionService
from src.paths import resolve_image_path
from src.roles_sync import sync_roles
from src.db import (
    connect,
    init_db,
    log,
    next_pending_review_ids,
    now_iso,
    prev_pending_review_id,
    prev_image_id,
    first_pending_review_id,
    stats,
)

WEB_DIR = PROJECT_ROOT / "web" / "dist"

app = FastAPI(title="重返未来：1999 角色识别与复核工作台", version="0.2.0")

# 启动时初始化数据库并拉起预取线程
init_db().close()
get_worker().start()


# ---------------------------------------------------------------- 基础

@app.get("/api/health")
def health():
    try:
        conn = connect()
        s = stats(conn)
        conn.close()
        db_ok = True
    except Exception as e:
        s = {"error": str(e)}
        db_ok = False

    svc = RecognitionService.get()
    return {
        "status": "ok" if db_ok else "degraded",
        "db_ok": db_ok,
        "model": svc.index.meta.model,
        "encoder": svc.index.meta.encoder,
        "crop_mode": svc.index.meta.crop_mode,
        "index_vectors": int(svc.index.vectors.shape[0]),
        "index_roles": len(svc.index.role_counts()),
        "judge_source": svc.judge_source,
        "judge_vectors": svc.review_knn.n_vectors if svc.review_knn else 0,
        "judge_roles": len(svc.review_knn.roles) if svc.review_knn else 0,
        "threshold": svc.threshold,
        "score_type": svc.score_type,
        "roles_source": "sqlite",
        "roles_total": len(svc.roles()),
        "db": s,
    }


@app.get("/api/roles")
def list_roles(q: str = Query("", description="搜索关键词，匹配名称/阵营/种族")):
    svc = RecognitionService.get()
    roles = svc.roles()
    if q:
        ql = q.strip().lower()
        roles = [r for r in roles
                 if ql in r["name"].lower() or ql in (r["camp"] or "").lower()
                 or ql in (r["race"] or "").lower()
                 or ql in (r.get("tags") or "").lower()]
    return {"total": len(roles), "roles": roles}


@app.post("/api/roles/refresh")
def refresh_roles():
    """手动从上游 1999 服务拉取最新角色，写库后立即刷新内存缓存。"""
    svc = RecognitionService.get()
    try:
        res = sync_roles(timeout=10)
    except Exception as e:
        raise HTTPException(502, f"角色同步失败：{e}")
    roles = svc.roles(force=True)
    return {"ok": True, "upstream": res["upstream"], "valid": res["valid"],
            "total": len(roles)}


# ---------------------------------------------------------------- 识别（单张上传）

@app.post("/api/predict")
def predict(file: UploadFile | None = File(None),
            image_id: int | None = Form(None),
            top_k: int = Form(5),
            save_crops: bool = Form(True)):
    """对上传图片或库内图片做识别，返回每个头的候选。

    定义为同步函数：FastAPI 会放进线程池执行，推理期间不阻塞事件循环
    （复核页、打分页、/api/health 仍可响应）。推理串行由 predict_image 内部锁保证。
    """
    svc = RecognitionService.get()

    if file is not None:
        raw = file.file.read()
        try:
            img = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception:
            raise HTTPException(400, "无法解析图片")
        src_name = file.filename or "upload"
    elif image_id is not None:
        conn = connect()
        row = conn.execute("SELECT abs_path, file_name FROM image WHERE id=?",
                           (image_id,)).fetchone()
        conn.close()
        if not row:
            raise HTTPException(404, f"图片 {image_id} 不存在")
        p = resolve_image_path(row["abs_path"])
        if not p.exists():
            raise HTTPException(404, f"文件缺失: {p}")
        img = Image.open(p).convert("RGB")
        src_name = row["file_name"]
    else:
        raise HTTPException(400, "需要 file 或 image_id")

    result = svc.predict_image(img, top_k=top_k)

    heads_out = []
    for h in result["heads"]:
        crop_url = None
        if save_crops and h.crop is not None:
            fn = f"tmp_{uuid.uuid4().hex[:12]}_h{h.head_index}.png"
            h.crop.save(CROP_DIR / fn)
            crop_url = f"/crops/{fn}"
        heads_out.append(h.to_dict(crop_url))

    return {
        "image": src_name,
        "width": result["width"],
        "height": result["height"],
        "n_heads": result["n_heads"],
        "crop_mode": result["crop_mode"],
        "threshold": result["threshold"],
        "score_type": result["score_type"],
        "whole_candidates": result["whole_candidates"],
        "heads": heads_out,
    }


# ---------------------------------------------------------------- 审批：目录与队列

def _after_change(image_id: int, warm: bool = False) -> dict:
    """动作完成后返回最新 payload + 统计；可选触发预取。"""
    payload = build_payload(image_id)
    if warm:
        get_worker().enqueue_after(image_id)
    conn = connect()
    try:
        payload["stats"] = stats(conn)
    finally:
        conn.close()
    return payload


@app.get("/api/review/directory")
def review_directory():
    """全部图片的紧凑目录 + 图片级/头部级统计。"""
    return rv.directory()


@app.get("/api/review/next")
def review_next(after_image_id: int | None = None):
    """下一张待审图片。无参数=从第一张未审批图开始；after=其后第一张。"""
    conn = connect()
    try:
        if after_image_id is None:
            target = first_pending_review_id(conn)
        else:
            ids = next_pending_review_ids(conn, after_image_id, limit=1)
            target = ids[0] if ids else None
    finally:
        conn.close()

    if target is None:
        conn = connect()
        s = stats(conn)
        conn.close()
        return {"done": True, "message": "没有待审图片了", "stats": s}

    payload = build_payload(target)
    if payload.get("error"):
        return payload
    # 加载当前图后预热其后的八张
    get_worker().enqueue_after(target)
    conn = connect()
    try:
        payload["stats"] = stats(conn)
    finally:
        conn.close()
    return payload


@app.get("/api/review/prev")
def review_prev(before_image_id: int | None = None, mode: str = "dir"):
    """上一张图片（默认按目录顺序，不限审批状态；mode=pending 回到旧的待审语义）。"""
    if before_image_id is None:
        raise HTTPException(400, "需要 before_image_id")
    if mode not in ("dir", "pending"):
        raise HTTPException(400, "mode 只能是 dir 或 pending")
    conn = connect()
    try:
        target = (prev_pending_review_id(conn, before_image_id)
                  if mode == "pending" else prev_image_id(conn, before_image_id))
    finally:
        conn.close()
    if target is None:
        return {"done": True, "message": "已经是第一张了"}
    payload = build_payload(target)
    if payload.get("error"):
        return payload
    get_worker().enqueue_after(target)
    return payload


@app.get("/api/review/image/{image_id}")
def review_image(image_id: int, warm_next: int = 0):
    """按 id 打开任意图片。warm_next=1 时才触发预热（避免后台链路递归）。"""
    payload = build_payload(image_id)
    if payload.get("error"):
        raise HTTPException(404, payload["error"])
    if warm_next:
        get_worker().enqueue_after(image_id)
    conn = connect()
    try:
        payload["stats"] = stats(conn)
    finally:
        conn.close()
    return payload


# ---------------------------------------------------------------- 审批：头级动作

class CommitHeadIn(BaseModel):
    """单条暂存的头部修改：已有头给 crop_id，新头给 client_id + bbox。"""
    crop_id: Optional[int] = None
    client_id: Optional[str] = None
    status: str
    role_id: Optional[int] = None
    role_name: Optional[str] = None
    note: Optional[str] = None
    bbox: Optional[List[float]] = None
    non_training: Optional[bool] = None


class ReviewCommitIn(BaseModel):
    image_id: int
    heads: List[CommitHeadIn] = Field(default_factory=list)


@app.post("/api/review/commit")
def review_commit(body: ReviewCommitIn = Body(...)):
    """一次性提交整张图暂存的头部修改（全部成功或全部失败）。

    - 提交后仍有 pending 头 → 400，不写库
    - 全部头变为 accepted/deleted 后图片自然变为「已审批」（派生 SQL）
    """
    if not body.heads:
        raise HTTPException(400, "没有需要提交的修改")
    try:
        commit_image_edits(body.image_id, [h.dict() for h in body.heads])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _after_change(body.image_id)


@app.post("/api/review/confirm")
def review_confirm(crop_id: int = Form(...),
                   role_id: int = Form(...),
                   role_name: str = Form(""),
                   bbox_x: float | None = Form(None),
                   bbox_y: float | None = Form(None),
                   bbox_w: float | None = Form(None),
                   bbox_h: float | None = Form(None),
                   note: str | None = Form(None),
                   confidence: str | None = Form(None)):
    """确认选中的头：写入角色（必需），可选同时提交修改后的框位置。

    框坐标若提交，则校验、从原图重新裁剪、覆盖裁图并重算候选。
    这是唯一会写 accepted / human_review 的入口（除手动框选创建 pending 外）。
    """
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM head_crop WHERE id=?", (crop_id,)).fetchone()
        if not row:
            raise HTTPException(404, f"裁图 {crop_id} 不存在")
        img_row = conn.execute("SELECT * FROM image WHERE id=?",
                               (row["image_id"],)).fetchone()
        image_id = row["image_id"]
    finally:
        conn.close()

    has_bbox = any(v is not None for v in (bbox_x, bbox_y, bbox_w, bbox_h))
    if has_bbox and not all(v is not None for v in (bbox_x, bbox_y, bbox_w, bbox_h)):
        raise HTTPException(400, "修改位置需要同时提供 bbox_x/y/w/h")

    new_bbox = None
    if has_bbox:
        try:
            validate_bbox(float(bbox_x), float(bbox_y), float(bbox_w), float(bbox_h))
        except ValueError as e:
            raise HTTPException(400, str(e))
        new_bbox = (float(bbox_x), float(bbox_y), float(bbox_w), float(bbox_h))

    with image_lock(image_id):
        conn = connect()
        try:
            # 锁内重新读取：避免并发下用的是过期行
            row = conn.execute("SELECT * FROM head_crop WHERE id=?", (crop_id,)).fetchone()
            if not row:
                raise HTTPException(404, f"裁图 {crop_id} 不存在")
            img_row = conn.execute("SELECT abs_path FROM image WHERE id=?",
                                   (image_id,)).fetchone()
            p = resolve_image_path(img_row["abs_path"]) if img_row else None
            if p is None or not p.exists():
                raise HTTPException(404, f"文件缺失: {p}")

            img = Image.open(p).convert("RGB")
            if new_bbox:
                crop_img = crop_bbox_from_image(img, new_bbox)
                atomic_save(crop_img, CROP_DIR / row["crop_path"])
                cands = rank_crop(CROP_DIR / row["crop_path"])
            else:
                cands = rv.candidates_from_row(row)

            top1 = cands[0] if cands else None

            if new_bbox:
                conn.execute(
                    "UPDATE head_crop SET bbox_x=?, bbox_y=?, bbox_w=?, bbox_h=?,"
                    " area_ratio=?, candidates_json=?, pred_top1_role_id=?,"
                    " pred_top1_similarity=?, review_status='accepted',"
                    " assigned_role_id=?, assigned_role_name=?, confidence=?,"
                    " note=?, reviewed_at=? WHERE id=?",
                    (new_bbox[0], new_bbox[1], new_bbox[2], new_bbox[3],
                     new_bbox[2] * new_bbox[3],
                     json.dumps(cands, ensure_ascii=False) if cands else None,
                     top1["role_id"] if top1 else None,
                     top1["score_raw"] if top1 else None,
                     role_id, role_name or None, confidence, note, now_iso(), crop_id))
            else:
                conn.execute(
                    "UPDATE head_crop SET review_status='accepted', assigned_role_id=?,"
                    " assigned_role_name=?, confidence=COALESCE(?, confidence),"
                    " note=COALESCE(?, note), reviewed_at = ? WHERE id=?",
                    (role_id, role_name or None, confidence, note, now_iso(), crop_id))
            conn.execute(
                "INSERT OR IGNORE INTO image_role(image_id, role_id, role_name, source)"
                " VALUES (?,?,?,?)",
                (image_id, role_id, role_name or "", "human_review"))
            log(conn, "review_confirm",
                f"crop={crop_id} role={role_id} moved={bool(new_bbox)}")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return _after_change(image_id)


@app.post("/api/review/delete-box")
def review_delete_box(crop_id: int = Form(...)):
    """软删除选中的头。框从画布与训练导出中消失；行与裁图保留可追溯。"""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM head_crop WHERE id=?", (crop_id,)).fetchone()
        if not row:
            raise HTTPException(404, f"裁图 {crop_id} 不存在")
        image_id = row["image_id"]
        prev_role = row["assigned_role_id"]

        conn.execute(
            "UPDATE head_crop SET review_status='deleted', assigned_role_id=NULL,"
            " assigned_role_name=NULL, confidence=NULL, non_training=0, reviewed_at=?"
            " WHERE id=?",
            (now_iso(), crop_id))

        if prev_role is not None:
            remain = conn.execute(
                "SELECT COUNT(*) FROM head_crop WHERE image_id=? AND assigned_role_id=?"
                " AND review_status='accepted' AND id<>?",
                (image_id, prev_role, crop_id)).fetchone()[0]
            if remain == 0:
                conn.execute(
                    "DELETE FROM image_role WHERE image_id=? AND role_id=?"
                    " AND source='human_review'", (image_id, prev_role))
        log(conn, "review_delete_box", f"crop={crop_id}")
        conn.commit()
    finally:
        conn.close()
    return _after_change(image_id)


@app.post("/api/manual-box")
def manual_box(image_id: int = Form(...),
               bbox_x: float = Form(...), bbox_y: float = Form(...),
               bbox_w: float = Form(...), bbox_h: float = Form(...),
               role_id: int | None = Form(None),
               role_name: str | None = Form(None),
               note: str | None = Form(None)):
    """手动框选漏检的头部：创建 pending 手动头并立刻算候选。

    不再强制先选角色；拖框后由右侧选角色再「确认」才落库。
    """
    conn = connect()
    try:
        row = conn.execute("SELECT abs_path FROM image WHERE id=?",
                           (image_id,)).fetchone()
        if not row:
            raise HTTPException(404, "图片不存在")
        p = resolve_image_path(row["abs_path"])
        if not p.exists():
            raise HTTPException(404, f"文件缺失: {p}")
    finally:
        conn.close()

    try:
        validate_bbox(bbox_x, bbox_y, bbox_w, bbox_h)
    except ValueError as e:
        raise HTTPException(400, str(e))

    img = Image.open(p).convert("RGB")
    crop = crop_bbox_from_image(img, (bbox_x, bbox_y, bbox_w, bbox_h))
    fn = f"img{image_id:05d}_manual_{uuid.uuid4().hex[:8]}.png"
    atomic_save(crop, CROP_DIR / fn)
    cands = rank_crop(CROP_DIR / fn)
    top1 = cands[0] if cands else None

    with image_lock(image_id):
        conn = connect()
        try:
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO head_crop(image_id, head_index, bbox_x, bbox_y, bbox_w,"
                " bbox_h, crop_path, detector, area_ratio, review_status,"
                " assigned_role_id, assigned_role_name, confidence, pred_top1_role_id,"
                " pred_top1_similarity, candidates_json, note, reviewed_at, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (image_id, None, bbox_x, bbox_y, bbox_w, bbox_h, fn, "manual",
                 bbox_w * bbox_h, "pending", None, None, None,
                 top1["role_id"] if top1 else None,
                 top1["score_raw"] if top1 else None,
                 json.dumps(cands, ensure_ascii=False) if cands else None,
                 note, None, now))
            crop_id = cur.lastrowid
            # 手动加框说明此前可能判错（如 0 头已 approved），确保图片回到未审批
            conn.execute(
                "UPDATE image SET prepared_at=COALESCE(prepared_at, ?) WHERE id=?",
                (now, image_id))
            log(conn, "manual_box", f"image={image_id} crop={crop_id}")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    payload = _after_change(image_id)
    payload["new_crop_id"] = crop_id
    return payload


# ---------------------------------------------------------------- 审批：图片级动作

@app.post("/api/review/image-flags")
def review_image_flags(image_id: int = Form(...),
                       deferred: int | None = Form(None),
                       flagged: int | None = Form(None)):
    """切换图片的待定 / 标记。两个标记互相独立，可与已审批并存。"""
    if deferred is None and flagged is None:
        raise HTTPException(400, "需要 deferred 或 flagged")
    d = None if deferred is None else bool(deferred)
    f = None if flagged is None else bool(flagged)
    if not rv.set_flags(image_id, d, f):
        raise HTTPException(404, "图片不存在")
    return _after_change(image_id)


@app.post("/api/review/head-non-training")
def review_head_non_training(crop_id: int = Form(...), non_training: int = Form(...)):
    """立即切换某个已入库头框的「非训练数据」标记，返回整图最新 payload。"""
    conn = connect()
    row = conn.execute("SELECT image_id FROM head_crop WHERE id=?", (crop_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, f"裁图 {crop_id} 不存在")
    ok, why = rv.set_head_non_training(crop_id, bool(non_training))
    if not ok:
        raise HTTPException(400, why)
    return _after_change(row["image_id"])


@app.post("/api/review/reset")
def review_reset(image_id: int = Form(...)):
    """重置整张图：清空该图所有审批结果、备注、待定/标记，回到未审批。

    保留迁移标注（label_migrated）、检测框几何、裁图文件与 prepared_at。
    """
    ok, why = rv.reset_image(image_id)
    if not ok:
        raise HTTPException(404, why)
    return _after_change(image_id)


@app.get("/api/stats")
def get_stats():
    conn = connect()
    s = stats(conn)
    rows = conn.execute(
        "SELECT assigned_role_id AS rid, assigned_role_name AS rname, COUNT(*) AS n"
        " FROM head_crop WHERE review_status='accepted'"
        " GROUP BY assigned_role_id ORDER BY n DESC").fetchall()
    s["per_role"] = [{"role_id": r["rid"], "role_name": r["rname"], "n": r["n"]}
                     for r in rows]
    conn.close()
    return s


# ---------------------------------------------------------------- 打分可视化

@app.get("/api/scoring/overview")
def scoring_overview():
    """留一法（LOO）打分效果总览：准确率、差异度分布、混淆对、典型样例。"""
    from src.api import scoring as sc
    try:
        return sc.overview()
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.get("/api/scoring/cache")
def scoring_cache():
    """缩略图临时缓存目录占用情况。"""
    from src.api import scoring as sc
    return sc.tmp_dir_stats()


@app.get("/api/scoring/image/{image_id}")
def scoring_image(image_id: int, crop_id: int | None = None,
                  top_k: int = 8, neighbors: int = 18,
                  exclude_self: bool = True):
    """单图打分明细：每个头框的 Top-K 角色、匹配到的训练样本与最近邻。"""
    from src.api import scoring as sc
    try:
        return sc.image_scores(
            image_id, crop_id, top_k=max(1, min(top_k, 20)),
            n_neighbors=max(1, min(neighbors, 60)),
            exclude_self=bool(exclude_self))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/scoring/thumb/{crop_path}")
def scoring_thumb(crop_path: str):
    """裁图缩略图（220px JPEG），首次请求生成并缓存到 artifacts/score_cache/thumbs。"""
    from src.api import scoring as sc
    try:
        p = sc.ensure_thumb(crop_path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "裁图不存在")
    return FileResponse(str(p), media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/score")
@app.get("/scoring")
def scoring_page():
    """打分可视化页面（前端 SPA 路由 /score）。"""
    index = WEB_DIR / "index.html"
    if not index.exists():
        raise HTTPException(404, "前端未构建")
    return FileResponse(str(index))


# ---------------------------------------------------------------- 识别测试（上传 / 文件夹）

@app.post("/api/test/upload")
def test_upload(file: UploadFile = File(...), top_k: int = Form(5)):
    """上传单张图片做识别测试（不写数据库）。同步函数由 FastAPI 放进线程池。"""
    from src.api import testrun as tr
    raw = file.file.read()
    try:
        return tr.recognize_upload(
            file.filename or "upload", raw, top_k=max(1, min(int(top_k), 10)))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"识别失败：{e}")


@app.get("/api/test/folder/scan")
def test_folder_scan(path: str, recursive: bool = True):
    """扫描本地文件夹里的图片列表（默认递归子目录）。"""
    from src.api import testrun as tr
    try:
        return tr.scan_folder(path, recursive=recursive)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/test/folder/recognize")
def test_folder_recognize(path: str = Form(...), top_k: int = Form(5)):
    """按路径识别文件夹中的一张图片（结果缓存，不写数据库）。"""
    from src.api import testrun as tr
    try:
        return tr.recognize_file(path, top_k=max(1, min(int(top_k), 10)))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"识别失败：{e}")


@app.get("/api/test/folder/image")
def test_folder_image(path: str):
    """读取文件夹里的原图字节（只允许图片扩展名）。"""
    from src.api import testrun as tr
    try:
        p = tr.resolve_image_file(path)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return FileResponse(str(p))


@app.get("/api/test/cache")
def test_cache():
    """识别测试临时目录概况。"""
    from src.api import testrun as tr
    return tr.cache_stats()


@app.get("/test")
@app.get("/testing")
def test_page():
    """识别测试页面（前端 SPA 路由 /test）。"""
    index = WEB_DIR / "index.html"
    if not index.exists():
        raise HTTPException(404, "前端未构建")
    return FileResponse(str(index))


# ---------------------------------------------------------------- 静态资源

@app.get("/image/{image_id}")
def serve_image(image_id: int):
    conn = connect()
    row = conn.execute("SELECT abs_path FROM image WHERE id=?", (image_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "不存在")
    p = resolve_image_path(row["abs_path"])
    if not p.exists():
        raise HTTPException(404, "文件缺失")
    return FileResponse(str(p))


_TEST_CACHE_DIR = PROJECT_ROOT / "artifacts" / "test_cache"
_TEST_CACHE_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/test-cache", StaticFiles(directory=str(_TEST_CACHE_DIR)), name="test-cache")
app.mount("/crops", StaticFiles(directory=str(CROP_DIR)), name="crops")
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
