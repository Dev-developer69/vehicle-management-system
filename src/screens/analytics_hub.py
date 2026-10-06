"""
Analytics hub — saare analytics pages ek jagah (button list).
Rakho: src/screens/analytics_hub.py
"""
import streamlit as st

# (label, button key, login_state)
ANALYTICS_BUTTONS = [
    ("📉 KM Loss Analysis", "hub_km_loss", "km_loss"),
    ("💰 Profit per Bus", "hub_profit_bus", "profit_bus"),
    ("⛽ Mileage Drop Alert", "hub_mileage_alert", "mileage_alert"),
    ("🧑‍✈️ Staff Scorecard", "hub_staff_score", "staff_score"),
]


def render():
    if st.button("⬅ Back", key="back_analytics_hub"):
        st.session_state["login_state"] = None
        st.rerun()
    st.title("📊 Analytics")
    st.caption("Kaunsa report dekhna hai?")
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        for label, key, state in ANALYTICS_BUTTONS:
            if st.button(label, type="primary", key=key, width="stretch"):
                st.session_state["login_state"] = state
                st.rerun()
