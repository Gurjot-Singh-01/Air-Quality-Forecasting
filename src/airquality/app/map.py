"""The Delhi station map: the archive's newest reading per station, coloured by band.

Three jobs, and no fourth:

* **load** ``data/app/delhi_stations.parquet`` -- one row per station, collected by
  ``scripts/collect_station_map.py`` from the same XKDR archive the model is built on;
* **join** it to :mod:`airquality.app.bands`, recomputing each row's band from its value
  and refusing the file if the stored label or colour disagrees, so the legend cannot
  drift from the numbers;
* **draw** an Altair chart: longitude and latitude under Altair's mercator projection on a
  plain background, one point per station, coloured by CPCB band, with the reading in the
  tooltip and the model's own station marked differently.

There is deliberately no basemap. A tile service would be a runtime request to another
host, and this app's promise is that it makes none: every page reads ``data/app/`` and
nothing else.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import altair as alt
import pandas as pd

from airquality.app import bands, data
from airquality.config import Config, load_config

#: The committed file, and its columns in order.
NAME = "delhi_stations.parquet"
COLUMNS = (
    "station_id",
    "station_name",
    "latitude",
    "longitude",
    "value_ug_m3",
    "observed_utc",
    "band_label",
    "band_colour",
)

#: The one station the model forecasts for. Marked with a ring and named in the chart,
#: because a map of 50 stations otherwise implies 50 forecasts.
HIGHLIGHT_STATION = "site_113"
HIGHLIGHT_NOTE = "the station the forecast is for"


class MapDataError(RuntimeError):
    """The committed station map is missing or disagrees with the CPCB bands."""


def artefact_path(config: Config | None = None) -> Path:
    config = config or load_config()
    return data.app_directory(config) / NAME


def load(config: Config | None = None, *, path: Path | None = None) -> pd.DataFrame:
    """The committed station map, joined to the CPCB bands.

    Raises :class:`MapDataError` for a missing file, a missing column or a row whose
    stored band disagrees with :func:`airquality.app.bands.band` -- the last one is the
    join, and it fails loudly rather than recolouring a station silently.
    """
    config = config or load_config()
    source = Path(path) if path is not None else artefact_path(config)
    if not source.is_file():
        raise MapDataError(
            f"{source} does not exist: run `python scripts/collect_station_map.py`"
        )
    frame = pd.read_parquet(source)
    missing = [name for name in COLUMNS if name not in frame.columns]
    if missing:
        raise MapDataError(f"{source} is missing the columns {missing}")
    frame = frame.loc[:, list(COLUMNS)].copy()
    if frame.empty:
        raise MapDataError(f"{source} carries no station")
    for column in ("latitude", "longitude", "value_ug_m3"):
        frame[column] = pd.to_numeric(frame[column], errors="raise").astype("float64")
    frame["observed_utc"] = pd.to_datetime(frame["observed_utc"], utc=True)
    if frame["station_id"].duplicated().any():
        duplicates = sorted(frame.loc[frame["station_id"].duplicated(), "station_id"].unique())
        raise MapDataError(f"{source} carries {duplicates} more than once")
    return with_bands(frame)


def with_bands(frame: pd.DataFrame) -> pd.DataFrame:
    """Attach each station's CPCB band from its value, and check the stored one agrees."""
    expected = [bands.band(float(value)) for value in frame["value_ug_m3"]]
    labels = [item[0] for item in expected]
    colours = [item[1] for item in expected]
    mismatch = frame.index[
        (frame["band_label"].to_numpy() != pd.Series(labels, index=frame.index).to_numpy())
        | (frame["band_colour"].to_numpy() != pd.Series(colours, index=frame.index).to_numpy())
    ]
    if len(mismatch):
        first = frame.loc[mismatch[0]]
        raise MapDataError(
            f"{first['station_id']} is stored as {first['band_label']} "
            f"{first['band_colour']} but {first['value_ug_m3']:.2f} µg/m³ is "
            f"{labels[frame.index.get_loc(mismatch[0])]}"
        )
    order = {item.label: index for index, item in enumerate(bands.band_strip())}
    out = frame.copy()
    out["band_order"] = out["band_label"].map(order).astype("int16")
    return out.sort_values(["band_order", "station_id"]).reset_index(drop=True)


def as_of(frame: pd.DataFrame) -> pd.Timestamp:
    """The newest reading in the file -- the moment the map describes."""
    return pd.Timestamp(frame["observed_utc"].max())


def band_counts(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per CPCB band in scale order, with its colour and how many stations are in it.

    Bands with no station are kept at zero: a reader looking for the red end of the scale
    should see that it is empty rather than not mentioned.
    """
    counts = frame["band_label"].value_counts()
    return pd.DataFrame(
        [
            {
                "band": item.label,
                "colour": item.colour,
                "stations": int(counts.get(item.label, 0)),
            }
            for item in bands.band_strip()
        ]
    )


def chart(
    frame: pd.DataFrame,
    *,
    highlight: str = HIGHLIGHT_STATION,
    width: int = 640,
    height: int = 430,
) -> alt.LayerChart:
    """The map: one point per station, coloured by CPCB band, on a plain background.

    ``project(type="mercator")`` is Altair's own projection; nothing is fetched to draw it.
    """
    scale = alt.Scale(
        domain=[item.label for item in bands.band_strip()],
        range=[item.colour for item in bands.band_strip()],
    )
    points = (
        alt.Chart(frame)
        .mark_circle(size=95, stroke="#ffffff", strokeWidth=0.8)
        .encode(
            x=alt.X("longitude:Q", title="longitude", scale=alt.Scale(zero=False, nice=False)),
            y=alt.Y("latitude:Q", title="latitude", scale=alt.Scale(zero=False, nice=False)),
            color=alt.Color("band_label:N", title="CPCB band", scale=scale),
            tooltip=[
                alt.Tooltip("station_name:N", title="station"),
                alt.Tooltip("value_ug_m3:Q", title="PM2.5 (µg/m³)", format=".1f"),
                alt.Tooltip("band_label:N", title="CPCB band"),
                alt.Tooltip("observed_utc:T", title="observed (UTC)", format="%Y-%m-%d %H:%M"),
            ],
        )
    )

    marked = frame.loc[frame["station_id"] == highlight]
    if marked.empty:
        raise MapDataError(f"{highlight} is not in the station map, so it cannot be marked")
    # A mid grey ring and label read on both the light and the dark theme; the band colours
    # stay the only saturated ink on the chart.
    ring = (
        alt.Chart(marked)
        .mark_point(size=520, filled=False, strokeWidth=2.5, color="#7a7a7a")
        .encode(x="longitude:Q", y="latitude:Q")
    )
    label = (
        alt.Chart(marked.assign(label=f"{highlight} — {HIGHLIGHT_NOTE}"))
        .mark_text(dx=10, dy=-14, align="left", fontSize=11, fontWeight="bold", color="#7a7a7a")
        .encode(x="longitude:Q", y="latitude:Q", text="label:N")
    )

    return (
        alt.layer(points, ring, label)
        .project(type="mercator")
        .properties(width=width, height=height)
        # A plain background: no graticule, no frame. The projection is the whole map.
        .configure_axis(grid=False, domain=False, tickCount=5)
        .configure_view(stroke=None)
    )


def summary(frame: pd.DataFrame) -> dict[str, Any]:
    """The numbers the Forecast page's caption states, all computed from the file."""
    counts = band_counts(frame)
    return {
        "stations": int(len(frame)),
        "as_of": as_of(frame),
        "oldest": pd.Timestamp(frame["observed_utc"].min()),
        "bands": dict(zip(counts["band"], counts["stations"], strict=True)),
        "non_empty_bands": int((counts["stations"] > 0).sum()),
    }


__all__ = [
    "COLUMNS",
    "HIGHLIGHT_NOTE",
    "HIGHLIGHT_STATION",
    "MapDataError",
    "NAME",
    "artefact_path",
    "as_of",
    "band_counts",
    "chart",
    "load",
    "summary",
    "with_bands",
]
