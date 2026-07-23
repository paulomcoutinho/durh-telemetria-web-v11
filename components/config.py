# ── Configuração de ambiente (dev / produção) ─────────────────────────
# Módulo separado para evitar circular imports entre auth.py e db.py.
import os

import streamlit as st

# Usuário que ativa modo de desenvolvimento
DEV_USER = os.environ.get("DURH_DEV_USER", "postgres")


def is_dev_mode() -> bool:
    """Retorna True se o usuário logado está em modo de desenvolvimento."""
    return st.session_state.get("auth.dev_mode", False)


def get_db_config():
    """Retorna (host, port, dbname) conforme o modo (dev ou produção)."""
    if is_dev_mode():
        return ("localhost", 5432, "telemetria_dev")
    return (
        os.environ.get("PG_HOST") or st.secrets["PG_HOST"],
        int(os.environ.get("PG_PORT") or st.secrets["PG_PORT"]),
        os.environ.get("PG_DB") or st.secrets["PG_DB"],
    )


def get_db_credentials(write: bool = False) -> tuple[str, str]:
    """Retorna credenciais técnicas da versão web."""
    user_key, password_key = (
        ("PG_WEB_RW_USER", "PG_WEB_RW_PASSWORD")
        if write
        else ("PG_WEB_RO_USER", "PG_WEB_RO_PASSWORD")
    )
    user = str(os.environ.get(user_key) or st.secrets.get(user_key, "")).strip()
    password = str(os.environ.get(password_key) or st.secrets.get(password_key, ""))
    if not user:
        raise RuntimeError(f"{user_key} não configurado.")
    if not password:
        raise RuntimeError(f"{password_key} não configurada.")
    return user, password


def get_keycloak_config() -> dict[str, str]:
    """Retorna configuracao OIDC do Keycloak para a versao web."""
    try:
        keycloak = dict(st.secrets.get("keycloak", {}))
    except FileNotFoundError:
        keycloak = {}

    def read(flat_key: str, section_key: str, default: str = "") -> str:
        env_value = os.environ.get(flat_key)
        if env_value is not None:
            return env_value
        try:
            flat_value = st.secrets.get(flat_key, None)
        except FileNotFoundError:
            flat_value = None
        if flat_value is not None:
            return str(flat_value)
        return str(keycloak.get(section_key, default))

    base_url = read("KEYCLOAK_BASE_URL", "base_url", "https://sso.snirh.gov.br").rstrip("/")
    realm = read("KEYCLOAK_REALM", "realm", "ana")
    issuer = f"{base_url}/realms/{realm}"
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/protocol/openid-connect/auth",
        "token_endpoint": f"{issuer}/protocol/openid-connect/token",
        "userinfo_endpoint": f"{issuer}/protocol/openid-connect/userinfo",
        "end_session_endpoint": f"{issuer}/protocol/openid-connect/logout",
        "jwks_uri": f"{issuer}/protocol/openid-connect/certs",
        "client_id": read("KEYCLOAK_CLIENT_ID", "client_id", "durh-telemetria"),
        "client_secret": read("KEYCLOAK_CLIENT_SECRET", "client_secret", ""),
        "redirect_uri": read("KEYCLOAK_REDIRECT_URI", "redirect_uri", "http://localhost:8501"),
        "state_secret": read("OIDC_STATE_SECRET", "state_secret", ""),
    }


# Oracle DW ANA (CNARH40) — ETL Etapa 2.
# standalone: config.py → ORA_USER/ORA_HOST/ORA_PORT/ORA_SERVICE_NAME.
# LGPD: APENAS usuário e endpoint. A SENHA NUNCA é armazenada — é digitada
# a cada execução do ETL (ver pages/ADMINISTRACAO/6_ETL.py).
ORACLE_CONFIG = {
    "user":         "DW_RO",
    "host":         "exacc-prd-scan.ana.gov.br",
    "port":         1521,
    "service_name": "oradw.ana.gov.br",
}
