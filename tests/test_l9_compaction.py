"""Offline regression for compact_messages in examples/l9_context_mgmt.py.

Run: python -m unittest discover -s tests
"""

import unittest

from examples.l9_context_mgmt import compact_messages, estimate_tokens


def conversation(count: int, size: int) -> list:
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"{i:02d}" + "x" * (size - 2)}
        for i in range(count)
    ]


class CompactionNeverGrowsTest(unittest.TestCase):
    def test_short_histories_are_left_unchanged(self):
        for count, size in ((0, 0), (4, 100), (6, 4)):
            with self.subTest(count=count, size=size):
                messages = conversation(count, size)
                original = [dict(m) for m in messages]
                compacted, _ = compact_messages(messages)
                self.assertEqual(compacted, original)
                self.assertEqual(messages, original)

    def test_long_history_shrinks_and_summarizes_only_older_messages(self):
        system = {"role": "system", "content": "system prompt"}
        messages = [system] + conversation(10, 500)
        compacted, summary = compact_messages(messages)

        self.assertLess(estimate_tokens(compacted), estimate_tokens(messages))
        self.assertIs(compacted[0], system)
        self.assertEqual(compacted[-4:], messages[-4:])
        self.assertIn("共 6 条消息（3 条用户输入", summary)
        for recent in ("06", "08"):
            self.assertNotIn(f"- {recent}", summary)


if __name__ == "__main__":
    unittest.main()
