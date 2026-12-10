"""Lifecycle management for the locally installed Ultraleap tracker.

The daemon is the vendor's ``leapd`` binary. This module owns its PID file,
log and verification; no systemd unit is involved.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


def _data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "leap2midi"


def _runtime_dir() -> Path:
    return Path(
        os.environ.get(
            "XDG_RUNTIME_DIR",
            os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"),
        )
    ) / "leap2midi"


def binary_path() -> Path:
    """Derive the tracker binary from the LDAT directory set by the launcher."""
    ld_dir = os.environ.get("LIBTRACK_LDAT_DIR")
    if not ld_dir:
        raise RuntimeError("LIBTRACK_LDAT_DIR is not set; run via the leap2midi launcher")
    base = Path(ld_dir).parent.parent  # .../usr/share/ultraleap -> .../usr
    binary = base / "bin" / "leapd"
    if not binary.is_file():
        raise RuntimeError(f"tracker binary not found: {binary}")
    return binary.resolve()


def log_path() -> Path:
    return _data_dir() / "leapd.log"


def pid_path() -> Path:
    return _runtime_dir() / "leapd.pid"


@dataclass
class DaemonStatus:
    running: bool
    pid: int | None = None
    binary: str = ""
    uptime: float = 0.0

    def as_text(self) -> str:
        if not self.running:
            return "Tracker: STOPPED"
        return f"Tracker: RUNNING  pid={self.pid}  uptime={self.uptime:.0f}s  binary={self.binary}"


def _read_pid() -> int | None:
    path = pid_path()
    if not path.is_file():
        return None
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (ValueError, OSError):
        return None


def verify_pid(pid: int, binary: Path) -> bool:
    """Only trust a PID file if that PID is really our tracker binary."""
    try:
        exe = Path(f"/proc/{pid}/exe").resolve()
    except OSError:
        return False
    return exe == binary.resolve()


def status() -> DaemonStatus:
    try:
        binary = binary_path()
    except RuntimeError:
        return DaemonStatus(running=False)
    pid = _read_pid()
    if pid is None or not verify_pid(pid, binary):
        if pid is not None:
            pid_path().unlink(missing_ok=True)
        return DaemonStatus(running=False, binary=str(binary))
    try:
        started = os.stat(f"/proc/{pid}").st_ctime
        uptime = max(0.0, time.time() - started)
    except OSError:
        uptime = 0.0
    return DaemonStatus(running=True, pid=pid, binary=str(binary), uptime=uptime)


def start() -> DaemonStatus:
    current = status()
    if current.running:
        return current

    binary = binary_path()
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    pid_path().parent.mkdir(parents=True, exist_ok=True)

    with log.open("a", encoding="utf-8") as logfile:
        proc = subprocess.Popen(
            [str(binary)],
            stdout=logfile,
            stderr=subprocess.STDOUT,
            env=os.environ.copy(),
            start_new_session=True,
        )
    pid_path().write_text(f"{proc.pid}\n", encoding="ascii")

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            pid_path().unlink(missing_ok=True)
            raise RuntimeError(f"tracker exited during startup; see {log}")
        try:
            if "Server Listening Settings" in log.read_text(encoding="utf-8", errors="replace"):
                break
        except OSError:
            pass
        time.sleep(0.2)
    return status()


def stop() -> DaemonStatus:
    current = status()
    if not current.running or current.pid is None:
        pid_path().unlink(missing_ok=True)
        return DaemonStatus(running=False, binary=current.binary)
    pid = current.pid
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    pid_path().unlink(missing_ok=True)
    return DaemonStatus(running=False, binary=current.binary)


def ensure_running() -> DaemonStatus:
    """Start the daemon if needed, returning its status."""
    return status() if status().running else start()
