"""fx.py — sirf CSS animations (koi JavaScript nahi, koi third-party code nahi).

Use:
    from src.ui.fx import inject_fx, fx_loader, fx_progress
    inject_fx()          # main() me ek baar, bento_layout() ke baad (har run me call karna theek hai)

inject_fx() ye sab apne aap style kar deta hai:
  • buttons (Save / Download / Login): hover lift + shine sweep, press pe squash, primary pe soft glow pulse
  • st.progress: gradient + animated stripes + shimmer
  • st.spinner: shimmer text + bouncing dots
  • st.toggle / st.radio (On/Off): spring-overshoot transition, press squash
  • st.metric cards: fade-up (stagger) + hover lift, value pop
  • st.success/error/warning/info + st.toast: slide/pop-in
  • tabs, expanders, input focus glow, page fade-in
  • prefers-reduced-motion: sab animation band

Colors bento_ui ke CSS variables (--m1/--m2/--m3 = "r,g,b") se aate hain; na hon to fallback.
"""
import html as _html
import streamlit as st

_FX_CSS = "".join(l.strip() for l in """<style>
:root{--fx-spring:cubic-bezier(.34,1.56,.64,1);--fx-smooth:cubic-bezier(.22,1,.36,1);}
@keyframes fxFadeUp{from{opacity:0;transform:translateY(10px);}to{opacity:1;transform:none;}}
@keyframes fxPop{0%{transform:scale(.9);opacity:0;}60%{transform:scale(1.05);opacity:1;}100%{transform:scale(1);}}
@keyframes fxSlideIn{from{opacity:0;transform:translateX(18px);}to{opacity:1;transform:none;}}
@keyframes fxShimmer{0%{background-position:200% 0;}100%{background-position:-200% 0;}}
@keyframes fxStripes{to{background-position:28px 0;}}
@keyframes fxGrow{from{width:0;}}
@keyframes fxPulse{0%,100%{box-shadow:0 0 0 0 rgba(var(--m2,167,139,250),0);}50%{box-shadow:0 0 0 7px rgba(var(--m2,167,139,250),.20);}}
@keyframes fxBounce{0%,80%,100%{transform:scale(.55);opacity:.45;}40%{transform:scale(1);opacity:1;}}
@keyframes fxSpin{to{transform:rotate(360deg);}}
@keyframes fxDots{0%{content:"";}25%{content:".";}50%{content:"..";}75%,100%{content:"...";}}

[data-testid="stMain"] .block-container{animation:fxFadeUp .45s var(--fx-smooth) both;}

.stButton>button,[data-testid="stFormSubmitButton"]>button,.stDownloadButton>button{position:relative;overflow:hidden;transition:transform .28s var(--fx-spring),box-shadow .28s ease,filter .28s ease;}
.stButton>button:hover,[data-testid="stFormSubmitButton"]>button:hover,.stDownloadButton>button:hover{transform:translateY(-2px);box-shadow:0 8px 22px rgba(var(--m2,167,139,250),.38);filter:brightness(1.07);}
.stButton>button:active,[data-testid="stFormSubmitButton"]>button:active,.stDownloadButton>button:active{transform:scale(.95,.91);transition-duration:.08s;box-shadow:none;}
.stButton>button::after,[data-testid="stFormSubmitButton"]>button::after,.stDownloadButton>button::after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(110deg,transparent 30%,rgba(255,255,255,.28) 50%,transparent 70%);transform:translateX(-130%);transition:transform .65s var(--fx-smooth);}
.stButton>button:hover::after,[data-testid="stFormSubmitButton"]>button:hover::after,.stDownloadButton>button:hover::after{transform:translateX(130%);}
.stButton>button[kind="primary"],[data-testid="stFormSubmitButton"]>button[kind="primary"],[data-testid="stBaseButton-primary"]{animation:fxPulse 2.8s ease-in-out infinite;}
.stButton>button[kind="primary"]:hover,[data-testid="stFormSubmitButton"]>button[kind="primary"]:hover,[data-testid="stBaseButton-primary"]:hover{animation:none;}

[data-testid="stProgress"] [role="progressbar"]{border-radius:999px;overflow:hidden;background:rgba(128,128,170,.20);}
[data-testid="stProgress"] [role="progressbar"]>div{position:relative;border-radius:999px;background:linear-gradient(90deg,rgb(var(--m1,56,189,248)),rgb(var(--m2,167,139,250)),rgb(var(--m3,244,114,182)),rgb(var(--m1,56,189,248)));background-size:300% 100%;animation:fxShimmer 3s linear infinite;transition:width .6s var(--fx-smooth);}
[data-testid="stProgress"] [role="progressbar"]>div::after{content:"";position:absolute;inset:0;border-radius:inherit;background:repeating-linear-gradient(45deg,rgba(255,255,255,.24) 0 10px,transparent 10px 20px);background-size:28px 100%;animation:fxStripes .8s linear infinite;}

[data-testid="stSpinner"]{animation:fxPop .35s var(--fx-spring) both;}
[data-testid="stSpinner"] p{background:linear-gradient(90deg,currentColor 35%,rgb(var(--m3,244,114,182)) 50%,currentColor 65%);background-size:250% 100%;-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;animation:fxShimmer 1.8s linear infinite;}
[data-testid="stSpinner"] p::after{content:"...";animation:fxDots 1.2s steps(1) infinite;}

[data-testid="stToggle"] label{cursor:pointer;transition:filter .25s ease;}
[data-testid="stToggle"] label:hover{filter:brightness(1.12);}
[data-testid="stToggle"] label div,[data-testid="stToggle"] label span{transition:background-color .3s ease,transform .38s var(--fx-spring),box-shadow .3s ease;}
[data-testid="stToggle"] label:active div:first-of-type{transform:scaleX(1.09);}
[data-testid="stRadio"] label{transition:transform .25s var(--fx-spring),filter .2s ease;}
[data-testid="stRadio"] label:hover{transform:translateX(2px);filter:brightness(1.1);}
[data-testid="stRadio"] label:active{transform:scale(.95);}
[data-testid="stRadio"] label>div:first-child{transition:transform .35s var(--fx-spring),box-shadow .25s ease;}
[data-testid="stCheckbox"] label{transition:transform .25s var(--fx-spring);}
[data-testid="stCheckbox"] label:active{transform:scale(.95);}

[data-testid="stMetric"]{animation:fxFadeUp .5s var(--fx-smooth) both;transition:transform .32s var(--fx-spring),box-shadow .3s ease;}
[data-testid="stMetric"]:hover{transform:translateY(-4px) scale(1.012);box-shadow:0 14px 34px rgba(var(--m2,167,139,250),.26);}
[data-testid="stMetricValue"]{animation:fxPop .55s var(--fx-spring) both;}
[data-testid="stColumn"]:nth-child(2) [data-testid="stMetric"]{animation-delay:.06s;}
[data-testid="stColumn"]:nth-child(3) [data-testid="stMetric"]{animation-delay:.12s;}
[data-testid="stColumn"]:nth-child(4) [data-testid="stMetric"]{animation-delay:.18s;}

[data-testid="stAlert"]{animation:fxSlideIn .42s var(--fx-spring) both;}
[data-testid="stToast"]{animation:fxPop .4s var(--fx-spring) both;}

[data-baseweb="tab-highlight"]{transition:all .38s var(--fx-spring) !important;}
button[role="tab"]{transition:color .2s ease,transform .25s var(--fx-spring);}
button[role="tab"]:hover{transform:translateY(-1px);}
button[role="tab"]:active{transform:scale(.96);}

[data-testid="stExpander"] details[open]>div{animation:fxFadeUp .35s var(--fx-smooth) both;}
[data-testid="stExpander"] summary{transition:filter .2s ease,transform .2s var(--fx-spring);}
[data-testid="stExpander"] summary:hover{filter:brightness(1.15);transform:translateX(2px);}

[data-baseweb="input"],[data-baseweb="select"]>div,[data-baseweb="textarea"]{transition:box-shadow .25s ease,transform .25s var(--fx-spring);}
[data-baseweb="input"]:focus-within,[data-baseweb="select"]>div:focus-within,[data-baseweb="textarea"]:focus-within{box-shadow:0 0 0 3px rgba(var(--m2,167,139,250),.30);}

.fx-loader{display:flex;align-items:center;gap:10px;padding:6px 2px;}
.fx-loader span{width:10px;height:10px;border-radius:50%;background:linear-gradient(135deg,rgb(var(--m1,56,189,248)),rgb(var(--m3,244,114,182)));animation:fxBounce 1s ease-in-out infinite;}
.fx-loader span:nth-child(2){animation-delay:.16s;}
.fx-loader span:nth-child(3){animation-delay:.32s;}
.fx-loader b{font-weight:600;margin-left:4px;opacity:.9;}
.fx-ring{width:20px;height:20px;border-radius:50%;border:3px solid rgba(128,128,170,.25);border-top-color:rgb(var(--m2,167,139,250));animation:fxSpin .8s linear infinite;}
.fx-bar-wrap{margin:6px 0 10px;}
.fx-bar-lbl{display:flex;justify-content:space-between;font-size:.82rem;opacity:.85;margin-bottom:5px;}
.fx-bar{height:12px;border-radius:999px;overflow:hidden;background:rgba(128,128,170,.20);}
.fx-bar-fill{position:relative;height:100%;border-radius:999px;background:linear-gradient(90deg,rgb(var(--m1,56,189,248)),rgb(var(--m2,167,139,250)),rgb(var(--m3,244,114,182)),rgb(var(--m1,56,189,248)));background-size:300% 100%;animation:fxGrow .9s var(--fx-smooth) both,fxShimmer 3s linear infinite;}
.fx-bar-fill::after{content:"";position:absolute;inset:0;border-radius:inherit;background:repeating-linear-gradient(45deg,rgba(255,255,255,.24) 0 10px,transparent 10px 20px);background-size:28px 100%;animation:fxStripes .8s linear infinite;}

@media (prefers-reduced-motion: reduce){*,*::before,*::after{animation-duration:.01ms !important;animation-iteration-count:1 !important;transition-duration:.01ms !important;}}
</style>""".splitlines())


def inject_fx() -> None:
    """Saari CSS animations inject karo. main() me bento_layout() ke baad call karo."""
    st.markdown(_FX_CSS, unsafe_allow_html=True)


def fx_loader(text: str = "Loading") -> None:
    """3 bouncing dots + text (CSS-only loader). Jaise: fx_loader("Saving...")"""
    st.markdown(
        f"<div class='fx-loader'><span></span><span></span><span></span><b>{_html.escape(str(text))}</b></div>",
        unsafe_allow_html=True,
    )


def fx_progress(pct: float, label: str = "") -> None:
    """Custom animated progress bar (0-100) — width 0 se grow hoti hai. Jaise: fx_progress(72, "KM target")"""
    try:
        pct = max(0.0, min(100.0, float(pct)))
    except (TypeError, ValueError):
        pct = 0.0
    lbl = (f"<div class='fx-bar-lbl'><span>{_html.escape(str(label))}</span><span>{pct:.0f}%</span></div>") if label else ""
    st.markdown(
        f"<div class='fx-bar-wrap'>{lbl}<div class='fx-bar'><div class='fx-bar-fill' style='width:{pct}%'></div></div></div>",
        unsafe_allow_html=True,
    )
