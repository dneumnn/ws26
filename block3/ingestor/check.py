"""Connectivity check for the Mini-Palantir stack. One line per check: OK or ERROR with a hint."""
import json
import os
import urllib.request

from openai import OpenAI

from common import s3_client

results = []


def check(name, fn, hint):
    try:
        info = fn()
        results.append(True)
        print(f"OK      {name}: {info}")
    except Exception as e:  # noqa: BLE001 – the check should report everything
        results.append(False)
        print(f"ERROR   {name}: {type(e).__name__}: {e}\n        → {hint}")


def s3():
    buckets = [b["Name"] for b in s3_client().list_buckets().get("Buckets", [])]
    return f"buckets {buckets or '(none yet – run bronze-upload)'}"


llm = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key="local")
embedder = OpenAI(base_url=os.environ["EMBED_BASE_URL"], api_key="local")


def chat():
    response = llm.chat.completions.create(
        model=os.environ["LLM_MODEL"],
        messages=[{"role": "user", "content": "Reply with exactly one word: ready"}],
        max_tokens=20,
        # Thinking off: Ollama reads reasoning_effort, oMLX reads chat_template_kwargs;
        # each server ignores the other one's parameter.
        extra_body={"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}},
    )
    answer = (response.choices[0].message.content or "").strip()
    if not answer:
        raise ValueError("empty answer – thinking still on, or model broken?")
    note = "" if "ready" in answer.lower() else "  (model answers, but not as asked – not critical)"
    return f"{os.environ['LLM_MODEL']} → {answer!r}{note}"


def embeddings():
    response = embedder.embeddings.create(model=os.environ["EMBED_MODEL"], input="Wohnungseinbruch in Aachen")
    return (f"{os.environ['EMBED_MODEL']} @ {os.environ['EMBED_BASE_URL']} → "
            f"dimension {len(response.data[0].embedding)}")


def oxigraph():
    request = urllib.request.Request(
        os.environ["OXIGRAPH_URL"] + "/query",
        data=b"SELECT (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } }",
        headers={"Content-Type": "application/sparql-query", "Accept": "application/sparql-results+json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        n = json.load(response)["results"]["bindings"][0]["n"]["value"]
    return f"{n} triples in named graphs"


def cube():
    with urllib.request.urlopen(os.environ["CUBE_URL"] + "/readyz", timeout=10) as response:
        return f"HTTP {response.status}"


check("S3 (RustFS)", s3, "docker compose ps – is mp-rustfs running?")
check("LLM", chat, "Is Ollama/oMLX running on this machine? Model pulled? Check LLM_BASE_URL.")
check("Embeddings", embeddings, "Embedding engine running? Model pulled (e.g. 'ollama pull bge-m3')? Check EMBED_BASE_URL.")
check("Oxigraph", oxigraph, "docker compose up -d oxigraph")
check("Cube", cube, "docker compose up -d cube; wait ~30 s after the first start.")

print(f"\n{sum(results)}/{len(results)} checks passed.")
raise SystemExit(0 if all(results) else 1)
