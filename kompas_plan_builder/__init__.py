# -*- coding: utf-8 -*-
"""Универсальный построитель архитектурных планов для КОМПАС-3D.

Пакет отделяет данные (JSON-конфиг этажа) от логики:
  * :mod:`kompas_plan_builder.schema` — модель и валидация конфига;
  * :mod:`kompas_plan_builder.geometry` — чистая геометрия;
  * :mod:`kompas_plan_builder.reports` — расчёты и JSON-отчёты;
  * :mod:`kompas_plan_builder.builder` — COM-построение .cdw;
  * :mod:`kompas_plan_builder.preview` — SVG-превью;
  * :mod:`kompas_plan_builder.cli` — CLI.
"""
from __future__ import annotations

__version__ = "0.5.0"

from .schema import (  # noqa: F401
    ConfigError,
    Elevator,
    FloorConfig,
    Opening,
    Rect,
    Room,
    Stair,
    StairLift,
    load_config,
    validate_config,
)

__all__ = [
    "__version__",
    "ConfigError",
    "Elevator",
    "FloorConfig",
    "Opening",
    "Rect",
    "Room",
    "Stair",
    "StairLift",
    "load_config",
    "validate_config",
]
