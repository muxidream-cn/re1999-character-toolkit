#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CI 发布准备：校验 tag/版本/清单一致，把 Release 资产汇总到 --out 目录。

只搬运文本资产（清单、巡检报告、训练结果文件）；模型二进制不随仓库分发，
由维护者在创建 Release 后用 scripts/build_model_pack.py --upload 上传。

用法：
  python scripts/prepare_release.py --tag v0.1.0 \
      --out release --notes-out release-notes.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

RELEASE_FILES = ["manifest.json", "report.md", "metrics.json", "predictions.json"]
REVIEW_ASSETS = ("review_embeddings.f32", "review_labels.json")


def extract_changelog(text: str, tag: str) -> str:
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(rf"^##\s+{re.escape(tag)}\s*$", line.strip()):
            start = i + 1
            break
    if start is None:
        return ""
    end = len(lines)
    for j in range(start, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return "\n".join(lines[start:end]).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY")
                    or "muxidream-cn/re1999-character-toolkit")
    ap.add_argument("--out", default="release")
    ap.add_argument("--notes-out", default="release-notes.md")
    args = ap.parse_args()

    version = str(json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))["version"])
    tag = args.tag.strip()
    if tag != f"v{version}":
        raise SystemExit(f"tag {tag} 与 package.json 版本 v{version} 不一致")

    dist = PROJECT_ROOT / "dist"
    data = json.loads((dist / "manifest.json").read_text(encoding="utf-8"))
    if str(data.get("version")) != version:
        raise SystemExit(
            f"manifest.json 的 version={data.get('version')} 与 package.json={version} 不一致；"
            "请先运行 python scripts/build_model_pack.py 刷新清单")
    model_meta = data.get("model") or {}
    for key in ("encoder", "dim", "nVectors", "threshold"):
        if key not in model_meta:
            raise SystemExit(f"manifest.json 的 model 字段缺少 {key}")
    prefix = f"https://github.com/{args.repo}/releases/download/{tag}/"
    release_assets = set()
    for f in data.get("files", []):
        url = str(f.get("url", ""))
        if not url.startswith(("https://", "http://")):
            raise SystemExit(f"manifest.json 中 {f.get('path')} 的下载地址不是绝对地址: {url}")
        if "/releases/download/" in url:
            if not url.startswith(prefix):
                raise SystemExit(
                    f"manifest.json 中 {f.get('path')} 的下载地址不是当前仓库/标签: {url}")
            asset = url[len(prefix):]
            if "/" in asset or "\\" in asset or asset in (".", ".."):
                raise SystemExit(f"manifest.json 中 {f.get('path')} 的资产名不合法: {asset}")
            release_assets.add(asset)
    if release_assets != set(REVIEW_ASSETS):
        raise SystemExit(
            f"manifest.json 的 Release 资产应为 {set(REVIEW_ASSETS)}，实际为 {release_assets}；"
            "请先运行 python scripts/build_model_pack.py 刷新清单")

    out = PROJECT_ROOT / args.out
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name in RELEASE_FILES:
        src = dist / name
        if not src.exists():
            src = PROJECT_ROOT / "reports" / name
        if not src.exists():
            raise SystemExit(f"缺少发布文件: {name}")
        shutil.copy2(src, out / name)

    changelog = PROJECT_ROOT / "CHANGELOG.md"
    notes = ""
    if changelog.exists():
        notes = extract_changelog(changelog.read_text(encoding="utf-8"), tag)
    if not notes:
        print(f"::warning::CHANGELOG.md 中没有找到 {tag} 段落")
        notes = f"详见仓库 CHANGELOG.md（{tag}）。"
    (PROJECT_ROOT / args.notes_out).write_text(notes + "\n", encoding="utf-8")

    print(f"Release {tag} 资产：")
    for p in sorted(out.iterdir()):
        print(f"  - {p.name}  {p.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
