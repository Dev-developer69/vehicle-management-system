"""
Multivariate Anomaly Detection — mileage, income/km aur actual KM ko EK SAATH dekhta hai.

Pehle Isolation Forest tha (contamination=10% fixed => healthy bus ke bhi ~10% din
hamesha flag hote the, aur sirf 10 records par fit ho jaata tha). Ab per-bus ROBUST
Mahalanobis distance (MinCovDet): har bus ke "normal" pattern (center + feature
correlation) ko outlier-resistant tarike se seekhta hai, aur sirf wahi din flag
hote hain jo statistically bahut door hon (chi-square 99% cutoff). Healthy bus me
flags ka count apne aap kam rehta hai.
Output columns pehle jaise: "is_anomaly" (bool), "anomaly_score" (negative = jyada anomalous).
"""

import numpy as np
import pandas as pd

from src.ml.robust_stats import shrink

MIN_RECORDS_FOR_MCD = 60      # isse kam records par covariance estimate unstable hota hai
CHI2_QUANTILE       = 0.99    # itne percentile se door => anomaly
FEATURE_COLS        = ["km_per_litre", "income_per_km", "actual_km"]
MIN_WEEKDAY_SAMPLES = 6


def _remove_weekday_effect(series: pd.Series, dates: pd.Series) -> pd.Series:
    """Har weekday ka (shrunk) median/overall-median factor nikaal ke series ko usse divide karta hai."""
    overall = float(series.median())
    if overall <= 0 or dates.isna().all():
        return series
    wd = dates.dt.weekday
    factor = pd.Series(1.0, index=series.index)
    for day, idx in series.groupby(wd).groups.items():
        if len(idx) >= MIN_WEEKDAY_SAMPLES:
            f = shrink(float(series.loc[idx].median()) / overall, len(idx), 1.0, k=6)
            factor.loc[idx] = min(max(f, 0.7), 1.3)
    return series / factor


def detect_multivariate_anomalies(records: pd.DataFrame, contamination: float = None) -> pd.DataFrame:
    """records: columns me "bus_number", "km_per_litre", "income_per_km", "actual_km".
    `contamination` sirf backward-compat ke liye hai (ab use nahi hota).
    Returns: same DataFrame + "is_anomaly", "anomaly_score"."""
    out = records.copy()
    out["is_anomaly"]    = False
    out["anomaly_score"] = 0.0

    try:
        from sklearn.covariance import MinCovDet
        from scipy.stats import chi2
    except ImportError:
        return out

    if any(c not in out.columns for c in FEATURE_COLS):
        return out

    cutoff = float(chi2.ppf(CHI2_QUANTILE, df=len(FEATURE_COLS)))

    for bus, g in out.groupby("bus_number"):
        valid = g.dropna(subset=FEATURE_COLS)
        valid = valid[(valid[FEATURE_COLS] > 0).all(axis=1)]
        if len(valid) < MIN_RECORDS_FOR_MCD:
            continue

        feats = valid[FEATURE_COLS].astype(float).copy()
        if "date" in valid.columns:
            # Weekday effect hatao (agar "date" column diya ho) — warna Sunday jaise "alag" din
            # har hafte anomaly ban jaate hain (bimodal data).
            feats["income_per_km"] = _remove_weekday_effect(feats["income_per_km"], pd.to_datetime(valid["date"], errors="coerce"))
        X = np.log(feats.values)                                # log: skew kam, ratio-type features ke liye behtar
        try:
            mcd = MinCovDet(random_state=42).fit(X)
            d2 = mcd.mahalanobis(X)                              # squared distance
        except Exception:
            continue                                             # singular covariance etc. => is bus ko skip

        out.loc[valid.index, "is_anomaly"]    = d2 > cutoff
        out.loc[valid.index, "anomaly_score"] = (-np.sqrt(d2)).round(3)

    return out
