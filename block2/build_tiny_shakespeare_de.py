import re
import urllib.request
from pathlib import Path
import os

# Sechs Schlegel-Übersetzungen auf Project Gutenberg (ergeben zusammen ~1,05 MB)
BOOKS = {
    
    6996: "Romeo und Julia",
    9875: "Julius Caesar",
    7043: "Der Kaufmann von Venedig",
    7276: "Hamlet, Prinz von Dänemark",
    7022: "Ein Sommernachtstraum",
    6924: "Richard III.",
}

CACHE_DIR = "gutenberg_cache"

def fetch_raw_text(ebook_id: int) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_file = os.path.join(CACHE_DIR, f"pg{ebook_id}.txt")

    # Aus lokalem Cache lesen, falls bereits vorhanden
    if os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8-sig") as f:
            return f.read()

    # Aktuelle Gutenberg-URL-Formate der Reihe nach testen
    candidate_urls = [
        f"https://www.gutenberg.org/ebooks/{ebook_id}.txt.utf-8",
        f"https://www.gutenberg.org/files/{ebook_id}/{ebook_id}-0.txt",
        f"https://www.gutenberg.org/cache/epub/{ebook_id}/pg{ebook_id}.txt",
    ]

    last_error = None
    for url in candidate_urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as response:
                raw_text = response.read().decode("utf-8-sig")
                
            with open(cache_file, "w", encoding="utf-8") as f:
                f.write(raw_text)
            return raw_text
        except Exception as e:
            last_error = e

    raise RuntimeError(f"Konnte eBook {ebook_id} unter keiner URL laden. Letzter Fehler: {last_error}")

def trim_german_footer(text: str) -> str:
    # Schneidet alles ab "Ende dieses Projekt(s) Gutenberg..." (inkl. Trennlinien davor) ab
    footer_match = re.search(
        r"(?im)^[ \t]*(?:[-*=_][ \t]*)*Ende dieses Projekts? Gutenberg.*$",
        text,
    )
    if footer_match:
        return text[:footer_match.start()]
    return text

def extract_play_body(text: str, title: str) -> str:
    base_title = re.escape(title.rstrip("."))
    title_pattern = rf"(?im)^[ \t]*{base_title}\.?[ \t]*$"

    matches = list(re.finditer(title_pattern, text))
    if not matches:
        print(f"  [Warnung] Titelzeile '{title}' nicht exakt gefunden.")
        return text

    # Nimm das zweite Vorkommen (falls vorhanden), sonst das erste
    target_match = matches[1] if len(matches) >= 2 else matches[0]

    header_part = text[:target_match.start()]
    body_part = text[target_match.start():]

    # Personenverzeichnis aus dem Kopfbereich retten, falls vorhanden
    personen_match = re.search(r"(?im)^[ \t]*Personen[:\.][ \t]*$", header_part)
    if personen_match:
        personen_block = header_part[personen_match.start():].strip()
        return f"{title}\n\n{personen_block}\n\n{body_part.lstrip()}"

    return body_part.lstrip()

def download_and_clean(ebook_id: int, title: str) -> str:
    raw_text = fetch_raw_text(ebook_id)

    # 1. Project Gutenberg Lizenz-Header und -Footer abschneiden
    start_match = re.search(r"\*\*\* START OF THE PROJECT GUTENBERG EBOOK .*? \*\*\*", raw_text)
    end_match = re.search(r"\*\*\* END OF THE PROJECT GUTENBERG EBOOK .*? \*\*\*", raw_text)

    if start_match and end_match:
        text = raw_text[start_match.end():end_match.start()]
    else:
        text = raw_text

    # 2. Zeilenenden normalisieren
    text = text.replace("\r\n", "\n")

    # 3. Alles vor dem eigentlichen Stückbeginn (Titelzeile) entfernen
    text = extract_play_body(text, title)

    # 4. Deutschen Projekt-Gutenberg-Abschlussvermerk am Textende entfernen
    text = trim_german_footer(text)

    # 5. Überflüssige Leerzeilen reduzieren und Ränder säubern
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    return text

def main():
    corpus = []
    
    for ebook_id, title in BOOKS.items():
        print(f"Verarbeite '{title}' (ID {ebook_id})...")
        cleaned_text = download_and_clean(ebook_id, title)
        corpus.append(cleaned_text)

    full_text = "\n\n\n".join(corpus) + "\n"

    # Aktuelles Arbeitsverzeichnis (Current Working Directory)
    current_path = Path.cwd()
    output_path = current_path / "tiny_shakespeare_de.txt"
    with output_path.open(mode="w", encoding="utf-8") as f:
        f.write(full_text)

    # Statistiken ausgeben
    size_mb = len(full_text.encode("utf-8")) / (1024 * 1024)
    num_lines = full_text.count("\n")
    unique_chars = set(full_text)

    print("\nFertig! Datei gespeichert als:", str(output_path))
    print(f"Größe:       {size_mb:.2f} MB ({len(full_text):,} Zeichen)")
    print(f"Zeilen:      {num_lines:,}")
    print(f"Vokabular:   {len(unique_chars)} einzigartige Zeichen")
    print("-"*80)
    print(unique_chars)


if __name__ == "__main__":
    main()