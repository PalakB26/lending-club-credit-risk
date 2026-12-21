"""Charts for the README, drawn from the Stage 3 summary tables.

House style: one colour for the data, thin marks, hairline grid, labels in
text colours, and two stacked panels instead of a second y-axis.
"""

from pathlib import Path

import duckdb
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import PathPatch  # noqa: E402
from matplotlib.path import Path as MplPath  # noqa: E402
from matplotlib.transforms import IdentityTransform  # noqa: E402

SERIES = "#257de0"
TEXT = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"
DPI = 150

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "Arial", "DejaVu Sans"],
        "font.size": 9,
        "text.color": TEXT,
        "axes.edgecolor": GRID,
        "axes.labelcolor": TEXT_SECONDARY,
        "xtick.color": TEXT_SECONDARY,
        "ytick.color": TEXT_SECONDARY,
        "figure.facecolor": SURFACE,
        "axes.facecolor": SURFACE,
        "savefig.facecolor": SURFACE,
    }
)


def new_figure(n_panels: int, title: str, subtitle: str, height: float = 6.0, bottom: float = 0.08):
    """A figure with a title, a subtitle of one or two lines, and stacked panels."""
    top = 0.80 if "\n" not in subtitle else 0.755
    fig, axes = plt.subplots(
        n_panels, 1, figsize=(9, height), dpi=DPI, sharex=True,
        gridspec_kw={"hspace": 0.42, "left": 0.08, "right": 0.95, "top": top, "bottom": bottom},
    )
    fig.text(0.08, 0.96, title, fontsize=13, fontweight="bold", color=TEXT, va="top")
    fig.text(0.08, 0.91, subtitle, fontsize=9.5, color=TEXT_SECONDARY, va="top", linespacing=1.35)
    return fig, list(axes)


def style_panel(ax, label: str, percent: bool = False) -> None:
    ax.set_title(label, loc="left", fontsize=10, color=TEXT, pad=8)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_linewidth(0.75)
    ax.grid(axis="y", color=GRID, linewidth=0.75)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, labelsize=9)
    if percent:
        ax.yaxis.set_major_formatter(lambda value, _position: f"{value:g}%")
    else:
        ax.yaxis.set_major_formatter(
            lambda value, _position: f"{value / 1000:g}K" if value >= 1000 else f"{value:g}"
        )


def rounded_columns(ax, xs, heights, max_width_pt: float = 18.0, radius_pt: float = 3.0,
                    color: str = SERIES) -> None:
    """Columns with a rounded top and a square base, at most max_width_pt wide.

    Drawn in pixel coordinates so the corner radius is the same on every bar.
    Axis limits must be set before calling this.
    """
    fig = ax.figure
    fig.canvas.draw()
    to_px = fig.dpi / 72.0
    slot_px = abs(ax.transData.transform((1, 0))[0] - ax.transData.transform((0, 0))[0])
    if len(xs) > 1:
        slot_px *= abs(xs[1] - xs[0])
    width = min(max_width_pt * to_px, slot_px * 0.62)
    for x, height in zip(xs, heights):
        if not height:
            continue
        cx, base = ax.transData.transform((x, 0))
        _, top = ax.transData.transform((x, height))
        left, right = cx - width / 2, cx + width / 2
        r = min(radius_pt * to_px, width / 2, (top - base) / 2)
        path = MplPath(
            [
                (left, base), (left, top - r), (left, top), (left + r, top),
                (right - r, top), (right, top), (right, top - r), (right, base), (left, base),
            ],
            [
                MplPath.MOVETO, MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3,
                MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3, MplPath.LINETO, MplPath.CLOSEPOLY,
            ],
        )
        fig.add_artist(PathPatch(path, transform=IdentityTransform(), facecolor=color, edgecolor="none"))


def label_points(ax, xs, ys, texts, dy: float = 7) -> None:
    """Write a value above each point, or below it when dy is negative."""
    for x, y, text in zip(xs, ys, texts):
        ax.annotate(text, (x, y), xytext=(0, dy), textcoords="offset points",
                    ha="center", va="bottom" if dy >= 0 else "top", fontsize=9, color=TEXT)


def reference_line(ax, x: float, name: str, align: str = "left") -> None:
    ax.axvline(x, color=TEXT_SECONDARY, linewidth=1.1, linestyle=(0, (6, 4)))
    offset = 5 if align == "left" else -5
    ax.annotate(name, (x, 1), xycoords=("data", "axes fraction"), xytext=(offset, -2),
                textcoords="offset points", ha=align, va="top", fontsize=8.5, color=TEXT_SECONDARY)


def save(fig, path: Path) -> Path:
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path


def chart_quarterly(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    rows = con.execute(
        "SELECT issue_quarter, loans, bad_rate_pct FROM explore_quarterly "
        "WHERE issue_quarter >= '2009-Q1' ORDER BY issue_quarter"
    ).fetchall()
    quarters = [row[0] for row in rows]
    xs = list(range(len(rows)))
    loans = [row[1] for row in rows]
    bad_rate = [row[2] for row in rows]

    fig, (ax_rate, ax_loans) = new_figure(
        2,
        "Bad rate rose from about 12% to 15% as lending grew",
        "36-month loans by issue quarter. The rise runs from 2013 to 2015; quarters before 2009 have\n"
        "too few loans to plot.",
    )
    style_panel(ax_rate, "Bad rate (share of loans charged off)", percent=True)
    ax_rate.plot(xs, bad_rate, color=SERIES, linewidth=1.5, solid_capstyle="round", solid_joinstyle="round")
    ax_rate.plot(xs[-1], bad_rate[-1], "o", color=SERIES, markersize=6.5,
                 markeredgecolor=SURFACE, markeredgewidth=1.5)
    ax_rate.annotate(f"{bad_rate[-1]:.1f}%", (xs[-1], bad_rate[-1]), xytext=(8, 0),
                     textcoords="offset points", va="center", fontsize=9, color=TEXT)
    ax_rate.set_ylim(0, 18)
    ax_rate.set_yticks([0, 5, 10, 15])
    reference_line(ax_rate, quarters.index("2013-Q1") - 0.5, "Training: 2013-2014")
    reference_line(ax_rate, quarters.index("2015-Q1") - 0.5, "Test: 2015")

    style_panel(ax_loans, "Loans issued per quarter")
    ax_loans.set_xlim(-0.8, len(xs) + 0.8)
    ax_loans.set_ylim(0, 100_000)
    ax_loans.set_yticks([0, 25_000, 50_000, 75_000, 100_000])
    ax_loans.set_xticks([i for i, q in enumerate(quarters) if q.endswith("Q1")])
    ax_loans.set_xticklabels([q[:4] for q in quarters if q.endswith("Q1")])
    rounded_columns(ax_loans, xs, loans, max_width_pt=10)
    label_points(ax_loans, [xs[-1]], [loans[-1]], [f"{loans[-1]:,}"], dy=5)
    return save(fig, folder / "bad_rate_by_quarter.png")


def chart_maturity(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    rows = con.execute(
        "SELECT issue_year, open_share_pct, apparent_bad_rate_pct FROM explore_maturity_bias "
        "WHERE issue_year >= 2009 ORDER BY issue_year"
    ).fetchall()
    years = [row[0] for row in rows]
    open_share = [row[1] for row in rows]
    apparent = [row[2] for row in rows]
    late = [i for i, year in enumerate(years) if year >= 2015]

    fig, (ax_open, ax_rate) = new_figure(
        2,
        "Loans issued after 2015 cannot be judged yet",
        "36-month loans by issue year. Bad loans close early and good loans close at the end, so the\n"
        "closed loans of a recent year are not a fair sample.",
        height=6.3,
    )
    style_panel(ax_open, "Share of loans still open", percent=True)
    ax_open.set_xlim(years[0] - 0.6, years[-1] + 0.6)
    ax_open.set_ylim(0, 100)
    ax_open.set_yticks([0, 25, 50, 75, 100])
    reference_line(ax_open, 2015.5, "Scope ends December 2015", align="right")

    style_panel(ax_rate, "Bad rate among loans that have closed", percent=True)
    ax_rate.plot(years, apparent, color=SERIES, linewidth=1.5, marker="o", markersize=6.5,
                 markeredgecolor=SURFACE, markeredgewidth=1.5)
    ax_rate.set_ylim(0, 30)
    ax_rate.set_yticks([0, 10, 20, 30])
    ax_rate.set_xticks(years)
    reference_line(ax_rate, 2015.5, "Not reliable after this line", align="left")
    for i in late:
        # The last point sits at the end of a falling line, so its label goes below.
        label_points(ax_rate, [years[i]], [apparent[i]], [f"{apparent[i]:.1f}%"],
                     dy=-9 if i == len(years) - 1 else 7)

    rounded_columns(ax_open, years, open_share)
    label_points(ax_open, [years[i] for i in late if open_share[i] >= 1],
                 [open_share[i] for i in late if open_share[i] >= 1],
                 [f"{open_share[i]:.0f}%" for i in late if open_share[i] >= 1], dy=4)
    return save(fig, folder / "maturity_bias.png")


def chart_grade(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    rows = con.execute(
        "SELECT grade, bad_rate_pct, return_pct FROM explore_money_by_grade ORDER BY grade"
    ).fetchall()
    grades = [row[0] for row in rows]
    xs = list(range(len(rows)))
    bad_rate = [row[1] for row in rows]
    returns = [row[2] for row in rows]

    fig, (ax_rate, ax_return) = new_figure(
        2,
        "Riskier grades default far more, yet every grade made money",
        "36-month loans issued 2013 to 2015, by LendingClub grade. Return is profit over the life of\n"
        "the loan divided by the amount funded.",
        height=6.3,
        bottom=0.10,
    )
    for ax, label, top, ticks in (
        (ax_rate, "Bad rate", 50, [0, 10, 20, 30, 40, 50]),
        (ax_return, "Return on amount funded", 12, [0, 3, 6, 9, 12]),
    ):
        style_panel(ax, label, percent=True)
        ax.set_xlim(-0.6, len(xs) - 0.4)
        ax.set_ylim(0, top)
        ax.set_yticks(ticks)
    ax_return.set_xticks(xs)
    ax_return.set_xticklabels(grades)
    ax_return.set_xlabel("LendingClub grade", fontsize=9)

    rounded_columns(ax_rate, xs, bad_rate)
    rounded_columns(ax_return, xs, returns)
    label_points(ax_rate, xs, bad_rate, [f"{value:.1f}%" for value in bad_rate], dy=4)
    label_points(ax_return, xs, returns, [f"{value:.1f}%" for value in returns], dy=4)
    return save(fig, folder / "risk_and_return_by_grade.png")


def draw_all(con: duckdb.DuckDBPyConnection, folder: Path) -> list[Path]:
    return [chart_quarterly(con, folder), chart_maturity(con, folder), chart_grade(con, folder)]
