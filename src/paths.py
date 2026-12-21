#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目级路径与第三方库环境设置。

重要：必须在 import imgutils / huggingface_hub 之前设置 HF_HOME。
默认会写 C:\\Users\\<user>\\.cache\\huggingface，实测会被安全软件拒绝
（PermissionError: [WinError 5] 拒绝访问）。

数据目录布局（data/，可用环境变量 R1999_DATA_DIR 指向打包好的数据目录）：

  data/
  ├─ recognition.db            SQLite 数据库
  └─ images/
     ├─ art/official_art/...    官方立绘
     ├─ scene/vendor_cg/...     第三方 CG
     ├─ scene/wallpaper_total/  全量壁纸
     └─ crops/                  头部裁图（head_crop.crop_path 文件名）
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

HF_CACHE = PROJECT_ROOT / "hf_cache"
HF_CACHE.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", str(HF_CACHE))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# 强制离线：imgutils 的检测器首次调用会去 HF API 列模型；被 429 限流时抛异常，
# 会被误判成「0 个头」。模型已缓存在 hf_cache，离线模式只用本地文件。
# 如需在线下载模型，先运行 scripts/fetch_models.py，或设 HF_HUB_OFFLINE=0。
os.environ.setdefault("HF_HUB_OFFLINE", "1")


def _data_dir() -> Path:
    raw = os.environ.get("R1999_DATA_DIR")
    if not raw:
        return PROJECT_ROOT / "data"
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (PROJECT_ROOT / p)


DATA_DIR = _data_dir()
IMAGES_DIR = DATA_DIR / "images"
CROPS_DIR = IMAGES_DIR / "crops"
ANNOT_DIR = DATA_DIR / "annotations"
LABELS_CSV = ANNOT_DIR / "image_labels.csv"

ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
INDEX_DIR = ARTIFACTS_DIR / "index"
EVAL_DIR = ARTIFACTS_DIR / "evaluation"

# 受限环境下 %TEMP% 可能不可写，tempfile.gettempdir() 会回退到 cwd，
# 导致 imgutils -> torchvision -> torch 导入时在项目根留下空的
# torchinductor_<user>/ 目录。把 PyTorch Inductor 缓存固定到 artifacts/ 下。
TORCH_CACHE = ARTIFACTS_DIR / "torchinductor"
TORCH_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("TORCHINDUCTOR_CACHE_DIR", str(TORCH_CACHE))

CONFIGS_DIR = PROJECT_ROOT / "configs"


def resolve_path(raw: str | Path) -> Path:
    """把配置/脚本里的路径解析为 Path：绝对路径原样返回，相对路径相对项目根。"""
    p = Path(raw)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def resolve_image_path(raw: str | Path) -> Path:
    """解析 image.abs_path：相对数据目录（images/...）；兼容旧库的绝对路径。"""
    p = Path(raw)
    if p.is_absolute():
        return p
    return DATA_DIR / p


def load_config(path: str | Path | None = None) -> dict:
    """读取 YAML 配置。未安装 pyyaml 时给出明确提示。"""
    import yaml  # 延迟导入

    cfg_path = Path(path) if path else CONFIGS_DIR / "default.yaml"
    if not cfg_path.exists():
        raise SystemExit(f"配置文件不存在: {cfg_path}")
    with cfg_path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)
