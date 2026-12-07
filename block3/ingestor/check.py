"""Verbindungstest für den Mini-Palantir-Stack. Jede Zeile: OK oder FEHLER mit Hinweis."""
import json
import os
import urllib.request

from openai import OpenAI

from gemeinsam import s3_client

ergebnis = []


def pruefe(name, fn, hinweis):
    try:
        info = fn()
        ergebnis.append(True)
        print(f"OK      {name}: {info}")
    except Exception as e:  # noqa: BLE001 – Test soll alles melden
        ergebnis.append(False)
        print(f"FEHLER  {name}: {type(e).__name__}: {e}\n        → {hinweis}")


def s3():
    buckets = [b["Name"] for b in s3_client().list_buckets().get("Buckets", [])]
    return f"Buckets {buckets or '(noch keine – bronze-upload ausführen)'}"


llm = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key="lokal")


def chat():
    r = llm.chat.completions.create(
        model=os.environ["LLM_MODEL"],
        messages=[{"role": "user", "content": "Antworte nur mit: bereit"}],
        max_tokens=20,
        # Thinking aus: Ollama liest reasoning_effort, oMLX chat_template_kwargs;
        # den Parameter des jeweils anderen Servers ignorieren beide.
        extra_body={"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}},
    )
    return f"{os.environ['LLM_MODEL']} → {r.choices[0].message.content!r}"


def embed():
    r = llm.embeddings.create(model=os.environ["EMBED_MODEL"], input="Wohnungseinbruch in Aachen")
    return f"{os.environ['EMBED_MODEL']} → Dimension {len(r.data[0].embedding)}"


def oxigraph():
    req = urllib.request.Request(
        os.environ["OXIGRAPH_URL"] + "/query",
        data=b"SELECT (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } }",
        headers={"Content-Type": "application/sparql-query", "Accept": "application/sparql-results+json"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        n = json.load(r)["results"]["bindings"][0]["n"]["value"]
    return f"{n} Tripel in benannten Graphen"


def cube():
    with urllib.request.urlopen(os.environ["CUBE_URL"] + "/readyz", timeout=10) as r:
        return f"HTTP {r.status}"


pruefe("S3 (RustFS)", s3, "docker compose ps – läuft mp-rustfs?")
pruefe("LLM", chat, "Läuft Ollama/oMLX auf dem Rechner? Modell geladen? LLM_BASE_URL in .env prüfen.")
pruefe("Embeddings", embed, "Embedding-Modell laden, z. B. 'ollama pull bge-m3'.")
pruefe("Oxigraph", oxigraph, "docker compose up -d oxigraph")
pruefe("Cube", cube, "docker compose up -d cube; beim ersten Start ggf. 30 s warten.")

print(f"\n{sum(ergebnis)}/{len(ergebnis)} Prüfungen bestanden.")
raise SystemExit(0 if all(ergebnis) else 1)
