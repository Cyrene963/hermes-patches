"""Run under the Hermes Python environment from the source checkout or installed package."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from install import Store, init
from memory_lite.routing import ASTRA, SOL


def dispatch(text, platform="cli", parent=""):
    from hermes_cli.middleware import apply_llm_request_middleware
    from hermes_cli.plugins import invoke_hook

    identity = {
        "platform": platform,
        "model": SOL,
        "session_id": "scope",
        "turn_id": "test",
    }
    results = invoke_hook(
        "pre_llm_call",
        **identity,
        parent_session_id=parent,
        user_message=text,
        conversation_history=[],
    )
    assert not any(isinstance(item, dict) and item.get("context") for item in results)
    request = {"model": SOL, "input": [{"role": "user", "content": text}]}
    outgoing = apply_llm_request_middleware(
        request, **identity, provider="openai-codex", api_mode="codex_responses"
    ).payload
    assert request["input"][0]["content"] == text
    invoke_hook(
        "on_session_end",
        **identity,
        completed=True,
        failed=False,
        interrupted=False,
        turn_exit_reason="text_response(stop)",
    )
    return str(outgoing)


def check_transport():
    from agent.transports import get_transport

    transport = get_transport("codex_responses")
    original = {
        "model": SOL,
        "instructions": "smoke",
        "store": False,
        "input": [
            {
                "type": "message",
                "role": "assistant",
                "status": "incomplete",
                "phase": "commentary",
                "content": [{"type": "output_text", "text": "unchanged"}],
            }
        ],
    }
    checked = transport.preflight_kwargs(transport.preflight_kwargs(original))
    (item,) = checked["input"]
    assert item["status"] == "incomplete" and item["phase"] == "commentary"
    assert item["content"] == [
        {"type": "output_text", "text": "unchanged", "annotations": []}
    ]
    assert "annotations" not in original["input"][0]["content"][0]


def check_tool_text():
    from copy import deepcopy

    from agent.transports import get_transport
    from tools.schemas import get_tool_definitions

    from memory_lite.tool_text import HELP, compact

    raw = get_tool_definitions(
        enabled_toolsets=["file", "terminal", "todo"], quiet_mode=True
    )
    baseline = get_transport("codex_responses").convert_tools(raw)
    before = deepcopy(baseline)
    result = compact(baseline)
    changed = set()
    for old, new in zip(before, result, strict=True):
        if new != old:
            assert new == {**old, "description": HELP[old["name"]][1]}
            assert len(new["description"]) < len(old["description"])
            changed.add(old["name"])
    assert changed == set(HELP), changed
    assert baseline == before and compact(result) == result
    custom = [{**item, "description": "private plugin rules"} for item in baseline]
    assert compact(custom) == custom


def verify():
    from agent.reasoning_effort import route_supports_persistent_reasoning
    from hermes_cli.config import load_config_readonly
    from hermes_cli.plugins import (
        discover_plugins,
        get_plugin_command_handler,
        get_pre_tool_call_directive,
        invoke_hook,
    )
    from hermes_constants import parse_reasoning_effort, resolve_reasoning_config

    cfg = load_config_readonly()
    assert cfg["security"]["allow_lazy_installs"] is False
    assert "memory_lite" in cfg["plugins"]["enabled"]
    assert cfg["model"]["default"] == SOL
    assert cfg["agent"]["reasoning_overrides"][ASTRA] == "high"
    for model, effort in ((ASTRA, "high"), (SOL, "medium")):
        assert resolve_reasoning_config(cfg, model)["effort"] == effort
    assert parse_reasoning_effort("persistent")["effort"] == "persistent"
    assert parse_reasoning_effort("infinite") is None
    assert cfg["compression"]["codex_responses_native"] is False
    assert cfg["auxiliary"]["compression"]["model"] == SOL
    assert not cfg["auxiliary"]["background_review"]["enabled"]
    assert cfg["delegation"]["model"] == SOL
    assert cfg["display"]["prompt_suggestions"] is False
    assert cfg["onboarding"]["profile_build"] == "off"
    assert route_supports_persistent_reasoning("openai-codex", ASTRA)
    assert not route_supports_persistent_reasoning("openai-codex", SOL)
    discover_plugins()
    memo = get_plugin_command_handler("memo")
    assert memo and "English" in memo("lang en", platform="cli")
    assert "Deep memory" in memo("status", platform="cli")
    assert "简体中文" in memo("lang zh", platform="cli")
    assert memo and "已回读确认" in memo("unit 发版,发布 检查回归", platform="cli")
    assert "已回读" not in memo("private 发布 不应出现", platform="telegram")

    check_transport()
    check_tool_text()
    assert "检查回归" in dispatch("发版")
    assert "检查回归" not in dispatch("发版", "telegram")
    assert "检查回归" not in dispatch("发版", parent="parent")
    dispatch("星舟项目的数据库是 PostgreSQL。")
    dispatch("记住，PostgreSQL 的备份工具是 pgBackRest。")
    dispatch("青松项目的数据库是 SQLite。", parent="parent")
    assert (
        get_pre_tool_call_directive("terminal", {"command": "git push --force"})[0]
        == "block"
    )
    assert get_pre_tool_call_directive("terminal", {"command": "git status"})[0] is None
    invoke_hook(
        "post_auxiliary_call", model=SOL, usage={"prompt_tokens": 2, "output_tokens": 1}
    )
    assert any(
        row["kind"] == "aux" and row["input"] == 2
        for row in Store(os.environ["HERMES_HOME"]).report()
    )
    print(
        "PASS  Hermes config, reasoning routes, plugin discovery, /memo, recall, tool gates, auxiliary usage"
    )


def verify_reopen():
    from hermes_cli.plugins import discover_plugins

    discover_plugins()

    assert "检查回归" in dispatch("准备发布")
    assert "检查回归" not in dispatch("推荐一首诗")
    assert "不应出现" not in dispatch("发布")
    assert "pgBackRest" in dispatch("星舟如何做备份")
    assert "SQLite" not in dispatch("青松项目的数据库")
    check_transport()
    print("PASS  New process, matching alias, unrelated message, restricted write")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Smoke checks require assertions, remove -O")
    if sys.argv[1:] == ["--reopen"]:
        verify_reopen()
    elif sys.argv[1:] == ["--worker"]:
        verify()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "isolated"
            init(profile)
            for step in ("--worker", "--reopen"):
                env = {
                    "HOME": tmp,
                    "PATH": os.environ["PATH"],
                    "HERMES_HOME": str(profile),
                    "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
                if step == "--reopen":
                    env["HERMES_MANAGED"] = "local-trial"
                subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), step],
                    cwd=tmp,
                    env=env,
                    check=True,
                )
