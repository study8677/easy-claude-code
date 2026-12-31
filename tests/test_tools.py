import io
import ntpath
import os
import re
import sys
import time
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from examples import _safety
from examples import l3_tool_system as tools
from examples import l7_permissions as permissions
from examples import l10_mcp as mcp

ROOT = Path(__file__).resolve().parents[1]


class ToolTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name) / "work"
        self.workspace.mkdir()
        self.example = self.workspace / "demo"
        self.example.write_text("你好\nhello\n", encoding="utf-8")
        self.server = mcp.MockMCPServer(self.workspace)
        self.client = mcp.MockMCPClient(self.server)

    def call(self, name, args):
        return tools.dispatch(name, args, self.workspace)

    def rpc(self, name, args):
        return self.server.handle(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        )["result"]

    def test_read_write_edit(self):
        self.assertEqual(len(tools.get_openai_schemas()), 4)
        self.assertEqual(self.call("read_file", {"path": "demo", "limit": 1}), "你好\n... (已截断)")
        with patch.object(tools, "ask_permission", return_value=True) as ask:
            self.call("write_file", {"path": "sub/x", "content": "one one"})
            self.call("edit_file", {"path": "sub/x", "old_str": "one", "new_str": "two"})
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(self.call("read_file", {"path": "sub/x"}), "two one")

    def test_reject_invalid_schema_and_files(self):
        for args in [
            {},
            None,
            {"path": 0},
            {"path": "."},
            {"path": ""},
            {"path": "bad\0name"},
            *({"path": "demo", "limit": n} for n in [0, -5, True, "1"]),
        ]:
            self.assertTrue(self.call("read_file", args).startswith("Error"))
        self.assertTrue(self.call("unknown", {}).startswith("Error"))
        with patch.object(tools, "ask_permission", return_value=True):
            self.assertTrue(
                self.call("edit_file", {"path": "demo", "old_str": "", "new_str": "x"}).startswith("Error")
            )
            self.example.write_bytes(b"a\xff")
            self.assertTrue(
                self.call("edit_file", {"path": "demo", "old_str": "a", "new_str": "x"}).startswith("Error")
            )
            self.assertEqual(self.example.read_bytes(), b"a\xff")
        self.example.write_bytes(b"x" * 200000)
        self.assertLess(len(self.call("read_file", {"path": "demo"})), 70000)

    def check_escape(self, path, directory):
        with patch.object(tools, "ask_permission", return_value=True):
            for tool, extra in [
                ("read_file", {}),
                ("write_file", {"content": "bad"}),
                ("edit_file", {"old_str": "ok", "new_str": "bad"}),
            ]:
                self.assertTrue(self.call(tool, {"path": path, **extra}).startswith("Error"))
        self.assertTrue(self.rpc("read_file", {"path": path})["isError"])
        self.assertTrue(self.rpc("list_directory", {"path": directory})["isError"])

    def test_traversal_and_absolute_escape(self):
        outside = self.workspace.parent / "outside"
        outside.write_text("ok", encoding="utf-8")
        self.check_escape("../outside", "..")
        self.check_escape(str(outside), str(outside.parent))
        self.check_escape("../new/file", "../new")
        self.assertEqual(outside.read_text(encoding="utf-8"), "ok")
        self.assertFalse((outside.parent / "new").exists())

    def test_windows_path_components(self):
        (self.workspace / "sub").mkdir()
        # Exercise the Windows component checks on POSIX CI as well.
        with patch.object(_safety, "os", SimpleNamespace(name="nt", path=ntpath)):
            for path in (
                "sub/a:b", r"sub\demo:stream", "NUL.txt", "dir/COM1", "aux", "sub/name.", "foo ",
                "a?b", "a<b", "x\nx", "C:local", r"\\server\share\name", "//server/share/name",
            ):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "非法 Windows 路径"):
                    _safety.workspace_path(self.workspace, path)
            self.assertEqual(_safety.workspace_path(self.workspace, "sub/../demo"), self.example)

    def test_hard_links_and_special_files_are_rejected(self):
        alias = self.workspace / "other"
        try:
            alias.hardlink_to(self.example)
        except OSError as exc:
            self.skipTest(f"Hard links unavailable: {exc}")
        self.check_escape("other", "other")
        self.assertEqual(self.example.read_text(encoding="utf-8"), "你好\nhello\n")
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.workspace / "pipe")
            with self.assertRaisesRegex(ValueError, "特殊文件"):
                _safety.workspace_path(self.workspace, "pipe")

    def test_edit_keeps_original_line_endings_and_truncates_old_bytes(self):
        self.example.write_bytes(b"before\r\nsecond\r\n")
        with patch.object(tools, "ask_permission", return_value=True):
            self.call("edit_file", {"path": "demo", "old_str": "before", "new_str": "a"})
            self.assertEqual(self.example.read_bytes(), b"a\r\nsecond\r\n")
            self.call("write_file", {"path": "demo", "content": "短"})
            self.assertEqual(self.example.read_bytes(), "短".encode())

    def test_failed_file_validation_does_not_truncate(self):
        original = self.example.read_bytes()
        with (
            patch.object(tools, "ask_permission", return_value=True),
            patch("os.fstat", side_effect=OSError("stat failed")) as fstat,
        ):
            self.assertTrue(self.call("write_file", {"path": "demo", "content": "new"}).startswith("Error"))
            self.assertTrue(self.rpc("read_file", {"path": "demo"})["isError"])
        self.assertEqual(fstat.call_count, 2)
        for call in fstat.call_args_list:
            with self.assertRaises(OSError):
                os.fstat(call.args[0])
        self.assertEqual(self.example.read_bytes(), original)

    def test_symlink_escape(self):
        outside = self.workspace.parent / "outside"
        outside.write_text("ok", encoding="utf-8")
        try:
            (self.workspace / "link").symlink_to(outside.parent, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        self.check_escape("link/outside", "link")
        self.assertEqual(outside.read_text(encoding="utf-8"), "ok")

    def test_fd_is_never_opened_or_closed(self):
        with self.example.open("rb") as file:
            fd = file.fileno()
            self.assertTrue(self.rpc("read_file", {"path": fd})["isError"])
            self.assertEqual(os.fstat(fd).st_size, self.example.stat().st_size)
            self.assertEqual(file.tell(), 0)
        for path in [0, None, True, "", "\0"]:
            self.assertTrue(self.rpc("list_directory", {"path": path})["isError"])

    def test_mcp_read_preview_limits(self):
        for length in (200, 201, 999, 1000, 1001, 4500):
            with self.subTest(length=length):
                content = ("字" * length).encode()
                output = io.StringIO()
                with (
                    patch.object(mcp.os, "scandir"),
                    patch.object(mcp, "workspace_file", side_effect=[io.BytesIO(content), FileNotFoundError]),
                    redirect_stdout(output),
                ):
                    mcp.demo()
                display = output.getvalue()
                self.assertIn("字" * 200 + "\n", display)
                self.assertEqual("工具结果共" in display, length > 200)
                if length > 200:
                    self.assertIn(f"工具结果共 {min(length, 1000)} 字符", display)
                self.assertEqual("文件可能还有更多内容" in display, length >= 1000)

    def test_mcp_tool_and_protocol_errors(self):
        self.assertFalse(self.rpc("read_file", {"path": "demo"})["isError"])
        for name in ["unknown", "read_file"]:
            self.assertTrue(self.rpc(name, {"path": "missing"})["isError"])
            with self.assertRaises(RuntimeError):
                self.client.call_tool(name, {"path": "missing"})
        for params in [None, 0, [], "bad", {}, {"name": "read_file", "arguments": []}]:
            response = self.server.handle({"id": 5, "method": "tools/call", "params": params})
            self.assertEqual(response["error"]["code"], -32602)
            self.assertEqual(response["id"], 5)
        self.assertIn("result", self.server.handle({"method": "initialize", "params": None}))
        with self.assertRaisesRegex(RuntimeError, "-32601"):
            self.client._call("unknown")
        with patch.object(self.server, "handle", wraps=self.server.handle) as handle:
            self.client._call("tools/list", {})
            self.assertEqual(handle.call_args.args[0]["params"], {})

    def test_registry_names_and_forwarding(self):
        registry = mcp.build_tool_registry(self.client)
        name = "mcp__mock-file-server__read_file"
        self.assertEqual(registry[name].schema()["function"]["name"], name)
        self.assertNotIn("read_file", registry)
        self.assertIn("你好", registry[name].execute({"path": "demo"}))
        self.assertIn("demo", self.client.call_tool("list_directory", {}))

    def test_mcp_rejects_invalid_ids_and_malformed_responses(self):
        for invalid in [True, [], {}]:
            request = {"id": invalid, "method": "tools/list"}
            with self.subTest(request=request):
                self.assertEqual(self.server.handle(request)["error"]["code"], -32600)
        for response in [
            {"jsonrpc": "2.0", "id": True, "result": {"tools": []}},
            {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}},
            {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": " "}]}},
            {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "demo", "inputSchema": []}]}},
        ]:
            with self.subTest(response=response), patch.object(self.server, "handle", return_value=response):
                with self.assertRaises(RuntimeError):
                    mcp.MockMCPClient(self.server).list_tools()
        for result in [
            {"content": [{"type": "text", "text": 0}]},
            {"content": [{}]},
            {"content": [{"type": "text", "text": "ok"}], "isError": 0},
        ]:
            with self.subTest(result=result), patch.object(self.client, "_call", return_value={"result": result}):
                with self.assertRaises(RuntimeError):
                    self.client.call_tool("demo", {})

    def test_registry_rejects_duplicates_and_keeps_the_registered_name(self):
        definitions = self.server._tool_schemas()
        with patch.object(self.client, "list_tools", return_value=definitions):
            registry = mcp.build_tool_registry(self.client)
            tool = registry["mcp__mock-file-server__read_file"]
            definitions[0]["name"] = "list_directory"
            self.assertIn("你好", tool.execute({"path": "demo"}))
            with self.assertRaisesRegex(ValueError, "重复工具"):
                mcp.build_tool_registry(self.client)

    def test_exported_schemas_do_not_mutate_dispatch_rules(self):
        schema = next(s["function"] for s in tools.get_openai_schemas() if s["function"]["name"] == "read_file")
        self.assertIsNot(schema["parameters"]["required"], tools.TOOL_REGISTRY["read_file"].schema["required"])
        schema["parameters"]["required"].clear()
        self.assertTrue(self.call("read_file", {}).startswith("Error"))

    def test_noninteractive_denial(self):
        with patch.object(sys, "stdin", Mock(isatty=lambda: False)), patch("builtins.input") as prompt:
            for name, args in [
                ("bash", {"command": "echo test"}),
                ("write_file", {"path": "demo", "content": ""}),
                ("edit_file", {"path": "demo", "old_str": "hello", "new_str": ""}),
            ]:
                self.assertTrue(self.call(name, args).startswith("Error"))
            self.assertFalse(permissions.ask_user_permission("example"))
            prompt.assert_not_called()
        self.assertIn("hello", self.example.read_text(encoding="utf-8"))

    def test_allowlist_is_enforced_after_permission(self):
        with patch.object(tools, "ask_permission", return_value=True):
            for command in [
                "",
                "env rm",
                "echo test; other",
                "echo hi | other",
                "echo > file",
                "bash -c test",
            ]:
                self.assertTrue(tools.is_dangerous(command))
                self.assertTrue(self.call("bash", {"command": command}).startswith("Error"))
            self.assertEqual(self.call("bash", {"command": "echo 你好"}), "你好")


class MCPListingTests(unittest.TestCase):
    def test_listing_boundaries(self):
        for size in (0, 19, 20, 21, 45):
            with self.subTest(size=size):
                entries = [
                    SimpleNamespace(name=f"item{i:02}", is_dir=Mock(return_value=i == 0))
                    for i in reversed(range(size))
                ]
                root = Mock(spec=Path)
                root.resolve.return_value = root
                with (
                    patch.object(mcp, "workspace_path", return_value=root),
                    patch.object(mcp, "workspace_directory", return_value=nullcontext(root)),
                    patch.object(mcp.os, "scandir", return_value=nullcontext(iter(entries))),
                ):
                    client = mcp.MockMCPClient(mcp.MockMCPServer())
                    listing = client.call_tool("list_directory", {}).splitlines()

                expected = [f"  item{i:02}" for i in range(min(size, 20))]
                if expected:
                    expected[0] += "/"
                else:
                    expected.append("(空目录)")
                if size > 20:
                    expected.append(f"  … (省略 {size - 20} 项)")
                self.assertEqual(listing, expected)

    def test_preview_shows_omitted_count_for_realistic_names(self):
        names = [
            ".gitignore",
            "CLAUDE.md",
            "PHILOSOPHY.MD",
            "PHILOSOPHY_EN.MD",
            "README.MD",
            "README_EN.MD",
            "agent.md",
            "pyproject.toml",
            "docs",
            "examples",
            "scripts",
            "tests",
            "l1-startup.md",
            "l2-agent-loop.md",
            "l3-tool-system.md",
            "l4-ui-ink.md",
            "l5-state-commands.md",
            "l6-advanced.md",
            "l7-permissions.md",
            "l8-streaming.md",
            "l9-context.md",
            "l10-query-engine.md",
            "l11-api-streaming.md",
            "l12-repl-ui.md",
            "l13-mcp-hooks-plugins.md",
        ]
        directories = {"docs", "examples", "scripts", "tests"}
        entries = [
            SimpleNamespace(name=name, is_dir=Mock(return_value=name in directories))
            for name in reversed(names)
        ]
        shown = [
            f"  {name}/" if name in directories else f"  {name}"
            for name in sorted(names)[:20]
        ]
        omitted = len(names) - 20
        note = f"… (省略 {omitted} 项)"
        listing = "\n".join([*shown, f"  {note}"])
        root = Mock(spec=Path)
        root.resolve.return_value = root
        output = io.StringIO()
        with (
            patch.object(mcp, "workspace_path", return_value=root),
            patch.object(mcp, "workspace_directory", return_value=nullcontext(root)),
            patch.object(mcp.os, "scandir", return_value=nullcontext(iter(entries))),
            patch.object(mcp, "workspace_file", side_effect=[io.BytesIO(b"readme"), FileNotFoundError]),
            redirect_stdout(output),
        ):
            mcp.demo()

        display = output.getvalue()
        self.assertGreater(len(listing), 200)
        self.assertNotIn(note, listing[:200])
        self.assertEqual(display.count(note), 1)
        self.assertIn(f"...(预览截断，工具结果共 {len(listing)} 字符)\n    {note}\n", display)
        self.assertNotIn(sorted(names)[20], display)
        self.assertIn(sorted(names)[0], display.split("预览截断", 1)[0])


class PermissionTests(unittest.TestCase):
    def setUp(self):
        self.rules = permissions.PermissionSystem()
        with redirect_stdout(io.StringIO()):
            self.rules.add_rule("git commit:*", True)
            self.rules.add_rule("npm:*", True)
            self.rules.add_rule("npm publish", False)

    def test_eof_and_interrupt_fail_closed(self):
        with patch.object(sys, "stdin", Mock(isatty=lambda: True)), redirect_stdout(io.StringIO()):
            for exc in [EOFError, KeyboardInterrupt, OSError, ValueError]:
                with patch("builtins.input", side_effect=exc):
                    self.assertFalse(permissions.ask_user_permission("example"))
                    self.assertFalse(tools.ask_permission("write_file", {"path": "demo"}))

    def test_unavailable_terminal_never_grants_permission(self):
        closed = io.StringIO()
        closed.close()
        for stream in (None, closed, Mock(isatty=Mock(side_effect=OSError))):
            with self.subTest(stream=stream), patch.object(sys, "stdin", stream), patch("builtins.input") as prompt:
                self.assertFalse(permissions.ask_user_permission("example"))
                self.assertFalse(tools.ask_permission("write_file", {"path": "demo"}))
                prompt.assert_not_called()

    def test_interactive_confirmation_requires_explicit_yes(self):
        with patch.object(sys, "stdin", Mock(isatty=lambda: True)):
            for answer in (" Y ", "yes", "", "n"):
                with patch("builtins.input", return_value=answer):
                    self.assertEqual(permissions.ask_user_permission("example"), answer == " Y ")
                    self.assertEqual(tools.ask_permission("write_file", {"path": "demo"}), answer == " Y ")

    def test_deny_precedence_and_tokens(self):
        for command in [
            "npm publish",
            "npm publish --tag latest",
            "npm --silent publish",
            "/usr/bin/npm publish",
            "FOO='a b' npm publish",
            "n'pm' publ\\ish",
            "git commit; npm publish",
        ]:
            self.assertIs(self.rules.check_rules(command), False, command)
        self.rules.rules.reverse()
        self.assertIs(self.rules.check_rules("npm publish"), False)
        for word in ["commit_evil", "commit-evil", "commit123"]:
            self.assertIsNone(self.rules.check_rules(f"git {word}"))
        self.assertTrue(self.rules.check_rules("A='b c' git commit -m 'ok; |'"))
        self.assertTrue(self.rules.check_rules("npm test"))

    def test_flag_denials_override_prefix_allows(self):
        for prefix, pattern, extra in [
            ("rm:*", "rm -rf", "build"),
            ("curl:*", "curl -X", "POST https://example.com"),
            ("git:*", "git -C", "repo status"),
        ]:
            with self.subTest(pattern=pattern), redirect_stdout(io.StringIO()):
                self.rules.add_rule(prefix, True)
                self.rules.add_rule(pattern, False)
                self.assertIs(self.rules.check_rules(pattern), False)
                self.assertIs(self.rules.check_rules(f"{pattern} {extra}"), False)

    def test_only_deny_rules_skip_intervening_arguments(self):
        with redirect_stdout(io.StringIO()):
            self.rules.add_rule("git push:*", True)
            self.rules.add_rule("git push --force", False)
        self.assertIs(self.rules.check_rules("git push origin main --force"), False)
        self.assertIs(self.rules.check_rules("git -C repo push origin --force"), False)
        self.assertIs(self.rules.check_rules("git push origin main"), True)
        self.assertIsNone(self.rules.check_rules("git --force push"))
        self.assertIsNone(self.rules.check_rules("git -C repo push"))
        self.assertIsNone(self.rules.check_rules("echo git push --force"))
        exact = permissions.PermissionRule("git push --force", allow=True)
        self.assertTrue(exact.matches("git push --force"))
        self.assertFalse(exact.matches("git push origin --force"))
        self.assertFalse(exact.matches("git push --force origin"))

    def test_shell_specific_quotes_and_braces(self):
        for command in [
            r"git commit -m $'\''; echo PWNED #'",
            r"git commit -m $'\''$(id)#'",
            'git commit -m $"message"',
            "rm -rf {/,/tmp}",
            "git commit -m }",
        ]:
            with self.subTest(command=command):
                result = permissions.check_semantic_security(command)
                self.assertEqual(result.check_id, permissions.SecurityCheckId.SHELL_METACHARACTERS)
                self.assertIs(self.rules.check_rules(command), False)
        for command in [
            "git commit -m \"literal $'text' {a,b}\"",
            "git commit -m 'literal $\"text\" {a,b}'",
            r"git commit -m \{literal\}",
        ]:
            self.assertIs(self.rules.check_rules(command), True, command)

    def test_sensitive_paths_are_normalized(self):
        for command in [
            "cp evil //etc/passwd",
            "tee ///etc/passwd",
            "dd if=/dev/zero of=///dev/sda",
            "cp evil /tmp/../etc/passwd",
            "cp evil /etc",
            "mv file /sys",
            "mv --target-directory=/sys file",
            "cp -t/etc file",
            "tee /proc/./version",
        ]:
            result = permissions.check_semantic_security(command)
            self.assertEqual(result.check_id, permissions.SecurityCheckId.DANGEROUS_REDIRECT, command)
        self.assertTrue(permissions.check_semantic_security("cp file /etc-backup").allowed)

    def test_literal_rules_do_not_approve_unresolved_shell_expansions(self):
        for command in ["npm $ACTION", 'npm "$ACTION"', 'npm "${ACTION}"', "npm *"]:
            self.assertIs(self.rules.check_rules(command), False, command)
        for command in ["npm test '$ACTION'", r"npm test \$ACTION", "npm test '*'"]:
            self.assertIs(self.rules.check_rules(command), True, command)

    def test_compounds_rejected_before_prompt(self):
        with (
            patch.object(permissions, "ask_user_permission", return_value=True) as prompt,
            redirect_stdout(io.StringIO()),
        ):
            for tail in [
                "&& next",
                "|| next",
                "; next",
                "| next",
                "\nnext",
                "$(next)",
                chr(96) + "next" + chr(96),
                ' "$(next)"',
                " <<EOF\nnext\nEOF",
                " > file",
                " 'unterminated",
            ]:
                command = "git commit" + tail
                self.assertFalse(self.rules.rules[0].matches(command))
                self.assertFalse(permissions.can_execute(command, self.rules))
            prompt.assert_not_called()

    def test_checks_and_suggestions(self):
        for command in [
            "rm -r -f /",
            "rm --recursive --force /",
            "r''m / -rf",
            "rm --fo\rrce /",
            "zmodload module",
            'echo hi > "/etc/passwd"',
            "tee /etc/passwd",
            "cp x /etc/passwd",
            "dd if=/dev/zero of=/dev/sda",
            "git\x00 commit",
            "git\u200b commit",
        ]:
            self.assertFalse(permissions.check_semantic_security(command).allowed, command)
        for command in ['echo "hello zmodload world"', "echo ';'", "echo 'a|'", "echo hello\\;"]:
            self.assertTrue(permissions.check_semantic_security(command).allowed, command)
        self.assertEqual(permissions.suggest_rule("NODE_ENV=prod npm run build"), "npm run:*")
        self.assertEqual(permissions.suggest_rule("ls && other"), "ls:*")

    def test_bounded_fork_pattern(self):
        for command in [":(){:|:&};:", "f(){ f|f& };f"]:
            self.assertEqual(
                permissions.check_semantic_security(command).check_id, permissions.SecurityCheckId.FORK_BOMB
            )
        start = time.monotonic()
        for size in (500, 5000, 50000):
            incomplete = ":(){" + ":|" * size
            self.assertIsNone(re.search(permissions.FORK_BOMB_PATTERN, incomplete))
            self.assertFalse(permissions.check_semantic_security(incomplete).allowed)
        self.assertLess(time.monotonic() - start, 1.0)
