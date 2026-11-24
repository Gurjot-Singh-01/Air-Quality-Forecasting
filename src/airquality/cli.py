"""Command-line entry point: ``python -m airquality <command>``.

P2 makes the collectors and the audits real. The modelling commands stay
registered as stubs so the interface is stable before their phase lands.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from airquality.config import (
    DEFAULT_CONFIG_PATH,
    Config,
    ConfigError,
    load_config,
    summary,
    validate_config,
)

#: Commands that are part of the interface but not implemented yet.
PLANNED_COMMANDS = {
    "build-features": "P4",
    "forecast": "P4",
    "train": "P5",
    "evaluate": "P6",
}

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_BAD_INPUT = 2
EXIT_NOT_IMPLEMENTED = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="airquality",
        description=(
            "Hourly PM2.5 forecasting for Delhi Shadipur (site_113). "
            "How much of tomorrow's PM2.5 comes from pollution history alone, "
            "and what do weather forecasts add?"
        ),
    )
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=None,
        help=f"configuration file (default: {DEFAULT_CONFIG_PATH.name})",
    )
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    subparsers.add_parser("config", help="print the resolved configuration")
    subparsers.add_parser("validate", help="check the configuration for internal consistency")

    for name in ("collect-air", "collect-weather"):
        collector = subparsers.add_parser(name, help="download one series into the raw layer")
        collector.add_argument(
            "--delay", type=float, default=None, help="seconds between requests (politeness)"
        )
        collector.add_argument("--quiet", action="store_true", help="log warnings only")

    subparsers.add_parser(
        "collect-openaq",
        help="cross-check XKDR against OpenAQ and Vonter",
        description="Write reports/audit/cross_checks.md: aggregate agreement with the OpenAQ "
        "and Vonter archives. No third-party rows are redistributed.",
    )

    audit = subparsers.add_parser("audit", help="regenerate the reports in reports/audit/")
    audit.add_argument(
        "--only",
        choices=["air", "stability", "weather", "jma", "cross"],
        default=None,
        help="run one audit instead of all five",
    )
    audit.add_argument(
        "--no-download",
        action="store_true",
        help="stability audit: use cached bulk files instead of downloading",
    )

    clean = subparsers.add_parser(
        "clean",
        help="build the cleaned layer in data/interim from data/raw",
        description="Flag, never delete: grid-complete hourly UTC files with is_missing, "
        "is_sentinel, is_stuck, is_out_of_range and is_imputed. Raw data is untouched.",
    )
    clean.add_argument("--quiet", action="store_true", help="log warnings only")

    subparsers.add_parser(
        "validate-data",
        help="write reports/validation/validation_report.md from the cleaned layer",
    )
    subparsers.add_parser(
        "audit-sql",
        help="run the committed DuckDB queries in sql/ and write reports/audit/sql/",
    )
    subparsers.add_parser("eda", help="write reports/eda/eda_report.md and the figures")

    for name, phase in PLANNED_COMMANDS.items():
        subparsers.add_parser(name, help=f"planned for {phase}")
    return parser


def _load(args: argparse.Namespace) -> Config:
    return load_config(args.config)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = _load(args)
    except (ConfigError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT

    if args.command == "config":
        print(summary(config))
        return EXIT_OK

    if args.command == "validate":
        problems = validate_config(config)
        if problems:
            print(f"configuration INVALID ({config.source_path}):", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return EXIT_INVALID
        print(f"configuration OK: {config.source_path}")
        return EXIT_OK

    phase = PLANNED_COMMANDS.get(args.command)
    if phase is not None:
        print(
            f"'{args.command}' is not implemented yet: it arrives in {phase}. "
            "P1 builds the skeleton, config and I/O guards only."
        )
        return EXIT_NOT_IMPLEMENTED

    if args.command in {"collect-air", "collect-weather", "collect-openaq", "audit"}:
        return _run_p2_command(args, config)

    if args.command in {"clean", "validate-data", "audit-sql", "eda"}:
        return _run_p3_command(args, config)

    parser.print_help()
    return EXIT_BAD_INPUT


def _run_p2_command(args: argparse.Namespace, config: Config) -> int:
    """Dispatch the P2 data and audit commands, keeping the imports lazy."""
    import logging

    if args.command == "collect-air":
        from airquality import collect_air

        logging.basicConfig(
            level=logging.WARNING if args.quiet else logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
        )
        manifest = collect_air.collect(config, delay=args.delay, progress=not args.quiet)
        print(
            f"collect-air: {manifest.get('files_written', 0)} new files, "
            f"{manifest.get('total_rows', 0)} rows, "
            f"{manifest.get('requests_made', 0)} requests this run"
        )
        return EXIT_OK

    if args.command == "collect-weather":
        from airquality import collect_weather

        logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s")
        manifests = collect_weather.collect(config, delay=args.delay, progress=not args.quiet)
        for series, manifest in manifests.items():
            print(
                f"collect-weather/{series}: {len(manifest['files'])} files, "
                f"{manifest.get('total_rows', 0)} rows, "
                f"{manifest.get('requests_made', 0)} requests this run"
            )
        return EXIT_OK

    if args.command == "collect-openaq":
        from airquality import collect_openaq

        print(f"wrote {collect_openaq.run(config)}")
        return EXIT_OK

    from airquality import audit_air, audit_stability, audit_weather_jma, audit_weather_tiers

    written: list[str] = []
    if args.only in (None, "air"):
        written.append(str(audit_air.run(config)))
    if args.only in (None, "stability"):
        written.append(str(audit_stability.run(config, download=not args.no_download)))
    if args.only in (None, "weather"):
        written.append(str(audit_weather_tiers.run(config)))
    if args.only in (None, "jma"):
        written.append(str(audit_weather_jma.run(config)))
    if args.only in (None, "cross"):
        from airquality import collect_openaq

        written.append(str(collect_openaq.run(config)))
    for path in written:
        print(f"wrote {path}")
    return EXIT_OK


def _run_p3_command(args: argparse.Namespace, config: Config) -> int:
    """Dispatch the P3 cleaning and evidence commands, keeping imports lazy."""
    import logging

    if args.command == "clean":
        from airquality import clean

        logging.basicConfig(
            level=logging.WARNING if args.quiet else logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
        )
        destination = clean.run(config, quiet=args.quiet)
        print(f"wrote {destination}")
        return EXIT_OK

    if args.command == "validate-data":
        from airquality import validate

        print(f"wrote {validate.run(config)}")
        return EXIT_OK

    if args.command == "audit-sql":
        from airquality import sql_audit

        for path in sql_audit.run(config):
            print(f"wrote {path}")
        return EXIT_OK

    from airquality import eda

    print(f"wrote {eda.run(config)}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
