"""Offline regression for AppStateStore.undo in examples/l5_state_commands.py.

Run: python -m unittest discover -s tests
"""

import unittest
from dataclasses import replace

from examples.l5_state_commands import AppState, AppStateStore


class UndoNotificationTest(unittest.TestCase):
    def setUp(self):
        self.initial = AppState(model="a")
        self.changes = []
        self.store = AppStateStore(self.initial, on_change=lambda old, new: self.changes.append((old, new)))

    def test_update_then_undo_notifies_once_each(self):
        self.store.set(lambda s: replace(s, model="b"))
        updated = self.store.get()
        self.assertEqual(self.changes, [(self.initial, updated)])

        self.changes.clear()
        self.assertTrue(self.store.undo())
        self.assertIs(self.store.get(), self.initial)
        self.assertEqual(self.changes, [(updated, self.initial)])

        # undo added no history entry, so there is nothing left to undo
        self.assertFalse(self.store.undo())
        self.assertEqual(len(self.changes), 1)

    def test_undo_without_history_does_not_notify(self):
        self.assertFalse(self.store.undo())
        self.assertIs(self.store.get(), self.initial)
        self.assertEqual(self.changes, [])


if __name__ == "__main__":
    unittest.main()
