"""Tests for daemon status and PID verification (no real daemon started)."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from leap2midi import daemon
from leap2midi.daemon import DaemonStatus


class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        ldat = root / "ultraleap" / "usr" / "share" / "ultraleap"
        ldat.mkdir(parents=True)
        binary = root / "ultraleap" / "usr" / "bin" / "leapd"
        binary.parent.mkdir(parents=True)
        binary.write_text("fake", encoding="ascii")
        self.env = patch.dict(
            os.environ,
            {
                "LIBTRACK_LDAT_DIR": str(ldat),
                "XDG_RUNTIME_DIR": str(root / "runtime"),
                "XDG_DATA_HOME": str(root / "data"),
            },
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_status_stopped_without_pid_file(self):
        self.assertFalse(daemon.status().running)

    def test_verify_pid(self):
        self.assertTrue(daemon.verify_pid(os.getpid(), Path(sys.executable)))
        self.assertFalse(daemon.verify_pid(99999999, Path(sys.executable)))

    def test_status_respects_pid_file(self):
        path = daemon.pid_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with patch.object(daemon, "binary_path", return_value=Path(sys.executable)):
            path.write_text(f"{os.getpid()}\n", encoding="ascii")
            self.assertTrue(daemon.status().running)

            path.write_text("99999999\n", encoding="ascii")
            self.assertFalse(daemon.status().running)
        self.assertFalse(path.exists())  # stale PID file removed

    def test_stop_is_idempotent(self):
        self.assertFalse(daemon.stop().running)
        self.assertFalse(daemon.pid_path().exists())

    def test_status_text_includes_log_path(self):
        state = daemon.DaemonStatus()
        self.assertIn("STOPPED", state.as_text())
        self.assertIn(str(daemon.log_path()), state.as_text())

    def test_status_is_unavailable_without_environment(self):
        env = os.environ.copy()
        env.pop("LIBTRACK_LDAT_DIR", None)
        env.pop("LEAP2MIDI_LEAPD", None)
        with patch.dict(os.environ, env, clear=True):
            state = daemon.status()
        self.assertTrue(state.error)
        self.assertIn("UNAVAILABLE", state.as_text())

    def test_uptime_uses_proc_start_time(self):
        age = daemon._uptime(os.getpid())
        self.assertGreaterEqual(age, 0.0)
        self.assertLess(age, 3600.0)

    def test_stop_waits_for_the_process_to_exit(self):
        pidfile = daemon.pid_path()
        pidfile.parent.mkdir(parents=True, exist_ok=True)
        pidfile.write_text(f"{os.getpid()}\n", encoding="ascii")
        running = DaemonStatus(running=True, pid=os.getpid(), binary=sys.executable)
        calls = [0]

        def verify(*_args):
            calls[0] += 1
            return calls[0] <= 2  # still alive at the pre-check, then gone

        with (
            patch.dict(os.environ, {"LEAP2MIDI_LEAPD": sys.executable}),
            patch.object(daemon, "status", return_value=running),
            patch.object(daemon, "verify_pid", side_effect=verify),
            patch.object(daemon, "STOP_TIMEOUT", 0.01),
            patch.object(daemon.time, "sleep"),
            patch.object(daemon.os, "kill") as kill,
        ):
            state = daemon.stop()
        self.assertFalse(state.running)
        self.assertFalse(pidfile.exists())
        kill.assert_called_once()  # graceful stop was enough

    def test_stop_reports_failure_if_process_never_exits(self):
        pidfile = daemon.pid_path()
        pidfile.parent.mkdir(parents=True, exist_ok=True)
        pidfile.write_text(f"{os.getpid()}\n", encoding="ascii")
        running = DaemonStatus(running=True, pid=os.getpid(), binary=sys.executable)
        with (
            patch.dict(os.environ, {"LEAP2MIDI_LEAPD": sys.executable}),
            patch.object(daemon, "status", return_value=running),
            patch.object(daemon, "verify_pid", return_value=True),
            patch.object(daemon, "STOP_TIMEOUT", 0.01),
            patch.object(daemon, "KILL_TIMEOUT", 0.01),
            patch.object(daemon.time, "sleep"),
            patch.object(daemon.os, "kill") as kill,
        ):
            with self.assertRaisesRegex(RuntimeError, "did not stop"):
                daemon.stop()
        self.assertEqual(kill.call_count, 2)  # SIGTERM then SIGKILL
        self.assertTrue(pidfile.exists())  # still running, so keep the PID file

    def test_verify_pid_ignores_zombies(self):
        pid = os.fork()
        if pid == 0:
            os._exit(0)
        try:
            time.sleep(0.05)  # let the child become a zombie
            with patch.dict(os.environ, {"LEAP2MIDI_LEAPD": sys.executable}):
                binary = daemon.binary_path()
            self.assertFalse(daemon.verify_pid(pid, binary))
        finally:
            os.waitpid(pid, 0)

    def test_find_running_pids_detects_this_process(self):
        with patch.dict(os.environ, {"LEAP2MIDI_LEAPD": sys.executable}):
            binary = daemon.binary_path()
            self.assertIn(os.getpid(), daemon.find_running_pids(binary))

    def test_wait_ready_only_accepts_new_log_output(self):
        log = daemon.log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(daemon.READY_MARKER + "\n", encoding="utf-8")
        offset = log.stat().st_size

        class FakeProc:
            def poll(self):
                return None

        self.assertFalse(daemon._wait_ready(log, offset, FakeProc(), timeout=0.3))
        with log.open("a", encoding="utf-8") as handle:
            handle.write(daemon.READY_MARKER + "\n")
        self.assertTrue(daemon._wait_ready(log, offset, FakeProc(), timeout=0.3))

    def test_start_reports_early_exit(self):
        with patch.dict(os.environ, {"LEAP2MIDI_LEAPD": "/bin/false"}):
            with self.assertRaisesRegex(RuntimeError, "exited with code"):
                daemon.start()
        self.assertFalse(daemon.pid_path().exists())


if __name__ == "__main__":
    unittest.main()
