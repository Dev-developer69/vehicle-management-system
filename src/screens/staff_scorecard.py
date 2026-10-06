"""
Staff Scorecard — driver aur conductor ka income, KM, mileage aur absence ek jagah.
Rakho: src/screens/staff_scorecard.py
"""
import pandas as pd
import streamlit as st

from src.database.config import supabase
from src.screens.analytics_common import header, filters, kpi_cards, load_records, clean_name, fetch_all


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
    medals = [("🥇", "#f59e0b"), ("🥈", "#94a3b8"), ("🥉", "#b45309")]
    kpi_cards([(f"{m} {n}", f"{r['Score']:.0f}/100",
                f"{r['Duties']:.0f} duties · ₹{r['Income/KM']:.1f}/KM" if pd.notna(r["Income/KM"]) else f"{r['Duties']:.0f} duties", c)
               for (m, c), (n, r) in zip(medals, sc.head(3).iterrows())])
    st.bar_chart(sc["Score"])
    st.dataframe(sc.round(2), use_container_width=True, column_config={
        "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
        "KM completion %": st.column_config.NumberColumn("KM completion %", format="%.1f%%"),
    })

    st.markdown(f"**{role} × Bus (Income/KM)**")
    ok = df[(df["Status"] != "On Leave") & (~df["Pending"]) & (df[col] != "") & (df["Actual"] > 0) & (df["Income"] > 0)]
    s = ok.groupby([col, "Bus"])[["Income", "Actual"]].sum()
    pv = (s["Income"] / s["Actual"]).unstack("Bus")
    st.dataframe(pv.loc[pv.index.isin(sc.index)].round(1), use_container_width=True)


def render():
    header("🧑‍✈️ Staff Scorecard", "Driver aur Conductor ka income, KM, mileage aur absence ek jagah")
    d1, d2, buses = filters(60, "ss")
    if not buses:
        return
    df = load_records(tuple(buses), d1, d2)
    if df.empty:
        st.info("Is period mein data nahi hai.")
        return
    min_duties = st.slider("Minimum duties (kam duty wale ignore)", 1, 20, 5)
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
