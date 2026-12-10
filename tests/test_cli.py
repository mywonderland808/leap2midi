"""Tests for CLI dispatch, error handling and shutdown behaviour."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from leap2midi.cli import CliError, _run_tracker, _single_instance, main
from leap2midi.config import Config
from leap2midi.daemon import DaemonStatus
from tests.test_mapping import Hand


class CliTests(unittest.TestCase):
    @patch("leap2midi.cli.daemon_status", return_value=DaemonStatus(running=False))
    def test_status_dispatch(self, _status):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["status"]), 0)
        self.assertIn("STOPPED", out.getvalue())

    def test_lifecycle_rejects_extra_arguments(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["status", "extra"]), 2)
        self.assertIn("takes no arguments", err.getvalue())

    def test_lifecycle_help(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["start", "--help"]), 0)
        self.assertIn("Usage: leap2midi {start|stop|status|restart}", out.getvalue())

    @patch("leap2midi.cli.daemon_start", side_effect=RuntimeError("boom"))
    def test_daemon_error_is_a_short_message(self, _start):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["start"]), 1)
        self.assertIn("Tracker error: boom", err.getvalue())

    def test_version_flag(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(out):
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("0.1.0", out.getvalue())

    def test_malformed_config_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.toml"
            path.write_text("this is not valid TOML", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main(["--config", str(path)]), 2)
        self.assertIn("Configuration error", err.getvalue())

    def test_single_instance_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
                with _single_instance():
                    with self.assertRaisesRegex(CliError, "already running"):
                        with _single_instance():
                            pass
                # The lock is released when the app exits.
                with _single_instance():
                    pass

    def test_second_launch_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
                with _single_instance():
                    err = io.StringIO()
                    with redirect_stderr(err):
                        self.assertEqual(main(["--no-config"]), 1)
                self.assertIn("already running", err.getvalue())

    @patch("leap2midi.cli.daemon_status", return_value=DaemonStatus(running=True, pid=42))
    @patch("leap2midi.cli.daemon_start")
    @patch("leap2midi.cli.daemon_stop")
    def test_restart_command(self, stop, start, status):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["restart"]), 0)
        stop.assert_called_once()
        start.assert_called_once()
        self.assertIn("RUNNING", out.getvalue())

    def test_stall_restarts_daemon_once_then_reports_failure(self):
        cfg = Config(hands=["L"])
        hub = MagicMock()

        class FakeTracker:
            def __init__(self, on_frame, mode):
                pass

            def start(self):
                pass

            def stop(self):
                pass

        fake_module = MagicMock()
        fake_module.LeapTracker = FakeTracker
        clock = [0.0]

        def monotonic():
            clock[0] += 2.0
            return clock[0]

        stderr = io.StringIO()
        with (
            patch.dict(sys.modules, {"leap2midi.tracker": fake_module}),
            patch("leap2midi.cli.time.monotonic", side_effect=monotonic),
            patch("leap2midi.cli.time.sleep"),
            patch("leap2midi.cli.daemon_stop") as stop,
            patch("leap2midi.cli.daemon_start") as start,
            redirect_stdout(io.StringIO()),
            redirect_stderr(stderr),
        ):
            with self.assertRaisesRegex(CliError, "stalled again"):
                _run_tracker(cfg, hub)
        self.assertIn("waiting up to 45s", stderr.getvalue())
        self.assertIn("restarting the daemon once", stderr.getvalue())
        stop.assert_called_once()
        start.assert_called_once()

    def test_stalled_tracking_exits_with_a_clear_message(self):
        cfg = Config(hands=["L"])
        hub = MagicMock()

        class FakeTracker:
            def __init__(self, on_frame, mode):
                pass

            def start(self):
                pass

            def stop(self):
                pass

        fake_module = MagicMock()
        fake_module.LeapTracker = FakeTracker
        clock = [0.0]

        def monotonic():
            clock[0] += 6.0
            return clock[0]

        with (
            patch.dict(sys.modules, {"leap2midi.tracker": fake_module}),
            patch("leap2midi.cli.time.monotonic", side_effect=monotonic),
            patch("leap2midi.cli.time.sleep"),
            patch("leap2midi.cli.MAX_RECOVERIES", 0),
            redirect_stdout(io.StringIO()),
        ):
            with self.assertRaisesRegex(CliError, "Tracking stalled"):
                _run_tracker(cfg, hub)

    def test_stop_event_releases_held_notes(self):
        cfg = Config(hands=["L"])
        hub = MagicMock()
        captured: dict[str, object] = {}
        events: list[threading.Event] = []
        real_event = threading.Event

        def event_factory():
            event = real_event()
            events.append(event)
            return event

        class FakeTracker:
            def __init__(self, on_frame, mode):
                captured["on_frame"] = on_frame
                self.stopped = False

            def start(self):
                hand = Hand(extended=True)
                hand.confidence = 1.0
                captured["on_frame"]([("L", hand)])

            def stop(self):
                self.stopped = True

        def fake_sleep(_seconds):
            events[0].set()

        fake_tracker_module = MagicMock()
        fake_tracker_module.LeapTracker = FakeTracker
        with (
            patch.dict(sys.modules, {"leap2midi.tracker": fake_tracker_module}),
            patch("leap2midi.cli.threading.Event", side_effect=event_factory),
            patch("leap2midi.cli.time.sleep", side_effect=fake_sleep),
            redirect_stdout(io.StringIO()),
        ):
            _run_tracker(cfg, hub)

        note_offs = [
            call.args[0]
            for call in hub.send.call_args_list
            if getattr(call.args[0], "type", None) == "note_off"
        ]
        self.assertEqual(len(note_offs), 5)


if __name__ == "__main__":
    unittest.main()
