"""Command-line entry point for leap2midi."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import mido

from .config import Config, default_config_path, load_config
from .daemon import ensure_running, start as daemon_start, status as daemon_status, stop as daemon_stop
from .mapping import SIGNALS, HandMapper, effective_signal
from .midi import MidiHub, list_ports

LIFECYCLE_COMMANDS = {"start", "stop", "status"}


def _daemon_command(command: str) -> int:
    if command == "start":
        state = daemon_start()
    elif command == "stop":
        state = daemon_stop()
    else:
        state = daemon_status()
    print(state.as_text())
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="leap2midi",
        description="Map Leap Motion hand tracking to MIDI. No port is used unless configured.",
        epilog=(
            "Daemon commands (use instead of these options):\n"
            "  leap2midi start   start the tracker daemon\n"
            "  leap2midi stop    stop it (PID is verified)\n"
            "  leap2midi status  show RUNNING/STOPPED, PID and log path"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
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
    for signal in SIGNALS:
        effective = effective_signal(signal.key, cfg)
        print(
            f"{signal.key:28} {effective.kind:9} {effective.number:<6} "
            f"{'yes' if effective.enabled else 'no'}"
        )
    print("\nOverride with [signals.<key>] enabled/number or cc/note/channel in config.toml")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in LIFECYCLE_COMMANDS:
        return _daemon_command(argv[0])
    args = _parser().parse_args(argv)

    if args.list_ports:
        ports = list_ports()
        print("MIDI output ports:")
        for port in ports:
            print(f"  {port}")
        if not ports:
            print("  (none)")
        return 0

    cfg = Config() if args.no_config else load_config(args.config)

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

    if args.list_signals:
        _print_signals(cfg)
        return 0

    try:
        cfg.validate()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    try:
        hub = MidiHub(cfg)
    except (ValueError, OSError) as exc:
        print(f"MIDI error: {exc}", file=sys.stderr)
        return 2

    if hub.descriptions:
        print("MIDI outputs: " + ", ".join(hub.descriptions))
    else:
        print("MONITOR-ONLY: no MIDI ports configured; configure --port or --virtual to send MIDI")

    try:
        was_running = daemon_status().running
        tracker_state = ensure_running()
    except RuntimeError as exc:
        print(f"Tracker error: {exc}", file=sys.stderr)
        hub.close()
        return 1
    if not tracker_state.running:
        print("Tracker is not running; run 'leap2midi start'", file=sys.stderr)
        hub.close()
        return 1
    if not was_running and tracker_state.pid is not None:
        print(
            f"Tracker started (PID {tracker_state.pid}). Stop with 'leap2midi stop'.",
            flush=True,
        )

    from .tracker import LeapTracker  # imported late so port/signal listing works without tracker

    mapper = HandMapper(cfg)
    pending: dict[str, mido.Message] = {}
    last_flush = 0.0

    def on_frame(hands) -> None:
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

    tracker = LeapTracker(on_frame, mode=cfg.mode)
    print(f"Connecting to hand tracking service ({cfg.mode} mode)...", flush=True)
    try:
        tracker.start()
    except (RuntimeError, OSError) as exc:
        print(f"Could not start tracking: {exc}", file=sys.stderr)
        hub.close()
        return 1

    print("Tracking active. Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            now = time.monotonic()
            if pending and (now - last_flush) >= 1.0 / cfg.max_hz:
                for msg in list(pending.values()):
                    hub.send(msg)
                pending.clear()
                last_flush = now
            time.sleep(0.005)
    except KeyboardInterrupt:
        print("\nStopping...", flush=True)
    finally:
        for label, channel in (("L", cfg.channel_left), ("R", cfg.channel_right)):
            for _key, msg in mapper.release(label, channel):
                hub.send(msg)
        for msg in list(pending.values()):
            hub.send(msg)
        tracker.stop()
        hub.close()
    return 0
