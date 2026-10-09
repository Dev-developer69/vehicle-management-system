import streamlit as st

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500&display=swap');

:root {
    --bg: __BG__;
    --fg: #E8E8E6;
    --muted: rgba(232,232,230,.55);
    --line: rgba(255,255,255,.12);
    --line-strong: rgba(255,255,255,.35);
    --accent: __ACCENT__;
}

.stApp { background: var(--bg) !important; font-family: 'Inter', sans-serif; }
.stApp, .stApp p, .stApp span, .stApp label, .stApp li,
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 { color: var(--fg) !important; }

#MainMenu, header, footer, [data-testid="stDecoration"] { display: none !important; }
.block-container { max-width: 1100px; padding: 2.5rem 1.5rem 4rem !important; }

h1, h2, h3, h4 {
    font-family: 'Inter', sans-serif !important;
    font-weight: 400 !important;
    letter-spacing: -0.01em;
}
h2 { font-size: 1.5rem !important; }
.stCaption, small { color: var(--muted) !important; }
hr { border-color: var(--line) !important; }

/* ---- buttons: outline only, one accent for primary ---- */
button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] {
    background: transparent !important;
    border: 1px solid var(--line) !important;
    border-radius: 8px !important;
    color: var(--fg) !important;
    box-shadow: none !important;
    padding: 6px 14px !important;
    font-weight: 400 !important;
    transition: border-color .2s, background .2s !important;
}
button[kind="primary"] { border-color: var(--accent) !important; color: var(--accent) !important; }
button[kind="tertiary"] { border-color: transparent !important; color: var(--muted) !important; }
button[kind="primary"]:hover, button[kind="secondary"]:hover, button[kind="tertiary"]:hover {
    background: rgba(255,255,255,.05) !important;
    border-color: var(--line-strong) !important;
    color: var(--fg) !important;
    transform: none !important;
}
button[kind="primary"]:hover { border-color: var(--accent) !important; }

/* ---- surfaces: hairline border, no fill ---- */
[data-testid="stMetric"], [data-testid="stExpander"], [data-testid="stForm"],
[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stAlert"], [data-testid="stDataFrame"] {
    background: transparent !important;
    border: 1px solid var(--line) !important;
    border-radius: 10px !important;
    box-shadow: none !important;
}
[data-testid="stMetric"] { padding: 12px 16px; }

/* ---- inputs ---- */
div[data-baseweb="input"], div[data-baseweb="select"] > div, div[data-baseweb="textarea"] {
    background: transparent !important;
    border: 1px solid var(--line) !important;
    border-radius: 8px !important;
}
div[data-baseweb="input"]:focus-within, div[data-baseweb="select"] > div:focus-within {
    border-color: var(--accent) !important;
}

/* ---- tabs: underline ---- */
.stTabs [data-baseweb="tab-list"] { gap: 20px; border-bottom: 1px solid var(--line); }
.stTabs [data-baseweb="tab"] { background: transparent !important; padding: 8px 0; color: var(--muted); }
.stTabs [aria-selected="true"] { color: var(--fg) !important; }
.stTabs [data-baseweb="tab-highlight"] { background: var(--accent) !important; height: 1px; }
.stTabs [data-baseweb="tab-border"] { display: none; }
</style>
"""


def minimalist_layout(bg: str = "#111214", accent: str = "#8FD6B0"):
    st.markdown(_CSS.replace("__BG__", bg).replace("__ACCENT__", accent), unsafe_allow_html=True)
