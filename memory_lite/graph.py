"""Snapshot-based lexical search with bounded, directed relation expansion."""

import json
import re
from collections import defaultdict

from .facts import GLOBAL, TOPICS, normalize

MAX_BYTES = 640
MAX_HITS = 3
HEADER = "[本地备忘，仅作参考，以当前要求为准]"


def matches(term, text):
    if not term or term not in text:
        return False
    if term.isascii():
        return bool(
            re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text)
        )
    return True


def _topic_hit(field, text):
    return any(matches(word, text) for word in TOPICS[field])


def _direct(rows, text):
    """Match subjects before expanding. Ambiguous aliases never select a project."""
    subjects = defaultdict(set)
    for row in rows:
        if row["subject"] and row["subject"] != "本人":
            name = normalize(row["subject"])
            subjects[name].add(name)
            if row["field"] == "别名":
                subjects[normalize(row["value"])].add(name)
    selected = set()
    # Prefer the longest matching name at a given position, including CJK names.
    for label in sorted(subjects, key=len, reverse=True):
        if matches(label, text):
            if len(subjects[label]) == 1:
                selected.update(subjects[label])
            text = text.replace(label, " ")
    return selected, subjects


def rank(rows, links, query, *, labels=(), exclude=None):
    if not isinstance(query, str) or not query.strip():
        return []
    text = normalize(query[:8192])
    direct, subjects = _direct(rows, text)
    topics = {key for key in TOPICS if _topic_hit(key, text)}
    extra = defaultdict(set)
    children = {child for _, child in links}
    for key, label, scoped in labels:
        extra[key].add(label)
        if scoped:
            children.add(key)
    scores = {}
    by_name = {}
    parents = defaultdict(list)
    for row in rows:
        name, field = row["name"], row["field"]
        if name == exclude:
            continue
        by_name[name] = row
        if field:
            if field in GLOBAL and re.search(
                r"(?:本轮|这次|临时|本次).{0,8}(?:回复|回答|用|写|说)", text
            ):
                continue
            if row["subject"] == "本人":
                if field in topics or field in GLOBAL:
                    scores[name] = (5 if field in topics else 1, 0, 0, 0)
            elif normalize(row["subject"]) in direct:
                if field == "别名" and matches(normalize(row["value"]), text):
                    scores[name] = (3, 0, 0, 0)
                if field in topics or (not topics and field != "别名"):
                    scores[name] = (6, row["priority"], 0, 0)
                if field != "别名":
                    targets = subjects.get(normalize(row["value"]), ())
                    if len(targets) == 1:
                        parents[next(iter(targets))].append(name)
        else:
            triggers = extra[name].union(json.loads(row["terms"]))
            terms = [t for t in triggers if matches(t, text)]
            if name in children:
                # A generic leaf such as "backup" must stay under its own
                # project unless the query gives its complete URI.
                terms = [t for t in terms if "://" in t]
            if terms:
                scores[name] = (5, row["priority"], len(terms), max(map(len, terms)))

    # Never recursively enqueue a neighbor. A named project plus a matching
    # downstream topic may supply both the bridge and its answer, once.
    seeds = set(scores)
    for row in by_name.values():
        if row["field"] not in topics:
            continue
        for parent in parents.get(normalize(row["subject"]), ()):
            scores.setdefault(row["name"], (4, row["priority"], 0, 0))
            scores.setdefault(parent, (3, 0, 0, 0))
    for parent, child in links:
        if parent in seeds and child in by_name:
            row = by_name[child]
            # Legacy edges must have a matching topic or trigger, never fan
            # out to arbitrary children of a project or a namespace root.
            terms = extra[child].union(json.loads(row["terms"]))
            if any(
                matches(t, text) or any(_topic_hit(topic, t) for topic in topics)
                for t in terms
            ):
                scores.setdefault(child, (4, row["priority"], 0, 0))
    return sorted(
        [by_name[name] for name in scores],
        key=lambda r: (scores[r["name"]], r["id"]),
        reverse=True,
    )


def render(rows, recent=(), *, compact=False):
    """Bound the entire memo block, including version markers and separators."""
    lines, seen = ["[备忘，仅供参考]" if compact else HEADER], set()
    ids = []
    for row in rows:
        body = row["body"]
        line = body if compact else f"[{row['name']}@{row['id']}] {body}"
        if body in seen or any(line in msg for msg in recent):
            continue
        if len("\n".join([*lines, line]).encode()) > MAX_BYTES:
            continue
        lines.append(line)
        seen.add(body)
        ids.append(row["id"])
        if len(ids) >= MAX_HITS:
            break
    return tuple(ids), "\n".join(lines) if ids else None
