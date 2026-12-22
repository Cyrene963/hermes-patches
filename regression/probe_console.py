"""Run the official interactive Hermes in an isolated Linux pseudo-terminal.

No encoder, live account, real Telegram bot, or existing profile. These ten
management commands should be handled locally. --once exercises native routing
against a scripted provider instead. No terminal capture is saved.
"""

import argparse
import fcntl
import json
import os
import select
import struct
import subprocess
import tempfile
import termios
import time
from pathlib import Path

from install import init
from memory_lite.policy import ASTRA, SOL
from memory_lite.store import Store
from regression.loopback import checkout, fake_login, idle, sandbox

STEPS = (
    ("lang en", "Command language"),
    (
        "cases choice Elegí el taller luminoso aunque quedaba lejos.",
        "Choice saved as d1",
    ),
    ("cases outcome d1 The commute took twice as long.", "Outcome saved as d2"),
    (
        "cases counterexample d1 手工课必须选在步行能到的地方。",
        "Counterexample saved as d3",
    ),
    ("source d1", "Counterexample d3"),
    (
        "cases correction d2 The commute took three times as long.",
        "Correction for d2 pending",
    ),
    ("accept p1", "Accepted d4"),
    ("source d4", "Revises d2"),
    ("forget d1", "Withdrawn from recall"),
    ("source d2", "No matching record"),
)


ONCE = (
    (f"/model {ASTRA} --once --reasoning high", "next turn only"),
    ("¿Puedes decidir cómo estructurar todo el sistema?", "ANSWERONE"),
    ("Please use Astra to review our architecture", "ANSWERTWO"),
)


def wait_for(master, expected, step, timeout=65):
    window = bytearray()
    cutoff = time.monotonic() + timeout
    while cutoff > time.monotonic():
        if not select.select([master], [], [], 0.25)[0]:
            continue
        try:
            chunk = os.read(master, 32768)
        except OSError:
            break
        if not chunk:
            break
        window.extend(chunk)
        if expected in window:
            return
        # Keep only a suffix in case the receipt crosses a terminal read.
        del window[: -len(expected)]
    raise RuntimeError(f"Hermes console did not finish step {step}")


def check_console(binary, home, server, *, once=False):
    assert server.base_url.startswith("http://127.0.0.1:")
    init(home)
    config = home / "config.yaml"
    text = config.read_text().replace(
        "model:\n", f"model:\n  base_url: {server.base_url}\n", 1
    )
    if once:
        text = text.replace(
            "    memory_lite:\n",
            "    memory_lite:\n      settings:\n        auto_route: false\n",
        )
        assert text.count("auto_route: false") == 1
    # Decline the first-run metrics prompt only in this test home. Retire
    # the test instance promptly when the last session detaches.
    config.write_text(
        text
        + "\ntelemetry:\n  shared_metrics: {enabled: false, send: false, offer_version: 2}\ngateway:\n  unmanaged_idle_exit_seconds: 8\n"
    )
    fake_login(home)
    env = {
        **sandbox(binary, home),
        "HERMES_CODEX_BASE_URL": server.base_url,
        "TERM": "xterm-256color",
        "PROMPT_TOOLKIT_NO_CPR": "1",
        "NO_COLOR": "1",
        "LANGUAGE": "en",
        "SHELL": "/bin/bash",
    }
    master, slave = os.openpty()
    try:
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 48, 136, 0, 0))
            proc = subprocess.Popen(
                [str(binary)],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                env=env,
                cwd=home.parent,
                start_new_session=True,
            )
        finally:
            os.close(slave)
        try:
            # Both pinned builds turn on bracketed paste at the first prompt.
            wait_for(master, b"\x1b[?2004h", 0, 100)
            for step, (command, expected) in enumerate(ONCE if once else STEPS, 1):
                payload = (("" if once else "/memo ") + command + "\r").encode()
                assert os.write(master, payload) == len(payload)
                wait_for(master, expected.encode(), step)
                if once:
                    assert len(server.requests) == step - 1
                    # Let the status display finish redrawing after streamed replies.
                    time.sleep(1.0)
                else:
                    assert not server.requests
            os.write(master, b"/exit\r")
            proc.wait(timeout=35)
            assert proc.returncode == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    finally:
        os.close(master)
        idle(home)
    if once:
        assert not any(r.get("invalid") for r in server.requests)
        routes = [
            [r["body"]["model"], r["body"]["reasoning"]["effort"]]
            for r in server.requests
        ]
        assert routes == [[ASTRA, "high"], [SOL, "medium"]]
        return {"routes": routes, "automatic": False}
    assert not server.requests
    with Store(home).connect() as db:
        for k in ("documents", "decisions", "archive_vectors", "proposals"):
            assert not db.execute("SELECT 1 FROM " + k).fetchone()
    return {
        "commands": len(STEPS),
        "provider_requests": len(server.requests),
        "withdrawn": True,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--hermes", type=Path, required=True)
    p.add_argument(
        "--once",
        action="store_true",
        help="Use the official one-turn model selection with automatic routing off",
    )
    args = p.parse_args()
    binary = checkout(args.hermes)
    from tests.fakes.providers.openai_responses import (
        FakeResponsesServer,
        Message,
        Turn,
    )

    steps = [Turn([Message(reply)]) for _, reply in ONCE[1:]] if args.once else []

    with (
        tempfile.TemporaryDirectory() as temp,
        FakeResponsesServer(steps, api_key="test-local") as server,
    ):
        server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
        print(
            json.dumps(
                check_console(binary, Path(temp) / "profile", server, once=args.once)
            )
        )
