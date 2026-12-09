"""Configuration loading and validation for leap2midi.

There are deliberately *no* default MIDI destinations: ports must be supplied
either in the config file or on the command line. With no ports configured the
app runs in monitor-only mode and sends no MIDI.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def default_config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "leap2midi" / "config.toml"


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
        }
    )
    smoothing: float = 0.35
    deadzone: float = 0.01
    max_hz: int = 100
    signals: dict[str, dict[str, Any]] = field(default_factory=dict)
    debug: bool = False

    def validate(self) -> None:
        for name in ("channel_left", "channel_right"):
            value = getattr(self, name)
            if not 1 <= value <= 16:
                raise ValueError(f"{name} must be between 1 and 16, got {value}")
        if not self.hands or any(h not in {"L", "R"} for h in self.hands):
            raise ValueError("midi.hands must be a non-empty list of 'L' and/or 'R'")
        if self.mode not in {"Desktop", "HMD", "ScreenTop"}:
            raise ValueError(
                f"tracker.mode must be Desktop, HMD or ScreenTop, got {self.mode!r}"
            )
        for key, override in self.signals.items():
            for name in ("cc", "note"):
                if name in override:
                    number = int(override[name])
                    if not 0 <= number <= 127:
                        raise ValueError(f"signals.{key}.{name} must be 0..127, got {number}")
            if "channel" in override:
                channel = int(override["channel"])
                if not 1 <= channel <= 16:
                    raise ValueError(f"signals.{key}.channel must be 1..16, got {channel}")
        if not 0.0 <= self.smoothing <= 1.0:
            raise ValueError("smoothing must be between 0 and 1")
        if self.deadzone < 0.0:
            raise ValueError("deadzone must be non-negative")
        if self.max_hz < 1:
            raise ValueError("max_hz must be at least 1")
        if not 0.0 <= self.min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0 and 1")
        for key, bounds in self.limits.items():
            if len(bounds) != 2 or bounds[1] <= bounds[0]:
                raise ValueError(f"limits.{key} must be [min, max] with max > min")


def _as_bounds(value: Any) -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return (float(value[0]), float(value[1]))
    raise ValueError(f"expected [min, max], got {value!r}")


def load_config(path: Path | None = None) -> Config:
    """Load a TOML config file, falling back to defaults when absent."""
    cfg = Config()
    path = path or default_config_path()
    if not path.exists():
        return cfg

    with path.open("rb") as fh:
        raw = tomllib.load(fh)

    midi = raw.get("midi", {})
    if "ports" in midi:
        cfg.ports = [str(p) for p in midi["ports"]]
    if "virtual" in midi:
        cfg.virtual_ports = [str(p) for p in midi["virtual"]]
    if "hands" in midi:
        cfg.hands = [str(h).upper() for h in midi["hands"]]
    for key in ("channel_left", "channel_right"):
        if key in midi:
            setattr(cfg, key, int(midi[key]))

    tracker = raw.get("tracker", {})
    if "mode" in tracker:
        cfg.mode = str(tracker["mode"])
    if "min_confidence" in tracker:
        cfg.min_confidence = float(tracker["min_confidence"])

    processing = raw.get("processing", {})
    for key in ("smoothing", "deadzone", "max_hz"):
        if key in processing:
            setattr(cfg, key, processing[key])
    cfg.smoothing = float(cfg.smoothing)
    cfg.deadzone = float(cfg.deadzone)
    cfg.max_hz = int(cfg.max_hz)

    if "limits" in raw:
        for key, value in raw["limits"].items():
            cfg.limits[key] = _as_bounds(value)

    if "signals" in raw:
        for key, value in raw["signals"].items():
            if isinstance(value, dict):
                cfg.signals[key] = dict(value)

    if "debug" in raw:
        cfg.debug = bool(raw["debug"])

    cfg.validate()
    return cfg
