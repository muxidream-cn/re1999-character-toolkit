"""视觉编码器抽象层。

设计要点：
  - 统一接口，屏蔽 CCIP 与 DINOv2 的差异
  - 显式声明 score_type，因为两者方向相反：
      CCIP   输出差异度，越小越像
      DINOv2 输出余弦相似度，越大越像
    聚合与阈值判断都依赖这个方向，写死会出大错。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np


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


class CCIPEncoder(BaseEncoder):
    """CCIP（Contrastive Anime Character Image Pre-Training）。

    专为「两张图里的动漫角色是否同一人」训练，是本项目的主力方案。
    通过 imgutils 调用，底层是 ONNX。
    """

    name = "ccip"
    score_type = "difference_lower_better"

    def __init__(self, model: str = "ccip-caformer-24-randaug-pruned", size: int = 384):
        self.model = model
        self.size = size
        # 触发模型加载，让失败尽早暴露
        from imgutils.metrics import ccip_default_threshold

        self.threshold = float(ccip_default_threshold(model))

    def encode(self, images: list) -> np.ndarray:
        from imgutils.metrics import ccip_batch_extract_features

        feats = ccip_batch_extract_features(images, size=self.size, model=self.model)
        arr = np.asarray(feats, dtype=np.float32)
        # CCIP 内部已归一化，这里再兜一次底
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms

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
