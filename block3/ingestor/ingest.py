"""Ingestor: case files (s3://bronze/akten) → silver (LanceDB + LadybugDB in s3://silver).

Two separate steps, following the course sequence RAG → GraphRAG:

  vector  Split case files into chunks (at paragraphs), embed them and write them to
          s3://silver/lancedb/chunks (upsert on chunk_id).
  graph   Extract entities and relationships per document with the LLM (no ontology),
          cache every result as JSON under s3://silver/graph/extraction/,
          rebuild the graph from all extractions → s3://silver/graph/knowledge.lbug,
          embed the entities → s3://silver/lancedb/entities.

Usage (inside the container):
  python ingest.py vector
  python ingest.py graph --cases 20 --parallel 4
  python ingest.py all

Idempotent: chunk ids are deterministic, extractions are computed only once
(unless --force), and the graph is rebuilt from all extractions on every run.
"""
import argparse
import json
import os
import re
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import lancedb
import pyarrow as pa
import real_ladybug as lbug
from botocore.exceptions import ClientError
from openai import OpenAI
from pydantic import BaseModel, Field, ValidationError

from common import BRONZE_BUCKET, S3_ENDPOINT, SILVER_BUCKET, ensure_buckets, list_keys, s3_client

# --------------------------------------------------------------------------- configuration
LLM_MODEL = os.environ["LLM_MODEL"]
EMBED_MODEL = os.environ["EMBED_MODEL"]
llm = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key="local", timeout=600)
# own client: the embedding model may run on a different engine than the LLM
embedder = OpenAI(base_url=os.environ["EMBED_BASE_URL"], api_key="local", timeout=600)

# Thinking off: Ollama reads reasoning_effort, oMLX reads chat_template_kwargs.
# Each server ignores the other one's parameter (tested in block 2).
NO_THINKING = {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}

CHUNK_MAX_CHARS = 1200
EMBED_BATCH = 32
GRAPH_LOCAL = os.path.join(tempfile.gettempdir(), "knowledge.lbug")
GRAPH_KEY = "graph/knowledge.lbug"
EXTRACTION_PREFIX = "graph/extraction/"
CASES_PREFIX = "akten/"  # data layout keeps the German folder name

LANCE_OPTIONS = {
    "aws_endpoint": S3_ENDPOINT,
    "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"],
    "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"],
    "aws_region": os.environ["AWS_DEFAULT_REGION"],
    "aws_allow_http": "true",
    "aws_virtual_hosted_style_request": "false",
}

s3 = s3_client()


def lance():
    return lancedb.connect(f"s3://{SILVER_BUCKET}/lancedb", storage_options=LANCE_OPTIONS)


# --------------------------------------------------------------------------- documents
def documents(args):
    """Keys akten/<case number>/<file>.txt, optionally restricted to a subset of cases."""
    keys = sorted(k for k in list_keys(s3, BRONZE_BUCKET, CASES_PREFIX) if k.endswith(".txt"))
    if args.case:
        keys = [k for k in keys if k.split("/")[1] in set(args.case)]
    elif args.cases:
        selection = sorted({k.split("/")[1] for k in keys})[: args.cases]
        keys = [k for k in keys if k.split("/")[1] in set(selection)]
    if not keys:
        raise SystemExit(f"No case files under s3://{BRONZE_BUCKET}/{CASES_PREFIX} – run bronze-upload first.")
    print(f"{len(keys)} documents from {len({k.split('/')[1] for k in keys})} cases.")
    return keys


def read(key):
    return s3.get_object(Bucket=BRONZE_BUCKET, Key=key)["Body"].read().decode("utf-8")


def metadata(key):
    _, case_number, filename = key.split("/")
    doc_type = re.sub(r"^\d+_", "", filename[:-4])  # 03_vernehmung_1.txt → vernehmung_1
    return case_number, doc_type


# --------------------------------------------------------------------------- embeddings
def embed(texts):
    vectors = []
    for i in range(0, len(texts), EMBED_BATCH):
        response = embedder.embeddings.create(model=EMBED_MODEL, input=texts[i : i + EMBED_BATCH])
        vectors.extend(d.embedding for d in sorted(response.data, key=lambda d: d.index))
    return vectors


def to_table(rows, fields):
    dim = len(rows[0]["vector"])
    schema = pa.schema([(f, pa.string()) for f in fields] + [("vector", pa.list_(pa.float32(), dim))])
    return pa.Table.from_pylist(rows, schema=schema)


# --------------------------------------------------------------------------- step: vector
def split_into_chunks(text):
    """Chunk along the document structure: merge paragraphs up to CHUNK_MAX_CHARS."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, current = [], ""
    for p in paragraphs:
        if current and len(current) + len(p) + 2 > CHUNK_MAX_CHARS:
            chunks.append(current)
            current = p
        else:
            current = f"{current}\n\n{p}" if current else p
    if current:
        chunks.append(current)
    return chunks


def step_vector(args):
    rows = []
    for key in documents(args):
        case_number, doc_type = metadata(key)
        for i, chunk in enumerate(split_into_chunks(read(key))):
            rows.append({
                "chunk_id": f"{key}#{i}",
                "case_number": case_number,
                "document": key,
                "document_type": doc_type,
                # context header: makes every chunk understandable on its own
                "text": f"[Vorgang {case_number} · {doc_type}]\n{chunk}",
            })
    print(f"{len(rows)} chunks, embedding with {EMBED_MODEL} …")
    t0 = time.time()
    for row, vector in zip(rows, embed([r["text"] for r in rows])):
        row["vector"] = vector

    table = to_table(rows, ["chunk_id", "case_number", "document", "document_type", "text"])
    db = lance()
    try:
        tbl = db.open_table("chunks")
        tbl.merge_insert("chunk_id").when_matched_update_all().when_not_matched_insert_all().execute(table)
    except ValueError:  # table does not exist yet
        tbl = db.create_table("chunks", data=table)
    # full-text index (BM25) for lexical/hybrid search, e.g. by the Haystack RAG agent
    tbl.create_fts_index("text", replace=True, language="German")
    print(f"chunks: {tbl.count_rows()} rows in s3://{SILVER_BUCKET}/lancedb ({time.time() - t0:.0f} s)")


# --------------------------------------------------------------------------- step: graph
class Entity(BaseModel):
    name: str = Field(description="Name of the entity as it appears in the text")
    type: str = Field(description="Category in one word, freely chosen")


class Relationship(BaseModel):
    source: str = Field(description="Name of the source entity (from entities)")
    target: str = Field(description="Name of the target entity (from entities)")
    relation: str = Field(description="Relationship type in UPPER_CASE, e.g. LIVES_IN")
    context: str = Field(description="Short evidence from the text")


class Extraction(BaseModel):
    entities: list[Entity] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)


PROMPT = (
    "Extract all relevant entities and their relationships from the following document. "
    "Use only names in 'relationships' that also appear in 'entities'. "
    "Keep names in the language of the document. "
    "Answer with JSON only, following this schema, without explanation:\n"
    + json.dumps(Extraction.model_json_schema(), ensure_ascii=False)
)


def parse_json(text):
    """Robust against thinking traces, code fences and leading/trailing text."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the answer")
    return Extraction.model_validate_json(text[start : end + 1])


def ask_llm(text, json_mode=True):
    kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
    response = llm.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
        temperature=0.1,
        extra_body=NO_THINKING,
        **kwargs,
    )
    return response.choices[0].message.content


def extract(key):
    text = read(key)
    error = None
    for attempt, json_mode in enumerate([True, True, False]):  # 3rd attempt without response_format
        try:
            return parse_json(ask_llm(text, json_mode)), attempt + 1, None
        except (ValueError, ValidationError) as e:
            error = f"{type(e).__name__}: {str(e)[:200]}"
        except Exception as e:  # e.g. server does not support response_format
            error = f"{type(e).__name__}: {str(e)[:200]}"
    return Extraction(), 3, error


def cache_key(key):
    return EXTRACTION_PREFIX + key.removeprefix(CASES_PREFIX)[:-4] + ".json"


def run_extractions(keys, args):
    cached = set(list_keys(s3, SILVER_BUCKET, EXTRACTION_PREFIX))
    todo = [k for k in keys if args.force or cache_key(k) not in cached]
    print(f"Extraction: {len(keys) - len(todo)} cached, {len(todo)} to compute "
          f"(model {LLM_MODEL}, {args.parallel} in parallel).")
    t0, errors = time.time(), 0
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        futures = {pool.submit(extract, k): k for k in todo}
        for n, future in enumerate(as_completed(futures), 1):
            key = futures[future]
            result, attempts, error = future.result()
            case_number, doc_type = metadata(key)
            record = {
                "document": key, "case_number": case_number, "document_type": doc_type,
                "model": LLM_MODEL, "attempts": attempts, "error": error,
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **result.model_dump(),
            }
            s3.put_object(Bucket=SILVER_BUCKET, Key=cache_key(key),
                          Body=json.dumps(record, ensure_ascii=False, indent=1).encode("utf-8"))
            errors += error is not None
            if n % 10 == 0 or n == len(todo):
                remaining = (time.time() - t0) / n * (len(todo) - n)
                print(f"  {n}/{len(todo)} · errors {errors} · approx. {remaining / 60:.0f} min left")


def load_extractions():
    records = []
    for key in list_keys(s3, SILVER_BUCKET, EXTRACTION_PREFIX):
        if key.endswith(".json"):
            records.append(json.loads(s3.get_object(Bucket=SILVER_BUCKET, Key=key)["Body"].read()))
    return records


def normalize(name):
    return " ".join((name or "").split())


def build_graph(extractions):
    """Build the graph from scratch on every run – no incremental MERGE on an old state."""
    tmp = os.path.dirname(GRAPH_LOCAL)
    for f in os.listdir(tmp):
        if f.startswith("knowledge.lbug"):
            os.remove(os.path.join(tmp, f))
    db = lbug.Database(GRAPH_LOCAL)
    con = lbug.Connection(db)
    con.execute("CREATE NODE TABLE Document(id STRING, case_number STRING, type STRING, PRIMARY KEY(id))")
    con.execute("CREATE NODE TABLE Entity(name STRING, type STRING, PRIMARY KEY(name))")
    con.execute("CREATE REL TABLE MENTIONS(FROM Document TO Entity)")
    con.execute("CREATE REL TABLE RELATED_TO(FROM Entity TO Entity, relation STRING, context STRING, document STRING)")

    types = defaultdict(Counter)  # name → types seen (shows the inconsistency without an ontology)
    n_rel = 0
    for ex in extractions:
        con.execute("CREATE (:Document {id: $id, case_number: $c, type: $t})",
                    {"id": ex["document"], "c": ex["case_number"], "t": ex["document_type"]})
        names = set()
        for e in ex["entities"]:
            name, etype = normalize(e["name"]), normalize(e["type"]) or "unknown"
            if not name:
                continue
            types[name][etype] += 1
            con.execute("MERGE (e:Entity {name: $n}) ON CREATE SET e.type = $t", {"n": name, "t": etype})
            names.add(name)
        for r in ex["relationships"]:
            src, tgt = normalize(r["source"]), normalize(r["target"])
            if not src or not tgt:
                continue
            for n in (src, tgt):  # create endpoints that are missing from entities
                if n not in names:
                    con.execute("MERGE (e:Entity {name: $n}) ON CREATE SET e.type = 'unknown'", {"n": n})
                    types[n]["unknown"] += 1
                    names.add(n)
            con.execute(
                "MATCH (a:Entity {name: $s}), (b:Entity {name: $t}) "
                "CREATE (a)-[:RELATED_TO {relation: $r, context: $c, document: $d}]->(b)",
                {"s": src, "t": tgt, "r": normalize(r["relation"]).upper(), "c": normalize(r["context"]),
                 "d": ex["document"]},
            )
            n_rel += 1
        for n in names:
            con.execute("MATCH (d:Document {id: $d}), (e:Entity {name: $n}) CREATE (d)-[:MENTIONS]->(e)",
                        {"d": ex["document"], "n": n})

    con.close()
    db.close()  # flushes everything into the single .lbug file
    return types, n_rel


def step_graph(args):
    ensure_buckets(s3, SILVER_BUCKET)
    run_extractions(documents(args), args)

    extractions = load_extractions()
    types, n_rel = build_graph(extractions)
    s3.upload_file(GRAPH_LOCAL, SILVER_BUCKET, GRAPH_KEY)  # an S3 PUT is atomic

    # embed entities → semantic entry point for the agent
    names = sorted(types)
    rows = [{"name": n, "type": types[n].most_common(1)[0][0]} for n in names]
    for row, vector in zip(rows, embed([f"{r['name']} ({r['type']})" for r in rows])):
        row["vector"] = vector
    lance().create_table("entities", data=to_table(rows, ["name", "type"]), mode="overwrite")

    all_types = Counter(t for c in types.values() for t in c)
    manifest = {
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": LLM_MODEL, "embedding": EMBED_MODEL,
        "documents": len(extractions),
        "documents_with_error": sum(1 for e in extractions if e.get("error")),
        "entities": len(names), "relationships": n_rel,
        "entity_types": len(all_types),
        "names_with_multiple_types": sum(1 for c in types.values() if len(c) > 1),
        "most_common_types": all_types.most_common(15),
    }
    s3.put_object(Bucket=SILVER_BUCKET, Key="graph/manifest.json",
                  Body=json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8"))
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"Graph → s3://{SILVER_BUCKET}/{GRAPH_KEY}")


# --------------------------------------------------------------------------- CLI
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=["vector", "graph", "all"], nargs="?", default="all")
    p.add_argument("--cases", type=int, help="only the first N cases (subset for exercises)")
    p.add_argument("--case", action="append", help="only this case number; may be repeated")
    p.add_argument("--parallel", type=int, default=2, help="concurrent LLM requests (default 2)")
    p.add_argument("--force", action="store_true", help="ignore the extraction cache and recompute")
    args = p.parse_args()

    try:
        if args.step in ("vector", "all"):
            step_vector(args)
        if args.step in ("graph", "all"):
            step_graph(args)
    except ClientError as e:
        raise SystemExit(f"S3 error: {e}")


if __name__ == "__main__":
    main()
