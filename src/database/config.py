import streamlit as st
from supabase import Client, create_client

URL = st.secrets['SUPABASE_URL']

# Admin client — service role key (user create/delete + user_sessions ke liye)
supabase_admin: Client = create_client(URL, st.secrets['SUPABASE_SERVICE_KEY'])


def get_client() -> Client:
    """Har browser session ka apna anon client (shared nahi)."""
    if "_sb_client" not in st.session_state:
        st.session_state["_sb_client"] = create_client(URL, st.secrets['SUPABASE_API_KEY'])
    return st.session_state["_sb_client"]


class _ClientProxy:
    """supabase.table(...), supabase.auth... sab current user ke client pe forward."""
    def __getattr__(self, name):
        return getattr(get_client(), name)


# Regular client — baaki files mein `from src.database.config import supabase` waise hi chalega
supabase = _ClientProxy()
