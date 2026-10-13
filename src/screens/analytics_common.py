"""
Shared helpers: profit_per_bus.py, mileage_alert.py, staff_scorecard.py, km_loss_analysis.py sab isi se data/helpers lete hain.
Rakho: src/screens/analytics_common.py

Saare queries batch mein hote hain (bus-wise loop nahi) aur 1000-row limit se bachne ke liye paginate hote hain.
"""
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src.database.config import supabase

HOME_STATE = "analytics"  # Back button analytics hub pe jaata hai
DEFAULT_SCHED = 466
_JUNK = {"", "none", "no", "test", "nan"}


def clean_name(val) -> str:
    s = str(val or "").strip()
    return "" if s.lower() in _JUNK else s.title()


# ───────────── Supabase helpers ─────────────

def fetch_all(q, page: int = 1000) -> list:
    """Supabase ke 1000-row limit ko paginate karke saari rows laata hai. q pe pehle se order lagao."""
    out, i = [], 0
    while True:
        r = q.range(i, i + page - 1).execute().data or []
        out += r
        if len(r) < page:
            return out
        i += page


def fetch_rows(table: str, cols: str, buses, d1: str | None = None, d2: str | None = None,
               date_col: str = "date") -> list:
    q = supabase.table(table).select(cols).in_("bus_number", list(buses))
    if d1:
        q = q.gte(date_col, d1)
    if d2:
        q = q.lte(date_col, d2)
    return fetch_all(q.order(date_col).order("id"))


@st.cache_data(ttl=600, show_spinner=False)
def all_buses() -> list:
    try:
        rows = fetch_all(supabase.table("vehicle_scheduled_km").select("bus_number").order("bus_number"))
        buses = sorted({r["bus_number"] for r in rows})
        if buses:
            return buses
    except Exception:
        pass
    rows = fetch_all(supabase.table("vehicle_records").select("bus_number").order("id"))
    return sorted({r["bus_number"] for r in rows})


# ───────────── Data loaders (cached, batch) ─────────────

_COLS = ["Bus", "Date", "Status", "Driver", "Conductor", "Sched", "Actual",
         "Diesel", "DieselKM", "Income", "Pending"]
_REC_MAP = {"bus_number": "Bus", "date": "Date", "status": "Status", "driver_name": "Driver Name",
            "conductor_name": "Conductor Name", "scheduled_km": "Scheduled KM", "actual_km": "Actual KM",
            "diesel": "Diesel", "diesel_km": "Diesel KM", "income": "Income"}


@st.cache_data(ttl=300, show_spinner="Data load ho raha hai...")
def load_records(buses: tuple, d1: str, d2: str) -> pd.DataFrame:
    rows = fetch_rows("vehicle_records", ",".join(_REC_MAP), buses, d1, d2)
    if not rows:
        return pd.DataFrame(columns=_COLS)
    df = pd.DataFrame(rows).rename(columns=_REC_MAP)
    df = df.reindex(columns=list(_REC_MAP.values()))
    df["Date"] = pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d")
    df["Status"] = df["Status"].fillna("Present")
    for c in ["Scheduled KM", "Actual KM", "Income", "Diesel", "Diesel KM"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    sk = fetch_all(supabase.table("vehicle_scheduled_km").select("bus_number,scheduled_km")
                   .in_("bus_number", list(buses)).order("bus_number"))
    default_sched = {r["bus_number"]: int(r["scheduled_km"] or DEFAULT_SCHED) for r in sk}

    on_leave = df["Status"] == "On Leave"
    df["Pending"] = (~on_leave) & df["Actual KM"].isna()      # entry baaki
    df["Actual"] = df["Actual KM"].fillna(0)
    sched = df["Scheduled KM"].fillna(0)
    df["Sched"] = sched.where(sched > 0, df["Bus"].map(default_sched).fillna(DEFAULT_SCHED))
    df["Driver"] = df["Driver Name"].map(clean_name)
    df["Conductor"] = df["Conductor Name"].map(clean_name)
    df["DieselKM"] = df["Diesel KM"]
    return df[_COLS].reset_index(drop=True)


_SPLIT_MAP = {"date": "Date",
              "driver_1": "Driver 1", "driver_1_km": "Driver 1 KM",
              "driver_2": "Driver 2", "driver_2_km": "Driver 2 KM",
              "conductor_1": "Conductor 1", "conductor_1_km": "Conductor 1 KM",
              "conductor_2": "Conductor 2", "conductor_2_km": "Conductor 2 KM"}


@st.cache_data(ttl=300, show_spinner=False)
def load_splits(buses: tuple, d1: str, d2: str) -> pd.DataFrame:
    """Split-duty entries (get_duty_splits jaisa format) + 'Bus' column."""
    cols = ["Bus"] + list(_SPLIT_MAP.values())
    rows = fetch_rows("vehicle_duty_splits", "*", buses, d1, d2)
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows).rename(columns={**_SPLIT_MAP, "bus_number": "Bus"})
    return df.reindex(columns=cols)


@st.cache_data(ttl=300, show_spinner=False)
def load_rates() -> dict:
    """{(bus, driver_lower): rate}. Bus 'ALL' = sab vehicles ka fallback rate."""
    rows = fetch_all(supabase.table("driver_salary_rates").select("bus_number,driver_name,rate")
                     .order("bus_number").order("driver_name"))
    return {(r["bus_number"], (r["driver_name"] or "").strip().lower()): float(r["rate"] or 0) for r in rows}


def rate_for(rates: dict, bus: str, name: str) -> float:
    k = (name or "").strip().lower()
    return rates.get((bus, k), rates.get(("ALL", k), 0.0))


@st.cache_data(ttl=300, show_spinner=False)
def load_maintenance(buses: tuple) -> pd.DataFrame:
    cols = ["Bus", "Date", "Service Type"]
    rows = fetch_all(supabase.table("maintenance_records").select("bus_number,record_date,service_type")
                     .in_("bus_number", list(buses)).order("record_date").order("id"))
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows).rename(columns={"bus_number": "Bus", "record_date": "Date",
                                            "service_type": "Service Type"})
    df["Date"] = df["Date"].astype(str).str[:10]
    return df[cols]


# ───────────── UI helpers ─────────────

_CSS = """
<style>
.an-banner{background:linear-gradient(135deg,#4f46e5 0%,#7c3aed 55%,#c026d3 100%);padding:22px 28px;
  border-radius:18px;margin:6px 0 18px;box-shadow:0 8px 24px rgba(79,70,229,.35)}
.an-banner h1{color:#fff;margin:0;padding:0;font-size:1.9rem}
.an-banner p{color:rgba(255,255,255,.88);margin:4px 0 0;font-size:.95rem}
.an-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:6px 0 14px}
.an-kpi{border-radius:16px;padding:16px 18px;background:rgba(124,58,237,.10);
  border:1px solid rgba(124,58,237,.30);border-left:5px solid var(--c,#7c3aed)}
.an-kpi .l{font-size:.78rem;opacity:.75;text-transform:uppercase;letter-spacing:.06em}
.an-kpi .v{font-size:1.65rem;font-weight:700;line-height:1.3;color:var(--c,inherit)}
.an-kpi .s{font-size:.8rem;opacity:.7}
.an-card{border-radius:18px;padding:20px 22px 12px;margin-top:8px;background:rgba(124,58,237,.12);
  border:1px solid rgba(124,58,237,.35);border-top:5px solid var(--c,#7c3aed);min-height:112px}
.an-card .t{font-size:1.25rem;font-weight:700}
.an-card .d{font-size:.88rem;opacity:.75;margin-top:4px}
[data-testid="stMain"] h3{border-left:5px solid #7c3aed;padding-left:12px;margin-top:1.4rem}
[data-testid="stDataFrame"]{border-radius:14px;overflow:hidden}
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def banner(title: str, subtitle: str = "") -> None:
    st.markdown(f'<div class="an-banner"><h1>{title}</h1><p>{subtitle}</p></div>', unsafe_allow_html=True)


def kpi_cards(items) -> None:
    """items = [(label, value, sub, color_hex), ...]"""
    html = "".join(
        f'<div class="an-kpi" style="--c:{c}"><div class="l">{l}</div><div class="v">{v}</div>'
        f'<div class="s">{sub}</div></div>' for l, v, sub, c in items)
    st.markdown(f'<div class="an-kpis">{html}</div>', unsafe_allow_html=True)


def header(title: str, subtitle: str = "") -> None:
    inject_css()
    if st.button("⬅ Back", key=f"back_{title}"):
        st.session_state["login_state"] = HOME_STATE
        st.rerun()
    banner(title, subtitle)


def filters(default_days: int, key: str):
    """Returns (d1, d2, buses) — buses khaali ho to page ko return kar dena chahiye."""
    buses_all = all_buses()
    today = date.today()
    c1, c2, c3, c4 = st.columns([2, 2, 3, 1])
    start = c1.date_input("From", today - timedelta(days=default_days), key=f"{key}_from")
    end = c2.date_input("To", today, key=f"{key}_to")
    buses = c3.multiselect("Buses", buses_all, default=buses_all, key=f"{key}_buses")
    c4.write("")
    if c4.button("🔄", key=f"{key}_refresh", help="Fresh data load karo"):
        st.cache_data.clear()
        st.rerun()
    if not buses or start > end:
        st.info("Bus chuno aur sahi date range do.")
        return str(start), str(end), []
    return str(start), str(end), buses


# ───────────── KM Loss page ke helpers ─────────────

def good() -> str: return "#16a34a"
def bad() -> str:  return "#dc2626"
def warn() -> str: return "#f59e0b"


def money(x, decimals: int = 0) -> str:
    try:
        return f"₹{float(x):,.{decimals}f}"
    except (TypeError, ValueError):
        return "-"


def signed(x, decimals: int = 0) -> str:
    try:
        x = float(x)
        return f"{'+' if x > 0 else ''}{x:,.{decimals}f}"
    except (TypeError, ValueError):
        return "-"


def page_header(section: str, title: str, subtitle: str = "") -> None:
    """Back button + banner (header() ko hi use karta hai)."""
    header(title, subtitle)


def period_filter(key: str):
    """Returns (d1, d2, label) — dates 'YYYY-MM-DD' strings."""
    today = date.today()
    choice = st.radio("Period", ["This Month", "Last Month", "Last 7 Days", "Last 30 Days", "Custom"],
                      horizontal=True, key=f"{key}_period")
    if choice == "This Month":
        d1, d2 = today.replace(day=1), today
    elif choice == "Last Month":
        d2 = today.replace(day=1) - timedelta(days=1)
        d1 = d2.replace(day=1)
    elif choice == "Last 7 Days":
        d1, d2 = today - timedelta(days=6), today
    elif choice == "Last 30 Days":
        d1, d2 = today - timedelta(days=29), today
    else:
        c1, c2 = st.columns(2)
        d1 = c1.date_input("From", today.replace(day=1), key=f"{key}_from")
        d2 = c2.date_input("To", today, key=f"{key}_to")
    return str(d1), str(d2), f"{choice}: {d1} → {d2}"


def plot(fig, key: str, xtype: str | None = None) -> None:
    fig.update_layout(margin=dict(l=10, r=10, t=30, b=10), height=380)
    if xtype:
        fig.update_xaxes(type=xtype)
    st.plotly_chart(fig, width="stretch", key=key)


def table(df: pd.DataFrame, formats: dict | None = None) -> None:
    fm = {k: v for k, v in (formats or {}).items() if k in df.columns}
    st.dataframe(df.style.format(fm, na_rep="-"), hide_index=True, width="stretch")
