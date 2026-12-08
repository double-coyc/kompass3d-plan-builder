# -*- coding: utf-8 -*-
"""Номера помещений и размеры по образцу чертежа 13-го этажа.

Документ не пересобирается (правки лестницы сохраняются): открывается
существующий файл, очищается слой «Размеры_и_подписи» и заново заполняется:
  * номера помещений 1001…1010 и подпись «Туалет»;
  * по каждому помещению — ширина и глубина, значения в метрах;
  * габаритные размеры 42 и 30 м внутри плана.

Схема повторяет образец 13этаж(18в)Иванов.cdw:
  * номер помещения — по центру, чуть выше размерной линии ширины;
  * ширина — горизонтальная размерная линия на 42 % высоты помещения;
  * глубина — вертикальная размерная линия на 38 % ширины, текст слева;
  * размерный текст — 3,5 мм, значения в метрах через запятую.
"""
from __future__ import annotations

import sys
from pathlib import Path

from kompas_plan_builder import builder as B
from kompas_plan_builder.schema import load_config

HERE = Path(__file__).resolve().parent
TARGET = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
          else HERE / "plan_floor_10.cdw")
# Второй аргумент — конфиг этажа (по умолчанию 10-й этаж).
CONFIG = (Path(sys.argv[2]).resolve() if len(sys.argv) > 2
          else HERE / "floor_10_sketch.json")

WALL_HALF = 150.0          # половина толщины стены, мм
NUMBER_HEIGHT = 6.0        # параметр ksText: фактическая высота 8,86 мм
SERVICE_HEIGHT = 3.5       # параметр ksText: фактическая высота 5,17 мм
DIM_HEIGHT = 3.5           # параметр ksText: фактическая высота 5,17 мм
DIM_STYLE = 2              # тонкая линия

WIDTH_LINE_RATIO = 0.42    # положение линии ширины по высоте помещения
DEPTH_LINE_RATIO = 0.376   # положение линии глубины по ширине помещения
NUMBER_OFFSET = 900.0      # номер над размерной линией ширины, мм модели
VALUE_OFFSET = 250.0       # текст ширины над линией, мм модели

# Габаритные размеры (внутри плана, как в образце). Положение линий можно
# переопределить аргументами: annotate.py <файл> <конфиг> <OVERALL_Y> <OVERALL_X>.
OVERALL_Y = float(sys.argv[3]) if len(sys.argv) > 3 else 15000.0
OVERALL_X = float(sys.argv[4]) if len(sys.argv) > 4 else 10000.0


def find_document(app7, target: Path):
    for index in range(app7.Documents.Count):
        document = app7.Documents.Item(index)
        try:
            if str(document.PathName).lower() == str(target).lower():
                return document
        except Exception:  # noqa: BLE001
            continue
    return None


def fmt_m(value_mm: float) -> str:
    text = f"{value_mm / 1000.0:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def main() -> int:
    config = load_config(CONFIG)
    target = TARGET.resolve()

    app = B.connect(True)
    app7 = app.ksGetApplication7
    document_com = find_document(app7, target)
    if document_com is None:
        raise SystemExit(f"Документ не открыт в КОМПАС: {target}")

    document_com.Active = True
    app7, drawing = B.get_drawing_document(app)
    document = app.ActiveDocument2D

    view_number = 1
    view_object = drawing.ViewsAndLayersManager.Views.ViewByNumber(view_number)
    layers = B.make_layers(view_object, (B.LAYER_DIMENSIONS,))
    layer = None
    for index in range(view_object.Layers.Count):
        candidate = view_object.Layers.Layer(index)
        if candidate.Name == B.LAYER_DIMENSIONS:
            layer = candidate
            break
    if layer is None:
        raise SystemExit("Не найден слой «Размеры_и_подписи»")

    # --- очистить прежние размеры и подписи ---
    existing = layer.GetLayerObjects(0)
    if existing is None:
        existing = []
    elif not isinstance(existing, tuple):
        existing = [existing]
    for obj in existing:
        obj.Delete()
    view_object.Update()

    document.ksOpenView(view_number)
    paper = B.PaperDocument(document, config.scale)
    document.ksLayer(layers[B.LAYER_DIMENSIONS])

    scale = config.scale

    def text_center(x: float, y: float, height: float, value: str) -> None:
        B.text_center(paper, x, y, height, value, scale)

    def text_rotated(x: float, y: float, height: float, value: str) -> None:
        """Текст вдоль вертикальной размерной линии (читается снизу вверх)."""
        width_paper = len(value) * 0.62 * height
        paper.ksText(x, y - (width_paper / 2.0) / scale, 90,
                     height, 1.0, 0, value)

    def line_h(x1: float, x2: float, y: float, value: str) -> None:
        paper.ksLineSeg(x1, y, x2, y, DIM_STYLE)
        paper.ksPointArraw(x1, y, 180, 2)
        paper.ksPointArraw(x2, y, 0, 2)
        text_center((x1 + x2) / 2.0, y + VALUE_OFFSET, DIM_HEIGHT, value)

    def line_v(y1: float, y2: float, x: float, value: str) -> None:
        paper.ksLineSeg(x, y1, x, y2, DIM_STYLE)
        paper.ksPointArraw(x, y1, 270, 2)
        paper.ksPointArraw(x, y2, 90, 2)
        text_rotated(x, (y1 + y2) / 2.0, DIM_HEIGHT, value)

    # --- помещения: номер/подпись + ширина и глубина ---
    for room in config.rooms:
        rect = room.rect
        if room.kind not in ("room", "service"):
            continue

        cx, cy = rect.center
        width = rect.x2 - rect.x1
        height = rect.y2 - rect.y1
        width_line_y = rect.y1 + WIDTH_LINE_RATIO * height
        depth_line_x = rect.x1 + DEPTH_LINE_RATIO * width

        if room.number:
            text_center(cx, width_line_y + NUMBER_OFFSET,
                        NUMBER_HEIGHT, room.number)
        elif room.label:
            text_center(cx, width_line_y + NUMBER_OFFSET,
                        SERVICE_HEIGHT, room.label[0])

        line_h(rect.x1 + WALL_HALF, rect.x2 - WALL_HALF,
               width_line_y, fmt_m(width))
        line_v(rect.y1 + WALL_HALF, rect.y2 - WALL_HALF,
               depth_line_x, fmt_m(height))

    # --- габариты ---
    line_h(WALL_HALF, 42000.0 - WALL_HALF, OVERALL_Y, "42")
    line_v(WALL_HALF, 30000.0 - WALL_HALF, OVERALL_X, "30")

    document.ksOpenView(0)
    if not document.ksSaveDocumentEx(str(target), 0):
        raise SystemExit("КОМПАС не сохранил документ")
    print(f"Готово: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
