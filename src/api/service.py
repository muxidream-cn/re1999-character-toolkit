"""识别服务：封装 CCIP 编码 + 头部检测 + 检索。

这是 API 与批处理共用的核心，不依赖 FastAPI，便于单独测试。

关键点：
  - 模型与索引**进程内单例加载**，避免每次请求重载（加载一次约 10 秒）
  - 每个头单独给候选，而不是整图一个结果。审批页需要逐个头的判断。
  - 角色列表读取 SQLite role 表（由 scripts/sync_upstream.py 从上游同步）并缓存
"""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import os
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", str(PROJECT_ROOT / "hf_cache"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _tune_onnx_sessions() -> None:
    """限制 ORT 线程数并关闭 CPU memory arena，避免长跑后 RSS 只涨不降。

    只改进程内 imgutils 的 session 工厂，不改 .venv 文件；可用
    RE1999_ORT_THREADS 调整线程数（默认 4）。
    """
    try:
        import imgutils.utils.onnxruntime as ort_utils
        from onnxruntime import GraphOptimizationLevel, InferenceSession, SessionOptions
    except Exception:
        return
    original = getattr(ort_utils, "_open_onnx_model", None)
    if original is None or getattr(original, "_re1999_tuned", False):
        return

    def _open_onnx_model(ckpt: str, provider: str, use_cpu: bool = True):
        options = SessionOptions()
        options.graph_optimization_level = GraphOptimizationLevel.ORT_ENABLE_ALL
        options.intra_op_num_threads = int(os.getenv("RE1999_ORT_THREADS", "4"))
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        providers = [provider]
        if use_cpu and "CPUExecutionProvider" not in providers:
            providers.append("CPUExecutionProvider")
        return InferenceSession(ckpt, options, providers=providers)

    _open_onnx_model._re1999_tuned = True  # type: ignore[attr-defined]
    ort_utils._open_onnx_model = _open_onnx_model


_tune_onnx_sessions()

import numpy as np
from PIL import Image

from src.db import connect
from src.detect import cropper_from_config
from src.encoders import build_encoder
from src.paths import load_config
from src.retrieval.feature_store import FeatureIndex
from src.retrieval.review_knn import ReviewKnn
from src.retrieval.scoring import to_confidence_percent, to_similarity_percent

ROLE_CACHE_TTL = 300  # 5 分钟


@dataclass
class HeadResult:
    head_index: int
    bbox: tuple[float, float, float, float]   # 归一化 x,y,w,h
    area_ratio: float
    crop: Image.Image | None = None
    candidates: list[dict] = field(default_factory=list)

    def to_dict(self, crop_url: str | None = None) -> dict:
        return {
            "head_index": self.head_index,
            "bbox": [round(v, 5) for v in self.bbox],
            "area_ratio": round(self.area_ratio, 5),
            "crop_url": crop_url,
            "candidates": self.candidates,
        }


class RecognitionService:
    """进程内单例。"""

    _instance: "RecognitionService | None" = None
    _lock = threading.Lock()

    def __init__(self, config_path: str | None = None):
        self.cfg = load_config(config_path)
        self.cropper = cropper_from_config(self.cfg)
        self.encoder = build_encoder(self.cfg)
        index_dir = PROJECT_ROOT / self.cfg["index"]["dir"]
        # 优先用统一索引（含 art + scene）
        all_dir = PROJECT_ROOT / "artifacts" / "index_all"
        self.index = FeatureIndex.load(all_dir if all_dir.exists() else index_dir)
        self.threshold = self.index.meta.threshold
        self.score_type = self.index.score_type
        # 线上判断优先使用 release/ 的重训模型向量（kNN）；
        # 缺失/不兼容时回退到 index_all，保证服务仍能启动。
        self.review_knn: ReviewKnn | None = None
        self.judge_source = "index_all"
        self._load_review_model()
        self._roles: list[dict] = []
        self._roles_at = 0.0
        self._roles_lock = threading.Lock()

    # ---------------------------------------------------------------- 单例

    @classmethod
    def get(cls) -> "RecognitionService":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    # ---------------------------------------------------------------- 判断模型

    @staticmethod
    def _enrich_release_labels(labels: list[dict]) -> list[dict]:
        """release 标签只含 role_id/crop_id；从本地库补 crop_path/image_id 供结果展示。"""
        if not labels or all("crop_path" in x for x in labels):
            return labels
        try:
            conn = connect()
            try:
                rows = conn.execute(
                    "SELECT id, crop_path, image_id FROM head_crop").fetchall()
            finally:
                conn.close()
        except Exception as e:
            print(f"[service] 补全 release 标签的裁图路径失败：{e}")
            return labels
        info = {int(r["id"]): r for r in rows}
        for ent in labels:
            r = info.get(int(ent.get("crop_id") or -1))
            if r is not None:
                ent.setdefault("crop_path", r["crop_path"])
                ent.setdefault("image_id", r["image_id"])
        return labels

    def _load_review_model(self) -> None:
        rm_cfg = self.cfg.get("review_model") or {}
        if rm_cfg.get("enabled", True) is False:
            return
        rel = str(rm_cfg.get("dir") or "release")
        model_dir = PROJECT_ROOT / rel
        try:
            model = ReviewKnn.load(model_dir, enrich_labels=self._enrich_release_labels)
        except FileNotFoundError as e:
            print(f"[service] 未找到重训模型 {model_dir}（{e}），回退到 index_all")
            return
        except Exception as e:
            print(f"[service] 加载重训模型 {model_dir} 失败：{e}，回退到 index_all")
            return
        best = str(model.meta.get("best_model", "knn"))
        if not best.startswith("knn"):
            print(f"[service] {model_dir.name} 胜出模型为 {best}（非 kNN），回退到 index_all")
            return
        exp_model = getattr(self.encoder, "model", None)
        got_model = model.meta.get("model") or model.meta.get("encoder")
        if exp_model and got_model and got_model != exp_model:
            print(f"[service] {model_dir.name} 编码器不匹配：模型={got_model} 当前={exp_model}，"
                  "回退到 index_all")
            return
        self.review_knn = model
        self.judge_source = model_dir.name
        if model.meta.get("threshold") is not None:
            self.threshold = float(model.meta["threshold"])
        print(f"[service] 使用重训模型 {self.judge_source} 作为判断："
              f"{model.n_vectors} 条裁图向量 / {len(model.roles)} 个角色")

    # ---------------------------------------------------------------- 角色

    def roles(self, force: bool = False) -> list[dict]:
        """从本地 SQLite role 表读取角色列表，缓存 5 分钟。"""
        with self._roles_lock:
            if (not force and self._roles
                    and time.time() - self._roles_at < ROLE_CACHE_TTL):
                return self._roles
            try:
                conn = connect()
                try:
                    rows = conn.execute(
                        "SELECT id, name, camp, race, tags FROM role"
                        " WHERE COALESCE(status, 1) NOT IN (0, 4) ORDER BY id"
                    ).fetchall()
                finally:
                    conn.close()
                if rows:
                    self._roles = [
                        {"id": int(r["id"]), "name": r["name"],
                         "camp": r["camp"] or "", "race": r["race"] or "",
                         "tags": r["tags"] or ""}
                        for r in rows
                    ]
                    self._roles_at = time.time()
            except Exception:
                # 表尚未初始化 / 数据库不可用时返回缓存（可能为空），不让接口整体挂掉
                pass
            return self._roles

    # ---------------------------------------------------------------- 检索

    def _rank(self, vec: np.ndarray, top_k: int) -> list[dict]:
        """检索并排序候选。

        已知问题（实测 591 对）：同一张多人图被多个角色共用时，
        索引里会存多条**完全相同的向量**，导致这些角色得分必然并列第一，
        无法区分。例如 cg_xingtiyaogun.png 同时标了星锑和 APPLe。

        处理方式：
          1. 按 (分数, 角色在该分数下的参考图数量) 排序，同分时
             **参考图更多的角色优先**——它的证据更强
          2. 输出 shared_image 标记，让审批页知道这是共享标注，
             提示人工重点确认
        """
        # 重训模型（kNN）就绪时优先用它判断
        if self.review_knn is not None:
            try:
                names = {int(r["id"]): r["name"] for r in self.roles()}
            except Exception:
                names = {}
            return self.review_knn.rank(
                vec, top_k=top_k, threshold=self.threshold,
                role_name_map=names or None)

        sims = self.index.vectors @ vec.reshape(-1)
        scores = (1.0 - sims) if self.score_type == "difference_lower_better" else sims
        lower = self.score_type == "difference_lower_better"

        best: dict[int, tuple[float, str, str]] = {}
        # 统计每个角色在该分数档上有几张参考图（区分共享标注与独占）
        hit_count: dict[int, int] = {}
        for i, e in enumerate(self.index.entries):
            s = float(scores[i])
            cur = best.get(e.role_id)
            if cur is None or (s < cur[0] if lower else s > cur[0]):
                best[e.role_id] = (s, e.role_name, e.rel_path)
                hit_count[e.role_id] = 1
            elif abs(s - cur[0]) < 1e-9:
                hit_count[e.role_id] = hit_count.get(e.role_id, 1) + 1

        items = list(best.items())
        if lower:
            items.sort(key=lambda kv: (kv[1][0], -hit_count.get(kv[0], 1)))
        else:
            items.sort(key=lambda kv: (-kv[1][0], -hit_count.get(kv[0], 1)))
        ordered = items[:top_k]

        out = []
        for rid, (s, rname, rel) in ordered:
            out.append({
                "role_id": rid,
                "role_name": rname,
                "similarity_percent": to_similarity_percent(s, self.score_type),
                "confidence_percent": to_confidence_percent(
                    s, self.threshold, self.score_type),
                "score_raw": round(s, 4),
                "matched_image": rel,
                # 该角色在此分数档上有几张参考图；>1 说明可能与其他角色共享标注
                "tie_count": hit_count.get(rid, 1),
            })
        return out

    def predict_image(self, image: Image.Image | Path, top_k: int = 5) -> dict:
        """对整图与每个头分别给出候选。

        注意：**检测异常不再吞掉**。
        原实现用 `except Exception: heads = []`，会把 HF 限流(429)之类的
        瞬时错误当成「0 个头」，进而将图片误标为已审批的无角色图。
        现在让异常向上抛，由调用方区分「检测失败」与「确实没有头」。
        """
        img = image if hasattr(image, "convert") else Image.open(image)
        img = img.convert("RGB")
        W, H = img.size

        from imgutils.detect import detect_heads
        heads = detect_heads(img)

        # 整图候选（作为兜底，也便于对比）
        whole_crop, whole_status = self.cropper.crop(img)
        whole_cands = self._rank(self.encoder.encode_one(whole_crop), top_k)

        results: list[HeadResult] = []
        for hi, h in enumerate(
                sorted(heads,
                       key=lambda x: (x[0][2] - x[0][0]) * (x[0][3] - x[0][1]),
                       reverse=True)):
            box = h[0]
            x0, y0, x1, y1 = (float(v) for v in box)
            area = (x1 - x0) * (y1 - y0) / (W * H)
            crop = self.cropper._expand_crop(img, box)
            cands = self._rank(self.encoder.encode_one(crop), top_k)
            results.append(HeadResult(
                head_index=hi,
                bbox=(x0 / W, y0 / H, (x1 - x0) / W, (y1 - y0) / H),
                area_ratio=area,
                crop=crop,
                candidates=cands,
            ))

        return {
            "width": W,
            "height": H,
            "n_heads": len(results),
            "crop_mode": "head_crop" if self.cfg.get("detect", {}).get("enabled", True)
                         else "whole_image",
            "whole_status": whole_status,
            "whole_candidates": whole_cands,
            "heads": results,
            "threshold": self.threshold,
            "score_type": self.score_type,
        }
