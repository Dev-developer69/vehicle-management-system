import streamlit as st
from src.database.config import supabase
from src.ui.home_base_layout import home_layout, image_backgroung
from src.database.auth import (
    is_admin_or_manager, get_product_access_flags, get_maintenance_access,
    get_bus_report_access,
)

def home_page():
    st.header("Welcome to Vehicle Records")
    home_layout()
    image_backgroung(overlay_color="rgba(36, 27, 78, 0.72)")  # Deep Indigo tint
    st.text('Choose one')
    col1, col2, col3 = st.columns(3, gap='small')
    with col1:
        if st.button("Vehicle Records", type='secondary', key='btn1', width='stretch',
                     icon=':material/article:', icon_position='right'):
            st.session_state['login_state'] = 'vehicle_record'
            st.rerun()
    with col2:
        if st.button("Driver Records", type='secondary', key='btn2', width='stretch',
                     icon=':material/bus_railway:', icon_position='right'):
            st.session_state['login_state'] = 'driver_record'
            st.rerun()
    with col3:
        if st.button("Expenses", type='secondary', key='btn3', width='stretch',
                     icon=':material/payments:', icon_position='right'):
            st.session_state['login_state'] = 'expenses'
            st.rerun()
    st.divider()
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        if is_admin_or_manager():
            if st.button("👥 Access Manager", type='primary', key='btn_access_mgr', width='stretch'):
                st.session_state['login_state'] = 'access_manager'
                st.rerun()

        if is_admin_or_manager():
            show_products = True
        else:
            flags = get_product_access_flags()
            show_products = flags.get("products_access", False)
        if show_products:
            if st.button("📦 Products Manager", type='primary', key='btn_products', width='stretch'):
                st.session_state['login_state'] = 'products'
                st.rerun()
        # ✅ Maintenance Manager — Products Manager jaisa hi access pattern, alag button
        if get_maintenance_access():
            if st.button("🔧 Maintenance Manager", type='primary', key='btn_maintenance', width='stretch'):
                st.session_state['login_state'] = 'maintenance'
                st.rerun()

        if get_bus_report_access():
            if st.button("🚌 Bus Report", type='primary', key='btn_bus_report', width='stretch'):
                st.session_state['login_state'] = 'bus_report'
                st.rerun()
            # ✅ NEW — Bus Ledger (Bus Report jaisa hi access flag)
            if st.button("📒 Bus Ledger", type='primary', key='btn_bus_ledger', width='stretch'):
                st.session_state['login_state'] = 'bus_ledger'
                st.rerun()

        # ✅ NEW — Analytics hub (KM Loss, Profit, Mileage, Staff Scorecard) — sirf admin/manager
        if is_admin_or_manager():
            if st.button("📊 Analytics", type='primary', key='btn_analytics', width='stretch'):
                st.session_state['login_state'] = 'analytics'
                st.rerun()

        # ✅ NEW — AI Analyst (digest + agent). Sabko dikhta hai; view-only ko income data nahi milta.
        if st.button("🧠 AI Analyst", type='primary', key='btn_ai_analyst', width='stretch'):
            st.session_state['login_state'] = 'ai_analyst'
            st.rerun()

    st.markdown("""
        <div style='position:fixed;bottom:20px;width:100%;text-align:center;color:white;font-size:0.9rem;'>
            <p>Created with ❤️ by Dev-developer69</p>
        </div>
    """, unsafe_allow_html=True)
