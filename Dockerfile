FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-por poppler-utils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --system --uid 10001 --no-create-home platform \
    && mkdir -p /data \
    && chown platform:platform /data
USER 10001:10001
CMD ["sh", "-c", "uvicorn asgi:app --host 0.0.0.0 --port ${PORT:-10000} --timeout-keep-alive 120"]
