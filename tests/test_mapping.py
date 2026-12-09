"""Unit tests for the mapping layer (no hardware required)."""

from __future__ import annotations

import unittest

from leap2midi.config import Config
from leap2midi.mapping import HandMapper, extract_values


class Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class Quaternion:
    def __init__(self, w=1.0, x=0.0, y=0.0, z=0.0):
        self.w, self.x, self.y, self.z = w, x, y, z


class Bone:
    def __init__(self, prev, nxt):
        self.prev_joint = prev
        self.next_joint = nxt
        self.rotation = Quaternion()


class Digit:
    def __init__(self, extended=False):
        self.is_extended = extended
        self.metacarpal = Bone(Vector(0, 0, 0), Vector(0, 10, 0))
        self.proximal = Bone(Vector(0, 10, 0), Vector(0, 20, 0))
        self.intermediate = Bone(Vector(0, 20, 0), Vector(0, 30, 0))
        self.distal = Bone(Vector(0, 30, 0), Vector(0, 40, 0))


class Palm:
    def __init__(self):
        self.position = Vector(0, 200, 0)
        self.velocity = Vector(0, 0, 0)
        self.orientation = Quaternion()
        self.normal = Vector(0, 1, 0)
        self.direction = Vector(0, 0, -1)


class Hand:
    def __init__(self, extended=False):
        self.palm = Palm()
        self.digits = [Digit(extended) for _ in range(5)]
        self.pinch_strength = 0.5
        self.grab_strength = 0.25


class MappingTests(unittest.TestCase):
    def test_extract_values(self):
        cfg = Config()
        values = extract_values(Hand(), cfg)
        self.assertAlmostEqual(values["palm_x"], 0.5)
        self.assertAlmostEqual(values["palm_y"], 0.5)
        self.assertAlmostEqual(values["palm_z"], 0.5)
        self.assertAlmostEqual(values["pinch"], 0.5)
        self.assertAlmostEqual(values["grab"], 0.25)
        self.assertIn("finger_tip_x_thumb", values)
        self.assertFalse(values["finger_note_thumb"])

    def test_notes_are_edge_triggered_and_released(self):
        cfg = Config()
        cfg.smoothing = 1.0
        mapper = HandMapper(cfg)
        first = mapper.map("L", 1, Hand(extended=True))
        notes = [msg for _key, msg in first if msg.type == "note_on"]
        self.assertEqual(len(notes), 5)
        second = mapper.map("L", 1, Hand(extended=True))
        self.assertFalse([msg for _key, msg in second if msg.type in ("note_on", "note_off")])
        released = mapper.release("L", 1)
        self.assertEqual(len([msg for _key, msg in released if msg.type == "note_off"]), 5)

    def test_deadzone_suppresses_repeat_cc(self):
        cfg = Config()
        cfg.smoothing = 1.0
        cfg.deadzone = 0.01
        mapper = HandMapper(cfg)
        first = mapper.map("L", 1, Hand())
        self.assertTrue(any(msg.type == "control_change" for _key, msg in first))
        second = mapper.map("L", 1, Hand())
        self.assertFalse(any(msg.type == "control_change" for _key, msg in second))

    def test_signal_overrides(self):
        cfg = Config()
        cfg.signals["palm_x"] = {"enabled": False}
        mapper = HandMapper(cfg)
        messages = mapper.map("L", 1, Hand())
        self.assertFalse(any(msg.type == "control_change" and msg.control == 1 for _key, msg in messages))


if __name__ == "__main__":
    unittest.main()
