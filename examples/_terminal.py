"""终端能力检测。Keep imports silent and redirected output readable."""

import os
import sys


def configure_output():
    # 仅 CLI 调用。旧代码页无法表示的字符用 ASCII 转义显示。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")


def use_color(stream) -> bool:
    return (
        stream.isatty()
        and "NO_COLOR" not in os.environ
        and (os.name != "nt" or "WT_SESSION" in os.environ or "TERM" in os.environ)
    )
