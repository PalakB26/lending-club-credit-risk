"""Charts for the README, drawn from the Stage 4 tables. Same house style as Stage 3."""

from pathlib import Path

import duckdb
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from matplotlib.transforms import IdentityTransform

from stage3_charts import DPI, GRID, SERIES, SURFACE, TEXT, TEXT_SECONDARY, rounded_columns, save

DROPPED = "#b8b8b8"


def rounded_bars(ax, ys, widths, colors, max_height_pt: float = 9.0, radius_pt: float = 3.0) -> None:
    """Horizontal bars with a rounded tip and a square base, drawn in pixel coordinates."""
    fig = ax.figure
    fig.canvas.draw()
    to_px = fig.dpi / 72.0
    slot_px = abs(ax.transData.transform((0, 1))[1] - ax.transData.transform((0, 0))[1])
    height = min(max_height_pt * to_px, slot_px * 0.62)
    for y, width, color in zip(ys, widths, colors):
        base, cy = ax.transData.transform((0, y))
        tip, _ = ax.transData.transform((width, y))
        bottom, top = cy - height / 2, cy + height / 2
        r = min(radius_pt * to_px, height / 2, (tip - base) / 2)
        path = MplPath(
            [
                (base, bottom), (tip - r, bottom), (tip, bottom), (tip, bottom + r),
                (tip, top - r), (tip, top), (tip - r, top), (base, top), (base, bottom),
            ],
            [
                MplPath.MOVETO, MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3,
                MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3, MplPath.LINETO, MplPath.CLOSEPOLY,
            ],
        )
        fig.add_artist(PathPatch(path, transform=IdentityTransform(), facecolor=color, edgecolor="none"))


def chart_information_value(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    rows = con.execute(
        "SELECT variable, information_value, decision FROM variable_selection "
        "WHERE information_value >= 0.01 ORDER BY rank_by_iv"
    ).fetchall()
    names = [row[0] for row in rows]
    values = [row[1] for row in rows]
    colors = [SERIES if row[2] == "selected" else DROPPED for row in rows]
    n_selected = sum(row[2] == "selected" for row in rows)
    ys = list(range(len(rows)))

    fig, ax = plt.subplots(figsize=(9, 0.27 * len(rows) + 1.9), dpi=DPI)
    top = 1 - 1.35 / fig.get_figheight()
    fig.subplots_adjust(left=0.27, right=0.93, top=top, bottom=0.6 / fig.get_figheight())
    fig.text(0.04, 1 - 0.28 / fig.get_figheight(),
             f"{n_selected} inputs carry the scorecard; no single one is strong",
             fontsize=13, fontweight="bold", color=TEXT, va="top")
    fig.text(0.04, 1 - 0.62 / fig.get_figheight(),
             "Information value on the training sample. Inputs under 0.01 are not shown. An input is dropped\n"
             "when it is below the minimum or too similar to a stronger input already selected.",
             fontsize=9.5, color=TEXT_SECONDARY, va="top", linespacing=1.35)

    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_linewidth(0.75)
    ax.grid(axis="x", color=GRID, linewidth=0.75)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, labelsize=9)
    ax.set_xlim(0, 0.15)
    ax.set_xticks([0, 0.05, 0.10, 0.15])
    ax.set_ylim(len(rows) - 0.4, -0.6)
    ax.set_yticks(ys)
    ax.set_yticklabels(names, color=TEXT)
    ax.set_xlabel("Information value", fontsize=9)

    ax.axvline(0.02, color=TEXT_SECONDARY, linewidth=1.1, linestyle=(0, (6, 4)))
    ax.annotate("Minimum 0.02", (0.02, 1), xycoords=("data", "axes fraction"), xytext=(0, 4),
                textcoords="offset points", ha="center", va="bottom", fontsize=8.5, color=TEXT_SECONDARY)
    ax.legend(
        handles=[
            Line2D([], [], marker="s", linestyle="", markersize=8, color=SERIES, label="Selected"),
            Line2D([], [], marker="s", linestyle="", markersize=8, color=DROPPED, label="Dropped"),
        ],
        loc="lower right", frameon=False, fontsize=9, labelcolor=TEXT, handletextpad=0.3,
    )

    rounded_bars(ax, ys, values, colors)
    for y, value in zip(ys, values):
        ax.annotate(f"{value:.3f}", (value, y), xytext=(5, 0), textcoords="offset points",
                    ha="left", va="center", fontsize=8.5, color=TEXT,
                    bbox={"facecolor": SURFACE, "edgecolor": "none", "pad": 1.0})
    return save(fig, folder / "information_value.png")


def chart_bands(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    variables = [row[0] for row in con.execute(
        "SELECT variable FROM variable_selection WHERE decision = 'selected' ORDER BY rank_by_iv"
    ).fetchall()]
    n_cols = 5
    n_rows = -(-len(variables) // n_cols)
    fig, axes = plt.subplots(
        n_rows, n_cols, figsize=(9, 1.75 * n_rows + 1.5), dpi=DPI, sharey=True,
        gridspec_kw={"hspace": 0.75, "wspace": 0.18, "left": 0.07, "right": 0.97,
                     "top": 1 - 1.45 / (1.75 * n_rows + 1.5), "bottom": 0.07},
    )
    fig.text(0.07, 1 - 0.25 / fig.get_figheight(),
             "Every selected input moves risk in one direction",
             fontsize=13, fontweight="bold", color=TEXT, va="top")
    fig.text(0.07, 1 - 0.58 / fig.get_figheight(),
             "Bad rate by band on the training sample. Bands run from the lowest values (1) to the highest;\n"
             "M is the band for missing values.",
             fontsize=9.5, color=TEXT_SECONDARY, va="top", linespacing=1.35)

    panels = list(axes.flat)
    drawn = []
    for ax, variable in zip(panels, variables):
        rows = con.execute(
            "SELECT band, bad_rate_train_pct FROM binning_table WHERE variable = ? ORDER BY band_order",
            [variable],
        ).fetchall()
        ticks = ["M" if band == "Missing" else str(i + 1) for i, (band, _) in enumerate(rows)]
        rates = [row[1] for row in rows]
        ax.set_title(variable, loc="left", fontsize=8.5, color=TEXT, pad=5)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_linewidth(0.75)
        ax.grid(axis="y", color=GRID, linewidth=0.75)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, labelsize=8)
        ax.set_xlim(-0.7, 6.7)
        ax.set_ylim(0, 24)
        ax.set_yticks([0, 10, 20])
        ax.yaxis.set_major_formatter(lambda value, _position: f"{value:g}%")
        ax.set_xticks(range(len(rows)))
        ax.set_xticklabels(ticks)
        drawn.append((ax, list(range(len(rows))), rates))
    for ax in panels[len(variables):]:
        ax.set_visible(False)

    for ax, xs, rates in drawn:
        rounded_columns(ax, xs, rates, max_width_pt=9, radius_pt=2.5)
    return save(fig, folder / "bad_rate_by_band.png")


def draw_all(con: duckdb.DuckDBPyConnection, folder: Path) -> list[Path]:
    return [chart_information_value(con, folder), chart_bands(con, folder)]
