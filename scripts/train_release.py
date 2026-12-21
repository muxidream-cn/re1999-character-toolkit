#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键重训并生成可直接使用的 release 产物。

流程：
  1. scripts/train_from_review.py  -> 训练中间产物（artifacts/review_model/）
  2. scripts/build_model_pack.py   -> release/：
       manifest.json（含 model 元信息与下载地址）
       report.md / metrics.json / predictions.json（训练报告与结果）
       review_embeddings.f32 / review_labels.json（供服务直接加载的模型向量与标签）
     同时同步 dist/manifest.json 与 reports/。

服务配置 `review_model.dir: release`，训练完重启服务即使用新向量。
Windows 下也可双击根目录 start_train.bat。

用法：
  python scripts/train_release.py
  python scripts/train_release.py --splits 5 --batch 32
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 防止双击 bat 或直接用系统 Python 启动时缺少 numpy 等依赖：
# 若项目 .venv 存在，强制用它重新执行本脚本（含透传参数）。
if sys.platform == "win32":
    _venv_py = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if _venv_py.exists() and Path(sys.executable).resolve() != _venv_py.resolve():
        os.execv(str(_venv_py), [str(_venv_py), str(Path(__file__).resolve()), *sys.argv[1:]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", type=int, default=5, help="GroupKFold 折数（默认 5）")
    ap.add_argument("--batch", type=int, default=32, help="编码批大小（默认 32）")
    ap.add_argument("--model-dir", default="artifacts/review_model",
                    help="训练中间目录（默认 artifacts/review_model）")
    ap.add_argument("--release-dir", default="release", help="最终产物目录（默认 release）")
    ap.add_argument("--version", default=None, help="清单版本号（默认取 package.json）")
    ap.add_argument("--no-encode-cache", action="store_true",
                    help="忽略裁图向量缓存，全部重新编码")
    args = ap.parse_args()

    py = sys.executable
    train = PROJECT_ROOT / "scripts" / "train_from_review.py"
    pack = PROJECT_ROOT / "scripts" / "build_model_pack.py"

    cmd_train = [py, str(train), "--out", args.model_dir,
                 "--splits", str(args.splits), "--batch", str(args.batch)]
    if args.no_encode_cache:
        cmd_train.append("--no-encode-cache")
    cmd_pack = [py, str(pack), "--model-dir", args.model_dir,
                "--out", args.release_dir]
    if args.version:
        cmd_pack += ["--version", args.version]

    print("[train_release] 1/2 训练:", " ".join(cmd_train), flush=True)
    rc = subprocess.call(cmd_train)
    if rc != 0:
        print(f"[train_release] 训练失败（exit {rc}）", file=sys.stderr)
        return rc

    print("[train_release] 2/2 打包 release:", " ".join(cmd_pack), flush=True)
    rc = subprocess.call(cmd_pack)
    if rc != 0:
        print(f"[train_release] 打包失败（exit {rc}）", file=sys.stderr)
        return rc

    out = PROJECT_ROOT / args.release_dir
    print(f"[train_release] 完成，产物在 {out}；重启服务即生效", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
