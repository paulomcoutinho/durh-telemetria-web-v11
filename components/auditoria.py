# standalone: src/auditoria.py → registrar_auditoria()
# Trilha de auditoria LGPD (Lei 13.709/2018, art. 46). Registra em
# public.tb_auditoria as operações sensíveis (cadastro/edição/exclusão de
# operadores, (des)ativação de medidores, exclusão de telemetria, exportações
# e acessos ao CAR), com usuário, ação, objeto e detalhe.
#
# DDL esperada (criada pelo standalone no mesmo banco):
#   CREATE TABLE public.tb_auditoria (
#       id SERIAL PRIMARY KEY,
#       usuario   text,
#       acao      text,
#       objeto    text,
#       detalhe   text,
#       data_hora timestamp DEFAULT now()
#   );
# durh_web_rw recebe INSERT. Se a tabela não existir, a função falha
# em silêncio (best-effort) — nunca interrompe a operação principal.
from __future__ import annotations

import streamlit as st

from components.db import get_conn

_SQL_AUDIT = (
    "INSERT INTO public.tb_auditoria (usuario, acao, objeto, detalhe) "
    "VALUES (%s, %s, %s, %s)"
)


def _audit_user_and_detail(session: dict, detalhe: str | None) -> tuple[str, str | None]:
    email = session.get("auth.email") or ""
    username = session.get("auth.username") or ""
    sub = session.get("auth.sub") or ""
    profile = session.get("auth.profile") or ""
    usuario = email or username or sub or "?"
    context = f"sub={sub}; perfil={profile}; origem=web"
    if detalhe:
        return usuario, f"{detalhe}; {context}"
    return usuario, context


def registrar_auditoria_conn(conn, acao: str, objeto: str | None = None,
                             detalhe: str | None = None) -> None:
    usuario, detalhe_final = _audit_user_and_detail(st.session_state, detalhe)
    with conn.cursor() as cur:
        cur.execute(_SQL_AUDIT, (usuario, acao, objeto, detalhe_final))


def registrar_auditoria_obrigatoria(acao: str, objeto: str | None = None,
                                    detalhe: str | None = None) -> None:
    with get_conn(write=True) as conn:
        registrar_auditoria_conn(conn, acao, objeto, detalhe)


def registrar_auditoria(acao: str, objeto: str | None = None,
                        detalhe: str | None = None) -> None:
    """Registra uma ação na trilha de auditoria (best-effort, silent-fail).

    A identidade funcional vem dos claims Keycloak mantidos na sessão web.
    A conexão usa a conta técnica de escrita da aplicação. Qualquer exceção
    é engolida para não interromper a operação principal.
    """
    try:
        registrar_auditoria_obrigatoria(acao, objeto, detalhe)
    except Exception:
        # Auditoria nunca quebra o fluxo principal (LGPD best-effort).
        pass
