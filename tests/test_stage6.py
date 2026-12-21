"""Checks on the Stage 6 outputs. Run `python src/run_stage6.py` first, then `pytest`.

The stage holds two separate analyses: profit only, and profit less a cost of
funds. Both cut-offs and their dollar values are recomputed here from the
loan-level table with different SQL from the one the stage uses. Results that
depend on the champion's boosted model are checked within a range, as in
Stage 5; everything else is checked exactly.
"""

from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
POLICY_DIR = ROOT / "reports" / "policy"
POLICY_LOANS_PARQUET = ROOT / "Data" / "processed" / "policy_loans.parquet"

TRAIN_LOANS, TEST_LOANS = 262_992, 283_026
COST_OF_FUNDS_PCT = 4.0
ANALYSES = ["Profit only", "With cost of funds"]
RANKERS = ["Champion", "Simple scorecard", "LendingClub sub-grade"]
EXPORTS = ["assumptions", "results", "cutoff_sweep", "decisions", "by_grade", "by_quarter", "score_bands", "stress"]

# Locked on 2026-12-21. None of these depend on the boosted model.
# sample -> $M earned if every loan is approved: profit only, and with a 4% cost of funds
EXPECTED_APPROVE_ALL = {"train": (319.80, 147.50), "test": (230.27, 45.40)}
# (analysis, ranker, sample) -> (cut-off label, loans declined, gain in $M)
EXPECTED_POLICIES = {
    ("Profit only", "Simple scorecard", "train"): ("Score 518 or higher", 11, 0.02),
    ("Profit only", "Simple scorecard", "test"): ("Score 518 or higher", 16, 0.00),
    ("Profit only", "LendingClub sub-grade", "train"): ("G4 or better", 3, 0.00),
    ("Profit only", "LendingClub sub-grade", "test"): ("G4 or better", 6, 0.01),
    ("With cost of funds", "Simple scorecard", "train"): ("Score 538 or higher", 4_042, 1.00),
    ("With cost of funds", "Simple scorecard", "test"): ("Score 538 or higher", 5_183, 3.25),
    ("With cost of funds", "LendingClub sub-grade", "train"): ("G2 or better", 43, 0.01),
    ("With cost of funds", "LendingClub sub-grade", "test"): ("G2 or better", 70, 0.03),
}


@pytest.fixture(scope="module")
def con():
    if not DB_PATH.is_file():
        pytest.skip("Database not found. Run the stages first.")
    connection = duckdb.connect(str(DB_PATH), read_only=True)
    tables = {row[0] for row in connection.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if "policy_results" not in tables:
        pytest.skip("Stage 6 tables not found. Run `python src/run_stage6.py` first.")
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def cost(con):
    return con.execute("SELECT value FROM policy_assumptions WHERE name = 'cost_of_funds_pct'").fetchone()[0]


@pytest.fixture(scope="module")
def cutoffs(con):
    """analysis -> the champion's cut-off in that analysis."""
    values = dict(con.execute("SELECT name, value FROM policy_assumptions").fetchall())
    return {"Profit only": values["cutoff_profit_only"], "With cost of funds": values["cutoff_with_funding"]}


def locked(cost, analysis="With cost of funds"):
    """Locked figures for the second analysis only hold at the cost of funds they were locked at."""
    if analysis == "With cost of funds" and cost != COST_OF_FUNDS_PCT:
        pytest.skip(f"Locked numbers are for a {COST_OF_FUNDS_PCT:g}% cost of funds; this run used {cost:g}%.")


# ---- the loan-level money

def test_every_modelled_loan_is_priced_once(con):
    counts = dict(con.execute("SELECT sample, count(*) FROM policy_loans GROUP BY sample").fetchall())
    assert counts == {"train": TRAIN_LOANS, "test": TEST_LOANS}
    assert con.execute("SELECT count(*) - count(DISTINCT id) FROM policy_loans").fetchone()[0] == 0
    nulls = con.execute(
        "SELECT count(*) FROM policy_loans WHERE profit IS NULL OR money_years IS NULL OR net_profit IS NULL "
        "OR champion_score IS NULL OR decision_profit_only IS NULL OR decision_with_funding IS NULL"
    ).fetchone()[0]
    assert nulls == 0


def test_profit_before_funding_matches_stage3(con):
    """Stage 3 reported profit by issue year from the base table. Same loans, same total."""
    stage6 = dict(con.execute(
        "SELECT sample, sum(profit) / 1e6 FROM policy_loans GROUP BY sample"
    ).fetchall())
    stage3 = dict(con.execute(
        "SELECT sample, sum(profit_musd) FROM explore_money_by_year WHERE sample IN ('train', 'test') GROUP BY sample"
    ).fetchall())
    for sample in ("train", "test"):
        assert stage6[sample] == pytest.approx(stage3[sample], abs=0.02)


def test_money_years_are_plausible(con):
    """A 36-month loan ties up between nothing and its full amount for three years.

    Paid on schedule, it ties up about 1.6 dollar-years per dollar; with early
    repayments and defaults the average is lower.
    """
    low, high, average = con.execute(
        "SELECT min(money_years / funded_amnt), max(money_years / funded_amnt), "
        "sum(money_years) / sum(funded_amnt) FROM policy_loans"
    ).fetchone()
    assert low >= 0
    assert high <= 3 + 1e-9
    assert 1.2 < average < 1.4


def test_net_profit_is_profit_less_funding_cost(con, cost):
    worst = con.execute(
        "SELECT max(abs(funding_cost - ? / 100 * money_years)), max(abs(net_profit - (profit - funding_cost))) "
        "FROM policy_loans",
        [cost],
    ).fetchone()
    assert worst[0] < 1e-6
    assert worst[1] < 1e-6


@pytest.mark.parametrize("analysis, column", [
    ("Profit only", "decision_profit_only"),
    ("With cost of funds", "decision_with_funding"),
])
def test_decision_follows_the_cutoff(con, cutoffs, analysis, column):
    wrong = con.execute(
        f"SELECT count(*) FROM policy_loans "
        f"WHERE ({column} = 'Approved') <> (champion_score >= ?) OR {column} NOT IN ('Approved', 'Declined')",
        [cutoffs[analysis]],
    ).fetchone()[0]
    assert wrong == 0


def test_the_two_analyses_are_kept_apart(con, cost, cutoffs):
    """Profit only is the 0% row and carries no funding cost anywhere; the other uses the assumed rate."""
    rates = dict(con.execute(
        "SELECT analysis, cost_of_funds_pct FROM policy_results WHERE analysis <> 'Sensitivity' GROUP BY ALL"
    ).fetchall())
    assert rates == {"Profit only": 0.0, "With cost of funds": cost}
    assert cost > 0
    funding = dict(con.execute(
        "SELECT analysis, sum(funding_cost_musd) FROM policy_decisions GROUP BY analysis"
    ).fetchall())
    assert funding["Profit only"] == 0
    assert funding["With cost of funds"] > 0
    # A cost of funds can only make weak loans look worse, so its cut-off is never the lower one.
    assert cutoffs["With cost of funds"] >= cutoffs["Profit only"]


# ---- the sweep

def test_lowest_cutoff_approves_everyone(con):
    rows = con.execute(
        "SELECT approval_rate_pct, gain_musd, loans_declined FROM policy_sweep "
        "QUALIFY cutoff = min(cutoff) OVER (PARTITION BY cost_of_funds_pct, ranker, sample)"
    ).fetchall()
    assert len(rows) == 3 * 2 * con.execute("SELECT count(DISTINCT cost_of_funds_pct) FROM policy_sweep").fetchone()[0]
    assert all(row == (100.0, 0.0, 0) for row in rows)


def test_raising_the_cutoff_never_approves_more(con):
    backwards = con.execute(
        "SELECT count(*) FROM ("
        "  SELECT loans_approved, lag(loans_approved) OVER (PARTITION BY cost_of_funds_pct, ranker, sample "
        "                                                  ORDER BY cutoff) AS at_lower_cutoff FROM policy_sweep"
        ") WHERE loans_approved > at_lower_cutoff"
    ).fetchone()[0]
    assert backwards == 0


def test_all_rankings_start_from_the_same_book(con):
    """Approving everyone is the same policy whichever ranking is used."""
    spread = con.execute(
        "SELECT max(n) FROM (SELECT count(DISTINCT net_profit_approve_all_musd) AS n FROM policy_sweep "
        "GROUP BY cost_of_funds_pct, sample)"
    ).fetchone()[0]
    assert spread == 1


def test_approve_all_is_locked(con):
    for sample, (profit_only, with_funding) in EXPECTED_APPROVE_ALL.items():
        values = dict(con.execute(
            "SELECT DISTINCT cost_of_funds_pct, net_profit_approve_all_musd FROM policy_sweep WHERE sample = ?",
            [sample],
        ).fetchall())
        assert values[0.0] == pytest.approx(profit_only, abs=0.005)
        assert values[COST_OF_FUNDS_PCT] == pytest.approx(with_funding, abs=0.005)


# ---- the chosen cut-offs

@pytest.mark.parametrize("analysis, money", [("Profit only", "profit"), ("With cost of funds", "net_profit")])
def test_champion_cutoff_recomputed_from_the_loans(con, cutoffs, analysis, money):
    """Recompute the best training cut-off with a join instead of a running sum."""
    best = con.execute(
        "WITH candidates AS (SELECT DISTINCT CAST(floor(champion_score) AS INTEGER) AS c FROM policy_loans) "
        "SELECT c FROM candidates JOIN policy_loans l ON l.sample = 'train' AND l.champion_score >= c "
        f"GROUP BY c ORDER BY sum(l.{money}) DESC, c LIMIT 1"
    ).fetchone()[0]
    assert best == cutoffs[analysis]


def test_cutoff_is_chosen_on_training_loans_only(con):
    """On training the chosen cut-off is the best one; the same cut-off is then used on test."""
    rows = con.execute(
        "SELECT cost_of_funds_pct, ranker, sample, cutoff, best_cutoff, gain_musd, best_gain_musd, gain_captured_pct "
        "FROM policy_results"
    ).fetchall()
    chosen = {}
    for rate, ranker, sample, cut, best_cut, gain, best_gain, captured in rows:
        chosen.setdefault((rate, ranker), set()).add(cut)
        assert best_gain >= gain
        if sample == "train":
            assert cut == best_cut
            assert gain >= 0
            assert captured in (None, 100.0)
    assert all(len(cuts) == 1 for cuts in chosen.values())
    assert len(rows) == len(chosen) * 2


def test_results_agree_with_the_sweep(con):
    mismatches = con.execute(
        "SELECT count(*) FROM policy_results r JOIN policy_sweep s USING (cost_of_funds_pct, ranker, sample, cutoff) "
        "WHERE r.loans_declined <> s.loans_declined OR abs(r.gain_musd - s.gain_musd) > 0.006"
    ).fetchone()[0]
    joined = con.execute(
        "SELECT count(*) FROM policy_results r JOIN policy_sweep s USING (cost_of_funds_pct, ranker, sample, cutoff)"
    ).fetchone()[0]
    assert joined == con.execute("SELECT count(*) FROM policy_results").fetchone()[0]
    assert mismatches == 0


@pytest.mark.parametrize("analysis", ANALYSES)
def test_policies_without_boosting_are_locked(con, cost, analysis):
    locked(cost, analysis)
    rows = {
        (ranker, sample): (label, declined, gain) for ranker, sample, label, declined, gain in con.execute(
            "SELECT ranker, sample, cutoff_label, loans_declined, gain_musd FROM policy_results WHERE analysis = ?",
            [analysis],
        ).fetchall()
    }
    expected = {key[1:]: value for key, value in EXPECTED_POLICIES.items() if key[0] == analysis}
    assert len(expected) == 4
    for key, (label, declined, gain) in expected.items():
        assert rows[key][0] == label
        assert rows[key][1] == declined
        assert rows[key][2] == pytest.approx(gain, abs=0.005)


def test_profit_only_leaves_almost_nothing_to_decline(con, cutoffs):
    """Analysis 1's finding: on profit alone, nearly every loan paid its way, whichever ranking is used."""
    rows = con.execute(
        "SELECT ranker, sample, approval_rate_pct, gain_musd, best_gain_musd FROM policy_results "
        "WHERE analysis = 'Profit only'"
    ).fetchall()
    assert len(rows) == 6
    for _ranker, sample, approval, gain, best_gain in rows:
        assert approval > 99.0
        assert gain < 1.0
        if sample == "test":
            assert best_gain < 3.0      # even with hindsight there was little to gain in 2015
    assert 505 <= cutoffs["Profit only"] <= 530


def test_champion_policy_with_funding_within_a_range(con, cost, cutoffs):
    locked(cost)
    cutoff = cutoffs["With cost of funds"]
    results = {
        (ranker, sample): (declined, bad_declined, bad_approved, gain, best_gain)
        for ranker, sample, declined, bad_declined, bad_approved, gain, best_gain in con.execute(
            "SELECT ranker, sample, loans_declined, bad_rate_declined_pct, bad_rate_approved_pct, gain_musd, "
            "best_gain_musd FROM policy_results WHERE analysis = 'With cost of funds'"
        ).fetchall()
    }
    declined, bad_declined, bad_approved, gain, best_gain = results[("Champion", "test")]
    assert 530 <= cutoff <= 545
    assert 0.02 * TEST_LOANS < declined < 0.07 * TEST_LOANS
    assert bad_declined > 2 * bad_approved          # the declined loans really are the risky ones
    assert 4.0 < gain < 10.0
    assert gain < best_gain                         # 2015 needed a higher line than 2013-2014 did
    # The champion's cut-off is worth more than the simple scorecard's, and grade's is worth least.
    assert gain > results[("Simple scorecard", "test")][3] > results[("LendingClub sub-grade", "test")][3]
    assert results[("Champion", "train")][3] > results[("Simple scorecard", "train")][3]


def test_a_dearer_cost_of_funds_never_lowers_the_cutoff(con):
    for ranker in RANKERS:
        cuts = [row[0] for row in con.execute(
            "SELECT cutoff FROM policy_results WHERE ranker = ? AND sample = 'train' ORDER BY cost_of_funds_pct",
            [ranker],
        ).fetchall()]
        assert cuts == sorted(cuts)


# ---- the detail tables for the champion's policy, one set per analysis

@pytest.mark.parametrize("analysis", ANALYSES)
def test_decisions_tie_to_the_results(con, analysis):
    for sample, total in (("train", TRAIN_LOANS), ("test", TEST_LOANS)):
        rows = dict(
            (decision, (loans, bad_rate, net)) for decision, loans, bad_rate, net in con.execute(
                "SELECT decision, loans, bad_rate_pct, net_profit_musd FROM policy_decisions "
                "WHERE analysis = ? AND sample = ?",
                [analysis, sample],
            ).fetchall()
        )
        declined, policy_net, gain = con.execute(
            "SELECT loans_declined, net_profit_policy_musd, gain_musd FROM policy_results "
            "WHERE analysis = ? AND ranker = 'Champion' AND sample = ?",
            [analysis, sample],
        ).fetchone()
        assert rows["Approved"][0] + rows["Declined"][0] == total
        assert rows["Declined"][0] == declined
        assert rows["Declined"][1] > rows["Approved"][1]
        assert rows["Approved"][2] == pytest.approx(policy_net, abs=0.011)
        assert -rows["Declined"][2] == pytest.approx(gain, abs=0.011)


@pytest.mark.parametrize("analysis", ANALYSES)
def test_quarters_and_grades_add_up(con, analysis):
    for table in ("policy_by_quarter", "policy_by_grade"):
        for sample, total in (("train", TRAIN_LOANS), ("test", TEST_LOANS)):
            loans, declined = con.execute(
                f"SELECT sum(loans), sum(loans_declined) FROM {table} WHERE analysis = ? AND sample = ?",
                [analysis, sample],
            ).fetchone()
            expected = con.execute(
                "SELECT loans_declined FROM policy_results WHERE analysis = ? AND ranker = 'Champion' AND sample = ?",
                [analysis, sample],
            ).fetchone()[0]
            assert loans == total
            assert declined == expected
    gain_by_quarter, gain = con.execute(
        "SELECT (SELECT sum(gain_musd) FROM policy_by_quarter WHERE analysis = $a AND sample = 'test'), "
        "(SELECT gain_musd FROM policy_results WHERE analysis = $a AND ranker = 'Champion' AND sample = 'test')",
        {"a": analysis},
    ).fetchone()
    assert gain_by_quarter == pytest.approx(gain, abs=0.03)   # four rounded quarters


def test_the_cutoff_paid_in_every_quarter_of_2015(con, cost):
    locked(cost)
    gains = [row[0] for row in con.execute(
        "SELECT gain_musd FROM policy_by_quarter WHERE analysis = 'With cost of funds' AND sample = 'test' "
        "ORDER BY issue_quarter"
    ).fetchall()]
    assert len(gains) == 4
    assert all(gain > 0 for gain in gains)


def test_score_bands(con, cutoffs):
    cutoff = cutoffs["With cost of funds"]
    for sample, total in (("train", TRAIN_LOANS), ("test", TEST_LOANS)):
        rows = con.execute(
            "SELECT band, decision_with_funding, loans, bad_rate_pct FROM policy_score_bands "
            "WHERE sample = ? ORDER BY band",
            [sample],
        ).fetchall()
        assert sum(row[2] for row in rows) == total
        assert [row[0] for row in rows] == list(range(-3, 15))
        assert all((decision == "Declined") == (band < 0) for band, decision, _loans, _bad in rows)
        # Risk falls as the score rises: the lowest band is far worse than the highest.
        assert rows[0][3] > 5 * rows[-1][3]
    # The bands are cut from the score, so recompute one of them directly.
    direct = con.execute(
        "SELECT count(*) FROM policy_loans WHERE sample = 'test' AND champion_score >= ? AND champion_score < ?",
        [cutoff, cutoff + 5],
    ).fetchone()[0]
    in_table = con.execute(
        "SELECT loans FROM policy_score_bands WHERE sample = 'test' AND band = 0"
    ).fetchone()[0]
    assert direct == in_table
    # Net profit per $100 is profit per $100 less the funding cost per $100, in every band.
    worst = con.execute(
        "SELECT max(abs(net_profit_per_100 - (profit_per_100 - funding_cost_per_100))) FROM policy_score_bands"
    ).fetchone()[0]
    assert worst <= 0.011


@pytest.mark.parametrize("analysis", ANALYSES)
def test_stress(con, cutoffs, analysis):
    rows = con.execute(
        "SELECT bad_rate_multiplier, bad_rate_pct, cutoff, net_profit_approve_all_musd, net_profit_policy_musd, "
        "gain_musd, best_cutoff, best_gain_musd FROM policy_stress WHERE analysis = ? ORDER BY bad_rate_multiplier",
        [analysis],
    ).fetchall()
    assert [row[0] for row in rows] == [1.0, 1.25, 1.5]
    assert all(row[2] == cutoffs[analysis] for row in rows)      # the cut-off is not moved under stress
    actual = con.execute(
        "SELECT net_profit_approve_all_musd, net_profit_policy_musd, gain_musd, best_cutoff, best_gain_musd "
        "FROM policy_results WHERE analysis = ? AND ranker = 'Champion' AND sample = 'test'",
        [analysis],
    ).fetchone()
    # With no stress the table must reproduce what actually happened.
    assert rows[0][3:] == pytest.approx(actual, abs=0.011)
    base_bad_rate = rows[0][1]
    for multiplier, bad_rate, _cutoff, approve_all, policy, gain, _best_cutoff, best_gain in rows:
        # Only a score point where every loan is already bad can fall short of the multiplier.
        assert bad_rate == pytest.approx(multiplier * base_bad_rate, abs=0.05)
        assert gain == pytest.approx(policy - approve_all, abs=0.011)
        assert best_gain >= gain
    # More bad loans: the book earns less, the cut-off is worth more, and the best line moves up.
    assert rows[0][3] > rows[1][3] > rows[2][3]
    assert rows[0][5] < rows[1][5] < rows[2][5]
    assert rows[0][6] <= rows[1][6] <= rows[2][6]


# ---- the exported files

def test_exports_match_the_database(con):
    names = {
        "assumptions": "policy_assumptions", "results": "policy_results", "cutoff_sweep": "policy_sweep",
        "decisions": "policy_decisions", "by_grade": "policy_by_grade", "by_quarter": "policy_by_quarter",
        "score_bands": "policy_score_bands", "stress": "policy_stress",
    }
    assert sorted(names) == sorted(EXPORTS)
    for file_name, table in names.items():
        path = POLICY_DIR / f"{file_name}.csv"
        assert path.is_file(), f"{path.name} is missing"
        in_file = con.execute(f"SELECT count(*) FROM read_csv('{path.as_posix()}', header = true)").fetchone()[0]
        assert in_file == con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    assert POLICY_LOANS_PARQUET.is_file()
    in_parquet = con.execute(
        f"SELECT count(*), sum(net_profit) FROM read_parquet('{POLICY_LOANS_PARQUET.as_posix()}')"
    ).fetchone()
    in_table = con.execute("SELECT count(*), sum(net_profit) FROM policy_loans").fetchone()
    assert in_parquet[0] == in_table[0]
    assert in_parquet[1] == pytest.approx(in_table[1], rel=1e-9)
