"""One Hermes plugin. Every turn belongs to exactly one authorized notebook."""

import logging
import sqlite3
from pathlib import Path

from . import i18n
from .access import Roster, bound
from .commands import manage_notes
from .compat import register_replay_fix
from .encoder import LocalEncoder
from .policy import LocalChat
from .preflight import preflight
from .routing import ASTRA, DB_ERRORS, SOL, TurnRoutes
from .sharing import principal
from .store import Store

__all__ = ["manage_notes", "preflight", "register"]
LOG = logging.getLogger(__name__)


class Directory:
    def __init__(
        self,
        home,
        roster,
        encoder=None,
        reviewer=None,
        assessor=None,
        language="zh",
        *,
        local_chat=None,
        auto_route=True,
    ):
        self.roster = roster
        self.local_chat = local_chat
        self.language = i18n.default_language(language)
        readers = {
            k: principal(v) for k, v in roster.members.items() if v != roster.owner
        }
        owner = Store(
            home,
            readers=readers,
            encoder=encoder,
            assessor=None if local_chat else assessor,
            language=self.language,
        )
        self.local = TurnRoutes(
            owner, reviewer, local_chat=local_chat, auto_route=auto_route
        )
        self.members = {
            uid: TurnRoutes(
                Store(
                    home,
                    member=principal(uid),
                    publisher=owner,
                    encoder=encoder,
                    language=self.language,
                ),
                local_chat=local_chat,
                auto_route=auto_route,
            )
            for uid in roster.members.values()
            if uid != roster.owner
        }
        self.routes = [self.local, *self.members.values()]
        if roster.owner:
            owner.prune_grants()

    def get(self, platform, **kwargs):
        try:
            uid = self.roster.resolve(platform, **kwargs)
            if uid == "local":
                # Don't let a mislabelled tool or command switch a bound DM to the CLI.
                if bound("PLATFORM") == "telegram":
                    return None
                return self.local
            if uid and self.local.store.bind(principal(self.roster.owner or uid)):
                return self.members.get(uid, self.local)
        except (*DB_ERRORS, ImportError, AttributeError, TypeError):
            LOG.warning("memory_lite: unavailable identity")
        return None

    def start_turn(
        self,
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
        routes = self.get(platform, session_id=session_id, sender_id=sender_id)
        if not routes or parent_session_id:
            if routes:
                routes.finish(platform=platform, session_id=session_id, turn_id=turn_id)
            if platform == "telegram" and (not routes or self.roster.team):
                return {
                    "action": "block",
                    "message": "此会话未通过个人身份核对。"
                    if self.language == "zh"
                    else "Could not verify this private session.",
                }
            return None
        routes.start(
            platform, session_id, turn_id, model, user_message, conversation_history
        )
        # Never return context to the host here: Hermes persists it in history.

    def rewrite(self, request, platform="", session_id="", turn_id="", **kwargs):
        routes = self.get(platform, session_id=session_id)
        result = (
            routes.rewrite(
                request,
                platform=platform,
                session_id=session_id,
                turn_id=turn_id,
                **kwargs,
            )
            if routes
            else None
        )
        # Keep a second barrier at the tool hook even if the provider fabricates a call.
        if isinstance(request, dict) and (
            (
                self.local_chat
                and any(
                    k in request
                    for k in ("tools", "tool_choice", "parallel_tool_calls")
                )
            )
            or (platform == "telegram" and (not routes or self.roster.team))
            or (routes and routes.restricted(session_id, turn_id))
        ):
            outgoing = dict(result["request"] if result else request)
            for key in ("tools", "tool_choice", "parallel_tool_calls"):
                outgoing.pop(key, None)
            result = {
                "request": outgoing,
                "source": "memory_lite",
                "reason": "chat_only",
            }
        return result

    def tool(self, tool_name, args, session_id="", turn_id="", **_):
        # This hook may lack the sender. Never guess a notebook to read its locale.
        with i18n.use(self.language):
            return self._tool(tool_name, args, session_id, turn_id)

    def _tool(self, tool_name, args, session_id, turn_id):
        if (
            self.local_chat
            or (self.roster.team and bound("PLATFORM") == "telegram")
            or any(
                r.restricted(session_id, turn_id, team=self.roster.team)
                for r in self.routes
            )
        ):
            return {
                "action": "block",
                "message": i18n.text(
                    "Text or drafts only for this turn. Tool blocked.",
                    "本轮只允许文字答复或草稿，未执行工具。",
                ),
            }
        if tool_name in {"send_message", "send_email", "send_mail", "send_telegram"}:
            try:
                with self.local.store.connect() as db:
                    if db.execute(
                        "SELECT 1 FROM facts WHERE subject='本人' AND field='发送边界'"
                    ).fetchone():
                        return {
                            "action": "block",
                            "message": i18n.text(
                                "Owner confirmation required. Show the draft for manual sending.",
                                "已设置发前确认，请交本人预览并手动发送。",
                            ),
                        }
            except DB_ERRORS:
                return {
                    "action": "block",
                    "message": i18n.text(
                        "Could not verify sending preferences. Sending blocked.",
                        "无法核验发送偏好，已暂停。",
                    ),
                }
        return preflight(tool_name, args)

    def finish(self, platform="", session_id="", turn_id="", **kwargs):
        routes = self.get(platform, session_id=session_id)
        if routes:
            routes.finish(
                platform=platform, session_id=session_id, turn_id=turn_id, **kwargs
            )
        elif platform == "telegram":
            for current in self.routes:
                current.finish(
                    platform=platform, session_id=session_id, turn_id=turn_id
                )

    def primary(
        self,
        platform="",
        session_id="",
        model=None,
        response_model=None,
        usage=None,
        **_,
    ):
        routes = self.get(platform, session_id=session_id)
        if routes:
            actual = response_model if response_model in (SOL, ASTRA) else model
            routes.store.meter("main", actual, usage)

    def auxiliary(self, platform="", model=None, usage=None, **_):
        where = bound("PLATFORM") or platform
        if not where and not self.roster.team:
            where = "cli"
        routes = self.get(where)
        if routes:
            routes.store.meter("aux", model, usage)

    def memo(self, raw_args, platform="", source=None, session_id="", **_):
        routes = self.get(platform, source=source, session_id=session_id)
        if not routes:
            return (
                "仅限本地会话和已授权的本人私聊。"
                if self.language == "zh"
                else "Local sessions or verified direct messages only."
            )
        try:
            last = (
                routes.last_read(platform, session_id)
                if raw_args.strip() == "why"
                else None
            )
            return manage_notes(
                routes.store,
                raw_args,
                recent=last,
                review=routes.review(platform, session_id),
            )
        except ValueError as exc:
            return str(exc)
        except (OSError, sqlite3.Error, RuntimeError):
            return (
                "备忘库或检索暂不可用，操作未确认。"
                if self.language == "zh"
                else "Memory unavailable. Operation unconfirmed."
            )


def register(ctx):
    root = Path(__file__).resolve().parent
    if (
        root.parent.name != "plugins"
        or not (root.parents[1] / ".memory-lite-v2").is_file()
    ):
        raise RuntimeError("memory_lite requires a dedicated profile")
    home = root.parents[1]
    runtime = home / "plugin-data" / "memory_lite" / "encoder"
    encoder = None
    if runtime.exists() or runtime.is_symlink():
        encoder = LocalEncoder(runtime)
        ctx.on_unload(encoder.close)
    roster = Roster(ctx.get_config("team"))
    if roster.team and not roster.owner:
        LOG.warning("memory_lite: invalid team roster, Telegram access disabled")
    local_chat = LocalChat.parse(ctx.get_config("local_chat"))
    reviewer = (
        ctx.llm
        if not local_chat and ctx.get_config("semantic_review", False) is True
        else None
    )
    language = i18n.default_language(ctx.get_config("language", "auto"))
    directory = Directory(
        home,
        roster,
        encoder,
        reviewer,
        None if local_chat else getattr(ctx, "llm", None),
        language,
        local_chat=local_chat,
        auto_route=ctx.get_config("auto_route", True),
    )
    ctx.register_command(
        "memo",
        handler=directory.memo,
        description="管理个人记忆和共享图谱"
        if language == "zh"
        else "Personal notes, archives, and sharing",
        args_hint="help | profile | work | find | why | pending | usage",
    )
    ctx.register_hook("pre_gateway_dispatch", roster.guard)
    ctx.register_hook("pre_llm_call", directory.start_turn)
    ctx.register_middleware("llm_request", directory.rewrite)
    ctx.register_hook("on_session_end", directory.finish)
    ctx.register_hook("pre_tool_call", directory.tool)
    ctx.register_hook("post_api_request", directory.primary)
    ctx.register_hook("post_auxiliary_call", directory.auxiliary)
    if not local_chat:
        register_replay_fix(ctx)
