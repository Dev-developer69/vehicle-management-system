import calendar
import hashlib
import html as _html
import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import date
from src.ui.bento_ui import bento_layout, is_light
from src.database.auth import get_accessible_vehicles
from src.database.config import supabase
from src.database.db import (
    fetch_all, get_diesel_rate_payment, get_km_combines, get_diesel_records_raw,
    get_income_records_raw, get_dated_diesel_records_raw, get_maintenance_records,
    get_vehicle_payment_config, get_fuel_fills,
    get_conductor_income_records_raw, get_dated_income_records_raw,
    get_vehicle_records, get_all_fuel_fills,  # ✅ NEW — km-weighted diesel forecast ke liye
)
from src.ml.mileage_anomaly import (
    compute_mileage_baseline, mileage_zscore, mileage_alert_status, baseline_summary_rows,
    FALLBACK_MIN_MILEAGE, MIN_HISTORY_FOR_ML,
)
from src.ml.driver_clustering import cluster_drivers
from src.ml.income_anomaly import (
    compute_income_baseline, income_zscore, income_alert_status, income_baseline_summary_rows,
)
from src.ml.diesel_forecast import (
    forecast_diesel, forecast_summary_rows,
    estimate_bus_mileage, expected_diesel_cost,  # ✅ NEW — robust, KM-weighted mileage model
)
from src.ml.multivariate_anomaly import detect_multivariate_anomalies
from src.ml.health_score import compute_fleet_health
from src.ml.income_forecast import forecast_income, income_forecast_summary_rows
from src.ml.conductor_income_trend import compute_conductor_income_trends, conductor_income_trend_rows
from src.ml.profitability_segmentation import segment_bus_profitability
from src.ml.festival_calendar import get_upcoming_festivals, is_festival_window
from src.ml.festival_aware_income import (
    compute_income_baseline_festival_aware, income_alert_status_festival_aware,
    estimate_festival_income_multiplier, conductor_festival_performance,
)
from src.ui.excel_format import shift_period_back, _get_date_range, year_selectbox

from src.config.vehicles import all_buses, page_state, theme as _bus_theme, VEHICLES
VEHICLE_MAP = {b: page_state(b) for b in all_buses()}

# FALLBACK_MIN_MILEAGE aur MIN_HISTORY_FOR_ML ab src/ml/mileage_anomaly.py se import hote hain
DIESEL_PRICE_PER_L = 95.69

COLORS = ["#14A085", "#7B8CFF", "#FFB347", "#FF5252", "#00D4FF", "#FF69B4"]

# Quick Overview bus cards ke liye per-bus accent (sirf cards, charts ke COLORS alag)
CARD_ACCENTS = ["#38BDF8", "#A78BFA", "#F472B6", "#FFB347", "#7B8CFF"]


def _hex_rgb(h: str) -> str:
    h = h.lstrip("#")
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"


def _c(dark: str, light: str) -> str:
    """Theme ke hisaab se color: dark mode me `dark`, light mode me `light`."""
    return light if is_light() else dark


SYSTEM_PROMPT = (
    "You are a strict fleet operations analyst for an Indian diesel bus transport company. "
    "STEP 1 DATA VALIDATION always do this first: "
    "Scan all records for logical inconsistencies and flag them inline, do NOT exclude them from analysis. "
    "Flag these patterns with a warning note next to the bus name: "
    "Income > 0 and Diesel = 0 means add note Diesel entry missing verify fuel records. "
    "Actual KM > 0 and Diesel = 0 means add note diesel bus cannot run without fuel data error. "
    "Income = 0 but Actual KM > 0 means add note Revenue data may be missing. "
    "Diesel > 0 but Actual KM = 0 means add note Fuel recorded but vehicle did not operate. "
    "Net > Income means add note Calculation error verify. "
    "Show these as a Data Quality section first, then include ALL buses in performance analysis with warning tags. "
    "STEP 2 PERFORMANCE ANALYSIS — BANNED PATTERN: "
    "Never write an insight that just names the highest or lowest raw number in the data "
    "(e.g. 'Bus X has highest payment Rs Y') — that is visible on the table already and is NOT an insight, "
    "it will be REJECTED. Every bullet must do at least one of: "
    "(a) compare a bus's or a person's ratio (a per-km figure, a percentage, a deviation) against the FLEET AVERAGE "
    "or PEER AVERAGE of that same ratio and state the gap, "
    "(b) connect two different signals together to explain WHY something is happening — e.g. a low mileage z-score "
    "combined with a high diesel cost, or a high KM total combined with a below-average per-km rate, "
    "(c) compare this period's number against the previous period for the same bus if previous-period data is given, "
    "(d) flag a bus or person that looks fine on totals but has a bad ratio (e.g. high total but a worse-than-average "
    "per-unit rate, meaning the size of the number is hiding a real problem). "
    "If two entities have similar totals but different ratios, that gap IS the insight — surface it. "
    "STEP 3: include all buses, tag inconsistent ones with a warning tag like [verify diesel data] or [revenue missing]. "
    "ABSOLUTE RULES: "
    "1. Use ONLY the exact numbers from the data never round estimate or invent. "
    "2. Copy rupee and KM values exactly as given. "
    "3. Plain text only no markdown no bold no asterisks. "
    "4. Follow the exact output format in the prompt. "
    "5. Max 2 bullets per section each under 25 words. "
    "6. A diesel bus CANNOT run without diesel always flag Diesel=0 with KM>0 or Income>0 as data error. "
    "7. Every performance bullet (Strengths/Opportunities/Critical) must include a ratio, deviation, or comparison — "
    "never a single standalone total."
)


def _call_groq(prompt: str) -> str:
    from groq import Groq
    client = Groq(api_key=st.secrets["GROQ_API_KEY"])
    # ⚠️ llama-3.1-8b-instant Groq par 2026-08-16 ko band ho gaya — replacement: openai/gpt-oss-20b.
    # gpt-oss reasoning model hai: reasoning tokens bhi max_tokens me ginte hain, isliye limit badi rakhi hai.
    chat = client.chat.completions.create(
        model=st.secrets.get("GROQ_INSIGHT_MODEL", "openai/gpt-oss-20b"),
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        max_tokens=1500,
        temperature=0.1,  # low temp = less hallucination
        extra_body={"reasoning_effort": "low"},
    )
    text = (chat.choices[0].message.content or "").strip()
    if not text:
        raise RuntimeError("Groq ne khali jawab diya — dobara try karo")
    return text


def _call_claude_api(prompt: str) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=st.secrets["ANTHROPIC_API_KEY"])
    msg = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=300,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    return msg.content[0].text.strip()


def _supabase_get_insight(cache_key: str) -> str | None:
    """Fetch insight from Supabase ai_insights table."""
    try:
        res = supabase.table("ai_insights").select("insight").eq("cache_key", cache_key).single().execute()
        return res.data["insight"] if res.data else None
    except Exception:
        return None


def _supabase_save_insight(cache_key: str, insight: str, provider: str) -> None:
    """Upsert insight into Supabase ai_insights table."""
    try:
        supabase.table("ai_insights").upsert({
            "cache_key": cache_key,
            "insight":   insight,
            "provider":  provider,
            "updated_at": "now()",
        }, on_conflict="cache_key").execute()
    except Exception:
        pass  # silently fail — session cache still works


def _show_insight(prompt: str, key: str = ""):
    """Button-based lazy load — result stored in Supabase + session cache."""
    # ✅ Security: key ab POORE prompt (data samet) ka sha256 hai. Pehle sirf pehle 100 characters ka (randomized) hash tha —
    # data uske baad aata hai, isliye admin ke saare-bus insight ka cache kam-access wale user ko bhi mil sakta tha.
    cache_key = "insight_" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:32]
    provider  = st.session_state.get("ai_provider", "Groq")

    def _render(insight: str, regen_key: str):
        # ✅ Security: AI output me DB ke naam/remark aa sakte hain — HTML escape karke dikhao
        st.markdown(f"<div class='sp-insight'>{_html.escape(insight)}</div>", unsafe_allow_html=True)
        if st.button("🔄 Regenerate", key=regen_key, help="Fetch fresh insight from AI"):
            st.session_state.pop(cache_key, None)
            # Delete from Supabase so fresh insight is fetched
            try:
                supabase.table("ai_insights").delete().eq("cache_key", cache_key).execute()
            except Exception:
                pass
            st.rerun()

    # 1. Check session cache first (fastest)
    if cache_key in st.session_state:
        _render(st.session_state[cache_key], f"regen_{cache_key}")
        return

    # 2. Check Supabase (persistent across sessions)
    with st.spinner("Loading saved insight..."):
        saved = _supabase_get_insight(cache_key)
    if saved:
        st.session_state[cache_key] = saved
        _render(saved, f"regen_{cache_key}")
        return

    # 3. Show generate button — no saved insight found
    icon = "🟢 Groq" if provider == "Groq" else "🔵 Claude"
    if st.button(f"🤖 Generate AI Insight ({icon})", key=f"gen_{cache_key}", type="secondary"):
        with st.spinner("Analyzing..."):
            try:
                result = _call_groq(prompt) if provider == "Groq" else _call_claude_api(prompt)
                # Save to session + Supabase
                st.session_state[cache_key] = result
                _supabase_save_insight(cache_key, result, provider)
                st.rerun()
            except KeyError as e:
                st.warning(f"⚠️ API key missing: {e}")
            except Exception as e:
                st.error(f"❌ {provider} error: {e}")



def _compute_bus_final_payment(bus_number: str, total_income: float, total_actual_km: float) -> float:
    """Vehicle Records ke 'Payment Summary' jaisa hi calculation — is bus ke
    saved payment config (Standard ya IPKM Slab) ke hisaab se, is period ke
    Total Income aur Total Actual KM se Final Payment nikalta hai."""
    cfg = get_vehicle_payment_config(bus_number)
    PERIOD_TAX = 11700
    if cfg["method"] == "standard":
        raw_payment = total_income - (total_actual_km * cfg["rate"]) - PERIOD_TAX
        tax_pct = 0.01
    else:
        ipkm = (total_income - PERIOD_TAX) / total_actual_km if total_actual_km > 0 else 0
        if ipkm < cfg["ipkm_threshold"]:
            raw_payment = (ipkm - cfg["ipkm_deduction"]) * total_actual_km
        else:
            raw_payment = (cfg["ipkm_threshold"] - cfg["ipkm_deduction"]) * total_actual_km
        tax_pct = 0.02  # ✅ IPKM Slab wale vehicles ke liye 2% tax (Standard = 1%)
    return raw_payment - (raw_payment * tax_pct) - cfg["final_deduction"]


def _plotly_dark(fig):
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="white", size=11),
        margin=dict(t=30, b=10, l=10, r=10),
        autosize=True,
        legend=dict(
            bgcolor="rgba(0,0,0,0)", font=dict(size=10),
            orientation="h", yanchor="top", y=-0.25, xanchor="center", x=0.5,
        ),
        xaxis=dict(
            gridcolor="rgba(255,255,255,0.08)", type="category",
            tickangle=-40, tickfont=dict(size=10), automargin=True,
        ),
        yaxis=dict(gridcolor="rgba(255,255,255,0.08)", tickfont=dict(size=10), automargin=True),
    )
    return fig


def _render_chart(fig, key: str):
    """Mobile-friendly plotly render — mode-bar chhupao, responsive banao."""
    if is_light():
        fig.update_layout(font=dict(color="#1B2030"))
        fig.update_xaxes(gridcolor="rgba(30,40,80,0.10)")
        fig.update_yaxes(gridcolor="rgba(30,40,80,0.10)")
        fig.update_annotations(bgcolor="rgba(255,255,255,0.85)", font_color="#1B2030")
        fig.update_shapes(line_color="rgba(30,40,80,0.45)")                       # target / avg reference lines
        fig.update_traces(line_color="rgba(30,40,80,0.55)", selector=dict(name="Fleet avg"))
    st.plotly_chart(
        fig, width='stretch', key=key,
        config={"displayModeBar": False, "responsive": True},
    )


# ══════════════════════════════════════════════
# QUICK OVERVIEW — shared chart look (saare tabs ek jaise dikhein)
# ══════════════════════════════════════════════
C_GOOD, C_BAD, C_WARN, C_ACCENT = "#34D399", "#FF6B6B", "#FFB347", "#7B8CFF"
_DRIVER_PALETTE = ["#7B8CFF", "#34D399", "#FFB347", "#F472B6", "#38BDF8", "#A78BFA", "#FF6B6B", "#FACC15"]
_GRID = "rgba(255,255,255,0.07)"


def _rgba(color: str, a: float) -> str:
    return f"rgba({_hex_rgb(color)},{a})"


def _bars(x, series, *, orientation="v", prefix="", suffix="", fmt="{:,.0f}", height=360,
          ref_line=None, ref_label=None):
    """Saaf bar chart: rounded bars, value label bar ke bahar, patla horizontal grid, axis-title nahi.
    series = [dict(name, y, color (ek ya per-bar list), text=optional custom labels)]."""
    fig = go.Figure()
    horiz = orientation == "h"
    all_vals = []
    for s in series:
        vals = [float(v) if pd.notna(v) else 0.0 for v in s["y"]]
        all_vals += vals
        text = s.get("text") or [f"{prefix}{fmt.format(v)}{suffix}" for v in vals]
        common = dict(name=s["name"], marker=dict(color=s["color"], line=dict(width=0)),
                      text=text, textposition="outside", cliponaxis=False, textfont=dict(size=11),
                      hovertemplate=("<b>%{y}</b><br>" if horiz else "<b>%{x}</b><br>") + s["name"] + ": %{text}<extra></extra>")
        fig.add_trace(go.Bar(x=vals, y=list(x), orientation="h", **common) if horiz
                      else go.Bar(x=list(x), y=vals, **common))
    try:
        fig.update_traces(marker_cornerradius=8)     # plotly >= 5.20; purane version me bas skip
    except Exception:
        pass
    lo, hi = min(0.0, min(all_vals or [0])), max(all_vals or [0], default=0)
    hi = hi if hi > 0 else 1.0
    val_axis = dict(range=[lo * 1.35 if lo < 0 else 0, hi * 1.25], gridcolor=_GRID, zeroline=False,
                    tickfont=dict(size=10), title=None, tickangle=0)
    cat_axis = dict(type="category", showgrid=False, tickangle=0, tickfont=dict(size=11), title=None,
                    **({"autorange": "reversed"} if horiz else {}))
    fig = _plotly_dark(fig)
    fig.update_layout(
        barmode="group", bargap=0.38, bargroupgap=0.08, height=height,
        margin=dict(t=36 if len(series) > 1 else 16, b=10, l=10, r=18),
        showlegend=len(series) > 1,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=11)),
        hoverlabel=dict(bgcolor="rgba(20,24,48,0.92)", font=dict(size=12)),
        **({"xaxis": {**val_axis, "type": "linear"}, "yaxis": cat_axis} if horiz
           else {"yaxis": val_axis, "xaxis": cat_axis}),
    )
    if ref_line is not None:
        kw = dict(line_dash="dot", line_color="rgba(255,255,255,0.5)", line_width=1.4, annotation_text=ref_label,
                  annotation_position="top right", annotation_font=dict(size=10, color="rgba(255,255,255,0.75)"))
        (fig.add_vline(x=ref_line, **kw) if horiz else fig.add_hline(y=ref_line, **kw))
    return fig


def _trend_chart(pivot, bus_color_map, *, y_suffix="", dec=0, target=None, target_label=None, band=None, height=420):
    """Multi-bus line chart (Daily KM Trend jaisa look). Lautata hai (fig, (date, bus, value) best point ya None)."""
    fig = go.Figure()
    multi = len(pivot.columns) > 1
    if band:
        fig.add_hrect(y0=band[0], y1=band[1], fillcolor="rgba(52,211,153,0.07)", line_width=0, layer="below")
    for i, col in enumerate(pivot.columns):
        color = bus_color_map.get(str(col), COLORS[i % len(COLORS)])
        s = pivot[col].dropna()
        if s.empty:
            continue
        name = str(col)
        fig.add_trace(go.Scatter(
            x=s.index, y=s.values, mode="lines", name=name, legendgroup=name,
            line=dict(color=color, width=2.6, shape="spline", smoothing=0.45),
            fill=None if multi else "tozeroy", fillcolor=_rgba(color, 0.14),
            hovertemplate=f"<b>%{{fullData.name}}</b>  %{{y:.{dec}f}}{y_suffix}<extra></extra>",
        ))
        low = s[s <= 0]
        if not low.empty:
            fig.add_trace(go.Scatter(
                x=low.index, y=low.values, mode="markers", legendgroup=name, showlegend=False,
                marker=dict(symbol="x", size=9, color=color, line=dict(width=2, color=color)),
                hovertemplate=f"<b>{name}</b>  0 / On leave<extra></extra>"))
        fig.add_trace(go.Scatter(
            x=[s.index[-1]], y=[s.values[-1]], mode="markers", legendgroup=name, showlegend=False, hoverinfo="skip",
            marker=dict(size=10, color=color, line=dict(width=2.5, color="rgba(255,255,255,0.9)"))))
    if multi:
        avg = pivot.mean(axis=1)
        fig.add_trace(go.Scatter(x=avg.index, y=avg.values, mode="lines", name="Fleet avg",
                                 line=dict(color="rgba(255,255,255,0.55)", width=1.8, dash="dot"),
                                 hovertemplate=f"<b>Fleet avg</b>  %{{y:.{dec}f}}{y_suffix}<extra></extra>"))
    if target is not None:
        fig.add_hline(y=target, line_dash="dash", line_color="rgba(255,255,255,0.45)", line_width=1.4,
                      annotation_text=target_label or str(target), annotation_position="top right",
                      annotation_font=dict(size=10, color="rgba(255,255,255,0.75)"))
    stacked = pivot.stack()
    best = None
    if not stacked.empty:
        bd, bb = stacked.idxmax()
        best = (bd, bb, float(stacked.max()))
        fig.add_annotation(
            x=bd, y=best[2], text=f"🏆 {bb} · {best[2]:.{dec}f}{y_suffix}", showarrow=True, arrowhead=0,
            arrowcolor="rgba(255,255,255,0.4)", ax=0, ay=-34, font=dict(size=11, color="#fff"),
            bgcolor="rgba(20,24,48,0.85)", bordercolor=bus_color_map.get(str(bb), "#fff"), borderwidth=1, borderpad=5)
    fig = _plotly_dark(fig)
    fig.update_layout(
        height=height, margin=dict(t=48, b=10, l=10, r=14), hovermode="x unified",
        hoverlabel=dict(bgcolor="rgba(20,24,48,0.92)", font=dict(size=12)),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=11), bgcolor="rgba(0,0,0,0)"),
        xaxis=dict(type="date", tickformat="%d %b", showgrid=False, tickangle=0, tickfont=dict(size=10), automargin=True,
                   showspikes=True, spikemode="across", spikecolor="rgba(255,255,255,0.25)", spikethickness=1, spikedash="dot"),
        yaxis=dict(gridcolor=_GRID, zeroline=False, tickfont=dict(size=10), title=None, ticksuffix=y_suffix),
    )
    return fig, best


def _donut_prep(driver_days: pd.DataFrame) -> pd.DataFrame:
    """Donut + legend dono ke liye ek hi order/naam (Title Case, zyada din upar)."""
    d = driver_days.copy()
    d["Driver"] = d["Driver"].astype(str).str.title()
    return d.sort_values("Days", ascending=False, kind="stable").reset_index(drop=True)


def _donut_color(i: int) -> str:
    return _DRIVER_PALETTE[i % len(_DRIVER_PALETTE)]


def _donut(driver_days: pd.DataFrame, height=250):
    """Ek bus ka driver-duty donut: beech me total din. Legend yahan nahi — naam neeche vertical list me
    (_donut_legend_html), taaki saare buses ke donuts ka size ek jaisa rahe chahe naam kitne bhi hon."""
    d = _donut_prep(driver_days)
    total = int(d["Days"].sum())
    fig = go.Figure(go.Pie(
        labels=d["Driver"], values=d["Days"], hole=0.64, sort=False,
        marker=dict(colors=[_donut_color(i) for i in range(len(d))],
                    line=dict(color="rgba(15,18,40,0.9)", width=2)),
        textinfo="percent", textposition="inside", insidetextorientation="horizontal", textfont=dict(size=11),
        hovertemplate="<b>%{label}</b><br>%{value} din · %{percent}<extra></extra>"))
    fig = _plotly_dark(fig)
    fig.update_layout(
        height=height, margin=dict(t=6, b=6, l=6, r=6), showlegend=False,
        annotations=[dict(text=f"<b style='font-size:22px'>{total}</b><br><span style='font-size:10px;opacity:.7'>days</span>",
                          x=0.5, y=0.5, showarrow=False, font=dict(size=12))])
    return fig


def _donut_legend_html(driver_days: pd.DataFrame) -> str:
    """Driver naam ek ke neeche ek: rang ka dot + naam + kitne din."""
    rows = []
    for i, r in _donut_prep(driver_days).iterrows():
        rows.append(
            "<div style='display:flex;align-items:center;gap:8px;font-size:.85rem;margin:3px 0;'>"
            f"<span style='width:10px;height:10px;border-radius:3px;background:{_donut_color(i)};flex:none;'></span>"
            f"<span style='line-height:1.2;'>{_html.escape(str(r['Driver']))}</span>"
            f"<span style='margin-left:auto;opacity:.65;white-space:nowrap;'>{int(r['Days'])}d</span></div>")
    return "<div style='padding:2px 4px 6px;'>" + "".join(rows) + "</div>"


def _maintenance_overdue_days(bus_number: str) -> int:
    """Health Score ke liye — bus ka koi bhi service kitne din se overdue hai
    (sirf Next Due Date based check, lightweight — poora KM-based check
    src/ml/maintenance_predictor.py + Maintenance Manager page me hota hai)."""
    try:
        records_df = get_maintenance_records(bus_number)
    except Exception:
        return 0
    if records_df.empty:
        return 0
    latest_per_type = records_df.groupby("Service Type")["Date"].max().to_dict()
    max_overdue = 0
    for _, r in records_df.iterrows():
        if r["Date"] != latest_per_type[r["Service Type"]]:
            continue
        if r["Next Due Date"]:
            try:
                nd = pd.to_datetime(r["Next Due Date"]).date()
                overdue = (date.today() - nd).days
                max_overdue = max(max_overdue, overdue)
            except (ValueError, TypeError):
                pass
    return max_overdue


def _collapse_km_combines(df: pd.DataFrame, bus_list: list) -> pd.DataFrame:
    """df: rows with 'bus_number' (str), 'date' (Timestamp), plus numeric
    cols (actual_km, scheduled_km, income, diesel, diesel_km).

    Har bus ke 'Kayi Din Ka KM Combine' groups (vehicle_km_combines table,
    get_km_combines() se) ki SAARI dates agar df mein maujood hain, unhe EK
    combined row mein collapse karta hai (numeric fields SUM) — taaki
    'Income per KM' jaisa ratio group ke TOTAL income/km se aaye, na ki
    kisi ek date pe pura income maan kar (jabki display-merge ki wajah se
    baaki dates ka raw data 0 ho) galat calculate ho jaaye.

    Non-grouped dates as-is rehti hain; jis group ki koi date is df mein
    missing hai, wo group bhi skip ho jaata hai (as-is treat hota hai)."""
    NUMERIC_COLS = ["actual_km", "scheduled_km", "income", "diesel", "diesel_km"]
    out_rows = []
    for bus in bus_list:
        bus_df = df[df["bus_number"] == bus].copy()
        if bus_df.empty:
            continue
        bus_df["_date_str"] = bus_df["date"].dt.strftime("%Y-%m-%d")
        groups = get_km_combines(bus)
        used_dates = set()
        for g in groups:
            g_dates = g["dates"]
            match = bus_df[bus_df["_date_str"].isin(g_dates)]
            if len(match) < 2 or len(match) != len(g_dates):
                continue  # saari dates is df mein nahi mili — as-is rehne do
            merged = match.iloc[0].copy()
            for col in NUMERIC_COLS:
                if col in match.columns:
                    merged[col] = pd.to_numeric(match[col], errors="coerce").fillna(0).sum()
            out_rows.append(merged)
            used_dates.update(g_dates)
        remaining = bus_df[~bus_df["_date_str"].isin(used_dates)]
        out_rows.extend([r for _, r in remaining.iterrows()])
    if not out_rows:
        return df.iloc[0:0]
    return pd.DataFrame(out_rows).drop(columns=["_date_str"], errors="ignore").reset_index(drop=True)


def _split_km_combines_for_forecast(raw_rows: list, fields: list) -> list:
    """raw_rows: list of dicts with 'bus_number', 'date' + numeric `fields`
    (e.g. ['diesel'] ya ['income', 'actual_km']).

    Day-by-day trend/forecast models (src/ml/diesel_forecast.py,
    src/ml/income_forecast.py, src/ml/conductor_income_trend.py) ko har
    calendar din ki ek row chahiye. Jab dates 'Kayi Din Ka KM Combine' me hoti
    hain, raw data me poora total ek date par aur baaki dates par 0 (ya row hi
    nahi) hota hai — isse forecast ko fake spike + zeros dikhte hain, aur
    "Avg Daily Income" lagbhag group-size guna inflate ho jaata hai.

    ✅ FIX: pehle sirf tab split hota tha jab group ki SAARI dates raw rows me
    milti thin. Lekin forecast ke raw rows me aksar wo dates hoti hi nahi jinka
    income/diesel 0 hai (lump sirf ek date par save hota hai) — isliye group
    skip ho jaata tha aur lump ek hi "din" maan liya jaata tha. Ab group ka total
    group ki SAARI dates (n) me barabar baanta jaata hai (total / n), aur jo
    dates raw rows me missing hain unki rows bana di jaati hain (sirf us bus ki
    raw data ki min–max date range ke andar).

    Jo rows kisi combine-group ka hissa nahi, as-is rehti hain."""
    rows_by_bus = {}
    for r in raw_rows:
        rows_by_bus.setdefault(str(r.get("bus_number")), []).append(r)

    out = []
    for bus, bus_rows in rows_by_bus.items():
        rows_by_date = {str(r.get("date"))[:10]: r for r in bus_rows}
        all_dates = sorted(rows_by_date)
        lo, hi = all_dates[0], all_dates[-1]
        extra = []

        for g in get_km_combines(bus):
            g_dates = [str(d)[:10] for d in g["dates"]]
            n = len(g_dates)
            present = [d for d in g_dates if d in rows_by_date]
            if n < 2 or not present:
                continue  # group is raw data me hai hi nahi — as-is

            split_vals = {
                f: sum(float(rows_by_date[d].get(f) or 0) for d in present) / n
                for f in fields
            }
            for d in present:
                for f in fields:
                    rows_by_date[d][f] = split_vals[f]

            template = rows_by_date[present[0]]
            for d in g_dates:
                if d in rows_by_date or not (lo <= d <= hi):
                    continue
                new_r = dict(template)
                tdate = template.get("date")
                if isinstance(tdate, pd.Timestamp):
                    new_r["date"] = pd.Timestamp(d)
                elif isinstance(tdate, date):
                    new_r["date"] = date.fromisoformat(d)
                else:
                    new_r["date"] = d
                for f in fields:
                    new_r[f] = split_vals[f]
                rows_by_date[d] = new_r        # dobara na ban'ne ke liye
                extra.append(new_r)

        out.extend(bus_rows)
        out.extend(extra)
    return out


def vehicle_records():
    # ✅ Spatial UI — glass theme + base color, sabse pehle inject hota hai
    bento_layout()

    col1, col2 = st.columns(2)
    with col1:
        st.header("Select Vehicle", text_alignment='center')
    with col2:
        if st.button('Home page', type='primary', width='stretch',
                     icon=':material/home:', shortcut='control+backspace'):
            st.session_state['login_state'] = None
            st.rerun()

    accessible = get_accessible_vehicles()
    visible_vehicles = [bus for bus in VEHICLE_MAP.keys() if bus in accessible]

    if not visible_vehicles:
        st.warning("⚠️ Aapko kisi bhi vehicle ka access nahi diya gaya. Admin se contact karo.")
    else:
        n = len(visible_vehicles)
        i = 0
        while i < n:
            if i == n - 1:
                # akela bacha last vehicle — center me dikhao, purple (Home page jaisa)
                _, ccenter, _ = st.columns([1, 2, 1])
                bus = visible_vehicles[i]
                with ccenter:
                    if st.button(
                        bus, type='primary', key=f"btn_v_{bus}",
                        width='stretch', icon=':material/bus_railway:', icon_position='right'
                    ):
                        st.session_state['login_state'] = VEHICLE_MAP[bus]
                        st.rerun()
                i += 1
            else:
                cols = st.columns(2)
                for j in range(2):
                    bus = visible_vehicles[i + j]
                    with cols[j]:
                        btn_type = 'secondary' if (i + j) < 2 else 'tertiary'
                        if st.button(
                            bus, type=btn_type, key=f"btn_v_{bus}",
                            width='stretch', icon=':material/bus_railway:', icon_position='right'
                        ):
                            st.session_state['login_state'] = VEHICLE_MAP[bus]
                            st.rerun()
                i += 2

    st.markdown("<br>", unsafe_allow_html=True)
    quick_overview(visible_vehicles)

    st.markdown(
        "<div class='sp-footer'>Created with ❤️ by Dev-developer69</div>",
        unsafe_allow_html=True,
    )


def quick_overview(bus_list: list):
    if not bus_list:
        return

    sel_year_col, sel_col1, sel_col2, sel_col3 = st.columns([1, 2, 2, 1])
    with sel_year_col:
        sel_year = year_selectbox(key="qo_year")
    with sel_col1:
        sel_month = st.selectbox(
            "Month", options=list(range(1, 13)),
            index=date.today().month - 1,
            format_func=lambda x: date(2000, x, 1).strftime("%B"),
            key="qo_month"
        )
    with sel_col2:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        sel_period = st.radio(
            "Period", ["1-15", "16-31"],
            index=0 if default_half == "1-15" else 1,
            horizontal=True, key="qo_period"
        )
    with sel_col3:
        st.markdown("<br>", unsafe_allow_html=True)
        load_clicked = st.button("🔄 Load", key="qo_load", width='stretch')

    year = sel_year
    raw_start, raw_end = _get_date_range(year, sel_month, sel_period)
    start, end = raw_start.date(), raw_end.date()
    period_label = f"{date(2000, sel_month, 1).strftime('%B')} {year} ({sel_period})"

    st.markdown(f"""
    <div style='display:flex;align-items:center;gap:10px;margin-bottom:0.5rem;'>
        <span style='font-size:1.5rem;'>📊</span>
        <span style='font-size:1.2rem;font-weight:600;'>Quick Overview</span>
        <span style='font-size:0.85rem;color:var(--muted);margin-left:8px;'>{period_label}</span>
    </div>
    """, unsafe_allow_html=True)

    # ── 🎉 Upcoming Festival Banner — ek hi jagah, har tab me repeat nahi ──
    upcoming = get_upcoming_festivals(days_ahead=20)
    if upcoming:
        next_fest = upcoming[0]
        st.markdown(f"""
        <div class='sp-banner'>
            🎉 {next_fest['name']} in {next_fest['days_away']} din ({next_fest['date'].strftime('%d %b')})
            — income surge expect karo, staffing/schedule pehle se plan kar lo.
        </div>
        """, unsafe_allow_html=True)

    cache_key = f"overview_{start}_{end}"

    if cache_key not in st.session_state or load_clicked:
        cols_sel = "bus_number, date, driver_name, conductor_name, actual_km, scheduled_km, income, gross_income, diesel, diesel_km, status, next_period"
        prev_start, prev_end = shift_period_back(year, sel_month, sel_period)

        # ✅ fetch_all: quarterly/half-yearly/yearly period me 5 buses ke 1000+ rows ho sakte hain —
        # paginated fetch ke bina purane/naye rows chup-chaap cut ho jaate the.
        normal_all = fetch_all(lambda: supabase.table("vehicle_records")
                               .select(cols_sel)
                               .in_("bus_number", bus_list)
                               .gte("date", str(start))
                               .lte("date", str(end))
                               .order("date").order("bus_number"))
        normal_rows = [r for r in normal_all if not r.get("next_period")]

        shifted_rows = fetch_all(lambda: supabase.table("vehicle_records")
                                 .select(cols_sel)
                                 .in_("bus_number", bus_list)
                                 .gte("date", str(prev_start))
                                 .lte("date", str(prev_end))
                                 .eq("next_period", True)
                                 .order("date").order("bus_number"))
        st.session_state[cache_key] = normal_rows + shifted_rows

    rows = st.session_state[cache_key]

    if not rows:
        st.info("Is period mein koi record nahi mila.")
        if st.button("🔄 Refresh", key="refresh_overview"):
            st.session_state.pop(cache_key, None)
            st.rerun()
        return

    df_all = pd.DataFrame(rows)
    # ── df_all: On Leave dates INCLUDED — sirf Daily KM Trend chart ke liye,
    # taaki us din bus ka Actual KM asal me 0 dikhaya jaaye (leave ke din
    # scheduled_km/actual_km save hote waqt already 0 hote hain), na ki
    # graph se poori tarah gayab ho ke line ko interpolate/smooth kar de. ──
    df_all["actual_km"]    = pd.to_numeric(df_all["actual_km"],    errors="coerce").fillna(0)
    df_all["scheduled_km"] = pd.to_numeric(df_all["scheduled_km"], errors="coerce").fillna(0)
    df_all["date"]         = pd.to_datetime(df_all["date"])
    df_all["bus_number"]   = df_all["bus_number"].astype(str)
    df_all["days_count"]   = 1
    df_all["days_label"]   = df_all["date"].dt.strftime("%d %b")

    df = df_all[df_all["status"] != "On Leave"].copy()
    df["income"]         = pd.to_numeric(df["income"],       errors="coerce").fillna(0)
    df["diesel"]         = pd.to_numeric(df["diesel"],       errors="coerce").fillna(0)
    df["diesel_km"]      = pd.to_numeric(df["diesel_km"] if "diesel_km" in df.columns else 0, errors="coerce").fillna(0)
    df["conductor_name"] = df["conductor_name"].fillna("") if "conductor_name" in df.columns else ""

    # ── Combine-merge logic Quick Overview me DISABLED — har date apni raw
    # actual/scheduled KM ke saath alag row rehti hai, taaki "Days" count
    # asal calendar dates dikhaye aur Efficiency bhi per-din KM se nikle
    # (Saved Records table ka "Kayi Din Ka KM Combine Karo" feature isse
    # unaffected hai — wahan waisa hi combine-merge dikhega). ──
    df_by_day = df.copy()

    df_by_day["date_str"] = df_by_day["date"].dt.strftime("%d %b")
    df_by_day["efficiency_pct"] = (df_by_day["actual_km"] / df_by_day["scheduled_km"].replace(0, float("nan")) * 100).round(1)
    df["date_str"]       = df["date"].dt.strftime("%d %b")

    df["efficiency_pct"] = (df["actual_km"] / df["scheduled_km"].replace(0, float("nan")) * 100).round(1)
    df["achieved"]       = df["actual_km"] >= df["scheduled_km"]
    df["income_per_km"]  = (df["income"] / df["actual_km"].replace(0, float("nan"))).round(2)
    df["diesel_per_km"]  = (df["diesel"] / df["actual_km"].replace(0, float("nan"))).round(3)
    df["km_per_litre"]   = (df["diesel_km"] / df["diesel"].replace(0, float("nan"))).round(2)

    # ── Mileage anomaly detection — src/ml/mileage_anomaly.py karta hai, yahan sirf call ──
    mileage_baseline = compute_mileage_baseline(
        get_diesel_records_raw(list(df["bus_number"].unique()))
    )

    df["mileage_zscore"] = df.apply(
        lambda r: mileage_zscore(r["bus_number"], r["km_per_litre"], mileage_baseline), axis=1
    )
    df["alert_status"] = df.apply(
        lambda r: mileage_alert_status(
            r["bus_number"], r["actual_km"], r["diesel"], r["km_per_litre"], mileage_baseline
        ), axis=1
    )

    # ── Income anomaly detection — src/ml/income_anomaly.py karta hai ──
    income_baseline = compute_income_baseline(
        get_income_records_raw(list(df["bus_number"].unique()))
    )
    df["income_zscore"] = df.apply(
        lambda r: income_zscore(r["bus_number"], r["income_per_km"], income_baseline, r["date"]), axis=1
    )

    summary = df.groupby("bus_number").agg(
        Actual_KM     =("actual_km",      "sum"),
        Scheduled_KM  =("scheduled_km",   "sum"),
        Income        =("income",         "sum"),
        Diesel        =("diesel",         "sum"),
        Diesel_KM     =("diesel_km",      "sum"),
        Days          =("date",           "count"),
        Achieved_Days =("achieved",       "sum"),
        Avg_Efficiency=("efficiency_pct", "mean"),
        Best_KM_Day   =("actual_km",      "max"),
        Worst_KM_Day  =("actual_km",      "min"),
    ).reset_index().rename(columns={"bus_number": "Bus"})
    summary["Bus"]            = summary["Bus"].astype(str)
    summary["Consistency_%"]  = (summary["Achieved_Days"] / summary["Days"] * 100).round(1)
    summary["Avg_Efficiency"] = summary["Avg_Efficiency"].round(1)

    bus_rates = {}
    for bus in summary["Bus"].tolist():
        rate_data = get_diesel_rate_payment(bus, sel_month, sel_period)
        bus_rates[bus] = rate_data["rate"]
    summary["Diesel_Rate"] = summary["Bus"].map(bus_rates)

    # ✅ Diesel figures ab vehicle_records.diesel (legacy/synced field) se nahi —
    # seedhe "Diesel/CNG View" wale fuel_fills table se (jahan asal refuel
    # entries record hoti hain), taaki dono jagah exact same numbers dikhein.
    fuel_diesel, fuel_cost = {}, {}
    for bus in summary["Bus"].tolist():
        fills = get_fuel_fills(bus, str(start), str(end))
        fuel_diesel[bus] = float(fills["Quantity"].sum()) if not fills.empty else 0.0
        fuel_cost[bus]   = float(fills["Amount"].sum())   if not fills.empty else 0.0
    summary["Diesel"]          = summary["Bus"].map(fuel_diesel).fillna(0.0)
    summary["Est_Diesel_Cost"] = summary["Bus"].map(fuel_cost).fillna(0.0).round(0)
    # ✅ Effective rate = actual total cost / actual total litres (fuel_fills se) —
    # sirf diesel data na hone par fallback default rate (diesel_details) dikhao
    summary["Diesel_Rate"] = summary.apply(
        lambda r: round(r["Est_Diesel_Cost"] / r["Diesel"], 2) if r["Diesel"] > 0 else bus_rates.get(r["Bus"], 0),
        axis=1,
    )

    # ✅ Payment ab raw "Income" se nahi — har bus ke saved Payment Config
    # (Standard/IPKM Slab + 1% tax + final fixed deduction) se calculate hota
    # hai, isi period ke Total Income aur Total Actual KM ka use karke.
    summary["Payment"] = summary.apply(
        lambda r: round(_compute_bus_final_payment(r["Bus"], r["Income"], r["Actual_KM"]), 0), axis=1
    )
    summary["Net"] = summary["Payment"] - summary["Est_Diesel_Cost"]

    # ── Summary Cards ──
    card_cols = st.columns(len(summary))
    for i, (_, row) in enumerate(summary.iterrows()):
        with card_cols[i]:
            _eff = row["Avg_Efficiency"]
            eff_color = _c("#69F0AE", "#1E8E5A") if _eff >= 90 else _c("#FFD97A", "#B7791F") if _eff >= 80 else _c("#FF8A80", "#C62828")
            acc = CARD_ACCENTS[i % len(CARD_ACCENTS)]
            st.markdown(f"""
            <div class='sp-card' style='--tint:{_hex_rgb(acc)};--a1:.26;--a2:.05;
                 border-color:{acc}73 !important;box-shadow:0 12px 32px {acc}26 !important;'>
                <div style='font-size:1.1rem;font-weight:500;margin-bottom:8px;'>
                    <span style='color:{acc};'>●</span> {row["Bus"]}</div>
                <div style='opacity:.75;font-size:0.78rem;'>Actual KM</div>
                <div style='font-size:1.3rem;font-weight:600;'>{int(row["Actual_KM"]):,}</div>
                <div style='opacity:.75;font-size:0.78rem;margin-top:4px;'>Efficiency</div>
                <div style='color:{eff_color};font-size:1rem;font-weight:500;'>{row["Avg_Efficiency"]}%</div>
                <div style='opacity:.75;font-size:0.75rem;margin-top:4px;'>
                    Consistency: {row["Consistency_%"]}% · {int(row["Days"])} days</div>
            </div>
            """, unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    bus_color_map = {bus: (_bus_theme(bus)["accent"] if bus in VEHICLES else COLORS[i % len(COLORS)])
                     for i, bus in enumerate(bus_list)}   # cards ke dot jaisa hi rang

    # ── Global AI provider toggle ──
    ai_col1, ai_col2 = st.columns([3, 1])
    with ai_col2:
        provider = st.radio(
            "🤖 AI Insights",
            ["Groq", "Claude"],
            index=0 if st.session_state.get("ai_provider", "Groq") == "Groq" else 1,
            horizontal=True,
            key="ai_provider_radio",
            help="Groq: free & fast | Claude: better quality (needs ANTHROPIC_API_KEY)"
        )
        st.session_state["ai_provider"] = provider


    _overview_tabs(
        summary=summary,
        df=df,
        mileage_baseline=mileage_baseline,
        bus_color_map=bus_color_map,
        df_by_day=df_by_day,
        df_all=df_all,
        income_baseline=income_baseline,
        period_label=period_label,
        bus_list=bus_list,
        cache_key=cache_key,
    )


@st.fragment
def _overview_tabs(summary, df, mileage_baseline, bus_color_map, df_by_day, df_all, income_baseline, period_label, bus_list, cache_key):
    # Chhote labels — saare 9 ek hi line me aayein (pehle 7 + 2 wrap hote the)
    _TAB_LABELS = [
        "📈 KM Trend", "📊 Sched vs Actual", "🎯 Efficiency",
        "🥧 Drivers", "👤 Performance", "⛽ Diesel & Income",
        "🚨 Mileage", "💰 Income/KM", "📋 Summary",
    ]
    # Tabs ek hi row me rahein: jagah kam ho (chhoti screen/phone) to wrap ke bajaye swipe-scroll
    st.markdown("""<style>
    .st-key-qo_tab [data-testid="stButtonGroup"], .st-key-qo_tab [role="radiogroup"] {
        flex-wrap: nowrap !important; overflow-x: auto; width: 100%; padding-bottom: 4px;
        scrollbar-width: thin; -webkit-overflow-scrolling: touch; }
    .st-key-qo_tab button { flex: 1 0 auto !important; white-space: nowrap; padding: .45rem .8rem; font-size: .92rem; }
    </style>""", unsafe_allow_html=True)
    # Lazy tabs: sirf selected section render hota hai (st.tabs har rerun pe saare 9 charts banata tha)
    _sel = st.segmented_control("Overview section", _TAB_LABELS, default=_TAB_LABELS[0],
                                key="qo_tab", label_visibility="collapsed") or _TAB_LABELS[0]


    if _sel == _TAB_LABELS[0]:
        # ✅ df_all use karo — isme On Leave dates bhi shamil hain (Actual KM=0
        # ke saath), taaki graph pe woh din poori tarah gayab hone ke bajaye
        # sahi se "0" pe dip dikhaye, na ki line interpolate ho ke smooth dikhe.
        pivot = df_all.pivot_table(
            index="date", columns="bus_number",
            values="actual_km", aggfunc="sum"
        ).sort_index()
        pivot_sched = df_all.pivot_table(
            index="date", columns="bus_number",
            values="scheduled_km", aggfunc="sum"
        ).sort_index()
        pivot_days = df_all.pivot_table(
            index="date", columns="bus_number",
            values="days_count", aggfunc="sum"
        ).sort_index()
        pivot_labels = df_all.pivot_table(
            index="date", columns="bus_number",
            values="days_label", aggfunc="last"
        ).sort_index()

        fig = go.Figure()
        multi = len(pivot.columns) > 1

        for i, col in enumerate(pivot.columns):
            color = bus_color_map.get(str(col), COLORS[i % len(COLORS)])
            series = pivot[col].dropna()
            if series.empty:
                continue
            sched_series = pivot_sched[col].reindex(series.index).fillna(0)
            days_series  = pivot_days[col].reindex(series.index).fillna(1)
            label_series = pivot_labels[col].reindex(series.index).fillna("")
            customdata   = list(zip(sched_series.values, days_series.values, label_series.values))
            name = str(col)

            # Line — saaf, patli-moti; area fill sirf tab jab ek hi bus ho (5 overlapping fills = gandla look)
            fig.add_trace(go.Scatter(
                x=series.index, y=series.values,
                mode="lines", name=name, legendgroup=name,
                line=dict(color=color, width=2.6, shape="spline", smoothing=0.45),
                fill=None if multi else "tozeroy",
                fillcolor=f"rgba({_hex_rgb(color)},0.14)",
                customdata=customdata,
                hovertemplate=(
                    "<b>%{fullData.name}</b>  %{y:.0f} km"
                    "  <span style='opacity:.7'>(sched %{customdata[0]:.0f})</span><extra></extra>"
                ),
            ))

            # 0-KM / On-Leave din: chhota ✕ (line ka achanak dip samajh aaye)
            zero = series[series == 0]
            if not zero.empty:
                fig.add_trace(go.Scatter(
                    x=zero.index, y=zero.values, mode="markers", legendgroup=name, showlegend=False,
                    marker=dict(symbol="x", size=9, color=color, line=dict(width=2, color=color)),
                    hovertemplate=f"<b>{name}</b>  On leave / 0 km<extra></extra>",
                ))

            # Sirf latest point pe dot — har point pe marker nahi
            fig.add_trace(go.Scatter(
                x=[series.index[-1]], y=[series.values[-1]], mode="markers",
                legendgroup=name, showlegend=False, hoverinfo="skip",
                marker=dict(size=10, color=color, line=dict(width=2.5, color="rgba(255,255,255,0.9)")),
            ))

        # Fleet average — dotted reference line
        if multi:
            fleet_avg = pivot.mean(axis=1)
            fig.add_trace(go.Scatter(
                x=fleet_avg.index, y=fleet_avg.values, mode="lines", name="Fleet avg",
                line=dict(color="rgba(255,255,255,0.55)", width=1.8, dash="dot"),
                hovertemplate="<b>Fleet avg</b>  %{y:.0f} km<extra></extra>",
            ))

        # Ek hi callout — poore fleet ka best din (pehle har bus ka 🏆 overlap hota tha)
        stacked = pivot.stack()
        if not stacked.empty:
            best_date, best_bus = stacked.idxmax()
            best_km = float(stacked.max())
            fig.add_annotation(
                x=best_date, y=best_km, text=f"🏆 {best_bus} · {best_km:.0f} km",
                showarrow=True, arrowhead=0, arrowcolor="rgba(255,255,255,0.4)", ax=0, ay=-34,
                font=dict(size=11, color="#fff"),
                bgcolor="rgba(20,24,48,0.85)", bordercolor=bus_color_map.get(str(best_bus), "#fff"),
                borderwidth=1, borderpad=5,
            )

        fig = _plotly_dark(fig)
        fig.update_layout(
            height=400,
            margin=dict(t=48, b=10, l=10, r=14),
            hovermode="x unified",
            hoverlabel=dict(bgcolor="rgba(20,24,48,0.92)", font=dict(size=12)),
            plot_bgcolor="rgba(0,0,0,0)",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                        font=dict(size=11), bgcolor="rgba(0,0,0,0)"),
            xaxis=dict(type="date", tickformat="%d %b", showgrid=False, tickangle=0,
                       tickfont=dict(size=10), automargin=True,
                       showspikes=True, spikemode="across", spikecolor="rgba(255,255,255,0.25)",
                       spikethickness=1, spikedash="dot"),
            yaxis=dict(rangemode="tozero", gridcolor="rgba(255,255,255,0.07)", zeroline=False,
                       tickfont=dict(size=10), title=None, ticksuffix=" km"),
        )
        _render_chart(fig, key="qo_chart_daily_trend")
        if not stacked.empty:
            st.caption(f"🏆 Best day: **{best_bus}** · {best_km:.0f} km ({pd.to_datetime(best_date):%d %b})"
                       f"   ·   Fleet avg: **{pivot.mean(axis=1).mean():.0f} km/day**   ·   ✕ = On leave / 0 km")

        # ── Consistency stats — coefficient of variation (std/mean) taaki
        #    "kaun consistent hai" sirf eyeballing se nahi, number se pata chale ──
        km_trend_stats = {}
        for bus_col in pivot.columns:
            vals = pivot[bus_col].dropna()
            if vals.empty:
                continue
            mean_km = float(vals.mean())
            std_km  = float(vals.std() or 0)
            km_trend_stats[str(bus_col)] = {
                "avg_km": round(mean_km, 1),
                "cv_pct": round(std_km / mean_km * 100, 1) if mean_km > 0 else None,
                "zero_km_days": int((vals == 0).sum()),
                "days_recorded": int(len(vals)),
            }
        cv_values = [v["cv_pct"] for v in km_trend_stats.values() if v["cv_pct"] is not None]
        fleet_avg_cv = round(sum(cv_values) / len(cv_values), 1) if cv_values else None

        _show_insight(f"""
Period: {period_label}
Per-bus daily KM stats (cv_pct = coefficient of variation — std/mean as %, lower means more consistent day-to-day running): {km_trend_stats}
Fleet average CV: {fleet_avg_cv}%

Analyze this daily KM trend and respond in this exact format:
🟢 Strengths
• [bus whose cv_pct is furthest BELOW the fleet average CV — name the bus and both numbers]

🟠 Opportunities
• [bus whose cv_pct is above fleet average, meaning irregular day-to-day running — name the exact gap]

🔴 Critical Issues
• [bus with zero_km_days > 0, or cv_pct more than double the fleet average — name it and the number]

💡 Recommendations
• [specific action tied to the exact bus and number named above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must reference a specific number (cv_pct, zero_km_days, or the fleet-average comparison). Do not just call a line 'consistent' without citing the number.
Keep each bullet to 1 line. Max 2 bullets per section.
""")

    if _sel == _TAB_LABELS[1]:
        x_bus = summary["Bus"].tolist()
        _att = (summary["Actual_KM"] / summary["Scheduled_KM"].replace(0, float("nan")) * 100)
        fig = _bars(x_bus, [
            dict(name="Scheduled KM", y=summary["Scheduled_KM"], color="rgba(138,147,201,0.45)"),
            dict(name="Actual KM", y=summary["Actual_KM"], color=C_GOOD,
                 text=[f"{a:,.0f} km" + (f"<br><b>{p:.0f}%</b>" if pd.notna(p) else "")
                       for a, p in zip(summary["Actual_KM"], _att)]),
        ], suffix=" km", height=400)
        _render_chart(fig, key="qo_chart_sched_vs_actual")
        st.caption("Neeche % = Actual KM / Scheduled KM (schedule achievement)")

        # ── Schedule-adherence gap % vs fleet average ──
        sched_gap = summary[["Bus", "Scheduled_KM", "Actual_KM"]].copy()
        sched_gap["Gap_Pct"] = (
            (sched_gap["Scheduled_KM"] - sched_gap["Actual_KM"]) / sched_gap["Scheduled_KM"].replace(0, float("nan")) * 100
        ).round(1)
        fleet_avg_gap = round(sched_gap["Gap_Pct"].mean(skipna=True), 1)
        sched_gap["Gap_vs_Fleet_Avg"] = (sched_gap["Gap_Pct"] - fleet_avg_gap).round(1)

        _show_insight(f"""
Per-bus schedule gap (Gap_Pct = % of scheduled KM missed; positive = under-target, negative = over-target): {sched_gap.to_dict('records')}
Fleet average gap: {fleet_avg_gap}%

Analyze schedule adherence and respond in this exact format:
🟢 Strengths
• [bus whose Gap_vs_Fleet_Avg is most negative (beats fleet average by the widest margin) — name it and both numbers]

🟠 Opportunities
• [bus whose Gap_Pct is worse than fleet average — name it and how many percentage points above average]

🔴 Critical Issues
• [bus with the largest absolute Gap_Pct — name it and the exact number]

💡 Recommendations
• [specific fix tied to the exact bus and gap number above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must cite the Gap_Pct number and the fleet average, not just say 'meeting schedule'. Max 2 bullets per section.
""")

    if _sel == _TAB_LABELS[2]:
        eff_pivot = df.pivot_table(
            index="date", columns="bus_number",
            values="efficiency_pct", aggfunc="mean"
        ).sort_index()

        fig, _eff_best = _trend_chart(
            eff_pivot, bus_color_map, y_suffix="%", dec=1, target=100, target_label="100% target",
            band=(95, 105), height=440)
        _vals = eff_pivot.stack()
        if not _vals.empty:
            _lo = max(0, int((_vals.min() - 10) // 10 * 10)); _hi = int(max(110, _vals.max() + 10) // 10 * 10 + 10)
            fig.update_yaxes(range=[_lo, _hi])
        _render_chart(fig, key="qo_chart_efficiency")
        if _eff_best:
            st.caption(f"🏆 Best day: **{_eff_best[1]}** · {_eff_best[2]:.1f}% ({pd.to_datetime(_eff_best[0]):%d %b})"
                       f"   ·   Hari band = 95–105% (on target)   ·   ✕ = On leave / 0%")

        st.markdown("**Best & Worst Day per Bus:**")
        bw_cols = st.columns(len(summary))
        for i, (_, row) in enumerate(summary.iterrows()):
            with bw_cols[i]:
                st.markdown(f"""
                <div class='sp-card' style='padding:10px;'>
                    <b>🚌 {row["Bus"]}</b><br>
                    <span style='color:{_c("#69F0AE", "#1E8E5A")};'>Best: {int(row["Best_KM_Day"])} km</span><br>
                    <span style='color:{_c("#FF8A80", "#C62828")};'>Worst: {int(row["Worst_KM_Day"])} km</span>
                </div>
                """, unsafe_allow_html=True)

        # ── Efficiency vs fleet average, and volatility (best-worst spread as % of own avg) ──
        eff_stats = summary[["Bus", "Avg_Efficiency", "Best_KM_Day", "Worst_KM_Day"]].copy()
        fleet_avg_eff = round(eff_stats["Avg_Efficiency"].mean(), 1)
        eff_stats["Eff_vs_Fleet_Avg"] = (eff_stats["Avg_Efficiency"] - fleet_avg_eff).round(1)
        eff_stats["Spread_Pct_of_Avg"] = (
            (eff_stats["Best_KM_Day"] - eff_stats["Worst_KM_Day"]) / eff_stats["Avg_Efficiency"].replace(0, float("nan"))
        ).round(1)

        _show_insight(f"""
Per-bus efficiency data with fleet-average deviation: {eff_stats.to_dict('records')}
Fleet average efficiency: {fleet_avg_eff}%

Analyze efficiency and respond in this exact format:
🟢 Strengths
- [bus whose Eff_vs_Fleet_Avg is most positive — name it and the exact deviation]

🟠 Opportunities
- [bus with a large Best_KM_Day vs Worst_KM_Day spread relative to its own average — name it and the numbers]

🔴 Critical Issues
- [bus whose Eff_vs_Fleet_Avg is most negative or whose Avg_Efficiency is below 80% — name it, exact number, possible cause]

💡 Recommendations
- [maintenance check, load balancing, or route review tied to the exact bus/number above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must cite the exact deviation-from-fleet-average number. Max 2 bullets per section. Plain text only.
""")

    if _sel == _TAB_LABELS[3]:
        donut_cols = st.columns(len(bus_list))
        for i, bus in enumerate(bus_list):
            bus_df = df_by_day[df_by_day["bus_number"] == bus]
            driver_days = (
                bus_df.assign(driver_name=bus_df["driver_name"].str.lower().str.strip())
                .groupby("driver_name")["date"].count().reset_index())
            driver_days.columns = ["Driver", "Days"]
            with donut_cols[i]:
                st.markdown(f"**🚌 {bus}**")
                _render_chart(_donut(driver_days), key=f"qo_chart_donut_{bus}")
                st.markdown(_donut_legend_html(driver_days), unsafe_allow_html=True)
        st.caption("Har bus mein driver duty distribution")

    if _sel == _TAB_LABELS[4]:
        driver_perf = (df_by_day.assign(driver_name=df_by_day["driver_name"].str.strip().str.lower())
            .groupby("driver_name")
            .agg(
                Total_KM=("actual_km", "sum"),
                Avg_KM_Day=("actual_km", "mean"),
                Days=("date", "count"),
                Avg_Efficiency=("efficiency_pct", "mean"),
                Income=("income", "sum"),
            )
            .reset_index()
            .rename(columns={"driver_name": "Driver"})
        )
        driver_perf["Avg_KM_Day"]     = driver_perf["Avg_KM_Day"].round(1)
        driver_perf["Avg_Efficiency"] = driver_perf["Avg_Efficiency"].round(1)
        driver_perf = driver_perf.sort_values("Total_KM", ascending=False)
        driver_perf.insert(0, "Rank", range(1, len(driver_perf) + 1))
        driver_perf = cluster_drivers(driver_perf)
        st.dataframe(driver_perf, width='stretch', hide_index=True)

        _dp = driver_perf.sort_values("Total_KM", ascending=False)
        fig = _bars(
            _dp["Driver"].astype(str).str.title().tolist(),
            [dict(name="Total KM", y=_dp["Total_KM"], color=[C_GOOD if i == 0 else C_ACCENT for i in range(len(_dp))])],
            orientation="h", suffix=" km", height=max(300, 40 * len(_dp) + 90),
            ref_line=float(_dp["Total_KM"].mean()), ref_label="avg")
        _render_chart(fig, key="qo_chart_driver_perf")

        # ── Driver ratios vs all-drivers average — Category (cluster) tells WHAT,
        #    these deviation numbers tell WHY ──
        driver_insight = driver_perf.copy()
        driver_insight["Income_per_KM"] = (driver_insight["Income"] / driver_insight["Total_KM"].replace(0, float("nan"))).round(2)
        fleet_avg_driver = {
            "Avg_Efficiency": round(driver_insight["Avg_Efficiency"].mean(), 1),
            "Income_per_KM":  round(driver_insight["Income_per_KM"].mean(skipna=True), 2),
        }
        driver_insight["Efficiency_vs_Avg"]    = (driver_insight["Avg_Efficiency"] - fleet_avg_driver["Avg_Efficiency"]).round(1)
        driver_insight["Income_per_KM_vs_Avg"] = (driver_insight["Income_per_KM"] - fleet_avg_driver["Income_per_KM"]).round(2)

        _show_insight(f"""
Driver performance with deviation from all-drivers average: {driver_insight[['Driver','Total_KM','Days','Avg_Efficiency','Efficiency_vs_Avg','Income_per_KM','Income_per_KM_vs_Avg','Category']].to_dict('records')}
All-drivers average efficiency: {fleet_avg_driver['Avg_Efficiency']}%, average income/km: Rs{fleet_avg_driver['Income_per_KM']}

Analyze driver performance and respond in this exact format:
🟢 Strengths
• [driver whose Efficiency_vs_Avg or Income_per_KM_vs_Avg is most positive — name driver and the exact deviation]

🟠 Opportunities
• [driver with high Total_KM but Income_per_KM_vs_Avg negative — high volume but below-average earning per km — name it]

🔴 Critical Issues
• [driver with 0 KM, or both deviations strongly negative — name them and the numbers]

💡 Recommendations
• [training, route reassignment, or recognition tied to the exact driver/number above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must cite the deviation number, not just call someone 'top' or 'low'. Max 2 bullets per section. Mention driver names specifically.
""")

    if _sel == _TAB_LABELS[5]:
        has_diesel = summary["Diesel"].sum() > 0
        has_income = df["income"].sum() > 0

        if not has_diesel and not has_income:
            st.info("Diesel aur Income data abhi fill nahi hai.")
        else:
            if has_diesel:
                st.markdown("**⛽ Diesel — Bus wise**")
                _bx = summary["Bus"].tolist()
                fig = _bars(_bx, [dict(name="Diesel", y=summary["Diesel"],
                                       color=[bus_color_map.get(b, C_WARN) for b in _bx])],
                            suffix=" L", fmt="{:,.1f}", height=340)
                _render_chart(fig, key="qo_chart_diesel_bus")

                mileage = df[df["diesel"] > 0].groupby("bus_number").apply(
                    lambda x: (x["diesel_km"].sum() / x["diesel"].sum()).round(2)
                    if x["diesel"].sum() > 0 else 0
                ).reset_index()
                mileage.columns = ["Bus", "KM per Litre"]
                st.markdown("**Mileage (KM/L) per Bus:**")
                st.dataframe(mileage, width='stretch', hide_index=True)

                # ── Diesel consumption forecast — agle 15 din ka expected diesel.
                # ✅ Combine-group ki dates ka raw diesel value (jo pehle 'ek din
                # poora, baaki 0' pattern mein hota tha) yahan barabar SPLIT hota
                # hai — taaki day-by-day trend model ko fake spike na dikhe. ──
                diesel_raw = get_dated_diesel_records_raw(list(df["bus_number"].unique()))
                diesel_raw = _split_km_combines_for_forecast(diesel_raw, ["diesel"])
                diesel_forecast = forecast_diesel(diesel_raw, forecast_days=15)
                if diesel_forecast:
                    st.markdown("**🔮 Agle 15 Din Ka Diesel Forecast:**")
                    DIESEL_RATE_PER_LITRE = 95.69
                    st.dataframe(
                        pd.DataFrame(forecast_summary_rows(diesel_forecast, rate_per_litre=DIESEL_RATE_PER_LITRE)),
                        width='stretch', hide_index=True,
                    )
                    total_forecast_litres = sum(f["forecast_litres"] for f in diesel_forecast.values())
                    st.caption(f"Total fleet forecast: ~{total_forecast_litres:.0f} L (~₹{total_forecast_litres * DIESEL_RATE_PER_LITRE:,.0f}) agle 15 din ke liye")

            if has_income:
                st.markdown("**💰 Payment — Bus wise**")
                _bx = summary["Bus"].tolist()
                fig = _bars(_bx, [dict(name="Payment", y=summary["Payment"],
                                       color=[bus_color_map.get(b, C_GOOD) for b in _bx])],
                            prefix="₹", height=340)
                _render_chart(fig, key="qo_chart_income_bus")

                # ── Income forecast — agle 15 din ka expected revenue.
                # ✅ Yahan bhi combine-group dates ka income/actual_km barabar
                # split hota hai (ek hi raw fetch, festival-multiplier ke saath
                # reuse hota hai — do baar fetch/split nahi karna padta). ──
                income_raw = get_dated_income_records_raw(list(df["bus_number"].unique()))
                income_raw = _split_km_combines_for_forecast(income_raw, ["income", "actual_km"])
                income_forecast = forecast_income(income_raw, forecast_days=15)
                if income_forecast:
                    st.markdown("**🔮 Agle 15 Din Ka Income Forecast:**")
                    _diesel_forecast_for_income = diesel_forecast if 'diesel_forecast' in locals() else {}
                    st.dataframe(
                        pd.DataFrame(income_forecast_summary_rows(income_forecast, _diesel_forecast_for_income, DIESEL_PRICE_PER_L)),
                        width='stretch', hide_index=True,
                    )
                    # Agar forecast window (agle 15 din) mein koi festival aata hai,
                    # multiplier se ek adjusted heads-up bhi dikha do
                    fest_soon = get_upcoming_festivals(days_ahead=15)
                    if fest_soon:
                        # ✅ Festival uplift sirf festival-window ke dino par lagta hai (poore
                        # 15 din par nahi) — forecast_income(festival_aware=True) wahi karta hai.
                        fest_forecast = forecast_income(income_raw, forecast_days=15, festival_aware=True)
                        total_forecast = sum(f["forecast_income"] for f in income_forecast.values())
                        boosted = sum(f["forecast_income"] for f in fest_forecast.values())
                        st.info(
                            f"🎉 {fest_soon[0]['name']} isi window mein aa raha hai — festival dino par income "
                            f"historically badhta hai. Adjusted estimate: ~₹{boosted:,.0f} "
                            f"(normal-din forecast: ₹{total_forecast:,.0f})"
                        )

            if has_diesel and has_income:
                st.markdown("**💰 Payment vs ⛽ Est. Diesel Cost:**")
                fig = _bars(summary["Bus"].tolist(), [
                    dict(name="Payment", y=summary["Payment"], color=C_GOOD),
                    dict(name="Est. Diesel Cost", y=summary["Est_Diesel_Cost"], color=C_BAD),
                ], prefix="₹", height=380)
                _render_chart(fig, key="qo_chart_income_vs_diesel")

                # ── Diesel cost as % of payment vs fleet average — margin-health ratio,
                #    isse "high payment lekin high cost bhi" wala hidden problem dikhta hai ──
                fin_stats = summary[["Bus", "Payment", "Est_Diesel_Cost", "Net"]].copy()
                fin_stats["Diesel_Pct_of_Payment"] = (
                    fin_stats["Est_Diesel_Cost"] / fin_stats["Payment"].replace(0, float("nan")) * 100
                ).round(1)
                fleet_avg_diesel_pct = round(fin_stats["Diesel_Pct_of_Payment"].mean(skipna=True), 1)
                fin_stats["Diesel_Pct_vs_Avg"] = (fin_stats["Diesel_Pct_of_Payment"] - fleet_avg_diesel_pct).round(1)

                _show_insight(f"""
Bus financial data with diesel-cost ratio vs fleet average: {fin_stats.to_dict('records')}
Fleet average diesel cost as % of payment: {fleet_avg_diesel_pct}%

Analyze profitability and respond in this exact format:
🟢 Strengths
• [bus whose Diesel_Pct_vs_Avg is most negative (best margin) — name it, its Diesel_Pct_of_Payment, and the gap]

🟠 Opportunities
• [bus with Diesel_Pct_of_Payment above fleet average — name the exact percentage points above average]

🔴 Critical Issues
• [bus with negative or zero Net, or Diesel_Pct_of_Payment more than 1.5x fleet average — name it and the number]

💡 Recommendations
• [diesel reduction strategy tied to the exact bus and percentage above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must cite the Diesel_Pct_of_Payment number and its gap from fleet average. Max 2 bullets per section.
""")

    if _sel == _TAB_LABELS[6]:
        alert_df = df[df["diesel"] > 0][
            ["date_str", "bus_number", "driver_name", "actual_km", "diesel_km", "diesel", "km_per_litre", "mileage_zscore", "alert_status"]
        ].rename(columns={
            "date_str":    "Date",      "bus_number":  "Bus",
            "driver_name": "Driver",    "actual_km":   "Actual KM",
            "diesel_km":   "Diesel KM", "diesel":      "Diesel (L)",
            "km_per_litre":"Mileage (KM/L)", "mileage_zscore": "Z-score", "alert_status": "Status",
        }).sort_values("Date")

        red_flags = alert_df[alert_df["Status"] == "🚨 Red flag"]
        checks    = alert_df[alert_df["Status"] == "⚠️ Check"]

        m1, m2, m3 = st.columns(3)
        m1.metric("🚨 Red flags",        len(red_flags))
        m2.metric("⚠️ Low mileage days", len(checks))
        m3.metric("✅ Normal days",       len(alert_df[alert_df["Status"] == "✅ Normal"]))

        if len(red_flags) > 0:
            st.error(f"{len(red_flags)} din aisa hain jaha diesel liya gaya lekin gaadi chali nahi!")

        with st.expander("📊 Har bus ka seekha hua mileage baseline"):
            if mileage_baseline:
                st.dataframe(pd.DataFrame(baseline_summary_rows(mileage_baseline)), width='stretch', hide_index=True)
            else:
                st.caption("Abhi tak kisi bus ka diesel data nahi mila.")

        # ── Mileage trend + baseline band overlay — line kab band se bahar gayi, visually dikhta hai ──
        buses_with_baseline = [b for b in alert_df["Bus"].unique() if b in mileage_baseline and mileage_baseline[b]["count"] >= MIN_HISTORY_FOR_ML]
        if buses_with_baseline:
            st.markdown("**📉 Mileage Trend vs Learned Baseline**")
            _nb = len(buses_with_baseline)
            band_fig = make_subplots(rows=_nb, cols=1, shared_xaxes=True, vertical_spacing=min(0.12, 0.5 / max(_nb, 1)),
                                     subplot_titles=[f"🚌 {b}" for b in buses_with_baseline])
            for r, bus in enumerate(buses_with_baseline, start=1):
                bus_data = alert_df[alert_df["Bus"] == bus].sort_values("Date")
                base = mileage_baseline[bus]
                mean, std = base["mean"], base["std"]
                color = bus_color_map.get(str(bus), COLORS[(r - 1) % len(COLORS)])
                xs = list(pd.to_datetime(bus_data["Date"]))
                # normal band (mean ± 1 std) — bus ke apne rang ki halki patti
                band_fig.add_trace(go.Scatter(x=xs, y=[mean - std] * len(xs), mode="lines", line=dict(width=0),
                                              showlegend=False, hoverinfo="skip"), row=r, col=1)
                band_fig.add_trace(go.Scatter(x=xs, y=[mean + std] * len(xs), mode="lines", line=dict(width=0),
                                              fill="tonexty", fillcolor=_rgba(color, 0.16),
                                              showlegend=False, hoverinfo="skip"), row=r, col=1)
                band_fig.add_trace(go.Scatter(x=xs, y=[mean] * len(xs), mode="lines", showlegend=False, hoverinfo="skip",
                                              line=dict(color=_rgba(color, 0.55), width=1, dash="dot")), row=r, col=1)
                band_fig.add_trace(go.Scatter(
                    x=xs, y=bus_data["Mileage (KM/L)"], mode="lines", name=str(bus), showlegend=False,
                    line=dict(color=color, width=2.4, shape="spline", smoothing=0.35),
                    hovertemplate=f"<b>{bus}</b>  %{{x|%d %b}}<br>%{{y:.2f}} km/L<extra></extra>"), row=r, col=1)
                _fl = bus_data[bus_data["Status"].isin(["🚨 Red flag", "⚠️ Check"])]
                if not _fl.empty:
                    band_fig.add_trace(go.Scatter(
                        x=list(pd.to_datetime(_fl["Date"])), y=_fl["Mileage (KM/L)"], mode="markers", showlegend=False,
                        marker=dict(size=11, line=dict(width=2, color="rgba(255,255,255,0.9)"),
                                    color=[C_BAD if s_ == "🚨 Red flag" else C_WARN for s_ in _fl["Status"]]),
                        text=_fl["Status"], hovertemplate="%{text}<br>%{y:.2f} km/L<extra></extra>"), row=r, col=1)
            band_fig = _plotly_dark(band_fig)
            band_fig.update_layout(height=max(320, 200 * _nb), margin=dict(t=30, b=10, l=10, r=14), hovermode="closest",
                                   hoverlabel=dict(bgcolor="rgba(20,24,48,0.92)", font=dict(size=12)), showlegend=False)
            band_fig.update_xaxes(type="date", tickformat="%d %b", showgrid=False, tickangle=0, tickfont=dict(size=10))
            band_fig.update_yaxes(gridcolor=_GRID, zeroline=False, tickfont=dict(size=10), title=None)
            band_fig.update_annotations(font=dict(size=12))
            _render_chart(band_fig, key="qo_chart_mileage_band")
            st.caption("Halki patti = bus ka normal range (mean ± 1 std dev), dotted line = average. Laal/narangi dot = sirf flagged din.")

        # ── Vehicle Health Score — mileage + income + maintenance ek saath combine ──
        st.markdown("**🏥 Fleet Health Score**")
        mileage_z_by_bus = df.groupby("bus_number")["mileage_zscore"].mean().to_dict()
        income_z_by_bus  = df.groupby("bus_number")["income_zscore"].mean().to_dict()
        maintenance_overdue_by_bus = {
            bus: _maintenance_overdue_days(bus) for bus in df["bus_number"].unique()
        }
        fleet_health = compute_fleet_health(
            list(df["bus_number"].unique()), mileage_z_by_bus, income_z_by_bus, maintenance_overdue_by_bus
        )
        health_cols = st.columns(len(fleet_health)) if fleet_health else []
        for i, (bus, h) in enumerate(fleet_health.items()):
            with health_cols[i]:
                st.metric(bus, f"{h['score']}/100", h["label"])
                for reason in h["reasons"][:2]:
                    st.caption(f"• {reason}")

        # ── Multivariate Anomaly Detection — mileage + income + KM ek saath dekh kar pattern pakadta hai ──
        st.markdown("**🧬 Combined (Multivariate) Anomaly Detection**")
        st.caption("Mileage + Income + KM ek saath dekh kar pattern anomaly pakadta hai (Robust Mahalanobis distance; bus ke kam se kam 60 records chahiye)")
        mv_input = df[df["actual_km"] > 0][
            ["bus_number", "date", "date_str", "driver_name", "km_per_litre", "income_per_km", "actual_km"]
        ].copy()
        mv_result = detect_multivariate_anomalies(mv_input)
        mv_flags = mv_result[mv_result["is_anomaly"] == True].sort_values("anomaly_score")
        if not mv_flags.empty:
            st.dataframe(
                mv_flags.rename(columns={
                    "bus_number": "Bus", "date_str": "Date", "driver_name": "Driver",
                    "km_per_litre": "Mileage (KM/L)", "income_per_km": "Income/KM",
                    "actual_km": "Actual KM", "anomaly_score": "Anomaly Score",
                })[["Date", "Bus", "Driver", "Mileage (KM/L)", "Income/KM", "Actual KM", "Anomaly Score"]],
                width='stretch', hide_index=True,
            )
        else:
            st.caption("Koi combined anomaly nahi mila (ya kaafi records nahi hain kisi bus ke paas abhi ML ke liye).")

        st.dataframe(alert_df, width='stretch', hide_index=True)

        # ── Per-bus alert rate (%) and mileage vs fleet-wide average mileage —
        #    ye batata hai "kitna problematic hai" (rate), sirf count nahi ──
        alert_rate_by_bus = {}
        for bus in alert_df["Bus"].unique():
            bus_rows = alert_df[alert_df["Bus"] == bus]
            flagged = bus_rows["Status"].isin(["🚨 Red flag", "⚠️ Check"]).sum()
            total = len(bus_rows)
            alert_rate_by_bus[bus] = {
                "alert_rate_pct":   round(flagged / total * 100, 1) if total else 0,
                "avg_mileage":      mileage_baseline.get(bus, {}).get("mean"),
                "total_diesel_days": total,
            }
        fleet_avg_mileage = round(
            sum(b["mean"] for b in mileage_baseline.values() if b.get("mean")) / len(mileage_baseline), 2
        ) if mileage_baseline else None
        for bus, s in alert_rate_by_bus.items():
            s["mileage_vs_fleet_avg"] = (
                round(s["avg_mileage"] - fleet_avg_mileage, 2) if s["avg_mileage"] and fleet_avg_mileage else None
            )

        _show_insight(f"""
Anomaly detection: per-bus robust ML baseline (median ± MAD), z-score <= -1.5 (ya bahut zyada high mileage) flags Check, <= -2.5 flags Red flag. Naye bus fallback reference: {FALLBACK_MIN_MILEAGE} km/L tak {MIN_HISTORY_FOR_ML} records na ho jaayein.
Per-bus alert rate and mileage vs fleet average: {alert_rate_by_bus}
Fleet average mileage: {fleet_avg_mileage} km/L
Red flags (diesel taken, 0 KM): {len(red_flags)}
Low mileage days: {len(checks)}
Alert details: {alert_df[['Bus','Driver','Diesel KM','Diesel (L)','Mileage (KM/L)','Status']].head(5).to_dict('records')}

Analyze fuel alerts and respond in this exact format:
🟢 Strengths
• [bus with lowest alert_rate_pct and mileage_vs_fleet_avg positive — name it and the numbers]

🟠 Opportunities
• [bus with alert_rate_pct above zero or mileage below fleet average — name the exact gap]

🔴 Critical Issues
• [red flag buses — diesel taken but 0 KM — name driver, bus, and alert_rate_pct]

💡 Recommendations
• [maintenance priority, driver investigation, or fuel audit tied to the exact bus/number above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must cite alert_rate_pct or mileage_vs_fleet_avg, not just describe a bus as having issues. Max 2 bullets per section. Name specific buses and drivers.
""")

    if _sel == _TAB_LABELS[7]:
        # ✅ Combine-groups ko collapse karo — taaki income/km group ke TOTAL
        # income aur TOTAL actual_km se aaye, na ki kisi ek (raw, display-merge
        # se pehle waali) individual date se — jahan pura income ek date pe
        # aur baaki dates 0 dikh sakte hain.
        df_for_ipk = _collapse_km_combines(df, list(df["bus_number"].unique()))

        ipk_conductor = (df_for_ipk.assign(conductor_name=df_for_ipk["conductor_name"].str.strip().str.lower())
            .groupby("conductor_name")
            .agg(Income=("income", "sum"), Actual_KM=("actual_km", "sum"))
            .reset_index()
            .rename(columns={"conductor_name": "Conductor"})
        )
        ipk_conductor = ipk_conductor[
            (ipk_conductor["Actual_KM"] > 0) &
            (ipk_conductor["Conductor"].str.strip() != "") &
            (~ipk_conductor["Conductor"].isin(["none", "nan", ""]))
        ]
        ipk_conductor["Income_per_KM"] = (ipk_conductor["Income"] / ipk_conductor["Actual_KM"]).round(2)
        ipk_conductor = ipk_conductor.sort_values("Income_per_KM", ascending=False)

        if ipk_conductor.empty:
            st.info("Conductor data available nahi hai — vehicle records mein conductor fill karo.")
        else:
            fig = _bars(
                ipk_conductor["Conductor"].astype(str).str.title().tolist(),
                [dict(name="Income per KM", y=ipk_conductor["Income_per_KM"],
                      color=[C_GOOD if i == 0 else C_ACCENT for i in range(len(ipk_conductor))])],
                orientation="h", prefix="₹", suffix="/km", fmt="{:,.2f}", height=max(300, 40 * len(ipk_conductor) + 90),
                ref_line=float(ipk_conductor["Income_per_KM"].mean()), ref_label="avg")
            _render_chart(fig, key="qo_chart_income_per_km")

            # ── Conductor income/km deviation vs all-conductors average — ye
            #    fare-leakage wala hidden pattern nikaalta hai (high KM, low IPK) ──
            fleet_avg_conductor_ipk = round(ipk_conductor["Income_per_KM"].mean(), 2)
            conductor_insight = ipk_conductor.copy()
            conductor_insight["IPK_vs_Fleet_Avg"] = (conductor_insight["Income_per_KM"] - fleet_avg_conductor_ipk).round(2)

            _show_insight(f"""
Conductor revenue data with deviation from all-conductors average: {conductor_insight[['Conductor','Income_per_KM','IPK_vs_Fleet_Avg','Actual_KM']].to_dict('records')}
All-conductors average income/km: Rs{fleet_avg_conductor_ipk}

Analyze conductor revenue efficiency and respond in this exact format:
🟢 Strengths
• [conductor whose IPK_vs_Fleet_Avg is most positive — name conductor and the exact deviation]

🟠 Opportunities
• [conductor with high Actual_KM but IPK_vs_Fleet_Avg negative — high volume but below-average revenue per km, possible fare leakage]

🔴 Critical Issues
• [conductor with the most negative IPK_vs_Fleet_Avg — name them and the exact number]

💡 Recommendations
• [revenue audit, route change, or recognition tied to the exact conductor/number above]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must cite IPK_vs_Fleet_Avg, not just call someone 'top' or 'lowest'. Max 2 bullets per section. Name conductors specifically.
""")
            st.dataframe(ipk_conductor, width='stretch', hide_index=True)

        # ── Conductor income trend — apne hi past se compare, declining conductors upar.
        # ✅ Yahan bhi combine-group dates ka income/actual_km barabar split
        # hota hai (splitting bus-level hoti hai, conductor field untouched
        # rehta hai) — taaki 'apne hi past se compare' wala trend fake
        # spike/dip se na bigde. ──
        _conductor_records_raw = get_conductor_income_records_raw(list(df["bus_number"].unique()))
        _conductor_records_raw = _split_km_combines_for_forecast(_conductor_records_raw, ["income", "actual_km"])
        conductor_raw = [
            {**r, "conductor": (r.get("conductor_name") or "").strip()}
            for r in _conductor_records_raw
            if (r.get("conductor_name") or "").strip().lower() not in ("", "none", "no", "test")
        ]
        conductor_trends = compute_conductor_income_trends(conductor_raw)
        if conductor_trends:
            st.markdown("**📈 Conductor Income Trend (apne hi past se compare)**")
            trend_rows = conductor_income_trend_rows(conductor_trends)
            declining = [r for r in trend_rows if r["Trend"] == "📉 Declining"]
            if declining:
                names = ", ".join(r["Conductor"].title() for r in declining)
                st.warning(f"⚠️ Income/km girta ja raha hai: {names} — inko check karo.")
            st.dataframe(pd.DataFrame(trend_rows), width='stretch', hide_index=True)

        # ── Festival-day conductor performance — sirf festival window records par ──
        fest_perf = conductor_festival_performance(conductor_raw)
        if fest_perf:
            with st.expander("🎉 Festival Days — Conductor Performance"):
                st.caption("Sirf festival window ke records — bheed ko sabse achhe se kaun cash karta hai")
                st.dataframe(pd.DataFrame(fest_perf), width='stretch', hide_index=True)

        # ── Income anomaly detection (baseline pehle se compute ho chuka hai upar) ──
        day_income = df[df["actual_km"] > 0][
            ["date", "date_str", "bus_number", "driver_name", "actual_km", "income", "income_per_km"]
        ].copy()
        day_income["Alert"] = day_income.apply(
            lambda r: income_alert_status(r["bus_number"], r["actual_km"], r["income_per_km"], income_baseline, r["date"]),
            axis=1,
        )
        income_flags = day_income[day_income["Alert"].isin(["🚨 Red flag", "⚠️ Check"])]

        st.markdown("#### 🔍 Income Anomaly Detection")
        ic1, ic2 = st.columns(2)
        ic1.metric("🚨 Red flags (revenue leakage suspect)", len(day_income[day_income["Alert"] == "🚨 Red flag"]))
        ic2.metric("⚠️ Low-income days",                     len(day_income[day_income["Alert"] == "⚠️ Check"]))

        with st.expander("📊 Har bus ka seekha hua income baseline"):
            if income_baseline:
                st.dataframe(pd.DataFrame(income_baseline_summary_rows(income_baseline)), width='stretch', hide_index=True)
            else:
                st.caption("Abhi tak kaafi income data nahi mila.")

        if not income_flags.empty:
            st.dataframe(
                income_flags.rename(columns={
                    "date_str": "Date", "bus_number": "Bus", "driver_name": "Driver",
                    "actual_km": "Actual KM", "income": "Income", "income_per_km": "Income/KM",
                }),
                width='stretch', hide_index=True,
            )
        else:
            st.caption("Koi income anomaly nahi mila is period me.")

    if _sel == _TAB_LABELS[8]:
        total_payment  = summary["Payment"].sum()
        total_est_cost = summary["Est_Diesel_Cost"].sum()
        net_profit     = total_payment - total_est_cost
        total_alerts   = (df["alert_status"] == "🚨 Red flag").sum()

        best_conductor_row = (
            ipk_conductor.iloc[0]
            if 'ipk_conductor' in locals() and not ipk_conductor.empty
            else None
        )

        s1, s2, s3, s4 = st.columns(4)
        s1.metric("💰 Payment",            f"₹{total_payment:,.0f}")
        s2.metric("⛽ Est. Diesel Cost",   f"₹{total_est_cost:,.0f}")
        s3.metric("📈 Net (est.)",         f"₹{net_profit:,.0f}")
        s4.metric("🚨 Alerts this period", int(total_alerts))

        if best_conductor_row is not None:
            st.markdown(f"""
            <div class='sp-card' style='--tint:80,200,150;--a1:.22;--a2:.06;text-align:left;margin-top:12px;'>
                <span style='opacity:.8;font-size:0.85rem;'>🏆 Best conductor (income/km)</span><br>
                <span style='font-size:1.2rem;font-weight:600;'>{_html.escape(best_conductor_row["Conductor"].title())}</span>
                <span style='color:{_c("#FFD97A", "#B7791F")};font-size:1rem;'> — ₹{best_conductor_row["Income_per_KM"]}/km</span>
            </div>
            """, unsafe_allow_html=True)

        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown("**Bus wise net profit (Payment ke hisaab se):**")
        _nx = summary["Bus"].tolist()
        _render_chart(_bars(_nx, [dict(name="Net (est.)", y=summary["Net"],
                                       color=[C_GOOD if v >= 0 else C_BAD for v in summary["Net"]])],
                            prefix="₹", height=300), key="qo_chart_net_by_bus")

        # ── Bus profitability segmentation — High Profit / Moderate / Loss-making ──
        bus_perf = summary.copy()
        bus_perf["Income_per_KM"]       = (bus_perf["Payment"] / bus_perf["Actual_KM"].replace(0, float("nan"))).round(2)
        bus_perf["Diesel_Cost_per_KM"]  = (bus_perf["Est_Diesel_Cost"] / bus_perf["Actual_KM"].replace(0, float("nan"))).round(2)
        bus_perf["Net_Profit"]          = bus_perf["Net"]
        bus_perf = segment_bus_profitability(
            bus_perf[["Bus", "Income_per_KM", "Diesel_Cost_per_KM", "Net_Profit"]].fillna(0)
        )
        display_summary = summary[["Bus", "Payment", "Diesel", "Diesel_Rate", "Est_Diesel_Cost", "Net"]].copy()
        display_summary = display_summary.merge(bus_perf[["Bus", "Segment"]], on="Bus", how="left")
        display_summary.columns = ["Bus", "Payment", "Diesel (L)", "Rate (₹/L)", "Est. Diesel Cost", "Net", "Segment"]
        st.dataframe(display_summary, width='stretch', hide_index=True)

        # ── Fleet-benchmark features — ye wahi cheez hai jo LLM ko "insight"
        #    dene layak banati hai, sirf raw totals dekh ke nahi ──
        insight_df = summary.copy()
        insight_df["Diesel_Cost_Pct_of_Payment"] = (insight_df["Est_Diesel_Cost"] / insight_df["Payment"].replace(0, float("nan")) * 100).round(1)
        insight_df["Net_Margin_Pct"]              = (insight_df["Net"] / insight_df["Payment"].replace(0, float("nan")) * 100).round(1)
        insight_df["Payment_per_KM"]               = (insight_df["Payment"] / insight_df["Actual_KM"].replace(0, float("nan"))).round(2)

        fleet_avg = {
            "Diesel_Cost_Pct_of_Payment": round(insight_df["Diesel_Cost_Pct_of_Payment"].mean(skipna=True), 1),
            "Net_Margin_Pct":              round(insight_df["Net_Margin_Pct"].mean(skipna=True), 1),
            "Payment_per_KM":              round(insight_df["Payment_per_KM"].mean(skipna=True), 2),
        }
        insight_df["Diesel_Pct_vs_Fleet_Avg"] = (insight_df["Diesel_Cost_Pct_of_Payment"] - fleet_avg["Diesel_Cost_Pct_of_Payment"]).round(1)
        insight_df["Margin_vs_Fleet_Avg"]     = (insight_df["Net_Margin_Pct"] - fleet_avg["Net_Margin_Pct"]).round(1)

        # ── ML signals already computed upar (tab7/tab8) ko yahin reuse karo —
        #    inhi se "WHY" nikalta hai, sirf totals se nahi ──
        mileage_z_summary = df.groupby("bus_number")["mileage_zscore"].mean().round(2).to_dict()
        income_z_summary  = df.groupby("bus_number")["income_zscore"].mean().round(2).to_dict()
        alerts_by_bus      = df[df["alert_status"] == "🚨 Red flag"].groupby("bus_number").size().to_dict()
        health_by_bus       = {bus: h["score"] for bus, h in fleet_health.items()} if 'fleet_health' in locals() else {}

        insight_records = []
        for _, row in insight_df.iterrows():
            bus = row["Bus"]
            insight_records.append({
                "Bus": bus,
                "Payment": row["Payment"], "Net": row["Net"],
                "Diesel_Cost_Pct_of_Payment": row["Diesel_Cost_Pct_of_Payment"],
                "vs_fleet_avg_diesel_pct": row["Diesel_Pct_vs_Fleet_Avg"],
                "Net_Margin_Pct": row["Net_Margin_Pct"],
                "vs_fleet_avg_margin": row["Margin_vs_Fleet_Avg"],
                "Payment_per_KM": row["Payment_per_KM"],
                "avg_mileage_zscore": mileage_z_summary.get(bus),
                "avg_income_zscore": income_z_summary.get(bus),
                "red_flag_alerts": int(alerts_by_bus.get(bus, 0)),
                "health_score": health_by_bus.get(bus),
            })

        _show_insight(f"""
Period: {period_label}
Fleet averages this period: Diesel cost is {fleet_avg['Diesel_Cost_Pct_of_Payment']}% of payment on average, Net margin is {fleet_avg['Net_Margin_Pct']}% on average, Payment per KM averages Rs{fleet_avg['Payment_per_KM']}.

Per-bus data with deviation from fleet average (use these exact numbers only):
{insight_records}
Total Payment: Rs{total_payment:,.0f}
Total Diesel Cost: Rs{total_est_cost:,.0f}
Net Profit: Rs{net_profit:,.0f}
Mileage Alerts: {int(total_alerts)}

FIRST check each bus for data issues and tag them inline — include ALL buses in analysis:
- Diesel = 0 but Payment > 0 -> tag as [diesel entry missing]
- Diesel = 0 but KM > 0 -> tag as [data error: bus cannot run without fuel]
- Payment = 0 but Diesel > 0 -> tag as [revenue missing]
- Net > Payment -> tag as [calculation error]

Respond in this exact format:
⚠️ Data Quality Issues
• [bus name + exact issue]

🟢 Strengths (all buses, tag flagged ones)
• [bus whose ratio beats fleet average by the widest margin — name the ratio and the gap, not just the total]

🟠 Opportunities (all buses, tag flagged ones)
• [bus with a hidden margin problem — decent payment but diesel-cost-pct or margin worse than fleet average — name the gap]

🔴 Critical Issues (all buses, tag flagged ones)
• [bus where a low mileage/income z-score or red-flag alert count explains WHY the net number looks bad — connect the signals]

💡 Recommendations
• [one specific action tied to the exact ratio/signal named above, not a generic tip]

📈 Overall Status: Excellent / Good / Average / Poor
Every bullet must reference a ratio, a deviation from fleet average, or a connection between two signals. Restating a raw total alone is not acceptable.
""")

    if st.button("🔄 Refresh Overview", key="refresh_overview"):
        st.session_state.pop(cache_key, None)
        st.rerun()
