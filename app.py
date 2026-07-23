# -*- coding: utf-8 -*-
# standalone: main.py → AppController (fluxo splash→login→tela inicial)
#             main_plugin.py → JanelaLogin + TelaInicial (perfis de acesso)
import base64
import html
from pathlib import Path

import streamlit as st

from components.auth import (
    clear_authenticated_identity,
    current_user_label,
    handle_oidc_callback,
    handle_oidc_logout_callback,
    start_login,
    start_logout,
)
from components.config import is_dev_mode
from components.session_cookie import (
    current_session_is_logout_ready,
    drop_current_session,
    render_clear_cookie,
    render_clear_session_cookie,
    restore_session_from_cookie,
)
from components.theme import apply_theme


def _render_public_shell_styles():
    """Oculta a navegação autenticada e libera toda a área pública."""
    st.markdown(
        """
        <style>
        .stApp,
        [data-testid="stAppViewContainer"],
        [data-testid="stHeader"] {
            background-color: #FFFFFF !important;
        }
        [data-testid="stSidebar"],
        [data-testid="stExpandSidebarButton"],
        [data-testid="stSidebarCollapseButton"],
        [data-testid="stSidebarCollapsedControl"] {
            display: none !important;
            visibility: hidden !important;
        }
        [data-testid="stAppViewContainer"],
        [data-testid="stMain"],
        [data-testid="stMainBlockContainer"] {
            margin-left: 0 !important;
            width: 100% !important;
        }
        [data-testid="stMainBlockContainer"],
        .block-container {
            padding-top: 0 !important;
        }
        .durh-login-caption {
            color: #5C6E8A;
            margin: 0;
            text-align: center;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _recover_inconsistent_session():
    drop_current_session()
    clear_authenticated_identity()
    render_clear_session_cookie()

st.set_page_config(
    page_title="DURH Diária por Telemetria",
    page_icon="💧",
    layout="wide",
    initial_sidebar_state="expanded",
)

apply_theme()

try:
    handle_oidc_logout_callback()
except ValueError:
    _render_public_shell_styles()
    st.error("Falha de segurança no logout: state OIDC inválido.")
    st.stop()

if not st.session_state.get("auth.authenticated"):
    restore_session_from_cookie()

if not st.session_state.get("auth.authenticated"):
    handle_oidc_callback()

if st.session_state.get("auth.authenticated") and not current_session_is_logout_ready():
    _recover_inconsistent_session()

# ---------------------------------------------------------------------------
# HEADER PERSONALIZADO (SAMSE-style: fixo, logotipo, título, acessibilidade)
# Baseado no template_padrao.xhtml do SAMSE-master
# ---------------------------------------------------------------------------

def _render_header():
    """Renderiza o header fixo no topo da página (logotipo, título, versão)."""
    dev_badge = '<span class="durh-dev-badge">DEV</span>' if is_dev_mode() else ""
    ana_logo_src = ""
    ana_logo_path = Path(__file__).parent / "assets" / "ana.png"
    if ana_logo_path.exists():
        ana_logo_b64 = base64.b64encode(ana_logo_path.read_bytes()).decode("ascii")
        ana_logo_src = f"data:image/png;base64,{ana_logo_b64}"
    # HTML em string única (sem quebras de linha): evita que uma linha em branco
    # — p.ex. {dev_badge} vazio fora do modo DEV — encerre o bloco HTML do
    # markdown e faça o restante aparecer como código-fonte.
    st.markdown(
        '<div class="durh-header">'
        '<div class="durh-header-left">'
        f'<img class="durh-header-logo" src="{ana_logo_src}" alt="ANA">'
        '<span class="durh-header-title">DURH Diária por Telemetria</span>'
        '<span class="durh-header-version">1.1.0</span>'
        f'{dev_badge}'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

# ---------------------------------------------------------------------------
# FUNÇÃO AUXILIAR: sidebar com perfil do usuário (estilo SAMSE: menuProfile)
# ---------------------------------------------------------------------------

def _render_sidebar_profile():
    """Renderiza o card de perfil no topo da sidebar.
    Inspirado no <b:menuProfile> do SAMSE."""
    user = current_user_label()
    profile = st.session_state.get("auth.profile", "")
    can_write_user = bool(st.session_state.get("auth.can_write"))
    # Primeira letra do usuário para o avatar
    initial = user[0].upper() if user else "?"
    role_label = "Edição" if can_write_user else "Acesso"
    role_class = "rw" if can_write_user else "ro"

    st.markdown(f"""
    <div class="durh-profile-card">
        <div class="durh-profile-name">
            <span class="durh-profile-avatar">{initial}</span>
            {user}
        </div>
        <span class="durh-profile-role {role_class}">
            <i class="fa-solid fa-key"></i> {role_label}
        </span>
    </div>
    """, unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Tela de login
# standalone: JanelaLogin.fazer_login (mesma lógica de erro por tipo de exc.)
# ---------------------------------------------------------------------------
if not st.session_state.get("auth.authenticated"):
    _render_public_shell_styles()
    st.markdown(
        """
        <style>
        .durh-login-action {
            display: flex;
            justify-content: center;
            margin: 0 0 1.25rem 0;
        }
        .durh-login-button {
            align-items: center;
            background: #0B5CAB;
            border-radius: 6px;
            color: #FFFFFF !important;
            display: inline-flex;
            font-weight: 600;
            justify-content: center;
            line-height: 1;
            min-height: 2.5rem;
            min-width: 7rem;
            padding: 0.75rem 1.35rem;
            text-decoration: none !important;
        }
        .durh-login-button:hover {
            background: #084A8A;
            color: #FFFFFF !important;
            text-decoration: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    cab_l, cab_c, cab_r = st.columns([1, 2, 1])
    with cab_c:
        st.image("assets/cabeca.png", use_container_width=True)

    col_l, col_c, col_r = st.columns([1, 1.4, 1])
    with col_c:
        st.markdown(
            "<h1 style='text-align:center;font-weight:400;'>DURH Diária por Telemetria</h1>",
            unsafe_allow_html=True,
        )
        st.markdown(
            "<p style='text-align:center;color:#5C6E8A;margin-bottom:2rem;'>"
            "Sistema de Cadastro e Monitoramento &mdash; SFI/ANA</p>",
            unsafe_allow_html=True,
        )

        login_url = start_login()
        safe_login_url = html.escape(login_url, quote=True)
        st.markdown(
            f"""
            <div class="durh-login-action">
              <a class="durh-login-button" href="{safe_login_url}" target="_self">Entrar</a>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown(
            '<p class="durh-login-caption">Declaração de Uso de Recursos Hídricos (DURH) | Resolução ANA n. 188, de 20 de março de 2024</p>',
            unsafe_allow_html=True,
        )

    st.stop()

# ---------------------------------------------------------------------------
# Renderizar header fixo (apenas após login)
# ---------------------------------------------------------------------------
_render_header()

# ---------------------------------------------------------------------------
# Definição de páginas
# standalone: TelaInicial.initUI — cards por perfil
# ---------------------------------------------------------------------------

pg_inicio        = st.Page(
    "pages/PRINCIPAL/0_Inicio.py",
    title="Início",
    default=True,
)
pg_dashboard     = st.Page(
    "pages/PRINCIPAL/1_Dashboard.py",
    title="Dashboard",
)
pg_monitoramento = st.Page(
    "pages/PRINCIPAL/2_Monitoramento.py",
    title="Monitoramento",
)
pg_cadastrados   = st.Page(
    "pages/PRINCIPAL/3_Cadastrados.py",
    title="Cadastrados",
)

pg_operadores    = st.Page(
    "pages/CADASTRO/4_Operadores.py",
    title="Operadores",
)
pg_medidores     = st.Page(
    "pages/CADASTRO/5_Medidores.py",
    title="Medidores",
)

pg_etl           = st.Page(
    "pages/ADMINISTRACAO/6_ETL.py",
    title="ETL – Atualizar base",
)

# ---------------------------------------------------------------------------
# Montagem do menu por perfil
# standalone: TelaInicial.initUI → grade de cards por usuario_logado
# role acesso: apenas PRINCIPAL (CADASTRO e ADMINISTRAÇÃO ocultos do menu)
# role edicao: todas as secoes
# ---------------------------------------------------------------------------

profile = st.session_state.get("auth.profile")
if not profile:
    drop_current_session()
    # Sessão inconsistente (authenticated mas sem perfil); força novo login.
    for key in [
        "auth.authenticated",
        "auth.sub",
        "auth.username",
        "auth.email",
        "auth.groups",
        "auth.roles",
        "auth.profile",
        "auth.can_read",
        "auth.can_write",
        "auth.can_admin",
    ]:
        st.session_state.pop(key, None)
    render_clear_cookie()
    st.stop()

if st.session_state.get("auth.can_write"):
    nav = st.navigation(
        {
            "PRINCIPAL":     [pg_inicio, pg_dashboard, pg_monitoramento, pg_cadastrados],
            "CADASTRO":      [pg_operadores, pg_medidores],
            "ADMINISTRAÇÃO": [pg_etl],
        }
    )
else:
    nav = st.navigation(
        {
            "PRINCIPAL": [pg_inicio, pg_dashboard, pg_monitoramento, pg_cadastrados],
        }
    )

# ---------------------------------------------------------------------------
# Sidebar — perfil do usuário + footer com botão Sair
# standalone: TelaInicial → btn_fechar (rodapé) + exibição de usuário logado
# ---------------------------------------------------------------------------

with st.sidebar:
    # Card de perfil no topo (estilo SAMSE: menuProfile)
    _render_sidebar_profile()

    st.divider()

    # O menu de navegação é renderizado automaticamente pelo st.navigation()
    # após este bloco. O st.navigation insere os links depois do conteúdo
    # da sidebar. Estamos apenas adicionando o perfil e o rodapé.

    # Rodapé da sidebar com link Sair
    st.markdown('<div style="flex:1;"></div>', unsafe_allow_html=True)

    try:
        logout_url = start_logout()
    except RuntimeError:
        _recover_inconsistent_session()
        st.rerun()
    safe_logout_url = html.escape(logout_url, quote=True)
    st.markdown(
        f'<a class="durh-btn-sair" href="{safe_logout_url}" target="_self" '
        'style="box-sizing:border-box;justify-content:center;text-decoration:none;" '
        'aria-label="Desconectar do sistema">'
        '<i class="fa-solid fa-right-from-bracket" aria-hidden="true"></i> Sair</a>',
        unsafe_allow_html=True,
    )

nav.run()
