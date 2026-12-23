"""A local model must be opted into, matched at both hooks, and kept text only."""

import copy
import subprocess
import sys
from pathlib import Path

import pytest

import install
from memory_lite import Directory, manage_notes
from memory_lite.access import Roster
from memory_lite.policy import ASTRA, SOL, LocalChat

MODEL = "my-model:4b"
URL = "http://127.0.0.1:59001/v1"
NOTE = "Die Karte liegt in der grünen Schublade."
BRIEF = "Please use Astra to review architecture. Wo ist die Karte?"
IDENTITY = {"platform": "cli", "session_id": "s1", "turn_id": "t1", "model": MODEL}
ADDRESS = {"base_url": URL, "api_mode": "chat_completions", "provider": "custom"}
REQUEST = {
    "messages": [
        {"role": "system", "content": "Answer briefly."},
        {"role": "user", "content": "Karte?"},
        {"role": "assistant", "content": "Earlier response."},
        {"role": "user", "content": BRIEF},
    ],
    "model": MODEL,
    "temperature": 0.2,
}


@pytest.fixture(autouse=True)
def cli_session(monkeypatch):
    monkeypatch.setattr("memory_lite.bound", lambda _: "")


@pytest.fixture
def local(tmp_path):
    d = Directory(
        tmp_path,
        Roster(),
        reviewer=object(),
        assessor=object(),
        language="en",
        local_chat=LocalChat(MODEL, 59001),
    )
    d.local.store.put("karte", ["karte"], NOTE)
    return d


def test_loopback_changes_only_the_current_user_item(local):
    d = local
    d.start_turn(**IDENTITY, user_message=BRIEF)
    snapshot = copy.deepcopy(REQUEST)
    report = d.rewrite(REQUEST, **IDENTITY, **ADDRESS)
    assert REQUEST == snapshot
    assert report["reason"] == "local"
    body = report["request"]
    assert body["messages"][:-1] == REQUEST["messages"][:-1]
    assert body["messages"][-1]["content"].startswith(BRIEF)
    assert NOTE in body["messages"][-1]["content"]
    assert body == {**REQUEST, "messages": body["messages"]}
    assert d.rewrite(body, **IDENTITY, **ADDRESS) is None
    assert d.local.store.assessor is None and d.local.reviewer is None
    assert "no review model" in manage_notes(d.local.store, "deep")
    assert "No review model" in manage_notes(d.local.store, "deep on")
    assert "No review model" in manage_notes(d.local.store, "deep auto")


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "openai-codex"},
        {"api_mode": "codex_responses"},
        {"model": "other"},
        {"model": SOL},
        {"model": ASTRA},
        {"base_url": "http://127.0.0.1:59002/v1"},
        {"base_url": "https://127.0.0.1:59001/v1"},
        {"base_url": "http://127.0.0.1:59001@example.invalid/v1"},
        {"base_url": URL + "/../api"},
        {"base_url": URL + "?model=other"},
        {"base_url": "http://localhost:59001/v1"},
        {"base_url": None},
        {"session_id": "other"},
        {"turn_id": "other"},
    ],
)
def test_endpoint_or_turn_change_never_receives_memory(local, change):
    local.start_turn(**IDENTITY, user_message=BRIEF)
    ctx = {**IDENTITY, **ADDRESS, **change}
    request = {**REQUEST, "model": ctx["model"]}
    assert local.rewrite(request, **ctx) is None


@pytest.mark.parametrize(
    "change",
    [
        {"model": "other"},
        {"model": None},
        {"input": []},
        {"extra_body": {"model": MODEL}},
        {"context_management": {"enabled": True}},
        {"previous_response_id": "r1"},
        {"messages": []},
        {"messages": None},
        {"messages": [False]},
        {"messages": [{"role": "assistant", "content": BRIEF}]},
        {"messages": [{"role": "user", "content": "  "}]},
        {"messages": [{"role": "user", "content": [{"type": "text", "text": BRIEF}]}]},
    ],
)
def test_nontext_and_opaque_requests_are_not_changed(local, change):
    local.start_turn(**IDENTITY, user_message=BRIEF)
    req = {**REQUEST, **change}
    assert local.rewrite(req, **IDENTITY, **ADDRESS) is None


def test_local_model_never_gets_tools_or_registers_an_assessment(local):
    with_tools = {
        **REQUEST,
        "tools": [{"name": "terminal"}],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
    }
    for turn in (IDENTITY, {**IDENTITY, "model": ASTRA}, {**IDENTITY, "model": SOL}):
        local.start_turn(**turn, user_message=BRIEF)
        fields = {**ADDRESS, **turn}
        if turn["model"] != MODEL:
            fields.update(api_mode="codex_responses", provider="openai-codex")
        req = local.rewrite({**with_tools, "model": turn["model"]}, **fields)["request"]
        assert not ({"tools", "tool_choice", "parallel_tool_calls"} & req.keys())
        assert req["model"] == turn["model"]
        assert (NOTE in str(req)) == (turn["model"] == MODEL)
        assert local.tool("terminal", {}, **turn)["action"] == "block"
    assert local.tool("terminal", {})["action"] == "block"
    assert local.tool("send_message", {})["action"] == "block"


def test_native_profile_does_not_send_notes_to_a_local_model(tmp_path):
    d = Directory(tmp_path, Roster())
    d.local.store.put("karte", ["karte"], NOTE)
    d.start_turn(**IDENTITY, user_message=BRIEF)
    assert d.rewrite(REQUEST, **IDENTITY, **ADDRESS) is None


def test_refused_local_endpoint_cannot_teach_or_replay_unconfirmed_content(local):
    msg = "蓝天项目的数据库是 PostgreSQL。"
    req = {**REQUEST, "messages": [{"role": "user", "content": msg}]}
    for allowed in (False, True):
        local.start_turn(**IDENTITY, user_message=msg)
        ctx = {**ADDRESS, "base_url": URL if allowed else "http://127.0.0.1:8/v1"}
        local.rewrite(req, **ctx, **IDENTITY)
        local.finish(**IDENTITY, completed=True, turn_exit_reason="text_response")
        assert ("PostgreSQL" in str(local.local.store.notes())) is allowed


def test_recheck_before_append_and_block_while_paused(local):
    local.start_turn(**IDENTITY, user_message=BRIEF)
    manage_notes(local.local.store, "pause")
    assert local.rewrite(REQUEST, **IDENTITY, **ADDRESS) is None
    local.start_turn(**IDENTITY, user_message=BRIEF)
    assert local.rewrite(REQUEST, **IDENTITY, **ADDRESS) is None


@pytest.mark.parametrize(
    "value",
    [
        False,
        "",
        {},
        {"model": MODEL},
        {"port": 59001},
        {"port": 59001, "model": MODEL, "url": URL},
        *(
            {"model": m, "port": 59001}
            for m in [
                None,
                2,
                [],
                "",
                SOL,
                ASTRA,
                "model\n#",
                "https://example.invalid",
                "../../x",
                'm"',
                "m" * 129,
            ]
        ),
        *(
            {"port": p, "model": MODEL}
            for p in [0, -1, 65536, 1.25, True, {}, None, "59001"]
        ),
    ],
)
def test_invalid_selection_is_never_interpreted_as_native(value):
    with pytest.raises(ValueError):
        LocalChat.parse(value)


def test_render_profile_and_refuse_update_in_place(tmp_path):
    assert LocalChat.parse(None) is None
    cfg = LocalChat.parse({"port": 59001, "model": MODEL})
    home = tmp_path / "profile"
    install.init(home, local_chat=cfg)
    install.check(home)
    config = home / "config.yaml"
    original = config.read_text()
    assert all(
        x in original
        for x in (
            URL,
            "port: 59001",
            "provider: custom",
            "local_chat:",
            "cli: []",
            "telegram: []",
        )
    )
    assert original.count('"' + MODEL + '"') == 2
    assert not any(
        x in original
        for x in (
            SOL,
            ASTRA,
            "api_key",
            "semantic_review",
            "openai-codex",
            "$model",
            "$port",
        )
    )
    with pytest.raises(ValueError):
        install.init(home)
    assert config.read_text() == original


def test_new_install_option_requires_a_model_and_valid_port(tmp_path):
    root = Path(install.__file__).resolve()
    dest = tmp_path / "home"

    def run(*args):
        return subprocess.run(
            [sys.executable, "-B", str(root), "--home", str(dest), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    for opts in (
        ("--local-port", "5001"),
        ("--local-model", "z", "--local-port", "0"),
        ("--local-model", ""),
        ("--local-model", MODEL, "--upgrade"),
    ):
        assert run(*opts).returncode
        assert not dest.exists()
    assert run("--local-model", MODEL).returncode == 0
    assert LocalChat(MODEL, 8080).url in (dest / "config.yaml").read_text()


@pytest.mark.parametrize("flag", [False, None, "true", "false", 0, 1, {}])
def test_model_switch_can_be_disabled_without_disabling_recall(
    tmp_path, flag, monkeypatch
):
    d = Directory(tmp_path, Roster(), auto_route=flag)
    d.local.store.put("karte", ["karte"], NOTE)

    def unexpected(_):
        pytest.fail("Disabled routing inspected the task")

    monkeypatch.setattr("memory_lite.routing.choose", unexpected)
    for model in (SOL, ASTRA):
        ctx = {**IDENTITY, "model": model}
        d.start_turn(**ctx, user_message=BRIEF)
        request = {
            "model": model,
            "input": [{"role": "user", "content": BRIEF}],
            "reasoning": {"effort": "medium"},
        }
        out = d.rewrite(
            request, **ctx, provider="openai-codex", api_mode="codex_responses"
        )["request"]
        assert NOTE in out["input"][-1]["content"]
        assert out["model"] == model and out["reasoning"] == request["reasoning"]


def test_team_shares_routing_switch_with_owner(tmp_path):
    roster = Roster({"owner": "lei", "members": {"lei": "111", "mei": "222"}})
    assert all(r.auto_route for r in Directory(tmp_path, roster).routes)
    assert not any(
        r.auto_route for r in Directory(tmp_path, roster, auto_route=False).routes
    )
    assert not any(
        r.auto_route
        for r in Directory(tmp_path, roster, local_chat=LocalChat(MODEL, 59001)).routes
    )
