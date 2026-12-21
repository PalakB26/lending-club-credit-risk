"""Charts for the README, drawn from the Stage 5 tables. Same house style as Stage 3."""

from pathlib import Path

import duckdb
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from stage3_charts import (
    DPI, GRID, SERIES, SURFACE, TEXT, TEXT_SECONDARY, label_points, new_figure, rounded_columns, save, style_panel,
)
from stage4_charts import rounded_bars

SECOND_SERIES = "#f47230"   # second slot of the palette, used for the predicted line
NEUTRAL = "#b8b8b8"         # grey: challengers in the contest, LendingClub's grading elsewhere


def chart_contest(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    rows = con.execute(
        "SELECT model, role, gini_validation, gini_test FROM contest_results ORDER BY validation_rank"
    ).fetchall()
    sub_grade = con.execute(
        "SELECT gini FROM champion_validation WHERE sample = 'test' AND ranker = 'LendingClub sub-grade'"
    ).fetchone()[0]
    names = [row[0] for row in rows]
    colors = [SERIES if row[1] == "Champion" else NEUTRAL for row in rows]
    same_order = [r[0] for r in sorted(rows, key=lambda r: -r[2])] == [r[0] for r in sorted(rows, key=lambda r: -r[3])]
    champion_test_rank = 1 + sum(row[3] > rows[0][3] for row in rows)
    ys = list(range(len(rows)))

    fig, axes = plt.subplots(
        1, 2, figsize=(9, 4.9), dpi=DPI, sharey=True,
        gridspec_kw={"wspace": 0.10, "left": 0.30, "right": 0.95, "top": 0.66, "bottom": 0.19},
    )
    title = ("The model chosen on late-2014 loans was still the best on 2015" if champion_test_rank == 1
             else f"The model chosen on late-2014 loans came {champion_test_rank} on 2015")
    fig.text(0.04, 0.96, title, fontsize=13, fontweight="bold", color=TEXT, va="top")
    fig.text(0.04, 0.895,
             "Gini of six deployable candidates, all fitted on January 2013 to September 2014. The champion\n"
             "is picked on the validation quarter; the test year is looked at afterwards. "
             + ("The two rankings agree." if same_order else "The two rankings differ."),
             fontsize=9.5, color=TEXT_SECONDARY, va="top", linespacing=1.35)

    panels = (
        (axes[0], "Validation: October to December 2014", [row[2] for row in rows]),
        (axes[1], "Test: 2015", [row[3] for row in rows]),
    )
    for ax, label, _values in panels:
        ax.set_title(label, loc="left", fontsize=10, color=TEXT, pad=22)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_linewidth(0.75)
        ax.grid(axis="x", color=GRID, linewidth=0.75)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, labelsize=9)
        ax.set_xlim(0, 0.45)
        ax.set_xticks([0, 0.1, 0.2, 0.3, 0.4])
        ax.set_ylim(len(rows) - 0.4, -0.6)
        ax.set_xlabel("Gini", fontsize=9)
    axes[0].set_yticks(ys)
    axes[0].set_yticklabels(names, color=TEXT)

    # LendingClub's sub-grade on the same test loans, for reference.
    axes[1].axvline(sub_grade, color=TEXT_SECONDARY, linewidth=1.1, linestyle=(0, (6, 4)))
    axes[1].annotate(f"LendingClub sub-grade {sub_grade:.3f}", (sub_grade, 1), xycoords=("data", "axes fraction"),
                     xytext=(0, 4), textcoords="offset points", ha="center", va="bottom",
                     fontsize=8.5, color=TEXT_SECONDARY)
    fig.legend(
        handles=[
            Line2D([], [], marker="s", linestyle="", markersize=8, color=SERIES, label="Champion"),
            Line2D([], [], marker="s", linestyle="", markersize=8, color=NEUTRAL, label="Challenger"),
        ],
        loc="lower left", bbox_to_anchor=(0.04, 0.02), ncol=2, frameon=False, fontsize=9,
        labelcolor=TEXT, handletextpad=0.3, columnspacing=1.5, borderaxespad=0,
    )

    for ax, _label, values in panels:
        rounded_bars(ax, ys, values, colors, max_height_pt=11)
        for y, value in zip(ys, values):
            ax.annotate(f"{value:.3f}", (value, y), xytext=(5, 0), textcoords="offset points",
                        ha="left", va="center", fontsize=9, color=TEXT,
                        bbox={"facecolor": SURFACE, "edgecolor": "none", "pad": 1.0})
    return save(fig, folder / "model_contest.png")


def chart_gini(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    order = ["Champion", "LendingClub sub-grade", "Simple scorecard", "LendingClub grade"]
    ticks = ["Champion", "LendingClub\nsub-grade", "Simple\nscorecard", "LendingClub\ngrade"]
    colors = [SERIES, NEUTRAL, SERIES, NEUTRAL]
    test = dict(con.execute("SELECT ranker, gini FROM champion_validation WHERE sample = 'test'").fetchall())
    ahead = test["Champion"] > test["LendingClub sub-grade"]

    fig, axes = plt.subplots(
        1, 2, figsize=(9, 5.3), dpi=DPI, sharey=True,
        gridspec_kw={"wspace": 0.10, "left": 0.08, "right": 0.95, "top": 0.72, "bottom": 0.22},
    )
    title = ("The champion ranks 2015 loans better than LendingClub's sub-grade" if ahead
             else "The champion ranks 2015 loans close to LendingClub's sub-grade")
    fig.text(0.08, 0.96, title, fontsize=13, fontweight="bold", color=TEXT, va="top")
    fig.text(0.08, 0.905,
             "Gini on the same loans: 0 is a random ranking and 1 a perfect one. Both project models are\n"
             "fitted on 2013-2014 loans and use application fields only.",
             fontsize=9.5, color=TEXT_SECONDARY, va="top", linespacing=1.35)

    drawn = []
    for ax, sample, label in zip(axes, ("train", "test"), ("Training: 2013-2014", "Test: 2015")):
        values = dict(con.execute(
            "SELECT ranker, gini FROM champion_validation WHERE sample = ?", [sample]
        ).fetchall())
        heights = [values[name] for name in order]
        ax.set_title(label, loc="left", fontsize=10, color=TEXT, pad=8)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_linewidth(0.75)
        ax.grid(axis="y", color=GRID, linewidth=0.75)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, labelsize=9)
        ax.set_xlim(-0.6, 3.6)
        ax.set_ylim(0, 0.45)
        ax.set_yticks([0, 0.1, 0.2, 0.3, 0.4])
        ax.set_xticks(range(4))
        ax.set_xticklabels(ticks, color=TEXT)
        drawn.append((ax, heights))
    fig.legend(
        handles=[
            Line2D([], [], marker="s", linestyle="", markersize=8, color=SERIES, label="This project"),
            Line2D([], [], marker="s", linestyle="", markersize=8, color=NEUTRAL, label="LendingClub benchmark"),
        ],
        loc="lower left", bbox_to_anchor=(0.08, 0.03), ncol=2, frameon=False, fontsize=9,
        labelcolor=TEXT, handletextpad=0.3, columnspacing=1.5, borderaxespad=0,
    )

    for ax, heights in drawn:
        for position, (height, color) in enumerate(zip(heights, colors)):
            rounded_columns(ax, [position], [height], color=color)
        label_points(ax, range(4), heights, [f"{value:.3f}" for value in heights], dy=4)
    return save(fig, folder / "gini_comparison.png")


def chart_calibration(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    fig, axes = new_figure(
        2,
        "The champion ranks 2015 loans correctly but predicts too few defaults",
        "Predicted and actual bad rate by score decile, from the lowest scores (1) to the highest (10).\n"
        "The model was fitted on 2013-2014 loans only.",
        height=6.6,
        bottom=0.10,
    )
    overall = dict(
        (sample, (predicted, actual)) for sample, predicted, actual in con.execute(
            "SELECT sample, predicted_bad_rate_pct, bad_rate_pct FROM champion_validation WHERE ranker = 'Champion'"
        ).fetchall()
    )
    for ax, sample, name in zip(axes, ("train", "test"), ("Training: loans issued 2013-2014", "Test: loans issued 2015")):
        label = f"{name}. Overall: predicted {overall[sample][0]:.1f}%, actual {overall[sample][1]:.1f}%"
        rows = con.execute(
            "SELECT decile, predicted_bad_rate_pct, actual_bad_rate_pct FROM champion_calibration "
            "WHERE sample = ? ORDER BY decile",
            [sample],
        ).fetchall()
        deciles = [row[0] for row in rows]
        predicted = [row[1] for row in rows]
        actual = [row[2] for row in rows]
        style_panel(ax, label, percent=True)
        ax.set_xlim(0.5, 10.5)
        ax.set_ylim(0, 35)
        ax.set_yticks([0, 10, 20, 30])
        for values, color in ((predicted, SECOND_SERIES), (actual, SERIES)):
            ax.plot(deciles, values, color=color, linewidth=1.5, marker="o", markersize=6.5,
                    markeredgecolor=SURFACE, markeredgewidth=1.5, solid_capstyle="round")
    axes[-1].set_xticks(range(1, 11))
    axes[-1].set_xlabel("Score decile (1 = lowest scores, 10 = highest)", fontsize=9)
    axes[0].legend(
        handles=[
            Line2D([], [], color=SERIES, linewidth=1.5, marker="o", markersize=6, label="Actual"),
            Line2D([], [], color=SECOND_SERIES, linewidth=1.5, marker="o", markersize=6, label="Predicted"),
        ],
        loc="upper right", frameon=False, fontsize=9, labelcolor=TEXT, ncol=2, handletextpad=0.5,
    )
    return save(fig, folder / "calibration.png")


def draw_all(con: duckdb.DuckDBPyConnection, folder: Path) -> list[Path]:
    return [chart_contest(con, folder), chart_gini(con, folder), chart_calibration(con, folder)]
