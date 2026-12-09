FROM python:3.12-slim

LABEL org.opencontainers.image.title="Gemini Balance" \
      org.opencontainers.image.description="Maintained Gemini API proxy and load balancer" \
      org.opencontainers.image.source="https://github.com/GlowsSama/gemini-balance" \
      org.opencontainers.image.licenses="CC-BY-NC-4.0"

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

COPY ./requirements.txt ./VERSION ./
RUN pip install -r requirements.txt
COPY ./app /app/app

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app/data /app/logs \
    && chown -R app:app /app

ENV API_KEYS='["your_api_key_1"]'
ENV ALLOWED_TOKENS='["your_token_1"]'

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
