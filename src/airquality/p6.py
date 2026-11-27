"""P6 in one command: search, importance, errors, ablation, intervals, bootstrap, and
the Gate 2 candidate named concretely.

The stages are separate commands because they are separate arguments, and because a
failure in one should not cost the others' evidence (``python -m airquality tune``,
``importance``, ``errors``, ``ablate``, ``intervals``, ``bootstrap``). This module runs
them in the order the evidence depends on -- the search first, because everything else
fits the parameters it chose -- and then writes the Gate 2 nomination, which is the one
page a reader needs if they read nothing else.

What the nomination is, and is not
----------------------------------
It is **one** candidate named concretely: model, tier, strategy, feature policy, tuned
parameters, training period, and the validation-fold numbers Gate 2 needs. It is not a
claim about the test window: nothing in this phase reads one, and P7 is the single final
evaluation. If the nominated candidate does not beat persistence at h = 24, that is
printed in those words -- a clear negative result is a result, and the project is better
served by it than by an advantage the data does not support.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from airquality import benchmark, clean, evaluate, features, splits, tuning
from airquality.config import Config, load_config

PHASE = "P6"

logger = logging.getLogger(__name__)

REPORT_NAME = "p6_gate2_candidate.md"
NUMBERS_NAME = "p6_gate2_candidate.json"

STAGES = (
    ("tune", "tuning"),
    ("importance", "importance"),
    ("errors", "error_analysis"),
    ("ablate", "ablation"),
    ("intervals", "intervals"),
    ("bootstrap", "bootstrap"),
)


def _importance_verdict(config: Config) -> dict[str, Any] | None:
    """The long-lag verdict, if the importance stage has already run."""
    path = config.paths.reports / "benchmarks" / "p6_importance.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload.get("long_lag_verdict")


def _modal_params(
    by_fold: dict[str, dict[str, dict[str, Any]]], group: str
) -> dict[str, Any]:
    """The parameter set chosen most often for a candidate and group across folds."""
    counts: dict[str, int] = {}
    for _fold, groups in by_fold.items():
        if group in groups:
            key = json.dumps(groups[group], sort_keys=True)
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        return {}
    best = max(counts, key=lambda key: counts[key])
    return json.loads(best)


def _bootstrap_interval(config: Config, horizon: int) -> dict[str, Any] | None:
    """The block-bootstrap interval for one horizon, if the bootstrap stage has run.

    The Gate 2 report quotes the interval rather than pointing at it: a pointer to a
    cut that does not exist is not a citation, and this horizon is the candidate's
    thinnest margin.
    """
    path = config.paths.reports / "benchmarks" / "p6_bootstrap.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    for row in payload.get("by_cut", []):
        if row.get("cut") == f"h = {horizon} h":
            return row
    return None


def candidate_report(
    config: Config | None = None,
    *,
    output_dir: Path | None = None,
    frame=None,
) -> Path:
    """Name the Gate 2 candidate and print the numbers the gate needs."""
    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    folds = splits.walk_forward_folds(config)
    if config.paths.split_registry.is_file():
        splits.assert_folds_match(splits.read_registry(config), folds)

    nomination = tuning.gate2_candidate(frame, folds, config)
    name = nomination["candidate"]
    predictions, counts, _ = tuning.load_predictions(frame, folds, config)
    training_rows = int(
        sum(
            row["train_rows"]
            for row in counts.to_dict(orient="records")
            if row["candidate"] == name
        )
    )
    label = tuning.tuned_label(name)
    arm = predictions.loc[predictions["model"] == label].copy()
    if arm.empty:
        raise tuning.TuningError(f"no tuned predictions for {label!r}")

    metrics = evaluate.score(arm, config=config)
    by_horizon = metrics.set_index("horizon")
    seasonal, _ = benchmark.season_tables(arm, config)
    event = benchmark.event_metrics(arm, frame, config, [label])

    cached = tuning.read_cache(config, tuning.TUNING_NAME) or {}
    chosen = cached.get("chosen", [])
    grouped_params: dict[str, dict[str, dict[str, Any]]] = {}
    for row in chosen:
        if row["candidate"] != name:
            continue
        grouped_params.setdefault(str(row["fold"]), {})[str(row["group"])] = json.loads(
            row["params"]
        )
    short_params = _modal_params(grouped_params, "short")
    long_params = _modal_params(grouped_params, "long")

    def at(horizon: int, column: str) -> float:
        if horizon not in by_horizon.index:
            return float("nan")
        return float(by_horizon.loc[horizon, column])

    winter = seasonal.loc[seasonal["season"] == "winter"]
    event_24 = event.loc[event["horizon"] == 24]
    losses = [
        int(horizon)
        for horizon in by_horizon.index
        if float(by_horizon.loc[horizon, "skill_vs_persistence"]) <= 0.0
    ]
    worst = (
        by_horizon["skill_vs_persistence"].idxmin()
        if not by_horizon.empty
        else None
    )
    verdict = _importance_verdict(config)
    policy = (
        "long lags **dropped**"
        if config.features.drop_long_lags
        else "long lags **kept** (`lag_168` and the 168-hour windows)"
    )
    policy_reason = (
        "permutation importance put the weekly-cycle columns at zero"
        if verdict is not None and verdict.get("flip")
        else (
            "permutation importance shows the weekly-cycle columns are used "
            f"(largest {verdict['largest']:.2f} ug/m3 of MAE, rank {verdict['largest_rank']})"
            if verdict is not None
            else "see p6_importance.md for the measurement"
        )
    )

    report_dir = Path(output_dir) if output_dir else config.paths.reports / "benchmarks"
    report_dir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        "# The Gate 2 candidate",
        "",
        "Generated by `python -m airquality p6` (or `airquality candidate`).",
        "",
        "## The candidate",
        "",
        f"* **Model**: `{name}` (family `{models_family(config, name)}`).",
        f"* **Tier**: `{config.models.benchmark_tier}` -- pollution history plus reanalysis "
        "at or before the forecast origin. The deployable W2 framing adds nothing beyond "
        f"{config.models.analysis.ablation_w2_lead_hours} h, so the 12-24 h forecast is a "
        "weather-at-the-origin forecast (see `p6_ablation.md`).",
        "* **Strategy**: A, direct -- one model per horizon.",
        f"* **Feature policy**: {policy}; {policy_reason}.",
        f"* **Tuned parameters**, short group ({config.models.short_group[0]}-"
        f"{config.models.short_group[1]} h): `{short_params}`. Long group "
        f"({config.models.long_group[0]}-{config.models.long_group[1]} h): `{long_params}`. "
        "Chosen per fold on the last "
        f"{config.models.tuning.inner_validation_days} days of that fold's training window; "
        "this is the most frequent choice across the five folds.",
        f"* **Training period**: each fold's own training window, origins from "
        f"{config.splits.train_start} to the fold's training end with a "
        f"{config.splits.purge_gap_hours} h purge gap; "
        f"{training_rows:,} training rows over the folds and 24 horizons.",
        "",
        "## The numbers Gate 2 needs",
        "",
        "All on the validation folds, against persistence on the same rows, in ug/m3.",
        "",
        "| horizon | rows | MAE | RMSE | bias | R^2 | skill vs persistence |",
        "|---|---|---|---|---|---|---|",
    ]
    for horizon in (12, 24):
        if horizon not in by_horizon.index:
            continue
        row = by_horizon.loc[horizon]
        # The skill is quoted with its block-bootstrap interval when the bootstrap
        # stage has already run: a point estimate without an interval reads as more
        # certain than it is, and this is the document the gate actually reads.
        skill = f"{row['skill_vs_persistence']:.3f}"
        interval = _bootstrap_interval(config, horizon)
        if interval is not None and bool(interval.get("skill_defined", True)):
            skill += (
                f" [{float(interval['skill_low']):.3f}, "
                f"{float(interval['skill_high']):.3f}]"
            )
        lines.append(
            f"| h = {horizon} | {int(row['rows']):,} | {row['mae']:.2f} | {row['rmse']:.2f} | "
            f"{row['bias']:+.2f} | {row['r2']:.3f} | {skill} |"
        )
    lines.extend(
        [
            "",
            "The skill carries its 95 % block-bootstrap interval (24-hour blocks, "
            "1,000 resamples) where `p6_bootstrap.md` has already been written; read the "
            "interval, not the point.",
            "",
        ]
    )
    lines.extend(["", "The event metric at h = 24 (24-hour mean above "
                  f"{config.thresholds.naaqs_pm25_24h:g} ug/m3, on the rows a complete mean "
                  "can be stated):", ""])
    if event_24.empty:
        lines.extend(["No complete 24-hour mean could be stated at h = 24.", ""])
    else:
        row = event_24.iloc[0]
        lines.extend(
            [
                f"* rows **{int(row['rows']):,}**, precision **{row['precision']:.3f}**, "
                f"recall **{row['recall']:.3f}**, F1 **{row['f1']:.3f}** "
                f"(actual rate {row['actual_rate']:.3f}, predicted rate "
                f"{row['predicted_rate']:.3f}).",
                "",
            ]
        )
    if winter.empty:
        lines.extend(
            ["No winter rows in the validation folds -- a split defect, not a result.", ""]
        )
    else:
        row = winter.iloc[0]
        lines.extend(
            [
                f"**Winter: MAE {row['mae']:.2f} ug/m3, RMSE {row['rmse']:.2f}, bias "
                f"{row['bias']:+.2f}, on {int(row['rows']):,} rows from fold(s) "
                f"{row['folds']}.** Every winter row in this record comes from a single "
                "fold, so this number is noisy in a way the monsoon one is not, and it may "
                "be optimistic or pessimistic by an unknown amount. The frozen test window "
                "contains a full winter; P7 is where the winter claim gets a real sample.",
                "",
            ]
        )
    ranking = nomination.get("ranking") or []
    if len(ranking) > 1:
        lines.extend(
            [
                "## Why this model and not the other",
                "",
                "The rule is fixed before the numbers are read: highest mean skill against "
                "persistence at h = 12 and h = 24, on the rows **every** tuned arm scored "
                f"({int(nomination.get('common_rows', 0)):,} (origin, horizon) pairs), with "
                "the lower mean MAE breaking a tie.",
                "",
                "| candidate | mean skill | mean MAE | rows | horizons |",
                "|---|---|---|---|---|",
            ]
        )
        for record in ranking:
            horizons = ", ".join(str(int(h)) for h in record["horizons"])
            lines.append(
                f"| `{record['candidate']}` | {record['mean_skill']:.4f} | "
                f"{record['mean_mae']:.2f} | {record['rows']:,} | {horizons} |"
            )
        runner = ranking[1]
        margin = ranking[0]["mean_skill"] - runner["mean_skill"]
        lines.extend(
            [
                "",
                f"The margin over the runner-up (`{runner['candidate']}`) is "
                f"**{margin:+.4f} of skill**, which is small: this is not a model that won "
                "on its numbers, it won on a rule applied to numbers that are close. Where "
                "the numbers are a tie the remaining arguments are cost and legibility -- "
                "ridge fits in a fraction of the boosting model's time and its "
                "coefficients can be read. Its risk is stated rather than hidden: a linear "
                "model has no ceiling, so the extreme hours are where it can run past the "
                "record, and the worst-error table in `p6_error_analysis.md` is where that "
                "would "
                "show. The runner-up is not disqualified by this table; it is the "
                "sensitivity arm any P7 result should be checked against.",
                "",
            ]
        )
    lines.extend(
        [
            "## Where it loses",
            "",
        ]
    )
    if losses:
        lines.extend(
            [
                f"It does **not beat persistence** at h = {', '.join(str(h) for h in losses)} "
                f"(skill <= 0 there); the worst horizon is h = {int(worst)} at skill "
                f"{float(by_horizon.loc[worst, 'skill_vs_persistence']):.3f}. "
                "That is stated rather than smoothed: at those horizons the model is a "
                "worse persistence forecast, and an operator should use persistence.",
                "",
            ]
        )
    else:
        interval = _bootstrap_interval(config, int(worst))
        if interval is None:
            lines.extend(
                [
                    "It beats persistence at **every** horizon 1-24 on these folds, with the "
                    f"smallest margin at h = {int(worst)} (skill "
                    f"{float(by_horizon.loc[worst, 'skill_vs_persistence']):.3f}). The block "
                    "bootstrap in `p6_bootstrap.md` gives that margin an interval; read the two "
                    "together, because a positive skill whose interval includes zero is not a "
                    "result.",
                    "",
                ]
            )
        else:
            includes = bool(interval["skill_includes_zero"])
            lines.extend(
                [
                    "It beats persistence at **every** horizon 1-24 on these folds, with the "
                    f"smallest margin at h = {int(worst)} (skill "
                    f"{float(by_horizon.loc[worst, 'skill_vs_persistence']):.3f}). The block "
                    "bootstrap in `p6_bootstrap.md` gives that margin an interval of "
                    f"**[{float(interval['skill_low']):.3f}, "
                    f"{float(interval['skill_high']):.3f}]**, which "
                    + (
                        "**includes zero**: at that horizon the advantage is not separable "
                        "from no advantage at all, and the candidate should not be sold on it."
                        if includes
                        else "excludes zero, so even the thinnest margin survives resampling "
                        "whole days of the validation record."
                    ),
                    "",
                ]
            )
    lines.extend(
        [
            "## What Gate 2 is being asked to approve",
            "",
            "A model that is deployable with no future data: every feature is a backward "
            "shift, a trailing window, a calendar value, or reanalysis at or before the "
            "origin. It is fitted walk-forward, calibrated on the inside of each training "
            "window, and scored only on the validation folds. The test window has not been "
            "read, and P7 is the single final evaluation of exactly this frozen candidate.",
            "",
        ]
    )

    destination = report_dir / REPORT_NAME
    destination.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    payload = {
        "candidate": name,
        "family": models_family(config, name),
        "tier": config.models.benchmark_tier,
        "strategy": "A",
        "drop_long_lags": bool(config.features.drop_long_lags),
        "policy_reason": policy_reason,
        "params": {"short": short_params, "long": long_params},
        "inner_validation_days": config.models.tuning.inner_validation_days,
        "rows": {
            "h12": {
                "rows": int(by_horizon.loc[12, "rows"]),
                "mae": at(12, "mae"),
                "rmse": at(12, "rmse"),
                "bias": at(12, "bias"),
                "r2": at(12, "r2"),
                "skill": at(12, "skill_vs_persistence"),
            }
            if 12 in by_horizon.index
            else {},
            "h24": {
                "rows": int(by_horizon.loc[24, "rows"]),
                "mae": at(24, "mae"),
                "rmse": at(24, "rmse"),
                "bias": at(24, "bias"),
                "r2": at(24, "r2"),
                "skill": at(24, "skill_vs_persistence"),
            }
            if 24 in by_horizon.index
            else {},
        },
        "event_h24": event_24.round(4).to_dict(orient="records"),
        "winter": winter.round(4).to_dict(orient="records"),
        "loses_to_persistence_at": losses,
        "nomination": nomination,
        "per_horizon": metrics.round(4).to_dict(orient="records"),
    }
    (report_dir / NUMBERS_NAME).write_text(
        json.dumps(payload, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


def models_family(config: Config, name: str) -> str:
    return next(spec.family for spec in config.models.candidates if spec.name == name)


def run(
    config: Config | None = None,
    *,
    frame=None,
    stages: tuple[str, ...] | None = None,
) -> list[Path]:
    """Run the P6 stages in dependency order, then write the Gate 2 nomination."""
    config = config or load_config()
    if frame is None:
        frame = clean.read_interim_series(
            config, config.station_primary.station_id, config.target_parameter
        )
    wanted = set(stages) if stages else {name for name, _ in STAGES}
    written: list[Path] = []
    for command, module_name in STAGES:
        if command not in wanted:
            continue
        module = __import__(f"airquality.{module_name}", fromlist=["run"])
        logger.info("P6 stage: %s", command)
        written.append(module.run(config, frame=frame))
    written.append(candidate_report(config, frame=frame))
    return written


def describe(config: Config | None = None) -> str:
    config = config or load_config()
    return "\n".join(
        [
            "P6 stages      : " + ", ".join(command for command, _ in STAGES),
            "candidate      : nominated by mean skill at h = 12 and h = 24",
            "writes         : reports/benchmarks/p6_*.md and .json, reports/figures/1*.png",
            f"tiers          : {list(features.TIER_IDS)} (W3 only as a labelled bound)",
        ]
    )
