# Hermes Patches 3.1 user guide

[Overview](../README.en.md) · [中文手册](guide.md) · [Telegram DMs](telegram.md#english) · [Checks](../REPORT.md) · [Architecture](../ARCHITECTURE.md) · [Migration](../migration/README.md) · [Contributing](../CONTRIBUTING.md)

A personal memory plugin for the official Hermes CLI and private Telegram conversations. It keeps small project notes and a separate archive of quoted sources. A user can ask a question in a different language from the source. Every automatically attached archive passage has a local ID. Check the passage before trusting an answer.

**To suspend automatic reads and learning, send `/memo pause` first and wait for confirmation.** Use `/memo resume` to restore them. Natural-language opt-outs can be missed. Hermes history, other tools and Telegram keep their own settings.

The examples below assume you are the owner. In [a shared bot](telegram.md#english), other members can use their own small notes. Quoted archives, decision records and extra archive review are owner features. Do not add another ID to a single-user bot without also changing the roster and tool settings.

A good first test is to **ask something the archive cannot answer**. In a dedicated profile with the multilingual encoder attached, enter these lines one at a time in Hermes.

```text
/memo lang en
/memo save Dejé el afinador de guitarra en el bolsillo exterior de la funda.
Where did I put the guitar tuner?
/memo why
What brand is my guitar tuner?
/memo why
/memo why What brand is my guitar tuner?
/memo search guitar tuner
```

Compare the two sets of source IDs. The Spanish sentence says the tuner is in the outer pocket of the case. It says nothing about the brand. A search result can be relevant and still lack the requested detail. Use `/memo source d1` with the actual ID in your receipt to inspect the original. To try a different language, keep the source and change the question.

When a question asks for a personal recommendation and direct retrieval returns nothing, the [local selector](../memory_lite/recommend.py) can supply one possible preference with its linked evidence. The existing encoder scores the question and each eligible passage. The [small local classifiers](../regression/fit_preferences.py) use fictional examples for requests, preferences, speakers, recipients and requests to skip memory. The classifiers never train on your conversations. The optional automatic assessment mode can mislabel an entire statement as a decision criterion. Check the original and its role. It can miss relevant constraints, especially across languages. It can also confuse your report of someone else's opinion with your own preference. Use `/memo why` on its own to check the last completed turn, or add a question to preview the local decision.

## Remembering, forecasting and challenging a choice

The long-term goal is a personal digital twin that can work on a person's behalf within explicit limits. That means recalling the right evidence, predicting how the person would weigh a new decision, offering an independent challenge and learning from the real outcome. A generated suggestion is no evidence that the owner followed it. A prediction grants no authority to act. Today's plugin supports retrieval, comparison, review and drafting. Reliable delegation remains unproven.

For a question about applying past experience, the local reader may attach one complete, explicitly linked decision after ordinary retrieval found no direct match or relevant preference. A prior choice needs a recorded outcome. Any linked exception must fit alongside it, within the same three-record and 640-byte limit. The prompt identifies this as an analogy. It reuses local vectors. A similar choice made under different conditions can be misleading.

Personalization here comes from records and retrieval. This plugin does not scan your devices, crawl your address book or train model weights on private conversations. The source remains in your archive. Selected excerpts can be sent to the configured answering model.

Suppose you are making a science video. Reusing an opening once led to more plays, yet returning viewers left early. Would you do it again for a different audience? Ask Hermes to separate your likely choice from its independent recommendation, cite the strongest exception, and say what would change its mind. Compare the [fictional creator journal](../examples/creator-journal.jsonl) and the [separate table snapshot](../examples/creator-snapshot.jsonl) in an empty test profile.

For a personal check, record your choice privately before looking at the forecast. Keep that choice and the later outcome out of the model's history, tools and archive. Save the forecast and evidence IDs before revealing what happened. Grade the match and the usefulness of any challenge separately. Record warranted uncertainty and missing evidence. A good prediction never authorizes a commitment or an external action.

## Choosing what leaves your machine

| In the official Hermes input box | Behavior |
|---|---|
| `/memo pause` · `/memo resume` | Suspend or restore automatic note and archive reads and learning. Explicit management commands, model routing, and Hermes chat history are separate. |
| `/memo deep off` | Manual archive operations only. The small project notebook keeps its settings. |
| `/memo deep read` | Default. Local retrieval can send matching excerpts to the main answer model. No extra model request for archive selection. |
| `/memo deep suggest` | Opt into local suggestions with the multilingual encoder. Keeps normal archive recall. Only the latest candidate is available to review in the same session for up to 30 minutes. |
| `/memo deep on 8` | For eligible messages ask Sol to assess evidence or propose a quote. Allow up to eight attempts per UTC day, then fall back to read mode. |
| `/memo deep auto 8` | Also allow a complete quoted current message to be saved after a successful turn. Corrections, linked counterexamples and partial quotes still require confirmation. |
| `/memo pending` · `/memo accept p1` · `/memo reject p1` | Review proposals. Use the ID shown by your own installation. |
| `/memo auto off` | Stop automatic learning and discard pending suggestions. Existing records remain available for retrieval. |
| `/memo cases` · `/memo archive` · `/memo status` · `/memo usage` | Inspect decisions, collections, index coverage and local usage counters. |
| `/memo source d1 manual` · `/memo source d1 restore` | Keep an owner quote and its linked records for manual search only, or let the existing settings apply to the whole group again. Check the ID first. |
| `/memo forget d1` · `/memo forget a1` | Withdraw a document or an entire collection from future retrieval. Verify the ID first. |

Immediately after a reply, send `/memo why` in the same session to check which archive IDs the plugin added to the last completed main request. A receipt tells you what evidence was provided. It cannot establish that the answer is correct. It excludes project notes, prior messages and auxiliary review. A new turn, cancellation, interruption, profile edit, process restart or session change can make the receipt unavailable.

`/memo why your question` instead shows a local read preview for archive questions, including the selected IDs and byte count or a reason to skip. `/memo search` can show weaker candidates. Neither asks Sol to reassess the evidence.

A note you wrote may describe someone else’s opinion. Multilingual retrieval uses local scores to check whose preference it is and who will use the recommendation. It can still mix up people, especially [different people with the same name](../regression/probe_references.py). To keep a note about your brother’s suitcase for reference, check the ID with `/memo source d7` and use `/memo source d7 manual`. You can still look it up with `/memo search suitcase`. Automatic lookup and optional assessment omit the passage, its connected revisions and observations, and future records linked to them. Restore applies to the whole group and leaves any pause in effect. Previous conversations and other independent copies are unaffected.

Natural-language opt-outs can be missed in any language. Use `/memo pause` **before** sending a message that should skip automatic memory. Your message still goes to Hermes and its main model.

For the owner, `deep suggest`, `deep on` and `deep auto` replace automatic field extraction and the optional legacy classifier. Previously stored project notes remain available. The older writer stays off even after a timeout or an exhausted daily allowance. Returning to `deep read` or `deep off` restores the local field behavior when automatic learning is enabled.

To try local suggestions, use `/memo deep suggest` in a verified owner session with learning enabled. Send `Prefiero las butacas del pasillo cuando voy al teatro.` as an ordinary message and wait for the answer. In the same session, run `/memo pending`. Review the exact sentence. Use the displayed `/memo accept s…` or `/memo reject s…` with its current code. Approval stores the sentence as an ordinary source with no inferred rule. This mode reuses local encoder outputs with no extra chat request. It can miss a preference or nominate a passing remark. Use `/memo save` when an exact record matters.

Unconfirmed session suggestions stay out of the plugin database, retrieval and extra prompt context. Access expires after 30 minutes and can end earlier on restart, replacement, permission changes or notebook edits. Expiration is checked on access. Hermes can still keep the conversation and send it to the configured model. Telegram has its own history. The persistent `p…` proposals of the assessment and correction workflows are separate.

In the two optional assessment modes one call may include the current message and up to five owner excerpts. A follow-up can reuse still-valid source IDs from the last successful turn in this process and session. Ordinary replies have a 640-byte memory budget. A detailed comparison can use 1,536 bytes. These are UTF-8 sizes. The number of tokens varies. An attempt limit cannot cap a provider bill. A skipped or failed assessment suppresses matching legacy notes for that turn. The assessment itself may already have received the excerpts. Use `/memo pause` before a private turn.

Only passages marked `owner` qualify for automatic archive recall. Other and unattributed voices require an explicit local search such as `/memo search other question`. The personal archive is never published to team members. A turn that uses archive evidence disables tools in the supported request path. Any prediction is an estimate and any message composed on behalf of the user is a draft. Check the result yourself.

The database and backups are plaintext. The main model sees selected passages. Deleting an item cannot erase prior messages, recipients' copies, summaries or backups. Keep credentials and sensitive third-party data out. Authorization, a trusted local account and an isolated home matter more than pattern filters.

## Record a decision and its consequences

In **Hermes or your private Telegram chat**, send one line at a time. Replace `d1` in the following lines with the actual ID returned by the first command. The words can be in any language.

```text
/memo cases choice I chose the spacious room despite the noise.
/memo cases outcome d1 In our first meeting the voices on the recording were hard to hear.
/memo cases counterexample d1 For small-group discussions soundproofing matters more than size.
/memo source d1
```

The link records what happened. It does not establish the cause. Use `/memo cases help` to see the available roles. Use `criterion` for a personal priority or `advice` for advice you gave someone else. Outcomes require a choice. A counterexample can point to a choice or a criterion. Withdrawing a choice also removes dependent outcomes and counterexamples.

To correct a quote, use `/memo cases correction d2 replacement text` with the actual source ID. Compare `/memo source d2` with `/memo pending` before accepting or rejecting the returned proposal ID. The old record stays active until you accept. These explicit commands work while automatic learning is paused. They record today's UTC date. Use [dated imports](../migration/README.md) for historical entries. No provider request is needed to record or review a case.

When looking up current facts, both full-text and vector search exclude ended revisions before taking their first 32 candidates. Results tied to the old choice end with it. You can still inspect the old entry by ID. Deleting a replacement does not silently restore its predecessor. A later sentence in an imported conversation needs an explicit correction link to have this effect.

## Install in an isolated profile

Use the [3.1 trial branch](https://github.com/Cyrene963/hermes-patches/tree/refactor/native-memory-v2) and its `install.py`. The historical `install.sh` belongs to V1. Never layer both on the same installation.

The default setup targets Linux x86-64, Hermes [v1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) and [v1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7), the `openai-codex` Responses API, and the two model IDs in [profile.yaml](../profile.yaml). Confirm your provider and account support them. For a self-hosted installation see [Use your own local text model](#use-your-own-local-text-model). The archive runs locally with Python 3.11, uv, SQLite FTS5 and the pinned ONNX models. Start with a new dedicated local user and directory. Run these commands from the repository root in a **Linux shell**, with Hermes already installed.

```bash
umask 077
export HERMES_HOME="$HOME/.hermes-memory-trial"
python3 install.py
runtime="$HOME/.local/share/hermes-encoders/e5-m3-v1"
python3.11 prepare_encoder.py --multilingual --dest "$runtime"
python3 install.py --attach-encoder "$runtime"
python3 install.py --check
hermes plugins info memory_lite
```

The setup downloads pinned assets and verifies their digests. `--multilingual` uses [BGE v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3) with [multilingual E5 small](https://huggingface.co/intfloat/multilingual-e5-small). Omitting the flag uses the smaller Chinese and English BGE base reranker. The CPU worker exits after about two minutes idle. Keep this same `HERMES_HOME` for future commands. Use `hermes auth add openai-codex --type oauth` if the dedicated profile needs authentication. Start `hermes` normally. For Telegram use the [official setup](https://hermesagent.com/docs/user-guide/messaging/telegram), restrict access to verified direct messages and start one gateway for the bot. Start with a single verified owner ID. [Sharing with a trusted member](telegram.md#english) changes which commands and tools are available to everyone on Telegram.

Existing installations need an offline upgrade and a consistent backup of all notebooks. Check [supported revisions and rollback](../migration/README.md) before changing an existing profile. Keep membership and the encoder link with the profile. Do not mix current and old SQLite files.

### Keep model selection manual

The default dual-model setup can miss design requests outside a few Chinese and English phrasings. It can also promote a question about a previous design. Set `auto_route: false` in `plugins.entries.memory_lite.settings` in the dedicated configuration and restart that session to keep primary model selection in Hermes. This preserves recall. Requests in message text no longer switch models. With access to both configured models and Sol as default, enter `/model gpt-6.3-astra --once --reasoning high` in the **Hermes CLI** before the next task. This selects a model for one answer. The [routing experiment](../regression/probe_routing.py) measures why a multilingual classifier alone was kept out of billing decisions.

### Use your own local text model

For an existing [self-hosted Chat Completions server](https://hermesagent.com/docs/integrations/providers), use this alternative in a fresh directory. Supply the actual model ID and listening port. The server must meet your Hermes version's context requirements. Run in the **Linux shell** with `runtime` set to the prepared retrieval environment above.

```bash
umask 077
export HERMES_HOME="$HOME/.hermes-memory-local"
python3 install.py --local-model my-model --local-port 8080
python3 install.py --attach-encoder "$runtime"
hermes plugins info memory_lite
hermes
```

The installer creates a [text-only profile](../profile.loopback.yaml). Supply your own answer model and server. There is no Codex sign-in, automatic promotion, additional model assessment or tool use in this profile. Use the regular Hermes CLI or a verified Telegram DM. Without the encoder, skip the attach step and use explicit archive search or small notes. With the encoder, automatic read, cross-language retrieval and explicit correction work without an assessor. The usage report groups this model under `other`.

For automatic memory the plugin requires a matching model, `custom` provider, `chat_completions` protocol and exact `http://127.0.0.1:PORT/v1` address. It handles turns ending with plain user text. Check the identity of the service, forwarding, proxies and logs before providing any personal material. Loopback alone does not guarantee confidentiality. Telegram and other Hermes functions can use the network. Switching providers can still expose the ordinary conversation history. Isolate profiles accordingly.

## Bring a reviewed collection

### Select your own words from a conversation

Save [the quote review page](../migration/review.html) as an HTML file and open it in a trusted local browser with JavaScript enabled. It works offline. Try the fictional sample with an empty test profile first. Keep raw chats off GitHub, bots and web upload forms.

- Choose one unzipped UTF-8 file. The page accepts up to 64 MiB and 100,000 candidates. A passage longer than 131,072 UTF-16 code units is skipped.
- For a [ChatGPT conversation export](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data), the page follows the active `current_node` branch back through `mapping` and lists visible user text. Unsupported attachments, alternate branches and broken conversations are skipped. `C2.M5.P1` identifies the conversation, node on that branch and text part, counted from one.
- For [Telegram JSON](https://core.telegram.org/import-export), it matches your sender ID in direct chats, bot chats and Saved Messages. Enter your own numeric account ID if the export lacks one. Groups, marked forwards, bot-assisted posts, quotes and attachments are skipped. `T2.M5` means the fifth message in the second chat. TXT and Markdown notes use line numbers, such as `L7`.
- Check authorship and context. File formats vary, and even text you sent may be a quote or written for somebody else. Exclude sensitive data. Keep one continuous excerpt per candidate. Adjust the UTC date to the event date. Select the earlier decision before linking its outcome or counterexample.
- Open **Selected**, confirm your choices and export `reviewed-hermes.jsonl`. Closing the page discards unsaved selections. Only the approved excerpt is copied to both `excerpt` and `original`. Keep the original file separately for provenance. Protect the plaintext download and check any browser extensions, translation or cloud sync settings.

The page has no model, account connection or direct database access. The importer still checks privacy, dates, duplicates and links. Move just the reviewed file to a private directory and use its path in the preview below.

### Count an entire table

Download the [offline table page](../migration/measure.html). Open the fictional example. Of 274 science videos, 8 have **more than** 50,000 likes. One more is exactly on the boundary. Select “Night sky” to see its share of qualifying videos and its share of all videos side by side. The demo cannot be saved into your archive.

For your own table, use a UTF-8 CSV or TSV with headers and a unique ID per row. Choose optional calendar dates, an integer threshold, a sum and a grouping column. Counting distinct pseudonymous correspondents on one day needs no message text. Rows are verified before filtering. Give the measures short names. Check the units, date range, denominator and any explicitly selected category. Only approve the resulting sentence if you are happy to adopt it as a new dated fact. The original rows, file name and ID column stay out of the JSONL. Store the source table privately to recheck the calculation.

Use the normal import review below for `reviewed-snapshot.jsonl`. This is a static record. Changing or deleting the original file cannot update or withdraw it. Check its ID and withdraw the old record before replacing it. A request with a new threshold or time range requires a fresh calculation.

### Preview and apply

The importer reads a named file. There is no account crawler. Keep input files outside the repository. A basic UTF-8 JSONL line has five fields. Use the exact original script, a unique locator, an optional ISO day (empty if unknown), and a literal excerpt of at most 480 UTF-8 bytes. The original is limited to 8,192 bytes.

```json
{"locator":"entry-07","dated":"2025-03-01","speaker":"owner","excerpt":"I chose the train to draw by the window.","original":"I chose the train to draw by the window. The timetable was on the wall."}
```

Use `other` for a different speaker and `unknown` when unsure. Only the approved excerpt is embedded. The full source remains locally searchable with `/memo grep phrase`. Plain TXT and Markdown files default to `unknown`. Specifying `--speaker owner` for plain text attests that you authored **all** the passages. Long lines are split for retrieval. Every segment may be used. Avoid this option for mixed conversations.

For a reviewed journal, the [four fictional entries](../examples/decision-journal.jsonl) illustrate how to link a choice, an outcome and an exception without asking a model to infer the links. Advice given to a friend stays separate. After import, use `/memo cases` to locate the choice and `/memo source d1` with its actual ID to inspect the original. You can follow the latest four active links, return from an observation to its parent and trace a correction in either direction. Only the requested passage is printed. When the date of entry differs from the event date, the record shows both. Add `kind` only to dated owner records. Use `fact`, `episode`, `choice`, `criterion`, `advice`, `outcome` or `counterexample`. An outcome needs a `link` to the case-sensitive locator of an earlier choice in the same file. A counterexample may link to an earlier choice or criterion. An observation cannot predate its parent. Other roles cannot have links. Corrections require individual review.

Both the full source and approved excerpt are checked for repeats and withdrawals across speakers. The key uses Unicode NFKC, case folding and trimmed whitespace. An ordinary duplicate skips that entire record. A repeated or withdrawn annotated record aborts the batch to avoid losing part of a decision. Choose a distinct excerpt for each source. Keep the originals. Changes in wording can still introduce duplicate evidence.

Run the preview in the **Linux shell**. The installer and importer follow the process locale. Set `LANGUAGE=en` for English output. Verify the source, speaker and counts. Reuse the same file, label and arguments when applying the printed receipt. Only apply after reviewing the material.

```bash
python3 -m migration.import_archive --home "$HERMES_HOME" --file "$HOME/reviewed.jsonl" --source Notebook
```

After review, replace `PREVIEW_ID` below. The import checks all bytes again in a transaction. The final command can resume an interrupted index build.

```bash
python3 -m migration.import_archive --home "$HERMES_HOME" --file "$HOME/reviewed.jsonl" --source Notebook --apply PREVIEW_ID
python3 -m migration.import_archive --home "$HERMES_HOME" --index
```

## What has actually been measured

| Test | Observation | What this leaves open |
|---|---|---|
| [Cross-language queries](../regression/probe_languages.py) | Correct source attached first on 42 of 48 cross-language questions. For 7 of 48 questions missing a detail, some passage still reached the model. | These are three small collections. The 33 source languages have very few examples each. |
| [Paired decisions](../regression/probe_recommendations.py) | A fixed local 2B model answered 115 of 251 adapted [PrefEval](https://github.com/amazon-science/PrefEval) questions correctly without memory, 169 with the plugin and 223 with the intended passage supplied. | Results describe these English multiple-choice prompts. There was one regression with memory. |
| [Applying experience](../regression/probe_case_transfer.py) | Across 24 new fictional situations the intended decision reached the model 17 times, up from 10. Correct choices with that evidence present went from 7 to 14. | A local 2B model chose from a short list. The reader still supplied owner evidence 4 out of 24 times when asked about someone else. |
| [New profiles](../regression/probe_personas.py) | In 394 questions across 197 fictional profiles, the target description ranked first 284 times. Only 10 targets reached the answer model as ordinary quotes and 45 when labelled as criteria. | Based on a filtered [PersonaMem-v2](https://huggingface.co/datasets/bowen-upenn/PersonaMem-v2) metadata subset. No original long conversations or answer grading. |
| [Local suggestions](../regression/probe_pipeline.py) | On 450 adapted PrefEval questions, the same small model answered 206 correctly without memory, 267 after simulating approval of every suggested quote, and 288 after saving every preference manually. | Includes the 251 questions above. In the simulation, 64 answers improved and 3 regressed. These are offline development results. |
| [Growth](../regression/probe_scale.py) | On the same 200 questions, the intended preference reached the model 70 times with 20 records and 63 times with 71,068. | Many records share a template. A vector hit can still fail reranking or be withheld. |
| [Reported preferences](../regression/probe_references.py) | The local check prevented 8 of 36 misuses at the cost of 3 of 107 useful matches. It still confused namesakes in 17 of 24 cases. | Treat a citation as a pointer. Read the original, verify the person and confirm any consequence. |

For full denominators, version pins, controls and known failures, see the [report](../REPORT.md) and [machine-readable aggregates](../evidence/native-3.1.0.json).

## Limits and contributions

Free-text retrieval is independent of the command language. Commands have English and Chinese help. The older automatic project slots, style shortcuts, continuation and model routing still recognize mostly Chinese and selected English phrases. Recognition varies by language and input. The project has no verified measure of how closely an assistant can reproduce a particular person's decisions.

[Paired preferences](../regression/probe_choices.py) measure whether changing only the evidence changes the decision for two opposite fictional owners. [Withheld details](../regression/probe_grounding.py) check whether the generator can leave a citation empty. [External questions](../regression/probe_prefeval.py) test retrieval after changing the data source. [Recommendation choices](../regression/probe_recommendations.py) compare the same question with no memory, the actual plugin output and an explicitly supplied target preference. These diagnostics separate what the system retrieved, what the model received and how it answered.

[Start with a fictional test case](../CONTRIBUTING.md). A useful regression case contains a fictional source, an ordinary paraphrase, a question in another language and a nearby question the source cannot answer. Include who spoke and what changed over time. Do not submit real chats or private documents. Run `python3 -m pytest -q` and, for local retrieval, `python3 -m regression.probe_languages --encoder "$runtime" --additional`.
