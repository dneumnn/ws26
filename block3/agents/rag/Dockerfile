# Build context is agents/ so that every agent can import react_agent.py.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY react/requirements.txt base-requirements.txt
COPY rag/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r base-requirements.txt -r requirements.txt

COPY react/react_agent.py .
COPY rag/rag_agent.py .

EXPOSE 8003
CMD ["uvicorn", "rag_agent:app", "--host", "0.0.0.0", "--port", "8003"]
