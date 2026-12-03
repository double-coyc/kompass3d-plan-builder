# -*- coding: utf-8 -*-
"""Тесты валидации и парсинга JSON-схемы (schema.py)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kompas_plan_builder.schema import (
    ConfigError,
    FloorConfig,
    Rect,
    Room,
    load_config,
    parse_scale,
    validate_config,
    workplaces_for_room,
)


class TestParseScale(unittest.TestCase):
    def test_integer_input(self):
        self.assertEqual(parse_scale(100), 100)
        self.assertEqual(parse_scale(50), 50)

    def test_string_format(self):
        self.assertEqual(parse_scale("1:100"), 100)
        self.assertEqual(parse_scale("1:50"), 50)
        self.assertEqual(parse_scale(" 1 : 200 "), 200)

    def test_invalid_formats(self):
        with self.assertRaises(ConfigError):
            parse_scale("abc")
        with self.assertRaises(ConfigError):
            parse_scale("0:100")
        with self.assertRaises(ConfigError):
            parse_scale("-50")


class TestRect(unittest.TestCase):
    def test_dimensions_and_area(self):
        rect = Rect(0, 0, 9000, 6500)
        self.assertEqual(rect.width, 9000)
        self.assertEqual(rect.height, 6500)
        self.assertEqual(rect.area_mm2, 58_500_000)
        self.assertAlmostEqual(rect.area_m2, 58.5)
        self.assertEqual(rect.center, (4500, 3250))

    def test_from_value_list(self):
        rect = Rect.from_value([10, 20, 100, 200], "path")
        self.assertEqual(rect.x1, 10)
        self.assertEqual(rect.y2, 200)

    def test_from_value_dict(self):
        rect = Rect.from_value({"x1": 0, "y1": 0, "x2": 50, "y2": 50}, "path")
        self.assertEqual(rect.width, 50)

    def test_invalid_rect_throws(self):
        with self.assertRaises(ConfigError):
            Rect.from_value([100, 100, 50, 50], "path")


class TestWorkplaces(unittest.TestCase):
    def test_workroom_calculation(self):
        config = FloorConfig.from_dict({
            "project": "Test",
            "floor": 1,
            "workplace": {"area_per_workplace_m2": 4.5, "workplaces_per_group": 2},
            "rooms": [{"id": "r1", "name": "Кабинет", "rect": [0, 0, 9000, 6500], "is_workroom": True}],
        })
        room = config.rooms[0]
        n_max, rm = workplaces_for_room(config, room)
        self.assertEqual(n_max, 13)
        self.assertEqual(rm, 6)

    def test_non_workroom_returns_zero(self):
        config = FloorConfig.from_dict({
            "project": "Test",
            "floor": 1,
            "rooms": [{"id": "r1", "name": "Коридор", "rect": [0, 0, 9000, 6500], "is_workroom": False}],
        })
        n_max, rm = workplaces_for_room(config, config.rooms[0])
        self.assertEqual((n_max, rm), (0, 0))


class TestSchemaValidation(unittest.TestCase):
    def test_valid_minimal_config(self):
        data = {
            "project": "Тестовый проект",
            "floor": 13,
            "scale": "1:100",
            "rooms": [
                {"id": "r1", "name": "Помещение 1", "rect": [0, 0, 6000, 5000]},
                {"id": "r2", "name": "Помещение 2", "rect": [6000, 0, 12000, 5000]},
            ],
        }
        config = FloorConfig.from_dict(data)
        errors, _warnings = validate_config(config)
        self.assertEqual(errors, [])

    def test_overlapping_rooms_detected(self):
        data = {
            "project": "Пересечение",
            "floor": 1,
            "rooms": [
                {"id": "r1", "name": "П1", "rect": [0, 0, 6000, 5000]},
                {"id": "r2", "name": "П2", "rect": [5000, 0, 10000, 5000]},
            ],
        }
        config = FloorConfig.from_dict(data)
        errors, _ = validate_config(config)
        self.assertTrue(any("пересекаются" in e for e in errors))

    def test_duplicate_room_ids_detected(self):
        data = {
            "project": "Дубликаты",
            "floor": 1,
            "rooms": [
                {"id": "dup", "name": "П1", "rect": [0, 0, 6000, 5000]},
                {"id": "dup", "name": "П2", "rect": [6000, 0, 12000, 5000]},
            ],
        }
        config = FloorConfig.from_dict(data)
        errors, _ = validate_config(config)
        self.assertTrue(any("повторяющийся" in e for e in errors))


class TestLoadConfig(unittest.TestCase):
    def test_load_floor_13_example(self):
        example_path = Path(__file__).parent.parent / "examples" / "floor_13" / "floor_13.json"
        if not example_path.exists():
            self.skipTest("Файл примера не найден")
        config = load_config(example_path)
        self.assertEqual(config.floor, 13)
        self.assertEqual(len(config.rooms), 15)
        self.assertEqual(len(config.openings), 21)
        self.assertEqual(sum(op.kind == "window" for op in config.openings), 10)
        self.assertEqual(config.rooms[0].number, "1301")


if __name__ == "__main__":
    unittest.main()
