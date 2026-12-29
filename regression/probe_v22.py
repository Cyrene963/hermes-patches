"""Verified V2.2 copy with typed facts, revisions and pending edits, upgraded offline."""

import argparse
import hashlib
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from install import attach, check
from memory_lite.store import Store
from migration.upgrade import V22_CONFIG, V22_PLUGIN, upgrade

INSTALLER = "b37a3cd0b7b2f32bf0617d29544d9be1fb73c012f37bf7ee009dab389215ec1b"
SEED = """
import sys
from pathlib import Path
from install import init
from memory_lite.store import Store
home=Path(sys.argv[1])
init(home)
db=Store(home)
assert db.learn("星舟项目的数据库是 PostgreSQL。")
assert db.learn("更正，星舟项目的数据库改为 SQLite。")
assert db.learn("星舟项目的别名是 Orion。")
assert not db.learn("星舟项目的数据库是 MariaDB。")
assert len(db.pending())==1
db.meter("main","gpt-6.2-sol",{"prompt_tokens":42})
"""


def verify(old, encoder=None):
    with tempfile.TemporaryDirectory() as tmp:
        place = Path(tmp)
        source, home = place / "source", place / "profile"
        (source / "memory_lite").mkdir(parents=True)
        files = {
            "install.py": INSTALLER,
            "profile.yaml": V22_CONFIG,
            **{f"memory_lite/{k}": v for k, v in V22_PLUGIN.items()},
        }
        for key, sha in files.items():
            data = (old / key).read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("Exact files from a839731 required")
            (source / key).write_bytes(data)
        subprocess.run(
            [sys.executable, "-B", "-c", SEED, str(home)],
            cwd=source,
            check=True,
            timeout=20,
        )
        backup = upgrade(home)
        check(home)
        assert "2.2.0" in (backup / "memory_lite/plugin.yaml").read_text()
        db = Store(home)
        with (
            closing(sqlite3.connect(backup / "private.sqlite3")) as old_db,
            db.connect() as current,
        ):
            for table in (
                "notes",
                "facts",
                "pending",
                "usage",
                "previous",
                "preferences",
                "reviews",
                "links",
                "legacy_labels",
            ):
                sql = f"SELECT * FROM {table} ORDER BY rowid"
                assert old_db.execute(sql).fetchall() == [
                    tuple(r) for r in current.execute(sql)
                ]
        assert "SQLite" in db.recall("Orion 的数据库")
        assert db.report()[0]["input"] == 42
        if encoder:
            attach(home, encoder)
            assert "向量 2/2" in db.status()
        (proposal,) = db.pending()
        assert proposal["value"] == "MariaDB"
        assert db.decide(proposal["id"], True)
        assert "MariaDB" in db.recall("Orion 的数据库")
        row = next(r for r in db.notes() if r["field"] == "数据库")
        assert db.undo(row["name"], row["id"])
        assert "SQLite" in db.recall("Orion 的数据库")
        assert db.learn("星舟项目已完成接口联调，下一步做压力测试。")
        assert "压力测试" in db.recall("继续上次的项目")
        print(
            "PASS V2.2 verified backup, table equality, aliases, conflict, undo and handoff"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-v22", type=Path, required=True)
    parser.add_argument("--encoder", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions required")
    verify(args.control_v22, args.encoder)
