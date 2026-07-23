# standalone: janela_monitoramento.py → _criar_workbook_alerta()
# Exportações XLSX institucionais — paleta ANA (#175cc3).
#
# Ponto de entrada principal:
#   criar_workbook_alerta(meses_para_exportar) → openpyxl.Workbook
#
# Auxiliares reutilizáveis:
#   workbook_simples(titulo, colunas, linhas, ...)  → Workbook   (tabelas genéricas)
#   xlsx_bytes(wb)                                  → BytesIO    (para st.download_button)
from __future__ import annotations

import io
from collections import OrderedDict
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------------------------
# Paleta institucional — ANA / Águas Brasil / gov.br
# standalone: StyleConfig + _criar_workbook_alerta estilos
# ---------------------------------------------------------------------------
FILL_AZUL   = PatternFill("solid", fgColor="175cc3")   # cabeçalho / primário
FILL_ALT    = PatternFill("solid", fgColor="eaf2ff")   # linha par alternada
FILL_ALERTA = PatternFill("solid", fgColor="f8d7da")   # alerta (consumo > outorgado)
FILL_INFO   = PatternFill("solid", fgColor="fff9e6")   # informativo (sem excesso)

FONT_TITULO  = Font(bold=True, size=13, color="175cc3")
FONT_SUB     = Font(size=10, italic=True, color="495057")
FONT_CAB     = Font(bold=True, size=10, color="ffffff")
FONT_NORMAL  = Font(size=10)
FONT_NUM     = Font(bold=True, size=10, color="dc3545")   # consumo em excesso
FONT_OUT     = Font(size=10, color="28a745")              # volume outorgado
FONT_RODAPE  = Font(size=8, italic=True, color="888888")

ALI_CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)
ALI_ESQ    = Alignment(horizontal="left",   vertical="center", wrap_text=True)
ALI_DIR    = Alignment(horizontal="right",  vertical="center")

BORDA = Border(
    left=Side(style="thin"), right=Side(style="thin"),
    top=Side(style="thin"),  bottom=Side(style="thin"),
)

# número BR: #,##0.00 → Excel usa separadores da localidade do usuário
# (pt-BR: ponto de milhar, vírgula de decimal → 1.234,56)
FMT_NUMERO = "#,##0.00"
FMT_PCT    = "0.0%"


# ---------------------------------------------------------------------------
# Utilitário: Workbook → BytesIO (para st.download_button)
# ---------------------------------------------------------------------------
def xlsx_bytes(wb: Workbook) -> io.BytesIO:
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# Workbook genérico para tabelas simples (Operadores, Medidores, etc.)
# ---------------------------------------------------------------------------
def workbook_simples(
    titulo: str,
    colunas: list[str],
    linhas: list[tuple | list],
    fill_header: PatternFill = FILL_AZUL,
    sheet_name: str = "Dados",
) -> Workbook:
    """Cria um Workbook com cabeçalho azul institucional e dados em tabela.

    Usado pelos exports de operadores, medidores e listagens genéricas.
    Largura automática pelo conteúdo (cabeçalho + dados), teto 80 chars.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    n_cols   = len(colunas)
    col_last = get_column_letter(n_cols)

    # Linha 1 — título mesclado
    ws.merge_cells(f"A1:{col_last}1")
    ws["A1"]           = titulo
    ws["A1"].font      = FONT_TITULO
    ws["A1"].alignment = ALI_CENTRO
    ws.row_dimensions[1].height = 20

    # Linha 2 — gerado em
    ws.merge_cells(f"A2:{col_last}2")
    ws["A2"]           = f"Gerado em: {datetime.now().strftime('%d/%m/%Y  %H:%M:%S')}"
    ws["A2"].font      = FONT_SUB
    ws["A2"].alignment = ALI_CENTRO
    ws.row_dimensions[2].height = 14

    # Linha 3 — cabeçalho
    larguras = {}
    for ci, nome in enumerate(colunas, 1):
        cell           = ws.cell(row=3, column=ci, value=nome)
        cell.font      = FONT_CAB
        cell.fill      = fill_header
        cell.alignment = ALI_CENTRO
        cell.border    = BORDA
        larguras[ci]   = len(nome)
    ws.row_dimensions[3].height = 18

    # Dados
    for ri, linha in enumerate(linhas, start=4):
        fill_linha = FILL_ALT if ri % 2 == 0 else PatternFill()
        for ci, val in enumerate(linha, 1):
            cell           = ws.cell(row=ri, column=ci, value=val)
            cell.font      = FONT_NORMAL
            cell.alignment = ALI_ESQ
            cell.border    = BORDA
            cell.fill      = fill_linha
            larguras[ci]   = max(larguras.get(ci, 0), len(str(val)) if val is not None else 0)
        ws.row_dimensions[ri].height = 14

    # Larguras dinâmicas
    for ci, larg in larguras.items():
        ws.column_dimensions[get_column_letter(ci)].width = min(larg + 2, 80)

    ws.freeze_panes = "A4"

    # Rodapé
    rodape_row = len(linhas) + 5
    ws.merge_cells(f"A{rodape_row}:{col_last}{rodape_row}")
    cell_rod           = ws.cell(
        row=rodape_row, column=1,
        value="Sistema DURH Diária por Telemetria (SFI/ANA) – Relatório gerado automaticamente",
    )
    cell_rod.font      = FONT_RODAPE
    cell_rod.alignment = ALI_CENTRO

    return wb


# ---------------------------------------------------------------------------
# criar_workbook_alerta — port fiel do standalone
# standalone: janela_monitoramento.py → _criar_workbook_alerta()
#
# Parâmetro meses_para_exportar: list[dict] com chaves:
#   nome_mes   str   — ex.: "Janeiro" ou "Janeiro/2026 (10/01 a 31/01)"
#   ano        int   — ano de referência
#   resultados list  — linhas de alerta (consumo > outorgado)
#   informativos list — linhas sem excesso mas com dados no período
#
# Cada linha (resultados ou informativos): tuple/list com campos:
#   [0] cod_interf     int
#   [1] cnarh          str
#   [2] nome_empreend  str
#   [3] usuario        str
#   [4] operador       str
#   [5] rotulos        str    (rótulos dos medidores, separados por vírgula)
#   [6] consumo        float  (m³)
#   [7] outorgado      float  (m³ outorgado)
#   [8] percentual     float  (% acrescido, ex.: 15.3 → 15,3%)
#   [9] is_alerta      bool   (True = consumo > outorgado)
# ---------------------------------------------------------------------------

# Abreviações de mês para cabeçalhos compactos
_ABREV_MES: dict[str, str] = {
    "janeiro": "jan", "fevereiro": "fev", "março": "mar",
    "abril": "abr",   "maio": "mai",      "junho": "jun",
    "julho": "jul",   "agosto": "ago",    "setembro": "set",
    "outubro": "out", "novembro": "nov",  "dezembro": "dez",
}

_N_FIXAS = 6
_N_MES   = 3   # colunas por mês: Consumo | Outorgado | % Acrescido

_COLUNAS_FIXAS = [
    ("INT_CD",         ALI_ESQ),
    ("CNARH",          ALI_ESQ),
    ("Empreendimento", ALI_ESQ),
    ("Usuário",        ALI_ESQ),
    ("Operador",       ALI_ESQ),
    ("Medidor(es)",    ALI_ESQ),
]


def _abreviar_rotulo(nome_mes: str, ano: int | None) -> str:
    """Converte rótulo completo em abreviação curta para cabeçalho Excel.

    Exemplos:
      'Janeiro/2026'                   → 'jan/26'
      'Fevereiro/2026 (10/02 a 28/02)' → 'fev/26 (10/02-28/02)'
    standalone: _criar_workbook_alerta._abreviar_rotulo()
    """
    sufixo, base = "", nome_mes

    if "(" in nome_mes:
        base, resto = nome_mes.split("(", 1)
        base   = base.strip()
        resto  = resto.rstrip(")")
        partes = [p.strip() for p in resto.split(" a ")]
        if len(partes) == 2:
            sufixo = f" ({partes[0]}-{partes[1]})"

    if "/" in base:
        nome_parte, ano_parte = base.rsplit("/", 1)
    else:
        nome_parte = base
        ano_parte  = str(ano) if ano else ""

    nome_lower = nome_parte.strip().lower()
    abrev      = _ABREV_MES.get(nome_lower, nome_parte.strip()[:3].lower())
    ano_str    = str(ano_parte).strip()[-2:] if ano_parte else (str(ano)[-2:] if ano else "")

    return f"{abrev}/{ano_str}{sufixo}"


def criar_workbook_alerta(meses_para_exportar: list[dict]) -> Workbook:
    """Workbook consolidado de alertas de consumo acima do outorgado.

    Uma única aba "Alerta Consumo" com:
      - 3 linhas de cabeçalho (título / subtítulo / colunas)
      - 6 colunas fixas + 3 colunas por mês (Consumo | Outorgado | % Acrescido)
      - Larguras calculadas dinamicamente (conteúdo + 2, teto 100)
      - Freeze na linha 4 (abaixo do cabeçalho)
      - Rodapé institucional

    standalone: janela_monitoramento.py → _criar_workbook_alerta()
    """
    # ── Abreviações ────────────────────────────────────────────────────────
    abrevs_meses          = []
    rotulos_meses_completos = []
    for d in meses_para_exportar:
        rot = d["nome_mes"] if not d.get("ano") else f"{d['nome_mes']}/{d['ano']}"
        rotulos_meses_completos.append(rot)
        abrevs_meses.append(_abreviar_rotulo(d["nome_mes"], d.get("ano")))

    n_total_cols = _N_FIXAS + _N_MES * len(meses_para_exportar)
    col_last     = get_column_letter(n_total_cols)

    # ── Consolidar dados por cod_interf (apenas interfs com alerta ≥ 1 mês)
    interfs_com_alerta: set[int] = set()
    for d in meses_para_exportar:
        for row in d.get("resultados") or []:
            interfs_com_alerta.add(row[0])

    interf_order: OrderedDict[int, tuple] = OrderedDict()
    dados_por_interf: dict[int, dict[int, tuple]] = {}

    for d in meses_para_exportar:
        todos = list(d.get("resultados") or []) + list(d.get("informativos") or [])
        for row in todos:
            cod = row[0]
            if cod not in interfs_com_alerta:
                continue
            if cod not in interf_order:
                interf_order[cod]     = row
                dados_por_interf[cod] = {}

    for mi, d in enumerate(meses_para_exportar):
        todos = list(d.get("resultados") or []) + list(d.get("informativos") or [])
        for row in todos:
            if row[0] in interfs_com_alerta:
                dados_por_interf[row[0]][mi] = row

    # ── Pré-calcular larguras (cabeçalho + dados) ──────────────────────────
    def _fmt(v: float | None) -> str:
        return f"{v:,.2f}" if v is not None else "—"

    larguras: dict[int, int] = {}

    for ci, (nome, _) in enumerate(_COLUNAS_FIXAS, 1):
        larguras[ci] = len(nome)

    for mi, abrev in enumerate(abrevs_meses):
        base = _N_FIXAS + mi * _N_MES + 1
        for offset, prefixo in enumerate([
            f"Consumo (m³)\n{abrev}",
            f"Outorgado (m³)\n{abrev}",
            f"% Acrescido\n{abrev}",
        ]):
            larguras[base + offset] = max(len(l) for l in prefixo.split("\n"))

    for cod, row_base in interf_order.items():
        _fixos = [
            str(cod),
            str(row_base[1]) if len(row_base) > 1 and row_base[1] else "N/A",
            str(row_base[2]) if len(row_base) > 2 and row_base[2] else "N/A",
            str(row_base[3]) if len(row_base) > 3 and row_base[3] else "N/A",
            str(row_base[4]) if len(row_base) > 4 and row_base[4] else "N/A",
            str(row_base[5]) if len(row_base) > 5 and row_base[5] else "N/A",
        ]
        for ci, val in enumerate(_fixos, 1):
            larguras[ci] = max(larguras[ci], len(val))

        for mi in range(len(meses_para_exportar)):
            base    = _N_FIXAS + mi * _N_MES + 1
            row_mes = dados_por_interf[cod].get(mi)
            if row_mes:
                consumo   = float(row_mes[6]) if len(row_mes) > 6 and row_mes[6] else 0.0
                outorgado = float(row_mes[7]) if len(row_mes) > 7 and row_mes[7] else 0.0
                pct       = float(row_mes[8]) if len(row_mes) > 8 else 0.0
                larguras[base]     = max(larguras[base],     len(_fmt(consumo)))
                larguras[base + 1] = max(larguras[base + 1], len(_fmt(outorgado)))
                larguras[base + 2] = max(larguras[base + 2], len(f"+{pct:.1f}%"))

    # ── Workbook ────────────────────────────────────────────────────────────
    wb = Workbook()
    ws = wb.active
    ws.title = "Alerta Consumo"

    # Linha 1 — título
    ws.merge_cells(f"A1:{col_last}1")
    ws["A1"]           = "RELATÓRIO DE ALERTA — CONSUMO ACIMA DO VOLUME OUTORGADO"
    ws["A1"].font      = FONT_TITULO
    ws["A1"].alignment = ALI_CENTRO
    ws.row_dimensions[1].height = 24

    # Linha 2 — subtítulo com períodos + total alertas
    ws.merge_cells(f"A2:{col_last}2")
    total_alertas = sum(len(d.get("resultados") or []) for d in meses_para_exportar)
    periodos_txt  = "  |  ".join(rotulos_meses_completos)
    ws["A2"] = (
        f"Períodos: {periodos_txt}  —  "
        f"Total de alertas: {total_alertas}  —  "
        f"Gerado em: {datetime.now().strftime('%d/%m/%Y  %H:%M:%S')}"
    )
    ws["A2"].font      = FONT_SUB
    ws["A2"].alignment = ALI_CENTRO
    ws.row_dimensions[2].height = 16

    # Linha 3 — cabeçalho de colunas
    for ci, (nome, _) in enumerate(_COLUNAS_FIXAS, 1):
        cell           = ws.cell(row=3, column=ci, value=nome)
        cell.font      = FONT_CAB
        cell.fill      = FILL_AZUL
        cell.alignment = ALI_CENTRO
        cell.border    = BORDA

    for mi, abrev in enumerate(abrevs_meses):
        base = _N_FIXAS + mi * _N_MES + 1
        for offset, rotulo_col in enumerate([
            f"Consumo (m³)\n{abrev}",
            f"Outorgado (m³)\n{abrev}",
            f"% Acrescido\n{abrev}",
        ]):
            cell           = ws.cell(row=3, column=base + offset, value=rotulo_col)
            cell.font      = FONT_CAB
            cell.fill      = FILL_AZUL
            cell.alignment = ALI_CENTRO
            cell.border    = BORDA

    ws.row_dimensions[3].height = 30

    # ── Linhas de dados ─────────────────────────────────────────────────────
    for idx, (cod, row_base) in enumerate(interf_order.items(), start=4):
        cnarh         = row_base[1] if len(row_base) > 1 else None
        nome_empreend = row_base[2] if len(row_base) > 2 else None
        usuario       = row_base[3] if len(row_base) > 3 else None
        operador      = row_base[4] if len(row_base) > 4 else None
        rotulos       = row_base[5] if len(row_base) > 5 else None

        tem_excesso = any(
            (float(r[6]) if len(r) > 6 and r[6] else 0.0) >
            (float(r[7]) if len(r) > 7 and r[7] else 0.0)
            for r in (dados_por_interf[cod].get(mi, ()) for mi in range(len(meses_para_exportar)))
            if r
        )
        fill_linha = FILL_ALT if idx % 2 == 0 else None

        # Colunas fixas
        fixos_vals = [
            str(cod)          if cod          else "N/A",
            str(cnarh)        if cnarh        else "N/A",
            str(nome_empreend)if nome_empreend else "N/A",
            str(usuario)      if usuario      else "N/A",
            str(operador)     if operador     else "N/A",
            str(rotulos)      if rotulos      else "N/A",
        ]
        for ci, (val, (_, ali)) in enumerate(zip(fixos_vals, _COLUNAS_FIXAS), 1):
            cell           = ws.cell(row=idx, column=ci, value=val)
            cell.font      = FONT_NORMAL
            cell.alignment = ali
            cell.border    = BORDA
            cell.fill      = FILL_ALERTA if tem_excesso else (fill_linha or PatternFill())

        # Colunas dinâmicas — 3 por mês
        for mi in range(len(meses_para_exportar)):
            base    = _N_FIXAS + mi * _N_MES + 1
            row_mes = dados_por_interf[cod].get(mi)

            if row_mes:
                consumo    = float(row_mes[6]) if len(row_mes) > 6 and row_mes[6] else 0.0
                outorgado  = float(row_mes[7]) if len(row_mes) > 7 and row_mes[7] else 0.0
                percentual = (
                    float(row_mes[8]) if len(row_mes) > 8
                    else (round((consumo / outorgado - 1.0) * 100.0, 1) if outorgado > 0 else 0.0)
                )
                excesso_mes  = consumo > outorgado
                eh_alerta    = bool(len(row_mes) > 9 and row_mes[9])
            else:
                consumo = outorgado = percentual = None
                excesso_mes = eh_alerta = False

            fill_cel = (
                FILL_ALERTA if eh_alerta
                else FILL_INFO if row_mes
                else (FILL_ALT if idx % 2 == 0 else PatternFill())
            )

            # Consumo (m³)
            c1 = ws.cell(row=idx, column=base,
                         value=consumo if consumo is not None else "—")
            c1.font      = FONT_NUM if excesso_mes else FONT_NORMAL
            c1.alignment = ALI_DIR
            c1.border    = BORDA
            c1.fill      = fill_cel
            if consumo is not None:
                c1.number_format = FMT_NUMERO   # BR: ponto milhar, vírgula decimal

            # Outorgado (m³)
            c2 = ws.cell(row=idx, column=base + 1,
                         value=outorgado if outorgado is not None else "—")
            c2.font      = FONT_OUT
            c2.alignment = ALI_DIR
            c2.border    = BORDA
            c2.fill      = fill_cel
            if outorgado is not None:
                c2.number_format = FMT_NUMERO

            # % Acrescido — valor fracionário (0.153 = 15,3%)
            pct_frac = (percentual / 100.0) if percentual is not None else None
            c3 = ws.cell(row=idx, column=base + 2,
                         value=pct_frac if pct_frac is not None else "—")
            c3.font      = FONT_NUM if excesso_mes else FONT_NORMAL
            c3.alignment = ALI_CENTRO
            c3.border    = BORDA
            c3.fill      = fill_cel
            if pct_frac is not None:
                c3.number_format = FMT_PCT      # 0.0% → Excel exibe "15,3%"

        ws.row_dimensions[idx].height = 15

    # ── Larguras dinâmicas (conteúdo + 2, teto 100) ────────────────────────
    for ci, larg in larguras.items():
        ws.column_dimensions[get_column_letter(ci)].width = min(larg + 2, 100)

    # ── Freeze abaixo do cabeçalho ──────────────────────────────────────────
    ws.freeze_panes = "A4"

    # ── Rodapé institucional ────────────────────────────────────────────────
    rodape_row = len(interf_order) + 5
    ws.merge_cells(f"A{rodape_row}:{col_last}{rodape_row}")
    cell_rod           = ws.cell(
        row=rodape_row, column=1,
        value="Sistema DURH Diária por Telemetria (SFI/ANA) – Relatório gerado automaticamente",
    )
    cell_rod.font      = FONT_RODAPE
    cell_rod.alignment = ALI_CENTRO

    return wb
