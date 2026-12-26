# Claude Code Design Philosophy: The Thinking Behind The Source

[中文](./PHILOSOPHY.MD) | English

> Reading a line of code is easy. Understanding why it was written that way is the real lesson.

This document mirrors the Chinese philosophy guide and keeps the same evidence points so English readers can follow the same learning path.

## Contents

1. [Reversibility First](#1-reversibility-first)
2. [Generator As The Core Abstraction](#2-generator-as-the-core-abstraction)
3. [A Three-Layer Permission Model](#3-a-three-layer-permission-model)
4. [Errors Do Not Need To Surface Immediately](#4-errors-do-not-need-to-surface-immediately)
5. [Cache Stability Is A First-Class Concern](#5-cache-stability-is-a-first-class-concern)
6. [Memory Is An Index, Not A Dump](#6-memory-is-an-index-not-a-dump)
7. [The Coordinator Never Peeks](#7-the-coordinator-never-peeks)
8. [Global State Must Stay Small](#8-global-state-must-stay-small)
9. [A Tool Is Schema Plus Function](#9-a-tool-is-schema-plus-function)
10. [Numeric IDs Beat String Labels](#10-numeric-ids-beat-string-labels)

## 1. Reversibility First

**Source evidence**: system prompt guidance in `constants/prompts.ts`

Claude Code optimizes for operations that are safe to undo. The more destructive or wide-reaching an action is, the more likely the agent should pause and confirm first.

This is not just a UX choice. It is an architecture choice:

- local, reversible actions can often proceed
- shared or hard-to-undo actions should stop for confirmation
- the cost of one missed confirmation is much higher than the cost of one extra confirmation

Compare editing a local draft with force-pushing a shared branch. A teammate may already depend on the remote history. A useful confirmation names the branch and explains what the push would overwrite.

## 2. Generator As The Core Abstraction

**Source evidence**: `query.ts` exports `query()` and defines `queryLoop()`

A promise gives the caller one final value. A turn can produce many events before it finishes. In this simplified TypeScript sketch, the caller sees the start event immediately and receives each event from the child generator as it arrives.

```ts
async function* query(stream: AsyncIterable<QueryEvent>) {
  yield { type: 'stream_request_start' }
  yield* processStream(stream)
}

async function* parentAgent() {
  yield* childAgent(subtask)
  yield { type: 'parent_done' }
}
```

Follow a text chunk through both levels of `yield*`. The UI can render the chunk while the child is still running. The caller can stop iteration with `.return()` and signal cancellation to pending work through an `AbortSignal`.

## 3. A Three-Layer Permission Model

**Source evidence**: `tools/BashTool/bashPermissions.ts`, `tools/BashTool/bashSecurity.ts`

Trace the decision before a command reaches a tool.

```text
Semantic checks  → reject a disallowed operation
Policy rules     → apply an explicit allow or deny match
User prompt      → ask about an unresolved command
```

For example, a command may start with an environment assignment such as `NODE_ENV=prod npm run build`. During rule matching, look for the normalization step that lets the same build rule cover different environment values. The semantic checks have their own identifiers, discussed in section 10.

## 4. Errors Do Not Need To Surface Immediately

**Source evidence**: `query.ts`, especially `isWithheldMaxOutputTokens()`

Suppose the model hits its output limit. QueryEngine may be able to retry with a higher limit, while a caller such as a CI job may treat the first error event as terminal. The order of recovery and reporting determines whether that retry gets a chance to run.

```ts
// Simplified recovery path inside the generator
if (event.type === 'error' && isMaxOutputTokens(event)) {
  const recovered = await tryRecovery()
  if (!recovered) yield event
}
```

When reading the event loop, trace both outcomes. A successful retry lets the turn continue. If recovery fails, the original error still reaches the caller.

## 5. Cache Stability Is A First-Class Concern

**Source evidence**: `constants/prompts.ts`, `QueryEngine.ts`, context utilities

Claude Code is designed around prompt-cache friendliness:

- a static/dynamic boundary keeps the stable prefix identical
- important session settings are snapshotted once
- sticky latches avoid changing cache-breaking headers mid-session

Look for `SYSTEM_PROMPT_DYNAMIC_BOUNDARY` when comparing two turns.

```text
Stable prefix      Role, rules, tool descriptions
-----------------  SYSTEM_PROMPT_DYNAMIC_BOUNDARY
Dynamic context    User, working directory, current time
```

A changing timestamp early in the prompt would invalidate the prefix shared by the two turns. A similar issue arises with request headers. Once Fast Mode activates its beta header, a sticky latch keeps that header stable for the rest of the session.

## 6. Memory Is An Index, Not A Dump

**Source evidence**: `memdir/memdir.ts`, memory prompts, `MEMORY.md`

Persistent memory is intentionally split into:

- a tiny index file that is always loaded
- content files that are loaded only when relevant

```text
MEMORY.md          Short index, capped at 200 lines and subject to a byte limit
  user_role.md     Reader’s role and preferences
  project_ctx.md   Project goals and decisions
```

The four memory types are `user`, `feedback`, `project`, and `reference`. A preference about how to review changes belongs in feedback. A link to a team dashboard belongs in reference. File paths and commit history are usually cheaper to recover from the repository itself.

## 7. The Coordinator Never Peeks

**Source evidence**: `coordinator/coordinatorMode.ts`, `AgentTool`, `SyntheticOutputTool`

In coordinator mode, the parent agent does not inspect a worker’s internal state. It waits for a structured output boundary instead.

```text
Coordinator
  ├─ Dependency review worker → SyntheticOutputTool
  └─ Test worker              → SyntheticOutputTool
```

Each worker receives a limited tool set. The coordinator can combine both results without depending on the order of the workers’ intermediate steps. A worker can change its implementation as long as the result contract stays stable.

## 8. Global State Must Stay Small

**Source evidence**: `bootstrap/state.ts`

The file literally says:

```ts
// DO NOT ADD MORE STATE HERE - BE JUDICIOUS WITH GLOBAL STATE
```

The session ID, usage counters and sticky latches have session-wide lifetimes. Message history belongs to QueryEngine, UI state belongs to React components, and a query receives tool configuration through `ToolUseContext`. Before adding global state, identify which of those lifetimes a new value needs.

## 9. A Tool Is Schema Plus Function

**Source evidence**: `Tool.ts`, `tools/*/`

The model sees the schema and description. The runtime owns the implementation. Keeping those separate has three benefits:

- the model never sees local implementation details
- implementations can change without retraining the model’s mental contract
- descriptions become part of the API surface for tool quality

```ts
// Simplified tool contract
type ToolDef = {
  name: string
  description: string
  inputSchema: JSONSchema
  call(input: Input, context: ToolUseContext): ToolResult
}
```

Compare the description and schema that the model receives with the local `call` implementation. A useful description tells the model when to choose the tool, which limitations apply and when another tool fits better.

## 10. Numeric IDs Beat String Labels

**Source evidence**: `tools/BashTool/bashSecurity.ts`, `BASH_SECURITY_CHECK_IDS`

Security checks use numeric IDs instead of verbose strings. That improves:

- telemetry efficiency
- privacy and log hygiene
- long-term stability across renames

```ts
// Selected entries
const BASH_SECURITY_CHECK_IDS = {
  INCOMPLETE_COMMANDS: 1,
  JQ_SYSTEM_FUNCTION: 2,
  OBFUSCATED_FLAGS: 4,
  SHELL_METACHARACTERS: 5,
  DANGEROUS_PATTERNS_COMMAND_SUBSTITUTION: 8,
  ZSH_DANGEROUS_COMMANDS: 20,
}
```

A telemetry event can record `{ check_id: 8 }` without including the command. Keeping the ID stable lets maintainers compare counts across releases even after a check is renamed.

## Closing View

| Design principle | Where to look |
|---|---|
| Enforce safety at the tool boundary | Permission checks before execution |
| Attempt recovery before reporting failure | Withheld errors in the query loop |
| Preserve cache hits | Prompt boundaries, snapshots and sticky latches |
| Compose small parts | Generator delegation and the tool registry |
| Keep state bounded | Session state and typed memory files |
| Make consequences visible | Confirmation before hard-to-reverse actions |

For guided reading, continue with:

- [源码导图（中文）](./docs/source-map.md)
- [Source Map (English)](./docs/source-map.en.md)
- `docs/layers/` for per-layer deep dives
