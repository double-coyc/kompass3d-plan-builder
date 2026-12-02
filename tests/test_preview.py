# -*- coding: utf-8 -*-
"""Тесты модулей построения SVG-превью (preview.py)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kompas_plan_builder.geometry import build_plan_geometry
from kompas_plan_builder.preview import render_svg
from kompas_plan_builder.reports import compute_view
from kompas_plan_builder.schema import FloorConfig


class TestPreview(unittest.TestCase):
    def test_render_svg_creates_file(self):
        config = FloorConfig.from_dict({
            "project": "Превью",
            "floor": 1,
            "scale": "1:100",
            "rooms": [
                {"id": "r1", "name": "Комната", "rect": [0, 0, 6000, 5000], "is_workroom": True}
            ],
        })
        plan = build_plan_geometry(config)
        view = compute_view(config, plan.bounds)
        with tempfile.TemporaryDirectory() as tmpdir:
            out_svg = Path(tmpdir) / "preview.svg"
            render_svg(config, plan, view, out_svg)
            self.assertTrue(out_svg.exists())
            content = out_svg.read_text(encoding="utf-8")
            self.assertIn("<svg", content)
            self.assertIn("Комната", content)


if __name__ == "__main__":
    unittest.main()
