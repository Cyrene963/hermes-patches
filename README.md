# Hermes Patches 3.0

**日常只用官方 `hermes` 或 Telegram 私聊。** 这个插件让你换设备后还能接着一个项目做，按对象起草消息，按你确认过的偏好选方案。它能记住你说过的内容、接受纠正、忘掉旧记录。临时对话、日常记忆和多人共享各自有边界。

已在 [Hermes v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 和 [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) 的官方入口试验。向量检索在本机运行，主回答仍交给配置的模型。**这是一套可试用的个人助理，尚不能证明它会像本人一样判断、持续办事或对外承诺。** 公开测试使用合成资料，真实账号、费用和本人感受需要另行验收。

[测试结果与失败样例](REPORT.md) · [架构和数据边界](ARCHITECTURE.md) · [升级、迁移和回退](migration/README.md) · [V1 归档](https://github.com/Cyrene963/hermes-patches/tree/archive/v1)

## 已安装时怎么用

第一次在**服务器 Shell** 运行以下两行。在官方页面完成授权，把验证码和密钥留在自己设备上。

```bash
hermes auth add openai-codex --type oauth
hermes
```

以后只运行 `hermes`。要恢复之前的完整会话，用 `hermes --resume latest`。换到同一台服务器上的另一个新会话时，也能用已保存的个人记忆。电脑或平板若另装了独立 Hermes，它们不会自动同步。

要用 Telegram，在同一个专用账户和目录运行 `hermes gateway setup`，选择 Telegram 和 Automatic，按向导操作。只允许本人一个数字 ID，关闭群聊和允许所有人的选项。用 `hermes gateway status` 检查，未运行时可在单独的服务器 Shell 执行 `hermes gateway run` 前台试用。一个机器人只交给一个网关轮询。参见[官方说明](https://hermesagent.com/docs/user-guide/messaging/telegram)。

## 直接用日常语言试一遍

每句单独发送，等本轮正常结束。例子中的项目名和事实都是虚构的。

| 先告诉 Hermes | 之后可以这样问 | 应当看到的行为 |
|---|---|---|
| 星舟项目已完成接口联调，下一步做压力测试。 | 在新会话里说「继续上次的项目」 | 带出接口联调和压力测试。多个待办或全部过期时先确认 |
| 星舟项目的别名是 Orion。再单独说「星舟项目的数据库是 PostgreSQL。」 | Orion 用的是什么数据库？ | 通过别名找到数据库。说「更正，星舟项目的数据库改为 MariaDB。」能更新旧值 |
| 请记住，我的自行车停在地下车库的蓝色门旁。 | Where did I park my bike? | 已安装本机检索模型时，可跨语言找到蓝色门 |
| 我给同事写消息喜欢先说结果，用两句短句。 | 按我的语气给同事写消息，接口已验收，周三开始联测。 | 参考同事场景的偏好，只给草稿。给客户写信时不沿用这条偏好 |
| 我选方案时优先考虑方便回滚，其次才是成本。 | 按我的偏好比较这两个方案。 | 带入本人明确说过的取舍。要临时换标准，在本轮说清楚 |
| 以后发消息前先给我确认。 | 给客户起草一封邮件。 | 识别到起草意图时整轮禁用工具。确认发布仍由本人完成 |

纠正它可以直接说「更正，以后帮我回复客户时，开头先称呼对方，正文控制在两句。」下次说「帮我回下客户，周五开始联调。」时才带上新的客户风格。再提供写作示例时，先说清风格，后给示例。同一场景下较旧的样稿仍保留在个人资料中，后续起草不会把它和更新的风格一起发给模型。临时改变取舍可以说「这次只考虑速度，两个方案怎么选？」下次问「两个版本都能用，建议我选哪一个？」时仍能参考原来的偏好。

有正在进行的对话时，简短的「继续」优先接着当前话题。明确说「接着上次的项目」或「咱们上回做到哪儿了？」会查未完成的交接。进度和下一步 14 天后停止自动召回。自己说「星舟项目已完成压力测试。」可以关闭对应待办。

**学习从本人陈述开始。** 它只对可识别的短句自动提取。对冲突、新习惯或跨项目推断先列为待确认。比如先说「我为星舟项目选择双环境发布，因为方便回滚。」，另一次说「银杏项目我最终选了保留旧镜像，因为可以快速回退。」。没有已知决策偏好时，可以在 `/memo pending` 查看推断，再决定是否接受。多段聊天、隐含意图和随口一提可能被跳过。

## 模型和用量

- 默认 GPT-6.2 Sol · medium 处理一般任务。本地规则把架构设计、技术路线、定方向等交给 GPT-6.3 Astra · high。开头写「请用 Astra」或「用 Sol」可指定。一次工具循环内沿用本轮选择，下一轮重新判断。
- 自动切换要求默认 Sol、`openai-codex`、Responses 和兼容的推理设置。仍需账号有相应模型权限。两个测试版本没有把 `infinite` 解析为可用强度，未证实它节省费用。
- 默认不额外请求模型做路由、提取和复盘。命中后每个模型请求至多加 3 条备忘，总共不超过 640 个 UTF-8 字节。工具回合仍可能多次传输这一小段。长会话压缩、工具和模型输出另计。
- 个人版保留少量文件、终端和任务工具。工具拥有运行账户的实际权限。草稿保护无法替代系统账户隔离。多人模式只对受信任的小组开放，Telegram 限文字和备忘管理，见[配置示例](ARCHITECTURE.md#多人共享)。

## 可选检查

在 **Hermes 输入框或 Telegram 私聊** 使用。管理命令本身不调用远程模型。

| 命令 | 作用 |
|---|---|
| `/memo status` | 查看个人库容量、向量覆盖、共享数和检索状态 |
| `/memo profile` · `/memo work` | 查看已保存的个人偏好和项目事实，含来源与版本 |
| `/memo graph Orion` | 查看本人的项目关系或已获准读取的共享资料 |
| `/memo find 问题` · `/memo why 问题` | 查命中内容，或查看原因、版本和语义分数 |
| `/memo pending` · `/memo accept 1` · `/memo reject 1` | 查看候选，确认或拒绝对应编号 |
| `/memo auto off` · `/memo auto on` | 停止或恢复自动学习。关闭会清空候选，已保存的记忆仍可召回 |
| `/memo usage` | 按 UTC 日期、请求类型和模型看用量，输入已含缓存 |
| `/memo list` · `/memo help` | 查看记录和手工管理用法。列表可追加页码 |
| `/memo reindex` | 已安装本地模型时，重建本人的向量。满库可能需要几十秒 |

手动保存可用 `/memo release 发版,发布 发布前跑完整回归`。如列表显示 `release@2`，可用 `/memo undo release 2` 恢复上一版，或 `/memo forget release 2` 删除。手工条目为单行，支持 1 至 8 个触发词。

**数据边界**　SQLite 和备份是明文。命中的信息会随请求交给回答模型。删除会停止该条的后续召回并清理其当前索引、授权和可撤回版本。用户原话、既往回复、先前接收方、摘要和备份仍可能保留这些信息。请勿把验证码、密钥或敏感资料作为备忘。

## 维护者安装

在 Linux x86_64 的普通系统账户下，先准备官方 Hermes 和 Telegram 依赖。选择全新的独立 `HERMES_HOME`。安装器会拒绝覆盖已有目录。以下在项目根目录的 **Shell** 执行。

```bash
umask 077
export HERMES_HOME="$HOME/.hermes-trial"
python3 install.py
python3 install.py --check
hermes plugins info memory_lite
```

确认 `memory_lite 3.0.0` 已启用。每次使用都要指向同一专用目录。旧版用户先看[升级步骤](migration/README.md)。不要同时运行历史补丁、旧记忆后端或多个入口脚本。

要启用本地语义检索，在同一环境安装 Python 3.11 和 uv 后继续。固定依赖和权重会下载到独立目录，Hermes 的 Python 环境保持原样。

```bash
runtime="$HOME/.local/share/hermes-encoders/e5-bge-v1"
python3.11 prepare_encoder.py --dest "$runtime"
python3 install.py --attach-encoder "$runtime"
python3 install.py --check
```

下载和自检仅在初始化时需要联网。运行期以 CPU 推理，模型进程空闲约两分钟后退出。缺少模型仍有关键词和图谱查询。可用 `/memo status` 验证本地状态和覆盖率。

## 演进历史

| 阶段 | 关键变化 |
|---|---|
| [早期提交](https://github.com/Cyrene963/hermes-patches/commit/28fb8e4) 至 [V1](https://github.com/Cyrene963/hermes-patches/tree/9e6c10898f06ba404b80002167d0206278ffd4b0) | 保留图谱、分类、回滚、网关和补丁实验 |
| [2.0.0](https://github.com/Cyrene963/hermes-patches/commit/13708c253eeab2f9c4c8fb2dc20d95580a891933) · [2.0.1](https://github.com/Cyrene963/hermes-patches/commit/2b7ffcffabf151572bf31d03b4b191f1aa0bad97) | 独立插件、双版本回归、上下文限制 |
| [2.1.0](https://github.com/Cyrene963/hermes-patches/tree/981339c0dcd6518e38825024d657592437d17f56) | 官方入口、按轮选模型、Telegram 收发 |
| [2.2.0](https://github.com/Cyrene963/hermes-patches/tree/a83973164b0304459e9c1610ca251b36a632cbb8) | 请求时召回、自动提取、局部关系、更正、历史回放修复和旧库迁移 |
| 3.0.0 | 本机向量和重排、多用户私有图谱、指定共享、跨端交接、按收件人起草和决策偏好学习 |

保留历史脚本和工作流用于追溯，运行前请独立审查。
