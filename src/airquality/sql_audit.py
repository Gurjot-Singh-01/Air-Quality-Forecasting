"""Run the committed DuckDB audit queries and publish their output.

The queries under ``sql/`` are a deliverable, not scaffolding: a reviewer reads a
``.sql`` file, re-runs it, and gets the numbers printed in ``reports/audit/sql/``.
So this module does three things and nothing clever:

* it executes the **first statement** of each ``.sql`` file through DuckDB, so a
  helper statement left in a file (commented or not) cannot change the result;
* it writes the output next to the query, with the question and the command to
  reproduce it in the header;
* it reads only the raw Parquet layers with ``read_parquet`` globs -- DuckDB, not
  pandas, and no ``SELECT *`` over a wide frame.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from airquality.config import PROJECT_ROOT, Config, load_config

PHASE = "P3"

SQL_DIR = "sql"
OUTPUT_DIR = "audit/sql"

#: Committed queries, in the order a reader should meet them.
SQL_FILES = (
    "01_coverage_by_year.sql",
    "02_gap_catalogue.sql",
    "03_sentinel_census.sql",
    "04_stuck_runs.sql",
    "05_weather_join_coverage.sql",
)


def sql_directory(config: Config | None = None) -> Path:
    """Where the committed queries live (project root, not the data directory)."""
    config = config or load_config()
    return config.paths.root / SQL_DIR


def statements(sql: str) -> list[str]:
    """Split a ``.sql`` file into statements, parsing without binding any table.

    ``duckdb.extract_statements`` is the parser, so a file can be checked for
    syntax in CI where ``data/raw/`` does not exist.
    """
    # ``extract_statements`` returns parsed statement objects whose ``query``
    # attribute is the statement text.
    return [str(statement.query) for statement in duckdb.extract_statements(sql)]


def first_statement(sql: str) -> str:
    """The statement the report runner executes."""
    found = statements(sql)
    if not found:
        raise ValueError("the SQL file contains no statement")
    return found[0]


def header_comment(sql: str) -> list[str]:
    """The leading ``--`` comment block, one entry per line, markers removed."""
    lines: list[str] = []
    for raw_line in sql.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if lines:
                break
            continue
        if not stripped.startswith("--"):
            break
        lines.append(stripped[2:].strip())
    return lines


def run_query(config: Config, sql: str) -> pd.DataFrame:
    """Execute one statement from the project root and return its rows."""
    connection = duckdb.connect()
    try:
        connection.execute("SET TimeZone = 'UTC'")
        connection.execute(f"SET file_search_path = '{config.paths.root.as_posix()}'")
        return connection.execute(first_statement(sql)).df()
    finally:
        connection.close()


def markdown_table(frame: pd.DataFrame, max_rows: int = 80) -> str:
    """Render a DataFrame as a markdown table without a formatting dependency."""
    if frame.empty:
        return "_The query returned no rows._"
    shown = frame.head(max_rows)
    headers = [str(column) for column in shown.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "---|" * len(headers),
    ]
    for record in shown.itertuples(index=False):
        cells = []
        for value in record:
            if isinstance(value, float):
                cells.append(f"{value:,.2f}")
            elif isinstance(value, pd.Timestamp):
                cells.append(value.isoformat(sep=" "))
            else:
                cells.append("" if pd.isna(value) else str(value))
        lines.append("| " + " | ".join(cells) + " |")
    if len(frame) > len(shown):
        lines.append(f"\n_{len(frame) - len(shown)} further rows not shown._")
    return "\n".join(lines)


def render(sql_text: str, frame: pd.DataFrame, *, source: str, question: str) -> str:
    """The committed markdown for one query: what it asks, how to run it, its rows."""
    return "\n".join(
        [
            f"# {Path(source).stem.replace('_', ' ')}",
            "",
            f"**Question.** {question}",
            "",
            f"* Query: `sql/{source}` (committed; the output below is its last run).",
            "* Reproduce: `duckdb -c \".read 'sql/"
            f"{source}'\"` from the project root, or `python -m airquality audit-sql`.",
            f"* Rows returned: {len(frame):,}",
            "",
            markdown_table(frame),
            "",
        ]
    )


def questions(sql_text: str) -> str:
    """Pull the ``Question:`` sentence out of the file's header comment."""
    lines = header_comment(sql_text)
    for index, line in enumerate(lines):
        if line.lower().startswith("question:"):
            parts = [line.split(":", 1)[1].strip()]
            for entry in lines[index + 1:]:
                lowered = entry.lower()
                if (
                    not entry
                    or lowered.startswith("run")
                    or lowered.startswith("or directly")
                    or lowered.endswith(":")
                    or set(entry) <= {"-"}
                ):
                    break
                parts.append(entry)
            text = " ".join(parts).strip()
            return text[:1].upper() + text[1:]
    return "(the SQL file has no `Question:` header)"


def run(config: Config | None = None, *, output: Path | None = None) -> list[Path]:
    """Run every committed query and write its markdown output."""
    config = config or load_config()
    source_dir = sql_directory(config)
    target_dir = Path(output) if output else config.paths.reports / OUTPUT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for name in SQL_FILES:
        source = source_dir / name
        if not source.is_file():
            raise FileNotFoundError(f"committed query is missing: {source}")
        sql_text = source.read_text(encoding="utf-8")
        frame = run_query(config, sql_text)
        destination = target_dir / f"{source.stem}.md"
        destination.write_text(
            render(sql_text, frame, source=name, question=questions(sql_text)),
            encoding="utf-8",
        )
        written.append(destination)
    return written


def project_root() -> Path:
    """Exposed for tests that need the repository root without a config object."""
    return PROJECT_ROOT


def summary(config: Config | None = None) -> dict[str, Any]:
    """The number of committed queries and where their output lands."""
    config = config or load_config()
    return {
        "queries": len(SQL_FILES),
        "source": str(sql_directory(config)),
        "output": str(config.paths.reports / OUTPUT_DIR),
    }
