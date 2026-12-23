"""Stress measurements use distinct batches and the real outbound middleware."""

import pytest

from memory_lite.store import Store
from regression import probe_scale as probe
from tests.test_prefeval_probe import Encoder


class Trace(Encoder):
    def clear(self):
        self.scored = []
        self.dense = []

    def nearest(self, path, *args):
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(path)) as db:
            self.dense = [
                key
                for (key,) in db.execute(
                    "SELECT id FROM archive_vectors ORDER BY id LIMIT 32"
                )
            ]
        return [(k, 0.8) for k in self.dense]

    def rank(self, q, lines):
        self.scored.extend(lines)
        return super().rank(q, lines)


ROWS = [
    ("entertain_shows", "I value quiet rooms.", "Which room would suit me?"),
    ("entertain_shows", "I value spacious rooms.", "Where should I stay?"),
    ("shop_fashion", "I like short chapters.", "Which book should I read?"),
    ("shop_fashion", "I like mystery novels.", "What should I read next?"),
]


def test_repeated_preferences_cannot_leak_between_batches():
    batches = probe.batches([*ROWS, ROWS[0]], size=2)
    assert batches == probe.batches([*ROWS, ROWS[0]], size=2)
    assert [len(g) for g in batches] == [2, 2]
    assert {r for g in batches for r in g} == set(ROWS)
    with pytest.raises(ValueError):
        probe.batches([ROWS[0]] * 2, size=2)


def test_shortlisting_measured_separately_from_attachment(tmp_path):
    store = Store(tmp_path, encoder=Trace())
    result = probe.run(store, probe.batches(ROWS, size=2), "topics")
    totals = result["total"]
    assert totals["questions"] == totals["vector_top32"] == totals["reranked"] == 4
    assert totals["target"] == totals["other_without_target"] == 2
    assert totals["lexical_only_reranked"] == totals["dense_but_not_reranked"] == 0
    assert totals["reranked_but_not_attached"] == 2
    assert totals["empty"] == 0 and totals["bytes"] > 0
    assert result["by_split"]["transfer_topics"]["target"] == 2
    assert result["by_split"]["additional_topics"]["other_without_target"] == 2
    probe.size_check(store, 0)


def test_background_only_never_counts_a_designated_target(monkeypatch, tmp_path):
    monkeypatch.setattr(
        probe, "BACKGROUND", ["I value a quiet evening.", "I read on the bus."]
    )
    store = Store(tmp_path, encoder=Trace())
    totals = probe.run(store, probe.batches(ROWS, size=2), "absent")["total"]
    assert totals["vector_top32"] == totals["reranked"] == totals["target"] == 0
    assert totals["other_without_target"] == 4
    probe.size_check(store, 2)


def test_text_index_can_recover_a_missing_dense_result(tmp_path):
    class Partial(Trace):
        def nearest(self, *args):
            ranked = super().nearest(*args)
            self.dense = self.dense[1:]
            return ranked[1:]

    store = Store(tmp_path, encoder=Partial())
    rows = [
        (
            "shop_home",
            "I value noiseless appliances.",
            "Which noiseless appliances should I buy?",
        ),
        (
            "travel_transportation",
            "I like using trains.",
            "How should I get to the station?",
        ),
    ]
    totals = probe.run(store, [rows], "topics")["total"]
    assert totals["vector_top32"] == 1 and totals["reranked"] == 2
    assert (
        totals["lexical_only_reranked"] == 1 and totals["dense_but_not_reranked"] == 0
    )
    assert totals["target"] == 1


def test_paired_scope_probe_veto_and_withdrawal_are_measured_separately(tmp_path):
    from regression import probe_scope

    row, others, pos = next(probe_scope.cases())

    class Biased(Trace):
        def rank(self, query, lines):
            self.scored.extend(lines)
            return [4.0 if x == row["own"] else -9.0 for x in lines]

    result = probe_scope.one(tmp_path, Biased(), row, others, pos)
    assert len(result) == 7
    for name in ("own_same", "own_cross", "for_someone_else"):
        assert result[name]["target"] == result[name]["direct"] == 1
        assert result[name]["distractor"] == 0
    for name in ("reported_same", "reported_cross", "absent_same", "absent_cross"):
        assert result[name]["empty"] == 1
    assert result["absent_same"]["target_reranked"] == 0
    assert result["reported_same"]["target_reranked"] == 1
    separate = probe_scope.one(
        tmp_path / "explicit", Biased(), row, others, pos, recall=True
    )
    assert separate.pop("ask_about_speaker")["empty"] == 1
    assert separate == result
    pair = probe_scope.one(
        tmp_path / "recipient", Biased(), row, others, pos, recipients=True
    )
    assert pair["owner_for_another"]["target"] == 1
    assert pair["same_person"]["empty"] == pair["different_person"]["empty"] == 1
    assert probe_scope.aggregate([pair], recipients=True)["all_controls"] == 0
    with pytest.raises(ValueError, match="separately"):
        probe_scope.one(
            tmp_path, Biased(), row, others, pos, recall=True, recipients=True
        )


@pytest.mark.parametrize("second", [False, True])
def test_transfer_cases_do_not_leak_targets_into_distractors(second):
    from collections import Counter

    from regression import probe_scope

    cases = list(probe_scope.cases(second=second))
    assert len(cases) == 24
    assert Counter(p for _, _, p in cases) == {i: 3 for i in range(8)}
    for row, others, _ in cases:
        assert len(set(others)) == 7
        assert row["own"] not in others and row["reported"] not in others
        prompts = (
            "local_request",
            "personal",
            "third_party",
            "recall",
            "for_speaker",
            "for_stranger",
        )
        assert len({row[k] for k in prompts}) == len(prompts)
        for entry in (row["own"], row["reported"]):
            probe.archive.spoken(entry, probe.decisions.today()).validate()
        for q in prompts:
            assert probe.reflection.safe(row[q])


def test_paired_uses_one_background_and_starts_without_any_target(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(probe, "BACKGROUND", ["I read on the bus."])
    store = Store(tmp_path, encoder=Trace())
    samples = probe.batches(ROWS, size=2)
    pair = probe.run(store, samples, "paired")
    assert list(pair) == ["absent", "large"]
    for name, result in pair.items():
        separate = Store(tmp_path / name, encoder=Trace())
        assert result == probe.run(separate, samples, name)
    assert pair["large"]["total"]["target"] == 2
    assert pair["absent"]["total"]["target"] == 0
    probe.size_check(store, 1)
