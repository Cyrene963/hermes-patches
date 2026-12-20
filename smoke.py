"""Run under the Hermes Python environment from the source checkout or installed package."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from lite import Store, init
from route import ASTRA, SOL


def verify():
    from agent.reasoning_effort import route_supports_persistent_reasoning
    from hermes_cli.config import load_config_readonly
    from hermes_cli.plugins import (
        discover_plugins,
        get_plugin_command_handler,
        get_pre_tool_call_directive,
        invoke_hook,
    )

    cfg = load_config_readonly()
    assert cfg["model"]["default"] == SOL
    assert cfg["agent"]["reasoning_overrides"][ASTRA] == "high"
    assert cfg["auxiliary"]["compression"]["model"] == SOL
    assert not cfg["auxiliary"]["background_review"]["enabled"]
    assert cfg["delegation"]["model"] == SOL
    assert route_supports_persistent_reasoning("openai-codex", ASTRA)
    assert not route_supports_persistent_reasoning("openai-codex", SOL)
    discover_plugins()
    memo = get_plugin_command_handler("memo")
    assert memo and "已回读确认" in memo("unit 发版,发布 检查回归", platform="cli")
    assert "已回读" not in memo("private 发布 不应出现", platform="telegram")

    def call(platform):
        return str(
            invoke_hook(
                "pre_llm_call",
                platform=platform,
                user_message="发版",
                conversation_history=[],
            )
        )

    assert "检查回归" in call("cli")
    assert "检查回归" not in call("telegram")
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


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        verify()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "isolated"
            init(profile)
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--worker"],
                cwd=tmp,
                env={
                    "HOME": tmp,
                    "PATH": os.environ["PATH"],
                    "HERMES_HOME": str(profile),
                    "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                check=True,
            )
