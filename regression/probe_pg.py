"""Optional V1 transfer test. Temporary PostgreSQL cluster, no TCP, no user data."""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from memory_lite.store import Store
from migration.v1 import apply, convert

SQL = Path(__file__).resolve().parents[1] / "migration" / "export.sql"
SEED = """
CREATE TABLE mg_paths(namespace text,domain text,path text,edge_id int,node_uuid text);
CREATE TABLE mg_edges(id int,parent_uuid text,child_uuid text,priority int,disclosure text);
CREATE TABLE mg_memories(id int,node_uuid text,content text,deprecated boolean,migrated_to int);
CREATE TABLE mg_glossary_keywords(namespace text,node_uuid text,keyword text);
INSERT INTO mg_paths VALUES
 ('owner','core','星舟',1,'root1'), ('owner','core','星舟/备份',2,'child1'),
 ('other','core','星舟',3,'other1'), ('','core','星舟',4,'public1');
INSERT INTO mg_edges VALUES
 (1,'00000000-0000-0000-0000-000000000000','root1',0,NULL), (2,'root1','child1',1,NULL),
 (3,'00000000-0000-0000-0000-000000000000','other1',0,NULL), (4,'00000000-0000-0000-0000-000000000000','public1',0,NULL);
INSERT INTO mg_memories VALUES
 (1,'root1','Orion project',false,NULL), (2,'child1','pgBackRest',false,NULL),
 (3,'other1','FOREIGN',false,NULL), (4,'public1','PUBLICROW',false,NULL),
 (5,'root1','STALE',true,1);
INSERT INTO mg_glossary_keywords VALUES ('owner','root1','orion'), ('other','root1','FOREIGNALIAS');
CREATE ROLE test_reader LOGIN;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO test_reader;
"""

RESTRICT = """
CREATE FUNCTION set_app_context(ns text, admin boolean) RETURNS void AS $$
BEGIN
  PERFORM set_config('app.current_namespace',ns,true);
  PERFORM set_config('app.is_admin',admin::text,true);
END $$ LANGUAGE plpgsql;
ALTER TABLE mg_paths ENABLE ROW LEVEL SECURITY;
CREATE POLICY paths_for_owner ON mg_paths USING (
    namespace = current_setting('app.current_namespace',true)
    AND current_setting('app.is_admin',true)='false'
);
ALTER TABLE mg_memories ADD COLUMN security_level text DEFAULT 'private';
INSERT INTO mg_paths VALUES ('owner','core','restricted',5,'restricted1');
INSERT INTO mg_edges VALUES
 (5,'00000000-0000-0000-0000-000000000000','restricted1',0,NULL);
INSERT INTO mg_memories VALUES (6,'restricted1','RESTRICTED_TEXT',false,NULL,'sensitive');
"""


def verify(binaries):
    if os.geteuid() == 0 or not __debug__:
        raise SystemExit("Use an unprivileged test account with assertions enabled")
    binaries = binaries.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="graph-transfer-") as tmp:
        root = Path(tmp)
        sock = root / "socket"
        sock.mkdir(mode=0o700)
        env = {
            k: os.environ[k]
            for k in ("LD_LIBRARY_PATH", "PATH", "LANG")
            if k in os.environ
        }
        env["HOME"] = tmp

        def run(cmd, *args, sql=None):
            return subprocess.run(
                [str(binaries / cmd), *args],
                cwd=tmp,
                env=env,
                input=sql,
                text=True,
                check=True,
                stdout=subprocess.PIPE,
                timeout=50,
            ).stdout

        run(
            "initdb",
            "-D",
            "cluster",
            "-U",
            "test_admin",
            "--locale=C",
            "-E",
            "UTF8",
            "--auth-local=trust",
            "--auth-host=reject",
            "--no-sync",
        )
        ctl = ("-D", "cluster", "-w", "-t", "35")
        with (root / "cluster" / "postgresql.conf").open("a") as cfg:
            cfg.write(
                "\nlisten_addresses = ''\nunix_socket_directories = '"
                + str(sock).replace("'", "''")
                + "'\n"
            )
        try:
            run("pg_ctl", *ctl, "-l", "test.log", "start")
            client = (
                "-X",
                "-qAt",
                "-h",
                str(sock),
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
            )
            run("psql", *client, "-U", "test_admin", sql=SEED)
            reader = (*client, "-U", "test_reader")
            for schema in ("plain", "rls"):
                if schema == "rls":
                    run("psql", *client, "-U", "test_admin", sql=RESTRICT)
                    assert (
                        run(
                            "psql", *reader, sql="SELECT count(*) FROM mg_paths;"
                        ).strip()
                        == "0"
                    )
                raw = run(
                    "psql",
                    *reader,
                    "-v",
                    "owner_namespace=owner",
                    "-f",
                    str(SQL),
                )
                assert not any(
                    s in raw
                    for s in ("FOREIGN", "PUBLICROW", "STALE", "RESTRICTED_TEXT")
                )
                graph = convert(json.loads(raw), "owner")
                assert len(graph.notes) == 2 and len(graph.links) == 1
                print(schema, json.dumps(graph.report()))
            store = Store(root / "destination")
            apply(store, graph)
            apply(store, graph)
            assert "pgBackRest" in store.recall("Orion 的备份")
        finally:
            if (root / "cluster/postmaster.pid").exists():
                run("pg_ctl", *ctl, "-m", "fast", "stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bin", type=Path)
    verify(parser.parse_args().bin)
