import streamlit as st
from src.database.config import supabase, supabase_admin
from src.database.auth import get_current_role, is_admin_or_manager
from src.ui.bento_ui import bento_layout

ROLES = ["admin", "manager", "subordinate"]


# ══════════════════════════════════════════════
# DB HELPERS
# ══════════════════════════════════════════════
def _get_all_users():
    res = supabase.table("user_roles").select("*").execute()
    return res.data or []


from src.config.vehicles import all_buses


def _get_all_vehicles():
    return all_buses()


def _get_user_vehicles(user_id: str):
    res = supabase.table("vehicle_access").select("bus_number").eq("user_id", user_id).execute()
    return [r["bus_number"] for r in res.data] if res.data else []


def _grant_access(user_id: str, bus_number: str, granted_by: str):
    supabase.table("vehicle_access").upsert({
        "user_id":    user_id,
        "bus_number": bus_number,
        "granted_by": granted_by,
    }, on_conflict="user_id,bus_number").execute()


def _revoke_access(user_id: str, bus_number: str):
    supabase.table("vehicle_access").delete()\
        .eq("user_id", user_id)\
        .eq("bus_number", bus_number)\
        .execute()


def _add_user(email: str, password: str, role: str):
    res = supabase_admin.auth.admin.create_user({
        "email":         email,
        "password":      password,
        "email_confirm": True,
    })
    user_id = res.user.id
    supabase.table("user_roles").upsert({
        "user_id":            user_id,
        "email":              email,
        "role":               role,
        "products_access":    False,
        "products_view":      False,
        "suppliers_view":     False,
        "requirements_view":  False,
        "maintenance_access": False,
        "bus_report_access":  False,
    }, on_conflict="user_id").execute()
    return user_id


def _delete_user(user_id: str):
    supabase_admin.auth.admin.delete_user(user_id)
    supabase.table("user_roles").delete().eq("user_id", user_id).execute()
    supabase.table("vehicle_access").delete().eq("user_id", user_id).execute()
    supabase_admin.table("user_sessions").delete().eq("user_id", user_id).execute()   # login sessions bhi hatao


def _force_logout(user_id: str) -> None:
    """Is user ke saare login sessions (saare devices) hata do. Live session bhi ~1 min me logout ho jata hai (auth.py)."""
    supabase_admin.table("user_sessions").delete().eq("user_id", user_id).execute()


def _audit(action: str, target: str = "", details: dict = None) -> None:
    """Security audit log — kisne, kya, kispe badla. 'audit_log' table na ho ya error aaye to chupchap skip (kaam nahi rukta)."""
    try:
        actor = getattr(st.session_state.get("user"), "email", None)
        supabase_admin.table("audit_log").insert({
            "actor_email": actor, "action": action, "target_email": target, "details": details or {},
        }).execute()
    except Exception:
        pass


def _get_audit_log(limit: int = 50):
    """Latest audit entries. None = table nahi bani / padh nahi paye."""
    try:
        res = supabase_admin.table("audit_log").select("*").order("created_at", desc=True).limit(limit).execute()
        return res.data or []
    except Exception:
        return None


def _credential_problem(email: str, password: str):
    """Naye user ke email/password ki basic checks. None = theek, warna problem ka message."""
    e = (email or "").strip()
    if "@" not in e or "." not in e.split("@")[-1]:
        return "Email sahi format me daalo."
    if len(password) < 8:
        return "Password kam se kam 8 characters ka rakho."
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "Password me letter aur number dono hone chahiye."
    return None


def _update_role(user_id: str, new_role: str) -> bool:
    """Role update karta hai. True = row update hui; False = kuch update nahi hua
    (jaise RLS/permission ki wajah se) — caller error dikha sakta hai."""
    res = supabase.table("user_roles").update({"role": new_role}).eq("user_id", user_id).execute()
    return bool(res.data)


def _get_product_access_flags(user_id: str) -> dict:
    res = supabase.table("user_roles") \
        .select("products_access, products_view, suppliers_view, requirements_view") \
        .eq("user_id", user_id).execute()
    if res.data:
        return {
            "products_access":   bool(res.data[0].get("products_access", False)),
            "products_view":     bool(res.data[0].get("products_view", False)),
            "suppliers_view":    bool(res.data[0].get("suppliers_view", False)),
            "requirements_view": bool(res.data[0].get("requirements_view", False)),
        }
    return {
        "products_access": False, "products_view": False,
        "suppliers_view": False,  "requirements_view": False,
    }


def _set_product_access_flags(user_id: str, flags: dict):
    supabase.table("user_roles").update(flags).eq("user_id", user_id).execute()


def _get_maintenance_access(user_id: str) -> bool:
    res = supabase.table("user_roles").select("maintenance_access").eq("user_id", user_id).execute()
    return bool(res.data[0].get("maintenance_access", False)) if res.data else False


def _set_maintenance_access(user_id: str, value: bool):
    supabase.table("user_roles").update({"maintenance_access": value}).eq("user_id", user_id).execute()


def _get_bus_report_access(user_id: str) -> bool:
    res = supabase.table("user_roles").select("bus_report_access").eq("user_id", user_id).execute()
    return bool(res.data[0].get("bus_report_access", False)) if res.data else False


def _set_bus_report_access(user_id: str, value: bool):
    supabase.table("user_roles").update({"bus_report_access": value}).eq("user_id", user_id).execute()


def _set_view_only(user_id: str, value: bool) -> bool:
    """user_roles.view_only — TRUE = sirf dekh sakta hai (edit nahi, Income/Payment/Bus Report nahi dikhta);
    FALSE = apni allowed buses me data add/edit kar sakta hai. auth.is_view_only() isi column ko padhta hai.
    True = save ho gaya; False = fail (error screen par dikhaya jata hai)."""
    try:
        supabase.table("user_roles").update({"view_only": bool(value)}).eq("user_id", user_id).execute()
        return True
    except Exception as e:
        st.error(f"❌ View-only setting save nahi hui (user_roles me 'view_only' column hai?): {e}")
        return False


# ══════════════════════════════════════════════
# ACCESS MANAGER PAGE
# ══════════════════════════════════════════════

def access_manager_page():
    bento_layout()
    col1, col2 = st.columns(2)
    with col1:
        if st.button('Home page', type='secondary', width='stretch',
                     icon=':material/home:', shortcut='control+backspace'):
            st.session_state['login_state'] = None
            st.rerun()

    if not is_admin_or_manager():
        st.error("❌ Access denied. Admin ya Manager hi yeh page dekh sakte hain.")
        return

    role         = get_current_role()
    current_user = st.session_state.get("user")
    my_id        = getattr(current_user, "id", None)

    st.markdown("## 👥 Access Manager")

    tab1, tab2 = st.tabs(["🧑‍💼 Users & Roles", "🚌 Vehicle Access"])

    # ── TAB 1: Users & Roles ──
    with tab1:
        st.markdown("### All Users")
        users = _get_all_users()

        if not users:
            st.info("Koi user nahi mila. Pehle user add karo.")
        else:
            for u in users:
                with st.expander(f"{u['email']}  —  `{u['role'].upper()}`"):
                    if role == "admin":
                        cur_role = u["role"] if u["role"] in ROLES else "subordinate"
                        sel_role = st.selectbox(
                            "Role",
                            ROLES,
                            index=ROLES.index(cur_role),
                            key=f"role_{u['user_id']}",
                        )

                        # Apna khud ka admin role hata diya to admin access hi chala jayega — block
                        self_demote = (u["user_id"] == my_id) and sel_role != "admin"
                        if self_demote:
                            st.warning("⚠️ Apna khud ka admin role nahi hata sakte — access chala jayega.")

                        if st.button(
                            "💾 Save Role",
                            key=f"save_role_{u['user_id']}",
                            type="primary",
                            disabled=(sel_role == u["role"]) or self_demote,
                        ):
                            ok, err = False, None
                            try:
                                ok = _update_role(u["user_id"], sel_role)
                            except Exception as e:
                                err = e
                            if err is not None:
                                st.error(f"❌ Role update fail: {err}")
                            elif not ok:
                                st.error("❌ Role update nahi hua — permissions (RLS) check karo.")
                            else:
                                _audit("role_change", u["email"], {"from": u["role"], "to": sel_role})
                                st.toast(f"✅ {u['email']} ka role {sel_role} ho gaya")
                                st.rerun()

                        if st.button(
                            "🚪 Force logout (saare devices)",
                            key=f"force_{u['user_id']}",
                            disabled=(u["user_id"] == my_id),
                            help="Is user ke saare login sessions hata deta hai — live session bhi ~1 min me logout ho jata hai.",
                        ):
                            try:
                                _force_logout(u["user_id"])
                                _audit("force_logout", u["email"])
                                st.toast(f"✅ {u['email']} ke saare sessions hata diye")
                            except Exception as e:
                                st.error(f"❌ Force logout fail: {e}")
                    else:
                        st.caption("Sirf admin role badal sakta hai.")

        st.divider()
        st.markdown("### ➕ Add New User")
        c1, c2, c3 = st.columns([2, 2, 1])
        with c1:
            new_email = st.text_input("Email", key="new_email")
        with c2:
            new_pass = st.text_input("Password", type="password", key="new_pass")
        with c3:
            if role == "admin":
                new_role = st.selectbox("Role", ["subordinate", "manager", "admin"], key="new_role")
            else:
                new_role = "subordinate"
                st.markdown("<br>**Role:** Subordinate", unsafe_allow_html=True)

        if st.button("➕ Create User", type="primary"):
            _problem = _credential_problem(new_email, new_pass) if (new_email and new_pass) else None
            if not new_email or not new_pass:
                st.warning("⚠️ Email aur password bharo.")
            elif _problem:
                st.warning(f"⚠️ {_problem}")
            else:
                try:
                    uid = _add_user(new_email.strip(), new_pass, new_role)
                    _audit("create_user", new_email.strip(), {"role": new_role})
                    st.success(f"✅ User `{new_email}` created as `{new_role}`!")
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ Error: {e}")
        if role == "admin":
            st.divider()
            with st.expander("📜 Recent changes (audit log)"):
                _log = _get_audit_log()
                if _log is None:
                    st.caption("audit_log table abhi nahi bani — SQL chalao (niche reply me diya hai).")
                elif not _log:
                    st.caption("Abhi koi entry nahi.")
                else:
                    st.dataframe(
                        [{"Time": str(r.get("created_at", ""))[:19].replace("T", " "), "By": r.get("actor_email"),
                          "Action": r.get("action"), "User": r.get("target_email"), "Details": str(r.get("details") or "")}
                         for r in _log],
                        hide_index=True, width='stretch',
                    )

    # ── TAB 2: Vehicle Access ──

    with tab2:
        st.markdown("### Assign Vehicles & Access to Subordinates")

        users     = _get_all_users()
        subs      = [u for u in users if u["role"] == "subordinate"]
        all_buses = _get_all_vehicles()

        if not subs:
            st.info("Koi subordinate nahi hai. Pehle user add karo.")
            return

        for u in subs:
            _is_vo = bool(u.get("view_only", False))
            with st.expander(f"🧑 {u['email']}  —  {'👁️ View-only' if _is_vo else '✏️ Edit'}"):

                # ── Vehicle Access ──
                st.markdown("**🚌 Vehicle Access**")
                current_buses = _get_user_vehicles(u["user_id"])
                c1, c2 = st.columns([3, 1])
                with c1:
                    to_grant = st.multiselect(
                        "Vehicles assign karo",
                        options=all_buses,
                        default=current_buses,
                        key=f"va_{u['user_id']}",
                    )
                if not to_grant:
                    st.caption("⚠️ Koi vehicle assign nahi hai — is user ko kuch nahi dikhega.")

                st.markdown("---")

                # ── Data Access Mode (View-only ya Edit) ──
                st.markdown("**✏️ Data Access Mode**")
                vo = st.checkbox(
                    "👁️ View-only (sirf dekh sakta hai — edit nahi, Income/Payment/Bus Report nahi dikhega)",
                    value=_is_vo,
                    key=f"vo2_{u['user_id']}",
                    help="Tick hata do to ye subordinate apni allowed vehicles me data add/edit kar sakta hai "
                         "(Income/Payment bhi dikhega). Dikhengi sirf wahi vehicles jo upar assign ki hain.",
                )
                if vo:
                    st.caption("👁️ Sirf assigned vehicles dikhengi, par sirf dekh sakta hai.")
                else:
                    st.caption("✅ Sirf assigned vehicles dikhengi, aur unme data add/edit kar sakta hai.")

                st.markdown("---")

                # ── Products Access ──
                st.markdown("**📦 Products Manager Access**")
                flags = _get_product_access_flags(u["user_id"])

                pa = st.checkbox(
                    "Products Manager khol sakte hain",
                    value=flags["products_access"],
                    key=f"pa2_{u['user_id']}",
                )
                if pa:
                    pc1, pc2, pc3 = st.columns(3)
                    with pc1:
                        pv = st.checkbox("🛒 Product Details",
                                        value=flags["products_view"],
                                        key=f"pv2_{u['user_id']}")
                    with pc2:
                        sv = st.checkbox("🏭 Supplier Details",
                                        value=flags["suppliers_view"],
                                        key=f"sv2_{u['user_id']}")
                    with pc3:
                        rv = st.checkbox("📋 Requirements",
                                        value=flags["requirements_view"],
                                        key=f"rv2_{u['user_id']}")
                else:
                    pv = sv = rv = False

                st.markdown("---")

                # ── Maintenance Access ──
                st.markdown("**🔧 Maintenance Manager Access**")
                ma = st.checkbox(
                    "Maintenance Manager khol sakte hain",
                    value=_get_maintenance_access(u["user_id"]),
                    key=f"ma2_{u['user_id']}",
                )

                st.markdown("---")

                # ── Bus Report Access ──
                st.markdown("**🚌 Bus Report Access**")
                ba = st.checkbox(
                    "Bus Report khol sakte hain",
                    value=_get_bus_report_access(u["user_id"]),
                    key=f"ba2_{u['user_id']}",
                )

                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("💾 Save All", key=f"save_va_{u['user_id']}", 
                            type="primary", width='stretch'):
                    # Vehicle access save
                    for bus in to_grant:
                        if bus not in current_buses:
                            _grant_access(u["user_id"], bus, current_user.id)
                    for bus in current_buses:
                        if bus not in to_grant:
                            _revoke_access(u["user_id"], bus)

                    # Products access save
                    _set_product_access_flags(u["user_id"], {
                        "products_access":   pa,
                        "products_view":     pv,
                        "suppliers_view":    sv,
                        "requirements_view": rv,
                    })

                    # Maintenance access save
                    _set_maintenance_access(u["user_id"], ma)

                    # Bus report access save
                    _set_bus_report_access(u["user_id"], ba)

                    # View-only / Edit mode save
                    if _set_view_only(u["user_id"], vo):
                        _audit("access_update", u["email"], {
                            "vehicles": sorted(to_grant), "view_only": vo, "products": pa, "maintenance": ma, "bus_report": ba,
                        })
                        st.success("✅ Access updated! (User ko naya access ~1 min me ya refresh/dobara login par milega)")
                        st.rerun()
