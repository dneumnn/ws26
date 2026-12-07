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
| `silber-tabellen` | `silber_tabellen.py` | Wandelt die Delikterfassung von CSV in Parquet um (DuckDB) → `s3://silver/delikterfassung/` | Sekunden |
| `ingest-vektor` | `ingest.py vektor` | Zerlegt die Akten in Chunks, bettet sie ein → `s3://silver/lancedb/chunks` | Minuten |
| `ingest-graph` | `ingest.py graph` | Extrahiert Entitäten und Beziehungen per LLM, baut den Property-Graphen → `s3://silver/graph/` | Stunden (Vollauf) |
| `rdf-load` | `rdf_load.py` | Spielt alle RDF-Dateien aus `s3://silver/rdf/` in Oxigraph ein | Sekunden |

Empfohlene Reihenfolge: `check` → `bronze-upload` → `silber-tabellen` → `ingest-vektor` → `ingest-graph`.

## ingest.py im Detail

```
ingest.py {vektor|graph|alle} [--vorgaenge N] [--vorgang NR ...] [--parallel N] [--neu]
```

| Option | Bedeutung |
|---|---|
| `--vorgaenge N` | nur die ersten N Vorgänge (alphabetisch) – für Übungen |
| `--vorgang NR` | nur diese Vorgangsnummer, mehrfach möglich |
| `--parallel N` | gleichzeitige LLM-Anfragen beim Graph-Schritt (Standard 2) |
| `--neu` | Extraktions-Cache ignorieren und neu rechnen |

Beispiele:

```bash
docker compose run --rm ingest-vektor
docker compose run --rm ingest-graph --vorgaenge 5 --parallel 2
docker compose run --rm ingest-graph --vorgang AC-2016-177811 --neu
```

**Schritt `vektor`**
- Chunking an Absätzen, höchstens 1.200 Zeichen je Chunk
- Jeder Chunk beginnt mit `[Vorgang <Nr> · <Dokumenttyp>]`, damit er allein verständlich ist
- Chunk-IDs sind fest (`<Schlüssel>#<n>`); ein erneuter Lauf aktualisiert, statt zu verdoppeln

**Schritt `graph`**
1. Ein LLM-Aufruf je Dokument (Thinking aus, JSON-Ausgabe, bis zu drei Versuche). Es gibt
   bewusst **keine Ontologie**: Typen und Beziehungsnamen wählt das Modell frei.
2. Jedes Ergebnis wird als JSON unter `s3://silver/graph/extraction/` gespeichert. Ein
   abgebrochener Lauf setzt dort wieder an; fertige Dokumente werden nicht neu gerechnet.
3. Der Graph wird bei jedem Lauf aus **allen** gespeicherten Extraktionen neu gebaut:
   Knoten `Dokument`, `Entity`; Kanten `ERWAEHNT` (Dokument → Entity) und `RELATED_TO`
   (Entity → Entity, mit Beziehung, Beleg und Dokument).
4. Upload nach `s3://silver/graph/knowledge.lbug`, Entitäten eingebettet nach
   `s3://silver/lancedb/entities`.
5. `s3://silver/graph/manifest.json` enthält Kennzahlen, u. a. wie viele Namen mit mehreren
   Typen vorkommen – der messbare Befund „ohne Ontologie inkonsistent“.

Lange Läufe auf dem Mac nur am Netzteil; den Ruhezustand verhindern mit
`caffeinate -dims docker compose run --rm ingest-graph`.

## Konfiguration

Alle Jobs lesen ihre Einstellungen aus Umgebungsvariablen, die `docker-compose.yml` aus `.env` setzt:

| Variable | Standard | Bedeutung |
|---|---|---|
| `LLM_BASE_URL` | `http://host.docker.internal:11434/v1` | OpenAI-kompatibler Endpunkt (Ollama; oMLX: Port 8000) |
| `LLM_MODEL` | `qwen3.5:4b` | Modell für die Extraktion |
| `EMBED_MODEL` | `bge-m3` | Embedding-Modell – muss mit dem des Agenten übereinstimmen |
| `S3_ENDPOINT` | `http://rustfs:9000` | RustFS im Compose-Netz |
| `BRONZE_BUCKET` / `SILVER_BUCKET` | `bronze` / `silver` | Bucket-Namen |

## Dateien

| Datei | Inhalt |
|---|---|
| `gemeinsam.py` | S3-Client (Path-Style für RustFS), Buckets anlegen, Schlüssel seitenweise auflisten |
| `Dockerfile` | Python 3.12; installiert die DuckDB-Erweiterung `httpfs` schon beim Build |
| `requirements.txt` | feste Versionen |

Nach Änderungen an den Skripten neu bauen: `docker compose build check` (alle Jobs nutzen dasselbe Image).
