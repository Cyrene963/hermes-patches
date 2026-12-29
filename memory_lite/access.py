"""Route by the gateway's platform identity only, never by a name in a message."""

import re

from .facts import normalize

LOCAL = frozenset(("cli", "tui", "local"))
ID = re.compile(r"[1-9][0-9]{0,18}")
NAME = re.compile(r"[a-z][a-z0-9_-]{0,23}")


def _allowed():
    from gateway.platforms._shared import platform_gate_env

    if any(
        platform_gate_env(name).strip().lower() in {"1", "true", "yes", "on"}
        for name in ("TELEGRAM_ALLOW_ALL_USERS", "GATEWAY_ALLOW_ALL_USERS")
    ):
        return ()
    ids = tuple(
        v.strip() for v in platform_gate_env("TELEGRAM_ALLOWED_USERS").split(",")
    )
    if not all(ID.fullmatch(i) for i in ids) or len(ids) != len(set(ids)):
        return ()
    return ids


def _platform(source):
    name = getattr(source, "platform", None)
    return getattr(name, "value", name)


def _direct(source, uid):
    return bool(
        uid
        and _platform(source) == "telegram"
        and not getattr(source, "is_bot", False)
        and not getattr(source, "shared_session", False)
        and not getattr(source, "delivered_via_upstream_relay", False)
        and getattr(source, "chat_type", None) == "dm"
        and str(getattr(source, "user_id", "")) == uid
        and str(getattr(source, "chat_id", "")) == uid
    )


def bound(name):
    from gateway.session_context import bound_session_env

    return bound_session_env("HERMES_SESSION_" + name) or ""


def _team_text(event):
    kind = getattr(event, "message_type", "text")
    kind = getattr(kind, "value", kind)
    if kind not in {"text", "command"} or any(
        getattr(event, key, None)
        for key in (
            "media_urls",
            "media_types",
            "internal",
            "auto_skill",
            "prompt_response",
        )
    ):
        return False
    message = getattr(event, "text", "")
    if not isinstance(message, str) or not message.strip():
        return False
    text = normalize(message)
    if str(getattr(event, "user_id", None) or event.source.user_id) != str(
        event.source.user_id
    ):
        return False
    if text.startswith(("/", "!", "\\")) or kind == "command":
        return bool(re.match(r"^/memo(?:\s|$)", text))
    return True


class Roster:
    """The complete list must match Hermes' own allowlist. A typo closes Telegram."""

    def __init__(self, config=None):
        self.team = config is not None
        self.owner = None
        self.members = {}
        if not isinstance(config, dict) or set(config) != {"owner", "members"}:
            return
        members, name = config["members"], config["owner"]
        if not isinstance(members, dict) or not (2 <= len(members) <= 8):
            return
        if any(
            not isinstance(k, str)
            or not NAME.fullmatch(k)
            or type(v) not in (int, str)
            or not ID.fullmatch(str(v))
            for k, v in members.items()
        ):
            return
        members = {k: str(v) for k, v in members.items()}
        if (
            not isinstance(name, str)
            or name not in members
            or len(set(members.values())) != len(members)
        ):
            return
        self.owner, self.members = members[name], members

    def allowed(self):
        ids = _allowed()
        if not self.team:
            return ids if len(ids) == 1 else ()
        return ids if self.owner and set(ids) == set(self.members.values()) else ()

    def guard(self, event=None, **_):
        source = getattr(event, "source", None)
        if _platform(source) != "telegram":
            return None
        try:
            uid = str(getattr(source, "user_id", ""))
            if (
                uid in self.allowed()
                and _direct(source, uid)
                and (not self.team or _team_text(event))
            ):
                return None
        except (ImportError, TypeError, ValueError, AttributeError):
            pass
        return {"action": "skip", "reason": "memory_lite: restricted private DM"}

    def resolve(self, platform, *, source=None, sender_id="", session_id=""):
        if platform in LOCAL:
            if (
                source is None
                or (isinstance(source, str) and source in LOCAL)
                or _platform(source) in LOCAL
            ):
                return "local"
            return None
        if platform != "telegram":
            return None
        uid = bound("USER_ID")
        if not uid or uid not in self.allowed():
            return None
        if source is not None and not _direct(source, uid):
            return None
        if sender_id and str(sender_id) != uid:
            return None
        # A native /memo command can run before a chat session exists. In
        # that case an independently verified direct source is mandatory.
        if session_id and bound("ID") != session_id:
            return None
        if not bound("ID") and source is None:
            return None
        if (
            bound("PLATFORM") == "telegram"
            and bound("CHAT_TYPE") == "dm"
            and bound("CHAT_ID") == uid
            and bound("ACTOR_ID") == uid
        ):
            return uid
        return None


# The default single-person policy is also used by offline compatibility checks.
_SINGLE = Roster()
guard_telegram = _SINGLE.guard


def owner_dm(source):
    ids = _SINGLE.allowed()
    return bool(ids and _direct(source, ids[0]))


def may_use_notes(platform, **kwargs):
    return bool(_SINGLE.resolve(platform, **kwargs))
