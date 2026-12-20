"""The shared notebook belongs to a local user and their single Telegram DM."""

import re

LOCAL = frozenset(("cli", "tui", "local"))


def _owner():
    from gateway.platforms._shared import platform_gate_env

    raw = platform_gate_env("TELEGRAM_ALLOWED_USERS")
    if any(
        platform_gate_env(name).lower() in {"1", "true", "yes", "on"}
        for name in ("TELEGRAM_ALLOW_ALL_USERS", "GATEWAY_ALLOW_ALL_USERS")
    ):
        return None
    return raw if re.fullmatch(r"[1-9][0-9]{0,18}", raw) else None


def _platform(source):
    name = getattr(source, "platform", None)
    return getattr(name, "value", name)


def owner_dm(source):
    owner = _owner()
    return bool(
        owner
        and _platform(source) == "telegram"
        and not getattr(source, "is_bot", False)
        and not getattr(source, "shared_session", False)
        and not getattr(source, "delivered_via_upstream_relay", False)
        and getattr(source, "chat_type", None) == "dm"
        and str(getattr(source, "user_id", "")) == owner
        and str(getattr(source, "chat_id", "")) == owner
    )


def guard_telegram(event=None, **_):
    """An additional restriction only. Normal Hermes authorization still runs."""
    source = getattr(event, "source", None)
    if _platform(source) == "telegram" and not owner_dm(source):
        return {"action": "skip", "reason": "memory_lite: private owner DM required"}
    return None


def may_use_notes(platform, *, source=None, sender_id="", session_id=""):
    if platform in LOCAL:
        return (
            source is None
            or (isinstance(source, str) and source in LOCAL)
            or _platform(source) in LOCAL
        )
    if platform != "telegram" or not (owner := _owner()):
        return False
    # Only use Hermes' task-bound context, never a process-wide session mirror.
    from gateway.session_context import bound_session_env

    if source is not None and not owner_dm(source):
        return False
    if sender_id and str(sender_id) != owner:
        return False
    if session_id and bound_session_env("HERMES_SESSION_ID") != session_id:
        return False
    return (
        bound_session_env("HERMES_SESSION_PLATFORM") == "telegram"
        and bound_session_env("HERMES_SESSION_CHAT_TYPE") == "dm"
        and all(
            bound_session_env("HERMES_SESSION_" + key) == owner
            for key in ("CHAT_ID", "USER_ID", "ACTOR_ID")
        )
    )
