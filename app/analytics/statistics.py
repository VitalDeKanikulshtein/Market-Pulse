import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Evidence:
    median: float
    percentile: float
    z: float
    score: float
    ratio: float | None
    usable: bool = True


def evidence(value: float, history: list[float], *, logarithmic: bool = True) -> Evidence:
    """One-sided robust deviation. Degenerate MAD falls back to IQR then numerical resolution.

    The fallback prevents division by zero; it is not a per-instrument lot/price threshold.
    A sample must also exceed its empirical upper quantile to trigger.
    """
    raw = np.asarray(history, dtype=float)
    raw = raw[np.isfinite(raw)]
    if not len(raw) or not math.isfinite(value):
        return Evidence(0, 0, 0, 0, None)
    transformed = np.log1p(np.maximum(raw, 0)) if logarithmic else raw
    x = math.log1p(max(value, 0)) if logarithmic else value
    center = float(np.median(transformed))
    mad = float(np.median(np.abs(transformed - center)))
    q25, q75 = np.percentile(transformed, [25, 75])
    scale = max(1.4826 * mad, float(q75 - q25) / 1.349)
    median = float(np.median(raw))
    percentile = float(np.percentile(raw, 97.5))
    ratio = value / median if median > 0 else None
    # A flat reference has no estimable robust dispersion. Dividing by an arbitrary
    # epsilon produced Z-scores in the billions on illiquid instruments.
    if scale <= np.finfo(float).eps * max(1.0, abs(center)) * 8:
        return Evidence(median, percentile, 0, 0, ratio, usable=False)
    z = max(0.0, (x - center) / scale)
    return Evidence(median, percentile, z, round(100 * -math.expm1(-z / 6), 1), ratio)

