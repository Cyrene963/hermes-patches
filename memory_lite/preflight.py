"""Narrow advisories for direct terminal commands."""

import re
import shlex
from pathlib import Path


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
