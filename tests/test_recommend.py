"""Eligibility, budgets and integrity. Synthetic vectors do not measure real retrieval."""

import json
import math

import pytest

from memory_lite import archive, decisions, recommend, reflection, signals
from memory_lite.commands import manage_notes
from memory_lite.encoder import VECTOR, Unavailable
from memory_lite.store import Store
from regression import fit_preferences, probe_audience
from tests.test_decisions import Judge

ASK = "Quelle activité me conseillerais-tu pour ce week-end ?"
VIEW = "Ich zeichne gerne draußen und lasse mir dafür viel Zeit."
OTHER = "The garage is behind the garden."


def vector(x=1.0, y=0.0):
    return (x, y, *([0.0] * 382))


class Encoder:
    multilingual = True
    logit = -9.0

    def __init__(self):
        self.queries = 0
        self.sent = {VIEW: vector(), OTHER: vector(0, 1)}

    def query(self, text):
        self.queries += 1
        return vector()

    def passages(self, items):
        return [VECTOR.pack(*self.sent.get(s, vector(0, 1))) for s in items]

    def nearest(self, *args):
        return [(1, 0.8), (2, 0.74), (3, 0.73)]

    def rank(self, q, docs):
        return [self.logit] * len(docs)


def test_public_calibration_files_are_complete_and_separate():
    raw = fit_preferences.examples()
    assert len(raw) == 44
    lines = {s for row in raw for s in row.values()}
    assert len(lines) == 176
    assert not lines.intersection(s for row in probe_audience.SUBJECTS for s in row[1:])
    for role in recommend._roles():
        assert len(role.typical) == len(role.weights) == 384
        assert all(
            math.isfinite(v) for v in (*role.typical, *role.weights, role.intercept)
        )


def test_wrong_coefficients_do_not_trigger_a_new_inference(monkeypatch):
    signals.parameters.cache_clear()
    monkeypatch.setattr(signals, "PARAMETERS", "0" * 64)
    with pytest.raises(ValueError):
        recommend._roles()


@pytest.fixture()
def store(tmp_path, monkeypatch):
    role = recommend.Role(vector(0, 0), vector(), 0.0)
    monkeypatch.setattr(recommend, "_roles", lambda: (role, role))
    db = Store(tmp_path, encoder=Encoder(), assessor=Judge(), language="en")
    assert db.archive_entry(text=VIEW) == 1
    assert db.archive_entry(text=OTHER) == 2
    return db


def test_recommendation_is_provisional_and_preview_follows_the_wire(store):
    plan = store.plan(ASK)
    assert plan.decision.mode == "consider" and plan.decision.ids == (1,)
    suffix = store.context(plan)
    assert VIEW in suffix and OTHER not in suffix
    assert "Possible preference" in suffix and len(suffix.encode()) <= 640
    preview = manage_notes(store, "why " + ASK)
    assert (
        "Possible preference" in preview
        and f"d1 · {len(suffix.encode())} bytes" in preview
    )
    assert not store.assessor.calls
    assert not store.learn(ASK)
    manage_notes(store, "forget d1")
    assert not store.context(plan)
    assert not store.context(store.plan(ASK))
    assert VIEW not in manage_notes(store, "why " + ASK)


@pytest.mark.parametrize("action", ["pause", "deep off"])
def test_explicit_controls_precede_any_additional_embedding(store, action):
    manage_notes(store, action)
    assert not store.context(store.plan(ASK))
    assert store.encoder.queries == 0


def test_drafts_and_direct_hits_do_not_enter_the_fallback(store):
    query = "Draft a short reply to my colleague."
    draft = store.plan(query)
    assert draft.draft and not draft.decision
    store.encoder.logit = 3.5
    assert store.plan(ASK).decision.mode == "candidate"
    assert store.encoder.queries == 0


@pytest.mark.parametrize(
    "kind", ["fact", "episode", "outcome", "counterexample", "advice"]
)
def test_reported_advice_or_fact_never_becomes_a_preference(store, kind):
    with store.connect(write=True) as db:
        decisions.annotate(db, 1, kind, None)
    assert not store.context(store.plan(ASK))


def test_only_explicit_criterion_can_skip_the_preference_classifier(store, monkeypatch):
    yes, no = [recommend.Role(vector(0, 0), v, 0) for v in (vector(), vector(0, 1))]
    monkeypatch.setattr(recommend, "_roles", lambda: (yes, no))
    assert not store.context(store.plan(ASK))
    with store.connect(write=True) as db:
        decisions.annotate(db, 1, "criterion", None)
    assert VIEW in store.context(store.plan(ASK))
    monkeypatch.setattr(recommend, "_roles", lambda: (no, yes))
    assert not store.context(store.plan(ASK))


def test_tie_against_different_role_is_still_a_tie(store):
    line = "Mein Bruder mag das Zeichnen unter freiem Himmel."
    store.encoder.sent[line] = vector()
    assert store.archive_entry(text=line) == 3
    with store.connect(write=True) as db:
        decisions.annotate(db, 3, "advice", None)
    assert not store.context(store.plan(ASK))


def test_optional_assessor_can_reject_a_provisional_preference(store):
    manage_notes(store, "deep on 3")
    store.assessor.data = {"action": "skip"}
    assert not store.context(store.plan(ASK))
    assert len(store.assessor.calls) == 1
    data = json.loads(store.assessor.calls[0]["input"][0]["text"])
    assert [r["text"] for r in data["sources"]] == [VIEW]
    assert not store.report()


def test_a_correction_or_withdrawal_during_local_scoring_cancels_the_turn(store):
    def changed(_):
        manage_notes(store, "forget d1")
        return vector()

    store.encoder.query = changed
    assert not store.context(store.plan(ASK))


@pytest.mark.parametrize("issue", ["absent", "tamper", "busy", "nan", "no_rank", "old"])
def test_weak_vectors_alone_are_not_evidence(store, issue):
    if issue in ("absent", "tamper"):
        with store.connect(write=True) as db:
            db.execute(
                "DELETE FROM archive_vectors WHERE id=1"
                if issue == "absent"
                else "UPDATE archive_vectors SET checksum=zeroblob(32) WHERE id=1"
            )
    elif issue == "busy":

        def fail(_):
            raise Unavailable()

        store.encoder.query = fail
    elif issue == "nan":
        store.encoder.query = lambda _: vector(float("nan"))
    elif issue == "no_rank":
        store.encoder.nearest = lambda *_: []
    else:
        store.encoder.multilingual = False
    assert not store.context(store.plan(ASK))
    assert not store.assessor.calls


def test_recommendation_cannot_drop_a_linked_exception_to_fit(store):
    with store.connect(write=True) as db:
        decisions.annotate(db, 1, "criterion", None)
        for i in range(3):
            line = f"Exception {i} applies."
            assert decisions.record(
                db,
                decisions.Statement("counterexample", line, decisions.today(), 1, True),
                approved=True,
            )
    assert archive.index(store) == 3
    assert store.plan(ASK).decision.mode == "incomplete"
    assert store.context(store.plan(ASK)) == reflection.INCOMPLETE


def test_why_puts_selected_document_before_higher_scoring_distractors(store):
    for i in range(4):
        assert store.archive_entry(text=f"I returned my {i}th book yesterday.") == i + 3
    store.encoder.nearest = lambda *_: [(k, 0.90 - k / 100) for k in range(1, 7)]
    store.encoder.rank = lambda _, items: [-10.5 if t == VIEW else -6.5 for t in items]
    assert store.plan(ASK).decision.ids == (1,)
    display = manage_notes(store, "why " + ASK)
    assert "Possible preference" in display and VIEW in display
    assert display.index(VIEW) < display.index(OTHER)


def test_why_discards_a_quote_withdrawn_during_request_classification(store):
    def changed(_):
        manage_notes(store, "forget d1")
        return vector()

    store.encoder.query = changed
    assert VIEW not in manage_notes(store, "why " + ASK)
    assert not store.assessor.calls
