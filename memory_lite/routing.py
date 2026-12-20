"""Decide once per owner turn, before tools run. Never store prompts or mutate the session."""

import re
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

from .store import normalize

ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"
PIN_ASTRA = re.compile(
    r"(?:让|需要|请|用|交给|调用|\buse\s+|\bwith\s+)\s*(?:gpt[- ]?6\.3[- ]*)?astra(?![a-z0-9_])|astra\s*出马"
)
DESIGN = re.compile(
    r"架构(?:设计|决策|选型|重构|评审)|(?:设计|重构|评审|规划|制定|重新设计).{0,16}架构|"
    r"(?:技术|项目|产品|战略|整体)(?:路线|方向|选型)|架构层面|(?:制定|确定|规划).{0,12}方向|定方向|彻底重构|跨服务.{0,6}(?:故障|根因)|"
    r"\b(?:design|redesign|review|choose|rethink)\b.{0,50}\barchitecture\b|"
    r"\b(?:architecture decision|system design|technical roadmap)\b"
)
ROUTINE = re.compile(
    r"^(?:请|帮我|please |只需要|只要|只|仅|\s)*(?:总结|翻译|润色|整理|排版|摘要|改错字|summari[zs]e|translate|proofread)"
)
PIN_SOL = re.compile(
    r"(?:只用|用|交给|调用|让|请)\s*(?:gpt[- ]?6\.2[- ]*)?sol(?![a-z0-9_])|\b(?:use|with)\s+(?:gpt[- ]?6\.2[- ]*)?sol(?![a-z0-9_])"
)
NEGATION = re.compile(
    r"(?:不要|无需|不必|不用|不需要|别|无需再|do not |don't ).{0,12}(?:架构|设计|重构|astra|architecture|redesign)"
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
    if (
        not PIN_SOL.search(brief)
        and not NEGATION.search(brief)
        and (
            PIN_ASTRA.search(brief)
            or (not ROUTINE.search(brief) and DESIGN.search(brief))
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
    if not isinstance(items, list):
        return items
    boundary = -1
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if item.get("type") == "compaction":
            return None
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


class TurnRoutes:
    """Bounded decisions for authorized turns, shared by hook worker threads."""

    def __init__(self):
        self._lock = Lock()
        self._active = OrderedDict()

    def start(self, platform, session_id, turn_id, model, message):
        key = _key(platform, session_id, turn_id)
        if not key:
            return
        route = choose(message) if model == SOL else None
        with self._lock:
            self._active.pop(key, None)
            if route:
                self._active[key] = route
                if len(self._active) > 128:
                    self._active.popitem(last=False)

    def finish(self, platform="", session_id="", turn_id="", **_):
        with self._lock:
            self._active.pop(_key(platform, session_id, turn_id), None)

    def rewrite(
        self,
        request,
        platform="",
        session_id="",
        turn_id="",
        model="",
        provider="",
        api_mode="",
        **_,
    ):
        """Use Hermes' llm_request contract. The same model handles the whole tool loop."""
        if model != SOL or not isinstance(request, dict) or request.get("model") != SOL:
            return None
        with self._lock:
            route = self._active.get(_key(platform, session_id, turn_id))
        if (
            route is None
            or request.get("previous_response_id")
            or request.get("context_management")
        ):
            return None
        if provider != "openai-codex" or api_mode != "codex_responses":
            return None
        reasoning = request.get("reasoning", {})
        if (
            not isinstance(reasoning, dict)
            or reasoning.get("effort") not in (None, "medium")
            or reasoning.get("experimental")
        ):
            return None
        output = dict(request)
        if "input" in request:
            items = _replay(request["input"])
            if items is None:
                return None
            output["input"] = items
        if route.model == ASTRA:
            output.update(
                model=route.model, reasoning={**reasoning, "effort": route.effort}
            )
        elif output == request:
            return None
        return {"request": output, "source": "memory_lite", "reason": route.reason}
