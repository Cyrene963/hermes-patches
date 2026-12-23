"""Run the official interactive Hermes in an isolated Linux pseudo-terminal.

No live account, real Telegram bot, or existing profile. The default ten
management commands should be handled locally. --once exercises native routing
against a scripted provider. --encoder compares last-turn receipts with the
actual synthetic requests. No terminal capture is saved.
"""

import argparse
import fcntl
import json
import os
import re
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
from regression.loopback import (
    SUGGESTION,
    archive_replies,
    checkout,
    fake_login,
    idle,
    sandbox,
    unsaved,
)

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


SOURCE = "Dejé el afinador de guitarra en el bolsillo exterior de la funda."
QUERY = "Where did I put the guitar tuner?"
PROOF = (
    ("/memo lang en", "Command language"),
    ("/memo save " + SOURCE, "Quote saved as d1"),
    (QUERY, "WITHTUNER"),
    ("/memo why", "/memo source d1"),
    ("/memo source d1 manual", "manual only"),
    ("/memo why", "No current receipt"),
    (QUERY, "WITHOUTTUNER"),
    ("/memo why", "No archive quotes"),
    ("/memo source d1 restore", "existing memory settings"),
    (QUERY, "BACKAGAIN"),
    ("/memo why", "/memo source d1"),
    ("/memo forget d1", "Withdrawn from recall"),
    ("/memo why", "No current receipt"),
    ("/memo deep suggest", "Deep memory suggest"),
    (SUGGESTION, "THEATER"),
    ("/memo why", "Unsaved session suggestion"),
    ("/memo pending", "/memo accept"),
    ("/memo accept {code}", "Quote saved as d2"),
    ("/memo source d2", "butacas del pasillo"),
    ("/memo forget d2", "Withdrawn from recall"),
)


def check_proof(server):
    assert len(server.requests) == 4
    last = server.requests[-1]
    assert last["invalid"] is None
    assert SUGGESTION in json.dumps(last["body"]["input"][-1], ensure_ascii=False)
    for record, attached in zip(server.requests[:3], (True, False, True), strict=True):
        assert record["invalid"] is None
        body = record["body"]
        items = body["input"]
        full = json.dumps(items, ensure_ascii=False)
        last = json.dumps(items[-1], ensure_ascii=False)
        assert body["model"] == SOL and QUERY in last
        assert full.count(SOURCE) == int(attached)
        assert (SOURCE in last) == attached
        assert bool(body.get("tools")) != attached
    return {
        "requests": 4,
        "attached": [1, 0, 1],
        "receipts_checked": 6,
        "local_approval": True,
    }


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
        if expected == b"/memo accept":
            found = re.search(rb"/memo accept (s[0-9a-f]{8})", window)
            if found:
                return found[1].decode("ascii")
        elif expected in window:
            return
        # Keep only a suffix in case the receipt crosses a terminal read.
        del window[: -max(len(expected), 96)]
    raise RuntimeError(f"Hermes console did not finish step {step}")


def check_console(binary, home, server, *, once=False, encoder=None):
    assert server.base_url.startswith("http://127.0.0.1:")
    init(home)
    if encoder:
        (home / "plugin-data/memory_lite/encoder").symlink_to(
            encoder.resolve(strict=True), target_is_directory=True
        )
        archive_replies(server, QUERY)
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
            actions = PROOF if encoder else ONCE if once else STEPS
            count = 0
            code = None
            for step, (command, expected) in enumerate(actions, 1):
                line = command if once or encoder else "/memo " + command
                if "{code}" in line:
                    assert code
                    unsaved(home)
                    line = line.format(code=code)
                payload = (line + "\r").encode()
                assert os.write(master, payload) == len(payload)
                code = wait_for(master, expected.encode(), step)
                if not line.startswith("/"):
                    count += 1
                    # Let the status display finish redrawing after streamed replies.
                    time.sleep(1.0)
                assert len(server.requests) == count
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
    if encoder:
        unsaved(home)
        return check_proof(server)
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
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--encoder", type=Path, help="Check receipts with the multilingual runtime"
    )
    mode.add_argument(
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

    actions = PROOF if args.encoder else ONCE if args.once else ()
    steps = [
        Turn([Message(reply)]) for line, reply in actions if not line.startswith("/")
    ]

    with (
        tempfile.TemporaryDirectory() as temp,
        FakeResponsesServer(steps, api_key="test-local") as server,
    ):
        server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
        print(
            json.dumps(
                check_console(
                    binary,
                    Path(temp) / "profile",
                    server,
                    once=args.once,
                    encoder=args.encoder,
                )
            )
        )
