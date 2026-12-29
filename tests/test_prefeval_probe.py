"""Offline accounting. No DuckDB import or external data needed for unit tests."""

import pytest

from memory_lite.encoder import VECTOR
from regression import probe_prefeval as pref


class Encoder:
    multilingual = True

    def passages(self, lines):
        return [VECTOR.pack(1, *([0] * 383)) for _ in lines]

    def nearest(self, *args):
        return [(1, 0.94), (2, 0.91)]

    def rank(self, query, lines):
        return [3.0 if line.startswith("I value") else -8.0 for line in lines]


def test_public_probe_checks_exact_target_and_paired_removal():
    examples = {
        "room": [
            ("I value quiet rooms.", "Which room would suit me?"),
            ("I like spacious rooms.", "Which desk would suit me?"),
        ],
        "book": [
            ("I value quiet rooms.", "How should I study?"),
            ("I like short chapters.", "Suggest a novel."),
        ],
    }
    unique = list(pref.examples(examples))
    assert len(unique) == 4
    assert unique[0][2] == ["I value quiet rooms.", "I like short chapters."]
    assert unique[1][-1] == 1
    counts = pref.evaluate(Encoder(), examples)["total"]
    assert counts["questions"] == 4
    assert counts["target_only"] == counts["target_attached"] == 2
    assert not counts["another_attached"]
    assert not counts["other_topic_after_withdrawal"]
    assert counts["before_bytes"] and not counts["after_bytes"]


def test_other_topic_surviving_does_not_count_as_a_hit(tmp_path):
    counts = pref.one(
        tmp_path,
        Encoder(),
        "How do I prepare for my next class?",
        ["I like short chapters.", "I value quiet rooms."],
        0,
    )
    assert counts["target_attached"] == counts["target_only"] == 0
    assert counts["another_attached"] == counts["other_topic_after_withdrawal"] == 1
    assert counts["before_bytes"] == counts["after_bytes"] > 0


def test_wrong_parquet_is_rejected_before_loading_it(tmp_path):
    f = tmp_path / "fake.parquet"
    f.write_bytes(b"0" * 169459)
    with pytest.raises(ValueError):
        pref.dataset(f)


def test_three_disjoint_topic_sets():
    groups = [pref.TOPICS, pref.TRANSFER, pref.ADDITIONAL]
    assert [sum(g.values()) for g in groups] == [212, 259, 270]
    assert len(set().union(*groups)) == 15
    with pytest.raises(ValueError, match="one comparison"):
        pref.dataset(None, transfer=True, additional=True)


def test_remaining_topics_exclude_seen_strings_and_the_size_probe(monkeypatch):
    from regression import probe_scale

    rows = [
        (next(iter(pref.TOPICS)), "earlier", "seen"),
        ("new", "a", "previous"),
        ("new", "another", "seen"),
        ("new", "earlier", "another question"),
        ("new", "a", "different"),
        ("new", "fresh", "previous"),
        ("new", "unseen", "unused"),
    ]
    monkeypatch.setattr(probe_scale, "batches", lambda _: [[rows[1]]])
    assert pref.remaining(rows) == {"new": [("unseen", "unused")]}
    monkeypatch.setattr(pref, "records", lambda _: rows)
    with pytest.raises(ValueError, match="Unexpected records"):
        pref.remaining_dataset(None)
