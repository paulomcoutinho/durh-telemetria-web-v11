# standalone: ui_tema.py → StyleConfig — paleta, tipografia e design system ANA
# SAMSE-master design port: cores, tipografia, header fixo, acessibilidade
from urllib.parse import quote

import streamlit as st

from utils.icons import icon_svg

_CSS = """
<style>
/* ════════════════════════════════════════════════════════════════════════
   FONT AWESOME 6 (Free) via CDN — ícones do SAMSE (FontAwesome 4 compat)
   ════════════════════════════════════════════════════════════════════════ */
@import url("https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.7.2/css/all.min.css");

/* ════════════════════════════════════════════════════════════════════════
   VARIÁVEIS ANA / gov.br (base SAMSE)
   ════════════════════════════════════════════════════════════════════════ */
:root {
  /* Cores institucionais ANA — extraídas do SAMSE (azul #165ABF, fieldset-header-color) */
  --ana-navy:           #071D41;
  --ana-navy-mid:       #0C2D5E;
  --ana-primary:        #165ABF;    /* SAMSE: bg-primary, fieldset-header-color */
  --ana-primary-dark:   #0C3F8A;
  --ana-primary-light:  #DBE8FB;
  --ana-primary-xlight: #EFF4FC;
  --ana-bg:             #F3F6FB;
  --ana-surface:        #FFFFFF;
  --ana-border:         #D4DEEF;
  --ana-text:           #071D41;
  --ana-muted:          #5C6E8A;
  --ana-success:        #168821;
  --ana-warning:        #FFCD07;
  --ana-danger:         #E52207;

  /* Sidebar — fundo branco (estilo SAMSE) */
  --sidebar-bg:         #FFFFFF;
  --sidebar-hover:      #EFF4FC;
  --sidebar-active:     #165ABF;
  --sidebar-text:       #071D41;
  --sidebar-text-muted: #5C6E8A;

  /* Header fixo */
  --header-bg:          #071D41;
  --header-text:        #FFFFFF;
  --header-height:      52px;

  /* Tipografia — controle de tamanho (acessibilidade) */
  --ana-font-size-base: 16px;
  --ana-font-size-sm:   0.875rem;
  --ana-font-size-lg:   1.125rem;
}

/* ════════════════════════════════════════════════════════════════════════
   TIPOGRAFIA — Open Sans (SAMSE) como fallback de Rawline
   ════════════════════════════════════════════════════════════════════════ */
@import url('https://fonts.googleapis.com/css2?family=Open+Sans:wght@300;400;500;600;700;800&family=IBM+Plex+Mono:wght@400;500&display=swap');

html, body, .stApp, [class*="css"] {
  font-family: 'Rawline', 'Open Sans', 'Segoe UI', sans-serif !important;
  font-size: var(--ana-font-size-base) !important;
  color: var(--ana-text);
}
code, pre, .stCode {
  font-family: 'IBM Plex Mono', 'Courier New', monospace !important;
}

/* ════════════════════════════════════════════════════════════════════════
   ESCONDER HEADER / MENU PADRÃO DO STREAMLIT
   ════════════════════════════════════════════════════════════════════════ */
#MainMenu { visibility: hidden; }
header[data-testid="stHeader"] { display: none !important; }
.stApp > header { display: none !important; }

/* ── Ajustar padding-top para compensar header fixo custom ──── */
.stApp {
  background-color: var(--ana-bg);
  padding-top: var(--header-height) !important;
}

[data-testid="stMainBlockContainer"],
.block-container {
  padding-top: 1rem !important;
}

/* ════════════════════════════════════════════════════════════════════════
   HEADER PERSONALIZADO (injetado via HTML no app.py)
   ════════════════════════════════════════════════════════════════════════ */
.durh-header {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 999999;
  height: var(--header-height);
  background: var(--header-bg);
  box-shadow: 0 2px 8px rgba(7, 29, 65, 0.25);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px 0 16px;
  font-family: 'Open Sans', 'Rawline', sans-serif;
}

.durh-header-left {
  display: flex;
  align-items: center;
  gap: 14px;
}

.durh-header-logo {
  height: 36px;
  width: auto;
  display: block;
  object-fit: contain;
}

.durh-header-title {
  color: #FFFFFF;
  font-weight: 600;
  font-size: 1.1rem;
  letter-spacing: 0.3px;
  white-space: nowrap;
}

.durh-header-version {
  color: rgba(255,255,255,0.6);
  font-size: 0.75rem;
  font-weight: 400;
  margin-left: 8px;
  padding: 2px 8px;
  border: 1px solid rgba(255,255,255,0.25);
  border-radius: 10px;
  white-space: nowrap;
}

/* --- Badge DEV no header --- */
.durh-dev-badge {
  background: #E52207;
  color: #FFFFFF;
  font-size: 0.6rem;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 3px;
  letter-spacing: 0.5px;
  margin-left: 6px;
  vertical-align: middle;
  line-height: 1.4;
}

.durh-header-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

/* ── Botões de acessibilidade no header (SAMSE: rvfs, contraste) ── */
.durh-acc-btn {
  background: rgba(255,255,255,0.12);
  border: none;
  color: #FFFFFF;
  width: 32px;
  height: 32px;
  border-radius: 4px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  transition: background 0.15s ease;
}
.durh-acc-btn:hover {
  background: rgba(255,255,255,0.25);
}
.durh-acc-btn.active-contrast {
  background: rgba(255,255,255,0.3);
}

.durh-acc-separator {
  width: 1px;
  height: 24px;
  background: rgba(255,255,255,0.2);
  margin: 0 4px;
}

.durh-header-link {
  color: rgba(255,255,255,0.8) !important;
  text-decoration: none !important;
  font-size: 0.85rem;
  padding: 4px 10px;
  border-radius: 4px;
  transition: background 0.15s ease;
  white-space: nowrap;
}
.durh-header-link:hover {
  background: rgba(255,255,255,0.12);
  color: #FFFFFF !important;
}

/* ════════════════════════════════════════════════════════════════════════
   SIDEBAR — Perfil do usuário (SAMSE: menuProfile)
   ════════════════════════════════════════════════════════════════════════ */
[data-testid="stSidebar"] {
  background-color: var(--sidebar-bg) !important;
  padding-top: 0 !important;
}

/* ── Card de perfil no topo da sidebar ── */
.durh-profile-card {
  background: #FFFFFF;
  border-bottom: 1px solid #D4DEEF;
  padding: 16px 16px 14px;
  margin: 0 !important;
}
.durh-profile-name {
  color: #071D41;
  font-weight: 600;
  font-size: 0.95rem;
  display: flex;
  align-items: center;
  gap: 10px;
}
.durh-profile-avatar {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: var(--ana-primary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  font-weight: 700;
  color: #FFF;
  flex-shrink: 0;
}
.durh-profile-role {
  display: inline-block;
  font-size: 0.7rem;
  font-weight: 500;
  color: #5C6E8A;
  background: #F0F4FC;
  padding: 2px 8px;
  border-radius: 10px;
  margin-top: 4px;
  margin-left: 46px;
}
.durh-profile-role.rw {
  background: #DBE8FB;
  color: #165ABF;
}
.durh-profile-role.ro {
  background: #FFF8E1;
  color: #E65100;
}

/* ── Sidebar nav links ── */
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"] {
  border-radius: 4px;
  color: var(--sidebar-text) !important;
  font-size: 0.88rem;
  padding: 8px 16px !important;
  margin: 1px 8px !important;
}
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"]:hover {
  background-color: var(--sidebar-hover) !important;
  color: var(--sidebar-active) !important;
}
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-selected="true"] {
  background-color: var(--sidebar-active) !important;
  color: #FFFFFF !important;
  font-weight: 600 !important;
}
[data-testid="stSidebarNavSeparator"] {
  border-color: #D4DEEF !important;
  margin: 8px 16px !important;
}

/* ── Sidebar elementos de texto ── */
[data-testid="stSidebar"] .stMarkdown p,
[data-testid="stSidebar"] .stCaption {
  color: var(--sidebar-text-muted) !important;
}
[data-testid="stSidebar"] .stMarkdown a {
  color: var(--sidebar-active) !important;
}
[data-testid="stSidebar"] .stMarkdown a:hover {
  color: var(--ana-primary-dark) !important;
}

/* ── Sidebar footer (rodapé com botão sair) ── */
.durh-sidebar-footer {
  position: fixed;
  bottom: 0;
  width: 100%;
  padding: 12px 16px;
  background: #FFFFFF;
  border-top: 1px solid #D4DEEF;
}

/* ════════════════════════════════════════════════════════════════════════
   HEADINGS
   ════════════════════════════════════════════════════════════════════════ */
h1 { font-weight: 400 !important; color: var(--ana-navy) !important; }
h2 { font-weight: 700 !important; color: var(--ana-navy) !important; }
h3 { font-weight: 700 !important; color: var(--ana-navy) !important; }

/* ════════════════════════════════════════════════════════════════════════
   BOTÕES
   ════════════════════════════════════════════════════════════════════════ */
.stButton > button[kind="primary"] {
  background-color: var(--ana-primary) !important;
  border: none !important;
  border-radius: 4px !important;
  font-weight: 600 !important;
  color: #ffffff !important;
  transition: background 0.15s ease;
}
.stButton > button[kind="primary"]:hover {
  background-color: var(--ana-primary-dark) !important;
}

.stButton > button[kind="secondary"] {
  border: 1px solid var(--ana-primary) !important;
  border-radius: 4px !important;
  color: var(--ana-primary) !important;
  background-color: transparent !important;
}
.stButton > button[kind="secondary"]:hover {
  background-color: var(--ana-primary-xlight) !important;
}

/* ── Botão sair na sidebar ── */
.durh-btn-sair {
  width: 100%;
  padding: 8px 12px;
  background: #F8F9FA;
  border: 1px solid #D4DEEF;
  border-radius: 4px;
  color: #5C6E8A !important;
  cursor: pointer;
  font-size: 0.85rem;
  display: flex;
  align-items: center;
  gap: 8px;
  transition: background 0.15s ease;
}
.durh-btn-sair:hover {
  background: #FDECEA;
  border-color: var(--ana-danger);
  color: var(--ana-danger) !important;
}

/* ════════════════════════════════════════════════════════════════════════
   INPUTS, SELECTS, DATE PICKERS
   ════════════════════════════════════════════════════════════════════════ */
.stTextInput input,
.stSelectbox select,
.stMultiSelect [data-baseweb="select"],
.stDateInput input {
  border: 1px solid var(--ana-border) !important;
  border-radius: 4px !important;
  background-color: var(--ana-surface) !important;
  color: var(--ana-text) !important;
}
.stTextInput input:focus,
.stSelectbox select:focus {
  border-color: var(--ana-primary) !important;
  box-shadow: 0 0 0 2px var(--ana-primary-light) !important;
}

/* ════════════════════════════════════════════════════════════════════════
   TABELAS — larguras de colunas (estilo SAMSE) + cabeçalho azul
   ════════════════════════════════════════════════════════════════════════ */
.stDataFrame thead th {
  background-color: var(--ana-primary-xlight) !important;
  color: var(--ana-primary) !important;
  font-weight: 700 !important;
  border-bottom: 2px solid var(--ana-border) !important;
  white-space: nowrap !important;
}
.stDataFrame tbody tr {
  border-bottom: 1px solid #E8EEF7 !important;
}
.stDataFrame tbody tr:hover {
  background-color: var(--ana-primary-xlight) !important;
}
.stDataFrame [data-testid="stDataFrameResizable"] {
  border-radius: 4px !important;
  border: 1px solid var(--ana-border) !important;
}

/* ════════════════════════════════════════════════════════════════════════
   MÉTRICAS / CARDS KPI
   ════════════════════════════════════════════════════════════════════════ */
[data-testid="metric-container"] {
  background-color: var(--ana-surface);
  border: 1px solid var(--ana-border);
  border-radius: 4px;
  padding: 16px;
  box-shadow: 0 1px 3px rgba(7, 29, 65, 0.06);
}
[data-testid="stMetricLabel"] {
  color: var(--ana-muted) !important;
  font-size: 0.8rem !important;
  font-weight: 500 !important;
}
[data-testid="stMetricValue"] {
  color: var(--ana-primary) !important;
  font-weight: 700 !important;
}

/* ════════════════════════════════════════════════════════════════════════
   ALERTAS (SAMSE: alert-danger, alert-success, etc.)
   ════════════════════════════════════════════════════════════════════════ */
.stAlert[data-baseweb="notification"][kind="error"] {
  background-color: #FDECEA !important;
  border-left: 4px solid var(--ana-danger) !important;
  color: var(--ana-danger) !important;
}
.stAlert[data-baseweb="notification"][kind="success"] {
  background-color: #E9F7EA !important;
  border-left: 4px solid var(--ana-success) !important;
}
.stAlert[data-baseweb="notification"][kind="warning"] {
  background-color: #FFFDE7 !important;
  border-left: 4px solid var(--ana-warning) !important;
}

/* ════════════════════════════════════════════════════════════════════════
   MODAIS (estilo Bootstrap — st.dialog)
   ════════════════════════════════════════════════════════════════════════ */
div[data-testid="stDialog"] > div {
  border-radius: 4px !important;
  border: 1px solid var(--ana-border) !important;
  box-shadow: 0 8px 32px rgba(7, 29, 65, 0.15) !important;
}

/* ════════════════════════════════════════════════════════════════════════
   DIVISORES
   ════════════════════════════════════════════════════════════════════════ */
hr {
  border-color: var(--ana-border) !important;
}

/* ════════════════════════════════════════════════════════════════════════
   SCROLLBAR DISCRETA
   ════════════════════════════════════════════════════════════════════════ */
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: var(--ana-bg); }
::-webkit-scrollbar-thumb { background: var(--ana-border); border-radius: 3px; }
::-webkit-scrollbar-thumb:hover { background: var(--ana-muted); }

/* ════════════════════════════════════════════════════════════════════════
   ALTO CONTRASTE (toggle via JS)
   ════════════════════════════════════════════════════════════════════════ */
body.high-contrast,
body.high-contrast .stApp {
  --ana-bg: #000000 !important;
  --ana-surface: #111111 !important;
  --ana-text: #FFFFFF !important;
  --ana-border: #888888 !important;
  --ana-muted: #CCCCCC !important;
  --ana-primary-light: #333366 !important;
  --ana-primary-xlight: #222244 !important;
  background-color: #000000 !important;
  color: #FFFFFF !important;
}

body.high-contrast .durh-header {
  background: #000000 !important;
  border-bottom: 2px solid #FFFFFF !important;
}

body.high-contrast [data-testid="stSidebar"] {
  background-color: #000000 !important;
  border-right: 2px solid #FFFFFF !important;
}

body.high-contrast .durh-profile-card {
  background: #111111 !important;
  border-bottom: 2px solid #FFFFFF !important;
}

body.high-contrast [data-testid="stSidebar"] [data-testid="stSidebarNavLink"] {
  color: #FFFFFF !important;
}
body.high-contrast [data-testid="stSidebar"] [data-testid="stSidebarNavLink"]:hover {
  background-color: #333333 !important;
}
body.high-contrast [data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-selected="true"] {
  background-color: #444444 !important;
}

/* ════════════════════════════════════════════════════════════════════════
   RESPONSIVIDADE
   ════════════════════════════════════════════════════════════════════════ */
@media (max-width: 768px) {
  .durh-header-title { font-size: 0.9rem; }
  .durh-header-version { display: none; }
  .durh-acc-separator { display: none; }
}
</style>
"""

_NAVIGATION_ICONS = {
    "Dashboard": "dashboard",
    "Monitoramento": "monitoramento",
    "Cadastrados": "gestao",
    "Operadores": "users",
    "Medidores": "medidor",
    "ETL": "database",
}


def _navigation_icons_css() -> str:
    rules = []
    for route, icon_name in _NAVIGATION_ICONS.items():
        svg_uri = quote(icon_svg(icon_name, 18), safe="")
        rules.append(
            f'[data-testid="stSidebar"] '
            f'[data-testid="stSidebarNavLink"][href$="/{route}"]::before {{'
            'content: "";'
            'width: 18px;'
            'height: 18px;'
            'flex: 0 0 18px;'
            'background-color: currentColor;'
            f'-webkit-mask: url("data:image/svg+xml,{svg_uri}") center / contain no-repeat;'
            f'mask: url("data:image/svg+xml,{svg_uri}") center / contain no-repeat;'
            '}'
        )
    return "<style>" + "".join(rules) + "</style>"


def apply_theme() -> None:
    """Injeta o CSS do design system ANA."""
    st.markdown(_CSS + _navigation_icons_css(), unsafe_allow_html=True)
