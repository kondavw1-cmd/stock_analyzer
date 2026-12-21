from __future__ import annotations

from typing import Any

import streamlit as st

from config.settings import ADMIN_PAGES_PERMISSION, ROLE_PERMISSIONS
from src.ui.common import AUTH_SESSION_KEYS


def _build_session_client(access_token: str | None, refresh_token: str | None) -> Any:
    if not access_token or not refresh_token:
        return None
    try:
        from src.db.supabase_client import create_supabase_client

        client = create_supabase_client()
        if client is not None:
            client.auth.set_session(access_token, refresh_token)
        return client
    except ImportError:
        # Fallback if a dedicated factory isn't exposed yet; avoid mutating cached singletons.
        return None
    except Exception as exc:
        st.warning(f"Session client setup warning: {exc}")
        return None


def get_current_profile() -> dict[str, Any]:
    profile = st.session_state.get("user_profile")
    return profile if isinstance(profile, dict) else {}


def get_current_role() -> str:
    return str(get_current_profile().get("role", "viewer")).lower()


def is_authenticated() -> bool:
    user = st.session_state.get("auth_user")
    token = st.session_state.get("auth_access_token")
    profile = get_current_profile()
    return bool(user and token and profile and profile.get("is_active", False))


def has_permission(permission: str) -> bool:
    if not is_authenticated():
        return False
    return permission in ROLE_PERMISSIONS.get(get_current_role(), set())


def has_role(*roles: str) -> bool:
    if not is_authenticated():
        return False
    return get_current_role() in {r.lower() for r in roles}


def get_allowed_groups(all_groups: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    profile = get_current_profile()
    if "allowed_groups" not in profile or profile.get("allowed_groups") is None:
        return all_groups
    allowed_set = {str(g) for g in (profile.get("allowed_groups") or [])}
    return {k: v for k, v in all_groups.items() if k in allowed_set}


def get_allowed_common_pages(all_common_pages: list[str]) -> list[str]:
    if not is_authenticated():
        return []
    return [
        page
        for page in all_common_pages
        if has_permission(ADMIN_PAGES_PERMISSION.get(page, "view_common_pages"))
    ]


def logout(supabase: Any = None) -> None:
    authed_client = st.session_state.get("_authed_supabase_client")
    for client in (authed_client, supabase):
        if client is not None:
            try:
                client.auth.sign_out()
                break
            except Exception:
                continue

    for key in AUTH_SESSION_KEYS:
        st.session_state.pop(key, None)

    st.cache_data.clear()
    st.rerun()


def render_logout_sidebar(supabase: Any = None) -> None:
    user = st.session_state.get("auth_user")
    if not user:
        return

    email = user.get("email") if isinstance(user, dict) else getattr(user, "email", "User")
    role = get_current_role()
    st.sidebar.markdown("---")
    st.sidebar.caption(f"Signed in as **{email}**")
    st.sidebar.caption(f"Role: `{role}`")
    if st.sidebar.button("Sign Out", width="stretch", key="auth_sign_out_btn"):
        logout(supabase)


def require_login(supabase: Any, app_title: str = "Portfolio Momentum Dashboard") -> bool:
    if is_authenticated():
        return True

    _, col, _ = st.columns([1, 1.4, 1])
    with col:
        st.markdown(f"## {app_title}")
        st.caption("Sign in with your account to continue.")

        with st.form("login_form", clear_on_submit=False):
            email = st.text_input("Email", placeholder="you@example.com")
            password = st.text_input("Password", type="password", placeholder="••••••••")
            submitted = st.form_submit_button("Sign In", type="primary", width="stretch")

        if submitted:
            email_clean = email.strip().lower()
            if not email_clean or not password:
                st.error("Please enter both email and password.")
                return False

            if supabase is None:
                st.error("Supabase client is not initialized.")
                return False

            try:
                res = supabase.auth.sign_in_with_password(
                    {"email": email_clean, "password": password}
                )
                user = getattr(res, "user", None)
                session = getattr(res, "session", None)
                if user is None or session is None:
                    st.error("Invalid email or password.")
                    return False

                user_id = getattr(user, "id", None)
                access_token = getattr(session, "access_token", None)
                refresh_token = getattr(session, "refresh_token", None)

                authed_client = _build_session_client(access_token, refresh_token)
                query_client = authed_client or supabase

                prof_res = (
                    query_client.table("user_profiles")
                    .select("user_id, email, role, is_active, allowed_groups")
                    .eq("user_id", str(user_id))
                    .single()
                    .execute()
                )
                profile = prof_res.data or {}

                if not profile or not profile.get("is_active", False):
                    try:
                        query_client.auth.sign_out()
                    except Exception:
                        pass
                    st.error("Your account is inactive or missing a profile. Contact an admin.")
                    return False

                st.session_state["auth_user"] = {
                    "id": user_id,
                    "email": getattr(user, "email", email_clean),
                }
                st.session_state["auth_access_token"] = access_token
                st.session_state["auth_refresh_token"] = refresh_token
                st.session_state["user_profile"] = profile
                if authed_client is not None:
                    st.session_state["_authed_supabase_client"] = authed_client

                st.cache_data.clear()
                st.rerun()
            except Exception as exc:
                st.error(f"Sign in failed: {exc}")

    return False