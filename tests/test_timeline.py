"""Treat a history question as an intent signal, never as permission."""

from pathlib import Path

import pytest

from memory_lite import archive, decisions, recommend, reflection, signals
from memory_lite.commands import manage_notes
from memory_lite.encoder import VECTOR
from memory_lite.store import Store
from regression import fit_preferences, probe_behavior, probe_timeline

QUESTION = "How many times did I visit the island this spring?"
FIRST = "I went to the island by ferry on Tuesday."
SECOND = "I went to the island again on Friday."
DISTRACTOR = "I enjoy working with maps."


def vec(x=1.0, y=0.0):
    return (x, y) + (0.0,) * 382


class Encoder:
    state = "正常"
    multilingual = True

    def __init__(self):
        self.scores = {FIRST: -2.0, SECOND: -2.4}
        self.vectors = {}
        self.dense = []
        self.scored = []

    def clear(self):
        self.dense.clear()
        self.scored.clear()

    def queries(self, texts):
        return [self.query(t) for t in texts]

    def query(self, value):
        return vec()

    def passages(self, lines):
        return [VECTOR.pack(*self.vectors.get(s, vec())) for s in lines]

    def nearest(self, *args):
        return [(1, 0.91), (2, 0.89), (3, 0.87)]

    def rank(self, text, lines):
        self.scored.extend(lines)
        return [self.scores.get(s, -8.0) for s in lines]


@pytest.fixture()
def book(tmp_path, monkeypatch):
    encoder = Encoder()
    store = Store(tmp_path, encoder=encoder, language="en")
    for k, line in enumerate((FIRST, SECOND, DISTRACTOR), 1):
        assert store.archive_entry(text=line) == k
    encoder.prediction = {"history": 0.5, "event": 0.5}
    encoder.signal = {"decline": -1.0, "personal": 0.4, "speaker": 0.6, "other": -0.4}

    def role(label):
        return recommend.Role(vec(0, 0), vec(0, 0), encoder.prediction.get(label, -1.0))

    monkeypatch.setattr(recommend, "_role", role)
    monkeypatch.setattr(
        signals, "strength", lambda label, v: encoder.signal.get(label, -1.0)
    )
    return store


def enable(store):
    reply = manage_notes(store, "deep timeline")
    assert "timeline" in reply and "1,536" in reply
    with store.connect() as db:
        state = decisions.controls(db)
        assert state.archive_mode == "timeline" and not state.review_allowed
        assert state.local_writer and state.used == 0


def test_separate_mode_receipt_and_restore(book):
    assert book.assessor is None
    assert not book.context(book.plan(QUESTION))
    enable(book)
    view = book.plan(QUESTION)
    assert view.decision.mode == "timeline" and view.decision.ids == (1, 2)
    hint = manage_notes(book, "why " + QUESTION)
    assert "Partial history" in hint and "d1, d2" in hint
    with book.connect() as db:
        assert not decisions.controls(db).review_allowed
    ids, size, content = probe_behavior.deliver(
        book, QUESTION, {1: FIRST, 2: SECOND}, max_bytes=1536
    )
    assert ids == (1, 2) and 0 < size <= 640 and reflection.HISTORY in content
    manage_notes(book, "deep read")
    assert not book.context(view) and not book.context(book.plan(QUESTION))


@pytest.mark.parametrize(
    "reason",
    [
        "intent",
        "other",
        "speaker",
        "event",
        "pause",
        "off",
        "native",
        "manual",
        "stale",
        "withdraw",
        "advice",
        "unavailable",
        "attribution",
    ],
)
def test_no_recovery_after_refusal_or_invalid_source(book, reason, monkeypatch):
    enable(book)
    model = book.encoder
    if reason == "intent":
        model.prediction["history"] = 0.199
    elif reason == "other":
        model.signal["other"] = 0.1
    elif reason == "speaker":
        model.signal["speaker"] = -0.1
    elif reason == "event":
        model.prediction["event"] = -0.001
    elif reason == "pause":
        manage_notes(book, "pause")
    elif reason == "off":
        manage_notes(book, "deep off")
    elif reason == "native":
        model.multilingual = False
    elif reason == "manual":
        # Manual-only must not appear anywhere. Leave no other eligible report.
        manage_notes(book, "source d1 manual")
        manage_notes(book, "source d2 manual")
    elif reason == "stale":
        with book.connect(write=True) as db:
            db.execute("UPDATE archive_vectors SET checksum=X'00' WHERE id=1")
    elif reason == "withdraw":
        prior = book.plan(QUESTION)
        manage_notes(book, "forget d1")
        assert not book.context(prior)
        manage_notes(book, "forget d2")
    elif reason == "advice":
        with book.connect(write=True) as db:
            decisions.annotate(db, 1, "advice", None)
    elif reason == "unavailable":
        monkeypatch.setattr(model, "queries", lambda lines: [])
    else:
        model.signal["personal"] = -0.3
        model.attribution = lambda *args: [None, None]
    assert not book.context(book.plan(QUESTION))


def test_removing_one_turn_invalidates_in_flight_material(book):
    enable(book)
    plan = book.plan(QUESTION)
    assert FIRST in book.context(plan)
    manage_notes(book, "source d1 manual")
    assert not book.context(plan)
    assert FIRST not in (book.context(book.plan(QUESTION)) or "")
    manage_notes(book, "source d1 restore")
    assert FIRST in book.context(book.plan(QUESTION))


def test_expansion_never_adds_a_weaker_result_to_a_direct_answer(book):
    book.encoder.scores[FIRST] = 2.0
    before = book.context(book.plan(QUESTION))
    assert FIRST in before and SECOND not in before
    enable(book)
    assert book.context(book.plan(QUESTION)) == before
    # Evaluate the full shortlist even if a distractor is among the first two.
    book.encoder.scores.update({FIRST: 0.9, SECOND: 0.8})
    view = book.plan(QUESTION).decision
    assert view.ids == (1, 2) and view.mode == "candidate"


def test_rank_floor_and_single_candidate_margin(book):
    enable(book)
    book.encoder.scores = {FIRST: -4.5, SECOND: -5.4}
    assert not book.context(book.plan(QUESTION))
    book.encoder.scores[SECOND] = -5.5
    assert book.plan(QUESTION).decision.ids == (1,)
    book.encoder.scores[FIRST] = -4.51
    assert not book.context(book.plan(QUESTION))


def test_no_new_review_calls_or_implicit_activation(book):
    assert "timeline" not in str(book.plan(QUESTION).decision)
    assert manage_notes(book, "deep timeline 5").startswith("/memo deep")
    assert not book.context(book.plan(QUESTION))
    book.encoder.multilingual = False
    assert "requires" in manage_notes(book, "deep timeline")
    with book.connect() as db:
        assert decisions.controls(db).mode == "read"


def test_approved_long_direct_reports_can_fit_without_promoting_any_other_records(book):
    q = "Was the beach before or after the pier?"
    docs = [
        "I stopped at the beach. " + "Beige sand. " * 25,
        "I visited the pier. " + "Grey sky. " * 31,
    ]
    for k, line in enumerate(docs, 4):
        assert book.archive_entry(text=line.strip()) == k
    book.encoder.nearest = lambda *args: [(4, 0.9), (5, 0.89), (1, 0.85)]
    book.encoder.scores = {line.strip(): float(6 - i) for i, line in enumerate(docs)}
    before = book.plan(q)
    assert before.decision.ids == (4,)
    enable(book)
    view = book.plan(q)
    assert view.decision.mode == "timeline" and view.decision.ids == (4, 5)
    assert 640 < len(book.context(view).encode()) <= 1536
    manage_notes(book, "pause")
    assert not book.context(view)


def test_recollection_fixtures_are_separate_and_approved():
    bank = fit_preferences.history_examples()
    originals = {text for row in bank for text in row[1:]}
    assert len(bank) == 80 and len(originals) == 320
    assert len({r[0] for r in bank}) == 34
    test = probe_timeline.rows()
    assert len({r["language"] for r in test}) == 24
    for row in test:
        assert not originals.intersection(row.values())
        for column in ("one", "two", "reported"):
            x = row[column]
            archive.Document(column, "owner", "2026-03-07", x, x).validate()
        for k in (*probe_timeline.PRIMARY, "missing"):
            assert reflection.safe(row[k])


def test_synthetic_pair_control_does_not_restore_a_withdrawn_record(tmp_path):
    counts = probe_timeline.check(
        Path(tmp_path), probe_timeline.rows()[0], 0, Encoder()
    )
    assert len(counts) == 15
    assert counts["timeline/withdrawn"]["any_owner"] == 0


def test_three_large_reports_never_evict_the_first_verified_match(book):
    lines = [f"Report {j}. " + "色" * 150 for j in range(3)]
    for index, line in enumerate(lines, 4):
        assert book.archive_entry(text=line) == index
    book.encoder.nearest = lambda *args: [(4, 0.9), (5, 0.89), (6, 0.85)]
    # Rank all records so the packing step receives three admissible matches.
    book.encoder.scores = {line: 0.9 - i / 4 for i, line in enumerate(lines)}
    assert book.plan(QUESTION).decision.ids == (4,)
    enable(book)
    plan = book.plan(QUESTION)
    text = book.context(plan)
    assert plan.decision.ids == (4, 5) and plan.decision.mode == "timeline"
    assert lines[0] in text and lines[1] in text and lines[2] not in text
    assert text.startswith(reflection.HISTORY) and len(text.encode()) <= 1536


def test_archive_mode_is_preserved_across_pause_and_disables_paid_assessment(book):
    from tests.test_decisions import Judge

    book.assessor = Judge()
    enable(book)
    manage_notes(book, "pause")
    assert not book.context(book.plan(QUESTION))
    assert "paused" in manage_notes(book, "deep")
    manage_notes(book, "resume")
    assert book.plan(QUESTION).decision.mode == "timeline"
    with book.connect() as db:
        state = decisions.controls(db)
    assert (
        not book.assessor.calls
        and state.used == 0
        and not decisions.reserve(book, state.generation)
    )
    assert "timeline" in manage_notes(book, "deep")
    manage_notes(book, "auto off")
    with book.connect() as db:
        assert not decisions.controls(db).local_writer


def test_expanding_an_approved_record_cannot_extend_its_lifetime(book):
    enable(book)
    captured = book.plan(QUESTION)
    assert captured.decision.ids == (1, 2)
    manage_notes(book, "deep off")
    assert not book.context(captured)
    manage_notes(book, "deep timeline")
    assert not book.context(captured)


def test_draft_and_existing_notebook_plan_never_start_secondary_history_lookup(
    book, monkeypatch
):
    from types import SimpleNamespace

    from memory_lite import library

    enable(book)
    with book.connect() as db:
        state = decisions.controls(db)
    sources = library.search(book, QUESTION, state.generation)

    def unexpected(*args, **kwargs):
        pytest.fail("A protected plan or draft cannot enter the fallback")

    monkeypatch.setattr(recommend, "timeline", unexpected)
    for draft, ids in ((True, ()), (False, (5,))):
        p = SimpleNamespace(generation=state.generation, draft=draft, ids=ids)
        local, skipped = reflection.local_view(
            book, p, QUESTION, sources, vector=vec(), timeline=True
        )
        assert local is None and not skipped
