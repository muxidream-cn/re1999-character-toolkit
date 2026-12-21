"""打分可视化：模型概览、单图 kNN 打分明细、训练裁图缩略图缓存。

对应前端路由 `/score`（ScoringPage.vue）。所有打分与线上判断同口径：
CCIP 向量 L2 归一化 → 与 `artifacts/review_model` 的 embeddings 算余弦相似度
→ 每角色取最大相似度 → 差异度 = 1 - 余弦 → 阈值 0.1785。

页面要展示"用到了哪些图"，每个候选角色/近邻都带训练裁图与来源图片 id。
原始裁图单张 ~400KB，一次列几十张会拖慢加载，所以缩略图首次请求时
按需裁剪缩到 220px 并缓存到临时目录 `artifacts/score_cache/thumbs/`
（artifacts/ 已在 .gitignore 中，不占仓库）。
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from src.api.review import CROP_DIR, _inference_lock
from src.api.service import RecognitionService
from src.db import connect
from src.retrieval.scoring import to_confidence_percent, to_similarity_percent

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = PROJECT_ROOT / "artifacts" / "score_cache"
THUMB_DIR = CACHE_DIR / "thumbs"
THUMB_SIZE = 220
THUMB_QUALITY = 82

_thumb_lock = threading.Lock()
_overview_lock = threading.Lock()
_overview_cache: dict = {"key": None, "data": None}
_aux_lock = threading.Lock()
_aux_cache: dict = {"key": None, "data": None}


# ---------------------------------------------------------------- 模型与辅助


def _get():
    """返回 (service, review_knn)；review_knn 未加载时抛 RuntimeError。"""
    svc = RecognitionService.get()
    knn = svc.review_knn
    if knn is None:
        raise RuntimeError("当前未加载重训模型（review_model），无法打分")
    return svc, knn


def _model_meta(svc, knn) -> dict:
    pct = round(float(svc.threshold) * 100, 2)
    return {
        "judge_source": svc.judge_source,
        "n_vectors": int(knn.n_vectors),
        "dim": int(knn.dim),
        "n_roles": int(len(knn.roles)),
        "threshold": float(svc.threshold),
        "threshold_note": (
            f"差异度 = 1 - 余弦相似度，越小越像；≤ {svc.threshold:.4f} 判为可信命中"
            f"（阈值来自 CCIP 官方，置信度 0% 及格线，差异度降到阈值一半 = 50%）"),
        "score_type": svc.score_type,
        "built_at": knn.meta.get("built_at"),
        "encoder": knn.meta.get("encoder"),
        "best_model": knn.meta.get("best_model", "knn"),
        "flagged_crops": int(knn.meta.get("flagged_crops", 0)),
        "cv": knn.meta.get("cv") or {},
        "train_source": knn.meta.get("train_source"),
        "note": "生产鉴别只用 kNN；交叉验证(cv)仅训练时评估/选型用，不参与线上打分",
        "threshold_pct": pct,
    }


def _aux(knn):
    """按模型实例缓存：crop_id -> 在 knn 向量矩阵中的下标。"""
    key = id(knn)
    with _aux_lock:
        if _aux_cache["key"] == key and _aux_cache["data"] is not None:
            return _aux_cache["data"]
        crop_idx = {}
        for i, ent in enumerate(knn.labels):
            cid = ent.get("crop_id")
            if cid is not None:
                crop_idx[int(cid)] = i
        data = {"crop_idx": crop_idx}
        _aux_cache.update(key=key, data=data)
        return data


def _role_name_map(svc, knn) -> dict[int, str]:
    """优先用 1999 后端实时角色名，失败回退训练 labels。"""
    try:
        live = {int(r["id"]): str(r["name"]) for r in svc.roles()}
    except Exception:
        live = {}
    names = dict(knn.role_name_map)
    names.update(live)
    return names


def _join_role_name(names: dict[int, str], role_id: int, fallback: str = "") -> str:
    return names.get(int(role_id)) or fallback or str(role_id)


def _crop_url(crop_path: str) -> str:
    return f"/crops/{crop_path}"


def _thumb_url(crop_path: str) -> str:
    return f"/api/scoring/thumb/{crop_path}"


def _clean_crop_path(crop_path: str) -> str:
    """只允许纯文件名（缩略图接口的路径参数不能带目录/穿越）。"""
    name = str(crop_path or "")
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError("非法裁图路径")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", name):
        raise ValueError("非法裁图路径")
    return name


# ---------------------------------------------------------------- 缩略图缓存


def _thumb_path(crop_path: str) -> Path:
    stem = Path(crop_path).stem
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "_", stem)
    return THUMB_DIR / f"{safe}_{THUMB_SIZE}.jpg"


def ensure_thumb(crop_path: str) -> Path:
    """返回裁图缩略图路径；不存在则按需裁剪生成并缓存到临时目录。"""
    crop_path = _clean_crop_path(crop_path)
    src = CROP_DIR / crop_path
    if not src.exists():
        raise FileNotFoundError("裁图不存在")
    dst = _thumb_path(crop_path)
    if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
        return dst
    with _thumb_lock:
        if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            return dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        img = Image.open(src)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (22, 23, 27))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        img.thumbnail((THUMB_SIZE, THUMB_SIZE))
        tmp = dst.with_name(dst.name + ".tmp")
        img.save(tmp, format="JPEG", quality=THUMB_QUALITY, optimize=True)
        os.replace(tmp, dst)
    return dst


def tmp_dir_stats() -> dict:
    """临时缩略图目录占用（供概览页脚展示）。"""
    rel = str(THUMB_DIR.relative_to(PROJECT_ROOT)).replace("\\", "/")
    if not THUMB_DIR.exists():
        return {"dir": rel, "files": 0, "bytes": 0}
    files = list(THUMB_DIR.glob("*.jpg"))
    return {
        "dir": rel,
        "files": len(files),
        "bytes": sum(f.stat().st_size for f in files),
    }


# ---------------------------------------------------------------- 打分核心


def _neighbor_entry(knn, names, idx: int, threshold: float) -> dict:
    ent = knn.labels[idx]
    rid = int(ent["role_id"])
    cos = 0.0  # caller 填入
    return {
        "crop_id": int(ent.get("crop_id") or 0),
        "image_id": int(ent.get("image_id") or 0),
        "role_id": rid,
        "role_name": _join_role_name(names, rid, str(ent.get("role_name") or "")),
        "crop_path": str(ent.get("crop_path") or ""),
    }


def _decorate_sample(sample: dict, cos: float, threshold: float, base: dict | None = None) -> dict:
    """补上余弦/差异度/百分比/缩略图与来源图片名。"""
    diff = max(0.0, 1.0 - float(cos))
    passed = diff <= threshold
    name_by_image = (base or {}).get("image_names", {})
    cp = sample["crop_path"]
    return {
        **sample,
        "image_name": name_by_image.get(sample["image_id"], ""),
        "thumb_url": _thumb_url(cp),
        "crop_url": _crop_url(cp),
        "cos": round(float(cos), 4),
        "diff": round(diff, 4),
        "similarity_percent": to_similarity_percent(diff, "difference_lower_better"),
        "confidence_percent": to_confidence_percent(
            diff, threshold, "difference_lower_better"),
        "passed": bool(passed),
    }


def _image_names(image_ids: list[int]) -> dict[int, str]:
    if not image_ids:
        return {}
    conn = connect()
    try:
        marks = ",".join("?" for _ in image_ids)
        rows = conn.execute(
            f"SELECT id, file_name FROM image WHERE id IN ({marks})", image_ids).fetchall()
        return {int(r["id"]): str(r["file_name"]) for r in rows}
    finally:
        conn.close()


def _load_crop_vector(svc, knn, crop_id: int, exclude_self: bool):
    """取该头框的 CCIP 向量；若在训练集中直接复用已存向量（省一次编码）。"""
    aux = _aux(knn)
    idx = aux["crop_idx"].get(int(crop_id))
    in_train = idx is not None
    norm = None
    if in_train:
        vec = knn.vectors[idx].astype(np.float32).copy()
    else:
        conn = connect()
        try:
            row = conn.execute(
                "SELECT crop_path FROM head_crop WHERE id=?", (crop_id,)).fetchone()
        finally:
            conn.close()
        if not row:
            raise ValueError("头框不存在")
        src = CROP_DIR / row["crop_path"]
        if not src.exists():
            raise FileNotFoundError("裁图文件不存在")
        img = Image.open(src).convert("RGB")
        with _inference_lock:
            vec = np.asarray(svc.encoder.encode_one(img), dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(vec))
    norm = n
    if n > 0:
        vec = vec / n
    return vec, idx, in_train, norm


def score_crop(svc, knn, names, crop_id: int, *, top_k: int = 8,
               n_neighbors: int = 18, exclude_self: bool = True) -> dict:
    """对单个头框算完整打分明细：Top-K 角色 + 最近训练样本 + 各角色证据样本。"""
    threshold = float(svc.threshold)
    vec, self_idx, in_train, vec_norm = _load_crop_vector(svc, knn, crop_id, exclude_self)
    dim = int(knn.dim)
    if vec.shape[0] != dim:
        raise ValueError(f"向量维度不一致：查询 {vec.shape[0]}，模型 {dim}")

    sims = knn.vectors @ vec  # (N,)
    if exclude_self and self_idx is not None:
        sims[self_idx] = -np.inf

    # 每角色取最大相似度（同角色分组向量已按 role_id 排序）
    role_sims = np.maximum.reduceat(sims, knn.starts)
    finite = np.isfinite(role_sims)
    # 同分按角色索引顺序，和 ReviewKnn.rank 的 lexsort 口径一致
    role_order = np.lexsort((np.arange(len(knn.roles)), -np.where(finite, role_sims, -np.inf)))
    role_order = [int(j) for j in role_order if finite[j]][:top_k]

    # 全局最近训练样本
    nb_order = np.argsort(-sims)[:n_neighbors]
    nb_order = [int(i) for i in nb_order if np.isfinite(sims[i])]
    name_ids = [
        int(knn.labels[i].get("image_id") or 0) for i in list(nb_order) + [self_idx]
        if i is not None
    ]
    base = {"image_names": _image_names(sorted(set(name_ids)))}

    candidates = []
    for rank, j in enumerate(role_order, start=1):
        rid = int(knn.roles[j])
        s0, s1 = int(knn.starts[j]), int(knn.ends[j])
        group = sims[s0:s1]
        g_order = np.argsort(-group)
        g_order = [int(k) for k in g_order if np.isfinite(group[k])]
        best_local = g_order[0]
        best_idx = s0 + best_local
        best_cos = float(group[best_local])
        diff = max(0.0, 1.0 - best_cos)
        matched = _decorate_sample(
            _neighbor_entry(knn, names, best_idx, threshold), best_cos, threshold, base)
        evidence = []
        for k in g_order[:3]:
            idx_i = s0 + int(k)
            evidence.append(_decorate_sample(
                _neighbor_entry(knn, names, idx_i, threshold),
                float(group[int(k)]), threshold, base))
        candidates.append({
            "rank": rank,
            "role_id": rid,
            "role_name": _join_role_name(names, rid, str(knn.role_names[best_idx])),
            "diff": round(diff, 4),
            "score_raw": round(diff, 4),
            "cos": round(best_cos, 4),
            "similarity_percent": to_similarity_percent(diff, "difference_lower_better"),
            "confidence_percent": to_confidence_percent(
                diff, threshold, "difference_lower_better"),
            "passed": bool(diff <= threshold),
            "margin_to_threshold": round(threshold - diff, 4),
            "matched": matched,
            "evidence": evidence,
        })

    neighbors = []
    for rank, i in enumerate(nb_order, start=1):
        ent = _neighbor_entry(knn, names, i, threshold)
        item = _decorate_sample(ent, float(sims[i]), threshold, base)
        item["rank"] = rank
        neighbors.append(item)

    finite_sims = sims[np.isfinite(sims)]
    return {
        "crop_id": int(crop_id),
        "in_train": bool(in_train),
        "exclude_self": bool(exclude_self and in_train),
        "vector": {
            "dim": dim,
            "norm": round(float(vec_norm or 0.0), 4),
            "model": svc.judge_source,
        },
        "stats": {
            "max_cos": round(float(finite_sims.max()) if finite_sims.size else 0.0, 4),
            "mean_cos": round(float(finite_sims.mean()) if finite_sims.size else 0.0, 4),
            "n_compared": int(finite_sims.size),
            "n_excluded_self": 1 if (exclude_self and self_idx is not None) else 0,
        },
        "threshold": threshold,
        "candidates": candidates,
        "neighbors": neighbors,
    }


# ---------------------------------------------------------------- 单图明细


def image_scores(image_id: int, crop_id: int | None = None, *, top_k: int = 8,
                 n_neighbors: int = 18, exclude_self: bool = True) -> dict:
    svc, knn = _get()
    names = _role_name_map(svc, knn)
    conn = connect()
    try:
        img = conn.execute("SELECT * FROM image WHERE id=?", (image_id,)).fetchone()
        if not img:
            raise LookupError("图片不存在")
        crop_rows = conn.execute(
            "SELECT * FROM head_crop WHERE image_id=? ORDER BY "
            "CASE WHEN head_index IS NULL THEN 1 ELSE 0 END, head_index, id",
            (image_id,)).fetchall()
        role_rows = conn.execute(
            "SELECT role_id, role_name, source FROM image_role WHERE image_id=? "
            "ORDER BY source, role_id", (image_id,)).fetchall()
    finally:
        conn.close()

    aux = _aux(knn)
    if crop_id is None:
        chosen = None
        for r in crop_rows:
            if r["review_status"] == "accepted":
                chosen = int(r["id"])
                break
        if chosen is None and crop_rows:
            chosen = int(crop_rows[0]["id"])
    else:
        chosen = int(crop_id)

    heads = []
    selected = None
    for r in crop_rows:
        cid = int(r["id"])
        is_sel = cid == chosen
        item = {
            "crop_id": cid,
            "head_index": r["head_index"],
            "detector": r["detector"] or "auto",
            "bbox": [r["bbox_x"], r["bbox_y"], r["bbox_w"], r["bbox_h"]],
            "review_status": r["review_status"],
            "assigned_role_id": r["assigned_role_id"],
            "assigned_role_name": (
                _join_role_name(names, int(r["assigned_role_id"]),
                                str(r["assigned_role_name"] or ""))
                if r["assigned_role_id"] is not None else None),
            "confidence": r["confidence"],
            "non_training": bool(r["non_training"]),
            "note": r["note"],
            "crop_path": r["crop_path"],
            "crop_url": _crop_url(r["crop_path"]),
            "thumb_url": _thumb_url(r["crop_path"]),
            "in_train": cid in aux["crop_idx"],
            "selected": is_sel,
        }
        if is_sel:
            try:
                item["score"] = score_crop(
                    svc, knn, names, cid, top_k=top_k,
                    n_neighbors=n_neighbors, exclude_self=exclude_self)
            except Exception as e:  # 单头失败不影响整图展示
                item["score_error"] = f"{type(e).__name__}: {e}"
            selected = cid
        heads.append(item)

    declared = [{"role_id": int(r["role_id"]), "role_name": r["role_name"]}
                for r in role_rows if r["source"] == "label_migrated"]
    reviewed = [{"role_id": int(r["role_id"]), "role_name": r["role_name"]}
                for r in role_rows if r["source"] == "human_review"]

    return {
        "model": _model_meta(svc, knn),
        "image": {
            "image_id": int(img["id"]),
            "file_name": img["file_name"],
            "source": img["source"],
            "category": img["category"],
            "width": img["width"],
            "height": img["height"],
            "approved": bool(img["prepared_at"] is not None and img["n_heads"] >= 0),
            "flagged": bool(img["flagged"]),
            "deferred": bool(img["deferred"]),
            "image_url": f"/image/{img['id']}",
        },
        "declared_roles": declared,
        "reviewed_roles": reviewed,
        "heads": heads,
        "selected_crop_id": selected,
    }


# ---------------------------------------------------------------- 留一法总览


def overview() -> dict:
    """训练集留一法（LOO）打分效果：kNN 排除自身后预测每个训练裁图的角色。

    所有向量已在内存里，3265×3265 余弦一次性算完并缓存；
    与线上的差别只有"排除自身"这一步，口径仍是每角色最大余弦 + 阈值。
    """
    svc, knn = _get()
    key = (id(knn), knn.n_vectors, svc.judge_source)
    with _overview_lock:
        if _overview_cache["key"] == key and _overview_cache["data"] is not None:
            return _overview_cache["data"]

    names = _role_name_map(svc, knn)
    threshold = float(svc.threshold)
    E = knn.vectors.astype(np.float32)
    norms = np.linalg.norm(E, axis=1, keepdims=True)
    E = E / np.maximum(norms, 1e-12)
    N = E.shape[0]
    R = len(knn.roles)

    sims = E @ E.T
    np.fill_diagonal(sims, -np.inf)
    role_sims = np.maximum.reduceat(sims, knn.starts, axis=1)  # (N, R)

    # Top-3 角色（按角色最大相似度）
    top3_idx = np.argpartition(-role_sims, kth=min(2, R - 1), axis=1)[:, :3]
    top3_vals = np.take_along_axis(role_sims, top3_idx, axis=1)
    order3 = np.argsort(-top3_vals, axis=1)
    top3_idx = np.take_along_axis(top3_idx, order3, axis=1)
    top3_vals = np.take_along_axis(top3_vals, order3, axis=1)

    best_val = top3_vals[:, 0]
    best_role = knn.roles[top3_idx[:, 0]]
    second_val = top3_vals[:, 1]
    true_role = np.array([int(r["role_id"]) for r in knn.labels], dtype=np.int64)

    diffs = np.maximum(0.0, 1.0 - best_val)
    passed = diffs <= threshold
    correct = best_role == true_role
    top3_correct = (knn.roles[top3_idx] == true_role[:, None]).any(axis=1)
    margins = best_val - second_val

    # 差异度直方图（0~0.5，步长 0.025；超出落最后一格）
    step = 0.025
    nbins = 20
    hist_correct = [0] * nbins
    hist_wrong = [0] * nbins
    for d, ok in zip(diffs.tolist(), correct.tolist()):
        b = min(nbins - 1, int(d / step))
        (hist_correct if ok else hist_wrong)[b] += 1
    histogram = [{
        "lo": round(i * step, 3),
        "hi": round((i + 1) * step, 3),
        "correct": hist_correct[i],
        "wrong": hist_wrong[i],
    } for i in range(nbins)]

    metrics = {
        "n": int(N),
        "n_roles": int(R),
        "top1": round(float(correct.mean()), 4),
        "top3": round(float(top3_correct.mean()), 4),
        "margin_mean": round(float(margins.mean()), 4),
        "diff_median": round(float(np.median(diffs)), 4),
        "diff_mean": round(float(diffs.mean()), 4),
        "passed_rate": round(float(passed.mean()), 4),
        "passed_precision": round(float(correct[passed].mean()), 4) if passed.any() else 0.0,
        "passed_coverage_of_correct": (
            round(float(passed[correct].sum() / max(1, correct.sum())), 4)),
        "threshold": threshold,
    }

    # 混淆对（真实角色 -> 误判角色）
    conf: dict[tuple[int, int], int] = {}
    for i in np.where(~correct)[0]:
        pf = int(best_role[i])
        tf = int(true_role[i])
        conf[(tf, pf)] = conf.get((tf, pf), 0) + 1
    confusion = []
    for (tf, pf), cnt in sorted(conf.items(), key=lambda kv: -kv[1])[:20]:
        confusion.append({
            "true_role_id": tf,
            "true_role_name": _join_role_name(names, tf),
            "pred_role_id": pf,
            "pred_role_name": _join_role_name(names, pf),
            "count": int(cnt),
        })

    # 每个角色的 LOO 表现（样本 >= 5 才列入）
    per_role_acc = []
    for j, rid in enumerate(knn.roles.tolist()):
        mask = true_role == rid
        n = int(mask.sum())
        if n < 5:
            continue
        pred_j = top3_idx[:, 0]
        acc = float((pred_j[mask] == j).mean())
        per_role_acc.append({
            "role_id": int(rid),
            "role_name": _join_role_name(names, int(rid), str(knn.role_names[int(rid)])),
            "n": n,
            "top1": round(acc, 4),
            "n_wrong": int(round((1 - acc) * n)),
        })
    per_role_acc.sort(key=lambda x: (x["top1"], -x["n"]))
    worst_roles = per_role_acc[:12]

    # 典型样例：先错例（差异度大在前），再高差异度但对的样例
    sample_pool = sorted(
        range(N),
        key=lambda i: (bool(correct[i]), -float(diffs[i])),
    )[:36]
    image_ids = sorted({
        int(knn.labels[i].get("image_id") or 0) for i in sample_pool
        if int(knn.labels[i].get("image_id") or 0) > 0
    })
    name_by_image = _image_names(image_ids)
    examples = []
    for i in sample_pool:
        ent = knn.labels[i]
        cp = str(ent.get("crop_path") or "")
        trid = int(ent["role_id"])
        pid = int(best_role[i])
        top3_list = []
        for k in range(3):
            r_id = int(knn.roles[int(top3_idx[i, k])])
            v = float(top3_vals[i, k])
            if not np.isfinite(v):
                continue
            d = max(0.0, 1.0 - v)
            top3_list.append({
                "role_id": r_id,
                "role_name": _join_role_name(names, r_id, str(knn.role_names[int(top3_idx[i, k])])),
                "diff": round(d, 4),
                "passed": bool(d <= threshold),
            })
        examples.append({
            "crop_id": int(ent.get("crop_id") or 0),
            "image_id": int(ent.get("image_id") or 0),
            "image_name": name_by_image.get(int(ent.get("image_id") or 0), ""),
            "crop_path": cp,
            "thumb_url": _thumb_url(cp),
            "crop_url": _crop_url(cp),
            "true_role_id": trid,
            "true_role_name": _join_role_name(names, trid, str(ent.get("role_name") or "")),
            "pred_role_id": pid,
            "pred_role_name": _join_role_name(names, pid),
            "diff": round(float(diffs[i]), 4),
            "confidence_percent": to_confidence_percent(
                float(diffs[i]), threshold, "difference_lower_better"),
            "correct": bool(correct[i]),
            "top3_accurate": bool(top3_correct[i]),
            "passed": bool(passed[i]),
            "top3": top3_list,
        })

    data = {
        "model": _model_meta(svc, knn),
        "metrics": metrics,
        "histogram": histogram,
        "confusion": confusion,
        "worst_roles": worst_roles,
        "examples": examples,
        "cache": tmp_dir_stats(),
    }
    with _overview_lock:
        _overview_cache.update(key=key, data=data)
    return data
