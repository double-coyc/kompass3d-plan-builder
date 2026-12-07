# -*- coding: utf-8 -*-
"""CLI: validate / reports / build / preview."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .geometry import validate_geometry
from .reports import (
    calculation_report,
    compute_view,
    coords_report,
    layout_warnings,
    write_json,
)
from .schema import ConfigError, FloorConfig, load_config

LOGGER = logging.getLogger("kompas_plan_builder.cli")
COMMANDS = {"validate", "reports", "build", "preview"}


# ---------------------------------------------------------------------------
# Пути, логирование, общие помощники
# ---------------------------------------------------------------------------
def default_paths(config_path: str | Path) -> dict[str, Path]:
    config_path = Path(config_path)
    parent = config_path.parent
    stem = config_path.stem
    return {
        "output": parent / f"plan_{stem}.cdw",
        "calc": parent / f"calc_{stem}.json",
        "coords": parent / "rooms_coords.json",
        "log": parent / f"build_{stem}.log",
        "preview": parent / "preview.svg",
    }


def setup_logging(log_path: str | Path | None, *, console_level: int = logging.INFO,
                  verbose: bool = False) -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001
            pass
    root.setLevel(logging.DEBUG if verbose else logging.INFO)

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else console_level)
    console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root.addHandler(console)

    if log_path:
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, mode="w", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
        ))
        root.addHandler(file_handler)


def load_and_validate(path: str | Path) -> FloorConfig:
    """Загрузка + семантическая + геометрическая валидация (без COM)."""
    config = load_config(path)
    errors, geometry_warnings = validate_geometry(config)
    warnings = list(config.warnings) + list(geometry_warnings)
    if errors:
        raise ConfigError(errors, warnings)
    config.warnings = warnings
    return config


def _print_error(exc: ConfigError, *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps({
            "valid": False,
            "errors": exc.errors,
            "warnings": exc.warnings,
        }, ensure_ascii=False, indent=2))
        return
    print("Конфиг не прошёл валидацию:", file=sys.stderr)
    for error in exc.errors:
        print(f"  - {error}", file=sys.stderr)
    for warning in exc.warnings:
        print(f"  ! {warning}", file=sys.stderr)


def _print_warnings(warnings: Sequence[str]) -> None:
    for warning in warnings:
        print(f"  ! {warning}", file=sys.stderr)


def _stats(config: FloorConfig, calc: dict) -> dict:
    totals = calc.get("totals", {})
    stair = calc.get("stair") or {}
    return {
        "rooms": len(config.rooms),
        "openings": len(config.openings),
        "workrooms": totals.get("workrooms_count", 0),
        "RM_total": totals.get("RM_total", 0),
        "total_area_m2": totals.get("total_area_m2", 0.0),
        "workroom_area_m2": totals.get("workroom_area_m2", 0.0),
        "stair_steps": stair.get("total_steps"),
    }


# ---------------------------------------------------------------------------
# Команды
# ---------------------------------------------------------------------------
def cmd_validate(args: argparse.Namespace) -> int:
    setup_logging(args.log, console_level=logging.WARNING, verbose=args.verbose)
    try:
        config = load_and_validate(args.config)
    except ConfigError as exc:
        _print_error(exc, as_json=args.json)
        return 2

    calc = calculation_report(config)
    view = compute_view(config)
    warnings = list(config.warnings) + layout_warnings(config, view)
    errors: list[str] = []
    if args.strict and warnings:
        errors = [f"warning-as-error: {warning}" for warning in warnings]

    valid = not errors
    if args.json:
        print(json.dumps({
            "valid": valid,
            "config": str(args.config),
            "errors": errors,
            "warnings": warnings,
            "stats": _stats(config, calc),
        }, ensure_ascii=False, indent=2))
    else:
        if valid:
            print(f"OK: {args.config}")
            stats = _stats(config, calc)
            print(
                f"  помещений: {stats['rooms']}, проёмов: {stats['openings']}, "
                f"рабочих помещений: {stats['workrooms']}, РМ: {stats['RM_total']}, "
                f"площадь: {stats['total_area_m2']} м²"
            )
            if stats["stair_steps"]:
                print(f"  ступеней лестницы (всего): {stats['stair_steps']}")
            if warnings:
                print(f"  предупреждений: {len(warnings)}")
                _print_warnings(warnings)
        else:
            print("Валидация не пройдена (strict):", file=sys.stderr)
            for error in errors:
                print(f"  - {error}", file=sys.stderr)
            _print_warnings(warnings)
    return 0 if valid else 2


def cmd_reports(args: argparse.Namespace) -> int:
    setup_logging(args.log, console_level=logging.WARNING, verbose=args.verbose)
    try:
        config = load_and_validate(args.config)
    except ConfigError as exc:
        _print_error(exc)
        return 2

    paths = default_paths(args.config)
    calc_path = Path(args.calc) if args.calc else paths["calc"]
    coords_path = Path(args.coords) if args.coords else paths["coords"]
    view = compute_view(config)
    calc = calculation_report(config)
    coords = coords_report(config, view)
    write_json(calc_path, calc)
    write_json(coords_path, coords)

    layout = layout_warnings(config, view)
    if layout:
        _print_warnings(layout)
    print(f"Записаны отчёты:\n  расчёт: {calc_path}\n  координаты: {coords_path}")
    totals = calc["totals"]
    print(
        f"  помещений: {totals['rooms_count']}, рабочих: {totals['workrooms_count']}, "
        f"РМ: {totals['RM_total']}, площадь: {totals['total_area_m2']} м², "
        f"рабочая площадь: {totals['workroom_area_m2']} м²"
    )
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    setup_logging(args.log, console_level=logging.WARNING, verbose=args.verbose)
    try:
        config = load_and_validate(args.config)
    except ConfigError as exc:
        _print_error(exc)
        return 2

    from .geometry import build_plan_geometry
    from .preview import render_svg

    view = compute_view(config)
    plan = build_plan_geometry(config)
    output = Path(args.output) if args.output else default_paths(args.config)["preview"]
    render_svg(config, plan, view, output)
    print(f"SVG-превью: {output}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    paths = default_paths(args.config)
    output = Path(args.output) if args.output else paths["output"]
    calc_path = Path(args.calc_report) if args.calc_report else paths["calc"]
    coords_path = Path(args.coords_report) if args.coords_report else paths["coords"]
    log_path = Path(args.log) if args.log else paths["log"]

    setup_logging(log_path, console_level=logging.INFO, verbose=args.verbose)
    print(f"Лог: {log_path}")

    # 1. Валидация до любого обращения к КОМПАС.
    try:
        config = load_and_validate(args.config)
    except ConfigError as exc:
        for error in exc.errors:
            LOGGER.error("Валидация: %s", error)
        for warning in exc.warnings:
            LOGGER.warning("Валидация: %s", warning)
        print("Сборка не запущена: конфиг не прошёл валидацию.", file=sys.stderr)
        return 2

    for warning in config.warnings:
        LOGGER.warning("Валидация: %s", warning)

    view = compute_view(config)
    for warning in layout_warnings(config, view):
        LOGGER.warning("Компоновка: %s", warning)

    # 2. Расчётные отчёты — тоже до КОМПАС.
    calc = calculation_report(config)
    coords = coords_report(config, view)
    write_json(calc_path, calc)
    write_json(coords_path, coords)
    LOGGER.info("Отчёты записаны: %s, %s", calc_path, coords_path)
    print(
        f"Расчёт: помещений {calc['totals']['rooms_count']}, "
        f"РМ {calc['totals']['RM_total']}, площадь {calc['totals']['total_area_m2']} м²"
    )

    if args.dry_run:
        print("Dry-run: валидация и отчёты выполнены, КОМПАС не запускался.")
        return 0

    # 3. Только теперь COM-сборка с ограниченным числом попыток.
    from .builder import BuildError, build_with_retries
    from .geometry import build_plan_geometry

    plan = build_plan_geometry(config)
    try:
        build_with_retries(
            config=config,
            output_path=output,
            plan=plan,
            view=view,
            visible=not args.hidden,
            retries=args.retries,
            log_path=log_path,
            walls_only=args.walls_only,
            include_stair=args.with_stair,
        )
    except BuildError as exc:
        LOGGER.error("%s", exc)
        print(f"Ошибка сборки: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("Непредвиденная ошибка сборки")
        print(f"Непредвиденная ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"Чертёж: {output}")
    print(f"Отчёты: {calc_path}; {coords_path}")
    print(f"Лог: {log_path}")
    return 0


# ---------------------------------------------------------------------------
# Парсер
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kompas-plan-builder",
        description="Построение архитектурного плана этажа в КОМПАС-3D по JSON-конфигу.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="подробный вывод")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(sub: argparse.ArgumentParser, log_help: str) -> None:
        sub.add_argument("config", help="путь к JSON-конфигу этажа")
        sub.add_argument("--log", help=log_help)
        sub.add_argument("-v", "--verbose", action="store_true",
                         default=argparse.SUPPRESS,
                         help="подробный вывод (можно указать после команды)")

    validate = subparsers.add_parser("validate", help="проверить конфиг без запуска КОМПАС")
    add_common(validate, "записать лог валидации в файл")
    validate.add_argument("--json", action="store_true", help="вывести отчёт в JSON")
    validate.add_argument("--strict", action="store_true",
                          help="считать предупреждения ошибками")
    validate.set_defaults(func=cmd_validate)

    reports = subparsers.add_parser("reports", help="записать JSON-отчёты без запуска КОМПАС")
    add_common(reports, "записать лог в файл")
    reports.add_argument("--calc", help="путь к JSON-отчёту по рабочим местам")
    reports.add_argument("--coords", help="путь к JSON-отчёту координат")
    reports.set_defaults(func=cmd_reports)

    build = subparsers.add_parser("build", help="проверить конфиг и собрать .cdw в КОМПАС-3D")
    add_common(build, "путь к логу сборки")
    build.add_argument("-o", "--output", help="путь к выходному .cdw")
    build.add_argument("--calc-report", help="путь к JSON-отчёту по рабочим местам")
    build.add_argument("--coords-report", help="путь к JSON-отчёту координат")
    build.add_argument("--retries", type=int, choices=(0, 1, 2), default=1,
                       help="число повторных попыток при ошибке COM (по умолчанию 1)")
    build.add_argument("--hidden", action="store_true", help="не показывать окно КОМПАС")
    build.add_argument("--dry-run", action="store_true",
                       help="только валидация и отчёты, без запуска КОМПАС")
    build.add_argument("--walls-only", action="store_true",
                       help="вывести только слои «Стены» и «Окна_и_двери» (без "
                            "лестницы, розеток, размеров и подписей)")
    build.add_argument("--with-stair", action="store_true",
                       help="в режиме --walls-only добавить слой «Лестница_и_лифт»")
    build.set_defaults(func=cmd_build)

    preview = subparsers.add_parser("preview", help="построить SVG-превью без КОМПАС")
    add_common(preview, "записать лог в файл")
    preview.add_argument("-o", "--output", help="путь к SVG")
    preview.set_defaults(func=cmd_preview)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and not args_list[0].startswith("-") and args_list[0] not in COMMANDS:
        candidate = Path(args_list[0])
        if candidate.suffix.lower() == ".json" or candidate.exists():
            args_list.insert(0, "build")
    if not args_list:
        build_parser().print_help()
        return 0

    parser = build_parser()
    args = parser.parse_args(args_list)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        _print_error(exc)
        return 2
    except KeyboardInterrupt:
        print("Прервано пользователем.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("Непредвиденная ошибка CLI")
        print(f"Непредвиденная ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
