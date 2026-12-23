"""No translation API, answer model or network. Synthetic topical-relevance diagnostics."""

import argparse
import json
import resource
import tempfile
import time
from pathlib import Path

from memory_lite import archive, library
from memory_lite.encoder import LocalEncoder
from memory_lite.store import Store
from migration.import_archive import apply, read
from regression.transfer_cases import TRANSFER

# Source language, source, same-language paraphrase, cross-language paraphrase,
# nearby but unsupported detail. Do not count retrieval as an answer.
EXAMPLES = [
    (
        "es",
        "Dejé el afinador de guitarra en el bolsillo exterior de la funda.",
        "¿Dónde guardé el aparato para afinar mi guitarra?",
        "Where did I put the guitar tuner?",
        "¿De qué marca es mi afinador de guitarra?",
    ),
    (
        "en",
        "On foggy mornings I take the riverside tram because it runs more often.",
        "Why do I ride the tram when visibility is low?",
        "下雾的早上我为什么爱坐沿河的有轨电车？",
        "How long is the riverside tram ride?",
    ),
    (
        "fr",
        "Pour le pique-nique, je préfère apporter une tarte aux poires plutôt qu'un gâteau au chocolat.",
        "Quel dessert ai-je envie d'apporter au pique-nique ?",
        "What dessert would I bring to a picnic?",
        "Combien coûte ma tarte aux poires ?",
    ),
    (
        "ja",
        "天体観測の前には赤いライトに替えて、目を暗さに慣らしている。",
        "星を見るとき、暗い場所に目を慣らすために何をしますか？",
        "观星时我会换成什么颜色的灯？",
        "天体観測のライトの電池は何本必要ですか？",
    ),
    (
        "ko",
        "도예 수업이 끝나면 남은 흙을 젖은 천으로 감싸 둡니다.",
        "도자기를 만들고 남은 점토를 어떻게 보관하지?",
        "How do I store leftover clay after pottery class?",
        "도예 수업에 몇 명이 있어요?",
    ),
    (
        "de",
        "Beim Klettern notiere ich nach jeder Route die schwierigste Bewegung in einem kleinen Heft.",
        "Was schreibe ich nach dem Klettern in mein Notizbuch?",
        "¿Qué apunto después de escalar cada ruta?",
        "Welche Farbe hat mein Kletterheft?",
    ),
    (
        "ar",
        "تركتُ مفتاح خزانة الرسم في العلبة الخشبية بجوار النافذة.",
        "أين وضعت مفتاح خزانة أدوات الرسم؟",
        "Where is the key to my art supply cabinet?",
        "كم نسخة عندي من مفتاح خزانة الرسم؟",
    ),
    (
        "pt",
        "Antes da caminhada, encho duas garrafas de água na fonte da praça.",
        "Quantas garrafas eu costumo encher para caminhar?",
        "徒步前我会在广场接几瓶水？",
        "Qual é a capacidade das minhas garrafas?",
    ),
    (
        "zh",
        "修古书时我先用软刷把书脊缝里的浮灰扫净。",
        "修复旧书时，清理书脊用什么？",
        "What do I use to remove dust from the spine of antique books?",
        "我的修书刷子是哪个厂子做的？",
    ),
    (
        "hi",
        "मैंने सिलाई मशीन की नई सुइयाँ नीले डिब्बे में रखी हैं।",
        "मेरी सिलाई की नई सुइयाँ कहाँ हैं?",
        "Where are my new sewing machine needles?",
        "मैंने सिलाई मशीन की सुइयाँ कब खरीदी थीं?",
    ),
    (
        "it",
        "Sulla mappa dei sentieri segno in viola i punti dove si trovano le fontane.",
        "Che cosa indicano i segni viola sulla mia cartina?",
        "Qu'indiquent les marques violettes sur ma carte des sentiers ?",
        "Quanto pesa la mia mappa?",
    ),
    (
        "ru",
        "Перед записью подкаста я всегда закрываю окно, чтобы в микрофон не попадал шум трамвая.",
        "Зачем я закрываю окно, когда записываю подкаст?",
        "Why do I shut the window when recording my podcast?",
        "Какая у меня модель микрофона?",
    ),
    (
        "tr",
        "Kışın bisikletimi kapalı otoparkın ikinci katında bırakıyorum.",
        "Soğuk aylarda bisikletimi nereye park ediyorum?",
        "冬天我的自行车停在哪一层？",
        "Bisikletimi hangi yıl satın aldım?",
    ),
    (
        "th",
        "ฉันเก็บเมล็ดดอกทานตะวันไว้ในขวดแก้วบนชั้นล่าง",
        "ฉันเก็บเมล็ดทานตะวันไว้ที่ไหน",
        "Where do I keep the sunflower seeds?",
        "ฉันซื้อเมล็ดทานตะวันมากี่บาท",
    ),
    (
        "id",
        "Untuk mengingat kosakata baru, saya membuat kartu bergambar setiap malam.",
        "Apa yang saya lakukan agar mudah mengingat kata baru?",
        "How do I learn new vocabulary every evening?",
        "Berapa kartu kosakata yang saya buat setiap malam?",
    ),
    (
        "pl",
        "Po próbie chóru chowam nuty do czerwonej teczki.",
        "Gdzie przechowuję nuty po śpiewaniu w chórze?",
        "What color folder do I keep my choir scores in?",
        "Kto prowadzi moje próby chóru?",
    ),
]


# Second set written after picking retrieval cutoffs on EXAMPLES. Includes similar
# topics, less frequent scripts and questions with no fact in the source.
ADDITIONAL = [
    (
        "fr",
        "Après l'atelier de photo, je couvre les négatifs avec du papier de soie.",
        "Avec quoi est-ce que je protège mes négatifs après le cours ?",
        "¿Cómo protejo los negativos cuando termina la clase de fotografía?",
        "Combien de négatifs ai-je rapportés de l'atelier ?",
    ),
    (
        "es",
        "Durante el taller de fotografía marqué los carretes usados con una cinta amarilla.",
        "¿De qué color era la cinta para identificar los rollos usados?",
        "How did I distinguish used film rolls at the photography workshop?",
        "¿De qué marca eran los carretes que ya usé?",
    ),
    (
        "en",
        "I stopped scheduling rehearsals on Thursdays because the bus home leaves too early.",
        "Why am I avoiding Thursday practice sessions?",
        "木曜日に練習の予定を入れなくなった理由は？",
        "What time does my bus leave after rehearsal?",
    ),
    (
        "ja",
        "合唱の練習のときは喉を冷やさないよう、常温の水を持っていく。",
        "コーラスの練習にはどんな飲み物を持参する？",
        "去合唱排练时我为什么要带常温水？",
        "合唱の練習は何曜日ですか？",
    ),
    (
        "el",
        "Στο εργαστήριο βάζω τα μικρά πινέλα σε μια κεραμική κούπα.",
        "Πού φυλάω τα λεπτά πινέλα μου;",
        "Where do I put the small paintbrushes in my studio?",
        "Ποιος έφτιαξε την κεραμική κούπα μου;",
    ),
    (
        "bn",
        "ছাদের বাগানে টমেটো গাছে আমি সূর্য ওঠার আগেই জল দিই।",
        "আমি কখন টমেটো গাছে জল দিই?",
        "When do I water my rooftop tomatoes?",
        "ছাদে আমার কতটি টমেটো গাছ আছে?",
    ),
    (
        "vi",
        "Tôi phơi hạt cà chua trên giấy báo để dành gieo vào mùa sau.",
        "Tôi dùng thứ gì để hong khô hạt cà chua?",
        "我把西红柿种子晒在哪里留种？",
        "Tôi đã mua hạt cà chua ở đâu?",
    ),
    (
        "nl",
        "Ik zet het gele krat onder de trap om daar de lege jampotten te bewaren.",
        "Waar bewaar ik de lege glazen potjes?",
        "In welchem Behälter sammele ich leere Marmeladengläser?",
        "Hoeveel jampotten passen er in mijn krat?",
    ),
    (
        "ar",
        "اخترتُ الطريق الجبلي إلى القرية لأن الطريق الساحلي كان مغلقًا للصيانة.",
        "ما سبب سلوكي طريق الجبل عند الذهاب إلى القرية؟",
        "Why did I travel to the village by the mountain road?",
        "كم كيلومترًا قطعت في الطريق الجبلي؟",
    ),
    (
        "sw",
        "Ninapofunga safari ya kijijini, ninaweka daftari la michoro juu ya nguo.",
        "Ninaweka wapi daftari la michoro ninapopakia mizigo?",
        "Where does my sketchbook go when I pack for the village?",
        "Daftari langu la michoro lina kurasa ngapi?",
    ),
    (
        "uk",
        "Для прогулянок уздовж каналу я беру зелену парасолю, бо вона легша за синю.",
        "Чому я обираю зелену парасолю для прогулянок?",
        "我在运河边散步时带哪把伞？",
        "Скільки коштувала моя зелена парасоля?",
    ),
    (
        "he",
        "בכל יום שישי אני משאירה את ספרי הספרייה בתיק הבד ליד הדלת.",
        "איפה אני שמה את הספרים שצריך להחזיר לספרייה?",
        "Which day do I put library books in the cloth bag?",
        "באיזו שעה נסגרת הספרייה ביום שישי?",
    ),
    (
        "fi",
        "Pakkasin souturetkelle villasukat erilliseen vedenpitävään pussiin.",
        "Miten suojasin villasukat vedeltä soutumatkalla?",
        "What did I put in a separate waterproof bag for the rowing trip?",
        "Kuinka kauan souturetkeni kesti?",
    ),
    (
        "zh",
        "画水彩的时候，我把两只水杯分开放，左边的专门洗笔。",
        "我画画时用哪边的杯子涮画笔？",
        "¿Para qué uso el vaso de la izquierda cuando pinto acuarelas?",
        "我洗水彩笔的杯子有多大？",
    ),
    (
        "ko",
        "기차를 탈 때에는 풍경을 그리려고 창가 쪽 자리를 고릅니다.",
        "열차에서 창가 자리를 선호하는 이유가 뭐죠?",
        "Why do I pick a window seat on the train?",
        "기차표는 얼마에 샀어요?",
    ),
    (
        "fa",
        "برای خواندن داستان در قطار همیشه یک چراغ کوچک در کیفم می‌گذارم.",
        "برای مطالعه در قطار چه چیزی در کیفم می‌گذارم؟",
        "What do I pack to read stories on the train?",
        "چراغ مطالعه من چه رنگی است؟",
    ),
]


def populate(store, path, cases):
    with path.open("x") as stream:
        for code, text, *_ in cases:
            row = {
                "speaker": "owner",
                "locator": code,
                "dated": "2025-03-01",
                "original": text,
                "excerpt": text,
            }
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    receipt, _ = read(path, "Notebook")
    assert apply(store, path, "Notebook", receipt)[1] == len(cases)
    assert archive.index(store) == len(cases)


def evaluate(store, cases):
    out = []
    with store.connect() as db:
        generation = db.execute("SELECT generation FROM preferences").fetchone()[0]
    for i, (lang, _, *tests) in enumerate(cases, 1):
        for group, q in zip(("same", "cross", "missing"), tests, strict=True):
            ranked = library.search(store, q, generation)
            start = time.perf_counter()
            plan = store.plan(q)
            ctx = store.context(plan) or ""
            elapsed = time.perf_counter() - start
            ids = plan.decision.ids if plan.decision else ()
            seen = [k for k in ids if f"d{k} " in ctx and cases[k - 1][1] in ctx]
            assert len(ctx.encode()) <= 640
            out.append(
                {
                    "language": lang,
                    "group": group,
                    "target": i if group != "missing" else None,
                    "ranked": [
                        [
                            s.hit.key,
                            round(s.hit.rank, 3) if s.hit.rank is not None else None,
                            round(s.hit.cosine, 3)
                            if s.hit.cosine is not None
                            else None,
                        ]
                        for s in ranked
                    ],
                    "attached": seen,
                    "bytes": len(ctx.encode()),
                    "warm_ms": round(elapsed * 1000, 2),
                }
            )
    summary = {}
    for group in ("same", "cross", "missing"):
        rows = [r for r in out if r["group"] == group]
        stats = {
            "tested": len(rows),
            "attached_any": sum(bool(r["attached"]) for r in rows),
        }
        if group != "missing":
            stats.update(
                first_retrieved=sum(
                    bool(r["ranked"]) and r["ranked"][0][0] == r["target"] for r in rows
                ),
                first_attached=sum(
                    bool(r["attached"]) and r["attached"][0] == r["target"]
                    for r in rows
                ),
            )
        summary[group] = stats
    return {"summary": summary, "probes": out}


def verify(folder, encoder, cases=EXAMPLES):
    store = Store(folder / "trial", encoder=encoder)
    populate(store, folder / "corpus.jsonl", cases)
    return evaluate(store, cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--additional", action="store_true")
    group.add_argument("--transfer", action="store_true")
    parser.add_argument(
        "--check", action="store_true", help="Check fixed v2-m3 regression floors"
    )
    args = parser.parse_args()
    if args.transfer and args.check:
        parser.error("Development floors do not apply to the transfer set")
    if not __debug__:
        parser.error("Enable assertions")
    model = LocalEncoder(args.encoder)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cases = (
                TRANSFER
                if args.transfer
                else ADDITIONAL
                if args.additional
                else EXAMPLES
            )
            results = verify(Path(tmp), model, cases)
    finally:
        model.close()
    results["worker_peak_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    if args.check:
        summary = results["summary"]
        print(json.dumps(summary, indent=2))
        assert model.multilingual
        assert summary["same"]["first_retrieved"] >= 14
        assert summary["same"]["first_attached"] >= 11
        assert summary["cross"]["first_retrieved"] >= 12
        assert summary["cross"]["first_attached"] >= 9
        assert summary["missing"]["attached_any"] <= 4
    else:
        print(json.dumps(results, ensure_ascii=False, indent=2))
