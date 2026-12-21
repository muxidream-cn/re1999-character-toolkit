#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从审批结果导出训练集。

只导出 review_status='accepted' 的裁图。

关键设计：
  - 按 image_id 分组切分 train/val，防止同一张图的不同头跨集合（数据泄漏）
  - 每角色至少 min_per_role 张才进训练集
  - 输出 meta.json 记录来源、统计、切分策略，便于复现

输出结构：
  data/training/
    ├── crops/{角色名}/{crop_id}.png
    ├── train.csv
    ├── val.csv
    └── meta.json

用法：
  python scripts/export_training_set.py
  python scripts/export_training_set.py --min-per-role 3 --val-ratio 0.2
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
import csv
import json
import random
import shutil
from collections import Counter, defaultdict

from src.db import connect, now_iso

from src.paths import CROPS_DIR
OUT = PROJECT_ROOT / "data" / "training"
CROP_DIR = CROPS_DIR


def safe(s: str) -> str:
    bad = '<>:"/\\|?*'
    return ("".join("_" if c in bad else c for c in s).strip(" .")) or "unknown"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-per-role", type=int, default=2)
    ap.add_argument("--val-ratio", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--clean", action="store_true", help="导出前清空旧目录")
    args = ap.parse_args()

    conn = connect()
    rows = conn.execute(
        "SELECT h.id, h.image_id, h.crop_path, h.assigned_role_id,"
        " h.assigned_role_name, h.confidence, h.detector"
        " FROM head_crop h WHERE h.review_status='accepted'"
        " AND h.assigned_role_id IS NOT NULL"
        " AND COALESCE(h.non_training, 0)=0"
        " AND h.assigned_role_id NOT IN (0, 202)"
        " AND COALESCE(h.assigned_role_name, '') NOT IN ('未命名', 'id0')").fetchall()
    conn.close()

    print("=" * 64)
    print("导出训练集")
    print("=" * 64)
    print(f"已确认裁图: {len(rows)}")

    if not rows:
        print("\n还没有已确认的数据。请先在审批页完成复核：")
        print("  python scripts/run_api.py  → http://127.0.0.1:8000/")
        return 1

    # 按角色计数
    per_role: dict[int, list] = defaultdict(list)
    for r in rows:
        p = CROP_DIR / r["crop_path"]
        if p.exists():
            per_role[r["assigned_role_id"]].append({**dict(r), "abs": p})

    kept, dropped = {}, {}
    for rid, items in per_role.items():
        if len(items) >= args.min_per_role:
            kept[rid] = items
        else:
            dropped[rid] = len(items)

    print(f"角色数: {len(per_role)}  满足 ≥{args.min_per_role} 张: {len(kept)}")
    if dropped:
        print(f"因样本不足被排除的角色: {len(dropped)} 个")

    if not kept:
        print(f"\n没有角色达到 {args.min_per_role} 张，无法导出。")
        print("可降低要求：--min-per-role 1")
        return 1

    # 按 image_id 分组切分，防止同图不同头跨集合
    rng = random.Random(args.seed)
    train, val = [], []
    for rid, items in kept.items():
        by_img: dict[int, list] = defaultdict(list)
        for it in items:
            by_img[it["image_id"]].append(it)
        img_ids = sorted(by_img)
        rng.shuffle(img_ids)

        n_val = max(1, int(round(len(img_ids) * args.val_ratio))) \
            if len(img_ids) >= 2 else 0
        val_imgs = set(img_ids[:n_val])

        for iid, its in by_img.items():
            target = val if iid in val_imgs else train
            target.extend(its)

    print(f"切分: train {len(train)} 张 / val {len(val)} 张"
          f"（按图片分组，同图不同头不跨集合）")

    # 落盘
    if args.clean and OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)
    crops_out = OUT / "crops"
    crops_out.mkdir(exist_ok=True)

    def dump(items: list, name: str):
        recs = []
        for it in items:
            role_dir = crops_out / safe(it["assigned_role_name"])
            role_dir.mkdir(parents=True, exist_ok=True)
            dst = role_dir / f"{it['id']}_{it['crop_path']}"
            if not dst.exists():
                shutil.copy2(it["abs"], dst)
            recs.append({
                "crop_path": str(dst.relative_to(OUT)),
                "role_id": it["assigned_role_id"],
                "role_name": it["assigned_role_name"],
                "image_id": it["image_id"],
                "detector": it["detector"] or "auto",
                "confidence": it["confidence"] or "",
            })
        p = OUT / name
        with p.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(recs[0].keys()) if recs else
                               ["crop_path", "role_id", "role_name", "image_id",
                                "detector", "confidence"])
            w.writeheader()
            w.writerows(recs)
        return p

    p_tr = dump(train, "train.csv")
    p_va = dump(val, "val.csv")

    # 统计
    role_stat = {it["assigned_role_name"]: 0 for items in kept.values() for it in items}
    for it in train + val:
        role_stat[it["assigned_role_name"]] += 1

    meta = {
        "exported_at": now_iso(),
        "total_crops": len(train) + len(val),
        "train": len(train),
        "val": len(val),
        "n_roles": len(kept),
        "min_per_role": args.min_per_role,
        "val_ratio": args.val_ratio,
        "seed": args.seed,
        "split_by": "image_id",
        "detector_dist": dict(Counter(it["detector"] or "auto"
                                      for it in train + val)),
        "per_role": dict(sorted(role_stat.items(), key=lambda x: -x[1])),
        "dropped_roles": {str(k): v for k, v in dropped.items()},
    }
    (OUT / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print("=" * 64)
    print(f"导出完成: {OUT}")
    print(f"  train.csv  {len(train)} 条")
    print(f"  val.csv    {len(val)} 条")
    print(f"  角色       {len(kept)} 个")
    print(f"  meta.json  统计与复现信息")
    print()
    print("各角色数量（前 10）:")
    for name, n in list(meta["per_role"].items())[:10]:
        print(f"  {name:<14} {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
