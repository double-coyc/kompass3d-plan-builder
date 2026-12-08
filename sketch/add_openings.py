# -*- coding: utf-8 -*-
"""Проёмы 10 этажа строго по эскизу Minecraft.

Легенда эскиза (2 блока = 1 м):
  * 2 красных блока  — дверь 1 м;
  * 2 жёлтых блока   — окно 1 м;
  * мерить по внутренним розовым стрелкам (внутренние контуры комнат).

Пиксельные координаты внутренних контуров комнат и блоков сняты с
``эскиз 10 этаж.png``. Доля вдоль стены комнаты переносится на размер
комнаты из плана, поэтому проёмы стоят там же, где на эскизе.

Сетка 42 x 30, Г-образный контур, стены 300 мм.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "floor_10_sketch.json"

DOOR = 1000.0
WINDOW = 1000.0


def span(center: float, width: float) -> tuple[float, float]:
    return center - width / 2.0, center + width / 2.0


def main() -> int:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    rooms = {room["id"]: room for room in config["rooms"]}

    def room(key: str):
        return rooms[key]["rect"]

    openings: list[dict] = []

    # --- двери: красные блоки эскиза, доля вдоль стены комнаты ---
    doors = [
        # name, wall, coord, room, fraction от левого края/верха, side
        ("door_1001", "h", 23000, "office_1", 0.5886, "up"),
        ("door_1002", "h", 24000, "office_2", 0.5000, "up"),
        ("door_1003", "h", 24500, "office_3", 0.5000, "up"),
        ("door_1004", "h", 25000, "office_4", 0.5000, "up"),
        ("door_1005", "h", 25000, "office_5", 0.5000, "up"),
        # правое крыло: двери на север, в холл
        ("door_1008", "h", 16000, "office_8", 0.5000, "down"),
        ("door_1007", "h", 16000, "office_7", 0.5000, "down"),
        ("door_1006", "h", 16000, "office_6", 0.5000, "down"),
        ("door_toilet", "h", 15500, "toilet", 0.5000, "down"),
        # левая нога: двери на восток, в холл
        ("door_1009", "v", 8000, "office_9", 0.4479, "left"),
        ("door_1010", "v", 8000, "office_10", 0.4441, "left"),
    ]
    for name, wall, coord, room_key, fraction, side in doors:
        x1, y1, x2, y2 = room(room_key)
        if wall == "h":
            center = x1 + fraction * (x2 - x1)
        else:
            coord = x2
            center = y2 - fraction * (y2 - y1)
        start, end = span(center, DOOR)
        openings.append({
            "id": name, "wall": wall, "coord": coord,
            "start": start, "end": end,
            "kind": "door", "hinge": "start", "side": side,
        })

    # --- окна: жёлтые блоки эскиза ---
    windows: list[tuple[str, float, float, float]] = []  # wall, coord, center, width

    # Северный фасад (y = 30000): комнаты 1-4 по два окна, комната 5 — одно.
    north = {
        "office_1": (0.2343, 0.9428),
        "office_2": (0.1863, 0.8137),
        "office_3": (0.1413, 0.8587),
        "office_4": (0.1649, 0.8351),
        "office_5": (0.5000,),
    }
    for key, fractions in north.items():
        x1, _y1, x2, _y2 = room(key)
        for fraction in fractions:
            windows.append(("h", 30000.0, x1 + fraction * (x2 - x1), WINDOW))

    # Западный фасад (x = 0): комнаты 9 и 10 по два окна.
    west = {
        "office_9": (0.2257, 0.7813),
        "office_10": (0.2203, 0.7797),
    }
    for key, fractions in west.items():
        _x1, y1, _x2, y2 = room(key)
        for fraction in fractions:
            windows.append(("v", 0.0, y2 - fraction * (y2 - y1), WINDOW))

    # Южный фасад правого крыла (y = 11500): комнаты 6-8.
    for key in ("office_6", "office_7", "office_8"):
        x1, _y1, x2, _y2 = room(key)
        windows.append(("h", 11500.0, (x1 + x2) / 2.0, WINDOW))

    # Южный фасад (y = 0): комната 10.
    x1, _y1, x2, _y2 = room("office_10")
    windows.append(("h", 0.0, x1 + 0.5386 * (x2 - x1), WINDOW))

    for index, (wall, coord, center, width) in enumerate(windows, start=1):
        start, end = span(center, width)
        openings.append({
            "id": f"window_{index:02d}", "wall": wall, "coord": coord,
            "start": start, "end": end, "kind": "window",
        })

    config["openings"] = openings
    CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(f"Дверей: {len(doors)}, окон: {len(windows)}, всего: {len(openings)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
