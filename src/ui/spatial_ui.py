import streamlit as st

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Outfit:wght@100..900&display=swap');

.stApp {
    background:
        radial-gradient(circle at 10% 8%,  rgba(124,58,237,.55) 0, transparent 38%),
        radial-gradient(circle at 92% 18%, rgba(6,182,212,.50) 0, transparent 40%),
        radial-gradient(circle at 80% 95%, rgba(244,114,182,.40) 0, transparent 42%),
        radial-gradient(circle at 5% 90%,  rgba(20,160,133,.45) 0, transparent 40%),
        __BASE__ !important;
    background-attachment: fixed !important;
    font-family: 'Outfit', sans-serif;
}
.stApp, .stApp p, .stApp span, .stApp label, .stApp li,
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 { color: #F4F7FF !important; }
h1, h2, h3, h4 { font-family: 'Outfit', sans-serif !important; font-weight: 500 !important; }
#MainMenu, header, [data-testid="stDecoration"] { display: none !important; }
.block-container { padding-top: 1.5rem !important; padding-bottom: 5rem !important; }

/* ---- glass material (Streamlit elements + custom classes) ---- */
[data-testid="stMetric"], [data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stExpander"], [data-testid="stForm"], [data-testid="stAlert"],
[data-testid="stPlotlyChart"], [data-testid="stDataFrame"],
.sp-card, .sp-banner, .sp-insight, .sp-footer,
.stTabs [data-baseweb="tab-list"] {
    background: linear-gradient(135deg, rgba(var(--tint,255,255,255),.20), rgba(var(--tint,255,255,255),.05)) !important;
    backdrop-filter: blur(28px) saturate(170%);
    -webkit-backdrop-filter: blur(28px) saturate(170%);
    border: 1px solid rgba(255,255,255,.22) !important;
    border-radius: 24px !important;
    box-shadow: 0 18px 44px rgba(0,0,0,.32), inset 0 1px 0 rgba(255,255,255,.5) !important;
    transition: transform .35s cubic-bezier(.2,.8,.2,1), box-shadow .35s;
}
[data-testid="stMetric"] { padding: 14px 18px; }
[data-testid="stPlotlyChart"], [data-testid="stDataFrame"] { padding: 10px; overflow: hidden; }
[data-testid="stMetric"]:hover, [data-testid="stPlotlyChart"]:hover, .sp-card:hover {
    transform: translateY(-4px);
    box-shadow: 0 26px 60px rgba(0,0,0,.4), inset 0 1px 0 rgba(255,255,255,.6) !important;
}

/* ---- custom blocks ---- */
.sp-card   { padding: 16px; text-align: center; }
.sp-banner { padding: 12px 18px; --tint: 255,179,71; font-size: .9rem; margin-bottom: 10px; }
.sp-insight{ padding: 12px 16px; margin-top: 8px; font-size: .85rem; white-space: pre-line; }
.sp-footer { position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
             padding: 8px 18px; border-radius: 999px !important; font-size: .85rem; z-index: 99; }

/* ---- buttons ---- */
button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] {
    backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
    border: 1px solid rgba(255,255,255,.3) !important;
    border-radius: 999px !important; color: #fff !important; padding: 6px 16px !important;
    box-shadow: inset 0 1px 0 rgba(255,255,255,.45), 0 8px 20px rgba(0,0,0,.25) !important;
    transition: all .3s cubic-bezier(.2,.8,.2,1) !important;
}
button[kind="primary"]   { background: rgba(155,89,182,.50) !important; }
button[kind="secondary"] { background: rgba(88,101,242,.50) !important; }
button[kind="tertiary"]  { background: rgba(45,106,79,.60) !important; }
button[kind="primary"]:hover, button[kind="secondary"]:hover, button[kind="tertiary"]:hover {
    transform: translateY(-3px) scale(1.02) !important;
    filter: brightness(1.25); border-color: rgba(255,255,255,.55) !important;
}

/* ---- inputs ---- */
div[data-baseweb="input"], div[data-baseweb="select"] > div, div[data-baseweb="textarea"] {
    background: rgba(255,255,255,.08) !important;
    border: 1px solid rgba(255,255,255,.2) !important;
    border-radius: 14px !important;
}

/* ---- floating pill tabs ---- */
.stTabs [data-baseweb="tab-list"] { padding: 5px; gap: 4px; border-radius: 999px !important; width: fit-content; max-width: 100%; overflow-x: auto; }
.stTabs [aria-selected="true"] { background: rgba(255,255,255,.24); border-radius: 999px;
                                 box-shadow: inset 0 1px 0 rgba(255,255,255,.5); }
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"] { display: none; }
</style>
"""


def spatial_layout(base: str = "#1B3B6F"):
    st.markdown(_CSS.replace("__BASE__", base), unsafe_allow_html=True)
