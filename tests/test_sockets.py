import unittest
from pathlib import Path

from kompas_plan_builder.geometry import build_socket_geometry
from kompas_plan_builder.reports import calculation_report
from kompas_plan_builder.schema import load_config


class TestSockets(unittest.TestCase):
    def setUp(self):
        example = Path(__file__).parent.parent / "examples" / "floor_13" / "floor_13.json"
        if not example.exists():
            self.skipTest("Файл примера не найден")
        self.config = load_config(example)
        self.sockets = build_socket_geometry(self.config)

    def test_floor_13_sockets(self):
        # Таблица 2.3 методички: 1301–1304 по 6, 1305–1308 по 3, 1309–1310 по 7.
        self.assertEqual(len(self.sockets), 50)
        by_room: dict[str, int] = {}
        for socket in self.sockets:
            by_room[socket.room_id] = by_room.get(socket.room_id, 0) + 1
        expected = {
            "office_1": 6, "office_2": 6, "office_3": 6, "office_4": 6,
            "office_5": 3, "office_6": 3, "office_7": 3, "office_8": 3,
            "office_9": 7, "office_10": 7,
        }
        self.assertEqual(by_room, expected)

    def test_ports_report(self):
        totals = calculation_report(self.config)["totals"]
        self.assertEqual(totals["RM_total"], 50)
        self.assertEqual(totals["sockets_total"], 50)
        self.assertEqual(totals["ports_total"], 100)

    def test_sockets_avoid_doors(self):
        # Розетки не должны попадать в дверные проёмы.
        for opening in self.config.openings:
            if opening.kind != "door":
                continue
            for socket in self.sockets:
                if opening.wall == "h" and abs(socket.y - opening.coord) < 200:
                    self.assertFalse(opening.start <= socket.x <= opening.end)
                if opening.wall == "v" and abs(socket.x - opening.coord) < 200:
                    self.assertFalse(opening.start <= socket.y <= opening.end)


if __name__ == "__main__":
    unittest.main()
