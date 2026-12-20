"""Exercise Hermes' optional plugin LLM route entirely on loopback."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from install import Store, init
from memory_lite.routing import SOL
from regression.loopback import checkout, fake_login, sandbox

ASK = "请记住，星舟项目每次交付都要附上版本对照表。"
SETTINGS = """  entries:
    memory_lite:
      settings:
        semantic_review: true
      llm:
        allow_provider_override: true
        allowed_providers: [openai-codex]
        allow_model_override: true
        allowed_models: [gpt-6.2-sol]
"""


def worker():
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler

    from smoke import dispatch

    discover_plugins()
    db = Store(os.environ["HERMES_HOME"])
    dispatch("星舟项目的数据库是 PostgreSQL。")
    dispatch(ASK)
    assert "版本对照表" not in str(db.recall("星舟的交付标准"))
    rows = db.pending()
    print("suggestions", len(rows), "review_usage", db.report(), flush=True)
    assert len(rows) == 1 and rows[0]["field"] == "发布流程"
    memo = get_plugin_command_handler("memo")
    assert "版本对照表" in memo("pending", platform="cli")
    assert "已确认" in memo(f"accept {rows[0]['id']}", platform="cli")
    assert "版本对照表" in dispatch("星舟怎么发版")


def verify(binary):
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
        Message,
        Turn,
    )

    with (
        tempfile.TemporaryDirectory() as tmp,
        FakeResponsesServer(api_key="test-local") as server,
    ):
        assert server.base_url.startswith("http://127.0.0.1:")

        class TopicReply(server._server.RequestHandlerClass):
            protocol_version = "HTTP/1.0"

            def _render(self, step):
                # Only the mock response content changes. Keep SDK validation
                # and recording of the complete unmodified HTTP request.
                super()._render(Turn([Message('{"topic":"发布流程"}')]))

        server._server.RequestHandlerClass = TopicReply
        home = Path(tmp) / "profile"
        init(home)
        fake_login(home)
        config = home / "config.yaml"
        text = config.read_text().replace("plugins:\n", "plugins:\n" + SETTINGS)
        config.write_text(
            text.replace("model:\n", f"model:\n  base_url: {server.base_url}\n", 1)
        )
        env = {
            **sandbox(binary, home),
            "HERMES_CODEX_BASE_URL": server.base_url,
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        }
        status = subprocess.run(
            [sys.executable, "-m", "regression.probe_review", "--worker"],
            cwd=tmp,
            env=env,
            timeout=100,
            check=False,  # Inspect the wire before surfacing the child failure.
        )
        requests = server.requests
        print("review requests", len(requests))
        assert len(requests) == 1 and not requests[0].get("invalid")
        body = requests[0]["body"]
        assert body["model"] == SOL
        data = json.dumps(body["input"], ensure_ascii=False)
        assert "每次交付都要附上版本对照表" in data
        assert not any(s in data for s in ("PostgreSQL", "星舟", "记住"))
        print("output limit on wire", body.get("max_output_tokens"))
        status.check_returncode()


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        worker()
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--hermes", required=True, type=Path)
        verify(checkout(parser.parse_args().hermes))
