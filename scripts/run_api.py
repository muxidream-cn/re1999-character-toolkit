#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启动识别 API 与审批页。

用法：
  python scripts/run_api.py
  python scripts/run_api.py --port 8001
  python scripts/run_api.py --host 0.0.0.0    # 局域网访问（默认仅本机）
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
import os

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", str(PROJECT_ROOT / "hf_cache"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--reload", action="store_true")
    args = ap.parse_args()

    import uvicorn

    print("=" * 58)
    print("角色识别与复核服务")
    print("=" * 58)
    print(f"地址: http://{args.host}:{args.port}/")
    print("API 文档: /docs")
    print()
    print("首次请求会加载模型（约 6 秒），请稍候")
    print("按 Ctrl+C 停止")
    print("=" * 58)

    uvicorn.run(
        "src.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        app_dir=str(PROJECT_ROOT),
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
