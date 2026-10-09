import streamlit as st

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300..700&display=swap');

:root { --accent: #8FD6B0; --line: rgba(255,255,255,.14); --muted: rgba(235,238,248,.6); }

.stApp {
    background:
        radial-gradient(circle at 8% 10%,   rgba(124,58,237,.50) 0, transparent 42%),
        radial-gradient(circle at 96% 14%,  rgba(56,130,246,.42) 0, transparent 42%),
        radial-gradient(circle at 70% 100%, rgba(236,72,153,.32) 0, transparent 46%),
        __BG__ !important;
    background-attachment: fixed !important;
    font-family: 'Outfit', sans-serif;
}
.stApp, .stApp p, .stApp span, .stApp label, .stApp li,
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 { color: #EBEEF8 !important; }
h1, h2, h3, h4 { font-family: 'Outfit', sans-serif !important; font-weight: 500 !important; letter-spacing: -.01em; }
#MainMenu, header, footer, [data-testid="stDecoration"] { display: none !important; }
.block-container { max-width: 1150px; padding: 2rem 1.5rem 3rem !important; }
[data-testid="stHorizontalBlock"], [data-testid="stVerticalBlock"] { gap: 12px !important; }

/* ---- soft glass tiles (display blocks) ---- */
[data-testid="stMetric"], [data-testid="stVerticalBlockBorderWrapper"], [data-testid="stAlert"],
[data-testid="stPlotlyChart"], .sp-card, .sp-banner, .sp-insight,
.stTabs [data-baseweb="tab-list"] {
    background: linear-gradient(145deg, rgba(var(--tint,255,255,255), var(--a1,.14)), rgba(var(--tint,255,255,255), var(--a2,.05))) !important;
    backdrop-filter: blur(20px) saturate(120%);
    -webkit-backdrop-filter: blur(20px) saturate(120%);
    border: 1px solid var(--line) !important;
    border-radius: 22px !important;
    box-shadow: 0 10px 30px rgba(0,0,0,.25), inset 0 1px 0 rgba(255,255,255,.16) !important;
}
/* ---- readable blocks (forms / tables / expanders): more opaque ---- */
[data-testid="stExpander"], [data-testid="stForm"], [data-testid="stDataFrame"] {
    background: rgba(14,18,32,.68) !important;
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid var(--line) !important;
    border-radius: 22px !important;
    box-shadow: 0 10px 30px rgba(0,0,0,.22) !important;
}
[data-testid="stVerticalBlockBorderWrapper"] { padding: 12px; }
[data-testid="stMetric"] { padding: 14px 18px; }
[data-testid="stMetricValue"] { font-size: 1.8rem; font-weight: 500; }
[data-testid="stMetricLabel"] p { color: var(--muted) !important; font-size: .8rem; }
[data-testid="stDataFrame"] { padding: 8px; overflow: hidden; }

/* ---- colored metric tiles (column position ke hisaab se) ---- */
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n+1) [data-testid="stMetric"] {
    --tint: 56,189,248;  --a1: .26; --a2: .05; --line: rgba(56,189,248,.45);
    box-shadow: 0 12px 32px rgba(56,189,248,.16), inset 0 1px 0 rgba(255,255,255,.16) !important;
}
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n+2) [data-testid="stMetric"] {
    --tint: 167,139,250; --a1: .28; --a2: .05; --line: rgba(167,139,250,.50);
    box-shadow: 0 12px 32px rgba(167,139,250,.18), inset 0 1px 0 rgba(255,255,255,.16) !important;
}
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n+3) [data-testid="stMetric"] {
    --tint: 244,114,182; --a1: .26; --a2: .05; --line: rgba(244,114,182,.45);
    box-shadow: 0 12px 32px rgba(244,114,182,.16), inset 0 1px 0 rgba(255,255,255,.16) !important;
}
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n) [data-testid="stMetric"] {
    --tint: 255,179,71;  --a1: .26; --a2: .05; --line: rgba(255,179,71,.45);
    box-shadow: 0 12px 32px rgba(255,179,71,.15), inset 0 1px 0 rgba(255,255,255,.16) !important;
}

/* ---- custom blocks ---- */
.sp-card   { padding: 16px; text-align: center; }
.sp-banner { --tint: 255,179,71; --a1: .22; --a2: .06; padding: 12px 18px; font-size: .9rem; margin-bottom: 10px; }
.sp-insight{ padding: 12px 16px; margin-top: 8px; font-size: .85rem; white-space: pre-line; }
.sp-footer { text-align: center; color: rgba(235,238,248,.45); font-size: .8rem; margin-top: 2rem; }
.page-title { display: flex; flex-direction: column; line-height: 1.15; }
.page-title small { color: var(--muted); font-size: .8rem; }
.page-title b { font-size: 1.7rem; font-weight: 500; letter-spacing: -.02em; }

/* ---- buttons (normal size) ---- */
button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] {
    background: rgba(255,255,255,.07) !important;
    border: 1px solid rgba(255,255,255,.14) !important;
    border-radius: 14px !important;
    color: #EBEEF8 !important;
    box-shadow: inset 0 1px 0 rgba(255,255,255,.18) !important;
    transition: transform .25s cubic-bezier(.2,.8,.2,1), filter .2s !important;
}
button[kind="primary"] {
    background: linear-gradient(135deg, rgba(143,214,176,.50), rgba(143,214,176,.18)) !important;
    border-color: rgba(143,214,176,.60) !important; color: #fff !important;
}
button[kind="secondary"] {
    background: linear-gradient(135deg, rgba(99,102,241,.60), rgba(139,92,246,.35)) !important;
    border-color: rgba(167,139,250,.60) !important;
    box-shadow: 0 8px 24px rgba(99,102,241,.30), inset 0 1px 0 rgba(255,255,255,.25) !important;
}
button[kind="tertiary"] {
    background: linear-gradient(135deg, rgba(236,72,153,.50), rgba(244,114,182,.22)) !important;
    border-color: rgba(244,114,182,.55) !important;
    box-shadow: 0 8px 24px rgba(236,72,153,.25), inset 0 1px 0 rgba(255,255,255,.25) !important;
}
button[kind="primary"]:hover, button[kind="secondary"]:hover, button[kind="tertiary"]:hover {
    transform: translateY(-2px) !important; filter: brightness(1.2);
}

/* ---- inputs ---- */
div[data-baseweb="input"], div[data-baseweb="select"] > div, div[data-baseweb="textarea"] {
    background: rgba(255,255,255,.05) !important;
    border: 1px solid rgba(255,255,255,.12) !important;
    border-radius: 12px !important;
}

/* ---- tabs as chips ---- */
.stTabs [data-baseweb="tab-list"] { padding: 5px; gap: 4px; border-radius: 999px !important; width: fit-content; max-width: 100%; overflow-x: auto; }
.stTabs [aria-selected="true"] { background: rgba(143,214,176,.20); border-radius: 999px; }
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"] { display: none; }
</style>
"""


def bento_layout(bg: str = "#0E1220"):
    st.markdown(_CSS.replace("__BG__", bg), unsafe_allow_html=True)


def title_tile(label: str, title: str):
    st.markdown(f"<div class='page-title'><small>{label}</small><b>{title}</b></div>",
                unsafe_allow_html=True)
