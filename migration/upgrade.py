"""Offline maintenance for a verified 2.1 or 2.2 install. The chat entry point stays Hermes."""

import hashlib
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from install import MARKER, check, init
from memory_lite.store import SCHEMA, Store

# Checksums of the exact files shipped by 981339c. Never import old plugin code.
OLD_CONFIG = "4ede7abf8c58ab19862df04eb42da8b10585152d0da47df7ada065b3950aa015"
OLD_PLUGIN = {
    "__init__.py": "89cf1ea3ef57bab98588c73ed345b85ddabeb58765383651f3d47a24b87ac342",
    "access.py": "95489f25218b3a6dbfb377c79c4756a6883225be409f438c236fc78937dd998f",
    "plugin.yaml": "3eb473c44eacef60240a8ad168b334adf045b99fc3ff04be029cd7cad8d03741",
    "routing.py": "97f10637e7e2f48de777756990330caa18c47d0b5087781fad6b9e10c4a6d7ea",
    "store.py": "04555ee307b6f1fa82faca1249e9786d8097ef3719479ec4f10868d50e88cefc",
}

# Published by a839731. Only exact copies may be replaced.
V22_CONFIG = "00bd682fbee03b61eb176429f836de92c7f5f5c6318815500b869b39eb4a7498"
V22_PLUGIN = {
    "__init__.py": "e047dd506c28bc3696f7a8f17fb8f4434208bcb0c494b7f76f828b019c1baeaf",
    "access.py": "95489f25218b3a6dbfb377c79c4756a6883225be409f438c236fc78937dd998f",
    "commands.py": "683ca585bc987061aa88af9c1c4d463c1fc2599a36f9bf742ccc61c064d44b91",
    "compat.py": "58396806670a541951919ab0055e2362eb71b38fbc7a1fdfc7fa9abfb6739b70",
    "facts.py": "b7bbf361d1eb230f774765938c1d61c3048ef47dcaece88d2e3459e97b014e28",
    "graph.py": "c6293bd88c525b235f06c84e002dbd819a78e14243b8e578cf1952733f8b7ea8",
    "plugin.yaml": "aae6c5044760e53149ea48bb32d595dc10d485e00741ea6d7445a124e78d1352",
    "preflight.py": "d182d44dc31cb7be4f17652aed81f11ad73eeaaae8405dcfd5226ccb3a770b10",
    "review.py": "787ac901cf4751c4df5b328bc179a3011afe8de377c5474eb59577acbe231ed0",
    "routing.py": "df11608c401dfc4ea6156ee2a526ad73c0416e519fd71944eb789225ec90be63",
    "store.py": "f862d8e23211441e58e03b219199ada317940adfacda7fd5f12b5e3e8a8ccfc5",
    "tool_text.py": "64af8ee0e89c9740a859ef729154a02f8f35eb59290d2312b52fbd14354e3dc7",
    "usage.py": "5e3e48ed821b14d83e0cbadcdf15fba1627249ca82973955a21e300f1b918318",
    "wire.py": "f52c22111ea0fbb82494b309f5ee7832617fe37435f83542975953f0c6eba770",
}


def _digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _validate(home, package, config, db):
    if (home / "gateway.pid").exists():
        raise ValueError("请先退出专用会话并等待网关停止")
    paths = (
        home,
        home / MARKER,
        config,
        package.parent,
        package,
        db.parent.parent,
        db.parent,
        db,
    )
    if any(path.is_symlink() or path.stat().st_uid != os.geteuid() for path in paths):
        raise ValueError("仅支持同一账户拥有的专用目录和普通文件")
    if (
        (home / MARKER).read_bytes() != b"2\n"
        or not config.is_file()
        or not db.is_file()
    ):
        raise ValueError("未识别的安装目录")
    files = {p.name for p in package.iterdir() if p.name != "__pycache__"}
    expected = V22_PLUGIN if files == set(V22_PLUGIN) else OLD_PLUGIN
    if files != set(expected) or any(
        (package / name).is_symlink()
        or not (package / name).is_file()
        or _digest(package / name) != digest
        for name, digest in expected.items()
    ):
        raise ValueError("只支持 2.1.0 或 2.2.0 原版插件，检测到其他版本或本地改动")


def _verify(db):
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("数据库校验失败")
    existing = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    carry = (
        "facts",
        "previous",
        "links",
        "legacy_labels",
        "reviews",
        "pending",
        "preferences",
    )
    return (
        {
            name: db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
            for name in carry
            if name in existing
        },
        db.execute(
            "SELECT id,name,terms,body,priority FROM notes ORDER BY id"
        ).fetchall(),
        db.execute(
            "SELECT day,kind,model,calls,missing,input,cached,output FROM usage ORDER BY day,kind,model"
        ).fetchall(),
    )


def _backup(source, destination):
    with closing(
        sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as live:
        old = _verify(live)
        with closing(sqlite3.connect(destination)) as backup:
            live.backup(backup)
            if _verify(backup) != old:
                raise ValueError("备份与源数据不一致")
    return old


def _migrate(db, old):
    with closing(sqlite3.connect(db, timeout=1)) as conn, conn:
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        after = _verify(conn)
        if after[1:] != old[1:] or any(
            after[0].get(k) != rows for k, rows in old[0].items()
        ):
            raise ValueError("旧记录已改变，迁移已取消")


def upgrade(home):
    """Leave identity, sessions, secrets and customized config in place."""
    package = home / "plugins" / "memory_lite"
    config = home / "config.yaml"
    db = Store(home).path
    _validate(home, package, config, db)
    with tempfile.TemporaryDirectory(dir=home.parent) as folder:
        stage = Path(folder) / "stage"
        init(stage)
        check(stage)
        replacement = stage / "plugins" / "memory_lite"
        replacement.chmod(0o700)
        for file in replacement.iterdir():
            file.chmod(0o600)
        backup = Path(tempfile.mkdtemp(dir=home.parent, prefix=".memory-lite-pre-3.0-"))
        shutil.copy2(config, backup / "config.yaml")
        old = _backup(db, backup / "private.sqlite3")
        (backup / "private.sqlite3").chmod(0o600)
        _validate(home, package, config, db)
        if config.read_bytes() != (backup / "config.yaml").read_bytes():
            raise ValueError("配置有并发变更")
        stock = _digest(config) in {OLD_CONFIG, V22_CONFIG}
        target = backup / "memory_lite"
        edited = False
        package.rename(target)
        try:
            replacement.rename(package)
            if stock:
                shutil.copymode(config, stage / "config.yaml")
                (stage / "config.yaml").replace(config)
                edited = True
            check(home)
            _migrate(db, old)
        except BaseException:
            if edited:
                shutil.copy2(backup / "config.yaml", stage / "restore.yaml")
                (stage / "restore.yaml").replace(config)
            if package.exists():
                package.rename(replacement)
            target.rename(package)
            raise
        return backup
