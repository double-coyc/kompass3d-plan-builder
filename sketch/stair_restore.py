# -*- coding: utf-8 -*-
"""Возврат ручной лестницы в пересобранный чертёж.

Геометрия снимается из старого документа скриптом dump_stair.py
(координаты уже в миллиметрах листа), а здесь рисуется заново на слое
«Лестница_и_лифт». Так правки лестницы сохраняются после пересборки стен.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from kompas_plan_builder import builder as B

HERE = Path(__file__).resolve().parent
STAIR = HERE / "stair_layer.json"
TARGET = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
          else HERE / "plan_floor_10.cdw")


def find_document(app7, target: Path):
    for index in range(app7.Documents.Count):
        document = app7.Documents.Item(index)
        try:
            if str(document.PathName).lower() == str(target).lower():
                return document
        except Exception:  # noqa: BLE001
            continue
    return None


def main() -> int:
    data = json.loads(STAIR.read_text(encoding="utf-8"))

    app = B.connect(True)
    app7 = app.ksGetApplication7
    document_com = find_document(app7, TARGET)
    if document_com is None:
        raise SystemExit(f"Документ не открыт в КОМПАС: {TARGET}")
    document_com.Active = True
    app7, drawing = B.get_drawing_document(app)
    document = app.ActiveDocument2D

    view_number = 1
    view_object = drawing.ViewsAndLayersManager.Views.ViewByNumber(view_number)
    layers = B.make_layers(view_object, (B.LAYER_STAIR,))
    layer_number = layers[B.LAYER_STAIR]

    document.ksOpenView(view_number)
    document.ksLayer(layer_number)
    for item in data:
        if item["t"] == "line":
            document.ksLineSeg(item["x1"], item["y1"], item["x2"], item["y2"],
                               item["style"])
        elif item["t"] == "circle":
            document.ksCircle(item["x"], item["y"], item["r"], item["style"])

    document.ksOpenView(0)
    if not document.ksSaveDocumentEx(str(TARGET), 0):
        raise SystemExit("КОМПАС не сохранил документ")
    print(f"Лестница восстановлена: {len(data)} объектов")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
