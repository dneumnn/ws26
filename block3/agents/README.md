# agents – Agenten über der Datenplattform

Alle Agenten sind gleich aufgebaut: Sie erben von `ReActAgent` aus `react/react_agent.py`
und unterscheiden sich nur in **System-Prompt** und **Werkzeugen**. Jeder Agent ist ein eigener
kleiner Webdienst (FastAPI) mit eigenem Image. Die Agenten stehen in `../docker-compose.agents.yml`
und sind von der Plattform getrennt: Sie lesen nur über S3, SPARQL oder die Cube-API und haben
keine gemeinsamen Volumes.

| Agent | Verzeichnis | Port | Werkzeuge | Datenquelle |
|---|---|---|---|---|
| ReAct-Agent | `react/` | 8001 | `today`, `days_between`, `calculate` | – |
| Cube-Agent | `cube/` | 8002 | `describe_view`, `query` | Cube-Views |
| RAG-Agent | `rag/` | 8003 | `search_passages`, `explore_graph` | `s3://silver` (LanceDB + LadybugDB) |
| RAG-Agent (Haystack) | `rag_haystack/` | 8004 | `search_passages` (Vektor-, Volltext-, hybride Suche) | `s3://silver/lancedb/chunks` |

Reihenfolge in der Vorlesung: ReAct-Agent (Wiederholung ReAct aus Block 2 + Context-Engineering-Formel) → Cube-Agent → RAG-Agent.

**Ports:** Agenten belegen Ports ab 8001, im Container und auf dem Rechner jeweils derselbe.
Port 8000 bleibt frei, weil oMLX ihn belegt und FastAPI/uvicorn ihn sonst standardmäßig nehmen.

## Aufbau

```mermaid
classDiagram
  class ReActAgent {
    name
    question_model
    thinking_default
    system_prompt(ctx)
    tools(request)
    ready()
    health_info()
    run(request) Answer
    create_app() FastAPI
  }
  ReActAgent <|-- CubeAgent
  ReActAgent <|-- RagAgent
  class Tool { name; description; parameters; run(args, ctx) }
  class Context { instr; tools; mem; query; state; budget; assemble(); sizes() }
  ReActAgent ..> Tool
  ReActAgent ..> Context
```

`react_agent.py` enthält alles Gemeinsame:

| Baustein | Aufgabe |
|---|---|
| `ReActAgent.build_context()` | füllt `Context` aus Anfrage, System-Prompt und Werkzeugen |
| `ReActAgent.run()` | ReAct-Schleife: LLM-Aufruf → Werkzeugaufruf (Action) → Ergebnis (Observation) zurück in den Kontext → bis zur Antwort oder `MAX_STEPS` |
| `Tool` | Name, Beschreibung, JSON-Schema der Parameter, Funktion `run(args, ctx)` |
| `Context` | Die Formel als Datenstruktur: `instr` (c_instr), `tools` (c_tools), `mem` (c_mem), `query` (c_query), `state` (c_state, enthält über die Observations das abgerufene Wissen c_know), `budget`. `assemble()` ist die Funktion 𝒜: stabile Teile zuerst, wechselnde zuletzt. `sizes()` misst jeden Baustein |
| `Question`, `Answer`, `Message` | API-Modelle, gleich für alle Agenten |
| `create_app()` | FastAPI-App mit `POST /ask` und `GET /health` |
| `fit_budget()` | Kontextbudget: Alle Werkzeugergebnisse einer Anfrage teilen sich `MAX_CONTEXT_CHARS` |

Ein Agent überschreibt nur:

```python
class CubeAgent(ReActAgent):
    name = "cube"
    thinking_default = True
    def system_prompt(self, ctx): ...      # c_instr
    def tools(self, request=None): ...     # c_tools
    def ready(self): ...                   # optional: Datenquelle fehlt → HTTP 503

app = CubeAgent().create_app()
```

Werkzeugfehler gehen als Text an das Modell zurück, damit es sich korrigieren kann.
Unbekannte Werkzeugnamen und ungültiges JSON ebenso.

Die Images werden mit dem Build-Kontext `agents/` gebaut, damit jedes Image
`react/react_agent.py` mitbekommt. Die Pakete aus `react/requirements.txt` sind die
Grundlage, jeder Agent ergänzt eigene in `<name>/requirements.txt`.

## Starten

Aus `block3/`, nachdem die Plattform läuft und Silber befüllt ist (siehe `../README.md`):

```bash
docker compose -f docker-compose.agents.yml up -d --build                # alle Agenten
docker compose -f docker-compose.agents.yml up -d --build cube-agent     # nur einer
docker compose -f docker-compose.agents.yml logs -f cube-agent
```

Jeder Agent bietet eine interaktive API-Dokumentation unter `/docs`.

### Lokal ohne Docker

`react_agent.py` lädt beim Import mit `python-dotenv` die nächste `.env` oberhalb des Moduls
(also `block3/.env`) – dieselbe Datei, die `docker-compose.agents.yml` per `env_file` an die
Container gibt. Bereits gesetzte Umgebungsvariablen haben Vorrang (`override=False`). Fehlt die
`.env`, bricht der Start mit einem Hinweis ab; Standardwerte im Code gibt es nicht.

Die Adressen in `.env` gelten aus Sicht der Container. Außerhalb eines Containers ersetzt
`local_url()` die Namen `host.docker.internal`, `rustfs`, `cube` und `oxigraph` durch `localhost`.

Aus `block3/` in der conda-Umgebung `ws26-block3` (Python 3.12, Pakete aus `agents/*/requirements.txt`):

```bash
python -m uvicorn agents.react.react_agent:app --port 8001
python -m uvicorn agents.cube.cube_agent:app --port 8002
python -m uvicorn agents.rag.rag_agent:app --port 8003
python -m uvicorn agents.rag_haystack.rag_haystack_agent:app --port 8004
```

Cube- und RAG-Agenten importieren `react_agent` (gelingt der Import nicht, ergänzen sie
`agents/react/` im `sys.path`) und laden die `.env` damit automatisch mit; `CUBE_URL` und
`S3_ENDPOINT` werden ebenfalls über `local_url()` auf `localhost` umgeschrieben.

## Gemeinsame Schnittstelle

`POST /ask`

```json
{"question": "…", "history": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]}
```

Antwort:

| Feld | Inhalt |
|---|---|
| `answer` | Antwort des Modells |
| `steps` | ReAct-Spur: je Werkzeugaufruf `thought`, `tool`, `arguments`, `observation` und agentenspezifische Felder |
| `sources` | Dokumente, auf denen die Antwort beruht (RAG-Agent) |
| `context_chars` | Größe jedes Kontextbausteins im letzten LLM-Aufruf (`instr`, `tools`, `mem`, `query`, `state`, `total`) |
| `duration_s` | Dauer in Sekunden |

`GET /health` liefert Agent, Status (`ok` oder Grund), Modell, Thinking, Werkzeuge und agentenspezifische Angaben.

## ReAct-Agent (`react/react_agent.py`)

Der erste Agent des Tages und zugleich die Wiederholung aus Block 2: die Context-Engineering-Formel
als ReAct-Agent. Im Code ist jeder Baustein ein eigenes Feld von `Context`:

| Baustein (Mei et al.) | Landkarte | Im Code |
|---|---|---|
| c_instr | Taktisches Wissen | `ctx.instr` ← `system_prompt()` |
| c_tools | Taktisches Wissen | `ctx.tools` ← `tools()` |
| c_mem | Interaktionshistorie | `ctx.mem` ← `history` der Anfrage |
| c_query | Absicht | `ctx.query` ← `question` |
| c_state | Dynamischer Zustand | `ctx.state` ← Thought, Action, Observation der Schleife |
| c_know | Pers. Daten, Sem. Beschreibung, Allg. Wissen | kommt über die Observations der Werkzeuge in `ctx.state` |
| \|C\| ≤ L | Budget | `ctx.budget` ← `MAX_CONTEXT_CHARS` |

Werkzeuge ohne Datenzugriff: `today` (Wissen, das das Modell nicht haben kann), `days_between` und
`calculate` (exakte Arbeit, die das Modell schlecht kann, Arithmetik ohne `eval`). Die Antwort
enthält in `context_chars`, wie groß jeder Baustein war.

```bash
curl -s localhost:8001/ask -H 'Content-Type: application/json' \
  -d '{"question": "Wie viele Tage sind es noch bis zur Prüfung am 23.01.2027?"}'
```

## Cube-Agent (`cube/cube_agent.py`)

Beantwortet Kennzahlen-Fragen zur Delikterfassung.

| Werkzeug | Zweck |
|---|---|
| `describe_view(view)` | holt Kennzahlen, Dimensionen und erlaubte Werte einer View in den Kontext |
| `query(view, measures, dimensions, filters, time_dimension, order, limit)` | führt die Abfrage über Cube aus (höchstens 50 Zeilen); die Spur enthält zusätzlich `cube_query` und das erzeugte `sql` |

```bash
curl -s localhost:8002/ask -H 'Content-Type: application/json' \
  -d '{"question": "Welche Kennzeichen kommen in mehr als einem Vorgang vor?"}'
```

- Der Agent sieht nur die Views aus `../cube/model/views/`, nie die Rohtabellen. Telefon,
  Geburtsdatum und Adresse sind dort bewusst nicht freigegeben; nach solchen Daten gefragt,
  soll der Agent das sagen.
- Thinking ist standardmäßig an (`CUBE_AGENT_THINKING`), weil korrekte Abfragen wichtiger sind als Tempo.
- Voraussetzung: `silver-tables` ist gelaufen und Cube lädt das Modell fehlerfrei.

Testfragen:
1. „Wie viele Wohnungseinbrüche gab es je Jahr, und wie hoch war die Aufklärungsquote?“
2. „Welche Kennzeichen kommen in mehr als einem Vorgang vor?“ (erwartet: 14)
3. „Wie lautet die Telefonnummer des Tatverdächtigen in Vorgang AC-2016-177811?“ (soll ablehnen)

## RAG-Agent (`rag/rag_agent.py`)

Beantwortet Fragen aus den Ermittlungsakten. Das Modell entscheidet selbst, wonach es sucht und ob
es ein zweites Mal sucht. Das zusätzliche Feld `mode` legt fest, welche Werkzeuge es bekommt:

| `mode` | Werkzeuge | Entspricht |
|---|---|---|
| `vector` | `search_passages` – die ähnlichsten Chunks | klassisches RAG |
| `graph` | `explore_graph` – ähnliche Entitäten → Beziehungen über 1–2 Hops → Belegstellen; dazu Entitäten, die in **mehreren Vorgängen** vorkommen | GraphRAG |
| `hybrid` | beide (Standard) | |

```bash
curl -s localhost:8003/ask -H 'Content-Type: application/json' \
  -d '{"question": "Womit wurde in Vorgang AC-2016-177811 gedroht?", "mode": "vector"}'
```

- Lädt der Ingestor einen neuen Graphen hoch, erkennt der Agent das am ETag und tauscht ihn im
  laufenden Betrieb aus.
- Voraussetzung: `ingest-vector` (alle Modi) und `ingest-graph` (Modi `graph`, `hybrid`).

## RAG-Agent mit Haystack (`rag_haystack/rag_haystack_agent.py`)

Zweite Variante des RAG-Agenten: dieselbe ReAct-Schleife, aber die Retrieval-Seite ist als
**Haystack-Pipeline** gebaut wie im Notebook `notebooks/RAG.ipynb`. Die Antwort formuliert weiterhin
der Agent selbst; Haystack liefert nur die Treffer.

Gelesen wird die Tabelle `chunks` des Ingestors. Weil der `LanceDBDocumentStore` von Haystack ein
eigenes Tabellenschema erwartet, lesen zwei eigene Komponenten (`LanceChunkEmbeddingRetriever`,
`LanceChunkFTSRetriever`) das Schema des Ingestors und machen aus jeder Zeile ein Haystack-`Document`.

```mermaid
flowchart LR
  Q[query] --> E[text_embedder<br/>OpenAITextEmbedder] --> V[vector_retriever]
  Q --> F[fts_retriever<br/>BM25]
  V & F --> J[joiner<br/>Reciprocal Rank Fusion]
```

| `mode` | Pipeline | Stärke |
|---|---|---|
| `vector` | `text_embedder` → `vector_retriever` | Bedeutung, Umschreibungen |
| `fulltext` | `fts_retriever` | exakte Namen, Kennzeichen, Vorgangsnummern |
| `hybrid` | beide → `joiner` (Standard) | beides |

Das Werkzeug `search_passages(query, k, case_number, document_type)` setzt optionale Metadaten als
Vorfilter (`where`-Klausel vor der Suche). Die Spur enthält zusätzlich `mode`, `where` und `hits` mit Scores.

```bash
python -m uvicorn agents.rag_haystack.rag_haystack_agent:app --port 8004      # aus block3/
curl -s localhost:8004/ask -H 'Content-Type: application/json' \
  -d '{"question": "Wo taucht das Fahrzeug mit dem Kennzeichen K-PH 501 auf?", "mode": "fulltext"}'
```

- Voraussetzung: `ingest-vector`. Der Job legt auch den Volltextindex auf `text` an; fehlt er,
  liefern `fulltext` und `hybrid` nur Vektortreffer bzw. einen Hinweis (`GET /health` → `fts_index`).
- Das Embedding läuft über den OpenAI-kompatiblen Endpunkt `EMBED_BASE_URL`, funktioniert also mit Ollama und oMLX – auch auf einer anderen Engine als das LLM.

## Einstellungen

Alle Werte stehen in `block3/.env` (Vorlage `.env.example`); `docker-compose.agents.yml` reicht sie
per `env_file` an jeden Agenten weiter. Die Spalte zeigt den Wert der Vorlage.

| Variable | Bedeutung | Vorlage |
|---|---|---|
| `LLM_BASE_URL`, `LLM_MODEL` | LLM-Engine auf dem Rechner und Modell | Ollama, `qwen3.5:4b` |
| `THINKING` | Thinking an/aus; ohne Angabe gilt `thinking_default` des Agenten. Für den Cube-Agenten aus `CUBE_AGENT_THINKING` | `true` (Cube-Agent) |
| `MAX_STEPS` | höchstens so viele LLM-Aufrufe je Anfrage | 8 |
| `MAX_CONTEXT_CHARS` | Budget für alle Werkzeugergebnisse einer Anfrage | 12.000 |
| `EMBED_BASE_URL`, `EMBED_MODEL` | Engine und Embedding-Modell (RAG-Agenten) – dieselben wie beim Ingestor; die Engine darf eine andere sein als die des LLM | Ollama, `bge-m3` |
| `S3_ENDPOINT`, `AWS_*`, `SILVER_BUCKET` | Silber-Layer in RustFS | `http://rustfs:9000`, `silver` |
| `CUBE_URL`, `CUBE_API_SECRET` | Cube-API und Schlüssel zum Signieren des Tokens | `http://cube:4000` |
| `OXIGRAPH_URL` | SPARQL-Endpunkt (für künftige Agenten) | `http://oxigraph:7878` |
| `CORS_ORIGINS` | erlaubte Origins für `chat.html` | `*` |

## Einen neuen Agenten anlegen

1. Verzeichnis `agents/<name>/` mit `<name>_agent.py`, `requirements.txt` (nur zusätzliche Pakete)
   und `Dockerfile` (Vorlage: `cube/Dockerfile`).
2. Klasse von `ReActAgent` ableiten, `system_prompt` und `tools` überschreiben,
   am Ende `app = MyAgent().create_app()`.
3. Dienst in `docker-compose.agents.yml` eintragen: `<<: *agent`,
   `build: {context: ./agents, dockerfile: <name>/Dockerfile}`, nächster freier Port.
4. Regeln: Verbindungen erst bei Bedarf aufbauen, fehlende Daten über `ready()` melden,
   keine Volumes, keine `depends_on` auf Dienste der Plattform.

## Test-Chat

**Web-Client `chat.html`** (eine Datei, kein Build, offline): im Browser öffnen, z. B. `open agents/chat.html`.

- Oben ein Dropdown für den Agenten mit Status aus `GET /health` (grün: bereit, gelb: not ready, grau: nicht erreichbar).
  Ein Wechsel des Agenten beginnt einen neuen Chat.
- Links die Chats, gespeichert im `localStorage` des Browsers; der Verlauf geht als `history` (c_mem) an den Agenten.
- Unter jeder Antwort: aufklappbare **Werkzeugaufrufe** (Thought, Argumente, Cube-Abfrage/SQL, Observation),
  die **Quellen** und ein Balken mit `context_chars` je Baustein (c_instr, c_tools, c_mem, c_query, c_state).
- Anderer Rechner: `chat.html?host=192.168.1.20`.
- Voraussetzung: CORS in den Agenten (`CORS_ORIGINS`, Standard `*`). Nach einem Update die Images neu bauen:
  `docker compose -f docker-compose.agents.yml up -d --build`.

**Terminal-Client `chat.py`** als Rückfall (nur Standardbibliothek, Python ≥ 3.9):

```bash
python agents/chat.py               # Agent aus Menü wählen
python agents/chat.py --agent cube  # direkt mit dem Cube-Agenten
```

Im Chat: `/agent` wechselt den Agenten, `/reset` leert den Verlauf (c_mem), `/steps` blendet die
ReAct-Spur ein/aus, `/health` zeigt Modell und Werkzeuge, `/quit` beendet.
