# standalone: tela_cadastro_medidores.py → formulário multi-etapa de cadastro
#             verificacao_outorgado_thread.py → _combinar_e_filtrar (regras de negócio)
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, field_validator, model_validator


class MedidorCreate(BaseModel):
    """Dados para INSERT em tb_intervencao.

    standalone: TelaCadastroMedidores._salvar_medidor
    """

    cnarh: str
    codigo_interferencia: int
    operador_id: int
    equipamento: str
    modo_transmissao: str
    latitude: float
    longitude: float
    vazao_nominal: float          # m³/s (convertido antes de salvar)
    potencia_kw: float | None = None
    data_instalacao: date = date.today()

    @field_validator("cnarh")
    @classmethod
    def cnarh_nao_vazio(cls, v: str) -> str:
        v = v.strip().upper()
        if not v:
            raise ValueError("CNARH é obrigatório")
        return v

    @field_validator("latitude")
    @classmethod
    def latitude_valida(cls, v: float) -> float:
        # Brasil: -5 a -34 (latitude S)
        if not (-34.0 <= v <= 5.0):
            raise ValueError(f"Latitude fora do território brasileiro: {v}")
        return v

    @field_validator("longitude")
    @classmethod
    def longitude_valida(cls, v: float) -> float:
        # Brasil: -73 a -32 (longitude W)
        if not (-73.0 <= v <= -32.0):
            raise ValueError(f"Longitude fora do território brasileiro: {v}")
        return v

    @field_validator("vazao_nominal")
    @classmethod
    def vazao_positiva(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Vazão nominal deve ser maior que zero")
        return v

    @model_validator(mode="after")
    def potencia_opcional(self) -> "MedidorCreate":
        if self.potencia_kw is not None and self.potencia_kw < 0:
            raise ValueError("Potência não pode ser negativa")
        return self


class OperadorCreate(BaseModel):
    """Dados para INSERT em tb_operador_telemetria.

    standalone: TelaCadastroOperadores._salvar_operador
    """

    nome: str
    numero_cadastro: str
    email: str

    @field_validator("nome", "numero_cadastro", "email")
    @classmethod
    def nao_vazio(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Campo obrigatório")
        return v

    @field_validator("email")
    @classmethod
    def email_basico(cls, v: str) -> str:
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("E-mail inválido")
        return v.lower()


class PeriodoBusca(BaseModel):
    """Período para busca de monitoramento / verificação de outorgado.

    standalone: JanelaMonitoramento — radio 12 meses / período customizado
    """

    data_inicio: date
    data_fim: date

    @model_validator(mode="after")
    def periodo_valido(self) -> "PeriodoBusca":
        if self.data_fim < self.data_inicio:
            raise ValueError("Data fim não pode ser anterior à data início")
        delta = (self.data_fim - self.data_inicio).days
        if delta > 366:
            raise ValueError("Período máximo de busca: 366 dias")
        return self


class AlertaConsumo(BaseModel):
    """Linha da tabela de alerta (9 colunas).

    standalone: VerificacaoOutorgadoThread._combinar_e_filtrar
    Colunas: INT_CD | CNARH | Empreendimento | Usuário | Operador |
             Medidor(es) | Consumo (m³) | Outorgado (m³) | % Acrescido
    """

    cod_interferencia: int
    cnarh: str
    nome_empreendimento: str | None
    usuario: str | None
    operador: str | None
    rotulos_medidores: str | None
    consumo_m3: float
    outorgado_m3: float
    pct_acrescido: float   # (consumo/outorgado - 1) * 100
    eh_alerta: bool        # True quando consumo > outorgado

    @classmethod
    def from_row(cls, row: tuple) -> "AlertaConsumo":
        """Constrói a partir da tupla retornada por _combinar_e_filtrar."""
        consumo   = float(row[6]) if row[6] else 0.0
        outorgado = float(row[7]) if row[7] else 0.0
        pct = round((consumo / outorgado - 1.0) * 100.0, 1) if outorgado > 0 else 0.0
        return cls(
            cod_interferencia=int(row[0]),
            cnarh=str(row[1] or ""),
            nome_empreendimento=row[2],
            usuario=row[3],
            operador=row[4],
            rotulos_medidores=row[5],
            consumo_m3=consumo,
            outorgado_m3=outorgado,
            pct_acrescido=pct,
            eh_alerta=outorgado > 0 and consumo > outorgado,
        )

    @property
    def pct_fmt(self) -> str:
        """Formata percentual como '+X,X%' (padrão BR)."""
        return f"+{self.pct_acrescido:.1f}%".replace(".", ",")


# ---------------------------------------------------------------------------
# Utilitários de formatação — standalone: _preencher_tabela_alerta
# ---------------------------------------------------------------------------

def fmt_br(valor: float | None) -> str:
    """Formata número no padrão brasileiro: 1.234.567,89"""
    if valor is None:
        return "—"
    return f"{float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
