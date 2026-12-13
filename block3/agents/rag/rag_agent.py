"""RAG agent: answers questions about the case files from s3://silver (LanceDB + LadybugDB).

Built on ReActAgent (react_agent.py) with two retrieval tools:
  search_passages(query)  top-k chunks by similarity search (classic RAG)
  explore_graph(query)    entry via similar entities → relationships over 1–2 hops → evidence passages

The request field `mode` decides which tools the model gets, so the variants can be compared:
  vector → search_passages · graph → explore_graph · hybrid → both (default)

The agent only reads from S3. It detects new graph versions by their ETag and swaps
them while running. Start: uvicorn rag_agent:app --port 8003  ·  docs: /docs
   or from block3/: python -m uvicorn agents.rag.rag_agent:app --port 8003
"""
import hashlib
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Literal

import boto3
import lancedb
import real_ladybug as lbug
from botocore.config import Config
from botocore.exceptions import ClientError
from openai import OpenAI

try:
    from react_agent import Question, ReActAgent, Context, Tool, embed_base_url, local_url
except ModuleNotFoundError:  # local run outside the image: react_agent.py lies in ../react
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "react"))
    from react_agent import Question, ReActAgent, Context, Tool, embed_base_url, local_url

S3_ENDPOINT = local_url(os.environ["S3_ENDPOINT"])
SILVER_BUCKET = os.environ["SILVER_BUCKET"]
EMBED_MODEL = os.environ["EMBED_MODEL"]
GRAPH_KEY = "graph/knowledge.lbug"

s3 = boto3.client(
    "s3",
    endpoint_url=S3_ENDPOINT,
    aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    region_name=os.environ["AWS_DEFAULT_REGION"],
    config=Config(s3={"addressing_style": "path"}),
)
LANCE_OPTIONS = {
    "aws_endpoint": S3_ENDPOINT,
    "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"],
    "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"],
    "aws_region": os.environ["AWS_DEFAULT_REGION"],
    "aws_allow_http": "true",
    "aws_virtual_hosted_style_request": "false",
}


# --------------------------------------------------------------------------- access to silver
def open_table(name):
    """LanceDB table or None – connect lazily, so the agent also starts with an empty silver layer."""
    try:
        db = lancedb.connect(f"s3://{SILVER_BUCKET}/lancedb", storage_options=LANCE_OPTIONS)
        return db.open_table(name)
    except Exception:
        return None


class Graph:
    """Holds a read-only connection to the latest knowledge.lbug."""

    def __init__(self):
        self.lock = threading.Lock()
        self.etag = None
        self.db = None
        self.con = None
        self.path = None

    def connection(self):
        try:
            etag = s3.head_object(Bucket=SILVER_BUCKET, Key=GRAPH_KEY)["ETag"]
        except ClientError:
            return None
        with self.lock:
            if etag != self.etag:
                # open the new file under a new name first, then close the old one → no gap
                new_path = os.path.join(tempfile.gettempdir(),
                                        f"knowledge_{hashlib.md5(etag.encode()).hexdigest()[:8]}.lbug")
                s3.download_file(SILVER_BUCKET, GRAPH_KEY, new_path)
                db = lbug.Database(new_path, read_only=True)
                old = (self.db, self.con, self.path)
                self.db, self.con, self.path, self.etag = db, lbug.Connection(db), new_path, etag
                print(f"Graph loaded (ETag {etag})")
                if old[1] is not None:
                    old[1].close()
                    old[0].close()
                    if old[2] and old[2] != new_path and os.path.exists(old[2]):
                        os.remove(old[2])
            return self.con


graph = Graph()


def cypher(con, query, params):
    result = con.execute(query, params)
    rows = []
    while result.has_next():
        rows.append(result.get_next())
    return rows


def sql_list(values):
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def format_chunks(rows, ctx: Context):
    ctx.add_sources(*(r["document"] for r in rows))
    return "\n\n---\n\n".join(f"[{r['document']}]\n{r['text']}" for r in rows)


# --------------------------------------------------------------------------- retrieval
def graph_context(vec, seeds_k=5, max_facts=40):
    """Returns (seeds, facts, entities spanning several cases, evidence documents)."""
    entities = open_table("entities")
    con = graph.connection()
    if entities is None or con is None:
        raise RuntimeError("No graph in silver yet: run 'ingest-graph' first.")

    seeds = [r["name"] for r in entities.search(vec).limit(seeds_k).to_list()]
    facts, seen, documents = [], set(), set()
    frontier = seeds
    for _hop in range(2):  # 1–2 hops, directed, one step at a time
        rows = cypher(
            con,
            "MATCH (a:Entity)-[r:RELATED_TO]->(b:Entity) WHERE a.name IN $n OR b.name IN $n "
            "RETURN a.name, r.relation, b.name, r.context, r.document LIMIT $lim",
            {"n": frontier, "lim": max_facts},
        )
        reached = set()
        for a, rel, b, ctx_text, doc in rows:
            if (a, rel, b, doc) in seen:
                continue
            seen.add((a, rel, b, doc))
            facts.append(f"- {a} —[{rel}]→ {b}  ({doc}; “{ctx_text}”)")
            documents.add(doc)
            reached.update({a, b})
        frontier = sorted(reached - set(frontier))[:20]
        if not frontier or len(facts) >= max_facts:
            break

    # The real value for investigators: which entities show up in more than one case?
    names = sorted({n for f in seen for n in (f[0], f[2])} | set(seeds))
    cross_case = [
        f"- {name}: cases {', '.join(sorted(cases))}"
        for name, cases in cypher(
            con,
            "MATCH (d:Document)-[:MENTIONS]->(e:Entity) WHERE e.name IN $n "
            "RETURN e.name, collect(DISTINCT d.case_number)",
            {"n": names},
        )
        if len(cases) > 1
    ]
    return seeds, facts[:max_facts], cross_case, sorted(documents)


# --------------------------------------------------------------------------- agent
class RagQuestion(Question):
    mode: Literal["vector", "graph", "hybrid"] = "hybrid"


class RagAgent(ReActAgent):
    name = "rag"
    question_model = RagQuestion

    def __init__(self):
        super().__init__()
        # own client: the embedding model may run on a different engine than the LLM
        self.embedder = OpenAI(base_url=embed_base_url(), api_key="local", timeout=120)

    def embedding(self, text):
        return self.embedder.embeddings.create(model=EMBED_MODEL, input=text).data[0].embedding

    def system_prompt(self, ctx):
        return (
            "You support police investigators in analysing case files. Search with the tools before "
            "answering; search again with other words if the first result does not suffice. "
            "Answer only on the basis of the tool results and give the case number (Vorgangsnummer) "
            "for every statement. If the results are not sufficient, say so explicitly. "
            "Suspects are suspects, not offenders. Answer in German."
        )

    # ---- tools ----
    def search_passages(self, args, ctx):
        tbl = open_table("chunks")
        if tbl is None:
            return "Silver layer is empty: run 'ingest-vector' first."
        k = min(int(args.get("k") or 6), 10)
        rows = tbl.search(self.embedding(args.get("query", ""))).limit(k).to_list()
        return format_chunks(rows, ctx) or "No passages found."

    def explore_graph(self, args, ctx):
        vec = self.embedding(args.get("query", ""))
        seeds, facts, cross_case, docs = graph_context(vec)
        blocks = []
        if cross_case:
            blocks.append("Entities appearing in several cases:\n" + "\n".join(cross_case))
        if facts:
            blocks.append(f"Knowledge graph (entry points: {', '.join(seeds)}):\n" + "\n".join(facts))
        tbl = open_table("chunks")
        if tbl is not None and docs:
            rows = (tbl.search(vec).where(f"document IN ({sql_list(docs)})", prefilter=True)
                    .limit(4).to_list())
            if rows:
                blocks.append("Evidence:\n" + format_chunks(rows, ctx))
        return "\n\n".join(blocks) or "Nothing found in the graph."

    def tools(self, request=None):
        mode = getattr(request, "mode", "hybrid")
        query_param = {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string", "description": "search text in German, e.g. names, objects, places"}}}
        search = Tool("search_passages",
                      "Finds the passages of the case files most similar to the query.",
                      {**query_param, "properties": {**query_param["properties"],
                                                     "k": {"type": "integer", "description": "number of passages, max 10"}}},
                      self.search_passages)
        explore = Tool("explore_graph",
                       "Finds entities similar to the query in the knowledge graph, follows their relationships "
                       "and lists entities that appear in several cases, with evidence passages.",
                       query_param, self.explore_graph)
        return {"vector": [search], "graph": [explore], "hybrid": [search, explore]}[mode]

    def ready(self):
        if open_table("chunks") is None:
            raise RuntimeError("silver layer is empty: run 'ingest-vector' first")

    def health_info(self):
        chunks, entities = open_table("chunks"), open_table("entities")
        return {"embedding": EMBED_MODEL, "embedding_url": embed_base_url(),
                "chunks": chunks.count_rows() if chunks else 0,
                "entities": entities.count_rows() if entities else 0,
                "graph_etag": graph.etag if graph.connection() else None}


app = RagAgent().create_app()
