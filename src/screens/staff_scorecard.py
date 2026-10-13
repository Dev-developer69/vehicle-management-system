"""
Staff Scorecard — driver aur conductor ka income, KM, mileage aur absence ek jagah.
Rakho: src/screens/staff_scorecard.py
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.config import supabase
from src.screens.analytics_common import load_records, clean_name, fetch_all
from src.ui.analytics_ui import page_header, period_filter, kpi_row, plot, table, good, bad, warn


@st.cache_data(ttl=300, show_spinner=False)
def _absences(buses: tuple, d1: str, d2: str) -> pd.DataFrame:
    """vehicle_loss_reasons se (KM Loss page mein bhare reasons). Table na ho to khaali."""
    try:
        rows = fetch_all(supabase.table("vehicle_loss_reasons").select("reason, staff_name")
                         .in_("bus_number", list(buses)).gte("date", d1).lte("date", d2).order("date"))
        df = pd.DataFrame(rows, columns=["reason", "staff_name"])
        df["staff_name"] = df["staff_name"].map(clean_name)
        return df
    except Exception:
        return pd.DataFrame(columns=["reason", "staff_name"])


def _scorecard(df: pd.DataFrame, col: str, absent_reason: str, with_mileage: bool, ab: pd.DataFrame) -> pd.DataFrame:
    d = df[(df["Status"] != "On Leave") & (~df["Pending"]) & (df[col] != "")].copy()
    if d.empty:
        return pd.DataFrame()
    ok = d[(d["Actual"] > 0) & (d["Income"] > 0)].copy()
    bus_avg = ok.groupby("Bus")["Income"].sum() / ok.groupby("Bus")["Actual"].sum()
    ok["idx"] = (ok["Income"] / ok["Actual"]) / ok["Bus"].map(bus_avg)

    grp = d.groupby(col)
    sched = grp["Sched"].sum()
    out = pd.DataFrame({
        "Duties": grp.size(),
        "Buses": grp["Bus"].nunique(),
        "KM": grp["Actual"].sum(),
        "KM completion %": grp["Actual"].sum() / sched.where(sched > 0) * 100,
        "Income/KM": ok.groupby(col)["Income"].sum() / ok.groupby(col)["Actual"].sum(),
        "Bus-adjusted index": ok.groupby(col)["idx"].mean(),
    })
    if with_mileage:
        f = d[(d["Diesel"] > 0) & (d["DieselKM"] > 0)]
        out["Mileage"] = f.groupby(col)["DieselKM"].sum() / f.groupby(col)["Diesel"].sum()
    absent = ab[ab["reason"] == absent_reason].groupby("staff_name").size()
    out["Absent days"] = absent.reindex(out.index).fillna(0)
    return out


def _add_score(out: pd.DataFrame) -> pd.DataFrame:
    parts = [out[c].rank(pct=True) for c in ["Income/KM", "KM completion %", "Bus-adjusted index", "Mileage"]
             if c in out.columns]
    parts.append((-out["Absent days"]).rank(pct=True))
    out["Score"] = (pd.concat(parts, axis=1).mean(axis=1, skipna=True) * 100).round(0)
    return out.sort_values("Score", ascending=False)


def _score_color(v: float) -> str:
    return good() if v >= 70 else warn() if v >= 40 else bad()


def _score_bar(v: float) -> str:
    return (f"<div style='display:flex;align-items:center;gap:8px;'>"
            f"<div style='width:90px;height:8px;border-radius:6px;background:rgba(128,128,170,.25);overflow:hidden;'>"
            f"<div style='width:{v:.0f}%;height:8px;background:{_score_color(v)};'></div></div><b>{v:.0f}</b></div>")


def _show(df, col, role, absent_reason, with_mileage, ab, min_duties):
    sc = _scorecard(df, col, absent_reason, with_mileage, ab)
    if sc.empty:
        st.info(f"{role} ka data nahi hai.")
        return
    sc = sc[sc["Duties"] >= min_duties]
    if sc.empty:
        st.info(f"Kisi {role} ki {min_duties}+ duty nahi hai. Slider kam karo.")
        return
    sc = _add_score(sc)
    sc.index.name = role

    medals = [("🥇", "#FBBF24", "#d97706"), ("🥈", "#CBD5E1", "#64748B"), ("🥉", "#FB923C", "#b45309")]
    kpi_row([
        (f"{m} {n}", f"{r['Score']:.0f}/100",
         f"{r['Duties']:.0f} duties · ₹{r['Income/KM']:.1f}/KM" if pd.notna(r["Income/KM"]) else f"{r['Duties']:.0f} duties",
         dc, lc)
        for (m, dc, lc), (n, r) in zip(medals, sc.head(3).iterrows())
    ])

    fig = go.Figure(go.Bar(x=[str(i) for i in sc.index], y=sc["Score"], marker_color=[_score_color(v) for v in sc["Score"]],
                           text=sc["Score"], texttemplate="%{text:.0f}", textposition="outside", cliponaxis=False))
    fig.update_layout(showlegend=False, yaxis_range=[0, 115])
    fig.update_xaxes(tickangle=-40)
    plot(fig, f"ss_chart_{role}")

    view = sc.reset_index()
    fmts = {"Duties": "{:,.0f}", "Buses": "{:,.0f}", "KM": "{:,.0f}", "KM completion %": "{:.1f}%",
            "Income/KM": "₹{:.1f}", "Bus-adjusted index": "{:.2f}", "Mileage": "{:.2f}",
            "Absent days": "{:,.0f}", "Score": _score_bar}
    table(view, formats={k: v for k, v in fmts.items() if k in view.columns})

    st.markdown(f"#### {role} × Bus (Income/KM)")
    ok = df[(df["Status"] != "On Leave") & (~df["Pending"]) & (df[col] != "") & (df["Actual"] > 0) & (df["Income"] > 0)]
    s = ok.groupby([col, "Bus"])[["Income", "Actual"]].sum()
    pv = (s["Income"] / s["Actual"]).unstack("Bus")
    pv = pv.loc[pv.index.isin(sc.index)].reset_index()
    pv.columns.name = None
    table(pv, formats={k: "{:.1f}" for k in pv.columns if k != col})


def render():
    page_header("Analytics", "🧑‍✈️ Staff Scorecard", "Driver aur Conductor ka income, KM, mileage aur absence ek jagah")
    d1, d2, label = period_filter("ss", lookback=[0, 1, 2, 3], lookback_default=0)
    buses = sorted(get_accessible_vehicles() or [])   # ✅ Buses selector hata diya
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return
    st.caption(f"📅 {label}")

    df = load_records(tuple(buses), d1, d2)
    if df.empty:
        st.info("Is period mein data nahi hai.")
        return
    min_duties = st.slider("Minimum duties (kam duty wale ignore)", 1, 20, 5, key="ss_min_duties")
    ab = _absences(tuple(buses), d1, d2)

    t1, t2 = st.tabs(["Drivers", "Conductors"])
    with t1:
        _show(df, "Driver", "Driver", "Driver Absent", True, ab, min_duties)
    with t2:
        _show(df, "Conductor", "Conductor", "Conductor Absent", False, ab, min_duties)

    st.caption(
        "Bus-adjusted index: 1.0 = us bus ki average income/KM. 1.1 matlab bus se 10% behtar. "
        "Isse bus/route ka asar hat jaata hai aur staff ka asar dikhta hai. "
        "Score = Income/KM, KM completion, bus-adjusted index, mileage (driver) aur kam absence ka percentile average (0-100). "
        "Absent days KM Loss page mein bharey 'Staff' naam se aate hain. "
        "Split-duty wale din naam field ke hisaab se ginte hain."
    )"""
Staff Scorecard — driver aur conductor ka income, KM, mileage aur absence ek jagah.
Rakho: src/screens/staff_scorecard.py
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.config import supabase
from src.screens.analytics_common import load_records, clean_name, fetch_all
from src.ui.analytics_ui import page_header, period_filter, kpi_row, plot, table, good, bad, warn


@st.cache_data(ttl=300, show_spinner=False)
def _absences(buses: tuple, d1: str, d2: str) -> pd.DataFrame:
    """vehicle_loss_reasons se (KM Loss page mein bhare reasons). Table na ho to khaali."""
    try:
        rows = fetch_all(supabase.table("vehicle_loss_reasons").select("reason, staff_name")
                         .in_("bus_number", list(buses)).gte("date", d1).lte("date", d2).order("date"))
        df = pd.DataFrame(rows, columns=["reason", "staff_name"])
        df["staff_name"] = df["staff_name"].map(clean_name)
        return df
    except Exception:
        return pd.DataFrame(columns=["reason", "staff_name"])


def _scorecard(df: pd.DataFrame, col: str, absent_reason: str, with_mileage: bool, ab: pd.DataFrame) -> pd.DataFrame:
    d = df[(df["Status"] != "On Leave") & (~df["Pending"]) & (df[col] != "")].copy()
    if d.empty:
        return pd.DataFrame()
    ok = d[(d["Actual"] > 0) & (d["Income"] > 0)].copy()
    bus_avg = ok.groupby("Bus")["Income"].sum() / ok.groupby("Bus")["Actual"].sum()
    ok["idx"] = (ok["Income"] / ok["Actual"]) / ok["Bus"].map(bus_avg)

    grp = d.groupby(col)
    sched = grp["Sched"].sum()
    out = pd.DataFrame({
        "Duties": grp.size(),
        "Buses": grp["Bus"].nunique(),
        "KM": grp["Actual"].sum(),
        "KM completion %": grp["Actual"].sum() / sched.where(sched > 0) * 100,
        "Income/KM": ok.groupby(col)["Income"].sum() / ok.groupby(col)["Actual"].sum(),
        "Bus-adjusted index": ok.groupby(col)["idx"].mean(),
    })
    if with_mileage:
        f = d[(d["Diesel"] > 0) & (d["DieselKM"] > 0)]
        out["Mileage"] = f.groupby(col)["DieselKM"].sum() / f.groupby(col)["Diesel"].sum()
    absent = ab[ab["reason"] == absent_reason].groupby("staff_name").size()
    out["Absent days"] = absent.reindex(out.index).fillna(0)
    return out


def _add_score(out: pd.DataFrame) -> pd.DataFrame:
    parts = [out[c].rank(pct=True) for c in ["Income/KM", "KM completion %", "Bus-adjusted index", "Mileage"]
             if c in out.columns]
    parts.append((-out["Absent days"]).rank(pct=True))
    out["Score"] = (pd.concat(parts, axis=1).mean(axis=1, skipna=True) * 100).round(0)
    return out.sort_values("Score", ascending=False)


def _score_color(v: float) -> str:
    return good() if v >= 70 else warn() if v >= 40 else bad()


def _score_bar(v: float) -> str:
    return (f"<div style='display:flex;align-items:center;gap:8px;'>"
            f"<div style='width:90px;height:8px;border-radius:6px;background:rgba(128,128,170,.25);overflow:hidden;'>"
            f"<div style='width:{v:.0f}%;height:8px;background:{_score_color(v)};'></div></div><b>{v:.0f}</b></div>")


def _show(df, col, role, absent_reason, with_mileage, ab, min_duties):
    sc = _scorecard(df, col, absent_reason, with_mileage, ab)
    if sc.empty:
        st.info(f"{role} ka data nahi hai.")
        return
    sc = sc[sc["Duties"] >= min_duties]
    if sc.empty:
        st.info(f"Kisi {role} ki {min_duties}+ duty nahi hai. Slider kam karo.")
        return
    sc = _add_score(sc)
    sc.index.name = role

    medals = [("🥇", "#FBBF24", "#d97706"), ("🥈", "#CBD5E1", "#64748B"), ("🥉", "#FB923C", "#b45309")]
    kpi_row([
        (f"{m} {n}", f"{r['Score']:.0f}/100",
         f"{r['Duties']:.0f} duties · ₹{r['Income/KM']:.1f}/KM" if pd.notna(r["Income/KM"]) else f"{r['Duties']:.0f} duties",
         dc, lc)
        for (m, dc, lc), (n, r) in zip(medals, sc.head(3).iterrows())
    ])

    fig = go.Figure(go.Bar(x=[str(i) for i in sc.index], y=sc["Score"], marker_color=[_score_color(v) for v in sc["Score"]],
                           text=sc["Score"], texttemplate="%{text:.0f}", textposition="outside", cliponaxis=False))
    fig.update_layout(showlegend=False, yaxis_range=[0, 115])
    fig.update_xaxes(tickangle=-40)
    plot(fig, f"ss_chart_{role}")

    view = sc.reset_index()
    fmts = {"Duties": "{:,.0f}", "Buses": "{:,.0f}", "KM": "{:,.0f}", "KM completion %": "{:.1f}%",
            "Income/KM": "₹{:.1f}", "Bus-adjusted index": "{:.2f}", "Mileage": "{:.2f}",
            "Absent days": "{:,.0f}", "Score": _score_bar}
    table(view, formats={k: v for k, v in fmts.items() if k in view.columns})

    st.markdown(f"#### {role} × Bus (Income/KM)")
    ok = df[(df["Status"] != "On Leave") & (~df["Pending"]) & (df[col] != "") & (df["Actual"] > 0) & (df["Income"] > 0)]
    s = ok.groupby([col, "Bus"])[["Income", "Actual"]].sum()
    pv = (s["Income"] / s["Actual"]).unstack("Bus")
    pv = pv.loc[pv.index.isin(sc.index)].reset_index()
    pv.columns.name = None
    table(pv, formats={k: "{:.1f}" for k in pv.columns if k != col})


def render():
    page_header("Analytics", "🧑‍✈️ Staff Scorecard", "Driver aur Conductor ka income, KM, mileage aur absence ek jagah")
    d1, d2, label = period_filter("ss", lookback=[0, 1, 2, 3], lookback_default=0)
    buses = sorted(get_accessible_vehicles() or [])   # ✅ Buses selector hata diya
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return
    st.caption(f"📅 {label}")

    df = load_records(tuple(buses), d1, d2)
    if df.empty:
        st.info("Is period mein data nahi hai.")
        return
    min_duties = st.slider("Minimum duties (kam duty wale ignore)", 1, 20, 5, key="ss_min_duties")
    ab = _absences(tuple(buses), d1, d2)

    t1, t2 = st.tabs(["Drivers", "Conductors"])
    with t1:
        _show(df, "Driver", "Driver", "Driver Absent", True, ab, min_duties)
    with t2:
        _show(df, "Conductor", "Conductor", "Conductor Absent", False, ab, min_duties)

    st.caption(
        "Bus-adjusted index: 1.0 = us bus ki average income/KM. 1.1 matlab bus se 10% behtar. "
        "Isse bus/route ka asar hat jaata hai aur staff ka asar dikhta hai. "
        "Score = Income/KM, KM completion, bus-adjusted index, mileage (driver) aur kam absence ka percentile average (0-100). "
        "Absent days KM Loss page mein bharey 'Staff' naam se aate hain. "
        "Split-duty wale din naam field ke hisaab se ginte hain."
    )
