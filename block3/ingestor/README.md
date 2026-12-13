# ingestor – Jobs der Datenplattform

Ein Docker-Image (`mini-palantir/ingestor:1`) mit allen Jobs, die Daten in die Plattform
bringen oder prüfen. Jeder Job läuft einmal und beendet sich. Die Jobs stehen in
`../docker-compose.yml` im Profil `jobs` und starten deshalb nicht mit `docker compose up`.

Aufruf immer aus `block3/`:

```bash
docker compose run --rm <job> [Optionen]
```

Voraussetzung: Die Plattform läuft (`docker compose up -d`).

## Jobs

| Job | Skript | Was er tut | Dauer |
|---|---|---|---|
| `check` | `check.py` | Prüft S3, LLM, Embeddings, Oxigraph und Cube; Ausgabe je Zeile OK/FEHLER mit Hinweis | Sekunden |
| `bronze-upload` | `bronze_upload.py` | Legt die Buckets an und lädt `daten/bronze/` nach `s3://bronze` (ohne Urteile, ohne versteckte Dateien) | < 1 min |
| `silver-tables` | `silver_tables.py` | Wandelt die Delikterfassung von CSV in Parquet um (DuckDB) → `s3://silver/delikterfassung/` | Sekunden |
| `ingest-vector` | `ingest.py vector` | Zerlegt die Akten in Chunks, bettet sie ein → `s3://silver/lancedb/chunks` | Minuten |
| `ingest-graph` | `ingest.py graph` | Extrahiert Entitäten und Beziehungen per LLM, baut den Property-Graphen → `s3://silver/graph/` | Stunden (Vollauf) |
| `rdf-load` | `rdf_load.py` | Spielt alle RDF-Dateien aus `s3://silver/rdf/` in Oxigraph ein | Sekunden |

Empfohlene Reihenfolge: `check` → `bronze-upload` → `silver-tables` → `ingest-vector` → `ingest-graph`.

## ingest.py im Detail

```
ingest.py {vector|graph|all} [--cases N] [--case NR ...] [--parallel N] [--force]
```

| Option | Bedeutung |
|---|---|
| `--cases N` | nur die ersten N Vorgänge (alphabetisch) – für Übungen |
| `--case NR` | nur diese Vorgangsnummer, mehrfach möglich |
| `--parallel N` | gleichzeitige LLM-Anfragen beim Graph-Schritt (Standard 2) |
| `--force` | Extraktions-Cache ignorieren und neu rechnen |

Beispiele:

```bash
docker compose run --rm ingest-vector
docker compose run --rm ingest-graph --cases 5 --parallel 2
docker compose run --rm ingest-graph --case AC-2016-177811 --force
```

**Schritt `vector`**
- Chunking an Absätzen, höchstens 1.200 Zeichen je Chunk
- Jeder Chunk beginnt mit `[Vorgang <Nr> · <Dokumenttyp>]`, damit er allein verständlich ist
- Chunk-IDs sind fest (`<Schlüssel>#<n>`); ein erneuter Lauf aktualisiert, statt zu verdoppeln
- Danach wird ein Volltextindex (BM25, Sprache Deutsch) auf `text` angelegt – genutzt von der Volltext- und hybriden Suche des Haystack-RAG-Agenten

**Schritt `graph`**
1. Ein LLM-Aufruf je Dokument (Thinking aus, JSON-Ausgabe, bis zu drei Versuche). Es gibt
   bewusst **keine Ontologie**: Typen und Beziehungsnamen wählt das Modell frei.
2. Jedes Ergebnis wird als JSON unter `s3://silver/graph/extraction/` gespeichert. Ein
   abgebrochener Lauf setzt dort wieder an; fertige Dokumente werden nicht neu gerechnet.
3. Der Graph wird bei jedem Lauf aus **allen** gespeicherten Extraktionen neu gebaut:
   Knoten `Document`, `Entity`; Kanten `MENTIONS` (Document → Entity) und `RELATED_TO`
   (Entity → Entity, mit Beziehung, Beleg und Dokument).
4. Upload nach `s3://silver/graph/knowledge.lbug`, Entitäten eingebettet nach
   `s3://silver/lancedb/entities`.
5. `s3://silver/graph/manifest.json` enthält Kennzahlen, u. a. wie viele Namen mit mehreren
   Typen vorkommen – der messbare Befund „ohne Ontologie inkonsistent“.

Lange Läufe auf dem Mac nur am Netzteil; den Ruhezustand verhindern mit
`caffeinate -dims docker compose run --rm ingest-graph`.

## Konfiguration

Alle Jobs lesen ihre Einstellungen aus `block3/.env`, die `docker-compose.yml` per `env_file`
in den Container gibt. Standardwerte im Code gibt es nicht; fehlt eine Variable, bricht der Job ab.

| Variable | Bedeutung |
|---|---|
| `LLM_BASE_URL` | OpenAI-kompatibler Endpunkt des LLM (Ollama; oMLX: Port 8000) |
| `EMBED_BASE_URL` | OpenAI-kompatibler Endpunkt des Embedding-Modells – darf eine andere Engine sein als das LLM |
| `LLM_MODEL` | Modell für die Extraktion |
| `EMBED_MODEL` | Embedding-Modell – muss samt `EMBED_BASE_URL` mit dem der Agenten übereinstimmen |
| `S3_ENDPOINT`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION` | RustFS im Compose-Netz |
| `BRONZE_BUCKET` / `SILVER_BUCKET` | Bucket-Namen |
| `OXIGRAPH_URL`, `CUBE_URL` | Dienste für `check` und `rdf-load` |

## Dateien

| Datei | Inhalt |
|---|---|
| `common.py` | S3-Client (Path-Style für RustFS), Buckets anlegen, Schlüssel seitenweise auflisten |
| `Dockerfile` | Python 3.12; installiert die DuckDB-Erweiterung `httpfs` schon beim Build |
| `requirements.txt` | feste Versionen |

Nach Änderungen an den Skripten neu bauen: `docker compose build check` (alle Jobs nutzen dasselbe Image).
