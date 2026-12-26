"""
Layer 3 — 工具系统
对应源码：claudecode_src/src/Tool.ts + tools.ts + tools/*/
配套深挖：
  - 中文：docs/layers/l3-tool-system.md
  - English: docs/layers/l3-tool-system.en.md

核心问题：Claude Code 怎么定义、注册、调用工具？

你会看到：每个工具 = JSON Schema（给模型看）+ Python 函数（在本地执行）。
  Tool.ts 定义接口，tools/ 下每个目录是一个工具的完整实现，
  tools.ts 是注册表，把所有工具汇总成模型可以调用的列表。

这个文件无需 API Key 即可运行，直接演示工具的定义和分发逻辑。

运行后请回答：
  - 为什么 schema 和 execute 必须分开？
  - 工具注册表在 Agent 系统里承担了什么角色？

跑完后下一步：
  1. 读 docs/paths/p1-first-hour.md 或 docs/layers/l3-tool-system.md
  2. 看 docs/source-map.md 的“工具系统与权限路径”
  3. 搜 `buildTool`、`getTools`、`canUseTool`
  4. 先开 `Tool.ts` 和 `tools.ts`
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

try:
    from examples._safety import command_argv, run_bash, workspace_path
    from examples._terminal import configure_output
except ModuleNotFoundError:  # 直接运行 python examples/l*.py
    from _safety import command_argv, run_bash, workspace_path
    from _terminal import configure_output


# ─────────────────────────────────────────────
# 工具接口（对应 Tool.ts 的 ToolDef / buildTool()）
#
# 真实 Tool.ts 里的关键字段：
#   name: string
#   description: string          ← 模型理解"这个工具是干什么的"
#   inputSchema: ToolInputJSONSchema  ← 模型知道传什么参数
#   call(input, context): Promise<ToolResult>  ← 实际执行
# ─────────────────────────────────────────────
@dataclass
class ToolDef:
    name: str
    description: str
    schema: dict          # JSON Schema —— 这一份发给模型
    execute: Callable     # Python 函数 —— 这一份在本地跑
    needs_permission: bool = False   # 对应 BashTool 的 bashToolHasPermission


# ─────────────────────────────────────────────
# 安全层（对应 bashPermissions.ts + bashSecurity.ts）
# BashTool 有完整的权限检查和危险命令检测，这里做简化版
# ─────────────────────────────────────────────
def is_dangerous(command: str) -> bool:
    try:
        command_argv(command)
    except ValueError:
        return True
    return False


def ask_permission(tool_name: str, args: dict) -> bool:
    """权限不能扩大工具能力。Confirmation cannot override the allowlist."""
    if tool_name == "bash" and is_dangerous(args.get("command")):
        return False
    if tool_name not in {"write_file", "edit_file", "bash"} or not sys.stdin.isatty():
        return False
    try:
        return input(f"  [权限] {tool_name}({args!r}) 允许？[y/N] ").strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


# ─────────────────────────────────────────────
# 工具实现（对应 tools/BashTool、FileReadTool、FileEditTool、FileWriteTool）
# ─────────────────────────────────────────────
MAX_BYTES = 64 * 1024


def _bash(args: dict, workspace_root: Path = Path(".")) -> str:
    return run_bash(args["command"])


def _read_file(args: dict, workspace_root: Path = Path(".")) -> str:
    path = workspace_path(workspace_root, args["path"])
    limit = args.get("limit", 200)
    if type(limit) is not int or limit <= 0:
        return "Error: limit 必须是正整数"
    if not path.is_file():
        return "Error: 文件不存在或不是普通文件"
    # 同时限制行数和字节数，以免单行文件耗尽内存。
    with path.open("rb") as file:
        lines = []
        remaining = MAX_BYTES
        while len(lines) < limit and remaining:
            line = file.readline(remaining)
            if not line:
                break
            remaining -= len(line)
            lines.append(line.decode("utf-8", errors="replace").rstrip("\r\n"))
        if file.read(1):
            lines.append("... (已截断)")
    return "\n".join(lines)


def _write_file(args: dict, workspace_root: Path = Path(".")) -> str:
    path = workspace_path(workspace_root, args["path"])
    data = args["content"].encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return f"已写入 {path} ({len(data)} 字节)"


def _edit_file(args: dict, workspace_root: Path = Path(".")) -> str:
    path = workspace_path(workspace_root, args["path"])
    if not path.is_file() or not args["old_str"]:
        return "Error: 需要普通文件和非空 old_str"
    with path.open("rb") as file:
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return "Error: 文件过大"
    # 编辑时拒绝损坏的 UTF-8，避免替换字符被写回原文件。
    text = data.decode("utf-8")
    if args["old_str"] not in text:
        return "Error: 未找到要替换的文本"
    new_text = text.replace(args["old_str"], args["new_str"], 1)
    path.write_bytes(new_text.encode("utf-8"))
    return "编辑成功"


# ─────────────────────────────────────────────
# 工具注册表（对应 tools.ts 的 getTools()）
#
# 真实 tools.ts 里：
#   export function getTools(context: ToolUseContext): Tools {
#     return [BashTool, FileReadTool, FileEditTool, ...]
#   }
# ─────────────────────────────────────────────
TOOL_REGISTRY: dict[str, ToolDef] = {
    t.name: t for t in [
        ToolDef(
            name="bash",
            description="白名单命令：python --version 或 echo TEXT",
            schema={
                "type": "object",
                "properties": {"command": {"type": "string", "description": "要执行的命令"}},
                "required": ["command"],
            },
            execute=_bash,
            needs_permission=True,
        ),
        ToolDef(
            name="read_file",
            description="读取文件内容",
            schema={
                "type": "object",
                "properties": {
                    "path":  {"type": "string", "description": "文件路径"},
                    "limit": {"type": "integer", "description": "最多读取行数"},
                },
                "required": ["path"],
            },
            execute=_read_file,
            needs_permission=False,   # 只读，无需确认
        ),
        ToolDef(
            name="write_file",
            description="写入文件（覆盖）",
            schema={
                "type": "object",
                "properties": {
                    "path":    {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
            execute=_write_file,
            needs_permission=True,
        ),
        ToolDef(
            name="edit_file",
            description="精确替换文件中的一段文本",
            schema={
                "type": "object",
                "properties": {
                    "path":    {"type": "string"},
                    "old_str": {"type": "string", "description": "要被替换的原始文本"},
                    "new_str": {"type": "string", "description": "替换后的新文本"},
                },
                "required": ["path", "old_str", "new_str"],
            },
            execute=_edit_file,
            needs_permission=True,
        ),
    ]
}


def get_openai_schemas() -> list[dict]:
    """
    把注册表转换成 OpenAI 工具格式——这才是发给模型的内容。
    对应 tools.ts 里把 ToolDef 转换成 API 请求格式的逻辑。
    """
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.schema,
            },
        }
        for t in TOOL_REGISTRY.values()
    ]


def dispatch(name: str, args: dict, workspace_root: Path = Path(".")) -> str:
    """
    工具分发（对应 Tool.ts 的 call() 方法）。
    根据工具名找到实现，做权限检查，执行，返回结果字符串。
    """
    tool = TOOL_REGISTRY.get(name) if isinstance(name, str) else None
    if not tool:
        return f"Error: 未知工具 '{name}'"
    if not isinstance(args, dict) or not args.keys() >= set(tool.schema["required"]):
        return "Error: 缺少必填参数"
    types = {"string": str, "integer": int}
    for key, value in args.items():
        spec = tool.schema["properties"].get(key)
        if not spec or type(value) is not types[spec["type"]]:
            return f"Error: 无效参数 {key}"
    if tool.needs_permission and not ask_permission(name, args):
        return "Error: 用户拒绝了权限请求"
    try:
        return tool.execute(args, workspace_root)
    except (OSError, ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


# ─────────────────────────────────────────────
# 演示：打印注册表 + 手动调用几个工具
# ─────────────────────────────────────────────
if __name__ == "__main__":
    configure_output()
    print("═══ 已注册的工具（这是模型看到的 JSON Schema）═══\n")
    for schema in get_openai_schemas():
        f = schema["function"]
        print(f"  [{f['name']}]  {f['description']}")
        props = f["parameters"].get("properties", {})
        for p, v in props.items():
            req = "必填" if p in f["parameters"].get("required", []) else "可选"
            print(f"    - {p} ({v['type']}, {req}): {v.get('description', '')}")
        print()

    print("═══ 手动分发工具调用 ═══\n")

    # 模拟模型发出的工具调用
    print("bash: python --version")
    print(dispatch("bash", {"command": "python --version"}))
    print()

    print("read_file: README.MD (前 5 行)")
    print(dispatch("read_file", {"path": "README.MD", "limit": 5}, Path(__file__).resolve().parents[1]))
    print()

    print("未知工具: fly_to_moon")
    print(dispatch("fly_to_moon", {}))


# ═══════════════════════════════════════════════════════════
# 自检问题（跑完后回答，不要查代码）
# ═══════════════════════════════════════════════════════════
#
# 1. 工具的 schema（模型看到的）和 execute（运行时调用的）为什么要分开？
#    如果合并成一个函数，会有什么问题？
#
# 2. dispatch() 找到工具后，调用的是工具对象的哪个方法？
#    找不到工具时应该返回什么格式的结果让模型能理解？
#
# 3. Tool.ts、tools.ts、tools/BashTool/ 各自负责哪一层？
#    提示：接口定义 / 注册表 / 具体实现。
