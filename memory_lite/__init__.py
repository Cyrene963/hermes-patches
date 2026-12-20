"""Hermes v1 plugin. Standalone imports deliberately use only the standard library."""

import re
import shlex
from pathlib import Path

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

    def recall(platform="", user_message="", conversation_history=None, **_):
        if platform not in ("cli", "tui"):
            return None
        content = store.recall(user_message, conversation_history)
        return {"context": content} if content else None

    def primary(model=None, usage=None, **_):
        store.meter("main", model, usage)

    def auxiliary(model=None, usage=None, **_):
        store.meter("aux", model, usage)

    def memo(raw_args, platform="", **_):
        if platform not in ("cli", "tui", "local"):
            return "仅限专用本地会话。"
        parts = raw_args.strip().split(maxsplit=2)
        if len(parts) != 3:
            return "用法 /memo 名称 触发词1,触发词2 一条简短备忘"
        name, terms, body = parts
        try:
            revision = store.put(name, terms.replace("，", ",").split(","), body)
        except ValueError as exc:
            return str(exc)
        return f"已回读确认 {name}@{revision}"

    ctx.register_command(
        "memo",
        handler=memo,
        description="保存本地备忘",
        args_hint="<name> <terms> <note>",
    )
    ctx.register_hook("pre_llm_call", recall)
    ctx.register_hook("pre_tool_call", preflight)
    ctx.register_hook("post_api_request", primary)
    ctx.register_hook("post_auxiliary_call", auxiliary)
