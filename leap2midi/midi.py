"""MIDI output handling. No port is opened unless explicitly configured."""

from __future__ import annotations

import sys
import time
from typing import Any

import mido

from .config import Config

# A dead port must not flood stderr on every flush (up to max_hz times/sec).
ERROR_INTERVAL = 1.0


class MidiHub:
    """Fan a message out to every configured real and virtual port."""

    def __init__(self, cfg: Config):
        self._ports: list[Any] = []
        self._descriptions: list[str] = []
        self._last_error: dict[str, float] = {}
        available = mido.get_output_names()

        try:
            for name in cfg.ports:
                port = self._open_named(name, available)
                self._ports.append(port)
                self._descriptions.append(f"port {port.name!r}")

            for name in cfg.virtual_ports:
                port = mido.open_output(name, virtual=True)
                self._ports.append(port)
                self._descriptions.append(f"virtual port {name!r}")
        except Exception:
            # Do not leak the ports that were opened before the failure.
            self.close()
            raise

    @staticmethod
    def _open_named(name: str, available: list[str]):
        needle = name.lower()
        matches = [candidate for candidate in available if needle in candidate.lower()]
        if not matches:
            raise ValueError(
                f"MIDI output port {name!r} not found. Available: "
                + (", ".join(repr(p) for p in available) or "(none)")
            )
        if name in matches:
            return mido.open_output(name)

        def ends_on_boundary(candidate: str) -> bool:
            """Avoid matching 'Port 1' against 'Port 10'."""
            lower = candidate.lower()
            index = lower.find(needle)
            while index != -1:
                end = index + len(needle)
                if end == len(lower) or not lower[end].isalnum():
                    return True
                index = lower.find(needle, index + 1)
            return False

        token_matches = [candidate for candidate in matches if ends_on_boundary(candidate)]
        if len(token_matches) > 1:
            raise ValueError(
                f"MIDI output port {name!r} is ambiguous; matches: "
                + ", ".join(repr(p) for p in token_matches)
            )
        # A single word-boundary match wins; otherwise keep RtMidi's legacy
        # behaviour of opening the first substring match.
        chosen = token_matches[0] if token_matches else matches[0]
        return mido.open_output(chosen)

    @property
    def descriptions(self) -> list[str]:
        return self._descriptions

    def send(self, msg) -> None:
        for port in self._ports:
            try:
                port.send(msg)
            except Exception as exc:  # one bad port must not silence the others
                label = str(getattr(port, "name", port))
                now = time.monotonic()
                if now - self._last_error.get(label, 0.0) >= ERROR_INTERVAL:
                    print(f"MIDI send failed on {label!r}: {exc}", file=sys.stderr)
                    self._last_error[label] = now

    def close(self) -> None:
        for port in self._ports:
            try:
                port.close()
            except Exception as exc:
                print(f"MIDI close failed on {getattr(port, 'name', port)!r}: {exc}", file=sys.stderr)
        self._ports.clear()


def list_ports() -> list[str]:
    return mido.get_output_names()
