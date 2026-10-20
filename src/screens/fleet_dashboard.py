"""
Fleet Dashboard — saari accessible buses ek saath (admin/manager only, guard app.py me hai).
Rakho: src/screens/fleet_dashboard.py
"""
from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.db import get_vehicle_records
from src.ui.analytics_ui import page_header
from src.ui.excel_format import _get_date_range, year_selectbox

NUM = ["Scheduled KM", "Actual KM", "Diesel", "Diesel KM", "Income"]
PERIOD_TYPES = ["Half-month", "Monthly", "Quarterly", "Half-yearly", "Yearly"]
COLORS = ["#14A085", "#7B8CFF", "#FFB347", "#FF5252", "#00D4FF", "#FF69B4"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
JUNK_NAMES = ("", "none", "no", "test", "nan")


# ══════════════════════════════════════════════
# DATA
# ══════════════════════════════════════════════

def _effective_date(d: pd.Timestamp, nxt: bool) -> pd.Timestamp:
    """Quick Overview jaisa 'Next period' rule: Next=True wali row agle half-month
    (1-15 / 16-31) ki ginti me jaati hai, apni actual date ki nahi."""
    if not nxt:
        return d
    if d.day <= 15:
        return d.replace(day=16)
    return d.replace(day=1) + pd.offsets.MonthBegin(1)


@st.cache_data(ttl=300, show_spinner="Data load ho raha hai...")
def _load_all(buses: tuple) -> pd.DataFrame:
    frames = []
    for b in buses:
        df = get_vehicle_records(b)
        if df.empty:
            continue
        df = df.copy()
        df["Bus"] = str(b)
        frames.append(df)
    if not frames:
        return pd.DataFrame()

    df = pd.concat(frames, ignore_index=True)
    df["Date"] = pd.to_datetime(df["Date"])
    for c in NUM:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    df["Status"] = df["Status"].fillna("Present")
    df["Next"] = df["Next"].fillna(False).astype(bool)
    for c in ("Driver Name", "Conductor Name"):
        df[c] = df[c].fillna("").astype(str).str.strip()
    df["Period Date"] = [_effective_date(d, n) for d, n in zip(df["Date"], df["Next"])]
    return df


def _mileage(g) -> float:
    d = g["Diesel"].sum()
    return g["Diesel KM"].sum() / d if d else 0.0


def _bucket(ts: pd.Timestamp, month_mode: bool) -> pd.Timestamp:
    if month_mode:
        return ts.replace(day=1)
    return ts.replace(day=1 if ts.day <= 15 else 16)


# ══════════════════════════════════════════════
# PERIOD PICKER — Quick Overview jaisa + Monthly / Quarterly / Half-yearly / Yearly
# ══════════════════════════════════════════════

def _month_name(m: int) -> str:
    return date(2000, m, 1).strftime("%B")


def _period_picker():
    today = date.today()
    c_type, c_year, c3, c4 = st.columns([2, 1, 2, 2])

    with c_type:
        ptype = st.selectbox("Report type", PERIOD_TYPES, key="fd_ptype")
    with c_year:
        year = year_selectbox(key="fd_year")

    if ptype == "Half-month":
        with c3:
            month = st.selectbox("Month", list(range(1, 13)), index=today.month - 1,
                                 format_func=_month_name, key="fd_month")
        with c4:
            half = st.radio("Period", ["1-15", "16-31"], index=0 if today.day <= 15 else 1,
                            horizontal=True, key="fd_half")
        s, e = _get_date_range(year, month, half)
        label = f"{_month_name(month)} {year} ({half})"
    elif ptype == "Monthly":
        with c3:
            month = st.selectbox("Month", list(range(1, 13)), index=today.month - 1,
                                 format_func=_month_name, key="fd_month_m")
        s, e = _get_date_range(year, month, "1-15")[0], _get_date_range(year, month, "16-31")[1]
        label = f"{_month_name(month)} {year}"
    elif ptype == "Quarterly":
        with c3:
            q = st.selectbox(
                "Quarter", [1, 2, 3, 4], index=(today.month - 1) // 3, key="fd_q",
                format_func=lambda q: f"Q{q} ({_month_name((q - 1) * 3 + 1)[:3]}-{_month_name((q - 1) * 3 + 3)[:3]})",
            )
        m1, m2 = (q - 1) * 3 + 1, (q - 1) * 3 + 3
        s, e = _get_date_range(year, m1, "1-15")[0], _get_date_range(year, m2, "16-31")[1]
        label = f"Q{q} {year}"
    elif ptype == "Half-yearly":
        with c3:
            h = st.selectbox("Half", ["H1 (Jan-Jun)", "H2 (Jul-Dec)"],
                             index=0 if today.month <= 6 else 1, key="fd_h")
        m1, m2 = (1, 6) if h.startswith("H1") else (7, 12)
        s, e = _get_date_range(year, m1, "1-15")[0], _get_date_range(year, m2, "16-31")[1]
        label = f"{h[:2]} {year}"
    else:  # Yearly
        s, e = _get_date_range(year, 1, "1-15")[0], _get_date_range(year, 12, "16-31")[1]
        label = f"Year {year}"

    return ptype, pd.Timestamp(s).normalize(), pd.Timestamp(e).normalize(), label


# ══════════════════════════════════════════════
# UI HELPER
# ══════════════════════════════════════════════

def _distinct_colors(n: int) -> list:
    """n alag-alag, dark background pe bhi dikhne wale vivid colors (golden-angle hue spacing)."""
    return [f"hsl({int(i * 137.508) % 360},75%,{58 if i % 2 == 0 else 68}%)" for i in range(max(n, 1))]


def _show(fig, key: str, h: int = 380, cat_x: bool = False):
    if cat_x:  # bus numbers (7389, 2350...) ko number na samjhe — sirf asli buses dikhein
        fig.update_xaxes(type="category")
    fig.update_layout(
        height=h, margin=dict(t=40, b=10, l=10, r=10),
        legend=dict(orientation="h", yanchor="top", y=-0.2, xanchor="center", x=0.5),
    )
    st.plotly_chart(fig, width="stretch", key=key, config={"displayModeBar": False})


# ══════════════════════════════════════════════
# PAGE
# ══════════════════════════════════════════════

def render():
    page_header("Fleet Dashboard", "📊 Fleet Dashboard", "Sab buses ka KPI, KM, mileage aur income")

    buses = tuple(get_accessible_vehicles())
    df = _load_all(buses)
    if df.empty:
        st.info("Abhi koi record nahi hai.")
        return

    ptype, start, end, label = _period_picker()
    st.caption(f"📅 {label} · {start:%d %b %Y} → {end:%d %b %Y}")

    p = df[df["Period Date"].between(start, end)]          # leave days shamil
    if p.empty:
        st.warning("Is period me koi record nahi mila.")
        return
    d = p[p["Status"] != "On Leave"]                          # sirf duty days
    if d.empty:
        st.warning("Is period me sab din On Leave hain.")
        return

    cmap = {b: COLORS[i % len(COLORS)] for i, b in enumerate(sorted(df["Bus"].unique()))}

    # ---- KPIs ----
    act, sch = d["Actual KM"].sum(), d["Scheduled KM"].sum()
    income = d["Income"].sum()
    k = st.columns(5)
    k[0].metric("Total KM", f"{act:,.0f}")
    k[1].metric("Income", f"₹{income:,.0f}")
    k[2].metric("Income / KM", f"₹{income / act:,.2f}" if act else "-")
    k[3].metric("Mileage", f"{_mileage(d):,.2f}")
    k[4].metric("KM Loss", f"{(sch - act) / sch * 100:,.1f}%" if sch else "-")

    duty_days, leave_days = len(d), int((p["Status"] == "On Leave").sum())
    ipk_by_bus = {b: g["Income"].sum() / g["Actual KM"].sum()
                  for b, g in d.groupby("Bus") if g["Actual KM"].sum() > 0}
    k2 = st.columns(5)
    k2[0].metric("Buses", d["Bus"].nunique())
    k2[1].metric("Duty days", f"{duty_days:,}")
    k2[2].metric("Leave days", f"{leave_days:,}")
    k2[3].metric("Avg KM / duty day", f"{act / duty_days:,.0f}")
    k2[4].metric("Best bus (₹/KM)", max(ipk_by_bus, key=ipk_by_bus.get) if ipk_by_bus else "-")

    daily = d.groupby(["Date", "Bus"], as_index=False)[NUM].sum()
    daily_all = p.groupby(["Date", "Bus"], as_index=False)[NUM].sum()   # leave din 0 KM ke saath

    tabs = st.tabs([
        "KM Trend", "Period Trend", "Scheduled vs Actual", "Mileage",
        "Income", "Heatmap & Weekday", "Drivers & Conductors", "Utilization",
    ])

    # ── 1. KM Trend ──
    with tabs[0]:
        _show(px.line(daily_all, x="Date", y="Actual KM", color="Bus", markers=True,
                      color_discrete_map=cmap), "fd_km_trend")
        tot = daily.groupby("Date", as_index=False)["Actual KM"].sum()
        _show(px.area(tot, x="Date", y="Actual KM", title="Fleet total KM (daily)"), "fd_km_total", 300)

    # ── 2. Period Trend (half-month / month buckets) ──
    with tabs[1]:
        month_mode = st.radio("Group by", ["Half-month", "Month"],
                              index=0 if (end - start).days <= 62 else 1,
                              horizontal=True, key="fd_group") == "Month"
        g = d.copy()
        g["Bucket"] = g["Period Date"].apply(lambda x: _bucket(x, month_mode))
        pg = g.groupby(["Bucket", "Bus"], as_index=False)[NUM].sum().sort_values("Bucket")
        pg["Bucket Label"] = pg["Bucket"].apply(
            lambda x: x.strftime("%b %Y") if month_mode else f"{x:%b} {'1-15' if x.day == 1 else '16-31'}"
        )
        order = pg.drop_duplicates("Bucket")["Bucket Label"].tolist()
        a, b = st.columns(2)
        with a:
            _show(px.bar(pg, x="Bucket Label", y="Actual KM", color="Bus", color_discrete_map=cmap,
                         category_orders={"Bucket Label": order}, title="KM"), "fd_pt_km", 340)
        with b:
            _show(px.bar(pg, x="Bucket Label", y="Income", color="Bus", color_discrete_map=cmap,
                         category_orders={"Bucket Label": order}, title="Income (₹)"), "fd_pt_inc", 340)
        pm = pg[pg["Diesel"] > 0].assign(Mileage=lambda x: x["Diesel KM"] / x["Diesel"])
        if not pm.empty:
            _show(px.line(pm, x="Bucket Label", y="Mileage", color="Bus", markers=True,
                          color_discrete_map=cmap, category_orders={"Bucket Label": order},
                          title="Mileage"), "fd_pt_mil", 320)

    # ── 3. Scheduled vs Actual ──
    with tabs[2]:
        pb = d.groupby("Bus", as_index=False)[["Scheduled KM", "Actual KM"]].sum()
        _show(px.bar(pb, x="Bus", y=["Scheduled KM", "Actual KM"], barmode="group",
                     color_discrete_sequence=["#7B8CFF", "#14A085"]), "fd_sva", cat_x=True)
        eff = daily[daily["Scheduled KM"] > 0].assign(
            Efficiency=lambda x: x["Actual KM"] / x["Scheduled KM"] * 100)
        if not eff.empty:
            fig = px.line(eff, x="Date", y="Efficiency", color="Bus", markers=True,
                          color_discrete_map=cmap, title="Efficiency % (Actual / Scheduled)")
            fig.add_hline(y=100, line_dash="dash", line_color="gray", annotation_text="100% target")
            _show(fig, "fd_eff", 340)

    # ── 4. Mileage ──
    with tabs[3]:
        m = daily[daily["Diesel"] > 0].assign(Mileage=lambda x: x["Diesel KM"] / x["Diesel"])
        if m.empty:
            st.info("Mileage ke liye diesel/CNG data nahi hai.")
        else:
            _show(px.line(m, x="Date", y="Mileage", color="Bus", markers=True,
                          color_discrete_map=cmap), "fd_mil_line")
            mil = {b: _mileage(g) for b, g in d.groupby("Bus")}
            mb = pd.DataFrame({"Bus": list(mil.keys()), "Mileage": list(mil.values())})
            mb = mb[mb["Mileage"] > 0]
            fig = px.bar(mb, x="Bus", y="Mileage", color="Bus", color_discrete_map=cmap,
                         text=mb["Mileage"].round(2), title="Average mileage per bus")
            fig.update_layout(showlegend=False)
            _show(fig, "fd_mil_bar", 320, cat_x=True)
            low = m[m["Mileage"] < m["Mileage"].mean() * 0.85]
            if not low.empty:
                st.warning(f"⚠️ {len(low)} entries me mileage avg se 15% se zyada kam hai")

    # ── 5. Income ──
    with tabs[4]:
        c1, c2 = st.columns(2)
        with c1:
            _show(px.bar(daily, x="Date", y="Income", color="Bus", color_discrete_map=cmap,
                         title="Daily income"), "fd_inc_daily", 340)
        ik = d.groupby("Bus", as_index=False)[["Income", "Actual KM"]].sum()
        ik = ik[ik["Actual KM"] > 0].assign(**{"Income per KM": lambda x: x["Income"] / x["Actual KM"]})
        with c2:
            fig = px.bar(ik, x="Bus", y="Income per KM", color="Bus", color_discrete_map=cmap,
                         text=ik["Income per KM"].round(2), title="Income per KM")
            fig.update_layout(showlegend=False)
            _show(fig, "fd_ipk_bus", 340, cat_x=True)
        cum = daily.sort_values("Date").copy()
        cum["Cumulative income"] = cum.groupby("Bus")["Income"].cumsum()
        _show(px.line(cum, x="Date", y="Cumulative income", color="Bus", color_discrete_map=cmap,
                      title="Cumulative income"), "fd_cum")
        dipk = daily[daily["Actual KM"] > 0].assign(IPK=lambda x: x["Income"] / x["Actual KM"])
        if not dipk.empty:
            _show(px.line(dipk, x="Date", y="IPK", color="Bus", markers=True, color_discrete_map=cmap,
                          title="Income per KM (daily)"), "fd_ipk_trend", 340)

    # ── 6. Heatmap & Weekday ──
    with tabs[5]:
        hm = daily.pivot_table(index="Bus", columns="Date", values="Actual KM", aggfunc="sum")
        fig = px.imshow(hm.values, x=[c.strftime("%d %b") for c in hm.columns], y=hm.index.tolist(),
                        aspect="auto", color_continuous_scale="Teal", labels=dict(color="KM"),
                        title="Bus x Date — Actual KM")
        fig.update_yaxes(type="category")
        _show(fig, "fd_heat", 300)

        w = d.assign(Weekday=d["Date"].dt.day_name())
        wk = (w.groupby("Weekday").agg(KM=("Actual KM", "mean"), Income=("Income", "mean"))
               .reindex(WEEKDAYS).reset_index())
        a, b = st.columns(2)
        with a:
            _show(px.bar(wk, x="Weekday", y="KM", title="Avg KM per bus-day, weekday-wise",
                         color_discrete_sequence=["#14A085"]), "fd_wk_km", 320)
        with b:
            _show(px.bar(wk, x="Weekday", y="Income", title="Avg income per bus-day, weekday-wise",
                         color_discrete_sequence=["#FFB347"]), "fd_wk_inc", 320)

    # ── 7. Drivers & Conductors ──
    with tabs[6]:
        dd = d[~d["Driver Name"].str.lower().isin(JUNK_NAMES)].assign(Driver=lambda x: x["Driver Name"].str.title())
        if dd.empty:
            st.info("Driver data nahi mila.")
        else:
            drv = pd.DataFrame([
                {"Driver": n, "Duties": g["Date"].nunique(),
                 "Scheduled KM": g["Scheduled KM"].sum(), "KM": g["Actual KM"].sum(),
                 "Efficiency %": round(g["Actual KM"].sum() / g["Scheduled KM"].sum() * 100, 1)
                                 if g["Scheduled KM"].sum() else None,
                 "Income": g["Income"].sum(), "Mileage": round(_mileage(g), 2)}
                for n, g in dd.groupby("Driver")
            ]).sort_values("KM", ascending=False)
            st.dataframe(drv, width="stretch", hide_index=True)
            dmap = dict(zip(drv["Driver"], _distinct_colors(len(drv))))   # har jagah same driver = same color

            # ── Bus-wise driver pie ──
            basis = st.radio("Pie basis", ["KM", "Duty days"], horizontal=True, key="fd_pie_basis")
            val = "KM" if basis == "KM" else "Days"
            bus_list = sorted(dd["Bus"].unique())
            for i in range(0, len(bus_list), 3):
                cols = st.columns(3)
                for col, bus in zip(cols, bus_list[i:i + 3]):
                    pdf = (dd[dd["Bus"] == bus].groupby("Driver")
                           .agg(KM=("Actual KM", "sum"), Days=("Date", "nunique")).reset_index())
                    pdf = pdf[pdf[val] > 0]
                    with col:
                        if pdf.empty:
                            st.caption(f"🚌 {bus}: data nahi")
                            continue
                        fig = px.pie(pdf, names="Driver", values=val, hole=0.4, title=f"🚌 {bus}",
                                     color="Driver", color_discrete_map=dmap)
                        fig.update_traces(textposition="inside", textinfo="percent+label")
                        fig.update_layout(showlegend=False, uniformtext_minsize=9, uniformtext_mode="hide")
                        _show(fig, f"fd_drv_pie_{bus}", 320)

            # ── Driver-wise Scheduled vs Actual ──
            ds = drv.rename(columns={"KM": "Actual KM"}).sort_values("Actual KM", ascending=False)
            fig = px.bar(ds, x="Driver", y=["Scheduled KM", "Actual KM"], barmode="group",
                         color_discrete_sequence=["#7B8CFF", "#14A085"],
                         title="Driver-wise Scheduled vs Actual KM", labels={"value": "KM", "variable": ""})
            _show(fig, "fd_drv_sva", 420, cat_x=True)
            st.caption("Split-duty wale din poora KM main driver ke naam pe count hota hai.")

        cc = d[~d["Conductor Name"].str.lower().isin(JUNK_NAMES)].assign(
            Conductor=lambda x: x["Conductor Name"].str.title())
        con = cc.groupby("Conductor", as_index=False)[["Income", "Actual KM"]].sum()
        con = con[con["Actual KM"] > 0].assign(**{"Income per KM": lambda x: x["Income"] / x["Actual KM"]})
        if not con.empty:
            con = con.sort_values("Income per KM", ascending=False)
            fig = px.bar(con, x="Conductor", y="Income per KM", title="Conductor-wise income per KM",
                         color="Conductor", text=con["Income per KM"].round(1),
                         color_discrete_map=dict(zip(con["Conductor"], _distinct_colors(len(con)))))
            fig.update_layout(showlegend=False)
            _show(fig, "fd_con_ipk", 340, cat_x=True)

    # ── 8. Utilization ──
    with tabs[7]:
        a, b = st.columns(2)
        with a:
            st_cnt = p.groupby(["Bus", "Status"]).size().reset_index(name="Days")
            _show(px.bar(st_cnt, x="Bus", y="Days", color="Status", barmode="stack",
                         color_discrete_map={"Present": "#14A085", "On Leave": "#FF5252"},
                         title="Duty vs leave days"), "fd_util_leave", 340, cat_x=True)
        with b:
            ach = d.assign(Achieved=d["Actual KM"] >= d["Scheduled KM"])
            cons = ach.groupby("Bus")["Achieved"].mean().mul(100).round(1).reset_index(name="Consistency %")
            fig = px.bar(cons, x="Bus", y="Consistency %", color="Bus", color_discrete_map=cmap,
                         text="Consistency %", title="Days target achieve hua (%)")
            fig.update_layout(showlegend=False)
            _show(fig, "fd_util_cons", 340, cat_x=True)
        sc = d[d["Actual KM"] > 0]
        _show(px.scatter(sc, x="Actual KM", y="Income", color="Bus", color_discrete_map=cmap,
                         hover_data=["Date", "Driver Name"], title="KM vs Income (har bus-day ek dot)"),
              "fd_scatter", 380)
