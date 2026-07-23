# standalone: widget_operadores.py → WidgetOperadores
#             widget_medidores.py  → WidgetMedidores
import re
import time
from io import BytesIO
from datetime import datetime, date

import streamlit as st
import pandas as pd

from components.auth import require_auth, check_db_alive
from components.theme import apply_theme
from components.db import run_query, get_conn
from components.auditoria import registrar_auditoria, registrar_auditoria_conn

apply_theme()
require_auth()
check_db_alive()

# ---------------------------------------------------------------------------
# CSS local
# ---------------------------------------------------------------------------
st.markdown("""
<style>
.section-title {
    font-size: 0.8rem;
    font-weight: 700;
    color: var(--ana-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    margin: 1.2rem 0 0.5rem;
    border-bottom: 1px solid var(--ana-border);
    padding-bottom: 4px;
}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Cabeçalho
# ---------------------------------------------------------------------------
st.markdown("<h1>Cadastrados</h1>", unsafe_allow_html=True)
st.caption("Listagem e gestão de operadores e medidores de telemetria — SFI/ANA")

# ---------------------------------------------------------------------------
# Estado de sessão
# ---------------------------------------------------------------------------
_DEFAULTS = {
    "cad.op_id":               None,
    "cad.op_row":              None,
    "cad.op_del_confirm":      False,
    "cad.op_form_ver":         0,
    "cad.med_resultados":      None,
    "cad.med_sel_id":          None,
    "cad.med_row":             None,
    "cad.med_des_confirm":     False,
    "cad.med_reat_confirm":      False,
    "cad.med_reat_lote_confirm": False,
    "cad.med_op_lote_confirm":   False,
    "cad.med_save_confirm":      None,
    "cad.med_save_success":      None,
    "cad.med_canonico":          None,
    "cad.med_criterio_busca":   None,
    "cad.med_criterio_prev":    None,
    "cad.med_form_ver":         0,
    "cad.ver_vinculados":      False,
}
for k, v in _DEFAULTS.items():
    st.session_state.setdefault(k, v)


def _reset_medidores_apos_busca() -> None:
    st.session_state["cad.med_sel_id"] = None
    st.session_state["cad.med_row"] = None
    st.session_state["cad.med_des_confirm"] = False
    st.session_state["cad.med_reat_confirm"] = False
    st.session_state["cad.med_reat_lote_confirm"] = False
    st.session_state["cad.med_op_lote_confirm"] = False
    st.session_state["cad.med_save_confirm"] = None
    st.session_state["cad.med_form_ver"] = st.session_state.get("cad.med_form_ver", 0) + 1
    st.session_state["med_multisel"] = []
    for _wk in ("med_f_rotulo", "med_ref_interf", "med_ref_usuario", "med_ref_cnarh"):
        st.session_state.pop(_wk, None)


def _med_texto_numero(valor) -> str:
    if valor is None or str(valor).strip() == "":
        return "0"
    return str(valor)


def _med_numero_normalizado(texto: str) -> str:
    return (texto or "").strip().replace(",", ".")


def _med_unidade_padrao_vazao(texto: str) -> str:
    try:
        return "m3h" if float(_med_numero_normalizado(texto)) > 10 else "m3s"
    except ValueError:
        return "m3s"


def _med_unidade_padrao_potencia(texto: str) -> str:
    normalizado = _med_numero_normalizado(texto)
    try:
        valor = float(normalizado)
    except ValueError:
        return "kw"
    return "cv" if valor < 500 or "." in str(texto) or "," in str(texto) else "kw"


def _med_processar_vazao(texto: str, unidade: str) -> tuple[float | None, str | None, str | None]:
    vazao_texto = _med_numero_normalizado(texto)
    if not vazao_texto:
        return None, None, "Os campos vazão ou potência não podem ficar vazio."

    try:
        vazao_valor_original = float(vazao_texto)
    except ValueError:
        return None, None, "A vazão deve ser um número válido."

    if unidade == "m3h":
        vazao_calculado = vazao_valor_original / 3600
        if vazao_calculado >= 0.1:
            vazao_novo = round(vazao_calculado, 2)
            vazao_formatada = f"{vazao_novo:.2f}"
        else:
            vazao_novo = round(vazao_calculado, 3)
            vazao_formatada = f"{vazao_novo:.3f}"
        return vazao_novo, (
            f"Vazão convertida: {vazao_valor_original} m³/h → "
            f"{vazao_formatada} m³/s"
        ), None

    if vazao_valor_original >= 0.1:
        vazao_novo = round(vazao_valor_original, 2)
    else:
        vazao_novo = round(vazao_valor_original, 3)
    return vazao_novo, None, None


def _med_processar_potencia(texto: str, unidade: str) -> tuple[int | None, str | None, str | None]:
    potencia_texto = _med_numero_normalizado(texto)
    if not potencia_texto:
        return None, None, "Os campos vazão ou potência não podem ficar vazio."

    try:
        potencia_valor_original = float(potencia_texto)
    except ValueError:
        return None, None, "A potência deve ser um número válido."

    if unidade == "cv":
        potencia_novo = int(round(potencia_valor_original * 0.7355))
        return potencia_novo, (
            f"Potência convertida: {potencia_valor_original} cv → "
            f"{potencia_novo} kW"
        ), None

    potencia_novo = int(round(potencia_valor_original))
    return potencia_novo, None, None

# ---------------------------------------------------------------------------
# SQL — Operadores
# standalone: widget_operadores.py → carregar_lista_operadores + salvar_alteracoes + apagar_operador
# ---------------------------------------------------------------------------
_SQL_OP_LISTA = (
    "SELECT id, nome, email FROM tb_operador_telemetria ORDER BY nome ASC"
)
_SQL_OP_DETALHE = """
    SELECT id, nome, numero_cadastro, email, data
    FROM tb_operador_telemetria WHERE id = %s
"""
_SQL_OP_UPDATE = """
    UPDATE tb_operador_telemetria
    SET nome = %s, email = %s, numero_cadastro = %s
    WHERE id = %s
"""
_SQL_OP_CHECK_VINC = """
    SELECT rotulo FROM tb_intervencao
    WHERE operador_telemetria = %s AND rotulo NOT LIKE '999%%'
    ORDER BY rotulo
"""
_SQL_OP_DEL_STEP1 = """
    UPDATE tb_intervencao
    SET operador_telemetria = NULL, rotulo = rotulo || '#'
    WHERE operador_telemetria = %s
"""
_SQL_OP_DEL_STEP2 = "DELETE FROM tb_operador_telemetria WHERE id = %s"

# standalone: widget_operadores.py → _gerar_excel_operadores (somente_ativos=False)
_SQL_OP_EXPORT = """
    SELECT row_number() OVER (ORDER BY nome)::integer AS seq
         , nome
         , email
         , numero_cadastro
         , CASE WHEN numero_cadastro IS NULL THEN 'Outorgado' ELSE 'Não outorgado' END
         , data
    FROM public.tb_operador_telemetria
    ORDER BY nome
"""

# ---------------------------------------------------------------------------
# SQL — Medidores
# standalone: widget_medidores.py → buscar_medidores + buscar_medidores_autocomplete
# ---------------------------------------------------------------------------
_SQL_MED_AUTO = {
    "Rótulo":
        "SELECT DISTINCT rotulo FROM tb_intervencao"
        " WHERE LOWER(rotulo::text) LIKE LOWER(%s) ORDER BY rotulo LIMIT 10",
    "Usuário":
        "SELECT DISTINCT nome_usuario FROM view_ft_intervencao"
        " WHERE LOWER(nome_usuario) LIKE LOWER(%s) ORDER BY nome_usuario LIMIT 10",
    "CNARH":
        "SELECT DISTINCT nu_cnarh FROM view_ft_intervencao"
        " WHERE LOWER(nu_cnarh) LIKE LOWER(%s) ORDER BY nu_cnarh LIMIT 10",
    "Operador":
        "SELECT DISTINCT operador FROM view_usuario_operador_id_rotulo"
        " WHERE operador IS NOT NULL AND LOWER(operador) LIKE LOWER(%s) ORDER BY operador LIMIT 10",
    "UAM":
        "SELECT DISTINCT nmautomonit FROM ft_uam_buffer"
        " WHERE LOWER(nmautomonit) LIKE LOWER(%s) ORDER BY nmautomonit LIMIT 10",
    "Sistema Hídrico":
        "SELECT DISTINCT bafnm FROM ft_sishidrico_buffer"
        " WHERE LOWER(bafnm) LIKE LOWER(%s) ORDER BY bafnm LIMIT 10",
}

_SQL_MED_BUSCA = {
    "Rótulo": """
        SELECT i.id, i.rotulo,
               MAX(u.nome_usuario) AS nome_usuario,
               MAX(o.nome) AS nome_operador,
               STRING_AGG(DISTINCT u.codigo_interferencia::text, ', ' ORDER BY u.codigo_interferencia::text) AS codigo_interferencia
        FROM tb_intervencao i
        LEFT JOIN tb_intervencao_interferencia a ON i.id = a.intervencao_id
        LEFT JOIN tb_interferencia u ON a.interferencia_id = u.id
        LEFT JOIN tb_operador_telemetria o ON i.operador_telemetria = o.id
        WHERE LOWER(i.rotulo::text) LIKE LOWER(%s)
        GROUP BY i.id, i.rotulo
        ORDER BY i.rotulo
    """,
    "Usuário": """
        SELECT intervencao_id,
               MAX(rotulo_intervencao_medidor) AS rotulo_intervencao_medidor,
               MAX(usuario) AS usuario,
               MAX(operador) AS operador,
               STRING_AGG(DISTINCT nu_interferencia_cnarh::text, ', ' ORDER BY nu_interferencia_cnarh::text) AS nu_interferencia_cnarh
        FROM view_usuario_operador_id_rotulo
        WHERE LOWER(usuario) LIKE LOWER(%s)
          AND rotulo_intervencao_medidor !~~ '%%999%%'
          AND rotulo_intervencao_medidor !~~ 'VERDE GRANDE%%'
          AND rotulo_intervencao_medidor !~~ '%%#'
        GROUP BY intervencao_id
        ORDER BY MAX(rotulo_intervencao_medidor)
    """,
    "CNARH": """
        SELECT intervencao_id,
               MAX(rotulo_intervencao_medidor) AS rotulo_intervencao_medidor,
               MAX(usuario) AS usuario,
               MAX(operador) AS operador,
               STRING_AGG(DISTINCT nu_interferencia_cnarh::text, ', ' ORDER BY nu_interferencia_cnarh::text) AS nu_interferencia_cnarh
        FROM view_usuario_operador_id_rotulo
        WHERE LOWER(nu_cnarh) LIKE LOWER(%s)
          AND rotulo_intervencao_medidor !~~ '%%999%%'
          AND rotulo_intervencao_medidor !~~ 'VERDE GRANDE%%'
          AND rotulo_intervencao_medidor !~~ '%%#'
        GROUP BY intervencao_id
        ORDER BY MAX(rotulo_intervencao_medidor)
    """,
    "Operador": """
        SELECT intervencao_id,
               MAX(rotulo_intervencao_medidor) AS rotulo_intervencao_medidor,
               MAX(usuario) AS usuario,
               MAX(operador) AS operador,
               STRING_AGG(DISTINCT nu_interferencia_cnarh::text, ', ' ORDER BY nu_interferencia_cnarh::text) AS nu_interferencia_cnarh
        FROM view_usuario_operador_id_rotulo
        WHERE LOWER(operador) LIKE LOWER(%s)
          AND rotulo_intervencao_medidor !~~ '%%999%%'
          AND rotulo_intervencao_medidor !~~ 'VERDE GRANDE%%'
          AND rotulo_intervencao_medidor !~~ '%%#'
        GROUP BY intervencao_id
        ORDER BY MAX(rotulo_intervencao_medidor)
    """,
    "UAM": """
        SELECT v.id,
               MAX(v.rotulo_medidor) AS rotulo_medidor,
               MAX(v.nome_usuario) AS nome_usuario,
               MAX(v.nome_operador) AS nome_operador,
               STRING_AGG(DISTINCT v.nu_interferencia_cnarh::text, ', ' ORDER BY v.nu_interferencia_cnarh::text) AS nu_interferencia_cnarh
        FROM view_ft_intervencao v
        JOIN ft_uam_buffer s ON ST_Intersects(v.geom, ST_Transform(s.geom, 4326))
        WHERE LOWER(s.nmautomonit) LIKE LOWER(%s)
          AND v.rotulo_medidor !~~ '%%999%%'
          AND v.rotulo_medidor !~~ 'VERDE GRANDE%%'
          AND v.rotulo_medidor !~~ '%%#'
        GROUP BY v.id
        ORDER BY MAX(v.rotulo_medidor)
    """,
    "Sistema Hídrico": """
        SELECT v.id,
               MAX(v.rotulo_medidor) AS rotulo_medidor,
               MAX(v.nome_usuario) AS nome_usuario,
               MAX(v.nome_operador) AS nome_operador,
               STRING_AGG(DISTINCT v.nu_interferencia_cnarh::text, ', ' ORDER BY v.nu_interferencia_cnarh::text) AS nu_interferencia_cnarh
        FROM view_ft_intervencao v
        JOIN ft_sishidrico_buffer s ON ST_Intersects(v.geom, ST_Transform(s.geom, 4326))
        WHERE LOWER(s.bafnm) LIKE LOWER(%s)
          AND v.rotulo_medidor !~~ '%%999%%'
          AND v.rotulo_medidor !~~ 'VERDE GRANDE%%'
          AND v.rotulo_medidor !~~ '%%#'
        GROUP BY v.id
        ORDER BY MAX(v.rotulo_medidor)
    """,
}

# standalone: widget_medidores.py → buscar_medidores_por_operador_id (busca por ID exato)
_SQL_MED_POR_OP_ID = """
    SELECT i.id, i.rotulo,
           MAX(u.nome_usuario) AS nome_usuario,
           MAX(o.nome)         AS nome_operador,
           STRING_AGG(DISTINCT u.codigo_interferencia::text, ', '
                      ORDER BY u.codigo_interferencia::text) AS nu_interferencia_cnarh
    FROM tb_intervencao i
    LEFT JOIN tb_intervencao_interferencia a ON i.id = a.intervencao_id
    LEFT JOIN tb_interferencia u ON a.interferencia_id = u.id
    LEFT JOIN tb_operador_telemetria o ON i.operador_telemetria = o.id
    WHERE i.operador_telemetria = %s
      AND i.rotulo !~~ '%%999%%'
      AND i.rotulo !~~ 'VERDE GRANDE%%'
    GROUP BY i.id, i.rotulo
    ORDER BY i.rotulo
"""

# standalone: widget_medidores.py → carregar_dados_medidor
_SQL_MED_DETALHE = """
    SELECT
        i.id, i.rotulo, i.vazao_nominal, i.potencia,
        i.tipo_medidor_id, i.modo_transmissao_id, i.operador_telemetria,
        inf.codigo_interferencia, inf.nome_usuario, inf.numero_cadastro,
        tm.descricao, mt.descricao, ot.nome, ot.email,
        ci.codigo_uc
    FROM tb_intervencao i
    LEFT JOIN tb_intervencao_interferencia ii ON i.id = ii.intervencao_id
    LEFT JOIN tb_interferencia inf ON ii.interferencia_id = inf.id
    LEFT JOIN tb_tipo_medidor tm ON i.tipo_medidor_id = tm.id
    LEFT JOIN tb_modo_transmissao mt ON i.modo_transmissao_id = mt.id
    LEFT JOIN tb_operador_telemetria ot ON i.operador_telemetria = ot.id
    LEFT JOIN tb_codigo_uc_intervencao ci ON i.id = ci.intervencao_id
    WHERE i.id = %s
"""
# standalone: widget_medidores.py → salvar_alteracoes
_SQL_MED_UPDATE = """
    UPDATE tb_intervencao
    SET vazao_nominal = %s, potencia = %s,
        tipo_medidor_id = %s, modo_transmissao_id = %s,
        operador_telemetria = %s
    WHERE id = %s
"""
# standalone: widget_medidores.py → desativar_medidores
_SQL_MED_DESATIV = """
    UPDATE tb_intervencao
    SET operador_telemetria = NULL, rotulo = rotulo || '#'
    WHERE id = ANY(%s)
"""
# standalone: widget_medidores.py → abrir_dialogo_reativacao
_SQL_MED_REATIV = """
    UPDATE tb_intervencao
    SET operador_telemetria = %s,
        rotulo = REPLACE(rotulo, '#', '')
    WHERE id = ANY(%s)
"""
# web-only: alterar operador em lote sem modificar rotulo/status
_SQL_MED_OP_LOTE = """
    UPDATE tb_intervencao
    SET operador_telemetria = %s
    WHERE id = ANY(%s)
"""
# standalone: widget_medidores.py → _gerar_excel_medidores (_cols_excel)
# Dois aliases — sem .format(), filtros de teste em ambos (%%999%%, VERDE GRANDE%%, %%#)
_SQL_MED_EXPORT_TODOS = """
    SELECT DISTINCT
           v.id, v.nome_usuario, v.nome_operador,
           v.nu_interferencia_cnarh, v.nu_cnarh, v.rotulo_medidor,
           v.vazao_nominal, v.potencia, v.tipo_medidor, v.modo_transmissao
    FROM public.view_ft_intervencao v
    WHERE v.rotulo_medidor !~~ '%%999%%'
      AND v.rotulo_medidor !~~ 'VERDE GRANDE%%'
      AND v.rotulo_medidor !~~ '%%#'
    ORDER BY v.nome_usuario, v.rotulo_medidor
"""

_SQL_MED_EXPORT_BUSCA = """
    SELECT DISTINCT
           v.id, v.nome_usuario, v.nome_operador,
           v.nu_interferencia_cnarh, v.nu_cnarh, v.rotulo_medidor,
           v.vazao_nominal, v.potencia, v.tipo_medidor, v.modo_transmissao
    FROM public.view_ft_intervencao v
    WHERE v.id = ANY(%s)
      AND v.rotulo_medidor !~~ '%%999%%'
      AND v.rotulo_medidor !~~ 'VERDE GRANDE%%'
      AND v.rotulo_medidor !~~ '%%#'
    ORDER BY v.nome_usuario, v.rotulo_medidor
"""

# standalone: widget_operadores.py → _gerar_excel_operadores(somente_ativos=True)
# Operadores com transmissão ativa (consumo_diario > 0 em medidores reais).
_SQL_OP_EXPORT_ATIVOS = """
    SELECT row_number() OVER (ORDER BY ot.nome)::integer AS id
         , ot.nome, ot.email, ot.numero_cadastro
         , CASE WHEN ot.numero_cadastro IS NULL THEN 'Outorgado'::text
                ELSE 'Não outorgado' END AS tipo_operador
         , ot.data AS data_cadastro
         , (SELECT STRING_AGG(DISTINCT i2.rotulo::text, ', ' ORDER BY i2.rotulo::text)
            FROM public.tb_intervencao i2
            WHERE i2.operador_telemetria = ot.id
              AND i2.rotulo::text LIKE '%%999%%') AS ds_medidores_teste
         , (SELECT STRING_AGG(DISTINCT i2.rotulo::text, ', ' ORDER BY i2.rotulo::text)
            FROM public.tb_intervencao i2
            JOIN public.tb_telemetria_intervencao_diaria ttid2 ON ttid2.intervencao_id = i2.id
            WHERE i2.operador_telemetria = ot.id
              AND i2.rotulo::text NOT LIKE '%%999%%'
              AND i2.rotulo::text NOT LIKE 'VERDE GRANDE%%'
              AND i2.rotulo::text NOT LIKE '%%#'
              AND ttid2.consumo_diario > 0) AS ds_medidores_reais
         , (SELECT STRING_AGG(DISTINCT inf2.numero_cadastro::text, ', '
                              ORDER BY inf2.numero_cadastro::text)
            FROM public.tb_intervencao i2
            JOIN public.tb_telemetria_intervencao_diaria ttid2 ON ttid2.intervencao_id = i2.id
            JOIN public.tb_intervencao_interferencia ii2 ON ii2.intervencao_id = i2.id
            JOIN public.tb_interferencia inf2 ON inf2.id = ii2.interferencia_id
            WHERE i2.operador_telemetria = ot.id
              AND i2.rotulo::text NOT LIKE '%%999%%'
              AND i2.rotulo::text NOT LIKE 'VERDE GRANDE%%'
              AND i2.rotulo::text NOT LIKE '%%#'
              AND inf2.numero_cadastro NOT LIKE 'TESTE'
              AND ttid2.consumo_diario > 0) AS cnarhs_reais
         , (SELECT MAX(ttid2.data)
            FROM public.tb_intervencao i2
            JOIN public.tb_telemetria_intervencao_diaria ttid2 ON ttid2.intervencao_id = i2.id
            WHERE i2.operador_telemetria = ot.id
              AND i2.rotulo::text NOT LIKE '%%999%%'
              AND i2.rotulo::text NOT LIKE 'VERDE GRANDE%%'
              AND i2.rotulo::text NOT LIKE '%%#'
              AND ttid2.consumo_diario > 0) AS ultima_data
    FROM public.tb_operador_telemetria ot
    WHERE ot.id IN (
        SELECT DISTINCT i.operador_telemetria
        FROM public.tb_intervencao i
        JOIN public.tb_telemetria_intervencao_diaria ttid ON ttid.intervencao_id = i.id
        WHERE i.rotulo::text NOT LIKE '%%999%%'
          AND i.rotulo::text NOT LIKE 'VERDE GRANDE%%'
          AND i.rotulo::text NOT LIKE '%%#'
          AND i.longitude IS NOT NULL AND i.latitude IS NOT NULL
          AND ttid.consumo_diario > 0
    )
"""

# standalone: widget_medidores.py → _gerar_excel_medidores_periodo (intervalo de datas).
# Parâmetros nomeados (dict): mp_ini, mp_fim, p_ini, p_fim. Sem filtro de busca.
_SQL_MED_EXPORT_PERIODO = """
WITH interferencias_base AS (
    SELECT _vuoir.nu_cnarh, _vuoir.nu_interferencia_cnarh, _vuoir.usuario,
           _vuoir.rotulo_intervencao_medidor, _vuoir.longitude, _vuoir.latitude,
           _vuoir.intervencao_id
    FROM public.view_usuario_operador_id_rotulo _vuoir
    WHERE _vuoir.rotulo_intervencao_medidor !~~ '%%999%%'
      AND _vuoir.rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND _vuoir.rotulo_intervencao_medidor !~~ '%%#'
      AND _vuoir.longitude IS NOT NULL AND _vuoir.latitude IS NOT NULL
),
metricas_telemetria AS (
    SELECT t.intervencao_id,
           MIN(t.data) FILTER (WHERE t.consumo_diario > 0) AS data_inicio,
           MAX(t.data) FILTER (WHERE t.consumo_diario > 0) AS data_fim,
           COUNT(DISTINCT t.data) FILTER (WHERE t.consumo_diario > 0) AS nu_dias,
           COUNT(DISTINCT t.data) FILTER (
               WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
           ) AS nu_dias_periodo,
           MAX(t.data) FILTER (
               WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
           ) AS ultima_data_dado,
           ((%(mp_fim)s::date - %(mp_ini)s::date + 1)
            - COUNT(DISTINCT t.data) FILTER (
                WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
            )) AS nu_dias_sem_dados
    FROM public.tb_telemetria_intervencao_diaria t
    WHERE EXISTS (SELECT 1 FROM interferencias_base i WHERE i.intervencao_id = t.intervencao_id)
    GROUP BY t.intervencao_id
),
dias_com_dado AS (
    SELECT DISTINCT t.intervencao_id, t.data::date AS dia
    FROM public.tb_telemetria_intervencao_diaria t
    WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
      AND EXISTS (SELECT 1 FROM interferencias_base i WHERE i.intervencao_id = t.intervencao_id)
),
calendario_periodo AS (
    SELECT m.intervencao_id, g.dia::date AS dia
    FROM metricas_telemetria m
    CROSS JOIN LATERAL generate_series(%(mp_ini)s::date, %(mp_fim)s::date, INTERVAL '1 day') AS g(dia)
),
dias_sem_dado AS (
    SELECT c.intervencao_id, c.dia,
           c.dia - (ROW_NUMBER() OVER (PARTITION BY c.intervencao_id ORDER BY c.dia))::int AS grp
    FROM calendario_periodo c
    LEFT JOIN dias_com_dado d ON d.intervencao_id = c.intervencao_id AND d.dia = c.dia
    WHERE d.dia IS NULL
),
seq_max AS (
    SELECT intervencao_id, MAX(cnt) AS max_dias_seq_sem_dados
    FROM (SELECT intervencao_id, grp, COUNT(*) AS cnt FROM dias_sem_dado GROUP BY intervencao_id, grp) sub
    GROUP BY intervencao_id
),
dados_empreendimento AS (
    SELECT i.*, mt.data_inicio, mt.data_fim, mt.nu_dias, mt.nu_dias_periodo,
           mt.nu_dias_sem_dados, mt.ultima_data_dado,
           COALESCE(sq.max_dias_seq_sem_dados, 0) AS max_dias_seq_sem_dados,
           CASE WHEN b.nome_empreendimento IS NOT NULL THEN b.nome_empreendimento
                WHEN c.nome_empreendimento IS NOT NULL THEN c.nome_empreendimento
                ELSE sfi.nome_empreendimento END AS nome_empreendimento,
           COALESCE(b.longitude, c.longitude) AS lon_emp,
           COALESCE(b.latitude,  c.latitude)  AS lat_emp,
           i.longitude AS lon_a, i.latitude AS lat_a,
           b.nmautomonit AS nmautomonit_b,
           (b.codigo_interferencia IS NOT NULL) AS tem_mapserver,
           (c.codigo_interferencia IS NOT NULL) AS tem_captacao
    FROM interferencias_base i
    LEFT JOIN metricas_telemetria mt ON mt.intervencao_id = i.intervencao_id
    LEFT JOIN seq_max sq ON sq.intervencao_id = i.intervencao_id
    LEFT JOIN public.tb_mapserver_obrigatoriedade b ON b.codigo_interferencia = i.nu_interferencia_cnarh::integer
    LEFT JOIN public.tb_captacao_obrigatorios c ON c.codigo_interferencia = i.nu_interferencia_cnarh::integer
    LEFT JOIN public.tb_mv_sfi_cnarh40 sfi ON sfi.codigo_interferencia = i.nu_interferencia_cnarh::integer
       AND b.codigo_interferencia IS NULL AND c.codigo_interferencia IS NULL
),
uam_priorizado AS (
    SELECT d.*,
           CASE WHEN d.nmautomonit_b IS NOT NULL THEN d.nmautomonit_b
                WHEN uam_emp.nmautomonit IS NOT NULL THEN uam_emp.nmautomonit
                WHEN uam_a.nmautomonit IS NOT NULL THEN uam_a.nmautomonit
                ELSE NULL END AS nome_uam
    FROM dados_empreendimento d
    LEFT JOIN LATERAL (
        SELECT nmautomonit FROM public.ft_uam_buffer
        WHERE d.lon_emp IS NOT NULL AND d.lat_emp IS NOT NULL
          AND ST_Intersects(ST_Transform(ST_SetSRID(ST_MakePoint(d.lon_emp, d.lat_emp), 4326), 4674), geom)
        LIMIT 1
    ) uam_emp ON (d.tem_mapserver OR d.tem_captacao)
    LEFT JOIN LATERAL (
        SELECT nmautomonit FROM public.ft_uam_buffer
        WHERE (d.nmautomonit_b IS NULL AND uam_emp.nmautomonit IS NULL)
          AND ST_Intersects(ST_Transform(ST_SetSRID(ST_MakePoint(d.lon_a, d.lat_a), 4326), 4674), geom)
        LIMIT 1
    ) uam_a ON TRUE
)
SELECT nu_cnarh,
       STRING_AGG(DISTINCT nu_interferencia_cnarh::text, ',' ORDER BY nu_interferencia_cnarh::text) AS codigo_interferencia,
       usuario AS nome_usuario,
       MAX(nome_empreendimento) AS nome_empreendimento,
       rotulo_intervencao_medidor AS rotulo_medidor,
       MAX(nome_uam) AS nome_uam,
       MIN(data_inicio) AS data_inicio_atividade,
       SUM(nu_dias) AS total_dias,
       SUM(nu_dias_periodo) AS total_dias_periodo,
       SUM(nu_dias_sem_dados) AS total_dias_sem_dados,
       MAX(max_dias_seq_sem_dados) AS max_seq_dias_sem_dados,
       MAX(ultima_data_dado) AS ultima_data_dado
FROM uam_priorizado
GROUP BY nu_cnarh, usuario, rotulo_intervencao_medidor
HAVING MIN(data_inicio) IS NOT NULL
   AND MIN(data_inicio) <= %(p_fim)s
   AND MAX(data_fim)    >= %(p_ini)s
ORDER BY rotulo_intervencao_medidor
"""

# Variante: mesmo CTE acima, mas restrito aos medidores da busca (%(ids_busca)s).
_SQL_MED_EXPORT_PERIODO_BUSCA = """
WITH interferencias_base AS (
    SELECT _vuoir.nu_cnarh, _vuoir.nu_interferencia_cnarh, _vuoir.usuario,
           _vuoir.rotulo_intervencao_medidor, _vuoir.longitude, _vuoir.latitude,
           _vuoir.intervencao_id
    FROM public.view_usuario_operador_id_rotulo _vuoir
    WHERE _vuoir.rotulo_intervencao_medidor !~~ '%%999%%'
      AND _vuoir.rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND _vuoir.rotulo_intervencao_medidor !~~ '%%#'
      AND _vuoir.longitude IS NOT NULL AND _vuoir.latitude IS NOT NULL
      AND _vuoir.intervencao_id = ANY(%(ids_busca)s)
),
metricas_telemetria AS (
    SELECT t.intervencao_id,
           MIN(t.data) FILTER (WHERE t.consumo_diario > 0) AS data_inicio,
           MAX(t.data) FILTER (WHERE t.consumo_diario > 0) AS data_fim,
           COUNT(DISTINCT t.data) FILTER (WHERE t.consumo_diario > 0) AS nu_dias,
           COUNT(DISTINCT t.data) FILTER (
               WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
           ) AS nu_dias_periodo,
           MAX(t.data) FILTER (
               WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
           ) AS ultima_data_dado,
           ((%(mp_fim)s::date - %(mp_ini)s::date + 1)
            - COUNT(DISTINCT t.data) FILTER (
                WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
            )) AS nu_dias_sem_dados
    FROM public.tb_telemetria_intervencao_diaria t
    WHERE EXISTS (SELECT 1 FROM interferencias_base i WHERE i.intervencao_id = t.intervencao_id)
    GROUP BY t.intervencao_id
),
dias_com_dado AS (
    SELECT DISTINCT t.intervencao_id, t.data::date AS dia
    FROM public.tb_telemetria_intervencao_diaria t
    WHERE t.consumo_diario > 0 AND t.data >= %(mp_ini)s AND t.data <= %(mp_fim)s
      AND EXISTS (SELECT 1 FROM interferencias_base i WHERE i.intervencao_id = t.intervencao_id)
),
calendario_periodo AS (
    SELECT m.intervencao_id, g.dia::date AS dia
    FROM metricas_telemetria m
    CROSS JOIN LATERAL generate_series(%(mp_ini)s::date, %(mp_fim)s::date, INTERVAL '1 day') AS g(dia)
),
dias_sem_dado AS (
    SELECT c.intervencao_id, c.dia,
           c.dia - (ROW_NUMBER() OVER (PARTITION BY c.intervencao_id ORDER BY c.dia))::int AS grp
    FROM calendario_periodo c
    LEFT JOIN dias_com_dado d ON d.intervencao_id = c.intervencao_id AND d.dia = c.dia
    WHERE d.dia IS NULL
),
seq_max AS (
    SELECT intervencao_id, MAX(cnt) AS max_dias_seq_sem_dados
    FROM (SELECT intervencao_id, grp, COUNT(*) AS cnt FROM dias_sem_dado GROUP BY intervencao_id, grp) sub
    GROUP BY intervencao_id
),
dados_empreendimento AS (
    SELECT i.*, mt.data_inicio, mt.data_fim, mt.nu_dias, mt.nu_dias_periodo,
           mt.nu_dias_sem_dados, mt.ultima_data_dado,
           COALESCE(sq.max_dias_seq_sem_dados, 0) AS max_dias_seq_sem_dados,
           CASE WHEN b.nome_empreendimento IS NOT NULL THEN b.nome_empreendimento
                WHEN c.nome_empreendimento IS NOT NULL THEN c.nome_empreendimento
                ELSE sfi.nome_empreendimento END AS nome_empreendimento,
           COALESCE(b.longitude, c.longitude) AS lon_emp,
           COALESCE(b.latitude,  c.latitude)  AS lat_emp,
           i.longitude AS lon_a, i.latitude AS lat_a,
           b.nmautomonit AS nmautomonit_b,
           (b.codigo_interferencia IS NOT NULL) AS tem_mapserver,
           (c.codigo_interferencia IS NOT NULL) AS tem_captacao
    FROM interferencias_base i
    LEFT JOIN metricas_telemetria mt ON mt.intervencao_id = i.intervencao_id
    LEFT JOIN seq_max sq ON sq.intervencao_id = i.intervencao_id
    LEFT JOIN public.tb_mapserver_obrigatoriedade b ON b.codigo_interferencia = i.nu_interferencia_cnarh::integer
    LEFT JOIN public.tb_captacao_obrigatorios c ON c.codigo_interferencia = i.nu_interferencia_cnarh::integer
    LEFT JOIN public.tb_mv_sfi_cnarh40 sfi ON sfi.codigo_interferencia = i.nu_interferencia_cnarh::integer
       AND b.codigo_interferencia IS NULL AND c.codigo_interferencia IS NULL
),
uam_priorizado AS (
    SELECT d.*,
           CASE WHEN d.nmautomonit_b IS NOT NULL THEN d.nmautomonit_b
                WHEN uam_emp.nmautomonit IS NOT NULL THEN uam_emp.nmautomonit
                WHEN uam_a.nmautomonit IS NOT NULL THEN uam_a.nmautomonit
                ELSE NULL END AS nome_uam
    FROM dados_empreendimento d
    LEFT JOIN LATERAL (
        SELECT nmautomonit FROM public.ft_uam_buffer
        WHERE d.lon_emp IS NOT NULL AND d.lat_emp IS NOT NULL
          AND ST_Intersects(ST_Transform(ST_SetSRID(ST_MakePoint(d.lon_emp, d.lat_emp), 4326), 4674), geom)
        LIMIT 1
    ) uam_emp ON (d.tem_mapserver OR d.tem_captacao)
    LEFT JOIN LATERAL (
        SELECT nmautomonit FROM public.ft_uam_buffer
        WHERE (d.nmautomonit_b IS NULL AND uam_emp.nmautomonit IS NULL)
          AND ST_Intersects(ST_Transform(ST_SetSRID(ST_MakePoint(d.lon_a, d.lat_a), 4326), 4674), geom)
        LIMIT 1
    ) uam_a ON TRUE
)
SELECT nu_cnarh,
       STRING_AGG(DISTINCT nu_interferencia_cnarh::text, ',' ORDER BY nu_interferencia_cnarh::text) AS codigo_interferencia,
       usuario AS nome_usuario,
       MAX(nome_empreendimento) AS nome_empreendimento,
       rotulo_intervencao_medidor AS rotulo_medidor,
       MAX(nome_uam) AS nome_uam,
       MIN(data_inicio) AS data_inicio_atividade,
       SUM(nu_dias) AS total_dias,
       SUM(nu_dias_periodo) AS total_dias_periodo,
       SUM(nu_dias_sem_dados) AS total_dias_sem_dados,
       MAX(max_dias_seq_sem_dados) AS max_seq_dias_sem_dados,
       MAX(ultima_data_dado) AS ultima_data_dado
FROM uam_priorizado
GROUP BY nu_cnarh, usuario, rotulo_intervencao_medidor
HAVING MIN(data_inicio) IS NOT NULL
   AND MIN(data_inicio) <= %(p_fim)s
   AND MAX(data_fim)    >= %(p_ini)s
ORDER BY rotulo_intervencao_medidor
"""


# ---------------------------------------------------------------------------
# Helpers — XLSX
# standalone: _gerar_excel_operadores / _gerar_excel_medidores
# ---------------------------------------------------------------------------
def _xlsx_operadores(linhas: list) -> BytesIO:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    cols     = ["ID", "Nome", "E-mail", "Nº Cadastro / CPF / CNPJ", "Operador", "Data de Cadastro"]
    widths   = [6, 40, 38, 22, 26, 18]
    n        = len(cols)
    last_col = get_column_letter(n)

    f_header = Font(bold=True, size=10, color="ffffff")
    f_title  = Font(bold=True, size=13, color="175cc3")
    f_sub    = Font(size=10, italic=True, color="495057")
    f_data   = Font(size=10)
    fill_hdr = PatternFill("solid", fgColor="175cc3")
    fill_alt = PatternFill("solid", fgColor="eaf2ff")
    a_ctr    = Alignment(horizontal="center", vertical="center", wrap_text=True)
    a_lft    = Alignment(horizontal="left",   vertical="center", wrap_text=True)
    border   = Border(**{s: Side(style="thin") for s in ("left", "right", "top", "bottom")})

    wb = Workbook(); ws = wb.active; ws.title = "Operadores"

    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = "Lista de Operadores de Telemetria Cadastrados"
    ws["A1"].font = f_title; ws["A1"].alignment = a_ctr
    ws.row_dimensions[1].height = 22

    ws.merge_cells(f"A2:{last_col}2")
    ws["A2"] = (f"Gerado em: {datetime.now().strftime('%d/%m/%Y  %H:%M:%S')}"
                f"  –  Total: {len(linhas)} operador(es)")
    ws["A2"].font = f_sub; ws["A2"].alignment = a_ctr
    ws.row_dimensions[2].height = 18

    for ci, cab in enumerate(cols, 1):
        c = ws.cell(row=3, column=ci, value=cab)
        c.font = f_header; c.fill = fill_hdr; c.alignment = a_ctr; c.border = border
    ws.row_dimensions[3].height = 20

    for ri, row in enumerate(linhas, 4):
        seq, nome, email, num_cad, tipo, data_cad = row
        ds = (data_cad.strftime("%d/%m/%Y") if hasattr(data_cad, "strftime")
              else str(data_cad or "—"))
        vals = [seq, nome or "—", email or "—", num_cad or "—", tipo or "—", ds]
        alt  = fill_alt if ri % 2 == 0 else None
        for ci, v in enumerate(vals, 1):
            c = ws.cell(row=ri, column=ci, value=v)
            c.font = f_data; c.border = border
            if alt: c.fill = alt
            c.alignment = a_ctr if ci == 1 else a_lft

    for ci, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.freeze_panes = "A4"

    rod_row = len(linhas) + 5
    ws.merge_cells(f"A{rod_row}:{last_col}{rod_row}")
    c = ws.cell(row=rod_row, column=1,
                value="Sistema DURH Diária por Telemetria (SFI/ANA) – Relatório gerado automaticamente")
    c.font = Font(size=8, italic=True, color="888888"); c.alignment = a_ctr

    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return buf


def _xlsx_medidores(linhas: list, titulo: str) -> BytesIO:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    cols   = ["ID", "Usuário", "Operador", "CNARH Interferência", "CNARH Medidor",
              "Rótulo Medidor", "Vazão (m³/s)", "Potência (kW)", "Tipo Medidor", "Modo Transmissão"]
    widths = [6, 30, 26, 18, 18, 22, 14, 12, 20, 20]
    n      = len(cols)
    last_col = get_column_letter(n)

    f_header = Font(bold=True, size=10, color="ffffff")
    f_title  = Font(bold=True, size=13, color="175cc3")
    f_sub    = Font(size=10, italic=True, color="495057")
    f_data   = Font(size=10)
    fill_hdr = PatternFill("solid", fgColor="175cc3")
    fill_alt = PatternFill("solid", fgColor="eaf2ff")
    a_ctr    = Alignment(horizontal="center", vertical="center", wrap_text=True)
    a_lft    = Alignment(horizontal="left",   vertical="center", wrap_text=True)
    border   = Border(**{s: Side(style="thin") for s in ("left", "right", "top", "bottom")})

    wb = Workbook(); ws = wb.active; ws.title = "Medidores"

    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = titulo
    ws["A1"].font = f_title; ws["A1"].alignment = a_ctr
    ws.row_dimensions[1].height = 22

    ws.merge_cells(f"A2:{last_col}2")
    ws["A2"] = (f"Gerado em: {datetime.now().strftime('%d/%m/%Y  %H:%M:%S')}"
                f"  –  Total: {len(linhas)} medidor(es)")
    ws["A2"].font = f_sub; ws["A2"].alignment = a_ctr
    ws.row_dimensions[2].height = 18

    for ci, cab in enumerate(cols, 1):
        c = ws.cell(row=3, column=ci, value=cab)
        c.font = f_header; c.fill = fill_hdr; c.alignment = a_ctr; c.border = border
    ws.row_dimensions[3].height = 20

    for ri, row in enumerate(linhas, 4):
        id_, usuario, operador, cnarh_i, cnarh_m, rotulo, vazao, pot, tipo, modo = row
        vals = [id_, usuario or "—", operador or "—", cnarh_i or "—", cnarh_m or "—",
                rotulo or "—",
                float(vazao) if vazao is not None else 0,
                int(pot)     if pot   is not None else 0,
                tipo or "—", modo or "—"]
        alt  = fill_alt if ri % 2 == 0 else None
        for ci, v in enumerate(vals, 1):
            c = ws.cell(row=ri, column=ci, value=v)
            c.font = f_data; c.border = border
            if alt: c.fill = alt
            c.alignment = a_ctr if ci in (1, 7, 8) else a_lft

    for ci, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.freeze_panes = "A4"

    rod_row = len(linhas) + 5
    ws.merge_cells(f"A{rod_row}:{last_col}{rod_row}")
    c = ws.cell(row=rod_row, column=1,
                value="Sistema DURH Diária por Telemetria (SFI/ANA) – Relatório gerado automaticamente")
    c.font = Font(size=8, italic=True, color="888888"); c.alignment = a_ctr

    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# XLSX genérico — usado pelos escopos "Com transmissão ativa" (operadores)
# e "Por período de atividade" (medidores). standalone: mesmo layout/estilos.
# ---------------------------------------------------------------------------
def _d_br(v) -> str:
    return v.strftime("%d/%m/%Y") if hasattr(v, "strftime") else (str(v) if v else "—")


def _sanitizar(texto: str) -> str:
    import unicodedata
    txt = unicodedata.normalize("NFKD", texto)
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    txt = re.sub(r"[^A-Za-z0-9_\-]", "_", txt)
    txt = re.sub(r"_+", "_", txt).strip("_")
    return txt.upper()


def _xlsx_generico(titulo, colunas, larguras, linhas, fmt_row,
                   header_hex="175cc3", title_hex="175cc3",
                   alt_hex="eaf2ff", unidade="registro(s)") -> BytesIO:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    n        = len(colunas)
    last_col = get_column_letter(n)
    f_header = Font(bold=True, size=10, color="ffffff")
    f_title  = Font(bold=True, size=13, color=title_hex)
    f_sub    = Font(size=10, italic=True, color="495057")
    f_data   = Font(size=10)
    fill_hdr = PatternFill("solid", fgColor=header_hex)
    fill_alt = PatternFill("solid", fgColor=alt_hex)
    a_ctr    = Alignment(horizontal="center", vertical="center", wrap_text=True)
    a_lft    = Alignment(horizontal="left",   vertical="center", wrap_text=True)
    border   = Border(**{s: Side(style="thin") for s in ("left", "right", "top", "bottom")})

    _sheet = re.sub(r'[\\/*?\[\]:]', '-', titulo)[:31]
    wb = Workbook(); ws = wb.active; ws.title = _sheet

    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = titulo; ws["A1"].font = f_title; ws["A1"].alignment = a_ctr
    ws.row_dimensions[1].height = 22

    ws.merge_cells(f"A2:{last_col}2")
    ws["A2"] = (f"Gerado em: {datetime.now().strftime('%d/%m/%Y  %H:%M:%S')}"
                f"  –  Total: {len(linhas)} {unidade}")
    ws["A2"].font = f_sub; ws["A2"].alignment = a_ctr
    ws.row_dimensions[2].height = 18

    for ci, cab in enumerate(colunas, 1):
        c = ws.cell(row=3, column=ci, value=cab)
        c.font = f_header; c.fill = fill_hdr; c.alignment = a_ctr; c.border = border
    ws.row_dimensions[3].height = 20

    for ri, row in enumerate(linhas, 4):
        alt = fill_alt if ri % 2 == 0 else None
        for ci, v in enumerate(fmt_row(row), 1):
            c = ws.cell(row=ri, column=ci, value=v)
            c.font = f_data; c.border = border
            if alt: c.fill = alt
            c.alignment = a_ctr if ci == 1 else a_lft

    for ci, w in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.freeze_panes = "A4"

    rod = len(linhas) + 5
    ws.merge_cells(f"A{rod}:{last_col}{rod}")
    c = ws.cell(row=rod, column=1,
                value="Sistema DURH Diária por Telemetria (SFI/ANA) – Relatório gerado automaticamente")
    c.font = Font(size=8, italic=True, color="888888"); c.alignment = a_ctr

    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return buf


_COLS_OP_ATIVOS = ["ID", "Nome", "E-mail", "Nº Cadastro / CPF / CNPJ", "Operador",
                   "Data de Cadastro", "Medidores de Teste", "Medidores Reais",
                   "CNARHs c/ Medidores Reais", "Última Data c/ Dado"]
_LARG_OP_ATIVOS = [6, 36, 34, 26, 16, 16, 26, 30, 35, 18]


def _fmt_op_ativos(r):
    return [r[0], r[1] or "—", r[2] or "—", r[3] or "—", r[4] or "—", _d_br(r[5]),
            r[6] or "—", r[7] or "—", r[8] or "—", _d_br(r[9])]


_COLS_MED_PERIODO = ["Nº CNARH", "Interferência(s) CNARH", "Usuário / Outorgado",
                     "Nome do Empreendimento", "Rótulo do Medidor", "UAM",
                     "Início Atividade", "Total Dias c/ Dados",
                     "Total Dias c/ Dados no Período", "Total Dias s/ Dados no Período",
                     "Dias Sequenciais s/ Dados", "Última Data c/ Dado"]
_LARG_MED_PERIODO = [18, 26, 36, 36, 26, 28, 16, 18, 22, 22, 20, 18]


def _fmt_med_periodo(r):
    return [r[0] or "—", r[1] or "—", r[2] or "—", r[3] or "—", r[4] or "—", r[5] or "—",
            _d_br(r[6]), int(r[7] or 0), int(r[8] or 0), int(r[9] or 0),
            int(r[10] or 0), _d_br(r[11])]


# ---------------------------------------------------------------------------
# Dados em cache
# ---------------------------------------------------------------------------
@st.cache_data(ttl=120, show_spinner=False)
def _lista_ops() -> list:
    return run_query(_SQL_OP_LISTA)


@st.cache_data(ttl=300, show_spinner=False)
def _equips() -> list:
    return run_query("SELECT id, descricao FROM tb_tipo_medidor ORDER BY descricao")


@st.cache_data(ttl=300, show_spinner=False)
def _modos_tx() -> list:
    return run_query("SELECT id, descricao FROM tb_modo_transmissao ORDER BY descricao")


@st.cache_data(ttl=120, show_spinner=False)
def _lista_ops_med() -> list:
    return run_query("SELECT id, nome, email FROM tb_operador_telemetria ORDER BY nome ASC")


# ===========================================================================
# TABS
# ===========================================================================
tab_op, tab_med = st.tabs(["Operadores", "Medidores"])


# ===========================================================================
# TAB 1 — OPERADORES
# standalone: WidgetOperadores (widget_operadores.py)
# ===========================================================================
with tab_op:
    st.markdown('<div class="section-title">Operadores de Telemetria</div>',
                unsafe_allow_html=True)

    try:
        ops = _lista_ops()
    except Exception as exc:
        st.error(f"Erro ao carregar operadores: {exc}")
        ops = []

    # ── Filtro + selectbox (standalone: combo_operadores editável) ───────────
    c_filt, c_sel = st.columns([1, 2])
    with c_filt:
        filtro = st.text_input("Filtrar por nome", key="op_filtro",
                               placeholder="Digite para filtrar...")

    ops_f = [(id_, n, e) for id_, n, e in ops if filtro.lower() in n.lower()] \
            if filtro else ops

    labels_f = ["-- Selecione um operador --"] + [f"{n}  ({e})" for _, n, e in ops_f]
    ids_f    = [None] + [id_ for id_, _, _ in ops_f]

    with c_sel:
        sel_idx = st.selectbox(
            f"Operadores ({len(ops_f)} encontrado{'s' if len(ops_f) != 1 else ''})",
            range(len(labels_f)),
            format_func=lambda i: labels_f[i],
            key="op_selectbox",
        )
    op_id_sel = ids_f[sel_idx]

    # Carrega dados quando a seleção muda
    if op_id_sel != st.session_state["cad.op_id"]:
        st.session_state["cad.op_id"]        = op_id_sel
        st.session_state["cad.op_row"]       = None
        st.session_state["cad.op_del_confirm"] = False
        st.session_state["cad.op_form_ver"]  = st.session_state.get("cad.op_form_ver", 0) + 1
        if op_id_sel:
            try:
                row = run_query(_SQL_OP_DETALHE, (op_id_sel,), fetchall=False)
                st.session_state["cad.op_row"] = row
            except Exception as exc:
                st.error(f"Erro ao carregar operador: {exc}")

    op_row = st.session_state.get("cad.op_row")

    if not op_id_sel or not op_row:
        st.info("Selecione um operador na lista acima para visualizar ou editar os dados.")
    else:
        # op_row: (id, nome, numero_cadastro, email, data)
        id_op, nome_op, num_cad_op, email_op, data_op = op_row
        data_str = (data_op.strftime("%d/%m/%Y")
                    if hasattr(data_op, "strftime") else str(data_op or ""))

        st.markdown('<div class="section-title">Dados do Operador</div>',
                    unsafe_allow_html=True)

        c1, c2, _ = st.columns([1, 2, 3])
        with c1:
            st.text_input("ID", value=str(id_op), disabled=True, key="op_f_id")
        with c2:
            st.text_input("Data de cadastro", value=data_str, disabled=True, key="op_f_data")

        # ── Formulário — rw: editável · ro: somente leitura ──────────────────
        # standalone: widget_operadores.py:372-390 — bloco ro
        if st.session_state.get("auth.can_write"):
            _ofv = st.session_state.get("cad.op_form_ver", 0)
            with st.form(f"form_operador_{_ofv}"):
                c1, c2 = st.columns(2)
                with c1:
                    nome_new    = st.text_input("Nome *", value=nome_op or "", key=f"op_f_nome_{_ofv}")
                    num_cad_new = st.text_input("CPF / CNPJ / Nº Cadastro",
                                                value=num_cad_op or "", max_chars=15,
                                                key=f"op_f_numcad_{_ofv}")
                with c2:
                    email_new = st.text_input("E-mail", value=email_op or "", key=f"op_f_email_{_ofv}")

                c_sal, c_apa, c_lim, _ = st.columns([1, 1, 1, 3])
                with c_sal:
                    btn_salvar = st.form_submit_button("Salvar alterações", type="primary")
                with c_apa:
                    btn_apagar = st.form_submit_button("Apagar")
                with c_lim:
                    btn_limpar = st.form_submit_button("Limpar")

            # Processar Salvar
            if btn_salvar:
                if not nome_new.strip():
                    st.error("O campo Nome é obrigatório.")
                elif email_new and not re.match(
                    r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$", email_new
                ):
                    st.error("Formato de e-mail inválido.")
                else:
                    try:
                        with get_conn(write=True) as conn:
                            with conn.cursor() as cur:
                                cur.execute(_SQL_OP_UPDATE,
                                            (nome_new.strip(), email_new.strip(),
                                             num_cad_new.strip() or None, id_op))
                        registrar_auditoria("EDICAO_OPERADOR", objeto=f"id={id_op}",
                                            detalhe=nome_new.strip())
                        st.success("Dados atualizados com sucesso!")
                        st.session_state["cad.op_row"] = (
                            id_op, nome_new.strip(), num_cad_new.strip() or None,
                            email_new.strip(), data_op
                        )
                        _lista_ops.clear()
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Erro ao salvar: {exc}")

            # Processar Apagar — verifica medidores vinculados primeiro
            if btn_apagar:
                try:
                    vinc = run_query(_SQL_OP_CHECK_VINC, (id_op,))
                    if vinc:
                        rotulos_v = ", ".join(r[0] for r in vinc)
                        st.warning(
                            f"Não é possível apagar **{nome_op}**. "
                            f"Existem {len(vinc)} medidor(es) vinculado(s): `{rotulos_v}`. "
                            "Desvincule ou desative os medidores antes de apagar o operador."
                        )
                    else:
                        st.session_state["cad.op_del_confirm"] = True
                except Exception as exc:
                    st.error(f"Erro ao verificar vínculos: {exc}")

            if btn_limpar:
                st.session_state["cad.op_id"]        = None
                st.session_state["cad.op_row"]       = None
                st.session_state["cad.op_del_confirm"] = False
                st.session_state["cad.op_form_ver"]  = _ofv + 1
                st.rerun()

            # Confirmação de exclusão (fora do form)
            if st.session_state.get("cad.op_del_confirm"):
                st.warning(
                    f"Confirma a exclusão do operador **{nome_op}**? "
                    "Esta ação não pode ser desfeita."
                )
                c_sim, c_nao, _ = st.columns([1, 1, 4])
                with c_sim:
                    if st.button("Sim, apagar", type="primary", key="op_btn_del_sim"):
                        try:
                            with get_conn(write=True) as conn:
                                with conn.cursor() as cur:
                                    cur.execute(_SQL_OP_DEL_STEP1, (id_op,))
                                    cur.execute(_SQL_OP_DEL_STEP2, (id_op,))
                            registrar_auditoria("EXCLUSAO_OPERADOR",
                                                objeto=f"id={id_op}", detalhe=nome_op)
                            st.success(f"Operador '{nome_op}' apagado com sucesso!")
                            st.session_state["cad.op_id"]          = None
                            st.session_state["cad.op_row"]         = None
                            st.session_state["cad.op_del_confirm"] = False
                            _lista_ops.clear()
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Erro ao apagar: {exc}")
                with c_nao:
                    if st.button("Cancelar", key="op_btn_del_nao"):
                        st.session_state["cad.op_del_confirm"] = False
                        st.rerun()

        else:
            # Perfil de leitura: campos somente leitura, Salvar e Apagar ocultos
            # standalone: widget_operadores.py:377-390
            c1, c2 = st.columns(2)
            with c1:
                st.text_input("Nome", value=nome_op or "", disabled=True, key="op_ro_nome")
                st.text_input("CPF / CNPJ / Nº Cadastro", value=num_cad_op or "",
                              disabled=True, key="op_ro_numcad")
            with c2:
                st.text_input("E-mail", value=email_op or "", disabled=True, key="op_ro_email")

        # ── Ver Medidores Vinculados ─────────────────────────────────────────
        if st.button("Ver Medidores Vinculados", icon=":material/link:",
                     key="op_btn_ver_medidores"):
            try:
                _res_vinc = run_query(_SQL_MED_POR_OP_ID, (id_op,))
                _can_vinc = nome_op
                _reset_medidores_apos_busca()
                st.session_state["cad.med_resultados"]     = _res_vinc
                st.session_state["cad.med_canonico"]       = _can_vinc
                st.session_state["cad.med_criterio_busca"] = "Operador"
                st.session_state["med_criterio"]           = "Operador"
                st.session_state["med_termo"]              = nome_op
                st.session_state["cad.med_criterio_prev"]  = "Operador"
                st.session_state["cad.ver_vinculados"]     = True
                st.rerun()
            except Exception as exc:
                st.error(f"Erro ao buscar medidores vinculados: {exc}")

    # ── Exportar XLSX (visível para ambos os perfis) ─────────────────────────
    # standalone: btn_exportar_operadores — permanecem visíveis para ro
    st.markdown('<div class="section-title">Exportar</div>', unsafe_allow_html=True)
    st.caption(
        "⚠️ O arquivo exportado contém **dados pessoais** (nome, CPF/CNPJ, e-mail). "
        "Armazene em local protegido e elimine quando não for mais necessário (LGPD)."
    )
    # standalone: exportar_operadores_excel — "Todos cadastrados" / "Com transmissão ativa"
    _op_escopo = st.radio(
        "Escopo da exportação",
        ["Todos cadastrados", "Com transmissão ativa"],
        horizontal=True, key="op_exp_escopo",
    )
    c_exp, _ = st.columns([2, 4])
    with c_exp:
        if st.button(
            "Exportar Operadores (XLSX)",
            icon=":material/download:",
            key="btn_exp_op", use_container_width=True
        ):
            try:
                if _op_escopo == "Com transmissão ativa":
                    linhas = run_query(_SQL_OP_EXPORT_ATIVOS)
                    nome   = "OPERADORES_COM_TRANSMISSAO"
                    buf    = (_xlsx_generico(
                                  "Operadores com Transmissão Ativa de Dados",
                                  _COLS_OP_ATIVOS, _LARG_OP_ATIVOS, linhas,
                                  _fmt_op_ativos, unidade="operador(es)")
                              if linhas else None)
                else:
                    linhas = run_query(_SQL_OP_EXPORT)
                    nome   = "OPERADORES_TODOS"
                    buf    = _xlsx_operadores(linhas) if linhas else None

                if linhas and buf:
                    registrar_auditoria("EXPORTACAO_OPERADORES",
                                        detalhe=f"{_op_escopo} · {len(linhas)} registro(s)")
                    ts  = datetime.now().strftime("%Y%m%d_%H%M%S")
                    st.download_button(
                        "Baixar arquivo",
                        data=buf,
                        file_name=f"{nome}_{ts}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key="dl_op",
                    )
                else:
                    st.info("Nenhum operador encontrado para este escopo.")
            except Exception as exc:
                st.error(f"Erro ao gerar Excel: {exc}")


# ===========================================================================
# TAB 2 — MEDIDORES
# standalone: WidgetMedidores (widget_medidores.py)
# ===========================================================================
with tab_med:
    st.markdown('<div class="section-title">Medidores de Vazão</div>',
                unsafe_allow_html=True)

    # ── Busca (standalone: combo_criterio + input_busca + btn_buscar) ────────
    c_crit, c_term, c_btn = st.columns([1, 2, 0.5])
    with c_crit:
        criterio = st.selectbox(
            "Critério",
            ["Rótulo", "Usuário", "CNARH", "Operador", "UAM", "Sistema Hídrico"],
            key="med_criterio",
        )
    # Detectar mudança de critério → resetar toda a aba (equiv. a refresh)
    _prev_crit = st.session_state.get("cad.med_criterio_prev")
    if _prev_crit is not None and _prev_crit != criterio:
        for _k, _v in _DEFAULTS.items():
            if _k.startswith("cad.med_"):
                st.session_state[_k] = _v
        st.session_state["med_termo"]    = ""
        st.session_state["med_multisel"] = []
        for _wk in ("med_exp_base", "med_exp_periodo", "med_per_ini", "med_per_fim"):
            st.session_state.pop(_wk, None)
    st.session_state["cad.med_criterio_prev"] = criterio
    with c_term:
        termo = st.text_input("Termo de busca", key="med_termo",
                              placeholder="Mínimo 2 caracteres...")
    with c_btn:
        st.markdown("<br>", unsafe_allow_html=True)
        btn_buscar = st.button("Buscar", key="btn_med_buscar", use_container_width=True)

    # Sugestões em tempo real
    if len(termo) >= 2:
        try:
            sugs = run_query(_SQL_MED_AUTO[criterio], (f"%{termo}%",))
            vals = [r[0] for r in sugs if r[0]]
            if vals and vals != [termo]:
                st.caption("Sugestões: " + " · ".join(f"**{s}**" for s in vals[:5]))
        except Exception:
            pass

    # Executar busca
    if btn_buscar:
        if not termo.strip():
            st.warning("Digite um termo para busca.")
        else:
            try:
                res = run_query(_SQL_MED_BUSCA[criterio], (f"%{termo.strip()}%",))
                # Captura nome(s) canônico(s) do BD (equiv. ao combo_sugestoes do standalone)
                _sugs_c = run_query(_SQL_MED_AUTO[criterio], (f"%{termo.strip()}%",))
                _canonico = ", ".join(r[0] for r in _sugs_c if r[0]) or termo.strip()
                _reset_medidores_apos_busca()
                st.session_state["cad.med_resultados"]     = res
                st.session_state["cad.med_canonico"]       = _canonico
                st.session_state["cad.med_criterio_busca"] = criterio
            except Exception as exc:
                st.error(f"Erro na busca: {exc}")
                _reset_medidores_apos_busca()
                st.session_state["cad.med_resultados"]     = None
                st.session_state["cad.med_canonico"]       = None
                st.session_state["cad.med_criterio_busca"] = None

    resultados = st.session_state.get("cad.med_resultados")

    if resultados is None:
        st.info("Realize uma busca para ver os medidores.")
    elif len(resultados) == 0:
        st.warning("Nenhum resultado encontrado.")
    else:
        # cols resultado: (id, rotulo, nome_usuario, nome_operador, nu_interferencia_cnarh)
        nu_interf = len({r[4] for r in resultados if r[4]})
        st.caption(f"Total: {len(resultados)} medidor(es) · {nu_interf} interferência(s)")

        # ── Seleção múltipla (standalone: QListWidget ExtendedSelection) ────
        _labels_ms = [
            f"{r[1]}" + (f" — {r[2]}" if r[2] else "") + (f" | {r[3]}" if r[3] else "")
            for r in resultados
        ]
        med_sel_idx = st.multiselect(
            "Selecionar medidor(es) — 1 para editar · vários para desativar em lote ou alterar operador",
            options=list(range(len(resultados))),
            format_func=lambda i: _labels_ms[i],
            key="med_multisel",
            placeholder="Clique para selecionar...",
        )
        ids_sel = [resultados[i][0] for i in med_sel_idx]
        rot_sel = [resultados[i][1] for i in med_sel_idx]
        n_sel   = len(ids_sel)

        if n_sel == 0:
            if st.session_state["cad.med_sel_id"] is not None:
                st.session_state["cad.med_sel_id"]       = None
                st.session_state["cad.med_row"]          = None
                st.session_state["cad.med_des_confirm"]  = False
                st.session_state["cad.med_reat_confirm"] = False
                st.session_state["cad.med_save_confirm"] = None
            st.info("Selecione um medidor para ver os detalhes, ou vários para desativar em lote.")

        elif n_sel == 1:
            # ── Seleção simples → formulário de detalhe ──────────────────────
            med_id_sel = ids_sel[0]
            if med_id_sel != st.session_state["cad.med_sel_id"]:
                st.session_state["cad.med_sel_id"]       = med_id_sel
                st.session_state["cad.med_row"]          = None
                st.session_state["cad.med_des_confirm"]  = False
                st.session_state["cad.med_reat_confirm"] = False
                st.session_state["cad.med_save_confirm"] = None
                # Novo medidor → nova versão de chaves para o formulário
                st.session_state["cad.med_form_ver"] = st.session_state.get("cad.med_form_ver", 0) + 1
                try:
                    row = run_query(_SQL_MED_DETALHE, (med_id_sel,), fetchall=False)
                    st.session_state["cad.med_row"] = row
                except Exception as exc:
                    st.error(f"Erro ao carregar medidor: {exc}")

            med_row = st.session_state.get("cad.med_row")

            if med_row:
                # med_row: (id, rotulo, vazao, potencia, tipo_id, modo_id, op_tel,
                #           cod_interf, nome_usuario, num_cad_inf, tipo_desc, modo_desc,
                #           op_nome, op_email, cod_uc)
                (med_id, rotulo, vazao, potencia, tipo_id, modo_id, op_tel,
                 cod_interf, nome_usuario, num_cad_inf,
                 tipo_desc, modo_desc, op_nome, op_email, cod_uc) = med_row

                st.markdown('<div class="section-title">Dados do Medidor</div>',
                            unsafe_allow_html=True)

                st.text_input("Rótulo", value=rotulo or "", disabled=True,
                              key="med_f_rotulo")

                if st.session_state.get("auth.can_write"):
                    equips  = _equips()
                    modos   = _modos_tx()
                    ops_m   = _lista_ops_med()

                    eq_opts   = [None] + [id_ for id_, _ in equips]
                    eq_labels = [" -- "] + [d for _, d in equips]
                    mo_opts   = [None] + [id_ for id_, _ in modos]
                    mo_labels = [" -- "] + [d for _, d in modos]
                    op_opts_m = [None] + [id_ for id_, _, _ in ops_m]
                    op_lbl_m  = [" -- "] + [
                        f"{n}  ({e})" if e else n for _, n, e in ops_m
                    ]

                    eq_cur = eq_opts.index(tipo_id) if tipo_id in eq_opts else 0
                    mo_cur = mo_opts.index(modo_id) if modo_id in mo_opts else 0
                    op_cur = op_opts_m.index(op_tel) if op_tel in op_opts_m else 0

                    # Versão das chaves: muda a cada Limpar ou troca de medidor,
                    # garantindo que novos widgets não herdem valores do session_state
                    _fv = st.session_state.get("cad.med_form_ver", 0)
                    vazao_original_txt = _med_texto_numero(vazao)
                    potencia_original_txt = _med_texto_numero(potencia)

                    with st.form(f"form_medidor_{_fv}"):
                        c1, c2, c3 = st.columns(3)
                        with c1:
                            cod_uc_new = st.text_input("Código UC", value=cod_uc or "",
                                                       key=f"med_f_coduc_{_fv}")
                        with c2:
                            vazao_txt = st.text_input(
                                "Vazão nominal",
                                value=vazao_original_txt,
                                help="Informe o valor e selecione a unidade usada na digitação.",
                                key=f"med_f_vazao_{_fv}",
                            )
                            vazao_unid = st.selectbox(
                                "Unidade da vazão",
                                ["m3s", "m3h"],
                                format_func=lambda u: {
                                    "m3s": "m³/s",
                                    "m3h": "m³/h",
                                }[u],
                                key=f"med_f_vazao_unid_{_fv}",
                            )
                        with c3:
                            pot_txt = st.text_input(
                                "Potência",
                                value=potencia_original_txt,
                                help="Informe o valor e selecione a unidade usada na digitação.",
                                key=f"med_f_potencia_{_fv}",
                            )
                            pot_unid = st.selectbox(
                                "Unidade da potência",
                                ["kw", "cv"],
                                format_func=lambda u: {
                                    "kw": "kW",
                                    "cv": "cv",
                                }[u],
                                key=f"med_f_potencia_unid_{_fv}",
                            )

                        c4, c5, c6 = st.columns(3)
                        with c4:
                            eq_idx = st.selectbox(
                                "Equipamento", range(len(eq_labels)),
                                format_func=lambda i: eq_labels[i],
                                index=eq_cur, key=f"med_f_equip_{_fv}",
                            )
                            eq_new = eq_opts[eq_idx]
                        with c5:
                            mo_idx = st.selectbox(
                                "Modo transmissão", range(len(mo_labels)),
                                format_func=lambda i: mo_labels[i],
                                index=mo_cur, key=f"med_f_modo_{_fv}",
                            )
                            mo_new = mo_opts[mo_idx]
                        with c6:
                            op_idx = st.selectbox(
                                "Operador responsável", range(len(op_lbl_m)),
                                format_func=lambda i: op_lbl_m[i],
                                index=op_cur, key=f"med_f_op_{_fv}",
                            )
                            op_new = op_opts_m[op_idx]

                        c_sal, c_act, c_lim, _ = st.columns([1, 1, 1, 3])
                        with c_sal:
                            btn_sal = st.form_submit_button("Salvar", type="primary")
                        with c_act:
                            if "#" in (rotulo or ""):
                                btn_reat = st.form_submit_button("Reativar")
                                btn_des  = False
                            else:
                                btn_des  = st.form_submit_button("Desativar")
                                btn_reat = False
                        with c_lim:
                            btn_lim = st.form_submit_button("Limpar")

                    if (
                        st.session_state.get("cad.med_save_success")
                        and st.session_state.get("cad.med_sel_id") == med_id
                    ):
                        _msg_sucesso = st.session_state["cad.med_save_success"]
                        _aviso_sucesso = st.empty()
                        _aviso_sucesso.warning(_msg_sucesso)
                        st.session_state["cad.med_save_success"] = None
                        time.sleep(5)
                        _aviso_sucesso.empty()

                    # Processar Salvar
                    if btn_sal:
                        st.session_state["cad.med_save_confirm"] = None
                        if not eq_new or not mo_new:
                            st.error("Selecione o equipamento e o modo de transmissão.")
                        elif not op_new:
                            st.error("Selecione um operador responsável.")
                        else:
                            vazao_norm = _med_numero_normalizado(vazao_txt)
                            pot_norm = _med_numero_normalizado(pot_txt)
                            vazao_original_norm = _med_numero_normalizado(vazao_original_txt)
                            pot_original_norm = _med_numero_normalizado(potencia_original_txt)
                            mensagens_conv = []

                            if not vazao_norm or not pot_norm:
                                st.error("Os campos vazão ou potência não podem ficar vazio.")
                                st.stop()

                            if vazao_norm == vazao_original_norm and vazao_unid == "m3s":
                                try:
                                    vazao_new = float(vazao_norm)
                                except ValueError:
                                    st.error("A vazão deve ser um número válido.")
                                    st.stop()
                            else:
                                unidade_vazao = vazao_unid
                                vazao_new, msg_vazao, erro_vazao = _med_processar_vazao(
                                    vazao_txt, unidade_vazao
                                )
                                if erro_vazao:
                                    st.error(erro_vazao)
                                    st.stop()
                                if msg_vazao:
                                    mensagens_conv.append(msg_vazao)

                            if pot_norm == pot_original_norm and pot_unid == "kw":
                                try:
                                    pot_new = int(round(float(pot_norm)))
                                except ValueError:
                                    st.error("A potência deve ser um número válido.")
                                    st.stop()
                            else:
                                unidade_pot = pot_unid
                                pot_new, msg_pot, erro_pot = _med_processar_potencia(
                                    pot_txt, unidade_pot
                                )
                                if erro_pot:
                                    st.error(erro_pot)
                                    st.stop()
                                if msg_pot:
                                    mensagens_conv.append(msg_pot)

                            alteracoes = []
                            if (cod_uc or "") != (cod_uc_new or ""):
                                alteracoes.append(
                                    f"Código UC: {cod_uc or ''} → {cod_uc_new or ''}"
                                )

                            try:
                                vazao_original_num = float(vazao_original_norm)
                            except ValueError:
                                vazao_original_num = None
                            if (
                                vazao_original_num is None
                                or abs(vazao_original_num - float(vazao_new)) > 1e-9
                            ):
                                alteracoes.append(
                                    f"Vazão: {vazao if vazao is not None else ''} → {vazao_new} m³/s"
                                )

                            try:
                                pot_original_num = int(round(float(pot_original_norm)))
                            except ValueError:
                                pot_original_num = None
                            if pot_original_num is None or pot_original_num != int(round(pot_new)):
                                alteracoes.append(
                                    f"Potência: {potencia if potencia is not None else ''} → {int(round(pot_new))} kW"
                                )

                            if tipo_id != eq_new:
                                alteracoes.append(
                                    f"Equipamento: {tipo_desc or 'Desconhecido'} → {eq_labels[eq_idx]}"
                                )

                            if modo_id != mo_new:
                                alteracoes.append(
                                    f"Transmissão: {modo_desc or 'Desconhecido'} → {mo_labels[mo_idx]}"
                                )

                            op_new_nome, op_new_email = next(
                                ((n, e) for oid, n, e in ops_m if oid == op_new),
                                ("Desconhecido", ""),
                            )
                            op_original_display = op_nome or "Desconhecido"
                            if op_email:
                                op_original_display += f" ({op_email})"
                            op_novo_display = op_new_nome
                            if op_new_email:
                                op_novo_display += f" ({op_new_email})"
                            if op_tel != op_new:
                                alteracoes.append(
                                    f"Operador responsável: {op_original_display} → {op_novo_display}"
                                )

                            if not alteracoes:
                                st.info("Nenhuma alteração foi identificada.")
                                st.session_state["cad.med_save_confirm"] = None
                            else:
                                st.session_state["cad.med_save_confirm"] = {
                                    "med_id": med_id,
                                    "mensagens_conv": mensagens_conv,
                                    "alteracoes": alteracoes,
                                    "valores": {
                                        "vazao": float(vazao_new),
                                        "potencia": int(round(pot_new)),
                                        "tipo_id": eq_new,
                                        "modo_id": mo_new,
                                        "op_id": op_new,
                                        "cod_uc": cod_uc_new or "",
                                    },
                                    "row": (
                                        med_id, rotulo, float(vazao_new),
                                        int(round(pot_new)), eq_new, mo_new, op_new,
                                        cod_interf, nome_usuario, num_cad_inf,
                                        eq_labels[eq_idx], mo_labels[mo_idx],
                                        op_new_nome, op_new_email,
                                        cod_uc_new if cod_uc_new else None,
                                    ),
                                }
                                st.session_state["cad.med_des_confirm"] = False
                                st.session_state["cad.med_reat_confirm"] = False

                    if (
                        st.session_state.get("cad.med_save_confirm")
                        and st.session_state["cad.med_save_confirm"].get("med_id") == med_id
                    ):
                        _pend = st.session_state["cad.med_save_confirm"]
                        st.warning("Confirme as alterações desejadas antes de salvar.")
                        st.markdown(
                            "\n".join(f"- {item}" for item in _pend["alteracoes"])
                        )
                        c_conf, c_canc, _ = st.columns([1, 1, 4])
                        with c_conf:
                            if st.button("Confirmar", type="primary",
                                         key=f"med_salvar_confirmar_{med_id}"):
                                try:
                                    _vals = _pend["valores"]
                                    with get_conn(write=True) as conn:
                                        with conn.cursor() as cur:
                                            cur.execute(
                                                _SQL_MED_UPDATE,
                                                (
                                                    _vals["vazao"], _vals["potencia"],
                                                    _vals["tipo_id"], _vals["modo_id"],
                                                    _vals["op_id"], med_id,
                                                ),
                                            )
                                            if _vals["cod_uc"]:
                                                cur.execute(
                                                    "SELECT 1 FROM tb_codigo_uc_intervencao"
                                                    " WHERE intervencao_id = %s", (med_id,)
                                                )
                                                if cur.fetchone():
                                                    cur.execute(
                                                        "UPDATE tb_codigo_uc_intervencao"
                                                        " SET codigo_uc = %s WHERE intervencao_id = %s",
                                                        (_vals["cod_uc"], med_id),
                                                    )
                                                else:
                                                    cur.execute(
                                                        "INSERT INTO tb_codigo_uc_intervencao"
                                                        " (codigo_uc, intervencao_id) VALUES (%s, %s)",
                                                        (_vals["cod_uc"], med_id),
                                                    )
                                            else:
                                                cur.execute(
                                                    "UPDATE tb_codigo_uc_intervencao"
                                                    " SET codigo_uc = NULL WHERE intervencao_id = %s",
                                                    (med_id,),
                                                )
                                            registrar_auditoria_conn(
                                                conn,
                                                "EDICAO_MEDIDOR",
                                                objeto=str(med_id),
                                                detalhe=", ".join(_pend["alteracoes"])[:500],
                                            )
                                    for msg in _pend["mensagens_conv"]:
                                        st.info(msg)
                                    st.session_state["cad.med_row"] = _pend["row"]
                                    st.session_state["cad.med_save_confirm"] = None
                                    st.session_state["cad.med_form_ver"] = _fv + 1
                                    st.session_state["cad.med_save_success"] = (
                                        "Dados atualizados com sucesso!"
                                    )
                                    st.rerun()
                                except Exception as exc:
                                    st.error(f"Erro ao salvar: {exc}")
                        with c_canc:
                            if st.button("Cancelar", key=f"med_salvar_cancelar_{med_id}"):
                                st.session_state["cad.med_save_confirm"] = None
                                st.rerun()

                    # Processar Desativar (simples)
                    if btn_des:
                        st.session_state["cad.med_save_confirm"] = None
                        if "#" in (rotulo or ""):
                            st.warning("Este medidor já está desativado (rótulo contém '#').")
                        else:
                            st.session_state["cad.med_des_confirm"]  = True
                            st.session_state["cad.med_reat_confirm"] = False

                    # Processar Reativar
                    if btn_reat:
                        st.session_state["cad.med_save_confirm"] = None
                        if "#" not in (rotulo or ""):
                            st.warning("Este medidor não está desativado.")
                        else:
                            st.session_state["cad.med_reat_confirm"] = True
                            st.session_state["cad.med_des_confirm"]  = False

                    if btn_lim:
                        st.session_state["cad.med_sel_id"]       = None
                        st.session_state["cad.med_row"]          = None
                        st.session_state["cad.med_des_confirm"]  = False
                        st.session_state["cad.med_reat_confirm"] = False
                        st.session_state["cad.med_save_confirm"] = None
                        # Incrementar versão invalida todas as widget-keys do form:
                        # na próxima renderização as chaves (med_f_op_N+1 etc.) não
                        # existem no session_state, então Streamlit usa index=/value=
                        # com os dados frescos do BD — restaurando os valores originais.
                        st.session_state["cad.med_form_ver"] = _fv + 1
                        st.rerun()

                    # ── Confirmação Desativar (simples) ──────────────────────
                    if st.session_state.get("cad.med_des_confirm"):
                        st.warning(
                            f"Desativar medidor **{rotulo}**? "
                            "O operador será removido e '#' será adicionado ao rótulo."
                        )
                        c_sim, c_nao, _ = st.columns([1, 1, 4])
                        with c_sim:
                            if st.button("Sim, desativar", type="primary",
                                         key="med_des_sim"):
                                try:
                                    with get_conn(write=True) as conn:
                                        with conn.cursor() as cur:
                                            cur.execute(_SQL_MED_DESATIV, ([med_id],))
                                    registrar_auditoria("DESATIVACAO_MEDIDOR",
                                                        objeto=str(med_id), detalhe=rotulo)
                                    st.success("Medidor desativado com sucesso!")
                                    st.session_state["cad.med_des_confirm"]  = False
                                    st.session_state["cad.med_row"]          = None
                                    st.session_state["cad.med_sel_id"]       = None
                                    st.session_state["cad.med_resultados"]   = None
                                    st.rerun()
                                except Exception as exc:
                                    st.error(f"Erro ao desativar: {exc}")
                        with c_nao:
                            if st.button("Cancelar", key="med_des_nao"):
                                st.session_state["cad.med_des_confirm"] = False
                                st.rerun()

                    # ── Reativação ───────────────────────────────────────────
                    if st.session_state.get("cad.med_reat_confirm"):
                        st.markdown('<div class="section-title">Reativar Medidor</div>',
                                    unsafe_allow_html=True)
                        try:
                            ops_reat = run_query(
                                "SELECT id, nome, email FROM tb_operador_telemetria ORDER BY nome ASC"
                            )
                        except Exception as exc:
                            st.error(f"Erro ao carregar operadores: {exc}")
                            ops_reat = []

                        op_reat_opts   = [None] + [id_ for id_, _, _ in ops_reat]
                        op_reat_labels = [" -- selecione -- "] + [
                            f"{n}  ({e})" if e else n for _, n, e in ops_reat
                        ]

                        reat_sel = st.selectbox(
                            "Vincular ao operador",
                            range(len(op_reat_labels)),
                            format_func=lambda i: op_reat_labels[i],
                            key="med_reat_op_sel",
                        )
                        op_reat_id = op_reat_opts[reat_sel]

                        c_sim, c_nao, _ = st.columns([1, 1, 4])
                        with c_sim:
                            if st.button(
                                "Confirmar Reativação", type="primary",
                                key="med_reat_sim",
                                disabled=(not op_reat_id),
                            ):
                                try:
                                    with get_conn(write=True) as conn:
                                        with conn.cursor() as cur:
                                            cur.execute(_SQL_MED_REATIV,
                                                        (op_reat_id, [med_id]))
                                    registrar_auditoria("REATIVACAO_MEDIDOR",
                                                        objeto=str(med_id), detalhe=rotulo)
                                    st.success("Medidor reativado com sucesso!")
                                    st.session_state["cad.med_reat_confirm"] = False
                                    st.session_state["cad.med_row"]          = None
                                    st.session_state["cad.med_sel_id"]       = None
                                    st.session_state["cad.med_resultados"]   = None
                                    st.rerun()
                                except Exception as exc:
                                    st.error(f"Erro ao reativar: {exc}")
                        with c_nao:
                            if st.button("Cancelar", key="med_reat_nao"):
                                st.session_state["cad.med_reat_confirm"] = False
                                st.rerun()

                else:
                    # Perfil de leitura: campos somente leitura, botões ocultos
                    c1, c2, c3 = st.columns(3)
                    with c1:
                        st.text_input("Código UC", value=cod_uc or "",
                                      disabled=True, key="med_ro_coduc")
                    with c2:
                        st.text_input("Vazão nominal (m³/s)",
                                      value=str(vazao or "0"),
                                      disabled=True, key="med_ro_vazao")
                    with c3:
                        st.text_input("Potência (kW)",
                                      value=str(potencia or "0"),
                                      disabled=True, key="med_ro_pot")

                    c4, c5, c6 = st.columns(3)
                    with c4:
                        st.text_input("Equipamento", value=tipo_desc or "",
                                      disabled=True, key="med_ro_equip")
                    with c5:
                        st.text_input("Modo transmissão", value=modo_desc or "",
                                      disabled=True, key="med_ro_modo")
                    with c6:
                        op_display = op_nome or ""
                        if op_email:
                            op_display += f"  ({op_email})"
                        st.text_input("Operador responsável", value=op_display,
                                      disabled=True, key="med_ro_op")

                # ── Informações de Referência (somente leitura, ambos os perfis) ─
                st.markdown('<div class="section-title">Informações de Referência</div>',
                            unsafe_allow_html=True)
                c_r1, c_r2, c_r3 = st.columns(3)
                with c_r1:
                    st.text_input("Interferência", value=cod_interf or "",
                                  disabled=True, key="med_ref_interf")
                with c_r2:
                    st.text_input("Usuário", value=nome_usuario or "",
                                  disabled=True, key="med_ref_usuario")
                with c_r3:
                    st.text_input("CNARH", value=num_cad_inf or "",
                                  disabled=True, key="med_ref_cnarh")

        else:
            # ── Seleção múltipla → desativação em lote ───────────────────────
            # standalone: gerenciar_selecao_lista + desativar_medidores (ExtendedSelection)
            if st.session_state["cad.med_sel_id"] is not None:
                st.session_state["cad.med_sel_id"]       = None
                st.session_state["cad.med_row"]          = None
                st.session_state["cad.med_reat_confirm"] = False

            todos_ativos   = all("#" not in r for r in rot_sel)
            todos_inativos = all("#" in r for r in rot_sel)

            st.markdown(
                f'<div class="section-title">Seleção Múltipla — {n_sel} medidores</div>',
                unsafe_allow_html=True,
            )

            if st.session_state.get("auth.can_write"):
                if todos_ativos:
                    # ── Desativação em lote ──────────────────────────────────
                    if not st.session_state.get("cad.med_des_confirm"):
                        if st.button(
                            f"Desativar {n_sel} medidores selecionados",
                            type="primary", key="med_des_lote_btn",
                        ):
                            st.session_state["cad.med_des_confirm"] = True
                            st.rerun()
                    else:
                        rotulos_lista = ", ".join(f"**{r}**" for r in rot_sel)
                        st.warning(
                            f"Confirma a desativação de **{n_sel} medidores** "
                            f"({rotulos_lista})? "
                            "O operador será removido e '#' adicionado ao rótulo de cada um. "
                            "Esta ação não pode ser desfeita."
                        )
                        c_sim, c_nao, _ = st.columns([1, 1, 4])
                        with c_sim:
                            if st.button("Sim, desativar todos", type="primary",
                                         key="med_des_lote_sim"):
                                try:
                                    with get_conn(write=True) as conn:
                                        with conn.cursor() as cur:
                                            cur.execute(_SQL_MED_DESATIV, (ids_sel,))
                                    for _mid, _rot in zip(ids_sel, rot_sel):
                                        registrar_auditoria("DESATIVACAO_MEDIDOR",
                                                            objeto=str(_mid), detalhe=_rot)
                                    st.success(f"{n_sel} medidores desativados com sucesso!")
                                    st.session_state["cad.med_des_confirm"]  = False
                                    st.session_state["cad.med_resultados"]   = None
                                    st.session_state["cad.med_canonico"]     = None
                                    st.rerun()
                                except Exception as exc:
                                    st.error(f"Erro ao desativar: {exc}")
                        with c_nao:
                            if st.button("Cancelar", key="med_des_lote_nao"):
                                st.session_state["cad.med_des_confirm"] = False
                                st.rerun()

                elif todos_inativos:
                    # ── Reativação em lote ───────────────────────────────────
                    if not st.session_state.get("cad.med_reat_lote_confirm"):
                        if st.button(
                            f"Reativar {n_sel} medidores selecionados",
                            type="primary", key="med_reat_lote_btn",
                        ):
                            st.session_state["cad.med_reat_lote_confirm"] = True
                            st.rerun()
                    else:
                        try:
                            ops_reat = run_query(
                                "SELECT id, nome, email FROM tb_operador_telemetria ORDER BY nome ASC"
                            )
                        except Exception as exc:
                            st.error(f"Erro ao carregar operadores: {exc}")
                            ops_reat = []

                        op_reat_opts   = [None] + [id_ for id_, _, _ in ops_reat]
                        op_reat_labels = [" -- selecione -- "] + [
                            f"{n}  ({e})" if e else n for _, n, e in ops_reat
                        ]
                        reat_lote_sel = st.selectbox(
                            "Vincular todos ao operador",
                            range(len(op_reat_labels)),
                            format_func=lambda i: op_reat_labels[i],
                            key="med_reat_lote_op_sel",
                        )
                        op_reat_lote_id = op_reat_opts[reat_lote_sel]

                        rotulos_lista = ", ".join(
                            f"**{r.replace('#', '')}**" for r in rot_sel
                        )
                        st.warning(
                            f"Confirma a reativação de **{n_sel} medidores** "
                            f"({rotulos_lista})? "
                            "Todos serão vinculados ao operador selecionado."
                        )
                        c_sim, c_nao, _ = st.columns([1, 1, 4])
                        with c_sim:
                            if st.button(
                                "Confirmar Reativação", type="primary",
                                key="med_reat_lote_sim",
                                disabled=(not op_reat_lote_id),
                            ):
                                try:
                                    with get_conn(write=True) as conn:
                                        with conn.cursor() as cur:
                                            cur.execute(_SQL_MED_REATIV,
                                                        (op_reat_lote_id, ids_sel))
                                    for _mid, _rot in zip(ids_sel, rot_sel):
                                        registrar_auditoria("REATIVACAO_MEDIDOR",
                                                            objeto=str(_mid), detalhe=_rot)
                                    st.success(f"{n_sel} medidores reativados com sucesso!")
                                    st.session_state["cad.med_reat_lote_confirm"] = False
                                    st.session_state["cad.med_resultados"]        = None
                                    st.session_state["cad.med_canonico"]          = None
                                    st.rerun()
                                except Exception as exc:
                                    st.error(f"Erro ao reativar: {exc}")
                        with c_nao:
                            if st.button("Cancelar", key="med_reat_lote_nao"):
                                st.session_state["cad.med_reat_lote_confirm"] = False
                                st.rerun()

                else:
                    # ── Seleção mista ────────────────────────────────────────
                    st.warning(
                        "⚠ A seleção contém medidores ativos e desativados. "
                        "Selecione apenas ativos (para desativar) ou apenas inativos (para reativar)."
                    )

                # ── Alterar operador em lote (disponível para qualquer seleção múltipla) ──
                # web-only: não existe no standalone
                st.divider()
                st.markdown("**Alterar operador responsável**")
                try:
                    ops_lote = _lista_ops_med()
                except Exception as exc:
                    st.error(f"Erro ao carregar operadores: {exc}")
                    ops_lote = []
                op_lote_opts   = [None] + [id_ for id_, _, _ in ops_lote]
                op_lote_labels = [" -- selecione -- "] + [
                    f"{n}  ({e})" if e else n for _, n, e in ops_lote
                ]
                op_lote_sel = st.selectbox(
                    "Novo operador responsável",
                    range(len(op_lote_labels)),
                    format_func=lambda i: op_lote_labels[i],
                    key="med_op_lote_sel",
                )
                op_lote_id = op_lote_opts[op_lote_sel]

                if not st.session_state.get("cad.med_op_lote_confirm"):
                    if st.button(
                        f"Aplicar operador a {n_sel} medidores",
                        key="med_op_lote_btn",
                        disabled=(not op_lote_id),
                    ):
                        st.session_state["cad.med_op_lote_confirm"] = True
                        st.rerun()
                else:
                    st.warning(
                        f"Confirma a alteração do operador responsável dos {n_sel} medidores "
                        f"selecionados para **{op_lote_labels[op_lote_sel]}**?"
                    )
                    c_sim, c_nao, _ = st.columns([1, 1, 4])
                    with c_sim:
                        if st.button("Confirmar", type="primary",
                                     key="med_op_lote_sim"):
                            try:
                                with get_conn(write=True) as conn:
                                    with conn.cursor() as cur:
                                        cur.execute(_SQL_MED_OP_LOTE,
                                                    (op_lote_id, ids_sel))
                                for _mid, _rot in zip(ids_sel, rot_sel):
                                    registrar_auditoria("ALTERACAO_OPERADOR_MEDIDOR",
                                                        objeto=str(_mid), detalhe=_rot)
                                st.success(f"Operador atualizado em {n_sel} medidores!")
                                st.session_state["cad.med_op_lote_confirm"] = False
                                st.session_state["cad.med_resultados"]      = None
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Erro ao atualizar operador: {exc}")
                    with c_nao:
                        if st.button("Cancelar", key="med_op_lote_nao"):
                            st.session_state["cad.med_op_lote_confirm"] = False
                            st.rerun()

            else:
                st.info(f"{n_sel} medidores selecionados. Perfil somente leitura — ações não disponíveis.")

    # ── Exportar XLSX (visível para ambos) ───────────────────────────────────
    # standalone: btn_exportar_medidores — permanecem visíveis para ro
    st.markdown('<div class="section-title">Exportar</div>', unsafe_allow_html=True)
    st.caption(
        "⚠️ O arquivo exportado contém **dados pessoais** (usuário, operador, CNARH). "
        "Armazene em local protegido e elimine quando não for mais necessário (LGPD)."
    )
    # Base da exportação: Todos / Da busca / Selecionados (mutuamente exclusivos).
    # Período de atividade: combinável com qualquer base via checkbox.
    tem_busca = bool(resultados)

    # Índices/IDs do multiselect (pode estar vazio se não há busca ativa)
    _ms_idx_exp  = st.session_state.get("med_multisel", [])
    _ids_exp_sel = []
    _rot_exp_sel = []
    if resultados and _ms_idx_exp:
        for _i in _ms_idx_exp:
            if 0 <= _i < len(resultados):
                _ids_exp_sel.append(resultados[_i][0])
                _rot_exp_sel.append(resultados[_i][1])
    tem_sel = bool(_ids_exp_sel)

    _med_base = st.radio(
        "Base da exportação",
        ["Todos cadastrados", "Do método de busca", "Medidores selecionados"],
        horizontal=True, key="med_exp_base",
    )
    if _med_base == "Do método de busca" and not tem_busca:
        st.markdown("<span style='color:#c0392b;font-size:0.85rem;'>⚠ Realize uma busca acima para habilitar este escopo.</span>",
                    unsafe_allow_html=True)
    elif _med_base == "Medidores selecionados":
        if not tem_sel:
            st.markdown("<span style='color:#c0392b;font-size:0.85rem;'>⚠ Selecione medidores na lista acima para habilitar este escopo.</span>",
                        unsafe_allow_html=True)
        else:
            st.caption(f"{len(_ids_exp_sel)} medidor(es) selecionado(s).")

    _usar_periodo = st.checkbox("Filtrar por período de atividade", key="med_exp_periodo")
    _pdi = _pdf = None
    if _usar_periodo:
        _hoje_med = date.today()
        _cp1, _cp2 = st.columns(2)
        with _cp1:
            _pdi = st.date_input("Início da atividade",
                                 value=_hoje_med.replace(day=1), key="med_per_ini",
                                 format="DD/MM/YYYY")
        with _cp2:
            _pdf = st.date_input("Fim da atividade", value=_hoje_med, key="med_per_fim",
                                 format="DD/MM/YYYY")

    if st.button("Exportar Medidores (XLSX)", icon=":material/download:",
                 key="btn_exp_med"):
        try:
            linhas = buf = None
            nome = det = ""
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            # Nome canônico do BD (vindo do autocomplete no momento da busca)
            _canonico   = st.session_state.get("cad.med_canonico") or termo
            _crit_busca = st.session_state.get("cad.med_criterio_busca") or criterio

            if _med_base == "Do método de busca" and not tem_busca:
                st.warning("Realize uma busca primeiro para exportar o resultado.")
            elif _med_base == "Medidores selecionados" and not tem_sel:
                st.warning("Selecione medidores na lista acima para exportar.")
            elif _usar_periodo and _pdi > _pdf:
                st.warning("Data início deve ser anterior à data fim.")
            else:
                if _med_base == "Todos cadastrados" and not _usar_periodo:
                    linhas = run_query(_SQL_MED_EXPORT_TODOS)
                    buf = (_xlsx_medidores(linhas, "Lista de Medidores de Telemetria Cadastrados")
                           if linhas else None)
                    nome = f"MEDIDORES_TODOS_{ts}"
                    det  = f"todos · {len(linhas or [])} reg."

                elif _med_base == "Do método de busca" and not _usar_periodo:
                    ids_busca = [r[0] for r in resultados]
                    linhas = run_query(_SQL_MED_EXPORT_BUSCA, (ids_busca,))
                    # standalone: "Lista de Medidores de Telemetria Cadastrados – {criterio} {termo}"
                    _titulo_b = (f"Lista de Medidores de Telemetria Cadastrados"
                                 f" – {_crit_busca} {_canonico}")
                    buf = (_xlsx_medidores(linhas, _titulo_b) if linhas else None)
                    nome = f"MEDIDORES_{_sanitizar(_crit_busca)}_{_sanitizar(_canonico)}_{ts}"
                    det  = f"busca {_crit_busca}:{_canonico} · {len(linhas or [])} reg."

                elif _med_base == "Todos cadastrados" and _usar_periodo:
                    _params = {"mp_ini": _pdi, "mp_fim": _pdf, "p_ini": _pdi, "p_fim": _pdf}
                    linhas = run_query(_SQL_MED_EXPORT_PERIODO, _params)
                    titulo = f"Medidores Ativos de {_pdi:%d/%m/%Y} a {_pdf:%d/%m/%Y}"
                    buf = (_xlsx_generico(titulo, _COLS_MED_PERIODO, _LARG_MED_PERIODO,
                                          linhas, _fmt_med_periodo, header_hex="6f4e8a",
                                          title_hex="6f4e8a", alt_hex="f3eeff",
                                          unidade="medidor(es)") if linhas else None)
                    nome = f"MEDIDORES_PERIODO_DE_{_pdi:%Y%m%d}_A_{_pdf:%Y%m%d}_GER{ts}"
                    det  = f"todos · período {_pdi}..{_pdf} · {len(linhas or [])} reg."

                elif _med_base == "Do método de busca" and _usar_periodo:
                    ids_busca = [r[0] for r in resultados]
                    _params = {"mp_ini": _pdi, "mp_fim": _pdf, "p_ini": _pdi, "p_fim": _pdf,
                               "ids_busca": ids_busca}
                    linhas = run_query(_SQL_MED_EXPORT_PERIODO_BUSCA, _params)
                    # standalone: "Medidores Ativos {periodo} – {criterio}: {termo}"
                    titulo = (f"Medidores Ativos de {_pdi:%d/%m/%Y} a {_pdf:%d/%m/%Y}"
                              f" – {_crit_busca}: {_canonico}")
                    buf = (_xlsx_generico(titulo, _COLS_MED_PERIODO, _LARG_MED_PERIODO,
                                          linhas, _fmt_med_periodo, header_hex="6f4e8a",
                                          title_hex="6f4e8a", alt_hex="f3eeff",
                                          unidade="medidor(es)") if linhas else None)
                    nome = (f"MEDIDORES_PERIODO_DE_{_pdi:%Y%m%d}_A_{_pdf:%Y%m%d}"
                            f"_{_sanitizar(_crit_busca)}_{_sanitizar(_canonico)}_GER{ts}")
                    det  = f"busca {_crit_busca}:{_canonico} · período {_pdi}..{_pdf} · {len(linhas or [])} reg."

                elif _med_base == "Medidores selecionados" and not _usar_periodo:
                    ids_busca = _ids_exp_sel
                    linhas = run_query(_SQL_MED_EXPORT_BUSCA, (ids_busca,))
                    _titulo_s = (f"Lista de Medidores de Telemetria Cadastrados"
                                 f" – {len(ids_busca)} Medidores Selecionados")
                    buf = (_xlsx_medidores(linhas, _titulo_s) if linhas else None)
                    _rot_str = "_".join(_sanitizar(r) for r in _rot_exp_sel)
                    if len(_rot_str) > 120:
                        _rot_str = _rot_str[:120]
                    nome = f"MEDIDORES_{_rot_str}_GER{ts}"
                    det  = f"selecionados · {len(linhas or [])} reg."

                else:  # Medidores selecionados + período
                    ids_busca = _ids_exp_sel
                    _params = {"mp_ini": _pdi, "mp_fim": _pdf, "p_ini": _pdi, "p_fim": _pdf,
                               "ids_busca": ids_busca}
                    linhas = run_query(_SQL_MED_EXPORT_PERIODO_BUSCA, _params)
                    _titulo_s = (f"Medidores Ativos de {_pdi:%d/%m/%Y} a {_pdf:%d/%m/%Y}"
                                 f" – {len(ids_busca)} Medidores Selecionados")
                    buf = (_xlsx_generico(_titulo_s, _COLS_MED_PERIODO, _LARG_MED_PERIODO,
                                          linhas, _fmt_med_periodo, header_hex="6f4e8a",
                                          title_hex="6f4e8a", alt_hex="f3eeff",
                                          unidade="medidor(es)") if linhas else None)
                    _rot_str = "_".join(_sanitizar(r) for r in _rot_exp_sel)
                    if len(_rot_str) > 120:
                        _rot_str = _rot_str[:120]
                    nome = (f"MEDIDORES_PERIODO_DE_{_pdi:%Y%m%d}_A_{_pdf:%Y%m%d}"
                            f"_{_rot_str}_GER{ts}")
                    det  = f"selecionados · período {_pdi}..{_pdf} · {len(linhas or [])} reg."

                if linhas and buf:
                    registrar_auditoria("EXPORTACAO_MEDIDORES", detalhe=det)
                    st.download_button(
                        "Baixar arquivo", data=buf,
                        file_name=f"{nome}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key="dl_med",
                    )
                else:
                    if _usar_periodo:
                        st.info("Nenhum medidor com dados de atividade no período selecionado.")
                    else:
                        st.info("Nenhum medidor encontrado para este escopo.")
        except Exception as exc:
            st.error(f"Erro ao gerar Excel: {exc}")

# ---------------------------------------------------------------------------
# Navegação programática: switch para aba Medidores após Ver Vinculados
# ---------------------------------------------------------------------------
if st.session_state.get("cad.ver_vinculados"):
    st.session_state["cad.ver_vinculados"] = False
    import streamlit.components.v1 as components
    components.html("""<script>
        setTimeout(function(){
            var tabs = window.parent.document.querySelectorAll('[role="tab"]');
            if (tabs.length > 1) tabs[1].click();
        }, 200);
    </script>""", height=0)

# ---------------------------------------------------------------------------
# Rodapé
# ---------------------------------------------------------------------------
st.divider()
st.caption(
    "Dados atualizados a cada 2 minutos · "
    "Campos marcados com * são obrigatórios"
)
