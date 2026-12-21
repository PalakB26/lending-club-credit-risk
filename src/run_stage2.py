"""Stage 2: leakage audit. Build the column register and the model input table.

Run from the project root, after Stage 1:

    python src/run_stage2.py

Inputs
    config/column_labels.csv             hand-assigned label for each raw column
    Data/processed/lending_club.duckdb   loans_base from Stage 1

Outputs
    reports/column_register.csv          label, reason and data profile per column
    Data/processed/model_input.parquet   keys + the columns allowed as model inputs
"""

import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
PROCESSED_DIR = ROOT / "Data" / "processed"
REPORTS_DIR = ROOT / "reports"

LABELS_CSV = ROOT / "config" / "column_labels.csv"
DB_PATH = PROCESSED_DIR / "lending_club.duckdb"
REGISTER_CSV = REPORTS_DIR / "column_register.csv"
MODEL_INPUT_PARQUET = PROCESSED_DIR / "model_input.parquet"

# Columns Stage 1 added to the base table. They are keys, not raw columns.
DERIVED_COLUMNS = ["issue_date", "issue_year", "issue_quarter", "term_months", "is_bad", "sample"]

VALID_LABELS = {"application", "outcome", "lender_decision", "unusable"}
VALID_DTYPES = {"number", "category", "date", "text"}

# Below this fill rate (% of the training sample) a single-column Gini is noise.
MIN_FILL_FOR_GINI = 5.0

# How each dtype is cast when a column goes into the model input table.
CAST_BY_DTYPE = {
    "number": 'CAST("{c}" AS DOUBLE) AS "{c}"',
    "category": 'trim("{c}") AS "{c}"',
    "date": "CAST(strptime(\"{c}\", '%b-%Y') AS DATE) AS \"{c}\"",
}


def read_sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def load_labels(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Load the hand-assigned labels and check them against the base table."""
    con.execute(
        "CREATE OR REPLACE TABLE column_labels AS "
        "SELECT * FROM read_csv(?, header = true, all_varchar = true)",
        [LABELS_CSV.as_posix()],
    )
    labels = con.execute(
        "SELECT \"column\", label, use_in_model, dtype, missing_is_informative FROM column_labels"
    ).fetchall()

    base_columns = [
        row[0] for row in con.execute("DESCRIBE loans_base").fetchall() if row[0] not in DERIVED_COLUMNS
    ]
    labelled = [row[0] for row in labels]

    problems = []
    if len(labelled) != len(set(labelled)):
        problems.append("a column is labelled more than once")
    if missing := sorted(set(base_columns) - set(labelled)):
        problems.append(f"columns with no label: {missing}")
    if unknown := sorted(set(labelled) - set(base_columns)):
        problems.append(f"labels for columns not in loans_base: {unknown}")
    for column, label, use, dtype, informative in labels:
        if label not in VALID_LABELS:
            problems.append(f"{column}: unknown label '{label}'")
        if dtype not in VALID_DTYPES:
            problems.append(f"{column}: unknown dtype '{dtype}'")
        if use not in {"yes", "no"} or informative not in {"yes", "no"}:
            problems.append(f"{column}: use_in_model and missing_is_informative must be yes or no")
        if use == "yes" and label != "application":
            problems.append(f"{column}: only application columns may be model inputs")
        if use == "yes" and dtype not in CAST_BY_DTYPE:
            problems.append(f"{column}: dtype '{dtype}' cannot be a model input")
    if problems:
        raise SystemExit("config/column_labels.csv is not valid:\n  " + "\n  ".join(problems))

    # Keep the base table's column order.
    order = {column: position for position, column in enumerate(base_columns)}
    return sorted(labels, key=lambda row: order[row[0]])


def build_register(con: duckdb.DuckDBPyConnection, labels: list[tuple]) -> None:
    """Profile every raw column and join the result to its label."""
    template = read_sql("03_column_profile.sql")
    con.execute(
        """
        CREATE OR REPLACE TABLE column_profile (
            position INTEGER, "column" VARCHAR, fill_pct_train DOUBLE, fill_pct_test DOUBLE,
            n_distinct BIGINT, gini_alone DOUBLE
        )
        """
    )
    for position, (column, label, _use, dtype, _informative) in enumerate(labels, start=1):
        fill_train, fill_test, n_distinct, n_not_numeric, gini = con.execute(
            template.format(column=column)
        ).fetchone()
        # A single-column Gini only means something for a fully numeric column
        # with more than one value that is filled for a real share of the
        # training sample. Identifiers are skipped.
        if (
            dtype != "number"
            or label == "unusable"
            or n_not_numeric > 0
            or n_distinct < 2
            or fill_train < MIN_FILL_FOR_GINI
        ):
            gini = None
        con.execute(
            "INSERT INTO column_profile VALUES (?, ?, ?, ?, ?, ?)",
            [position, column, fill_train, fill_test, n_distinct, gini],
        )

    con.execute(
        """
        CREATE OR REPLACE TABLE column_register AS
        SELECT
            p.position,
            p."column",
            l.label,
            l.use_in_model,
            l.dtype,
            l.missing_is_informative,
            p.fill_pct_train,
            p.fill_pct_test,
            p.n_distinct,
            p.gini_alone,
            l.reason
        FROM column_profile p
        JOIN column_labels l USING ("column")
        ORDER BY p.position
        """
    )
    con.execute("DROP TABLE column_profile")


def build_model_input(con: duckdb.DuckDBPyConnection, labels: list[tuple]) -> None:
    """Create model_input from the columns marked use_in_model = yes."""
    expressions = [
        CAST_BY_DTYPE[dtype].format(c=column)
        for column, _label, use, dtype, _informative in labels
        if use == "yes"
    ]
    con.execute(read_sql("04_model_input.sql").format(input_columns=",\n    ".join(expressions)))


def main() -> None:
    if not DB_PATH.is_file():
        raise SystemExit("Stage 1 database not found. Run `python src/run_stage1.py` first.")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    started = time.time()

    labels = load_labels(con)
    print(f"Profiling {len(labels)} columns ...")
    build_register(con, labels)
    print("Building model input table ...")
    build_model_input(con, labels)

    con.table("column_register").write_csv(str(REGISTER_CSV))
    con.table("model_input").write_parquet(str(MODEL_INPUT_PARQUET))

    print()
    print(f"{'label':<18}{'use_in_model':<14}{'columns':>8}")
    summary = con.execute(
        "SELECT label, use_in_model, count(*) FROM column_register GROUP BY ALL ORDER BY 1, 2 DESC"
    ).fetchall()
    for label, use, n in summary:
        print(f"{label:<18}{use:<14}{n:>8}")

    print()
    print("Strongest single columns in the training sample (gini_alone):")
    top = con.execute(
        "SELECT \"column\", label, use_in_model, gini_alone FROM column_register "
        "WHERE gini_alone IS NOT NULL ORDER BY gini_alone DESC LIMIT 12"
    ).fetchall()
    for column, label, use, gini in top:
        print(f"  {gini:5.3f}  {column:<28}{label:<17}{'input' if use == 'yes' else ''}")

    n_rows, n_cols = con.execute(
        "SELECT (SELECT count(*) FROM model_input), "
        "(SELECT count(*) FROM information_schema.columns WHERE table_name = 'model_input')"
    ).fetchone()
    print()
    print(f"model_input: {n_rows:,} loans, {n_cols} columns")
    print(f"Wrote {REGISTER_CSV.relative_to(ROOT)}")
    print(f"Wrote {MODEL_INPUT_PARQUET.relative_to(ROOT)}")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
