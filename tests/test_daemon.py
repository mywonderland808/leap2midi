"""Tests for daemon status and PID verification (no real daemon started)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from leap2midi import daemon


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


if __name__ == "__main__":
    unittest.main()
