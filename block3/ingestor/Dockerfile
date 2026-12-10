FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
# install httpfs at build time so DuckDB does not download anything in the lecture hall
RUN pip install --no-cache-dir -r requirements.txt \
 && python -c "import duckdb; duckdb.sql('INSTALL httpfs')"

COPY *.py ./

CMD ["python", "ingest.py"]
