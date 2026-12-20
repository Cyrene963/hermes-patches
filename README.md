# Hermes Patches v2.1

**直接用 `hermes`，或在 Telegram 里私聊自己的机器人。** 备忘、模型选择和用量汇总由一个 Hermes 插件处理。日常任务默认 Sol，架构评审、定方向等任务可自动切换到 Astra。只面向一位使用者。

适配并离线验证了 [Hermes v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 与 [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7)。验证包括官方 CLI、Telegram 网关和本机模拟服务。真实账号的模型权限、计费和长期可靠性仍需验证。[已知问题和实测数据](REPORT.md) · [旧版备份](https://github.com/Cyrene963/hermes-patches/tree/archive/v1) · [39 份补丁去向](evidence/v1-inventory.csv)

## 日常使用

已经装好插件的服务器，在 Shell 里首次授权后直接启动。验证码只在官方授权页使用。

```bash
hermes auth add openai-codex --type oauth
hermes
```

平时运行 `hermes`。继续上次会话用 `hermes --resume latest`。若首次出现共享使用统计的询问，可按个人偏好选择。

### Telegram 私聊

在同一个系统账户、同一个 Hermes 目录里配置。需要上游的 Telegram 依赖。

```bash
hermes gateway setup
hermes gateway run
```

1. 在向导里选 Telegram，再选 Automatic。用手机扫码或点终端中的链接，在 Telegram 确认。参考[官方设置说明](https://hermesagent.com/docs/user-guide/messaging/telegram)。
2. 确认 `TELEGRAM_ALLOWED_USERS` 只有本人一个数字 ID，关闭允许所有用户的选项，保留群聊禁用。允许名单为空、为通配符、包含多人或允许所有人时，插件会拒绝 Telegram 消息。
3. 先用前台的 `hermes gateway run` 试用，保持窗口运行。若向导已启动网关，先用 `hermes gateway status` 检查，避免重复启动。同一个机器人只交给一个网关轮询。

终端和本人私聊共享备忘，各自保留独立的对话历史。Telegram 默认加载文件、终端、待办工具，未启用会话搜索。能操作系统文件的工具有实际权限，建议使用专用普通系统账号，只开放工作所需的目录。此配置不适合群聊、公共机器人和多人共用。

## 模型会怎么选

| 你发出的消息 | 主请求 |
|---|---|
| 整理发版说明 | GPT-6.2 Sol · medium |
| 设计发布架构，先读项目文件 | GPT-6.3 Astra · high，读完文件继续用 Astra |
| 总结这份架构设计 | 回到 Sol · medium |
| 请用 Astra 复核本次迁移 | Astra · high |
| 用 Sol 评审架构 | Sol · medium |

- 只有默认模型为 `gpt-6.2-sol` 且走 `openai-codex` 的 Responses 请求才参与切换。插件在每轮开始时读任务开头，使用本地规则做一次判断，不发额外的分类请求。工具回传保持本轮选择，下轮重新判断。
- 规则最多读前 480 个字符，遇到空行或代码围栏停止。整理、翻译和否定表达通常保留 Sol。混合意图和长文可能误判。需要某个模型时可在首段说明。手动指定其他模型、非默认推理强度或启用服务端原生压缩时，不覆盖其设置。
- Hermes 的会话标题仍可能显示默认 Sol。用 `/memo usage` 核对插件记录的响应模型。指定 Astra 整场会话可用 `hermes --model gpt-6.3-astra --reasoning high`。两个已测版本能解析 `persistent`，没有解析 `infinite`。持久推理要由账号支持，尚无更省费用的证据。
- 标题生成和自动后台复盘已关闭。压缩、视觉、网页提取及委派在配置中指定 Sol。工具可用性和失败回退由 Hermes 决定。默认每轮最多 24 次工具迭代，超长任务有提前结束的风险。

## 备忘按需使用

直接在 Hermes 或 Telegram 私聊中输入下列指令。只需要普通聊天时可以完全跳过。

```text
/memo release 发版,发布 发布前要跑完整回归测试。
/memo list
/memo usage
```

替换和删除要带 `/memo list` 显示的版本号，防止旧会话覆盖新记录。下面假定当前版本先后为 1 和 2。

```text
/memo replace release 1 发版,发布 发布前跑回归，再做干净环境安装验证。
/memo forget release 2
```

- 只保存主动写入的短备忘。名称用小写英文、数字、点、下划线或短横线，开头为字母或数字。每条有 1 至 8 个触发词，每个 2 至 48 字符。正文限一行、384 个 UTF-8 字节。最多 512 条。写入后在事务内回读核验。
- 本地按词匹配，最多注入 3 条，总计不超过 640 个 UTF-8 字节。查询只读前 8192 个字符，最近 16 条历史中出现过的同版本会跳过。历史本身可能重复传输。暂不解析多模态列表。
- 备忘保存在本地明文 SQLite。匹配时正文会发送给当前模型。删除仅影响后续检索，旧会话、缓存和备份可能仍留有正文。请勿输入密钥或口令。内置 MEMORY.md 和 USER.md 注入已关闭，旧图谱没有自动导入。
- `/memo usage` 汇总 UTC 日期、主请求及辅助请求、模型和用量。输入含缓存，缺报表示没有收到用量。流式响应和失败重试可能缺报。计费以提供方为准。
- 对直接执行的部分终端命令，插件会拦截强推，或在硬重置和递归强制删除前请求确认。复合命令和独立运行的其他程序没有同等保障。仍需保留系统权限控制。

## 首次安装与维护

管理员只需安装一次。准备独立的普通账号、官方 Hermes 和一个全新的 Hermes 目录。以下示例使用该账号下尚不存在的 `~/.hermes`。如果已设置 `HERMES_HOME`，请先核对它指向新目录。安装器拒绝覆盖已存在的目录。

```bash
python3 install.py
python3 install.py --check
hermes plugins info memory_lite
```

看到 `memory_lite 2.1.0` 已启用后，按上面的步骤登录。升级前备份配置、插件和数据库，在新目录验收后再切换。不要覆盖已有登录信息，也不要在原有 Hermes 环境上重放旧补丁。停用前先停止专用会话与网关，切回原来保存的配置和插件副本。

## 项目的演进

| 阶段 | 留下了什么 |
|---|---|
| [最早的补丁集](https://github.com/Cyrene963/hermes-patches/commit/28fb8e4) 到 [V1 备份](https://github.com/Cyrene963/hermes-patches/tree/archive/v1) | 记忆写入、图谱、回滚和网关等实验。完整记录留在 Git 历史中 |
| [2.0.0](https://github.com/Cyrene963/hermes-patches/commit/13708c253eeab2f9c4c8fb2dc20d95580a891933) | 从上游源码覆盖迁到一个独立插件，限制上下文和工具开销 |
| [2.0.1](https://github.com/Cyrene963/hermes-patches/commit/2b7ffcffabf151572bf31d03b4b191f1aa0bad97) | 增加 v1.0.8 适配、双版本回归与恢复会话后的备忘去重 |
| 2.1.0 | 去掉单独的聊天脚本，改用官方 CLI 和 Telegram。增加逐轮选择模型及网关收发测试 |

[验证报告](REPORT.md)给出复现命令、证据和旧功能边界。历史版本仅供追溯，运行前要重新审查当时的代码和工作流。
