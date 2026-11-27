"""The CLI is the project's public interface; it must work before any data exists."""

from __future__ import annotations

import yaml

from airquality.config import DEFAULT_CONFIG_PATH


def test_help_exits_zero(run_cli):
    result = run_cli("--help")
    assert result.returncode == 0
    assert "validate" in result.stdout
    assert "forecast" in result.stdout


def test_config_command_prints_the_resolved_configuration(run_cli):
    result = run_cli("config")
    assert result.returncode == 0
    assert "site_113" in result.stdout
    assert "2023-09-01 -> 2024-08-31" in result.stdout
    assert "purge gap" in result.stdout


def test_validate_exits_zero_on_the_shipped_config(run_cli):
    result = run_cli("validate")
    assert result.returncode == 0, result.stderr
    assert "configuration OK" in result.stdout


def test_validate_exits_non_zero_on_a_broken_config(run_cli, tmp_path):
    payload = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    payload["splits"]["test_start"] = "2010-01-01"  # inside the training window
    broken = tmp_path / "broken.yaml"
    broken.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    result = run_cli("--config", str(broken), "validate")
    assert result.returncode == 1
    assert "INVALID" in result.stderr
    assert "overlap" in result.stderr


def test_missing_config_file_is_an_input_error(run_cli, tmp_path):
    result = run_cli("--config", str(tmp_path / "nope.yaml"), "validate")
    assert result.returncode == 2
    assert "not found" in result.stderr


def test_the_p5_command_is_implemented_not_a_stub(run_cli):
    """P5 lands `train`: the benchmark is a real command, not a phase marker."""
    result = run_cli("train", "--help")
    assert result.returncode == 0, result.stderr
    assert "horizon strategy" in result.stdout
    assert "model_benchmark.md" in result.stdout
    assert "not implemented yet" not in result.stdout


def test_the_p3_commands_are_implemented_not_stubs(run_cli):
    for command in ("clean", "validate-data", "audit-sql", "eda"):
        result = run_cli(command, "--help")
        assert result.returncode == 0, (command, result.stderr)
        assert "not implemented yet" not in result.stdout
        assert "not implemented yet" not in result.stderr


def test_the_p4_commands_are_implemented_not_stubs(run_cli):
    for command in ("splits", "build-features", "forecast", "evaluate"):
        result = run_cli(command, "--help")
        assert result.returncode == 0, (command, result.stderr)
        assert "not implemented yet" not in result.stdout
        assert "not implemented yet" not in result.stderr


def test_forecast_prints_ist_timestamps_and_the_stale_data_statement(run_cli, synthetic_project):
    """Runs on synthetic data, so it works on a fresh checkout as well as here.

    ``synthetic_project`` is a configuration whose paths point at a small synthetic
    interim layer; without it this test would be measuring the owner's git-ignored
    ``data/interim`` and would fail in CI.
    """
    result = run_cli("--config", str(synthetic_project), "forecast")
    assert result.returncode == 0, result.stderr
    assert "forecast origin" in result.stdout
    assert "IST" in result.stdout
    # The synthetic record ends 2023-01-30 23:30 UTC = 2023-01-31 05:00 IST, which
    # proves the command read the synthetic layer rather than some stale output.
    assert "2023-01-31" in result.stdout
    assert "not a live service" in result.stdout
    assert "without warranty" in result.stdout


def test_evaluate_prints_the_report_it_wrote(run_cli, evaluate_project, project_root, cleaned_layer):
    """Needs the cleaned layer: five walk-forward folds need a year of history.

    The report is written to a scratch directory, not to the repository: a test that
    rewrites ``reports/baselines/evaluation_validation.md`` silently deletes whatever
    the report says, ridge section and all.
    """
    committed = project_root / "reports" / "baselines" / "evaluation_validation.md"
    before = committed.read_bytes() if committed.is_file() else None

    result = run_cli("--config", str(evaluate_project), "evaluate", "--no-smoke")

    assert result.returncode == 0, result.stderr
    assert "evaluation_validation.md" in result.stdout
    assert str(project_root / ".pytest_cache") in result.stdout
    assert (committed.read_bytes() if committed.is_file() else None) == before


def test_collect_air_is_implemented_not_a_stub(run_cli):
    """P2: the collectors are real commands now, so they must not exit 3."""
    result = run_cli("collect-air", "--help")
    assert result.returncode == 0
    assert "--delay" in result.stdout


def test_collect_openaq_is_reachable_from_the_cli(run_cli):
    """D7: the module existed but no command could invoke it."""
    result = run_cli("collect-openaq", "--help")
    assert result.returncode == 0, result.stderr
    assert "cross-check" in result.stdout or "OpenAQ" in result.stdout


def test_audit_command_offers_each_audit(run_cli):
    result = run_cli("audit", "--help")
    assert result.returncode == 0
    assert "stability" in result.stdout and "weather" in result.stdout
