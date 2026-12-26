"""
Layer 1 — 启动与入口
对应源码：claudecode_src/src/main.tsx + entrypoints/ + setup.ts
配套深挖：
  - 中文：docs/layers/l1-startup.md
  - English: docs/layers/l1-startup.en.md

核心问题：`claude` 命令敲下去之后，真正发生了什么？

你会看到：
  1. headlessProfilerCheckpoint() 打时间戳，追踪每个启动阶段耗时
  2. setup.ts 检测工作目录、API Key、权限模式，建立 session_id
  3. entrypoints/ 根据命令行参数分流到不同模式

这个文件是简化版演示，无需 API Key 即可运行。

运行后请回答：
  - 启动路径和 query 路径是在什么地方接起来的？
  - 为什么模式分流要发生在真正进入 Agent Loop 之前？

跑完后下一步：
  1. 读 docs/paths/p1-first-hour.md
  2. 看 docs/source-map.md 的“启动路径”
  3. 搜 `main_entry`、`setup`、`runHeadless`
  4. 先开 `main.tsx` 和 `setup.ts`
"""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path


# ─────────────────────────────────────────────
# 1. 性能检查点（对应 headlessProfiler.ts）
#    Claude Code 在每个启动阶段都打一个时间戳，
#    方便分析"首次渲染"到底卡在哪一步。
# ─────────────────────────────────────────────
def checkpoint(name: str, start: float):
    elapsed = (time.monotonic() - start) * 1000
    print(f"  [checkpoint] {name:30s} +{elapsed:.1f}ms")


# ─────────────────────────────────────────────
# 2. 配置加载（对应 setup.ts + getGlobalConfig()）
#    读取 ~/.myagent/config.json，获取工作目录、权限模式等。
#    文件不存在时使用默认值——Claude Code 同样如此。
# ─────────────────────────────────────────────
def load_config(config_path: Path | None = None) -> dict:
    defaults = {"permission_mode": "default", "cwd": str(Path.cwd()), "model": "deepseek-chat"}
    path = Path(config_path) if config_path is not None else Path.home() / ".myagent" / "config.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ValueError("配置必须是 JSON 对象")
        for key in defaults:
            value = settings.get(key)
            if isinstance(value, str) and value.strip() and "\0" not in value:
                if key != "permission_mode" or value in {"default", "acceptEdits", "bypassPermissions"}:
                    defaults[key] = value
    except FileNotFoundError:
        pass  # 首次运行
    except (OSError, ValueError, RecursionError) as exc:
        print(f"  [警告] 无法读取配置，使用默认值: {exc}", file=sys.stderr)
    return defaults


# ─────────────────────────────────────────────
# 3. 环境初始化（对应 setup.ts 的 setup() 函数）
#    验证工作目录存在，生成 session_id，读取环境变量。
# ─────────────────────────────────────────────
def setup(config: dict, start: float | None = None) -> str:
    if start is None:
        start = time.monotonic()
    checkpoint("setup_start", start)

    cwd = config.get("cwd")
    if not isinstance(cwd, (str, Path)) or not cwd or not Path(cwd).is_dir():
        raise ValueError(f"工作目录不存在或不是目录: {cwd}")

    # 每次启动生成唯一 session_id，用于日志追踪和费用统计
    session_id = str(uuid.uuid4())[:8]

    api_key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print("  [警告] 未检测到 API Key，请设置 DEEPSEEK_API_KEY 或 OPENAI_API_KEY")

    checkpoint("setup_done", start)
    return session_id


# ─────────────────────────────────────────────
# 4. 入口分流（对应 main.tsx 的 CLI 解析 + entrypoints/ 目录）
#    根据命令行参数决定以哪种模式运行。
#    Claude Code 的真实分流逻辑在 entrypoints/ 下：
#      - interactive.tsx   → 交互式 REPL
#      - nonInteractive.ts → --print 模式
#      - apiServer.ts      → serve 模式
# ─────────────────────────────────────────────
def run_interactive_repl(initial_prompt: str | None = None):
    """交互式模式：用户持续输入，直到 /exit"""
    print("\n[模式] 交互式 REPL — 输入 /exit 退出")
    if initial_prompt:
        print(f"[初始提示] {initial_prompt}")
    while True:
        try:
            text = input("\nYou: ").strip()
        except (KeyboardInterrupt, EOFError):
            break
        if text in ("/exit", "exit", "quit"):
            break
        if text.startswith("/"):
            print(f"Assistant: (处理斜杠命令 '{text}' — 见 Layer 5 示例)")
        else:
            print(f"Assistant: (调用 Agent Loop 处理 '{text}' — 见 Layer 2 示例)")


def run_non_interactive(prompt: str):
    """非交互模式：执行一个任务后退出，对应 claude --print '...' """
    print(f"\n[模式] 非交互 — 执行: {prompt}")
    print("Assistant: (处理完毕，退出)")
    return 0


def run_server_mode(port: int = 8080):
    """服务器模式：监听 HTTP，对应 claude serve"""
    print(f"\n[模式] HTTP 服务器 — 监听 :{port}")
    print("(真实实现在 claudecode_src/src/server/ 目录下)")


def main(argv: list[str] | None = None) -> int:
    start = time.monotonic()
    parser = argparse.ArgumentParser(description="Layer 1 — 启动与入口")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--print", dest="task", nargs="+", metavar="TEXT")
    parser.add_argument("--port", type=int, help="serve 模式的端口")
    parser.add_argument("prompt", nargs="*", help="初始提示或 serve")
    args = parser.parse_args(argv)
    if args.port is not None and (args.prompt != ["serve"] or not 1 <= args.port <= 65535):
        parser.error("serve --port 需要 1 到 65535 的端口号")
    if args.task and (args.prompt or not " ".join(args.task).strip()):
        parser.error("--print 需要非空任务")

    checkpoint("main_entry", start)
    config = load_config(args.config)
    try:
        session_id = setup(config, start)
    except ValueError as exc:
        parser.error(str(exc))
    checkpoint("ready", start)
    print(f"\n会话 {session_id} 已在 {config['cwd']} 启动")
    print(f"权限模式: {config['permission_mode']}  模型: {config['model']}\n")

    # ── 根据参数分流（对应 main.tsx 的 commander 解析）──
    if args.task:
        return run_non_interactive(" ".join(args.task))
    if args.prompt == ["serve"]:
        run_server_mode(args.port or 8080)
    else:
        run_interactive_repl(" ".join(args.prompt) or None)
    return 0


if __name__ == "__main__":
    if __package__:
        from ._terminal import configure_output
    else:
        from _terminal import configure_output

    configure_output()
    main()


# ═══════════════════════════════════════════════════════════
# 自检问题（跑完后回答，不要查代码）
# ═══════════════════════════════════════════════════════════
#
# 1. setup() 在什么时候被调用？在第一轮模型请求之前还是之后？
#
# 2. 为什么模式分流要发生在进入 Agent Loop 之前，而不是在 loop 内部判断？
#
# 3. session_id 是在哪一步创建的？如果两次运行不同的 session_id，
#    Claude Code 能否跨 session 共享对话历史？
