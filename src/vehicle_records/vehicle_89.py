import streamlit as st
from src.ui.excel_format import editable_grid, expenses, driver_salary, diesel_view
from src.ui.minimalist_ui import minimalist_layout


def _nav_buttons(back_target: str):
    col1, col2 = st.columns(2)
    with col1:
        if st.button('Home page', type='secondary', width='stretch',
                     icon=':material/home:', shortcut='control+backspace'):
            st.session_state['login_state'] = None
            st.rerun()
    with col2:
        if st.button('Back page', type='primary', width='stretch',
                     icon=':material/arrow_back:', shortcut='control+enter'):
            st.session_state['login_state'] = back_target
            st.rerun()


def page_7389():
    minimalist_layout()
    _nav_buttons('vehicle_record')
    editable_grid(bus_number='7389')


def expense_7389():
    minimalist_layout()
    st.header("Expense 7389", text_alignment='center')
    _nav_buttons('expenses')

    if 'expense_tab' not in st.session_state:
        st.session_state['expense_tab'] = None

    tabs = [
        ('vehicle', 'Vehicle Expense', ':material/receipt_long:'),
        ('driver',  'Driver Salary',   ':material/person:'),
        ('diesel',  'Diesel View',     ':material/local_gas_station:'),
    ]
    cols = st.columns(len(tabs))
    for col, (key, label, icon) in zip(cols, tabs):
        with col:
            active = st.session_state['expense_tab'] == key
            if st.button(label, key=f"exp_tab_{key}", icon=icon, width='stretch',
                         type='primary' if active else 'secondary'):
                st.session_state['expense_tab'] = key
                st.rerun()

    st.divider()

    if st.session_state['expense_tab'] == 'vehicle':
        expenses(bus_number='7389')
    elif st.session_state['expense_tab'] == 'driver':
        driver_salary(bus_number='7389')
    elif st.session_state['expense_tab'] == 'diesel':
        diesel_view(bus_number='7389')
