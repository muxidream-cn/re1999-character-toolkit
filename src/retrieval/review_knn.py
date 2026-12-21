"""审批库重训模型（release/ 或 artifacts/review_model/）的 kNN 判断器。

训练脚本 `scripts/train_release.py` 一键重训并打包，留图交叉验证胜出为 kNN
（每角色取最像的训练样本，余弦相似度）。线上默认读取 release/ 的
review_embeddings.f32 + review_labels.json + manifest.json；同时兼容旧
artifacts/review_model/ 的 embeddings.npy + labels.json + metrics.json。
排序口径与训练/Predictions 保持一致：
  - 向量均为 L2 归一化（CCIP 编码器输出）
  - 同类：取与训练集中该角色最相似样本的余弦相似度（max）
  - 转成项目统一的「差异度」= 1 - cosine（越小越像），阈值沿用 CCIP 官方阈值
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from src.retrieval.scoring import to_confidence_percent, to_similarity_percent


class ReviewKnn:
    """按角色分组取最大余弦相似度的 kNN 排序器。"""

    def __init__(self, vectors: np.ndarray, labels: list[dict], meta: dict):
        self.vectors = np.asarray(vectors, dtype=np.float32)
        self.labels = labels
        self.meta = meta
        self.n_vectors, self.dim = self.vectors.shape
        if len(labels) != self.n_vectors:
            raise ValueError(
                f"review model 损坏：embeddings {self.n_vectors} 行，labels {len(labels)} 条")

        # 按 role_id 分组（排序后可用 reduceat 一次算每角色 max）
        self.role_ids = np.array([int(r["role_id"]) for r in labels], dtype=np.int64)
        self.role_names = [str(r.get("role_name") or r["role_id"]) for r in labels]
        order = np.argsort(self.role_ids, kind="stable")
        self.vectors = self.vectors[order]
        self.labels = [labels[i] for i in order]
        self.role_ids = self.role_ids[order]
        self.role_names = [self.role_names[i] for i in order]
        self.roles, starts = np.unique(self.role_ids, return_index=True)
        self.starts = starts.astype(np.int64)
        self.ends = np.append(self.starts[1:], self.n_vectors).astype(np.int64)
        self.role_name_map = {}
        for rid, name in zip(self.role_ids.tolist(), self.role_names):
            self.role_name_map[rid] = name

    @classmethod
    def load(cls, model_dir: Path, enrich_labels=None) -> "ReviewKnn":
        """加载模型目录，优先读 release 产物，兼容 artifacts/review_model 旧格式。

        enrich_labels 是可选回调：release 的标签为减小体积只保留 role_id/crop_id，
        调用方可借此从本地 SQLite 补全 crop_path / image_id 供结果展示使用。
        """
        model_dir = Path(model_dir)
        rel_vec = model_dir / "review_embeddings.f32"
        rel_labels = model_dir / "review_labels.json"
        if rel_vec.exists() and rel_labels.exists():
            manifest_path = model_dir / "manifest.json"
            if not manifest_path.exists():
                raise FileNotFoundError(f"缺少 {manifest_path}（release 模型元信息）")
            model_meta = (json.loads(manifest_path.read_text(encoding="utf-8"))
                          .get("model") or {})
            dim = model_meta.get("dim")
            if not dim:
                raise ValueError(f"{manifest_path} 缺少 model.dim")
            flat = np.fromfile(rel_vec, dtype="<f4")
            if flat.size % int(dim):
                raise ValueError(
                    f"review_embeddings.f32 元素数 {flat.size} 不是 dim={dim} 的整数倍")
            vectors = flat.reshape(-1, int(dim))
            labels = json.loads(rel_labels.read_text(encoding="utf-8"))
            if enrich_labels:
                labels = enrich_labels(labels)
            meta = {
                "built_at": model_meta.get("builtAt"),
                "encoder": model_meta.get("encoder"),
                "model": model_meta.get("encoder"),
                "best_model": "knn",
                "dim": int(dim),
                "threshold": model_meta.get("threshold"),
            }
            return cls(vectors, labels, meta)

        vec_path = model_dir / "embeddings.npy"
        labels_path = model_dir / "labels.json"
        metrics_path = model_dir / "metrics.json"
        if not vec_path.exists() or not labels_path.exists():
            raise FileNotFoundError(f"缺少 review model 文件: {vec_path} / {labels_path}")
        vectors = np.load(vec_path)
        labels = json.loads(labels_path.read_text(encoding="utf-8"))
        meta = {}
        if metrics_path.exists():
            meta = json.loads(metrics_path.read_text(encoding="utf-8"))
        return cls(vectors, labels, meta)

    def rank(self, vec: np.ndarray, top_k: int = 5,
             threshold: float | None = None,
             role_name_map: dict[int, str] | None = None) -> list[dict]:
        v = np.asarray(vec, dtype=np.float32).reshape(-1)
        if v.shape[0] != self.dim:
            raise ValueError(f"向量维度不一致：查询 {v.shape[0]}，模型 {self.dim}")
        n = float(np.linalg.norm(v))
        if n:
            v = v / n
        sims = self.vectors @ v
        # 每个角色取最像的训练样本
        best_sim = np.maximum.reduceat(sims, self.starts)
        # 同分角色（向量完全相同）参考图多的优先，和旧 _rank 口径一致
        order = np.lexsort((np.arange(len(self.roles)), -best_sim))
        out = []
        for j in order[:top_k]:
            rid = int(self.roles[j])
            s0, s1 = int(self.starts[j]), int(self.ends[j])
            group = sims[s0:s1]
            k = int(np.argmax(group))
            best = float(group[k])
            tie_count = int(np.sum(np.abs(group - best) < 1e-9))
            diff = max(0.0, 1.0 - best)
            entry = self.labels[s0 + k]
            name = (role_name_map or {}).get(rid) or self.role_name_map.get(rid, str(rid))
            out.append({
                "role_id": rid,
                "role_name": name,
                "similarity_percent": to_similarity_percent(diff, "difference_lower_better"),
                "confidence_percent": to_confidence_percent(diff, threshold, "difference_lower_better"),
                "score_raw": round(diff, 4),
                "matched_image": f"review|crop:{entry.get('crop_path', '')}",
                "tie_count": tie_count,
            })
        return out
