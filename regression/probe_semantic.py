"""Offline retrieval scorecard. No manual trigger or project name occurs in a query."""

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from memory_lite.encoder import LocalEncoder
from memory_lite.store import Store

# Development examples for the pinned weights and score thresholds.
NOTES = {
    "travel": "登机前把充电宝放在随身背包里。",
    "food": "聚餐时会避开含有花生的菜品。",
    "desk": "我习惯在图书馆靠窗的位置写代码。",
    "pet": "家里的猫只吃三文鱼罐头。",
    "release": "每次发布前保留上一版本的镜像，故障时能快速回滚。",
    "sport": "每周五傍晚安排游泳训练。",
    "ssh": "本人常用的终端为 Termius。",
    "bike": "自行车放在地下车库的蓝色门旁。",
    "photo": "本地照片同步到群晖 NAS。",
    "meeting": "例会固定在每周三下午三点召开。",
    "print": "大型图纸要送到北楼一层的彩色打印室。",
    "coffee": "咖啡只喝不加糖的燕麦拿铁。",
    "read": "长途通勤时听科幻有声书。",
    "music": "专注工作时会播放没有人声的钢琴曲。",
    "book": "读完一本书后，把摘录整理到 Obsidian。",
    "archive": "旧合同的纸质原件装在会议室的红色文件夹里。",
    "water": "阳台的多肉植物每两周浇水一次。",
    "train": "坐高铁更喜欢靠过道的座位。",
    "keyboard": "备用键盘收在办公桌最下层的抽屉里。",
    "delivery": "快递通常放在小区东门的智能柜。",
}
QUERIES = [
    ("Where did I park my bike?", "bike"),
    ("我的单车停在哪里？", "bike"),
    ("What does my pet eat?", "pet"),
    ("喵星人的口粮是什么？", "pet"),
    ("What food do I need to avoid?", "food"),
    ("订餐时有哪些忌口？", "food"),
    ("How do I roll back a bad deployment?", "release"),
    ("赶飞机能把备用电源塞托运箱吗？", "travel"),
    ("Which remote client do I use?", "ssh"),
    ("Where do I back up my pictures?", "photo"),
    ("我的航班几点起飞？", None),
    ("我家的狗爱吃什么？", None),
    ("明天上海天气如何？", None),
    ("讲一个笑话", None),
    ("二加二等于几", None),
    ("How do I bake a cake?", None),
    ("Where do I keep my spare keyboard?", "keyboard"),
    ("坐动车选靠窗还是走道？", "train"),
    ("How often should I water my succulents?", "water"),
    ("签过字的老协议放哪儿了？", "archive"),
    ("When is our regular team meeting?", "meeting"),
    ("上班路上一般听什么消遣？", "read"),
    ("What kind of music helps me concentrate?", "music"),
    ("我习惯点哪种咖啡？", "coffee"),
    ("我的包裹应该去哪里取？", "delivery"),
    ("Which app stores my reading highlights?", "book"),
    ("我要输出大幅设计稿，该去哪里？", "print"),
    ("How much did the train tickets cost?", None),
    ("办公室网络的速度是多少？", None),
    ("Can you translate a paragraph into German?", None),
    ("What is the name of my dog?", None),
    ("日出时间怎么算？", None),
    ("What's the best way to sort an array?", None),
]


CHECK_NOTES = {
    "post": "手写明信片统一寄去海棠书店代收。",
    "produce": "买蔬菜我通常去河边的周末集市。",
    "office": "到公司上班时我会在松木站下地铁。",
    "keyboard": "长时间写文档时更喜欢分体式机械键盘。",
    "laundry": "羊毛衫要用冷水手洗，平铺晾干。",
    "museum": "我喜欢参观收藏古代陶瓷的博物馆。",
    "calendar": "每个季度的第一天整理并归档上一季的发票。",
    "coding": "阅读陌生代码时先看测试用例和调用示例。",
    "study": "记外语单词靠 Anki 卡片和间隔复习。",
    "garden": "种花用的小铲子和手套一起放在露台木箱里。",
    "book": "读英文小说时会在页边用铅笔批注。",
    "indoor": "开视频会议时使用书房的环形补光灯。",
}
CHECK_QUERIES = [
    ("How should I dry my wool sweater?", "laundry"),
    ("写长篇文章用什么输入设备更舒服？", "keyboard"),
    ("Which stop do I get off at for work?", "office"),
    ("How do I memorize vocabulary?", "study"),
    ("想添点新鲜青菜，平时去哪里逛？", "produce"),
    ("视频通话时怎么把面部照亮？", "indoor"),
    ("How do I start exploring an unfamiliar codebase?", "coding"),
    ("我一般什么时候整理票据？", "calendar"),
    ("Where are my gardening tools kept?", "garden"),
    ("寄给我的风景卡片由谁接收？", "post"),
    ("我的文学阅读笔记是怎么标的？", "book"),
    ("What kind of exhibits do I enjoy seeing?", "museum"),
    ("我平常在哪里修车？", None),
    ("When is the next lunar eclipse?", None),
    ("新买的显卡性能怎么样？", None),
    ("我家阳台种了多少花？", None),
    ("How many stops are there on the subway line?", None),
    ("平时几点去办公室？", None),
    ("What is my favorite novel?", None),
    ("做一道概率题", None),
]


def verify(store, notes, queries, *, verbose=False):
    for i, (name, body) in enumerate(notes.items()):
        store.put(name, [f"anchor{i:02d}"], body)
    assert store.reindex() == len(notes)
    ids = {r["id"]: r["name"] for r in store.notes()}
    counts = {"hit": 0, "miss": 0, "wrong": 0, "abstain": 0, "false_positive": 0}
    times = []
    for query, gold in queries:
        start = time.monotonic()
        plan = store.plan(query)
        found = ids[plan.ids[0]] if plan.ids else None
        assert bool(store.context(plan)) == bool(found)
        times.append((time.monotonic() - start) * 1000)
        if gold:
            label = "hit" if found == gold else "wrong" if found else "miss"
        else:
            label = "false_positive" if found else "abstain"
        counts[label] += 1
        if verbose:
            print(query, label, gold, found, dict(plan.evidence), flush=True)
    result = dict(
        documents=len(notes),
        queries=len(queries),
        **counts,
        median_ms=round(statistics.median(times)),
        max_ms=round(max(times)),
    )
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    encoder = LocalEncoder(args.encoder)
    try:
        with tempfile.TemporaryDirectory() as temp:
            result = verify(
                Store(temp, encoder=encoder), NOTES, QUERIES, verbose=args.verbose
            )
        with tempfile.TemporaryDirectory() as temp:
            check = verify(
                Store(temp, encoder=encoder),
                CHECK_NOTES,
                CHECK_QUERIES,
                verbose=args.verbose,
            )
        if check["hit"] < 6 or check["wrong"] + check["false_positive"] > 3:
            raise SystemExit("Second retrieval sample regressed")
        if result["hit"] < 12 or result["false_positive"] > 2 or result["wrong"] > 2:
            raise SystemExit("Retrieval quality fell below the regression floor")
    finally:
        encoder.close()


if __name__ == "__main__":
    main()
