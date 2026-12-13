"""RAG agent (Haystack): answers questions about the case files in s3://silver/lancedb/chunks.

Same ReAct loop as every agent (react_agent.py); only the retrieval is built as a Haystack
query pipeline, as in notebooks/RAG.ipynb – but over the chunks table written by the ingestor:

  vector    text_embedder → vector_retriever                      (similarity search)
  fulltext  fts_retriever                                         (lexical search: names, plates)
  hybrid    text_embedder → vector_retriever ┐
            fts_retriever ───────────────────┴→ joiner (reciprocal rank fusion)   (default)

The stock LanceDBDocumentStore expects its own table schema (id, content, meta, …), so two small
custom components read the ingestor's schema (chunk_id, case_number, document, document_type,
text, vector) and turn rows into Haystack Documents.

Start from block3/: python -m uvicorn agents.rag_haystack.rag_haystack_agent:app --port 8004
"""
import os
import sys
from pathlib import Path
from typing import Literal

import lancedb
from haystack import Document, Pipeline, component
from haystack.components.embedders import OpenAITextEmbedder
from haystack.components.joiners import DocumentJoiner
from haystack.utils import Secret

try:
    from react_agent import Question, ReActAgent, Context, Tool, local_url, embed_base_url
except ModuleNotFoundError:  # local run outside the image: react_agent.py lies in ../react
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "react"))
    from react_agent import Question, ReActAgent, Context, Tool, local_url, embed_base_url

S3_ENDPOINT = local_url(os.environ["S3_ENDPOINT"])
SILVER_BUCKET = os.environ["SILVER_BUCKET"]
EMBED_MODEL = os.environ["EMBED_MODEL"]
CHUNKS = "chunks"
MAX_K = 10

LANCE_OPTIONS = {
    "aws_endpoint": S3_ENDPOINT,
    "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"],
    "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"],
    "aws_region": os.environ["AWS_DEFAULT_REGION"],
    "aws_allow_http": "true",
    "aws_virtual_hosted_style_request": "false",
}


# --------------------------------------------------------------------------- access to silver
def open_table(name=CHUNKS):
    """LanceDB table or None – connect lazily, so the agent also starts with an empty silver layer."""
    try:
        db = lancedb.connect(f"s3://{SILVER_BUCKET}/lancedb", storage_options=LANCE_OPTIONS)
        return db.open_table(name)
    except Exception:
        return None


def has_fts_index(tbl) -> bool:
    try:
        return any("text" in idx.columns and "FTS" in str(idx.index_type).upper()
                   for idx in tbl.list_indices())
    except Exception:
        return False


def sql_list(values):
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def row_to_document(row: dict, score_field: str) -> Document:
    return Document(
        id=row["chunk_id"],
        content=row["text"],
        meta={"case_number": row["case_number"], "document": row["document"],
              "document_type": row["document_type"]},
        score=row.get(score_field),
    )


# --------------------------------------------------------------------------- Haystack components
@component
class LanceChunkEmbeddingRetriever:
    """Similarity search over the chunks table. Score = LanceDB _distance (smaller is more similar)."""

    @component.output_types(documents=list[Document])
    def run(self, query_embedding: list[float], top_k: int = 6, where: str | None = None):
        tbl = open_table()
        if tbl is None:
            return {"documents": []}
        search = tbl.search(query_embedding)
        if where:
            search = search.where(where, prefilter=True)
        return {"documents": [row_to_document(r, "_distance") for r in search.limit(top_k).to_list()]}


@component
class LanceChunkFTSRetriever:
    """Full-text search (BM25) over the chunks table. Score = _score (larger is better).
    Without an FTS index it returns no documents and reports that in `error`."""

    @component.output_types(documents=list[Document], error=str)
    def run(self, query: str, top_k: int = 6, where: str | None = None):
        tbl = open_table()
        if tbl is None:
            return {"documents": [], "error": "no chunks table"}
        if not has_fts_index(tbl):
            return {"documents": [], "error": "no full-text index on 'text' (re-run ingest-vector)"}
        search = tbl.search(query, query_type="fts")
        if where:
            search = search.where(where, prefilter=True)
        return {"documents": [row_to_document(r, "_score") for r in search.limit(top_k).to_list()],
                "error": ""}


def text_embedder():
    # OpenAI-compatible endpoint of the embedding engine (EMBED_BASE_URL): Ollama or oMLX
    return OpenAITextEmbedder(api_base_url=embed_base_url(), api_key=Secret.from_token("local"),
                              model=EMBED_MODEL, timeout=120)


def build_pipelines() -> dict[str, Pipeline]:
    vector = Pipeline()
    vector.add_component("text_embedder", text_embedder())
    vector.add_component("vector_retriever", LanceChunkEmbeddingRetriever())
    vector.connect("text_embedder.embedding", "vector_retriever.query_embedding")

    fulltext = Pipeline()
    fulltext.add_component("fts_retriever", LanceChunkFTSRetriever())

    hybrid = Pipeline()
    hybrid.add_component("text_embedder", text_embedder())
    hybrid.add_component("vector_retriever", LanceChunkEmbeddingRetriever())
    hybrid.add_component("fts_retriever", LanceChunkFTSRetriever())
    hybrid.add_component("joiner", DocumentJoiner(join_mode="reciprocal_rank_fusion"))
    hybrid.connect("text_embedder.embedding", "vector_retriever.query_embedding")
    hybrid.connect("vector_retriever.documents", "joiner.documents")
    hybrid.connect("fts_retriever.documents", "joiner.documents")

    return {"vector": vector, "fulltext": fulltext, "hybrid": hybrid}


def run_pipeline(pipe: Pipeline, query: str, k: int, where: str | None) -> tuple[list[Document], str]:
    """Feeds the inputs each pipeline needs; returns (documents, warning)."""
    names = set(dict(pipe.graph.nodes))
    data = {}
    if "text_embedder" in names:
        data["text_embedder"] = {"text": query}
    if "vector_retriever" in names:
        data["vector_retriever"] = {"top_k": k, "where": where}
    if "fts_retriever" in names:
        data["fts_retriever"] = {"query": query, "top_k": k, "where": where}
    if "joiner" in names:
        data["joiner"] = {"top_k": k}
    out = pipe.run(data, include_outputs_from=names)
    warning = out.get("fts_retriever", {}).get("error", "")
    for final in ("joiner", "vector_retriever", "fts_retriever"):
        if final in out and "documents" in out[final]:
            return out[final]["documents"], warning
    return [], warning


# --------------------------------------------------------------------------- agent
class RagHaystackQuestion(Question):
    mode: Literal["vector", "fulltext", "hybrid"] = "hybrid"


class RagHaystackAgent(ReActAgent):
    name = "rag-haystack"
    question_model = RagHaystackQuestion

    def __init__(self):
        super().__init__()
        self.pipelines = build_pipelines()

    def system_prompt(self, ctx):
        return (
            "You support police investigators in analysing case files. Search with the tools before "
            "answering; search again with other words if the first result does not suffice. Exact "
            "names, licence plates and case numbers are found best when you use them literally in the "
            "query. Answer only on the basis of the tool results and give the case number "
            "(Vorgangsnummer) for every statement. If the results are not sufficient, say so "
            "explicitly. Suspects are suspects, not offenders. Answer in German."
        )

    # ---- tool ----
    def search_passages(self, args, ctx: Context, mode: str):
        if open_table() is None:
            return "Silver layer is empty: run 'ingest-vector' first."
        k = max(1, min(int(args.get("k") or 6), MAX_K))
        conditions = []
        if args.get("case_number"):
            conditions.append(f"case_number IN ({sql_list([args['case_number']])})")
        if args.get("document_type"):
            conditions.append(f"document_type LIKE {sql_list([args['document_type'] + '%'])}")
        where = " AND ".join(conditions) or None

        docs, warning = run_pipeline(self.pipelines[mode], args.get("query", ""), k, where)
        ctx.step = {"mode": mode, "where": where,
                    "hits": [{"document": d.meta["document"], "score": d.score} for d in docs]}
        if warning:
            ctx.step["warning"] = warning
        ctx.add_sources(*(d.meta["document"] for d in docs))
        text = "\n\n---\n\n".join(f"[{d.meta['document']}]\n{d.content}" for d in docs)
        if mode == "fulltext" and warning:
            return f"Full-text search unavailable: {warning}."
        return text or "No passages found."

    def tools(self, request=None):
        mode = getattr(request, "mode", "hybrid")
        how = {"vector": "by semantic similarity",
               "fulltext": "by full-text (keyword) search",
               "hybrid": "by combining semantic similarity and full-text search"}[mode]
        return [Tool(
            "search_passages",
            f"Finds the passages of the case files that best match the query, {how}.",
            {"type": "object", "required": ["query"], "properties": {
                "query": {"type": "string", "description": "search text in German, e.g. names, objects, places"},
                "k": {"type": "integer", "description": f"number of passages, max {MAX_K}"},
                "case_number": {"type": "string", "description": "optional: only this case, e.g. AC-2016-177811"},
                "document_type": {"type": "string", "description": "optional: strafanzeige, tatortbefund, "
                                  "vernehmung, ermittlungsbericht or beweismittelverzeichnis"},
            }},
            lambda args, ctx: self.search_passages(args, ctx, mode),
        )]

    def ready(self):
        if open_table() is None:
            raise RuntimeError("silver layer is empty: run 'ingest-vector' first")

    def health_info(self):
        tbl = open_table()
        return {"embedding": EMBED_MODEL, "embedding_url": embed_base_url(),
                "chunks": tbl.count_rows() if tbl else 0,
                "fts_index": has_fts_index(tbl) if tbl else False,
                "pipelines": {m: list(dict(p.graph.nodes)) for m, p in self.pipelines.items()}}


app = RagHaystackAgent().create_app()
