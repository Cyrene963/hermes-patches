"""Offline import from a trusted V1 export, one private namespace at a time."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict, deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from install import ROOT as PACKAGE
from install import check
from memory_lite.access import Roster
from memory_lite.facts import SECRET, normalize
from memory_lite.sharing import principal
from memory_lite.store import MAX_ROWS, Store, _advance, _validate, _write

TABLES = ("mg_paths", "mg_edges", "mg_memories", "mg_glossary_keywords")
ROOT = "00000000-0000-0000-0000-000000000000"
MAX_EXPORT = 64 * 1024 * 1024


def read(source, namespace):
    if source.suffix.lower() == ".json":
        if source.stat().st_size > MAX_EXPORT:
            raise ValueError("导出文件过大，请在源端缩小范围")
        data = json.loads(source.read_text("utf-8"))
        if not isinstance(data, dict) or not all(
            isinstance(data.get(k), list) for k in TABLES
        ):
            raise ValueError("需要旧图谱的四张表")
        return data
    uri = source.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        has_levels = any(
            r["name"] == "security_level"
            for r in db.execute("PRAGMA table_info(mg_memories)")
        )
        # This column is optional in V1. Once present, it must be explicitly private.
        visible = (
            "CASE WHEN security_level='private' THEN content END AS content,security_level"
            if has_levels
            else "content"
        )
        sql = (
            "SELECT namespace,domain,path,edge_id,node_uuid FROM mg_paths WHERE namespace=?",
            (
                "SELECT id,parent_uuid,child_uuid,priority,disclosure FROM mg_edges WHERE id IN "
                "(SELECT edge_id FROM mg_paths WHERE namespace=?)"
            ),
            (
                f"SELECT id,node_uuid,{visible},deprecated,migrated_to FROM mg_memories WHERE node_uuid IN "
                "(SELECT node_uuid FROM mg_paths WHERE namespace=?) AND deprecated=0 AND migrated_to IS NULL"
            ),
            "SELECT namespace,node_uuid,keyword FROM mg_glossary_keywords WHERE namespace=?",
        )
        return {
            k: [dict(r) for r in db.execute(q, (namespace,))]
            for k, q in zip(TABLES, sql, strict=True)
        }


@dataclass
class Snapshot:
    notes: dict
    links: set
    labels: set
    skipped: Counter

    def report(self):
        return {
            "notes": len(self.notes),
            "links": len(self.links),
            "labels": len(self.labels),
            "skipped": dict(self.skipped),
            "fits": len(self.notes) <= MAX_ROWS,
        }


def _safe(label, cap=576):
    return (
        isinstance(label, str)
        and 0 < len(label) <= cap
        and label.isprintable()
        and not SECRET.search(normalize(label))
    )


def _reachable(paths, edges, allowed):
    # A descendant of a restricted or missing parent must not become directly
    # readable by URI. Permit placeholder-only structural nodes, never their text.
    dependencies, children = {}, defaultdict(set)
    for node in allowed:
        related = [edges.get(p["edge_id"]) for p in paths[node]]
        if any(
            not e or e["child_uuid"] != node or e.get("disclosure") for e in related
        ):
            continue
        parents = {e["parent_uuid"] for e in related}
        dependencies[node] = parents
        for parent in parents:
            children[parent].add(node)
    queue = deque([ROOT])
    reachable = set()
    while queue:
        parent = queue.popleft()
        for child in children[parent]:
            dependencies[child].discard(parent)
            if not dependencies[child]:
                reachable.add(child)
                queue.append(child)
    return reachable


def convert(data, namespace):
    """Only selected paths establish membership. Neither shared roots nor dangling edges do."""
    if (
        not _safe(namespace, 64)
        or not namespace.strip()
        or normalize(namespace) in {"*", "default", "public", "shared", "all"}
    ):
        raise ValueError("需要一个明确的私人命名空间")
    paths, versions, glossary = defaultdict(list), defaultdict(list), defaultdict(set)
    for p in data["mg_paths"]:
        if p["namespace"] == namespace and p["node_uuid"] != ROOT:
            paths[p["node_uuid"]].append(p)
    for row in data["mg_memories"]:
        if (
            row["node_uuid"] in paths
            and row["deprecated"] in (False, 0)
            and row["migrated_to"] is None
        ):
            versions[row["node_uuid"]].append(
                row["content"]
                if row.get("security_level", "private") == "private"
                else None
            )
    for row in data["mg_glossary_keywords"]:
        if row["namespace"] == namespace and row["node_uuid"] in paths:
            glossary[row["node_uuid"]].add(row["keyword"])
    edges = {r["id"]: r for r in data["mg_edges"]}
    if len(edges) != len(data["mg_edges"]):
        raise ValueError("重复边编号")
    allowed = {
        node
        for node, values in versions.items()
        if len(values) == 1 and _safe(values[0])
    }
    reachable = _reachable(paths, edges, allowed)
    accepted, parents = {}, []
    out = Snapshot({}, set(), set(), Counter())
    for uuid, names in sorted(paths.items()):
        active = versions[uuid]
        if len(active) != 1:
            out.skipped["ambiguous_or_missing_version"] += 1
            continue
        body = active[0]
        if (
            not _safe(body)
            or body.startswith("[auto-created:")
            or len(body.encode()) > 384
        ):
            out.skipped["unsafe_long_or_placeholder"] += 1
            continue
        if uuid not in reachable:
            out.skipped["conditional_invalid_or_unreachable"] += 1
            continue
        related = [edges[p["edge_id"]] for p in names]
        keywords = {p["path"].split("/")[-1] for p in names} | glossary[uuid]
        uris = {p["domain"] + "://" + p["path"] for p in names}
        if len(keywords | uris) > 32 or not all(_safe(k) for k in keywords | uris):
            out.skipped["unsafe_or_many_labels"] += 1
            continue
        terms = sorted({normalize(k) for k in keywords if 2 <= len(normalize(k)) <= 48})
        if not terms:
            out.skipped["no_trigger"] += 1
            continue
        key = "v1-" + hashlib.sha256(f"{namespace}\0{uuid}".encode()).hexdigest()[:24]
        priority = 2 - min(2, max(0, min(int(e.get("priority") or 0) for e in related)))
        _validate(key, terms[:8], body, priority)
        if key in out.notes:
            raise ValueError("重复节点")
        accepted[uuid] = key
        out.notes[key] = (terms[:8], body, priority)
        scoped = int(not any(e["parent_uuid"] == ROOT for e in related))
        out.labels.update((key, normalize(k), scoped) for k in uris | set(terms[8:]))
        parents.extend((e["parent_uuid"], uuid) for e in related)
    out.links = {
        (accepted[a], accepted[b]) for a, b in parents if a in accepted and a != b
    }
    return out


def apply(store, snapshot):
    """Transactional import into a clean staging profile. Exact retries are harmless."""
    if not snapshot.notes or len(snapshot.notes) > MAX_ROWS:
        raise ValueError("没有可迁移节点或超过当前容量")
    with store.connect(write=True) as db:
        present = {r[0] for r in db.execute("SELECT name FROM notes")}
        if present and present != set(snapshot.notes):
            raise ValueError("请先使用空白试验目录，不合并已有备忘")
        for name, (terms, body, priority) in snapshot.notes.items():
            _write(db, name, terms, body, priority, None, origin="V1 导入")
        for table, expected in (
            ("links", snapshot.links),
            ("legacy_labels", snapshot.labels),
        ):
            if not present:
                values = "?,?" if table == "links" else "?,?,?"
                db.executemany(
                    f"INSERT INTO {table} VALUES({values})", sorted(expected)
                )
            if {tuple(r) for r in db.execute(f"SELECT * FROM {table}")} != expected:
                raise ValueError("关系或别名不一致，已回滚")
        if not present:
            _advance(db)


def destination(home, alias, team):
    """Never route a misspelled member name into the administrator's notebook."""
    roster = Roster(team)
    if not roster.team and alias is None:
        return Store(home)
    if not roster.owner or alias not in roster.members:
        raise ValueError("多人导入需明确指定已配置的成员，包括本人")
    uid = roster.members[alias]
    if uid == roster.owner:
        return Store(home)
    return Store(home, member=principal(uid))


def _team(home):
    # Use the host loader for customized profiles when installed.
    path = home / "config.yaml"
    if path.read_bytes() == (PACKAGE / "profile.yaml").read_bytes():
        return None
    try:
        import hermes_yaml as yaml
    except ImportError:
        import yaml

    try:
        config = yaml.safe_load(path.read_text())
    except yaml.YAMLError:
        raise ValueError("无法识别多人配置") from None
    entry = config["plugins"].get("entries", {}).get("memory_lite", {})
    return entry.get("settings", {}).get("team", entry.get("config", {}).get("team"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--namespace", required=True)
    parser.add_argument(
        "--member", help="Explicit destination alias for a team profile"
    )
    parser.add_argument(
        "--apply-to", type=Path, help="Empty profile from this version of install.py"
    )
    args = parser.parse_args()
    try:
        snapshot = convert(read(args.source, args.namespace), args.namespace)
        if args.apply_to:
            check(args.apply_to)
            apply(
                destination(args.apply_to, args.member, _team(args.apply_to)), snapshot
            )
        print(json.dumps({**snapshot.report(), "applied": bool(args.apply_to)}))
    except (
        OSError,
        sqlite3.Error,
        TypeError,
        ValueError,
        KeyError,
        AttributeError,
        IndexError,
        ImportError,
    ) as exc:
        # An invalid export may contain secret values even in keys or SQL error messages.
        raise SystemExit(
            f"迁移未确认，请核对范围、格式和空白目录。错误类别 {type(exc).__name__}"
        ) from None


if __name__ == "__main__":
    main()
