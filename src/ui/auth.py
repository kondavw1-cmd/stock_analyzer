from __future__ import annotations

from typing import Any
import streamlit as st


def is_authenticated() -> bool:
    """Returns True if a valid user session exists in session state."""
    return bool(st.session_state.get("auth_user"))


def logout(supabase: Any = None) -> None:
    """Signs out of Supabase (if provided) and clears local auth state."""
    if supabase is not None:
        try:
            supabase.auth.sign_out()
        except Exception:
            pass
    for key in ("auth_user", "auth_access_token", "auth_refresh_token"):
        st.session_state.pop(key, None)
    st.rerun()


def render_logout_sidebar(supabase: Any = None) -> None:
    """Renders the logged-in user badge and a Sign Out button in the sidebar."""
    user = st.session_state.get("auth_user")
    if not user:
        return
    email = user.get("email") if isinstance(user, dict) else getattr(user, "email", "User")
    st.sidebar.caption(f"Signed in as **{email}**")
    if st.sidebar.button("Sign Out", use_container_width=True, key="auth_sign_out_btn"):
        logout(supabase)


def require_login(supabase: Any, app_title: str = "Portfolio Momentum Dashboard") -> bool:
    """Renders the login gate if unauthenticated. Returns True when authenticated."""
    if is_authenticated():
        return True

    # Center the login card cleanly
    _, col, _ = st.columns([1, 1.4, 1])
    with col:
        st.markdown(f"## {app_title}")
        st.caption("Sign in with your account to continue.")

        with st.form("login_form", clear_on_submit=False):
            email = st.text_input("Email", placeholder="you@example.com")
            password = st.text_input("Password", type="password", placeholder="••••••••")
            submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)

        if submitted:
            email_clean = email.strip()
            if not email_clean or not password:
                st.error("Please enter both email and password.")
                return False

            try:
                res = supabase.auth.sign_in_with_password(
                    {"email": email_clean, "password": password}
                )
                user = getattr(res, "user", None)
                session = getattr(res, "session", None)
                if user is None:
                    st.error("Invalid email or password.")
                    return False

                st.session_state["auth_user"] = {
                    "id": getattr(user, "id", None),
                    "email": getattr(user, "email", email_clean),
                }
                if session is not None:
                    st.session_state["auth_access_token"] = getattr(session, "access_token", None)
                    st.session_state["auth_refresh_token"] = getattr(session, "refresh_token", None)

                st.rerun()
            except Exception as exc:
                st.error(f"Sign in failed: {exc}")

    return False