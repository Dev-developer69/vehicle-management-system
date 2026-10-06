"""
Analytics hub — saare analytics pages ek jagah (card grid).
Rakho: src/screens/analytics_hub.py
"""
import streamlit as st

from src.screens.analytics_common import inject_css, banner

# (icon+title, description, button key, login_state, color)
CARDS = [
    ("📉 KM Loss Analysis", "KM kahan aur kyu gira — reasons ke saath", "hub_km_loss", "km_loss", "#ef4444"),
    ("💰 Profit per Bus", "Kis bus mein paisa bana, kis mein nahi, aur kyu", "hub_profit_bus", "profit_bus", "#16a34a"),
    ("⛽ Mileage Drop Alert", "Mileage girawat — driver ka asar ya maintenance?", "hub_mileage_alert", "mileage_alert", "#f59e0b"),
    ("🧑‍✈️ Staff Scorecard", "Driver/Conductor ranking: income, KM, mileage, absence", "hub_staff_score", "staff_score", "#4f46e5"),
]


def render():
    inject_css()
    if st.button("⬅ Back", key="back_analytics_hub"):
        st.session_state["login_state"] = None
        st.rerun()
    banner("📊 Analytics", "Kaunsa report dekhna hai? Card chuno")
    for i in range(0, len(CARDS), 2):
        cols = st.columns(2, gap="medium")
        for col, (title, desc, key, state, color) in zip(cols, CARDS[i:i + 2]):
            with col:
                st.markdown(f'<div class="an-card" style="--c:{color}"><div class="t">{title}</div>'
                            f'<div class="d">{desc}</div></div>', unsafe_allow_html=True)
                if st.button("Open →", type="primary", key=key, width="stretch"):
                    st.session_state["login_state"] = state
                    st.rerun()
