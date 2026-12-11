"""
Driver Performance Score — pehle KMeans (k=3 forced) tha, jisse hamesha 3 groups
bante the (sab drivers theek hon tab bhi koi "Needs Attention"), aur Total_KM
(tenure/din count) quality ke saath mix ho jaata tha.

Ab (function ka naam/signature wahi, taaki UI na tootey):
- Sirf RATE metrics: Avg_Efficiency (actual/scheduled %) aur Income per KM.
- Kam din wale driver ka score fleet-median ki taraf shrink hota hai
  (kam samples par ek acchha/bura hafta label nahi banata).
- Robust z-score (median/MAD) -> composite score -> FIXED thresholds se label,
  isliye agar sab drivers similar hain to sab "Consistent" rahenge.
Naye columns: "Score" (composite z) aur "Category".
Note: yahan bus ka effect adjust nahi hota (driver_perf me bus column nahi hai).
"""

import numpy as np
import pandas as pd

from src.ml.robust_stats import robust_center_scale, shrink

MIN_DRIVERS_FOR_SCORING = 3
MIN_DAYS_FOR_LABEL      = 5      # isse kam din => "Kam data"
SHRINK_K                = 10     # itne din ke baad ~50% apna data, 50% fleet median
TOP_Z                   = 0.5
ATTENTION_Z             = -1.0

# purane import ke liye alias
MIN_DRIVERS_FOR_CLUSTERING = MIN_DRIVERS_FOR_SCORING


def cluster_drivers(driver_perf: pd.DataFrame) -> pd.DataFrame:
    """driver_perf: columns Driver, Total_KM, Avg_KM_Day, Days, Avg_Efficiency, Income
    Returns same DataFrame + "Score" aur "Category"."""
    out = driver_perf.copy()
    if out.empty or len(out) < MIN_DRIVERS_FOR_SCORING or "Days" not in out.columns:
        out["Score"] = np.nan
        out["Category"] = "—"
        return out

    days = pd.to_numeric(out["Days"], errors="coerce").fillna(0)
    metrics = {}
    if "Avg_Efficiency" in out.columns:
        metrics["eff"] = pd.to_numeric(out["Avg_Efficiency"], errors="coerce")
    if {"Income", "Total_KM"}.issubset(out.columns):
        km = pd.to_numeric(out["Total_KM"], errors="coerce").replace(0, np.nan)
        ipk = pd.to_numeric(out["Income"], errors="coerce") / km
        if ipk.notna().sum() >= MIN_DRIVERS_FOR_SCORING and (ipk > 0).any():
            metrics["ipk"] = ipk

    z_cols = []
    for name, series in metrics.items():
        if series.notna().sum() < MIN_DRIVERS_FOR_SCORING:
            continue
        prior = float(series.median())
        shrunk = pd.Series(
            [shrink(v, int(d), prior, k=SHRINK_K) if pd.notna(v) else np.nan for v, d in zip(series, days)],
            index=out.index,
        )
        med, scale = robust_center_scale(shrunk.dropna().values, min_rel_spread=0.05)
        z_cols.append((shrunk - med) / scale)

    if not z_cols:
        out["Score"] = np.nan
        out["Category"] = "—"
        return out

    score = pd.concat(z_cols, axis=1).mean(axis=1, skipna=True)
    out["Score"] = score.round(2)

    def _label(sc, d):
        if pd.isna(sc):
            return "—"
        if d < MIN_DAYS_FOR_LABEL:
            return "⏳ Kam data"
        if sc >= TOP_Z:
            return "🟢 Top Performer"
        if sc <= ATTENTION_Z:
            return "🟠 Needs Attention"
        return "🔵 Consistent"

    out["Category"] = [_label(sc, d) for sc, d in zip(score, days)]
    return out
