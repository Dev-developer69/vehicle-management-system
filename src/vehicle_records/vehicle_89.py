import streamlit as st
from src.ui.excel_format import editable_grid, expenses, driver_salary, diesel_view
from src.ui.bento_ui import bento_layout, title_tile


def _header(label: str, title: str, back_target: str):
    c_title, c_home, c_back = st.columns([6, 3, 3])
    with c_title:
        title_tile(label, title)
    with c_home:
        if st.button('Home', key='nav_home', type='secondary', width='stretch',
                     icon=':material/home:', shortcut='control+backspace'):
            st.session_state['login_state'] = None
            st.rerun()
    with c_back:
        if st.button('Back', key='nav_back', type='primary', width='stretch',
                     icon=':material/arrow_back:', shortcut='control+enter'):
            st.session_state['login_state'] = back_target
            st.rerun()


def page_7389():
    bento_layout()
    _header("Vehicle records", "Bus 7389", 'vehicle_record')
    with st.container(border=True):
        editable_grid(bus_number='7389')


def expense_7389():
    bento_layout()
    _header("Expense page", "Bus 7389", 'expenses')

    if 'expense_tab' not in st.session_state:
        st.session_state['expense_tab'] = None

    tabs = [
        ('vehicle', 'Vehicle Expense', ':material/receipt_long:',     5),
        ('driver',  'Driver Salary',   ':material/person:',            4),
        ('diesel',  'Diesel View',     ':material/local_gas_station:', 3),
    ]
    cols = st.columns([t[3] for t in tabs])
    for col, (key, label, icon, _) in zip(cols, tabs):
        with col:
            active = st.session_state['expense_tab'] == key
            if st.button(label, key=f"tile_{key}", icon=icon, width='stretch',
                         type='primary' if active else 'secondary'):
                st.session_state['expense_tab'] = key
                st.rerun()

    if st.session_state['expense_tab']:
        with st.container(border=True):
            if st.session_state['expense_tab'] == 'vehicle':
                expenses(bus_number='7389')
            elif st.session_state['expense_tab'] == 'driver':
                driver_salary(bus_number='7389')
            elif st.session_state['expense_tab'] == 'diesel':
                diesel_view(bus_number='7389')
