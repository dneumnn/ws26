"""Upload the bronze folder (case files + offence records) to s3://bronze.

Simulates the delivery from the source systems. Key = relative path,
e.g. akten/AC-2015-936676/01_strafanzeige.txt, delikterfassung/vorgang.csv.
Court judgments are never uploaded.
"""
from pathlib import Path

from common import BRONZE_BUCKET, SILVER_BUCKET, ensure_buckets, s3_client

SOURCE = Path("/bronze")
EXCLUDE = {"urteile", "urteile_manifest.csv"}


def main():
    s3 = s3_client()
    ensure_buckets(s3, BRONZE_BUCKET, SILVER_BUCKET)

    if not SOURCE.exists():
        raise SystemExit("Folder ./daten/bronze not found (check the volume mount).")

    count = 0
    for path in sorted(SOURCE.rglob("*")):
        rel = path.relative_to(SOURCE)
        if not path.is_file() or rel.parts[0] in EXCLUDE:
            continue
        if any(part.startswith(".") for part in rel.parts):  # .DS_Store, .ipynb_checkpoints
            continue
        s3.upload_file(str(path), BRONZE_BUCKET, rel.as_posix())
        count += 1
        if count % 250 == 0:
            print(f"  {count} files …")

    print(f"Uploaded {count} files to s3://{BRONZE_BUCKET}/.")


if __name__ == "__main__":
    main()
