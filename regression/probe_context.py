"""Mixed automatic extraction, project aliases, near misses and personal memories."""

import argparse
import json
import tempfile
from pathlib import Path

from memory_lite.encoder import LocalEncoder
from memory_lite.store import Store

SEEDS = (
    "星舟项目的别名是 Orion。",
    "星舟项目的数据库是 PostgreSQL。",
    "星舟项目的部署方式是 Docker。",
    "星舟项目的开发语言是 Go。",
    "星舟项目的框架是 Gin。",
    "星舟项目已完成接口联调，下一步做压力测试。",
    "星舟项目决定采用双环境发布，原因是能快速切回旧版。",
    "星舟项目的目标是减少每月开销。",
    "星舟项目复盘经验是上线前先备份。",
    "银杏项目的数据库是 MariaDB。",
    "银杏项目的开发语言是 Rust。",
    "我平时用 Termius 连接服务器。",
    "我给同事写消息偏好直接说结果。",
    "请记住，我的登山背包放在储物间的方桌下。",
    "请记住，我的工作文档保存在绿色移动硬盘。",
    "请记住，我的快递放在西门的智能柜。",
    "请记住，我每次出差都用灰色登机箱。",
    "请记住，我的旧平板用作书房里的电子相框。",
)
QUESTIONS = (
    ("Where do I store my work documents?", "绿色移动硬盘"),
    ("我的工作文件拷在哪块盘？", "绿色移动硬盘"),
    ("我的旅行箱是什么颜色？", "灰色登机箱"),
    ("Where is my hiking bag?", "方桌下"),
    ("去哪儿拿我网购的包裹？", "西门"),
    ("旧 iPad 放在哪儿了？", "电子相框"),
    ("Orion uses which container technology?", "Docker"),
    ("Which relational engine does Orion use?", "PostgreSQL"),
    ("星舟一般用哪种容器技术？", "Docker"),
    ("星舟用什么存关系数据？", "PostgreSQL"),
    ("星舟每月的经费计划是什么？", "开销"),
    ("What language is Orion implemented in?", "开发语言为Go"),
    ("How do I avoid a failed rollout of Orion?", "先备份"),
    ("What was the last milestone for Orion?", "接口联调"),
    ("What's next for Orion?", "压力测试"),
    ("What were our goals on Orion?", "减少每月开销"),
    ("星舟防止上次的问题再发生，发布时要做什么？", "先备份"),
    ("星舟有哪几种颜色？", None),
    ("星舟的主人是谁？", None),
    ("星舟项目有几个人？", None),
    ("星舟用哪个键盘？", None),
    ("Which keyboard do I use?", None),
    ("What is the price of my laptop?", None),
    ("我家楼下便利店卖什么？", None),
    ("我的工作地点是什么？", None),
    ("哪款手机适合我？", None),
)
# Additional cases separate from the questions used to debug name matching.
EXTRA = (
    ("Orion 是用什么写的？", "开发语言为Go"),
    ("银杏项目的持久化数据层是什么？", "MariaDB"),
    ("What is the next step for the Orion project?", "压力测试"),
    ("能说说我的 hiking backpack 收哪儿了吗？", "方桌下"),
    ("我平时拿哪个客户端远程登录机器？", "Termius"),
    ("之前出门坐飞机用的拉杆箱是什么颜色？", "灰色登机箱"),
    ("When was Orion founded?", None),
    ("星舟项目排期到几月？", None),
    ("银杏的部署方式是什么？", None),
    ("Where do I keep the chargers for my tablet?", None),
    ("Which code editor do I prefer?", None),
    ("Orion 可以支持多少并发？", None),
)


def run(store, items, verbose):
    counts = {
        "hit": 0,
        "miss": 0,
        "wrong": 0,
        "abstain": 0,
        "false_positive": 0,
        "dense": 0,
    }
    for query, key in items:
        plan = store.plan(query)
        context = store.context(plan) or ""
        if key:
            outcome = "hit" if key in context else "wrong" if context else "miss"
        else:
            outcome = "false_positive" if context else "abstain"
        if verbose:
            print(outcome, query, context.replace("\n", " · "), flush=True)
        counts[outcome] += 1
        counts["dense"] += int(plan.hint)
        # Any project mix-up or use of private style data is a hard failure.
        if "Orion" in query or "星舟" in query:
            assert "银杏" not in context and "MariaDB" not in context
        if "银杏" in query:
            assert "星舟" not in context and "PostgreSQL" not in context
        assert "直接说结果" not in context
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions required")
    model = LocalEncoder(args.encoder)
    try:
        with tempfile.TemporaryDirectory() as home:
            s = Store(home, encoder=model)
            for sentence in SEEDS:
                assert s.learn(sentence)
            mixed = run(s, QUESTIONS, args.verbose)
            extra = run(s, EXTRA, args.verbose)
            print(
                json.dumps({"learned": len(s.notes()), "mixed": mixed, "extra": extra})
            )
            assert mixed["hit"] >= 15 and mixed["wrong"] + mixed["false_positive"] == 0
            assert extra["hit"] >= 5 and extra["wrong"] + extra["false_positive"] == 0
    finally:
        model.close()


if __name__ == "__main__":
    main()
