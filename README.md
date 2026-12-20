# Hermes Patches 2.2

**在服务器运行 `hermes`，或在 Telegram 私聊自己的机器人。** 同一个人的备忘可在两端使用，聊天记录各自独立。一个插件负责记忆、按轮选模型和用量汇总。上游源码、更新命令和登录流程保持原样。

已用 [Hermes v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 和 [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) 的官方 CLI、Telegram 网关和本机模拟服务验证。适合单人隔离试用。真实账号的模型权限、回答质量、账单和长时间运行仍待验证。

[验证报告](REPORT.md) · [架构和取舍](ARCHITECTURE.md) · [旧库迁移与回退](migration/README.md) · [旧版本归档](https://github.com/Cyrene963/hermes-patches/tree/archive/v1)

## 第一次使用

已经装好的专用环境，在**服务器 Shell** 登录一次。按官方页面提示完成授权，验证码和密钥留在本人设备上。

```bash
hermes auth add openai-codex --type oauth
hermes
```

平时只运行 `hermes`。要继续上次会话，运行 `hermes --resume latest`。首次启动时可自己选择是否分享使用统计。

要用 Telegram，在同一个系统账户、同一个 Hermes 目录运行 `hermes gateway setup`。选择 Telegram 和 Automatic，按向导扫码或打开链接。参考[官方设置说明](https://hermesagent.com/docs/user-guide/messaging/telegram)。

- 只允许本人一个数字 ID，关闭所有允许任意用户的选项和群聊。插件核对 `TELEGRAM_ALLOWED_USERS`、来源和当前会话，无法核实时拒绝 Telegram 消息。
- 用 `hermes gateway status` 检查。网关没有运行时可用 `hermes gateway run` 在前台试用。保持这个窗口运行，同一个机器人只交给一个网关轮询。
- 终端和文件工具拥有运行账户的实际权限。请使用专用普通账户，只开放工作所需的目录。不要用于公共机器人、群聊或多人共用。

## 直接说话

| 举例 | 预期行为 |
|---|---|
| 我平时用 Termius 连接服务器。 | 这轮成功结束后，记下常用终端。之后问 SSH 相关问题时可召回 |
| 星舟项目的数据库是 PostgreSQL。 | 以项目名和字段保存一条事实 |
| 星舟项目的别名是 Orion。 | 之后可以用 Orion 查询星舟 |
| 记住，PostgreSQL 的备份工具是 pgBackRest。 | 问「Orion 怎么备份」时，可沿数据库关系找到备份工具 |
| 更正，星舟项目的数据库从 PostgreSQL 改为 MariaDB。 | 原值一致时更新。原值对不上时先放到待确认列表 |
| 星舟项目的数据库是 SQLite。 | 与已有值不一致且没有明确更正时，保留原记录，等待确认 |
| 记住，星舟项目上线前必须先跑完整回归。 | 作为项目约定，在发布相关任务上召回。实际是否执行测试仍要检查 |

**自动提取默认开启。** 本地规则只处理少数明确、简短的中文偏好、项目事实和约定。超长段落、粘贴记录、疑问句等通常跳过。只从本轮用户文字提取，模型回答和工具结果不作为学习来源。默认不调用额外模型判断意图、写记忆或做后台复盘。另有可选的 Sol 归类，详见[架构说明](ARCHITECTURE.md)。

### 模型选择

| 在开头说明任务 | 主请求 |
|---|---|
| 整理发版说明、总结这份架构设计 | GPT-6.2 Sol · medium |
| 重新设计发布架构、制定技术路线、全面评审架构 | GPT-6.3 Astra · high |
| 请用 Astra 复核本次迁移 | Astra · high |
| 用 Sol 评审架构 | Sol · medium |

一次工具循环内沿用本轮选择，下一条消息重新判断。最多看前 480 个字符，遇到空行或代码围栏停止。混合任务和长句可能误判。仅在默认 Sol、`openai-codex`、Responses 和兼容的推理设置下自动切换。会话标题可能仍显示 Sol。两个已测版本没有把 `infinite` 解析为可用强度，本项目也没有验证持久推理更省钱。

### 可选的本地操作

在 **Hermes 输入框或本人 Telegram 私聊** 使用，不需要另外的启动脚本。这些管理命令本身不请求模型。

| 命令 | 用途 |
|---|---|
| `/memo find Orion 怎么备份` | 预览当前能找到的备忘 |
| `/memo list` · `/memo pending` | 查看记录、版本号和待确认项目 |
| `/memo accept 1` · `/memo reject 1` | 接受或拒绝编号 1 的建议 |
| `/memo auto off` · `/memo auto on` | 关闭或重新开启自动提取。关闭会清空待确认列表，现有备忘仍会召回 |
| `/memo usage` | 按 UTC 日期、请求类型和模型看用量。输入已包含缓存，缺报和重试可能影响统计 |
| `/memo help` | 查看手工写入、替换、撤回一版和删除的用法 |

手动保存示例为 `/memo release 发版,发布 发布前跑完整回归`。名称为小写英文、数字、点、下划线或短横线，首字符为字母或数字。每条 1 至 8 个触发词，正文为单行短文本。改动时先核对 `/memo list` 中的当前版本。若显示 `release@2`，用 `/memo undo release 2` 恢复上一版，或用 `/memo forget release 2` 删除。

**数据边界**　专用目录内的 SQLite 使用明文存储。命中的内容会随请求交给模型，每次最多 3 条，备忘块最多 640 个 UTF-8 字节。删除会撤掉后续检索和可识别的 2.1 附加副本。用户自己说过的原话、模型答复、历史摘要、已发送请求和备份仍可能包含同一信息。勿把密钥、验证码或私密材料当作备忘。

## 安装与维护

在普通账户下准备官方 Hermes、Telegram 依赖和一个全新的独立 `HERMES_HOME`。默认使用 `~/.hermes`，安装器拒绝覆盖已有目录。在项目根目录的 Shell 执行。

```bash
python3 install.py
python3 install.py --check
hermes plugins info memory_lite
```

确认启用了 `memory_lite 2.2.0` 后再登录。已经使用 2.1.0 时，先停止专用会话、网关并做备份，再按[升级说明](migration/README.md)操作。不要在旧目录运行 V1 补丁脚本。

## 演进历史

| 阶段 | 主要变化 |
|---|---|
| [早期提交](https://github.com/Cyrene963/hermes-patches/commit/28fb8e4) 到 [V1](https://github.com/Cyrene963/hermes-patches/tree/9e6c10898f06ba404b80002167d0206278ffd4b0) | 保留图谱、分类、回滚、网关和补丁实验的历史 |
| [2.0.0](https://github.com/Cyrene963/hermes-patches/commit/13708c253eeab2f9c4c8fb2dc20d95580a891933) | 迁到独立插件，开始限制上下文和工具开销 |
| [2.0.1](https://github.com/Cyrene963/hermes-patches/commit/2b7ffcffabf151572bf31d03b4b191f1aa0bad97) | 增加双版本回归、v1.0.8 适配和恢复时的去重 |
| [2.1.0](https://github.com/Cyrene963/hermes-patches/tree/981339c0dcd6518e38825024d657592437d17f56) | 回到官方入口，按轮选模型，增加 Telegram 收发测试 |
| 2.2.0 | 只在发请求时加入相关备忘。加入局部关系检索、自动提取、更正、回放修复、旧库导入和升级回退测试 |

历史代码和工作流仅供追溯，运行前需要另行审查。
