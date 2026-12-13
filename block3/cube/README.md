# cube – Semantic Layer über der Delikterfassung

Cube liest die Parquet-Dateien aus `s3://silver/delikterfassung/` über DuckDB und stellt sie als
fachliches Modell mit Kennzahlen und Dimensionen bereit. Der Container mountet dieses Verzeichnis
nach `/cube/conf`; Änderungen an den YAML-Dateien greifen im Dev-Modus ohne Neustart.

Voraussetzung: Der Job `silver-tables` ist gelaufen.

## Aufruf

```bash
docker compose up -d cube        # aus block3/
```

| Zugang | Adresse | Zweck |
|---|---|---|
| Playground | http://localhost:4000 | Abfragen zusammenklicken, erzeugtes SQL ansehen |
| REST-API | http://localhost:4000/cubejs-api/v1/load | genutzt vom Cube-Agenten |
| SQL-API | `psql -h localhost -p 15432 -U cube` (Passwort `cube`) | Postgres-Protokoll, z. B. für DBeaver |

## Modell

```mermaid
erDiagram
  vorgang ||--o{ beteiligung : ""
  beteiligung }o--|| person : ""
  vorgang }o--|| beamter : "sachbearbeiter_id"
  vorgang ||--o{ fahrzeug : ""
  vorgang ||--o{ diebesgut : ""
  vorgang ||--o{ beweismittel : ""
```

**Cubes** (`model/cubes/`, eine Datei je CSV-Tabelle) beschreiben die Daten vollständig.
`vorgang` steht in der Mitte; alle Joins gehen von dort nach außen, damit es keine
mehrdeutigen Wege gibt. Tabellen ohne einfachen Schlüssel haben einen zusammengesetzten
Schlüssel (`schluessel`). Jede Spalte trägt eine `description` mit den erlaubten Werten aus
`daten/bronze/delikterfassung/schnittstelle.md` – diese Beschreibungen liest der Agent.

| Cube | Wichtige Kennzahlen |
|---|---|
| `vorgang` | `anzahl`, `anzahl_aufgeklaert`, `aufklaerungsquote`, `anzahl_versuch`, `schaden_summe`, `schaden_durchschnitt` |
| `beteiligung` | `anzahl`, `anzahl_personen`, `anzahl_vorgaenge` |
| `person`, `beamter`, `beweismittel` | `anzahl` |
| `fahrzeug` | `anzahl`, `anzahl_vorgaenge` |
| `diebesgut` | `anzahl`, `wert_summe` |

**Views** (`model/views/ermittlung.yml`) legen fest, was nach außen sichtbar ist. Der Cube-Agent
sieht nur sie.

| View | Pfad | Typische Frage |
|---|---|---|
| `vorgaenge` | vorgang + Name des Sachbearbeiters | Wie viele Taten je Delikt und Jahr? Aufklärungsquote? |
| `beteiligte` | vorgang → beteiligung → person | Welche Person ist in mehreren Vorgängen tatverdächtig? |
| `fahrzeuge` | vorgang → fahrzeug | Welche Kennzeichen kommen mehrfach vor? |
| `sachen` | vorgang → diebesgut | Welcher Schaden je Kategorie? |
| `spuren` | vorgang → beweismittel | Welche Spurenarten bei unaufgeklärten Taten? |

Je View gibt es genau einen 1:n-Pfad, damit Fahrzeuge, Gegenstände und Personen desselben
Vorgangs kein Kreuzprodukt bilden. Geburtsdatum, Adresse und Telefon von Personen sind in keiner
View freigegeben (Datensparsamkeit).

## Probe

Im Playground die View `fahrzeuge` wählen, Dimension `fahrzeug_kennzeichen`, Kennzahl
`fahrzeug_anzahl_vorgaenge`, Filter `fahrzeug_anzahl_vorgaenge > 1` → 14 Kennzeichen.
Ein Teil davon sind Serien aus demselben Ursprungsfall, nicht neue Querverbindungen –
das unterscheiden erst die Akten.

## Umgebung

Die Verbindung zu RustFS steht in `block3/.env` in den Variablen `CUBEJS_DB_DUCKDB_S3_*`
(Endpunkt `rustfs:9000`, Path-Style, ohne SSL); `docker-compose.yml` gibt sie per `env_file` an
Cube. Endpunkt und Schlüssel müssen zu `S3_ENDPOINT` und `AWS_*` passen. API-Secret und
SQL-Zugang kommen aus `CUBE_API_SECRET`, `CUBE_SQL_USER` und `CUBE_SQL_PASSWORD`. Der Bucket-Name
`silver` steht fest in den `sql`-Zeilen der Cubes; wer `SILVER_BUCKET` ändert, muss ihn dort
mitändern.
