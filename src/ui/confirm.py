import streamlit as st


def _set(**kw):
    for k, v in kw.items():
        st.session_state[k] = v


def confirm_button(label: str, key: str, message: str = "Pakka delete karna hai? Ye wapas nahi aayega.",
                   type: str = "secondary", **btn_kwargs) -> bool:
    """Do-step delete button. Pehle click pe 'Haan / Cancel' puchta hai; True SIRF tab lautata hai
    jab user 'Haan' dabaye. `if st.button(...)` ki jagah seedha `if confirm_button(...)` likho.
    (on_click callbacks use kiye hain, isliye fragment ke andar bhi bina st.rerun ke chalta hai.)"""
    ask, done = f"_cf_ask_{key}", f"_cf_done_{key}"
    if st.session_state.pop(done, False):
        st.button(label, key=key, type=type, on_click=_set, kwargs={ask: True}, **btn_kwargs)
        return True
    if not st.session_state.get(ask):
        st.button(label, key=key, type=type, on_click=_set, kwargs={ask: True}, **btn_kwargs)
        return False
    st.warning(message)
    c1, c2 = st.columns(2)
    c1.button("Haan, delete karo", key=f"{key}_yes", type="primary", icon=":material/delete:",
              on_click=_set, kwargs={ask: False, done: True}, width="stretch")
    c2.button("Cancel", key=f"{key}_no", icon=":material/close:",
              on_click=_set, kwargs={ask: False}, width="stretch")
    return False
