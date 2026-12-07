# Schnittstellenbeschreibung Delikterfassung

Export aus dem Vorgangsbearbeitungssystem. Alle Personen, Orte, Kennzeichen und Nummern sind fiktiv.

- Format: CSV, Trennzeichen Komma, Textbegrenzer doppeltes Anführungszeichen, Kodierung UTF-8, Zeilenende LF
- Erste Zeile: Spaltennamen
- Datum: `JJJJ-MM-TT`, Zeitpunkt: `JJJJ-MM-TTThh:mm` (ISO 8601, Ortszeit)
- Wahrheitswerte: `true` / `false`; leeres Feld = nicht erfasst
- Beträge: Euro, Dezimalpunkt

Zu jedem Vorgang mit Eigentumsdelikt liegt die Ermittlungsakte unter `bronze/akten/<vorgangsnummer>/`.

## vorgang.csv (297 Zeilen)

Ein Vorgang je Tat. Schlüssel: vorgangsnummer. Zu Vorgängen mit Eigentumsdelikt gibt es eine Akte unter bronze/akten/<vorgangsnummer>/.

| Spalte | Bedeutung |
|---|---|
| `vorgangsnummer` | Schlüssel; <Kfz-Kürzel der Region>-<Jahr der Anzeige>-<Nummer> |
| `dienststelle` | aufnehmende Polizeibehörde |
| `delikt` | Grunddelikt (Werteliste) |
| `versuch` | true = Versuch |
| `gewalt_drohung` | Gewalt/Drohung gegen Personen (Werteliste) |
| `bewaffnet` | true = Täter führte Waffe oder gefährliches Werkzeug mit |
| `bandenmaessig` | true = bandenmäßige Begehung; leer, wenn die Tat unaufgeklärt ist |
| `tatzeit_von` | ISO 8601, Ortszeit |
| `tatzeit_bis` | ISO 8601, Ortszeit |
| `meldezeit` | Eingang der Anzeige, ISO 8601 |
| `tatort_art` | Tatörtlichkeit (Werteliste) |
| `tatort_gemeinde` | Gemeinde bzw. Stadtteil |
| `tatort_strasse` | Straße und Hausnummer |
| `tatort_beschreibung` | Freitext zur Örtlichkeit |
| `tatmittel` | Freitext, mehrere Einträge durch "; " getrennt |
| `schaden_eur` | Gesamtschaden in Euro, Dezimalpunkt; leer = nicht beziffert |
| `sachverhalt` | Kurzsachverhalt, Freitext |
| `sachbearbeiter_id` | Fremdschlüssel auf beamter.beamter_id |
| `sachbearbeiter_dienstgrad` | Dienstgrad des Sachbearbeiters zum Zeitpunkt des Vorgangs |
| `status` | Bearbeitungsstand (Werteliste) |
| `aufgeklaert` | true = Tatverdächtige ermittelt |

Wertelisten:

- `delikt`: `besonders_schwerer_diebstahl`, `diebstahl`, `diebstahl_aus_kfz`, `diebstahl_kfz`, `hehlerei`, `raeuberische_erpressung`, `raeuberischer_diebstahl`, `raub`, `sonstiges`, `wohnungseinbruchdiebstahl`
- `gewalt_drohung`: `drohung`, `gewalt`, `gewalt_und_drohung`, `keine`, `waffe_mitgefuehrt`
- `tatort_art`: `bank_tankstelle`, `geschaeft_supermarkt`, `gewerbe_baustelle`, `keller_garage_nebengebaeude`, `kfz`, `oeffentlicher_raum`, `sonstiges`, `wohnung_haus`
- `status`: `abgeschlossen – Abgabe an die Staatsanwaltschaft`, `eingestellt – Täter unbekannt (§ 170 Abs. 2 StPO)`

## beteiligung.csv (1180 Zeilen)

Personen in einem Vorgang, eine Zeile je Person und Rolle. Schlüssel: (vorgangsnummer, person_id, rolle).

| Spalte | Bedeutung |
|---|---|
| `vorgangsnummer` | Fremdschlüssel auf vorgang |
| `person_id` | Fremdschlüssel auf person |
| `rolle` | Rolle im Vorgang (Werteliste) |

Wertelisten:

- `rolle`: `anzeigeerstatter`, `geschaedigter`, `tatverdaechtiger`, `tatverdaechtiger_gehilfe`, `tatverdaechtiger_hehlerei`, `zeuge`

## person.csv (697 Zeilen)

Personenbestand (landesweit eindeutige person_id). Enthält nur Personen mit mindestens einer Beteiligung.

| Spalte | Bedeutung |
|---|---|
| `person_id` | Schlüssel |
| `anrede` |  |
| `vorname` |  |
| `nachname` |  |
| `geschlecht` | m / w |
| `geburtsdatum` | ISO 8601 |
| `telefon` | Mobilfunknummer |
| `wohnort` | Gemeinde |
| `adresse` | Straße, Gemeinde; leer = nicht erfasst |
| `beruf_oder_geschaeft` | nur bei Gewerbetreibenden erfasst |

## beamter.csv (72 Zeilen)

Sachbearbeitende Beamtinnen und Beamte. Schlüssel: beamter_id. Der Dienstgrad steht im Vorgang, weil er sich über die Jahre ändert.

| Spalte | Bedeutung |
|---|---|
| `beamter_id` | Schlüssel |
| `anrede` |  |
| `name` | Vor- und Nachname |
| `dienststelle` | Behörde |

## fahrzeug.csv (138 Zeilen)

Fahrzeuge mit Bezug zu einem Vorgang. Schlüssel: (vorgangsnummer, kennzeichen, rolle).

| Spalte | Bedeutung |
|---|---|
| `vorgangsnummer` | Fremdschlüssel auf vorgang |
| `kennzeichen` | amtliches Kennzeichen |
| `art` | Fahrzeugart (Werteliste) |
| `marke_modell` | leer = unbekannt |
| `farbe` | leer = unbekannt |
| `rolle` | Bezug zur Tat (Werteliste) |

Wertelisten:

- `art`: `fahrrad`, `kastenwagen_transporter`, `lkw`, `motorrad_roller`, `pkw`, `sonstiges`
- `rolle`: `diebesgut`, `gesichtet`, `sonstiges`, `tatfahrzeug`, `tatort`

## diebesgut.csv (459 Zeilen)

Entwendete oder erbeutete Sachen (Sachfahndung). Schlüssel: (vorgangsnummer, lfd_nr).

| Spalte | Bedeutung |
|---|---|
| `vorgangsnummer` | Fremdschlüssel auf vorgang |
| `lfd_nr` | laufende Nummer im Vorgang |
| `beschreibung` | Freitext |
| `kategorie` | Werteliste |
| `wert_eur` | Dezimalpunkt; leer = nicht beziffert |
| `kennzeichnung` | individuelles Merkmal (Seriennummer, Gravur); leer = keines erfasst |

Wertelisten:

- `kategorie`: `bargeld`, `dokumente_karten`, `elektronik`, `fahrzeug_teile`, `schmuck_uhren`, `sonstiges`, `waren_lebensmittel`, `werkzeug_maschinen`

## beweismittel.csv (469 Zeilen)

Asservate und Spuren. Schlüssel: asservaten_nr. Bei unaufgeklärten Vorgängen ohne Zuordnung zu Personen.

| Spalte | Bedeutung |
|---|---|
| `asservaten_nr` | Schlüssel |
| `vorgangsnummer` | Fremdschlüssel auf vorgang |
| `art` | Art des Beweismittels (Werteliste) |
| `beschreibung` | Freitext |

Wertelisten:

- `art`: `dna_spur`, `durchsuchung`, `fingerspur`, `gps_ortung`, `observation`, `schuh_werkzeugspur`, `sichergestelltes_diebesgut`, `sonstiges`, `telefon_funkzelle`, `video_foto`
