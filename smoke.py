"""Run under the Hermes Python environment from the source checkout or installed package."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from install import Store, init
from memory_lite.routing import ASTRA, SOL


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
    assert route_supports_persistent_reasoning("openai-codex", ASTRA)
    assert not route_supports_persistent_reasoning("openai-codex", SOL)
    discover_plugins()
    memo = get_plugin_command_handler("memo")
    assert memo and "已回读确认" in memo("unit 发版,发布 检查回归", platform="cli")
    assert "已回读" not in memo("private 发布 不应出现", platform="telegram")

    def call(platform, parent=""):
        return str(
            invoke_hook(
                "pre_llm_call",
                platform=platform,
                parent_session_id=parent,
                user_message="发版",
                conversation_history=[],
            )
        )

    assert "检查回归" in call("cli")
    assert "检查回归" not in call("telegram")
    assert "检查回归" not in call("cli", parent="parent")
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
    from hermes_cli.plugins import discover_plugins, invoke_hook

    discover_plugins()

    def recall(text):
        return str(
            invoke_hook(
                "pre_llm_call",
                platform="cli",
                user_message=text,
                conversation_history=[],
            )
        )

    assert "检查回归" in recall("准备发布")
    assert "检查回归" not in recall("推荐一首诗")
    assert "不应出现" not in recall("发布")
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
