"""分数转百分比（供接口使用）。

关键：CCIP 输出的是「差异度」，不是相似度，也不是概率。
实测分布（本数据集 738 张，留一法）：
    Top-1 差异度   正确匹配 median=0.060   错误匹配 median=0.213
    换算成 1-diff  正确 94.0%              错误 78.7%
两者区间有重叠（正确 p95=0.200，错误 p5=0.154），所以
**「1-diff 百分比」单独看会严重高估错误匹配的可信度**：
一个被拒识的错误结果也会显示"78% 相似"，容易误导调用方。

因此接口层推荐用 confidence_percent 作为主要可读字段：
它以官方阈值为及格线，低于阈值才为正数，能直观区分「通过/未通过」。
similarity_percent 仍然保留，但仅作参考展示。
"""

from __future__ import annotations


def to_similarity_percent(diff: float, score_type: str) -> float:
    """原始相似度百分比 0~100（1 - 差异度）。

    注意：错误匹配也会得到 70~85% 的高分，不要单独用它判断可信度。
    """
    if score_type == "difference_lower_better":
        return round(max(0.0, min(1.0, 1.0 - diff)) * 100, 1)
    return round(max(0.0, min(1.0, diff)) * 100, 1)


def to_confidence_percent(score: float, threshold: float | None,
                          score_type: str) -> float | None:
    """相对阈值的置信度百分比 0~100，**推荐作为接口主字段**。

    定义：阈值为及格线（对应 0%），越远离阈值越高（上限 100%）。
      - 未达阈值 → 0%（判为未知角色时不会显示成"很有信心"）
      - 恰好达到阈值 → 0%
      - 差异度降到阈值一半 → 50%
      - 差异度趋近 0 → 100%

    这是相对量，不是概率，不要当成"正确率"。
    """
    if threshold is None or threshold <= 0:
        return None
    if score_type == "difference_lower_better":
        ratio = 1.0 - (score / threshold)
    else:
        ratio = (score - threshold) / max(1e-6, 1.0 - threshold)
    return round(max(0.0, min(1.0, ratio)) * 100, 1)
