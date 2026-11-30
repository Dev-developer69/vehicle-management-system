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

[data-testid="stMain"] .block-container{animation:fxFadeUp .45s var(--fx-smooth) backwards;}

.stButton>button,[data-testid="stFormSubmitButton"]>button,.stDownloadButton>button{position:relative;overflow:hidden;transition:transform .28s var(--fx-spring),box-shadow .28s ease,filter .28s ease;}
.stButton>button:hover,[data-testid="stFormSubmitButton"]>button:hover,.stDownloadButton>button:hover{transform:translateY(-2px);box-shadow:0 8px 22px rgba(var(--m2,167,139,250),.38);filter:brightness(1.07);}
.stButton>button:active,[data-testid="stFormSubmitButton"]>button:active,.stDownloadButton>button:active{transform:scale(.95,.91);transition-duration:.08s;box-shadow:none;}
.stButton>button::after,[data-testid="stFormSubmitButton"]>button::after,.stDownloadButton>button::after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(110deg,transparent 30%,rgba(255,255,255,.28) 50%,transparent 70%);transform:translateX(-130%);transition:transform .65s var(--fx-smooth);}
.stButton>button:hover::after,[data-testid="stFormSubmitButton"]>button:hover::after,.stDownloadButton>button:hover::after{transform:translateX(130%);}
.stButton>button[kind="primary"],[data-testid="stFormSubmitButton"]>button[kind="primary"],[data-testid="stBaseButton-primary"]{animation:fxPulse 2.8s ease-in-out infinite;}
.stButton>button[kind="primary"]:hover,[data-testid="stFormSubmitButton"]>button[kind="primary"]:hover,[data-testid="stBaseButton-primary"]:hover{animation:none;}
.stButton>button:disabled,[data-testid="stFormSubmitButton"]>button:disabled,.stDownloadButton>button:disabled{opacity:.40 !important;filter:grayscale(.75) !important;cursor:not-allowed !important;transform:none !important;box-shadow:none !important;animation:none !important;}
.stButton>button:disabled::after,[data-testid="stFormSubmitButton"]>button:disabled::after,.stDownloadButton>button:disabled::after{display:none;}

[data-testid="stProgressBarTrack"],[data-testid="stProgress"] [role="progressbar"]:not(:has([data-testid="stProgressBarTrack"])){border-radius:999px;overflow:hidden;background:rgba(128,128,170,.20) !important;}
[data-testid="stProgressBarTrack"]>div,[data-testid="stProgress"] [role="progressbar"]>div:not([data-testid="stProgressBarTrack"]){position:relative;border-radius:999px;background:linear-gradient(90deg,rgb(var(--m1,56,189,248)),rgb(var(--m2,167,139,250)),rgb(var(--m3,244,114,182)),rgb(var(--m1,56,189,248))) !important;background-size:300% 100% !important;animation:fxShimmer 3s linear infinite;}
[data-testid="stProgressBarTrack"]>div::after,[data-testid="stProgress"] [role="progressbar"]>div:not([data-testid="stProgressBarTrack"])::after{content:"";position:absolute;inset:0;border-radius:inherit;background:repeating-linear-gradient(45deg,rgba(255,255,255,.24) 0 10px,transparent 10px 20px);background-size:28px 100%;animation:fxStripes .8s linear infinite;}

[data-testid="stSpinner"]{animation:fxPop .35s var(--fx-spring) backwards;}
[data-testid="stSpinner"] p{background:linear-gradient(90deg,currentColor 35%,rgb(var(--m3,244,114,182)) 50%,currentColor 65%);background-size:250% 100%;-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;animation:fxShimmer 1.8s linear infinite;}
[data-testid="stSpinner"] p::after{content:"...";animation:fxDots 1.2s steps(1) infinite;}

[data-testid="stToggle"] label{cursor:pointer;transition:filter .25s ease;}
[data-testid="stToggle"] label:hover{filter:brightness(1.12);}
[data-testid="stToggle"] label div,[data-testid="stToggle"] label span{transition:background-color .3s ease,transform .38s var(--fx-spring),box-shadow .3s ease;}
[data-testid="stToggle"] label:active div:first-of-type{transform:scaleX(1.09);}
label[data-baseweb="checkbox"]{cursor:pointer;transition:filter .25s ease;}
label[data-baseweb="checkbox"]:hover{filter:brightness(1.12);}
label[data-baseweb="checkbox"]>div,label[data-baseweb="checkbox"]>span{transition:background-color .3s ease,transform .38s var(--fx-spring),box-shadow .3s ease !important;}
label[data-baseweb="checkbox"]:active>div:first-of-type{transform:scale(1.1);}
[data-testid="stRadio"] label{transition:transform .25s var(--fx-spring),filter .2s ease;}
[data-testid="stRadio"] label:hover{transform:translateX(2px);filter:brightness(1.1);}
[data-testid="stRadio"] label:active{transform:scale(.95);}
[data-testid="stRadio"] label>div:first-child{transition:transform .35s var(--fx-spring),box-shadow .25s ease;}
[data-testid="stCheckbox"] label{transition:transform .25s var(--fx-spring);}
[data-testid="stCheckbox"] label:active{transform:scale(.95);}

[data-testid="stMetric"]{position:relative;overflow:hidden;animation:fxFadeUp .5s var(--fx-smooth) backwards;transition:transform .32s var(--fx-spring),box-shadow .3s ease,border-color .3s ease !important;}
[data-testid="stMetric"]:hover{transform:translateY(-6px) scale(1.02) !important;box-shadow:0 16px 38px rgba(var(--m2,167,139,250),.42) !important;border-color:rgba(var(--m2,167,139,250),.70) !important;z-index:2;}
[data-testid="stMetric"]:active{transform:translateY(-2px) scale(.975) !important;transition-duration:.08s !important;}
[data-testid="stMetric"]::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;background:linear-gradient(110deg,transparent 30%,rgba(255,255,255,.16) 50%,transparent 70%);transform:translateX(-130%);transition:transform .7s var(--fx-smooth);}
[data-testid="stMetric"]:hover::after{transform:translateX(130%);}
[data-testid="stMetricValue"]{animation:fxPop .55s var(--fx-spring) backwards;}
[data-testid="stColumn"]:nth-child(2) [data-testid="stMetric"]{animation-delay:.06s;}
[data-testid="stColumn"]:nth-child(3) [data-testid="stMetric"]{animation-delay:.12s;}
[data-testid="stColumn"]:nth-child(4) [data-testid="stMetric"]{animation-delay:.18s;}

[data-testid="stAlert"]{animation:fxSlideIn .42s var(--fx-spring) backwards;}
[data-testid="stToast"]{animation:fxPop .4s var(--fx-spring) backwards;}

[data-baseweb="tab-highlight"]{transition:all .38s var(--fx-spring) !important;}
button[role="tab"]{transition:color .2s ease,transform .25s var(--fx-spring);}
button[role="tab"]:hover{transform:translateY(-1px);}
button[role="tab"]:active{transform:scale(.96);}

[data-testid="stExpander"] details[open]>div{animation:fxFadeUp .35s var(--fx-smooth) backwards;}
[data-testid="stExpander"] summary{transition:filter .2s ease,transform .2s var(--fx-spring);}
[data-testid="stExpander"] summary:hover{filter:brightness(1.15);transform:translateX(2px);}

[data-baseweb="input"],[data-baseweb="select"]>div,[data-baseweb="textarea"]{transition:box-shadow .25s ease,transform .25s var(--fx-spring);}
[data-baseweb="input"]:focus-within,[data-baseweb="select"]>div:focus-within,[data-baseweb="textarea"]:focus-within{box-shadow:0 0 0 3px rgba(var(--m2,167,139,250),.30);}

[data-testid="stMetricValue"],[data-testid="stMetricValue"] *,.sp-tbl td,.sp-tbl th,.fp-main .val,.fp-chip .v,.gl-value,.gl-strip b,.gl-hero b{font-variant-numeric:tabular-nums lining-nums;font-feature-settings:"tnum" 1,"lnum" 1;}
[data-testid="stMetricLabel"],[data-testid="stMetricLabel"] p{font-size:.8rem !important;font-weight:500 !important;letter-spacing:.02em;line-height:1.25;opacity:.78;}
[data-testid="stMetricValue"],[data-testid="stMetricValue"] div{font-weight:700 !important;letter-spacing:-.015em;line-height:1.12;}
.sp-tbl th{font-size:.78rem;text-transform:uppercase;letter-spacing:.05em;font-weight:600;}
.sp-tbl td{letter-spacing:.005em;}
.fp-main .lbl{letter-spacing:.14em;}
.fp-main .val{letter-spacing:-.02em;}
.fx-loader{display:flex;align-items:center;gap:10px;padding:6px 2px;}
.fx-loader span{width:10px;height:10px;border-radius:50%;background:linear-gradient(135deg,rgb(var(--m1,56,189,248)),rgb(var(--m3,244,114,182)));animation:fxBounce 1s ease-in-out infinite;}
.fx-loader span:nth-child(2){animation-delay:.16s;}
.fx-loader span:nth-child(3){animation-delay:.32s;}
.fx-loader b{font-weight:600;margin-left:4px;opacity:.9;}
.fx-ring{width:20px;height:20px;border-radius:50%;border:3px solid rgba(128,128,170,.25);border-top-color:rgb(var(--m2,167,139,250));animation:fxSpin .8s linear infinite;}
.fx-bar-wrap{margin:6px 0 10px;}
.fx-bar-lbl{display:flex;justify-content:space-between;font-size:.82rem;opacity:.85;margin-bottom:5px;}
.fx-bar{height:12px;border-radius:999px;overflow:hidden;background:rgba(128,128,170,.20);}
.fx-bar-fill{position:relative;height:100%;border-radius:999px;background:linear-gradient(90deg,rgb(var(--m1,56,189,248)),rgb(var(--m2,167,139,250)),rgb(var(--m3,244,114,182)),rgb(var(--m1,56,189,248)));background-size:300% 100%;animation:fxGrow .9s var(--fx-smooth) backwards,fxShimmer 3s linear infinite;}
.fx-bar-fill::after{content:"";position:absolute;inset:0;border-radius:inherit;background:repeating-linear-gradient(45deg,rgba(255,255,255,.24) 0 10px,transparent 10px 20px);background-size:28px 100%;animation:fxStripes .8s linear infinite;}

@media (prefers-reduced-motion: reduce){*,*::before,*::after{animation-duration:.01ms !important;animation-iteration-count:1 !important;transition-duration:.01ms !important;}}
</style>""".splitlines())


# True: OS/browser me "reduce motion" on ho to animations band (accessibility). False: hamesha animate.
FX_RESPECT_REDUCED_MOTION = True
_REDUCED_RULE = "".join(l.strip() for l in """@media (prefers-reduced-motion: reduce){*,*::before,*::after{animation-duration:.01ms !important;animation-iteration-count:1 !important;transition-duration:.01ms !important;}}""".splitlines())

_DIAG_CSS = "".join(l.strip() for l in """<style>
.fx-diag::before{content:"✅ fx CSS loaded";font-size:.8rem;opacity:.85;}
@media (prefers-reduced-motion: reduce){.fx-diag::after{content:"  ·  ⚠️ device me 'reduce motion / remove animations' ON hai";color:#FFB347;font-size:.8rem;}}
</style>""".splitlines())


def inject_fx() -> None:
    """Saari CSS animations inject karo. main() me restore_session_from_cookie() ke baad call karo."""
    css = _FX_CSS if FX_RESPECT_REDUCED_MOTION else _FX_CSS.replace(_REDUCED_RULE, "")
    st.markdown(css, unsafe_allow_html=True)


def fx_diagnose() -> None:
    """Test ke liye: kahin bhi ek line dikhata hai — '✅ fx CSS loaded' (CSS lag gayi) aur agar device me
    reduce-motion on hai to '⚠️ ...' bhi. Kuch na dikhe to fx.py deploy nahi hui / CSS block ho gayi."""
    st.markdown(_DIAG_CSS + "<div class='fx-diag'></div>", unsafe_allow_html=True)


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
