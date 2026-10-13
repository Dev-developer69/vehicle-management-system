"""
Mileage Drop Alert — mileage kyu gira, driver ka asar ya maintenance ka.
Mileage = Diesel KM ÷ Diesel (jin dino fuel bhara gaya)
Rakho: src/screens/mileage_alert.py
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.screens.analytics_common import load_records, load_maintenance
from src.ui.analytics_ui import page_header, period_filter, kpi_row, plot, table, signed, PALETTE

_RES_COLS = ["Bus", "Status", "Fuel entries", "Baseline", "Recent avg", "Change %", "Last service", "Kyu?"]


def _ratio(g: pd.DataFrame):
    """Ratio-of-sums mileage (partial fills se noise nahi aata)."""
    fuel = g["Diesel"].sum()
    return float(g["DieselKM"].sum() / fuel) if fuel > 0 else None


def _service_effect(g: pd.DataFrame, sdate: str, n: int = 3):
    before = _ratio(g[g["Date"] < sdate].tail(n))
    after = _ratio(g[g["Date"] >= sdate].head(n))
    chg = ((after - before) / before * 100) if before and after else None
    return before, after, chg


def _kyu(g: pd.DataFrame, recent_n: int, thr: float, last_service: str | None, d2: str) -> str:
    notes = []
    recent = g.tail(recent_n)
    drv_series = recent[recent["Driver"] != ""]["Driver"]
    if not drv_series.empty:
        drv = drv_series.mode().iloc[0]
        d_mean, b_mean = _ratio(g[g["Driver"] == drv]), _ratio(g)
        if d_mean and b_mean and d_mean < b_mean * (1 - thr / 200):
            notes.append(f"Recent mein {drv} chala raha, uska average bus se kam hai")
    if last_service:
        days = (pd.to_datetime(d2) - pd.to_datetime(last_service)).days
        if last_service >= recent["Date"].min():
            notes.append("Service ke baad bhi mileage gira — service quality/issue check karo")
        elif days > 90:
            notes.append(f"Last service {days} din pehle thi — service due ho sakti hai")
    else:
        notes.append("Maintenance record nahi mila")
    return "; ".join(notes) if notes else "Driver-wise aur fuel entries check karo"


def render():
    page_header("Analytics", "⛽ Mileage Drop Alert", "Mileage kyu gira — driver ka asar ya maintenance ka")
    # History: baseline ke liye pichle periods bhi judte hain (sirf 15 din me kam fuel entries hoti hain)
    d1, d2, label = period_filter("ml", lookback=[0, 1, 2, 4, 8], lookback_default=4)
    buses = sorted(get_accessible_vehicles() or [])   # ✅ Buses selector hata diya
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return
    st.caption(f"📅 {label}")

    c1, c2 = st.columns(2)
    recent_n = c1.slider("Recent fuel entries (kitni)", 2, 10, 3, key="ml_recent")
    thr = c2.slider("Alert threshold (% girawat)", 5, 40, 10, key="ml_thr")

    df = load_records(tuple(buses), d1, d2)
    if df.empty:
        st.info("Is period mein data nahi hai.")
        return
    d = df[(df["Diesel"] > 0) & (df["DieselKM"] > 0) & (df["Status"] != "On Leave")].copy()
    if d.empty:
        st.info("Is period mein fuel/mileage data nahi hai (Diesel aur Diesel KM dono bhare hone chahiye).")
        return
    d["Mileage"] = d["DieselKM"] / d["Diesel"]
    d = d.sort_values("Date")

    maint_all = load_maintenance(tuple(buses))
    maint = {b: m for b, m in maint_all.groupby("Bus")} if not maint_all.empty else {}

    rows = []
    for b, g in d.groupby("Bus"):
        m = maint.get(b, pd.DataFrame(columns=["Bus", "Date", "Service Type"]))
        last_service = None
        if not m.empty:
            past = m[m["Date"] <= d2]["Date"]
            last_service = past.max() if len(past) else None
        if len(g) < recent_n + 3:
            rows.append({"Bus": b, "Status": "⚪ Data kam", "Fuel entries": len(g)})
            continue
        base, rec = _ratio(g.iloc[:-recent_n]), _ratio(g.tail(recent_n))
        chg = (rec - base) / base * 100
        status = "🔴 Alert" if chg <= -thr else ("🟡 Watch" if chg <= -thr / 2 else "🟢 OK")
        rows.append({
            "Bus": b, "Status": status, "Fuel entries": len(g),
            "Baseline": round(base, 2), "Recent avg": round(rec, 2), "Change %": round(chg, 1),
            "Last service": last_service or "-",
            "Kyu?": _kyu(g, recent_n, thr, last_service, d2) if chg <= -thr / 2 else "",
        })
    res = pd.DataFrame(rows).reindex(columns=_RES_COLS)
    order = {"🔴 Alert": 0, "🟡 Watch": 1, "🟢 OK": 2, "⚪ Data kam": 3}
    res["_o"] = res["Status"].map(order)
    res = res.sort_values(["_o", "Change %"]).drop(columns="_o")

    cnt = res["Status"].value_counts()
    kpi_row([
        ("🔴 Alert", int(cnt.get("🔴 Alert", 0)), f"{thr}% se zyada girawat", "#F87171", "#DC2626"),
        ("🟡 Watch", int(cnt.get("🟡 Watch", 0)), f"{thr / 2:.1f}% se zyada girawat", "#FFB347", "#d97706"),
        ("🟢 OK", int(cnt.get("🟢 OK", 0)), "Mileage theek", "#34D399", "#16A34A"),
        ("⚪ Data kam", int(cnt.get("⚪ Data kam", 0)), f"{recent_n + 3}+ fuel entries chahiye", "#94A3B8", "#64748B"),
    ])
    table(res, formats={"Fuel entries": "{:,.0f}", "Baseline": "{:.2f} km/l", "Recent avg": "{:.2f} km/l",
                        "Change %": lambda v: signed(f"{v:+.1f}%", v)})
    st.caption("Baseline = purani entries ka (Diesel KM ÷ Diesel), Recent = aakhri entries ka same ratio. "
               "Diesel KM bharna zaroori hai, warna entry count nahi hogi.")

    st.markdown("### Mileage trend")
    trend = d.pivot_table(index="Date", columns="Bus", values="Mileage", aggfunc="mean").sort_index()
    fig = go.Figure()
    for i, bus in enumerate(trend.columns):
        s = trend[bus].dropna()
        fig.add_trace(go.Scatter(x=list(s.index), y=list(s.values), mode="lines+markers", name=str(bus),
                                 line=dict(color=PALETTE[i % len(PALETTE)], width=2), marker=dict(size=6),
                                 connectgaps=True))
    fig.update_layout(yaxis_title="km/L")
    fig.update_yaxes(tickformat=".1f")
    plot(fig, "ml_trend", xtype="date")

    st.markdown("### Driver-wise mileage (kis driver ke saath behtar)")
    dm = (d[d["Driver"] != ""].groupby(["Bus", "Driver"])
          .agg(Entries=("Mileage", "size"), KM=("DieselKM", "sum"), Fuel=("Diesel", "sum")).reset_index())
    if dm.empty:
        st.info("Driver naam wali entries nahi mili.")
    else:
        bs = d.groupby("Bus")[["DieselKM", "Diesel"]].sum()
        bus_avg = bs["DieselKM"] / bs["Diesel"]
        dm["Avg mileage"] = dm["KM"] / dm["Fuel"]
        dm["vs bus avg %"] = ((dm["Avg mileage"] / dm["Bus"].map(bus_avg) - 1) * 100).round(1)
        table(dm[["Bus", "Driver", "Entries", "Avg mileage", "vs bus avg %"]]
              .sort_values(["Bus", "Avg mileage"], ascending=[True, False]),
              formats={"Entries": "{:,.0f}", "Avg mileage": "{:.2f}",
                       "vs bus avg %": lambda v: signed(f"{v:+.1f}%", v)})

    st.markdown("### Service se mileage badla ya nahi?")
    eff = []
    for b, g in d.groupby("Bus"):
        m = maint.get(b)
        if m is None or m.empty:
            continue
        for _, r in m[(m["Date"] >= d1) & (m["Date"] <= d2)].iterrows():
            before, after, chg = _service_effect(g, r["Date"])
            if before is None or after is None:
                continue
            eff.append({"Bus": b, "Service date": r["Date"], "Service": r["Service Type"],
                        "Mileage pehle (3 entries)": round(before, 2),
                        "Mileage baad (3 entries)": round(after, 2), "Change %": round(chg, 1)})
    if eff:
        table(pd.DataFrame(eff).sort_values("Service date", ascending=False),
              formats={"Mileage pehle (3 entries)": "{:.2f}", "Mileage baad (3 entries)": "{:.2f}",
                       "Change %": lambda v: signed(f"{v:+.1f}%", v)})
    else:
        st.info("Is period mein aisi service nahi mili jiske pehle aur baad dono mein fuel entries hon.")
