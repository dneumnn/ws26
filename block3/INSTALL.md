# Installationsanleitung Block 3 – Mini-Palantir

IIS · WS 2026/27 · **bitte vor dem 12.12.2026 erledigen**

Am Ende läuft auf deinem Rechner eine kleine Datenplattform (Objektspeicher, Graph-Datenbank,
Semantic Layer) in Docker, dazu ein lokales Sprachmodell. Der Verbindungstest meldet **5/5**.
Schick einen Screenshot dieser Ausgabe als Nachweis.

Plane etwa eine Stunde ein. Die meiste Zeit geht für Downloads drauf – bitte nicht im WLAN der
Hochschule am Vorlesungstag.

## Überblick

```mermaid
flowchart LR
  subgraph Rechner
    O[Ollama<br/>qwen3.5:4b, bge-m3]
    subgraph Docker
      R[RustFS<br/>S3-Speicher]
      X[Oxigraph<br/>RDF]
      C[Cube<br/>Semantic Layer]
      J[Jobs<br/>check, upload, …]
    end
  end
  J --> R & X & C
  J -.->|"host.docker.internal"| O
```

Das Sprachmodell läuft **nicht** in Docker, sondern direkt auf dem Rechner, damit es die
Grafikkarte bzw. den Apple-Chip nutzen kann.

## Schritt 1 · Docker installieren

### macOS (Apple Silicon oder Intel)

Wir verwenden **Colima** – eine schlanke, freie Docker-Laufzeit ohne Docker Desktop.

```bash
brew install colima docker docker-compose
```

Damit der Befehl `docker compose` (mit Leerzeichen) funktioniert, das Compose-Plugin bekannt machen.
Homebrew zeigt dazu nach der Installation einen Hinweis; im Kern muss in `~/.docker/config.json` stehen:

```json
{
  "cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"]
}
```

(Auf Intel-Macs lautet der Pfad `/usr/local/lib/docker/cli-plugins`.)

Colima mit genug Speicher starten:

```bash
colima start --cpu 4 --memory 6
docker compose version          # muss eine Version ausgeben
```

Bei 8 GB Arbeitsspeicher im Rechner `--memory 4` verwenden.
Colima muss nach jedem Neustart des Rechners wieder gestartet werden (`colima start`).

Alternativ geht auch **Docker Desktop**; dann entfällt dieser Schritt bis auf die Installation.

### Windows 10/11

Colima gibt es für Windows nicht. Stattdessen:

1. **WSL 2** aktivieren (PowerShell als Administrator): `wsl --install`, danach neu starten.
2. **Docker Desktop** installieren (docker.com) und in den Einstellungen „Use the WSL 2 based engine“ aktivieren.
3. Prüfen in PowerShell: `docker compose version`

Docker Desktop ist für Studium und private Nutzung kostenlos.

### Linux

Docker Engine und das Compose-Plugin über die Paketverwaltung installieren
(Anleitung auf docs.docker.com, „Install Docker Engine“).

## Schritt 2 · Ollama und Modelle

Ollama von **ollama.com** installieren und starten. Dann die beiden Modelle laden:

```bash
ollama pull qwen3.5:4b      # Sprachmodell
ollama pull bge-m3          # Embedding-Modell für die Suche
ollama list                 # beide müssen erscheinen
```

Wer oMLX verwendet oder LLM und Embeddings auf verschiedene Engines verteilt, trägt das später in
`.env` ein (`LLM_BASE_URL` bzw. `EMBED_BASE_URL`, Schritt 3).

**Nur Linux:** Ollama lauscht standardmäßig nur auf `localhost`. Damit die Container es erreichen,
`OLLAMA_HOST=0.0.0.0` setzen (z. B. per `systemctl edit ollama`) und Ollama neu starten.

## Schritt 3 · Kursmaterial holen

```bash
git clone <URL des Kurs-Repositorys> block3
cd block3
```

Diese Dateien und Ordner müssen vorhanden sein:

```
block3/
├── README.md
├── INSTALL.md
├── docker-compose.yml
├── .env.example
├── cube/                  Modell für den Semantic Layer
├── ingestor/              Jobs der Datenplattform
└── daten/bronze/
    ├── README.md
    ├── akten/             267 Ordner mit Ermittlungsakten
    └── delikterfassung/   7 CSV-Dateien + schnittstelle.md
```

Dann die Einstellungen anlegen – **dieser Schritt ist Pflicht**, ohne `.env` startet nichts:

```bash
cp .env.example .env
```

Alle Einstellungen (LLM-Engine, Modellnamen, Zugangsdaten, Adressen) stehen nur in dieser Datei.
Für Ollama mit `qwen3.5:4b` und `bge-m3` passt die Vorlage unverändert; für andere Modelle oder
oMLX die Werte in `.env` anpassen.

## Schritt 4 · Datenplattform starten

Im Ordner `block3`:

```bash
docker compose up -d --build
```

Der erste Start lädt mehrere Images und baut das Image für die Jobs; das dauert einige Minuten.
Danach prüfen:

```bash
docker compose ps
```

`mp-rustfs`, `mp-oxigraph` und `mp-cube` müssen den Status `running` (RustFS: `healthy`) haben.

## Schritt 5 · Verbindungstest

```bash
docker compose run --rm check
```

Erwartete Ausgabe (die Antwort des Modells kann abweichen):

```
OK      S3 (RustFS): Buckets (noch keine – bronze-upload ausführen)
OK      LLM: qwen3.5:4b → 'bereit'
OK      Embeddings: bge-m3 → Dimension 1024
OK      Oxigraph: 0 Tripel in benannten Graphen
OK      Cube: HTTP 200

5/5 Prüfungen bestanden.
```

**Screenshot dieser Ausgabe abgeben.**

## Schritt 6 · Daten laden

```bash
docker compose run --rm bronze-upload      # Akten und CSV nach S3 (Bucket bronze)
docker compose run --rm silver-tables    # CSV → Parquet (Bucket silver)
```

Kontrolle im Browser: **http://localhost:9001** (RustFS-Konsole, Benutzer und Passwort `rustfsadmin`).
Im Bucket `silver` muss der Ordner `delikterfassung/` mit sieben `.parquet`-Dateien liegen.

Weitere Schritte (Vektorindex, Graph, Agenten) machen wir gemeinsam am Vorlesungstag.

## Adressen

| Dienst | Adresse |
|---|---|
| RustFS-Konsole | http://localhost:9001 |
| Oxigraph (SPARQL) | http://localhost:7878 |
| Cube Playground | http://localhost:4000 |

## Wenn etwas nicht klappt

| Meldung | Ursache und Lösung |
|---|---|
| `Cannot connect to the Docker daemon` | Docker läuft nicht: `colima start` bzw. Docker Desktop starten |
| `docker: 'compose' is not a docker command` | Compose-Plugin nicht gefunden: `cliPluginsExtraDirs` in `~/.docker/config.json` (Schritt 1) |
| `port is already allocated` (9000, 4000, 7878) | Ein anderes Programm belegt den Port. Programm beenden oder in `docker-compose.yml` den linken Port ändern, z. B. `"19000:9000"` |
| `FEHLER LLM: … Connection refused` | Ollama läuft nicht oder (Linux) lauscht nur auf localhost |
| `FEHLER LLM: … model … not found` | `ollama pull qwen3.5:4b` |
| `FEHLER Embeddings` | `ollama pull bge-m3` |
| `FEHLER Cube` direkt nach dem Start | 30 Sekunden warten und `check` wiederholen |
| Playground: „Model files not found“ | Cube wurde gestartet, bevor der Ordner `cube/` da war: `docker compose up -d --force-recreate cube` |
| Container werden beendet, Rechner sehr langsam | zu wenig Speicher für Colima: `colima stop`, dann `colima start --cpu 4 --memory 6` |
| `Keine CSV unter s3://bronze/…` bei `silver-tables` | zuerst `bronze-upload` ausführen |
| `env file … .env not found` oder `… set in .env` | `.env` fehlt oder ist unvollständig: `cp .env.example .env` (Schritt 3) |

## Beenden und aufräumen

```bash
docker compose down          # stoppt alles, Daten bleiben erhalten
colima stop                  # nur macOS
docker compose down -v       # löscht zusätzlich alle Daten in S3 und Oxigraph
```
