"""
Model evaluation — ML Hub page aur scripts/backtest.py dono yahin se chalte hain.

1) Forecast backtest (rolling-origin): har `step` din par origin chuno, sirf origin tak ka
   data do, agle `horizon` din ka forecast lo aur asli total se compare karo.
   WAPE = sum|err| / sum(actual)  (kam = behtar), Accuracy ~ (1 - WAPE) x 100.
   Purana (legacy) aur naya method same windows par compare hote hain.

2) Anomaly injection test: anomaly detectors ke paas "sahi/galat" labels nahi hote, isliye
   accuracy ko is tarah naapte hain — har point ko walk-forward (sirf pichla history dekh ke)
   score karo, phir wahi point `drop_pct` girawat ke saath dobara score karo:
     false alarm = clean points jo flag hue,  detection = girawat wale points jo flag hue.
   Purane (mean/std) aur naye (median/MAD) detector ko same points par compare karte hain.
"""
from datetime import timedelta

import numpy as np
import pandas as pd

from src.ml.robust_stats import robust_center_scale
from src.ml.income_forecast import forecast_income, forecast_income_legacy
from src.ml.diesel_forecast import forecast_diesel, forecast_diesel_legacy
from src.ml import mileage_anomaly as _mil
from src.ml import income_anomaly as _inc


# ══════════════════════════════════════════════
# 1. FORECAST BACKTEST
# ══════════════════════════════════════════════
MIN_HISTORY_RECORDS = 10   # income/diesel ke kam se kam itne (split ke baad) din ki history ke baad hi window evaluate hogi


def run_forecast_backtest(df: pd.DataFrame, horizon: int = 15, step: int = 7, min_history_days: int = 60) -> pd.DataFrame:
    """df columns: bus_number, date, income, actual_km, diesel (missing columns / NaN chalte hain).
    Returns: ek row per (bus, origin) — actual vs legacy vs new forecast.

    ✅ Income aur diesel ki windows ALAG-ALAG evaluate hoti hain: kisi target ki window tabhi gini jaati hai
    jab uski apni history `min_history_days` din purani ho aur kam se kam MIN_HISTORY_RECORDS records ho.
    (Pehle diesel ki purani dates ki wajah se income ki bahut saari windows us waqt chal jaati thin jab income
    ka data shuru hi nahi hua tha ya sirf 2-3 din ka tha — isse WAPE aur entry-density dono kharab dikhte the.)"""
    df = df.copy()
    for c in ("income", "actual_km", "diesel"):
        if c not in df.columns:
            df[c] = np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["bus_number"] = df["bus_number"].astype(str)
    df = df.dropna(subset=["date"])

    results = []
    for bus, g in df.groupby("bus_number"):
        last = g["date"].max()
        firsts = {t: g.loc[g[t] > 0, "date"].min() for t in ("income", "diesel")}
        starts = [f + timedelta(days=min_history_days) for f in firsts.values() if pd.notna(f)]
        if not starts:
            continue
        origin = min(starts)
        while origin + timedelta(days=horizon) <= last:
            hist = g[g["date"] <= origin]
            fut = g[(g["date"] > origin) & (g["date"] <= origin + timedelta(days=horizon))]
            h60 = hist[hist["date"] > origin - timedelta(days=60)]
            rec = {"bus": bus, "origin": origin.date()}

            for tgt, a_col, fn_new, fn_old, cols in (
                ("income", "actual_income", forecast_income, forecast_income_legacy, ["bus_number", "date", "income", "actual_km"]),
                ("diesel", "actual_diesel", forecast_diesel, forecast_diesel_legacy, ["bus_number", "date", "diesel"]),
            ):
                f0 = firsts[tgt]
                h_rows = hist[hist[tgt] > 0]
                eligible = pd.notna(f0) and origin >= f0 + timedelta(days=min_history_days) and len(h_rows) >= MIN_HISTORY_RECORDS
                rec[a_col] = float(fut[tgt].fillna(0).sum()) if eligible else np.nan
                rec[f"{tgt}_days_hist"] = float((h60[tgt] > 0).sum() / 60 * horizon) if eligible else np.nan
                rec[f"{tgt}_days_future"] = float((fut[tgt] > 0).sum()) if eligible else np.nan
                if not eligible:
                    continue
                rows_ = h_rows[cols].astype({"date": str}).to_dict("records")
                if tgt == "income":
                    rec["income_new"] = fn_new(rows_, horizon, start_date=origin.date()).get(bus, {}).get("forecast_income")
                    rec["income_legacy"] = fn_old(rows_, horizon).get(bus, {}).get("forecast_income")
                else:
                    rec["diesel_new"] = fn_new(rows_, horizon).get(bus, {}).get("forecast_litres")
                    rec["diesel_legacy"] = fn_old(rows_, horizon).get(bus, {}).get("forecast_litres")
            results.append(rec)
            origin += timedelta(days=step)
    return pd.DataFrame(results)


def wape(actual: pd.Series, pred: pd.Series):
    m = actual.notna() & pred.notna()
    if not m.any():
        return None
    return float((actual[m] - pred[m]).abs().sum() / max(actual[m].abs().sum(), 1e-9))


def summarize_backtest(res: pd.DataFrame) -> pd.DataFrame:
    """Per bus + ALL (pooled) + MEDIAN (bus-wise median): windows, WAPE (legacy/new), accuracy %, verdict.

    - Accuracy = (1 - WAPE) x 100, lekin WAPE >= 100% par None (forecast asli se zyada galat hai —
      isse '0%' dikhana bhi galat tha).
    - ALL pooled hota hai, isliye ek kharab bus poore number ko kheench leta hai; MEDIAN uss se bachata hai.
    - *_days_hist / *_days_future: entry ka density (har horizon me kitne din ki entry thi vs asli me mili).
      *_gap = True jab >=25% windows me entries bus ke normal density ki 60% se kam hon — tab problem
      forecast ki nahi, data-entry gaps ki hoti hai."""
    if res.empty:
        return pd.DataFrame()

    def _row(bus, g):
        row = {"bus": bus, "windows": len(g)}
        for tgt, a in (("income", "actual_income"), ("diesel", "actual_diesel")):
            row[f"{tgt}_windows"] = int(g[f"{tgt}_new"].notna().sum()) if f"{tgt}_new" in g else 0
            w = {}
            for m in ("legacy", "new"):
                col = f"{tgt}_{m}"
                w[m] = wape(g[a], g[col]) if col in g else None
                row[f"{tgt}_{m}_wape"] = w[m]
                row[f"{tgt}_{m}_acc"] = None if (w[m] is None or w[m] >= 1) else (1 - w[m]) * 100
            for k in ("hist", "future"):
                c = f"{tgt}_days_{k}"
                row[c] = float(g[c].mean()) if c in g else None
            # Gap: bus ke apne "poore density" (90th percentile) ke muqable kitni windows me entries bahut kam mili
            fcol = g.get(f"{tgt}_days_future")
            ref = float(fcol.quantile(0.9)) if fcol is not None and len(fcol) else 0.0
            row[f"{tgt}_gap"] = bool(ref >= 3 and float((fcol < 0.6 * ref).mean()) >= 0.25)
            if w["legacy"] is None or w["new"] is None:
                row[f"{tgt}_winner"] = "—"
            elif min(w["legacy"], w["new"]) >= 1:
                row[f"{tgt}_winner"] = "❌ Data check"
            else:
                row[f"{tgt}_winner"] = "✅ Naya" if w["new"] <= w["legacy"] else "⚠️ Purana"
        return row

    rows = [_row(bus, g) for bus, g in res.groupby("bus")]
    per_bus = pd.DataFrame(rows)
    pooled = _row("ALL", res)
    med = {"bus": "MEDIAN", "windows": int(per_bus["windows"].sum())}
    for tgt in ("income", "diesel"):
        med[f"{tgt}_windows"] = int(per_bus[f"{tgt}_windows"].sum())
        for m in ("legacy", "new"):
            v = per_bus[f"{tgt}_{m}_wape"].dropna()
            med[f"{tgt}_{m}_wape"] = float(v.median()) if len(v) else None
            med[f"{tgt}_{m}_acc"] = None if (med[f"{tgt}_{m}_wape"] is None or med[f"{tgt}_{m}_wape"] >= 1) \
                else (1 - med[f"{tgt}_{m}_wape"]) * 100
        for k in ("hist", "future"):
            med[f"{tgt}_days_{k}"] = float(per_bus[f"{tgt}_days_{k}"].median())
        med[f"{tgt}_gap"] = bool(per_bus[f"{tgt}_gap"].any())
        lw, nw = med[f"{tgt}_legacy_wape"], med[f"{tgt}_new_wape"]
        med[f"{tgt}_winner"] = "—" if lw is None or nw is None else (
            "❌ Data check" if min(lw, nw) >= 1 else ("✅ Naya" if nw <= lw else "⚠️ Purana"))
    return pd.concat([per_bus, pd.DataFrame([pooled, med])], ignore_index=True)


# ══════════════════════════════════════════════
# 2. ANOMALY INJECTION TEST
# ══════════════════════════════════════════════
def mileage_series(raw_rows: list) -> dict:
    """{bus: np.array of km/L (chronological, physically-possible only)}"""
    if not raw_rows:
        return {}
    df = pd.DataFrame(raw_rows)
    if df.empty or not {"diesel", "diesel_km"}.issubset(df.columns):
        return {}
    df["diesel"] = pd.to_numeric(df["diesel"], errors="coerce")
    df["diesel_km"] = pd.to_numeric(df["diesel_km"], errors="coerce")
    df = df[(df["diesel"] > 0) & (df["diesel_km"] > 0)]
    if "date" in df.columns:
        df = df.assign(date=pd.to_datetime(df["date"], errors="coerce")).sort_values("date", kind="stable")
    df["v"] = df["diesel_km"] / df["diesel"]
    out = {}
    for bus, g in df.groupby("bus_number"):
        lo, hi = _mil._bounds(str(bus))
        v = g["v"][(g["v"] >= lo) & (g["v"] <= hi)].values
        if len(v):
            out[str(bus)] = v
    return out


def income_per_km_series(raw_rows: list) -> dict:
    if not raw_rows:
        return {}
    df = pd.DataFrame(raw_rows)
    if df.empty or not {"income", "actual_km"}.issubset(df.columns):
        return {}
    df["income"] = pd.to_numeric(df["income"], errors="coerce")
    df["actual_km"] = pd.to_numeric(df["actual_km"], errors="coerce")
    df = df[(df["income"] > 0) & (df["actual_km"] > 0)]
    if "date" in df.columns:
        df = df.assign(date=pd.to_datetime(df["date"], errors="coerce")).sort_values("date", kind="stable")
    df["v"] = df["income"] / df["actual_km"]
    return {str(b): g["v"].values for b, g in df.groupby("bus_number") if len(g)}


def _legacy_flag(prev: np.ndarray, x: float, thr: float):
    """PURANA detector: poori history ka mean/std, kam se kam 5 records."""
    if len(prev) < 5:
        return None
    sd = float(np.std(prev))
    if sd <= 0:
        return None
    return (x - float(np.mean(prev))) / sd <= thr


def _new_flag(prev: np.ndarray, x: float, thr: float, min_hist: int, window: int, min_rel: float):
    """NAYA detector: recent window ka median/MAD, kam se kam `min_hist` records."""
    prev = prev[-window:]
    if len(prev) < min_hist:
        return None
    med, scale = robust_center_scale(prev, min_rel_spread=min_rel)
    return (x - med) / scale <= thr


def injection_test(series_by_bus: dict, kind: str = "mileage", drop_pct: float = 20.0, max_points: int = 300) -> pd.DataFrame:
    """kind: "mileage" ya "income". Returns per-bus + ALL: Points, false-alarm % aur detection %
    (legacy vs new) — dono sirf un points par jahan DONO detectors active hon (fair comparison)."""
    if kind == "mileage":
        thr, min_hist, window, min_rel = _mil.CHECK_Z_THRESHOLD, _mil.MIN_HISTORY_FOR_ML, _mil.WINDOW, _mil.MIN_REL_SPREAD
    else:
        thr, min_hist, window, min_rel = _inc.CHECK_Z_THRESHOLD, _inc.MIN_HISTORY_FOR_ML, _inc.WINDOW, _inc.MIN_REL_SPREAD
    factor = 1 - drop_pct / 100.0

    per_bus, all_counts = [], np.zeros(5)   # n, legacy_fa, new_fa, legacy_det, new_det
    for bus, vals in sorted(series_by_bus.items()):
        start = max(min_hist, len(vals) - max_points)
        n = lfa = nfa = ldet = ndet = 0
        for i in range(start, len(vals)):
            prev, x = vals[:i], float(vals[i])
            l_clean, n_clean = _legacy_flag(prev, x, thr), _new_flag(prev, x, thr, min_hist, window, min_rel)
            l_inj, n_inj = _legacy_flag(prev, x * factor, thr), _new_flag(prev, x * factor, thr, min_hist, window, min_rel)
            if None in (l_clean, n_clean, l_inj, n_inj):
                continue
            n += 1
            lfa += l_clean; nfa += n_clean; ldet += l_inj; ndet += n_inj
        if n:
            per_bus.append((bus, n, lfa, nfa, ldet, ndet))
            all_counts += np.array([n, lfa, nfa, ldet, ndet], dtype=float)

    def _row(bus, n, lfa, nfa, ldet, ndet):
        return {"Bus": bus, "Points": int(n),
                "legacy_false_alarm": 100 * lfa / n, "new_false_alarm": 100 * nfa / n,
                "legacy_detection": 100 * ldet / n, "new_detection": 100 * ndet / n}

    rows = [_row(*r) for r in per_bus]
    if all_counts[0] > 0:
        rows.append(_row("ALL", *all_counts))
    return pd.DataFrame(rows)
