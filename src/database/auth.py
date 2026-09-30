import streamlit as st
import uuid
from datetime import datetime, timedelta, timezone
import extra_streamlit_components as stx
from src.database.config import supabase
from src.ui.home_base_layout import image_backgroung


# ──────────────────────────────────────────────
# PERSISTENT LOGIN SESSION (cookie + DB) — reload/browser-close ke baad
# bhi login state na ude. st.session_state browser-refresh par reset ho
# jaata hai (sirf in-memory hai), isliye ek chhota random token browser
# cookie me store karte hain aur uska record 'user_sessions' table me
# rakhte hain — reload hote hi cookie se token padh ke session restore
# ho jaata hai.
#─────────────────────────
SESSION_COOKIE_NAME = "vms_session_token"
SESSION_VALID_DAYS  = 7


def get_cookie_manager():
    """Ek hi CookieManager instance poore app-run ke liye — session_state
    me cache karte hain taaki har rerun par naya JS component na bane."""
    if "cookie_manager" not in st.session_state:
        st.session_state["cookie_manager"] = stx.CookieManager(key="vms_cookie_manager")
    return st.session_state["cookie_manager"]


def _create_session_token(user_id: str, user_email: str) -> str:
    """Naya session token banata hai aur DB me save karta hai — cookie
    sirf isi random token ko store karta hai, koi sensitive info nahi."""
    token = str(uuid.uuid4())
    expires_at = (datetime.now(timezone.utc) + timedelta(days=SESSION_VALID_DAYS)).isoformat()
    supabase.table("user_sessions").insert({
        "token": token, "user_id": user_id, "user_email": user_email, "expires_at": expires_at,
    }).execute()
    return token


def _delete_session_token(token: str) -> None:
    if not token:
        return
    try:
        supabase.table("user_sessions").delete().eq("token", token).execute()
    except Exception:
        pass  # session already gone ya DB error — logout ko block nahi karna


def restore_session_from_cookie() -> None:
    """App ke main() ke bilkul shuru me call karo (login-check se pehle).
    Agar browser cookie me valid session-token mile, session_state["user"]
    restore kar deta hai — taaki page reload par login state na ude.

    NOTE: CookieManager ek JS component hai — pehle render pe cookie value
    None aa sakti hai (component abhi browser me mount ho raha hota hai).
    Streamlit ka natural rerun-cycle agli baar sahi value de deta hai,
    isliye yahan explicit retry/wait ki zaroorat nahi — bas agli baar
    is function ko phir call karoge to sahi restore ho jaayega."""
    if st.session_state.get("user"):
        return  # is run me already logged in — kuch karne ki zaroorat nahi

    cookie_manager = get_cookie_manager()
    token = cookie_manager.get(SESSION_COOKIE_NAME)
    if not token:
        return

    try:
        res = supabase.table("user_sessions").select("*").eq("token", token).execute()
    except Exception:
        return
    if not res.data:
        return

    session = res.data[0]
    try:
        expires_at = datetime.fromisoformat(session["expires_at"])
    except (TypeError, ValueError):
        return
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        _delete_session_token(token)
        cookie_manager.delete(SESSION_COOKIE_NAME, key="expire_session_cookie")
        return

    # ✅ Lightweight user-like object — poore app me sirf .id aur .email
    # chahiye hote hain (Supabase ke asal User object jaisa hi shape).
    st.session_state["user"] = type("RestoredUser", (), {
        "id": session["user_id"], "email": session["user_email"],
    })()
    st.session_state["access_token"] = token
    st.session_state.pop("role", None)  # get_current_role() dobara DB se fetch kar lega


def perform_logout() -> None:
    """Logout ka poora flow — cookie + DB session dono clear karta hai,
    phir Supabase se bhi sign-out. Sidebar (app.py) aur login-page (yahan
    ka logout()) dono isi ko call karte hain, taaki logic ek hi jagah rahe."""
    cookie_manager = get_cookie_manager()
    token = cookie_manager.get(SESSION_COOKIE_NAME)
    _delete_session_token(token)
    cookie_manager.delete(SESSION_COOKIE_NAME, key="delete_session_cookie")
    try:
        supabase.auth.sign_out()
    except Exception:
        pass
    for key in ["user", "access_token", "login_state", "role"]:
        st.session_state.pop(key, None)
    st.rerun()


# ──────────────────────────────────────────────
# ROLE HELPERS
# ──────────────────────────────────────────────
def get_current_role() -> str:
    """Returns: 'admin' | 'manager' | 'subordinate' | 'unknown'"""
    user = st.session_state.get("user")
    if not user:
        return "unknown"
    role_data = st.session_state.get("role")
    if role_data:
        return role_data
    # fetch from DB
    res = supabase.table("user_roles").select("role").eq("user_id", user.id).execute()
    role = res.data[0]["role"] if res.data else "subordinate"
    st.session_state["role"] = role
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
    else:
        res = supabase.table("vehicle_access").select("bus_number").eq("user_id", user.id).execute()
        return [r["bus_number"] for r in res.data] if res.data else []


def is_admin_or_manager() -> bool:
    return get_current_role() in ("admin", "manager")


def get_product_access_flags() -> dict:
    """Current user ke product access flags fetch karo"""
    user = st.session_state.get("user")
    if not user:
        return {
            "products_access":   False,
            "products_view":     False,
            "suppliers_view":    False,
            "requirements_view": False,
        }
    # Admin/Manager ko sab access
    if is_admin_or_manager():
        return {
            "products_access":   True,
            "products_view":     True,
            "suppliers_view":    True,
            "requirements_view": True,
        }
    # Subordinate — DB se fetch karo
    res = supabase.table("user_roles") \
        .select("products_access, products_view, suppliers_view, requirements_view") \
        .eq("user_id", user.id) \
        .execute()
    if res.data:
        return {
            "products_access":   bool(res.data[0].get("products_access", False)),
            "products_view":     bool(res.data[0].get("products_view", False)),
            "suppliers_view":    bool(res.data[0].get("suppliers_view", False)),
            "requirements_view": bool(res.data[0].get("requirements_view", False)),
        }
    return {
        "products_access":   False,
        "products_view":     False,
        "suppliers_view":    False,
        "requirements_view": False,
    }

def get_maintenance_access() -> bool:
    """Current user ko Maintenance Manager access hai ya nahi"""
    user = st.session_state.get("user")
    if not user:
        return False
    # Admin/Manager ko hamesha access
    if is_admin_or_manager():
        return True
    # Subordinate — DB se fetch karo
    res = supabase.table("user_roles") \
        .select("maintenance_access") \
        .eq("user_id", user.id) \
        .execute()
    if res.data:
        return bool(res.data[0].get("maintenance_access", False))
    return False

# ──────────────────────────────────────────────
# LOGIN PAGE
# ──────────────────────────────────────────────
def login_page():
    image_backgroung(overlay_color="rgba(20, 35, 70, 0.72)")  # black ki jagah navy-blue tint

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
            email    = st.text_input("📧 Email", placeholder="you@example.com")
            password = st.text_input("🔒 Password", type="password", placeholder="••••••••")
            submit   = st.form_submit_button("Login", width='stretch', type="primary")

        if submit:
            if not email or not password:
                st.warning("⚠️ Email aur password dono bharo.")
            else:
                try:
                    res = supabase.auth.sign_in_with_password({
                        "email":    email,
                        "password": password,
                    })
                    st.session_state["user"]         = res.user
                    st.session_state["access_token"] = res.session.access_token
                    st.session_state["login_state"]  = None
                    st.session_state.pop("role", None)

                    # ✅ Persistent cookie session — page reload ya browser
                    # dobara kholne par bhi login state bana rahega, jab tak
                    # SESSION_VALID_DAYS na guzar jaayein ya logout na kiya jaaye.
                    token = _create_session_token(res.user.id, res.user.email)
                    get_cookie_manager().set(
                        SESSION_COOKIE_NAME, token,
                        expires_at=datetime.now(timezone.utc) + timedelta(days=SESSION_VALID_DAYS),
                        key="set_session_cookie",
                    )
                    st.rerun()
                except Exception as e:
                    err = str(e).lower()
                    if "invalid" in err or "credentials" in err:
                        st.error("❌ Email ya password galat hai.")
                    elif "email not confirmed" in err:
                        st.error("❌ Email confirm nahi hua — inbox check karo.")
                    else:
                        st.error(f"❌ Error: {e}")

        st.markdown("""
            <div style='text-align:center; margin-top: 20px; color: gray; font-size: 0.85rem;'>
                Doesn't have account? Contact Admin.
            </div>
        """, unsafe_allow_html=True)

# ──────────────────────────────────────────────
# LOGOUT
# ──────────────────────────────────────────────
def logout():
    """Sidebar mein logout button"""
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


# ──────────────────────────────────────────────
# IS LOGGED IN
# ──────────────────────────────────────────────
def is_logged_in() -> bool:
    return "user" in st.session_state and st.session_state["user"] is not None
