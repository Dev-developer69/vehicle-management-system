"""ML modules ke sanity tests — synthetic fleet data par (koi Supabase/Streamlit session nahi chahiye).
Run: pytest tests/test_ml.py -q
"""
import numpy as np
import pandas as pd
import pytest

from src.ml.mileage_anomaly import (
    compute_mileage_baseline, mileage_zscore, mileage_alert_status, baseline_summary_rows,
)
from src.ml.income_anomaly import compute_income_baseline, income_zscore, income_alert_status
from src.ml.income_forecast import forecast_income, forecast_income_legacy, income_forecast_summary_rows
from src.ml.diesel_forecast import forecast_diesel, forecast_diesel_legacy
from src.ml.multivariate_anomaly import detect_multivariate_anomalies
from src.ml.driver_clustering import cluster_drivers
from src.ml.health_score import compute_health_score


def make_fleet(n_days=240, seed=0, buses=("7389", "2350")):
    rng = np.random.default_rng(seed)
    rows = []
    end = pd.Timestamp.today().normalize() - pd.Timedelta(days=1)
    for bus in buses:
        for i in range(n_days):
            d = end - pd.Timedelta(days=n_days - 1 - i)
            if rng.random() < 0.1:          # ~10% leave
                continue
            km = rng.normal(300, 15)
            wd_factor = 1.25 if d.weekday() == 6 else 1.0   # Sunday zyada income
            ipk = rng.normal(30, 1.5) * wd_factor
            kmpl = rng.normal(5.0, 0.2)
            rows.append({
                "bus_number": bus, "date": d.date().isoformat(),
                "actual_km": km, "income": km * ipk,
                "diesel": km / kmpl, "diesel_km": km,
            })
    return rows


def test_mileage_baseline_is_robust_to_outliers():
    rows = make_fleet()
    clean = compute_mileage_baseline(rows)["7389"]["median"]
    dirty_rows = rows + [{"bus_number": "7389", "date": "2020-01-01", "diesel": 1, "diesel_km": 61}] * 3
    dirty = compute_mileage_baseline(dirty_rows)["7389"]["median"]
    assert abs(clean - dirty) < 0.1                      # impossible 61 km/L entries ne baseline nahi bigaada
    assert 4.7 < clean < 5.3


def test_mileage_alerts():
    base = compute_mileage_baseline(make_fleet())
    assert mileage_alert_status("7389", 300, 60, 5.0, base) == "✅ Normal"
    assert mileage_alert_status("7389", 300, 80, 3.75, base) in ("🚨 Red flag", "⚠️ Check")   # ~25% girawat
    assert mileage_alert_status("7389", 0, 40, None, base) == "🚨 Red flag"                      # diesel liya, 0 KM
    assert mileage_alert_status("7389", 300, 5, 61.0, base) == "⚠️ Check"                        # impossible value
    assert mileage_zscore("7389", 5.0, base) is not None


def test_mileage_drift_detected():
    rows = make_fleet(n_days=200)
    df = pd.DataFrame(rows)
    last = df.index[df.bus_number == "7389"][-35:]
    df.loc[last, "diesel"] = df.loc[last, "diesel_km"] / 4.2      # last ~35 records me mileage 5.0 -> 4.2
    base = compute_mileage_baseline(df.to_dict("records"))
    assert base["7389"]["drift"] != "—"
    assert base["2350"]["drift"] == "—"
    assert any(r["Drift"] != "—" for r in baseline_summary_rows(base))


def test_new_bus_uses_fallback():
    rows = make_fleet(n_days=10)
    base = compute_mileage_baseline(rows)
    assert mileage_zscore("7389", 5.0, base) is None
    assert mileage_alert_status("7389", 300, 80, 4.0, base) == "⚠️ Check"   # < FALLBACK_MIN_MILEAGE


def test_income_baseline_weekday_adjustment():
    rows = make_fleet(n_days=300)
    base = compute_income_baseline(rows)
    assert base["7389"]["weekday"].get(6, 1.0) > 1.1                # Sunday factor seekha
    # Sunday ka normal-high income/km flag nahi hona chahiye, weekday par wahi value low-side nahi
    sunday = next(pd.Timestamp(r["date"]) for r in rows if pd.Timestamp(r["date"]).weekday() == 6)
    z_sun = income_zscore("7389", 37.5, base, sunday)
    z_plain = income_zscore("7389", 37.5, base)
    assert z_sun < z_plain                                          # weekday-adjusted expected zyada hai
    assert income_alert_status("7389", 300, 20.0, base, sunday) in ("🚨 Red flag", "⚠️ Check")
    assert income_alert_status("7389", 300, 37.5, base, sunday) == "✅ Normal"   # Sunday ka normal income flag nahi hona chahiye


def test_income_forecast_beats_or_matches_legacy_and_has_range():
    rows = make_fleet(n_days=300)
    f = forecast_income(rows, 15)
    assert set(f) == {"7389", "2350"}
    for v in f.values():
        assert v["forecast_low"] <= v["forecast_income"] <= v["forecast_high"]
        assert 0.7 < v["availability"] <= 1.0
    assert income_forecast_summary_rows(f)[0]["Range p10–p90 (₹)"] != "—"
    # festival_aware kabhi normal se kam nahi hona chahiye
    ff = forecast_income(rows, 15, festival_aware=True)
    assert all(ff[b]["forecast_income"] >= f[b]["forecast_income"] for b in f)
    assert forecast_income_legacy(rows, 15)                         # legacy abhi bhi chalta hai


def test_income_forecast_few_rows_and_empty():
    assert forecast_income([], 15) == {}
    few = make_fleet(n_days=8)
    out = forecast_income(few, 15)
    assert all(v["forecast_low"] is None or v["forecast_low"] >= 0 for v in out.values())


def test_diesel_forecast_rate_based():
    rows = make_fleet(n_days=120)
    # sirf har 3rd din fill record karo (lumpy fills) — total litres wahi
    df = pd.DataFrame(rows)
    df["grp"] = np.arange(len(df)) // 3
    fills = df.groupby(["bus_number", "grp"]).agg(date=("date", "last"), diesel=("diesel", "sum")).reset_index()[["bus_number", "date", "diesel"]]
    true_daily = df[df.bus_number == "7389"].tail(30).diesel.sum() / 30
    new = forecast_diesel(fills.to_dict("records"), 15)["7389"]
    old = forecast_diesel_legacy(fills.to_dict("records"), 15)["7389"]
    assert abs(new["avg_daily"] - true_daily) / true_daily < 0.2
    assert abs(new["avg_daily"] - true_daily) < abs(old["avg_daily"] - true_daily)   # purana fill-days par average karke zyada bataata tha
    assert new["trend"]


def test_multivariate_flags_few_and_catches_planted_anomaly():
    rows = pd.DataFrame(make_fleet(n_days=200))
    rows["km_per_litre"] = rows.diesel_km / rows.diesel
    rows["income_per_km"] = rows.income / rows.actual_km
    rows["date"] = pd.to_datetime(rows["date"])
    base_flags = detect_multivariate_anomalies(rows)["is_anomaly"].mean()
    assert base_flags < 0.05                                         # IsolationForest ke 10% se kam
    planted = rows.copy()
    planted.loc[planted.index[10], ["km_per_litre", "income_per_km", "actual_km"]] = [2.0, 8.0, 80.0]
    out = detect_multivariate_anomalies(planted)
    assert bool(out.loc[planted.index[10], "is_anomaly"])
    assert out.loc[planted.index[10], "anomaly_score"] < 0
    few = detect_multivariate_anomalies(rows.head(20))
    assert not few["is_anomaly"].any()                               # kam records => skip


def test_driver_scoring_no_forced_bad_group():
    same = pd.DataFrame({
        "Driver": list("ABCDE"), "Total_KM": [3000, 3100, 2900, 3050, 2950], "Avg_KM_Day": [300] * 5,
        "Days": [10] * 5, "Avg_Efficiency": [95, 95.5, 94.8, 95.2, 95.1], "Income": [90000, 93000, 87000, 91500, 88500],
    })
    cats = cluster_drivers(same)["Category"].unique()
    assert "🟠 Needs Attention" not in cats                           # sab similar => koi forced "bad" group nahi

    mixed = same.copy()
    mixed.loc[4, ["Avg_Efficiency", "Income"]] = [70, 45000]
    mixed.loc[0, ["Avg_Efficiency", "Income"]] = [110, 130000]
    out = cluster_drivers(mixed).set_index("Driver")["Category"]
    assert out["E"] == "🟠 Needs Attention"
    assert out["A"] == "🟢 Top Performer"

    low_days = mixed.copy(); low_days.loc[4, "Days"] = 2
    assert cluster_drivers(low_days).set_index("Driver").loc["E", "Category"] == "⏳ Kam data"
    assert (cluster_drivers(same.head(2))["Category"] == "—").all()


def test_health_score_unchanged_behaviour():
    h = compute_health_score(-2.0, -1.0, 5)
    assert h["score"] == 100 - 20 - 10 - 10


def test_backtest_flags_data_entry_gaps_instead_of_fake_accuracy():
    from src.ml.evaluation import run_forecast_backtest, summarize_backtest
    rows = pd.DataFrame(make_fleet(n_days=300, seed=7, buses=("7389", "2350")))
    rows["date"] = pd.to_datetime(rows["date"])
    cutoff = rows["date"].max() - pd.Timedelta(days=150)
    # bus 7389: pichle 150 din me 85% entries gayab (data-entry gap) — model ki galti nahi, data ki
    drop = (rows["bus_number"] == "7389") & (rows["date"] > cutoff) & (np.arange(len(rows)) % 7 != 0)
    s = summarize_backtest(run_forecast_backtest(rows[~drop], horizon=15, step=7))
    gap, ok = s[s.bus == "7389"].iloc[0], s[s.bus == "2350"].iloc[0]
    assert gap["income_gap"] and not ok["income_gap"]
    assert gap["income_new_wape"] > ok["income_new_wape"] * 3
    assert gap["income_legacy_wape"] >= 1                         # purana method gap me 100%+ galat
    assert gap["income_new_wape"] < gap["income_legacy_wape"]    # naya availability se adapt karta hai
    assert pd.isna(gap["income_legacy_acc"])                      # WAPE>=100% => accuracy None, '0%' nahi
    assert "MEDIAN" in set(s.bus) and "ALL" in set(s.bus)


def test_backtest_income_windows_start_only_after_income_history():
    """Diesel ka data income se pehle shuru ho (7389 jaisa) — income ki windows tab tak nahi chalni chahiye."""
    from src.ml.evaluation import run_forecast_backtest, summarize_backtest
    rows = pd.DataFrame(make_fleet(n_days=400, seed=11, buses=("7389",)))
    rows["date"] = pd.to_datetime(rows["date"])
    income_start = rows["date"].min() + pd.Timedelta(days=250)
    rows.loc[rows["date"] < income_start, ["income", "actual_km"]] = np.nan        # sirf diesel purana
    res = run_forecast_backtest(rows, horizon=15, step=7)
    inc = res[res["income_new"].notna()]
    assert pd.Timestamp(inc["origin"].min()) >= income_start + pd.Timedelta(days=60)
    s = summarize_backtest(res).set_index("bus")
    assert s.loc["7389", "income_windows"] < s.loc["7389", "diesel_windows"]       # diesel ki windows zyada
    assert s.loc["7389", "income_days_hist"] > 9                                  # density ab sahi (pehle ~4 dikhta tha)
    assert s.loc["7389", "income_new_wape"] < 0.3                                 # artifact hata to WAPE theek
