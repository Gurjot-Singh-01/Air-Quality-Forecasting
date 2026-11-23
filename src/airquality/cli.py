"""Command-line entry point: ``python -m airquality <command>``.

P1 ships ``config`` and ``validate``. The data and modelling commands are
registered now so the interface is stable, but they exit with a clear message
until their phase lands.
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
    "collect-air": "P2",
    "collect-weather": "P2",
    "collect-openaq": "P2",
    "audit": "P2",
    "clean": "P3",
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

    parser.print_help()
    return EXIT_BAD_INPUT


if __name__ == "__main__":
    raise SystemExit(main())
