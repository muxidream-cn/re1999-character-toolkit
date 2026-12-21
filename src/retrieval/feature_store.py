"""特征库：保存参考图的向量与元信息。

首期用 NumPy 即可，不需要向量数据库。
库规模：每角色 4~14 张 × 132 角色 ≈ 数百到数千条，矩阵乘法毫秒级。

版本校验是强制的：
  encoder / 预处理 / 裁剪模式任一变化，向量空间就变了，
  新旧混用会让相似度失去意义。加载时比对 meta.json，不一致直接报错。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


INDEX_VERSION = "1"


@dataclass
class IndexMeta:
    encoder: str
    model: str
    size: int
    score_type: str
    threshold: float | None
    crop_mode: str
    n_vectors: int
    n_roles: int
    built_at: str
    index_version: str = INDEX_VERSION

    def to_dict(self) -> dict:
        return {
            "index_version": self.index_version,
            "encoder": self.encoder,
            "model": self.model,
            "size": self.size,
            "score_type": self.score_type,
            "threshold": self.threshold,
            "crop_mode": self.crop_mode,
            "n_vectors": self.n_vectors,
            "n_roles": self.n_roles,
            "built_at": self.built_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "IndexMeta":
        return cls(**{k: d[k] for k in (
            "encoder", "model", "size", "score_type", "threshold",
            "crop_mode", "n_vectors", "n_roles", "built_at", "index_version",
        ) if k in d})


@dataclass
class IndexEntry:
    role_id: int
    role_name: str
    image_id: str
    rel_path: str
    is_skin: bool
    crop_status: str


@dataclass
class FeatureIndex:
    meta: IndexMeta
    vectors: np.ndarray                  # (N, D) L2 归一化
    entries: list[IndexEntry] = field(default_factory=list)

    # ---------------------------------------------------------------- 持久化

    def save(self, index_dir: Path) -> None:
        index_dir.mkdir(parents=True, exist_ok=True)
        np.save(index_dir / "vectors.npy", self.vectors)
        meta = self.meta.to_dict()
        (index_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        rows = [
            {
                "role_id": e.role_id,
                "role_name": e.role_name,
                "image_id": e.image_id,
                "rel_path": e.rel_path,
                "is_skin": e.is_skin,
                "crop_status": e.crop_status,
            }
            for e in self.entries
        ]
        (index_dir / "entries.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, index_dir: Path) -> "FeatureIndex":
        index_dir = Path(index_dir)
        meta_path = index_dir / "meta.json"
        vec_path = index_dir / "vectors.npy"
        ent_path = index_dir / "entries.json"
        for p in (meta_path, vec_path, ent_path):
            if not p.exists():
                raise SystemExit(f"索引文件缺失: {p}\n请先运行 build_index.py")

        meta = IndexMeta.from_dict(json.loads(meta_path.read_text(encoding="utf-8")))
        vectors = np.load(vec_path)
        entries = [IndexEntry(**r) for r in
                   json.loads(ent_path.read_text(encoding="utf-8"))]
        if len(entries) != len(vectors):
            raise SystemExit(
                f"索引损坏：元信息 {len(entries)} 条，向量 {len(vectors)} 行，不一致")
        return cls(meta=meta, vectors=vectors, entries=entries)

    # ---------------------------------------------------------------- 校验

    def assert_compatible(self, encoder_desc: dict, crop_mode: str) -> None:
        """校验查询端与索引端的向量空间一致。"""
        problems = []
        if self.meta.encoder != encoder_desc.get("encoder"):
            problems.append(
                f"encoder: 索引={self.meta.encoder} 当前={encoder_desc.get('encoder')}")
        if self.meta.model != encoder_desc.get("model"):
            problems.append(
                f"model: 索引={self.meta.model} 当前={encoder_desc.get('model')}")
        if int(self.meta.size) != int(encoder_desc.get("size")):
            problems.append(
                f"size: 索引={self.meta.size} 当前={encoder_desc.get('size')}")
        if self.meta.crop_mode != crop_mode:
            problems.append(
                f"crop_mode: 索引={self.meta.crop_mode} 当前={crop_mode}")
        if problems:
            raise SystemExit(
                "索引与当前配置不兼容，请重建索引（build_index.py）：\n  "
                + "\n  ".join(problems))

    # ---------------------------------------------------------------- 查询

    @property
    def score_type(self) -> str:
        return self.meta.score_type

    def role_counts(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for e in self.entries:
            counts[e.role_id] = counts.get(e.role_id, 0) + 1
        return counts
