import streamlit as st
from src.ui.excel_format import editable_grid, expenses, driver_salary, diesel_view, fuel_label
from src.ui.bento_ui import bento_layout, title_tile

# Har bus ka apna theme — accent = glow + title dot (Quick Overview ke cards wala hi rang),
# bg = dark mode ka halka tinted base. Rang badalna ho to sirf yahin badlo.
BUS_THEME = {
    "0303":   {"accent": "#38BDF8", "bg": "#0C1624"},   # sky
    "2350":   {"accent": "#A78BFA", "bg": "#14112A"},   # violet
    "3131":   {"accent": "#F472B6", "bg": "#220F1C"},   # pink
    "7389":   {"accent": "#FFB347", "bg": "#1E160A"},   # amber
    "AT7389": {"accent": "#7B8CFF", "bg": "#101230"},   # indigo
}
_DEFAULT_THEME = {"accent": "#8FD6B0", "bg": "#0E1220"}


def _theme(bus_number: str) -> dict:
    return BUS_THEME.get(bus_number, _DEFAULT_THEME)


def _header(back_target: str, label: str = None, title: str = None):
    """Upar ek patli row: (optional) title + Home + Back. Title na do to sirf buttons."""
    c_title, c_home, c_back = st.columns([6, 3, 3], vertical_alignment="center")
    with c_title:
        if title:
            title_tile(label or "", title)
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


def render_vehicle_page(bus_number: str):
    t = _theme(bus_number)
    bento_layout(bg=t["bg"], accent=t["accent"])
    # editable_grid ki apni "Vehicle Records <bus>" heading hai — isliye yahan title nahi
    _header('vehicle_record')
    editable_grid(bus_number=bus_number)


def render_expense_page(bus_number: str):
    t = _theme(bus_number)
    bento_layout(bg=t["bg"], accent=t["accent"])
    acc = t["accent"]
    _header('expenses', "Expense page", f"<span style='color:{acc};'>●</span> Bus {bus_number}")

    if 'expense_tab' not in st.session_state:
        st.session_state['expense_tab'] = None

    tabs = [
        ('vehicle', 'Vehicle Expense',          ':material/receipt_long:'),
        ('driver',  'Driver Salary',            ':material/person:'),
        ('diesel',  f'{fuel_label(bus_number)} View', ':material/local_gas_station:'),
    ]
    cols = st.columns(len(tabs))
    for col, (key, label, icon) in zip(cols, tabs):
        with col:
            active = st.session_state['expense_tab'] == key
            if st.button(label, key=f"tile_{key}", icon=icon, width='stretch',
                         type='primary' if active else 'secondary'):
                st.session_state['expense_tab'] = key
                st.rerun()

    tab = st.session_state['expense_tab']
    if tab == 'vehicle':
        expenses(bus_number=bus_number)
    elif tab == 'driver':
        driver_salary(bus_number=bus_number)
    elif tab == 'diesel':
        diesel_view(bus_number=bus_number)
