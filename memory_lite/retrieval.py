"""Select revisions and gather diagnostics. Recheck access every time we render."""

from dataclasses import dataclass, replace

from . import decisions, i18n, library, persona, reflection, semantic, signals
from .facts import GLOBAL, Fact, normalize
from .graph import draft_header, matches, rank, render
from .i18n import label
from .i18n import text as tx
from .intent import PRIVATE_TURN, classify
from .policy import DEEP_BYTES, DEEP_HITS, MAX_BYTES, MAX_HITS
from .sharing import local_first

MAX_ROWS = 2048
ROWS = """SELECT n.*, f.subject, f.field, f.value, o.recorded, o.origin,
          v.engine, v.digest, v.vector FROM notes n LEFT JOIN facts f ON n.name=f.name
          LEFT JOIN observations o ON n.id=o.revision LEFT JOIN vectors v ON n.id=v.revision"""


@dataclass(frozen=True)
class Plan:
    generation: int
    epoch: int
    ids: tuple = ()
    changes: tuple[tuple[Fact, int | None], ...] = ()
    closed: tuple | None = None
    draft: bool = False
    hint: bool = False
    evidence: tuple = ()
    clarify: bool = False
    statement: decisions.Statement | None = None
    decision: reflection.View | None = None
    preferences_only: bool = False
    language: str = "zh"
    offer: decisions.Statement | None = None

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

    def _lookup(
        self,
        query,
        *,
        recent=(),
        training=False,
        has_history=False,
        screen,
    ):
        text = normalize(query[:8192]) if isinstance(query, str) else ""
        intent = classify(text)
        with self.connect() as db:
            db.execute("BEGIN")
            state = decisions.controls(db)
            generation, epoch = state.generation, state.epoch
            language = i18n.selected(db, self.language)
            # A change in permission during the unlocked inference cannot
            # switch this message into a different learner or paid reviewer.
            if (training and state.paused) or (
                screen.epoch is not None and screen.epoch != epoch
            ):
                return Plan(
                    -1, -1, draft=intent.compose or intent.outbound, language=language
                )
            local_capture = training and state.local_writer
            rows = self._rows(db)
            links = db.execute("SELECT parent,child FROM links").fetchall()
            labels = db.execute(
                "SELECT name,label,scoped FROM legacy_labels"
            ).fetchall()
        assertions = persona.changes(query) if local_capture else ()
        edits, closed = _edits(rows, assertions)
        excluded = {fact.key for fact, _ in edits}
        if closed:
            excluded.add(closed[0])
        fresh = [r for r in rows if persona.fresh(r)]
        # "Continue" inside a live conversation refers to that conversation.
        # Only an explicit handoff may replace it with a saved project.
        if intent.continuing and has_history and not intent.previous:
            fresh = [r for r in fresh if r["field"] not in persona.VOLATILE]
        elif (
            training
            and intent.continuing
            and any(r["field"] == "下一步" for r in rows)
            and not persona.resume_target(fresh, intent)
        ):
            return Plan(generation, epoch, clarify=True, language=language)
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
                vector=screen.vector,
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
        with i18n.use(language):
            ids, _ = render(
                ranked, recent, compact=training, draft=draft, hint=bool(hint)
            )
        details = tuple(
            (
                r["id"],
                r.get("evidence")
                or label("图谱或偏好" if r["field"] else "触发词或关系"),
            )
            for r in ranked
            if r["id"] in ids
        )
        preferences_only = bool(ids) and set(ids) <= {r["id"] for r in always}
        return Plan(
            generation,
            epoch,
            ids,
            edits,
            closed,
            draft,
            bool(hint),
            details,
            preferences_only=preferences_only,
            language=language,
            offer=reflection.offer(query, screen)
            if training and state.suggesting and self.member is None and not draft
            else None,
        )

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

    def _decision(self, plan):
        if self.member is not None:
            return None
        with self.connect() as db:
            db.execute("BEGIN")
            if (
                db.execute("SELECT generation FROM preferences").fetchone()[0]
                != plan.generation
            ):
                return draft_header() if plan.draft else None
            style = ""
            if plan.preferences_only and not plan.draft:
                preferences = db.execute(
                    ROWS + " WHERE n.id IN (" + ",".join("?" * len(plan.ids)) + ")",
                    plan.ids,
                ).fetchall()
                style = "\n".join(
                    r["body"]
                    for r in preferences
                    if r["field"] in GLOBAL and persona.fresh(r)
                )
            elif plan.draft and plan.ids and plan.decision.mode == "draft":
                row = db.execute(
                    ROWS
                    + " WHERE n.id=? AND f.subject='本人' AND f.field LIKE '写作风格%'",
                    (plan.ids[0],),
                ).fetchone()
                if row:
                    style = "Draft style · " + row["value"]
            return reflection.context(db, plan.decision, draft=plan.draft, style=style)

    def context(self, plan):
        if not plan:
            return None
        # Planning and wire rendering can run on different threads. A locale
        # change must not alter the bytes reserved for an in-flight turn.
        with i18n.use(plan.language):
            if plan.decision:
                return self._decision(plan)
            if plan.draft and not plan.ids:
                return draft_header()
            if plan.clarify:
                return tx(
                    "[Ambiguous or expired tasks. Clarify which project and task to resume before acting.]",
                    "[备忘里有多个或已过期的待办。请先确认要接续的项目和任务，不执行操作。]",
                )
            return render(
                self._check(plan), compact=True, draft=plan.draft, hint=plan.hint
            )[1]

    def _preview_archive(self, query, plan, vector):
        """Reproduce the local read path without spending a review or saving data."""
        if self.member is not None or not reflection.safe(query):
            return None
        with self.connect() as db:
            if not db.execute(
                "SELECT 1 FROM documents WHERE speaker='owner' LIMIT 1"
            ).fetchone():
                return None
            mode = decisions.controls(db).archive_mode
            if mode == "off":
                return tx(
                    "Automatic archive lookup is disabled. Use /memo search for a manual lookup.",
                    "档案自动读取已关闭或暂停。手动查找用 /memo search。",
                )
        if self.encoder is None:
            return tx(
                "No local encoder. Use /memo search for text search.",
                "未安装本机语义模型，可用 /memo search 手动检索。",
            )
        sources = library.search(
            self, query, plan.generation, thorough=False, vector=vector
        )
        if not sources:
            return None
        local, skipped = reflection.local_view(
            self, plan, query, sources, vector=vector
        )
        title = tx("Archive read preview", "档案只读预览")
        if local and local.mode == "consider":
            title += tx(" · Possible preference", " · 可能相关的偏好")
        elif local and local.mode == "analogy":
            title += tx(
                " · Possible analogy from a previous decision", " · 可供类比的旧决定"
            )
        if skipped:
            labels = ", ".join(f"d{k}" for k in skipped)
            title += tx(
                f" · Skipped {labels}. Check whose preference it is and who is choosing.",
                f" · 跳过 {labels}。请核对这是谁的偏好、在为谁选择。",
            )
        if mode in ("on", "auto"):
            title += tx(
                " · Sol was not called and may select differently",
                " · 未调用 Sol，复核结果可能不同",
            )
        selected = ()
        if local:
            view = reflection.complete(self, plan.generation, local, draft=plan.draft)
            if not view:
                return None
            outgoing = self.context(replace(plan, decision=view))
            if not outgoing:
                return None
            if view.ids:
                selected = view.ids
                title += " · " + ", ".join(f"d{k}" for k in view.ids)
            else:
                title += tx(
                    " · The linked evidence exceeds the budget. No quote attached.",
                    " · 关联材料超出预算，不附加原文。",
                )
            size = len(outgoing.encode())
            title += tx(f" · {size} bytes", f" · {size} 字节")
        else:
            title += tx(
                " · No eligible match. No quote attached.",
                " · 候选未通过筛选，不附加原文。",
            )
        details = library.explain(self, plan.generation, sources, selected)
        return title + "\n" + details if details else None

    def _screen(self, query):
        """Before any automatic lookup. Manual search and saving remain explicit."""
        if not isinstance(query, str):
            return signals.Screen()
        if PRIVATE_TURN.search(normalize(query[:8192])):
            return signals.Screen(withhold=True)
        if not signals.supported(self.encoder, query) or not reflection.safe(query):
            return signals.Screen()
        # Respect pause without sending the message even to the local worker.
        # Check again inside _lookup after inference, before reading any notes.
        with self.connect() as db:
            state = decisions.controls(db)
            if state.paused:
                return signals.Screen(withhold=True)
        return replace(
            signals.screen(
                self.encoder, query, suggest=state.suggesting and self.member is None
            ),
            epoch=state.epoch,
        )

    def recall(self, query, history=(), *, why=False):
        check = self._screen(query) if why else signals.Screen()
        if check.withhold:
            return tx(
                "Automatic memory skipped. Check /memo deep or use /memo search for a manual lookup.",
                "本轮会跳过自动记忆。状态见 /memo deep，手动检索用 /memo search。",
            )
        recent = []
        for msg in (history or [])[-16:]:
            if isinstance(msg, dict) and msg.get("role") == "user":
                wire = msg.get("api_content") or msg.get("content")
                if isinstance(wire, str):
                    recent.append(wire)
        plan = self._lookup(query, recent=recent, screen=check)
        rows = self._check(plan)
        if why:
            notes = [
                f"{r['name']}@{abs(r['id'])} · {dict(plan.evidence)[r['id']]} · "
                f"{label(r['origin'] or '旧库' if r['id'] > 0 else '共享')} · {r['body']}"
                for r in rows
            ]
            if not rows or plan.preferences_only or plan.hint:
                preview = self._preview_archive(query, plan, check.vector)
                if preview:
                    notes.append(preview)
            return "\n".join(notes) or None
        if not rows:
            return library.preview(self, query)
        return render(rows)[1]

    def plan(self, query, *, has_history=False, previous=()):
        check = self._screen(query)
        if check.withhold:
            intent = classify(normalize(query[:8192]))
            return Plan(
                -1, -1, draft=intent.compose or intent.outbound, language=self.language
            )
        plan = self._lookup(query, training=True, has_history=has_history, screen=check)
        if (
            self.member is not None
            or plan.generation < 0
            or plan.candidate
            or plan.clarify
        ):
            return plan
        insight = reflection.select(self, plan, query, previous, vector=check.vector)
        if isinstance(insight, decisions.Statement):
            return replace(plan, statement=insight, ids=(), evidence=(), hint=False)
        if insight and (insight.mode == "skip" or plan.draft and insight.passive):
            # Opt-outs cover the legacy notebook too. An unsolicited nudge
            # must never appear in a draft or erase its tool restrictions.
            return replace(
                plan,
                ids=(),
                evidence=(),
                hint=False,
                preferences_only=False,
                offer=None,
            )
        if not insight or (
            insight.mode == "unknown" and plan.ids and not plan.preferences_only
        ):
            return plan
        draft = plan.draft or insight.mode == "draft"
        view = reflection.complete(self, plan.generation, insight, draft=draft)
        return replace(plan, decision=view, draft=draft)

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
            state = decisions.controls(db)
            rows = self._rows(db)
            pending = db.execute("SELECT count(*) FROM pending").fetchone()[0]
            edges = db.execute("SELECT count(*) FROM links").fetchone()[0]
            extra = ""
            if self.member is None:
                n = db.execute("SELECT count(*) FROM documents").fetchone()[0]
                num = db.execute(
                    "SELECT count(*) FROM archive_vectors WHERE engine=?",
                    (semantic.ENGINE,),
                ).fetchone()[0]
                new = db.execute("SELECT count(*) FROM proposals").fetchone()[0]
                mode, cap, used = state.mode, state.cap, state.used
                extra = tx(
                    f"\nArchive {n}/100000 · indexed {num} · pending quotes {new}"
                    f"\nDeep memory {mode} · {used}/{cap} attempts today (UTC) · up to {DEEP_HITS} items, {DEEP_BYTES} bytes for analysis",
                    f"\n档案 {n}/100000，已建向量 {num}，待核对原话 {new}"
                    f"\n深度记忆 {mode} · 今日尝试 {used}/{cap} UTC · 深度对照最多 {DEEP_HITS} 条、{DEEP_BYTES} 字节",
                )
        live = sum(semantic._valid(r) is not None for r in rows)
        model = (
            tx("Not installed, using text and graph search", "未安装，使用关键词和图谱")
            if self.encoder is None
            else tx("Local E5 + BGE · ", "本机 E5 + BGE · ") + label(self.encoder.state)
        )
        if getattr(self.encoder, "multilingual", False):
            model += " · BGE v2-m3"
        facts = sum(bool(r["field"]) for r in rows)
        shared = len(self.published())
        return (
            tx(
                f"Notes {len(rows)}/{MAX_ROWS} · facts {facts} · links {edges} · pending {pending}\n"
                f"Vectors {live}/{len(rows)} · {model}\n"
                f"Shared {shared} · up to {MAX_HITS} items, {MAX_BYTES} bytes per ordinary turn",
                f"个人库 {len(rows)}/{MAX_ROWS}，结构化事实 {facts}，导入边 {edges}，待核对 {pending}\n"
                f"向量 {live}/{len(rows)} · {model}\n"
                f"可见共享 {shared}，每次最多 {MAX_HITS} 条，合计 {MAX_BYTES} 字节",
            )
            + extra
            + i18n.limitations(state)
        )
