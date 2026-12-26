"""L2/L3/L8/L10 共用的工具边界。Only fixed commands and workspace files."""

import os
import subprocess
import sys
from pathlib import Path


def workspace_path(root: Path, path: str) -> Path:
    """先解析符号链接，再检查边界。Never pass an integer to open()."""
    if not isinstance(path, str) or not path.strip() or "\0" in path:
        raise ValueError("需要非空路径字符串")
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("工作区必须是目录")
    candidate = Path(path)
    if os.name == "nt":
        # 拒绝网络设备、保留名称和 NTFS 备用数据流，避免解析时访问网络。
        parts = candidate.parts[1:] if candidate.anchor else candidate.parts

        def reserved(part: str) -> bool:
            if ":" in part:
                return True
            if hasattr(os.path, "isreserved"):
                return os.path.isreserved(part)
            return (part not in {".", ".."} and part.endswith((" ", "."))) or Path(part).is_reserved()

        if candidate.drive.startswith("\\\\") or any(reserved(part) for part in parts):
            raise ValueError("非法 Windows 路径")
    target = (root / candidate).resolve()
    if not target.is_relative_to(root):
        raise ValueError("路径超出工作区")
    if target.exists() and not (target.is_file() or target.is_dir()):
        raise ValueError("不支持特殊文件")
    if target.is_file() and target.stat().st_nlink > 1:
        raise ValueError("不支持硬链接")
    return target


def command_argv(command: str) -> list[str]:
    """教学白名单。Only the program chooses executable, flags and code."""
    if command == "python --version":
        return [sys.executable, "-I", "-S", "--version"]
    if (
        isinstance(command, str)
        and command.startswith("echo ")
        and len(command) <= 1000
        and command.isprintable()
        and not any(c in command for c in ";&|<>$`\\()")
    ):
        # echo 是部分平台的 shell 内建命令。用固定程序打印数据，绝不拼接代码。
        return [sys.executable, "-I", "-S", "-X", "utf8", "-c", "import sys; print(sys.argv[1])", command[5:]]
    raise ValueError("仅允许 python --version 或 echo TEXT")


def run_bash(command: str) -> str:
    try:
        result = subprocess.run(  # noqa: S603 - command_argv fixes the executable and code
            command_argv(command),
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return f"Error: {exc}"
    return (result.stdout + result.stderr).strip()[:2000] or "(无输出)"
