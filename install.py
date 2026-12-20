"""One-time installer. All chat, login and gateway operations belong to Hermes."""

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

from memory_lite.store import Store

ROOT = Path(__file__).resolve().parent
MARKER = ".memory-lite-v2"
PLUGIN_FILES = (
    "plugin.yaml",
    "__init__.py",
    "store.py",
    "routing.py",
    "access.py",
    "compat.py",
    "facts.py",
    "graph.py",
    "usage.py",
    "wire.py",
    "tool_text.py",
    "review.py",
    "commands.py",
    "preflight.py",
)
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
        for file in PLUGIN_FILES:
            shutil.copyfile(ROOT / "memory_lite" / file, dest / file)
        shutil.copyfile(ROOT / "profile.yaml", src / "config.yaml")
        (src / MARKER).write_text("2\n")
        Store(src).report()
        if home.exists():
            raise FileExistsError(home)
        src.rename(home)


def check(home):
    if not (home / MARKER).is_file():
        raise ValueError("请指定由 install.py 创建的独立目录")
    for name in REQUIRED_DIRS:
        if not (home / name).is_dir() and os.environ.get("HERMES_MANAGED"):
            raise ValueError(f"托管目录缺失，无法加载配置：{name}")
    if not (home / "config.yaml").is_file():
        raise ValueError("缺少配置文件")
    for file in PLUGIN_FILES:
        if (home / "plugins" / "memory_lite" / file).read_bytes() != (
            ROOT / "memory_lite" / file
        ).read_bytes():
            raise ValueError("插件版本不匹配，请在新目录测试或恢复完整版本")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=os.environ.get("HERMES_HOME") or Path.home() / ".hermes",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true", help="核对专用目录和插件副本")
    actions.add_argument(
        "--upgrade", action="store_true", help="离线升级未改动的 2.1.0 插件并备份"
    )
    args = parser.parse_args()
    home = args.home.expanduser().absolute()
    if args.upgrade:
        from migration.upgrade import upgrade

        backup = upgrade(home)
        print(f"升级成功。旧插件、配置和备忘备份在 {backup}")
    elif not args.check:
        init(home)
    check(home)
    if (home / "config.yaml").read_bytes() != (ROOT / "profile.yaml").read_bytes():
        print("配置已定制，请核对模型、工具和 Telegram 授权设置。")
    print("插件文件一致。请用 hermes plugins info memory_lite 核实启用状态。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        sys.exit(str(exc))
