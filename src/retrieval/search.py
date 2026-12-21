"""检索：相似度计算、角色级聚合、未知拒识判定。

聚合策略说明：
  同一角色的多张参考图风格差异可能很大（立绘/皮肤/不同画师/不同姿势），
  因此不能把角色的所有向量平均成一个。首期用「取该角色最像的一张」，
  这也是 P1.5 实测用的策略（87.3%）。

Unknown 判定：
  score 满足阈值 AND Top1 与 Top2 的差距足够大，才判为 matched。
  只靠阈值容易在相似角色间摇摆。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..encoders import better, pair_scores
from .feature_store import FeatureIndex
from .scoring import to_confidence_percent, to_similarity_percent


@dataclass
class Candidate:
    role_id: int
    role_name: str
    score: float                      # 原始分（CCIP 为差异度，越小越像）
    matched_image_id: str
    matched_rel_path: str
    similarity_percent: float = 0.0   # 相似度百分比 0~100，越大越像
    confidence_percent: float | None = None  # 相对阈值的置信度，非概率


@dataclass
class Prediction:
    status: str          # matched / unknown / low_confidence
    score_type: str
    threshold: float | None
    margin: float | None
    crop_status: str
    candidates: list[Candidate]
    reason: str = ""

    # ---- 供接口直接用的两个字段 ----
    @property
    def top_role(self) -> str | None:
        """最像的角色名。"""
        return self.candidates[0].role_name if self.candidates else None

    @property
    def top_similarity_percent(self) -> float | None:
        """最像角色的相似度百分比 0~100（1-差异度）。

        注意：错误匹配也会有 70~85%，不要单独用它判断可信度。
        判断是否可信请看 status / confidence_percent。
        """
        return self.candidates[0].similarity_percent if self.candidates else None

    @property
    def top_confidence_percent(self) -> float | None:
        """最像角色的相对置信度 0~100，推荐接口用这个。"""
        return self.candidates[0].confidence_percent if self.candidates else None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            # 需求字段 1：最像的角色
            "top_role": self.top_role,
            # 需求字段 2：相似度百分比
            "top_similarity_percent": self.top_similarity_percent,
            # 推荐的可信度字段：未达阈值时为 0
            "top_confidence_percent": self.top_confidence_percent,
            "score_type": self.score_type,
            "threshold": self.threshold,
            "margin": round(self.margin, 4) if self.margin is not None else None,
            "crop_mode": self.crop_status,
            "reason": self.reason,
            "candidates": [
                {
                    "role_id": c.role_id,
                    "role_name": c.role_name,
                    "similarity_percent": c.similarity_percent,
                    "confidence_percent": c.confidence_percent,
                    "score_raw": round(c.score, 4),
                    "matched_image_id": c.matched_image_id,
                    "matched_image": c.matched_rel_path,
                }
                for c in self.candidates
            ],
        }


def _passes_threshold(score: float, threshold: float | None,
                      score_type: str) -> bool:
    if threshold is None:
        return True
    return score < threshold if score_type == "difference_lower_better" else score > threshold


def search(
    index: FeatureIndex,
    query_vec: np.ndarray,
    *,
    top_k: int = 3,
    threshold: float | None = None,
    min_margin: float | None = None,
    crop_status: str = "head_crop",
) -> Prediction:
    """对单条查询向量做检索。"""
    score_type = index.score_type

    # 余弦相似度：(N,) 。两者都已 L2 归一化，点积即余弦
    sims = index.vectors @ query_vec.reshape(-1)
    scores = pair_scores(sims.reshape(1, -1), score_type)[0]

    # 按角色聚合：取该角色最像的那张参考图
    best: dict[int, tuple[float, int]] = {}
    for i, e in enumerate(index.entries):
        s = float(scores[i])
        cur = best.get(e.role_id)
        if cur is None or better(s, cur[0], score_type):
            best[e.role_id] = (s, i)

    ordered = sorted(
        best.items(),
        key=lambda kv: kv[1][0],
        reverse=(score_type != "difference_lower_better"),
    )

    candidates = []
    for role_id, (score, idx) in ordered[:top_k]:
        e = index.entries[idx]
        candidates.append(Candidate(
            role_id=role_id,
            role_name=e.role_name,
            score=score,
            matched_image_id=e.image_id,
            matched_rel_path=e.rel_path,
            similarity_percent=to_similarity_percent(score, score_type),
            confidence_percent=to_confidence_percent(score, threshold, score_type),
        ))

    if not candidates:
        return Prediction("unknown", score_type, threshold, None, crop_status, [],
                          "索引为空")

    top1 = candidates[0]
    margin = None
    if len(candidates) >= 2:
        # margin 统一为「越像越大」的方向，便于跨模型比较
        if score_type == "difference_lower_better":
            margin = candidates[1].score - top1.score
        else:
            margin = top1.score - candidates[1].score

    passed = _passes_threshold(top1.score, threshold, score_type)

    if not passed:
        return Prediction(
            "unknown", score_type, threshold, margin, crop_status, candidates,
            f"最高分 {top1.score:.4f} 未达到阈值 {threshold}",
        )

    if min_margin is not None and margin is not None and margin < min_margin:
        return Prediction(
            "low_confidence", score_type, threshold, margin, crop_status, candidates,
            f"与次优候选差距过小（{margin:.4f} < {min_margin:.4f}）",
        )

    return Prediction("matched", score_type, threshold, margin, crop_status,
                      candidates, "")
