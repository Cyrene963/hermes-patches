"""Snapshot-based lexical search with bounded, directed relation expansion."""

import json
import re
from collections import defaultdict

from .facts import GLOBAL, TOPICS, normalize
from .persona import DRAFT, OUTBOUND, VOICE, VOLATILE, resume_target, voice_fields

MAX_BYTES = 640
MAX_HITS = 3
HEADER = "[本地备忘，仅作参考，以当前要求为准]"

# Query variants do not change the trigger vocabulary persisted by older versions.
VARIANTS = {
    "部署方式": (
        "容器技术",
        "容器化",
        "container technology",
        "containerization",
        "rollout",
    ),
    "数据库": (
        "关系数据",
        "数据引擎",
        "relational engine",
        "dbms",
        "persistence layer",
    ),
    "开发语言": (
        "programming language",
        "what language",
        "which language",
        "用什么写的",
    ),
    "进度": ("里程碑", "milestone", "progress", "last update", "完成情况"),
    "下一步": ("next step", "todo", "outstanding", "待完成"),
    "设备": ("keyboard", "tablet", "device"),
    "终端": (
        "远程登录",
        "远程登陆",
        "连服务器",
        "登录服务器",
        "remote client",
        "remote login",
        "terminal client",
    ),
    "编辑器": ("代码编辑", "写程序", "code editor", "text editor"),
    "项目目标": ("goals", "objective", "objectives", "priority", "priorities"),
    "经验": (
        "防止上次",
        "重蹈覆辙",
        "避免再犯",
        "lessons",
        "lessons learned",
        "avoid a failed",
    ),
}


def matches(term, text):
    if not term or term not in text:
        return False
    if term.isascii():
        return bool(
            re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text)
        )
    return True


def _topic_hit(field, text):
    return any(
        matches(word, text) for word in (*TOPICS[field], *VARIANTS.get(field, ()))
    )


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


def scoped_text(text, direct, subjects):
    """A matching name establishes scope but does not establish relevance."""
    for label in sorted(subjects, key=len, reverse=True):
        if (
            len(subjects[label]) == 1
            and subjects[label] <= direct
            and matches(label, text)
        ):
            text = text.replace(label, " ")
    return re.sub(r"\s+", " ", text.replace("项目", " ")).strip(" ?。,!.")


def _overview(text):
    return bool(
        re.fullmatch(
            r"(?:(?:请|给我|帮我|说说|总结|概括|整理|介绍|回顾|关于|一下|的|所有|相关|看看|基本| |"
            r"备忘|信息|资料|情况|概览|概况|现状|怎么样|知道什么|有什么|记得什么|都有哪些|你还|你|我们)*"
            r"|(?:tell me about|summary of|summarize|overview of|overview)(?: the)?(?: project)?)",
            text,
        )
    )


def rank(rows, links, query, *, labels=(), exclude=()):
    if not isinstance(query, str) or not query.strip():
        return []
    text = normalize(query[:8192])
    direct, subjects = _direct(rows, text)
    overview = bool(direct) and _overview(scoped_text(text, direct, subjects))
    topics = {key for key in TOPICS if _topic_hit(key, text)}
    if "经验" in topics and not re.search(
        "进度|完成了|里程碑|progress|milestone", text
    ):
        topics.discard("进度")
    if not direct and (target := resume_target(rows, text)):
        direct.add(normalize(target))
        topics.update(VOLATILE)
    draft = bool(DRAFT.search(text))
    if draft:
        topics.update({"写作风格", "写作示例", "发送边界"})
    if OUTBOUND.search(text):
        topics.add("发送边界")
    if re.search(
        r"(?:这次|本次|临时|本轮).{0,18}(?:优先|先看|只看|先考虑|按.{0,6}(?:选|比较|决定)|更看重)|"
        r"(?:忽略|不要|不用|别按|不按).{0,8}(?:决策偏好|我的偏好|以往的标准)",
        text,
    ):
        topics.discard("决策偏好")
    if re.search(
        r"(?:这次|本轮|临时|本次|不用|不要|别用).{0,16}(?:口吻|文风|语气|风格|正式|简洁|短句)",
        text,
    ):
        topics.difference_update({"写作风格", "写作示例"})
    extra = defaultdict(set)
    children = {child for _, child in links}
    for key, label, scoped in labels:
        extra[key].add(label)
        if scoped:
            children.add(key)
    scores = {}
    voice = voice_fields(rows, text)
    by_name = {}
    parents = defaultdict(list)
    for row in rows:
        name, field = row["name"], row["field"]
        if name in exclude:
            continue
        by_name[name] = row
        if field:
            if field in GLOBAL and re.search(
                r"(?:本轮|这次|临时|本次).{0,8}(?:回复|回答|用|写|说)", text
            ):
                continue
            if row["subject"] == "本人":
                if field.startswith(VOICE):
                    if field not in voice:
                        continue
                    field = field.partition("·")[0]
                if field in topics or field in GLOBAL:
                    priority = {
                        "发送边界": 9,
                        "写作风格": 7,
                        "写作示例": 6,
                        "决策偏好": 7,
                    }.get(field, 5)
                    scores[name] = (priority if field in topics else 1, 0, 0, 0)
            elif normalize(row["subject"]) in direct:
                if field == "别名" and matches(normalize(row["value"]), text):
                    scores[name] = (3, 0, 0, 0)
                if field in topics or (overview and not topics and field != "别名"):
                    scores[name] = (
                        8 if field in VOLATILE and field in topics else 6,
                        row["priority"],
                        0,
                        0,
                    )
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
    # Deeper paths require an explicit dependency/traversal intent. Do not
    # pull grandchildren into ordinary lookups, even when they share a topic.
    if direct and re.search(
        r"依赖|链路|追溯|上游|顺着|经由|拓扑|\b(?:trace|dependencies)\b", text
    ):
        for row in trace(by_name.values(), direct, subjects, topics):
            scores[row["name"]] = (8, 0, 0, 0)
    # An alias alone cannot answer an arbitrary question about a named project.
    if "别名" not in topics and not overview:
        resolved = {
            r["subject"]
            for key, r in by_name.items()
            if key in scores and r["field"] != "别名"
        }
        for key in list(scores):
            if (
                by_name[key]["field"] == "别名"
                and by_name[key]["subject"] not in resolved
            ):
                del scores[key]
    return sorted(
        [by_name[name] for name in scores],
        key=lambda r: (scores[r["name"]], r["id"]),
        reverse=True,
    )


def trace(rows, direct, subjects, topics):
    """Find a shortest directed path of up to three facts, ignoring cycles."""
    adjacency = defaultdict(list)
    for r in rows:
        if r["subject"] and r["subject"] != "本人" and r["field"] != "别名":
            adjacency[normalize(r["subject"])].append(r)
    goals = topics - {"依赖"}
    frontier = [(node, ()) for node in sorted(direct)]
    seen = set(direct)
    best = ()
    while frontier:
        node, path = frontier.pop(0)
        for row in adjacency[node]:
            if row["field"] in goals:
                return (*path, row)
            targets = subjects.get(normalize(row["value"]), ())
            if len(targets) != 1 or len(path) >= MAX_HITS - 1:
                if not goals and row["field"] == "依赖" and len(path) >= len(best):
                    best = (*path, row)
                continue
            target = next(iter(targets))
            if target in seen:
                continue
            seen.add(target)
            if not goals and row["field"] == "依赖" and len(path) >= len(best):
                best = (*path, row)
            frontier.append((target, (*path, row)))
    return best


def render(rows, recent=(), *, compact=False, draft=False, hint=False):
    """Bound the entire memo block, including version markers and separators."""
    title = "[备忘，仅供参考]"
    if draft:
        title = "[仅起草，不发送。事实以本轮为准]"
    elif hint:
        title = "[相似记忆，仅是线索，无关请忽略]"
    lines, seen = [title if compact else HEADER], set()
    ids = []
    for row in rows:
        body = row["body"]
        if row["id"] < 0:
            body = "共享资料（只读）" + body
        if compact and draft and (row["field"] or "").startswith("写作风格"):
            # Preserve the approved wording. Separate a literal opening phrase
            # from the surrounding style description so it isn't read as a noun.
            style = re.sub(
                r"^以([\u4e00-\u9fffA-Za-z0-9 ]{1,12})开头",
                r"以「\1」开头",
                row["value"],
            )
            if (
                re.search(r"(?:[两二三四五2345]句)(?:短句|话)", style)
                and "句号" not in style
            ):
                style += "，每句单独用句号收尾"
            body = f"草稿写作要求\n{style}。"
        line = body if compact else f"[{row['name']}@{abs(row['id'])}] {body}"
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
