import streamlit as st

# ------------------------------------------------------------------ theme tokens
_DARK = """
:root {
  --fg:#EBEEF8; --muted:rgba(235,238,248,.6); --line:rgba(255,255,255,.14); --accent:#8FD6B0;
  --bg-image:
    radial-gradient(circle at 8% 10%,   rgba(__ACC__,.50) 0, transparent 42%),
    radial-gradient(circle at 96% 14%,  rgba(56,130,246,.42) 0, transparent 42%),
    radial-gradient(circle at 70% 100%, rgba(236,72,153,.32) 0, transparent 46%),
    __BG__;
  --a1d:.14; --a2d:.05; --base-a:0;
  --shadow:0 10px 30px rgba(0,0,0,.25), inset 0 1px 0 rgba(255,255,255,.16);
  --opaque:rgba(14,18,32,.68);
  --field:rgba(255,255,255,.05); --field-line:rgba(255,255,255,.12);
  --b1-bg:linear-gradient(135deg, rgba(143,214,176,.50), rgba(143,214,176,.18)); --b1-bd:rgba(143,214,176,.60); --b1-fg:#fff;
  --b2-bg:linear-gradient(135deg, rgba(99,102,241,.60), rgba(139,92,246,.35));  --b2-bd:rgba(167,139,250,.60); --b2-fg:#fff;
  --b2-sh:0 8px 24px rgba(99,102,241,.30), inset 0 1px 0 rgba(255,255,255,.25);
  --b3-bg:linear-gradient(135deg, rgba(236,72,153,.50), rgba(244,114,182,.22)); --b3-bd:rgba(244,114,182,.55); --b3-fg:#fff;
  --b3-sh:0 8px 24px rgba(236,72,153,.25), inset 0 1px 0 rgba(255,255,255,.25);
  --tab-on:rgba(143,214,176,.20); --pop-bg:#161A2B; --pop-fg:#EBEEF8; --banner-fg:#EBEEF8;
  --m1:56,189,248; --m2:167,139,250; --m3:244,114,182; --m4:255,179,71;
}
"""

_LIGHT = """
:root {
  --fg:#1B2030; --muted:rgba(27,32,48,.62); --line:rgba(30,40,80,.12); --accent:#2DA06E;
  --bg-image:
    radial-gradient(circle at 8% 8%,    rgba(__ACC__,.22) 0, transparent 42%),
    radial-gradient(circle at 96% 14%,  rgba(14,165,233,.16) 0, transparent 42%),
    radial-gradient(circle at 70% 100%, rgba(244,114,182,.20) 0, transparent 46%),
    #EEF1F8;
  --a1d:.78; --a2d:.50; --base-a:.72;
  --shadow:0 8px 24px rgba(30,40,80,.10), inset 0 1px 0 rgba(255,255,255,.9);
  --opaque:rgba(255,255,255,.85);
  --field:#fff; --field-line:rgba(30,40,80,.14);
  --b1-bg:rgba(45,160,110,.16); --b1-bd:rgba(45,160,110,.45); --b1-fg:#14633F;
  --b2-bg:rgba(88,101,242,.14); --b2-bd:rgba(88,101,242,.40); --b2-fg:#3340B0;
  --b2-sh:0 4px 14px rgba(88,101,242,.12);
  --b3-bg:rgba(219,70,140,.13); --b3-bd:rgba(219,70,140,.40); --b3-fg:#9D174D;
  --b3-sh:0 4px 14px rgba(219,70,140,.10);
  --tab-on:rgba(88,101,242,.16); --pop-bg:#fff; --pop-fg:#1B2030; --banner-fg:#6E4300;
  --m1:14,165,233; --m2:124,92,230; --m3:219,70,140; --m4:217,140,20;
}
/* st.dataframe canvas dark hai -> light mode me invert (best-effort) */
[data-testid="stDataFrame"] canvas, [data-testid="stDataFrame"] iframe { filter: invert(.93) hue-rotate(180deg); }
"""

# ------------------------------------------------------------------ shared CSS
_COMMON = """
@import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300..700&display=swap');

.stApp { background: var(--bg-image) !important; background-attachment: fixed !important; font-family: 'Outfit', sans-serif; }
.stApp, .stApp p, .stApp label, .stApp li, .stApp span:not([style*="color"]),
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 { color: var(--fg) !important; }
[data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] div,
[data-testid="stMetricValue"], [data-testid="stMetricValue"] div { color: var(--fg); }
h1, h2, h3, h4 { font-family: 'Outfit', sans-serif !important; font-weight: 500 !important; letter-spacing: -.01em; }
#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stAppDeployButton"] { display: none !important; }
/* header ko hide NAHI karte — sidebar ka open/close toggle isi ke andar hota hai */
header[data-testid="stHeader"] { background: transparent !important; box-shadow: none !important; }
[data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"], [data-testid="stExpandSidebarButton"] {
    display: flex !important; visibility: visible !important; z-index: 999991 !important; }
.block-container { max-width: 1150px; padding: 2.6rem 1.5rem 3rem !important; }
[data-testid="stHorizontalBlock"], [data-testid="stVerticalBlock"] { gap: 12px !important; }

/* ---- theme toggle (fixed, top-right) ---- */
.st-key-theme_toggle { position: fixed; top: 8px; right: 20px; z-index: 1000; width: auto !important;
    padding: 2px 12px; border-radius: 999px; background: var(--opaque); border: 1px solid var(--line);
    backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); }
.st-key-theme_toggle label p { font-size: .8rem; }

/* ---- soft glass tiles (display blocks) ---- */
[data-testid="stMetric"], [data-testid="stVerticalBlockBorderWrapper"], [data-testid="stAlert"],
[data-testid="stPlotlyChart"], .sp-card, .sp-banner, .sp-insight,
.stTabs [data-baseweb="tab-list"] {
    background:
        linear-gradient(145deg, rgba(var(--tint,255,255,255), var(--a1,var(--a1d))), rgba(var(--tint,255,255,255), var(--a2,var(--a2d)))),
        linear-gradient(rgba(255,255,255,var(--base-a)), rgba(255,255,255,var(--base-a))) !important;
    backdrop-filter: blur(20px) saturate(120%);
    -webkit-backdrop-filter: blur(20px) saturate(120%);
    border: 1px solid var(--line) !important;
    border-radius: 22px !important;
    box-shadow: var(--shadow) !important;
}
/* ---- readable blocks (forms / tables / expanders) ---- */
[data-testid="stExpander"], [data-testid="stForm"], [data-testid="stDataFrame"] {
    background: var(--opaque) !important;
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid var(--line) !important;
    border-radius: 22px !important;
    box-shadow: var(--shadow) !important;
}
[data-testid="stVerticalBlockBorderWrapper"] { padding: 12px; }
[data-testid="stMetric"] { padding: 14px 18px; }
[data-testid="stMetricValue"] { font-size: 1.8rem; font-weight: 500; }
[data-testid="stMetricLabel"] p { color: var(--muted) !important; font-size: .8rem; }
[data-testid="stDataFrame"] { padding: 8px; overflow: hidden; }

/* ---- colored metric tiles (column position ke hisaab se) ---- */
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n+1) [data-testid="stMetric"] { --tint: var(--m1); --a1:.26; --a2:.05; --line: rgba(var(--m1),.45); box-shadow: 0 12px 32px rgba(var(--m1),.16) !important; }
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n+2) [data-testid="stMetric"] { --tint: var(--m2); --a1:.28; --a2:.05; --line: rgba(var(--m2),.50); box-shadow: 0 12px 32px rgba(var(--m2),.18) !important; }
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n+3) [data-testid="stMetric"] { --tint: var(--m3); --a1:.26; --a2:.05; --line: rgba(var(--m3),.45); box-shadow: 0 12px 32px rgba(var(--m3),.16) !important; }
:is([data-testid="stColumn"], [data-testid="column"]):nth-child(4n)   [data-testid="stMetric"] { --tint: var(--m4); --a1:.26; --a2:.05; --line: rgba(var(--m4),.45); box-shadow: 0 12px 32px rgba(var(--m4),.15) !important; }

/* ---- custom blocks ---- */
.sp-card   { padding: 16px; text-align: center; }
.sp-banner { --tint: 255,179,71; --a1: .22; --a2: .06; padding: 12px 18px; font-size: .9rem; margin-bottom: 10px; color: var(--banner-fg); }
.sp-insight{ padding: 12px 16px; margin-top: 8px; font-size: .85rem; white-space: pre-line; }
.sp-footer { text-align: center; color: var(--muted); font-size: .8rem; margin-top: 2rem; }
.page-title { display: flex; flex-direction: column; line-height: 1.15; }
.page-title small { color: var(--muted); font-size: .8rem; }
.page-title b { font-size: 1.7rem; font-weight: 500; letter-spacing: -.02em; }

/* ---- buttons ---- */
button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] {
    background: rgba(255,255,255,.07) !important;
    border: 1px solid var(--line) !important;
    border-radius: 14px !important;
    color: var(--fg) !important;
    box-shadow: inset 0 1px 0 rgba(255,255,255,.18) !important;
    transition: transform .25s cubic-bezier(.2,.8,.2,1), filter .2s !important;
}
button[kind="primary"]   { background: var(--b1-bg) !important; border-color: var(--b1-bd) !important; color: var(--b1-fg) !important; }
button[kind="secondary"] { background: var(--b2-bg) !important; border-color: var(--b2-bd) !important; color: var(--b2-fg) !important; box-shadow: var(--b2-sh) !important; }
button[kind="tertiary"]  { background: var(--b3-bg) !important; border-color: var(--b3-bd) !important; color: var(--b3-fg) !important; box-shadow: var(--b3-sh) !important; }
button[kind="primary"] p, button[kind="secondary"] p, button[kind="tertiary"] p { color: inherit !important; }
button[kind="primary"]:hover, button[kind="secondary"]:hover, button[kind="tertiary"]:hover {
    transform: translateY(-2px) !important; filter: brightness(1.12);
}

/* ---- inputs ---- */
div[data-baseweb="input"], div[data-baseweb="select"] > div, div[data-baseweb="textarea"] {
    background: var(--field) !important;
    border: 1px solid var(--field-line) !important;
    border-radius: 12px !important;
}
input, textarea, div[data-baseweb="select"] div { color: var(--fg) !important; }
[data-testid="stNumberInput"] button { background: transparent !important; color: var(--fg) !important; }
[data-baseweb="popover"] > div, [data-baseweb="menu"] { background: var(--pop-bg) !important; }
[data-baseweb="popover"] li, [data-baseweb="popover"] [role="option"] { color: var(--pop-fg) !important; }

/* ---- tabs as chips ---- */
.stTabs [data-baseweb="tab-list"] { padding: 5px; gap: 4px; border-radius: 999px !important; width: fit-content; max-width: 100%; overflow-x: auto; }
.stTabs [data-baseweb="tab"] { color: var(--muted); }
.stTabs [aria-selected="true"] { background: var(--tab-on); border-radius: 999px; color: var(--fg) !important; }
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"] { display: none; }
/* ---- mobile ---- */
@media (max-width: 768px) {
  .block-container { padding: 1.2rem .75rem 2.5rem !important; max-width: 100% !important; }
  button[kind="primary"], button[kind="secondary"], button[kind="tertiary"] { min-height: 44px; }
  h1 { font-size: 1.6rem !important; } h2 { font-size: 1.35rem !important; } h3 { font-size: 1.15rem !important; }
  [data-testid="stDataFrame"], [data-testid="stPlotlyChart"], .stTabs [data-baseweb="tab-list"] { overflow-x: auto; }
  .st-key-theme_toggle { top: 4px !important; right: 8px !important; }
}
@media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }

"""


# ------------------------------------------------------------------ theme state
def _init_theme():
    if "ui_light" not in st.session_state:
        st.session_state["ui_light"] = st.query_params.get("theme", "dark") == "light"


def is_light() -> bool:
    return bool(st.session_state.get("ui_light", False))


def _hex_rgb(h: str) -> str:
    h = h.lstrip("#")
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"


def _build_css(light: bool, bg: str = "#0E1220", accent: str = None) -> str:
    # accent = page ka apna rang (pehla bada glow blob). Na do to default violet/indigo.
    default_acc = "88,101,242" if light else "124,58,237"
    acc = _hex_rgb(accent) if accent else default_acc
    tokens = (_LIGHT if light else _DARK).replace("__BG__", bg).replace("__ACC__", acc)
    return f"<style>{tokens}{_COMMON}</style>"


def bento_layout(bg: str = "#0E1220", accent: str = None):
    """Theme CSS inject karta hai + top-right me Light/Dark toggle dikhata hai.
    Har page ke start me ek baar call karo. bg = dark mode ka base color,
    accent = is page ka apna rang (hex), jaise bus ka rang."""
    _init_theme()
    st.markdown(_build_css(is_light(), bg, accent), unsafe_allow_html=True)
    with st.container(key="theme_toggle"):
        st.toggle(":material/light_mode: Light", key="ui_light")
    want = "light" if is_light() else "dark"
    if st.query_params.get("theme") != want:
        st.query_params["theme"] = want


def title_tile(label: str, title: str):
    st.markdown(f"<div class='page-title'><small>{label}</small><b>{title}</b></div>",
                unsafe_allow_html=True)
