"""
Profit per Bus — kis bus mein paisa banta hai aur kyu nahi.
Profit = Payment − Fuel − Expenses − Driver Salary (due)
Payment = bus ke saved Payment Config (Standard / IPKM Slab) se, is period ke Income + Actual KM par,
          tax aur final fixed deduction ke baad — bilkul vehicle page ke "Payment Summary" jaisa.

Recurring expenses (installment / insurance jaise): jis period me payment hui, poora kharcha usi period me
nahi girta — wo us ke coverage ke saare periods (1-15 / 16-31 halves) me barabar baant diya jaata hai:
    Monthly    -> us calendar month ke 2 periods     (installment)
    Quarterly  -> 6 periods, Half-yearly -> 12 periods
    Yearly     -> 24 periods                         (insurance)
Rules (kaunsi category kitni baar lagti hai) ab Expenses page (expense.py) me set hote hain.
Default: category me installment/emi/loan/kist ho to Monthly, insurance/bima ho to Yearly.
Table: expense_recurrence (category, frequency, updated_by, updated_at)

Dusre pages (expense.py, bus report) bhi yahin ke helpers use kar sakte hain:
    _load_rules(), _split_expenses(), _rule_for(), _FREQ_UI, _UI_TO_FREQ

Rakho: src/screens/profit_per_bus.py
"""
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.database.auth import get_accessible_vehicles
from src.database.config import supabase
from src.database.db import compute_role_duty_credits, get_vehicle_payment_config
from src.screens.analytics_common import (
    load_records, load_splits, load_rates, rate_for, fetch_rows, fetch_all,
)
from src.ui.analytics_ui import (
    page_header, period_filter, kpi_row, plot, table, money, signed, good, warn,
)

# fuel fuel_fills se already aa raha hai, isliye vehicle_expenses ki ye categories skip (double count na ho)
_FUEL_CATS = {"fuel", "diesel", "cng"}

PERIOD_TAX = 11700  # ✅ har period (1-15 / 16-31) ke liye ek baar fixed — Payment Summary jaisa

# ══════════════════════════════════════════════
# RECURRING EXPENSES (installment / insurance jaise)
# ══════════════════════════════════════════════
_FREQ_PERIODS = {"monthly": 2, "quarterly": 6, "halfyearly": 12, "yearly": 24}   # kitne periods me baantna hai
_FREQ_UI = {
    "normal": "Normal (sirf us period ka)",
    "monthly": "Monthly (mahine ki ek)",
    "quarterly": "Quarterly (3 mahine)",
    "halfyearly": "Half-yearly (6 mahine)",
    "yearly": "Yearly (saal ki ek)",
}
_UI_TO_FREQ = {v: k for k, v in _FREQ_UI.items()}
_RE_MONTHLY = re.compile(r"\b(installment|instalment|emi|loan|kist|kisht)\b")
_RE_YEARLY = re.compile(r"\b(insurance|bima)\b")
_ALLOC_COLS = ["Bus", "Category", "Frequency", "Paid on", "Amount", "Covers", "Share"]


def _default_rule(cat_key: str) -> str:
    if _RE_MONTHLY.search(cat_key):
        return "monthly"
    if _RE_YEARLY.search(cat_key):
        return "yearly"
    return "normal"


def _rule_for(cat_key: str, rules: dict) -> str:
    return rules.get(cat_key) or _default_rule(cat_key)


def _period_idx(ts: pd.Timestamp) -> int:
    """Har half-month (1-15 / 16-31) ka ek serial number."""
    return ts.year * 24 + (ts.month - 1) * 2 + (0 if ts.day <= 15 else 1)


def _idx_label(idx: int) -> str:
    year, rem = divmod(idx, 24)
    month, half = divmod(rem, 2)
    return f"{pd.Timestamp(2000, month + 1, 1).strftime('%b')} {year} ({'1-15' if half == 0 else '16-31'})"


def _split_expenses(e: pd.DataFrame, rules: dict, p_start: pd.Timestamp, p_end: pd.Timestamp):
    """Is period (p_start..p_end) ka expense: normal wale us period ke andar ki date se,
    recurring wale apne coverage ke barabar hisse se.
    Input e columns: bus_number, date (Timestamp), category, amount.
    Returns (contributions_df, allocation_details_df)."""
    idx_p = _period_idx(p_start)
    contrib, details = [], []
    for r in e.itertuples(index=False):
        name = str(r.category).strip()
        freq = _rule_for(name.lower(), rules)
        if freq == "normal":
            if p_start <= r.date <= p_end:
                contrib.append((r.bus_number, name, r.amount, False))
            continue
        n = _FREQ_PERIODS[freq]
        # monthly: us calendar month ke pehle half se; baaki: payment wale half se
        s_idx = (r.date.year * 24 + (r.date.month - 1) * 2) if freq == "monthly" else _period_idx(r.date)
        if s_idx <= idx_p < s_idx + n:
            share = float(r.amount) / n
            contrib.append((r.bus_number, f"{name} ↻", share, True))
            details.append({"Bus": r.bus_number, "Category": name, "Frequency": _FREQ_UI[freq].split(" (")[0],
                            "Paid on": str(r.date.date()), "Amount": float(r.amount),
                            "Covers": f"{_idx_label(s_idx)} → {_idx_label(s_idx + n - 1)}", "Share": share})
    return (pd.DataFrame(contrib, columns=["bus_number", "Category", "amount", "recurring"]),
            pd.DataFrame(details, columns=_ALLOC_COLS))


@st.cache_data(ttl=120, show_spinner=False)
def _load_rules() -> dict:
    """Saved rules (expense_recurrence table). Table na ho to {} — tab sirf default keywords chalte hain."""
    try:
        rows = fetch_all(supabase.table("expense_recurrence").select("category,frequency").order("category"))
        return {r["category"]: r["frequency"] for r in rows if r.get("frequency") in _FREQ_UI}
    except Exception:
        return {}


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
def _pnl(buses: tuple, d1: str, d2: str, rules_key: tuple = ()):
    df = load_records(buses, d1, d2)
    if df.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(columns=_ALLOC_COLS)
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

    # ── Expenses (recurring wale apne periods me baante hue) ──
    exp = pd.Series(dtype=float)
    rec = pd.Series(dtype=float)
    cats = pd.DataFrame(columns=["Bus", "Category", "Amount"])
    alloc = pd.DataFrame(columns=_ALLOC_COLS)
    wide_d1 = str((pd.Timestamp(d1) - pd.Timedelta(days=366)).date())   # yearly policy pichle saal ki bhi ho sakti hai
    er = fetch_rows("vehicle_expenses", "bus_number,date,category,amount", buses, wide_d1, d2)
    if er:
        e = pd.DataFrame(er)
        e["date"] = pd.to_datetime(e["date"].astype(str).str[:10], errors="coerce")
        e = e.dropna(subset=["date"])
        e = e[~e["category"].astype(str).str.strip().str.lower().isin(_FUEL_CATS)].copy()
        e["amount"] = pd.to_numeric(e["amount"], errors="coerce").fillna(0)
        contrib, alloc = _split_expenses(e, dict(rules_key), pd.Timestamp(d1), pd.Timestamp(d2))
        if not contrib.empty:
            exp = contrib.groupby("bus_number")["amount"].sum()
            rec = contrib[contrib["recurring"]].groupby("bus_number")["amount"].sum()
            cats = (contrib.groupby(["bus_number", "Category"])["amount"].sum().reset_index()
                    .rename(columns={"bus_number": "Bus", "amount": "Amount"}))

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
    out["Recurring"] = out["Bus"].map(rec).fillna(0.0)     # Expenses ka wo hissa jo baanta hua (↻) hai
    out["Salary"] = out["Bus"].map(sal).fillna(0.0)
    out["Profit"] = out["Payment"] - out["Fuel"] - out["Expenses"] - out["Salary"]
    return out, cats, alloc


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
# PAGE
# ══════════════════════════════════════════════
def render():
    page_header("Analytics", "💰 Profit per Bus", "Kis bus mein paisa bana, kis mein nahi — aur kyu")
    d1, d2, label = period_filter("pf")
    buses = sorted(get_accessible_vehicles() or [])   # ✅ Buses selector hata diya — saari accessible buses
    if not buses:
        st.warning("⚠️ Aapko kisi vehicle ka access nahi diya gaya.")
        return
    st.caption(f"📅 {label}")

    rules = _load_rules()
    st.caption("⚙️ Recurring rules (installment / insurance) ab **Expenses** page me set hote hain.")
    pnl, cats, alloc = _pnl(tuple(buses), d1, d2, tuple(sorted(rules.items())))
    if pnl.empty or pnl["KM"].sum() <= 0:
        st.info("Is period mein data nahi hai.")
        return

    tot = pnl[["KM", "Payment", "Fuel", "Expenses", "Recurring", "Salary", "Profit"]].sum()
    cost = tot["Fuel"] + tot["Expenses"] + tot["Salary"]
    margin = tot["Profit"] / tot["Payment"] * 100 if tot["Payment"] > 0 else 0
    profit_colors = ("#34D399", "#16A34A") if tot["Profit"] >= 0 else ("#F87171", "#DC2626")
    kpi_row([
        ("Payment", money(tot["Payment"]), f"{tot['KM']:,.0f} KM chala", "#7B8CFF", "#4f46e5"),
        ("Total Cost", money(cost),
         f"Fuel {money(tot['Fuel'])} · Exp {money(tot['Expenses'])} · Sal {money(tot['Salary'])}", "#FFB347", "#d97706"),
        ("Profit", money(tot["Profit"]), f"Margin {margin:.1f}%", *profit_colors),
        ("Profit / KM", f"₹{tot['Profit'] / tot['KM']:.1f}", f"Payment/KM ₹{tot['Payment'] / tot['KM']:.1f}", "#38BDF8", "#0891b2"),
    ])

    if tot["Recurring"] > 0:
        st.caption(f"↻ Expenses me {money(tot['Recurring'])} recurring kharche (installment/insurance) ka is period ka hissa shamil hai.")

    for col_name, name in [("Payment", "Payment/KM"), ("Fuel", "Fuel/KM"), ("Expenses", "Exp/KM"),
                           ("Salary", "Salary/KM"), ("Profit", "Profit/KM")]:
        pnl[name] = (pnl[col_name] / pnl["KM"].where(pnl["KM"] > 0)).fillna(0)
    pnl["Margin %"] = (pnl["Profit"] / pnl["Payment"].where(pnl["Payment"] > 0) * 100).fillna(0)
    fl = {"pay": tot["Payment"] / tot["KM"], "fuel": tot["Fuel"] / tot["KM"], "exp": tot["Expenses"] / tot["KM"],
          "sal": tot["Salary"] / tot["KM"], "profit": tot["Profit"] / tot["KM"]}
    pnl["Kyu?"] = pnl.apply(lambda r: _why(r, fl), axis=1)
    pnl = pnl.sort_values("Profit/KM", ascending=False)

    # ── Bus-wise profit ──
    st.markdown("### Bus-wise Profit")
    fig = go.Figure(go.Bar(
        x=pnl["Bus"], y=pnl["Profit"], marker_color=[good() if v >= 0 else "#F87171" for v in pnl["Profit"]],
        text=pnl["Profit"], texttemplate="₹%{text:,.0f}", textposition="outside", cliponaxis=False,
    ))
    fig.update_layout(showlegend=False)
    plot(fig, "pf_chart_profit")

    table(pnl[["Bus", "KM", "Payment", "Fuel", "Expenses", "Salary", "Profit", "Profit/KM", "Margin %", "Kyu?"]],
          formats={"KM": "{:,.0f}", "Payment": "₹{:,.0f}", "Fuel": "₹{:,.0f}", "Expenses": "₹{:,.0f}",
                   "Salary": "₹{:,.0f}", "Profit": lambda v: signed(money(v), v),
                   "Profit/KM": lambda v: signed(f"₹{v:.1f}", v), "Margin %": "{:.1f}%"},
          total_row={"Bus": "TOTAL", "KM": f"{tot['KM']:,.0f}", "Payment": money(tot["Payment"]), "Fuel": money(tot["Fuel"]),
                     "Expenses": money(tot["Expenses"]), "Salary": money(tot["Salary"]), "Profit": money(tot["Profit"]),
                     "Profit/KM": f"₹{tot['Profit'] / tot['KM']:.1f}", "Margin %": f"{margin:.1f}%", "Kyu?": ""})

    # ── Payment kahan gayi ──
    st.markdown("### Payment kahan gayi? (cost breakup)")
    fig = go.Figure()
    for col_name, color in [("Fuel", "#FFB347"), ("Expenses", "#F472B6"), ("Salary", "#A78BFA"), ("Profit", good())]:
        fig.add_trace(go.Bar(name=col_name, x=pnl["Bus"], y=pnl[col_name], marker_color=color))
    fig.update_layout(barmode="stack")
    plot(fig, "pf_chart_breakup")

    # ── Per-KM comparison ──
    st.markdown("### Per-KM comparison (fleet average ke saath)")
    cmp_cols = ["Payment/KM", "Fuel/KM", "Exp/KM", "Salary/KM", "Profit/KM"]
    table(pnl[["Bus"] + cmp_cols], formats={k: "₹{:.2f}" for k in cmp_cols},
          total_row={"Bus": "FLEET AVG", **{k: f"₹{v:.2f}" for k, v in zip(
              cmp_cols, [fl["pay"], fl["fuel"], fl["exp"], fl["sal"], fl["profit"]])}})

    # ── Expense categories ──
    if not cats.empty:
        st.markdown("### Expense categories")
        piv = cats.pivot_table(index="Category", columns="Bus", values="Amount", aggfunc="sum",
                               fill_value=0, margins=True, margins_name="Total").round(0)
        body_df = piv.drop(index="Total").reset_index()
        body_df.columns.name = None
        table(body_df, formats={k: "{:,.0f}" for k in piv.columns},
              total_row={"Category": "TOTAL", **{k: f"{piv.loc['Total', k]:,.0f}" for k in piv.columns}})

    if not alloc.empty:
        st.markdown("### ↻ Recurring expenses — is period ka hissa")
        table(alloc.sort_values(["Bus", "Category"]),
              formats={"Amount": "₹{:,.0f}", "Share": "₹{:,.0f}"},
              total_row={"Bus": "TOTAL", "Share": money(alloc["Share"].sum())})
        st.caption("Amount = jitna asal me diya gaya, Share = is period me lagne wala hissa (Amount ÷ coverage ke periods). "
                   "Payment jis tareekh ki record me hai, coverage wahin se shuru hoti hai.")

    zero_fuel = pnl[(pnl["Fuel"] == 0) & (pnl["KM"] > 0)]["Bus"].tolist()
    st.caption("Payment = har bus ke saved Payment Config (Standard / IPKM Slab) se, is period ke Income aur KM par, "
               "tax aur final fixed deduction ke baad (Payment Summary jaisa). "
               "Salary = duties × driver ka rate (due), jo diya gaya wo nahi. Fuel = fuel_fills ka total. "
               "Maintenance kharcha vehicle_expenses se aata hai (fuel/diesel/cng category yahan se skip, double count na ho).")
    if zero_fuel:
        st.warning(f"In buses ka fuel ₹0 hai (fuel_fills nahi bhare), isliye profit zyada dikh sakta hai: {', '.join(zero_fuel)}")
