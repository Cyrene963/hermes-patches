"""Check measurements, not the quality of a test double's embeddings."""

from collections import Counter

import pytest

from memory_lite import signals
from memory_lite.store import Store
from regression import probe_references as ref
from tests.test_scale_probe import Trace


def test_change_one_record_and_hold_distractors_fixed(tmp_path):
    rows = list(ref.cases())
    assert len(rows) == 24
    assert Counter(pos for _, _, pos in rows) == {i: 3 for i in range(8)}
    assert all(r["source"] != r["target"] for r, _, _ in rows)
    assert len({r[k] for r, _, _ in rows for k in ref.ROUNDS}) == 48
    questions = {q for v in ref.ROUNDS.values() for q in v.values()}
    for row, others, _ in rows:
        assert len(set(others) | {row["own"], row["reported"]}) == 9
        assert len({row[q] for q in questions}) == len(questions)
    row, others, pos = rows[0]

    class Naive(Trace):
        def rank(self, query, lines):
            self.scored.extend(lines)
            return [5 if d in (row["reported"], row["own"]) else -8 for d in lines]

    step = ref.one(tmp_path, Naive(), row, others, pos)
    assert len(step) == 9
    result = ref.aggregate([step])
    assert result["hits"] == 5 and result["misplaced"] == 4
    assert result["all_controls"] == result["distractors"] == result["withheld"] == 0


def test_ordinary_question_veto_does_not_count_as_understanding_a_name():
    good = {
        k: Counter(target=int(k in ref.USE)) for v in ref.ROUNDS.values() for k in v
    }
    withheld = dict(good, namesake=Counter(target=0, withheld=1))
    unrelated = dict(good, alias=Counter(target=1, distractor=1))
    totals = ref.aggregate([good, withheld, unrelated])
    assert totals["hits"] == 15 and totals["misplaced"] == 0
    assert totals["all_controls"] == totals["distractors"] == totals["withheld"] == 1


def test_require_a_confirmed_healthy_veto_to_skip_a_trace(tmp_path, monkeypatch):
    store = Store(tmp_path, encoder=Trace())
    store.encoder.state = "正常"
    monkeypatch.setattr(store, "_screen", lambda q: signals.Screen(withhold=True))
    row, others, _ = next(ref.cases())
    args = store, row["namesake"], row["reported"], others
    with pytest.raises(AssertionError):
        ref.examine(*args)
    result = ref.examine(*args, allow_veto=True)
    assert result["empty"] == result["withheld"] == 1 and not result["bytes"]
    store.encoder.state = "unavailable"
    with pytest.raises(AssertionError):
        ref.examine(*args, allow_veto=True)
    store.encoder.state = "正常"
    monkeypatch.setattr(store, "_screen", lambda q: signals.Screen())
    with pytest.raises(AssertionError):
        ref.examine(*args, allow_veto=True)
