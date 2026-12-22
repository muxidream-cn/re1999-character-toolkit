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
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.db import init_db  # noqa: E402
from src.roles_sync import (  # noqa: E402
    DEFAULT_BASE,
    fetch_roles as _fetch_roles,
    normalize_roles,
    sync_roles,
)


def fetch_roles(base_url: str, timeout: int = 20) -> list[dict]:
    return _fetch_roles(base_url, timeout=timeout)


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

    rows = normalize_roles(raw)

    print(f"上游返回角色 {len(raw)} 条，有效 {len(rows)} 条"
          + (f"（示例：{rows[0][0]} {rows[0][1]}）" if rows else ""))
    if args.dry_run:
        return 0

    init_db().close()
    res = sync_roles(args.base_url, timeout=args.timeout)
    print(f"已写入 role 表：本次 {res['valid']} 条，表内共 {res['total']} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
