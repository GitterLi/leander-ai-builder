FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv

WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}" \
    APP_MODE=public \
    CHAT_HISTORY_DIR=/data \
    PORT=8000 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project \
    && useradd --uid 10001 --create-home builder \
    && mkdir -m 700 /data \
    && chown builder:builder /data

COPY *.py *.html ./
COPY frontend/ frontend/

USER builder
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"$PORT\" --workers 1"]
