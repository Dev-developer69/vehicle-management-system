import calendar
import html as _html
import math
import time
import streamlit as st
from src.ui.confirm import confirm_button
import pandas as pd
from datetime import date, timedelta
from fpdf import FPDF
from httpx import TransportError

from src.screens.products_manager import _extract_data_from_image
from src.database.db import (
    save_vehicle_records, save_driver_salary, save_vehicle_expenses,
    get_vehicle_records, get_driver_salary, get_vehicle_expenses,
    get_salary_check, get_scheduled_km, get_diesel_summary,
    get_km_combines, save_km_combine, delete_km_combine,
    update_vehicle_expense, delete_vehicle_expense,
    update_driver_salary, delete_driver_salary,delete_vehicle_record,
    get_diesel_rate_payment, save_diesel_rate_payment,
    get_diesel_row_rates, save_diesel_row_rate,
    get_suppliers, save_supplier, delete_supplier, get_supplier_products,
    get_products, save_product, delete_product,
    get_requirements, save_requirement, fulfill_requirement, delete_requirement,
    save_fuel_fill, get_fuel_fills, update_fuel_fill, delete_fuel_fill,
    clear_fuel_fills_for_date, get_existing_fuel_fill_dates, replace_fuel_fill_for_date,
    migrate_diesel_to_fuel_fills, get_unmigrated_diesel_dates,
    get_vehicle_payment_config, save_vehicle_payment_config,
    get_duty_splits, save_duty_split, delete_duty_split,
    get_drivers_for_buses, check_driver_clash,  
)
from src.database.auth import is_view_only, can_see_finance, get_accessible_vehicles  # ✅ view-only + access checks
from src.database.config import supabase  # ✅ 80%/85% rule On/Off + period tax ko vehicle_payment_rate table me save/load ke liye

def _db_retry(fn, *args, tries=3, **kwargs):
    """Supabase (httpx) kabhi-kabhi purani idle connection band kar deta hai -> temporary TransportError.
    2-3 baar retry (naya connection khul jata hai). compute_payment_view ke DB reads isse chalte hain."""
    for attempt in range(tries):
        try:
            return fn(*args, **kwargs)
        except TransportError:
            if attempt == tries - 1:
                raise
            time.sleep(0.5 * (attempt + 1))


def _diesel_from_fills(df: pd.DataFrame, bus_number: str) -> pd.DataFrame:
    """Records table ke 'Diesel' column ka source of truth = fuel_fills (Diesel View). vehicle_records.diesel me sync
    kabhi miss ho sakta hai (jaise fill us date ka record banne se PEHLE add hua ho) — isliye jis date ka fill maujood hai
    uska total yahin se aata hai; fill na ho to purani vehicle_records value waisi hi rehti hai.
    df me 'Date' (YYYY-MM-DD string) aur 'Diesel' columns chahiye."""
    if df is None or df.empty or "Diesel" not in df.columns:
        return df
    try:
        ff = get_fuel_fills(bus_number, str(df["Date"].min()), str(df["Date"].max()))
    except Exception:
        return df
    if ff is None or ff.empty:
        return df
    fsum = (pd.to_numeric(ff["Quantity"], errors="coerce").fillna(0)
            .groupby(pd.to_datetime(ff["Date"]).dt.strftime("%Y-%m-%d")).sum())
    df = df.copy()
    df["Diesel"] = [fsum[d] if d in fsum.index else v for d, v in zip(df["Date"], df["Diesel"])]
    return df


def _bust_bus_cache(bus_number: str):
    """Diesel/CNG fill badalte hi is bus ke SAB cached views taaza karo — Vehicle Records ka Diesel column / Avg / fuel cards,
    View-only records, Bus Report (Single + All Buses). Pehle sirf Diesel View ka apna cache saaf hota tha, isliye baaki
    tabs purana diesel dikhate rahte the jab tak 'Load' na dabao."""
    ss = st.session_state
    for k in (f"fetched_{bus_number}", f"vo_fetched_{bus_number}", f"fills_df_{bus_number}"):
        ss.pop(k, None)
    for k in list(ss.keys()):
        if not isinstance(k, str):
            continue
        if k.startswith("br_report_") and f"_{bus_number}_" in k:      # Bus Report (single bus) cache
            ss.pop(k, None)
        elif k.startswith("br_all") and not k.endswith("_saved") and isinstance(ss.get(k), dict):
            ss[k].pop(bus_number, None)                                # All Buses: sirf is bus ki row dobara banegi


# ──────────────────────────────────────────────
# HELPER: Diesel vs CNG label (AT7389 is CNG)
# ──────────────────────────────────────────────
from src.config.vehicles import fuel_label, lf_663_buses  # noqa: E402  (registry se)


def _guard_bus(bus_number: str = "", finance: bool = False) -> bool:
    """Defense in depth: UI me chhupa hone par bhi, bus is user ko allowed na ho (ya finance page par view-only user ho)
    to page render hi nahi hota. Subordinate ke allowed buses vehicle_access se aate hain."""
    if bus_number and bus_number not in get_accessible_vehicles():
        st.error("❌ Is vehicle ka access aapko nahi diya gaya.")
        return False
    if finance and not can_see_finance():
        st.error("❌ Is page ka access aapko nahi hai.")
        return False
    return True


# ──────────────────────────────────────────────
# ✅ HELPER: Load Factor (LF) — official payment statement se verify kiya hua formula:
#     LF = (Income ÷ Actual KM) ÷ divisor      (% me, 2 decimal)
#   • divisor 0.676 : sab buses (default)
#   • divisor 0.663 : LF_663_BUSES me jo buses hain (66.3 = 100% LF par income/km) — statement ki har row se match
# Jis din KM ya Income 0/khali ho (On Leave, bus nahi chali), LF khali rehta hai.
# TOTAL row ka LF = Total Income ÷ Total Actual KM ÷ divisor (KM-weighted).
#
# ✅ 75% LF rule (sirf Standard method): LF 75% se upar jaye to 75% LF ke income se upar ke hisse par
#    payment nahi milta (statement: FINAL INCOME = 75% LF INCOME − tax). LF_EXCESS_SHARE se isko badla ja sakta hai:
#    0.0 = upar ke income ka payment nahi (statement jaisa) | 0.5 = upar ke income ka aadha milta.
# ──────────────────────────────────────────────
LF_DIVISOR = 0.676
LF_DIVISOR_CNG = 0.663
LF_663_BUSES = lf_663_buses()   # ✅ src/config/vehicles.py me "lf_663": True wali buses
LF_CAP_PCT = 75
LF_EXCESS_SHARE = 0.0


def _lf_divisor_for(bus_number) -> float:
    return LF_DIVISOR_CNG if str(bus_number or "").strip().upper() in LF_663_BUSES else LF_DIVISOR


def _load_factor(income, actual_km, bus_number=None):
    """bus_number na do to editable_grid jo divisor session me set karta hai wahi lagta hai (default 0.676)."""
    if income is None or actual_km is None or pd.isna(income) or pd.isna(actual_km):
        return None
    try:
        income, actual_km = float(income), float(actual_km)
    except (TypeError, ValueError):
        return None
    if actual_km <= 0 or income <= 0:
        return None
    div = _lf_divisor_for(bus_number) if bus_number else st.session_state.get("_lf_divisor", LF_DIVISOR)
    return round(income / actual_km / div, 2)


# ──────────────────────────────────────────────
# ✅ HELPER: Avg (km per L/kg) — Vehicle Records table ke "Avg" column ka rule:
#   • Diesel KM bhara ho (>0)  -> Diesel KM ÷ Diesel   (seedha)
#   • Diesel KM nahi bhara     -> Actual KM ÷ Diesel
#   • Diesel 0/khali ho        -> khali
# Combined (km-cycle) group me: group ka total Diesel KM / Actual KM aur total Diesel
# jod kar usi rule se ek Avg (group ki pehli row pe, HTML me merged cell).
# ──────────────────────────────────────────────
def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(f) else f


def _avg_value(diesel, diesel_km, actual_km):
    d = _num(diesel)
    if d is None or d <= 0:
        return None
    dk, ak = _num(diesel_km), _num(actual_km)
    if dk is not None and dk > 0:
        return round(dk / d, 2)
    if ak is not None and ak > 0:
        return round(ak / d, 2)
    return None


# ──────────────────────────────────────────────
# HELPER: Theme-aware HTML table — soft glass wrapper, violet-tint header,
# zebra rows, violet→pink TOTAL row. Colors bento_ui.py ke CSS variables
# (--fg, --line, --opaque, --shadow, --m1/--m2/--m3) se aate hain, isliye
# dark/light toggle ke saath badalte hain. Variables na milein (bento_layout()
# na chalaya ho) to dark fallback use hota hai — table tab bhi sahi dikhti hai.
# st.dataframe ke bajaye yahi use karo.
# ──────────────────────────────────────────────
_TBL_CSS = "".join(l.strip() for l in """<style>
.sp-tbl-wrap{overflow-x:auto;border-radius:18px;border:1px solid var(--line,rgba(255,255,255,.14));background:var(--opaque,rgba(14,18,32,.68));box-shadow:var(--shadow,0 10px 30px rgba(0,0,0,.25));}
.sp-tbl{width:100%;border-collapse:collapse;font-size:.88rem;color:var(--fg,#EBEEF8);}
.sp-tbl.compact{font-size:.8rem;}
.sp-tbl th{padding:12px 10px;text-align:left;white-space:nowrap;font-weight:600;letter-spacing:.2px;background:rgba(var(--m2,167,139,250),.20);color:var(--fg,#EBEEF8);border-bottom:1px solid var(--line,rgba(255,255,255,.14));}
.sp-tbl td{padding:10px;white-space:nowrap;border-bottom:1px solid var(--line,rgba(255,255,255,.14));color:var(--fg,#EBEEF8);}
.sp-tbl.compact th{padding:8px 6px;}
.sp-tbl.compact td{padding:6px;}
.sp-tbl tbody tr:nth-child(even) td{background:rgba(128,128,170,.07);}
.sp-tbl tbody tr:hover td{background:rgba(var(--m1,56,189,248),.10);}
.sp-tbl td.mg{text-align:center;vertical-align:middle;}
.sp-tbl td.mg-tip{cursor:help;}
.sp-tbl tbody tr.sp-total td{font-weight:700;font-size:.95rem;background:linear-gradient(90deg,rgba(var(--m2,167,139,250),.22),rgba(var(--m3,244,114,182),.16));border-bottom:none;}
.km-bad{color:#F87171;font-weight:800;}
.km-ok{color:#34D399;font-weight:800;}
</style>""".splitlines())


# ──────────────────────────────────────────────
# ✅ Final Payment HERO card — poori width, bada number, glow + per-KM chips.
# Colors bento_ui ke CSS variables (--fg, --line, --m2, --m3) se aate hain, isliye dark/light
# dono me chalta hai; variables na hon to dark fallback.
# ──────────────────────────────────────────────
_HERO_CSS = "".join(l.strip() for l in """<style>
@keyframes fpGlow{0%,100%{box-shadow:0 0 0 1px rgba(255,255,255,.06) inset,0 10px 34px rgba(var(--m3,244,114,182),.22),0 0 44px rgba(var(--m2,167,139,250),.18);}50%{box-shadow:0 0 0 1px rgba(255,255,255,.10) inset,0 14px 46px rgba(var(--m3,244,114,182),.38),0 0 70px rgba(var(--m2,167,139,250),.32);}}
.fp-hero{position:relative;overflow:hidden;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:22px;margin:12px 0 8px;padding:28px 34px;border-radius:24px;color:var(--fg,#EBEEF8);background:linear-gradient(120deg,rgba(var(--m2,167,139,250),.40),rgba(var(--m3,244,114,182),.32) 58%,rgba(255,179,71,.28));border:1.5px solid rgba(var(--m3,244,114,182),.60);animation:fpGlow 4s ease-in-out infinite;}
.fp-hero::before{content:"";position:absolute;inset:-50%;background:radial-gradient(circle at 18% 22%,rgba(255,255,255,.18),transparent 42%);pointer-events:none;}
.fp-main{position:relative;}
.fp-main .lbl{font-size:.9rem;font-weight:600;letter-spacing:.16em;text-transform:uppercase;opacity:.85;}
.fp-main .val{font-size:3.6rem;font-weight:800;line-height:1.08;margin:4px 0 2px;text-shadow:0 2px 18px rgba(var(--m3,244,114,182),.45);}
.fp-main .val.neg{color:#F87171;}
.fp-main .sub{font-size:.82rem;opacity:.75;}
.fp-chips{position:relative;display:flex;flex-wrap:wrap;gap:12px;}
.fp-chip{min-width:150px;padding:13px 18px;border-radius:16px;background:rgba(128,128,170,.18);border:1px solid var(--line,rgba(255,255,255,.18));backdrop-filter:blur(6px);}
.fp-chip .l{font-size:.76rem;opacity:.8;margin-bottom:2px;}
.fp-chip .v{font-size:1.45rem;font-weight:700;}
</style>""".splitlines())


def _cell(v):
    """NaN ya 'nan' string ko khali dikhao."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if str(v).strip().lower() == "nan":
        return ""
    # ✅ Security: DB ka text (driver/conductor naam, remark, category...) HTML table me unsafe_allow_html se render hota hai.
    # Escape na ho to edit-access wala koi bhi user HTML inject kar sakta hai (admin ke screen par chalega).
    return _html.escape(v) if isinstance(v, str) else v


def _render_html_table(df: pd.DataFrame, total_row: dict = None, compact: bool = False):
    # compact=True -> chhota padding/font (jyada columns wali tables ke liye, jaise Bus Report)
    cols = list(df.columns)
    html = [_TBL_CSS, f"<div class='sp-tbl-wrap'><table class='sp-tbl{' compact' if compact else ''}'><thead><tr>"]
    html += [f"<th>{c}</th>" for c in cols]
    html.append("</tr></thead><tbody>")

    for r in df.to_dict("records"):
        html.append("<tr>")
        for c in cols:
            html.append(f"<td>{_cell(r.get(c, ''))}</td>")
        html.append("</tr>")

    if total_row:
        html.append("<tr class='sp-total'>")
        for c in cols:
            html.append(f"<td>{total_row.get(c, '')}</td>")
        html.append("</tr>")

    html.append("</tbody></table></div>")
    st.markdown("".join(html).replace("\n", " "), unsafe_allow_html=True)


def _render_km_merged_table(display_df: pd.DataFrame, groups: list):
    """Renders display_df as an HTML table where Scheduled KM / Actual KM /
    Income cells for each group of 2+ dates are visually
    merged (rowspan) into a single SUMMED value, Excel-style — every other
    column stays per-row/unchanged. Multiple non-overlapping groups (of any
    size) supported at once.
    ✅ LF column (agar display_df me ho) bhi merge hota hai — group ke TOTAL
    Income / TOTAL Actual KM se nikla hua ek hi LF.
    Original row order (jaisa display_df me hai, e.g. descending date) ko
    zyada se zyada preserve karta hai — group ke members already adjacent
    hote hain to kuch nahi hilta, warna sirf unhi rows ko ek saath la kar
    minimum movement karta hai.
    Agar kisi purani/duplicate group ki wajah se dates OVERLAP karte hain
    (ek hi date do groups me ho), to baad wali overlapping group ko skip
    kar deta hai — taaki table half-broken na dikhe."""
    MERGE_COLS = ["Scheduled KM", "Actual KM", "Income"]
    rows = display_df.to_dict("records")

    rowspan_at = {}   # idx -> merge info, is row se rowspan shuru hoga
    skip_at    = set()  # baaki group-member rows ke indices (merge cells yaha skip honge)
    claimed_dates = set()  # ab tak jitni dates kisi group me use ho chuki hain
    group_breakdowns = []  # ✅ mobile-friendly breakdown (hover tooltip ki jagah tap se bhi dikhega)

    for group in groups:
        dates = group["dates"] if isinstance(group, dict) else group
        if any(d in claimed_dates for d in dates):
            continue  # overlapping/duplicate group — skip karo, warna table broken dikhegi
        idxs = [i for i, r in enumerate(rows) if r["Date"] in dates]
        if len(idxs) != len(dates) or len(idxs) < 2:
            continue
        idxs.sort()
        insert_at = idxs[0]

        # Group ke saare members ko ek contiguous block me la do (unka aapas
        # ka relative order preserve karte hue), taaki rowspan lag sake.
        extracted = [rows[i] for i in idxs]
        for i in sorted(idxs, reverse=True):
            rows.pop(i)
        rows[insert_at:insert_at] = extracted
        claimed_dates.update(dates)

        date_vals = [r["Date"] for r in extracted]
        col_vals  = {c: [pd.to_numeric(r.get(c), errors="coerce") for r in extracted] for c in MERGE_COLS}
        col_sums  = {c: sum(v for v in col_vals[c] if pd.notna(v)) for c in MERGE_COLS}
        group_lf  = _load_factor(col_sums["Income"], col_sums["Actual KM"])  # ✅ LF — group ke totals se
        # ✅ Avg — group ka total Diesel / Diesel KM / Actual KM se (rule: _avg_value)
        dsl_vals  = [_num(r.get("Diesel")) or 0.0 for r in extracted]
        dkm_vals  = [_num(r.get("Diesel KM")) or 0.0 for r in extracted]
        group_avg = _avg_value(sum(dsl_vals), sum(dkm_vals), col_sums["Actual KM"])

        _z = lambda v: 0.0 if pd.isna(v) else float(v)  # NaN -> 0 (tooltip me 'nan' na dikhe)
        lines = [
            f"{d} — Sch {_z(sch):.0f} / Actual {_z(act):.0f} / Income {_z(inc):,.0f}"
            for d, sch, act, inc in zip(
                date_vals, col_vals["Scheduled KM"], col_vals["Actual KM"], col_vals["Income"]
            )
        ]
        lines.append(
            f"Total — Sch {col_sums['Scheduled KM']:.0f} / Actual {col_sums['Actual KM']:.0f} "
            f"/ Income {col_sums['Income']:,.0f}"
            + (f" / LF {group_lf:.2f}" if group_lf is not None else "")
            + (f" / Avg {group_avg:.2f}" if group_avg is not None else "")
        )
        tooltip = "&#10;".join(lines)  # ✅ real "\n" nahi — markdown HTML block toot jata hai

        rowspan_at[insert_at] = {"sums": col_sums, "span": len(extracted), "tooltip": tooltip, "lf": group_lf, "avg": group_avg}
        group_breakdowns.append({
            "label": " + ".join(date_vals),
            "rows": [
                {"Date": d, "Scheduled KM": sch, "Actual KM": act, "Income": inc, "Diesel": dsl, "Diesel KM": dkm}
                for d, sch, act, inc, dsl, dkm in zip(
                    date_vals, col_vals["Scheduled KM"], col_vals["Actual KM"], col_vals["Income"], dsl_vals, dkm_vals
                )
            ],
            "total": {"Date": "TOTAL", **col_sums, "Diesel": sum(dsl_vals), "Diesel KM": sum(dkm_vals),
                      "LF": group_lf, "Avg": group_avg},
        })
        for i in range(insert_at + 1, insert_at + len(extracted)):
            skip_at.add(i)

    cols = list(display_df.columns)
    html = [_TBL_CSS, "<div class='sp-tbl-wrap'><table class='sp-tbl'><thead><tr>"]
    html += [f"<th>{c}</th>" for c in cols]
    html.append("</tr></thead><tbody>")

    for i, r in enumerate(rows):
        html.append("<tr>")
        for c in cols:
            if c in MERGE_COLS and i in rowspan_at:
                info = rowspan_at[i]
                html.append(f"<td class='mg mg-tip' rowspan='{info['span']}' title=\"{info['tooltip']}\">{info['sums'][c]:,.0f}</td>")
            elif c in MERGE_COLS and i in skip_at:
                continue  # rowspan se cover ho gaya
            elif c == "LF" and i in rowspan_at:
                # ✅ LF — group ke total Income/KM se, merged cell
                info = rowspan_at[i]
                lf_txt = "" if info["lf"] is None else f"{info['lf']:.2f}"
                html.append(f"<td class='mg' rowspan='{info['span']}'>{lf_txt}</td>")
            elif c == "LF" and i in skip_at:
                continue  # rowspan se cover ho gaya
            elif c == "Avg" and i in rowspan_at:
                # ✅ Avg — group ka total Diesel/KM se, merged cell
                info = rowspan_at[i]
                avg_txt = "" if info["avg"] is None else f"{info['avg']:.2f}"
                html.append(f"<td class='mg' rowspan='{info['span']}'>{avg_txt}</td>")
            elif c == "Avg" and i in skip_at:
                continue  # rowspan se cover ho gaya
            else:
                html.append(f"<td>{_cell(r.get(c, ''))}</td>")
        html.append("</tr>")

    html.append("</tbody></table></div>")
    st.markdown("".join(html).replace("\n", " "), unsafe_allow_html=True)
    groups_text = ", ".join(" + ".join(g["dates"] if isinstance(g, dict) else g) for g in groups)
    st.caption(f"🔗 Combined: {groups_text}")

    # ── ✅ Mobile-friendly breakdown — HTML 'title' hover tooltip phone pe
    # kaam nahi karta (koi hover event nahi hota touch devices pe), isliye
    # yahan ek tap-able expander me wahi breakdown dikhaya hai (desktop pe
    # bhi kaam karega, hover ke alawa). ──
    if group_breakdowns:
        with st.expander("📱 Combined KM/Income breakdown (tap to view)"):
            for gb in group_breakdowns:
                st.markdown(f"**🔗 {gb['label']}**")
                _render_html_table(pd.DataFrame(gb["rows"] + [gb["total"]]))


# ──────────────────────────────────────────────
# HELPER: Editor widget state → DataFrame
# ──────────────────────────────────────────────
def _apply_editor_state(original_df: pd.DataFrame, editor_state: dict) -> pd.DataFrame:
    if not editor_state:
        return original_df.copy()
    df = original_df.copy()
    for row_idx, changes in editor_state.get("edited_rows", {}).items():
        for col, val in changes.items():
            if row_idx < len(df):
                df.at[row_idx, col] = val
    added = editor_state.get("added_rows", [])
    if added:
        new_rows = pd.DataFrame(added)
        for col in df.columns:
            if col not in new_rows.columns:
                new_rows[col] = None
        df = pd.concat([df, new_rows[df.columns]], ignore_index=True)
    deleted = sorted(editor_state.get("deleted_rows", []), reverse=True)
    for row_idx in deleted:
        if row_idx < len(df):
            df = df.drop(index=row_idx).reset_index(drop=True)
    return df


# ──────────────────────────────────────────────
# HELPER: Total row builder
# ──────────────────────────────────────────────
def build_total_row(df: pd.DataFrame, numeric_cols: list, label_col: str = "Driver Name"):
    total = {}
    for col in df.columns:
        if col == label_col:
            total[col] = "TOTAL"
        elif col == "Avg":
            valid = pd.to_numeric(df["Avg"], errors="coerce").dropna()
            total[col] = round(float(valid.mean()), 2) if not valid.empty else 0.0
        elif col == "LF":
            # ✅ LF ka total sum nahi hota — Total Income ÷ Total Actual KM ÷ divisor
            _inc = pd.to_numeric(df["Income"], errors="coerce").fillna(0).sum()
            _km  = pd.to_numeric(df["Actual KM"], errors="coerce").fillna(0).sum()
            _lf  = _load_factor(_inc, _km)
            total[col] = _lf if _lf is not None else ""
        elif col in numeric_cols:
            total[col] = round(float(pd.to_numeric(df[col], errors="coerce").sum()), 3)
        else:
            total[col] = ""
    return pd.DataFrame({k: [v] for k, v in total.items()})


# ──────────────────────────────────────────────
# HELPER: Date range filter
# ──────────────────────────────────────────────
def _get_date_range(year, month, period):
    if period == "1-15":
        return pd.Timestamp(year, month, 1), pd.Timestamp(year, month, 15)
    elif period == "16-31":
        last_day = calendar.monthrange(year, month)[1]
        return pd.Timestamp(year, month, 16), pd.Timestamp(year, month, last_day)
    else:
        last_day = calendar.monthrange(year, month)[1]
        return pd.Timestamp(year, month, 1), pd.Timestamp(year, month, last_day)


# ──────────────────────────────────────────────
# HELPER: Year selector — ek hi jagah defined, poore app me (har file me)
# yahi use hota hai. Jab kabhi saal badalne ki range change karni ho
# (abhi: current year se 2 saal peeche tak), sirf yahin change karo.
# ──────────────────────────────────────────────
def year_options() -> list:
    this_year = date.today().year
    return list(range(this_year - 2, this_year + 1))


def year_selectbox(label: str = "Year", key: str = "year"):
    opts = year_options()
    return st.selectbox(label, options=opts, index=opts.index(date.today().year), key=key)


# ──────────────────────────────────────────────
# HELPER: Previous period shift (for Next flag)
# ──────────────────────────────────────────────
def shift_period_back(year, month, period):
    if period == "16-31":
        return pd.Timestamp(year, month, 1), pd.Timestamp(year, month, 15)
    else:
        prev_month = month - 1 if month > 1 else 12
        prev_year  = year if month > 1 else year - 1
        last_day   = calendar.monthrange(prev_year, prev_month)[1]
        return pd.Timestamp(prev_year, prev_month, 16), pd.Timestamp(prev_year, prev_month, last_day)


# ──────────────────────────────────────────────
# ✅ HELPER: Period mask (1-15 / 16-31 / 01-31) — "Next" flag aware.
#   • Next=False rows  -> apni date ke period me
#   • Next=True rows   -> AGLE period me (31-Sep Next hai to Oct 1-15 me aayegi)
#   • 01-31            -> dono halves ka union, har half apne Next-logic ke saath
#                         (isliye pichle month ki Next wali row is month ke 01-31 me aati hai,
#                          aur is month ke 16-31 ki Next wali row agle month me chali jaati hai)
# df me 'Date' (Timestamp) aur 'Next' (bool) columns hone chahiye.
# ──────────────────────────────────────────────
def _period_mask(df: pd.DataFrame, year: int, month: int, period: str):
    if period == "01-31":
        return _period_mask(df, year, month, "1-15") | _period_mask(df, year, month, "16-31")
    start, end           = _get_date_range(year, month, period)
    prev_start, prev_end = shift_period_back(year, month, period)
    normal  = (df["Date"] >= start) & (df["Date"] <= end) & (df["Next"] == False)
    shifted = (df["Date"] >= prev_start) & (df["Date"] <= prev_end) & (df["Next"] == True)
    return normal | shifted


def _eff_half(d, is_next: bool) -> str:
    """Row asli me kaunse half (1-15 / 16-31) ki ginti me aati hai (Next flag ke baad)."""
    if not is_next:
        return "1-15" if d.day <= 15 else "16-31"
    return "16-31" if d.day <= 15 else "1-15"


# ──────────────────────────────────────────────
# ✅ HELPER: KM health — Actual KM ÷ Scheduled KM (period ke total se).
#   1-15 / 16-31 : 80% se kam -> RED
#   01-31        : 85% se kam -> RED
# ──────────────────────────────────────────────
KM_THRESHOLD = {"1-15": 80, "16-31": 80, "01-31": 85}


def _km_health(df: pd.DataFrame, period: str):
    sched = pd.to_numeric(df["Scheduled KM"], errors="coerce").fillna(0).sum()
    act   = pd.to_numeric(df["Actual KM"], errors="coerce").fillna(0).sum()
    if sched <= 0:
        return None
    pct, thr = act / sched * 100, KM_THRESHOLD.get(period, 80)
    return {"pct": pct, "thr": thr, "bad": pct < thr, "act": act, "sched": sched}


# ──────────────────────────────────────────────
# ✅ HELPER: KM shortfall deduction rules (Payment Summary me On/Off radio se)
#   80% rule — har half-period (1-15 / 16-31) ALAG check hota hai.
#              Kam pade to deduction us period ke bill se katta hai.
#   85% rule — dono halves COMBINE (poora month) check hota hai, aur deduction
#              sirf 2nd period (16-31) ke bill me lagta hai (1-15 me kuch nahi).
#   Deduction = shortfall KM × Rate per KM, Final Payment me se minus.
#   85% ke shortfall me wo KM dobara nahi gine jate jinka 80% rule me pehle hi
#   deduction ho chuka hai (double deduction se bachne ke liye).
# ──────────────────────────────────────────────
HALF_THRESHOLD_PCT  = 80
MONTH_THRESHOLD_PCT = 85


def _month_half_stats(records_df: pd.DataFrame, year: int, month: int) -> dict:
    """{'1-15': (scheduled, actual), '16-31': (scheduled, actual)} — poore month ka,
    'Next' flag aware (01-31 view jaisa hi). records_df = get_vehicle_records() ka poora df."""
    out = {"1-15": (0.0, 0.0), "16-31": (0.0, 0.0)}
    if records_df is None or records_df.empty:
        return out
    d = records_df.copy()
    d["Date"] = pd.to_datetime(d["Date"])
    if "Next" not in d.columns:
        d["Next"] = False
    d = d[_period_mask(d, year, month, "01-31")]
    if d.empty:
        return out
    halves = pd.Series([_eff_half(_d, bool(_n)) for _d, _n in zip(d["Date"], d["Next"])],
                       index=d.index, dtype=object)
    sch = pd.to_numeric(d["Scheduled KM"], errors="coerce").fillna(0)
    act = pd.to_numeric(d["Actual KM"], errors="coerce").fillna(0)
    for h in out:
        out[h] = (float(sch[halves == h].sum()), float(act[halves == h].sum()))
    return out


def _round_km(x: float) -> int:
    """Shortfall KM ko round-off (half-up: 294.5 -> 295), phir rate se multiply hota hai."""
    return int(math.floor(x + 0.5))


def get_km_rules(bus_number: str) -> dict:
    """vehicle_payment_rate table se 80% / 85% rule ka On/Off. Row ya column na ho
    (ya network error) to dono On (default)."""
    out = {"rule80_on": True, "rule85_on": True}
    try:
        res = (supabase.table("vehicle_payment_rate").select("rule80_on, rule85_on")
               .eq("bus_number", bus_number).execute())
        row = (res.data or [None])[0]
        if row:
            out["rule80_on"] = row.get("rule80_on") is not False
            out["rule85_on"] = row.get("rule85_on") is not False
    except Exception:
        pass   # columns abhi bane nahi (SQL nahi chali) ya network issue — default On
    return out


def save_km_rules(bus_number: str, rule80_on: bool, rule85_on: bool) -> bool:
    """upsert — sirf ye 2 columns badalte hain, baaki payment config jaisa tha waisa."""
    try:
        supabase.table("vehicle_payment_rate").upsert(
            {"bus_number": bus_number, "rule80_on": bool(rule80_on), "rule85_on": bool(rule85_on)},
            on_conflict="bus_number",
        ).execute()
        return True
    except Exception as e:
        st.error(f"❌ 80%/85% rule save nahi hua (SQL chali? columns bane?): {e}")
        return False


# ──────────────────────────────────────────────
# ✅ Period Tax (user-defined) — har bus ka "ek poore half-period (1-15 / 16-31) ka tax".
# vehicle_payment_rate.period_tax column me save hota hai (SQL:
#   alter table vehicle_payment_rate add column if not exists period_tax numeric default 11700;)
# Row/column na ho ya network error ho to PERIOD_TAX (11,700) default.
# ──────────────────────────────────────────────
def get_period_tax_cfg(bus_number: str) -> dict:
    """{'current': float, 'history': [{'from': 'YYYY-MM-DD', 'amount': float}, ...]} (from ke hisaab se sorted).
    history = us period ki start date jisse naya amount lagu hua. Row/column na ho to default 11,700."""
    out = {"current": float(PERIOD_TAX), "history": []}
    try:
        res = (supabase.table("vehicle_payment_rate").select("period_tax, period_tax_history")
               .eq("bus_number", bus_number).execute())
        row = (res.data or [None])[0]
        if row:
            if row.get("period_tax") is not None:
                out["current"] = float(row["period_tax"])
            out["history"] = sorted(
                [{"from": str(h["from"]), "amount": float(h["amount"])}
                 for h in (row.get("period_tax_history") or [])
                 if h.get("from") is not None and h.get("amount") is not None],
                key=lambda h: h["from"],
            )
    except Exception:
        pass   # columns abhi bane nahi (SQL nahi chali) ya network issue — default 11,700
    return out


def tax_for_period(cfg: dict, period_start) -> float:
    """Is period (start date) pe jo tax amount lagu tha — history me se latest entry jiska 'from' <= period_start."""
    ps = pd.Timestamp(period_start).strftime("%Y-%m-%d")
    applicable = [h for h in cfg["history"] if h["from"] <= ps]
    if applicable:
        return float(applicable[-1]["amount"])
    if cfg["history"]:
        return float(cfg["history"][0]["amount"])
    return float(cfg["current"])


def save_period_tax(bus_number: str, cfg: dict, amount: float, from_date) -> bool:
    """Naya amount from_date (period ki start date) se lagu — usse pehle ke periods purane amount pe hi rahenge.
    Pehli baar save ho to purana amount (cfg['current']) base entry ban jata hai."""
    hist = [dict(h) for h in cfg["history"]]
    if not hist:
        hist = [{"from": "1900-01-01", "amount": float(cfg["current"])}]
    fd = pd.Timestamp(from_date).strftime("%Y-%m-%d")
    hist = [h for h in hist if h["from"] != fd]
    hist.append({"from": fd, "amount": float(amount)})
    hist.sort(key=lambda h: h["from"])
    try:
        supabase.table("vehicle_payment_rate").upsert(
            {"bus_number": bus_number, "period_tax": float(hist[-1]["amount"]), "period_tax_history": hist},
            on_conflict="bus_number",
        ).execute()
        return True
    except Exception as e:
        st.error(f"❌ Period tax save nahi hua (SQL chali? columns bane?): {e}")
        return False


# ──────────────────────────────────────────────
# ✅ PERIOD ADJUSTMENTS — vehicle_payment_rate me 2 jsonb columns (har period ka alag, key = "YYYY-MM-<half>"):
#   divyanjan     : {"2026-11-1-15": 10209}
#   period_adjust : {"2026-11-16-31": {"inc_refund": 4795, "refund80": 69667, "lf_payback": 17538,
#                                      "due_recovery": 56668, "leave_ded": 600, "penalty_arm": 200}}
#   • Divyanjan            : Net Income = Income − Divyanjan (Standard me LF / 75% rule, IPKM me IPKM isi par)
#   • Statement items (dono methods): Gross Payment = Payment + Income refund + Refund of 80% − Last month due recovery;
#                            TDS isi gross par; Leave deduction aur Penalty by ARM TDS ke baad (OTHER DEDUCTION)
#   • lf_payback           : 75% LF se upar ke income ka (poora usi period me kat-ta hai) aadha hissa baad ke period me payback (+)
#   SQL (ek baar):  alter table vehicle_payment_rate add column if not exists divyanjan jsonb default '{}'::jsonb;
#                   alter table vehicle_payment_rate add column if not exists period_adjust jsonb default '{}'::jsonb;
#                   notify pgrst, 'reload schema';
# ✅ Save hamesha DB se TAAZA data padh ke uspe badlav karta hai (purane cache pe nahi) — pehle ek tab/device ka save
#    doosre ke save ko mita sakta tha. Taaza data na padh paye to save rok diya jata hai (kuch mitta nahi).
# ──────────────────────────────────────────────
ADJ_FIELDS = [
    ("inc_refund",   "Income refund (+)"),
    ("refund80",     "Refund of 80% (+)"),
    ("lf_payback",   "75% LF payback (+)"),
    ("due_recovery", "Last month due recovery (−)"),
    ("leave_ded",    "Leave deduction (−)"),
    ("penalty_arm",  "Penalty by ARM (−)"),
]
# ✅ Har field ka role — payment me kahan lagta hai. NAYA FIELD jodna ho to sirf ADJ_FIELDS + yahan ek line.
#   "add"  : Gross Payment me jodta hai (TDS se pehle)       "rec"  : Gross Payment se minus (TDS se pehle)
#   "post" : TDS ke baad minus (OTHER DEDUCTION)
# Vehicle Records aur Bus Report dono isi se chalte hain (compute_payment_view), isliye dono jagah apne aap lag jata hai.
ADJ_ROLE = {"inc_refund": "add", "refund80": "add", "lf_payback": "add",
            "due_recovery": "rec", "leave_ded": "post", "penalty_arm": "post"}


def _div_key(year, month, half) -> str:
    return f"{int(year)}-{int(month):02d}-{half}"


def _fmt_pk(k: str) -> str:
    """'2026-11-1-15' -> '1-15 Nov 2026'"""
    try:
        y, m, h = k.split("-", 2)
        return f"{h} {date(2000, int(m), 1).strftime('%b')} {y}"
    except Exception:
        return k


def _prev_period(year, month, half):
    """Is period se theek pehle ka period (16-31 -> usi mahine ka 1-15; 1-15 -> pichle mahine ka 16-31)."""
    if half == "16-31":
        return year, month, "1-15"
    return (year, month - 1, "16-31") if month > 1 else (year - 1, 12, "16-31")


def _lf_excess_of(records_df, bus_number, year, month, half, div_cfg):
    """Kisi period ka 75% LF cut -> (excess, net_income, km). Net Income = Income − saved Divyanjan; cap = 75 × divisor × KM."""
    if records_df is None or records_df.empty:
        return 0.0, 0.0, 0.0
    d = records_df.copy()
    d["Date"] = pd.to_datetime(d["Date"])
    if "Next" not in d.columns:
        d["Next"] = False
    d = d[_period_mask(d, year, month, half)]
    inc = float(pd.to_numeric(d["Income"], errors="coerce").fillna(0).sum()) if "Income" in d.columns else 0.0
    km  = float(pd.to_numeric(d["Actual KM"], errors="coerce").fillna(0).sum())
    net = max(inc - float(div_cfg.get(_div_key(year, month, half), 0.0)), 0.0)
    return max(net - LF_CAP_PCT * _lf_divisor_for(bus_number) * km, 0.0), net, km


def _read_period_row(bus_number: str, strict: bool = False) -> dict:
    try:
        res = (supabase.table("vehicle_payment_rate").select("divyanjan, period_adjust")
               .eq("bus_number", bus_number).execute())
        return (res.data or [{}])[0] or {}
    except Exception:
        if strict:
            raise
        return {}   # column abhi bana nahi (SQL nahi chali) ya network issue


def _parse_div(row: dict) -> dict:
    d = (row or {}).get("divyanjan") or {}
    return {str(k): float(v) for k, v in d.items() if v is not None}


def _parse_adj(row: dict) -> dict:
    d = (row or {}).get("period_adjust") or {}
    return {str(k): {str(f): float(v) for f, v in (vals or {}).items() if v is not None} for k, vals in d.items()}


def get_divyanjan_cfg(bus_number: str) -> dict:
    return _parse_div(_read_period_row(bus_number))


def get_adjust_cfg(bus_number: str) -> dict:
    return _parse_adj(_read_period_row(bus_number))


def save_divyanjan(bus_number: str, updates: dict) -> bool:
    """updates = {period_key: amount}. amount 0 ho to us period ki entry hat jati hai."""
    try:
        cur = _parse_div(_read_period_row(bus_number, strict=True))
    except Exception as e:
        st.error(f"❌ Divyanjan save nahi hua — taaza data padh nahi paya (SQL chali? column bana?): {e}")
        return False
    for k, v in updates.items():
        if float(v) > 0:
            cur[k] = float(v)
        else:
            cur.pop(k, None)
    try:
        supabase.table("vehicle_payment_rate").upsert({"bus_number": bus_number, "divyanjan": cur}, on_conflict="bus_number").execute()
        return True
    except Exception as e:
        st.error(f"❌ Divyanjan save nahi hua: {e}")
        return False


_OBSOLETE_ADJ = ("leave_return", "lf_excess_pct")   # hataya hua field — purane saved data me ho to save par saaf ho jata hai


def save_adjust(bus_number: str, updates: dict) -> bool:
    """updates = {period_key: {field: amount}}. amount 0 ho to wo field hat jata hai (saari fields 0 -> period hat jata hai)."""
    try:
        cur = _parse_adj(_read_period_row(bus_number, strict=True))
    except Exception as e:
        st.error(f"❌ Adjustments save nahi hue — taaza data padh nahi paya (SQL chali? column bana?): {e}")
        return False
    for k, fields in updates.items():
        d = cur.setdefault(k, {})
        for _o in _OBSOLETE_ADJ:
            d.pop(_o, None)
        for f, v in fields.items():
            if float(v) > 0:
                d[f] = float(v)
            else:
                d.pop(f, None)
        if not d:
            cur.pop(k, None)
    try:
        supabase.table("vehicle_payment_rate").upsert({"bus_number": bus_number, "period_adjust": cur}, on_conflict="bus_number").execute()
        return True
    except Exception as e:
        st.error(f"❌ Adjustments save nahi hue: {e}")
        return False


def _shortfall_deductions(stats: dict, half: str, rate, rule80: bool, rule85: bool) -> dict:
    """stats = _month_half_stats() ka output; half = jo view khula hai ('1-15' / '16-31' / '01-31').
    rate = float (sab halves ke liye same) YA dict {'1-15': r, '16-31': r, '_default': r} (half-wise rate).
    Return: is VIEW ke payment me jo deduction lagna hai (₹) + uske KM/percent/rate details."""
    _r = (lambda h: rate.get(h, rate.get("_default", 0.0))) if isinstance(rate, dict) else (lambda h: rate)
    res = {"ded80": 0.0, "ded85": 0.0, "km80": {}, "km85": 0.0,
           "pct": {}, "month_pct": None, "rate80": {}, "rate85": 0.0}

    # ── 80% — har half alag. covered = 80% rule me jitne KM ka deduction ho chuka (dono halves) ──
    covered = 0.0
    for h, (s_, a) in stats.items():
        if s_ > 0:
            res["pct"][h] = a / s_ * 100
            if rule80 and a / s_ * 100 < HALF_THRESHOLD_PCT:
                short = _round_km(HALF_THRESHOLD_PCT / 100 * s_ - a)   # KM round-off, phir rate se multiply
                if short > 0:
                    res["km80"][h] = short
                    covered += short
    view_halves = ["1-15", "16-31"] if half == "01-31" else [half]
    res["rate80"] = {h: _r(h) for h in view_halves}
    res["ded80"] = sum(res["km80"].get(h, 0.0) * _r(h) for h in view_halves)

    # ── 85% — dono halves combine; sirf 2nd period (16-31) ya poore month (01-31) view me lagta hai.
    # Deduction 16-31 ke bill se katta hai, isliye rate bhi 16-31 ka. ──
    s_m = sum(s_ for s_, _ in stats.values())
    a_m = sum(a for _, a in stats.values())
    if s_m > 0:
        res["month_pct"] = a_m / s_m * 100
        if rule85 and half in ("16-31", "01-31") and res["month_pct"] < MONTH_THRESHOLD_PCT:
            short = max(0, _round_km(MONTH_THRESHOLD_PCT / 100 * s_m - a_m) - covered)   # KM round-off, phir rate se multiply
            res["km85"] = short
            res["rate85"] = _r("16-31")
            res["ded85"] = short * res["rate85"]
    return res


def _total_dict_with_km_flag(total_row: pd.DataFrame, health):
    """TOTAL row ka dict; Actual KM cell health ke hisaab se red/green."""
    d = total_row.iloc[0].to_dict()
    if health and "Actual KM" in d:
        d["Actual KM"] = f"<span class='{'km-bad' if health['bad'] else 'km-ok'}'>{d['Actual KM']}</span>"
    return d


def _km_cards(health, df: pd.DataFrame, bus_number: str):
    """3 cards (plain metric, poori row me barabar): Actual KM / Efficiency /
    Diesel (ya CNG). Efficiency ke label me 🔴 (target se kam) ya 🟢 (theek) — target 80%, 01-31 me 85%."""
    fuel  = fuel_label(bus_number)
    unit  = "kg" if fuel == "CNG" else "L"
    sched = pd.to_numeric(df["Scheduled KM"], errors="coerce").fillna(0).sum()
    act   = pd.to_numeric(df["Actual KM"], errors="coerce").fillna(0).sum()
    qty   = pd.to_numeric(df["Diesel"], errors="coerce").fillna(0).sum()
    avgs  = pd.to_numeric(df["Avg"], errors="coerce").dropna()

    k1, k2, k3 = st.columns(3)   # row me sirf 3 cards, poori width me
    _days_run = int((pd.to_numeric(df["Actual KM"], errors="coerce").fillna(0) > 0).sum())
    k1.metric("🛣️ Actual KM", f"{act:,.0f}",
              help=f"Is period ki saari rows ke Actual KM ka total ({_days_run} din bus chali)\n\n= **{act:,.0f} KM**\n\nScheduled KM total = {sched:,.0f}")
    if health:
        icon = "🔴" if health["bad"] else "🟢"
        k2.metric(f"{icon} Efficiency ({'<' if health['bad'] else '≥'}{health['thr']}%)", f"{health['pct']:.1f}%",
                  help=f"Actual KM ÷ Scheduled KM × 100\n\n= {act:,.0f} ÷ {sched:,.0f} × 100 = **{health['pct']:.1f}%**\n\nTarget {health['thr']}% — usse kam ho to 🔴, warna 🟢")
    else:
        k2.metric("🎯 Efficiency", "—", help="Is period me Scheduled KM nahi hai")
    k3.metric(f"⛽ {fuel}", f"{qty:,.1f} {unit}" if qty > 0 else "—",
              help=(f"Is period ke saare {fuel} ka total = **{qty:,.1f} {unit}**\n\nAvg = har row ke Avg (km/{unit}) ka average = **{avgs.mean():.2f} km/{unit}**"
                    if not avgs.empty else f"Is period ka {fuel} data nahi"))


# ──────────────────────────────────────────────
# ✅ HELPER: Ek period ka Payment (Standard / IPKM Slab) — Payment Summary + Bus Report jaisa formula.
# ──────────────────────────────────────────────
PERIOD_TAX = 11700  # ✅ ek poore half-period (1-15 / 16-31) ka DEFAULT tax — ab per-bus user define karta hai (vehicle_payment_rate.period_tax)


def _half_days(d) -> int:
    """d jis half-period (1-15 / 16-end) me hai, uske kul din (15, ya 16/14/13 month ke hisaab se)."""
    last = calendar.monthrange(d.year, d.month)[1]
    return 15 if d.day <= 15 else last - 15


def period_tax(start, end, upto=None, per_period=PERIOD_TAX) -> float:
    """[start, end] (inclusive) ka tax, upto (default: aaj) tak ke dino ke liye.
    Har half-period ka tax `per_period` (default 11,700; ab user-defined) hai, bas daily split: per_period / us half ke din.
    Poora/purana period = per_period; chal rahe period me sirf ab tak ke din ka tax katta hai."""
    d, last = pd.Timestamp(start).date(), pd.Timestamp(end).date()
    last = min(last, pd.Timestamp(upto).date() if upto else date.today())
    total = 0.0
    while d <= last:
        total += per_period / _half_days(d)
        d += timedelta(days=1)
    return round(total, 2)


def _tax_calc_lines(spans, upto=None) -> str:
    """period_tax() ka hisaab text me (per-period amount ÷ din = per-din × kitne din) — tooltip ke liye."""
    last_ok = pd.Timestamp(upto).date() if upto else date.today()
    lines, total = [], 0.0
    for s_, e_, amt in spans:
        d, last = pd.Timestamp(s_).date(), min(pd.Timestamp(e_).date(), last_ok)
        buckets = {}
        while d <= last:
            b = buckets.setdefault((d.year, d.month, d.day <= 15), {"hd": _half_days(d), "n": 0, "first": d, "last": d})
            b["n"] += 1
            b["last"] = d
            d += timedelta(days=1)
        for b in buckets.values():
            per_day = amt / b["hd"]
            t = per_day * b["n"]
            total += t
            rng = b["first"].strftime("%d %b") if b["n"] == 1 else f"{b['first'].strftime('%d')}–{b['last'].strftime('%d %b')}"
            lines.append(f"₹{amt:,.0f} ÷ {b['hd']} din = ₹{per_day:,.2f}/din × {b['n']} din ({rng}) = ₹{t:,.0f}")
    if not lines:
        return "Is period ke abhi koi din nahi hue — tax ₹0"
    if len(lines) > 1:
        lines.append(f"**Total = ₹{total:,.0f}**")
    return "\n\n".join(lines)


def _calc_payment(method, income, km, rate, threshold, deduction, final_deduction, tax=PERIOD_TAX, pre_tax_deduction=0.0):
    # Har rupee amount pehle round hota hai, phir usi se aage calculation (jo screen par dikhe wahi jude/kate)
    def rs(x):
        return int(math.floor(float(x) + 0.5 + 1e-9))

    income, tax = rs(income), rs(tax)
    pre_tax_deduction, final_deduction = rs(pre_tax_deduction), rs(final_deduction)
    km_cost, ipkm, slab = 0, None, None

    if method == "standard":
        km_cost = rs(km * rate)
        raw     = income - km_cost - tax
        tax_pct = 0.01
    else:
        ipkm = round((income - tax) / km, 2) if km > 0 else 0
        if ipkm < threshold:
            raw, slab = rs((ipkm - deduction) * km), "Below threshold"
        else:
            raw, slab = rs((threshold - deduction) * km), "At/Above threshold"
        tax_pct = 0.02

    net        = raw - pre_tax_deduction
    tax_amount = rs(max(net, 0) * tax_pct)
    return {"raw": raw, "pre_tax_ded": pre_tax_deduction, "net": net,
            "tax_pct": tax_pct, "tax_amount": tax_amount,
            "final": net - tax_amount - final_deduction,
            "km_cost": km_cost, "ipkm": ipkm, "slab": slab}


# ══════════════════════════════════════════════════════════════
# ✅ SINGLE SOURCE OF TRUTH — kisi bhi view (1-15 / 16-31 / 01-31) ka poora payment hisaab YAHAN hota hai.
# Vehicle Records ka Payment Summary aur Bus Report (Single + All Buses) dono isi ko call karte hain.
# Payment ka koi bhi rule badalna ho (tax, shortfall, divyanjan, 75% LF, statement items, naya adjustment field)
# to SIRF isi function (aur ADJ_FIELDS / ADJ_ROLE) me badlo — Bus Report me kuch nahi badalna.
#
# vr_sub : is view ki vehicle-records rows (Date, Income, Actual KM, Next columns chahiye) — Next-flag aware filter ke baad.
# all_vr : bus ke POORE vehicle records (80%/85% shortfall poore month se nikalta hai).
# Optional overrides (Vehicle Records page apne live widget values deta hai; Bus Report kuch nahi deta -> DB ki saved values):
#   cfg {method, rate, ipkm_threshold, ipkm_deduction, final_deduction}, rules {rule80_on, rule85_on},
#   tax_cfg / tax_override (agar user ne tax box badla hai), div_cfg, adj_cfg.
# NOTE: IPKM me fuel (diesel/CNG) yahan minus NAHI hota — caller apne hisaab se minus kare.
# ══════════════════════════════════════════════════════════════
def compute_payment_view(bus_number, vr_sub, year, month, half, all_vr=None, *, cfg=None, rules=None,
                         tax_cfg=None, tax_override=None, div_cfg=None, adj_cfg=None) -> dict:
    cfg = cfg or _db_retry(get_vehicle_payment_config, bus_number)
    method, rate = cfg["method"], float(cfg["rate"])
    threshold, deduction = cfg["ipkm_threshold"], cfg["ipkm_deduction"]
    rules = rules or get_km_rules(bus_number)
    if tax_cfg is None:
        tax_cfg = get_period_tax_cfg(bus_number)
    if div_cfg is None or adj_cfg is None:
        _prow = _read_period_row(bus_number)
        div_cfg = _parse_div(_prow) if div_cfg is None else div_cfg
        adj_cfg = _parse_adj(_prow) if adj_cfg is None else adj_cfg
    if all_vr is None:
        all_vr = _db_retry(get_vehicle_records, bus_number)
    amt_for = (lambda ps: float(tax_override)) if tax_override is not None else (lambda ps: tax_for_period(tax_cfg, ps))

    empty = vr_sub is None or vr_sub.empty
    fd = 0.0 if empty else float(cfg["final_deduction"])   # khali period/half par koi tax / deduction nahi
    start, end = _get_date_range(year, month, half)
    view_halves = ["1-15", "16-31"] if half == "01-31" else [half]

    # ── Payment groups: 01-31 me har half alag (apna tax + apna slab), baaki me ek hi ──
    total_income = total_km = 0.0
    groups, group_halves, tax_spans = [], [], []
    if not empty:
        _d   = pd.to_datetime(vr_sub["Date"])
        _nx  = vr_sub["Next"] if "Next" in vr_sub.columns else [False] * len(vr_sub)
        _inc = pd.to_numeric(vr_sub["Income"], errors="coerce").fillna(0)
        _km  = pd.to_numeric(vr_sub["Actual KM"], errors="coerce").fillna(0)
        total_income, total_km = float(_inc.sum()), float(_km.sum())
        if half == "01-31":
            _hf = pd.Series([_eff_half(x, bool(n)) for x, n in zip(_d, _nx)], index=vr_sub.index, dtype=object)
            for h in ("1-15", "16-31"):
                hi, hk = float(_inc[_hf == h].sum()), float(_km[_hf == h].sum())
                if hi > 0 or hk > 0:                       # khali half ka tax/deduction nahi lagta
                    hs, he = _get_date_range(year, month, h)
                    groups.append((hi, hk, period_tax(hs, he, per_period=amt_for(hs))))
                    group_halves.append(h)
                    tax_spans.append((hs, he, amt_for(hs)))
    if not groups:
        groups = [(total_income, total_km, 0.0 if empty else period_tax(start, end, per_period=amt_for(start)))]
        group_halves = ["16-31"] if half == "01-31" else [half]
        tax_spans = [] if empty else [(start, end, amt_for(start))]

    # ── KM shortfall deductions (80% period-wise + 85% monthly, 2nd period me) — TAX SE PEHLE minus ──
    ded_rate = rate if method == "standard" else float(deduction)
    stats = _month_half_stats(all_vr, year, month)
    sf = _shortfall_deductions(stats, half, ded_rate, rules["rule80_on"], rules["rule85_on"])
    shortfall_total = sf["ded80"] + sf["ded85"]
    half_pre = {h: sf["km80"].get(h, 0) * ded_rate for h in view_halves}   # 80% — apne period ke payment se
    half_pre["16-31"] = half_pre.get("16-31", 0.0) + sf["ded85"]            # 85% — 2nd period (16-31) ke payment se
    pre_by_group = [half_pre.get(h, 0.0) for h in group_halves]
    leftover = shortfall_total - sum(pre_by_group)                          # kisi half ka group nahi bana to last group se
    if pre_by_group and leftover > 0.005:
        pre_by_group[-1] += leftover
    if empty:
        pre_by_group = [0.0] * len(pre_by_group)

    # ── Divyanjan + Statement items (DB me saved) ──
    div_vals = {h: float(div_cfg.get(_div_key(year, month, h), 0.0)) for h in view_halves}
    adj_vals = {h: {f: float(adj_cfg.get(_div_key(year, month, h), {}).get(f, 0.0)) for f, _ in ADJ_FIELDS}
                for h in view_halves}
    lf_div = _lf_divisor_for(bus_number)
    add_g, rec_g, post_g, lf_rows, pay_groups = [], [], [], [], []
    tot = {f: 0.0 for f, _ in ADJ_FIELDS}
    for gi, (inc_g, km_g, tax_g) in enumerate(groups):
        gh = group_halves[gi]
        av = {} if empty else adj_vals.get(gh, {})
        for f, _ in ADJ_FIELDS:
            tot[f] += float(av.get(f, 0.0))
        add  = sum(float(av.get(f, 0.0)) for f, _ in ADJ_FIELDS if ADJ_ROLE.get(f) == "add")
        rec  = sum(float(av.get(f, 0.0)) for f, _ in ADJ_FIELDS if ADJ_ROLE.get(f) == "rec")
        post = sum(float(av.get(f, 0.0)) for f, _ in ADJ_FIELDS if ADJ_ROLE.get(f) == "post")
        add_g.append(add); rec_g.append(rec); post_g.append(post)
        pre_by_group[gi] = pre_by_group[gi] - add + rec

        # Net Income = Income − Divyanjan, phir 75% LF rule (sirf Standard) — cap = 75 × divisor × KM
        dv, sh = (0.0 if empty else div_vals.get(gh, 0.0)), LF_EXCESS_SHARE
        net_i = max(inc_g - dv, 0.0)
        if method == "standard" and km_g > 0 and net_i > 0:
            lf_v  = net_i / km_g / lf_div
            cap_v = LF_CAP_PCT * lf_div * km_g
            exc_v = max(net_i - cap_v, 0.0)
            pay_i = net_i - exc_v * (1 - sh)      # 75% LF se upar ka income usi period me nahi milta (aadha baad me payback)
        else:
            lf_v, cap_v, exc_v, pay_i = None, None, 0.0, net_i
        lf_rows.append({"lf": lf_v, "cap": cap_v, "exc": exc_v, "inc": net_i, "gross": inc_g, "div": dv, "km": km_g, "share": sh})
        pay_groups.append((pay_i, km_g, tax_g))

    res = [_calc_payment(method, pi, k, rate, threshold, deduction, fd, t, pd_)
           for (pi, k, t), pd_ in zip(pay_groups, pre_by_group)]

    final = sum(r["final"] for r in res) - sum(post_g)    # post (leave / penalty...) TDS ke baad minus
    info = {"divyanjan": sum(r["div"] for r in lf_rows),
            "lf_cut": sum(r["exc"] * (1 - r["share"]) for r in lf_rows),
            "adj_add": sum(add_g), "adj_rec": sum(rec_g), "adj_post": sum(post_g), **tot}
    return {
        "method": method, "total_income": total_income, "total_km": total_km,
        "groups": groups, "group_halves": group_halves, "n_periods": len(groups), "tax_spans": tax_spans,
        "ded_rate": ded_rate, "stats": stats, "sf": sf, "shortfall_total": shortfall_total,
        "lf_div": lf_div, "lf_rows": lf_rows, "pay_groups": pay_groups, "res": res,
        "div_vals": div_vals, "adj_vals": adj_vals, "tot": tot, "adds": sum(add_g), "recs": sum(rec_g), "posts": sum(post_g),
        "tax_total": sum(t for _, _, t in groups), "final_deduction_total": fd * len(groups),
        "raw_payment": sum(r["raw"] for r in res), "tax_amount": sum(r["tax_amount"] for r in res),
        "final_payment": final, "tax_pct": res[0]["tax_pct"], "info": info,
    }


# ──────────────────────────────────────────────
# HELPER: Generate PDF — Vehicle Records
# ──────────────────────────────────────────────
def _safe_pdf_text(val) -> str:
    """FPDF core fonts (Helvetica) sirf Latin-1 support karte hain — unsupported chars replace karo"""
    text = str(val)
    return text.encode("latin-1", errors="replace").decode("latin-1")


# ── ✅ PDF me combined (merged) cells — table ke jaisa hi: jis group ki dates
# combine hui hain, unke Scheduled KM / Actual KM / Income / LF / Avg PDF me
# bhi ek merged cell (sum / group value) me aate hain. Baaki columns per-row. ──
_PDF_MERGE_COLS = ["Scheduled KM", "Actual KM", "Income", "LF", "Avg"]


def _pdf_group_layout(df: pd.DataFrame, groups):
    """HTML merged table jaisa hi row-reordering: group ke members ek contiguous
    block me aate hain. Return: (rows, first_info, skip_dates, used_groups)
      first_info[date] -> group ki PEHLI row ki date -> merge info (span + values)
      skip_dates       -> group ki baaki rows ki dates (merged cols yaha skip)
    Overlapping/duplicate groups skip hote hain."""
    rows = df.to_dict("records")
    first_info, skip_dates, used_groups, claimed = {}, set(), [], set()

    for g in groups or []:
        dates = g["dates"] if isinstance(g, dict) else g
        if any(d in claimed for d in dates):
            continue
        idxs = sorted(i for i, r in enumerate(rows) if r["Date"] in dates)
        if len(idxs) != len(dates) or len(idxs) < 2:
            continue

        insert_at = idxs[0]
        extracted = [rows[i] for i in idxs]
        for i in sorted(idxs, reverse=True):
            rows.pop(i)
        rows[insert_at:insert_at] = extracted
        claimed.update(dates)

        def _sum(col):
            return sum(
                v for v in (pd.to_numeric(r.get(col), errors="coerce") for r in extracted) if pd.notna(v)
            )

        sch, act, inc = _sum("Scheduled KM"), _sum("Actual KM"), _sum("Income")
        dsl, dkm = _sum("Diesel"), _sum("Diesel KM")
        first_info[extracted[0]["Date"]] = {
            "span": len(extracted),
            "Scheduled KM": sch, "Actual KM": act, "Income": inc,
            "LF": _load_factor(inc, act),
            "Avg": _avg_value(dsl, dkm, act),
        }
        skip_dates.update(r["Date"] for r in extracted[1:])
        used_groups.append([r["Date"] for r in extracted])

    return rows, first_info, skip_dates, used_groups


def _pdf_fit(pdf, text, w):
    """Cell me fit karao: pehle font chhota, phir bhi na aaye to truncate."""
    text = _safe_pdf_text(text)
    base = pdf.font_size_pt
    if pdf.get_string_width(text) > w - 1:
        pdf.set_font_size(max(base - 2, 5))
    while text and pdf.get_string_width(text) > w - 1:
        text = text[:-1]
    return text, base


def _generate_pdf(df, total_row, bus_number, month, half, cards=None, groups=None):
    """Vehicle Records PDF.
    • groups : combined groups (active_groups) — in dates ke KM/Income/LF/Avg PDF me bhi merged dikhte hain
    • cards  : [(label, value), ...] — diye gaye to table ke neeche Payment Summary cards print hote hain
    """
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()
    month_name = date(2000, month, 1).strftime("%B")

    cols   = list(df.columns)
    page_w = pdf.w - 2 * pdf.l_margin
    weights = {"Date": 1.3, "Status": 1.0, "Driver Name": 2.2, "Conductor Name": 2.2,
               "Remark": 1.6, "Next": 0.8, "Diesel": 1.1, "Diesel KM": 1.1,
               "Scheduled KM": 1.5, "Actual KM": 1.2}
    wsum   = sum(weights.get(c, 1.0) for c in cols)
    widths = [page_w * weights.get(c, 1.0) / wsum for c in cols]
    xs, _x = [], pdf.l_margin
    for w in widths:
        xs.append(_x)
        _x += w

    ROW_H  = 7
    bottom = pdf.h - 10

    def _title():
        pdf.set_font("Helvetica", "B", 14)
        pdf.set_text_color(0, 0, 0)
        pdf.cell(0, 10, _safe_pdf_text(f"Vehicle Records - {bus_number}  |  {month_name} ({half})"), ln=True, align="C")
        pdf.ln(3)

    def _header():
        pdf.set_draw_color(0, 0, 0)
        pdf.set_fill_color(52, 73, 94); pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 8)
        y = pdf.get_y()
        for c, x, w in zip(cols, xs, widths):
            pdf.set_xy(x, y)
            pdf.cell(w, 8, _safe_pdf_text(c), border=1, align="C", fill=True)
        pdf.set_xy(pdf.l_margin, y + 8)
        pdf.set_text_color(0, 0, 0)

    _title()
    _header()

    rows, first_info, skip_dates, used_groups = _pdf_group_layout(df, groups)
    merge_set = set(_PDF_MERGE_COLS)

    for i, r in enumerate(rows):
        info = first_info.get(r["Date"])
        span = info["span"] if info else 1
        if pdf.get_y() + span * ROW_H > bottom:
            pdf.add_page()
            _header()
        y = pdf.get_y()
        zebra = (i % 2 == 0)
        pdf.set_font("Helvetica", "", 8)

        for c, x, w in zip(cols, xs, widths):
            if c in merge_set and info:
                # ✅ merged (combined) cell — group ke total / group value ke saath, kai rows ke barabar height
                v = info.get(c)
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    txt = ""
                elif c in ("Scheduled KM", "Actual KM", "Income"):
                    txt = f"{v:,.0f}"
                else:
                    txt = f"{v:.2f}"
                pdf.set_fill_color(255, 244, 214); pdf.set_draw_color(0, 0, 0)
                pdf.rect(x, y, w, span * ROW_H, style="DF")
                pdf.set_xy(x, y + (span * ROW_H) / 2 - ROW_H / 2)
                pdf.set_font("Helvetica", "B", 8)
                pdf.cell(w, ROW_H, _safe_pdf_text(txt), align="C")
                pdf.set_font("Helvetica", "", 8)
            elif c in merge_set and r["Date"] in skip_dates:
                continue  # upar ke merged cell se cover ho gaya
            else:
                val = r.get(c, "")
                txt = "" if (val is None or (not isinstance(val, str) and pd.isna(val))) else val
                if pdf.get_string_width(_safe_pdf_text(txt)) > w - 1:
                    text, base = _pdf_fit(pdf, txt, w)
                else:
                    text, base = _safe_pdf_text(txt), None
                pdf.set_fill_color(245, 245, 245) if zebra else pdf.set_fill_color(255, 255, 255)
                pdf.set_draw_color(0, 0, 0)
                pdf.set_xy(x, y)
                pdf.cell(w, ROW_H, text, border=1, align="C", fill=True)
                if base:
                    pdf.set_font_size(base)
        pdf.set_xy(pdf.l_margin, y + ROW_H)

    # ── TOTAL row ──
    if pdf.get_y() + 8 > bottom:
        pdf.add_page(); _header()
    y = pdf.get_y()
    pdf.set_fill_color(230, 240, 255); pdf.set_font("Helvetica", "B", 8)
    for c, x, w in zip(cols, xs, widths):
        pdf.set_xy(x, y)
        pdf.cell(w, 8, _safe_pdf_text(total_row.iloc[0][c]), border=1, align="C", fill=True)
    pdf.set_xy(pdf.l_margin, y + 8)

    if used_groups:
        pdf.ln(2)
        pdf.set_font("Helvetica", "I", 7); pdf.set_text_color(90, 90, 90)
        pdf.cell(0, 5, _safe_pdf_text("Combined: " + ", ".join(" + ".join(g) for g in used_groups)), ln=True)
        pdf.set_text_color(0, 0, 0)

    # ── ✅ Payment Summary cards (sirf "Save with Cards" me) ──
    if cards:
        per_row, gap, h = 4, 4, 18
        rows_n = (len(cards) + per_row - 1) // per_row
        if pdf.get_y() + 14 + rows_n * (h + gap) > bottom:
            pdf.add_page()
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 11); pdf.set_text_color(0, 0, 0)
        pdf.cell(0, 8, "Payment Summary", ln=True)
        w  = (page_w - gap * (per_row - 1)) / per_row
        y0 = pdf.get_y() + 1
        for i, (label, val) in enumerate(cards):
            r_i, c_i = divmod(i, per_row)
            x, y = pdf.l_margin + c_i * (w + gap), y0 + r_i * (h + gap)
            pdf.set_fill_color(240, 243, 255); pdf.set_draw_color(120, 130, 200)
            pdf.rect(x, y, w, h, style="DF")
            pdf.set_xy(x, y + 2); pdf.set_font("Helvetica", "", 8); pdf.set_text_color(90, 90, 90)
            pdf.cell(w, 5, _safe_pdf_text(label), align="C")
            pdf.set_xy(x, y + 8); pdf.set_font("Helvetica", "B", 12); pdf.set_text_color(0, 0, 0)
            pdf.cell(w, 8, _safe_pdf_text(val), align="C")
    return bytes(pdf.output())


def _generate_expenses_pdf(df, bus_number, month, period):
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.set_font("Helvetica", "B", 14)
    month_name = date(2000, month, 1).strftime("%B")
    pdf.cell(0, 10, _safe_pdf_text(f"Vehicle Expenses - {bus_number}  |  {month_name} ({period})"), ln=True, align="C")
    pdf.ln(3)
    cols   = list(df.columns)
    page_w = pdf.w - 2 * pdf.l_margin
    col_w  = page_w / len(cols)
    pdf.set_fill_color(52, 73, 94); pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 9)
    for col in cols:
        pdf.cell(col_w, 8, _safe_pdf_text(col), border=1, align="C", fill=True)
    pdf.ln()
    pdf.set_text_color(0, 0, 0); pdf.set_font("Helvetica", "", 9)
    for i, row in df.iterrows():
        fill = i % 2 == 0
        pdf.set_fill_color(245, 245, 245) if fill else pdf.set_fill_color(255, 255, 255)
        for col in cols:
            pdf.cell(col_w, 7, _safe_pdf_text(row[col]) if pd.notna(row[col]) else "", border=1, align="C", fill=fill)
        pdf.ln()
    total_amount = pd.to_numeric(df["Amount"], errors="coerce").sum()
    pdf.set_fill_color(230, 240, 255); pdf.set_font("Helvetica", "B", 9)
    for col in cols:
        val = "TOTAL" if col == "Category" else (f"{total_amount:,.0f}" if col == "Amount" else "")
        pdf.cell(col_w, 8, _safe_pdf_text(val), border=1, align="C", fill=True)
    pdf.ln()
    return bytes(pdf.output())


# ──────────────────────────────────────────────
# HELPER: Split Duty — ek din, driver/conductor KM ke hisaab se 2 logon me
# baant do (dono role independent — sirf driver split, sirf conductor
# split, ya dono, jo bhi us din chahiye)
# ──────────────────────────────────────────────
def _split_duty_section(bus_number: str, date_options: list):
    st.markdown("#### 👥 Split Duty (ek din, 2 log — KM ke hisaab se)")
    st.caption(
        "Jis din ek driver/conductor ne half aur doosre ne baaki half chalaya "
        "ho, us din ke liye dono logon ka apna-apna KM daalo — duty credit "
        "(salary ke liye) automatically unke KM ke fraction ke hisaab se "
        "baant jayega. Sirf driver split karo, sirf conductor, ya dono — "
        "jo bhi us din laagu ho."
    )

    if not date_options:
        st.caption("Koi date load nahi hui — pehle neeche 'Load' karo.")
        return

    split_date = st.selectbox("Date chuno", options=date_options, key=f"split_date_{bus_number}")
    existing = get_duty_splits(bus_number, [split_date])
    ex_row = existing.iloc[0].to_dict() if not existing.empty else {}

    sc1, sc2 = st.columns(2)
    with sc1:
        st.markdown("**🧑‍✈️ Driver Split**")
        d1 = st.text_input("Driver 1", value=ex_row.get("Driver 1") or "", key=f"sd_d1_{bus_number}_{split_date}")
        d1km = st.number_input("Driver 1 KM", min_value=0.0, value=float(ex_row.get("Driver 1 KM") or 0), key=f"sd_d1km_{bus_number}_{split_date}")
        d2 = st.text_input("Driver 2", value=ex_row.get("Driver 2") or "", key=f"sd_d2_{bus_number}_{split_date}")
        d2km = st.number_input("Driver 2 KM", min_value=0.0, value=float(ex_row.get("Driver 2 KM") or 0), key=f"sd_d2km_{bus_number}_{split_date}")
    with sc2:
        st.markdown("**🎫 Conductor Split**")
        c1 = st.text_input("Conductor 1", value=ex_row.get("Conductor 1") or "", key=f"sd_c1_{bus_number}_{split_date}")
        c1km = st.number_input("Conductor 1 KM", min_value=0.0, value=float(ex_row.get("Conductor 1 KM") or 0), key=f"sd_c1km_{bus_number}_{split_date}")
        c2 = st.text_input("Conductor 2", value=ex_row.get("Conductor 2") or "", key=f"sd_c2_{bus_number}_{split_date}")
        c2km = st.number_input("Conductor 2 KM", min_value=0.0, value=float(ex_row.get("Conductor 2 KM") or 0), key=f"sd_c2km_{bus_number}_{split_date}")

    if d1.strip() and d2.strip() and (d1km + d2km) > 0:
        total = d1km + d2km
        st.caption(f"➡️ Driver credit: **{d1}** = {d1km/total:.2f} duty, **{d2}** = {d2km/total:.2f} duty")
    if c1.strip() and c2.strip() and (c1km + c2km) > 0:
        total_c = c1km + c2km
        st.caption(f"➡️ Conductor credit: **{c1}** = {c1km/total_c:.2f} duty, **{c2}** = {c2km/total_c:.2f} duty")

    bc1, bc2 = st.columns(2)
    with bc1:
        if st.button("💾 Save Split Duty", key=f"sd_save_{bus_number}_{split_date}", width='stretch'):
            save_duty_split(
                bus_number, split_date,
                driver_1=d1, driver_1_km=d1km, driver_2=d2, driver_2_km=d2km,
                conductor_1=c1, conductor_1_km=c1km, conductor_2=c2, conductor_2_km=c2km,
            )
            st.toast(f"✅ {split_date} ka split duty saved!")
            st.rerun()
    with bc2:
        if not existing.empty:
            if st.button("🗑️ Remove Split (is date ki)", key=f"sd_del_{bus_number}_{split_date}", width='stretch'):
                delete_duty_split(bus_number, split_date)
                st.toast(f"✅ {split_date} ka split duty hata diya — ab normal 1.0 duty (Driver/Conductor Name field wale) apply hoga.")
                st.rerun()

    all_splits = get_duty_splits(bus_number, date_options)
    if not all_splits.empty:
        with st.expander("📋 Is period ke saare split-duty entries"):
            _render_html_table(all_splits.drop(columns=["id"], errors="ignore"))


# ──────────────────────────────────────────────
# ✅ VIEW-ONLY Vehicle Records — sirf dekhna: koi entry/edit/delete/combine/
# split nahi; Income, LF, Payment Summary aur PDF nahi (paisa wale parts).
# ──────────────────────────────────────────────
def _view_only_records(bus_number: str):
    st.markdown(f"### Vehicle Records {bus_number} 🚐")
    st.caption("👁️ View-only mode — data edit nahi ho sakta, aur income/payment is account me nahi dikhta.")

    fetch_key = f"vo_fetched_{bus_number}"
    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        year = year_selectbox(key=f"vo_year_{bus_number}")
    with col1:
        month = st.selectbox("Month", options=list(range(1, 13)), index=date.today().month - 1,
                             format_func=lambda x: date(2000, x, 1).strftime("%B"), key=f"vo_month_{bus_number}")
    with col2:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        half = st.radio("Period", ["1-15", "16-31", "01-31"], index=0 if default_half == "1-15" else 1,
                        horizontal=True, key=f"vo_half_{bus_number}")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key=f"vo_refresh_{bus_number}", width='stretch'):
            st.session_state.pop(fetch_key, None)
            st.rerun()

    if fetch_key not in st.session_state:
        st.session_state[fetch_key] = get_vehicle_records(bus_number)
    fetched_df = st.session_state[fetch_key]
    if fetched_df.empty:
        st.info("No records found.")
        return

    df = fetched_df.copy()
    df["Date"] = pd.to_datetime(df["Date"])
    if "Next" not in df.columns:
        df["Next"] = False
    df = df[_period_mask(df, year, month, half)].copy()
    df["Date"] = df["Date"].dt.strftime("%Y-%m-%d")
    if "Diesel KM" not in df.columns:
        df["Diesel KM"] = 0
    df = _diesel_from_fills(df, bus_number)
    df["Avg"] = [_avg_value(_d, _dk, _ak) for _d, _dk, _ak in zip(df["Diesel"], df["Diesel KM"], df["Actual KM"])]
    if "Remark" not in df.columns:
        df["Remark"] = ""
    # ❌ Income / LF / payment — jaan-boojh ke columns me shamil nahi
    df = df[["Date", "Status", "Driver Name", "Conductor Name", "Scheduled KM", "Actual KM",
             "Diesel", "Diesel KM", "Avg", "Remark", "Next"]]

    _render_html_table(df)
    total_row = build_total_row(df, ["Scheduled KM", "Actual KM", "Diesel", "Diesel KM", "Avg"], label_col="Driver Name")
    _health   = _km_health(df, half)
    _render_html_table(pd.DataFrame(columns=total_row.columns), total_row=_total_dict_with_km_flag(total_row, _health))
    _km_cards(_health, df, bus_number)


# ──────────────────────────────────────────────
# 1. VEHICLE RECORDS
# ──────────────────────────────────────────────
def _is_mobile_client() -> bool:
    """User-Agent se phone detect (Streamlit server-side) — phone pe entry Form default, desktop pe Grid."""
    try:
        ua = (st.context.headers.get("User-Agent") or "").lower()
    except Exception:
        return False
    return any(k in ua for k in ("mobile", "android", "iphone", "ipod"))


def _entry_form_df(bus_number, cols, rk, scheduled_km, driver_options, driver_new):
    """Ek record ke liye vertical form (har field ek ke neeche ek). Grid wale edited_df jaisa 1-row DataFrame lautata hai,
    isliye neeche ka poora Save / conflict / diesel pipeline waisa hi chalta hai."""
    fuel = fuel_label(bus_number)
    k = lambda n: f"ef_{n}_{bus_number}_{rk}"
    f_date   = st.date_input("Date", value=date.today(), key=k("date"))
    f_status = st.selectbox("Status", ["Present", "On Leave"], key=k("status"))
    f_drv    = st.selectbox("Driver Name", driver_options, index=None, placeholder="Driver chuno", key=k("drv"))
    driver   = f_drv
    if f_drv == driver_new:
        driver = (st.text_input("New driver name", key=k("newdrv")) or "").strip() or None
    f_cond   = (st.text_input("Conductor Name", key=k("cond")) or "").strip() or None
    f_sched  = st.number_input("Scheduled KM", min_value=0, value=int(scheduled_km or 0), step=1, key=k("sched"))
    f_actual = st.number_input("Actual KM", min_value=0, value=int(scheduled_km or 0), step=1, key=k("actual"))
    f_diesel = st.number_input(f"{fuel} (naya fill, L/kg)", min_value=0.0, value=None, step=0.01, format="%.2f", key=k("diesel"))
    f_dkm    = st.number_input(f"{fuel} KM", min_value=0, value=None, step=1, key=k("dkm"))
    f_income = st.number_input("Income", min_value=0, value=None, step=100, key=k("income"))
    f_remark = st.text_input("Remark", key=k("remark"))
    f_next   = st.checkbox("Next", value=False, key=k("next"))
    row = {"Date": f_date, "Status": f_status, "Driver Name": driver, "Conductor Name": f_cond,
           "Scheduled KM": f_sched, "Actual KM": f_actual, "Diesel": f_diesel, "Diesel KM": f_dkm,
           "Income": f_income, "Remark": f_remark or "", "Next": f_next}
    return pd.DataFrame([row], columns=cols)


def editable_grid(bus_number: str):
    # ✅ is bus ka LF divisor session me rakho (table/merged groups/TOTAL/PDF ka _load_factor yahi padhta hai);
    # grid se nikalte hi default par reset, taaki dusre pages ko is bus ka divisor na lage.
    st.session_state["_lf_divisor"] = _lf_divisor_for(bus_number)
    try:
        _editable_grid_impl(bus_number)
    finally:
        st.session_state["_lf_divisor"] = LF_DIVISOR


def _editable_grid_impl(bus_number: str):
    if not _guard_bus(bus_number):
        return
    if is_view_only():
        _view_only_records(bus_number)
        return

    numeric_cols = ["Scheduled KM", "Actual KM", "Diesel", "Diesel KM", "Avg", "Income"]
    key          = f"grid_{bus_number}"
    fetch_key    = f"fetched_{bus_number}"
    confirm_key  = f"show_confirm_{bus_number}"
    pending_key  = f"pending_df_{bus_number}"
    sched_km_key = f"sched_km_{bus_number}"

    # ── ✅ Reset counter — ed_key is isse suffix hota hai. Har successful
    # save ke baad iska value +1 hota hai, taaki agli baar ek BILKUL NAYA
    # (kabhi na dekha gaya) widget key mile — Streamlit ko fresh widget
    # banana majboori ho jaata hai, purana typed data kisi bhi internal
    # caching ki wajah se reh nahi sakta. ──
    reset_key = f"grid_reset_{bus_number}"
    if reset_key not in st.session_state:
        st.session_state[reset_key] = 0
    ed_key = f"editor_{bus_number}_{st.session_state[reset_key]}"

    if sched_km_key not in st.session_state:
        st.session_state[sched_km_key] = get_scheduled_km(bus_number)
    scheduled_km = st.session_state[sched_km_key]

    # ── ✅ Driver Name ko "dropdown + writable" banane ke liye — DB me
    # jitne bhi distinct drivers hain (case-insensitive dedup, junk names
    # already filtered), plus a sentinel "Add New Driver" option placed
    # FIRST in the list, which opens a free-text input when selected. ──
    DRIVER_NEW = "➕ Add New Driver"
    driver_options = [DRIVER_NEW] + get_drivers_for_buses()

    st.markdown(f"### Vehicle Records {bus_number} 🚐")

    if key not in st.session_state:
        st.session_state[key] = pd.DataFrame({
            "Date":           [date.today()],
            "Status":         ["Present"],
            "Driver Name":    [None],
            "Conductor Name": [None],
            "Scheduled KM":   [scheduled_km],
            "Actual KM":      [scheduled_km],
            "Diesel":         [None],
            "Diesel KM":      [None],
            "Income":         [None],
            "Remark":         [""],
            "Next":           [False],
        })


    # ── Extract Records from Image ──
    FIELD_DEFS = {
        "Diesel":         ("diesel",         "'DSL/CNG' column. POSITIONAL RULE (most reliable — use this over header text): scan each row from RIGHT to LEFT starting at the REMARKS column (which contains 'ON ROUTE'/'LEAVE APPROVED'/'NEXT PERIOD' text). The Diesel/DSL/CNG number is in the column IMMEDIATELY to the left of REMARKS — the very last numeric column in the row, adjacent to REMARKS with nothing numeric between them. Do NOT use the 'LF' (Load Factor) or 'IPKM' columns — those are several columns further left (right after the INCOME column) and contain unrelated calculated decimal ratios that superficially look similar. If a row's REMARKS says 'ON ROUTE' and there's a number just to its left, THAT number is the Diesel/CNG value, not IPKM or LF. If genuinely blank/zero for that row, set 0 or null."),
        "Income":         ("income",         "'Income', 'INCOME', 'Base Fare' (NOT per-km, NOT load factor)"),
        "Remark":         ("remark",         "'Remark', 'REMARK' column — copy the exact text as-is (e.g. 'ON ROUTE', 'LEAVE APPROVED', 'ABSENT', 'NEXT PERIOD'). If empty set null."),
        "Driver Name":    ("driver_name",    "'Driver', 'Driver Name', 'DRIVER' column — copy exact name as-is"),
        "Conductor Name": ("conductor_name", "'Conductor', 'Conductor Name', 'COND' column — copy exact name as-is"),
        "Scheduled KM":   ("scheduled_km",   "'Scheduled KM', 'SCH KM', 'Sch.KM' column (numeric)"),
        "Actual KM":      ("actual_km",      "'Actual KM', 'ACT KM', 'Actual' column (numeric)"),
    }

    with st.expander("📷 Extract Records from Image (optional)"):
        st.caption("Agar sheet chaudi hai aur do photos mein aayi hai, dono upload karo.")

        st.markdown("**Kya extract karna hai?**")
        selected_fields = st.pills(
            "Fields",
            options=list(FIELD_DEFS.keys()),
            selection_mode="multi",
            default=["Income", "Remark"],
            key=f"extract_fields_{bus_number}",
            label_visibility="collapsed",
        )
        if not selected_fields:
            st.caption("⚠️ Kam se kam ek field select karo.")

        ai_choice = st.radio(
            "🤖 AI Model",
            ["🤖 Claude (Accurate — 2 images ek saath)", "⚡ Groq (Fast — 1 image at a time)"],
            index=1,
            horizontal=True,
            key=f"ai_choice_{bus_number}"
        )

        img_file_1 = st.file_uploader("Image 1 (Date wali, ya poori image)",
                                       type=["jpg","jpeg","png","webp"],
                                       key=f"inc_img1_{bus_number}")
        img_file_2 = st.file_uploader("Image 2 (optional — baaki columns wali)",
                                       type=["jpg","jpeg","png","webp"],
                                       key=f"inc_img2_{bus_number}")

        if img_file_1 and selected_fields and st.button("🔍 Extract", key=f"inc_extract_{bus_number}"):
            with st.spinner("Extracting..."):
                from src.screens.products_manager import (
                    _extract_data_from_images, _compress_image
                )

                field_bullets = "\n".join(
                    f"- {FIELD_DEFS[f][0]}: {FIELD_DEFS[f][1]}" for f in selected_fields
                )
                json_keys = ", ".join(["date"] + [FIELD_DEFS[f][0] for f in selected_fields])

                always_ignore = {"IPKM", "LF", "OTH.INC", "load factor", "per-km rates"}
                km_labels = {"Scheduled KM", "Actual KM"}
                ignore_extra = km_labels - set(selected_fields)
                ignore_list = ", ".join(sorted(ignore_extra | always_ignore))

                prompt = (
                    "This is a vehicle log table with varying column names across different sheets. "
                    + ("Two images are provided — they show the SAME rows in the SAME order, "
                       "just different columns of a wide table split across two photos. "
                       "Merge them row-by-row by position. "
                       if img_file_2 else "")
                    + "Extract every row (skip the TOTAL/summary row). "
                    "For each row extract these fields if matching column exists:\n"
                    "- date: Convert to YYYY-MM-DD.\n"
                    f"{field_bullets}\n\n"
                    f"IGNORE: {ignore_list}. "
                    + ("CRITICAL for the diesel field: it sits immediately left of the REMARKS "
                       "column, NOT immediately left of the INCOME column (that position, a few "
                       "columns further left, holds IPKM then LF — both must be ignored for diesel). "
                       "Verify by counting from the right edge of the table (REMARKS is rightmost, "
                       "diesel is one column left of it) rather than from the left. "
                       if "Diesel" in selected_fields else "")
                    + "If field not present set null. "
                    f"Return ONLY JSON array with keys: {json_keys}. "
                    "No explanation, no markdown."
                )

                if "Claude" in ai_choice:
                    import anthropic, base64, json, re
                    client = anthropic.Anthropic(api_key=st.secrets["ANTHROPIC_API_KEY"])

                    img1_bytes = _compress_image(img_file_1.read())
                    b64_1      = base64.standard_b64encode(img1_bytes).decode("utf-8")

                    content = [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64_1}},
                    ]
                    if img_file_2:
                        img2_bytes = _compress_image(img_file_2.read())
                        b64_2      = base64.standard_b64encode(img2_bytes).decode("utf-8")
                        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64_2}})

                    content.append({"type": "text", "text": prompt})

                    try:
                        msg = client.messages.create(
                            model="claude-sonnet-4-6",
                            max_tokens=4000,
                            messages=[{"role": "user", "content": content}],
                        )
                        raw   = re.sub(r"```json|```", "", msg.content[0].text.strip()).strip()
                        match = re.search(r"\[.*\]", raw, re.DOTALL)
                        if match:
                            raw = match.group(0)
                        result = json.loads(raw)
                        if not isinstance(result, list):
                            result = []
                    except Exception as e:
                        st.error(f"❌ Claude extract failed: {e}")
                        result = []

                else:
                    images = [(img_file_1.read(), img_file_1.type)]
                    if img_file_2:
                        images.append((img_file_2.read(), img_file_2.type))
                    result = _extract_data_from_images(images, prompt)

            if result:
                rows = []
                for r in result:
                    remark_text = str(r.get("remark") or "").strip().upper() if "Remark" in selected_fields else ""

                    is_absent_or_leave = ("ABSENT" in remark_text) or ("LEAVE APPROVED" in remark_text) or ("LEAVE" in remark_text and "APPROV" in remark_text)
                    status = "On Leave" if is_absent_or_leave else "Present"
                    is_next = "NEXT" in remark_text and "PERIOD" in remark_text

                    rows.append({
                        "Date":           pd.to_datetime(r.get("date"), errors="coerce"),
                        "Status":         status,
                        "Driver Name":    (r.get("driver_name") or None) if "Driver Name" in selected_fields else None,
                        "Conductor Name": (r.get("conductor_name") or None) if "Conductor Name" in selected_fields else None,
                        "Scheduled KM":   (0 if is_absent_or_leave else (r.get("scheduled_km") if "Scheduled KM" in selected_fields else None)),
                        "Actual KM":      (0 if is_absent_or_leave else (r.get("actual_km") if "Actual KM" in selected_fields else None)),
                        "Diesel":         r.get("diesel") if "Diesel" in selected_fields else None,
                        "Diesel KM":      None,
                        "Income":         r.get("income") if "Income" in selected_fields else None,
                        "Remark":         "",
                        "Next":           is_next,
                    })
                new_df = pd.DataFrame(rows)
                new_df = new_df.dropna(subset=["Date"])
                new_df["Date"] = new_df["Date"].dt.date
                st.session_state[key] = new_df
                st.toast(f"✅ {len(new_df)} rows extracted — baaki fields bhar ke Save karo")
                st.rerun()
            else:
                st.warning("⚠️ Extraction failed, fill manually.")
    st.caption(
        f"ℹ️ **{fuel_label(bus_number)}** yahan bharoge to: nayi date pe seedha add ho "
        f"jayega; purani date (jisme pehle se data hai) pe **3 options milenge** — "
        f"Yes Update (purana replace), Add Diesel (naya add), Cancel. **Explicitly '0'** "
        f"bharoge to us date ki saari existing fills clear ho jaayengi."
    )
    # ── Entry mode: phone pe Form (vertical), desktop pe Grid (table). User badal bhi sakta hai ──
    mode_key = f"entry_mode_{bus_number}"
    if mode_key not in st.session_state:
        st.session_state[mode_key] = "📱 Form" if _is_mobile_client() else "🧮 Grid"
    st.radio("Entry mode", ["📱 Form", "🧮 Grid"], key=mode_key, horizontal=True,
             help="Form: ek field ke neeche ek (phone ke liye). Grid: table jaisa (desktop ke liye).")
    form_mode = st.session_state[mode_key] == "📱 Form"

    if not form_mode:
        st.data_editor(
            st.session_state[key],
            num_rows="dynamic",
            width='stretch',
            hide_index=True,
            key=ed_key,
            column_config={
                "Date":           st.column_config.DateColumn("Date", default=date.today()),
                "Status":         st.column_config.SelectboxColumn("Status", options=["Present", "On Leave"], default="Present"),
                "Driver Name":    st.column_config.SelectboxColumn("Driver Name", options=driver_options),  # dropdown + "Add New Driver" option
                "Conductor Name": st.column_config.TextColumn("Conductor Name"),
                "Scheduled KM":   st.column_config.NumberColumn("Scheduled KM", min_value=0, default=scheduled_km),
                "Actual KM":      st.column_config.NumberColumn("Actual KM", min_value=0, default=scheduled_km),
                "Diesel":         st.column_config.NumberColumn(f"{fuel_label(bus_number)} (naya fill)", min_value=0.0, step=0.01, format="%.2f"),
                "Diesel KM":      st.column_config.NumberColumn(f"{fuel_label(bus_number)} KM", min_value=0),
                "Income":         st.column_config.NumberColumn("Income", min_value=0),
                "Remark":         st.column_config.TextColumn("Remark"),
                "Next":           st.column_config.CheckboxColumn("Next", default=False),
            },
        )

    if form_mode:
        edited_df = _entry_form_df(bus_number, list(st.session_state[key].columns),
                                   st.session_state[reset_key], scheduled_km, driver_options, DRIVER_NEW)
    else:
        editor_state = st.session_state.get(ed_key, {})
        edited_df    = _apply_editor_state(st.session_state[key], editor_state)
    on_leave_mask = edited_df["Status"] == "On Leave"
    edited_df.loc[on_leave_mask, ["Scheduled KM", "Actual KM", "Income"]] = 0

    # ── When "➕ Add New Driver" is selected, show a free-text input for
    # that row — the typed value is written straight back into edited_df,
    # so the save flow doesn't need to know whether it came from the
    # dropdown or was newly typed. ──
    for _drv_idx, _drv_row in edited_df.iterrows():
        if _drv_row.get("Driver Name") == DRIVER_NEW:
            _typed_driver = st.text_input(
                f"New driver name — {_drv_row['Date']}",
                key=f"new_driver_{bus_number}_{_drv_idx}",
            )
            if _typed_driver.strip():
                edited_df.at[_drv_idx, "Driver Name"] = _typed_driver.strip()

    # ── Naye vs purane data ka column-wise compare karo — sirf REAL conflict
    #    (jaha already koi non-empty value ek alag value se overwrite ho rahi
    #    ho) pe hi confirmation mango. Agar sirf khaali field bhari ja rahi
    #    hai (jaise Diesel pehle blank tha), to seedha save ho jaye. ──
    _COMPARE_COLS = ["Status", "Driver Name", "Conductor Name", "Scheduled KM",
                     "Actual KM", "Diesel KM", "Income", "Remark", "Next"]
    _NUMERIC_COMPARE_COLS = {"Scheduled KM", "Actual KM", "Diesel KM", "Income"}

    def _is_empty_val(v) -> bool:
        if v is None:
            return True
        if isinstance(v, float) and pd.isna(v):
            return True
        s = str(v).strip().lower()
        return s in ("", "none", "nan")

    def _values_differ(col: str, old_val, new_val) -> bool:
        """Column-aware comparison. Numeric columns (Scheduled KM, Actual KM,
        Diesel KM, Income) number ki tarah compare hote hain — taaki DB se
        aayi '446.0' (float) aur editor ki '446' (int) SAME maani jayein.
        Pehle plain str() compare hota tha, jisse same value hone par bhi
        false conflict dikhta tha (446.0 != 446 as strings). Baaki (text)
        columns pehle jaisa hi string compare (trimmed) karte hain."""
        if col in _NUMERIC_COMPARE_COLS:
            try:
                return float(old_val) != float(new_val)
            except (TypeError, ValueError):
                pass
        return str(old_val).strip() != str(new_val).strip()

    diesel_confirm_key = f"diesel_confirm_{bus_number}"
    diesel_pending_key = f"diesel_pending_{bus_number}"

    # ── ✅ Diesel-specific 3-button confirmation — sirf tab dikhta hai jab
    # kisi date ka Diesel field bhara ho AUR us date ka fuel_fills me pehle
    # se data ho. Yeh KM/Income wale generic conflict-confirmation (upar)
    # se bilkul alag/independent hai — dono ek saath bhi dikh sakte hain. ──
    if st.session_state.get(diesel_confirm_key):
        pending_diesel = st.session_state.get(diesel_pending_key, [])
        st.warning(
            f"⚠️ Neeche di gayi dates ka {fuel_label(bus_number)} data already maujood "
            f"hai — batao kya karna hai:"
        )
        for item in pending_diesel:
            st.markdown(f"📅 **{item['date']}** — naya entered value: **{item['qty']:.2f} L**")

        dc1, dc2, dc3 = st.columns(3)
        with dc1:
            if st.button("✅ Yes, Update", key=f"diesel_yes_{bus_number}", width='stretch'):
                for item in pending_diesel:
                    rate_data = get_diesel_rate_payment(bus_number, item["month"], item["period"])
                    replace_fuel_fill_for_date(bus_number, item["date"], item["qty"], rate_data["rate"])
                st.session_state.pop(diesel_confirm_key, None)
                st.session_state.pop(diesel_pending_key, None)
                _bust_bus_cache(bus_number)
                st.toast(f"✅ {fuel_label(bus_number)} data update ho gaya (purani saari entries replace ho gayi)!")
                st.rerun()
        with dc2:
            if st.button("➕ Add Diesel", key=f"diesel_add_{bus_number}", width='stretch'):
                for item in pending_diesel:
                    rate_data = get_diesel_rate_payment(bus_number, item["month"], item["period"])
                    save_fuel_fill(bus_number, item["date"], item["qty"], rate_data["rate"])
                st.session_state.pop(diesel_confirm_key, None)
                st.session_state.pop(diesel_pending_key, None)
                _bust_bus_cache(bus_number)
                st.toast(f"✅ Naya {fuel_label(bus_number)} fill add ho gaya (purani entries wahi rahengi)!")
                st.rerun()
        with dc3:
            if st.button("❌ Cancel", key=f"diesel_cancel_{bus_number}", width='stretch'):
                st.session_state.pop(diesel_confirm_key, None)
                st.session_state.pop(diesel_pending_key, None)
                st.toast(f"{fuel_label(bus_number)} change cancel ho gaya.")
                st.rerun()

    driver_clash_confirm_key = f"driver_clash_confirm_{bus_number}"
    driver_clash_pending_key = f"driver_clash_pending_{bus_number}"

    def _perform_save(cleaned_df: pd.DataFrame):
        """Actual diesel-handling + conflict-check + save logic. Called
        either directly (no driver clash) or after the user confirms
        'Save Anyway' on the driver-clash screen."""
        # ── Diesel/CNG entered here does NOT directly overwrite
        # vehicle_records.diesel. Three cases:
        # 1. Empty → nothing happens
        # 2. Positive value, this date has NO existing fuel_fills data yet
        #    → a new fill is added directly (no confirmation)
        # 3. Positive value, this date ALREADY has data → not saved yet,
        #    a 3-button confirmation (Yes Update / Add Diesel / Cancel)
        #    appears the next time the page renders
        # 4. Explicitly 0 → all existing fills for that date are cleared
        # save_fuel_fill()/clear_fuel_fills_for_date()/replace_fuel_fill_for_date()
        # internally also sync that date's vehicle_records.diesel total. ──
        _bust_bus_cache(bus_number)   # ✅ fills badalne wale hain — Records / Bus Report ka purana cache hatao
        new_fill_count      = 0
        cleared_date_count  = 0
        diesel_conflict_pending = []

        diesel_rows = [
            (idx, row) for idx, row in cleaned_df.iterrows()
            if row.get("Diesel") is not None and pd.notna(row.get("Diesel"))
        ]
        positive_dates = [
            str(row["Date"]) for _, row in diesel_rows if float(row["Diesel"]) > 0
        ]
        already_filled_dates = get_existing_fuel_fill_dates(bus_number, positive_dates)

        for idx, row in diesel_rows:
            qty = float(row["Diesel"])
            row_date_str = str(row["Date"])
            if qty > 0:
                row_date   = pd.Timestamp(row["Date"])
                row_period = "1-15" if row_date.day <= 15 else "16-31"
                if row_date_str in already_filled_dates:
                    diesel_conflict_pending.append({
                        "date": row_date_str, "qty": qty,
                        "month": row_date.month, "period": row_period,
                    })
                else:
                    rate_data = get_diesel_rate_payment(bus_number, row_date.month, row_period)
                    save_fuel_fill(bus_number, row_date_str, qty, rate_data["rate"])
                    new_fill_count += 1
            else:
                # ✅ explicitly 0 — clear/reset all fills for this date
                cleared = clear_fuel_fills_for_date(bus_number, row_date_str)
                if cleared:
                    cleared_date_count += 1
            cleaned_df.at[idx, "Diesel"] = None  # ✅ vehicle_records save-path should not touch this

        if diesel_conflict_pending:
            st.session_state[diesel_pending_key] = diesel_conflict_pending
            st.session_state[diesel_confirm_key]  = True

        if fetch_key not in st.session_state:
            st.session_state[fetch_key] = get_vehicle_records(bus_number)
        fetched_df = st.session_state[fetch_key]

        existing_by_date = {}
        if not fetched_df.empty:
            for _, r in fetched_df.iterrows():
                existing_by_date[str(r["Date"])] = r.to_dict()

        safe_rows, conflict_rows, conflict_old = [], [], {}
        for _, new_row in cleaned_df.iterrows():
            date_str = str(new_row["Date"])
            old_row  = existing_by_date.get(date_str)
            if old_row is None:
                safe_rows.append(new_row)
                continue
            has_conflict = False
            for col in _COMPARE_COLS:
                old_val = old_row.get(col, "")
                new_val = new_row.get(col, "")
                if not _is_empty_val(old_val) and not _is_empty_val(new_val) and _values_differ(col, old_val, new_val):
                    has_conflict = True
                    break
            if has_conflict:
                conflict_rows.append(new_row)
                conflict_old[date_str] = old_row
            else:
                safe_rows.append(new_row)  # ✅ only filling empty fields, or value is unchanged — direct save

        if safe_rows:
            save_vehicle_records(bus_number, pd.DataFrame(safe_rows))

        if conflict_rows:
            st.session_state[pending_key]              = pd.DataFrame(conflict_rows)
            st.session_state[f"{pending_key}_old"]      = conflict_old
            st.session_state[confirm_key]               = True
            msg_parts = []
            if safe_rows:
                msg_parts.append(f"{len(safe_rows)} row(s) saved directly")
            if new_fill_count:
                msg_parts.append(f"{new_fill_count} new {fuel_label(bus_number)} fill added")
            if cleared_date_count:
                msg_parts.append(f"{cleared_date_count} date(s) {fuel_label(bus_number)} entries cleared")
            if msg_parts:
                st.toast("✅ " + ", ".join(msg_parts) + ".")
            if diesel_conflict_pending:
                st.toast(f"ℹ️ {len(diesel_conflict_pending)} date(s) need {fuel_label(bus_number)} confirmation — see below.")
            st.session_state.pop(fetch_key, None)
            st.rerun()
        else:
            msg_parts = ["✅ Saved!"]
            if new_fill_count:
                msg_parts.append(f"({new_fill_count} new {fuel_label(bus_number)} fill also added)")
            if cleared_date_count:
                msg_parts.append(f"({cleared_date_count} date(s) {fuel_label(bus_number)} entries cleared)")
            st.toast(" ".join(msg_parts))
            if diesel_conflict_pending:
                st.toast(f"ℹ️ {len(diesel_conflict_pending)} date(s) need {fuel_label(bus_number)} confirmation — see below.")
            st.session_state[reset_key] += 1
            st.session_state.pop(key, None)
            st.session_state.pop(ed_key, None)
            st.session_state.pop(fetch_key, None)
            st.rerun()

    if st.session_state.get(driver_clash_confirm_key):
        # ── Driver clash confirmation screen — behaves like the other
        # conflict-confirmation flows: save is PAUSED, the clash is shown
        # clearly, and the user must explicitly choose to proceed or cancel. ──
        pending_clash_df = st.session_state.get(driver_clash_pending_key)
        clash_rows        = st.session_state.get(f"{driver_clash_pending_key}_clashes", [])

        st.warning("⚠️ Driver clash found — review before saving:")
        for c in clash_rows:
            st.markdown(
                f"📅 **{c['Date']}** — Driver **{c['Driver']}** is already on "
                f"vehicle **{c['Also Present on']}** on this date."
            )
        _render_html_table(pd.DataFrame(clash_rows))

        cc1, cc2 = st.columns(2)
        with cc1:
            if st.button("✅ Save Anyway", key=f"clash_save_{bus_number}", width='stretch'):
                for k in [driver_clash_confirm_key, f"{driver_clash_pending_key}_clashes"]:
                    st.session_state.pop(k, None)
                _perform_save(pending_clash_df)
        with cc2:
            if st.button("❌ Cancel", key=f"clash_cancel_{bus_number}", width='stretch'):
                for k in [driver_clash_confirm_key, driver_clash_pending_key, f"{driver_clash_pending_key}_clashes"]:
                    st.session_state.pop(k, None)
                st.toast("Save cancelled.")
                st.rerun()
    elif st.session_state.get(confirm_key):
        conflict_df = st.session_state.get(pending_key)
        old_lookup  = st.session_state.get(f"{pending_key}_old", {})

        st.warning("⚠️ Neeche di gayi dates ki kuch values already bhari hui hain aur alag value se badal rahi hain — pehle compare kar lo:")
        # ✅ Poore conflict_df me se kaunse fields me actually conflict hai,
        # yeh collect karo — sirf unhi ke buttons dikhenge neeche (jaise sirf
        # KM change hua ho to Driver/Conductor button dikhega hi nahi).
        conflicting_fields = set()
        for _, new_row in conflict_df.iterrows():
            date_str = str(new_row["Date"])
            old_row  = old_lookup.get(date_str, {})
            diff_rows = []
            for col in _COMPARE_COLS:
                old_val = old_row.get(col, "")
                new_val = new_row.get(col, "")
                if not _is_empty_val(old_val) and not _is_empty_val(new_val) and _values_differ(col, old_val, new_val):
                    diff_rows.append({"Field": col, "Old Value": old_val, "New Value": new_val})
                    conflicting_fields.add(col)
            st.markdown(f"**📅 {date_str}**")
            if diff_rows:
                _render_html_table(pd.DataFrame(diff_rows))
            else:
                st.caption("(koi conflicting field nahi mila)")

        show_driver_btn    = "Driver Name" in conflicting_fields
        show_conductor_btn = "Conductor Name" in conflicting_fields
        show_sched_km_btn  = "Scheduled KM" in conflicting_fields
        show_actual_km_btn = "Actual KM" in conflicting_fields
        show_income_btn    = "Income" in conflicting_fields

        btn_specs = []
        if show_driver_btn:
            btn_specs.append(("🧑‍✈️ Sirf Driver", f"upd_driver_{bus_number}", ["driver_name"], "✅ Sirf Driver Name update hua — baaki fields purane hi rahe!"))
        if show_conductor_btn:
            btn_specs.append(("🎫 Sirf Conductor", f"upd_conductor_{bus_number}", ["conductor_name"], "✅ Sirf Conductor Name update hua — baaki fields purane hi rahe!"))
        if show_sched_km_btn:
            btn_specs.append(("📏 Sirf Scheduled KM", f"upd_sched_km_{bus_number}", ["scheduled_km"], "✅ Sirf Scheduled KM update hua — baaki fields purane hi rahe!"))
        if show_actual_km_btn:
            btn_specs.append(("🛣️ Sirf Actual KM", f"upd_actual_km_{bus_number}", ["actual_km"], "✅ Sirf Actual KM update hua — baaki fields purane hi rahe!"))
        if show_income_btn:
            btn_specs.append(("💰 Sirf Income", f"upd_income_{bus_number}", ["income"], "✅ Sirf Income update hua — baaki fields purane hi rahe!"))

        n_btns = len(btn_specs) + 2  # +2 for Sab Update aur Cancel
        cols = st.columns(n_btns)
        for i, (label, btn_key, fields, success_msg) in enumerate(btn_specs):
            with cols[i]:
                if st.button(label, key=btn_key, width='stretch'):
                    save_vehicle_records(bus_number, conflict_df, fields_to_update=fields)
                    st.toast(success_msg)
                    st.session_state[reset_key] += 1
                    for k in [key, ed_key, fetch_key, confirm_key, pending_key, f"{pending_key}_old"]:
                        st.session_state.pop(k, None)
                    st.rerun()
        with cols[len(btn_specs)]:
            if st.button("✅ Sab Update", key=f"yes_{bus_number}", width='stretch'):
                save_vehicle_records(bus_number, conflict_df)
                st.toast("✅ Saari fields update ho gayi!")
                st.session_state[reset_key] += 1
                for k in [key, ed_key, fetch_key, confirm_key, pending_key, f"{pending_key}_old"]:
                    st.session_state.pop(k, None)
                st.rerun()
        with cols[len(btn_specs) + 1]:
            if st.button("❌ Cancel", key=f"no_{bus_number}", width='stretch'):
                for k in [confirm_key, pending_key, f"{pending_key}_old"]:
                    st.session_state.pop(k, None)
                st.rerun()
    else:
        if st.button("💾 Save Changes", key=f"save_{bus_number}", width='stretch'):
            cleaned_df = edited_df[edited_df["Date"].notna()].copy()
            if cleaned_df.empty:
                st.warning("⚠️ No valid rows to save.")
                return

            # ── Cross-vehicle driver clash check — if the same driver name
            # is already 'Present' on a DIFFERENT vehicle on the same date,
            # PAUSE the save (same pattern as the other conflict-confirmation
            # flows above) and show a clear clash screen instead of saving
            # right away. ──
            clashes = []
            for _, crow in cleaned_df.iterrows():
                if crow.get("Status") == "Present" and crow.get("Driver Name"):
                    clash_bus = check_driver_clash(crow["Driver Name"], str(crow["Date"]), bus_number)
                    if clash_bus:
                        clashes.append({
                            "Date": crow["Date"], "Driver": crow["Driver Name"], "Also Present on": clash_bus,
                        })

            if clashes:
                st.session_state[driver_clash_pending_key] = cleaned_df
                st.session_state[f"{driver_clash_pending_key}_clashes"] = clashes
                st.session_state[driver_clash_confirm_key] = True
                st.rerun()
            else:
                _perform_save(cleaned_df)

    st.markdown("### Saved Records 📋")

    # ── Delete row by date ──
    with st.expander("🗑️ Delete a record by date"):
        del_date = st.date_input(
            "Select date to delete", value=None, format="DD-MM-YYYY",
            key=f"del_date_{bus_number}",
        )
        if confirm_button("Delete this record", key=f"del_btn_{bus_number}"):
            if del_date is None:
                st.warning("⚠️ Pehle ek date chuno.")
            else:
                delete_vehicle_record(bus_number, str(del_date))
                st.toast(f"✅ Deleted record for {del_date}")
                st.session_state.pop(fetch_key, None)
                st.rerun()

    if fetch_key not in st.session_state:
        st.session_state[fetch_key] = get_vehicle_records(bus_number)
    fetched_df = st.session_state[fetch_key]

    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        year = year_selectbox(key=f"year_{bus_number}")
    with col1:
        month = st.selectbox("Month", options=list(range(1, 13)), index=date.today().month - 1,
                             format_func=lambda x: date(2000, x, 1).strftime("%B"), key=f"month_{bus_number}")
    with col2:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        half = st.radio("Period", ["1-15", "16-31", "01-31"], index=0 if default_half == "1-15" else 1,
                        horizontal=True, key=f"half_{bus_number}")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key=f"refresh_{bus_number}", width='stretch'):
            st.session_state.pop(fetch_key, None)
            st.rerun()

    if not fetched_df.empty:
        display_df = fetched_df.copy()
        display_df["Date"] = pd.to_datetime(display_df["Date"])
        if "Next" not in display_df.columns:
            display_df["Next"] = False
        start, end           = _get_date_range(year, month, half)
        display_df           = display_df[_period_mask(display_df, year, month, half)].copy()
        # ✅ har row ka asli (effective) half — 01-31 me payment har half ke hisaab se alag nikalta hai
        row_half             = pd.Series([_eff_half(_d, bool(_n)) for _d, _n in zip(display_df["Date"], display_df["Next"])],
                                         index=display_df.index, dtype=object)
        display_df["Date"]   = display_df["Date"].dt.strftime("%Y-%m-%d")
        if "Diesel KM" not in display_df.columns:
            display_df["Diesel KM"] = 0
        display_df = _diesel_from_fills(display_df, bus_number)   # ✅ Diesel = fuel_fills se (sync miss ho to bhi sahi)
        # ✅ Avg: Diesel KM bhara ho to Diesel KM ÷ Diesel, warna Actual KM ÷ Diesel (combined groups neeche override)
        display_df["Avg"] = [
            _avg_value(_dsl, _dkm, _akm)
            for _dsl, _dkm, _akm in zip(display_df["Diesel"], display_df["Diesel KM"], display_df["Actual KM"])
        ]
        for col, default in [("Income", 0), ("Remark", "")]:
            if col not in display_df.columns:
                display_df[col] = default
        display_df = display_df[["Date", "Status", "Driver Name", "Conductor Name",
                                  "Scheduled KM", "Actual KM", "Diesel", "Diesel KM",
                                  "Avg", "Income", "Remark", "Next"]]

        # ── ✅ LF (Load Factor) — Income ke baad wala column. Har row ke liye
        # (Income ÷ Actual KM) ÷ divisor; jis din bus nahi chali / income 0 ho,
        # khali. Combined groups ka LF neeche active_groups ke baad group-total
        # se override hota hai. ──
        display_df.insert(
            display_df.columns.get_loc("Income") + 1, "LF",
            [_load_factor(_inc, _km) for _inc, _km in zip(display_df["Income"], display_df["Actual KM"])],
        )

        # ── ✅ Split-duty override — jis date ka split-duty entry hai, uska
        # Driver Name / Conductor Name column yahan grid mein khud "Naam1
        # (KM1) / Naam2 (KM2)" format mein dikhega, seedha DB se — manual
        # "A / B" type karne ki zaroorat nahi. ──
        _splits_for_grid = get_duty_splits(bus_number, display_df["Date"].tolist())
        if not _splits_for_grid.empty:
            _split_lookup = {str(r["Date"]): r for _, r in _splits_for_grid.iterrows()}

            def _split_display(date_str, p1_col, p1km_col, p2_col, p2km_col, fallback):
                r = _split_lookup.get(date_str)
                if r is None:
                    return fallback
                p1, p1km = str(r.get(p1_col) or "").strip(), float(r.get(p1km_col) or 0)
                p2, p2km = str(r.get(p2_col) or "").strip(), float(r.get(p2km_col) or 0)
                if p1 and p2 and (p1km + p2km) > 0:
                    return f"{p1} ({p1km:.0f}) / {p2} ({p2km:.0f})"
                return fallback

            display_df["Driver Name"] = display_df.apply(
                lambda r: _split_display(r["Date"], "Driver 1", "Driver 1 KM", "Driver 2", "Driver 2 KM", r["Driver Name"]),
                axis=1,
            )
            display_df["Conductor Name"] = display_df.apply(
                lambda r: _split_display(r["Date"], "Conductor 1", "Conductor 1 KM", "Conductor 2", "Conductor 2 KM", r["Conductor Name"]),
                axis=1,
            )

        # ── ✅ Split Duty section — is loaded period ki dates ke liye ──
        with st.expander("👥 Split Duty (ek din, 2 log KM ke hisaab se)"):
            _split_duty_section(bus_number, display_df["Date"].tolist())

        # ── Kayi din ke KM combine karo (Excel jaisa merge cell) — same period me kayi groups ho sakte hain ──
        date_options = display_df["Date"].tolist()
        combine_key = f"km_combines_{bus_number}"
        if combine_key not in st.session_state:
            st.session_state[combine_key] = get_km_combines(bus_number)
        # sirf wahi groups rakho jinki saari dates is loaded period me maujood hain
        active_groups = [
            g for g in st.session_state[combine_key]
            if all(d in date_options for d in g["dates"])
        ]

        # ── ✅ LF — combined group ke liye: group ke total Income ÷ total Actual KM
        # se ek hi LF, group ki pehli member row pe; baaki member rows pe khali
        # (taaki PDF me raw per-date split se galat LF na dikhe; HTML table me
        # ye LF cell waise bhi merge ho jaata hai). ──
        _lf_claimed = set()
        for _g in active_groups:
            if any(_d in _lf_claimed for _d in _g["dates"]):
                continue  # overlapping/duplicate group — skip
            _lf_claimed.update(_g["dates"])
            _m = display_df["Date"].isin(_g["dates"])
            if not _m.any():
                continue
            _g_inc = pd.to_numeric(display_df.loc[_m, "Income"], errors="coerce").fillna(0).sum()
            _g_km  = pd.to_numeric(display_df.loc[_m, "Actual KM"], errors="coerce").fillna(0).sum()
            display_df.loc[_m, "LF"] = float("nan")
            display_df.loc[display_df.index[_m][0], "LF"] = _load_factor(_g_inc, _g_km)
            # ✅ Avg bhi group ke total Diesel / Diesel KM / Actual KM se (pehli member row pe)
            _g_dsl = pd.to_numeric(display_df.loc[_m, "Diesel"], errors="coerce").fillna(0).sum()
            _g_dkm = pd.to_numeric(display_df.loc[_m, "Diesel KM"], errors="coerce").fillna(0).sum()
            display_df.loc[_m, "Avg"] = float("nan")
            display_df.loc[display_df.index[_m][0], "Avg"] = _avg_value(_g_dsl, _g_dkm, _g_km)

        # Overlapping/duplicate groups detect karo (jaise purani testing se stale entries)
        # — inhi ki wajah se table half-broken dikhti thi, ab UI me clearly flag karte hain.
        _claimed = set()
        overlapping_group_ids = set()
        for g in active_groups:
            if any(d in _claimed for d in g["dates"]):
                overlapping_group_ids.add(g["id"])
            else:
                _claimed.update(g["dates"])

        if active_groups:
            _render_km_merged_table(display_df, active_groups)
        else:
            _render_html_table(display_df)

        if overlapping_group_ids:
            st.warning(
                "⚠️ Kuch combined groups ki dates overlap kar rahi hain (purani/duplicate "
                "entries ho sakti hain) — neeche ⚠️ mark ki hui groups ko 'Hatao' se hata do."
            )

        used_dates = {d for g in active_groups for d in g["dates"]}
        available_dates = [d for d in date_options if d not in used_dates]

        if active_groups or len(available_dates) >= 2:
            with st.expander("🔗 Kayi Din Ka KM Combine Karo"):
                if len(available_dates) >= 2:
                    selected_dates = st.multiselect(
                        "Combine karne ke liye dates chuno (2 ya usse zyada)",
                        options=available_dates, key=f"combine_multi_{bus_number}",
                    )
                    if st.button("Combine Karo", key=f"combine_btn_{bus_number}",
                                 disabled=len(selected_dates) < 2):
                        save_km_combine(bus_number, selected_dates)
                        st.session_state[combine_key] = get_km_combines(bus_number)
                        st.rerun()
                    if 0 < len(selected_dates) < 2:
                        st.caption("⚠️ Kam se kam 2 dates chuno.")

                if active_groups:
                    st.caption("Combined groups:")
                    for g in active_groups:
                        dates = g["dates"]
                        rows_g = [display_df[display_df["Date"] == d] for d in dates]
                        sch_vals = [pd.to_numeric(r["Scheduled KM"].iloc[0], errors="coerce") if not r.empty else 0 for r in rows_g]
                        act_vals = [pd.to_numeric(r["Actual KM"].iloc[0], errors="coerce") if not r.empty else 0 for r in rows_g]
                        inc_vals = [pd.to_numeric(r["Income"].iloc[0], errors="coerce") if not r.empty else 0 for r in rows_g]
                        sch_sum = sum(v for v in sch_vals if pd.notna(v))
                        act_sum = sum(v for v in act_vals if pd.notna(v))
                        inc_sum = sum(v for v in inc_vals if pd.notna(v))
                        is_overlap = g["id"] in overlapping_group_ids
                        label = f"{'⚠️ ' if is_overlap else '🔗 '}{' + '.join(dates)}"
                        rc1, rc2, rc3 = st.columns([3, 1, 1])
                        with rc1:
                            st.markdown(
                                f"<span style='{'color:#FFB347;' if is_overlap else ''}'>{label}</span>",
                                unsafe_allow_html=True,
                            )
                        with rc2:
                            # ✅ Mobile-friendly — button tap karke breakdown dikhega,
                            # hover tooltip ki tarah phone pe fail nahi hoga
                            if st.button("🔍 Details", key=f"combine_detail_{bus_number}_{g['id']}"):
                                st.session_state[f"show_detail_{bus_number}_{g['id']}"] = \
                                    not st.session_state.get(f"show_detail_{bus_number}_{g['id']}", False)
                        with rc3:
                            if st.button("❌ Hatao", key=f"uncombine_btn_{bus_number}_{g['id']}"):
                                delete_km_combine(bus_number, g["id"])
                                st.session_state[combine_key] = get_km_combines(bus_number)
                                st.rerun()
                        if st.session_state.get(f"show_detail_{bus_number}_{g['id']}"):
                            detail_rows = [
                                {"Date": d, "Scheduled KM": s, "Actual KM": a, "Income": inc}
                                for d, s, a, inc in zip(dates, sch_vals, act_vals, inc_vals)
                            ]
                            detail_rows.append({
                                "Date": "TOTAL", "Scheduled KM": sch_sum, "Actual KM": act_sum, "Income": inc_sum,
                                "LF": _load_factor(inc_sum, act_sum),
                                "Avg": _avg_value(
                                    pd.to_numeric(display_df.loc[display_df["Date"].isin(dates), "Diesel"], errors="coerce").fillna(0).sum(),
                                    pd.to_numeric(display_df.loc[display_df["Date"].isin(dates), "Diesel KM"], errors="coerce").fillna(0).sum(),
                                    act_sum,
                                ),
                            })
                            _render_html_table(pd.DataFrame(detail_rows))

        total_row = build_total_row(display_df, numeric_cols, label_col="Driver Name")
        _health   = _km_health(display_df, half)
        _render_html_table(pd.DataFrame(columns=total_row.columns), total_row=_total_dict_with_km_flag(total_row, _health))

        # ── 💰 Payment Summary — 2 methods, per-vehicle chosen + saved.
        # Dono methods ke result me se 1% tax + fixed deduction minus hoke
        # Final Payment banta hai. ──
        st.markdown("#### 💰 Payment Summary")
        cfg_key = f"payment_cfg_{bus_number}"
        if cfg_key not in st.session_state:
            st.session_state[cfg_key] = get_vehicle_payment_config(bus_number)
        cfg = st.session_state[cfg_key]

        method_label = st.radio(
            "Payment Method (is vehicle ke liye)",
            ["Standard (Income − KM×Rate − Tax)", "IPKM Slab (kuch vehicles ke liye)"],
            index=0 if cfg["method"] == "standard" else 1,
            key=f"payment_method_{bus_number}", horizontal=True,
        )
        method = "standard" if "Standard" in method_label else "ipkm_slab"

        # ── Rate / IPKM inputs — Final Fixed Deduction usi row me (Standard: rate ke saath, IPKM Slab: threshold + deduction ke saath) ──
        _fd_help = "Payment banne ke baad minus hoga"
        if method == "standard":
            pc1, pc2 = st.columns([2, 1])
            with pc1:
                payment_rate = st.number_input(
                    "Rate per Actual KM (₹)", min_value=0.0, step=0.5, format="%.2f",
                    value=float(cfg["rate"]), key=f"payment_rate_input_{bus_number}",
                )
            with pc2:
                final_deduction = st.number_input(
                    "Final Fixed Deduction (₹)", min_value=0.0, step=50.0, format="%.2f",
                    value=float(cfg["final_deduction"]), key=f"final_deduction_{bus_number}", help=_fd_help,
                )
            threshold, deduction = cfg["ipkm_threshold"], cfg["ipkm_deduction"]
        else:
            ic1, ic2, ic3 = st.columns(3)
            with ic1:
                threshold = st.number_input(
                    "IPKM Threshold (amount1)", min_value=0.0, step=0.1, format="%.2f",
                    value=float(cfg["ipkm_threshold"]), key=f"ipkm_threshold_{bus_number}",
                )
            with ic2:
                deduction = st.number_input(
                    "Deduction (amount2)", min_value=0.0, step=0.1, format="%.2f",
                    value=float(cfg["ipkm_deduction"]), key=f"ipkm_deduction_{bus_number}",
                    help="Ye amount 80%/85% KM shortfall deduction me per-KM rate ki tarah bhi use hota hai.",
                )
            with ic3:
                final_deduction = st.number_input(
                    "Final Fixed Deduction (₹)", min_value=0.0, step=50.0, format="%.2f",
                    value=float(cfg["final_deduction"]), key=f"final_deduction_{bus_number}", help=_fd_help,
                )
            payment_rate = cfg["rate"]

        # ── ✅ KM shortfall rules — On/Off radio (alag-alag). Saved value vehicle_payment_rate table se aati hai
        # aur neeche 💾 Save Payment Config dabane par wahin save hoti hai.
        #   80% : har period (1-15 aur 16-31) alag check, kam pade to usi period ke bill se katega.
        #   85% : dono period combine (poora month) check, deduction sirf 2nd period (16-31) ke bill me.
        #   Deduction rate: Standard = Rate per Actual KM, IPKM Slab = Deduction (amount2). ──
        _rules_key = f"km_rules_{bus_number}"
        if _rules_key not in st.session_state:
            st.session_state[_rules_key] = get_km_rules(bus_number)
        _saved_rules = st.session_state[_rules_key]
        rr1, rr2 = st.columns(2)
        with rr1:
            rule80_on = st.radio(
                "📉 80% rule — har period alag (1-15 / 16-31)", ["On", "Off"],
                index=0 if _saved_rules["rule80_on"] else 1, horizontal=True, key=f"rule80_{bus_number}",
                help="Period ka Actual KM, Scheduled KM ke 80% se kam ho to (80% × Scheduled − Actual) KM × rate us period ke bill se katega. Rate: Standard me Rate per Actual KM, IPKM Slab me Deduction (amount2). 💾 Save Payment Config se save hota hai.",
            ) == "On"
        with rr2:
            rule85_on = st.radio(
                "📉 85% rule — dono period combine, deduction 16-31 me", ["On", "Off"],
                index=0 if _saved_rules["rule85_on"] else 1, horizontal=True, key=f"rule85_{bus_number}",
                help="Poore month (1-15 + 16-31 combine) ka KM 85% se kam ho to shortfall KM × rate sirf 2nd period (16-31) ke bill se katega. 80% rule me jo KM pehle hi kat chuke, wo dobara nahi ginte. 💾 Save Payment Config se save hota hai.",
            ) == "On"

        # ── ✅ Tax per period — user define karta hai (har bus ka alag), vehicle_payment_rate.period_tax me save hota hai.
        # Har half-period (1-15 / 16-31) me itna tax katta hai, daily split ke saath (period_tax() dekho). ──
        _tax_key = f"period_tax_cfg_{bus_number}"
        if _tax_key not in st.session_state:
            st.session_state[_tax_key] = get_period_tax_cfg(bus_number)
        _tax_cfg = st.session_state[_tax_key]
        _tax_eff = tax_for_period(_tax_cfg, start)   # is period pe abhi jo amount lagu hai
        period_tax_amt = st.number_input(
            f"🧾 Tax per period (₹) — {start.strftime('%d %b %Y')} wale period se lagu",
            min_value=0.0, step=100.0, format="%.2f",
            value=float(_tax_eff), key=f"period_tax_input_{bus_number}_{year}_{month}_{half}",
            help="Badloge aur 💾 Save Payment Config dabaoge to naya amount isi period se lagu hoga (daily split). Isse pehle ke periods purane amount pe hi rahenge.",
        )
        _tax_edited = abs(period_tax_amt - _tax_eff) > 0.005
        _amt_for = lambda ps: period_tax_amt if _tax_edited else tax_for_period(_tax_cfg, ps)   # har half ka amount (01-31 me alag ho sakta hai)

        # ══════════════════════════════════════════════════════════════
        # ⚙️ PERIOD ADJUSTMENTS — Divyanjan / IPKM statement items / 75% LF rule
        # Sab DB me save hota hai aur payment me sirf SAVED value lagti hai. Har tab me: period chuno -> alag Add / Update / Remove buttons.
        # ══════════════════════════════════════════════════════════════
        _prow = _read_period_row(bus_number)
        _div_cfg, _adj_cfg = _parse_div(_prow), _parse_adj(_prow)
        _view_halves = ["1-15", "16-31"] if half == "01-31" else [half]
        _div_vals = {_h: float(_div_cfg.get(_div_key(year, month, _h), 0.0)) for _h in _view_halves}
        _adj_vals = {_h: {_f: float(_adj_cfg.get(_div_key(year, month, _h), {}).get(_f, 0.0)) for _f, _ in ADJ_FIELDS}
                     for _h in _view_halves}

        # status line: is view me kya-kya lagu hai
        _status = []
        for _h in _view_halves:
            _bits = []
            if _div_vals[_h] > 0:
                _bits.append(f"🧑‍🦽 Divyanjan ₹{_div_vals[_h]:,.0f}")
            if any(v > 0 for v in _adj_vals[_h].values()):
                _bits.append("🧾 Statement items")
            if _bits:
                _status.append(f"**{_h}:** " + " · ".join(_bits))
        st.caption("⚙️ Is period me lagu (saved): " + ("  |  ".join(_status) if _status else "koi adjustment nahi"))

        _pa_msg = st.session_state.pop(f"_pa_msg_{bus_number}", None)

        def _pa_done(msg, *wkeys):
            for _wk in wkeys:
                st.session_state.pop(_wk, None)
            st.session_state[f"_pa_msg_{bus_number}"] = msg
            st.session_state[f"_pa_open_{bus_number}"] = True    # save ke baad panel khula rahe (band na ho)
            st.rerun()

        def _pa_pick(tag):
            """Year / Month / Period chunne wala row — default wahi jo abhi khula hai (view badle to default bhi badalta hai)."""
            _yo = year_options()
            _vk = f"{bus_number}_{year}_{month}_{half}"
            _c1, _c2, _c3 = st.columns([1, 1.4, 1.4])
            with _c1:
                _py = st.selectbox("Year", _yo, index=_yo.index(year) if year in _yo else len(_yo) - 1, key=f"pa_{tag}_y_{_vk}")
            with _c2:
                _pm = st.selectbox("Month", list(range(1, 13)), index=month - 1,
                                   format_func=lambda x: date(2000, x, 1).strftime("%B"), key=f"pa_{tag}_m_{_vk}")
            with _c3:
                _ph = st.radio("Period", ["1-15", "16-31"], index=0 if half in ("1-15", "01-31") else 1,
                               horizontal=True, key=f"pa_{tag}_h_{_vk}")
            return _py, _pm, _ph, _div_key(_py, _pm, _ph)

        with st.expander("⚙️ Period adjustments — Divyanjan · Statement items · 75% LF rule", expanded=bool(st.session_state.get(f"_pa_open_{bus_number}", False))):
            if _pa_msg:
                st.success(_pa_msg)
            # tabs ki jagah selector: save ke baad rerun par bhi wahi section khula rehta hai (st.tabs har baar pehle tab par laut jata tha)
            _sec_opts = ["🧑‍🦽 Divyanjan", "🧾 Statement items", "✂️ 75% LF rule"]
            _sec = st.radio("Kya set karna hai?", _sec_opts, horizontal=True, key=f"pa_sec_{bus_number}", label_visibility="collapsed")

            # ── Tab 1: Divyanjan ──
            if _sec == _sec_opts[0]:
                st.caption("Income me se minus hota hai: Net Income = Income − Divyanjan. Standard me LF / 75% rule aur IPKM method me IPKM isi Net Income par lagta hai.")
                _py, _pm, _ph, _pk = _pa_pick("div")
                _cur = float(_div_cfg.get(_pk, 0.0))
                st.markdown(f"✅ **Saved:** ₹{_cur:,.0f}" if _cur > 0 else "ℹ️ Is period ke liye abhi kuch saved nahi hai")
                _amt = st.number_input("Divyanjan amount (₹)", min_value=0.0, step=100.0, format="%.2f", value=_cur,
                                       key=f"pa_div_amt_{bus_number}_{_pk}")
                _b1, _b2, _b3 = st.columns(3)
                with _b1:
                    if st.button("➕ Add", key=f"pa_div_add_{bus_number}_{_pk}", width='stretch', disabled=_cur > 0,
                                 help="Naya amount — sirf tab jab is period me abhi kuch saved na ho"):
                        if _amt <= 0:
                            st.warning("⚠️ Amount 0 se zyada daalo.")
                        elif save_divyanjan(bus_number, {_pk: _amt}):
                            _pa_done(f"✅ Divyanjan add ho gaya — {_fmt_pk(_pk)}: ₹{_amt:,.0f}")
                with _b2:
                    if st.button("✏️ Update", key=f"pa_div_upd_{bus_number}_{_pk}", width='stretch', disabled=_cur <= 0,
                                 help="Saved amount badlo (hatana ho to Remove)"):
                        if _amt <= 0:
                            st.warning("⚠️ Amount 0 se zyada daalo (hatana ho to Remove dabao).")
                        elif save_divyanjan(bus_number, {_pk: _amt}):
                            _pa_done(f"✅ Divyanjan update ho gaya — {_fmt_pk(_pk)}: ₹{_amt:,.0f}")
                with _b3:
                    if st.button("🗑️ Remove", key=f"pa_div_del_{bus_number}_{_pk}", width='stretch', disabled=_cur <= 0,
                                 help="Is period ka divyanjan hata do"):
                        if save_divyanjan(bus_number, {_pk: 0.0}):
                            _pa_done(f"🗑️ Divyanjan hata diya — {_fmt_pk(_pk)}", f"pa_div_amt_{bus_number}_{_pk}")
                if _div_cfg:
                    st.caption("📋 Saved periods:")
                    _render_html_table(pd.DataFrame([{"Period": _fmt_pk(k), "Divyanjan (−)": f"₹{v:,.0f}"}
                                                     for k, v in sorted(_div_cfg.items(), reverse=True)]))

            # ── Tab 2: Statement items (Standard + IPKM dono) ──
            elif _sec == _sec_opts[1]:
                _leave_days = int((display_df["Status"] == "On Leave").sum())
                st.caption("Gross Payment = Payment + Income refund + Refund of 80% + 75% LF payback − Last month due recovery (TDS isi gross par). "
                           f"Leave deduction aur Penalty by ARM TDS ke baad katte hain. (Is view me On Leave / Absent: **{_leave_days} din**)")
                _py, _pm, _ph, _pk = _pa_pick("adj")
                _saved_a = _adj_cfg.get(_pk, {})
                _has_a = any(float(_saved_a.get(_f, 0)) > 0 for _f, _ in ADJ_FIELDS)
                st.markdown("✅ **Saved hai** — neeche amounts dikh rahe hain" if _has_a else "ℹ️ Is period ke liye abhi kuch saved nahi hai")
                _new_a = {}
                for _row_fields in (ADJ_FIELDS[:3], ADJ_FIELDS[3:]):
                    for _fc, (_af, _al) in zip(st.columns(3), _row_fields):
                        with _fc:
                            _new_a[_af] = float(st.number_input(_al, min_value=0.0, step=100.0, format="%.2f",
                                                                value=float(_saved_a.get(_af, 0.0)), key=f"pa_adj_{bus_number}_{_pk}_{_af}"))
                _wkeys = [f"pa_adj_{bus_number}_{_pk}_{_f}" for _f, _ in ADJ_FIELDS]
                _b1, _b2, _b3 = st.columns(3)
                with _b1:
                    if st.button("➕ Add", key=f"pa_adj_add_{bus_number}_{_pk}", width='stretch', disabled=_has_a,
                                 help="Naye amounts — sirf tab jab is period me abhi kuch saved na ho"):
                        if not any(v > 0 for v in _new_a.values()):
                            st.warning("⚠️ Kam se kam ek amount 0 se zyada daalo.")
                        elif save_adjust(bus_number, {_pk: _new_a}):
                            _pa_done(f"✅ Statement items add ho gaye — {_fmt_pk(_pk)}")
                with _b2:
                    if st.button("✏️ Update", key=f"pa_adj_upd_{bus_number}_{_pk}", width='stretch', disabled=not _has_a,
                                 help="Saved amounts badlo (0 karoge to wo item hat jayega)"):
                        if save_adjust(bus_number, {_pk: _new_a}):
                            _pa_done(f"✅ Statement items update ho gaye — {_fmt_pk(_pk)}")
                with _b3:
                    if st.button("🗑️ Remove", key=f"pa_adj_del_{bus_number}_{_pk}", width='stretch', disabled=not _has_a,
                                 help="Is period ke saare statement items hata do"):
                        if save_adjust(bus_number, {_pk: {_f: 0.0 for _f, _ in ADJ_FIELDS}}):
                            _pa_done(f"🗑️ Statement items hata diye — {_fmt_pk(_pk)}", *_wkeys)
                _hist = [{"Period": _fmt_pk(k), **{_al: f"₹{v.get(_f, 0):,.0f}" for _f, _al in ADJ_FIELDS if v.get(_f, 0) > 0}}
                         for k, v in sorted(_adj_cfg.items(), reverse=True) if any(v.get(_f, 0) > 0 for _f, _ in ADJ_FIELDS)]
                if _hist:
                    st.caption("📋 Saved periods:")
                    _render_html_table(pd.DataFrame(_hist).fillna("—"))

            # ── Section 3: 75% LF rule — upar ka income usi period me nahi milta; aadha baad ke period me payback ──
            else:
                if method != "standard":
                    st.info("Ye sirf **Standard** method ke liye hai (upar Payment Method me Standard chuno).")
                else:
                    st.caption("LF 75% se upar jaye to upar ke income ka payment **usi period me nahi milta** (poora kat-ta hai). "
                               "Uska aadha baad ke kisi period me payback hota hai — wo us period me yahan se add karo.")
                    _py, _pm, _ph, _pk = _pa_pick("lf")
                    _pby, _pbm, _pbh = _prev_period(_py, _pm, _ph)
                    _ex, _net_p, _km_p = _lf_excess_of(fetched_df, bus_number, _pby, _pbm, _pbh, _div_cfg)
                    _sugg = round(_ex / 2.0, 2)
                    _cur  = float(_adj_cfg.get(_pk, {}).get("lf_payback", 0.0))
                    _pname = _fmt_pk(_div_key(_pby, _pbm, _pbh))
                    st.markdown(f"Pichla period (**{_pname}**): 75% LF cut **₹{_ex:,.0f}** → aadha payback **₹{_sugg:,.0f}**" if _ex > 0
                                else f"Pichle period (**{_pname}**) me 75% LF cut nahi laga.")
                    st.markdown(f"✅ **Saved payback:** ₹{_cur:,.0f}" if _cur > 0 else "ℹ️ Is period me payback add nahi hua")
                    _amt = st.number_input("Payback amount (₹)", min_value=0.0, step=100.0, format="%.2f",
                                           value=_cur if _cur > 0 else _sugg, key=f"pa_lf_amt_{bus_number}_{_pk}")
                    _b1, _b2, _b3 = st.columns(3)
                    with _b1:
                        if st.button("➕ Add", key=f"pa_lf_add_{bus_number}_{_pk}", width='stretch', disabled=_cur > 0,
                                     help="Is period me payback jodo (amount badal bhi sakte ho)"):
                            if _amt <= 0:
                                st.warning("⚠️ Amount 0 se zyada daalo.")
                            elif save_adjust(bus_number, {_pk: {"lf_payback": _amt}}):
                                _pa_done(f"✅ 75% LF payback add ho gaya — {_fmt_pk(_pk)}: ₹{_amt:,.0f}")
                    with _b2:
                        if st.button("✏️ Update", key=f"pa_lf_upd_{bus_number}_{_pk}", width='stretch', disabled=_cur <= 0,
                                     help="Saved payback badlo"):
                            if _amt <= 0:
                                st.warning("⚠️ Amount 0 se zyada daalo (hatana ho to Remove dabao).")
                            elif save_adjust(bus_number, {_pk: {"lf_payback": _amt}}):
                                _pa_done(f"✅ 75% LF payback update ho gaya — {_fmt_pk(_pk)}: ₹{_amt:,.0f}")
                    with _b3:
                        if st.button("🗑️ Remove", key=f"pa_lf_del_{bus_number}_{_pk}", width='stretch', disabled=_cur <= 0,
                                     help="Is period ka payback hata do"):
                            if save_adjust(bus_number, {_pk: {"lf_payback": 0.0}}):
                                _pa_done(f"🗑️ 75% LF payback hata diya — {_fmt_pk(_pk)}", f"pa_lf_amt_{bus_number}_{_pk}")
                    _lf_hist = [{"Period": _fmt_pk(k), "75% LF payback (+)": f"₹{v.get('lf_payback', 0):,.0f}"}
                                for k, v in sorted(_adj_cfg.items(), reverse=True) if v.get("lf_payback", 0) > 0]
                    if _lf_hist:
                        st.caption("📋 Saved periods:")
                        _render_html_table(pd.DataFrame(_lf_hist))

        if st.button("💾 Save Payment Config", key=f"save_payment_cfg_{bus_number}", width='stretch'):
            save_vehicle_payment_config(bus_number, payment_rate, method, threshold, deduction, final_deduction)
            if _tax_edited and save_period_tax(bus_number, _tax_cfg, period_tax_amt, start):   # ✅ is period se lagu, history usi table me
                st.session_state[_tax_key] = get_period_tax_cfg(bus_number)
            _ok_rules = save_km_rules(bus_number, rule80_on, rule85_on)   # ✅ 80%/85% On/Off bhi usi table me
            st.session_state[cfg_key] = get_vehicle_payment_config(bus_number)
            if _ok_rules:
                st.session_state[_rules_key] = {"rule80_on": rule80_on, "rule85_on": rule85_on}
                st.toast("✅ Saved!")
                st.rerun()

        # ── ✅ Poora payment hisaab ek hi function se (Bus Report bhi yahi use karta hai) — live widget values pass hoti hain ──
        _cfg_live = {"method": method, "rate": payment_rate, "ipkm_threshold": threshold,
                     "ipkm_deduction": deduction, "final_deduction": final_deduction}
        P = compute_payment_view(
            bus_number, display_df, year, month, half, fetched_df, cfg=_cfg_live,
            rules={"rule80_on": rule80_on, "rule85_on": rule85_on}, tax_cfg=_tax_cfg,
            tax_override=(period_tax_amt if _tax_edited else None), div_cfg=_div_cfg, adj_cfg=_adj_cfg)
        total_income, total_actual_km = P["total_income"], P["total_km"]
        _groups, _group_halves, _tax_spans, _n_periods = P["groups"], P["group_halves"], P["tax_spans"], P["n_periods"]
        _ded_rate, _stats, _sf, shortfall_total = P["ded_rate"], P["stats"], P["sf"], P["shortfall_total"]
        _lf_div, _lf_rows, _pay_groups, _res = P["lf_div"], P["lf_rows"], P["pay_groups"], P["res"]
        tax_total, final_deduction_total = P["tax_total"], P["final_deduction_total"]
        raw_payment, tax_amount = P["raw_payment"], P["tax_amount"]
        final_payment, tax_pct = P["final_payment"], P["tax_pct"]   # shortfall + tax + fixed deduction + leave/penalty sab minus ho chuke

        _km_cards(_health, display_df, bus_number)   # ✅ KM cards: Payment Summary ke cards ke theek upar

        if method == "standard":
            km_cost = sum(r["km_cost"] for r in _res)
            mc1, mc2, mc3, mc4 = st.columns(4)
            mc1.metric("Total Income", f"₹{total_income:,.0f}")
            mc2.metric("KM Cost", f"₹{km_cost:,.0f}",
                       help=f"Actual KM × Rate per KM\n\n= {total_actual_km:,.0f} × ₹{payment_rate:.2f} = **₹{km_cost:,.0f}**")
            mc3.metric("Tax (daily split)", f"₹{tax_total:,.0f}",
                       help="Period ka tax ÷ period ke din = per-din tax, × ab tak ke din\n\n" + _tax_calc_lines(_tax_spans))
            mc4.metric("Payment (before final cut)", f"₹{raw_payment:,.0f}")
            # ✅ PDF cards (Helvetica me ₹ nahi chalta, isliye "Rs")
            pdf_cards = [
                ("Total Income", f"Rs {total_income:,.0f}"), ("KM Cost", f"Rs {km_cost:,.0f}"),
                ("Tax (daily split)", f"Rs {tax_total:,.0f}"), ("Payment (before final cut)", f"Rs {raw_payment:,.0f}"),
            ]

            # ── ✅ LF / Divyanjan / 75% LF cards (Standard method) ──
            _multi = len(_lf_rows) > 1
            _lbl   = lambda i: (f"**{_group_halves[i]}:** " if _multi else "")
            _div_total = sum(r["div"] for r in _lf_rows)
            _net_total = sum(r["inc"] for r in _lf_rows)
            _lf_all  = (_net_total / total_actual_km / _lf_div) if total_actual_km > 0 and _net_total > 0 else None
            _cap_all = sum((r["cap"] or 0.0) for r in _lf_rows)
            _exc_all = sum(r["exc"] for r in _lf_rows)
            _ipkm75  = LF_CAP_PCT * _lf_div
            _h_lf  = "(Net Income ÷ Actual KM) ÷ " + f"{_lf_div}" + "\n\n" + "\n\n".join(
                f"{_lbl(i)}(₹{r['inc']:,.0f} ÷ {r['km']:,.0f}) ÷ {_lf_div} = **{r['lf']:.2f}%**"
                + (f"  (Net Income = ₹{r['gross']:,.0f} − Divyanjan ₹{r['div']:,.0f})" if r["div"] > 0 else "")
                for i, r in enumerate(_lf_rows) if r["lf"] is not None
            ) if _lf_all is not None else "Is period me income / KM nahi hai"
            _h_div = ("Net Income = Basic Income − Divyanjan\n\n" + "\n\n".join(
                f"{_lbl(i)}₹{r['gross']:,.0f} − ₹{r['div']:,.0f} = **₹{r['inc']:,.0f}**" for i, r in enumerate(_lf_rows))
                + "\n\nAbhi nahi hai to 0 chhodo — baad me upar 'Divyanjan amount' me daalke 💾 Save Payment Config dabao, payment apne aap dobara nikal jayega.")
            _h_cap = f"75% LF par income/KM = {LF_CAP_PCT} × {_lf_div} = ₹{_ipkm75:.3f}\n\n" + "\n\n".join(
                f"{_lbl(i)}₹{_ipkm75:.3f} × {r['km']:,.0f} KM = **₹{r['cap']:,.0f}**" for i, r in enumerate(_lf_rows) if r["cap"] is not None
            )
            _share_of = lambda r: "is period me nahi milta"
            _h_exc = "Net Income − 75% LF cap (sirf jab LF 75% se upar ho)\n\n" + "\n\n".join(
                (f"{_lbl(i)}₹{r['inc']:,.0f} − ₹{r['cap']:,.0f} = **₹{r['exc']:,.0f}** — {_share_of(r)}" if r["exc"] > 0
                 else f"{_lbl(i)}LF ≤ {LF_CAP_PCT}% ✓ — cut nahi")
                for i, r in enumerate(_lf_rows) if r["cap"] is not None
            ) + "\n\nAadha hissa baad ke period me payback: ⚙️ Period adjustments → 75% LF rule"
            lc1, lc2, lc3 = st.columns(3)
            lc1.metric(f"{'🔴' if (_lf_all or 0) > LF_CAP_PCT else '🟢'} LF (is period)",
                       f"{_lf_all:.2f}%" if _lf_all is not None else "—", help=_h_lf)
            lc2.metric("🔒 75% LF Income (cap)", f"₹{_cap_all:,.0f}" if _cap_all else "—", help=_h_cap)
            lc3.metric("✂️ 75% LF se upar ka income", f"₹{_exc_all:,.0f}", help=_h_exc)
            pdf_cards += [
                ("LF", f"{_lf_all:.2f}%" if _lf_all is not None else "-"),
                ("75% LF cap income", f"Rs {_cap_all:,.0f}" if _cap_all else "-"),
                ("Income above 75% LF", f"Rs {_exc_all:,.0f}"),
            ]
            if _div_total > 0:
                pdf_cards += [("Divyanjan (-)", f"Rs {_div_total:,.0f}"), ("Net Income", f"Rs {_net_total:,.0f}")]
        else:
            _net_inc_total = sum(r["inc"] for r in _lf_rows)     # Income − Divyanjan
            ipkm = round((_net_inc_total - tax_total) / total_actual_km, 2) if total_actual_km > 0 else 0
            _slabs    = {r["slab"] for r in _res}
            slab_used = next(iter(_slabs)) if len(_slabs) == 1 else "Mixed (halves alag)"
            mc1, mc2, mc3, mc4 = st.columns(4)
            mc1.metric("Total Income", f"₹{total_income:,.0f}")
            mc2.metric("IPKM", f"₹{ipkm:.2f}",
                       help=(f"(Income − Divyanjan − Tax) ÷ Total Actual KM\n\n= (₹{total_income:,.0f} − ₹{total_income - _net_inc_total:,.0f} − ₹{tax_total:,.0f}) ÷ {total_actual_km:,.0f} = **₹{ipkm:.2f}**"
                             + (f"\n\nTax ka hisaab:\n\n{_tax_calc_lines(_tax_spans)}")
                             + ("\n\n01-31 me har half ka slab alag lagta hai" if _n_periods > 1 else "")))
            mc3.metric("Slab Used", slab_used)
            mc4.metric("Payment (before final cut)", f"₹{raw_payment:,.0f}")
            pdf_cards = [
                ("Total Income", f"Rs {total_income:,.0f}"), ("IPKM", f"Rs {ipkm:.2f}"),
                ("Slab Used", slab_used), ("Payment (before final cut)", f"Rs {raw_payment:,.0f}"),
            ]

        # ── ✅ Divyanjan / Refund − Recovery / Leave deduction / Penalty by ARM cards (Standard + IPKM dono) ──
        _multi_c = len(_group_halves) > 1
        _lbl_c   = lambda h: (f"**{h}:** " if _multi_c else "")
        _div_tot = sum(r["div"] for r in _lf_rows)
        _adds, _recs, _leaves, _pens = P["adds"], P["recs"], P["tot"]["leave_ded"], P["tot"]["penalty_arm"]
        _h_div_c = ("Net Income = Income − Divyanjan\n\n" + "\n\n".join(
            f"{_lbl_c(_group_halves[i])}₹{r['gross']:,.0f} − ₹{r['div']:,.0f} = **₹{r['inc']:,.0f}**" for i, r in enumerate(_lf_rows))
            + ("\n\nIPKM isi Net Income se nikalta hai." if method == "ipkm_slab" else "\n\nLF aur 75% LF rule isi Net Income par lagta hai.")
            + "\n\nAbhi nahi hai to ⚙️ Period adjustments → Divyanjan me baad me add kar sakte ho.")
        _lines_adj = []
        for _gh in _group_halves:
            _av = _adj_vals.get(_gh, {})
            _parts = [f"{_al} ₹{_av.get(_af, 0):,.0f}" for _af, _al in ADJ_FIELDS[:3] if _av.get(_af, 0) > 0]
            _lines_adj.append(f"{_lbl_c(_gh)}" + (" · ".join(_parts) if _parts else "koi adjustment nahi"))
        _h_adj = ("Gross Payment = Payment + Income refund + Refund of 80% − Last month due recovery\n\n"
                  + "\n\n".join(_lines_adj)
                  + f"\n\n+ ₹{_adds:,.0f} − ₹{_recs:,.0f} = **₹{_adds - _recs:,.0f}**  (TDS isi gross par lagta hai)")
        cc1, cc2, cc3, cc4 = st.columns(4)
        cc1.metric("🧑‍🦽 Divyanjan (−)", f"₹{_div_tot:,.0f}" if _div_tot > 0 else "—", help=_h_div_c)
        cc2.metric("🧾 Refund − Recovery", f"₹{_adds - _recs:,.0f}" if (_adds or _recs) else "—", help=_h_adj)
        cc3.metric("🏖️ Leave deduction (−)", f"₹{_leaves:,.0f}" if _leaves > 0 else "—",
                   help="TDS ke baad (OTHER DEDUCTION) me katta hai. Amount ⚙️ Period adjustments → Statement items me daalo.")
        cc4.metric("⚖️ Penalty by ARM (−)", f"₹{_pens:,.0f}" if _pens > 0 else "—",
                   help="TDS ke baad (OTHER DEDUCTION) me katta hai — TDS penalty se pehle wale payment par lagta hai. Amount ⚙️ Period adjustments → Statement items me daalo.")
        if method == "ipkm_slab" and _div_tot > 0:
            pdf_cards += [("Divyanjan (-)", f"Rs {_div_tot:,.0f}")]
        if _adds or _recs:
            pdf_cards += [("Refund - Recovery", f"Rs {_adds - _recs:,.0f}")]
        if _leaves > 0:
            pdf_cards += [("Leave deduction (-)", f"Rs {_leaves:,.0f}")]
        if _pens > 0:
            pdf_cards += [("Penalty by ARM (-)", f"Rs {_pens:,.0f}")]

        # ── Fuel cost — fuel_fills (Diesel View tab) se, is period ke saare fills ka Amount.
        # Fill nahi hai to "—" dikhega, fill add hote hi apne aap aa jayega. ──
        _fills = get_fuel_fills(bus_number, str(start.date()), str(end.date()))
        diesel_cost = float(pd.to_numeric(_fills["Amount"], errors="coerce").fillna(0).sum()) if not _fills.empty else 0.0
        # ✅ IPKM Slab method: is period ka fuel (diesel/CNG) total bhi Final Payment me se minus hota hai
        # (Standard method me nahi). Is se neeche ka Final Payment, Payment/KM aur hero card sab isi se chalte hain.
        fuel_deducted = diesel_cost if method == "ipkm_slab" else 0.0
        payment_before_fuel = final_payment
        final_payment = final_payment - fuel_deducted
        _fuel_note = ("\n\n**IPKM method: ye Final Payment me se minus hota hai**" if method == "ipkm_slab" and diesel_cost > 0 else "")
        pay_per_km  = final_payment / total_actual_km if total_actual_km > 0 else 0
        fuel_per_km = diesel_cost / total_actual_km if (total_actual_km > 0 and diesel_cost > 0) else None

        # ── ✅ Vehicle Expenses — Profit per Bus / Expenses page jaisa hi logic (_split_expenses):
        # normal kharche us period ki date se, recurring (installment/insurance) kharche apne
        # coverage ke periods me barabar baante hue (rules Expenses page me set hote hain).
        # fuel/diesel/cng category skip — wo fuel_fills se already upar aa raha hai (double count na ho). ──
        from src.screens.profit_per_bus import _load_rules, _split_expenses   # lazy import — circular import se bachne ke liye
        expense_total, recurring_part = 0.0, 0.0
        _exp = get_vehicle_expenses(bus_number)
        if not _exp.empty:
            _e = pd.DataFrame({
                "bus_number": bus_number,
                "date":       pd.to_datetime(_exp["Date"], errors="coerce"),
                "category":   _exp["Category"].fillna("").astype(str),
                "amount":     pd.to_numeric(_exp["Amount"], errors="coerce").fillna(0),
            }).dropna(subset=["date"])
            _e = _e[~_e["category"].str.strip().str.lower().isin({"fuel", "diesel", "cng"})]
            _rules  = _load_rules()
            _ranges = [(start, end)] if half != "01-31" else [_get_date_range(year, month, "1-15"), _get_date_range(year, month, "16-31")]
            _parts  = [_split_expenses(_e, _rules, pd.Timestamp(_a), pd.Timestamp(_b))[0] for _a, _b in _ranges]   # 01-31: dono halves ka hissa
            _parts  = [_pp for _pp in _parts if not _pp.empty]
            _contrib = pd.concat(_parts, ignore_index=True) if _parts else pd.DataFrame(columns=["bus_number", "Category", "amount", "recurring"])
            if not _contrib.empty:
                expense_total  = float(_contrib["amount"].sum())
                recurring_part = float(_contrib.loc[_contrib["recurring"], "amount"].sum())
        expense_per_km = expense_total / total_actual_km if (total_actual_km > 0 and expense_total > 0) else None

        # ── Cards: Row 2 = kaat-chhaant (tax/deduction) + fuel + expenses (4 cards),
        # Row 3 = Final Payment HERO (sabse bada, highlighted) + per-KM chips ──
        fp1, fp2, fp3, fp4 = st.columns(4)
        _pp = int(round(tax_pct * 100))
        _tax_pct_help = "(Payment − KM shortfall deduction) × " + f"{_pp}%" + " — loss (negative) par tax nahi\n\n" + "\n\n".join(
            f"{('**' + _gh + ':** ') if _n_periods > 1 else ''}(₹{r['raw']:,.0f} − ₹{r['pre_tax_ded']:,.0f}) = ₹{r['net']:,.0f}"
            + (f" × {_pp}% = **₹{r['tax_amount']:,.0f}**" if r["net"] > 0 else " → negative, tax ₹0")
            for _gh, r in zip(_group_halves, _res)
        ) + (f"\n\n**Total = ₹{tax_amount:,.0f}**" if _n_periods > 1 else "")
        fp1.metric(f"{_pp}% Tax", f"₹{tax_amount:,.0f}", help=_tax_pct_help)
        fp2.metric("Final Fixed Deduction", f"₹{final_deduction_total:,.0f}")
        fp3.metric(f"⛽ {fuel_label(bus_number)} Total", f"₹{diesel_cost:,.0f}" if diesel_cost > 0 else "—",
                   help=(f"Is period ke {len(_fills)} fills ke Amount (Qty × Rate) ka total\n\n"
                         f"Total Qty = {float(pd.to_numeric(_fills['Quantity'], errors='coerce').fillna(0).sum()):,.2f}\n\n"
                         f"= **₹{diesel_cost:,.0f}**" + _fuel_note) if diesel_cost > 0
                        else f"Is period ka {fuel_label(bus_number)} fill abhi nahi hua")
        fp4.metric("🧾 Expenses (is period ka)", f"₹{expense_total:,.0f}",
                   help=(f"Normal kharche + recurring (installment/insurance) ka is period ka hissa\n\n"
                         f"= ₹{expense_total - recurring_part:,.0f} + ₹{recurring_part:,.0f} = **₹{expense_total:,.0f}**"))

        # ── ✅ KM shortfall deduction cards (80% / 85% rules) — sirf jab koi rule On ho ──
        if rule80_on or rule85_on:
            _vh = ["1-15", "16-31"] if half == "01-31" else [half]
            _pf = lambda h: f"{_sf['pct'][h]:.1f}%" if h in _sf["pct"] else "—"

            if not rule80_on:
                _help80 = "80% rule Off hai"
            else:
                _l80 = []
                for h in _vh:
                    s_, a_ = _stats.get(h, (0.0, 0.0))
                    if s_ <= 0:
                        _l80.append(f"**{h}:** Scheduled KM nahi hai")
                    elif h in _sf["km80"]:
                        _l80.append(
                            f"**{h}:** {a_:,.0f} ÷ {s_:,.0f} = {_sf['pct'][h]:.1f}% (< 80%)\n\n"
                            f"Shortfall = 80% × {s_:,.0f} − {a_:,.0f} = {_sf['km80'][h]:,.0f} KM (round-off)\n\n"
                            f"= {_sf['km80'][h]:,.0f} × ₹{_sf['rate80'].get(h, 0):.2f} = **₹{_sf['km80'][h] * _sf['rate80'].get(h, 0):,.0f}**")
                    else:
                        _l80.append(f"**{h}:** {a_:,.0f} ÷ {s_:,.0f} = {_sf['pct'][h]:.1f}% (≥ 80%) ✓ — deduction nahi")
                _help80 = "\n\n".join(_l80) + (f"\n\n**Total 80% = ₹{_sf['ded80']:,.0f}**" if len(_vh) > 1 else "")

            _s_m = sum(v[0] for v in _stats.values())
            _a_m = sum(v[1] for v in _stats.values())
            if not rule85_on:
                _help85 = "85% rule Off hai"
            elif half == "1-15":
                _help85 = "85% rule sirf 2nd period (16-31) / 01-31 view me lagta hai — 1-15 me kuch nahi katta"
            elif _sf["month_pct"] is None:
                _help85 = "Is month me Scheduled KM nahi hai"
            else:
                _help85 = f"Poora month (1-15 + 16-31): {_a_m:,.0f} ÷ {_s_m:,.0f} = {_sf['month_pct']:.1f}%"
                if _sf["km85"] > 0:
                    _cov = sum(_sf["km80"].values())
                    _help85 += (f" (< 85%)\n\nShortfall = 85% × {_s_m:,.0f} − {_a_m:,.0f} = {_round_km(0.85 * _s_m - _a_m):,.0f} KM"
                                f"\n\n− 80% rule me kate hue {_cov:,.0f} KM = {_sf['km85']:,.0f} KM"
                                f"\n\n= {_sf['km85']:,.0f} × ₹{_sf['rate85']:.2f} = **₹{_sf['ded85']:,.0f}**")
                elif _sf["month_pct"] < 85:
                    _help85 += " (< 85%) — shortfall 80% rule me hi cover ho chuka, extra deduction nahi"
                else:
                    _help85 += " (≥ 85%) ✓ — deduction nahi"

            sd1, sd2, sd3 = st.columns(3)
            sd1.metric("📉 80% Shortfall Deduction", f"₹{_sf['ded80']:,.0f}" if rule80_on else "Off", help=_help80)
            sd2.metric("📉 85% Shortfall Deduction",
                       "Off" if not rule85_on else ("—" if half == "1-15" else f"₹{_sf['ded85']:,.0f}"), help=_help85)
            sd3.metric("📉 Total KM Shortfall Deduction", f"₹{shortfall_total:,.0f}",
                       help=f"80% + 85% = ₹{_sf['ded80']:,.0f} + ₹{_sf['ded85']:,.0f} = **₹{shortfall_total:,.0f}**\n\nPayment me se TAX SE PEHLE minus hota hai, tax bache hue par lagta hai")
            if (_sf["km80"] or _sf["km85"] > 0) and _ded_rate <= 0:
                st.warning("⚠️ Shortfall deduction rate 0 hai ("
                           + ("Rate per Actual KM" if method == "standard" else "Deduction (amount2)")
                           + "), isliye deduction ₹0 aa raha hai.")

        _money2 = lambda v: f"₹{v:,.2f}" if v is not None else "—"
        _chip   = lambda l, v: f"<div class='fp-chip'><div class='l'>{l}</div><div class='v'>{v}</div></div>"
        _chips  = (_chip("🛣️ Payment / KM", _money2(pay_per_km))
                   + _chip(f"⛽ {fuel_label(bus_number)} / KM", _money2(fuel_per_km))
                   + _chip("🧾 Expense / KM", _money2(expense_per_km)))
        _neg    = " neg" if final_payment < 0 else ""
        _sub    = f"Bus {bus_number} · {date(2000, month, 1).strftime('%B')} ({half}) · {total_actual_km:,.0f} KM"
        if fuel_deducted > 0:
            _sub += f" · ₹{payment_before_fuel:,.0f} − {fuel_label(bus_number)} ₹{fuel_deducted:,.0f}"
        if method == "standard" and any(r["exc"] > 0 for r in _lf_rows):
            _sub += f" · 75% LF cut ₹{sum(r['exc'] * (1 - r['share']) for r in _lf_rows):,.0f}"
        st.markdown(
            _HERO_CSS + "".join(l.strip() for l in (
                f"<div class='fp-hero'>"
                f"<div class='fp-main'><div class='lbl'>💵 Final Payment</div>"
                f"<div class='val{_neg}'>₹{final_payment:,.0f}</div><div class='sub'>{_sub}</div></div>"
                f"<div class='fp-chips'>{_chips}</div>"
                f"</div>"
            ).splitlines()),
            unsafe_allow_html=True,
        )

        # ══════════════════════════════════════════════════════════════
        # 📄 PAYMENT BREAKDOWN — statement jaisa step-by-step. Har line ke saath "Kahan se" — kaun si cheez kahan se judi / kati,
        # aur jo abhi add nahi hui (Divyanjan / refund / recovery / leave / penalty) uske saamne dikhega ki kahan se add hogi.
        # ══════════════════════════════════════════════════════════════
        _S      = lambda v: f"₹{v:,.0f}"
        _plus   = lambda v: f"+ ₹{abs(v):,.0f}"
        _minus  = lambda v: f"− ₹{abs(v):,.0f}"
        _gross_pay = sum(r["net"] for r in _res)
        _net_all   = sum(r["inc"] for r in _lf_rows)
        _tot_adj   = lambda f: sum(float(_adj_vals.get(_h, {}).get(f, 0.0)) for _h in _group_halves)
        _bd = []
        _add_row = lambda step, amt, src="": _bd.append({"Step": step, "Amount": amt, "Kahan se": src})

        _add_row("Basic Income", _S(total_income), "Vehicle records")
        if _div_tot > 0:
            _add_row("− Divyanjan", _minus(_div_tot), "Period adjustments")
            _add_row("= Net Income", _S(_net_all))
        if method == "standard":
            _inc_used = sum(pi for pi, _k_, _t_ in _pay_groups)
            _unpaid   = sum(r["exc"] * (1 - r["share"]) for r in _lf_rows)
            if _lf_all is not None:
                _add_row("LF", f"{_lf_all:.2f}%", f"Net Income ÷ KM ÷ {_lf_div}")
                _add_row("75% LF cap", _S(_cap_all), f"{LF_CAP_PCT} × {_lf_div} × KM")
                if _exc_all > 0:
                    _add_row("− 75% LF se upar ka income", _minus(_unpaid), "Is period me nahi milta")
                    _add_row("= Income (cap ke baad)", _S(_inc_used))
            _add_row("− KM Cost", _minus(km_cost), f"₹{payment_rate:.2f} × KM")
            _add_row("− Tax", _minus(tax_total), "Tax per period")
        else:
            _add_row("− Tax", _minus(tax_total), "Tax per period")
            _add_row("IPKM", f"₹{ipkm:.2f}", "(Net Income − Tax) ÷ KM")
            _add_row("Slab", slab_used, f"Threshold ₹{threshold:.2f} · Deduction ₹{deduction:.2f}")
        _add_row("= Payment", _S(raw_payment))

        _extras = False
        _plain = lambda lbl: lbl.rsplit(" (", 1)[0]
        for _f_, _lbl_ in ADJ_FIELDS:                       # role ke hisaab se apne aap (naya field bhi aa jayega)
            _r_, _v_ = ADJ_ROLE.get(_f_), P["tot"][_f_]
            if _r_ in ("add", "rec") and _v_ > 0:
                _extras = True
                _add_row(("+ " if _r_ == "add" else "− ") + _plain(_lbl_), _plus(_v_) if _r_ == "add" else _minus(_v_), "Period adjustments")
        if shortfall_total > 0:
            _extras = True
            _add_row("− KM shortfall (80% / 85%)", _minus(shortfall_total), "Auto")
        if _extras:
            _add_row("= Gross Payment", _S(_gross_pay))
        _add_row(f"− TDS ({_pp}%)", _minus(tax_amount), f"Gross ka {_pp}%")
        _add_row("− Software charges", _minus(final_deduction_total), "Final Fixed Deduction")
        for _f_, _lbl_ in ADJ_FIELDS:                       # TDS ke baad wale (leave, penalty ...)
            if ADJ_ROLE.get(_f_) == "post" and P["tot"][_f_] > 0:
                _add_row("− " + _plain(_lbl_), _minus(P["tot"][_f_]), "Period adjustments")
        if fuel_deducted > 0:
            _add_row(f"− {fuel_label(bus_number)}", _minus(fuel_deducted), "Diesel View")
        bill_lock_panel(bus_number, year, month, half, final_payment)
        with st.expander("📄 Payment breakdown", expanded=True):
            _render_html_table(pd.DataFrame(_bd), total_row={"Step": "= NET PAYMENT", "Amount": _S(final_payment), "Kahan se": ""})

        pdf_cards += [
            (f"{int(tax_pct*100)}% Tax", f"Rs {tax_amount:,.0f}"),
            ("Final Fixed Deduction", f"Rs {final_deduction_total:,.0f}"),
        ]
        if rule80_on:
            pdf_cards.append(("80% Shortfall Deduction", f"Rs {_sf['ded80']:,.0f}"))
        if rule85_on and half != "1-15":
            pdf_cards.append(("85% Shortfall Deduction", f"Rs {_sf['ded85']:,.0f}"))
        if fuel_deducted > 0:
            pdf_cards.append((f"{fuel_label(bus_number)} deducted", f"Rs {fuel_deducted:,.0f}"))
        pdf_cards += [
            ("Final Payment", f"Rs {final_payment:,.0f}"),
            ("Final Payment / KM", f"Rs {pay_per_km:,.2f}"),
            (f"{fuel_label(bus_number)} Total", f"Rs {diesel_cost:,.0f}" if diesel_cost > 0 else "-"),
            (f"{fuel_label(bus_number)} / KM", f"Rs {fuel_per_km:,.2f}" if fuel_per_km is not None else "-"),
            ("Expenses (this period)", f"Rs {expense_total:,.0f}"),
            ("Expense / KM", f"Rs {expense_per_km:,.2f}" if expense_per_km is not None else "-"),
        ]

        # ── ✅ Save — 2 options. Dono PDFs me combined dates merged dikhti hain
        # (active_groups pass hota hai). With Cards me saare Payment Summary cards bhi print hote hain. ──
        _fname = f"vehicle_records_{bus_number}_{date(2000,month,1).strftime('%B')}_{half.replace('-','_')}"
        sv1, sv2, _sv3 = st.columns([1, 1, 2])
        with sv1:
            st.download_button(
                "📥 Save with Cards (PDF)",
                data=_generate_pdf(display_df, total_row, bus_number, month, half,
                                   cards=pdf_cards, groups=active_groups),
                file_name=f"{_fname}_with_cards.pdf", mime="application/pdf",
                key=f"pdf_cards_{bus_number}", width='stretch',
            )
        with sv2:
            st.download_button(
                "📥 Save without Cards (PDF)",
                data=_generate_pdf(display_df, total_row, bus_number, month, half,
                                   groups=active_groups),
                file_name=f"{_fname}.pdf", mime="application/pdf",
                key=f"pdf_{bus_number}", width='stretch',
            )
    else:
        st.info("No records found.")


# ──────────────────────────────────────────────
# 2. DRIVER SALARY
# ──────────────────────────────────────────────
@st.fragment   # section ke andar ka click sirf isi section ko rerun karta hai (poora page nahi)
def driver_salary(bus_number: str = ""):
    if not _guard_bus(bus_number, finance=True):
        return
    key       = f"driver_salary_{bus_number}"
    ed_key    = f"editor_salary_{bus_number}"
    fetch_key = f"fetched_salary_{bus_number}"

    if key not in st.session_state:
        st.session_state[key] = pd.DataFrame({
            "Date":        [date.today()],
            "Driver Name": [None],
            "Salary":      [0],
            "Transaction": [""],
        })

    st.markdown("### Driver Salary 💰")
    st.data_editor(
    st.session_state[key],
    num_rows="dynamic",
    width='stretch',
    hide_index=True,
    key=ed_key,
    column_config={
        "Date":        st.column_config.DateColumn("Date", default=date.today()),
        "Driver Name": st.column_config.TextColumn("Driver Name"),
        "Salary":      st.column_config.NumberColumn("Salary", min_value=0, default=0),
        "Transaction": st.column_config.SelectboxColumn("Transaction", options=["cash", "online"], default="cash"),
    },
)

    editor_state = st.session_state.get(ed_key, {})
    edited_df    = _apply_editor_state(st.session_state[key], editor_state)

    if st.button("💾 Save Changes", key=f"save_salary_{bus_number}"):
        cleaned_df = edited_df[
            edited_df["Driver Name"].notna() &
            (edited_df["Driver Name"].astype(str).str.strip() != "")
        ].copy()
        if cleaned_df.empty:
            st.warning("⚠️ No valid rows to save.")
            return
        save_driver_salary(cleaned_df, bus_number=bus_number)
        st.toast("✅ Saved!")
        st.session_state.pop(key, None)
        st.session_state.pop(ed_key, None)  
        st.session_state.pop(fetch_key, None)
        st.rerun()
        
    st.markdown("### Saved Salary Records 📋")
    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        sal_year = year_selectbox(key=f"sal_year_{bus_number}")
    with col1:
        sal_month = st.selectbox("Month", options=list(range(1, 13)), index=date.today().month - 1,
                                 format_func=lambda x: date(2000, x, 1).strftime("%B"),
                                 key=f"sal_month_{bus_number}")
    with col2:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        sal_half = st.radio("Period", ["1-15", "16-31"], index=0 if default_half == "1-15" else 1,
                            horizontal=True, key=f"sal_half_{bus_number}")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key=f"ref_sal_{bus_number}", width='stretch'):
            st.session_state.pop(fetch_key, None)
            st.rerun()

    if fetch_key not in st.session_state:
        st.session_state[fetch_key] = get_driver_salary(bus_number=bus_number)
    fetched_df = st.session_state[fetch_key]

    if not fetched_df.empty:
        disp = fetched_df.copy()
        disp["Date"] = pd.to_datetime(disp["Date"])
        start, end   = _get_date_range(sal_year, sal_month, sal_half)
        disp         = disp[(disp["Date"] >= start) & (disp["Date"] <= end)].copy()
        disp["Date"] = disp["Date"].dt.strftime("%Y-%m-%d")

        st.data_editor(
            disp, width='stretch', hide_index=True, num_rows="dynamic",
            key=f"edit_sal_{bus_number}",
            column_config={
                "id":          None,
                "Date":        st.column_config.TextColumn("Date"),
                "Driver Name": st.column_config.TextColumn("Driver Name"),
                "Salary":      st.column_config.NumberColumn("Salary", min_value=0),
                "Transaction": st.column_config.TextColumn("Transaction"),
                "Updated By":  None,
            }
        )

        if st.button("💾 Update Salary", key=f"update_sal_{bus_number}"):
            sal_state = st.session_state.get(f"edit_sal_{bus_number}", {})
            for row_idx, changes in sal_state.get("edited_rows", {}).items():
                update_driver_salary(disp.iloc[row_idx]["id"], changes)
            for row_idx in sorted(sal_state.get("deleted_rows", []), reverse=True):
                delete_driver_salary(disp.iloc[row_idx]["id"])
            st.toast("✅ Updated!")
            st.session_state.pop(fetch_key, None)
            st.rerun()

        total_row = build_total_row(disp, ["Salary"], label_col="Driver Name")
        _render_html_table(pd.DataFrame(columns=total_row.columns), total_row=total_row.iloc[0].to_dict())
    else:
        st.info("No records found.")


# ──────────────────────────────────────────────
# 3. VEHICLE EXPENSES
# ──────────────────────────────────────────────
@st.fragment   # section ke andar ka click sirf isi section ko rerun karta hai (poora page nahi)
def expenses(bus_number: str = ""):
    if not _guard_bus(bus_number, finance=True):
        return
    key       = f"expenses_{bus_number}"
    ed_key    = f"editor_expenses_{bus_number}"
    fetch_key = f"fetched_expenses_{bus_number}"

    if key not in st.session_state:
        st.session_state[key] = pd.DataFrame({
            "Date":        [date.today()],
            "Category":    [""],
            "Amount":      [0],
            "Description": [""],
        })

    st.markdown("### Vehicle Expenses 🧾")
    st.data_editor(
        st.session_state[key],
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=ed_key,
        column_config={
            "Date":        st.column_config.DateColumn("Date", default=date.today()),
            "Category":    st.column_config.TextColumn("Category"),
            "Amount":      st.column_config.NumberColumn("Amount", min_value=0, default=0),
            "Description": st.column_config.TextColumn("Description"),
        },
    )

    editor_state = st.session_state.get(ed_key, {})
    edited_df    = _apply_editor_state(st.session_state[key], editor_state)

    if st.button("💾 Save Changes", key=f"save_expenses_{bus_number}"):
        cleaned_df = edited_df[
            edited_df["Category"].notna() &
            (edited_df["Category"].str.strip() != "")
        ].copy()
        if cleaned_df.empty:
            st.warning("⚠️ No valid rows to save.")
            return
        save_vehicle_expenses(bus_number, cleaned_df)
        st.toast("✅ Saved!")
        st.session_state.pop(key, None)
        st.session_state.pop(ed_key, None)  
        st.session_state.pop(fetch_key, None)
        st.rerun()

    st.markdown("### Saved Expenses 📋")
    if fetch_key not in st.session_state:
        st.session_state[fetch_key] = get_vehicle_expenses(bus_number)
    fetched_df = st.session_state[fetch_key]

    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        exp_year = year_selectbox(key=f"exp_year_{bus_number}")
    with col1:
        exp_month = st.selectbox("Month", options=list(range(1, 13)), index=date.today().month - 1,
                                 format_func=lambda x: date(2000, x, 1).strftime("%B"),
                                 key=f"exp_month_{bus_number}")
    with col2:
        exp_period = st.radio("Period", ["1-15", "16-31", "01-31"], index=2,
                              horizontal=True, key=f"exp_period_{bus_number}")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Refresh", key=f"ref_exp_{bus_number}", width='stretch'):
            st.session_state.pop(fetch_key, None)
            st.rerun()

    if not fetched_df.empty:
        display_exp = fetched_df.copy()
        display_exp["Date"] = pd.to_datetime(display_exp["Date"])
        start, end  = _get_date_range(exp_year, exp_month, exp_period)
        display_exp = display_exp[(display_exp["Date"] >= start) & (display_exp["Date"] <= end)].copy()
        display_exp["Date"] = display_exp["Date"].dt.strftime("%Y-%m-%d")

        st.data_editor(
            display_exp, width='stretch', hide_index=True, num_rows="dynamic",
            key=f"edit_exp_{bus_number}",
            column_config={
                "id":          None,
                "Date":        st.column_config.TextColumn("Date"),
                "Category":    st.column_config.TextColumn("Category"),
                "Amount":      st.column_config.NumberColumn("Amount", min_value=0),
                "Description": st.column_config.TextColumn("Description"),
            }
        )

        if st.button("💾 Update Expenses", key=f"update_exp_{bus_number}"):
            exp_state = st.session_state.get(f"edit_exp_{bus_number}", {})
            for row_idx, changes in exp_state.get("edited_rows", {}).items():
                update_vehicle_expense(display_exp.iloc[row_idx]["id"], changes)
            for row_idx in sorted(exp_state.get("deleted_rows", []), reverse=True):
                delete_vehicle_expense(display_exp.iloc[row_idx]["id"])
            st.toast("✅ Updated!")
            st.session_state.pop(fetch_key, None)
            st.rerun()

        total_amount = pd.to_numeric(display_exp["Amount"], errors="coerce").sum()
        st.markdown(f"""
        <div style='background:#2D2D5E;border-radius:8px;padding:12px 20px;margin-top:8px;'>
            <span style='color:#aaa;'>Total: </span>
            <span style='color:#7B8CFF;font-size:1.2rem;font-weight:bold;'>₹{total_amount:,.0f}</span>
        </div>""", unsafe_allow_html=True)

        pdf_data = _generate_expenses_pdf(
            display_exp[["Date", "Category", "Amount", "Description"]],
            bus_number, exp_month, exp_period
        )
        st.download_button("📥 Download PDF", data=pdf_data,
                           file_name=f"expenses_{bus_number}_{date(2000,exp_month,1).strftime('%B')}_{exp_period.replace('-','_')}.pdf",
                           mime="application/pdf", key=f"exp_pdf_{bus_number}")
    else:
        st.info("No records found.")


# ──────────────────────────────────────────────
# 4. DIESEL / CNG VIEW — multiple fills per date allowed
# ──────────────────────────────────────────────
@st.fragment   # section ke andar ka click sirf isi section ko rerun karta hai (poora page nahi)
def diesel_view(bus_number: str = ""):
    if not _guard_bus(bus_number):
        return
    fuel = fuel_label(bus_number)
    st.markdown(f"### {fuel} View ⛽")

    col_year, col1, col2, col3 = st.columns([1, 2, 2, 1])
    with col_year:
        d_year = year_selectbox(key=f"diesel_year_{bus_number}")
    with col1:
        d_month = st.selectbox("Month", options=list(range(1, 13)),
                               index=date.today().month - 1,
                               format_func=lambda x: date(2000, x, 1).strftime("%B"),
                               key=f"diesel_month_{bus_number}")
    with col2:
        d_period = st.radio("Period", ["1-15", "16-31", "01-31"],
                            index=2, horizontal=True,
                            key=f"diesel_period_{bus_number}")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        load = st.button("🔄 Load", key=f"diesel_load_{bus_number}", width='stretch')

    # ✅ DB se rate + payment load karo (bus + month + period wise)
    # ⚠️ NOTE: diesel_details table sirf (bus_number, month, period) se keyed
    # hai — koi 'year' column nahi hai. Matlab neeche wala "Default rate"
    # aur "Payment Status" har saal ke isi month+period ke liye SAME record
    # dikhayega/save karega (fuel_fills ki actual entries neeche year ke
    # hisaab se sahi filter hoti hain, sirf yeh rate/payment config alag hai).
    state_key = f"diesel_state_{bus_number}_{d_month}_{d_period}"
    if state_key not in st.session_state or load:
        st.session_state[state_key] = get_diesel_rate_payment(bus_number, d_month, d_period)

    saved = st.session_state[state_key]

    universal_rate = st.number_input(
        f"⛽ Default rate ({fuel})",
        min_value=0.0, step=0.01, format="%.2f",
        value=saved["rate"],
        key=f"diesel_rate_input_{bus_number}_{d_month}_{d_period}"
    )

    start, end = _get_date_range(d_year, d_month, d_period)

    # ── ✅ Naya fill add karo — ek din mein jitni baar chaho fill kar sakte ho ──
    st.markdown(f"#### ➕ Add {fuel} Fill")
    # reset counter — Add ke baad Amount/Qty inputs khali ho jaate hain (warna purana Amount
    # agle fill ki quantity ko override kar deta)
    _rk_key = f"fill_rk_{bus_number}"
    _rk     = st.session_state.get(_rk_key, 0)

    fc1, fc2, fc3, fc4, fc5 = st.columns([2, 2, 2, 2, 1])
    with fc1:
        fill_date = st.date_input("Date", value=date.today(), key=f"fill_date_{bus_number}")
    with fc2:
        fill_amount = st.number_input("Amount (₹)", min_value=0.0, step=100.0, format="%.2f",
                                       help=f"Rupye bharoge to {fuel} apne aap = Amount ÷ Rate se nikal jayega",
                                       key=f"fill_amt_{bus_number}_{_rk}")
    with fc3:
        fill_qty = st.number_input(f"{fuel} (L)", min_value=0.0, step=0.01, format="%.2f",
                                    key=f"fill_qty_{bus_number}_{_rk}")
    with fc4:
        fill_rate = st.number_input("Rate (₹/L)", min_value=0.0, step=0.01, format="%.2f",
                                     value=universal_rate, key=f"fill_rate_{bus_number}")

    # ✅ Amount (₹) bhara ho to quantity = Amount ÷ Rate (Amount ko priority, {fuel} (L) wali value ignore).
    # Amount hi nahi bhara to {fuel} (L) jaisa pehle tha waisa.
    save_qty = None
    if fill_amount > 0:
        if fill_rate > 0:
            save_qty = round(fill_amount / fill_rate, 4)
            st.caption(
                f"💰 ₹{fill_amount:,.2f} ÷ ₹{fill_rate:.2f} = **{save_qty:.2f} {fuel}** — Add dabate hi yahi "
                f"quantity lagegi ({fuel} (L) wali value ignore hogi)."
            )
        else:
            st.caption("⚠️ Amount se quantity nikalne ke liye Rate 0 se zyada daalo.")
    elif fill_qty > 0:
        save_qty = fill_qty

    with fc5:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("Add", key=f"fill_add_{bus_number}", width='stretch'):
            if save_qty and save_qty > 0:
                save_fuel_fill(bus_number, str(fill_date), save_qty, fill_rate)
                st.session_state[_rk_key] = _rk + 1   # inputs reset
                _bust_bus_cache(bus_number)
                st.toast("✅ Entry added!")
                st.rerun()
            elif fill_amount > 0:
                st.warning("⚠️ Rate 0 se zyada daalo, tabhi Amount se quantity nikal sakti hai.")
            else:
                st.warning(f"⚠️ {fuel} quantity ya Amount 0 se zyada honi chahiye.")

    fetch_key = f"fills_df_{bus_number}"
    if load or fetch_key not in st.session_state:
        st.session_state[fetch_key] = get_fuel_fills(
            bus_number, str(start.date()), str(end.date())
        )
    df = st.session_state.get(fetch_key, pd.DataFrame())

    # ── Migration nudge — sirf df empty hone par nahi, balki JAB BHI
    # kahin bhi (kisi bhi period me) legacy vehicle_records.diesel data
    # ho jo fuel_fills me abhi tak nahi aaya — taaki koi bhi date miss na ho ──
    unmigrated_dates = get_unmigrated_diesel_dates(bus_number)
    if unmigrated_dates:
        st.warning(
            f"⚠️ Vehicle Records tab me {len(unmigrated_dates)} din ka purana "
            f"{fuel.lower()} data bhara hua hai jo abhi yahan nahi aaya."
        )
        with st.expander("🔍 Kaunsi dates flag ho rahi hain (debug)"):
            st.write(sorted(unmigrated_dates))
        if st.button(f"📦 Purana {fuel} data migrate karo ({len(unmigrated_dates)} din)", key=f"migrate_{bus_number}"):
            count = migrate_diesel_to_fuel_fills(bus_number)
            _bust_bus_cache(bus_number)
            if count:
                st.success(f"✅ {count} purani entries migrate ho gayi! Refresh ho raha hai...")
            else:
                st.error(
                    "⚠️ Koi entry migrate nahi hui — matlab in dates ka diesel value 0 ya "
                    "khaali hai (sirf date column ka mismatch tha), ya fuel_fills me pehle "
                    "se hi (kisi aur reason se) row maujood hai. Neeche dates check karo."
                )
            st.rerun()

    if df.empty:
        st.info(f"No {fuel.lower()} records found for this period.")
        return

    st.markdown(f"#### 📋 All {fuel} Entries (individual fills)")
    st.caption("✏️ Rate/Qty edit karne ke liye cell pe click karo.")
    ed_key = f"diesel_editor_{bus_number}"
    st.data_editor(
        df, width='stretch', hide_index=True, key=ed_key,
        column_config={
            "id":       None,
            "Date":     st.column_config.TextColumn("Date", disabled=True),
            "Quantity": st.column_config.NumberColumn(f"{fuel} (L)", min_value=0.0, format="%.2f"),
            "Rate":     st.column_config.NumberColumn("Rate (₹/L)", min_value=0.0, format="%.2f"),
            "Amount":   st.column_config.NumberColumn("Amount (₹)", disabled=True, format="%.2f"),
        }
    )
    editor_state = st.session_state.get(ed_key, {})
    if editor_state.get("edited_rows"):
        changed = False
        for row_idx, changes in editor_state["edited_rows"].items():
            if row_idx < len(df):
                update_fuel_fill(bus_number, df.iloc[row_idx]["id"], changes)
                changed = True
        if changed:
            _bust_bus_cache(bus_number)
            st.session_state.pop(ed_key, None)
            st.rerun()

    # ── ✅ Explicit Delete section — data_editor ka checkbox-select+Delete-key
    # tarika hide_index ke saath bharosemand nahi hai, isliye ek guaranteed
    # dropdown+button diya hai (Vehicle Records tab ke "Delete by date" jaisa) ──
    with st.expander(f"🗑️ Ek {fuel} entry delete karo"):
        options = {
            f"{row['Date']} — {row['Quantity']:.2f} L @ ₹{row['Rate']:.2f} (₹{row['Amount']:.2f})": row["id"]
            for _, row in df.iterrows()
        }
        if options:
            selected_label = st.selectbox("Entry chuno", options=list(options.keys()), key=f"del_fill_select_{bus_number}")
            if confirm_button("Delete this entry", key=f"del_fill_btn_{bus_number}"):
                delete_fuel_fill(bus_number, options[selected_label])
                st.toast("✅ Entry delete ho gayi!")
                _bust_bus_cache(bus_number)
                st.session_state.pop(ed_key, None)
                st.rerun()
        else:
            st.caption("Koi entry nahi hai delete karne ke liye.")

    # ── ✅ Date-wise summary — same date ke multiple fills yahan add hoke dikhte hain ──
    st.markdown(f"#### 📊 Date-wise {fuel} Summary")
    summary_df = df.groupby("Date").agg(
        Fills=("id", "count"), Total_Qty=("Quantity", "sum"), Total_Amount=("Amount", "sum")
    ).reset_index()
    summary_df.columns = ["Date", "Fills", f"Total {fuel} (L)", "Total Amount (₹)"]
    _render_html_table(summary_df)

    total_diesel = df["Quantity"].sum()
    total_amount = df["Amount"].sum()

    # ── Summary cards ──
    st.markdown(f"""
    <div style='background:#1e1e3a;border-radius:10px;padding:16px 24px;margin:12px 0;
                display:flex;gap:40px;flex-wrap:wrap;'>
        <div>
            <div style='color:#aaa;font-size:0.85rem;'>Total {fuel}</div>
            <div style='color:#7B8CFF;font-size:1.3rem;font-weight:bold;'>{total_diesel:.2f} L</div>
        </div>
        <div>
            <div style='color:#aaa;font-size:0.85rem;'>Total Amount</div>
            <div style='color:#FFB347;font-size:1.3rem;font-weight:bold;'>₹{total_amount:,.2f}</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    # ── Payment Status (editable + saved per bus+month+period) ──
    st.markdown("#### Payment Status")

    edit_mode_key = f"diesel_pay_edit_{bus_number}_{d_month}_{d_period}"
    if edit_mode_key not in st.session_state:
        st.session_state[edit_mode_key] = False

    is_locked = saved["payment_done"] and not st.session_state[edit_mode_key]

    pay_col1, pay_col2 = st.columns(2)
    with pay_col1:
        paid_amount = st.number_input(
            "Amount Paid (₹)", min_value=0.0, step=0.01, format="%.2f",
            value=saved["paid_amount"],
            disabled=is_locked,
            key=f"diesel_paid_input_{bus_number}_{d_month}_{d_period}"
        )
    with pay_col2:
        payment_done = st.checkbox(
            "✅ Payment Done",
            value=saved["payment_done"],
            disabled=is_locked,
            key=f"diesel_pay_chk_{bus_number}_{d_month}_{d_period}"
        )

    btn_col1, btn_col2 = st.columns([1, 1])
    with btn_col1:
        if st.button("💾 Save Rate & Payment", key=f"diesel_save_{bus_number}_{d_month}_{d_period}",
                     width='stretch'):
            save_diesel_rate_payment(bus_number, d_month, d_period,
                                      universal_rate, paid_amount, payment_done)
            st.session_state[state_key] = {
                "rate": universal_rate, "paid_amount": paid_amount, "payment_done": payment_done
            }
            st.session_state[edit_mode_key] = False
            st.toast("✅ Saved!")
            st.rerun()
    with btn_col2:
        if saved["payment_done"] and not st.session_state[edit_mode_key]:
            if st.button("✏️ Edit Payment", key=f"diesel_edit_{bus_number}_{d_month}_{d_period}",
                         width='stretch'):
                st.session_state[edit_mode_key] = True
                st.rerun()

    remaining = total_amount - paid_amount
    if payment_done or remaining <= 0:
        st.markdown("""
        <div style='background:#1B5E20;border-radius:10px;padding:14px 24px;margin-top:10px;'>
            <span style='color:#69F0AE;font-size:1.1rem;font-weight:bold;'>✅ Fully Paid</span>
        </div>""", unsafe_allow_html=True)
    else:
        st.markdown(f"""
        <div style='background:#4a1010;border-radius:10px;padding:14px 24px;margin-top:10px;
                    display:flex;justify-content:space-between;align-items:center;'>
            <span style='color:#FF5252;font-size:1.1rem;font-weight:bold;'>⚠️ Payment Pending</span>
            <span style='color:#FFB347;font-size:1.2rem;font-weight:bold;'>Remaining: ₹{remaining:,.2f}</span>
        </div>""", unsafe_allow_html=True)


# ──────────────────────────────────────────────
# 5. SALARY CHECK
# ──────────────────────────────────────────────
def salary_check_view():
    if not _guard_bus("", finance=True):
        return
    st.markdown("### Salary Check 📊")
    col1, col2, col3 = st.columns([2, 2, 1])
    with col1:
        from_date = st.date_input("From", value=None, key="sc_from", format="YYYY-MM-DD")
    with col2:
        to_date = st.date_input("To", value=None, key="sc_to", format="YYYY-MM-DD")
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key="sc_load"):
            st.session_state["salary_check_df"] = get_salary_check(
                from_date=str(from_date) if from_date else None,
                to_date=str(to_date) if to_date else None,
            )
    if "salary_check_df" in st.session_state:
        df = st.session_state["salary_check_df"]
        if not df.empty:
            _render_html_table(df)
        else:
            st.info("No data found.")


# ────────── AUTO BILL LOCK ──────────
# Current period + usse pichla bill open, baaki sab locked (jab tak unlock na karo)
def _unlocked(bus):
    res = supabase.table("bill_unlocks").select("period_key").eq("bus_number", bus).execute()
    return {r["period_key"] for r in res.data or []}


def _is_old(key):
    today = date.today()
    y, m, h = _prev_period(today.year, today.month, "1-15" if today.day <= 15 else "16-31")
    ky, km, kh = key.split("-", 2)
    return (int(ky), int(km), int(kh.split("-")[0])) < (y, m, int(h.split("-")[0]))


def _stop_if_locked(bus, keys):
    opened = _unlocked(bus)
    hit = sorted({k for k in keys if _is_old(k) and k not in opened})
    if hit:
        st.error(f"🔒 Bill locked hai: {', '.join(map(_fmt_pk, hit))}. Pehle unlock karo.")
        st.stop()


def _key_of(d, is_next=False):
    d = pd.Timestamp(d)
    half = _eff_half(d, is_next)
    if is_next and d.day > 15:          # 16-31 + Next = agle month ka 1-15
        d = d + pd.offsets.MonthBegin(1)
    return _div_key(d.year, d.month, half)


def _next_flags(bus):
    recs = get_vehicle_records(bus)
    if recs.empty or "Next" not in recs.columns:
        return {}
    return {str(d)[:10]: n == True for d, n in zip(recs["Date"], recs["Next"])}


def _date_keys(bus, dates):
    nxt = _next_flags(bus)
    return [_key_of(d, nxt.get(str(d)[:10], False)) for d in dates]


def _record_keys(bus, df, *a):
    nxt = _next_flags(bus)
    keys = [_key_of(d, n == True) for d, n in zip(df["Date"], df["Next"])]
    keys += [_key_of(d, nxt[str(d)[:10]]) for d in df["Date"] if str(d)[:10] in nxt]
    return keys


def _fill_date(bus, fill_id):
    f = get_fuel_fills(bus, "2000-01-01", "2100-12-31")
    return list(f.loc[f["id"] == fill_id, "Date"])


def _combine_dates(bus, gid):
    return [d for g in get_km_combines(bus) if g["id"] == gid for d in g["dates"]]


def _guard(fn, keys_of):
    def wrapped(bus, *args, **kwargs):
        _stop_if_locked(bus, keys_of(bus, *args))
        return fn(bus, *args, **kwargs)
    return wrapped


_one_date = lambda bus, d, *a: _date_keys(bus, [d])

save_vehicle_records       = _guard(save_vehicle_records, _record_keys)
delete_vehicle_record      = _guard(delete_vehicle_record, _one_date)
save_fuel_fill             = _guard(save_fuel_fill, _one_date)
replace_fuel_fill_for_date = _guard(replace_fuel_fill_for_date, _one_date)
clear_fuel_fills_for_date  = _guard(clear_fuel_fills_for_date, _one_date)
update_fuel_fill           = _guard(update_fuel_fill, lambda b, i, *a: _date_keys(b, _fill_date(b, i)))
delete_fuel_fill           = _guard(delete_fuel_fill, lambda b, i: _date_keys(b, _fill_date(b, i)))
save_duty_split            = _guard(save_duty_split, _one_date)
delete_duty_split          = _guard(delete_duty_split, _one_date)
save_km_combine            = _guard(save_km_combine, lambda b, ds: _date_keys(b, ds))
delete_km_combine          = _guard(delete_km_combine, lambda b, i: _date_keys(b, _combine_dates(b, i)))
save_divyanjan             = _guard(save_divyanjan, lambda b, u: list(u))
save_adjust                = _guard(save_adjust, lambda b, u: list(u))


def bill_lock_panel(bus, year, month, half, amount):
    if half == "01-31":
        st.caption("🔒 Unlock karne ke liye 1-15 ya 16-31 chuno.")
        return
    key = _div_key(year, month, half)
    if not _is_old(key):
        st.info("🔓 Ye bill open hai.")
    elif key in _unlocked(bus):
        st.warning("🔓 Purana bill unlocked hai. Changes ke baad wapas lock karo.")
        if st.button("🔒 Lock again", key=f"relock_{bus}_{key}"):
            supabase.table("bill_unlocks").delete().eq("bus_number", bus).eq("period_key", key).execute()
            st.rerun()
    else:
        st.success("🔒 Bill locked hai.")
        if confirm_button("Unlock bill", key=f"unlock_{bus}_{key}"):
            supabase.table("bill_unlocks").upsert(
                {"bus_number": bus, "period_key": key}, on_conflict="bus_number,period_key").execute()
            st.rerun()
