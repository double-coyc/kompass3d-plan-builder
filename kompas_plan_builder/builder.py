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
    StairGeometry,
    WallSegment,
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
LAYER_STAIR = "Лестница_и_лифт"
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


def wall_h(document, y: float, x1: float, x2: float, thickness: float,
           openings: Iterable[tuple[float, float]] = ()) -> None:
    for start, end in subtract((x1, x2), openings):
        # Контур стены — толстая линия, как у объекта «Стена» библиотеки АС/АР.
        document.ksLineSeg(start, y - thickness / 2, end, y - thickness / 2, 1)
        document.ksLineSeg(start, y + thickness / 2, end, y + thickness / 2, 1)
        document.ksLineSeg(start, y - thickness / 2, start, y + thickness / 2, 1)
        document.ksLineSeg(end, y - thickness / 2, end, y + thickness / 2, 1)


def wall_v(document, x: float, y1: float, y2: float, thickness: float,
           openings: Iterable[tuple[float, float]] = ()) -> None:
    for start, end in subtract((y1, y2), openings):
        document.ksLineSeg(x - thickness / 2, start, x - thickness / 2, end, 1)
        document.ksLineSeg(x + thickness / 2, start, x + thickness / 2, end, 1)
        document.ksLineSeg(x - thickness / 2, start, x + thickness / 2, start, 1)
        document.ksLineSeg(x - thickness / 2, end, x + thickness / 2, end, 1)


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


def draw_window(document, opening: Opening, thickness: float) -> None:
    if opening.wall == "h":
        document.ksLineSeg(opening.start, opening.coord,
                           opening.end, opening.coord, 2)
        document.ksLineSeg(opening.start, opening.coord - thickness / 4.0,
                           opening.end, opening.coord - thickness / 4.0, 2)
        document.ksLineSeg(opening.start, opening.coord + thickness / 4.0,
                           opening.end, opening.coord + thickness / 4.0, 2)
    else:
        document.ksLineSeg(opening.coord, opening.start,
                           opening.coord, opening.end, 2)
        document.ksLineSeg(opening.coord - thickness / 4.0, opening.start,
                           opening.coord - thickness / 4.0, opening.end, 2)
        document.ksLineSeg(opening.coord + thickness / 4.0, opening.start,
                           opening.coord + thickness / 4.0, opening.end, 2)


def _matching_external_openings(
    edge_axis: str, edge_coord: float, thickness: float,
    openings: Sequence[Opening],
) -> list[Opening]:
    half = thickness / 2.0
    result: list[Opening] = []
    for opening in openings:
        if opening.wall != edge_axis:
            continue
        if abs(abs(opening.coord - edge_coord) - half) <= 1e-6:
            result.append(opening)
    return result


def draw_external_loop(document, loop: Sequence[tuple[float, float]],
                       openings: Sequence[Opening], thickness: float) -> None:
    for first, second in zip(loop, list(loop[1:]) + [loop[0]]):
        x1, y1 = first
        x2, y2 = second
        if abs(y1 - y2) <= 1e-6:                 # горизонтальное ребро
            start, end = sorted((x1, x2))
            cuts = [(op.start, op.end)
                    for op in _matching_external_openings("h", y1, thickness, openings)]
            for a, b in subtract((start, end), cuts):
                if x1 <= x2:
                    document.ksLineSeg(a, y1, b, y2, 1)
                else:
                    document.ksLineSeg(b, y1, a, y2, 1)
        elif abs(x1 - x2) <= 1e-6:               # вертикальное ребро
            start, end = sorted((y1, y2))
            cuts = [(op.start, op.end)
                    for op in _matching_external_openings("v", x1, thickness, openings)]
            for a, b in subtract((start, end), cuts):
                if y1 <= y2:
                    document.ksLineSeg(x1, a, x2, b, 1)
                else:
                    document.ksLineSeg(x1, b, x2, a, 1)
        else:
            document.ksLineSeg(x1, y1, x2, y2, 1)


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
    c = c_min
    while c <= c_max + 1e-9:
        _hatch_line(document, x1, y1, x2, y2, c)
        _hatch_line(document, x1, y1, x2, y2, c + pair)
        c += pitch


def _hatch_span(document, axis: str, coord: float, start: float, end: float,
                thickness: float, step: float) -> None:
    if end - start <= 1e-6:
        return
    if axis == "h":
        _hatch_rect(document, start, coord - thickness / 2.0,
                    end, coord + thickness / 2.0, step)
    else:
        _hatch_rect(document, coord - thickness / 2.0, start,
                    coord + thickness / 2.0, end, step)


def hatch_walls(document, plan: PlanGeometry, external_thickness: float) -> None:
    """Штриховка наружных стен и перегородок с учётом проёмов."""
    for axis, coord, start, end in plan.walls.boundary_segments:
        cuts = [(op.start, op.end) for op in plan.walls.external_openings
                if op.wall == axis and abs(op.coord - coord) <= 1e-6]
        for a, b in subtract((start, end), cuts):
            _hatch_span(document, axis, coord, a, b, external_thickness, HATCH_PITCH)

    for segment in plan.walls.partitions:
        cuts = [(op.start, op.end) for op in segment.sorted_openings()]
        for a, b in subtract((segment.start, segment.end), cuts):
            _hatch_span(document, segment.axis, segment.coord, a, b,
                        segment.thickness, HATCH_PITCH)


def draw_external_walls(document, plan: PlanGeometry, thickness: float) -> None:
    openings = plan.walls.external_openings
    for loop in plan.walls.outer_loops:
        draw_external_loop(document, loop, openings, thickness)
    for loop in plan.walls.inner_loops:
        draw_external_loop(document, loop, openings, thickness)

    # Торцы проёмов в наружной стене и полотна/окна.
    for opening in openings:
        if opening.wall == "h":
            for x in (opening.start, opening.end):
                document.ksLineSeg(x, opening.coord - thickness / 2.0,
                                   x, opening.coord + thickness / 2.0, 1)
        else:
            for y in (opening.start, opening.end):
                document.ksLineSeg(opening.coord - thickness / 2.0, y,
                                   opening.coord + thickness / 2.0, y, 1)
        if opening.kind == "door":
            draw_door(document, opening, thickness)
        else:
            draw_window(document, opening, thickness)


def draw_partitions(document, partitions: Sequence[WallSegment]) -> None:
    for segment in partitions:
        intervals = [(op.start, op.end) for op in segment.sorted_openings()]
        if segment.axis == "h":
            wall_h(document, segment.coord, segment.start, segment.end,
                   segment.thickness, intervals)
        else:
            wall_v(document, segment.coord, segment.start, segment.end,
                   segment.thickness, intervals)
        for opening in segment.sorted_openings():
            if opening.kind == "door":
                draw_door(document, opening, segment.thickness)
            else:
                draw_window(document, opening, segment.thickness)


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
    for line in elevator.diagonal_lines:
        document.ksLineSeg(*line, 2)
    for line in elevator.door_lines:
        document.ksLineSeg(*line, 2)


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
               visible: bool = True):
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
    view_param.scale_ = view.scale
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

    views = drawing.ViewsAndLayersManager.Views
    view_object = views.ViewByNumber(view_number)
    layers = make_layers(view_object, (LAYER_WALLS, LAYER_STAIR, LAYER_DIMENSIONS))

    document.ksOpenView(view_number)

    document.ksLayer(layers[LAYER_WALLS])
    hatch_walls(document, plan, config.walls.external)
    draw_external_walls(document, plan, config.walls.external)
    draw_partitions(document, plan.walls.partitions)

    document.ksLayer(layers[LAYER_STAIR])
    draw_stair(document, plan.stair)
    draw_elevator(document, plan.elevator)

    document.ksLayer(layers[LAYER_DIMENSIONS])
    draw_dimensions(document, plan.dimensions, config.scale,
                    config.dimensions.text_height)
    for label in plan.labels:
        draw_label(document, label, config.scale)
    draw_title(document, config, plan, view)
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
            return build_once(config, output_path, plan, view, visible)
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
