"""Offline upgrade safety. Real 981339c bytes are exercised in probe_upgrade."""

import os
import sqlite3
from contextlib import closing

import pytest

from install import ROOT, check, init
from memory_lite.store import Store
from migration import upgrade


@pytest.fixture()
def old(tmp_path, monkeypatch):
    # Use a stand-in manifest so unit tests need no separate V2.1 checkout.
    home = tmp_path / "profile"
    init(home)
    package = home / "plugins/memory_lite"
    for item in package.iterdir():
        if item.name not in upgrade.OLD_PLUGIN:
            item.unlink()
    (package / "plugin.yaml").write_text("test v2.1")
    monkeypatch.setattr(
        upgrade, "OLD_PLUGIN", {p.name: upgrade._digest(p) for p in package.iterdir()}
    )
    config = home / "config.yaml"
    config.write_text("old: true\n")
    monkeypatch.setattr(upgrade, "OLD_CONFIG", upgrade._digest(config))
    (home / "auth.json").write_text("synthetic-login")
    (home / "sessions/demo").write_text("untouched-session")
    db = Store(home)
    db.put("demo", ["测试"], "旧备忘")
    db.meter("main", "gpt-6.2-sol", {"prompt_tokens": 11})
    with db.connect() as conn:
        for table in (
            "previous",
            "facts",
            "reviews",
            "pending",
            "links",
            "legacy_labels",
            "preferences",
        ):
            conn.execute(f"DROP TABLE {table}")
    return home


@pytest.mark.parametrize("custom", [True, False])
def test_offline_backup_upgrade_preserves_user_files(old, custom):
    config = old / "config.yaml"
    if custom:
        config.write_text("custom: true\n")
    before = config.read_bytes()
    prior_mode = config.stat().st_mode
    backup = upgrade.upgrade(old)
    check(old)
    assert (backup / "config.yaml").read_bytes() == before
    assert (backup / "memory_lite/plugin.yaml").read_text() == "test v2.1"
    assert (backup.stat().st_mode & 0o077) == 0
    assert (backup / "private.sqlite3").stat().st_mode & 0o077 == 0
    assert config.read_bytes() == (
        before if custom else (ROOT / "profile.yaml").read_bytes()
    )
    assert config.stat().st_mode == prior_mode
    assert (old / "auth.json").read_text() == "synthetic-login"
    assert (old / "sessions/demo").read_text() == "untouched-session"
    assert not (backup / "auth.json").exists()
    with closing(sqlite3.connect(backup / "private.sqlite3")) as saved:
        assert saved.execute("select body from notes").fetchone() == ("旧备忘",)
        assert saved.execute("select input from usage").fetchone() == (11,)
    store = Store(old)
    assert "旧备忘" in store.recall("测试")
    assert store.report()[0]["input"] == 11
    assert store.learn("星舟项目的数据库是 PostgreSQL。")
    with pytest.raises(ValueError):
        upgrade.upgrade(old)


@pytest.mark.parametrize("hazard", ["gateway", "drift", "extra", "symlink", "damaged"])
def test_refuse_unsafe_target(old, hazard):
    plugin = old / "plugins/memory_lite"
    if hazard == "gateway":
        (old / "gateway.pid").touch()
    if hazard == "extra":
        (plugin / "other.py").touch()
    if hazard == "symlink":
        (old / "config.yaml").rename(old / "custom")
        os.symlink(old / "custom", old / "config.yaml")
    if hazard == "drift":
        (plugin / "access.py").write_text("local changes")
    if hazard == "damaged":
        Store(old).path.write_bytes(b"broken")
    with pytest.raises((ValueError, sqlite3.Error)):
        upgrade.upgrade(old)
    assert (plugin / "plugin.yaml").read_text() == "test v2.1"
    assert (old / "config.yaml").read_text() == "old: true\n"


def test_schema_error_rolls_back_live_files_and_ddl(old, monkeypatch):
    monkeypatch.setattr(
        upgrade, "SCHEMA", upgrade.SCHEMA + "\nSELECT missing FROM not_a_table;"
    )
    with pytest.raises(sqlite3.Error):
        upgrade.upgrade(old)
    assert (old / "plugins/memory_lite/plugin.yaml").read_text() == "test v2.1"
    assert (old / "config.yaml").read_text() == "old: true\n"
    with closing(sqlite3.connect(Store(old).path)) as db:
        assert not db.execute(
            "select name from sqlite_master where name='facts'"
        ).fetchall()
        assert db.execute("select body from notes").fetchone() == ("旧备忘",)
