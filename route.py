"""Select an explicit Hermes CLI model before a session starts, with no router LLM."""

import re
from dataclasses import dataclass

from memory_lite.store import normalize

ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"
DESIGN = re.compile(
    r"(?:让|需要|请|用|交给|调用)\s*(?:gpt[- ]?6\.3\s*)?astra|astra出马|架构(?:设计|决策|选型|重构|评审)|(?:设计|重构|评审|规划|制定|重新设计).{0,16}架构|"
    r"(?:技术|项目|产品|战略|整体)(?:路线|方向|选型)|架构层面|(?:制定|确定|规划).{0,12}方向|定方向|彻底重构|跨服务.{0,6}(?:故障|根因)|"
    r"\b(?:design|redesign|review|choose|rethink)\b.{0,50}\barchitecture\b|"
    r"\b(?:architecture decision|system design|technical roadmap)\b"
)
ROUTINE = re.compile(
    r"^(?:请|帮我|please |只需要|只要|只|仅|\s)*(?:总结|翻译|润色|整理|排版|摘要|改错字|summari[zs]e|translate|proofread)"
)
NEGATION = re.compile(
    r"(?:不要|无需|不必|不用|不需要|别|无需再|do not |don't ).{0,12}(?:架构|设计|重构|astra|architecture|redesign)"
)


@dataclass(frozen=True)
class Route:
    model: str
    effort: str
    reason: str


def choose(text, mode="auto"):
    if mode == "persistent":
        return Route(ASTRA, "persistent", "explicit")
    if mode in ("astra", "sol"):
        return (
            Route(ASTRA, "high", "explicit")
            if mode == "astra"
            else Route(SOL, "medium", "explicit")
        )
    if mode != "auto":
        raise ValueError("未知模式")
    # Look only at the task brief, never a pasted document or a fenced code block.
    brief = normalize(text[:480].split("\x60\x60\x60")[0].partition("\n\n")[0])
    if (
        not NEGATION.search(brief)
        and not ROUTINE.search(brief)
        and DESIGN.search(brief)
    ):
        return Route(ASTRA, "high", "design")
    return Route(SOL, "medium", "default")
