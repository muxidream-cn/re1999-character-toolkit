#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 SQLite 建立统一检索索引，并在条目里保留来源类别。

数据分两类：
  A 类 art  : 官方立绘（image.category='art', source='official_art'）—— 竖版设定图
  B 类 scene: 场景/剧情图（category='scene'）：
      - 官图壁纸（source='wallpaper_total'，只收单角色图）
      - 第三方 CG（source='vendor_cg'）

角色关系来自 image_role 表；占位角色（「未命名」id=202 / id0）不进入索引。
两类画风差异大，索引条目的 rel_path 记录 `category|source|子路径`，供评估按类别分组。

输出：
  artifacts/index_all/{vectors.npy,meta.json,entries.json}

用法：
  python scripts/build_index_all.py
  python scripts/build_index_all.py --categories art        # 只建立绘
  python scripts/build_index_all.py --categories scene      # 只建场景图
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path as P

import numpy as np

from src.db import connect, is_placeholder
from src.detect import cropper_from_config
from src.encoders import build_encoder
from src.paths import PROJECT_ROOT as PR, load_config, resolve_image_path
from src.retrieval.feature_store import IndexEntry, IndexMeta

BATCH = 16


def gather(categories: set[str]) -> list[dict]:
    """从数据库读取图片与角色关联，返回带 category/source 的样本行。"""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT i.id AS image_pk, i.source, i.category, i.abs_path, i.rel_path,"
            " i.file_name, r.role_id, r.role_name"
            " FROM image i JOIN image_role r ON r.image_id = i.id"
            " ORDER BY i.id, r.role_id"
        ).fetchall()
    finally:
        conn.close()

    by_image: dict[int, dict] = {}
    for r in rows:
        cat = r["category"] or ("art" if r["source"] == "official_art" else "scene")
        if cat not in categories:
            continue
        rid = int(r["role_id"])
        rname = r["role_name"] or ""
        if is_placeholder(rid, rname):
            continue
        item = by_image.setdefault(int(r["image_pk"]), {
            "image_pk": int(r["image_pk"]),
            "category": cat,
            "source": r["source"],
            "abs_path": r["abs_path"],
            "rel_path": r["rel_path"],
            "file_name": r["file_name"],
            "roles": [],
        })
        item["roles"].append((rid, rname))

    out: list[dict] = []
    multi_role_scene = 0
    for item in by_image.values():
        roles = item["roles"]
        # 壁纸类只收单角色图（多角色图不适合作为单标签参考）
        if item["source"] == "wallpaper_total" and len(roles) != 1:
            multi_role_scene += 1
            continue
        prefix = f"{item['category']}/{item['source']}/"
        sub = str(item["rel_path"] or "").replace("\\", "/")
        if sub.startswith(prefix):
            sub = sub[len(prefix):]
        if item["source"] == "wallpaper_total":
            sub = f"wp/{sub}"
        elif item["source"] == "vendor_cg":
            sub = f"cg/{sub}"
        image_id = P(str(item["file_name"]).replace("\\", "/")).stem
        for rid, rname in roles:
            out.append({
                "category": item["category"],
                "source": item["source"],
                "role_id": rid,
                "role_name": rname,
                "abs_path": item["abs_path"],
                "file_name": item["file_name"],
                "image_id": image_id,
                "entry_rel_path": f"{item['category']}|{item['source']}|{sub}",
            })
    if multi_role_scene:
        print(f"  已跳过多角色壁纸: {multi_role_scene} 张")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--categories", nargs="*", default=["art", "scene"])
    ap.add_argument("--index-dir", default="artifacts/index_all")
    args = ap.parse_args()

    cfg = load_config(args.config)
    cats = set(args.categories)
    index_dir = PR / args.index_dir

    print("=" * 66)
    print("建立统一索引（含来源类别）")
    print("=" * 66)

    rows = gather(cats)
    print(f"样本总数: {len(rows)}")
    for c in ("art", "scene"):
        n = sum(1 for r in rows if r["category"] == c)
        if n:
            print(f"  {c}: {n}")
    for s in ("official_art", "wallpaper_total", "vendor_cg"):
        n = sum(1 for r in rows if r["source"] == s)
        if n:
            print(f"    - {s}: {n}")
    if not rows:
        print("没有可用样本：请确认数据库与 data/images 已就绪（见 README 数据目录说明）")
        return 1

    missing = [r for r in rows if not resolve_image_path(r["abs_path"]).exists()]
    if missing:
        print(f"警告：{len(missing)} 条记录对应的图片文件不存在，将跳过")
        rows = [r for r in rows if resolve_image_path(r["abs_path"]).exists()]
    if not rows:
        print("所有图片文件均缺失，请先自行获取图片并按 data/images 目录布局放置")
        return 1

    cropper = cropper_from_config(cfg)
    crop_on = cfg.get("detect", {}).get("enabled", True)
    encoder = build_encoder(cfg)
    desc = encoder.describe()
    print(f"编码器: {desc['encoder']} / {desc['model']} / size={desc['size']}")

    entries: list[IndexEntry] = []
    vecs: list[np.ndarray] = []
    pending_i, pending_e = [], []

    def flush():
        nonlocal pending_i, pending_e
        if not pending_i:
            return
        vecs.append(encoder.encode(pending_i))
        entries.extend(pending_e)
        pending_i, pending_e = [], []

    st = Counter()
    for i, r in enumerate(rows, 1):
        try:
            img, status = cropper.crop(resolve_image_path(r["abs_path"]))
        except Exception:
            st["error"] += 1
            continue
        st[status] += 1
        pending_i.append(img)
        pending_e.append(IndexEntry(
            role_id=r["role_id"], role_name=r["role_name"],
            image_id=r["image_id"],
            rel_path=r["entry_rel_path"],
            is_skin=False, crop_status=status,
        ))
        if len(pending_i) >= BATCH:
            flush()
        if i % 100 == 0:
            print(f"  {i}/{len(rows)}", end="\r", flush=True)
    flush()
    print()

    vectors = np.vstack(vecs).astype(np.float32)
    meta = IndexMeta(
        encoder=desc["encoder"], model=desc["model"], size=int(desc["size"]),
        score_type=desc["score_type"], threshold=desc["threshold"],
        crop_mode="head_crop" if crop_on else "whole_image",
        n_vectors=len(entries),
        n_roles=len({e.role_id for e in entries}),
        built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )

    index_dir.mkdir(parents=True, exist_ok=True)
    np.save(index_dir / "vectors.npy", vectors)
    (index_dir / "meta.json").write_text(
        json.dumps(meta.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    (index_dir / "entries.json").write_text(json.dumps([
        {"role_id": e.role_id, "role_name": e.role_name, "image_id": e.image_id,
         "rel_path": e.rel_path, "is_skin": e.is_skin, "crop_status": e.crop_status}
        for e in entries], ensure_ascii=False, indent=1), encoding="utf-8")

    print("=" * 66)
    print(f"向量 {vectors.shape}  角色 {meta.n_roles}")
    print("裁剪状态:", dict(st))
    print(f"索引: {index_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
