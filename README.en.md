# Hermes Patches · 3.1 trial

[简体中文](README.md) · [User guide](docs/guide.en.md) · [Sharing a Telegram bot](docs/telegram.md#english) · [Evidence](REPORT.md) · [Architecture](ARCHITECTURE.md)

**A community memory plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent).** Continue a project from your phone, check what you said months ago or compare a new decision with an earlier choice, its outcome and an exception. Use the regular `hermes` command or a private Telegram chat.

The plugin retrieves records locally. Selected passages travel with your question to the answering model you configure. A local record has a source ID you can inspect.

> **Small-scale trial.** We tested the official Hermes [v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) and [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7) clients with simulated accounts. Version 3.1 uses the `memory_lite` plugin and `install.py`. Keep the historical [V1 patches](https://github.com/Cyrene963/hermes-patches/tree/archive/v1) and their `install.sh` in a separate installation.

## Start here

| What you want | Where to start |
|---|---|
| Use a configured instance | Run `hermes` in the shell on the host running that profile. Use `hermes --resume latest` to reopen the previous conversation. |
| Set up a new instance | [Install the plugin](#install-in-an-isolated-profile) · [Use your own local text model](docs/guide.en.md#use-your-own-local-text-model) |
| Use a phone or invite a friend | [Private Telegram chats and permissions](docs/telegram.md#english) |
| Bring your own notes | [Review excerpts](docs/guide.en.md#select-your-own-words-from-a-conversation) · [Import a collection](docs/guide.en.md#preview-and-apply) · [Count a complete table](docs/guide.en.md#count-an-entire-table) |
| Upgrade | [Backups, migration and rollback](migration/README.md) · [Version history](docs/guide.md#演进历史) |

## Check whether a memory reached the model

With multilingual retrieval installed, send each line as the **owner** in Hermes or a private Telegram chat. Use the fictional example below. You can ask the question in a fresh session on the same server.

```text
/memo lang en
/memo save Dejé el afinador de guitarra en el bolsillo exterior de la funda.
Where did I put the guitar tuner?
/memo why
```

The Spanish quote puts the tuner in the outer pocket of the case. Wait for the answer, then send `/memo why` in the session where you asked. Read the original with `/memo source d1`, replacing `d1` with your actual ID.

Now ask “What brand is my tuner?” The source does not say. A receipt shows which archive excerpts the plugin delivered. The answer can still be wrong. [Try a decision with a linked outcome and exception](docs/guide.en.md#record-a-decision-and-its-consequences).

## Can two people use one bot?

By default, the bot accepts a single owner. A trusted group of **2 to 8 people including the owner** can use separate DMs after an administrator configures both the roster and the allowlist. Adding a second ID to the single-owner allowlist alone causes the plugin to reject Telegram DMs.

| Setup | What belongs to each person |
|---|---|
| Owner on CLI and Telegram | Both use the owner's notebook, archive and decision records. The conversations have separate histories. |
| A trusted member on the same bot | Separate small notes, graph, vectors and usage counters keyed by numeric Telegram ID. The quoted archive, decision journal and optional archive review are owner features. |
| Two full personal assistants | Use separate operating system accounts, Hermes homes, model credentials, bots and gateways. |

In team mode all Telegram users, including the owner, get text and `/memo` only. The owner can grant specific project facts to one member. **The server administrator can read plaintext storage.** One gateway still uses a common model configuration. The plugin does not provide independent billing or separate provider logins. Keep personal subscriptions private and use a service approved for the group. [Check permissions and try the two-person test](docs/telegram.md#english).

## What leaves your machine?

- Local search combines vectors, full text and reranking. Ordinary archive recall adds up to three passages within 640 UTF-8 bytes, with no extra chat call for selection by default. This limit excludes other context, prior messages and tools.
- The answering model receives the message and selected evidence. Optional review can send more excerpts to a second model. [Modes and limits](docs/guide.en.md#choosing-what-leaves-your-machine)
- Before a turn that should skip automatic retrieval and learning, send `/memo pause` and wait for confirmation. Restore with `/memo resume`. Manual commands, Hermes history and Telegram have their own behavior.
- SQLite databases and backups are plaintext. Withdrawal stops future plugin retrieval. Earlier replies, recipients' copies and historical backups can still contain the information. Keep credentials and other people's private material out.

## What works today?

The long-term goal is a personal assistant that can predict a preference, challenge an assumption and complete work with permission. Today, use it to check sources, pick up a task, review decisions or prepare drafts. Predictions confer no authority to act.

| Test | Observation |
|---|---|
| [Archive size](REPORT.md#一亿字符的合成库) | 71,000 synthetic records with repeated padding. Only approved excerpts were indexed. First lookup took 17.38 seconds, median warm lookup 0.87 seconds. Answer generation and networking were excluded. |
| [Choices](REPORT.md#真正选对了多少) | A local 2B model answered 206 of 450 adapted questions correctly without memory and 267 with simulated approval of all suggestions. Three previously correct answers became wrong. |
| [Missed evidence](REPORT.md#扩展到-197-份彼此独立的档案) | In 394 questions across 197 fictional profiles, the intended ordinary quote ranked first 284 times. It reached the answering model only 10 times. |
| [Input size](REPORT.md#一句短问题会发多少内容) | For one short question on v1.0.8, estimated inputs were 10,477 tokens with stock tools, 4,211 with fewer tools and 3,893 in the trial configuration. Tool choice accounted for most savings. No real bill was measured. |

[Read the English evaluation notes](docs/guide.en.md#what-has-actually-been-measured) and [try a personal comparison](docs/guide.en.md#remembering-forecasting-and-challenging-a-choice). Score the forecast, the advice and the time saved separately.

## Install in an isolated profile

Use a dedicated, unprivileged account on Linux x86-64 with the official Hermes client installed. Get the trial branch in your **shell**, then follow the [installation guide](docs/guide.en.md#install-in-an-isolated-profile) to create a fresh `HERMES_HOME` and verify the local encoder.

```bash
git clone --branch refactor/native-memory-v2 https://github.com/Cyrene963/hermes-patches.git
cd hermes-patches
```

The default provider setup assumes access to Sol and Astra. Automatic routing has language limits. You can [select a model manually](docs/guide.en.md#keep-model-selection-manual) or [use a local text model](docs/guide.en.md#use-your-own-local-text-model).

## Trial and feedback

[Trial branch](https://github.com/Cyrene963/hermes-patches/tree/refactor/native-memory-v2) · [Review](https://github.com/Cyrene963/hermes-patches/pull/12) · [V1 archive](https://github.com/Cyrene963/hermes-patches/tree/archive/v1) · [Contribute a fictional test](CONTRIBUTING.md)

Documentation and checks follow the trial branch. Before merging, verify live connectivity, cross-device use, isolation, correction, withdrawal, answer quality and costs in the field. Keep chats, profiles, databases and credentials out of public reports. This branch does not yet specify a project license.
