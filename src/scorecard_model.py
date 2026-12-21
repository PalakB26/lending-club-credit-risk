"""The simple scorecard: a logistic regression on banded inputs, scaled into points.

Used by src/run_stage5.py and src/champion.py.

    1. Fit a logistic regression on the TRAINING sample, using the
       weight-of-evidence inputs selected in Stage 4. No penalty is applied, so
       the coefficients are plain maximum-likelihood estimates.
    2. Drop any input whose coefficient has the wrong sign or is not
       significant, one at a time, and refit.
    3. Scale the model into points: 600 points at odds of 20 good loans to
       1 bad, and 20 points to double the odds.
    4. Write the scoring as SQL (sql/08_score_loans.sql).
"""

import math
from pathlib import Path

import duckdb
import numpy as np
from sklearn.linear_model import LogisticRegression

ROOT = Path(__file__).resolve().parents[1]
GENERATED_SQL = ROOT / "sql" / "08_score_loans.sql"

KEY_COLUMNS = ["id", "issue_date", "issue_year", "sample", "is_bad"]

# Scaling convention.
BASE_SCORE = 600            # the score given to a loan at the base odds
BASE_ODDS = 20              # 20 good loans to 1 bad
POINTS_TO_DOUBLE_ODDS = 20  # each extra 20 points doubles the odds of a good loan

# A coefficient must be negative (higher weight of evidence = safer = lower
# chance of going bad) and significant at this level to stay in the model.
MAX_P_VALUE = 0.01


def fit_logistic(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unpenalised logistic regression. Returns (coefficients, standard errors), intercept first."""
    model = LogisticRegression(C=np.inf, solver="newton-cholesky", tol=1e-10, max_iter=200)
    model.fit(x, y)
    coefficients = np.concatenate([model.intercept_, model.coef_[0]])

    # Standard errors from the information matrix X'WX, where W = p(1 - p).
    design = np.column_stack([np.ones(len(y)), x])
    p = 1.0 / (1.0 + np.exp(-design @ coefficients))
    information = design.T @ (design * (p * (1.0 - p))[:, None])
    standard_errors = np.sqrt(np.diag(np.linalg.inv(information)))
    return coefficients, standard_errors


def p_value(z: float) -> float:
    """Two-sided p-value of a z statistic."""
    return math.erfc(abs(z) / math.sqrt(2.0))


def fit_scorecard_model(con: duckdb.DuckDBPyConnection) -> tuple[list[str], np.ndarray, np.ndarray, list[tuple]]:
    """Fit on training, dropping failed inputs one at a time. Returns inputs, coefficients, errors, drops."""
    inputs = [
        name[len("woe_"):] for name, *_ in con.execute("DESCRIBE model_woe").fetchall()
        if name.startswith("woe_")
    ]
    data = con.execute("SELECT * FROM model_woe WHERE sample = 'train' ORDER BY id").fetchnumpy()
    y = np.asarray(data["is_bad"], dtype=int)
    dropped: list[tuple] = []

    while True:
        x = np.column_stack([np.asarray(data[f"woe_{name}"], dtype=float) for name in inputs])
        coefficients, errors = fit_logistic(x, y)
        failures = []
        for name, coefficient, error in zip(inputs, coefficients[1:], errors[1:]):
            p = p_value(coefficient / error)
            if coefficient >= 0:
                failures.append((1.0, name, f"Coefficient {coefficient:+.3f} has the wrong sign"))
            elif p > MAX_P_VALUE:
                failures.append((p, name, f"Not significant (p = {p:.3f})"))
        if not failures:
            return inputs, coefficients, errors, dropped
        _, worst, reason = max(failures)
        dropped.append((worst, reason))
        inputs = [name for name in inputs if name != worst]


def write_model_tables(con, inputs, coefficients, errors, dropped) -> dict[str, float]:
    """Store the coefficients, the scaling and the points table. Returns the scaling numbers."""
    factor = POINTS_TO_DOUBLE_ODDS / math.log(2.0)
    offset = BASE_SCORE - factor * math.log(BASE_ODDS)
    intercept = float(coefficients[0])
    # Score = offset + factor * ln(odds of good) = offset - factor * (intercept + sum of coef * woe).
    # The constant part is shared equally between the inputs so every band has its own points.
    per_input = (offset - factor * intercept) / len(inputs)

    con.execute(
        """
        CREATE OR REPLACE TABLE scorecard_coefficients (
            term VARCHAR, coefficient DOUBLE, std_error DOUBLE, z_value DOUBLE, p_value DOUBLE,
            information_value DOUBLE, status VARCHAR
        )
        """
    )
    iv = dict(con.execute("SELECT variable, information_value FROM variable_selection").fetchall())
    rows = [["(intercept)", intercept, float(errors[0]), intercept / float(errors[0]),
             p_value(intercept / float(errors[0])), None, "in model"]]
    for name, coefficient, error in zip(inputs, coefficients[1:], errors[1:]):
        z = float(coefficient / error)
        rows.append([name, float(coefficient), float(error), z, p_value(z), iv[name], "in model"])
    for name, reason in dropped:
        rows.append([name, None, None, None, None, iv[name], f"dropped: {reason}"])
    con.executemany("INSERT INTO scorecard_coefficients VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    scaling = {
        "base_score": BASE_SCORE,
        "base_odds_good_to_bad": BASE_ODDS,
        "points_to_double_odds": POINTS_TO_DOUBLE_ODDS,
        "factor": factor,
        "offset": offset,
        "intercept": intercept,
        "inputs": len(inputs),
        "points_shared_per_input": per_input,
    }
    con.execute("CREATE OR REPLACE TABLE scorecard_scaling (parameter VARCHAR, value DOUBLE)")
    con.executemany("INSERT INTO scorecard_scaling VALUES (?, ?)", [[k, float(v)] for k, v in scaling.items()])

    # Points per band = shared constant - factor * coefficient * weight of evidence, rounded.
    con.execute(
        f"""
        CREATE OR REPLACE TABLE scorecard_points AS
        SELECT
            c.term                                                        AS variable,
            b.band_order,
            b.band,
            b.lower_edge,
            b.upper_edge,
            b.loans_train,
            b.bad_rate_train_pct,
            b.woe,
            c.coefficient,
            CAST(round({per_input!r} - {factor!r} * c.coefficient * b.woe) AS INTEGER) AS points
        FROM scorecard_coefficients c
        JOIN binning_table b ON b.variable = c.term
        WHERE c.status = 'in model'
        ORDER BY (SELECT rank_by_iv FROM variable_selection v WHERE v.variable = c.term), b.band_order
        """
    )
    return scaling


def write_scoring_sql(inputs: list[str], coefficients: np.ndarray, scaling: dict[str, float]) -> str:
    """The scorecard as one SQL statement over the weight-of-evidence table."""
    factor, per_input, intercept = scaling["factor"], scaling["points_shared_per_input"], scaling["intercept"]
    point_lines = [
        f"        CAST(round({per_input!r} - {factor!r} * {float(c)!r} * woe_{name}) AS INTEGER) AS pts_{name}"
        for name, c in zip(inputs, coefficients[1:])
    ]
    logit_terms = "\n            ".join(f"+ {float(c)!r} * woe_{name}" for name, c in zip(inputs, coefficients[1:]))
    sql = (
        "-- GENERATED by src/run_stage5.py. Do not edit by hand: re-run Stage 5 instead.\n"
        "--\n"
        "-- The scorecard applied to every loan in model_woe (built by sql/07_model_woe.sql).\n"
        "--   points per input   = shared constant - factor * coefficient * weight of evidence, rounded\n"
        "--   score              = sum of the points; higher is safer\n"
        "--   predicted_bad_rate = 1 / (1 + exp(-(intercept + sum of coefficient * weight of evidence)))\n"
        f"-- Scaling: {BASE_SCORE} points at odds of {BASE_ODDS} good to 1 bad; "
        f"{POINTS_TO_DOUBLE_ODDS} points double the odds.\n\n"
        "CREATE OR REPLACE TABLE loan_scores AS\n"
        "WITH points AS (\n"
        "    SELECT\n"
        "        " + ",\n        ".join(KEY_COLUMNS) + ",\n"
        + ",\n".join(point_lines) + ",\n"
        "        1.0 / (1.0 + exp(-(\n"
        f"            {intercept!r}\n"
        f"            {logit_terms}\n"
        "        ))) AS predicted_bad_rate\n"
        "    FROM model_woe\n"
        ")\n"
        "SELECT\n"
        "    " + ",\n    ".join(KEY_COLUMNS) + ",\n"
        "    " + "\n    + ".join(f"pts_{name}" for name in inputs) + " AS score,\n"
        "    predicted_bad_rate,\n"
        "    " + ",\n    ".join(f"pts_{name}" for name in inputs) + "\n"
        "FROM points;\n"
    )
    GENERATED_SQL.write_text(sql, encoding="utf-8")
    return sql

