"""Checks on the Stage 4 outputs. Run `python src/run_stage4.py` first, then `pytest`.

These tests recompute the key numbers from the published tables, so the
binning cannot drift away from what the files say.
"""

import math
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
BINNING_CSV = ROOT / "reports" / "binning" / "binning_table.csv"
SELECTION_CSV = ROOT / "reports" / "binning" / "variable_selection.csv"
REGISTER_CSV = ROOT / "reports" / "column_register.csv"
MODEL_WOE_PARQUET = ROOT / "Data" / "processed" / "model_woe.parquet"
GENERATED_SQL = ROOT / "sql" / "07_model_woe.sql"

KEY_COLUMNS = ["id", "issue_date", "issue_year", "sample", "is_bad"]
TRAIN_LOANS, TRAIN_BAD = 262_992, 34_693
TEST_LOANS = 283_026

# The rules, repeated here on purpose: the tests must not import them from the code they check.
MIN_INFORMATION_VALUE = 0.02
MAX_STABILITY_INDEX = 0.10
MAX_CORRELATION = 0.60
MIN_BAND_SHARE_PCT = 5.0
MIN_GROUP_SHARE_PCT = 1.0
MAX_BANDS = 6

# Features added in sql/06_features.sql and the approved raw columns they come from.
DERIVED_FROM = {
    "credit_score": ["fico_range_low"],
    "credit_history_months": ["earliest_cr_line"],
    "emp_length_years": ["emp_length"],
    "loan_to_income_pct": ["loan_amnt", "annual_inc"],
    "revol_bal_to_income_pct": ["revol_bal", "annual_inc"],
}

# Locked on 2026-12-21, strongest first.
EXPECTED_SELECTED = [
    "credit_score", "annual_inc", "tot_hi_cred_lim", "bc_open_to_buy", "acc_open_past_24mths",
    "dti", "loan_to_income_pct", "mo_sin_rcnt_tl", "mo_sin_old_rev_tl_op", "percent_bc_gt_75",
    "mths_since_recent_inq", "mths_since_recent_bc", "mo_sin_old_il_acct", "num_actv_rev_tl",
]

pytestmark = pytest.mark.skipif(
    not all(p.is_file() for p in (BINNING_CSV, SELECTION_CSV, REGISTER_CSV, MODEL_WOE_PARQUET)),
    reason="Stage 4 outputs not found. Run `python src/run_stage4.py` first.",
)


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    for name, path in (("bands", BINNING_CSV), ("selection", SELECTION_CSV), ("register", REGISTER_CSV)):
        connection.execute(
            f"CREATE VIEW {name} AS SELECT * FROM read_csv('{path.as_posix()}', header = true)"
        )
    connection.execute(
        f"CREATE VIEW model_woe AS SELECT * FROM read_parquet('{MODEL_WOE_PARQUET.as_posix()}')"
    )
    yield connection
    connection.close()


def selected(connection):
    rows = connection.execute(
        "SELECT variable FROM selection WHERE decision = 'selected' ORDER BY rank_by_iv"
    ).fetchall()
    return [row[0] for row in rows]


# ---- bands ------------------------------------------------------------------

def test_every_input_is_binned_and_covers_every_loan(con):
    rows = con.execute(
        "SELECT variable, sum(loans_train), sum(bad_train), sum(loans_test) FROM bands GROUP BY variable"
    ).fetchall()
    assert len(rows) == con.execute("SELECT count(*) FROM selection").fetchone()[0] == 62
    for variable, loans_train, bad_train, loans_test in rows:
        assert (loans_train, bad_train, loans_test) == (TRAIN_LOANS, TRAIN_BAD, TEST_LOANS), variable


def test_numeric_bands_join_up_and_are_open_ended(con):
    """No gaps or overlaps, and any future value lands in some band."""
    numeric = [r[0] for r in con.execute("SELECT variable FROM selection WHERE kind = 'number'").fetchall()]
    for variable in numeric:
        edges = con.execute(
            "SELECT lower_edge, upper_edge FROM bands WHERE variable = ? AND band <> 'Missing' ORDER BY band_order",
            [variable],
        ).fetchall()
        assert edges[0][0] is None and edges[-1][1] is None, variable
        for (_, upper), (next_lower, _) in zip(edges, edges[1:]):
            assert upper is not None and upper == next_lower, variable
        uppers = [upper for _, upper in edges[:-1]]
        assert uppers == sorted(set(uppers)), variable


def test_bands_are_large_enough(con):
    too_small_numeric = con.execute(
        f"""
        SELECT b.variable, b.band, b.share_train_pct
        FROM bands b JOIN selection s USING (variable)
        WHERE s.kind = 'number' AND s.bands > 1 AND b.band <> 'Missing'
          AND b.share_train_pct < {MIN_BAND_SHARE_PCT} - 0.006
        """
    ).fetchall()
    too_small_other = con.execute(
        f"""
        SELECT b.variable, b.band, b.share_train_pct
        FROM bands b JOIN selection s USING (variable)
        WHERE (s.kind = 'category' OR b.band = 'Missing')
          AND b.share_train_pct < {MIN_GROUP_SHARE_PCT} - 0.006
        """
    ).fetchall()
    assert too_small_numeric == [] and too_small_other == []
    most_numeric_bands = con.execute(
        "SELECT max(n) FROM (SELECT count(*) AS n FROM bands b JOIN selection s USING (variable) "
        "WHERE s.kind = 'number' AND b.band <> 'Missing' GROUP BY variable)"
    ).fetchone()[0]
    assert most_numeric_bands <= MAX_BANDS


def test_numeric_bad_rate_moves_in_one_direction_on_training(con):
    rows = con.execute(
        """
        SELECT b.variable, s.direction, list(b.bad_train * 1.0 / b.loans_train ORDER BY b.band_order)
        FROM bands b JOIN selection s USING (variable)
        WHERE s.kind = 'number' AND b.band <> 'Missing'
        GROUP BY b.variable, s.direction
        """
    ).fetchall()
    for variable, direction, rates in rows:
        if direction == "Higher is riskier":
            assert rates == sorted(rates), variable
        elif direction == "Higher is safer":
            assert rates == sorted(rates, reverse=True), variable
        else:
            assert len(rates) == 1, variable


def test_weight_of_evidence_and_information_value_recompute(con):
    rows = con.execute(
        "SELECT variable, loans_train, bad_train, woe, iv_part FROM bands ORDER BY variable, band_order"
    ).fetchall()
    good_total, bad_total = TRAIN_LOANS - TRAIN_BAD, TRAIN_BAD
    iv_by_variable: dict[str, float] = {}
    n_bands: dict[str, int] = {}
    for variable, loans, bad, woe, iv_part in rows:
        good_share, bad_share = (loans - bad) / good_total, bad / bad_total
        assert woe == pytest.approx(math.log(good_share / bad_share), abs=1e-5), variable
        assert iv_part == pytest.approx((good_share - bad_share) * woe, abs=1e-5), variable
        iv_by_variable[variable] = iv_by_variable.get(variable, 0.0) + iv_part
        n_bands[variable] = n_bands.get(variable, 0) + 1
    published = dict(con.execute("SELECT variable, information_value FROM selection").fetchall())
    for variable, value in iv_by_variable.items():
        expected = value if n_bands[variable] > 1 else 0.0
        assert published[variable] == pytest.approx(expected, abs=1e-4), variable


# ---- selection --------------------------------------------------------------

def test_selected_inputs_are_locked(con):
    assert selected(con) == EXPECTED_SELECTED


def test_selection_follows_the_three_rules(con):
    rows = con.execute(
        "SELECT variable, bands, information_value, stability_index, correlation, decision FROM selection"
    ).fetchall()
    for variable, bands, iv, psi, correlation, decision in rows:
        passes = (
            bands > 1
            and iv >= MIN_INFORMATION_VALUE
            and psi < MAX_STABILITY_INDEX
            and (correlation is None or correlation < MAX_CORRELATION)
        )
        assert (decision == "selected") == passes, variable


def test_selected_inputs_are_not_too_similar(con):
    """Recomputed from the model table, not taken from the selection file."""
    names = selected(con)
    pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]
    expressions = ", ".join(f"abs(corr(woe_{a}, woe_{b}))" for a, b in pairs)
    correlations = con.execute(f"SELECT {expressions} FROM model_woe WHERE sample = 'train'").fetchone()
    worst = max(zip(correlations, pairs))
    assert worst[0] < MAX_CORRELATION, worst


def test_every_feature_traces_to_an_approved_input(con):
    approved = {r[0] for r in con.execute("SELECT \"column\" FROM register WHERE use_in_model = 'yes'").fetchall()}
    for variable in (r[0] for r in con.execute("SELECT variable FROM selection").fetchall()):
        sources = DERIVED_FROM.get(variable, [variable])
        assert set(sources) <= approved, f"{variable} comes from a column that is not an approved input"


# ---- model table ------------------------------------------------------------

def test_model_table_shape(con):
    columns = [row[0] for row in con.execute("DESCRIBE model_woe").fetchall()]
    assert columns == KEY_COLUMNS + [f"woe_{name}" for name in EXPECTED_SELECTED]
    total, ids = con.execute("SELECT count(*), count(DISTINCT id) FROM model_woe").fetchone()
    assert total == ids == TRAIN_LOANS + TEST_LOANS
    nulls = con.execute(
        "SELECT " + " + ".join(f"count(*) - count({c})" for c in columns) + " FROM model_woe"
    ).fetchone()[0]
    assert nulls == 0


def test_sql_bands_match_the_fitted_bands(con):
    """The generated SQL must put exactly as many loans in each band as the fit did."""
    assert GENERATED_SQL.is_file()
    for variable in EXPECTED_SELECTED:
        from_sql = con.execute(
            f"""
            SELECT round(woe_{variable}, 6),
                   count(*) FILTER (WHERE sample = 'train'),
                   sum(is_bad) FILTER (WHERE sample = 'train'),
                   count(*) FILTER (WHERE sample = 'test')
            FROM model_woe GROUP BY 1 ORDER BY 1
            """
        ).fetchall()
        from_fit = con.execute(
            "SELECT round(woe, 6), sum(loans_train), sum(bad_train), sum(loans_test) "
            "FROM bands WHERE variable = ? GROUP BY 1 ORDER BY 1",
            [variable],
        ).fetchall()
        assert from_sql == from_fit, variable
