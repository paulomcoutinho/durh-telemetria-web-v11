# standalone: main_plugin.py → JanelaLogin.fazer_login (conexão psycopg2)
from contextlib import contextmanager
import time

import psycopg2
import streamlit as st

from components.config import get_db_config, get_db_credentials
from components.permissions import ROLE_EDIT, has_client_role


def assert_write_allowed() -> None:
    expires_at = float(st.session_state.get("auth.expires_at") or 0)
    roles = list(st.session_state.get("auth.roles") or [])
    if (
        not st.session_state.get("auth.authenticated")
        or expires_at <= time.time()
        or not st.session_state.get("auth.can_write")
        or not has_client_role(roles, ROLE_EDIT)
    ):
        raise PermissionError("Usuário sem permissão de escrita no DURH.")


@contextmanager
def get_conn(write: bool = False):
    if write:
        assert_write_allowed()

    host, port, dbname = get_db_config()
    user, password = get_db_credentials(write=write)
    conn = psycopg2.connect(
        host=host,
        port=port,
        dbname=dbname,
        user=user,
        password=password,
        connect_timeout=15,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def run_query(sql: str, params: tuple = (), fetchall: bool = True):
    """params SEMPRE tuple: (valor,) — nunca string direta."""
    with get_conn(write=False) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if fetchall else cur.fetchone()


def check_db_alive() -> bool:
    try:
        run_query("SELECT 1")
        return True
    except Exception as exc:
        # Mostra o erro real (banco/usuário/DB inexistente etc.) em vez de
        # limpar a sessão e voltar ao login — o que causava o "pede a senha
        # em loop" sem nunca abrir a página (ex.: cadastro de Medidores no dev).
        host, port, dbname = get_db_config()
        st.error(
            f"Falha ao acessar o banco **{dbname}** em `{host}:{port}`.\n\n"
            f"Detalhe: `{exc}`"
        )
        st.caption(
            "Verifique a VPN/conexão e as credenciais. "
            "Use **Reconectar** para fazer login novamente."
        )
        if st.button("Reconectar (novo login)", key="_btn_reconectar"):
            st.session_state.clear()
            st.rerun()
        st.stop()
