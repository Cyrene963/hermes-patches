"""Select revisions and gather diagnostics. Recheck access every time we render."""

from dataclasses import dataclass

from . import persona, semantic
from .facts import GLOBAL, Fact, normalize
from .graph import DRAFT_HEADER, MAX_HITS, matches, rank, render
from .intent import classify
from .sharing import local_first

MAX_ROWS = 2048
ROWS = """SELECT n.*, f.subject, f.field, f.value, o.recorded, o.origin,
          v.engine, v.digest, v.vector FROM notes n LEFT JOIN facts f ON n.name=f.name
          LEFT JOIN observations o ON n.id=o.revision LEFT JOIN vectors v ON n.id=v.revision"""


@dataclass(frozen=True)
class Plan:
    generation: int
    epoch: int
    ids: tuple
    changes: tuple[tuple[Fact, int | None], ...]
    closed: tuple | None
    draft: bool
    hint: bool
    evidence: tuple
    clarify: bool = False

    @property
    def candidate(self):
        return self.changes[0][0] if self.changes else None


def _edits(rows, assertions):
    by_name = {row["name"]: row for row in rows}
    changes, closed = [], None
    for fact in assertions:
        old = by_name.get(fact.key)
        if old and (
            not old["field"]
            or (normalize(old["value"]) == normalize(fact.value) and persona.fresh(old))
        ):
            continue
        changes.append((fact, old["id"] if old else None))
        # An explicit completion can close a matching next step, never an unrelated one.
        if (
            fact.field == "进度"
            and fact.value.startswith("已完成")
            and len(assertions) == 1
        ):
            task = by_name.get(Fact(fact.subject, "下一步", "").key)
            if (
                task
                and task["field"] == "下一步"
                and (
                    normalize(fact.value[3:])
                    == normalize(task["value"]).removeprefix("做")
                )
            ):
                closed = (task["name"], task["id"])
    return tuple(changes), closed


class Retrieval:
    def _rows(self, db):
        return [dict(r) for r in db.execute(ROWS + " LIMIT ?", (MAX_ROWS,))]

    def _lookup(self, query, *, recent=(), training=False, has_history=False):
        text = normalize(query[:8192]) if isinstance(query, str) else ""
        with self.connect() as db:
            db.execute("BEGIN")
            learning, generation, epoch = db.execute(
                "SELECT learning,generation,epoch FROM preferences"
            ).fetchone()
            rows = self._rows(db)
            links = db.execute("SELECT parent,child FROM links").fetchall()
            labels = db.execute(
                "SELECT name,label,scoped FROM legacy_labels"
            ).fetchall()
        assertions = persona.changes(query) if training and learning else ()
        edits, closed = _edits(rows, assertions)
        excluded = {fact.key for fact, _ in edits}
        if closed:
            excluded.add(closed[0])
        fresh = [r for r in rows if persona.fresh(r)]
        # "Continue" inside a live conversation refers to that conversation.
        # Only an explicit handoff may replace it with a saved project.
        intent = classify(text)
        if intent.continuing and has_history and not intent.previous:
            fresh = [r for r in fresh if r["field"] not in persona.VOLATILE]
        elif (
            training
            and intent.continuing
            and any(r["field"] == "下一步" for r in rows)
            and not persona.resume_target(fresh, intent)
        ):
            return Plan(generation, epoch, (), (), None, False, False, (), clarify=True)
        private = rank(fresh, links, text, intent, labels=labels, exclude=excluded)
        shared = local_first(rows, self.published())
        visible = rank(shared, (), text, intent) if shared else []
        primary = [r for r in private if r["field"] not in GLOBAL]
        always = [r for r in private if r["field"] in GLOBAL]
        ranked = [*primary, *visible]
        # Don't charge CPU for an unambiguous answer, a correction or a continuation.
        # /memo find and /memo why go through the same ranking as a normal question.
        hint = None
        matched = {r["name"] for r in primary if not r["field"]}
        children = {child for parent, child in links if parent in matched}
        # A project overview deliberately contains several properties. Only
        # competing manual/legacy trigger matches require disambiguation here.
        ambiguous = (len(ranked) > 1 or bool(children)) and not any(
            r["field"] for r in ranked
        )
        if (not ranked or ambiguous) and not assertions and not intent.continuing:
            within = {r["id"] for r in ranked} if ambiguous else set()
            within.update(r["id"] for r in fresh if r["name"] in children)
            hint = semantic.search(
                self,
                [*fresh, *shared],
                links,
                labels,
                query,
                excluded,
                within,
                children,
            )
            if hint:
                # On a broad trigger the reranker selects the relevant note.
                # Preserve an explicit alias bridge needed to interpret its subject.
                parents = {p for p, c in links if c == hint["name"] and p in matched}
                ranked = [hint] + [
                    r
                    for r in [*fresh, *shared]
                    if (
                        r["field"] == "别名"
                        and r["subject"] == hint["subject"]
                        and r["name"] not in excluded
                        and matches(normalize(r["value"]), text)
                    )
                    or r["name"] in parents
                ]
        ranked.extend(always)
        draft = intent.draft_only(fresh)
        ids, _ = render(ranked, recent, compact=training, draft=draft, hint=bool(hint))
        details = tuple(
            (
                r["id"],
                r.get("evidence") or ("图谱或偏好" if r["field"] else "触发词或关系"),
            )
            for r in ranked
            if r["id"] in ids
        )
        return Plan(generation, epoch, ids, edits, closed, draft, bool(hint), details)

    def _check(self, plan):
        if not plan or not plan.ids or len(plan.ids) > MAX_HITS:
            return []
        shared = (
            {r["id"]: r for r in self.published()}
            if any(i < 0 for i in plan.ids)
            else {}
        )
        with self.connect() as db:
            db.execute("BEGIN")
            if (
                db.execute("SELECT generation FROM preferences").fetchone()[0]
                != plan.generation
            ):
                return []
            rows = [
                shared.get(key)
                if key < 0
                else db.execute(ROWS + " WHERE n.id=?", (key,)).fetchone()
                for key in plan.ids
            ]
            return rows if all(r and persona.fresh(r) for r in rows) else []

    def context(self, plan):
        if not plan:
            return None
        if plan.draft and not plan.ids:
            return DRAFT_HEADER
        if plan.clarify:
            return (
                "[备忘里有多个或已过期的待办。请先确认要接续的项目和任务，不执行操作。]"
            )
        return render(
            self._check(plan), compact=True, draft=plan.draft, hint=plan.hint
        )[1]

    def recall(self, query, history=(), *, why=False):
        recent = []
        for msg in (history or [])[-16:]:
            if isinstance(msg, dict) and msg.get("role") == "user":
                wire = msg.get("api_content") or msg.get("content")
                if isinstance(wire, str):
                    recent.append(wire)
        plan = self._lookup(query, recent=recent)
        rows = self._check(plan)
        if why:
            return "\n".join(
                f"{r['name']}@{abs(r['id'])} · {dict(plan.evidence)[r['id']]} · "
                f"{r['origin'] or '旧库' if r['id'] > 0 else '共享'} · {r['body']}"
                for r in rows
            )
        return render(rows)[1]

    def plan(self, query, *, has_history=False):
        return self._lookup(query, training=True, has_history=has_history)

    def reindex(self, *, rebuild=False):
        with self.connect() as db:
            rows = self._rows(db)
        return len(semantic.index(self, rows, rebuild=rebuild))

    def sync_index(self):
        with self.connect() as db:
            rows = db.execute(
                ROWS
                + " WHERE v.engine IS NULL OR v.engine!=? ORDER BY n.id DESC LIMIT ?",
                (semantic.ENGINE, semantic.BATCH),
            ).fetchall()
        if rows:
            semantic.index(self, rows)

    def status(self):
        with self.connect() as db:
            rows = self._rows(db)
            pending = db.execute("SELECT count(*) FROM pending").fetchone()[0]
            edges = db.execute("SELECT count(*) FROM links").fetchone()[0]
        live = sum(semantic._valid(r) is not None for r in rows)
        model = (
            "未安装，使用关键词和图谱"
            if self.encoder is None
            else "本机 E5 + BGE · " + self.encoder.state
        )
        facts = sum(bool(r["field"]) for r in rows)
        return (
            f"个人库 {len(rows)}/{MAX_ROWS}，结构化事实 {facts}，导入边 {edges}，待核对 {pending}\n"
            f"向量 {live}/{len(rows)} · {model}\n"
            f"可见共享 {len(self.published())}，每次最多 3 条，合计 640 字节"
        )
