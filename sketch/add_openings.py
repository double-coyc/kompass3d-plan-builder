# -*- coding: utf-8 -*-
"""Проёмы 10 этажа строго по эскизу Minecraft.

Легенда эскиза (2 блока = 1 м):
  * 2 красных блока  — дверь 1 м;
  * 2 жёлтых блока   — окно 1 м;
  * мерить по внутренним розовым стрелкам (внутренние контуры комнат).

Пиксельные координаты внутренних контуров комнат и блоков сняты с
``эскиз 10 этаж.png``. Доля вдоль стены комнаты переносится на размер
комнаты из плана, поэтому проёмы стоят там же, где на эскизе.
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


def frac(center: float, start: float, end: float) -> float:
    """Доля центра блока внутри внутреннего контура комнаты."""
    return (center - start) / (end - start)


def main() -> int:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    rooms = {room["id"]: room for room in config["rooms"]}
    rect = {key: value["rect"] for key, value in rooms.items()}

    def room(key: str):
        return rect[key]

    openings: list[dict] = []

    # --- двери: красные блоки эскиза, доля вдоль стены комнаты ---
    doors = [
        # name, wall, coord, room, fraction от верха/левого края, side
        ("door_1001", "h", 23000, "office_1", 0.5886, "up"),   # 57..328 -> 216.5
        ("door_1002", "h", 24000, "office_2", 0.5000, "up"),   # 426..681 -> 553.5
        ("door_1003", "h", 24500, "office_3", 0.5000, "up"),   # 730..953 -> 841.5
        ("door_1004", "h", 25000, "office_4", 0.5000, "up"),   # 1003..1194 -> 1098.5
        ("door_1005", "h", 25000, "office_5", 0.5000, "up"),   # 1243..1338 -> 1290.5
        ("door_1008", "h", 12000, "office_8", 0.5000, "down"),  # 842..937 -> 889.5
        ("door_1007", "h", 12000, "office_7", 0.5000, "down"),  # 987..1082 -> 1034.5
        ("door_1006", "h", 12000, "office_6", 0.5000, "down"),  # 1131..1226 -> 1178.5
        ("door_toilet", "h", 11500, "toilet", 0.5000, "down"),  # 1275..1338 -> 1306.5
        ("door_1009", "v", 8000, "office_9", 0.4479, "left"),  # 593..737 -> 657.5
        ("door_1010", "v", 8000, "office_10", 0.4441, "left"),  # 786..929 -> 849.5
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

    # Северный фасад: комнаты 1-4 по два окна, комната 5 — одно.
    # Доли посчитаны по внутренним контурам комнат на эскизе.
    north = {
        "office_1": (0.2343, 0.9428),   # 57..328 -> 120.5 и 312.5
        "office_2": (0.1863, 0.8137),   # 426..681 -> 473.5 и 633.5
        "office_3": (0.1413, 0.8587),   # 730..953 -> 761.5 и 921.5
        "office_4": (0.1649, 0.8351),   # 1003..1194 -> 1034.5 и 1162.5
        "office_5": (0.5000,),          # 1243..1338 -> 1290.5
    }
    for key, fractions in north.items():
        x1, _y1, x2, _y2 = room(key)
        for fraction in fractions:
            windows.append(("h", 30000.0, x1 + fraction * (x2 - x1), WINDOW))

    # Западный фасад: комнаты 9 и 10 по два окна (доля от верха комнаты).
    west = {
        "office_9": (0.2257, 0.7813),   # 593..737 -> 625.5 и 705.5
        "office_10": (0.2203, 0.7797),  # 786..929 -> 817.5 и 897.5
    }
    for key, fractions in west.items():
        _x1, y1, _x2, y2 = room(key)
        for fraction in fractions:
            windows.append(("v", 0.0, y2 - fraction * (y2 - y1), WINDOW))

    # Восточный фасад: одно окно в комнате 5 (пиксели 48..176 -> 112.5).
    _x1, y1, x2, y2 = room("office_5")
    windows.append(("v", float(x2), y2 - 0.5039 * (y2 - y1), WINDOW))

    # Южный фасад: комнаты 6-8 (центр каждой комнаты) и комната 10.
    for key, coord in (("office_6", 7500.0), ("office_7", 7500.0),
                       ("office_8", 7500.0)):
        x1, _y1, x2, _y2 = room(key)
        windows.append(("h", coord, (x1 + x2) / 2.0, WINDOW))

    # Комната 10: низ плана, пиксели 57..264 -> 168.5.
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
