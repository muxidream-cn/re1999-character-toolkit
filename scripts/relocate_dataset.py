#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把训练/审批用到的图片与裁图复制进 data/images，并把数据库路径改成相对路径。

从旧布局（分散在 data/raw、data/vendor_cg、个人壁纸目录、artifacts/head_labeling/crops）
迁移到统一布局：

  data/images/
  ├─ art/official_art/<rel_path>
  ├─ scene/vendor_cg/<rel_path>
  ├─ scene/wallpaper_total/<rel_path>
  └─ crops/<crop_path>

数据库改动（先自动备份）：
  image.abs_path -> images/<category>/<source>/<相对源目录路径>（相对数据目录 data/）
  image.rel_path -> <category>/<source>/<相对源目录路径>（相对 images/）

只复制、不删除旧文件；可重复执行（已存在则跳过复制）。

用法：
  python scripts/relocate_dataset.py --dry-run
  python scripts/relocate_dataset.py
  python scripts/relocate_dataset.py --skip-copy --db data/recognition.db
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.paths import CROPS_DIR, DATA_DIR, IMAGES_DIR, resolve_image_path  # noqa: E402

OLD_CROP_DIR = PROJECT_ROOT / "artifacts" / "head_labeling" / "crops"
DEFAULT_DB = DATA_DIR / "recognition.db"

CATEGORY_DEFAULT = {"official_art": "art", "vendor_cg": "scene", "wallpaper_total": "scene"}


def norm_rel(raw: str) -> str:
    return str(raw or "").replace("\\", "/").strip("/")


def plan_rows(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, source, category, rel_path, abs_path, file_name FROM image ORDER BY id"
    ).fetchall()
    plan = []
    for r in rows:
        source = r["source"]
        cat = r["category"] or CATEGORY_DEFAULT.get(source, "scene")
        sub = norm_rel(r["rel_path"]) or norm_rel(r["file_name"])
        if not sub:
            raise SystemExit(f"图片 {r['id']} 缺少 rel_path 和 file_name")
        prefix = f"{cat}/{source}/"
        # 已迁移过的库 rel_path 自带 category/source 前缀，避免重复拼接
        rel = sub if sub.startswith(prefix) else prefix + sub
        item = {
            "id": int(r["id"]),
            "old_abs": r["abs_path"],
            "new_rel": rel,
            "new_abs": f"images/{rel}",
            "dest": IMAGES_DIR / rel,
        }
        plan.append(item)
    return plan


def copy_file(src: Path, dest: Path) -> tuple[str, int]:
    """返回 (状态, 字节数)。状态：copied / exists / missing。"""
    if dest.exists() and dest.stat().st_size > 0:
        return "exists", 0
    if not src.exists():
        return "missing", 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".part-{os.getpid()}")
    shutil.copy2(src, tmp)
    os.replace(tmp, dest)
    return "copied", dest.stat().st_size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-copy", action="store_true", help="只更新数据库路径，不复制文件")
    ap.add_argument("--skip-db", action="store_true", help="只复制文件，不改数据库")
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"数据库不存在: {db_path}")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    plan = plan_rows(conn)
    print(f"待处理图片: {len(plan)}  数据目录: {DATA_DIR}")
    st = Counter()
    missing: list[dict] = []
    total_bytes = 0
    t0 = time.time()
    for i, item in enumerate(plan, 1):
        src = resolve_image_path(item["old_abs"])
        if not args.skip_copy:
            if args.dry_run:
                status = "exists" if item["dest"].exists() else ("copied" if src.exists() else "missing")
                size = 0
            else:
                status, size = copy_file(src, item["dest"])
        else:
            status, size = ("exists" if item["dest"].exists() else "missing"), 0
        st[status] += 1
        total_bytes += size
        if status == "missing":
            missing.append({"id": item["id"], "src": str(src), "dest": str(item["dest"])})
        if i % 200 == 0:
            print(f"  图片 {i}/{len(plan)}  copied={st['copied']} exists={st['exists']} missing={st['missing']}")

    # 裁图：整目录复制（含软删除行引用的裁图，保证库内引用都可用）
    crop_st = Counter()
    crop_bytes = 0
    if not args.skip_copy and OLD_CROP_DIR.exists():
        files = [p for p in OLD_CROP_DIR.iterdir() if p.is_file()]
        CROPS_DIR.mkdir(parents=True, exist_ok=True)
        for i, src in enumerate(files, 1):
            dest = CROPS_DIR / src.name
            if args.dry_run:
                status = "exists" if dest.exists() else "copied"
                size = 0
            else:
                status, size = copy_file(src, dest)
            crop_st[status] += 1
            crop_bytes += size
            if i % 500 == 0:
                print(f"  裁图 {i}/{len(files)}  copied={crop_st['copied']} exists={crop_st['exists']}")
    elif args.skip_copy:
        n = sum(1 for _ in CROPS_DIR.iterdir()) if CROPS_DIR.exists() else 0
        crop_st["exists"] = n

    print(f"图片: {dict(st)}  新增 {total_bytes / 1e6:.1f} MB")
    print(f"裁图: {dict(crop_st)}  新增 {crop_bytes / 1e6:.1f} MB")
    if missing:
        report = DATA_DIR / "relocate_missing.json"
        if not args.dry_run:
            report.write_text(json.dumps(missing, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"警告: {len(missing)} 张图片源文件缺失，清单: {report}")
        for m in missing[:5]:
            print("  ", m["id"], m["src"])

    if not args.dry_run and not args.skip_db:
        backup = db_path.with_name(db_path.name + f".bak-relocate-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(db_path, backup)
        with conn:
            conn.executemany(
                "UPDATE image SET abs_path=?, rel_path=? WHERE id=?",
                [(p["new_abs"], p["new_rel"], p["id"]) for p in plan],
            )
        # 校验
        bad = 0
        if not args.skip_copy:
            for p in plan:
                if not p["dest"].exists():
                    bad += 1
            for (cp,) in conn.execute("SELECT DISTINCT crop_path FROM head_crop"):
                if not (CROPS_DIR / cp).exists():
                    bad += 1
        print(f"数据库已更新（备份: {backup.name}）  校验缺失文件: {bad}")
    elif args.dry_run:
        print("dry-run：不改动数据库")

    print(f"耗时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
