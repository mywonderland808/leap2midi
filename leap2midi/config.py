"""Configuration loading and validation for leap2midi.

There are deliberately *no* default MIDI destinations: ports must be supplied
either in the config file or on the command line. With no ports configured the
app runs in monitor-only mode and sends no MIDI.

Callers must invoke :meth:`Config.validate` after applying CLI overrides;
:func:`load_config` intentionally only parses and coerces values.
"""

from __future__ import annotations

import math
import os
import tomllib
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOP_LEVEL_KEYS = {"midi", "tracker", "processing", "limits", "signals", "debug"}
MIDI_KEYS = {"ports", "virtual", "hands", "channel_left", "channel_right"}
TRACKER_KEYS = {"mode", "min_confidence"}
PROCESSING_KEYS = {"smoothing", "deadzone", "max_hz"}
LIMIT_KEYS = {"x", "y", "z", "speed", "roll", "pitch", "yaw"}


def default_config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "leap2midi" / "config.toml"


def _warn_unknown(section: str, unknown: set[str], known: set[str]) -> None:
    for key in sorted(unknown - known):
        warnings.warn(f"unknown config key {section}.{key}; ignoring", stacklevel=3)


def _as_str_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be a list of strings, got {value!r}")
    return list(value)


def _as_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    return value


def _as_float(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    return float(value)


@dataclass
class Config:
    ports: list[str] = field(default_factory=list)
    virtual_ports: list[str] = field(default_factory=list)
    hands: list[str] = field(default_factory=lambda: ["L", "R"])
    channel_left: int = 1
    channel_right: int = 2
    mode: str = "Desktop"
    min_confidence: float = 0.05
    limits: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {
            "x": (-200.0, 200.0),
            "y": (0.0, 400.0),
            "z": (-100.0, 100.0),
            "speed": (0.0, 2000.0),
            # Angles are in radians; the defaults span the full +/-pi circle.
            "roll": (-math.pi, math.pi),
            "pitch": (-math.pi, math.pi),
            "yaw": (-math.pi, math.pi),
        }
    )
    smoothing: float = 0.35
    deadzone: float = 0.01
    max_hz: int = 100
    signals: dict[str, dict[str, Any]] = field(default_factory=dict)
    debug: bool = False

    def validate(self) -> None:
        for name in ("channel_left", "channel_right"):
            value = _as_int(name, getattr(self, name))
            if not 1 <= value <= 16:
                raise ValueError(f"{name} must be between 1 and 16, got {value}")
        if not self.hands or any(h not in {"L", "R"} for h in self.hands):
            raise ValueError("midi.hands must be a non-empty list of 'L' and/or 'R'")
        if self.mode not in {"Desktop", "HMD", "ScreenTop"}:
            raise ValueError(
                f"tracker.mode must be Desktop, HMD or ScreenTop, got {self.mode!r}"
            )

        # Imported here to keep config -> mapping -> config acyclic.
        from .mapping import SIGNAL_BY_KEY

        for key, override in self.signals.items():
            if key not in SIGNAL_BY_KEY:
                raise ValueError(
                    f"unknown signal {key!r}; run 'leap2midi --list-signals' for valid keys"
                )
            if "enabled" in override and not isinstance(override["enabled"], bool):
                raise ValueError(f"signals.{key}.enabled must be true or false")
            for name in ("cc", "note"):
                if name in override:
                    number = _as_int(f"signals.{key}.{name}", override[name])
                    if not 0 <= number <= 127:
                        raise ValueError(f"signals.{key}.{name} must be 0..127, got {number}")
            if "number" in override:
                _as_int(f"signals.{key}.number", override["number"])
            if "channel" in override:
                channel = _as_int(f"signals.{key}.channel", override["channel"])
                if not 1 <= channel <= 16:
                    raise ValueError(f"signals.{key}.channel must be 1..16, got {channel}")

        self.smoothing = _as_float("smoothing", self.smoothing)
        self.deadzone = _as_float("deadzone", self.deadzone)
        self.max_hz = _as_int("max_hz", self.max_hz)
        self.min_confidence = _as_float("min_confidence", self.min_confidence)
        if not 0.0 <= self.smoothing <= 1.0:
            raise ValueError("smoothing must be between 0 and 1")
        if not 0.0 <= self.deadzone <= 1.0:
            raise ValueError("deadzone must be between 0 and 1")
        if self.max_hz < 1:
            raise ValueError("max_hz must be at least 1")
        if not 0.0 <= self.min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0 and 1")
        for key, bounds in self.limits.items():
            if len(bounds) != 2 or bounds[1] <= bounds[0]:
                raise ValueError(f"limits.{key} must be [min, max] with max > min")


def _as_bounds(value: Any, label: str = "limits") -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return (float(value[0]), float(value[1]))
        except (TypeError, ValueError):
            pass
    raise ValueError(f"{label} must be [min, max] with two numbers, got {value!r}")


def load_config(path: Path | None = None) -> Config:
    """Load and coerce a TOML config file, falling back to defaults if absent."""
    cfg = Config()
    path = path or default_config_path()
    if not path.exists():
        return cfg

    with path.open("rb") as fh:
        raw = tomllib.load(fh)

    _warn_unknown("config", set(raw), TOP_LEVEL_KEYS)

    midi = raw.get("midi", {})
    _warn_unknown("midi", set(midi), MIDI_KEYS)
    if "ports" in midi:
        cfg.ports = _as_str_list(midi["ports"], "midi.ports")
    if "virtual" in midi:
        cfg.virtual_ports = _as_str_list(midi["virtual"], "midi.virtual")
    if "hands" in midi:
        cfg.hands = [item.upper() for item in _as_str_list(midi["hands"], "midi.hands")]
    for key in ("channel_left", "channel_right"):
        if key in midi:
            setattr(cfg, key, _as_int(f"midi.{key}", midi[key]))

    tracker = raw.get("tracker", {})
    _warn_unknown("tracker", set(tracker), TRACKER_KEYS)
    if "mode" in tracker:
        cfg.mode = str(tracker["mode"])
    if "min_confidence" in tracker:
        cfg.min_confidence = _as_float("tracker.min_confidence", tracker["min_confidence"])

    processing = raw.get("processing", {})
    _warn_unknown("processing", set(processing), PROCESSING_KEYS)
    if "smoothing" in processing:
        cfg.smoothing = _as_float("processing.smoothing", processing["smoothing"])
    if "deadzone" in processing:
        cfg.deadzone = _as_float("processing.deadzone", processing["deadzone"])
    if "max_hz" in processing:
        cfg.max_hz = _as_int("processing.max_hz", processing["max_hz"])

    limits = raw.get("limits", {})
    _warn_unknown("limits", set(limits), LIMIT_KEYS)
    for key, value in limits.items():
        cfg.limits[key] = _as_bounds(value, f"limits.{key}")

    signals = raw.get("signals", {})
    for key, value in signals.items():
        if isinstance(value, dict):
            cfg.signals[key] = dict(value)
        else:
            raise ValueError(f"signals.{key} must be a table")

    if "debug" in raw:
        if not isinstance(raw["debug"], bool):
            raise ValueError("debug must be true or false")
        cfg.debug = raw["debug"]

    return cfg
