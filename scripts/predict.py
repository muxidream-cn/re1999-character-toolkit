"""识别一张图片里的角色。

用法：
  python scripts/predict.py "D:\\some\\image.jpg"
  python scripts/predict.py image1.jpg image2.jpg --json
  python scripts/predict.py --sample 5          # 从索引里随机抽样自测
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import argparse
import json
import random

from src.detect import cropper_from_config
from src.encoders import build_encoder
from src.paths import IMAGES_DIR, PROJECT_ROOT, load_config
from src.retrieval.feature_store import FeatureIndex
from src.retrieval.search import search


def predict_one(index: FeatureIndex, encoder, cropper, image_path: Path,
                top_k: int, threshold: float | None, min_margin: float | None):
    img, status = cropper.crop(image_path)
    vec = encoder.encode_one(img)
    return search(index, vec, top_k=top_k, threshold=threshold,
                  min_margin=min_margin, crop_status=status)


def render(pred, image_name: str) -> str:
    lines = [f"\n图片: {image_name}"]
    lines.append(f"  裁剪: {pred.crop_status}   判定: {pred.status}")
    if pred.reason:
        lines.append(f"  说明: {pred.reason}")
    # 最核心的两个字段，直接给接口用
    if pred.top_role:
        conf = "" if pred.top_confidence_percent is None else \
            f"   置信度: {pred.top_confidence_percent}%"
        lines.append(f"  ★ 最像的角色: {pred.top_role}   相似度: {pred.top_similarity_percent}%{conf}")
    if pred.candidates:
        lines.append("  候选（按相似度）：")
        for i, c in enumerate(pred.candidates, 1):
            mark = "→" if i == 1 else " "
            conf = "" if c.confidence_percent is None else f"  置信度={c.confidence_percent:>5.1f}%"
            lines.append(f"   {mark} {i}. {c.role_name:<12} "
                         f"相似度={c.similarity_percent:>5.1f}%{conf}"
                         f"  参考图={c.matched_rel_path}")
    if pred.margin is not None:
        lines.append(f"  Top1-Top2 差距: {pred.margin:.4f}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="识别图片中的角色")
    ap.add_argument("images", nargs="*", help="待识别的图片路径")
    ap.add_argument("--config", default=None)
    ap.add_argument("--index-dir", default=None)
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--top-k", type=int, default=None)
    ap.add_argument("--sample", type=int, default=0,
                    help="不传图片时，从索引随机抽 N 张自测")
    ap.add_argument("--threshold", type=float, default=None,
                    help="覆盖配置中的阈值")
    ap.add_argument("--min-margin", type=float, default=None,
                    help="Top1 与 Top2 的最小差距，低于此判为 low_confidence")
    args = ap.parse_args()

    cfg = load_config(args.config)
    index_dir = Path(args.index_dir) if args.index_dir else PROJECT_ROOT / cfg["index"]["dir"]

    index = FeatureIndex.load(index_dir)
    encoder = build_encoder(cfg)
    cropper = cropper_from_config(cfg)

    crop_mode = "head_crop" if cfg.get("detect", {}).get("enabled", True) else "whole_image"
    # 索引与查询必须同一向量空间，否则结果无意义
    index.assert_compatible(encoder.describe(), crop_mode)

    threshold = args.threshold
    if threshold is None:
        threshold = index.meta.threshold
    top_k = args.top_k or int(cfg.get("predict", {}).get("top_k", 3))

    targets: list[Path] = [Path(p) for p in args.images]
    if not targets and args.sample:
        rng = random.Random()
        pool = list(index.entries)
        rng.shuffle(pool)
        for e in pool[: args.sample]:
            parts = e.rel_path.split("|", 2)
            if len(parts) == 3:
                cat, src, sub = parts
                if src == "wallpaper_total" and sub.startswith("wp/"):
                    sub = sub[3:]
                elif src == "vendor_cg" and sub.startswith("cg/"):
                    sub = sub[3:]
                targets.append(IMAGES_DIR / cat / src / sub)
            else:
                targets.append(PROJECT_ROOT / e.rel_path)
    if not targets:
        ap.error("请提供图片路径，或使用 --sample N 自测")

    out = []
    for p in targets:
        if not p.exists():
            print(f"跳过（不存在）: {p}")
            continue
        pred = predict_one(index, encoder, cropper, p, top_k, threshold, args.min_margin)
        if args.json:
            out.append({"image": str(p), **pred.to_dict()})
        else:
            print(render(pred, p.name))

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
