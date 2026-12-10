"""Load all RDF files from s3://silver/rdf/ into Oxigraph.

Each file becomes its own named graph (urn:mini-palantir:<file name>).
PUT replaces the graph completely, so the job can be run any number of times.
Oxigraph is only a serving layer; the source of truth lives in S3.
"""
import os
import urllib.request

from common import SILVER_BUCKET, list_keys, s3_client

OXIGRAPH_URL = os.environ.get("OXIGRAPH_URL", "http://oxigraph:7878")
FORMATS = {".ttl": "text/turtle", ".nt": "application/n-triples", ".rdf": "application/rdf+xml"}


def main():
    s3 = s3_client()
    count = 0
    for key in list_keys(s3, SILVER_BUCKET, "rdf/"):
        suffix = os.path.splitext(key)[1]
        if suffix not in FORMATS:
            continue
        name = os.path.basename(key)[: -len(suffix)]
        graph = f"urn:mini-palantir:{name}"
        data = s3.get_object(Bucket=SILVER_BUCKET, Key=key)["Body"].read()
        request = urllib.request.Request(
            f"{OXIGRAPH_URL}/store?graph={graph}",
            data=data,
            method="PUT",
            headers={"Content-Type": FORMATS[suffix]},
        )
        with urllib.request.urlopen(request) as response:
            print(f"{key} → <{graph}> (HTTP {response.status})")
        count += 1

    if count == 0:
        print(f"No RDF files found under s3://{SILVER_BUCKET}/rdf/.")


if __name__ == "__main__":
    main()
