import calendar
import streamlit as st
import pandas as pd
from datetime import date
from src.ui.home_base_layout import home_layout

from src.database.auth import get_accessible_vehicles, get_current_role
from src.database.db import (
    get_salary_check, get_driver_salary, save_driver_salary,
    get_driver_rate, save_driver_rate, get_drivers_for_buses,
    get_driver_license, save_driver_license, get_driver_report, rename_driver,
)

REPORT_TYPES = ["Half-month", "Monthly", "Quarterly", "Half-yearly", "Yearly"]


# ──────────────────────────────────────────────
# HELPER: Vibrant HTML table (teal→purple header, glowing TOTAL row)
# ──────────────────────────────────────────────
def _render_html_table(df: pd.DataFrame, total_row: dict = None):
    cols = list(df.columns)
    html = [
        "<div style='overflow-x:auto;border-radius:14px;"
        "border:1px solid rgba(123,140,255,0.35);"
        "box-shadow:0 4px 24px rgba(20,160,133,0.15), 0 0 0 1px rgba(255,255,255,0.03) inset;'>"
        "<table style='width:100%;border-collapse:collapse;color:#f0f0f0;font-size:0.88rem;'>"
    ]
    html.append("<thead><tr>")
    for c in cols:
        html.append(
            f"<th style='padding:12px 10px;text-align:left;white-space:nowrap;"
            f"background:linear-gradient(90deg,#14A085,#7B8CFF);color:#fff;"
            f"font-weight:700;letter-spacing:0.3px;'>{c}</th>"
        )
    html.append("</tr></thead><tbody>")

    for i, r in enumerate(df.to_dict("records")):
        row_bg = "#182838" if i % 2 == 0 else "#1E2B3D"
        html.append("<tr style='transition:background 0.2s;'>")
        for c in cols:
            val = r.get(c, "")
            val = "" if pd.isna(val) else val
            html.append(
                f"<td style='border-bottom:1px solid rgba(123,140,255,0.12);padding:10px;"
                f"white-space:nowrap;background:{row_bg};color:#eee;'>{val}</td>"
            )
        html.append("</tr>")

    if total_row:
        html.append(
            "<tr style='background:linear-gradient(90deg,rgba(20,160,133,0.35),rgba(123,140,255,0.35));'>"
        )
        for c in cols:
            val = total_row.get(c, "")
            html.append(
                f"<td style='padding:12px 10px;white-space:nowrap;"
                f"color:#FFD700;font-weight:800;font-size:0.95rem;"
                f"text-shadow:0 0 8px rgba(255,215,0,0.35);'>{val}</td>"
            )
        html.append("</tr>")

    html.append("</tbody></table></div>")
    st.markdown("".join(html), unsafe_allow_html=True)


# ──────────────────────────────────────────────
# HELPER: Year options — current year ± 2
# ──────────────────────────────────────────────
def _year_options() -> list:
    this_year = date.today().year
    return list(range(this_year - 2, this_year + 1))


# ──────────────────────────────────────────────
# HELPER: Report type → (from_date, to_date, label)
# ──────────────────────────────────────────────
def _report_range(rtype, year, month=1, half="1-15", quarter="Q1", hy="H1"):
    mname = lambda m: date(2000, m, 1).strftime("%B")
    last = lambda y, m: calendar.monthrange(y, m)[1]

    if rtype == "Half-month":
        if half == "1-15":
            return f"{year}-{month:02d}-01", f"{year}-{month:02d}-15", f"{mname(month)} {year} (1-15)"
        return (f"{year}-{month:02d}-16", f"{year}-{month:02d}-{last(year, month)}",
                f"{mname(month)} {year} (16-{last(year, month)})")
    if rtype == "Monthly":
        return f"{year}-{month:02d}-01", f"{year}-{month:02d}-{last(year, month)}", f"{mname(month)} {year}"
    if rtype == "Quarterly":
        sm = {"Q1": 1, "Q2": 4, "Q3": 7, "Q4": 10}[quarter]
        em = sm + 2
        return (f"{year}-{sm:02d}-01", f"{year}-{em:02d}-{last(year, em)}",
                f"{quarter} {year} ({mname(sm)}–{mname(em)})")
    if rtype == "Half-yearly":
        sm, em = (1, 6) if hy == "H1" else (7, 12)
        return (f"{year}-{sm:02d}-01", f"{year}-{em:02d}-{last(year, em)}",
                f"{hy} {year} ({mname(sm)}–{mname(em)})")
    return f"{year}-01-01", f"{year}-12-31", f"Year {year}"


def driver_records():
    if st.button('Home page', type='secondary', width='stretch', icon=':material/home:', shortcut='control+backspace'):
        st.session_state['login_state'] = None
        st.rerun()

    home_layout()

    if "driver_records_view" not in st.session_state:
        st.session_state["driver_records_view"] = "salary_check"

    cur = st.session_state["driver_records_view"]
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        if st.button("📊 Salary Check", type='primary' if cur == "salary_check" else 'secondary',
                     use_container_width=True, key="btn_salary_check"):
            st.session_state["driver_records_view"] = "salary_check"
            st.rerun()
    with col2:
        if st.button("💵 Add Salary", type='primary' if cur == "add_salary" else 'secondary',
                     use_container_width=True, key="btn_add_salary"):
            st.session_state["driver_records_view"] = "add_salary"
            st.rerun()
    with col3:
        if st.button("🚌 Bus Salary", type='primary' if cur == "bus_salary" else 'secondary',
                     use_container_width=True, key="btn_bus_salary"):
            st.session_state["driver_records_view"] = "bus_salary"
            st.rerun()
    with col4:
        if st.button("⚙️ Set Rate", type='primary' if cur == "set_rate" else 'secondary',
                     use_container_width=True, key="btn_set_rate"):
            st.session_state["driver_records_view"] = "set_rate"
            st.rerun()
    with col5:
        if st.button("🔍 Driver Report", type='primary' if cur == "driver_report" else 'secondary',
                     use_container_width=True, key="btn_driver_report"):
            st.session_state["driver_records_view"] = "driver_report"
            st.rerun()

    st.markdown("---")

    if cur == "salary_check":
        salary_check_view()
    elif cur == "add_salary":
        add_driver_salary_view()
    elif cur == "bus_salary":
        bus_wise_salary_view()
    elif cur == "driver_report":
        driver_report_view()
    else:
        set_driver_rate_view()

    # Footer ab fixed nahi hai, isliye table ke upar overlap nahi hoga
    st.markdown("""
    <div style='text-align:center;color:white;font-size:0.9rem;margin:48px 0 24px;'>
        <p>Created with ❤️ by Dev-developer69</p>
    </div>""", unsafe_allow_html=True)


# ---------------------------------------------
# SALARY CHECK VIEW
# ---------------------------------------------
def salary_check_view():
    st.markdown("### Salary Check 📊")

    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        year = st.selectbox(
            "Year", options=_year_options(),
            index=_year_options().index(date.today().year),
            key="sc_year",
        )
    with col1:
        month = st.selectbox(
            "Month",
            options=list(range(1, 13)),
            index=date.today().month - 1,
            format_func=lambda x: date(2000, x, 1).strftime("%B"),
            key="sc_month",
        )
    with col2:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        half = st.radio(
            "Period",
            ["1-15", "16-31"],
            index=0 if default_half == "1-15" else 1,
            horizontal=True,
            key="sc_half",
        )
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key="sc_load", type='primary', use_container_width=True):
            if half == "1-15":
                from_date = f"{year}-{month:02d}-01"
                to_date   = f"{year}-{month:02d}-15"
            else:
                last_day  = calendar.monthrange(year, month)[1]
                from_date = f"{year}-{month:02d}-16"
                to_date   = f"{year}-{month:02d}-{last_day}"

            accessible = get_accessible_vehicles()
            st.session_state["salary_check_df"] = get_salary_check(
                from_date=from_date,
                to_date=to_date,
                bus_numbers=accessible,
            )

    if "salary_check_df" in st.session_state:
        df = st.session_state["salary_check_df"]
        if not df.empty:
            total = {
                "Sr No":        "",
                "Driver Name":  "TOTAL",
                "Bus Number":   "",
                "Duties":       int(df["Duties"].sum()),
                "Salary Due":   f"{df['Salary Due'].sum():,.0f}",
                "Salary Given": f"{df['Salary Given'].sum():,.0f}",
                "Remaining":    f"{df['Remaining'].sum():,.0f}",
            }
            _render_html_table(df, total_row=total)
        else:
            st.info("No data found.")

    st.markdown("---")

    # ──────────────────────────────────────────────
    # DRIVER SALARY RECORDS
    # ──────────────────────────────────────────────
    st.markdown("### Driver Salary Records 💰")

    col_year2, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year2:
        sal_year = st.selectbox(
            "Year", options=_year_options(),
            index=_year_options().index(date.today().year),
            key="sal_year",
        )
    with col1:
        sal_month = st.selectbox(
            "Month",
            options=list(range(1, 13)),
            index=date.today().month - 1,
            format_func=lambda x: date(2000, x, 1).strftime("%B"),
            key="sal_month",
        )
    with col2:
        default_half2 = "1-15" if date.today().day <= 15 else "16-31"
        sal_half = st.radio(
            "Period",
            ["1-15", "16-31"],
            index=0 if default_half2 == "1-15" else 1,
            horizontal=True,
            key="sal_half",
        )
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key="sal_load", type='primary', use_container_width=True):
            if sal_half == "1-15":
                sal_from = f"{sal_year}-{sal_month:02d}-01"
                sal_to   = f"{sal_year}-{sal_month:02d}-15"
            else:
                last_day = calendar.monthrange(sal_year, sal_month)[1]
                sal_from = f"{sal_year}-{sal_month:02d}-16"
                sal_to   = f"{sal_year}-{sal_month:02d}-{last_day}"

            accessible = get_accessible_vehicles()

            if accessible:
                all_dfs = [get_driver_salary(bus_number=bus) for bus in accessible]
                all_dfs = [d for d in all_dfs if not d.empty]
                df_sal = pd.concat(all_dfs, ignore_index=True) if all_dfs else pd.DataFrame(
                    columns=["id", "Date", "Driver Name", "Salary", "Transaction", "Updated By"]
                )
            else:
                df_sal = get_driver_salary(bus_number="")

            if not df_sal.empty:
                df_sal["Date"] = pd.to_datetime(df_sal["Date"])
                df_sal = df_sal[
                    (df_sal["Date"] >= pd.Timestamp(sal_from)) &
                    (df_sal["Date"] <= pd.Timestamp(sal_to))
                ]
                df_sal["Date"] = df_sal["Date"].dt.strftime("%Y-%m-%d")

            st.session_state["sal_records_df"] = df_sal

    if "sal_records_df" in st.session_state:
        df = st.session_state["sal_records_df"]
        if not df.empty:
            show_df = df.drop(columns=["id", "Updated By"], errors="ignore")
            total = {
                "Date":        "",
                "Driver Name": "TOTAL",
                "Salary":      f"{df['Salary'].sum():,.0f}",
                "Transaction": "",
            }
            _render_html_table(show_df, total_row=total)
        else:
            st.info("No salary records found for this period.")


# ──────────────────────────────────────────────
# BUS-WISE SALARY VIEW (naya)
# Har bus ke drivers ko kitni salary di gayi — Cash/Online split ke saath.
# Report type: Half-month / Monthly / Quarterly / Half-yearly / Yearly
# ──────────────────────────────────────────────
def _build_bus_salary_table(paid_df, due_df):
    """Bus + Driver ke hisaab se Due, Cash, Online, Paid, Unpaid ek table me."""
    if paid_df is not None and not paid_df.empty:
        p = paid_df.assign(**{
            "Bus Number": paid_df["Bus Number"].astype(str),
            "Driver Name": paid_df["Driver Name"].astype(str).str.strip(),
            "Txn": paid_df["Transaction"].astype(str).str.lower(),
        })
        p = (p.pivot_table(index=["Bus Number", "Driver Name"], columns="Txn",
                           values="Salary", aggfunc="sum", fill_value=0)
               .reindex(columns=["cash", "online"], fill_value=0)
               .reset_index()
               .rename(columns={"cash": "Cash", "online": "Online"}))
    else:
        p = pd.DataFrame(columns=["Bus Number", "Driver Name", "Cash", "Online"])

    if due_df is not None and not due_df.empty:
        d = (due_df.assign(**{
                "Bus Number": due_df["Bus Number"].astype(str),
                "Driver Name": due_df["Driver Name"].astype(str).str.strip(),
            })
            .groupby(["Bus Number", "Driver Name"], as_index=False)
            .agg(Duties=("Duties", "sum"), Due=("Salary Due", "sum")))
    else:
        d = pd.DataFrame(columns=["Bus Number", "Driver Name", "Duties", "Due"])

    m = p.merge(d, on=["Bus Number", "Driver Name"], how="outer")
    for c in ["Cash", "Online", "Duties", "Due"]:
        m[c] = pd.to_numeric(m[c], errors="coerce").fillna(0)
    m["Paid"] = m["Cash"] + m["Online"]
    m["Unpaid"] = m["Due"] - m["Paid"]
    return m


def bus_wise_salary_view():
    st.markdown("### Bus-wise Salary — Paid / Unpaid 🚌")

    c_type, c_year, c_a, c_b, c_btn = st.columns([2, 1, 2, 2, 1])
    with c_type:
        rtype = st.selectbox("Report type", REPORT_TYPES, key="bw_rtype")
    with c_year:
        year = st.selectbox(
            "Year", _year_options(),
            index=_year_options().index(date.today().year), key="bw_year",
        )

    month, half, quarter, hy = date.today().month, "1-15", "Q1", "H1"
    with c_a:
        if rtype in ("Half-month", "Monthly"):
            month = st.selectbox(
                "Month", list(range(1, 13)), index=date.today().month - 1,
                format_func=lambda x: date(2000, x, 1).strftime("%B"), key="bw_month",
            )
        elif rtype == "Quarterly":
            quarter = st.selectbox(
                "Quarter", ["Q1", "Q2", "Q3", "Q4"],
                index=(date.today().month - 1) // 3, key="bw_quarter",
            )
        elif rtype == "Half-yearly":
            hy = st.selectbox(
                "Half", ["H1", "H2"], index=0 if date.today().month <= 6 else 1,
                format_func=lambda x: "H1 (Jan–Jun)" if x == "H1" else "H2 (Jul–Dec)",
                key="bw_hy",
            )
    with c_b:
        if rtype == "Half-month":
            half = st.radio(
                "Period", ["1-15", "16-31"],
                index=0 if date.today().day <= 15 else 1,
                horizontal=True, key="bw_half",
            )
    with c_btn:
        st.markdown("<br>", unsafe_allow_html=True)
        refresh = st.button("🔄 Refresh", key="bw_load", type="primary", use_container_width=True)

    from_date, to_date, label = _report_range(rtype, year, month, half, quarter, hy)
    st.caption(f"📅 {label} · {from_date} → {to_date}")

    only_unpaid = st.checkbox("⏳ Sirf unpaid wale drivers/buses dikhao", key="bw_only_unpaid")

    accessible = get_accessible_vehicles()
    if not accessible:
        st.info("Koi accessible vehicle nahi mila.")
        return

    # Auto-fetch: Refresh dabane par ya selection badalne par
    fetch_key = (rtype, year, month, half, quarter, hy, tuple(accessible))
    if refresh or st.session_state.get("bw_key") != fetch_key:
        frames = []
        for bus in accessible:
            d = get_driver_salary(bus_number=bus)
            if not d.empty:
                d = d.copy()
                d["Bus Number"] = str(bus)
                frames.append(d)
        paid_df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

        if not paid_df.empty:
            paid_df["Date"] = pd.to_datetime(paid_df["Date"])
            paid_df = paid_df[
                (paid_df["Date"] >= pd.Timestamp(from_date)) &
                (paid_df["Date"] <= pd.Timestamp(to_date))
            ]
            paid_df["Salary"] = pd.to_numeric(paid_df["Salary"], errors="coerce").fillna(0)

        try:
            due_df = get_salary_check(from_date=from_date, to_date=to_date, bus_numbers=accessible)
        except Exception:
            due_df = pd.DataFrame()

        st.session_state["bw_paid"] = paid_df
        st.session_state["bw_due_df"] = due_df
        st.session_state["bw_key"] = fetch_key

    table = _build_bus_salary_table(
        st.session_state.get("bw_paid"), st.session_state.get("bw_due_df")
    )
    if table.empty:
        st.info("Is period me koi salary ya payment nahi mili.")
        return

    # ── Summary metrics ──
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Total Due", f"₹{table['Due'].sum():,.0f}")
    m2.metric("✅ Paid", f"₹{table['Paid'].sum():,.0f}")
    m3.metric("⏳ Unpaid", f"₹{table['Unpaid'].sum():,.0f}")
    m4.metric("Vehicles", table["Bus Number"].nunique())
    m5.metric("Drivers", table["Driver Name"].nunique())

    if only_unpaid:
        table = table[table["Unpaid"] > 0]
        if table.empty:
            st.success("🎉 Sabka salary clear hai, koi unpaid nahi.")
            return

    # ── Per-bus expander cards ──
    for bus, g in table.groupby("Bus Number"):
        due, paid, unpaid = g["Due"].sum(), g["Paid"].sum(), g["Unpaid"].sum()
        icon = "✅" if unpaid <= 0 else "⏳"
        header = (f"{icon} Bus {bus}  ·  Due ₹{due:,.0f}  ·  Paid ₹{paid:,.0f}  ·  "
                  f"Unpaid ₹{unpaid:,.0f}")
        with st.expander(header, expanded=bool(unpaid > 0 and only_unpaid)):
            g = g.sort_values("Unpaid", ascending=False)
            show = pd.DataFrame({
                "Driver Name": g["Driver Name"].values,
                "Duties":      g["Duties"].map("{:,.0f}".format).values,
                "Due":         g["Due"].map("{:,.0f}".format).values,
                "Cash":        g["Cash"].map("{:,.0f}".format).values,
                "Online":      g["Online"].map("{:,.0f}".format).values,
                "Paid":        g["Paid"].map("{:,.0f}".format).values,
                "Unpaid": [
                    f"<span style='color:{'#FF6B6B' if u > 0 else '#5CE08A'};font-weight:700;'>{u:,.0f}</span>"
                    for u in g["Unpaid"]
                ],
            })
            _render_html_table(show, total_row={
                "Driver Name": "TOTAL",
                "Duties": f"{g['Duties'].sum():,.0f}",
                "Due":    f"{due:,.0f}",
                "Cash":   f"{g['Cash'].sum():,.0f}",
                "Online": f"{g['Online'].sum():,.0f}",
                "Paid":   f"{paid:,.0f}",
                "Unpaid": f"{unpaid:,.0f}",
            })

# ──────────────────────────────────────────────
# SET DRIVER SALARY RATE
# ──────────────────────────────────────────────
def set_driver_rate_view():
    st.markdown("### Set Driver Salary Rate ⚙️")

    accessible = get_accessible_vehicles()
    if not accessible:
        st.info("Koi accessible vehicle nahi mila.")
        return

    same_for_all = st.checkbox(
        "🚌 Sabhi vehicles ke liye same rate (Bus Number select nahi karna)",
        key="rate_same_all",
    )

    if same_for_all:
        bus_number = "ALL"
        drivers = get_drivers_for_buses(accessible)
    else:
        bus_number = st.selectbox("Bus Number", options=accessible, key="rate_bus")
        drivers = get_drivers_for_buses([bus_number])

    if not drivers:
        st.info("Koi driver nahi mila.")
        return

    driver_name = st.selectbox("Driver Name", options=drivers, key="rate_driver")

    current_rate = get_driver_rate(bus_number, driver_name)
    if same_for_all:
        st.caption(f"Current Rate (sabhi vehicles): ₹{current_rate:,.2f} / duty")
    else:
        st.caption(f"Current Rate: ₹{current_rate:,.2f} / duty")
        st.caption(
            "ℹ️ Agar is driver ki is bus ke liye koi specific rate set nahi hai, "
            "to 'Sabhi vehicles' wali rate (agar set ki hui ho) fallback ke taur "
            "par use hogi."
        )

    new_rate = st.number_input(
        "Rate (per duty)",
        min_value=0.0,
        value=float(current_rate),
        step=50.0,
        key="rate_input",
    )

    if st.button("💾 Save Rate", type='primary', key="save_rate_btn"):
        user = st.session_state.get("user")
        updated_by = user.email if user else "unknown"
        save_driver_rate(bus_number, driver_name, new_rate, updated_by)
        if same_for_all:
            st.success(f"{driver_name} ka rate ₹{new_rate:,.2f} SABHI vehicles ke liye set ho gaya.")
        else:
            st.success(f"{driver_name} ka rate ₹{new_rate:,.2f} bus {bus_number} ke liye set ho gaya.")
        st.rerun()


# ──────────────────────────────────────────────
# ADD DRIVER SALARY (payment entry)
# ──────────────────────────────────────────────
def add_driver_salary_view():
    st.markdown("### Add Driver Salary 💵")

    accessible = get_accessible_vehicles()
    if not accessible:
        st.info("Koi accessible vehicle nahi mila.")
        return

    bus_number = st.selectbox("Bus Number", options=accessible, key="add_sal_bus")
    drivers = get_drivers_for_buses([bus_number])

    if not drivers:
        st.info(f"Bus {bus_number} ke liye koi driver nahi mila.")
        return

    with st.form("add_salary_form", clear_on_submit=True):
        driver_name = st.selectbox("Driver Name", options=drivers, key="add_sal_driver")

        col1, col2 = st.columns(2)
        with col1:
            sal_date = st.date_input("Date", value=date.today(), key="add_sal_date")
        with col2:
            amount = st.number_input("Amount", min_value=0.0, step=100.0, key="add_sal_amount")

        transaction = st.radio("Transaction Type", ["Cash", "Online"], horizontal=True, key="add_sal_txn")

        submitted = st.form_submit_button("💾 Save Payment", type='primary', use_container_width=True)
        if submitted:
            if amount <= 0:
                st.error("Amount 0 se zyada hona chahiye.")
            else:
                df = pd.DataFrame([{
                    "Driver Name": driver_name,
                    "Date": str(sal_date),
                    "Salary": amount,
                    "Transaction": transaction.lower(),
                }])
                save_driver_salary(df, bus_number=bus_number)
                st.success(f"₹{amount:,.2f} {driver_name} ko diya gaya — record ho gaya.")
                st.rerun()


# ──────────────────────────────────────────────
# DRIVER REPORT (search + full A-Z monthly detail)
# ──────────────────────────────────────────────
def driver_report_view():
    st.markdown("### 🔍 Driver Report")

    accessible   = get_accessible_vehicles()
    all_drivers  = get_drivers_for_buses(accessible)
    if not all_drivers:
        st.info("Koi driver nahi mila.")
        return

    driver_name = st.selectbox(
        "Driver chuno (type karke search bhi kar sakte ho)",
        options=all_drivers, key="dr_search_driver",
    )

    c_type, c_year, c_a, c_b, c_btn = st.columns([2, 1, 2, 2, 1])
    with c_type:
        dr_rtype = st.selectbox("Report type", REPORT_TYPES, index=1, key="dr_rtype")
    with c_year:
        dr_year = st.selectbox(
            "Year", options=_year_options(),
            index=_year_options().index(date.today().year), key="dr_year",
        )

    dr_month, dr_half, dr_quarter, dr_hy = date.today().month, "1-15", "Q1", "H1"
    with c_a:
        if dr_rtype in ("Half-month", "Monthly"):
            dr_month = st.selectbox(
                "Month", options=list(range(1, 13)), index=date.today().month - 1,
                format_func=lambda x: date(2000, x, 1).strftime("%B"), key="dr_month",
            )
        elif dr_rtype == "Quarterly":
            dr_quarter = st.selectbox(
                "Quarter", ["Q1", "Q2", "Q3", "Q4"],
                index=(date.today().month - 1) // 3, key="dr_quarter",
            )
        elif dr_rtype == "Half-yearly":
            dr_hy = st.selectbox(
                "Half", ["H1", "H2"], index=0 if date.today().month <= 6 else 1,
                format_func=lambda x: "H1 (Jan–Jun)" if x == "H1" else "H2 (Jul–Dec)",
                key="dr_hy",
            )
    with c_b:
        if dr_rtype == "Half-month":
            dr_half = st.radio(
                "Period", ["1-15", "16-31"],
                index=0 if date.today().day <= 15 else 1,
                horizontal=True, key="dr_half",
            )
    with c_btn:
        st.markdown("<br>", unsafe_allow_html=True)
        load = st.button("🔄 Load Report", key="dr_load", type='primary', use_container_width=True)

    from_date, to_date, label = _report_range(dr_rtype, dr_year, dr_month, dr_half, dr_quarter, dr_hy)
    st.caption(f"📅 {label} · {from_date} → {to_date}")

    report_key = f"dr_report_{driver_name}_{from_date}_{to_date}"
    if load or report_key not in st.session_state:
        st.session_state[report_key] = get_driver_report(driver_name, from_date, to_date)
    report = st.session_state[report_key]

    st.markdown("---")

    # ── License info (editable) ──
    st.markdown("#### 🪪 License Info")
    lic = get_driver_license(driver_name)
    lc1, lc2, lc3 = st.columns(3)
    with lc1:
        lic_num = st.text_input("License Number", value=lic["license_number"], key="dr_lic_num")
    with lc2:
        lic_val_default = pd.to_datetime(lic["license_validity"]).date() if lic["license_validity"] else date.today()
        lic_validity = st.date_input("License Validity", value=lic_val_default, key="dr_lic_val")
    with lc3:
        phone = st.text_input("Phone (optional)", value=lic.get("phone", ""), key="dr_lic_phone")
    if st.button("💾 Save License Info", key="dr_save_lic"):
        save_driver_license(driver_name, lic_num, lic_validity, phone)
        st.success("✅ License info saved!")
        st.rerun()

    if lic["license_validity"]:
        val_date  = pd.to_datetime(lic["license_validity"]).date()
        days_left = (val_date - date.today()).days
        if days_left < 0:
            st.error(f"⚠️ License EXPIRED {abs(days_left)} din pehle ({val_date})")
        elif days_left <= 30:
            st.warning(f"⚠️ License {days_left} din me expire ho rahi hai ({val_date})")
        else:
            st.success(f"✅ License valid hai ({val_date} tak)")

    st.markdown("---")

    # ── Summary cards ──
    st.markdown(f"#### 📊 {driver_name} — {dr_rtype} Summary · {label}")
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("🚌 Vehicles Chalayi", len(report["buses"]))
    s2.metric("📅 Total Duties", report["total_duties"])
    s3.metric("🛣️ Total Actual KM", f"{report['total_actual_km']:,.0f}")
    s4.metric("⛽ Avg Mileage", f"{report['avg_mileage']:.2f} km/L")

    s5, s6, s7 = st.columns(3)
    s5.metric("💰 Salary Due", f"₹{report['salary_due']:,.0f}")
    s6.metric("✅ Salary Given", f"₹{report['salary_given']:,.0f}")
    s7.metric("⏳ Remaining", f"₹{report['remaining']:,.0f}")

    # ── Vehicles chalayi breakdown ──
    st.markdown("#### 🚌 Vehicle-wise Duties")
    if report["duties_by_bus"]:
        veh_df = pd.DataFrame([
            {"Bus Number": bus, "Duties": duties}
            for bus, duties in report["duties_by_bus"].items()
        ])
        _render_html_table(veh_df)
    else:
        st.info("Is period me koi duty nahi mili.")

    # ── Daily log (a-z detail) ──
    st.markdown("#### 📋 Daily Log (A-Z Details)")
    if not report["daily_log"].empty:
        _render_html_table(report["daily_log"])
    else:
        st.info("Koi record nahi mila.")

    st.markdown("---")

    # ── Rename/merge driver (typo-fix tool) ──
    with st.expander("✏️ Is driver ka naam sahi karo (typo/duplicate merge)"):
        st.caption(
            "Agar isi driver ki koi aur galat-naam wali entry hai (jaise 'Ashok' "
            "vs 'Ashok (sahawar)'), to yahan naya sahi naam daal ke saari tables "
            "(Vehicle Records, Salary, Rate, License) me ek saath update kar do."
        )
        new_name = st.text_input("Naya sahi naam", value=driver_name, key="dr_rename_new")
        if st.button("🔀 Rename/Merge karo", key="dr_rename_btn"):
            if new_name.strip() and new_name.strip().lower() != driver_name.strip().lower():
                counts = rename_driver(driver_name, new_name)
                st.success(
                    f"✅ '{driver_name}' → '{new_name}' rename ho gaya — "
                    f"Vehicle Records: {counts['vehicle_records']}, "
                    f"Salary: {counts['driver_salary']}, "
                    f"Rate: {counts['driver_salary_rates']}, "
                    f"License: {counts['drivers']}"
                )
                st.session_state.pop(report_key, None)
                st.rerun()
            else:
                st.warning("⚠️ Naya naam khaali ya same nahi hona chahiye.")


