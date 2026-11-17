import streamlit as st
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

st.set_page_config(
    page_title="Vehicle Management",
    page_icon="🚌",
    layout="wide",
  #  initial_sidebar_state="expanded"
)

#from src.screens.home_page import home_page
from src.screens.driver_records import driver_records
from src.screens.expanses import expenses
from src.screens.vehicle_records import vehicle_records
from src.screens.access_manager import access_manager_page
from src.screens.maintenance_manager import maintenance_page
from src.vehicle_records.vehicle_0303 import page_0303, expense_0303
from src.vehicle_records.vehicle_31 import page_3131, expense_3131
from src.vehicle_records.vehicle_89 import page_7389, expense_7389
from src.vehicle_records.vehicle_50 import page_2350, expense_2350
from src.vehicle_records.vehicle_at7389 import page_AT7389, expense_AT7389
from src.screens.products_manager import products_page
from src.screens.chat_assistant import chat_assistant_dialog
from src.screens.ai_analyst import ai_analyst_page  # ✅ NEW — AI Analyst (digest + agent)
from src.screens.bus_report import bus_report_view
from src.screens.bus_ledger import bus_ledger_view  # ✅ NEW — Bus Ledger
from src.screens.km_loss_analysis import render as km_loss_page  # ✅ NEW — KM Loss Analysis
from src.screens.profit_per_bus import render as profit_bus_page  # ✅ NEW — Profit per Bus
from src.screens.mileage_alert import render as mileage_alert_page  # ✅ NEW — Mileage Drop Alert
from src.screens.staff_scorecard import render as staff_scorecard_page  # ✅ NEW — Staff Scorecard
from src.screens.fleet_dashboard import render as fleet_dash_page  # ✅ NEW — Fleet Dashboard
from src.screens.analytics_hub import render as analytics_hub_page  # ✅ NEW — Analytics hub
from src.database.auth import (
    login_page, is_logged_in, get_current_role,
    get_accessible_vehicles, is_admin_or_manager,
    get_maintenance_access,
    get_bus_report_access,  # ✅ NEW — Bus Report access flag (user_roles)
    is_view_only,  # ✅ NEW — view-only user (paisa wale parts + edit band)
    restore_session_from_cookie, perform_logout,  # ✅ NEW — persistent login
    persist_session_end_of_run,  # ✅ NEW — run ke end me rotated refresh token DB me save
)
from src.database.config import supabase
from src.screens.home_page import home_page
from src.ui.fx import inject_fx  # ✅ NEW — CSS animations (buttons, progress, loader, toggle, metrics...)

def inject_sidebar_shortcut():
    st.markdown("""
        <script>
        document.addEventListener('keydown', function(e) {
            if (e.ctrlKey && e.code === 'Space') {
                e.preventDefault();
                const btn = window.parent.document.querySelector('[data-testid="collapsedControl"]') ||
                            window.parent.document.querySelector('[data-testid="baseButton-headerNoPadding"]');
                if (btn) btn.click();
            }
        });
        </script>
    """, unsafe_allow_html=True)

def render_sidebar():
    with st.sidebar:
        user = st.session_state.get("user")
        role = get_current_role()
        role_emoji = {"admin": "👑", "manager": "🧑‍💼", "subordinate": "👤"}.get(role, "👤")
        st.markdown(f"{role_emoji} **{user.email if user else ''}**")
        st.markdown(f"`{role.upper()}`")
        st.divider()

        if st.button("🏠 Home", key="sb_home", use_container_width=True):
            st.session_state['login_state'] = None
            st.rerun()

        if not is_view_only() and st.button("💬 Data Assistant", key="sb_chat_assistant", use_container_width=True):
            chat_assistant_dialog()

        # ✅ NEW — AI Analyst: har page se ek click me (view-only user ko income data nahi milta, analyst khud handle karta hai)
        if st.button("🧠 AI Analyst", key="sb_ai_analyst", use_container_width=True):
            st.session_state['login_state'] = 'ai_analyst'
            st.rerun()

        st.divider()
        # ✅ Cookie + DB session cleanup ab yahin ek jagah se hota hai
        # (src/database/auth.py:perform_logout) — pehle yahan alag se
        # supabase.auth.sign_out() + session_state clear duplicate tha.
        if st.button("🚪 Logout", key="sb_logout", use_container_width=True):
            perform_logout()


def inject_floating_chat_button():
    if is_view_only():   # Data Assistant income/bachat bata sakta hai — view-only user ko nahi
        return
    st.markdown("""
        <style>
        div.st-key-floating_chat_container {
            position: fixed;
            bottom: 24px;
            right: 24px;
            z-index: 9999;
            width: 58px;
        }
        div.st-key-floating_chat_container button {
            width: 58px;
            height: 58px;
            border-radius: 50% !important;
            background: linear-gradient(135deg, #FF9900, #E47911) !important;
            border: none !important;
            font-size: 24px !important;
            box-shadow: 0 6px 18px rgba(0,0,0,0.35);
            transition: transform 0.15s ease;
        }
        div.st-key-floating_chat_container button:hover {
            transform: scale(1.08);
        }
        </style>
    """, unsafe_allow_html=True)
    with st.container(key="floating_chat_container"):
        if st.button("💬", key="floating_chat_btn", help="Data Assistant"):
            chat_assistant_dialog()


# ✅ NEW — analytics pages (sirf admin/manager): login_state -> page function
ANALYTICS_PAGES = {
    'profit_bus': profit_bus_page,
    'mileage_alert': mileage_alert_page,
    'staff_score': staff_scorecard_page,
    'fleet_dash': fleet_dash_page,  # ✅ NEW — Fleet Dashboard
}

# ✅ Jo pages paisa (income/expense/salary/bachat) ke hain — view-only user ke liye band
FINANCE_ONLY_PAGES = {
    'expenses', 'bus_report', 'bus_ledger', 'access_manager', 'km_loss', 'analytics',
    *ANALYTICS_PAGES,  # ✅ profit_bus, mileage_alert, staff_score, fleet_dash
    '0303_E', '2350_E', '7389_E', '3131_E', 'AT7389_E',
}


def main():
    if 'login_state' not in st.session_state:
        st.session_state['login_state'] = None

    # ✅ Sabse pehle — agar browser cookie me valid session-token mila,
    # is_logged_in() check se PEHLE hi session_state["user"] restore ho
    # jaata hai, taaki page reload par login screen na dikhe.
    restore_session_from_cookie()

    # ✅ NEW — CSS animations (login page par bhi lagte hain). Pages ka apna theme CSS (bento_ui) baad me
    # inject hota hai, isliye fx sirf animation/transition deta hai — colors/layout ko nahi chhedta.
    inject_fx()

    if not is_logged_in():
        login_page()
        return

    # Sidebar har page pe
    render_sidebar()
    inject_sidebar_shortcut()
    inject_floating_chat_button()

    # ✅ View-only user: paisa wale pages direct open na ho sakein (button hide hone ke baad bhi)
    if is_view_only() and st.session_state['login_state'] in FINANCE_ONLY_PAGES:
        st.error("❌ Access denied..")
        return

    # ── Routing ──
    match st.session_state['login_state']:
        case 'access_manager':
            access_manager_page()
        case 'vehicle_record':
            vehicle_records()
        case 'driver_record':
            driver_records()
        case 'expenses':
            expenses()
        case 'page_0303':
            if '0303' in get_accessible_vehicles():
                page_0303()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case 'page_2350':
            if '2350' in get_accessible_vehicles():
                page_2350()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case 'page_7389':
            if '7389' in get_accessible_vehicles():
                page_7389()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case 'page_3131':
            if '3131' in get_accessible_vehicles():
                page_3131()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case 'page_AT7389':
            if 'AT7389' in get_accessible_vehicles():
                page_AT7389()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case 'AT7389_E':
            if 'AT7389' in get_accessible_vehicles():
                expense_AT7389()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case '3131_E':
            if '3131' in get_accessible_vehicles():
                expense_3131()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case '0303_E':
            if '0303' in get_accessible_vehicles():
                expense_0303()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case '7389_E':
            if '7389' in get_accessible_vehicles():
                expense_7389()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case '2350_E':
            if '2350' in get_accessible_vehicles():
                expense_2350()
            else:
                st.error("❌ You don't have access. Contact Admin.")
        case 'products':

            role = get_current_role()
            user = st.session_state.get("user")
            # admin/manager ko by default access
            if role in ('admin', 'manager'):
                products_page()
            else:
                # subordinate ke liye products_access check karo
                res = supabase.table("user_roles").select("products_access") \
                    .eq("user_id", user.id).execute()
                has_access = bool(res.data[0].get("products_access", False)) if res.data else False
                if has_access:
                    products_page()
                else:
                    st.error("❌ Access denied..")

        case 'maintenance':
            if get_maintenance_access():
                maintenance_page()
            else:
                st.error("❌ Access denied..")
        case 'bus_report':
            # ✅ pehle sirf is_admin_or_manager() tha — ab user_roles ka
            # bus report access flag bhi check hota hai (subordinate ke liye)
            if get_bus_report_access():
                bus_report_view()
            else:
                st.error("❌ Access denied..")
        case 'bus_ledger':
            # ✅ NEW — Bus Ledger: Bus Report jaisa hi access flag
            if get_bus_report_access():
                bus_ledger_view()
            else:
                st.error("❌ Access denied..")
        case 'ai_analyst':
            # ✅ NEW — AI Analyst: sabko khula. Kitna data dikhega ye ai_analyst.py khud tay karta hai
            # (sirf accessible buses; view-only ko income/expense/salary nahi). Sirf admin/manager tak
            # seemit karna ho to: `if is_admin_or_manager(): ... else: st.error(...)`
            ai_analyst_page()
        case 'km_loss':
            # ✅ NEW — sirf admin/manager (home page button jaisa hi rule)
            if is_admin_or_manager():
                km_loss_page()
            else:
                st.error("❌ Access denied..")
        case 'analytics':
            # ✅ NEW — hub: KM Loss + Profit + Mileage + Staff Scorecard + Fleet Dashboard (sirf admin/manager)
            if is_admin_or_manager():
                analytics_hub_page()
            else:
                st.error("❌ Access denied..")
        case page if page in ANALYTICS_PAGES:
            # ✅ NEW — Profit per Bus / Mileage Drop Alert / Staff Scorecard / Fleet Dashboard (sirf admin/manager)
            if is_admin_or_manager():
                ANALYTICS_PAGES[page]()
            else:
                st.error("❌ Access denied..")
        case None:
            home_page()

main()
persist_session_end_of_run()   # ✅ NEW — main() ke har exit (return) ke baad bhi chalta hai
