"""MIDI output handling. No port is opened unless explicitly configured."""

from __future__ import annotations

import sys
from typing import Any

import mido

from .config import Config


class MidiHub:
    """Fan a message out to every configured real and virtual port."""

    def __init__(self, cfg: Config):
        self._ports: list[Any] = []
        self._descriptions: list[str] = []
        available = mido.get_output_names()

        for name in cfg.ports:
            port = self._open_named(name, available)
            self._ports.append(port)
            self._descriptions.append(f"port {port.name!r}")

        for name in cfg.virtual_ports:
            port = mido.open_output(name, virtual=True)
            self._ports.append(port)
            self._descriptions.append(f"virtual port {name!r}")

    @staticmethod
    def _open_named(name: str, available: list[str]):
        # RtMidi accepts partial names, but give a useful error if nothing matches.
        if not any(name.lower() in candidate.lower() for candidate in available):
            raise ValueError(
                f"MIDI output port {name!r} not found. Available: "
                + (", ".join(repr(p) for p in available) or "(none)")
            )
        return mido.open_output(name)

    @property
    def descriptions(self) -> list[str]:
        return self._descriptions

    def send(self, msg) -> None:
        for port in self._ports:
            try:
                port.send(msg)
            except Exception as exc:  # one bad port must not silence the others
                print(f"MIDI send failed on {getattr(port, 'name', port)!r}: {exc}", file=sys.stderr)

    def close(self) -> None:
        for port in self._ports:
            port.close()
        self._ports.clear()


def list_ports() -> list[str]:
    return mido.get_output_names()
