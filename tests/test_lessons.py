import io
import os
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from examples import _terminal
from examples import l1_startup as startup
from examples import l4_ui_ink as ui
from examples import l5_state_commands as state
from examples import l6_advanced as advanced
from examples import l9_context_mgmt as context

ROOT = Path(__file__).resolve().parents[1]


class StartupTests(unittest.TestCase):
    def test_config_defaults_and_utf8(self):
        with TemporaryDirectory(dir=ROOT) as folder, redirect_stderr(io.StringIO()):
            path = Path(folder) / "config.json"
            defaults = startup.load_config(path)
            self.assertEqual(startup.load_config(Path(folder)), defaults)
            for data in (b"[]", b"{", b"\xff", b'{"model": 1, "cwd": null}'):
                path.write_bytes(data)
                self.assertEqual(startup.load_config(path), defaults)
            path.write_text('{"model":"模型"}', encoding="utf-8")
            self.assertEqual(startup.load_config(path), {**defaults, "model": "模型"})

    def test_setup_validation_and_environment(self):
        with redirect_stdout(io.StringIO()):
            before = os.environ.copy()
            with self.assertRaises(ValueError):
                startup.setup({"cwd": __file__})
            self.assertNotEqual(startup.setup({"cwd": ROOT}), startup.setup({"cwd": ROOT}))
            self.assertEqual(os.environ.copy(), before)
            self.assertEqual(startup.run_non_interactive("demo"), 0)

    def test_cli_routing(self):
        with (
            patch.object(
                startup,
                "load_config",
                return_value={"cwd": ROOT, "permission_mode": "default", "model": "test"},
            ),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()),
        ):
            startup.main(["--print", "hello", "world"])
            self.assertIn("[checkpoint] main_entry", out.getvalue())
            self.assertIn("hello world", out.getvalue())
            with patch.object(startup, "run_interactive_repl") as repl:
                startup.main(["how", "to", "serve"])
                repl.assert_called_once_with("how to serve")
            with patch.object(startup, "run_server_mode") as serve:
                startup.main(["serve", "--port", "1234"])
                serve.assert_called_once_with(1234)
            for argv, code in [(["--print"], 2), (["--help"], 0), (["serve", "--port", "0"], 2)]:
                with redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as error:
                    startup.main(argv)
                self.assertEqual(error.exception.code, code)
                self.assertNotIn("[checkpoint]", output.getvalue())


class UITests(unittest.TestCase):
    def test_configure_output_handles_both_streams(self):
        with redirect_stdout(Mock()) as stdout, redirect_stderr(Mock()) as stderr:
            _terminal.configure_output()
        for stream in (stdout, stderr):
            stream.reconfigure.assert_called_once_with(errors="backslashreplace")

    def test_message_previews_mark_truncation_for_each_role(self):
        for role in ('user', 'assistant', 'tool'):
            for length in (79, 80, 81):
                view = ui.UIState(messages=[{'role': role, 'content': 'x' * length}])
                rendered = ui.format_ui(view)
                preview = 'x' * length if length <= 80 else 'x' * 79 + '…'
                self.assertIn(preview, rendered)

    def test_format_and_invalid_update(self):
        view = ui.UIState(status="thinking")
        expected = ui.format_ui(view)
        stream = io.StringIO()
        ui.render(view, stream)
        self.assertEqual(stream.getvalue(), expected)
        self.assertNotIn("\033", expected)
        with self.assertRaises(ValueError):
            ui.update(view, status="done", bogus=True)
        self.assertEqual(view.status, "thinking")

    def test_spinner_serializes_updates_and_joins_on_error(self):
        view = ui.UIState()
        started = threading.Event()
        frames = []

        class Output(io.StringIO):
            def write(self, text):
                frames.append(text)
                if threading.current_thread() is not threading.main_thread():
                    started.set()
                return super().write(text)

        before = set(threading.enumerate())
        with redirect_stdout(Output()), self.assertRaises(KeyboardInterrupt), ui.spinner(view):
            self.assertTrue(started.wait(2))
            for i in range(30):
                ui.update(view, active_tool=f"tool-{i}", cost_usd=i)
            raise KeyboardInterrupt
        self.assertFalse(set(threading.enumerate()) - before)
        self.assertGreater(view.spinner_frame, 0)
        self.assertTrue(all(frame.count("Layer 4") == 1 for frame in frames))
        self.assertIn("tool-29", frames[-1])
        self.assertIn("$29.0000", frames[-1])


class StoreTests(unittest.TestCase):
    def test_slash_clear_compact_undo(self):
        change = Mock()
        store = state.AppStateStore(state.AppState(cost_usd=3.5), change)
        for text in ["/", "/    ", "  /\t"]:
            self.assertIn("/help", state.handle_input(text, store))
        state.handle_input("/compact", store)
        store.set(replace)
        change.assert_not_called()
        state.handle_input("hello", store)
        state.handle_input("/model demo", store)
        previous = store.get()
        state.handle_input("/clear", store)
        cleared = store.get()
        self.assertEqual(cleared, replace(previous, messages=()))
        self.assertTrue(store.undo())
        change.assert_called_with(cleared, previous)
        self.assertEqual(store.get(), previous)

    def test_empty_compact_preserves_undo_after_clear(self):
        initial = state.AppState(cost_usd=3.5, model="demo")
        change = Mock()
        store = state.AppStateStore(initial, change)

        def check_empty_compact():
            for _ in range(2):
                reply = state.handle_input("/compact", store)
                self.assertIn("没有需要压缩", reply)
                self.assertEqual(store.get(), initial)
                change.assert_not_called()

        check_empty_compact()
        self.assertFalse(store.undo())

        state.handle_input("hello", store)
        before_clear = store.get()
        state.handle_input("/clear", store)
        change.reset_mock()
        check_empty_compact()
        self.assertTrue(store.undo())
        self.assertEqual(store.get(), before_clear)
        change.assert_called_once_with(initial, before_clear)

    def test_nonempty_compact_replaces_history_with_undoable_summary(self):
        change = Mock()
        store = state.AppStateStore(state.AppState(cost_usd=3.5), change)
        state.handle_input("hello", store)
        state.add_message(store, "assistant", "hi")
        before = store.get()
        change.reset_mock()

        state.handle_input("/compact", store)
        summary = ({"role": "system", "content": "[已压缩 2 条历史消息]"},)
        compacted = replace(before, messages=summary)
        self.assertEqual(store.get(), compacted)
        change.assert_called_once_with(before, compacted)
        self.assertTrue(store.undo())
        self.assertEqual(store.get(), before)

    def test_repeated_compact_preserves_summary_and_only_undo_step(self):
        change = Mock()
        store = state.AppStateStore(state.AppState(cost_usd=3.5), change, max_history=1)
        state.handle_input("hello", store)
        state.add_message(store, "assistant", "hi")
        original = store.get()
        change.reset_mock()

        self.assertEqual(state.handle_input("/compact", store), "已将 2 条消息压缩为摘要")
        compacted = replace(original, messages=({"role": "system", "content": "[已压缩 2 条历史消息]"},))
        self.assertEqual(store.get(), compacted)
        change.assert_called_once_with(original, compacted)

        change.reset_mock()
        reply = state.handle_input("/compact", store)
        self.assertEqual(store.get(), compacted)
        change.assert_not_called()
        self.assertEqual(reply, "历史已压缩为摘要")

        self.assertTrue(store.undo())
        self.assertEqual(store.get(), original)
        change.assert_called_once_with(compacted, original)
        self.assertFalse(store.undo())

    def test_compact_does_not_mistake_user_text_or_other_system_messages_for_summary(self):
        for role, content in (
            ("user", "ordinary message"),
            ("user", "[已压缩 2 条历史消息]"),
            ("system", "[已压缩 2 条历史消息] extra"),
        ):
            with self.subTest(role=role, content=content):
                change = Mock()
                original = state.AppState(messages=({"role": role, "content": content},))
                store = state.AppStateStore(original, change, max_history=1)

                self.assertEqual(state.handle_input("/compact", store), "已将 1 条消息压缩为摘要")
                compacted = replace(original, messages=({"role": "system", "content": "[已压缩 1 条历史消息]"},))
                self.assertEqual(store.get(), compacted)
                change.assert_called_once_with(original, compacted)
                self.assertTrue(store.undo())
                self.assertEqual(store.get(), original)

    def test_model_selection_avoids_redundant_undo_entries(self):
        change = Mock()
        state_a = state.AppState(model="model-a")
        state_b = replace(state_a, model="model-b")
        store = state.AppStateStore(state_a, change)

        self.assertEqual(state.cmd_model(store, "model-a"), "已切换到: model-a")
        self.assertEqual(state.handle_input("/model model-a", store), "已切换到: model-a")
        for blank in ("", "   ", "\t\n"):
            self.assertEqual(state.cmd_model(store, blank), "当前模型: model-a")
        self.assertEqual(state.handle_input("/model   ", store), "当前模型: model-a")
        change.assert_not_called()
        self.assertFalse(store.undo())

        self.assertEqual(state.cmd_model(store, "  model-b  "), "已切换到: model-b")
        self.assertEqual(store.get(), state_b)
        change.assert_called_once_with(state_a, state_b)

        self.assertEqual(state.cmd_model(store, "model-b"), "已切换到: model-b")
        self.assertEqual(state.handle_input("/model   model-b  ", store), "已切换到: model-b")
        self.assertEqual(change.call_count, 1)
        self.assertEqual(store.get(), state_b)

        self.assertTrue(store.undo())
        self.assertEqual(store.get(), state_a)
        self.assertEqual(change.call_count, 2)
        change.assert_called_with(state_b, state_a)
        self.assertFalse(store.undo())
        self.assertEqual(store.get(), state_a)
        self.assertEqual(change.call_count, 2)

    def test_bounded_undo_history(self):
        a, b, c, d = [state.AppState(model=name) for name in "ABCD"]
        for capacity, restored in [(0, []), (1, [c]), (2, [c, b])]:
            with self.subTest(max_history=capacity):
                changes = []
                store = state.AppStateStore(
                    a,
                    on_change=lambda old, new, log=changes: log.append((old, new)),
                    max_history=capacity,
                )
                for snapshot in (b, c, d):
                    store.set(lambda _, new=snapshot: new)
                self.assertEqual(store.get(), d)
                expected = [(a, b), (b, c), (c, d)]
                self.assertEqual(changes, expected)

                current = d
                for previous in restored:
                    self.assertTrue(store.undo())
                    self.assertEqual(store.get(), previous)
                    expected.append((current, previous))
                    self.assertEqual(changes, expected)
                    current = previous

                self.assertFalse(store.undo())
                self.assertEqual(store.get(), current)
                self.assertEqual(changes, expected)

    def test_nested_data_cannot_mutate_snapshots(self):
        store = state.AppStateStore(state.AppState(), max_history=1)
        state.add_tool_result(store, "id", "original")
        store.get().messages[0]["content"][0]["content"] = "modified"
        state.add_message(store, "assistant", "done")
        self.assertTrue(store.undo())
        self.assertEqual(store.get().messages[0]["content"][0]["content"], "original")
        self.assertFalse(store.undo())

    def test_failed_updater_preserves_last_successful_undo(self):
        def snapshot(value):
            return state.AppState(messages=({"role": "tool", "content": [{"content": value}]},))

        def content(value):
            return value.messages[0]["content"][0]["content"]

        observed = []

        def callback(old, new):
            observed.append((content(old), content(new)))

        store = state.AppStateStore(snapshot("A"), on_change=callback, max_history=1)
        store.set(lambda _: snapshot("B"))
        self.assertEqual(content(store.get()), "B")
        self.assertEqual(observed, [("A", "B")])

        class UpdaterFailure(Exception):
            pass

        def failing_updater(current):
            current.messages[0]["content"][0]["content"] = "mutated"
            raise UpdaterFailure("updater failed")

        with self.assertRaises(UpdaterFailure):
            store.set(failing_updater)

        # The failed updater mutated its snapshot but never committed or notified.
        self.assertEqual(content(store.get()), "B")
        self.assertEqual(observed, [("A", "B")])
        self.assertTrue(store.undo())
        self.assertEqual(content(store.get()), "A")
        self.assertFalse(store.undo())

    def test_change_callback_cannot_mutate_nested_old_or_new_state(self):
        for argument in ("old", "new"):
            with self.subTest(argument=argument):
                observed = []

                def snapshot(value):
                    return state.AppState(messages=({"role": "tool", "content": [{"content": value}]},))

                def content(value):
                    return value.messages[0]["content"][0]["content"]

                def callback(old, new, log=observed, mutate=argument):
                    log.append((content(old), content(new)))
                    target = old if mutate == "old" else new
                    target.messages[0]["content"][0]["content"] = "callback mutation"

                initial, updated = snapshot("before"), snapshot("after")
                store = state.AppStateStore(initial, on_change=callback)
                store.set(lambda _, new=updated: new)
                self.assertEqual(observed, [("before", "after")])
                self.assertEqual(content(store.get()), "after")
                self.assertTrue(store.undo())
                self.assertEqual(observed, [("before", "after"), ("after", "before")])
                self.assertEqual(content(store.get()), "before")
                self.assertEqual(content(initial), "before")
                self.assertEqual(content(updated), "after")

    def test_atomic_updates(self):
        store = state.AppStateStore(state.AppState())

        def charge():
            for _ in range(50):
                store.set(lambda s: replace(s, cost_usd=s.cost_usd + 1))

        threads = [threading.Thread(target=charge) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(store.get().cost_usd, 200)


class AdvancedTests(unittest.TestCase):
    def test_yaml_subset(self):
        skill = advanced.parse_skill(advanced.SKILL_EXAMPLE)
        self.assertEqual(skill.allowed_tools, ["bash"])
        for tools in ("['read-file', bash]", "\n  - 'read-file'\n  - bash"):
            text = f"---\nname: 'demo'\ndescription: \"a --- b\"\nallowed_tools: {tools}\n---\nbody\n---"
            skill = advanced.parse_skill(text)
            self.assertEqual(skill.allowed_tools, ["read-file", "bash"])
            self.assertEqual(
                (skill.name, skill.description, skill.prompt_template), ("demo", "a --- b", "body\n---")
            )
        self.assertIsNone(advanced.parse_skill("---\nname: x"))

    def test_skill_directory(self):
        with TemporaryDirectory(dir=ROOT) as folder:
            path = Path(folder)
            (path / "a.md").write_text(advanced.SKILL_EXAMPLE, encoding="utf-8")
            (path / "b.md").write_text(advanced.SKILL_EXAMPLE + "duplicate", encoding="utf-8")
            (path / "c.md").write_bytes(b"\xff")
            with self.assertWarns(UserWarning):
                skills = advanced.load_skills_dir(path)
            self.assertEqual(skills, {"run-tests": advanced.parse_skill(advanced.SKILL_EXAMPLE)})

    def test_skills_stay_inside_the_selected_directory(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder) / "skills"
            directory.mkdir()
            outside = directory.parent / "other.md"
            outside.write_text(advanced.SKILL_EXAMPLE, encoding="utf-8")
            try:
                (directory / "link.md").symlink_to(outside)
            except OSError as exc:
                self.skipTest(f"Symlinks unavailable: {exc}")
            with self.assertWarns(UserWarning):
                self.assertEqual(advanced.load_skills_dir(directory), {})

    def test_price_and_counts(self):
        tracker = advanced.CostTracker()
        for counts in [(-1, 1), (1, -1), (True, 0), (0.1, 0)]:
            with self.assertRaises(ValueError):
                tracker.record(*counts)
        tracker.record(1_000_000, 0)
        self.assertAlmostEqual(tracker.total_cost_usd(), 0.14)
        self.assertEqual(tracker.call_count, 1)
        with self.assertRaises(KeyError):
            advanced.CostTracker("unknown").total_cost_usd()

    def test_coordinator_reports_all_tasks(self):
        agent = advanced.CoordinatorAgent()
        with redirect_stdout(io.StringIO()):
            tasks = [agent.spawn_worker("task", []) for _ in range(3)]
            agent.run_worker(tasks[0], "success")
            agent.run_worker(tasks[1], None)
        report = agent.collect_results()
        for expected in ["success", "error", "pending"]:
            self.assertIn(expected, report)


class ContextTests(unittest.TestCase):
    def test_status_bar_encoding(self):
        manager = context.ContextWindowManager()
        for encoding, empty in [("UTF-8", "░"), ("utf8", "░"), ("UTF_8", "░"), ("ascii", "-"), (None, "-")]:
            with self.subTest(encoding=encoding), redirect_stdout(Mock(encoding=encoding)):
                self.assertIn(empty * 30, manager.status([], no_color=True))

    def test_compact_status_matches_exact_threshold_when_percent_rounds(self):
        manager = context.ContextWindowManager()
        self.assertEqual(manager.usable, 56_000)
        for used, due in [(47_488, False), (47_599, False), (47_600, True), (47_601, True)]:
            with self.subTest(used=used), patch.object(context, "estimate_tokens", return_value=used):
                self.assertEqual(manager.should_compact([]), due)
                line = manager.status([], no_color=True)
                self.assertIn("85%", line)
                self.assertTrue(line.endswith("compact due" if due else "below compact threshold"))
                self.assertNotIn("\033", line)

    def test_short_histories_never_grow(self):
        history = [{"role": role, "content": "x"} for role in ["user", "assistant"] * 3]
        for length in range(7):
            self.assertEqual(context.compact_messages(history[:length])[0], history[:length])

    def test_compaction_preserves_multi_call_turn(self):
        system = {"role": "system", "content": "keep"}
        old = [{"role": role, "content": "old"} for role in ["user", "assistant"] * 4]
        recent = [
            {"role": "user", "content": "latest"},
            {"role": "assistant", "tool_calls": [{"id": "1"}, {"id": "2"}]},
            {"role": "tool", "tool_call_id": "1"},
            {"role": "tool", "tool_call_id": "2"},
            {"role": "assistant", "content": "done"},
            {"role": "user", "content": "follow-up"},
        ]
        result, summary = context.compact_messages([system, *old, *recent])
        self.assertEqual(result[0], system)
        self.assertEqual(result[3:], recent)
        self.assertNotIn("latest", summary)

    def test_estimates_and_threshold(self):
        self.assertGreaterEqual(context.estimate_tokens([{"content": "中" * 10}]), 10)
        self.assertGreater(context.estimate_tokens([{"content": None, "tool_calls": [{"id": "1"}]}]), 0)
        mgr = context.ContextWindowManager()
        mgr.usable = 100
        self.assertTrue(mgr.should_compact([{"content": "x" * 340}]))
        line = mgr.status([{"content": "x" * 900}], no_color=True)
        self.assertEqual(len(line.split("[")[1].split("]")[0]), 30)
        self.assertNotIn("\033", line)


class L5RestoredHistoryLogTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def callback(old, new):
            self.calls.append((old, new))
            state.on_change(old, new)

        self.store = state.AppStateStore(state.AppState(cost_usd=0.01), on_change=callback)
        state.add_message(self.store, "user", "fictional question")
        state.add_message(self.store, "assistant", "fictional reply")
        self.original = self.store.get()

    def captured(self, action):
        out = io.StringIO()
        with redirect_stdout(out):
            action()
        return out.getvalue().splitlines()

    def test_undo_clear_and_compact_logs_restored_counts(self):
        for command, before, after in [
            (state.cmd_clear, "0", "0 → 2"),
            (state.cmd_compact, "1", "1 → 2"),
        ]:
            with self.subTest(command=command.__name__):
                calls = len(self.calls)
                changed = self.captured(lambda command=command: command(self.store, ""))
                self.assertEqual(changed, [f"  [state] 消息数: 2 → {before}"])
                restored = self.captured(self.store.undo)
                self.assertEqual(restored, [f"  [state] 消息数: {after}"])
                self.assertEqual(self.store.get(), self.original)
                self.assertEqual(self.store.get().cost_usd, 0.01)
                self.assertEqual(len(self.calls), calls + 2)

    def test_single_append_keeps_preview(self):
        text = "中😀" * 30
        preview = f"  [state] +消息 [assistant]: {text[:50]}"
        self.assertEqual(
            self.captured(lambda: state.add_message(self.store, "assistant", text)),
            [preview],
        )
        empty = state.AppStateStore(state.AppState(), on_change=state.on_change)
        self.assertEqual(
            self.captured(lambda: state.add_message(empty, "user", None)),
            ["  [state] +消息 [user]: None"],
        )

    def test_other_increases_log_counts(self):
        messages = self.original.messages
        extra = {"role": "user", "content": "another fictional message"}
        batch = self.captured(lambda: self.store.set(
            lambda s: replace(s, messages=messages + (extra, extra))
        ))
        self.assertEqual(batch, ["  [state] 消息数: 2 → 4"])
        lines = self.captured(lambda: state.on_change(
            self.original,
            replace(self.original, messages=(extra, messages[0], messages[1])),
        ))
        self.assertEqual(lines, ["  [state] 消息数: 2 → 3"])

    def test_unchanged_messages_preserve_other_logs(self):
        self.assertEqual(self.captured(lambda: self.store.set(lambda s: s)), [])
        lines = self.captured(lambda: self.store.set(
            lambda s: replace(s, cost_usd=0.02, model="fictional-model")
        ))
        self.assertEqual(lines, [
            "  [state] 模型切换: deepseek-chat → fictional-model",
            "  [state] 费用更新: $0.0200",
        ])
