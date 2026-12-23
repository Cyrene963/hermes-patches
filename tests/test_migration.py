import json
import sqlite3
from copy import deepcopy

import pytest

from memory_lite.store import Store
from migration.v1 import ROOT, apply, convert, destination, read


def example():
    data = {
        "mg_paths": [],
        "mg_edges": [],
        "mg_memories": [],
        "mg_glossary_keywords": [],
    }
    for index, (space, node, parent, path, text) in enumerate(
        [
            ("owner", "a", ROOT, "project/星舟", "项目代号 Orion"),
            ("owner", "a", ROOT, "project/星船", None),
            ("owner", "b", "a", "project/星舟/备份", "工具为 pgBackRest"),
            ("owner", "c", ROOT, "project/青松", "项目代号 Pine"),
            ("owner", "d", "c", "project/青松/备份", "工具为 SQLiteBackup"),
            ("other", "e", ROOT, "project/星舟", "OtherUser"),
            ("", "f", ROOT, "project/星舟", "Public"),
            ("owner", "g", ROOT, "secret", "password=synthetic"),
            ("owner", "h", ROOT, "conditional", "Not for unconditional use"),
            ("owner", "i", ROOT, "old", "Retired"),
            ("owner", "j", ROOT, "ambiguous", "First"),
            ("owner", "k", ROOT, "placeholder", "[auto-created: project]"),
        ],
        start=1,
    ):
        data["mg_paths"].append(
            {
                "namespace": space,
                "node_uuid": node,
                "path": path,
                "domain": "core",
                "edge_id": index,
            }
        )
        data["mg_edges"].append(
            {
                "id": index,
                "parent_uuid": parent,
                "child_uuid": node,
                "priority": 0,
                "disclosure": "restricted" if node == "h" else None,
            }
        )
        if text is not None:
            data["mg_memories"].append(
                {
                    "id": index,
                    "node_uuid": node,
                    "content": text,
                    "deprecated": node == "i",
                    "migrated_to": None,
                }
            )
    for index, (node, text, deprecated, target) in enumerate(
        [
            ("a", "Outdated", True, None),
            ("a", "Superseded", False, 1),
            ("j", "Second", False, None),
        ],
        start=20,
    ):
        data["mg_memories"].append(
            {
                "id": index,
                "node_uuid": node,
                "content": text,
                "deprecated": deprecated,
                "migrated_to": target,
            }
        )
    data["mg_glossary_keywords"] = [
        {"namespace": "owner", "node_uuid": "a", "keyword": "Orion"},
        {"namespace": "owner", "node_uuid": "c", "keyword": "Pine"},
        {"namespace": "other", "node_uuid": "a", "keyword": "WrongAlias"},
    ]
    return data


def sqlite_export(path, data):
    with sqlite3.connect(path) as conn:
        for table, rows in data.items():
            conn.execute(f"CREATE TABLE {table} ({','.join(rows[0])})")
            conn.executemany(
                f"INSERT INTO {table} VALUES ({','.join('?' for _ in rows[0])})",
                [tuple(row.values()) for row in rows],
            )


@pytest.mark.parametrize("kind", ["json", "sqlite"])
def test_real_tables_and_namespaces(tmp_path, kind):
    source = tmp_path / f"export.{kind}"
    data = example()
    if kind == "json":
        source.write_text(json.dumps(data))
    else:
        sqlite_export(source, data)
    original = source.read_bytes()
    snapshot = convert(read(source, "owner"), "owner")
    assert len(snapshot.notes) == 4 and len(snapshot.links) == 2
    assert sum(snapshot.skipped.values()) == 5
    assert source.read_bytes() == original
    store = Store(tmp_path)
    assert not store.path.exists()
    apply(store, snapshot)
    initial = store.notes()
    apply(store, snapshot)
    assert store.notes() == initial
    for query in ("Orion 的容灾方案", "星舟的备份", "星船的备份"):
        result = store.recall(query)
        assert "pgBackRest" in result and "SQLiteBackup" not in result
    assert "SQLiteBackup" in store.recall("Pine 的备份")
    assert "pgBackRest" in store.recall("core://project/星舟/备份")
    assert not store.recall("单独谈备份")
    assert not store.recall("WrongAlias")
    for unsafe in (
        "Public",
        "OtherUser",
        "Outdated",
        "Superseded",
        "password",
        "Not for",
        "Retired",
        "First",
    ):
        assert unsafe not in str(initial)
    item = next(r for r in initial if "pgBackRest" in r["body"])
    store.forget(item["name"], item["id"])
    assert "pgBackRest" not in str(store.recall("星舟的备份"))
    assert not any(key == item["name"] for key, _ in _labels(store))
    with pytest.raises(ValueError):
        apply(store, snapshot)


def _labels(store):
    with store.connect() as conn:
        return list(conn.execute("SELECT name,label FROM legacy_labels"))


@pytest.mark.parametrize("ns", ["", " ", "*", "public", "shared", "default", "all"])
def test_no_public_import(ns):
    with pytest.raises(ValueError):
        convert(example(), ns)


def test_atomic_and_no_overwrite(tmp_path):
    db = Store(tmp_path)
    s = convert(example(), "owner")
    with db.connect() as con:
        con.execute(
            "CREATE TRIGGER reject_edge AFTER INSERT ON links BEGIN DELETE FROM links; END;"
        )
    with pytest.raises(ValueError):
        apply(db, s)
    assert not db.notes() and not _labels(db)
    with db.connect() as con:
        con.execute("DROP TRIGGER reject_edge")
    apply(db, s)
    prior = db.notes()
    changed = deepcopy(s)
    key = next(iter(changed.notes))
    terms, _, priority = changed.notes[key]
    changed.notes[key] = (terms, "Changed", priority)
    with pytest.raises(ValueError):
        apply(db, changed)
    assert db.notes() == prior


def test_deleting_parent_does_not_make_private_leaf_globally_visible(tmp_path):
    db = Store(tmp_path)
    apply(db, convert(example(), "owner"))
    row = next(r for r in db.notes() if r["body"] == "项目代号 Orion")
    db.forget(row["name"], row["id"])
    assert not db.recall("备份")
    assert "pgBackRest" not in str(db.recall("Pine 备份"))


@pytest.mark.parametrize(
    "level", ["sensitive", "admin_only", None, "", "unknown", "public"]
)
@pytest.mark.parametrize("kind", ["json", "sqlite"])
def test_security_level_is_mandatory_if_present(tmp_path, level, kind):
    data = example()
    for item in data["mg_memories"]:
        item["security_level"] = level if item["node_uuid"] == "a" else "private"
    if kind == "sqlite":
        source = tmp_path / "graph.sqlite"
        sqlite_export(source, data)
        data = read(source, "owner")
        assert "Orion" not in str(data["mg_memories"])
    snapshot = convert(data, "owner")
    assert len(snapshot.notes) == 2
    assert "Orion" not in str(snapshot) and "pgBackRest" not in str(snapshot)


@pytest.mark.parametrize("cause", ["cycle", "missing", "conditional"])
def test_unreachable_or_conditional_ancestor_does_not_expose_leaf(tmp_path, cause):
    graph = example()
    for edge in graph["mg_edges"]:
        if edge["child_uuid"] == "a":
            if cause == "conditional":
                edge["disclosure"] = "conditional"
            else:
                edge["parent_uuid"] = "b" if cause == "cycle" else "unknown"
    db = Store(tmp_path)
    apply(db, convert(graph, "owner"))
    assert "pgBackRest" not in str(db.notes())
    assert not db.recall("core://project/星舟/备份")
    assert "SQLiteBackup" in db.recall("Pine 的备份")


def test_placeholder_ancestor_is_not_replayed_but_its_direct_uri_survives(tmp_path):
    data = example()
    data["mg_memories"][0]["content"] = "[auto-created: project/星舟]"
    db = Store(tmp_path)
    apply(db, convert(data, "owner"))
    assert "auto-created" not in str(db.notes())
    assert not db.recall("备份")
    assert "pgBackRest" in db.recall("core://project/星舟/备份")


def test_private_namespace_import_routes_only_to_selected_member(tmp_path):
    team = {"owner": "a", "members": {"a": "111", "b": "222", "c": "333"}}
    for wrong in (None, "", "ghost", "222", "../b"):
        with pytest.raises(ValueError):
            destination(tmp_path, wrong, team)
    with pytest.raises(ValueError):
        destination(tmp_path, "b", None)
    a, b, c = (destination(tmp_path, name, team) for name in ("a", "b", "c"))
    assert a.path == destination(tmp_path, None, None).path
    snapshot = convert(example(), "owner")
    apply(b, snapshot)
    assert "pgBackRest" in b.recall("Orion 备份")
    assert "OtherUser" not in str(b.notes())
    assert not a.notes() and not c.notes()
    assert "V1 导入" in b.recall("Orion 备份", why=True)
