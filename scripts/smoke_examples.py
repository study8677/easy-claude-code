"""Run each lesson offline, from a different working directory, with stdin closed."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_EXCLUDES = {"claudecode_src", ".venv", ".git"}
# Check a useful milestone in each lesson, including both agent turns.
CASES = [
    ("l1_startup", ["--config", "missing.json", "--print", "hello"], "hello"),
    ("l2_agent_loop", ["--mock", "--non-interactive"], "end_turn"),
    ("l3_tool_system", [], "# Claude Code"),
    ("l4_ui_ink", ["--fast"], "$0.0007"),
    ("l5_state_commands", [], "/clear"),
    ("l6_advanced", [], "['bash']"),
    ("l7_permissions", [], "git commit"),
    ("l8_streaming", ["--mock", "--non-interactive"], "任务完成"),
    ("l9_context_mgmt", [], "触发 Auto-Compact"),
    ("l10_mcp", [], "mcp__mock-file-server__read_file"),
]


def snapshot():
    """Include untracked files, even when the checkout already has changes."""
    files = {}
    for directory, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SNAPSHOT_EXCLUDES]
        for name in dirs + names:
            if name == ".git":  # Linked worktrees store Git metadata in a file.
                continue
            path = Path(directory) / name
            stat = path.lstat()
            files[path.relative_to(ROOT)] = (stat.st_size, stat.st_mtime_ns, stat.st_mode)
    return files


def main() -> int:
    before = snapshot()
    failures = 0
    for lesson, flags, marker in CASES:
        script = ROOT / "examples" / f"{lesson}.py"
        try:
            result = subprocess.run(  # noqa: S603 - fixed lesson paths and flags
                [sys.executable, "-E", "-B", "-S", "-X", "utf8", str(script), *flags],
                cwd=ROOT / "scripts",
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                env={k: v for k, v in os.environ.items() if k not in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}},
                timeout=15,
                check=False,
            )
            if result.returncode or not result.stdout.strip() or marker not in result.stdout:
                print(f"FAIL {lesson} (exit {result.returncode})\n{result.stderr or result.stdout[-500:]}")
                failures += 1
            else:
                print(f"PASS {lesson}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"FAIL {lesson}: {exc}")
            failures += 1

    after = snapshot()
    changed = [str(path) for path in before.keys() | after.keys() if before.get(path) != after.get(path)]
    if changed:
        print("FAIL working tree changed:", sorted(changed))
        return 1
    print(f"{len(CASES) - failures}/{len(CASES)} passed. Working tree unchanged.")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
