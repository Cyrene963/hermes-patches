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

from lite import ROOT, Store, init
from route import SOL

QUERY = "发版需要什么准备？"
NOTE = "发布必须跑全量测试。"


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
        self.send(
            {
                "id": "mock",
                "created": int(time.time()),
                "model": payload["model"],
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "MOCK_OK"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 5,
                    "total_tokens": 205,
                },
            }
        )


def measure(binary, case, enc):
    with (
        tempfile.TemporaryDirectory(prefix="ml-") as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), Mock) as server,
    ):
        work = Path(folder)
        home = work / "profile"
        url = f"http://127.0.0.1:{server.server_port}/v1"
        if case == "lite":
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
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = {
            "HOME": folder,
            "HERMES_HOME": str(home),
            "PATH": os.environ["PATH"],
            "OPENAI_API_KEY": "test-local",
            "HERMES_SKIP_UPDATE_CHECK": "1",
            "HERMES_ENABLE_AUTO_UPDATE": "0",
        }
        try:
            run = subprocess.run(
                [
                    binary,
                    "chat",
                    "--provider",
                    "custom",
                    "--base-url",
                    url,
                    "--api-key",
                    "test-local",
                    "--model",
                    SOL,
                    "--reasoning",
                    "medium",
                    "--oneshot",
                    "--query-file",
                    "-",
                    "--format",
                    "stream-json",
                ],
                env=env,
                cwd=work,
                input=QUERY,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if (
                run.returncode
                or "MOCK_OK" not in run.stdout
                or len(server.requests) != 1
            ):
                raise RuntimeError(
                    f"{case} failed, requests={len(server.requests)}: {run.stderr[-400:]} {run.stdout[-300:]}"
                )
            payload = server.requests[0]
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
    import tiktoken

    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes", default=shutil.which("hermes"))
    args = parser.parse_args()
    if not args.hermes:
        parser.error("Hermes executable required")
    enc = tiktoken.get_encoding("o200k_base")
    cases = {
        case: measure(str(Path(args.hermes).resolve()), case, enc)
        for case in ("stock", "tools_only", "lite")
    }
    print(json.dumps(cases, indent=2))
