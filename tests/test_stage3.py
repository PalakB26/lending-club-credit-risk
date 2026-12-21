"""Checks on the Stage 3 outputs. Run `python src/run_stage3.py` first, then `pytest`.

Every summary table must tie back to the base loan table, so a number on the
dashboard can always be traced to the loans behind it.
"""

import math
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE_PARQUET = ROOT / "Data" / "processed" / "loans_base.parquet"
EXPLORE_DIR = ROOT / "reports" / "explore"
FIGURES_DIR = ROOT / "reports" / "figures"

TABLES = [
    "quarterly", "risk_by_characteristic", "maturity_bias", "money_by_grade",
    "money_by_year", "mix_shift", "stability_index", "sample_averages",
]
FIGURES = ["bad_rate_by_quarter.png", "maturity_bias.png", "risk_and_return_by_grade.png"]

# Locked on 2026-12-21.
LOANS_IN_SCOPE = 618_584          # base table, 2007-2015
BAD_IN_SCOPE = 85_955
LOANS_MODELLING = 546_018         # train + test, 2013-2015
BAD_MODELLING = 76_825
LOANS_BEFORE_OPEN_DROP = 618_731  # Stage 1 waterfall, step 4
OPEN_IN_SCOPE = 147               # Stage 1 waterfall, dropped at step 5
ALL_36_MONTH_LOANS = 1_607_316    # raw file, 2007-2018, policy exceptions excluded
CHARACTERISTICS = 9               # in the risk table; the mix-shift table leaves out sub-grade
RARE_PURPOSES = {"other", "house", "wedding", "renewable_energy", "educational"}

pytestmark = pytest.mark.skipif(
    not (BASE_PARQUET.is_file() and all((EXPLORE_DIR / f"{t}.csv").is_file() for t in TABLES)),
    reason="Stage 3 outputs not found. Run `python src/run_stage3.py` first.",
)


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.execute(
        f"CREATE VIEW loans_base AS SELECT * FROM read_parquet('{BASE_PARQUET.as_posix()}')"
    )
    for table in TABLES:
        path = (EXPLORE_DIR / f"{table}.csv").as_posix()
        connection.execute(f"CREATE VIEW {table} AS SELECT * FROM read_csv('{path}', header = true)")
    yield connection
    connection.close()


def one(connection, query):
    return connection.execute(query).fetchone()


# ---- question 1: change over time -------------------------------------------

def test_quarterly_ties_to_base_table(con):
    assert one(con, "SELECT sum(loans), sum(bad_loans), count(*) FROM quarterly") == (
        LOANS_IN_SCOPE, BAD_IN_SCOPE, 35,
    )
    mismatches = one(
        con,
        """
        SELECT count(*)
        FROM quarterly q
        JOIN (
            SELECT issue_quarter, count(*) AS loans, sum(is_bad) AS bad_loans
            FROM loans_base GROUP BY issue_quarter
        ) b USING (issue_quarter)
        WHERE q.loans <> b.loans OR q.bad_loans <> b.bad_loans
        """,
    )[0]
    assert mismatches == 0


# ---- question 2: where risk concentrates ------------------------------------

def test_every_characteristic_covers_every_modelling_loan(con):
    rows = con.execute(
        "SELECT characteristic, sum(loans), sum(bad_loans), sum(share_pct) "
        "FROM risk_by_characteristic GROUP BY characteristic"
    ).fetchall()
    assert len(rows) == CHARACTERISTICS
    for characteristic, loans, bad_loans, share in rows:
        assert (loans, bad_loans) == (LOANS_MODELLING, BAD_MODELLING), characteristic
        assert share == pytest.approx(100.0, abs=0.1), characteristic


def test_bad_rate_and_risk_index_are_consistent(con):
    overall = 100.0 * BAD_MODELLING / LOANS_MODELLING
    rows = con.execute(
        "SELECT loans, bad_loans, bad_rate_pct, risk_index FROM risk_by_characteristic"
    ).fetchall()
    for loans, bad_loans, bad_rate, risk_index in rows:
        assert bad_rate == pytest.approx(100.0 * bad_loans / loans, abs=0.006)
        assert risk_index == pytest.approx(100.0 * bad_loans / loans / overall, abs=0.006)


def test_risk_moves_in_the_expected_direction(con):
    """Sanity check on the data: worse grades and lower credit scores default more."""
    grade = [r[0] for r in con.execute(
        "SELECT bad_rate_pct FROM risk_by_characteristic WHERE characteristic = 'Grade' ORDER BY band_order"
    ).fetchall()]
    score = [r[0] for r in con.execute(
        "SELECT bad_rate_pct FROM risk_by_characteristic WHERE characteristic = 'Credit score' ORDER BY band_order"
    ).fetchall()]
    assert grade == sorted(grade) and len(grade) == 7
    assert score == sorted(score, reverse=True) and len(score) == 7


# ---- question 3: maturity bias ----------------------------------------------

def test_maturity_view_ties_to_the_stage1_waterfall(con):
    assert one(con, "SELECT sum(loans), sum(still_open) FROM maturity_bias WHERE in_scope") == (
        LOANS_BEFORE_OPEN_DROP, OPEN_IN_SCOPE,
    )
    assert one(con, "SELECT sum(loans), count(*) FROM maturity_bias") == (ALL_36_MONTH_LOANS, 12)
    unbalanced = one(
        con, "SELECT count(*) FROM maturity_bias WHERE fully_paid + charged_off + still_open <> loans"
    )[0]
    assert unbalanced == 0


def test_recent_years_are_mostly_open(con):
    open_share = dict(con.execute("SELECT issue_year, open_share_pct FROM maturity_bias").fetchall())
    assert open_share[2015] < 0.1
    assert 25 < open_share[2016] < open_share[2017] < open_share[2018]


# ---- question 4: money ------------------------------------------------------

@pytest.mark.parametrize("table, expected_loans", [("money_by_year", LOANS_IN_SCOPE), ("money_by_grade", LOANS_MODELLING)])
def test_money_tables_balance(con, table, expected_loans):
    assert one(con, f"SELECT sum(loans) FROM {table}")[0] == expected_loans
    rows = con.execute(
        f"SELECT funded_musd, received_musd, collection_fees_musd, profit_musd, return_pct FROM {table}"
    ).fetchall()
    for funded, received, fees, profit, return_pct in rows:
        assert profit == pytest.approx(received - funded - fees, abs=0.03)
        assert return_pct == pytest.approx(100.0 * profit / funded, abs=0.3)


def test_money_by_year_ties_to_base_table(con):
    funded, profit = one(con, "SELECT sum(funded_musd), sum(profit_musd) FROM money_by_year")
    base_funded, base_profit = one(
        con,
        "SELECT sum(funded_amnt) / 1e6, sum(total_pymnt - funded_amnt - collection_recovery_fee) / 1e6 "
        "FROM loans_base",
    )
    assert funded == pytest.approx(base_funded, abs=0.05)
    assert profit == pytest.approx(base_profit, abs=0.05)


# ---- question 5: training against test --------------------------------------

def test_no_band_is_empty_in_either_sample(con):
    empty = con.execute(
        "SELECT characteristic, band FROM mix_shift WHERE loans_train = 0 OR loans_test = 0"
    ).fetchall()
    assert empty == []


def test_shares_add_up_and_terms_are_valid(con):
    rows = con.execute(
        "SELECT characteristic, sum(share_train_pct), sum(share_test_pct), min(psi_term), max(psi_term) "
        "FROM mix_shift GROUP BY characteristic"
    ).fetchall()
    assert len(rows) == CHARACTERISTICS - 1
    for characteristic, train_share, test_share, smallest, largest in rows:
        assert train_share == pytest.approx(100.0, abs=0.1), characteristic
        assert test_share == pytest.approx(100.0, abs=0.1), characteristic
        assert smallest >= 0 and math.isfinite(largest), characteristic


def test_stability_index_is_the_sum_of_its_terms(con):
    rows = con.execute(
        """
        SELECT s.characteristic, s.psi, t.psi_from_terms, s.loans_left_out
        FROM stability_index s
        JOIN (SELECT characteristic, sum(psi_term) AS psi_from_terms FROM mix_shift GROUP BY 1) t
          USING (characteristic)
        """
    ).fetchall()
    assert len(rows) == CHARACTERISTICS - 1
    for characteristic, psi, psi_from_terms, left_out in rows:
        assert psi == pytest.approx(psi_from_terms, abs=0.0001), characteristic
        assert 0 <= left_out < 30, characteristic


def test_rare_purposes_are_merged(con):
    merged = one(
        con,
        "SELECT bands_merged FROM mix_shift WHERE characteristic = 'Loan purpose' AND band = 'Other and rare'",
    )[0]
    assert set(merged.split(", ")) == RARE_PURPOSES


def test_population_is_stable_between_training_and_test(con):
    """A finding, locked: no characteristic shifted much. If this fails, look before changing it."""
    highest = one(con, "SELECT max(psi) FROM stability_index")[0]
    assert highest < 0.10


def test_sample_averages(con):
    rows = dict(con.execute("SELECT sample, loans FROM sample_averages").fetchall())
    assert rows == {"train": 262_992, "test": 283_026}


# ---- charts -----------------------------------------------------------------

@pytest.mark.skipif(
    not all((FIGURES_DIR / name).is_file() for name in FIGURES),
    reason="Charts not found (run without --no-charts to draw them).",
)
def test_charts_were_written():
    for name in FIGURES:
        assert (FIGURES_DIR / name).stat().st_size > 10_000, name
