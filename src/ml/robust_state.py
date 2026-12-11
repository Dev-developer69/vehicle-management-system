"""
Robust statistics helpers — mean/std ki jagah median/MAD, taaki ek-do galat
entry (jaise 61 km/L) poore baseline ko na bigaad sakein. Saare ML modules
(mileage / income anomaly, multivariate, driver score) yahin se use karte hain.
"""

import numpy as np

MAD_TO_STD = 1.4826   # normal distribution ke liye MAD -> std ka scale factor


def robust_center_scale(values, min_rel_spread: float = 0.07, trim_z: float = 4.0):
    """values: 1-D numeric array. Returns (median, scale).

    - scale = MAD * 1.4826, lekin kam se kam `min_rel_spread * |median|`
      (agar data bahut hi ek-jaisa ho to z-score fatna nahi chahiye).
    - Ek baar trimming: jo points |z| > trim_z hain unhe hata ke dobara fit
      (galat entries baseline me na rahein).
    """
    x = np.asarray(values, dtype=float)
    x = x[~np.isnan(x)]
    if x.size == 0:
        return None, None

    def _fit(arr):
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med))) * MAD_TO_STD
        return med, max(mad, min_rel_spread * abs(med), 1e-9)

    med, scale = _fit(x)
    keep = np.abs(x - med) / scale <= trim_z
    if keep.sum() >= max(5, int(0.6 * x.size)) and keep.sum() < x.size:
        med, scale = _fit(x[keep])
    return med, scale


def robust_z(x, median: float, scale: float):
    return (x - median) / scale


def cusum_lower(values, median: float, scale: float, k: float = 0.5):
    """One-sided (neeche ki taraf) CUSUM — dheere-dheere girte hue mileage/income
    ko pakadta hai jo ek-din ke z-score me nahi dikhta.
    Returns final statistic S <= 0 (jitna negative utna zyada persistent drop)."""
    s = 0.0
    for v in values:
        s = min(0.0, s + (v - median) / scale + k)
    return s


def shrink(value: float, n: int, prior: float, k: float = 10.0) -> float:
    """Kam samples wale estimate ko group average (`prior`) ki taraf kheenchta hai
    (empirical-Bayes jaisa simple shrinkage): weight = n / (n + k)."""
    w = n / (n + k) if (n + k) > 0 else 0.0
    return w * value + (1 - w) * prior
