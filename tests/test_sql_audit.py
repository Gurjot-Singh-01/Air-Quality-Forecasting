"""The committed DuckDB queries are a deliverable, so their shape is tested."""

from __future__ import annotations

import pandas as pd
import pytest

from airquality import sql_audit


@pytest.fixture(scope="session")
def sql_files(project_root):
    return [project_root / "sql" / name for name in sql_audit.SQL_FILES]


def test_the_five_queries_are_committed(config, sql_files):
    assert len(sql_files) == 5
    for path in sql_files:
        assert path.is_file(), f"missing committed query: {path}"


def test_every_query_parses_without_touching_the_data(sql_files):
    for path in sql_files:
        text = path.read_text(encoding="utf-8")
        found = sql_audit.statements(text)
        assert found, f"{path.name} has no statement"
        # ``extract_statements`` keeps the leading comment block in the statement
        # text, so check that the parsed body actually contains a query.
        assert "SELECT" in found[0].upper() and "FROM" in found[0].upper()


def test_every_query_reads_the_parquet_layers_and_states_its_command(sql_files):
    for path in sql_files:
        text = path.read_text(encoding="utf-8")
        assert "read_parquet(" in text, f"{path.name} does not read a Parquet layer"
        assert "python -m airquality audit-sql" in text, f"{path.name} has no run command"
        assert sql_audit.questions(text) != "(the SQL file has no `Question:` header)"


def test_the_first_statement_is_the_one_that_runs(sql_files):
    text = (sql_files[0]).read_text(encoding="utf-8")
    assert sql_audit.first_statement(text) == sql_audit.statements(text)[0]


def test_markdown_table_renders_a_frame():
    frame = pd.DataFrame({"station_id": ["site_113"], "observed_hours": [8760]})
    rendered = sql_audit.markdown_table(frame)
    assert "| station_id | observed_hours |" in rendered
    assert "| site_113 | 8760 |" in rendered


def test_markdown_table_says_so_when_a_query_returns_nothing():
    assert sql_audit.markdown_table(pd.DataFrame()) == "_The query returned no rows._"


def test_the_renderer_puts_the_question_and_the_command_in_the_header(sql_files):
    text = sql_files[-1].read_text(encoding="utf-8")
    rendered = sql_audit.render(
        text, pd.DataFrame({"air_hours": [1]}), source="05_weather_join_coverage.sql",
        question=sql_audit.questions(text),
    )
    assert "**Question.**" in rendered
    assert "`duckdb -c" in rendered
    assert "| air_hours |" in rendered
