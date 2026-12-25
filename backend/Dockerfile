FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    EMBEDDING_PROVIDER=deterministic MILVUS_ENABLED=false \
    LITELLM_LOCAL_MODEL_COST_MAP=True TIKTOKEN_CACHE_DIR=/opt/tiktoken
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 devagent \
    && install -d -o devagent -g devagent /app/.data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check \
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
COPY app/ app/
USER devagent
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=5 \
    CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
