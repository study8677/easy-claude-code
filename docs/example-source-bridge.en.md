# Example-To-Mainline Source Bridge

[中文](./example-source-bridge.md) | English

> First ask: which mainline step does this example sit on? Then ask: what real complexity does the source add at that step?

If you have not yet located the step, go back to the [mainline source map](./source-map.en.md). If you want the staged learning route, return to the [Learning Paths](./paths/README.en.md).

> `claudecode_src/` is a local, gitignored source mirror. Paths under it are for local reference and are absent from GitHub.

## Example → mainline step → next source hop

> The source files listed below are first-hop reading targets, not exhaustive ownership boundaries for that behavior.

| Example | Mainline step | What the example intentionally simplifies | Which source files to open next |
|---|---|---|---|
| [`l1_startup.py`](../examples/l1_startup.py) | [Step 1 — Startup / mode routing](./source-map.en.md#step-1-startup-routing) | compresses CLI parsing, global config, and runtime-mode dispatch into one startup skeleton | `claudecode_src/src/main.tsx`, `claudecode_src/src/setup.ts`, `claudecode_src/src/cli/print.ts` |
| [`l2_agent_loop.py`](../examples/l2_agent_loop.py) | [Step 2 — Enter `query` / `queryLoop`](./source-map.en.md#step-2-enter-query-loop) | compresses QueryEngine, turn state, and history assembly into one minimal loop | `claudecode_src/src/QueryEngine.ts`, `claudecode_src/src/query.ts` |
| [`l3_tool_system.py`](../examples/l3_tool_system.py) | [Step 3 — Model output / tool selection](./source-map.en.md#step-3-model-output-tool-selection) | compresses the real tool pool, schemas, and mode filtering into a small registry story | `claudecode_src/src/Tool.ts`, `claudecode_src/src/tools.ts`, `claudecode_src/src/query.ts` |
| [`l4_ui_ink.py`](../examples/l4_ui_ink.py) | [Step 6 — State / UI update](./source-map.en.md#step-6-state-ui-update) | compresses the Ink component tree, state slices, and message rendering into one visible feedback loop | `claudecode_src/src/bootstrap/state.ts`, `claudecode_src/src/screens/REPL.tsx`, `claudecode_src/src/components/Messages.tsx` |
| [`l5_state_commands.py`](../examples/l5_state_commands.py) | [Step 6 — State / UI update](./source-map.en.md#step-6-state-ui-update) | compresses pending-message flow, command dispatch, and history sync into a simplified state machine | `claudecode_src/src/screens/REPL.tsx`, `claudecode_src/src/history.ts`, `claudecode_src/src/commands` |
| [`l6_advanced.py`](../examples/l6_advanced.py) | [Step 3 — Model output / tool selection](./source-map.en.md#step-3-model-output-tool-selection) | compresses the real multi-agent / structured-output boundary into a “restricted tools + constrained worker” sketch | `claudecode_src/src/tools/SyntheticOutputTool`, `claudecode_src/src/coordinator/coordinatorMode.ts`, `claudecode_src/src/cli/print.ts` |
| [`l7_permissions.py`](../examples/l7_permissions.py) | [Step 4 — Tool execution](./source-map.en.md#step-4-tool-execution) | compresses layered permissions, auto-approval, and dangerous-command checks into one gatekeeper | `claudecode_src/src/tools/BashTool/bashPermissions.ts`, `claudecode_src/src/tools/BashTool/bashSecurity.ts`, `claudecode_src/src/query.ts` |
| [`l8_streaming.py`](../examples/l8_streaming.py) | [Step 3 — Model output / tool selection](./source-map.en.md#step-3-model-output-tool-selection) | compresses provider event streams, chunk repair, and stop-reason handling into a readable async-generator view | `claudecode_src/src/services/api/claude.ts`, `claudecode_src/src/query.ts` |
| [`l9_context_mgmt.py`](../examples/l9_context_mgmt.py) | [Step 7 — Next turn / exit conditions](./source-map.en.md#step-7-next-turn-or-exit) | compresses prompt cache, context trimming, and memory extraction into one “how the next turn survives” story | `claudecode_src/src/constants/prompts.ts`, `claudecode_src/src/utils/context.ts`, `claudecode_src/src/memdir/memdir.ts`, `claudecode_src/src/services/extractMemories/extractMemories.ts` |
| [`l10_mcp.py`](../examples/l10_mcp.py) | Tool registration outside the mainline ([MCP / hooks / plugins layer](./layers/l13-mcp-hooks-plugins.en.md)) | runs the MCP JSON-RPC client and server in one process to show tool discovery and registration without stdio or SSE | `claudecode_src/src/tools/MCPTool`, `claudecode_src/src/services/mcp` |

## How to keep walking after the bridge

1. Use the table to locate the example’s mainline step.
2. Open the matching [source-map](./source-map.en.md) section and verify the input / output pair.
3. Open only the 1 to 3 source files listed in the table before branching out.
4. After those files are stable in your head, decide whether to expand into the matching layer note or [source-navigation](./source-navigation.en.md).

## Two common stitched routes

- `l1 -> l2 -> l8 -> l7 -> l4/l5 -> l9`: read in the order a real request actually moves.
- `l3 -> l7 -> l6`: lock onto tools and permissions first, then see how controlled multi-agent work reconnects to the mainline.
