"""L2/L3/L8/L10 共用的工具边界。Only fixed commands and workspace files."""

import os
import stat
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath


def _check_windows_path(path: str) -> None:
    # 在任何文件系统调用前检查 UNC、设备名、盘符相对路径和备用数据流。
    candidate = PureWindowsPath(path)
    if path.replace("/", "\\").startswith("\\\\") or (candidate.drive and not candidate.root):
        raise ValueError("非法 Windows 路径")
    parts = candidate.parts[1:] if candidate.anchor else candidate.parts
    for part in parts:
        if part in {".", ".."}:
            continue
        if hasattr(os.path, "isreserved"):
            reserved = os.path.isreserved(part)
        else:  # Python 3.10–3.12
            reserved = (
                part.endswith((" ", "."))
                or any(c in '<>:"|?*' or ord(c) < 32 for c in part)
                or PureWindowsPath(part).is_reserved()
            )
        if reserved or ":" in part:
            raise ValueError("非法 Windows 路径")


def workspace_path(root: Path, path: str) -> Path:
    """先解析符号链接，再检查边界。Never pass an integer to open()."""
    if not isinstance(path, str) or not path.strip() or "\0" in path:
        raise ValueError("需要非空路径字符串")
    if os.name == "nt":
        _check_windows_path(path)
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("工作区必须是目录")
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise ValueError("路径超出工作区")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target  # 写入工具可以创建文件。
    if not stat.S_ISDIR(info.st_mode):
        _check_file(info)
    return target


def _check_file(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("不支持特殊文件")
    if info.st_nlink != 1:
        raise ValueError("不支持硬链接")


@contextmanager
def workspace_directory(root: Path, directory: Path, *, create: bool = False):
    """输入为 workspace_path 解析后的路径。POSIX 逐级打开，禁止跟随新换入的链接。"""
    root = Path(root).resolve(strict=True)
    parts = directory.relative_to(root).parts
    if ".." in parts:
        raise ValueError("路径超出工作区")
    if os.name == "nt":  # Windows 不支持 dir_fd。
        if create:
            directory.mkdir(parents=True, exist_ok=True)
        if directory.resolve(strict=True) != directory:
            raise ValueError("目录已改变")
        yield directory
        return

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def workspace_file(root: Path, path: str, mode: str):
    """打开后再检查文件描述符，检查通过前不截断文件。"""
    target = workspace_path(root, path)
    flags = {"rb": os.O_RDONLY, "r+b": os.O_RDWR, "wb": os.O_WRONLY | os.O_CREAT}[mode]
    with workspace_directory(root, target.parent, create=mode == "wb") as parent:
        if os.name == "nt":
            fd = os.open(target, flags | os.O_BINARY)
        else:
            fd = os.open(target.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        info = os.fstat(fd)
        _check_file(info)
        if target.resolve(strict=True) != target or not os.path.samestat(info, target.lstat()):
            raise ValueError("文件已改变")
        with os.fdopen(fd, mode, closefd=False) as file:
            if mode == "wb":
                file.truncate(0)
            yield file
    finally:
        os.close(fd)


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
