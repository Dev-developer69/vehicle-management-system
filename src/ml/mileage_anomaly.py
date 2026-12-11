"""
Mileage Anomaly Detection — per-bus ROBUST baseline (median + MAD).

Pehle mean/std tha: ek-do galat entry (impossible mileage) mean aur std dono
bigaad deti thi, aur sirf 5 records par std unstable hota hai. Ab:
- Median + MAD (min relative spread ke saath) — outliers baseline ko nahi bigaadte.
- Sirf recent WINDOW records (bus ki condition badalti rehti hai).
- Fuel-type ke hisaab se impossible values (HARD_BOUNDS) baseline se bahar.
- Kam se kam MIN_HISTORY_FOR_ML records ke baad hi baseline "active".
- Low side ke saath high side bhi check (bahut zyada mileage = fill/KM entry miss ho sakta hai).
- CUSUM se dheere girta hua mileage (drift) alag se pakda jaata hai.

Status strings (🚨 Red flag / ⚠️ Check / ✅ Normal / —) UI se match hoti hain,
isliye wahi rakhi gayi hain. Baseline dict me purani keys ("mean", "std", "count")
bhi hain (mean = median, std = robust scale) taaki purana code na tootey.
"""

import pandas as pd

from src.config.vehicles import fuel_label
from src.ml.robust_stats import robust_center_scale, cusum_lower

FALLBACK_MIN_MILEAGE = 4.8   # bus ke paas kaafi history na ho tab tak yehi starting reference use hoga
MIN_HISTORY_FOR_ML   = 20    # itne diesel-records ke baad har bus ka robust baseline active hota hai
WINDOW               = 90    # sirf recent itne records se baseline seekhte hain

RED_FLAG_Z_THRESHOLD = -2.5  # isse neeche => extreme anomaly
CHECK_Z_THRESHOLD    = -1.5  # isse neeche => mild anomaly
HIGH_CHECK_Z         = 3.5   # isse upar => suspicious high mileage (missed fill / galat KM)

MIN_REL_SPREAD = 0.07        # scale kam se kam median ka 7% (z-score fatne se bachata hai)

# diesel_forecast.py ke HARD_BOUNDS jaise — in ke bahar mileage physically possible nahi
HARD_BOUNDS = {"diesel": (1.0, 10.0), "cng": (1.5, 12.0)}

DRIFT_RECENT = 30            # drift ke liye last itne records dekhte hain
DRIFT_H      = 4.0           # CUSUM threshold


def _bounds(bus_number: str):
    return HARD_BOUNDS.get(fuel_label(bus_number).lower(), HARD_BOUNDS["diesel"])


def compute_mileage_baseline(raw_rows: list) -> dict:
    """raw_rows: list of {"bus_number", "diesel", "diesel_km", ["date"]} dicts.
    Returns: {bus: {"median","scale","mean","std","count","drift"}}"""
    if not raw_rows:
        return {}

    bdf = pd.DataFrame(raw_rows)
    if bdf.empty or "diesel" not in bdf.columns or "diesel_km" not in bdf.columns:
        return {}

    bdf["diesel"]    = pd.to_numeric(bdf["diesel"], errors="coerce")
    bdf["diesel_km"] = pd.to_numeric(bdf["diesel_km"], errors="coerce")
    bdf = bdf.dropna(subset=["diesel", "diesel_km"])
    bdf = bdf[(bdf["diesel"] > 0) & (bdf["diesel_km"] > 0)]
    if bdf.empty:
        return {}
    if "date" in bdf.columns:
        bdf["date"] = pd.to_datetime(bdf["date"], errors="coerce")
        bdf = bdf.sort_values("date", kind="stable")
    bdf["km_per_litre"] = bdf["diesel_km"] / bdf["diesel"]

    baseline = {}
    for bus, g in bdf.groupby("bus_number"):
        lo, hi = _bounds(bus)
        vals = g["km_per_litre"]
        vals = vals[(vals >= lo) & (vals <= hi)].tail(WINDOW).values
        if len(vals) == 0:
            continue
        med, scale = robust_center_scale(vals, min_rel_spread=MIN_REL_SPREAD)
        drift = "—"
        if len(vals) >= MIN_HISTORY_FOR_ML + DRIFT_RECENT:
            ref_med, ref_scale = robust_center_scale(vals[:-DRIFT_RECENT], min_rel_spread=MIN_REL_SPREAD)
            if cusum_lower(vals[-DRIFT_RECENT:], ref_med, ref_scale) <= -DRIFT_H:
                drift = "📉 Girta mileage"
        baseline[bus] = {
            "median": med, "scale": scale,
            "mean": med, "std": scale,       # backward-compat keys
            "count": int(len(vals)), "drift": drift,
        }
    return baseline


def _z(km_per_litre, base):
    return (km_per_litre - base["median"]) / base["scale"]


def mileage_zscore(bus_number: str, km_per_litre, baseline: dict):
    """Robust z-score (bus ke apne median/MAD ke against). History kam ho to None."""
    if km_per_litre is None or pd.isna(km_per_litre):
        return None
    base = baseline.get(bus_number)
    if not base or base["count"] < MIN_HISTORY_FOR_ML:
        return None
    return round(float(_z(km_per_litre, base)), 2)


def mileage_alert_status(bus_number: str, actual_km, diesel, km_per_litre, baseline: dict) -> str:
    """\"🚨 Red flag\" | \"⚠️ Check\" | \"✅ Normal\" | \"—\" """
    if diesel and diesel > 0 and (actual_km or 0) == 0:
        return "🚨 Red flag"

    if km_per_litre is not None and not pd.isna(km_per_litre):
        lo, hi = _bounds(bus_number)
        if km_per_litre < lo or km_per_litre > hi:
            return "⚠️ Check"          # physically impossible => entry/meter error

        base = baseline.get(bus_number)
        if base and base["count"] >= MIN_HISTORY_FOR_ML:
            z = _z(km_per_litre, base)
            if z <= RED_FLAG_Z_THRESHOLD:
                return "🚨 Red flag"
            if z <= CHECK_Z_THRESHOLD or z >= HIGH_CHECK_Z:
                return "⚠️ Check"
        elif km_per_litre < FALLBACK_MIN_MILEAGE:
            return "⚠️ Check"

    if diesel and diesel > 0:
        return "✅ Normal"
    return "—"


def baseline_summary_rows(baseline: dict) -> list:
    rows = []
    for bus in sorted(baseline.keys()):
        b = baseline[bus]
        learned = b["count"] >= MIN_HISTORY_FOR_ML
        rows.append({
            "Bus": bus,
            "Median Mileage (km/L)": round(b["median"], 2),
            "Spread (robust σ)": round(b["scale"], 2),
            "Diesel Records": b["count"],
            "Drift": b.get("drift", "—") if learned else "—",
            "Status": (
                "✅ ML baseline active" if learned
                else f"⏳ Fallback ({FALLBACK_MIN_MILEAGE} km/L) — {MIN_HISTORY_FOR_ML - b['count']} aur records chahiye"
            ),
        })
    return rows
