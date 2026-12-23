"""Check reranking accounting on frozen small, artificial shortlists."""

import pytest

from regression import probe_alternative as probe


def test_alternative_cannot_change_recall_or_inherit_baseline_tie_order():
    probes = [
        {
            "language": "pl",
            "target": 2,
            "group": "same",
            "ranked": [[2, 3, 1], [1, 1, 0]],
        },
        {"language": "pl", "target": 2, "group": "cross", "ranked": [[1, 2, 1]]},
        {"language": "pl", "target": None, "group": "missing", "ranked": [[2, 2, 0]]},
    ]
    records = [("pl", "Source", "Q", "R", "S")]
    seen = []

    def tie(q, text):
        seen.append((q, text))
        return 0.0

    counts = probe.compare(probe.questions(probes, records), str, tie)
    assert seen == [("Q", "1"), ("Q", "2"), ("R", "1"), ("S", "2")]
    assert counts["same"] == counts["same_baseline"] == 1
    assert counts["same_alternative"] == counts["cross_alternative"] == 0
    assert counts["pairs"] == 4 and counts["without_answer"] == 1


def test_alternative_requires_alignment_with_the_original_shortlist():
    rows = [("de", "quote", "question")]
    with pytest.raises(ValueError):
        list(probe.questions([], rows))
    with pytest.raises(AssertionError):
        probe.compare([("q", 1, "same", [1, 1])], str, lambda q, d: 0)
