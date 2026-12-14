FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STORAGE_BACKEND=firestore \
    PORT=8080

WORKDIR /app

COPY pyproject.toml LICENSE README.md* ./
COPY src ./src

RUN pip install --no-cache-dir ".[all]"

EXPOSE 8080

CMD ["sh", "-c", "uvicorn lidl_mcp.web.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
