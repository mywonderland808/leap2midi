"""Lifecycle management for the locally installed Ultraleap tracker.

The daemon is the vendor's ``leapd`` binary. This module owns its PID file,
log and verification; no systemd unit is involved. Everything here is
Linux-specific because PID verification uses ``/proc``.
"""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

READY_MARKER = "Server Listening Settings"
START_TIMEOUT = 10.0
STOP_TIMEOUT = 2.0
# leapd can linger in uninterruptible sleep while the USB driver releases the
# device; wait long enough that a following `start` cannot adopt a dying PID.
KILL_TIMEOUT = 15.0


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
    """Return the tracker binary.

    ``LEAP2MIDI_LEAPD`` can override the discovered binary (useful for tests
    and for non-standard vendor layouts); otherwise it is derived from the
    LDAT directory exported by the launcher.
    """
    override = os.environ.get("LEAP2MIDI_LEAPD")
    if override:
        return Path(override).expanduser().resolve()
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


def lock_path() -> Path:
    return _runtime_dir() / "leapd.lock"


@dataclass
class DaemonStatus:
    running: bool = False
    pid: int | None = None
    binary: str = ""
    uptime: float = 0.0
    error: str = ""

    def as_text(self) -> str:
        log = log_path()
        if self.error:
            return f"Tracker: UNAVAILABLE  ({self.error})\nLog: {log}"
        if not self.running:
            return f"Tracker: STOPPED  (log: {log})"
        return (
            f"Tracker: RUNNING  pid={self.pid}  uptime={self.uptime:.0f}s  "
            f"binary={self.binary}\nLog: {log}"
        )


def _read_pid() -> int | None:
    path = pid_path()
    if not path.is_file():
        return None
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (ValueError, OSError):
        return None


def verify_pid(pid: int, binary: Path) -> bool:
    """Only trust a PID if that live process really is our tracker binary.

    A killed process stays a zombie until its parent reaps it, and during
    that time /proc/<pid>/exe still points at the binary. Such a process is
    already stopped, so it must not be reported as running.
    """
    if pid <= 0:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        state = stat[stat.rfind(")") + 1 :].split()[0]
        if state == "Z":
            return False
        exe = Path(os.readlink(f"/proc/{pid}/exe"))
        return exe.resolve() == binary.resolve()
    except (OSError, IndexError):
        return False


def find_running_pids(binary: Path) -> list[int]:
    """Find all live processes whose executable is ``binary``."""
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and verify_pid(int(entry.name), binary):
            found.append(int(entry.name))
    return sorted(found)


def _uptime(pid: int) -> float:
    """Process age from /proc/<pid>/stat (field 22) and /proc/uptime."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        # Field 2 (comm) can contain spaces and parentheses; split after its
        # closing paren, where field 3 (state) starts.
        fields = stat[stat.rfind(")") + 1 :].split()
        start_ticks = int(fields[19])  # field 22 overall - 3 already consumed
        boot_seconds = float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
        return max(0.0, boot_seconds - start_ticks / os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError):
        try:
            return max(0.0, time.time() - os.stat(f"/proc/{pid}").st_ctime)
        except OSError:
            return 0.0


def status() -> DaemonStatus:
    try:
        binary = binary_path()
    except RuntimeError as exc:
        return DaemonStatus(error=str(exc))

    path = pid_path()
    pid = _read_pid()
    if pid is None or not verify_pid(pid, binary):
        # Remove stale PID files (invalid contents, dead or unrelated PID).
        if path.is_file():
            path.unlink(missing_ok=True)
        return DaemonStatus(binary=str(binary))
    return DaemonStatus(running=True, pid=pid, binary=str(binary), uptime=_uptime(pid))


@contextmanager
def _lock():
    """Serialise PID-file access so concurrent starts cannot spawn two daemons."""
    lock = lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+", encoding="ascii") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _wait_ready(log: Path, offset: int, proc: subprocess.Popen, timeout: float) -> bool:
    """Wait for the ready marker written *after* ``offset`` in the log."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with log.open("rb") as handle:
                handle.seek(offset)
                tail = handle.read().decode("utf-8", errors="replace")
            if READY_MARKER in tail:
                return True
        except OSError:
            pass
        time.sleep(0.2)
    return False


def _terminate(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=KILL_TIMEOUT)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=KILL_TIMEOUT)
    except subprocess.TimeoutExpired:
        pass


def start() -> DaemonStatus:
    """Start the daemon, or adopt an existing unmanaged instance."""
    with _lock():
        current = status()
        if current.running:
            return current
        binary = binary_path()

        existing = find_running_pids(binary)
        if len(existing) > 1:
            raise RuntimeError(
                f"multiple tracker processes already running ({existing}); stop them first"
            )
        if existing:
            pid_path().parent.mkdir(parents=True, exist_ok=True)
            pid_path().write_text(f"{existing[0]}\n", encoding="ascii")
            return status()

        log = log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        # Only inspect log output produced by *this* start; an older run's
        # "Server Listening Settings" must not count as readiness.
        offset = log.stat().st_size if log.exists() else 0
        with log.open("a", encoding="utf-8") as logfile:
            try:
                proc = subprocess.Popen(
                    [str(binary)],
                    stdout=logfile,
                    stderr=subprocess.STDOUT,
                    env=os.environ.copy(),
                    start_new_session=True,
                )
            except OSError as exc:
                raise RuntimeError(f"could not start tracker: {exc}") from exc
        pid_path().parent.mkdir(parents=True, exist_ok=True)
        pid_path().write_text(f"{proc.pid}\n", encoding="ascii")

        if not _wait_ready(log, offset, proc, START_TIMEOUT):
            pid_path().unlink(missing_ok=True)
            _terminate(proc)
            returncode = proc.poll()
            detail = (
                f"exited with code {returncode}"
                if returncode is not None
                else f"did not become ready within {START_TIMEOUT:.0f}s"
            )
            raise RuntimeError(f"tracker {detail}; see {log}")
        return status()


def stop() -> DaemonStatus:
    """Stop the daemon; safe to call when it is already stopped."""
    with _lock():
        try:
            binary = binary_path()
        except RuntimeError as exc:
            raise RuntimeError(f"cannot stop tracker: {exc}") from exc
        current = status()
        if not current.running or current.pid is None:
            pid_path().unlink(missing_ok=True)
            return DaemonStatus(binary=str(binary))

        pid = current.pid
        # Re-check immediately before signalling to avoid a PID-reuse race.
        if not verify_pid(pid, binary):
            pid_path().unlink(missing_ok=True)
            return DaemonStatus(binary=str(binary))
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

        deadline = time.monotonic() + STOP_TIMEOUT
        while time.monotonic() < deadline:
            if not verify_pid(pid, binary):
                pid_path().unlink(missing_ok=True)
                return DaemonStatus(binary=str(binary))
            time.sleep(0.1)

        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pid_path().unlink(missing_ok=True)
            return DaemonStatus(binary=str(binary))
        deadline = time.monotonic() + KILL_TIMEOUT
        while time.monotonic() < deadline:
            if not verify_pid(pid, binary):
                pid_path().unlink(missing_ok=True)
                return DaemonStatus(binary=str(binary))
            time.sleep(0.1)

        # Only now, after a generous wait, report failure; otherwise a quick
        # `start` could adopt a process that is still shutting down.
        raise RuntimeError(f"tracker PID {pid} did not stop; kill it manually")


def ensure_running() -> DaemonStatus:
    """Start the daemon if needed, returning its status."""
    current = status()
    return current if current.running else start()
