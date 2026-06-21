# Research Notes: OpenClaw, Hermes, LightRAG, and Our Linux Agent

## What looks strongest in OpenClaw

From the public repository and docs, the parts worth copying are:

- local-first control plane instead of a remote black box
- explicit skills and system documents instead of giant hidden prompts
- session-oriented execution so the agent can keep state without rebuilding everything each turn
- tool-centric design that treats shell, files, and browsers as first-class capabilities

Why it matters for us:

- it reduces repeated prompt scaffolding
- it makes capability boundaries visible
- it gives us a natural place to cache summaries, plans, and memories

## What looks strongest in Hermes

The standout pattern is incremental verification:

- do not spend expensive reasoning tokens on every branch
- use smaller checks to validate whether the previous step actually moved the task forward
- keep a trace that can be audited, summarized, or replayed later

Why it matters for us:

- it reduces wasted long-context calls
- it catches drift earlier
- it makes autonomous runs safer because the agent can stop before compounding errors

## What looks strongest in LightRAG

The important patterns for our memory design are:

- keep large indexed knowledge outside the active prompt
- support multiple retrieval modes for different query shapes
- incrementally ingest documents instead of rebuilding the whole index
- separate entity-level or local recall from broader document-level recall

Why it matters for us:

- the agent can keep a tiny working context most of the time
- large documents can be indexed without polluting short-term memory
- fallback retrieval becomes cheaper and more targeted
- the memory stack gets a clear third layer instead of overloading long-term facts

## Weak spots to avoid

These are the failure patterns we should design around:

- prompt growth: many agents keep appending logs until every run becomes expensive
- memory poisoning: if every observation becomes a fact, the memory store turns noisy and self-contradictory
- context collapse: if short-term and long-term memory are mixed together, urgent task context competes with archival knowledge
- tool overreach: autonomy without capability boundaries quickly becomes unsafe on Linux
- self-upgrade loops: agents that rewrite themselves without gates can lock in regressions
- missing compression: step logs often contain redundant text that should become summaries instead

## What complaints repeat in the wild

Across papers, builders, and production discussions, the same memory failures keep recurring:

- too much context does not equal better context: long prompts still suffer from retrieval and placement failures
- raw accumulation degrades performance: once scratchpad notes, logs, and stale facts mix together, the agent loses focus
- memory poisoning is real: stored experiences can become a persistent attack surface
- archival knowledge and active working state are often mixed together even though they serve different jobs
- multi-step agents compound small mistakes unless memory writes are verified and selective

The practical lesson is that memory quality matters more than memory quantity.

## Design decisions driven by those complaints

We respond with these constraints:

- short-term memory must stay small and disposable
- long-term memory must store only distilled facts and outcomes
- large knowledge memory must behave like an indexed archive, not a default prompt append
- promotion requires evidence, not just recency
- archival is conservative and reviewable
- explicit user pins can bypass the normal promotion path when needed

## Provider policy direction

Model routing should be treated as a budget and reliability policy, not just a config list.

- local models should handle the cheapest and simplest work first
- free remote models should absorb medium routine tasks when local capacity is weak
- paid models should be reserved for deep reasoning, critical work, or hard failures
- request pacing should respect known RPM limits even before the first explicit rate-limit response
- repeated pacing-limit signals should teach the system a safer interval automatically

This matters because a provider stack with no pacing logic burns through free limits quickly and then fails exactly when the task starts getting serious.

## Our design response

We build around six rules:

1. `Context is compiled, not accumulated.`
2. `Short-term memory is temporary and task-bound.`
3. `Long-term memory is promoted selectively, not dumped wholesale.`
4. `Large knowledge memory is indexed separately and queried only when needed.`
5. `Execution is autonomous, but every step is verified.`
6. `Self-upgrade is proposal-driven, test-gated, and reversible.`

## User interaction policy

We want the agent to behave more like a quiet operator than a chatty assistant.

- the default interface is a Telegram bot
- the bot should show progress with reactions and one editable status message
- the agent should avoid asking the user what it wants to do next unless a real blocker exists
- status inspection must be non-blocking: the user should be able to ask what is happening without freezing the run
- internal progress updates should be deterministic templates, not fresh LLM prose

Why it matters:

- the user can see that work is happening without paying for extra model narration
- the system feels alive instead of silent or stuck
- escalation becomes meaningful because it only happens on true dependency or permission gaps

## Three-layer memory policy

### 1. Short-term memory

- stores current session notes, intermediate observations, and active hypotheses
- should stay small because it directly competes for prompt budget
- is cleared after the task is resolved

### 2. Long-term memory

- stores outcome summaries and distilled facts
- should be curated and stable, not a raw log dump
- is used when short-term memory is missing relevant task context

### 3. Large knowledge memory

- stores chunked documents and research corpora
- behaves like a LightRAG-inspired fallback layer
- is used only if short-term and long-term recall are insufficient

## Initial stack

- Python 3.9+ for fast iteration on Linux
- SQLite for portable persistence
- deterministic hashing embeddings for an offline baseline
- pluggable model backend so we can swap in local or remote LLMs later
- English-first internal control plane with user-language responses at the boundary

## Good next research directions

- compare against OpenHands, Aider, and smolagents for tool-loop efficiency
- test `sqlite-vec` against pure Python retrieval for latency and quality
- deepen graph links between memories so retrieval can expand by dependency, not only similarity
- deepen the live LightRAG integration with graph-aware retrieval and richer document linking

## Sources

- [OpenClaw repository](https://github.com/openclaw/openclaw)
- [Hermes repository](https://github.com/aziksh-ospanov/HERMES)
- [LightRAG repository](https://github.com/HKUDS/LightRAG)
- [Lost in the Middle: How Language Models Use Long Contexts](https://arxiv.org/abs/2307.03172)
- [Poison Once, Exploit Forever: Environment-Injected Memory Poisoning Attacks on Web Agents](https://arxiv.org/abs/2604.02623)
- [MemoryGraft: Persistent Compromise of LLM Agents via Poisoned Experience Retrieval](https://arxiv.org/abs/2512.16962)
- [Cognis: Context-Aware Memory for Conversational AI Agents](https://arxiv.org/abs/2604.19771)
- [Box CEO Aaron Levie on AI “context rot”](https://www.businessinsider.com/box-ceo-aaron-levie-ai-context-rot-sub-agents-2025-8)
- [Wired on Letta, MemGPT, and selective long-term memory](https://www.wired.com/story/sleeptime-compute-chatbots-memory)
