"""A verified 3.0 upgrade, including a member that opens its notebook lazily."""

import argparse
import hashlib
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from install import check
from memory_lite.commands import manage_notes
from memory_lite.sharing import principal
from memory_lite.store import Store
from migration.upgrade import V22_CONFIG, V30_PLUGIN, _verify, upgrade

INSTALLER = "ed2bb6263acc1308968f95529c1919288585d9a324f67f73c547acecdd6487fe"

SEED = """
import sys
from pathlib import Path
from install import init
from memory_lite.sharing import principal
from memory_lite.store import Store
from memory_lite.encoder import VECTOR
home=Path(sys.argv[1])
init(home)
u=principal("222")
owner=Store(home, readers={"mei":u})
peer=Store(home, member=u, publisher=owner)
assert owner.bind(principal("111"))
assert owner.learn("星舟项目的数据库是 PostgreSQL。")
assert owner.learn("更正，星舟项目的数据库改为 SQLite。")
assert not owner.learn("星舟项目的数据库是 MariaDB。")
assert len(owner.pending())==1
assert owner.learn("星舟项目的别名是 Orion。")
owner.share("星舟","mei")
assert "SQLite" in peer.recall("星舟项目的数据库是什么")
peer.put("local",["notebook"],"Private member text")
class Index:
    def passages(self,docs):
        return [VECTOR.pack(1,*([0]*383)) for d in docs]
owner.encoder=Index()
assert owner.reindex()==2
owner.meter("main","gpt-6.2-sol",{"prompt_tokens":42})
"""


def snapshot(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return _verify(db)


def verify(old):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "control"
        (source / "memory_lite").mkdir(parents=True)
        files = {
            "install.py": INSTALLER,
            "profile.yaml": V22_CONFIG,
            **{f"memory_lite/{k}": v for k, v in V30_PLUGIN.items()},
        }
        for name, sha in files.items():
            data = (old / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("Exact files from ce1d27c required.")
            (source / name).write_bytes(data)
        for custom in (False, True):
            home = root / ("custom" if custom else "stock")
            subprocess.run(
                [sys.executable, "-B", "-c", SEED, str(home)],
                cwd=source,
                check=True,
                timeout=30,
            )
            config = home / "config.yaml"
            if custom:
                config.write_bytes(config.read_bytes() + b"\n# Keep custom settings\n")
            previous = config.read_bytes()
            marker = home / "sessions" / "fake"
            marker.write_bytes(b"must-stay")
            reader = principal("222")
            owner = Store(home, readers={"mei": reader})
            member = Store(home, member=reader, publisher=owner)
            before = snapshot(owner.path)
            private = snapshot(member.path)
            backup = upgrade(home)
            check(home)
            assert (backup / "config.yaml").read_bytes() == previous
            assert (backup / "memory_lite/plugin.yaml").read_bytes() == (
                source / "memory_lite/plugin.yaml"
            ).read_bytes()
            assert (
                snapshot(backup / "private.sqlite3") == before == snapshot(owner.path)
            )
            assert (
                marker.read_bytes() == b"must-stay"
                and not (backup / "sessions").exists()
            )
            assert (config.read_bytes() == previous) == custom
            assert owner.bind(principal("111")) and not owner.bind(principal("333"))
            assert len(owner.pending()) == 1 and owner.report()[0]["input"] == 42
            assert "Private member text" in member.recall("notebook")
            assert "SQLite" in member.recall("星舟项目的数据库是什么")
            assert snapshot(member.path) == private
            assert "d1" in manage_notes(
                owner, "save I keep a sketchbook for Nordic landscapes."
            )
            assert not member.recall("Nordic landscapes")
            assert "Private member text" not in manage_notes(owner, "list")
            owner.share("星舟", "mei", revoke=True)
            assert not member.recall("星舟项目的数据库是什么")
        print("PASS 3.0 stock + custom, owner and member, grants, vectors, backups")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--control-v30", required=True, type=Path)
    opts = ap.parse_args()
    if not __debug__:
        ap.error("Enable assertions")
    verify(opts.control_v30)
