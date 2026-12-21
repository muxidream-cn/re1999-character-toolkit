#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把上游 1999 服务中的角色信息同步到本地 SQLite 的 role 表。

运行时（审批台、打分页、识别服务）只读本地 role 表，不再实时请求 1999 接口，
因此上游离线或不启动时服务仍可正常使用。上游有变更时重新执行本脚本即可。

接口：GET {R1999_ARCHIVE_API_BASE}/role/info?type=all&field_type=all
默认 base 为 http://127.0.0.1:1999，可用环境变量 R1999_ARCHIVE_API_BASE 覆盖。

用法：
  python scripts/sync_upstream.py
  python scripts/sync_upstream.py --dry-run
  python scripts/sync_upstream.py --base-url http://127.0.0.1:1999
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.db import connect, init_db, now_iso  # noqa: E402

DEFAULT_BASE = "http://127.0.0.1:1999"
ROLE_PATH = "/role/info?type=all&field_type=all"


def fetch_roles(base_url: str, timeout: int = 20) -> list[dict]:
    url = base_url.rstrip("/") + ROLE_PATH
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") not in (None, 200):
        raise RuntimeError(f"上游接口返回错误: {payload.get('msg') or payload}")
    roles = (payload.get("data") or {}).get("role_list")
    if not isinstance(roles, list):
        raise RuntimeError("上游接口返回格式异常：缺少 data.role_list")
    return roles


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url",
                    default=os.environ.get("R1999_ARCHIVE_API_BASE") or DEFAULT_BASE)
    ap.add_argument("--dry-run", action="store_true", help="只拉取并打印统计，不写库")
    ap.add_argument("--timeout", type=int, default=20)
    args = ap.parse_args()

    try:
        raw = fetch_roles(args.base_url, timeout=args.timeout)
    except Exception as e:
        print(f"拉取失败（{args.base_url}）：{e}")
        print("请确认上游 1999 服务已启动，或用 --base-url / R1999_ARCHIVE_API_BASE 指定地址。")
        return 1

    rows = []
    now = now_iso()
    for item in raw:
        try:
            rid = int(item["id"])
            name = str(item.get("name") or "").strip()
        except Exception:
            continue
        if not name:
            continue
        rows.append((
            rid, name,
            item.get("camp") or "", item.get("race") or "", item.get("tags") or "",
            item.get("status"), item.get("created_time"), item.get("updated_time"), now,
        ))

    print(f"上游返回角色 {len(raw)} 条，有效 {len(rows)} 条"
          + (f"（示例：{rows[0][0]} {rows[0][1]}）" if rows else ""))
    if args.dry_run:
        return 0

    conn = init_db()
    try:
        with conn:
            conn.executemany(
                "INSERT INTO role(id, name, camp, race, tags, status, created_time,"
                " updated_time, synced_at) VALUES (?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET name=excluded.name, camp=excluded.camp,"
                " race=excluded.race, tags=excluded.tags, status=excluded.status,"
                " created_time=excluded.created_time, updated_time=excluded.updated_time,"
                " synced_at=excluded.synced_at",
                rows,
            )
        total = conn.execute("SELECT COUNT(*) FROM role").fetchone()[0]
    finally:
        conn.close()
    print(f"已写入 role 表：本次 {len(rows)} 条，表内共 {total} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
