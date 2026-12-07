FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
# httpfs vorab installieren, damit DuckDB im Hörsaal nichts nachladen muss
RUN pip install --no-cache-dir -r requirements.txt \
 && python -c "import duckdb; duckdb.sql('INSTALL httpfs')"

COPY *.py ./

CMD ["python", "ingest.py"]
