import io
import html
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
from src.ui.excel_format import _get_date_range, shift_period_back, fuel_label, _render_html_table, year_selectbox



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


# ══════════════════════════════════════════════
# 📒 LEDGER (khata) STYLE — Bus Report ka design.
# Hisaab ki parchi jaisa look: har line "label ........ value",
# kharche minus me, neeche double-line total. Single Bus aur
# All Buses dono views isi ko use karte hain.
# ══════════════════════════════════════════════
_LEDGER_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,700&family=DM+Sans:wght@400;500;700&display=swap');
.ldg-sheet{
    background:#34191c;border:1px solid rgba(201,162,39,.45);border-radius:6px;
    padding:clamp(14px,4vw,30px);font-family:'Fraunces',Georgia,serif;color:#fff;
    background-image:repeating-linear-gradient(180deg,transparent 0 35px,rgba(201,162,39,.07) 35px 36px);
}
.ldg-title{margin:0;font-size:clamp(1.15rem,4vw,1.7rem);font-weight:700;}
.ldg-meta{color:#f5d9cf;font-size:clamp(.78rem,2.8vw,.9rem);margin:2px 0 14px;font-family:'DM Sans',sans-serif;}
.ldg-h{
    margin:20px 0 4px;color:#C9A227;border-bottom:2px solid #C9A227;padding-bottom:4px;
    display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;
    font-family:'DM Sans',sans-serif;font-size:clamp(.82rem,2.9vw,.95rem);
}
.ldg-h.free{margin-top:26px;}
.ldg-ln{display:flex;align-items:baseline;gap:8px;padding:7px 0;font-size:clamp(.92rem,3.4vw,1.02rem);}
.ldg-ln i{flex:1;min-width:12px;border-bottom:1.5px dotted rgba(245,217,207,.45);transform:translateY(-4px);}
.ldg-ln b{font-weight:500;font-variant-numeric:tabular-nums;white-space:nowrap;}
.ldg-s{display:block;color:#f5d9cf;font-size:clamp(.68rem,2.5vw,.78rem);font-family:'DM Sans',sans-serif;}
.ldg-ln.minus b{color:#f0a9a0;}
.ldg-ln.good b{color:#9BE38A;}
.ldg-ln.bad b{color:#FF7A7A;}
.ldg-total{
    margin-top:14px;padding:14px 0 4px;border-top:3px double #C9A227;
    display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap;
}
.ldg-total span{font-size:clamp(.95rem,3.4vw,1.1rem);}
.ldg-total b{font-size:clamp(1.6rem,6.5vw,2.5rem);color:#FFF3D0;font-weight:700;}
.ldg-total.neg b{color:#FF7A7A;}

</style>
"""


def _esc(v) -> str:
    return html.escape(str(v))


def _ledger_h(title: str, right: str = "", free: bool = False) -> str:
    """Section heading (amber underline). free=True -> sheet ke bahar use karne ke liye."""
    return f"<div class='ldg-h{' free' if free else ''}'><span>{_esc(title)}</span><span>{_esc(right)}</span></div>"


def _ledger_ln(label: str, value: str, sub: str = "", kind: str = "") -> str:
    """Ek hisaab ki line: label ........ value. kind = '' | 'minus' | 'good' | 'bad'."""
    sub_html = f"<span class='ldg-s'>{_esc(sub)}</span>" if sub else ""
    return f"<div class='ldg-ln {kind}'><span>{_esc(label)}{sub_html}</span><i></i><b>{_esc(value)}</b></div>"


def _ledger_sheet(title: str, meta: str, body: str, total_label: str, total_value: str, negative: bool = False) -> None:
    # NOTE: HTML ek hi line me (no blank lines / leading spaces) — warna Streamlit markdown
    # usko code-block samajh leta hai.
    st.markdown(
        f"<div class='ldg-sheet'>"
        f"<h2 class='ldg-title'>{_esc(title)}</h2>"
        f"<div class='ldg-meta'>{_esc(meta)}</div>"
        f"{body}"
        f"<div class='ldg-total{' neg' if negative else ''}'><span>{_esc(total_label)}</span><b>{_esc(total_value)}</b></div>"
        f"</div>",
        unsafe_allow_html=True,
    )


_rs = lambda v: f"₹{v:,.0f}"


def _page_style():
    """Bus Report page ka background color (deep maroon/amber theme) +
    mobile-responsive font/padding fixes + Streamlit ka default
    header/toolbar hide (login_page jaisa hi pattern) + ledger CSS."""
    st.markdown("""
        <style>
            [data-testid="stAppViewContainer"] {
                background: #2B1518 !important;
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
    """, unsafe_allow_html=True)
    st.markdown(_LEDGER_CSS, unsafe_allow_html=True)


def _compute_final_payment(bus_number: str, total_income: float, total_actual_km: float):
    """Vehicle Records ke 'Payment Summary' jaisa hi calculation — Standard
    ya IPKM Slab method, saved config ke hisaab se. Returns (raw_payment,
    final_payment, tax_pct)."""
    cfg = _retry(get_vehicle_payment_config, bus_number)
    PERIOD_TAX = 11700
    if cfg["method"] == "standard":
        raw = total_income - (total_actual_km * cfg["rate"]) - PERIOD_TAX
        tax_pct = 0.01
    else:
        ipkm = round((total_income - PERIOD_TAX) / total_actual_km, 2) if total_actual_km > 0 else 0  # ✅ statement IPKM ko 2 decimal tak round karta hai
        if ipkm < cfg["ipkm_threshold"]:
            raw = (ipkm - cfg["ipkm_deduction"]) * total_actual_km
        else:
            raw = (cfg["ipkm_threshold"] - cfg["ipkm_deduction"]) * total_actual_km
        tax_pct = 0.02
    final = raw - (raw * tax_pct) - cfg["final_deduction"]
    return raw, final, tax_pct


def _compute_period_metrics(vr_sub, fills_sub, exp_sub, sal_sub, bus_number,
                            sched_per_day=None, rate_cache=None):
    """Ek date-range (poora period ya half) ke liye saare summary metrics ek
    saath nikalta hai — full period aur 1-15/16-31 split, dono ke liye
    reuse hota hai."""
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

    raw_payment, final_payment, tax_pct = _compute_final_payment(bus_number, total_income, total_actual_km)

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
        "expenses": total_expenses, "salary_paid": total_salary, "expected_salary": expected_salary,
    }


def _filter_by_range(df, start, end, date_col="Date"):
    """Ek dataframe ko given date-range ke andar filter karta hai — 01-31
    period select hone par usko 1-15/16-31 halves me todne ke liye."""
    if df.empty:
        return df
    d = pd.to_datetime(df[date_col])
    return df[(d >= pd.Timestamp(start)) & (d <= pd.Timestamp(end))]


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
    """App-wide gradient-card style (maroon/amber theme). Font-sizes clamp() se
    scale hote hain taaki mobile pe bhi text readable rahe."""
    sub_html = (
        f"<div style='color:#f5d9cf;font-size:clamp(0.68rem,2.6vw,0.78rem);"
        f"margin-top:3px;'>{sublabel}</div>"
        if sublabel else ""
    )
    st.markdown(f"""
    <div style='background:linear-gradient(135deg,#8B3A3A,#2B1518);border-radius:12px;
                padding:14px;text-align:center;border:1px solid rgba(255,255,255,0.18);
                min-height:88px;'>
        <div style='color:#f5d9cf;font-size:clamp(0.72rem,2.8vw,0.85rem);'>{label}</div>
        <div style='color:white;font-size:clamp(1.05rem,4.2vw,1.35rem);font-weight:700;margin-top:4px;'>{value}</div>
        {sub_html}
    </div>
    """, unsafe_allow_html=True)


def _get_vehicle_records_for_period(bus_number: str, year: int, month: int, period: str) -> pd.DataFrame:
    """Vehicle Records tab jaisa hi 'Next Period' aware filtering karta hai:
    agar kisi date ki entry 'Next' flag ke saath True hai, to woh apne asli
    period ki jagah AGLE period mein dikhti hai — jaise 31-Aug ki Next=True
    entry September ke '1-15' period mein chali jaati hai (kyunki
    shift_period_back("1-15") pichle month ka 16-last range return karta
    hai). '16-31' ke liye ulta — same month ke '1-15' range ka Next=True
    data '16-31' mein aata hai.
    '01-31' (poora month) ke liye yeh Next-flag wala shift nahi hota — Vehicle
    Records tab bhi is case ko simple full-month range se hi handle karta
    hai, isliye yahan bhi wahi (plain date range) use hota hai."""
    vr = get_vehicle_records(bus_number)
    if vr.empty:
        return vr
    vr["Date"] = pd.to_datetime(vr["Date"])
    if "Next" not in vr.columns:
        vr["Next"] = False

    start, end = _get_date_range(year, month, period)
    if period == "01-31":
        return vr[(vr["Date"] >= start) & (vr["Date"] <= end)]

    normal_mask = (vr["Date"] >= start) & (vr["Date"] <= end) & (vr["Next"] == False)
    prev_start, prev_end = shift_period_back(year, month, period)
    shifted_mask = (vr["Date"] >= prev_start) & (vr["Date"] <= prev_end) & (vr["Next"] == True)
    return vr[normal_mask | shifted_mask]


def _period_frames(bus_number: str, year: int, month: int, period: str, from_date: str, to_date: str):
    """Ek bus ke period-filtered vr / fills / expenses / salary frames —
    single-bus report jaisa hi filtering (All Buses view ke liye reuse)."""
    vr = _get_vehicle_records_for_period(bus_number, year, month, period)
    fills = get_fuel_fills(bus_number, from_date, to_date)

    exp = get_vehicle_expenses(bus_number)
    if not exp.empty:
        exp["Date"] = pd.to_datetime(exp["Date"])
        exp = exp[(exp["Date"] >= pd.Timestamp(from_date)) & (exp["Date"] <= pd.Timestamp(to_date))]

    sal = get_driver_salary(bus_number=bus_number)
    if not sal.empty:
        sal["Date"] = pd.to_datetime(sal["Date"])
        sal = sal[(sal["Date"] >= pd.Timestamp(from_date)) & (sal["Date"] <= pd.Timestamp(to_date))]
    return vr, fills, exp, sal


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


def _generate_bus_report_pdf(bus_number: str, year: int, month: int, period: str,
                              full: dict, fuel: str, fuel_avg: float, unit: str,
                              price: float, price_unit: str, expected_fuel_cost: float,
                              data_note, salary_savings: float, final_bachat: float,
                              maint_df: pd.DataFrame, sal_df: pd.DataFrame) -> bytes:
    """Poora Bus Report (Summary + Diesel + Payment + Expenses/Salary +
    Final Bachat + Maintenance + Driver Salary records) ek single PDF me."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=12)

    month_name = date(2000, month, 1).strftime("%B")
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, _safe_pdf_text(f"Bus Report — {bus_number}"), ln=True, align="C")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 7, _safe_pdf_text(f"{month_name} {year}  ({period})"), ln=True, align="C")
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

    _pdf_kv_section(pdf, "Payment", [
        ("Payment (before tax/deduction)", f"Rs {full['raw_payment']:,.0f}"),
        ("Final Payment", f"Rs {full['final_payment']:,.0f} ({int(full['tax_pct']*100)}% tax + fixed deduction minus)"),
    ])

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
# Kharche wale columns editable hain (what-if / adjustment) — edits sirf
# is page ke table, charts aur PDF me lagte hain, DB me save nahi hote.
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
    "Fuel Cost": "Fuel", "Payment - Fuel": "Pay-Fuel",
    "Vehicle Expenses": "Veh Exp", "Other Expense": "Other",
    "Driver Salary (Expected)": "Salary (Exp)", "Driver Salary (Paid)": "Salary (Paid)",
    "Total Expense": "Total Exp",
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


def _generate_all_buses_pdf(show_df: pd.DataFrame, month: int, year: int, period: str,
                            tot: pd.Series, salary_basis: str, chart_imgs: list = None, insights: list = None) -> bytes:
    """All Buses ka summary + final table + saare charts ek landscape PDF me."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=10)

    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 9, _safe_pdf_text("All Buses Report"), ln=True, align="C")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 7, _safe_pdf_text(f"{date(2000, month, 1).strftime('%B')} {year}  ({period})"), ln=True, align="C")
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
        f"Bachat = Final Payment - Total Expense (Fuel + Vehicle Exp + Other Exp + Driver Salary [{salary_basis}])"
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
    c1, c2, c3, c4 = st.columns([1, 2, 2, 1])
    with c1:
        year = year_selectbox(key="brall_year")
    with c2:
        month = st.selectbox(
            "Month", options=list(range(1, 13)), index=date.today().month - 1,
            format_func=lambda x: date(2000, x, 1).strftime("%B"), key="brall_month",
        )
    with c3:
        period = st.radio("Period", ["1-15", "16-31", "01-31"], index=2, horizontal=True, key="brall_period")
    with c4:
        st.markdown("<br>", unsafe_allow_html=True)
        load = st.button("🔄 Load All", key="brall_load", type="primary", width='stretch')

    if load:
        # naya load -> purane edits reset
        st.session_state["brall_ver"] = st.session_state.get("brall_ver", 0) + 1
    ver = st.session_state.get("brall_ver", 0)

    start, end = _get_date_range(year, month, period)
    from_date, to_date = str(start.date()), str(end.date())
    ckey = f"br_all_{from_date}_{to_date}_{'|'.join(accessible)}"

    # ── Data fetch (cached) — sirf "Load All" dabane par ya pehli baar refresh hota hai ──
    if load or ckey not in st.session_state:
        rows, skipped = [], []
        rate_cache = {}
        with st.spinner("Saari buses ka data load ho raha hai..."):
            for bus in accessible:
                vr, fills, exp, sal = _retry(_period_frames, bus, year, month, period, from_date, to_date)
                if vr.empty:
                    # Record hi nahi hai to skip — warna _compute_final_payment
                    # fixed tax/deduction minus karke galat loss dikha deta
                    skipped.append(bus)
                    continue
                m = _compute_period_metrics(vr, fills, exp, sal, bus, None, rate_cache)
                rows.append({
                    "Bus": bus,
                    "Present Days": m["present_days"],
                    "Actual KM": round(m["actual_km"]),
                    "Income": round(m["income"]),
                    "Final Payment": round(m["final_payment"]),
                    "Fuel Cost": round(m["diesel_cost"]),
                    "Vehicle Expenses": round(m["expenses"]),
                    "Other Expense": 0,
                    "Driver Salary (Expected)": round(m["expected_salary"]),
                    "Driver Salary (Paid)": round(m["salary_paid"]),
                })
        st.session_state[ckey] = (pd.DataFrame(rows), skipped)

    computed, skipped = st.session_state[ckey]
    if computed.empty:
        st.info("📭 Is period me kisi bhi bus ka record nahi mila.")
        return

    # ── 💾 DB me saved edits (bus_report_adjustments) — calculated values ke upar override ──
    skey = f"{ckey}_saved"
    if load or skey not in st.session_state:
        try:
            st.session_state[skey] = _retry(get_bus_report_adjustments, year, month, period)
        except Exception as e:
            st.session_state[skey] = {}
            st.warning(f"Saved edits load nahi hue (table / RLS policy check karo): {e}")
    saved = st.session_state[skey]

    base = computed.copy()
    base[_EDIT_COLS] = base[_EDIT_COLS].astype(float)
    for bus, vals in saved.items():
        mask = base["Bus"] == bus
        for dbc, col in _ADJ_MAP.items():
            if dbc in vals:
                base.loc[mask, col] = vals[dbc]

    msg = st.session_state.pop("brall_msg", None)
    if msg:
        st.success(msg)

    salary_basis = st.radio(
        "Bachat me driver salary kaunsi count ho?", ["Expected", "Paid"],
        horizontal=True, key="brall_salbasis",
    )
    sal_col = f"Driver Salary ({salary_basis})"

    st.markdown(f"#### 📊 All Buses — {date(2000, month, 1).strftime('%B')} {year} ({period})")
    cards = st.container()   # cards + hisaab neeche edit hone ke baad fill honge

    # ── ✏️ Editable kharche ──
    st.markdown("#### ✏️ Kharche edit karo")
    st.caption("Fuel, Vehicle Expenses, Other Expense aur Driver Salary cells edit karo — summary, final table, "
               "charts aur PDF sab isi ke hisaab se update honge. Permanent rakhne ke liye 💾 Save edits dabao.")
    if saved:
        st.caption(
            f"💾 Saved edits lage hue hain: {', '.join(saved.keys())}. Saved row ki values calculated values ko "
            f"override karti hain — kisi bus ka asli expense/salary bhar diya ho aur yahan apne aap change na ho, "
            f"to us row ka **↩️ Reset** tick karke **'Tick kiye rows reset'** dabao (us bus ke saved edits hat jayenge, "
            f"calculated values wapas). Reset se page ke unsaved edits bhi undo ho jaate hain, to pehle Save kar lo."
        )
    btn_row = st.container()

    # 💾 = is bus ka saved edit laga hua hai; ↩️ Reset = tick karke us row ke edits hatao
    editor_in = base.copy()
    editor_in.insert(1, "Saved", ["💾" if b in saved else "" for b in editor_in["Bus"]])
    editor_in["Reset"] = False
    _editor_cfg = {c: st.column_config.NumberColumn(_PDF_SHORT.get(c, c), min_value=0, step=100, format="%d", width="small")
                   for c in _EDIT_COLS}
    for _c in ("Present Days", "Actual KM", "Income", "Final Payment"):   # disabled columns — sirf chhota label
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
    for c in _EDIT_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    df["Total Expense"] = df["Fuel Cost"] + df["Vehicle Expenses"] + df["Other Expense"] + df[sal_col]
    df["Bachat"] = df["Final Payment"] - df["Total Expense"]
    # ✅ Pay-Fuel = Final Payment − Fuel Cost (Fuel Cost ke theek baad wala column)
    df.insert(df.columns.get_loc("Fuel Cost") + 1, "Payment - Fuel", df["Final Payment"] - df["Fuel Cost"])
    tot = df.drop(columns=["Bus"]).sum()

    with btn_row:
        bb1, bb2, bb3, bb4 = st.columns(4)
        save_clicked = bb1.button("💾 Save edits", key="brall_save", type="primary", width='stretch')
        undo_clicked = bb2.button("↩️ Undo (unsaved)", key="brall_undo", width='stretch')
        reset_clicked = bb3.button("↩️ Tick kiye rows reset", key="brall_reset_rows", width='stretch',
                                   disabled=not reset_buses)
        del_clicked = bb4.button("🗑️ Saare saved edits hatao", key="brall_del", width='stretch', disabled=not saved)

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
        changed = ((ed_i - comp_i).abs() > 0.5).any(axis=1).values
        changed_buses = list(ed_i.index[changed])
        rows = [{"bus_number": bus, **{dbc: float(ed_i.loc[bus, col]) for dbc, col in _ADJ_MAP.items()}}
                for bus in changed_buses]
        stale = [b for b in saved if b not in changed_buses]   # wapas calculated jaisa kar diya -> saved row hatao
        try:
            if rows:
                _retry(save_bus_report_adjustments, year, month, period, rows)
            if stale:
                _retry(delete_bus_report_adjustments, year, month, period, stale)
        except Exception as e:
            st.error(f"❌ Save nahi hua: {e}")
        else:
            st.session_state[skey] = {
                r["bus_number"]: {k: v for k, v in r.items() if k != "bus_number"} for r in rows
            }
            st.session_state["brall_ver"] = ver + 1
            st.session_state["brall_msg"] = (
                f"✅ {len(rows)} bus ke edits save ho gaye." if rows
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

    # ── Cards (edits ke baad ke totals) + neeche Hisaab ledger ──
    with cards:
        a, b, c, d = st.columns(4)
        with a:
            _metric_card("🛣️ Total KM", f"{tot['Actual KM']:,.0f}", sublabel=f"{len(df)} buses")
        with b:
            _metric_card("💰 Total Final Payment", f"₹{tot['Final Payment']:,.0f}", sublabel=f"Income ₹{tot['Income']:,.0f}")
        with c:
            _metric_card("🧾 Total Expense", f"₹{tot['Total Expense']:,.0f}",
                         sublabel=f"Fuel ₹{tot['Fuel Cost']:,.0f} · Other ₹{tot['Vehicle Expenses'] + tot['Other Expense']:,.0f}")
        with d:
            _metric_card("✅ Total Bachat", f"₹{tot['Bachat']:,.0f}",
                         sublabel=f"Driver salary ({salary_basis}) ₹{tot[sal_col]:,.0f}")

        st.markdown("<br>", unsafe_allow_html=True)
        body = _ledger_h("Kharche", f"Total {_rs(tot['Total Expense'])}")
        body += _ledger_ln("Final Payment", _rs(tot["Final Payment"]))
        body += _ledger_ln("Fuel", "− " + _rs(tot["Fuel Cost"]), "", "minus")
        body += _ledger_ln("Vehicle expenses", "− " + _rs(tot["Vehicle Expenses"]), "", "minus")
        body += _ledger_ln("Other expense", "− " + _rs(tot["Other Expense"]), "", "minus")
        body += _ledger_ln(f"Driver salary ({salary_basis})", "− " + _rs(tot[sal_col]), "", "minus")
        _ledger_sheet(
            title="Hisaab",
            meta=f"{date(2000, month, 1).strftime('%B')} {year} · {period} · Bachat = Final Payment − Total Expense",
            body=body,
            total_label="Total Bachat",
            total_value=_rs(tot["Bachat"]),
            negative=tot["Bachat"] < 0,
        )

    # ── 📋 Final table (Vehicle Records jaisa gradient-header style) ──
    st.markdown("#### 📋 Final Table")
    show = _with_total_row(df)
    _render_html_table(_fmt_num_table(show).rename(columns=_PDF_SHORT), compact=True)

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

    # ── Best / worst bus ──
    best, worst = df.loc[df["Bachat"].idxmax()], df.loc[df["Bachat"].idxmin()]
    st.success(f"🏆 Sabse zyada bachat: {best['Bus']} (₹{best['Bachat']:,.0f})")
    if worst["Bachat"] < 0:
        st.error(f"⚠️ Loss me: {worst['Bus']} (₹{worst['Bachat']:,.0f})")
    if skipped:
        st.caption(f"Is period me record nahi mila: {', '.join(skipped)}")

    # ── 📥 Downloads (sabse last me) ──
    st.markdown("<br>", unsafe_allow_html=True)
    fname = f"all_buses_{date(2000, month, 1).strftime('%B')}_{year}_{period.replace('-', '_')}"
    chart_imgs = _build_chart_images(ch, sal_col, salary_basis, tot)
    if not chart_imgs:
        st.caption("⚠️ PDF me charts ke liye requirements.txt me `matplotlib` add karo.")
    dl1, dl2 = st.columns(2)
    with dl1:
        st.download_button(
            "📥 Download PDF (summary + table + charts)",
            data=_generate_all_buses_pdf(show, month, year, period, tot, salary_basis, chart_imgs, insights),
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

    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        year = year_selectbox(key="br_year")
    with col1:
        br_month = st.selectbox(
            "Month", options=list(range(1, 13)), index=date.today().month - 1,
            format_func=lambda x: date(2000, x, 1).strftime("%B"), key="br_month",
        )
    with col2:
        br_period = st.radio("Period", ["1-15", "16-31", "01-31"], index=2, horizontal=True, key="br_period")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        load = st.button("🔄 Load Report", key="br_load", type='primary', width='stretch')

    start, end = _get_date_range(year, br_month, br_period)
    from_date, to_date = str(start.date()), str(end.date())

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
    report_key = f"br_report_v2_{bus_number}_{from_date}_{to_date}"
    if load or report_key not in st.session_state:
        vr = _get_vehicle_records_for_period(bus_number, year, br_month, br_period)

        fills = get_fuel_fills(bus_number, from_date, to_date)

        exp = get_vehicle_expenses(bus_number)
        if not exp.empty:
            exp["Date"] = pd.to_datetime(exp["Date"])
            exp = exp[(exp["Date"] >= pd.Timestamp(from_date)) & (exp["Date"] <= pd.Timestamp(to_date))]

        sal = get_driver_salary(bus_number=bus_number)
        if not sal.empty:
            sal["Date"] = pd.to_datetime(sal["Date"])
            sal = sal[(sal["Date"] >= pd.Timestamp(from_date)) & (sal["Date"] <= pd.Timestamp(to_date))]

        # ── Maintenance: overdue-check poori history se (safety ke liye —
        # koi bhi purana overdue record miss na ho), display TABLE sirf is
        # period ke records tak scoped. Pehle 'maint' poore history ka tha
        # (period-blind), isliye Sept ke report mein bhi July/Aug ke
        # records dikh rahe the. ──
        maint_all = get_maintenance_records(bus_number)
        maint = maint_all.copy()
        if not maint.empty:
            maint["Date"] = pd.to_datetime(maint["Date"])
            maint = maint[(maint["Date"] >= pd.Timestamp(from_date)) & (maint["Date"] <= pd.Timestamp(to_date))]
            maint["Date"] = maint["Date"].dt.strftime("%Y-%m-%d")

        st.session_state[report_key] = {"vr": vr, "fills": fills, "exp": exp, "sal": sal, "maint": maint, "maint_all": maint_all}

    data = st.session_state[report_key]
    vr, fills, exp, sal = data["vr"], data["fills"], data["exp"], data["sal"]
    maint = data.get("maint", pd.DataFrame())
    maint_all = data.get("maint_all", maint)

    if vr.empty:
        st.info(f"📭 {bus_number} ke liye {date(2000, br_month, 1).strftime('%B')} {year} ({br_period}) me koi record nahi mila.")
        return

    # ── Poore period (full/half, jo bhi selected hai) ke metrics ──
    sched_per_day = _retry(get_scheduled_km, bus_number)   # ek hi baar DB se
    rate_cache = {}                                        # driver rates ka per-run cache
    full = _compute_period_metrics(vr, fills, exp, sal, bus_number, sched_per_day, rate_cache)

    # ── Agar poora month (01-31) selected hai, to 1-15 aur 16-31 ke
    # metrics alag se nikalo — har ledger line ke sub-text me dono
    # halves ka breakdown dikhane ke liye ──
    show_split = (br_period == "01-31")
    p1_metrics = p2_metrics = None
    if show_split:
        p1_start, p1_end = _get_date_range(year, br_month, "1-15")
        p2_start, p2_end = _get_date_range(year, br_month, "16-31")

        vr_p1  = _filter_by_range(vr,  p1_start, p1_end)
        vr_p2  = _filter_by_range(vr,  p2_start, p2_end)
        fills_p1 = _filter_by_range(fills, p1_start, p1_end)
        fills_p2 = _filter_by_range(fills, p2_start, p2_end)
        exp_p1 = _filter_by_range(exp, p1_start, p1_end)
        exp_p2 = _filter_by_range(exp, p2_start, p2_end)
        sal_p1 = _filter_by_range(sal, p1_start, p1_end)
        sal_p2 = _filter_by_range(sal, p2_start, p2_end)

        p1_metrics = _compute_period_metrics(vr_p1, fills_p1, exp_p1, sal_p1, bus_number, sched_per_day, rate_cache)
        p2_metrics = _compute_period_metrics(vr_p2, fills_p2, exp_p2, sal_p2, bus_number, sched_per_day, rate_cache)

    def _sub(base_sublabel, key, fmt):
        """Existing sublabel (jaise '17 din') ke saath 1-15/16-31 breakdown
        jodta hai — sirf jab 01-31 selected ho."""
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
    full_vr    = get_vehicle_records(bus_number)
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
    salary_savings = full["expected_salary"] - full["salary_paid"]
    final_bachat = full["final_payment"] - full["diesel_cost"] - full["expenses"] - full["expected_salary"]

    month_label = date(2000, br_month, 1).strftime("%B")

    # ── Duty summary ──
    st.markdown(f"#### 📊 {bus_number} — {month_label} {year} ({br_period}) Summary")
    s1, s2, s3, s4 = st.columns(4)
    with s1: _metric_card("📅 Present Days", str(full["present_days"]), sublabel=_sub("", "present_days", fmt_int))
    with s2: _metric_card("🏖️ On Leave", str(full["leave_days"]), sublabel=_sub("", "leave_days", fmt_int))
    with s3: _metric_card("🛣️ Actual KM", f"{full['actual_km']:,.0f}")
    with s4: _metric_card("🎯 Efficiency", f"{full['efficiency']}%", sublabel=_sub("", "efficiency", fmt_pct))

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
        _metric_card("Payment", f"₹{full['raw_payment']:,.0f}",
                     sublabel=_sub("tax/deduction se pehle", "raw_payment", fmt_rs))
    with p2:
        _metric_card("Final Payment", f"₹{full['final_payment']:,.0f}",
                     sublabel=_sub(f"{int(full['tax_pct']*100)}% tax + fixed deduction minus", "final_payment", fmt_rs))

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

    st.markdown("<br>", unsafe_allow_html=True)

    # ══════════════════════════════════════════════
    # 📒 HISAAB (ledger) — cards upar headline numbers dikhate hain;
    # yeh sheet Final Bachat ka poora calculation line-by-line dikhati hai
    # (purane Salary Savings box + Final Bachat gradient box ki jagah).
    # ══════════════════════════════════════════════
    body = _ledger_h("Final Bachat ka hisaab", "Final Payment − Diesel − Expenses − Expected Salary")
    body += _ledger_ln("Final Payment", fmt_rs(full["final_payment"]),
                       f"{int(full['tax_pct']*100)}% tax + fixed deduction minus")
    body += _ledger_ln(fuel, "− " + fmt_rs(full["diesel_cost"]), "", "minus")
    body += _ledger_ln("Vehicle expenses", "− " + fmt_rs(full["expenses"]), "", "minus")
    body += _ledger_ln("Expected driver salary", "− " + fmt_rs(full["expected_salary"]), "", "minus")
    _ledger_sheet(
        title="Hisaab",
        meta=f"{bus_number} · {month_label} {year} · {br_period}",
        body=body,
        total_label="Final Bachat",
        total_value=fmt_rs(final_bachat),
        negative=final_bachat < 0,
    )

    # Salary bachat (Expected − Paid) total ke neeche
    st.markdown(
        "<div class='ldg-sheet' style='margin-top:10px;padding-top:6px;padding-bottom:6px;'>"
        + _ledger_ln("Driver salary paid", fmt_rs(full["salary_paid"]))
        + _ledger_ln("Salary bachat (Expected − Paid)",
                     ("+ " if salary_savings >= 0 else "− ") + fmt_rs(abs(salary_savings)),
                     "", "good" if salary_savings >= 0 else "bad")
        + "</div>",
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
        st.caption(f"📅 Is period ({month_label} {year}, {br_period}) ke maintenance records:")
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
        bus_number, year, br_month, br_period, full, fuel, fuel_avg, unit,
        price, price_unit, expected_fuel_cost, data_note, salary_savings,
        final_bachat, maint, sal,
    )
    st.download_button(
        "📥 Download Full Report (PDF)", data=report_pdf,
        file_name=f"bus_report_{bus_number}_{date(2000, br_month, 1).strftime('%B')}_{year}_{br_period.replace('-', '_')}.pdf",
        mime="application/pdf", key=f"br_pdf_{bus_number}", width='stretch',
    )
