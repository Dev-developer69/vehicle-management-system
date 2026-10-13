"""Analytics pages ka shared UI — bento theme, dark/light toggle ke saath.
Profit per Bus, Mileage Drop Alert, Staff Scorecard, KM Loss, Analytics hub — sab yahin se header, period filter,
KPI cards, charts aur tables lete hain.
Rakho: src/ui/analytics_ui.py
"""
import html as _html
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.ui.bento_ui import bento_layout, title_tile, is_light
from src.ui.excel_format import year_selectbox, _get_date_range, _render_html_table

PALETTE = ["#38BDF8", "#A78BFA", "#F472B6", "#FFB347", "#7B8CFF", "#34D399"]


# ───────────── colors / small helpers ─────────────
def c(dark: str, light: str) -> str:
    return light if is_light() else dark


def good() -> str:
    return c("#34D399", "#16A34A")


def bad() -> str:
    return c("#F87171", "#DC2626")


def warn() -> str:
    return c("#FFB347", "#d97706")


def money(v: float) -> str:
    return f"₹{v:,.0f}"


def signed(text: str, v: float) -> str:
    color = good() if v >= 0 else bad()
    return f"<span style='color:{color};font-weight:600;'>{text}</span>"


def rgb(h: str) -> str:
    """'#RRGGBB' -> 'R,G,B' (CSS rgba() ke liye)."""
    h = h.lstrip("#")
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"


_rgb = rgb  # purane imports ke liye alias


# ───────────── KPI cards ─────────────
def kpi(col, title: str, value, sub: str, dark_c: str, light_c: str):
    acc = c(dark_c, light_c)
    esc = lambda x: _html.escape(str(x))
    col.markdown(
        f"<div class='sp-card' style='--tint:{rgb(acc)};--a1:.26;--a2:.05;text-align:left;"
        f"border-color:{acc}73 !important;'>"
        f"<div style='font-size:.72rem;letter-spacing:.08em;opacity:.7;'>{esc(title).upper()}</div>"
        f"<div style='font-size:1.6rem;font-weight:600;color:{acc};margin:2px 0;'>{esc(value)}</div>"
        f"<div style='font-size:.8rem;opacity:.8;'>{esc(sub)}</div></div>",
        unsafe_allow_html=True,
    )


def kpi_row(items: list):
    """items = [(title, value, sub, dark_color, light_color), ...]"""
    for col, it in zip(st.columns(len(items)), items):
        kpi(col, *it)


# ───────────── charts ─────────────
def plot(fig, key: str, height: int = 360, xtype: str = "category"):
    grid = "rgba(30,40,80,0.10)" if is_light() else "rgba(255,255,255,0.08)"
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=height,
        font=dict(color=c("#EBEEF8", "#1B2030"), size=12),
        margin=dict(t=24, b=10, l=10, r=10),
        legend=dict(orientation="h", y=-0.18, x=0.5, xanchor="center", bgcolor="rgba(0,0,0,0)"),
        xaxis=dict(type=xtype, gridcolor=grid),
        yaxis=dict(gridcolor=grid, zerolinecolor=grid, tickformat=",.0f"),
    )
    st.plotly_chart(fig, width='stretch', key=key, config={"displayModeBar": False, "responsive": True})


# ───────────── tables ─────────────
def table(df: pd.DataFrame, formats: dict = None, total_row: dict = None):
    """Theme-aware HTML table. formats = {col: '{:,.0f}' ya callable(v)->html}.
    Jis column ka format nahi, uska text escape hota hai (naam wagairah me HTML na ghuse)."""
    formats = formats or {}
    d = df.copy()
    for col in d.columns:
        f = formats.get(col)
        if f is not None:
            fn = f if callable(f) else f.format
            d[col] = d[col].map(lambda v, fn=fn: "" if (v is None or (not isinstance(v, str) and pd.isna(v))) else fn(v))
        elif d[col].dtype == object:
            d[col] = d[col].map(lambda v: "" if (v is None or (not isinstance(v, str) and pd.isna(v))) else _html.escape(str(v)))
    _render_html_table(d, total_row=total_row)


# ───────────── header + period filter ─────────────
def page_header(label: str, title: str, subtitle: str = None, back_target: str = "analytics"):
    """back_target=None -> sirf Home button (Back nahi), jaise Analytics hub par."""
    bento_layout()
    if back_target is None:
        c_title, c_home = st.columns([9, 3], vertical_alignment="center")
        c_back = None
    else:
        c_title, c_home, c_back = st.columns([6, 3, 3], vertical_alignment="center")
    with c_title:
        title_tile(label, title)
    with c_home:
        if st.button('Home', key='nav_home', type='secondary', width='stretch',
                     icon=':material/home:', shortcut='control+backspace'):
            st.session_state['login_state'] = None
            st.rerun()
    if c_back is not None:
        with c_back:
            if st.button('Back', key='nav_back', type='primary', width='stretch',
                         icon=':material/arrow_back:', shortcut='control+enter'):
                st.session_state['login_state'] = back_target
                st.rerun()
    if subtitle:
        st.caption(subtitle)


def _half_start(year: int, month: int, period: str, back: int) -> str:
    """Period ki start date, `back` half-periods peeche (1-15 <-> 16-31)."""
    y, m, h = year, month, (0 if period == "1-15" else 1)
    for _ in range(back):
        if h == 1:
            h = 0
        else:
            h, m = 1, m - 1
            if m == 0:
                m, y = 12, y - 1
    return str(date(y, m, 1 if h == 0 else 16))


def period_filter(key: str, lookback: list = None, lookback_default: int = 0):
    """Year · Month · Period (1-15 / 16-31) — baaki pages jaisa. Returns (d1, d2, label).
    lookback=[0,1,2,4] do to ek extra dropdown aata hai: analysis window me itne pichle periods bhi judte hain
    (jin pages ko baseline/history chahiye, jaise Mileage Alert)."""
    widths = [1, 2, 2] + ([2] if lookback else []) + [1]
    cols = st.columns(widths)
    with cols[0]:
        year = year_selectbox(key=f"{key}_year")
    with cols[1]:
        month = st.selectbox("Month", options=list(range(1, 13)), index=date.today().month - 1,
                             format_func=lambda x: date(2000, x, 1).strftime("%B"), key=f"{key}_month")
    with cols[2]:
        default_half = "1-15" if date.today().day <= 15 else "16-31"
        period = st.radio("Period", ["1-15", "16-31"], index=0 if default_half == "1-15" else 1,
                          horizontal=True, key=f"{key}_period")
    back = 0
    if lookback:
        with cols[3]:
            back = st.selectbox("History", options=lookback, index=lookback.index(lookback_default),
                                format_func=lambda n: "Sirf yahi period" if n == 0 else f"+{n} pichle period",
                                key=f"{key}_lb")
    with cols[-1]:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Load", key=f"{key}_refresh", width='stretch'):
            st.cache_data.clear()
            st.rerun()
    start, end = _get_date_range(year, month, period)
    d1 = _half_start(year, month, period, back) if back else str(start.date())
    d2 = str(end.date())
    label = f"{date(2000, month, 1).strftime('%B')} {year} ({period})"
    if back:
        label += f" · baseline ke liye {back} pichle period ({d1} se)"
    return d1, d2, label
