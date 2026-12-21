"""Champion and challengers: which deployable model ranks risk best?

Used by src/run_stage5.py.

Only models a lender could deploy are candidates. A candidate must give exact
reasons for a decision, never score a better value worse, and output a
predicted bad rate. Six candidates qualify:

    Credit score alone                    one banded input; the floor
    Scorecard                             banded logistic regression (Stage 4 bands)
    Plain logistic regression             the scorecard's inputs as raw values
    Shallow decision tree                 at most 16 end groups, direction fixed per input
    Boosted scorecard, scorecard inputs   boosting with one input per tree, direction fixed
    Boosted scorecard, all inputs         the same on every input that has a direction

How the champion is chosen
    fit          January 2013 to September 2014   every candidate is fitted here
    validation   October to December 2014         the champion is the best Gini here
    test         2015                             looked at once, after the choice

The champion is then refitted on all training loans (2013-2014) and turned
into a points table and SQL (sql/11_champion_scorecard.sql).
"""

from pathlib import Path

import duckdb
import numpy as np
from xgboost import XGBClassifier

import binning
import boosted_scorecard as boosted
import run_stage4 as stage4
import scorecard_model as scorecard

ROOT = Path(__file__).resolve().parents[1]
GENERATED_SQL = ROOT / "sql" / "11_champion_scorecard.sql"

KEY_COLUMNS = ["id", "issue_date", "issue_year", "sample", "is_bad"]

VALIDATION_FROM = np.datetime64("2014-10-01")   # validation = training loans from this date
INNER_STOP_FROM = np.datetime64("2014-07-01")   # inside the fit window, the last quarter picks the tree count

# Preparation for the plain logistic regression: clip to these percentiles of
# the fit window, fill missing values with the median, then standardise.
CLIP_PERCENTILES = (1, 99)

TREE_DEPTH = 4            # at most 16 end groups
TREE_MIN_CHILD_WEIGHT = 100


class Data:
    """The feature table in memory, with the row sets used in this stage."""

    def __init__(self, con: duckdb.DuckDBPyConnection):
        self.columns = [
            (name, dtype) for name, dtype, *_ in con.execute("DESCRIBE model_features").fetchall()
            if name not in KEY_COLUMNS
        ]
        raw = con.execute("SELECT * FROM model_features ORDER BY id").fetchnumpy()
        self.id = np.asarray(raw["id"], dtype=np.int64)
        self.is_bad = np.asarray(raw["is_bad"], dtype=float)
        issue_date = np.asarray(raw["issue_date"]).astype("datetime64[D]")
        self.train = np.asarray(raw["sample"]) == "train"
        self.test = ~self.train
        self.fit = self.train & (issue_date < VALIDATION_FROM)
        self.validation = self.train & ~self.fit
        self.inner_stop = self.fit & (issue_date >= INNER_STOP_FROM)
        self.inner_fit = self.fit & ~self.inner_stop
        self.everyone = np.ones(len(self.id), dtype=bool)
        self.kind = {name: ("category" if dtype == "VARCHAR" else "number") for name, dtype in self.columns}
        self.values = {
            name: (stage4.to_objects(raw[name]) if dtype == "VARCHAR" else stage4.to_float(raw[name]))
            for name, dtype in self.columns
        }

    def encoded(self, name: str, rows: np.ndarray) -> tuple[np.ndarray, dict[str, int] | None]:
        """Numbers as they are; a category as its rank by bad rate on `rows` (0 = safest).

        A category holding under 1% of `rows` is too small to rank reliably, so
        it is treated as missing, together with categories never seen in `rows`.
        """
        values = self.values[name]
        if self.kind[name] == "number":
            return values, None
        rates = {}
        for category in set(values[rows]) - {None}:
            members = rows & (values == category)
            if members.sum() >= binning.MIN_GROUP_SHARE * rows.sum():
                rates[category] = self.is_bad[members].mean()
        ranks = {c: position for position, c in enumerate(sorted(rates, key=rates.get))}
        return np.array([ranks.get(value, np.nan) for value in values], dtype=float), ranks


def bin_inputs(data: Data, fit_rows: np.ndarray, compare_rows: np.ndarray) -> list[dict]:
    """Stage 4's binning and selection rules, fitted on fit_rows only."""
    results = []
    for name, _dtype in data.columns:
        values = data.values[name]
        fitter = binning.fit_category if data.kind[name] == "category" else binning.fit_numeric
        fitted = fitter(name, values[fit_rows], data.is_bad[fit_rows])
        on_fit = binning.band_table(fitted, values[fit_rows], data.is_bad[fit_rows])
        on_compare = binning.band_table(fitted, values[compare_rows], data.is_bad[compare_rows])
        woe = np.round(on_fit["woe"], 6)
        results.append(
            {
                "name": name,
                "binning": fitted,
                "train": on_fit,
                "iv": float(np.nansum(on_fit["iv_part"])) if len(fitted.labels) > 1 else 0.0,
                "psi": binning.stability_index(on_fit["loans"], on_compare["loans"]),
                "woe_train": woe[fitted.assign(values[fit_rows])],
                "woe_all": woe[fitted.assign(values)],
            }
        )
    results.sort(key=lambda result: -result["iv"])
    stage4.select(results)
    return results


def fit_checked_logistic(columns: list[np.ndarray], names: list[str], y: np.ndarray, rows: np.ndarray):
    """Logistic regression with the scorecard's rule: drop wrong-signed or insignificant inputs one at a time."""
    names = list(names)
    columns = list(columns)
    while True:
        x = np.column_stack(columns)
        coefficients, errors = scorecard.fit_logistic(x[rows], y[rows].astype(int))
        failures = []
        for name, coefficient, error in zip(names, coefficients[1:], errors[1:]):
            p = scorecard.p_value(coefficient / error)
            if coefficient >= 0:
                failures.append((1.0, name))
            elif p > scorecard.MAX_P_VALUE:
                failures.append((p, name))
        if not failures:
            return names, coefficients[0] + x @ coefficients[1:]
        worst = max(failures)[1]
        keep = [i for i, name in enumerate(names) if name != worst]
        names, columns = [names[i] for i in keep], [columns[i] for i in keep]


def monotone_direction(direction: str) -> int:
    """+1 if a higher value means a higher bad rate, -1 if lower. Categories are ranked safest first."""
    return 1 if direction in ("Higher is riskier", "Category") else -1


def run_contest(data: Data) -> tuple[dict[str, np.ndarray], list[list], list[list]]:
    """Fit every candidate on the fit window. Returns risk per loan, candidate info and boosted-fit log."""
    y = data.is_bad
    bands = bin_inputs(data, data.fit, data.validation)
    by_name = {result["name"]: result for result in bands}
    risk: dict[str, np.ndarray] = {}
    candidates: list[list] = []
    log: list[list] = []

    # 1. Credit score alone: its bands, ordered by weight of evidence.
    risk["Credit score alone"] = -by_name["credit_score"]["woe_all"]
    candidates.append(["Credit score alone", 1, "One input in bands"])

    # 2. Scorecard: the Stage 4 selection rules and the logistic model, refitted on the fit window.
    chosen = [result for result in bands if result["decision"] == "selected"]
    scorecard_inputs, margin = fit_checked_logistic(
        [result["woe_all"] for result in chosen], [result["name"] for result in chosen], y, data.fit
    )
    risk["Scorecard"] = margin
    candidates.append(["Scorecard", len(scorecard_inputs), "Points table"])

    # 3. Plain logistic regression on the same inputs as raw values.
    raw = np.column_stack([data.encoded(name, data.fit)[0] for name in scorecard_inputs])
    low, high = np.nanpercentile(raw[data.fit], CLIP_PERCENTILES, axis=0)
    clipped = np.clip(raw, low, high)
    medians = np.nanmedian(clipped[data.fit], axis=0)
    filled = np.where(np.isnan(clipped), medians, clipped)
    standard = (filled - filled[data.fit].mean(axis=0)) / filled[data.fit].std(axis=0)
    coefficients, _ = scorecard.fit_logistic(standard[data.fit], y[data.fit].astype(int))
    risk["Plain logistic regression"] = coefficients[0] + standard @ coefficients[1:]
    candidates.append(["Plain logistic regression", len(scorecard_inputs), "One coefficient per input"])

    # Inputs for the tree-based candidates: every input whose bad rate moves in a known direction.
    usable = [result["name"] for result in bands if result["binning"].direction != "No pattern"]
    features = np.column_stack([data.encoded(name, data.fit)[0] for name in usable])
    monotone = tuple(monotone_direction(by_name[name]["binning"].direction) for name in usable)

    # 4. Shallow decision tree: one tree, each end group predicts its own bad rate on the fit window.
    tree = XGBClassifier(
        n_estimators=1, learning_rate=1.0, max_depth=TREE_DEPTH, min_child_weight=TREE_MIN_CHILD_WEIGHT,
        monotone_constraints=monotone, tree_method="hist", random_state=0,
    )
    tree.fit(features[data.fit], y[data.fit])
    leaf = np.asarray(tree.apply(features)).reshape(len(y), -1)[:, 0].astype(int)
    loans_in_leaf = np.bincount(leaf[data.fit], minlength=leaf.max() + 1)
    bad_in_leaf = np.bincount(leaf[data.fit], weights=y[data.fit], minlength=leaf.max() + 1)
    leaf_rate = np.where(loans_in_leaf > 0, bad_in_leaf / np.maximum(loans_in_leaf, 1), y[data.fit].mean())
    risk["Shallow decision tree"] = leaf_rate[leaf]
    candidates.append(["Shallow decision tree", len(usable), f"{int((loans_in_leaf > 0).sum())} rules"])

    # 5 and 6. Boosted scorecards. The tree count is chosen on 2014-Q3, inside the fit window.
    for label, names in (
        ("Boosted scorecard, scorecard inputs", scorecard_inputs),
        ("Boosted scorecard, all inputs", usable),
    ):
        index = [usable.index(name) for name in names]
        model, trees = boosted.fit_boosted(
            features[:, index], y, data.inner_fit, data.inner_stop, tuple(monotone[i] for i in index)
        )
        risk[label] = model.predict(features[:, index], output_margin=True).astype(float)
        candidates.append([label, len(names), "Points table"])
        log.append([f"Contest: {label}", len(names), int(data.inner_fit.sum()), int(data.inner_stop.sum()),
                    "2014-Q3", trees, int(data.fit.sum())])
    return risk, candidates, log


def store_contest(con, data: Data, risk: dict[str, np.ndarray], candidates: list[list]) -> None:
    split = np.where(data.fit, "fit", np.where(data.validation, "validation", "test")).astype(object)
    con.execute(
        "CREATE OR REPLACE TABLE contest_candidates (model VARCHAR, inputs INTEGER, how_it_explains VARCHAR)"
    )
    con.executemany("INSERT INTO contest_candidates VALUES (?, ?, ?)", candidates)
    con.execute(
        "CREATE OR REPLACE TABLE contest_predictions "
        "(id BIGINT, split VARCHAR, is_bad INTEGER, model VARCHAR, risk DOUBLE)"
    )
    for model, values in risk.items():
        con.register("contest_arrays", {"id": data.id, "split": split, "is_bad": data.is_bad.astype(np.int32),
                                        "risk": np.asarray(values, dtype=float)})
        con.execute("INSERT INTO contest_predictions SELECT id, split, is_bad, ?, risk FROM contest_arrays", [model])
        con.unregister("contest_arrays")


def build_champion(con, data: Data, champion: str) -> list:
    """Refit the champion on all training loans, read out its points table, and write it as SQL."""
    if not champion.startswith("Boosted scorecard"):
        raise SystemExit(
            f"The champion is '{champion}'. This stage only knows how to refit a boosted scorecard as the "
            "champion; the simple scorecard fitted on all training loans is already in reports/scorecard."
        )
    y = data.is_bad
    directions = dict(con.execute("SELECT variable, direction FROM variable_selection").fetchall())
    if champion == "Boosted scorecard, scorecard inputs":
        names = [row[0] for row in con.execute(
            "SELECT term FROM scorecard_coefficients WHERE status = 'in model' AND term <> '(intercept)'"
        ).fetchall()]
    else:
        names = [name for name, _ in data.columns if directions[name] != "No pattern"]

    encoded = [data.encoded(name, data.train) for name in names]
    features = np.column_stack([column for column, _ in encoded])
    monotone = tuple(monotone_direction(directions[name]) for name in names)
    # Tree count chosen on 2014-Q4, then refitted on all of 2013-2014.
    model, trees = boosted.fit_boosted(features, y, data.fit, data.validation, monotone)

    intercept, effects = boosted.read_effects(model, len(names))
    # Missing counts as "common" if at least 1% of training loans have no usable value.
    missing_is_common = [
        bool(np.isnan(features[data.train, j]).mean() >= binning.MIN_GROUP_SHARE) for j in range(len(names))
    ]
    base_points, tables = boosted.to_points(intercept, effects, missing_is_common)

    # The model's own prediction, kept to check the points table against.
    con.register("check_arrays", {"id": data.id, "model_predicted": model.predict_proba(features)[:, 1].astype(float)})
    con.execute("CREATE OR REPLACE TABLE champion_model_check AS SELECT * FROM check_arrays")
    con.unregister("check_arrays")

    in_scorecard = {row[0] for row in con.execute(
        "SELECT term FROM scorecard_coefficients WHERE status = 'in model'"
    ).fetchall()}
    con.execute(
        "CREATE OR REPLACE TABLE champion_points (variable VARCHAR, band_order INTEGER, band VARCHAR, "
        "lower_edge DOUBLE, upper_edge DOUBLE, points DOUBLE)"
    )
    con.execute(
        "CREATE OR REPLACE TABLE champion_inputs (variable VARCHAR, direction VARCHAR, bands INTEGER, "
        "max_points DOUBLE, missing_values VARCHAR, in_simple_scorecard VARCHAR)"
    )
    point_rows, input_rows, case_lines, used = [], [], [], []
    point_rows.append(["(base points)", 0, "Every loan starts here", None, None, base_points])
    for name, (_, ranks), table in zip(names, encoded, tables):
        highest = max([points for _, _, points in table["bands"]] + [table["missing_points"]])
        if highest == 0:
            continue   # the model never used this input
        used.append(name)
        order = 0
        if ranks is None:
            for lower, upper, points in table["bands"]:
                order += 1
                point_rows.append([name, order, boosted.band_label(lower, upper), lower, upper, points])
            point_rows.append([name, order + 1, "Missing", None, None, table["missing_points"]])
            missing_label = "Own points, learned" if table["missing_is_learned"] else "Treated as the riskiest band"
        else:
            for category, rank in sorted(ranks.items(), key=lambda item: item[1]):
                order += 1
                points = next(p for lower, upper, p in table["bands"]
                              if (lower is None or rank >= lower) and (upper is None or rank < upper))
                point_rows.append([name, order, category, None, None, points])
            rare = sorted(set(data.values[name][data.train]) - set(ranks) - {None})
            label = "Small categories (" + ", ".join(rare) + "), missing or new" if rare else "Missing or new category"
            point_rows.append([name, order + 1, label, None, None, table["missing_points"]])
            missing_label = "Small, missing and new categories share one band"
        input_rows.append([name, directions[name], order + 1, highest, missing_label,
                           "yes" if name in in_scorecard else "no"])
        case_lines.append(boosted.case_sql(name, table, ranks))
    con.executemany("INSERT INTO champion_points VALUES (?, ?, ?, ?, ?, ?)", point_rows)
    con.executemany("INSERT INTO champion_inputs VALUES (?, ?, ?, ?, ?, ?)", input_rows)
    con.execute(
        "CREATE OR REPLACE TABLE champion_inputs AS "
        "SELECT row_number() OVER (ORDER BY max_points DESC, variable) AS rank, * FROM champion_inputs ORDER BY rank"
    )

    sql = (
        "-- GENERATED by src/run_stage5.py. Do not edit by hand: re-run Stage 5 instead.\n"
        "--\n"
        f"-- The champion ({champion}) as a scorecard: one CASE per input.\n"
        "--   score              = base points + the points of each input; higher is safer\n"
        "--   predicted_bad_rate = 1 / (1 + exp((score - offset) / factor))\n"
        f"-- Scaling: {boosted.BASE_SCORE} points at odds of {boosted.BASE_ODDS} good to 1 bad; "
        f"{boosted.POINTS_TO_DOUBLE_ODDS} points double the odds.\n"
        "-- Numbers are compared as FLOAT, the precision the model itself uses.\n\n"
        "CREATE OR REPLACE TABLE champion_scores AS\n"
        "WITH points AS (\n"
        "    SELECT\n"
        "        id,\n        sample,\n        is_bad,\n"
        + ",\n".join(case_lines) + "\n"
        "    FROM model_features\n"
        "),\n"
        "totals AS (\n"
        "    SELECT\n"
        "        *,\n"
        f"        CAST(round({base_points!r}\n            + "
        + "\n            + ".join(f"pts_{name}" for name in used) + ", 1) AS DOUBLE) AS score\n"
        "    FROM points\n"
        ")\n"
        "SELECT\n"
        "    id,\n    sample,\n    is_bad,\n    score,\n"
        f"    1.0 / (1.0 + exp((score - {boosted.OFFSET!r}) / {boosted.FACTOR!r})) AS predicted_bad_rate,\n"
        "    " + ",\n    ".join(f"pts_{name}" for name in used) + "\n"
        "FROM totals;\n"
    )
    GENERATED_SQL.write_text(sql, encoding="utf-8")
    con.execute(sql)
    return [f"Champion: {champion}", len(used), int(data.fit.sum()), int(data.validation.sum()),
            "2014-Q4", trees, int(data.train.sum())]

