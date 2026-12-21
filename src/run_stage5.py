"""Stage 5: choose the model. Six deployable candidates, one champion.

Run from the project root, after Stages 1 to 4:

    python src/run_stage5.py

Steps
    1. Build the simple scorecard on all training loans: a logistic regression
       on the Stage 4 bands, scaled into points (src/scorecard_model.py).
    2. Run the contest: fit six deployable candidates on January 2013 to
       September 2014 and choose the champion by Gini on October to December
       2014 (src/champion.py, sql/10_challenger.sql).
    3. Refit the champion on all training loans and write it as a points table
       and as SQL (sql/11_champion_scorecard.sql).
    4. Test both on 2015 against LendingClub's grading (sql/09_validate.sql,
       sql/12_champion_validation.sql).

Step 2 takes most of the time. `--skip-contest` reuses the contest and
champion from the last run and rebuilds everything else.

Outputs
    reports/scorecard/     the simple scorecard: points, coefficients, validation, calibration
    reports/champion/      the contest, the champion's points table and its validation
    sql/08_score_loans.sql, sql/11_champion_scorecard.sql   generated: both scorecards as SQL
    Data/processed/loan_scores.parquet       simple scorecard: score and predicted bad rate per loan
    Data/processed/champion_scores.parquet   champion: score and predicted bad rate per loan
    reports/figures/model_contest.png, gini_comparison.png, calibration.png
"""

import argparse
import time
from pathlib import Path

import duckdb

import champion
import scorecard_model

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
PROCESSED_DIR = ROOT / "Data" / "processed"
SCORECARD_DIR = ROOT / "reports" / "scorecard"
CHAMPION_DIR = ROOT / "reports" / "champion"
FIGURES_DIR = ROOT / "reports" / "figures"

SCORECARD_EXPORTS = {
    "scorecard_points": "points_table.csv",
    "scorecard_coefficients": "coefficients.csv",
    "scorecard_scaling": "scaling.csv",
    "score_validation": "validation.csv",
    "score_calibration": "calibration.csv",
    "score_stability": "stability.csv",
    "score_distribution": "score_distribution.csv",
}
CHAMPION_EXPORTS = {
    "contest_results": "contest.csv",
    "champion_points": "champion_points.csv",
    "champion_inputs": "champion_inputs.csv",
    "champion_validation": "champion_validation.csv",
    "champion_calibration": "champion_calibration.csv",
    "boosted_training_log": "training_log.csv",
}
# Tables left behind by an earlier version of this stage.
OBSOLETE_TABLES = ["challenger_scores", "challenger_validation", "challenger_importance", "challenger_training_log"]


def run_sql_file(con: duckdb.DuckDBPyConnection, name: str) -> None:
    con.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def table_exists(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    query = "SELECT count(*) FROM information_schema.tables WHERE table_name = ?"
    return con.execute(query, [table]).fetchone()[0] > 0


def print_rows(con: duckdb.DuckDBPyConnection, title: str, query: str) -> None:
    result = con.execute(query)
    headers = [column[0] for column in result.description]
    rows = [[("" if value is None else str(value)) for value in row] for row in result.fetchall()]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    print()
    print(title)
    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for row in rows:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(row, widths)))


def build_simple_scorecard(con: duckdb.DuckDBPyConnection) -> None:
    """Step 1: the banded logistic regression on all training loans, scored and validated."""
    inputs, coefficients, errors, dropped = scorecard_model.fit_scorecard_model(con)
    scaling = scorecard_model.write_model_tables(con, inputs, coefficients, errors, dropped)
    con.execute(scorecard_model.write_scoring_sql(inputs, coefficients, scaling))
    run_sql_file(con, "09_validate.sql")
    print(f"  {len(inputs)} inputs in the model, {len(dropped)} dropped by the sign and significance check")


def run_contest_and_champion(con: duckdb.DuckDBPyConnection) -> None:
    """Steps 2 and 3: choose the champion on validation, then refit it on all training loans."""
    data = champion.Data(con)
    print("Step 2: fitting six candidates on January 2013 to September 2014 ...")
    risk, candidates, log = champion.run_contest(data)
    champion.store_contest(con, data, risk, candidates)
    run_sql_file(con, "10_challenger.sql")
    winner = con.execute("SELECT model FROM contest_results WHERE role = 'Champion'").fetchone()[0]

    print(f"Step 3: the champion on validation is '{winner}'. Refitting it on all training loans ...")
    log.append(champion.build_champion(con, data, winner))
    con.execute(
        "CREATE OR REPLACE TABLE boosted_training_log (fit VARCHAR, inputs INTEGER, rows_fit BIGINT, "
        "rows_early_stop BIGINT, early_stop_window VARCHAR, trees INTEGER, rows_final_fit BIGINT)"
    )
    con.executemany("INSERT INTO boosted_training_log VALUES (?, ?, ?, ?, ?, ?, ?)", log)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-contest", action="store_true",
                        help="reuse the contest and champion from the last run")
    parser.add_argument("--no-charts", action="store_true", help="build the tables only")
    args = parser.parse_args()

    if not DB_PATH.is_file():
        raise SystemExit("Stage 1 database not found. Run the earlier stages first.")

    for folder in (SCORECARD_DIR, CHAMPION_DIR, FIGURES_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    started = time.time()
    for table in OBSOLETE_TABLES:
        con.execute(f"DROP TABLE IF EXISTS {table}")

    print("Step 1: building the simple scorecard on all training loans ...")
    build_simple_scorecard(con)

    if args.skip_contest:
        if not (table_exists(con, "contest_results") and table_exists(con, "champion_scores")):
            raise SystemExit("No earlier contest found. Run once without --skip-contest.")
        print("Steps 2 and 3: reusing the contest and champion from the last run")
    else:
        run_contest_and_champion(con)

    print("Step 4: testing the champion and the simple scorecard against LendingClub ...")
    run_sql_file(con, "12_champion_validation.sql")

    for table, file_name in SCORECARD_EXPORTS.items():
        con.table(table).write_csv(str(SCORECARD_DIR / file_name))
    for table, file_name in CHAMPION_EXPORTS.items():
        con.table(table).write_csv(str(CHAMPION_DIR / file_name))
    con.table("loan_scores").write_parquet(str(PROCESSED_DIR / "loan_scores.parquet"))
    con.table("champion_scores").write_parquet(str(PROCESSED_DIR / "champion_scores.parquet"))

    print_rows(
        con,
        "The contest: fitted on Jan 2013 to Sep 2014, champion chosen on validation (Oct to Dec 2014)",
        "SELECT validation_rank AS val_rank, test_rank, model, role, inputs, gini_fit, gini_validation, gini_test "
        "FROM contest_results ORDER BY validation_rank",
    )
    print_rows(
        con,
        "Both models fitted on all of 2013-2014, against LendingClub's grading",
        "SELECT * FROM champion_validation",
    )
    print_rows(
        con,
        "Inputs that can move the champion's score the most (top 10)",
        "SELECT rank, variable, direction, max_points, in_simple_scorecard FROM champion_inputs WHERE rank <= 10",
    )
    print_rows(
        con,
        "Champion calibration on test (2015) by score decile",
        "SELECT decile, lowest_score, highest_score, predicted_bad_rate_pct, actual_bad_rate_pct "
        "FROM champion_calibration WHERE sample = 'test' ORDER BY decile",
    )
    typical, beyond = con.execute(
        "SELECT avg(abs(c.predicted_bad_rate - m.model_predicted)), "
        "100.0 * avg((abs(c.predicted_bad_rate - m.model_predicted) > 0.01)::INTEGER) "
        "FROM champion_scores c JOIN champion_model_check m USING (id)"
    ).fetchone()
    print()
    print(f"Champion points table against the fitted model's own predicted bad rate: average gap {typical:.5f}; "
          f"{beyond:.2f}% of loans differ by more than 0.01 (rounding, and the missing-value rule)")

    if not args.no_charts:
        import stage5_charts  # imported here so --no-charts works without matplotlib

        print()
        for path in stage5_charts.draw_all(con, FIGURES_DIR):
            print(f"Wrote {path.relative_to(ROOT)}")

    print(f"Wrote {len(SCORECARD_EXPORTS)} tables to {SCORECARD_DIR.relative_to(ROOT)}")
    print(f"Wrote {len(CHAMPION_EXPORTS)} tables to {CHAMPION_DIR.relative_to(ROOT)}")
    print(f"Wrote {scorecard_model.GENERATED_SQL.relative_to(ROOT)} and {champion.GENERATED_SQL.relative_to(ROOT)}")
    print("Wrote Data/processed/loan_scores.parquet and champion_scores.parquet")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
