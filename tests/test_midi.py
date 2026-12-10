"""Tests for MIDI output handling (no real MIDI ports required)."""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from leap2midi.config import Config
from leap2midi.midi import MidiHub


class FakePort:
    def __init__(self, name: str, fail_send: bool = False):
        self.name = name
        self.closed = False
        self.fail_send = fail_send
        self.sent: list[object] = []

    def send(self, msg) -> None:
        if self.fail_send:
            raise OSError("device disconnected")
        self.sent.append(msg)

    def close(self) -> None:
        self.closed = True


class MidiHubTests(unittest.TestCase):
    def test_rolls_back_ports_opened_before_a_failure(self):
        first = FakePort("first")
        cfg = Config(ports=["first", "missing"])

        def open_output(name, **_kwargs):
            if name == "missing":
                raise RuntimeError("cannot open")
            return first

        with (
            patch("leap2midi.midi.mido.get_output_names", return_value=["first", "missing"]),
            patch("leap2midi.midi.mido.open_output", side_effect=open_output),
        ):
            with self.assertRaises(RuntimeError):
                MidiHub(cfg)
        self.assertTrue(first.closed)

    def test_ambiguous_partial_port_name_is_rejected(self):
        cfg = Config(ports=["Port"])
        with patch(
            "leap2midi.midi.mido.get_output_names",
            return_value=["Port 1", "Port 10"],
        ):
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                MidiHub(cfg)

    def test_exact_name_wins_over_partial_matches(self):
        port = FakePort("Port 1")
        cfg = Config(ports=["Port 1"])
        with (
            patch(
                "leap2midi.midi.mido.get_output_names",
                return_value=["Port 1", "Port 10"],
            ),
            patch("leap2midi.midi.mido.open_output", return_value=port),
        ):
            hub = MidiHub(cfg)
        self.assertEqual(hub.descriptions, ["port 'Port 1'"])
        hub.close()
        self.assertTrue(port.closed)

    def test_partial_name_does_not_match_longer_port_number(self):
        port = FakePort("Midi:Port 1 1:0")
        opened: list[str] = []

        def open_output(name, **_kwargs):
            opened.append(name)
            return port

        cfg = Config(ports=["Port 1"])
        with (
            patch(
                "leap2midi.midi.mido.get_output_names",
                return_value=["Midi:Port 1 1:0", "Midi:Port 10 1:9"],
            ),
            patch("leap2midi.midi.mido.open_output", side_effect=open_output),
        ):
            MidiHub(cfg)
        self.assertEqual(opened, ["Midi:Port 1 1:0"])

    def test_send_errors_are_rate_limited(self):
        port = FakePort("dead", fail_send=True)
        cfg = Config(ports=["dead"])
        with (
            patch("leap2midi.midi.mido.get_output_names", return_value=["dead"]),
            patch("leap2midi.midi.mido.open_output", return_value=port),
        ):
            hub = MidiHub(cfg)
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                for _ in range(20):
                    hub.send(object())
            hub.close()
        self.assertEqual(stderr.getvalue().count("MIDI send failed"), 1)


if __name__ == "__main__":
    unittest.main()
