"""
Profit per Bus — kis bus mein paisa banta hai aur kyu nahi.
Profit = Income − Fuel − Expenses − Driver Salary (due)
Rakho: src/screens/profit_per_bus.py
"""
import pandas as pd
import streamlit as st

from src.database.db import compute_role_duty_credits
from src.screens.analytics_common import (
    header, filters, kpi_cards, load_records, load_splits, load_rates, rate_for, fetch_rows,
)

# fuel fuel_fills se already aa raha hai, isliye vehicle_expenses ki ye categories skip (double count na ho)
_FUEL_CATS = {"fuel", "diesel", "cng"}


@st.cache_data(ttl=300, show_spinner="Profit calculate ho raha hai...")
def _pnl(buses: tuple, d1: str, d2: str):
    df = load_records(buses, d1, d2)
    if df.empty:
        return pd.DataFrame(), pd.DataFrame()
    ok = df[(df["Status"] != "On Leave") & (~df["Pending"])].copy()
    ok["Income"] = ok["Income"].fillna(0)
    km = ok.groupby("Bus")["Actual"].sum()
    income = ok.groupby("Bus")["Income"].sum()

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
    out["Income"] = out["Bus"].map(income).fillna(0.0)
    out["Fuel"] = out["Bus"].map(fuel).fillna(0.0)
    out["Expenses"] = out["Bus"].map(exp).fillna(0.0)
    out["Salary"] = out["Bus"].map(sal).fillna(0.0)
    out["Profit"] = out["Income"] - out["Fuel"] - out["Expenses"] - out["Salary"]
    return out, cats


def _why(r, fl) -> str:
    if r["KM"] <= 0:
        return "KM data nahi"
    if r["Profit/KM"] >= fl["profit"]:
        return "✅ Fleet average se behtar"
    comp = {
        "Income/KM kam": r["Income/KM"] - fl["inc"],
        "Fuel/KM zyada": -(r["Fuel/KM"] - fl["fuel"]),
        "Expense/KM zyada": -(r["Exp/KM"] - fl["exp"]),
        "Salary/KM zyada": -(r["Salary/KM"] - fl["sal"]),
    }
    k = min(comp, key=comp.get)
    return f"{k} (₹{abs(comp[k]):.1f}/KM)" if comp[k] < 0 else "Mixed"


def render():
    header("💰 Profit per Bus", "Kis bus mein paisa bana, kis mein nahi — aur kyu")
    d1, d2, buses = filters(30, "pf")
    if not buses:
        return
    pnl, cats = _pnl(tuple(buses), d1, d2)
    if pnl.empty or pnl["KM"].sum() <= 0:
        st.info("Is period mein data nahi hai.")
        return

    tot = pnl[["KM", "Income", "Fuel", "Expenses", "Salary", "Profit"]].sum()
    cost = tot["Fuel"] + tot["Expenses"] + tot["Salary"]
    kpi_cards([
        ("Income", f"₹{tot['Income']:,.0f}", f"{tot['KM']:,.0f} KM chala", "#4f46e5"),
        ("Total Cost", f"₹{cost:,.0f}",
         f"Fuel ₹{tot['Fuel']:,.0f} · Exp ₹{tot['Expenses']:,.0f} · Sal ₹{tot['Salary']:,.0f}", "#f59e0b"),
        ("Profit", f"₹{tot['Profit']:,.0f}",
         f"Margin {tot['Profit'] / tot['Income'] * 100 if tot['Income'] else 0:.1f}%",
         "#16a34a" if tot["Profit"] >= 0 else "#dc2626"),
        ("Profit / KM", f"₹{tot['Profit'] / tot['KM']:.1f}", f"Income/KM ₹{tot['Income'] / tot['KM']:.1f}", "#06b6d4"),
    ])

    for c, name in [("Income", "Income/KM"), ("Fuel", "Fuel/KM"), ("Expenses", "Exp/KM"),
                    ("Salary", "Salary/KM"), ("Profit", "Profit/KM")]:
        pnl[name] = (pnl[c] / pnl["KM"].where(pnl["KM"] > 0)).fillna(0)
    pnl["Margin %"] = (pnl["Profit"] / pnl["Income"].where(pnl["Income"] > 0) * 100).fillna(0)
    fl = {"inc": tot["Income"] / tot["KM"], "fuel": tot["Fuel"] / tot["KM"], "exp": tot["Expenses"] / tot["KM"],
          "sal": tot["Salary"] / tot["KM"], "profit": tot["Profit"] / tot["KM"]}
    pnl["Kyu?"] = pnl.apply(lambda r: _why(r, fl), axis=1)
    pnl = pnl.sort_values("Profit/KM", ascending=False)

    st.subheader("Bus-wise Profit")
    st.bar_chart(pnl.set_index("Bus")[["Profit"]])
    st.dataframe(
        pnl[["Bus", "KM", "Income", "Fuel", "Expenses", "Salary", "Profit",
             "Profit/KM", "Margin %", "Kyu?"]].round(1),
        use_container_width=True, hide_index=True,
        column_config={
            **{c: st.column_config.NumberColumn(c, format="₹%.0f") for c in ["Income", "Fuel", "Expenses", "Salary", "Profit"]},
            "KM": st.column_config.NumberColumn("KM", format="%.0f"),
            "Profit/KM": st.column_config.NumberColumn("Profit/KM", format="₹%.1f"),
            "Margin %": st.column_config.NumberColumn("Margin %", format="%.1f%%"),
        })

    st.subheader("Income kahan gayi? (cost breakup)")
    st.bar_chart(pnl.set_index("Bus")[["Fuel", "Expenses", "Salary", "Profit"]])

    st.subheader("Per-KM comparison (fleet average ke saath)")
    cmp_df = pnl.set_index("Bus")[["Income/KM", "Fuel/KM", "Exp/KM", "Salary/KM", "Profit/KM"]].round(2)
    cmp_df.loc["FLEET AVG"] = [fl["inc"], fl["fuel"], fl["exp"], fl["sal"], fl["profit"]]
    st.dataframe(cmp_df.round(2), use_container_width=True)

    if not cats.empty:
        st.subheader("Expense categories")
        st.dataframe(cats.pivot_table(index="Category", columns="Bus", values="Amount",
                                      aggfunc="sum", fill_value=0, margins=True, margins_name="Total").round(0),
                     use_container_width=True)

    zero_fuel = pnl[(pnl["Fuel"] == 0) & (pnl["KM"] > 0)]["Bus"].tolist()
    st.caption("Salary = duties × driver ka rate (due), jo diya gaya wo nahi. Fuel = fuel_fills ka total. "
               "Maintenance kharcha vehicle_expenses se aata hai (fuel/diesel/cng category yahan se skip, double count na ho).")
    if zero_fuel:
        st.warning(f"In buses ka fuel ₹0 hai (fuel_fills nahi bhare), isliye profit zyada dikh sakta hai: {', '.join(zero_fuel)}")
