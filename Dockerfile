FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-fas && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ARG SERVICE=signals
ENV SERVICE=${SERVICE}
CMD ["sh", "-c", "if [ \"$SERVICE\" = \"content\" ]; then exec gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 content_webhook:app; else exec gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 webhook_server:app; fi"]
