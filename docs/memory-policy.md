# Memory Policy

This agent uses a strict three-layer memory policy because raw accumulation is the fastest way to destroy agent quality.

## Core rule

Memory is not a log.

- `short-term` is a working buffer for the active session
- `fact-memory` is a compact current-state layer for active key/value facts
- `long-term` is a curated store of outcomes and distilled facts
- `knowledge` is an indexed archive for bulky notes and documents

## What belongs in short-term memory

- the current task summary
- temporary observations
- intermediate results
- working hypotheses
- verification results for the active session

What should not survive:

- duplicate notes
- speculative drafts
- unresolved scratch thoughts
- raw command noise with no durable value

Operational rule:

- long short-term notes should be paired with a compact internal capsule for retrieval and prompt assembly
- the capsule, not the full verbose note, should be preferred inside the active context window

## What moves from short-term to long-term

Only promote notes that are at least one of:

- verified results
- explicit decisions
- stable constraints
- file paths, endpoints, or settings that will matter later
- user-pinned facts
- resolution summaries

Promotion happens when:

- the session is explicitly closed
- the run resolves successfully
- the user asks to keep the result

Automatic flush rule:

- the session should first look mature enough to flush
- maturity is based on signals like verified notes, compact summary, distilled facts, reusable success or failure patterns, and pinned material
- exploratory notes alone should not be enough to push a session into long-term memory

## What moves from short-term to knowledge memory

Archive to knowledge when a short-term note is:

- large
- reference-like
- explicitly pinned by the user
- better treated as searchable material than as a durable fact

Typical examples:

- pasted documentation
- long operational notes
- research excerpts
- configuration blocks

## What belongs in long-term memory

- distilled task outcomes
- stable facts
- reusable operational lessons
- verified configuration knowledge

## What belongs in fact memory

- current user preferences
- current project settings
- values that supersede older values for the same key
- simple declarative user facts captured automatically from chat messages

Temporal rule:

- active facts should answer current questions like `now`, `current`, `сейчас`
- superseded facts should still be searchable for past-oriented questions like `before`, `earlier`, `раньше`
- fact memory should not inject outdated values into the active prompt unless the query explicitly asks for older state

What does not belong:

- whole conversations
- procedural logs
- unstable guesses
- long explanations

What does not belong:

- whole documents
- repetitive step logs
- low-confidence guesses
- chain-of-thought style internal traces
- secrets captured casually from chat unless the user stores them intentionally

## Procedural lessons

For repeated engineering tasks, memory should store a paired lesson:

- `DO`: the confirmed sequence or pattern that worked
- `AVOID`: the wrong attempts, omissions, or anti-patterns that caused failure

This matters because a future task often needs both:

- how to repeat the success
- how not to repeat the same failure

Example:

- `DO`: register the new provider in the loader, mirror the interface, run the integration test
- `AVOID`: do not patch only the config, do not skip runtime registration, do not trust the first green unit test alone

By default, paired lessons are better than a single summary note for recurring task families.

## When long-term should move to knowledge

Long-term memories are archival candidates when they become reference material:

- the entry is large
- the entry is rarely accessed
- the entry belongs to a dense topic cluster
- the user explicitly archives it

This is intentionally conservative. The system should prefer review and targeted archiving over silent churn.

## Manual controls

- `remember-this`: send text directly to knowledge memory
- `remember-fact`: store a current-state key/value fact directly in fact memory
- `remember-lesson`: store a paired `DO/AVOID` lesson for repeated tasks
- `session-close`: clear short-term memory and promote curated facts to long-term
- `session-flush`: manually flush the current short-term session into long-term memory
- `memory-review`: show recommended moves between memory layers
- `archive-memory`: manually archive a long-term record into knowledge memory
- `memory-apply`: apply safe automatic moves, including eligible short-term flushes and eligible long-term archives
- Telegram `очисти короткую память: ...` or `/memory_flush ...`: flush the latest tracked task session into long-term memory
- Telegram `запомни факт: ключ: значение`: store a current-state fact directly in fact memory

## Failure modes this policy is trying to avoid

- context bloat
- memory poisoning
- stale facts outranking current context
- over-promotion of scratchpad notes
- oversized reference notes polluting long-term recall

## Practical default

If there is doubt:

- keep it in short-term while the task is active
- promote only a distilled result
- archive large reference material separately
