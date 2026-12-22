"""视觉编码器抽象层。

设计要点：
  - 统一接口，屏蔽 CCIP 与 DINOv2 的差异
  - 显式声明 score_type，因为两者方向相反：
      CCIP   输出差异度，越小越像
      DINOv2 输出余弦相似度，越大越像
    聚合与阈值判断都依赖这个方向，写死会出大错。
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np
from PIL import Image


class BaseEncoder(ABC):
    """编码器基类。"""

    #: 用于特征库版本校验的标识
    name: str = ""
    #: "difference_lower_better" 或 "cosine_higher_better"
    score_type: str = ""

    @abstractmethod
    def encode(self, images: list) -> np.ndarray:
        """把一批图片编码为定长向量。

        Args:
            images: PIL.Image 列表，或图片路径列表

        Returns:
            shape=(N, D) 的 float32 数组，已 L2 归一化
        """

    def encode_one(self, image) -> np.ndarray:
        return self.encode([image])[0]

    @abstractmethod
    def describe(self) -> dict:
        """返回用于版本校验的元信息。"""


# CLIP 归一化参数（与 imgutils.metrics.ccip._normalize 默认值一致）
_CCIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32).reshape(3, 1, 1)
_CCIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32).reshape(3, 1, 1)
_CCIP_DEFAULT_THRESHOLD = 0.17847511429108218
_CCIP_REPO_CACHE = "models--deepghs--ccip_onnx"
_CCIP_COMMIT = "eb2acdd29af1703388d3d0c04221add322bc9110"
_CCIP_BATCH = max(1, int(os.environ.get("RE1999_CCIP_BATCH", "8")))


def _to_pil_rgb(image) -> Image.Image:
    if hasattr(image, "convert"):
        im = image
    else:
        im = Image.open(image)
    return im.convert("RGB") if im.mode != "RGB" else im


def _ccip_preprocess(image, size: int) -> np.ndarray:
    """与 imgutils.metrics.ccip._preprocess_image 完全一致：
    PIL BILINEAR 直接拉伸到 size×size → CHW float32 / 255 → CLIP 归一化。
    """
    im = _to_pil_rgb(image).resize((size, size), resample=Image.BILINEAR)
    data = np.asarray(im).transpose(2, 0, 1).astype(np.float32) / 255.0
    return (data - _CCIP_MEAN) / _CCIP_STD


class CCIPEncoder(BaseEncoder):
    """CCIP（Contrastive Anime Character Image Pre-Training）。

    专为「两张图里的动漫角色是否同一人」训练，是本项目的主力方案。
    直接调用 ONNX Runtime 加载 hf_cache 中的 model_feat.onnx，
    不经过 imgutils，运行时不导入 torch（省约 650MB 内存与 5 秒启动）。
    """

    name = "ccip"
    score_type = "difference_lower_better"

    def __init__(self, model: str = "ccip-caformer-24-randaug-pruned", size: int = 384):
        import json

        from src.onnx_runtime import create_session, resolve_hf_file

        self.model = model
        self.size = size
        model_path = resolve_hf_file(_CCIP_REPO_CACHE, f"{model}/model_feat.onnx", _CCIP_COMMIT)
        self.session = create_session(model_path)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        # 阈值与 imgutils ccip_default_threshold 同源：模型目录下的 metrics.json
        self.threshold = _CCIP_DEFAULT_THRESHOLD
        try:
            metrics_path = resolve_hf_file(_CCIP_REPO_CACHE, f"{model}/metrics.json", _CCIP_COMMIT)
            with metrics_path.open(encoding="utf-8") as fh:
                self.threshold = float(json.load(fh)["threshold"])
        except Exception:
            pass

    def encode(self, images: list) -> np.ndarray:
        if not images:
            return np.zeros((0, 768), dtype=np.float32)
        # 分块推理：批内一次前向，块大小限制在 8，控制大图集/2G 服务器的峰值内存
        outs: list[np.ndarray] = []
        for start in range(0, len(images), _CCIP_BATCH):
            chunk = images[start:start + _CCIP_BATCH]
            batch = np.stack([_ccip_preprocess(im, self.size) for im in chunk]).astype(np.float32)
            arr = self.session.run([self.output_name], {self.input_name: batch})[0]
            outs.append(np.asarray(arr, dtype=np.float32))
        arr = np.concatenate(outs, axis=0)
        # CCIP 内部已归一化，这里再兜一次底
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (arr / norms).astype(np.float32)

    def describe(self) -> dict:
        return {
            "encoder": self.name,
            "model": self.model,
            "size": self.size,
            "score_type": self.score_type,
            "threshold": self.threshold,
        }


class Dinov2Encoder(BaseEncoder):
    """DINOv2-base 冻结特征，作对照组。

    预处理尺寸必须按实现区分（此处用 timm）：

      timm  vit_base_patch14_dinov2.lvd142m
            input_size = 518×518，bicubic，ImageNet mean/std，crop_pct=1.0
      HF    facebook/dinov2-base
            preprocessor: 短边 256 → 中心裁 224×224

    两者是不同实现，权重与预处理不可混用。
    用 timm 却按 224 预处理，会与 patch14 的位置编码不匹配。
    """

    name = "dinov2"
    score_type = "cosine_higher_better"

    def __init__(self, model_name: str = "vit_base_patch14_dinov2.lvd142m",
                 img_size: int = 518):
        import timm
        import torch

        self.model_name = model_name
        self.img_size = img_size
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = timm.create_model(model_name, pretrained=True, num_classes=0)
        self.model = self.model.eval().to(self.device)

        cfg = timm.data.resolve_data_config({}, model=self.model)
        cfg["input_size"] = (3, img_size, img_size)
        self.transform = timm.data.create_transform(**cfg)

    def encode(self, images: list) -> np.ndarray:
        import torch

        tensors = []
        for im in images:
            if not hasattr(im, "convert"):
                from PIL import Image

                im = Image.open(im)
            tensors.append(self.transform(im.convert("RGB")))
        batch = torch.stack(tensors).to(self.device)
        with torch.no_grad():
            feats = self.model(batch).float().cpu().numpy()
        norms = np.linalg.norm(feats, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (feats / norms).astype(np.float32)

    def describe(self) -> dict:
        return {
            "encoder": self.name,
            "model": self.model_name,
            "size": self.img_size,
            "score_type": self.score_type,
            "threshold": None,
        }


def build_encoder(cfg: dict) -> BaseEncoder:
    e = cfg.get("encoder", {})
    name = e.get("name", "ccip")
    if name == "ccip":
        return CCIPEncoder(model=e.get("model", "ccip-caformer-24-randaug-pruned"),
                           size=int(e.get("size", 384)))
    if name == "dinov2":
        return Dinov2Encoder(
            model_name=e.get("model", "vit_base_patch14_dinov2.lvd142m"),
            img_size=int(e.get("size", 518)),
        )
    raise SystemExit(f"未知 encoder: {name}")


# ---------------------------------------------------------------------------
# 打分：统一把「向量距离」转成「分数 + 方向」
# ---------------------------------------------------------------------------

def pair_scores(mat: np.ndarray, score_type: str) -> np.ndarray:
    """把编码器输出的相似度矩阵转成可直接比较的分数。

    Args:
        mat: (N, M) 的余弦相似度矩阵（两者 encode 都返回 L2 归一化向量，
             因此点积即余弦相似度）
        score_type: 见 BaseEncoder.score_type

    Returns:
        同形状分数矩阵。CCIP 下为差异度（小=像），DINOv2 下为相似度（大=像）。
    """
    if score_type == "difference_lower_better":
        # 余弦相似度 1.0 表示最像，转成 0.0
        return (1.0 - mat).astype(np.float32)
    return mat.astype(np.float32)


def better(a: float, b: float, score_type: str) -> bool:
    """a 是否比 b 更「像」。"""
    return a < b if score_type == "difference_lower_better" else a > b


def best_of(values, score_type: str):
    """取最像的那个值。"""
    if not values:
        return None
    return min(values) if score_type == "difference_lower_better" else max(values)
