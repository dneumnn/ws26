# Block 3 – „Wir bauen ein Mini-Palantir“

IIS · WS 2026/27 · Vorlesungstag 12.12.2026

Ein lokales Ermittlungs-Assistenzsystem auf fiktiven Polizeidaten. Thema des Tages ist
Context Engineering: Was gelangt in den Kontext eines LLM, und wie verbessert mehr
semantische Beschreibung (Vektorsuche → Graph → Ontologie → Semantic Layer) die Antworten?

## Überblick

```mermaid
flowchart LR
  G[generator/<br/>nur Dozent] --> H[daten/bronze/<br/>Akten + CSV]
  H -->|bronze-upload| B[(s3://bronze)]
  B -->|silver-tables| P[(silver: Parquet)]
  B -->|ingest-vector| L[(silver: LanceDB)]
  B -->|ingest-graph| K[(silver: LadybugDB)]
  R[(silver: RDF)] -->|rdf-load| O[Oxigraph]
  P --> C[Cube]
  L & K --> RA[rag-agent :8003]
  C --> CA[cube-agent :8002]
  LLM[Ollama / oMLX<br/>auf dem Rechner] --- RA & CA
```

| Verzeichnis | Inhalt | Wer |
|---|---|---|
| `generator/` | Erzeugt die Datenbasis aus Strafurteilen (Akten + Delikterfassung) | nur Dozent |
| `daten/bronze/` | Rohdaten: 267 Akten (1.446 Dokumente), 7 CSV-Tabellen | alle |
| `ingestor/` | Jobs der Datenplattform: Upload, Bronze → Silber, Verbindungstest | alle |
| `cube/` | Semantic Layer: Cubes und Views über der Delikterfassung | alle |
| `agents/` | Agenten, die die Plattform nutzen (Cube, RAG) auf gemeinsamer ReAct-Basis (`react/`) | alle |
| `notebooks/` | Notebooks zum Tag | alle |
| `schema/` | JSON-Schema der Fall-Extraktion (Generator) | nur Dozent |
| `fahrplan_block3.md` | Planung des Tages | nur Dozent |

`daten/arbeit/`, `daten/gold_standard/`, `daten/bronze/urteile/` und `.env` gehören nicht in das Repository für Studierende.

## Konventionen

- **Code ist immer Englisch** (Bezeichner, Kommentare, Docstrings, Log-Ausgaben, API-Felder, Prompts), auch wenn die Vorlesung deutsch ist. Prompts weisen das Modell an, auf Deutsch zu antworten.
- **Daten und Fachbegriffe bleiben deutsch**, so wie sie aus den Quellsystemen kommen: Ordner (`akten/`, `delikterfassung/`), CSV-Spalten (`vorgangsnummer`, `tatzeit_von`), Wertelisten und die Cube-Namen, die diese Spalten abbilden.
- Dokumentation (README, INSTALL, Zettel, Folien) ist deutsch. Schreibweise: **Context Engineering** und Prompt Engineering als englische Fachbegriffe (ohne Bindestrich), nie „Kontext-Engineering“; in Zusammensetzungen durchgekoppelt: „Context-Engineering-Formel“.

## Voraussetzungen

Schritt für Schritt für Studierende: **[INSTALL.md](INSTALL.md)**.

- Docker mit Compose v2: macOS Colima (oder Docker Desktop), Windows Docker Desktop mit WSL 2, Linux Docker Engine
- Ollama **oder** oMLX nativ auf dem Rechner (Container haben unter macOS keinen GPU-Zugriff).
  LLM (`LLM_BASE_URL`) und Embedding-Modell (`EMBED_BASE_URL`) haben getrennte Adressen und dürfen
  auf verschiedenen Engines laufen, z. B. LLM auf oMLX und Embeddings auf Ollama.
- Modelle, für Ollama z. B.:
  ```
  ollama pull qwen3.5:4b
  ollama pull bge-m3
  ```
- **Pflicht:** `.env` aus `.env.example` anlegen (`cp .env.example .env`). Alle Einstellungen – LLM-Engine, Modellnamen, Zugangsdaten, Adressen, Agenten-Limits – stehen nur dort; Code und Compose-Dateien enthalten keine Standardwerte.

Unter Linux muss Ollama auf allen Schnittstellen lauschen (`OLLAMA_HOST=0.0.0.0`), damit die Container es über `host.docker.internal` erreichen.

## Schnellstart

```bash
# 0. Einstellungen anlegen (einmalig)
cp .env.example .env

# 1. Datenplattform starten (RustFS, Oxigraph, Cube)
docker compose up -d --build

# 2. Verbindung prüfen – Ziel: 5/5
docker compose run --rm check

# 3. Daten laden und nach Silber bringen
docker compose run --rm bronze-upload
docker compose run --rm silver-tables
docker compose run --rm ingest-vector
docker compose run --rm ingest-graph --cases 5      # Teilmenge; Vollauf dauert Stunden

# 4. Agenten starten
docker compose -f docker-compose.agents.yml up -d --build
```

## Dienste und Adressen

| Dienst | Adresse | Zweck |
|---|---|---|
| RustFS | http://localhost:9001 (Konsole), :9000 (S3-API) | Objektspeicher, Buckets `bronze` und `silver` |
| Oxigraph | http://localhost:7878 | SPARQL-Endpunkt mit Weboberfläche |
| Cube | http://localhost:4000 (Playground), :15432 (SQL-API) | Semantic Layer über Parquet |
| react-agent | http://localhost:8001/docs | Context-Engineering-Formel als ReAct-Agent, Basis aller Agenten |
| cube-agent | http://localhost:8002/docs | Kennzahlen-Fragen über Cube |
| rag-agent | http://localhost:8003/docs | Fragen an die Akten (Vektor / Graph / hybrid) |
| rag-haystack-agent | http://localhost:8004/docs | Fragen an die Akten mit Haystack-Pipelines (Vektor / Volltext / hybrid) |

Zugangsdaten für die RustFS-Konsole sind `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` aus `.env` (Vorlage: `rustfsadmin` / `rustfsadmin`, nur lokal verwenden).

## Zwei Compose-Dateien

| Datei | Projekt | Inhalt |
|---|---|---|
| `docker-compose.yml` | `mini-palantir` | Datenplattform: Dauerdienste + Jobs (Profil `jobs`) |
| `docker-compose.agents.yml` | `mini-palantir-agents` | Agenten |

Die Agenten docken an das Netz `mini-palantir` an, das die Plattform anlegt. Deshalb immer zuerst
die Plattform starten. Agenten haben weder Volumes noch Abhängigkeiten auf die Plattform; sie
sprechen sie nur über S3, SPARQL oder die Cube-API an.

## Aufbau der Speicherschichten

```
s3://bronze/
  akten/<Vorgangsnummer>/*.txt          Ermittlungsakten (Freitext)
  delikterfassung/*.csv                 Export Vorgangsbearbeitung
s3://silver/
  delikterfassung/*.parquet             typisierte Tabellen (silver-tables)
  lancedb/chunks, lancedb/entities      Vektorindex (ingest-vector, ingest-graph)
  graph/extraction/**/*.json            LLM-Extraktion je Dokument (Cache)
  graph/knowledge.lbug                  Property-Graph (LadybugDB)
  graph/manifest.json                   Kennzahlen zum Graphen
  rdf/*.ttl                             Ontologie und RDF-Daten (folgt)
```

## Aufräumen

```bash
docker compose -f docker-compose.agents.yml down
docker compose down            # Daten in den Volumes bleiben erhalten
docker compose down -v         # löscht auch S3- und Oxigraph-Daten
```

## Datenquelle und Lizenz

Die Akten sind aus Strafurteilen von [Open Legal Data](https://openlegaldata.io) (ODbL 1.0)
rekonstruiert. Alle Personen, Orte, Kennzeichen und Nummern sind fiktiv. Details in
`daten/bronze/README.md`.

## Status (01.12.2026)

Die Skripte sind einzeln geprüft (Cypher gegen LadybugDB, LanceDB-Operationen, Werkzeugschleife
mit Attrappen). Der Gesamtstack in Docker, das Cube-Modell und die LLM-Aufrufe sind noch nicht
im Zusammenspiel getestet.

## Python environment mit conda

```bash
conda create --name ws26-block3 python=3.12
conda activate ws26-block3
python -m pip install -r agents/react/requirements.txt
python -m pip install -r agents/cube/requirements.txt
python -m pip install -r agents/rag/requirements.txt
python -m pip install -r agents/rag_haystack/requirements.txt
python -m pip install -r notebooks/requirements.txt
```

Agenten und Notebooks lesen beim lokalen Start dieselbe `block3/.env` wie die Container und ersetzen
die Container-Namen (`host.docker.internal`, `rustfs`, `cube`, `oxigraph`) durch `localhost`.