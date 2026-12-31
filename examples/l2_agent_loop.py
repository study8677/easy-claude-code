"""
Layer 2 — Agent 核心循环
对应源码：claudecode_src/src/query.ts + QueryEngine.ts
配套深挖：
  - 中文：docs/layers/l2-agent-loop.md
  - English: docs/layers/l2-agent-loop.en.md

核心问题：Claude Code 怎么一直循环调用工具直到任务完成？

你会看到：query.ts 里有一个 async generator function*，内部是 while (true)。
  每轮循环：调用模型 → 如果返回工具调用就执行 → 把结果追回历史 → 继续。
  模型说"我做完了"（stop_reason = end_turn）时 return，循环结束。

这就是整个 Claude Code 的心脏。其他一切都是围绕它的脚手架。

运行方式：
  无需 API Key（DRY_RUN 模式，看到完整 loop 节奏）：
    python examples/l2_agent_loop.py --mock

  有 API Key（真实模型调用）：
    pip install openai python-dotenv
    export DEEPSEEK_API_KEY=你的key
    python examples/l2_agent_loop.py
    也支持 .env、OPENAI_API_KEY、OPENAI_BASE_URL 和 OPENAI_MODEL。

跑完后下一步：
  1. 读 docs/paths/p2-core-loop.md
  2. 看 docs/source-map.md 的"单轮查询主链路"
  3. 搜 `query`、`queryLoop`、`tool_result`
  4. 先开 `query.ts` 和 `QueryEngine.ts`
"""

import json
from contextlib import nullcontext
from copy import deepcopy

try:
    from examples._model import (
        TOOLS,
        api_key,
        cli_options,
        get_client,
        model_name,
        parse_command,
        validate_calls,
        validate_finish,
    )
    from examples._safety import run_bash
    from examples._terminal import configure_output
except ModuleNotFoundError:  # 直接运行 python examples/l*.py
    from _model import (
        TOOLS,
        api_key,
        cli_options,
        get_client,
        model_name,
        parse_command,
        validate_calls,
        validate_finish,
    )
    from _safety import run_bash
    from _terminal import configure_output

# DRY_RUN：两轮脚本响应，轮次由每次 query_loop 独立管理。
_MOCK_TOOL_CALL_ID = "mock_call_001"
_MOCK_SCRIPT = [
    # 第 1 轮：返回工具调用（对应 stop_reason = "tool_calls"）
    {
        "content": None,
        "tool_calls": [{
            "id": _MOCK_TOOL_CALL_ID,
            "type": "function",
            "function": {
                "name": "bash",
                "arguments": json.dumps({"command": "echo hello from bash tool"})
            }
        }]
    },
    # 第 2 轮：看到工具结果后给出最终回答（对应 stop_reason = "end_turn"）
    {
        "content": "[DRY_RUN] 工具执行完了！这就是 while(true) 的完整节奏：\n"
                   "  轮 1 → 模型选工具 → 执行 → 结果追回历史\n"
                   "  轮 2 → 模型读到结果 → end_turn → loop 退出\n"
                   "现在去读 query.ts 第 241 行的 queryLoop()，找到这个 while(true)。",
        "tool_calls": None
    },
]


def mock_chat_completion(turn: int) -> dict:
    return deepcopy(_MOCK_SCRIPT[min(turn, len(_MOCK_SCRIPT) - 1)])


# ─────────────────────────────────────────────
# 核心循环（对应 query.ts 的 async function* queryLoop()）
#
# 真实源码（query.ts line 241~）：
#   async function* queryLoop(...) {
#     while (true) {                          ← 无限循环
#       const stream = await callAPI(...)
#       yield* processStream(stream)
#       if (stop_reason === 'end_turn') return ← 退出条件
#       const results = await runTools(...)
#       messages.push(results)               ← 结果追回历史
#     }
#   }
# ─────────────────────────────────────────────
def query_loop(messages: list, dry_run: bool | None = None, max_turns: int = 10, *, client=None) -> str:
    """每次用户输入从第 1 轮开始。Bound the loop even if tools keep failing."""
    if dry_run is None:
        dry_run = client is None and not api_key()
    # 自己创建的客户端由本次查询关闭；测试可以注入客户端。
    session = nullcontext(client) if dry_run or client is not None else get_client()
    with session as model:
        for turn in range(max_turns):
            # Step 1：调用模型，统一成字典，先验证回复再修改历史。
            try:
                if dry_run:
                    reply = mock_chat_completion(turn)
                else:
                    response = model.chat.completions.create(model=model_name(), messages=messages, tools=TOOLS)
                    if not response.choices:
                        raise ValueError("缺少 choices")
                    choice = response.choices[0]
                    message = choice.message
                    validate_finish(choice.finish_reason, bool(message.tool_calls))
                    if message.tool_calls is not None and not isinstance(message.tool_calls, list):
                        raise ValueError("无效的工具调用列表")
                    reply = {"content": message.content,
                             "tool_calls": [tc.model_dump() for tc in message.tool_calls or []]}
                text = "" if reply.get("content") is None else reply["content"]
                calls = reply.get("tool_calls") or []
                if not isinstance(text, str) or not isinstance(calls, list):
                    raise ValueError("无效的模型回复")
                validate_calls(calls)
            except Exception as exc:
                return f"API Error: {exc}"

            # Step 2：end_turn，先保留回答供下一次对话使用。
            if not calls:
                messages.append({"role": "assistant", "content": text})
                return text or "(空响应)"

            # Step 3：暂存整轮，避免中断时写入没有对应结果的工具调用。
            batch = [{"role": "assistant", "content": text, "tool_calls": calls}]

            # Step 4：每个调用都配对一个 tool 结果，包括参数错误。
            for call in calls:
                try:
                    command = parse_command(call["function"])
                    print(f"  → 工具调用: bash({command!r})")
                    result = "[mock] hello from bash tool" if dry_run else run_bash(command)
                except ValueError as exc:
                    result = f"Error: {exc}"
                print(f"  ← 工具结果: {result[:100]}")
                batch.append({"role": "tool", "tool_call_id": call["id"], "content": result})

            # Step 5：模型看到工具结果，决定继续调用还是结束。
            messages.extend(batch)
    return "Max turns exceeded"


# ─────────────────────────────────────────────
# REPL 入口
# ─────────────────────────────────────────────
def main():
    args = cli_options()
    dry_run = args.mock or not api_key()
    mode = "DRY_RUN（无需 API Key）" if dry_run else "真实 API"
    print(f"Layer 2 — Agent Loop 演示  [{mode}]  (输入 exit 退出)\n")
    messages = []
    while True:
        try:
            prompt = "echo hello" if args.non_interactive else input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            break
        if prompt in ("exit", "quit"):
            break
        if not prompt:
            continue
        messages.append({"role": "user", "content": prompt})
        print("Assistant:", query_loop(messages, dry_run=dry_run))
        if args.non_interactive:
            break


if __name__ == "__main__":
    configure_output()
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc


# ═══════════════════════════════════════════════════════════
# 自检问题（跑完后回答，不要查代码）
# ═══════════════════════════════════════════════════════════
#
# 1. while(true) 在 query() 里还是在 queryLoop() 里？
#    这两个函数各自负责什么？
#
# 2. 工具结果为什么必须追回 messages 列表，
#    而不是临时存一个变量用完就扔？
#
# 3. 模型什么条件下会让 loop 退出？在代码里退出信号叫什么？
#    提示：看 stop_reason / tool_calls 的判断逻辑。
