"""A manual-only archive family stays searchable without becoming model context."""

import json
import sqlite3

import pytest

from memory_lite import archive, decisions, library, reflection
from memory_lite.commands import manage_notes
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression.probe_behavior import outgoing
from tests.test_decisions import Enc, Judge

REPORT = "My brother always chooses quiet wheels on a suitcase."
VISIBLE = "I took a small raincoat on a recent train journey."
ASK = "What kind of suitcase should I choose?"


class Recorder(Enc):
    def __init__(self):
        self.ranked = []

    def rank(self, query, docs):
        self.ranked += docs
        return super().rank(query, docs)


@pytest.fixture
def owner(tmp_path):
    return Store(tmp_path, encoder=Recorder(), assessor=Judge(), language="en")


def policy(store):
    with store.connect() as db:
        return {r[0] for r in db.execute("SELECT id FROM archive_manual")}


def test_restriction_before_reranking_persists_and_preserves_manual_search(
    owner, tmp_path
):
    assert owner.archive_entry(text=REPORT) == 1
    plan = owner.plan(ASK)
    assert REPORT in owner.context(plan)
    before = len(owner.encoder.ranked)
    assert "manual only" in manage_notes(owner, "source d1 manual")
    assert not owner.context(plan)
    assert policy(owner) == {1}
    assert "0 changed" in manage_notes(owner, "source d1 manual")
    assert outgoing(TurnRoutes(owner), 0, ASK) == ASK
    assert REPORT not in manage_notes(owner, "why " + ASK)
    assert len(owner.encoder.ranked) == before
    assert not owner.assessor.calls

    s = Store(tmp_path, encoder=Recorder(), language="en")
    for cmd in ("source d1", "search suitcase", "grep suitcase", "find suitcase"):
        result = manage_notes(s, cmd)
        assert REPORT in result
        if cmd != "grep suitcase":
            assert "Manual only" in result
    assert not s.context(s.plan(ASK))
    assert "1 changed" in manage_notes(s, "source d1 restore")
    assert REPORT in s.context(s.plan(ASK))
    assert not owner.context(plan)
    assert not policy(s)


def test_other_evidence_can_still_be_quoted_without_the_restricted_one(owner):
    owner.archive_entry(text=REPORT)
    owner.archive_entry(text=VISIBLE)
    manage_notes(owner, "source d1 manual")
    context = outgoing(TurnRoutes(owner), 0, ASK)
    assert VISIBLE in context and REPORT not in context
    assert owner.encoder.ranked == [VISIBLE]
    assert REPORT not in manage_notes(owner, "why " + ASK)
    assert REPORT in manage_notes(owner, "search " + ASK)


def test_filter_before_auxiliary_call_and_on_followups(owner):
    for text in (REPORT, VISIBLE):
        owner.archive_entry(text=text)
    manage_notes(owner, "deep on 6")
    manage_notes(owner, "source d1 manual")
    owner.assessor.data = {"action": "lookup", "quotes": [REPORT]}
    with owner.connect() as db:
        g = decisions.controls(db).generation
        rows = library.read(db, [1, 2])
        # Even a caller supplying an explicit, stale restricted ID cannot
        # include the document in a model request or force it into an answer.
        assert not reflection.context(db, reflection.View("lookup", (1,)))
        payload, allowed = reflection.packet(
            ASK, [library.Source(library.Hit(1), rows[1])]
        )
        assert not allowed and REPORT not in payload
        with pytest.raises(ValueError):
            reflection.parse(
                owner.assessor.data, list(rows.values()), ASK, learning=False
            )
    plan = owner.plan("And for tomorrow?", previous=(g, (1,)))
    assert not owner.context(plan)
    assert len(owner.assessor.calls) == 1
    wire = json.loads(owner.assessor.calls[0]["input"][0]["text"])
    assert [r["text"] for r in wire["sources"]] == [VISIBLE]
    assert REPORT not in repr(owner.assessor.calls)
    assert REPORT not in owner.encoder.ranked


def test_restriction_is_atomic_across_links_revisions_and_future_observations(owner):
    commands = (
        "cases choice I chose the bigger room.",
        "cases outcome d1 The recording was hard to hear.",
        "cases counterexample d1 Sometimes I need a quiet room.",
        "cases choice My bicycle has a bell.",
    )
    for i, cmd in enumerate(commands, 1):
        assert f"d{i}" in manage_notes(owner, cmd)
    assert "3 changed" in manage_notes(owner, "source d2 manual")
    assert policy(owner) == {1, 2, 3}
    assert "Manual only" in manage_notes(owner, "cases")
    assert "d5" in manage_notes(owner, "cases outcome d1 The second talk was quiet.")
    assert "p1" in manage_notes(owner, "cases correction d2 The talk was hard to hear.")
    assert "d6" in manage_notes(owner, "accept p1")
    assert policy(owner) == {1, 2, 3, 5, 6}
    assert "p2" in manage_notes(owner, "cases correction d1 I chose the larger studio.")
    assert "d7" in manage_notes(owner, "accept p2")
    assert policy(owner) == {1, 2, 3, 5, 6, 7}
    assert "6 changed" in manage_notes(owner, "source d6 restore")
    assert not policy(owner)
    assert "6 changed" in manage_notes(owner, "source d7 manual")
    manage_notes(owner, "forget d1")
    assert policy(owner) == {7}
    manage_notes(owner, "forget d7")
    assert not policy(owner)
    assert "d4" in manage_notes(owner, "source d4")


def test_policy_changes_never_enable_a_paused_profile(owner):
    owner.archive_entry(text=REPORT)
    manage_notes(owner, "pause")
    for name in ("manual", "restore"):
        msg = manage_notes(owner, "source d1 " + name)
        assert "d1" in msg and not owner.context(owner.plan(ASK))
        assert not owner.encoder.ranked
        assert "No matching" in manage_notes(owner, "source d99 " + name)
    manage_notes(owner, "resume")
    assert REPORT in owner.context(owner.plan(ASK))


def test_manual_visibility_is_owner_only(tmp_path, owner):
    from memory_lite.sharing import principal

    member = Store(tmp_path / "member", member=principal("7"), language="en")
    assert "private" in manage_notes(member, "source d1 manual")
    with owner.connect(write=True) as db:
        archive.remember(
            db,
            archive.Document(
                "author", "other", decisions.today(), REPORT, REPORT
            ).validate(),
        )
    assert "No matching" in manage_notes(owner, "source d1 restore")
    assert not policy(owner)


def test_no_partial_policy_change_on_database_error(owner):
    manage_notes(owner, "cases choice I used a quiet room.")
    manage_notes(owner, "cases outcome d1 We heard the speaker clearly.")
    with owner.connect(write=True) as db:
        db.execute("""CREATE TRIGGER fail_visibility AFTER INSERT ON archive_manual
          WHEN new.id=2 BEGIN SELECT RAISE(ABORT,'test transaction'); END""")
        g = decisions.controls(db).generation
    with pytest.raises(sqlite3.IntegrityError), owner.connect(write=True) as db:
        archive.manual_only(db, 1, True)
    assert not policy(owner)
    with owner.connect() as db:
        assert decisions.controls(db).generation == g
