"""Checks on the Stage 2 outputs. Run `python src/run_stage2.py` first, then `pytest`.

The point of this file is to make leakage impossible to add by accident:
only columns labelled as known at application may reach the model input
table, and a column that alone predicts the outcome too well fails a test.
"""

from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE_PARQUET = ROOT / "Data" / "processed" / "loans_base.parquet"
MODEL_INPUT_PARQUET = ROOT / "Data" / "processed" / "model_input.parquet"
REGISTER_CSV = ROOT / "reports" / "column_register.csv"

DERIVED_COLUMNS = ["issue_date", "issue_year", "issue_quarter", "term_months", "is_bad", "sample"]
KEY_COLUMNS = ["id", "issue_date", "issue_year", "sample", "is_bad"]

# Locked on 2026-12-21.
EXPECTED_LABEL_COUNTS = {
    ("application", "yes"): 60,
    ("application", "no"): 20,
    ("lender_decision", "no"): 8,
    ("outcome", "no"): 39,
    ("unusable", "no"): 24,
}
EXPECTED_ROWS = {"train": (262_992, 34_693), "test": (283_026, 42_132)}  # (loans, bad)

# Independent of the config file: these must never be model inputs, even if
# someone edits config/column_labels.csv by mistake.
KNOWN_BANNED = [
    "loan_status", "total_pymnt", "total_rec_prncp", "total_rec_int", "total_rec_late_fee",
    "recoveries", "collection_recovery_fee", "last_pymnt_d", "last_pymnt_amnt",
    "last_credit_pull_d", "last_fico_range_low", "last_fico_range_high", "out_prncp",
    "debt_settlement_flag", "hardship_flag",
    "grade", "sub_grade", "int_rate", "installment", "verification_status", "initial_list_status",
    "zip_code", "addr_state", "emp_title", "title", "desc", "url",
]

# The strongest genuine application field (credit score) scores about 0.19 on
# its own and LendingClub's interest rate about 0.30. Leaked columns score
# 0.5 and above. Any input above this line needs a human to look at it.
MAX_INPUT_GINI = 0.30

# Inputs must be filled for at least this share of each sample, unless a
# missing value carries meaning (for example, "no delinquency on file").
MIN_FILL_PCT = 90.0

DUCKDB_TYPE = {"number": "DOUBLE", "category": "VARCHAR", "date": "DATE"}

pytestmark = pytest.mark.skipif(
    not (BASE_PARQUET.is_file() and MODEL_INPUT_PARQUET.is_file() and REGISTER_CSV.is_file()),
    reason="Stage 2 outputs not found. Run `python src/run_stage2.py` first.",
)


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.execute(
        f"CREATE VIEW loans_base AS SELECT * FROM read_parquet('{BASE_PARQUET.as_posix()}')"
    )
    connection.execute(
        f"CREATE VIEW model_input AS SELECT * FROM read_parquet('{MODEL_INPUT_PARQUET.as_posix()}')"
    )
    connection.execute(
        f"""
        CREATE VIEW register AS
        SELECT * REPLACE (
            CAST(position AS INTEGER)      AS position,
            CAST(fill_pct_train AS DOUBLE) AS fill_pct_train,
            CAST(fill_pct_test AS DOUBLE)  AS fill_pct_test,
            CAST(gini_alone AS DOUBLE)     AS gini_alone
        )
        FROM read_csv('{REGISTER_CSV.as_posix()}', header = true, all_varchar = true)
        """
    )
    yield connection
    connection.close()


def column_names(connection, table):
    return [row[0] for row in connection.execute(f"DESCRIBE {table}").fetchall()]


def input_columns(connection):
    rows = connection.execute(
        "SELECT \"column\" FROM register WHERE use_in_model = 'yes' ORDER BY position"
    ).fetchall()
    return [row[0] for row in rows]


# ---- column register --------------------------------------------------------

def test_every_raw_column_has_exactly_one_label(con):
    raw_columns = [c for c in column_names(con, "loans_base") if c not in DERIVED_COLUMNS]
    registered = [row[0] for row in con.execute("SELECT \"column\" FROM register ORDER BY position").fetchall()]
    assert registered == raw_columns
    assert len(registered) == len(set(registered)) == 151


def test_label_counts_are_locked(con):
    counts = {
        (label, use): n
        for label, use, n in con.execute(
            "SELECT label, use_in_model, count(*) FROM register GROUP BY ALL"
        ).fetchall()
    }
    assert counts == EXPECTED_LABEL_COUNTS


def test_only_application_columns_are_inputs(con):
    offenders = con.execute(
        "SELECT \"column\", label FROM register WHERE use_in_model = 'yes' AND label <> 'application'"
    ).fetchall()
    assert offenders == []


def test_every_label_has_a_reason(con):
    blank = con.execute(
        "SELECT \"column\" FROM register WHERE reason IS NULL OR length(trim(reason)) < 10"
    ).fetchall()
    assert blank == []


# ---- leakage guards ---------------------------------------------------------

def test_model_input_holds_only_keys_and_approved_inputs(con):
    assert column_names(con, "model_input") == KEY_COLUMNS + input_columns(con)


def test_known_banned_columns_are_never_inputs(con):
    labelled_as_input = set(input_columns(con))
    in_table = set(column_names(con, "model_input"))
    for column in KNOWN_BANNED:
        assert column not in labelled_as_input, f"{column} is marked as a model input"
        assert column not in in_table, f"{column} is in the model input table"


def test_no_input_is_too_good_to_be_true(con):
    suspicious = con.execute(
        "SELECT \"column\", gini_alone FROM register "
        f"WHERE use_in_model = 'yes' AND gini_alone >= {MAX_INPUT_GINI}"
    ).fetchall()
    assert suspicious == []


def test_known_leaks_still_show_up(con):
    """The screen must be able to see a leak: these score far above any real input."""
    rows = dict(
        con.execute(
            "SELECT \"column\", gini_alone FROM register "
            "WHERE \"column\" IN ('recoveries', 'last_fico_range_low', 'total_rec_prncp')"
        ).fetchall()
    )
    assert len(rows) == 3
    assert all(gini > 0.5 for gini in rows.values())


# ---- inputs are usable ------------------------------------------------------

def test_inputs_are_filled_in_both_samples(con):
    sparse = con.execute(
        "SELECT \"column\", fill_pct_train, fill_pct_test FROM register "
        "WHERE use_in_model = 'yes' AND missing_is_informative = 'no' "
        f"AND (fill_pct_train < {MIN_FILL_PCT} OR fill_pct_test < {MIN_FILL_PCT})"
    ).fetchall()
    assert sparse == []


def test_inputs_have_the_declared_type(con):
    actual = {row[0]: row[1] for row in con.execute("DESCRIBE model_input").fetchall()}
    declared = con.execute(
        "SELECT \"column\", dtype FROM register WHERE use_in_model = 'yes'"
    ).fetchall()
    wrong = [(c, dtype, actual[c]) for c, dtype in declared if actual[c] != DUCKDB_TYPE[dtype]]
    assert wrong == []


def test_casting_lost_no_values(con):
    """Every non-missing raw value must survive the cast into model_input."""
    columns = input_columns(con)
    counts = ", ".join(f'count("{c}")' for c in columns)
    in_base = con.execute(
        f"SELECT {counts} FROM loans_base WHERE sample IN ('train', 'test')"
    ).fetchone()
    in_model = con.execute(f"SELECT {counts} FROM model_input").fetchone()
    lost = [(c, b, m) for c, b, m in zip(columns, in_base, in_model) if b != m]
    assert lost == []


# ---- rows -------------------------------------------------------------------

def test_model_input_rows(con):
    rows = {
        sample: (n, bad)
        for sample, n, bad in con.execute(
            "SELECT sample, count(*), sum(is_bad) FROM model_input GROUP BY sample"
        ).fetchall()
    }
    assert rows == EXPECTED_ROWS


def test_model_input_has_one_row_per_loan(con):
    total, distinct_ids = con.execute("SELECT count(*), count(DISTINCT id) FROM model_input").fetchone()
    assert total == distinct_ids == 546_018


def test_bad_flag_matches_base_table(con):
    mismatches = con.execute(
        """
        SELECT count(*)
        FROM model_input m
        JOIN loans_base b USING (id)
        WHERE m.is_bad <> b.is_bad OR m.sample <> b.sample
        """
    ).fetchone()[0]
    assert mismatches == 0
