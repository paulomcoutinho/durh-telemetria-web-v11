import secrets
import time

import streamlit as st

from components.db import check_db_alive  # noqa: F401
from components.oidc import (
    build_authorization_url,
    build_logout_url,
    create_logout_state,
    create_oidc_state,
    exchange_code_for_tokens,
    fetch_userinfo,
    is_logout_state,
    normalize_claims,
    validate_access_token,
    validate_id_token,
    validate_logout_state,
    validate_oidc_state,
    validate_unbound_logout_state,
)
from components.permissions import ROLE_EDIT, has_client_role, profile_from_client_roles
from components.session_cookie import (
    create_session_cookie_data,
    current_id_token,
    current_session_binding,
    current_session_is_logout_ready,
    drop_current_session,
    oidc_state_cookie,
    render_clear_oidc_state_cookie,
    render_clear_session_cookie,
    render_set_cookie,
    render_set_oidc_state_cookie,
)


def build_session_identity(claims: dict) -> dict:
    roles = list(claims.get("client_roles") or claims.get("roles") or [])
    profile = profile_from_client_roles(roles)
    expires_at = float(claims.get("expires_at") or claims.get("exp") or 0)
    return {
        "sub": str(claims.get("sub") or ""),
        "username": str(claims.get("username") or ""),
        "email": str(claims.get("email") or ""),
        "groups": list(claims.get("groups") or []),
        "roles": roles,
        "profile": profile.name,
        "can_read": profile.can_read,
        "can_write": profile.can_write,
        "can_admin": profile.can_admin,
        "expires_at": expires_at,
    }


def apply_authenticated_identity(identity: dict) -> None:
    st.session_state["auth.authenticated"] = True
    st.session_state["auth.sub"] = identity["sub"]
    st.session_state["auth.username"] = identity["username"]
    st.session_state["auth.email"] = identity["email"]
    st.session_state["auth.groups"] = identity["groups"]
    st.session_state["auth.roles"] = identity["roles"]
    st.session_state["auth.profile"] = identity["profile"]
    st.session_state["auth.can_read"] = identity["can_read"]
    st.session_state["auth.can_write"] = identity["can_write"]
    st.session_state["auth.can_admin"] = identity["can_admin"]
    st.session_state["auth.expires_at"] = identity["expires_at"]


def current_user_label() -> str:
    return (
        st.session_state.get("auth.email")
        or st.session_state.get("auth.username")
        or st.session_state.get("auth.sub")
        or "?"
    )


def start_login() -> str:
    nonce = secrets.token_urlsafe(24)
    browser_binding = secrets.token_urlsafe(32)
    state = create_oidc_state(nonce, browser_binding=browser_binding)
    render_set_oidc_state_cookie(browser_binding)
    return build_authorization_url(state=state, nonce=nonce)


def start_logout() -> str:
    if not current_session_is_logout_ready():
        raise RuntimeError("Sessao local indisponivel para iniciar o logout.")
    session_binding = current_session_binding()
    id_token = current_id_token()
    if not session_binding or not id_token:
        raise RuntimeError("Sessao local indisponivel para iniciar o logout.")
    state = create_logout_state(session_binding)
    return build_logout_url(id_token_hint=id_token, state=state)


def clear_authenticated_identity() -> None:
    for key in list(st.session_state.keys()):
        if str(key).startswith("auth."):
            st.session_state.pop(key, None)


def _query_value(name: str):
    value = st.query_params.get(name)
    if isinstance(value, list):
        return value[0] if value else None
    return value


def handle_oidc_logout_callback() -> bool:
    if _query_value("code"):
        return False

    state = _query_value("state")
    if not is_logout_state(state):
        return False

    session_binding = current_session_binding()
    if session_binding:
        validate_logout_state(str(state), session_binding)
    else:
        validate_unbound_logout_state(str(state))

    drop_current_session()
    clear_authenticated_identity()
    st.query_params.clear()
    render_clear_session_cookie()
    return True


def handle_oidc_callback() -> bool:
    params = st.query_params
    code = params.get("code")
    state = params.get("state")
    if isinstance(code, list):
        code = code[0] if code else None
    if isinstance(state, list):
        state = state[0] if state else None
    if not code:
        return False
    try:
        nonce = validate_oidc_state(
            str(state or ""),
            browser_binding=oidc_state_cookie(),
        )
    except ValueError:
        render_clear_oidc_state_cookie()
        st.error("Falha de segurança no login: state OIDC inválido.")
        st.stop()

    tokens = exchange_code_for_tokens(str(code))
    id_claims = validate_id_token(tokens["id_token"], nonce=nonce)
    access_claims = validate_access_token(tokens["access_token"])
    userinfo = fetch_userinfo(tokens["access_token"])
    claims = normalize_claims(id_claims, userinfo, access_claims)
    claims["expires_at"] = float(id_claims.get("exp") or (time.time() + int(tokens.get("expires_in", 0))))
    identity = build_session_identity(claims)
    apply_authenticated_identity(identity)
    token = create_session_cookie_data(identity=identity, id_token=tokens.get("id_token"))
    st.query_params.clear()
    render_set_cookie(token)
    st.stop()


def can_write() -> bool:
    return (
        is_session_active()
        and bool(st.session_state.get("auth.can_write"))
        and has_client_role(list(st.session_state.get("auth.roles") or []), ROLE_EDIT)
    )


def is_session_active() -> bool:
    if not st.session_state.get("auth.authenticated"):
        return False
    expires_at = float(st.session_state.get("auth.expires_at") or 0)
    return expires_at > time.time()


def require_auth() -> None:
    if not is_session_active():
        st.session_state.clear()
        st.error("Sessão expirada. Faça login novamente.")
        st.stop()
    if not st.session_state.get("auth.can_read"):
        st.error(
            "Seu login foi autenticado, mas seu usuário ainda não possui "
            "permissão de acesso ao DURH. Solicite liberação à administração."
        )
        st.stop()


def require_write() -> None:
    require_auth()
    if not can_write():
        st.error("Acesso restrito a usuários autorizados para escrita no DURH.")
        st.stop()


require_rw = require_write
