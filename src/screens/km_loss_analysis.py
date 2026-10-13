"""
KM Loss Analysis page.
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.config import supabase, supabase_admin
from src.database.db import get_vehicle_records, get_scheduled_km
from src.ui.analytics_ui import page_header, period_filter, plot, table, money, signed, good, bad, warn

REASONS = ["Conductor Absent", "Driver Absent", "Breakdown", "Other"]
NO_REASON = "Reason not entered"


# ───────────────────────── DB helpers ─────────────────────────
def get_loss_reasons(buses: list, d1: str, d2: str) -> pd.DataFrame:
    cols = ["Bus", "Date", "Reason", "Staff", "Note"]
    res = (supabase.table("vehicle_loss_reasons").select("*")
           .in_("bus_number", buses).gte("date", d1).lte("date", d2).execute())
    if not res.data:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(res.data).rename(columns={
        "bus_number": "Bus", "date": "Date", "reason": "Reason", "staff_name": "Staff", "note": "Note"})
    return df[cols]


def save_loss_reasons(rows: list, email: str) -> None:
    if not rows:
        return
    payload = [{
        "bus_number": r["Bus"], "date": str(r["Date"]), "reason": r["Reason"],
        "staff_name": (r.get("Staff") or "").strip(), "note": (r.get("Note") or "").strip(),
        "updated_by": email,
    } for r in rows]
    supabase_admin.table("vehicle_loss_reasons").upsert(payload, on_conflict="bus_number,date").execute()


def delete_loss_reason(bus: str, date_str: str) -> None:
    supabase_admin.table("vehicle_loss_reasons").delete().eq("bus_number", bus).eq("date", date_str).execute()


# ───────────────────────── Data build ─────────────────────────
@st.cache_data(ttl=300, show_spinner="Data load ho raha hai...")
def _build(buses: tuple, d1: str, d2: str) -> pd.DataFrame:
    frames = []
    for b in buses:
        df = get_vehicle_records(b)
        if df.empty:
            continue
        df = df.copy()
        df["Bus"] = b
        df["DefaultSched"] = get_scheduled_km(b)
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["Date"] = pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d")
    df = df[(df["Date"] >= d1) & (df["Date"] <= d2)].copy()
    for c in ["Scheduled KM", "Actual KM", "Income"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    on_leave = df["Status"] == "On Leave"
    # entry pending = Present par Actual KM khaali -> loss mein nahi ginenge
    df["Pending"] = (~on_leave) & df["Actual KM"].isna()
    df = df[~df["Pending"]].copy()

    df["Actual KM"] = df["Actual KM"].fillna(0)
    sched = df["Scheduled KM"].fillna(0)
    df["Sched"] = sched.where(sched > 0, df["DefaultSched"])
    df["Lost"] = (df["Sched"] - df["Actual KM"]).clip(lower=0)

    # EPKM: bus-wise, fallback fleet
    ok = df[(df["Actual KM"] > 0) & (df["Income"] > 0)]
    fleet_epkm = ok["Income"].sum() / ok["Actual KM"].sum() if not ok.empty else 0
    bus_epkm = (ok.groupby("Bus")["Income"].sum() / ok.groupby("Bus")["Actual KM"].sum()).to_dict()
    df["EPKM"] = df["Bus"].map(bus_epkm).fillna(fleet_epkm)
    df["LostIncome"] = df["Lost"] * df["EPKM"]
    return df


def _breakdown_episodes(loss_df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    bd = loss_df[loss_df["Reason"] == "Breakdown"]
    for bus, g in bd.groupby("Bus"):
        dates = sorted(pd.to_datetime(g["Date"]).tolist())
        start = prev = dates[0]
        eps = []
        for d in dates[1:]:
            if (d - prev).days > 1:
                eps.append((start, prev))
                start = d
            prev = d
        eps.append((start, prev))
        for i, (s, e) in enumerate(eps):
            gap = (s - eps[i - 1][1]).days - 1 if i > 0 else None
            rows.append({"Bus": bus, "Start": s.date(), "End": e.date(),
                         "Downtime (days)": (e - s).days + 1, "Days since last breakdown": gap})
    return pd.DataFrame(rows)


# ───────────────────────── Page ─────────────────────────
def render():
    page_header("Analytics", "📉 KM Loss Analysis", "Kahan KM gaye, kis reason se — aur kitni income gayi")
    d1, d2, label = period_filter("kl")
    buses = sorted(get_accessible_vehicles() or [])   # ✅ Buses selector hata diya — saari accessible buses
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return
    st.caption(f"📅 {label}")

    df = _build(tuple(buses), d1, d2)
    if df.empty:
        st.info("Is period mein data nahi hai.")
        return

    reasons = get_loss_reasons(buses, d1, d2)
    df = df.merge(reasons.rename(columns={"Reason": "Reason_", "Staff": "Staff_", "Note": "Note_"}),
                  on=["Bus", "Date"], how="left")
    loss = df[df["Lost"] > 0].copy()
    loss["Reason"] = loss["Reason_"].fillna(NO_REASON)

    total_sched, total_lost = df["Sched"].sum(), loss["Lost"].sum()
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Lost KM", f"{total_lost:,.0f}")
    k2.metric("Loss %", f"{(total_lost / total_sched * 100) if total_sched else 0:.1f}%")
    k3.metric("Lost Income (est.)", f"₹{loss['LostIncome'].sum():,.0f}")
    k4.metric("Loss Days", f"{len(loss)}")
    st.caption("Lost income = Lost KM × us bus ka average income/KM. Jin dino Actual KM khaali hai (entry pending) wo ginti mein nahi.")

    if loss.empty:
        st.success("Is period mein koi KM loss nahi 🎉")
        return

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        ["Reason Pareto", "Bus-wise", "Fleet vs Bus dips", "Staff & Breakdown", "✍️ Reason entry"])

    # 1. Pareto
    with tab1:
        p = (loss.groupby("Reason").agg(Lost_KM=("Lost", "sum"), Days=("Lost", "size"),
                                        Lost_Income=("LostIncome", "sum"))
             .sort_values("Lost_KM", ascending=False))
        p["Share %"] = (p["Lost_KM"] / p["Lost_KM"].sum() * 100).round(1)
        p["Cumulative %"] = p["Share %"].cumsum().round(1)
        fig = go.Figure(go.Bar(x=list(p.index), y=p["Lost_KM"], marker_color=warn(),
                               text=p["Lost_KM"], texttemplate="%{text:,.0f}", textposition="outside", cliponaxis=False))
        fig.update_layout(showlegend=False, yaxis_title="Lost KM")
        plot(fig, "kl_pareto")
        table(p.reset_index(), formats={"Lost_KM": "{:,.0f}", "Days": "{:,.0f}", "Lost_Income": "₹{:,.0f}",
                                        "Share %": "{:.1f}%", "Cumulative %": "{:.1f}%"})
        if NO_REASON in p.index:
            st.warning(f"{int(p.loc[NO_REASON, 'Days'])} loss din ka reason bhara nahi hai — 'Reason entry' tab mein bharo.")

    # 2. Bus-wise
    with tab2:
        b = df.groupby("Bus").agg(Scheduled=("Sched", "sum"), Actual=("Actual KM", "sum"),
                                  Lost=("Lost", "sum"), Lost_Income=("LostIncome", "sum"))
        b["Loss %"] = (b["Lost"] / b["Scheduled"] * 100).round(1)
        b["EPKM"] = df.groupby("Bus")["EPKM"].first().round(1)
        b = b.sort_values("Loss %", ascending=False)
        fig = go.Figure(go.Bar(x=list(b.index), y=b["Loss %"], marker_color=bad(),
                               text=b["Loss %"], texttemplate="%{text:.1f}%", textposition="outside", cliponaxis=False))
        fig.update_layout(showlegend=False, yaxis_title="Loss %")
        fig.update_yaxes(tickformat=".0f")
        plot(fig, "kl_busloss")
        table(b.reset_index(), formats={"Scheduled": "{:,.0f}", "Actual": "{:,.0f}", "Lost": "{:,.0f}",
                                        "Lost_Income": "₹{:,.0f}", "Loss %": "{:.1f}%", "EPKM": "₹{:.1f}"})
        pv = loss.pivot_table(index="Bus", columns="Reason", values="Lost", aggfunc="sum", fill_value=0).reset_index()
        pv.columns.name = None
        st.markdown("#### Bus × Reason (Lost KM)")
        table(pv, formats={k: "{:,.0f}" for k in pv.columns if k != "Bus"})

    # 3. Fleet vs bus-specific
    with tab3:
        if len(buses) < 2:
            st.info("Fleet-wide vs Bus-specific ke liye kam se kam 2 buses chahiye.")
        else:
            thr = st.slider("Itni ya zyada buses ek din loss karein to 'Fleet-wide'", 2, max(2, len(buses)),
                            min(3, max(2, len(buses))), key="kl_thr")
            daily = loss.groupby("Date").agg(Buses=("Bus", "nunique"), Lost=("Lost", "sum"),
                                             Bus_list=("Bus", lambda s: ", ".join(sorted(set(s)))))
            daily["Type"] = daily["Buses"].apply(lambda n: "Fleet-wide" if n >= thr else "Bus-specific")
            dd = daily.reset_index()
            pvd = dd.pivot_table(index="Date", columns="Type", values="Lost", aggfunc="sum").fillna(0)
            fig = go.Figure()
            for t_name, color in [("Fleet-wide", bad()), ("Bus-specific", warn())]:
                if t_name in pvd.columns:
                    fig.add_trace(go.Bar(name=t_name, x=list(pvd.index), y=pvd[t_name], marker_color=color))
            fig.update_layout(barmode="stack", yaxis_title="Lost KM")
            plot(fig, "kl_daily", xtype="date")
            table(dd.sort_values("Lost", ascending=False), formats={"Buses": "{:,.0f}", "Lost": "{:,.0f}"})
            st.caption("Fleet-wide din ka common reason dhundho (strike/route/holiday). Bus-specific ka apna reason hota hai.")

    # 4. Staff & breakdown
    with tab4:
        sa = loss[loss["Reason"].isin(["Conductor Absent", "Driver Absent"])].copy()
        sa["Staff"] = sa["Staff_"].fillna("").replace("", "(naam nahi bhara)")
        st.markdown("#### Staff-wise absence")
        if sa.empty:
            st.info("Abhi staff absence ka record nahi.")
        else:
            sg = (sa.groupby(["Reason", "Staff"]).agg(Days=("Lost", "size"), Lost_KM=("Lost", "sum"))
                  .sort_values("Days", ascending=False).reset_index())
            table(sg, formats={"Days": "{:,.0f}", "Lost_KM": "{:,.0f}"})
        st.markdown("#### Breakdown downtime")
        eps = _breakdown_episodes(loss)
        if eps.empty:
            st.info("Is period mein breakdown record nahi.")
        else:
            eps["Start"], eps["End"] = eps["Start"].astype(str), eps["End"].astype(str)
            table(eps, formats={"Downtime (days)": "{:,.0f}", "Days since last breakdown": "{:,.0f}"})

    # 5. Reason entry (editable — st.data_editor hi rehta hai)
    with tab5:
        st.markdown("Loss wale dino ka reason chuno aur Save dabao. Saved reason badalna ho to dobara chuno.")
        ed = loss[["Bus", "Date", "Lost", "Reason_", "Staff_", "Note_"]].rename(
            columns={"Reason_": "Reason", "Staff_": "Staff", "Note_": "Note"}).sort_values("Date", ascending=False)
        ed["Lost"] = ed["Lost"].round(0)
        ed["Reason"] = ed["Reason"].fillna("")
        ed["Staff"] = ed["Staff"].fillna("")
        ed["Note"] = ed["Note"].fillna("")
        edited = st.data_editor(
            ed, hide_index=True, width='stretch', key="loss_editor",
            disabled=["Bus", "Date", "Lost"],
            column_config={"Reason": st.column_config.SelectboxColumn("Reason", options=[""] + REASONS)})
        if st.button("💾 Save reasons", type="primary", key="kl_save"):
            user = st.session_state.get("user")
            email = user.email if user else "unknown"
            to_save = edited[edited["Reason"] != ""].to_dict("records")
            try:
                save_loss_reasons(to_save, email)
                _build.clear()
                st.success(f"{len(to_save)} entries save ho gayi.")
                st.rerun()
            except Exception as e:
                st.error(f"Save failed: {e}")
