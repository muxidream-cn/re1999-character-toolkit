#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用审批库 accepted 裁图重训一版分类器，并留图重打分。

数据与防泄漏：
  - 标签只取 head_crop.review_status='accepted' 的 assigned_role_id
  - 交叉验证按 image_id 分组（GroupKFold），同图不同头绝不跨集合
  - 重打分被标记 crop 时，训练集中剔除该 crop 所在整张图的所有 crop

模型：
  CCIP ONNX 编码器冻结（项目里只有 ONNX，没有可微调的 torch 权重），
  在其 768 维向量上训练可解释的分类头：
    - lr       : LogisticRegression（概率输出）
    - centroid : 每角色训练向量均值，余弦相似度
    - knn      : 每角色最像的一张训练裁图，余弦相似度

输出：
  artifacts/review_model/
    embeddings.npy  labels.json  metrics.json  predictions.json
    report.md       model.joblib（仅当 lr 胜出）
    encode_cache.npz（裁图向量缓存，按 crop_path + size + mtime 增量命中）

用法：
  python scripts/train_from_review.py
  python scripts/train_from_review.py --out artifacts/review_model --splits 5
  python scripts/train_from_review.py --no-encode-cache   # 强制全部重编码
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
import json
import os
import time
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np

# src.paths 负责把 HF_HOME / HF_HUB_OFFLINE 等指向项目内缓存
from src.paths import CROPS_DIR, PROJECT_ROOT as PR
from src.db import connect
from src.encoders import CCIPEncoder

CROP_DIR = CROPS_DIR
BATCH = 32


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def load_rows() -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT h.id, h.image_id, h.crop_path, h.assigned_role_id,"
            " h.assigned_role_name, h.candidates_json, h.pred_top1_role_id,"
            " i.flagged"
            " FROM head_crop h JOIN image i ON i.id=h.image_id"
            " WHERE h.review_status='accepted' AND h.assigned_role_id IS NOT NULL"
            " AND COALESCE(h.non_training, 0)=0"
            " AND h.assigned_role_id NOT IN (0, 202)"
            " AND COALESCE(h.assigned_role_name, '') NOT IN ('未命名', 'id0')"
            " ORDER BY h.id"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        p = CROP_DIR / d["crop_path"]
        if not p.exists():
            continue
        d["abs"] = str(p)
        try:
            d["old_candidates"] = json.loads(d.get("candidates_json") or "[]")
        except Exception:
            d["old_candidates"] = []
        out.append(d)
    return out


ENCODE_CACHE_VERSION = 1


def _encode_cache_key(encoder: CCIPEncoder) -> str:
    """编码器或输入尺寸变化时，整份缓存失效。"""
    return (f"v{ENCODE_CACHE_VERSION}|{getattr(encoder, 'model', '')}"
            f"|{getattr(encoder, 'size', '')}")


def load_encode_cache(path: Path, encoder: CCIPEncoder) -> dict[str, tuple[int, int, np.ndarray]]:
    """读取 {crop_path: (size, mtime_ns, vector)}；过期或损坏则返回空字典。"""
    if not path.exists():
        return {}
    try:
        with np.load(path, allow_pickle=False) as z:
            if str(z["key"]) != _encode_cache_key(encoder):
                log("编码缓存与当前编码器不匹配，已失效")
                return {}
            paths, sizes, mtimes, vectors = (
                z["paths"], z["sizes"], z["mtimes"], z["vectors"])
            cache = {
                str(p): (int(s), int(m), vectors[i])
                for i, (p, s, m) in enumerate(zip(paths, sizes, mtimes))
            }
            log(f"已加载编码缓存 {len(cache)} 条：{path}")
            return cache
    except Exception as e:
        log(f"编码缓存读取失败，忽略：{e}")
        return {}


def save_encode_cache(path: Path, key: str,
                      entries: list[tuple[str, int, int, np.ndarray]]) -> None:
    try:
        np.savez(
            path,
            key=np.array(key),
            paths=np.array([e[0] for e in entries], dtype=str),
            sizes=np.array([e[1] for e in entries], dtype=np.int64),
            mtimes=np.array([e[2] for e in entries], dtype=np.int64),
            vectors=np.vstack([e[3] for e in entries]).astype(np.float32),
        )
        log(f"编码缓存已保存 {len(entries)} 条：{path}")
    except Exception as e:
        log(f"编码缓存保存失败（不影响训练）：{e}")


def bootstrap_encode_cache(out_dir: Path, rows: list[dict],
                           encoder: CCIPEncoder, cache_path: Path) -> None:
    """从已有的 embeddings.npy + labels.json 引导缓存，免掉首次全量重编码。

    只接受 mtime 不晚于 embeddings.npy 的裁图，避免复用被改过的旧向量。
    """
    vec_path = out_dir / "embeddings.npy"
    labels_path = out_dir / "labels.json"
    if cache_path.exists() or not (vec_path.exists() and labels_path.exists()):
        return
    try:
        vecs = np.load(vec_path)
        labels = json.loads(labels_path.read_text(encoding="utf-8"))
        if vecs.ndim != 2 or len(labels) != vecs.shape[0]:
            return
        built_ns = int(vec_path.stat().st_mtime_ns)
        index = {str(x["crop_path"]): i for i, x in enumerate(labels)
                 if isinstance(x, dict) and x.get("crop_path")}
        entries = []
        for r in rows:
            i = index.get(r["crop_path"])
            if i is None:
                continue
            st = Path(r["abs"]).stat()
            if st.st_mtime_ns > built_ns:
                continue
            entries.append((r["crop_path"], st.st_size, st.st_mtime_ns, vecs[i]))
        if entries:
            log(f"从已有 embeddings.npy 引导编码缓存 {len(entries)} 条")
            save_encode_cache(cache_path, _encode_cache_key(encoder), entries)
    except Exception as e:
        log(f"引导编码缓存失败（将正常重编码）：{e}")


def encode_rows(rows: list[dict], encoder: CCIPEncoder,
                cache_path: Path | None = None) -> np.ndarray:
    from PIL import Image

    cache = load_encode_cache(cache_path, encoder) if cache_path else {}
    key = _encode_cache_key(encoder)
    vecs: list[np.ndarray | None] = [None] * len(rows)
    todo: list[int] = []
    for i, r in enumerate(rows):
        st = Path(r["abs"]).stat()
        hit = cache.get(r["crop_path"])
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            vecs[i] = hit[2]
        else:
            todo.append(i)
    log(f"编码缓存命中 {len(rows) - len(todo)}/{len(rows)}，待编码 {len(todo)}")

    t0 = time.time()
    for start in range(0, len(todo), BATCH):
        idxs = todo[start:start + BATCH]
        imgs = [Image.open(rows[i]["abs"]).convert("RGB") for i in idxs]
        v = encoder.encode(imgs)
        for j, i in enumerate(idxs):
            vecs[i] = v[j]
        done = start + len(idxs)
        if done % 160 == 0 or done == len(todo):
            log(f"编码 {done}/{len(todo)}  用时 {time.time()-t0:.1f}s")

    if cache_path:
        entries = []
        for i, r in enumerate(rows):
            st = Path(r["abs"]).stat()
            entries.append((r["crop_path"], st.st_size, st.st_mtime_ns, vecs[i]))
        save_encode_cache(cache_path, key, entries)
    return np.vstack(vecs).astype(np.float32)


def drop_cross_role_duplicates(X: np.ndarray, rows: list[dict]) -> tuple[np.ndarray, list[dict], list[int]]:
    """删除跨角色完全相同的向量（多人图重复标注），返回保留索引。"""
    seen: dict[bytes, list[int]] = defaultdict(list)
    for i, v in enumerate(X):
        seen[v.tobytes()].append(i)
    drop = set()
    groups = 0
    for ix in seen.values():
        if len(ix) < 2:
            continue
        if len({rows[i]["assigned_role_id"] for i in ix}) > 1:
            groups += 1
            drop.update(ix)
    keep = [i for i in range(len(rows)) if i not in drop]
    log(f"跨角色重复向量组 {groups} 个，剔除 {len(drop)} 行；剩余 {len(keep)} 行")
    return X[keep], [rows[i] for i in keep], keep


def lr_scores(X_tr, y_tr, X_te, C: float, class_weight: str | None):
    from sklearn.linear_model import LogisticRegression

    clf = LogisticRegression(
        C=C, max_iter=3000, solver="lbfgs",
        class_weight=class_weight, random_state=42,
    )
    clf.fit(X_tr, y_tr)
    return clf.predict_proba(X_te).astype(np.float32), clf.classes_, clf


def centroid_scores(X_tr, y_tr, X_te):
    classes = np.unique(y_tr)
    cents = []
    for c in classes:
        v = X_tr[y_tr == c].mean(axis=0)
        n = np.linalg.norm(v)
        cents.append(v / n if n else v)
    cent = np.stack(cents).astype(np.float32)
    return X_te @ cent.T, classes, None


def knn_scores(X_tr, y_tr, X_te):
    classes = np.unique(y_tr)
    sims = X_te @ X_tr.T
    cols = [sims[:, y_tr == c].max(axis=1) for c in classes]
    return np.column_stack(cols).astype(np.float32), classes, None


def evaluate(scores: np.ndarray, classes: np.ndarray, y_te: np.ndarray) -> dict:
    class_set = {int(c) for c in classes}
    top1 = top3 = n = 0
    margins = []
    for i, true in enumerate(y_te):
        true = int(true)
        if true not in class_set:
            continue
        n += 1
        order = np.argsort(-scores[i])
        pred = [int(classes[j]) for j in order[:3]]
        top1 += int(pred[0] == true)
        top3 += int(true in pred)
        if len(order) >= 2:
            margins.append(float(scores[i, order[0]] - scores[i, order[1]]))
    if not n:
        return {"n": 0, "top1": 0.0, "top3": 0.0, "margin": 0.0}
    return {
        "n": n,
        "top1": top1 / n,
        "top3": top3 / n,
        "margin": float(np.median(margins)) if margins else 0.0,
    }


def rank_one(scores: np.ndarray, classes: np.ndarray, role_id: int, top_k: int = 3) -> dict:
    order = np.argsort(-scores)
    ranked = [int(classes[j]) for j in order]
    rank = ranked.index(role_id) + 1 if role_id in ranked else None
    return {
        "top1": ranked[0] if ranked else None,
        "top3": ranked[:3],
        "true_rank": rank,
        "true_score": float(scores[order[rank - 1]]) if rank else None,
        "top1_score": float(scores[order[0]]) if len(order) else None,
        "margin": float(scores[order[0]] - scores[order[1]]) if len(order) >= 2 else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="artifacts/review_model")
    ap.add_argument("--splits", type=int, default=5)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--no-encode-cache", action="store_true",
                    help="忽略已有向量缓存，全部重新用 ONNX 编码")
    args = ap.parse_args()

    global BATCH
    BATCH = args.batch
    out_dir = PR / args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    log("读取审批库 accepted 裁图")
    all_rows = load_rows()
    log(f"可用裁图 {len(all_rows)} 张，角色 {len({r['assigned_role_id'] for r in all_rows})} 个")

    encoder = CCIPEncoder()
    cache_path = None if args.no_encode_cache else out_dir / "encode_cache.npz"
    if cache_path:
        bootstrap_encode_cache(out_dir, all_rows, encoder, cache_path)
    X = encode_rows(all_rows, encoder, cache_path)
    np.save(out_dir / "embeddings.npy", X)
    (out_dir / "labels.json").write_text(json.dumps([
        {"crop_id": r["id"], "image_id": r["image_id"],
         "role_id": r["assigned_role_id"], "role_name": r["assigned_role_name"],
         "crop_path": r["crop_path"], "flagged": r["flagged"]}
        for r in all_rows
    ], ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"向量 {X.shape}")

    # 跨角色重复向量：共享标注会让模型学到矛盾标签，训练时剔除
    X, rows, keep_ix = drop_cross_role_duplicates(X, all_rows)
    y = np.array([r["assigned_role_id"] for r in rows], dtype=np.int64)
    groups = np.array([r["image_id"] for r in rows], dtype=np.int64)

    # ---- 分组交叉验证 ----
    from sklearn.model_selection import GroupKFold

    gkf = GroupKFold(n_splits=args.splits)
    folds = list(gkf.split(X, y, groups))

    def cv_model(name: str, fn, **kwargs) -> dict:
        agg = {"n": 0, "top1": 0.0, "top3": 0.0, "margin": 0.0}
        for tr, te in folds:
            if len(set(y[tr])) < 2:
                continue
            s, classes, _ = fn(X[tr], y[tr], X[te], **kwargs)
            m = evaluate(s, classes, y[te])
            if not m["n"]:
                continue
            agg["top1"] += m["top1"] * m["n"]
            agg["top3"] += m["top3"] * m["n"]
            agg["margin"] += m["margin"] * m["n"]
            agg["n"] += m["n"]
        if agg["n"]:
            for k in ("top1", "top3", "margin"):
                agg[k] /= agg["n"]
        log(f"{name}: n={agg['n']} top1={agg['top1']:.3%} top3={agg['top3']:.3%}")
        return agg

    results = {}
    results["centroid"] = cv_model("centroid", centroid_scores)
    results["knn"] = cv_model("knn", knn_scores)
    for c in (0.1, 1.0, 10.0):
        for cw in (None, "balanced"):
            key = f"lr_C{c}_w{cw or 'none'}"
            results[key] = cv_model(key, lr_scores, C=c, class_weight=cw)

    best_key = max(results, key=lambda k: (results[k]["top1"], results[k]["top3"]))
    log(f"best={best_key}")

    # ---- 重打分：被标记图整图排除训练 ----
    flagged_ids = sorted({r["image_id"] for r in all_rows if r["flagged"]})
    flagged_crop_ids = {
        r["id"] for r in all_rows
        if r["flagged"] and r["old_candidates"]
        and r["old_candidates"][0]["role_id"] != r["assigned_role_id"]
    }
    log(f"标记图 {len(flagged_ids)} 张，需重打分 crop {len(flagged_crop_ids)} 个")

    train_mask = np.array([r["image_id"] not in flagged_ids for r in rows])
    X_tr, y_tr = X[train_mask], y[train_mask]
    log(f"重打分训练集 {len(y_tr)} 张，角色 {len(set(y_tr))} 个")

    if "centroid" in best_key:
        S, classes, model = centroid_scores(X_tr, y_tr, X)
    elif best_key.startswith("knn"):
        S, classes, model = knn_scores(X_tr, y_tr, X)
    else:
        c = float(best_key.split("_C")[1].split("_")[0])
        cw = "balanced" if best_key.endswith("wbalanced") else None
        S, classes, model = lr_scores(X_tr, y_tr, X, C=c, class_weight=cw)
        if model is not None:
            import joblib
            joblib.dump(model, out_dir / "model.joblib")

    names = {int(r["assigned_role_id"]): r["assigned_role_name"] for r in all_rows}
    predictions = []
    for i, r in enumerate(all_rows):
        if r["id"] not in flagged_crop_ids:
            continue
        rid = r["assigned_role_id"]
        info = rank_one(S[i], classes, rid)
        old = r["old_candidates"][0]["role_name"] if r["old_candidates"] else "(空)"
        predictions.append({
            "crop_id": r["id"], "image_id": r["image_id"],
            "role_id": rid, "role_name": r["assigned_role_name"],
            "old_top1": old, "crop_path": r["crop_path"],
            "new_top1": names.get(info["top1"], str(info["top1"])),
            "new_top1_role_id": info["top1"],
            "new_top3": [names.get(x, str(x)) for x in info["top3"]],
            "true_rank": info["true_rank"],
            "true_score": round(info["true_score"], 4) if info["true_score"] is not None else None,
            "top1_score": round(info["top1_score"], 4) if info["top1_score"] is not None else None,
            "margin": round(info["margin"], 4) if info["margin"] is not None else None,
            "verdict": "修正" if info["top1"] == rid and old != r["assigned_role_name"]
                       else ("仍错" if info["top1"] != rid else "旧判正确"),
        })
    predictions.sort(key=lambda x: (x["image_id"], x["crop_id"]))
    (out_dir / "predictions.json").write_text(
        json.dumps(predictions, ensure_ascii=False, indent=2), encoding="utf-8")

    meta = {
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "encoder": "ccip-caformer-24-randaug-pruned",
        "train_source": "head_crop.review_status='accepted'",
        "train_crops": len(all_rows), "train_crops_dedup": len(rows),
        "n_roles": len(set(y)), "cv": results, "best_model": best_key,
        "flagged_images": flagged_ids,
        "flagged_crops": len(predictions),
    }
    (out_dir / "metrics.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 报告 ----
    lines = [
        "# 审批库重训模型 — 标记图重打分",
        "",
        f"生成时间：{meta['built_at']}",
        "",
        "## 训练设置",
        "",
        f"- 数据：`head_crop.review_status='accepted'`，{len(all_rows)} 张裁图，{meta['n_roles']} 个角色。",
        f"- 去重：跨角色完全相同的向量剔除后剩 {len(rows)} 张。",
        "- 验证：按 `image_id` 分组 5 折，同图不同头不跨集合。",
        "- 编码器：CCIP ONNX 冻结（项目无 torch 权重，不能微调底层网络）；只训练上层分类头。",
        f"- 胜出模型：`{best_key}`。",
        "",
        "## 交叉验证",
        "",
        "| 模型 | 可评估样本 | Top-1 | Top-3 | 中位间隔 |",
        "|---|---:|---:|---:|---:|",
    ]
    for k, v in sorted(results.items(), key=lambda kv: -kv[1]["top1"]):
        lines.append(f"| {k} | {v['n']} | {v['top1']:.1%} | {v['top3']:.1%} | {v['margin']:.4f} |")
    lines += [
        "",
        "## 标记图重打分",
        "",
        "重打分时从训练集剔除该图全部 crop，避免自证。",
        "`true_rank` 是确认角色在模型排序中的位置；`true_score` 是模型给确认角色的分数。",
        "",
        "| crop | 图 | 确认角色 | 旧 top1 | 新 top1 | 正解排名 | 正解分数 | 判定 |",
        "|---:|---:|---|---|---|---:|---:|---|",
    ]
    for p in predictions:
        lines.append(
            f"| h{p['crop_id']} | {p['image_id']} | {p['role_name']} | {p['old_top1']} | "
            f"{p['new_top1']} | {p['true_rank'] or '-'} | {p['true_score'] if p['true_score'] is not None else '-'} | {p['verdict']} |"
        )
    fixed = sum(1 for p in predictions if p["verdict"] == "修正")
    wrong = sum(1 for p in predictions if p["verdict"] == "仍错")
    lines += [
        "",
        f"汇总：修正 {fixed} 个，仍错 {wrong} 个，共 {len(predictions)} 个。",
        "",
        "注意：新分数与旧 `score_raw` 不是同一量纲（旧为 CCIP 差异度，越小越像；新为分类头概率/余弦，越大越像）。",
        "判断只看排序与正解是否进 top1/top3。",
        "",
    ]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    log(f"完成：{out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
