"""Stage 4: bin the candidate inputs, measure them, and choose the scorecard inputs.

Run from the project root, after Stages 1 to 3:

    python src/run_stage4.py

What it does
    1. Builds the feature table (sql/06_features.sql).
    2. Fits bands for every input on the TRAINING sample only (src/binning.py).
    3. Calculates weight of evidence, information value and stability.
    4. Selects inputs with three rules, in this order:
         a. information value of at least 0.02 on training
         b. stability index below 0.10 between training and test
         c. correlation below 0.60 with every stronger input already selected
    5. Writes the bands as a SQL CASE statement per selected input
       (sql/07_model_woe.sql) and runs it to build the table for Stage 5.

The test sample's outcomes are never used to fit bands or to select inputs.
Rule (b) looks only at how the test applicants are spread across the bands,
which a lender can observe before any outcome is known.

Outputs
    reports/binning/binning_table.csv        every band of every input
    reports/binning/variable_selection.csv   kept or dropped, and why
    sql/07_model_woe.sql                     generated: the bands as SQL
    Data/processed/model_woe.parquet         keys + weight of evidence per selected input
    reports/figures/*.png                    two charts for the README
"""

import argparse
import time
from pathlib import Path

import duckdb
import numpy as np

import binning

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
BINNING_DIR = ROOT / "reports" / "binning"
FIGURES_DIR = ROOT / "reports" / "figures"
MODEL_WOE_PARQUET = ROOT / "Data" / "processed" / "model_woe.parquet"
GENERATED_SQL = SQL_DIR / "07_model_woe.sql"

KEY_COLUMNS = ["id", "issue_date", "issue_year", "sample", "is_bad"]
# Where each feature added in sql/06_features.sql comes from. Anything not
# listed here is a raw column carried over unchanged.
SOURCE = {
    "credit_score": "raw (fico_range_low, renamed)",
    "credit_history_months": "derived from earliest_cr_line",
    "emp_length_years": "derived from emp_length",
    "loan_to_income_pct": "derived from loan_amnt and annual_inc",
    "revol_bal_to_income_pct": "derived from revol_bal and annual_inc",
}

MIN_INFORMATION_VALUE = 0.02
MAX_STABILITY_INDEX = 0.10
MAX_CORRELATION = 0.60


def to_float(array) -> np.ndarray:
    """DuckDB returns a masked array where a column has NULLs; turn those into NaN."""
    if np.ma.isMaskedArray(array):
        return np.ma.filled(array.astype(float), np.nan)
    return np.asarray(array, dtype=float)


def to_objects(array) -> np.ndarray:
    if np.ma.isMaskedArray(array):
        array = np.ma.filled(array.astype(object), None)
    return np.asarray(array, dtype=object)


def same_order(train_rates: np.ndarray, test_rates: np.ndarray) -> bool:
    """Do the bands rank by bad rate the same way on test as on training?"""
    return bool((np.argsort(train_rates, kind="stable") == np.argsort(test_rates, kind="stable")).all())


def fit_all(con: duckdb.DuckDBPyConnection) -> list[dict]:
    """Fit bands for every input and return one result per input, strongest first."""
    columns = [
        (name, dtype) for name, dtype, *_ in con.execute("DESCRIBE model_features").fetchall()
        if name not in KEY_COLUMNS
    ]
    data = con.execute("SELECT * FROM model_features ORDER BY id").fetchnumpy()
    train = np.asarray(data["sample"]) == "train"
    test = ~train
    is_bad = np.asarray(data["is_bad"], dtype=float)

    results = []
    for name, dtype in columns:
        if dtype == "VARCHAR":
            values = to_objects(data[name])
            fitted = binning.fit_category(name, values[train], is_bad[train])
        else:
            values = to_float(data[name])
            fitted = binning.fit_numeric(name, values[train], is_bad[train])

        on_train = binning.band_table(fitted, values[train], is_bad[train])
        on_test = binning.band_table(fitted, values[test], is_bad[test])
        n_real = len(fitted.labels) - (1 if fitted.missing_has_own_band else 0)
        train_rates = on_train["bad"] / on_train["loans"]
        test_rates = on_test["bad"] / np.maximum(on_test["loans"], 1)

        results.append(
            {
                "name": name,
                "binning": fitted,
                "train": on_train,
                "test": on_test,
                "iv": float(np.nansum(on_train["iv_part"])) if len(fitted.labels) > 1 else 0.0,
                "psi": binning.stability_index(on_train["loans"], on_test["loans"]),
                "same_order_on_test": same_order(train_rates[:n_real], test_rates[:n_real]),
                # weight of evidence of every training loan, used for the correlation rule
                "woe_train": np.round(on_train["woe"], 6)[fitted.assign(values[train])],
            }
        )
    results.sort(key=lambda result: -result["iv"])
    return results


def select(results: list[dict]) -> None:
    """Apply the three rules in order of information value. Adds the decision to each result."""
    selected: list[dict] = []
    for result in results:
        result["closest"], result["correlation"] = None, None
        fitted = result["binning"]
        if len(fitted.labels) < 2:
            result["decision"], result["reason"] = "dropped", "No pattern: every value fell into one band"
        elif result["iv"] < MIN_INFORMATION_VALUE:
            result["decision"] = "dropped"
            result["reason"] = f"Information value {result['iv']:.4f} is below {MIN_INFORMATION_VALUE}"
        elif result["psi"] >= MAX_STABILITY_INDEX:
            result["decision"] = "dropped"
            result["reason"] = f"Stability index {result['psi']:.4f} is {MAX_STABILITY_INDEX} or more"
        else:
            if selected:
                correlations = [
                    abs(float(np.corrcoef(result["woe_train"], other["woe_train"])[0, 1])) for other in selected
                ]
                strongest = int(np.argmax(correlations))
                result["closest"] = selected[strongest]["name"]
                result["correlation"] = correlations[strongest]
            if result["correlation"] is not None and result["correlation"] >= MAX_CORRELATION:
                result["decision"] = "dropped"
                result["reason"] = (
                    f"Correlation {result['correlation']:.2f} with {result['closest']}, "
                    "which has a higher information value"
                )
            else:
                result["decision"], result["reason"] = "selected", "Meets all three rules"
                selected.append(result)


def write_tables(con: duckdb.DuckDBPyConnection, results: list[dict]) -> None:
    con.execute(
        """
        CREATE OR REPLACE TABLE binning_table (
            variable VARCHAR, selected VARCHAR, band_order INTEGER, band VARCHAR,
            lower_edge DOUBLE, upper_edge DOUBLE, members VARCHAR,
            loans_train BIGINT, bad_train BIGINT, bad_rate_train_pct DOUBLE, share_train_pct DOUBLE,
            good_share_pct DOUBLE, bad_share_pct DOUBLE, woe DOUBLE, iv_part DOUBLE,
            loans_test BIGINT, bad_rate_test_pct DOUBLE, share_test_pct DOUBLE
        )
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TABLE variable_selection (
            rank_by_iv INTEGER, variable VARCHAR, source VARCHAR, kind VARCHAR, bands INTEGER,
            direction VARCHAR, missing_values VARCHAR, information_value DOUBLE, stability_index DOUBLE,
            same_order_on_test VARCHAR, closest_selected VARCHAR, correlation DOUBLE,
            decision VARCHAR, reason VARCHAR
        )
        """
    )
    band_rows, selection_rows = [], []
    for rank, result in enumerate(results, start=1):
        fitted, train, test = result["binning"], result["train"], result["test"]
        for band, label in enumerate(fitted.labels):
            lower, upper = fitted.lower_upper(band)
            if fitted.kind == "category":
                members = ", ".join(fitted.members[band])
            elif label == binning.MISSING_LABEL:
                members = "missing values"
            else:
                members = None
            band_rows.append(
                [
                    result["name"], "yes" if result["decision"] == "selected" else "no", band + 1, label,
                    lower, upper, members,
                    int(train["loans"][band]), int(train["bad"][band]),
                    round(100.0 * train["bad"][band] / train["loans"][band], 2),
                    round(100.0 * train["loans"][band] / train["loans"].sum(), 2),
                    round(100.0 * train["good_share"][band], 2), round(100.0 * train["bad_share"][band], 2),
                    round(float(train["woe"][band]), 6), round(float(train["iv_part"][band]), 6),
                    int(test["loans"][band]),
                    round(100.0 * test["bad"][band] / max(test["loans"][band], 1), 2),
                    round(100.0 * test["loans"][band] / test["loans"].sum(), 2),
                ]
            )
        if fitted.kind == "category":
            missing = f"Unseen categories go to: {fitted.labels[fitted.missing_band]}"
        elif fitted.missing_has_own_band:
            missing = "Own band"
        else:
            missing = f"Treated as the riskiest band: {fitted.labels[fitted.missing_band]}"
        selection_rows.append(
            [
                rank, result["name"], SOURCE.get(result["name"], "raw"), fitted.kind,
                len(fitted.labels), fitted.direction, missing,
                round(result["iv"], 4), round(result["psi"], 4),
                "yes" if result["same_order_on_test"] else "no",
                result["closest"], None if result["correlation"] is None else round(result["correlation"], 3),
                result["decision"], result["reason"],
            ]
        )
    con.executemany(f"INSERT INTO binning_table VALUES ({', '.join('?' * 18)})", band_rows)
    con.executemany(f"INSERT INTO variable_selection VALUES ({', '.join('?' * 14)})", selection_rows)


def case_expression(result: dict) -> str:
    """The bands of one input as a SQL CASE that returns its weight of evidence."""
    fitted = result["binning"]
    woe = [f"{value:.6f}" for value in np.round(result["train"]["woe"], 6)]
    name = result["name"]
    lines = ["    CAST(CASE"]
    if fitted.kind == "number":
        lines.append(f'        WHEN "{name}" IS NULL THEN {woe[fitted.missing_band]}')
        for band, edge in enumerate(fitted.edges):
            lines.append(f'        WHEN "{name}" <= {edge!r} THEN {woe[band]}')
        lines.append(f"        ELSE {woe[len(fitted.edges)]}")
    else:
        for band, members in enumerate(fitted.members):
            quoted = ", ".join("'" + member.replace("'", "''") + "'" for member in members)
            lines.append(f'        WHEN "{name}" IN ({quoted}) THEN {woe[band]}')
        lines.append(f"        ELSE {woe[fitted.missing_band]}")
    lines.append(f"    END AS DOUBLE) AS woe_{name}")
    return "\n".join(lines)


def write_model_woe_sql(results: list[dict]) -> str:
    selected = [result for result in results if result["decision"] == "selected"]
    header = (
        "-- GENERATED by src/run_stage4.py. Do not edit by hand: re-run Stage 4 instead.\n"
        "--\n"
        "-- Each selected input is replaced by the weight of evidence of the band its\n"
        "-- value falls in. The bands and values come from reports/binning/binning_table.csv,\n"
        "-- fitted on the training sample only. Missing values and unseen categories are\n"
        "-- handled by the first WHEN or the ELSE of each CASE.\n\n"
    )
    body = (
        "CREATE OR REPLACE TABLE model_woe AS\nSELECT\n    "
        + ",\n    ".join(KEY_COLUMNS)
        + ",\n"
        + ",\n".join(case_expression(result) for result in selected)
        + "\nFROM model_features;\n"
    )
    GENERATED_SQL.write_text(header + body, encoding="utf-8")
    return header + body


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-charts", action="store_true", help="build the tables only")
    args = parser.parse_args()

    if not DB_PATH.is_file():
        raise SystemExit("Stage 1 database not found. Run the earlier stages first.")

    BINNING_DIR.mkdir(parents=True, exist_ok=True)
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    started = time.time()

    print("Building feature table ...")
    con.execute((SQL_DIR / "06_features.sql").read_text(encoding="utf-8"))

    print("Fitting bands on the training sample ...")
    results = fit_all(con)
    select(results)
    write_tables(con, results)

    print("Applying the bands in SQL ...")
    con.execute(write_model_woe_sql(results))

    con.table("binning_table").write_csv(str(BINNING_DIR / "binning_table.csv"))
    con.table("variable_selection").write_csv(str(BINNING_DIR / "variable_selection.csv"))
    con.table("model_woe").write_parquet(str(MODEL_WOE_PARQUET))

    print()
    print(f"{'rank':<5}{'input':<30}{'IV':>8}{'PSI':>8}  {'decision':<9} reason")
    for rank, result in enumerate(results, start=1):
        if result["iv"] < 0.01:
            break
        print(
            f"{rank:<5}{result['name']:<30}{result['iv']:>8.4f}{result['psi']:>8.4f}  "
            f"{result['decision']:<9} {result['reason']}"
        )
    n_selected = sum(result["decision"] == "selected" for result in results)
    print(f"({len(results)} inputs binned; those with an information value under 0.01 are not listed)")
    print()
    print(f"Selected {n_selected} of {len(results)} inputs")

    if not args.no_charts:
        import stage4_charts  # imported here so --no-charts works without matplotlib

        for path in stage4_charts.draw_all(con, FIGURES_DIR):
            print(f"Wrote {path.relative_to(ROOT)}")

    print(f"Wrote {(BINNING_DIR / 'binning_table.csv').relative_to(ROOT)}")
    print(f"Wrote {(BINNING_DIR / 'variable_selection.csv').relative_to(ROOT)}")
    print(f"Wrote {GENERATED_SQL.relative_to(ROOT)}")
    print(f"Wrote {MODEL_WOE_PARQUET.relative_to(ROOT)}")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
