# -*- coding: utf-8 -*-
"""Простой SVG-превью плана.

Нужен для быстрой визуальной проверки геометрии без запуска КОМПАС и как
референсное изображение в examples/.  Это не замена .cdw, а схематичный
рендер тех же примитивов.
"""
from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Iterable, Sequence

from .geometry import (
    ElevatorGeometry,
    LabelSpec,
    PlanGeometry,
    StairGeometry,
    WallSegment,
    point_in_loop,
)
from .schema import FloorConfig, Opening
from .reports import ViewPlacement


def _fmt(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def _arc_points(cx: float, cy: float, radius: float,
                start_deg: float, end_deg: float, steps: int = 16) -> list[tuple[float, float]]:
    points = []
    for index in range(steps + 1):
        angle = math.radians(start_deg + (end_deg - start_deg) * index / steps)
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


class _Svg:
    def __init__(self, min_x: float, max_x: float, min_y: float, max_y: float,
                 scale: float, margin: float = 24.0):
        self.min_x = min_x
        self.max_y = max_y
        self.scale = scale
        self.margin = margin
        self.width = (max_x - min_x) * scale + 2 * margin
        self.height = (max_y - min_y) * scale + 2 * margin
        self.parts: list[str] = []

    def x(self, value: float) -> float:
        return (value - self.min_x) * self.scale + self.margin

    def y(self, value: float) -> float:
        return (self.max_y - value) * self.scale + self.margin

    def line(self, x1: float, y1: float, x2: float, y2: float,
             stroke: str = "#222", width: float = 1.0,
             dash: str | None = None) -> None:
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<line x1="{_fmt(self.x(x1))}" y1="{_fmt(self.y(y1))}" '
            f'x2="{_fmt(self.x(x2))}" y2="{_fmt(self.y(y2))}" '
            f'stroke="{stroke}" stroke-width="{width:.2f}"{dash_attr}/>'
        )

    def polyline(self, points: Sequence[tuple[float, float]], stroke: str = "#222",
                 width: float = 1.0, fill: str = "none",
                 dash: str | None = None, close: bool = False) -> None:
        if not points:
            return
        coords = " ".join(f"{_fmt(self.x(px))},{_fmt(self.y(py))}" for px, py in points)
        tag = "polygon" if close else "polyline"
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<{tag} points="{coords}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{width:.2f}" stroke-linejoin="round"{dash_attr}/>'
        )

    def path(self, d: str, fill: str = "none", stroke: str = "#222",
             width: float = 1.0, fill_rule: str | None = None) -> None:
        rule = f' fill-rule="{fill_rule}"' if fill_rule else ""
        self.parts.append(
            f'<path d="{d}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{width:.2f}" stroke-linejoin="round"{rule}/>'
        )

    def text(self, x: float, y: float, text: str, size: float,
             anchor: str = "middle", color: str = "#222",
             weight: str = "normal") -> None:
        self.parts.append(
            f'<text x="{_fmt(self.x(x))}" y="{_fmt(self.y(y))}" '
            f'font-family="Segoe UI, Arial, sans-serif" font-size="{size:.1f}" '
            f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}" '
            f'dominant-baseline="middle">{html.escape(text)}</text>'
        )

    def rect(self, x1: float, y1: float, x2: float, y2: float,
             fill: str, stroke: str = "none", width: float = 0.0) -> None:
        self.parts.append(
            f'<rect x="{_fmt(self.x(min(x1, x2)))}" y="{_fmt(self.y(max(y1, y2)))}" '
            f'width="{_fmt(abs(x2 - x1) * self.scale)}" '
            f'height="{_fmt(abs(y2 - y1) * self.scale)}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{width:.2f}"/>'
        )

    def svg(self) -> str:
        body = "\n".join(self.parts)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{self.width:.0f}" height="{self.height:.0f}" '
            f'viewBox="0 0 {self.width:.2f} {self.height:.2f}">\n'
            f'<rect width="100%" height="100%" fill="#ffffff"/>\n'
            f"{body}\n</svg>\n"
        )


def _loop_path(svg: _Svg, loop: Sequence[tuple[float, float]]) -> str:
    if not loop:
        return ""
    first = loop[0]
    parts = [f"M {_fmt(svg.x(first[0]))} {_fmt(svg.y(first[1]))}"]
    for px, py in loop[1:]:
        parts.append(f"L {_fmt(svg.x(px))} {_fmt(svg.y(py))}")
    parts.append("Z")
    return " ".join(parts)


def _door_arc(hinge: str, up: bool) -> tuple[float, float]:
    """Квадрант дуги для горизонтальной двери (створка смотрит вверх/вниз)."""
    if hinge == "start":
        return (0.0, 90.0) if up else (270.0, 360.0)
    return (90.0, 180.0) if up else (180.0, 270.0)


def _door_arc_vertical(hinge: str, right: bool) -> tuple[float, float]:
    """Квадрант дуги для вертикальной двери (створка смотрит вправо/влево).

    Для вертикальной стены закрытое положение створки — вдоль стены, поэтому
    квадрант зависит и от стороны открывания, и от петли.
    """
    if hinge == "start":
        return (0.0, 90.0) if right else (90.0, 180.0)
    return (270.0, 360.0) if right else (180.0, 270.0)


def _draw_opening(svg: _Svg, opening: Opening, thickness: float,
                  scale: float) -> None:
    if opening.wall == "h":
        up = opening.side != "down"
        width = opening.end - opening.start
        hinge_x = opening.start if opening.hinge == "start" else opening.end
        face = opening.coord + thickness / 2.0 if up else opening.coord - thickness / 2.0
        leaf_end = face + (width if up else -width)
        svg.line(hinge_x, face, hinge_x, leaf_end, "#555", max(1.0, 1.0), None)
        a1, a2 = _door_arc(opening.hinge, up)
        svg.polyline(_arc_points(hinge_x, face, width, a1, a2), "#777", 0.8)
    else:
        right = opening.side != "left"
        width = opening.end - opening.start
        hinge_y = opening.start if opening.hinge == "start" else opening.end
        face = opening.coord + thickness / 2.0 if right else opening.coord - thickness / 2.0
        leaf_end = face + (width if right else -width)
        svg.line(face, hinge_y, leaf_end, hinge_y, "#555", 1.0, None)
        a1, a2 = _door_arc_vertical(opening.hinge, right)
        svg.polyline(_arc_points(face, hinge_y, width, a1, a2), "#777", 0.8)


def _draw_partitions(svg: _Svg, partitions: Sequence[WallSegment],
                     scale: float) -> None:
    for segment in partitions:
        width = max(2.0, segment.thickness * scale)
        cuts = [(op.start, op.end) for op in segment.sorted_openings()]
        spans = [(segment.start, segment.end)]
        for cut_start, cut_end in cuts:
            next_spans = []
            for a, b in spans:
                if cut_end <= a or cut_start >= b:
                    next_spans.append((a, b))
                    continue
                if cut_start > a:
                    next_spans.append((a, cut_start))
                if cut_end < b:
                    next_spans.append((cut_end, b))
            spans = next_spans
        for a, b in spans:
            if segment.axis == "h":
                svg.line(a, segment.coord, b, segment.coord, "#222", width)
            else:
                svg.line(segment.coord, a, segment.coord, b, "#222", width)
        for opening in segment.sorted_openings():
            _draw_opening(svg, opening, segment.thickness, scale)


def _draw_stair(svg: _Svg, stair: StairGeometry | None) -> None:
    if stair is None:
        return
    for flight in stair.flights:
        rect = flight.rect
        svg.polyline([
            (rect.x1, rect.y1), (rect.x2, rect.y1),
            (rect.x2, rect.y2), (rect.x1, rect.y2),
        ], "#444", 0.9, close=True)
        for line in flight.step_lines:
            svg.line(*line, "#666", 0.7)
    for line in stair.landing_lines:
        svg.line(*line, "#444", 0.9)
    for flight in stair.flights:
        if flight.arrow is not None:
            x1, y1, x2, y2, _angle = flight.arrow
            svg.line(x1, y1, x2, y2, "#333", 1.0, dash="6 3")
            # маленькая стрелка
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy) or 1.0
            ux, uy = dx / length, dy / length
            px, py = -uy, ux
            tip_len = max(300.0, length * 0.08)
            svg.polyline([
                (x2 - ux * tip_len + px * tip_len * 0.5, y2 - uy * tip_len + py * tip_len * 0.5),
                (x2, y2),
                (x2 - ux * tip_len - px * tip_len * 0.5, y2 - uy * tip_len - py * tip_len * 0.5),
            ], "#333", 1.0)


def _draw_elevator(svg: _Svg, elevator: ElevatorGeometry | None) -> None:
    if elevator is None:
        return
    for line in elevator.outline_lines:
        svg.line(*line, "#222", 1.2)
    for line in elevator.diagonal_lines:
        svg.line(*line, "#666", 0.9, dash="8 4")
    for line in elevator.door_lines:
        svg.line(*line, "#555", 0.9)


def _draw_dimensions(svg: _Svg, plan: PlanGeometry, config: FloorConfig,
                     text_size: float) -> None:
    for dimension in plan.dimensions:
        if dimension.axis == "h":
            sign = 1.0 if dimension.position > dimension.ref else -1.0
            svg.line(dimension.start, dimension.ref, dimension.start,
                     dimension.position + sign * 300, "#777", 0.6)
            svg.line(dimension.end, dimension.ref, dimension.end,
                     dimension.position + sign * 300, "#777", 0.6)
            svg.line(dimension.start, dimension.position, dimension.end,
                     dimension.position, "#555", 0.8)
            svg.line(dimension.start, dimension.position,
                     dimension.start + 250, dimension.position + 250, "#555", 0.8)
            svg.line(dimension.end, dimension.position,
                     dimension.end - 250, dimension.position + 250, "#555", 0.8)
            text_y = dimension.position + (300 if sign > 0 else 900)
            svg.text((dimension.start + dimension.end) / 2.0, text_y,
                     dimension.text, text_size, "middle", "#333")
        else:
            sign = 1.0 if dimension.position > dimension.ref else -1.0
            svg.line(dimension.ref, dimension.start, dimension.position + sign * 300,
                     dimension.start, "#777", 0.6)
            svg.line(dimension.ref, dimension.end, dimension.position + sign * 300,
                     dimension.end, "#777", 0.6)
            svg.line(dimension.position, dimension.start, dimension.position,
                     dimension.end, "#555", 0.8)
            svg.line(dimension.position, dimension.start,
                     dimension.position + 250, dimension.start + 250, "#555", 0.8)
            svg.line(dimension.position, dimension.end,
                     dimension.position - 250, dimension.end - 250, "#555", 0.8)
            svg.text(dimension.position + sign * 900,
                     (dimension.start + dimension.end) / 2.0,
                     dimension.text, text_size, "middle", "#333")


def _draw_labels(svg: _Svg, labels: Sequence[LabelSpec], config: FloorConfig) -> None:
    gap = 1.5
    for label in labels:
        total = sum(height for _, height in label.lines) + gap * (len(label.lines) - 1)
        cursor = total / 2.0
        for text, height in label.lines:
            baseline = cursor - height * 0.72
            model_y = label.y + baseline / config.scale
            font_size = max(8.0, height / config.scale * svg.scale * 1.15)
            svg.text(label.x, model_y, text, font_size, "middle", "#111")
            cursor -= height + gap


def render_svg(config: FloorConfig, plan: PlanGeometry,
               view: ViewPlacement | None = None,
               output_path: str | Path = "preview.svg") -> Path:
    bounds = plan.bounds
    margin_model = 4500.0
    min_x = bounds.x_min - margin_model
    max_x = bounds.x_max + margin_model
    min_y = bounds.y_min - margin_model
    max_y = bounds.y_max + 3000.0

    target_width = 1600.0
    target_height = 1000.0
    scale = min(target_width / (max_x - min_x), target_height / (max_y - min_y))
    svg = _Svg(min_x, max_x, min_y, max_y, scale)

    # Заливка стен: even-odd между наружным и внутренним контурами.
    path_parts = []
    for loop in plan.walls.outer_loops + plan.walls.inner_loops:
        path_parts.append(_loop_path(svg, loop))
    if path_parts:
        svg.path(" ".join(path_parts), fill="#e8e8e8", stroke="#333",
                 width=1.4, fill_rule="evenodd")

    _draw_partitions(svg, plan.walls.partitions, scale)

    # Наружные проёмы: «стираем» полосу стены и рисуем символ.
    for opening in plan.walls.external_openings:
        if opening.wall == "h":
            svg.rect(opening.start, opening.coord - config.walls.external / 2.0,
                     opening.end, opening.coord + config.walls.external / 2.0,
                     "#ffffff")
        else:
            svg.rect(opening.coord - config.walls.external / 2.0, opening.start,
                     opening.coord + config.walls.external / 2.0, opening.end,
                     "#ffffff")
        _draw_opening(svg, opening, config.walls.external, scale)

    _draw_stair(svg, plan.stair)
    _draw_elevator(svg, plan.elevator)

    text_size = max(9.0, config.dimensions.text_height / config.scale * scale * 0.9)
    _draw_dimensions(svg, plan, config, text_size)
    _draw_labels(svg, plan.labels, config)

    title = config.view.title or f"План {config.floor} этажа"
    subtitle = config.view.subtitle or f"Масштаб {config.scale_text}"
    title_size = max(14.0, 7.0 / config.scale * scale * 0.95)
    subtitle_size = max(10.0, 5.0 / config.scale * scale * 0.95)
    cx = bounds.center[0]
    svg.text(cx, bounds.y_max + 2000, title, title_size, "middle", "#111", "bold")
    svg.text(cx, bounds.y_max + 900, subtitle, subtitle_size, "middle", "#333")

    footer = (f"{config.project} · этаж {config.floor} · {config.scale_text} · "
              f"рабочих помещений: {sum(1 for room in config.rooms if room.is_workroom)}")
    svg.text((min_x + max_x) / 2.0, min_y + 600, footer,
             max(8.0, subtitle_size * 0.8), "middle", "#666")

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg.svg(), encoding="utf-8")
    return output_path
