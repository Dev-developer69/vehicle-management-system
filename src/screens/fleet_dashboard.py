"""src/screens/fleet_dashboard.py - All-bus dashboard (admin/manager only, app.py me guard hai)."""
import pandas as pd
import plotly.express as px
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.db import get_vehicle_records
from src.ui.analytics_ui import page_header

NUM = ["Scheduled KM", "Actual KM", "Diesel", "Diesel KM", "Income"]


@st.cache_data(ttl=300, show_spinner="Data load ho raha hai...")
def _load_all(buses: tuple) -> pd.DataFrame:
    frames = []
    for b in buses:
        df = get_vehicle_records(b)
        if df.empty:
            continue
        df = df.copy()
        df["Bus"] = b
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["Date"] = pd.to_datetime(df["Date"])
    for c in NUM:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    df = df[df["Status"] != "On Leave"]
    return df


def _mileage(g) -> float:
    d = g["Diesel"].sum()
    return g["Diesel KM"].sum() / d if d else 0.0


def render():
    page_header("Fleet Dashboard", "📊 Fleet Dashboard", "Sab buses ka KPI, KM, mileage aur income")

    buses = tuple(get_accessible_vehicles())
    df = _load_all(buses)
    if df.empty:
        st.info("Abhi koi record nahi hai.")
        return

    # ---- Filters ----
    f1, f2 = st.columns(2)
    all_buses = sorted(df["Bus"].unique())
    sel = f1.multiselect("Vehicle", all_buses, default=all_buses)
    dmin, dmax = df["Date"].min().date(), df["Date"].max().date()
    rng = f2.date_input("Date range", (dmin, dmax), min_value=dmin, max_value=dmax)
    if len(rng) != 2:
        st.stop()

    d = df[df["Bus"].isin(sel) & df["Date"].between(pd.Timestamp(rng[0]), pd.Timestamp(rng[1]))]
    if d.empty:
        st.warning("Is filter me data nahi mila.")
        return

    # ---- KPIs ----
    act, sch = d["Actual KM"].sum(), d["Scheduled KM"].sum()
    income = d["Income"].sum()
    k = st.columns(5)
    k[0].metric("Total KM", f"{act:,.0f}")
    k[1].metric("Income", f"₹{income:,.0f}")
    k[2].metric("Income / KM", f"₹{income / act:,.2f}" if act else "-")
    k[3].metric("Mileage", f"{_mileage(d):,.2f}")
    k[4].metric("KM Loss", f"{(sch - act) / sch * 100:,.1f}%" if sch else "-")

    daily = d.groupby(["Date", "Bus"], as_index=False)[NUM].sum()

    t1, t2, t3, t4, t5 = st.tabs(["KM Trend", "Scheduled vs Actual", "Mileage", "Income", "Drivers"])

    with t1:
        st.plotly_chart(px.line(daily, x="Date", y="Actual KM", color="Bus", markers=True), width="stretch")

    with t2:
        pb = d.groupby("Bus", as_index=False)[["Scheduled KM", "Actual KM"]].sum()
        st.plotly_chart(px.bar(pb, x="Bus", y=["Scheduled KM", "Actual KM"], barmode="group"), width="stretch")

    with t3:
        m = daily[daily["Diesel"] > 0].assign(Mileage=lambda x: x["Diesel KM"] / x["Diesel"])
        if m.empty:
            st.info("Mileage ke liye diesel/CNG data nahi hai.")
        else:
            st.plotly_chart(px.line(m, x="Date", y="Mileage", color="Bus", markers=True), width="stretch")
            low = m[m["Mileage"] < m["Mileage"].mean() * 0.85]
            if not low.empty:
                st.warning(f"⚠️ {len(low)} entries me mileage avg se 15% se zyada kam hai")

    with t4:
        c1, c2 = st.columns(2)
        c1.plotly_chart(px.bar(daily, x="Date", y="Income", color="Bus"), width="stretch")
        ik = d.groupby("Bus", as_index=False)[["Income", "Actual KM"]].sum()
        ik["Income per KM"] = (ik["Income"] / ik["Actual KM"].replace(0, pd.NA)).astype(float)
        c2.plotly_chart(px.bar(ik, x="Bus", y="Income per KM", title="Income per KM"), width="stretch")

    with t5:
        dd = d[~d["Driver Name"].fillna("").str.strip().str.lower().isin(["", "none", "no", "test"])]
        drv = (
            dd.groupby("Driver Name")
            .apply(lambda g: pd.Series({
                "Duties": g["Date"].nunique(), "KM": g["Actual KM"].sum(),
                "Income": g["Income"].sum(), "Mileage": round(_mileage(g), 2),
            }), include_groups=False)
            .reset_index().sort_values("KM", ascending=False)
        )
        st.dataframe(drv, width="stretch", hide_index=True)
        st.plotly_chart(px.pie(drv, names="Driver Name", values="KM", title="Driver-wise KM"), width="stretch")
        st.caption("Note: split-duty wale din poora KM main driver ke naam pe count hota hai.")
