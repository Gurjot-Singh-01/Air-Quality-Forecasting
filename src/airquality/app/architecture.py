"""The pipeline diagram: one layout, three renderings, and the leakage boundary on it.

P8 §6 asks for the Archify output as JSON + HTML + PNG. Archify v3.2.0 is not installed on
this machine (`npx archify --version` resolves to an unrelated 0.0.4 package, and the
``llms.txt`` skill is not present), so this module hand-authors the same content and the
report says so. The page exists either way, which is what §6 requires.

The layout is data: ``LAYERS`` and ``NODES`` define the pipeline, ``svg()`` and
``png()`` draw it, and the app's Architecture page renders the same SVG the committed
HTML embeds. One source of truth, so the page and the artefact cannot drift.

What the diagram has to say, because it is the project's argument:

* data flows XKDR + Open-Meteo -> raw -> interim -> split (with the 192 h purge) ->
  features (tiers W0-W3) -> models -> evaluate / intervals -> the frozen window ->
  the artefact -> the app;
* **the leakage boundary is the feature builder**: one function decides what exists at
  origin *t*. Air features are backward shifts and trailing windows; W1 weather is at or
  before *t*; W2 is an archived forecast issued at or before *t*; W3 -- future reanalysis
  at *t + h* -- is an oracle and has no builder at all.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any

#: Canvas geometry. The height is computed from the number of layers plus the rules
#: panel below them; the PNG uses the same coordinates as the SVG.
WIDTH = 1200
MARGIN = 56
LAYER_HEIGHT = 96
LAYER_GAP = 46
FONT_TITLE = 15
FONT_DETAIL = 12
RULES_WRAP = 58
RULES_LINE = 16

#: The rows of the picture, top to bottom.
LAYERS = (
    "Sources (CC BY 4.0)",
    "Collect",
    "Clean and audit (P3)",
    "Split (P2)",
    "Features (P4) — the leakage boundary",
    "Models (P5, P6)",
    "Evaluate (P4–P6)",
    "Freeze (P7)",
    "Serve (P8)",
)

#: ``(id, layer, title, detail, kind)``. ``kind`` is "source", "data", "process",
#: "boundary" or "output" and only changes the fill colour.
NODES: tuple[tuple[str, int, str, str, str], ...] = (
    (
        "xkdr",
        0,
        "XKDR air API",
        "site_113 PM2.5, hourly IST\n2009–2026, keyed requests",
        "source",
    ),
    (
        "reanalysis",
        0,
        "Open-Meteo archive",
        "ERA5 reanalysis\nW1 at/before t, W3 oracle",
        "source",
    ),
    (
        "forecast",
        0,
        "Open-Meteo historical forecast",
        "explicit models only\nGFS 5 h, JMA 11 h (W2)",
        "source",
    ),
    (
        "raw",
        1,
        "data/raw",
        "immutable, one file per request\nnever rewritten",
        "data",
    ),
    (
        "clean",
        2,
        "clean + audit",
        "sentinels, stuck runs, gaps\nflagged — nothing deleted",
        "process",
    ),
    (
        "interim",
        2,
        "data/interim",
        "complete hourly grid, :30 UTC\nevery hour present, NaN where missing",
        "data",
    ),
    (
        "split",
        3,
        "splits + purge",
        "192 h gap = max lag + max horizon\n5 walk-forward folds, frozen registry",
        "process",
    ),
    (
        "features",
        4,
        "features.build_features",
        "tiers W0 / W1 / W2 — backward shifts\nand trailing windows only; W3 has no builder",
        "boundary",
    ),
    (
        "models",
        5,
        "models + tuning",
        "ridge A/B/C, trees, boosting\ntuning strictly inside each fold",
        "process",
    ),
    (
        "evaluate",
        6,
        "evaluate / intervals",
        "validation folds: MAE, skill,\nblock conformal, block bootstrap",
        "process",
    ),
    (
        "frozen",
        6,
        "the frozen window",
        "2023-09-01 → 2024-08-31\none pre-registered read (P7)",
        "boundary",
    ),
    (
        "report",
        7,
        "reports/final/",
        "final_evaluation.md + .json\npre-registration with SHA-256",
        "output",
    ),
    (
        "artifact",
        7,
        "data/app/final_model.json",
        "24 ridge entries, mean/scale/coef\nself-checksummed, no pickle",
        "output",
    ),
    (
        "app",
        8,
        "Streamlit app",
        "7 pages, offline, no key\nserves the frozen model only",
        "output",
    ),
)

#: ``(from, to)``. The two vertical branches are the validation path (left) and the
#: frozen path (right); they meet again in the app.
EDGES: tuple[tuple[str, str], ...] = (
    ("xkdr", "raw"),
    ("reanalysis", "raw"),
    ("forecast", "raw"),
    ("raw", "clean"),
    ("clean", "interim"),
    ("interim", "split"),
    ("split", "features"),
    ("features", "models"),
    ("models", "evaluate"),
    ("models", "frozen"),
    ("split", "frozen"),
    ("evaluate", "report"),
    ("frozen", "report"),
    ("models", "artifact"),
    ("report", "app"),
    ("artifact", "app"),
)

#: The four rules that make up the boundary, printed beside the diagram and in the JSON.
LEAKAGE_RULES = (
    "Air features are backward shifts and trailing windows over the cleaned grid: a value "
    "can only move from an earlier hour into a later row.",
    "W1 is reanalysis at or before the origin, looked up through the hour containing the "
    "air hour's midpoint — never by matching raw IST labels.",
    "W2 is an archived forecast issued at or before the origin, and only inside that "
    "source's lead: GFS 5 h (verified), JMA 11 h (partially verified, an inference).",
    "W3 — future reanalysis at t + h — is an oracle. It is reported once as a labelled "
    "upper bound and has no feature builder at all: there is no code path that can "
    "produce it.",
)

PROSE = (
    "Two sources enter: XKDR's India Air Quality Database for the PM2.5 record at "
    "Shadipur, and Open-Meteo for weather — ERA5 reanalysis, and archived GFS/JMA "
    "forecasts under explicit model names. Both land in `data/raw/`, which is immutable: "
    "a raw file is re-fetchable from the source, not quietly rewritten by a later run.",
    "Cleaning flags every problem P3 catalogued — censored 999.99 readings, stuck runs, "
    "physically impossible jumps, missing hours — and deletes none of them. The interim "
    "layer is a complete hourly grid on :30 UTC, with NaN where nothing was observed; it "
    "is never imputed.",
    "Splits are walk-forward folds with a 192-hour purge (max lag 168 h plus max horizon "
    "24 h), stored in a registry that carries its own checksum because a frozen split in a "
    "git-ignored directory is not frozen.",
    "The feature builder is the leakage boundary, and it is a single function. It sees only "
    "the rows at or before each origin, so the question \"what did the model know at time "
    "t?\" has one answer in one place. Above it, models are fitted; below it, they are "
    "scored.",
    "Validation-fold results feed the evaluation and the intervals. The frozen window is "
    "entered once, in P7, behind an explicit final-test mode that the ordinary guard still "
    "refuses — and what it produces is the artefact and the report, not a second tuning "
    "pass.",
    "The artefact is plain JSON: per horizon, the column order, the standardiser's mean and "
    "scale, the coefficients and the intercept. The app reads it, verifies both checksums, "
    "and computes the forecast with arithmetic a reader can repeat by hand. No "
    "scikit-learn at inference time, and no fit anywhere in the app.",
)


# --------------------------------------------------------------------------
# layout
# --------------------------------------------------------------------------
def layout() -> dict[str, Any]:
    """Box rectangles and arrow segments, computed once from the data above."""
    boxes: list[dict[str, Any]] = []
    by_layer: dict[int, list[tuple[str, int, str, str, str]]] = {}
    for node in NODES:
        by_layer.setdefault(node[1], []).append(node)
    span = WIDTH - 2 * MARGIN
    for layer, nodes in sorted(by_layer.items()):
        gap = 28 if len(nodes) > 1 else 0
        width = (span - gap * (len(nodes) - 1)) / len(nodes)
        y = MARGIN + layer * (LAYER_HEIGHT + LAYER_GAP)
        for index, (node_id, _, title, detail, kind) in enumerate(nodes):
            boxes.append(
                {
                    "id": node_id,
                    "layer": layer,
                    "title": title,
                    "detail": detail,
                    "kind": kind,
                    "x": MARGIN + index * (width + gap),
                    "y": y,
                    "w": width,
                    "h": LAYER_HEIGHT,
                }
            )
    index = {box["id"]: box for box in boxes}
    edges: list[dict[str, Any]] = []
    for source, target in EDGES:
        left = index[source]
        right = index[target]
        x1 = left["x"] + left["w"] / 2
        y1 = left["y"] + left["h"]
        x2 = right["x"] + right["w"] / 2
        y2 = right["y"]
        if abs(x1 - x2) < 1:
            edges.append({"from": source, "to": target, "points": [(x1, y1), (x2, y2)]})
        else:
            mid = (y1 + y2) / 2
            edges.append(
                {
                    "from": source,
                    "to": target,
                    "points": [(x1, y1), (x1, mid), (x2, mid), (x2, y2)],
                }
            )
    boundary = next(box for box in boxes if box["kind"] == "boundary" and box["id"] == "features")

    # The rules panel sits *below* the diagram: every layer's box spans the full width, so
    # there is no free column on the right for it to sit beside the boundary.
    last_y = MARGIN + (len(LAYERS) - 1) * (LAYER_HEIGHT + LAYER_GAP) + LAYER_HEIGHT
    panel_top = last_y + 42
    wrapped = [textwrap.wrap(rule, RULES_WRAP) for rule in LEAKAGE_RULES]
    left = list(wrapped[:2])
    right = list(wrapped[2:])
    column_lines = max(sum(len(lines) for lines in left), sum(len(lines) for lines in right))
    # 30 px for the panel title, 30 px of slack below the last line: the rasterised text
    # is a little taller than the line count suggests, and a clipped rule is worse than
    # a slightly tall panel.
    panel_height = 30 + column_lines * RULES_LINE + 10 * max(len(left), len(right)) + 30
    panel_x = MARGIN
    panel_w = WIDTH - 2 * MARGIN
    column_width = (panel_w - 60) / 2
    height = panel_top + panel_height + MARGIN
    return {
        "width": WIDTH,
        "height": height,
        "layers": [{"index": i, "title": title} for i, title in enumerate(LAYERS)],
        "boxes": boxes,
        "edges": edges,
        "leakage": {
            "box": "features",
            "y": boundary["y"] - 14,
            "label": (
                "Leakage boundary: build_features is the only function that decides what "
                "exists at origin t"
            ),
            "rules": list(LEAKAGE_RULES),
        },
        "rules_panel": {
            "x": panel_x,
            "y": panel_top,
            "w": panel_w,
            "h": panel_height,
            "columns": [
                {"x": panel_x + 20, "lines": left},
                {"x": panel_x + 20 + column_width + 20, "lines": right},
            ],
            "column_width": column_width,
        },
    }


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


_FILL = {
    "source": ("#e8f1fb", "#2f6fa8"),
    "data": ("#f3f0e8", "#8a7a4a"),
    "process": ("#eef4ee", "#3f7a4a"),
    "boundary": ("#fdeee2", "#b0561f"),
    "output": ("#f1eef7", "#5d4a8a"),
}

def svg() -> str:
    """The diagram as SVG text, sized to its own computed layout."""
    plan = layout()
    height = plan["height"]
    parts: list[str] = []
    # ``width="100%"`` with a viewBox, rather than a fixed pixel width: the same element
    # then fills the standalone HTML page and the app's column without a wrapper iframe.
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" '
        'width="100%" style="max-width:1200px;height:auto" role="img" '
        'aria-label="The project pipeline, from XKDR and Open-Meteo to the app, '
        'with the leakage boundary marked">'
    )
    parts.append(
        "<defs><marker id=\"arrow\" viewBox=\"0 0 10 10\" refX=\"9\" refY=\"5\" "
        'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#5b6470"/></marker></defs>'
    )
    parts.append(f'<rect x="0" y="0" width="{WIDTH}" height="{height}" fill="#ffffff"/>')
    parts.append(
        f'<text x="{MARGIN}" y="30" font-family="Segoe UI, Helvetica, Arial, sans-serif" '
        f'font-size="20" font-weight="600" fill="#1f2733">'
        "Hourly PM2.5 at Shadipur, Delhi — the pipeline and its leakage boundary</text>"
    )
    for edge in plan["edges"]:
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in edge["points"])
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="#5b6470" stroke-width="1.6" '
            'marker-end="url(#arrow)"/>'
        )
    for box in plan["boxes"]:
        fill, stroke = _FILL[box["kind"]]
        dash = ' stroke-dasharray="7 5"' if box["kind"] == "boundary" else ""
        parts.append(
            f'<rect x="{box["x"]:.1f}" y="{box["y"]:.1f}" width="{box["w"]:.1f}" '
            f'height="{box["h"]:.1f}" rx="9" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{2.4 if box["kind"] == "boundary" else 1.4}"{dash}/>'
        )
        parts.append(
            f'<text x="{box["x"] + box["w"] / 2:.1f}" y="{box["y"] + 30:.1f}" '
            'text-anchor="middle" font-family="Segoe UI, Helvetica, Arial, sans-serif" '
            f'font-size="{FONT_TITLE}" font-weight="600" fill="#1f2733">'
            f'{_escape(box["title"])}</text>'
        )
        for line_index, line in enumerate(box["detail"].split("\n")):
            parts.append(
                f'<text x="{box["x"] + box["w"] / 2:.1f}" '
                f'y="{box["y"] + 54 + line_index * 18:.1f}" '
                'text-anchor="middle" font-family="Segoe UI, Helvetica, Arial, sans-serif" '
                f'font-size="{FONT_DETAIL}" fill="#3b4653">{_escape(line)}</text>'
            )
    leakage = plan["leakage"]
    parts.append(
        f'<line x1="{MARGIN}" y1="{leakage["y"]:.1f}" x2="{WIDTH - MARGIN}" '
        f'y2="{leakage["y"]:.1f}" stroke="#b0561f" stroke-width="2" stroke-dasharray="9 6"/>'
    )
    parts.append(
        f'<text x="{MARGIN}" y="{leakage["y"] - 6:.1f}" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif" '
        f'font-size="13" font-weight="600" fill="#b0561f">'
        f'{_escape(leakage["label"])}</text>'
    )
    panel = plan["rules_panel"]
    parts.append(
        f'<rect x="{panel["x"]:.1f}" y="{panel["y"]:.1f}" width="{panel["w"]:.1f}" '
        f'height="{panel["h"]:.1f}" rx="9" fill="#fff8f2" stroke="#b0561f" stroke-width="1.2"/>'
    )
    parts.append(
        f'<text x="{panel["x"] + 20:.1f}" y="{panel["y"] + 24:.1f}" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="13" font-weight="600" '
        'fill="#b0561f">What may exist at origin t — the four rules the boundary enforces</text>'
    )
    for column in panel["columns"]:
        y = panel["y"] + 48
        for lines in column["lines"]:
            for line in lines:
                parts.append(
                    f'<text x="{column["x"]:.1f}" y="{y:.1f}" '
                    'font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12" '
                    f'fill="#3b4653">{_escape(line)}</text>'
                )
                y += RULES_LINE
            y += 10
    parts.append("</svg>")
    return "\n".join(parts)


# --------------------------------------------------------------------------
# png and html
# --------------------------------------------------------------------------
def png(path: str | Path) -> Path:
    """Rasterise the same layout with matplotlib (already a project dependency)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

    plan = layout()
    height = plan["height"]
    figure, axis = plt.subplots(figsize=(WIDTH / 100, height / 100), dpi=100)
    axis.set_xlim(0, WIDTH)
    axis.set_ylim(height, 0)
    axis.axis("off")
    axis.add_patch(Rectangle((0, 0), WIDTH, height, facecolor="white", edgecolor="none", zorder=0))
    axis.text(
        MARGIN,
        24,
        "Hourly PM2.5 at Shadipur, Delhi — the pipeline and its leakage boundary",
        fontsize=15,
        fontweight="600",
        color="#1f2733",
        va="top",
    )
    for edge in plan["edges"]:
        points = edge["points"]
        # Only the last segment carries an arrowhead: one head per edge, as in the SVG.
        for start, end in zip(points[:-2], points[1:-1], strict=True):
            axis.plot(
                [start[0], end[0]],
                [start[1], end[1]],
                color="#5b6470",
                linewidth=1.4,
                solid_capstyle="butt",
                zorder=1,
            )
        if len(points) >= 2:
            axis.add_patch(
                FancyArrowPatch(
                    points[-2],
                    points[-1],
                    arrowstyle="-|>",
                    mutation_scale=11,
                    color="#5b6470",
                    linewidth=1.4,
                    shrinkA=0,
                    shrinkB=0,
                    zorder=1,
                )
            )
    for box in plan["boxes"]:
        fill, stroke = _FILL[box["kind"]]
        axis.add_patch(
            FancyBboxPatch(
                (box["x"], box["y"]),
                box["w"],
                box["h"],
                boxstyle="round,pad=0,rounding_size=9",
                facecolor=fill,
                edgecolor=stroke,
                linewidth=2.0 if box["kind"] == "boundary" else 1.2,
                linestyle="--" if box["kind"] == "boundary" else "-",
                zorder=2,
            )
        )
        axis.text(
            box["x"] + box["w"] / 2,
            box["y"] + 26,
            box["title"],
            ha="center",
            va="center",
            fontsize=10.5,
            fontweight="600",
            color="#1f2733",
            zorder=3,
        )
        axis.text(
            box["x"] + box["w"] / 2,
            box["y"] + 58,
            box["detail"],
            ha="center",
            va="center",
            fontsize=8.4,
            color="#3b4653",
            linespacing=1.45,
            zorder=3,
        )
    leakage = plan["leakage"]
    axis.plot(
        [MARGIN, WIDTH - MARGIN],
        [leakage["y"], leakage["y"]],
        color="#b0561f",
        linewidth=1.6,
        linestyle=(0, (7, 5)),
        zorder=2,
    )
    axis.text(
        MARGIN,
        leakage["y"] - 8,
        leakage["label"],
        fontsize=9,
        fontweight="600",
        color="#b0561f",
        va="bottom",
        zorder=3,
    )
    panel = plan["rules_panel"]
    axis.add_patch(
        FancyBboxPatch(
            (panel["x"], panel["y"]),
            panel["w"],
            panel["h"],
            boxstyle="round,pad=0,rounding_size=8",
            facecolor="#fff8f2",
            edgecolor="#b0561f",
            linewidth=1.0,
            zorder=2,
        )
    )
    axis.text(
        panel["x"] + 20,
        panel["y"] + 22,
        "What may exist at origin t - the four rules the boundary enforces",
        fontsize=9.5,
        fontweight="600",
        color="#b0561f",
        va="top",
        zorder=3,
    )
    for column in panel["columns"]:
        y = panel["y"] + 46
        for lines in column["lines"]:
            for line in lines:
                axis.text(column["x"], y, line, fontsize=8.4, color="#3b4653", va="top", zorder=3)
                y += RULES_LINE
            y += 10
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination, dpi=100, facecolor="white")
    plt.close(figure)
    return destination


def html_document() -> str:
    """The standalone page: the diagram, the rules and the walk-through."""
    rules = "".join(f"<li>{_escape(rule)}</li>" for rule in LEAKAGE_RULES)
    prose = "".join(f"<p>{_escape(paragraph)}</p>" for paragraph in PROSE)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pipeline and leakage boundary — PM2.5 forecasting, Delhi Shadipur</title>
<style>
  body {{ margin: 0; padding: 40px 32px 64px; background: #ffffff; color: #1f2733;
         font-family: "Segoe UI", Helvetica, Arial, sans-serif; line-height: 1.55; }}
  main {{ max-width: 1180px; margin: 0 auto; }}
  h1 {{ font-size: 26px; font-weight: 600; margin: 0 0 6px; }}
  .sub {{ color: #5b6470; margin: 0 0 28px; }}
  h2 {{ font-size: 18px; font-weight: 600; margin: 36px 0 10px; }}
  .figure {{ border: 1px solid #d7dce3; border-radius: 10px; overflow: hidden; }}
  svg {{ display: block; width: 100%; height: auto; }}
  ul {{ padding-left: 20px; }}
  li {{ margin: 7px 0; }}
  code {{ background: #f2f4f7; padding: 1px 5px; border-radius: 4px; font-size: 0.94em; }}
  footer {{ margin-top: 40px; color: #5b6470; font-size: 13px; }}
</style>
</head>
<body>
<main>
  <h1>Hourly PM2.5 at Shadipur, Delhi — the pipeline</h1>
  <p class="sub">From the XKDR air record and Open-Meteo weather to the frozen model and the app.
  Data CC BY 4.0; code MIT.</p>

  <div class="figure">
{svg()}
  </div>

  <h2>The leakage boundary</h2>
  <p>One function decides what exists at the moment a forecast is issued. Everything it can
  see is listed here, and nothing else is allowed in a feature column:</p>
  <ul>{rules}</ul>

  <h2>The data flow</h2>
  {prose}

  <footer>
    Hand-authored for P8: the Archify CLI specified by the phase brief is not installed on the
    build machine, so this page and its PNG carry the same content, drawn from the same layout
    data in <code>src/airquality/app/architecture.py</code>.
  </footer>
</main>
</body>
</html>
"""


def json_payload() -> dict[str, Any]:
    """The diagram as data, for a reader who wants the graph rather than a picture."""
    plan = layout()
    return {
        "phase": "P8",
        "title": "Hourly PM2.5 at Shadipur, Delhi — the pipeline and its leakage boundary",
        "tool": (
            "hand-authored: Archify v3.2.0 is not installed on the build machine, so the "
            "layout is data in src/airquality/app/architecture.py and is rendered to SVG, "
            "HTML and PNG from it"
        ),
        "canvas": {"width": plan["width"], "height": plan["height"]},
        "layers": plan["layers"],
        "nodes": [
            {
                "id": box["id"],
                "layer": box["layer"],
                "title": box["title"],
                "detail": box["detail"],
                "kind": box["kind"],
                "rect": {key: box[key] for key in ("x", "y", "w", "h")},
            }
            for box in plan["boxes"]
        ],
        "edges": [{"from": edge["from"], "to": edge["to"]} for edge in plan["edges"]],
        "leakage_boundary": {
            "node": "features",
            "statement": plan["leakage"]["label"],
            "rules": list(LEAKAGE_RULES),
        },
        "prose": list(PROSE),
    }


def write_assets(directory: str | Path) -> list[Path]:
    """Write ``pipeline.json``, ``pipeline.html`` and ``pipeline.png``."""
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "pipeline.json"
    json_path.write_text(
        json.dumps(json_payload(), indent=1, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    html_path = target / "pipeline.html"
    html_path.write_text(html_document(), encoding="utf-8", newline="\n")
    png_path = png(target / "pipeline.png")
    return [json_path, html_path, png_path]
