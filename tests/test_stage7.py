"""Checks on the Stage 7 outputs. Run `python src/run_stage7.py` first, then `pytest`.

The dashboard's sliders reprice the policy from the exported fact table. These
tests do the same arithmetic in SQL, reading the exported CSV files and not
the database, and require it to reproduce the Stage 6 results.

Power BI itself cannot be run here, so the DAX measures are checked two ways:
every table, column and measure they name must exist, and their starting
slider positions must equal the Stage 6 cut-off and cost of funds.
"""

import json
import re
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
DASHBOARD_DIR = ROOT / "reports" / "dashboard"
MEASURES_PATH = ROOT / "dashboard" / "measures.dax"
THEME_PATH = ROOT / "dashboard" / "theme.json"

TRAIN_LOANS, TEST_LOANS = 262_992, 283_026
EXPORTS = {
    "fact_loans": "dash_fact_loans",
    "dim_score": "dash_dim_score",
    "dim_quarter": "dash_dim_quarter",
    "rankings": "dash_rankings",
    "benchmarks": "dash_benchmarks",
    "scorecard_points": "dash_scorecard",
    "expected_values": "dash_expected",
}
# Tables made inside Power BI (Part A of measures.dax) and the one column each has.
POWER_BI_TABLES = {"Cutoff": {"Cutoff"}, "Funding": {"Funding"}, "Cutoff axis": {"Value"}}
# Measures Power BI creates by itself with the two parameters.
PARAMETER_MEASURES = {"Cutoff Value", "Funding Value"}


def csv(name: str) -> str:
    """A FROM clause that reads one exported file."""
    return f"read_csv('{(DASHBOARD_DIR / (name + '.csv')).as_posix()}', header = true)"


@pytest.fixture(scope="module")
def con():
    if not DB_PATH.is_file():
        pytest.skip("Database not found. Run the stages first.")
    connection = duckdb.connect(str(DB_PATH), read_only=True)
    tables = {row[0] for row in connection.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if "dash_fact_loans" not in tables or not (DASHBOARD_DIR / "fact_loans.csv").is_file():
        pytest.skip("Stage 7 outputs not found. Run `python src/run_stage7.py` first.")
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def assumptions(con):
    return dict(con.execute("SELECT name, value FROM policy_assumptions").fetchall())


@pytest.fixture(scope="module")
def dax():
    """measures.dax with its comments removed."""
    text = MEASURES_PATH.read_text(encoding="utf-8")
    return "\n".join(line.split("//")[0] for line in text.splitlines())


# ---- the exported star schema

def test_exports_match_the_database(con):
    for file_name, table in EXPORTS.items():
        assert (DASHBOARD_DIR / f"{file_name}.csv").is_file(), f"{file_name}.csv is missing"
        in_file = con.execute(f"SELECT count(*) FROM {csv(file_name)}").fetchall()[0][0]
        assert in_file == con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]


def test_fact_table_ties_to_stage6(con):
    """Same loans, same money, in each period. Dollars are rounded to cents per row, so allow $1."""
    stage6 = {
        row[0]: row[1:] for row in con.execute(
            "SELECT sample, count(*), sum(is_bad), sum(funded_amnt), sum(profit), sum(money_years) "
            "FROM policy_loans GROUP BY sample"
        ).fetchall()
    }
    fact = {
        row[0]: row[1:] for row in con.execute(
            f"SELECT q.sample, sum(f.loans), sum(f.loans) FILTER (WHERE f.outcome = 'Bad'), sum(f.amount_lent), "
            f"sum(f.profit), sum(f.money_years) "
            f"FROM {csv('fact_loans')} f JOIN {csv('dim_quarter')} q USING (issue_quarter) GROUP BY q.sample"
        ).fetchall()
    }
    assert fact["train"][0] == TRAIN_LOANS and fact["test"][0] == TEST_LOANS
    for sample in ("train", "test"):
        assert fact[sample][:2] == stage6[sample][:2]
        for exported, original in zip(fact[sample][2:], stage6[sample][2:]):
            assert exported == pytest.approx(original, abs=1.0)


def test_fact_table_has_one_row_per_combination(con):
    rows, combinations = con.execute(
        f"SELECT count(*), count(DISTINCT (issue_quarter, grade, score, outcome)) FROM {csv('fact_loans')}"
    ).fetchone()
    assert rows == combinations
    outcomes = {row[0] for row in con.execute(f"SELECT DISTINCT outcome FROM {csv('fact_loans')}").fetchall()}
    assert outcomes == {"Good", "Bad"}


def test_dimensions_cover_the_fact_table(con):
    orphans = con.execute(
        f"SELECT count(*) FROM {csv('fact_loans')} f "
        f"LEFT JOIN {csv('dim_score')} s USING (score) LEFT JOIN {csv('dim_quarter')} q USING (issue_quarter) "
        f"WHERE s.score IS NULL OR q.issue_quarter IS NULL"
    ).fetchone()[0]
    assert orphans == 0
    # One row per key, or the relationships in Power BI would be many-to-many.
    scores, distinct_scores, low, high = con.execute(
        f"SELECT count(*), count(DISTINCT score), min(score), max(score) FROM {csv('dim_score')}"
    ).fetchone()
    assert scores == distinct_scores == high - low + 1      # no gaps for the slider
    quarters = con.execute(
        f"SELECT issue_quarter, period FROM {csv('dim_quarter')} ORDER BY issue_quarter"
    ).fetchall()
    assert len(quarters) == len({q for q, _period in quarters}) == 12
    assert all((period == "Test: 2015") == quarter.startswith("2015") for quarter, period in quarters)


def test_score_dimension_matches_stage6(con, assumptions):
    wrong = con.execute(
        f"SELECT count(*) FROM {csv('dim_score')} "
        f"WHERE (decision_profit_only = 'Approved') <> (score >= ?) "
        f"   OR (decision_with_funding = 'Approved') <> (score >= ?)",
        [assumptions["cutoff_profit_only"], assumptions["cutoff_with_funding"]],
    ).fetchone()[0]
    assert wrong == 0
    # The bands are the Stage 6 bands: same labels, same loans in each.
    mismatched = con.execute(
        f"WITH exported AS ("
        f"  SELECT q.sample, s.score_band, s.score_band_order, sum(f.loans) AS loans "
        f"  FROM {csv('fact_loans')} f JOIN {csv('dim_score')} s USING (score) "
        f"  JOIN {csv('dim_quarter')} q USING (issue_quarter) GROUP BY ALL) "
        f"SELECT count(*) FROM policy_score_bands b FULL JOIN exported e "
        f"  ON e.sample = b.sample AND e.score_band = b.score_band "
        f"WHERE e.loans IS DISTINCT FROM b.loans OR e.score_band_order IS DISTINCT FROM b.band + 4"
    ).fetchone()[0]
    assert mismatched == 0


# ---- the slider arithmetic, done the way the DAX measures do it

def reprice(con, period: str, cutoff: float, cost_pct: float):
    """Declined loans, net profit, net profit with the cut-off: in dollars, from the exported files."""
    return con.execute(
        f"SELECT sum(f.loans) FILTER (WHERE f.score < $cutoff), "
        f"       sum(f.profit - $cost / 100 * f.money_years), "
        f"       sum(f.profit - $cost / 100 * f.money_years) FILTER (WHERE f.score >= $cutoff) "
        f"FROM {csv('fact_loans')} f JOIN {csv('dim_quarter')} q USING (issue_quarter) "
        f"WHERE q.sample = $sample",
        {"cutoff": cutoff, "cost": cost_pct, "sample": period},
    ).fetchone()


def test_sliders_reproduce_every_stage6_result(con):
    """The champion's policy at every cost of funds Stage 6 priced, on both samples."""
    rows = con.execute(
        "SELECT cost_of_funds_pct, sample, cutoff, loans_declined, net_profit_approve_all_musd, "
        "net_profit_policy_musd, gain_musd FROM policy_results WHERE ranker = 'Champion'"
    ).fetchall()
    assert len(rows) >= 14
    for cost, sample, cutoff, declined, net_all, net_policy, gain in rows:
        got_declined, got_net, got_net_policy = reprice(con, sample, cutoff, cost)
        assert got_declined == declined
        assert got_net / 1e6 == pytest.approx(net_all, abs=0.006)
        assert got_net_policy / 1e6 == pytest.approx(net_policy, abs=0.006)
        assert (got_net_policy - got_net) / 1e6 == pytest.approx(gain, abs=0.006)


def test_check_values_agree_with_the_stage6_sweep(con, assumptions):
    """expected_values.csv is what the builder compares the cards with, so it has to be right."""
    rows = con.execute(
        f"SELECT period, cutoff, cost_of_funds_pct, declined_loans, net_profit_musd, net_profit_approved_musd, "
        f"gain_from_cutoff_musd, profit_musd, funding_cost_musd FROM {csv('expected_values')}"
    ).fetchall()
    settings = {(period, cutoff, cost) for period, cutoff, cost, *_rest in rows}
    for period in ("Test: 2015", "Training: 2013-2014"):
        assert (period, assumptions["cutoff_profit_only"], 0.0) in settings
        assert (period, assumptions["cutoff_with_funding"], assumptions["cost_of_funds_pct"]) in settings
    assert len(rows) == len(settings) == 6
    for period, cutoff, cost, declined, net, net_approved, gain, profit, funding in rows:
        sample = "test" if period == "Test: 2015" else "train"
        sweep = con.execute(
            "SELECT loans_declined, net_profit_approve_all_musd, net_profit_musd, gain_musd FROM policy_sweep "
            "WHERE ranker = 'Champion' AND sample = ? AND cutoff = ? AND cost_of_funds_pct = ?",
            [sample, cutoff, cost],
        ).fetchone()
        assert sweep is not None, f"Stage 6 did not price cut-off {cutoff} at {cost}%"
        assert declined == sweep[0]
        assert net == pytest.approx(sweep[1], abs=0.011)
        assert net_approved == pytest.approx(sweep[2], abs=0.011)
        assert gain == pytest.approx(sweep[3], abs=0.011)
        assert net == pytest.approx(profit - funding, abs=0.011)


def test_predicted_bad_rate_ties_to_stage5(con):
    exported = dict(con.execute(
        f"SELECT q.sample, round(100 * sum(f.predicted_bad) / sum(f.loans), 2) "
        f"FROM {csv('fact_loans')} f JOIN {csv('dim_quarter')} q USING (issue_quarter) GROUP BY q.sample"
    ).fetchall())
    stage5 = dict(con.execute(
        "SELECT sample, predicted_bad_rate_pct FROM champion_validation WHERE ranker = 'Champion'"
    ).fetchall())
    for sample in ("train", "test"):
        assert exported[sample] == pytest.approx(stage5[sample], abs=0.011)


# ---- the reference tables

def test_reference_tables(con):
    rankings = con.execute(f"SELECT period, ranker, gini FROM {csv('rankings')}").fetchall()
    stage5 = {
        (("Test: 2015" if sample == "test" else "Training: 2013-2014"), ranker): gini
        for sample, ranker, gini in con.execute("SELECT sample, ranker, gini FROM champion_validation").fetchall()
    }
    assert len(rankings) == len(stage5) == 8
    assert all(stage5[(period, ranker)] == pytest.approx(gini, abs=1e-9) for period, ranker, gini in rankings)

    benchmarks = con.execute(
        f"SELECT analysis, period, ranker, gain_musd FROM {csv('benchmarks')}"
    ).fetchall()
    assert len(benchmarks) == len(set(row[:3] for row in benchmarks)) == 12
    assert {row[0] for row in benchmarks} == {"Profit only", "With cost of funds"}

    # The points table: one base row, and each input's stated maximum is its highest band.
    base_rows, inputs, wrong_maximum = con.execute(
        f"WITH t AS (SELECT * FROM {csv('scorecard_points')}) "
        f"SELECT (SELECT count(*) FROM t WHERE input = '(base points)'), "
        f"       (SELECT count(DISTINCT input) FROM t WHERE input <> '(base points)'), "
        f"       (SELECT count(*) FROM (SELECT input, max(points) AS top, max(max_points) AS stated FROM t "
        f"                              WHERE input <> '(base points)' GROUP BY input) WHERE abs(top - stated) > 0.05)"
    ).fetchone()
    assert base_rows == 1
    assert inputs == con.execute("SELECT count(*) FROM champion_inputs").fetchone()[0]
    assert wrong_maximum == 0


# ---- the Power BI files

def test_measures_only_name_things_that_exist(con, dax):
    """A renamed column or a mistyped measure would only show up inside Power BI. Catch it here."""
    columns = {
        name: {row[0] for row in con.execute(f"DESCRIBE SELECT * FROM {csv(name)}").fetchall()}
        for name in EXPORTS if name != "expected_values"
    }
    columns.update(POWER_BI_TABLES)
    defined = set(re.findall(r"MEASURE\s+Metrics\[([^\]]+)\]", dax))
    assert len(defined) == len(re.findall(r"MEASURE\s+Metrics\[", dax)), "a measure is defined twice"
    assert len(defined) >= 20
    assert not (defined & PARAMETER_MEASURES), "a parameter's own measure must not be defined a second time"
    known = defined | PARAMETER_MEASURES

    qualified = re.findall(r"(?:'([^']+)'|\b([A-Za-z_][A-Za-z_0-9]*))\[([^\]]+)\]", dax)
    for quoted, bare, column in qualified:
        table = quoted or bare
        if table == "Metrics":
            assert column in defined
            continue
        assert table in columns, f"measures.dax names a table that is not loaded: {table}"
        assert column in columns[table], f"measures.dax names a missing column: {table}[{column}]"

    unqualified = re.findall(r"(?<![A-Za-z0-9_'\]])\[([^\]]+)\]", dax)
    assert unqualified, "expected measure references"
    for name in unqualified:
        assert name in known, f"measures.dax uses a measure it never defines: [{name}]"
    assert PARAMETER_MEASURES <= set(unqualified)       # both sliders are actually used

    # A measure and a column in the same table cannot share a name in Power BI.
    for table in POWER_BI_TABLES:
        assert not (defined & POWER_BI_TABLES[table])


def test_sliders_start_at_the_stage6_policy(assumptions):
    """The two parameters are specified in Part A. Their defaults are where the sliders start."""
    text = MEASURES_PATH.read_text(encoding="utf-8")
    spec = {}
    for name in ("Cutoff", "Funding"):
        found = re.search(
            rf"Parameter: {name}\s+Data type: [A-Za-z ]+?\s+Minimum ([0-9.]+)\s+Maximum ([0-9.]+)"
            rf"\s+Increment ([0-9.]+)\s+Default ([0-9.]+)", text)
        assert found, f"Part A of measures.dax no longer specifies the {name} parameter"
        spec[name] = tuple(float(value) for value in found.groups())
    low, high, _step, default = spec["Cutoff"]
    assert default == assumptions["cutoff_with_funding"], \
        "Stage 6 chose a different cut-off: update the default in dashboard/measures.dax"
    assert low <= assumptions["cutoff_profit_only"] <= assumptions["cutoff_with_funding"] <= high
    low, high, step, default = spec["Funding"]
    assert default == assumptions["cost_of_funds_pct"], \
        "Stage 6 used a different cost of funds: update the default in dashboard/measures.dax"
    assert low <= default <= high
    assert ((default - low) / step).is_integer()        # the slider can land exactly on it
    # A "Single value" slider only exists for a parameter, so the file must not fall back to plain tables.
    assert not re.search(r"^//\s+(Cutoff|Funding) = GENERATESERIES", text, flags=re.MULTILINE)


def test_theme_is_valid():
    theme = json.loads(THEME_PATH.read_text(encoding="utf-8"))
    assert theme["name"]
    colours = theme["dataColors"] + [theme[key] for key in ("background", "foreground", "tableAccent")]
    assert all(re.fullmatch(r"#[0-9A-Fa-f]{6}", colour) for colour in colours)
    assert theme["dataColors"][0].upper() == "#257DE0"      # the project's single blue
