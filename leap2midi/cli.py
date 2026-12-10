"""Command-line entry point for leap2midi."""

from __future__ import annotations

import argparse
import fcntl
import os
import signal
import sys
import threading
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

import mido

from . import __version__
from .config import Config, default_config_path, load_config
from .daemon import ensure_running, start as daemon_start, status as daemon_status, stop as daemon_stop
from .mapping import SIGNALS, HandMapper, effective_signal
from .midi import MidiHub, list_ports

LIFECYCLE_COMMANDS = {"start", "stop", "status", "restart"}
# Allow longer for the very first frame; after that, a gap means the vendor
# service stopped delivering tracking events (its camera stream stalled).
NO_FIRST_FRAME_TIMEOUT = 10.0
STALL_TIMEOUT = 5.0
# The vendor service reboots a broken camera itself; give it time to finish
# before we interfere with a daemon restart.
VENDOR_REBOOT_WAIT = 45.0
MAX_RECOVERIES = 1
RECOVERY_PAUSE = 2.0


class CliError(Exception):
    """An error shown as a short message instead of a traceback."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def _lifecycle_help() -> str:
    return (
        "Usage: leap2midi {start|stop|status|restart}\n\n"
        "  start    start the tracker daemon (idempotent)\n"
        "  stop     stop it (the PID is verified before killing)\n"
        "  status   show RUNNING/STOPPED, PID, uptime and log path\n"
        "  restart  stop and start the daemon"
    )


def _app_lock_path() -> Path:
    base = os.environ.get(
        "XDG_RUNTIME_DIR",
        os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")),
    )
    return Path(base) / "leap2midi" / "app.lock"


@contextmanager
def _single_instance():
    """Hold an exclusive lock for the whole app run.

    The kernel releases the lock automatically if the process dies, so the
    PID stored in the file is only used to make the error message useful.
    """
    path = _app_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="ascii") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.seek(0)
            pid = handle.read().strip() or "unknown"
            raise CliError(
                f"leap2midi is already running (PID {pid}); stop it before launching again"
            ) from None
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        try:
            yield
        finally:
            handle.seek(0)
            handle.truncate()
            handle.flush()
            fcntl.flock(handle, fcntl.LOCK_UN)


def _daemon_command(command: str, rest: list[str]) -> int:
    if rest:
        if rest in (["-h"], ["--help"]):
            print(_lifecycle_help())
            return 0
        print(f"leap2midi {command} takes no arguments", file=sys.stderr)
        return 2
    try:
        if command == "start":
            state = daemon_start()
        elif command == "stop":
            state = daemon_stop()
        elif command == "restart":
            daemon_stop()
            daemon_start()
            state = daemon_status()
        else:
            state = daemon_status()
    except (RuntimeError, OSError) as exc:
        raise CliError(f"Tracker error: {exc}") from exc
    print(state.as_text())
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="leap2midi",
        description="Map Leap Motion hand tracking to MIDI. No port is used unless configured.",
        epilog=(
            "Daemon commands (use instead of these options):\n"
            "  leap2midi start    start the tracker daemon\n"
            "  leap2midi stop     stop it (PID is verified)\n"
            "  leap2midi status   show RUNNING/STOPPED, PID and log path\n"
            "  leap2midi restart  stop and start the daemon"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", type=Path, help=f"config file (default: {default_config_path()})")
    parser.add_argument("--no-config", action="store_true", help="ignore any config file")
    parser.add_argument(
        "--port",
        action="append",
        default=[],
        metavar="NAME",
        help="MIDI output port; partial names allowed; repeatable; replaces config ports",
    )
    parser.add_argument(
        "--virtual",
        action="append",
        default=[],
        metavar="NAME",
        help="create a virtual MIDI output port; repeatable; replaces config virtual ports",
    )
    parser.add_argument(
        "--hand",
        action="append",
        choices=["L", "R"],
        metavar="HAND",
        help="only map this hand (L or R); repeatable; replaces config hands",
    )
    parser.add_argument("--channel-left", type=int, help="MIDI channel for the left hand (1-16)")
    parser.add_argument("--channel-right", type=int, help="MIDI channel for the right hand (1-16)")
    parser.add_argument("--mode", help="tracking mode: Desktop, HMD or ScreenTop")
    parser.add_argument("--min-confidence", type=float, help="ignore hands below this confidence (0..1)")
    parser.add_argument("--smoothing", type=float, help="EMA alpha for continuous values (0..1)")
    parser.add_argument("--deadzone", type=float, help="minimum change before sending a CC (0..1)")
    parser.add_argument("--max-hz", type=int, help="maximum rate for continuous MIDI messages")
    parser.add_argument("--debug", action="store_true", help="print every value change")
    parser.add_argument("--list-ports", action="store_true", help="list MIDI output ports and exit")
    parser.add_argument("--list-signals", action="store_true", help="list available signals and exit")
    return parser


def _print_signals(cfg: Config) -> None:
    print(f"{'key':28} {'kind':9} {'number':6} enabled")
    for item in SIGNALS:
        effective = effective_signal(item.key, cfg)
        print(
            f"{item.key:28} {effective.kind:9} {effective.number:<6} "
            f"{'yes' if effective.enabled else 'no'}"
        )
    print("\nOverride with [signals.<key>] enabled/number or cc/note/channel in config.toml")


def _apply_overrides(cfg: Config, args: argparse.Namespace) -> None:
    if args.port:
        cfg.ports = args.port
    if args.virtual:
        cfg.virtual_ports = args.virtual
    if args.hand:
        cfg.hands = args.hand
    if args.channel_left is not None:
        cfg.channel_left = args.channel_left
    if args.channel_right is not None:
        cfg.channel_right = args.channel_right
    if args.mode is not None:
        cfg.mode = args.mode
    if args.min_confidence is not None:
        cfg.min_confidence = args.min_confidence
    if args.smoothing is not None:
        cfg.smoothing = args.smoothing
    if args.deadzone is not None:
        cfg.deadzone = args.deadzone
    if args.max_hz is not None:
        cfg.max_hz = args.max_hz
    if args.debug:
        cfg.debug = True


def _release_all(mapper: HandMapper, cfg: Config, hub: MidiHub, pending: dict) -> None:
    """Send best-effort note-off and flush pending messages."""
    for label, channel in (("L", cfg.channel_left), ("R", cfg.channel_right)):
        for _key, msg in mapper.release(label, channel):
            hub.send(msg)
    for msg in list(pending.values()):
        hub.send(msg)
    pending.clear()


def _run_tracker(cfg: Config, hub: MidiHub) -> None:
    """Run the tracking loop until Ctrl+C, SIGTERM, SIGHUP or a callback error."""
    mapper = HandMapper(cfg)
    pending: dict[str, mido.Message] = {}
    last_flush = 0.0
    stop = threading.Event()
    callback_error: list[str] = []
    last_frame: float | None = None
    phase = "normal"  # normal | vendor_wait | restarted_wait

    def on_frame(hands) -> None:
        nonlocal last_frame, phase
        try:
            # Every tracking event counts, even one containing no hands.
            last_frame = time.monotonic()
            phase = "normal"
            seen: set[str] = set()
            for label, hand in hands:
                if label not in cfg.hands:
                    continue
                if float(hand.confidence) < cfg.min_confidence:
                    continue
                seen.add(label)
                channel = cfg.channel_left if label == "L" else cfg.channel_right
                for key, msg in mapper.map(label, channel, hand):
                    if cfg.debug:
                        print(f"[{label}] {key}: {msg}", flush=True)
                    pending[key] = msg
            for label, channel in (("L", cfg.channel_left), ("R", cfg.channel_right)):
                if label in seen:
                    continue
                for key, msg in mapper.release(label, channel):
                    if cfg.debug:
                        print(f"[{label}] release: {msg}", flush=True)
                    pending[key] = msg
        except Exception as exc:  # LeapC swallows callback exceptions; surface them here
            if not callback_error:
                callback_error.append(f"tracking callback failed: {exc}")
                print(callback_error[0], file=sys.stderr, flush=True)
            stop.set()

    def handle_signal(signum: int, _frame) -> None:
        print(f"\nReceived signal {signum}; stopping...", file=sys.stderr, flush=True)
        stop.set()

    old_handlers: dict[int, object] = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            old_handlers[sig] = signal.signal(sig, handle_signal)
        except ValueError:
            pass  # signal handlers can only be installed in the main thread

    def connect():
        # Imported late so port/signal listing works without the vendor bindings.
        try:
            from .tracker import LeapTracker
        except (ImportError, RuntimeError, OSError) as exc:
            raise CliError(f"Could not load tracking bindings: {exc}") from exc
        try:
            new_tracker = LeapTracker(on_frame, mode=cfg.mode)
        except (RuntimeError, ValueError) as exc:
            raise CliError(f"Could not initialise tracking: {exc}") from exc
        print(f"Connecting to hand tracking service ({cfg.mode} mode)...", flush=True)
        try:
            new_tracker.start()
        except (RuntimeError, OSError, ValueError) as exc:
            try:
                new_tracker.stop()
            except Exception:
                pass
            raise CliError(f"Could not start tracking: {exc}") from exc
        return new_tracker

    restarts = 0
    try:
        tracker = connect()
        print("Tracking active. Press Ctrl+C to stop.", flush=True)
        started_at = time.monotonic()
        try:
            while not stop.is_set():
                now = time.monotonic()
                reference = last_frame if last_frame is not None else started_at
                if last_frame is not None:
                    timeout = STALL_TIMEOUT
                elif phase in {"vendor_wait", "restarted_wait"}:
                    timeout = VENDOR_REBOOT_WAIT
                else:
                    timeout = NO_FIRST_FRAME_TIMEOUT
                if now - reference > timeout:
                    if phase in {"vendor_wait", "restarted_wait"}:
                        if restarts >= MAX_RECOVERIES:
                            raise CliError(
                                "Tracking stalled again after a restart; replug the controller"
                            )
                        restarts += 1
                        print(
                            "Tracker did not recover on its own; restarting the daemon once...",
                            file=sys.stderr,
                            flush=True,
                        )
                        _release_all(mapper, cfg, hub, pending)
                        try:
                            tracker.stop()
                        except Exception:
                            pass
                        try:
                            daemon_stop()
                            time.sleep(RECOVERY_PAUSE)
                            daemon_start()
                            tracker = connect()
                        except (RuntimeError, OSError, CliError) as exc:
                            raise CliError(f"Tracker recovery failed: {exc}") from exc
                        phase = "restarted_wait"
                    else:
                        print(
                            "Tracking stalled; waiting up to "
                            f"{VENDOR_REBOOT_WAIT:.0f}s for the tracker to recover...",
                            file=sys.stderr,
                            flush=True,
                        )
                        # Do not restart yet: the vendor service may already be
                        # rebooting the camera, and killing it mid-reboot makes
                        # recovery much slower.
                        phase = "vendor_wait"
                    last_frame = None
                    started_at = now
                    continue
                if pending and (now - last_flush) >= 1.0 / cfg.max_hz:
                    for msg in list(pending.values()):
                        hub.send(msg)
                    pending.clear()
                    last_flush = now
                time.sleep(0.005)
            if callback_error:
                raise CliError(callback_error[0])
        except KeyboardInterrupt:
            print("\nStopping...", flush=True)
        finally:
            # Best-effort note-off: a stuck note on a hardware synth is worse
            # than a redundant message. MidiHub.send() never raises.
            _release_all(mapper, cfg, hub, pending)
            try:
                tracker.stop()
            except Exception as exc:
                print(f"Tracker shutdown error: {exc}", file=sys.stderr)
    finally:
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except ValueError:
                pass


def _run_app(argv: list[str]) -> int:
    args = _parser().parse_args(argv)

    if args.list_ports:
        try:
            ports = list_ports()
        except (OSError, RuntimeError) as exc:
            raise CliError(f"MIDI error: {exc}", 2) from exc
        print("MIDI output ports:")
        for port in ports:
            print(f"  {port}")
        if not ports:
            print("  (none)")
        return 0

    try:
        cfg = Config() if args.no_config else load_config(args.config)
    except (ValueError, OSError, tomllib.TOMLDecodeError) as exc:
        raise CliError(f"Configuration error: {exc}", 2) from exc
    _apply_overrides(cfg, args)

    if args.list_signals:
        _print_signals(cfg)
        return 0

    # Only the actual tracking run is single-instance; listing and daemon
    # commands must keep working while an app is connected.
    with _single_instance():
        try:
            cfg.validate()
        except ValueError as exc:
            raise CliError(f"Configuration error: {exc}", 2) from exc

        try:
            hub = MidiHub(cfg)
        except (ValueError, OSError) as exc:
            raise CliError(f"MIDI error: {exc}", 2) from exc

        try:
            if hub.descriptions:
                print("MIDI outputs: " + ", ".join(hub.descriptions))
            else:
                print("MONITOR-ONLY: no MIDI ports configured; configure --port or --virtual to send MIDI")

            try:
                was_running = daemon_status().running
                tracker_state = ensure_running()
            except (RuntimeError, OSError) as exc:
                raise CliError(f"Tracker error: {exc}") from exc
            if tracker_state.error:
                raise CliError(f"Tracker error: {tracker_state.error}")
            if not tracker_state.running:
                raise CliError("Tracker is not running; run 'leap2midi start'")
            if not was_running and tracker_state.pid is not None:
                print(
                    f"Tracker started (PID {tracker_state.pid}). Stop with 'leap2midi stop'.",
                    flush=True,
                )

            _run_tracker(cfg, hub)
        finally:
            hub.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv and argv[0] in LIFECYCLE_COMMANDS:
            return _daemon_command(argv[0], argv[1:])
        return _run_app(argv)
    except CliError as exc:
        print(exc, file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("\nStopping...", file=sys.stderr)
        return 0
