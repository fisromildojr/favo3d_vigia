# Favo 3D Vigia — um container: painel web, câmeras, monitor das impressoras e bot do Telegram.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data \
    HOST_DEV_DIR=/hostdev

WORKDIR /app
COPY pyproject.toml uv.lock ./
# --no-cache: o cache do uv (~400 MB) não fica na imagem
RUN uv sync --frozen --no-dev --no-install-project --no-cache

COPY app ./app

# Usuário sem privilégios; webcam e USB vêm dos grupos "video" e "dialout" (group_add no compose).
RUN useradd --uid 1000 --create-home vigia \
    && mkdir -p /data && chown vigia:vigia /data
USER vigia
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
