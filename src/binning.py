"""Binning, weight of evidence and information value.

Everything here is fitted on the training sample only. The steps for a
numeric input are deliberately simple so each one can be explained:

    1. Cut the values into up to 20 equal-sized fine bands (quantiles).
    2. Merge neighbouring bands until the bad rate moves in one direction.
    3. Merge any band holding under 5% of training loans into a neighbour.
    4. Merge the two most similar neighbours until at most 6 bands remain.
    5. Give missing values their own band if they are at least 1% of training
       loans; otherwise treat them like the riskiest band.

Steps 2 to 4 are tried for "bad rate rises with the value" and "bad rate
falls with the value", and the direction with the higher information value
is kept.

A band is the interval (lower, upper]: above the lower edge, up to and
including the upper edge. The first band has no lower edge and the last has
no upper edge, so any future value falls into some band.
"""

from dataclasses import dataclass, field

import numpy as np

MAX_FINE_BANDS = 20
MIN_BAND_SHARE = 0.05   # a numeric band must hold at least 5% of training loans
MIN_GROUP_SHARE = 0.01  # a missing band or a category needs 1% to stand alone
MAX_BANDS = 6

MISSING_LABEL = "Missing"
OTHER_LABEL = "Other and rare"


@dataclass
class Binning:
    """The fitted bands of one input, and how to assign values to them."""

    variable: str
    kind: str                                   # "number" or "category"
    labels: list[str]                           # one per band, in band order
    edges: list[float] = field(default_factory=list)      # upper edges between numeric bands
    members: list[list[str]] = field(default_factory=list)  # categories in each band
    missing_band: int = 0                       # band that missing values go to
    missing_has_own_band: bool = False
    direction: str = ""                         # how the bad rate moves with the value

    def assign(self, values: np.ndarray) -> np.ndarray:
        """Return the band number (0-based) of every value."""
        if self.kind == "number":
            values = values.astype(float)
            bands = np.searchsorted(np.asarray(self.edges, dtype=float), values, side="left")
            bands[np.isnan(values)] = self.missing_band
            return bands
        lookup = {category: band for band, group in enumerate(self.members) for category in group}
        return np.array([lookup.get(value, self.missing_band) for value in values], dtype=int)

    def lower_upper(self, band: int) -> tuple[float | None, float | None]:
        """Edges of a numeric band; None where the band is open-ended or not numeric."""
        n_numeric = len(self.edges) + 1
        if self.kind != "number" or band >= n_numeric:
            return None, None
        lower = self.edges[band - 1] if band > 0 else None
        upper = self.edges[band] if band < len(self.edges) else None
        return lower, upper


def _rate(bad: list[float], n: list[float], i: int) -> float:
    return bad[i] / n[i]


def _merge_bands(edges, n, bad, rising: bool, min_n: float):
    """Steps 2 to 4 for one direction. Returns the merged (edges, n, bad)."""
    edges, n, bad = list(edges), list(n), list(bad)

    def merge(i: int) -> None:  # merge band i with band i + 1
        n[i] += n[i + 1]
        bad[i] += bad[i + 1]
        del n[i + 1], bad[i + 1], edges[i]

    # Step 2: one direction only.
    i = 0
    while i < len(n) - 1:
        out_of_order = _rate(bad, n, i) > _rate(bad, n, i + 1) if rising else _rate(bad, n, i) < _rate(bad, n, i + 1)
        if out_of_order:
            merge(i)
            i = max(i - 1, 0)
        else:
            i += 1

    # Step 3: no small bands. A small band joins the neighbour with the closer bad rate.
    while len(n) > 1 and min(n) < min_n:
        i = n.index(min(n))
        if i == 0:
            merge(0)
        elif i == len(n) - 1:
            merge(i - 1)
        elif abs(_rate(bad, n, i) - _rate(bad, n, i - 1)) <= abs(_rate(bad, n, i) - _rate(bad, n, i + 1)):
            merge(i - 1)
        else:
            merge(i)

    # Step 4: at most MAX_BANDS, merging the most similar neighbours first.
    while len(n) > MAX_BANDS:
        gaps = [abs(_rate(bad, n, i) - _rate(bad, n, i + 1)) for i in range(len(n) - 1)]
        merge(gaps.index(min(gaps)))

    return edges, n, bad


def information_value(n: np.ndarray, bad: np.ndarray) -> float:
    """Sum over bands of (good share - bad share) * ln(good share / bad share)."""
    good = n - bad
    good_share, bad_share = good / good.sum(), bad / bad.sum()
    if (good == 0).any() or (bad == 0).any():
        return float("nan")
    return float(((good_share - bad_share) * np.log(good_share / bad_share)).sum())


def _format_edge(value: float) -> str:
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _numeric_labels(edges: list[float], whole_numbers: bool, minimum: float) -> list[str]:
    if not edges:
        return ["All values"]
    if whole_numbers and edges[0] == minimum:
        labels = [_format_edge(edges[0])]            # the first band is a single value, such as 0
    else:
        labels = [f"Up to {_format_edge(edges[0])}"]
    for lower, upper in zip(edges, edges[1:]):
        if whole_numbers and upper - lower == 1:
            labels.append(_format_edge(upper))
        elif whole_numbers:
            labels.append(f"{_format_edge(lower + 1)} to {_format_edge(upper)}")
        else:
            labels.append(f"Above {_format_edge(lower)} to {_format_edge(upper)}")
    last = edges[-1]
    labels.append(f"{_format_edge(last + 1)} and above" if whole_numbers else f"Above {_format_edge(last)}")
    return labels


def fit_numeric(variable: str, values: np.ndarray, is_bad: np.ndarray) -> Binning:
    """Fit the bands of a numeric input on training data."""
    values = values.astype(float)
    present = ~np.isnan(values)
    x, y = values[present], is_bad[present]
    n_total = len(values)

    # Step 1: fine bands at quantiles. method="lower" picks real data values,
    # so every fine band contains at least one loan.
    quantiles = np.quantile(x, np.linspace(0, 1, MAX_FINE_BANDS + 1)[1:-1], method="lower")
    fine_edges = np.unique(quantiles)
    fine_edges = fine_edges[fine_edges < x.max()]
    fine_band = np.searchsorted(fine_edges, x, side="left")
    n = np.bincount(fine_band, minlength=len(fine_edges) + 1).astype(float)
    bad = np.bincount(fine_band, weights=y, minlength=len(fine_edges) + 1)

    # Steps 2 to 4, both directions; keep the one that separates risk better.
    options = []
    for rising in (True, False):
        edges, n_merged, bad_merged = _merge_bands(fine_edges, n, bad, rising, MIN_BAND_SHARE * n_total)
        value = information_value(np.array(n_merged), np.array(bad_merged)) if len(n_merged) > 1 else 0.0
        options.append((value, rising, edges, n_merged, bad_merged))
    _, rising, edges, n_merged, bad_merged = max(options, key=lambda option: option[0])

    whole_numbers = bool(np.all(x == np.round(x)))
    labels = _numeric_labels([float(edge) for edge in edges], whole_numbers, float(x.min()))
    if len(edges) == 0:
        direction = "No pattern"
    else:
        direction = "Higher is riskier" if rising else "Higher is safer"

    # Step 5: missing values.
    n_missing = int((~present).sum())
    own_band = n_missing >= MIN_GROUP_SHARE * n_total
    if own_band:
        labels.append(MISSING_LABEL)
        missing_band = len(labels) - 1
    else:
        rates = [b / m for b, m in zip(bad_merged, n_merged)]
        missing_band = rates.index(max(rates))

    return Binning(
        variable=variable, kind="number", labels=labels, edges=[float(edge) for edge in edges],
        missing_band=missing_band, missing_has_own_band=own_band, direction=direction,
    )


def fit_category(variable: str, values: np.ndarray, is_bad: np.ndarray) -> Binning:
    """Fit the bands of a category input on training data.

    Each category with at least 1% of training loans is its own band. Smaller
    ones, and any category literally called "other", share one band. If that
    shared band is itself under 1%, its members are treated like the riskiest
    band instead. Bands are ordered from safest to riskiest.
    """
    values = np.array([MISSING_LABEL if value is None else str(value) for value in values], dtype=object)
    n_total = len(values)
    categories, inverse = np.unique(values, return_inverse=True)
    n = np.bincount(inverse).astype(float)
    bad = np.bincount(inverse, weights=is_bad)

    groups: list[tuple[list[str], float, float]] = []   # (members, n, bad)
    shared_members, shared_n, shared_bad = [], 0.0, 0.0
    for category, count, bad_count in zip(categories, n, bad):
        if count < MIN_GROUP_SHARE * n_total or category.lower() == "other":
            shared_members.append(category)
            shared_n += count
            shared_bad += bad_count
        else:
            groups.append(([category], count, bad_count))

    has_shared_band = shared_n >= MIN_GROUP_SHARE * n_total
    if has_shared_band:
        groups.append((sorted(shared_members), shared_n, shared_bad))
    groups.sort(key=lambda group: group[2] / group[1])

    labels = [OTHER_LABEL if (has_shared_band and group[0] == sorted(shared_members)) else group[0][0] for group in groups]
    members = [list(group[0]) for group in groups]
    if has_shared_band:
        unseen_band = labels.index(OTHER_LABEL)
    else:
        unseen_band = len(groups) - 1                   # the riskiest band
        members[unseen_band] = members[unseen_band] + sorted(shared_members)

    return Binning(
        variable=variable, kind="category", labels=labels, members=members,
        missing_band=unseen_band, missing_has_own_band=False, direction="Category",
    )


def band_table(binning: Binning, values: np.ndarray, is_bad: np.ndarray) -> dict[str, np.ndarray]:
    """Loans, bad loans, weight of evidence and information value per band."""
    band = binning.assign(values)
    n = np.bincount(band, minlength=len(binning.labels)).astype(float)
    bad = np.bincount(band, weights=is_bad, minlength=len(binning.labels))
    good = n - bad
    good_share, bad_share = good / good.sum(), bad / bad.sum()
    with np.errstate(divide="ignore", invalid="ignore"):
        woe = np.log(good_share / bad_share)
        iv_part = (good_share - bad_share) * woe
    return {
        "loans": n, "bad": bad, "good_share": good_share, "bad_share": bad_share,
        "woe": woe, "iv_part": iv_part,
    }


def stability_index(train_loans: np.ndarray, test_loans: np.ndarray) -> float:
    """Population stability index of the band mix, training against test."""
    p, q = train_loans / train_loans.sum(), test_loans / test_loans.sum()
    return float(((q - p) * np.log(q / p)).sum())
