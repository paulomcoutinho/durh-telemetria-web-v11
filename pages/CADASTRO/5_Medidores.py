# standalone: tela_cadastro_medidores.py + dialogo_unidade_vazao.py
#             + dialogo_unidade_potencia.py + dialogo_reativacao.py
import json

import streamlit as st
import streamlit.components.v1 as components
import pandas as pd

from components.auth import require_auth, require_write, check_db_alive
from components.theme import apply_theme
from components.db import run_query, get_conn
from components.auditoria import registrar_auditoria

apply_theme()
require_auth()
require_write()
check_db_alive()

# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------
_SQL_OPS = """
    SELECT DISTINCT nome, email
    FROM tb_operador_telemetria
    ORDER BY nome ASC
"""
_SQL_OP_ID = """
    SELECT id FROM tb_operador_telemetria
    WHERE nome = %s AND email = %s
"""
_SQL_CNARH = """
    SELECT
        nome_usuario, numero_cadastro, numero_resolucao,
        dr_vencimento_outorga, finalidade_outorga,
        SUM(vazao_media_m3_h), SUM(vazao_maxima_m3_h)
    FROM tb_mapserver_obrigatoriedade
    WHERE numero_cadastro = %s
    GROUP BY nome_usuario, numero_cadastro, numero_resolucao,
             dr_vencimento_outorga, finalidade_outorga
    ORDER BY numero_resolucao
"""
_SQL_INTERF = """
    SELECT DISTINCT codigo_interferencia
    FROM tb_mapserver_obrigatoriedade
    WHERE numero_resolucao = ANY(%s)
      AND numero_cadastro  = %s
    ORDER BY codigo_interferencia
"""
_SQL_TIPOS = "SELECT id, descricao FROM tb_tipo_medidor  ORDER BY descricao"
_SQL_MODOS = "SELECT id, descricao FROM tb_modo_transmissao ORDER BY id"
_SQL_COORD = """
    SELECT latitude, longitude
    FROM tb_mapserver_obrigatoriedade
    WHERE codigo_interferencia = %s
    LIMIT 1
"""
_SQL_SIGLA = """
    SELECT sgautomonit
    FROM ft_unidade_automonitoramento
    WHERE ST_Intersects(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326))
    LIMIT 1
"""
_SQL_NUM_BASE = """
    SELECT COALESCE(
        MAX(CAST(SUBSTRING(rotulo FROM '_([0-9]{3})') AS INTEGER)),
        0
    )
    FROM tb_intervencao
    WHERE rotulo LIKE %s
"""
_SQL_INS_INTERV = """
    INSERT INTO tb_intervencao (
        modo_transmissao_id, vazao_nominal, potencia, rotulo, tipo_medidor_id,
        operador_telemetria, material_tubulacao_id, espessura_tubulacao,
        diametro_tubulacao, latitude, longitude
    ) VALUES (%s, %s, %s, %s, %s, %s, 5, 0, 0, %s, %s)
    RETURNING id
"""
_SQL_SEL_INTERF_TB = "SELECT id FROM tb_interferencia WHERE codigo_interferencia = %s"
_SQL_INS_INTERF_TB = """
    INSERT INTO tb_interferencia (nome_usuario, numero_cadastro, codigo_uc, codigo_interferencia)
    VALUES (%s, %s, %s, %s) RETURNING id
"""
_SQL_UPD_INTERF_TB = """
    UPDATE tb_interferencia
    SET nome_usuario = %s, numero_cadastro = %s, codigo_uc = %s
    WHERE codigo_interferencia = %s
    RETURNING id
"""
_SQL_INS_II = """
    INSERT INTO tb_intervencao_interferencia (intervencao_id, interferencia_id)
    VALUES (%s, %s)
"""
_SQL_INS_UC = """
    INSERT INTO tb_codigo_uc_intervencao (intervencao_id, codigo_uc)
    VALUES (%s, %s)
"""
_SQL_UCS_INTERF = """
    SELECT DISTINCT ci.codigo_uc
    FROM tb_codigo_uc_intervencao ci
    JOIN tb_intervencao_interferencia ii ON ii.intervencao_id = ci.intervencao_id
    JOIN tb_interferencia inf ON inf.id = ii.interferencia_id
    WHERE inf.codigo_interferencia = %s
"""

# Carrega os medidores recém-cadastrados no formato esperado pelo Monitoramento
# (mesma ordem de colunas de SQL_BUSCA: id, rotulo, vazao, usuario, operador,
# cnarh, cod_interf) para abri-los na aba Mapa de lá.
_SQL_MED_PARA_MAPA = """
    SELECT id,
           rotulo_medidor,
           vazao_nominal,
           COALESCE(nome_usuario,  'Não informado') AS usuario,
           COALESCE(nome_operador, 'Não informado') AS operador,
           nu_cnarh,
           nu_interferencia_cnarh
    FROM view_ft_intervencao
    WHERE id = ANY(%s)
    ORDER BY rotulo_medidor
"""

_SQL_MED_EXISTENTES = """
    SELECT DISTINCT
           v.id,
           COALESCE(v.rotulo_medidor, '')              AS rotulo_medidor,
           COALESCE(v.nu_interferencia_cnarh::text, '') AS nu_interferencia_cnarh,
           COALESCE(v.nu_cnarh::text, '')              AS nu_cnarh,
           COALESCE(v.nome_usuario,  'Não informado') AS nome_usuario,
           COALESCE(v.nome_operador, 'Não informado') AS nome_operador,
           COALESCE(v.codigo_uc, '')                   AS codigo_uc,
           COALESCE(v.vazao_nominal::text, '')         AS vazao_nominal,
           COALESCE(v.potencia::text, '')              AS potencia,
           COALESCE(v.tipo_medidor, '')                AS tipo_medidor,
           COALESCE(v.modo_transmissao, '')            AS modo_transmissao
    FROM view_ft_intervencao v
    WHERE (
        TRIM(v.nu_interferencia_cnarh::text) = ANY(%s)
        OR string_to_array(
            regexp_replace(TRIM(v.nu_interferencia_cnarh::text), '\\s+', '', 'g'),
            ','
        ) && %s::text[]
    )
      AND v.rotulo_medidor !~~ '%%999%%'
      AND v.rotulo_medidor !~~ '%%VERDE GRANDE%%'
      AND v.rotulo_medidor !~~ '%%#'
    ORDER BY nu_interferencia_cnarh, rotulo_medidor
"""

_SQL_MED_RELATORIO_EMAIL = """
    SELECT id,
           rotulo_medidor,
           codigo_uc,
           vazao_nominal,
           potencia,
           tipo_medidor,
           modo_transmissao,
           nome_usuario,
           nome_operador,
           nu_cnarh,
           nu_interferencia_cnarh
    FROM view_ft_intervencao
    WHERE id = ANY(%s)
    ORDER BY rotulo_medidor
"""

# ---------------------------------------------------------------------------
# Cached lookups
# ---------------------------------------------------------------------------
@st.cache_data(ttl=600, show_spinner=False)
def _lista_ops():
    return run_query(_SQL_OPS)


@st.cache_data(ttl=600, show_spinner=False)
def _tipos_med():
    return run_query(_SQL_TIPOS)


@st.cache_data(ttl=600, show_spinner=False)
def _modos_tx():
    return run_query(_SQL_MODOS)


# ---------------------------------------------------------------------------
# Helpers — conversão de unidades (standalone: dialogo_unidade_vazao/potencia)
# ---------------------------------------------------------------------------
def _conv_vazao(valor_str: str, unidade: str) -> float | None:
    """Converte para m³/s. Pré-selecionar m³/h se valor > 10 fica na UI."""
    try:
        v = float(valor_str.replace(",", "."))
        if unidade == "m³/h":
            return v / 3600
        if unidade == "L/s":
            return v / 1000
        return v  # já m³/s
    except ValueError:
        return None


def _fmt_vazao(v: float) -> str:
    return f"{v:.2f}" if v >= 0.1 else f"{v:.3f}"


def _conv_potencia(valor_str: str, unidade: str) -> int | None:
    """Converte para kW inteiro. Pré-selecionar cv se valor < 500 fica na UI."""
    try:
        v = float(valor_str.replace(",", "."))
        if unidade == "cv":
            return int(round(v * 0.7355))
        return int(round(v))  # já kW
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Helpers — banco
# ---------------------------------------------------------------------------
def _obter_sigla(lon: float, lat: float) -> str:
    try:
        row = run_query(_SQL_SIGLA, (lon, lat), fetchall=False)
        return row[0] if row and row[0] else "DUG"
    except Exception:
        return "DUG"


def _obter_num_base(sigla: str) -> int:
    try:
        row = run_query(_SQL_NUM_BASE, (f"{sigla}_%",), fetchall=False)
        return (row[0] or 0) + 1
    except Exception:
        return 1


def _buscar_medidores_existentes(codigos_interferencia: list) -> list[dict]:
    codigos = [str(c).strip() for c in codigos_interferencia if str(c).strip()]
    if not codigos:
        return []
    rows = run_query(_SQL_MED_EXISTENTES, (codigos, codigos))
    return [
        {
            "id": r[0],
            "rotulo": r[1],
            "interferencia": r[2],
            "cnarh": r[3],
            "usuario": r[4],
            "operador": r[5],
            "codigo_uc": r[6],
            "vazao": r[7],
            "potencia": r[8],
            "tipo_medidor": r[9],
            "modo_transmissao": r[10],
        }
        for r in rows
    ]


def _codigo_interferencia_agregado(codigos_interferencia: list) -> str:
    return ", ".join(str(c).strip() for c in codigos_interferencia if str(c).strip())


def _limpar_fluxo_medidor_existente() -> None:
    for key in [
        "med5.fluxo_existente",
        "med5.medidores_existentes",
    ]:
        st.session_state.pop(key, None)


def _sequencia_multipla_em_andamento() -> bool:
    return bool(st.session_state.get("med5.seq_em_andamento"))


def _resetar_sequencia_multipla() -> None:
    for key in [
        "med5.seq_em_andamento",
        "med5.seq_resultado",
        "med5.seq_sigla_base",
        "med5.seq_num_base",
        "med5.seq_id_interf",
        "med5.medidor_atual",
        "med5.proximo_medidor_msg",
        "med5.existentes_verificados",
    ]:
        st.session_state.pop(key, None)


def _limpar_campos_medidor_atual() -> None:
    for key in [
        "med5.codigo_uc",
        "med5.vazao_str",
        "med5.pot_str",
        "med5.unid_vz",
        "med5.unid_pt",
        "med5.vazao_m3s",
        "med5.potencia_kw",
        "med5.tipo_desc",
        "med5.tipo_med_id",
        "med5.modo_desc",
        "med5.modo_tx_id",
        "vz_val",
        "pt_val",
        "vz_unid",
        "pt_unid",
    ]:
        st.session_state.pop(key, None)


def _preparar_cadastrados_para_atualizacao(existentes: list[dict]) -> None:
    st.session_state["cad.med_resultados"] = [
        (
            m["id"],
            m["rotulo"],
            m["usuario"],
            m["operador"],
            m["interferencia"],
        )
        for m in existentes
    ]
    rotulos = ", ".join(m["rotulo"] for m in existentes if m["rotulo"])
    st.session_state["cad.med_canonico"] = rotulos or "medidor existente"
    st.session_state["cad.med_criterio_busca"] = "Rótulo"
    st.session_state["cad.med_criterio_prev"] = "Rótulo"
    st.session_state["cad.med_sel_id"] = None
    st.session_state["cad.med_row"] = None
    st.session_state["cad.med_des_confirm"] = False
    st.session_state["cad.med_reat_confirm"] = False
    st.session_state["med_criterio"] = "Rótulo"
    st.session_state["med_termo"] = existentes[0]["rotulo"] if existentes else ""
    st.session_state["med_multisel"] = []


# ---------------------------------------------------------------------------
# Mapa Leaflet — visualização de coordenadas
# ---------------------------------------------------------------------------
def _mapa_html(lat: float, lon: float) -> str:
    return (
        "<!DOCTYPE html><html><head>"
        "<meta charset='utf-8'>"
        "<link rel='stylesheet' href='https://unpkg.com/leaflet@1.9.4/dist/leaflet.css'/>"
        "<script src='https://unpkg.com/leaflet@1.9.4/dist/leaflet.js'></script>"
        "<style>html,body,#map{margin:0;height:100%;width:100%;}</style>"
        "</head><body><div id='map'></div><script>"
        f"var map=L.map('map').setView([{lat},{lon}],13);"
        "L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',"
        "{attribution:'&copy; OpenStreetMap',maxZoom:19}).addTo(map);"
        f"L.marker([{lat},{lon}]).addTo(map)"
        f".bindPopup('Lat: {lat:.6f}<br>Lon: {lon:.6f}').openPopup();"
        "</script></body></html>"
    )


# ---------------------------------------------------------------------------
# Execução do cadastro
# standalone: cadastrar_medidor() + cadastrar_intervencao() +
#             upsert_interferencia() + cadastrar_intervencao_interferencia()
#             + cadastrar_codigo_uc_intervencao()
# ---------------------------------------------------------------------------
def _upsert_interferencia_agregada(cur, codigo_interf_agregado: str,
                                   nome_usuario: str, cnarh: str,
                                   codigo_uc: str | None):
    cur.execute(_SQL_SEL_INTERF_TB, (codigo_interf_agregado,))
    row = cur.fetchone()

    if row:
        id_interf = row[0]
        cur.execute(_SQL_UCS_INTERF, (codigo_interf_agregado,))
        ucs = [r[0] for r in cur.fetchall() if r[0]]
        if codigo_uc and codigo_uc not in ucs:
            ucs.append(codigo_uc)
        uc_concat = ", ".join(sorted(set(ucs))) if ucs else None
        cur.execute(
            _SQL_UPD_INTERF_TB,
            (nome_usuario, cnarh, uc_concat, codigo_interf_agregado),
        )
        row2 = cur.fetchone()
        return row2[0] if row2 else id_interf

    cur.execute(
        _SQL_INS_INTERF_TB,
        (nome_usuario, cnarh, codigo_uc, codigo_interf_agregado),
    )
    return cur.fetchone()[0]


def _executar_cadastro() -> list[dict]:
    ss = st.session_state
    id_op       = ss["med5.id_op"]
    modo_tx_id  = ss["med5.modo_tx_id"]
    tipo_med_id = ss["med5.tipo_med_id"]
    vazao       = ss["med5.vazao_m3s"]
    potencia    = ss["med5.potencia_kw"]
    lat         = ss["med5.lat"]
    lon         = ss["med5.lon"]
    codigo_uc   = ss.get("med5.codigo_uc")
    is_mult     = ss["med5.modo_multiplo"]
    qtd_med     = ss["med5.qtd_med"]
    interf_sel  = ss["med5.interf_sel"]
    outorgas    = ss.get("med5.outorgas", [])
    cnarh       = ss["med5.cnarh"]

    nome_usuario = outorgas[0]["nome_usuario"] if outorgas else "Não informado"

    codigo_interf_agregado = _codigo_interferencia_agregado(interf_sel)

    if is_mult:
        medidor_atual = int(ss.get("med5.medidor_atual", 1))
        if "med5.seq_sigla_base" not in ss:
            ss["med5.seq_sigla_base"] = _obter_sigla(lon, lat)
        if "med5.seq_num_base" not in ss:
            ss["med5.seq_num_base"] = _obter_num_base(ss["med5.seq_sigla_base"])
        sigla = ss["med5.seq_sigla_base"]
        num_base = ss["med5.seq_num_base"]
        rotulo = f"{sigla}_{num_base:03d}_{medidor_atual}"
    else:
        sigla = _obter_sigla(lon, lat)
        num_base = _obter_num_base(sigla)
        rotulo = f"{sigla}_{num_base:03d}"
    n = 1
    resultado = []

    with get_conn(write=True) as conn:
        with conn.cursor() as cur:
            cur.execute(_SQL_SEL_INTERF_TB, (codigo_interf_agregado,))
            row = cur.fetchone()

            if row:
                id_interf = row[0]
                cur.execute(_SQL_UCS_INTERF, (codigo_interf_agregado,))
                ucs = [r[0] for r in cur.fetchall() if r[0]]
                if codigo_uc and codigo_uc not in ucs:
                    ucs.append(codigo_uc)
                uc_concat = ", ".join(sorted(set(ucs))) if ucs else None
                cur.execute(
                    _SQL_UPD_INTERF_TB,
                    (nome_usuario, cnarh, uc_concat, codigo_interf_agregado),
                )
                row2 = cur.fetchone()
                if row2:
                    id_interf = row2[0]
            else:
                cur.execute(
                    _SQL_INS_INTERF_TB,
                    (nome_usuario, cnarh, codigo_uc, codigo_interf_agregado),
                )
                id_interf = cur.fetchone()[0]

            for i in range(n):
                rotulo = (
                    f"{sigla}_{num_base:03d}_{medidor_atual}"
                    if is_mult
                    else f"{sigla}_{num_base:03d}"
                )

                cur.execute(_SQL_INS_INTERV, (
                    modo_tx_id, vazao, potencia, rotulo, tipo_med_id,
                    id_op, lat, lon,
                ))
                id_interv = cur.fetchone()[0]

                if codigo_uc:
                    cur.execute(_SQL_INS_UC, (id_interv, codigo_uc))

                cur.execute(_SQL_INS_II, (id_interv, id_interf))

                for cod in ():
                    # tb_interferencia.codigo_interferencia é varchar; os códigos
                    # vêm como int de tb_mapserver_obrigatoriedade → converter.
                    cod = str(cod)
                    cur.execute(_SQL_SEL_INTERF_TB, (cod,))
                    row = cur.fetchone()

                    if row:
                        id_interf = row[0]
                        cur.execute(_SQL_UCS_INTERF, (cod,))
                        ucs = [r[0] for r in cur.fetchall() if r[0]]
                        if codigo_uc and codigo_uc not in ucs:
                            ucs.append(codigo_uc)
                        uc_concat = ", ".join(sorted(set(ucs))) if ucs else None
                        cur.execute(_SQL_UPD_INTERF_TB, (nome_usuario, cnarh, uc_concat, cod))
                        row2 = cur.fetchone()
                        if row2:
                            id_interf = row2[0]
                    else:
                        cur.execute(_SQL_INS_INTERF_TB, (nome_usuario, cnarh, codigo_uc, cod))
                        id_interf = cur.fetchone()[0]

                    cur.execute(_SQL_INS_II, (id_interv, id_interf))

                resultado.append({"id_intervencao": id_interv, "rotulo": rotulo})

    return resultado


def _concluir_cadastro(resultado: list[dict]) -> None:
    registrar_auditoria(
        "CADASTRO_MEDIDOR",
        objeto=", ".join(r["rotulo"] for r in resultado),
        detalhe=f"{len(resultado)} medidor(es)",
    )
    _limpar_fluxo_medidor_existente()
    _resetar_sequencia_multipla()
    st.session_state["med5.resultado"] = resultado
    st.session_state["med5.step"] = 1


def _avancar_ou_concluir_cadastro(resultado_parcial: list[dict]) -> None:
    ss = st.session_state
    if not ss.get("med5.modo_multiplo"):
        _concluir_cadastro(resultado_parcial)
        return

    acumulado = ss.setdefault("med5.seq_resultado", [])
    acumulado.extend(resultado_parcial)

    atual = int(ss.get("med5.medidor_atual", 1))
    total = int(ss.get("med5.qtd_med", 1))
    if atual >= total:
        _concluir_cadastro(acumulado.copy())
        return

    proximo = atual + 1
    ss["med5.medidor_atual"] = proximo
    ss["med5.seq_em_andamento"] = True
    ss["med5.proximo_medidor_msg"] = (
        f"Preencha os dados para o Medidor {proximo} de {total}."
    )
    _limpar_fluxo_medidor_existente()
    _limpar_campos_medidor_atual()
    ss["med5.step"] = 4


def _texto_ou_nao_informado(valor) -> str:
    if valor is None or str(valor).strip() == "":
        return "Não informado"
    return str(valor)


def _fmt_numero_relatorio(valor, casas: int = 3) -> str:
    if valor is None or str(valor).strip() == "":
        return "Não informado"
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return str(valor)
    if casas == 0:
        return str(int(round(numero)))
    texto = f"{numero:.{casas}f}".rstrip("0").rstrip(".")
    return texto.replace(".", ",")


def _montar_relatorio_email(resultado: list[dict]) -> dict:
    ids = [r["id_intervencao"] for r in resultado]
    rows = run_query(_SQL_MED_RELATORIO_EMAIL, (ids,)) if ids else []
    por_id = {r[0]: r for r in rows}

    outorgas = ", ".join(str(o) for o in st.session_state.get("med5.outorgas_sel", []))
    interferencias = ", ".join(str(i) for i in st.session_state.get("med5.interf_sel", []))
    usuario = None
    cnarh = st.session_state.get("med5.cnarh")
    if rows:
        usuario = rows[0][7]
        cnarh = rows[0][9] or cnarh
    if not usuario:
        outorgas_info = st.session_state.get("med5.outorgas", [])
        usuario = outorgas_info[0]["nome_usuario"] if outorgas_info else None

    operador = st.session_state.get("med5.op_nome") or "Não informado"
    email = st.session_state.get("med5.op_email")
    if email:
        operador = f"{operador} ({email})"

    medidores = []
    for idx, item in enumerate(resultado, start=1):
        row = por_id.get(item["id_intervencao"])
        medidores.append({
            "numero": idx,
            "rotulo": row[1] if row and row[1] else item["rotulo"],
            "codigo_uc": row[2] if row and row[2] else "Não informado",
            "vazao": _fmt_numero_relatorio(row[3] if row else None, 3),
            "potencia": _fmt_numero_relatorio(row[4] if row else None, 0),
            "equipamento": row[5] if row and row[5] else "Não informado",
            "transmissao": row[6] if row and row[6] else "Não informado",
        })

    return {
        "dados_base": {
            "nome_usuario": _texto_ou_nao_informado(usuario),
            "operador": operador,
            "cnarh": _texto_ou_nao_informado(cnarh),
            "outorga": outorgas or "Não informado",
            "codigo_interferencia": interferencias or "Não informado",
        },
        "medidores": medidores,
    }


def _texto_relatorio_email(relatorio: dict) -> str:
    dados = relatorio["dados_base"]
    linhas = [
        "Senhor(a),",
        "Informamos que o seu cadastro de medidores de uso da água foi realizado no sistema Telemetria da ANA, conforme dados abaixo:",
        "",
        f"Usuário: {dados['nome_usuario']}",
        f"Operador: {dados['operador']}",
        f"CNARH: {dados['cnarh']}",
        f"Outorga(s): {dados['outorga']}",
        f"Interferência(s): {dados['codigo_interferencia']}",
        "",
        "Rótulo para uso na API dos medidores:",
    ]

    for medidor in relatorio["medidores"]:
        linhas.extend([
            f"Medidor {medidor.get('numero', '-')}: {medidor.get('rotulo', '-')}",
            f"Código UC: {medidor.get('codigo_uc', 'Não informado')}",
            f"Vazão: {medidor.get('vazao', '-')} m³/s",
            f"Potência: {medidor.get('potencia', '-')} kW",
            f"Equipamento: {medidor.get('equipamento', '-')}",
            f"Transmissão: {medidor.get('transmissao', '-')}",
            "",
        ])

    linhas.append("Atenciosamente,")
    return "\n".join(linhas)


def _render_botao_copiar_email(texto: str, key: str) -> None:
    texto_js = json.dumps(texto)
    components.html(
        f"""
        <style>
        html, body {{
            margin: 0;
            padding: 0;
            overflow: hidden;
        }}
        #btn_{key} {{
            width: 100%;
            min-height: 38px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 0.25rem 0.75rem;
            border: 0;
            border-radius: 4px;
            background: #165ABF;
            color: #FFFFFF;
            font-family: Rawline, "Open Sans", "Segoe UI", sans-serif;
            font-size: 1rem;
            font-weight: 600;
            line-height: 1.6;
            cursor: pointer;
            transition: background 0.15s ease;
        }}
        #btn_{key}:hover {{
            background: #0C3F8A;
        }}
        </style>
        <button id="btn_{key}">
            Copiar para e-mail
        </button>
        <div id="msg_{key}" style="font-family:Rawline, Open Sans, Segoe UI, sans-serif;
             color:#168821;font-size:12px;margin-top:6px;min-height:16px;"></div>
        <script>
        const textoRelatorio = {texto_js};
        const btn = document.getElementById("btn_{key}");
        const msg = document.getElementById("msg_{key}");
        async function copiarTexto() {{
          try {{
            await navigator.clipboard.writeText(textoRelatorio);
            msg.textContent = "Texto copiado para a área de transferência.";
          }} catch (err) {{
            const area = document.createElement("textarea");
            area.value = textoRelatorio;
            document.body.appendChild(area);
            area.focus();
            area.select();
            document.execCommand("copy");
            area.remove();
            msg.textContent = "Texto copiado para a área de transferência.";
          }}
        }}
        btn.addEventListener("click", copiarTexto);
        </script>
        """,
        height=62,
    )


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------
def _reset():
    for k in list(st.session_state.keys()):
        if k.startswith("med5."):
            del st.session_state[k]
    st.rerun()


def _abrir_no_mapa(resultado: list[dict]) -> None:
    """Carrega os medidores recém-cadastrados no estado do Monitoramento e
    navega para lá (aba Mapa) — paridade com o standalone, que abre o
    MapaLeaflet após o cadastro. Reusa o mesmo mapa do Monitoramento."""
    ids = [r["id_intervencao"] for r in resultado]
    try:
        rows = run_query(_SQL_MED_PARA_MAPA, (ids,))
    except Exception as exc:
        st.error(f"Erro ao carregar medidores no mapa: {exc}")
        return
    if not rows:
        st.warning("Não foi possível localizar os medidores para exibição no mapa.")
        return

    st.session_state["monit.resultados"] = rows
    st.session_state["monit.ids"]        = [r[0] for r in rows]
    st.session_state["monit.dados"]      = [
        {"id": r[0], "rotulo": r[1], "vazao": r[2], "usuario": r[3],
         "operador": r[4], "cnarh": r[5], "cod_interf": r[6]}
        for r in rows
    ]
    # Formato de SQL_BUSCA usado no multiselect: "rotulo | cnarh | usuario"
    st.session_state["monit._sel_opts"]  = [f"{r[1]} | {r[5]} | {r[3]}" for r in rows]
    st.session_state["monit._sel_ver"]   = st.session_state.get("monit._sel_ver", 0) + 1
    st.session_state["monit._from_cadastro"] = True
    st.session_state["monit.aba_det"] = "Mapa"
    st.session_state["monit.aba_det_prev"] = "Mapa"
    st.session_state["monit.data_sel"] = None
    st.session_state["monit.data_src"] = None
    st.session_state["monit.export_visible"] = False
    st.session_state["monit.export_diario_mes"] = None
    st.session_state["monit.export_diario_ano"] = None
    st.session_state["monit.modo_edicao"] = False
    st.session_state["monit._det_refresh_ver"] = (
        st.session_state.get("monit._det_refresh_ver", 0) + 1
    )

    # Limpa o estado do cadastro para o próximo uso
    for k in list(st.session_state.keys()):
        if k.startswith("med5."):
            del st.session_state[k]
    st.switch_page("pages/PRINCIPAL/2_Monitoramento.py")


# ---------------------------------------------------------------------------
# Cabeçalho
# ---------------------------------------------------------------------------
st.markdown("<h1>Cadastro de Medidores</h1>", unsafe_allow_html=True)
st.caption("Formulário multi-etapa · Acesso exclusivo à role edicao")

# Inicialização
if "med5.step" not in st.session_state:
    st.session_state["med5.step"] = 1

step = st.session_state["med5.step"]

# Resultado pós-cadastro
if st.session_state.get("med5.resultado"):
    resultado = st.session_state["med5.resultado"]
    st.success(f"{len(resultado)} medidor(es) cadastrado(s) com sucesso.")
    for r in resultado:
        st.markdown(f"- **Rótulo:** `{r['rotulo']}` — intervenção ID `{r['id_intervencao']}`")

    try:
        relatorio_email = _montar_relatorio_email(resultado)
        texto_email = _texto_relatorio_email(relatorio_email)
        ids_sig = "_".join(str(r["id_intervencao"]) for r in resultado)
        st.markdown("### Relatório para e-mail")
        st.text_area(
            "Texto do relatório",
            value=texto_email,
            height=280,
            key=f"med5.email_texto_{ids_sig}",
        )
        st.caption(
            "O texto acima contém dados pessoais. Envie somente para destinatários autorizados."
        )
    except Exception as exc:
        texto_email = ""
        ids_sig = "sem_relatorio"
        st.warning(f"Não foi possível montar o relatório para e-mail: {exc}")

    col_copy, col_mapa, col_novo, _ = st.columns([1.3, 1.2, 1, 2.6])
    with col_copy:
        if texto_email:
            _render_botao_copiar_email(texto_email, f"med5_email_{ids_sig}")
    with col_mapa:
        if st.button("Ver no mapa", type="primary", icon=":material/map:",
                     use_container_width=True):
            _abrir_no_mapa(resultado)
    with col_novo:
        if st.button("Novo cadastro", use_container_width=True):
            _reset()
    st.stop()

# Indicador de etapas
STEP_LABELS = {
    1: "Operador",
    2: "CNARH / Outorgas",
    3: "Interferências",
    4: "Dados",
    5: "Coordenadas",
    6: "Confirmar",
}
_etapas_fmt = " → ".join(
    f"**{lbl}**" if i + 1 == step else lbl
    for i, lbl in enumerate(STEP_LABELS.values())
)
st.caption(f"Etapa {step}/6: {_etapas_fmt}")
st.divider()


# ===========================================================================
# Step 1 — Operador
# ===========================================================================
if step == 1:
    st.markdown("### Operador responsável")

    operadores = _lista_ops()
    if not operadores:
        st.error("Nenhum operador cadastrado. Cadastre um operador primeiro.")
        st.stop()

    opcoes    = [f"{nome} — {email}" for nome, email in operadores]
    label_ant = st.session_state.get("med5.op_label", opcoes[0])
    idx       = opcoes.index(label_ant) if label_ant in opcoes else 0

    sel = st.selectbox("Operador", opcoes, index=idx)

    if st.button("Avançar →", type="primary"):
        nome, email = sel.split(" — ", 1)
        id_row = run_query(_SQL_OP_ID, (nome, email), fetchall=False)
        if not id_row:
            st.error("Operador não localizado. Recarregue a página.")
            st.stop()
        st.session_state["med5.op_label"] = sel
        st.session_state["med5.op_nome"]  = nome
        st.session_state["med5.op_email"] = email
        st.session_state["med5.id_op"]    = id_row[0]
        st.session_state["med5.step"]     = 2
        st.rerun()


# ===========================================================================
# Step 2 — CNARH / Outorgas
# ===========================================================================
elif step == 2:
    op_nome = st.session_state.get("med5.op_nome", "")
    st.markdown(f"### CNARH / Outorgas &nbsp;·&nbsp; <small>operador: **{op_nome}**</small>",
                unsafe_allow_html=True)

    cnarh_val = st.text_input(
        "Número CNARH",
        value=st.session_state.get("med5.cnarh", ""),
        placeholder="Ex.: 00003.000123/2020-00",
    )

    if st.button("Buscar outorgas"):
        if not cnarh_val.strip():
            st.warning("Informe o CNARH.")
        else:
            with st.spinner("Buscando…"):
                rows = run_query(_SQL_CNARH, (cnarh_val.strip(),))
            if not rows:
                st.warning("Nenhuma outorga encontrada para este CNARH.")
            else:
                outorgas = [
                    {
                        "resolucao":    r[2],
                        "nome_usuario": r[0],
                        "cnarh":        r[1],
                        "vencimento":   str(r[3]) if r[3] else "—",
                        "finalidade":   r[4] or "—",
                        "vazao_media":  f"{r[5]:.2f}" if r[5] else "0.00",
                        "vazao_max":    f"{r[6]:.2f}" if r[6] else "0.00",
                    }
                    for r in rows
                ]
                st.session_state["med5.cnarh"]       = cnarh_val.strip()
                st.session_state["med5.outorgas"]    = outorgas
                st.session_state["med5.outorgas_sel"] = []
                st.rerun()

    outorgas = st.session_state.get("med5.outorgas", [])

    if outorgas:
        st.markdown(f"**{len(outorgas)} outorga(s) encontrada(s)** — selecione as que serão vinculadas:")

        df_out = pd.DataFrame([
            {
                "Outorga":            o["resolucao"],
                "Vencimento":         o["vencimento"],
                "Finalidade":         o["finalidade"],
                "Vazão média (m³/h)": o["vazao_media"],
                "Vazão máx (m³/h)":   o["vazao_max"],
            }
            for o in outorgas
        ])
        st.dataframe(df_out, use_container_width=True, hide_index=True)

        opcoes_res = [o["resolucao"] for o in outorgas]
        sel_ant    = st.session_state.get("med5.outorgas_sel", [])
        sel_out    = st.multiselect("Selecionar outorga(s)", opcoes_res, default=sel_ant, placeholder="Clique para selecionar...",)
        st.session_state["med5.outorgas_sel"] = sel_out

        col_vol, col_av, _ = st.columns([1, 1, 4])
        with col_vol:
            if st.button("← Voltar", key="vol2"):
                st.session_state["med5.step"] = 1
                st.rerun()
        with col_av:
            if st.button("Avançar →", type="primary", disabled=not sel_out):
                with st.spinner("Buscando interferências…"):
                    rows_i = run_query(_SQL_INTERF, (sel_out, cnarh_val.strip()))
                codes = [r[0] for r in rows_i]
                if not codes:
                    st.error("Nenhuma interferência encontrada para as outorgas selecionadas.")
                else:
                    st.session_state["med5.interferencias"] = codes
                    st.session_state["med5.interf_sel"]     = []
                    st.session_state["med5.step"]           = 3
                    st.rerun()
    else:
        if st.button("← Voltar", key="vol2b"):
            st.session_state["med5.step"] = 1
            st.rerun()


# ===========================================================================
# Step 3 — Interferências
# ===========================================================================
elif step == 3:
    st.markdown("### Interferências")

    interf_all = st.session_state.get("med5.interferencias", [])
    sel_ant    = st.session_state.get("med5.interf_sel", [])

    if not interf_all:
        st.warning("Nenhuma interferência carregada. Volte e recarregue.")
    else:
        sel_interf = st.multiselect(
            f"Interferências disponíveis ({len(interf_all)} encontradas)",
            interf_all,
            default=sel_ant,
        )
        st.session_state["med5.interf_sel"] = sel_interf

        if len(sel_interf) > 1:
            st.warning(
                "Múltiplas interferências selecionadas: apenas a **primeira** será usada "
                "para geolocalização e geração do rótulo."
            )

    col_vol, col_av, _ = st.columns([1, 1, 4])
    with col_vol:
        if st.button("← Voltar", key="vol3"):
            st.session_state["med5.step"] = 2
            st.rerun()
    with col_av:
        disabled = not st.session_state.get("med5.interf_sel")
        if st.button("Avançar →", type="primary", disabled=disabled):
            st.session_state["med5.step"] = 4
            st.rerun()


# ===========================================================================
# Step 4 — Dados do medidor
# ===========================================================================
elif step == 4:
    st.markdown("### Dados do medidor")
    seq_em_andamento = _sequencia_multipla_em_andamento()
    msg_proximo = st.session_state.pop("med5.proximo_medidor_msg", None)
    if msg_proximo:
        st.info(msg_proximo)
    if seq_em_andamento:
        atual = st.session_state.get("med5.medidor_atual", 1)
        total = st.session_state.get("med5.qtd_med", 1)
        st.info(f"Medidor {atual} de {total}")

    tipos     = _tipos_med()
    modos     = _modos_tx()
    tipo_map  = {row[1]: row[0] for row in tipos}
    modo_map  = {row[1]: row[0] for row in modos}
    tipo_list = list(tipo_map.keys())
    modo_list = list(modo_map.keys())

    col_l, col_r = st.columns(2)

    with col_l:
        opcoes_qtd = [
            "Um medidor (todas as interferências/outorgas)",
            "Múltiplos medidores",
        ]
        modo_idx = 1 if seq_em_andamento or st.session_state.get("med5.modo_multiplo", False) else 0
        modo_radio = st.radio(
            "Medidores por interferência",
            opcoes_qtd,
            index=modo_idx,
            disabled=seq_em_andamento,
        )
        is_mult = True if seq_em_andamento else "Múltiplos" in modo_radio

        qtd_med = 1
        if is_mult:
            qtd_ant = st.session_state.get("med5.qtd_med", 2)
            qtd_med = st.selectbox(
                "Quantidade de medidores",
                list(range(2, 11)),
                index=max(0, qtd_ant - 2),
                disabled=seq_em_andamento,
            )

        tipo_ant = st.session_state.get("med5.tipo_desc", tipo_list[0])
        tipo_idx = tipo_list.index(tipo_ant) if tipo_ant in tipo_list else 0
        tipo_sel = st.selectbox("Tipo de medidor", tipo_list, index=tipo_idx)

        modo_ant = st.session_state.get("med5.modo_desc", modo_list[0])
        modo_idx2 = modo_list.index(modo_ant) if modo_ant in modo_list else 0
        modo_sel = st.selectbox("Modo de transmissão", modo_list, index=modo_idx2)

        codigo_uc = st.text_input("Código UC (opcional)",
                                  value=st.session_state.get("med5.codigo_uc", "") or "")

    with col_r:
        # ── Vazão ──
        st.markdown("**Vazão nominal**")
        cv1, cv2 = st.columns([2, 1])
        with cv1:
            vz_str = st.text_input("Valor", value=st.session_state.get("med5.vazao_str", ""),
                                   placeholder="Ex.: 10,5", key="vz_val")
        with cv2:
            unid_vz_list = ["m³/h", "L/s", "m³/s"]
            vz_unid_ant  = st.session_state.get("med5.unid_vz", "m³/h")
            vz_unid_idx  = unid_vz_list.index(vz_unid_ant) if vz_unid_ant in unid_vz_list else 0
            unid_vz = st.selectbox("Unidade", unid_vz_list, index=vz_unid_idx, key="vz_unid")
        if vz_str:
            v_m3s = _conv_vazao(vz_str, unid_vz)
            if v_m3s is not None:
                st.caption(f"= {_fmt_vazao(v_m3s)} m³/s")
            else:
                st.warning("Valor de vazão inválido.")

        # ── Potência ──
        st.markdown("**Potência**")
        cp1, cp2 = st.columns([2, 1])
        with cp1:
            pt_str = st.text_input("Valor", value=st.session_state.get("med5.pot_str", ""),
                                   placeholder="Ex.: 7,5", key="pt_val")
        with cp2:
            pt_unid_list = ["cv", "kW"]
            pt_unid_ant  = st.session_state.get("med5.unid_pt", "cv")
            pt_unid_idx  = pt_unid_list.index(pt_unid_ant) if pt_unid_ant in pt_unid_list else 0
            unid_pt = st.selectbox("Unidade", pt_unid_list, index=pt_unid_idx, key="pt_unid")
        if pt_str:
            p_kw = _conv_potencia(pt_str, unid_pt)
            if p_kw is not None:
                st.caption(f"= {p_kw} kW")
            else:
                st.warning("Valor de potência inválido.")

    col_vol, col_av, _ = st.columns([1, 1, 4])
    with col_vol:
        if st.button("← Voltar", key="vol4"):
            st.session_state["med5.step"] = 3
            st.rerun()
    with col_av:
        if st.button("Avançar →", type="primary"):
            erros = []
            v_m3s = _conv_vazao(vz_str, unid_vz) if vz_str else None
            p_kw  = _conv_potencia(pt_str, unid_pt) if pt_str else None

            if not vz_str:
                erros.append("Informe a vazão nominal.")
            elif v_m3s is None:
                erros.append("Valor de vazão inválido.")
            if not pt_str:
                erros.append("Informe a potência.")
            elif p_kw is None:
                erros.append("Valor de potência inválido.")

            if erros:
                for e in erros:
                    st.error(e)
            else:
                seq_estava_em_andamento = _sequencia_multipla_em_andamento()
                st.session_state["med5.modo_multiplo"] = is_mult
                st.session_state["med5.qtd_med"]       = qtd_med if is_mult else 1
                if is_mult and not seq_estava_em_andamento:
                    st.session_state["med5.medidor_atual"] = 1
                    st.session_state["med5.seq_em_andamento"] = True
                    st.session_state["med5.seq_resultado"] = []
                    st.session_state.pop("med5.seq_sigla_base", None)
                    st.session_state.pop("med5.seq_num_base", None)
                    st.session_state.pop("med5.seq_id_interf", None)
                    st.session_state.pop("med5.existentes_verificados", None)
                elif not is_mult:
                    _resetar_sequencia_multipla()
                st.session_state["med5.tipo_desc"]     = tipo_sel
                st.session_state["med5.tipo_med_id"]   = tipo_map[tipo_sel]
                st.session_state["med5.modo_desc"]     = modo_sel
                st.session_state["med5.modo_tx_id"]    = modo_map[modo_sel]
                st.session_state["med5.codigo_uc"]     = codigo_uc.strip() or None
                st.session_state["med5.vazao_str"]     = vz_str
                st.session_state["med5.pot_str"]       = pt_str
                st.session_state["med5.unid_vz"]       = unid_vz
                st.session_state["med5.unid_pt"]       = unid_pt
                st.session_state["med5.vazao_m3s"]     = v_m3s
                st.session_state["med5.potencia_kw"]   = p_kw
                # Força nova busca de coordenadas ao avançar
                if not seq_estava_em_andamento:
                    st.session_state.pop("med5.lat", None)
                    st.session_state.pop("med5.lon", None)
                st.session_state["med5.step"] = 5
                st.rerun()


# ===========================================================================
# Step 5 — Coordenadas
# standalone: buscar_coordenadas() — SELECT lat, lon FROM tb_mapserver_obrigatoriedade
# ===========================================================================
elif step == 5:
    st.markdown("### Coordenadas")

    interf_sel = st.session_state.get("med5.interf_sel", [])

    # Auto-busca na primeira vez neste step
    if "med5.lat" not in st.session_state and interf_sel:
        with st.spinner("Buscando coordenadas da interferência…"):
            row = run_query(_SQL_COORD, (interf_sel[0],), fetchall=False)
        if row and row[0] is not None:
            st.session_state["med5.lat"] = float(row[0])
            st.session_state["med5.lon"] = float(row[1])
        else:
            st.session_state["med5.lat"] = -14.235004
            st.session_state["med5.lon"] = -51.925280
            st.info("Coordenadas não encontradas para a interferência. Use o centro do Brasil como ponto inicial.")

    lat_val = st.session_state.get("med5.lat", -14.235004)
    lon_val = st.session_state.get("med5.lon", -51.925280)

    st.info(
        "Coordenadas pré-preenchidas a partir da interferência selecionada. "
        "Ajuste manualmente se necessário."
    )

    c1, c2 = st.columns(2)
    with c1:
        lat_in = st.number_input("Latitude",  value=lat_val, format="%.6f", step=0.000001)
    with c2:
        lon_in = st.number_input("Longitude", value=lon_val, format="%.6f", step=0.000001)

    st.session_state["med5.lat"] = lat_in
    st.session_state["med5.lon"] = lon_in

    components.html(_mapa_html(lat_in, lon_in), height=320)

    col_vol, col_av, _ = st.columns([1, 1, 4])
    with col_vol:
        if st.button("← Voltar", key="vol5"):
            st.session_state["med5.step"] = 4
            st.rerun()
    with col_av:
        if st.button("Avançar →", type="primary"):
            st.session_state["med5.step"] = 6
            st.rerun()


# ===========================================================================
# Step 6 — Confirmar e cadastrar
# ===========================================================================
elif step == 6:
    st.markdown("### Confirmação")

    ss = st.session_state
    vazao_m3s = ss.get("med5.vazao_m3s", 0.0)
    resumo = {
        "Operador":           ss.get("med5.op_nome", "—"),
        "CNARH":              ss.get("med5.cnarh", "—"),
        "Outorgas":           ", ".join(str(o) for o in ss.get("med5.outorgas_sel", [])),
        "Interferências":     ", ".join(str(i) for i in ss.get("med5.interf_sel", [])),
        "Tipo de medidor":    ss.get("med5.tipo_desc", "—"),
        "Modo de transmissão":ss.get("med5.modo_desc", "—"),
        "Vazão nominal":      f"{_fmt_vazao(vazao_m3s)} m³/s",
        "Potência":           f"{ss.get('med5.potencia_kw', 0)} kW",
        "Código UC":          ss.get("med5.codigo_uc") or "—",
        "Modo":               "Múltiplos medidores" if ss.get("med5.modo_multiplo") else "Um medidor",
        "Quantidade":         ss.get("med5.qtd_med", 1),
        "Latitude":           f"{ss.get('med5.lat', 0):.6f}",
        "Longitude":          f"{ss.get('med5.lon', 0):.6f}",
    }
    if ss.get("med5.modo_multiplo"):
        resumo["Medidor atual"] = (
            f"{ss.get('med5.medidor_atual', 1)} de {ss.get('med5.qtd_med', 1)}"
        )

    df_res = pd.DataFrame({"Campo": resumo.keys(), "Valor": [str(v) for v in resumo.values()]})
    st.dataframe(df_res, use_container_width=True, hide_index=True)

    if st.session_state.pop("med5.operacao_cancelada", False):
        st.info("Operação cancelada. Nenhum dado foi gravado.")

    existentes = st.session_state.get("med5.medidores_existentes", [])
    if st.session_state.get("med5.fluxo_existente") and existentes:
        st.warning(
            "Uma ou mais interferências selecionadas já possuem medidor cadastrado."
        )
        df_exist = pd.DataFrame([
            {
                "Rótulo": m["rotulo"] or "—",
                "INT_CD": m["interferencia"] or "—",
                "CNARH": m["cnarh"] or "—",
                "Usuário": m["usuario"] or "—",
                "Operador": m["operador"] or "—",
                "Código UC": m["codigo_uc"] or "—",
                "Vazão": m["vazao"] or "—",
                "Potência": m["potencia"] or "—",
                "Tipo": m["tipo_medidor"] or "—",
                "Transmissão": m["modo_transmissao"] or "—",
            }
            for m in existentes
        ])
        st.dataframe(df_exist, use_container_width=True, hide_index=True)
        st.info(
            "Para atualizar dados de um medidor existente com mais controle, "
            "acesse **Cadastrados > Medidores**, localize o rótulo/INT_CD e use "
            "a opção de edição. O botão abaixo abre o menu Cadastrados com "
            "estes medidores carregados para facilitar a seleção."
        )

        col_at, col_mais, col_cancel, _ = st.columns([1.4, 1.4, 1, 2.2])
        with col_at:
            if st.button("Atualizar em Cadastrados", use_container_width=True):
                _preparar_cadastrados_para_atualizacao(existentes)
                st.switch_page("pages/PRINCIPAL/3_Cadastrados.py")
        with col_mais:
            if st.button("Cadastrar mais medidor(es)", type="primary", use_container_width=True):
                with st.spinner("Cadastrando novo(s) medidor(es)…"):
                    try:
                        st.session_state["med5.existentes_verificados"] = True
                        resultado = _executar_cadastro()
                        _avancar_ou_concluir_cadastro(resultado)
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Erro ao cadastrar: {exc}")
        with col_cancel:
            if st.button("Cancelar operação", use_container_width=True):
                _limpar_fluxo_medidor_existente()
                _resetar_sequencia_multipla()
                st.session_state["med5.operacao_cancelada"] = True
                st.rerun()
    else:
        col_vol, col_cad, _ = st.columns([1, 1, 4])
        with col_vol:
            if st.button("← Voltar", key="vol6"):
                _limpar_fluxo_medidor_existente()
                st.session_state["med5.step"] = 5
                st.rerun()
        with col_cad:
            label_cadastrar = (
                f"Cadastrar MEDIDOR {ss.get('med5.medidor_atual', 1)}"
                if ss.get("med5.modo_multiplo")
                else "Cadastrar"
            )
            if st.button(label_cadastrar, type="primary"):
                try:
                    if not st.session_state.get("med5.existentes_verificados"):
                        with st.spinner("Verificando medidores existentes…"):
                            existentes = _buscar_medidores_existentes(
                                st.session_state.get("med5.interf_sel", [])
                            )
                        st.session_state["med5.existentes_verificados"] = True
                        if existentes:
                            st.session_state["med5.medidores_existentes"] = existentes
                            st.session_state["med5.fluxo_existente"] = True
                            st.rerun()
                    with st.spinner("Cadastrando…"):
                        resultado = _executar_cadastro()
                        _avancar_ou_concluir_cadastro(resultado)
                        st.rerun()
                except Exception as exc:
                    st.error(f"Erro ao cadastrar: {exc}")

