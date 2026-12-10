import streamlit as st
import base64


def get_base64_image(image_path):
    with open(image_path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def image_backgroung(overlay_color="rgba(0, 0, 0, 0.45)"):
    # layout function ke BAAD call karo
    img_data = get_base64_image("cv-banner.jpg")
    st.markdown(f"""
    <style>
        .stApp {{
            background-image: url('data:image/jpeg;base64,{img_data}') !important;
            background-size: cover !important;
            background-position: center !important;
            background-repeat: no-repeat !important;
            background-attachment: fixed !important;
        }}
        .stApp::before {{
            content: ''; position: fixed; inset: 0;
            background: {overlay_color}; z-index: 0; pointer-events: none;
        }}
    </style>
    """, unsafe_allow_html=True)


_GLASS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Outfit:wght@100..900&display=swap');

.stApp {
    background:
        radial-gradient(circle at 12% 18%, rgba(124,58,237,.55) 0, transparent 40%),
        radial-gradient(circle at 88% 12%, rgba(6,182,212,.50) 0, transparent 40%),
        radial-gradient(circle at 70% 92%, rgba(244,114,182,.45) 0, transparent 45%),
        __BASE__ !important;
    background-attachment: fixed !important;
    overflow-y: auto !important;
}
.stApp, .stApp p, .stApp span, .stApp label, .stApp li,
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 {
    color: #F0F0F0 !important;
}
h1, h2, h3, h4 { font-family: 'Outfit', sans-serif !important; }
__EXTRA__

#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stAppDeployButton"] { display: none !important; }
/* header ko hide NAHI karte — sidebar ka open/close toggle isi ke andar hota hai */
header[data-testid="stHeader"] { background: transparent !important; box-shadow: none !important; }
[data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"], [data-testid="stExpandSidebarButton"] {
    display: flex !important; visibility: visible !important; z-index: 999991 !important; }
.block-container { padding-top: 1.5rem !important; max-height: none !important; }

/* glass surfaces */
[data-testid="stSidebar"],
[data-testid="stMetric"],
[data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stExpander"],
[data-testid="stForm"],
[data-testid="stDataFrame"],
[data-testid="stAlert"],
.stTabs [data-baseweb="tab-list"] {
    background: rgba(255,255,255,.08) !important;
    backdrop-filter: blur(18px) saturate(180%);
    -webkit-backdrop-filter: blur(18px) saturate(180%);
    border: 1px solid rgba(255,255,255,.18) !important;
    border-radius: 20px !important;
    box-shadow: 0 8px 32px rgba(0,0,0,.35),
                inset 0 1px 0 rgba(255,255,255,.35),
                inset 0 -1px 0 rgba(255,255,255,.05);
}
[data-testid="stMetric"] { padding: 16px 20px; }

/* buttons: same 3 kinds, glass tint */
button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] {
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
    border: 1px solid rgba(255,255,255,.28) !important;
    border-radius: 999px !important;
    color: #fff !important;
    padding: 5px 14px !important;
    box-shadow: inset 0 1px 0 rgba(255,255,255,.4), 0 4px 16px rgba(0,0,0,.25) !important;
    transition: all .25s cubic-bezier(.2,.8,.2,1) !important;
}
button[kind="primary"]   { background: rgba(155,89,182,.45) !important; }
button[kind="secondary"] { background: rgba(88,101,242,.45) !important; }
button[kind="tertiary"]  { background: rgba(45,106,79,.50) !important; }

button[kind="primary"]:hover   { background: rgba(155,89,182,.70) !important; }
button[kind="secondary"]:hover { background: rgba(88,101,242,.70) !important; }
button[kind="tertiary"]:hover  { background: rgba(72,202,228,.55) !important; }
button[kind="primary"]:hover, button[kind="secondary"]:hover, button[kind="tertiary"]:hover {
    transform: translateY(-2px) scale(.97) !important;
    border-color: rgba(255,255,255,.5) !important;
}

/* inputs */
div[data-baseweb="input"], div[data-baseweb="select"] > div,
div[data-baseweb="textarea"], textarea {
    background: rgba(255,255,255,.07) !important;
    border: 1px solid rgba(255,255,255,.18) !important;
    border-radius: 14px !important;
    backdrop-filter: blur(10px);
}

/* tabs */
.stTabs [data-baseweb="tab-list"] { padding: 4px; gap: 4px; }
.stTabs [aria-selected="true"] { background: rgba(255,255,255,.18); border-radius: 16px; }
.stTabs [data-baseweb="tab-highlight"] { display: none; }

/* ---- mobile ---- */
@media (max-width: 768px) {
  .block-container { padding: 1.2rem .75rem 2.5rem !important; max-width: 100% !important; }
  button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] { min-height: 44px; }
  h1 { font-size: 1.6rem !important; } h2 { font-size: 1.35rem !important; } h3 { font-size: 1.15rem !important; }
  [data-testid="stDataFrame"], [data-testid="stPlotlyChart"], .stTabs [data-baseweb="tab-list"] { overflow-x: auto; }
  .st-key-theme_toggle { top: 4px !important; right: 8px !important; }
}
@media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
</style>
"""


def _inject(base, extra=""):
    st.markdown(_GLASS.replace("__BASE__", base).replace("__EXTRA__", extra),
                unsafe_allow_html=True)


def home_layout():
    _inject("#0D7377", "h2 { font-size: 2.5rem !important; } h3, h4 { color: #7B8CFF !important; }")


def background():
    _inject("#12122A")


def page_bg(hex_color: str):
    """layout ke baad call karo, is page ka base color override karta hai."""
    _inject(hex_color)
