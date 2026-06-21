# Ari User Guide

## What Ari Is

Ari is a Linux-first agent scaffold with:

- short-term session memory
- curated long-term memory
- indexed knowledge memory
- procedural lessons with `DO` and `AVOID`
- Telegram bot integration
- provider routing policy for local, free, and paid models
- optional live LightRAG backend for large knowledge memory

It is designed to keep useful knowledge across tasks without letting memory turn into a noisy log dump.

## What Ari Can Do

- open and close short-term work sessions
- store durable facts in long-term memory
- store large notes and reference material in knowledge memory
- save paired lessons that capture both successful and failed patterns
- search memory across layers
- review suggested memory moves
- archive long-term records into indexed knowledge
- expose the agent through Telegram
- register model providers and choose a provider for simple or deep tasks
- learn safer request pacing from provider errors by meaning, not only by HTTP status

## Core Advantages

- Local-first storage. Runtime state lives in `.ari/`.
- Three memory layers instead of one mixed log.
- Explicit lesson memory for "how to do it" and "what not to do".
- Searchable recall over both facts and knowledge blocks.
- Telegram bot progress workflow with reactions and one editable status message.
- Provider routing foundation for local, free, and premium model stacks.
- Live LightRAG can be enabled without giving up the local fallback path.

## Memory Model

### Short-Term Memory

Short-term memory stores active session notes while a task is in progress.

Use it for:

- temporary findings
- intermediate results
- working context

Important rule:

- when a short-term note is too long, Ari automatically builds a compact internal capsule for it
- prompt assembly and short-term retrieval prefer the capsule over the full verbose note

### Fact Memory

Fact memory stores short current-state facts in `key -> value` form.

Use it for:

- current user preferences
- active project settings
- values that may change over time

Important rule:

- when a new fact replaces an older fact for the same key, Ari does not keep both as equally current values
- the older fact becomes superseded, and only the current one is injected into the prompt
- simple declarative user messages such as `my id is 208118` can be captured automatically into fact memory
- current-oriented questions prefer active facts, while past-oriented questions can still recall superseded values

### Long-Term Memory

Long-term memory stores compact reusable items.

Use it for:

- stable facts
- distilled outcomes
- short procedural `DO` and `AVOID` summaries

### Knowledge Memory

Knowledge memory stores larger indexed blocks.

Use it for:

- long notes
- archived reference material
- full lesson blocks
- imported documents

Knowledge memory is local by default. You can optionally enable a live LightRAG backend:

- `ARI_AGENT_KNOWLEDGE_BACKEND=lightrag`
- `ARI_AGENT_LIGHTRAG_API_BASE=http://127.0.0.1:9621`
- `ARI_AGENT_LIGHTRAG_TIMEOUT_SEC=30`

In that mode:

- Ari still stores knowledge locally in SQLite
- `ingest` and `remember-this` also sync into LightRAG
- retrieval tries live LightRAG first and quietly falls back to the local knowledge index on failure
- the local knowledge search can expand results with linked blocks from the same document, topic, source, or nearby chunks

## Procedural Lessons

Ari supports paired lesson memory for recurring tasks.

Each lesson contains:

- `TOPIC`
- `SUMMARY`
- `DO`
- `AVOID`

This is the right format when the agent reaches the correct answer only after several failed attempts.

Example:

- `DO`: register the provider in the loader, add an integration test
- `AVOID`: do not patch config only, do not skip runtime registration

## Where Data Is Stored

By default Ari stores data in:

- `.ari/agent.db`
- `.ari/runtime.json`

`agent.db` contains sessions, short-term notes, long-term memories, indexed knowledge chunks, and upgrade records.

`runtime.json` contains Telegram settings and provider registry data.

Important: Ari stores providers in one registry. On top of that there is only a routing override layer for `primary` and `simple`, not a second duplicated model declaration elsewhere in config.

## CLI Quick Start

Initialize the local store:

```bash
ari init
```

Open a short-term session:

```bash
ari session-open "Add a new token provider"
```

Add short-term notes while the task is active:

```bash
ari session-note <session-id> "Need to inspect the provider loader first"
```

Close the session and promote distilled results:

```bash
ari session-close <session-id> "Provider integration resolved"
```

Store a fact directly:

```bash
ari remember "The staging server uses the blue database" --kind semantic
```

Store a current fact directly in fact memory:

```bash
ari remember-fact "user id" "208118"
```

Store a knowledge note directly:

```bash
ari remember-this "Large reference note or pasted documentation" --title "Integration Notes"
```

Store a paired lesson:

```bash
ari remember-lesson "Add token provider" \
  --do "Register the provider in the loader" \
  --do "Add an integration test" \
  --avoid "Do not patch config only" \
  --avoid "Do not skip runtime registration" \
  --summary "Reusable pattern for onboarding providers"
```

Search memory:

```bash
ari recall "token provider avoid steps" --limit 8
```

## CLI Commands

### Session Commands

- `ari init`
  Initializes local storage.
- `ari session-open TASK`
  Opens a new short-term session.
- `ari session-note SESSION_ID TEXT`
  Appends a note to short-term memory.
- `ari session-close SESSION_ID SUMMARY [--fact TEXT ...]`
  Closes the session, clears short-term notes, and promotes distilled facts to long-term memory.
- `ari session-flush SESSION_ID [--summary TEXT]`
  Manually flushes the current short-term session into long-term memory and clears its short-term notes.

### Memory Commands

- `ari remember TEXT [--kind episodic|semantic]`
  Saves a long-term memory item.
- `ari remember-fact KEY VALUE [--source TEXT]`
  Saves a current-state fact into fact memory.
- `ari remember-this TEXT [--title TEXT] [--source TEXT]`
  Saves text directly into knowledge memory.
- `ari remember-lesson TOPIC [--do TEXT ...] [--avoid TEXT ...] [--summary TEXT]`
  Saves a paired procedural lesson with `DO` and `AVOID`.
- `ari recall QUERY [--limit N] [--session-id ID]`
  Searches memory layers.
- `ari memory-review [--session-id ID]`
  Shows suggested moves between memory layers.
- `ari memory-apply [--session-id ID] [--archive-limit N]`
  Applies safe automatic moves: it can flush a mature short-term session into long-term memory and archive eligible long-term records into knowledge memory.
- `ari archive-memory MEMORY_ID [--title TEXT]`
  Archives a long-term memory item into knowledge memory.
- `ari ingest TITLE PATH [--source TEXT]`
  Imports a text or markdown file into knowledge memory.
- In Telegram, sending a text, markdown, code, PDF, DOCX, or image file ingests it directly into knowledge memory.

### Provider Commands

- `ari provider-doctor`
  Shows provider coverage, missing API key env vars, and recommended bootstrap commands.
- `ari provider-bootstrap PRESET [--name NAME] [--model MODEL] [--api-base URL] [--api-key-env ENV]`
  Adds a provider from a sensible preset. Supported presets: `ollama-local`, `gemini-free`, `openrouter-free`, `openai-premium`.
- `ari provider-simple PROVIDER MODEL`
  Pins a provider/model only for simple tasks so cheap work does not spend premium reasoning budget.
- `ari provider-simple-clear`
  Clears the simple-task override and returns to normal routed selection.
- `ari provider-primary PROVIDER MODEL`
  Pins the main provider/model for the primary reasoning lane.
- `ari provider-primary-clear`
  Clears the primary-brain override and returns to normal routed selection.
- `ari provider-add NAME MODEL [options]`
  Registers a provider and model profile.
- `ari provider-list`
  Lists saved providers and active task-type overrides.
- `ari provider-enable PROVIDER`
  Re-enables a saved provider for routing.
- `ari provider-disable PROVIDER`
  Temporarily disables a saved provider for routing.
- `ari provider-model-remove PROVIDER MODEL`
  Removes one model from a provider without deleting the whole provider.
- `ari provider-remove PROVIDER`
  Deletes a provider and all of its models.
- `ari provider-pick TASK`
  Picks the best provider/model candidate for a task.
- `ari provider-error PROVIDER MODEL [--message TEXT] [--status-code N] [--error-code CODE] [--retry-after-sec N]`
  Records a rate-limit event and teaches a safer delay.
- `ari provider-request PROVIDER MODEL`
  Marks that a request started for that model.
- `ari provider-success PROVIDER MODEL`
  Marks that a request succeeded for that model.

Supported provider options:

- `--kind`
- `--api-base`
- `--api-key-env`
- `--local`
- `--paid`
- `--reasoning`
- `--quality`
- `--speed`
- `--cost-tier`
- `--rpm-limit`
- `--tpm-limit`
- `--min-interval-sec`
- `--priority`

Recommended alpha sequence:

```bash
ari provider-doctor
ari provider-bootstrap ollama-local
ari provider-bootstrap gemini-free
ari provider-bootstrap openrouter-free
ari provider-bootstrap openai-premium
ari provider-simple ollama gemma3:4b
export ARI_AGENT_PLANNER_BACKEND=llm
ari provider-doctor
```

Reasoning policy:

- `low`: short operator tasks such as status checks, remembering a fact, or running a known command
- `medium`: regular implementation work such as code edits, provider wiring, or test updates
- `high`: architecture, root-cause analysis, tradeoff comparison, research, or risky production decisions

To enable live LLM planning set:

- `ARI_AGENT_PLANNER_BACKEND=llm`

Modes:

- `heuristic` - fully offline planning without a model call
- `llm` - planning through the routed provider with automatic fallback to the heuristic planner on failure
- `auto` - the same path, but useful when you want the mixed-runtime intent to be explicit

### Agent Run Command

- `ari run TASK [--execute] [--session-id ID] [--resolve]`
  Creates a plan and optionally executes attached safe commands.

### Upgrade Command

- `ari upgrades`
  Lists pending self-upgrade proposals.

### Telegram Commands

- `ari setup [--skip-verify]`
  Reopens the post-install setup flow and lets you keep, reconnect, or skip Telegram plus adjust provider presets without reinstalling Ari.
- On Ubuntu installs, the installer creates `~/.local/bin/ari` automatically. If `ari` is not visible yet in the current shell, use that path directly.
- `ari telegram-connect BOT_TOKEN [--admin-chat-id ID] [--auto-execute]`
  Saves Telegram bot settings and validates the token.
- `ari telegram-connect BOT_TOKEN [--admin-chat-id ID] [--auto-execute] [--background-worker]`
  The `--background-worker` flag stores queue-only Telegram settings so the background worker handles execution.
- `ari telegram-poll`
  Starts Telegram long polling.
- In chat, Ari also supports `/status`, `/why`, `/pause`, `/resume`, `/stop`, `/doctor`, `/first_run`, `/provider_doctor`, `/provider_bootstrap <preset>`, `/provider_simple <provider> <model>`, `/provider_simple_clear`, `/trace`, and `/jobs`.
- In background-worker mode, Ari reuses one Telegram status message for the same job so progress stays visible without extra message spam.
- For memory in chat, Ari also supports `remember this: ...`, `remember lesson: ...`, `/memory_review`, `/memory_apply`, `flush memory: ...`, and `/memory_flush ...`.
- For large reference material, you can also send a text, markdown, code, PDF, DOCX, screenshot, or image file directly in Telegram and Ari will ingest it into knowledge memory.
- Image and screenshot OCR uses local `tesseract` when available.

## Telegram Usage

Once Telegram is configured, Ari supports direct chat directives.

### Autonomy Contract

Ari should keep working by default.

- It should not stop just to ask what to do next when the next safe step is obvious.
- `/status` and `/why` are inspection commands and should not pause the task.
- `/status` should also tell the user whether the job still looks alive, is cooling down before retry, or has likely gone stale.
- For fast checks without slash commands, the user can also write naturally: `what are you doing`, `show jobs`, or `show trace`.
- `/pause` and `/stop` are explicit interrupt commands.
- Ari should return to the user only when it hits a real blocker, needs missing data, or faces a risky fork with non-obvious consequences.

### Quick Inspection Commands

```text
/status
/why
/trace
/jobs
/doctor
/first_run
/provider_doctor
/provider_bootstrap gemini-free
/provider_bootstrap ollama-local
/provider_simple ollama gemma3:4b
/provider_simple_clear
```

- `/status` shows the current task, phase, step, and liveness.
- `/why` explains the blocker and what the user needs to provide.
- `/trace` shows recent execution events for the current task.
- `/jobs` shows recent jobs for this chat.
- `/doctor` shows a short runtime health summary.
- `/first_run` shows the live Ubuntu alpha checklist from inside Telegram.
- `/provider_doctor` shows provider coverage, missing API key env vars, and recommended stack fixes.
- `/provider_bootstrap <preset>` saves a safe provider preset without opening a terminal.
- `/provider_simple <provider> <model>` pins a cheap model only for simple tasks.
- `/provider_simple_clear` removes that simple-task override.

The same actions can also be triggered with natural phrases instead of slash commands, for example:

- `what is happening?`
- `what are you doing now`
- `why is it quiet`
- `what is the blocker`
- `what next`
- `go`
- `wait`
- `stop`
- `pause`
- `check memory`
- `apply memory`
- `clear simple task model`
- `change model to gemma3:4b` - this changes the agent's primary model
- `use ollama gemma3:4b for simple tasks`
- `let's add a new provider`
- `show providers`
- `disable provider openrouter`
- `enable provider openrouter`
- `delete provider openrouter`
- `delete model gpt-5 from provider openai`

If you send `show providers`, Ari now returns not only a text list but also a Telegram inline mini-menu with buttons for `primary`, `simple`, `on/off`, and delete actions.

In practice Ari currently has four execution lanes:

- `direct` - some frequent requests are handled without any LLM call.
- `low` - short operator tasks.
- `medium` - normal implementation work.
- `high` - architecture, research, root-cause work, and risky decisions.

Important: `low` is not a special built-in model. It is a task lane that can be pinned to a cheap local or free model.

If you want to inspect or control a specific job instead of the latest one, you can pass its id or a short id prefix:

```text
/status job-2
/trace job-2
/pause job-2
/resume job-2
/stop job-2
```

### Save a Knowledge Note

```text
remember this: the API key is stored in Vault
```

Russian form:

```text
запомни это: ключ API хранится в Vault
```

### Save a Procedural Lesson

Use a multi-line block:

```text
remember lesson:
Add token provider
do:
- register provider in loader
- add integration test
avoid:
- config-only patch
- skipping runtime registration
summary: reusable provider flow
```

Russian form:

```text
запомни урок:
Добавление провайдера токенов
правильно:
- зарегистрировать провайдера в loader
- добавить интеграционный тест
не делать:
- не ограничиваться правкой конфига
- не пропускать runtime-регистрацию
итог: повторяемый сценарий подключения
```

### Review Memory

```text
/memory_review
```

### Apply Safe Automatic Memory Moves

```text
/memory_apply
```

If the current Telegram task has a session with mature notes, Ari first safely flushes that short-term session into long-term memory, then archives eligible long-term records into knowledge memory when appropriate.

### Manually Flush Short-Term Memory Into Long-Term

```text
flush memory: task outcome is confirmed
```

or

```text
/memory_flush task outcome is confirmed
```

This takes the latest tracked Telegram session, promotes a distilled outcome into long-term memory, and clears that session's short-term notes.

### Runtime Diagnostics From Telegram

```text
/doctor
```

This returns a short Ari runtime health summary with `ok`/`ok with warnings`/`attention needed`, job counters, provider count, and the main warnings.

## Provider Routing and Rate Limits

Ari includes a provider control plane.

It can treat providers as:

- local
- free
- paid

It can also classify models by expected depth:

- cheap
- balanced
- premium

This supports policies such as:

- use local cheap models for lightweight work
- use balanced models for normal work
- use premium paid models for deep or important work

### Provider Error Memory

If a provider reports a pacing problem, Ari can classify the error and learn a larger delay for future requests to that model.

This is useful for:

- free-tier models
- low-RPM APIs
- providers that punish bursty traffic

It does not treat every failure as the same thing:

- request and token pacing limits can teach a safer pause
- temporary overload can trigger a cooldown without permanently increasing the learned interval
- quota exhaustion, auth failures, and context-size failures stay separate so the router does not learn the wrong lesson

### Current Status

The provider registry, selection logic, adaptive provider-error memory, and live planner-side routing delays are implemented and usable from CLI and runtime.

For the current alpha, Ari now applies provider routing and learned pacing to live LLM planner calls. If more direct LLM features are added later, they should reuse the same routing path instead of bypassing it.

## Recommended Workflow

- use `remember` for stable facts
- use `remember-this` for large notes and reference blocks
- use `remember-lesson` for repeated engineering tasks
- always include failed attempts in the `AVOID` section when a task took multiple tries
- search memory before repeating a complex setup
- register local and free providers first, then paid fallback providers

## Example: Capturing a Hard-Won Fix

If the agent needed three tries to add a token provider, do not save only the final successful steps.

Save both:

- the exact working sequence
- the wrong attempts and omissions

That way future retrieval gives the agent two useful blocks:

- how to do it correctly
- what not to do

## Limitations

- Memory quality still depends on what is saved or distilled.
- Provider routing is policy-ready, but not yet the mandatory path for all live model calls.
- Telegram polling requires a valid bot token and allowed chat id.

## Documentation Map

- [README](../README.md)
- [Memory Policy](./memory-policy.md)
- [Russian User Guide](./USER_GUIDE.ru.md)
