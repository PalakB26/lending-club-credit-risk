"""Stage 3: describe the portfolio. Build the summary tables and README charts.

Run from the project root, after Stages 1 and 2:

    python src/run_stage3.py

Outputs
    reports/explore/*.csv      one summary table per question (read by Power BI)
    reports/figures/*.png      charts for the README
"""

import argparse
import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
EXPLORE_DIR = ROOT / "reports" / "explore"
FIGURES_DIR = ROOT / "reports" / "figures"

# Table in the database -> file name in reports/explore/
EXPORTS = {
    "explore_quarterly": "quarterly.csv",
    "explore_risk_by_characteristic": "risk_by_characteristic.csv",
    "explore_maturity_bias": "maturity_bias.csv",
    "explore_money_by_grade": "money_by_grade.csv",
    "explore_money_by_year": "money_by_year.csv",
    "explore_mix_shift": "mix_shift.csv",
    "explore_stability_index": "stability_index.csv",
    "explore_sample_averages": "sample_averages.csv",
}


def print_table(con: duckdb.DuckDBPyConnection, title: str, query: str) -> None:
    result = con.execute(query)
    headers = [column[0] for column in result.description]
    rows = [[("" if value is None else str(value)) for value in row] for row in result.fetchall()]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    print()
    print(title)
    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for row in rows:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(row, widths)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-charts", action="store_true", help="build the tables only")
    args = parser.parse_args()

    if not DB_PATH.is_file():
        raise SystemExit("Stage 1 database not found. Run `python src/run_stage1.py` first.")

    EXPLORE_DIR.mkdir(parents=True, exist_ok=True)
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(DB_PATH))
    started = time.time()

    print("Building summary tables ...")
    con.execute((SQL_DIR / "05_explore.sql").read_text(encoding="utf-8"))
    for table, file_name in EXPORTS.items():
        con.table(table).write_csv(str(EXPLORE_DIR / file_name))

    print_table(
        con,
        "Bad rate and return by grade, 2013-2015",
        "SELECT grade, loans, bad_rate_pct, avg_int_rate_pct, profit_musd, return_pct "
        "FROM explore_money_by_grade ORDER BY grade",
    )
    print_table(
        con,
        "Maturity bias: 36-month loans by issue year",
        "SELECT issue_year, loans, open_share_pct, apparent_bad_rate_pct "
        "FROM explore_maturity_bias ORDER BY issue_year",
    )
    print_table(
        con,
        "Training (2013-2014) against test (2015)",
        "SELECT * FROM explore_sample_averages",
    )
    print_table(
        con,
        "Population stability index, training against test",
        "SELECT * FROM explore_stability_index",
    )

    if not args.no_charts:
        import stage3_charts  # imported here so --no-charts works without matplotlib

        print()
        print("Drawing charts ...")
        for path in stage3_charts.draw_all(con, FIGURES_DIR):
            print(f"Wrote {path.relative_to(ROOT)}")

    print()
    print(f"Wrote {len(EXPORTS)} tables to {EXPLORE_DIR.relative_to(ROOT)}")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
