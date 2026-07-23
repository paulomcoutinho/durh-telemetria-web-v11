# standalone: widget_atualizacao_base.py → ETLWorker._fetch_mapserver_paginado
#             + _arcgis_metadata + _ssl_ctx
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Iterator

MAPSERVER_URL = (
    "https://portal1.snirh.gov.br/server/rest/services/SFI/"
    "Obrigatoriedade_Automonitoramento_DW_v5/MapServer/0"
)

_PAGE_SIZE  = 2000
_MAX_RETRY  = 3
_PAUSA_SEG  = 2.0
_USER_AGENT = "DURH-Telemetria-Web"


def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _get(url: str, timeout: int = 60) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, context=_ssl_ctx(), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_arcgis_metadata(url: str = MAPSERVER_URL) -> dict:
    """Retorna os metadados da camada ArcGIS (nome, maxRecordCount, etc.)."""
    return _get(f"{url}?f=json", timeout=30)


def fetch_arcgis_paginated(
    url: str = MAPSERVER_URL,
    page_size: int = _PAGE_SIZE,
    pausa_seg: float = _PAUSA_SEG,
    log_fn=None,
) -> list[dict]:
    """Busca todas as feições do MapServer paginando com resultOffset.

    standalone: ETLWorker._fetch_mapserver_paginado (lógica idêntica,
    sem QThread — usa generator para permitir yield de progresso).

    Args:
        url:       URL base da camada MapServer (sem /query).
        page_size: Registros por página (padrão 2 000).
        pausa_seg: Pausa entre páginas e base para backoff exponencial.
        log_fn:    Callable(str) opcional para emitir mensagens de progresso;
                   em Streamlit use st.write dentro de st.status.

    Returns:
        Lista completa de dicts {'attributes': {...}, 'geometry': {...}}.

    Raises:
        Exception: Após MAX_RETRY tentativas consecutivas ou erro do serviço.
    """
    features: list[dict] = []
    offset = 0
    ctx = _ssl_ctx()

    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    while True:
        query_url = (
            f"{url}/query?where=1%3D1"
            f"&outFields=*&returnGeometry=true&outSR=4326"
            f"&resultOffset={offset}&resultRecordCount={page_size}&f=json"
        )
        req = urllib.request.Request(query_url, headers={"User-Agent": _USER_AGENT})

        last_exc: Exception | None = None
        data: dict = {}

        for attempt in range(1, _MAX_RETRY + 1):
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
                    data = json.loads(r.read().decode("utf-8"))
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                wait = pausa_seg * (2 ** (attempt - 1))
                _log(
                    f"   Tentativa {attempt}/{_MAX_RETRY} falhou "
                    f"(offset {offset}): {exc}. Aguardando {wait:.0f}s..."
                )
                time.sleep(wait)

        if last_exc:
            raise Exception(
                f"Falha após {_MAX_RETRY} tentativas (offset {offset}): {last_exc}"
            )

        if "error" in data:
            raise Exception(
                f"Erro do serviço ArcGIS: {data['error'].get('message', '?')}"
            )

        page: list[dict] = data.get("features", [])
        features.extend(page)
        _log(f"   ... {len(features)} feições recebidas")

        if not data.get("exceededTransferLimit", False) or len(page) == 0:
            break

        offset += page_size
        time.sleep(pausa_seg)

    return features


def check_mapserver_availability(url: str = MAPSERVER_URL) -> tuple[bool, str]:
    """Verifica se o MapServer está acessível.

    Returns:
        (True, "") se disponível; (False, mensagem_de_erro) caso contrário.
    """
    try:
        data = _get(f"{url}?f=json", timeout=15)
        if "error" in data:
            return False, data["error"].get("message", "Erro desconhecido")
        return True, ""
    except Exception as exc:
        return False, str(exc)
