# -*- coding: utf-8 -*-
"""Расчётные отчёты и размещение вида на листе.

Модуль не обращается к КОМПАС и может использоваться для ``validate``/``reports``
на любой машине.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .geometry import Bounds, build_elevator_geometry, build_stair_geometry
from .schema import FloorConfig, Room, workplaces_for_room


@dataclass(frozen=True)
class ViewPlacement:
    x: float
    y: float
    scale: float
    sheet_width: float
    sheet_height: float

    @property
    def scale_text(self) -> str:
        return f"1:{int(round(1.0 / self.scale))}"


def compute_view(config: FloorConfig, bounds: Bounds | None = None) -> ViewPlacement:
    """Положение начала координат вида на листе (мм бумаги).

    Если ``view.x``/``view.y`` не заданы, план автоматически центрируется по
    листу.  Это воспроизводит положение эталонного чертежа на A1.
    """
    if bounds is None:
        bounds = Bounds.from_rooms(config.rooms)
    sheet_w, sheet_h = config.sheet.paper_size
    scale = config.scale

    x = config.view.x
    if x is None:
        x = (sheet_w - bounds.width * scale) / 2.0 - bounds.x_min * scale
    y = config.view.y
    if y is None:
        y = (sheet_h - bounds.height * scale) / 2.0 - bounds.y_min * scale
    return ViewPlacement(float(x), float(y), scale, sheet_w, sheet_h)


def layout_warnings(config: FloorConfig, view: ViewPlacement,
                    bounds: Bounds | None = None) -> list[str]:
    """Предупреждает, если план/размеры/заголовок выходят за лист."""
    if bounds is None:
        bounds = Bounds.from_rooms(config.rooms)
    warnings: list[str] = []
    margin = 10.0
    left = view.x + bounds.x_min * view.scale
    right = view.x + bounds.x_max * view.scale
    bottom = view.y + bounds.y_min * view.scale
    top = view.y + bounds.y_max * view.scale
    # Запас под размерные линии и подписи: ~45 мм бумаги с каждой стороны.
    pad = 45.0
    if left - pad < margin or right + pad > view.sheet_width - margin:
        warnings.append(
            "layout: план с размерными линиями не помещается по ширине листа "
            f"{view.sheet_width:.0f} мм при масштабе {view.scale_text}; "
            "уменьшите масштаб или выберите больший формат"
        )
    if bottom - pad < margin or top + pad > view.sheet_height - margin:
        warnings.append(
            "layout: план с размерными линиями не помещается по высоте листа "
            f"{view.sheet_height:.0f} мм при масштабе {view.scale_text}; "
            "уменьшите масштаб или выберите больший формат"
        )
    return warnings


def _room_size_m(room: Room) -> list[float]:
    return [round(room.rect.width / 1000.0, 2), round(room.rect.height / 1000.0, 2)]


def calculation_report(config: FloorConfig) -> dict[str, Any]:
    """JSON-отчёт по площадям и рабочим местам.

    РМ считаются только для помещений с ``is_workroom: true``; остальные
    перечислены с ``N_max = 0`` и ``RM = 0`` и не входят в итог.
    """
    rooms: list[dict[str, Any]] = []
    total_area = 0.0
    workroom_area = 0.0
    n_max_total = 0
    rm_total = 0
    sockets_total = 0
    ports_total = 0
    workrooms_count = 0

    for room in config.rooms:
        area_m2 = room.rect.area_m2
        n_max, rm = workplaces_for_room(config, room)
        total_area += area_m2
        if room.is_workroom:
            workrooms_count += 1
            workroom_area += area_m2
            n_max_total += n_max
            rm_total += rm
            sockets_total += rm
            ports_total += rm * 2
        rooms.append({
            "id": room.id,
            "name": room.name,
            "kind": room.kind,
            "is_workroom": room.is_workroom,
            "rect_mm": [round(v, 3) for v in room.rect.as_list],
            "size_m": _room_size_m(room),
            "area_m2": round(area_m2, 2),
            "N_max": n_max,
            "RM": rm,
            "sockets": rm,
            "ports": rm * 2,
        })

    report: dict[str, Any] = {
        "project": config.project,
        "floor": config.floor,
        "units": "mm",
        "scale": config.scale_text,
        "formula": {
            "N_max": "floor(area_m2 / area_per_workplace_m2)",
            "RM": "floor(area_m2 / (area_per_workplace_m2 * k)), "
                  "k = 2 при S < 80, 4 при S > 130, иначе 3",
            "sockets": "1 сдвоенная розетка RJ-45 (2 порта) на рабочее место",
        },
        "workplace_rules": {
            "area_per_workplace_m2": config.workplace.area_per_workplace_m2,
            "workplaces_per_group": config.workplace.workplaces_per_group,
        },
        "rooms": rooms,
        "totals": {
            "rooms_count": len(config.rooms),
            "workrooms_count": workrooms_count,
            "total_area_m2": round(total_area, 2),
            "workroom_area_m2": round(workroom_area, 2),
            "N_max_total": n_max_total,
            "RM_total": rm_total,
            "sockets_total": sockets_total,
            "ports_total": ports_total,
        },
    }

    stair = build_stair_geometry(config)
    if stair is not None:
        report["stair"] = {
            "required_steps": stair.required_steps,
            "total_steps": stair.total_steps,
            "steps_per_flight": stair.steps_per_flight,
            "actual_riser_mm": round(stair.actual_riser_mm, 1),
            "actual_tread_mm": round(stair.actual_tread_mm, 1),
            "direction": stair.direction,
        }
    elevator = build_elevator_geometry(config)
    if elevator is not None:
        report["elevator"] = {
            "rect_mm": [round(v, 3) for v in elevator.rect.as_list],
            "door_side": elevator.door_side,
            "door_width_mm": round(elevator.door_end - elevator.door_start, 1),
        }
    if config.metadata:
        report["metadata"] = config.metadata
    return report


def coords_report(config: FloorConfig, view: ViewPlacement | None = None) -> dict[str, Any]:
    """JSON-отчёт с координатами центров помещений (модель и лист)."""
    if view is None:
        view = compute_view(config)
    rooms: list[dict[str, Any]] = []
    for room in config.rooms:
        cx, cy = room.rect.center
        rooms.append({
            "id": room.id,
            "name": room.name,
            "kind": room.kind,
            "is_workroom": room.is_workroom,
            "rect_mm": [round(v, 3) for v in room.rect.as_list],
            "center_mm": [round(cx, 3), round(cy, 3)],
            "center_paper_mm": [
                round(view.x + cx * view.scale, 3),
                round(view.y + cy * view.scale, 3),
            ],
        })

    report: dict[str, Any] = {
        "project": config.project,
        "floor": config.floor,
        "scale": config.scale_text,
        "units": "mm",
        "view": {
            "x": round(view.x, 3),
            "y": round(view.y, 3),
            "scale": view.scale,
            "sheet": {
                "format": config.sheet.format,
                "orientation": config.sheet.orientation,
                "width_mm": round(view.sheet_width, 3),
                "height_mm": round(view.sheet_height, 3),
            },
        },
        "rooms": rooms,
    }

    stair = build_stair_geometry(config)
    if stair is not None:
        cx, cy = stair.rect.center
        report["stair"] = {
            "rect_mm": [round(v, 3) for v in stair.rect.as_list],
            "center_mm": [round(cx, 3), round(cy, 3)],
            "center_paper_mm": [
                round(view.x + cx * view.scale, 3),
                round(view.y + cy * view.scale, 3),
            ],
        }
    elevator = build_elevator_geometry(config)
    if elevator is not None:
        cx, cy = elevator.rect.center
        report["elevator"] = {
            "rect_mm": [round(v, 3) for v in elevator.rect.as_list],
            "center_mm": [round(cx, 3), round(cy, 3)],
            "center_paper_mm": [
                round(view.x + cx * view.scale, 3),
                round(view.y + cy * view.scale, 3),
            ],
        }
    if config.metadata:
        report["metadata"] = config.metadata
    return report


def write_json(path: str | Path, data: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path
