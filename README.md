# Hermes Patches · 3.1 试用版

[English](README.en.md) · [使用手册](docs/guide.md) · [Telegram 私聊和多人配置](docs/telegram.md) · [验证报告](REPORT.md) · [架构](ARCHITECTURE.md)

**给 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 的个人记忆插件。** 在电脑上做了一半的项目，可以在手机私聊里接着问。拿不准一件事时，可以让它找回你上次的选择、后来发生的事，以及什么情况下你会破例。

日常沿用官方 `hermes` 和 Telegram 私聊。`memory_lite` 是一个社区插件。检索在本机运行，选中的摘录会送给你配置的回答模型。

> **当前适合小范围试用。** 已在 Hermes [v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 和 [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) 上用模拟账号验证。3.1 使用 `install.py`，请勿叠加 [V1 旧补丁](https://github.com/Cyrene963/hermes-patches/tree/archive/v1) 的 `install.sh`。

## 从哪里开始

| 你的情况 | 下一步 |
|---|---|
| 已安装，想直接聊 | 在安装它的服务器 Shell 输入 `hermes`。需要时查看[首次登录和恢复会话](docs/guide.md#已安装时怎么用) |
| 第一次部署 | [安装试用版](#维护者安装) · [使用自己的本机模型](docs/guide.md#没有-sol-或-astra-时) |
| 想在 Telegram 上用 | [先接本人私聊](docs/telegram.md#先接本人私聊) · [邀请一位朋友](docs/telegram.md#可信成员模式) |
| 已有大量笔记或聊天记录 | [本机挑选原话](migration/README.md#从聊天导出中挑原话) · [整理决定和结果](migration/README.md#已经整理过选择和结果时) · [统计整张表](migration/README.md#核对整张表的数字) |
| 从旧版升级 | [备份、迁移和回退](migration/README.md) · [版本演进](docs/guide.md#演进历史) |

## 试一次，看看它到底记住了什么

假设你用西语记过调音器的位置，过几天用英语问。已安装多语言检索模型的**所有者**可以在 Hermes 输入框或本人私聊里逐条发送这些虚构内容。

```text
/memo save Dejé el afinador de guitarra en el bolsillo exterior de la funda.
Where did I put the guitar tuner?
/memo why
```

第一句说调音器在琴包外侧口袋。第二句可以换到同一服务器的新会话里问。**等它回答后，立即在提问的会话里发第三句。** 假如回执显示 `d1`，用 `/memo source d1` 看原话。请按实际编号查询。

再问一句“调音器是什么品牌？”原文里没有品牌。它能找到相关原话，也可能猜错。`/memo why` 可以核对这轮向模型附加的档案编号，不能证明模型正确使用了材料。

[再试项目接续、改口和按对象起草](docs/guide.md#直接用日常语言试一遍) · [记录一次决定、后果和反例](docs/guide.md#不用导入文件也能记录一次选择)

## 同一个机器人，两个人的记忆会混在一起吗

**默认只给本人使用。** 可信成员模式支持含所有者在内的 2 至 8 人，各自私聊同一个机器人。只往白名单加第二个 ID，会被本插件的单人模式拒绝。

| 使用方式 | 谁的记忆 | 可用范围 |
|---|---|---|
| 本人使用 CLI 和本人私聊 | 共用所有者的记忆库，对话历史各自独立 | 小备忘、原话档案、决策记录和可选复核 |
| 朋友加入可信成员模式 | 每个成员按 Telegram 数字 ID 分库存放 | 各自的小备忘、图谱、向量和用量记录。原话档案和决策记录限所有者 |
| 两人都想拥有完整个人助理 | 建议每人独立部署 | 各自的系统账户、Hermes 目录、模型授权、机器人和网关 |

共用时，所有人的 Telegram 都限文字和 `/memo`，包括所有者。项目技术字段要由所有者明确分享。**同一个网关仍共用服务器权限和模型配置。** 管理员能读到明文库和历史，插件不会给每人分配独立模型账号或额度。请保留个人账号自用，共用机器人需选用允许多人使用的模型服务。邀请朋友前请看[权限、用量和双人自测](docs/telegram.md)。

## 哪些信息会离开设备

- 默认用本机向量检索、全文搜索和重排。普通档案召回每轮最多 3 条、合计 640 个 UTF-8 字节。默认不为挑选档案另调聊天模型。这个上限不包含整段对话、工具和其他上下文。
- 主模型会收到当前消息和命中的材料。可选的额外模型复核需要主动打开。[复核与用量](docs/guide.md#模型和用量)
- 暂时不要自动读取或学习时，**先单独发 `/memo pause`，等确认后再说**。`/memo resume` 恢复。手动命令、Hermes 会话和 Telegram 历史独立。
- SQLite 和备份是明文。撤回会停止后续召回，已经发出的内容、旧回复和备份可能仍存在。请勿导入密码、验证码或未经许可的他人资料。

## 离数字替身有多远

长期目标是让助手理解你为什么做出选择，也能提出反例、给出独立建议，并在授权范围内帮你完成工作。目前适合查证、复盘、接续项目和起草。**能复述过去，不代表能预测下一次选择。**

| 问题 | 这次测到了什么 |
|---|---|
| 资料多了还快吗 | [7.1 万条合成资料](REPORT.md#一亿字符的合成库)使用大量重复背景，仅索引选定摘录。首次检索约 17.38 秒，热检索中位数 0.87 秒，均不含回答时间 |
| 记忆有帮助吗 | [450 道改编英文选择题](REPORT.md#真正选对了多少)使用本机 2B 模型。无记忆答对 206 道，模拟接受全部候选后答对 267 道，其中有 3 道由对变错 |
| 还会漏掉什么 | [197 份虚构档案](REPORT.md#扩展到-197-份彼此独立的档案)的 394 次本人提问中，指定普通原话 284 次排在首位，只有 10 次真正送到了模型 |
| 输入能省多少 | [同一短问题](REPORT.md#一句短问题会发多少内容)在 1.0.8 上估算为默认 10,477、精简工具 4,211、试用配置 3,893 个输入 token。大部分差异来自工具，未测真实账单 |

实际使用时，可以[先独立写下自己的选择，再对照助手的判断](ARCHITECTURE.md#用你自己的决定检验它)。预测是否准确、建议是否有用、代写是否省时，分开评估。预测不构成执行授权。

## 维护者安装

首次部署请用 Linux x86-64 的普通系统账户，准备好官方 Hermes 和依赖。在 **Shell** 取到试用分支，按[完整安装步骤](docs/guide.md#维护者安装)创建独立的 `HERMES_HOME`、安装插件并检查本机检索模型。

```bash
git clone --branch refactor/native-memory-v2 https://github.com/Cyrene963/hermes-patches.git
cd hermes-patches
```

### 让官方模型选择优先

默认配置假设账号有 Sol 与 Astra 的使用权限。自动切换仍有语言限制。[手动指定单轮模型](docs/guide.md#让官方模型选择优先)或[使用本机文字模型](docs/guide.md#没有-sol-或-astra-时)。

## 版本与反馈

[试用分支](https://github.com/Cyrene963/hermes-patches/tree/refactor/native-memory-v2) · [合并讨论](https://github.com/Cyrene963/hermes-patches/pull/12) · [V1 归档](https://github.com/Cyrene963/hermes-patches/tree/archive/v1) · [多语言测试方法](CONTRIBUTING.md)

文档和测试随试用分支更新。合入主分支前，还要核对真实设备上的接续、多人隔离、更正与撤回，以及费用和回答质量。欢迎用虚构例子反馈。请勿公开真实对话、配置、个人库或凭据。当前分支尚未指定项目许可证。
