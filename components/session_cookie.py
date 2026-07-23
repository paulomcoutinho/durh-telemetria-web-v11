# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any

import streamlit as st
import streamlit.components.v1 as _stc


COOKIE_NAME = "durh_session"
OIDC_STATE_COOKIE_NAME = "durh_oidc_state"
TTL_SECONDS = 8 * 60 * 60
OIDC_STATE_TTL_SECONDS = 10 * 60


@st.cache_resource(show_spinner=False)
def _session_store() -> dict[str, dict[str, Any]]:
    return {}


def _cleanup_expired(store: dict[str, dict[str, Any]]) -> None:
    now = time.time()
    for token, data in list(store.items()):
        if float(data.get("expires_at", 0)) <= now:
            store.pop(token, None)


def _cookie_token() -> str | None:
    try:
        token = st.context.cookies.get(COOKIE_NAME)
    except Exception:
        return None
    if isinstance(token, list):
        token = token[0] if token else None
    return str(token).strip() if token else None


def oidc_state_cookie() -> str | None:
    try:
        token = st.context.cookies.get(OIDC_STATE_COOKIE_NAME)
    except Exception:
        return None
    if isinstance(token, list):
        token = token[0] if token else None
    return str(token).strip() if token else None


def create_session_cookie_data(
    *,
    identity: dict,
    id_token: str | None = None,
) -> str:
    store = _session_store()
    _cleanup_expired(store)
    token = secrets.token_urlsafe(32)
    identity_expires_at = float(identity.get("expires_at") or 0)
    expires_at = min(time.time() + TTL_SECONDS, identity_expires_at) if identity_expires_at else time.time()
    store[token] = {
        "identity": {
            "sub": identity["sub"],
            "username": identity["username"],
            "email": identity["email"],
            "groups": list(identity["groups"]),
            "roles": list(identity["roles"]),
            "profile": identity["profile"],
            "can_read": bool(identity["can_read"]),
            "can_write": bool(identity["can_write"]),
            "can_admin": bool(identity["can_admin"]),
            "expires_at": expires_at,
        },
        "id_token": str(id_token or ""),
        "expires_at": expires_at,
    }
    return token


def restore_session_from_cookie() -> bool:
    token = _cookie_token()
    if not token:
        return False

    store = _session_store()
    _cleanup_expired(store)
    data = store.get(token)
    if not data:
        return False

    identity = data.get("identity") or {}
    st.session_state["auth.authenticated"] = True
    st.session_state["auth.sub"] = identity.get("sub", "")
    st.session_state["auth.username"] = identity.get("username", "")
    st.session_state["auth.email"] = identity.get("email", "")
    st.session_state["auth.groups"] = list(identity.get("groups") or [])
    st.session_state["auth.roles"] = list(identity.get("roles") or [])
    st.session_state["auth.profile"] = identity.get("profile", "denied")
    st.session_state["auth.can_read"] = bool(identity.get("can_read"))
    st.session_state["auth.can_write"] = bool(identity.get("can_write"))
    st.session_state["auth.can_admin"] = bool(identity.get("can_admin"))
    st.session_state["auth.expires_at"] = float(identity.get("expires_at") or 0)
    return True


def drop_current_session() -> None:
    token = _cookie_token()
    if token:
        _session_store().pop(token, None)


def current_session_binding() -> str:
    token = _cookie_token()
    if not token:
        return ""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def current_session_is_logout_ready() -> bool:
    token = _cookie_token()
    if not token:
        return False
    store = _session_store()
    _cleanup_expired(store)
    data = store.get(token)
    if not data:
        return False
    return bool(str(data.get("id_token") or "").strip())


def current_id_token() -> str:
    token = _cookie_token()
    if not token:
        return ""
    data = _session_store().get(token) or {}
    return str(data.get("id_token") or "")


def render_set_cookie(token: str) -> None:
    _stc.html(
        f"""
        <script>
        (function() {{
          const secure = window.parent.location.protocol === 'https:' ? '; Secure' : '';
          window.parent.document.cookie =
            '{COOKIE_NAME}={token}; Max-Age={TTL_SECONDS}; Path=/; SameSite=Lax' + secure;
          window.parent.document.cookie =
            '{OIDC_STATE_COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
          setTimeout(function() {{
            window.parent.location.reload();
          }}, 150);
        }})();
        </script>
        """,
        height=0,
    )


def render_set_oidc_state_cookie(token: str) -> None:
    _stc.html(
        f"""
        <script>
        (function() {{
          const secure = window.parent.location.protocol === 'https:' ? '; Secure' : '';
          window.parent.document.cookie =
            '{OIDC_STATE_COOKIE_NAME}={token}; Max-Age={OIDC_STATE_TTL_SECONDS}; Path=/; SameSite=Lax' + secure;
        }})();
        </script>
        """,
        height=0,
    )


def render_clear_oidc_state_cookie() -> None:
    _stc.html(
        f"""
        <script>
        (function() {{
          const secure = window.parent.location.protocol === 'https:' ? '; Secure' : '';
          window.parent.document.cookie =
            '{OIDC_STATE_COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
        }})();
        </script>
        """,
        height=0,
    )


def render_clear_session_cookie() -> None:
    _stc.html(
        f"""
        <script>
        (function() {{
          const secure = window.parent.location.protocol === 'https:' ? '; Secure' : '';
          window.parent.document.cookie =
            '{COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
        }})();
        </script>
        """,
        height=0,
    )


def render_clear_cookie() -> None:
    _stc.html(
        f"""
        <script>
        (function() {{
          const secure = window.parent.location.protocol === 'https:' ? '; Secure' : '';
          window.parent.document.cookie =
            '{COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
          window.parent.document.cookie =
            '{OIDC_STATE_COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
          setTimeout(function() {{
            window.parent.location.reload();
          }}, 150);
        }})();
        </script>
        """,
        height=0,
    )


def build_logout_redirect_script(logout_url: str) -> str:
    target = json.dumps(logout_url or "/")
    return f"""
        <script>
        (function() {{
          const app = window.parent || window;
          try {{
            const secure = app.location.protocol === 'https:' ? '; Secure' : '';
            app.document.cookie =
              '{COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
            app.document.cookie =
              '{OIDC_STATE_COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax' + secure;
          }} catch (error) {{}}
          try {{ app.localStorage.clear(); }} catch (error) {{}}
          try {{ app.sessionStorage.clear(); }} catch (error) {{}}
          try {{
            if (app.caches) {{
              app.caches.keys().then(function(keys) {{
                keys.forEach(function(key) {{ app.caches.delete(key); }});
              }});
            }}
          }} catch (error) {{}}
          try {{
            app.location.replace({target});
          }} catch (error) {{
            window.location.href = {target};
          }}
        }})();
        </script>
        """


def render_logout_redirect(logout_url: str) -> None:
    _stc.html(build_logout_redirect_script(logout_url), height=0)
