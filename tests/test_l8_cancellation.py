"""Run the cancellation documentation with stdlib only; no SDK or model calls."""
import ast
import asyncio
from pathlib import Path
import textwrap
from typing import AsyncGenerator
import unittest


class CancellationExampleTest(unittest.IsolatedAsyncioTestCase):
    async def test_documented_consumer_is_a_coroutine_and_finishes(self):
        source = Path(__file__).parents[1] / "examples/l8_streaming.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        loop = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "query_loop")
        # Compile only the function: module-level SDK/client setup never runs.
        namespace = {"asyncio": asyncio, "AsyncGenerator": AsyncGenerator, "event_error": lambda message, withheld: {"type": "error", "message": message, "withheld": withheld}}
        exec(compile(ast.Module(body=[loop], type_ignores=[]), str(source), "exec"), namespace)
        doc = ast.get_docstring(loop)
        snippet = doc.split("取消用法：", 1)[1].split("\n\nasyncio.create_task", 1)[0]
        # The code block ends before explanatory prose (at the original indentation).
        lines = snippet.splitlines()
        code = []
        for line in lines:
            if line and not line.startswith("    "):
                break
            code.append(line)
        snippet = textwrap.dedent("\n".join(code))
        program = "async def documented_example(messages):\n" + textwrap.indent(snippet, "    ") + "\n    return events, task\n"
        exec(program, namespace)
        events, task = await namespace["documented_example"]([])
        self.assertTrue(task.done())
        self.assertFalse(task.cancelled())
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "error")
        self.assertFalse(events[0]["withheld"])


if __name__ == "__main__":
    unittest.main()
