"""
Income Forecast — weekday-aware, availability-aware, uncertainty-ke-saath.

Pehle: last-30 records ka linearly-weighted average x days. Isme weekday pattern,
leave/maintenance ke din, festival effect aur forecast ki uncertainty — kuch nahi tha.

Ab (per bus):
  expected(day) = availability x shrunk_weekday_median_income(weekday(day))
  - availability  = last 60 din me kitne din bus ne income kamaya / 60
  - weekday median: last 90 din ke operating-day income ka median, har weekday ka
    (kam samples ho to overall median ki taraf shrink)
  - Default me festival din fit se bahar hote hain aur forecast "normal din" ka hai
    (UI festival uplift alag se dikhata hai). festival_aware=True par forecast
    window ke festival din multiplier se upar adjust hote hain.
  - Range (p10-p90): daily residual spread + availability variance se.

forecast_income_legacy() purana method backtest/comparison ke liye rakha gaya hai.
"""

from datetime import date, timedelta
import math

import numpy as np
import pandas as pd

from src.ml.robust_stats import shrink, MAD_TO_STD
from src.ml.festival_calendar import is_festival_window

FIT_WINDOW_DAYS   = 90
AVAIL_WINDOW_DAYS = 60
WEEKDAY_SHRINK_K  = 3
MIN_OPERATING_DAYS = 7      # isse kam data par weekday model reliable nahi
Z_P90 = 1.2816


def _prep(raw_rows):
    if not raw_rows:
        return pd.DataFrame()
    df = pd.DataFrame(raw_rows)
    if df.empty or not {"bus_number", "date", "income"}.issubset(df.columns):
        return pd.DataFrame()
    df["income"] = pd.to_numeric(df["income"], errors="coerce")
    df["date"]   = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["income", "date"])
    return df[df["income"] > 0]


def _festival_multipliers(raw_rows) -> dict:
    try:
        from src.ml.festival_aware_income import estimate_festival_income_multiplier
        return estimate_festival_income_multiplier(raw_rows)
    except Exception:
        return {}


def _forecast_one_bus(g: pd.DataFrame, forecast_days: int, festival_aware: bool,
                      fest_mult: float, start_date: date) -> dict:
    g = g.groupby("date", as_index=False)["income"].sum().sort_values("date")
    last = g["date"].max()

    win = g[g["date"] > last - pd.Timedelta(days=FIT_WINDOW_DAYS)].copy()
    win["is_festival"] = win["date"].apply(lambda d: is_festival_window(d)[0])
    fit = win[~win["is_festival"]]
    if len(fit) < MIN_OPERATING_DAYS:
        fit = win

    # availability: recent window me kitne din bus ne income kamaya
    span = min(AVAIL_WINDOW_DAYS, (last - g["date"].min()).days + 1)
    recent_ops = int((g["date"] > last - pd.Timedelta(days=span)).sum())
    avail = min(1.0, recent_ops / span) if span > 0 else 1.0

    incomes = fit["income"].values
    med_all = float(np.median(incomes))
    n_ops = len(fit)

    if n_ops < MIN_OPERATING_DAYS:
        # Bahut kam data — weekday model nahi, sirf simple estimate (range nahi dete)
        total = med_all * avail * forecast_days
        return {
            "forecast_income": round(total, 0), "avg_daily_income": round(med_all, 2),
            "basis_days": n_ops, "forecast_low": None, "forecast_high": None,
            "availability": round(avail, 2), "model": "simple (kam data)",
        }

    wd_med = {}
    for wd, gw in fit.groupby(fit["date"].dt.weekday):
        wd_med[int(wd)] = shrink(float(gw["income"].median()), len(gw), med_all, k=WEEKDAY_SHRINK_K)

    def m(wd):
        return wd_med.get(int(wd), med_all)

    # residual spread (weekday median ke around) — robust
    resid = fit["income"].values - np.array([m(d.weekday()) for d in fit["date"]])
    mad_r = float(np.median(np.abs(resid - np.median(resid)))) * MAD_TO_STD
    sd_r = max(mad_r, 0.05 * med_all)

    total, var_total = 0.0, 0.0
    for i in range(1, forecast_days + 1):
        d = start_date + timedelta(days=i)
        mu = m(d.weekday())
        if festival_aware and is_festival_window(d)[0]:
            mu *= fest_mult
        total += avail * mu
        var_total += avail * sd_r ** 2 + avail * (1 - avail) * mu ** 2
    sd_total = math.sqrt(var_total)

    return {
        "forecast_income": round(total, 0),
        "avg_daily_income": round(med_all, 2),
        "basis_days": n_ops,
        "forecast_low": round(max(0.0, total - Z_P90 * sd_total), 0),
        "forecast_high": round(total + Z_P90 * sd_total, 0),
        "availability": round(avail, 2),
        "model": "weekday-median",
    }


def forecast_income(raw_rows: list, forecast_days: int = 15, festival_aware: bool = False,
                    start_date: date = None) -> dict:
    """raw_rows: list of {"bus_number", "date", "income", ["actual_km"]} dicts.
    Returns: {bus: {"forecast_income","avg_daily_income","basis_days",
                    "forecast_low","forecast_high","availability","model"}}"""
    df = _prep(raw_rows)
    if df.empty:
        return {}
    start_date = start_date or date.today()
    mults = _festival_multipliers(raw_rows) if festival_aware else {}

    results = {}
    for bus, g in df.groupby("bus_number"):
        mult = min(max(mults.get(bus, {}).get("multiplier", 1.3), 1.0), 2.0)
        results[bus] = _forecast_one_bus(g, forecast_days, festival_aware, mult, start_date)
    return results


def forecast_income_legacy(raw_rows: list, forecast_days: int = 15) -> dict:
    """PURANA method (last-30 weighted average) — sirf backtest comparison ke liye."""
    df = _prep(raw_rows)
    if df.empty:
        return {}
    results = {}
    for bus, g in df.groupby("bus_number"):
        recent = g.sort_values("date").tail(30)
        n = len(recent)
        if n == 0:
            continue
        w = pd.Series(range(1, n + 1), index=recent.index)
        avg_daily = float((recent["income"] * w).sum() / w.sum())
        results[bus] = {"forecast_income": round(avg_daily * forecast_days, 0),
                        "avg_daily_income": round(avg_daily, 2), "basis_days": n}
    return results


def income_forecast_summary_rows(income_forecast: dict, diesel_forecast: dict = None, rate_per_litre: float = 95.69) -> list:
    rows = []
    diesel_forecast = diesel_forecast or {}
    for bus, f in income_forecast.items():
        row = {
            "Bus": bus,
            "Avg Daily Income (₹)": f["avg_daily_income"],
            "Forecast Income (₹)": f["forecast_income"],
            "Range p10–p90 (₹)": (
                f"{f['forecast_low']:,.0f} – {f['forecast_high']:,.0f}"
                if f.get("forecast_low") is not None else "—"
            ),
            "Operating days %": f"{f['availability'] * 100:.0f}%" if f.get("availability") is not None else "—",
            "Basis (days)": f["basis_days"],
        }
        d = diesel_forecast.get(bus)
        if d:
            est_diesel_cost = round(d.get("forecast_litres", 0) * rate_per_litre, 0)
            row["Est. Diesel Cost (₹)"] = est_diesel_cost
            row["Est. Net (₹)"] = round(f["forecast_income"] - est_diesel_cost, 0)
        rows.append(row)
    rows.sort(key=lambda r: r["Forecast Income (₹)"], reverse=True)
    return rows
