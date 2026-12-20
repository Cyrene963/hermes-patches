"""Create a dedicated Hermes profile and run one task or an interactive session."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from memory_lite.store import Store
from route import choose

ROOT = Path(__file__).resolve().parent
MARKER = ".memory-lite-v2"
# Managed installs validate these paths before they read the plugin allow-list.
REQUIRED_DIRS = ("cron", "sessions", "logs", "memories")


def init(home):
    if home.is_symlink() or home.exists():
        raise ValueError("只初始化全新目录，现有目录未改动")
    home.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home.parent) as tmp:
        src = Path(tmp) / "profile"
        src.mkdir(mode=0o700)
        for name in REQUIRED_DIRS:
            (src / name).mkdir(mode=0o700)
        dest = src / "plugins" / "memory_lite"
        dest.mkdir(parents=True)
        for file in ["plugin.yaml", "__init__.py", "store.py"]:
            shutil.copyfile(ROOT / "memory_lite" / file, dest / file)
        shutil.copyfile(ROOT / "profile.yaml", src / "config.yaml")
        (src / MARKER).write_text("2\n")
        Store(src).report()
        if home.exists():
            raise FileExistsError(home)
        src.rename(home)


def check(home):
    if not (home / MARKER).is_file():
        raise ValueError("请指定由 lite.py init 创建的独立目录")
    for name in REQUIRED_DIRS:
        if not (home / name).is_dir() and os.environ.get("HERMES_MANAGED"):
            raise ValueError(f"托管目录缺失，无法加载配置：{name}")
    if not (home / "config.yaml").is_file():
        raise ValueError("缺少配置文件")
    for file in ("__init__.py", "store.py", "plugin.yaml"):
        if (home / "plugins" / "memory_lite" / file).read_bytes() != (
            ROOT / "memory_lite" / file
        ).read_bytes():
            raise ValueError("插件版本不匹配，请在新目录测试或恢复完整版本")


def command(route, oneshot, full=False):
    args = [
        "hermes",
        "chat",
        "--provider",
        "openai-codex",
        "--model",
        route.model,
        "--reasoning",
        route.effort,
    ]
    if full:
        args += ["--toolsets", "hermes-cli"]
    if oneshot:
        args += ["--oneshot", "--query-file", "-"]
    else:
        args.append("--cli")
    return args


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home() / ".hermes-lite")
    sub = parser.add_subparsers(required=True, dest="action")
    for name in ["init", "list", "usage", "check"]:
        sub.add_parser(name)
    p = sub.add_parser("put")
    p.add_argument("name")
    p.add_argument("terms", nargs="+")
    p.add_argument("--priority", type=int, default=1)
    p.add_argument("--replace", type=int)
    p = sub.add_parser("forget")
    p.add_argument("name")
    p.add_argument("revision", type=int)
    for name in ("plan", "run", "chat"):
        p = sub.add_parser(name)
        p.add_argument(
            "--full", action="store_true", help="使用 Hermes 默认完整 CLI 工具集"
        )
        if name != "chat":
            p.add_argument("text", nargs="?", help="缺省从标准输入读取")
        p.add_argument(
            "--mode", choices=["auto", "sol", "astra", "persistent"], default="auto"
        )
    a = parser.parse_args()
    home = a.home.expanduser().absolute()
    if a.action == "plan":
        return asdict(
            choose(a.text if a.text is not None else sys.stdin.read(), a.mode)
        )
    if a.action == "init":
        init(home)
        return {"home": str(home)}
    check(home)
    store = Store(home)
    if a.action == "list":
        return store.notes()
    if a.action == "usage":
        return store.report()
    if a.action == "check":
        return {
            "copy_matches": True,
            "hermes": shutil.which("hermes"),
            "profile": str(home),
            "config_matches_template": (home / "config.yaml").read_bytes()
            == (ROOT / "profile.yaml").read_bytes(),
        }
    if a.action == "put":
        return {
            "revision": store.put(
                a.name, a.terms, sys.stdin.readline(), a.priority, replace=a.replace
            )
        }
    if a.action == "forget":
        store.forget(a.name, a.revision)
        return {"removed": a.name}
    oneshot = a.action == "run"
    prompt = (a.text if a.text is not None else sys.stdin.read()) if oneshot else None
    if oneshot and not prompt.strip():
        raise ValueError("任务不能为空")
    route = choose(prompt or "", a.mode)
    print(route.model, route.effort, route.reason, file=sys.stderr)
    result = subprocess.run(
        command(route, oneshot, a.full),
        check=False,
        input=prompt,
        text=True,
        env={**os.environ, "HERMES_HOME": str(home)},
    )
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        sys.exit(str(exc))
