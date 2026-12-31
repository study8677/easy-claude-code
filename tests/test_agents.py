import asyncio
import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

from examples import _model
from examples import l2_agent_loop as sync
from examples import l8_streaming as streaming

ROOT = Path(__file__).resolve().parents[1]


def response(text=None, calls=(), finish=None):
    message = Obj(content=text, tool_calls=[Mock(model_dump=Mock(return_value=call)) for call in calls])
    return Obj(choices=[Obj(message=message, finish_reason=finish or ("tool_calls" if calls else "stop"))])


def chunk(text=None, calls=(), finish=None):
    delta = Obj(
        content=text,
        tool_calls=[
            Obj(index=index, id=cid, function=Obj(name=name, arguments=args))
            for index, cid, name, args in calls
        ],
    )
    return Obj(choices=[Obj(delta=delta, finish_reason=finish)])


async def chunks(*items):
    for item in items:
        yield item


async def consume(messages, **kwargs):
    return [event async for event in streaming.query_loop(messages, **kwargs)]


class CLITests(unittest.TestCase):
    def run_python(self, *args, stdin=None):
        result = subprocess.run(  # noqa: S603 - fixed local lesson filenames
            [sys.executable, "-B", "-S", *args],
            cwd=ROOT,
            stdin=subprocess.DEVNULL if stdin is None else None,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
            check=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "OPENAI_API_KEY": "", "DEEPSEEK_API_KEY": ""},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr, result.stderr)
        return result.stdout

    def test_imports_silent_without_dependencies(self):
        code = """
import importlib.util, os, sys, threading
from pathlib import Path
before = os.environ.copy()
sys.modules.update(openai=None, dotenv=None)
for path in Path("examples").glob("l*.py"):
    importlib.import_module("examples." + path.stem)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
if os.environ != before or threading.active_count() != 1:
    raise RuntimeError("import side effects")
"""
        self.assertEqual(self.run_python("-c", code), "")

    def test_closed_stdin(self):
        for lesson in [
            "l2_agent_loop",
            "l3_tool_system",
            "l5_state_commands",
            "l7_permissions",
            "l8_streaming",
        ]:
            with self.subTest(lesson=lesson):
                self.assertTrue(self.run_python(f"examples/{lesson}.py").strip())

    def test_missing_stdin_with_redirected_output(self):
        code = """
import runpy, sys
sys.stdin = None
for lesson, args in [
    ("l1_startup", ["--config", "missing.json"]),
    ("l2_agent_loop", ["--mock"]),
    ("l3_tool_system", []),
    ("l5_state_commands", []),
    ("l7_permissions", []),
    ("l8_streaming", ["--mock"]),
]:
    sys.argv = [lesson, *args]
    runpy.run_module("examples." + lesson, run_name="__main__")
print("finished")
"""
        self.assertTrue(self.run_python("-c", code).endswith("finished\n"))

    def test_piped_sessions(self):
        for lesson in ["l2_agent_loop", "l8_streaming"]:
            out = self.run_python(f"examples/{lesson}.py", "--mock", stdin="one\ntwo\nexit\n")
            self.assertEqual(out.count("工具调用:"), 2)
        self.assertEqual(
            self.run_python("examples/l5_state_commands.py", stdin="/\n/   \n").count("可用命令："), 2
        )

    def test_live_requires_sdk_and_mock_ignores_key(self):
        with patch.dict(sys.modules, openai=None), patch.dict(os.environ, OPENAI_API_KEY="demo"):
            with self.assertRaisesRegex(RuntimeError, "pip install openai"):
                sync.query_loop([], dry_run=False)
            with self.assertRaisesRegex(RuntimeError, "--mock"):
                asyncio.run(consume([], dry_run=False))
            with redirect_stdout(io.StringIO()):
                self.assertIn("DRY_RUN", sync.query_loop([], dry_run=True))

    def test_dotenv_is_optional_and_skipped_when_forced_offline(self):
        dotenv = Mock()
        with patch.dict(sys.modules, dotenv=dotenv), patch.object(sys, "argv", ["demo", "--mock"]):
            _model.cli_options()
            dotenv.load_dotenv.assert_not_called()
        with patch.dict(sys.modules, dotenv=dotenv), patch.object(sys, "argv", ["demo"]):
            _model.cli_options()
            dotenv.load_dotenv.assert_called_once_with()

    def test_provider_configuration(self):
        sdk = Mock()
        with (
            patch.dict(sys.modules, openai=sdk),
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "deep"}, clear=True),
        ):
            _model.get_client()
            sdk.OpenAI.assert_called_once_with(api_key="deep", base_url="https://api.deepseek.com/v1")
            for blank in ("", "  "):
                os.environ.update(OPENAI_API_KEY=" other ", OPENAI_BASE_URL=blank)
                _model.get_client()
                sdk.OpenAI.assert_called_with(api_key="other", base_url="https://api.openai.com/v1")
            os.environ.update(OPENAI_API_KEY="other", OPENAI_BASE_URL="https://example.invalid/v1")
            _model.get_client(asynchronous=True)
            sdk.AsyncOpenAI.assert_called_once_with(api_key="other", base_url="https://example.invalid/v1")

    def test_model_name_strips_overrides_and_skips_blank_values(self):
        for key, model, deepseek, expected in [
            ("demo", "", "ignored", "gpt-4o-mini"),
            ("demo", "  ", "", "gpt-4o-mini"),
            ("demo", " custom ", "", "custom"),
            ("", "", "", "deepseek-chat"),
            ("", " ", "  ", "deepseek-chat"),
            ("", " ", " deep ", "deep"),
            ("", " override ", "deep", "override"),
        ]:
            with self.subTest(expected=expected), patch.dict(
                os.environ, OPENAI_API_KEY=key, OPENAI_MODEL=model, DEEPSEEK_MODEL=deepseek
            ):
                self.assertEqual(_model.model_name(), expected)


class SyncTests(unittest.TestCase):
    def test_invalid_reply_never_dispatches_or_changes_history(self):
        call = {"id": "a", "function": {"name": "bash", "arguments": '{"command":"echo hi"}'}}
        client = Mock()
        for reply in [
            response("partial", finish="length"),
            response(calls=[call], finish="length"),
            response(calls=[call], finish="stop"),
            response(finish="tool_calls"),
            response(calls=[call, call]),
            response(calls=[call, {**call, "id": "b", "type": "other"}]),
            response(calls=[{**call, "id": " "}]),
            response(calls=[{**call, "id": str(i)} for i in range(100)]),
        ]:
            with self.subTest(reply=reply), patch.object(sync, "run_bash") as run:
                client.chat.completions.create.return_value = reply
                history = []
                self.assertIn("API Error", sync.query_loop(history, client=client, max_turns=1))
                run.assert_not_called()
                self.assertEqual(history, [])

    def test_interrupted_tool_batch_does_not_leave_unpaired_calls(self):
        client = Mock()
        calls = [{"id": i, "function": {"name": "bash", "arguments": '{"command":"echo hi"}'}} for i in "ab"]
        client.chat.completions.create.return_value = response(calls=calls)
        history = []
        with (
            redirect_stdout(io.StringIO()),
            patch.object(sync, "run_bash", side_effect=["hi", KeyboardInterrupt]),
            self.assertRaises(KeyboardInterrupt),
        ):
            sync.query_loop(history, client=client)
        self.assertEqual(history, [])

    def test_mock_each_query_without_process(self):
        history = []
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sync, "run_bash") as run,
            redirect_stdout(io.StringIO()),
        ):
            for _ in range(2):
                history.append({"role": "user", "content": "go"})
                final = sync.query_loop(history)
                self.assertIn("DRY_RUN", final)
                self.assertEqual(history[-1]["content"], final)
            run.assert_not_called()
            self.assertEqual([m["role"] for m in history], ["user", "assistant", "tool", "assistant"] * 2)
            self.assertIn("Max turns", sync.query_loop([], max_turns=1))

    def test_bad_arguments_are_tool_errors(self):
        client = Mock()
        calls = [
            {"id": str(i), "function": {"name": name, "arguments": raw}}
            for i, (name, raw) in enumerate(
                [
                    ("bash", "{"),
                    ("bash", "[]"),
                    ("bash", '{"command":2}'),
                    ("unknown", '{"command":"echo example"}'),
                ]
            )
        ]
        client.chat.completions.create.side_effect = [response(calls=calls), response("recovered")]
        history = []
        with patch.object(sync, "run_bash") as run, redirect_stdout(io.StringIO()):
            self.assertEqual(sync.query_loop(history, client=client), "recovered")
            run.assert_not_called()
        self.assertEqual(len(history), 6)
        for result in history[1:-1]:
            self.assertTrue(result["content"].startswith("Error"))

    def test_empty_and_failed_api(self):
        client = Mock()
        client.chat.completions.create.side_effect = [Obj(choices=[]), OSError("offline")]
        for _ in range(2):
            self.assertIn("Error", sync.query_loop([], client=client))

    def test_command_gate_and_timeout(self):
        self.assertIn("Python", sync.run_bash("python --version"))
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("test", 1)) as run:
            self.assertIn("Error", sync.run_bash("echo x; other"))
            run.assert_not_called()
            self.assertIn("Error", sync.run_bash("echo x"))
            self.assertFalse(run.call_args.kwargs["shell"])


class StreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_stream_never_dispatches_or_changes_history(self):
        client = Mock()
        call = (0, "a", "bash", '{"command":"echo hi"}')
        for items in [
            [chunk("ok", finish="stop"), chunk("extra")],
            [chunk(finish="tool_calls")],
            [chunk(calls=[call], finish="stop")],
            [chunk(calls=[call, (1, *call[1:])], finish="tool_calls")],
            [chunk(calls=[(0, "a", "bash", " " * 8193)], finish="tool_calls")],
            *(
                [chunk(calls=[(index, *call[1:])], finish="tool_calls")]
                for index in [-1, True, "0", None, 1]
            ),
        ]:
            with self.subTest(items=items), patch.object(streaming, "run_bash_async") as run:
                client.chat.completions.create = AsyncMock(return_value=chunks(*items))
                history = []
                events = await consume(history, client=client, max_turns=1)
                self.assertEqual(events[-1]["type"], "error")
                self.assertFalse(any(e["type"].startswith("tool_") for e in events))
                run.assert_not_awaited()
                self.assertEqual(history, [])

    async def test_abort_during_pending_request_or_read_closes_stream(self):
        for stage in ["create", "read"]:
            with self.subTest(stage=stage):
                abort, waiting, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

                async def stall(waiting=waiting, closed=closed, **kwargs):
                    waiting.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        closed.set()

                class Stream:
                    def __aiter__(self):
                        return self

                    __anext__ = staticmethod(stall)
                    close = AsyncMock()

                client = Mock()
                client.chat.completions.create = stall if stage == "create" else AsyncMock(return_value=Stream())
                history = []
                task = asyncio.create_task(consume(history, client=client, abort_signal=abort))
                await asyncio.wait_for(waiting.wait(), 1)
                abort.set()
                events = await asyncio.wait_for(task, 1)
                self.assertTrue(closed.is_set())
                if stage == "read":
                    Stream.close.assert_awaited_once()
                self.assertEqual(events[-1], streaming.event_error("用户取消"))
                self.assertEqual(history, [])

    async def test_abort_at_tool_result_stops_batch_before_next_event(self):
        abort = asyncio.Event()
        history = []
        client = Mock()
        calls = [(i, str(i), "bash", '{"command":"echo hi"}') for i in range(2)]
        client.chat.completions.create = AsyncMock(return_value=chunks(chunk(calls=calls, finish="tool_calls")))
        types = []
        with patch.object(streaming, "run_bash_async", return_value="hi") as run:
            async for event in streaming.query_loop(history, abort, client=client):
                types.append(event["type"])
                if event["type"] == "tool_result":
                    abort.set()
            run.assert_awaited_once()
        self.assertEqual(types, ["stream_request_start", "tool_use", "tool_result", "error"])
        self.assertEqual(history, [])

    async def test_empty_finish_reason_continues_stream(self):
        client = Mock()
        client.chat.completions.create = AsyncMock(
            return_value=chunks(chunk("hello", finish=""), chunk(" world", finish="stop"))
        )
        history = []
        events = await consume(history, client=client)
        self.assertEqual(events[-1], {"type": "done", "text": "hello world"})
        self.assertEqual(history, [{"role": "assistant", "content": "hello world"}])

    async def test_truncated_stream_is_withheld(self):
        for reason in ("length", "max_tokens"):
            with self.subTest(reason=reason):
                client = Mock()
                client.chat.completions.create = AsyncMock(return_value=chunks(chunk("partial", finish=reason)))
                history = []
                events = await consume(history, client=client)
                self.assertEqual(events[-1]["type"], "error")
                self.assertTrue(events[-1]["withheld"])
                self.assertEqual(history, [])

    async def test_tool_execution_and_history_follow_call_index(self):
        client = Mock()
        client.chat.completions.create = AsyncMock(
            side_effect=[
                chunks(
                    chunk(calls=[(1, "b", "bash", '{"command":')]),
                    chunk(calls=[(0, "a", "bash", '{"command":"echo first"}')]),
                    chunk(calls=[(1, None, None, '"echo second"}')], finish="tool_calls"),
                ),
                chunks(chunk("ok", finish="stop")),
            ]
        )
        history = []
        with patch.object(streaming, "run_bash_async", return_value="ok") as run:
            events = await consume(history, client=client)
        self.assertEqual([call.args[0] for call in run.await_args_list], ["echo first", "echo second"])
        self.assertEqual([e["id"] for e in events if e["type"] == "tool_use"], ["a", "b"])
        self.assertEqual([call["id"] for call in history[0]["tool_calls"]], ["a", "b"])
        self.assertEqual([m["tool_call_id"] for m in history[1:-1]], ["a", "b"])

    async def test_mock_stream_history_and_max_turns(self):
        history = []
        with patch.dict(os.environ, {}, clear=True), patch.object(streaming, "run_bash_async") as run:
            for _ in range(2):
                history.append({"role": "user", "content": "go"})
                events = await consume(history)
                self.assertEqual(events[-1]["type"], "done")
                self.assertGreater(sum(e["type"] == "text" for e in events), 2)
                self.assertEqual(history[-1], {"role": "assistant", "content": events[-1]["text"]})
            self.assertEqual([m["role"] for m in history], ["user", "assistant", "tool", "assistant"] * 2)
            events = await consume([], max_turns=1)
            self.assertEqual(events[-1]["message"], "Max turns exceeded")
            run.assert_not_called()

    async def test_live_interleaved_chunks_and_recovery(self):
        client = Mock()
        create = client.chat.completions.create = AsyncMock(
            side_effect=[
                chunks(
                    Obj(choices=[]),
                    chunk("thinking", [(0, "a", "ba", '{"com'), (1, "b", "bash", "[")]),
                    chunk(
                        calls=[(1, None, None, "]"), (0, None, "sh", 'mand":"echo hi"}')], finish="tool_calls"
                    ),
                ),
                chunks(chunk("answer"), chunk("!", finish="stop")),
            ]
        )
        history = []
        with patch.object(streaming, "run_bash_async", return_value="hi") as run:
            events = await consume(history, client=client)
            run.assert_awaited_once_with("echo hi", None)
        self.assertTrue(all(call.kwargs["stream"] for call in create.await_args_list))
        self.assertEqual([m.get("tool_call_id") for m in history], [None, "a", "b", None])
        self.assertTrue(history[2]["content"].startswith("Error"))
        self.assertEqual(events[-1], {"type": "done", "text": "answer!"})
        self.assertEqual(history[-1]["content"], "answer!")

    async def test_incomplete_or_failed_stream(self):
        client = Mock()
        client.chat.completions.create = AsyncMock(
            side_effect=[
                chunks(),
                chunks(chunk("partial")),
                OSError("offline"),
            ]
        )
        history = []
        for _ in range(3):
            events = await consume(history, client=client)
            self.assertEqual(events[-1]["type"], "error")
            self.assertFalse(events[-1]["withheld"])
            self.assertEqual(history, [])

    async def test_abort_between_events_leaves_history_consistent(self):
        abort = asyncio.Event()
        history = []
        events = []
        async for event in streaming.query_loop(history, abort, dry_run=True):
            events.append(event)
            if event["type"] == "tool_use":
                abort.set()
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(history, [])

    async def test_process_cleanup(self):
        for mode in ("timeout", "task", "signal"):
            with self.subTest(mode=mode):
                started, killed, abort = asyncio.Event(), asyncio.Event(), asyncio.Event()

                async def communicate(started=started, killed=killed):
                    started.set()
                    await killed.wait()
                    return b"", b""

                proc = Obj(
                    communicate=communicate,
                    kill=Mock(side_effect=killed.set),
                    wait=AsyncMock(),
                    returncode=None,
                )
                with patch("asyncio.create_subprocess_exec", return_value=proc):
                    task = asyncio.create_task(
                        streaming.run_bash_async("echo hi", abort, 0 if mode == "timeout" else 5)
                    )
                    await asyncio.wait_for(started.wait(), 1)
                    if mode == "task":
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    else:
                        if mode == "signal":
                            abort.set()
                        self.assertIn("Error", await asyncio.wait_for(task, 1))
                proc.kill.assert_called_once()
                proc.wait.assert_awaited_once()

    async def test_real_allowlisted_process(self):
        self.assertEqual(await streaming.run_bash_async("echo hello", timeout=3), "hello")
        self.assertIn("Error", await streaming.run_bash_async("echo hi && other"))
