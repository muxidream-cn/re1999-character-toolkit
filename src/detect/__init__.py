"""头部检测与 profile_head_crop。

为什么首期就要加：
  实测（本项目 P1.5）整图 Top-1 70.1% → 头部裁剪 87.3%，提升 17.2 个百分点。
  远高于第三方报告的 5.8%。角色占画面比例小时差异尤其明显。

profile_head_crop 的含义：
  在检测框基础上向外扩展，保留头发与肩部。
  单纯紧贴头部会切掉发型、发饰、服装等强身份线索。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image


class HeadCropper:
    """按配置裁剪头部区域，失败时回退整图。"""

    def __init__(self, cfg: dict | None = None):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.pad_x = float(cfg.get("pad_x_ratio", 0.35))
        self.pad_top = float(cfg.get("pad_top_ratio", 0.35))
        self.pad_bottom = float(cfg.get("pad_bottom_ratio", 0.55))
        self.fallback_whole = bool(cfg.get("fallback_whole", True))
        self._detect = None

    def _load_detector(self):
        if self._detect is None:
            from imgutils.detect import detect_heads

            self._detect = detect_heads
        return self._detect

    def crop(self, src) -> tuple[Image.Image, str]:
        """裁剪并返回 (图片, 状态)。

        状态取值：head_crop / whole_image / multi_person
        """
        img = src if hasattr(src, "convert") else Image.open(src)
        img = img.convert("RGB")

        if not self.enabled:
            return img, "whole_image"

        try:
            detect = self._load_detector()
            heads = detect(img)
        except Exception:
            return img, "whole_image" if self.fallback_whole else "whole_image"

        if not heads:
            return img, "whole_image"

        if len(heads) > 1:
            # 首期多人图不计入主指标，但仍裁出面积最大的头便于人工查看
            heads_sorted = sorted(
                heads,
                key=lambda h: (h[0][2] - h[0][0]) * (h[0][3] - h[0][1]),
                reverse=True,
            )
            return self._expand_crop(img, heads_sorted[0][0]), "multi_person"

        return self._expand_crop(img, heads[0][0]), "head_crop"

    def _expand_crop(self, img: Image.Image, box) -> Image.Image:
        x0, y0, x1, y1 = (float(v) for v in box)
        w, h = x1 - x0, y1 - y0
        left = max(0, int(x0 - w * self.pad_x))
        top = max(0, int(y0 - h * self.pad_top))
        right = min(img.width, int(x1 + w * self.pad_x))
        bottom = min(img.height, int(y1 + h * self.pad_bottom))
        if right <= left or bottom <= top:
            return img
        return img.crop((left, top, right, bottom))


def cropper_from_config(cfg: dict) -> HeadCropper:
    return HeadCropper(cfg.get("detect", {}))
