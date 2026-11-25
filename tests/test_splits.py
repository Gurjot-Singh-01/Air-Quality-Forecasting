"""The split, the purge clamp, and the frozen registry.

These are the tests that make the split a fact rather than an intention: a training
origin whose target reaches into the frozen test window fails here, not in P7 when the
final number looks too good.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from airquality import guard, splits

HOUR = pd.Timedelta(hours=1)


# --------------------------------------------------------------------------
# the clamp, per horizon
# --------------------------------------------------------------------------
def test_the_last_admissible_origin_is_one_hour_before_the_boundary(config):
    start, _ = guard.test_window_bounds(config)
    # origin + horizon must be *strictly* before the window, so the horizon and the
    # grid hour both come off the boundary.
    assert splits.last_admissible_origin(config, 1) == start - 2 * HOUR
    assert splits.last_admissible_origin(config, 24) == start - 25 * HOUR
    assert splits.last_admissible_origin(config, 24).isoformat() == "2023-08-30T17:30:00+00:00"


def test_the_admissible_mask_is_the_rule_written_out(config):
    start, _ = guard.test_window_bounds(config)
    origins = pd.DatetimeIndex(
        [start - 26 * HOUR, start - 25 * HOUR, start - 24 * HOUR, start - 1 * HOUR, start]
    )
    mask = splits.admissible_origins(origins, config, 24)
    # The last admissible origin puts its target 1 h before the window; the next one
    # puts it exactly on 18:30 UTC on 31 August, the window's first hour, and is out.
    assert mask.tolist() == [True, True, False, False, False]


def test_no_training_target_falls_inside_the_test_window(config, training_origin_grid):
    """The acceptance criterion: zero contaminated (origin, horizon) pairs.

    Counted for all 24 horizons on the hourly grid the configuration defines, not
    on the owner's cleaned series: ``data/`` is git-ignored, and a leakage test
    that skips on a fresh checkout protects nobody. The rule under test is
    ``origin + horizon < boundary``, a function of the configuration and the origin
    index, so the constructed index proves the same thing -- and this test runs in
    CI, where it matters.
    """
    origins = training_origin_grid
    start, _ = guard.test_window_bounds(config)
    assert origins[-1] == start  # the boundary hour is in the index, and must fail
    contaminated = 0
    for horizon in range(config.horizon_min, config.horizon_max + 1):
        admissible = splits.admissible_origins(origins, config, horizon)
        targets = origins + pd.Timedelta(hours=horizon)
        assert bool((targets[admissible] < start).all())
        contaminated += int((targets[~admissible] < start).sum())
        # The mask must separate the two sides, not accept or reject everything.
        assert 0 < int(admissible.sum()) < len(origins)
    assert contaminated == 0


# --------------------------------------------------------------------------
# folds
# --------------------------------------------------------------------------
def test_the_folds_tile_the_last_fifteen_months(config):
    folds = splits.walk_forward_folds(config)
    assert len(folds) == 5
    for previous, current in zip(folds, folds[1:], strict=False):
        assert previous.val_end == current.val_start
    assert folds[-1].val_end.isoformat() == "2023-08-31T18:30:00+00:00"
    assert folds[0].val_start.isoformat() == "2022-05-31T18:30:00+00:00"


def test_the_purge_gap_is_applied_between_folds(config):
    for fold in splits.walk_forward_folds(config):
        splits.assert_purged(fold, config)
        assert fold.val_start - fold.train_end == pd.Timedelta(
            hours=config.splits.purge_gap_hours
        )
        # No training origin's target at any horizon reaches the validation period.
        for horizon in range(config.horizon_min, config.horizon_max + 1):
            last = splits.last_admissible_origin(config, horizon, before=fold.val_start)
            assert fold.train_end <= last
            assert fold.train_end + pd.Timedelta(hours=horizon) < fold.val_start


# --------------------------------------------------------------------------
# the registry
# --------------------------------------------------------------------------
def test_the_split_registry_is_stable(tmp_path, config, cleaned_layer):
    first = splits.write_registry(config, path=tmp_path / "one.json")
    second = splits.write_registry(config, path=tmp_path / "two.json")
    assert first.read_bytes() == second.read_bytes()
    payload = json.loads(first.read_text(encoding="utf-8"))
    assert payload["sha256"] == splits.registry_checksum(payload)


def test_the_pure_definition_is_identical_on_every_build(config):
    assert splits.split_definition(config) == splits.split_definition(config)
    assert splits.split_definition(config)["purge"]["last_admissible_origin_utc"]["24"] == (
        "2023-08-30T17:30:00+00:00"
    )


def test_the_registry_lives_at_a_committed_path(config, project_root):
    registry = config.paths.split_registry
    assert registry == project_root / "data" / "splits" / "splits.json"
    relative = "data/splits/splits.json"
    ignored = (project_root / ".gitignore").read_text(encoding="utf-8").splitlines()
    data_rules = [
        line.strip() for line in ignored if line.strip().startswith("data/")
    ]
    assert data_rules, "the .gitignore must still ignore the data layers"
    for rule in data_rules:
        assert not relative.startswith(rule), f"{relative} is covered by {rule!r}"


def test_a_modified_registry_is_detected(tmp_path, config, cleaned_layer):
    path = splits.write_registry(config, path=tmp_path / "splits.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["folds"][0]["val_start_utc"] = "2022-01-01T00:00:00+00:00"
    path.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(splits.SplitError, match="modified"):
        splits.read_registry(config, path=path)


def test_folds_that_drifted_from_the_registry_are_rejected(config):
    payload = splits.with_checksum(splits.split_definition(config))
    splits.assert_folds_match(payload, splits.walk_forward_folds(config))

    drifted = json.loads(json.dumps(payload))
    drifted["folds"][0]["val_start_utc"] = "2022-01-01T00:00:00+00:00"
    with pytest.raises(splits.SplitError, match="do not match the frozen registry"):
        splits.assert_folds_match(drifted, splits.walk_forward_folds(config))


def test_the_registry_records_the_row_counts_and_the_test_boundary(
    tmp_path, config, cleaned_layer
):
    payload = json.loads(
        splits.write_registry(config, path=tmp_path / "splits.json").read_text(encoding="utf-8")
    )
    assert payload["test_window"]["start_utc"] == "2023-08-31T18:30:00+00:00"
    for entry in payload["folds"]:
        assert entry["rows"]["train_pairs"] > 0
        assert entry["rows"]["val_pairs"] > 0
        assert entry["purge_gap_hours"] == config.splits.purge_gap_hours
    assert Path(config.paths.split_registry).suffix == ".json"
