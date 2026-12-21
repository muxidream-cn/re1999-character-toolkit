#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载识别所需的 ONNX 模型到项目内 hf_cache（固定提交 + SHA256 校验）。

模型文件不随仓库分发，首次使用或 CI 构建前运行本脚本。下载地址默认走
hf-mirror，可用 --endpoint 或环境变量 HF_ENDPOINT 指向 huggingface.co 镜像。

用法：
  python scripts/fetch_models.py
  python scripts/fetch_models.py --force
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

HF_HUB_DIR = PROJECT_ROOT / "hf_cache" / "hub"

# 固定提交与 SHA256（与 dist/manifest.json 保持一致）
MODELS = [
    {
        "repo": "deepghs/anime_head_detection",
        "cache_repo": "models--deepghs--anime_head_detection",
        "commit": "06604feee81983792a57c21081e539c0ae229833",
        "remote_path": "head_detect_v2.0_s/model.onnx",
        "sha256": "6679f9b71192298bbf174d82e9e5581c3237b0c3dc67deace7cdbf686b070a00",
        "bytes": 44585386,
    },
    {
        "repo": "deepghs/ccip_onnx",
        "cache_repo": "models--deepghs--ccip_onnx",
        "commit": "eb2acdd29af1703388d3d0c04221add322bc9110",
        "remote_path": "ccip-caformer-24-randaug-pruned/model_feat.onnx",
        "sha256": "4ea118d16496274f4f6e08d3afc768cc592389e8f7f32f8732ce2215c228ac5f",
        "bytes": 150248245,
    },
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def target_path(item: dict) -> Path:
    return (HF_HUB_DIR / item["cache_repo"] / "snapshots" / item["commit"]
            / item["remote_path"])


def download(url: str, dest: Path, expected: int | None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "re1999-character-toolkit"})
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as fh:
        done = 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if expected:
                pct = done * 100 / expected
                print(f"\r  {dest.name}: {done / 1048576:6.1f} / {expected / 1048576:.1f} MB ({pct:5.1f}%)",
                      end="", flush=True)
    print()
    os.replace(tmp, dest)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default=os.environ.get("HF_ENDPOINT", "https://hf-mirror.com"))
    ap.add_argument("--force", action="store_true", help="即使本地校验通过也重新下载")
    args = ap.parse_args()
    endpoint = args.endpoint.rstrip("/")

    ok = True
    for item in MODELS:
        dest = target_path(item)
        ref = HF_HUB_DIR / item["cache_repo"] / "refs" / "main"
        if dest.exists() and not args.force:
            got = sha256_file(dest)
            if got == item["sha256"]:
                print(f"[ok] {item['remote_path']} 已存在且 SHA256 匹配")
                ref.parent.mkdir(parents=True, exist_ok=True)
                ref.write_text(item["commit"], encoding="utf-8")
                continue
            print(f"[warn] {dest} SHA256 不匹配，重新下载")
        url = f"{endpoint}/{item['repo']}/resolve/{item['commit']}/{item['remote_path']}"
        print(f"[get] {url}")
        try:
            download(url, dest, item["bytes"])
        except Exception as e:
            print(f"[fail] 下载失败: {e}")
            ok = False
            continue
        got = sha256_file(dest)
        if got != item["sha256"]:
            print(f"[fail] SHA256 校验失败: 期望 {item['sha256']}，实际 {got}")
            ok = False
            continue
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(item["commit"], encoding="utf-8")
        print(f"[ok] {item['remote_path']} 校验通过 ({dest.stat().st_size} bytes)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
