"""Turn Leap tracking data into MIDI messages.

All values exposed by the LeapC API for the original Leap Motion Controller
(tested with Ultraleap Hyperion 6.2) are available as configurable MIDI signals.
Signals are driven by the config file under ``[signals.<key>]`` with
``enabled``, ``number`` (or ``cc``/``note``) and optional ``channel`` overrides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import mido

from .config import Config

FINGER_NAMES = ("thumb", "index", "middle", "ring", "pinky")


@dataclass(frozen=True)
class Signal:
    key: str
    kind: str  # cc | note | pitch | pressure
    number: int
    enabled: bool = True


def _build_signals() -> tuple[Signal, ...]:
    signals = [
        Signal("palm_x", "cc", 1),
        Signal("palm_y", "cc", 2),
        Signal("palm_z", "cc", 3),
        Signal("palm_roll", "cc", 4),
        Signal("palm_pitch", "cc", 5),
        Signal("palm_yaw", "cc", 6),
        Signal("palm_speed", "cc", 7),
        Signal("pinch", "cc", 8),
        Signal("grab", "cc", 9),
    ]
    for i, name in enumerate(FINGER_NAMES):
        signals.append(Signal(f"finger_ext_{name}", "cc", 10 + i))
    for i, name in enumerate(FINGER_NAMES):
        signals.append(Signal(f"finger_tip_x_{name}", "cc", 15 + i))
    for i, name in enumerate(FINGER_NAMES):
        signals.append(Signal(f"finger_tip_y_{name}", "cc", 20 + i))
    for i, name in enumerate(FINGER_NAMES):
        signals.append(Signal(f"finger_tip_z_{name}", "cc", 25 + i))
    for i, name in enumerate(FINGER_NAMES):
        signals.append(Signal(f"finger_note_{name}", "note", 60 + i))
    signals.append(Signal("pitch", "pitch", 0, enabled=False))
    signals.append(Signal("pressure", "pressure", 0, enabled=False))
    return tuple(signals)


SIGNALS = _build_signals()
SIGNAL_BY_KEY = {signal.key: signal for signal in SIGNALS}
# Signals derived from a full circle: their normalised value wraps at the
# -pi/+pi boundary and must be smoothed along the shorter arc.
ANGLE_SIGNALS = frozenset({"palm_roll", "palm_pitch", "palm_yaw"})


def effective_signal(key: str, cfg: Config) -> Signal:
    base = SIGNAL_BY_KEY[key]
    override = cfg.signals.get(key, {})
    number_key = {"cc": "cc", "note": "note"}.get(base.kind, "number")
    number = int(override.get("number", override.get(number_key, base.number)))
    if base.kind in {"cc", "note"} and not 0 <= number <= 127:
        raise ValueError(f"signals.{key}.{number_key} must be 0..127, got {number}")
    enabled = override.get("enabled", base.enabled)
    if not isinstance(enabled, bool):
        raise ValueError(f"signals.{key}.enabled must be true or false, got {enabled!r}")
    return Signal(key=key, kind=base.kind, number=number, enabled=enabled)


def signal_channel(key: str, cfg: Config, default: int) -> int:
    channel = cfg.signals.get(key, {}).get("channel", default)
    channel = int(channel)
    if not 1 <= channel <= 16:
        raise ValueError(f"signals.{key}.channel must be 1..16, got {channel}")
    return channel


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def _norm(value: float, key: str, cfg: Config) -> float:
    low, high = cfg.limits[key]
    return _clamp01((value - low) / (high - low))


def _vector(v) -> tuple[float, float, float]:
    return (float(v.x), float(v.y), float(v.z))


def _euler(q) -> tuple[float, float, float]:
    """Quaternion -> roll/pitch/yaw in radians."""
    w, x, y, z = float(q.w), float(q.x), float(q.y), float(q.z)
    roll = math.atan2(2.0 * (w * x + y * z), 1.0 - 2.0 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2.0 * (w * y - z * x))))
    yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
    return roll, pitch, yaw


def _norm_angle(radians: float, key: str, cfg: Config) -> float:
    """Map a rotation in radians to 0..1 using the configured axis limits."""
    low, high = cfg.limits.get(key, (-math.pi, math.pi))
    return _clamp01((radians - low) / (high - low))


def _finger_extension(digit) -> float:
    """Continuous curl: 1.0 straight, 0.0 fully curled."""
    proximal = digit.proximal
    distal = digit.distal
    px, py, pz = _vector(proximal.prev_joint)
    qx, qy, qz = _vector(proximal.next_joint)
    ax, ay, az = qx - px, qy - py, qz - pz
    px, py, pz = _vector(distal.prev_joint)
    qx, qy, qz = _vector(distal.next_joint)
    bx, by, bz = qx - px, qy - py, qz - pz
    na = math.sqrt(ax * ax + ay * ay + az * az)
    nb = math.sqrt(bx * bx + by * by + bz * bz)
    if na == 0 or nb == 0:
        return 1.0
    dot = (ax * bx + ay * by + az * bz) / (na * nb)
    angle = math.acos(max(-1.0, min(1.0, dot)))
    return 1.0 - angle / math.pi


def extract_values(hand, cfg: Config) -> dict[str, float | bool]:
    """Extract all supported signal values from one hand."""
    palm = hand.palm
    x, y, z = _vector(palm.position)
    vx, vy, vz = _vector(palm.velocity)
    roll, pitch, yaw = _euler(palm.orientation)
    speed = math.sqrt(vx * vx + vy * vy + vz * vz)

    values: dict[str, float | bool] = {
        "palm_x": _norm(x, "x", cfg),
        "palm_y": _norm(y, "y", cfg),
        "palm_z": _norm(z, "z", cfg),
        "palm_roll": _norm_angle(roll, "roll", cfg),
        "palm_pitch": _norm_angle(pitch, "pitch", cfg),
        "palm_yaw": _norm_angle(yaw, "yaw", cfg),
        "palm_speed": _norm(speed, "speed", cfg),
        "pinch": _clamp01(float(hand.pinch_strength)),
        "grab": _clamp01(float(hand.grab_strength)),
    }

    for name, digit in zip(FINGER_NAMES, hand.digits):
        values[f"finger_ext_{name}"] = _finger_extension(digit)
        tip = _vector(digit.distal.next_joint)
        values[f"finger_tip_x_{name}"] = _norm(tip[0], "x", cfg)
        values[f"finger_tip_y_{name}"] = _norm(tip[1], "y", cfg)
        values[f"finger_tip_z_{name}"] = _norm(tip[2], "z", cfg)
        values[f"finger_note_{name}"] = bool(digit.is_extended)

    return values


class HandMapper:
    """Stateful mapper: smoothing, deadzones and note edge detection."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._smoothed: dict[str, dict[str, float]] = {}
        self._notes: dict[str, dict[str, bool]] = {}

    def map(self, label: str, default_channel: int, hand) -> list[tuple[str, mido.Message]]:
        values = extract_values(hand, self.cfg)
        out: list[tuple[str, mido.Message]] = []

        for key, value in values.items():
            signal = effective_signal(key, self.cfg)
            if not signal.enabled:
                continue
            channel = signal_channel(key, self.cfg, default_channel)

            if signal.kind == "note":
                notes = self._notes.setdefault(label, {})
                active = notes.get(key, False)
                if bool(value) != active:
                    notes[key] = bool(value)
                    msg = mido.Message(
                        "note_on" if value else "note_off",
                        channel=channel - 1,
                        note=signal.number,
                        velocity=100 if value else 0,
                    )
                    out.append((f"{label}:note:{signal.number}", msg))
                continue

            state = self._smoothed.setdefault(label, {})
            previous = state.get(key)
            raw = float(value)
            # For circular signals, unwrap the raw value to the branch closest
            # to the previous EMA. Otherwise crossing -pi/+pi would make the
            # smoothing sweep through the whole CC range (0 <-> 127).
            if previous is not None and key in ANGLE_SIGNALS:
                raw = min((raw - 1.0, raw, raw + 1.0), key=lambda candidate: abs(candidate - previous))
            current = raw if previous is None else previous + self.cfg.smoothing * (raw - previous)
            state[key] = current
            if previous is not None and abs(current - previous) < self.cfg.deadzone:
                continue
            # Emit a value in [0, 1) for circular signals; keep the unwrapped
            # value as state so the next frame can still unwrap correctly.
            emitted = current % 1.0 if key in ANGLE_SIGNALS else current

            if signal.kind == "cc":
                msg = mido.Message(
                    "control_change",
                    channel=channel - 1,
                    control=signal.number,
                    value=int(round(emitted * 127)),
                )
            elif signal.kind == "pitch":
                msg = mido.Message(
                    "pitchwheel",
                    channel=channel - 1,
                    pitch=int(round((current * 2.0 - 1.0) * 8191)),
                )
            elif signal.kind == "pressure":
                msg = mido.Message(
                    "aftertouch", channel=channel - 1, value=int(round(current * 127))
                )
            else:
                raise ValueError(f"unknown signal kind: {signal.kind}")

            out.append((f"{label}:{signal.kind}:{signal.number}", msg))

        return out

    def release(self, label: str, default_channel: int) -> list[tuple[str, mido.Message]]:
        """Send note-off for every note currently held by a hand."""
        out = []
        for key, active in self._notes.get(label, {}).items():
            if not active:
                continue
            signal = effective_signal(key, self.cfg)
            if not signal.enabled:
                continue
            channel = signal_channel(key, self.cfg, default_channel)
            out.append(
                (
                    f"{label}:note:{signal.number}",
                    mido.Message(
                        "note_off",
                        channel=channel - 1,
                        note=signal.number,
                        velocity=0,
                    ),
                )
            )
            self._notes[label][key] = False
        return out
