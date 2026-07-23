# -*- coding: utf-8 -*-
# standalone: janela_monitoramento.py + janela_monitoramento_detalhes.py
#             + janela_graficos_medidor.py + verificacao_outorgado_thread.py
#             + calc_mes_thread.py
from __future__ import annotations

import calendar
import io
import os as _os
import re
import traceback
import zipfile
from datetime import date, datetime, timedelta

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as _stc
from plotly.subplots import make_subplots

from components.auth import require_auth, check_db_alive
from components.db import get_conn, run_query
from components.theme import apply_theme
from components.auditoria import registrar_auditoria, registrar_auditoria_conn
from utils.queries import (
    SQL_AUTOCOMPLETE, SQL_BUSCA,
    SQL_CONSUMO_MENSAL, SQL_CONSUMO_PERIODO, SQL_OUTORGADO_MENSAL,
)
from utils.validators import fmt_br
from components.export import criar_workbook_alerta, xlsx_bytes as _xlsx_bytes

apply_theme()
require_auth()
check_db_alive()

INTERVALO_PADRAO_15MIN = 900.0
FATOR_SEGURANCA_OUTLIER = 5.0
METODOLOGIA_OUTLIERS_PDF = _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.dirname(__file__))),
    "docs",
    "metodologia_outliers_hidrometros.pdf",
)

# ---------------------------------------------------------------------------
# CSS local
# ---------------------------------------------------------------------------
st.markdown("""
<style>
.alerta-row   { background: #f8d7da !important; }
.section-title {
    font-size:.8rem; font-weight:700; color:var(--ana-muted);
    text-transform:uppercase; letter-spacing:.08em;
    margin:1.5rem 0 .5rem; border-bottom:1px solid var(--ana-border);
    padding-bottom:4px;
}
.cal-cell {
    display:inline-block; min-width:52px; text-align:center;
    padding:6px 4px; border-radius:4px; font-size:.75rem;
    border:1px solid var(--ana-border); margin:2px;
}
.cal-ok    { background:#e6f9f3; color:#155724; }
.cal-zero  { background:#f8f9fa; color:#aaa; }
.cal-anom  { background:#fff3cd; color:#856404; }
.cal-sel   { outline:2px solid var(--ana-primary); }
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Helpers SQL — queries locais (não publicadas em queries.py)
# ---------------------------------------------------------------------------
_SQL_MED_BY_INTERF = """
    SELECT DISTINCT
        i.intervencao_id                         AS id,
        i.rotulo_intervencao_medidor             AS rotulo_medidor,
        COALESCE(tb.vazao_nominal, 0)            AS vazao_nominal,
        COALESCE(i.usuario,  'Não informado')    AS usuario,
        COALESCE(i.operador, 'Não informado')    AS operador,
        i.nu_cnarh                               AS cnarh,
        i.nu_interferencia_cnarh                 AS codigo_interferencia
    FROM view_usuario_operador_id_rotulo i
    LEFT JOIN tb_intervencao tb ON tb.id = i.intervencao_id
    WHERE TRIM(i.nu_interferencia_cnarh::text) = TRIM(%s::text)
      AND i.nu_interferencia_cnarh <> 'TESTE'
      AND i.rotulo_intervencao_medidor !~~ '%%999%%'
      AND i.rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND i.rotulo_intervencao_medidor !~~ '%%#'
    ORDER BY rotulo_medidor;
"""

_SQL_DIARIO = """
    SELECT
        DATE(t.data)          AS data_dia,
        COALESCE(SUM(t.consumo_diario), 0) AS consumo_diario,
        tb.vazao_nominal
    FROM tb_telemetria_intervencao_diaria t
    JOIN tb_intervencao tb ON tb.id = t.intervencao_id
    WHERE t.intervencao_id = ANY(%s)
      AND DATE(t.data) BETWEEN %s AND %s
    GROUP BY DATE(t.data), tb.vazao_nominal
    ORDER BY DATE(t.data);
"""

# Versão desagregada — retém intervencao_id para sub-aba "Por interferência"
_SQL_DIARIO_POR_ID = """
    SELECT
        DATE(t.data)                       AS data_dia,
        COALESCE(SUM(t.consumo_diario), 0) AS consumo_diario,
        t.intervencao_id
    FROM tb_telemetria_intervencao_diaria t
    WHERE t.intervencao_id = ANY(%s)
      AND DATE(t.data) BETWEEN %s AND %s
    GROUP BY DATE(t.data), t.intervencao_id
    ORDER BY DATE(t.data);
"""

_SQL_15MIN = """
    SELECT data, vazao, consumo, duracao
    FROM tb_telemetria_intervencao
    WHERE intervencao_id = %s
      AND DATE(data) = %s
    ORDER BY data;
"""

_SQL_15MIN_UPDATE = """
    UPDATE tb_telemetria_intervencao
    SET vazao = %s, consumo = %s, duracao = %s
    WHERE id = %s;
"""

_SQL_15MIN_ID = """
    SELECT id, data, vazao, consumo, duracao
    FROM tb_telemetria_intervencao
    WHERE intervencao_id = %s AND DATE(data) = %s
    ORDER BY data;
"""

_SQL_MENSAL_GRAF = """
    SELECT EXTRACT(MONTH FROM DATE(data))::int AS mes,
           SUM(consumo_diario)                 AS consumo,
           intervencao_id
    FROM tb_telemetria_intervencao_diaria
    WHERE intervencao_id = ANY(%s)
      AND EXTRACT(YEAR FROM DATE(data)) = %s
    GROUP BY mes, intervencao_id
    ORDER BY mes;
"""

_SQL_MED_INFO = """
    SELECT id, rotulo_medidor, nu_cnarh, nu_interferencia_cnarh,
           nome_usuario, nome_operador, vazao_nominal
    FROM view_ft_intervencao
    WHERE id = ANY(%s);
"""

# standalone: JanelaGraficosMedidor.get_volumes_outorgados
_SQL_VOL_OUT_ANUAL = """
    SELECT vol_jan, vol_fev, vol_mar, vol_abr, vol_mai, vol_jun,
           vol_jul, vol_ago, vol_set, vol_out, vol_nov, vol_dez
    FROM view_volume_outorgado
    WHERE codigo_interferencia = %s
    LIMIT 1;
"""

# standalone: JanelaGraficosMedidor._carregar_mapa_aba
_SQL_MAPA_MEDIDORES = """
    SELECT
        v.id,
        COALESCE(v.nome_usuario,           'N/I') AS nome_usuario,
        COALESCE(v.nome_operador,          'N/I') AS nome_operador,
        COALESCE(v.nu_interferencia_cnarh, '')    AS nu_interferencia_cnarh,
        COALESCE(v.nu_cnarh,               '')    AS nu_cnarh,
        COALESCE(v.rotulo_medidor,         '')    AS rotulo_medidor,
        ST_Y(ST_Transform(v.geom, 4326))          AS latitude,
        ST_X(ST_Transform(v.geom, 4326))          AS longitude,
        COALESCE(v.vazao_nominal::text,    '')    AS vazao_nominal,
        COALESCE(v.potencia::text,         '')    AS potencia,
        COALESCE(v.tipo_medidor,           '')    AS tipo_medidor,
        COALESCE(v.modo_transmissao,       '')    AS modo_transmissao,
        COALESCE(v.codigo_uc,              '')    AS codigo_uc
    FROM view_ft_intervencao v
    WHERE v.id = ANY(%s)
      AND v.geom IS NOT NULL
    ORDER BY v.rotulo_medidor;
"""

# standalone: JanelaGraficosMedidor._buscar_obrigatorias_geojson
_SQL_MAPA_OBRIGATORIAS = """
    SELECT
        ST_Y(ST_Transform(geom, 4326))              AS latitude,
        ST_X(ST_Transform(geom, 4326))              AS longitude,
        COALESCE(cadastrado,                'não')  AS cadastrado,
        COALESCE(numero_cadastro::text,     '')     AS cnarh,
        COALESCE(codigo_interferencia::text,'')     AS interferencia,
        COALESCE(nome_usuario,              '')     AS nome,
        COALESCE(nome_empreendimento,       '')     AS empreendimento,
        COALESCE(numero_resolucao::text,    '')     AS resolucao,
        COALESCE(finalidade,                '')     AS finalidade,
        COALESCE(motivo,                    '')     AS motivo,
        COALESCE(prazo_maximo_inicio::text, '')     AS prazo_inicio,
        COALESCE(fim_obrigatoriedade::text, '')     AS fim_obrigatoriedade,
        COALESCE(vazao_media_m3_h::text,    '')     AS vazao_media,
        COALESCE(vazao_maxima_m3_h::text,   '')     AS vazao_maxima
    FROM view_ft_captacao_obrigatoriedade
    WHERE geom IS NOT NULL;
"""

_MESES_BR = [
    "", "Janeiro","Fevereiro","Março","Abril","Maio","Junho",
    "Julho","Agosto","Setembro","Outubro","Novembro","Dezembro",
]


def _slug_nome_arquivo(txt: str) -> str:
    mapa = str.maketrans(
        "ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇáàâãäéèêëíìîïóòôõöúùûüç",
        "AAAAAEEEEIIIIOOOOOUUUUCaaaaaeeeeiiiiooooouuuuc",
    )
    txt = txt.translate(mapa)
    return re.sub(r"[^A-Za-z0-9]+", "_", txt).strip("_")


def _nome_arquivo_alerta_consumo(meses_res: list[dict]) -> str:
    agora = datetime.now()
    sufixo = agora.strftime("%Y%m%d_%H%M")
    if len(meses_res) == 1:
        mes_nome = _MESES_BR[int(meses_res[0].get("mes") or 0)] or meses_res[0]["nome_mes"]
        return f"ALERTA_CONSUMO_{_slug_nome_arquivo(mes_nome)}_{sufixo}.xlsx"
    return f"ALERTA_CONSUMO_{len(meses_res)}_periodos_{sufixo}.xlsx"

# ---------------------------------------------------------------------------
# Inicialização de estado
# standalone: JanelaMonitoramento.__init__
# ---------------------------------------------------------------------------
for _k, _v in {
    "monit.criterio":   "CNARH",
    "monit.termo":      "",
    "monit.resultados": [],
    "monit.ids":        [],
    "monit.dados":      [],
    "monit.data_sel":   None,
    "monit.modo_edicao":False,
    "monit.verif":      None,
    "monit.mes_sel":    date.today().month,
    "monit.ano_sel":    date.today().year,
    "monit.aba_det":    "Consumo Mensal",
    "monit._sel_opts":            [],
    "monit._sel_ver":             0,
    "monit._verif_collapsed":     False,
    "monit._last_interf_handled": None,
    "monit.export_visible":       False,
    "monit._det_refresh_ver":     0,
    "monit._force_aba_mensal":    False,
    "monit.data_src":             None,
    "monit._det_ids_sig":         None,
    "monit.aba_det_prev":         "Consumo Mensal",
    "monit.export_diario_mes":    None,
    "monit.export_diario_ano":    None,
}.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v

_busca_pendente = st.session_state.pop("monit._busca_pendente", None)
if isinstance(_busca_pendente, dict):
    _crit_pendente = _busca_pendente.get("criterio")
    _termo_pendente = str(_busca_pendente.get("termo") or "").strip()
    if _crit_pendente in SQL_BUSCA and _termo_pendente:
        st.session_state["monit.criterio"] = _crit_pendente
        st.session_state["monit.termo"] = _termo_pendente
        try:
            _res = run_query(SQL_BUSCA[_crit_pendente], (f"%{_termo_pendente}%",))
            st.session_state["monit.resultados"] = _res
            st.session_state["monit.ids"] = []
            st.session_state["monit.dados"] = []
            st.session_state["monit.verif"] = None
            st.session_state["monit._sel_opts"] = []
            st.session_state["monit._last_interf_handled"] = None
            st.session_state["monit.export_visible"] = False
            st.session_state["monit._busca_sem_resultado"] = (
                None if _res else {
                    "criterio": _crit_pendente,
                    "termo": _termo_pendente,
                }
            )
        except Exception as exc:
            st.session_state["monit._busca_sem_resultado"] = None
            st.error(f"Erro na busca enviada pelo Dashboard: {exc}")


def _resetar_detalhes_apos_verificacao() -> None:
    """Limpa seleções abertas nos Detalhes após nova verificação global."""
    st.session_state["monit.data_sel"] = None
    st.session_state["monit.data_src"] = None
    st.session_state["monit.export_visible"] = False
    st.session_state["monit.export_diario_mes"] = None
    st.session_state["monit.export_diario_ano"] = None
    st.session_state["monit.modo_edicao"] = False
    st.session_state["monit.aba_det"] = "Consumo Mensal"
    st.session_state["monit.aba_det_prev"] = "Consumo Mensal"
    st.session_state["monit._force_aba_mensal"] = True
    st.session_state["monit._det_refresh_ver"] = (
        st.session_state.get("monit._det_refresh_ver", 0) + 1
    )
    for _key in list(st.session_state.keys()):
        if (
            _key.startswith("exp.")
            or _key.startswith("expd.")
            or _key.startswith("exp15.")
            or _key.startswith("del.")
            or _key.startswith("monit.calc_real.")
            or _key.startswith("graf.ctrl.")
        ):
            st.session_state.pop(_key, None)


def _limpar_detalhes_ao_trocar_aba() -> None:
    """Fecha seleções abertas quando o usuário troca a aba de Detalhes."""
    st.session_state["monit.data_sel"] = None
    st.session_state["monit.data_src"] = None
    st.session_state["monit.export_visible"] = False
    st.session_state["monit.export_diario_mes"] = None
    st.session_state["monit.export_diario_ano"] = None
    st.session_state["monit.modo_edicao"] = False
    st.session_state["monit._det_refresh_ver"] = (
        st.session_state.get("monit._det_refresh_ver", 0) + 1
    )
    for _key in list(st.session_state.keys()):
        if (
            _key.startswith("exp.")
            or _key.startswith("expd.")
            or _key.startswith("exp15.")
            or _key.startswith("del.")
            or _key.startswith("monit.calc_real.")
            or _key.startswith("graf.ctrl.")
        ):
            st.session_state.pop(_key, None)


# ---------------------------------------------------------------------------
# Seção 1 — Busca de medidores
# standalone: JanelaMonitoramento.buscar_medidores_autocomplete + buscar_ou_limpar
# ---------------------------------------------------------------------------
st.markdown("<h1>Monitoramento</h1>", unsafe_allow_html=True)
st.caption("Busca e análise de medidores de telemetria")

# Vindo do cadastro de Medidores ("Ver no mapa"): medidores já pré-carregados.
if st.session_state.pop("monit._from_cadastro", False):
    st.success(
        "Medidores recém-cadastrados carregados no Mapa."
    )

st.markdown('<div class="section-title">Busca de medidores</div>', unsafe_allow_html=True)

col_crit, col_term, col_btn = st.columns([1.4, 3, 1])

with col_crit:
    criterio = st.selectbox(
        "Buscar por",
        ["CNARH", "Usuário", "UAM", "Sistema Hídrico"],
        key="monit.criterio",
        label_visibility="collapsed",
    )

with col_term:
    termo_raw = st.text_input(
        "Termo de busca",
        placeholder={
            "CNARH":          "Número CNARH (ex.: 0000001)",
            "Usuário":        "Nome do usuário / empreendimento",
            "UAM":            "Nome da unidade de automonitoramento",
            "Sistema Hídrico":"Nome do sistema hídrico",
        }.get(criterio, "Digite o termo…"),
        key="monit.termo",
        label_visibility="collapsed",
    )

# Autocompletar em tempo real
_sugestoes: list[str] = []
if termo_raw and len(termo_raw) >= 2:
    try:
        _rows = run_query(
            SQL_AUTOCOMPLETE[criterio],
            (f"%{termo_raw}%",),
        )
        _sugestoes = [r[0] for r in _rows if r[0]]
    except Exception:
        pass

termo_final = termo_raw
if _sugestoes and termo_raw not in _sugestoes:
    def _on_sugestao_sel() -> None:
        _v = st.session_state["monit._sug"]
        if _v == "— selecione ou continue digitando —":
            return
        _crit = st.session_state["monit.criterio"]
        try:
            _res = run_query(SQL_BUSCA[_crit], (f"%{_v}%",))
            st.session_state["monit.resultados"]           = _res
            st.session_state["monit.ids"]                  = []
            st.session_state["monit.dados"]                = []
            st.session_state["monit.verif"]                = None
            st.session_state["monit._sel_opts"]            = []
            st.session_state["monit._last_interf_handled"] = None
            st.session_state["monit.export_visible"]       = False
            st.session_state["monit._busca_sem_resultado"] = (
                None if _res else {"criterio": _crit, "termo": _v}
            )
        except Exception:
            pass

    with col_term:
        _sel = st.selectbox(
            "Sugestões",
            ["— selecione ou continue digitando —"] + _sugestoes,
            key="monit._sug",
            label_visibility="collapsed",
            on_change=_on_sugestao_sel,
        )
        if _sel != "— selecione ou continue digitando —":
            termo_final = _sel

with col_btn:
    buscar = st.button("Buscar", type="primary", use_container_width=True)

if buscar and termo_final:
    try:
        _res = run_query(SQL_BUSCA[criterio], (f"%{termo_final}%",))
        st.session_state["monit.resultados"]          = _res
        st.session_state["monit.ids"]                 = []
        st.session_state["monit.dados"]               = []
        st.session_state["monit.verif"]               = None
        st.session_state["monit._sel_opts"]           = []
        st.session_state["monit._last_interf_handled"] = None
        st.session_state["monit.export_visible"]       = False
        st.session_state["monit._busca_sem_resultado"] = (
            None if _res else {"criterio": criterio, "termo": termo_final}
        )
    except Exception as exc:
        st.session_state["monit._busca_sem_resultado"] = None
        st.error(f"Erro na busca: {exc}")

_busca_sem_resultado = st.session_state.get("monit._busca_sem_resultado")
if (
    _busca_sem_resultado
    and _busca_sem_resultado.get("criterio") == criterio
    and _busca_sem_resultado.get("termo") == termo_final
):
    st.warning(
        f"Nenhum medidor encontrado para {_busca_sem_resultado['criterio']} "
        f"\"{_busca_sem_resultado['termo']}\"."
    )

# ---------------------------------------------------------------------------
# Seção 2 — Resultados e seleção múltipla
# standalone: lista_resultados (QListWidget ExtendedSelection)
# ---------------------------------------------------------------------------
resultados = st.session_state["monit.resultados"]

if resultados:
    st.markdown('<div class="section-title">Resultados</div>', unsafe_allow_html=True)

    df_res = pd.DataFrame(
        resultados,
        columns=["id","rotulo","vazao","usuario","operador","cnarh","cod_interf"],
    )

    opts   = df_res.apply(
        lambda r: f"{r['rotulo']} | {r['cnarh']} | {r['usuario']}", axis=1
    ).tolist()
    id_map = dict(zip(opts, df_res["id"].tolist()))

    # Chave versionada: ao incrementar monit._sel_ver (feito pelo handler de
    # clique na tabela de verificação), o Streamlit trata o widget como novo e
    # aplica o default, que contém a seleção pré-carregada da interferência.
    # Sem incremento, a mesma chave persiste a seleção do usuário normalmente.
    _cur_sel = st.session_state.get("monit._sel_opts", [])
    _sel_ver = st.session_state.get("monit._sel_ver", 0)
    sel_opts = st.multiselect(
        f"{len(resultados)} medidor(es) encontrado(s) — selecione um ou mais:",
        options=opts,
        default=[o for o in _cur_sel if o in opts],
        key=f"_monit_sel_{_sel_ver}",
    )
    st.session_state["monit._sel_opts"] = sel_opts  # persiste para próximo run

    if sel_opts:
        ids_sel   = [id_map[o] for o in sel_opts]
        dados_sel = df_res[df_res["id"].isin(ids_sel)].to_dict("records")
        st.session_state["monit.ids"]   = ids_sel
        st.session_state["monit.dados"] = dados_sel
    else:
        st.session_state["monit.ids"]            = []
        st.session_state["monit.dados"]          = []
        st.session_state["monit.export_visible"] = False

# ---------------------------------------------------------------------------
# Seção 3 — Verificação consumo vs. outorgado (global — sem filtro por medidor)
# standalone: QTimer.singleShot(300, _perguntar_verificacao_consumo) —
#   dispara ao abrir a janela, antes de qualquer busca de medidor
# ---------------------------------------------------------------------------
ids_sel   = st.session_state["monit.ids"]
dados_sel = st.session_state["monit.dados"]

st.divider()

st.markdown('<div class="section-title">Verificação consumo vs. outorgado</div>',
            unsafe_allow_html=True)

with st.expander("Configurar e executar verificação", expanded=False):
    # standalone: _perguntar_verificacao_consumo — 2 RadioButtons:
    #   "12 últimos meses" (checkboxes + Selecionar todos) | "Por período" (date range)
    hoje = date.today()

    modo_verif = st.radio(
        "Modo de verificação",
        ["12 últimos meses", "Por período"],
        horizontal=True,
        key="monit.modo_verif",
    )

    _meses_selecionados: list[dict] = []

    if modo_verif == "12 últimos meses":
        # Gera 12 meses: atual primeiro, depois os 11 anteriores
        _opcoes: list[dict] = []
        for i in range(12):
            m, a = hoje.month - i, hoje.year
            while m < 1:
                m += 12; a -= 1
            sufixo = " (Mês Atual)" if i == 0 else (" (Mês Anterior)" if i == 1 else "")
            _opcoes.append({"mes": m, "ano": a,
                            "label": f"{_MESES_BR[m]}/{a}{sufixo}"})
        _labels = [o["label"] for o in _opcoes]

        # Inicializa seleção padrão: mês atual + mês anterior
        if "monit._sel_meses" not in st.session_state:
            st.session_state["monit._sel_meses"] = _labels[:2]

        col_s, col_c = st.columns(2)
        with col_s:
            if st.button("Selecionar todos", key="monit._btn_todos",
                         use_container_width=True):
                st.session_state["monit._sel_meses"] = _labels
                st.rerun()
        with col_c:
            if st.button("Limpar seleção", key="monit._btn_limpar",
                         use_container_width=True):
                st.session_state["monit._sel_meses"] = []
                st.rerun()

        meses_sel_labels = st.multiselect(
            "Meses a verificar",
            options=_labels,
            key="monit._sel_meses",
            label_visibility="collapsed",
        )
        _meses_selecionados = [o for o in _opcoes if o["label"] in meses_sel_labels]

    else:  # Por período
        mes_ant   = hoje.replace(day=1) - timedelta(days=1)
        d_ini_def = date(mes_ant.year, mes_ant.month, 1)
        d_fim_def = mes_ant
        col_di, col_df = st.columns(2)
        with col_di:
            d_ini = st.date_input("De", value=d_ini_def, key="monit.d_ini", format="DD/MM/YYYY")
        with col_df:
            d_fim = st.date_input("Até", value=d_fim_def, key="monit.d_fim", format="DD/MM/YYYY")

        if d_ini > d_fim:
            st.warning("Data início deve ser anterior à data fim.")
        else:
            # standalone: expande o intervalo em itens mensais independentes
            cur = date(d_ini.year, d_ini.month, 1)
            while cur <= d_fim:
                ultimo_dia = calendar.monthrange(cur.year, cur.month)[1]
                ini_mes    = max(d_ini, date(cur.year, cur.month, 1))
                fim_mes    = min(d_fim, date(cur.year, cur.month, ultimo_dia))
                sufixo = (
                    f" ({ini_mes.strftime('%d/%m')} a {fim_mes.strftime('%d/%m')})"
                    if (ini_mes.day != 1 or fim_mes.day != ultimo_dia) else ""
                )
                _meses_selecionados.append({
                    "mes": cur.month, "ano": cur.year,
                    "label": f"{_MESES_BR[cur.month]}/{cur.year}{sufixo}",
                    "d_ini": ini_mes, "d_fim": fim_mes,
                })
                cur = (date(cur.year + 1, 1, 1) if cur.month == 12
                       else date(cur.year, cur.month + 1, 1))

    if st.button(
        "Verificar excedência", type="primary",
        disabled=not bool(_meses_selecionados),
    ):
        # standalone: VerificacaoOutorgadoThread._run_mensal / _run_por_periodo
        # Rodamos inline por mês; Streamlit gerencia concorrência no server.
        meses_resultado: list[dict] = []
        with st.spinner("Calculando consumo vs. outorgado…"):
            try:
                for item in _meses_selecionados:
                    mes, ano = item["mes"], item["ano"]
                    if "d_ini" in item:
                        consumo_rows = run_query(
                            SQL_CONSUMO_PERIODO, (item["d_ini"], item["d_fim"])
                        )
                    else:
                        consumo_rows = run_query(SQL_CONSUMO_MENSAL, (mes, ano))

                    out_rows = run_query(SQL_OUTORGADO_MENSAL, (mes, mes))
                    out_map  = {int(r[0]): float(r[1]) for r in out_rows if r[1]}

                    resultados:   list[tuple] = []
                    informativos: list[tuple] = []
                    for row in consumo_rows:
                        cod     = int(row[0])
                        consumo = float(row[6]) if row[6] else 0.0
                        out     = out_map.get(cod, 0.0)
                        pct     = round((consumo / out - 1.0) * 100.0, 1) if out > 0 else 0.0
                        is_al   = out > 0 and consumo > out
                        tupla   = (
                            cod, row[1] or "", row[2] or "N/A",
                            row[3] or "N/A", row[4] or "N/A", row[5] or "N/A",
                            consumo, out, pct, is_al,
                        )
                        (resultados if is_al else informativos).append(tupla)

                    resultados.sort(key=lambda t: t[8], reverse=True)
                    meses_resultado.append({
                        "nome_mes":    item["label"],
                        "mes":         mes,
                        "ano":         ano,
                        "resultados":  resultados,
                        "informativos": informativos,
                    })
                st.session_state["monit.verif"]                = {"meses": meses_resultado}
                st.session_state["monit._verif_collapsed"]     = False
                st.session_state["monit._last_interf_handled"] = None
                _resetar_detalhes_apos_verificacao()
            except Exception as exc:
                st.error(f"Erro na verificação: {exc}")

# Exibir resultado da verificação
verif = st.session_state.get("monit.verif")
if verif and verif.get("meses"):
    meses_res = verif["meses"]

    cods_alerta: set[int] = {t[0] for m in meses_res for t in m["resultados"]}
    if cods_alerta:
        st.warning(f"{len(cods_alerta)} interferência(s) com consumo acima do outorgado.")
    else:
        st.success("Nenhuma interferência com consumo acima do outorgado.")

    colunas_tab = [
        "INT_CD","CNARH","Empreendimento","Usuário","Operador",
        "Medidor(es)","Consumo (m³)","Outorgado (m³)","% Acrescido",
    ]

    def _highlight(row):
        bg = "background-color:#f8d7da;" if row["_alerta"] else ""
        styles = []
        for col in colunas_tab:
            cel = bg
            if col == "% Acrescido" and str(row[col]).startswith("+"):
                cel += "color:#E52207;font-weight:bold;"
            styles.append(cel)
        styles.append("")
        return styles

    _verif_collapsed = st.session_state.get("monit._verif_collapsed", False)
    _idx_mes_recente = max(
        range(len(meses_res)),
        key=lambda i: (meses_res[i].get("ano", 0), meses_res[i].get("mes", 0)),
    )
    for _idx_mes, mes_dict in enumerate(meses_res):
        n_al = len(mes_dict["resultados"])
        with st.expander(
            f"{mes_dict['nome_mes']} — {n_al} alerta(s)",
            expanded=(_idx_mes == _idx_mes_recente) and not _verif_collapsed,
        ):
            _rows = mes_dict["resultados"] + mes_dict["informativos"]
            if not _rows:
                st.info("Sem dados de consumo para este período.")
            else:
                df_al = pd.DataFrame(_rows, columns=[
                    "INT_CD","CNARH","Empreendimento","Usuário","Operador",
                    "Medidor(es)","Consumo (m³)","Outorgado (m³)","% Acrescido","_alerta",
                ])
                df_al = df_al.sort_values("% Acrescido", ascending=False)
                df_fmt = df_al.copy()
                df_fmt["Consumo (m³)"]   = df_fmt["Consumo (m³)"].apply(fmt_br)
                df_fmt["Outorgado (m³)"] = df_fmt["Outorgado (m³)"].apply(fmt_br)
                df_fmt["% Acrescido"]    = df_fmt["% Acrescido"].apply(
                    lambda p: f"+{p:.1f}%".replace(".", ",") if p > 0
                    else f"{p:.1f}%".replace(".", ",")
                )
                st.caption("Clique em uma linha para abrir o monitoramento da interferência.")
                _mes_key = (
                    mes_dict["nome_mes"]
                    .replace("/","_").replace(" ","_")
                    .replace("(","").replace(")","")
                )
                evt = st.dataframe(
                    df_fmt.style.apply(_highlight, axis=1),
                    use_container_width=True,
                    hide_index=True,
                    column_config={c: st.column_config.TextColumn(c) for c in colunas_tab},
                    column_order=colunas_tab,
                    on_select="rerun",
                    selection_mode="single-row",
                    key=f"sel_alerta_{_mes_key}",
                )
                # standalone: clicar numa linha → abrir JanelaMonitoramentoDetalhes
                # Guarda de deduplicação: o Streamlit renderiza o conteúdo de
                # expanders mesmo quando minimizados, então evt.selection.rows
                # persiste em todos os reruns enquanto a linha estiver selecionada.
                # Sem o dedup, o handler chamaria st.rerun() infinitamente e o
                # script nunca chegaria à seção Detalhes.
                if evt.selection.rows:
                    _row_idx    = evt.selection.rows[0]
                    _cod_interf = str(int(df_al.iloc[_row_idx]["INT_CD"]))
                    _already    = st.session_state.get("monit._last_interf_handled")
                    if _cod_interf != _already:
                        _med_rows = run_query(_SQL_MED_BY_INTERF, (_cod_interf,))
                        if _med_rows:
                            st.session_state["monit._last_interf_handled"] = _cod_interf
                            st.session_state["monit.mes_sel"]    = mes_dict["mes"]
                            st.session_state["monit.ano_sel"]    = mes_dict["ano"]
                            st.session_state["monit.resultados"] = _med_rows
                            st.session_state["monit.ids"]        = [r[0] for r in _med_rows]
                            st.session_state["monit.dados"]      = [
                                {"id": r[0], "rotulo": r[1], "vazao": r[2],
                                 "usuario": r[3], "operador": r[4],
                                 "cnarh": r[5], "cod_interf": r[6]}
                                for r in _med_rows
                            ]
                            st.session_state["monit._sel_opts"] = [
                                f"{r[1]} | {r[5]} | {r[3]}" for r in _med_rows
                            ]
                            st.session_state["monit._sel_ver"] = (
                                st.session_state.get("monit._sel_ver", 0) + 1
                            )
                            st.session_state["monit._verif_collapsed"] = True
                            _resetar_detalhes_apos_verificacao()
                            st.rerun()
                        else:
                            st.warning("Nenhum medidor ativo encontrado para esta interferência.")

    # Export Excel — components/export.py → criar_workbook_alerta
    # standalone: exportar_alerta_excel_meses → _criar_workbook_alerta
    xlsx_buf = _xlsx_bytes(criar_workbook_alerta(meses_res))
    st.download_button(
        "Exportar Excel",
        data=xlsx_buf,
        file_name=_nome_arquivo_alerta_consumo(meses_res),
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
elif verif:
    st.info("Nenhum dado de consumo encontrado para o período selecionado.")

st.divider()

# ---------------------------------------------------------------------------
# Seção 4 — Detalhes do medidor selecionado
# standalone: JanelaMonitoramentoDetalhes + JanelaGraficosMedidor
# ---------------------------------------------------------------------------
if not ids_sel:
    if resultados:
        st.info("Selecione pelo menos um medidor para visualizar os detalhes.")
    st.stop()

_ids_sig_atual = tuple(sorted(int(x) for x in ids_sel))
if st.session_state.get("monit._det_ids_sig") != _ids_sig_atual:
    st.session_state["monit._det_ids_sig"] = _ids_sig_atual
    _resetar_detalhes_apos_verificacao()
    st.rerun()

st.markdown('<div class="section-title">Detalhes</div>', unsafe_allow_html=True)

mes_sel = st.session_state["monit.mes_sel"]
ano_sel = st.session_state["monit.ano_sel"]
_det_refresh_ver = st.session_state.get("monit._det_refresh_ver", 0)

# Abas de detalhes controladas pelo Streamlit.
# standalone: JanelaGraficosMedidor (Consumo Mensal + Consumo Diário) +
#             JanelaMonitoramentoDetalhes (Calendário e Leituras 15 min — inline)
def _on_aba_det_change() -> None:
    nova = st.session_state.get("monit.aba_det", "Consumo Mensal")
    anterior = st.session_state.get("monit.aba_det_prev", "Consumo Mensal")
    if nova != anterior:
        _limpar_detalhes_ao_trocar_aba()
        st.session_state["monit.aba_det_prev"] = nova


st.session_state.pop("monit._force_aba_mensal", None)
st.markdown(
    """
    <style>
    div[role="radiogroup"][aria-label="Detalhes"] {
        display:flex;
        gap:0;
        align-items:flex-end;
        border-bottom:1px solid var(--ana-border);
        margin:.2rem 0 .9rem 0;
    }
    div[role="radiogroup"][aria-label="Detalhes"] label {
        border:1px solid var(--ana-border);
        border-bottom:0;
        border-radius:8px 8px 0 0;
        background:#f8f9fa;
        padding:.45rem .9rem;
        margin:0 .15rem 0 0;
        min-height:38px;
    }
    div[role="radiogroup"][aria-label="Detalhes"] label:has(input:checked) {
        background:#fff;
        color:#1351B4;
        font-weight:700;
        transform:translateY(1px);
    }
    div[role="radiogroup"][aria-label="Detalhes"] input[type="radio"] {
        display:none;
    }
    div[role="radiogroup"][aria-label="Detalhes"] label > div:first-child {
        display:none;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
_aba_det = st.radio(
    "Detalhes",
    ["Consumo Mensal", "Consumo Diário", "Mapa"],
    horizontal=True,
    key="monit.aba_det",
    label_visibility="collapsed",
    on_change=_on_aba_det_change,
)

# --- Funções de dados -------------------------------------------------------
@st.cache_data(ttl=60, show_spinner=False)
def _dados_mensais(ids: tuple, mes: int, ano: int) -> list[dict]:  # noqa: E302
    dias = calendar.monthrange(ano, mes)[1]
    rows = run_query(
        _SQL_DIARIO,
        (list(ids), date(ano, mes, 1), date(ano, mes, dias)),
    )
    return [
        {"data": r[0], "consumo": float(r[1]) if r[1] else 0.0,
         "vn": float(r[2]) if r[2] else 0.0}
        for r in rows
    ]


@st.cache_data(ttl=60, show_spinner=False)
def _dados_anuais(ids: tuple, ano: int) -> pd.DataFrame:
    rows = run_query(_SQL_MENSAL_GRAF, (list(ids), ano))
    if not rows:
        return pd.DataFrame(columns=["mes", "consumo", "intervencao_id"])
    return pd.DataFrame(rows, columns=["mes", "consumo", "intervencao_id"])


@st.cache_data(ttl=30, show_spinner=False)
def _leituras_15min(id_med: int, data: date) -> pd.DataFrame:
    rows = run_query(_SQL_15MIN_ID, (id_med, data.strftime("%Y-%m-%d")))
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["id", "data", "vazao", "consumo", "duracao"])
    df["hora"]    = pd.to_datetime(df["data"]).dt.strftime("%H:%M")
    df["vazao"]   = df["vazao"].apply(lambda v: float(v) if v is not None else None)
    df["consumo"] = df["consumo"].apply(lambda v: float(v) if v is not None else None)
    df["duracao"] = df["duracao"].apply(lambda v: float(v) if v is not None else None)
    return df


def _float_or_zero(v) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _validar_consumo_diario(consumo_diario, vazao_nominal) -> dict:
    consumo = _float_or_zero(consumo_diario)
    vn = _float_or_zero(vazao_nominal)
    if vn <= 0:
        return {
            "valor_exibicao": consumo,
            "valor_original": consumo,
            "valor_corrigido": consumo,
            "is_anomalia": False,
            "metodo_calculo": "original",
            "fator_erro": 1.0,
        }

    limite = vn * 86400.0 * FATOR_SEGURANCA_OUTLIER
    if consumo <= limite:
        return {
            "valor_exibicao": consumo,
            "valor_original": consumo,
            "valor_corrigido": consumo,
            "is_anomalia": False,
            "metodo_calculo": "original",
            "fator_erro": 1.0,
        }

    corrigido = vn * 86400.0
    return {
        "valor_exibicao": corrigido,
        "valor_original": consumo,
        "valor_corrigido": corrigido,
        "is_anomalia": True,
        "metodo_calculo": "vazao_nominal",
        "fator_erro": consumo / limite if limite > 0 else 0.0,
    }


def _processar_outliers_15min(df: pd.DataFrame, vazao_nominal: float) -> pd.DataFrame:
    """Replica a regra do desktop para delta corrigido e flag de outlier."""
    if df.empty:
        return df.copy()

    proc = df.sort_values("data").copy()
    vn = _float_or_zero(vazao_nominal)
    consumo_anterior = None
    correcao_acumulada = 0.0
    overflow_detectado = False
    ultimo_consumo_valido = 0.0
    registros: list[dict] = []

    for _, row in proc.iterrows():
        consumo = row.get("consumo")
        vazao = row.get("vazao")
        duracao = _float_or_zero(row.get("duracao")) or INTERVALO_PADRAO_15MIN
        limite_intervalo = (
            vn * duracao * FATOR_SEGURANCA_OUTLIER if vn > 0 else float("inf")
        )
        is_anomalia = False
        metodo = "original"
        delta_original = 0.0
        delta_corrigido = 0.0
        consumo_corrigido = _float_or_zero(consumo)
        vazao_usar = _float_or_zero(vazao) if _float_or_zero(vazao) > 0 else vn

        if consumo is not None and consumo_anterior is not None:
            try:
                consumo_atual_float = float(consumo) - correcao_acumulada
                consumo_ant_float = float(consumo_anterior) - correcao_acumulada
                delta = consumo_atual_float - consumo_ant_float
                delta_original = delta

                if delta < 0:
                    is_anomalia = True
                    overflow_detectado = True
                    salto = float(consumo) - float(consumo_anterior)
                    correcao_acumulada += salto
                    delta_corrigido = vazao_usar * duracao
                    consumo_corrigido = ultimo_consumo_valido + delta_corrigido
                    ultimo_consumo_valido = consumo_corrigido
                    metodo = "reinicializacao_contador"
                elif delta > limite_intervalo:
                    is_anomalia = True
                    overflow_detectado = True
                    incremento_esperado = vazao_usar * duracao
                    excesso = (float(consumo) - float(consumo_anterior)) - incremento_esperado
                    correcao_acumulada += excesso
                    delta_corrigido = incremento_esperado
                    consumo_corrigido = ultimo_consumo_valido + delta_corrigido
                    ultimo_consumo_valido = consumo_corrigido
                    metodo = "salto_absoluto"
                elif overflow_detectado:
                    is_anomalia = True
                    consumo_atual_corr = float(consumo) - correcao_acumulada
                    delta_corr = consumo_atual_corr - ultimo_consumo_valido
                    if 0 <= delta_corr <= limite_intervalo:
                        delta_corrigido = delta_corr
                    else:
                        delta_corrigido = vazao_usar * duracao
                    consumo_corrigido = ultimo_consumo_valido + delta_corrigido
                    ultimo_consumo_valido = consumo_corrigido
                    metodo = "pos_outlier"
                else:
                    delta_corrigido = delta
                    consumo_corrigido = consumo_atual_float
                    ultimo_consumo_valido = consumo_corrigido
            except (TypeError, ValueError):
                delta_corrigido = 0.0
                consumo_corrigido = _float_or_zero(consumo)
        else:
            delta_original = 0.0
            delta_corrigido = 0.0
            consumo_corrigido = _float_or_zero(consumo)
            if consumo_corrigido > 0:
                ultimo_consumo_valido = consumo_corrigido

        registros.append({
            **row.to_dict(),
            "delta_original": delta_original,
            "delta_corrigido": delta_corrigido,
            "consumo_corrigido": consumo_corrigido,
            "anomalia": is_anomalia,
            "metodo_outlier": metodo,
            "limite_intervalo": limite_intervalo,
        })
        consumo_anterior = consumo

    return pd.DataFrame(registros)


def _csv_backup_15min(df: pd.DataFrame) -> bytes:
    cols = [
        "id", "data", "vazao", "consumo", "duracao",
        "delta_original", "delta_corrigido", "consumo_corrigido",
        "anomalia", "metodo_outlier",
    ]
    cols = [c for c in cols if c in df.columns]
    return df[cols].to_csv(sep=";", index=False).encode("utf-8-sig")


@st.cache_data(ttl=60, show_spinner=False)
def _dados_diarios_por_id(ids: tuple, mes: int, ano: int) -> pd.DataFrame:
    """Consumo diário desagregado por intervencao_id — para sub-aba Por interferência."""
    dias = calendar.monthrange(ano, mes)[1]
    rows = run_query(
        _SQL_DIARIO_POR_ID,
        (list(ids), date(ano, mes, 1), date(ano, mes, dias)),
    )
    if not rows:
        return pd.DataFrame(columns=["data", "consumo", "intervencao_id"])
    return pd.DataFrame(rows, columns=["data", "consumo", "intervencao_id"])


@st.cache_data(ttl=300, show_spinner=False)
def _codigos_interferencia_individuais(cod_interfs: tuple) -> list[str]:
    codigos: list[str] = []
    for cod in cod_interfs:
        for parte in str(cod or "").replace(";", ",").split(","):
            valor = parte.strip()
            if (
                valor
                and valor not in ("", "TESTE", "NÃ£o informado", "Não informado", "â€”", "—")
                and valor not in codigos
            ):
                codigos.append(valor)
    return codigos


@st.cache_data(ttl=300, show_spinner=False)
def _vol_outorgado_anual(cod_interfs: tuple) -> list[float] | None:
    """Retorna 12 volumes outorgados mensais (jan-dez) somados por interferência.
    standalone: JanelaGraficosMedidor.get_volumes_outorgados
    """
    totais = [0.0] * 12
    encontrou = False
    for cod in _codigos_interferencia_individuais(cod_interfs):
        if not str(cod).isdigit():
            continue
        if not cod or str(cod).strip() in ("", "TESTE", "Não informado"):
            continue
        rows = run_query(_SQL_VOL_OUT_ANUAL, (str(cod),))
        if rows:
            encontrou = True
            for i, v in enumerate(rows[0]):
                if v is not None:
                    totais[i] += float(v)
    return totais if encontrou else None


@st.cache_data(ttl=300, show_spinner=False)
def _mapa_medidores(ids: tuple) -> str:
    """Retorna GeoJSON string dos medidores selecionados.
    standalone: MapaLeaflet.exibir_medidores + janela_graficos_medidor._carregar_mapa_aba
    """
    rows = run_query(_SQL_MAPA_MEDIDORES, (list(ids),))
    features = []
    for r in rows:
        try:
            lat = float(r[6]) if r[6] is not None else None
            lon = float(r[7]) if r[7] is not None else None
            if lat is None or lon is None:
                continue
            if not (-35.0 <= lat <= 5.5) or not (-75.0 <= lon <= -28.0):
                continue
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "rotulo":           str(r[5])  if r[5]  is not None else "",
                    "usuario":          str(r[1])  if r[1]  is not None else "",
                    "operador":         str(r[2])  if r[2]  is not None else "",
                    "cnarh":            str(r[4])  if r[4]  is not None else "",
                    "interferencia":    str(r[3])  if r[3]  is not None else "",
                    "vazao_nominal":    str(r[8])  if r[8]  is not None else "",
                    "potencia":         str(r[9])  if r[9]  is not None else "",
                    "tipo_medidor":     str(r[10]) if r[10] is not None else "",
                    "modo_transmissao": str(r[11]) if r[11] is not None else "",
                    "codigo_uc":        str(r[12]) if r[12] is not None else "",
                },
            })
        except Exception:
            continue
    return json.dumps({"type": "FeatureCollection", "features": features})


@st.cache_data(ttl=300, show_spinner=False)
def _mapa_obrigatorias() -> str:
    """Retorna GeoJSON string das captações obrigatórias.
    standalone: MapaLeaflet.exibir_obrigatorias + janela_graficos_medidor._buscar_obrigatorias_geojson
    """
    rows = run_query(_SQL_MAPA_OBRIGATORIAS, ())
    features = []
    for r in rows:
        try:
            lat = float(r[0]) if r[0] is not None else None
            lon = float(r[1]) if r[1] is not None else None
            if lat is None or lon is None:
                continue
            if not (-35.0 <= lat <= 5.5) or not (-75.0 <= lon <= -28.0):
                continue
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "cadastrado":        str(r[2])  if r[2]  is not None else "não",
                    "cnarh":             str(r[3])  if r[3]  is not None else "",
                    "interferencia":     str(r[4])  if r[4]  is not None else "",
                    "nome":              str(r[5])  if r[5]  is not None else "",
                    "empreendimento":    str(r[6])  if r[6]  is not None else "",
                    "resolucao":         str(r[7])  if r[7]  is not None else "",
                    "finalidade":        str(r[8])  if r[8]  is not None else "",
                    "motivo":            str(r[9])  if r[9]  is not None else "",
                    "prazo_inicio":      str(r[10]) if r[10] is not None else "",
                    "fim_obrigatoriedade": str(r[11]) if r[11] is not None else "",
                    "vazao_media":       str(r[12]) if r[12] is not None else "",
                    "vazao_maxima":      str(r[13]) if r[13] is not None else "",
                },
            })
        except Exception:
            continue
    return json.dumps({"type": "FeatureCollection", "features": features})



def _obter_token_car(usuario: str, senha: str) -> tuple[str | None, str | None]:
    # standalone ref: janela_graficos_medidor.py linhas 2618-2653
    import requests
    try:
        resp = requests.post(
            "https://portal1.snirh.gov.br/ana/sharing/rest/generateToken",
            data={"username": usuario, "password": senha, "client": "referer",
                  "referer": "https://portal1.snirh.gov.br/server",
                  "expiration": 120, "f": "json"},
            verify=True, timeout=30,
        )
        res = resp.json()
        if "token" in res:
            return res["token"], None
        return None, res.get("error", {}).get("message", "Usuário ou senha incorretos.")
    except requests.exceptions.SSLError:
        return None, "Erro de certificado SSL. Contate a TI."
    except requests.exceptions.ConnectionError:
        return None, "Sem conexão com o Portal ANA."
    except Exception as exc:
        return None, str(exc)


def _sanitize_html_scripts(html: str) -> str:
    """Converte caracteres não-ASCII dentro de blocos <script> para Unicode escapes JS.
    Necessário porque st.components.v1.html() usa srcdoc sem charset declaration;
    o Chrome interpreta srcdoc como Latin-1 por padrão, corrompendo multibyte chars
    e causando SyntaxError no parser JS.
    Caracteres não-ASCII em HTML fora de <script> são preservados (UTF-8 é seguro lá).
    """
    import re as _re

    def _escape_script(m: "re.Match") -> str:
        tag_open  = m.group(1)   # <script ...>
        body      = m.group(2)   # conteúdo JS
        tag_close = m.group(3)   # </script>
        out = []
        for ch in body:
            cp = ord(ch)
            if cp > 127:
                if cp > 0xFFFF:
                    # Surrogate pair para emojis (plano suplementar)
                    cp -= 0x10000
                    hi = 0xD800 + (cp >> 10)
                    lo = 0xDC00 + (cp & 0x3FF)
                    out.append('\\u' + format(hi,'04X') + '\\u' + format(lo,'04X'))
                else:
                    out.append('\\u' + format(cp,'04X'))
            else:
                out.append(ch)
        return tag_open + ''.join(out) + tag_close

    return _re.sub(
        r'(<script(?:[^>]*)>)(.*?)(</script>)',
        _escape_script,
        html,
        flags=_re.DOTALL,
    )

def _build_mapa_html(med_geojson: str, obrig_geojson: str, car_token: str = "") -> str:
    """Gera HTML autossuficiente com Leaflet + dados GeoJSON embutidos.
    standalone: mapa_leaflet.py MapaLeaflet._build_html() sem QWebChannel.
    Dados injetados via <script type=application/json> — evita problemas de escape.
    Leaflet embutido inline (local assets) — evita bloqueio CDN em iframe Streamlit.
    """
    _med   = med_geojson.replace("</", "<\\/")
    _obrig = obrig_geojson.replace("</", "<\\/")
    _car_tk = (car_token or "").replace("\\", "\\\\").replace('"', '\\"')

    # Leaflet via CDN — NUNCA injetar inline no srcdoc do Streamlit.
    # Motivo: st.components.v1.html() serializa o HTML via atributo srcdoc.
    # O browser trata srcdoc como Latin-1 antes de ler o <meta charset>,
    # corrompendo bytes multibyte no conteúdo inline do leaflet.js.
    # Versões não-minificadas contêm "</script>" internamente, encerrando
    # o bloco <script> prematuramente. No standalone (QWebEngineView), o
    # leaflet é carregado via file:// — sem esses problemas.
    # Mirror alternativo (VPN ANA pode bloquear unpkg.com):
    #   cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css
    #   cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js
    _css_tag = ('<link rel="stylesheet" '
                'href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" '
                'crossorigin=""/>')
    _js_tag  = ('<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" '
                'crossorigin=""></script>')

    _raw_html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{_css_tag}
{_js_tag}
<style>
  html,body{{margin:0;padding:0;height:100%;width:100%;overflow:hidden;}}
  #map{{margin:0;padding:0;position:absolute;top:0;left:0;right:0;bottom:0;font-family:'Segoe UI',sans-serif;box-sizing:border-box;border:1px solid #4f6f7a;}}
  .popup-title{{font-weight:bold;color:#175cc3;font-size:13px;margin-bottom:6px;border-bottom:2px solid #175cc3;padding-bottom:4px;}}
  .popup-tbl{{border-collapse:collapse;width:100%;font-size:11.5px;}}
  .popup-tbl td{{padding:3px 6px;border-bottom:1px solid #f0f0f0;vertical-align:top;}}
  .popup-lbl{{font-weight:bold;color:#555;white-space:nowrap;padding-right:10px;}}
  #lgd-panel {{
    position:absolute; bottom:88px; left:8px; z-index:1100;
    width:260px; max-height:55vh; overflow-y:auto;
    background:#fff; border-radius:6px;
    box-shadow:0 3px 12px rgba(0,0,0,.25);
    display:none; font-family:'Segoe UI',sans-serif; font-size:11.5px;
  }}
  #lgd-panel.open {{ display:block; }}
  .lgd-header {{
    background:#175cc3; color:#fff; padding:7px 10px;
    font-weight:bold; font-size:12px; border-radius:6px 6px 0 0;
    display:flex; justify-content:space-between; align-items:center;
    position:sticky; top:0; z-index:1;
  }}
  .lgd-close {{ cursor:pointer; font-size:16px; line-height:1; opacity:.8; background:none; border:none; color:#fff; padding:0 2px; }}
  .lgd-close:hover {{ opacity:1; }}
  .lgd-section {{ border-bottom:1px solid #eee; overflow:hidden; }}
  .lgd-section-hd {{
    display:flex; align-items:center; justify-content:space-between;
    padding:6px 10px; cursor:pointer; font-weight:bold; font-size:11px;
    color:#fff; user-select:none;
  }}
  .lgd-section-hd .lgd-arrow {{ font-size:10px; transition:transform .2s; }}
  .lgd-section-hd.collapsed .lgd-arrow {{ transform:rotate(-90deg); }}
  .lgd-section-body {{ padding:4px 10px 6px; background:#fafafa; }}
  .lgd-section-body.hidden {{ display:none; }}
  .lgd-item {{ display:flex; align-items:center; gap:7px; padding:2px 0; font-size:11px; color:#333; }}
  .lgd-sym {{ width:20px; height:14px; flex-shrink:0; border-radius:2px; border:1px solid rgba(0,0,0,.15); }}
  .lgd-loading {{ padding:8px 10px; color:#888; font-style:italic; font-size:11px; }}
  .lgd-error {{ padding:8px 10px; color:#c0392b; font-size:11px; }}
  #coords-display {{
    position:absolute; bottom:7px; left:90px; z-index:1000;
    background:rgba(70,70,70,.80); color:#f0f0f0;
    font-family:'Courier New',monospace; font-size:11px;
    padding:3px 8px; border-radius:4px; white-space:nowrap;
    pointer-events:none; line-height:1.5;
  }}
  .medir-tooltip {{
    background:rgba(23,92,195,.9); border:none; border-radius:4px;
    color:#fff; font-size:11px; padding:3px 7px; white-space:nowrap;
    box-shadow:0 1px 4px rgba(0,0,0,.4);
  }}
  .medir-tooltip::before {{ display:none; }}
  /* Tabela de Atributos */
  #tabela-panel {{
    position:absolute; bottom:0; left:0; right:0; z-index:1200;
    background:#fff; border-top:2px solid #175cc3;
    max-height:38%; overflow-y:auto; display:none;
    font-family:'Segoe UI',sans-serif; font-size:11.5px;
  }}
  #tabela-panel.open {{ display:block; }}
  #tabela-hd {{
    background:#175cc3; color:#fff; padding:6px 10px;
    display:flex; justify-content:space-between; align-items:center;
    position:sticky; top:0; z-index:1; font-weight:bold; font-size:12px;
  }}
  #tabela-hd button {{ background:none; border:none; color:#fff; cursor:pointer; font-size:18px; line-height:1; padding:0; }}
  #tabela-inner table {{ width:100%; border-collapse:collapse; }}
  #tabela-inner th {{ background:#f0f5ff; padding:4px 6px; text-align:left; border-bottom:2px solid #ddd; font-size:10.5px; white-space:nowrap; }}
  #tabela-inner td {{ padding:3px 6px; border-bottom:1px solid #f0f0f0; white-space:nowrap; }}
  #tabela-inner tr:hover {{ background:#f8fbff; }}
  #tabela-tools {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
  #tabela-camada, #tabela-busca {{ height:24px; border:1px solid #cfd8e8; border-radius:4px; font-size:11.5px; padding:2px 6px; color:#222; background:#fff; }}
  #tabela-busca {{ min-width:200px; }}
  #tabela-total {{ font-weight:normal; font-size:11px; opacity:.9; }}
  #tabela-inner th {{ cursor:pointer; }}
  #tabela-inner th .arr {{ font-size:9px; }}
  #tabela-inner tbody tr {{ cursor:pointer; }}
  #tabela-inner tbody tr.sel {{ background:#cce0ff !important; }}
  /* Busca de Outorga */
  #busca-panel {{
    position:absolute; bottom:50px; left:50px; z-index:1200;
    background:#fff; border-radius:6px; padding:12px 14px;
    box-shadow:0 3px 12px rgba(0,0,0,.28); width:320px; display:none;
    font-family:'Segoe UI',sans-serif; font-size:12px;
  }}
  #busca-panel.open {{ display:block; }}
  #busca-panel .bp-hd {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:8px; border-bottom:1px solid #ddd; padding-bottom:6px; }}
  #busca-panel .bp-titulo {{ font-weight:bold; color:#175cc3; font-size:13px; }}
  #busca-panel .bp-fechar {{ background:none; border:none; cursor:pointer; font-size:18px; color:#888; line-height:1; padding:0; }}
  #busca-panel .bp-sub {{ font-size:11px; color:#555; margin-bottom:8px; }}
  #busca-panel label {{ display:block; font-size:11px; color:#333; margin-top:6px; margin-bottom:2px; }}
  .busca-field {{ width:100%; box-sizing:border-box; height:32px; padding:4px 8px; border:1px solid #ccc; border-radius:4px; font-size:12px; }}
  .busca-field:focus {{ outline:none; border-color:#175cc3; }}
  #busca-status {{ color:#c0392b; font-size:11px; min-height:14px; margin-top:6px; }}
  #busca-status.ok {{ color:#168821; }}
</style>
</head>
<body oncontextmenu="return false;">
<div id="map"></div>
<div id="info"></div>
<div id="coords-display">&ndash;</div>
<div id="lgd-panel">
  <div class="lgd-header">
    <span>&#128506; Legenda</span>
    <button class="lgd-close" onclick="_toggleLegenda()" title="Fechar">&#10005;</button>
  </div>
  <div id="lgd-body"><div class="lgd-loading">Ative uma camada para ver a legenda.</div></div>
</div>
<div id="tabela-panel">
  <div id="tabela-hd">
    <div id="tabela-tools">
      <span style="font-weight:bold;">Camada:</span>
      <select id="tabela-camada">
        <option value="medidores">Medidores</option>
        <option value="captacoes">Captações Obrigatórias</option>
      </select>
      <input id="tabela-busca" type="text" placeholder="Filtrar em qualquer campo..." />
      <span id="tabela-total">0 registros</span>
    </div>
    <button id="tabela-fechar" title="Fechar">&#10005;</button>
  </div>
  <div id="tabela-inner"></div>
</div>
<div id="busca-panel">
  <div class="bp-hd">
    <span class="bp-titulo">&#128269; Busca de Outorgas</span>
    <button class="bp-fechar" onclick="document.getElementById('busca-panel').classList.remove('open')" title="Fechar">&#10005;</button>
  </div>
  <div class="bp-sub">Filtre sua outorga utilizando um dos critérios abaixo</div>
  <label>Número CNARH é</label>
  <input class="busca-field" id="busca-cnarh" type="text" placeholder="Ex: 310005248163" onkeydown="if(event.key==='Enter')_aplicarBusca()">
  <label>Interferência no CNARH (ID) é</label>
  <input class="busca-field" id="busca-interf" type="text" placeholder="Ex: 810390" onkeydown="if(event.key==='Enter')_aplicarBusca()">
  <label>Interferência no REGLA (ID) é</label>
  <input class="busca-field" id="busca-regla" type="text" placeholder="Ex: 12157" onkeydown="if(event.key==='Enter')_aplicarBusca()">
  <label>Empreendimento contém</label>
  <input class="busca-field" id="busca-empr" type="text" placeholder="Ex: FAZENDA RIO PRETO" onkeydown="if(event.key==='Enter')_aplicarBusca()">
  <label>Responsável pela outorga (usuário) contém</label>
  <input class="busca-field" id="busca-resp" type="text" placeholder="Ex: JEFERSON RICARDO APPEL" onkeydown="if(event.key==='Enter')_aplicarBusca()">
  <div id="busca-status"></div>
  <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:10px;">
    <button onclick="_redefinirBusca()" style="background:#fff;color:#555;border:1px solid #ccc;border-radius:4px;font-size:12px;padding:5px 14px;cursor:pointer;">Redefinir</button>
    <button id="btn-aplicar-busca" onclick="_aplicarBusca()" style="background:#175cc3;color:#fff;border:none;border-radius:4px;font-size:12px;font-weight:bold;padding:5px 16px;cursor:pointer;">Aplicar</button>
  </div>
</div>
<!-- Modal CAR Login -->
<div id="car-modal" style="display:none;position:absolute;inset:0;background:rgba(0,0,0,.52);z-index:2000;align-items:center;justify-content:center;">
  <div style="background:#fff;border-radius:8px;padding:22px 24px;width:390px;max-width:92%;box-shadow:0 4px 24px rgba(0,0,0,.38);font-family:'Segoe UI',sans-serif;">
    <div style="background:#d9534f;color:#fff;padding:11px;font-weight:bold;text-align:center;border-radius:6px;margin-bottom:14px;font-size:13px;">&#128274; ACESSO RESTRITO — Dados CAR Protegidos</div>
    <p style="font-size:12px;color:#555;margin:0 0 10px;">Utilize suas credenciais institucionais (mesmo login da Rede ANA)</p>
    <div id="car-erro" style="display:none;background:#fdf2f2;border:1px solid #f5c6cb;color:#d9534f;padding:7px 10px;border-radius:4px;font-size:12px;margin-bottom:10px;font-weight:bold;"></div>
    <label style="font-size:12px;font-weight:bold;color:#495057;display:block;margin-bottom:3px;">Usuário:</label>
    <input id="car-usuario" type="text" placeholder="nome.sobrenome" style="width:100%;box-sizing:border-box;height:34px;border:1px solid #ccc;border-radius:4px;padding:4px 8px;font-size:12px;margin-bottom:10px;" onkeydown="if(event.key==='Enter')document.getElementById('car-senha').focus()">
    <label style="font-size:12px;font-weight:bold;color:#495057;display:block;margin-bottom:3px;">Senha:</label>
    <div style="display:flex;gap:6px;margin-bottom:6px;">
      <input id="car-senha" type="password" placeholder="Digite a senha" style="flex:1;height:34px;border:1px solid #ccc;border-radius:4px;padding:4px 8px;font-size:12px;" onkeydown="if(event.key==='Enter')_autenticarCAR()">
      <button id="car-olho" onclick="_carToggleSenha()" style="width:34px;height:34px;border:1px solid #ccc;border-radius:4px;background:#f8f9fa;cursor:pointer;font-size:16px;">&#128274;</button>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:12px;">
      <button onclick="_fecharCarModal()" style="background:transparent;color:#6c757d;border:1px solid #6c757d;border-radius:6px;padding:8px 18px;font-size:13px;font-weight:bold;cursor:pointer;">Cancelar</button>
      <button id="car-btn-auth" onclick="_autenticarCAR()" style="background:#5cb85c;color:white;border:none;border-radius:6px;padding:8px 18px;font-size:13px;font-weight:bold;cursor:pointer;">Autenticar</button>
    </div>
  </div>
</div>
<script type="application/json" id="med-data">{_med}</script>
<script type="application/json" id="obrig-data">{_obrig}</script>
<script>
if (!Object.hasOwn) {{
  Object.hasOwn = function(o,p){{ return Object.prototype.hasOwnProperty.call(o,p); }};
}}

window._carTokenPreloaded = "{_car_tk}";
var medidorMarkers = [];
var captureMarker  = null;

// map é global — inicializado de forma assíncrona em _doInit()
// NUNCA referenciar `map` fora de _doInit() ou de funções chamadas após sua criação
var map = null;

// ── Camadas base declaradas aqui, adicionadas ao map DENTRO de _doInit() ─────
// Standalone: L.map() é síncrono em QWebEngineView; no Streamlit o iframe de
// uma aba inativa tem offsetWidth/Height = 0, então _doInit() precisa ser adiado.
var osmLayer = L.tileLayer(
  'https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',
  {{attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    maxZoom:19, subdomains:'abc'}}
);
var esriLayer = L.tileLayer(
  'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{{z}}/{{y}}/{{x}}',
  {{attribution:'Tiles &copy; Esri &mdash; Source: Esri, USGS, NOAA', maxZoom:19}}
);
var googleLayer = L.tileLayer(
  'https://mt{{s}}.google.com/vt/lyrs=y&x={{x}}&y={{y}}&z={{z}}',
  {{attribution:'&copy; Google', maxZoom:22, subdomains:'0123'}}
);

// ── Inicialização segura: aguarda o container ter dimensões reais ─────────────
// Causa do bug: st.tabs() mantém abas inativas com display:none ou tamanho zero.
// O iframe do componente é carregado junto com a página, mas o <div id="map">
// tem offsetWidth=0/offsetHeight=0 enquanto a aba está oculta. Chamar L.map()
// nesse estado resulta em mapa com tamanho interno 0×0 — o "quadrado cinza".
// Solução: ResizeObserver + polling periódico detectam quando a aba é ativada
// e o container ganha tamanho real; só então _doInit() é chamado.
(function() {{
    var _initialized = false;

    function _doInit() {{
        if (_initialized) return;
        _initialized = true;

        // 1. Criar instância do mapa
        map = L.map('map', {{center:[-14.2,-51.9], zoom:5}});

        // 2. Panes customizados — devem ser criados ANTES de adicionar camadas
        //    standalone: mapa_leaflet.py MapaLeaflet._setup_panes()
        map.createPane('anaPane');   map.getPane('anaPane').style.zIndex   = 350;
        map.createPane('obrigPane'); map.getPane('obrigPane').style.zIndex = 430;
        map.createPane('medPane');   map.getPane('medPane').style.zIndex   = 450;
        map.getPane('anaPane').style.pointerEvents = 'none';

        // 3. Camadas base e controles — SOMENTE após L.map() existir
        //    (antes estavam fora do _doInit, causando a race condition)
        esriLayer.addTo(map);
        L.control.layers(
          {{'ESRI World Imagery': esriLayer, 'OpenStreetMap': osmLayer, 'Google Satellite Hybrid': googleLayer}},
          {{}}, {{collapsed:true, position:'topleft'}}
        ).addTo(map);
        L.control.scale({{imperial:false}}).addTo(map);

        // 4. Forçar recálculo de tamanho — crítico após aba inativa do st.tabs()
        //    sem isso o Leaflet mantém tamanho 0×0 internamente
        setTimeout(function() {{ map.invalidateSize(true); }}, 100);

        // 5. Carregar dados GeoJSON e camadas ANA com delays escalonados
        //    standalone: mapa_leaflet.py L.2755-2760 (timers de inicialização)
        window._pendMed   = (document.getElementById('med-data')   || {{}}).textContent || '';
        window._pendObrig = (document.getElementById('obrig-data') || {{}}).textContent || '';
        setTimeout(function() {{ adicionarMarcadores(); }},  400);
        setTimeout(function() {{ adicionarCamadasANA(); }}, 700);
        if(window._carTokenPreloaded){{setTimeout(function(){{_carregarCamadaCAR(window._carTokenPreloaded);}},900);}}

        // 6. Listeners que requerem map instanciado
        map.on('mousemove', function(e) {{
            var lat=e.latlng.lat, lon=e.latlng.lng, el=document.getElementById('coords-display');
            if(!el) return;
            el.innerHTML='<span style="color:#aef">▶ DD</span>  '+lat.toFixed(6)+', '+lon.toFixed(6)
                        +'   <span style="color:#aef">DMS</span>  '+_ddToDms(lat,true)+' / '+_ddToDms(lon,false);
        }});
        map.on('mouseout', function() {{
            var el=document.getElementById('coords-display'); if(el) el.innerHTML='–';
        }});
        map.on('overlayadd overlayremove', function() {{
            if(window._lgdAberto) _atualizarLegenda();
        }});

        // 7. Listener de resize da janela — com guarda para map existir
        window.addEventListener('resize', function() {{
            if (map) map.invalidateSize();
        }});
    }}

    function initWhenReady() {{
        var mapDiv = document.getElementById('map');
        if (!mapDiv) return;

        // Caminho rápido: container já tem tamanho (aba ativa na carga inicial)
        if (mapDiv.offsetWidth > 0 && mapDiv.offsetHeight > 0) {{
            _doInit();
            return;
        }}

        // ResizeObserver: detecta quando st.tabs() ativa esta aba e o iframe ganha tamanho
        // Verifica contentRect para garantir que o tamanho é real (> 0)
        if (typeof ResizeObserver !== 'undefined') {{
            var ro = new ResizeObserver(function(entries) {{
                for (var i = 0; i < entries.length; i++) {{
                    var cr = entries[i].contentRect;
                    if (cr.width > 0 && cr.height > 0) {{
                        ro.disconnect();
                        clearInterval(pollTimer);
                        _doInit();
                        return;
                    }}
                }}
            }});
            ro.observe(mapDiv);
        }}

        // Polling periódico: fallback para navegadores ou situações onde
        // o ResizeObserver não detecta a transição CSS de display:none → visível
        var pollTimer = setInterval(function() {{
            var d = document.getElementById('map');
            if (d && d.offsetWidth > 0 && d.offsetHeight > 0) {{
                clearInterval(pollTimer);
                _doInit();
            }}
        }}, 250);

        // Timeout absoluto de segurança: garante inicialização mesmo que
        // ResizeObserver e polling falhem (ex.: iframes com sandbox restrito)
        setTimeout(function() {{
            clearInterval(pollTimer);
            if (!_initialized) _doInit();
        }}, 6000);
    }}

    initWhenReady();
}})();

(function() {{
    function _tileToBbox(x, y, z) {{
        var R = 6378137; var n = Math.pow(2, z);
        var tileSize = 2 * Math.PI * R / n;
        var W = x * tileSize - Math.PI * R; var E = (x + 1) * tileSize - Math.PI * R;
        var N = Math.PI * R - y * tileSize; var S = Math.PI * R - (y + 1) * tileSize;
        return [W, S, E, N];
    }}
    L.ArcGISLayer = L.TileLayer.extend({{
        options: {{ tileSize:256, opacity:0.75, layers:[0], format:'png32', transparent:true, token:null, url:'' }},
        initialize: function(arcgisUrl, options) {{
            this._arcgisUrl = arcgisUrl;
            L.TileLayer.prototype.initialize.call(this, '', options || {{}});
        }},
        getTileUrl: function(coords) {{
            var bbox = _tileToBbox(coords.x, coords.y, coords.z);
            var sz   = this.getTileSize().x;
            var lyr  = (this.options.layers || [0]).join(',');
            var url  = this._arcgisUrl + '/export'
                + '?bbox=' + bbox.join(',') + '&bboxSR=3857'
                + '&layers=show:' + lyr + '&size=' + sz + ',' + sz
                + '&imageSR=3857&format=' + (this.options.format || 'png32')
                + '&transparent=' + (this.options.transparent !== false ? 'true' : 'false')
                + '&f=image';
            if (this.options.token) url += '&token=' + encodeURIComponent(this.options.token);
            return url;
        }},
        getUrl: function() {{ return this._arcgisUrl; }}
    }});
    L.arcgisLayer = function(url, options) {{ return new L.ArcGISLayer(url, options); }};
}})();

// Camadas base e controles agora são adicionados dentro de _doInit() acima.
// Listeners de resize e os timers de adicionarMarcadores/adicionarCamadasANA
// também vivem dentro de _doInit() — não duplicar aqui.

function _ddToDms(deg, isLat) {{
    var abs=Math.abs(deg),d=Math.floor(abs),mf=(abs-d)*60,m=Math.floor(mf),s=((mf-m)*60).toFixed(1);
    var hem=isLat?(deg>=0?'N':'S'):(deg>=0?'E':'W');
    return d+'°'+(m<10?'0':'')+m+"'"+(s<10?'0':'')+s+'" '+hem;
}}
// map.on('mousemove') e map.on('mouseout') registrados dentro de _doInit() — não duplicar.

window._medindo=false;window._medindoArea=false;window._medirPontos=[];
window._medirLinhas=[];window._medirMarkers=[];window._medirTooltip=null;
window._medirDistTotal=0;window._medirPoligono=null;

function _fmtDist(m){{var v=m>=1000?(m/1000).toFixed(2)+' km':m.toFixed(2)+' m';return v.replace('.',',');}}
function _fmtArea(m2){{var ha=m2/10000;var v=ha>=1?ha.toFixed(2)+' ha':m2.toFixed(2)+' m²';return v.replace('.',',');}}
function _calcAreaM2(pts){{
    if(pts.length<3)return 0;
    var R=6378137,toRad=Math.PI/180,n=pts.length,area=0;
    for(var i=0;i<n;i++){{
        var j=(i+1)%n,la1=pts[i].lat*toRad,lo1=pts[i].lng*toRad,la2=pts[j].lat*toRad,lo2=pts[j].lng*toRad;
        area+=(lo2-lo1)*(2+Math.sin(la1)+Math.sin(la2));
    }}
    return Math.abs(area*R*R/2);
}}
function _limparMedicao(){{
    window._medirLinhas.forEach(function(l){{map.removeLayer(l);}});
    window._medirMarkers.forEach(function(mk){{map.removeLayer(mk);}});
    if(window._medirTooltip){{map.removeLayer(window._medirTooltip);window._medirTooltip=null;}}
    if(window._medirPoligono){{map.removeLayer(window._medirPoligono);window._medirPoligono=null;}}
    window._medirLinhas=[];window._medirMarkers=[];window._medirPontos=[];window._medirDistTotal=0;
}}
window._medirSubmenuAberto=false;
function _toggleMedirSubmenu(){{
    window._medirSubmenuAberto=!window._medirSubmenuAberto;
    var sub=document.getElementById('medir-submenu'),btn=document.getElementById('btn-medir');
    if(!sub)return;
    sub.style.display=window._medirSubmenuAberto?'flex':'none';
    if(btn)btn.style.background=window._medirSubmenuAberto?'#1248a0':'#175cc3';
    if(window._medirSubmenuAberto){{
        setTimeout(function(){{document.addEventListener('click',_fecharMedirSubmenu,{{once:true}});}},0);
    }}
}}
function _fecharMedirSubmenu(){{
    window._medirSubmenuAberto=false;
    var sub=document.getElementById('medir-submenu'),btn=document.getElementById('btn-medir');
    if(sub)sub.style.display='none';
    if(btn&&!window._medindo&&!window._medindoArea)btn.style.background='#175cc3';
}}
function _ativarDistancia(){{
    _fecharMedirSubmenu();if(window._medindoArea)_desativarArea();
    window._medindo=true;_limparMedicao();map.getContainer().style.cursor='crosshair';
    var btn=document.getElementById('btn-medir');
    if(btn){{btn.style.background='#27ae60';btn.title='Distância ativa — clique para pontos, duplo-clique para encerrar';}}
    map.on('click',_medirClick);map.on('dblclick',_medirFim);map.on('mousemove',_medirPreview);
}}
function _desativarDistancia(){{
    window._medindo=false;map.getContainer().style.cursor='';
    var btn=document.getElementById('btn-medir');if(btn){{btn.style.background='#175cc3';btn.title='Medir';}}
    map.off('click',_medirClick);map.off('dblclick',_medirFim);map.off('mousemove',_medirPreview);_limparMedicao();
}}
function _ativarArea(){{
    _fecharMedirSubmenu();if(window._medindo)_desativarDistancia();
    window._medindoArea=true;_limparMedicao();map.getContainer().style.cursor='crosshair';
    var btn=document.getElementById('btn-medir');
    if(btn){{btn.style.background='#8e44ad';btn.title='Área ativa — clique para vértices, duplo-clique para encerrar';}}
    map.on('click',_areaClick);map.on('dblclick',_areaFim);map.on('mousemove',_areaPreview);
}}
function _desativarArea(){{
    window._medindoArea=false;map.getContainer().style.cursor='';
    var btn=document.getElementById('btn-medir');if(btn){{btn.style.background='#175cc3';btn.title='Medir';}}
    map.off('click',_areaClick);map.off('dblclick',_areaFim);map.off('mousemove',_areaPreview);_limparMedicao();
}}
function _medirClick(e){{
    if(window._medirClickTimer){{clearTimeout(window._medirClickTimer);window._medirClickTimer=null;return;}}
    window._medirClickTimer=setTimeout(function(){{
        window._medirClickTimer=null;
        var pt=e.latlng,pts=window._medirPontos;
        if(pts.length>0){{
            var dist=pts[pts.length-1].distanceTo(pt);window._medirDistTotal+=dist;
            var linha=L.polyline([pts[pts.length-1],pt],{{color:'#175cc3',weight:2.5,dashArray:'6 4',opacity:.9}}).addTo(map);
            window._medirLinhas.push(linha);
        }}
        pts.push(pt);
        var ico=L.divIcon({{className:'',html:'<div style="width:8px;height:8px;background:#175cc3;border:2px solid #fff;border-radius:50%;box-shadow:0 1px 3px rgba(0,0,0,.5)"></div>',iconAnchor:[4,4]}});
        window._medirMarkers.push(L.marker(pt,{{icon:ico,interactive:false}}).addTo(map));
        if(pts.length>1){{
            var tipIco=L.divIcon({{className:'medir-tooltip',html:_fmtDist(window._medirDistTotal),iconAnchor:[-6,16]}});
            window._medirMarkers.push(L.marker(pt,{{icon:tipIco,interactive:false}}).addTo(map));
        }}
    }},220);
}}
function _medirFim(e){{
    if(window._medirClickTimer){{clearTimeout(window._medirClickTimer);window._medirClickTimer=null;}}
    if(window._medirPontos.length<2){{_desativarDistancia();return;}}
    var totalStr=_fmtDist(window._medirDistTotal),ultimo=window._medirPontos[window._medirPontos.length-1];
    L.marker(ultimo,{{icon:L.divIcon({{className:'medir-tooltip',html:'<b>Total: '+totalStr+'</b>',iconAnchor:[-6,16]}}),interactive:false}}).addTo(map);
    window._medindo=false;map.getContainer().style.cursor='';
    var btn=document.getElementById('btn-medir');if(btn){{btn.style.background='#175cc3';btn.title='Medir';}}
    map.off('click',_medirClick);map.off('dblclick',_medirFim);map.off('mousemove',_medirPreview);
    map.once('click',function(){{_limparMedicao();}});
}}
function _medirPreview(e){{
    if(window._medirPontos.length===0)return;
    var ultimo=window._medirPontos[window._medirPontos.length-1],dist=ultimo.distanceTo(e.latlng),total=window._medirDistTotal+dist;
    if(window._medirTooltip)map.removeLayer(window._medirTooltip);
    var ico=L.divIcon({{className:'medir-tooltip',html:_fmtDist(dist)+' <span style="color:#aef">| Total: '+_fmtDist(total)+'</span>',iconAnchor:[-6,16]}});
    window._medirTooltip=L.marker(e.latlng,{{icon:ico,interactive:false}}).addTo(map);
}}
function _areaClick(e){{
    if(window._areaClickTimer){{clearTimeout(window._areaClickTimer);window._areaClickTimer=null;return;}}
    window._areaClickTimer=setTimeout(function(){{
        window._areaClickTimer=null;var pt=e.latlng,pts=window._medirPontos;pts.push(pt);
        var ico=L.divIcon({{className:'',html:'<div style="width:8px;height:8px;background:#8e44ad;border:2px solid #fff;border-radius:50%;box-shadow:0 1px 3px rgba(0,0,0,.5)"></div>',iconAnchor:[4,4]}});
        window._medirMarkers.push(L.marker(pt,{{icon:ico,interactive:false}}).addTo(map));
        if(window._medirPoligono)map.removeLayer(window._medirPoligono);
        if(pts.length>=2){{window._medirPoligono=L.polygon(pts,{{color:'#8e44ad',weight:2,dashArray:'6 4',fillColor:'#8e44ad',fillOpacity:0.12}}).addTo(map);}}
    }},220);
}}
function _areaFim(e){{
    if(window._areaClickTimer){{clearTimeout(window._areaClickTimer);window._areaClickTimer=null;}}
    var pts=window._medirPontos;if(pts.length<3){{_desativarArea();return;}}
    var area=_calcAreaM2(pts),areaStr=_fmtArea(area);
    if(window._medirPoligono)map.removeLayer(window._medirPoligono);
    window._medirPoligono=L.polygon(pts,{{color:'#8e44ad',weight:2,fillColor:'#8e44ad',fillOpacity:0.18}}).addTo(map);
    var sumLat=0,sumLng=0;pts.forEach(function(p){{sumLat+=p.lat;sumLng+=p.lng;}});
    var centroide=L.latLng(sumLat/pts.length,sumLng/pts.length);
    var finalIco=L.divIcon({{className:'medir-tooltip',html:'<b>Área: '+areaStr+'</b>',iconAnchor:[-6,16]}});
    L.marker(centroide,{{icon:finalIco,interactive:false}}).addTo(map);
    if(window._medirTooltip){{map.removeLayer(window._medirTooltip);window._medirTooltip=null;}}
    window._medindoArea=false;map.getContainer().style.cursor='';
    var btn=document.getElementById('btn-medir');if(btn){{btn.style.background='#175cc3';btn.title='Medir';}}
    map.off('click',_areaClick);map.off('dblclick',_areaFim);map.off('mousemove',_areaPreview);
    map.once('click',function(){{_limparMedicao();}});
}}
function _areaPreview(e){{
    var pts=window._medirPontos;if(pts.length===0)return;
    if(window._medirPoligono)map.removeLayer(window._medirPoligono);
    var tmpPts=pts.concat([e.latlng]);
    window._medirPoligono=L.polygon(tmpPts,{{color:'#8e44ad',weight:2,dashArray:'6 4',fillColor:'#8e44ad',fillOpacity:0.10}}).addTo(map);
    if(pts.length>=2){{
        var area=_calcAreaM2(tmpPts);
        if(window._medirTooltip)map.removeLayer(window._medirTooltip);
        var ico=L.divIcon({{className:'medir-tooltip',html:'Área: '+_fmtArea(area),iconAnchor:[-6,16]}});
        window._medirTooltip=L.marker(e.latlng,{{icon:ico,interactive:false}}).addTo(map);
    }}
}}

function panTo(lat,lon,zoom){{map.setView([lat,lon],zoom||map.getZoom());}}
function limparMarcadores(){{
    if(window._medidoresGroup){{map.removeLayer(window._medidoresGroup);window._medidoresGroup=null;}}
    medidorMarkers=[];
    if(captureMarker){{map.removeLayer(captureMarker);captureMarker=null;}}
    document.getElementById('info').style.display='none';
    window._tabelaProps=[];
}}

function exibirMedidores(geojsonStr){{
    limparMarcadores();
    var dados;
    try{{dados=JSON.parse(geojsonStr);}}catch(e){{console.error('GeoJSON parse:',e);return;}}
    if(!dados.features||dados.features.length===0){{console.warn('[Mapa] Nenhum feature');return;}}
    var _grupos_med={{}};var bounds=[];window._tabelaProps=window._tabelaProps||[];
    dados.features.forEach(function(f){{
        var c=f.geometry.coordinates,p=f.properties,lat=c[1],lon=c[0];
        if(lat===null||lon===null||isNaN(lat)||isNaN(lon))return;
        bounds.push([lat,lon]);window._tabelaProps.push(Object.assign({{}},p,{{lat:lat,lon:lon}}));
        var ck=lat.toFixed(4)+','+lon.toFixed(4);
        if(!_grupos_med[ck])_grupos_med[ck]={{lat:lat,lon:lon,feats:[]}};
        _grupos_med[ck].feats.push(p);
    }});
    var _ni_med='<i style="color:#bbb">–</i>';
    var _fv_med=function(v){{return(v&&v!==''&&v!=='N/I')?v:_ni_med;}};
    Object.keys(_grupos_med).forEach(function(ck){{
        var g=_grupos_med[ck],lat=g.lat,lon=g.lon,feats=g.feats,n=feats.length;
        var icoMed=L.divIcon({{className:'',
            html:'<div style="width:14px;height:14px;background:#e74c3c;border:2.5px solid #87ceeb;border-radius:50%;box-shadow:0 1px 4px rgba(0,0,0,.4);"></div>',
            iconAnchor:[7,7],popupAnchor:[1,-9]}});
        var popupMed;
        if(n===1){{
            var p0=feats[0];
            popupMed='<div class="popup-title">📋 INFORMAÇÕES DA INTERVENÇÃO</div>'
                +'<table class="popup-tbl">'
                +'<tr><td class="popup-lbl">Rótulo</td><td>'+_fv_med(p0.rotulo)+'</td></tr>'
                +'<tr><td class="popup-lbl">Interferência CNARH</td><td>'+_fv_med(p0.interferencia)+'</td></tr>'
                +'<tr><td class="popup-lbl">CNARH</td><td>'+_fv_med(p0.cnarh)+'</td></tr>'
                +'<tr><td class="popup-lbl">Usuário</td><td>'+_fv_med(p0.usuario)+'</td></tr>'
                +'<tr><td class="popup-lbl">Operador</td><td>'+_fv_med(p0.operador)+'</td></tr>'
                +'<tr><td class="popup-lbl">Vazão Nominal</td><td>'+(p0.vazao_nominal?p0.vazao_nominal+' m³/s':_ni_med)+'</td></tr>'
                +'<tr><td class="popup-lbl">Potência</td><td>'+(p0.potencia?p0.potencia+' kW':_ni_med)+'</td></tr>'
                +'<tr><td class="popup-lbl">Tipo de Medidor</td><td>'+_fv_med(p0.tipo_medidor)+'</td></tr>'
                +'<tr><td class="popup-lbl">Modo Transmissão</td><td>'+_fv_med(p0.modo_transmissao)+'</td></tr>'
                +'<tr><td class="popup-lbl">Código UC</td><td>'+_fv_med(p0.codigo_uc)+'</td></tr>'
                +'<tr><td class="popup-lbl" style="color:#bbb;font-size:10px">Lat / Lon</td>'
                +'<td style="font-family:monospace;font-size:10px;color:#aaa">'+lat.toFixed(6)+' / '+lon.toFixed(6)+'</td></tr>'
                +'</table>';
        }}else{{
            popupMed='<div class="popup-title">📋 '+n+' MEDIDORES</div>'
                +'<div style="font-size:10px;color:#888;margin-bottom:4px;">'+lat.toFixed(6)+' / '+lon.toFixed(6)+'</div>';
            feats.forEach(function(p,i){{
                var hdrLabel=p.rotulo&&p.rotulo!==''?' — '+p.rotulo:'';
                if(i>0)popupMed+='<hr style="border:none;border-top:2px solid #175cc3;margin:6px 0 4px;">';
                popupMed+='<div style="background:#1a5276;color:#fff;padding:3px 8px;font-size:11px;font-weight:bold;border-radius:3px;margin-bottom:2px;">'
                    +'📡 Medidor '+(i+1)+hdrLabel+'</div>'
                    +'<table class="popup-tbl">'
                    +'<tr><td class="popup-lbl">Rótulo</td><td>'+_fv_med(p.rotulo)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Interferência</td><td>'+_fv_med(p.interferencia)+'</td></tr>'
                    +'<tr><td class="popup-lbl">CNARH</td><td>'+_fv_med(p.cnarh)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Usuário</td><td>'+_fv_med(p.usuario)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Operador</td><td>'+_fv_med(p.operador)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Vazão Nominal</td><td>'+(p.vazao_nominal?p.vazao_nominal+' m³/s':_ni_med)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Potência</td><td>'+(p.potencia?p.potencia+' kW':_ni_med)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Tipo Medidor</td><td>'+_fv_med(p.tipo_medidor)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Modo Transmissão</td><td>'+_fv_med(p.modo_transmissao)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Código UC</td><td>'+_fv_med(p.codigo_uc)+'</td></tr>'
                    +'</table>';
            }});
        }}
        var _rotsUniq=feats.map(function(p){{return p.rotulo||'';}})
            .filter(function(r,idx,arr){{return r!==''&&arr.indexOf(r)===idx;}});
        var mMed=L.marker([lat,lon],{{icon:icoMed,pane:'medPane'}}).bindPopup(popupMed,{{maxWidth:340,maxHeight:500}});
        if(_rotsUniq.length>0){{
            var _htmlRots=_rotsUniq.map(function(r){{return'<div>'+r+'</div>';}}).join('');
            var _icoLbl=L.divIcon({{className:'',
                html:'<div style="font-size:12px;font-family:Arial,sans-serif;font-weight:normal;color:#000;white-space:nowrap;line-height:1.4;'
                    +'text-shadow:-1px -1px 0 #87ceeb,1px -1px 0 #87ceeb,-1px 1px 0 #87ceeb,1px 1px 0 #87ceeb,'
                    +'0px -1px 0 #87ceeb,0px 1px 0 #87ceeb,-1px 0px 0 #87ceeb,1px 0px 0 #87ceeb;">'+_htmlRots+'</div>',
                iconAnchor:[-14,7],iconSize:null}});
            medidorMarkers.push(L.marker([lat,lon],{{icon:_icoLbl,pane:'medPane',interactive:false}}));
        }}
        medidorMarkers.push(mMed);
    }});
    window._medidoresGroup=L.layerGroup(medidorMarkers);
    window._medidoresGroup.addTo(map);
    _atualizarPainelCamadasCadastro();

    if(!window._ctrlBotoesAdicionados){{
        window._ctrlBotoesAdicionados=true;
        function _btnCSS(bg){{
            return'cursor:pointer;width:32px;height:32px;border:none;border-radius:50%;'
                 +'display:flex;align-items:center;justify-content:center;'
                 +'background:'+bg+';color:#fff;box-shadow:0 2px 6px rgba(0,0,0,.35);margin-bottom:4px;padding:0;';
        }}
        var BtnId=L.Control.extend({{
            options:{{position:'bottomleft'}},
            onAdd:function(){{
                var btn=L.DomUtil.create('button');
                btn.id='btn-identificar';btn.title='Identificar Atributos de Webservices';
                btn.style.cssText=_btnCSS('#175cc3');
                btn.innerHTML='<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round">'
                    +'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="8" r="1" fill="#fff" stroke="none"/><line x1="12" y1="11" x2="12" y2="17"/></svg>';
                btn.onmouseover=function(){{this.style.background='#e67e22';}};
                btn.onmouseout=function(){{this.style.background=window._modoId?'#e67e22':'#175cc3';}};
                L.DomEvent.disableClickPropagation(btn);
                L.DomEvent.on(btn,'click',function(){{_toggleModoId();}});
                return btn;
            }}
        }});
        var BtnMedir=L.Control.extend({{
            options:{{position:'bottomleft'}},
            onAdd:function(){{
                var wrap=L.DomUtil.create('div');
                wrap.style.cssText='display:flex;flex-direction:row;align-items:flex-end;width:32px;overflow:visible;';
                var btn=L.DomUtil.create('button','',wrap);
                btn.id='btn-medir';btn.title='Medir';btn.style.cssText=_btnCSS('#175cc3');
                btn.innerHTML='<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                    +'<circle cx="12" cy="12" r="2"/><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/>'
                    +'<line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/></svg>';
                btn.onmouseover=function(){{if(!window._medindo&&!window._medindoArea)this.style.background='#1248a0';}};
                btn.onmouseout=function(){{if(!window._medindo&&!window._medindoArea)this.style.background='#175cc3';}};
                L.DomEvent.disableClickPropagation(wrap);L.DomEvent.on(btn,'click',function(){{_toggleMedirSubmenu();}});
                var sub=L.DomUtil.create('div','',wrap);sub.id='medir-submenu';
                sub.style.cssText='display:none;flex-direction:row;gap:4px;position:absolute;left:36px;bottom:0;white-space:nowrap;';
                function _subBtn(id,cor,svg,label,onclick){{
                    var b=L.DomUtil.create('button','',sub);b.id=id;b.title=label;b.style.cssText=_btnCSS(cor);b.innerHTML=svg;
                    L.DomEvent.disableClickPropagation(b);L.DomEvent.on(b,'click',onclick);return b;
                }}
                _subBtn('btn-medir-dist','#175cc3',
                    '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round">'
                    +'<line x1="2" y1="12" x2="22" y2="12"/><line x1="2" y1="9" x2="2" y2="15"/><line x1="22" y1="9" x2="22" y2="15"/>'
                    +'<line x1="8" y1="10" x2="8" y2="14"/><line x1="14" y1="10" x2="14" y2="14"/></svg>',
                    'Medir distância',function(){{_ativarDistancia();}});
                _subBtn('btn-medir-area','#8e44ad',
                    '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round">'
                    +'<polygon points="12,3 22,19 2,19"/></svg>',
                    'Calcular área (ha)',function(){{_ativarArea();}});
                return wrap;
            }}
        }});
        var BtnLegenda=L.Control.extend({{
            options:{{position:'bottomleft'}},
            onAdd:function(){{
                var btn=L.DomUtil.create('button');btn.id='lgd-toggle';btn.title='Legenda das camadas';
                btn.style.cssText=_btnCSS('#175cc3');
                btn.innerHTML='<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round">'
                    +'<rect x="4" y="5" width="4" height="4" rx="1" fill="#fff" stroke="none"/><line x1="10" y1="7" x2="20" y2="7"/>'
                    +'<rect x="4" y="11" width="4" height="4" rx="1" fill="#fff" stroke="none"/><line x1="10" y1="13" x2="20" y2="13"/>'
                    +'<rect x="4" y="17" width="4" height="2" rx="1" fill="#fff" stroke="none"/><line x1="10" y1="18" x2="20" y2="18"/></svg>';
                btn.onmouseover=function(){{this.style.background='#1248a0';}};
                btn.onmouseout=function(){{this.style.background=window._lgdAberto?'#1248a0':'#175cc3';}};
                L.DomEvent.disableClickPropagation(btn);L.DomEvent.on(btn,'click',function(){{_toggleLegenda();}});
                return btn;
            }}
        }});
        // ── Tabela de atributos ─────────────────────────────────────────────
        var BtnTabela=L.Control.extend({{
            options:{{position:'bottomleft'}},
            onAdd:function(){{
                var btn=L.DomUtil.create('button');btn.id='btn-tabela';btn.title='Tabela de Atributos';
                btn.style.cssText=_btnCSS('#175cc3');
                btn.innerHTML='<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round">'
                    +'<rect x="3" y="3" width="18" height="18" rx="2"/>'
                    +'<line x1="3" y1="9" x2="21" y2="9"/><line x1="3" y1="15" x2="21" y2="15"/>'
                    +'<line x1="9" y1="9" x2="9" y2="21"/></svg>';
                btn.onmouseover=function(){{this.style.background='#1248a0';}};
                btn.onmouseout=function(){{this.style.background='#175cc3';}};
                L.DomEvent.disableClickPropagation(btn);
                L.DomEvent.on(btn,'click',function(){{_abrirTabela();}});
                return btn;
            }}
        }});
        // ── Busca de Outorga ────────────────────────────────────────────────
        var BtnBusca=L.Control.extend({{
            options:{{position:'bottomleft'}},
            onAdd:function(){{
                var btn=L.DomUtil.create('button');btn.id='btn-busca';
                btn.title='Busca de Outorga — Obrigatoriedade ao Automonitoramento';
                btn.style.cssText=_btnCSS('#175cc3');
                btn.innerHTML='<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round">'
                    +'<circle cx="11" cy="11" r="7"/><line x1="16.5" y1="16.5" x2="22" y2="22"/></svg>';
                btn.onmouseover=function(){{this.style.background='#1248a0';}};
                btn.onmouseout=function(){{this.style.background='#175cc3';}};
                L.DomEvent.disableClickPropagation(btn);
                L.DomEvent.on(btn,'click',function(){{_toggleBusca();}});
                return btn;
            }}
        }});
        // ── CAR Privado (LGPD) ──────────────────────────────────────────────
        var BtnCAR=L.Control.extend({{
            options:{{position:'bottomright'}},
            onAdd:function(){{
                var btn=L.DomUtil.create('button');btn.id='btn-car';
                btn.title='CAR Domínio Privado — Requer autorização LGPD';
                btn.style.cssText='cursor:pointer;background:#d9534f;color:#fff;font-weight:bold;'
                    +'font-size:11px;border:none;border-radius:4px;padding:6px 11px;'
                    +'box-shadow:0 2px 6px rgba(0,0,0,.35);white-space:nowrap;';
                btn.innerHTML='&#128274; CAR Privado (LGPD)';
                btn.onmouseover=function(){{this.style.background='#c9302c';}};
                btn.onmouseout=function(){{this.style.background='#d9534f';}};
                L.DomEvent.disableClickPropagation(btn);
                L.DomEvent.on(btn,'click',function(){{_abrirCarModal();}});
                return btn;
            }}
        }});
        new BtnId().addTo(map);new BtnMedir().addTo(map);new BtnLegenda().addTo(map);
        new BtnTabela().addTo(map);
        new BtnBusca().addTo(map);
        // BtnCAR removido do mapa — autenticação feita via formulário Streamlit acima do mapa.
    }}
    // invalidateSize antes de fitBounds corrige zoom errado em iframe Streamlit
    setTimeout(function(){{
        map.invalidateSize();
        if(bounds.length===1){{map.setView(bounds[0],13);}}
        else if(bounds.length>1){{map.fitBounds(bounds,{{padding:[50,50],maxZoom:14}});}}
    }},250);
}}

window._modoId=false;
window._wmsServicos={{
    'UAM – Unidades de Automonitoramento':{{url:'https://portal1.snirh.gov.br/server/rest/services/SFI/Unidades_Automonitoramento_UGRH_MRS/MapServer',layerIds:[0],token:null}},
    'Obrigatoriedade de Automonitoramento':{{url:'https://portal1.snirh.gov.br/server/rest/services/SFI/Obrigatoriedade_Automonitoramento_DW_v5/MapServer',layerIds:[0],token:null}},
    'Interferências CNARH Federal':{{url:'https://portal1.snirh.gov.br/server/rest/services/SFI/Interfer%C3%AAncias_CNARH/MapServer',layerIds:[0],token:null}}
}};

function _toggleModoId(){{
    window._modoId=!window._modoId;
    var btn=document.getElementById('btn-identificar');
    if(window._modoId){{
        map.getContainer().style.cursor='crosshair';
        if(btn){{btn.style.background='#e67e22';btn.title='Modo de Identificação Ativo';}}
        map.once('click',function(e){{
            window._modoId=false;map.getContainer().style.cursor='';
            if(btn){{btn.style.background='#175cc3';btn.title='Identificar Atributos de Webservices';}}
            _identificarPonto(e);
        }});
    }}else{{
        map.getContainer().style.cursor='';
        if(btn){{btn.style.background='#175cc3';btn.title='Identificar Atributos de Webservices';}}
        map.off('click');
    }}
}}

// JSONP — contorna o CORS do iframe srcdoc (Origin: null) para a REST da ANA.
// fetch() é bloqueado ("Failed to fetch"); <script> não sofre CORS e o
// ArcGIS REST suporta o parâmetro &callback= (resposta JSONP).
function _jsonpGet(url){{
    return new Promise(function(resolve,reject){{
        var cb='__jsonp_'+(window._jsonpSeq=(window._jsonpSeq||0)+1);
        var sep=url.indexOf('?')>=0?'&':'?';
        var sc=document.createElement('script');
        var done=false;
        function cleanup(){{try{{delete window[cb];}}catch(e){{window[cb]=undefined;}}if(sc.parentNode)sc.parentNode.removeChild(sc);}}
        window[cb]=function(data){{done=true;cleanup();resolve(data);}};
        sc.onerror=function(){{if(!done){{cleanup();reject(new Error('Falha ao carregar (JSONP)'));}}}};
        setTimeout(function(){{if(!done){{cleanup();reject(new Error('Tempo esgotado (JSONP)'));}}}},20000);
        sc.src=url+sep+'callback='+cb;
        document.head.appendChild(sc);
    }});
}}
function _identificarPonto(e){{
    var lat=e.latlng.lat,lon=e.latlng.lng;
    var snapSize=map.getSize(),snapBounds=map.getBounds();
    var W=snapBounds.getWest(),S=snapBounds.getSouth(),E=snapBounds.getEast(),N=snapBounds.getNorth();
    var tolPx=10,resultados=[];
    var servAtivos=[];
    if(window._esriLayers){{
        var nomes={{uam:'UAM – Unidades de Automonitoramento',obrig:'Obrigatoriedade de Automonitoramento',cnarh:'Interferências CNARH Federal'}};
        Object.keys(window._esriLayers).forEach(function(k){{
            var lyr=window._esriLayers[k];
            if(lyr&&map.hasLayer(lyr)){{
                var s=window._wmsServicos[nomes[k]]||{{url:lyr.getUrl(),token:null}};
                servAtivos.push({{nome:nomes[k],s:s}});
            }}
        }});
    }}
    if(window._carLayer&&map.hasLayer(window._carLayer)){{
        var _carSvc=window._wmsServicos['CAR Domínio Privado (LGPD)']||
            {{url:'https://portal1.snirh.gov.br/server/rest/services/SFI/car_dominio_privado_v2/MapServer',layerIds:[0],token:null}};
        servAtivos.push({{nome:'CAR Domínio Privado (LGPD)',s:_carSvc}});
    }}
    if(servAtivos.length===0&&resultados.length===0){{
        L.popup({{maxWidth:280,autoPan:false}}).setLatLng(e.latlng)
            .setContent('<div style="padding:10px;font-family:Segoe UI,sans-serif;color:#888">Nenhuma camada ativa no mapa.<br><small>Habilite uma camada no painel Webservices ANA.</small></div>')
            .openOn(map);return;
    }}
    if(servAtivos.length===0){{_exibirResultadosIdentify(e.latlng,resultados);return;}}
    var identUrl=function(servUrl,token){{
        var params=['f=json','geometry='+encodeURIComponent(JSON.stringify({{x:lon,y:lat}})),
            'geometryType=esriGeometryPoint','sr=4326','layers=all','tolerance='+tolPx,
            'mapExtent='+encodeURIComponent([W,S,E,N].join(',')),'imageDisplay='+snapSize.x+','+snapSize.y+',96',
            'returnGeometry=false','returnFieldName=true'];
        if(token)params.push('token='+encodeURIComponent(token));
        return servUrl+'/identify?'+params.join('&');
    }};
    var loadPopup=L.popup({{maxWidth:280,autoPan:false}}).setLatLng(e.latlng)
        .setContent('<div style="padding:10px;font-family:Segoe UI,sans-serif"><b style="color:#175cc3">Identificando...</b><br><small style="color:#888">Consultando '+(servAtivos.length)+' camada(s) ANA</small></div>')
        .openOn(map);
    var promessas=servAtivos.map(function(sv){{
        return _jsonpGet(identUrl(sv.s.url,sv.s.token))
            .then(function(data){{
                if(data.results&&data.results.length>0){{
                    data.results.forEach(function(res){{resultados.push({{camada:sv.nome,atributos:res.attributes||{{}},dist:0}});}});
                }}
            }}).catch(function(err){{console.warn('[Identify] '+sv.nome+': '+err.message);}});
    }});
    Promise.all(promessas).then(function(){{map.closePopup(loadPopup);_exibirResultadosIdentify(e.latlng,resultados);}});
}}

function _exibirResultadosIdentify(latlng,resultados){{
    if(resultados.length===0){{
        L.popup({{maxWidth:260}}).setLatLng(latlng)
            .setContent('<div style="padding:10px;font-family:Segoe UI,sans-serif;color:#888"><b style="color:#175cc3">Identificar</b><br><br>Nenhum resultado encontrado neste ponto.<br><small>Tente clicar mais próximo de uma feição.</small></div>')
            .openOn(map);return;
    }}
    var html='<div style="max-height:380px;overflow-y:auto;min-width:300px;font-family:Segoe UI,sans-serif;font-size:11.5px;">';
    html+='<div style="color:#175cc3;font-size:13px;font-weight:bold;border-bottom:2px solid #175cc3;padding-bottom:4px;margin-bottom:8px;">Identificar &mdash; '+resultados.length+' resultado(s)</div>';
    resultados.forEach(function(res){{
        var nome=res.camada||'',cor='#175cc3';
        if(nome.indexOf('Obrig')>=0)cor='#8e44ad';
        else if(nome.indexOf('UAM')>=0||nome.indexOf('Automonit')>=0)cor='#2980b9';
        else if(nome.indexOf('CNARH')>=0||nome.indexOf('Interfer')>=0)cor='#16a085';
        html+='<div style="background:'+cor+';color:#fff;padding:4px 8px;font-weight:bold;font-size:11px;border-radius:4px 4px 0 0;margin-top:6px;">'+nome+'</div>';
        html+='<table style="width:100%;border-collapse:collapse;">';
        var attrs=res.atributos,keys=Object.keys(attrs);
        if(keys.length===0){{html+='<tr><td colspan="2" style="padding:4px 8px;color:#aaa">Sem atributos retornados</td></tr>';}}
        keys.forEach(function(k){{
            var v=attrs[k];
            if(v!==null&&v!==undefined&&v!==''&&k!=='OBJECTID'&&k!=='Shape'){{
                var label=k.replace(/_/g,' '),val=String(v);
                if(/[0-9]{{13,}}/.test(val)&&Number(val)>1000000000000){{
                    try{{val=new Date(Number(val)).toLocaleDateString('pt-BR');}}catch(x){{}}
                }}
                html+='<tr style="border-bottom:1px solid #f0f0f0;"><td style="padding:3px 6px;font-weight:bold;color:#555;width:45%">'+label+'</td><td style="padding:3px 6px;">'+val+'</td></tr>';
            }}
        }});
        html+='</table>';
    }});
    html+='</div>';
    L.popup({{maxWidth:420,autoPan:true}}).setLatLng(latlng).setContent(html).openOn(map);
}}

window._tabelaProps=[];
window._lgdAberto=false;window._lgdServicos={{}};

function _toggleLegenda(){{
    window._lgdAberto=!window._lgdAberto;
    var panel=document.getElementById('lgd-panel'),btn=document.getElementById('lgd-toggle');
    if(window._lgdAberto){{
        panel.classList.add('open');
        if(btn){{var r=btn.getBoundingClientRect();panel.style.left=(r.left+40)+'px';panel.style.bottom=(window.innerHeight-r.top+6)+'px';panel.style.top='';btn.style.background='#1248a0';}}
        _atualizarLegenda();
    }}else{{panel.classList.remove('open');if(btn)btn.style.background='#175cc3';}}
}}
function registrarServicoLegenda(nome,url,cor,token,legendUrl){{
    window._lgdServicos[nome]={{url:url,cor:cor,token:token||null,legendUrl:legendUrl||null}};
}}
function _atualizarLegenda(){{
    if(!window._lgdAberto)return;
    var body=document.getElementById('lgd-body');if(!body)return;
    var ativos=[];
    if(window._medidoresGroup&&map.hasLayer(window._medidoresGroup)){{
        ativos.push({{nome:'Medidor(es)',cor:'#e74c3c',items:[{{sym:null,label:'Ponto de medição'}}],local:true}});
    }}
    if(window._obrigGroup&&map.hasLayer(window._obrigGroup)){{
        ativos.push({{nome:'Captações Obrigatórias',cor:'#388e3c',local:true,obrig:true}});
    }}
    Object.keys(window._lgdServicos).forEach(function(nome){{
        var sv=window._lgdServicos[nome],visivel=false;
        if(window._esriLayers){{
            Object.keys(window._esriLayers).forEach(function(k){{
                var lyr=window._esriLayers[k];
                if(lyr&&lyr.getUrl&&map.hasLayer(lyr)){{
                    try{{if(decodeURIComponent(lyr.getUrl())===decodeURIComponent(sv.url))visivel=true;}}
                    catch(e){{if(lyr.getUrl()===sv.url)visivel=true;}}
                }}
            }});
        }}
        if(visivel){{var _wmsRef=window._wmsServicos[nome]||{{}};ativos.push({{nome:nome,cor:sv.cor,url:sv.url,token:sv.token,layerIds:sv.layerIds||_wmsRef.layerIds||null,legendUrl:sv.legendUrl||null}});}}
    }});
    if(ativos.length===0){{body.innerHTML='<div class="lgd-loading">Nenhuma camada ativa no mapa.</div>';return;}}
    body.innerHTML='';
    ativos.forEach(function(serv){{_renderSecaoLegenda(body,serv);}});
}}
function _renderSecaoLegenda(body,serv){{
    var sec=document.createElement('div');sec.className='lgd-section';
    var hd=document.createElement('div');hd.className='lgd-section-hd';hd.style.background=serv.cor||'#175cc3';
    hd.innerHTML='<span>'+serv.nome+'</span><span class="lgd-arrow">&#9660;</span>';
    sec.appendChild(hd);
    var bd=document.createElement('div');bd.className='lgd-section-body';bd.innerHTML='<div class="lgd-loading">Carregando...</div>';
    sec.appendChild(bd);body.appendChild(sec);
    hd.addEventListener('click',function(){{hd.classList.toggle('collapsed');bd.classList.toggle('hidden');}});
    if(serv.local){{
        bd.innerHTML='';
        if(serv.obrig){{
            [{{cor:'#4CAF50',txt:'Cadastrada'}},{{cor:'#F44336',txt:'Não cadastrada'}}].forEach(function(it){{
                var item=document.createElement('div');item.className='lgd-item';
                item.innerHTML='<div style="width:11px;height:11px;background:'+it.cor+';border:1.5px solid #fff;transform:rotate(45deg);flex-shrink:0;box-shadow:0 1px 3px rgba(0,0,0,.3);margin-right:2px;"></div><span>'+it.txt+'</span>';
                bd.appendChild(item);
            }});
        }}else{{
            var item=document.createElement('div');item.className='lgd-item';
            item.innerHTML='<div class="lgd-sym" style="background:#e74c3c;border-radius:50%;width:12px;height:12px;border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,.3)"></div><span>Medidor de vazão de água</span>';
            bd.appendChild(item);
        }}
        return;
    }}
    var legendUrl=(serv.legendUrl||serv.url)+'/legend?f=json';
    if(serv.token)legendUrl+='&token='+encodeURIComponent(serv.token);
    _jsonpGet(legendUrl).then(function(data){{
        bd.innerHTML='';
        if(!data.layers||data.layers.length===0){{bd.innerHTML='<div class="lgd-loading">Sem legenda disponível.</div>';return;}}
        var _layerIds=serv.layerIds||null;
        var _camadas=data.layers.filter(function(layer){{return!_layerIds||_layerIds.indexOf(Number(layer.layerId))>=0;}});
        if(_camadas.length===0){{bd.innerHTML='<div class="lgd-loading">Sem legenda disponível.</div>';return;}}
        _camadas.forEach(function(layer){{
            if(_camadas.length>1&&layer.layerName){{
                var sub=document.createElement('div');sub.style.cssText='font-weight:bold;color:#555;font-size:10px;padding:4px 0 2px;border-top:1px solid #eee;margin-top:2px;';
                sub.textContent=layer.layerName;bd.appendChild(sub);
            }}
            (layer.legend||[]).forEach(function(leg){{
                var item=document.createElement('div');item.className='lgd-item';
                var imgHtml=leg.imageData
                    ?'<img src="data:'+leg.contentType+';base64,'+leg.imageData+'" class="lgd-sym" style="width:'+(leg.width||20)+'px;height:'+(leg.height||14)+'px;" />'
                    :'<div class="lgd-sym" style="background:#aaa"></div>';
                item.innerHTML=imgHtml+'<span>'+(leg.label||'(sem label)')+'</span>';
                bd.appendChild(item);
            }});
        }});
    }}).catch(function(){{bd.innerHTML='<div class="lgd-error">Erro ao carregar legenda.</div>';}});
}}
// map.on('overlayadd overlayremove') registrado dentro de _doInit() — não duplicar.

function exibirObrigatorias(geojsonStr){{
    if(window._obrigGroup){{map.removeLayer(window._obrigGroup);window._obrigGroup=null;}}
    var dados;
    try{{dados=JSON.parse(geojsonStr);}}catch(e){{console.error('[Obrigatórias] JSON parse error:',e);return;}}
    if(!dados.features||dados.features.length===0){{console.warn('[Obrigatórias] Nenhuma feature recebida');return;}}
    var _grupos_obr={{}};var markers=[];window._obrigMarkers={{}};window._obrigFeats=[];
    dados.features.forEach(function(f){{
        var c=f.geometry.coordinates,p=f.properties,lat=c[1],lon=c[0];
        if(lat===null||lon===null||isNaN(lat)||isNaN(lon))return;
        var ck=lat.toFixed(4)+','+lon.toFixed(4);
        if(!_grupos_obr[ck])_grupos_obr[ck]={{lat:lat,lon:lon,feats:[]}};
        _grupos_obr[ck].feats.push(p);
        window._obrigFeats.push(Object.assign({{}},p,{{_lat:lat,_lon:lon}}));
    }});
    var _ni_obr='<i style="color:#bbb">–</i>';
    var _fv_obr=function(v){{return(v&&v!==''&&v!=='None')?v:_ni_obr;}};
    Object.keys(_grupos_obr).forEach(function(ck){{
        var g=_grupos_obr[ck],lat=g.lat,lon=g.lon,feats=g.feats,n=feats.length;
        var _temCad=feats.some(function(p){{return(p.cadastrado||'').toLowerCase()==='sim';}});
        var _temNao=feats.some(function(p){{return(p.cadastrado||'').toLowerCase()!=='sim';}});
        var _corGrupo,_lblGrupo;
        if(_temCad&&!_temNao){{_corGrupo='#4CAF50';_lblGrupo='Cadastrada';}}
        else if(_temNao&&!_temCad){{_corGrupo='#F44336';_lblGrupo='Não cadastrada';}}
        else{{_corGrupo='#FF9800';_lblGrupo='Mista';}}
        var badgeObr=n>1?'<span style="position:absolute;top:-7px;right:-7px;background:#FF9800;color:#fff;border-radius:50%;width:15px;height:15px;font-size:9px;font-weight:bold;display:flex;align-items:center;justify-content:center;border:1.5px solid #fff;line-height:1;">'+n+'</span>':'';
        var icoObr=L.divIcon({{className:'',
            html:'<div style="position:relative;width:12px;height:12px;background:'+_corGrupo+';border:2px solid #fff;border-radius:2px;transform:rotate(45deg);box-shadow:0 1px 3px rgba(0,0,0,.4);">'+badgeObr+'</div>',
            iconAnchor:[6,6],popupAnchor:[1,-8]}});
        var popupObr;
        if(n===1){{
            var p0=feats[0],cad0=(p0.cadastrado||'').toLowerCase()==='sim',cor0=cad0?'#4CAF50':'#F44336',lbl0=cad0?'Cadastrada':'Não cadastrada';
            popupObr='<div class="popup-title">💧 CAPTAÇÃO OBRIGATÓRIA</div>'
                +'<table class="popup-tbl">'
                +'<tr><td class="popup-lbl">Situação</td><td><b style="color:'+cor0+'">'+lbl0+'</b></td></tr>'
                +'<tr><td class="popup-lbl">CNARH</td><td>'+_fv_obr(p0.cnarh)+'</td></tr>'
                +'<tr><td class="popup-lbl">Interferência</td><td>'+_fv_obr(p0.interferencia)+'</td></tr>'
                +'<tr><td class="popup-lbl">Usuário</td><td>'+_fv_obr(p0.nome)+'</td></tr>'
                +'<tr><td class="popup-lbl">Empreendimento</td><td>'+_fv_obr(p0.empreendimento)+'</td></tr>'
                +'<tr><td class="popup-lbl">Resolução</td><td>'+_fv_obr(p0.resolucao)+'</td></tr>'
                +'<tr><td class="popup-lbl">Finalidade</td><td>'+_fv_obr(p0.finalidade)+'</td></tr>'
                +'<tr><td class="popup-lbl">Motivo</td><td>'+_fv_obr(p0.motivo)+'</td></tr>'
                +'<tr><td class="popup-lbl">Prazo início</td><td>'+_fv_obr(p0.prazo_inicio)+'</td></tr>'
                +'<tr><td class="popup-lbl">Fim obrigatoriedade</td><td>'+_fv_obr(p0.fim_obrigatoriedade)+'</td></tr>'
                +'<tr><td class="popup-lbl">Qméd (m³/h)</td><td>'+_fv_obr(p0.vazao_media)+'</td></tr>'
                +'<tr><td class="popup-lbl">Qmáx (m³/h)</td><td>'+_fv_obr(p0.vazao_maxima)+'</td></tr>'
                +'</table>';
        }}else{{
            popupObr='<div class="popup-title">'+n+' INTERFERÊNCIAS — MESMO EMPREENDIMENTO</div>'
                +'<div style="font-size:10px;color:#888;margin-bottom:4px;">'+lat.toFixed(6)+' / '+lon.toFixed(6)+'</div>';
            feats.forEach(function(p,i){{
                var cadP=(p.cadastrado||'').toLowerCase()==='sim',corP=cadP?'#4CAF50':'#F44336',lblP=cadP?'Cadastrada':'Não cadastrada';
                var cnahLbl=p.cnarh?' — CNARH '+p.cnarh:'';
                if(i>0)popupObr+='<hr style="border:none;border-top:2px solid #388e3c;margin:6px 0 4px;">';
                popupObr+='<div style="background:#1a6b3c;color:#fff;padding:3px 8px;font-size:11px;font-weight:bold;border-radius:3px;margin-bottom:2px;">'
                    +'💧 Captação '+(i+1)+cnahLbl+'</div>'
                    +'<table class="popup-tbl">'
                    +'<tr><td class="popup-lbl">Situação</td><td><b style="color:'+corP+'">'+lblP+'</b></td></tr>'
                    +'<tr><td class="popup-lbl">CNARH</td><td>'+_fv_obr(p.cnarh)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Interferência</td><td>'+_fv_obr(p.interferencia)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Usuário</td><td>'+_fv_obr(p.nome)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Empreendimento</td><td>'+_fv_obr(p.empreendimento)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Resolução</td><td>'+_fv_obr(p.resolucao)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Finalidade</td><td>'+_fv_obr(p.finalidade)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Motivo</td><td>'+_fv_obr(p.motivo)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Prazo início</td><td>'+_fv_obr(p.prazo_inicio)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Fim obrigatoriedade</td><td>'+_fv_obr(p.fim_obrigatoriedade)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Qméd (m³/h)</td><td>'+_fv_obr(p.vazao_media)+'</td></tr>'
                    +'<tr><td class="popup-lbl">Qmáx (m³/h)</td><td>'+_fv_obr(p.vazao_maxima)+'</td></tr>'
                    +'</table>';
            }});
        }}
        var mObr=L.marker([lat,lon],{{icon:icoObr,pane:'obrigPane'}}).bindPopup(popupObr,{{maxWidth:360,maxHeight:500}});
        markers.push(mObr);
        window._obrigMarkers[ck]={{marker:mObr,corBase:_corGrupo,badge:badgeObr}};
    }});
    window._obrigGroup=L.layerGroup(markers);
    window._obrigGroup.addTo(map);
    _atualizarPainelCamadasCadastro();
}}

window._wmsOverlays={{}};window._wmsCbs={{}};
function _criarPainelWebservices(){{
    if(window._painelWebservicesCtrl){{map.removeControl(window._painelWebservicesCtrl);window._painelWebservicesCtrl=null;}}
    var PainelWMS=L.Control.extend({{
        options:{{position:'topright'}},
        onAdd:function(){{
            var div=L.DomUtil.create('div');div.id='painel-webservices';
            div.style.cssText='background:#fff;border-radius:6px;padding:8px 10px;box-shadow:0 2px 8px rgba(0,0,0,.25);min-width:220px;font-family:Arial,sans-serif;font-size:12px;';
            L.DomEvent.disableClickPropagation(div);L.DomEvent.disableScrollPropagation(div);
            var titulo=document.createElement('div');
            titulo.style.cssText='font-weight:bold;color:#175cc3;font-size:12px;border-bottom:1px solid #e0e0e0;padding-bottom:5px;margin-bottom:6px;';
            titulo.textContent='Webservices ANA';div.appendChild(titulo);
            Object.keys(window._wmsOverlays).forEach(function(nome){{_adicionarLinhaWMS(div,nome,window._wmsOverlays[nome]);}});
            window._painelWMSDiv=div;return div;
        }}
    }});
    window._painelWebservicesCtrl=new PainelWMS();window._painelWebservicesCtrl.addTo(map);
}}
function _adicionarLinhaWMS(div,nome,layer){{
    var row=document.createElement('label');row.style.cssText='display:flex;align-items:center;gap:7px;cursor:pointer;padding:3px 0;user-select:none;';
    var cb=document.createElement('input');cb.type='checkbox';cb.checked=map.hasLayer(layer);cb.style.cssText='margin:0;cursor:pointer;accent-color:#175cc3;';
    cb.addEventListener('change',function(){{if(cb.checked)layer.addTo(map);else map.removeLayer(layer);}});
    var lbl=document.createElement('span');lbl.textContent=nome;lbl.style.cssText='color:#333;';
    row.appendChild(cb);row.appendChild(lbl);div.appendChild(row);window._wmsCbs[nome]=cb;
}}
function _registrarOverlayWMS(nome,layer){{
    window._wmsOverlays[nome]=layer;
    if(window._painelWMSDiv){{
        var cbs=window._painelWMSDiv.querySelectorAll('label');
        cbs.forEach(function(r){{if(r.querySelector('span')&&r.querySelector('span').textContent===nome)r.remove();}});
        _adicionarLinhaWMS(window._painelWMSDiv,nome,layer);
    }}
}}
function _atualizarPainelCamadasCadastro(){{
    if(window._painelCamadasCtrl){{map.removeControl(window._painelCamadasCtrl);window._painelCamadasCtrl=null;}}
    var PainelCamadas=L.Control.extend({{
        options:{{position:'topright'}},
        onAdd:function(){{
            var div=L.DomUtil.create('div');
            div.style.cssText='background:#fff;border-radius:6px;padding:8px 10px;box-shadow:0 2px 8px rgba(0,0,0,.25);min-width:180px;font-family:Arial,sans-serif;font-size:12px;';
            L.DomEvent.disableClickPropagation(div);L.DomEvent.disableScrollPropagation(div);
            var titulo=document.createElement('div');
            titulo.style.cssText='font-weight:bold;color:#175cc3;font-size:12px;border-bottom:1px solid #e0e0e0;padding-bottom:5px;margin-bottom:6px;';
            titulo.textContent='Camadas';div.appendChild(titulo);
            function _linha(texto,group,checado){{
                var row=document.createElement('label');row.style.cssText='display:flex;align-items:center;gap:7px;cursor:pointer;padding:3px 0;user-select:none;';
                var cb=document.createElement('input');cb.type='checkbox';cb.checked=checado;cb.style.cssText='margin:0;cursor:pointer;accent-color:#175cc3;';
                cb.addEventListener('change',function(){{if(group){{if(cb.checked)group.addTo(map);else map.removeLayer(group);}}}});
                var lbl=document.createElement('span');lbl.textContent=texto;lbl.style.cssText='color:#333;';
                row.appendChild(cb);row.appendChild(lbl);div.appendChild(row);
            }}
            _linha('Medidor(es)',window._medidoresGroup,window._medidoresGroup?map.hasLayer(window._medidoresGroup):false);
            if(window._obrigGroup){{_linha('Captações Obrigatórias',window._obrigGroup,map.hasLayer(window._obrigGroup));}}
            return div;
        }}
    }});
    window._painelCamadasCtrl=new PainelCamadas();window._painelCamadasCtrl.addTo(map);
}}

// ── Tabela de Atributos ────────────────────────────────────────────────────────
// standalone: criar_botao_tabela + JanelaTabelaAtributos (via bridge.abrir_tabela)
// Tabela de Atributos estilo SIG (paridade com JanelaTabelaAtributos do standalone):
// seletor de camada, busca em qualquer campo, contador, ordenação e zoom à feição.
var _TAB_COLS_MED=[['rotulo','Rótulo'],['interferencia','Interferência CNARH'],['cnarh','CNARH'],['usuario','Usuário'],['operador','Operador'],['vazao_nominal','Vazão (m³/s)'],['potencia','Potência (kW)'],['tipo_medidor','Tipo de Medidor'],['modo_transmissao','Modo Transmissão'],['codigo_uc','Código UC']];
var _TAB_COLS_OBR=[['interferencia','Interferência CNARH'],['cnarh','CNARH'],['cadastrado','Cadastrado'],['nome','Usuário'],['empreendimento','Empreendimento'],['resolucao','Resolução'],['finalidade','Finalidade'],['motivo','Motivo'],['prazo_inicio','Prazo Início'],['fim_obrigatoriedade','Fim Obrigatoriedade'],['vazao_media','Qméd (m³/h)'],['vazao_maxima','Qmáx (m³/h)']];
function _tabelaCols(){{return window._tabelaCamada==='captacoes'?_TAB_COLS_OBR:_TAB_COLS_MED;}}
function _tabelaDados(){{
    if(window._tabelaCamada==='captacoes'){{
        return(window._obrigFeats||[]).map(function(p){{return Object.assign({{}},p,{{_la:p._lat,_lo:p._lon}});}});
    }}
    return(window._tabelaProps||[]).map(function(p){{return Object.assign({{}},p,{{_la:p.lat,_lo:p.lon}});}});
}}
function _abrirTabela(){{
    var panel=document.getElementById('tabela-panel');
    if(panel.classList.contains('open')){{panel.classList.remove('open');return;}}
    if(!window._tabelaWired){{
        window._tabelaWired=true;
        window._tabelaCamada='medidores';
        window._tabelaSort={{col:null,dir:1}};
        document.getElementById('tabela-camada').addEventListener('change',function(){{
            window._tabelaCamada=this.value;window._tabelaSort={{col:null,dir:1}};_tabelaRender();
        }});
        document.getElementById('tabela-busca').addEventListener('input',function(){{_tabelaRender();}});
        document.getElementById('tabela-fechar').addEventListener('click',function(){{
            document.getElementById('tabela-panel').classList.remove('open');
        }});
    }}
    panel.classList.add('open');
    _tabelaRender();
}}
function _tabelaRender(){{
    var inner=document.getElementById('tabela-inner');
    var cols=_tabelaCols(),dados=_tabelaDados();
    var q=(document.getElementById('tabela-busca').value||'').trim().toLowerCase();
    var filt=dados.filter(function(r){{
        if(!q)return true;
        return cols.some(function(c){{return String(r[c[0]]==null?'':r[c[0]]).toLowerCase().indexOf(q)>=0;}});
    }});
    var s=window._tabelaSort||{{col:null,dir:1}};
    if(s.col!==null&&cols[s.col]){{
        var key=cols[s.col][0];
        filt.sort(function(a,b){{
            var va=a[key]==null?'':a[key],vb=b[key]==null?'':b[key];
            var na=parseFloat(String(va).replace(',','.')),nb=parseFloat(String(vb).replace(',','.'));
            if(!isNaN(na)&&!isNaN(nb)&&String(va).trim()!==''&&String(vb).trim()!=='')return(na-nb)*s.dir;
            return String(va).localeCompare(String(vb),'pt')*s.dir;
        }});
    }}
    document.getElementById('tabela-total').textContent=filt.length+' / '+dados.length+' registros';
    if(filt.length===0){{inner.innerHTML='<div style="padding:10px;color:#888;">Nenhum registro nesta camada.</div>';return;}}
    var html='<table><thead><tr>';
    cols.forEach(function(c,ci){{
        var arr=(s.col===ci)?(s.dir>0?' ▲':' ▼'):'';
        html+='<th data-ci="'+ci+'">'+c[1]+'<span class="arr">'+arr+'</span></th>';
    }});
    html+='<th>Lat</th><th>Lon</th></tr></thead><tbody>';
    filt.forEach(function(r){{
        var la=r._la,lo=r._lo;
        html+='<tr data-la="'+(la!=null?la:'')+'" data-lo="'+(lo!=null?lo:'')+'">';
        cols.forEach(function(c){{var v=r[c[0]];html+='<td>'+((v!=null&&v!=='')?v:'–')+'</td>';}});
        html+='<td style="font-family:monospace">'+(la!=null?Number(la).toFixed(5):'–')+'</td>';
        html+='<td style="font-family:monospace">'+(lo!=null?Number(lo).toFixed(5):'–')+'</td>';
        html+='</tr>';
    }});
    html+='</tbody></table>';
    inner.innerHTML=html;
    inner.querySelectorAll('th[data-ci]').forEach(function(th){{
        th.addEventListener('click',function(){{
            var ci=parseInt(th.getAttribute('data-ci'),10);
            if(window._tabelaSort.col===ci)window._tabelaSort.dir*=-1;
            else window._tabelaSort={{col:ci,dir:1}};
            _tabelaRender();
        }});
    }});
    inner.querySelectorAll('tbody tr').forEach(function(tr){{
        tr.addEventListener('click',function(){{
            inner.querySelectorAll('tbody tr.sel').forEach(function(x){{x.classList.remove('sel');}});
            tr.classList.add('sel');
            var la=parseFloat(tr.getAttribute('data-la')),lo=parseFloat(tr.getAttribute('data-lo'));
            if(!isNaN(la)&&!isNaN(lo))map.setView([la,lo],15);
        }});
    }});
}}

// ── Busca de Outorga — consulta ANA ArcGIS REST ─────────────────────────────────
// standalone: _abrir_busca_outorga (QDialog) → requests.get ANA MapServer /query
// web: fetch() browser → ANA REST API (mesmo endpoint, 5 campos de filtro)
window._obrigFeats=[];  // populado em exibirObrigatorias (para uso interno)

function _toggleBusca(){{
    var panel=document.getElementById('busca-panel');
    if(!panel)return;
    panel.classList.toggle('open');
    if(panel.classList.contains('open')){{
        var inp=document.getElementById('busca-cnarh');if(inp)inp.focus();
    }}
}}

function _redefinirBusca(){{
    ['busca-cnarh','busca-interf','busca-regla','busca-empr','busca-resp'].forEach(function(id){{
        var el=document.getElementById(id);if(el)el.value='';
    }});
    var st=document.getElementById('busca-status');if(st){{st.textContent='';st.className='';}}
    if(window._buscaOutorgaGroup){{map.removeLayer(window._buscaOutorgaGroup);window._buscaOutorgaGroup=null;}}
}}

function _aplicarBusca(){{
    var CAMPOS=[
        {{id:'busca-cnarh', field:'número_cnarh',         like:false}},
        {{id:'busca-interf',field:'código_interferencia',  like:false}},
        {{id:'busca-regla', field:'número_regla',          like:false}},
        {{id:'busca-empr',  field:'empreendimento',        like:true}},
        {{id:'busca-resp',  field:'responsável',           like:true}},
    ];
    var clausulas=[];
    CAMPOS.forEach(function(c){{
        var el=document.getElementById(c.id);if(!el)return;
        var val=(el.value||'').trim();if(!val)return;
        var esc=val.replace(/'/g,"''");
        if(c.like)clausulas.push('UPPER('+c.field+") LIKE UPPER('%"+esc+"%')");
        else clausulas.push(c.field+" = '"+esc+"'");
    }});
    var stEl=document.getElementById('busca-status');
    if(clausulas.length===0){{
        stEl.textContent='Preencha ao menos um campo para filtrar.';stEl.className='';return;
    }}
    var where=clausulas.join(' AND ');
    stEl.textContent='Consultando...';stEl.className='';
    var btn=document.getElementById('btn-aplicar-busca');
    if(btn){{btn.disabled=true;btn.textContent='Consultando…';}}
    var URL_OBRIG='https://portal1.snirh.gov.br/server/rest/services/SFI/Obrigatoriedade_Automonitoramento_DW_v5/MapServer';
    function _resetBtn(){{if(btn){{btn.disabled=false;btn.textContent='Aplicar';}}}}
    _jsonpGet(URL_OBRIG+'?f=json')
        .then(function(meta){{
            var ids=(meta.layers||[{{id:0}}]).map(function(l){{return l.id;}}).slice(0,5);
            return _queryBuscaLayers(URL_OBRIG,ids,where);
        }})
        .catch(function(){{return _queryBuscaLayers(URL_OBRIG,[0],where);}})
        .then(function(result){{
            _resetBtn();
            if(!result||!result.features||!result.features.length){{
                stEl.textContent='Nenhuma outorga encontrada com esses filtros.';return;
            }}
            _mostrarResultadosBusca(result.features,stEl);
        }})
        .catch(function(err){{_resetBtn();stEl.textContent='Erro: '+(err.message||err);}});
}}

function _queryBuscaLayers(url,layerIds,where){{
    var idx=0;
    function _next(){{
        if(idx>=layerIds.length)return Promise.resolve(null);
        var lid=layerIds[idx++];
        return _jsonpGet(url+'/'+lid+'/query?'
            +'where='+encodeURIComponent(where)
            +'&outFields=*&returnGeometry=true&outSR=4326&resultRecordCount=50&f=json')
            .then(function(j){{
                if(!j.error&&j.features&&j.features.length>0)return j;
                return _next();
            }}).catch(_next);
    }}
    return _next();
}}

function _mostrarResultadosBusca(features,stEl){{
    if(window._buscaOutorgaGroup){{map.removeLayer(window._buscaOutorgaGroup);window._buscaOutorgaGroup=null;}}
    var EXCLUIR={{OBJECTID:1,Shape:1,SHAPE:1,Shape_Length:1,Shape_Area:1,GlobalID:1}};
    function _coords(f){{
        var g=f.geometry||{{}};
        if('x' in g&&'y' in g)return[g.y,g.x];
        if(g.rings&&g.rings.length){{var r=g.rings[0];if(r.length)return[r.reduce(function(s,p){{return s+p[1];}},0)/r.length,r.reduce(function(s,p){{return s+p[0];}},0)/r.length];}}
        return[null,null];
    }}
    function _fmtAttr(attrs){{
        var h='';
        Object.keys(attrs).forEach(function(k){{
            if(k in EXCLUIR)return;
            var v=attrs[k];if(v===null||v===undefined||String(v).trim()===''||String(v)==='null')return;
            var val=String(v);
            if(/^\d{{13,}}$/.test(val)){{try{{val=new Date(parseInt(val)).toLocaleDateString('pt-BR');}}catch(e){{}}}}
            h+='<tr style="border-bottom:1px solid #f0f0f0"><td style="padding:3px 6px;font-weight:bold;color:#555;white-space:nowrap;width:45%">'+k.replace(/_/g,' ')+'</td><td style="padding:3px 6px">'+val+'</td></tr>';
        }});
        return h;
    }}
    var grupos={{}};
    features.forEach(function(f){{
        var c=_coords(f),la=c[0],lo=c[1];
        if(!la||!lo||la<-35||la>5.5||lo<-75||lo>-28)return;
        var ck=la.toFixed(4)+','+lo.toFixed(4);
        if(!grupos[ck])grupos[ck]={{lat:la,lon:lo,feats:[]}};
        grupos[ck].feats.push(f.attributes||{{}});
    }});
    var nLocais=Object.keys(grupos).length,nTotal=features.length;
    if(nLocais===0){{stEl.textContent='Registro(s) encontrado(s), mas sem coordenadas válidas.';return;}}
    var markers=[];
    Object.keys(grupos).forEach(function(ck){{
        var g=grupos[ck],la=g.lat,lo=g.lon,feats=g.feats,nAqui=feats.length;
        var ph='<div style="max-height:450px;overflow-y:auto;min-width:300px;font-family:Segoe UI,sans-serif;font-size:11.5px;">'
            +'<div style="background:#8e44ad;color:#fff;padding:4px 8px;font-weight:bold;font-size:11px;border-radius:4px 4px 0 0;">Obrigatoriedade de Automonitoramento</div>';
        if(nAqui>1){{
            var sub=nAqui+' interferência(s) neste local';if(nLocais>1)sub+=' — '+nTotal+' no total em '+nLocais+' locais';
            ph+='<div style="font-size:10px;color:#888;padding:3px 8px;">'+sub+'</div>';
            feats.forEach(function(attrs,i){{
                var ci='';['Codigo_Interferencia','CODIGO_INTERFERENCIA','codigo_interferencia'].forEach(function(f){{if(attrs[f])ci=' — Interf. '+attrs[f];}});
                if(i>0)ph+='<hr style="border:none;border-top:2px solid #8e44ad;margin:6px 0 4px;">';
                ph+='<div style="background:#6c3483;color:#fff;padding:3px 8px;font-size:11px;font-weight:bold;border-radius:3px;margin:2px 0;">📋 Registro '+(i+1)+ci+'</div>'
                    +'<table style="width:100%;border-collapse:collapse;">'+_fmtAttr(attrs)+'</table>';
            }});
        }}else{{ph+='<table style="width:100%;border-collapse:collapse;">'+_fmtAttr(feats[0])+'</table>';}}
        ph+='</div>';
        var badge=nAqui>1?'<div style="position:absolute;top:-6px;right:-6px;background:#fff;color:#8e44ad;font-size:9px;font-weight:bold;border-radius:50%;width:14px;height:14px;line-height:14px;text-align:center;border:1px solid #8e44ad;">'+nAqui+'</div>':'';
        var ico=L.divIcon({{className:'',
            html:'<div style="position:relative;width:16px;height:16px;"><div style="width:16px;height:16px;background:#8e44ad;border:2.5px solid #fff;border-radius:50%;box-shadow:0 1px 4px rgba(0,0,0,.5);"></div>'+badge+'</div>',
            iconAnchor:[8,8],popupAnchor:[1,-10]}});
        markers.push(L.marker([la,lo],{{icon:ico}}).bindPopup(ph,{{maxWidth:420,maxHeight:500,autoPan:true}}));
    }});
    window._buscaOutorgaGroup=L.layerGroup(markers).addTo(map);
    if(nLocais===1){{
        var g0=grupos[Object.keys(grupos)[0]];
        map.setView([g0.lat,g0.lon],15);markers[0].openPopup();
        stEl.textContent='✓ '+nTotal+' registro(s) encontrado(s) em 1 localização.';stEl.className='ok';
    }}else{{
        var bnds=Object.keys(grupos).map(function(ck){{var g=grupos[ck];return[g.lat,g.lon];}});
        map.fitBounds(bnds,{{padding:[60,60],maxZoom:15}});
        stEl.textContent='✓ '+nTotal+' registro(s) em '+nLocais+' locais — clique nos marcadores roxos.';stEl.className='ok';
    }}
    document.getElementById('busca-panel').classList.remove('open');
}}

// ── CAR Privado — modal de autenticação LGPD ─────────────────────────────────
var _carSenhaVis=false;
function _abrirCarModal(){{
    var lgpd=confirm(
        '\u26A0\uFE0F Acesso a Dados Sens\u00EDveis\\n\\n'
        +'Este servi\u00E7o cont\u00E9m dados do Cadastro Ambiental Rural (CAR) '
        +'classificados como sens\u00EDveis conforme a LGPD.\\n\\n'
        +'Responsabilidades do usu\u00E1rio:\\n'
        +'\u2713 Uso exclusivo para fins institucionais\\n'
        +'\u2713 N\u00E3o compartilhamento de credenciais\\n'
        +'\u2713 Responsabilidade pelo uso indevido\\n\\n'
        +'Deseja prosseguir com a autentica\u00E7\u00E3o?'
    );
    if(!lgpd)return;
    var modal=document.getElementById('car-modal');
    modal.style.display='flex';
    document.getElementById('car-erro').style.display='none';
    document.getElementById('car-usuario').value='';
    document.getElementById('car-senha').value='';
    setTimeout(function(){{document.getElementById('car-usuario').focus();}},50);
}}
function _fecharCarModal(){{document.getElementById('car-modal').style.display='none';}}
function _carToggleSenha(){{
    _carSenhaVis=!_carSenhaVis;
    var inp=document.getElementById('car-senha');
    var btn=document.getElementById('car-olho');
    inp.type=_carSenhaVis?'text':'password';
    btn.innerHTML=_carSenhaVis?'&#128065;':'&#128274;';
}}
function _autenticarCAR(){{
    var usuario=(document.getElementById('car-usuario').value||'').trim();
    var senha=document.getElementById('car-senha').value||'';
    var erroEl=document.getElementById('car-erro');
    if(!usuario||!senha){{erroEl.textContent='⚠ Informe usuário e senha.';erroEl.style.display='block';return;}}
    erroEl.style.display='none';
    var authBtn=document.getElementById('car-btn-auth');
    if(authBtn){{authBtn.disabled=true;authBtn.textContent='Autenticando...';}}
    function _resetAuth(){{if(authBtn){{authBtn.disabled=false;authBtn.textContent='Autenticar';}}}}
    var body=new URLSearchParams({{username:usuario,password:senha,client:'referer',
        referer:'https://portal1.snirh.gov.br/server',expiration:'120',f:'json'}});
    fetch('https://portal1.snirh.gov.br/ana/sharing/rest/generateToken',{{
        method:'POST',
        headers:{{'Content-Type':'application/x-www-form-urlencoded'}},
        body:body.toString()
    }})
    .then(function(r){{return r.json();}})
    .then(function(res){{
        _resetAuth();
        if(!res.token){{
            var msg=((res.error||{{}}).message)||'Usuário ou senha incorretos.';
            erroEl.textContent='⚠ '+msg;erroEl.style.display='block';
            document.getElementById('car-senha').value='';return;
        }}
        _fecharCarModal();
        _carregarCamadaCAR(res.token);
    }})
    .catch(function(err){{_resetAuth();erroEl.textContent='⚠ Erro de conexão: '+(err.message||err);erroEl.style.display='block';}});
}}
function _carregarCamadaCAR(token){{
    if(window._carLayerAdicionada)return;
    window._carLayerAdicionada=true;
    var carLayer=L.arcgisLayer(
        'https://portal1.snirh.gov.br/server/rest/services/SFI/car_dominio_privado_v2/MapServer',
        {{layers:[0],format:'png32',transparent:true,opacity:0.8,token:token,pane:'anaPane'}}
    );
    carLayer.addTo(map);window._carLayer=carLayer;
    _registrarOverlayWMS('🔒 CAR Domínio Privado (LGPD)',carLayer);
    registrarServicoLegenda('CAR Domínio Privado (LGPD)',
        'https://portal1.snirh.gov.br/server/rest/services/SFI/car_dominio_privado_v2/MapServer',
        '#c0392b',token);
    window._wmsServicos['CAR Domínio Privado (LGPD)']={{url:'https://portal1.snirh.gov.br/server/rest/services/SFI/car_dominio_privado_v2/MapServer',layerIds:[0],token:token}};
    var carBtn=document.getElementById('btn-car');
    if(carBtn&&carBtn.parentNode)carBtn.parentNode.removeChild(carBtn);
}}

// ── adicionarCamadasANA — instancia e registra WMS da ANA (t=400ms) ──────────
function adicionarCamadasANA(){{
    var url_uam  ='https://portal1.snirh.gov.br/server/rest/services/SFI/Unidades_Automonitoramento_UGRH_MRS/MapServer';
    var url_obrig='https://portal1.snirh.gov.br/server/rest/services/SFI/Obrigatoriedade_Automonitoramento_DW_v5/MapServer';
    var url_cnarh='https://portal1.snirh.gov.br/server/rest/services/SFI/Interfer%C3%AAncias_CNARH/MapServer';
    var uamLayer  =L.arcgisLayer(url_uam,  {{layers:[0],format:'png32',transparent:true,opacity:0.75,pane:'anaPane'}});
    var obrigLayer=L.arcgisLayer(url_obrig,{{layers:[0],format:'png32',transparent:true,opacity:0.75,pane:'anaPane'}});
    var cnarhLayer=L.arcgisLayer(url_cnarh,{{layers:[0],format:'png32',transparent:true,opacity:0.75,pane:'anaPane'}});
    _registrarOverlayWMS('UAM – Unidades de Automonitoramento',uamLayer);
    _registrarOverlayWMS('Obrigatoriedade de Automonitoramento',obrigLayer);
    _registrarOverlayWMS('Interferências CNARH Federal',cnarhLayer);
    _criarPainelWebservices();
    window._esriLayers={{uam:uamLayer,obrig:obrigLayer,cnarh:cnarhLayer}};
    registrarServicoLegenda('UAM – Unidades de Automonitoramento',url_uam,'#2980b9',null);
    registrarServicoLegenda('Obrigatoriedade de Automonitoramento',url_obrig,'#8e44ad',null);
    registrarServicoLegenda('Interferências CNARH Federal',url_cnarh,'#16a085',null);
    setTimeout(function(){{_atualizarPainelCamadasCadastro();}},150);
}}

// ── adicionarMarcadores — exibe medidores e captações (t=700ms) ───────────────
function adicionarMarcadores(){{
    var medStr  =(window._pendMed  ||'').trim();
    var obrigStr=(window._pendObrig||'').trim();
    if(medStr)exibirMedidores(medStr);
    if(obrigStr){{
        try{{var _obj=JSON.parse(obrigStr);if(_obj.features&&_obj.features.length>0)exibirObrigatorias(obrigStr);}}
        catch(e){{}}
    }}
    setTimeout(function(){{map.invalidateSize();}},100);
}}

// ── Timers de inicialização movidos para _doInit() ────────────────────────────
// standalone ref: janela_graficos_medidor.py L2755-2760
// Os timers adicionarMarcadores(400ms) e adicionarCamadasANA(700ms) agora são
// disparados dentro de _doInit(), que só é chamado quando o container tem
// tamanho real — eliminando a race condition com st.tabs() no Streamlit.
</script>
</body></html>"""
    return _sanitize_html_scripts(_raw_html)


_LABELS_15MIN = {
    "hora":    "Hora",
    "vazao":   "Vazão (m³/s)",
    "consumo": "Consumo acum. (m³)",
    "duracao": "Duração (s)",
}

_MESES_ABREV = [
    "", "Jan", "Fev", "Mar", "Abr", "Mai", "Jun",
    "Jul", "Ago", "Set", "Out", "Nov", "Dez",
]

# Paleta de cores para séries múltiplas (Por interferência)
_PALETTE = [
    "#1351B4", "#168821", "#E52207", "#F2B705",
    "#8E44AD", "#00A6A6", "#E67E22", "#2E86DE",
    "#C0392B", "#27AE60", "#D35400", "#7D3C98",
    "#117A65", "#B7950B", "#566573", "#FF6B6B",
]

try:
    dados_mes = _dados_mensais(tuple(ids_sel), mes_sel, ano_sel)
    df_anual  = _dados_anuais(tuple(ids_sel), ano_sel)
except Exception as exc:
    st.error(f"Erro ao carregar dados de consumo: {exc}")
    dados_mes = []
    df_anual  = pd.DataFrame(columns=["mes", "consumo", "intervencao_id"])

consumo_por_dia: dict[int, float] = {}
for _dm in dados_mes:
    consumo_por_dia[_dm["data"].day] = (
        consumo_por_dia.get(_dm["data"].day, 0.0) + _dm["consumo"]
    )


def _anomalias_por_dia(dados_diarios: list[dict]) -> set[int]:
    dias: set[int] = set()
    for _dm in dados_diarios:
        if _validar_consumo_diario(_dm.get("consumo"), _dm.get("vn")).get("is_anomalia"):
            dias.add(_dm["data"].day)
    return dias


anomalias_dia_mes = _anomalias_por_dia(dados_mes)
vazao_nominal_por_id: dict[int, float] = {
    int(d["id"]): _float_or_zero(d.get("vazao"))
    for d in dados_sel
    if d.get("id") is not None
}
rotulo_por_id: dict[int, str] = {
    int(d["id"]): str(d.get("rotulo") or f"Medidor {d['id']}")
    for d in dados_sel
    if d.get("id") is not None
}
cor_por_id: dict[int, str] = {
    int(id_m): _PALETTE[i % len(_PALETTE)]
    for i, id_m in enumerate(sorted(ids_sel))
}


def _valores_unicos_dados(campo: str) -> list[str]:
    vals: list[str] = []
    for d in dados_sel:
        val = str(d.get(campo) or "").strip()
        if val and val not in vals and val not in ("—", "Não informado", "TESTE"):
            vals.append(val)
    return vals


def _ctx_cnarh_interf() -> tuple[str, str]:
    cnarhs = _valores_unicos_dados("cnarh")
    interfs = _valores_unicos_dados("cod_interf")
    cnarh_txt = cnarhs[0] if len(cnarhs) == 1 else "múltiplos"
    interf_txt = interfs[0] if len(interfs) == 1 else "múltiplas"
    return cnarh_txt, interf_txt


def _prefixo_cnarh_interf() -> str:
    cnarhs = _valores_unicos_dados("cnarh")
    interfs = _valores_unicos_dados("cod_interf")
    cn = cnarhs[0] if len(cnarhs) == 1 else "MULTIPLOS_CNARH"
    it = interfs[0] if len(interfs) == 1 else "MULTIPLAS_INTERFERENCIAS"
    return f"{_nome_arquivo_seguro(cn)}_{_nome_arquivo_seguro(it)}"


def _titulo_grafico(base: str, ano: int, mes: int | None = None) -> str:
    cnarh_txt, interf_txt = _ctx_cnarh_interf()
    periodo = f"{_MESES_BR[mes]}/{ano}" if mes else str(ano)
    return f"{base} - CNARH {cnarh_txt} | Interferência {interf_txt} - {periodo}"


def _nome_excel_grafico(tipo: str, ano: int, mes: int | None = None) -> str:
    agora = datetime.now().strftime("%d%m%Y_%H%M")
    prefixo = _prefixo_cnarh_interf()
    if mes:
        periodo = f"{_slug_nome_arquivo(_MESES_BR[mes])}{ano}"
        return f"{prefixo}_{tipo}_{periodo}_{agora}"
    return f"{prefixo}_{tipo}_{ano}_{agora}"


def _outorgado_mensal(mes: int) -> float | None:
    if not _vols_out or mes < 1 or mes > 12:
        return None
    valor = _vols_out[mes - 1]
    return float(valor) if valor is not None else None


def _outorgado_diario(mes: int, ano: int) -> float | None:
    mensal = _outorgado_mensal(mes)
    if not mensal or mensal <= 0:
        return None
    return mensal / calendar.monthrange(ano, mes)[1]


def _render_resumo_dia(
    data_d: date,
    consumo: float | None,
    mostrar_outorgado_mensal: bool = False,
) -> None:
    cons_txt = (
        f"Consumo medido: <b>{fmt_br(consumo)} m³</b>"
        if consumo is not None else "sem registro neste dia"
    )
    partes = [f"**{data_d.strftime('%d/%m/%Y')}** — {cons_txt}"]
    if mostrar_outorgado_mensal:
        out_mes = _outorgado_mensal(data_d.month)
        out_txt = (
            f"<span style='color:#dc3545;font-weight:700'>Outorgado mensal: "
            f"{fmt_br(out_mes)} m³</span>"
            if out_mes is not None else
            "<span style='color:#dc3545;font-weight:700'>Outorgado mensal: não cadastrado</span>"
        )
        partes.append(out_txt)
    st.markdown(
        " &nbsp;|&nbsp; ".join(partes),
        unsafe_allow_html=True,
    )


def _nome_arquivo_seguro(nome: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", nome).strip("_") or "grafico"


def _plotly_config(nome: str) -> dict:
    return {
        "displayModeBar": True,
        "displaylogo": False,
        "toImageButtonOptions": {
            "format": "png",
            "filename": _nome_arquivo_seguro(nome),
            "height": 720,
            "width": 1280,
            "scale": 2,
        },
    }


def _render_controle_colunas(fig: go.Figure, key: str) -> None:
    colunas: list = []
    for tr in fig.data:
        raw_x = getattr(tr, "x", None)
        xs = list(raw_x) if raw_x is not None else []
        for x in xs:
            if x not in colunas:
                colunas.append(x)

    if len(colunas) <= 1:
        return

    state_key = f"graf.ctrl.{key}.colunas"
    if state_key in st.session_state:
        atuais = [c for c in st.session_state[state_key] if c in colunas]
        st.session_state[state_key] = atuais or colunas

    st.markdown(
        """<style>
.st-key-controle_colunas[data-testid="stExpander"],
.st-key-controle_colunas[data-testid="stExpander"] summary,
.st-key-controle_colunas[data-testid="stExpander"] summary:hover {
    background:var(--ana-primary-light)!important;
}
</style>""",
        unsafe_allow_html=True,
    )
    with st.expander("Controle de Colunas", expanded=False, key="controle_colunas"):
        if st.button("Restaurar todas", key=f"{state_key}.restore"):
            st.session_state[state_key] = colunas
            st.rerun()
        kwargs_default = {} if state_key in st.session_state else {"default": colunas}
        selecionadas = st.multiselect(
            "Colunas visíveis",
            options=colunas,
            key=state_key,
            **kwargs_default,
        )

    for tr in fig.data:
        raw_x = getattr(tr, "x", None)
        raw_y = getattr(tr, "y", None)
        xs = list(raw_x) if raw_x is not None else []
        ys = list(raw_y) if raw_y is not None else []
        filtrados = [(x, y) for x, y in zip(xs, ys) if x in selecionadas]
        tr.x = [x for x, _ in filtrados]
        tr.y = [y for _, y in filtrados]


def _excel_grafico_bytes(fig: go.Figure, titulo: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    categorias: list = []
    series: dict[str, dict] = {}
    for tr in fig.data:
        nome = str(getattr(tr, "name", "") or "Série")
        raw_x = getattr(tr, "x", None)
        raw_y = getattr(tr, "y", None)
        xs = list(raw_x) if raw_x is not None else []
        ys = list(raw_y) if raw_y is not None else []
        mapa = {}
        for x, y in zip(xs, ys):
            if x not in categorias:
                categorias.append(x)
            mapa[x] = y
        series[nome] = mapa

    wb = Workbook()
    ws = wb.active
    ws.title = "Dados do gráfico"
    ws["A1"] = titulo
    ws["A1"].font = Font(bold=True, size=12, color="175CC3")
    headers = ["Categoria"] + list(series.keys())
    ws.append(headers)
    for cell in ws[2]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="175CC3")
    for cat in categorias:
        ws.append([cat] + [series[n].get(cat, None) for n in series])

    for col_cells in ws.columns:
        width = min(max(len(str(c.value or "")) for c in col_cells) + 2, 42)
        ws.column_dimensions[col_cells[0].column_letter].width = width

    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _render_exportacoes_grafico(
    fig: go.Figure,
    titulo: str,
    arquivo_base: str,
    key: str,
) -> None:
    st.download_button(
        "Exportar Excel",
        data=_excel_grafico_bytes(fig, titulo),
        file_name=f"{_nome_arquivo_seguro(arquivo_base)}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"graf.xls.{key}",
    )


def _total_real_mes_corrigido(ids_s: list[int], ano: int, mes: int) -> dict:
    dias_no_mes = calendar.monthrange(ano, mes)[1]
    total_bruto = 0.0
    total_corrigido = 0.0
    dias_ajustados: set[int] = set()
    dias_com_dados: set[int] = set()

    for dia in range(1, dias_no_mes + 1):
        data_d = date(ano, mes, dia)
        total_dia = 0.0
        teve_dado = False
        teve_anomalia = False
        for id_med in ids_s:
            df_15 = _leituras_15min(int(id_med), data_d)
            if df_15.empty:
                continue
            teve_dado = True
            total_bruto += float(df_15["consumo"].max() or 0.0) - float(df_15["consumo"].min() or 0.0)
            df_proc = _processar_outliers_15min(
                df_15, vazao_nominal_por_id.get(int(id_med), 0.0)
            )
            total_dia += float(df_proc["delta_corrigido"].sum())
            if bool(df_proc["anomalia"].any()):
                teve_anomalia = True
        if teve_dado:
            dias_com_dados.add(dia)
            total_corrigido += total_dia
        if teve_anomalia:
            dias_ajustados.add(dia)

    return {
        "total_bruto": total_bruto,
        "total_corrigido": total_corrigido,
        "dias_ajustados": len(dias_ajustados),
        "dias_com_dados": len(dias_com_dados),
        "anom_dias": dias_ajustados,
    }

# Mapeamento medidor → interferência e flag de múltiplas interferências
# standalone: eh_multipla_interferencia = len(codigos_interf) > 1
id_to_cod_interf: dict[int, str] = {
    d["id"]: str(d["cod_interf"])
    for d in dados_sel
    if d.get("cod_interf") and str(d["cod_interf"]) not in ("", "TESTE")
}
_cod_interfs_validas = set(id_to_cod_interf.values())
eh_multipla_interferencia = len(_cod_interfs_validas) > 1


def _render_metodologia_outliers(sfx: str) -> None:
    if not _os.path.exists(METODOLOGIA_OUTLIERS_PDF):
        st.caption("Documento de metodologia de outliers não encontrado no servidor.")
        return
    with open(METODOLOGIA_OUTLIERS_PDF, "rb") as _pdf_f:
        st.download_button(
            "Metodologia de Outliers (PDF)",
            data=_pdf_f.read(),
            file_name="metodologia_outliers_hidrometros.pdf",
            mime="application/pdf",
            key=f"metodologia_outliers_{_det_refresh_ver}_{sfx}",
        )


def _render_expurgo_virtual_15min(
    id_med: int,
    data_d: date,
    sfx: str,
    df_proc: pd.DataFrame,
) -> None:
    if df_proc.empty:
        return

    df_anom = df_proc[df_proc["anomalia"].astype(bool)].copy()
    with st.expander("Expurgo virtual de anomalias nas leituras de 15 min", expanded=False):
        st.caption(
            "A correção de anomalias é apenas virtual: nenhum registro é excluído "
            "ou alterado no banco de dados. O consumo real exibido usa o incremento "
            "corrigido calculado a partir da vazão e da duração da leitura."
        )
        if df_anom.empty:
            st.info("Nenhuma leitura precisou de expurgo virtual neste dia.")
            return

        df_anom["data_fmt"] = pd.to_datetime(df_anom["data"]).dt.strftime("%d/%m/%Y %H:%M")
        df_exp = df_anom[[
            "id", "data_fmt", "vazao", "consumo", "delta_original",
            "delta_corrigido", "consumo_corrigido", "duracao", "metodo_outlier",
        ]].rename(columns={
            "id": "ID",
            "data_fmt": "Data/Hora",
            "vazao": "Vazão (m³/s)",
            "consumo": "Consumo bruto acumulado (m³)",
            "delta_original": "Incremento bruto (m³)",
            "delta_corrigido": "Incremento corrigido (m³)",
            "consumo_corrigido": "Consumo corrigido acumulado (m³)",
            "duracao": "Duração (s)",
            "metodo_outlier": "Método",
        })
        st.dataframe(
            df_exp,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Vazão (m³/s)": st.column_config.NumberColumn(format="%.6f"),
                "Consumo bruto acumulado (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Incremento bruto (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Incremento corrigido (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Consumo corrigido acumulado (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Duração (s)": st.column_config.NumberColumn(format="%.0f"),
            },
        )
        st.download_button(
            "Baixar relatório CSV do expurgo virtual",
            data=_csv_backup_15min(df_anom),
            file_name=f"expurgo_virtual_15min_{id_med}_{data_d:%Y%m%d}.csv",
            mime="text/csv",
            key=f"expurgo_virtual_bk_{sfx}",
        )


def _render_15min_section(id_med: int, data_d: date, sfx: str) -> None:
    """Leituras de 15 min + editor opcional (role edicao).
    standalone: JanelaMonitoramentoDetalhes.preencher_grid_15min
    """
    st.markdown(
        f"<div class='section-title'>Leituras de 15 min — "
        f"{data_d.strftime('%d/%m/%Y')}</div>",
        unsafe_allow_html=True,
    )
    df_15 = _leituras_15min(id_med, data_d)
    if df_15.empty:
        st.info("Sem leituras de 15 min para esta data.")
        return

    vazao_nominal = vazao_nominal_por_id.get(int(id_med), 0.0)
    df_proc = _processar_outliers_15min(df_15, vazao_nominal)
    total_corrigido = (
        float(df_proc["delta_corrigido"].sum())
        if "delta_corrigido" in df_proc.columns else 0.0
    )
    qtd_anom = (
        int(df_proc["anomalia"].sum())
        if "anomalia" in df_proc.columns else 0
    )

    cols_exib   = ["hora", "vazao", "consumo", "duracao"]
    modo_edicao = st.session_state.get("monit.modo_edicao", False)

    col_met, col_sum = st.columns([2, 5])
    with col_met:
        _render_metodologia_outliers(sfx)
    with col_sum:
        if qtd_anom:
            st.warning(
                f"{qtd_anom} leitura(s) com anomalia/outlier. "
                f"Total corrigido estimado: {fmt_br(total_corrigido)} m³."
            )
        else:
            st.success(
                f"Nenhuma anomalia detectada. Total do dia pelas leituras: "
                f"{fmt_br(total_corrigido)} m³."
            )

    # Botão edição — standalone: btn_modo_edicao.hide() para perfil de leitura
    if st.session_state.get("auth.can_write"):
        col_ed, _ = st.columns([2, 5])
        with col_ed:
            if not modo_edicao:
                if st.button("Habilitar Edição", key=f"btn_hab_{sfx}"):
                    st.session_state["monit.modo_edicao"] = True
                    st.rerun()
            else:
                if st.button("Parar Edição", key=f"btn_par_{sfx}", type="secondary"):
                    st.session_state["monit.modo_edicao"] = False
                    _leituras_15min.clear()
                    st.rerun()

    if st.session_state.get("auth.can_write") and modo_edicao:
        st.info("Edite os valores diretamente na tabela. Clique em **Salvar alterações** para confirmar.")
        df_edit = df_15[cols_exib].copy().rename(columns=_LABELS_15MIN)
        edited  = st.data_editor(
            df_edit,
            use_container_width=True,
            hide_index=True,
            key=f"editor_15min_{sfx}",
            num_rows="fixed",
            column_config={
                "Hora":               st.column_config.TextColumn(disabled=True),
                "Vazão (m³/s)":       st.column_config.NumberColumn(format="%.6f", step=0.000001),
                "Consumo acum. (m³)": st.column_config.NumberColumn(format="%.4f", step=0.0001),
                "Duração (s)":        st.column_config.NumberColumn(format="%.0f",  step=1),
            },
        )
        if st.button("Salvar alterações", type="primary", key=f"btn_salvar_{sfx}"):
            editado_df = edited.rename(columns={v: k for k, v in _LABELS_15MIN.items()})
            ids_orig   = df_15["id"].tolist()
            erros = 0
            with get_conn(write=True) as conn:
                with conn.cursor() as cur:
                    for i, row in editado_df.iterrows():
                        try:
                            cur.execute(
                                _SQL_15MIN_UPDATE,
                                (row["vazao"], row["consumo"], row["duracao"], ids_orig[i]),
                            )
                        except Exception:
                            erros += 1
                    if erros == 0:
                        registrar_auditoria_conn(
                            conn,
                            "EDICAO_TELEMETRIA_15MIN",
                            objeto=str(sfx),
                            detalhe=f"{len(ids_orig)} leituras atualizadas",
                        )
            if erros == 0:
                st.success("Alterações salvas com sucesso.")
                _leituras_15min.clear()
                _dados_mensais.clear()
                _dados_anuais.clear()
                _dados_diarios_por_id.clear()
                st.rerun()
            else:
                st.error(f"{erros} linha(s) não puderam ser salvas.")
    else:
        df_view = df_proc[[
            "hora", "vazao", "consumo", "delta_corrigido", "consumo_corrigido",
            "duracao", "anomalia", "metodo_outlier",
        ]].copy()
        df_view["Status"] = df_view["anomalia"].map(
            lambda v: "Anomalia/outlier" if bool(v) else "OK"
        )
        df_view = df_view.rename(columns={
            "hora": "Hora",
            "vazao": "Vazão (m³/s)",
            "consumo": "Consumo acum. (m³)",
            "delta_corrigido": "Incremento exibido (m³)",
            "consumo_corrigido": "Consumo corrigido (m³)",
            "duracao": "Duração (s)",
            "metodo_outlier": "Método",
        }).drop(columns=["anomalia"])

        def _style_15(row):
            if row.get("Status") == "Anomalia/outlier":
                return ["background-color:#fff3cd;color:#856404;"] * len(row)
            return [""] * len(row)

        st.dataframe(
            df_view.style.apply(_style_15, axis=1),
            use_container_width=True,
            hide_index=True,
            column_config={
                "Hora":               st.column_config.TextColumn(),
                "Vazão (m³/s)":       st.column_config.NumberColumn(format="%.6f"),
                "Consumo acum. (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Incremento exibido (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Consumo corrigido (m³)": st.column_config.NumberColumn(format="%.4f"),
                "Duração (s)":        st.column_config.NumberColumn(format="%.0f"),
            },
        )
    _render_expurgo_virtual_15min(id_med, data_d, sfx, df_proc)
    st.caption(f"{len(df_15)} leituras · {data_d.strftime('%d/%m/%Y')}")


def _render_15min_todos(
    ids_s: list[int],
    dados_s: list[dict],
    data_d: date,
    sfx: str,
) -> None:
    """
    Renderiza leituras de 15 min para todos os medidores selecionados.
    standalone: JanelaMonitoramentoDetalhes.atualizar_dados_15min (3 casos)

    Caso A — múltiplas interferências: expander por grupo de interferência
    Caso B — múltiplos medidores, mesma interferência: expander por medidor
    Caso C — medidor único: grade direta
    """
    # Caso C
    if len(ids_s) == 1:
        _render_15min_section(ids_s[0], data_d, sfx)
        return

    # Caso A
    if eh_multipla_interferencia:
        grupos: dict[str, list[dict]] = {}
        for _d in dados_s:
            _cod = str(_d.get("cod_interf", ""))
            grupos.setdefault(_cod, []).append(_d)

        for _cod_interf, _meds in sorted(grupos.items()):
            with st.expander(f"Interferência {_cod_interf}", expanded=True):
                for _i, _d in enumerate(_meds):
                    st.markdown(f"**{_d['rotulo']}**")
                    _render_15min_section(_d["id"], data_d, f"{sfx}_{_cod_interf}_{_i}")
        return

    # Caso B — múltiplos medidores, mesma interferência
    for _i, _d in enumerate(dados_s):
        with st.expander(_d["rotulo"], expanded=(_i == 0)):
            _render_15min_section(_d["id"], data_d, f"{sfx}_{_i}")


def _render_calendario(
    ano: int,
    mes: int,
    cpd: dict,
    kpfx: str,
    anom_dias: set[int] | None = None,
) -> None:
    """Grid de botões do calendário mensal.
    standalone: JanelaMonitoramentoDetalhes.preencher_calendario
    Clique num dia → grava monit.data_sel e faz rerun.
    """
    st.markdown(
        f"<div class='section-title'>Calendário — {_MESES_BR[mes]} / {ano}</div>",
        unsafe_allow_html=True,
    )
    st.caption("Clique em um dia para ver as leituras de 15 min.")
    anom_dias = anom_dias or set()
    calc_key = f"calc_real_mes_{kpfx}_{ano}_{mes}_{'_'.join(map(str, ids_sel))}"
    calc_state_key = f"monit.calc_real.{ano}.{mes}.{','.join(map(str, ids_sel))}"
    if anom_dias:
        st.caption("* Dia com anomalia/outlier detectado pela regra de vazão nominal.")

    st.markdown(
        f"""
        <style>
        .st-key-{calc_key} button,
        .st-key-{calc_key} button[kind],
        .st-key-{calc_key} button[data-testid*="baseButton"] {{
            background:#556B2F !important;
            background-color:#556B2F !important;
            background-image:none !important;
            color:#ffffff !important;
            border:1px solid #4A5D23 !important;
            font-weight:700 !important;
            box-shadow:none !important;
        }}
        .st-key-{calc_key} button:hover,
        .st-key-{calc_key} button[kind]:hover,
        .st-key-{calc_key} button[data-testid*="baseButton"]:hover {{
            background:#465728 !important;
            background-color:#465728 !important;
            background-image:none !important;
            border-color:#3B4A1F !important;
            color:#ffffff !important;
        }}
        .st-key-{calc_key} button p {{
            color:#ffffff !important;
            font-weight:700 !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )
    if st.button("Calcular total real do mês", key=calc_key, type="primary"):
        with st.spinner("Calculando total real do mês a partir das leituras de 15 min..."):
            st.session_state[calc_state_key] = _total_real_mes_corrigido(
                ids_sel, ano, mes
            )
            st.rerun()

    calc_res = st.session_state.get(calc_state_key)
    if calc_res:
        anom_dias = set(anom_dias) | set(calc_res.get("anom_dias", set()))
        total_bruto_mes = sum(float(v or 0.0) for v in cpd.values())
        volume_txt = (
            f"Volume: {fmt_br(total_bruto_mes)} m³ "
            f"(corrigido: {fmt_br(calc_res['total_corrigido'])} m³) | "
            f"{calc_res['dias_ajustados']} dia(s) ajustado(s)"
        )
        tooltip = (
            f"Volume original: {fmt_br(total_bruto_mes)} m³\n"
            f"Volume corrigido: {fmt_br(calc_res['total_corrigido'])} m³\n"
            f"Dias com dados: {calc_res['dias_com_dados']}\n"
            f"Dias ajustados: {calc_res['dias_ajustados']}"
        )
        tooltip_attr = tooltip.replace('"', "&quot;").replace("\n", "&#10;")
        st.markdown(
            f"""
            <div title="{tooltip_attr}"
                 style="display:inline-block;margin:.35rem 0 .6rem 0;padding:.45rem .7rem;
                        border:1px solid #ffc107;border-radius:6px;background:#fff3cd;
                        color:#856404;font-weight:700;font-size:.92rem;">
                {volume_txt}
            </div>
            """,
            unsafe_allow_html=True,
        )

    if anom_dias:
        css_anom = "\n".join(
            f"""
            .st-key-{kpfx}_{ano}_{mes}_{dia} button {{
                border:2px solid #ffc107 !important;
                background-color:#fff3cd !important;
                color:#856404 !important;
                font-weight:700 !important;
            }}
            .st-key-{kpfx}_{ano}_{mes}_{dia} button:hover {{
                border:2px solid #ff9800 !important;
                background-color:#ffe8a1 !important;
                color:#6b5200 !important;
            }}
            """
            for dia in sorted(anom_dias)
        )
        st.markdown(f"<style>{css_anom}</style>", unsafe_allow_html=True)

    dias_no_mes         = calendar.monthrange(ano, mes)[1]
    primeiro_dia_semana = calendar.weekday(ano, mes, 1)  # 0 = seg

    hdr = st.columns(7)
    for i, ds in enumerate(["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]):
        hdr[i].markdown(
            f"<div style='text-align:center;font-size:.7rem;"
            f"font-weight:700;color:var(--ana-muted)'>{ds}</div>",
            unsafe_allow_html=True,
        )

    dia_atual   = 1
    num_semanas = ((primeiro_dia_semana + dias_no_mes - 1) // 7) + 1
    for sem in range(num_semanas):
        cols = st.columns(7)
        for ci in range(7):
            pos = sem * 7 + ci
            if pos < primeiro_dia_semana or dia_atual > dias_no_mes:
                cols[ci].empty()
            else:
                consumo   = cpd.get(dia_atual, None)
                data_this = date(ano, mes, dia_atual)
                sel_flag  = (st.session_state.get("monit.data_sel") == data_this)
                marca_anom = " *" if dia_atual in anom_dias else ""
                label_btn = (
                    f"{dia_atual}{marca_anom}\n"
                    f"{fmt_br(consumo) if consumo is not None else '—'}"
                )
                if cols[ci].button(
                    label_btn,
                    key=f"{kpfx}_{ano}_{mes}_{dia_atual}",
                    use_container_width=True,
                    type="primary" if sel_flag else "secondary",
                ):
                    st.session_state["monit.data_sel"] = data_this
                    st.session_state["monit.data_src"] = kpfx
                    st.rerun()
                dia_atual += 1

    out_mes = _outorgado_mensal(mes)
    out_txt = (
        f"Outorgado mensal: {fmt_br(out_mes)} m³/mês"
        if out_mes is not None else
        "Outorgado mensal: não cadastrado"
    )
    st.markdown(
        f"""
        <div style="margin:.65rem 0 .2rem 0;padding:.45rem .65rem;
                    border-left:4px solid #dc3545;background:#fff5f5;
                    color:#dc3545;font-weight:700;border-radius:4px;">
            {out_txt}
        </div>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Aba 1 — Consumo Mensal
# standalone: JanelaGraficosMedidor.tab_mensal — barras anuais
# Clique na barra → calendário do mês; clique no dia → leituras 15 min
# ---------------------------------------------------------------------------
if _aba_det == "Consumo Mensal":
    # Seletor de ano — on_change garante que a escrita cruzada em sel_ano_diario
    # ocorra antes do próximo render, evitando StreamlitAPIException.
    def _on_ano_mensal() -> None:
        v = st.session_state["sel_ano_mensal"]
        st.session_state["monit.ano_sel"]  = v
        st.session_state["sel_ano_diario"] = v
        st.session_state["monit.data_sel"] = None
        st.session_state["monit.data_src"] = None
        st.session_state["monit.export_visible"] = False
        st.session_state["monit.export_diario_mes"] = None
        st.session_state["monit.export_diario_ano"] = None

    _anos_disp_m = list(range(2018, date.today().year + 2))
    _idx_ano_m   = _anos_disp_m.index(ano_sel) if ano_sel in _anos_disp_m else len(_anos_disp_m) - 1

    _col_ano_m, _col_vazio_m = st.columns([2, 5])
    with _col_ano_m:
        st.selectbox(
            "Ano",
            options=_anos_disp_m,
            index=_idx_ano_m,
            key="sel_ano_mensal",
            on_change=_on_ano_mensal,
        )

    # Volume outorgado — soma todas as interferências selecionadas
    # standalone: JanelaGraficosMedidor.get_volumes_outorgados + atualizar_grafico_mensal
    _vols_out = _vol_outorgado_anual(tuple(sorted(_cod_interfs_validas)))

    if df_anual.empty:
        st.info("Sem dados de consumo para o ano selecionado.")
    elif eh_multipla_interferencia:
        # Radio em vez de tabs aninhadas: on_select="rerun" não propaga
        # corretamente dentro de st.tabs() aninhados.
        _modo_m = st.radio(
            "Visualização mensal",
            ["Totalizado", "Por interferência"],
            horizontal=True,
            key="rad_mensal_modo",
            label_visibility="collapsed",
        )

        if _modo_m == "Totalizado":
            df_tot_m = df_anual.groupby("mes")["consumo"].sum().reset_index()
            y_tot    = [
                float(df_tot_m.loc[df_tot_m["mes"] == m, "consumo"].values[0])
                if m in df_tot_m["mes"].values else 0.0
                for m in range(1, 13)
            ]
            fig_tot = go.Figure()
            if len(ids_sel) > 1:
                for i_m, id_m in enumerate(sorted(df_anual["intervencao_id"].unique())):
                    id_m_int = int(id_m)
                    sub_m = df_anual[df_anual["intervencao_id"] == id_m].set_index("mes")
                    y_med = [
                        float(sub_m.loc[m, "consumo"]) if m in sub_m.index else 0.0
                        for m in range(1, 13)
                    ]
                    nome_m = rotulo_por_id.get(id_m_int, f"Medidor {id_m_int}")
                    cor_m = cor_por_id.get(id_m_int, _PALETTE[i_m % len(_PALETTE)])
                    fig_tot.add_trace(go.Bar(
                        x=_MESES_ABREV[1:], y=y_med,
                        name=nome_m,
                        marker_color=cor_m,
                        hovertemplate=f"{nome_m} — %{{x}}: %{{y:,.2f}} m³<extra></extra>",
                    ))
            else:
                fig_tot.add_trace(go.Bar(
                    x=_MESES_ABREV[1:], y=y_tot,
                    name="Total",
                    marker_color="#1351B4",
                    hovertemplate="%{x}: %{y:,.2f} m³<extra></extra>",
                ))
            if _vols_out:
                fig_tot.add_trace(go.Scatter(
                    x=_MESES_ABREV[1:], y=_vols_out,
                    name="Volume Outorgado",
                    mode="lines+markers",
                    line=dict(color="#E52207", width=2),
                    marker=dict(size=6, color="#E52207"),
                    hovertemplate="Vol. Outorgado — %{x}: %{y:,.2f} m³<extra></extra>",
                ))
            fig_tot.update_layout(
                title=_titulo_grafico("Consumo Mensal", ano_sel),
                barmode="stack",
                xaxis_title="Mês", yaxis_title="Volume (m³)",
                height=340, margin={"t": 40, "b": 30, "l": 10, "r": 10},
                paper_bgcolor="white", plot_bgcolor="white",
                yaxis={"gridcolor": "#EFF4FC"},
                showlegend=True,
                legend={"font": {"size": 10}},
                font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
            )
            st.caption("Clique numa barra para abrir o calendário do mês.")
            _gkey_mt = f"mensal_tot_{_det_refresh_ver}"
            _render_controle_colunas(fig_tot, _gkey_mt)
            _render_exportacoes_grafico(
                fig_tot,
                _titulo_grafico("Consumo Mensal", ano_sel),
                _nome_excel_grafico("consumo_mensal", ano_sel),
                _gkey_mt,
            )
            ev_mt = st.plotly_chart(fig_tot, use_container_width=True,
                                    on_select="rerun", key=f"graf_mensal_tot_{_det_refresh_ver}",
                                    config=_plotly_config("consumo_mensal_totalizado"))

            cal_mes_mt: int | None = None
            if ev_mt.selection and ev_mt.selection.points:
                cx = ev_mt.selection.points[0].get("x")
                if cx in _MESES_ABREV[1:]:
                    cal_mes_mt = _MESES_ABREV.index(cx)
                    st.session_state["monit.export_visible"] = True
                    st.session_state["monit.export_diario_mes"] = cal_mes_mt
                    st.session_state["monit.export_diario_ano"] = ano_sel

            if cal_mes_mt:
                dados_cal_mt = _dados_mensais(tuple(ids_sel), cal_mes_mt, ano_sel)
                cpd_mt: dict[int, float] = {}
                for _dc in dados_cal_mt:
                    cpd_mt[_dc["data"].day] = cpd_mt.get(_dc["data"].day, 0.0) + _dc["consumo"]
                _render_calendario(
                    ano_sel, cal_mes_mt, cpd_mt, "cal_mt",
                    _anomalias_por_dia(dados_cal_mt),
                )
                data_mt = st.session_state.get("monit.data_sel")
                data_src_mt = st.session_state.get("monit.data_src")
                if data_mt and data_mt.month == cal_mes_mt and data_mt.year == ano_sel:
                    cons_mt = cpd_mt.get(data_mt.day)
                    _render_resumo_dia(data_mt, cons_mt)
                    if data_src_mt == "cal_mt":
                        _render_15min_todos(ids_sel, dados_sel, data_mt, "mensal_tot")

        else:  # Por interferência
            df_ai = df_anual.copy()
            df_ai["cod_interf"] = df_ai["intervencao_id"].map(id_to_cod_interf)
            df_ai = df_ai.dropna(subset=["cod_interf"])
            df_gi = (
                df_ai.groupby(["cod_interf", "mes"])["consumo"]
                .sum().reset_index()
            )
            cods_ord = sorted(df_gi["cod_interf"].unique())
            fig_int  = go.Figure()
            for i, cod in enumerate(cods_ord):
                sub = df_gi[df_gi["cod_interf"] == cod].set_index("mes")
                y_i = [
                    float(sub.loc[m, "consumo"]) if m in sub.index else 0.0
                    for m in range(1, 13)
                ]
                fig_int.add_trace(go.Bar(
                    x=_MESES_ABREV[1:], y=y_i,
                    name=f"Interf. {cod}",
                    marker_color=_PALETTE[i % len(_PALETTE)],
                    hovertemplate=f"Interf. {cod} — %{{x}}: %{{y:,.2f}} m³<extra></extra>",
                ))
            if _vols_out:
                fig_int.add_trace(go.Scatter(
                    x=_MESES_ABREV[1:], y=_vols_out,
                    name="Volume Outorgado",
                    mode="lines+markers",
                    line=dict(color="#E52207", width=2),
                    marker=dict(size=6, color="#E52207"),
                    hovertemplate="Vol. Outorgado — %{x}: %{y:,.2f} m³<extra></extra>",
                ))
            fig_int.update_layout(
                title=_titulo_grafico("Consumo Mensal", ano_sel),
                barmode="stack",
                xaxis_title="Mês", yaxis_title="Volume (m³)",
                height=340, margin={"t": 40, "b": 30, "l": 10, "r": 10},
                paper_bgcolor="white", plot_bgcolor="white",
                yaxis={"gridcolor": "#EFF4FC"},
                showlegend=True,
                legend={"font": {"size": 10}},
                font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
            )
            st.caption("Clique numa barra para abrir o calendário do mês.")
            _gkey_mi = f"mensal_int_{_det_refresh_ver}"
            _render_controle_colunas(fig_int, _gkey_mi)
            _render_exportacoes_grafico(
                fig_int,
                _titulo_grafico("Consumo Mensal", ano_sel),
                _nome_excel_grafico("consumo_mensal", ano_sel),
                _gkey_mi,
            )
            ev_mi = st.plotly_chart(fig_int, use_container_width=True,
                                    on_select="rerun", key=f"graf_mensal_int_{_det_refresh_ver}",
                                    config=_plotly_config("consumo_mensal_por_interferencia"))

            cal_mes_mi: int | None = None
            if ev_mi.selection and ev_mi.selection.points:
                cx = ev_mi.selection.points[0].get("x")
                if cx in _MESES_ABREV[1:]:
                    cal_mes_mi = _MESES_ABREV.index(cx)
                    st.session_state["monit.export_visible"] = True
                    st.session_state["monit.export_diario_mes"] = cal_mes_mi
                    st.session_state["monit.export_diario_ano"] = ano_sel

            if cal_mes_mi:
                dados_cal_mi = _dados_mensais(tuple(ids_sel), cal_mes_mi, ano_sel)
                cpd_mi: dict[int, float] = {}
                for _dc in dados_cal_mi:
                    cpd_mi[_dc["data"].day] = cpd_mi.get(_dc["data"].day, 0.0) + _dc["consumo"]
                _render_calendario(
                    ano_sel, cal_mes_mi, cpd_mi, "cal_mi",
                    _anomalias_por_dia(dados_cal_mi),
                )
                data_mi = st.session_state.get("monit.data_sel")
                data_src_mi = st.session_state.get("monit.data_src")
                if data_mi and data_mi.month == cal_mes_mi and data_mi.year == ano_sel:
                    cons_mi = cpd_mi.get(data_mi.day)
                    _render_resumo_dia(data_mi, cons_mi)
                    if data_src_mi == "cal_mi":
                        _render_15min_todos(ids_sel, dados_sel, data_mi, "mensal_int")
    else:
        # Seleção simples — gráfico único
        fig_mensal = go.Figure()
        for i_m, id_m in enumerate(sorted(df_anual["intervencao_id"].unique())):
            sub    = df_anual[df_anual["intervencao_id"] == id_m].set_index("mes")
            y_vals = [float(sub.loc[m, "consumo"]) if m in sub.index else 0.0
                      for m in range(1, 13)]
            id_m_int = int(id_m)
            cor_m = cor_por_id.get(id_m_int, _PALETTE[i_m % len(_PALETTE)])
            nome_m = rotulo_por_id.get(id_m_int, f"Medidor {id_m_int}")
            fig_mensal.add_trace(go.Bar(
                x=_MESES_ABREV[1:],
                y=y_vals,
                name=nome_m,
                marker_color=cor_m,
                hovertemplate=f"{nome_m} — %{{x}}: %{{y:,.2f}} m³<extra></extra>",
            ))
        if _vols_out:
            fig_mensal.add_trace(go.Scatter(
                x=_MESES_ABREV[1:], y=_vols_out,
                name="Volume Outorgado",
                mode="lines+markers",
                line=dict(color="#E52207", width=2),
                marker=dict(size=6, color="#E52207"),
                hovertemplate="Vol. Outorgado — %{x}: %{y:,.2f} m³<extra></extra>",
            ))
        fig_mensal.update_layout(
            title=_titulo_grafico("Consumo Mensal", ano_sel),
            barmode="stack",
            xaxis_title="Mês",
            yaxis_title="Volume (m³)",
            height=340,
            margin={"t": 40, "b": 30, "l": 10, "r": 10},
            paper_bgcolor="white",
            plot_bgcolor="white",
            yaxis={"gridcolor": "#EFF4FC"},
            showlegend=True,
            legend={"font": {"size": 10}},
            font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
        )
        st.caption("Clique numa barra para abrir o calendário do mês.")
        _gkey_m = f"mensal_{_det_refresh_ver}"
        _render_controle_colunas(fig_mensal, _gkey_m)
        _render_exportacoes_grafico(
            fig_mensal,
            _titulo_grafico("Consumo Mensal", ano_sel),
            _nome_excel_grafico("consumo_mensal", ano_sel),
            _gkey_m,
        )
        ev_m = st.plotly_chart(
            fig_mensal,
            use_container_width=True,
            on_select="rerun",
            key=f"graf_mensal_{_det_refresh_ver}",
            config=_plotly_config("consumo_mensal"),
        )

        cal_mes: int | None = None
        if ev_m.selection and ev_m.selection.points:
            cx = ev_m.selection.points[0].get("x")
            if cx in _MESES_ABREV[1:]:
                cal_mes = _MESES_ABREV.index(cx)
                st.session_state["monit.export_visible"] = True
                st.session_state["monit.export_diario_mes"] = cal_mes
                st.session_state["monit.export_diario_ano"] = ano_sel

        if cal_mes:
            dados_cal = _dados_mensais(tuple(ids_sel), cal_mes, ano_sel)
            cpd_cal: dict[int, float] = {}
            for _dc in dados_cal:
                cpd_cal[_dc["data"].day] = cpd_cal.get(_dc["data"].day, 0.0) + _dc["consumo"]

            _render_calendario(
                ano_sel, cal_mes, cpd_cal, "cal_m",
                _anomalias_por_dia(dados_cal),
            )

            data_sel_cal = st.session_state.get("monit.data_sel")
            data_src_cal = st.session_state.get("monit.data_src")
            if (data_sel_cal
                    and data_sel_cal.month == cal_mes
                    and data_sel_cal.year  == ano_sel):
                cons = cpd_cal.get(data_sel_cal.day)
                _render_resumo_dia(data_sel_cal, cons)
                if data_src_cal == "cal_m":
                    _render_15min_todos(ids_sel, dados_sel, data_sel_cal, "mensal")

# ---------------------------------------------------------------------------
# Aba 2 — Consumo Diário
# standalone: JanelaGraficosMedidor.tab_diario — barras do mês + linha outorgado
# Clique na barra → leituras 15 min inline
# ---------------------------------------------------------------------------
elif _aba_det == "Consumo Diário":
    # Seletores independentes de mês e ano — on_change evita escrita pós-render.
    st.markdown("""
    <style>
    div[data-testid="stHorizontalBlock"]:has(> div > div[data-testid="stSelectbox"]) label {
        font-size: .72rem; font-weight: 700; color: var(--ana-muted);
        text-transform: uppercase; letter-spacing: .06em;
    }
    </style>
    """, unsafe_allow_html=True)

    def _on_mes_diario() -> None:
        st.session_state["monit.mes_sel"] = st.session_state["sel_mes_diario"]
        st.session_state["monit.data_sel"] = None
        st.session_state["monit.data_src"] = None

    def _on_ano_diario() -> None:
        v = st.session_state["sel_ano_diario"]
        st.session_state["monit.ano_sel"]  = v
        st.session_state["sel_ano_mensal"] = v   # sel_ano_mensal ainda não renderizou neste run
        st.session_state["monit.data_sel"] = None
        st.session_state["monit.data_src"] = None

    _anos_disp = list(range(2018, date.today().year + 2))
    _idx_ano   = _anos_disp.index(ano_sel) if ano_sel in _anos_disp else len(_anos_disp) - 1

    _col_mes, _col_ano, _col_vazio = st.columns([3, 2, 2])
    with _col_mes:
        st.selectbox(
            "Mês",
            options=list(range(1, 13)),
            format_func=lambda m: _MESES_BR[m],
            index=mes_sel - 1,
            key="sel_mes_diario",
            on_change=_on_mes_diario,
        )
    with _col_ano:
        st.selectbox(
            "Ano",
            options=_anos_disp,
            index=_idx_ano,
            key="sel_ano_diario",
            on_change=_on_ano_diario,
        )

    if not dados_mes:
        st.info("Sem dados diários para o período selecionado.")
    elif eh_multipla_interferencia:
        # Radio em vez de tabs aninhadas: on_select="rerun" não propaga
        # corretamente dentro de st.tabs() aninhados.
        _modo_d = st.radio(
            "Visualização diária",
            ["Totalizado", "Por interferência"],
            horizontal=True,
            key="rad_diario_modo",
            label_visibility="collapsed",
        )

        if _modo_d == "Totalizado":
            # Agrega consumo por dia (soma todas as intervenções)
            _tot_dia: dict = {}
            for _dv in dados_mes:
                _tot_dia[_dv["data"]] = _tot_dia.get(_dv["data"], 0.0) + _dv["consumo"]
            _dias_ord_t = sorted(_tot_dia.keys())
            x_dias_t    = [d.strftime("%d/%m") for d in _dias_ord_t]
            y_cons_t    = [_tot_dia[d] for d in _dias_ord_t]
            cores_dias_t = [
                "#F2B705" if d.day in anomalias_dia_mes else "#1351B4"
                for d in _dias_ord_t
            ]

            fig_dtot = go.Figure()
            if len(ids_sel) > 1:
                df_dt_med = _dados_diarios_por_id(tuple(ids_sel), mes_sel, ano_sel)
                dias_mes_t = calendar.monthrange(ano_sel, mes_sel)[1]
                all_dates_t = [
                    date(ano_sel, mes_sel, d).strftime("%d/%m")
                    for d in range(1, dias_mes_t + 1)
                ]
                for i_m, id_m in enumerate(sorted(df_dt_med["intervencao_id"].unique())):
                    id_m_int = int(id_m)
                    sub_t = df_dt_med[df_dt_med["intervencao_id"] == id_m].copy()
                    sub_t["x_label"] = sub_t["data"].apply(lambda d: d.strftime("%d/%m"))
                    sub_t = sub_t.set_index("x_label")
                    y_med = [
                        float(sub_t.loc[x, "consumo"]) if x in sub_t.index else 0.0
                        for x in all_dates_t
                    ]
                    nome_m = rotulo_por_id.get(id_m_int, f"Medidor {id_m_int}")
                    cor_m = cor_por_id.get(id_m_int, _PALETTE[i_m % len(_PALETTE)])
                    fig_dtot.add_trace(go.Bar(
                        x=all_dates_t, y=y_med,
                        name=nome_m,
                        marker_color=cor_m,
                        hovertemplate=f"{nome_m} — %{{x}}: %{{y:,.2f}} m³<extra></extra>",
                    ))
            else:
                fig_dtot.add_trace(go.Bar(
                    x=x_dias_t, y=y_cons_t,
                    name="Consumo (m³)",
                    marker_color=cores_dias_t,
                    hovertemplate="%{x}: %{y:,.2f} m³<extra></extra>",
                ))
            fig_dtot.update_layout(
                title=_titulo_grafico("Consumo Diário", ano_sel, mes_sel),
                barmode="stack",
                height=320, margin={"t": 40, "b": 30, "l": 10, "r": 10},
                paper_bgcolor="white", plot_bgcolor="white",
                yaxis={"gridcolor": "#EFF4FC", "title": "Volume (m³)"},
                showlegend=len(ids_sel) > 1,
                legend={"font": {"size": 10}},
                font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
            )
            st.caption("Clique numa barra para ver as leituras de 15 min.")
            _gkey_dt = f"diario_tot_{_det_refresh_ver}"
            _render_controle_colunas(fig_dtot, _gkey_dt)
            _render_exportacoes_grafico(
                fig_dtot,
                _titulo_grafico("Consumo Diário", ano_sel, mes_sel),
                _nome_excel_grafico("consumo_diario", ano_sel, mes_sel),
                _gkey_dt,
            )
            ev_dt = st.plotly_chart(fig_dtot, use_container_width=True,
                                    on_select="rerun", key=f"graf_diario_tot_{_det_refresh_ver}",
                                    config=_plotly_config("consumo_diario_totalizado"))

            if ev_dt.selection and ev_dt.selection.points:
                cx_d = ev_dt.selection.points[0].get("x")
                try:
                    _d, _m = map(int, cx_d.split("/"))
                    st.session_state["monit.data_sel"]       = date(ano_sel, _m, _d)
                    st.session_state["monit.data_src"]       = "diario_tot"
                    st.session_state["monit.export_visible"] = True
                except Exception:
                    pass

            data_sel_dt = st.session_state.get("monit.data_sel")
            data_src_dt = st.session_state.get("monit.data_src")
            if (data_sel_dt
                    and data_sel_dt.month == mes_sel
                    and data_sel_dt.year  == ano_sel
                    and data_src_dt == "diario_tot"):
                cons_dt = consumo_por_dia.get(data_sel_dt.day)
                _render_resumo_dia(data_sel_dt, cons_dt)
                _render_15min_todos(ids_sel, dados_sel, data_sel_dt, "diario_tot")

        else:  # Por interferência
            df_di = _dados_diarios_por_id(tuple(ids_sel), mes_sel, ano_sel)
            if df_di.empty:
                st.info("Sem dados diários por interferência para o período selecionado.")
            else:
                df_di["cod_interf"] = df_di["intervencao_id"].map(id_to_cod_interf)
                df_di = df_di.dropna(subset=["cod_interf"])
                df_di_g = (
                    df_di.groupby(["cod_interf", "data"])["consumo"]
                    .sum().reset_index()
                )
                dias_mes_d2 = calendar.monthrange(ano_sel, mes_sel)[1]
                all_dates   = [
                    date(ano_sel, mes_sel, d).strftime("%d/%m")
                    for d in range(1, dias_mes_d2 + 1)
                ]
                fig_dint = go.Figure()
                cods_di  = sorted(df_di_g["cod_interf"].unique())
                for i, cod in enumerate(cods_di):
                    sub_d = df_di_g[df_di_g["cod_interf"] == cod].copy()
                    sub_d["x_label"] = sub_d["data"].apply(lambda d: d.strftime("%d/%m"))
                    sub_d = sub_d.set_index("x_label")
                    y_di  = [
                        float(sub_d.loc[x, "consumo"]) if x in sub_d.index else 0.0
                        for x in all_dates
                    ]
                    fig_dint.add_trace(go.Bar(
                        x=all_dates, y=y_di,
                        name=f"Interf. {cod}",
                        marker_color=_PALETTE[i % len(_PALETTE)],
                        hovertemplate=f"Interf. {cod} — %{{x}}: %{{y:,.2f}} m³<extra></extra>",
                    ))
                fig_dint.update_layout(
                    title=_titulo_grafico("Consumo Diário", ano_sel, mes_sel),
                    barmode="stack",
                    height=320, margin={"t": 40, "b": 30, "l": 10, "r": 10},
                    paper_bgcolor="white", plot_bgcolor="white",
                    yaxis={"gridcolor": "#EFF4FC", "title": "Volume (m³)"},
                    showlegend=True,
                    legend={"font": {"size": 10}},
                    font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
                )
                st.caption("Clique numa barra para ver as leituras de 15 min.")
                _gkey_di = f"diario_int_{_det_refresh_ver}"
                _render_controle_colunas(fig_dint, _gkey_di)
                _render_exportacoes_grafico(
                    fig_dint,
                    _titulo_grafico("Consumo Diário", ano_sel, mes_sel),
                    _nome_excel_grafico("consumo_diario", ano_sel, mes_sel),
                    _gkey_di,
                )
                ev_di = st.plotly_chart(fig_dint, use_container_width=True,
                                        on_select="rerun", key=f"graf_diario_int_{_det_refresh_ver}",
                                        config=_plotly_config("consumo_diario_por_interferencia"))

                if ev_di.selection and ev_di.selection.points:
                    cx_di = ev_di.selection.points[0].get("x")
                    try:
                        _d2, _m2 = map(int, cx_di.split("/"))
                        st.session_state["monit.data_sel"]       = date(ano_sel, _m2, _d2)
                        st.session_state["monit.data_src"]       = "diario_int"
                        st.session_state["monit.export_visible"] = True
                    except Exception:
                        pass

                data_sel_di = st.session_state.get("monit.data_sel")
                data_src_di = st.session_state.get("monit.data_src")
                if (data_sel_di
                        and data_sel_di.month == mes_sel
                        and data_sel_di.year  == ano_sel
                        and data_src_di == "diario_int"):
                    cons_di = consumo_por_dia.get(data_sel_di.day)
                    _render_resumo_dia(data_sel_di, cons_di)
                    _render_15min_todos(ids_sel, dados_sel, data_sel_di, "diario_int")
    else:
        # Seleção simples — gráfico único com consumo totalizado por dia
        _tot_dia_s: dict = {}
        for _dv in dados_mes:
            _tot_dia_s[_dv["data"]] = _tot_dia_s.get(_dv["data"], 0.0) + _dv["consumo"]
        _dias_ord_s = sorted(_tot_dia_s.keys())
        x_dias_s    = [d.strftime("%d/%m") for d in _dias_ord_s]
        y_cons_s    = [_tot_dia_s[d] for d in _dias_ord_s]
        cores_dias_s = [
            "#F2B705" if d.day in anomalias_dia_mes else "#1351B4"
            for d in _dias_ord_s
        ]

        fig_diario = go.Figure()
        if len(ids_sel) > 1:
            df_ds = _dados_diarios_por_id(tuple(ids_sel), mes_sel, ano_sel)
            dias_mes_s = calendar.monthrange(ano_sel, mes_sel)[1]
            all_dates_s = [
                date(ano_sel, mes_sel, d).strftime("%d/%m")
                for d in range(1, dias_mes_s + 1)
            ]
            for i_m, id_m in enumerate(sorted(df_ds["intervencao_id"].unique())):
                id_m_int = int(id_m)
                sub_s = df_ds[df_ds["intervencao_id"] == id_m].copy()
                sub_s["x_label"] = sub_s["data"].apply(lambda d: d.strftime("%d/%m"))
                sub_s = sub_s.set_index("x_label")
                y_med = [
                    float(sub_s.loc[x, "consumo"]) if x in sub_s.index else 0.0
                    for x in all_dates_s
                ]
                nome_m = rotulo_por_id.get(id_m_int, f"Medidor {id_m_int}")
                cor_m = cor_por_id.get(id_m_int, _PALETTE[i_m % len(_PALETTE)])
                fig_diario.add_trace(go.Bar(
                    x=all_dates_s,
                    y=y_med,
                    name=nome_m,
                    marker_color=cor_m,
                    hovertemplate=f"{nome_m} — %{{x}}: %{{y:,.2f}} m³<extra></extra>",
                ))
            fig_diario.update_layout(barmode="stack", showlegend=True)
        else:
            fig_diario.add_trace(go.Bar(
                x=x_dias_s, y=y_cons_s,
                name="Consumo (m³)",
                marker_color=cores_dias_s,
                hovertemplate="%{x}: %{y:,.2f} m³<extra></extra>",
            ))
        fig_diario.update_layout(
            title=_titulo_grafico("Consumo Diário", ano_sel, mes_sel),
            height=320,
            margin={"t": 40, "b": 30, "l": 10, "r": 10},
            paper_bgcolor="white",
            plot_bgcolor="white",
            yaxis={"gridcolor": "#EFF4FC", "title": "Volume (m³)"},
            legend={"font": {"size": 10}},
            font={"family": "Rawline, IBM Plex Sans, Segoe UI, sans-serif"},
        )
        st.caption("Clique numa barra para ver as leituras de 15 min.")
        _gkey_d = f"diario_{_det_refresh_ver}"
        _render_controle_colunas(fig_diario, _gkey_d)
        _render_exportacoes_grafico(
            fig_diario,
            _titulo_grafico("Consumo Diário", ano_sel, mes_sel),
            _nome_excel_grafico("consumo_diario", ano_sel, mes_sel),
            _gkey_d,
        )
        ev_d = st.plotly_chart(
            fig_diario,
            use_container_width=True,
            on_select="rerun",
            key=f"graf_diario_{_det_refresh_ver}",
            config=_plotly_config("consumo_diario"),
        )

        if ev_d.selection and ev_d.selection.points:
            cx_d = ev_d.selection.points[0].get("x")
            try:
                _d, _m = map(int, cx_d.split("/"))
                st.session_state["monit.data_sel"]       = date(ano_sel, _m, _d)
                st.session_state["monit.data_src"]       = "diario"
                st.session_state["monit.export_visible"] = True
            except Exception:
                pass

        data_sel_d = st.session_state.get("monit.data_sel")
        data_src_d = st.session_state.get("monit.data_src")
        if (data_sel_d
                and data_sel_d.month == mes_sel
                and data_sel_d.year  == ano_sel
                and data_src_d == "diario"):
            cons_d = consumo_por_dia.get(data_sel_d.day)
            _render_resumo_dia(data_sel_d, cons_d)
            _render_15min_todos(ids_sel, dados_sel, data_sel_d, "diario")

# ---------------------------------------------------------------------------
# Aba 3 — Mapa
# standalone: mapa_leaflet.py + janela_graficos_medidor._carregar_mapa_aba
# ---------------------------------------------------------------------------
elif _aba_det == "Mapa":
    with st.spinner("Carregando mapa…"):
        try:
            _med_geojson = _mapa_medidores(tuple(ids_sel))
        except Exception as _exc_map:
            st.error(f"Erro ao buscar medidores: {_exc_map}")
            _med_geojson = '{"type":"FeatureCollection","features":[]}'
        try:
            _obrig_geojson = _mapa_obrigatorias()
            _n_obrig = len(json.loads(_obrig_geojson).get("features", []))
            if _n_obrig == 0:
                st.info(
                    "Nenhuma captação obrigatória retornada por "
                    "`view_ft_captacao_obrigatoriedade` (vazia ou ausente neste banco)."
                )
        except Exception as _exc_obr:
            _obrig_geojson = '{"type":"FeatureCollection","features":[]}'
            st.warning(f"Captações obrigatórias indisponíveis: {_exc_obr}")

    # ── Estilos CAR via CSS puro — injeta no DOM do Streamlit (não em iframe) ───
    # Selector :last-child aponta para o último stTabPanel = aba Mapa.
    # Nessa aba existe apenas um expander (CAR) e um botão secundário (Sair CAR),
    # portanto as regras abaixo são seguras sem afetar outras páginas/abas.
    st.markdown(
        """<style>
/* stTabs é o ancestor confiável: evita depender de :nth-child do tab panel,
   que varia com a versão do Streamlit (a barra de abas é um filho extra). */
[data-testid="stTabs"] [data-testid="stExpander"] {
    background:#FFF0F3!important;border:1px solid #F2B8C6!important;
    border-radius:6px!important;overflow:hidden;
}
[data-testid="stTabs"] [data-testid="stExpander"] summary,
[data-testid="stTabs"] [data-testid="stExpander"] summary:hover {
    background:#FFF0F3!important;border-radius:6px!important;
}
[data-testid="stTabs"] [data-testid="column"]:last-child button[data-testid="baseButton-secondary"] {
    background:#FFF0F3!important;border-color:#F2B8C6!important;color:#8B2040!important;
}
[data-testid="stTabs"] [data-testid="column"]:last-child button[data-testid="baseButton-secondary"]:hover {
    background:#F5C2CB!important;
}
.st-key-car_auth_expander[data-testid="stExpander"],
.st-key-car_auth_expander[data-testid="stExpander"] summary,
.st-key-car_auth_expander[data-testid="stExpander"] summary:hover {
    background:var(--ana-primary-light)!important;
}
</style>""",
        unsafe_allow_html=True,
    )
    # ── Autenticação CAR (Python-side para evitar CORS do browser) ───────────
    # standalone ref: janela_graficos_medidor.py _autenticar_car (requests.post)
    _car_token = st.session_state.get("car.token", "")
    if not _car_token:
        with st.expander(
            "🔒 Camada CAR Domínio Privado (LGPD) — Autenticar",
            expanded=False,
            key="car_auth_expander",
        ):
            st.info("Dados do CAR são restritos pela LGPD. Use suas credenciais da Rede ANA.")
            with st.form("car_login_form"):
                _car_u = st.text_input("Usuário (Rede ANA)")
                _car_s = st.text_input("Senha", type="password")
                _car_ok = st.form_submit_button("Autenticar", type="primary")
            if _car_ok:
                if not _car_u or not _car_s:
                    st.warning("Informe usuário e senha.")
                else:
                    with st.spinner("Autenticando no Portal ANA…"):
                        _tok, _err = _obter_token_car(_car_u, _car_s)
                    if _tok:
                        st.session_state["car.token"] = _tok
                        registrar_auditoria("ACESSO_CAR",
                                            objeto="CAR Domínio Privado (LGPD)")
                        st.rerun()
                    else:
                        st.error(f"⚠ {_err}")
    else:
        _, _col_sair = st.columns([10, 2])
        with _col_sair:
            if st.button("Sair CAR", key="btn_car_logout", use_container_width=True):
                st.session_state.pop("car.token", None)
                st.rerun()

    try:
        _html_mapa = _build_mapa_html(_med_geojson, _obrig_geojson, _car_token)
        _stc.html(_html_mapa, height=620, scrolling=False)
    except Exception as _exc_mapa:
        st.error(f"Erro ao renderizar mapa: {_exc_mapa}")
        st.code(traceback.format_exc())

# ===========================================================================
# Exportar telemetria por período (TXT) — direito do titular (ro + rw)
# standalone: janela_monitoramento_detalhes.py — "RELATÓRIO DE MONITORAMENTO
# (DADOS DIÁRIOS)": cabeçalho + tabela + estatísticas + timestamp + aviso LGPD.
# ===========================================================================
_SQL_TXT_HEADER = """
    SELECT inf.nome_usuario, inf.numero_cadastro, ot.nome, ot.email
    FROM tb_intervencao i
    LEFT JOIN tb_intervencao_interferencia ii ON i.id = ii.intervencao_id
    LEFT JOIN tb_interferencia inf ON ii.interferencia_id = inf.id
    LEFT JOIN tb_operador_telemetria ot ON i.operador_telemetria = ot.id
    WHERE i.id = %s
"""
_SQL_TXT_VN = "SELECT vazao_nominal FROM tb_intervencao WHERE id = ANY(%s) ORDER BY rotulo"
_SQL_TXT_DIARIO = """
    SELECT DATE(t.data), t.consumo_diario, t.leituras_perc, t.leituras_qtd,
           t.vazao_media, t.vazao_max, t.duracao_hr
    FROM tb_telemetria_intervencao_diaria t
    WHERE t.intervencao_id = ANY(%s) AND DATE(t.data) BETWEEN %s AND %s
    ORDER BY DATE(t.data)
"""
_SQL_TXT_15MIN_STATS = """
    SELECT SUM(consumo_diario), SUM(leituras_qtd), AVG(leituras_perc),
           AVG(vazao_media), MAX(vazao_max), SUM(duracao_hr)
    FROM tb_telemetria_intervencao_diaria
    WHERE intervencao_id = %s AND DATE(data) BETWEEN %s AND %s
"""
_SQL_TXT_15MIN = """
    SELECT data, vazao, consumo, duracao
    FROM tb_telemetria_intervencao
    WHERE intervencao_id = %s AND DATE(data) BETWEEN %s AND %s
    ORDER BY data
"""


def _br(s) -> str:
    """Formato BR: ponto decimal → vírgula (igual ao standalone)."""
    return str(s).replace(".", ",")


def _txt_valor_arquivo(valor, padrao: str) -> str:
    valor_s = str(valor or "").strip()
    return _nome_arquivo_seguro(valor_s or padrao)


def _txt_rotulo_arquivo(valor, padrao: str = "SEM_ROTULO") -> str:
    valor_s = str(valor or "").strip() or padrao
    valor_s = re.sub(r"[^A-Za-z0-9_.\-\[\] ]+", "_", valor_s)
    valor_s = re.sub(r"\s+", " ", valor_s).strip(" _")
    return valor_s or padrao


def _nome_txt_telemetria(tipo: str, dados: list[dict], d_ini: date, d_fim: date) -> str:
    dados_validos = [d for d in dados if d.get("id")]
    cods = [str(d.get("cod_interf") or "SEM_INTERF") for d in dados_validos]
    cnarhs = [str(d.get("cnarh") or "SEM_CNARH") for d in dados_validos]
    cod_unicos = list(dict.fromkeys(cods))
    cnarh_unicos = list(dict.fromkeys(cnarhs))

    if len(cnarh_unicos) == 1 and len(cod_unicos) == 1:
        prefixo = (
            f"{_txt_valor_arquivo(cnarh_unicos[0], 'SEM_CNARH')}_"
            f"{_txt_valor_arquivo(cod_unicos[0], 'SEM_INTERF')}"
        )
    else:
        prefixo = "MULTIPLOS_CNARH_MULTIPLAS_INTERFERENCIAS"

    if tipo == "15min":
        if len(dados_validos) == 1:
            rotulo = _txt_valor_arquivo(dados_validos[0].get("rotulo"), "SEM_ROTULO")
            prefixo = f"{prefixo}_{rotulo}"
        elif len(cod_unicos) == 1:
            prefixo = f"{prefixo}_MULTIPLOS_MEDIDORES"
        return f"{prefixo}_consumo_15min_{d_ini:%Y%m%d}_{d_fim:%Y%m%d}.txt"

    return f"{prefixo}_consumo_diario_{d_ini:%Y%m%d}_{d_fim:%Y%m%d}.txt"


def _nome_txt_15min_medidor(med: dict, d_ini: date, d_fim: date) -> str:
    cnarh = _txt_valor_arquivo(med.get("cnarh"), "SEM_CNARH")
    cod_interf = _txt_valor_arquivo(med.get("cod_interf"), "SEM_INTERF")
    rotulo = _txt_rotulo_arquivo(med.get("rotulo"))
    return f"{cnarh}_{cod_interf}_{rotulo}_consumo_15min_{d_ini:%Y%m%d}_{d_fim:%Y%m%d}.txt"


def _nome_zip_15min(dados: list[dict], d_ini: date, d_fim: date) -> str:
    prefixo = _prefixo_cnarh_interf()
    qtd = len([d for d in dados if d.get("id")])
    return f"{prefixo}_{qtd}_medidores_consumo_15min_{d_ini:%Y%m%d}_{d_fim:%Y%m%d}.zip"


def _zip_txt_arquivos(arquivos: list[tuple[str, bytes]]) -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nome, conteudo in arquivos:
            zf.writestr(nome, conteudo)
    return bio.getvalue()


def _txt_15min_ativo() -> bool:
    fontes_15min = {"cal_mt", "cal_mi", "cal_m", "diario_tot", "diario_int", "diario"}
    return bool(
        st.session_state.get("monit.data_sel")
        and st.session_state.get("monit.data_src") in fontes_15min
    )


def _gerar_txt_telemetria(ids, dados, d_ini, d_fim) -> str:
    """Relatório TXT de dados diários no formato do standalone
    (janela_monitoramento_detalhes.py → exportar TXT diário). Um bloco por
    interferência; cabeçalho, tabela, estatísticas, timestamp e aviso LGPD."""
    grupos: dict[str, list[dict]] = {}
    for d in dados:
        grupos.setdefault(str(d.get("cod_interf") or "—"), []).append(d)

    partes: list[str] = []
    for cod_interf, meds in grupos.items():
        ids_g   = [m["id"] for m in meds]
        rotulos = [str(m.get("rotulo") or "") for m in meds]
        try:
            _h = run_query(_SQL_TXT_HEADER, (ids_g[0],), fetchall=False)
        except Exception:
            _h = None
        usuario, cnarh, op_nome, op_email = _h if _h else (None, None, None, None)
        try:
            _vns = [r[0] for r in run_query(_SQL_TXT_VN, (ids_g,)) if r[0] is not None]
        except Exception:
            _vns = []
        vn_tot = sum(_vns) if _vns else 0.0
        try:
            _rows = run_query(_SQL_TXT_DIARIO, (ids_g, d_ini, d_fim))
        except Exception:
            _rows = []

        rel  = "RELATÓRIO DE MONITORAMENTO - TELEMETRIA (DADOS DIÁRIOS)\n"
        rel += "=" * 60 + "\n\n"
        rel += f"Medidores: {', '.join(rotulos)}\n"
        rel += f"Interferência: {cod_interf}\n"
        vn_conv = vn_tot * 3600
        if len(ids_g) > 1:
            det = " + ".join(_br(f"{v:.3f}") for v in _vns)
            rel += _br(f"Vazão nominal total: {vn_tot:.3f} m³/s ({vn_conv:.1f} m³/h)\n")
            rel += f"  (Detalhe: {det} m³/s)\n"
        else:
            rel += _br(f"Vazão nominal: {vn_tot:.3f} m³/s ({vn_conv:.1f} m³/h)\n")
        rel += f"Usuário: {usuario or 'Não informado'}\n"
        rel += f"CNARH: {cnarh or 'Não informado'}\n"
        rel += f"Operador: {op_nome or 'Não informado'}\n"
        rel += f"E-mail do operador: {op_email or 'Não informado'}\n\n"
        rel += f"PERÍODO: {d_ini.strftime('%d/%m/%Y')} a {d_fim.strftime('%d/%m/%Y')}\n"
        rel += "TIPO: DADOS DIÁRIOS\n\n"
        rel += ("DATA      | LEIT | %LEIT | VZ MÉD (m³/s) | VZ MAX (m³/s)"
                " | VZ OP MÉD (m³/s) | CONS (m³) | DUR (h) | STATUS\n")
        rel += "-" * 115 + "\n"

        tot_leit = 0
        tot_cons = 0.0
        tot_dur  = 0.0
        vz_medias: list[float] = []
        for (data_dia, cons, lp, lq, vm, vmax, dur) in _rows:
            cons_f = float(cons or 0)
            vm_f   = float(vm or 0)
            tot_leit += int(lq or 0)
            tot_cons += cons_f
            tot_dur  += float(dur or 0)
            if vm is not None:
                vz_medias.append(vm_f)
            ds = (data_dia.strftime("%Y-%m-%d")
                  if hasattr(data_dia, "strftime") else str(data_dia)[:10])
            rel += _br(
                f"{ds} | {int(lq or 0):4d} | {float(lp or 0):5.1f} |"
                f" {vm_f:12.3f} | {float(vmax or 0):12.3f} |"
                f" {vm_f:14.3f} | {cons_f:8.1f} | {float(dur or 0):5.1f} | OK"
            ) + "\n"
        rel += "-" * 115 + "\n\n"

        if _rows:
            rel += "ESTATÍSTICAS DO PERÍODO:\n"
            if vz_medias:
                vm_m = sum(vz_medias) / len(vz_medias)
                rel += _br(f"  • Vazão média mensal: {vm_m:.3f} m³/s ({vm_m*3600:.1f} m³/h)\n")
            else:
                rel += "  • Vazão média mensal: --\n"
            rel += _br(f"  • Consumo total: {tot_cons:.1f} m³\n")
            rel += _br(f"  • Duração total: {tot_dur:.1f} horas\n")
            rel += f"  • Leituras totais: {tot_leit}\n"
        else:
            rel += "Sem dados de telemetria no período.\n"

        rel += f"\nRelatório gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
        partes.append(rel)

    conteudo = ("\n\n" + "#" * 60 + "\n\n").join(partes)
    conteudo += (
        "\n\n⚠ Este relatório contém dados pessoais (nome, e-mail, CNARH) "
        "protegidos pela LGPD (Lei n.º 13.709/2018).\n"
        "Restrinja o acesso, utilize apenas para a finalidade prevista "
        "e elimine quando não for mais necessário."
    )
    return conteudo


def _gerar_txt_telemetria_15min(ids, dados, d_ini, d_fim) -> list[tuple[str, bytes]]:
    """Relatorio TXT de leituras de 15 minutos no formato do standalone."""
    grupos: dict[str, list[dict]] = {}
    for d in dados:
        grupos.setdefault(str(d.get("cod_interf") or "SEM_INTERF"), []).append(d)

    arquivos: list[tuple[str, bytes]] = []
    for cod_interf, meds in grupos.items():
        ids_g = [m["id"] for m in meds]
        try:
            _vns = [r[0] for r in run_query(_SQL_TXT_VN, (ids_g,)) if r[0] is not None]
        except Exception:
            _vns = []
        vn_total = float(sum(_vns)) if _vns else 0.0

        for med in meds:
            id_med = med["id"]
            rotulo = str(med.get("rotulo") or id_med)
            try:
                _h = run_query(_SQL_TXT_HEADER, (id_med,), fetchall=False)
            except Exception:
                _h = None
            usuario, cnarh, op_nome, op_email = _h if _h else (None, None, None, None)

            vn_ind = _float_or_zero(med.get("vazao"))
            try:
                _stats = run_query(_SQL_TXT_15MIN_STATS, (id_med, d_ini, d_fim), fetchall=False)
            except Exception:
                _stats = None
            cons_tot, lq_tot, _lp_med, vm_med, vmax_med, dur_tot = (
                _stats if _stats else (0, 0, 0, 0, 0, 0)
            )
            cons_tot = float(cons_tot or 0)
            lq_tot = int(lq_tot or 0)
            vm_med = float(vm_med or 0)
            vmax_med = float(vmax_med or 0)
            dur_tot = float(dur_tot or 0)

            try:
                dados_15 = run_query(_SQL_TXT_15MIN, (id_med, d_ini, d_fim))
            except Exception:
                dados_15 = []

            rel = "RELATÓRIO DE MONITORAMENTO - TELEMETRIA (DADOS A CADA 15 MINUTOS)\n"
            rel += "=" * 60 + "\n\n"
            rel += f"Medidor: {rotulo}\n"
            rel += f"Interferência: {cod_interf}\n"

            vn_ind_conv = vn_ind * 3600
            vn_total_conv = vn_total * 3600
            if len(ids_g) > 1:
                rel += _br(
                    f"Vazão nominal do medidor: {vn_ind:.3f} m³/s "
                    f"({vn_ind_conv:.1f} m³/h)\n"
                )
                rel += _br(
                    f"Vazão nominal total da interferência: {vn_total:.3f} m³/s "
                    f"({vn_total_conv:.1f} m³/h)\n"
                )
            else:
                rel += _br(f"Vazão nominal: {vn_ind:.3f} m³/s ({vn_ind_conv:.1f} m³/h)\n")

            rel += f"Usuário: {usuario or 'Não informado'}\n"
            rel += f"CNARH: {cnarh or 'Não informado'}\n"
            rel += f"Operador: {op_nome or 'Não informado'}\n"
            rel += f"E-mail do operador: {op_email or 'Não informado'}\n\n"
            rel += f"PERÍODO: {d_ini.strftime('%d/%m/%Y')} a {d_fim.strftime('%d/%m/%Y')}\n"
            rel += "TIPO: DADOS A CADA 15 MINUTOS\n\n"
            rel += "DATA       | HORA   | VAZÃO (m³/s) | CONSUMO (m³) | DURAÇÃO (s)\n"
            rel += "-" * 68 + "\n"

            for dh, vazao, consumo, duracao in dados_15:
                if hasattr(dh, "strftime"):
                    data_s = dh.strftime("%d/%m/%Y")
                    hora_s = dh.strftime("%H:%M")
                else:
                    data_s = str(dh)[:10]
                    hora_s = str(dh)[11:16]
                rel += _br(
                    f"{data_s} | {hora_s} | {float(vazao or 0):11.3f} |"
                    f" {float(consumo or 0):11.1f} | {int(duracao or 0):12d}"
                ) + "\n"

            rel += "-" * 68 + "\n"

            if dados_15:
                rel += "\nESTATÍSTICAS DO PERÍODO:\n"
                rel += _br(f"  • Vazão média: {vm_med:.3f} m³/s ({vm_med*3600:.1f} m³/h)\n")
                rel += _br(f"  • Vazão máxima: {vmax_med:.3f} m³/s ({vmax_med*3600:.1f} m³/h)\n")
                rel += _br(f"  • Consumo total: {cons_tot:.1f} m³\n")
                rel += _br(f"  • Duração total: {dur_tot:.2f} horas\n")
                rel += f"  • Número de leituras: {lq_tot}\n"
            else:
                rel += "\nSem dados de telemetria no período.\n"

            rel += f"\nRelatório gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
            rel += (
                "\n\n⚠ Este relatório contém dados pessoais (nome, e-mail, CNARH) "
                "protegidos pela LGPD (Lei n.º 13.709/2018).\n"
                "Restrinja o acesso, utilize apenas para a finalidade prevista "
                "e elimine quando não for mais necessário."
            )
            arquivos.append((_nome_txt_15min_medidor(med, d_ini, d_fim), rel.encode("utf-8")))

    return arquivos


def _limpar_estado_exportacao(prefixo: str) -> None:
    for _key in list(st.session_state.keys()):
        if _key.startswith(f"{prefixo}."):
            st.session_state.pop(_key, None)


def _render_export_diario(d_ini_padrao: date, d_fim_padrao: date, contexto: str) -> None:
    prefixo = "expd"
    ctx = (contexto, d_ini_padrao.isoformat(), d_fim_padrao.isoformat(), tuple(sorted(ids_sel)))
    if st.session_state.get(f"{prefixo}.ctx") != ctx:
        _limpar_estado_exportacao(prefixo)
        st.session_state[f"{prefixo}.ctx"] = ctx

    _ce1, _ce2, _ce3 = st.columns([1, 1, 1])
    with _ce1:
        _exp_ini = st.date_input(
            "De", value=d_ini_padrao, key=f"{prefixo}.d_ini", format="DD/MM/YYYY"
        )
    with _ce2:
        _exp_fim = st.date_input(
            "Até", value=d_fim_padrao, key=f"{prefixo}.d_fim", format="DD/MM/YYYY"
        )
    with _ce3:
        st.markdown("<br>", unsafe_allow_html=True)
        _exp_go = st.button(
            "Gerar TXT do período", key=f"{prefixo}.gerar", use_container_width=True
        )

    if _exp_go:
        if _exp_ini > _exp_fim:
            st.warning("Data início deve ser anterior à data fim.")
        else:
            try:
                _txt = _gerar_txt_telemetria(ids_sel, dados_sel, _exp_ini, _exp_fim)
                st.session_state[f"{prefixo}.txt"] = _txt.encode("utf-8")
                st.session_state[f"{prefixo}.txt_name"] = _nome_txt_telemetria(
                    "diario", dados_sel, _exp_ini, _exp_fim
                )
                registrar_auditoria(
                    "EXPORTACAO_TELEMETRIA",
                    detalhe=f"TXT diário · {_exp_ini}..{_exp_fim}",
                )
            except Exception as _exc_exp:
                st.error(f"Erro ao exportar: {_exc_exp}")
                st.session_state.pop(f"{prefixo}.txt", None)

    if st.session_state.get(f"{prefixo}.txt"):
        st.download_button(
            "Baixar TXT",
            data=st.session_state[f"{prefixo}.txt"],
            file_name=st.session_state.get(f"{prefixo}.txt_name", "telemetria_diaria.txt"),
            mime="text/plain",
            key=f"{prefixo}.dl",
        )


def _render_export_15min(data_padrao: date, contexto: str) -> None:
    prefixo = "exp15"
    ctx = (contexto, data_padrao.isoformat(), tuple(sorted(ids_sel)))
    ctx_key = "".join(
        ch if ch.isalnum() else "_"
        for ch in f"{contexto}_{data_padrao:%Y%m%d}_{'_'.join(map(str, sorted(ids_sel)))}"
    )
    if st.session_state.get(f"{prefixo}.ctx") != ctx:
        _limpar_estado_exportacao(prefixo)
        st.session_state[f"{prefixo}.ctx"] = ctx

    _ce1, _ce2, _ce3 = st.columns([1, 1, 1])
    with _ce1:
        _exp_ini = st.date_input(
            "De", value=data_padrao, key=f"{prefixo}.d_ini.{ctx_key}", format="DD/MM/YYYY"
        )
    with _ce2:
        _exp_fim = st.date_input(
            "Até", value=data_padrao, key=f"{prefixo}.d_fim.{ctx_key}", format="DD/MM/YYYY"
        )
    with _ce3:
        st.markdown("<br>", unsafe_allow_html=True)
        _exp_go = st.button(
            "Gerar TXT do período", key=f"{prefixo}.gerar", use_container_width=True
        )

    if _exp_go:
        if _exp_ini > _exp_fim:
            st.warning("Data início deve ser anterior à data fim.")
        else:
            try:
                _arquivos_15 = _gerar_txt_telemetria_15min(
                    ids_sel, dados_sel, _exp_ini, _exp_fim
                )
                if len(_arquivos_15) == 1:
                    st.session_state[f"{prefixo}.txt_name"] = _arquivos_15[0][0]
                    st.session_state[f"{prefixo}.txt"] = _arquivos_15[0][1]
                    st.session_state[f"{prefixo}.mime"] = "text/plain"
                    st.session_state[f"{prefixo}.label"] = "Baixar TXT"
                else:
                    st.session_state[f"{prefixo}.txt_name"] = _nome_zip_15min(
                        dados_sel, _exp_ini, _exp_fim
                    )
                    st.session_state[f"{prefixo}.txt"] = _zip_txt_arquivos(_arquivos_15)
                    st.session_state[f"{prefixo}.mime"] = "application/zip"
                    st.session_state[f"{prefixo}.label"] = (
                        f"Baixar ZIP com {len(_arquivos_15)} TXT"
                    )
                registrar_auditoria(
                    "EXPORTACAO_TELEMETRIA",
                    detalhe=f"TXT 15 min · {_exp_ini}..{_exp_fim}",
                )
            except Exception as _exc_exp:
                st.error(f"Erro ao exportar: {_exc_exp}")
                st.session_state.pop(f"{prefixo}.txt", None)

    if st.session_state.get(f"{prefixo}.txt"):
        st.download_button(
            st.session_state.get(f"{prefixo}.label", "Baixar TXT"),
            data=st.session_state[f"{prefixo}.txt"],
            file_name=st.session_state.get(f"{prefixo}.txt_name", "telemetria_15min.txt"),
            mime=st.session_state.get(f"{prefixo}.mime", "text/plain"),
            key=f"{prefixo}.dl",
        )


_mostrar_export_diario = False
_diario_ini_padrao: date | None = None
_diario_fim_padrao: date | None = None
_diario_contexto = ""

if _aba_det == "Consumo Diário":
    _dias_mes_export = calendar.monthrange(ano_sel, mes_sel)[1]
    _diario_ini_padrao = date(ano_sel, mes_sel, 1)
    _diario_fim_padrao = date(ano_sel, mes_sel, _dias_mes_export)
    _diario_contexto = f"diario.{ano_sel}.{mes_sel}"
    _mostrar_export_diario = True
elif _aba_det == "Consumo Mensal" and st.session_state.get("monit.export_diario_mes"):
    _mes_exp = int(st.session_state["monit.export_diario_mes"])
    _ano_exp = int(st.session_state.get("monit.export_diario_ano") or ano_sel)
    _dias_mes_export = calendar.monthrange(_ano_exp, _mes_exp)[1]
    _diario_ini_padrao = date(_ano_exp, _mes_exp, 1)
    _diario_fim_padrao = date(_ano_exp, _mes_exp, _dias_mes_export)
    _diario_contexto = f"mensal.{_ano_exp}.{_mes_exp}"
    _mostrar_export_diario = True

_data_sel_export = st.session_state.get("monit.data_sel")
_data_src_export = st.session_state.get("monit.data_src")
_mostrar_export_15min = bool(
    _data_sel_export
    and (
        (_aba_det == "Consumo Mensal" and _data_src_export in {"cal_mt", "cal_mi", "cal_m"})
        or (_aba_det == "Consumo Diário" and _data_src_export in {"diario_tot", "diario_int", "diario"})
    )
)

if _mostrar_export_diario or _mostrar_export_15min:
    st.divider()
    st.markdown(
        '<div class="section-title"><span style="color:#1351B4;">EXPORTAR</span> '
        'telemetria (período)</div>',
        unsafe_allow_html=True,
    )
    _abas_export_txt: list[str] = []
    if _mostrar_export_diario and _diario_ini_padrao and _diario_fim_padrao:
        _abas_export_txt.append("Dados diários")
    if _mostrar_export_15min:
        _abas_export_txt.append("Leituras a cada 15 minutos")

    _tabs_export_txt = st.tabs(_abas_export_txt)
    _tab_idx_export = 0
    if _mostrar_export_diario and _diario_ini_padrao and _diario_fim_padrao:
        with _tabs_export_txt[_tab_idx_export]:
            _render_export_diario(_diario_ini_padrao, _diario_fim_padrao, _diario_contexto)
        _tab_idx_export += 1
    if _mostrar_export_15min:
        with _tabs_export_txt[_tab_idx_export]:
            _render_export_15min(_data_sel_export, f"15min.{_data_src_export}.{_data_sel_export}")

# ===========================================================================
# Excluir telemetria por período (rw) — backup CSV + dupla confirmação + auditoria
# standalone: janela_monitoramento_detalhes.py → DialogoExclusaoPeriodo (v2.2)
# ===========================================================================
# Só aparece após o usuário clicar num mês (Consumo Mensal → calendário → dia)
# ou num dia (Consumo Diário) — ambos gravam monit.data_sel.
_data_sel_del = st.session_state.get("monit.data_sel")
if st.session_state.get("auth.can_write") and _data_sel_del:
    # Troca de dia selecionado descarta a pré-visualização anterior.
    if st.session_state.get("del.last_sel") != _data_sel_del:
        st.session_state["del.last_sel"] = _data_sel_del
        st.session_state.pop("del.preview", None)
        st.session_state.pop("del.confirm1", None)

    st.markdown(
        '<div class="section-title"><span style="color:#dc3545;">EXCLUIR</span> '
        'telemetria (período)</div>',
        unsafe_allow_html=True,
    )
    st.caption(
        f"Selecionado nos gráficos: **{_data_sel_del.strftime('%d/%m/%Y')}**. "
        "Ajuste o período abaixo se necessário (ex.: o mês inteiro)."
    )
    with st.expander("Exclusão em lote de registros de telemetria (irreversível)",
                     expanded=False):
        _meds_opts = {d["rotulo"]: d["id"] for d in dados_sel}
        _sel_meds = st.multiselect(
            "Medidores", list(_meds_opts.keys()),
            default=list(_meds_opts.keys()), key="del.meds",
        )
        _ids_del = [_meds_opts[m] for m in _sel_meds]

        _cdi, _cdf = st.columns(2)
        with _cdi:
            _del_ini = st.date_input("Data início", value=_data_sel_del,
                                     key=f"del.d_ini_{_data_sel_del}", format="DD/MM/YYYY")
        with _cdf:
            _del_fim = st.date_input("Data fim", value=_data_sel_del,
                                     key=f"del.d_fim_{_data_sel_del}", format="DD/MM/YYYY")

        _modo_hora = st.radio(
            "Filtro de horário",
            ["Apenas meia-noite (00:00)", "Horário específico", "Todos os horários"],
            key="del.hora",
        )
        _h = _m = 0
        if _modo_hora == "Horário específico":
            _ch, _cm = st.columns(2)
            with _ch:
                _h = st.number_input("Hora", 0, 23, 0, key="del.h")
            with _cm:
                _m = st.number_input("Minuto", 0, 59, 0, step=15, key="del.m")

        # Monta o filtro de horário e os parâmetros
        _where_hora = ""
        _params_del = [_ids_del, _del_ini, _del_fim]
        if _modo_hora == "Apenas meia-noite (00:00)":
            _where_hora = (" AND EXTRACT(HOUR FROM t.data)=0"
                           " AND EXTRACT(MINUTE FROM t.data)=0")
        elif _modo_hora == "Horário específico":
            _where_hora = (" AND EXTRACT(HOUR FROM t.data)=%s"
                           " AND EXTRACT(MINUTE FROM t.data)=%s")
            _params_del += [int(_h), int(_m)]

        _SQL_DEL_PREV = (
            "SELECT t.id, tb.rotulo, t.data, t.vazao, t.consumo, t.duracao, "
            "t.intervencao_id, t.codigo_transmissao_id "
            "FROM tb_telemetria_intervencao t "
            "JOIN tb_intervencao tb ON tb.id = t.intervencao_id "
            "WHERE t.intervencao_id = ANY(%s) AND DATE(t.data) BETWEEN %s AND %s"
            + _where_hora + " ORDER BY tb.rotulo, t.data"
        )

        if st.button("Pré-visualizar", key="del.prev", disabled=not _ids_del):
            if _del_ini > _del_fim:
                st.warning("Data início deve ser anterior à data fim.")
            else:
                try:
                    st.session_state["del.preview"] = run_query(
                        _SQL_DEL_PREV, tuple(_params_del))
                    st.session_state.pop("del.confirm1", None)
                except Exception as _exc_del:
                    st.error(f"Erro na pré-visualização: {_exc_del}")
                    st.session_state.pop("del.preview", None)

        _preview = st.session_state.get("del.preview")
        if _preview is not None:
            st.caption(f"**{len(_preview)}** registro(s) selecionado(s) para exclusão.")
            if _preview:
                _df_bk = pd.DataFrame(_preview, columns=[
                    "id", "rotulo", "data", "vazao", "consumo", "duracao",
                    "intervencao_id", "codigo_transmissao_id"])
                _bk = _df_bk[["rotulo", "data", "vazao", "consumo", "duracao",
                              "intervencao_id", "codigo_transmissao_id"]].to_csv(
                    sep=";", index=False).encode("utf-8-sig")
                st.download_button(
                    "⬇ Baixar backup CSV (antes de excluir)", data=_bk,
                    file_name=f"backup_exclusao_{datetime.now():%Y%m%d_%H%M%S}.csv",
                    mime="text/csv", key="del.bk",
                )
                st.warning("Baixe o backup antes de prosseguir. A exclusão é **irreversível**.")

                # Dupla confirmação
                if not st.session_state.get("del.confirm1"):
                    if st.button("Excluir registros", type="primary", key="del.c1"):
                        st.session_state["del.confirm1"] = True
                        st.rerun()
                else:
                    st.error("⚠ Confirma a exclusão **DEFINITIVA**? Esta ação não pode ser desfeita.")
                    _cc1, _cc2, _ = st.columns([1.4, 1, 3])
                    with _cc1:
                        if st.button("Sim, excluir definitivamente", type="primary",
                                     key="del.c2"):
                            _ids_to_del = [r[0] for r in _preview]
                            try:
                                with get_conn(write=True) as conn:
                                    with conn.cursor() as cur:
                                        cur.execute(
                                            "DELETE FROM tb_telemetria_intervencao "
                                            "WHERE id = ANY(%s)", (_ids_to_del,))
                                registrar_auditoria(
                                    "EXCLUSAO_TELEMETRIA",
                                    objeto=", ".join(sorted({r[1] for r in _preview}))[:200],
                                    detalhe=f"{len(_ids_to_del)} registros",
                                )
                                st.success(f"{len(_ids_to_del)} registro(s) excluído(s).")
                                st.session_state.pop("del.preview", None)
                                st.session_state.pop("del.confirm1", None)
                                _leituras_15min.clear()
                            except Exception as _exc_x:
                                st.error(f"Erro ao excluir: {_exc_x}")
                    with _cc2:
                        if st.button("Cancelar", key="del.cancel"):
                            st.session_state.pop("del.confirm1", None)
                            st.rerun()

# ---------------------------------------------------------------------------
# Rodapé
# ---------------------------------------------------------------------------
st.divider()
st.caption("Dados de telemetria — SFI/ANA")
