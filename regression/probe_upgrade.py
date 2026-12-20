"""A real 2.1 write followed by a current-version resume in a throwaway profile."""

import argparse
import json
import tempfile
import time
from pathlib import Path

from benchmark import NOTE, QUERY, invoke
from install import Store, check
from migration.upgrade import upgrade
from regression.loopback import checkout, init_v21


def idle(home):
    for _ in range(100):
        if not (home / "gateway.pid").exists():
            return
        time.sleep(0.5)
    raise RuntimeError("Test gateway did not become idle")


def verify(binary, old):
    from tests.fakes.providers.openai_responses import FakeResponsesServer

    assert "version: 2.1.0" in (old / "memory_lite/plugin.yaml").read_text()
    with (
        tempfile.TemporaryDirectory() as temp,
        FakeResponsesServer(default_text="MOCK_OK", api_key="test-local") as server,
    ):
        server._server.RequestHandlerClass.protocol_version = "HTTP/1.0"
        home = Path(temp) / "profile"
        assert server.base_url.startswith("http://127.0.0.1:")
        init_v21(old, home)
        conf = home / "config.yaml"
        conf.write_text(
            conf.read_text().replace(
                "model:\n", f"model:\n  base_url: {server.base_url}\n", 1
            )
            + "gateway:\n  unmanaged_idle_exit_seconds: 4\n"
        )
        # Seed the native 2.1 table before the first official CLI request.
        import sqlite3

        with sqlite3.connect(home / "plugin-data/memory_lite/private.sqlite3") as db:
            db.execute(
                "INSERT INTO notes(name,terms,body,priority) VALUES(?,?,?,1)",
                ("release", json.dumps(["发版", "发布"], ensure_ascii=False), NOTE),
            )
        try:
            invoke(binary, home, server.base_url, QUERY)
            assert NOTE in json.dumps(
                server.main_requests()[0]["input"], ensure_ascii=False
            )
            idle(home)
            before = conf.read_bytes()
            backup = upgrade(home)
            assert before == conf.read_bytes() == (backup / "config.yaml").read_bytes()
            assert (backup / "private.sqlite3").stat().st_size
            assert "version: 2.1.0" in (backup / "memory_lite/plugin.yaml").read_text()
            check(home)
            store = Store(home)
            (original,) = store.notes()
            assert original["body"] == NOTE and original["name"] == "release"
            assert (
                sum(row["calls"] for row in store.report() if row["kind"] == "main")
                == 1
            )
            store.forget(original["name"], original["id"])
            invoke(binary, home, server.base_url, "今天周几", resume=True)
            assert len(server.main_requests()) == 2
            wire = json.dumps(server.main_requests()[-1]["input"], ensure_ascii=False)
            assert QUERY in wire and "MOCK_OK" in wire and "今天周几" in wire
            assert NOTE not in wire and not server.invalid_requests()
            assert (
                sum(row["calls"] for row in store.report() if row["kind"] == "main")
                == 2
            )
            print(
                "PASS 2.1 database and history upgraded, old injection gone, original messages retained"
            )
        finally:
            idle(home)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes", type=Path, required=True)
    parser.add_argument(
        "--control-v21",
        type=Path,
        required=True,
        help="Trusted archive of commit 981339c",
    )
    args = parser.parse_args()
    verify(checkout(args.hermes), args.control_v21.resolve())
