#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按来源类别分组评估：合并 vs 分开。

背景（用户确认的类别划分）：
  A 类 art  : 官方立绘（竖版设定图）
  B 类 scene: 场景/剧情图（官图 total 宽幅 + 第三方 CG 截图）

要回答的问题：
  1. 只用 A 类建库、A 类查询，准确率多少？
  2. 只用 B 类建库、B 类查询，准确率多少？
  3. 合并建库后，A→A / B→B / 跨类 各自多少？
  4. 合并到底有没有帮助，还是互相拖累？

严格性：
  - 留一法，查询图从参考库排除自身
  - 只统计图片数 ≥ min 的角色，避免小样本噪声
  - 每种组合都输出 Top-1 / Top-3 / 最差角色

用法：
  python scripts/evaluate_by_category.py
  python scripts/evaluate_by_category.py --min 5 --top-roles 20
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
import json
from collections import defaultdict
from pathlib import Path as P

import numpy as np

from src.paths import EVAL_DIR, PROJECT_ROOT as PR
from src.retrieval.feature_store import FeatureIndex


def parse_entry(rel_path: str) -> tuple[str, str]:
    """rel_path 形如 'art|official_art|xxx' 或 'scene|vendor_cg|cg\\...'"""
    parts = rel_path.split("|", 2)
    if len(parts) >= 2:
        return parts[0], parts[1]
    return "unknown", "unknown"


def load_index(index_dir: P) -> tuple[FeatureIndex, list[str], list[str]]:
    idx = FeatureIndex.load(index_dir)
    cats, srcs = [], []
    for e in idx.entries:
        c, s = parse_entry(e.rel_path)
        cats.append(c)
        srcs.append(s)
    return idx, cats, srcs


def eval_subset(idx: FeatureIndex, cats: list[str], query_mask: list[bool],
                gallery_mask: list[bool], min_imgs: int,
                score_type: str) -> dict | None:
    """在指定查询集与参考库上做留一法评估。"""
    lower = score_type == "difference_lower_better"

    # 参考库角色计数（用于过滤小样本角色）
    gal_counts: dict[int, int] = defaultdict(int)
    for i, e in enumerate(idx.entries):
        if gallery_mask[i]:
            gal_counts[e.role_id] += 1
    valid_roles = {r for r, c in gal_counts.items() if c >= min_imgs}
    if not valid_roles:
        return None

    q_pos = [i for i, e in enumerate(idx.entries)
             if query_mask[i] and e.role_id in valid_roles]
    if not q_pos:
        return None

    top1 = top3 = n = 0
    per_role: dict[int, list[int]] = defaultdict(list)

    for qi in q_pos:
        e = idx.entries[qi]
        sims = idx.vectors @ idx.vectors[qi]
        scores = (1.0 - sims) if lower else sims

        best: dict[int, float] = {}
        for gi, ge in enumerate(idx.entries):
            if gi == qi or not gallery_mask[gi]:
                continue
            if ge.role_id not in valid_roles:
                continue
            s = float(scores[gi])
            cur = best.get(ge.role_id)
            if cur is None or (s < cur if lower else s > cur):
                best[ge.role_id] = s
        if not best:
            continue
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=not lower)
        n += 1
        h1 = int(ranked[0][0] == e.role_id)
        top1 += h1
        top3 += int(e.role_id in [r for r, _ in ranked[:3]])
        per_role[e.role_id].append(h1)

    if n == 0:
        return None
    acc = {r: sum(v) / len(v) for r, v in per_role.items()}
    return {
        "n_query": n,
        "n_roles": len(per_role),
        "top1": top1 / n,
        "top3": top3 / n,
        "worst": min(acc.values()),
        "best": max(acc.values()),
        "perfect_roles": sum(1 for v in acc.values() if v >= 1.0),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index-dir", default="artifacts/index_all")
    ap.add_argument("--min", type=int, default=5, help="只统计参考图数≥该值的角色")
    ap.add_argument("--top-roles", type=int, default=15, help="选取图最多的 N 个角色单独评估")
    args = ap.parse_args()

    idx, cats, srcs = load_index(PR / args.index_dir)
    st = idx.score_type
    print("=" * 78)
    print("分类别评估：合并 vs 分开")
    print("=" * 78)
    print(f"索引: {args.index_dir}  向量 {idx.vectors.shape}")
    print(f"编码器: {idx.meta.encoder} / {idx.meta.model} / {idx.meta.crop_mode}")

    n_art = cats.count("art")
    n_scene = cats.count("scene")
    print(f"A 类 art: {n_art} 张   B 类 scene: {n_scene} 张")
    from collections import Counter
    print("来源细分:", dict(Counter(srcs)))

    is_art = [c == "art" for c in cats]
    is_scene = [c == "scene" for c in cats]
    allm = [True] * len(cats)

    scenarios = [
        ("A→A  立绘→立绘", is_art, is_art),
        ("B→B  场景→场景", is_scene, is_scene),
        ("A→B  立绘→场景", is_scene, is_art),
        ("B→A  场景→立绘", is_art, is_scene),
        ("合并→A", is_art, allm),
        ("合并→B", is_scene, allm),
        ("合并→全部", allm, allm),
    ]

    results = {}
    print()
    print(f"{'场景':<18}{'Top-1':>9}{'Top-3':>9}{'最差':>8}{'满分角色':>9}{'查询':>7}{'角色':>6}")
    print("-" * 78)
    for name, qm, gm in scenarios:
        r = eval_subset(idx, cats, qm, gm, args.min, st)
        if r is None:
            print(f"{name:<18}{'样本不足':>9}")
            continue
        results[name] = r
        print(f"{name:<18}{r['top1']:>8.1%}{r['top3']:>9.1%}"
              f"{r['worst']:>8.0%}{r['perfect_roles']:>9}{r['n_query']:>7}{r['n_roles']:>6}")
    print("=" * 78)

    # 图最多的角色单独看
    counts: dict[int, int] = defaultdict(int)
    for e in idx.entries:
        counts[e.role_id] += 1
    top = sorted(counts.items(), key=lambda x: -x[1])[: args.top_roles]
    id2name = {e.role_id: e.role_name for e in idx.entries}

    print()
    print(f"=== 图最多的 {len(top)} 个角色（全库检索，分角色准确率）===")
    print("说明：参考库含全部角色，只统计该角色的查询。这才是真实的区分难度。")
    print(f"{'角色':<14}{'总图':>6}{'A类':>6}{'B类':>6}{'合并Top1':>10}{'仅A':>8}{'仅B':>8}")
    print("-" * 62)

    lower = st == "difference_lower_better"

    def rank_for(qi: int, gallery_mask: list[bool], valid_roles: set[int]):
        """返回该查询在指定参考库下的排序结果。"""
        sims = idx.vectors @ idx.vectors[qi]
        scores = (1.0 - sims) if lower else sims
        best: dict[int, float] = {}
        for gi, ge in enumerate(idx.entries):
            if gi == qi or not gallery_mask[gi]:
                continue
            if ge.role_id not in valid_roles:
                continue
            s = float(scores[gi])
            cur = best.get(ge.role_id)
            if cur is None or (s < cur if lower else s > cur):
                best[ge.role_id] = s
        if not best:
            return None
        return sorted(best.items(), key=lambda kv: kv[1], reverse=not lower)

    from collections import defaultdict as _dd
    gall_counts: dict[int, int] = _dd(int)
    for e in idx.entries:
        gall_counts[e.role_id] += 1
    valid = {r for r, c in gall_counts.items() if c >= args.min}

    role_rows = []
    for rid, cnt in top:
        a_idx = [i for i, e in enumerate(idx.entries) if e.role_id == rid and is_art[i]]
        b_idx = [i for i, e in enumerate(idx.entries) if e.role_id == rid and is_scene[i]]

        def acc_for(query_idx: list[int], gallery_mask: list[bool]) -> float | None:
            """这些查询在全库中检索，Top-1 命中该角色的比例。"""
            if not query_idx or rid not in valid:
                return None
            hit = 0
            n = 0
            for qi in query_idx:
                ranked = rank_for(qi, gallery_mask, valid)
                if ranked is None:
                    continue
                n += 1
                hit += int(ranked[0][0] == rid)
            return hit / n if n else None

        r_all = acc_for(a_idx + b_idx, allm)
        r_a = acc_for(a_idx, allm)
        r_b = acc_for(b_idx, allm)
        fmt = lambda v: f"{v:.0%}" if v is not None else "-"
        print(f"{id2name[rid]:<14}{cnt:>6}{len(a_idx):>6}{len(b_idx):>6}"
              f"{fmt(r_all):>10}{fmt(r_a):>8}{fmt(r_b):>8}")
        role_rows.append({"role": id2name[rid], "total": cnt, "art": len(a_idx),
                          "scene": len(b_idx), "acc_all": r_all,
                          "acc_art": r_a, "acc_scene": r_b})

    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    out = EVAL_DIR / "eval_by_category.json"
    out.write_text(json.dumps({
        "index": args.index_dir,
        "encoder": idx.meta.model,
        "counts": {"art": n_art, "scene": n_scene, "sources": dict(Counter(srcs))},
        "min_images": args.min,
        "scenarios": results,
        "top_roles": role_rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # Markdown
    md = ["# 分类别评估：合并 vs 分开", "",
          f"- 索引：`{args.index_dir}`",
          f"- 编码器：`{idx.meta.model}`（裁剪 {idx.meta.crop_mode}）",
          f"- A 类 art（官方立绘）：{n_art} 张",
          f"- B 类 scene（官图 total + 第三方 CG）：{n_scene} 张",
          f"- 仅统计参考图 ≥{args.min} 张的角色", "",
          "## 跨类别场景", "",
          "| 场景 | Top-1 | Top-3 | 最差角色 | 满分角色 | 查询数 |",
          "|------|-------|-------|----------|----------|--------|"]
    for k, r in results.items():
        md.append(f"| {k} | {r['top1']:.1%} | {r['top3']:.1%} | {r['worst']:.0%} | "
                  f"{r['perfect_roles']} | {r['n_query']} |")
    md += ["", "## 各角色分项", "",
           "| 角色 | 总图 | A类 | B类 | 合并 | 仅A | 仅B |",
           "|------|------|-----|-----|------|-----|-----|"]
    for r in role_rows:
        f = lambda v: f"{v:.0%}" if v is not None else "-"
        md.append(f"| {r['role']} | {r['total']} | {r['art']} | {r['scene']} | "
                  f"{f(r['acc_all'])} | {f(r['acc_art'])} | {f(r['acc_scene'])} |")
    (EVAL_DIR / "eval_by_category.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print()
    print(f"结果: {out}")
    print(f"报告: {EVAL_DIR / 'eval_by_category.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
