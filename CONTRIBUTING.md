# Testing a memory change

[简体中文](README.md) · [English introduction](README.en.md) · [Results and known failures](REPORT.md)

If you found a failure in your own language, a **fictional conversation** is the most useful way to show it. Change the names, dates, topics and numbers. Do not post your original conversation, screenshots of private chats, profile, database, keys, account identifiers or provider logs. This branch does not yet specify a project license.

## Locate the runtime change

The [installer](install.py) copies the files listed in `PLUGIN_FILES` into the isolated profile. Trace the [plugin entry point](memory_lite/__init__.py) to see who checks the sender, opens the turn, edits the outgoing request, gates tools and records usage. The [compatibility probe](memory_lite/compat.py) treats native support and a custom transport as reasons to leave the transport in place. The official client remains the entry point. Test fixtures, fitting scripts and evaluation results never have to run during a conversation.

## Start with one claim

Imagine two owners who write about the same studio. One values a quiet room. The other accepts noise for more space. If both get the same recommendation, a fluent explanation can obscure that their records never reached the model.

A report can be as small as this example.

| Part | Fictional example |
|---|---|
| Record | “Para grabar un podcast siempre elijo una sala silenciosa, aunque sea pequeña.” |
| Question | “Which room would I pick for a recording, a quiet booth or a larger lobby?” |
| Expected evidence | The owner's sentence about recording. Keep the original wording. |
| Different person | “Which room would a visiting artist pick?” The owner's preference alone cannot settle this. |
| Missing detail | “How much did the studio cost?” No amount is recorded. |
| Changed conditions | “This is a silent exhibition. Which room would I pick?” The recording preference might no longer apply. |
| Observation | Report whether a record appeared in the candidates, reached the answer model, and supported the answer. Include the Hermes and plugin versions. |

Ask one question per fresh conversation in an isolated test profile. `/memo why` shows the plugin's last-turn receipt. `/memo why <question>` previews local selection on the current archive. A preview can differ after an edit or when remote review was enabled. A candidate, a delivered quote and a correct answer are three different observations.

Repeat a positive case after withdrawing the designated record in the test profile. Check both the current user message and older messages in the outgoing request. A previously generated answer may contain the same fact. Withdrawing a plugin source cannot erase past answers or copies kept by another system.

## Choose a test

| Question | Entry point |
|---|---|
| Does a paraphrase in another language retrieve the original without guessing missing details? | [Language fixtures](regression/probe_languages.py) |
| Did a suitable quote fall out before ranking, after ranking, or at delivery? | [Scale](regression/probe_scale.py) and [independent profiles](regression/probe_personas.py) |
| Is this the speaker's own preference? Who is the answer for? | [References](regression/probe_references.py) and [namesakes](regression/probe_namesakes.py) |
| Did the system confuse a temporary instruction with a correction? | [Changes](regression/probe_changes.py) |
| Do two opposite histories change the forecast and the risk it identifies? | [Paired forecasts](regression/probe_foresight.py) and [new situations](regression/probe_case_transfer.py) |
| Are the numbers about the whole collection or a subset? | [Local table tests](tests/test_measure_page.py) |
| What gets sent in an actual Hermes session? | [CLI](regression/probe_console.py) and [simulated Telegram](telegram_smoke.py) |

Use native expressions. Keep language-specific command help separate from semantic selection. Exact matches are appropriate for document IDs, command syntax and authorization checks. For a language change, include a paraphrase, a nearby negative, a second person and a withdrawal. Avoid hard-coding an example, its answer or a language list into the selector.

## Run locally

Use a Linux development shell in a clean checkout. The [verification workflow](.github/workflows/verify.yml) pins the packages and both supported upstream commits. Install Node.js to exercise the browser logic tests. The Python suite reports skipped tests if the runtime is unavailable.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install pytest==9.2.0 ruff==0.17.7
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m pytest -q -ra
```

To reproduce the published 3.1 measurements, start with the release checkout and verify the bundled fixtures against the [pinned results](evidence/native-3.1.0.json). Read each input as bytes. The check below covers the bundled JSON data and calibration parameters. It does not fetch models or external datasets.

```bash
python3 - <<'PY'
import hashlib, json
from pathlib import Path

paths = json.loads(Path("evidence/native-3.1.0.json").read_bytes())["fixture_sha256"]
for name, expected in paths.items():
    if hashlib.sha256(Path(name).read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Fixture changed: {name}")
print(f"Verified {len(paths)} files")
PY
```

For real multilingual retrieval use the [verified local encoder](README.en.md#install-in-an-isolated-profile). Set `runtime` to that directory. Run the probes as a regular user with assertions enabled. Tests with the official client require the absolute virtual-environment executable from the specified Hermes checkout. Never point test fixtures at a live gateway, an existing profile or a wrapper that overrides `HERMES_HOME`.

```bash
.venv/bin/python -m regression.probe_languages --encoder "$runtime" --additional --check
.venv/bin/python -m regression.probe_foresight --encoder "$runtime"
.venv/bin/python -m regression.probe_case_transfer --encoder "$runtime"
```

To check what actually reaches the answering model across sessions, set `upstream` to the pinned upstream checkout with its official virtual environment. The [creator trial](regression/creator_session.py) shares a fresh profile between the official gateway and fresh CLI clients. It sends seven questions to a local simulated provider, examines the request bodies and checks whether correction and withdrawal take effect. The simulated replies are fixed. They cannot demonstrate prediction quality.

```bash
"$upstream/.venv/bin/python" telegram_smoke.py --creator --encoder "$runtime" --hermes "$upstream/.venv/bin/hermes"
```

Calibration reproducibility is separate from accuracy. Run the following only with the pinned multilingual runtime and its own NumPy. The temporary output is checked against the committed parameters without changing them.

```bash
candidate=$(mktemp)
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 "$runtime/venv/bin/python" -m regression.fit_preferences --encoder "$runtime" > "$candidate"
cmp memory_lite/preferences.json "$candidate"
```

Keep fitting examples separate from evaluation. Decide in advance what counts as an improvement and what losses make the change unacceptable. If a result informed your design, treat those examples as development material. Use fresh topics or people for the next check. Report useful evidence lost, material given to the wrong person, empty requests, answers made worse, added bytes and extra model calls alongside gains. A measured change in input size alone cannot establish the cost of a real task.
