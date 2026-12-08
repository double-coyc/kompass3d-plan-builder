# -*- coding: utf-8 -*-
"""Проёмы 8 этажа строго по эскизу Minecraft.

Легенда эскиза (2 блока = 1 м):
  * 2 красных блока  — дверь 1 м;
  * 2 жёлтых блока   — окно 1 м.

Пиксельные координаты внутренних контуров комнат (розовая рамка) и блоков
сняты с ``эскиз 8 этаж.jpg``. Доля вдоль стены комнаты переносится на размер
комнаты из таблицы, поэтому проёмы стоят там же, где на эскизе.

Сетка 42 x 30, Г-образный контур, стены 300 мм, правое крыло x 21..36.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "floor_8_sketch.json"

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
        ("door_801", "h", 22500, "office_1", 0.5000, "up"),
        ("door_802", "h", 23500, "office_2", 0.5000, "up"),
        # правое крыло: двери на север, в холл
        ("door_808", "h", 15500, "office_8", 0.5000, "down"),
        ("door_807", "h", 15500, "office_7", 0.5000, "down"),
        ("door_toilet", "h", 15500, "toilet", 0.5700, "down"),
        # левая нога: двери на восток, в холл
        ("door_809", "v", 9000, "office_9", 0.5675, "left"),
        ("door_810", "v", 6000, "office_10", 0.5340, "left"),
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

    # Северный фасад (y = 30000): комнаты 1 и 2 по два окна.
    north = {
        "office_1": (0.2490, 0.7510),
        "office_2": (0.2660, 0.8260),
    }
    for key, fractions in north.items():
        x1, _y1, x2, _y2 = room(key)
        for fraction in fractions:
            windows.append(("h", 30000.0, x1 + fraction * (x2 - x1), WINDOW))

    # Западный фасад (x = 0): комната 1 — одно окно, комната 9 — два, 10 — одно.
    west = {
        "office_1": (0.4480,),
        # 809: стена делится пополам, окно — точно по центру каждой половины.
        "office_9": (0.2500, 0.7500),
        "office_10": (0.5340,),
    }
    for key, fractions in west.items():
        _x1, y1, _x2, y2 = room(key)
        for fraction in fractions:
            windows.append(("v", 0.0, y2 - fraction * (y2 - y1), WINDOW))

    # Южный фасад (y = 0): комната 10.
    x1, _y1, x2, _y2 = room("office_10")
    windows.append(("h", 0.0, x1 + 0.4850 * (x2 - x1), WINDOW))

    # Южный фасад правого крыла (y = 11500): комнаты 8 и 7, по центру.
    for key in ("office_8", "office_7"):
        x1, _y1, x2, _y2 = room(key)
        windows.append(("h", 11500.0, (x1 + x2) / 2.0, WINDOW))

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
