"""Shared isolation for CLI and gateway tests. Only synthetic accounts and homes."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

SUGGESTION = "Prefiero las butacas del pasillo cuando voy al teatro."


def unsaved(home):
    from memory_lite.store import Store

    with Store(home).connect() as db:
        for table in ("documents", "archive_vectors", "proposals"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()


def archive_replies(server, question):
    # The upstream stand-in treats every tool-free request as a title
    # request. Our evidence turns intentionally have no tools. Let those
    # exact user questions consume their scripted reply, without changing
    # the body, validation result, or the stand-in's recorded classification.
    class ArchiveReply(server._server.RequestHandlerClass):
        def _render(self, step):
            record = server.requests[-1]
            items = record["body"].get("input")
            if (
                record["kind"] == "aux"
                and isinstance(items, list)
                and items
                and question in json.dumps(items[-1], ensure_ascii=False)
            ):
                step = server.next_step(record)
            super()._render(step)

    server._server.RequestHandlerClass = ArchiveReply


def checkout(binary):
    binary = Path(binary).resolve(strict=True)
    upstream = binary.parents[2]
    if (
        not __debug__
        or binary.name != "hermes"
        or not (upstream / "tests/fakes/providers/openai_responses.py").is_file()
    ):
        raise ValueError(
            "Use the pinned checkout's venv/bin/hermes with assertions enabled"
        )
    sys.path.insert(0, str(upstream))
    return binary


def _exiting(pid, start):
    """On Linux the pinned gateways can still flush logs after removing the PID file."""
    try:
        # Fields 3 and 22. The executable name may itself contain ')'.
        status = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
        return status[0] not in {b"Z", b"X"} and int(status[19]) == start
    except (OSError, ValueError, IndexError):
        return False


def idle(home, timeout=75.0):
    """Wait for this fixture's session gateway to withdraw. Never signal a PID."""
    deadline = time.monotonic() + timeout
    seen = set()
    while True:
        if (home / "gateway.pid").exists():
            try:
                seen.add(gateway_instance(home))
            except RuntimeError:
                pass  # Startup or teardown may temporarily expose a partial marker.
        elif not any(_exiting(*item) for item in seen):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("Test gateway did not become idle")
        time.sleep(0.25)


def gateway_instance(home):
    """Identity published by both pinned versions on Linux. No argv or paths in output."""
    try:
        record = json.loads((home / "gateway.pid").read_bytes())
        if (
            record["kind"] == "hermes-gateway"
            and type(record["pid"]) is int
            and record["pid"] > 0
            and type(record["start_time"]) is int
            and record["start_time"] >= 0
        ):
            return record["pid"], record["start_time"]
    except (OSError, KeyError, ValueError, TypeError):
        pass
    raise RuntimeError("Missing test gateway identity")


def sandbox(binary, home):
    return {
        "HOME": str(home.parent),
        "HERMES_HOME": str(home),
        "LANG": "C.UTF-8",
        "LANGUAGE": "zh",
        "PATH": str(binary.parent) + os.pathsep + os.defpath,
        "HERMES_DISABLE_LAZY_INSTALLS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "NO_PROXY": "localhost,127.0.0.1",
        "HTTP_PROXY": "http://127.0.0.1:1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
    }


def fake_login(home):
    """Supply the fixed loopback fixture value in an empty, temporary home."""
    provider = {
        "tokens": {"access_token": "test-local", "refresh_token": "test-local-refresh"},
        "last_refresh": datetime.now(UTC).isoformat(),
        "auth_mode": "chatgpt",
    }
    with (home / "auth.json").open("x") as auth:
        json.dump(
            {
                "version": 1,
                "active_provider": "openai-codex",
                "providers": {"openai-codex": provider},
            },
            auth,
        )


def init_v21(source, home):
    """Only the reviewed installer + plugin files from 981339c. No other historical code runs."""
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory() as folder:
        for name in (
            "install.py",
            "profile.yaml",
            "memory_lite/__init__.py",
            "memory_lite/access.py",
            "memory_lite/routing.py",
            "memory_lite/store.py",
            "memory_lite/plugin.yaml",
        ):
            payload = (source / name).read_bytes()
            digest.update(payload)
            dest = Path(folder) / name
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(payload)
        if (
            digest.hexdigest()
            != "3d8e3b3cb04b783e89d65160733730fbb5cf09d02505675bf6aca54690794f17"
        ):
            raise ValueError("Expected the exact files at 981339c")
        subprocess.run(
            [sys.executable, "-B", "install.py", "--home", str(home.resolve())],
            cwd=folder,
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=20,
        )
