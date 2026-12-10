import time
from src.config.vehicles import all_buses
import uuid
from datetime import datetime, timedelta, timezone

import streamlit as st
import os
import streamlit.components.v1 as components

from src.database.config import supabase, supabase_admin
from src.ui.home_base_layout import image_backgroung


# ──────────────────────────────────────────────
# PERSISTENT LOGIN SESSION (cookie + localStorage + DB) — 3 layer, ek doosre ka backup
# Browser me sirf random token; DB ('user_sessions') me us token ke saath Supabase refresh_token.
#
# Token ye 3 jagah se padha jata hai (jo pehle mile):
#   1) server-side cookie header (st.context.cookies) — turant, koi wait nahi
#   2) browser component ka cookie (document.cookie)   — header me na aaye to
#   3) browser component ka localStorage               — cookie uda di gayi ho to
# Likhna: apna chhota component (src/database/browser_sync/index.html) token ko cookie + localStorage
# dono me likhta hai; action har run me bheja jata hai, isliye rerun se kabhi kata nahi (pehle ki race nahi).
# Sliding expiry: app khulte hi DB expires_at + cookie dono SESSION_VALID_DAYS aage.
#
# SQL (ek baar, agar pehle nahi chali):
#   alter table user_sessions add column refresh_token text;
#   alter table user_sessions enable row level security;   -- koi policy nahi
# user_sessions ko sirf supabase_admin (service key) se access karte hain.
#
# ✅ Supabase refresh token har refresh pe BADAL jaata hai (rotate) — har run pe check hota hai ki
# client ka refresh token badla ya nahi, badla ho to DB me update kar dete hain.
# ──────────────────────────────────────────────
SESSION_STORAGE_KEY = "vms_session_token"
SESSION_VALID_DAYS = 30
MAX_BROWSER_WAIT_RETRIES = 8       # component ke jawab ka wait: 8 x 0.35s ~ 3s
# ✅ Security: role / view-only / session ka cache itni der baad DB se dobara check hota hai.
# Isse admin ne kisi ka role/access badla ya "Force logout" kiya to live session par bhi ~1 min me asar padta hai.
ROLE_CACHE_SECONDS = 60
SESSION_CHECK_SECONDS = 60

# In error words ka matlab: refresh token hamesha ke liye bekaar (galat/already used/revoked) -> session hatao.
# Network jaise temporary error par session delete NAHI karte (agle refresh pe dobara try hoga).
_PERMANENT_AUTH_ERRORS = ("invalid", "already used", "not found", "expired", "revoked", "refresh_token")


# ──────────────────────────────────────────────
# Browser sync component (cookie + localStorage)
# ──────────────────────────────────────────────
_BS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "browser_sync")
try:
    _BROWSER_SYNC = components.declare_component("vms_browser_sync", path=_BS_DIR) if os.path.isdir(_BS_DIR) else None
except Exception:
    _BROWSER_SYNC = None


def _browser_sync_call():
    """Har run me (sabse pehle) call hota hai — same key, isliye component mounted rehta hai.
    Return: None (abhi browser ne jawab nahi diya / component nahi mila) ya dict {cookie, ls, did, err}."""
    if _BROWSER_SYNC is None:
        return None
    try:
        return _BROWSER_SYNC(
            action=st.session_state.get("_ls_action", "none"),
            days=SESSION_VALID_DAYS,
            key="vms_browser_sync",
            default=None,
        )
    except Exception:
        return None


def _browser_set_token(token: str) -> None:
    st.session_state["_ls_action"] = f"set:{token}"


def _browser_clear_token() -> None:
    st.session_state["_ls_action"] = "clear"


def _cookie_token():
    """Server side cookie read (page load ke time ka) — synchronous."""
    try:
        tok = st.context.cookies.get(SESSION_STORAGE_KEY)
    except Exception:
        return None
    tok = str(tok).strip() if tok else None
    return tok or None


def _stop_auto_refresh() -> None:
    """✅ ASLI FIX ('Invalid Refresh Token: Already Used'): supabase-py har login/refresh ke baad server me ek
    background Timer lagata hai jo ~1 ghante baad apne aap refresh token ROTATE kar deta hai — DB me save kiye
    token ko bekhabar chhodke. Browser band hone ke baad bhi wo Timer chalta rehta hai, isliye agle din DB wala
    token 'already used' nikalta hai. Yahan us Timer ko band karte hain: ab token sirf hamari run ke andar
    (get_session) badalta hai aur wahin turant DB me save ho jata hai (_persist_rotated_refresh_token)."""
    try:
        a = supabase.auth
        a._auto_refresh_token = False
        a._start_auto_refresh_token(0)    # chal raha timer cancel
    except Exception:
        pass


def _create_session_token(user_id: str, user_email: str, refresh_token: str) -> str:
    token = str(uuid.uuid4())
    expires_at = (datetime.now(timezone.utc) + timedelta(days=SESSION_VALID_DAYS)).isoformat()
    supabase_admin.table("user_sessions").insert({
        "token": token,
        "user_id": user_id,
        "user_email": user_email,
        "expires_at": expires_at,
        "refresh_token": refresh_token,
    }).execute()
    return token


def _delete_session_token(token: str) -> None:
    if not token:
        return
    try:
        supabase_admin.table("user_sessions").delete().eq("token", token).execute()
    except Exception:
        pass  # logout ko block nahi karna


def _persist_rotated_refresh_token() -> None:
    """Live Supabase client ne refresh token rotate kiya ho to naya token DB me save karo,
    warna session restart ke baad stale token se fail hota hai. Har run pe sasta
    check (local get_session) — DB update sirf tab jab token sach me badla ho."""
    token = st.session_state.get("_session_token")
    if not token:
        return
    try:
        sess = supabase.auth.get_session()
        current = getattr(sess, "refresh_token", None)
    except Exception:
        return
    if not current or current == st.session_state.get("_saved_refresh_token"):
        return
    try:
        supabase_admin.table("user_sessions").update({"refresh_token": current}).eq("token", token).execute()
        st.session_state["_saved_refresh_token"] = current
    except Exception:
        pass  # agli run me dobara try hoga (saved token abhi bhi purana hai)


def persist_session_end_of_run() -> None:
    """Main file me sabse AAKHIR me call karo — run ke end me bhi rotated refresh token DB me save ho jaye."""
    if st.session_state.get("user"):
        _persist_rotated_refresh_token()


def _enforce_session_still_valid() -> None:
    """Admin ne 'Force logout' kiya (ya session row hat gayi) to live session bhi logout ho jaye.
    DB error par logout NAHI karte — sirf tab jab query chali aur row sach me nahi mili."""
    token = st.session_state.get("_session_token")
    if not token:
        return
    now = time.time()
    if now - st.session_state.get("_session_checked_at", 0) < SESSION_CHECK_SECONDS:
        return
    st.session_state["_session_checked_at"] = now
    try:
        res = supabase_admin.table("user_sessions").select("token").eq("token", token).execute()
    except Exception:
        return
    if res.data is not None and not res.data:
        perform_logout()


def _cleanup_expired_sessions() -> None:
    """Login par purani (expire ho chuki) session rows hata do — table bada na ho."""
    try:
        supabase_admin.table("user_sessions").delete().lt(
            "expires_at", datetime.now(timezone.utc).isoformat()
        ).execute()
    except Exception:
        pass


def _restore_impl(bs_state) -> None:
    if st.session_state.get("user"):
        _persist_rotated_refresh_token()   # ✅ rotate hua token DB me bhi rakho
        _enforce_session_still_valid()     # ✅ Force logout / revoked session
        return

    if st.session_state.get("_logged_out"):
        return   # is session me abhi logout hua hai — purani cookie (page-load wali) se wapas login nahi

    hdr = _cookie_token()
    js_ck = bs_state.get("cookie") if isinstance(bs_state, dict) else None
    js_ls = bs_state.get("ls") if isinstance(bs_state, dict) else None
    token = hdr or js_ck or js_ls
    src = "server-cookie" if hdr else ("js-cookie" if js_ck else ("localStorage" if js_ls else None))
    print(f"[auth] token source: {src} | component state: {bs_state}")

    if not token:
        if bs_state is None and _BROWSER_SYNC is not None:
            # browser component ka jawab aane me thoda time lagta hai -> chhota wait + rerun
            waits = st.session_state.get("_bs_waits", 0)
            if waits < MAX_BROWSER_WAIT_RETRIES:
                st.session_state["_bs_waits"] = waits + 1
                time.sleep(0.35)
                st.rerun()
            st.session_state["_auth_debug"] = "Browser sync component ne jawab nahi diya (browser block kar raha ho sakta hai)."
        elif _BROWSER_SYNC is None:
            st.session_state["_auth_debug"] = "browser_sync/index.html nahi mila (src/database/browser_sync/ folder push karo)."
        else:
            st.session_state["_auth_debug"] = (
                "Saved login nahi mila — cookie(server)=❌, cookie(js)=❌, localStorage=❌"
                + (f" · err: {bs_state.get('err')}" if bs_state.get("err") else "")
            )
        return

    try:
        res = supabase_admin.table("user_sessions").select("*").eq("token", token).execute()
    except Exception as e:
        print(f"[auth] user_sessions query failed: {e}")
        st.session_state["_auth_debug"] = f"Session check fail (DB/network): {e}"
        return
    if not res.data:
        print("[auth] token DB me nahi mila")
        st.session_state["_auth_debug"] = "Saved session DB me nahi mila (logout / force-logout / expire) — dobara login karo."
        _browser_clear_token()
        return

    session = res.data[0]
    try:
        expires_at = datetime.fromisoformat(session["expires_at"])
    except (TypeError, ValueError):
        st.session_state["_auth_debug"] = "Session ki expiry date padhi nahi gayi."
        return
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        print("[auth] session expire ho chuka")
        st.session_state["_auth_debug"] = "Saved session expire ho chuka — dobara login karo."
        _delete_session_token(token)
        _browser_clear_token()
        return

    refresh_token = session.get("refresh_token")
    if not refresh_token:
        # purani row (column add hone se pehle ki) -> dobara login karna padega
        st.session_state["_auth_debug"] = "Purana session (refresh token nahi) — dobara login karo."
        _delete_session_token(token)
        _browser_clear_token()
        return

    # ✅ Asli Supabase session restore (isi se RLS queries kaam karti hain)
    r, last_err = None, None
    for attempt in range(2):
        try:
            r = supabase.auth.refresh_session(refresh_token)
            break
        except Exception as e:
            last_err = e
            if attempt == 0 and "already used" in str(e).lower():
                # doosre tab/run ne abhi token badla ho sakta hai — DB se latest token dobara lo aur ek baar aur try
                try:
                    fresh = supabase_admin.table("user_sessions").select("refresh_token").eq("token", token).execute()
                    new_rt = (fresh.data or [{}])[0].get("refresh_token")
                except Exception:
                    new_rt = None
                if new_rt and new_rt != refresh_token:
                    refresh_token = new_rt
                    continue
            break
    if r is None:
        e = last_err
        print(f"[auth] refresh_session failed: {e}")
        msg = str(e).lower()
        if "already used" in msg:
            st.session_state["_auth_debug"] = ("Purana saved session kharab ho chuka tha (refresh token already used) — "
                                               "ek baar dobara login karo, naye session me ye problem ab nahi aayegi.")
        else:
            st.session_state["_auth_debug"] = f"Session refresh fail: {e}"
        if any(k in msg for k in _PERMANENT_AUTH_ERRORS):
            # token hamesha ke liye bekaar -> session hatao, user ko dobara login karna padega
            _delete_session_token(token)
            _browser_clear_token()
        # warna (network/temporary) -> session rehne do, agli refresh pe dobara try hoga
        return
    _stop_auto_refresh()    # ✅ background token-rotation band

    new_refresh = r.session.refresh_token   # refresh token rotate hota hai
    saved_ok = False
    try:
        # ✅ Sliding expiry: har restore par expires_at aage badhao
        new_exp = datetime.now(timezone.utc) + timedelta(days=SESSION_VALID_DAYS)
        supabase_admin.table("user_sessions").update(
            {"refresh_token": new_refresh, "expires_at": new_exp.isoformat()}
        ).eq("token", token).execute()
        saved_ok = True
    except Exception:
        pass   # _saved_refresh_token set nahi karte -> _persist_rotated_refresh_token agli run me dobara try karega
    try:
        supabase.postgrest.auth(r.session.access_token)
    except Exception:
        pass

    st.session_state["user"] = r.user
    st.session_state["access_token"] = r.session.access_token
    st.session_state["_session_token"] = token
    if saved_ok:
        st.session_state["_saved_refresh_token"] = new_refresh
    else:
        st.session_state.pop("_saved_refresh_token", None)
    st.session_state.pop("role", None)
    st.session_state.pop("view_only", None)
    st.session_state.pop("_auth_debug", None)
    _browser_set_token(token)   # ✅ cookie + localStorage ki expiry bhi aage badhao


def restore_session_from_cookie() -> None:
    """main() ke bilkul shuru me call karo (login-check se pehle). Koi UI nahi dikhata —
    sirf ek 1px ka hidden browser-sync component render karta hai."""
    bs_state = _browser_sync_call()    # ✅ pehle component render (har run, same position), phir restore
    _restore_impl(bs_state)
    if st.session_state.get("user"):
        st.session_state.pop("_bs_waits", None)


def perform_logout() -> None:
    token = st.session_state.get("_session_token") or _cookie_token()
    _delete_session_token(token)
    _browser_clear_token()
    try:
        supabase.auth.sign_out()   # ab sirf is user ka client (per-user)
    except Exception:
        pass
    for key in ["user", "access_token", "login_state", "role", "view_only", "_sb_client",
                "_session_token", "_saved_refresh_token", "_role_checked_at", "_view_only_checked_at",
                "_session_checked_at", "_auth_debug", "_access_buses", "_db_cache"]:
        st.session_state.pop(key, None)
    st.session_state["_logged_out"] = True
    st.rerun()


# ──────────────────────────────────────────────
# ROLE HELPERS
# ──────────────────────────────────────────────
def get_current_role() -> str:
    """Returns: 'admin' | 'manager' | 'subordinate' | 'unknown'
    Role ROLE_CACHE_SECONDS tak cache hota hai, uske baad DB se dobara — demote/role-change jaldi lagta hai."""
    user = st.session_state.get("user")
    if not user:
        return "unknown"
    cached = st.session_state.get("role")
    if cached and (time.time() - st.session_state.get("_role_checked_at", 0)) < ROLE_CACHE_SECONDS:
        return cached
    try:
        res = supabase.table("user_roles").select("role").eq("user_id", user.id).execute()
    except Exception:
        return cached or "unknown"   # temporary DB error — purana role chalne do, naya privilege mat do
    if not res.data:
        # row nahi mili (user hata diya gaya ya RLS/session issue) -> koi role nahi
        st.session_state.pop("role", None)
        return "unknown"
    role = res.data[0]["role"]
    st.session_state["role"] = role
    st.session_state["_role_checked_at"] = time.time()
    return role


ALL_VEHICLES = all_buses()   # src/config/vehicles.py se


def get_accessible_vehicles() -> list:
    """Subordinate ke liye assigned vehicles, admin/manager ko sab"""
    user = st.session_state.get("user")
    if not user:
        return []

    role = get_current_role()
    if role in ("admin", "manager"):
        return ALL_VEHICLES
    # Per-session cache (role jaisa hi ROLE_CACHE_SECONDS) — routing/pages har rerun pe DB hit na karein
    cached = st.session_state.get("_access_buses")
    if cached is not None and cached[0] == user.id and (time.time() - cached[1]) < ROLE_CACHE_SECONDS:
        return list(cached[2])
    try:
        res = supabase.table("vehicle_access").select("bus_number").eq("user_id", user.id).execute()
    except Exception:
        return list(cached[2]) if cached and cached[0] == user.id else []   # DB error: purana access, naya nahi
    buses = [r["bus_number"] for r in res.data] if res.data else []
    st.session_state["_access_buses"] = (user.id, time.time(), buses)
    return list(buses)


def is_admin_or_manager() -> bool:
    return get_current_role() in ("admin", "manager")


# ──────────────────────────────────────────────
# VIEW-ONLY USER (user_roles.view_only = TRUE)
# ──────────────────────────────────────────────
def is_view_only() -> bool:
    """Admin/manager kabhi view-only nahi. Baaki sab ke liye user_roles.view_only; flag na mile ya DB error
    aaye to RESTRICTIVE (True) — pehle ye fail-open tha (column error/row na mile par edit allowed)."""
    user = st.session_state.get("user")
    if not user:
        return False
    if is_admin_or_manager():
        return False
    cached = st.session_state.get("view_only")
    if cached is not None and (time.time() - st.session_state.get("_view_only_checked_at", 0)) < ROLE_CACHE_SECONDS:
        return cached
    try:
        res = supabase.table("user_roles").select("view_only").eq("user_id", user.id).execute()
        flag = bool(res.data[0].get("view_only", False)) if res.data else True
    except Exception:
        return cached if cached is not None else True
    st.session_state["view_only"] = flag
    st.session_state["_view_only_checked_at"] = time.time()
    return flag


def can_see_finance() -> bool:
    """Income / Payment / Expenses / Salary / Bachat dekh sakta hai ya nahi."""
    return not is_view_only()


def get_product_access_flags() -> dict:
    """Current user ke product access flags fetch karo"""
    no_access = {
        "products_access": False,
        "products_view": False,
        "suppliers_view": False,
        "requirements_view": False,
    }
    user = st.session_state.get("user")
    if not user:
        return no_access
    if is_admin_or_manager():
        return {k: True for k in no_access}
    res = supabase.table("user_roles") \
        .select("products_access, products_view, suppliers_view, requirements_view") \
        .eq("user_id", user.id) \
        .execute()
    if res.data:
        return {k: bool(res.data[0].get(k, False)) for k in no_access}
    return no_access


def get_maintenance_access() -> bool:
    user = st.session_state.get("user")
    if not user:
        return False
    if is_admin_or_manager():
        return True
    res = supabase.table("user_roles").select("maintenance_access").eq("user_id", user.id).execute()
    if res.data:
        return bool(res.data[0].get("maintenance_access", False))
    return False


def get_bus_report_access() -> bool:
    """Bus Report access. 'bus_report_access' = user_roles table ka column."""
    user = st.session_state.get("user")
    if not user:
        return False
    if is_admin_or_manager():
        return True
    if is_view_only():
        return False
    res = supabase.table("user_roles").select("bus_report_access").eq("user_id", user.id).execute()
    if res.data:
        return bool(res.data[0].get("bus_report_access", False))
    return False


# ──────────────────────────────────────────────
# LOGIN PAGE
# ──────────────────────────────────────────────
def login_page():
    image_backgroung(overlay_color="rgba(20, 35, 70, 0.72)")

    st.markdown("""
        <style>
            [data-testid="stForm"] {
                background: rgba(15, 20, 40, 0.55);
                backdrop-filter: blur(14px);
                -webkit-backdrop-filter: blur(14px);
                border: 1px solid rgba(255,255,255,0.12);
                border-radius: 18px;
                padding: 28px 24px 12px 24px;
                box-shadow: 0 8px 32px rgba(0,0,0,0.35);
            }
            [data-testid="stForm"] button[kind="primary"] {
                background: linear-gradient(135deg, #7B8CFF 0%, #C566E8 100%) !important;
                border: none !important;
            }
            [data-testid="stForm"] button[kind="primary"]:hover {
                filter: brightness(1.1);
            }
            [data-testid="stHeader"],
            [data-testid="stToolbar"],
            [data-testid="stDecoration"],
            #MainMenu {
                display: none !important;
                height: 0 !important;
                visibility: hidden !important;
            }
            [data-testid="stAppViewContainer"] {
                overflow: hidden !important;
            }
            .block-container {
                padding-top: 1rem !important;
            }
            html, body {
                overflow: hidden !important;
            }
        </style>
    """, unsafe_allow_html=True)

    st.markdown("""
        <div style='text-align: center; padding: 8px 0 12px 0;'>
            <h1 style='color: white;'>🚌 Vehicle Maintenance</h1>
            <p style='color: rgba(255,255,255,0.65);'>Login to continue</p>
        </div>
    """, unsafe_allow_html=True)

    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        with st.form("login_form"):
            email = st.text_input("📧 Email", placeholder="you@example.com")
            password = st.text_input("🔒 Password", type="password", placeholder="••••••••")
            submit = st.form_submit_button("Login", width='stretch', type="primary")

        if submit:
            if not email or not password:
                st.warning("⚠️ Email aur password dono bharo.")
            else:
                try:
                    res = supabase.auth.sign_in_with_password({
                        "email": email,
                        "password": password,
                    })
                    _stop_auto_refresh()    # ✅ background token-rotation band (upar _stop_auto_refresh dekho)
                    st.session_state["user"] = res.user
                    st.session_state["access_token"] = res.session.access_token
                    st.session_state["login_state"] = None
                    st.session_state.pop("role", None)
                    st.session_state.pop("view_only", None)

                    # ✅ Persistent session (refresh_token DB me, browser localStorage me sirf random token)
                    _cleanup_expired_sessions()
                    token = _create_session_token(
                        res.user.id, res.user.email, res.session.refresh_token
                    )
                    st.session_state["_session_token"] = token
                    st.session_state["_saved_refresh_token"] = res.session.refresh_token
                    # ✅ cookie + localStorage me token _browser_sync() likhega (agli run me, har run render hota rehta hai)
                    st.session_state.pop("_logged_out", None)
                    st.session_state.pop("_auth_debug", None)
                    _browser_set_token(token)
                    st.rerun()
                except Exception as e:
                    err = str(e).lower()
                    if "invalid" in err or "credentials" in err:
                        st.error("❌ Email ya password galat hai.")
                    elif "email not confirmed" in err:
                        st.error("❌ Email confirm nahi hua — inbox check karo.")
                    else:
                        st.error(f"❌ Error: {e}")

        _dbg = st.session_state.get("_auth_debug")
        if _dbg:
            st.caption(f"🔍 {_dbg}")

        st.markdown("""
            <div style='text-align:center; margin-top: 20px; color: gray; font-size: 0.85rem;'>
                Doesn't have account? Contact Admin.
            </div>
        """, unsafe_allow_html=True)


# ──────────────────────────────────────────────
# LOGOUT (sidebar)
# ──────────────────────────────────────────────
def logout():
    with st.sidebar:
        user = st.session_state.get("user")
        role = get_current_role()
        if user:
            role_emoji = {"admin": "👑", "manager": "🧑‍💼", "subordinate": "👤"}.get(role, "👤")
            st.markdown(f"{role_emoji} **{user.email}**")
            st.markdown(f"`{role.upper()}`")
            st.divider()
        if st.button("🚪 Logout", width='stretch'):
            perform_logout()


def is_logged_in() -> bool:
    return "user" in st.session_state and st.session_state["user"] is not None
