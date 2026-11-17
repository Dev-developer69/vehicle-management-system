import time
import uuid
from datetime import datetime, timedelta, timezone

import streamlit as st
import json
import streamlit.components.v1 as components

from src.database.config import supabase, supabase_admin
from src.ui.home_base_layout import image_backgroung


# ──────────────────────────────────────────────
# PERSISTENT LOGIN SESSION (cookie + localStorage backup + DB)
# Browser me sirf random token; DB ('user_sessions') me us token ke saath Supabase refresh_token.
# Restart/redeploy ke baad token se Supabase session wapas bana lete hain (RLS queries ke liye).
#
# ✅ READ  = server side, seedha st.context.cookies se (synchronous — koi wait/race nahi).
# ✅ WRITE = chhota JS (_browser_sync) token ko cookie + localStorage dono me rakhta hai.
#    Cookie browser ne uda di ho aur localStorage me token ho to JS cookie dobara bana ke page
#    ek baar reload kar deta hai (loop-guard ke saath) -> login bacha rehta hai.
# ✅ Sliding expiry: app khulte hi DB expires_at + cookie aage badh jata hai (SESSION_VALID_DAYS).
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
# ✅ Security: role / view-only / session ka cache itni der baad DB se dobara check hota hai.
# Isse admin ne kisi ka role/access badla ya "Force logout" kiya to live session par bhi ~1 min me asar padta hai.
ROLE_CACHE_SECONDS = 60
SESSION_CHECK_SECONDS = 60

# In error words ka matlab: refresh token hamesha ke liye bekaar (galat/already used/revoked) -> session hatao.
# Network jaise temporary error par session delete NAHI karte (agle refresh pe dobara try hoga).
_PERMANENT_AUTH_ERRORS = ("invalid", "already used", "not found", "expired", "revoked", "refresh_token")


# ──────────────────────────────────────────────
# Browser sync (cookie + localStorage)
# ──────────────────────────────────────────────
_SYNC_JS = """
<script>
(function () {
  var K = %KEY%, ACTION = %ACTION%, DAYS = %DAYS%, P = window.parent;
  function getCookie() {
    var m = P.document.cookie.match(new RegExp('(?:^|; )' + K + '=([^;]*)'));
    return m ? decodeURIComponent(m[1]) : null;
  }
  function setCookie(v) {
    var secure = P.location.protocol === 'https:' ? '; Secure' : '';
    P.document.cookie = K + '=' + encodeURIComponent(v) + '; path=/; max-age=' + (DAYS * 86400) + '; SameSite=Lax' + secure;
  }
  function delCookie() { P.document.cookie = K + '=; path=/; max-age=0; SameSite=Lax'; }
  function ssRemove() { try { P.sessionStorage.removeItem('vms_reloaded'); } catch (e) {} }
  try {
    var ls = null;
    try { ls = P.localStorage.getItem(K); } catch (e) {}
    if (ACTION.indexOf('set:') === 0) {
      var t = ACTION.slice(4);
      setCookie(t);
      try { P.localStorage.setItem(K, t); } catch (e) {}
      ssRemove();
    } else if (ACTION === 'clear') {
      delCookie();
      try { P.localStorage.removeItem(K); } catch (e) {}
      ssRemove();
    } else {
      var ck = getCookie();
      if (!ck && ls) {
        var done = null;
        try { done = P.sessionStorage.getItem('vms_reloaded'); } catch (e) {}
        if (!done) {
          setCookie(ls);
          try { P.sessionStorage.setItem('vms_reloaded', '1'); } catch (e) {}
          P.location.reload();
        }
      } else if (ck) {
        ssRemove();
        if (!ls) { try { P.localStorage.setItem(K, ck); } catch (e) {} }
      }
    }
  } catch (e) {}
})();
</script>
"""


def _browser_sync() -> None:
    """Har run me (restore ke baad) render hota hai. Content tabhi badalta hai jab action badle,
    isliye JS page-load par ek hi baar chalta hai (aur action badalne par dobara)."""
    action = st.session_state.get("_ls_action", "none")
    js = (_SYNC_JS.replace("%KEY%", json.dumps(SESSION_STORAGE_KEY))
                  .replace("%ACTION%", json.dumps(action))
                  .replace("%DAYS%", str(SESSION_VALID_DAYS))).strip()
    try:
        if hasattr(st, "iframe"):
            st.iframe(js, height=1)          # naye Streamlit me components.html deprecated hai
        else:
            components.html(js, height=0)
    except Exception:
        pass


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


def _restore_impl() -> None:
    if st.session_state.get("user"):
        _persist_rotated_refresh_token()   # ✅ rotate hua token DB me bhi rakho
        _enforce_session_still_valid()     # ✅ Force logout / revoked session
        return

    if st.session_state.get("_logged_out"):
        return   # is session me abhi logout hua hai — purani cookie (page-load wali) se wapas login nahi

    token = _cookie_token()
    print(f"[auth] cookie token present: {bool(token)}")
    if not token:
        st.session_state["_auth_debug"] = ("Browser me saved login nahi mila — agar localStorage me token ho "
                                           "to page ek baar apne aap reload hoga.")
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
    try:
        r = supabase.auth.refresh_session(refresh_token)
    except Exception as e:
        print(f"[auth] refresh_session failed: {e}")
        msg = str(e).lower()
        st.session_state["_auth_debug"] = f"Session refresh fail: {e}"
        if any(k in msg for k in _PERMANENT_AUTH_ERRORS):
            # token hamesha ke liye bekaar -> session hatao, user ko dobara login karna padega
            _delete_session_token(token)
            _browser_clear_token()
        # warna (network/temporary) -> session rehne do, agli refresh pe dobara try hoga
        return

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
    """main() ke bilkul shuru me call karo (login-check se pehle). Ye koi UI nahi dikhata,
    sirf ek 1px ka hidden sync-frame render karta hai."""
    _restore_impl()
    _browser_sync()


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
                "_session_checked_at", "_auth_debug"]:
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


ALL_VEHICLES = ["7389", "2350", "0303", "3131", "AT7389"]


def get_accessible_vehicles() -> list:
    """Subordinate ke liye assigned vehicles, admin/manager ko sab"""
    user = st.session_state.get("user")
    if not user:
        return []

    role = get_current_role()
    if role in ("admin", "manager"):
        return ALL_VEHICLES
    res = supabase.table("vehicle_access").select("bus_number").eq("user_id", user.id).execute()
    return [r["bus_number"] for r in res.data] if res.data else []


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
