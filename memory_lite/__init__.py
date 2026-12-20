"""A single owner plugin for the official CLI and Telegram gateway."""

import sqlite3
from pathlib import Path

from .access import guard_telegram, may_use_notes
from .commands import manage_notes
from .compat import register_replay_fix
from .preflight import preflight
from .routing import ASTRA, SOL, TurnRoutes
from .store import Store

__all__ = ["manage_notes", "preflight", "register"]


def register(ctx):
    # The installer places the plugin directly under <profile>/plugins/memory_lite.
    root = Path(__file__).resolve().parent
    if (
        root.parent.name != "plugins"
        or not (root.parents[1] / ".memory-lite-v2").is_file()
    ):
        raise RuntimeError("memory_lite requires a dedicated profile")
    store = Store(root.parents[1])

    reviewer = ctx.llm if ctx.get_config("semantic_review", False) is True else None
    routes = TurnRoutes(store, reviewer)

    def start_turn(
        platform="",
        user_message="",
        conversation_history=None,
        session_id="",
        turn_id="",
        model="",
        sender_id="",
        parent_session_id="",
        **_,
    ):
        if parent_session_id or not may_use_notes(
            platform, sender_id=sender_id, session_id=session_id
        ):
            routes.finish(platform=platform, session_id=session_id, turn_id=turn_id)
            return
        routes.start(
            platform, session_id, turn_id, model, user_message, conversation_history
        )
        # Returning context here persists it in Hermes history. Only llm_request
        # sees a note, so editing or forgetting it takes effect on the next call.

    def primary(model=None, response_model=None, usage=None, **_):
        # Hermes reports the configured session model separately from the response.
        actual = response_model if response_model in (SOL, ASTRA) else model
        store.meter("main", actual, usage)

    def auxiliary(model=None, usage=None, **_):
        store.meter("aux", model, usage)

    def memo(raw_args, platform="", source=None, session_id="", **_):
        if not may_use_notes(platform, source=source, session_id=session_id):
            return "仅限本地会话和已授权的本人私聊。"
        try:
            return manage_notes(store, raw_args)
        except ValueError as exc:
            return str(exc)
        except (OSError, sqlite3.Error, RuntimeError):
            return "备忘库暂不可用，操作未确认。"

    ctx.register_command(
        "memo",
        handler=memo,
        description="管理个人备忘",
        args_hint="help | list | find | pending | usage",
    )
    ctx.register_hook("pre_gateway_dispatch", guard_telegram)
    ctx.register_hook("pre_llm_call", start_turn)
    ctx.register_middleware("llm_request", routes.rewrite)
    ctx.register_hook("on_session_end", routes.finish)
    ctx.register_hook("pre_tool_call", preflight)
    ctx.register_hook("post_api_request", primary)
    ctx.register_hook("post_auxiliary_call", auxiliary)
    register_replay_fix(ctx)
