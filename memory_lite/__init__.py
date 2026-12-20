"""Hermes v1 plugin. Standalone imports deliberately use only the standard library."""

import re
import shlex
import sqlite3
from pathlib import Path

from .access import guard_telegram, may_use_notes
from .routing import ASTRA, SOL, TurnRoutes
from .store import Store


def preflight(tool_name, args, **_):
    """Catch common regressions, not a shell parser or security boundary."""
    if tool_name != "terminal" or not isinstance(args, dict):
        return None
    cmd = args.get("command")
    if not isinstance(cmd, str):
        return None
    try:
        words = shlex.split(cmd)
    except ValueError:
        return None
    if not words:
        return None
    binary, flags = Path(words[0]).name, words[1:]
    if (
        binary == "git"
        and flags[:1] == ["push"]
        and any(x in {"--force", "-f"} for x in flags)
    ):
        return {"action": "block", "message": "禁止直接强推，请先核对远端变更。"}
    if binary == "git" and flags[:1] == ["reset"] and "--hard" in flags:
        return {"action": "approve", "message": "硬重置可能丢弃本地修改，请确认。"}
    if binary == "rm":
        short = "".join(f[1:] for f in flags if re.fullmatch("-[a-zA-Z]+", f))
        if ("r" in short.lower() or "--recursive" in flags) and (
            "f" in short or "--force" in flags
        ):
            return {
                "action": "approve",
                "message": "递归强制删除前，请核对目标和备份。",
            }
    return None


def register(ctx):
    # The installer places the plugin directly under <profile>/plugins/memory_lite.
    root = Path(__file__).resolve().parent
    if (
        root.parent.name != "plugins"
        or not (root.parents[1] / ".memory-lite-v2").is_file()
    ):
        raise RuntimeError("memory_lite requires a dedicated profile")
    store = Store(root.parents[1])

    routes = TurnRoutes()

    def recall(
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
            return None
        routes.start(platform, session_id, turn_id, model, user_message)
        content = store.recall(user_message, conversation_history)
        return {"context": content} if content else None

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
        args_hint="<name> <terms> <note> | list | replace | forget | usage",
    )
    ctx.register_hook("pre_gateway_dispatch", guard_telegram)
    ctx.register_hook("pre_llm_call", recall)
    ctx.register_middleware("llm_request", routes.rewrite)
    ctx.register_hook("post_llm_call", routes.finish)
    ctx.register_hook("pre_tool_call", preflight)
    ctx.register_hook("post_api_request", primary)
    ctx.register_hook("post_auxiliary_call", auxiliary)


def manage_notes(store, raw_args):
    """Plugin command shared by the official Hermes surfaces. No model call."""
    text = raw_args.strip()
    parts = text.split()
    if not parts or text == "help":
        return (
            "/memo 名称 触发词1,触发词2 正文\n/memo list [页码]\n"
            "/memo replace 名称 原版本 触发词 正文\n/memo forget 名称 版本\n/memo usage"
        )
    if parts[0] == "list" and len(parts) <= 2:
        page = positive(parts[1]) if len(parts) == 2 else 1
        rows = store.notes()
        offset = (page - 1) * 6
        items = [
            f"{r['name']}@{r['id']}  {r['body']}" for r in rows[offset : offset + 6]
        ]
        if len(rows) > offset + 6:
            items.append(f"/memo list {page + 1}")
        return "\n".join(items) or "本页没有备忘。"
    if text == "usage":
        rows = store.report()[:12]
        return (
            "\n".join(
                f"{r['day']} UTC {r['kind']} {r['model']}  {r['calls']} 次  输入 {r['input']}  缓存 {r['cached']}  输出 {r['output']}  缺报 {r['missing']}"
                for r in rows
            )
            or "尚无本地用量记录。"
        )
    if parts[0] == "forget" and len(parts) == 3:
        if not parts[2].isdigit():
            return "用法 /memo forget 名称 版本"
        store.forget(parts[1], positive(parts[2]))
        return "已从后续召回中删除。"
    if parts[0] == "replace":
        if len(parts) < 5:
            return "用法 /memo replace 名称 原版本 触发词 正文"
        _, name, version, terms, body = text.split(maxsplit=4)
        replace = positive(version)
    else:
        if len(parts) < 3 or parts[0] in ("list", "forget", "usage", "help"):
            return "用法 /memo 名称 触发词1,触发词2 正文，或 /memo help"
        name, terms, body = text.split(maxsplit=2)
        replace = None
    revision = store.put(
        name, terms.replace("，", ",").split(","), body, replace=replace
    )
    return f"已回读确认 {name}@{revision}"


def positive(value):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", value):
        raise ValueError("请输入正确的版本或页码。")
    return int(value)
