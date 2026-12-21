"""A boosted scorecard: gradient boosting restricted so it stays exactly explainable.

Two restrictions turn XGBoost into a model a lender can explain:

    max_depth = 1            every tree looks at ONE input, so inputs cannot
                             interact and the model is a sum of one-input effects
    monotone_constraints     each input may only move risk in its known direction

A sum of one-input step functions is a scorecard: for each input there is a
table of bands and the points each band earns. This module fits the model,
reads those tables out of it, and writes them as SQL.
"""

import json
import math
from dataclasses import dataclass

import numpy as np
from xgboost import XGBClassifier

EARLY_STOPPING_ROUNDS = 100
MAX_TREES = 6000

# Plain settings, fixed in advance.
PARAMS = {
    "learning_rate": 0.1,
    "max_depth": 1,           # one input per tree: no interactions
    "max_bin": 32,            # at most 32 bands per input
    "min_child_weight": 50,
    "subsample": 0.8,
    "objective": "binary:logistic",
    "eval_metric": "logloss",
    "tree_method": "hist",
    "random_state": 0,
}

# Scaling convention, the same as the Stage 5 scorecard.
BASE_SCORE = 600
BASE_ODDS = 20
POINTS_TO_DOUBLE_ODDS = 20
FACTOR = POINTS_TO_DOUBLE_ODDS / math.log(2.0)
OFFSET = BASE_SCORE - FACTOR * math.log(BASE_ODDS)


def fit_boosted(x, y, fit_rows, early_stop_rows, monotone: tuple[int, ...]):
    """Choose the number of trees on early_stop_rows, then refit on both sets of rows together.

    Returns (model, number of trees).
    """
    params = dict(PARAMS, monotone_constraints=monotone)
    probe = XGBClassifier(n_estimators=MAX_TREES, early_stopping_rounds=EARLY_STOPPING_ROUNDS, **params)
    probe.fit(x[fit_rows], y[fit_rows], eval_set=[(x[early_stop_rows], y[early_stop_rows])], verbose=False)
    trees = int(probe.best_iteration) + 1
    model = XGBClassifier(n_estimators=trees, **params)
    both = fit_rows | early_stop_rows
    model.fit(x[both], y[both])
    return model, trees


@dataclass
class InputEffect:
    """The effect of one input on the log-odds of a bad loan, as a step function."""

    thresholds: np.ndarray     # sorted, float32; band k holds values below thresholds[k]
    values: np.ndarray         # log-odds contribution of each band (len = thresholds + 1)
    missing: float             # contribution when the value is missing


def read_effects(model: XGBClassifier, n_inputs: int) -> tuple[float, list[InputEffect]]:
    """Read the intercept and one step function per input out of a depth-1 model."""
    raw = json.loads(model.get_booster().save_raw("json"))
    trees = raw["learner"]["gradient_booster"]["model"]["trees"]
    stumps: list[list[tuple]] = [[] for _ in range(n_inputs)]
    for tree in trees:
        left, right = tree["left_children"], tree["right_children"]
        if left[0] == -1:
            continue  # a tree that never split only shifts the intercept; handled below
        if left[left[0]] != -1 or left[right[0]] != -1:
            raise ValueError("The model has a tree deeper than one split, so it is not additive.")
        threshold = np.float32(tree["split_conditions"][0])
        low, high = float(tree["split_conditions"][left[0]]), float(tree["split_conditions"][right[0]])
        missing = low if tree["default_left"][0] else high
        stumps[tree["split_indices"][0]].append((threshold, low, high, missing))

    effects = []
    for own in stumps:
        thresholds = np.unique(np.array([s[0] for s in own], dtype=np.float32))
        values = np.zeros(len(thresholds) + 1)
        for threshold, low, high, _ in own:
            # Band k is the values below thresholds[k]; the last band is everything else.
            below = np.arange(len(thresholds) + 1) <= np.searchsorted(thresholds, threshold)
            values += np.where(below, low, high)
        effects.append(InputEffect(thresholds, values, float(sum(s[3] for s in own))))

    # The intercept is whatever is left once every input's effect is removed
    # from the model's prediction for a row with every input missing.
    empty_row = np.full((1, n_inputs), np.nan)
    margin = float(model.predict(empty_row, output_margin=True)[0])
    intercept = margin - sum(effect.missing for effect in effects)
    return intercept, effects


def effect_of(effect: InputEffect, values: np.ndarray) -> np.ndarray:
    """Log-odds contribution of one input for every loan. Compared as float32, as XGBoost does."""
    as_float32 = values.astype(np.float32)
    band = np.searchsorted(effect.thresholds, as_float32, side="right")
    out = effect.values[band]
    out[np.isnan(values)] = effect.missing
    return out


def to_points(intercept: float, effects: list[InputEffect], missing_is_common: list[bool]) -> tuple[float, list[dict]]:
    """Turn log-odds effects into points, to one decimal place.

    score = base points + sum of each input's points; a higher score is safer.
    Each input's riskiest band earns 0, so an input's largest value is how
    many points it can move the score. Neighbouring bands that earn the same
    points are merged.

    Missing values: where an input was missing often enough in training
    (missing_is_common), the model learned what a missing value means and that
    is kept. Where it was rare, the model's treatment is arbitrary, so a
    missing value is given the riskiest band's 0 points instead. This is the
    same rule as Stage 4.
    """
    base = OFFSET - FACTOR * intercept
    tables = []
    for effect, learned_missing in zip(effects, missing_is_common):
        raw_points = -FACTOR * effect.values
        raw_missing = -FACTOR * effect.missing
        if learned_missing:
            lowest = min(raw_points.min(), raw_missing)
            missing_points = round(float(raw_missing - lowest), 1)
        else:
            lowest = raw_points.min()
            missing_points = 0.0
        base += lowest
        points = np.round(raw_points - lowest, 1)

        bands = []   # (lower threshold or None, upper threshold or None, points)
        for k, value in enumerate(points):
            lower = float(effect.thresholds[k - 1]) if k > 0 else None
            upper = float(effect.thresholds[k]) if k < len(effect.thresholds) else None
            # XGBoost sometimes splits at minus infinity to separate missing values from
            # present ones. No real value is below that edge, so the band is empty.
            if upper is not None and math.isinf(upper):
                continue
            if lower is not None and math.isinf(lower):
                lower = None
            if bands and bands[-1][2] == value:
                bands[-1] = (bands[-1][0], upper, value)
            else:
                bands.append((lower, upper, float(value)))
        tables.append({"bands": bands, "missing_points": missing_points, "missing_is_learned": learned_missing})
    return round(float(base), 1), tables


def _number(value: float) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}".rstrip("0").rstrip(".")


def band_label(lower: float | None, upper: float | None) -> str:
    if lower is None and upper is None:
        return "All values"
    if lower is None:
        return f"Below {_number(upper)}"
    if upper is None:
        return f"{_number(lower)} and above"
    return f"{_number(lower)} to below {_number(upper)}"


def case_sql(column: str, table: dict, category_ranks: dict[str, int] | None = None) -> str:
    """One input's points as a SQL CASE expression.

    Numbers are compared as FLOAT (32-bit), the precision XGBoost itself uses,
    so a value sitting exactly on a band edge lands in the same band as in the model.
    """
    lines = ["        CASE"]
    if category_ranks is None:
        lines.append(f'            WHEN "{column}" IS NULL THEN {table["missing_points"]}')
        for _lower, upper, points in table["bands"][:-1]:
            lines.append(f'            WHEN CAST("{column}" AS FLOAT) < CAST({upper!r} AS FLOAT) THEN {points}')
        lines.append(f"            ELSE {table['bands'][-1][2]}")
    else:
        # A category was replaced by its rank before fitting; map each name straight to its points.
        for name, rank in sorted(category_ranks.items(), key=lambda item: item[1]):
            points = next(p for lower, upper, p in table["bands"]
                          if (lower is None or rank >= lower) and (upper is None or rank < upper))
            quoted = "'" + name.replace("'", "''") + "'"
            lines.append(f'            WHEN "{column}" = {quoted} THEN {points}')
        lines.append(f"            ELSE {table['missing_points']}")
    lines.append(f"        END AS pts_{column}")
    return "\n".join(lines)
