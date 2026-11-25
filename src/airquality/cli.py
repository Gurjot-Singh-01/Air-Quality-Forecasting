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
    "train": "P5",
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

    subparsers.add_parser(
        "splits",
        help="write the frozen split registry and print the folds",
        description="Write data/splits/splits.json: five chronological folds, each with a "
        "192 h purge gap, the per-horizon last admissible origin, the frozen test "
        "window, the measured row counts and a SHA-256 of the content.",
    )
    subparsers.add_parser(
        "build-features",
        help="write reports/baselines/features.md: the feature blocks and row counts",
    )
    forecast = subparsers.add_parser(
        "forecast",
        help="produce a 24-hour demonstration forecast and a figure",
        description="One command from the cleaned layer to a 24-hour forecast for the "
        "primary station, with timestamps in Asia/Kolkata. A baseline, not a tuned "
        "model, and a demonstration on bundled artefacts rather than a live service.",
    )
    forecast.add_argument(
        "--origin",
        default=None,
        help="forecast origin in local time, e.g. '2025-08-20 18:00' "
        "(default: the last observed hour)",
    )
    forecast.add_argument(
        "--model",
        choices=["persistence", "seasonal_persistence", "climatology"],
        default="persistence",
        help="which baseline issues the forecast (default: persistence)",
    )
    forecast.add_argument(
        "--horizon-hours", type=int, default=None, help="horizons to issue (default: 24)"
    )
    evaluate = subparsers.add_parser(
        "evaluate",
        help="score the baselines on the walk-forward validation folds",
        description="Write reports/baselines/evaluation_validation.md: per-horizon MAE, "
        "RMSE, bias and skill against persistence, the 24-hour-mean exceedance "
        "precision/recall/F1 with confusion counts, the instantaneous hourly rate, "
        "the daily exceedance counts and the per-season breakdown. Validation folds "
        "only; the frozen test window is never scored.",
    )
    evaluate.add_argument(
        "--no-smoke",
        action="store_true",
        help="skip the ridge feature-pipeline smoke test",
    )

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

    if args.command in {"splits", "build-features", "forecast", "evaluate"}:
        return _run_p4_command(args, config)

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


def _run_p4_command(args: argparse.Namespace, config: Config) -> int:
    """Dispatch the P4 split, feature, forecast and evaluation commands."""
    if args.command == "splits":
        from airquality import splits

        destination = splits.run(config)
        print(splits.describe(config))
        print(f"wrote {destination}")
        return EXIT_OK

    if args.command == "build-features":
        from airquality import features

        print(features.describe(config))
        print(f"wrote {features.report(config)}")
        return EXIT_OK

    if args.command == "forecast":
        import pandas as pd

        from airquality import forecast, io

        try:
            result, path = forecast.run(
                config,
                origin=args.origin,
                model=args.model,
                horizon_hours=args.horizon_hours,
            )
        except (forecast.ForecastError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_BAD_INPUT

        issued = pd.Timestamp(result["origin_utc"].iloc[0]).tz_convert(config.local_timezone)
        targets = io.to_local(result["target_utc"], timezone=config.local_timezone)
        print(f"{config.station_primary.name} ({config.station_primary.station_id}), "
              f"PM2.5 in {config.target_unit}")
        print(f"forecast origin: {issued:%Y-%m-%d %H:%M} IST "
              f"({result['origin_utc'].iloc[0]})")
        print(f"model          : {result['model'].iloc[0]} (a baseline, not a tuned model)")
        print("")
        print("  target (IST)          horizon   predicted   observed")
        for stamp, horizon, prediction, observed in zip(
            targets, result["horizon"], result["prediction"], result["observed"], strict=True
        ):
            seen = "     -" if pd.isna(observed) else f"{observed:>6.1f}"
            print(f"  {stamp:%Y-%m-%d %H:%M}      {horizon:>2} h   {prediction:>9.1f}   {seen}")
        print("")
        print(forecast.STALE_NOTE)
        print(f"wrote {path}")
        return EXIT_OK

    from airquality import evaluate

    print(f"wrote {evaluate.run(config, include_smoke=not args.no_smoke)}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
