"""终端能力检测。Keep imports silent and redirected output readable."""

import os
import sys


def configure_output():
    # 仅 CLI 调用。旧代码页无法表示的字符用 ASCII 转义显示。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")


def read_line(prompt: str, *, require_tty: bool = False) -> str | None:
    """普通输入允许管道，权限确认只接受终端。无可用输入时返回 None。"""
    try:
        if sys.stdin is None or (require_tty and not sys.stdin.isatty()):
            return None
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt, OSError, ValueError):
        return None


def use_color(stream) -> bool:
    return (
        stream.isatty()
        and "NO_COLOR" not in os.environ
        and (os.name != "nt" or "WT_SESSION" in os.environ or "TERM" in os.environ)
    )
