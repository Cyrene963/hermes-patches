"""Member identity, sharing, graph views and tools are evaluated independently."""

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from types import ModuleType, SimpleNamespace

import pytest

from memory_lite import Directory, manage_notes
from memory_lite.access import Roster
from memory_lite.routing import SOL
from memory_lite.sharing import principal
from memory_lite.store import Store

TEAM = {"owner": "lin", "members": {"lin": "111", "mei": "222", "an": "333"}}
GATE = {"TELEGRAM_ALLOWED_USERS": "111,222,333"}
REQ = {"model": SOL, "provider": "openai-codex", "api_mode": "codex_responses"}
SUCCESS = {"completed": True, "turn_exit_reason": "text_response(stop)"}


@pytest.fixture
def gateway(monkeypatch):
    config = dict(GATE)
    env = ContextVar("telegram")
    ctx = ModuleType("gateway.session_context")
    ctx.bound_session_env = lambda key: env.get({}).get(key)
    gate = ModuleType("gateway.platforms._shared")
    gate.platform_gate_env = lambda key: config.get(key, "")
    monkeypatch.setitem(sys.modules, ctx.__name__, ctx)
    monkeypatch.setitem(sys.modules, gate.__name__, gate)

    @contextmanager
    def session(uid, sid="chat", **overrides):
        keys = {
            "PLATFORM": "telegram",
            "USER_ID": uid,
            "CHAT_ID": uid,
            "ACTOR_ID": uid,
            "CHAT_TYPE": "dm",
            "ID": sid,
        }
        keys.update(overrides)
        token = env.set({"HERMES_SESSION_" + k: v for k, v in keys.items()})
        try:
            yield SimpleNamespace(
                platform="telegram", user_id=uid, chat_id=uid, chat_type="dm"
            )
        finally:
            env.reset(token)

    return session, config


def event(source, text, **kwargs):
    return SimpleNamespace(source=source, text=text, **kwargs)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        [],
        False,
        {"owner": "lin", "members": {"lin": 111}},
        {"owner": "lin", "members": {"lin": 111, "invalid name": 222}},
        {"owner": "lin", "members": {"lin": 111, "reused": 111}},
        {"owner": "lin", "members": {"lin": 111, "mei": "*"}},
        {"owner": "missing", "members": {"lin": 111, "mei": 222}},
        {**TEAM, "extra": "oops"},
        {"owner": "a", "members": {"a": "0", "b": "1"}},
        {"owner": "a", "members": {"a": True, "b": 1}},
    ],
)
def test_invalid_roster_telegram_disabled_but_cli_available(gateway, tmp_path, bad):
    session, _ = gateway
    d = Directory(tmp_path, Roster(bad))
    with session("111") as source:
        assert d.get("telegram", source=source) is None
        assert d.roster.guard(event(source, "hello"))["action"] == "skip"
    assert d.get("cli") is d.local


@pytest.mark.parametrize(
    "changes",
    [
        {"TELEGRAM_ALLOWED_USERS": "111,222"},
        {"TELEGRAM_ALLOWED_USERS": "111,222,333,444"},
        {"TELEGRAM_ALLOWED_USERS": "111,222,222,333"},
        {"TELEGRAM_ALLOWED_USERS": "*"},
        {"TELEGRAM_ALLOW_ALL_USERS": "1"},
        {"GATEWAY_ALLOW_ALL_USERS": "true"},
    ],
)
def test_allowlists_must_agree_exactly(gateway, tmp_path, changes):
    session, env = gateway
    d = Directory(tmp_path, Roster(TEAM))
    env.update(changes)
    with session("222") as src:
        assert d.get("telegram", source=src) is None
        assert d.roster.guard(event(src, "text"))


@pytest.mark.parametrize(
    "field", ["PLATFORM", "USER_ID", "CHAT_ID", "ACTOR_ID", "CHAT_TYPE", "ID"]
)
def test_mismatched_user_cannot_switch_principal(gateway, tmp_path, field):
    session, _ = gateway
    d = Directory(tmp_path, Roster(TEAM))
    with session("222", **{field: "111"}) as src:
        assert d.get("telegram", session_id="chat", sender_id="222", source=src) is None


def test_native_first_command_requires_direct_source(gateway, tmp_path):
    session, _ = gateway
    d = Directory(tmp_path, Roster(TEAM))
    with session("222", sid="") as src:
        assert d.get("telegram") is None
        assert d.get("telegram", source=src) is d.members["222"]
        assert not d.get("cli") and not d.get("local")
        assert not d.get("telegram", source=src, session_id="fake")
        src.is_bot = True
        assert not d.get("telegram", source=src)


@pytest.mark.parametrize(
    "text,options",
    [
        ("/sessions", {}),
        (" /new", {}),
        ("/model@bot", {}),
        ("!something", {}),
        ("／resume 111", {}),
        ("/memox", {}),
        ("/memo@other list", {}),
        ("test", {"message_type": "document"}),
        ("test", {"media_urls": ["a"]}),
        ("test", {"internal": True}),
        ("test", {"user_id": "111"}),
        ("hi", {"auto_skill": "example"}),
    ],
)
def test_team_is_chat_only(gateway, text, options):
    session, _ = gateway
    roster = Roster(TEAM)
    with session("222") as src:
        assert roster.guard(event(src, text, **options))["action"] == "skip"
        assert not roster.guard(event(src, "/memo list", message_type="command"))
        assert not roster.guard(event(src, "能帮我读一下文件吗？"))
        src.chat_type = "group"
        assert roster.guard(event(src, "/memo list"))


def test_owner_pinning_and_alias_reassignment(gateway, tmp_path):
    session, config = gateway
    config["TELEGRAM_ALLOWED_USERS"] = "111"
    d = Directory(tmp_path, Roster())
    with session("111") as src:
        assert d.get("telegram", source=src) is d.local
    config["TELEGRAM_ALLOWED_USERS"] = "222"
    with session("222") as src:
        assert not Directory(tmp_path, Roster()).get("telegram", source=src)
    config.update(GATE)
    x = Directory(tmp_path, Roster(TEAM))
    x.local.store.learn("星舟项目的数据库是 SQLite。")
    x.local.store.share("星舟", "mei")
    assert x.members["222"].store.published()
    new = {"owner": "lin", "members": {"lin": "111", "mei": "333"}}
    y = Directory(tmp_path, Roster(new))
    assert not y.members["333"].store.published()
    assert not x.members["222"].store.published()


def test_shares_follow_revisions_and_permissions(tmp_path):
    d = Directory(tmp_path, Roster(TEAM))
    a, b, z = d.local.store, d.members["222"].store, d.members["333"].store
    assert a.path != b.path and b.path != z.path and "mei" not in str(b.path)
    for msg in (
        "星舟项目的数据库是 SQLite。",
        "星舟项目的别名是 Orion。",
        "星舟项目已完成验收工作，下一步整理报告。",
        "我写消息偏好短句。",
    ):
        assert a.learn(msg)
    a.put("other", ["星舟"], "私人备注")
    with pytest.raises(ValueError):
        a.share("星舟", "unknown")
    with pytest.raises(ValueError):
        b.share("星舟", "an")
    with pytest.raises(ValueError):
        a.share("本人", "mei")
    assert "共享当前版本" in manage_notes(a, "share 星舟 mei")
    assert "SQLite" in b.recall("Orion 用什么数据库")
    assert "SQLite" not in str(z.recall("星舟数据库"))
    assert "私人备注" not in str(b.recall("星舟"))
    assert "验收" not in str(b.recall("星舟进度"))
    assert not b.notes()
    assert not b.recall("代拟一条消息")
    assert len(b.published()) == 2
    plan = b.plan("Orion 用什么数据库")
    assert "共享" in b.context(plan)
    assert "已撤回 2" in manage_notes(a, "unshare 星舟 mei")
    assert not b.context(plan)
    a.share("星舟", "mei")
    plan = b.plan("Orion 用什么数据库")
    a.learn("更正，星舟项目的数据库改为 DuckDB。")
    assert not b.context(plan)
    assert "SQLite" not in (b.recall("Orion 数据库") or "")
    assert "DuckDB" not in (b.recall("Orion 数据库") or "")
    assert "DuckDB" not in manage_notes(b, "shared")
    a.share("星舟", "mei")
    assert "DuckDB" in manage_notes(b, "shared")
    b.learn("星舟项目的数据库是 MariaDB。")
    assert "MariaDB" in b.recall("星舟数据库")
    assert "DuckDB" not in b.recall("星舟数据库")
    assert not b.recall("Orion 用什么数据库")
    assert "DuckDB" in a.recall("星舟数据库")
    for row in a.notes():
        if row["subject"] == "星舟":
            a.forget(row["name"], row["id"])
    assert not b.published() and not a.publications()


def test_invisible_before_shared_join(tmp_path):
    a = Store(tmp_path, readers={"mei": principal("222")})
    b = Store(tmp_path, member=principal("222"), publisher=a)
    a.learn("星舟项目依赖星河服务。")
    a.learn("星河项目的数据库是 SQLite。")
    a.share("星舟", "mei")
    assert "SQLite" not in str(b.recall("星舟依赖链路的数据库"))
    a.share("星河", "mei")
    assert "SQLite" in b.recall("星舟依赖链路的数据库")
    a.share("星河", "mei", revoke=True)
    assert "SQLite" not in str(b.recall("星舟依赖链路的数据库"))


def request(d, ctx, user):
    payload = {
        "model": SOL,
        "input": [{"role": "user", "content": user}],
        "tools": [{"name": "read_file"}],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
    }
    result = d.rewrite(payload, **ctx, **REQ)
    assert len(payload["tools"]) == 1 and payload["input"][0]["content"] == user
    return result["request"] if result else payload


def test_concurrent_dms_same_session_and_turn_labels(gateway, tmp_path):
    session, _ = gateway
    directory = Directory(tmp_path, Roster(TEAM))
    ctx = {"platform": "telegram", "session_id": "chat", "turn_id": "same"}

    def learn(uid, value):
        msg = f"星舟项目的数据库是 {value}。"
        with session(uid):
            assert not directory.start_turn(
                **ctx, model=SOL, user_message=msg, sender_id=uid
            )
            assert "tools" not in request(directory, ctx, msg)
            directory.primary(
                platform="telegram",
                session_id="chat",
                model=SOL,
                usage={"prompt_tokens": int(uid)},
            )
            directory.finish(**ctx, **SUCCESS)

    people = {"111": "SQLite", "222": "DuckDB", "333": "MariaDB"}
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(learn, people, people.values()))
    q = "星舟项目的数据库是什么？"
    for uid in people:
        with session(uid):
            directory.start_turn(**ctx, model=SOL, user_message=q)
    for uid, value in people.items():
        with session(uid):
            out = request(directory, ctx, q)
            assert value in str(out)
            assert not any(
                other in str(out) for other in set(people.values()) - {value}
            )
            assert not out.get("tools") and not out.get("tool_choice")
            assert (
                directory.tool("read_file", {}, session_id="chat", turn_id="same")[
                    "action"
                ]
                == "block"
            )
            assert str(int(uid)) in directory.memo(
                "usage", platform="telegram", session_id="chat"
            )
            directory.finish(**ctx, **SUCCESS)
    assert directory.local.store.report()[0]["input"] == 111


def test_draft_gate_respects_turn_and_restores_tools(gateway, tmp_path):
    d = Directory(tmp_path, Roster())
    ctx = {"platform": "cli", "session_id": "one", "turn_id": "work"}
    d.local.store.learn("以后发消息前先给我确认。")
    d.local.store.learn("我写消息偏好短句。")
    for query in ("按我的语气起草消息", "发给同事这个结果"):
        d.start_turn(**ctx, model=SOL, user_message=query)
        out = request(d, ctx, query)
        assert not out.get("tools") and "先交本人确认" in str(out)
        for name in ("send_message", "terminal", "read_file"):
            assert (
                d.tool(name, {}, session_id="one", turn_id="work")["action"] == "block"
            )
        assert d.tool("read_file", {}, session_id="another", turn_id="work") is None
        d.finish(**ctx, **SUCCESS)
        assert d.tool("read_file", {}, session_id="one", turn_id="work") is None
    q = "读取项目文档"
    d.start_turn(**ctx, model=SOL, user_message=q)
    assert request(d, ctx, q)["tools"]


def test_member_paths_are_not_input(tmp_path):
    with pytest.raises(ValueError):
        Store(tmp_path, member="../owner")


def test_drafts_remain_text_only_when_lookup_or_routing_is_unavailable(
    gateway, tmp_path, monkeypatch
):
    d = Directory(tmp_path, Roster())
    ctx = {"platform": "cli", "session_id": "one", "turn_id": "work"}

    def unavailable(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(d.local.store, "plan", unavailable)
    for model, text in [
        (SOL, "发送这个给客户"),
        (SOL, "继续上次的项目"),
        ("other", "按我的语气写消息"),
    ]:
        d.start_turn(**ctx, model=model, user_message=text)
        assert not request(d, ctx, text).get("tools")
        assert (
            d.tool("terminal", {}, session_id="one", turn_id="work")["action"]
            == "block"
        )
        d.finish(**ctx, **SUCCESS)
    d.start_turn(**ctx, model=SOL, user_message="读取项目文档")
    assert request(d, ctx, "读取项目文档")["tools"]


def test_graph_view_rechecks_publications_and_limits_writes(tmp_path):
    d = Directory(tmp_path, Roster(TEAM))
    a, b = d.local.store, d.members["222"].store
    a.learn("星舟项目的别名是 Orion。")
    a.learn("星舟项目的数据库是 PostgreSQL。")
    a.learn("星舟项目已完成接口联调，下一步做压力测试。")
    a.share("星舟", "mei")
    assert "星舟 → 数据库 → PostgreSQL" in manage_notes(b, "graph Orion")
    assert "压力测试" in manage_notes(a, "graph 星舟")
    assert "压力测试" not in manage_notes(b, "graph 星舟")
    a.share("星舟", "mei", revoke=True)
    assert "PostgreSQL" not in manage_notes(b, "graph")


def test_saved_boundary_applies_even_if_model_calls_send_in_an_unrelated_turn(
    gateway, tmp_path
):
    d = Directory(tmp_path, Roster())
    assert d.tool("send_message", {}) is None
    d.local.store.learn("以后发消息前先让我确认。")
    assert d.tool("send_message", {})["action"] == "block"
    assert d.tool("terminal", {"command": "git status"}) is None
    row = d.local.store.notes()[0]
    d.local.store.forget(row["name"], row["id"])
    assert d.tool("send_message", {}) is None
