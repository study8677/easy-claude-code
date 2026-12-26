"""Offline regression for examples/l9_context_mgmt.py (no API key needed).

Run: python -m unittest discover -s tests
"""

import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "examples"))

import l9_context_mgmt as l9  # noqa: E402


class GrowthDemoReachesThreshold(unittest.TestCase):
    def test_config_unchanged(self):
        mgr = l9.ContextWindowManager(model="deepseek-chat")
        self.assertEqual(mgr.window_size, 64_000)
        self.assertEqual(l9.OUTPUT_RESERVE, 8_000)
        self.assertEqual(l9.COMPACT_THRESHOLD, 0.85)

    def test_default_demo_prints_compaction_event(self):
        mgr = l9.ContextWindowManager(model="deepseek-chat")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            l9.run_growth_demo(mgr)
        text = out.getvalue()
        self.assertEqual(text.count("触发 Auto-Compact"), 1)
        self.assertIn("压缩：", text)
        self.assertIn("估算用量：", text)


if __name__ == "__main__":
    unittest.main()
