"""Measure Hermes request shape using an isolated local fake provider, never a paid endpoint."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lite import ROOT, Store, command, init
from route import ASTRA, SOL, choose

QUERY = "发版需要什么准备？"
NOTE = "发布必须跑全量测试。"
TOOL_QUERY = "设计发布架构，先读测试文件。"
FIXTURE = "RELEASE_FIXTURE_6403"


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send({"data": []})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/v1/chat/completions":
            return self.send({})
        self.server.requests.append(payload)
        message = {"role": "assistant", "content": "MOCK_OK"}
        if self.server.exercise and len(self.server.requests) == 1:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_read_fixture",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": json.dumps({"path": "fixture.txt"}),
                        },
                    }
                ],
            }
        self.send(
            {
                "id": "mock",
                "created": int(time.time()),
                "model": payload["model"],
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls"
                        if "tool_calls" in message
                        else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 5,
                    "total_tokens": 205,
                },
            }
        )


def measure(binary, case, enc=None):
    exercise = case == "tool_roundtrip"
    query = TOOL_QUERY if exercise else QUERY
    route = choose(query)
    with (
        tempfile.TemporaryDirectory(prefix="ml-") as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), Mock) as server,
    ):
        work = Path(folder)
        home = work / "profile"
        url = f"http://127.0.0.1:{server.server_port}/v1"
        if case in ("lite", "tool_roundtrip"):
            init(home)
            Store(home).put("release", ["发版", "发布"], NOTE)
            config = (
                (ROOT / "profile.yaml").read_text().replace("openai-codex", "custom")
            )
        else:
            home.mkdir()
            config = f"model:\n  default: {SOL}\n  provider: custom\n"
            if case == "tools_only":
                config += "platform_toolsets:\n  cli: [file, terminal, todo, session_search]\n"
        config = config.replace(
            "model:\n", f"model:\n  streaming: false\n  base_url: {url}\n", 1
        )
        (home / "config.yaml").write_text(
            config + "gateway:\n  unmanaged_idle_exit_seconds: 4\n"
        )
        server.requests = []
        server.exercise = exercise
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = {
            "HOME": folder,
            "HERMES_HOME": str(home),
            "PATH": os.environ["PATH"],
            "OPENAI_API_KEY": "test-local",
            "HERMES_SKIP_UPDATE_CHECK": "1",
            "HERMES_ENABLE_AUTO_UPDATE": "0",
            "HERMES_DISABLE_LAZY_INSTALLS": "1",
        }
        if exercise:
            env["HERMES_MANAGED"] = "local-trial"
            (work / "fixture.txt").write_text(FIXTURE)
        argv = command(route, oneshot=True)
        argv[0] = binary
        argv[argv.index("--provider") + 1] = "custom"
        argv.extend(["--base-url", url, "--api-key", "test-local"])
        if not exercise:
            argv.extend(["--format", "stream-json"])

        def invoke(prompt, *extra):
            result = subprocess.run(
                [*argv, *extra],
                env=env,
                cwd=work,
                input=prompt,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if result.returncode or "MOCK_OK" not in result.stdout:
                raise RuntimeError(
                    f"{case} failed, requests={len(server.requests)}: {result.stderr[-400:]} {result.stdout[-300:]}"
                )

        try:
            invoke(query)
            assert len(server.requests) == (2 if exercise else 1)
            payload = server.requests[0]
            if exercise:
                assert any(
                    t["function"]["name"] == "read_file" for t in payload["tools"]
                )
                for request in server.requests:
                    assert request["model"] == ASTRA
                    assert request["reasoning_effort"] == "high"
                    assert (
                        json.dumps(request["messages"], ensure_ascii=False).count(NOTE)
                        == 1
                    )
                assert any(
                    m["role"] == "tool" and FIXTURE in str(m["content"])
                    for m in server.requests[1]["messages"]
                ), "Hermes did not return the contents of the local fixture"
                assert any(
                    row["kind"] == "main" and row["calls"] == 2 and row["input"] == 400
                    for row in Store(home).report()
                )
                invoke("发布前的测试文件内容呢？", "--resume", "latest")
                assert len(server.requests) == 3
                resumed = json.dumps(server.requests[2]["messages"], ensure_ascii=False)
                assert TOOL_QUERY in resumed and FIXTURE in resumed
                assert resumed.count(NOTE) == 1, "Resume lost or repeated the memo"
                return {
                    "model": ASTRA,
                    "effort": "high",
                    "requests": 3,
                    "read_file": True,
                    "resumed_with_tool_history": True,
                    "note_per_request": 1,
                }
            assert payload["model"] == SOL and payload["reasoning_effort"] == "medium"

            def size(field):
                return len(
                    enc.encode_ordinary(
                        json.dumps(
                            payload[field], ensure_ascii=False, separators=(",", ":")
                        )
                    )
                )

            assert (NOTE in payload["messages"][-1]["content"]) == (case == "lite")
            if case == "lite":
                assert Store(home).report()[0]["input"] == 200
            return {
                "tools": len(payload["tools"]),
                "messages_est": size("messages"),
                "tools_est": size("tools"),
                "total_est": size("messages") + size("tools"),
                "requests": len(server.requests),
            }
        finally:
            server.shutdown()
            # The temporary unmanaged sessions-only gateway self-exits on idle.
            for _ in range(60):
                if not (home / "gateway.pid").exists():
                    break
                time.sleep(0.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes", default=shutil.which("hermes"))
    parser.add_argument(
        "--exercise",
        action="store_true",
        help="Test a real read_file round trip against the local mock",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions must be enabled, remove -O")
    if not args.hermes:
        parser.error("Hermes executable required")
    binary = str(Path(args.hermes).resolve(strict=True))
    if args.exercise:
        cases = {"tool_roundtrip": measure(binary, "tool_roundtrip")}
    else:
        import tiktoken

        enc = tiktoken.get_encoding("o200k_base")
        cases = {
            case: measure(binary, case, enc) for case in ("stock", "tools_only", "lite")
        }
    print(json.dumps(cases, indent=2))
