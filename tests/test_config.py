"""Tests for configuration loading and validation."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from leap2midi.config import Config, default_config_path, load_config
from leap2midi.mapping import effective_signal, signal_channel


class ConfigTests(unittest.TestCase):
    def test_default_path_honours_xdg(self):
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/xdg-config"}):
            self.assertEqual(
                default_config_path(),
                Path("/tmp/xdg-config/leap2midi/config.toml"),
            )

    def test_load_config(self):
        content = """
[midi]
ports = ["Test MIDI Port"]
virtual = ["Leap2MIDI"]
hands = ["L"]
channel_left = 3
channel_right = 4
[tracker]
mode = "HMD"
min_confidence = 0.2
[processing]
smoothing = 0.8
deadzone = 0.02
max_hz = 60
[limits]
x = [-100.0, 100.0]
[signals.palm_x]
enabled = false
cc = 20
channel = 5
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(content, encoding="utf-8")
            cfg = load_config(path)
        self.assertEqual(cfg.ports, ["Test MIDI Port"])
        self.assertEqual(cfg.virtual_ports, ["Leap2MIDI"])
        self.assertEqual(cfg.hands, ["L"])
        self.assertEqual((cfg.channel_left, cfg.channel_right), (3, 4))
        self.assertEqual(cfg.mode, "HMD")
        self.assertEqual(cfg.limits["x"], (-100.0, 100.0))
        self.assertEqual(effective_signal("palm_x", cfg).number, 20)
        self.assertFalse(effective_signal("palm_x", cfg).enabled)
        self.assertEqual(signal_channel("palm_x", cfg, 3), 5)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            Config(channel_left=17).validate()
        with self.assertRaises(ValueError):
            Config(mode="Invalid").validate()
        with self.assertRaises(ValueError):
            Config(hands=[]).validate()
        with self.assertRaises(ValueError):
            Config(hands=["X"]).validate()
        with self.assertRaises(ValueError):
            Config(smoothing=2.0).validate()
        with self.assertRaises(ValueError):
            Config(signals={"palm_x": {"cc": 200}}).validate()
        with self.assertRaises(ValueError):
            Config(signals={"palm_x": {"channel": 99}}).validate()

    def test_load_config_rejects_wrong_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[midi]\nports = "NotAList"\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "list of strings"):
                load_config(path)

    def test_unknown_config_key_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text("[midi]\nchanel_left = 3\n", encoding="utf-8")
            with self.assertWarnsRegex(UserWarning, "unknown config key midi.chanel_left"):
                load_config(path)

    def test_unknown_signal_key_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown signal"):
            Config(signals={"palm_rol": {"cc": 3}}).validate()

    def test_enabled_must_be_a_boolean(self):
        cfg = Config(signals={"palm_x": {"enabled": "false"}})
        with self.assertRaisesRegex(ValueError, "enabled"):
            cfg.validate()
        with self.assertRaisesRegex(ValueError, "enabled"):
            effective_signal("palm_x", cfg)

    def test_deadzone_upper_bound(self):
        with self.assertRaisesRegex(ValueError, "deadzone"):
            Config(deadzone=2.0).validate()

    def test_signal_number_validation(self):
        cfg = Config(signals={"palm_x": {"cc": 200}})
        # effective_signal remains defensive even if validation was bypassed.
        with self.assertRaises(ValueError):
            effective_signal("palm_x", cfg)


if __name__ == "__main__":
    unittest.main()
