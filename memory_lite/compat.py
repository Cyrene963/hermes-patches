"""A narrow, removable fix for replayed Responses output on Hermes 1.0.7/8.

Hermes normalizes twice, including *after* llm_request. Keep its validation and
sanitization, then fill missing output_text annotations in the transport result.
No SDK patch, extra_body override, source edit, or role/status conversion.
"""

import logging
from threading import Event

from .routing import ASTRA, SOL

MODE = "codex_responses"
LOG = logging.getLogger(__name__)


def _parts(item):
    if (
        isinstance(item, dict)
        and item.get("type") == "message"
        and item.get("role") == "assistant"
        and isinstance(item.get("content"), list)
    ):
        return item["content"]
    return ()


def _annotations(items):
    # Normalization can remove items. Never associate citations just by position
    # in the request, or transfer them to a sanitized/different answer.
    for item in items:
        parts = _parts(item)
        if parts:
            yield parts


def restore_annotations(original, normalized):
    """Operate on newly allocated transport output, never the transcript."""
    if normalized.get("model") not in (SOL, ASTRA):
        return normalized
    before = list(_annotations(original.get("input", ())))
    after = list(_annotations(normalized["input"]))
    for i, parts in enumerate(after):
        prior = before[i] if len(before) == len(after) else ()
        for j, part in enumerate(parts):
            if not isinstance(part, dict) or part.get("type") != "output_text":
                continue
            if "annotations" in part:
                continue
            src = prior[j] if len(prior) == len(parts) else None
            existing = (
                src.get("annotations")
                if isinstance(src, dict) and src.get("text") == part.get("text")
                else None
            )
            parts[j] = {
                **part,
                "annotations": existing if isinstance(existing, list) else [],
            }
    return normalized


def register_replay_fix(ctx):
    try:
        return _register(ctx)
    except (ImportError, AttributeError, LookupError, TypeError, ValueError):
        LOG.warning(
            "memory_lite: unknown Responses interface, check replay before upgrade"
        )
        return "unsupported"


def _register(ctx):
    from agent.transports import get_transport, register_transport
    from agent.transports.codex import ResponsesApiTransport

    current = get_transport(MODE)
    if type(current) is not ResponsesApiTransport:
        LOG.warning("memory_lite: custom Responses transport left untouched")
        return "other"
    probe = {
        "model": SOL,
        "instructions": "probe",
        "input": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "ok"}],
            }
        ],
    }
    part = current.preflight_kwargs(probe)["input"][0]["content"][0]
    if "annotations" in part:
        return "native"

    enabled = Event()

    class ReplayTransport(ResponsesApiTransport):
        def preflight_kwargs(self, api_kwargs, **kwargs):
            checked = super().preflight_kwargs(api_kwargs, **kwargs)
            if enabled.is_set():
                return restore_annotations(api_kwargs, checked)
            return checked

    def release():
        enabled.clear()  # existing agents may have cached this instance
        if type(get_transport(MODE)) is ReplayTransport:
            register_transport(MODE, ResponsesApiTransport)

    ctx.on_unload(release)
    if type(get_transport(MODE)) is not ResponsesApiTransport:
        return "other"
    enabled.set()
    register_transport(MODE, ReplayTransport)
    return "adapted"
