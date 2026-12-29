"""One-time installer. All chat, login and gateway operations belong to Hermes."""

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from string import Template

from memory_lite.encoder import LocalEncoder
from memory_lite.i18n import default_language, use
from memory_lite.i18n import text as tx
from memory_lite.policy import LocalChat
from memory_lite.store import Store

ROOT = Path(__file__).resolve().parent
MARKER = ".memory-lite-v2"
PLUGIN_FILES = (
    "plugin.yaml",
    "policy.py",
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
    "retrieval.py",
    "persona.py",
    "intent.py",
    "intake.py",
    "semantic.py",
    "sharing.py",
    "encoder.py",
    "encoder_worker.py",
    "decisions.py",
    "reflection.py",
    "recommend.py",
    "signals.py",
    "preferences.json",
    "archive.py",
    "archive_commands.py",
    "library.py",
    "i18n.py",
)
# Managed installs validate these paths before they read the plugin allow-list.
REQUIRED_DIRS = ("cron", "sessions", "logs", "memories")


def local_config(chat):
    template = Template((ROOT / "profile.loopback.yaml").read_text())
    return template.substitute(model=chat.model, port=chat.port, url=chat.url)


def init(home, *, local_chat=None):
    if home.is_symlink() or home.exists():
        raise ValueError(
            tx(
                "Initialize a new profile only. The existing folder was left untouched.",
                "只初始化全新目录，现有目录未改动",
            )
        )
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
        if local_chat is None:
            shutil.copyfile(ROOT / "profile.yaml", src / "config.yaml")
        else:
            (src / "config.yaml").write_text(local_config(local_chat))
        (src / MARKER).write_text("2\n")
        Store(src).report()
        if home.exists():
            raise FileExistsError(home)
        src.rename(home)


def check(home):
    if not (home / MARKER).is_file():
        raise ValueError(
            tx(
                "Select a dedicated profile created by install.py.",
                "请指定由 install.py 创建的独立目录",
            )
        )
    for name in REQUIRED_DIRS:
        if not (home / name).is_dir() and os.environ.get("HERMES_MANAGED"):
            raise ValueError(
                tx(
                    f"Missing managed directory {name}. Cannot load the configuration.",
                    f"托管目录缺失，无法加载配置：{name}",
                )
            )
    if not (home / "config.yaml").is_file():
        raise ValueError(tx("Configuration file missing.", "缺少配置文件"))
    for file in PLUGIN_FILES:
        if (home / "plugins" / "memory_lite" / file).read_bytes() != (
            ROOT / "memory_lite" / file
        ).read_bytes():
            raise ValueError(
                tx(
                    "Plugin versions differ. Test in a new directory or restore the complete release.",
                    "插件版本不匹配，请在新目录测试或恢复完整版本",
                )
            )


def attach(home, runtime):
    """Only attach a trusted, previously prepared encoder to a verified profile."""
    from prepare_encoder import test_runtime

    check(home)
    runtime = runtime.expanduser().resolve(strict=True)
    link = home / "plugin-data/memory_lite/encoder"
    if (link.exists() or link.is_symlink()) and (
        not link.is_symlink() or link.resolve() != runtime
    ):
        raise ValueError(
            tx(
                "An encoder is already configured. The existing path was left untouched.",
                "检索环境已配置，不覆盖现有路径",
            )
        )
    test_runtime(runtime)
    encoder = LocalEncoder(runtime)
    try:
        count = Store(home, encoder=encoder).reindex()
        if not link.is_symlink():
            link.symlink_to(runtime, target_is_directory=True)
        print(
            tx(
                f"Local retrieval verified. The owner has {count} indexed notes.",
                f"本地检索环境已验证，本人库已有 {count} 条向量。",
            )
        )
    finally:
        encoder.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=os.environ.get("HERMES_HOME") or Path.home() / ".hermes",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--check",
        action="store_true",
        help=tx(
            "Check the dedicated profile and installed plugin", "核对专用目录和插件副本"
        ),
    )
    actions.add_argument(
        "--upgrade",
        action="store_true",
        help=tx(
            "Back up and upgrade an unchanged 2.1.0, 2.2.0 or 3.0.0 plugin offline",
            "离线升级未改动的 2.1.0、2.2.0 或 3.0.0 插件并备份",
        ),
    )
    actions.add_argument(
        "--attach-encoder",
        type=Path,
        help=tx(
            "Attach a prepared local encoder and index the owner's notes",
            "接入已准备的本机向量模型并索引本人库",
        ),
    )
    actions.add_argument(
        "--local-model",
        help=tx(
            "New text-only profile for a local Chat Completions model",
            "新建使用本机 Chat Completions 模型的纯文字配置",
        ),
    )
    parser.add_argument(
        "--local-port",
        type=int,
        help=tx(
            "Port on 127.0.0.1 for --local-model (default 8080)",
            "本机模型在 127.0.0.1 上的端口，默认 8080",
        ),
    )
    args = parser.parse_args()
    if args.local_port is not None and args.local_model is None:
        parser.error("--local-port requires --local-model")
    local = None
    if args.local_model is not None:
        local = LocalChat(
            args.local_model, 8080 if args.local_port is None else args.local_port
        )
    home = args.home.expanduser().absolute()
    if args.attach_encoder:
        attach(home, args.attach_encoder)
    elif args.upgrade:
        from migration.upgrade import upgrade

        backup = upgrade(home)
        print(
            tx(
                f"Upgraded. Old plugin, configuration and memory backup in {backup}",
                f"升级成功。旧插件、配置和备忘备份在 {backup}",
            )
        )
    elif not args.check:
        init(home, local_chat=local)
    check(home)
    if local:
        print(
            tx(
                "Text-only local chat. Verify the model and loopback service before sharing notes.",
                "已选择本机纯文字对话。请在提供资料前核实模型和监听服务。",
            )
        )
    elif (home / "config.yaml").read_bytes() != (ROOT / "profile.yaml").read_bytes():
        print(
            tx(
                "Custom configuration detected. Check models, tools and Telegram access.",
                "配置已定制，请核对模型、工具和 Telegram 授权设置。",
            )
        )
    print(
        tx(
            "Plugin files match. Run hermes plugins info memory_lite to confirm activation.",
            "插件文件一致。请用 hermes plugins info memory_lite 核实启用状态。",
        )
    )


if __name__ == "__main__":
    with use(default_language()):
        try:
            main()
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            sys.exit(str(exc))
