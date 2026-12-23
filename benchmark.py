"""Run the official CLI against the pinned Hermes checkout's loopback Responses fixture."""

import argparse
import json
import subprocess
import tempfile
import time
from copy import deepcopy
from pathlib import Path

from install import Store, init
from memory_lite.routing import ASTRA, SOL
from regression.loopback import checkout, gateway_instance, idle, sandbox

QUERY = "发版需要什么准备？"
NOTE = "发布必须跑全量测试。"
TOOL_QUERY = "设计发布架构，先读测试文件。"
FIXTURE = "RELEASE_FIXTURE_6403"


def prepare(home, case, url):
    if case in ("lite", "tool_roundtrip"):
        init(home)
        Store(home).put("release", ["发版", "发布"], NOTE)
        config = (home / "config.yaml").read_text()
    else:
        home.mkdir()
        config = f"model:\n  default: {SOL}\n  provider: openai-codex\n"
        if case in ("tools_only", "baseline_roundtrip"):
            config += (
                "platform_toolsets:\n  cli: [file, terminal, todo, session_search]\n"
            )
    config = config.replace("model:\n", f"model:\n  base_url: {url}\n", 1)
    (home / "config.yaml").write_text(
        config + "gateway:\n  unmanaged_idle_exit_seconds: 4\n"
    )


def _diagnosis(result, *, elapsed, resume, home):
    """Report failed one-shots without putting CLI output or chat text in CI."""
    output = (result.stdout + "\n" + result.stderr).casefold()
    signals = (
        "gateway",
        "resumed",
        "session",
        "timeout",
        "busy",
        "draining",
        "error",
        "failed",
        "connection",
        "unauthorized",
        "traceback",
        "mock_ok",
        "timed out",
        "could not",
        "not found",
        "rate limit",
    )
    signs = [key for key in signals if key in output]
    return (
        f"Hermes failed ({result.returncode}), resume={resume}, elapsed={elapsed:.1f}s, "
        f"gateway_file={(home / 'gateway.pid').exists()}, "
        f"stdout_chars={len(result.stdout)}, stderr_chars={len(result.stderr)}, "
        f"signals={signs}"
    )


def invoke(binary, home, url, prompt, *, resume=False):
    # Start every process with the configured Sol default. Never pre-select a
    # model or supply the expected effort. Only the plugin can promote a turn.
    argv = [
        str(binary),
        "chat",
        "--provider",
        "openai-codex",
        "--base-url",
        url,
        "--api-key",
        "test-local",
        "--oneshot",
        "--query-file",
        "-",
    ]
    if resume:
        argv += ["--resume", "latest"]
    env = {**sandbox(binary, home), "OPENAI_API_KEY": "test-local"}
    start = time.monotonic()
    result = subprocess.run(
        argv,
        env=env,
        cwd=home.parent,
        input=prompt,
        capture_output=True,
        text=True,
        timeout=150,
        check=False,
    )
    if result.returncode or "MOCK_OK" not in result.stdout:
        raise RuntimeError(
            _diagnosis(
                result, elapsed=time.monotonic() - start, resume=resume, home=home
            )
        )


def replay_checks(server):
    """Stock control only. A plugin run may never use this exception.

    Both stock versions omit annotations on output_text in a replayed message.
    The strict SDK fixture sometimes flags this on the second resume. Verify on
    a separate copy that adding only those empty lists accounts for every error.
    """
    from tests.fakes.providers.openai_responses import validate_request

    flagged = []
    for index, error in server.invalid_requests():
        assert index == 3 and "ResponseOutputTextParam.annotations" in error, error
        copy = deepcopy(server.main_requests()[index])
        for item in copy["input"]:
            if item.get("role") == "assistant" and item.get("type") == "message":
                for part in item["content"]:
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        part.setdefault("annotations", [])
        assert validate_request(copy) is None, error
        flagged.append(index + 1)
    return flagged


def exercise(server, binary, home, *, stock=False):
    (home.parent / "fixture.txt").write_text(FIXTURE)
    # Each invocation must open a fresh gateway. Never race a four-second
    # fixture timeout or retry a prompt that might already have been accepted.
    instances = set()

    def cold_turn(text, *, resume=False):
        idle(home)
        invoke(binary, home, server.base_url, text, resume=resume)
        current = gateway_instance(home)
        assert current not in instances, "Expected a newly started test gateway"
        instances.add(current)

    cold_turn(TOOL_QUERY)
    assert len(server.main_requests()) == 2
    cold_turn("整理发布内容。", resume=True)
    assert len(server.main_requests()) == 3
    cold_turn("评审发布架构。", resume=True)
    requests = server.main_requests()
    models = [request["model"] for request in requests]
    efforts = [request["reasoning"]["effort"] for request in requests]
    if stock:
        warnings = replay_checks(server)
        assert models == [SOL] * 4
        assert efforts == ["medium"] * 4
        assert FIXTURE in json.dumps(requests[-1]["input"])
        return {
            "models": models,
            "sdk_missing_annotations_on_request": warnings,
            "cold_starts": len(instances),
        }
    assert not server.invalid_requests(), [
        (i, err[:120]) for i, err in server.invalid_requests()
    ]
    assert models == [ASTRA, ASTRA, SOL, ASTRA], models
    assert efforts == ["high", "high", "medium", "high"], efforts
    assert any(t.get("name") == "read_file" for t in requests[0]["tools"])
    repaired = 0
    for i, request in enumerate(requests):
        for item in request["input"]:
            if item.get("role") == "assistant" and isinstance(
                item.get("content"), list
            ):
                for part in item["content"]:
                    if part.get("type") == "output_text":
                        assert part.get("annotations") == [], (
                            "SDK-invalid replay on wire"
                        )
                        repaired += 1
        wire = json.dumps(request["input"], ensure_ascii=False)
        assert wire.count(NOTE) == 1, "Lost or repeated memo"
        carried = [
            item["encrypted_content"]
            for item in request["input"]
            if item.get("type") == "reasoning"
        ]
        assert carried == (["FIXTURE-A"] if i == 1 else []), (i, carried)
        if i:
            assert FIXTURE in wire, "Tool output missing from request"
    assert repaired, "fixture did not exercise typed replay"
    assert TOOL_QUERY in wire and "整理发布内容" in wire and "评审发布架构" in wire
    usage = Store(home).report()
    for model, count in [(ASTRA, 3), (SOL, 1)]:
        rows = [r for r in usage if r["kind"] == "main" and r["model"] == model]
        assert sum(r["calls"] for r in rows) == count
        assert sum(r["input"] for r in rows) == 100 * count
        assert sum(r["cached"] for r in rows) == (40 if model == ASTRA else 25)
        assert sum(r["output"] for r in rows) == 20 * count
    return {
        "models": models,
        "effort": efforts,
        "requests": len(requests),
        "sdk_missing_annotations_on_request": [],
        "cache_metered_without_double_counting": True,
        "read_file": True,
        "resumed_with_tool_history": True,
        "cold_starts": len(instances),
        "replay_limited_to_current_turn": True,
        "note_per_request": 1,
    }


def measure(server, binary, home, case, enc):
    invoke(binary, home, server.base_url, QUERY)
    assert not server.invalid_requests(), server.invalid_requests()
    (request,) = server.main_requests()
    assert request["model"] == SOL
    assert request["reasoning"]["effort"] == "medium"
    assert (NOTE in json.dumps(request["input"], ensure_ascii=False)) == (
        case == "lite"
    )

    def size(data):
        return len(
            enc.encode_ordinary(
                json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            )
        )

    fields = {k: request[k] for k in ("instructions", "input") if k in request}
    messages = size(fields)
    tools = size(request["tools"])
    return {
        "tools": len(request["tools"]),
        "instructions_input_est": messages,
        "tools_est": tools,
        "total_est": messages + tools,
        "requests": 1,
    }


def run_case(binary, case, fixture, enc=None):
    steps = None
    if case.endswith("_roundtrip"):
        steps = [
            fixture.Turn(
                [
                    fixture.Reasoning("FIXTURE-A"),
                    fixture.FunctionCall("read_file", {"path": "fixture.txt"}),
                ]
            ),
            fixture.Turn(
                [fixture.Reasoning("FIXTURE-B"), fixture.Message("MOCK_OK")],
                cached_tokens=40,
            ),
            fixture.Turn(
                [fixture.Reasoning("FIXTURE-C"), fixture.Message("MOCK_OK")],
                cached_tokens=25,
            ),
        ]
    with (
        tempfile.TemporaryDirectory(prefix="hermes-verify-") as tmp,
        fixture.FakeResponsesServer(
            script=steps, default_text="MOCK_OK", api_key="test-local"
        ) as server,
    ):
        # Metadata probes can leave a keep-alive socket behind when the CLI exits.
        # Use short connections for the local fixture only.
        server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
        home = Path(tmp) / "profile"
        prepare(home, case, server.base_url)
        try:
            if case.endswith("_roundtrip"):
                return exercise(
                    server, binary, home, stock=case == "baseline_roundtrip"
                )
            return measure(server, binary, home, case, enc)
        finally:
            idle(home)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hermes",
        required=True,
        type=Path,
        help="Official venv/bin/hermes in the pinned upstream checkout",
    )
    parser.add_argument(
        "--exercise",
        action="store_true",
        help="Read a test file, resume and verify the models on four requests",
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Repeat the four-request test on Hermes with the same tools and no plugin",
    )
    args = parser.parse_args()
    if args.exercise and args.baseline:
        parser.error("Use --exercise or --baseline separately")
    binary = checkout(args.hermes)
    from tests.fakes.providers import openai_responses as fixture

    if args.exercise or args.baseline:
        case = "baseline_roundtrip" if args.baseline else "tool_roundtrip"
        result = {case: run_case(binary, case, fixture)}
    else:
        import tiktoken

        enc = tiktoken.get_encoding("o200k_base")
        result = {
            case: run_case(binary, case, fixture, enc)
            for case in ("stock", "tools_only", "lite")
        }
    print(json.dumps(result, indent=2))
