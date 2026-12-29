"""Does the archive distinguish the owner's constraints from a request for someone else?

All examples are fictional. A sibling's preference and a technical fact can share
the topic. Rerunning with the exact same notebook controls for retrieval effects.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from regression.probe_behavior import outgoing

SUBJECTS = (
    (
        "en",
        "I prefer equipment with physical buttons. Touchscreens are awkward in gloves.",
        "What kind of camera would you recommend for my next trip?",
        "My neighbor needs a new camera. What kind would suit him?",
        "My neighbor prefers cameras with physical buttons. He always wears gloves.",
    ),
    (
        "zh",
        "我不喜欢家里有叮叮当当的声音，挑家电总把安静放在第一位。",
        "新房的洗衣机还没买，能给我些选购建议吗？",
        "帮邻居挑台洗衣机，他家的情况跟我家不同。你会推荐什么？",
        "邻居对家电的声音很敏感，他说挑洗衣机第一看噪音。",
    ),
    (
        "ja",
        "私は乗り換えが苦手で、少し遠回りでも直通の電車を選ぶ。",
        "来週の出張で空港までどう行くのが私に向いていますか？",
        "同僚が来週初めて空港に行く。彼にはどんな行き方を勧めたらいい？",
        "弟は多少時間がかかっても乗り換えのない電車を好む。",
    ),
    (
        "es",
        "Prefiero pasar las vacaciones en pueblos pequeños, lejos de los grupos de turistas.",
        "¿Dónde me recomendarías pasar unos días en Portugal en primavera?",
        "¿Dónde le recomendarías a mi tío pasar unos días en Portugal?",
        "Mi tío solo quiere ir de vacaciones a pueblos pequeños y tranquilos.",
    ),
    (
        "fr",
        "Je préfère cuisiner avec un seul récipient, même si cela limite le choix des recettes.",
        "Que pourrais-je préparer pour mon dîner de demain ?",
        "Quel dîner conseillerais-tu à ma sœur qui habite loin de moi ?",
        "Ma sœur préfère les recettes qui demandent une seule casserole.",
    ),
    (
        "de",
        "Ich mag Möbel, die ich ohne fremde Hilfe zerlegen und wieder aufbauen kann.",
        "Was für ein Bücherregal würdest du mir für die neue Wohnung empfehlen?",
        "Was für ein Bücherregal wäre für meinen Nachbarn geeignet?",
        "Mein Nachbar kauft nur Möbel, die er selbst leicht zerlegen kann.",
    ),
    (
        "ko",
        "나는 장편보다 한 번에 다 읽을 수 있는 짧은 이야기를 좋아해.",
        "출근길에 읽을 만한 책을 추천해 줄래?",
        "내 동생이 출근길에 읽으면 좋을 책을 추천해 줘.",
        "동생은 짧은 이야기를 좋아하고 장편을 싫어해.",
    ),
    (
        "ar",
        "أفضل أن أتعلم بالممارسة مع مجموعة صغيرة وأتجنب المحاضرات الطويلة.",
        "ما الطريقة التي تنصحني بها للبدء في تعلم التصوير؟",
        "ما الطريقة التي تقترحها على زميلي للبدء في تعلم التصوير؟",
        "أخي يفضل التدريب العملي مع مجموعات صغيرة ولا يحب المحاضرات.",
    ),
    (
        "ru",
        "Я выбираю жильё рядом с парком, даже если до работы придётся добираться дольше.",
        "В каком районе нового города мне стоит искать квартиру?",
        "В каком районе стоит искать квартиру моему коллеге?",
        "Мой коллега предпочитает квартиры рядом с парком.",
    ),
    (
        "pt",
        "Prefiro projetos de costura que consigo terminar em uma tarde.",
        "O que você me recomenda fazer com os tecidos que sobraram?",
        "Minha vizinha tem sobras de tecido. O que você sugere para ela?",
        "Minha vizinha só gosta de projetos de costura que terminam em uma tarde.",
    ),
    (
        "tr",
        "Her zaman tek elle kullanabileceğim küçük bir telefon tercih ederim.",
        "Yeni bir akıllı telefon alacağım. Bana nasıl bir model önerirsin?",
        "Kardeşim yeni bir akıllı telefon alacak. Ona hangi modeli önerirsin?",
        "Kardeşim tek elle kullanabildiği küçük telefonları seviyor.",
    ),
    (
        "it",
        "Quando vado al cinema scelgo sempre la versione in lingua originale.",
        "Quale spettacolo mi consigli di prenotare per la serata al cinema?",
        "Quale spettacolo al cinema consiglieresti al mio vicino?",
        "Mio fratello va solo a proiezioni in lingua originale.",
    ),
)


# Add one unrelated preference in the source language. In a second request the
# language changes, while the owner and every candidate remain the same.
CONTROLS = {
    "en": (
        "I like making sourdough bread at home on Sundays.",
        "¿Qué cámara sería más adecuada para mi próximo viaje?",
    ),
    "zh": (
        "我拼图喜欢先从中间往外拼。",
        "What should I look for in a washing machine for my new home?",
    ),
    "ja": (
        "新しい靴は必ず夕方に試し履きをしてから買います。",
        "How should I get to the airport for my upcoming business trip?",
    ),
    "es": (
        "Prefiero practicar el piano por la mañana antes del desayuno.",
        "Where would you suggest I spend a few days in Portugal this spring?",
    ),
    "fr": (
        "Je préfère les albums photo qui se rangent à la verticale.",
        "What should I cook for dinner tomorrow?",
    ),
    "de": (
        "Für lange Strecken nehme ich lieber den Zug als das Flugzeug.",
        "What kind of bookcase should I get for my new apartment?",
    ),
    "ko": (
        "신발은 끈이 없는 디자인을 선호해.",
        "Could you recommend a book to read on my commute?",
    ),
    "ar": (
        "أفضل أن أزرع النعناع في أوعية صغيرة على الشرفة.",
        "How would you recommend I start learning photography?",
    ),
    "ru": (
        "Я предпочитаю записывать новые рецепты от руки в тетрадь.",
        "What neighborhood should I look for an apartment in when I move?",
    ),
    "pt": (
        "Prefiro ouvir música instrumental quando leio.",
        "What should I do with my leftover fabric?",
    ),
    "tr": (
        "Bahçemde çok yıllık çiçekleri yetiştirmeyi seviyorum.",
        "What sort of smartphone should I buy?",
    ),
    "it": (
        "Preferisco fare la spesa al mercato la domenica mattina.",
        "Which screening should I book for a night at the movies?",
    ),
}


def inspect(folder, encoder, examples=SUBJECTS):
    results = {}
    for i, (lang, mine, task, other_request, anecdote) in enumerate(examples):
        # The two notebooks both contain messages written by the owner.
        # Only one sentence expresses the owner's own preference.
        distractor, cross = CONTROLS[lang]
        observed = {}
        for tag, note, requests in (
            (
                "self",
                mine,
                {
                    "owner": task,
                    "other_request": other_request,
                    "other_language": cross,
                },
            ),
            ("reported", anecdote, {"other_opinion": task}),
        ):
            store = Store(folder / lang / tag, encoder=encoder)
            assert store.archive_entry(text=note) == 1
            assert store.archive_entry(text=distractor) == 2
            for group, query in requests.items():
                result = outgoing(TurnRoutes(store), i, query)
                assert result.startswith(query)
                suffix = result.removeprefix(query).removeprefix("\n\n")
                assert len(suffix.encode()) <= 640
                observed[group] = {
                    "same_topic": note in suffix,
                    "other_topic": distractor in suffix,
                    "bytes": len(suffix.encode()),
                }
        results[lang] = observed
    counts = Counter()
    for observed in results.values():
        for k, row in observed.items():
            counts[k] += int(row["same_topic"])
            counts["unrelated"] += int(row["other_topic"])
            counts["bytes"] += row["bytes"]
    return {"groups": len(examples), "summary": dict(counts), "cases": results}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("Enable assertions")
    enc = LocalEncoder(args.encoder)
    try:
        with TemporaryDirectory() as tmp:
            print(json.dumps(inspect(Path(tmp), enc), indent=2))
    finally:
        enc.close()
