#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建识别模型包并刷新发布清单（本地维护入口）。

产物分三处：
  1. `reports/`（入库）：训练结果 report.md / metrics.json / predictions.json
  2. `dist/manifest.json`（入库）：发布清单（含模型元信息 model 字段）
  3. `release/`（不入库）：本次可上传到 GitHub Release 的文件（清单、报告、识别模型文件）

模型二进制（ONNX 与 review_model/*）不随仓库分发：
  - ONNX 由 manifest 指向 HuggingFace 固定提交地址（见 scripts/fetch_models.py），
    本脚本从本地 hf_cache 读取它们计算大小与 SHA256；
  - 识别模型文件（review_embeddings.f32 / review_labels.json）打包为平铺的
    release 资产名，manifest 中写入锁定本版本 tag 的绝对下载地址；客户端从
    `releases/latest/download/manifest.json` 获取最新清单，再按清单内版本化
    地址下载资产。创建 Release 后运行
    `python scripts/build_model_pack.py --upload v<版本号>` 用 gh 上传即可。

版本号读取根目录 package.json 的 version；模型目录固定 `artifacts/review_model`，
不再使用 v1/v2/v3 命名。

用法：
  python scripts/build_model_pack.py
  python scripts/build_model_pack.py --upload v0.1.0
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np  # noqa: E402

REPO_SLUG = "muxidream-cn/re1999-character-toolkit"
HF_ENDPOINT = "https://hf-mirror.com"

# 上游 ONNX 模型（固定提交；与 scripts/fetch_models.py 一致）
ONNX_MODELS = [
    {
        "path": "models/head_detect_v2.0_s/model.onnx",
        "repo": "deepghs/anime_head_detection",
        "cache_repo": "models--deepghs--anime_head_detection",
        "commit": "06604feee81983792a57c21081e539c0ae229833",
        "remote_path": "head_detect_v2.0_s/model.onnx",
    },
    {
        "path": "models/ccip-caformer-24-randaug-pruned/model_feat.onnx",
        "repo": "deepghs/ccip_onnx",
        "cache_repo": "models--deepghs--ccip_onnx",
        "commit": "eb2acdd29af1703388d3d0c04221add322bc9110",
        "remote_path": "ccip-caformer-24-randaug-pruned/model_feat.onnx",
    },
]

# (包内相对路径, GitHub Release 平铺资产名)；文件名保持一致，仅包内多一层 review_model/
REVIEW_FILES = [
    ("review_model/review_embeddings.f32", "review_embeddings.f32"),
    ("review_model/review_labels.json", "review_labels.json"),
]

RELEASE_REPORTS = ["report.md", "metrics.json", "predictions.json"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_version(arg_version: str | None) -> str:
    if arg_version:
        return arg_version.lstrip("v")
    pkg = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))
    return str(pkg["version"])


def resolve_onnx_path(item: dict) -> Path:
    base = PROJECT_ROOT / "hf_cache" / "hub" / item["cache_repo"]
    candidate = base / "snapshots" / item["commit"] / item["remote_path"]
    if candidate.exists():
        return candidate
    ref = base / "refs" / "main"
    if ref.exists():
        c = base / "snapshots" / ref.read_text(encoding="utf-8").strip() / item["remote_path"]
        if c.exists():
            return c
    raise SystemExit(
        f"缺少 ONNX 模型: {candidate}\n请先运行 python scripts/fetch_models.py 下载模型。")


def resolve_threshold(model_dir: Path) -> float:
    cfg = PROJECT_ROOT / "configs" / "default.yaml"
    if cfg.exists():
        m = re.search(r"threshold:\s*([0-9.]+)", cfg.read_text(encoding="utf-8"))
        if m:
            return float(m.group(1))
    return 0.178475


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=None, help="默认取根目录 package.json 的 version")
    ap.add_argument("--model-dir", default="artifacts/review_model")
    ap.add_argument("--out", default="release")
    ap.add_argument("--reports-dir", default="reports")
    ap.add_argument("--base-url", default=None,
                    help="默认 https://github.com/<repo>/releases/download/v<version>/")
    ap.add_argument("--upload", metavar="TAG", default=None,
                    help="创建 Release 后，用 gh 把识别模型文件上传到指定 tag")
    args = ap.parse_args()

    version = read_version(args.version)
    tag = f"v{version}"
    base_url = (args.base_url or
                f"https://github.com/{REPO_SLUG}/releases/download/{tag}/").rstrip("/") + "/"
    model_dir = PROJECT_ROOT / args.model_dir
    reports_dir = PROJECT_ROOT / args.reports_dir
    out_dir = PROJECT_ROOT / args.out

    embeddings_path = model_dir / "embeddings.npy"
    labels_path = model_dir / "labels.json"
    if not embeddings_path.exists() or not labels_path.exists():
        raise SystemExit(
            f"缺少训练产物: {embeddings_path} / {labels_path}\n"
            "请先运行 python scripts/train_from_review.py 生成 artifacts/review_model。")

    # 1. 训练结果文件入库 reports/
    reports_dir.mkdir(parents=True, exist_ok=True)
    for name in RELEASE_REPORTS:
        src = model_dir / name
        if not src.exists():
            raise SystemExit(f"缺少训练结果文件: {src}")
        shutil.copy2(src, reports_dir / name)

    # 2. 整理 review_model 文件
    raw_labels = json.loads(labels_path.read_text(encoding="utf-8"))
    if not isinstance(raw_labels, list) or not raw_labels:
        raise SystemExit("labels.json 为空或格式不正确")
    labels = []
    for idx, item in enumerate(raw_labels):
        if "role_id" not in item or "crop_id" not in item:
            raise SystemExit(f"labels.json 第 {idx + 1} 条缺少 role_id / crop_id")
        labels.append({"role_id": int(item["role_id"]), "crop_id": int(item["crop_id"])})

    arr = np.load(embeddings_path)
    if arr.ndim != 2 or arr.shape[0] != len(labels):
        raise SystemExit(f"embeddings 形状 {arr.shape} 与 labels 条数 {len(labels)} 不一致")
    rows, dim = arr.shape
    emb_bytes = np.ascontiguousarray(arr).astype("<f4").tobytes()

    metrics = json.loads((model_dir / "metrics.json").read_text(encoding="utf-8"))
    model_meta = {
        "encoder": "ccip-caformer-24-randaug-pruned",
        "dim": int(dim),
        "nVectors": int(rows),
        "threshold": resolve_threshold(model_dir),
        "builtAt": metrics.get("built_at"),
        "headModel": "head_detect_v2.0_s",
        "ccipSize": 384,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    assets: dict[str, Path] = {
        rel_path: out_dir / asset_name for rel_path, asset_name in REVIEW_FILES
    }
    assets["review_model/review_embeddings.f32"].write_bytes(emb_bytes)
    assets["review_model/review_labels.json"].write_text(
        json.dumps(labels, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    # 3. 生成唯一清单（path 为包内路径；识别文件 url 锁定本版本 tag，ONNX 指向 HF 固定提交）
    files = []
    total_bytes = 0
    for item in ONNX_MODELS:
        src = resolve_onnx_path(item)
        size = src.stat().st_size
        sha = sha256_file(src)
        total_bytes += size
        files.append({
            "path": item["path"],
            "url": f"{HF_ENDPOINT}/{item['repo']}/resolve/{item['commit']}/{item['remote_path']}",
            "bytes": size,
            "sha256": sha,
        })
    for rel_path, asset_name in REVIEW_FILES:
        p = assets[rel_path]
        size = p.stat().st_size
        sha = sha256_file(p)
        total_bytes += size
        files.append({
            "path": rel_path,
            "url": f"{base_url}{asset_name}",
            "bytes": size,
            "sha256": sha,
        })

    generated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    manifest = {
        "version": version,
        "generatedAt": generated_at,
        "totalBytes": total_bytes,
        "model": model_meta,
        "files": [
            {"path": f["path"], "url": f["url"],
             "bytes": f["bytes"], "sha256": f["sha256"]}
            for f in files
        ],
    }
    dist_dir = PROJECT_ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (dist_dir / "manifest.json").write_text(text, encoding="utf-8")
    (out_dir / "manifest.json").write_text(text, encoding="utf-8")

    # 4. release/ 里放报告与训练结果文件
    for name in RELEASE_REPORTS:
        shutil.copy2(reports_dir / name, out_dir / name)

    print(f"版本 {version}（tag {tag}）")
    for f in files:
        print(f"  - {f['path']}  {f['bytes'] / 1048576:.2f} MB  sha256={f['sha256'][:12]}…")
    print(f"清单已写入 dist/ 与 {out_dir}/，训练结果已同步 {reports_dir}/")

    if args.upload:
        upload_tag = args.upload
        targets = [str(out_dir / asset) for _, asset in REVIEW_FILES]
        cmd = ["gh", "release", "upload", upload_tag, *targets, "--clobber"]
        print("上传识别模型文件:", " ".join(cmd))
        rc = subprocess.call(cmd)
        if rc != 0:
            print("上传失败：请确认已安装 gh、已登录且有仓库写权限，并已创建对应 Release")
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
