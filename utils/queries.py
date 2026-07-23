# standalone: widget_dashboard.py → WidgetDashboard.SQL_*
#             janela_monitoramento.py → buscar_medidores_* + outorgado
#             verificacao_outorgado_thread.py → query_consumo + query_outorgado

# ---------------------------------------------------------------------------
# Tabelas e views
# ---------------------------------------------------------------------------
TB_INTERVENCAO    = "tb_intervencao"
TB_OPERADOR       = "tb_operador_telemetria"
TB_MAPSERVER      = "tb_mapserver_obrigatoriedade"
TB_CNARH40        = "tb_mv_sfi_cnarh40"
TB_TIPO_MEDIDOR   = "tb_tipo_medidor"
TB_MODO_TX        = "tb_modo_transmissao"
VIEW_INTERVENCAO  = "view_ft_intervencao"
VIEW_CAPTACAO     = "view_ft_captacao_obrigatoriedade"
FT_UAM_BUFFER     = "ft_uam_buffer"
FT_SISHIDRICO     = "ft_sishidrico_buffer"

# ---------------------------------------------------------------------------
# Dashboard — standalone: WidgetDashboard.SQL_*
# ---------------------------------------------------------------------------

SQL_OPERADORES = "SELECT COUNT(*) FROM tb_operador_telemetria;"

SQL_USUARIOS_CAD = "SELECT COUNT(DISTINCT nome_usuario) FROM view_ft_intervencao;"
SQL_USUARIOS_OBR = "SELECT COUNT(DISTINCT nome_usuario) FROM view_ft_captacao_obrigatoriedade;"

SQL_EMPR_CAD = "SELECT COUNT(DISTINCT nu_cnarh) FROM view_ft_intervencao;"
SQL_EMPR_OBR = "SELECT COUNT(DISTINCT numero_cadastro) FROM view_ft_captacao_obrigatoriedade;"

SQL_INTERF_CAD = "SELECT COUNT(DISTINCT nu_interferencia_cnarh) FROM view_ft_intervencao;"
SQL_INTERF_OBR = "SELECT COUNT(*) FROM view_ft_captacao_obrigatoriedade;"

SQL_MEDIDORES = """
    SELECT COUNT(*) FROM tb_intervencao
    WHERE rotulo !~~ '%%999%%'::text
      AND rotulo !~~ 'VERDE GRANDE%%'::text
      AND rotulo !~~ '%%#'::text
      AND longitude IS NOT NULL
      AND latitude  IS NOT NULL;
"""

# standalone: WidgetDashboard.SQL_UAM — abreviações automáticas de nomes longos
SQL_UAM = """
    WITH base AS (
        SELECT
            CASE
                WHEN s.nome_uam LIKE 'Demais UGRHs%%'
                THEN REPLACE(s.nome_uam,
                     'Demais UGRHs Federais e UGRHs Estaduais',
                     'Demais UGRH Fed. Est.')
                WHEN s.nome_uam LIKE 'Marcos%%'
                THEN REPLACE(s.nome_uam,
                     'Marcos Regulatórios no Semiárido',
                     'Marcos Reg. Semiárido')
                ELSE s.nome_uam
            END AS nome_uam_display,
            s.codigo_interferencia,
            s.cadastrado
        FROM view_ft_captacao_obrigatoriedade s
    )
    SELECT
        nome_uam_display                                                        AS nome_uam,
        COUNT(DISTINCT codigo_interferencia)                                    AS obrigados,
        COUNT(DISTINCT CASE WHEN cadastrado = 'sim' THEN codigo_interferencia END) AS cadastrados
    FROM base
    GROUP BY nome_uam_display
    HAVING COUNT(DISTINCT codigo_interferencia) > 0
    ORDER BY nome_uam_display;
"""

# ---------------------------------------------------------------------------
# Monitoramento — autocomplete
# standalone: JanelaMonitoramento.buscar_medidores_autocomplete
# ---------------------------------------------------------------------------

SQL_AUTOCOMPLETE_CNARH = """
    SELECT DISTINCT nu_cnarh
    FROM view_usuario_operador_id_rotulo
    WHERE LOWER(nu_cnarh::text) LIKE LOWER(%s)
      AND rotulo_intervencao_medidor !~~ '%%999%%'
      AND rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND rotulo_intervencao_medidor !~~ '%%#'
    ORDER BY nu_cnarh
    LIMIT 10;
"""

SQL_AUTOCOMPLETE_USUARIO = """
    SELECT DISTINCT usuario
    FROM view_usuario_operador_id_rotulo
    WHERE LOWER(usuario) LIKE LOWER(%s)
      AND rotulo_intervencao_medidor !~~ '%%999%%'
      AND rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND rotulo_intervencao_medidor !~~ '%%#'
    ORDER BY usuario
    LIMIT 10;
"""

SQL_AUTOCOMPLETE_UAM = """
    SELECT DISTINCT nmautomonit
    FROM ft_uam_buffer
    WHERE LOWER(nmautomonit) LIKE LOWER(%s)
    ORDER BY nmautomonit
    LIMIT 10;
"""

SQL_AUTOCOMPLETE_SISHIDRICO = """
    SELECT DISTINCT bafnm
    FROM ft_sishidrico_buffer
    WHERE LOWER(bafnm) LIKE LOWER(%s)
    ORDER BY bafnm
    LIMIT 10;
"""

# Mapa critério → query de autocomplete (parâmetro: termo com %)
SQL_AUTOCOMPLETE: dict[str, str] = {
    "CNARH":          SQL_AUTOCOMPLETE_CNARH,
    "Usuário":        SQL_AUTOCOMPLETE_USUARIO,
    "UAM":            SQL_AUTOCOMPLETE_UAM,
    "Sistema Hídrico": SQL_AUTOCOMPLETE_SISHIDRICO,
}

# ---------------------------------------------------------------------------
# Monitoramento — busca de medidores
# standalone: JanelaMonitoramento.buscar_medidores_avancada
# ---------------------------------------------------------------------------

# Base: CNARH e Usuário — appenda filtro via f-string (ver páginas)
SQL_BUSCA_BASE = """
    SELECT DISTINCT
        i.intervencao_id                         AS id,
        i.rotulo_intervencao_medidor             AS rotulo_medidor,
        COALESCE(tb.vazao_nominal, 0)            AS vazao_nominal,
        COALESCE(i.usuario, 'Não informado')     AS usuario,
        COALESCE(i.operador, 'Não informado')    AS operador,
        i.nu_cnarh                               AS cnarh,
        i.nu_interferencia_cnarh                 AS codigo_interferencia
    FROM view_usuario_operador_id_rotulo i
    LEFT JOIN tb_intervencao tb ON tb.id = i.intervencao_id
    WHERE i.nu_interferencia_cnarh IS NOT NULL
      AND i.nu_interferencia_cnarh <> 'TESTE'
      AND i.rotulo_intervencao_medidor !~~ '%%999%%'
      AND i.rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND i.rotulo_intervencao_medidor !~~ '%%#'
"""
# Uso: SQL_BUSCA_BASE + " AND LOWER(i.nu_cnarh::text) LIKE LOWER(%s) ORDER BY rotulo_medidor;"
# Uso: SQL_BUSCA_BASE + " AND LOWER(i.usuario) LIKE LOWER(%s) ORDER BY rotulo_medidor;"

SQL_BUSCA_CNARH = (
    SQL_BUSCA_BASE
    + " AND LOWER(i.nu_cnarh::text) LIKE LOWER(%s) ORDER BY rotulo_medidor;"
)

SQL_BUSCA_USUARIO = (
    SQL_BUSCA_BASE
    + " AND LOWER(i.usuario) LIKE LOWER(%s) ORDER BY rotulo_medidor;"
)

# UAM — join espacial PostGIS
SQL_BUSCA_UAM = """
    SELECT DISTINCT
        v.id,
        v.rotulo_medidor,
        v.vazao_nominal,
        COALESCE(v.nome_usuario, 'Não informado')  AS usuario,
        COALESCE(v.nome_operador, 'Não informado') AS operador,
        v.nu_cnarh                                 AS cnarh,
        v.nu_interferencia_cnarh                   AS codigo_interferencia
    FROM view_ft_intervencao v
    JOIN ft_uam_buffer s
      ON ST_Intersects(v.geom, ST_Transform(s.geom, 4326))
    WHERE LOWER(s.nmautomonit) LIKE LOWER(%s)
      AND v.vazao_nominal > 0
    ORDER BY v.rotulo_medidor;
"""

# Sistema Hídrico — join espacial PostGIS
SQL_BUSCA_SISHIDRICO = """
    SELECT DISTINCT
        v.id,
        v.rotulo_medidor,
        v.vazao_nominal,
        COALESCE(v.nome_usuario, 'Não informado')  AS usuario,
        COALESCE(v.nome_operador, 'Não informado') AS operador,
        v.nu_cnarh                                 AS cnarh,
        v.nu_interferencia_cnarh                   AS codigo_interferencia
    FROM view_ft_intervencao v
    JOIN ft_sishidrico_buffer s
      ON ST_Intersects(v.geom, ST_Transform(s.geom, 4326))
    WHERE LOWER(s.bafnm) LIKE LOWER(%s)
      AND v.vazao_nominal > 0
    ORDER BY v.rotulo_medidor;
"""

# Mapa critério → query de busca completa
SQL_BUSCA: dict[str, str] = {
    "CNARH":          SQL_BUSCA_CNARH,
    "Usuário":        SQL_BUSCA_USUARIO,
    "UAM":            SQL_BUSCA_UAM,
    "Sistema Hídrico": SQL_BUSCA_SISHIDRICO,
}

# ---------------------------------------------------------------------------
# Monitoramento — verificação consumo vs. outorgado
# standalone: VerificacaoOutorgadoThread._run_mensal / _run_por_periodo
# ---------------------------------------------------------------------------

# Consumo mensal — parâmetros: (mes, ano)
SQL_CONSUMO_MENSAL = """
    SELECT
        i.nu_interferencia_cnarh::integer,
        i.nu_cnarh,
        sfi.nome_empreendimento,
        i.usuario,
        i.operador,
        STRING_AGG(DISTINCT i.rotulo_intervencao_medidor, ', '
            ORDER BY i.rotulo_intervencao_medidor) AS rotulos_medidores,
        COALESCE(SUM(t.consumo_diario), 0)         AS consumo_mes
    FROM view_usuario_operador_id_rotulo i
    LEFT JOIN tb_telemetria_intervencao_diaria t
           ON i.intervencao_id = t.intervencao_id
          AND EXTRACT(MONTH FROM t.data) = %s
          AND EXTRACT(YEAR  FROM t.data) = %s
    LEFT JOIN tb_intervencao tb ON tb.id = i.intervencao_id
    LEFT JOIN public.tb_mv_sfi_cnarh40 sfi
           ON sfi.codigo_interferencia = i.nu_interferencia_cnarh::integer
    WHERE i.nu_interferencia_cnarh IS NOT NULL
      AND i.nu_interferencia_cnarh <> 'TESTE'
      AND i.rotulo_intervencao_medidor !~~ '%%999%%'
      AND i.rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND i.rotulo_intervencao_medidor !~~ '%%#'
    GROUP BY i.nu_interferencia_cnarh, i.nu_cnarh,
             i.usuario, i.operador, sfi.nome_empreendimento
    HAVING COALESCE(SUM(t.consumo_diario), 0) > 0;
"""

# Consumo por período — parâmetros: (data_inicio, data_fim)
SQL_CONSUMO_PERIODO = """
    SELECT
        i.nu_interferencia_cnarh::integer,
        i.nu_cnarh,
        sfi.nome_empreendimento,
        i.usuario,
        i.operador,
        STRING_AGG(DISTINCT i.rotulo_intervencao_medidor, ', '
            ORDER BY i.rotulo_intervencao_medidor) AS rotulos_medidores,
        COALESCE(SUM(t.consumo_diario), 0)         AS consumo_mes
    FROM view_usuario_operador_id_rotulo i
    LEFT JOIN tb_telemetria_intervencao_diaria t
           ON i.intervencao_id = t.intervencao_id
          AND t.data BETWEEN %s AND %s
    LEFT JOIN tb_intervencao tb ON tb.id = i.intervencao_id
    LEFT JOIN public.tb_mv_sfi_cnarh40 sfi
           ON sfi.codigo_interferencia = i.nu_interferencia_cnarh::integer
    WHERE i.nu_interferencia_cnarh IS NOT NULL
      AND i.nu_interferencia_cnarh <> 'TESTE'
      AND i.rotulo_intervencao_medidor !~~ '%%999%%'
      AND i.rotulo_intervencao_medidor !~~ '%%VERDE GRANDE%%'
      AND i.rotulo_intervencao_medidor !~~ '%%#'
    GROUP BY i.nu_interferencia_cnarh, i.nu_cnarh,
             i.usuario, i.operador, sfi.nome_empreendimento
    HAVING COALESCE(SUM(t.consumo_diario), 0) > 0;
"""

# Volume outorgado mensal — parâmetro: (mes,) — coluna dinâmica via CASE
SQL_OUTORGADO_MENSAL = """
    SELECT
        codigo_interferencia,
        CASE %s
            WHEN 1  THEN vol_jan  WHEN 2  THEN vol_fev
            WHEN 3  THEN vol_mar  WHEN 4  THEN vol_abr
            WHEN 5  THEN vol_mai  WHEN 6  THEN vol_jun
            WHEN 7  THEN vol_jul  WHEN 8  THEN vol_ago
            WHEN 9  THEN vol_set  WHEN 10 THEN vol_out
            WHEN 11 THEN vol_nov  WHEN 12 THEN vol_dez
        END AS volume_outorgado_mes
    FROM view_volume_outorgado
    WHERE CASE %s
        WHEN 1  THEN vol_jan  WHEN 2  THEN vol_fev
        WHEN 3  THEN vol_mar  WHEN 4  THEN vol_abr
        WHEN 5  THEN vol_mai  WHEN 6  THEN vol_jun
        WHEN 7  THEN vol_jul  WHEN 8  THEN vol_ago
        WHEN 9  THEN vol_set  WHEN 10 THEN vol_out
        WHEN 11 THEN vol_nov  WHEN 12 THEN vol_dez
    END > 0;
"""
# Parâmetros: (mes, mes) — repetido pois aparece em SELECT e WHERE

# ---------------------------------------------------------------------------
# Cadastro — standalone: tela_cadastro_medidores.py
# ---------------------------------------------------------------------------

SQL_OPERADORES_LISTA = (
    "SELECT DISTINCT nome, email FROM tb_operador_telemetria ORDER BY nome ASC;"
)
SQL_EQUIPAMENTOS = "SELECT descricao FROM tb_tipo_medidor;"
SQL_MODOS_TX     = "SELECT descricao FROM tb_modo_transmissao;"

# Busca de interferências por CNARH — parâmetro: (nu_cnarh,)
SQL_BUSCA_INTERFERENCIA = """
    SELECT DISTINCT
        nome_usuario,
        numero_cadastro,
        numero_resolucao,
        codigo_interferencia
    FROM tb_mapserver_obrigatoriedade
    WHERE LOWER(nu_cnarh) = LOWER(%s)
    ORDER BY numero_cadastro;
"""
