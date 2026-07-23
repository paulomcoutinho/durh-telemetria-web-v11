# standalone: main_plugin.py â†’ TelaInicial (launcher de cards por perfil)
# Home moderna pós-login: hero + faixa de contexto + cards temáticos por seção.
from datetime import datetime

import streamlit as st

from components.auth import require_auth
from components.theme import apply_theme
from utils.icons import icon_svg

apply_theme()
require_auth()

user = st.session_state.get("auth.email") or st.session_state.get("auth.username", "")
is_rw = bool(st.session_state.get("auth.can_write"))
role_label = "Escrita" if is_rw else "Leitura"
role_class = "rw" if is_rw else "ro"
hoje = datetime.now().strftime("%d/%m/%Y")

# ---------------------------------------------------------------------------
# CSS local — hero, faixa de contexto, cards (estilo moderno)
# standalone: ui_tema.py → CardButton (badge + título + descrição + sombra/hover)
# ---------------------------------------------------------------------------
st.markdown("""
<style>
/* â”€â”€ Hero â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */
.durh-hero {
    background: linear-gradient(135deg, #071D41 0%, #165ABF 100%);
    border-radius: 12px;
    padding: 28px 32px;
    color: #fff;
    box-shadow: 0 6px 20px rgba(7, 29, 65, .18);
}
.durh-hero-title {
    font-size: 1.7rem;
    font-weight: 600;
    line-height: 1.15;
    margin-bottom: 6px;
}
.durh-hero-sub {
    color: rgba(255, 255, 255, .82);
    font-size: .98rem;
}

/* â”€â”€ Faixa de contexto â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */
.durh-context {
    display: flex;
    align-items: center;
    gap: 12px;
    margin: 14px 2px 4px;
    font-size: .9rem;
    color: var(--ana-muted);
}
.durh-context b { color: var(--ana-navy); font-weight: 600; }
.durh-ctx-badge {
    font-size: .72rem;
    font-weight: 600;
    padding: 2px 10px;
    border-radius: 10px;
}
.durh-ctx-badge.rw { background: #DBE8FB; color: #165ABF; }
.durh-ctx-badge.ro { background: #FFF8E1; color: #E65100; }
.durh-context-date { margin-left: auto; }

/* ── Rótulo de seção ────────────────────────────────────────────────── */
.durh-section {
    font-size: .78rem;
    font-weight: 700;
    color: var(--ana-muted);
    text-transform: uppercase;
    letter-spacing: .09em;
    margin: 1.6rem 0 .4rem;
    border-bottom: 1px solid var(--ana-border);
    padding-bottom: 5px;
}

/* â”€â”€ Card (container nativo st.container(border=True)) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"] {
    border: 1px solid var(--ana-border) !important;
    border-radius: 14px !important;
    background: var(--ana-surface);
    box-shadow: 0 1px 3px rgba(7, 29, 65, .06);
    transition: box-shadow .18s ease, transform .18s ease, border-color .18s ease;
    height: 100%;
}
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"]:hover {
    box-shadow: 0 10px 24px rgba(7, 29, 65, .14);
    transform: translateY(-3px);
    border-color: var(--ana-primary) !important;
}

/* ── Cabeçalho do card: badge + título ─────────────────────────────── */
.durh-card-head {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 8px;
}
.durh-badge {
    width: 46px;
    height: 46px;
    border-radius: 12px;
    background: var(--ana-primary-light);
    color: var(--ana-primary);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.durh-card-title {
    font-size: 1.08rem;
    font-weight: 700;
    color: var(--ana-navy);
}
.durh-card-desc {
    font-size: .85rem;
    color: var(--ana-muted);
    line-height: 1.4;
    min-height: 2.4em;
    margin-bottom: 6px;
}

/* â”€â”€ CTA "Abrir â†’" (st.page_link) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stPageLink"] a {
    color: var(--ana-primary) !important;
    font-weight: 600;
    font-size: .85rem;
    padding: 4px 0 0;
}
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stPageLink"] a:hover {
    background: transparent !important;
    text-decoration: none !important;
}
/* a seta (ícone material) desloca levemente no hover do card */
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stPageLink"] span[data-testid="stIconMaterial"] {
    transition: transform .18s ease;
}
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"]:hover [data-testid="stPageLink"] span[data-testid="stIconMaterial"] {
    transform: translateX(4px);
}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Hero + faixa de contexto
# ---------------------------------------------------------------------------
st.markdown(
    f"""
    <div class="durh-hero">
        <div class="durh-hero-title">DURH Diária por Telemetria</div>
        <div class="durh-hero-sub">
            Sistema de Monitoramento e Cadastro &mdash; SFI/ANA.
            Selecione um módulo para começar.
        </div>
    </div>
    <div class="durh-context">
        <span>Olá, <b>{user}</b></span>
        <span class="durh-ctx-badge {role_class}">{role_label}</span>
        <span class="durh-context-date">{hoje}</span>
    </div>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Definição dos cards por seção (filtrados por perfil)
# standalone: TelaInicial.initUI — grade de cards por usuario_logado
# ---------------------------------------------------------------------------
SECOES = [
    ("PRINCIPAL", [
        {
            "title": "Dashboard",
            "desc": "Indicadores e estatísticas do automonitoramento.",
            "icon": "dashboard",
            "page": "pages/PRINCIPAL/1_Dashboard.py",
        },
        {
            "title": "Monitoramento",
            "desc": "Telemetria em tempo real e mapa das estações.",
            "icon": "monitoramento",
            "page": "pages/PRINCIPAL/2_Monitoramento.py",
        },
        {
            "title": "Cadastrados",
            "desc": "Situação do cadastro de operadores e medidores.",
            "icon": "gestao",
            "page": "pages/PRINCIPAL/3_Cadastrados.py",
        },
    ]),
    ("CADASTRO", [
        {
            "title": "Operadores",
            "desc": "Cadastrar operadores de sistema de medição.",
            "icon": "users",
            "page": "pages/CADASTRO/4_Operadores.py",
        },
        {
            "title": "Medidores",
            "desc": "Cadastrar medidores de vazão de água.",
            "icon": "medidor",
            "page": "pages/CADASTRO/5_Medidores.py",
        },
    ]),
    ("ADMINISTRAÇÃO", [
        {
            "title": "ETL",
            "desc": "Atualizar a base de dados (ETL).",
            "icon": "database",
            "page": "pages/ADMINISTRACAO/6_ETL.py",
        },
    ]),
]

# Seções de escrita só aparecem para a role de client edição (igual ao menu).
RW_ONLY = {"CADASTRO", "ADMINISTRAÇÃO"}


def _render_card(col, card: dict) -> None:
    with col:
        with st.container(border=True):
            st.markdown(
                f'<div class="durh-card-head">'
                f'<span class="durh-badge">{icon_svg(card["icon"], 26)}</span>'
                f'<span class="durh-card-title">{card["title"]}</span>'
                f'</div>'
                f'<div class="durh-card-desc">{card["desc"]}</div>',
                unsafe_allow_html=True,
            )
            st.page_link(
                card["page"],
                label="Abrir",
                icon=":material/arrow_forward:",
            )


for nome_secao, cards in SECOES:
    if nome_secao in RW_ONLY and not is_rw:
        continue
    st.markdown(f'<div class="durh-section">{nome_secao}</div>', unsafe_allow_html=True)
    # grade de 3 colunas; novas linhas a cada 3 cards (mantém largura uniforme)
    for inicio in range(0, len(cards), 3):
        linha = cards[inicio:inicio + 3]
        colunas = st.columns(3)
        for coluna, card in zip(colunas, linha):
            _render_card(coluna, card)
