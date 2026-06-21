# Ari Agent

- [User Guide (English)](/Users/alex/Documents/Ari/docs/USER_GUIDE.en.md)
- [Руководство пользователя (Русский)](/Users/alex/Documents/Ari/docs/USER_GUIDE.ru.md)

Ari Agent is a Linux-first autonomous agent scaffold inspired by the strongest ideas in OpenClaw, Hermes, and LightRAG:

- compact, policy-driven context assembly
- three-layer memory with short-term, long-term, and large knowledge recall
- Telegram-first user loop with low-noise progress feedback
- autonomous step execution with verification checkpoints
- autonomous-by-default execution with user interrupt controls instead of constant confirmation prompts
- safe self-upgrade proposals instead of blind self-modification

The current version is intentionally lean and offline-friendly. It runs on Python 3.9+, stores state in SQLite, and uses a built-in hashing embedder so the memory system works before any external model is connected.

## Why this design

We borrow five ideas and tighten them for production use:

- From OpenClaw: treat the agent as a local operating system with explicit tools, bounded sessions, and reusable capabilities.
- From Hermes: verify important steps cheaply and continuously instead of waiting for a full failure.
- From LightRAG: separate large indexed knowledge from the active prompt and retrieve it in multiple modes only when needed.
- From all three: reduce prompt bloat by compiling only the minimum task context needed right now.
- From our own constraints: persist useful lessons and summaries outside the main prompt so long projects do not become token sinks.

## Architecture

The agent is split into nine layers:

1. `planner`: turns a task into small checkpoints.
2. `short memory`: keeps only the current working set for the active session.
3. `long memory`: stores curated outcomes and distilled facts after the session is resolved.
4. `large knowledge memory`: stores chunked documents and LightRAG-style retrieval modes for broad fallback recall.
5. `context`: builds a compact working context under a strict budget.
6. `executor`: runs Linux commands under guardrails and records observations.
7. `verifier`: checks each step cheaply before more budget is spent.
8. `telegram interface`: keeps the user informed with reactions and one editable status message.
9. `upgrade`: logs recurring failures and proposes safe self-upgrades for review.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
ari init
ari setup --skip-verify
ari telegram-connect <bot-token> --admin-chat-id <chat-id>
ari telegram-poll
ari session-open "Harden the Linux executor"
ari session-note <session-id> "Only keep the minimum context in short-term memory"
ari run "Inspect the workspace cmd: pwd" --execute --resolve
ari ingest "LightRAG Notes" ./notes/lightrag.txt --source research
ari recall "Which query modes does LightRAG use?"
ari upgrades
```

## Current capabilities

- short-term session memory with explicit promotion and cleanup
- automatic compact capsules for long short-term notes so the active prompt stays small
- separate fact memory for актуальные key/value facts with supersede logic
- automatic capture of simple user facts into fact memory with temporal recall for current vs past values
- SQLite-backed curated long memory
- large knowledge memory with chunked document ingestion
- LightRAG-style query modes: `naive`, `local`, `global`, `hybrid`, `mix`
- optional live LightRAG backend with local fallback
- graph-aware local knowledge expansion by document, topic, source, and nearby chunks
- Telegram long-polling bot with first-start connection flow
- interactive `ari setup` for post-install reconfiguration with leave-unchanged choices
- reaction-based status flow: `👀 -> ⏳ -> ✅`
- one editable progress message instead of constant chatter
- Telegram control commands: `/status`, `/why`, `/pause`, `/resume`, `/stop`
- Telegram runtime diagnostics command: `/doctor`
- `/doctor` now includes concrete next-step commands for Ubuntu first-run gaps
- Telegram also supports `/first_run` and `/provider_doctor` for remote Ubuntu diagnostics
- Telegram also supports `/provider_bootstrap <preset>` for safe remote provider presets
- `ari first-run` prints the live Ubuntu alpha checklist on top of the current doctor state
- Telegram inspection commands: `/trace`, `/jobs`
- Telegram control and inspection commands can also target a specific job id or id prefix
- Telegram also understands natural direct phrases such as `what is happening`, `pause`, `check providers`, and `use ollama gemma3:4b for simple tasks`
- common short phrases like `go`, `wait`, `stop`, `why is it blocked`, and `change model to ...` can be handled without an LLM round-trip; `change model to ...` updates the primary model, not the cheap simple-task lane
- optional background worker mode so Telegram can stay responsive during longer jobs
- background worker reuses one Telegram status message for the same job instead of spawning extra progress replies
- deterministic local embeddings
- token-budget-aware context compiler
- heuristic planner for offline use with optional `cmd:` steps
- optional LLM planner with automatic fallback to the heuristic planner
- explicit memory controls: `remember-this`, `memory-review`, `archive-memory`, `memory-apply`
- explicit fact controls: `remember-fact` in CLI and `запомни факт: key: value` in Telegram
- Telegram manual memory flush for moving the latest tracked short-term session into long-term memory
- paired procedural lessons with `DO` and `AVOID` blocks
- provider routing by complexity, cost tier, and locality
- adaptive provider pacing with semantic error classification
- provider registry is stored in one place, with routing overrides layered on top instead of duplicating model declarations across multiple config sections
- guarded shell execution
- recurring-failure upgrade proposals
- English-first internal context policy with user-language response hooks

## Next steps

- add a proper vector extension such as `sqlite-vec` or `pgvector`
- add richer Telegram controls such as pause, resume, approve, and inspect-session commands
- plug in repository-aware patch and test tools
- add sandbox profiles and per-tool capability policies
- harden the split runtime so Telegram, worker, and watchdog can evolve into separate long-lived services

## Provider Routing

The agent now has a provider control plane for choosing between local, free, and paid models.

In practice Ari already has four execution lanes:

- direct lane for deterministic actions that do not need an LLM at all
- low reasoning for short operator tasks
- medium reasoning for normal implementation work
- high reasoning for architecture, research, and risky decisions

- direct-lane tasks bypass model spend entirely when Ari can answer deterministically
- simple low-reasoning tasks prefer local or cheap/free models
- medium tasks prefer balanced models
- deep or high-importance tasks prefer stronger paid models
- local models such as `ollama` can be prioritized for routine work
- per-model request pacing can be derived from `rpm` limits
- the agent classifies provider errors by meaning, not only by HTTP status
- pacing errors such as rate limits or token-per-minute limits can teach a safer delay automatically
- auth, quota, and context-size errors are kept separate from pacing logic

CLI examples:

```bash
ari provider-doctor
ari provider-bootstrap ollama-local
ari provider-bootstrap gemini-free
ari provider-bootstrap openrouter-free
ari provider-bootstrap openai-premium
ari provider-simple ollama gemma3:4b
ari provider-primary openai gpt-5
ari provider-disable openrouter
ari provider-enable openrouter
ari provider-model-remove openrouter openai/gpt-4o-mini
ari provider-remove openrouter
ari provider-add ollama gemma3:4b --kind ollama --api-base http://127.0.0.1:11434 --local --reasoning low --quality 0.45 --speed 0.85 --cost-tier cheap --rpm-limit 30 --priority 80
ari provider-add premium gpt-5 --kind openai --api-base https://api.openai.com/v1 --api-key-env OPENAI_API_KEY --paid --reasoning high --quality 0.95 --speed 0.6 --cost-tier premium --priority 60
ari provider-pick "Find the file that contains the CLI entrypoint"
ari provider-pick "Design a production architecture migration with deep analysis and security review"
ari provider-error ollama gemma3:4b --message "Too many requests for this model. Retry later." --retry-after-sec 12
```

- `provider-doctor` shows whether you already have a balanced `local + free + paid` alpha stack.
- `provider-bootstrap` adds a sensible preset without making you remember every routing flag.
- Current built-in presets are `ollama-local`, `gemini-free`, `openrouter-free`, and `openai-premium`.
- `provider-simple` pins a cheaper provider/model only for simple tasks, while harder tasks keep using the default routed brain.
- `provider-primary` pins the main brain explicitly when you want one specific primary model.
- `provider-enable`, `provider-disable`, `provider-model-remove`, and `provider-remove` let you cleanly manage the provider registry without hand-editing config files.
- Ari now classifies reasoning lanes explicitly: `low` for short operator tasks, `medium` for normal implementation, `high` for architecture/research/risky decisions.
- `low` is a task lane, not a special built-in model. You can pin that lane to a cheap local or free model.
- provider management is human-first: list providers, add one from a one-line spec, disable one, delete one, or delete a specific model from a provider without touching raw config by hand.
- Telegram provider inventory can open an inline mini-menu with per-provider actions for `primary`, `simple`, `on/off`, and delete flows.

Planner backend:

```bash
export ARI_AGENT_PLANNER_BACKEND=llm
```

- `heuristic`: fully offline planning
- `llm`: use the routed provider for planning and fall back automatically if the model is unavailable
- `auto`: same as `llm`, but keeps the intent explicit for mixed runtimes

## Live LightRAG Backend

You can keep the current local knowledge layer, or route large-knowledge ingest and retrieval through a live LightRAG server.

```bash
export ARI_AGENT_KNOWLEDGE_BACKEND=lightrag
export ARI_AGENT_LIGHTRAG_API_BASE=http://127.0.0.1:9621
export ARI_AGENT_LIGHTRAG_TIMEOUT_SEC=30
```

- Ari keeps saving knowledge locally in SQLite for safety and fallback.
- When the live LightRAG server is enabled, `ingest` and `remember-this` also sync there.
- Retrieval prefers the live LightRAG backend and falls back to local indexed chunks if the remote server is unavailable.
- The integration currently targets the official LightRAG HTTP flow around `/documents/text` and `/query`.

## Memory Controls

The memory system supports both manual and automatic movement:

- `remember-this "..."` stores text directly in large knowledge memory
- `remember-lesson` stores a repeated-task lesson with both the correct path and the anti-patterns
- `remember-fact key value` stores a current-state fact directly in fact memory
- Telegram directive `запомни это: ...` does the same without opening a separate workflow
- Telegram directive `запомни факт: ключ: значение` stores a current-state fact without mixing it into knowledge memory
- sending a text, markdown, or code file to Telegram ingests it directly into knowledge memory and also syncs it to LightRAG when that backend is enabled
- Telegram can also ingest `pdf`, `docx`, screenshots, and images; screenshots/images use local OCR when `tesseract` is available
- simple declarative chat lines such as `my id is 208118` can be captured automatically into fact memory without extra agent chatter
- `session-close` clears short-term memory and promotes distilled results into long-term memory
- `session-flush <session-id> [--summary ...]` manually flushes the current short-term session into long-term memory
- `memory-review` shows what the policy thinks should move next
- `archive-memory <memory-id>` manually archives a long-term item into knowledge memory
- `memory-apply` performs safe automatic moves, including flushing eligible short-term session notes and archiving eligible long-term records
- Telegram directive `очисти короткую память: ...` or `/memory_flush ...` manually flushes the latest tracked session into long-term memory

See [docs/memory-policy.md](/Users/alex/Documents/Ari/docs/memory-policy.md) for the detailed rules about what should move and what should be dropped.

## Ubuntu Alpha Deploy

Minimal Ubuntu deployment notes are in:

- [Ubuntu Alpha Deploy (English)](/Users/alex/Documents/Ari/docs/DEPLOY_UBUNTU.en.md)
- [Ubuntu Alpha Deploy (Русский)](/Users/alex/Documents/Ari/docs/DEPLOY_UBUNTU.ru.md)

For a mostly clean Ubuntu machine, the bootstrap one-liner is now:

```bash
curl -fsSL https://raw.githubusercontent.com/madlenprust/Ari/main/deploy/ubuntu/bootstrap-alpha.sh | bash
```

The installer can now finish even when the user skips Telegram for now, so Ari works as a local CLI/runtime first and the bot layer can be connected later.

The first live alpha validation checklist is in:

- [First Alpha Run (English)](/Users/alex/Documents/Ari/docs/FIRST_RUN_ALPHA.en.md)
- [Первый Alpha Run (Русский)](/Users/alex/Documents/Ari/docs/FIRST_RUN_ALPHA.ru.md)

## Telegram UX

The bot is designed to stay quiet and work autonomously until it hits a real blocker.

- When a user sends a message, the bot marks it as read with `👀`.
- As work starts, the bot switches the reaction to `⏳`.
- When the answer is ready, the bot switches to `✅`.
- During execution, it edits a single lightweight status message instead of sending many updates.
- In background-worker mode, the worker keeps editing that same status message for the same job.
- If something truly needs the user, it switches to `⚠️` and sends one blocking message.
- Status checks such as `/status` and `/why` are observational and should not pause execution.
- `/status` should also make clear whether the job still looks alive, is cooling down before retry, or has likely gone stale.
- The Telegram chat also supports human-style inspection prompts such as `what are you doing`, `show jobs`, or `show trace`.
- The default contract is: continue working unless the user sends `/pause` or `/stop`, or a real blocker requires missing input.

This keeps progress visible without paying a large token cost for narration.

## Research notes

See [docs/research.md](/Users/alex/Documents/Ari/docs/research.md) for the breakdown of what we reused from OpenClaw, Hermes, and LightRAG, plus the weaknesses we should avoid.
