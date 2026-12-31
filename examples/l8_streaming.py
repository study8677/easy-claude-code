"""
Layer 8 — Async Generator：Claude Code 的流式架构
对应源码：claudecode_src/src/query.ts（async function* query()）
配套深挖：
  - 中文：docs/layers/l8-streaming.md
  - English: docs/layers/l8-streaming.en.md

核心问题：为什么 Claude Code 用 async generator 而不是回调或 Promise？

你会看到：因为 Agent Loop 需要同时满足三个要求：
  1. 流式输出（边生成边显示，不等全部完成）
  2. 可取消（用户按 Ctrl+C 时立即停止）
  3. 可组合（子 Agent 的事件可以 yield* 传递给父 Agent）

回调做不到 #3，Promise 做不到 #1，只有 generator 三者都满足。

真实源码中 query.ts 的结构：
  export async function* query(params)     ← 外层，处理启动和收尾
    async function* queryLoop(params)       ← 内层，真正的 while(true)
      yield { type: 'stream_request_start' }
      yield* processStream(stream)          ← 嵌套 generator！
      yield { type: 'tool_result', ... }
      if (done) return

事件类型（yield 出来的东西）：
  stream_request_start  → 开始一轮 API 调用
  text                  → 模型输出一段文字
  tool_use              → 模型要调用工具
  tool_result           → 工具执行完成
  done                  → 整个任务结束
  error                 → 出错（但有时会被 withheld，等待恢复）

运行方式：
  无需 API Key（DRY_RUN 模式，观察完整事件序列）：
    python examples/l8_streaming.py --mock

  有 API Key（真实 streaming）：
    pip install openai python-dotenv
    export DEEPSEEK_API_KEY=你的key
    python examples/l8_streaming.py
    也支持 .env、OPENAI_API_KEY、OPENAI_BASE_URL 和 OPENAI_MODEL。

跑完后下一步：
  1. 读 docs/paths/p2-core-loop.md
  2. 看 docs/source-map.md 的“单轮查询主链路”
  3. 搜 `stream_request_start`、`queryModelWithStreaming`、`first_chunk`
  4. 先开 `query.ts` 和 `services/api/claude.ts`
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing, nullcontext, suppress

try:
    from examples._model import (
        MAX_ARGUMENTS,
        MAX_TOOL_CALLS,
        TOOLS,
        api_key,
        cli_options,
        get_client,
        model_name,
        parse_command,
        validate_calls,
        validate_finish,
    )
    from examples._safety import command_argv
    from examples._terminal import configure_output, read_line
except ModuleNotFoundError:  # 直接运行 python examples/l*.py
    from _model import (
        MAX_ARGUMENTS,
        MAX_TOOL_CALLS,
        TOOLS,
        api_key,
        cli_options,
        get_client,
        model_name,
        parse_command,
        validate_calls,
        validate_finish,
    )
    from _safety import command_argv
    from _terminal import configure_output, read_line


async def mock_api_call(turn: int):
    """分块模拟文字和被拆开的工具参数。Each query owns its turn counter."""
    if turn == 1:
        yield "我来查一下...", []
        await asyncio.sleep(0.01)
        yield "", [(0, "mock_stream_001", "bash", '{"command":')]
        yield "", [(0, "", "", '"echo hello"}')]
    else:
        for text in ("[DRY_RUN] 看到了！", "每个 yield 都是一个独立事件，", "UI 层可以实时显示。"):
            await asyncio.sleep(0.01)
            yield text, []


async def live_api_call(client, messages):
    """流式返回增量，工具名和 JSON 参数可能分散在多个 chunk 中。"""
    stream = await client.chat.completions.create(
        model=model_name(), messages=messages, tools=TOOLS, stream=True,
    )
    try:
        finished = False
        has_calls = False
        async for chunk in stream:
            if not chunk.choices:  # usage-only chunk
                continue
            if finished:
                raise ValueError("模型流结束后仍有回复")
            choice = chunk.choices[0]
            delta = choice.delta
            fragments = []
            for call in delta.tool_calls or []:
                if getattr(call, "type", None) not in (None, "function"):
                    raise ValueError("无效的工具调用类型")
                fn = call.function
                fragments.append((call.index, call.id or "", (fn.name or "") if fn else "",
                                  (fn.arguments or "") if fn else ""))
            has_calls = has_calls or bool(fragments)
            yield delta.content or "", fragments
            if choice.finish_reason:
                validate_finish(choice.finish_reason, has_calls)
                finished = True
        if not finished:
            raise ValueError("模型流提前结束")
    finally:
        if hasattr(stream, "close"):
            await stream.close()
        elif hasattr(stream, "aclose"):
            await stream.aclose()


async def read_chunks(stream, abort_signal):
    """等待首个响应或下一块时也能取消。先结束读取任务，再关闭生成器。"""
    async with aclosing(stream):
        if abort_signal is None:
            async for chunk in stream:
                yield chunk
            return
        while not abort_signal.is_set():
            read = asyncio.create_task(anext(stream))
            abort = asyncio.create_task(abort_signal.wait())
            try:
                await asyncio.wait((read, abort), return_when=asyncio.FIRST_COMPLETED)
            finally:
                read.cancel()
                abort.cancel()
                await asyncio.gather(read, abort, return_exceptions=True)
            if abort_signal.is_set():
                return
            try:
                yield read.result()
            except StopAsyncIteration:
                return


# ─────────────────────────────────────────────────────────────
# 事件类型（对应 query.ts 里 yield 出来的各种类型）
# ─────────────────────────────────────────────────────────────
def event_stream_start(turn: int) -> dict:
    return {"type": "stream_request_start", "turn": turn}

def event_text(text: str) -> dict:
    return {"type": "text", "text": text}

def event_tool_use(name: str, args: dict, call_id: str) -> dict:
    return {"type": "tool_use", "name": name, "args": args, "id": call_id}

def event_tool_result(name: str, result: str, call_id: str) -> dict:
    return {"type": "tool_result", "name": name, "result": result, "id": call_id}

def event_done(final_text: str) -> dict:
    return {"type": "done", "text": final_text}

def event_error(message: str, withheld: bool = False) -> dict:
    """
    withheld=True 表示错误被"暂时隐藏"，等待恢复逻辑处理。
    对应 query.ts 里 isWithheldMaxOutputTokens() 的机制——
    SDK 调用方看到 error 可能直接终止会话，
    所以中间错误要先隐藏，等确认无法恢复才暴露。
    """
    return {"type": "error", "message": message, "withheld": withheld}


# ─────────────────────────────────────────────────────────────
# 工具执行（async 版本，不阻塞事件循环）
# ─────────────────────────────────────────────────────────────
async def run_bash_async(command: str, abort_signal: asyncio.Event | None = None,
                         timeout: float = 30) -> str:
    if abort_signal and abort_signal.is_set():
        return "Error: 用户取消"
    try:
        proc = await asyncio.create_subprocess_exec(
            *command_argv(command), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except (ValueError, OSError) as exc:
        return f"Error: {exc}"

    # 同时等待命令、取消信号或超时。Always reap the child, even on task cancellation.
    output = asyncio.create_task(proc.communicate())
    tasks = [output]
    if abort_signal:
        tasks.append(asyncio.create_task(abort_signal.wait()))
    try:
        done, _ = await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if output not in done:
            return "Error: 用户取消" if done else "Error: Timeout"
        stdout, stderr = output.result()
        return (stdout + stderr).decode("utf-8", errors="replace").strip()[:2000] or "(无输出)"
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
        for task in tasks[1:]:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await proc.wait()


# ─────────────────────────────────────────────────────────────
# 内层循环：async generator（对应 query.ts 的 queryLoop()）
#
# 这是 Claude Code 架构的精髓：
# 整个 Agent Loop 是一个 generator，通过 yield 吐出事件。
# UI 层通过 async for 消费这些事件，实时更新显示。
#
# 对比 Promise/回调：
#   - Promise: await 只能等一次，拿到最终结果，不适合流式
#   - 回调: 每个事件注册回调，难以组合（地狱）
#   - Generator: yield 可以暂停/恢复，yield* 可以委托给子 generator
# ─────────────────────────────────────────────────────────────
async def query_loop(
    messages: list, abort_signal: asyncio.Event | None = None,
    dry_run: bool | None = None, max_turns: int = 10, *, client=None,
) -> AsyncGenerator[dict, None]:
    """用 asyncio.create_task(render_events(query_loop(messages, abort))) 启动消费协程。"""
    if dry_run is None:
        dry_run = client is None and not api_key()
    session = nullcontext(client) if dry_run or client is not None else get_client(asynchronous=True)
    async with session as model:
        for turn in range(1, max_turns + 1):
            if abort_signal and abort_signal.is_set():
                yield event_error("用户取消")
                return
            yield event_stream_start(turn)
            if abort_signal and abort_signal.is_set():
                yield event_error("用户取消")
                return

            # 逐块显示文字，按 index 拼接交错到达的工具调用。
            text = []
            calls = {}
            stream = mock_api_call(turn) if dry_run else live_api_call(model, messages)
            try:
                async with aclosing(read_chunks(stream, abort_signal)) as chunks:
                    async for chunk, fragments in chunks:
                        if chunk:
                            if not isinstance(chunk, str):
                                raise ValueError("无效的文字增量")
                            text.append(chunk)
                            yield event_text(chunk)
                        for index, call_id, name, args in fragments:
                            if type(index) is not int or not 0 <= index < MAX_TOOL_CALLS:
                                raise ValueError("无效的工具调用序号")
                            call = calls.setdefault(index, {
                                "id": "", "type": "function", "function": {"name": "", "arguments": ""},
                            })
                            if len(call["function"]["arguments"]) + len(args) > MAX_ARGUMENTS:
                                raise ValueError("工具参数过长")
                            call["id"] += call_id
                            call["function"]["name"] += name
                            call["function"]["arguments"] += args
                if abort_signal and abort_signal.is_set():
                    yield event_error("用户取消")
                    return
                if sorted(calls) != list(range(len(calls))):
                    raise ValueError("工具调用序号不连续")
                ordered = [calls[i] for i in range(len(calls))]
                validate_calls(ordered)
            except Exception as exc:
                message = str(exc)
                yield event_error(message, withheld=any(k in message.lower() for k in ("max_tokens", "length")))
                return

            reply = {"role": "assistant", "content": "".join(text)}
            if not calls:
                messages.append(reply)
                yield event_done(reply["content"])
                return

            # 整组写入历史，避免取消时留下没有对应结果的工具调用。
            reply["tool_calls"] = ordered
            results = []
            for call in reply["tool_calls"]:
                name = call["function"]["name"]
                try:
                    command = parse_command(call["function"])
                    yield event_tool_use(name, {"command": command}, call["id"])
                    if abort_signal and abort_signal.is_set():
                        yield event_error("用户取消")
                        return
                    result = "[mock] hello" if dry_run else await run_bash_async(command, abort_signal)
                except ValueError as exc:
                    result = f"Error: {exc}"
                if abort_signal and abort_signal.is_set():
                    yield event_error("用户取消")
                    return
                results.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                yield event_tool_result(name, result, call["id"])
                if abort_signal and abort_signal.is_set():
                    yield event_error("用户取消")
                    return
            messages.extend([reply, *results])
    yield event_error("Max turns exceeded")


# ─────────────────────────────────────────────────────────────
# 消费层：UI 如何处理事件流（对应 components/App.tsx + QueryEngine.ts）
# ─────────────────────────────────────────────────────────────
async def render_events(event_stream: AsyncGenerator[dict, None]):
    """
    消费 generator 吐出的事件，实时更新 UI。
    对应 QueryEngine.ts 里 for await (const event of query(...))
    """
    async for event in event_stream:
        t = event["type"]

        if t == "stream_request_start":
            print(f"\n  [第 {event['turn']} 轮] 调用模型...", flush=True)

        elif t == "text":
            print(event["text"], end="", flush=True)

        elif t == "tool_use":
            print(f"\n  ⟳ 工具调用: {event['name']}({event['args']})", flush=True)

        elif t == "tool_result":
            result_preview = event['result'][:80]
            if len(event['result']) > 80:
                result_preview += "..."
            print(f"  ✓ 工具结果: {result_preview}", flush=True)

        elif t == "done":
            print("\n  [任务完成]", flush=True)

        elif t == "error":
            withheld = "(已隐藏，等待恢复)" if event.get("withheld") else ""
            print(f"\n  [错误] {event['message']} {withheld}", flush=True)


# ─────────────────────────────────────────────────────────────
# REPL 入口
# ─────────────────────────────────────────────────────────────
def main():
    args = cli_options()
    dry_run = args.mock or not api_key()
    mode = "DRY_RUN（无需 API Key）" if dry_run else "真实 API"
    print(f"Layer 8 — Async Generator 流式架构演示  [{mode}]  (输入 exit 退出)\n")
    messages = []
    # 在事件循环之外读取输入。No pending input thread when a turn is cancelled.
    while True:
        try:
            prompt = "echo hello" if args.non_interactive else read_line("You: ")
            if prompt in (None, "exit", "quit"):
                break
            if not prompt:
                continue
            messages.append({"role": "user", "content": prompt})
            asyncio.run(render_events(query_loop(messages, dry_run=dry_run)))
            if args.non_interactive:
                break
        except (KeyboardInterrupt, EOFError):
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
# 1. yield* 和 yield 有什么区别？
#    在 Claude Code 架构里，yield* 解决了什么问题？
#    提示：想想子 agent 的事件如何传递给父 agent。
#
# 2. error 事件的 withheld=True 是什么意思？
#    什么情况下错误会被"扣押"而不是立即暴露给调用方？
#
# 3. 如果用 Promise 代替 async generator 来实现 queryLoop，
#    "用户随时可以 Ctrl+C 取消" 这个特性会怎么实现？会变得更复杂还是更简单？
