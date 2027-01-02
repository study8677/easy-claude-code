"""Check local Markdown links, bilingual docs, examples and Mermaid fences offline."""

import html
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
READMES = ("README.MD", "README_EN.MD")
EXAMPLE_INDEXES = (*READMES, "docs/example-source-bridge.md", "docs/example-source-bridge.en.md")
LESSON = re.compile(r"\bl\d+_\w+\.py\b")
EXAMPLE_COUNT = re.compile(
    r"\b(\d+)\s+(?:(?:runnable|Python)\s+)*examples\b|"
    r"(\d+)\s*个\s*(?:可运行的?\s*)?(?:Python\s*)?(?:示例|examples)",
    re.IGNORECASE,
)
HEADERS = {
    "flowchart",
    "graph",
    "sequenceDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "classDiagram",
    "erDiagram",
    "gantt",
    "pie",
    "mindmap",
    "timeline",
}
FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*(\S*)")
INLINE_CODE = re.compile(r"(`+).*?\1")
DEFINITION = re.compile(r"^\s*\[([^\]]+)\]:\s*(<[^>]*>|\S+)")
# Full, collapsed and shortcut references. Consume inline links and images
# too, so their display text cannot accidentally use a shortcut definition.
REFERENCE = re.compile(r"(?<!\\)(!?)\[([^\[\]]*)\](?:\[([^\[\]]*)\]|(\([^)]*\)))?")
# Inline links (including images) and HTML links.
LINK = re.compile(
    r"(?<!\\)\]\(\s*(<[^>]*>|(?:[^()\s]|\([^()]*\))+)"
    r"""|<(?:a|img)\s+[^>]*?\b(?:href|src)=["']([^"']+)["']""",
    re.IGNORECASE,
)
ANCHOR = re.compile(r"""<a\s+[^>]*?\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def repo_files(root: Path) -> tuple[set[str], set[str]]:
    """Scan new docs too, but only allow links to files in the Git index."""
    root = root.resolve()

    def regular_file(path: Path) -> bool:
        # Don't read through symlinks, including a replaced parent directory.
        try:
            return not path.is_symlink() and path.resolve(strict=True) == path and path.is_file()
        except (OSError, RuntimeError):
            return False

    git = shutil.which("git")
    if git and (root / ".git").exists():

        def paths(*args):
            data = subprocess.check_output(  # noqa: S603 - fixed Git arguments
                [git, "ls-files", "-z", *args], cwd=root
            )
            return {p for p in os.fsdecode(data).split("\0") if p and regular_file(root / p)}

        tracked = paths("--cached")
        return tracked, tracked | paths("--others", "--exclude-standard")

    # Source archives and test fixtures have no Git metadata.
    files = set()
    for directory, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {".git", "claudecode_src", ".venv", "node_modules"}]
        for name in names:
            path = Path(directory) / name
            if regular_file(path):
                files.add(path.relative_to(root).as_posix())
    return files, files


def mermaid_errors(body: list[str]) -> list[str]:
    problems = []
    lines = [s.strip() for s in body if s.strip() and not s.lstrip().startswith("%%")]
    if not lines or lines[0].split()[0].rstrip(";") not in HEADERS:
        problems.append("invalid Mermaid header")
    if re.search("[“”‘’]", "\n".join(body)):
        problems.append("curly quote in Mermaid")
    stack = []
    pairs = {"]": "[", ")": "(", "}": "{"}
    for line in lines:
        # Quoted labels may contain literal delimiters.
        plain = re.sub(r'"(?:\\.|[^"\\])*"', "", line)
        if '"' in plain:
            problems.append("unbalanced Mermaid quotes")
            break
        for char in plain:
            if char in "[({":
                stack.append(char)
            elif char in pairs and (not stack or stack.pop() != pairs[char]):
                return [*problems, "unbalanced Mermaid brackets"]
    if stack:
        problems.append("unbalanced Mermaid brackets")
    return problems


def prose_lines(path: str, text: str, errors: list[str]):
    """Yield numbered lines outside code fences, inspecting Mermaid as we go."""
    unquoted = (re.sub(r"^(?: {0,3}> ?)+", "", line) for line in text.splitlines())
    lines = enumerate(unquoted, 1)
    for number, line in lines:
        match = FENCE.match(line)
        if not match:
            yield number, line
            continue
        fence, language = match.groups()
        mermaid = language.lower() == "mermaid"
        body = []
        for _, content in lines:
            stripped = content.strip()
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                break
            if mermaid:
                body.append(content)
        else:
            if mermaid:
                errors.append(f"{path}:{number}: unclosed Mermaid fence")
            continue
        if mermaid:
            errors.extend(f"{path}:{number}: {problem}" for problem in mermaid_errors(body))


def slugify(heading: str) -> str:
    """Approximate GitHub heading IDs, preserving Unicode words and repeated spaces."""
    heading = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", heading)
    heading = re.sub(r"<[^>]+>|\s+#+\s*$", "", heading)
    heading = html.unescape(heading).strip().lower()
    return re.sub(r"[^\w -]", "", heading).replace(" ", "-")


def reference_label(label: str) -> str:
    return " ".join(label.split()).casefold()


def parse_doc(path: str, text: str, errors: list[str]):
    anchors = set()
    links = []
    definitions = {}
    used = set()
    previous = ""
    for number, line in prose_lines(path, text, errors):
        visible = INLINE_CODE.sub("", line)
        anchors.update(ANCHOR.findall(visible))
        if match := re.match(r"^ {0,3}#{1,6}\s+(.+)", line):
            heading = match[1]
        elif previous and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line):
            heading = previous
        else:
            heading = ""
        if heading:
            base = slugify(heading)
            slug = base
            suffix = 0
            while slug in anchors:
                suffix += 1
                slug = f"{base}-{suffix}"
            anchors.add(slug)
        if definition := DEFINITION.match(visible):
            label = reference_label(definition[1])
            definitions.setdefault(label, number)  # The first definition wins.
            links.append((number, html.unescape(definition[2].strip("<>")), label))
        else:
            for link in LINK.finditer(visible):
                dest = next(value for value in link.groups() if value is not None)
                links.append((number, html.unescape(dest.strip("<>")), None))
            for image, caption, label, inline in REFERENCE.findall(visible):
                if not image and not inline:
                    used.add(reference_label(label or caption))
        previous = line.strip()
    # Validate every destination, even if no visible link uses it.
    return anchors, [
        (number, dest, label is None or (label in used and definitions[label] == number))
        for number, dest, label in links
    ]


def check_examples(
    tracked: set[str], docs: dict[str, str], linked_paths: dict[str, set[str]]
) -> list[str]:
    errors = []
    examples = {
        path.as_posix()
        for path in map(Path, tracked)
        if path.parent == Path("examples") and LESSON.fullmatch(path.name)
    }
    if len(examples) != 10:
        errors.append(f"examples: expected 10 lessons, found {len(examples)}")
    for index in EXAMPLE_INDEXES:
        if index not in docs:
            errors.append(f"missing {index}")
            continue
        for path in sorted(examples - linked_paths[index]):
            errors.append(f"{index}: missing example {Path(path).name}")
    for path, text in docs.items():
        if path not in (*READMES, "CLAUDE.md", "agent.md") and not re.fullmatch(r"docs/faq[^/]*\.md", path):
            continue
        for english, chinese in EXAMPLE_COUNT.findall(text):
            count = int(english or chinese)
            if count != len(examples):
                errors.append(f"{path}: claims {count} examples, found {len(examples)}")
    return errors


def check_docs(root: Path = ROOT) -> list[str]:
    tracked, files = repo_files(root)
    targets = tracked | {parent.as_posix() for p in tracked for parent in Path(p).parents}
    errors = []
    anchors = {}
    links = {}
    docs = {}
    for path in sorted(files):
        if not path.lower().endswith(".md"):
            continue
        try:
            docs[path] = (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            errors.append(f"{path}: cannot read Markdown: {exc}")
    for path, text in docs.items():
        anchors[path], links[path] = parse_doc(path, text, errors)
        if path.startswith("docs/") and not path.startswith("docs/superpowers/"):
            base = path.removesuffix(".md")
            pair = base.removesuffix(".en") + ".md" if base.endswith(".en") else base + ".en.md"
            if pair not in docs:
                errors.append(f"{path}: missing bilingual counterpart {pair}")
            elif path in tracked and pair not in tracked:
                errors.append(f"{path}: untracked bilingual counterpart {pair}")
            elif path.endswith(".en.md"):
                mismatch = set(LESSON.findall(text)) ^ set(LESSON.findall(docs[pair]))
                if mismatch:
                    errors.append(
                        f"{path} and {pair}: example references differ: {', '.join(sorted(mismatch))}"
                    )

    linked_paths = {index: set() for index in EXAMPLE_INDEXES}
    for path, destinations in links.items():
        for number, dest, is_used in destinations:
            try:
                parts = urlsplit(dest)
            except ValueError:
                errors.append(f"{path}:{number}: invalid URL {dest}")
                continue
            if parts.scheme or parts.netloc:
                continue
            target = path
            if parts.path:
                relative = unquote(parts.path)
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative)).lstrip("/")
            if (parts.path and target not in targets) or "claudecode_src" in target.split("/"):
                errors.append(f"{path}:{number}: broken or untracked link {dest}")
            elif parts.fragment and unquote(parts.fragment) not in anchors.get(target, set()):
                errors.append(f"{path}:{number}: broken anchor {dest}")
            elif is_used and path in linked_paths:
                linked_paths[path].add(target)

    errors.extend(check_examples(tracked, docs, linked_paths))
    return errors


def main() -> int:
    errors = check_docs()
    if errors:
        print("\n".join(errors))
        return 1
    print("Documentation checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
