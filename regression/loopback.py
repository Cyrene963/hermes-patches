"""Shared isolation for CLI and gateway tests. Only synthetic accounts and homes."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path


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


def sandbox(binary, home):
    return {
        "HOME": str(home.parent),
        "HERMES_HOME": str(home),
        "LANG": "C.UTF-8",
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
