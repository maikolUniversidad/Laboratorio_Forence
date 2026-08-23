# =============================================================================
# Recolección — Zona 0. ÚNICO desplegable con salida a internet.
#
# Dos objetivos de build, y la separación es la reducción de privilegios:
#
#   base           → seis de los siete scrapers. Sin navegador, sin /dev/shm
#                    grande, sin capacidades extra. Habla REST y nada más.
#   con-navegador  → añade Chromium SOLO para datos_gov_scraper, el único que
#                    usa Selenium.
#
# Antes había una sola imagen y el compose pedía `cap_add: SYS_ADMIN` y
# `shm_size: 2gb` "por Chrome" — pero la imagen no instalaba Chrome, usaba un
# requirements sin Selenium y fijaba SELENIUM_DISPONIBLE=0. Es decir: privilegio
# de mas y capacidad de menos, las dos cosas a la vez.
# =============================================================================

FROM python:3.12-slim-bookworm AS base

# ca-certificates es funcional, no cosmético: sin él fallaba la verificación TLS
# y por eso el código traía `verify=False` en los siete scrapers. La causa del
# apaño era esta línea ausente (ver app/red.py).
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl \
    && update-ca-certificates \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

RUN groupadd -r recolector && useradd -r -g recolector -d /app -s /sbin/nologin recolector

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    DB_PATH=/app/data/extraccion_lab.db \
    SELENIUM_DISPONIBLE=0

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY scripts/ ./scripts/

RUN mkdir -p data/raw data/processed data/vectors logs && \
    chown -R recolector:recolector /app

USER recolector
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -f http://localhost:${PORT}/health || exit 1

CMD ["python", "-m", "app.main"]


# =============================================================================
# Variante con navegador — solo para datos_gov_scraper
# =============================================================================
FROM base AS con-navegador

USER root

# Chromium de los repositorios de Debian, no un binario descargado: entra por el
# mismo canal firmado que el resto del sistema y su version queda declarada en
# el manifiesto de la imagen.
RUN apt-get update && apt-get install -y --no-install-recommends \
        chromium chromium-driver \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

ENV SELENIUM_DISPONIBLE=1 \
    CHROME_BIN=/usr/bin/chromium \
    CHROMEDRIVER_PATH=/usr/bin/chromedriver \
    # Chromium usa /dev/shm para memoria compartida entre procesos y por defecto
    # el contenedor solo da 64 MB, lo que le hace reventar. La respuesta habitual
    # -shm_size: 2gb mas cap_add: SYS_ADMIN- no hace falta: con esta bandera
    # Chromium usa /tmp en su lugar. Es mas lento y nos da igual: raspamos, no
    # renderizamos video.
    CHROMIUM_FLAGS="--headless=new --no-sandbox --disable-dev-shm-usage --disable-gpu"

USER recolector

# Nota sobre --no-sandbox: el sandbox de Chromium necesita user namespaces, que
# exigirían justo la capacidad que queremos quitar. Se desactiva y el aislamiento
# lo pone el contenedor: usuario sin privilegios, todas las capacidades
# eliminadas, sistema de ficheros de solo lectura y perfil seccomp. Chromium
# procesa HTML de portales publicos del Estado, no contenido arbitrario.
