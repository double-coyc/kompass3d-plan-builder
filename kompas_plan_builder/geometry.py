# -*- coding: utf-8 -*-
"""Геометрическое ядро: чистая логика без COM и без КОМПАС.

Ключевая идея: помещения заданы прямоугольниками (мм).  Их объединение даёт
контур здания; наружные стены строятся как два контура, смещённых на половину
толщины наружной стены.  Перегородки автоматически находятся по общим границам
прямоугольников.  Это корректно обрабатывает выступы, крылья и уступы любой
ортогональной формы.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from .schema import (
    DOOR_SIDES,
    ELEVATOR_DOOR_SIDES,
    EPS,
    FloorConfig,
    Opening,
    Rect,
    Room,
    workplaces_for_room,
)

Point = tuple[float, float]
Line = tuple[float, float, float, float]


class GeometryError(ValueError):
    """Геометрия конфига противоречива (перегородка/проём/лестница)."""


# ---------------------------------------------------------------------------
# Базовые структуры
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Bounds:
    x_min: float
    y_min: float
    x_max: float
    y_max: float

    @classmethod
    def from_rooms(cls, rooms: Sequence[Room]) -> "Bounds":
        if not rooms:
            raise GeometryError("Нет помещений для построения плана")
        return cls(
            min(room.rect.x1 for room in rooms),
            min(room.rect.y1 for room in rooms),
            max(room.rect.x2 for room in rooms),
            max(room.rect.y2 for room in rooms),
        )

    @property
    def width(self) -> float:
        return self.x_max - self.x_min

    @property
    def height(self) -> float:
        return self.y_max - self.y_min

    @property
    def center(self) -> Point:
        return ((self.x_min + self.x_max) / 2.0,
                (self.y_min + self.y_max) / 2.0)


@dataclass
class WallSegment:
    axis: str                  # 'h' | 'v'
    coord: float               # y для 'h', x для 'v'
    start: float
    end: float
    thickness: float
    external: bool = False
    openings: list[Opening] = field(default_factory=list)

    @property
    def length(self) -> float:
        return self.end - self.start

    def contains_interval(self, start: float, end: float, tol: float = 1e-6) -> bool:
        return self.start - tol <= start and end <= self.end + tol

    def sorted_openings(self) -> list[Opening]:
        return sorted(self.openings, key=lambda item: item.start)


@dataclass
class WallGeometry:
    outer_loops: list[list[Point]]
    inner_loops: list[list[Point]]
    partitions: list[WallSegment]
    external_openings: list[Opening]
    boundary_segments: list[tuple[str, float, float, float]]


@dataclass(frozen=True)
class DimensionSpec:
    """Размерная линия.

    Для ``axis == 'h'``: start/end — x, ref/position — y.
    Для ``axis == 'v'``: start/end — y, ref/position — x.
    """

    axis: str
    start: float
    end: float
    ref: float
    position: float
    text: str
    kind: str                  # 'overall' | 'chain'


@dataclass
class LabelSpec:
    room: Room
    x: float
    y: float
    lines: list[tuple[str, float]]   # (текст, высота в мм бумаги)


@dataclass
class FlightGeometry:
    rect: Rect
    step_lines: list[Line]
    arrow: tuple[float, float, float, float, float] | None = None
    # arrow: x1, y1, x2, y2, angle


@dataclass
class StairGeometry:
    rect: Rect
    direction: str
    required_steps: int
    total_steps: int
    steps_per_flight: int
    actual_riser_mm: float
    actual_tread_mm: float
    flights: list[FlightGeometry]
    landing_lines: list[Line]
    warnings: list[str] = field(default_factory=list)


@dataclass
class ElevatorGeometry:
    rect: Rect
    door_side: str
    door_start: float
    door_end: float
    outline_lines: list[Line]
    door_lines: list[Line]
    diagonal_lines: list[Line]
    cab_lines: list[Line] = field(default_factory=list)


@dataclass
class SocketGeometry:
    room_id: str
    x: float
    y: float
    nx: float
    ny: float


@dataclass
class PlanGeometry:
    config: FloorConfig
    bounds: Bounds
    walls: WallGeometry
    dimensions: list[DimensionSpec]
    stair: StairGeometry | None
    elevator: ElevatorGeometry | None
    labels: list[LabelSpec]
    sockets: list[SocketGeometry] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Объединение прямоугольников и контуры
# ---------------------------------------------------------------------------
def _unique_sorted(values: Iterable[float], tol: float = 1e-6) -> list[float]:
    result: list[float] = []
    for value in sorted(values):
        if not result or abs(value - result[-1]) > tol:
            result.append(value)
    return result


def _close(a: float, b: float, tol: float = 1e-6) -> bool:
    return abs(a - b) <= tol


def _simplify_loop(points: list[Point]) -> list[Point]:
    """Убирает повторяющиеся и коллинеарные вершины ортогонального контура."""
    pts: list[Point] = []
    for point in points:
        if not pts or not (_close(point[0], pts[-1][0]) and _close(point[1], pts[-1][1])):
            pts.append(point)
    if len(pts) > 1 and _close(pts[0][0], pts[-1][0]) and _close(pts[0][1], pts[-1][1]):
        pts.pop()

    changed = True
    while changed and len(pts) >= 3:
        changed = False
        result: list[Point] = []
        n = len(pts)
        for i in range(n):
            ax, ay = pts[i - 1]
            bx, by = pts[i]
            cx, cy = pts[(i + 1) % n]
            cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
            dot = (bx - ax) * (cx - bx) + (by - ay) * (cy - by)
            if abs(cross) <= 1e-6 and dot >= 0:
                changed = True
                continue
            result.append((bx, by))
        pts = result
    return pts


def _ccw_turn(direction: Point, candidate: Point) -> float:
    """Угол поворота против часовой стрелки от direction к candidate, [0, 2π)."""
    angle = math.atan2(
        direction[0] * candidate[1] - direction[1] * candidate[0],
        direction[0] * candidate[0] + direction[1] * candidate[1],
    )
    if angle < 0:
        angle += 2 * math.pi
    return angle


def rect_union_grid(rects: Sequence[Rect]) -> tuple[list[float], list[float], set[tuple[int, int]]]:
    """Сетка координат и занятые ячейки объединения прямоугольников."""
    if not rects:
        raise GeometryError("Нет прямоугольников для построения объединения")

    xs = _unique_sorted([r.x1 for r in rects] + [r.x2 for r in rects])
    ys = _unique_sorted([r.y1 for r in rects] + [r.y2 for r in rects])
    if len(xs) < 2 or len(ys) < 2:
        raise GeometryError("Не удалось построить сетку координат прямоугольников")

    occupied: set[tuple[int, int]] = set()
    for i in range(len(xs) - 1):
        cx = (xs[i] + xs[i + 1]) / 2.0
        for j in range(len(ys) - 1):
            cy = (ys[j] + ys[j + 1]) / 2.0
            if any(rect.contains_point(cx, cy) for rect in rects):
                occupied.add((i, j))
    if not occupied:
        raise GeometryError("Объединение прямоугольников пусто")
    return xs, ys, occupied


def grid_union_loops(xs: Sequence[float], ys: Sequence[float],
                     occupied: set[tuple[int, int]]) -> list[list[Point]]:
    """Обходит контуры объединения занятых ячеек сетки."""
    edges: list[tuple[Point, Point]] = []
    for (i, j) in occupied:
        x1, x2 = xs[i], xs[i + 1]
        y1, y2 = ys[j], ys[j + 1]
        if (i, j - 1) not in occupied:      # низ, обход вправо
            edges.append(((x1, y1), (x2, y1)))
        if (i + 1, j) not in occupied:      # право, обход вверх
            edges.append(((x2, y1), (x2, y2)))
        if (i, j + 1) not in occupied:      # верх, обход влево
            edges.append(((x2, y2), (x1, y2)))
        if (i - 1, j) not in occupied:      # лево, обход вниз
            edges.append(((x1, y2), (x1, y1)))

    outgoing: dict[Point, list[Point]] = {}
    for start, end in edges:
        outgoing.setdefault(start, []).append(end)

    unused = set(edges)
    loops: list[list[Point]] = []
    while unused:
        first = next(iter(unused))
        start, current = first
        unused.remove(first)
        points: list[Point] = [start, current]

        guard = 0
        while current != start:
            candidates = [nxt for nxt in outgoing.get(current, []) if (current, nxt) in unused]
            if not candidates:
                raise GeometryError("Не удалось замкнуть контур объединения")
            if len(candidates) == 1:
                nxt = candidates[0]
            else:
                previous = points[-2]
                direction = (current[0] - previous[0], current[1] - previous[1])
                nxt = min(
                    candidates,
                    key=lambda p: _ccw_turn(direction, (p[0] - current[0], p[1] - current[1])),
                )
            unused.remove((current, nxt))
            points.append(nxt)
            current = nxt
            guard += 1
            if guard > len(edges) + 10:
                raise GeometryError("Зацикливание при обходе контура")

        loop = _simplify_loop(points)
        if len(loop) >= 3:
            loops.append(loop)

    if not loops:
        raise GeometryError("Не удалось получить контуры объединения")
    return loops


def rect_union_loops(rects: Sequence[Rect]) -> list[list[Point]]:
    """Замкнутые контуры объединения произвольных прямоугольников."""
    xs, ys, occupied = rect_union_grid(rects)
    return grid_union_loops(xs, ys, occupied)


def room_union_loops(rooms: Sequence[Room]) -> list[list[Point]]:
    """Возвращает замкнутые контуры объединения прямоугольников.

    Контуры ориентированы так, что материал (объединение) находится слева от
    направления обхода: внешние контуры — против часовой стрелки, отверстия —
    по часовой стрелке.  Это позволяет единообразно смещать контуры.
    """
    return rect_union_loops([room.rect for room in rooms])


def offset_loop(points: Sequence[Point], delta: float) -> list[Point]:
    """Смещает ортогональный контур на delta (мм) с прямыми углами.

    Положительная delta расширяет материал, отрицательная — сжимает.  Для
    ортогонального контура новая вершина = вершина + delta*(n_prev + n_next),
    где n — единичные внешние нормали соседних рёбер.
    """
    pts = list(points)
    n = len(pts)
    if n < 3 or abs(delta) <= EPS:
        return pts

    normals: list[Point] = []
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length <= EPS:
            raise GeometryError("Нулевое ребро контура")
        # right normal: материал слева, внешняя сторона справа
        normals.append((dy / length, -dx / length))

    result: list[Point] = []
    for i in range(n):
        n_prev = normals[i - 1]
        n_next = normals[i]
        px, py = pts[i]
        result.append((
            px + delta * (n_prev[0] + n_next[0]),
            py + delta * (n_prev[1] + n_next[1]),
        ))
    return _simplify_loop(result)


def offset_loops(loops: Sequence[Sequence[Point]], delta: float) -> list[list[Point]]:
    return [offset_loop(loop, delta) for loop in loops]


def signed_area(loop: Sequence[Point]) -> float:
    area = 0.0
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def point_in_loop(x: float, y: float, loop: Sequence[Point]) -> bool:
    inside = False
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_intersection = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x_intersection > x:
                inside = not inside
    return inside


def point_in_union(x: float, y: float, loops: Sequence[Sequence[Point]]) -> bool:
    return sum(1 for loop in loops if point_in_loop(x, y, loop)) % 2 == 1


# ---------------------------------------------------------------------------
# Перегородки и проёмы
# ---------------------------------------------------------------------------
def _merge_intervals(intervals: Iterable[tuple[float, float]], tol: float = 1e-6) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(intervals):
        if end - start <= tol:
            continue
        if merged and start <= merged[-1][1] + tol:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def shared_partition_segments(rooms: Sequence[Room], thickness: float) -> list[WallSegment]:
    """Автоматически находит общие границы помещений — перегородки.

    Помещения с одинаковым непустым ``group`` считаются единым объёмом
    (например, коридор из нескольких прямоугольников), поэтому стена между
    ними не ставится.
    """
    segments: list[WallSegment] = []

    def same_group(first: Room, second: Room) -> bool:
        return first.group is not None and first.group == second.group

    # Вертикальные перегородки: правые грани одних помещений = левым граням других.
    xs = _unique_sorted([r.rect.x1 for r in rooms] + [r.rect.x2 for r in rooms])
    for x in xs:
        lefts = [r for r in rooms if _close(r.rect.x1, x)]
        rights = [r for r in rooms if _close(r.rect.x2, x)]
        intervals: list[tuple[float, float]] = []
        for left in lefts:
            for right in rights:
                if same_group(left, right):
                    continue
                lo = max(left.rect.y1, right.rect.y1)
                hi = min(left.rect.y2, right.rect.y2)
                if hi - lo > EPS:
                    intervals.append((lo, hi))
        for start, end in _merge_intervals(intervals):
            segments.append(WallSegment("v", x, start, end, thickness))

    # Горизонтальные перегородки: верхние грани = нижним граням.
    ys = _unique_sorted([r.rect.y1 for r in rooms] + [r.rect.y2 for r in rooms])
    for y in ys:
        bottoms = [r for r in rooms if _close(r.rect.y1, y)]
        tops = [r for r in rooms if _close(r.rect.y2, y)]
        intervals = []
        for bottom in bottoms:
            for top in tops:
                if same_group(bottom, top):
                    continue
                lo = max(bottom.rect.x1, top.rect.x1)
                hi = min(bottom.rect.x2, top.rect.x2)
                if hi - lo > EPS:
                    intervals.append((lo, hi))
        for start, end in _merge_intervals(intervals):
            segments.append(WallSegment("h", y, start, end, thickness))

    segments.sort(key=lambda s: (s.axis, s.coord, s.start))
    return segments


def union_boundary_segments(loops: Sequence[Sequence[Point]]) -> list[tuple[str, float, float, float]]:
    result: list[tuple[str, float, float, float]] = []
    for loop in loops:
        n = len(loop)
        for i in range(n):
            x1, y1 = loop[i]
            x2, y2 = loop[(i + 1) % n]
            if _close(y1, y2):
                result.append(("h", y1, min(x1, x2), max(x1, x2)))
            elif _close(x1, x2):
                result.append(("v", x1, min(y1, y2), max(y1, y2)))
    return result


def _find_segment_on_line(
    segments: Sequence[WallSegment],
    axis: str,
    coord: float,
    start: float,
    end: float,
) -> WallSegment | None:
    for segment in segments:
        if segment.axis == axis and _close(segment.coord, coord) and \
                segment.contains_interval(start, end):
            return segment
    return None


def _interval_on_boundary(
    boundary: Sequence[tuple[str, float, float, float]],
    axis: str,
    coord: float,
    start: float,
    end: float,
) -> bool:
    for seg_axis, seg_coord, seg_start, seg_end in boundary:
        if seg_axis == axis and _close(seg_coord, coord) and \
                seg_start - 1e-6 <= start and end <= seg_end + 1e-6:
            return True
    return False


def assign_openings(
    config: FloorConfig,
    partitions: list[WallSegment],
    boundary: Sequence[tuple[str, float, float, float]],
) -> tuple[list[WallSegment], list[Opening]]:
    """Распределяет проёмы по перегородкам или наружным стенам."""
    external: list[Opening] = []
    for opening in config.openings:
        segment = _find_segment_on_line(
            partitions, opening.wall, opening.coord, opening.start, opening.end
        )
        if segment is not None:
            segment.openings.append(opening)
            continue
        if opening.external or _interval_on_boundary(
                boundary, opening.wall, opening.coord, opening.start, opening.end):
            opening.external = True
            external.append(opening)
            continue
        raise GeometryError(
            f"openings[{opening.id}]: проём {opening.start:g}..{opening.end:g} "
            f"на линии {opening.wall}={opening.coord:g} не лежит на перегородке "
            "и не помечен как external наружной стены"
        )

    for segment in partitions:
        segment.openings.sort(key=lambda item: item.start)
        for first, second in zip(segment.openings, segment.openings[1:]):
            if second.start < first.end - 1e-6:
                raise GeometryError(
                    f"Проёмы {first.id!r} и {second.id!r} пересекаются на одной стене"
                )
    return partitions, external


def build_wall_geometry(config: FloorConfig) -> WallGeometry:
    loops = room_union_loops(config.rooms)
    half = config.walls.external / 2.0
    outer = offset_loops(loops, half)
    inner = offset_loops(loops, -half)
    boundary = union_boundary_segments(loops)
    partitions = shared_partition_segments(config.rooms, config.walls.partition)
    partitions, external_openings = assign_openings(config, partitions, boundary)
    return WallGeometry(
        outer_loops=outer,
        inner_loops=inner,
        partitions=partitions,
        external_openings=external_openings,
        boundary_segments=boundary,
    )


# ---------------------------------------------------------------------------
# Размеры
# ---------------------------------------------------------------------------
def fmt_mm(value: float) -> str:
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    return f"{value:.1f}".replace(".", ",")


def _room_side_intervals(rooms: Sequence[Room], side: str, value: float) -> list[float]:
    coords: list[float] = []
    for room in rooms:
        rect = room.rect
        if side in {"bottom", "top"}:
            edge = rect.y1 if side == "bottom" else rect.y2
            if not _close(edge, value):
                continue
            coords.extend([rect.x1, rect.x2])
        else:
            edge = rect.x1 if side == "left" else rect.x2
            if not _close(edge, value):
                continue
            coords.extend([rect.y1, rect.y2])
    return _unique_sorted(coords)


def build_dimensions(config: FloorConfig) -> list[DimensionSpec]:
    """Габаритные и цепные размеры по границам помещений.

    Цепочки берутся по помещениям, которые выходят на соответствующую сторону
    плана (низ/лево/право).  Это даёт читаемые цепочки без дублирования всех
    внутренних границ.
    """
    if not config.dimensions.overall and not config.dimensions.chain:
        return []

    rooms = config.rooms
    bounds = Bounds.from_rooms(rooms)
    dims: list[DimensionSpec] = []
    overall_gap = config.dimensions.overall_gap
    chain_gap = config.dimensions.chain_gap

    # --- низ: цепь, затем габарит (как в эталонном чертеже) ---
    if config.dimensions.chain:
        xs = _room_side_intervals(rooms, "bottom", bounds.y_min)
        for start, end in zip(xs, xs[1:]):
            if end - start > EPS:
                dims.append(DimensionSpec(
                    "h", start, end, bounds.y_min,
                    bounds.y_min - chain_gap, fmt_mm(end - start), "chain",
                ))
    if config.dimensions.overall:
        dims.append(DimensionSpec(
            "h", bounds.x_min, bounds.x_max, bounds.y_min,
            bounds.y_min - overall_gap, fmt_mm(bounds.width), "overall",
        ))

    # --- лево: цепь, затем габарит по левым помещениям ---
    left_rooms = [r for r in rooms if _close(r.rect.x1, bounds.x_min)]
    left_top = max((r.rect.y2 for r in left_rooms), default=bounds.y_max)
    if config.dimensions.chain:
        ys = _room_side_intervals(rooms, "left", bounds.x_min)
        for start, end in zip(ys, ys[1:]):
            if end - start > EPS:
                dims.append(DimensionSpec(
                    "v", start, end, bounds.x_min,
                    bounds.x_min - chain_gap, fmt_mm(end - start), "chain",
                ))
    if config.dimensions.overall:
        dims.append(DimensionSpec(
            "v", bounds.y_min, left_top, bounds.x_min,
            bounds.x_min - overall_gap, fmt_mm(left_top - bounds.y_min), "overall",
        ))

    # --- право: цепь ближе, габарит дальше (как в эталонном чертеже) ---
    right_rooms = [r for r in rooms if _close(r.rect.x2, bounds.x_max)]
    right_top = max((r.rect.y2 for r in right_rooms), default=bounds.y_max)
    if config.dimensions.chain:
        ys = _room_side_intervals(rooms, "right", bounds.x_max)
        for start, end in zip(ys, ys[1:]):
            if end - start > EPS:
                dims.append(DimensionSpec(
                    "v", start, end, bounds.x_max,
                    bounds.x_max + overall_gap, fmt_mm(end - start), "chain",
                ))
    if config.dimensions.overall:
        dims.append(DimensionSpec(
            "v", bounds.y_min, right_top, bounds.x_max,
            bounds.x_max + chain_gap, fmt_mm(right_top - bounds.y_min), "overall",
        ))

    return dims


# ---------------------------------------------------------------------------
# Лестница и лифт
# ---------------------------------------------------------------------------
def build_stair_geometry(config: FloorConfig) -> StairGeometry | None:
    if config.stair_lift is None or config.stair_lift.stair is None:
        return None
    stair = config.stair_lift.stair
    rect = stair.rect
    warnings: list[str] = []

    required_steps = max(2, math.ceil(config.floor_height / stair.riser_height))
    total_steps = required_steps if required_steps % 2 == 0 else required_steps + 1
    steps_per_flight = total_steps // 2
    actual_riser = config.floor_height / float(total_steps)

    vertical = stair.direction == "vertical"
    along_start = rect.y1 if vertical else rect.x1
    along_end = rect.y2 if vertical else rect.x2
    across_start = rect.x1 if vertical else rect.y1
    across_end = rect.x2 if vertical else rect.y2
    across = across_end - across_start
    need = 2 * stair.flight_width + stair.well
    if across + EPS < need:
        raise GeometryError("Лестница не помещается по ширине: "
                            f"{across:g} < 2*{stair.flight_width:g} + {stair.well:g}")
    margin = (across - need) / 2.0

    band1 = (across_start + margin, across_start + margin + stair.flight_width)
    band2 = (band1[1] + stair.well, band1[1] + stair.well + stair.flight_width)

    run_start = along_start + stair.landing_depth
    run_end = along_end - stair.landing_depth
    run = run_end - run_start
    if run <= EPS:
        raise GeometryError("Лестница: не остаётся длины марша между площадками")

    actual_tread = run / float(steps_per_flight)
    if abs(actual_tread - stair.tread_depth) / stair.tread_depth > 0.20:
        warnings.append(
            f"stair: фактическая проступь {actual_tread:.0f} мм отличается от заданной "
            f"{stair.tread_depth:.0f} мм более чем на 20 % (марш {run:.0f} мм, "
            f"ступеней в марше {steps_per_flight})"
        )

    flights: list[FlightGeometry] = []
    landing_lines: list[Line] = []

    # Границы площадок поперёк всей лестничной клетки.
    if vertical:
        landing_lines.append((rect.x1, run_start, rect.x2, run_start))
        landing_lines.append((rect.x1, run_end, rect.x2, run_end))
    else:
        landing_lines.append((run_start, rect.y1, run_start, rect.y2))
        landing_lines.append((run_end, rect.y1, run_end, rect.y2))

    for index, band in enumerate((band1, band2)):
        step_lines: list[Line] = []
        for k in range(1, steps_per_flight):
            t = run_start + run * k / float(steps_per_flight)
            if vertical:
                step_lines.append((band[0], t, band[1], t))
            else:
                step_lines.append((t, band[0], t, band[1]))

        arrow = None
        if stair.draw_arrows:
            if vertical:
                x_center = (band[0] + band[1]) / 2.0
                if index == 0:
                    arrow = (x_center, run_start, x_center, run_end, 90.0)
                else:
                    arrow = (x_center, run_end, x_center, run_start, 270.0)
            else:
                y_center = (band[0] + band[1]) / 2.0
                if index == 0:
                    arrow = (run_start, y_center, run_end, y_center, 0.0)
                else:
                    arrow = (run_end, y_center, run_start, y_center, 180.0)

        if vertical:
            flight_rect = Rect(band[0], run_start, band[1], run_end)
        else:
            flight_rect = Rect(run_start, band[0], run_end, band[1])
        flights.append(FlightGeometry(rect=flight_rect, step_lines=step_lines, arrow=arrow))

    return StairGeometry(
        rect=rect,
        direction=stair.direction,
        required_steps=required_steps,
        total_steps=total_steps,
        steps_per_flight=steps_per_flight,
        actual_riser_mm=actual_riser,
        actual_tread_mm=actual_tread,
        flights=flights,
        landing_lines=landing_lines,
        warnings=warnings,
    )


def build_elevator_geometry(config: FloorConfig) -> ElevatorGeometry | None:
    if config.stair_lift is None or config.stair_lift.elevator is None:
        return None
    elevator = config.stair_lift.elevator
    rect = elevator.rect
    side = elevator.door_side
    if side not in ELEVATOR_DOOR_SIDES:
        raise GeometryError(f"Неизвестная сторона двери лифта: {side!r}")

    cx, cy = rect.center
    half_door = elevator.door_width / 2.0
    outline: list[Line] = []
    door_lines: list[Line] = []

    def add_side(side_name: str, x1: float, y1: float, x2: float, y2: float,
                 door_start: float, door_end: float) -> None:
        if side_name != side:
            outline.append((x1, y1, x2, y2))
            return
        if _close(y1, y2):          # горизонтальная сторона
            outline.append((x1, y1, door_start, y1))
            outline.append((door_end, y1, x2, y2))
            # Дверь лифта уходит внутрь шахты от соответствующей стороны.
            inner_y = y1 - 150.0 if side_name == "top" else y1 + 150.0
            door_lines.append((door_start, inner_y, door_end, inner_y))
            door_lines.append((door_start, y1, door_start, inner_y))
            door_lines.append((door_end, y1, door_end, inner_y))
        else:                        # вертикальная сторона
            outline.append((x1, y1, x1, door_start))
            outline.append((x1, door_end, x2, y2))
            inner_x = x1 + 150.0 if side_name == "left" else x1 - 150.0
            door_lines.append((inner_x, door_start, inner_x, door_end))
            door_lines.append((x1, door_start, inner_x, door_start))
            door_lines.append((x1, door_end, inner_x, door_end))

    if side == "top":
        add_side("top", rect.x1, rect.y2, rect.x2, rect.y2, cx - half_door, cx + half_door)
    else:
        outline.append((rect.x1, rect.y2, rect.x2, rect.y2))
    if side == "bottom":
        add_side("bottom", rect.x1, rect.y1, rect.x2, rect.y1, cx - half_door, cx + half_door)
    else:
        outline.append((rect.x1, rect.y1, rect.x2, rect.y1))
    if side == "left":
        add_side("left", rect.x1, rect.y1, rect.x1, rect.y2, cy - half_door, cy + half_door)
    else:
        outline.append((rect.x1, rect.y1, rect.x1, rect.y2))
    if side == "right":
        add_side("right", rect.x2, rect.y1, rect.x2, rect.y2, cy - half_door, cy + half_door)
    else:
        outline.append((rect.x2, rect.y1, rect.x2, rect.y2))

    # Внутренняя кабина: тонкая рамка внутри шахты, как у библиотечного лифта.
    inset = 150.0
    cab = Rect(rect.x1 + inset, rect.y1 + inset, rect.x2 - inset, rect.y2 - inset)
    cab_lines = [
        (cab.x1, cab.y1, cab.x2, cab.y1),
        (cab.x2, cab.y1, cab.x2, cab.y2),
        (cab.x2, cab.y2, cab.x1, cab.y2),
        (cab.x1, cab.y2, cab.x1, cab.y1),
    ]
    diagonals = [
        (cab.x1, cab.y1, cab.x2, cab.y2),
        (cab.x1, cab.y2, cab.x2, cab.y1),
    ]
    return ElevatorGeometry(
        rect=rect,
        door_side=side,
        door_start=(cx - half_door) if side in {"top", "bottom"} else (cy - half_door),
        door_end=(cx + half_door) if side in {"top", "bottom"} else (cy + half_door),
        outline_lines=outline,
        door_lines=door_lines,
        diagonal_lines=diagonals,
        cab_lines=cab_lines,
    )


# ---------------------------------------------------------------------------
# Подписи
# ---------------------------------------------------------------------------
def _fmt_area(area_m2: float) -> str:
    return f"{area_m2:.1f}".replace(".", ",")


def build_labels(config: FloorConfig) -> list[LabelSpec]:
    labels: list[LabelSpec] = []
    for room in config.rooms:
        show_area = config.labels.show_area if room.show_area is None else room.show_area
        show_workplaces = (config.labels.show_workplaces
                           if room.show_workplaces is None else room.show_workplaces)
        # Пустой label + show_area=false — служебная зона без подписи
        # (ниши, шахты, части коридора).
        if not room.label and not show_area and not room.is_workroom:
            continue
        if room.number:
            # Крупный номер помещения, как на планах АС/АР.
            lines: list[tuple[str, float]] = [(room.number, 6.0)]
        else:
            lines = [(text, 3.5) for text in room.label_lines]
        if show_area:
            lines.append((f"S = {_fmt_area(room.rect.area_m2)} м2", 3.0))
        if room.is_workroom and show_workplaces:
            _n_max, rm = workplaces_for_room(config, room)
            lines.append((f"РМ = {rm}", 3.0))

        x, y = room.label_pos if room.label_pos is not None else room.rect.center
        if room.kind != "corridor":
            y += 300.0

        # Не даём подписи вылезти за маленькое помещение.
        gap = 1.5
        total_paper = sum(h for _, h in lines) + gap * (len(lines) - 1)
        available_paper = min(room.rect.width, room.rect.height) * config.scale - 4.0
        if available_paper > 0 and total_paper > available_paper:
            factor = max(0.55, available_paper / total_paper)
            lines = [(text, max(1.8, height * factor)) for text, height in lines]
        labels.append(LabelSpec(room=room, x=x, y=y, lines=lines))
    return labels


# ---------------------------------------------------------------------------
# Полная геометрия и проверки
# ---------------------------------------------------------------------------
def _subtract_span(span: tuple[float, float],
                   cuts: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Вычитает интервалы из отрезка (локальный аналог builder.subtract)."""
    spans = [span]
    for cut_lo, cut_hi in cuts:
        next_spans: list[tuple[float, float]] = []
        for lo, hi in spans:
            if cut_hi <= lo or cut_lo >= hi:
                next_spans.append((lo, hi))
                continue
            if cut_lo > lo:
                next_spans.append((lo, cut_lo))
            if cut_hi < hi:
                next_spans.append((cut_hi, hi))
        spans = next_spans
    return spans


def build_socket_geometry(config: FloorConfig) -> list[SocketGeometry]:
    """Расставляет розетки RJ-45 по периметру кабинетов.

    Количество — по формуле из задания (одна розетка на рабочее место),
    точки распределяются равномерно по внутренним граням стен, двери и
    углы обходятся с отступом ``sockets.edge_margin``.
    """
    from .schema import workplaces_for_room

    if not config.sockets.enabled or not config.rooms:
        return []
    bounds = Bounds.from_rooms(config.rooms)
    margin = config.sockets.edge_margin
    result: list[SocketGeometry] = []

    for room in config.rooms:
        _, count = workplaces_for_room(config, room)
        if count <= 0:
            continue
        rect = room.rect
        half_ext = config.walls.external / 2.0
        half_par = config.walls.partition / 2.0
        left = half_ext if abs(rect.x1 - bounds.x_min) < 1e-6 else half_par
        right = half_ext if abs(rect.x2 - bounds.x_max) < 1e-6 else half_par
        bottom = half_ext if abs(rect.y1 - bounds.y_min) < 1e-6 else half_par
        top = half_ext if abs(rect.y2 - bounds.y_max) < 1e-6 else half_par

        inner_x1, inner_y1 = rect.x1 + left, rect.y1 + bottom
        inner_x2, inner_y2 = rect.x2 - right, rect.y2 - top
        # axis, линия стены (центр), грань, начало, конец, внутренняя нормаль
        sides = [
            ("h", rect.y1, inner_y1, inner_x1, inner_x2, 0.0, 1.0),
            ("v", rect.x2, inner_x2, inner_y1, inner_y2, -1.0, 0.0),
            ("h", rect.y2, inner_y2, inner_x1, inner_x2, 0.0, -1.0),
            ("v", rect.x1, inner_x1, inner_y1, inner_y2, 1.0, 0.0),
        ]

        segments: list[tuple[float, float, float, float, float, float, float]] = []
        for axis, wall_coord, coord, start, end, nx, ny in sides:
            cuts: list[tuple[float, float]] = []
            for opening in config.openings:
                if opening.kind != "door" or opening.wall != axis:
                    continue
                if abs(opening.coord - wall_coord) > 1e-6:
                    continue
                lo = max(start, opening.start)
                hi = min(end, opening.end)
                if hi > lo:
                    cuts.append((lo - margin, hi + margin))
            for lo, hi in _subtract_span((start + margin, end - margin), cuts):
                if hi - lo <= 1.0:
                    continue
                if axis == "h":
                    segments.append((lo, coord, hi, coord, hi - lo, nx, ny))
                else:
                    segments.append((coord, lo, coord, hi, hi - lo, nx, ny))

        total = sum(segment[4] for segment in segments)
        if total <= 0.0:
            continue
        for index in range(count):
            distance = (index + 0.5) * total / count
            placed = False
            for x1, y1, x2, y2, length, nx, ny in segments:
                if distance <= length:
                    ratio = distance / length
                    result.append(SocketGeometry(
                        room_id=room.id,
                        x=x1 + (x2 - x1) * ratio,
                        y=y1 + (y2 - y1) * ratio,
                        nx=nx, ny=ny,
                    ))
                    placed = True
                    break
                distance -= length
            if not placed:
                continue
    return result


def build_plan_geometry(config: FloorConfig) -> PlanGeometry:
    bounds = Bounds.from_rooms(config.rooms)
    walls = build_wall_geometry(config)
    return PlanGeometry(
        config=config,
        bounds=bounds,
        walls=walls,
        dimensions=build_dimensions(config),
        stair=build_stair_geometry(config),
        elevator=build_elevator_geometry(config),
        labels=build_labels(config),
        sockets=build_socket_geometry(config),
    )


def _rect_inside_union(rect: Rect, loops: Sequence[Sequence[Point]],
                       tolerance: float = 1.0) -> bool:
    """Проверяет, что прямоугольник лежит в объединении помещений.

    Углы проверяются с небольшим отступом внутрь: шахта лифта или лестница
    могут законно примыкать к наружной стене, и точка ровно на границе
    контура не должна считаться выходом наружу.
    """
    dx = min(tolerance, rect.width / 4.0)
    dy = min(tolerance, rect.height / 4.0)
    probes = [
        (rect.x1 + dx, rect.y1 + dy), (rect.x2 - dx, rect.y1 + dy),
        (rect.x1 + dx, rect.y2 - dy), (rect.x2 - dx, rect.y2 - dy),
        rect.center,
    ]
    return all(point_in_union(x, y, loops) for x, y in probes)


def validate_geometry(config: FloorConfig) -> tuple[list[str], list[str]]:
    """Проверяет геометрию до запуска КОМПАС.

    Возвращает ``(errors, warnings)``.  Сюда входят проверки, которые нельзя
    сделать только по данным: проёмы должны лежать на стенах, лестница/лифт —
    внутри контура, контуры должны быть невырожденными.
    """
    errors: list[str] = []
    warnings: list[str] = []

    try:
        plan = build_plan_geometry(config)
    except GeometryError as exc:
        return [f"geometry: {exc}"], warnings

    bounds = plan.bounds
    if bounds.width <= 2 * config.walls.external:
        errors.append("geometry: ширина здания меньше двух толщин наружных стен")
    if bounds.height <= 2 * config.walls.external:
        errors.append("geometry: высота здания меньше двух толщин наружных стен")

    for index, loop in enumerate(plan.walls.outer_loops):
        area = abs(signed_area(loop))
        if area <= EPS:
            errors.append(f"geometry: наружный контур #{index + 1} вырожден")
    for index, loop in enumerate(plan.walls.inner_loops):
        area = abs(signed_area(loop))
        if area <= EPS:
            errors.append(f"geometry: внутренний контур #{index + 1} вырожден")

    # Проёмы на наружных стенах: проверяем, что они действительно лежат на контуре.
    for opening in plan.walls.external_openings:
        if opening.kind not in {"door", "window"}:
            errors.append(f"openings[{opening.id}]: неизвестный тип {opening.kind!r}")
        if opening.wall not in {"h", "v"}:
            errors.append(f"openings[{opening.id}]: ось должна быть 'h' или 'v'")

    # Лестница/лифт должны лежать в объединении помещений.
    union_loops = room_union_loops(config.rooms)
    if config.stair_lift is not None:
        for label, rect in (
            ("stair", config.stair_lift.stair.rect if config.stair_lift.stair else None),
            ("elevator", config.stair_lift.elevator.rect if config.stair_lift.elevator else None),
        ):
            if rect is not None and not _rect_inside_union(rect, union_loops):
                errors.append(
                    f"stair_lift.{label}.rect: контур выходит за пределы объединения помещений"
                )
        if plan.stair is not None:
            warnings.extend(plan.stair.warnings)
        if plan.stair is not None and plan.elevator is not None:
            if plan.stair.rect.intersection_area(plan.elevator.rect) > EPS:
                errors.append("stair_lift: лестница и лифт пересекаются")

    # Слишком тонкие помещения не переживут вычитание толщины наружной стены.
    for index, room in enumerate(config.rooms):
        if min(room.rect.width, room.rect.height) <= config.walls.external:
            warnings.append(
                f"rooms[{index}]: помещение {room.name!r} уже толщины наружной стены "
                f"({config.walls.external:g} мм) — внутренний контур может быть некорректным"
            )

    return errors, warnings
