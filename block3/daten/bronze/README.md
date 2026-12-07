# Datenbasis „Mini-Palantir“ – Bronze-Layer

Synthetische Polizeidaten zu Eigentumsdelikten für die Lehrveranstaltung *Intelligente Informationssysteme*
(HSRT, WS 2026/27, Tag 3). Die Daten liegen so vor, wie sie aus zwei Quellsystemen einer fiktiven Polizei
„angeliefert“ würden: unbearbeitet, ohne Typisierung, ohne Bereinigung. Den Silber- und Gold-Layer bauen Sie selbst.

> **Alle Personen, Anschriften, Telefonnummern, Kennzeichen, Vorgangs- und Asservatennummern sind frei erfunden.**
> Ähnlichkeiten mit realen Personen sind zufällig.

## Inhalt

```
bronze/
├── README.md
├── akten/                         Ermittlungsakten (Freitext), ein Ordner je Vorgang
│   └── <vorgangsnummer>/
│       ├── 01_strafanzeige.txt
│       ├── 02_tatortbefund.txt
│       ├── 03_vernehmung_1.txt    0–2 Vernehmungen je Akte
│       ├── 03_vernehmung_2.txt
│       ├── 04_ermittlungsbericht.txt
│       └── 05_beweismittelverzeichnis.txt
└── delikterfassung/               strukturierter Export aus dem Vorgangsbearbeitungssystem
    ├── schnittstelle.md           Schnittstellenbeschreibung: Spalten, Schlüssel, Wertelisten
    ├── vorgang.csv
    ├── beteiligung.csv
    ├── person.csv
    ├── beamter.csv
    ├── fahrzeug.csv
    ├── diebesgut.csv
    └── beweismittel.csv
```

| Quelle | Umfang |
|---|---|
| Ermittlungsakten | 267 Vorgänge, 1.446 Dokumente, Tatjahre 1990–2024 |
| Delikterfassung | 297 Vorgänge in 7 Tabellen |

## Die zwei Quellen

### Ermittlungsakten (`akten/`)

Unstrukturierte Textdokumente im Behördenstil, ein Ordner je Vorgang. Der Ordnername ist die Vorgangsnummer.

| Dokument | Inhalt |
|---|---|
| Strafanzeige | Anzeigenaufnahme: Tatzeit, Tatort, Schilderung der anzeigenden Person, Schaden |
| Tatortbefund | Spurensicherung: Lage, Zugang, gesicherte Spuren (noch nicht ausgewertet) |
| Vernehmung | Protokoll der Vernehmung von Geschädigten oder Zeugen |
| Ermittlungsbericht | Abschluss der Ermittlungen: Ergebnis, ggf. Tatverdächtige, Abgabe an die Staatsanwaltschaft |
| Beweismittelverzeichnis | Liste der Asservate (`Asservatennummer \| Art \| Beschreibung`) |

**Wichtig:** Jedes Dokument gibt nur den Kenntnisstand zu seinem eigenen Datum wieder. Eine Strafanzeige richtet
sich gegen Unbekannt, auch wenn der Ermittlungsbericht später Tatverdächtige nennt. Ein Teil der Taten ist
nicht aufgeklärt; dort endet die Akte mit der Einstellung des Verfahrens.

### Delikterfassung (`delikterfassung/`)

Strukturierter Export als CSV:

- Trennzeichen Komma, Textbegrenzer `"`, Kodierung UTF-8, erste Zeile = Spaltennamen
- Datum `JJJJ-MM-TT`, Zeitpunkt `JJJJ-MM-TTThh:mm` (ISO 8601)
- Wahrheitswerte `true` / `false`; ein leeres Feld bedeutet „nicht erfasst“
- Beträge in Euro mit Dezimalpunkt

Spalten, Schlüssel und Wertelisten beschreibt [`delikterfassung/schnittstelle.md`](delikterfassung/schnittstelle.md).
Kurz das Datenmodell:

```mermaid
erDiagram
    vorgang ||--o{ beteiligung : "vorgangsnummer"
    person ||--o{ beteiligung : "person_id"
    beamter ||--o{ vorgang : "sachbearbeiter_id"
    vorgang ||--o{ fahrzeug : "vorgangsnummer"
    vorgang ||--o{ diebesgut : "vorgangsnummer"
    vorgang ||--o{ beweismittel : "vorgangsnummer"
```

## Wie die Quellen zusammenhängen

- Die **Vorgangsnummer** verbindet beide Quellen: `vorgang.csv` ↔ `akten/<vorgangsnummer>/`.
- Die **Asservatennummer** verbindet `beweismittel.csv` mit dem Beweismittelverzeichnis und den Texten der Akte.
- Die Delikterfassung enthält **mehr Vorgänge als es Akten gibt**: Zu Begleitdelikten (Delikt `sonstiges`, z. B.
  Betrug oder Körperverletzung) gibt es nur den Eintrag in der Delikterfassung, keine Akte.
- Die beiden Quellen ergänzen sich: Manche Information steht nur in den Tabellen, manche nur im Freitext der Akten.
  Zusammenhänge zwischen verschiedenen Vorgängen sind nirgends ausdrücklich vermerkt – sie zu finden ist Teil der
  Aufgaben.

## Herkunft und Lizenz

Die Fälle sind aus veröffentlichten Strafurteilen deutscher Gerichte abgeleitet, die über
[Open Legal Data](https://openlegaldata.io) bereitgestellt werden. Aus jedem Urteil wurde ausschließlich die Sicht
der Polizei *vor* dem Prozess rekonstruiert. Namen, Orte, Zeiten, Nummern und weitere Details wurden synthetisch
ergänzt oder ersetzt, die Akten mit einem lokalen Sprachmodell formuliert. Die Urteile selbst sind nicht Teil
dieses Repositorys.

Enthält Informationen aus Open Legal Data, die unter der
[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/) verfügbar sind.
Diese Datenbasis wird ebenfalls unter der ODbL 1.0 bereitgestellt.

**Bitte beachten:** Die Daten dienen ausschließlich der Lehre. Für die Aufgaben arbeiten Sie nur mit den Daten in
diesem Repository – suchen Sie nicht nach den zugrunde liegenden Urteilen. Die Daten enthalten keine Aussagen über
reale Personen und eignen sich nicht als Grundlage für Aussagen über reale Kriminalität (die Anteile aufgeklärter
und unaufgeklärter Taten sind didaktisch gewählt, nicht statistisch).
