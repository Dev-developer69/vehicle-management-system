"""
Income Anomaly Detection — per-bus ROBUST baseline (median + MAD) on Income/KM.

Sudhar (purane mean/std version se):
- Median + MAD: ek-do galat entry ya festival ka spike baseline ko nahi bigaadte.
- Baseline sirf NORMAL din se seekhta hai (festival window ke din fit se bahar),
  taaki festival ka high income normal din ki limit ko upar na kheench de.
- Weekday effect: kisi bus ka Sunday/Monday income/km systematically alag ho sakta
  hai — jab har weekday ke kaafi samples hon, expected value weekday ke hisaab se
  adjust hoti hai (shrinkage ke saath, taaki kam data par overfit na ho).
- Recent WINDOW records, aur kam se kam MIN_HISTORY_FOR_ML records.
- Festival din par sirf neeche ki taraf flag hota hai (income expected se kam) —
  festival ka high income kabhi flag nahi hota.

Status strings UI se match karti hain: "🚨 Red flag" | "⚠️ Check" | "✅ Normal" | "—".
Purani baseline keys ("mean", "std", "count") bhi rakhi gayi hain.
"""

import pandas as pd

from src.ml.robust_stats import robust_center_scale, shrink
from src.ml.festival_calendar import is_festival_window

MIN_HISTORY_FOR_ML   = 20
WINDOW               = 90
RED_FLAG_Z_THRESHOLD = -2.5
CHECK_Z_THRESHOLD    = -1.5
MIN_REL_SPREAD       = 0.08     # income/km zyada noisy hai — mileage se thoda zyada floor
MIN_WEEKDAY_SAMPLES  = 6        # weekday factor tabhi lagta hai jab itne samples ho
WEEKDAY_SHRINK_K     = 6
WEEKDAY_CLIP         = (0.7, 1.3)


def _to_date(d):
    if d is None:
        return None
    try:
        ts = pd.Timestamp(d)
    except (ValueError, TypeError):
        return None
    return None if pd.isna(ts) else ts


def compute_income_baseline(raw_rows: list) -> dict:
    """raw_rows: list of {"bus_number", "income", "actual_km", ["date"]} dicts.
    Returns: {bus: {"median","scale","mean","std","count","weekday": {0..6: factor}}}"""
    if not raw_rows:
        return {}

    idf = pd.DataFrame(raw_rows)
    if idf.empty or "income" not in idf.columns or "actual_km" not in idf.columns:
        return {}

    idf["income"]    = pd.to_numeric(idf["income"], errors="coerce")
    idf["actual_km"] = pd.to_numeric(idf["actual_km"], errors="coerce")
    idf = idf.dropna(subset=["income", "actual_km"])
    idf = idf[(idf["actual_km"] > 0) & (idf["income"] > 0)]
    if idf.empty:
        return {}
    has_date = "date" in idf.columns
    if has_date:
        idf["date"] = pd.to_datetime(idf["date"], errors="coerce")
        idf = idf.dropna(subset=["date"]).sort_values("date", kind="stable")
        idf["is_festival"] = idf["date"].apply(lambda d: is_festival_window(d)[0])
    idf["income_per_km"] = idf["income"] / idf["actual_km"]

    baseline = {}
    for bus, g in idf.groupby("bus_number"):
        if has_date:
            normal = g[~g["is_festival"]]
            g = normal if len(normal) >= MIN_HISTORY_FOR_ML else g   # festival-only data ho to mazboori me sab use karo
        g = g.tail(WINDOW)
        vals = g["income_per_km"].dropna().values
        if len(vals) == 0:
            continue
        med, scale = robust_center_scale(vals, min_rel_spread=MIN_REL_SPREAD)

        weekday = {}
        if has_date:
            for wd, gw in g.groupby(g["date"].dt.weekday):
                if len(gw) >= MIN_WEEKDAY_SAMPLES and med > 0:
                    raw_factor = float(gw["income_per_km"].median() / med)
                    f = shrink(raw_factor, len(gw), 1.0, k=WEEKDAY_SHRINK_K)
                    weekday[int(wd)] = round(min(max(f, WEEKDAY_CLIP[0]), WEEKDAY_CLIP[1]), 3)

        baseline[bus] = {
            "median": med, "scale": scale,
            "mean": med, "std": scale,        # backward-compat keys
            "count": int(len(vals)), "weekday": weekday,
        }
    return baseline


def _expected(base, record_date):
    ts = _to_date(record_date)
    factor = base.get("weekday", {}).get(int(ts.weekday()), 1.0) if ts is not None else 1.0
    return base["median"] * factor, base["scale"] * factor


def income_zscore(bus_number: str, income_per_km, baseline: dict, record_date=None):
    """Robust z-score; record_date diya ho to weekday-adjusted expected value use hoti hai."""
    if income_per_km is None or pd.isna(income_per_km):
        return None
    base = baseline.get(bus_number)
    if not base or base["count"] < MIN_HISTORY_FOR_ML:
        return None
    exp, scale = _expected(base, record_date)
    return round(float((income_per_km - exp) / scale), 2)


def income_alert_status(bus_number: str, actual_km, income_per_km, baseline: dict, record_date=None) -> str:
    """\"🚨 Red flag\" | \"⚠️ Check\" | \"✅ Normal\" | \"—\" """
    if not actual_km or actual_km <= 0:
        return "—"
    if income_per_km is None or pd.isna(income_per_km):
        return "—"

    z = income_zscore(bus_number, income_per_km, baseline, record_date)
    if z is None:
        return "✅ Normal"      # kaafi history nahi — abhi ML applicable nahi
    if z <= RED_FLAG_Z_THRESHOLD:
        return "🚨 Red flag"
    if z <= CHECK_Z_THRESHOLD:
        return "⚠️ Check"
    return "✅ Normal"


def income_baseline_summary_rows(baseline: dict) -> list:
    rows = []
    for bus in sorted(baseline.keys()):
        b = baseline[bus]
        learned = b["count"] >= MIN_HISTORY_FOR_ML
        rows.append({
            "Bus": bus,
            "Median Income/KM (₹)": round(b["median"], 2),
            "Spread (robust σ)": round(b["scale"], 2),
            "Records": b["count"],
            "Weekday adj.": "✅" if b.get("weekday") else "—",
            "Status": "✅ ML baseline active" if learned else f"⏳ Seekh raha hai — {MIN_HISTORY_FOR_ML - b['count']} aur records chahiye",
        })
    return rows
