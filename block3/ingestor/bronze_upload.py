"""Lädt den Bronze-Ordner (Akten + Delikterfassung) nach s3://bronze.

Simuliert die Anlieferung aus den Quellsystemen. Schlüssel = relativer Pfad,
z. B. akten/AC-2015-936676/01_strafanzeige.txt, delikterfassung/vorgang.csv.
Urteile werden nie hochgeladen.
"""
from pathlib import Path

from gemeinsam import BRONZE_BUCKET, SILVER_BUCKET, ensure_buckets, s3_client

QUELLE = Path("/bronze")
AUSSCHLUSS = {"urteile", "urteile_manifest.csv"}


def main():
    s3 = s3_client()
    ensure_buckets(s3, BRONZE_BUCKET, SILVER_BUCKET)

    if not QUELLE.exists():
        raise SystemExit("Ordner ./daten/bronze nicht gefunden (Volume-Mount prüfen).")

    n = 0
    for pfad in sorted(QUELLE.rglob("*")):
        rel = pfad.relative_to(QUELLE)
        if not pfad.is_file() or rel.parts[0] in AUSSCHLUSS:
            continue
        if any(teil.startswith(".") for teil in rel.parts):  # .DS_Store, .ipynb_checkpoints
            continue
        s3.upload_file(str(pfad), BRONZE_BUCKET, rel.as_posix())
        n += 1
        if n % 250 == 0:
            print(f"  {n} Dateien …")

    print(f"{n} Dateien nach s3://{BRONZE_BUCKET}/ geladen.")


if __name__ == "__main__":
    main()
