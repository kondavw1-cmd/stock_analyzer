from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from config.settings import REPO_DIR
from src.ui import auth as auth_module
from src.ui.auth import has_permission
from src.ui.components import render_page_header_and_kpis

GUIDELINES_LOCAL_FILE = Path(REPO_DIR) / "config" / "trading_guidelines.json"

BASE_GUIDELINES: dict[str, str] = {
    "entry": """### Cup & Handle / Flag & Pole Breakouts
*Surfing is nothing but Flag & Pole breakouts.*

- **FBO Rule:** If the first candle is **FBO**, the next alert will be on the **next ATH**, not on the previous TLBO ATH.
- **Order Window:** Entries **only on Wed / Thu / Fri strictly — GTT Orders**.

#### First 50%
1. Put alert on **ATH** price and repeat the alert if you haven't taken the order so far.
2. Do in-depth analysis when alert gets hit (including **BuMom checks**).
3. Enter only if close of the weekly candle is likely to close above previous ATH, **ONLY on Wed/Thu/Fri, 14:15 hourly candle closing price**.
  - If alert got hit on **Friday** and closing above ATH, take trade at **15:00 pm**.
  - If alert got hit on **Wednesday**, decide to enter either on **Thu or Fri @ 15:00**.
  - If alert got hit on **Thursday**, enter **Fri @ 15:00**.
  - If alert got hit on **Mon/Tue**, decide to enter either **Wed/Thu/Fri @ 15:00**.
- If first candle is **FBO**, then next alert will be on **next ATH**, not on previous TLBO ATH.
- If re-entry after profit book **90%** with **F&P BO**, take only **40%** of stocks, as **10%** is already in trade left over from previous profit booking.

#### Next 50%
*Whichever comes first, take entry — either Re-test or Solid Green Candle.*
1. Enter only on **SOLID GREEN CONFIRMATION** candle which is getting close above the previous breakout candle, **ONLY on Wed/Thu/Fri, 14:15 hourly candle closing price**.
2. Enter only on **RE-TESTING CANDLE CLOSE** above the previous ATH/TLBO, **ONLY on Fri, 14:15 hourly candle closing price**.
""",
    "loss": """### Cup & Handle / Flag & Pole Breakouts

1. **Time Stop Loss:** 4th week on closing basis on **14:15 hourly candle closing basis**, if no momentum after 3 weeks sideways candles.
2. **Defined Stop Loss:** When defined stop loss hits (based on **LAC**, e.g. **15%** overall, means **1%** on each stock).
3. **Review Action:** When `REVIEW ACTION` shows **EXIT / REPLACE**.
""",
    "profit": """### Cup & Handle / Flag & Pole Breakouts

- **Trailing SL Hit:** **5 / 13 / 26 EMA** crossover on weekly candle closing, **Fri @ 15:00** — take market order of **90%** stocks.
1. **Sideways Consolidation:** From a certain ATH, after **2 consecutive weeks** sideways below previous ATH, look for **3rd week** and exit **90%** stocks every **Friday @ 15:00**.
2. **Churning:** Churning on alternate Fridays to allowed allocations — First Entry **50% (3.25%)** & Complete Entry **6.25%**.
3. **Target 1:** If Target 1 gets hit, exit **90%** stocks to observe the trend.
4. **Indicator / EMA Exit:** If any exit criteria triggers w.r.t. indicator/EMA, do proper checks and exit if you see any reversal signal.
""",
    "reentry": """### Re-Entry Rules

1. Put alert on previous **ATH above 5%**.
2. Confirm tranche sizing and remaining allocation caps before placing orders.
""",
}

DEFAULT_GUIDELINES_BY_UNIVERSE: dict[str, dict[str, str]] = {
    "nifty_750": copy.deepcopy(BASE_GUIDELINES),
    "nifty_751_1000": {
        "entry": """### Nifty 751-1000 (Mid / Small-Cap) — Breakout & Tranche Rules
- **Liquidity Gate:** Require clean volume expansion and tight spreads before placing GTT alerts.
- **Order Window:** Entries **only on Wed / Thu / Fri — GTT Orders** (avoid illiquid Monday opens).
- **Tranche Sizing:** Start with **33%–50%** of the universe cap; scale remaining tranches only after weekly close holds above breakout.
- **FBO Rule:** Treat a failed breakout (FBO) as invalid; wait for a fresh base rather than chasing the prior ATH.
""",
        "loss": """### Nifty 751-1000 — Risk & Gap Controls
1. **Hard Stop Loss:** Honor defined SL strictly — mid/small-caps gap harder than Nifty 750 names.
2. **Time Stop:** Exit if no follow-through after **3 weeks** of sideways action.
3. **Review Action:** Exit/replace immediately on `EXIT / REPLACE` flags.
""",
        "profit": """### Nifty 751-1000 — Profit Booking
1. **Partial Trim:** Book **50%–90%** into sharp momentum spikes or Target 1.
2. **EMA Guard:** Exit **90%** on weekly close below **5 / 13 / 26 EMA** (Fri @ 15:00).
""",
        "reentry": """### Nifty 751-1000 — Re-Entry Rules
1. Require a fresh consolidation base and confirmed liquidity before re-entering.
2. Cap re-entry size to remaining allocation headroom.
""",
    },
}

TAB_SPECS: list[tuple[str, str]] = [
    ("entry", "Entry Finetuning"),
    ("loss", "Loss Booking"),
    ("profit", "Profit Booking"),
    ("reentry", "Re-Entry"),
]


def _normalize_universe_key(
    universe_label: str | None = None,
    group_cfg: dict[str, Any] | None = None,
) -> str:
    raw = ""
    if isinstance(group_cfg, dict):
        raw = str(group_cfg.get("key_prefix") or group_cfg.get("key") or "").strip()
    if not raw and universe_label:
        raw = str(universe_label).strip()
    slug = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")

    if slug in {"nifty_750", "750"}:
        return "nifty_750"
    if slug in {"nifty_751_1000", "nifty_1000_ex_750", "751_1000", "751_to_1000"}:
        return "nifty_751_1000"
    return slug or "nifty_750"


def _resolve_active_universe_from_session() -> tuple[str | None, dict[str, Any] | None]:
    for key in ("active_universe_group", "selected_group", "universe_group", "current_group"):
        val = st.session_state.get(key)
        if isinstance(val, dict):
            label = val.get("label") or val.get("name") or val.get("title")
            return (str(label) if label else None), val
        if isinstance(val, str) and val.strip():
            return val.strip(), None
    return None, None


def _default_for_universe(universe_key: str) -> dict[str, str]:
    preset = DEFAULT_GUIDELINES_BY_UNIVERSE.get(universe_key)
    if preset:
        return copy.deepcopy(preset)
    return copy.deepcopy(BASE_GUIDELINES)


def _extract_role(obj: object) -> str:
    if obj is None:
        return ""
    if isinstance(obj, dict):
        for key in ("role", "user_role", "auth_role", "profile_role"):
            val = obj.get(key)
            if val:
                return str(val).strip().lower()
        return ""
    for attr in ("role", "user_role", "auth_role", "profile_role"):
        val = getattr(obj, attr, None)
        if val:
            return str(val).strip().lower()
    return ""


def _is_admin_user() -> bool:
    """Return True strictly for admin users (never trader or viewer)."""
    for fn_name in ("get_current_role", "get_user_role", "current_role"):
        fn = getattr(auth_module, fn_name, None)
        if callable(fn):
            try:
                role = str(fn() or "").strip().lower()
                if role == "admin":
                    return True
                if role in {"trader", "viewer"}:
                    return False
            except Exception:
                pass

    for fn_name in ("get_current_user", "current_user", "get_auth_user"):
        fn = getattr(auth_module, fn_name, None)
        if callable(fn):
            try:
                role = _extract_role(fn())
                if role == "admin":
                    return True
                if role in {"trader", "viewer"}:
                    return False
            except Exception:
                pass

    for flag_key in ("is_admin", "admin"):
        if st.session_state.get(flag_key) is True:
            return True

    for key in ("user_role", "role", "auth_role", "profile_role", "current_role"):
        val = str(st.session_state.get(key, "")).strip().lower()
        if val == "admin":
            return True
        if val in {"trader", "viewer"}:
            return False

    for container_key in (
        "user",
        "auth_user",
        "profile",
        "current_user",
        "auth",
        "auth_state",
        "session_user",
    ):
        obj = st.session_state.get(container_key)
        role = _extract_role(obj)
        if role == "admin":
            return True
        if role in {"trader", "viewer"}:
            return False
        if isinstance(obj, dict):
            for nested_key in ("user", "profile", "account", "member"):
                nested_role = _extract_role(obj.get(nested_key))
                if nested_role == "admin":
                    return True
                if nested_role in {"trader", "viewer"}:
                    return False
            roles = {str(r).strip().lower() for r in (obj.get("roles") or [])}
            if "admin" in roles:
                return True
            if roles.intersection({"trader", "viewer"}):
                return False

    for perm in ("admin", "manage_users", "manage_guidelines", "edit_guidelines"):
        try:
            if has_permission(perm):
                return True
        except Exception:
            pass

    return False


def _load_local_store() -> dict[str, dict[str, str]]:
    try:
        if GUIDELINES_LOCAL_FILE.exists():
            data = json.loads(GUIDELINES_LOCAL_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if any(k in BASE_GUIDELINES for k in data) and not any(
                    isinstance(v, dict) for v in data.values()
                ):
                    return {"nifty_750": {k: str(v) for k, v in data.items() if isinstance(v, str)}}
                normalized: dict[str, dict[str, str]] = {}
                for uni_key, tabs in data.items():
                    if isinstance(tabs, dict):
                        norm_uni = _normalize_universe_key(str(uni_key), None)
                        normalized[norm_uni] = {
                            str(k): str(v) for k, v in tabs.items() if isinstance(v, str)
                        }
                return normalized
    except Exception:
        pass
    return {}


def _load_local_universe_guidelines(universe_key: str) -> dict[str, str]:
    store = _load_local_store()
    merged = _default_for_universe(universe_key)
    tabs = store.get(universe_key)
    if isinstance(tabs, dict):
        for key in BASE_GUIDELINES:
            val = tabs.get(key)
            if isinstance(val, str) and val.strip():
                merged[key] = val
    return merged


def _save_local_universe_guidelines(universe_key: str, data: dict[str, str]) -> tuple[bool, str]:
    store = _load_local_store()
    store[universe_key] = dict(data)
    try:
        GUIDELINES_LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        GUIDELINES_LOCAL_FILE.write_text(
            json.dumps(store, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return True, f"Saved to `{GUIDELINES_LOCAL_FILE.relative_to(Path(REPO_DIR))}`."
    except Exception as exc:
        return False, f"JSON save failed: {exc}"


def _source_label(universe_key: str) -> str:
    return f"JSON ({GUIDELINES_LOCAL_FILE.name} · {universe_key})"


def _load_guidelines_from_store(universe_key: str) -> tuple[dict[str, str], str]:
    merged = _load_local_universe_guidelines(universe_key)
    return merged, _source_label(universe_key)


def _save_tab_to_store(universe_key: str, tab_key: str, content: str) -> tuple[bool, str]:
    if not _is_admin_user():
        return False, "Only admin users can modify trading guidelines."

    current = _load_local_universe_guidelines(universe_key)
    current[tab_key] = content
    ok, msg = _save_local_universe_guidelines(universe_key, current)
    if ok:
        return True, f"Saved `{tab_key}` for `{universe_key}` ({msg})"
    return False, msg


def _reset_guidelines_tab_callback(
    universe_key: str,
    tab_key: str,
    tab_label: str,
    default_text: str,
    data_state_key: str,
    source_state_key: str,
    editor_key: str,
    status_key: str,
) -> None:
    ok, msg = _save_tab_to_store(universe_key, tab_key, default_text)
    st.session_state.setdefault(data_state_key, {})[tab_key] = default_text
    st.session_state[editor_key] = default_text
    st.session_state[source_state_key] = _source_label(universe_key)
    if ok:
        st.session_state[status_key] = (
            "success",
            f"Reset {tab_label} ({universe_key}) to default. {msg}",
        )
    else:
        st.session_state[status_key] = ("error", msg)


def _cancel_guidelines_tab_callback(
    tab_key: str,
    data_state_key: str,
    editor_key: str,
    default_text: str,
) -> None:
    saved_text = st.session_state.get(data_state_key, {}).get(tab_key, default_text)
    st.session_state[editor_key] = saved_text


def page_guidelines(
    universe_label: str | None = None,
    group_cfg: dict[str, Any] | None = None,
) -> None:
    if universe_label is None and group_cfg is None:
        universe_label, group_cfg = _resolve_active_universe_from_session()

    universe_key = _normalize_universe_key(universe_label, group_cfg)
    display_universe = universe_label or (
        "Nifty 751-1000" if universe_key == "nifty_751_1000" else "Nifty 750"
    )
    universe_defaults = _default_for_universe(universe_key)

    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "📘 Trading Guidelines",
        f"{display_universe} — Entry, Loss Booking, Profit Booking & Re-Entry playbook",
        show_kpis=False,
    )

    is_admin = _is_admin_user()

    data_state_key = f"guidelines_data_{universe_key}"
    source_state_key = f"guidelines_source_{universe_key}"
    edit_state_key = f"guidelines_edit_mode_{universe_key}"

    if data_state_key not in st.session_state or source_state_key not in st.session_state:
        loaded, source = _load_guidelines_from_store(universe_key)
        st.session_state[data_state_key] = loaded
        st.session_state[source_state_key] = source

    guidelines_data: dict[str, str] = st.session_state[data_state_key]

    top_left, top_mid, top_right = st.columns([2.5, 1.5, 1])
    with top_left:
        st.caption(f"Universe: `{universe_key}` · Source: `{st.session_state[source_state_key]}`")
    with top_mid:
        if is_admin:
            edit_mode = st.toggle(
                "✏️ Edit Mode",
                value=False,
                key=edit_state_key,
            )
        else:
            edit_mode = False
            st.session_state.pop(edit_state_key, None)
            st.caption("Read-only (Admin only)")
    with top_right:
        if st.button("🔄 Reload", key=f"guidelines_reload_{universe_key}", use_container_width=True):
            loaded, source = _load_guidelines_from_store(universe_key)
            st.session_state[data_state_key] = loaded
            st.session_state[source_state_key] = source
            for key, _ in TAB_SPECS:
                st.session_state.pop(f"guidelines_editor_{universe_key}_{key}", None)
            st.rerun()

    tabs = st.tabs([label for _, label in TAB_SPECS])

    for tab, (tab_key, tab_label) in zip(tabs, TAB_SPECS):
        with tab:
            current_content = guidelines_data.get(tab_key, universe_defaults[tab_key])

            if not (is_admin and edit_mode):
                st.markdown(current_content)
                continue

            status_key = f"guidelines_status_{universe_key}_{tab_key}"
            pending_status = st.session_state.pop(status_key, None)
            if isinstance(pending_status, tuple) and len(pending_status) == 2:
                level, msg = pending_status
                if level == "success":
                    st.success(msg)
                else:
                    st.error(msg)

            editor_key = f"guidelines_editor_{universe_key}_{tab_key}"
            if editor_key not in st.session_state:
                st.session_state[editor_key] = current_content

            edited_text = st.text_area(
                f"Edit {tab_label} — {display_universe} (Markdown)",
                height=380,
                key=editor_key,
            )

            btn_save, btn_reset, btn_cancel = st.columns([1.2, 1.2, 1])
            with btn_save:
                if st.button("💾 Save Tab", type="primary", key=f"save_{universe_key}_{tab_key}"):
                    ok, msg = _save_tab_to_store(universe_key, tab_key, edited_text)
                    if ok:
                        st.session_state[data_state_key][tab_key] = edited_text
                        st.session_state[source_state_key] = _source_label(universe_key)
                        st.success(msg)
                    else:
                        st.error(msg)

            with btn_reset:
                st.button(
                    "↩️ Reset to Default",
                    key=f"reset_{universe_key}_{tab_key}",
                    on_click=_reset_guidelines_tab_callback,
                    args=(
                        universe_key,
                        tab_key,
                        tab_label,
                        universe_defaults[tab_key],
                        data_state_key,
                        source_state_key,
                        editor_key,
                        status_key,
                    ),
                )

            with btn_cancel:
                st.button(
                    "Cancel",
                    key=f"cancel_{universe_key}_{tab_key}",
                    on_click=_cancel_guidelines_tab_callback,
                    args=(tab_key, data_state_key, editor_key, universe_defaults[tab_key]),
                )