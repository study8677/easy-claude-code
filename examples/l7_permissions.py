"""
Layer 7 — 三层权限系统
对应源码：claudecode_src/src/tools/BashTool/bashPermissions.ts
         claudecode_src/src/tools/BashTool/bashSecurity.ts
配套深挖：
  - 中文：docs/layers/l7-permissions.md
  - English: docs/layers/l7-permissions.en.md

核心问题：Claude Code 怎么决定一条命令是否可以执行？

你会看到：三道防线，从快到慢依次检查——

  第一层：语义拒绝（最快，静态分析）
    通过 tree-sitter AST 或字符串规则检测真正危险的操作。
    共 23 个检查器，每个都有数字 ID（方便遥测，避免字符串开销）。
    检测到危险 → 直接拒绝，不问用户。

  第二层：权限规则（用户定义的白名单/黑名单）
    用户可以配置：允许 `git commit:*`、禁止 `npm publish:*`。
    允许规则按前缀或精确匹配，禁止规则按顺序匹配参数。
    有规则命中 → 直接放行或拒绝，不弹提示。

  第三层：询问用户（最慢，兜底）
    前两层都没命中 → 弹出确认提示。
    同时智能建议一条规则，方便用户下次直接放行。

这个示例只做权限判断，不执行命令。真实 shell 语法需要完整的解析器。

无需 API Key 即可运行。

运行后请回答：
  - 为什么“每次都问用户”不是好的权限模型？
  - 数字 ID 相比字符串检查名有什么工程优势？

跑完后下一步：
  1. 读 docs/paths/p2-core-loop.md 或 docs/layers/l7-permissions.md
  2. 看 docs/source-map.md 的“工具系统与权限路径”
  3. 搜 `BASH_SECURITY_CHECK_IDS`、`canAutoApprove`、`canUseTool`
  4. 先开 `bashPermissions.ts` 和 `bashSecurity.ts`
"""

import posixpath
import re
import shlex
import unicodedata

try:
    from examples._terminal import configure_output, read_line
except ModuleNotFoundError:  # 直接运行 python examples/l*.py
    from _terminal import configure_output, read_line


# ─────────────────────────────────────────────────────────────
# 安全检查 ID（对应 bashSecurity.ts 的 BASH_SECURITY_CHECK_IDS）
# 用数字而非字符串：方便遥测统计，不浪费 token 序列化命令内容
# ─────────────────────────────────────────────────────────────
class SecurityCheckId:
    INCOMPLETE_COMMAND = 1
    OBFUSCATED_FLAGS = 4
    SHELL_METACHARACTERS = 5
    DANGEROUS_REDIRECT = 6
    COMMAND_SUBSTITUTION_INJECT = 8
    FORK_BOMB = 10
    DANGEROUS_ZSH_MODULE = 20
    HEREDOC_INJECTION = 21
    DANGEROUS_RM = 24   # 示例扩展

class SecurityResult:
    def __init__(self, allowed: bool, check_id: int | None = None, reason: str = ""):
        self.allowed = allowed
        self.check_id = check_id
        self.reason = reason

    def __repr__(self):
        if self.allowed:
            return "✓ 通过"
        return f"✗ 拒绝 [检查器#{self.check_id}]: {self.reason}"


# ─────────────────────────────────────────────────────────────
# 第一层：语义安全检查（对应 bashSecurity.ts 的 checkBashSecurity()）
#
# 关键设计：每个检查器独立、有编号、fail-fast（第一个命中就返回）。
# 只接受一条简单命令。Reject compound syntax even if a prefix matches.
# ─────────────────────────────────────────────────────────────
MAX_COMMAND = 8192
# 锚定函数名和递归调用，避免在函数体中反复回溯。
FORK_BOMB_PATTERN = r"^\s*(\w+|:)\s*\(\s*\)\s*\{\s*\1\s*\|\s*\1\s*&"
PARAMETER_EXPANSION = re.compile(r"\$[\w{@*#?$!-]")
DANGEROUS_ZSH_MODULES = {"zmodload", "sysread", "ztcp", "zsocket"}
SENSITIVE_DIRS = ("/etc", "/sys", "/proc", "/dev")
SENSITIVE_PREFIXES = tuple(d + "/" for d in SENSITIVE_DIRS)


def first_command(command: str) -> tuple[str, int | None]:
    """只在引号外识别操作符。Double quotes still allow command substitution."""
    quote = ""
    escaped = False
    for i, char in enumerate(command):
        if escaped:
            escaped = False
        elif quote == "'":
            if char == quote:
                quote = ""
        elif char == "\\":
            escaped = True
        elif char == "`" or command.startswith("$(", i):
            return command[:i], SecurityCheckId.COMMAND_SUBSTITUTION_INJECT
        elif char == "$" and PARAMETER_EXPANSION.match(command, i):
            # 双引号内仍会展开变量，无法用字面量规则判断实际参数。
            return command[:i], SecurityCheckId.SHELL_METACHARACTERS
        elif quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif command.startswith("<<", i):
            return command[:i], SecurityCheckId.HEREDOC_INJECTION
        elif char in "<>":
            return command[:i], SecurityCheckId.DANGEROUS_REDIRECT
        elif char in ";&|(){}*?[\n\r" or command.startswith(("$'", '$"'), i):
            return command[:i], SecurityCheckId.SHELL_METACHARACTERS
    return command, None


def words(command: str) -> list[str]:
    """shlex 合并引号、转义，跳过开头的环境变量赋值。"""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return []
    for i, token in enumerate(tokens):
        if not re.match(r"^[A-Za-z_]\w*=", token):
            return tokens[i:]
    return []


def is_sensitive_path(path: str) -> bool:
    # normpath 会保留开头的双斜杠，需再合并一次。
    norm = re.sub(r"/+", "/", posixpath.normpath(path))
    return norm in SENSITIVE_DIRS or norm.startswith(SENSITIVE_PREFIXES)


def check_semantic_security(command: str) -> SecurityResult:
    if not isinstance(command, str) or len(command) > MAX_COMMAND:
        return SecurityResult(False, SecurityCheckId.INCOMPLETE_COMMAND, "无效或过长的命令")
    if re.match(FORK_BOMB_PATTERN, command):
        return SecurityResult(False, SecurityCheckId.FORK_BOMB, "fork bomb 模式")
    _, check_id = first_command(command)
    if check_id:
        return SecurityResult(False, check_id, "不支持复合命令、重定向、命令替换、特殊引号或 shell 展开")
    if any(unicodedata.category(c) in {"Cc", "Cf"} and c != "\t" for c in command):
        return SecurityResult(False, SecurityCheckId.OBFUSCATED_FLAGS, "控制字符或不可见字符")

    tokens = words(command)
    if not tokens or not tokens[0]:
        return SecurityResult(False, SecurityCheckId.INCOMPLETE_COMMAND, "命令不完整")
    program = tokens[0].rsplit("/", 1)[-1]
    if program in DANGEROUS_ZSH_MODULES:
        return SecurityResult(False, SecurityCheckId.DANGEROUS_ZSH_MODULE, f"危险 ZSH 模块: {program}")
    if program == "rm" and any(arg.startswith(("/", "~", "$")) for arg in tokens[1:]):
        return SecurityResult(False, SecurityCheckId.DANGEROUS_RM, "删除敏感路径")
    if program in {"cp", "mv", "tee", "dd"}:
        for arg in tokens[1:]:
            if program in {"cp", "mv"}:
                arg = arg.removeprefix("--target-directory=").removeprefix("-t")
            elif program == "dd":
                arg = arg.removeprefix("of=")
            if is_sensitive_path(arg):
                return SecurityResult(False, SecurityCheckId.DANGEROUS_REDIRECT, "写入系统目录")
    return SecurityResult(True)


# ─────────────────────────────────────────────────────────────
# 第二层：权限规则（对应 bashPermissions.ts 的 getCommandPermission()）
#
# 规则格式：Bash(前缀:*)  或  Bash(精确命令)
# 执行前会去掉环境变量：NODE_ENV=prod npm run build → 匹配 "npm run:*"
# ─────────────────────────────────────────────────────────────
class PermissionRule:
    def __init__(self, pattern: str, allow: bool):
        """
        pattern 示例：
          "git commit:*"  → 允许所有 git commit 命令
          "npm publish"   → 只允许精确的 npm publish（无参数）
          "rm:*"          → 允许所有 rm 命令（危险！）
        """
        self.allow = allow
        if pattern.endswith(":*"):
            self.prefix = pattern[:-2]
            self.exact = None
        else:
            self.prefix = None
            self.exact = pattern

    def matches(self, command: str) -> bool:
        if not check_semantic_security(command).allowed:
            return False
        return self.matches_tokens(words(command))

    def matches_tokens(self, tokens: list[str]) -> bool:
        pattern = words(self.prefix if self.prefix is not None else self.exact)
        if not pattern or not tokens:
            return False
        # 禁止规则也覆盖路径和附加参数；允许规则不能把任意同名路径当作可信命令。
        if not self.allow:
            if tokens[0].rsplit("/", 1)[-1] != pattern[0].rsplit("/", 1)[-1]:
                return False
            # 同一个迭代器只向前扫描，允许参数之间插入其他词，如 git push origin main --force。
            args = iter(tokens[1:])
            return all(part in args for part in pattern[1:])
        if self.exact is not None:
            return tokens == pattern
        return tokens[:len(pattern)] == pattern


class PermissionSystem:
    def __init__(self):
        self.rules: list[PermissionRule] = []

    def add_rule(self, pattern: str, allow: bool):
        self.rules.append(PermissionRule(pattern, allow))
        mode = "允许" if allow else "禁止"
        print(f"  [规则] {mode}: {pattern}")

    def check_rules(self, command: str) -> bool | None:
        """
        返回 True（允许）/ False（拒绝）/ None（无匹配规则，进入第三层）
        """
        # 多条子命令一律拒绝，避免任意一段借用另一段的授权。
        if not check_semantic_security(command).allowed:
            return False
        tokens = words(command)
        decision = None
        for rule in self.rules:
            if rule.matches_tokens(tokens):
                if not rule.allow:
                    return False
                decision = True
        return decision


# ─────────────────────────────────────────────────────────────
# 第三层：询问用户（对应 bashPermissions.ts 的 askPermission()）
#
# 关键设计：同时生成一条建议规则，方便用户下次不再被打扰
# ─────────────────────────────────────────────────────────────
def suggest_rule(command: str) -> str:
    """
    根据命令生成建议的白名单规则。
    真实代码会分析命令的"语义前缀"（e.g., git commit → git commit:*）
    """
    if len(command) > MAX_COMMAND:
        return ""
    simple, _ = first_command(command)
    tokens = words(simple)
    if not tokens or not tokens[0]:
        return ""
    prefix = tokens[:1]
    if len(tokens) > 1 and re.fullmatch(r"[\w][\w.-]*", tokens[1]):
        prefix.append(tokens[1])
    return shlex.join(prefix) + ":*"


def ask_user_permission(command: str) -> bool:
    """第三层：兜底询问"""
    suggestion = suggest_rule(command)
    prompt = (
        f"\n  [权限确认] 即将执行:\n    {command}\n"
        f"  建议规则（下次自动放行）: {suggestion}\n  允许？[y/N] "
    )
    return read_line(prompt, require_tty=True) in ("y", "Y")


# ─────────────────────────────────────────────────────────────
# 完整权限检查流程（三层合并）
# ─────────────────────────────────────────────────────────────
def can_execute(command: str, permission_system: PermissionSystem) -> bool:
    """
    对应 bashPermissions.ts 的 canExecuteCommand()。
    三层顺序执行，前一层有结论就不进入下一层。
    """
    # ── 第一层：语义安全检查 ──
    result = check_semantic_security(command)
    if not result.allowed:
        print(f"  [语义拦截] {result}")
        return False

    # ── 第二层：权限规则 ──
    rule_result = permission_system.check_rules(command)
    if rule_result is not None:
        status = "✓ 规则放行" if rule_result else "✗ 规则拒绝"
        print(f"  [{status}] {command}")
        return rule_result

    # ── 第三层：询问用户 ──
    return ask_user_permission(command)


# ─────────────────────────────────────────────────────────────
# 演示
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    configure_output()
    print("═══ Layer 7：三层权限系统演示 ═══\n")

    # 初始化权限系统，预设一些规则
    perm = PermissionSystem()
    perm.add_rule("git commit:*", allow=True)   # git commit 全放行
    perm.add_rule("git push:*",   allow=True)   # git push 全放行
    perm.add_rule("npm publish",  allow=False)  # 禁止 npm publish 及附加参数
    print()

    test_commands = [
        # 第一层拦截
        (":(){:|:&};:",              "fork bomb"),
        ("echo test > /etc/passwd",  "写入系统文件"),
        ("rm -rf /home",             "危险递归删除"),
        # 第二层规则
        ("git commit -m 'fix bug'",  "已授权的命令"),
        ("npm publish",              "已禁止的命令"),
        # 第三层询问（如果上面两层没命中）
        ("ls -la",                   "普通命令，规则中没有"),
    ]

    for cmd, desc in test_commands:
        print(f"命令: {cmd}  ({desc})")
        result = can_execute(cmd, perm)
        print(f"结果: {'✓ 执行' if result else '✗ 拒绝'}\n")


# ═══════════════════════════════════════════════════════════
# 自检问题（跑完后回答，不要查代码）
# ═══════════════════════════════════════════════════════════
#
# 1. 三层权限的执行顺序是什么？
#    第一层和第三层分别在哪个源码文件里？
#
# 2. BASH_SECURITY_CHECK_IDS 用数字 ID 而不是字符串命名检查器，
#    在工程上有什么好处？
#    提示：想想如果 ID 是字符串，重命名检查器会怎样影响历史记录。
#
# 3. 一条命令通过了 bashSecurity 的 23 个检查后，是否一定会被执行？
#    还差哪一步？
