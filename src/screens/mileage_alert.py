"""
Mileage Drop Alert — mileage kyu gira, driver ka asar ya maintenance ka.
Mileage = Diesel KM ÷ Diesel (jin dino fuel bhara gaya)
Rakho: src/screens/mileage_alert.py
"""
import pandas as pd
import streamlit as st

from src.screens.analytics_common import header, filters, kpi_cards, load_records, load_maintenance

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
    header("⛽ Mileage Drop Alert", "Mileage kyu gira — driver ka asar ya maintenance ka")
    d1, d2, buses = filters(120, "ml")
    if not buses:
        return
    c1, c2 = st.columns(2)
    recent_n = c1.slider("Recent fuel entries (kitni)", 2, 10, 3)
    thr = c2.slider("Alert threshold (% girawat)", 5, 40, 10)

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
    kpi_cards([
        ("🔴 Alert", int(cnt.get("🔴 Alert", 0)), f"{thr}% se zyada girawat", "#dc2626"),
        ("🟡 Watch", int(cnt.get("🟡 Watch", 0)), f"{thr / 2:.1f}% se zyada girawat", "#f59e0b"),
        ("🟢 OK", int(cnt.get("🟢 OK", 0)), "Mileage theek", "#16a34a"),
        ("⚪ Data kam", int(cnt.get("⚪ Data kam", 0)), f"{recent_n + 3}+ fuel entries chahiye", "#64748b"),
    ])
    st.dataframe(res, use_container_width=True, hide_index=True, column_config={
        "Change %": st.column_config.NumberColumn("Change %", format="%.1f%%"),
        "Baseline": st.column_config.NumberColumn("Baseline", format="%.2f km/l"),
        "Recent avg": st.column_config.NumberColumn("Recent avg", format="%.2f km/l"),
    })
    st.caption("Baseline = purani entries ka (Diesel KM ÷ Diesel), Recent = aakhri entries ka same ratio. "
               "Diesel KM bharna zaroori hai, warna entry count nahi hogi.")

    st.subheader("Mileage trend")
    st.line_chart(d.pivot_table(index="Date", columns="Bus", values="Mileage", aggfunc="mean"))

    st.subheader("Driver-wise mileage (kis driver ke saath behtar)")
    dm = (d[d["Driver"] != ""].groupby(["Bus", "Driver"])
          .agg(Entries=("Mileage", "size"), KM=("DieselKM", "sum"), Fuel=("Diesel", "sum")).reset_index())
    bs = d.groupby("Bus")[["DieselKM", "Diesel"]].sum()
    bus_avg = bs["DieselKM"] / bs["Diesel"]
    dm["Avg mileage"] = dm["KM"] / dm["Fuel"]
    dm["vs bus avg %"] = ((dm["Avg mileage"] / dm["Bus"].map(bus_avg) - 1) * 100).round(1)
    dm["Avg mileage"] = dm["Avg mileage"].round(2)
    st.dataframe(dm[["Bus", "Driver", "Entries", "Avg mileage", "vs bus avg %"]]
                 .sort_values(["Bus", "Avg mileage"], ascending=[True, False]),
                 use_container_width=True, hide_index=True)

    st.subheader("Service se mileage badla ya nahi?")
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
        st.dataframe(pd.DataFrame(eff).sort_values("Service date", ascending=False),
                     use_container_width=True, hide_index=True)
    else:
        st.info("Is period mein aisi service nahi mili jiske pehle aur baad dono mein fuel entries hon.")
