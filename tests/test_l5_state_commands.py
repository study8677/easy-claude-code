import io
import runpy
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples.l5_state_commands import AppState, AppStateStore, handle_input


class SlashCommandTests(unittest.TestCase):
    def test_empty_commands_offer_help_without_changing_state(self):
        state = AppState(cost_usd=0.25)
        store = AppStateStore(state)
        for text in ("/", "/  "):
            with self.subTest(text=text):
                self.assertIn("/help", handle_input(text, store))
                self.assertIs(store.get(), state)

    def test_session_continues_after_empty_commands(self):
        script = Path(__file__).resolve().parents[1] / "examples" / "l5_state_commands.py"
        commands = ["/", "/  ", "/help", "/model demo", "/unknown", "exit"]
        output = io.StringIO()
        with patch("builtins.input", side_effect=commands), redirect_stdout(output):
            session = runpy.run_path(str(script), run_name="__main__")

        state = session["store"].get()
        self.assertEqual(state.messages, ())
        self.assertEqual(state.cost_usd, 0.0)
        self.assertEqual(state.model, "demo")
        self.assertIn("可用命令：", output.getvalue())
        self.assertIn("未知命令: /unknown", output.getvalue())
