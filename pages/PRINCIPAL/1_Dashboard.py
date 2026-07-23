# standalone: widget_dashboard.py → WidgetDashboard + GaugeSemicircular + GraficoUAM
import streamlit as st
import plotly.graph_objects as go
import pandas as pd

from components.auth import require_auth, check_db_alive
from components.theme import apply_theme
from components.db import run_query
from utils.queries import (
    SQL_OPERADORES,
    SQL_USUARIOS_CAD, SQL_USUARIOS_OBR,
    SQL_EMPR_CAD,    SQL_EMPR_OBR,
    SQL_INTERF_CAD,  SQL_INTERF_OBR,
    SQL_MEDIDORES,   SQL_UAM,
)

apply_theme()
require_auth()
check_db_alive()

# ---------------------------------------------------------------------------
# CSS local — cards KPI e seções
# ---------------------------------------------------------------------------
st.markdown("""
<style>
.kpi-card {
    background: var(--ana-surface);
    border: 1px solid var(--ana-border);
    border-radius: 4px;
    padding: 20px 16px 16px;
    text-align: center;
}
.kpi-label {
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    color: var(--ana-muted);
    text-transform: uppercase;
    margin-bottom: 6px;
}
.kpi-value {
    font-size: 1.75rem;
    font-weight: 700;
    color: var(--ana-primary);
    line-height: 1;
}
.kpi-sub {
    font-size: 0.75rem;
    color: var(--ana-muted);
    margin-top: 4px;
}
.section-title {
    font-size: 0.8rem;
    font-weight: 700;
    color: var(--ana-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    margin: 1.5rem 0 0.5rem;
    border-bottom: 1px solid var(--ana-border);
    padding-bottom: 4px;
}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Cabeçalho
# ---------------------------------------------------------------------------
st.markdown("<h1>Dashboard</h1>", unsafe_allow_html=True)
st.caption("Indicadores do automonitoramento — SFI/ANA")


# ---------------------------------------------------------------------------
# Carga de dados
# standalone: WidgetDashboard.carregar_dados()
# ---------------------------------------------------------------------------
@st.cache_data(ttl=300, show_spinner=False)
def _carregar_kpis() -> dict:
    """Executa todas as queries de KPI e retorna um dict com os resultados."""
    return {
        "operadores":   run_query(SQL_OPERADORES,   fetchall=False)[0],
        "usuarios_cad": run_query(SQL_USUARIOS_CAD, fetchall=False)[0],
        "usuarios_obr": run_query(SQL_USUARIOS_OBR, fetchall=False)[0],
        "empr_cad":     run_query(SQL_EMPR_CAD,     fetchall=False)[0],
        "empr_obr":     run_query(SQL_EMPR_OBR,     fetchall=False)[0],
        "interf_cad":   run_query(SQL_INTERF_CAD,   fetchall=False)[0],
        "interf_obr":   run_query(SQL_INTERF_OBR,   fetchall=False)[0],
        "medidores":    run_query(SQL_MEDIDORES,     fetchall=False)[0],
    }


@st.cache_data(ttl=300, show_spinner=False)
def _carregar_uam() -> list[tuple]:
    """Retorna lista de (nome_uam, obrigados, cadastrados)."""
    return run_query(SQL_UAM)


with st.spinner("Carregando indicadores…"):
    try:
        kpi = _carregar_kpis()
        dados_uam = _carregar_uam()
    except Exception as exc:
        st.error(f"Erro ao carregar dados do Dashboard: {exc}")
        st.stop()


# ---------------------------------------------------------------------------
# Utilitários
# standalone: GaugeSemicircular._cor_por_percentual + GraficoUAM.paintEvent
# Cores gov.br (skill § 7): verde #168821 · amarelo #FFCD07 · vermelho #E52207
# ---------------------------------------------------------------------------
def _pct(cad: int, obr: int) -> float:
    return round(cad / obr * 100, 1) if obr > 0 else 0.0


def _gauge_color(pct: float) -> str:
    if pct >= 70:
        return "#168821"
    if pct >= 40:
        return "#FFCD07"
    return "#E52207"


def _bar_color(pct: float) -> str:
    return _gauge_color(pct)


def _kpi_card(label: str, value: str, sub: str = "") -> str:
    sub_html = f'<div class="kpi-sub">{sub}</div>' if sub else ""
    return (
        f'<div class="kpi-card">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'{sub_html}'
        f'</div>'
    )


# ---------------------------------------------------------------------------
# Seção 1 — 5 cards KPI
# standalone: WidgetDashboard._criar_card — 5 métricas na linha superior
# ---------------------------------------------------------------------------
st.markdown('<div class="section-title">Visão Geral</div>', unsafe_allow_html=True)

c1, c2, c3, c4, c5 = st.columns(5)

with c1:
    st.markdown(
        _kpi_card("Operadores", str(kpi["operadores"])),
        unsafe_allow_html=True,
    )
with c2:
    st.markdown(
        _kpi_card(
            "Usuários",
            f"{kpi['usuarios_cad']}/{kpi['usuarios_obr']}",
        ),
        unsafe_allow_html=True,
    )
with c3:
    st.markdown(
        _kpi_card(
            "Empreendimentos",
            f"{kpi['empr_cad']}/{kpi['empr_obr']}",
        ),
        unsafe_allow_html=True,
    )
with c4:
    st.markdown(
        _kpi_card(
            "Interferências",
            f"{kpi['interf_cad']}/{kpi['interf_obr']}",
        ),
        unsafe_allow_html=True,
    )
with c5:
    st.markdown(
        _kpi_card("Medidores ativos", str(kpi["medidores"])),
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Seção 2 — 2 gauges Plotly semicirculares
# standalone: GaugeSemicircular (QPainter, 180°) → go.Indicator
# Skill § 7: steps em faixas coloridas, bar com cor dinâmica por threshold
# ---------------------------------------------------------------------------
st.markdown('<div class="section-title">Cobertura</div>', unsafe_allow_html=True)


def _render_gauge(label: str, cad: int, obr: int) -> go.Figure:
    """Gauge semicircular Plotly.
    standalone: GaugeSemicircular.paintEvent — arco de 180°, cor por percentual.
    """
    pct   = _pct(cad, obr)
    color = _gauge_color(pct)
    fig   = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=pct,
            title={"text": label, "font": {"size": 13, "color": "#071D41"}},
            number={
                "suffix": "%",
                "valueformat": ".1f",
                "font": {"size": 28, "color": color},
            },
            gauge={
                "axis": {
                    "range": [0, 100],
                    "tickwidth": 1,
                    "tickcolor": "#D4DEEF",
                    "tickfont": {"size": 10, "color": "#5C6E8A"},
                },
                "bar": {"color": color, "thickness": 0.3},
                "bgcolor": "white",
                "borderwidth": 0,
                "steps": [
                    {"range": [0,  40], "color": "#fde8e6"},
                    {"range": [40, 70], "color": "#fef9e7"},
                    {"range": [70,100], "color": "#e6f9f3"},
                ],
            },
        )
    )
    fig.update_layout(
        height=220,
        margin={"t": 40, "b": 10, "l": 20, "r": 20},
        paper_bgcolor="white",
        font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
    )
    return fig


g1, g2 = st.columns(2)

with g1:
    st.plotly_chart(
        _render_gauge(
            "Empreendimentos cadastrados",
            kpi["empr_cad"],
            kpi["empr_obr"],
        ),
        use_container_width=True,
        config={"displayModeBar": False},
    )

with g2:
    st.plotly_chart(
        _render_gauge(
            "Interferências cadastradas",
            kpi["interf_cad"],
            kpi["interf_obr"],
        ),
        use_container_width=True,
        config={"displayModeBar": False},
    )


# ---------------------------------------------------------------------------
# Seção 3 — Gráfico de barras horizontais por UAM
# standalone: GraficoUAM.paintEvent — barras coloridas, rótulo cadastrados/obrigados
# Skill § 7: barras horizontais Plotly, cor por threshold, rótulo sobreposto
# ---------------------------------------------------------------------------
st.markdown(
    '<div class="section-title">'
    "Interferências por Unidade de Automonitoramento — % cadastrado / obrigado"
    "</div>",
    unsafe_allow_html=True,
)

if dados_uam:
    df = pd.DataFrame(dados_uam, columns=["nome_uam", "obrigados", "cadastrados"])
    df["pct"]   = df.apply(lambda r: _pct(r["cadastrados"], r["obrigados"]), axis=1)
    df["color"] = df["pct"].apply(_bar_color)
    df["texto"] = df.apply(
        lambda r: f"{r['cadastrados']}/{r['obrigados']}", axis=1
    )
    df["pct_fmt"] = df["pct"].apply(lambda p: f"{p:.0f}%")

    # Ordena do menor para o maior percentual (barras crescem de baixo para cima)
    df = df.sort_values("pct", ascending=True)

    # Uma trace por cor para legenda/cores independentes
    fig_uam = go.Figure()
    for cor in ["#E52207", "#FFCD07", "#168821"]:
        subset = df[df["color"] == cor]
        if subset.empty:
            continue
        rotulo_legenda = (
            "< 40%"   if cor == "#E52207" else
            "40–69%" if cor == "#FFCD07" else
            "≥ 70%"
        )
        fig_uam.add_trace(
            go.Bar(
                x=subset["pct"],
                y=subset["nome_uam"],
                orientation="h",
                marker_color=cor,
                text=subset["texto"],          # "cadastrados/obrigados"
                textposition="inside",
                textfont={"size": 10, "color": "white"},
                customdata=subset[["pct_fmt", "obrigados", "cadastrados"]].values,
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    "Cadastrados: %{customdata[2]}<br>"
                    "Obrigados: %{customdata[1]}<br>"
                    "Cobertura: %{customdata[0]}"
                    "<extra></extra>"
                ),
                name=rotulo_legenda,
            )
        )

    # Linha de referência 70%
    fig_uam.add_vline(
        x=70,
        line_dash="dot",
        line_color="#168821",
        line_width=1,
        annotation_text="70%",
        annotation_font_size=10,
        annotation_font_color="#168821",
    )
    # Linha de referência 40%
    fig_uam.add_vline(
        x=40,
        line_dash="dot",
        line_color="#FFCD07",
        line_width=1,
        annotation_text="40%",
        annotation_font_size=10,
        annotation_font_color="#856404",
    )

    altura = max(300, len(df) * 28 + 60)

    fig_uam.update_layout(
        barmode="overlay",
        xaxis={
            "range": [0, 105],
            "title": "% cadastrado",
            "ticksuffix": "%",
            "gridcolor": "#EFF4FC",
            "tickfont": {"size": 10, "color": "#5C6E8A"},
        },
        yaxis={
            "tickfont": {"size": 10, "color": "#071D41"},
            "automargin": True,
        },
        height=altura,
        margin={"t": 10, "b": 40, "l": 10, "r": 30},
        paper_bgcolor="white",
        plot_bgcolor="white",
        legend={
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.01,
            "xanchor": "left",
            "x": 0,
            "font": {"size": 10},
        },
        font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
    )

    _dash_uam_ver = st.session_state.get("dash._uam_ver", 0)
    ev_uam = st.plotly_chart(
        fig_uam,
        use_container_width=True,
        on_select="rerun",
        key=f"dash_uam_barras_{_dash_uam_ver}",
        config={"displayModeBar": False},
    )
    if ev_uam.selection and ev_uam.selection.points:
        _uam_selecionada = ev_uam.selection.points[0].get("y")
        if _uam_selecionada:
            st.session_state["monit._busca_pendente"] = {
                "criterio": "UAM",
                "termo": str(_uam_selecionada),
            }
            st.session_state["dash._uam_ver"] = _dash_uam_ver + 1
            st.switch_page("pages/PRINCIPAL/2_Monitoramento.py")
else:
    st.info("Nenhum dado de UAM disponível.")

# ---------------------------------------------------------------------------
# Rodapé
# ---------------------------------------------------------------------------
st.divider()
st.caption("Dados atualizados a cada 5 minutos")
