# Claude Code Tutorial FAQ

[中文](./faq.md) | English

## 1. Can I use this repo if I do not know TypeScript well?

Yes. Start with `examples/` for intuition, then read `docs/layers/`, and use `docs/source-map.en.md` plus `docs/source-navigation.en.md` to connect that intuition to source. The goal is not to master syntax first, but to understand what each subsystem is solving.

## 2. What can I still learn without an API key?

All 10 examples run offline with just the Python 3.10+ standard library. No API key or third-party packages are required. Run these commands from the repository root.

```bash
python examples/l2_agent_loop.py --mock --non-interactive
python examples/l8_streaming.py --mock --non-interactive
```

L2 and L8 automatically use a dry run when neither key is set. `--mock` forces offline mode even with a key and skips loading `.env` and `openai`. Omit `--non-interactive` to enter prompts yourself.

For live calls, run `pip install -e ".[live]"`, set `DEEPSEEK_API_KEY` or `OPENAI_API_KEY` in the environment or an optional `.env` file (loaded by `python-dotenv`), then omit `--mock`. Use `OPENAI_BASE_URL` for a custom compatible endpoint.

## 3. Why not explain the repo file by file in order?

Because Claude Code was not designed to be learned linearly by directory order. A better way is to read by problem, call chain, and design decision.

## 4. Should I read QueryEngine first or query.ts first?

If you are new, read `query.ts` first to understand the loop. Then move to `QueryEngine.ts` to understand how system prompts, skills, plugins, and slash commands are staged before the loop begins. The most reliable path is still: example -> layer -> source map -> source navigation.

## 5. How do the 10 examples map to the 15 layers?

Examples `l1` through `l9` match the layers with the same numbers. Layers L10–L15 cover specific source topics. The tenth example, [`l10_mcp.py`](../examples/l10_mcp.py), goes with [L13 on extensions](./layers/l13-mcp-hooks-plugins.en.md). The L10 document covers QueryEngine.

## 6. What is the best reading workflow?

Start with the [Learning Paths](./paths/README.en.md) and move through `P1 -> P2 -> P3 -> P4`. At each stage, run the matching example, read the matching layer notes, check the [Source Map](./source-map.en.md), and search the listed symbols in `claudecode_src/src/`. Do not start by reading the source tree from top to bottom. If you get lost in the source, keep the [Source Navigation Guide](./source-navigation.en.md) open next to it.

## 7. What should I do if I want to move from "I kind of get it" to real source analysis?

Use the [Study Exercises](./exercises.en.md). They force you to record the symbols you searched, the files you inspected, and the argument you can defend from the code.
