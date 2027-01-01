"""
Layer 4 — UI 层（Ink/React）
对应源码：claudecode_src/src/components/ + screens/ + outputStyles/ + ink.ts
配套深挖：
  - 中文：docs/layers/l4-ui-ink.md
  - English: docs/layers/l4-ui-ink.en.md

核心问题：Claude Code 的进度条、spinner、彩色输出是怎么渲染的？

你会看到：Claude Code 用 Ink 框架在终端里跑 React 组件树。
  核心思想：UI = f(state)，状态变了就重新渲染，React 负责 diff。
  这和浏览器里写 React 没有本质区别——只不过渲染目标是终端而非 DOM。

  真实 App.tsx 结构：
    <App>
      <MessageList messages={state.messages} />      ← 历史消息
      <ToolProgressLine tool={state.activeTool} />   ← 当前工具进度
      <CostBar cost={state.cost} />                  ← 费用状态栏
      <InputBox />                                   ← 用户输入
    </App>

这个文件用 Python 模拟 Ink 的"状态驱动重渲染"思路，无需 Node.js。

运行后请回答：
  - 为什么终端 UI 也适合做声明式渲染？
  - 如果没有状态驱动重绘，工具进度会出什么问题？

跑完后下一步：
  1. 读 docs/paths/p1-first-hour.md 或 docs/layers/l4-ui-ink.md
  2. 看 docs/source-map.md 的“UI / 状态 / REPL 路径”
  3. 搜 `REPL`、`render`、`DO NOT ADD MORE STATE HERE`
  4. 先开 `bootstrap/state.ts` 和 `screens/REPL.tsx`
"""

import argparse
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, fields

try:
    from examples._terminal import configure_output, use_color
except ModuleNotFoundError:  # 直接运行 python examples/l*.py
    from _terminal import configure_output, use_color

# ─────────────────────────────────────────────
# 应用状态（对应 AppState.tsx）
# 所有 UI 数据都在这里，不允许组件直接修改
# ─────────────────────────────────────────────
@dataclass
class UIState:
    messages: list = field(default_factory=list)
    active_tool: str | None = None    # 正在执行的工具名
    spinner_frame: int = 0
    cost_usd: float = 0.0
    status: str = "idle"              # idle | thinking | running_tool | done
    no_color: bool = False


# ─────────────────────────────────────────────
# ANSI 颜色工具（对应 outputStyles/ + chalk 库）
# ─────────────────────────────────────────────
class Color:
    RESET  = "\033[0m"
    BOLD   = "\033[1m"
    DIM    = "\033[2m"
    GREEN  = "\033[32m"
    YELLOW = "\033[33m"
    BLUE   = "\033[34m"
    CYAN   = "\033[36m"
    WHITE  = "\033[37m"
    GRAY   = "\033[90m"

# ─────────────────────────────────────────────
# Spinner 组件（对应 components/Spinner.tsx）
# Ink 里的 spinner 就是一个每 80ms 更新一帧的组件
# ─────────────────────────────────────────────
SPINNER_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

def Spinner(frame: int) -> str:
    return SPINNER_FRAMES[frame % len(SPINNER_FRAMES)]


# ─────────────────────────────────────────────
# 渲染函数（对应 React 组件树的 render()）
#
# 关键点：这是一个【纯函数】——给定相同的 state，永远输出相同的 UI。
# Ink 的 React reconciler 负责计算 diff，只更新变化的部分。
# 这里我们用"清屏+重绘"模拟，效果等价。
# ─────────────────────────────────────────────
def format_ui(state: UIState, color: bool = False) -> str:
    """UI = f(state)。构建完整一帧，不写终端。"""
    def c(style: str, text: str) -> str:
        return f"{style}{text}{Color.RESET}" if color else text

    lines = []
    # ── 标题栏 ──────────────────────────────────────
    lines.append(c(Color.BOLD, "  Claude Code  ") + c(Color.GRAY, "Layer 4 · UI 演示"))
    lines.append(c(Color.GRAY, "  " + "─" * 50))

    # ── MessageList（对应 components/MessageList.tsx）──
    recent = state.messages[-8:]          # 只显示最近 8 条
    for msg in recent:
        role = msg["role"]
        content = msg["content"]
        preview = content if len(content) <= 80 else content[:79] + '…'
        if role == "user":
            prefix = c(Color.CYAN + Color.BOLD, "  You  ")
            text = c(Color.WHITE, preview)
        elif role == "assistant":
            prefix = c(Color.GREEN + Color.BOLD, "  AI   ")
            text = c(Color.WHITE, preview)
        else:
            prefix = c(Color.GRAY, "  tool ")
            text = c(Color.GRAY, preview)
        lines.append(f"{prefix}  {text}")

    lines.append("")

    # ── ToolProgressLine（对应 components/AgentProgressLine.tsx）──
    if state.active_tool:
        spinner = Spinner(state.spinner_frame)
        tool_text = c(Color.YELLOW, f"运行中: {state.active_tool}")
        lines.append(f"  {spinner}  {tool_text}")
    elif state.status == "thinking":
        spinner = Spinner(state.spinner_frame)
        lines.append(f"  {spinner}  {c(Color.BLUE, '思考中...')}")
    elif state.status == "done":
        lines.append(f"  {c(Color.GREEN, '✓')}  {c(Color.GRAY, '任务完成')}")

    # ── 状态栏（对应 components/StatusBar.tsx）─────────
    lines.append("")
    cost_str = c(Color.GRAY, f"  费用: ${state.cost_usd:.4f}")
    msg_count = c(Color.GRAY, f"  消息: {len(state.messages)}")
    lines.append(f"{cost_str}  {msg_count}")


    return "\n".join(lines) + "\n"


# 状态更新和整帧输出共用一把锁。Serialize writes as well as state changes.
_lock = threading.Lock()


def _draw(state: UIState, stream):
    color = not state.no_color and use_color(stream)
    frame = format_ui(state, color)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    frame = frame.encode(encoding, errors="replace").decode(encoding)
    stream.write(("\033[H\033[J" if color else "") + frame)
    stream.flush()


def render(state: UIState, stream=None):
    with _lock:
        _draw(state, stream or sys.stdout)


# ─────────────────────────────────────────────
# 状态更新（对应 React setState + useEffect 组合）
# 每次更新状态后立即重渲染
# ─────────────────────────────────────────────
def update(state: UIState, **kwargs) -> UIState:
    unknown = kwargs.keys() - {f.name for f in fields(state)}
    if unknown:
        raise ValueError(f"未知 UI 属性: {unknown}")
    with _lock:
        for key, value in kwargs.items():
            setattr(state, key, value)
        _draw(state, sys.stdout)
    return state


# ─────────────────────────────────────────────
# 动画：Spinner 在后台线程更新帧（对应 Ink 的定时器）
# ─────────────────────────────────────────────
def start_spinner(state: UIState, stop_event: threading.Event):
    while not stop_event.wait(0.08):
        with _lock:
            state.spinner_frame += 1
            _draw(state, sys.stdout)


@contextmanager
def spinner(state: UIState):
    stop = threading.Event()
    thread = threading.Thread(target=start_spinner, args=(state, stop))
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


# ─────────────────────────────────────────────
# 演示：模拟一次完整的 Agent 交互流程
# ─────────────────────────────────────────────
def demo(fast: bool = False, no_color: bool = False):
    def pause(seconds):
        if not fast:
            time.sleep(seconds)

    state = UIState(no_color=no_color)
    render(state)
    pause(0.5)

    # 1. 用户发送消息
    state = update(state,
        messages=[{"role": "user", "content": "帮我列出当前目录的文件"}],
        status="thinking"
    )
    pause(0.3)

    # 2. 模型开始思考 + spinner 动画
    with spinner(state):
        pause(1.2)

    # 3. 模型决定调用 bash 工具
    state = update(state,
        status="running_tool",
        active_tool="bash: ls -la",
    )
    with spinner(state):
        pause(1.0)

    # 4. 工具执行完成，追加结果
    state = update(state,
        messages=state.messages + [
            {"role": "tool", "content": "README.MD  PHILOSOPHY.MD  examples/..."},
        ],
        active_tool=None,
        cost_usd=0.0003,
    )
    pause(0.5)

    # 5. 模型给出最终回答
    state = update(state,
        messages=state.messages + [
            {"role": "assistant", "content": "当前目录包含：README.MD、示例文件和 examples/ 目录"},
        ],
        status="done",
        cost_usd=0.0007,
    )
    pause(2)
    print()


if __name__ == "__main__":
    configure_output()
    parser = argparse.ArgumentParser()
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args()
    try:
        demo(args.fast, args.no_color)
    except KeyboardInterrupt:
        print()


# ═══════════════════════════════════════════════════════════
# 自检问题（跑完后回答，不要查代码）
# ═══════════════════════════════════════════════════════════
#
# 1. Ink 渲染到的是什么？它和浏览器 DOM 最本质的区别是什么？
#
# 2. AppState 发生变化时，是谁来触发 UI 重新渲染？
#    （提示：看 on_change 回调和渲染函数的关系）
#
# 3. spinner 动画是靠什么机制持续更新的？
#    它和主循环（queryLoop）是在同一个线程/任务里吗？
