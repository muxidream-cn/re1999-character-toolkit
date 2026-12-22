"""头部检测与 profile_head_crop。

为什么首期就要加：
  实测（本项目 P1.5）整图 Top-1 70.1% → 头部裁剪 87.3%，提升 17.2 个百分点。
  远高于第三方报告的 5.8%。角色占画面比例小时差异尤其明显。

profile_head_crop 的含义：
  在检测框基础上向外扩展，保留头发与肩部。
  单纯紧贴头部会切掉发型、发饰、服装等强身份线索。

检测实现：直接调用 ONNX Runtime 复刻 `imgutils.detect.detect_heads`
（head_detect_v2.0_s YOLO），运行时不导入 imgutils / torch / cv2。
预处理与后处理口径与 `re1999-archive` 的 Rust 实现（detect.rs）一致。
"""

from __future__ import annotations

import ast
import json

import numpy as np
from PIL import Image

from src.onnx_runtime import create_session, resolve_hf_file

_HEAD_REPO_CACHE = "models--deepghs--anime_head_detection"
_HEAD_COMMIT = "06604feee81983792a57c21081e539c0ae229833"
_HEAD_MODEL_NAME = "head_detect_v2.0_s"
_HEAD_CONF_THRESHOLD = 0.4
_HEAD_IOU_THRESHOLD = 0.7
_HEAD_DEFAULT_IMGSZ = (640, 640)


def _parse_names(raw: str | None) -> list[str]:
    if not raw:
        return ["head"]
    try:
        node = ast.parse(raw, mode="eval")
        mapping = ast.literal_eval(node)
        if isinstance(mapping, dict) and mapping:
            return [str(mapping[i]) for i in range(len(mapping))]
    except Exception:
        pass
    return ["head"]


def _parse_imgsz(raw: str | None) -> tuple[int, int]:
    if not raw:
        return _HEAD_DEFAULT_IMGSZ
    try:
        vals = json.loads(raw)
        if isinstance(vals, (list, tuple)) and len(vals) == 2:
            return int(vals[0]), int(vals[1])
    except Exception:
        pass
    return _HEAD_DEFAULT_IMGSZ


def _xy_postprocess(value, old_size: float, new_size: float) -> int:
    """预处理图坐标 → 原图坐标：按比例缩放、截断到画布、四舍五入（ties-to-even）。"""
    x = np.float32(value / np.float32(new_size) * np.float32(old_size))
    x = np.clip(x, np.float32(0.0), np.float32(old_size))
    return int(np.round(x))


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    """与 imgutils.generic.yolo._yolo_nms 一致：面积按 +1 像素口径。"""
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        w = np.maximum(0.0, xx2 - xx1 + 1)
        h = np.maximum(0.0, yy2 - yy1 + 1)
        inter = w * h
        iou = inter / (areas[i] + areas[rest] - inter)
        order = rest[np.where(iou <= iou_threshold)[0]]
    return keep


class HeadDetector:
    """YOLO 头部检测器（ONNX Runtime，单例复用）。"""

    def __init__(self, model_name: str = _HEAD_MODEL_NAME,
                 conf_threshold: float = _HEAD_CONF_THRESHOLD,
                 iou_threshold: float = _HEAD_IOU_THRESHOLD):
        self.model_name = model_name
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        path = resolve_hf_file(
            _HEAD_REPO_CACHE, f"{model_name}/model.onnx", _HEAD_COMMIT)
        self.session = create_session(path)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        meta = self.session.get_modelmeta().custom_metadata_map
        self.imgsz = _parse_imgsz(meta.get("imgsz"))
        self.labels = _parse_names(meta.get("names"))

    def detect(self, image) -> list[tuple[tuple[int, int, int, int], str, float]]:
        """返回 [((x0, y0, x1, y1), 'head', score), ...]，坐标为原图像素。"""
        im = image if hasattr(image, "convert") else Image.open(image)
        im = im.convert("RGB") if im.mode != "RGB" else im
        old_w, old_h = im.size
        new_w, new_h = self.imgsz
        resized = im.resize((new_w, new_h))  # PIL 默认 BICUBIC，与 imgutils 一致
        data = np.asarray(resized).transpose(2, 0, 1).astype(np.float32) / 255.0
        data = np.ascontiguousarray(data[None, ...])
        output = self.session.run([self.output_name], {self.input_name: data})[0][0]

        if output.shape[-1] == 6:  # 端到端模型（yolov10 等），当前模型不走这里
            return self._end2end(output, old_w, old_h, new_w, new_h)

        # 输出形状 [4+类别数, 候选框数]
        boxes_raw = output[:4, :]
        scores_all = output[4:, :]
        max_scores = scores_all.max(axis=0)
        keep_mask = max_scores > self.conf_threshold
        if not keep_mask.any():
            return []
        boxes_raw = boxes_raw[:, keep_mask]
        scores_all = scores_all[:, keep_mask]
        max_scores = max_scores[keep_mask]

        cx, cy, bw, bh = boxes_raw
        boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1)
        idx = _nms(boxes, max_scores, self.iou_threshold)
        boxes = boxes[idx]
        scores_all = scores_all[:, idx]
        out: list[tuple[tuple[int, int, int, int], str, float]] = []
        for box, col in zip(boxes, scores_all.T):
            cls_id = int(np.argmax(col))
            score = float(col[cls_id])
            x0 = _xy_postprocess(box[0], old_w, new_w)
            y0 = _xy_postprocess(box[1], old_h, new_h)
            x1 = _xy_postprocess(box[2], old_w, new_w)
            y1 = _xy_postprocess(box[3], old_h, new_h)
            label = self.labels[cls_id] if cls_id < len(self.labels) else "head"
            out.append(((x0, y0, x1, y1), label, score))
        return out

    def _end2end(self, output, old_w, old_h, new_w, new_h):
        output = output[output[:, 4] > self.conf_threshold]
        if not output.size:
            return []
        idx = _nms(output[:, :4], output[:, 4], self.iou_threshold)
        out = []
        for x0, y0, x1, y1, score, cls in output[idx]:
            out.append((
                (_xy_postprocess(x0, old_w, new_w), _xy_postprocess(y0, old_h, new_h),
                 _xy_postprocess(x1, old_w, new_w), _xy_postprocess(y1, old_h, new_h)),
                self.labels[int(cls)] if int(cls) < len(self.labels) else "head",
                float(score),
            ))
        return out


_DETECTORS: dict[tuple, HeadDetector] = {}


def detect_heads(image, model_name: str = _HEAD_MODEL_NAME,
                 conf_threshold: float = _HEAD_CONF_THRESHOLD,
                 iou_threshold: float = _HEAD_IOU_THRESHOLD):
    """模块级检测函数（接口对齐 imgutils.detect.detect_heads），检测器进程内复用。"""
    key = (model_name, conf_threshold, iou_threshold)
    det = _DETECTORS.get(key)
    if det is None:
        det = HeadDetector(model_name, conf_threshold, iou_threshold)
        _DETECTORS[key] = det
    return det.detect(image)


class HeadCropper:
    """按配置裁剪头部区域，失败时回退整图。"""

    def __init__(self, cfg: dict | None = None):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.pad_x = float(cfg.get("pad_x_ratio", 0.35))
        self.pad_top = float(cfg.get("pad_top_ratio", 0.35))
        self.pad_bottom = float(cfg.get("pad_bottom_ratio", 0.55))
        self.fallback_whole = bool(cfg.get("fallback_whole", True))

    def detect(self, img: Image.Image):
        """检测头部，返回 imgutils 兼容的 [(box, label, score)]；异常向上抛。

        predict_image 依赖「检测失败不能当 0 个头」的语义，因此这里不吞异常。
        """
        if not self.enabled:
            return []
        return detect_heads(img)

    def crop(self, src, heads=None) -> tuple[Image.Image, str]:
        """裁剪并返回 (图片, 状态)。

        状态取值：head_crop / whole_image / multi_person
        `heads` 可由调用方传入已检测结果，避免重复推理。
        """
        img = src if hasattr(src, "convert") else Image.open(src)
        img = img.convert("RGB")

        if not self.enabled:
            return img, "whole_image"

        if heads is None:
            try:
                heads = self.detect(img)
            except Exception:
                return img, "whole_image"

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
