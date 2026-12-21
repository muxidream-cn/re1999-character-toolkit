#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用当前线上判断模型（configs/default.yaml → review_model）重算尚未审批的候选缓存。

背景：现有 pending head_crop 的 candidates_json / pred_top1_* 是旧索引写入的缓存；
切换到重训模型后需要重算这些待审头框的推荐，否则页面仍显示旧模型结果。

用法：
  .venv/Scripts/python.exe scripts/refresh_candidates.py --dry-run
  .venv/Scripts/python.exe scripts/refresh_candidates.py
  .venv/Scripts/python.exe scripts/refresh_candidates.py --status pending --top-k 5
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.api.review import CROP_DIR, rank_crop  # noqa: E402
from src.api.service import RecognitionService  # noqa: E402
from src.db import connect, now_iso, log  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", default="pending", help="要刷新的 review_status，默认 pending")
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    svc = RecognitionService.get()
    print(f"判断来源: {svc.judge_source}  "
          f"({svc.review_knn.n_vectors if svc.review_knn else 0} 向量 / "
          f"{len(svc.review_knn.roles) if svc.review_knn else 0} 角色)")

    conn = connect()
    try:
        rows = conn.execute(
            "SELECT id, image_id, crop_path, candidates_json, pred_top1_role_id,"
            " pred_top1_similarity FROM head_crop WHERE review_status=?"
            " ORDER BY id", (args.status,)).fetchall()
        print(f"待刷新 head_crop（{args.status}）: {len(rows)}")
        todo = []
        for r in rows:
            p = CROP_DIR / r["crop_path"]
            if not p.exists():
                continue
            cands = rank_crop(p, top_k=args.top_k)
            if not cands:
                continue
            todo.append((r, cands))
        print(f"实际重算: {len(todo)}")
        if args.dry_run:
            for r, cands in todo[:10]:
                print(f"  h{r['id']} img={r['image_id']} -> "
                      + ", ".join(f"{c['role_name']}({c['similarity_percent']}%)" for c in cands[:3]))
            return 0
        now = now_iso()
        with conn:
            for r, cands in todo:
                top1 = cands[0]
                conn.execute(
                    "UPDATE head_crop SET candidates_json=?, pred_top1_role_id=?,"
                    " pred_top1_similarity=? WHERE id=?",
                    (json.dumps(cands, ensure_ascii=False), top1["role_id"],
                     top1["score_raw"], r["id"]))
            log(conn, "refresh_candidates",
                f"judge={svc.judge_source} status={args.status} updated={len(todo)}")
        print(f"已更新 {len(todo)} 个 {args.status} 头框的候选缓存（{now}）")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
