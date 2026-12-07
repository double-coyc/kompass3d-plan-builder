# -*- coding: utf-8 -*-
"""Загрузка и валидация JSON-конфига архитектурного плана.

Конфиг полностью описывает этаж: помещения (прямоугольники в миллиметрах),
проёмы, лестницу/лифт, формат листа, масштаб, толщины стен и правила расчёта
рабочих мест.  Код построения не содержит геометрии конкретного этажа.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EPS = 1e-6

SHEET_FORMATS: dict[str, tuple[float, float]] = {
    "A0": (1189.0, 841.0),
    "A1": (841.0, 594.0),
    "A2": (594.0, 420.0),
    "A3": (420.0, 297.0),
    "A4": (297.0, 210.0),
}

ROOM_KINDS = {"room", "corridor", "hall", "stair_lift", "shaft", "service"}
OPENING_KINDS = {"door", "window"}
WALL_AXES = {"h", "v"}
DOOR_SIDES = {"up", "down", "left", "right"}
STAIR_DIRECTIONS = {"vertical", "horizontal"}
ELEVATOR_DOOR_SIDES = {"top", "bottom", "left", "right"}


class ConfigError(ValueError):
    """Ошибка чтения/валидации конфига.

    ``errors`` и ``warnings`` позволяют CLI напечатать полный отчёт, а не
    только первую проблему.
    """

    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        self.errors = list(errors)
        self.warnings = list(warnings or [])
        super().__init__("\n".join(self.errors))


# ---------------------------------------------------------------------------
# Вспомогательные функции разбора
# ---------------------------------------------------------------------------
def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _num(value: Any, path: str, *, default: float | None = None,
         required: bool = False, positive: bool = False,
         non_negative: bool = False) -> float:
    if value is None:
        if required:
            raise ConfigError([f"{path}: обязательное числовое поле отсутствует"])
        return 0.0 if default is None else float(default)
    if not _is_number(value):
        raise ConfigError([f"{path}: ожидается число, получено {type(value).__name__}"])
    result = float(value)
    if not math.isfinite(result):
        raise ConfigError([f"{path}: число должно быть конечным"])
    if positive and result <= 0:
        raise ConfigError([f"{path}: значение должно быть > 0 (получено {result:g})"])
    if non_negative and result < 0:
        raise ConfigError([f"{path}: значение должно быть >= 0 (получено {result:g})"])
    return result


def _int(value: Any, path: str, *, default: int | None = None,
         required: bool = False, positive: bool = False,
         non_negative: bool = False) -> int:
    if value is None:
        if required:
            raise ConfigError([f"{path}: обязательное целое поле отсутствует"])
        return 0 if default is None else int(default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError([f"{path}: ожидается целое число, получено {type(value).__name__}"])
    if isinstance(value, float) and not value.is_integer():
        raise ConfigError([f"{path}: ожидается целое число, получено {value:g}"])
    result = int(value)
    if positive and result <= 0:
        raise ConfigError([f"{path}: значение должно быть > 0 (получено {result})"])
    if non_negative and result < 0:
        raise ConfigError([f"{path}: значение должно быть >= 0 (получено {result})"])
    return result


def _bool(value: Any, path: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError([f"{path}: ожидается true/false, получено {type(value).__name__}"])
    return value


def _str(value: Any, path: str, *, default: str | None = None,
         required: bool = False, allow_empty: bool = False) -> str:
    if value is None:
        if required:
            raise ConfigError([f"{path}: обязательное строковое поле отсутствует"])
        return "" if default is None else default
    if not isinstance(value, str):
        raise ConfigError([f"{path}: ожидается строка, получено {type(value).__name__}"])
    result = value.strip()
    if not result and not allow_empty:
        raise ConfigError([f"{path}: строка не должна быть пустой"])
    return result


def _dict(value: Any, path: str, *, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if value is None:
        return {} if default is None else dict(default)
    if not isinstance(value, dict):
        raise ConfigError([f"{path}: ожидается объект JSON, получено {type(value).__name__}"])
    return value


def _list(value: Any, path: str, *, required: bool = True) -> list[Any]:
    if value is None:
        if required:
            raise ConfigError([f"{path}: обязательный массив отсутствует"])
        return []
    if not isinstance(value, list):
        raise ConfigError([f"{path}: ожидается массив, получено {type(value).__name__}"])
    return value


def _fmt(value: float) -> str:
    """Компактная запись числа для сообщений/отчётов."""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def parse_scale(value: Any, path: str = "scale") -> int:
    """Принимает 100, 1:100, \"1:100\"; возвращает знаменатель масштаба."""
    if isinstance(value, str):
        text = value.strip().replace(" ", "")
        if ":" in text:
            parts = text.split(":", 1)
            try:
                num, den = float(parts[0]), float(parts[1])
            except ValueError as exc:
                raise ConfigError([f"{path}: некорректный масштаб {value!r}"]) from exc
            if num <= 0 or den <= 0:
                raise ConfigError([f"{path}: масштаб должен быть положительным"])
            result = den / num
            if abs(result - round(result)) > 1e-6:
                raise ConfigError([f"{path}: поддерживаются целые знаменатели масштаба"])
            return int(round(result))
        try:
            value = float(text)
        except ValueError as exc:
            raise ConfigError([f"{path}: некорректный масштаб {value!r}"]) from exc
    if not _is_number(value):
        raise ConfigError([f"{path}: ожидается число или строка вида \"1:100\""])
    result = float(value)
    if result <= 0:
        raise ConfigError([f"{path}: масштаб должен быть положительным"])
    if abs(result - round(result)) > 1e-6:
        raise ConfigError([f"{path}: поддерживаются целые знаменатели масштаба"])
    return int(round(result))


def scale_text(denominator: int) -> str:
    return f"1:{denominator}"


# ---------------------------------------------------------------------------
# Модель данных
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Rect:
    """Прямоугольник в миллиметрах модели: (x1, y1) — левый нижний угол."""

    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def area_mm2(self) -> float:
        return self.width * self.height

    @property
    def area_m2(self) -> float:
        return self.area_mm2 / 1_000_000.0

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)

    @property
    def as_list(self) -> list[float]:
        return [self.x1, self.y1, self.x2, self.y2]

    def contains_point(self, x: float, y: float, tol: float = EPS) -> bool:
        return (self.x1 - tol <= x <= self.x2 + tol
                and self.y1 - tol <= y <= self.y2 + tol)

    def contains_rect(self, other: "Rect", tol: float = EPS) -> bool:
        return (self.x1 - tol <= other.x1 and self.y1 - tol <= other.y1
                and other.x2 <= self.x2 + tol and other.y2 <= self.y2 + tol)

    def intersection_area(self, other: "Rect") -> float:
        w = min(self.x2, other.x2) - max(self.x1, other.x1)
        h = min(self.y2, other.y2) - max(self.y1, other.y1)
        if w <= EPS or h <= EPS:
            return 0.0
        return w * h

    def touches_or_overlaps(self, other: "Rect", tol: float = EPS) -> bool:
        return (self.x1 - tol <= other.x2 and other.x1 - tol <= self.x2
                and self.y1 - tol <= other.y2 and other.y1 - tol <= self.y2)

    @classmethod
    def from_value(cls, value: Any, path: str) -> "Rect":
        if isinstance(value, dict):
            keys = ("x1", "y1", "x2", "y2")
            if not all(k in value for k in keys):
                raise ConfigError([f"{path}: объект rect должен содержать x1, y1, x2, y2"])
            vals = [value[k] for k in keys]
        elif isinstance(value, (list, tuple)) and len(value) == 4:
            vals = list(value)
        else:
            raise ConfigError([f"{path}: ожидается [x1, y1, x2, y2] (мм)"])
        nums = [_num(v, f"{path}[{i}]", required=True) for i, v in enumerate(vals)]
        rect = cls(*nums)
        if rect.width <= EPS or rect.height <= EPS:
            raise ConfigError([f"{path}: размеры прямоугольника должны быть > 0 "
                               f"(ширина {_fmt(rect.width)}, высота {_fmt(rect.height)})"])
        return rect


@dataclass
class Sheet:
    format: str = "A1"
    orientation: str = "landscape"
    width: float | None = None
    height: float | None = None
    organization: str = ""

    @property
    def paper_size(self) -> tuple[float, float]:
        if self.width is not None and self.height is not None:
            return self.width, self.height
        base = SHEET_FORMATS.get(self.format.upper())
        if base is None:
            base = SHEET_FORMATS["A1"]
        w, h = base
        if self.orientation == "portrait" and w > h:
            w, h = h, w
        elif self.orientation == "landscape" and h > w:
            w, h = h, w
        return w, h


@dataclass
class View:
    x: float | None = None
    y: float | None = None
    title: str = ""
    subtitle: str = ""


@dataclass
class Walls:
    external: float = 250.0
    partition: float = 250.0
    door_width: float = 900.0


@dataclass
class WorkplaceRules:
    area_per_workplace_m2: float = 4.5
    workplaces_per_group: int = 2


@dataclass
class SocketRules:
    """Параметры расстановки телекоммуникационных розеток RJ-45."""
    enabled: bool = True
    symbol_size: float = 300.0     # сторона треугольника, мм модели
    edge_margin: float = 400.0     # отступ от углов и дверных проёмов, мм


@dataclass
class Room:
    id: str
    name: str
    rect: Rect
    is_workroom: bool = False
    label: list[str] = field(default_factory=list)
    kind: str = "room"
    number: str = ""
    show_area: bool | None = None
    show_workplaces: bool | None = None
    label_pos: tuple[float, float] | None = None
    # Помещения с одинаковой группой считаются одним объёмом (коридор из
    # нескольких прямоугольников): перегородка между ними не рисуется.
    group: str | None = None

    @property
    def label_lines(self) -> list[str]:
        return self.label or [self.name]


@dataclass
class Opening:
    id: str
    wall: str
    coord: float
    start: float
    end: float
    kind: str = "door"
    hinge: str = "start"
    side: str | None = None
    external: bool = False

    @property
    def width(self) -> float:
        return self.end - self.start


@dataclass
class Stair:
    rect: Rect
    direction: str = "vertical"
    flight_width: float = 1400.0
    well: float = 100.0
    landing_depth: float = 1200.0
    riser_height: float = 150.0
    tread_depth: float = 300.0
    draw_arrows: bool = True


@dataclass
class Elevator:
    rect: Rect
    door_side: str = "top"
    door_width: float = 900.0


@dataclass
class StairLift:
    room_id: str | None = None
    stair: Stair | None = None
    elevator: Elevator | None = None


@dataclass
class Dimensions:
    overall: bool = True
    chain: bool = True
    overall_gap: float = 1500.0
    chain_gap: float = 3300.0
    text_height: float = 3.5


@dataclass
class LabelsConfig:
    """Что печатать в подписях помещений по умолчанию.

    Отдельное помещение может переопределить это своими ``show_area`` и
    ``show_workplaces``.
    """
    show_area: bool = True
    show_workplaces: bool = True


@dataclass
class FloorConfig:
    project: str
    floor: int | str
    units: str = "mm"
    scale_denominator: int = 100
    floor_height: float = 3500.0
    sheet: Sheet = field(default_factory=Sheet)
    view: View = field(default_factory=View)
    walls: Walls = field(default_factory=Walls)
    workplace: WorkplaceRules = field(default_factory=WorkplaceRules)
    sockets: SocketRules = field(default_factory=SocketRules)
    dimensions: Dimensions = field(default_factory=Dimensions)
    labels: LabelsConfig = field(default_factory=LabelsConfig)
    rooms: list[Room] = field(default_factory=list)
    openings: list[Opening] = field(default_factory=list)
    stair_lift: StairLift | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    source: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def scale(self) -> float:
        return 1.0 / float(self.scale_denominator)

    @property
    def scale_text(self) -> str:
        return scale_text(self.scale_denominator)

    @property
    def floor_slug(self) -> str:
        text = str(self.floor).strip()
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text)
        return safe or "unknown"

    @property
    def room_by_id(self) -> dict[str, Room]:
        return {room.id: room for room in self.rooms}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FloorConfig":
        errors: list[str] = []

        def guard(label: str, func, default):
            try:
                return func()
            except ConfigError as exc:
                errors.extend(exc.errors)
                return default

        project = guard("project", lambda: _str(data.get("project"), "project",
                                                  default="Архитектурный план"), "")
        floor = data.get("floor", 1)
        if isinstance(floor, bool) or not isinstance(floor, (int, str)):
            errors.append("floor: ожидается число или строка")
            floor = 1
        elif isinstance(floor, str):
            floor = floor.strip() or "1"

        units = guard("units", lambda: _str(data.get("units"), "units", default="mm"), "mm")
        scale_denominator = guard(
            "scale", lambda: parse_scale(data.get("scale", 100), "scale"), 100
        )
        floor_height = guard(
            "floor_height",
            lambda: _num(data.get("floor_height", 3500.0), "floor_height",
                         default=3500.0, positive=True),
            3500.0,
        )

        sheet_raw = guard("sheet", lambda: _dict(data.get("sheet"), "sheet"), {})
        sheet = Sheet(
            format=guard("sheet.format",
                         lambda: _str(sheet_raw.get("format"), "sheet.format", default="A1").upper(),
                         "A1"),
            orientation=guard(
                "sheet.orientation",
                lambda: _str(sheet_raw.get("orientation"), "sheet.orientation",
                             default="landscape").lower(),
                "landscape",
            ),
            width=guard("sheet.width",
                        lambda: (None if sheet_raw.get("width") is None else
                                 _num(sheet_raw.get("width"), "sheet.width", positive=True)),
                        None),
            height=guard("sheet.height",
                         lambda: (None if sheet_raw.get("height") is None else
                                  _num(sheet_raw.get("height"), "sheet.height", positive=True)),
                         None),
            organization=guard(
                "sheet.organization",
                lambda: _str(sheet_raw.get("organization"), "sheet.organization",
                             default="", allow_empty=True),
                "",
            ),
        )

        view_raw = guard("view", lambda: _dict(data.get("view"), "view"), {})
        view = View(
            x=guard("view.x",
                    lambda: (None if view_raw.get("x") is None else
                             _num(view_raw.get("x"), "view.x")),
                    None),
            y=guard("view.y",
                    lambda: (None if view_raw.get("y") is None else
                             _num(view_raw.get("y"), "view.y")),
                    None),
            title=guard("view.title",
                        lambda: _str(view_raw.get("title"), "view.title", default=""), ""),
            subtitle=guard("view.subtitle",
                           lambda: _str(view_raw.get("subtitle"), "view.subtitle",
                                        default=""), ""),
        )

        walls_raw = guard("walls", lambda: _dict(data.get("walls"), "walls"), {})
        walls = Walls(
            external=guard("walls.external",
                           lambda: _num(walls_raw.get("external", 250.0), "walls.external",
                                        default=250.0, positive=True),
                           250.0),
            partition=guard("walls.partition",
                            lambda: _num(walls_raw.get("partition", 250.0), "walls.partition",
                                         default=250.0, positive=True),
                            250.0),
            door_width=guard("walls.door_width",
                             lambda: _num(walls_raw.get("door_width", 900.0),
                                          "walls.door_width", default=900.0, positive=True),
                             900.0),
        )

        wp_raw = guard("workplace", lambda: _dict(data.get("workplace"), "workplace"), {})
        workplace = WorkplaceRules(
            area_per_workplace_m2=guard(
                "workplace.area_per_workplace_m2",
                lambda: _num(wp_raw.get("area_per_workplace_m2", 4.5),
                             "workplace.area_per_workplace_m2", default=4.5, positive=True),
                4.5,
            ),
            workplaces_per_group=guard(
                "workplace.workplaces_per_group",
                lambda: _int(wp_raw.get("workplaces_per_group", 2),
                             "workplace.workplaces_per_group", default=2, positive=True),
                2,
            ),
        )

        sock_raw = guard("sockets", lambda: _dict(data.get("sockets"), "sockets"), {})
        sockets = SocketRules(
            enabled=guard("sockets.enabled",
                          lambda: _bool(sock_raw.get("enabled", True), "sockets.enabled",
                                        default=True),
                          True),
            symbol_size=guard("sockets.symbol_size",
                              lambda: _num(sock_raw.get("symbol_size", 300.0),
                                           "sockets.symbol_size", default=300.0, positive=True),
                              300.0),
            edge_margin=guard("sockets.edge_margin",
                              lambda: _num(sock_raw.get("edge_margin", 400.0),
                                           "sockets.edge_margin", default=400.0, positive=True),
                              400.0),
        )

        dims_raw = guard("dimensions", lambda: _dict(data.get("dimensions"), "dimensions"), {})
        dimensions = Dimensions(
            overall=guard("dimensions.overall",
                          lambda: _bool(dims_raw.get("overall", True), "dimensions.overall",
                                        default=True),
                          True),
            chain=guard("dimensions.chain",
                        lambda: _bool(dims_raw.get("chain", True), "dimensions.chain",
                                      default=True),
                        True),
            overall_gap=guard("dimensions.overall_gap",
                              lambda: _num(dims_raw.get("overall_gap", 1500.0),
                                           "dimensions.overall_gap", default=1500.0,
                                           non_negative=True),
                              1500.0),
            chain_gap=guard("dimensions.chain_gap",
                            lambda: _num(dims_raw.get("chain_gap", 3300.0),
                                         "dimensions.chain_gap", default=3300.0,
                                         non_negative=True),
                            3300.0),
            text_height=guard("dimensions.text_height",
                              lambda: _num(dims_raw.get("text_height", 3.5),
                                           "dimensions.text_height", default=3.5,
                                           positive=True),
                              3.5),
        )

        labels_raw = guard("labels", lambda: _dict(data.get("labels"), "labels"), {})
        labels = LabelsConfig(
            show_area=guard("labels.show_area",
                            lambda: _bool(labels_raw.get("show_area", True), "labels.show_area",
                                          default=True), True),
            show_workplaces=guard("labels.show_workplaces",
                                  lambda: _bool(labels_raw.get("show_workplaces", True),
                                                "labels.show_workplaces", default=True), True),
        )

        rooms: list[Room] = []
        rooms_raw = guard("rooms", lambda: _list(data.get("rooms"), "rooms"), [])
        for index, raw in enumerate(rooms_raw):
            path = f"rooms[{index}]"
            if not isinstance(raw, dict):
                errors.append(f"{path}: ожидается объект")
                continue
            try:
                rect = Rect.from_value(raw.get("rect"), f"{path}.rect")
            except ConfigError as exc:
                errors.extend(exc.errors)
                continue
            room_id = raw.get("id")
            if room_id is None:
                room_id = f"room_{index + 1}"
            try:
                room_id = _str(room_id, f"{path}.id")
                name = _str(raw.get("name"), f"{path}.name", required=True)
                is_workroom = _bool(raw.get("is_workroom", False), f"{path}.is_workroom")
                label_raw = raw.get("label", [])
                if label_raw is None:
                    label_raw = []
                if not isinstance(label_raw, list) or not all(
                        isinstance(item, str) for item in label_raw):
                    raise ConfigError([f"{path}.label: ожидается массив строк"])
                label = [item.strip() for item in label_raw if item.strip()]
                kind = _str(raw.get("kind", "room"), f"{path}.kind", default="room").lower()
                number = _str(raw.get("number", ""), f"{path}.number",
                              default="", allow_empty=True)
                group_raw = raw.get("group")
                group = None
                if group_raw is not None:
                    group = _str(group_raw, f"{path}.group", allow_empty=False)
                show_area = None
                if "show_area" in raw:
                    show_area = _bool(raw.get("show_area"), f"{path}.show_area")
                show_workplaces = None
                if "show_workplaces" in raw:
                    show_workplaces = _bool(raw.get("show_workplaces"),
                                            f"{path}.show_workplaces")
                label_pos = None
                if raw.get("label_pos") is not None:
                    lp = raw.get("label_pos")
                    if not isinstance(lp, (list, tuple)) or len(lp) != 2:
                        raise ConfigError([f"{path}.label_pos: ожидается [x, y]"])
                    label_pos = (
                        _num(lp[0], f"{path}.label_pos[0]", required=True),
                        _num(lp[1], f"{path}.label_pos[1]", required=True),
                    )
            except ConfigError as exc:
                errors.extend(exc.errors)
                continue
            rooms.append(Room(
                id=room_id, name=name, rect=rect, is_workroom=is_workroom,
                label=label, kind=kind, number=number, show_area=show_area,
                show_workplaces=show_workplaces, label_pos=label_pos,
                group=group,
            ))

        openings: list[Opening] = []
        openings_raw = guard("openings", lambda: _list(data.get("openings"), "openings",
                                                        required=False), [])
        for index, raw in enumerate(openings_raw):
            path = f"openings[{index}]"
            if not isinstance(raw, dict):
                errors.append(f"{path}: ожидается объект")
                continue
            try:
                opening_id = raw.get("id")
                if opening_id is None:
                    opening_id = f"opening_{index + 1}"
                opening_id = _str(opening_id, f"{path}.id")
                wall = _str(raw.get("wall"), f"{path}.wall", required=True).lower()
                coord = _num(raw.get("coord"), f"{path}.coord", required=True)
                start = _num(raw.get("start"), f"{path}.start", required=True)
                end = _num(raw.get("end"), f"{path}.end", required=True)
                kind = _str(raw.get("kind", "door"), f"{path}.kind", default="door").lower()
                hinge = _str(raw.get("hinge", "start"), f"{path}.hinge",
                             default="start").lower()
                side = raw.get("side")
                side = None if side is None else _str(side, f"{path}.side").lower()
                external = _bool(raw.get("external", False), f"{path}.external")
            except ConfigError as exc:
                errors.extend(exc.errors)
                continue
            openings.append(Opening(
                id=opening_id, wall=wall, coord=coord, start=min(start, end),
                end=max(start, end), kind=kind, hinge=hinge, side=side,
                external=external,
            ))

        stair_lift = None
        sl_raw = data.get("stair_lift")
        if sl_raw is not None:
            try:
                sl_dict = _dict(sl_raw, "stair_lift")
                room_id = sl_dict.get("room_id")
                room_id = None if room_id is None else _str(room_id, "stair_lift.room_id")
                stair = None
                elevator = None
                if sl_dict.get("stair") is not None:
                    s = _dict(sl_dict.get("stair"), "stair_lift.stair")
                    stair = Stair(
                        rect=Rect.from_value(s.get("rect"), "stair_lift.stair.rect"),
                        direction=_str(s.get("direction", "vertical"),
                                       "stair_lift.stair.direction",
                                       default="vertical").lower(),
                        flight_width=_num(s.get("flight_width", 1400.0),
                                          "stair_lift.stair.flight_width",
                                          default=1400.0, positive=True),
                        well=_num(s.get("well", 100.0), "stair_lift.stair.well",
                                  default=100.0, non_negative=True),
                        landing_depth=_num(s.get("landing_depth", 1200.0),
                                           "stair_lift.stair.landing_depth",
                                           default=1200.0, non_negative=True),
                        riser_height=_num(s.get("riser_height", 150.0),
                                          "stair_lift.stair.riser_height",
                                          default=150.0, positive=True),
                        tread_depth=_num(s.get("tread_depth", 300.0),
                                         "stair_lift.stair.tread_depth",
                                         default=300.0, positive=True),
                        draw_arrows=_bool(s.get("draw_arrows", True),
                                          "stair_lift.stair.draw_arrows", default=True),
                    )
                if sl_dict.get("elevator") is not None:
                    e = _dict(sl_dict.get("elevator"), "stair_lift.elevator")
                    elevator = Elevator(
                        rect=Rect.from_value(e.get("rect"), "stair_lift.elevator.rect"),
                        door_side=_str(e.get("door_side", "top"),
                                       "stair_lift.elevator.door_side",
                                       default="top").lower(),
                        door_width=_num(e.get("door_width", 900.0),
                                        "stair_lift.elevator.door_width",
                                        default=900.0, positive=True),
                    )
                stair_lift = StairLift(room_id=room_id, stair=stair, elevator=elevator)
            except ConfigError as exc:
                errors.extend(exc.errors)

        metadata = guard("metadata", lambda: _dict(data.get("metadata"), "metadata"), {})

        if errors:
            raise ConfigError(errors)
        return cls(
            project=project, floor=floor, units=units,
            scale_denominator=scale_denominator, floor_height=floor_height,
            sheet=sheet, view=view, walls=walls, workplace=workplace,
            sockets=sockets, dimensions=dimensions, labels=labels,
            rooms=rooms, openings=openings, stair_lift=stair_lift, metadata=metadata,
        )


# ---------------------------------------------------------------------------
# Семантическая валидация
# ---------------------------------------------------------------------------
def validate_config(config: FloorConfig) -> tuple[list[str], list[str]]:
    """Проверяет конфиг без запуска КОМПАС.

    Возвращает ``(errors, warnings)``.  Ошибки блокируют сборку; предупреждения
    печатаются, но не мешают.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if not config.project.strip():
        errors.append("project: название проекта не должно быть пустым")
    if config.units.lower() != "mm":
        warnings.append(f"units: инструмент работает в миллиметрах; указано {config.units!r}")
    if config.scale_denominator <= 0:
        errors.append("scale: знаменатель масштаба должен быть > 0")
    if config.floor_height <= 0:
        errors.append("floor_height: высота этажа должна быть > 0")
    if not config.rooms:
        errors.append("rooms: должен быть хотя бы один прямоугольник помещения")

    if config.sheet.format.upper() not in SHEET_FORMATS:
        errors.append(f"sheet.format: неизвестный формат {config.sheet.format!r}; "
                      f"доступны {', '.join(sorted(SHEET_FORMATS))}")
    if config.sheet.orientation not in {"landscape", "portrait"}:
        errors.append("sheet.orientation: ожидается 'landscape' или 'portrait'")
    if (config.sheet.width is None) != (config.sheet.height is None):
        errors.append("sheet.width/sheet.height: задавайте либо оба размера, либо ни одного")
    if config.sheet.width is not None and (config.sheet.width <= 0 or
                                           config.sheet.height is None or
                                           config.sheet.height <= 0):
        errors.append("sheet.width/sheet.height: размеры листа должны быть > 0")

    if config.walls.external <= 0:
        errors.append("walls.external: толщина наружных стен должна быть > 0")
    if config.walls.partition <= 0:
        errors.append("walls.partition: толщина перегородок должна быть > 0")
    if config.walls.door_width <= 0:
        errors.append("walls.door_width: ширина дверного проёма должна быть > 0")
    if config.walls.external < config.walls.partition:
        warnings.append("walls.external меньше walls.partition — проверьте толщины стен")

    if config.workplace.area_per_workplace_m2 <= 0:
        errors.append("workplace.area_per_workplace_m2: норма площади должна быть > 0")
    if config.workplace.workplaces_per_group <= 0:
        errors.append("workplace.workplaces_per_group: делитель должен быть >= 1")

    if config.dimensions.overall_gap < 0 or config.dimensions.chain_gap < 0:
        errors.append("dimensions: отступы размерных линий не могут быть отрицательными")
    if config.dimensions.text_height <= 0:
        errors.append("dimensions.text_height: высота текста должна быть > 0")
    if (config.view.x is not None and config.view.x < 0) or (
            config.view.y is not None and config.view.y < 0):
        warnings.append("view.x/view.y: отрицательное положение вида на листе")

    # --- помещения ---------------------------------------------------------
    seen_ids: set[str] = set()
    for index, room in enumerate(config.rooms):
        path = f"rooms[{index}]"
        if room.id in seen_ids:
            errors.append(f"{path}.id: повторяющийся идентификатор {room.id!r}")
        seen_ids.add(room.id)
        if room.rect.width <= EPS or room.rect.height <= EPS:
            errors.append(f"{path}.rect: ширина и высота должны быть > 0")
        if room.rect.x1 < 0 or room.rect.y1 < 0:
            warnings.append(f"{path}.rect: отрицательные координаты; проверьте систему координат")
        if room.kind not in ROOM_KINDS:
            warnings.append(f"{path}.kind: неизвестный тип {room.kind!r}; "
                            f"ожидается одно из {', '.join(sorted(ROOM_KINDS))}")
        if room.is_workroom and room.rect.area_m2 < config.workplace.area_per_workplace_m2:
            warnings.append(
                f"{path}: помещение {room.name!r} помечено is_workroom, но его площадь "
                f"{room.rect.area_m2:.2f} м² меньше нормы "
                f"{config.workplace.area_per_workplace_m2:.2f} м² — РМ будет 0"
            )
        if room.label_pos is not None and not room.rect.contains_point(*room.label_pos):
            errors.append(f"{path}.label_pos: точка ({_fmt(room.label_pos[0])}, "
                          f"{_fmt(room.label_pos[1])}) лежит вне помещения")

    for i, first in enumerate(config.rooms):
        for j in range(i + 1, len(config.rooms)):
            second = config.rooms[j]
            area = first.rect.intersection_area(second.rect)
            if area > EPS:
                errors.append(
                    f"rooms[{i}] / rooms[{j}]: помещения {first.name!r} и {second.name!r} "
                    f"пересекаются (площадь пересечения {area / 1e6:.3f} м²); "
                    "прямоугольники должны только касаться границами"
                )

    # --- проёмы ------------------------------------------------------------
    opening_ids: set[str] = set()
    for index, opening in enumerate(config.openings):
        path = f"openings[{index}]"
        if opening.id in opening_ids:
            errors.append(f"{path}.id: повторяющийся идентификатор {opening.id!r}")
        opening_ids.add(opening.id)
        if opening.wall not in WALL_AXES:
            errors.append(f"{path}.wall: ожидается 'h' или 'v'")
        if opening.width <= EPS:
            errors.append(f"{path}: ширина проёма должна быть > 0")
        if opening.kind not in OPENING_KINDS:
            errors.append(f"{path}.kind: ожидается 'door' или 'window'")
        if opening.hinge not in {"start", "end"}:
            errors.append(f"{path}.hinge: ожидается 'start' или 'end'")
        if opening.side is not None and opening.side not in DOOR_SIDES:
            errors.append(f"{path}.side: ожидается одно из {', '.join(sorted(DOOR_SIDES))}")
        if opening.side is None and opening.kind == "door":
            warnings.append(f"{path}.side: не задана сторона открывания; "
                            "будет выбрана сторона по умолчанию")

    # --- лестница и лифт ---------------------------------------------------
    if config.stair_lift is not None:
        sl = config.stair_lift
        if sl.room_id is not None and sl.room_id not in seen_ids:
            errors.append(f"stair_lift.room_id: помещение {sl.room_id!r} не найдено")
        if sl.stair is None and sl.elevator is None:
            warnings.append("stair_lift: не заданы ни лестница, ни лифт")
        if sl.stair is not None:
            stair = sl.stair
            if stair.direction not in STAIR_DIRECTIONS:
                errors.append("stair_lift.stair.direction: ожидается 'vertical' или 'horizontal'")
            if stair.riser_height <= 0:
                errors.append("stair_lift.stair.riser_height: должно быть > 0")
            if stair.flight_width <= 0:
                errors.append("stair_lift.stair.flight_width: должно быть > 0")
            if stair.well < 0 or stair.landing_depth < 0:
                errors.append("stair_lift.stair: well/landing_depth не могут быть отрицательными")
            along = stair.rect.height if stair.direction == "vertical" else stair.rect.width
            across = stair.rect.width if stair.direction == "vertical" else stair.rect.height
            need = 2 * stair.flight_width + stair.well
            if across + EPS < need:
                errors.append(
                    "stair_lift.stair: ширина лестничной клетки "
                    f"{_fmt(across)} мм меньше 2*flight_width + well = {_fmt(need)} мм"
                )
            if 2 * stair.landing_depth + EPS >= along:
                errors.append(
                    "stair_lift.stair: длина лестничной клетки "
                    f"{_fmt(along)} мм не оставляет места для марша при landing_depth="
                    f"{_fmt(stair.landing_depth)} мм"
                )
            total_steps = math.ceil(config.floor_height / stair.riser_height)
            if total_steps < 2:
                errors.append("stair_lift.stair: высота этажа даёт менее 2 ступеней")
        if sl.elevator is not None:
            elevator = sl.elevator
            if elevator.door_side not in ELEVATOR_DOOR_SIDES:
                errors.append("stair_lift.elevator.door_side: ожидается top/bottom/left/right")
            side_length = {
                "top": elevator.rect.width,
                "bottom": elevator.rect.width,
                "left": elevator.rect.height,
                "right": elevator.rect.height,
            }.get(elevator.door_side, 0.0)
            if elevator.door_width + EPS >= side_length:
                errors.append(
                    "stair_lift.elevator.door_width: проём должен быть меньше стороны шахты "
                    f"({_fmt(side_length)} мм)"
                )
        if sl.stair is not None and sl.elevator is not None:
            if sl.stair.rect.intersection_area(sl.elevator.rect) > EPS:
                errors.append("stair_lift: лестница и лифт пересекаются")
        if sl.room_id is not None:
            room = next((r for r in config.rooms if r.id == sl.room_id), None)
            if room is not None:
                for label, rect in (("stair", sl.stair.rect if sl.stair else None),
                                    ("elevator", sl.elevator.rect if sl.elevator else None)):
                    if rect is not None and not room.rect.contains_rect(rect):
                        errors.append(
                            f"stair_lift.{label}.rect: не помещается в помещение "
                            f"{room.name!r} ({room.id})"
                        )

    config.warnings = list(warnings)
    return errors, warnings


def workplaces_for_room(config: FloorConfig, room: Room) -> tuple[int, int]:
    """Расчёт рабочих мест только для помещений с ``is_workroom=true``.

    Возвращает ``(N_max, RM)``:
      * N_max = floor(площадь / норма площади на одно место);
      * RM    = floor(N_max / количество мест в группе).

    Для нерабочих помещений возвращает ``(0, 0)`` — они не участвуют в итоге.
    """
    if not room.is_workroom:
        return 0, 0
    if config.workplace.area_per_workplace_m2 <= 0:
        return 0, 0
    n_max = int(room.rect.area_m2 // config.workplace.area_per_workplace_m2)
    if config.workplace.workplaces_per_group <= 0:
        return n_max, 0
    # Коэффициент из задания: < 80 м² — 2, > 130 м² — 4, иначе 3.
    area = room.rect.area_m2
    if area < 80.0:
        k = 2
    elif area > 130.0:
        k = 4
    else:
        k = 3
    return n_max, int(area // (config.workplace.area_per_workplace_m2 * k))


def load_config(path: str | Path) -> FloorConfig:
    """Читает JSON, разбирает и валидирует конфиг.

    Бросает :class:`ConfigError` с полным списком ошибок.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise ConfigError([f"{path}: файл не найден"]) from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            [f"{path}:{exc.lineno}:{exc.colno}: ошибка JSON: {exc.msg}"]
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigError([f"{path}: корень JSON должен быть объектом"])
    config = FloorConfig.from_dict(raw)
    config.source = str(path)
    errors, warnings = validate_config(config)
    if errors:
        raise ConfigError(errors, warnings)
    config.warnings = warnings
    return config
