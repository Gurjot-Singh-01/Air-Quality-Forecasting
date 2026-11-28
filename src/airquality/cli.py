"""Command-line entry point: ``python -m airquality <command>``.

Every command here does real work: collect (P2), clean and audit (P3), split,
feature, forecast and evaluate (P4), and benchmark (P5).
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
    subparsers.add_parser(
        "train",
        help="run the P5 walk-forward benchmark and write the reports",
        description="Fit every configured candidate under every horizon strategy on the "
        "walk-forward validation folds, score them against persistence on identical "
        "rows, and write reports/benchmarks/model_benchmark.md and .json plus "
        "reports/figures/09_model_benchmark.png. Untuned by design: the P6 search is "
        "`airquality tune`.",
    )

    subparsers.add_parser(
        "tune",
        help="P6: search hyper-parameters inside each fold's training window",
        description="Search the configured grid strictly inside each fold's training "
        "window (the last `models.tuning.inner_validation_days` are the inner slice), fit "
        "the tuned and untuned arms on identical rows, and write "
        "reports/benchmarks/p6_tuning.md and .json plus reports/figures/10_tuning.png. "
        "The validation block is never seen by the search.",
    )
    subparsers.add_parser(
        "importance",
        help="P6: permutation importance per tier and horizon group",
        description="Measure permutation importance on the validation rows with the tuned "
        "model and settle the long-lag switch. Writes "
        "reports/benchmarks/p6_importance.md and reports/figures/11_feature_importance.png.",
    )
    subparsers.add_parser(
        "errors",
        help="P6: where the tuned model fails -- season, hour, regime, missingness",
        description="Error analysis in ug/m3: per season, hour of day, concentration "
        "regime, recent-history staleness, and the ten worst cases. Writes "
        "reports/benchmarks/p6_error_analysis.md and reports/figures/12_error_analysis.png.",
    )
    subparsers.add_parser(
        "ablate",
        help="P6: the W0/W1/W2/W3 ablation on one row set and one training period",
        description="Answer the project's central question: how much W1 adds over W0, and "
        "how much the deployable W2 adds over W1, at h = 12 and h = 24. Writes "
        "reports/benchmarks/p6_ablation.md and reports/figures/15_tier_ablation.png. W3 is "
        "reported once, as a labelled upper bound, never as a feature.",
    )
    subparsers.add_parser(
        "intervals",
        help="P6: block conformal prediction intervals and their coverage",
        description="Calibrate split-conformal intervals on the inside of each training "
        "window with a 24-hour block nonconformity score, and report empirical coverage "
        "against nominal at 80, 90 and 95 percent. Writes "
        "reports/benchmarks/p6_intervals.md and reports/figures/13_intervals.png.",
    )
    subparsers.add_parser(
        "bootstrap",
        help="P6: a block bootstrap on the skill against persistence",
        description="Resample blocks of origins to put an interval on the skill and the "
        "MAE difference at h = 12 and h = 24, per horizon group and per season. Writes "
        "reports/benchmarks/p6_bootstrap.md and reports/figures/14_skill_bootstrap.png.",
    )
    subparsers.add_parser(
        "candidate",
        help="P6: name the Gate 2 candidate with its numbers",
        description="Write reports/benchmarks/p6_gate2_candidate.md: model, tier, strategy, "
        "feature policy, tuned parameters, training period, MAE and skill at h = 12 and "
        "h = 24, the event metric at h = 24, and the winter number with its one-fold "
        "caveat.",
    )
    subparsers.add_parser(
        "p6",
        help="P6: run every stage in order and write the Gate 2 candidate",
        description="tune, importance, errors, ablate, intervals, bootstrap, then the Gate 2 "
        "nomination. Each stage also has its own command.",
    )
    subparsers.add_parser(
        "final",
        help="P7: the single final evaluation on the frozen test window",
        description="Write the pre-registered list first, then read the frozen window once "
        "through guard.final_test_frame: the nominated model, its three references, the "
        "boosting sensitivity arm, the tier replication with a block-bootstrap interval, "
        "conformal coverage, and the frozen artefact. Writes "
        "reports/final/final_evaluation.md and data/app/final_model.json.",
    )
    app = subparsers.add_parser(
        "app",
        help="P8: launch the Streamlit app (offline, no key)",
        description="Run app/streamlit_app.py. The app reads the committed artefacts under "
        "data/app/ and reports/final/ only: it makes no network request and needs no key. "
        "Bound to loopback by default, because the preview is on this machine.",
    )
    app.add_argument("--port", type=int, default=8501, help="port to bind (default 8501)")
    app.add_argument(
        "--address",
        default="127.0.0.1",
        help="bind address (default 127.0.0.1; never 0.0.0.0 on a desktop)",
    )
    app.add_argument(
        "--headless", action="store_true", help="do not open a browser window"
    )
    subparsers.add_parser(
        "app-data",
        help="P8: rebuild data/app/ (demo inputs, evaluation slice, provenance)",
        description="Write the bounded demonstration input, the frozen-window display "
        "slice and the provenance sidecar under data/app/. Needs the interim layer and, "
        "for the one day the local reanalysis lacks, one Open-Meteo archive request. "
        "It fits nothing: the slice is predicted with the committed artefact.",
    )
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

    if args.command in {"collect-air", "collect-weather", "collect-openaq", "audit"}:
        return _run_p2_command(args, config)

    if args.command in {"clean", "validate-data", "audit-sql", "eda"}:
        return _run_p3_command(args, config)

    if args.command in {"splits", "build-features", "forecast", "evaluate"}:
        return _run_p4_command(args, config)

    if args.command == "train":
        return _run_p5_command(args, config)

    if args.command in P6_COMMANDS:
        return _run_p6_command(args, config)

    if args.command == "final":
        return _run_final_command(config)

    if args.command == "app":
        return _run_app_command(args, config)

    if args.command == "app-data":
        return _run_app_data_command(config)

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


#: The P6 commands and the module each one runs.
P6_COMMANDS = {
    "tune": "tuning",
    "importance": "importance",
    "errors": "error_analysis",
    "ablate": "ablation",
    "intervals": "intervals",
    "bootstrap": "bootstrap",
    "candidate": "p6",
    "p6": "p6",
}


def _run_p6_command(args: argparse.Namespace, config: Config) -> int:
    """Dispatch the P6 stages, keeping the imports lazy like every other phase."""
    import logging

    # A stage is minutes of fits; without this the log is silent until the report
    # appears and there is no way to tell a slow run from a stuck one.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    module_name = P6_COMMANDS[args.command]
    module = __import__(f"airquality.{module_name}", fromlist=["run"])
    print(module.describe(config))

    if args.command == "p6":
        for path in module.run(config):
            print(f"wrote {path}")
        return EXIT_OK
    if args.command == "candidate":
        print(f"wrote {module.candidate_report(config)}")
        return EXIT_OK
    print(f"wrote {module.run(config)}")
    return EXIT_OK


def _run_final_command(config: Config) -> int:
    """The P7 single final evaluation: one read of the frozen window."""
    import logging

    from airquality import final

    # This phase is the project's one measurement on unseen data; a silent log would
    # make a long run indistinguishable from a stuck one.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(final.describe(config))
    for path in final.run(config):
        print(f"wrote {path}")
    return EXIT_OK


def _run_app_command(args: argparse.Namespace, config: Config) -> int:
    """P8: hand the app to Streamlit.

    Streamlit owns its own event loop and signal handling, so this is a subprocess rather
    than an import: running ``streamlit run`` inside the CLI process would take over the
    terminal and leave no clean exit code.
    """
    import subprocess

    entry = config.paths.root / "app" / "streamlit_app.py"
    if not entry.is_file():
        print(f"error: {entry} does not exist", file=sys.stderr)
        return EXIT_BAD_INPUT
    command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(entry),
        "--server.address",
        str(args.address),
        "--server.port",
        str(args.port),
    ]
    if args.headless:
        command.extend(["--server.headless", "true"])
    print(f"running: {' '.join(command)}")
    return subprocess.call(command)


def _run_app_data_command(config: Config) -> int:
    """P8: rebuild the committed artefacts under ``data/app/``."""
    from airquality.app import artefacts

    print(artefacts.describe(config))
    for path in artefacts.run(config):
        print(f"wrote {path}")
    return EXIT_OK


def _run_p5_command(args: argparse.Namespace, config: Config) -> int:
    """Dispatch the P5 benchmark."""
    import logging

    from airquality import benchmark

    # A full benchmark is tens of minutes of fits; without this the log is silent
    # until the report appears and there is no way to tell where a run is.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    print(benchmark.describe(config))
    print(f"wrote {benchmark.run(config)}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
