"""Checks on the Stage 5 outputs. Run `python src/run_stage5.py` first, then `pytest`.

Part 1, the simple scorecard. The model is checked without refitting it: a
correctly fitted logistic regression satisfies its likelihood equations, and
those can be verified in SQL from the scored loans. Gini is recomputed with a
different formula from the one the stage uses.

Part 2, the contest and the champion. Boosted trees can give slightly
different numbers on another machine or library version, so their results are
checked within a range. Everything that does not depend on boosting is
checked exactly.
"""


import math
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCORECARD_DIR = ROOT / "reports" / "scorecard"
SELECTION_CSV = ROOT / "reports" / "binning" / "variable_selection.csv"
BASE_PARQUET = ROOT / "Data" / "processed" / "loans_base.parquet"
MODEL_WOE_PARQUET = ROOT / "Data" / "processed" / "model_woe.parquet"
LOAN_SCORES_PARQUET = ROOT / "Data" / "processed" / "loan_scores.parquet"
GENERATED_SQL = ROOT / "sql" / "08_score_loans.sql"

TABLES = {
    "points": "points_table.csv",
    "coefficients": "coefficients.csv",
    "scaling": "scaling.csv",
    "validation": "validation.csv",
    "calibration": "calibration.csv",
    "stability": "stability.csv",
    "distribution": "score_distribution.csv",
}

KEY_COLUMNS = ["id", "issue_date", "issue_year", "sample", "is_bad"]
TRAIN_LOANS, TEST_LOANS = 262_992, 283_026

# The scaling convention, repeated here on purpose.
BASE_SCORE, BASE_ODDS, POINTS_TO_DOUBLE_ODDS = 600, 20, 20
MAX_P_VALUE = 0.01

# Locked on 2026-12-21: (sample, ranker) -> (gini, ks)
EXPECTED_VALIDATION = {
    ("train", "Scorecard"): (0.3264, 0.2337),
    ("train", "LendingClub sub-grade"): (0.3119, 0.2299),
    ("train", "LendingClub grade"): (0.2917, 0.2299),
    ("test", "Scorecard"): (0.3380, 0.2441),
    ("test", "LendingClub sub-grade"): (0.3573, 0.2619),
    ("test", "LendingClub grade"): (0.3351, 0.2616),
}

# ---- constants for part 2: the contest and the champion
CHAMPION_DIR = ROOT / "reports" / "champion"
CHAMPION_SCORES_PARQUET = ROOT / "Data" / "processed" / "champion_scores.parquet"
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
CHAMPION_SQL = ROOT / "sql" / "11_champion_scorecard.sql"

CHAMPION_TABLES = {
    "contest": "contest.csv",
    "points": "champion_points.csv",
    "inputs": "champion_inputs.csv",
    "champion_validation": "champion_validation.csv",
    "calibration": "champion_calibration.csv",
    "training_log": "training_log.csv",
}

FIT_LOANS, VALIDATION_LOANS = 212_972, 50_020          # Jan 2013-Sep 2014, and Oct-Dec 2014
INNER_FIT_LOANS, INNER_STOP_LOANS = 172_377, 40_595    # inside the fit window: up to Jun 2014, and Jul-Sep 2014

CANDIDATES = {
    "Credit score alone", "Scorecard", "Plain logistic regression", "Shallow decision tree",
    "Boosted scorecard, scorecard inputs", "Boosted scorecard, all inputs",
}
# Candidates that do not use boosting give the same answer everywhere: (validation Gini, test Gini)
EXACT_GINI = {
    "Credit score alone": (0.1840, 0.1964),
    "Scorecard": (0.3273, 0.3434),
    "Plain logistic regression": (0.3248, 0.3401),
}
OFFSET, FACTOR = 513.5614381022527, 28.85390081777927   # 600 points at 20:1 odds, 20 points double the odds

pytestmark = pytest.mark.skipif(
    not (
        all((SCORECARD_DIR / name).is_file() for name in TABLES.values())
        and all((CHAMPION_DIR / name).is_file() for name in CHAMPION_TABLES.values())
        and LOAN_SCORES_PARQUET.is_file() and CHAMPION_SCORES_PARQUET.is_file()
        and MODEL_WOE_PARQUET.is_file() and BASE_PARQUET.is_file()
    ),
    reason="Stage 5 outputs not found. Run `python src/run_stage5.py` first.",
)


# =============================================================================
# Part 1: the simple scorecard
# =============================================================================

@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    for name, file_name in TABLES.items():
        path = (SCORECARD_DIR / file_name).as_posix()
        connection.execute(f"CREATE VIEW {name} AS SELECT * FROM read_csv('{path}', header = true)")
    connection.execute(f"CREATE VIEW selection AS SELECT * FROM read_csv('{SELECTION_CSV.as_posix()}', header = true)")
    for name, path in (("loan_scores", LOAN_SCORES_PARQUET), ("model_woe", MODEL_WOE_PARQUET), ("loans_base", BASE_PARQUET)):
        connection.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path.as_posix()}')")
    yield connection
    connection.close()


def model_inputs(connection):
    rows = connection.execute(
        "SELECT term FROM coefficients WHERE status = 'in model' AND term <> '(intercept)'"
    ).fetchall()
    return [row[0] for row in rows]


def scaling(connection):
    return dict(connection.execute("SELECT parameter, value FROM scaling").fetchall())


# ---- the model --------------------------------------------------------------

def test_inputs_come_from_the_stage4_selection(con):
    selected = {r[0] for r in con.execute("SELECT variable FROM selection WHERE decision = 'selected'").fetchall()}
    in_model_or_dropped = {r[0] for r in con.execute("SELECT term FROM coefficients WHERE term <> '(intercept)'").fetchall()}
    assert in_model_or_dropped == selected
    assert len(model_inputs(con)) == 14


def test_every_coefficient_has_the_right_sign_and_is_significant(con):
    rows = con.execute(
        "SELECT term, coefficient, std_error, z_value, p_value FROM coefficients "
        "WHERE status = 'in model' AND term <> '(intercept)'"
    ).fetchall()
    for term, coefficient, std_error, z_value, p_value in rows:
        assert coefficient < 0, term
        assert p_value <= MAX_P_VALUE, term
        assert z_value == pytest.approx(coefficient / std_error, rel=1e-6), term


def test_fit_satisfies_the_likelihood_equations(con):
    """At the maximum-likelihood fit, the residuals average zero overall and against every input."""
    inputs = model_inputs(con)
    terms = ", ".join(f"avg((s.is_bad - s.predicted_bad_rate) * w.woe_{name})" for name in inputs)
    row = con.execute(
        f"""
        SELECT avg(s.is_bad - s.predicted_bad_rate), {terms}
        FROM loan_scores s JOIN model_woe w USING (id)
        WHERE s.sample = 'train'
        """
    ).fetchone()
    for name, value in zip(["(intercept)"] + inputs, row):
        assert abs(value) < 1e-7, name


# ---- points and scores ------------------------------------------------------

def test_scaling_numbers(con):
    numbers = scaling(con)
    factor = POINTS_TO_DOUBLE_ODDS / math.log(2)
    assert numbers["factor"] == pytest.approx(factor)
    assert numbers["offset"] == pytest.approx(BASE_SCORE - factor * math.log(BASE_ODDS))
    assert numbers["inputs"] == 14
    intercept = con.execute("SELECT coefficient FROM coefficients WHERE term = '(intercept)'").fetchone()[0]
    assert numbers["points_shared_per_input"] == pytest.approx((numbers["offset"] - factor * intercept) / 14)


def test_points_follow_the_formula_and_reward_safer_bands(con):
    numbers = scaling(con)
    rows = con.execute(
        "SELECT variable, woe, coefficient, points FROM points ORDER BY variable, woe"
    ).fetchall()
    previous: dict[str, int] = {}
    for variable, woe, coefficient, points in rows:
        exact = numbers["points_shared_per_input"] - numbers["factor"] * coefficient * woe
        assert abs(points - exact) <= 0.5 + 1e-9, variable
        assert points >= previous.get(variable, points), variable   # rows are ordered by weight of evidence
        previous[variable] = points


def test_loan_scores_shape(con):
    inputs = model_inputs(con)
    columns = [row[0] for row in con.execute("DESCRIBE loan_scores").fetchall()]
    assert columns == KEY_COLUMNS + ["score", "predicted_bad_rate"] + [f"pts_{name}" for name in inputs]
    total, ids, nulls, wrong_sum = con.execute(
        "SELECT count(*), count(DISTINCT id), count(*) - count(score), "
        f"count(*) FILTER (WHERE score <> {' + '.join(f'pts_{name}' for name in inputs)}) FROM loan_scores"
    ).fetchone()
    assert total == ids == TRAIN_LOANS + TEST_LOANS
    assert nulls == 0 and wrong_sum == 0
    assert GENERATED_SQL.is_file()


def test_score_agrees_with_the_predicted_bad_rate(con):
    """Score = offset + factor * ln(odds of good). Rounding 14 inputs can move it by at most 7 points."""
    numbers = scaling(con)
    worst, average = con.execute(
        f"""
        SELECT max(abs(gap)), avg(abs(gap))
        FROM (
            SELECT score - ({numbers['offset']!r} + {numbers['factor']!r}
                            * ln((1 - predicted_bad_rate) / predicted_bad_rate)) AS gap
            FROM loan_scores
        )
        """
    ).fetchone()
    assert worst <= 7.0
    assert average < 1.5


def test_points_table_matches_the_scored_loans(con):
    """Each band's points must be given to exactly the training loans the band holds."""
    for name in model_inputs(con):
        from_scores = con.execute(
            f"SELECT pts_{name}, count(*) FROM loan_scores WHERE sample = 'train' GROUP BY 1 ORDER BY 1"
        ).fetchall()
        from_table = con.execute(
            "SELECT points, sum(loans_train) FROM points WHERE variable = ? GROUP BY 1 ORDER BY 1", [name]
        ).fetchall()
        assert from_scores == from_table, name


# ---- validation -------------------------------------------------------------

def test_validation_is_locked(con):
    rows = con.execute("SELECT sample, ranker, loans, gini, ks FROM validation").fetchall()
    assert len(rows) == 6
    for sample, ranker, loans, gini, ks in rows:
        assert loans == (TRAIN_LOANS if sample == "train" else TEST_LOANS)
        expected_gini, expected_ks = EXPECTED_VALIDATION[(sample, ranker)]
        assert gini == pytest.approx(expected_gini, abs=0.0002), (sample, ranker)
        assert ks == pytest.approx(expected_ks, abs=0.0002), (sample, ranker)


@pytest.mark.parametrize("ranker, risk", [
    ("Scorecard", "-s.score"),
    ("LendingClub sub-grade", "(ascii(b.sub_grade[1]) - 65) * 5 + CAST(b.sub_grade[2] AS INTEGER)"),
])
def test_gini_recomputed_with_the_rank_sum_formula(con, ranker, risk):
    """Stage 5 counts pairs group by group; this uses average ranks instead. They must agree."""
    rows = con.execute(
        f"""
        WITH ranked AS (
            SELECT
                s.sample,
                s.is_bad,
                rank() OVER w + (count(*) OVER (PARTITION BY s.sample, {risk}) - 1) / 2.0 AS avg_rank
            FROM loan_scores s JOIN loans_base b USING (id)
            WINDOW w AS (PARTITION BY s.sample ORDER BY {risk})
        )
        SELECT
            sample,
            2 * (sum(avg_rank) FILTER (WHERE is_bad = 1) - sum(is_bad) * (sum(is_bad) + 1) / 2.0)
                / (sum(is_bad) * (count(*) - sum(is_bad))) - 1
        FROM ranked
        GROUP BY sample
        """
    ).fetchall()
    published = dict(con.execute("SELECT sample, gini FROM validation WHERE ranker = ?", [ranker]).fetchall())
    for sample, gini in rows:
        assert gini == pytest.approx(published[sample], abs=0.0001), (ranker, sample)


def test_calibration(con):
    for sample, loans in (("train", TRAIN_LOANS), ("test", TEST_LOANS)):
        rows = con.execute(
            "SELECT decile, loans, predicted_bad_rate_pct, actual_bad_rate_pct, lowest_score, highest_score "
            "FROM calibration WHERE sample = ? ORDER BY decile",
            [sample],
        ).fetchall()
        assert [row[0] for row in rows] == list(range(1, 11))
        assert sum(row[1] for row in rows) == loans
        assert max(row[1] for row in rows) - min(row[1] for row in rows) <= 1
        actual = [row[3] for row in rows]
        assert actual == sorted(actual, reverse=True), sample   # higher score, lower bad rate
        assert all(a[5] <= b[4] for a, b in zip(rows, rows[1:])), sample
    # The fit is exact on average for training; the 2015 shortfall is a finding, not a bug.
    train_predicted, train_actual = con.execute(
        "SELECT predicted_bad_rate_pct, bad_rate_pct FROM validation WHERE sample = 'train' AND ranker = 'Scorecard'"
    ).fetchone()
    assert train_predicted == pytest.approx(train_actual, abs=0.01)


def test_score_is_stable_between_training_and_test(con):
    psi, train_share, test_share, bands, smallest = con.execute(
        "SELECT sum(psi_term), sum(share_train_pct), sum(share_test_pct), count(*), min(loans_test) FROM stability"
    ).fetchone()
    assert bands == 10 and smallest > 0
    assert train_share == pytest.approx(100.0, abs=0.1) and test_share == pytest.approx(100.0, abs=0.1)
    assert 0 <= psi < 0.10


def test_score_distribution_ties_to_the_scored_loans(con):
    rows = dict(con.execute("SELECT sample, sum(loans) FROM distribution GROUP BY sample").fetchall())
    assert rows == {"train": TRAIN_LOANS, "test": TEST_LOANS}


# =============================================================================
# Part 2: the contest and the champion
# =============================================================================

@pytest.fixture(scope="module")
def champ():
    connection = duckdb.connect()
    for name, file_name in CHAMPION_TABLES.items():
        path = (CHAMPION_DIR / file_name).as_posix()
        connection.execute(f"CREATE VIEW {name} AS SELECT * FROM read_csv('{path}', header = true)")
    for name, path in (("scorecard_validation", SCORECARD_DIR / "validation.csv"), ("selection", SELECTION_CSV)):
        connection.execute(f"CREATE VIEW {name} AS SELECT * FROM read_csv('{path.as_posix()}', header = true)")
    connection.execute(f"CREATE VIEW champion_scores AS SELECT * FROM read_parquet('{CHAMPION_SCORES_PARQUET.as_posix()}')")
    connection.execute(f"ATTACH '{DB_PATH.as_posix()}' AS db (READ_ONLY)")
    yield connection
    connection.close()


def point_columns(connection):
    return [row[0] for row in connection.execute("DESCRIBE champion_scores").fetchall() if row[0].startswith("pts_")]


# ---- the contest ------------------------------------------------------------

def test_every_candidate_was_measured_on_the_same_loans(champ):
    rows = champ.execute("SELECT model, loans_fit, loans_validation, loans_test FROM contest").fetchall()
    assert {row[0] for row in rows} == CANDIDATES
    for model, fit, validation, test in rows:
        assert (fit, validation, test) == (FIT_LOANS, VALIDATION_LOANS, TEST_LOANS), model
    assert FIT_LOANS + VALIDATION_LOANS == TRAIN_LOANS


def test_champion_is_the_best_on_validation_and_nothing_else(champ):
    rows = champ.execute(
        "SELECT model, role, validation_rank, test_rank, gini_validation, gini_test FROM contest"
    ).fetchall()
    by_validation = sorted(rows, key=lambda row: -row[4])
    by_test = sorted(rows, key=lambda row: -row[5])
    assert [row[1] for row in by_validation] == ["Champion"] + ["Challenger"] * 5
    assert [row[2] for row in by_validation] == [1, 2, 3, 4, 5, 6]
    assert [row[3] for row in by_test] == [1, 2, 3, 4, 5, 6]


def test_candidates_without_boosting_are_exact(champ):
    rows = {row[0]: row[1:] for row in champ.execute("SELECT model, gini_validation, gini_test FROM contest").fetchall()}
    for model, (validation, test) in EXACT_GINI.items():
        assert rows[model][0] == pytest.approx(validation, abs=0.001), model
        assert rows[model][1] == pytest.approx(test, abs=0.001), model


def test_contest_findings_within_a_range(champ):
    """Locked loosely. If one of these fails, look at the results before changing the test."""
    rows = {row[0]: row[1:] for row in champ.execute(
        "SELECT model, role, gini_validation, gini_test, validation_rank, test_rank FROM contest"
    ).fetchall()}
    champion = rows["Boosted scorecard, all inputs"]
    assert champion[0] == "Champion"
    assert 0.335 <= champion[1] <= 0.365 and 0.350 <= champion[2] <= 0.380
    assert champion[4] == 1                                   # the champion was still first on the test year
    assert rows["Credit score alone"][3] == rows["Credit score alone"][4] == 6


def test_tree_counts_were_chosen_without_validation_or_test_loans(champ):
    rows = champ.execute(
        "SELECT fit, rows_fit, rows_early_stop, early_stop_window, trees, rows_final_fit FROM training_log"
    ).fetchall()
    assert len(rows) == 3
    for fit, rows_fit, rows_early_stop, window, trees, rows_final_fit in rows:
        assert 50 <= trees < 6000, fit                         # early stopping actually stopped
        if fit.startswith("Contest"):
            # the contest models never saw the validation quarter
            assert (rows_fit, rows_early_stop, window, rows_final_fit) == (
                INNER_FIT_LOANS, INNER_STOP_LOANS, "2014-Q3", FIT_LOANS), fit
        else:
            # the final champion uses all training loans and no test loan
            assert (rows_fit, rows_early_stop, window, rows_final_fit) == (
                FIT_LOANS, VALIDATION_LOANS, "2014-Q4", TRAIN_LOANS), fit


# ---- the champion as a points table -----------------------------------------

def test_champion_inputs_are_approved_and_have_a_direction(champ):
    rows = champ.execute(
        "SELECT i.variable, i.direction, s.direction FROM inputs i LEFT JOIN selection s USING (variable)"
    ).fetchall()
    assert len(rows) >= 30
    for variable, direction, stage4_direction in rows:
        assert stage4_direction is not None, f"{variable} is not a Stage 4 input"
        assert direction == stage4_direction != "No pattern", variable


def test_points_table_is_well_formed(champ):
    assert champ.execute("SELECT count(*) FROM points WHERE variable = '(base points)'").fetchone()[0] == 1
    summary = champ.execute(
        """
        SELECT p.variable, min(p.points), max(p.points), i.max_points
        FROM points p JOIN inputs i USING (variable)
        GROUP BY p.variable, i.max_points
        """
    ).fetchall()
    for variable, lowest, highest, max_points in summary:
        assert lowest == 0, variable                           # the riskiest band earns nothing
        assert highest == pytest.approx(max_points), variable


def test_numeric_bands_join_up_and_move_one_way(champ):
    numeric = champ.execute(
        "SELECT variable, direction FROM inputs WHERE direction IN ('Higher is safer', 'Higher is riskier')"
    ).fetchall()
    for variable, direction in numeric:
        bands = champ.execute(
            "SELECT lower_edge, upper_edge, points FROM points "
            "WHERE variable = ? AND band <> 'Missing' ORDER BY band_order",
            [variable],
        ).fetchall()
        assert bands[0][0] is None and bands[-1][1] is None, variable
        for (_, upper, _), (next_lower, _, _) in zip(bands, bands[1:]):
            assert upper == next_lower, variable
        points = [band[2] for band in bands]
        expected = sorted(points) if direction == "Higher is safer" else sorted(points, reverse=True)
        assert points == expected, variable                    # a better value never earns fewer points


def test_score_is_base_plus_points(champ):
    columns = point_columns(champ)
    base = champ.execute("SELECT points FROM points WHERE variable = '(base points)'").fetchone()[0]
    total, ids, wrong_sum, wrong_rate = champ.execute(
        f"""
        SELECT count(*), count(DISTINCT id),
               count(*) FILTER (WHERE abs(score - ({base!r} + {' + '.join(columns)})) > 0.051),
               count(*) FILTER (WHERE abs(predicted_bad_rate
                                          - 1 / (1 + exp((score - {OFFSET!r}) / {FACTOR!r}))) > 1e-9)
        FROM champion_scores
        """
    ).fetchone()
    assert total == ids == TRAIN_LOANS + TEST_LOANS
    assert wrong_sum == 0 and wrong_rate == 0
    assert {f"pts_{row[0]}" for row in champ.execute("SELECT variable FROM inputs").fetchall()} == set(columns)
    assert CHAMPION_SQL.is_file()


def test_points_table_reproduces_every_numeric_input(champ):
    """Apply the published bands to the raw values and compare with the points the SQL gave."""
    numeric = [row[0] for row in champ.execute(
        "SELECT variable FROM inputs WHERE direction IN ('Higher is safer', 'Higher is riskier')"
    ).fetchall()]
    for variable in numeric:
        mismatches = champ.execute(
            f"""
            SELECT count(*)
            FROM champion_scores s
            JOIN db.model_features f USING (id)
            JOIN points p
              ON p.variable = '{variable}'
             AND CASE
                     WHEN f."{variable}" IS NULL THEN p.band = 'Missing'
                     ELSE p.band <> 'Missing'
                          AND (p.lower_edge IS NULL OR CAST(f."{variable}" AS FLOAT) >= CAST(p.lower_edge AS FLOAT))
                          AND (p.upper_edge IS NULL OR CAST(f."{variable}" AS FLOAT) < CAST(p.upper_edge AS FLOAT))
                 END
            WHERE abs(s.pts_{variable} - p.points) > 1e-9
            """
        ).fetchone()[0]
        assert mismatches == 0, variable


def test_points_table_agrees_with_the_fitted_model(champ):
    """The points are rounded and rare missing values are overridden, so allow a small gap."""
    typical, beyond = champ.execute(
        """
        SELECT avg(abs(c.predicted_bad_rate - m.model_predicted)),
               avg((abs(c.predicted_bad_rate - m.model_predicted) > 0.01)::INTEGER)
        FROM champion_scores c JOIN db.champion_model_check m USING (id)
        """
    ).fetchone()
    assert typical < 0.002
    assert beyond < 0.02


# ---- the champion against the scorecard and LendingClub ---------------------

def test_benchmark_rows_match_stage5_exactly(champ):
    here = champ.execute(
        "SELECT sample, replace(ranker, 'Simple scorecard', 'Scorecard'), loans, gini, ks FROM champion_validation "
        "WHERE ranker <> 'Champion' ORDER BY 1, 2"
    ).fetchall()
    stage5 = champ.execute("SELECT sample, ranker, loans, gini, ks FROM scorecard_validation ORDER BY 1, 2").fetchall()
    assert here == stage5 and len(here) == 6


def test_champion_findings_within_a_range(champ):
    gini = {(row[0], row[1]): row[2] for row in champ.execute(
        "SELECT sample, ranker, gini FROM champion_validation"
    ).fetchall()}
    champion = gini[("test", "Champion")]
    assert 0.350 <= champion <= 0.385
    assert champion > gini[("test", "Simple scorecard")]
    assert champion > gini[("test", "LendingClub sub-grade")]
    assert abs(gini[("train", "Champion")] - champion) < 0.02      # no sign of over-fitting


def test_champion_calibration(champ):
    for sample, loans in (("train", TRAIN_LOANS), ("test", TEST_LOANS)):
        rows = champ.execute(
            "SELECT decile, loans, actual_bad_rate_pct FROM calibration WHERE sample = ? ORDER BY decile", [sample]
        ).fetchall()
        assert [row[0] for row in rows] == list(range(1, 11))
        assert sum(row[1] for row in rows) == loans
        actual = [row[2] for row in rows]
        assert actual == sorted(actual, reverse=True), sample      # higher score, lower bad rate
    predicted, actual = champ.execute(
        "SELECT predicted_bad_rate_pct, bad_rate_pct FROM champion_validation "
        "WHERE sample = 'train' AND ranker = 'Champion'"
    ).fetchone()
    assert predicted == pytest.approx(actual, abs=0.3)
