import io
import os
import shutil
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts import smoke_examples
from scripts.check_docs import check_docs


class DocsCheckTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        examples = [f"l{i}_lesson.py" for i in range(1, 11)]
        for name in examples:
            self.write(f"examples/{name}")
        for readme in ("README.MD", "README_EN.MD"):
            self.write(readme, "\n".join(f"[{name}](./examples/{name})" for name in examples))
        self.bridges = ("docs/example-source-bridge.md", "docs/example-source-bridge.en.md")
        for bridge in self.bridges:
            self.write(bridge, "\n".join(f"[{name}](../examples/{name})" for name in examples))

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_links_and_anchors(self):
        self.write(
            "docs/guide.md",
            """# 1. 启动 `query()`
## Next step
## Next step
`l10_lesson.py`
<a id="route"></a>
<a name='old-route'></a>
""",
        )
        self.write(
            "docs/guide.en.md",
            """# Guide
[jump](#guide)
[中文](./guide.md#1-启动-query)
[duplicate](guide.md#next-step-1 "title")
[route](../docs/guide.md#route)
[legacy](guide.md#old-route)
[example](../examples/l10_lesson.py)
[web](https://example.com/#fragment)
`[ignore](broken.md)`
```md
[ignore](broken.md)
```
""",
        )
        self.write("docs/superpowers/plan.md", "[docs](../guide.en.md)")
        self.assertEqual(check_docs(self.root), [])

    def test_broken_files_and_local_mirror(self):
        self.write("claudecode_src/src/main.tsx")
        self.write(
            "notes.MD",
            """[missing](missing.md)
![image](./missing.png)
[src]: claudecode_src/src/main.tsx
<a href="../outside.md">outside</a>
""",
        )
        errors = check_docs(self.root)
        self.assertEqual(len(errors), 4)
        for line, dest in enumerate(
            ["missing.md", "./missing.png", "claudecode_src/src/main.tsx", "../outside.md"], 1
        ):
            self.assertIn(f"notes.MD:{line}: broken or untracked link {dest}", errors)

    def test_broken_anchors(self):
        self.write("notes.md", "# Real\n[bad](#nonexistent)\n[bad](other.md#fake)")
        self.write("other.md", "```md\n# Fake\n```")
        self.assertEqual(
            check_docs(self.root),
            [
                "notes.md:2: broken anchor #nonexistent",
                "notes.md:3: broken anchor other.md#fake",
            ],
        )

    def test_git_index_and_untracked_docs_are_checked_separately(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("Git unavailable")
        self.write("docs/guide.md", "[draft](draft.md)")
        # Never inherit the calling checkout's Git directory or index.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        with patch.dict(os.environ, env, clear=True):
            for args in (["init", "-q"], ["add", "--", "docs", "README.MD", "README_EN.MD", "examples"]):
                subprocess.run([git, *args], cwd=self.root, check=True)  # noqa: S603 - local fixture only
            self.write("docs/guide.en.md")
            self.write("docs/draft.md", "[bad](absent.md)")
            self.write("docs/draft.en.md")
            errors = check_docs(self.root)
        self.assertIn("docs/guide.md:1: broken or untracked link draft.md", errors)
        self.assertIn("docs/draft.md:1: broken or untracked link absent.md", errors)
        self.assertIn("docs/guide.md: untracked bilingual counterpart docs/guide.en.md", errors)

    def test_bad_input_does_not_hide_other_doc_errors(self):
        (self.root / "invalid.md").write_bytes(b"\xff")
        self.write("links.md", "[bad](https://[invalid)\n[missing](absent.md)")
        errors = check_docs(self.root)
        self.assertTrue(any(e.startswith("invalid.md:") for e in errors))
        self.assertIn("links.md:1: invalid URL https://[invalid", errors)
        self.assertIn("links.md:2: broken or untracked link absent.md", errors)

    def test_archive_does_not_read_symlinked_markdown(self):
        self.write("claudecode_src/local.md", "[ignore](missing.md)")
        try:
            (self.root / "alias.md").symlink_to(self.root / "claudecode_src/local.md")
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        self.write("notes.md", "[alias](alias.md)")
        self.assertEqual(check_docs(self.root), ["notes.md:1: broken or untracked link alias.md"])

    def test_bilingual_pairs_both_directions(self):
        self.write("docs/layers/one.md")
        self.write("docs/two.en.md")
        self.write("docs/superpowers/specs/three.md", "[bad](missing.md)")
        self.assertEqual(
            check_docs(self.root),
            [
                "docs/layers/one.md: missing bilingual counterpart docs/layers/one.en.md",
                "docs/two.en.md: missing bilingual counterpart docs/two.md",
                "docs/superpowers/specs/three.md:1: broken or untracked link missing.md",
            ],
        )

    def test_example_reference_parity(self):
        self.write("docs/bridge.md", "`l10_lesson.py`")
        self.write("docs/bridge.en.md")
        self.assertEqual(
            check_docs(self.root),
            ["docs/bridge.en.md and docs/bridge.md: example references differ: l10_lesson.py"],
        )

    def test_stale_counts_with_complete_example_lists(self):
        for readme, claim in [
            ("README.MD", "9 个可运行 Python 示例"),
            ("README_EN.MD", "9 runnable Python examples"),
        ]:
            with (self.root / readme).open("a", encoding="utf-8") as file:
                file.write("\n" + claim)
        self.assertEqual(
            check_docs(self.root),
            [
                "README.MD: claims 9 examples, found 10",
                "README_EN.MD: claims 9 examples, found 10",
            ],
        )

    def test_counts_in_guides_and_faqs_exclude_archives(self):
        guides = ["CLAUDE.md", "agent.md", "docs/faq.en.md", "docs/faq.md"]
        for path in guides:
            self.write(path, "9 个可运行的 Python 示例" if path == "agent.md" else "9 examples")
        self.write("docs/superpowers/plan.md", "9 examples")
        self.assertEqual(check_docs(self.root), [f"{path}: claims 9 examples, found 10" for path in guides])

    def test_smoke_snapshot_skips_local_checkouts_and_environments(self):
        for folder in ("claudecode_src", ".venv", ".git"):
            self.write(f"{folder}/nested/file")
        self.write("untracked.txt")
        with patch.object(smoke_examples, "ROOT", self.root):
            files = smoke_examples.snapshot()
        self.assertIn(Path("untracked.txt"), files)
        self.assertFalse(any(path.parts[0] in {"claudecode_src", ".venv", ".git"} for path in files))

    def test_smoke_failures_include_missing_milestones_and_tree_changes(self):
        def run(*args, **kwargs):
            self.write("new.txt")
            return Mock(returncode=0, stdout="started", stderr="")

        with (
            patch.object(smoke_examples, "ROOT", self.root),
            patch.object(smoke_examples, "CASES", [("lesson", [], "done")]),
            patch("subprocess.run", side_effect=run),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(smoke_examples.main(), 1)
        self.assertIn("FAIL lesson", output.getvalue())
        self.assertIn("FAIL working tree changed", output.getvalue())

    def test_mermaid(self):
        self.write("diagram.md", '~~~mermaid\n%% comment\nflowchart LR\nA["("] --> B\n~~~')
        self.assertEqual(check_docs(self.root), [])
        for body, error in [
            ("graph TD\nA[“curly”]", "curly quote"),
            ("graph TD\nA[‘curly’]", "curly quote"),
            ("flowchartBroken TD", "invalid Mermaid header"),
            ("", "invalid Mermaid header"),
            ("graph TD\nA[(])", "unbalanced Mermaid brackets"),
            ('graph TD\nA["open]', "unbalanced Mermaid quotes"),
        ]:
            with self.subTest(body=body):
                self.write("diagram.md", f"```mermaid\n{body}\n```")
                self.assertIn(error, "\n".join(check_docs(self.root)))
        self.write("diagram.md", "```mermaid\nsequenceDiagram")
        self.assertEqual(check_docs(self.root), ["diagram.md:1: unclosed Mermaid fence"])

    def test_both_readmes_must_cover_every_lesson(self):
        for readme in ("README.MD", "README_EN.MD"):
            self.write(readme, "\n".join(f"[lesson](examples/l{i}_lesson.py)" for i in range(1, 10)))
        self.assertEqual(
            check_docs(self.root),
            [
                "README.MD: missing example l10_lesson.py",
                "README_EN.MD: missing example l10_lesson.py",
            ],
        )

    def test_only_used_reference_definitions_cover_lessons(self):
        lessons = [f"[lesson](examples/l{i}_lesson.py)" for i in range(1, 7)]
        self.write(
            "README_EN.MD",
            "\n".join(lessons) + """
[Seven][lesson 7] [Eight][] [Nine]
`[Ten][unused]` [unused](examples/l1_lesson.py)

[Lesson  7]: examples/l7_lesson.py
[eight]: examples/l8_lesson.py
[nine]: examples/l9_lesson.py
[unused]: examples/l10_lesson.py
[broken]: examples/missing.py
""",
        )
        self.assertEqual(
            check_docs(self.root),
            [
                "README_EN.MD:14: broken or untracked link examples/missing.py",
                "README_EN.MD: missing example l10_lesson.py",
            ],
        )

    def test_matching_bridges_can_both_lack_a_lesson_link(self):
        for bridge in self.bridges:
            path = self.root / bridge
            text = path.read_text(encoding="utf-8")
            self.write(bridge, text.replace("(../examples/l10_lesson.py)", "(../examples/l1_lesson.py)"))
        self.assertEqual(
            check_docs(self.root),
            [f"{bridge}: missing example l10_lesson.py" for bridge in self.bridges],
        )

    def test_missing_bridge_pair(self):
        for bridge in self.bridges:
            (self.root / bridge).unlink()
        self.assertEqual(check_docs(self.root), [f"missing {bridge}" for bridge in self.bridges])
