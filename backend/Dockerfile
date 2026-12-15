FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-calc \
    libreoffice-writer \
    python3-uno \
    fonts-liberation \
    fonts-crosextra-carlito \
    fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY packages /app/packages
COPY migrations /app/migrations
COPY backend /app/backend

ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["uvicorn", "backend.workflows.server:app", "--no-access-log", "--host", "0.0.0.0", "--port", "8000"]
