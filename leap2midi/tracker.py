"""Thin wrapper around the vendored LeapC Python bindings."""

from __future__ import annotations

from typing import Callable

import leap


class _FrameListener(leap.Listener):
    def __init__(self, on_frame: Callable[[list[tuple[str, object]]], None]):
        super().__init__()
        self._on_frame = on_frame

    def on_tracking_event(self, event):
        hands = []
        for hand in event.hands:
            label = "L" if hand.type == leap.HandType.Left else "R"
            hands.append((label, hand))
        self._on_frame(hands)


class LeapTracker:
    """Open a LeapC connection and forward tracking frames to ``on_frame``."""

    def __init__(
        self,
        on_frame: Callable[[list[tuple[str, object]]], None],
        mode: str = "Desktop",
        timeout: float = 10.0,
    ):
        self._mode = mode
        self._timeout = timeout
        self.connection = leap.Connection()
        self.connection.add_listener(_FrameListener(on_frame))

    def start(self) -> None:
        try:
            self.connection.connect(timeout=self._timeout)
            self.connection.set_tracking_mode(leap.TrackingMode[self._mode])
        except Exception as exc:
            try:
                self.connection.disconnect()
            except Exception:
                pass
            if isinstance(exc, KeyError):
                raise ValueError(
                    f"unknown tracking mode {self._mode!r}; "
                    f"available: {', '.join(m.name for m in leap.TrackingMode)}"
                ) from exc
            raise RuntimeError(f"could not start tracking: {exc}") from exc

    def stop(self) -> None:
        """Disconnect; safe to call more than once or after a failed start."""
        try:
            self.connection.disconnect()
        except Exception:
            pass
