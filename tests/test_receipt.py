"""A local receipt describes attached evidence, never the truth of a reply."""

import json

import pytest

from memory_lite import Directory, Roster
from memory_lite.commands import manage_notes
from memory_lite.routing import SOL
from memory_lite.sharing import principal
from memory_lite.store import Store
from tests.test_decisions import Enc, Judge

FACT = "I stored my tuning fork next to the sheet music."
ASK = "Where is my tuning fork?"
ROOM = {"platform": "cli", "session_id": "one"}
FIRST = {**ROOM, "turn_id": "t1", "model": SOL}
OK = {"completed": True, "turn_exit_reason": "text_response(stop)"}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr("memory_lite.bound", lambda _: "")
    desk = Directory(tmp_path, Roster(), encoder=Enc(), assessor=Judge(), language="en")
    assert "d1" in desk.memo("save " + FACT, **ROOM)
    return desk


def add(desk, ctx=FIRST, *, question=ASK, payload=None, **kw):
    req = (
        {"model": SOL, "input": [{"role": "user", "content": question}]}
        if payload is None
        else payload
    )
    updated = desk.rewrite(
        req, **ctx, provider="openai-codex", api_mode="codex_responses", **kw
    )
    return (updated or {}).get("request", req)


def run(desk, ctx=FIRST, *, question=ASK, **updated):
    desk.start_turn(**ctx, user_message=question)
    out = add(desk, ctx, question=question)
    desk.finish(**ctx, **{**OK, **updated})
    return out["input"][-1]["content"]


def last(desk, **opts):
    return desk.memo("why", **{**ROOM, **opts})


def test_only_the_inserted_archive_section_counts(desk, monkeypatch):
    assert "No current" in last(desk)
    wire = run(desk)
    section = wire.removeprefix(ASK + "\n\n")
    assert FACT in section
    assert "Archive read preview" in desk.memo("why " + ASK, **ROOM)
    monkeypatch.setattr(
        desk.local.store, "recall", lambda *a, **kw: pytest.fail("replayed query")
    )
    msg = last(desk)
    assert f"d1 · {len(section.encode())} bytes" in msg and "/memo source d1" in msg
    assert FACT not in msg and ASK not in msg
    assert last(desk) == msg
    assert "No current" in last(desk, session_id="two")
    assert "No current" in last(desk, platform="tui")
    assert "No current" in last(desk, session_id="")
    assert not desk.local.store.assessor.calls
    entry = desk.local.last_read("cli", "one")
    assert entry.ids == (1,) and entry.follow_up()[1] == (1,)
    assert FACT not in str(vars(entry)) and ASK not in str(vars(entry))


def test_keep_linked_ids_and_never_advance_to_the_newest_document(desk):
    for cmd in (
        "cases choice I chose the larger recording room.",
        "cases outcome d2 The recording was hard to hear.",
        "cases counterexample d2 For a debate I choose soundproofing.",
    ):
        desk.memo(cmd, **ROOM)
    manage_notes(desk.local.store, "deep on 4")
    desk.local.store.assessor.data = {
        "action": "review",
        "quotes": ["I chose the larger recording room."],
    }
    result = run(desk, question="How did the choice of the larger room turn out?")
    view = desk.local.last_read("cli", "one")
    assert sorted(view.ids) == [2, 3, 4]
    assert all(f"d{i}" in result for i in view.ids)
    assert ", ".join(f"d{i}" for i in view.ids) in last(desk)
    assert view.follow_up()[1] == view.ids[:2]
    assert "d1" not in last(desk)
    assert len(desk.local.store.assessor.calls) == 1


@pytest.mark.parametrize(
    "cmd",
    [
        "pause",
        "forget d1",
        "source d1 manual",
        "save Another line to change the archive.",
    ],
)
def test_generation_changes_revoke_the_receipt(desk, cmd):
    assert FACT in run(desk)
    assert "d1" in last(desk)
    desk.memo(cmd, **ROOM)
    assert "No current" in last(desk)
    assert "d1" not in last(desk)
    if cmd == "source d1 manual":
        desk.memo("source d1 restore", **ROOM)
        assert "d1" not in last(desk)


@pytest.mark.parametrize(
    "failure",
    [
        {"failed": True},
        {"interrupted": True},
        {"completed": False},
        {"turn_exit_reason": ""},
    ],
)
def test_failed_or_cancelled_turns_leave_no_stale_receipt(desk, failure):
    run(desk)
    assert "d1" in last(desk)
    run(desk, **failure)
    assert "No current" in last(desk)


def test_unsupported_or_unattached_must_not_create_a_receipt(desk):
    run(desk)
    desk.start_turn(**{**FIRST, "model": "other"}, user_message=ASK)
    assert "No current" in last(desk)
    desk.start_turn(**FIRST, user_message=ASK)
    add(desk, payload={"model": SOL, "input": [{"role": "assistant", "content": ASK}]})
    desk.finish(**FIRST, **OK)
    assert "No current" in last(desk)
    # Even a verbatim copy of the preexisting section is not proof of insertion.
    wire = run(desk)
    desk.start_turn(**FIRST, user_message=ASK)
    assert add(desk, question=wire)["input"][-1]["content"] == wire
    desk.finish(**FIRST, **OK)
    assert "No archive quotes" in last(desk)
    assert not desk.local.last_read("cli", "one").follow_up()


def test_latest_start_wins_and_a_new_turn_clears_an_old_positive(desk):
    desk.start_turn(**FIRST, user_message=ASK)
    assert FACT in add(desk)["input"][-1]["content"]
    assert "No current" in last(desk)
    desk.local.store.encoder.logit = -12
    assert run(desk, {**FIRST, "turn_id": "later"}) == ASK
    assert "No archive quotes" in last(desk)
    desk.finish(**FIRST, **OK)
    assert "No archive quotes" in last(desk)
    assert not desk.local.last_read("cli", "one").follow_up()


def test_private_draft_has_receipt_but_cannot_seed_followup(desk):
    question = "帮我给同事起草一条消息，说一下音叉放哪了。"
    desk.start_turn(**FIRST, user_message=question)
    body = {
        "model": SOL,
        "input": [
            {"role": "user", "content": [{"type": "input_text", "text": question}]}
        ],
    }
    out = add(desk, payload=body)
    assert FACT in json.dumps(out, ensure_ascii=False)
    assert out["input"][-1]["content"][0]["text"] != question
    desk.finish(**FIRST, **OK)
    assert "d1" in last(desk)
    assert not desk.local.last_read("cli", "one").follow_up()


def test_receipts_are_owner_only_and_bounded_in_process(desk, tmp_path):
    run(desk)
    entry = desk.local.last_read("cli", "one")
    member = Store(tmp_path / "member", member=principal("22"), language="en")
    assert "No current" in manage_notes(member, "why", recent=entry)
    restart = Directory(tmp_path, Roster(), language="en")
    assert "No current" in last(restart)
    for i in range(128):
        desk.start_turn(
            **{**FIRST, "session_id": str(i), "model": "unsupported"}, user_message="x"
        )
    assert "No current" in last(desk)
    assert len(desk.local._recent) <= 128


def test_gateway_cli_command_receives_local_transport_in_the_same_session(desk):
    # Both pinned versions route CLI turns as 'cli' but send the slash
    # command through a 'local' source. Never fall back to another session.
    from types import SimpleNamespace

    run(desk)
    source = SimpleNamespace(platform=SimpleNamespace(value="local"))
    assert "d1" in last(desk, platform="local", source=source)
    assert "No current" in last(desk, platform="local", session_id="two", source=source)
    assert "No current" in last(desk, platform="tui")
    assert desk.local.last_read("telegram", "one") is None
    assert "d1" not in last(
        desk, platform="local", source=SimpleNamespace(platform="telegram")
    )
    # A new local turn invalidates the receipt before any network call.
    desk.start_turn(
        **{**FIRST, "platform": "local", "turn_id": "new"}, user_message=ASK
    )
    assert "No current" in last(desk)
    assert "No current" in last(desk, platform="local", source=source)
