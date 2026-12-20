"""Read-only probes of selected legacy contracts. Use a pinned Hermes interpreter."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def probe():
    from agent.context_compressor import ContextCompressor
    from agent.turn_context import (
        PreflightCompressionTimedOut,
        _fail_closed_on_insufficient_progress,
    )
    from hermes_cli.auth import _openrouter_auto_detected
    from hermes_cli.config_providers import _normalize_custom_provider_entry
    from tools.registry import registry
    from tools.toolsets import resolve_toolset

    fields = _normalize_custom_provider_entry(
        {
            "name": "native-probe",
            "base_url": "http://127.0.0.1:1/v1",
            "default_headers": {"X-Old": "old"},
            "anthropic_beta": "probe",
            "extra_headers": {"X-Probe": "probe"},
        }
    )
    if not fields:
        raise RuntimeError("Cannot evaluate the custom provider entry")
    # A rough estimate can overshoot. Separately test a failed compaction with
    # a request still larger than the known context window.
    compressor = SimpleNamespace(
        context_length=10000,
        threshold_tokens=8000,
        awaiting_real_usage_after_compression=True,
        last_real_prompt_tokens=0,
        _provider_omits_usage=False,
    )
    agent = SimpleNamespace(context_compressor=compressor)
    _fail_closed_on_insufficient_progress(agent, 9000)
    try:
        _fail_closed_on_insufficient_progress(agent, 10001)
    except PreflightCompressionTimedOut:
        blocked = True
    else:
        blocked = False

    name = "memory_lite_fixture_probe"
    registry.register(
        name=name,
        toolset="terminal",
        schema={
            "name": name,
            "description": "Unused registration fixture",
            "parameters": {"type": "object", "properties": {}},
        },
        handler=lambda _: None,
    )
    return {
        "provider_headers": {
            "keeps_default_headers": fields.get("default_headers") == {"X-Old": "old"},
            "keeps_anthropic_beta": fields.get("anthropic_beta") == "probe",
            "keeps_extra_headers": fields.get("extra_headers") == {"X-Probe": "probe"},
        },
        "context": {
            "defers_rough_overflow_after_compression": ContextCompressor.should_defer_preflight_to_real_usage(
                compressor, 10001
            ),
            "blocks_still_oversized_request_after_no_progress": blocked,
        },
        "provider_auto_detect": {
            "selects_openrouter_for_generic_openai_value": _openrouter_auto_detected(
                {"OPENAI_API_KEY": "synthetic-value-for-local-test-only"}.get
            ),
            "recognizes_explicit_openrouter_value": _openrouter_auto_detected(
                {"OPENROUTER_API_KEY": "synthetic-value-for-local-test-only"}.get
            ),
        },
        "toolset": {
            "dynamic_includes_registered_fixture": name in resolve_toolset("terminal"),
            "static_excludes_registered_fixture": name
            not in resolve_toolset("terminal", include_registry=False),
        },
    }


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        print(json.dumps(probe(), indent=2))
    else:
        with tempfile.TemporaryDirectory(prefix="native-probe-") as folder:
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--worker"],
                cwd=folder,
                env={
                    "HOME": folder,
                    "HERMES_HOME": str(Path(folder) / "profile"),
                    "PATH": os.environ["PATH"],
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "HERMES_DISABLE_LAZY_INSTALLS": "1",
                    "HERMES_SKIP_UPDATE_CHECK": "1",
                },
                check=True,
            )
