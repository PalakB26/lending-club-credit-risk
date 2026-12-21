"""Charts for the README, drawn from the Stage 6 tables. Same house style as Stage 3."""

from pathlib import Path

import duckdb
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from matplotlib.transforms import IdentityTransform

from stage3_charts import DPI, GRID, SERIES, SURFACE, TEXT, TEXT_SECONDARY, new_figure, save, style_panel

SECOND_SERIES = "#f47230"   # second slot of the palette: the simple scorecard
NEUTRAL = "#b8b8b8"         # grey: declined loans, LendingClub's grading, alternative assumptions


def dollars(value: float, decimals: int = 0) -> str:
    """-3.4 -> '-$3.4'."""
    return f"{'-' if value < 0 else ''}${abs(value):.{decimals}f}"


def signed_columns(ax, xs, heights, colors, max_width_pt: float = 18.0, radius_pt: float = 3.0) -> None:
    """Columns that can point up or down, rounded at the data end and square at zero.

    Drawn in pixel coordinates so the corner radius is the same on every column.
    Axis limits must be set before calling this.
    """
    fig = ax.figure
    fig.canvas.draw()
    to_px = fig.dpi / 72.0
    slot_px = abs(ax.transData.transform((1, 0))[0] - ax.transData.transform((0, 0))[0])
    width = min(max_width_pt * to_px, slot_px * 0.62)
    for x, height, color in zip(xs, heights, colors):
        if not height:
            continue
        cx, base = ax.transData.transform((x, 0))
        _, end = ax.transData.transform((x, height))
        direction = 1 if end > base else -1
        left, right = cx - width / 2, cx + width / 2
        r = min(radius_pt * to_px, width / 2, abs(end - base) / 2)
        path = MplPath(
            [
                (left, base), (left, end - direction * r), (left, end), (left + r, end),
                (right - r, end), (right, end), (right, end - direction * r), (right, base), (left, base),
            ],
            [
                MplPath.MOVETO, MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3,
                MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3, MplPath.LINETO, MplPath.CLOSEPOLY,
            ],
        )
        fig.add_artist(PathPatch(path, transform=IdentityTransform(), facecolor=color, edgecolor="none"))


def assumptions(con: duckdb.DuckDBPyConnection) -> tuple[float, int, int]:
    """Cost of funds, the profit-only cut-off and the with-cost-of-funds cut-off."""
    values = dict(con.execute("SELECT name, value FROM policy_assumptions").fetchall())
    return values["cost_of_funds_pct"], int(values["cutoff_profit_only"]), int(values["cutoff_with_funding"])


def band_chart(con: duckdb.DuckDBPyConnection, path: Path, measure: str, title, subtitle,
               show_decision: bool) -> Path:
    """Money per $100 lent by champion score band, training above test.

    title and subtitle are functions of the bands, so the words follow the data.
    """
    _cost, _cutoff_profit, cutoff = assumptions(con)
    bands = {}
    for sample in ("train", "test"):
        bands[sample] = con.execute(
            f"SELECT band, decision_with_funding, {measure} FROM policy_score_bands WHERE sample = ? ORDER BY band",
            [sample],
        ).fetchall()
    first_band = bands["train"][0][0]

    fig, axes = new_figure(2, title(bands), subtitle(bands), height=6.8, bottom=0.17 if show_decision else 0.11)
    low = min(value for rows in bands.values() for _b, _d, value in rows)
    high = max(value for rows in bands.values() for _b, _d, value in rows)
    drawn = []
    for ax, sample, name in zip(axes, ("train", "test"),
                                ("Training: loans issued 2013-2014", "Test: loans issued 2015")):
        rows = bands[sample]
        xs = [band - first_band for band, _decision, _value in rows]
        heights = [value for _band, _decision, value in rows]
        colors = [NEUTRAL if show_decision and decision == "Declined" else SERIES for _band, decision, _value in rows]
        style_panel(ax, name)
        ax.yaxis.set_major_formatter(lambda value, _position: dollars(value))
        ax.set_xlim(-0.6, len(rows) - 0.4)
        ax.set_ylim(2 * (low // 2) - 2, 2 * (high // 2) + 4)
        ax.axhline(0, color=TEXT_SECONDARY, linewidth=0.9)
        ax.spines["bottom"].set_visible(False)
        if show_decision:
            # The cut-off sits between the last declined band and the first approved one.
            ax.axvline(-first_band - 0.5, color=TEXT_SECONDARY, linewidth=1.1, linestyle=(0, (6, 4)))
        drawn.append((ax, xs, heights, colors))

    labels = [f"Below\n{cutoff - 10}" if band == first_band else str(cutoff + 5 * band)
              for band, _decision, _value in bands["train"]]
    labels[-1] += "+"
    axes[-1].set_xticks(range(len(labels)))
    axes[-1].set_xticklabels(labels)
    axes[-1].set_xlabel("Champion score, in 5-point bands labelled by their lowest score", fontsize=9)
    if show_decision:
        axes[0].annotate(f"Cut-off {cutoff}", (-first_band - 0.5, 1), xycoords=("data", "axes fraction"),
                         xytext=(6, -2), textcoords="offset points", ha="left", va="top",
                         fontsize=8.5, color=TEXT_SECONDARY)
        fig.legend(
            handles=[
                Line2D([], [], marker="s", linestyle="", markersize=8, color=SERIES, label="Approved by the cut-off"),
                Line2D([], [], marker="s", linestyle="", markersize=8, color=NEUTRAL, label="Declined"),
            ],
            loc="lower left", bbox_to_anchor=(0.08, 0.025), ncol=2, frameon=False, fontsize=9,
            labelcolor=TEXT, handletextpad=0.3, columnspacing=1.5, borderaxespad=0,
        )

    for ax, xs, heights, colors in drawn:
        signed_columns(ax, xs, heights, colors)
        # Label the bands that lost money, the lowest band, and the best band for scale.
        best = max(heights)
        for x, height in zip(xs, heights):
            if height < 0 or height == best or x == 0:
                ax.annotate(dollars(height, 1), (x, height), xytext=(0, 4 if height > 0 else -4),
                            textcoords="offset points", ha="center", va="bottom" if height > 0 else "top",
                            fontsize=8.5, color=TEXT)
    return save(fig, path)


def chart_profit_bands(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    """Analysis 1, profit only."""
    _cost, cutoff, _cutoff_funding = assumptions(con)
    declined_pct = con.execute(
        "SELECT 100 - approval_rate_pct FROM policy_results "
        "WHERE analysis = 'Profit only' AND ranker = 'Champion' AND sample = 'train'"
    ).fetchone()[0]

    def title(bands):
        losing = sum(value < 0 for _b, _d, value in bands["train"])
        return ("Before funding costs, every score band made money on 2013-2014 loans" if losing == 0
                else f"Before funding costs, {losing} score bands lost money on 2013-2014 loans")

    def subtitle(bands):
        losing = sum(value < 0 for _b, _d, value in bands["test"])
        in_2015 = ("In 2015 every band made money too." if losing == 0
                   else f"In 2015 the {losing} lowest bands lost money." if losing > 1
                   else "In 2015 the lowest band lost money.")
        return ("Profit per $100 lent, by champion score: payments received, minus the amount lent and collection\n"
                f"fees. The best cut-off, {cutoff}, declines {declined_pct:.1f}% of training loans. {in_2015}")

    return band_chart(con, folder / "profit_by_score.png", "profit_per_100", title, subtitle, show_decision=False)


def chart_net_profit_bands(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    """Analysis 2, with a cost of funds."""
    cost, _cutoff_profit, cutoff = assumptions(con)

    def title(_bands):
        return f"With a {cost:g}% cost of funds, 2013-2014 loans below a score of {cutoff} lost money"

    def subtitle(bands):
        # The lowest score from which every 2015 band made money after funding costs.
        losing = [band for band, _decision, value in bands["test"] if value < 0]
        break_even = cutoff + 5 * (max(losing) + 1) if losing else None
        moved = ("The same line held in 2015." if break_even is None or break_even <= cutoff
                 else f"In 2015, loans needed a score of about {break_even} to break even.")
        return ("Net profit per $100 lent, by champion score: payments received, minus the amount lent, collection\n"
                f"fees and the cost of funds. {moved}")

    return band_chart(con, folder / "net_profit_by_score.png", "net_profit_per_100", title, subtitle,
                      show_decision=True)


def chart_policy_value(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    cost, _cutoff_profit, _cutoff = assumptions(con)
    rankers = [("Champion", SERIES), ("Simple scorecard", SECOND_SERIES), ("LendingClub sub-grade", NEUTRAL)]
    results = {
        row[0]: row[1:] for row in con.execute(
            "SELECT ranker, 100 - approval_rate_pct, net_profit_policy_musd, gain_musd, "
            "100 - best_approval_rate_pct, net_profit_approve_all_musd + best_gain_musd, best_gain_musd, "
            "net_profit_approve_all_musd "
            "FROM policy_results WHERE analysis = 'With cost of funds' AND sample = 'test'"
        ).fetchall()
    }
    declined, net, gain, best_declined, best_net, best_gain, approve_all = results["Champion"]
    grade_gain = results["LendingClub sub-grade"][2]
    max_declined = 40.0

    fig, ax = plt.subplots(
        figsize=(9, 5.6), dpi=DPI,
        gridspec_kw={"left": 0.08, "right": 0.95, "top": 0.75, "bottom": 0.21},
    )
    fig.text(0.08, 0.96, f"The champion's cut-off added ${gain:.1f}M on 2015 loans at a {cost:g}% cost of funds",
             fontsize=13, fontweight="bold", color=TEXT, va="top")
    fig.text(0.08, 0.905,
             "Net profit on loans issued in 2015 as more are declined. Filled points are the cut-offs chosen on\n"
             f"2013-2014 loans. A cut-off by LendingClub's sub-grade added ${grade_gain:.2f}M.",
             fontsize=9.5, color=TEXT_SECONDARY, va="top", linespacing=1.35)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_linewidth(0.75)
    ax.grid(axis="y", color=GRID, linewidth=0.75)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, labelsize=9)

    lowest = approve_all
    for name, color in reversed(rankers):  # champion drawn last, on top
        points = con.execute(
            "SELECT 100 - approval_rate_pct AS declined, net_profit_musd FROM policy_sweep "
            "WHERE sample = 'test' AND ranker = ? AND cost_of_funds_pct = ? AND approval_rate_pct >= ? "
            "ORDER BY declined",
            [name, cost, 100 - max_declined],
        ).fetchall()
        ax.plot([p[0] for p in points], [p[1] for p in points], color=color, linewidth=2,
                solid_capstyle="round", solid_joinstyle="round")
        lowest = min(lowest, *(p[1] for p in points))
        ax.plot([results[name][0]], [results[name][1]], marker="o", markersize=8, color=color,
                markeredgecolor=SURFACE, markeredgewidth=2, linestyle="")
    ax.plot([best_declined], [best_net], marker="o", markersize=8, markerfacecolor=SURFACE,
            markeredgecolor=SERIES, markeredgewidth=2, linestyle="")

    ax.set_xlim(-1.5, max_declined)
    ax.set_ylim(5 * (lowest // 5), 5 * (best_net // 5) + 10)
    ax.xaxis.set_major_formatter(lambda value, _position: f"{value:g}%")
    ax.yaxis.set_major_formatter(lambda value, _position: f"{dollars(value)}M")
    ax.set_xlabel("Share of 2015 loans declined", fontsize=9)

    ax.annotate(f"Chosen on 2013-2014 loans:\ndeclines {declined:.1f}%, adds ${gain:.1f}M", (declined, net),
                xytext=(14, -22), textcoords="offset points", ha="left", va="top", fontsize=9, color=TEXT,
                linespacing=1.3)
    ax.annotate(f"Best cut-off with hindsight:\ndeclines {best_declined:.1f}%, adds ${best_gain:.1f}M",
                (best_declined, best_net), xytext=(0, 12), textcoords="offset points", ha="center", va="bottom",
                fontsize=9, color=TEXT, linespacing=1.3)
    ax.annotate(f"Approve everyone: ${approve_all:.1f}M", (0, approve_all), xytext=(-4, -9),
                textcoords="offset points", ha="left", va="top", fontsize=9, color=TEXT_SECONDARY)
    fig.legend(
        handles=[Line2D([], [], color=color, linewidth=2, label=name) for name, color in rankers],
        loc="lower left", bbox_to_anchor=(0.08, 0.03), ncol=3, frameon=False, fontsize=9,
        labelcolor=TEXT, handletextpad=0.5, columnspacing=1.8, borderaxespad=0,
    )
    return save(fig, folder / "policy_value.png")


def chart_cost_of_funds(con: duckdb.DuckDBPyConnection, folder: Path) -> Path:
    rows = con.execute(
        "SELECT cost_of_funds_pct, analysis <> 'Sensitivity', 100 - approval_rate_pct, gain_musd FROM policy_results "
        "WHERE ranker = 'Champion' AND sample = 'test' ORDER BY cost_of_funds_pct"
    ).fetchall()
    xs = list(range(len(rows)))
    colors = [SERIES if base else NEUTRAL for _cost, base, _declined, _gain in rows]
    declined = [row[2] for row in rows]
    gains = [row[3] for row in rows]
    base_cost = max(cost for cost, base, _d, _g in rows if base)

    fig, (ax_declined, ax_gain) = new_figure(
        2,
        "A cut-off is only worth having once money has a cost",
        "The champion's cut-off is chosen on 2013-2014 loans at each cost of funds, then applied to 2015 loans.\n"
        f"0% is the profit-only analysis; {base_cost:g}% is the cost-of-funds analysis.",
        height=6.4,
        bottom=0.17,
    )
    panels = (
        (ax_declined, "Share of 2015 loans the cut-off declines", declined, [f"{value:.1f}%" for value in declined]),
        (ax_gain, "Net profit the cut-off added on 2015 loans", gains, [f"${value:.1f}M" for value in gains]),
    )
    for ax, label, values, _texts in panels:
        style_panel(ax, label, percent=ax is ax_declined)
        if ax is ax_gain:
            ax.yaxis.set_major_formatter(lambda value, _position: f"{dollars(value)}M")
        ax.set_xlim(-0.6, len(rows) - 0.4)
        ax.set_ylim(0, max(values) * 1.22)
    ax_gain.set_xticks(xs)
    ax_gain.set_xticklabels([f"{cost:g}%" for cost, _b, _d, _g in rows])
    ax_gain.set_xlabel("Assumed cost of funds, a year", fontsize=9)
    fig.legend(
        handles=[
            Line2D([], [], marker="s", linestyle="", markersize=8, color=SERIES, label="The two analyses"),
            Line2D([], [], marker="s", linestyle="", markersize=8, color=NEUTRAL, label="Other costs of funds"),
        ],
        loc="lower left", bbox_to_anchor=(0.08, 0.025), ncol=2, frameon=False, fontsize=9,
        labelcolor=TEXT, handletextpad=0.3, columnspacing=1.5, borderaxespad=0,
    )

    for ax, _label, values, texts in panels:
        signed_columns(ax, xs, values, colors)
        for x, value, text in zip(xs, values, texts):
            ax.annotate(text, (x, max(value, 0)), xytext=(0, 4), textcoords="offset points",
                        ha="center", va="bottom", fontsize=9, color=TEXT)
    return save(fig, folder / "cost_of_funds.png")


def draw_all(con: duckdb.DuckDBPyConnection, folder: Path) -> list[Path]:
    return [chart_profit_bands(con, folder), chart_net_profit_bands(con, folder),
            chart_policy_value(con, folder), chart_cost_of_funds(con, folder)]
