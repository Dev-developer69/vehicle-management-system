"""
Single source of truth — saari buses yahin define hoti hain.

Nayi bus add karni ho to SIRF is dict me ek entry jodo (aur Supabase me us bus ka access do).
Routing, access manager, expenses, maintenance, vehicle records, theme — sab yahin se bante hain.

Keys:
  fuel      : "Diesel" / "CNG"  (label + labelling dikhane ke liye)
  lf_663    : True -> Load Factor statement 0.663 divisor use karta hai (CNG jaisa), warna 0.676
  accent/bg : bus page ka theme (glow/dot color + dark base)
"""

VEHICLES = {
    "7389":   {"fuel": "Diesel", "lf_663": True,  "accent": "#FFB347", "bg": "#1E160A"},   # amber
    "2350":   {"fuel": "Diesel", "lf_663": False, "accent": "#A78BFA", "bg": "#14112A"},   # violet
    "0303":   {"fuel": "Diesel", "lf_663": False, "accent": "#38BDF8", "bg": "#0C1624"},   # sky
    "3131":   {"fuel": "Diesel", "lf_663": False, "accent": "#F472B6", "bg": "#220F1C"},   # pink
    "AT7389": {"fuel": "CNG",    "lf_663": True,  "accent": "#7B8CFF", "bg": "#101230"},   # indigo
}

DEFAULT_THEME = {"accent": "#8FD6B0", "bg": "#0E1220"}


def all_buses() -> list:
    return list(VEHICLES.keys())


def fuel_label(bus_number: str) -> str:
    return VEHICLES.get(bus_number, {}).get("fuel", "Diesel")


def theme(bus_number: str) -> dict:
    v = VEHICLES.get(bus_number)
    return {"accent": v["accent"], "bg": v["bg"]} if v else DEFAULT_THEME


def lf_663_buses() -> set:
    return {b for b, v in VEHICLES.items() if v.get("lf_663")}


# ── login_state routing (page_<bus> = vehicle records, <bus>_E = expenses) ──
def page_state(bus: str) -> str:
    return f"page_{bus}"


def expense_state(bus: str) -> str:
    return f"{bus}_E"


def parse_bus_route(state):
    """login_state -> (bus, 'page'|'expense') ya None (bus route nahi hai)."""
    if not isinstance(state, str):
        return None
    if state.startswith("page_") and state[5:] in VEHICLES:
        return state[5:], "page"
    if state.endswith("_E") and state[:-2] in VEHICLES:
        return state[:-2], "expense"
    return None
