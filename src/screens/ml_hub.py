"""
ML Hub — app ke saare machine-learning models, unke output aur ACCURACY ek jagah.

Tabs:
  🎯 Accuracy   — forecast backtest (purana vs naya, WAPE/accuracy %) + anomaly injection test
                  (detection vs false-alarm) + data quality
  🚨 Anomalies  — mileage / income-per-km baselines + charts, multivariate (combined) anomalies
  🔮 Forecasts  — agle 15 din ka income (range ke saath) aur diesel forecast
  🧑‍✈️ Drivers & Health — driver score/category, fleet health score
  🧠 Models     — saare models ki list: method, kitna data chahiye, live status

Sirf admin/manager (app.py me ANALYTICS_PAGES se). Heavy evaluation button dabane par hi chalta hai.
Rakho: src/screens/ml_hub.py
"""
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.db import (
    get_diesel_records_raw, get_income_records_raw,
    get_dated_income_records_raw, get_dated_diesel_records_raw,
)
from src.screens.analytics_common import load_records
from src.ui.analytics_ui import page_header, kpi_row, plot, table, PALETTE
from src.ml import mileage_anomaly as MIL
from src.ml import income_anomaly as INC
from src.ml.mileage_anomaly import (
    compute_mileage_baseline, mileage_zscore, baseline_summary_rows,
)
from src.ml.income_anomaly import (
    compute_income_baseline, income_zscore, income_baseline_summary_rows,
)
from src.ml.multivariate_anomaly import detect_multivariate_anomalies, MIN_RECORDS_FOR_MCD
from src.ml.income_forecast import forecast_income, income_forecast_summary_rows
from src.ml.diesel_forecast import forecast_diesel, forecast_summary_rows
from src.ml.driver_clustering import cluster_drivers
from src.ml.health_score import compute_fleet_health
from src.ml.festival_calendar import get_upcoming_festivals
from src.ml.evaluation import (
    run_forecast_backtest, summarize_backtest,
    mileage_series, income_per_km_series, injection_test,
)

DIESEL_RATE = 95.69          # forecast ka est. cost dikhane ke liye (vehicle_records ke Quick Overview jaisa)
GREEN, RED, AMBER, BLUE = ("#34D399", "#16A34A"), ("#F87171", "#DC2626"), ("#FFB347", "#d97706"), ("#60A5FA", "#2563EB")


# ───────────────────────── data ─────────────────────────
def _split_combines(rows: list, fields: list):
    """Quick Overview jaisa hi: 'Kayi Din Ka KM Combine' wali dates ka total group ke saare dino me barabar baant do.
    Returns (rows, error_text|None) — error chup-chaap nahi nigalte, page par dikhate hain."""
    try:
        from src.screens.vehicle_records import _split_km_combines_for_forecast
        return _split_km_combines_for_forecast(rows, fields), None
    except Exception as e:
        return rows, f"{type(e).__name__}: {e}"


def _load_raw(buses: tuple) -> dict:
    b = list(buses)
    return {
        "diesel": get_diesel_records_raw(b),            # bus_number, date, diesel, diesel_km
        "income": get_income_records_raw(b),            # bus_number, date, income, actual_km
        "inc_dated": get_dated_income_records_raw(b),   # forecast / backtest
        "die_dated": get_dated_diesel_records_raw(b),
    }


def _bt_frame(inc_rows: list, die_rows: list) -> pd.DataFrame:
    a = pd.DataFrame(inc_rows, columns=["bus_number", "date", "income", "actual_km"])
    d = pd.DataFrame(die_rows, columns=["bus_number", "date", "diesel"])
    for f in (a, d):
        f["date"] = pd.to_datetime(f["date"], errors="coerce").dt.normalize()
        f["bus_number"] = f["bus_number"].astype(str)
    a = a.groupby(["bus_number", "date"], as_index=False).agg(income=("income", "sum"), actual_km=("actual_km", "sum"))
    d = d.groupby(["bus_number", "date"], as_index=False).agg(diesel=("diesel", "sum"))
    return a.merge(d, on=["bus_number", "date"], how="outer")


def _pct(v, nd=1):
    return "—" if v is None or pd.isna(v) else f"{v:.{nd}f}%"


# ───────────────────────── 🎯 Accuracy ─────────────────────────
def _tab_accuracy(buses: tuple, raw: dict):
    st.markdown("### 🎯 Models kitne accurate hain?")
    st.caption(
        "Forecast: purane data par 'pichle din' se forecast karke asli result se compare (WAPE kam = behtar, "
        "Accuracy ≈ 100 − WAPE). Anomaly: sach/jhooth ka label nahi hota, isliye har point ko jaan-boojh ke "
        "girawat ke saath dobara jaancha jaata hai — kitne pakde (detection) aur kitne normal din galat flag hue (false alarm)."
    )
    c1, c2, c3 = st.columns([2, 2, 2])
    horizon = c1.selectbox("Forecast horizon (din)", [7, 15, 30], index=1, key="mlh_horizon")
    drop = c2.slider("Girawat jo detector ko pakadni hai (%)", 10, 40, 20, key="mlh_drop")
    run = c3.button("▶ Evaluation chalao", type="primary", key="mlh_run", width="stretch")

    cache_key = (buses, horizon, drop)
    if run:
        with st.spinner("Backtest chal raha hai… (kuch seconds lag sakte hain)"):
            inc, err1 = _split_combines(raw["inc_dated"], ["income", "actual_km"])
            die, err2 = _split_combines(raw["die_dated"], ["diesel"])
            frame = _bt_frame(inc, die)
            res = run_forecast_backtest(frame, horizon=horizon, step=7) if not frame.empty else pd.DataFrame()
            st.session_state["mlh_eval"] = {
                "key": cache_key, "ts": datetime.now().strftime("%d %b %Y, %H:%M"),
                "split_err": err1 or err2,
                "split_added": {"income": len(inc) - len(raw["inc_dated"]), "diesel": len(die) - len(raw["die_dated"])},
                "res": res, "summary": summarize_backtest(res),
                "mil": injection_test(mileage_series(raw["diesel"]), "mileage", drop),
                "inc": injection_test(income_per_km_series(raw["income"]), "income", drop),
            }

    ev = st.session_state.get("mlh_eval")
    if not ev:
        st.info("▶ 'Evaluation chalao' dabao — result yahin dikhega.")
    else:
        if ev["key"] != cache_key:
            st.warning("Ye result pichli settings/buses ka hai — naya result ke liye dobara chalao.")
        st.caption(f"Last run: {ev['ts']}")
        if ev.get("split_err"):
            st.error(f"⚠️ 'Kayi Din Ka KM Combine' groups apply nahi hue ({ev['split_err']}). Combined payments ek hi din ka "
                     "lump maane jaayenge, isliye ye result kharab/sparse dikh sakta hai.")
        else:
            added = ev.get("split_added", {})
            st.caption(f"✅ Combined-days groups apply hue — income ke liye {added.get('income', 0)} aur diesel ke liye "
                       f"{added.get('diesel', 0)} extra din-rows banayi gayi (multi-day payment har din me barabar baanta).")
        _show_forecast_accuracy(ev)
        _show_injection(ev, drop)
    _show_data_quality(raw)


def _show_forecast_accuracy(ev: dict):
    st.markdown("#### 🔮 Forecast accuracy (backtest)")
    s = ev["summary"]
    if s is None or s.empty:
        st.info("Backtest ke liye kam se kam ~75 din ka data chahiye (60 din history + horizon).")
        return
    med = s[s["bus"] == "MEDIAN"].iloc[0]
    per_bus = s[~s["bus"].isin(["ALL", "MEDIAN"])]

    def _acc(row, tgt, m):
        a = row[f"{tgt}_{m}_acc"]
        return "—" if a is None or pd.isna(a) else _pct(a)

    def _sub(row, tgt):
        w = row[f"{tgt}_new_wape"]
        extra = "" if w is None or pd.isna(w) or w < 1 else f" · WAPE {w * 100:.0f}% (bharosemand nahi)"
        return f"Purana: {_acc(row, tgt, 'legacy')}{extra}"

    kpi_row([
        ("Income forecast accuracy", _acc(med, "income", "new"), _sub(med, "income") + " · median bus", *GREEN),
        ("Diesel forecast accuracy", _acc(med, "diesel", "new"), _sub(med, "diesel") + " · median bus", *BLUE),
        ("Test windows", f"{int(med['income_windows'])}", f"income · diesel: {int(med['diesel_windows'])} (har 7 din)", *AMBER),
    ])

    bad = per_bus[(per_bus[["income_new_wape", "income_legacy_wape"]].min(axis=1) >= 1)
                  | (per_bus[["diesel_new_wape", "diesel_legacy_wape"]].min(axis=1) >= 1)
                  | per_bus["income_gap"] | per_bus["diesel_gap"]]
    if not bad.empty:
        st.warning(
            "⚠️ Ye buses forecast ke liye bharosemand nahi: **" + ", ".join(bad["bus"]) + "**. "
            "Jab WAPE 100% se upar ho ya 'Entry din' history ke muqable asli window me bahut kam hon, "
            "to problem model ki nahi, data ki hoti hai — entries bichh-bichh me bhari gayi, kai din chhoot gaye, "
            "ya bus ka data do naam se bat gaya (jaise 7389 aur AT7389). Neeche 'Entry din' columns dekho."
        )

    t = pd.DataFrame({
        "Bus": s["bus"].replace({"ALL": "ALL (pooled)", "MEDIAN": "MEDIAN bus"}),
        "Windows (income)": s["income_windows"],
        "Income WAPE (purana)": s["income_legacy_wape"] * 100,
        "Income WAPE (naya)": s["income_new_wape"] * 100,
        "Income": s["income_winner"],
        "Entry din /15 (history → asli)": [
            "—" if pd.isna(h) or pd.isna(f) else f"{h:.1f} → {f:.1f}" + (" ⚠️" if g else "")
            for h, f, g in zip(s["income_days_hist"], s["income_days_future"], s["income_gap"])],
        "Windows (diesel)": s["diesel_windows"],
        "Diesel WAPE (purana)": s["diesel_legacy_wape"] * 100,
        "Diesel WAPE (naya)": s["diesel_new_wape"] * 100,
        "Diesel": s["diesel_winner"],
        "Fill din /15 (history → asli)": [
            "—" if pd.isna(h) or pd.isna(f) else f"{h:.1f} → {f:.1f}" + (" ⚠️" if g else "")
            for h, f, g in zip(s["diesel_days_hist"], s["diesel_days_future"], s["diesel_gap"])],
    })
    pct = lambda v: "" if pd.isna(v) else f"{v:.1f}%"
    table(t, formats={"Windows (income)": "{:,.0f}", "Windows (diesel)": "{:,.0f}", "Income WAPE (purana)": pct, "Income WAPE (naya)": pct,
                      "Diesel WAPE (purana)": pct, "Diesel WAPE (naya)": pct})
    st.caption("WAPE = total galti ÷ total asli (kam = behtar; 100%+ matlab forecast bekaar). ALL pooled hai, isliye ek kharab bus "
               "poora number bigaad deta hai — MEDIAN bus ko dekho. Naya method tabhi rakho jab '✅ Naya' aaye.")

    chart = per_bus.dropna(subset=["income_legacy_wape", "income_new_wape"])
    if not chart.empty:
        fig = go.Figure()
        fig.add_bar(name="Purana", x=chart["bus"], y=chart["income_legacy_wape"] * 100, marker_color="#94A3B8")
        fig.add_bar(name="Naya", x=chart["bus"], y=chart["income_new_wape"] * 100, marker_color=PALETTE[5])
        fig.update_layout(barmode="group", yaxis_title="Income forecast WAPE %")
        fig.update_yaxes(tickformat=".0f")
        plot(fig, "mlh_wape_income", height=320)

    res = ev["res"]
    if res is not None and not res.empty:
        bus = st.selectbox("Bus (forecast vs asli)", sorted(res["bus"].unique()), key="mlh_bt_bus")
        r = res[res["bus"] == bus].sort_values("origin")
        fig = go.Figure()
        fig.add_scatter(x=[str(o) for o in r["origin"]], y=r["actual_income"], name="Asli", mode="lines+markers",
                        line=dict(color=PALETTE[3], width=2))
        if "income_new" in r:
            fig.add_scatter(x=[str(o) for o in r["origin"]], y=r["income_new"], name="Naya forecast", mode="lines",
                            line=dict(color=PALETTE[5], width=2))
        if "income_legacy" in r:
            fig.add_scatter(x=[str(o) for o in r["origin"]], y=r["income_legacy"], name="Purana forecast", mode="lines",
                            line=dict(color="#94A3B8", width=2, dash="dot"))
        fig.update_layout(yaxis_title="Income (₹) agle horizon me")
        plot(fig, "mlh_bt_line", xtype="date", height=320)


def _show_injection(ev: dict, drop: float):
    st.markdown(f"#### 🚨 Anomaly detection accuracy ({drop:.0f}% girawat par)")
    for title, key, unit in (("⛽ Mileage detector", "mil", "km/L"), ("💰 Income/KM detector", "inc", "₹/km")):
        df = ev.get(key)
        st.markdown(f"**{title}** ({unit})")
        if df is None or df.empty:
            st.info("Is detector ko test karne ke liye kaafi history nahi hai (kam se kam ~25 records per bus).")
            continue
        a = df[df["Bus"] == "ALL"].iloc[0]
        kpi_row([
            ("Detection (naya)", _pct(a["new_detection"]), f"Purana: {_pct(a['legacy_detection'])}", *GREEN),
            ("False alarm (naya)", _pct(a["new_false_alarm"]), f"Purana: {_pct(a['legacy_false_alarm'])}", *RED),
            ("Points tested", f"{int(a['Points']):,}", "walk-forward", *BLUE),
        ])
        t = df.rename(columns={
            "legacy_detection": "Detection purana", "new_detection": "Detection naya",
            "legacy_false_alarm": "False alarm purana", "new_false_alarm": "False alarm naya",
        })[["Bus", "Points", "Detection purana", "Detection naya", "False alarm purana", "False alarm naya"]]
        pct = "{:.1f}%"
        table(t, formats={"Points": "{:,.0f}", "Detection purana": pct, "Detection naya": pct,
                          "False alarm purana": pct, "False alarm naya": pct})
    st.caption("Detection zyada + False alarm kam = behtar. Test sirf mileage/income-per-km par hai "
               "(weekday adjustment aur combined anomaly isme shamil nahi).")


def _show_data_quality(raw: dict):
    st.markdown("#### 🧹 Data quality (accuracy isi par tikti hai)")
    inc = pd.DataFrame(raw["inc_dated"], columns=["bus_number", "date", "income", "actual_km"])
    if inc.empty:
        st.info("Data nahi mila.")
        return
    inc["date"] = pd.to_datetime(inc["date"], errors="coerce")
    dsl = pd.DataFrame(raw["diesel"], columns=["bus_number", "date", "diesel", "diesel_km"])
    rows = []
    for bus, g in inc.groupby("bus_number"):
        last = g["date"].max()
        d = dsl[dsl["bus_number"] == bus].copy()
        d["diesel"] = pd.to_numeric(d["diesel"], errors="coerce")
        d["diesel_km"] = pd.to_numeric(d["diesel_km"], errors="coerce")
        missing_km = float((d["diesel_km"].fillna(0) <= 0).mean() * 100) if len(d) else None
        mk = d[(d["diesel"] > 0) & (d["diesel_km"] > 0)]
        lo, hi = MIL._bounds(str(bus))
        kpl = mk["diesel_km"] / mk["diesel"]
        bad = float(((kpl < lo) | (kpl > hi)).mean() * 100) if len(kpl) else None
        rows.append({
            "Bus": bus, "Income records": len(g),
            "Pehla": g["date"].min().strftime("%Y-%m-%d"), "Aakhri": last.strftime("%Y-%m-%d"),
            "Entry kitne din purani": (pd.Timestamp.today().normalize() - last).days,
            "Diesel records": len(d), "Diesel KM missing %": missing_km, "Impossible mileage %": bad,
        })
    table(pd.DataFrame(rows), formats={
        "Income records": "{:,.0f}", "Entry kitne din purani": "{:,.0f}", "Diesel records": "{:,.0f}",
        "Diesel KM missing %": lambda v: _pct(v), "Impossible mileage %": lambda v: _pct(v),
    })
    st.caption("'Diesel KM missing %' zyada ho to mileage models kam records par seekhte hain. "
               "'Impossible mileage %' galat entries dikhata hai (baseline se already bahar rakhi jaati hain).")


# ───────────────────────── 🚨 Anomalies ─────────────────────────
def _band_chart(df: pd.DataFrame, y: str, median: float, low: float | None, flagged: pd.Series, key: str, ylab: str):
    fig = go.Figure()
    ok = df[~flagged]
    bad = df[flagged]
    fig.add_scatter(x=list(ok["date"]), y=list(ok[y]), mode="markers", name="Normal", marker=dict(color=PALETTE[5], size=6))
    fig.add_scatter(x=list(bad["date"]), y=list(bad[y]), mode="markers", name="Flagged",
                    marker=dict(color="#F87171", size=9, symbol="x"))
    if len(df):
        xs = [df["date"].min(), df["date"].max()]
        fig.add_scatter(x=xs, y=[median, median], mode="lines", name="Median", line=dict(color=PALETTE[0], width=2))
        if low is not None:
            fig.add_scatter(x=xs, y=[low, low], mode="lines", name="Alert limit", line=dict(color="#FFB347", width=2, dash="dash"))
    fig.update_layout(yaxis_title=ylab)
    fig.update_yaxes(tickformat=".2f")
    plot(fig, key, xtype="date", height=340)


def _tab_anomalies(buses: tuple, raw: dict):
    bus = st.selectbox("Bus (chart ke liye)", list(buses), key="mlh_an_bus")

    st.markdown("### ⛽ Mileage anomaly (robust median/MAD + drift)")
    mb = compute_mileage_baseline(raw["diesel"])
    if mb:
        table(pd.DataFrame(baseline_summary_rows(mb)), formats={"Diesel Records": "{:,.0f}"})
        d = pd.DataFrame(raw["diesel"])
        d = d[d["bus_number"].astype(str) == str(bus)].copy() if not d.empty else d
        if not d.empty and bus in mb:
            d["diesel"] = pd.to_numeric(d["diesel"], errors="coerce")
            d["diesel_km"] = pd.to_numeric(d["diesel_km"], errors="coerce")
            d = d[(d["diesel"] > 0) & (d["diesel_km"] > 0)]
            d["kpl"] = d["diesel_km"] / d["diesel"]
            d["date"] = pd.to_datetime(d["date"], errors="coerce")
            lo, hi = MIL._bounds(str(bus))
            d = d[(d["kpl"] >= lo) & (d["kpl"] <= hi)].dropna(subset=["date"]).tail(200)
            b = mb[bus]
            z = d["kpl"].map(lambda v: mileage_zscore(bus, v, mb))
            flagged = (z <= MIL.CHECK_Z_THRESHOLD) | (z >= MIL.HIGH_CHECK_Z)
            flagged = flagged.fillna(False)
            kpi_row([
                ("Median mileage", f"{b['median']:.2f}", "km/L (recent window)", *BLUE),
                ("Flagged (last 200)", f"{int(flagged.sum())}", f"{flagged.mean() * 100:.1f}% records", *RED),
                ("Drift", b.get("drift", "—") if b["count"] >= MIL.MIN_HISTORY_FOR_ML else "—", "CUSUM check", *AMBER),
            ])
            _band_chart(d, "kpl", b["median"], b["median"] + MIL.CHECK_Z_THRESHOLD * b["scale"], flagged, "mlh_mil_chart", "km/L")
    else:
        st.info("Mileage baseline ke liye diesel + diesel KM records chahiye.")

    st.markdown("### 💰 Income/KM anomaly (weekday-aware)")
    ib = compute_income_baseline(raw["income"])
    if ib:
        table(pd.DataFrame(income_baseline_summary_rows(ib)), formats={"Records": "{:,.0f}"})
        d = pd.DataFrame(raw["income"])
        d = d[d["bus_number"].astype(str) == str(bus)].copy() if not d.empty else d
        if not d.empty and bus in ib:
            for c in ("income", "actual_km"):
                d[c] = pd.to_numeric(d[c], errors="coerce")
            d = d[(d["income"] > 0) & (d["actual_km"] > 0)]
            d["ipk"] = d["income"] / d["actual_km"]
            d["date"] = pd.to_datetime(d["date"], errors="coerce")
            d = d.dropna(subset=["date"]).sort_values("date").tail(200)
            b = ib[bus]
            z = pd.Series([income_zscore(bus, v, ib, dt) for v, dt in zip(d["ipk"], d["date"])], index=d.index)
            flagged = (z <= INC.CHECK_Z_THRESHOLD).fillna(False)
            kpi_row([
                ("Median income/km", f"₹{b['median']:.1f}", "normal din (festival bahar)", *GREEN),
                ("Low-income days (last 200)", f"{int(flagged.sum())}", f"{flagged.mean() * 100:.1f}% records", *RED),
                ("Weekday factors", f"{len(b.get('weekday', {}))}/7", "din jinka effect seekha", *AMBER),
            ])
            _band_chart(d, "ipk", b["median"], b["median"] + INC.CHECK_Z_THRESHOLD * b["scale"], flagged, "mlh_inc_chart", "₹ per km")
    else:
        st.info("Income baseline ke liye income + actual KM records chahiye.")

    st.markdown("### 🧬 Combined anomaly (mileage + income + KM)")
    days = st.select_slider("History (din)", [60, 90, 120, 180, 365], value=180, key="mlh_mv_days")
    rec = _records(buses, days)
    if rec.empty:
        st.info("Records nahi mile.")
        return
    mv = rec[(rec["Actual"] > 0) & (rec["Status"] != "On Leave")].copy()
    mv["km_per_litre"] = np.where(mv["Diesel"] > 0, mv["DieselKM"] / mv["Diesel"].replace(0, np.nan), np.nan)
    mv["income_per_km"] = mv["Income"] / mv["Actual"].replace(0, np.nan)
    mv = mv.rename(columns={"Bus": "bus_number", "Actual": "actual_km", "Date": "date"})
    mv["date"] = pd.to_datetime(mv["date"])
    out = detect_multivariate_anomalies(mv[["bus_number", "date", "Driver", "km_per_litre", "income_per_km", "actual_km"]])
    eligible = out.dropna(subset=["km_per_litre", "income_per_km", "actual_km"])
    flags = out[out["is_anomaly"]].sort_values("anomaly_score")
    kpi_row([
        ("Flagged days", f"{len(flags)}", f"{len(flags) / max(len(eligible), 1) * 100:.1f}% of {len(eligible):,}", *RED),
        ("Min records / bus", f"{MIN_RECORDS_FOR_MCD}", "isse kam par skip", *AMBER),
    ])
    if flags.empty:
        st.success("Koi combined anomaly nahi mili.")
    else:
        t = flags.assign(Date=flags["date"].dt.strftime("%Y-%m-%d"))[
            ["Date", "bus_number", "Driver", "km_per_litre", "income_per_km", "actual_km", "anomaly_score"]
        ].rename(columns={"bus_number": "Bus", "km_per_litre": "Mileage", "income_per_km": "Income/KM",
                          "actual_km": "Actual KM", "anomaly_score": "Score"})
        table(t.head(50), formats={"Mileage": "{:.2f}", "Income/KM": "{:.1f}", "Actual KM": "{:,.0f}", "Score": "{:.2f}"})
        st.caption("Score jitna negative, utna anomalous (robust Mahalanobis distance).")


# ───────────────────────── 🔮 Forecasts ─────────────────────────
def _tab_forecasts(buses: tuple, raw: dict):
    st.markdown("### 🔮 Agle 15 din ka forecast")
    inc, _e1 = _split_combines(raw["inc_dated"], ["income", "actual_km"])
    die, _e2 = _split_combines(raw["die_dated"], ["diesel"])
    if _e1 or _e2:
        st.error(f"⚠️ Combined-days split fail hua ({_e1 or _e2}) — forecast sparse entries se bana hai.")
    fi = forecast_income(inc, 15)
    fd = forecast_diesel(die, 15)
    if not fi and not fd:
        st.info("Forecast ke liye income/diesel records chahiye.")
        return
    if fi:
        st.markdown("**💰 Income forecast**")
        table(pd.DataFrame(income_forecast_summary_rows(fi, fd, DIESEL_RATE)),
              formats={"Avg Daily Income (₹)": "₹{:,.0f}", "Forecast Income (₹)": "₹{:,.0f}", "Basis (days)": "{:,.0f}",
                       "Est. Diesel Cost (₹)": "₹{:,.0f}", "Est. Net (₹)": "₹{:,.0f}"})
        ok = {b: f for b, f in fi.items() if f.get("forecast_low") is not None}
        if ok:
            bs = sorted(ok)
            mid = [ok[b]["forecast_income"] for b in bs]
            fig = go.Figure(go.Bar(
                x=bs, y=mid, marker_color=PALETTE[5], name="Forecast",
                error_y=dict(type="data", symmetric=False,
                             array=[ok[b]["forecast_high"] - ok[b]["forecast_income"] for b in bs],
                             arrayminus=[ok[b]["forecast_income"] - ok[b]["forecast_low"] for b in bs]),
            ))
            fig.update_layout(yaxis_title="₹ (p10–p90 range)")
            plot(fig, "mlh_fc_income", height=320)
        fest = get_upcoming_festivals(days_ahead=15)
        if fest:
            fa = forecast_income(inc, 15, festival_aware=True)
            plain = sum(f["forecast_income"] for f in fi.values())
            boosted = sum(f["forecast_income"] for f in fa.values())
            st.info(f"🎉 {fest[0]['name']} is window me hai — festival dino ko milake estimate ~₹{boosted:,.0f} "
                    f"(normal-din forecast ₹{plain:,.0f}).")
    if fd:
        st.markdown("**⛽ Diesel forecast**")
        table(pd.DataFrame(forecast_summary_rows(fd, DIESEL_RATE)),
              formats={"Avg Daily (L)": "{:.1f}", "Forecast (L)": "{:,.0f}", "Based on (days)": "{:,.0f}", "Est. Cost (₹)": "₹{:,.0f}"})
    st.caption("Income: weekday median × operating-days%, range = p10–p90. Diesel: last 30 calendar din ka rate. "
               "Accuracy 🎯 tab me dekho.")


# ───────────────────────── 🧑‍✈️ Drivers & Health ─────────────────────────
@st.cache_data(ttl=300, show_spinner="Records load ho rahe hain…")
def _records_cached(buses: tuple, d1: str, d2: str) -> pd.DataFrame:
    return load_records(buses, d1, d2)


def _records(buses: tuple, days: int) -> pd.DataFrame:
    d2 = date.today()
    return _records_cached(buses, str(d2 - timedelta(days=days)), str(d2))


def _tab_drivers_health(buses: tuple, raw: dict):
    st.markdown("### 🧑‍✈️ Driver performance score")
    days = st.select_slider("History (din)", [30, 60, 90, 120, 180, 365], value=120, key="mlh_drv_days")
    rec = _records(buses, days)
    r = rec[(rec["Status"] != "On Leave") & (rec["Actual"] > 0) & (rec["Driver"] != "")] if not rec.empty else rec
    if r.empty:
        st.info("Driver data nahi mila.")
    else:
        g = r.assign(eff=np.where(r["Sched"] > 0, r["Actual"] / r["Sched"].replace(0, np.nan) * 100, np.nan)) \
             .groupby("Driver").agg(Total_KM=("Actual", "sum"), Days=("Actual", "size"),
                                    Avg_Efficiency=("eff", "mean"), Income=("Income", "sum")).reset_index()
        g["Avg_KM_Day"] = g["Total_KM"] / g["Days"]
        g = cluster_drivers(g).sort_values("Score", ascending=False, na_position="last")
        cnt = g["Category"].value_counts()
        kpi_row([
            ("🟢 Top", int(cnt.get("🟢 Top Performer", 0)), "score ≥ +0.5", *GREEN),
            ("🔵 Consistent", int(cnt.get("🔵 Consistent", 0)), "beech me", *BLUE),
            ("🟠 Needs attention", int(cnt.get("🟠 Needs Attention", 0)), "score ≤ −1.0", *AMBER),
            ("⏳ Kam data", int(cnt.get("⏳ Kam data", 0)), "< 5 din", *RED),
        ])
        table(g[["Driver", "Days", "Total_KM", "Avg_Efficiency", "Income", "Score", "Category"]],
              formats={"Days": "{:,.0f}", "Total_KM": "{:,.0f}", "Avg_Efficiency": "{:.1f}%", "Income": "₹{:,.0f}", "Score": "{:+.2f}"})
        st.caption("Score = efficiency + income/km ka robust z-score (kam din wale ka score fleet median ki taraf shrink hota hai).")

    st.markdown("### 🩺 Fleet health score")
    mb, ib = compute_mileage_baseline(raw["diesel"]), compute_income_baseline(raw["income"])
    mz, iz = {}, {}
    d = pd.DataFrame(raw["diesel"])
    if not d.empty and mb:
        d["kpl"] = pd.to_numeric(d["diesel_km"], errors="coerce") / pd.to_numeric(d["diesel"], errors="coerce")
        d["date"] = pd.to_datetime(d["date"], errors="coerce")
        for b, g2 in d.sort_values("date").groupby("bus_number"):
            zs = [mileage_zscore(str(b), v, mb) for v in g2["kpl"].tail(30)]
            zs = [z for z in zs if z is not None]
            if zs:
                mz[str(b)] = float(np.mean(zs))
    i = pd.DataFrame(raw["income"])
    if not i.empty and ib:
        i["ipk"] = pd.to_numeric(i["income"], errors="coerce") / pd.to_numeric(i["actual_km"], errors="coerce").replace(0, np.nan)
        i["date"] = pd.to_datetime(i["date"], errors="coerce")
        for b, g2 in i.sort_values("date").groupby("bus_number"):
            zs = [income_zscore(str(b), v, ib, dt) for v, dt in zip(g2["ipk"].tail(30), g2["date"].tail(30))]
            zs = [z for z in zs if z is not None]
            if zs:
                iz[str(b)] = float(np.mean(zs))
    health = compute_fleet_health(list(buses), mz, iz, {})
    items = [(b, f"{h['score']}/100", h["label"], *(GREEN if h["score"] >= 65 else AMBER if h["score"] >= 40 else RED))
             for b, h in health.items()]
    for k in range(0, len(items), 5):
        kpi_row(items[k:k + 5])
    for b, h in health.items():
        st.caption(f"**{b}** — " + "; ".join(h["reasons"][:2]))
    st.caption("Health = last 30 records ke mileage/income z-score. Maintenance-overdue penalty yahan shamil nahi "
               "(wo Vehicle Records ke ML section me hai).")


# ───────────────────────── 🧠 Models ─────────────────────────
def _tab_models(buses: tuple, raw: dict):
    st.markdown("### 🧠 App me chal rahe saare ML / AI models")
    mb, ib = compute_mileage_baseline(raw["diesel"]), compute_income_baseline(raw["income"])
    n = len(buses)
    mil_active = sum(1 for b in mb.values() if b["count"] >= MIL.MIN_HISTORY_FOR_ML)
    inc_active = sum(1 for b in ib.values() if b["count"] >= INC.MIN_HISTORY_FOR_ML)
    fi = forecast_income(_split_combines(raw["inc_dated"], ["income", "actual_km"])[0], 15)
    fd = forecast_diesel(_split_combines(raw["die_dated"], ["diesel"])[0], 15)
    rows = [
        ("⛽ Mileage anomaly", "Statistical", "Median/MAD baseline + CUSUM drift", f"{MIL.MIN_HISTORY_FOR_ML}+ diesel records/bus", f"{mil_active}/{n} buses active", "Vehicle Records → ML"),
        ("💰 Income/KM anomaly", "Statistical", "Median/MAD, weekday factor, festival-excluded baseline", f"{INC.MIN_HISTORY_FOR_ML}+ records/bus", f"{inc_active}/{n} buses active", "Vehicle Records → ML"),
        ("🧬 Combined anomaly", "ML (unsupervised)", "Robust Mahalanobis (MinCovDet)", f"{MIN_RECORDS_FOR_MCD}+ records/bus", "—", "Vehicle Records, ML Hub"),
        ("💰 Income forecast", "Forecast", "Weekday median × operating-days%, p10–p90 range", "7+ operating days", f"{len(fi)}/{n} buses", "Quick Overview, ML Hub"),
        ("⛽ Diesel forecast", "Forecast", "Last 30 calendar days ka daily rate", "5+ diesel days", f"{len(fd)}/{n} buses", "Quick Overview, ML Hub"),
        ("🎉 Festival calendar", "Feature", "`holidays` library (India), pichle 3 saal + agla saal", "—", "active", "Income models"),
        ("🧑‍✈️ Driver score", "Scoring", "Shrunk efficiency + income/km, robust z-score", "3+ drivers", "active", "Vehicle Records, ML Hub"),
        ("🩺 Fleet health score", "Rule-based", "Mileage/income z-score + maintenance overdue", "—", "active", "Vehicle Records, ML Hub"),
        ("🔧 Predictive maintenance", "Rule-based", "Usage-rate (km/din) se service due date", "maintenance record + avg daily km", "active", "Maintenance Manager"),
        ("💹 Profit segmentation", "Rule-based", "Income/KM vs diesel cost/KM margin", "—", "active", "Vehicle Records"),
        ("🧑‍💼 Conductor trend", "Statistical", "Per-record linear slope of income/km", "5+ records/conductor", "active", "Vehicle Records"),
        ("🤖 AI Analyst / Chat assistant", "LLM (Claude/Groq)", "Natural-language Q&A, data entry, photo OCR", "—", "active", "AI Analyst, 💬 button"),
    ]
    t = pd.DataFrame(rows, columns=["Model", "Type", "Method", "Data chahiye", "Live status", "Kahan dikhta hai"])
    table(t)
    st.caption("Accuracy sirf forecast aur anomaly detectors ki naapi jaati hai (🎯 tab). Rule-based/LLM features ka koi accuracy score nahi.")


# ───────────────────────── page ─────────────────────────
def render():
    page_header("Analytics", "🤖 ML Hub", "Saare ML models, unke results aur accuracy — ek jagah")
    buses = tuple(sorted(get_accessible_vehicles() or []))
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return

    if st.button("🔄 Data refresh", key="mlh_refresh"):
        st.cache_data.clear()
        st.session_state.pop("mlh_eval", None)
        st.rerun()

    raw = _load_raw(buses)
    if not any(raw.values()):
        st.info("Abhi koi record nahi mila.")
        return

    t_acc, t_an, t_fc, t_drv, t_mod = st.tabs(
        ["🎯 Accuracy", "🚨 Anomalies", "🔮 Forecasts", "🧑‍✈️ Drivers & Health", "🧠 Models"])
    with t_acc:
        _tab_accuracy(buses, raw)
    with t_an:
        _tab_anomalies(buses, raw)
    with t_fc:
        _tab_forecasts(buses, raw)
    with t_drv:
        _tab_drivers_health(buses, raw)
    with t_mod:
        _tab_models(buses, raw)
