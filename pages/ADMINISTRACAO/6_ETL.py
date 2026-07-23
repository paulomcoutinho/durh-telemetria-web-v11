# standalone: widget_atualizacao_base.py → ETLWorker + WidgetAtualizacaoBase
# Etapa 1: ArcGIS MapServer (portal1.snirh.gov.br) → tb_mapserver_obrigatoriedade
# Etapa 2: Oracle DW (CNARH40.MV_SFI_CNARH40_V1)   → tb_mv_sfi_cnarh40
#          Etapa 2 requer ORACLE_* em st.secrets — desabilitada se ausente.
#
# Otimização aplicada na Etapa 1:
# - A tabela final NÃO é mais atualizada espacialmente com dois UPDATEs pesados.
# - Os dados do MapServer são carregados em uma tabela temporária/staging.
# - A geometria do ponto é calculada uma única vez na staging.
# - O enriquecimento espacial é feito no INSERT final, via LEFT JOIN LATERAL.
# - A tabela final só é truncada/reconstruída depois que a staging já está pronta.
import json
import ssl
import time
import traceback
import urllib.request
from datetime import datetime

import psycopg2
from psycopg2.extras import execute_values
import streamlit as st

from components.auth import require_auth, require_write, check_db_alive
from components.auditoria import registrar_auditoria, registrar_auditoria_obrigatoria
from components.theme import apply_theme
from components.config import ORACLE_CONFIG, get_db_config, get_db_credentials, is_dev_mode
from components.db import assert_write_allowed

# A página de ETL precisa de bastante largura para exibir o log de andamento.
# Deve ficar antes de qualquer outro comando Streamlit da página.
st.set_page_config(page_title="ETL — Atualizar Base", layout="wide")


def _apply_etl_log_layout() -> None:
    """Amplia a área útil da página e dos blocos de log/status do ETL.

    O log era renderizado estreito quando o status ficava dentro de uma coluna
    de botão. Além de mover a execução para fora da coluna, este CSS garante
    uma área central bem mais larga, com rolagem horizontal quando houver linhas
    extensas.
    """
    st.markdown(
        """
        <style>
            /* Equivale a uma área útil cerca de 3,5x maior que o padrão estreito. */
            .block-container {
                max-width: 160rem !important;
                padding-left: 2rem !important;
                padding-right: 2rem !important;
            }

            div[data-testid="stStatusWidget"],
            div[data-testid="stStatusWidget"] > div,
            div[data-testid="stCodeBlock"] {
                width: 100% !important;
                max-width: 100% !important;
            }

            div[data-testid="stCodeBlock"] pre {
                white-space: pre !important;
                overflow-x: auto !important;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )


apply_theme()
_apply_etl_log_layout()
require_auth()
require_write()
check_db_alive()

# ---------------------------------------------------------------------------
# Constantes — idênticas ao standalone, com staging temporária para Etapa 1
# ---------------------------------------------------------------------------
MAPSERVER_URL     = (
    "https://portal1.snirh.gov.br/server/rest/services/SFI/"
    "Obrigatoriedade_Automonitoramento_DW_v5/MapServer/0"
)
TABLE_ETAPA1      = "tb_mapserver_obrigatoriedade"
TABLE_ETAPA2      = "tb_mv_sfi_cnarh40"
SCHEMA            = "public"
BATCH_SIZE        = 500
PAGE_SIZE         = 2000
MAX_RETRY         = 3
PAUSA_SEG         = 2.0
MINIMO_ESPERADO   = 10_000

# Tabela temporária criada dentro da sessão PostgreSQL da Etapa 1.
# Não recebe schema porque TEMP TABLE fica no schema temporário da conexão.
STAGE_ETAPA1      = "tmp_mapserver_obrigatoriedade_etl"
TARGET_SRID       = 4674

# ---------------------------------------------------------------------------
# Utilitários de conexão
# LGPD: a senha Oracle e passada como argumento lido na thread principal.
# As credenciais técnicas PostgreSQL são obtidas somente pela configuração web.
# ---------------------------------------------------------------------------
def _get_pg() -> psycopg2.extensions.connection:
    assert_write_allowed()
    host, port, dbname = get_db_config()
    user, password = get_db_credentials(write=True)
    return psycopg2.connect(
        host=host,
        port=port,
        dbname=dbname,
        user=user,
        password=password,
        connect_timeout=30,
    )


def _ssl_ctx():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    return ctx


# ---------------------------------------------------------------------------
# Conversores — standalone: ETLWorker._converter_valor / _converter_timestamp_ms
# ---------------------------------------------------------------------------
def _converter_valor(val):
    if val is None or val == "" or val == "NULL":
        return None
    return val


def _converter_timestamp_ms(val):
    if val is None:
        return None
    try:
        import datetime as _dt
        return _dt.datetime.utcfromtimestamp(int(val) / 1000.0).date()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# DDL helpers — standalone: ETLWorker._table_exists / _create_table_etapa1
# ---------------------------------------------------------------------------
def _table_exists(cur, schema: str, tbl: str) -> bool:
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema=%s AND table_name=%s)",
        (schema, tbl),
    )
    row = cur.fetchone()
    return bool(row[0]) if row else False


def _truncate_or_delete(cur, conn, schema: str, tbl: str, log) -> None:
    """Limpa uma tabela e confirma imediatamente.

    Mantido para a Etapa 2 e para compatibilidade com o comportamento original.
    Na Etapa 1 otimizada, a limpeza final usa _truncate_or_delete_no_commit para
    manter TRUNCATE + INSERT na mesma transação.
    """
    log(f"   Tabela existente '{schema}.{tbl}' encontrada — limpando...")
    try:
        cur.execute(f"TRUNCATE {schema}.{tbl} RESTART IDENTITY")
        conn.commit()
        log("   ✓ Tabela truncada")
    except psycopg2.errors.InsufficientPrivilege:
        conn.rollback()
        log("   ⚠ Sem permissão p/ TRUNCATE. Usando DELETE...")
        cur.execute(f"DELETE FROM {schema}.{tbl}")
        conn.commit()
        log("   ✓ Tabela limpa com DELETE")


def _truncate_or_delete_no_commit(cur, conn, schema: str, tbl: str, log) -> None:
    """Limpa a tabela final sem commit, para permitir rollback se o INSERT falhar."""
    log(f"   Limpando tabela final '{schema}.{tbl}'...")
    try:
        cur.execute(f"TRUNCATE {schema}.{tbl} RESTART IDENTITY")
        log("   ✓ Tabela final truncada")
    except psycopg2.errors.InsufficientPrivilege:
        conn.rollback()
        log("   ⚠ Sem permissão p/ TRUNCATE. Usando DELETE dentro da transação final...")
        cur.execute(f"DELETE FROM {schema}.{tbl}")
        log("   ✓ Tabela final limpa com DELETE")


def _create_table_etapa1(cur, conn, schema: str, tbl: str, log, truncate_existing: bool = False) -> None:
    """Garante a existência da tabela da Etapa 1.

    Diferença proposital em relação ao fluxo original:
    - por padrão, não trunca a tabela existente no início;
    - a substituição dos dados ocorre somente depois que a staging estiver pronta.
    """
    if _table_exists(cur, schema, tbl):
        if truncate_existing:
            _truncate_or_delete(cur, conn, schema, tbl, log)
        else:
            log(f"   Tabela existente '{schema}.{tbl}' encontrada — será substituída ao final.")
    else:
        log(f"   Criando tabela '{schema}.{tbl}'...")
        cur.execute(f"""
            CREATE TABLE {schema}.{tbl} (
                codigo_interferencia      integer,
                numero_regla              text,
                numero_cadastro           text,
                nome_empreendimento       text,
                nome_usuario              text,
                dr_max_telem              date,
                dr_fim_telem              date,
                motivo_obrigatoriedade    text,
                classe_monitoramento      text,
                tipo_interferencia        text,
                dr_inicio_outorga         date,
                dr_vencimento_outorga     date,
                vazao_media_m3_h          double precision,
                vazao_maxima_m3_h         double precision,
                finalidade_outorga        text,
                dominio                   text,
                numero_resolucao          text,
                orgao_origem              text,
                longitude                 double precision,
                latitude                  double precision,
                bafcd                     text,
                bafnm                     text,
                cdautomonit               integer,
                nmautomonit               text,
                cdugrh                    integer,
                nmugrh                    text,
                CONSTRAINT {tbl}_pk PRIMARY KEY (codigo_interferencia)
            )
        """)
        conn.commit()

    # Mantidos para preservar a estrutura e os usos externos da tabela.
    # Como a Etapa 1 agora não faz UPDATE espacial na final, o custo desses
    # índices passa a ser menor do que no fluxo anterior.
    for idx_sql in (
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_lon  ON {schema}.{tbl}(longitude)",
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_lat  ON {schema}.{tbl}(latitude)",
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_xy   ON {schema}.{tbl}(longitude, latitude)",
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_codi ON {schema}.{tbl}(codigo_interferencia)",
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_cad  ON {schema}.{tbl}(numero_cadastro)",
    ):
        cur.execute(idx_sql)
    conn.commit()
    log("   ✓ Tabela final e índices prontos")


def _set_permissions(cur, conn, schema: str, tbl: str, etapa2: bool, log) -> None:
    if is_dev_mode():
        cur.execute(f"GRANT ALL ON TABLE {schema}.{tbl} TO postgres")
        conn.commit()
        log("   ✓ Permissões configuradas para postgres (dev local)")
        return

    if etapa2:
        cur.execute(
            f"GRANT TRUNCATE, INSERT, UPDATE, DELETE, SELECT "
            f"ON TABLE {schema}.{tbl} TO telemetria_rw"
        )
        cur.execute(f"GRANT SELECT ON TABLE {schema}.{tbl} TO telemetria_ro")
        cur.execute(
            f"GRANT TRUNCATE, INSERT, UPDATE, DELETE, SELECT "
            f"ON TABLE {schema}.{tbl} TO durh_web_rw"
        )
        cur.execute(f"GRANT SELECT ON TABLE {schema}.{tbl} TO durh_web_ro")
    else:
        cur.execute(f"GRANT ALL ON TABLE {schema}.{tbl} TO telemetria_rw")
        cur.execute(f"GRANT SELECT ON TABLE {schema}.{tbl} TO telemetria_ro")
        cur.execute(f"GRANT ALL ON TABLE {schema}.{tbl} TO durh_web_rw")
        cur.execute(f"GRANT SELECT ON TABLE {schema}.{tbl} TO durh_web_ro")
    conn.commit()
    log("   Permissoes configuradas para web e clientes legados")


# ---------------------------------------------------------------------------
# Etapa 1 — helpers de staging e enriquecimento espacial otimizado
# ---------------------------------------------------------------------------
def _ensure_reference_spatial_indexes(cur, conn, log) -> None:
    """Tenta garantir índices GiST nas tabelas de referência espacial.

    Se o usuário não for dono dessas tabelas, o ETL não deve falhar só por não
    conseguir criar índice. Nesse caso, registra aviso e prossegue.
    """
    checks = (
        (
            "ft_sishidrico_buffer_geom_idx",
            "public.ft_sishidrico_buffer",
            "CREATE INDEX IF NOT EXISTS ft_sishidrico_buffer_geom_idx "
            "ON public.ft_sishidrico_buffer USING GIST (geom)",
            "ANALYZE public.ft_sishidrico_buffer",
        ),
        (
            "ft_uam_buffer_geom_idx",
            "public.ft_uam_buffer",
            "CREATE INDEX IF NOT EXISTS ft_uam_buffer_geom_idx "
            "ON public.ft_uam_buffer USING GIST (geom)",
            "ANALYZE public.ft_uam_buffer",
        ),
    )

    log("   Verificando índices espaciais das tabelas de referência...")
    for idx_name, table_name, create_sql, analyze_sql in checks:
        try:
            cur.execute(create_sql)
            cur.execute(analyze_sql)
            conn.commit()
            log(f"   ✓ Índice/estatísticas ok: {idx_name} em {table_name}")
        except psycopg2.Error as e:
            conn.rollback()
            log(
                f"   ⚠ Não foi possível criar/analisar {idx_name} em {table_name}. "
                f"Prosseguindo com a estrutura existente. Detalhe: {e.pgerror or e}"
            )


def _create_stage_etapa1(cur, conn, stage_tbl: str, log) -> None:
    log("   Criando staging temporária da Etapa 1...")
    cur.execute(f"DROP TABLE IF EXISTS {stage_tbl}")
    cur.execute(f"""
        CREATE TEMP TABLE {stage_tbl} (
            codigo_interferencia      integer,
            numero_regla              text,
            numero_cadastro           text,
            nome_empreendimento       text,
            nome_usuario              text,
            dr_max_telem              date,
            dr_fim_telem              date,
            motivo_obrigatoriedade    text,
            classe_monitoramento      text,
            tipo_interferencia        text,
            dr_inicio_outorga         date,
            dr_vencimento_outorga     date,
            vazao_media_m3_h          double precision,
            vazao_maxima_m3_h         double precision,
            finalidade_outorga        text,
            dominio                   text,
            numero_resolucao          text,
            orgao_origem              text,
            longitude                 double precision,
            latitude                  double precision,
            geom_4674                 geometry(Point, {TARGET_SRID})
        ) ON COMMIT PRESERVE ROWS
    """)
    conn.commit()
    log("   ✓ Staging temporária criada")


def _prepare_stage_geometry(cur, conn, stage_tbl: str, log) -> None:
    log("   Calculando geometria 4674 uma única vez na staging...")
    cur.execute(f"""
        UPDATE {stage_tbl}
        SET geom_4674 = ST_Transform(
            ST_SetSRID(ST_MakePoint(longitude, latitude), 4326),
            {TARGET_SRID}
        )
        WHERE latitude IS NOT NULL
          AND longitude IS NOT NULL
    """)
    n_geom = cur.rowcount

    log("   Criando índices temporários para o join espacial...")
    cur.execute(f"CREATE INDEX {stage_tbl}_geom_idx ON {stage_tbl} USING GIST (geom_4674)")
    cur.execute(f"CREATE INDEX {stage_tbl}_cod_idx  ON {stage_tbl} (codigo_interferencia)")
    cur.execute(f"ANALYZE {stage_tbl}")
    conn.commit()
    log(f"   ✓ {n_geom} geometrias calculadas e staging indexada")


def _replace_etapa1_from_stage(cur, conn, schema: str, tbl: str, stage_tbl: str, log) -> int:
    """Substitui a tabela final a partir da staging já carregada e indexada.

    O enriquecimento espacial é feito no SELECT final, evitando dois UPDATEs
    sobre a tabela definitiva.
    """
    final_cols = [pg for _, (pg, _) in FIELD_MAPPING.items()] + [
        "longitude", "latitude",
        "bafcd", "bafnm",
        "cdautomonit", "nmautomonit", "cdugrh", "nmugrh",
    ]

    _truncate_or_delete_no_commit(cur, conn, schema, tbl, log)

    log("   Inserindo dados finais já enriquecidos espacialmente...")
    cur.execute(f"""
        INSERT INTO {schema}.{tbl} ({', '.join(final_cols)})
        SELECT
            s.codigo_interferencia,
            s.numero_regla,
            s.numero_cadastro,
            s.nome_empreendimento,
            s.nome_usuario,
            s.dr_max_telem,
            s.dr_fim_telem,
            s.motivo_obrigatoriedade,
            s.classe_monitoramento,
            s.tipo_interferencia,
            s.dr_inicio_outorga,
            s.dr_vencimento_outorga,
            s.vazao_media_m3_h,
            s.vazao_maxima_m3_h,
            s.finalidade_outorga,
            s.dominio,
            s.numero_resolucao,
            s.orgao_origem,
            s.longitude,
            s.latitude,
            baf.bafcd,
            baf.bafnm,
            uam.cdautomonit,
            uam.nmautomonit,
            uam.cdugrh,
            uam.nmugrh
        FROM {stage_tbl} AS s
        LEFT JOIN LATERAL (
            SELECT src.bafcd, src.bafnm
            FROM public.ft_sishidrico_buffer AS src
            WHERE s.geom_4674 IS NOT NULL
              AND src.geom && s.geom_4674
              AND ST_Intersects(s.geom_4674, src.geom)
            LIMIT 1
        ) AS baf ON TRUE
        LEFT JOIN LATERAL (
            SELECT src.cdautomonit, src.nmautomonit, src.cdugrh, src.nmugrh
            FROM public.ft_uam_buffer AS src
            WHERE s.geom_4674 IS NOT NULL
              AND src.geom && s.geom_4674
              AND ST_Intersects(s.geom_4674, src.geom)
            LIMIT 1
        ) AS uam ON TRUE
        ORDER BY s.codigo_interferencia
    """)
    n = cur.rowcount

    cur.execute(f"ANALYZE {schema}.{tbl}")
    conn.commit()
    log(f"   ✓ Tabela final reconstruída com {n} registros")
    return n


def _populate_spatial(cur, conn, schema: str, tbl: str, log) -> None:
    """Fallback legado otimizado: preenche baf + uam em tabela existente.

    A Etapa 1 principal deste arquivo não usa mais esta função. Ela foi mantida
    por compatibilidade com o desenho original, caso alguém a chame isoladamente.
    """
    log("   Fallback: enriquecimento espacial em tabela existente...")
    _ensure_reference_spatial_indexes(cur, conn, log)

    tmp = f"tmp_{tbl}_pontos"
    cur.execute(f"DROP TABLE IF EXISTS {tmp}")
    cur.execute(f"""
        CREATE TEMP TABLE {tmp} AS
        SELECT
            codigo_interferencia,
            ST_Transform(
                ST_SetSRID(ST_MakePoint(longitude, latitude), 4326),
                {TARGET_SRID}
            ) AS geom_4674
        FROM {schema}.{tbl}
        WHERE latitude IS NOT NULL
          AND longitude IS NOT NULL
    """)
    cur.execute(f"CREATE INDEX {tmp}_geom_idx ON {tmp} USING GIST (geom_4674)")
    cur.execute(f"CREATE INDEX {tmp}_cod_idx  ON {tmp} (codigo_interferencia)")
    cur.execute(f"ANALYZE {tmp}")
    conn.commit()

    cur.execute(f"""
        WITH enriquecido AS (
            SELECT
                p.codigo_interferencia,
                baf.bafcd,
                baf.bafnm,
                uam.cdautomonit,
                uam.nmautomonit,
                uam.cdugrh,
                uam.nmugrh
            FROM {tmp} AS p
            LEFT JOIN LATERAL (
                SELECT src.bafcd, src.bafnm
                FROM public.ft_sishidrico_buffer AS src
                WHERE src.geom && p.geom_4674
                  AND ST_Intersects(p.geom_4674, src.geom)
                LIMIT 1
            ) baf ON TRUE
            LEFT JOIN LATERAL (
                SELECT src.cdautomonit, src.nmautomonit, src.cdugrh, src.nmugrh
                FROM public.ft_uam_buffer AS src
                WHERE src.geom && p.geom_4674
                  AND ST_Intersects(p.geom_4674, src.geom)
                LIMIT 1
            ) uam ON TRUE
        )
        UPDATE {schema}.{tbl} AS tgt
        SET
            bafcd = e.bafcd,
            bafnm = e.bafnm,
            cdautomonit = e.cdautomonit,
            nmautomonit = e.nmautomonit,
            cdugrh = e.cdugrh,
            nmugrh = e.nmugrh
        FROM enriquecido e
        WHERE tgt.codigo_interferencia = e.codigo_interferencia
          AND (
              tgt.bafcd,
              tgt.bafnm,
              tgt.cdautomonit,
              tgt.nmautomonit,
              tgt.cdugrh,
              tgt.nmugrh
          ) IS DISTINCT FROM (
              e.bafcd,
              e.bafnm,
              e.cdautomonit,
              e.nmautomonit,
              e.cdugrh,
              e.nmugrh
          )
    """)
    conn.commit()
    log(f"   ✓ {cur.rowcount} registros atualizados no fallback espacial")


# ---------------------------------------------------------------------------
# Paginação ArcGIS — standalone: ETLWorker._fetch_mapserver_paginado
# PAGE_SIZE=2000, retry 3×, backoff exponencial, pausa entre páginas
# ---------------------------------------------------------------------------
def _fetch_mapserver_paginado(url: str, log) -> list:
    features  = []
    offset    = 0
    ctx       = _ssl_ctx()

    while True:
        query_url = (
            f"{url}/query?where=1%3D1"
            f"&outFields=*&returnGeometry=true&outSR=4326"
            f"&resultOffset={offset}&resultRecordCount={PAGE_SIZE}&f=json"
        )
        req = urllib.request.Request(
            query_url, headers={"User-Agent": "DURH-Telemetria-Web"}
        )
        ultima_exc = None
        for tentativa in range(1, MAX_RETRY + 1):
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
                    data = json.loads(r.read().decode("utf-8"))
                ultima_exc = None
                break
            except Exception as e:
                ultima_exc = e
                espera = PAUSA_SEG * (2 ** (tentativa - 1))
                log(
                    f"   ⚠ Tentativa {tentativa}/{MAX_RETRY} falhou "
                    f"(offset {offset}): {e}. Aguardando {espera:.0f}s…"
                )
                time.sleep(espera)

        if ultima_exc:
            raise RuntimeError(
                f"Falha após {MAX_RETRY} tentativas (offset {offset}): {ultima_exc}"
            )
        if "error" in data:
            raise RuntimeError(f"Erro do serviço: {data['error'].get('message','?')}")

        page = data.get("features", [])
        features.extend(page)
        log(f"   … {len(features)} feições recebidas (offset {offset})")

        if not data.get("exceededTransferLimit", False) or not page:
            break

        offset += PAGE_SIZE
        time.sleep(PAUSA_SEG)

    return features


# ---------------------------------------------------------------------------
# Etapa 1 — ArcGIS MapServer → PostGIS
# standalone: ETLWorker._execute_etapa1()
# ---------------------------------------------------------------------------
FIELD_MAPPING = {
    "código_interferencia":                  ("codigo_interferencia",   "integer"),
    "número_regla":                          ("numero_regla",           "varchar"),
    "número_cnarh":                          ("numero_cadastro",        "varchar"),
    "empreendimento":                        ("nome_empreendimento",    "varchar"),
    "responsável":                           ("nome_usuario",           "varchar"),
    "prazo_máximo_início_automonitoramento": ("dr_max_telem",           "date"),
    "fim_obrigatoriedade_automonitoramento": ("dr_fim_telem",           "date"),
    "motivo_obrigatoriedade":                ("motivo_obrigatoriedade", "varchar"),
    "classe_monitoramento":                  ("classe_monitoramento",   "varchar"),
    "tipo_interferência":                    ("tipo_interferencia",     "varchar"),
    "data_inicial_outorga":                  ("dr_inicio_outorga",      "date"),
    "data_vencimento_outorga":               ("dr_vencimento_outorga",  "date"),
    "vazao_media_m3_h":                      ("vazao_media_m3_h",       "double"),
    "vazao_maxima_m3_h":                     ("vazao_maxima_m3_h",      "double"),
    "finalidade_outorga":                    ("finalidade_outorga",     "varchar"),
    "dominio":                               ("dominio",                "varchar"),
    "número_ato_outorga":                    ("numero_resolucao",       "varchar"),
    "Órgão_origem":                          ("orgao_origem",           "varchar"),
}


def _executar_etapa1(log) -> tuple[bool, int]:
    sep = "=" * 56
    log(sep)
    log("ETAPA 1: ARCGIS MAPSERVER → POSTGIS")
    log(f"Tabela destino: {SCHEMA}.{TABLE_ETAPA1}")
    log(sep)

    conn = None
    try:
        log("1. Conectando ao PostgreSQL…")
        conn = _get_pg()
        cur  = conn.cursor()
        log("   ✓ Conectado com credencial técnica web de escrita")

        log("2. Verificando disponibilidade do MapServer…")
        req = urllib.request.Request(
            f"{MAPSERVER_URL}?f=json",
            headers={"User-Agent": "DURH-Telemetria-Web"},
        )
        try:
            with urllib.request.urlopen(req, context=_ssl_ctx(), timeout=15) as r:
                status_json = json.loads(r.read().decode("utf-8"))
            if "error" in status_json:
                raise RuntimeError(status_json["error"].get("message", "Erro desconhecido"))
            log(f"   ✓ Serviço disponível — camada: {status_json.get('name', '?')}")
        except Exception as e:
            log(f"   ✗ Serviço indisponível: {e}")
            return False, 0

        log("3. Garantindo tabela final, permissões e índices de apoio…")
        _create_table_etapa1(cur, conn, SCHEMA, TABLE_ETAPA1, log, truncate_existing=False)
        _set_permissions(cur, conn, SCHEMA, TABLE_ETAPA1, etapa2=False, log=log)
        _ensure_reference_spatial_indexes(cur, conn, log)

        log("4. Buscando feições por partes (page_size=2000, retry=3)…")
        all_features = _fetch_mapserver_paginado(MAPSERVER_URL, log)
        total = len(all_features)
        log(f"   ✓ {total} feições recebidas no total")

        if total < MINIMO_ESPERADO:
            log(
                f"   ✗ Serviço retornou apenas {total} feições "
                f"(mínimo esperado: {MINIMO_ESPERADO}). Importação interrompida."
            )
            return False, 0

        log("5. Criando staging temporária...")
        _create_stage_etapa1(cur, conn, STAGE_ETAPA1, log)

        log("6. Importando feições para staging...")
        col_names    = [pg for _, (pg, _) in FIELD_MAPPING.items()] + ["longitude", "latitude"]
        insert_sql   = f"INSERT INTO {STAGE_ETAPA1} ({', '.join(col_names)}) VALUES %s"

        batch, total_imp, erros, ignorados_codigo_nulo = [], 0, 0, 0
        for feat_json in all_features:
            try:
                attrs = feat_json.get("attributes", {})
                geom  = feat_json.get("geometry", {})
                row   = []
                for arc_name, (_, ftype) in FIELD_MAPPING.items():
                    val = attrs.get(arc_name)
                    if ftype == "date" and isinstance(val, int):
                        row.append(_converter_timestamp_ms(val))
                    else:
                        row.append(_converter_valor(val))
                if row[0] is None:
                    ignorados_codigo_nulo += 1
                    continue

                row += [geom.get("x"), geom.get("y")]
                batch.append(tuple(row))

                if len(batch) >= BATCH_SIZE:
                    execute_values(cur, insert_sql, batch, page_size=BATCH_SIZE)
                    conn.commit()
                    total_imp += len(batch)
                    log(f"   … {total_imp}/{total} registros carregados na staging")
                    batch = []
            except Exception as e_feat:
                erros += 1
                log(f"   ⚠ Erro em feição: {e_feat}")

        if batch:
            execute_values(cur, insert_sql, batch, page_size=BATCH_SIZE)
            conn.commit()
            total_imp += len(batch)

        if ignorados_codigo_nulo:
            log(
                f"   {ignorados_codigo_nulo} feições ignoradas com codigo_interferencia nulo"
            )

        log(f"   ✓ Carga em staging concluída: {total_imp} registros, {erros} erros")

        log("7. Preparando geometria temporária e índices espaciais...")
        _prepare_stage_geometry(cur, conn, STAGE_ETAPA1, log)

        log("8. Enriquecimento espacial e reconstrução da tabela final...")
        total_final = _replace_etapa1_from_stage(cur, conn, SCHEMA, TABLE_ETAPA1, STAGE_ETAPA1, log)
        if total_final != total_imp:
            log(
                f"   ⚠ Atenção: staging tinha {total_imp} registros, "
                f"mas a final recebeu {total_final}. Verifique duplicidades ou restrições."
            )

        log(sep)
        log("✓ ETAPA 1 CONCLUÍDA!")
        log(sep)
        return True, total_final

    except Exception as e:
        log(f"✗ ERRO ETAPA 1: {e}")
        log(traceback.format_exc())
        if conn:
            conn.rollback()
        return False, 0
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Etapa 2 — Oracle DW → PostGIS (opcional)
# standalone: ETLWorker._execute_etapa2()
# Só é chamada se ORACLE_* estiver configurado em st.secrets.
# ---------------------------------------------------------------------------
def _create_table_etapa2(cur, conn, schema: str, tbl: str, log) -> None:
    if _table_exists(cur, schema, tbl):
        _truncate_or_delete(cur, conn, schema, tbl, log)
    else:
        log(f"   Criando tabela '{schema}.{tbl}'…")
        cur.execute(f"""
            CREATE TABLE {schema}.{tbl} (
                codigo_interferencia integer,
                numero_cadastro      text,
                nome_empreendimento  text,
                numero_resolucao     text,
                tipo_interferencia   text,
                vol_anual            numeric,
                vol_jan  numeric, vol_fev numeric, vol_mar numeric,
                vol_abr  numeric, vol_mai numeric, vol_jun numeric,
                vol_jul  numeric, vol_ago numeric, vol_set numeric,
                vol_out  numeric, vol_nov numeric, vol_dez numeric,
                latitude  numeric,
                longitude numeric,
                CONSTRAINT {tbl}_pk PRIMARY KEY (codigo_interferencia)
            )
        """)
        conn.commit()
    for idx_sql in (
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_cod ON {schema}.{tbl}(codigo_interferencia)",
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_cad ON {schema}.{tbl}(numero_cadastro)",
        f"CREATE INDEX IF NOT EXISTS idx_{tbl}_xy  ON {schema}.{tbl}(longitude, latitude)",
    ):
        cur.execute(idx_sql)
    conn.commit()
    log("   ✓ Tabela e índices prontos")


def _executar_etapa2(ora_user, ora_pass, log) -> tuple[bool, int]:
    sep = "=" * 56
    log(sep)
    log("ETAPA 2: ORACLE DW → POSTGIS")
    log(f"Tabela destino: {SCHEMA}.{TABLE_ETAPA2}")
    log(sep)

    ora_conn = pg = None
    try:
        log("0. Carregando driver Oracle (oracledb)…")
        try:
            import oracledb
            log("   ✓ oracledb carregado")
        except ImportError:
            log("   ✗ oracledb não encontrado. Instale: pip install oracledb")
            return False, 0

        log("1. Conectando ao Oracle DW…")
        # LGPD: host/porta/serviço/usuário vêm de ORACLE_CONFIG (config.py);
        # a senha é a digitada nesta execução — nunca lida de disco/secrets.
        dsn = oracledb.makedsn(
            ORACLE_CONFIG["host"],
            ORACLE_CONFIG["port"],
            service_name=ORACLE_CONFIG["service_name"],
        )
        ora_conn = oracledb.connect(
            user=ora_user or ORACLE_CONFIG["user"],
            password=ora_pass,
            dsn=dsn,
        )
        log("   ✓ Conexão Oracle estabelecida")

        log("2. Conectando ao PostgreSQL…")
        pg  = _get_pg()
        cur = pg.cursor()
        log("   ✓ Conectado com credencial técnica web de escrita")

        log("3. Preparando tabela destino…")
        _create_table_etapa2(cur, pg, SCHEMA, TABLE_ETAPA2, log)
        _set_permissions(cur, pg, SCHEMA, TABLE_ETAPA2, etapa2=True, log=log)

        log("4. Criando tabela temporária…")
        cur.execute("""
            CREATE TEMP TABLE IF NOT EXISTS temp_cnarh (
                INT_CD integer,
                INT_NU_CNARH text, EMP_NM_EMPREENDIMENTO text,
                OUT_NU_ATO text, TIN_DS text,
                INT_QT_VOLUMEANUAL numeric,
                VOL_JAN numeric, VOL_FEV numeric, VOL_MAR numeric,
                VOL_ABR numeric, VOL_MAI numeric, VOL_JUN numeric,
                VOL_JUL numeric, VOL_AGO numeric, VOL_SET numeric,
                VOL_OUT numeric, VOL_NOV numeric, VOL_DEZ numeric,
                INT_NU_LATITUDE numeric, INT_NU_LONGITUDE numeric
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_tmp_cnarh_cd ON temp_cnarh (INT_CD)")
        pg.commit()
        log("   ✓ Tabela temporária temp_cnarh criada")

        log("5. Extraindo dados do Oracle (CNARH40.MV_SFI_CNARH40)…")
        ora_cur = ora_conn.cursor()
        ora_cur.execute("""
            SELECT DISTINCT
                INT_CD,
                UTL_RAW.CAST_TO_RAW(RTRIM(INT_NU_CNARH))         AS INT_NU_CNARH,
                UTL_RAW.CAST_TO_RAW(RTRIM(EMP_NM_EMPREENDIMENTO)) AS EMP_NM_EMPREENDIMENTO,
                UTL_RAW.CAST_TO_RAW(RTRIM(OUT_NU_ATO))            AS OUT_NU_ATO,
                UTL_RAW.CAST_TO_RAW(RTRIM(TIN_DS))                AS TIN_DS,
                INT_QT_VOLUMEANUAL,
                VOL_JAN, VOL_FEV, VOL_MAR, VOL_ABR, VOL_MAI, VOL_JUN,
                VOL_JUL, VOL_AGO, VOL_SET, VOL_OUT, VOL_NOV, VOL_DEZ,
                INT_NU_LATITUDE, INT_NU_LONGITUDE
            FROM CNARH40.MV_SFI_CNARH40_V1
            WHERE TIN_DS IN (:tin1, :tin2)
              AND INT_NU_CNARH IS NOT NULL
        """, tin1="Captação", tin2="Captação em Barramento de Regularização")

        rows = []
        for raw_row in ora_cur:
            decoded = tuple(
                (
                    v.replace(b"\x00", b"").decode("utf-8", errors="replace")
                    if isinstance(v, (bytes, bytearray))
                    else v
                )
                for v in raw_row
            )
            rows.append(decoded)
            if len(rows) % 5000 == 0:
                log(f"   … {len(rows)} linhas lidas do Oracle")
        ora_cur.close()
        log(f"   ✓ Query Oracle concluída: {len(rows)} linhas")

        log("6. Populando tabela temporária…")
        ins = """
            INSERT INTO temp_cnarh (
                INT_CD, INT_NU_CNARH, EMP_NM_EMPREENDIMENTO, OUT_NU_ATO, TIN_DS,
                INT_QT_VOLUMEANUAL,
                VOL_JAN, VOL_FEV, VOL_MAR, VOL_ABR, VOL_MAI, VOL_JUN,
                VOL_JUL, VOL_AGO, VOL_SET, VOL_OUT, VOL_NOV, VOL_DEZ,
                INT_NU_LATITUDE, INT_NU_LONGITUDE
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """
        for i in range(0, len(rows), BATCH_SIZE):
            chunk = rows[i: i + BATCH_SIZE]
            cur.executemany(ins, chunk)
            pg.commit()
            log(f"   … {min(i + BATCH_SIZE, len(rows))}/{len(rows)} linhas inseridas")

        log("7. Inserindo dados na tabela final…")
        cur.execute(f"""
            INSERT INTO {SCHEMA}.{TABLE_ETAPA2} (
                codigo_interferencia, numero_cadastro, nome_empreendimento,
                numero_resolucao, tipo_interferencia, vol_anual,
                vol_jan, vol_fev, vol_mar, vol_abr, vol_mai, vol_jun,
                vol_jul, vol_ago, vol_set, vol_out, vol_nov, vol_dez,
                latitude, longitude
            )
            SELECT
                INT_CD, INT_NU_CNARH, EMP_NM_EMPREENDIMENTO,
                OUT_NU_ATO, TIN_DS, INT_QT_VOLUMEANUAL,
                VOL_JAN, VOL_FEV, VOL_MAR, VOL_ABR, VOL_MAI, VOL_JUN,
                VOL_JUL, VOL_AGO, VOL_SET, VOL_OUT, VOL_NOV, VOL_DEZ,
                INT_NU_LATITUDE, INT_NU_LONGITUDE
            FROM temp_cnarh
            ORDER BY INT_CD
        """)
        n = cur.rowcount
        pg.commit()
        cur.execute(f"ANALYZE {SCHEMA}.{TABLE_ETAPA2}")
        pg.commit()
        log(f"   ✓ {n} registros inseridos na tabela final")

        log(sep)
        log(f"✓ ETAPA 2 CONCLUÍDA! {n} registros.")
        log(sep)
        return True, n

    except Exception as e:
        log(f"✗ ERRO ETAPA 2: {e}")
        log(traceback.format_exc())
        if pg:
            pg.rollback()
        return False, 0
    finally:
        for c in (ora_conn, pg):
            if c:
                try:
                    c.close()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Ponto de entrada principal do ETL — standalone: ETLWorker.run()
# Retorna dict com resumo da execução.
# ---------------------------------------------------------------------------
def _run_etl_completo(status_container, exec_etapa2, ora_user, ora_pass) -> dict:
    linhas_log: list[str] = []
    log_ph = status_container.empty()

    def log(msg: str) -> None:
        linhas_log.append(msg)
        log_ph.code("\n".join(linhas_log[-120:]), language=None)

    start = datetime.now()
    sep   = "=" * 56
    log(sep)
    log("PROCESSO ETL COMPLETO – SFI/ANA")
    log(f"Início: {start.strftime('%d/%m/%Y %H:%M:%S')}")
    log(sep)

    ok1, n1 = _executar_etapa1(log)
    ok2, n2 = False, 0
    if exec_etapa2:
        ok2, n2 = _executar_etapa2(ora_user, ora_pass, log)
    else:
        log("⚠ ETAPA 2 (Oracle) não solicitada nesta execução.")

    elapsed = datetime.now() - start
    log(sep)
    log("RESUMO FINAL")
    log(f"  Etapa 1 (ArcGIS  → PostGIS): {'✓ SUCESSO' if ok1 else '✗ FALHA'} — {n1} registros")
    log(f"  Etapa 2 (Oracle  → PostGIS): {'✓ SUCESSO' if ok2 else ('✗ FALHA' if exec_etapa2 else '— não executada')}")
    log(f"  Tempo total: {elapsed}")
    log(sep)

    return {
        "ok1": ok1, "n1": n1, "ok2": ok2, "n2": n2,
        "exec2": exec_etapa2, "elapsed": str(elapsed),
        "log": "\n".join(linhas_log),
    }


# ===========================================================================
# Interface — standalone: WidgetAtualizacaoBase
# ===========================================================================
st.markdown("<h1>ETL — Atualizar Base</h1>", unsafe_allow_html=True)
_pg_host, _pg_port, _pg_db = get_db_config()
st.caption(
    "Sincronização ArcGIS MapServer → "
    f"PostGIS `{_pg_host}:{_pg_port}/{_pg_db}` · Acesso exclusivo role edicao"
)

# Resultado pós-execução
resultado = st.session_state.get("etl.resultado")
if resultado:
    log_execucao = resultado.get("log")
    if log_execucao:
        st.markdown("**Log da execução**")
        st.code(log_execucao, language=None)

    if resultado["ok1"]:
        st.success(
            f"Etapa 1 (ArcGIS → PostGIS): concluída — **{resultado['n1']}** registros "
            f"em `{TABLE_ETAPA1}`"
        )
    else:
        st.error("Etapa 1 (ArcGIS → PostGIS): **FALHA** — verifique o log acima.")

    if resultado.get("exec2"):
        if resultado["ok2"]:
            st.success(
                f"Etapa 2 (Oracle → PostGIS): concluída — **{resultado['n2']}** registros "
                f"em `{TABLE_ETAPA2}`"
            )
        else:
            st.error("Etapa 2 (Oracle → PostGIS): **FALHA** — verifique o log acima.")
    else:
        st.info("Etapa 2 (Oracle) não foi executada nesta rodada.")

    st.caption(f"Tempo total: {resultado['elapsed']}")
    if st.button("Executar novamente"):
        del st.session_state["etl.resultado"]
        st.rerun()
    st.stop()

# ---------------------------------------------------------------------------
# Aviso e confirmação — standalone: WidgetAtualizacaoBase._confirmar_e_executar()
# ---------------------------------------------------------------------------
st.warning(
    "A atualização pode levar **60 minutos ou mais** — utiliza serviços geográficos "
    "e banco de dados da Agência. Não feche o navegador durante o processo."
)

st.markdown(f"**Etapa 1** — ArcGIS MapServer → `{TABLE_ETAPA1}` &nbsp; (sempre executada)")

# ── Etapa 2 (Oracle) — opcional; senha digitada a cada execução (LGPD) ───────
# standalone: WidgetAtualizacaoBase._dialogo_credencial_oracle — senha nunca
# armazenada, exigida a cada execução do ETL.
exec_etapa2 = st.checkbox(
    f"Executar Etapa 2 — Oracle DW (CNARH40) → `{TABLE_ETAPA2}`",
    value=False,
    key="etl.exec_etapa2",
)
if exec_etapa2:
    st.caption(
        "🔒 A senha do Oracle DW é solicitada a cada execução e **não é armazenada** "
        "pela aplicação (LGPD)."
    )
    c_ou, c_os = st.columns(2)
    with c_ou:
        st.text_input("Usuário Oracle", value=ORACLE_CONFIG["user"], key="etl.ora_user")
    with c_os:
        st.text_input(
            "Senha Oracle", type="password", key="etl.ora_pass",
            placeholder="Senha do usuário Oracle DW",
        )

if "etl.confirmado" not in st.session_state:
    st.session_state["etl.confirmado"] = False

if not st.session_state["etl.confirmado"]:
    if st.button("Iniciar ETL", type="primary"):
        st.session_state["etl.confirmado"] = True
        st.rerun()

if st.session_state.get("etl.confirmado"):
    _alvo = f"`{TABLE_ETAPA1}`" + (f" e `{TABLE_ETAPA2}`" if exec_etapa2 else "")
    st.error(
        f"Confirma o início da atualização? O processo irá **apagar e reconstruir** {_alvo}."
    )

    # O botão continua em coluna estreita, mas a execução/log é disparada fora
    # dela. Assim, o st.status usa a largura total da página.
    _executar_agora = False
    col_sim, col_nao, _ = st.columns([1, 1, 4])

    with col_sim:
        if st.button("Sim, executar", type="primary", use_container_width=True):
            _executar_agora = True

    with col_nao:
        if st.button("Cancelar", use_container_width=True):
            st.session_state["etl.confirmado"] = False
            st.rerun()

    if _executar_agora:
        _ora_pass = (st.session_state.get("etl.ora_pass") or "").strip()
        if exec_etapa2 and not _ora_pass:
            st.warning("Informe a senha do Oracle para executar a Etapa 2.")
        else:
            st.session_state["etl.confirmado"] = False
            _ora_user = st.session_state.get("etl.ora_user") or ORACLE_CONFIG["user"]

            try:
                registrar_auditoria_obrigatoria(
                    "EXECUCAO_ETL",
                    objeto="Atualizar base",
                    detalhe=f"inicio; etapa2={exec_etapa2}",
                )
            except Exception as exc:
                st.error(f"Não foi possível registrar a auditoria inicial do ETL: {exc}")
                st.stop()

            st.markdown("### Acompanhamento da execução")
            with st.status("Executando ETL…", expanded=True) as etl_status:
                resultado = _run_etl_completo(
                    etl_status,
                    exec_etapa2, _ora_user, _ora_pass,
                )
                registrar_auditoria(
                    "EXECUCAO_ETL_RESULTADO",
                    objeto="Atualizar base",
                    detalhe=(
                        f"ok1={resultado.get('ok1')}; "
                        f"ok2={resultado.get('ok2')}; "
                        f"etapa2={exec_etapa2}"
                    ),
                )
                etl_status.update(
                    label="ETL concluído!" if resultado["ok1"] else "ETL finalizado com erros.",
                    state="complete" if resultado["ok1"] else "error",
                    expanded=False,
                )
            # LGPD: descartar a senha Oracle da memória de sessão após o uso.
            st.session_state.pop("etl.ora_pass", None)
            st.session_state["etl.resultado"] = resultado
            st.rerun()
