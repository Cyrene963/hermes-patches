"""Only augment the outgoing user message. Never write a memo to api_content."""

import hashlib
import re

from .graph import HEADER, MAX_BYTES, MAX_HITS

_LINE = re.compile(r"\[[a-z0-9][a-z0-9_.-]{0,39}@[1-9]\d*\] [^\n\r]+")


def _fingerprint(text):
    return hashlib.sha256(text.encode()).digest()


def legacy_spans(history):
    """Remove only 2.1 sidecars proven by the corresponding clean user row.

    A user quoting our old header in the visible prompt must keep every byte.
    Keep only digests and offsets while the turn is active.
    """
    spans, originals = {}, set()
    for msg in history or ():
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        plain, wire = msg.get("content"), msg.get("api_content")
        if isinstance(plain, str) and HEADER in plain:
            originals.add(_fingerprint(plain))
        if not isinstance(plain, str) or not isinstance(wire, str):
            continue
        prefix = plain + "\n\n" + HEADER + "\n"
        if not wire.startswith(prefix):
            continue
        block = wire[len(prefix) :].split("\n\n", 1)[0]
        lines = block.split("\n")
        if (
            1 <= len(lines) <= MAX_HITS
            and all(_LINE.fullmatch(line) for line in lines)
            and len((HEADER + "\n" + block).encode()) <= MAX_BYTES
        ):
            spans[_fingerprint(wire)] = (len(plain), len(prefix) + len(block))
    return {key: cut for key, cut in spans.items() if key not in originals}


def _clean(text, spans):
    if spans and isinstance(text, str) and HEADER in text:
        cut = spans.get(_fingerprint(text))
        if cut:
            return text[: cut[0]] + text[cut[1] :]
    return text


def _update(content, spans, context, first):
    if isinstance(content, str):
        text = _clean(content, spans)
        if context and first:
            prefix = context + "\n\n"
            return text if text.startswith(prefix) else prefix + text
        if context and not text.endswith("\n\n" + context):
            return text + "\n\n" + context
        return text
    if not isinstance(content, list):
        return content
    parts = []
    for part in content:
        if isinstance(part, dict) and part.get("type") in ("input_text", "text"):
            text = _clean(part.get("text"), spans)
            if text != part.get("text"):
                part = {**part, "text": text}
        parts.append(part)
    if context:
        note = {"type": "input_text", "text": context}
        if not parts or parts[0 if first else -1] != note:
            parts.insert(0 if first else len(parts), note)
    return parts


def attach(items, spans, context, *, first=False):
    """Copy changed rows only. Tool outputs and quoted assistant text are opaque."""
    if not spans and not context:
        return items
    users = [
        i
        for i, item in enumerate(items)
        if isinstance(item, dict) and item.get("role") == "user"
    ]
    if not users:
        return items
    output = list(items)
    for i in users if spans else users[-1:]:
        item = items[i]
        # A byte-identical quote in the new question is still the owner's text.
        current = i == users[-1]
        new = _update(
            item.get("content"),
            {} if current else spans,
            context if current else None,
            first,
        )
        if new != item.get("content"):
            output[i] = {**item, "content": new}
    return output
