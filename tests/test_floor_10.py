import unittest
from pathlib import Path

from kompas_plan_builder.geometry import build_socket_geometry
from kompas_plan_builder.reports import calculation_report
from kompas_plan_builder.schema import load_config, workplaces_for_room


class TestFloor10(unittest.TestCase):
    def setUp(self):
        example = Path(__file__).parent.parent / "examples" / "floor_10" / "floor_10.json"
        if not example.exists():
            self.skipTest("Файл примера не найден")
        self.config = load_config(example)

    def test_workplaces_match_table_2_2(self):
        # Таблица 2.2: 8, 6, 4, 3, 2, 2, 2, серверная 0, 4, 4 = 35.
        expected = {
            "office_1": 8, "office_2": 6, "office_3": 4, "office_4": 3,
            "office_5": 2, "office_6": 2, "office_7": 2, "server_8": 0,
            "office_9": 4, "office_10": 4,
        }
        actual = {
            room.id: workplaces_for_room(self.config, room)[1]
            for room in self.config.rooms if room.kind in ("room", "service")
        }
        self.assertEqual(actual, expected)

    def test_reports(self):
        totals = calculation_report(self.config)["totals"]
        self.assertEqual(totals["RM_total"], 35)
        self.assertEqual(totals["workroom_area_m2"], 354.0)
        self.assertEqual(totals["sockets_total"], 35)
        self.assertEqual(totals["ports_total"], 70)

    def test_sockets(self):
        sockets = build_socket_geometry(self.config)
        self.assertEqual(len(sockets), 35)
        self.assertFalse(any(s.room_id == "server_8" for s in sockets))


if __name__ == "__main__":
    unittest.main()
