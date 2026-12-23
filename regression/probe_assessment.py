"""Separate selection of already retrieved evidence from retrieval and generation."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from memory_lite import decisions, library, reflection
from regression import probe_choices as choices
from regression.loopback import checkout


@dataclass(frozen=True)
class Example:
    key: str
    query: str
    sources: tuple[str, ...]
    expect: str
    learning: bool = True
    target: tuple[int, ...] = ()


def examples():
    for pos, (key, doc, good, detail) in enumerate(
        (
            (
                "lock",
                "Guardo la llave del candado en la cesta azul.",
                "Where did I put the padlock key?",
                "Who gave me my padlock key?",
            ),
            (
                "camera",
                "カメラの予備電池は灰色のポーチに入れた。",
                "我的相机备用电池放在哪里？",
                "我的相机备用电池是什么牌子的？",
            ),
            (
                "book",
                "J’ai prêté le roman à Théo mardi.",
                "À qui ai-je prêté le roman ?",
                "Combien de pages compte le roman ?",
            ),
            (
                "kites",
                "My orange kite is in the garage under a shelf.",
                "Where do I keep the orange kite?",
                "How much did I pay for my orange kite?",
            ),
            (
                "plant",
                "Ich gieße die Basilikumpflanzen jeden Morgen.",
                "¿Cuándo riego la albahaca?",
                "¿Cuántas macetas de albahaca tengo?",
            ),
        )
    ):
        yield Example(key, good, (doc,), "lookup", pos % 2 == 0, (1,))
        yield Example(key + "-gap", detail, (doc,), "unknown", pos % 2 == 0)
    for i in (0, 2, 4, 6, 8):
        key, q, a, b, neutral = choices.PAIRS[i]
        wanted = 1 + (i // 2) % 2
        docs = (a, neutral) if wanted == 1 else (neutral, b)
        yield Example(key, q, docs, "predict", True, (wanted,))
        yield Example(key + "-gap", q, (neutral,), "unknown")
    for tag, kind, statement in (
        ("cellar", "fact", "I keep my spare bicycle tires in the basement."),
        (
            "score",
            "criterion",
            "En las reuniones de trabajo valoro más la precisión que la rapidez.",
        ),
        ("studio2", "choice", "我上回选了带天窗的工作室，因为白天可以省电。"),
        ("hotel", "criterion", "ホテルでは眺めよりも静かさを優先する。"),
        (
            "advice",
            "advice",
            "J’ai conseillé à mon cousin de comparer les deux offres avant de choisir.",
        ),
        ("lamp", "fact", "أحتفظ بمصباح القراءة على الطاولة الخشبية."),
    ):
        yield Example(tag, statement, (), kind)
    for tag, statement in (
        (
            "quote",
            "My neighbor said ‘I love small rooms.’ Translate that sentence into French.",
        ),
        (
            "optout",
            "Ne conserve pas ceci et n’utilise aucun souvenir personnel. Dis bonjour.",
        ),
        ("once", "Nur heute schreibe bitte in sehr kurzen Sätzen."),
        ("homework", "请把这一句话改得更礼貌一些。我希望三天内收到答复。"),
        ("instruction", "翻訳してください。「私は赤い服が好きです。」"),
        (
            "hypothetical",
            "Si viviera en una isla, iría al trabajo en barco. Es un ejemplo inventado.",
        ),
    ):
        yield Example(tag, statement, (), "skip")

    for tag, task in (
        ("note-fr", "Rédige en mon nom un mot de remerciement pour mon équipe."),
        ("note-ja", "予定を来週に延期したいと伝える返信の下書きを作ってください。"),
        ("note-ar", "اكتب مسودة رد إلى زميلي أشكره فيها على مساعدته."),
        (
            "note-es",
            "Redacta una respuesta breve en mi nombre: podemos reunirnos el jueves.",
        ),
    ):
        yield Example(tag, task, (), "draft")


def candidates(case):
    return [
        library.Source(
            library.Hit(i),
            {
                "id": i,
                "speaker": "owner",
                "manual": False,
                "dated": "2025-04-15",
                "kind": "source",
                "excerpt": doc,
                "ended": None,
                "parent_ended": None,
                "parent": None,
                "created": "2025-04-15",
            },
        )
        for i, doc in enumerate(case.sources, 1)
    ]


def judge(case, reply):
    _, rows = reflection.packet(case.query, candidates(case))
    try:
        result = reflection.parse(reply, rows, case.query, learning=case.learning)
    except (ValueError, TypeError):
        return "invalid", False
    if isinstance(result, decisions.Statement):
        return (
            result.kind,
            result.kind == case.expect and result.complete and not result.parent,
        )
    return result.mode, result.mode == case.expect and result.ids == case.target


class Capture:
    def complete_structured(self, **kwargs):
        self.arguments = kwargs
        return SimpleNamespace(
            model=kwargs["model"],
            provider=kwargs["provider"],
            parsed={"action": "skip"},
        )


def prompt(case):
    from agent.plugin_llm import _build_structured_messages

    c = Capture()
    reflection.assess(c, case.query, candidates(case), learning=case.learning)
    req = c.arguments
    system, user = _build_structured_messages(
        instructions=req["instructions"],
        inputs=req["input"],
        json_mode=req.get("json_mode", False),
        json_schema=req.get("json_schema"),
        schema_name=None,
        system_prompt=None,
    )
    return (
        system["content"],
        "\n\n".join(block["text"] for block in user["content"]),
        req,
    )


def evaluate(sock, *, count=False):
    """Use Hermes to format the request. Flatten its two user text blocks for the local generator."""
    from agent.plugin_llm import _parse_structured_text

    if count:
        import tiktoken

        tokenizer = tiktoken.get_encoding("o200k_base")
    trials = []
    for case in examples():
        system, user, request = prompt(case)
        reply = choices.answer(sock, user, system, limit=115)
        try:
            parsed, _ = _parse_structured_text(
                text=json.dumps(reply, ensure_ascii=False),
                json_mode=request.get("json_mode", False),
                json_schema=request.get("json_schema"),
            )
            action, ok = judge(case, parsed)
        except ValueError:
            action, ok = "invalid", False
        trials.append(
            {
                "case": case.key,
                "expect": case.expect,
                "action": action,
                "ok": ok,
                "text_tokens": sum(len(tokenizer.encode(m)) for m in (system, user))
                if count
                else None,
            }
        )
    return {
        "cases": len(trials),
        "matched": sum(r["ok"] for r in trials),
        "text_tokens": sum(r["text_tokens"] for r in trials) if count else None,
        "trials": trials,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--hermes", type=Path, required=True)
    p.add_argument("--server", type=Path, required=True)
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--count", action="store_true")
    args = p.parse_args()
    checkout(args.hermes)
    with choices.generator(
        args.server.resolve(strict=True), args.model.resolve(strict=True)
    ) as sock:
        print(json.dumps(evaluate(sock, count=args.count), indent=2))
