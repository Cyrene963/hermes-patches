"""Offline maintenance for a verified 2.1 install. The chat entry point stays Hermes."""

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
    if files != set(OLD_PLUGIN) or any(
        (package / name).is_symlink()
        or not (package / name).is_file()
        or _digest(package / name) != digest
        for name, digest in OLD_PLUGIN.items()
    ):
        raise ValueError("只支持 2.1.0 原版插件，检测到其他版本或本地改动")


def _verify(db):
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("数据库校验失败")
    return (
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
        if _verify(conn) != old:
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
        backup = Path(tempfile.mkdtemp(dir=home.parent, prefix=".memory-lite-pre-2.2-"))
        shutil.copy2(config, backup / "config.yaml")
        old = _backup(db, backup / "private.sqlite3")
        (backup / "private.sqlite3").chmod(0o600)
        _validate(home, package, config, db)
        if config.read_bytes() != (backup / "config.yaml").read_bytes():
            raise ValueError("配置有并发变更")
        stock = _digest(config) == OLD_CONFIG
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
