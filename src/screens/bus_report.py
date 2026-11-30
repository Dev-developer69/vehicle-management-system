import io
import re
import time
import streamlit as st
import pandas as pd
from datetime import date
from fpdf import FPDF
from httpx import TransportError
import altair as alt

from src.database.auth import get_accessible_vehicles
from src.database.db import (
    get_vehicle_records, get_fuel_fills, get_vehicle_expenses, get_driver_salary,
    get_maintenance_records, get_vehicle_payment_config, get_driver_rate,
    get_vehicle_compliance, save_vehicle_compliance,
    get_duty_splits, compute_role_duty_credits,
    get_vehicle_fuel_rate, save_vehicle_fuel_rate,
    get_scheduled_km,
    get_all_fuel_fills,
    get_bus_report_adjustments, save_bus_report_adjustments, delete_bus_report_adjustments,
)
from src.ml.diesel_forecast import estimate_bus_mileage, expected_diesel_cost
from src.ui.excel_format import (
    _get_date_range, shift_period_back, fuel_label, _render_html_table, year_selectbox,
    _period_mask, _eff_half,   # ✅ Next-flag aware period filtering (01-31 = dono halves ka union)
    _calc_payment, period_tax, _month_half_stats, _shortfall_deductions, get_km_rules,   # ✅ Vehicle Records ke Payment Summary ka SAME formula
    get_period_tax_cfg, tax_for_period,                       # ✅ user-defined "Tax per period" (Vehicle Records me set hota hai)
    _read_period_row, _parse_div, _parse_adj, _div_key,        # ✅ Period adjustments: Divyanjan + Statement items (DB me saved)
    _lf_divisor_for, LF_CAP_PCT, LF_EXCESS_SHARE,              # ✅ 75% LF rule (Standard method)
)
from src.screens.profit_per_bus import _load_rules, _split_expenses   # ✅ recurring expenses (installment/insurance) baantne ke liye



def _retry(fn, *args, tries=3, **kwargs):
    """Supabase (httpx) kabhi-kabhi purani idle connection band kar deta hai
    -> 'RemoteProtocolError: Server disconnected'. Yeh temporary hota hai,
    isliye 2-3 baar retry karte hain (naya connection khul jaata hai)."""
    for attempt in range(tries):
        try:
            return fn(*args, **kwargs)
        except TransportError:
            if attempt == tries - 1:
                raise
            time.sleep(0.5 * (attempt + 1))


def _slug(s) -> str:
    """File name ke liye safe text."""
    return re.sub(r"[^A-Za-z0-9]+", "_", str(s)).strip("_")


# ══════════════════════════════════════════════
# 🎨 THEME — poore Bus Report page ke saare colors yahin se badlo.
# Sirf in 5 values ko change karo, baaki sab (page bg, cards, Final Bachat
# box, Salary strip) apne aap badal jayega. Ready-made options neeche hain.
# ══════════════════════════════════════════════
THEME = {
    "page_bg":   "#16291E",   # page ka background
    "card_from": "#1F3D2B",   # card gradient — upar-left
    "card_to":   "#16291E",   # card gradient — neeche-right
    "accent":    "#8B5CF6",   # Final Bachat box ka doosra rang
    "soft":      "#E8DCC4",   # chhota/label text
}
# Fernwood — forest green + electric purple + sand (abhi):  #16291E / #1F3D2B / #16291E / #8B5CF6 / #E8DCC4
# Deep teal + gold:         #0B1F26 / #1D6F7A / #0B1F26 / #E0B04B / #CFE8EA
# Tidewell (navy + coral):  #0E1830 / #14213D / #0E1830 / #FF6B58 / #F4EDE0
# Northline (black + lime): #0B0B0C / #26310A / #0B0B0C / #C6F432 / #EDEDED
# Cobalt (black + blue):    #030407 / #0F3C86 / #030407 / #D4FF24 / #DCE6F7
# Midnight navy:            #0C1424 / #2B4C8C / #0C1424 / #F2C14E / #D6E0F5
# Forest green:             #0E1F17 / #2F7A4F / #0E1F17 / #D9B44A / #D5EBDD
# Royal purple:             #1A1026 / #6B3FA0 / #1A1026 / #F0B35A / #E6D9F5
# Purana maroon:            #2B1518 / #8B3A3A / #2B1518 / #C9A227 / #f5d9cf

_GLOSSY_CSS = """
<style>
.gl-card{
    position:relative;overflow:hidden;text-align:center;min-height:88px;padding:14px;border-radius:14px;
    background:linear-gradient(145deg,__FROM__,__TO__);
    border:1px solid rgba(255,255,255,.2);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.32),0 8px 20px rgba(0,0,0,.35);
}
.gl-card::before,.gl-hero::before{
    content:"";position:absolute;inset:0 0 55% 0;pointer-events:none;
    background:linear-gradient(180deg,rgba(255,255,255,.16),rgba(255,255,255,0));
}
.gl-card>*,.gl-hero>*{position:relative;}
.gl-label{color:__SOFT__;font-size:clamp(.72rem,2.8vw,.85rem);}
.gl-value{color:#fff;font-size:clamp(1.05rem,4.2vw,1.35rem);font-weight:700;margin-top:4px;}
.gl-sub{color:__SOFT__;font-size:clamp(.68rem,2.6vw,.78rem);margin-top:3px;}
.gl-strip{
    position:relative;overflow:hidden;border-radius:12px;padding:12px 20px;margin-top:10px;
    display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:6px;
    border:1px solid rgba(255,255,255,.18);box-shadow:inset 0 1px 0 rgba(255,255,255,.22),0 6px 16px rgba(0,0,0,.3);
    background:linear-gradient(135deg,#3D6B2E,#1f3a18);
}
.gl-strip.bad{background:linear-gradient(135deg,#7a1d1d,#3a0b0b);}
.gl-strip span{color:#eee;font-size:clamp(.78rem,2.8vw,.9rem);}
.gl-strip b{color:#9BE38A;font-size:clamp(1rem,3.6vw,1.2rem);font-weight:700;}
.gl-strip.bad b{color:#FF7A7A;}
.gl-hero{
    position:relative;overflow:hidden;text-align:center;border-radius:16px;padding:22px 16px;margin-top:16px;
    background:linear-gradient(110deg,__FROM__ 0%,__ACCENT__ 140%);
    border:1px solid rgba(255,255,255,.28);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 12px 28px rgba(0,0,0,.4);
}
.gl-hero.neg{background:linear-gradient(110deg,#7a1d1d,#c0392b);}
.gl-hero span{color:#fff;font-size:clamp(.8rem,2.8vw,.9rem);}
.gl-hero b{display:block;margin-top:4px;color:#fff;font-size:clamp(1.5rem,6vw,2rem);font-weight:800;}
.gl-value,.gl-strip b,.gl-hero b{font-variant-numeric:tabular-nums lining-nums;font-feature-settings:"tnum" 1,"lnum" 1;letter-spacing:-.01em;}
.gl-label{letter-spacing:.02em;}
@keyframes glUp{from{opacity:0;transform:translateY(12px);}to{opacity:1;transform:none;}}
.gl-card,.gl-strip,.gl-hero{animation:glUp .55s cubic-bezier(.22,1,.36,1) backwards;transition:transform .32s cubic-bezier(.34,1.56,.64,1),box-shadow .3s ease,border-color .3s ease;}
.gl-card:hover{transform:translateY(-5px) scale(1.015);border-color:rgba(255,255,255,.42);box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 16px 34px rgba(0,0,0,.5);}
.gl-strip:hover,.gl-hero:hover{transform:translateY(-3px);box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 14px 30px rgba(0,0,0,.45);}
.gl-card:active{transform:translateY(-2px) scale(.985);transition-duration:.08s;}
.gl-card::after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(110deg,transparent 30%,rgba(255,255,255,.15) 50%,transparent 70%);transform:translateX(-130%);transition:transform .7s cubic-bezier(.22,1,.36,1);}
.gl-card:hover::after{transform:translateX(130%);}
[data-testid="stColumn"]:nth-child(2) .gl-card{animation-delay:.06s;}
[data-testid="stColumn"]:nth-child(3) .gl-card{animation-delay:.12s;}
[data-testid="stColumn"]:nth-child(4) .gl-card{animation-delay:.18s;}
[data-testid="stColumn"]:nth-child(5) .gl-card{animation-delay:.24s;}
@media (prefers-reduced-motion: reduce){.gl-card,.gl-strip,.gl-hero{animation:none;transition:none;}.gl-card::after{display:none;}}
</style>
"""


def _page_style():
    """Bus Report page ka background (THEME se) + glossy card CSS +
    mobile-responsive fixes + Streamlit ka default header/toolbar hide."""
    css = """
        <style>
            [data-testid="stAppViewContainer"] {
                background:
                    radial-gradient(900px 500px at 12% -10%, rgba(255,255,255,0.07), transparent 60%),
                    __BG__ !important;
            }
            [data-testid="stHeader"],
            [data-testid="stToolbar"],
            [data-testid="stDecoration"],
            #MainMenu {
                display: none !important;
                height: 0 !important;
                visibility: hidden !important;
            }
            .block-container {
                padding-top: 1.5rem !important;
                padding-left: 1rem !important;
                padding-right: 1rem !important;
                max-width: 100% !important;
            }

            /* ── Mobile fixes: chhoti screens pe text readable rahe ── */
            @media (max-width: 640px) {
                .block-container {
                    padding-left: 0.6rem !important;
                    padding-right: 0.6rem !important;
                }
                [data-testid="column"] {
                    min-width: 100% !important;
                    flex: 1 1 100% !important;
                }
                h3, h4 {
                    font-size: 1.05rem !important;
                }
            }
        </style>
    """.replace("__BG__", THEME["page_bg"])
    st.markdown(css, unsafe_allow_html=True)
    st.markdown(
        _GLOSSY_CSS.replace("__FROM__", THEME["card_from"]).replace("__TO__", THEME["card_to"])
                   .replace("__SOFT__", THEME["soft"]).replace("__ACCENT__", THEME["accent"]),
        unsafe_allow_html=True,
    )


# ══════════════════════════════════════════════
# 💰 PAYMENT — Vehicle Records ke 'Payment Summary' ka EXACT same formula.
# Alag se apna formula nahi rakha. Ab ye sab Vehicle Records jaisa hai:
#   1) Tax = period_tax(start, end, per_period=...) — har half ka tax DAILY SPLIT, aaj tak ke dino ka.
#      ✅ per_period ab user-defined hai (Vehicle Records me "Tax per period", history ke saath — tax_for_period)
#   2) 80% / 85% KM shortfall deduction (rules On/Off DB se) — TAX SE PEHLE minus
#   3) ✅ Divyanjan: Net Income = Income − Divyanjan (Standard me LF/75% rule, IPKM me IPKM isi par)
#   4) ✅ 75% LF rule (sirf Standard): LF 75% se upar ho to upar ka income usi period me nahi milta
#   5) ✅ Statement items: Income refund + Refund of 80% + 75% LF payback − Last month due recovery (TDS se pehle),
#      Leave deduction (TDS ke baad)
#   6) tax% bache hue par, phir Final Fixed Deduction
#
# ⛽ IPKM Slab bus me Vehicle Records ka Final Payment Diesel/CNG minus karke dikhta hai. Bus Report me Fuel alag se
#    minus hota hai (Bachat = Final Payment − Fuel − Expenses − Salary), isliye yahan "Final Payment" DIESEL MINUS
#    HONE SE PEHLE ka hai (warna diesel do baar kat'ta). Diesel minus karke wala (Vehicle Records ka) number sublabel me dikhta hai.
# ══════════════════════════════════════════════
_INFO_KEYS = ["divyanjan", "lf_cut", "adj_add", "adj_rec", "leave_ded"]


def _compute_final_payment(bus_number: str, total_income: float, total_actual_km: float,
                           tax=None, pre_tax_deduction: float = 0.0, cfg=None):
    """Ek period ka payment (Standard ya IPKM Slab) — excel_format._calc_payment se.
    tax None ho to poora 11,700 (purana behaviour). Returns (raw, final, tax_pct, method, info)."""
    cfg = cfg or _retry(get_vehicle_payment_config, bus_number)
    kw = {} if tax is None else {"tax": tax}
    res = _calc_payment(cfg["method"], total_income, total_actual_km, cfg["rate"],
                        cfg["ipkm_threshold"], cfg["ipkm_deduction"], cfg["final_deduction"],
                        pre_tax_deduction=pre_tax_deduction, **kw)
    return res["raw"], res["final"], res["tax_pct"], cfg["method"], {k: 0.0 for k in _INFO_KEYS}


def _payment_for_view(bus_number, vr_sub, total_income, total_actual_km, year, month, period, all_vr=None):
    """Vehicle Records page jaisa payment, kisi bhi view (1-15 / 16-31 / 01-31) ke liye.
    01-31 me har half (1-15 / 16-31) ka payment alag nikalta hai (apna tax + apna final deduction
    + apna slab) aur jod deta hai — sirf wahi halves jinme data hai.
    all_vr = bus ke POORE vehicle records (80%/85% shortfall poore month se nikalta hai).
    Returns (raw, final [IPKM me diesel minus hone se pehle], tax_pct, method, info)."""
    cfg = _retry(get_vehicle_payment_config, bus_number)
    method = cfg["method"]
    default_tax_pct = 0.01 if method == "standard" else 0.02
    if vr_sub is None or vr_sub.empty:
        return 0.0, 0.0, default_tax_pct, method, {k: 0.0 for k in _INFO_KEYS}   # khali half/period — koi tax/deduction nahi

    # ── KM shortfall deductions (80% period-wise + 85% monthly, 2nd period me) ──
    ded_rate = float(cfg["rate"]) if method == "standard" else float(cfg["ipkm_deduction"])
    rules = get_km_rules(bus_number)
    if all_vr is None:
        all_vr = _retry(get_vehicle_records, bus_number)
    sf = _shortfall_deductions(_month_half_stats(all_vr, year, month), period, ded_rate,
                               rules["rule80_on"], rules["rule85_on"])
    shortfall_total = sf["ded80"] + sf["ded85"]
    view_halves = ["1-15", "16-31"] if period == "01-31" else [period]
    half_pre = {h: sf["km80"].get(h, 0) * ded_rate for h in view_halves}   # 80% — apne period ke payment se
    half_pre["16-31"] = half_pre.get("16-31", 0.0) + sf["ded85"]            # 85% — 2nd period (16-31) ke payment se

    # ── ✅ Vehicle Records me set kiye: Tax per period (history), Divyanjan, Statement items ──
    tax_cfg = _retry(get_period_tax_cfg, bus_number)
    prow = _retry(_read_period_row, bus_number)
    div_cfg, adj_cfg = _parse_div(prow), _parse_adj(prow)
    amt_for = lambda ps: tax_for_period(tax_cfg, ps)

    # ── Payment groups: 01-31 me har half alag, baaki me ek hi ──
    start, end = _get_date_range(year, month, period)
    groups, group_halves = [], []
    if period == "01-31" and "Next" in vr_sub.columns:
        _d   = pd.to_datetime(vr_sub["Date"])
        _hf  = pd.Series([_eff_half(d, bool(n)) for d, n in zip(_d, vr_sub["Next"])], index=vr_sub.index, dtype=object)
        _inc = pd.to_numeric(vr_sub["Income"], errors="coerce").fillna(0)
        _km  = pd.to_numeric(vr_sub["Actual KM"], errors="coerce").fillna(0)
        for h in ("1-15", "16-31"):
            hi, hk = float(_inc[_hf == h].sum()), float(_km[_hf == h].sum())
            if hi > 0 or hk > 0:                       # khali half ka tax/deduction nahi lagta
                hs, he = _get_date_range(year, month, h)
                groups.append((hi, hk, period_tax(hs, he, per_period=amt_for(hs))))
                group_halves.append(h)
    if not groups:
        groups = [(total_income, total_actual_km, period_tax(start, end, per_period=amt_for(start)))]
        group_halves = ["16-31"] if period == "01-31" else [period]

    pre_by_group = [half_pre.get(h, 0.0) for h in group_halves]
    leftover = shortfall_total - sum(pre_by_group)      # kisi half ka group nahi bana to last group se
    if pre_by_group and leftover > 0.005:
        pre_by_group[-1] += leftover

    # ── Har group: Net Income (− Divyanjan) -> 75% LF rule (Standard) -> statement items -> _calc_payment ──
    lf_div = _lf_divisor_for(bus_number)
    res, info = [], {k: 0.0 for k in _INFO_KEYS}
    for (inc_g, km_g, tax_g), h, pre_g in zip(groups, group_halves, pre_by_group):
        key = _div_key(year, month, h)
        a   = adj_cfg.get(key, {})
        dv  = float(div_cfg.get(key, 0.0))
        net_i = max(inc_g - dv, 0.0)
        pay_i, cut = net_i, 0.0
        if method == "standard" and km_g > 0 and net_i > 0:
            exc   = max(net_i - LF_CAP_PCT * lf_div * km_g, 0.0)     # 75% LF cap se upar ka income
            cut   = exc * (1 - LF_EXCESS_SHARE)                      # usi period me nahi milta (aadha baad me payback)
            pay_i = net_i - cut
        add = float(a.get("inc_refund", 0)) + float(a.get("refund80", 0)) + float(a.get("lf_payback", 0))
        rec = float(a.get("due_recovery", 0))
        res.append(_calc_payment(method, pay_i, km_g, cfg["rate"], cfg["ipkm_threshold"], cfg["ipkm_deduction"],
                                 cfg["final_deduction"], tax_g, pre_g - add + rec))
        info["divyanjan"] += dv; info["lf_cut"] += cut; info["adj_add"] += add; info["adj_rec"] += rec
        info["leave_ded"] += float(a.get("leave_ded", 0))        # TDS ke baad (OTHER DEDUCTION)
    final = sum(r["final"] for r in res) - info["leave_ded"]
    return sum(r["raw"] for r in res), final, res[0]["tax_pct"], method, info


def _compute_period_metrics(vr_sub, fills_sub, exp_sub, sal_sub, bus_number,
                            sched_per_day=None, rate_cache=None,
                            year=None, month=None, period=None, all_vr=None):
    """Ek date-range (poora period ya half) ke liye saare summary metrics ek
    saath nikalta hai — full period aur 1-15/16-31 split, dono ke liye
    reuse hota hai.
    year/month/period diye hon to payment Vehicle Records jaisa (daily-split tax + 80%/85% shortfall
    + divyanjan / 75% LF / statement items) nikalta hai; period="01-31" par har half ka payment alag nikal ke jod deta hai.
    all_vr = bus ke poore vehicle records (shortfall ke liye)."""
    present_days    = len(vr_sub[vr_sub["Status"] == "Present"]) if not vr_sub.empty else 0
    leave_days      = len(vr_sub[vr_sub["Status"] == "On Leave"]) if not vr_sub.empty else 0
    total_actual_km = pd.to_numeric(vr_sub["Actual KM"], errors="coerce").fillna(0).sum() if not vr_sub.empty else 0.0

    # ✅ Total Schedule KM = Present Days × bus ka daily schedule KM
    # (On Leave din count nahi hote). Efficiency = Actual ÷ Total Schedule.
    if sched_per_day is None:
        sched_per_day = _retry(get_scheduled_km, bus_number)
    if rate_cache is None:
        rate_cache = {}
    total_sched_km  = present_days * sched_per_day
    efficiency      = round(total_actual_km / total_sched_km * 100, 1) if total_sched_km > 0 else 0.0

    total_income    = pd.to_numeric(vr_sub["Income"], errors="coerce").fillna(0).sum() if not vr_sub.empty else 0.0

    total_diesel      = float(fills_sub["Quantity"].sum()) if not fills_sub.empty else 0.0
    total_diesel_cost = float(fills_sub["Amount"].sum())   if not fills_sub.empty else 0.0
    diesel_days       = int(fills_sub["Date"].nunique())   if not fills_sub.empty else 0
    total_diesel_km   = pd.to_numeric(vr_sub["Diesel KM"], errors="coerce").fillna(0).sum() if not vr_sub.empty else 0.0

    diesel_km_rows  = vr_sub[pd.to_numeric(vr_sub["Diesel KM"], errors="coerce").fillna(0) > 0] if not vr_sub.empty else vr_sub
    diesel_km_dates = set(pd.to_datetime(diesel_km_rows["Date"]).dt.strftime("%Y-%m-%d")) if not diesel_km_rows.empty else set()
    diesel_for_km_calc = (
        float(fills_sub[pd.to_datetime(fills_sub["Date"]).dt.strftime("%Y-%m-%d").isin(diesel_km_dates)]["Quantity"].sum())
        if not fills_sub.empty and diesel_km_dates else 0.0
    )
    avg_via_diesel_km = round(total_diesel_km / diesel_for_km_calc, 2) if diesel_for_km_calc > 0 else 0.0
    avg_via_actual_km = round(total_actual_km / total_diesel, 2) if total_diesel > 0 else 0.0

    # ── Payment (Vehicle Records jaisa) ──
    if year is not None and month is not None and period is not None:
        raw_payment, final_payment, tax_pct, method, pinfo = _payment_for_view(
            bus_number, vr_sub, total_income, total_actual_km, year, month, period, all_vr)
    else:
        raw_payment, final_payment, tax_pct, method, pinfo = _compute_final_payment(bus_number, total_income, total_actual_km)
    # IPKM Slab: Vehicle Records ka Final Payment diesel minus karke aata hai — yahan diesel Bachat me alag se minus hota hai
    fuel_deducted = total_diesel_cost if method == "ipkm_slab" else 0.0

    total_expenses = pd.to_numeric(exp_sub["Amount"], errors="coerce").fillna(0).sum() if not exp_sub.empty else 0.0
    total_salary   = pd.to_numeric(sal_sub["Salary"], errors="coerce").fillna(0).sum() if not sal_sub.empty else 0.0

    expected_salary = 0.0
    if not vr_sub.empty:
        dates_involved = pd.to_datetime(vr_sub["Date"]).dt.strftime("%Y-%m-%d").tolist()
        splits = _retry(get_duty_splits, bus_number, dates_involved)
        credits = compute_role_duty_credits(vr_sub, splits, "driver")
        for driver_name, duties in credits.items():
            # rate_cache: full/1-15/16-31 teeno calls me ek driver ka rate ek hi baar DB se aaye
            ckey = driver_name.strip().lower()
            if ckey not in rate_cache:
                rate_cache[ckey] = _retry(get_driver_rate, bus_number, driver_name)
            rate = rate_cache[ckey]
            expected_salary += duties * rate

    return {
        "present_days": present_days, "leave_days": leave_days,
        "actual_km": total_actual_km, "sched_km": total_sched_km, "efficiency": efficiency,
        "income": total_income,
        "diesel": total_diesel, "diesel_cost": total_diesel_cost, "diesel_days": diesel_days,
        "avg_diesel_km": avg_via_diesel_km, "avg_actual_km": avg_via_actual_km,
        "raw_payment": raw_payment, "final_payment": final_payment, "tax_pct": tax_pct,
        "fuel_deducted": fuel_deducted, **pinfo,
        "expenses": total_expenses, "salary_paid": total_salary, "expected_salary": expected_salary,
        "diesel_km_total": float(total_diesel_km), "diesel_for_km": float(diesel_for_km_calc),   # ✅ multi-month avg ke liye
    }


def _filter_by_range(df, start, end, date_col="Date"):
    """Ek dataframe ko given date-range ke andar filter karta hai — 01-31
    period select hone par fills / expenses / salary ko 1-15/16-31 halves me
    todne ke liye. (Vehicle records ke liye yeh nahi — unke liye _period_mask
    use hota hai, kyunki 'Next' flag wali rows apni date ke bahar ke period me aati hain.)"""
    if df.empty:
        return df
    d = pd.to_datetime(df[date_col])
    return df[(d >= pd.Timestamp(start)) & (d <= pd.Timestamp(end))]


def _expenses_for_range(bus_number: str, from_date: str, to_date: str) -> pd.DataFrame:
    """Vehicle expenses ka is range ka hissa — recurring (installment/insurance) kharche
    apne coverage ke periods me barabar baante hue (Profit per Bus jaisa).
    Output columns purane exp jaise: Date, Category, Amount.
    Har row ki Date us half (1-15 / 16-31) ki shuruaat hoti hai, taaki
    01-31 ko halves me todna (_filter_by_range) sahi chale. Recurring rows ke
    Category me ↻ laga hota hai.
    ✅ fuel/diesel/cng category Vehicle Records ki tarah skip hoti hai — fuel fills se already
    alag aata hai (warna Final Bachat me fuel do baar minus ho jaata)."""
    exp = get_vehicle_expenses(bus_number)
    if exp.empty:
        return exp
    exp = exp.copy()
    exp["Date"] = pd.to_datetime(exp["Date"])
    exp["Amount"] = pd.to_numeric(exp["Amount"], errors="coerce").fillna(0)

    e = pd.DataFrame({
        "bus_number": bus_number,
        "date": exp["Date"],
        "category": exp["Category"].fillna("").astype(str),
        "amount": exp["Amount"],
    }).dropna(subset=["date"])
    e = e[~e["category"].str.strip().str.lower().isin({"fuel", "diesel", "cng"})]   # ✅ double-count se bachao
    if e.empty:
        return exp.iloc[0:0]

    rules = _load_rules()
    start, end = pd.Timestamp(from_date), pd.Timestamp(to_date)
    parts, cur = [], start
    while cur <= end:                                   # range ko 1-15 / 16-31 halves me todo
        if cur.day <= 15:
            h_end = min(cur.replace(day=15), end)
        else:
            h_end = min(cur + pd.offsets.MonthEnd(0), end)
        contrib, _ = _split_expenses(e, rules, cur, h_end)
        if not contrib.empty:
            parts.append(pd.DataFrame({"Date": cur, "Category": contrib["Category"].values,
                                       "Amount": contrib["amount"].values}))
        cur = h_end + pd.Timedelta(days=1)

    if not parts:
        return exp.iloc[0:0]
    return pd.concat(parts, ignore_index=True)


def _p_suffix(p1_val, p2_val, fmt):
    """Dono halves (1-15 aur 16-31) ki values sirf number/unit ke saath
    dikhata hai — bina 'periodname:' label ke, jaise '12 days · 0 days'."""
    return f"{fmt(p1_val)}  ·  {fmt(p2_val)}"


def _validity_status(label: str, val_date):
    """Insurance/Fitness/Pollution/Road Tax jaisi validity dates ke liye
    ✅/⚠️/❌ status dikhata hai — Driver Report ke license-status jaisa hi."""
    if not val_date:
        st.caption(f"{label}: set nahi hai")
        return
    d = pd.to_datetime(val_date).date()
    days_left = (d - date.today()).days
    if days_left < 0:
        st.error(f"❌ {label} EXPIRED {abs(days_left)} din pehle ({d})")
    elif days_left <= 30:
        st.warning(f"⚠️ {label} {days_left} din me expire ho rahi hai ({d})")
    else:
        st.success(f"✅ {label} valid ({d} tak)")


def _metric_card(label: str, value: str, sublabel: str = ""):
    """Glossy gradient card (THEME ke rang). Font-sizes clamp() se scale hote hain
    taaki mobile pe bhi text readable rahe. HTML ek hi line me hai (markdown
    usko code-block na samjhe)."""
    sub_html = f"<div class='gl-sub'>{sublabel}</div>" if sublabel else ""
    st.markdown(
        f"<div class='gl-card'><div class='gl-label'>{label}</div>"
        f"<div class='gl-value'>{value}</div>{sub_html}</div>",
        unsafe_allow_html=True,
    )


def _get_vehicle_records_for_period(bus_number: str, year: int, month: int, period: str) -> pd.DataFrame:
    """Vehicle Records tab jaisa hi 'Next Period' aware filtering (ab sab periods ke liye):
      • Next=True entry apne asli period ki jagah AGLE period me dikhti hai —
        jaise 31-Sep ki Next=True entry October ke '1-15' me aati hai.
      • '16-31' ke liye ulta — same month ke '1-15' ki Next=True entry '16-31' me aati hai.
      • '01-31' = dono halves ka union, har half apne Next-logic ke saath. Matlab pichle month
        ki Next wali row is month ke 01-31 me aati hai, aur is month ke 16-31 ki Next wali row
        agle month me chali jaati hai.
    Same logic Vehicle Records page ke _period_mask me hai — dono jagah numbers match karte hain."""
    vr = get_vehicle_records(bus_number)
    if vr.empty:
        return vr
    vr["Date"] = pd.to_datetime(vr["Date"])
    if "Next" not in vr.columns:
        vr["Next"] = False
    return vr[_period_mask(vr, year, month, period)]


def _period_frames(bus_number: str, year: int, month: int, period: str, from_date: str, to_date: str):
    """Ek bus ke period-filtered vr / fills / expenses / salary frames —
    single-bus report jaisa hi filtering."""
    vr = _get_vehicle_records_for_period(bus_number, year, month, period)
    fills = get_fuel_fills(bus_number, from_date, to_date)

    exp = _expenses_for_range(bus_number, from_date, to_date)   # ✅ recurring kharche baante hue

    sal = get_driver_salary(bus_number=bus_number)
    if not sal.empty:
        sal["Date"] = pd.to_datetime(sal["Date"])
        sal = sal[(sal["Date"] >= pd.Timestamp(from_date)) & (sal["Date"] <= pd.Timestamp(to_date))]
    return vr, fills, exp, sal


# ══════════════════════════════════════════════
# 🗓️ REPORT TYPE — Half-month / Monthly / Quarterly / Half-yearly / Yearly
# (Fleet Dashboard jaisa). Single Bus aur All Buses dono me same selector.
# Har selection ko "segments" [(year, month, period), ...] me todte hain:
#   Half-month = 1 segment (1-15 ya 16-31), Monthly = 1 segment (01-31),
#   Quarterly = 3, Half-yearly = 6, Yearly = 12 (har mahina '01-31').
# Har segment ka payment (tax / 80%-85% shortfall / slab) Vehicle Records jaisa
# alag nikalta hai, phir sab jod diye jaate hain.
# ══════════════════════════════════════════════
REPORT_TYPES = ["Half-month", "Monthly", "Quarterly", "Half-yearly", "Yearly"]
_ADD_KEYS = ["present_days", "leave_days", "actual_km", "sched_km", "income", "diesel", "diesel_cost",
             "diesel_days", "raw_payment", "final_payment", "expenses", "salary_paid", "expected_salary",
             "diesel_km_total", "diesel_for_km", "fuel_deducted"] + _INFO_KEYS


def _report_selector(prefix: str, load_label: str, load_key: str) -> dict:
    """Report type + Year + Month/Quarter/Half/Period + Load button dikhata hai aur
    selection ko segments, label aur date-range me badal ke return karta hai."""
    today = date.today()
    mabbr = lambda m: date(2000, m, 1).strftime("%b")
    mfull = lambda m: date(2000, m, 1).strftime("%B")

    c_type, c_year, c_a, c_b, c_btn = st.columns([2, 1, 2, 2, 1])
    with c_type:
        rtype = st.selectbox("Report type", REPORT_TYPES, index=1, key=f"{prefix}_rtype")
    with c_year:
        year = year_selectbox(key=f"{prefix}_year")

    month, half, quarter, hy = today.month, "1-15", "Q1", "H1"
    with c_a:
        if rtype in ("Half-month", "Monthly"):
            month = st.selectbox("Month", options=list(range(1, 13)), index=today.month - 1,
                                 format_func=mfull, key=f"{prefix}_month")
        elif rtype == "Quarterly":
            quarter = st.selectbox("Quarter", ["Q1", "Q2", "Q3", "Q4"],
                                   index=(today.month - 1) // 3, key=f"{prefix}_quarter")
        elif rtype == "Half-yearly":
            hy = st.selectbox("Half", ["H1", "H2"], index=0 if today.month <= 6 else 1,
                              format_func=lambda x: "H1 (Jan-Jun)" if x == "H1" else "H2 (Jul-Dec)",
                              key=f"{prefix}_hy")
    with c_b:
        if rtype == "Half-month":
            half = st.radio("Period", ["1-15", "16-31"], index=0 if today.day <= 15 else 1,
                            horizontal=True, key=f"{prefix}_half")
    with c_btn:
        st.markdown("<br>", unsafe_allow_html=True)
        load = st.button(load_label, key=load_key, type="primary", width="stretch")

    if rtype == "Half-month":
        segs, label = [(year, month, half)], f"{mfull(month)} {year} ({half})"
    elif rtype == "Monthly":
        segs, label = [(year, month, "01-31")], f"{mfull(month)} {year} (01-31)"
    else:
        if rtype == "Quarterly":
            sm = {"Q1": 1, "Q2": 4, "Q3": 7, "Q4": 10}[quarter]
            months = list(range(sm, sm + 3))
            label = f"{quarter} {year} ({mabbr(months[0])}-{mabbr(months[-1])})"
        elif rtype == "Half-yearly":
            months = list(range(1, 7)) if hy == "H1" else list(range(7, 13))
            label = f"{hy} {year} ({mabbr(months[0])}-{mabbr(months[-1])})"
        else:
            months, label = list(range(1, 13)), f"Year {year}"
        segs = [(year, m, "01-31") for m in months]

    start = _get_date_range(*segs[0])[0]
    end = _get_date_range(*segs[-1])[1]
    return {"rtype": rtype, "year": year, "month": segs[0][1], "period": segs[0][2], "segs": segs,
            "label": label, "start": start, "end": end,
            "from_date": str(start.date()), "to_date": str(end.date()), "load": load}


def _vr_for_segments(all_vr: pd.DataFrame, segs: list) -> pd.DataFrame:
    """Segments ke vehicle records (Next-flag aware) ka union."""
    if all_vr is None or all_vr.empty:
        return pd.DataFrame() if all_vr is None else all_vr
    v = all_vr.copy()
    v["Date"] = pd.to_datetime(v["Date"])
    if "Next" not in v.columns:
        v["Next"] = False
    parts = [v[_period_mask(v, y, m, p)] for (y, m, p) in segs]
    out = pd.concat(parts) if parts else v.iloc[0:0]
    return out[~out.index.duplicated(keep="first")]


def _metrics_for_segments(bus, segs, all_vr, fills, exp, sal, sched_per_day=None, rate_cache=None):
    """Har segment ke metrics alag nikalta hai (apna tax / shortfall / slab).
    Jis segment me vehicle record nahi, wo skip. Returns [((y, m, p), metrics), ...]"""
    if sched_per_day is None:
        sched_per_day = _retry(get_scheduled_km, bus)
    if rate_cache is None:
        rate_cache = {}
    if all_vr is None or all_vr.empty:
        return []
    v = all_vr.copy()
    v["Date"] = pd.to_datetime(v["Date"])
    if "Next" not in v.columns:
        v["Next"] = False
    out = []
    for (y, m, p) in segs:
        vr_s = v[_period_mask(v, y, m, p)]
        if vr_s.empty:
            continue
        s, e = _get_date_range(y, m, p)
        met = _compute_period_metrics(
            vr_s, _filter_by_range(fills, s, e), _filter_by_range(exp, s, e), _filter_by_range(sal, s, e),
            bus, sched_per_day, rate_cache, year=y, month=m, period=p, all_vr=all_vr)
        out.append(((y, m, p), met))
    return out


def _sum_metrics(ms: list) -> dict:
    """Segments ke metrics ko jod ke ek dict banata hai (efficiency / avg dobara nikalte hain)."""
    out = {k: sum(m[k] for m in ms) for k in _ADD_KEYS}
    out["efficiency"] = round(out["actual_km"] / out["sched_km"] * 100, 1) if out["sched_km"] > 0 else 0.0
    out["avg_diesel_km"] = round(out["diesel_km_total"] / out["diesel_for_km"], 2) if out["diesel_for_km"] > 0 else 0.0
    out["avg_actual_km"] = round(out["actual_km"] / out["diesel"], 2) if out["diesel"] > 0 else 0.0
    out["tax_pct"] = ms[0]["tax_pct"] if ms else 0
    return out


# ══════════════════════════════════════════════
# 📥 PDF EXPORT — poora Bus Report ek PDF me. db.py me is tarah ka
# multi-section report-generator maujood nahi tha (waha sirf single-table
# generators the — vehicle_records ke _generate_pdf/_generate_expenses_pdf),
# isliye yahin naya, is page ke hisaab se bana diya.
# ══════════════════════════════════════════════
def _safe_pdf_text(val) -> str:
    """FPDF core fonts (Helvetica) sirf Latin-1 support karte hain — unsupported chars replace karo"""
    return str(val).encode("latin-1", errors="replace").decode("latin-1")


def _pdf_kv_section(pdf: FPDF, title: str, pairs: list):
    """Ek section heading + label:value pairs ko 2-column grid mein
    draw karta hai (Summary/Diesel/Payment/Expenses jaisi cards ke liye)."""
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(139, 58, 58)
    pdf.cell(0, 8, _safe_pdf_text(title), ln=True)
    pdf.set_text_color(0, 0, 0)

    col_w = (pdf.w - 2 * pdf.l_margin) / 2
    pdf.set_font("Helvetica", "", 10)
    for i in range(0, len(pairs), 2):
        row_pairs = pairs[i:i + 2]
        for label, value in row_pairs:
            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(col_w * 0.55, 7, _safe_pdf_text(f"{label}:"), border=0)
            pdf.set_font("Helvetica", "", 10)
            pdf.cell(col_w * 0.45, 7, _safe_pdf_text(value), border=0)
        pdf.ln()
    pdf.ln(3)


def _pdf_data_table(pdf: FPDF, df: pd.DataFrame, max_rows: int = 15):
    """Generic dataframe -> bordered table (maintenance/driver-salary
    records ke liye) — vehicle_records ke expenses-PDF table jaisa hi style."""
    if df.empty:
        return
    df = df.head(max_rows)
    cols   = list(df.columns)
    page_w = pdf.w - 2 * pdf.l_margin
    col_w  = page_w / len(cols)

    pdf.set_fill_color(52, 73, 94); pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8)
    for col in cols:
        pdf.cell(col_w, 8, _safe_pdf_text(col), border=1, align="C", fill=True)
    pdf.ln()

    pdf.set_text_color(0, 0, 0); pdf.set_font("Helvetica", "", 8)
    for i, row in df.iterrows():
        fill = i % 2 == 0
        pdf.set_fill_color(245, 245, 245) if fill else pdf.set_fill_color(255, 255, 255)
        for col in cols:
            val = row[col] if pd.notna(row[col]) else ""
            pdf.cell(col_w, 7, _safe_pdf_text(val), border=1, align="C", fill=fill)
        pdf.ln()
    pdf.ln(3)


def _generate_bus_report_pdf(bus_number: str, label: str,
                              full: dict, fuel: str, fuel_avg: float, unit: str,
                              price: float, price_unit: str, expected_fuel_cost: float,
                              data_note, salary_savings: float, final_bachat: float,
                              maint_df: pd.DataFrame, sal_df: pd.DataFrame) -> bytes:
    """Poora Bus Report (Summary + Diesel + Payment + Expenses/Salary +
    Final Bachat + Maintenance + Driver Salary records) ek single PDF me."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=12)

    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, _safe_pdf_text(f"Bus Report - {bus_number}"), ln=True, align="C")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 7, _safe_pdf_text(label), ln=True, align="C")
    pdf.ln(4)

    _pdf_kv_section(pdf, "Summary", [
        ("Present Days", f"{full['present_days']}"),
        ("On Leave", f"{full['leave_days']}"),
        ("Actual KM", f"{full['actual_km']:,.0f}"),
        ("Efficiency", f"{full['efficiency']}%"),
    ])

    diesel_pairs = [
        (f"Total {fuel}", f"{full['diesel']:.2f} L ({full['diesel_days']} din)"),
        ("Total Cost", f"Rs {full['diesel_cost']:,.0f}"),
        ("Avg (Diesel KM basis)", f"{full['avg_diesel_km']:.2f} km/L"),
        ("Avg (Actual KM basis)", f"{full['avg_actual_km']:.2f} km/L"),
        (f"Expected {fuel} Cost", f"Rs {expected_fuel_cost:,.0f} (@ {fuel_avg} {unit}, Rs {price:.2f}/{price_unit})"),
    ]
    if data_note:
        diesel_pairs.append(("Mileage Source", data_note.replace("📊 ", "").replace("⏳ ", "")))
    _pdf_kv_section(pdf, f"{fuel}", diesel_pairs)

    pay_pairs = [
        ("Income", f"Rs {full['income']:,.0f}"),
        ("Final Payment", f"Rs {full['final_payment']:,.0f} ({int(full['tax_pct']*100)}% tax + fixed deduction + KM shortfall minus)"),
    ]
    if full.get("fuel_deducted", 0) > 0:
        pay_pairs.append(("Final Payment after Diesel", f"Rs {full['final_payment'] - full['fuel_deducted']:,.0f} (Vehicle Records)"))
    if full.get("divyanjan", 0) > 0:
        pay_pairs.append(("Divyanjan (-)", f"Rs {full['divyanjan']:,.0f}"))
    if full.get("lf_cut", 0) > 0:
        pay_pairs.append(("75% LF cut", f"Rs {full['lf_cut']:,.0f}"))
    if full.get("adj_add", 0) > 0 or full.get("adj_rec", 0) > 0:
        pay_pairs.append(("Refund/Payback - Recovery", f"Rs {full.get('adj_add', 0) - full.get('adj_rec', 0):,.0f}"))
    if full.get("leave_ded", 0) > 0:
        pay_pairs.append(("Leave deduction (-)", f"Rs {full['leave_ded']:,.0f}"))
    _pdf_kv_section(pdf, "Payment", pay_pairs)

    _pdf_kv_section(pdf, "Expenses & Driver Salary", [
        ("Vehicle Expenses", f"Rs {full['expenses']:,.0f}"),
        ("Driver Salary Paid", f"Rs {full['salary_paid']:,.0f}"),
        ("Expected Driver Salary", f"Rs {full['expected_salary']:,.0f}"),
        ("Salary Savings (Expected - Paid)", f"Rs {salary_savings:,.0f}"),
    ])

    pdf.set_font("Helvetica", "B", 12)
    pdf.set_fill_color(201, 162, 39)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 10, _safe_pdf_text(f"Final Bachat: Rs {final_bachat:,.0f}"), ln=True, align="C", fill=True)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(4)

    if not maint_df.empty:
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(139, 58, 58)
        pdf.cell(0, 8, _safe_pdf_text("Maintenance Records (this period)"), ln=True)
        pdf.set_text_color(0, 0, 0)
        _pdf_data_table(pdf, maint_df.drop(columns=["id"], errors="ignore").reset_index(drop=True))

    if not sal_df.empty:
        show_sal = sal_df.drop(columns=["id", "Updated By"], errors="ignore").copy()
        show_sal["Date"] = pd.to_datetime(show_sal["Date"]).dt.strftime("%Y-%m-%d")
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(139, 58, 58)
        pdf.cell(0, 8, _safe_pdf_text("Driver Salary Records (this period)"), ln=True)
        pdf.set_text_color(0, 0, 0)
        _pdf_data_table(pdf, show_sal.reset_index(drop=True))

    return bytes(pdf.output())


# ══════════════════════════════════════════════
# 📊 ALL BUSES OVERVIEW — saari accessible buses ka payment, expense aur
# bachat ek jagah. Har bus ke liye wahi _compute_period_metrics aur wahi
# Final Bachat formula use hota hai jo single-bus report me hai.
#   Bachat = Final Payment − (Fuel + Vehicle Expenses + Other Expense + Driver Salary)
# Fuel: "Expected" (Actual KM ÷ Avg × price) ya "Actual" (asli fills) — radio se chuno.
# Driver Salary: "Expected" ya "Paid" — alag radio se chuno.
# Kharche wale columns editable hain (what-if / adjustment) — edits sirf
# is page ke table, charts aur PDF me lagte hain, DB me save nahi hote
# (jab tak 💾 Save edits na dabao — wo bhi sirf Half-month / Monthly me).
# Buses multiselect se chuno — hati hui bus ka data kahin nahi dikhta.
# ══════════════════════════════════════════════
# DB column (bus_report_adjustments) -> table column
_ADJ_MAP = {
    "fuel_cost": "Fuel Cost", "vehicle_expenses": "Vehicle Expenses", "other_expense": "Other Expense",
    "driver_salary_expected": "Driver Salary (Expected)", "driver_salary_paid": "Driver Salary (Paid)",
}
_EDIT_COLS = ["Fuel Cost", "Vehicle Expenses", "Other Expense",
              "Driver Salary (Expected)", "Driver Salary (Paid)"]

# Concise display names — Final Table, editor aur PDF me same (width kam karne ke liye)
_PDF_SHORT = {
    "Present Days": "Days", "Actual KM": "KM", "Final Payment": "Final Pay",
    "Fuel Cost": "Fuel", "Fuel Cost (Expected)": "Fuel (Exp)", "Payment - Fuel": "Pay-Fuel",
    "Vehicle Expenses": "Veh Exp", "Other Expense": "Other",
    "Driver Salary (Expected)": "Salary (Exp)", "Driver Salary (Paid)": "Salary (Paid)",
    "Total Expense": "Total Exp",
}


def _expected_fuel_for_bus(bus, m, from_date, to_date, use_dd=False):
    """Single Bus page jaisa hi: (Actual KM ÷ Avg) × price. Price period ki fills se,
    warna pichle 90 din ki last fill ka rate. use_dd=True par avg data-driven estimate se aata hai."""
    fuel = fuel_label(bus)
    is_cng = "CNG" in fuel
    ftype = "cng" if is_cng else "diesel"
    fr = _retry(get_vehicle_fuel_rate, bus)
    avg = float(fr.get("cng_rate", 5.0) if is_cng else fr.get("diesel_rate", 5.5))

    if m["diesel"] > 0:
        price = m["diesel_cost"] / m["diesel"]
    else:
        recent = _retry(get_fuel_fills, bus, str((pd.Timestamp(from_date) - pd.Timedelta(days=90)).date()), to_date)
        rates = pd.to_numeric(recent["Rate"], errors="coerce").dropna() if not recent.empty else []
        price = float(rates.iloc[-1]) if len(rates) else 0.0

    if use_dd:
        est = estimate_bus_mileage(_retry(get_vehicle_records, bus), _retry(get_all_fuel_fills, bus), fuel_type=ftype)
        avg = expected_diesel_cost(est, m["actual_km"], price, fuel_type=ftype)["avg_kmpl"]
    return (m["actual_km"] / avg) * price if avg > 0 else 0.0


def _all_bus_row(bus, segs, from_date, to_date, use_dd, rate_cache):
    """All Buses table ki ek bus ki row (selected report type ke saare segments jod ke).
    None = is range me is bus ka record nahi."""
    all_vr = _retry(get_vehicle_records, bus)
    if all_vr.empty:
        return None
    fills = _retry(get_fuel_fills, bus, from_date, to_date)
    exp = _retry(_expenses_for_range, bus, from_date, to_date)
    sal = _retry(get_driver_salary, bus_number=bus)
    per_seg = _metrics_for_segments(bus, segs, all_vr, fills, exp, sal, None, rate_cache)
    if not per_seg:
        return None
    m = _sum_metrics([x for _, x in per_seg])
    return {
        "Bus": bus,
        "Present Days": m["present_days"],
        "Actual KM": round(m["actual_km"]),
        "Income": round(m["income"]),
        "Final Payment": round(m["final_payment"]),
        "Fuel Cost": round(m["diesel_cost"]),
        "Fuel Cost (Expected)": round(_expected_fuel_for_bus(bus, m, from_date, to_date, use_dd)),
        "Vehicle Expenses": round(m["expenses"]),
        "Other Expense": 0,
        "Driver Salary (Expected)": round(m["expected_salary"]),
        "Driver Salary (Paid)": round(m["salary_paid"]),
    }


def _with_total_row(df: pd.DataFrame) -> pd.DataFrame:
    tot = df.drop(columns=["Bus"]).sum()
    out = df.reset_index(drop=True).copy()
    out.loc[len(out)] = ["TOTAL"] + [tot[c] for c in out.columns[1:]]
    return out


def _fmt_num_table(df: pd.DataFrame) -> pd.DataFrame:
    """Numbers ko comma-format me convert (Vehicle Records table jaisa look)."""
    out = df.copy()
    for col in out.columns:
        if col != "Bus":
            out[col] = out[col].map(lambda v: f"{v:,.0f}")
    return out


def _chart_insights(ch: pd.DataFrame, sal_col: str, salary_basis: str, tot: pd.Series) -> list:
    """Har chart ke neeche dikhne wali auto-explanation (6 lines, chart ke order me).
    Data se hi banti hai — DB me save karne ki zaroorat nahi."""
    rs = lambda v: f"Rs {v:,.0f}"
    pct = lambda a, b: (a / b * 100) if b else 0.0
    fp_t, te, bt = tot["Final Payment"], tot["Total Expense"], tot["Bachat"]
    best, worst = ch["Bachat"].idxmax(), ch["Bachat"].idxmin()
    out = []

    out.append(f"Total Final Payment {rs(fp_t)} me se {rs(te)} kharcha hua aur bachat {rs(bt)} ({pct(bt, fp_t):.1f}%) rahi. "
               f"Sabse zyada bachat bus {best} ({rs(ch['Bachat'][best])}), sabse kam bus {worst} ({rs(ch['Bachat'][worst])}).")

    cats = {"Fuel": tot["Fuel Cost"], "Vehicle Expenses": tot["Vehicle Expenses"],
            "Other Expense": tot["Other Expense"], f"Driver Salary ({salary_basis})": tot[sal_col]}
    top_cat = max(cats, key=cats.get)
    top_bus = ch["Total Expense"].idxmax()
    out.append(f"Sabse bada kharcha {top_cat} hai: {rs(cats[top_cat])} ({pct(cats[top_cat], te):.0f}% of total expense). "
               f"Sabse zyada total kharcha bus {top_bus} ki hai ({rs(ch['Total Expense'][top_bus])}).")

    pos, n = int((ch["Bachat"] >= 0).sum()), len(ch)
    neg = ch.index[ch["Bachat"] < 0].astype(str).tolist()
    out.append(f"{n} me se {pos} buses bachat me hain. " + (f"Loss me: {', '.join(neg)}." if neg else "Koi bus loss me nahi hai."))

    out.append("Expense ka hissa: " + ", ".join(f"{k} {pct(v, te):.0f}%" for k, v in cats.items() if v > 0) + ".")

    km_t = tot["Actual KM"]
    km = ch["Actual KM"].where(ch["Actual KM"] > 0)
    bpk = (ch["Bachat"] / km).dropna()
    s5 = (f"Overall: income {rs(tot['Income'] / km_t)}/km, expense {rs(te / km_t)}/km, bachat {rs(bt / km_t)}/km "
          f"(bachat Final Payment se banti hai, income se nahi, isliye income - expense = bachat nahi hota). "
          if km_t else "")
    if not bpk.empty:
        s5 += f"Best bachat/km bus {bpk.idxmax()} (Rs {bpk.max():,.1f}), sabse kam bus {bpk.idxmin()} (Rs {bpk.min():,.1f})."
    out.append(s5)

    fp = ch["Final Payment"].where(ch["Final Payment"] > 0)
    bp = (ch["Bachat"] / fp * 100).dropna()
    s6 = f"Overall bachat Final Payment ka {pct(bt, fp_t):.1f}% hai. "
    if not bp.empty:
        s6 += f"Sabse high bus {bp.idxmax()} ({bp.max():.1f}%), sabse low bus {bp.idxmin()} ({bp.min():.1f}%)."
    out.append(s6)
    return out


def _bus_condition_cards(df: pd.DataFrame, sal_col: str, salary_basis: str, tot: pd.Series,
                         fuel_basis: str = "Actual"):
    """Har bus ke liye per-KM / per-day metric cards + auto 'condition' line."""
    st.markdown("#### 🚌 Bus-wise Per KM Analysis")
    rs2 = lambda v: f"₹{v:,.2f}"
    rs0 = lambda v: f"₹{v:,.0f}"

    fleet_km = tot["Actual KM"]
    fleet_bpk = tot["Bachat"] / fleet_km if fleet_km else 0
    fleet_epk = tot["Total Expense"] / fleet_km if fleet_km else 0

    d = df[df["Actual KM"] > 0].copy()
    if d.empty:
        st.caption("Kisi bus ka KM nahi hai, per-KM analysis nahi ban sakta.")
        return
    d["bpk"] = d["Bachat"] / d["Actual KM"]
    d["rank"] = d["bpk"].rank(ascending=False, method="min").astype(int)

    for _, r in d.iterrows():
        km, days, fp, inc = r["Actual KM"], max(r["Present Days"], 1), r["Final Payment"], r["Income"]
        sal = r[sal_col]
        bachat, bpk = r["Bachat"], r["bpk"]
        bpct = (bachat / fp * 100) if fp else 0

        # ── status + condition notes ──
        if bachat < 0:
            status = "🔴 Loss"
        elif bpk < fleet_bpk * 0.75:
            status = "🟠 Average se neeche"
        elif bpk > fleet_bpk * 1.25:
            status = "🟢 Best"
        else:
            status = "🟡 Average"

        notes = [f"Fleet avg bachat/km {rs2(fleet_bpk)} ke muqable is bus ka {rs2(bpk)} hai "
                 f"(rank {r['rank']}/{len(d)})."]
        if r["Total Expense"] / km > fleet_epk * 1.2:
            notes.append(f"Expense/km ({rs2(r['Total Expense']/km)}) fleet avg ({rs2(fleet_epk)}) se zyada hai.")
        top = max({"Fuel": r["Fuel Cost"], "Vehicle Exp": r["Vehicle Expenses"],
                   "Salary": sal, "Other": r["Other Expense"]}.items(), key=lambda x: x[1])
        if r["Total Expense"] > 0:
            notes.append(f"Sabse bada kharcha {top[0]} ({top[1] / r['Total Expense'] * 100:.0f}%).")
        if days < 10:
            notes.append(f"⚠️ Sirf {int(days)} din chali — numbers reliable nahi.")
        if r["Fuel Cost"] == 0:
            notes.append("⚠️ Fuel cost 0 hai (fill data nahi?) — bachat zyada dikh rahi hogi.")
        if r["Vehicle Expenses"] == 0:
            notes.append("ℹ️ Vehicle expense 0 hai.")

        with st.expander(f"🚌 Bus {r['Bus']} — {status}  ·  Bachat {rs0(bachat)}", expanded=True):
            t1, t2, t3, t4 = st.columns(4)
            with t1: _metric_card("🛣️ Total KM", f"{km:,.0f}", sublabel=f"{int(r['Present Days'])} din chali")
            with t2: _metric_card("💵 Income", rs0(inc))
            with t3: _metric_card("💰 Final Payment", rs0(fp), sublabel=f"Income ka {fp / inc * 100:.0f}%" if inc else "")
            with t4: _metric_card(f"⛽ Diesel / Fuel ({fuel_basis})", rs0(r["Fuel Cost"]),
                                  sublabel=f"Final Pay − Fuel = {rs0(fp - r['Fuel Cost'])}")

            a, b, c, e = st.columns(4)
            with a: _metric_card("💵 Income / KM", rs2(inc / km))
            with b: _metric_card("💰 Final Pay / KM", rs2(fp / km))
            with c: _metric_card("🧾 Expense / KM", rs2(r["Total Expense"] / km))
            with e: _metric_card("✅ Bachat / KM", rs2(bpk), sublabel=f"Fleet avg {rs2(fleet_bpk)}")

            f1, f2, f3, f4 = st.columns(4)
            with f1: _metric_card(f"⛽ Fuel / KM ({fuel_basis})", rs2(r["Fuel Cost"] / km))
            with f2: _metric_card("🔧 Veh Exp / KM", rs2(r["Vehicle Expenses"] / km))
            with f3: _metric_card(f"👤 Salary / KM ({salary_basis})", rs2(sal / km))
            with f4: _metric_card("📊 Bachat %", f"{bpct:.1f}%", sublabel="of Final Payment")

            g1, g2, g3, g4 = st.columns(4)
            with g1: _metric_card("🛣️ KM / Day", f"{km / days:,.0f}")
            with g2: _metric_card("💵 Income / Day", rs0(inc / days))
            with g3: _metric_card("✅ Bachat / Day", rs0(bachat / days))
            with g4: _metric_card(f"⛽ Fuel / Day ({fuel_basis})", rs0(r["Fuel Cost"] / days))

            st.caption(" ".join(notes))


def _extra_charts(df: pd.DataFrame, sal_col: str, salary_basis: str, fuel_basis: str):
    """Ratio + per-KM + per-day charts (bus-wise), har chart ke neeche auto-insight.
    Sab kuch edited/selected-basis wale df se banta hai."""
    st.markdown("#### 📊 Ratio & Per-KM Charts")
    ch = df.set_index("Bus")
    km   = ch["Actual KM"].where(ch["Actual KM"] > 0)
    days = ch["Present Days"].where(ch["Present Days"] > 0)
    inc  = ch["Income"].where(ch["Income"] > 0)
    fp   = ch["Final Payment"].where(ch["Final Payment"] > 0)
    fuel = ch["Fuel Cost"].where(ch["Fuel Cost"] > 0)

    rs0 = lambda v: f"₹{v:,.0f}"
    rs2 = lambda v: f"₹{v:,.2f}"

    def hi_lo(s, fmt):
        s = s.dropna()
        if s.empty:
            return "Data nahi hai."
        return f"Sabse zyada bus {s.idxmax()} ({fmt(s.max())}), sabse kam bus {s.idxmin()} ({fmt(s.min())})."

    fuel_note = ""
    zero_fuel = ch.index[ch["Fuel Cost"] <= 0].astype(str).tolist()
    if zero_fuel:
        fuel_note = f" ⚠️ Fuel 0 hai: {', '.join(zero_fuel)} — in buses ka fuel ratio reliable nahi."

    # ── Row 1: KM aur KM/Day ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Total KM (bus-wise)**")
        st.bar_chart(ch[["Actual KM"]])
        st.caption(hi_lo(ch["Actual KM"], lambda v: f"{v:,.0f} km"))
    with b:
        st.markdown("**KM / Day (bus-wise)**")
        kmd = (ch["Actual KM"] / days).fillna(0).round(0)
        st.bar_chart(pd.DataFrame({"KM / Day": kmd}))
        st.caption(hi_lo(kmd.where(kmd > 0), lambda v: f"{v:,.0f} km/din"))

    # ── Row 2: Income vs Final Payment, Final Pay % of Income ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Income vs Final Payment**")
        st.bar_chart(ch[["Income", "Final Payment"]], stack=False)
        gap = (ch["Income"] - ch["Final Payment"]).sum()
        st.caption(f"Income se Final Payment tak total {rs0(gap)} kat jaata hai (tax + deduction + slab).")
    with b:
        st.markdown("**Final Payment % of Income**")
        fpi = (fp / inc * 100).fillna(0).round(1)
        st.bar_chart(pd.DataFrame({"Final Pay % of Income": fpi}))
        st.caption(hi_lo(fpi.where(fpi > 0), lambda v: f"{v:.1f}%"))

    # ── Row 3: Final Payment vs Fuel, Fuel % of Final Payment ──
    a, b = st.columns(2)
    with a:
        st.markdown(f"**Final Payment vs Fuel ({fuel_basis})**")
        st.bar_chart(ch[["Final Payment", "Fuel Cost"]], stack=False)
        st.caption(f"Total Final Payment {rs0(ch['Final Payment'].sum())} me fuel {rs0(ch['Fuel Cost'].sum())} gaya.{fuel_note}")
    with b:
        st.markdown(f"**Fuel % of Final Payment ({fuel_basis})**")
        fpct = (fuel / fp * 100).fillna(0).round(1)
        st.bar_chart(pd.DataFrame({"Fuel % of Final Pay": fpct}))
        st.caption(hi_lo(fpct.where(fpct > 0), lambda v: f"{v:.1f}%") + " Jitna kam utna better.")

    # ── Row 4: Payment ÷ Fuel ratio, Fuel / KM ──
    a, b = st.columns(2)
    with a:
        st.markdown(f"**Payment ÷ Fuel ratio (x) ({fuel_basis})**")
        ratio = (fp / fuel).fillna(0).round(2)
        st.bar_chart(pd.DataFrame({"Final Pay ÷ Fuel": ratio}))
        st.caption("Har ₹1 fuel pe kitna Final Payment mila. " + hi_lo(ratio.where(ratio > 0), lambda v: f"{v:.2f}x") + " Jitna zyada utna better.")
    with b:
        st.markdown(f"**Fuel / KM (₹/km) ({fuel_basis})**")
        fpk = (ch["Fuel Cost"] / km).fillna(0).round(2)
        st.bar_chart(pd.DataFrame({"Fuel / KM": fpk}))
        st.caption(hi_lo(fpk.where(fpk > 0), rs2) + " Jitna kam utna better.")

    # ── Row 5: Final Pay/KM vs Expense/KM, cost structure per KM ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Final Pay / KM vs Expense / KM (₹/km)**")
        pe = pd.DataFrame({
            "Final Pay / KM": ch["Final Payment"] / km,
            "Expense / KM": ch["Total Expense"] / km,
        }).fillna(0).round(2)
        st.bar_chart(pe, stack=False)
        st.caption("Final Pay / KM − Expense / KM = Bachat / KM. " + hi_lo(pe["Final Pay / KM"].where(pe["Final Pay / KM"] > 0), rs2).replace("Sabse zyada", "Best payment/km:").replace(", sabse kam", ", kam"))
    with b:
        st.markdown(f"**Kharcha per KM — kahan ja raha hai (₹/km)**")
        cost = pd.DataFrame({
            f"Fuel ({fuel_basis})": ch["Fuel Cost"] / km,
            "Vehicle Exp": ch["Vehicle Expenses"] / km,
            "Other": ch["Other Expense"] / km,
            f"Salary ({salary_basis})": ch[sal_col] / km,
        }).fillna(0).round(2)
        st.bar_chart(cost)
        tot_pk = cost.sum(axis=1).where(cost.sum(axis=1) > 0)
        st.caption("Stacked = total expense/km. " + hi_lo(tot_pk, rs2) + " (zyada = mehnga bus).")

    # ── Row 6: Bachat/Day, Income/Day ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Bachat / Day (₹)**")
        bpd = (ch["Bachat"] / days).fillna(0).round(0)
        st.bar_chart(pd.DataFrame({"Bachat / Day": bpd}))
        st.caption(hi_lo(bpd.where(days.notna()), rs0))
    with b:
        st.markdown("**Income / Day (₹)**")
        ipd = (ch["Income"] / days).fillna(0).round(0)
        st.bar_chart(pd.DataFrame({"Income / Day": ipd}))
        st.caption(hi_lo(ipd.where(ipd > 0), rs0))


def _combined_charts(df: pd.DataFrame, sal_col: str, salary_basis: str, fuel_basis: str, tot: pd.Series):
    """Combined (multi-metric, dual-axis) + alag-alag type ke charts: combo, bubble, 100% stacked,
    heatmap, waterfall, donut, line, pareto, area, diverging bar, quadrant scatter.
    Altair se bante hain; har chart ke neeche auto-insight."""
    st.markdown("#### 🧩 Combined & Advanced Charts")
    H = 300
    fuel_lbl, sal_lbl = f"Fuel ({fuel_basis})", f"Salary ({salary_basis})"
    rs0 = lambda v: f"₹{v:,.0f}"
    rs2 = lambda v: f"₹{v:,.2f}"
    TXT = "#DDDDDD"

    d = df.copy()
    d["Bus"] = d["Bus"].astype(str)
    km = d["Actual KM"].where(d["Actual KM"] > 0)
    fp = d["Final Payment"].where(d["Final Payment"] > 0)
    d["Bachat %"] = (d["Bachat"] / fp * 100).fillna(0).round(1)
    d["Income/KM"] = (d["Income"] / km).fillna(0).round(2)
    d["Final Pay/KM"] = (d["Final Payment"] / km).fillna(0).round(2)
    d["Expense/KM"] = (d["Total Expense"] / km).fillna(0).round(2)
    d["Bachat/KM"] = (d["Bachat"] / km).fillna(0).round(2)
    d["Fuel/KM"] = (d["Fuel Cost"] / km).fillna(0).round(2)
    d["VehExp/KM"] = (d["Vehicle Expenses"] / km).fillna(0).round(2)
    d["Salary/KM"] = (d[sal_col] / km).fillna(0).round(2)
    order = d["Bus"].tolist()
    dk = d[d["Actual KM"] > 0]                      # scatter/quadrant ke liye sirf chalne wali buses
    fleet_bpk = (tot["Bachat"] / tot["Actual KM"]) if tot["Actual KM"] else 0.0
    fleet_fpk = (tot["Fuel Cost"] / tot["Actual KM"]) if tot["Actual KM"] else 0.0

    def best_worst(col, fmt, higher_better=True):
        s = d.set_index("Bus")[col]
        s = s[d.set_index("Bus")["Actual KM"] > 0] if col.endswith("/KM") else s
        if s.empty:
            return "Data nahi hai."
        hi, lo = s.idxmax(), s.idxmin()
        b, w = (hi, lo) if higher_better else (lo, hi)
        return f"Best bus {b} ({fmt(s[b])}), sabse weak bus {w} ({fmt(s[w])})."

    # ── 1) COMBO: bars (Payment / Expense / Bachat) + line (Bachat %) dual-axis ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Combo: Payment / Expense / Bachat (bars) + Bachat % (line)**")
        m = d.melt(id_vars="Bus", value_vars=["Final Payment", "Total Expense", "Bachat"],
                   var_name="Metric", value_name="Amount")
        bars = alt.Chart(m).mark_bar().encode(
            x=alt.X("Bus:N", sort=order, axis=alt.Axis(labelAngle=0)), xOffset="Metric:N",
            y=alt.Y("Amount:Q", title="₹"),
            color=alt.Color("Metric:N", scale=alt.Scale(domain=["Final Payment", "Total Expense", "Bachat"],
                                                       range=["#2E86AB", "#C0392B", "#27AE60"])),
            tooltip=["Bus", "Metric", alt.Tooltip("Amount:Q", format=",.0f")],
        )
        line = alt.Chart(d).mark_line(point=True, color="#F1C40F", strokeWidth=3).encode(
            x=alt.X("Bus:N", sort=order),
            y=alt.Y("Bachat %:Q", title="Bachat % (line)", axis=alt.Axis(orient="right")),
            tooltip=["Bus", "Bachat %"],
        )
        st.altair_chart(alt.layer(bars, line).resolve_scale(y="independent").properties(height=H), width='stretch')
        st.caption("Bars ₹ me (left axis), peeli line Bachat % (right axis). " + best_worst("Bachat %", lambda v: f"{v:.1f}%"))

    # ── 2) BUBBLE: KM vs Bachat, size = Final Payment ──
    with b:
        st.markdown("**Bubble: KM vs Bachat (size = Final Payment)**")
        if dk.empty:
            st.caption("Kisi bus ka KM nahi hai.")
        else:
            pts = alt.Chart(dk).mark_circle(opacity=0.8).encode(
                x=alt.X("Actual KM:Q", title="Actual KM"), y=alt.Y("Bachat:Q", title="Bachat ₹"),
                size=alt.Size("Final Payment:Q", legend=None, scale=alt.Scale(range=[300, 3000])),
                color=alt.Color("Bus:N"),
                tooltip=["Bus", alt.Tooltip("Actual KM:Q", format=",.0f"),
                         alt.Tooltip("Bachat:Q", format=",.0f"), alt.Tooltip("Final Payment:Q", format=",.0f")],
            )
            lbl = alt.Chart(dk).mark_text(dy=-4, color=TXT, fontWeight="bold").encode(
                x="Actual KM:Q", y="Bachat:Q", text="Bus:N")
            zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[4, 4], color="#C0392B").encode(y="y:Q")
            st.altair_chart((pts + lbl + zero).properties(height=H), width='stretch')
            st.caption("Right + upar = zyada KM aur zyada bachat (best). Bada bubble = bada Final Payment. Laal line ke neeche = loss.")

    # ── 3) 100% STACKED: expense mix per bus ──
    a, b = st.columns(2)
    with a:
        st.markdown("**100% Stacked: Expense mix (bus-wise)**")
        mix = d.melt(id_vars="Bus", value_vars=["Fuel Cost", "Vehicle Expenses", "Other Expense", sal_col],
                     var_name="Category", value_name="Amount")
        mix["Category"] = mix["Category"].replace({"Fuel Cost": fuel_lbl})
        st.altair_chart(
            alt.Chart(mix).mark_bar().encode(
                x=alt.X("Bus:N", sort=order, axis=alt.Axis(labelAngle=0)),
                y=alt.Y("Amount:Q", stack="normalize", axis=alt.Axis(format="%"), title="Expense share"),
                color="Category:N", tooltip=["Bus", "Category", alt.Tooltip("Amount:Q", format=",.0f")],
            ).properties(height=H), width='stretch')
        st.caption("Har bus ka kharcha 100% maan ke dikhaya: kis bus me fuel ka hissa zyada, kis me salary/vehicle expense ka.")

    # ── 4) HEATMAP: bus × per-KM metrics ──
    with b:
        st.markdown("**Heatmap: Bus × per-KM metrics (₹/km)**")
        hcols = ["Income/KM", "Final Pay/KM", "Expense/KM", "Fuel/KM", "VehExp/KM", "Salary/KM", "Bachat/KM"]
        hm = d.melt(id_vars="Bus", value_vars=hcols, var_name="Metric", value_name="Value")
        hm["Norm"] = hm.groupby("Metric")["Value"].transform(
            lambda s: (s - s.min()) / (s.max() - s.min()) if s.max() > s.min() else 0.5)
        rect = alt.Chart(hm).mark_rect().encode(
            x=alt.X("Metric:N", sort=hcols, axis=alt.Axis(labelAngle=-30), title=None),
            y=alt.Y("Bus:N", sort=order, title=None),
            color=alt.Color("Norm:Q", scale=alt.Scale(scheme="teals"), legend=None),
            tooltip=["Bus", "Metric", alt.Tooltip("Value:Q", format=",.2f")],
        )
        txt = alt.Chart(hm).mark_text(fontSize=11).encode(
            x=alt.X("Metric:N", sort=hcols), y=alt.Y("Bus:N", sort=order), text=alt.Text("Value:Q", format=".2f"),
            color=alt.condition(alt.datum.Norm > 0.55, alt.value("white"), alt.value("black")),
        )
        st.altair_chart((rect + txt).properties(height=H), width='stretch')
        st.caption("Har column me sabse gehra rang = us metric me sabse zyada value. Ek nazar me bus-vs-bus compare.")

    # ── 5) WATERFALL: fleet Final Payment -> Bachat ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Waterfall: Final Payment → Bachat (fleet)**")
        run = float(tot["Final Payment"])
        steps = [("Final Payment", 0.0, run, "Total")]
        for nm, v in [(fuel_lbl, tot["Fuel Cost"]), ("Vehicle Exp", tot["Vehicle Expenses"]),
                      ("Other", tot["Other Expense"]), (sal_lbl, tot[sal_col])]:
            steps.append((nm, run - float(v), run, "Kharcha"))
            run -= float(v)
        steps.append(("Bachat", 0.0, run, "Total" if run >= 0 else "Loss"))
        wf = pd.DataFrame(steps, columns=["Step", "start", "end", "Type"])
        wf["Label"] = [rs0(abs(e - s)) for s, e in zip(wf["start"], wf["end"])]
        wf["top"] = wf[["start", "end"]].max(axis=1)
        wbar = alt.Chart(wf).mark_bar().encode(
            x=alt.X("Step:N", sort=wf["Step"].tolist(), axis=alt.Axis(labelAngle=-20), title=None),
            y=alt.Y("start:Q", title="₹"), y2="end:Q",
            color=alt.Color("Type:N", legend=None, scale=alt.Scale(domain=["Total", "Kharcha", "Loss"],
                                                                  range=["#27AE60", "#C0392B", "#7a1d1d"])),
            tooltip=["Step", "Label"],
        )
        wtxt = alt.Chart(wf).mark_text(dy=-8, color=TXT, fontSize=11).encode(
            x=alt.X("Step:N", sort=wf["Step"].tolist()), y="top:Q", text="Label:N")
        st.altair_chart((wbar + wtxt).properties(height=H), width='stretch')
        st.caption("Poori fleet ka Final Payment kaise ek ek kharche me kat ke Bachat bana.")

    # ── 6) DONUT: Final Payment ka batwara ──
    with b:
        st.markdown("**Donut: Final Payment ka batwara (fleet)**")
        parts = {fuel_lbl: tot["Fuel Cost"], "Vehicle Exp": tot["Vehicle Expenses"],
                 "Other": tot["Other Expense"], sal_lbl: tot[sal_col], "Bachat": max(tot["Bachat"], 0)}
        dn = pd.DataFrame({"Category": list(parts.keys()), "Amount": [float(v) for v in parts.values()]})
        dn = dn[dn["Amount"] > 0]
        if dn.empty:
            st.caption("Data nahi hai.")
        else:
            dn["Pct"] = (dn["Amount"] / dn["Amount"].sum() * 100).round(1)
            st.altair_chart(
                alt.Chart(dn).mark_arc(innerRadius=60).encode(
                    theta="Amount:Q", color="Category:N",
                    tooltip=["Category", alt.Tooltip("Amount:Q", format=",.0f"), "Pct"],
                ).properties(height=H), width='stretch')
            st.caption("Final Payment ka kitna % kahan gaya aur kitna bacha: " +
                       ", ".join(f"{r.Category} {r.Pct:.0f}%" for r in dn.itertuples()) + ".")

    # ── 7) LINE: ₹/km profile across buses ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Line: ₹/km profile (Income / Final Pay / Expense / Bachat)**")
        lm = d.melt(id_vars="Bus", value_vars=["Income/KM", "Final Pay/KM", "Expense/KM", "Bachat/KM"],
                    var_name="Metric", value_name="Rs_per_km")
        st.altair_chart(
            alt.Chart(lm).mark_line(point=True, strokeWidth=2.5).encode(
                x=alt.X("Bus:N", sort=order, axis=alt.Axis(labelAngle=0)),
                y=alt.Y("Rs_per_km:Q", title="₹ / km"), color="Metric:N",
                tooltip=["Bus", "Metric", alt.Tooltip("Rs_per_km:Q", format=",.2f")],
            ).properties(height=H), width='stretch')
        st.caption("Income/KM aur Expense/KM ke beech ka gap jitna bada, bachat/km utni achhi. " + best_worst("Bachat/KM", rs2))

    # ── 8) PARETO: bachat sorted + cumulative % ──
    with b:
        st.markdown("**Pareto: Bachat (bars) + Cumulative % (line)**")
        p = d[["Bus", "Bachat"]].sort_values("Bachat", ascending=False).reset_index(drop=True)
        pos_total = float(p["Bachat"].clip(lower=0).sum())
        if pos_total <= 0:
            st.caption("Kisi bus ki positive bachat nahi hai, Pareto nahi ban sakta.")
        else:
            p["Cum %"] = (p["Bachat"].clip(lower=0).cumsum() / pos_total * 100).round(1)
            porder = p["Bus"].tolist()
            pbar = alt.Chart(p).mark_bar().encode(
                x=alt.X("Bus:N", sort=porder, axis=alt.Axis(labelAngle=0)), y=alt.Y("Bachat:Q", title="Bachat ₹"),
                color=alt.condition(alt.datum.Bachat >= 0, alt.value("#27AE60"), alt.value("#C0392B")),
                tooltip=["Bus", alt.Tooltip("Bachat:Q", format=",.0f"), "Cum %"],
            )
            pline = alt.Chart(p).mark_line(point=True, color="#F1C40F", strokeWidth=3).encode(
                x=alt.X("Bus:N", sort=porder),
                y=alt.Y("Cum %:Q", title="Cumulative % (line)", scale=alt.Scale(domain=[0, 100]),
                        axis=alt.Axis(orient="right")),
            )
            st.altair_chart(alt.layer(pbar, pline).resolve_scale(y="independent").properties(height=H), width='stretch')
            top2 = p["Cum %"].iloc[min(1, len(p) - 1)]
            st.caption(f"Top {min(2, len(p))} buses hi total positive bachat ka {top2:.0f}% de rahi hain.")

    # ── 9) AREA: cumulative Final Payment vs Expense (KM ke order me) ──
    a, b = st.columns(2)
    with a:
        st.markdown("**Area: Cumulative Final Payment vs Expense (zyada KM → kam KM)**")
        s = d.sort_values("Actual KM", ascending=False).reset_index(drop=True)
        s["Cum Final Payment"] = s["Final Payment"].cumsum()
        s["Cum Expense"] = s["Total Expense"].cumsum()
        sorder = s["Bus"].tolist()
        am = s.melt(id_vars="Bus", value_vars=["Cum Final Payment", "Cum Expense"], var_name="Metric", value_name="Amount")
        st.altair_chart(
            alt.Chart(am).mark_area(opacity=0.55, line=True).encode(
                x=alt.X("Bus:N", sort=sorder, axis=alt.Axis(labelAngle=0)),
                y=alt.Y("Amount:Q", stack=None, title="₹ (cumulative)"),
                color=alt.Color("Metric:N", scale=alt.Scale(domain=["Cum Final Payment", "Cum Expense"],
                                                           range=["#2E86AB", "#C0392B"])),
                tooltip=["Bus", "Metric", alt.Tooltip("Amount:Q", format=",.0f")],
            ).properties(height=H), width='stretch')
        st.caption("Dono areas ke beech ka gap = ab tak ki jodi hui bachat. Buses KM ke ghatte order me hain.")

    # ── 10) DIVERGING: Bachat/KM vs fleet average ──
    with b:
        st.markdown("**Diverging: Bachat/KM − Fleet average**")
        dv = d[["Bus", "Bachat/KM", "Actual KM"]].copy()
        dv = dv[dv["Actual KM"] > 0]
        dv["Diff"] = (dv["Bachat/KM"] - fleet_bpk).round(2)
        if dv.empty:
            st.caption("Data nahi hai.")
        else:
            dbar = alt.Chart(dv).mark_bar().encode(
                x=alt.X("Bus:N", sort=order, axis=alt.Axis(labelAngle=0)), y=alt.Y("Diff:Q", title="₹/km vs fleet avg"),
                color=alt.condition(alt.datum.Diff >= 0, alt.value("#27AE60"), alt.value("#C0392B")),
                tooltip=["Bus", "Bachat/KM", "Diff"],
            )
            zr = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=TXT).encode(y="y:Q")
            st.altair_chart((dbar + zr).properties(height=H), width='stretch')
            st.caption(f"Fleet avg bachat/km {rs2(fleet_bpk)}. Hara = avg se upar, laal = avg se neeche.")

    # ── 11) QUADRANT: Fuel/KM vs Bachat/KM ──
    st.markdown(f"**Quadrant: {fuel_lbl}/KM vs Bachat/KM (lines = fleet average)**")
    if dk.empty:
        st.caption("Data nahi hai.")
    else:
        sc = alt.Chart(dk).mark_circle(size=260, opacity=0.85).encode(
            x=alt.X("Fuel/KM:Q", title=f"{fuel_lbl} ₹/km"), y=alt.Y("Bachat/KM:Q", title="Bachat ₹/km"),
            color="Bus:N", tooltip=["Bus", "Fuel/KM", "Bachat/KM", alt.Tooltip("Final Payment:Q", format=",.0f")],
        )
        lb = alt.Chart(dk).mark_text(dy=-16, color=TXT, fontWeight="bold").encode(x="Fuel/KM:Q", y="Bachat/KM:Q", text="Bus:N")
        vr_ = alt.Chart(pd.DataFrame({"x": [fleet_fpk]})).mark_rule(strokeDash=[5, 5], color="#999").encode(x="x:Q")
        hr_ = alt.Chart(pd.DataFrame({"y": [fleet_bpk]})).mark_rule(strokeDash=[5, 5], color="#999").encode(y="y:Q")
        st.altair_chart((sc + lb + vr_ + hr_).properties(height=H + 40), width='stretch')
        st.caption("Upar-left = kam fuel/km aur zyada bachat/km (best). Neeche-right = mehnga fuel aur kam bachat (dhyan do).")


def _build_chart_images(ch: pd.DataFrame, sal_col: str, salary_basis: str, tot: pd.Series) -> list:
    """All Buses ke 6 charts ko matplotlib se PNG bytes me banata hai
    (PDF me embed karne ke liye). matplotlib install na ho to [] return."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return []

    def _png(fig):
        buf = io.BytesIO()
        fig.tight_layout()
        fig.savefig(buf, format="png", dpi=150)
        plt.close(fig)
        return buf.getvalue()

    def _bars(title, frame, colors, stacked=False):
        fig, ax = plt.subplots(figsize=(6.4, 3.2))
        frame.plot(kind="bar", ax=ax, color=colors, width=0.8, rot=0, stacked=stacked)
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("")
        ax.axhline(0, color="black", linewidth=0.6)
        ax.legend(fontsize=7)
        return _png(fig)

    km = ch["Actual KM"].where(ch["Actual KM"] > 0)
    fp = ch["Final Payment"].where(ch["Final Payment"] > 0)
    imgs = []

    imgs.append(_bars("Payment vs Expense vs Bachat", ch[["Final Payment", "Total Expense", "Bachat"]],
                      ["#2E86AB", "#C0392B", "#27AE60"]))
    imgs.append(_bars("Expense breakdown (bus-wise)",
                      ch[["Fuel Cost", "Vehicle Expenses", "Other Expense", sal_col]],
                      ["#E67E22", "#8E44AD", "#7F8C8D", "#2980B9"], stacked=True))

    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    vals = ch["Bachat"]
    ax.bar(ch.index.astype(str), vals, color=["#27AE60" if v >= 0 else "#C0392B" for v in vals])
    ax.axhline(0, color="black", linewidth=0.6)
    ax.set_title("Bachat (bus-wise)", fontsize=10)
    imgs.append(_png(fig))

    split = {
        "Fuel": tot["Fuel Cost"], "Vehicle Expenses": tot["Vehicle Expenses"],
        "Other Expense": tot["Other Expense"], f"Driver Salary ({salary_basis})": tot[sal_col],
    }
    split = {k: v for k, v in split.items() if v > 0}
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    if split:
        ax.pie(list(split.values()), labels=list(split.keys()), autopct="%1.0f%%",
               wedgeprops=dict(width=0.45), textprops={"fontsize": 7})
    ax.set_title("Total expense split", fontsize=10)
    imgs.append(_png(fig))

    perkm = pd.DataFrame({
        "Income/KM": ch["Income"] / km, "Expense/KM": ch["Total Expense"] / km, "Bachat/KM": ch["Bachat"] / km,
    }).fillna(0)
    imgs.append(_bars("Per KM: Income / Expense / Bachat (Rs/km)", perkm, ["#2E86AB", "#C0392B", "#27AE60"]))

    pct = (ch["Bachat"] / fp * 100).fillna(0)
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    ax.bar(ch.index.astype(str), pct, color=["#27AE60" if v >= 0 else "#C0392B" for v in pct])
    ax.axhline(0, color="black", linewidth=0.6)
    ax.set_title("Bachat % of Final Payment", fontsize=10)
    imgs.append(_png(fig))
    return imgs


def _generate_all_buses_pdf(show_df: pd.DataFrame, label: str,
                            tot: pd.Series, salary_basis: str, chart_imgs: list = None, insights: list = None,
                            fuel_basis: str = "Actual") -> bytes:
    """All Buses ka summary + final table + saare charts ek landscape PDF me."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=10)

    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 9, _safe_pdf_text("All Buses Report"), ln=True, align="C")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 7, _safe_pdf_text(label), ln=True, align="C")
    pdf.ln(3)

    _pdf_kv_section(pdf, "Summary", [
        ("Total KM", f"{tot['Actual KM']:,.0f}"),
        ("Total Final Payment", f"Rs {tot['Final Payment']:,.0f}"),
        ("Total Expense", f"Rs {tot['Total Expense']:,.0f}"),
        ("Total Bachat", f"Rs {tot['Bachat']:,.0f}"),
    ])

    cols = list(show_df.columns)
    first_w = 18
    other_w = (pdf.w - 2 * pdf.l_margin - first_w) / (len(cols) - 1)
    widths = [first_w] + [other_w] * (len(cols) - 1)

    pdf.set_fill_color(52, 73, 94); pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 7)
    for col, w in zip(cols, widths):
        pdf.cell(w, 8, _safe_pdf_text(_PDF_SHORT.get(col, col)), border=1, align="C", fill=True)
    pdf.ln()

    for i, row in show_df.reset_index(drop=True).iterrows():
        is_total = row["Bus"] == "TOTAL"
        pdf.set_font("Helvetica", "B" if is_total else "", 7.5)
        if is_total:
            pdf.set_fill_color(255, 243, 208)
        elif i % 2 == 0:
            pdf.set_fill_color(245, 245, 245)
        else:
            pdf.set_fill_color(255, 255, 255)
        for col, w in zip(cols, widths):
            v = row[col]
            txt = str(v) if col == "Bus" else f"{v:,.0f}"
            if col == "Bachat" and v < 0:
                pdf.set_text_color(200, 0, 0)
            else:
                pdf.set_text_color(0, 0, 0)
            pdf.cell(w, 7, _safe_pdf_text(txt), border=1, align="C", fill=True)
        pdf.ln()

    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(0, 6, _safe_pdf_text(
        f"Bachat = Final Payment - Total Expense (Fuel [{fuel_basis}] + Vehicle Exp + Other Exp + Driver Salary [{salary_basis}])"
    ), ln=True)

    if chart_imgs:
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 13)
        pdf.set_text_color(139, 58, 58)
        pdf.cell(0, 8, "Charts", ln=True)
        pdf.set_text_color(0, 0, 0)
        gap = 6
        note_h = 14
        cw = (pdf.w - 2 * pdf.l_margin - gap) / 2
        chh = cw * 0.5
        y = pdf.get_y() + 2
        for i, img in enumerate(chart_imgs):
            col = i % 2
            if col == 0:
                if i > 0:
                    y += chh + note_h + 3
                if y + chh + note_h > pdf.h - 10:
                    pdf.add_page()
                    y = pdf.t_margin
            x = pdf.l_margin + col * (cw + gap)
            pdf.image(io.BytesIO(img), x=x, y=y, w=cw)
            if insights and i < len(insights):
                pdf.set_xy(x, y + chh + 0.5)
                pdf.set_font("Helvetica", "I", 7)
                pdf.multi_cell(cw, 3.5, _safe_pdf_text(insights[i]))
    return bytes(pdf.output())


def _all_buses_view(accessible):
    sel = _report_selector("brall", "🔄 Load All", "brall_load")
    year, month, period = sel["year"], sel["month"], sel["period"]
    rtype, segs, label = sel["rtype"], sel["segs"], sel["label"]
    from_date, to_date, load = sel["from_date"], sel["to_date"], sel["load"]
    can_save = rtype in ("Half-month", "Monthly")   # saved edits DB me year/month/period se bante hain
    st.caption(f"📅 {label} · {from_date} → {to_date}")

    # ✅ Bus select / unselect — hati hui bus ka data table, cards, charts, PDF kahin nahi dikhega
    selected = st.multiselect(
        "🚌 Kaunsi buses dikhani hain? (jise hatana ho uska ✕ dabao)",
        options=list(accessible), default=list(accessible), key="brall_buses",
    )
    if not selected:
        st.info("Kam se kam ek bus chuno.")
        return

    # ✅ Expected fuel ke liye data-driven average (Single Bus page wale checkbox jaisa)
    use_dd = st.checkbox("📊 Expected fuel ke liye data-driven average use karo", value=False, key="brall_dd")

    if load:
        # naya load -> purane edits reset
        st.session_state["brall_ver"] = st.session_state.get("brall_ver", 0) + 1
    ver = st.session_state.get("brall_ver", 0)

    rules_sig = hash(tuple(sorted(_load_rules().items())))   # ✅ rules badlein to purana cache na dikhe
    # dkey = bus-wise data cache. date.today() key me hai kyunki chal rahe period ka tax roz badalta hai.
    # ✅ v6: Vehicle Records ke payment rules (user tax / divyanjan / 75% LF / statement items) ke baad ka cache — purana cache na dikhe.
    #    Vehicle Records me kuch badlo to yahan "🔄 Load All" dabao (cache naya ban jata hai).
    dkey = f"br_all6_{from_date}_{to_date}_{rules_sig}_{use_dd}_{date.today()}"
    ckey = f"{dkey}_{'|'.join(selected)}"          # editor key — selection badle to edits reset

    # ── Data fetch (bus-wise cache) — "Load All" par sab dobara, warna sirf nayi chuni hui buses ──
    if load or dkey not in st.session_state:
        st.session_state[dkey] = {}
    bus_cache = st.session_state[dkey]
    missing = [b for b in selected if b not in bus_cache]
    if missing:
        rate_cache = {}
        with st.spinner("Buses ka data load ho raha hai..."):
            for bus in missing:
                bus_cache[bus] = _all_bus_row(bus, segs, from_date, to_date, use_dd, rate_cache)

    rows = [bus_cache[b] for b in selected if bus_cache[b] is not None]
    skipped = [b for b in selected if bus_cache[b] is None]
    computed = pd.DataFrame(rows)
    if computed.empty:
        st.info("📭 Is period me chuni hui kisi bhi bus ka record nahi mila.")
        return

    # ── 💾 DB me saved edits (bus_report_adjustments) — sirf Half-month / Monthly me ──
    skey = f"{dkey}_saved"
    if not can_save:
        saved = {}
    else:
        if load or skey not in st.session_state:
            try:
                st.session_state[skey] = _retry(get_bus_report_adjustments, year, month, period)
            except Exception as e:
                st.session_state[skey] = {}
                st.warning(f"Saved edits load nahi hue (table / RLS policy check karo): {e}")
        saved = st.session_state[skey]

    base = computed.copy()
    base[_EDIT_COLS + ["Fuel Cost (Expected)"]] = base[_EDIT_COLS + ["Fuel Cost (Expected)"]].astype(float)
    for bus, vals in saved.items():
        mask = base["Bus"] == bus
        for dbc, col in _ADJ_MAP.items():
            if dbc in vals:
                base.loc[mask, col] = vals[dbc]

    msg = st.session_state.pop("brall_msg", None)
    if msg:
        st.success(msg)

    # ── Fuel aur Driver Salary ke liye alag-alag radio ──
    r1, r2 = st.columns(2)
    with r1:
        fuel_basis = st.radio("Bachat me fuel kaunsa count ho?", ["Expected", "Actual"],
                              horizontal=True, key="brall_fuelbasis")
    with r2:
        salary_basis = st.radio("Bachat me driver salary kaunsi count ho?", ["Expected", "Paid"],
                                horizontal=True, key="brall_salbasis")
    sal_col = f"Driver Salary ({salary_basis})"

    st.markdown(f"#### 📊 All Buses — {label}")
    cards = st.container()   # cards neeche edit hone ke baad fill honge

    # ── ✏️ Editable kharche ──
    st.markdown("#### ✏️ Kharche edit karo")
    st.caption("Fuel, Vehicle Expenses, Other Expense aur Driver Salary cells edit karo — summary, final table, "
               "charts aur PDF sab isi ke hisaab se update honge. Permanent rakhne ke liye 💾 Save edits dabao. "
               "(Vehicle Expenses me installment/insurance jaise recurring kharche apne periods me baante hue hain.) "
               "Fuel (Exp) sirf dekhne ke liye hai — fuel radio 'Expected' ho to bachat me wahi count hota hai, "
               "'Actual' ho to editable Fuel cell count hota hai.")
    if not can_save:
        st.caption("ℹ️ Quarterly / Half-yearly / Yearly me edits sirf is page pe lagte hain (what-if). "
                   "DB me Save sirf Half-month ya Monthly report me hota hai.")
    if saved:
        st.caption(
            f"💾 Saved edits lage hue hain: {', '.join(saved.keys())}. Saved row ki values calculated values ko "
            f"override karti hain — kisi bus ka asli expense/salary bhar diya ho aur yahan apne aap change na ho, "
            f"to us row ka **↩️ Reset** tick karke **'Tick kiye rows reset'** dabao (us bus ke saved edits hat jayenge, "
            f"calculated values wapas). Reset se page ke unsaved edits bhi undo ho jaate hain, to pehle Save kar lo."
        )
    btn_row = st.container()

    # 💾 = is bus ka saved edit laga hua hai; ↩️ Reset = tick karke us row ke edits hatao
    # (base me "Fuel Cost (Expected)" pehle se "Fuel Cost" ke theek baad hai)
    editor_in = base.copy()
    editor_in.insert(1, "Saved", ["💾" if b in saved else "" for b in editor_in["Bus"]])
    editor_in["Reset"] = False
    _editor_cfg = {c: st.column_config.NumberColumn(_PDF_SHORT.get(c, c), min_value=0, step=100, format="%d", width="small")
                   for c in _EDIT_COLS}
    for _c in ("Present Days", "Actual KM", "Income", "Final Payment", "Fuel Cost (Expected)"):   # disabled columns — sirf chhota label
        _editor_cfg[_c] = st.column_config.NumberColumn(_PDF_SHORT.get(_c, _c), format="%d", width="small")
    _editor_cfg["Saved"] = st.column_config.TextColumn("Saved", width="small")
    _editor_cfg["Reset"] = st.column_config.CheckboxColumn(
        "↩️ Reset", width="small", help="Tick karke 'Tick kiye rows reset' dabao — us bus ke saved edits hat ke calculated values wapas aa jayengi",
    )
    edited = st.data_editor(
        editor_in, hide_index=True, width='stretch', key=f"brall_editor_{ckey}_{ver}",
        disabled=[c for c in editor_in.columns if c not in _EDIT_COLS + ["Reset"]],
        column_config=_editor_cfg,
    )
    reset_buses = [b for b, r in zip(edited["Bus"], edited["Reset"]) if r is True or r == True]

    df = edited.drop(columns=["Saved", "Reset"]).copy()
    for c in _EDIT_COLS + ["Fuel Cost (Expected)"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    fuel_actual = df.set_index("Bus")["Fuel Cost"].copy()      # save ke liye asli (edited) fuel
    if fuel_basis == "Expected":
        df["Fuel Cost"] = df["Fuel Cost (Expected)"]
    df = df.drop(columns=["Fuel Cost (Expected)"])
    df["Total Expense"] = df["Fuel Cost"] + df["Vehicle Expenses"] + df["Other Expense"] + df[sal_col]
    df["Bachat"] = df["Final Payment"] - df["Total Expense"]
    # ✅ Pay-Fuel = Final Payment − Fuel Cost (Fuel Cost ke theek baad wala column)
    df.insert(df.columns.get_loc("Fuel Cost") + 1, "Payment - Fuel", df["Final Payment"] - df["Fuel Cost"])
    tot = df.drop(columns=["Bus"]).sum()

    with btn_row:
        bb1, bb2, bb3, bb4 = st.columns(4)
        save_clicked = bb1.button("💾 Save edits", key="brall_save", type="primary", width='stretch',
                                  disabled=not can_save)
        undo_clicked = bb2.button("↩️ Undo (unsaved)", key="brall_undo", width='stretch')
        reset_clicked = bb3.button("↩️ Tick kiye rows reset", key="brall_reset_rows", width='stretch',
                                   disabled=(not reset_buses) or (not can_save))
        del_clicked = bb4.button("🗑️ Saare saved edits hatao", key="brall_del", width='stretch',
                                 disabled=(not saved) or (not can_save))

    if undo_clicked:
        st.session_state["brall_ver"] = ver + 1
        st.rerun()

    if reset_clicked:
        # tick kiye hue buses ke saved edits DB se hatao -> calculated values wapas
        to_del = [b for b in reset_buses if b in saved]
        try:
            if to_del:
                _retry(delete_bus_report_adjustments, year, month, period, to_del)
        except Exception as e:
            st.error(f"❌ Reset nahi hua: {e}")
        else:
            st.session_state[skey] = {b: v for b, v in saved.items() if b not in reset_buses}
            st.session_state["brall_ver"] = ver + 1
            st.session_state["brall_msg"] = f"↩️ {', '.join(reset_buses)} — calculated values wapas aa gayi."
            st.rerun()

    if save_clicked:
        # sirf wahi buses save hongi jinke values calculated values se alag hain
        comp_i = computed.set_index("Bus")[_EDIT_COLS].astype(float)
        ed_i = df.set_index("Bus")[_EDIT_COLS].astype(float)
        ed_i["Fuel Cost"] = fuel_actual          # Expected mode me expected value galti se save na ho
        changed = ((ed_i - comp_i).abs() > 0.5).any(axis=1).values
        changed_buses = list(ed_i.index[changed])
        table_buses = list(ed_i.index)           # ✅ sirf abhi dikh rahi (selected) buses — baaki ke saved edits ko chhedna nahi
        rows_to_save = [{"bus_number": bus, **{dbc: float(ed_i.loc[bus, col]) for dbc, col in _ADJ_MAP.items()}}
                        for bus in changed_buses]
        stale = [b for b in saved if b in table_buses and b not in changed_buses]   # wapas calculated jaisa kar diya -> saved row hatao
        try:
            if rows_to_save:
                _retry(save_bus_report_adjustments, year, month, period, rows_to_save)
            if stale:
                _retry(delete_bus_report_adjustments, year, month, period, stale)
        except Exception as e:
            st.error(f"❌ Save nahi hua: {e}")
        else:
            new_saved = {b: v for b, v in saved.items() if b not in table_buses}
            new_saved.update({
                r["bus_number"]: {k: v for k, v in r.items() if k != "bus_number"} for r in rows_to_save
            })
            st.session_state[skey] = new_saved
            st.session_state["brall_ver"] = ver + 1
            st.session_state["brall_msg"] = (
                f"✅ {len(rows_to_save)} bus ke edits save ho gaye." if rows_to_save
                else "ℹ️ Calculated values se koi change nahi hai (saved edits hata diye)."
            )
            st.rerun()

    if del_clicked:
        try:
            _retry(delete_bus_report_adjustments, year, month, period, list(saved.keys()))
        except Exception as e:
            st.error(f"❌ Delete nahi hua: {e}")
        else:
            st.session_state[skey] = {}
            st.session_state["brall_ver"] = ver + 1
            st.session_state["brall_msg"] = "🗑️ Saved edits hata diye — calculated values wapas aa gayi."
            st.rerun()

    # ── Cards (edits ke baad ke totals) ──
    with cards:
        a, b, c, d = st.columns(4)
        with a:
            _metric_card("🛣️ Total KM", f"{tot['Actual KM']:,.0f}", sublabel=f"{len(df)} buses")
        with b:
            _metric_card("💰 Total Final Payment", f"₹{tot['Final Payment']:,.0f}", sublabel=f"Income ₹{tot['Income']:,.0f}")
        with c:
            _metric_card("🧾 Total Expense", f"₹{tot['Total Expense']:,.0f}",
                         sublabel=f"Fuel ({fuel_basis}) ₹{tot['Fuel Cost']:,.0f} · Other ₹{tot['Vehicle Expenses'] + tot['Other Expense']:,.0f}")
        with d:
            _metric_card("✅ Total Bachat", f"₹{tot['Bachat']:,.0f}",
                         sublabel=f"Driver salary ({salary_basis}) ₹{tot[sal_col]:,.0f}")

    # ── 📋 Final table (Vehicle Records jaisa gradient-header style) ──
    st.markdown("#### 📋 Final Table")
    show = _with_total_row(df)
    _render_html_table(_fmt_num_table(show).rename(columns=_PDF_SHORT), compact=True)

    # ── 🚌 Bus-wise per KM / per day cards (har bus ki condition) ──
    _bus_condition_cards(df, sal_col, salary_basis, tot, fuel_basis)

    # ── 📈 Charts ──
    st.markdown("#### 📈 Charts")
    ch = df.set_index("Bus")
    insights = _chart_insights(ch, sal_col, salary_basis, tot)
    km = ch["Actual KM"].where(ch["Actual KM"] > 0)
    fp = ch["Final Payment"].where(ch["Final Payment"] > 0)

    g1, g2 = st.columns(2)
    with g1:
        st.markdown("**Payment vs Expense vs Bachat**")
        st.bar_chart(ch[["Final Payment", "Total Expense", "Bachat"]], stack=False)
        st.caption(insights[0])
    with g2:
        st.markdown("**Expense breakdown (bus-wise)**")
        st.bar_chart(ch[["Fuel Cost", "Vehicle Expenses", "Other Expense", sal_col]])
        st.caption(insights[1])

    g3, g4 = st.columns(2)
    with g3:
        st.markdown("**Bachat (bus-wise)**")
        st.bar_chart(ch[["Bachat"]])
        st.caption(insights[2])
    with g4:
        st.markdown("**Total expense split**")
        split = pd.DataFrame({
            "Category": ["Fuel", "Vehicle Expenses", "Other Expense", f"Driver Salary ({salary_basis})"],
            "Amount": [tot["Fuel Cost"], tot["Vehicle Expenses"], tot["Other Expense"], tot[sal_col]],
        })
        split = split[split["Amount"] > 0]
        if split.empty:
            st.caption("Koi expense nahi hai.")
        else:
            donut = alt.Chart(split).mark_arc(innerRadius=60).encode(
                theta="Amount:Q", color=alt.Color("Category:N"), tooltip=["Category", "Amount"],
            )
            st.altair_chart(donut, width='stretch')
            st.caption(insights[3])

    g5, g6 = st.columns(2)
    with g5:
        st.markdown("**Per KM: Income / Expense / Bachat (₹/km)**")
        perkm = pd.DataFrame({
            "Income/KM": ch["Income"] / km,
            "Expense/KM": ch["Total Expense"] / km,
            "Bachat/KM": ch["Bachat"] / km,
        }).fillna(0).round(2)
        st.bar_chart(perkm, stack=False)
        st.caption(insights[4])
    with g6:
        st.markdown("**Bachat % of Final Payment**")
        st.bar_chart(pd.DataFrame({"Bachat %": (ch["Bachat"] / fp * 100)}).fillna(0).round(1))
        st.caption(insights[5])

    # ── 📊 Ratio & per-KM / per-day charts ──
    _extra_charts(df, sal_col, salary_basis, fuel_basis)

    # ── 🧩 Combined + advanced chart types (combo, bubble, heatmap, waterfall, donut...) ──
    _combined_charts(df, sal_col, salary_basis, fuel_basis, tot)

    # ── Best / worst bus ──
    best, worst = df.loc[df["Bachat"].idxmax()], df.loc[df["Bachat"].idxmin()]
    st.success(f"🏆 Sabse zyada bachat: {best['Bus']} (₹{best['Bachat']:,.0f})")
    if worst["Bachat"] < 0:
        st.error(f"⚠️ Loss me: {worst['Bus']} (₹{worst['Bachat']:,.0f})")
    if skipped:
        st.caption(f"Is period me record nahi mila: {', '.join(skipped)}")

    # ── 📥 Downloads (sabse last me) ──
    st.markdown("<br>", unsafe_allow_html=True)
    fname = f"all_buses_{_slug(label)}"
    chart_imgs = _build_chart_images(ch, sal_col, salary_basis, tot)
    if not chart_imgs:
        st.caption("⚠️ PDF me charts ke liye requirements.txt me `matplotlib` add karo.")
    dl1, dl2 = st.columns(2)
    with dl1:
        st.download_button(
            "📥 Download PDF (summary + table + charts)",
            data=_generate_all_buses_pdf(show, label, tot, salary_basis, chart_imgs, insights, fuel_basis),
            file_name=f"{fname}.pdf", mime="application/pdf", key="brall_pdf", width='stretch',
        )
    with dl2:
        st.download_button(
            "📥 Download CSV", show.to_csv(index=False).encode("utf-8"),
            file_name=f"{fname}.csv", mime="text/csv", key="brall_csv", width='stretch',
        )


def bus_report_view():
    _page_style()

    top_l, top_r = st.columns([5, 1])
    with top_l:
        st.markdown("### 🚌 Bus Report")
    with top_r:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🏠 Home", key="br_home_btn", width='stretch'):
            st.session_state['login_state'] = None
            st.rerun()

    accessible = get_accessible_vehicles()
    if not accessible:
        st.info("Koi accessible vehicle nahi mila.")
        return

    # ── ✅ NEW: Single Bus report ya All Buses overview ──
    mode = st.radio("View", ["🚌 Single Bus", "📊 All Buses"], horizontal=True, key="br_mode")
    if mode == "📊 All Buses":
        _all_buses_view(accessible)
        return

    bus_number = st.selectbox("Bus chuno", options=accessible, key="br_bus")

    # ══════════════════════════════════════════════
    # ⛽ Fuel Avg Config — bus chuno ke neeche hi.
    # Har vehicle ke liye alag CNG (km/kg) / Diesel (km/L)
    # AVERAGE save hota hai (mileage, ₹/km nahi). "Expected
    # Fuel Cost" line isi avg se calculate hogi:
    #     (Actual KM ÷ Avg) × fuel price
    # Default: CNG 5, Diesel 5.5. DB column names wahi
    # (cng_rate / diesel_rate) — sirf meaning km/L ho gayi.
    # ══════════════════════════════════════════════
    fuel_rate = get_vehicle_fuel_rate(bus_number)
    fr1, fr2, fr3 = st.columns([2, 2, 1])
    with fr1:
        cng_rate_input = st.number_input(
            "CNG Avg (km/kg)", min_value=0.1, step=0.1,
            value=max(0.1, float(fuel_rate.get("cng_rate", 5.0))), key=f"br_cngrate_{bus_number}",
        )
    with fr2:
        diesel_rate_input = st.number_input(
            "Diesel Avg (km/L)", min_value=0.1, step=0.1,
            value=max(0.1, float(fuel_rate.get("diesel_rate", 5.5))), key=f"br_dieselrate_{bus_number}",
        )
    with fr3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("💾 Save Avg", key=f"br_save_rate_{bus_number}", width='stretch'):
            save_vehicle_fuel_rate(bus_number, cng_rate_input, diesel_rate_input)
            st.success("✅ Avg saved!")
            st.rerun()

    # ── ✅ NEW — Data-driven mileage toggle. Off rehne par sab kuch bilkul
    # pehle jaisa hi (manual avg jo upar set kiya). On karne par, actual_km
    # se reconstruct kiye gaye fill-interval-KM se ek outlier-robust,
    # KM-weighted average nikalta hai, aur "Expected Diesel Cost" line
    # usi ko use karti hai — koi extra manual field (jaise Diesel KM)
    # ki zaroorat nahi. ──
    use_data_driven = st.checkbox(
        "📊 Use data-driven average (recommended)", value=False,
        key=f"br_datadriven_{bus_number}",
        help="Manual number ki jagah, actual KM aur fill-history se nikala hua outlier-robust average use karega.",
    )

    # ── ✅ Report type (Half-month / Monthly / Quarterly / Half-yearly / Yearly) ──
    sel = _report_selector("br", "🔄 Load Report", "br_load")
    rtype, segs, label = sel["rtype"], sel["segs"], sel["label"]
    year, br_month = sel["year"], sel["month"]
    start, from_date, to_date, load = sel["start"], sel["from_date"], sel["to_date"], sel["load"]
    st.caption(f"📅 {label} · {from_date} → {to_date}")

    st.markdown("---")

    # ══════════════════════════════════════════════
    # 📋 Vehicle Info & Compliance — collapsed dropdown
    # (expander) me. Fields ki keys bus_number ke saath
    # unique hain (br_owner_<bus>, etc.) — isse jab bus
    # switch hota hai to Streamlit purani bus ki cached
    # widget value dikhana band kar deta hai aur naye bus
    # ke liye saved value (ya khali, agar save hi nahi hai)
    # dikhata hai, kisi doosre bus ki nahi. ──
    # ══════════════════════════════════════════════
    comp = get_vehicle_compliance(bus_number)

    def _default_date(key):
        return pd.to_datetime(comp[key]).date() if comp.get(key) else date.today()

    with st.expander("📋 Vehicle Info & Compliance — edit karne ke liye kholo", expanded=False):
        cc1, cc2, cc3 = st.columns(3)
        with cc1:
            owner_name = st.text_input("Owner Name", value=comp.get("owner_name") or "", key=f"br_owner_{bus_number}")
            route_name = st.text_input("Route Name", value=comp.get("route_name") or "", key=f"br_route_{bus_number}")
        with cc2:
            capacity = st.number_input("Capacity", min_value=0, value=int(comp.get("capacity") or 0), key=f"br_capacity_{bus_number}")
            registration_date = st.date_input("Registration Date", value=_default_date("registration_date"), key=f"br_reg_date_{bus_number}")
        with cc3:
            insurance_validity = st.date_input("Insurance Validity", value=_default_date("insurance_validity"), key=f"br_insurance_{bus_number}")
            fitness_validity   = st.date_input("Fitness Validity",   value=_default_date("fitness_validity"),   key=f"br_fitness_{bus_number}")

        cc4, cc5 = st.columns(2)
        with cc4:
            pollution_validity = st.date_input("Pollution (PUC) Validity", value=_default_date("pollution_validity"), key=f"br_pollution_{bus_number}")
        with cc5:
            road_tax_validity   = st.date_input("Road Tax Validity",        value=_default_date("road_tax_validity"),   key=f"br_roadtax_{bus_number}")

        if st.button("💾 Save Vehicle Info", key=f"br_save_compliance_{bus_number}"):
            save_vehicle_compliance(
                bus_number,
                owner_name=owner_name, route_name=route_name, capacity=capacity,
                registration_date=str(registration_date),
                insurance_validity=str(insurance_validity),
                fitness_validity=str(fitness_validity),
                pollution_validity=str(pollution_validity),
                road_tax_validity=str(road_tax_validity),
            )
            st.success("✅ Vehicle info saved!")
            st.rerun()

    # ── Validity Status: dropdown ke bahar hi rahega, taaki band
    # hone par bhi expiry warnings turant dikhti rahen ──
    st.markdown("**Validity Status:**")
    vc1, vc2, vc3, vc4 = st.columns(4)
    with vc1:
        _validity_status("Insurance", comp.get("insurance_validity"))
    with vc2:
        _validity_status("Fitness", comp.get("fitness_validity"))
    with vc3:
        _validity_status("Pollution (PUC)", comp.get("pollution_validity"))
    with vc4:
        _validity_status("Road Tax", comp.get("road_tax_validity"))

    st.markdown("---")

    # ── Period ka data fetch (cached) ──
    rules_sig = hash(tuple(sorted(_load_rules().items())))   # ✅ rules badlein to purana cache na dikhe
    report_key = f"br_report_v7_{bus_number}_{from_date}_{to_date}_{rules_sig}"   # ✅ v7: Vehicle Records ke naye payment rules ke baad
    if load or report_key not in st.session_state:
        all_vr = get_vehicle_records(bus_number)
        vr = _vr_for_segments(all_vr, segs)      # ✅ Next-flag aware, segments ka union

        fills = get_fuel_fills(bus_number, from_date, to_date)

        exp = _expenses_for_range(bus_number, from_date, to_date)   # ✅ recurring kharche baante hue

        sal = get_driver_salary(bus_number=bus_number)
        if not sal.empty:
            sal["Date"] = pd.to_datetime(sal["Date"])
            sal = sal[(sal["Date"] >= pd.Timestamp(from_date)) & (sal["Date"] <= pd.Timestamp(to_date))]

        # ── Maintenance: overdue-check poori history se (safety ke liye —
        # koi bhi purana overdue record miss na ho), display TABLE sirf is
        # period ke records tak scoped. ──
        maint_all = get_maintenance_records(bus_number)
        maint = maint_all.copy()
        if not maint.empty:
            maint["Date"] = pd.to_datetime(maint["Date"])
            maint = maint[(maint["Date"] >= pd.Timestamp(from_date)) & (maint["Date"] <= pd.Timestamp(to_date))]
            maint["Date"] = maint["Date"].dt.strftime("%Y-%m-%d")

        st.session_state[report_key] = {"all_vr": all_vr, "vr": vr, "fills": fills, "exp": exp, "sal": sal,
                                        "maint": maint, "maint_all": maint_all}

    data = st.session_state[report_key]
    vr, fills, exp, sal = data["vr"], data["fills"], data["exp"], data["sal"]
    full_vr = data["all_vr"]                                  # ✅ poora history — 80%/85% shortfall + mileage estimate dono me kaam aata hai
    maint = data.get("maint", pd.DataFrame())
    maint_all = data.get("maint_all", maint)

    if vr.empty:
        st.info(f"📭 {bus_number} ke liye {label} me koi record nahi mila.")
        return

    # ── Poore period ke metrics: har segment (half / month) alag nikal ke jod diye ──
    sched_per_day = _retry(get_scheduled_km, bus_number)   # ek hi baar DB se
    rate_cache = {}                                        # driver rates ka per-run cache
    per_seg = _metrics_for_segments(bus_number, segs, full_vr, fills, exp, sal, sched_per_day, rate_cache)
    if not per_seg:
        st.info(f"📭 {bus_number} ke liye {label} me koi record nahi mila.")
        return
    full = _sum_metrics([m for _, m in per_seg])           # ✅ Vehicle Records jaisa payment

    # ── Agar poora month (Monthly = 01-31) selected hai, to 1-15 aur 16-31 ke
    # metrics alag se nikalo — har ledger line ke sub-text me dono
    # halves ka breakdown dikhane ke liye ──
    show_split = (rtype == "Monthly")
    p1_metrics = p2_metrics = None
    if show_split:
        p1_start, p1_end = _get_date_range(year, br_month, "1-15")
        p2_start, p2_end = _get_date_range(year, br_month, "16-31")

        # ✅ vehicle records: date se nahi, _period_mask se — taaki 'Next' flag wali rows
        # (jaise pichle month ki 31-Sep) sahi half me aayein aur halves ka total = 01-31 ka total
        vr_p1  = vr[_period_mask(vr, year, br_month, "1-15")]
        vr_p2  = vr[_period_mask(vr, year, br_month, "16-31")]
        fills_p1 = _filter_by_range(fills, p1_start, p1_end)
        fills_p2 = _filter_by_range(fills, p2_start, p2_end)
        exp_p1 = _filter_by_range(exp, p1_start, p1_end)
        exp_p2 = _filter_by_range(exp, p2_start, p2_end)
        sal_p1 = _filter_by_range(sal, p1_start, p1_end)
        sal_p2 = _filter_by_range(sal, p2_start, p2_end)

        p1_metrics = _compute_period_metrics(vr_p1, fills_p1, exp_p1, sal_p1, bus_number, sched_per_day, rate_cache,
                                             year=year, month=br_month, period="1-15", all_vr=full_vr)
        p2_metrics = _compute_period_metrics(vr_p2, fills_p2, exp_p2, sal_p2, bus_number, sched_per_day, rate_cache,
                                             year=year, month=br_month, period="16-31", all_vr=full_vr)

    def _sub(base_sublabel, key, fmt):
        """Existing sublabel (jaise '17 din') ke saath 1-15/16-31 breakdown
        jodta hai — sirf jab Monthly (01-31) selected ho."""
        if not show_split:
            return base_sublabel
        split_txt = _p_suffix(p1_metrics[key], p2_metrics[key], fmt)
        return f"{base_sublabel}  ·  {split_txt}" if base_sublabel else split_txt

    fmt_int   = lambda v: f"{v:.0f} days"
    fmt_km    = lambda v: f"{v:,.0f} km"
    fmt_pct   = lambda v: f"{v}%"
    fmt_l     = lambda v: f"{v:.2f} L"
    fmt_rs    = lambda v: f"₹{v:,.0f}"
    fmt_kml   = lambda v: f"{v:.2f} km/L"

    # ── Diesel/CNG ──
    # Expected Cost = (Actual KM ÷ Avg km/L ya km/kg) × fuel price per L/kg
    fuel = fuel_label(bus_number)
    is_cng = "CNG" in fuel
    fuel_avg = cng_rate_input if is_cng else diesel_rate_input
    unit = "km/kg" if is_cng else "km/L"
    price_unit = "kg" if is_cng else "L"

    # Price per L/kg: period ki fills se, warna pichle 90 din ki last fill ka rate
    if full["diesel"] > 0:
        price = full["diesel_cost"] / full["diesel"]
    else:
        recent = get_fuel_fills(bus_number, str((start - pd.Timedelta(days=90)).date()), to_date)
        rates = pd.to_numeric(recent["Rate"], errors="coerce").dropna() if not recent.empty else []
        price = float(rates.iloc[-1]) if len(rates) else 0.0

    fuel_type = "cng" if is_cng else "diesel"

    # ── ✅ Robust, physically-bounded mileage estimate — computed ALWAYS
    # (not just when the toggle is on), because the old "Avg (Actual KM
    # basis)" line used a period-only ratio (this period's actual_km ÷
    # this period's diesel) which is mathematically broken whenever fill
    # days don't line up with the period boundary — that's what produced
    # impossible numbers like 61.58 km/L. This line now always shows the
    # robust, full-history estimate so it stays realistic and doesn't
    # jump around when you change the period. ──
    full_fills = get_all_fuel_fills(bus_number)
    estimate   = estimate_bus_mileage(full_vr, full_fills, fuel_type=fuel_type)

    if estimate.get("avg_kmpl", 0) > 0:
        display_avg_actual_km = estimate["avg_kmpl"]
        avg_actual_sub = f"{estimate['intervals_used']} fill-intervals se · {estimate['trend']}"
        if estimate.get("intervals_dropped"):
            avg_actual_sub += f" · {estimate['intervals_dropped']} impossible fill(s) ignored"
        if estimate.get("range_capped"):
            avg_actual_sub += " · ⚠️ capped to realistic range"
    else:
        display_avg_actual_km = full["avg_actual_km"]
        avg_actual_sub = "⏳ abhi kaafi data nahi (fallback: is period ka ratio)"

    # ── Expected {fuel} Cost — toggle ON par isi robust estimate se
    # fuel_avg override hota hai; OFF par manual number hi (transparently)
    # use hota hai. ──
    data_note = None
    if use_data_driven:
        cost_result = expected_diesel_cost(estimate, full["actual_km"], price, fuel_type=fuel_type)
        fuel_avg = cost_result["avg_kmpl"]
        if cost_result["used_fallback"]:
            data_note = "⏳ abhi kaafi data nahi — manual avg use hua"
        else:
            data_note = f"📊 {cost_result['intervals_used']} fill-intervals se · {cost_result['trend']}"
            if cost_result.get("range_capped"):
                data_note += " · ⚠️ capped to realistic range"

    def _exp_cost(km):
        return (km / fuel_avg) * price if fuel_avg > 0 else 0.0

    expected_fuel_cost = _exp_cost(full["actual_km"])

    # ── Expenses & Driver Salary ──
    # ✅ Final Payment yahan IPKM me diesel minus hone se PEHLE ka hai (upar note) — isliye diesel yahin ek hi baar minus hota hai
    salary_savings = full["expected_salary"] - full["salary_paid"]
    final_bachat = full["final_payment"] - full["diesel_cost"] - full["expenses"] - full["expected_salary"]

    # ── Duty summary ──
    st.markdown(f"#### 📊 {bus_number} — {label} Summary")
    s1, s2, s3, s4 = st.columns(4)
    with s1: _metric_card("📅 Present Days", str(full["present_days"]), sublabel=_sub("", "present_days", fmt_int))
    with s2: _metric_card("🏖️ On Leave", str(full["leave_days"]), sublabel=_sub("", "leave_days", fmt_int))
    with s3: _metric_card("🛣️ Actual KM", f"{full['actual_km']:,.0f}")
    with s4: _metric_card("🎯 Efficiency", f"{full['efficiency']}%", sublabel=_sub("", "efficiency", fmt_pct))

    # ── 📆 Multi-month report (Quarterly / Half-yearly / Yearly) me mahine-wise breakdown ──
    if len(segs) > 1:
        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown("#### 📆 Month-wise breakdown")
        mrows = []
        for (y_, m_, p_), mt in per_seg:
            mrows.append({
                "Month": f"{date(2000, m_, 1).strftime('%b')} {y_}",
                "Days": f"{mt['present_days']}",
                "KM": f"{mt['actual_km']:,.0f}",
                "Income": f"{mt['income']:,.0f}",
                "Final Pay": f"{mt['final_payment']:,.0f}",
                "Fuel": f"{mt['diesel_cost']:,.0f}",
                "Veh Exp": f"{mt['expenses']:,.0f}",
                "Salary (Exp)": f"{mt['expected_salary']:,.0f}",
                "Bachat": f"{mt['final_payment'] - mt['diesel_cost'] - mt['expenses'] - mt['expected_salary']:,.0f}",
            })
        mdf = pd.DataFrame(mrows)
        _render_html_table(mdf)

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Diesel/CNG ──
    def _expected_cost_sub():
        base = f"@ {fuel_avg} {unit} · ₹{price:.2f}/{price_unit}"
        if data_note:
            base += f"<br>{data_note}"
        if not show_split:
            return base
        return (f"{base}<br>{fmt_rs(_exp_cost(p1_metrics['actual_km']))}"
                f"  ·  {fmt_rs(_exp_cost(p2_metrics['actual_km']))}")

    st.markdown(f"#### ⛽ {fuel}")
    d1, d2, d3, d4, d5 = st.columns(5)
    with d1:
        _metric_card(f"Total {fuel}", f"{full['diesel']:.2f} L",
                     sublabel=_sub(f"{full['diesel_days']} din", "diesel", fmt_l))
    with d2:
        _metric_card("Total Cost", f"₹{full['diesel_cost']:,.0f}", sublabel=_sub("", "diesel_cost", fmt_rs))
    with d3:
        _metric_card("Avg (Diesel KM basis)", f"{full['avg_diesel_km']:.2f} km/L",
                     sublabel=_sub("", "avg_diesel_km", fmt_kml))
    with d4:
        _metric_card("Avg (Actual KM basis)", f"{display_avg_actual_km:.2f} km/L", sublabel=avg_actual_sub)
    with d5:
        _metric_card(f"Expected {fuel} Cost", f"₹{expected_fuel_cost:,.0f}", sublabel=_expected_cost_sub())

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Payment ──
    st.markdown("#### 💰 Payment")
    p1, p2 = st.columns(2)
    with p1:
        _metric_card("Income", f"₹{full['income']:,.0f}",
                     sublabel=_sub("total income", "income", fmt_rs))
    with p2:
        pay_note = (f"{int(full['tax_pct']*100)}% tax + fixed deduction + KM shortfall minus"
                    if len(segs) == 1 else "har mahine ka tax + fixed deduction + KM shortfall minus, phir jod")
        if full["fuel_deducted"] > 0:    # IPKM: Vehicle Records ka Final Payment diesel minus karke aata hai
            pay_note += f"<br>Diesel minus karke (Vehicle Records): {fmt_rs(full['final_payment'] - full['fuel_deducted'])}"
        _metric_card("Final Payment", f"₹{full['final_payment']:,.0f}",
                     sublabel=_sub(pay_note, "final_payment", fmt_rs))

    # ── ⚙️ Vehicle Records ke Period adjustments jo is report me lage hue hain ──
    _applied = []
    if full["divyanjan"] > 0:
        _applied.append(f"🧑‍🦽 Divyanjan −{fmt_rs(full['divyanjan'])}")
    if full["lf_cut"] > 0:
        _applied.append(f"✂️ 75% LF cut −{fmt_rs(full['lf_cut'])}")
    if full["adj_add"] > 0:
        _applied.append(f"➕ Refund / payback +{fmt_rs(full['adj_add'])}")
    if full["adj_rec"] > 0:
        _applied.append(f"➖ Last month due recovery −{fmt_rs(full['adj_rec'])}")
    if full["leave_ded"] > 0:
        _applied.append(f"🏖️ Leave deduction −{fmt_rs(full['leave_ded'])}")
    if _applied:
        st.caption("⚙️ Final Payment me lage hue (Vehicle Records ke Period adjustments se): " + " · ".join(_applied))

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Expenses & Driver Salary ──
    st.markdown("#### 🧾 Expenses & Driver Salary")
    e1, e2, e3 = st.columns(3)
    with e1:
        _metric_card("Vehicle Expenses", f"₹{full['expenses']:,.0f}", sublabel=_sub("", "expenses", fmt_rs))
    with e2:
        _metric_card("Driver Salary Paid", f"₹{full['salary_paid']:,.0f}", sublabel=_sub("", "salary_paid", fmt_rs))
    with e3:
        _metric_card("Expected Driver Salary", f"₹{full['expected_salary']:,.0f}",
                     sublabel=_sub("duties × per-duty rate se", "expected_salary", fmt_rs))

    # ↻ recurring kharche (installment/insurance) ka hissa kitna shamil hai
    rec_part = (float(exp.loc[exp["Category"].astype(str).str.contains("↻", regex=False), "Amount"].sum())
                if not exp.empty else 0.0)
    if rec_part > 0:
        st.caption(f"↻ Vehicle Expenses me ₹{rec_part:,.0f} recurring kharche (installment/insurance) ka is period ka hissa shamil hai. "
                   f"Rules Expenses page me set hote hain.")

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Salary bachat strip + Final Bachat hero box (glossy) ──
    st.markdown(
        f"<div class='gl-strip{' bad' if salary_savings < 0 else ''}'>"
        f"<span>💰 Salary Savings/Bachat (Expected − Paid)</span><b>{fmt_rs(salary_savings)}</b></div>",
        unsafe_allow_html=True,
    )
    st.markdown(
        f"<div class='gl-hero{' neg' if final_bachat < 0 else ''}'>"
        f"<span>Final Bachat (Final Payment − Diesel − Expenses − Expected Driver Salary)</span>"
        f"<b>{fmt_rs(final_bachat)}</b></div>",
        unsafe_allow_html=True,
    )

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Maintenance ──
    st.markdown("#### 🔧 Maintenance")
    overdue_shown = False
    if not maint_all.empty:
        due_check = maint_all[maint_all["Next Due Date"].notna()].copy()
        if not due_check.empty:
            due_check["Next Due Date"] = pd.to_datetime(due_check["Next Due Date"])
            overdue = due_check[due_check["Next Due Date"] < pd.Timestamp(date.today())]
            for _, r in overdue.iterrows():
                st.error(f"⚠️ {r['Service Type']} overdue since {r['Next Due Date'].date()}")
                overdue_shown = True
    if not overdue_shown:
        st.caption("Koi overdue maintenance nahi hai.")

    if not maint.empty:
        st.caption(f"📅 Is period ({label}) ke maintenance records:")
        _render_html_table(maint.drop(columns=["id"], errors="ignore").head(10))
    else:
        st.info("Is period ke liye koi maintenance record nahi mila.")

    # ── Driver Salary detail (is period ke liye) ──
    if not sal.empty:
        st.markdown("#### 👤 Driver Salary Records (is period)")
        show_sal = sal.drop(columns=["id", "Updated By"], errors="ignore").copy()
        show_sal["Date"] = show_sal["Date"].dt.strftime("%Y-%m-%d")
        _render_html_table(show_sal)

    # ── 📥 Poora Bus Report ek PDF me download karo — sab kuch (Summary,
    # Diesel, Payment, Expenses/Salary, Final Bachat, Maintenance, Driver
    # Salary records) ek hi file mein. ──
    st.markdown("<br>", unsafe_allow_html=True)
    report_pdf = _generate_bus_report_pdf(
        bus_number, label, full, fuel, fuel_avg, unit,
        price, price_unit, expected_fuel_cost, data_note, salary_savings,
        final_bachat, maint, sal,
    )
    st.download_button(
        "📥 Download Full Report (PDF)", data=report_pdf,
        file_name=f"bus_report_{bus_number}_{_slug(label)}.pdf",
        mime="application/pdf", key=f"br_pdf_{bus_number}", width='stretch',
    )
