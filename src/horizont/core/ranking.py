"""Pure-Python ranking primitives: cosine, MMR, score blending.

Keeping these functions in the core makes them testable without Qdrant or an
embedding server, and reusable by any transport adapter.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .models import ScoredVector


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"vector dimensions differ: {len(a)} != {len(b)}")
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def blend_scores(semantic: float, judge_10: float, *, judge_weight: float = 0.5) -> float:
    """Blend a cosine score with a 0..10 LLM judge score."""
    if not 0.0 <= judge_weight <= 1.0:
        raise ValueError("judge_weight must be in [0, 1]")
    return (1.0 - judge_weight) * semantic + judge_weight * (judge_10 / 10.0)


def mmr_select(
    query_vector: Sequence[float],
    candidates: Sequence[ScoredVector],
    *,
    k: int,
    lambda_: float = 0.7,
    near_duplicate_threshold: float = 0.95,
) -> list[ScoredVector]:
    """Select up to ``k`` relevant but mutually diverse candidates.

    MMR(d) = lambda * sim(query, d) - (1 - lambda) * max sim(d, selected)
    Near-duplicates of already selected items are skipped entirely.
    """
    if k <= 0 or not candidates:
        return []
    if not 0.0 <= lambda_ <= 1.0:
        raise ValueError("lambda_ must be in [0, 1]")
    if not 0.0 <= near_duplicate_threshold <= 1.0:
        raise ValueError("near_duplicate_threshold must be in [0, 1]")

    remaining = list(candidates)
    selected: list[ScoredVector] = []

    while remaining and len(selected) < k:
        best_index = -1
        best_value = -math.inf
        for index, candidate in enumerate(remaining):
            if selected:
                redundancy = max(cosine(candidate.vector, item.vector) for item in selected)
                if redundancy > near_duplicate_threshold:
                    continue
            else:
                redundancy = 0.0
            relevance = cosine(query_vector, candidate.vector)
            value = lambda_ * relevance - (1.0 - lambda_) * redundancy
            if value > best_value:
                best_value = value
                best_index = index

        if best_index < 0:
            break
        selected.append(remaining.pop(best_index))

    return selected
