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
    assert sum(r.get("for_other", False) for r in raw) == 24
    lines = {
        row[k] for row in raw for k in ("request", "contrast", "preference", "control")
    }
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


def test_speaker_fit_is_reproducible_and_separate_from_both_checks():
    from regression import probe_scope

    people = fit_preferences.speaker_examples()
    assert len(people) == 30 and len({r["lang"] for r in people}) == 27
    train = {text for r in people for name, text in r.items() if name != "lang"}
    assert len(train) == 240
    groups = [
        {
            text
            for r, _, _ in probe_scope.cases(second=second)
            for name, text in r.items()
            if name not in {"source", "target"}
        }
        for second in (False, True)
    ]
    assert train.isdisjoint(groups[0] | groups[1])
    assert groups[0].isdisjoint(groups[1])
    for name in ("personal", "speaker", "other"):
        d = signals.parameters()[name]
        assert len(d["weights"]) == 384
        assert all(math.isfinite(x) for x in [*d["weights"], d["intercept"]])


def screen(store, monkeypatch, *, request=1, speaker=-1):
    values = {"personal": request, "speaker": speaker, "other": -1, "decline": 0}

    def strength(name, vec):
        return values[name] * vec[0]

    def query(text):
        raise AssertionError("do not embed the question twice")

    store.encoder.queries = lambda phrases: [vector() for _ in phrases]
    store.encoder.query = query
    store.encoder.rank = lambda _, lines: [4 if line == VIEW else -9 for line in lines]
    monkeypatch.setattr(signals, "strength", strength)
    return values


def test_direct_source_screen_distinguishes_the_requested_person(store, monkeypatch):
    values = screen(store, monkeypatch)
    # Even a perfect topical match no longer overrides a negative speaker test.
    assert not store.context(store.plan(ASK))
    assert not store.assessor.calls
    assert "No quote attached" in manage_notes(store, "why " + ASK)
    assert VIEW in manage_notes(store, "search " + ASK)
    assert VIEW in manage_notes(store, "source d1")
    values["personal"] = -1
    about = "Qu'est-ce que mon voisin aime faire ?"
    assert VIEW in store.context(store.plan(about))
    values["personal"] = 1
    values["speaker"] = 1
    assert VIEW in store.context(store.plan(ASK))


def test_keep_other_independent_direct_hits_and_explicit_roles(store, monkeypatch):
    screen(store, monkeypatch)
    store.encoder.rank = lambda _, lines: [4] * len(lines)
    plan = store.plan(ASK)
    assert plan.decision.ids == (2,)
    assert OTHER in store.context(plan) and VIEW not in store.context(plan)
    with store.connect(write=True) as db:
        decisions.annotate(db, 1, "criterion", None)
    assert VIEW in store.context(store.plan(ASK))


def test_direct_veto_is_not_revived_as_a_provisional_preference(store, monkeypatch):
    values = screen(store, monkeypatch)
    assert not store.context(store.plan(ASK))
    store.encoder.rank = lambda _, docs: [-9] * len(docs)
    assert not store.context(store.plan(ASK))
    values.update(speaker=1, personal=-1)
    assert not store.context(store.plan(ASK))
    values.update(personal=1)
    assert store.plan(ASK).decision.mode == "consider"


def test_corrupt_or_stale_source_vector_is_never_a_speaker_signal(store, monkeypatch):
    screen(store, monkeypatch, speaker=1)
    with store.connect(write=True) as db:
        db.execute("UPDATE archive_vectors SET checksum=x'01' WHERE id=1")
    assert not store.context(store.plan(ASK))
    assert not store.assessor.calls


def test_weak_thematic_match_cannot_override_the_preference_floor(store, monkeypatch):
    # Two weak candidates may clearly agree on the topic without supplying
    # the asked-for attribute. Never relax a floor on a relative lead alone.
    screen(store, monkeypatch, speaker=1)
    store.encoder.sent[VIEW] = vector(0.16, math.sqrt(1 - 0.16**2))
    with store.connect(write=True) as db:
        db.execute("DELETE FROM archive_vectors WHERE id=1")
    assert archive.index(store) == 1
    store.encoder.rank = lambda _, lines: [
        -6 if line == VIEW else -11 for line in lines
    ]
    assert not store.context(store.plan(ASK))
    manage_notes(store, "forget d2")
    assert not store.context(store.plan(ASK))


def test_ask_for_a_third_person_without_confusing_a_recall_or_draft(store, monkeypatch):
    scores = screen(store, monkeypatch, request=-1, speaker=1)
    scores["other"] = 1
    third = "What would you suggest my cousin buy next?"
    assert not store.context(store.plan(third))
    assert "Skipped d1" in manage_notes(store, "why " + third)
    assert VIEW in manage_notes(store, "search " + third)

    draft = store.plan("Draft a short reply to my colleague.")
    assert draft.draft and VIEW in store.context(draft)
    scores["other"] = -1
    assert VIEW in store.context(store.plan("What did I give my cousin?"))


def test_no_personal_role_is_reintroduced_via_a_child_for_another_recipient(
    store, monkeypatch
):
    scores = screen(store, monkeypatch, request=-1, speaker=1)
    scores["other"] = 1
    with store.connect(write=True) as db:
        decisions.annotate(db, 1, "choice", None)
        decisions.annotate(db, 2, "outcome", 1)
    store.encoder.rank = lambda _, lines: [5 if s == OTHER else -4 for s in lines]
    assert not store.context(store.plan("Which model should my colleague buy?"))
    scores["other"] = -1
    text = store.context(store.plan("Which model did I buy last time?"))
    assert VIEW in text and OTHER in text


def test_subword_labels_only_annotate_development_speakers():
    from regression import probe_references

    rows = fit_preferences.speaker_examples()
    spans = fit_preferences.mentions()
    assert len(rows) == len(spans) == 30
    for row, labels in zip(rows, spans, strict=True):
        assert set(labels) == {"other", "reported", "recall"}
        for field, (a, b) in labels.items():
            assert 0 <= a < b <= len(row[field])
            assert row[field][a:b].strip()
    training = {v for row in rows for k, v in row.items() if k != "lang"}
    controls = {
        v
        for row, _, _ in probe_references.cases()
        for k, v in row.items()
        if k not in {"source", "target"}
    }
    assert training.isdisjoint(controls)
    calibration = signals.parameters()["mention"]
    for name in ["typical", "weights"]:
        assert len(calibration[name]) == 384 and all(
            math.isfinite(x) for x in calibration[name]
        )


@pytest.mark.parametrize(
    "response,keep",
    [
        ([0.35, 0.25, 0.249], False),
        ([0.349, 0.6, 0.05], True),
        ([0.35, 0.249, 0.05], True),
        ([0.35, 0.25, 0.25], True),
        ([0.35, -0.2, 0.99], False),
        ([0.35, -0.199, 0.99], True),
        (None, False),
    ],
)
def test_tighten_only_outgoing_archive_selection(store, monkeypatch, response, keep):
    values = screen(store, monkeypatch, request=-1, speaker=1)
    values["record"] = 0.10
    seen = []

    def evaluate(text, docs, model):
        assert docs == [VIEW] and model == signals.parameters()["mention"]
        seen.append(text)
        return [response]

    store.encoder.attribution = evaluate
    assert (VIEW in (store.context(store.plan(ASK)) or "")) == keep
    assert not store.assessor.calls
    assert ("Skipped d1" in manage_notes(store, "why " + ASK)) != keep
    assert VIEW in manage_notes(store, "search " + ASK)
    assert VIEW in manage_notes(store, "source d1")
    assert seen == [ASK, ASK]
    assert not hasattr(store.plan(ASK), "attribution")


def test_no_veto_can_override_screened_items_or_permissions(store, monkeypatch):
    values = screen(store, monkeypatch, request=1, speaker=-1)
    store.encoder.attribution = lambda *_: pytest.fail("no permission")
    assert not store.context(store.plan(ASK))
    values.update(personal=1, speaker=1)
    assert VIEW in store.context(store.plan(ASK))
    values.update(personal=-1, other=1)
    assert not store.context(store.plan(ASK))
    assert VIEW in store.context(store.plan("Draft a short note to a colleague."))
    values.update(other=-1)
    with store.connect(write=True) as db:
        decisions.annotate(db, 1, "fact", None)
    assert VIEW in store.context(store.plan(ASK))
    manage_notes(store, "source d1 manual")
    assert not store.context(store.plan(ASK))
    manage_notes(store, "pause")
    assert not store.context(store.plan(ASK))


@pytest.mark.parametrize("mode", ["offline", "length", "edit", "new"])
def test_generation_checked_after_veto_and_no_partial_results(store, monkeypatch, mode):
    screen(store, monkeypatch, request=-1)
    store.encoder.rank = lambda _, lines: [4] * len(lines)

    def compare(text, docs, model):
        assert set(docs) == {VIEW, OTHER}
        if mode == "offline":
            raise Unavailable()
        if mode == "length":
            return [[0.7, 0.7, 0.9]]
        if mode == "edit":
            manage_notes(store, "forget d1")
        if mode == "new":
            store.archive_entry(text="The sign is yellow.")
        return [[0.7, 0.7, 0.9]] * len(docs)

    store.encoder.attribution = compare
    assert not store.context(store.plan(ASK))


def test_topic_similarity_and_preference_must_each_apply(store, monkeypatch):
    scores = screen(store, monkeypatch, request=-1, speaker=1)
    store.encoder.attribution = lambda *args: [[0.6, 0.5, 0]] * 2
    store.encoder.rank = lambda _, lines: [5] * len(lines)
    assert store.plan(ASK).decision.ids == (2,)
    scores["record"] = 0
    store.encoder.attribution = lambda *args: [[0.6, -0.5, 0]] * 2
    assert set(store.plan(ASK).decision.ids) == {1, 2}
    scores["record"] = 0.15
    assert store.plan(ASK).decision.ids == (2,)
