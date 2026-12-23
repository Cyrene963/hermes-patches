"""One-way opt-out hints never replace explicit controls or grant consent."""

import math

import pytest

from memory_lite import decisions, signals
from memory_lite.commands import manage_notes
from memory_lite.encoder import LocalEncoder, Unavailable
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression import fit_preferences, probe_privacy
from regression.probe_behavior import outgoing
from tests.test_decisions import Enc, Judge

PRIVATE = "Me gusta explorar la ciudad. No lo anotes."
ORDINARY = "¿Cómo suelo explorar la ciudad?"
NOTE = "Prefiero hacer los recorridos a pie."
YES = (1.0, 0.0, *([0.0] * 382))
NO = (0.0, 1.0, *([0.0] * 382))


class Check(Enc):
    state = "正常"
    multilingual = True

    def __init__(self):
        self.calls = []

    def queries(self, lines):
        self.calls.append(lines)
        return [YES if s == "No lo anotes" else NO for s in lines]


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(
        signals,
        "parameters",
        lambda: {
            k: {"weights": YES, "intercept": 0}
            for k in ("decline", "personal", "speaker", "other")
        },
    )
    s = Store(tmp_path, encoder=Check(), assessor=Judge(), language="en")
    assert s.archive_entry(text=NOTE) == 1
    return s


def test_calibration_is_fictional_separate_and_bounded():
    p, n = fit_preferences.privacy_examples()
    assert len(p) == 136 and len(n) == 352
    assert len(set(p + n)) == len(p) + len(n)
    assert not set(p + n).intersection(text for _, _, text in probe_privacy.examples())
    d = signals.parameters()["decline"]
    assert len(d["weights"]) == 384 and all(
        math.isfinite(x) for x in [*d["weights"], d["intercept"]]
    )


def test_segmentation_bounds_preserve_whole_text_and_ends():
    text = "Don't. Écrire ! 不保留。Keep. Same, otra. Fin?"
    assert signals.requests(text) == [text, "Don't", "Écrire", "otra", "Fin"]
    assert signals.requests("Quelle heure est-il ?") == ["Quelle heure est-il ?"]
    assert signals.requests("One. One. One.") == ["One. One. One.", "One"]
    assert signals.requests("বাংলায় বলুন। بعد قليل؟") == [
        "বাংলায় বলুন। بعد قليل؟",
        "বাংলায় বলুন",
        "بعد قليل",
    ]


def test_stop_never_reads_a_notebook_or_calls_the_reviewer(profile, monkeypatch):
    s = profile
    manage_notes(s, "deep auto 1")

    def refuse(*a):
        pytest.fail("Attempted lookup on a withheld turn")

    with monkeypatch.context() as patch:
        patch.setattr(s, "_lookup", refuse)
        plan = s.plan(PRIVATE)
        assert plan.generation < 0 and not s.context(plan) and s.commit(plan) is None
        assert NOTE not in outgoing(TurnRoutes(s), 1, PRIVATE)
        assert "skipped" in manage_notes(s, "why " + PRIVATE)
    assert not s.assessor.calls
    with s.connect() as db:
        assert decisions.controls(db).used == 0
        assert db.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 1
    assert NOTE in manage_notes(s, "source d1")
    s.assessor.data = {"action": "lookup", "quotes": [NOTE]}
    assert NOTE in s.context(s.plan(ORDINARY))
    assert len(s.assessor.calls) == 1
    # The original message, segments and their vectors are not reusable context.
    assert "No lo anotes" not in repr(s.assessor.calls[0])


def test_literal_and_pause_precede_numerical_signals(profile):
    s = profile
    assert s.plan("Don't remember my shoe size.").generation < 0
    manage_notes(s, "pause")
    assert s.plan(ORDINARY).generation < 0
    assert s.encoder.calls == []
    manage_notes(s, "resume")
    assert NOTE in s.context(s.plan(ORDINARY))
    assert s.encoder.calls == [[ORDINARY]]


def test_pause_during_inference_is_checked_before_access(profile, monkeypatch):
    def pause(lines):
        # The inference must run outside all DB transactions.
        profile.pause(True)
        return [NO] * len(lines)

    monkeypatch.setattr(profile.encoder, "queries", pause)
    assert profile.plan(ORDINARY).generation < 0
    assert not profile.assessor.calls


def test_check_precedes_legacy_learning_and_keeps_draft_guard(profile, monkeypatch):
    monkeypatch.setattr(profile.encoder, "queries", lambda lines: [YES] * len(lines))
    assert not profile.learn("星舟项目的数据库是 PostgreSQL。")
    assert not profile.notes()
    plan = profile.plan("帮我给同事写一条消息，说明周三开会。")
    assert plan.generation < 0 and plan.draft
    assert NOTE not in profile.context(plan)


@pytest.mark.parametrize(
    "bad", [[], [(float("nan"), *YES[1:])], [(0.0,)], [(0.0,) * 384], [None]]
)
def test_invalid_signals_cannot_release_a_turn(profile, monkeypatch, bad):
    monkeypatch.setattr(profile.encoder, "queries", lambda lines: bad)
    assert profile.plan(ORDINARY).generation < 0


def test_worker_failure_is_generic_and_does_not_reach_review(
    profile, monkeypatch, caplog
):
    manage_notes(profile, "deep on 1")

    def broken(lines):
        raise Unavailable(lines[0])

    monkeypatch.setattr(profile.encoder, "queries", broken)
    assert profile.plan(ORDINARY).generation < 0
    assert ORDINARY not in caplog.text and not profile.assessor.calls


def test_no_encoder_and_legacy_profiles_keep_explicit_controls(tmp_path):
    for i, enc in enumerate([None, Enc()]):
        store = Store(tmp_path / str(i), encoder=enc)
        assert not signals.supported(enc, ORDINARY)
        assert store.plan(ORDINARY).generation >= 0
        assert store.plan("do not store this").generation < 0


def test_query_batch_reuses_the_existing_worker_protocol(monkeypatch):
    from memory_lite.encoder import VECTOR

    data = [VECTOR.pack(*x) for x in (NO, YES)]
    client = object.__new__(LocalEncoder)

    def run(op, lines):
        assert op == "query" and lines == ["uno", "dos"]
        return data

    monkeypatch.setattr(client, "_call", run)
    assert client.queries(["uno", "dos"]) == [NO, YES]


def test_first_query_vector_is_ephemeral_and_does_not_cross_turns(profile, monkeypatch):
    from memory_lite import reflection

    seen = []

    def select(store, plan, query, previous, *, vector):
        seen.append((query, vector))

    monkeypatch.setattr(reflection, "select", select)
    for text in (ORDINARY, PRIVATE, "Hello. Which places do I like?"):
        plan = profile.plan(text)
        assert not hasattr(plan, "vector")
    assert seen == [(ORDINARY, NO), ("Hello. Which places do I like?", NO)]
    assert len(profile.encoder.calls) == 3
    assert repr(NO) not in repr(signals.Screen(vector=NO))
    assert signals.screen(profile.encoder, PRIVATE).vector is None


def test_project_and_archive_receive_the_original_query_vector(profile, monkeypatch):
    from memory_lite import library, semantic

    calls = []

    def notes(*args, vector=None, **kw):
        calls.append(("notes", vector))

    def sources(*args, vector=None, **kw):
        calls.append(("sources", vector))
        return []

    monkeypatch.setattr(semantic, "search", notes)
    monkeypatch.setattr(library, "search", sources)
    for action in (
        lambda: profile.plan(ORDINARY),
        lambda: manage_notes(profile, "why " + ORDINARY),
    ):
        calls.clear()
        action()
        assert calls == [("notes", NO), ("sources", NO)]
    assert profile.encoder.calls == [[ORDINARY], [ORDINARY]]
