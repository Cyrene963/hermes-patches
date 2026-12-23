"""The plugin owns one optional turn decision. Hermes owns the session."""

import sys
from types import ModuleType, SimpleNamespace

import pytest

from memory_lite import manage_notes
from memory_lite.access import guard_telegram, may_use_notes, owner_dm
from memory_lite.routing import ASTRA, SOL, TurnRoutes, choose
from memory_lite.store import Store

CTX = {"platform": "cli", "session_id": "one", "turn_id": "a", "model": SOL}
PROVIDER = {"provider": "openai-codex", "api_mode": "codex_responses"}
REQUEST = {"model": SOL, "reasoning": {"effort": "medium", "summary": "auto"}}


def apply(routes, request=REQUEST, **changes):
    return routes.rewrite(request, **{**CTX, **PROVIDER, **changes})


def test_decide_once_retain_tools_and_clear():
    routes = TurnRoutes()
    assert apply(routes) is None
    routes.start(**CTX, message="设计任务架构")
    for _ in range(3):
        updated = apply(routes)["request"]
        assert updated["model"] == ASTRA
        assert updated["reasoning"] == {"effort": "high", "summary": "auto"}
    assert REQUEST["model"] == SOL and REQUEST["reasoning"]["effort"] == "medium"
    for field in ("session_id", "platform", "turn_id"):
        assert apply(routes, **{field: "different"}) is None
    routes.finish(**CTX)
    assert apply(routes) is None


@pytest.mark.parametrize(
    "override",
    [
        {"provider": "custom"},
        {"api_mode": "chat_completions"},
        {"model": ASTRA},
        {"request": {"model": "chosen-by-another-plugin"}},
        {"request": {"model": SOL, "reasoning": None}},
        {"request": {"model": SOL, "reasoning": {"effort": "low"}}},
        {"request": {"model": SOL, "reasoning": {"effort": "persistent"}}},
        {"request": {"model": SOL, "reasoning": {"experimental": True}}},
        {"request": None},
        {"session_id": ""},
        {"turn_id": "x" * 257},
    ],
)
def test_respect_provider_and_overrides(override):
    routes = TurnRoutes()
    routes.start(**CTX, message="架构设计")
    assert apply(routes, **override) is None


def test_stale_turn_bound_and_reuse():
    routes = TurnRoutes()
    for n in range(129):
        routes.start("cli", "one", str(n), SOL, "架构设计")
    assert apply(routes, turn_id="0") is None
    assert apply(routes, turn_id="1")
    routes.start("cli", "one", "1", SOL, "日常整理")
    assert apply(routes, turn_id="1") is None
    routes.start("cli", "one", "2", ASTRA, "设计架构")
    assert apply(routes, turn_id="2") is None


@pytest.mark.parametrize(
    "brief,expected",
    [
        ("用 Sol 设计架构", SOL),
        ("请让 GPT-6.2-Sol 设计架构", SOL),
        ("用 GPT-6.3-Astra 整理说明", ASTRA),
        ("整理说明，请用 Astra", ASTRA),
        ("please use Astra to check this", ASTRA),
        ("请使用 AstraZeneca 这个名称", SOL),
        ("不要用 Astra，帮我做架构评审", SOL),
        ("检查字数\r\n  \r\n重新设计架构", SOL),
        ("检查字数\n~~~\n请用 Astra", SOL),
        ("解释代码\n\x60\x60\x60txt\n架构设计", SOL),
        ("示例" * 240 + "用 Astra", SOL),
        ([{"text": "架构设计"}], SOL),
    ],
)
def test_brief(brief, expected):
    assert choose(brief).model == expected


def test_memo_commands(tmp_path):
    store = Store(tmp_path)
    assert "/memo replace" in manage_notes(store, "")
    assert "release@1" in manage_notes(store, "release 发版，发布 先回归")
    assert "release@1" in manage_notes(store, "list")
    assert "release@2" in manage_notes(store, "replace release 1 发布 提交前跑测试")
    with pytest.raises(ValueError):
        manage_notes(store, "replace release 1 发布 过期")
    with pytest.raises(ValueError):
        manage_notes(store, "forget release 1")
    assert "提交前跑测试" in store.recall("发布")
    assert "已从后续" in manage_notes(store, "forget release 2")
    assert store.recall("发布") is None
    assert "尚无" in manage_notes(store, "usage")
    assert "本页没有" in manage_notes(store, "list")
    with pytest.raises(ValueError):
        manage_notes(store, "list 0")
    with pytest.raises(ValueError):
        manage_notes(store, "secret 发布 12345678:" + "x" * 34)
    assert not store.notes()


def test_memo_pagination_and_recent_usage(tmp_path):
    store = Store(tmp_path)
    for n in range(7):
        manage_notes(store, f"item{n} 发版 规则{n}")
    assert "/memo list 2" in manage_notes(store, "list")
    assert "规则0" in manage_notes(store, "list 2")
    with store.connect() as con:
        for month in range(1, 14):
            con.execute(
                "INSERT INTO usage VALUES(?,?,?,1,0,1,0,0)",
                (f"2026-01-{month:02}", "main", SOL),
            )
    report = manage_notes(store, "usage")
    assert len(report.splitlines()) == 12
    assert "2026-01-13" in report and "2026-01-01" not in report


@pytest.fixture
def telegram(monkeypatch):
    env = {"TELEGRAM_ALLOWED_USERS": "456"}
    session = {
        "HERMES_SESSION_PLATFORM": "telegram",
        "HERMES_SESSION_CHAT_TYPE": "dm",
        "HERMES_SESSION_CHAT_ID": "456",
        "HERMES_SESSION_USER_ID": "456",
        "HERMES_SESSION_ACTOR_ID": "456",
        "HERMES_SESSION_ID": "one",
    }
    gate = ModuleType("gateway.platforms._shared")
    gate.platform_gate_env = lambda key: env.get(key, "")
    context = ModuleType("gateway.session_context")
    context.bound_session_env = session.get
    monkeypatch.setitem(sys.modules, gate.__name__, gate)
    monkeypatch.setitem(sys.modules, context.__name__, context)
    source = SimpleNamespace(
        platform="telegram", user_id=456, chat_id="456", chat_type="dm"
    )
    return source, env, session


@pytest.mark.parametrize(
    "change",
    [
        {"TELEGRAM_ALLOWED_USERS": ""},
        {"TELEGRAM_ALLOWED_USERS": "456,789"},
        {"TELEGRAM_ALLOWED_USERS": "*"},
        {"TELEGRAM_ALLOW_ALL_USERS": "true"},
        {"GATEWAY_ALLOW_ALL_USERS": "1"},
    ],
)
def test_require_single_owner(telegram, change):
    src, env, _ = telegram
    env.update(change)
    assert guard_telegram(SimpleNamespace(source=src))["action"] == "skip"
    assert not may_use_notes("telegram", source=src)


@pytest.mark.parametrize(
    "field", ["is_bot", "shared_session", "delivered_via_upstream_relay"]
)
def test_deny_indirect_sources(telegram, field):
    src, _, _ = telegram
    setattr(src, field, True)
    assert not owner_dm(src)
    assert not may_use_notes("telegram", source=src)


def test_bound_context(telegram):
    src, _, session = telegram
    assert guard_telegram(SimpleNamespace(source=src)) is None
    assert may_use_notes("telegram", source=src, sender_id="456", session_id="one")
    assert not may_use_notes("telegram", session_id="two")
    assert not may_use_notes("telegram", sender_id="789")
    assert not may_use_notes("cli", source=src)
    assert not may_use_notes("discord", source=src)
    for key in list(session):
        value = session.pop(key)
        assert not may_use_notes("telegram", source=src, session_id="one")
        session[key] = value


def test_replay_is_model_safe_without_mutating_the_transcript():
    routes = TurnRoutes()
    before = {"type": "reasoning", "encrypted_content": "past-fixture"}
    user = {"type": "message", "role": "user", "content": "新问题"}
    current = {"type": "reasoning", "encrypted_content": "current-fixture"}
    item = {"type": "output_text", "text": "OK"}
    cited = {**item, "annotations": [{"type": "example"}]}
    answer = {"role": "assistant", "type": "message", "content": [item, cited]}
    tool_result = {"type": "function_call_output", "output": "OK"}
    history = [before, answer, user, current, tool_result]
    for message, model in (("评审架构", ASTRA), ("归纳说明", SOL)):
        routes.start(**CTX, message=message)
        changed = apply(routes, {**REQUEST, "input": history})["request"]
        assert changed["model"] == model
        replay = changed["input"]
        assert len(replay) == 4 and replay[1:] == [user, current, tool_result]
        assert replay[0] == answer
        assert "annotations" not in item
        assert apply(routes, {**REQUEST, "input": [{"type": "compaction"}]}) is None
        assert apply(routes, {**REQUEST, "previous_response_id": "fixture"}) is None
        assert apply(routes, {**REQUEST, "context_management": ["fixture"]}) is None
        routes.finish(**CTX)
    assert apply(routes, {**REQUEST, "input": history}) is None


def test_store_keeps_no_history_from_routing():
    routes = TurnRoutes()
    routes.start(**CTX, message="评审架构，提示正文仅用于当前轮")
    assert "提示正文" not in repr(routes._active)
