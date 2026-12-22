FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Valide le graphe des migrations à la construction de l'image :
# l'image est refusée si des revisions sont introuvables ou orphelines.
RUN alembic -c /app/alembic.ini heads
RUN useradd --create-home --shell /bin/sh appuser \
    && mkdir -p /app/storage/documents \
    && chown -R appuser:appuser /app

USER appuser
EXPOSE 8000
CMD ["sh", "-c", "alembic -c /app/alembic.ini upgrade head && uvicorn --app-dir /app app.main:app --host 0.0.0.0 --port 8000"]
