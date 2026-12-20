"""Shared isolation for CLI and gateway tests. Only synthetic accounts and homes."""

import json
import os
import sys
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
