"""P7: the explicit final-test mode, the frozen artefact and the pre-registered list.

These tests are about the mechanism, not about the numbers: the ordinary guard must keep
raising, the final-test door must refuse every window but the configured one, the score
function must be reachable for test rows only through its named mode, and the artefact
must reproduce its pipeline and detect a modified file.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from airquality import evaluate, final, guard, models, splits


def _frame(stamps: list[str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp_utc": pd.Series(pd.to_datetime(stamps, utc=True)),
            "value": [float(index) for index in range(len(stamps))],
        }
    )


# --------------------------------------------------------------------------
# the guard: the ordinary path is unchanged, the final-test path is explicit
# --------------------------------------------------------------------------
def test_the_ordinary_guard_still_raises_on_a_test_window_row(config):
    with pytest.raises(guard.TestWindowLeakError):
        guard.assert_no_test_window(_frame(["2024-01-01 00:00"]), config=config)


def test_final_test_frame_returns_only_the_configured_window(config):
    frame = _frame(["2023-06-01 00:00", "2024-01-01 00:00", "2025-01-01 00:00"])
    kept = guard.final_test_frame(frame, config=config)
    assert len(kept) == 1
    assert kept["timestamp_utc"].iloc[0].year == 2024


def test_the_final_test_path_refuses_another_window(config):
    frame = _frame(["2024-01-01 00:00"])
    window = ("2023-09-01T00:00:00Z", "2024-08-01T00:00:00Z")
    with pytest.raises(guard.FinalTestWindowError, match="configured frozen window"):
        guard.final_test_frame(frame, config=config, window=window)


def test_the_final_test_path_refuses_a_naive_window(config):
    frame = _frame(["2024-01-01 00:00"])
    with pytest.raises(guard.FinalTestWindowError, match="naive"):
        guard.final_test_frame(
            frame, config=config, window=("2023-09-01 00:00", "2024-09-01 00:00")
        )


def test_the_final_test_path_refuses_an_empty_selection(config):
    with pytest.raises(guard.FinalTestWindowError, match="no row"):
        guard.final_test_frame(_frame(["2023-01-01 00:00"]), config=config)


def test_assert_final_test_window_refuses_a_row_outside_the_window(config):
    frame = _frame(["2023-01-01 00:00", "2024-01-01 00:00"])
    with pytest.raises(guard.FinalTestWindowError, match="outside"):
        guard.assert_final_test_window(frame, config=config)


def _predictions(origin: list[str], target: list[str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "origin_utc": pd.Series(pd.to_datetime(origin, utc=True)),
            "target_utc": pd.Series(pd.to_datetime(target, utc=True)),
            "horizon": np.int16(1),
            "model": "ridge (tuned)",
            "y_origin": [10.0],
            "y": [12.0],
            "yhat": [11.0],
        }
    )


def test_score_reaches_the_window_only_in_the_named_final_test_mode(config):
    inside = _predictions(["2024-01-01 00:00"], ["2024-01-01 01:00"])
    with pytest.raises(guard.TestWindowLeakError):
        evaluate.score(inside, config=config)
    scored = evaluate.score(inside, config=config, final_test=True)
    assert int(scored["rows"].iloc[0]) == 1


def test_the_final_test_mode_refuses_a_training_row(config):
    mixed = _predictions(["2023-01-01 00:00"], ["2023-01-01 01:00"])
    with pytest.raises(guard.FinalTestWindowError):
        evaluate.score(mixed, config=config, final_test=True)


# --------------------------------------------------------------------------
# the artefact
# --------------------------------------------------------------------------
def test_the_artefact_reproduces_the_fitted_pipeline(config):
    spec = models.candidate(config, "ridge")
    rng = np.random.default_rng(0)
    values = rng.normal(size=(120, 5))
    target = values @ np.array([1.0, -2.0, 0.5, 0.0, 3.0]) + 10.0
    estimator = models.build_estimator(spec, {"alpha": 10.0})
    estimator.fit(values, target)
    columns = [f"f{index}" for index in range(values.shape[1])]
    entry = final.artifact_entry(estimator, columns, horizon=1, params={"alpha": 10.0})
    assert np.allclose(final.artifact_predict(entry, values), estimator.predict(values))


def test_the_artefact_is_checksummed_and_refuses_a_modified_file(tmp_path, config):
    entry = {
        "horizon": 1,
        "columns": ["f0"],
        "mean": [0.0],
        "scale": [1.0],
        "coef": [2.0],
        "intercept": 1.0,
        "params": {"alpha": 10.0},
    }
    payload = final.artifact_payload(
        config,
        model="ridge",
        family="ridge",
        params={"short": {"alpha": 10.0}, "long": {"alpha": 10.0}},
        entries=[entry],
        train_start=pd.Timestamp("2015-01-01", tz="UTC"),
        trained_through=pd.Timestamp("2023-08-01", tz="UTC"),
    )
    path = final.save_artifact(payload, tmp_path / "artifact.json")
    loaded = final.load_artifact(config, path=path)
    assert loaded["sha256"] == payload["sha256"]
    assert np.allclose(final.artifact_predict(entry, [[1.0]]), [3.0])

    tampered = json.loads(path.read_text(encoding="utf-8"))
    tampered["entries"][0]["intercept"] = 99.0
    path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(final.FinalError, match="modified"):
        final.load_artifact(config, path=path)


def test_the_artifact_path_lands_in_the_committed_app_directory(config):
    assert final.artifact_path(config).parent == config.paths.app


# --------------------------------------------------------------------------
# the pre-registration
# --------------------------------------------------------------------------
def test_the_preregistration_fixes_the_model_and_every_metric(config):
    payload = final.preregistration_payload(
        config,
        candidate="ridge",
        family="ridge",
        params={"short": {"alpha": 10.0}, "long": {"alpha": 10.0}},
        nomination={"rule": "mean skill at h = 12 and h = 24"},
        horizons=list(range(1, 25)),
    )
    assert payload["candidate"]["model"] == "ridge"
    assert payload["candidate"]["tier"] == "W1"
    assert payload["candidate"]["parameters"]["short"] == {"alpha": 10.0}
    assert payload["sensitivity_arm"]["model"] == "hist_gradient_boosting"
    assert payload["references"] == ["persistence", "seasonal_persistence", "climatology"]
    assert len(payload["metrics"]) == len(final.METRICS)
    assert payload["frozen_window"]["start_utc"] == "2023-08-31T18:30:00+00:00"
    assert payload["horizons"] == list(range(1, 25))
    # The checksum covers every other key, so a later edit to the list is detectable.
    assert splits.registry_checksum(payload) == payload["sha256"]


def test_the_preregistration_cannot_be_rewritten(tmp_path, config):
    """The list is fixed before the window is read, so it may not change afterwards."""
    payload = final.preregistration_payload(
        config,
        candidate="ridge",
        family="ridge",
        params={"short": {"alpha": 10.0}, "long": {"alpha": 10.0}},
        nomination={"rule": "mean skill at h = 12 and h = 24"},
        horizons=list(range(1, 25)),
    )
    path = final.write_preregistration(payload, directory=tmp_path)
    stamp = path.stat().st_mtime_ns

    # An identical payload leaves the file untouched: its modification time stays
    # the first write, so a reader can see when the list was fixed.
    again = final.write_preregistration(payload, directory=tmp_path)
    assert again == path
    assert again.stat().st_mtime_ns == stamp

    # A payload that differs is refused outright.
    other = final.preregistration_payload(
        config,
        candidate="hist_gradient_boosting",
        family="hist_gradient_boosting",
        params={"short": {"alpha": 1.0}, "long": {"alpha": 1.0}},
        nomination={"rule": "mean skill at h = 12 and h = 24"},
        horizons=list(range(1, 25)),
    )
    with pytest.raises(final.FinalError, match="may not be changed"):
        final.write_preregistration(other, directory=tmp_path)
