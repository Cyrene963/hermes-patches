"""The owner can teach an explicit decision with no assistant or external services."""

import pytest

from memory_lite import decisions, library
from memory_lite.commands import manage_notes
from memory_lite.store import Store
from tests.test_decisions import Enc, Judge

CHOICE = "Elegí la sala espaciosa a pesar del ruido."
OUTCOME = "En la primera reunión no se oía bien la grabación."
EXCEPTION = "小组讨论时，隔音比面积重要。"
SUGGESTION = "友人には広い部屋を勧めました。"
REVISED = "La grabación de la primera reunión quedó en silencio."


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path, encoder=Enc(), assessor=Judge(), language="en")


def counts(store):
    with store.connect() as db:
        return tuple(
            db.execute("SELECT count(*) FROM " + k).fetchone()[0]
            for k in ("documents", "decisions", "archive_vectors", "proposals")
        )


def test_linked_case_reuses_the_same_rendering_and_withdrawal(store):
    assert "cases help" in manage_notes(store, "help")
    assert "outcome" in manage_notes(store, "cases help")
    actions = [
        ("choice", CHOICE),
        ("outcome d1", OUTCOME),
        ("counterexample d1", EXCEPTION),
        ("advice", SUGGESTION),
    ]
    for i, (kind, text) in enumerate(actions, 1):
        assert f"d{i}" in manage_notes(store, f"cases {kind} {text}")
    assert counts(store) == (4, 4, 4, 0)
    case = manage_notes(store, "source d1")
    assert all(s in case for s in ("Choice", "Outcome d2", "Counterexample d3", CHOICE))
    assert "→ d1" in manage_notes(store, "source d2")
    assert SUGGESTION in manage_notes(store, "cases")
    plan = store.plan("How did the recording sound?")
    body = store.context(plan)
    assert all(s in body for s in (CHOICE, OUTCOME, EXCEPTION))
    assert SUGGESTION not in body
    assert "Withdrawn" in manage_notes(store, "forget d1")
    assert not store.context(plan)
    assert counts(store) == (1, 1, 1, 0)
    assert SUGGESTION in manage_notes(store, "source d4")
    assert "not saved" in manage_notes(store, "cases choice " + CHOICE)
    assert not store.assessor.calls and not store.report()


def test_revision_always_requires_confirmation_and_preserves_parent(store):
    manage_notes(store, "deep auto 1")
    manage_notes(store, "cases choice " + CHOICE)
    manage_notes(store, "cases outcome d1 " + OUTCOME)
    receipt = manage_notes(store, "cases correction d2 " + REVISED)
    assert "/memo accept p1" in receipt and "/memo reject p1" in receipt
    assert REVISED not in receipt and REVISED in manage_notes(store, "pending")
    assert counts(store) == (2, 2, 2, 1)
    assert "Superseded" not in manage_notes(store, "source d2")
    assert "Accepted d3" in manage_notes(store, "accept p1")
    with store.connect() as db:
        rows = library.read(db, [1, 2, 3])
        assert not decisions.available(rows[2])
        assert (
            rows[3]["kind"] == "outcome"
            and rows[3]["parent"] == 1
            and rows[3]["revises"] == 2
        )
        assert rows[3]["dated"] == decisions.today()
    assert "not saved" in manage_notes(
        store, "cases correction d2 La segunda sala tenía eco."
    )
    assert "Outcome d3" in manage_notes(store, "source d1")
    assert "Outcome d2" not in manage_notes(store, "source d1")
    assert not store.assessor.calls and not store.report()


def test_withdrawal_rejects_inflight_correction_and_transitive_links(store):
    manage_notes(store, "cases choice " + CHOICE)
    manage_notes(store, "cases outcome d1 " + OUTCOME)
    manage_notes(store, "cases correction d2 " + REVISED)
    assert counts(store) == (2, 2, 2, 1)
    manage_notes(store, "forget d1")
    with pytest.raises(ValueError):
        manage_notes(store, "accept p1")
    assert counts(store) == (0, 0, 0, 0)


def test_manual_learning_when_disabled_never_changes_automatic_preferences(store):
    manage_notes(store, "auto off")
    manage_notes(store, "pause")
    assert "d1" in manage_notes(
        store, "cases criterion  Yleensä  valitsen hiljaisen paikan."
    )
    assert "Yleensä  valitsen" in manage_notes(store, "source d1")
    assert "not saved" in manage_notes(store, "cases outcome d1 Not a choice.")
    assert "d2" in manage_notes(store, "cases counterexample d1 " + EXCEPTION)
    assert "p1" in manage_notes(
        store, "cases correction d1 I prefer quiet spaces at work."
    )
    assert "rejected" in manage_notes(store, "reject p1")
    assert counts(store) == (2, 2, 2, 0)
    assert "paused" in manage_notes(store, "status") and not store.learning()
    assert not store.context(store.plan("What do I prefer?"))
    assert not store.assessor.calls


@pytest.mark.parametrize(
    "cmd",
    [
        "cases outcome",
        "cases history something",
        "cases outcome No parent",
        "cases counterexample p5 text",
        "cases correction a2 text",
        "cases counterexample d1",
        "cases correction d0 wrong",
        "cases outcome d2x wrong",
        "cases outcome d777 missing",
        "cases choice d2 wrong",
        "cases choice text\n/memo forget d1",
        "cases fact ab",
        "cases episode " + "地" * 161,
    ],
)
def test_invalid_case_does_not_fall_through_to_a_trigger_note(store, cmd):
    try:
        manage_notes(store, cmd)
    except ValueError:
        pass
    assert not store.notes() and counts(store) == (0, 0, 0, 0)


def test_quoted_syntax_is_data_and_member_cannot_change_it(store, tmp_path):
    assert "d1" in manage_notes(store, "save cases choice " + CHOICE)
    assert "cases choice " in manage_notes(store, "source d1")
    member = Store(
        tmp_path, member="d" * 64, publisher=store, encoder=store.encoder, language="en"
    )
    assert "private" in manage_notes(member, "cases outcome d1 " + OUTCOME)
    assert "private" in manage_notes(member, "cases choice " + EXCEPTION)
    assert counts(store) == (1, 0, 1, 0)
    assert not member.notes()


def test_labels_and_help_follow_owner_language_without_translating_original(store):
    manage_notes(store, "lang zh")
    assert "选择" in manage_notes(store, "cases help")
    assert "选择" in manage_notes(store, "cases choice " + CHOICE)
    assert "更正" in manage_notes(store, "cases correction d1 " + EXCEPTION)
    assert EXCEPTION in manage_notes(store, "pending")
    manage_notes(store, "lang en")
    assert CHOICE in manage_notes(store, "source d1")
    assert "Correction" in manage_notes(store, "pending")
