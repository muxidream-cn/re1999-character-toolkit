#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P4 评估：留一法检索准确率 + 低图量角色影响对照。

两个核心问题：
 1. 低图量角色加入参考库，会不会拖累其他角色的识别？
    方法：同一批查询，分别在「全部角色」与「仅≥N张图的角色」两套参考库上检索，
          对比准确率差异。若差异很小，说明低图量角色不影响他人，可放心收录。
 2. 通过阈值标定与分角色统计，找出完全认不出的角色。

评估方式严格防泄漏：
  - 每张查询图都从参考库中排除自身
  - 不会出现 score=0 的自身匹配
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import argparse
import json
from collections import defaultdict

import numpy as np

from src.paths import EVAL_DIR, PROJECT_ROOT, load_config
from src.encoders import pair_scores
from src.retrieval.feature_store import FeatureIndex


def rank_roles(index: FeatureIndex, qvec: np.ndarray, exclude_pos: int,
               allowed_roles: set[int] | None):
    """对单个查询向量排序角色，排除自身那一行。

    打分方向由索引元信息决定，不能硬编码：
      CCIP   = difference_lower_better（越小越像）
      DINOv2 = cosine_higher_better  （越大越像）
    排序与聚合都必须跟随方向，否则对照组结果完全反向。
    """
    score_type = index.score_type
    sims = index.vectors @ qvec
    # 统一转成「分数」，CCIP 下为差异度，DINOv2 下保持相似度
    scores = pair_scores(sims.reshape(1, -1), score_type)[0]
    lower_better = score_type == "difference_lower_better"

    best: dict[int, float] = {}
    for i, e in enumerate(index.entries):
        if i == exclude_pos:
            continue
        if allowed_roles is not None and e.role_id not in allowed_roles:
            continue
        s = float(scores[i])
        cur = best.get(e.role_id)
        if cur is None or (s < cur if lower_better else s > cur):
            best[e.role_id] = s
    return sorted(best.items(), key=lambda kv: kv[1], reverse=not lower_better)


def evaluate(index: FeatureIndex, min_images: int | None, eval_min_images: int,
             seed: int = 0) -> dict:
    """min_images: 参考库包含哪些角色（None=全部）；eval_min_images: 评估只算哪些角色。"""
    counts = index.role_counts()

    allowed = None
    if min_images is not None:
        allowed = {r for r, c in counts.items() if c >= min_images}

    eval_roles = {r for r, c in counts.items() if c >= eval_min_images}
    if allowed is not None:
        eval_roles &= allowed

    # 只对 eval_roles 的图片做查询
    q_positions = [i for i, e in enumerate(index.entries) if e.role_id in eval_roles]
    if not q_positions:
        return {"error": "没有可评估的查询"}

    top1 = top3 = 0
    n = 0
    per_role: dict[int, list[int]] = defaultdict(list)
    margins: list[float] = []
    top1_scores: list[float] = []
    matched_image_hit = 0

    for qi in q_positions:
        e = index.entries[qi]
        ranked = rank_roles(index, index.vectors[qi], qi, allowed)
        if not ranked:
            continue
        n += 1
        pred_role = ranked[0][0]
        pred_ids = [r for r, _ in ranked[:3]]
        h1 = int(pred_role == e.role_id)
        top1 += h1
        top3 += int(e.role_id in pred_ids)
        per_role[e.role_id].append(h1)
        top1_scores.append(ranked[0][1])
        if len(ranked) >= 2:
            # margin 统一为「越像越大」，便于跨模型比较
            if index.score_type == "difference_lower_better":
                margins.append(ranked[1][1] - ranked[0][1])
            else:
                margins.append(ranked[0][1] - ranked[1][1])
        if h1:
            matched_image_hit += 1

    role_acc = {r: sum(v) / len(v) for r, v in per_role.items()}
    worst = sorted(role_acc.items(), key=lambda kv: kv[1])[:10]

    return {
        "n_query": n,
        "n_roles_gallery": len(allowed) if allowed is not None else len(counts),
        "n_roles_eval": len(per_role),
        "top1": top1 / n,
        "top3": top3 / n,
        "mean_top1_score": float(np.mean(top1_scores)),
        "median_margin": float(np.median(margins)) if margins else None,
        "worst_roles": [
            {"role_id": r, "role_name": index.entries[[i for i, x in enumerate(index.entries) if x.role_id == r][0]].role_name,
             "acc": a, "n": len(per_role[r])}
            for r, a in worst
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--index-dir", default=None)
    ap.add_argument("--eval-min", type=int, default=5,
                    help="评估只统计图片数≥该值的角色")
    print_help = "对照实验：参考库分别取全部角色 / 仅≥N张的角色"
    ap.add_argument("--compare-at", type=int, nargs="*", default=[2, 3, 5, 8],
                    help=print_help)
    args = ap.parse_args()

    cfg = load_config(args.config)
    index_dir = Path(args.index_dir) if args.index_dir else PROJECT_ROOT / cfg["index"]["dir"]
    index = FeatureIndex.load(index_dir)

    counts = index.role_counts()
    print("=" * 70)
    print("P4 评估 — 低图量角色是否拖累其他角色")
    print("=" * 70)
    print(f"索引: {index.meta.encoder} / {index.meta.model} / {index.meta.crop_mode}")
    print(f"向量 {index.vectors.shape}  角色 {len(counts)}  阈值 {index.meta.threshold}")

    n_small = sum(1 for c in counts.values() if c < args.eval_min)
    print(f"图片数 <{args.eval_min} 的角色: {n_small} 个（这些角色的成绩不计入主指标）")
    print()

    results = {}

    # 基线：参考库含全部角色（真实使用场景），评估只算 ≥eval_min 的角色
    base = evaluate(index, None, args.eval_min)
    results["all_roles"] = base

    print(f"{'参考库角色数':>12}  {'Top-1':>8}  {'Top-3':>8}  {'查询数':>7}  {'平均Top1分':>10}")
    print("-" * 60)
    print(f"{base['n_roles_gallery']:>12}  {base['top1']:>7.1%}  {base['top3']:>7.1%}"
          f"  {base['n_query']:>7}  {base['mean_top1_score']:>10.4f}")

    for cut in args.compare_at:
        r = evaluate(index, cut, max(args.eval_min, cut))
        results[f"roles_ge_{cut}"] = r
        print(f"{r['n_roles_gallery']:>12}  {r['top1']:>7.1%}  {r['top3']:>7.1%}"
              f"  {r['n_query']:>7}  {r['mean_top1_score']:>10.4f}")

    print("-" * 60)
    print("说明：行1=参考库含全部角色（真实场景）；其余行=参考库只保留图片数≥N的角色")

    # 差值解读
    print()
    for cut in args.compare_at:
        r = results[f"roles_ge_{cut}"]
        if abs(r["top1"] - base["top1"]) < 1e-9 and r["n_query"] == base["n_query"]:
            print(f"  ≥{cut}张: 与全量完全一致")
        else:
            delta = base["top1"] - r["top1"]
            verdict = "基本无影响" if abs(delta) <= 0.01 else (
                "有轻微影响" if abs(delta) <= 0.03 else "有明显影响")
            print(f"  ≥{cut}张: 全量 {base['top1']:.1%} vs 截断 {r['top1']:.1%}"
                  f"  差值 {delta:+.1%}  → {verdict}")

    print()
    print("=== 最差的 10 个角色（Top-1 准确率）===")
    for w in base["worst_roles"]:
        print(f"  {w['role_name']:<14} {w['acc']:>5.0%}  ({w['n']} 张)")

    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    out = EVAL_DIR / "eval_p4.json"
    out.write_text(json.dumps({
        "index_meta": index.meta.to_dict(),
        "eval_min_images": args.eval_min,
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
