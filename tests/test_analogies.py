"""Selection and isolation invariants, independent of any embedding benchmark."""

import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from memory_lite import decisions, library, manage_notes, recommend, reflection, signals
from memory_lite.store import Store
from regression import fit_preferences, probe_case_transfer, probe_foresight
from tests.test_decisions import Judge
from tests.test_recommend import Encoder, vector

Q = "Which option would I take next time? What went wrong before?"
CASE = (
    "I kept the same opening and replaced the rest of the footage.",
    "The returning viewers stopped watching in the first minute.",
    "For an audience of subscribers, I prefer to start from scratch.",
)


def test_calibration_is_finite_and_does_not_copy_the_evaluation():
    p = signals.parameters()
    for axis in (
        p["comparison"]["axis"],
        p["comparison"]["typical"],
        p["forecast"]["weights"],
    ):
        assert len(axis) == 384 and all(map(math.isfinite, axis))
    assert math.isfinite(p["forecast"]["intercept"])
    assert math.isclose(math.hypot(*p["comparison"]["axis"]), 1.0, abs_tol=1e-6)
    rows = json.loads(
        Path(fit_preferences.__file__).with_name("reflection_pairs.json").read_bytes()
    )
    assert len(rows) == 36 and all(len(row) == 6 for row in rows)
    utterances = {s for row in rows for s in row[1:]}
    assert len(utterances) == 36 * 5
    evaluation = json.dumps(
        [probe_case_transfer.scenarios(), probe_foresight.scenarios()],
        ensure_ascii=False,
    )
    assert not any(json.dumps(x, ensure_ascii=False) in evaluation for x in utterances)


def add(s, kind, text, parent=None):
    s.encoder.sent[text] = vector()
    case = decisions.Statement(
        kind, text, decisions.today(), parent=parent, complete=True
    )
    key = s.archive_entry(case=case)
    assert key
    return key


@pytest.fixture()
def diary(tmp_path, monkeypatch):
    encoder = Encoder()
    encoder.calls = []

    def batch(texts):
        encoder.calls.append(tuple(texts))
        return [vector() for t in texts]

    encoder.queries = batch
    encoder.query = lambda _: pytest.fail("question encoded twice")
    encoder.scores = {"forecast": 1.0, "other": -1.0, "decline": -1.0}
    monkeypatch.setattr(
        signals, "strength", lambda name, _: encoder.scores.get(name, 0.0)
    )
    parameters = signals.parameters()
    values = {
        **parameters,
        "comparison": {"axis": vector(0, 1), "typical": vector(0, 0)},
        "record": {**parameters["record"], "typical": vector(0, 0)},
    }
    monkeypatch.setattr(signals, "parameters", lambda: values)
    store = Store(tmp_path, encoder=encoder, assessor=Judge(), language="en")
    add(store, "choice", CASE[0])
    add(store, "outcome", CASE[1], 1)
    return store


def test_complete_decision_with_exception_preview_and_withdrawal(diary):
    add(diary, "counterexample", CASE[2], 1)
    plan = diary.plan(Q)
    assert len(diary.encoder.calls) == 1
    assert plan.decision == reflection.View("analogy", (1, 2, 3))
    text = diary.context(plan)
    assert text.startswith(reflection.ANALOGY + "\n")
    assert len(text.encode()) <= 640 and all(s in text for s in CASE)
    preview = manage_notes(diary, "why " + Q)
    assert "Possible analogy" in preview and "d1, d2, d3" in preview
    assert not diary.assessor.calls
    assert "Withdrawn" in manage_notes(diary, "forget d1")
    assert not diary.context(plan)
    assert not diary.context(diary.plan(Q))


@pytest.mark.parametrize(
    "reason",
    [
        "not_forecast",
        "third_person",
        "manual",
        "oversize",
        "unlinked",
        "no_rank",
        "lost_vector",
        "broken_vector",
        "unavailable",
        "superseded",
        "crowded",
        "tie",
        "pause",
    ],
)
def test_no_partial_or_ineligible_analogy(diary, reason):
    enc = diary.encoder
    if reason == "not_forecast":
        enc.scores["forecast"] = 0.149
    elif reason == "third_person":
        enc.scores["other"] = recommend.MIN_OTHER
    elif reason == "manual":
        manage_notes(diary, "source d2 manual")
    elif reason == "oversize":
        add(diary, "counterexample", "Long exception. " + "å" * 218, 1)
    elif reason == "unlinked":
        manage_notes(diary, "forget d2")
    elif reason == "no_rank":
        enc.rank = lambda *_: []
    elif reason == "lost_vector":
        with diary.connect(write=True) as db:
            db.execute("DELETE FROM archive_vectors WHERE id=2")
    elif reason == "broken_vector":
        with diary.connect(write=True) as db:
            db.execute("UPDATE archive_vectors SET checksum=zeroblob(32) WHERE id=2")
    elif reason == "unavailable":
        enc.multilingual = False
    elif reason == "superseded":
        with diary.connect(write=True) as db:
            db.execute("UPDATE decisions SET ended=? WHERE id=1", (decisions.today(),))
    elif reason == "crowded":
        add(diary, "counterexample", CASE[2], 1)
        add(diary, "outcome", "Comments about the change were mixed.", 1)
    elif reason == "tie":
        add(diary, "choice", "My second recording was an interview.")
        add(diary, "outcome", "The viewers enjoyed the discussion.", 3)
    elif reason == "pause":
        manage_notes(diary, "pause")
    plan = diary.plan(Q)
    assert not plan.decision or not plan.decision.ids
    assert not any(s in (diary.context(plan) or "") for s in CASE)
    assert not diary.assessor.calls


def test_no_retry_after_direct_veto_or_in_review_or_draft(diary, monkeypatch):
    plan = diary.plan(Q)
    assert plan.decision.ids == (1, 2)
    sources = library.search(diary, Q, plan.generation, vector=vector())

    def forbidden(*_):
        raise AssertionError("must not retry as an analogy")

    monkeypatch.setattr(recommend, "precedent", forbidden)
    assert reflection.local_view(
        diary, replace(plan, draft=True), Q, sources, vector=vector()
    ) == (None, ())
    manage_notes(diary, "deep on 2")
    diary.assessor.data = {"action": "skip"}
    assert not diary.context(diary.plan(Q))
    manage_notes(diary, "deep read")
    diary.encoder.logit = 4
    monkeypatch.setattr(recommend, "direct", lambda *a, **k: ())
    assert not diary.context(diary.plan(Q))


def test_no_analogy_from_another_owner_or_stale_lookup(diary):
    plan = diary.plan(Q)
    sources = library.search(diary, Q, plan.generation, vector=vector())
    select = recommend.precedent
    assert select(diary, plan.generation, vector(), sources) == 1
    assert select(diary, plan.generation, None, sources) is None
    alien = [
        library.Source(s.hit, {**dict(s.row), "speaker": "other"}) for s in sources
    ]
    assert select(diary, plan.generation, vector(), alien) is None
    assert select(diary, plan.generation, vector(0, 1), sources) is None
    assert select(diary, plan.generation, vector(-1, 0), sources) is None
    assert select(diary, plan.generation + 1, vector(), sources) is None
    diary.member = "member"
    assert select(diary, plan.generation, vector(), sources) is None


def test_verified_vectors_require_one_real_ranked_anchor(diary):
    plan = diary.plan(Q)
    sources = library.search(diary, Q, plan.generation, vector=vector())
    # A ranked child alone is enough to look up the original decision.
    linked = next(s for s in sources if s.row["kind"] == "outcome")
    assert recommend.precedent(diary, plan.generation, vector(), [linked]) == 1
    for changes in (
        {"cosine": None},
        {"rank": None},
        {"rank": float("nan")},
        {"cosine": float("inf")},
    ):
        unscored = replace(linked, hit=replace(linked.hit, **changes))
        assert recommend.precedent(diary, plan.generation, vector(), [unscored]) is None


def test_preference_match_keeps_priority_over_analogy(diary, monkeypatch):
    habit = add(
        diary, "criterion", "When filming outside I prefer a lightweight tripod."
    )

    def forbidden(*_):
        pytest.fail("should stop at the provisional preference")

    monkeypatch.setattr(recommend, "match", lambda *a, **k: habit)
    monkeypatch.setattr(recommend, "precedent", forbidden)
    assert diary.plan(Q).decision == reflection.View("consider", (habit,))


def test_withdrawal_before_final_selection_cancels_analogy(diary, monkeypatch):
    lookup = recommend.precedent

    def withdraw(*args):
        result = lookup(*args)
        assert result == 1
        assert "Withdrawn" in manage_notes(diary, "forget d1")
        return result

    monkeypatch.setattr(recommend, "precedent", withdraw)
    assert not diary.context(diary.plan(Q))
