"""Stage 1: load the raw LendingClub file and build the in-scope base loan table.

Run from the project root:

    python src/run_stage1.py

Outputs
    Data/processed/lending_club.duckdb   raw_accepted, scope_waterfall, loans_base
    Data/processed/loans_base.parquet    one row per in-scope loan
    reports/scope_waterfall.csv          row count after each scope filter
"""

import argparse
import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
PROCESSED_DIR = ROOT / "Data" / "processed"
REPORTS_DIR = ROOT / "reports"

DEFAULT_RAW = ROOT / "Data" / "accepted_2007_to_2018Q4.csv.gz"
DB_PATH = PROCESSED_DIR / "lending_club.duckdb"
BASE_PARQUET = PROCESSED_DIR / "loans_base.parquet"
WATERFALL_CSV = REPORTS_DIR / "scope_waterfall.csv"


def run_sql_file(con: duckdb.DuckDBPyConnection, name: str) -> None:
    """Execute every statement in sql/<name>."""
    con.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def table_exists(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    query = "SELECT count(*) FROM information_schema.tables WHERE table_name = ?"
    return con.execute(query, [table]).fetchone()[0] > 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--raw",
        type=Path,
        default=DEFAULT_RAW,
        help="path to the accepted-loans file (.csv or .csv.gz)",
    )
    parser.add_argument(
        "--reuse-raw",
        action="store_true",
        help="skip reloading the raw file if raw_accepted already exists",
    )
    args = parser.parse_args()

    if not args.raw.is_file():
        raise SystemExit(f"Raw file not found: {args.raw}")

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(DB_PATH))
    started = time.time()

    if args.reuse_raw and table_exists(con, "raw_accepted"):
        print("Reusing existing raw_accepted table")
    else:
        print(f"Loading {args.raw.name} ...")
        con.execute("SET VARIABLE raw_path = ?", [args.raw.as_posix()])
        run_sql_file(con, "01_load_raw.sql")

    print("Applying scope filters ...")
    run_sql_file(con, "02_scope.sql")

    con.table("loans_base").write_parquet(str(BASE_PARQUET))
    con.table("scope_waterfall").write_csv(str(WATERFALL_CSV))

    print()
    print(f"{'step':<5}{'filter':<38}{'rows_left':>12}{'rows_dropped':>14}")
    rows = con.execute("SELECT * FROM scope_waterfall ORDER BY step").fetchall()
    for step, label, rows_left, rows_dropped in rows:
        dropped = "" if rows_dropped is None else f"{rows_dropped:,}"
        print(f"{step:<5}{label:<38}{rows_left:>12,}{dropped:>14}")

    n_loans, n_bad = con.execute(
        "SELECT count(*), sum(is_bad) FROM loans_base"
    ).fetchone()
    print()
    print(f"loans_base: {n_loans:,} loans, {n_bad:,} bad ({n_bad / n_loans:.2%})")
    print(f"Wrote {BASE_PARQUET.relative_to(ROOT)}")
    print(f"Wrote {WATERFALL_CSV.relative_to(ROOT)}")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
