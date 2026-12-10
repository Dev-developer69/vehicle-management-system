import pandas as pd
import streamlit as st
from src.ui.confirm import confirm_button
from datetime import date

from src.database.auth import get_accessible_vehicles, get_current_role
from src.database.db import (
    get_vehicle_records, get_fuel_fills, get_vehicle_expenses, get_driver_salary,
    get_maintenance_records, get_ledger_manual, save_ledger_manual, delete_ledger_manual,
)
from src.screens.bus_report import (
    _page_style, _report_selector, _metrics_for_segments, _expenses_for_range,
    _retry, _metric_card, _slug,
)
from src.ui.excel_format import _get_date_range, fuel_label

FUEL_CATS = {"fuel", "diesel", "cng"}


def _half_segs(segs):
    """Monthly (01-31) ko 1-15 + 16-31 me todo — har half ka Final Payment alag entry banega."""
    out = []
    for y, m, p in segs:
        out += [(y, m, "1-15"), (y, m, "16-31")] if p == "01-31" else [(y, m, p)]
    return out


def _in_range(df, col, a, b):
    if df.empty:
        return df
    d = pd.to_datetime(df[col])
    return df[(d >= pd.Timestamp(a)) & (d <= pd.Timestamp(b))]


def _build(bus, segs, a, b, spread):
    all_vr = _retry(get_vehicle_records, bus)
    fills = _retry(get_fuel_fills, bus, a, b)
    exp_spread = _retry(_expenses_for_range, bus, a, b)
    sal = _retry(get_driver_salary, bus_number=bus)
    per_seg = _metrics_for_segments(bus, _half_segs(segs), all_vr, fills, exp_spread, sal)

    rows, today = [], date.today()
    # 1) Income = har half ka Final Payment (Bus Report wala exact formula)
    for (y, m, p), met in per_seg:
        end = _get_date_range(y, m, p)[1].date()
        tag = " (ab tak)" if end > today else ""
        rows.append((min(end, today), "Final Payment", f"{y}-{m:02d} · {p}{tag}", met["final_payment"], 0, "payment"))

    # 2) Fuel (fuel_fills — Final Payment me include nahi hota)
    for r in fills.to_dict("records"):
        rows.append((pd.to_datetime(r["Date"]).date(), fuel_label(bus),
                     f"{r['Quantity']} @ ₹{r['Rate']}", 0, float(r["Amount"] or 0), "fuel"))

    # 3) Vehicle expenses (maintenance bhi yahin hai) — fuel category skip
    if spread:
        exp = exp_spread
    else:
        exp = _in_range(_retry(get_vehicle_expenses, bus), "Date", a, b)
        if not exp.empty:
            exp = exp[~exp["Category"].fillna("").str.strip().str.lower().isin(FUEL_CATS)]
    for r in exp.to_dict("records"):
        rows.append((pd.to_datetime(r["Date"]).date(), r["Category"], r.get("Description") or "",
                     0, float(r["Amount"] or 0), "expense"))

    # 4) Driver salary — asli diya hua (paid)
    for r in _in_range(sal, "Date", a, b).to_dict("records"):
        rows.append((pd.to_datetime(r["Date"]).date(), "Driver Salary",
                     f"{r['Driver Name']} ({r['Transaction']})", 0, float(r["Salary"] or 0), "salary"))

    # 5) Manual entries
    man = _retry(get_ledger_manual, bus, a, b)
    for r in man.to_dict("records"):
        rows.append((pd.to_datetime(r["entry_date"]).date(), r["category"], r["description"] or "",
                     float(r["income"] or 0), float(r["expense"] or 0), "manual"))

    df = (pd.DataFrame(rows, columns=["Date", "Category", "Description", "Income", "Expense", "Source"])
            .sort_values("Date", kind="stable").reset_index(drop=True))
    df["Balance"] = (df["Income"] - df["Expense"]).cumsum()
    report_bachat = sum(m["final_payment"] - m["diesel_cost"] - m["expenses"] - m["expected_salary"]
                        for _, m in per_seg)
    return df, man, report_bachat


def _maintenance_check(bus, a, b):
    m = _in_range(_retry(get_maintenance_records, bus), "Date", a, b)
    e = _in_range(_retry(get_vehicle_expenses, bus), "Date", a, b)
    m_tot = pd.to_numeric(m["Cost"], errors="coerce").fillna(0).sum() if not m.empty else 0.0
    e_tot = (pd.to_numeric(e.loc[e["Category"].astype(str).str.startswith("Maintenance - "), "Amount"],
                           errors="coerce").fillna(0).sum() if not e.empty else 0.0)
    return float(m_tot), float(e_tot)


def bus_ledger_view():
    _page_style()
    top_l, top_r = st.columns([5, 1])
    top_l.markdown("### 📒 Bus Ledger")
    if top_r.button("🏠 Home", key="bl_home", width="stretch"):
        st.session_state["login_state"] = None
        st.rerun()

    accessible = get_accessible_vehicles()
    if not accessible:
        st.info("Koi accessible vehicle nahi mila.")
        return
    bus = st.selectbox("Bus chuno", accessible, key="bl_bus")
    sel = _report_selector("bl", "🔄 Load Ledger", "bl_load")
    spread = st.checkbox("Recurring kharche (installment/insurance) Bus Report ki tarah half-month me baanto",
                         value=False, key="bl_spread")
    a, b = sel["from_date"], sel["to_date"]
    st.caption(f"📅 {sel['label']} · {a} → {b}")

    key = f"bl_{bus}_{a}_{b}_{spread}_{date.today()}"
    if sel["load"] or key not in st.session_state:
        with st.spinner("Ledger ban raha hai..."):
            st.session_state[key] = _build(bus, sel["segs"], a, b, spread)
    df, man, report_bachat = st.session_state[key]

    if df.empty:
        st.info("📭 Is period me koi entry nahi mili.")
        return

    inc, exp_ = df["Income"].sum(), df["Expense"].sum()
    c1, c2, c3 = st.columns(3)
    with c1: _metric_card("💰 Income (Final Payment)", f"₹{inc:,.0f}")
    with c2: _metric_card("🧾 Total Kharcha", f"₹{exp_:,.0f}")
    with c3: _metric_card("✅ Bachat", f"₹{inc - exp_:,.0f}")

    g1, g2 = st.columns(2)
    with g1:
        st.markdown("**Paisa kahan se aaya**")
        st.bar_chart(df[df["Income"] > 0].groupby("Category")["Income"].sum())
    with g2:
        st.markdown("**Kharcha kahan gaya**")
        st.bar_chart(df[df["Expense"] > 0].groupby("Category")["Expense"].sum())

    st.dataframe(df, hide_index=True, width="stretch")
    st.download_button("📥 Download CSV", df.to_csv(index=False).encode("utf-8"),
                       file_name=f"ledger_{bus}_{_slug(sel['label'])}.csv", mime="text/csv", key="bl_csv")

    with st.expander("🔍 Cross-check"):
        m_tot, e_tot = _maintenance_check(bus, a, b)
        x, y, z = st.columns(3)
        x.metric("Maintenance records", f"₹{m_tot:,.0f}")
        y.metric("Expenses me (Maintenance - ...)", f"₹{e_tot:,.0f}")
        z.metric("Farq", f"₹{m_tot - e_tot:,.0f}")
        if abs(m_tot - e_tot) < 1:
            st.success("✅ Maintenance match kar raha hai")
        else:
            st.error("⚠️ Maintenance aur expenses me farq — kisi record ka expense row missing ya purana hai")
        st.metric("Bus Report ka Final Bachat (expected salary basis)", f"₹{report_bachat:,.0f}")
        st.caption("Ledger ki Bachat aur Bus Report ke Final Bachat me farq do wajah se: (1) ledger me driver salary "
                   "asli PAID hai, Bus Report me EXPECTED; (2) recurring kharche ka checkbox.")

    if get_current_role() in ("admin", "manager", "subordinate"):
        with st.expander("➕ Extra entry (toll, challan, other income...)"):
            with st.form("bl_form", clear_on_submit=True):
                d = st.date_input("Date", value=date.today())
                cat = st.selectbox("Category", ["Other Income", "Toll", "Challan/Fine", "Other Expense"])
                desc = st.text_input("Description")
                typ = st.radio("Type", ["Income", "Kharcha"], horizontal=True)
                amt = st.number_input("Amount", min_value=0.0, step=100.0)
                if st.form_submit_button("Save") and amt > 0:
                    save_ledger_manual(bus, d, cat, desc,
                                       amt if typ == "Income" else 0, amt if typ == "Kharcha" else 0)
                    st.session_state.pop(key, None)
                    st.rerun()
        if not man.empty:
            with st.expander("🗑️ Extra entry delete karo"):
                lbl = {r["id"]: f"{r['entry_date']} · {r['category']} · ₹{(r['income'] or r['expense']):,.0f}"
                       for r in man.to_dict("records")}
                pick = st.selectbox("Entry", list(lbl), format_func=lbl.get, key="bl_pick")
                if confirm_button("Delete", key="bl_del"):
                    delete_ledger_manual(pick)
                    st.session_state.pop(key, None)
                    st.rerun()
