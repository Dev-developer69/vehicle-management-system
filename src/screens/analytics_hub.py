"""
Analytics hub — saare analytics pages ek jagah (card grid).
Rakho: src/screens/analytics_hub.py
"""
import streamlit as st

from src.ui.analytics_ui import page_header, c, rgb

# (icon+title, description, button key, login_state, dark color, light color)
CARDS = [
    ("📊 Fleet Dashboard", "Sab buses ka KPI, KM, mileage, income — ek jagah", "hub_fleet_dash", "fleet_dash", "#60A5FA", "#2563EB"),
    ("📉 KM Loss Analysis", "KM kahan aur kyu gira — reasons ke saath", "hub_km_loss", "km_loss", "#F87171", "#DC2626"),
    ("💰 Profit per Bus", "Kis bus mein paisa bana, kis mein nahi, aur kyu", "hub_profit_bus", "profit_bus", "#34D399", "#16A34A"),
    ("⛽ Mileage Drop Alert", "Mileage girawat — driver ka asar ya maintenance?", "hub_mileage_alert", "mileage_alert", "#FFB347", "#d97706"),
    ("🧑‍✈️ Staff Scorecard", "Driver/Conductor ranking: income, KM, mileage, absence", "hub_staff_score", "staff_score", "#7B8CFF", "#4f46e5"),
    ("🤖 ML Hub", "Saare ML models, forecast, anomalies aur accuracy — ek jagah", "hub_ml_hub", "ml_hub", "#C084FC", "#9333EA"),
]


def render():
    # Hub ka Back pehle Home hi jaata tha, isliye yahan sirf Home button (back_target=None)
    page_header("Analytics", "📊 Analytics", "Kaunsa report dekhna hai? Card chuno", back_target=None)
    for i in range(0, len(CARDS), 2):
        cols = st.columns(2, gap="medium")
        for col, (title, desc, key, state, dark_c, light_c) in zip(cols, CARDS[i:i + 2]):
            with col:
                acc = c(dark_c, light_c)
                st.markdown(
                    f"<div class='sp-card' style='--tint:{rgb(acc)};--a1:.26;--a2:.05;text-align:left;"
                    f"border-color:{acc}73 !important;min-height:112px;'>"
                    f"<div style='font-size:1.2rem;font-weight:600;'>{title}</div>"
                    f"<div style='font-size:.88rem;opacity:.75;margin-top:4px;'>{desc}</div></div>",
                    unsafe_allow_html=True,
                )
                if st.button("Open →", type="primary", key=key, width="stretch"):
                    st.session_state["login_state"] = state
                    st.rerun()
