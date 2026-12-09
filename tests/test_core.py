from __future__ import annotations

import pytest

from horizont.core.ids import point_id
from horizont.core.models import ChatMessage, ScoredVector
from horizont.core.ranking import blend_scores, cosine, mmr_select
from horizont.core.text import normalize_text, prepare_for_embedding, text_hash


def test_point_id_is_stable_and_64_bit() -> None:
    first = point_id(-1001234567890, 42)
    second = point_id(-1001234567890, 42)
    assert first == second
    assert 0 <= first < 2**64
    assert point_id(-1001234567890, 43) != first


def test_normalize_and_hash() -> None:
    assert normalize_text("  привет   мир\n") == "привет мир"
    assert normalize_text("a\x00b") == "a b"
    assert text_hash("привет   мир") == text_hash(" привет мир ")
    assert text_hash("привет") != text_hash("пока")


def test_prepare_for_embedding_truncates() -> None:
    assert prepare_for_embedding("abcdef", max_chars=3) == "abc"
    assert prepare_for_embedding("  a   b  ", max_chars=100) == "a b"


def test_cosine() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    with pytest.raises(ValueError):
        cosine([1.0], [1.0, 2.0])


def _candidate(message_id: int, vector: tuple[float, ...]) -> ScoredVector:
    return ScoredVector(
        message=ChatMessage(chat_id=1, message_id=message_id, date_ts=0, text=f"m{message_id}"),
        vector=vector,
        score=0.0,
    )


def test_mmr_prefers_relevance_then_diversity() -> None:
    query = (1.0, 0.0)
    candidates = [
        _candidate(1, (1.0, 0.0)),
        _candidate(2, (0.99, 0.01)),  # near-duplicate of #1
        _candidate(3, (0.0, 1.0)),    # different topic
        _candidate(4, (0.7, 0.7)),
    ]
    selected = mmr_select(query, candidates, k=3, lambda_=0.7)
    ids = [item.message.message_id for item in selected]
    assert ids[0] == 1
    assert 2 not in ids
    assert 3 in ids
    assert len(ids) == 3


def test_mmr_handles_empty_and_zero_k() -> None:
    assert mmr_select((1.0, 0.0), [], k=5) == []
    assert mmr_select((1.0, 0.0), [_candidate(1, (1.0, 0.0))], k=0) == []


def test_blend_scores() -> None:
    assert blend_scores(1.0, 10.0) == pytest.approx(1.0)
    assert blend_scores(0.0, 0.0) == pytest.approx(0.0)
    assert blend_scores(1.0, 0.0, judge_weight=0.5) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        blend_scores(1.0, 1.0, judge_weight=2.0)
