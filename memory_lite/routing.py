"""Bounded, transient owner turns. Never mutate the session transcript."""

import logging
import re
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from threading import Lock

from .facts import normalize
from .intake import Inbox, Review, exact_message
from .intent import classify
from .policy import ASTRA, SOL
from .review import suggest, unresolved_rule
from .store import Plan
from .tool_text import compact
from .wire import attach, legacy_spans

LOG = logging.getLogger(__name__)
DB_ERRORS = (sqlite3.Error, OSError, RuntimeError, ValueError)

PIN_ASTRA = re.compile(
    r"(?:让|需要|请|用|交给|切换到|换成|上|\buse\s+|\bwith\s+)\s*(?:gpt[- ]?6\.3[- ]*)?astra(?![a-z0-9_])|astra\s*出马"
)
DESIGN = re.compile(
    r"架构(?:设计|决策|选型|重构|评审)|(?:设计|重构|评审|规划|制定|重新设计).{0,16}架构|"
    r"(?:技术|项目|产品|战略|整体)(?:路线|方向|选型)|架构层面|(?:制定|确定|规划).{0,12}方向|定方向|彻底重构|跨服务.{0,6}(?:故障|根因)|"
    r"\b(?:design|redesign|review|choose|rethink)\b.{0,50}\barchitecture\b|"
    r"\b(?:architecture decision|system design|technical roadmap)\b"
)
ROUTINE = re.compile(
    r"^(?:请|你|帮我|麻烦|你好,?|please |只需要|只要|先|只|仅|\s){0,8}"
    r"(?:(?:把|将)[^,。!?\n]{0,50}?)?(?:归纳|总结|翻译|润色|整理|排版|摘要|改错字|summari[zs]e|translate|proofread)"
)
PIN_SOL = re.compile(
    r"(?:用|交给|让|请|切换到|换成|上|\buse\s+|\bwith\s+)\s*(?:gpt[- ]?6\.2[- ]*)?sol(?![a-z0-9_])"
)
QUOTED = re.compile(
    r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|\x60[^\x60]*\x60|(?<!\w)\x27[^\x27]*\x27(?!\w)'
)
DENIED_MODEL = re.compile(
    r"(?:不要|不需要|不必|别|避免|禁止|无需|不想|不用|do not |don't |never |avoid )\s*"
    r"(?:(?:再|让|调用|使用|用|交给|选择|切换到|上|use|using|choose)\s*){0,3}"
    r"(?:gpt[- ]?6\.[23][- ]*)?(astra|sol)(?![a-z0-9_])"
)
NEGATION = re.compile(
    r"(?:不要|无需|不必|不用|不需要|别|避免|禁止|do not |don't )[^,。!?\n]{0,14}(?:架构|设计|重构|astra|architecture|redesign)"
)


@dataclass(frozen=True)
class Route:
    model: str
    effort: str
    reason: str


def choose(text):
    if not isinstance(text, str):
        return Route(SOL, "medium", "default")
    # Look only at the task brief, never a pasted document or a fenced code block.
    brief = normalize(re.split(r"\x60{3}|~~~|\n\s*\n", text[:480], maxsplit=1)[0])
    brief = QUOTED.sub(" ", brief)
    if "astra" in DENIED_MODEL.findall(brief):
        return Route(SOL, "medium", "default")
    brief = DENIED_MODEL.sub(" ", brief)
    if not PIN_SOL.search(brief) and (
        PIN_ASTRA.search(brief)
        or (
            not NEGATION.search(brief)
            and not ROUTINE.search(brief)
            and DESIGN.search(brief)
        )
    ):
        return Route(ASTRA, "high", "design")
    return Route(SOL, "medium", "default")


def _key(platform, session_id, turn_id):
    if not all(
        isinstance(v, str) and 0 < len(v) <= 256
        for v in (platform, session_id, turn_id)
    ):
        return None
    return platform, session_id, turn_id


def _replay(items):
    """Keep the tool loop intact while moving between models.

    Both supported Hermes releases construct history for the session default
    before calling request middleware. Never replay model-specific reasoning
    from a previous user turn. A provider-managed checkpoint cannot be
    partitioned safely, so its original request must remain untouched.
    """
    boundary = -1
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if item.get("role") == "user":
            boundary = i
    return [
        item
        for i, item in enumerate(items)
        if not (
            isinstance(item, dict)
            and item.get("type") == "reasoning"
            and (boundary < 0 or i < boundary)
        )
    ]


def _receipt_scope(platform, session_id):
    # The local gateway labels the interactive CLI's slash commands
    # "local" and model hooks "cli". Use its exact session ID for both.
    # Active tool and completion keys remain specific to their hook.
    return ("cli" if platform == "local" else platform), session_id


@dataclass(frozen=True, repr=False)
class Receipt:
    """Archive references inserted by this middleware. No chat or answer text."""

    generation: int = -1
    ids: tuple = ()
    size: int = 0
    reusable: bool = False

    def follow_up(self):
        return (self.generation, self.ids[:2]) if self.ids and self.reusable else ()


@dataclass
class Turn:
    route: Route
    plan: Plan | None = field(repr=False)
    spans: dict = field(repr=False)
    review: tuple | None = field(default=None, repr=False)
    sent: bool = False
    text_only: bool = False
    slot: Receipt | None = field(default=None, repr=False)
    archive_bytes: int = 0


class TurnRoutes:
    """One authorization, one decision and one completion per owner turn."""

    def __init__(self, store=None, reviewer=None, *, local_chat=None, auto_route=True):
        self.local_chat = local_chat
        self.auto_route = local_chat is None and auto_route is True
        self.reviewer = None if local_chat else reviewer
        self.store = store
        self._lock = Lock()
        self._active = OrderedDict()
        self._reminded = OrderedDict()
        self._recent = OrderedDict()
        self._inbox = Inbox()

    def start(self, platform, session_id, turn_id, model, message, history=()):
        key = _key(platform, session_id, turn_id)
        if not key:
            return
        with self._lock:
            self._active.pop(key, None)
            # The newest start invalidates the previous receipt, even on
            # failure or opt-out. A late completion cannot claim its slot.
            scope = _receipt_scope(platform, session_id)
            previous = self._recent.pop(scope, Receipt()).follow_up()
            slot = self._recent[scope] = Receipt()
            if len(self._recent) > 128:
                self._recent.popitem(last=False)
        text = normalize(message[:8192]) if isinstance(message, str) else ""
        restricted = False
        supported = (self.local_chat.model,) if self.local_chat else (SOL, ASTRA)
        if not isinstance(model, str) or model not in supported:
            fallback = classify(text)
            if fallback.compose or fallback.outbound:
                with self._lock:
                    self._remember(
                        key,
                        Turn(Route("", "", "unsupported"), None, {}, text_only=True),
                    )
            return
        if self.local_chat:
            route = Route(model, "", "local")
        elif model == ASTRA:
            route = Route(ASTRA, "high", "manual")
        elif self.auto_route:
            route = choose(message)
        else:
            route = Route(SOL, "medium", "fixed")
        plan = None
        if self.store and isinstance(message, str):
            try:
                active = any(
                    isinstance(m, dict) and m.get("role") == "assistant"
                    for m in history or ()
                )
                plan = self.store.plan(
                    message, has_history=active, previous=previous if active else ()
                )
                if plan.decision and plan.decision.passive:
                    with self._lock:
                        if (*key[:2], plan.decision.ids) in self._reminded:
                            plan = None
            except DB_ERRORS:
                LOG.warning("memory_lite: local lookup unavailable")
                fallback = classify(text)
                restricted = (
                    fallback.compose or fallback.outbound or fallback.continuing
                )
        else:
            restricted = classify(text).compose
        review = (
            unresolved_rule(message)
            if self.reviewer
            and plan
            and plan.generation >= 0
            and not (plan.candidate or plan.statement or plan.decision or plan.offer)
            else None
        )
        with self._lock:
            if plan and plan.generation < 0 and self._recent.get(scope) is slot:
                self._inbox.discard(scope)
            self._remember(
                key,
                Turn(
                    route,
                    plan,
                    legacy_spans(history),
                    review,
                    slot=slot,
                    text_only=restricted
                    or bool(
                        plan
                        and (
                            plan.draft
                            or plan.clarify
                            or plan.decision
                            or plan.statement
                        )
                    ),
                ),
            )

    def _remember(self, key, turn):
        self._active[key] = turn
        if len(self._active) > 128:
            self._active.popitem(last=False)

    def review(self, platform, session_id):
        if not _key(platform, session_id, "review"):
            return None
        return Review(self._inbox, _receipt_scope(platform, session_id))

    def last_read(self, platform, session_id):
        if not _key(platform, session_id, "read"):
            return None
        with self._lock:
            return self._recent.get(_receipt_scope(platform, session_id))

    def restricted(self, session_id, turn_id, *, team=False):
        """Hermes tool hooks supply task IDs but omit the platform."""
        with self._lock:
            return any(
                session_id == sid
                and turn_id == tid
                and ((team and platform == "telegram") or t.text_only)
                for (platform, sid, tid), t in self._active.items()
            )

    def finish(
        self,
        platform="",
        session_id="",
        turn_id="",
        completed=False,
        failed=False,
        interrupted=False,
        turn_exit_reason="",
        **_,
    ):
        with self._lock:
            turn = self._active.pop(_key(platform, session_id, turn_id), None)
        if (
            not self.store
            or not turn
            or not turn.sent
            or completed is not True
            or failed
            or interrupted
            or not str(turn_exit_reason).startswith("text_response")
        ):
            return
        try:
            self.store.commit(turn.plan)
            view = turn.plan.decision if turn.plan else None
            if turn.plan and turn.plan.generation >= 0 and turn.slot is not None:
                entry = self._inbox.prepare(self.store, turn.plan)
                receipt = Receipt(
                    turn.plan.generation,
                    view.ids if turn.archive_bytes else (),
                    turn.archive_bytes,
                    bool(view and not turn.plan.draft and not view.cutoff),
                )
                with self._lock:
                    scope = _receipt_scope(platform, session_id)
                    if self._recent.get(scope) is turn.slot:
                        self._recent[scope] = receipt
                        if entry:
                            self._inbox.offer(scope, entry)
            if view and view.passive and turn.archive_bytes:
                with self._lock:
                    key = (platform, session_id, turn.plan.decision.ids)
                    self._reminded[key] = True
                    self._reminded.move_to_end(key)
                    if len(self._reminded) > 128:
                        self._reminded.popitem(last=False)
            if turn.review and self.store.reserve_review(turn.plan):
                fact = suggest(self.reviewer, turn.review, model=SOL)
                if fact:
                    self.store.propose(turn.plan, fact)
        except DB_ERRORS:
            LOG.warning("memory_lite: change not confirmed, check /memo list")

    def rewrite(
        self,
        request,
        platform="",
        session_id="",
        turn_id="",
        model="",
        provider="",
        api_mode="",
        base_url="",
        **_,
    ):
        if (
            not isinstance(request, dict)
            or request.get("model") != model
            or request.get("previous_response_id")
            or request.get("context_management")
        ):
            return None
        field = "input"
        if self.local_chat:
            if not self.local_chat.accepts(
                request, model, provider, api_mode, base_url
            ):
                return None
            field = "messages"
        elif (
            model not in (SOL, ASTRA)
            or provider != "openai-codex"
            or api_mode != "codex_responses"
        ):
            return None
        with self._lock:
            turn = self._active.get(_key(platform, session_id, turn_id))
        if (
            turn is None
            or turn.route.reason == "unsupported"
            or (turn.route.reason == "manual") != (model == ASTRA)
        ):
            return None
        reasoning = request.get("reasoning", {})
        automatic = (
            model == SOL
            and isinstance(reasoning, dict)
            and reasoning.get("effort") in (None, "medium")
            and not reasoning.get("experimental")
        )
        output = dict(request)
        if field in request:
            items = request[field]
            if not isinstance(items, list) or any(
                isinstance(item, dict) and item.get("type") == "compaction"
                for item in items
            ):
                return None
            if automatic:
                items = _replay(items)
            context = None
            if self.store:
                try:
                    context = self.store.context(turn.plan)
                except DB_ERRORS:
                    LOG.warning("memory_lite: skipped unavailable context")
            # In a draft keep all examples before the owner's actual facts
            # and instructions, including when the input contains an image.
            output[field] = attach(
                items, turn.spans, context, first=bool(turn.plan and turn.plan.draft)
            )
            # attach() copies the current user item only when it adds context.
            # Cleaning an older replay or seeing a preexisting identical suffix
            # is not an insertion. One turn may involve several provider calls.
            for i in reversed(range(len(items))):
                if not isinstance(items[i], dict) or items[i].get("role") != "user":
                    continue
                with self._lock:
                    turn.sent = True
                    if (
                        turn.plan
                        and turn.plan.offer
                        and not exact_message(items[i], turn.plan.offer.quote)
                    ):
                        turn.plan = replace(turn.plan, offer=None)
                    if (
                        context
                        and turn.plan
                        and turn.plan.decision
                        and turn.plan.decision.ids
                        and output[field][i] is not items[i]
                    ):
                        turn.archive_bytes = len(context.encode())
                break
        if not self.local_chat and "tools" in request:
            output["tools"] = compact(request["tools"])
        if automatic and turn.route.model == ASTRA:
            output.update(
                model=ASTRA, reasoning={**reasoning, "effort": turn.route.effort}
            )
        if output == request:
            return None
        return {"request": output, "source": "memory_lite", "reason": turn.route.reason}
