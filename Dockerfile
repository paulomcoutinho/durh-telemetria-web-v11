# DURH Diária por Telemetria — Versão Web
# Base: python:3.12-slim  (Debian Bookworm)
# Pacotes de sistema:
#   geopandas  → libgdal-dev + libgeos-dev + libproj-dev + gcc/g++
#   weasyprint → libpango  + libcairo2 + libfontconfig1
#   psycopg2-binary → sem build deps (wheel pré-compilado)
#   curl       → HEALTHCHECK

FROM python:3.12-slim AS base

# ── Sistema ──────────────────────────────────────────────────────────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
        # geopandas / GDAL
        gdal-bin \
        libgdal-dev \
        libgeos-dev \
        libproj-dev \
        gcc \
        g++ \
        # weasyprint (renderização PDF)
        libpango-1.0-0 \
        libpangocairo-1.0-0 \
        libcairo2 \
        libfontconfig1 \
        libglib2.0-0 \
        # healthcheck
        curl \
    && rm -rf /var/lib/apt/lists/*

# ── Variável de ambiente GDAL para geopandas ─────────────────────────────────
ENV GDAL_VERSION=$(gdal-config --version 2>/dev/null || echo "")

# ── Dependências Python ───────────────────────────────────────────────────────
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

# ── Código da aplicação ───────────────────────────────────────────────────────
COPY . .

# ── Usuário não-root ──────────────────────────────────────────────────────────
RUN useradd --create-home --shell /bin/bash durh \
 && chown -R durh:durh /app
USER durh

# ── Porta e saúde ─────────────────────────────────────────────────────────────
EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8501/_stcore/health || exit 1

# ── Entrypoint ────────────────────────────────────────────────────────────────
# config.toml já ativa headless=true e mantém enableXsrfProtection=true.
# Sobrescreva com variáveis de ambiente (STREAMLIT_SERVER_PORT, etc.) se necessário.
CMD ["streamlit", "run", "app.py", \
     "--server.port=8501", \
     "--server.address=0.0.0.0"]
