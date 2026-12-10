"""Bronze → silver for the offence records: CSV (s3://bronze) → Parquet (s3://silver).

Reference solution. DuckDB infers the column types; only the date/time formats are
given (see schnittstelle.md). Output: s3://silver/delikterfassung/<table>.parquet
"""
import os
from urllib.parse import urlparse

import duckdb

from common import BRONZE_BUCKET, S3_ENDPOINT, SILVER_BUCKET, ensure_buckets, list_keys, s3_client


def main():
    ensure_buckets(s3_client(), SILVER_BUCKET)

    con = duckdb.connect()
    con.sql("LOAD httpfs")
    endpoint = urlparse(S3_ENDPOINT)
    con.execute(
        f"""
        CREATE SECRET rustfs (
            TYPE s3,
            KEY_ID '{os.environ["AWS_ACCESS_KEY_ID"]}',
            SECRET '{os.environ["AWS_SECRET_ACCESS_KEY"]}',
            ENDPOINT '{endpoint.netloc}',
            REGION '{os.environ.get("AWS_DEFAULT_REGION", "us-east-1")}',
            URL_STYLE 'path',
            USE_SSL {str(endpoint.scheme == "https").lower()}
        )
        """
    )

    tables = sorted(
        key.split("/")[-1][:-4]
        for key in list_keys(s3_client(), BRONZE_BUCKET, "delikterfassung/")
        if key.endswith(".csv")
    )
    if not tables:
        raise SystemExit("No CSV files under s3://bronze/delikterfassung/ – run bronze-upload first.")

    for table in tables:
        source = f"s3://{BRONZE_BUCKET}/delikterfassung/{table}.csv"
        target = f"s3://{SILVER_BUCKET}/delikterfassung/{table}.parquet"
        con.sql(
            f"""
            COPY (
                SELECT * FROM read_csv('{source}', header = true,
                                       timestampformat = '%Y-%m-%dT%H:%M',
                                       dateformat = '%Y-%m-%d')
            ) TO '{target}' (FORMAT parquet)
            """
        )
        rows = con.sql(f"SELECT count(*) FROM read_parquet('{target}')").fetchall()[0][0]
        print(f"{table:<14} {rows:>6} rows → {target}")


if __name__ == "__main__":
    main()
