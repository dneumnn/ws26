"""Bronze → Silber für die Delikterfassung: CSV (s3://bronze) → Parquet (s3://silver).

Referenzlösung. Typen erkennt DuckDB selbst; nur die Datums-/Zeitformate werden
vorgegeben (siehe schnittstelle.md). Ergebnis: s3://silver/delikterfassung/<tabelle>.parquet
"""
import os
from urllib.parse import urlparse

import duckdb

from gemeinsam import BRONZE_BUCKET, S3_ENDPOINT, SILVER_BUCKET, ensure_buckets, list_keys, s3_client


def main():
    ensure_buckets(s3_client(), SILVER_BUCKET)

    con = duckdb.connect()
    con.sql("LOAD httpfs")
    ep = urlparse(S3_ENDPOINT)
    con.execute(
        f"""
        CREATE SECRET rustfs (
            TYPE s3,
            KEY_ID '{os.environ["AWS_ACCESS_KEY_ID"]}',
            SECRET '{os.environ["AWS_SECRET_ACCESS_KEY"]}',
            ENDPOINT '{ep.netloc}',
            REGION '{os.environ.get("AWS_DEFAULT_REGION", "us-east-1")}',
            URL_STYLE 'path',
            USE_SSL {str(ep.scheme == "https").lower()}
        )
        """
    )

    tabellen = sorted(
        k.split("/")[-1][:-4]
        for k in list_keys(s3_client(), BRONZE_BUCKET, "delikterfassung/")
        if k.endswith(".csv")
    )
    if not tabellen:
        raise SystemExit("Keine CSV unter s3://bronze/delikterfassung/ – zuerst bronze-upload ausführen.")

    for t in tabellen:
        quelle = f"s3://{BRONZE_BUCKET}/delikterfassung/{t}.csv"
        ziel = f"s3://{SILVER_BUCKET}/delikterfassung/{t}.parquet"
        con.sql(
            f"""
            COPY (
                SELECT * FROM read_csv('{quelle}', header = true,
                                       timestampformat = '%Y-%m-%dT%H:%M',
                                       dateformat = '%Y-%m-%d')
            ) TO '{ziel}' (FORMAT parquet)
            """
        )
        n = con.sql(f"SELECT count(*) FROM read_parquet('{ziel}')").fetchall()[0][0]
        print(f"{t:<14} {n:>6} Zeilen → {ziel}")


if __name__ == "__main__":
    main()
