"""
Forecast backtest — purane vs naye methods ko APNE real data par compare karo.

Rolling-origin: har `--step` din par origin chuno, sirf origin tak ka data do, agle
`--horizon` din ka forecast lo, aur asli total se compare karo (WAPE = sum|err| / sum actual;
kam = behtar). Jo method per-bus WAPE me jeete wahi rakho.

Run (CSV se — columns: bus_number,date,income,actual_km,diesel):
    python -m scripts.backtest --csv fleet.csv
Run (seedha Supabase se; env: SUPABASE_URL, SUPABASE_KEY):
    python -m scripts.backtest --supabase
"""
import argparse
import os
import sys
from datetime import timedelta

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.ml.income_forecast import forecast_income, forecast_income_legacy       # noqa: E402
from src.ml.diesel_forecast import forecast_diesel, forecast_diesel_legacy       # noqa: E402


def load_supabase() -> pd.DataFrame:
    from supabase import create_client
    sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    rows, start, page = [], 0, 1000
    while True:
        r = (sb.table("vehicle_records").select("bus_number, date, income, actual_km, diesel")
             .order("date").order("bus_number").range(start, start + page - 1).execute().data or [])
        rows += r
        if len(r) < page:
            break
        start += page
    return pd.DataFrame(rows)


def run(df: pd.DataFrame, horizon: int = 15, step: int = 7, min_history_days: int = 60) -> pd.DataFrame:
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    for c in ("income", "actual_km", "diesel"):
        df[c] = pd.to_numeric(df.get(c), errors="coerce")
    results = []
    for bus, g in df.groupby("bus_number"):
        first, last = g["date"].min(), g["date"].max()
        origin = first + timedelta(days=min_history_days)
        while origin + timedelta(days=horizon) <= last:
            hist = g[g["date"] <= origin]
            fut = g[(g["date"] > origin) & (g["date"] <= origin + timedelta(days=horizon))]
            inc_rows = hist[hist["income"] > 0][["bus_number", "date", "income", "actual_km"]].astype({"date": str}).to_dict("records")
            die_rows = hist[hist["diesel"] > 0][["bus_number", "date", "diesel"]].astype({"date": str}).to_dict("records")
            actual_inc, actual_die = float(fut["income"].fillna(0).sum()), float(fut["diesel"].fillna(0).sum())
            rec = {"bus": bus, "origin": origin.date(), "actual_income": actual_inc, "actual_diesel": actual_die}
            if inc_rows:
                rec["income_new"] = forecast_income(inc_rows, horizon, start_date=origin.date()).get(bus, {}).get("forecast_income")
                rec["income_legacy"] = forecast_income_legacy(inc_rows, horizon).get(bus, {}).get("forecast_income")
            if die_rows:
                rec["diesel_new"] = forecast_diesel(die_rows, horizon).get(bus, {}).get("forecast_litres")
                rec["diesel_legacy"] = forecast_diesel_legacy(die_rows, horizon).get(bus, {}).get("forecast_litres")
            results.append(rec)
            origin += timedelta(days=step)
    return pd.DataFrame(results)


def wape(actual: pd.Series, pred: pd.Series) -> float:
    m = actual.notna() & pred.notna()
    return float((actual[m] - pred[m]).abs().sum() / max(actual[m].abs().sum(), 1e-9))


def summarize(res: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for bus, g in list(res.groupby("bus")) + [("ALL", res)]:
        row = {"bus": bus, "windows": len(g)}
        for tgt, a in (("income", "actual_income"), ("diesel", "actual_diesel")):
            for m in ("legacy", "new"):
                col = f"{tgt}_{m}"
                row[f"{col} WAPE"] = round(wape(g[a], g[col]), 3) if col in g else None
        rows.append(row)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv")
    ap.add_argument("--supabase", action="store_true")
    ap.add_argument("--horizon", type=int, default=15)
    ap.add_argument("--step", type=int, default=7)
    a = ap.parse_args()
    if not a.csv and not a.supabase:
        ap.error("--csv ya --supabase do")
    data = pd.read_csv(a.csv, dtype={"bus_number": str}) if a.csv else load_supabase()
    out = summarize(run(data, a.horizon, a.step))
    pd.set_option("display.width", 200)
    print(out.to_string(index=False))
    print("\nWAPE kam = behtar. Naya method tabhi rakho jab uska WAPE legacy se kam ho (per bus).")
