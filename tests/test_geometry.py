# -*- coding: utf-8 -*-
"""Тесты геометрического ядра (geometry.py)."""
from __future__ import annotations

import unittest

from kompas_plan_builder.geometry import (
    Bounds,
    build_plan_geometry,
    offset_loop,
    room_union_loops,
    shared_partition_segments,
    signed_area,
    validate_geometry,
)
from kompas_plan_builder.schema import FloorConfig, Rect, Room


class TestGeometryCore(unittest.TestCase):
    def test_room_union_loops_simple_rect(self):
        config = FloorConfig.from_dict({
            "project": "Test",
            "floor": 1,
            "rooms": [{"id": "r1", "name": "Комната", "rect": [0, 0, 10000, 5000]}],
        })
        loops = room_union_loops(config.rooms)
        self.assertEqual(len(loops), 1)
        area = signed_area(loops[0])
        self.assertAlmostEqual(area, 50_000_000.0)

    def test_offset_loop_expansion(self):
        loop = [(0.0, 0.0), (10000.0, 0.0), (10000.0, 5000.0), (0.0, 5000.0)]
        expanded = offset_loop(loop, 200.0)
        self.assertEqual(len(expanded), 4)
        area_orig = signed_area(loop)
        area_exp = signed_area(expanded)
        self.assertGreater(area_exp, area_orig)

    def test_shared_partition_between_adjacent_rooms(self):
        rooms = [
            Room(id="r1", name="П1", rect=Rect(0, 0, 5000, 5000)),
            Room(id="r2", name="П2", rect=Rect(5000, 0, 10000, 5000)),
        ]
        partitions = shared_partition_segments(rooms, thickness=100.0)
        self.assertEqual(len(partitions), 1)
        seg = partitions[0]
        self.assertEqual(seg.axis, "v")
        self.assertEqual(seg.coord, 5000.0)
        self.assertEqual((seg.start, seg.end), (0.0, 5000.0))

    def test_grouped_rooms_have_no_partition(self):
        rooms = [
            Room(id="r1", name="П1", rect=Rect(0, 0, 5000, 5000), group="corridor"),
            Room(id="r2", name="П2", rect=Rect(5000, 0, 10000, 5000), group="corridor"),
        ]
        partitions = shared_partition_segments(rooms, thickness=100.0)
        self.assertEqual(len(partitions), 0)

    def test_validate_geometry_valid_plan(self):
        config = FloorConfig.from_dict({
            "project": "Test",
            "floor": 1,
            "rooms": [
                {"id": "r1", "name": "П1", "rect": [0, 0, 8000, 6000]},
                {"id": "r2", "name": "П2", "rect": [8000, 0, 16000, 6000]},
            ],
            "openings": [
                {"id": "d1", "wall": "v", "coord": 8000, "start": 2000, "end": 2900, "side": "left"}
            ],
        })
        errors, warnings = validate_geometry(config)
        self.assertEqual(errors, [])

    def test_stair_outside_union_detected(self):
        config = FloorConfig.from_dict({
            "project": "Test",
            "floor": 1,
            "rooms": [{"id": "r1", "name": "П1", "rect": [0, 0, 10000, 10000]}],
            "stair_lift": {
                "stair": {
                    "rect": [20000, 0, 23000, 6000],  # Далеко за пределами комнаты
                    "direction": "vertical",
                    "flight_width": 1400,
                    "well": 100,
                    "landing_depth": 1200,
                }
            },
        })
        errors, _ = validate_geometry(config)
        self.assertTrue(any("stair_lift" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
