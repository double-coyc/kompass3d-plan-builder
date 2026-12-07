# -*- coding: utf-8 -*-
"""Построение чертежа .cdw через COM-API КОМПАС-3D.

Модуль импортирует win32com только внутри функций, поэтому валидация,
отчёты и тесты работают на машинах без КОМПАС и без pywin32.
"""
from __future__ import annotations

import logging
import math
import os
import time
from pathlib import Path
from typing import Callable, Iterable, Sequence

from .geometry import (
    DimensionSpec,
    ElevatorGeometry,
    LabelSpec,
    PlanGeometry,
    Rect,
    SocketGeometry,
    StairGeometry,
    rect_union_grid,
    rect_union_loops,
)
from .reports import ViewPlacement
from .schema import FloorConfig, Opening, Sheet

logger = logging.getLogger(__name__)

KOMPAS_PROGID = "Kompas.Application.5"
KOMPAS_TYPE_LIB = "{0422828C-F174-495E-AC5D-D31014DBBE87}"

FORMAT_CONSTANTS = {"A0": 0, "A1": 1, "A2": 2, "A3": 3, "A4": 4}
CUSTOM_FORMAT = 6
SPDS_LAYOUT_STYLE = 103      # основная надпись по ГОСТ 21.501

LAYER_WALLS = "Стены"
LAYER_OPENINGS = "Окна_и_двери"
LAYER_STAIR = "Лестница_и_лифт"
LAYER_SOCKETS = "Розетки"
LAYER_DIMENSIONS = "Размеры_и_подписи"


class BuildError(RuntimeError):
    """Сборка чертежа не удалась после допустимого числа попыток."""


# ---------------------------------------------------------------------------
# COM-соединение и документ
# ---------------------------------------------------------------------------
def connect(visible: bool = True):
    import win32com.client
    from win32com.client import gencache

    try:
        gencache.EnsureModule(KOMPAS_TYPE_LIB, 0, 1, 0)
    except Exception:  # noqa: BLE001 - библиотека может быть уже зарегистрирована
        logger.debug("EnsureModule не удался, продолжаем с поздним связыванием", exc_info=True)

    try:
        app = win32com.client.gencache.EnsureDispatch(KOMPAS_PROGID)
        logger.info("Подключение к КОМПАС-3D через EnsureDispatch")
    except Exception:  # noqa: BLE001
        app = win32com.client.Dispatch(KOMPAS_PROGID)
        logger.info("Подключение к КОМПАС-3D через Dispatch (fallback)")
    app.Visible = bool(visible)
    return app


def close_if_open(app7, app, path: str | Path) -> None:
    target = os.path.normcase(os.path.abspath(str(path)))
    try:
        count = app7.Documents.Count
    except Exception:  # noqa: BLE001
        return
    for index in range(count):
        document = app7.Documents.Item(index)
        try:
            document_path = document.PathName
        except Exception:  # noqa: BLE001
            continue
        if document_path and os.path.normcase(os.path.abspath(document_path)) == target:
            logger.info("Закрываю уже открытый документ: %s", document_path)
            document.Active = True
            app.ActiveDocument2D.ksCloseDocument()
            return


def create_document(app, output_path: str | Path):
    parameter = app.GetParamStruct(35)          # ko_DocumentParam
    parameter.Init()
    parameter.type = 1                          # ksDocumentDrawing
    parameter.regime = 0
    parameter.fileName = str(output_path)
    document = app.Document2D
    if not document.ksCreateDocument(parameter):
        raise BuildError(f"КОМПАС не создал документ {output_path}")
    document = app.ActiveDocument2D
    logger.info("Создан документ: %s", output_path)
    return document


def get_drawing_document(app):
    from win32com.client import CastTo

    app7 = app.ksGetApplication7
    active = app7.ActiveDocument
    try:
        drawing = CastTo(active, "IDrawingDocument")
    except Exception:  # noqa: BLE001 - fallback для позднего связывания
        logger.debug("CastTo(IDrawingDocument) не удался, использую late binding", exc_info=True)
        drawing = active
    return app7, drawing


def apply_spds_layout(layout) -> None:
    """Включает рамку и основную надпись СПДС вместо пустого оформления."""
    try:
        default_lib = layout.LayoutLibraryFileName
        sys_dir = os.path.dirname(default_lib)
        candidates = sorted(
            name for name in os.listdir(sys_dir)
            if name.upper().startswith("SPDS_GR") and name.lower().endswith(".lyt")
        )
        if not candidates:
            logger.warning("Не найден стиль СПДС в %s", sys_dir)
            return
        target = os.path.join(sys_dir, candidates[-1])
        if os.path.normcase(target) != os.path.normcase(default_lib):
            layout.LayoutLibraryFileName = target
            layout.LayoutStyleNumber = SPDS_LAYOUT_STYLE
            layout.Update()
        logger.info("Оформление: %s, стиль %s", os.path.basename(target),
                    SPDS_LAYOUT_STYLE)
    except Exception:  # noqa: BLE001 - без оформления чертёж всё равно строится
        logger.warning("Не удалось включить оформление СПДС", exc_info=True)


def fill_stamp(drawing, config: FloorConfig) -> None:
    """Заполняет основные графы штампа (наименование и организацию)."""
    try:
        stamp = drawing.LayoutSheets.Item(0).Stamp
        title = config.view.title or f"План {config.floor} этажа"
        stamp.Text(2).Str = title
        if config.sheet.organization:
            stamp.Text(9).Str = config.sheet.organization
        stamp.Update()
    except Exception:  # noqa: BLE001
        logger.warning("Не удалось заполнить основную надпись", exc_info=True)


def set_sheet_format(drawing, sheet: Sheet) -> tuple[float, float]:
    layout = drawing.LayoutSheets.Item(0)
    apply_spds_layout(layout)
    target_w, target_h = sheet.paper_size
    desired_portrait = sheet.orientation == "portrait"

    if sheet.width is not None and sheet.height is not None:
        layout.Format.Format = CUSTOM_FORMAT
        layout.Format.FormatWidth = target_w
        layout.Format.FormatHeight = target_h
        layout.Update()
        logger.info("Лист: пользовательский формат %.1f x %.1f мм", target_w, target_h)
        return target_w, target_h

    fmt = FORMAT_CONSTANTS.get(sheet.format.upper())
    if fmt is None:
        fmt = CUSTOM_FORMAT
    layout.Format.Format = fmt
    layout.Update()

    try:
        current_portrait = bool(layout.Format.VerticalOrientation)
        if current_portrait != desired_portrait:
            layout.Format.VerticalOrientation = desired_portrait
            layout.Update()
    except Exception:  # noqa: BLE001
        logger.warning("Не удалось изменить ориентацию листа", exc_info=True)

    width = float(layout.Format.FormatWidth)
    height = float(layout.Format.FormatHeight)
    if abs(width - target_w) > 0.5 or abs(height - target_h) > 0.5:
        logger.warning(
            "Формат %s дал %.1f x %.1f мм вместо %.1f x %.1f; задаю пользовательский формат",
            sheet.format, width, height, target_w, target_h,
        )
        layout.Format.Format = CUSTOM_FORMAT
        layout.Format.FormatWidth = target_w
        layout.Format.FormatHeight = target_h
        layout.Update()
        width, height = target_w, target_h

    logger.info("Лист: %s, %.1f x %.1f мм, ориентация %s",
                sheet.format, width, height, sheet.orientation)
    return width, height


def make_layers(view, names: Sequence[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    existing = {}
    try:
        for index in range(view.Layers.Count):
            layer = view.Layers.Layer(index)
            existing[layer.Name] = layer.LayerNumber
    except Exception:  # noqa: BLE001
        pass
    for name in names:
        if name in existing:
            result[name] = existing[name]
            continue
        layer = view.Layers.Add()
        layer.Name = name
        layer.Update()
        result[name] = layer.LayerNumber
    logger.info("Слои: %s", ", ".join(f"{name}={number}" for name, number in result.items()))
    return result


# ---------------------------------------------------------------------------
# Примитивы
# ---------------------------------------------------------------------------
class PaperDocument:
    """Обёртка документа: переводит координаты модели в миллиметры листа.

    Геометрия хранится в масштабе 1:1 на листе, поэтому при копировании
    чертежа в другой лист А2 он не увеличивается в 100 раз.
    """

    def __init__(self, document, factor: float):
        self._document = document
        self._factor = factor

    def __getattr__(self, name):
        return getattr(self._document, name)

    def _xy(self, x: float, y: float) -> tuple[float, float]:
        return x * self._factor, y * self._factor

    def ksLineSeg(self, x1, y1, x2, y2, style):
        x1, y1 = self._xy(x1, y1)
        x2, y2 = self._xy(x2, y2)
        self._document.ksLineSeg(x1, y1, x2, y2, style)

    def ksArcByAngle(self, x, y, radius, a1, a2, style1, style2):
        x, y = self._xy(x, y)
        self._document.ksArcByAngle(x, y, radius * self._factor, a1, a2, style1, style2)

    def ksCircle(self, x, y, radius, style):
        x, y = self._xy(x, y)
        self._document.ksCircle(x, y, radius * self._factor, style)

    def ksPointArraw(self, x, y, angle, size):
        x, y = self._xy(x, y)
        self._document.ksPointArraw(x, y, angle, size)

    def ksText(self, x, y, angle, height, width_factor, alignment, text):
        x, y = self._xy(x, y)
        self._document.ksText(x, y, angle, height, width_factor, alignment, text)


def subtract(base: tuple[float, float], cuts: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    spans = [base]
    for cut_start, cut_end in cuts:
        next_spans: list[tuple[float, float]] = []
        for start, end in spans:
            if cut_end <= start or cut_start >= end:
                next_spans.append((start, end))
                continue
            if cut_start > start:
                next_spans.append((start, cut_start))
            if cut_end < end:
                next_spans.append((cut_end, end))
        spans = next_spans
    return spans


def polyline(document, points: Sequence[tuple[float, float]], style: int = 1) -> None:
    for first, second in zip(points, points[1:]):
        document.ksLineSeg(first[0], first[1], second[0], second[1], style)


def text_center(document, cx: float, cy: float, height_paper_mm: float,
                text: str, scale: float) -> None:
    width_paper = len(text) * 0.62 * height_paper_mm
    document.ksText(cx - (width_paper / 2.0) / scale, cy, 0,
                    height_paper_mm, 1.0, 0, text)


def draw_label(document, label: LabelSpec, scale: float) -> None:
    gap = 1.5
    total = sum(height for _, height in label.lines) + gap * (len(label.lines) - 1)
    cursor = total / 2.0
    for text, height in label.lines:
        baseline = cursor - height * 0.72
        text_center(document, label.x, label.y + baseline / scale, height, text, scale)
        cursor -= height + gap


def dim_h(document, x1: float, x2: float, y_ref: float, y_dim: float,
          text: str, scale: float, height: float = 3.5) -> None:
    sign = 1.0 if y_dim > y_ref else -1.0
    document.ksLineSeg(x1, y_ref, x1, y_dim + sign * 300, 2)
    document.ksLineSeg(x2, y_ref, x2, y_dim + sign * 300, 2)
    document.ksLineSeg(x1, y_dim, x2, y_dim, 2)
    document.ksPointArraw(x1, y_dim, 180, 2)
    document.ksPointArraw(x2, y_dim, 0, 2)
    text_center(document, (x1 + x2) / 2.0,
                y_dim + (300 if sign > 0 else 900), height, text, scale)


def dim_v(document, y1: float, y2: float, x_ref: float, x_dim: float,
          text: str, scale: float, height: float = 3.5) -> None:
    sign = 1.0 if x_dim > x_ref else -1.0
    document.ksLineSeg(x_ref, y1, x_dim + sign * 300, y1, 2)
    document.ksLineSeg(x_ref, y2, x_dim + sign * 300, y2, 2)
    document.ksLineSeg(x_dim, y1, x_dim, y2, 2)
    document.ksPointArraw(x_dim, y1, 270, 2)
    document.ksPointArraw(x_dim, y2, 90, 2)
    text_center(document, x_dim + sign * 900, (y1 + y2) / 2.0, height, text, scale)


# ---------------------------------------------------------------------------
# Двери, окна, наружные стены
# ---------------------------------------------------------------------------
def draw_door_h(document, opening: Opening, thickness: float) -> None:
    up = opening.side != "down"
    width = opening.width
    hinge = opening.start if opening.hinge == "start" else opening.end
    face = opening.coord + thickness / 2.0 if up else opening.coord - thickness / 2.0
    document.ksLineSeg(hinge, face, hinge, face + (width if up else -width), 2)
    if opening.hinge == "start":
        if up:
            document.ksArcByAngle(hinge, face, width, 0, 90, 1, 2)
        else:
            document.ksArcByAngle(hinge, face, width, 270, 360, 1, 2)
    else:
        if up:
            document.ksArcByAngle(hinge, face, width, 90, 180, 1, 2)
        else:
            document.ksArcByAngle(hinge, face, width, 180, 270, 1, 2)


def draw_door_v(document, opening: Opening, thickness: float) -> None:
    right = opening.side != "left"
    width = opening.width
    hinge = opening.start if opening.hinge == "start" else opening.end
    face = opening.coord + thickness / 2.0 if right else opening.coord - thickness / 2.0
    document.ksLineSeg(face, hinge, face + (width if right else -width), hinge, 2)
    if opening.hinge == "start":
        if right:
            document.ksArcByAngle(face, hinge, width, 0, 90, 1, 2)
        else:
            document.ksArcByAngle(face, hinge, width, 90, 180, 1, 2)
    else:
        if right:
            document.ksArcByAngle(face, hinge, width, 270, 360, 1, 2)
        else:
            document.ksArcByAngle(face, hinge, width, 180, 270, 1, 2)


def draw_door(document, opening: Opening, thickness: float) -> None:
    if opening.wall == "h":
        draw_door_h(document, opening, thickness)
    else:
        draw_door_v(document, opening, thickness)


def _window_inner_sign(opening: Opening, thickness: float,
                       rooms: Sequence) -> int:
    """Направление от оси стены в сторону помещения (+1) или наружу (-1)."""
    middle = (opening.start + opening.end) / 2.0
    probe = thickness * 1.5
    if opening.wall == "h":
        above = any(r.rect.contains_point(middle, opening.coord + probe) for r in rooms)
        below = any(r.rect.contains_point(middle, opening.coord - probe) for r in rooms)
    else:
        above = any(r.rect.contains_point(opening.coord + probe, middle) for r in rooms)
        below = any(r.rect.contains_point(opening.coord - probe, middle) for r in rooms)
    if above and not below:
        return 1
    if below and not above:
        return -1
    return 1


def draw_window(document, opening: Opening, thickness: float,
                rooms: Sequence = ()) -> None:
    """Окно как в библиотеке АС/АР: тонкие линии по граням и линия окна.

    Торцы (откосы) уже нарисованы толстым контуром объединения стен, поэтому
    здесь остаются только тонкие линии обеих граней стены и линия оконного
    блока ближе к внутренней грани.
    """
    half = thickness / 2.0
    sign = _window_inner_sign(opening, thickness, rooms)
    inner = opening.coord + sign * half
    # Вторая грань стены всегда напротив внутренней, а не «coord - half».
    outer = opening.coord - sign * half
    frame = inner - sign * thickness / 4.0
    if opening.wall == "h":
        for y in (inner, outer, frame):
            document.ksLineSeg(opening.start, y, opening.end, y, 2)
    else:
        for x in (inner, outer, frame):
            document.ksLineSeg(x, opening.start, x, opening.end, 2)


def wall_band_rects(plan: PlanGeometry, thickness: float,
                    cut_kinds: set[str]) -> list[Rect]:
    """Прямоугольники стен; наружные полосы продлены на t/2 до углов.

    Проёмы указанных видов вырезаются из полос, поэтому контур объединения
    сам даёт чистые торцы, а стыки стен остаются без лишних линий.
    """
    rects: list[Rect] = []

    for axis, coord, start, end in plan.walls.boundary_segments:
        cuts = [(op.start, op.end) for op in plan.walls.external_openings
                if op.wall == axis and abs(op.coord - coord) <= 1e-6
                and op.kind in cut_kinds]
        half = thickness / 2.0
        for a, b in subtract((start - half, end + half), cuts):
            if b - a <= 1e-6:
                continue
            if axis == "h":
                rects.append(Rect(a, coord - half, b, coord + half))
            else:
                rects.append(Rect(coord - half, a, coord + half, b))

    for segment in plan.walls.partitions:
        cuts = [(op.start, op.end) for op in segment.sorted_openings()
                if op.kind in cut_kinds]
        half = segment.thickness / 2.0
        # Продлеваем перегородку на полтолщины: её торец доходит до дальней
        # грани встречной стены, и в стыке не остаётся ступеньки.
        for a, b in subtract((segment.start - half, segment.end + half), cuts):
            if b - a <= 1e-6:
                continue
            if segment.axis == "h":
                rects.append(Rect(a, segment.coord - half, b, segment.coord + half))
            else:
                rects.append(Rect(segment.coord - half, a, segment.coord + half, b))

    return rects


# ---------------------------------------------------------------------------
# Штриховка стен (как у объектов библиотеки АС/АР)
# ---------------------------------------------------------------------------
HATCH_PITCH = 200.0      # шаг пар линий штриховки «Керамика», мм модели
HATCH_PAIR_GAP = 70.0    # расстояние между линиями в паре, мм модели


def _hatch_line(document, x1: float, y1: float, x2: float, y2: float,
                c: float) -> None:
    points: list[tuple[float, float]] = []
    for x in (x1, x2):
        y = x - c
        if y1 - 1e-6 <= y <= y2 + 1e-6:
            points.append((x, y))
    for y in (y1, y2):
        x = y + c
        if x1 - 1e-6 <= x <= x2 + 1e-6:
            points.append((x, y))
    if len(points) >= 2:
        points.sort()
        # Штриховка тонкая — контур стены рисуется отдельно основной линией.
        document.ksLineSeg(points[0][0], points[0][1],
                           points[-1][0], points[-1][1], 2)


def _hatch_rect(document, x1: float, y1: float, x2: float, y2: float,
                step: float) -> None:
    """Штриховка прямоугольника под 45° парами тонких линий.

    Библиотечная штриховка «Керамика» — две линии с малым зазором через
    каждые 200 мм. ``ksHatch`` в API5 открывает составной объект и при ошибке
    «съедает» все последующие примитивы, поэтому рисуем вручную.
    """
    if x2 - x1 <= 1e-6 or y2 - y1 <= 1e-6:
        return
    c_min = x1 - y2
    c_max = x2 - y1
    pitch = step * math.sqrt(2.0)
    pair = HATCH_PAIR_GAP * math.sqrt(2.0)
    # Общая фаза для всех прямоугольников: штриховка продолжается через стыки.
    c = math.floor(c_min / pitch) * pitch
    while c <= c_max + 1e-9:
        _hatch_line(document, x1, y1, x2, y2, c)
        _hatch_line(document, x1, y1, x2, y2, c + pair)
        c += pitch


def hatch_wall_union(document, rects: Sequence[Rect], step: float) -> None:
    """Штриховка объединения стен; проёмы уже вырезаны из прямоугольников."""
    if not rects:
        return
    xs, ys, occupied = rect_union_grid(rects)
    for i, j in occupied:
        _hatch_rect(document, xs[i], ys[j], xs[i + 1], ys[j + 1], step)


def draw_wall_union(document, plan: PlanGeometry, config) -> None:
    """Стены одним объединением: общий контур, стыки без лишних линий."""
    thickness = config.walls.external
    cut_windows = {"door", "window"}

    hatch_wall_union(document, wall_band_rects(plan, thickness, cut_windows),
                     HATCH_PITCH)

    # Окна тоже вырезаем из контура: толстые линии стены прерываются, а окно
    # рисуется тонкими линиями, как у библиотечного объекта (см. draw_window).
    contour_rects = wall_band_rects(plan, thickness, cut_windows)
    for loop in rect_union_loops(contour_rects):
        for first, second in zip(loop, list(loop[1:]) + [loop[0]]):
            document.ksLineSeg(first[0], first[1], second[0], second[1], 1)


def draw_openings(document, plan: PlanGeometry, config) -> None:
    """Двери и окна на отдельном слое поверх вырезанных проёмов."""
    thickness = config.walls.external

    for opening in plan.walls.external_openings:
        if opening.kind == "door":
            draw_door(document, opening, thickness)
        else:
            draw_window(document, opening, thickness, config.rooms)

    for segment in plan.walls.partitions:
        for opening in segment.sorted_openings():
            if opening.kind == "door":
                draw_door(document, opening, segment.thickness)
            else:
                draw_window(document, opening, segment.thickness, config.rooms)


def _draw_stair_arrow(document, x1: float, y1: float, x2: float, y2: float,
                      angle: float) -> None:
    """Стрелка лестницы: тонкий хвост, кружок у начала и открытая «галочка»."""
    document.ksLineSeg(x1, y1, x2, y2, 2)
    document.ksCircle(x1, y1, 70.0, 2)
    length = 260.0
    for delta in (-25.0, 25.0):
        rad = math.radians(angle + 180.0 + delta)
        document.ksLineSeg(x2, y2,
                           x2 + length * math.cos(rad),
                           y2 + length * math.sin(rad), 2)


def draw_stair(document, stair: StairGeometry | None) -> None:
    if stair is None:
        return
    for flight in stair.flights:
        rect = flight.rect
        # Рамка марша — основная линия, проступи — тонкие, как у библиотечной лестницы.
        polyline(document, [
            (rect.x1, rect.y1), (rect.x2, rect.y1),
            (rect.x2, rect.y2), (rect.x1, rect.y2), (rect.x1, rect.y1),
        ], 1)
        for line in flight.step_lines:
            document.ksLineSeg(*line, 2)
    for line in stair.landing_lines:
        document.ksLineSeg(*line, 2)
    for flight in stair.flights:
        if flight.arrow is not None:
            _draw_stair_arrow(document, *flight.arrow)


def draw_elevator(document, elevator: ElevatorGeometry | None) -> None:
    if elevator is None:
        return
    for line in elevator.outline_lines:
        document.ksLineSeg(*line, 1)
    for line in elevator.cab_lines:
        document.ksLineSeg(*line, 2)
    for line in elevator.diagonal_lines:
        document.ksLineSeg(*line, 2)
    for line in elevator.door_lines:
        document.ksLineSeg(*line, 2)


def draw_sockets(document, sockets: Sequence[SocketGeometry],
                 rules) -> None:
    """Треугольники розеток RJ-45 на внутренних гранях стен."""
    if not rules.enabled:
        return
    size = rules.symbol_size
    half = size / 2.0
    height = size * 0.8
    for socket in sockets:
        tx, ty = -socket.ny, socket.nx          # касательная вдоль стены
        p1 = (socket.x + tx * half, socket.y + ty * half)
        p2 = (socket.x - tx * half, socket.y - ty * half)
        apex = (socket.x + socket.nx * height, socket.y + socket.ny * height)
        document.ksLineSeg(p1[0], p1[1], p2[0], p2[1], 2)
        document.ksLineSeg(p2[0], p2[1], apex[0], apex[1], 2)
        document.ksLineSeg(apex[0], apex[1], p1[0], p1[1], 2)


def draw_dimensions(document, dimensions: Sequence[DimensionSpec],
                    scale: float, text_height: float) -> None:
    for dimension in dimensions:
        if dimension.axis == "h":
            dim_h(document, dimension.start, dimension.end,
                  dimension.ref, dimension.position, dimension.text, scale, text_height)
        else:
            dim_v(document, dimension.start, dimension.end,
                  dimension.ref, dimension.position, dimension.text, scale, text_height)


def draw_title(document, config: FloorConfig, plan: PlanGeometry,
               view: ViewPlacement) -> None:
    title = config.view.title or f"План {config.floor} этажа"
    subtitle = config.view.subtitle or f"Масштаб {config.scale_text}"
    cx = plan.bounds.center[0]
    text_center(document, cx, plan.bounds.y_max + 2000, 7.0, title, config.scale)
    text_center(document, cx, plan.bounds.y_max + 1100, 5.0, subtitle, config.scale)


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------
def build_once(config: FloorConfig, output_path: str | Path,
               plan: PlanGeometry, view: ViewPlacement,
               visible: bool = True, walls_only: bool = False,
               include_stair: bool = False):
    # КОМПАС разрешает относительные пути от своей текущей папки
    # (обычно «Документы»), поэтому в API передаём только абсолютный путь.
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    app = connect(visible)
    app7 = app.ksGetApplication7
    close_if_open(app7, app, output_path)
    if output_path.exists():
        try:
            output_path.unlink()
            logger.info("Удалён предыдущий файл: %s", output_path)
        except OSError as exc:
            raise BuildError(
                f"Не удалось удалить предыдущий файл {output_path}: {exc}. "
                "Закройте его в КОМПАС и повторите запуск."
            ) from exc

    document = create_document(app, output_path)
    app7, drawing = get_drawing_document(app)
    set_sheet_format(drawing, config.sheet)

    view_param = app.GetParamStruct(8)          # ko_ViewParam
    view_param.Init()
    view_param.x = view.x
    view_param.y = view.y
    # Геометрия переводится в миллиметры листа, поэтому вид создаётся 1:1.
    view_param.scale_ = 1.0
    title = config.view.title or f"План {config.floor} этажа"
    view_param.name = title
    result = document.ksCreateSheetView(view_param, 0)
    if isinstance(result, (tuple, list)):
        if len(result) >= 2 and not result[0]:
            raise BuildError("КОМПАС не создал вид на листе (ksCreateSheetView)")
        view_number = int(result[1]) if len(result) >= 2 else 1
    else:
        view_number = int(result) if result else 1
    logger.info("Создан вид №%s: %s, масштаб %s", view_number, title, config.scale_text)
    logger.info("Вид 1:1, геометрия переведена в миллиметры листа для копирования на А2")

    views = drawing.ViewsAndLayersManager.Views
    view_object = views.ViewByNumber(view_number)
    layer_names = ((LAYER_WALLS, LAYER_OPENINGS) if walls_only else
                   (LAYER_WALLS, LAYER_OPENINGS, LAYER_STAIR,
                    LAYER_SOCKETS, LAYER_DIMENSIONS))
    if walls_only and include_stair:
        layer_names = (LAYER_WALLS, LAYER_OPENINGS, LAYER_STAIR)
    layers = make_layers(view_object, layer_names)

    document.ksOpenView(view_number)

    # Все размеры модели уменьшаются до миллиметров листа (1:100).
    paper = PaperDocument(document, config.scale)

    document.ksLayer(layers[LAYER_WALLS])
    draw_wall_union(paper, plan, config)

    document.ksLayer(layers[LAYER_OPENINGS])
    draw_openings(paper, plan, config)

    if walls_only:
        if include_stair:
            document.ksLayer(layers[LAYER_STAIR])
            draw_stair(paper, plan.stair)
            draw_elevator(paper, plan.elevator)
    else:
        document.ksLayer(layers[LAYER_STAIR])
        draw_stair(paper, plan.stair)
        draw_elevator(paper, plan.elevator)

        document.ksLayer(layers[LAYER_SOCKETS])
        draw_sockets(paper, plan.sockets, config.sockets)

        document.ksLayer(layers[LAYER_DIMENSIONS])
        draw_dimensions(paper, plan.dimensions, config.scale,
                        config.dimensions.text_height)
        for label in plan.labels:
            draw_label(paper, label, config.scale)
        draw_title(paper, config, plan, view)
    fill_stamp(drawing, config)

    document.ksOpenView(0)
    if not document.ksSaveDocumentEx(str(output_path), 0):
        raise BuildError(f"КОМПАС не сохранил документ {output_path}")
    logger.info("Чертёж сохранён: %s", output_path)

    try:
        document.ksZoom(10.0, 10.0, view.sheet_width - 10.0, view.sheet_height - 10.0)
    except Exception:  # noqa: BLE001
        logger.warning("Не удалось выполнить команду показа листа", exc_info=True)

    return document, app


def build_with_retries(
    config: FloorConfig,
    output_path: str | Path,
    plan: PlanGeometry,
    view: ViewPlacement,
    visible: bool = True,
    retries: int = 1,
    log_path: str | Path | None = None,
    walls_only: bool = False,
    include_stair: bool = False,
):
    """Собирает чертёж, делая не более ``retries`` повторных попыток.

    ``retries`` ограничен диапазоном 0..2.  Любая ошибка COM/КОМПАС
    логируется с traceback; после исчерпания попыток выбрасывается
    :class:`BuildError` с понятной причиной.
    """
    retries = max(0, min(2, int(retries)))
    attempts = retries + 1
    logger.info("Сборка чертежа: %s (попыток: %d)", output_path, attempts)
    logger.info("Конфиг: %s, этаж %s, лист %s, масштаб %s",
                config.source or "<dict>", config.floor,
                config.sheet.format, config.scale_text)

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        logger.info("--- Попытка %d из %d ---", attempt, attempts)
        try:
            return build_once(config, output_path, plan, view, visible, walls_only,
                              include_stair)
        except Exception as exc:  # noqa: BLE001 - нужен полный traceback в лог
            last_error = exc
            logger.exception("Попытка %d из %d завершилась ошибкой", attempt, attempts)
            if attempt < attempts:
                delay = 2.0
                logger.warning("Повтор через %.1f с...", delay)
                time.sleep(delay)
            else:
                break

    reason = f"{type(last_error).__name__}: {last_error}" if last_error else "неизвестная ошибка"
    message = (
        f"Сборка остановлена после {attempts} попыток. Причина: {reason}. "
        "Подробности с traceback — в логе"
        + (f": {log_path}" if log_path else ".")
        + " Проверьте, что КОМПАС-3D запущен, документ не заблокирован и "
          "COM-регистрация доступна."
    )
    logger.error(message)
    raise BuildError(message) from last_error
