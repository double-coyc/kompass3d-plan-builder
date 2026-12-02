# -*- coding: utf-8 -*-
"""Тесты модулей отчётов и центрирования (reports.py)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kompas_plan_builder.reports import (
    calculation_report,
    compute_view,
    coords_report,
    layout_warnings,
    write_json,
)
from kompas_plan_builder.schema import FloorConfig


class TestReports(unittest.TestCase):
    def setUp(self):
        self.config = FloorConfig.from_dict({
            "project": "Отчётный проект",
            "floor": 2,
            "scale": "1:100",
            "sheet": {"format": "A2", "orientation": "landscape"},
            "workplace": {"area_per_workplace_m2": 4.5, "workplaces_per_group": 2},
            "rooms": [
                {
                    "id": "off1",
                    "name": "Офис 1",
                    "rect": [0, 0, 9000, 6500],
                    "is_workroom": True,
                },
                {
                    "id": "corr",
                    "name": "Коридор",
                    "rect": [0, 6500, 9000, 9500],
                    "is_workroom": False,
                },
            ],
        })

    def test_compute_view_auto_centering(self):
        view = compute_view(self.config)
        self.assertGreater(view.x, 0)
        self.assertGreater(view.y, 0)
        self.assertEqual(view.scale, 0.01)

    def test_calculation_report_totals(self):
        calc = calculation_report(self.config)
        totals = calc["totals"]
        self.assertEqual(totals["rooms_count"], 2)
        self.assertEqual(totals["workrooms_count"], 1)
        self.assertAlmostEqual(totals["workroom_area_m2"], 58.5)
        self.assertEqual(totals["N_max_total"], 13)
        self.assertEqual(totals["RM_total"], 6)

    def test_coords_report_structure(self):
        coords = coords_report(self.config)
        self.assertEqual(len(coords["rooms"]), 2)
        off = next(r for r in coords["rooms"] if r["id"] == "off1")
        self.assertEqual(off["center_mm"], [4500.0, 3250.0])

    def test_write_json_file_creation(self):
        calc = calculation_report(self.config)
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "sub" / "report.json"
            written = write_json(out_path, calc)
            self.assertTrue(written.exists())
            with written.open(encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["project"], "Отчётный проект")


if __name__ == "__main__":
    unittest.main()
