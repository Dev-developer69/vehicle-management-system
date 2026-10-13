import streamlit as st
import pandas as pd
import calendar
from datetime import date
from src.ui.home_base_layout import home_layout, page_bg
from src.database.db import (
    get_vehicle_expenses, get_driver_salary,
    get_diesel_rate_payment, get_diesel_summary,
    get_maintenance_records,
)
from src.database.auth import get_accessible_vehicles
from src.database.config import supabase_admin
from src.ui.excel_format import _get_date_range, year_selectbox
from src.screens.profit_per_bus import (
    _load_rules, _rule_for, _split_expenses, _FREQ_UI, _UI_TO_FREQ,
)

ALL_BUSES = [("3131", "3131_E"), ("0303", "0303_E"), ("7389", "7389_E"), ("2350", "2350_E"), ("AT7389", "AT7389_E")]
_FUEL_CATS = {"fuel", "diesel", "cng"}


# ══════════════════════════════════════════════
# RECURRING RULES EDITOR
# ══════════════════════════════════════════════
def _rules_editor(buses: list):
    with st.expander("⚙️ Recurring expenses (installment / insurance jaise)"):
        st.caption("Jo kharcha mahine ya saal mein ek baar kata ho (installment, insurance), use yahan batao — "
                   "Profit per Bus (aur neeche 'Baanta hua' option) me wo ek hi period mein nahi girega, "
                   "apne saare periods mein barabar baant diya jayega.")

        cats = {}
        for b in buses:
            df = get_vehicle_expenses(b)
            if df.empty or "Category" not in df:
                continue
            for name in df["Category"].dropna().astype(str).str.strip().unique():
                if name and name.lower() not in _FUEL_CATS:
                    cats.setdefault(name.lower(), name)

        if not cats:
            st.info("Abhi koi expense category nahi mili.")
            return

        rules = _load_rules()
        keys = sorted(cats)
        current = {k: _rule_for(k, rules) for k in keys}
        ed_df = pd.DataFrame({
            "Category": [cats[k] for k in keys],
            "Kitni baar lagta hai": [_FREQ_UI[current[k]] for k in keys],
        })
        edited = st.data_editor(
            ed_df, hide_index=True, width='stretch', key="exp_rules_editor", disabled=["Category"],
            column_config={"Kitni baar lagta hai": st.column_config.SelectboxColumn(
                "Kitni baar lagta hai", options=list(_UI_TO_FREQ), required=True)})

        if st.button("💾 Save rules", key="exp_rules_save", type="primary"):
            user = st.session_state.get("user")
            email = user.email if user else "unknown"
            new = {k: _UI_TO_FREQ[v] for k, v in zip(keys, edited["Kitni baar lagta hai"])}
            changed = [{"category": k, "frequency": v, "updated_by": email}
                       for k, v in new.items() if v != current[k]]
            if not changed:
                st.info("Koi badlav nahi.")
            else:
                try:
                    supabase_admin.table("expense_recurrence").upsert(changed, on_conflict="category").execute()
                    _load_rules.clear()
                    # cached bus totals purane rules ke hisaab se the — hata do
                    for k in [k for k in st.session_state if str(k).startswith("exp_cache_")]:
                        st.session_state.pop(k, None)
                    st.success(f"{len(changed)} rule save ho gaye.")
                    st.rerun()
                except Exception as ex:
                    st.error(f"Save nahi hua: {ex}")
                    st.caption("Shayad `expense_recurrence` table nahi bani. Pehle wala SQL Supabase me chalao.")


# ══════════════════════════════════════════════
# COST HELPERS
# ══════════════════════════════════════════════
def _vehicle_exp(bus: str, start, end, distribute: bool, rules: dict):
    """Returns (total, category_df[Category, Amount], recurring_part).
    distribute=False -> jis date ko kharcha hua, usi period me poora.
    distribute=True  -> recurring kharche apne coverage ke periods me barabar baante hue (Profit page jaisa)."""
    empty = pd.DataFrame(columns=["Category", "Amount"])
    df = get_vehicle_expenses(bus)
    if df.empty:
        return 0.0, empty, 0.0
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"])
    df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce").fillna(0)

    if not distribute:
        df = df[(df["Date"] >= start) & (df["Date"] <= end)]
        if df.empty:
            return 0.0, empty, 0.0
        cat = df.groupby("Category")["Amount"].sum().reset_index()
        return float(df["Amount"].sum()), cat, 0.0

    e = pd.DataFrame({
        "bus_number": bus,
        "date": df["Date"],
        "category": df["Category"].fillna("").astype(str),
        "amount": df["Amount"],
    }).dropna(subset=["date"])
    contrib, _ = _split_expenses(e, rules, pd.Timestamp(start), pd.Timestamp(end))
    if contrib.empty:
        return 0.0, empty, 0.0
    cat = contrib.groupby("Category")["amount"].sum().reset_index().rename(columns={"amount": "Amount"})
    rec = float(contrib.loc[contrib["recurring"], "amount"].sum())
    return float(contrib["amount"].sum()), cat, rec


def _get_diesel_cost(bus: str, start, end, month: int, period: str) -> float:
    diesel_df = get_diesel_summary(bus, str(start.date()), str(end.date()))
    if diesel_df.empty:
        return 0.0
    total_diesel = diesel_df["Diesel"].sum()
    rate_data    = get_diesel_rate_payment(bus, month, period)
    return round(total_diesel * rate_data["rate"], 2)


def _get_salary_cost(bus: str, start, end) -> float:
    sal_df = get_driver_salary(bus_number=bus)
    if sal_df.empty:
        return 0.0
    sal_df["Date"] = pd.to_datetime(sal_df["Date"])
    sal_df = sal_df[(sal_df["Date"] >= start) & (sal_df["Date"] <= end)]
    return float(sal_df["Salary"].sum()) if not sal_df.empty else 0.0


def _get_maintenance_cost(bus: str, start, end) -> float:
    maint_df = get_maintenance_records(bus)
    if maint_df.empty:
        return 0.0
    maint_df["Date"] = pd.to_datetime(maint_df["Date"])
    maint_df = maint_df[(maint_df["Date"] >= start) & (maint_df["Date"] <= end)]
    return float(maint_df["Cost"].sum()) if not maint_df.empty else 0.0


# ══════════════════════════════════════════════
# BUS DETAIL
# ══════════════════════════════════════════════
def _show_bus_detail(bus: str, start, end, month: int, period: str, distribute: bool, rules: dict):
    vehicle_exp_total, cat_df, rec_part = _vehicle_exp(bus, start, end, distribute, rules)
    diesel_cost  = _get_diesel_cost(bus, start, end, month, period)
    salary_cost  = _get_salary_cost(bus, start, end)
    maint_cost   = _get_maintenance_cost(bus, start, end)
    grand_total  = vehicle_exp_total + diesel_cost + salary_cost + maint_cost

    st.markdown(f"""
    <div style='background:#1E1E3A;border-radius:16px;padding:24px;
                border:1px solid #7B8CFF;margin:12px 0;'>
        <div style='font-size:1.3rem;font-weight:700;color:#7B8CFF;margin-bottom:16px;'>
            🚌 Bus {bus} — Detailed Expenses
        </div>
    """, unsafe_allow_html=True)

    fuel = "CNG" if bus == "AT7389" else "Diesel"
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("🧾 Vehicle Exp",  f"₹{vehicle_exp_total:,.0f}")
    c2.metric(f"⛽ {fuel}",       f"₹{diesel_cost:,.0f}")
    c3.metric("👤 Salary",       f"₹{salary_cost:,.0f}")
    c4.metric("🔧 Maintenance",  f"₹{maint_cost:,.0f}")
    c5.metric("📊 Grand Total",  f"₹{grand_total:,.0f}")

    st.markdown("</div>", unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)

    if not cat_df.empty:
        st.markdown("**🧾 Vehicle Expenses — Category wise:**")
        cat_df = cat_df.sort_values("Amount", ascending=False)
        cat_df["Amount"] = cat_df["Amount"].apply(lambda x: f"₹{x:,.0f}")
        st.dataframe(cat_df, width='stretch', hide_index=True)
        if distribute and rec_part > 0:
            st.caption(f"↻ wali rows recurring kharche ka is period ka hissa hain (₹{rec_part:,.0f}).")

    sal_df = get_driver_salary(bus_number=bus)
    if not sal_df.empty:
        sal_df["Date"] = pd.to_datetime(sal_df["Date"])
        sal_df = sal_df[(sal_df["Date"] >= start) & (sal_df["Date"] <= end)]
        if not sal_df.empty:
            st.markdown("**👤 Driver Salary Records:**")
            show_sal = sal_df[["Date", "Driver Name", "Salary", "Transaction"]].copy()
            show_sal["Date"]   = show_sal["Date"].dt.strftime("%Y-%m-%d")
            show_sal["Salary"] = show_sal["Salary"].apply(lambda x: f"₹{x:,.0f}")
            st.dataframe(show_sal, width='stretch', hide_index=True)

    st.markdown(f"""
    <div style='background:linear-gradient(135deg,#2D2D5E,#1E1E3A);border-radius:12px;
                padding:16px;text-align:center;margin-top:12px;border:1px solid #7B8CFF;'>
        <span style='color:#aaa;font-size:0.9rem;'>Grand Total — Bus {bus}: </span>
        <span style='color:#7B8CFF;font-size:1.6rem;font-weight:bold;'>₹{grand_total:,.0f}</span>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)


# ══════════════════════════════════════════════
# PAGE
# ══════════════════════════════════════════════
def expenses():
    if st.button('Home page', type='secondary', width='stretch',
                 icon=':material/home:', shortcut='control+backspace'):
        st.session_state['login_state'] = None
        st.rerun()

    home_layout()
    page_bg("#5C3D2E")  # Burnt Amber
    st.markdown("<h2 style='text-align:center;'>Expenses 🧾</h2>", unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)

    accessible    = get_accessible_vehicles()
    visible_buses = [(bus, state) for bus, state in ALL_BUSES if bus in accessible]

    if not visible_buses:
        st.warning("⚠️ Aapko kisi bhi vehicle ka access nahi hai.")
        return

    # ── Vehicle buttons ──
    n = len(visible_buses)
    i = 0
    while i < n:
        if i == n - 1:
            # akela bacha last bus — center me dikhao
            _, ccenter, _ = st.columns([1, 2, 1], gap='small')
            bus, state = visible_buses[i]
            with ccenter:
                if st.button(f"🚌 Bus {bus}", type='secondary', width='stretch', key=f"exp_btn_{bus}"):
                    st.session_state['login_state'] = state
                    st.rerun()
            i += 1
        else:
            col1, col2 = st.columns(2, gap='small')
            for j, col in enumerate([col1, col2]):
                bus, state = visible_buses[i + j]
                with col:
                    if st.button(f"🚌 Bus {bus}", type='secondary', width='stretch', key=f"exp_btn_{bus}"):
                        st.session_state['login_state'] = state
                        st.rerun()
            i += 2

    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown("---")

    # ── Period filter ──
    st.markdown("### Expenses Summary 📊")
    fc_year, fc1, fc2, fc3 = st.columns([1, 2, 3, 1])
    with fc_year:
        summary_year = year_selectbox(key="summary_year")
    with fc1:
        summary_month = st.selectbox(
            "Month",
            options=list(range(1, 13)),
            index=date.today().month - 1,
            format_func=lambda x: date(2000, x, 1).strftime("%B"),
            key="summary_month",
        )
    with fc2:
        summary_period = st.radio(
            "Period", ["1-15", "16-31", "01-31"],
            index=2, horizontal=True, key="summary_period",
        )
    with fc3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Refresh", key="exp_refresh", width='stretch'):
            for k in [k for k in st.session_state if str(k).startswith("exp_cache_")]:
                st.session_state.pop(k, None)
            st.session_state["open_bus_detail"] = None
            st.rerun()

    distribute = st.toggle(
        "↻ Recurring kharche baante hue dikhao (installment / insurance — Profit page jaisa)",
        value=True, key="exp_distribute",
    )

    year       = summary_year
    start, end = _get_date_range(year, summary_month, summary_period)
    rules      = _load_rules()
    rules_sig  = hash(tuple(sorted(rules.items())))

    # ── Per bus totals (cached) ──
    bus_data = {}
    for bus, _ in visible_buses:
        cache_key = f"exp_cache_{bus}_{year}_{summary_month}_{summary_period}_{int(distribute)}_{rules_sig}"
        if cache_key not in st.session_state:
            vehicle_exp, _cat, _rec = _vehicle_exp(bus, start, end, distribute, rules)
            diesel_cost = _get_diesel_cost(bus, start, end, summary_month, summary_period)
            salary_cost = _get_salary_cost(bus, start, end)
            maint_cost  = _get_maintenance_cost(bus, start, end)
            st.session_state[cache_key] = {
                "vehicle_exp": vehicle_exp,
                "diesel":      diesel_cost,
                "salary":      salary_cost,
                "maint":       maint_cost,
                "total":       vehicle_exp + diesel_cost + salary_cost + maint_cost,
            }
        bus_data[bus] = st.session_state[cache_key]

    # ── Summary Cards ──
    card_cols = st.columns(len(visible_buses))
    for i, (bus, _) in enumerate(visible_buses):
        d = bus_data[bus]
        with card_cols[i]:
            is_open = st.session_state.get("open_bus_detail") == bus
            fuel = "CNG" if bus == "AT7389" else "Diesel"

            # Card HTML
            border = "2px solid #7B8CFF" if is_open else "1px solid #2D2D5E"
            st.markdown(f"""
            <div style='background:#1E1E3A;border-radius:14px;padding:20px;
                        text-align:center;border:{border};margin-bottom:4px;'>
                <div style='font-size:1.7rem;color:#7B8CFF;font-weight:bold;'>
                    ₹{d["total"]:,.0f}
                </div>
                <div style='color:#ccc;margin-top:6px;font-size:0.95rem;font-weight:600;'>
                    Bus {bus}
                </div>
                <div style='color:#888;margin-top:6px;font-size:0.75rem;'>
                    Exp ₹{d["vehicle_exp"]:,.0f} · {fuel} ₹{d["diesel"]:,.0f}
                    · Salary ₹{d["salary"]:,.0f}
                </div>
                <div style='color:#7B8CFF;margin-top:8px;font-size:0.8rem;'>
                    {"▲ Tap to close" if is_open else "▼ Tap for breakdown →"}
                </div>
            </div>
            """, unsafe_allow_html=True)

            if st.button(
                "▼ Details" if not is_open else "▲ Close",
                key=f"card_toggle_{bus}",
                width='stretch',
                type="secondary",
            ):
                if is_open:
                    st.session_state["open_bus_detail"] = None
                else:
                    # ✅ sirf ek hi open — baaki sab band
                    st.session_state["open_bus_detail"] = bus
                st.rerun()

    # ── Detail view — sirf ek bus ka ──
    open_bus = st.session_state.get("open_bus_detail")
    if open_bus and open_bus in [b for b, _ in visible_buses]:
        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown("---")
        _show_bus_detail(open_bus, start, end, summary_month, summary_period, distribute, rules)
        st.markdown("---")

    # ── Grand total ──
    st.markdown("<br>", unsafe_allow_html=True)
    grand_total = sum(d["total"] for d in bus_data.values())
    st.markdown(f"""
    <div style='background:#2D2D5E;border-radius:12px;padding:16px;text-align:center;'>
        <span style='color:#aaa;font-size:1rem;'>Total Expenses (All Buses): </span>
        <span style='color:#9B59B6;font-size:1.5rem;font-weight:bold;'>₹{grand_total:,.0f}</span>
    </div>
    """, unsafe_allow_html=True)

    # ── Recurring rules ──
    st.markdown("<br>", unsafe_allow_html=True)
    _rules_editor([b for b, _ in visible_buses])

    st.markdown("""
    <div style='position:fixed;bottom:20px;width:100%;text-align:center;color:white;font-size:0.9rem;'>
        <p>Created with ❤️ by Dev-developer69</p>
    </div>""", unsafe_allow_html=True)
