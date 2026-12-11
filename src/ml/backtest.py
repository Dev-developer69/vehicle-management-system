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
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.ml.evaluation import run_forecast_backtest, summarize_backtest         # noqa: E402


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
    return run_forecast_backtest(df, horizon, step, min_history_days)


def summarize(res: pd.DataFrame) -> pd.DataFrame:
    s = summarize_backtest(res)
    cols = ["bus", "windows", "income_legacy_wape", "income_new_wape", "diesel_legacy_wape", "diesel_new_wape"]
    return s[cols].round(3) if not s.empty else s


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
