from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st
from src.ui.home_base_layout import home_layout, image_backgroung
from src.config.vehicles import all_buses, page_state
from src.database.db import get_recent_entry_dates
from src.database.auth import (
    is_admin_or_manager, get_product_access_flags, get_maintenance_access,
    get_bus_report_access, get_accessible_vehicles, get_current_role, perform_logout,
)

_IST = ZoneInfo("Asia/Kolkata")
_DAYS = 7


def _go(state: str):
    st.session_state['login_state'] = state
    st.rerun()


def missing_days(have_dates: set, today) -> list:
    """Pichhle 7 poore din (aaj ko chhod kar) jinki entry nahi hai — naye se purane."""
    days = [str(today - timedelta(days=i)) for i in range(1, _DAYS + 1)]
    return [d for d in days if d not in have_dates]


def _entry_status():
    """Home ka 'Entry status' — har bus ke pichhle 7 din me kitne din ki entry baaki hai."""
    buses = tuple(b for b in all_buses() if b in (get_accessible_vehicles() or []))
    if not buses:
        return
    today = datetime.now(_IST).date()
    try:
        df = get_recent_entry_dates(buses, str(today - timedelta(days=_DAYS)))
    except Exception:
        return   # dashboard optional hai — fail hone par home ka baaki hissa chalta rahe
    have = {b: set(df.loc[df["bus_number"] == b, "date"].astype(str).str[:10]) for b in buses}
    gaps = {b: missing_days(have[b], today) for b in buses}

    st.subheader("Entry status", help=f"Pichhle {_DAYS} din (aaj chhod kar) — jis din ka record save nahi hua wo 'baaki' hai")
    cols = st.columns(len(buses))
    for col, b in zip(cols, buses):
        n = len(gaps[b])
        icon, color, text = (("✅", "#69F0AE", "Complete") if n == 0 else
                             ("⚠️", "#FFD97A", f"{n} din baaki") if n <= 2 else
                             ("🚨", "#FF8A80", f"{n} din baaki"))
        last = max(have[b]) if have[b] else "—"
        col.markdown(
            f"<div style='background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.2);"
            f"border-radius:16px;padding:12px 14px;'>"
            f"<div style='font-size:.85rem;opacity:.8;'>🚌 {b}</div>"
            f"<div style='font-size:1.05rem;font-weight:600;color:{color};'>{icon} {text}</div>"
            f"<div style='font-size:.75rem;opacity:.7;'>Last entry: {last}</div></div>",
            unsafe_allow_html=True)

    pending = [b for b in buses if gaps[b]]
    if pending:
        st.caption("Seedha entry bharo:")
        bcols = st.columns(min(len(pending), 5))
        for col, b in zip(bcols, pending):
            if col.button(f"{b}", key=f"home_fill_{b}", icon=":material/edit_note:", width='stretch'):
                _go(page_state(b))


def home_page():
    home_layout()
    image_backgroung(overlay_color="rgba(36, 27, 78, 0.72)")  # Deep Indigo tint

    # ── Top bar: welcome + user + logout (sidebar na khule tab bhi logout yahin se mil jaye) ──
    left, right = st.columns([5, 1], vertical_alignment="center")
    with left:
        st.header("Welcome to Vehicle Records")
        user = st.session_state.get("user")
        st.caption(f"{getattr(user, 'email', '')} · {(get_current_role() or '').upper()}")
    with right:
        if st.button("Logout", key="home_logout", icon=":material/logout:", width='stretch'):
            perform_logout()

    # ── Tiles ──
    if is_admin_or_manager():
        show_products = True
    else:
        show_products = get_product_access_flags().get("products_access", False)
    br = get_bus_report_access()

    core = [
        ("Vehicle Records", ":material/article:",    'vehicle_record', 'btn1', True),
        ("Driver Records",  ":material/badge:",      'driver_record',  'btn2', True),
        ("Expenses",        ":material/payments:",   'expenses',       'btn3', True),
    ]
    more = [
        ("Access Manager",      ":material/group:",        'access_manager', 'btn_access_mgr',  is_admin_or_manager()),
        ("Products Manager",    ":material/inventory_2:",  'products',       'btn_products',    show_products),
        ("Maintenance Manager", ":material/build:",        'maintenance',    'btn_maintenance', get_maintenance_access()),
        ("Bus Report",          ":material/directions_bus:", 'bus_report',   'btn_bus_report',  br),
        ("Bus Ledger",          ":material/menu_book:",    'bus_ledger',     'btn_bus_ledger',  br),
        ("Analytics",           ":material/analytics:",    'analytics',      'btn_analytics',   is_admin_or_manager()),
        ("ML Hub",              ":material/model_training:", 'ml_hub',       'btn_ml_hub',      is_admin_or_manager()),
        ("AI Analyst",          ":material/psychology:",   'ai_analyst',     'btn_ai_analyst',  True),
    ]

    def grid(items, kind):
        items = [t for t in items if t[4]]
        for i in range(0, len(items), 3):
            cols = st.columns(3, gap='small')
            for col, (label, icon, state, key, _) in zip(cols, items[i:i + 3]):
                with col:
                    if st.button(label, type=kind, key=key, width='stretch',
                                 icon=icon, icon_position='right'):
                        _go(state)

    st.subheader("Daily work")
    grid(core, 'secondary')
    st.subheader("Manage & analyze")
    grid(more, 'primary')

    # Entry status sabse neeche — tiles pehle, status baad me
    st.divider()
    _entry_status()

    st.markdown(
        "<div style='text-align:center;color:white;opacity:.75;font-size:.85rem;margin:2.5rem 0 1rem;'>"
        "Created with ❤️ by Dev-developer69</div>", unsafe_allow_html=True)
