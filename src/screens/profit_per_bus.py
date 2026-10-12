"""
Profit per Bus — kis bus mein paisa banta hai aur kyu nahi.
Profit = Payment − Fuel − Expenses − Driver Salary (due)
Payment = bus ke saved Payment Config (Standard / IPKM Slab) se, is period ke Income + Actual KM par,
          tax aur final fixed deduction ke baad — bilkul vehicle page ke "Payment Summary" jaisa.
Rakho: src/screens/profit_per_bus.py
"""
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.db import compute_role_duty_credits, get_vehicle_payment_config
from src.screens.analytics_common import (
    load_records, load_splits, load_rates, rate_for, fetch_rows,
)
from src.ui.bento_ui import bento_layout, title_tile, is_light
from src.ui.excel_format import year_selectbox, _get_date_range, _render_html_table

# fuel fuel_fills se already aa raha hai, isliye vehicle_expenses ki ye categories skip (double count na ho)
_FUEL_CATS = {"fuel", "diesel", "cng"}

PERIOD_TAX = 11700  # ✅ har period (1-15 / 16-31) ke liye ek baar fixed — Payment Summary jaisa


# ══════════════════════════════════════════════
# CALCULATION
# ══════════════════════════════════════════════
def _final_payment(cfg: dict, income: float, km: float) -> float:
    """Payment Summary wala formula: method ke hisaab se raw payment, phir 1%/2% tax aur final fixed deduction minus."""
    if km <= 0 and income <= 0:
        return 0.0  # is period me bus chali hi nahi / data nahi — tax/deduction mat lagao
    if cfg["method"] == "standard":
        raw = income - km * cfg["rate"] - PERIOD_TAX
        tax_pct = 0.01
    else:
        ipkm = round((income - PERIOD_TAX) / km, 2) if km > 0 else 0  # statement IPKM 2 decimal tak round karta hai
        if ipkm < cfg["ipkm_threshold"]:
            raw = (ipkm - cfg["ipkm_deduction"]) * km
        else:
            raw = (cfg["ipkm_threshold"] - cfg["ipkm_deduction"]) * km
        tax_pct = 0.02
    return raw - raw * tax_pct - cfg["final_deduction"]


@st.cache_data(ttl=300, show_spinner="Profit calculate ho raha hai...")
def _pnl(buses: tuple, d1: str, d2: str):
    df = load_records(buses, d1, d2)
    if df.empty:
        return pd.DataFrame(), pd.DataFrame()
    ok = df[(df["Status"] != "On Leave") & (~df["Pending"])].copy()
    ok["Income"] = ok["Income"].fillna(0)
    km = ok.groupby("Bus")["Actual"].sum()
    income = ok.groupby("Bus")["Income"].sum()

    # ── Payment (har bus ke apne Payment Config se) ──
    payment = {b: _final_payment(get_vehicle_payment_config(b), float(income.get(b, 0.0)), float(km.get(b, 0.0)))
               for b in buses}

    # ── Fuel ──
    fuel = pd.Series(dtype=float)
    fr = fetch_rows("fuel_fills", "*", buses, d1, d2)
    if fr:
        f = pd.DataFrame(fr)
        for c in ("amount", "quantity", "rate"):
            f[c] = pd.to_numeric(f[c], errors="coerce") if c in f else float("nan")
        f["v"] = f["amount"].fillna(f["quantity"] * f["rate"]).fillna(0)
        fuel = f.groupby("bus_number")["v"].sum()

    # ── Expenses ──
    exp = pd.Series(dtype=float)
    cats = pd.DataFrame(columns=["Bus", "Category", "Amount"])
    er = fetch_rows("vehicle_expenses", "bus_number,date,category,amount", buses, d1, d2)
    if er:
        e = pd.DataFrame(er)
        e["date"] = e["date"].astype(str).str[:10]
        e = e[(e["date"] >= d1) & (e["date"] <= d2)]
        e = e[~e["category"].astype(str).str.strip().str.lower().isin(_FUEL_CATS)].copy()
        e["amount"] = pd.to_numeric(e["amount"], errors="coerce").fillna(0)
        exp = e.groupby("bus_number")["amount"].sum()
        cats = (e.groupby(["bus_number", "category"])["amount"].sum().reset_index()
                .rename(columns={"bus_number": "Bus", "category": "Category", "amount": "Amount"}))

    # ── Driver salary (due) ──
    splits, rates = load_splits(buses, d1, d2), load_rates()
    sal = {}
    for b, g in ok.groupby("Bus"):
        vr = g[["Date", "Status", "Driver"]].rename(columns={"Driver": "Driver Name"})
        sp = splits[splits["Bus"] == b] if not splits.empty else splits
        credits = compute_role_duty_credits(vr, sp, "driver")
        sal[b] = float(sum(c * rate_for(rates, b, n) for n, c in credits.items()))

    out = pd.DataFrame({"Bus": list(buses)})
    out["KM"] = out["Bus"].map(km).fillna(0.0)
    out["Income"] = out["Bus"].map(income).fillna(0.0)      # gross income — sirf Payment nikalne ke liye
    out["Payment"] = out["Bus"].map(payment).fillna(0.0)
    out["Fuel"] = out["Bus"].map(fuel).fillna(0.0)
    out["Expenses"] = out["Bus"].map(exp).fillna(0.0)
    out["Salary"] = out["Bus"].map(sal).fillna(0.0)
    out["Profit"] = out["Payment"] - out["Fuel"] - out["Expenses"] - out["Salary"]
    return out, cats


def _why(r, fl) -> str:
    if r["KM"] <= 0:
        return "KM data nahi"
    if r["Profit/KM"] >= fl["profit"]:
        return "✅ Fleet average se behtar"
    comp = {
        "Payment/KM kam": r["Payment/KM"] - fl["pay"],
        "Fuel/KM zyada": -(r["Fuel/KM"] - fl["fuel"]),
        "Expense/KM zyada": -(r["Exp/KM"] - fl["exp"]),
        "Salary/KM zyada": -(r["Salary/KM"] - fl["sal"]),
    }
    k = min(comp, key=comp.get)
    return f"{k} (₹{abs(comp[k]):.1f}/KM)" if comp[k] < 0 else "Mixed"


# ══════════════════════════════════════════════
# UI HELPERS (bento theme, dark/light toggle ke saath)
# ══════════════════════════════════════════════
def _c(dark: str, light: str) -> str:
    return light if is_light() else dark


def _rgb(h: str) -> str:
    h = h.lstrip("#")
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"


def _kpi(col, title: str, value: str, sub: str, dark_c: str, light_c: str):
    acc = _c(dark_c, light_c)
    col.markdown(
        f"<div class='sp-card' style='--tint:{_rgb(acc)};--a1:.26;--a2:.05;text-align:left;"
        f"border-color:{acc}73 !important;'>"
        f"<div style='font-size:.72rem;letter-spacing:.08em;opacity:.7;'>{title.upper()}</div>"
        f"<div style='font-size:1.6rem;font-weight:600;color:{acc};margin:2px 0;'>{value}</div>"
        f"<div style='font-size:.8rem;opacity:.8;'>{sub}</div></div>",
        unsafe_allow_html=True,
    )


def _signed(text: str, v: float) -> str:
    color = _c("#34D399", "#16A34A") if v >= 0 else _c("#F87171", "#DC2626")
    return f"<span style='color:{color};font-weight:600;'>{text}</span>"


def _plot(fig, key: str, height: int = 360):
    grid = "rgba(30,40,80,0.10)" if is_light() else "rgba(255,255,255,0.08)"
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=height,
        font=dict(color=_c("#EBEEF8", "#1B2030"), size=12),
        margin=dict(t=24, b=10, l=10, r=10),
        legend=dict(orientation="h", y=-0.18, x=0.5, xanchor="center", bgcolor="rgba(0,0,0,0)"),
        xaxis=dict(type="category", gridcolor=grid),
        yaxis=dict(gridcolor=grid, zerolinecolor=grid, tickformat=",.0f"),
    )
    st.plotly_chart(fig, width='stretch', key=key, config={"displayModeBar": False, "responsive": True})


def _page_header():
    c_title, c_home, c_back = st.columns([6, 3, 3], vertical_alignment="center")
    with c_title:
        title_tile("Analytics", "💰 Profit per Bus")
    with c_home:
        if st.button('Home', key='nav_home', type='secondary', width='stretch',
                     icon=':material/home:', shortcut='control+backspace'):
            st.session_state['login_state'] = None
            st.rerun()
    with c_back:
        if st.button('Back', key='nav_back', type='primary', width='stretch',
                     icon=':material/arrow_back:', shortcut='control+enter'):
            st.session_state['login_state'] = 'analytics'
            st.rerun()
    st.caption("Kis bus mein paisa bana, kis mein nahi — aur kyu")


def _period_filter(key: str = "pf"):
    """Year · Month · Period (1-15 / 16-31) — baaki pages jaisa. Returns (d1, d2, label)."""
    c1, c2, c3, c4 = st.columns([1, 2, 2, 1])
    with c1:
        year = year_selectbox(key=f"{key}_year")
    with c2:
        month = st.selectbox("Month", options=list(range(1, 13)), index=date.today().month - 1,
                             format_func=lambda x: date(2000, x, 1).strftime("%B"), key=f"{key}_month")
    with c3:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        period = st.radio("Period", ["1-15", "16-31"], index=0 if default_half == "1-15" else 1,
                          horizontal=True, key=f"{key}_period")
    with c4:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key=f"{key}_refresh", width='stretch'):
            st.cache_data.clear()
            st.rerun()
    start, end = _get_date_range(year, month, period)
    return str(start.date()), str(end.date()), f"{date(2000, month, 1).strftime('%B')} {year} ({period})"


# ══════════════════════════════════════════════
# PAGE
# ══════════════════════════════════════════════
def render():
    bento_layout()
    _page_header()
    d1, d2, label = _period_filter("pf")
    buses = sorted(get_accessible_vehicles() or [])   # ✅ Buses selector hata diya — saari accessible buses
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return
    st.caption(f"📅 {label}")

    pnl, cats = _pnl(tuple(buses), d1, d2)
    if pnl.empty or pnl["KM"].sum() <= 0:
        st.info("Is period mein data nahi hai.")
        return

    tot = pnl[["KM", "Payment", "Fuel", "Expenses", "Salary", "Profit"]].sum()
    cost = tot["Fuel"] + tot["Expenses"] + tot["Salary"]
    margin = tot["Profit"] / tot["Payment"] * 100 if tot["Payment"] > 0 else 0

    k1, k2, k3, k4 = st.columns(4)
    _kpi(k1, "Payment", f"₹{tot['Payment']:,.0f}", f"{tot['KM']:,.0f} KM chala", "#7B8CFF", "#4f46e5")
    _kpi(k2, "Total Cost", f"₹{cost:,.0f}",
         f"Fuel ₹{tot['Fuel']:,.0f} · Exp ₹{tot['Expenses']:,.0f} · Sal ₹{tot['Salary']:,.0f}", "#FFB347", "#d97706")
    _kpi(k3, "Profit", f"₹{tot['Profit']:,.0f}", f"Margin {margin:.1f}%",
         *(("#34D399", "#16A34A") if tot["Profit"] >= 0 else ("#F87171", "#DC2626")))
    _kpi(k4, "Profit / KM", f"₹{tot['Profit'] / tot['KM']:.1f}", f"Payment/KM ₹{tot['Payment'] / tot['KM']:.1f}",
         "#38BDF8", "#0891b2")

    for c, name in [("Payment", "Payment/KM"), ("Fuel", "Fuel/KM"), ("Expenses", "Exp/KM"),
                    ("Salary", "Salary/KM"), ("Profit", "Profit/KM")]:
        pnl[name] = (pnl[c] / pnl["KM"].where(pnl["KM"] > 0)).fillna(0)
    pnl["Margin %"] = (pnl["Profit"] / pnl["Payment"].where(pnl["Payment"] > 0) * 100).fillna(0)
    fl = {"pay": tot["Payment"] / tot["KM"], "fuel": tot["Fuel"] / tot["KM"], "exp": tot["Expenses"] / tot["KM"],
          "sal": tot["Salary"] / tot["KM"], "profit": tot["Profit"] / tot["KM"]}
    pnl["Kyu?"] = pnl.apply(lambda r: _why(r, fl), axis=1)
    pnl = pnl.sort_values("Profit/KM", ascending=False)

    # ── Bus-wise profit ──
    st.markdown("### Bus-wise Profit")
    good, bad = _c("#34D399", "#16A34A"), _c("#F87171", "#DC2626")
    fig = go.Figure(go.Bar(
        x=pnl["Bus"], y=pnl["Profit"], marker_color=[good if v >= 0 else bad for v in pnl["Profit"]],
        text=pnl["Profit"], texttemplate="₹%{text:,.0f}", textposition="outside", cliponaxis=False,
    ))
    fig.update_layout(showlegend=False)
    _plot(fig, "pf_chart_profit")

    money = lambda v: f"₹{v:,.0f}"
    disp = pd.DataFrame({
        "Bus": pnl["Bus"],
        "KM": pnl["KM"].map(lambda v: f"{v:,.0f}"),
        "Payment": pnl["Payment"].map(money),
        "Fuel": pnl["Fuel"].map(money),
        "Expenses": pnl["Expenses"].map(money),
        "Salary": pnl["Salary"].map(money),
        "Profit": [_signed(money(v), v) for v in pnl["Profit"]],
        "Profit/KM": [_signed(f"₹{v:.1f}", v) for v in pnl["Profit/KM"]],
        "Margin %": pnl["Margin %"].map(lambda v: f"{v:.1f}%"),
        "Kyu?": pnl["Kyu?"],
    })
    total_row = {"Bus": "TOTAL", "KM": f"{tot['KM']:,.0f}", "Payment": money(tot["Payment"]), "Fuel": money(tot["Fuel"]),
                 "Expenses": money(tot["Expenses"]), "Salary": money(tot["Salary"]), "Profit": money(tot["Profit"]),
                 "Profit/KM": f"₹{tot['Profit'] / tot['KM']:.1f}", "Margin %": f"{margin:.1f}%", "Kyu?": ""}
    _render_html_table(disp, total_row=total_row)

    # ── Payment kahan gayi ──
    st.markdown("### Payment kahan gayi? (cost breakup)")
    fig = go.Figure()
    for col_name, color in [("Fuel", "#FFB347"), ("Expenses", "#F472B6"), ("Salary", "#A78BFA"), ("Profit", good)]:
        fig.add_trace(go.Bar(name=col_name, x=pnl["Bus"], y=pnl[col_name], marker_color=color))
    fig.update_layout(barmode="stack")
    _plot(fig, "pf_chart_breakup")

    # ── Per-KM comparison ──
    st.markdown("### Per-KM comparison (fleet average ke saath)")
    cmp_cols = ["Payment/KM", "Fuel/KM", "Exp/KM", "Salary/KM", "Profit/KM"]
    cmp_df = pnl[["Bus"] + cmp_cols].copy()
    for c in cmp_cols:
        cmp_df[c] = cmp_df[c].map(lambda v: f"₹{v:.2f}")
    avg_row = {"Bus": "FLEET AVG", **{c: f"₹{v:.2f}" for c, v in zip(
        cmp_cols, [fl["pay"], fl["fuel"], fl["exp"], fl["sal"], fl["profit"]])}}
    _render_html_table(cmp_df, total_row=avg_row)

    # ── Expense categories ──
    if not cats.empty:
        st.markdown("### Expense categories")
        piv = cats.pivot_table(index="Category", columns="Bus", values="Amount", aggfunc="sum",
                               fill_value=0, margins=True, margins_name="Total").round(0)
        body = piv.drop(index="Total").reset_index()
        total_cat = {"Category": "TOTAL", **{c: f"{piv.loc['Total', c]:,.0f}" for c in piv.columns}}
        for c in piv.columns:
            body[c] = body[c].map(lambda v: f"{v:,.0f}")
        body.columns.name = None
        _render_html_table(body, total_row=total_cat)

    zero_fuel = pnl[(pnl["Fuel"] == 0) & (pnl["KM"] > 0)]["Bus"].tolist()
    st.caption("Payment = har bus ke saved Payment Config (Standard / IPKM Slab) se, is period ke Income aur KM par, "
               "tax aur final fixed deduction ke baad (Payment Summary jaisa). "
               "Salary = duties × driver ka rate (due), jo diya gaya wo nahi. Fuel = fuel_fills ka total. "
               "Maintenance kharcha vehicle_expenses se aata hai (fuel/diesel/cng category yahan se skip, double count na ho).")
    if zero_fuel:
        st.warning(f"In buses ka fuel ₹0 hai (fuel_fills nahi bhare), isliye profit zyada dikh sakta hai: {', '.join(zero_fuel)}")
