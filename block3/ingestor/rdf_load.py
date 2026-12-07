"""Spielt alle RDF-Dateien aus s3://silver/rdf/ in Oxigraph ein.

Jede Datei wird ein eigener benannter Graph (urn:mini-palantir:<dateiname>).
PUT ersetzt den Graphen vollständig – der Job kann beliebig oft laufen.
Oxigraph ist damit nur Bereitstellung; die Wahrheit liegt in S3.
"""
import os
import urllib.request

from gemeinsam import SILVER_BUCKET, list_keys, s3_client

OXIGRAPH_URL = os.environ.get("OXIGRAPH_URL", "http://oxigraph:7878")
FORMATE = {".ttl": "text/turtle", ".nt": "application/n-triples", ".rdf": "application/rdf+xml"}


def main():
    s3 = s3_client()
    n = 0
    for key in list_keys(s3, SILVER_BUCKET, "rdf/"):
        endung = os.path.splitext(key)[1]
        if endung not in FORMATE:
            continue
        name = os.path.basename(key)[: -len(endung)]
        graph = f"urn:mini-palantir:{name}"
        daten = s3.get_object(Bucket=SILVER_BUCKET, Key=key)["Body"].read()
        req = urllib.request.Request(
            f"{OXIGRAPH_URL}/store?graph={graph}",
            data=daten,
            method="PUT",
            headers={"Content-Type": FORMATE[endung]},
        )
        with urllib.request.urlopen(req) as r:
            print(f"{key} → <{graph}> (HTTP {r.status})")
        n += 1

    if n == 0:
        print(f"Keine RDF-Dateien unter s3://{SILVER_BUCKET}/rdf/ gefunden.")


if __name__ == "__main__":
    main()
