"""Checks on the Stage 1 outputs. Run `python src/run_stage1.py` first, then `pytest`.

The expected counts were locked on 2026-12-20 from the Kaggle file
accepted_2007_to_2018Q4.csv.gz (sample labels revised 2026-12-21: train is
2013-2014). If a re-run changes any of them, the scope has drifted and the
test fails instead of the number changing silently.
"""

from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
BASE_PARQUET = ROOT / "Data" / "processed" / "loans_base.parquet"
WATERFALL_CSV = ROOT / "reports" / "scope_waterfall.csv"

RAW_COLUMNS = 151
DERIVED_COLUMNS = ["issue_date", "issue_year", "issue_quarter", "term_months", "is_bad", "sample"]

EXPECTED_WATERFALL = [
    (0, 2_260_701),  # raw file
    (1, 2_260_668),  # drop 33 summary rows
    (2, 1_609_754),  # keep 36-month loans
    (3, 621_169),    # keep issue years 2007-2015
    (4, 618_731),    # drop policy-exception loans
    (5, 618_584),    # drop loans still open
]
EXPECTED_LOANS = 618_584
EXPECTED_BAD = 85_955
EXPECTED_SAMPLES = {"early": 72_566, "train": 262_992, "test": 283_026}

pytestmark = pytest.mark.skipif(
    not (DB_PATH.is_file() and BASE_PARQUET.is_file() and WATERFALL_CSV.is_file()),
    reason="Stage 1 outputs not found. Run `python src/run_stage1.py` first.",
)


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.execute(
        f"CREATE VIEW loans_base AS SELECT * FROM read_parquet('{BASE_PARQUET.as_posix()}')"
    )
    connection.execute(
        f"CREATE VIEW waterfall AS SELECT * FROM read_csv('{WATERFALL_CSV.as_posix()}', header = true)"
    )
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def db():
    connection = duckdb.connect(str(DB_PATH), read_only=True)
    yield connection
    connection.close()


def scalar(connection, query):
    return connection.execute(query).fetchone()[0]


# ---- raw load ---------------------------------------------------------------

def test_raw_table_is_untouched(db):
    assert scalar(db, "SELECT count(*) FROM raw_accepted") == 2_260_701
    n_cols = scalar(
        db,
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'raw_accepted'",
    )
    assert n_cols == RAW_COLUMNS


# ---- scope waterfall --------------------------------------------------------

def test_waterfall_matches_locked_counts(con):
    rows = con.execute("SELECT step, rows_left FROM waterfall ORDER BY step").fetchall()
    assert rows == EXPECTED_WATERFALL


def test_waterfall_drops_add_up(con):
    first, last, dropped = con.execute(
        "SELECT max(rows_left), min(rows_left), sum(rows_dropped) FROM waterfall"
    ).fetchone()
    assert first - dropped == last


def test_waterfall_ends_at_base_table(con):
    final_step = scalar(con, "SELECT rows_left FROM waterfall ORDER BY step DESC LIMIT 1")
    assert final_step == scalar(con, "SELECT count(*) FROM loans_base") == EXPECTED_LOANS


# ---- base loan table --------------------------------------------------------

def test_columns(con):
    columns = [row[0] for row in con.execute("DESCRIBE loans_base").fetchall()]
    assert columns[: len(DERIVED_COLUMNS)] == DERIVED_COLUMNS
    assert len(columns) == RAW_COLUMNS + len(DERIVED_COLUMNS)


def test_one_row_per_loan(con):
    assert scalar(con, "SELECT count(DISTINCT id) FROM loans_base") == EXPECTED_LOANS


def test_no_nulls_in_key_fields(con):
    nulls = con.execute(
        """
        SELECT count(*) - count(id),
               count(*) - count(issue_date),
               count(*) - count(loan_status),
               count(*) - count(funded_amnt),
               count(*) - count(total_pymnt)
        FROM loans_base
        """
    ).fetchone()
    assert nulls == (0, 0, 0, 0, 0)


def test_only_closed_statuses(con):
    statuses = {row[0] for row in con.execute("SELECT DISTINCT loan_status FROM loans_base").fetchall()}
    assert statuses == {"Fully Paid", "Charged Off"}


def test_bad_flag(con):
    assert scalar(con, "SELECT count(*) FROM loans_base WHERE is_bad NOT IN (0, 1)") == 0
    assert scalar(con, "SELECT sum(is_bad) FROM loans_base") == EXPECTED_BAD
    mismatches = scalar(
        con,
        "SELECT count(*) FROM loans_base WHERE (is_bad = 1) <> (loan_status = 'Charged Off')",
    )
    assert mismatches == 0


def test_term_is_36_months(con):
    assert scalar(con, "SELECT count(*) FROM loans_base WHERE term_months <> 36") == 0


def test_issue_dates_in_scope(con):
    first, last = con.execute(
        "SELECT CAST(min(issue_date) AS VARCHAR), CAST(max(issue_date) AS VARCHAR) FROM loans_base"
    ).fetchone()
    assert first >= "2007-01-01"
    assert last == "2015-12-01"


def test_sample_labels(con):
    counts = dict(con.execute("SELECT sample, count(*) FROM loans_base GROUP BY sample").fetchall())
    assert counts == EXPECTED_SAMPLES
    wrong_label = scalar(
        con,
        """
        SELECT count(*)
        FROM loans_base
        WHERE sample <> CASE
            WHEN issue_year <= 2012 THEN 'early'
            WHEN issue_year <= 2014 THEN 'train'
            ELSE 'test'
        END
        """,
    )
    assert wrong_label == 0


def test_payments_reconcile(con):
    """total_pymnt = principal + interest + late fees + recoveries, to the cent."""
    unreconciled = scalar(
        con,
        """
        SELECT count(*)
        FROM loans_base
        WHERE abs(total_pymnt
                  - (total_rec_prncp + total_rec_int + total_rec_late_fee + recoveries)) > 0.05
        """,
    )
    assert unreconciled == 0
