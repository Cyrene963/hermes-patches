# 升级、迁移和回退

以下操作由维护者在 **Linux 项目根目录的 Shell** 中，以拥有专用 Hermes 目录的普通账户执行。核对 `HERMES_HOME`、版本、工作区、文件所有权、空间和独立备份。请把备份、导出和配置放在仓库外的私有目录。

## 从 2.1.0 或 2.2.0 升级

支持 [981339c](https://github.com/Cyrene963/hermes-patches/tree/981339c0dcd6518e38825024d657592437d17f56) 和 [a839731](https://github.com/Cyrene963/hermes-patches/tree/a83973164b0304459e9c1610ca251b36a632cbb8) 的原版插件。先退出专用会话和网关，等待空闲进程退出。核对 `hermes gateway status` 和实际进程。升级器检查 `gateway.pid`，发现残留时先核对进程。

先在独立副本演练。保留原插件、配置、数据库的一致快照，并单独保留授权与会话备份。确认操作目录后执行。

```bash
umask 077
python3 install.py --home "$HERMES_HOME" --upgrade
python3 install.py --home "$HERMES_HOME" --check
hermes plugins info memory_lite
```

- [升级器](upgrade.py)核对独立目录标记、文件所有者、旧版文件集和逐文件摘要。检测到附加文件或旧插件被修改时停止。未知版本需先独立审查。保留 `.memory-lite-v2` 标记的原因是兼容独立目录。查看 `hermes plugins info memory_lite` 确认实际版本为 3.0.0。
- 在原目录同级创建私有 `.memory-lite-pre-3.0-*` 目录，仅保存旧插件、配置和本人的备忘库。用 SQLite backup API 和 `quick_check` 校验后，逐行比较原记录和用量。2.2 还比较结构化事实、前一版、候选、图边、别名、归类和偏好表。原授权和会话仍在原地。
- 旧配置与原模板相同时才替换。保留过定制的配置需对照 [profile.yaml](../profile.yaml) 检查模型、工具、身份、学习和 Telegram 设置。关闭自动提取可在首轮问答前使用 `/memo auto off`。本地语义模型单独安装。
- 正常异常会触发事务回滚并还原切换中的配置和插件。断电、硬件故障或其他写入进程仍需核对快照。
- 先核对本机 `/memo list`、`/memo profile`、`/memo work`、`/memo pending` 和 `/memo why 问题`，再恢复对话。旧版附加备忘仅在确认来源后从新请求中去除，原会话库保持原样。

## 从早期 3.0 试验提交切换

试用分支的 `b1dd88f` 和后续验收版都显示 3.0.0，维护时请核对完整提交及 `install.py --check`。两者使用相同的数据库结构和模型版本。新版多一个 `intent.py`。不要在这两个 3.0 构建之间运行 `--upgrade`，它只接受上节列出的旧插件。

先退出各端，确认专用网关停用，再备份配置、插件、个人和所有成员的数据库。在独立临时目录执行新版 `install.py`，只取生成的 `plugins/memory_lite`。用旧提交的 `--check` 核对正在使用的插件，并排除自行增加的文件。把旧插件整目录移到专用目录之外留作备份，换入新版完整插件目录，保留原账户及权限。使用新版 `--check` 和官方 `hermes plugins info memory_lite` 验收。配置、原数据库、检索模型链接、授权和历史保留原位。如验收未通过且尚无新写入，恢复旧插件目录并用旧版检查。已有新写入时先核对差异。

## 启用和停用本地检索

在 Hermes 进程退出后执行。示例中的检索运行环境独立于 Hermes 的 Python 虚拟环境。测试平台为 Linux x86_64、Python 3.11 和 uv 0.14.0。

```bash
runtime="$HOME/.local/share/hermes-encoders/e5-bge-v1"
python3.11 prepare_encoder.py --dest "$runtime"
python3 install.py --home "$HERMES_HOME" --attach-encoder "$runtime"
python3 install.py --home "$HERMES_HOME" --check
```

`prepare_encoder.py` 会从固定修订下载模型，按清单校验，并用带哈希的依赖创建独立虚拟环境。启动和重建会读取本人的现有备忘。`--from-assets 目录` 可复用[清单](../memory_lite/encoder.py)指定的四个同名文件，首次安装 Python 轮子仍需可用来源。只允许挂接由自己核验的运行环境，其中的 Python 会以 Hermes 账户权限执行。已有运行目录会被保护。已挂接相同路径时可以再运行一次挂接命令检查和补齐索引。

挂接会建立 `plugin-data/memory_lite/encoder` 符号链接，先完成测试和本人库索引。导入的各成员在自己的私聊里执行 `/memo reindex`，再看 `/memo status` 的向量覆盖。启动后故障会暂时退回关键词和图谱。要停用检索，先停专用会话和网关，核对该链接确实指向预期目录且备份名不存在，再把链接改名为 `encoder.disabled` 并重新打开 Hermes。保留原权重和已有向量。恢复时核实符号链接的目标和文件摘要，再改回原名。

## 回退

先退出专用会话和网关，另存最新插件、配置、全部个人及成员数据库和检索环境指向。把切换前同一时间点的插件、配置和数据库放入隔离副本，检查 `quick_check`、用量、记录和对应的旧版安装校验。核对升级后的授权、会话、删除、更正和新增记录，避免用旧库直接覆盖新数据。

2.1、2.2 均不理解 3.0 的成员、授权、时效和场景数据。2.1 还可能把项目字段视为全局关键词，并重放旧附加内容。不要混用数据库版本。回退到单人版本前移除多人配置，确认 Telegram 白名单只有本人。经本人复核的必要新记录可以按旧版支持的格式逐项重建。

## 从早期图谱按需迁移

每批只接收有权使用的一个私人命名空间。原始命名空间到接收者的对应关系必须由维护者核实。数据格式参照 V1 的[表定义](https://github.com/Cyrene963/hermes-patches/blob/9e6c10898f06ba404b80002167d0206278ffd4b0/agent/memory_graph/db/models.py)、[行级权限](https://github.com/Cyrene963/hermes-patches/blob/9e6c10898f06ba404b80002167d0206278ffd4b0/db/rls_migration.sql)与[可选敏感等级](https://github.com/Cyrene963/hermes-patches/blob/9e6c10898f06ba404b80002167d0206278ffd4b0/db/security_level_migration.sql)。原库保留不动，先使用可信离线快照。没有旧库时可以跳过本节。

### 导出

用仅有必要读取权限的 PostgreSQL 账户连接快照，沿用原有权限验证。请使用已配置的安全连接方式。不要把密码放进命令、仓库和聊天。在 **Bash** 中指定经确认的私人命名空间。下面创建独立私有工作目录。

```bash
set -e
umask 077
work=$(mktemp -d "$HOME/hermes-import.XXXXXXXX")
read -r -p '私人命名空间 ' ns
psql -X -qAt -v ON_ERROR_STOP=1 -v owner_namespace="$ns" \
  -f migration/export.sql > "$work/graph.memory-export.json"
source_file="$work/graph.memory-export.json"
```

SQL 在只读事务中工作，检测到 V1 的 `set_app_context` 时用非管理员模式绑定本人的命名空间。已绑定其他命名空间时拒绝导出。来源表为 `mg_paths`、`mg_edges`、`mg_memories`、`mg_glossary_keywords`。导出文件可能包含个人信息和不适合召回的内容，务必妥善保管。

已有这四张表的离线 SQLite 副本时，可跳过 `psql`，用同样的私有工作目录和 `ns`，将 `source_file` 设为该副本路径。采用 `mode=ro` 和只读查询。不要传入运行中的用户库、陌生来源或未经认证的远程备份。JSON 文件上限为 64 MiB。

### 预览与写入

```bash
python3 -m migration.v1 "$source_file" --namespace "$ns"
```

只打印候选条数、关系数、附加标签数、跳过原因、容量和是否实际写入。名称、正文和原始标识不输出。先检查这些数字，在本地审阅源内容，确认没有私人敏感材料。只把确认过的结果导入**新建的空白测试目录**。

```bash
python3 install.py --home "$work/staging"
python3 -m migration.v1 "$source_file" --namespace "$ns" --apply-to "$work/staging"
python3 install.py --home "$work/staging" --check
```

- 当前版本唯一且可见、无披露条件的短事实才可迁移。有 `security_level` 时只允许明确标为 `private` 的记录。受限、缺失或循环依赖的上级会阻止相关节点导入。历史废弃版本、占位正文和无法用短触发词表达的条目跳过。占位路径下符合条件的子项可通过完整 URI 检索。
- 保留可接受条目的 URI、部分术语和有效显式关系。每个节点最多 32 个来源标签，短触发词为 2 至 48 个字符。原始身份和节点编号不作为备忘名称，使用稳定摘要。摘要不保证匿名性。超过 2,048 条拒绝整批写入。需要先在源端缩小到合适的经审查范围。
- 在事务内比对写入、边和标签。重复执行完全一致的导入不会制造重复版本。拒绝与已有备忘直接合并。没有迁移 V1 的访问日志、所有历史快照、完整网页、向量索引、公开区和多用户权限系统。每个私人命名空间单独进入明确指定的成员库。不会迁移共享授权。
- 测试目录不会自动替换正在使用的目录。请在隔离环境用相同问题、别名和相邻项目检查召回，再决定是否切换。需放弃迁移时保留原库和当前使用目录，停止使用该测试目录即可。

### 多人测试目录

先按[多人配置](../ARCHITECTURE.md#多人共享)在空白测试目录设置固定成员映射。用能读取该配置的 Hermes Python 或装有 PyYAML 的独立测试环境执行。每次只对一个已审核的命名空间运行。例中的 `mei` 是目标别名，实际导入时必须与配置和数据归属相符。

```bash
python3 -m migration.v1 "$source_file" --namespace "$ns" --member mei --apply-to "$work/staging"
```

多人配置下，即使导入给所有者，也必须显式提供 `--member`。未知成员、缺失成员、错误名单或已有其他内容会阻止导入。成员名不会被当作路径。不会推断原始用户与新 ID 的对应关系。新库的共享需由所有者逐项授权。
