from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from urllib.parse import urlencode

import requests
from authlib.jose import JsonWebKey, JsonWebToken

from components.config import get_keycloak_config


OIDC_SCOPE = "openid profile email"
STATE_MAX_AGE_SECONDS = 10 * 60
LOGOUT_STATE_PREFIX: str = "logout."
LOGOUT_NONCE_PREFIX: str = "logout:"
_PROCESS_STATE_SECRET = secrets.token_urlsafe(32)
# O store de sessoes tambem e process-local; este lock garante uso unico apenas
# entre threads deste processo. Implantacoes multiprocesso exigem store comum.
_CONSUMED_STATE_HASHES: dict[str, float] = {}
_CONSUMED_STATE_LOCK = threading.Lock()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode("ascii"))


def _state_secret() -> bytes:
    cfg = get_keycloak_config()
    secret = cfg.get("state_secret") or cfg.get("client_secret") or _PROCESS_STATE_SECRET
    return str(secret).encode("utf-8")


def _state_fingerprint(state: str) -> str:
    return hashlib.sha256(str(state).encode("utf-8")).hexdigest()


def _logout_binding_digest(session_binding: str) -> str:
    return hashlib.sha256(str(session_binding).encode("utf-8")).hexdigest()


def _cleanup_consumed_states(now: float) -> None:
    for fingerprint, expires_at in list(_CONSUMED_STATE_HASHES.items()):
        if expires_at <= now:
            _CONSUMED_STATE_HASHES.pop(fingerprint, None)


def _consume_state_once(fingerprint: str, max_age_seconds: int) -> None:
    with _CONSUMED_STATE_LOCK:
        now = time.time()
        _cleanup_consumed_states(now)
        if fingerprint in _CONSUMED_STATE_HASHES:
            raise ValueError("state reutilizado")
        _CONSUMED_STATE_HASHES[fingerprint] = now + max_age_seconds


def create_oidc_state(nonce: str, browser_binding: str | None = None) -> str:
    payload = {
        "nonce": nonce,
        "ts": int(time.time()),
        "rnd": secrets.token_urlsafe(16),
    }
    if browser_binding:
        payload["browser"] = browser_binding
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(_state_secret(), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(signature)}"


def create_logout_state(session_binding: str) -> str:
    if not session_binding:
        raise ValueError("binding de sessao obrigatorio")
    state = create_oidc_state(
        f"{LOGOUT_NONCE_PREFIX}{secrets.token_urlsafe(16)}",
        browser_binding=_logout_binding_digest(session_binding),
    )
    return f"{LOGOUT_STATE_PREFIX}{state}"


def is_logout_state(state: str | None) -> bool:
    return isinstance(state, str) and state.startswith(LOGOUT_STATE_PREFIX)


def validate_logout_state(state: str, session_binding: str) -> None:
    try:
        if not is_logout_state(state):
            raise ValueError("prefixo de logout ausente")
        signed_state = state[len(LOGOUT_STATE_PREFIX) :]
        binding_digest = _logout_binding_digest(session_binding)
        nonce = validate_oidc_state(
            signed_state,
            browser_binding=binding_digest,
            consume=False,
        )
        if not nonce.startswith(LOGOUT_NONCE_PREFIX):
            raise ValueError("finalidade de logout ausente")
        validate_oidc_state(
            signed_state,
            browser_binding=binding_digest,
            consume=True,
        )
    except Exception as exc:
        raise ValueError("state OIDC de logout invalido") from exc


def validate_unbound_logout_state(state: str) -> None:
    try:
        if not is_logout_state(state):
            raise ValueError("prefixo de logout ausente")
        signed_state = state[len(LOGOUT_STATE_PREFIX) :]
        nonce = validate_oidc_state(
            signed_state,
            consume=False,
            validate_browser_binding=False,
        )
        if not nonce.startswith(LOGOUT_NONCE_PREFIX):
            raise ValueError("finalidade de logout ausente")
        validate_oidc_state(
            signed_state,
            consume=True,
            validate_browser_binding=False,
        )
    except Exception as exc:
        raise ValueError("state OIDC de logout invalido") from exc


def validate_oidc_state(
    state: str,
    *,
    browser_binding: str | None = None,
    max_age_seconds: int = STATE_MAX_AGE_SECONDS,
    consume: bool = True,
    validate_browser_binding: bool = True,
) -> str:
    try:
        fingerprint = _state_fingerprint(state)
        body, signature = str(state).split(".", 1)
        expected = hmac.new(_state_secret(), body.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64url_encode(expected), signature):
            raise ValueError("assinatura invalida")
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
        ts = int(payload.get("ts", 0))
        if ts <= 0 or time.time() - ts > max_age_seconds:
            raise ValueError("state expirado")
        nonce = str(payload.get("nonce") or "")
        if not nonce:
            raise ValueError("nonce ausente")
        payload_binding = str(payload.get("browser") or "")
        if validate_browser_binding:
            if payload_binding:
                if not browser_binding or not hmac.compare_digest(payload_binding, str(browser_binding)):
                    raise ValueError("vínculo de navegador inválido")
            elif browser_binding is not None:
                raise ValueError("vínculo de navegador ausente")
        if consume:
            _consume_state_once(fingerprint, max_age_seconds)
        return nonce
    except Exception as exc:
        raise ValueError("state OIDC inválido") from exc


def _fetch_jwks() -> dict:
    cfg = get_keycloak_config()
    response = requests.get(cfg["jwks_uri"], timeout=20)
    response.raise_for_status()
    return response.json()


def validate_id_token(id_token: str, nonce: str) -> dict:
    cfg = get_keycloak_config()
    jwt = JsonWebToken(["RS256"])
    key_set = JsonWebKey.import_key_set(_fetch_jwks())
    claims = jwt.decode(id_token, key_set)
    claims.validate(leeway=60)
    data = dict(claims)

    if data.get("iss") != cfg["issuer"]:
        raise ValueError("issuer OIDC inválido")

    audience = data.get("aud")
    if isinstance(audience, str):
        valid_audience = audience == cfg["client_id"]
    else:
        valid_audience = cfg["client_id"] in list(audience or [])
    if not valid_audience:
        raise ValueError("audience OIDC inválida")

    if data.get("nonce") != nonce:
        raise ValueError("nonce OIDC inválido")

    return data


def validate_access_token(access_token: str) -> dict:
    cfg = get_keycloak_config()
    jwt = JsonWebToken(["RS256"])
    key_set = JsonWebKey.import_key_set(_fetch_jwks())
    claims = jwt.decode(access_token, key_set)
    claims.validate(leeway=60)
    data = dict(claims)

    if data.get("iss") != cfg["issuer"]:
        raise ValueError("issuer OIDC inválido")

    audience = data.get("aud")
    audiences = [audience] if isinstance(audience, str) else list(audience or [])
    if data.get("azp") != cfg["client_id"] and cfg["client_id"] not in audiences:
        raise ValueError("access token OIDC não emitido para este client")

    return data


def build_authorization_url(state: str, nonce: str) -> str:
    cfg = get_keycloak_config()
    query = urlencode(
        {
            "client_id": cfg["client_id"],
            "redirect_uri": cfg["redirect_uri"],
            "response_type": "code",
            "scope": OIDC_SCOPE,
            "state": state,
            "nonce": nonce,
        }
    )
    return f"{cfg['authorization_endpoint']}?{query}"


def build_logout_url(
    id_token_hint: str | None = None,
    state: str | None = None,
) -> str:
    cfg = get_keycloak_config()
    query = {
        "client_id": cfg["client_id"],
        "post_logout_redirect_uri": cfg["redirect_uri"],
    }
    if id_token_hint:
        query["id_token_hint"] = id_token_hint
    if state is not None:
        query["state"] = state
    return f"{cfg['end_session_endpoint']}?{urlencode(query)}"


def exchange_code_for_tokens(code: str) -> dict:
    cfg = get_keycloak_config()
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
    }
    if cfg.get("client_secret"):
        data["client_secret"] = cfg["client_secret"]
    response = requests.post(cfg["token_endpoint"], data=data, timeout=20)
    response.raise_for_status()
    return response.json()


def fetch_userinfo(access_token: str) -> dict:
    cfg = get_keycloak_config()
    response = requests.get(
        cfg["userinfo_endpoint"],
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


def normalize_claims(id_claims: dict, userinfo: dict, access_claims: dict | None = None) -> dict:
    cfg = get_keycloak_config()
    access_claims = access_claims or {}
    groups = userinfo.get("groups") or id_claims.get("groups") or []
    resource_access = (
        access_claims.get("resource_access")
        or id_claims.get("resource_access")
        or userinfo.get("resource_access")
        or {}
    )
    client_roles = resource_access.get(cfg["client_id"], {}).get("roles", [])
    username = userinfo.get("preferred_username") or id_claims.get("preferred_username") or ""
    email = userinfo.get("email") or id_claims.get("email") or ""
    return {
        "sub": id_claims.get("sub") or userinfo.get("sub") or "",
        "username": username,
        "email": email,
        "groups": list(groups),
        "client_roles": list(client_roles),
    }
