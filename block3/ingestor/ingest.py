"""Ingestor: Akten (s3://bronze/akten) → Silber (LanceDB + LadybugDB in s3://silver).

Zwei getrennte Schritte, passend zur Abfolge RAG → GraphRAG:

  vektor  Akten in Chunks zerlegen (an Absätzen), einbetten, nach
          s3://silver/lancedb/chunks schreiben (Upsert über chunk_id).
  graph   Pro Dokument Entitäten und Beziehungen per LLM extrahieren (ohne Ontologie),
          jedes Ergebnis als JSON nach s3://silver/graph/extraction/ cachen,
          daraus den Graphen komplett neu bauen → s3://silver/graph/knowledge.lbug,
          Entitäten einbetten → s3://silver/lancedb/entities.

Aufrufe (im Container):
  python ingest.py vektor
  python ingest.py graph --vorgaenge 20 --parallel 4
  python ingest.py alle

Wiederholbar: Chunk-IDs sind deterministisch, Extraktionen werden nur einmal gerechnet
(außer mit --neu), der Graph entsteht bei jedem Lauf frisch aus allen Extraktionen.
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

from gemeinsam import BRONZE_BUCKET, S3_ENDPOINT, SILVER_BUCKET, ensure_buckets, list_keys, s3_client

# --------------------------------------------------------------------------- Konfiguration
LLM_MODEL = os.environ["LLM_MODEL"]
EMBED_MODEL = os.environ["EMBED_MODEL"]
llm = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key="lokal", timeout=600)

# Thinking aus: Ollama liest reasoning_effort, oMLX chat_template_kwargs.
# Den Parameter des jeweils anderen Servers ignorieren beide (getestet in Block 2).
OHNE_THINKING = {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}

CHUNK_MAX_ZEICHEN = 1200
EMBED_BATCH = 32
GRAPH_LOKAL = os.path.join(tempfile.gettempdir(), "knowledge.lbug")
GRAPH_KEY = "graph/knowledge.lbug"
EXTRACTION_PREFIX = "graph/extraction/"

LANCE_OPTIONEN = {
    "aws_endpoint": S3_ENDPOINT,
    "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"],
    "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"],
    "aws_region": os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
    "aws_allow_http": "true",
    "aws_virtual_hosted_style_request": "false",
}

s3 = s3_client()


def lance():
    return lancedb.connect(f"s3://{SILVER_BUCKET}/lancedb", storage_options=LANCE_OPTIONEN)


# --------------------------------------------------------------------------- Dokumente
def dokumente(args):
    """Schlüssel akten/<Vorgangsnummer>/<Datei>.txt, optional auf eine Teilmenge beschränkt."""
    keys = sorted(k for k in list_keys(s3, BRONZE_BUCKET, "akten/") if k.endswith(".txt"))
    if args.vorgang:
        keys = [k for k in keys if k.split("/")[1] in set(args.vorgang)]
    elif args.vorgaenge:
        auswahl = sorted({k.split("/")[1] for k in keys})[: args.vorgaenge]
        keys = [k for k in keys if k.split("/")[1] in set(auswahl)]
    if not keys:
        raise SystemExit(f"Keine Akten unter s3://{BRONZE_BUCKET}/akten/ – zuerst bronze-upload ausführen.")
    print(f"{len(keys)} Dokumente aus {len({k.split('/')[1] for k in keys})} Vorgängen.")
    return keys


def lies(key):
    return s3.get_object(Bucket=BRONZE_BUCKET, Key=key)["Body"].read().decode("utf-8")


def meta(key):
    _, vorgang, datei = key.split("/")
    typ = re.sub(r"^\d+_", "", datei[:-4])  # 03_vernehmung_1.txt → vernehmung_1
    return vorgang, typ


# --------------------------------------------------------------------------- Embeddings
def einbetten(texte):
    vektoren = []
    for i in range(0, len(texte), EMBED_BATCH):
        res = llm.embeddings.create(model=EMBED_MODEL, input=texte[i : i + EMBED_BATCH])
        vektoren.extend(d.embedding for d in sorted(res.data, key=lambda d: d.index))
    return vektoren


def als_tabelle(zeilen, felder):
    dim = len(zeilen[0]["vector"])
    schema = pa.schema([(f, pa.string()) for f in felder] + [("vector", pa.list_(pa.float32(), dim))])
    return pa.Table.from_pylist(zeilen, schema=schema)


# --------------------------------------------------------------------------- Schritt vektor
def chunks_aus(text):
    """Chunking an der Dokumentstruktur: Absätze zusammenfassen bis CHUNK_MAX_ZEICHEN."""
    absaetze = [a.strip() for a in re.split(r"\n\s*\n", text) if a.strip()]
    chunks, aktuell = [], ""
    for a in absaetze:
        if aktuell and len(aktuell) + len(a) + 2 > CHUNK_MAX_ZEICHEN:
            chunks.append(aktuell)
            aktuell = a
        else:
            aktuell = f"{aktuell}\n\n{a}" if aktuell else a
    if aktuell:
        chunks.append(aktuell)
    return chunks


def schritt_vektor(args):
    zeilen = []
    for key in dokumente(args):
        vorgang, typ = meta(key)
        for i, chunk in enumerate(chunks_aus(lies(key))):
            zeilen.append({
                "chunk_id": f"{key}#{i}",
                "vorgangsnummer": vorgang,
                "dokument": key,
                "dokumenttyp": typ,
                # Kontext-Kopf: macht jeden Chunk auch ohne Nachbarn verständlich
                "text": f"[Vorgang {vorgang} · {typ}]\n{chunk}",
            })
    print(f"{len(zeilen)} Chunks, bette ein mit {EMBED_MODEL} …")
    t0 = time.time()
    for z, v in zip(zeilen, einbetten([z["text"] for z in zeilen])):
        z["vector"] = v

    tab = als_tabelle(zeilen, ["chunk_id", "vorgangsnummer", "dokument", "dokumenttyp", "text"])
    db = lance()
    try:
        tbl = db.open_table("chunks")
        tbl.merge_insert("chunk_id").when_matched_update_all().when_not_matched_insert_all().execute(tab)
    except ValueError:  # Tabelle existiert noch nicht
        tbl = db.create_table("chunks", data=tab)
    print(f"chunks: {tbl.count_rows()} Zeilen in s3://{SILVER_BUCKET}/lancedb ({time.time() - t0:.0f} s)")


# --------------------------------------------------------------------------- Schritt graph
class Entitaet(BaseModel):
    name: str = Field(description="Name der Entität, so wie er im Text steht")
    type: str = Field(description="Kategorie in einem Wort, frei gewählt")


class Beziehung(BaseModel):
    source: str = Field(description="Name der Quell-Entität (aus entities)")
    target: str = Field(description="Name der Ziel-Entität (aus entities)")
    relation: str = Field(description="Beziehungstyp in GROSSBUCHSTABEN, z. B. WOHNT_IN")
    context: str = Field(description="Kurzer Beleg aus dem Text")


class Extraktion(BaseModel):
    entities: list[Entitaet] = Field(default_factory=list)
    relationships: list[Beziehung] = Field(default_factory=list)


PROMPT = (
    "Extrahiere alle relevanten Entitäten und ihre Beziehungen aus dem folgenden Dokument. "
    "Verwende in 'relationships' nur Namen, die auch in 'entities' vorkommen. "
    "Antworte ausschließlich mit JSON nach diesem Schema, ohne Erläuterung:\n"
    + json.dumps(Extraktion.model_json_schema(), ensure_ascii=False)
)


def json_aus(text):
    """Robust gegen Denkspuren, Code-Zäune und Vor-/Nachtext."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start, ende = text.find("{"), text.rfind("}")
    if start < 0 or ende <= start:
        raise ValueError("kein JSON-Objekt in der Antwort")
    return Extraktion.model_validate_json(text[start : ende + 1])


def frage_llm(text, json_modus=True):
    kwargs = {"response_format": {"type": "json_object"}} if json_modus else {}
    res = llm.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
        temperature=0.1,
        extra_body=OHNE_THINKING,
        **kwargs,
    )
    return res.choices[0].message.content


def extrahiere(key):
    text = lies(key)
    fehler = None
    for versuch, json_modus in enumerate([True, True, False]):  # 3. Versuch ohne response_format
        try:
            ergebnis = json_aus(frage_llm(text, json_modus))
            return ergebnis, versuch + 1, None
        except (ValueError, ValidationError) as e:
            fehler = f"{type(e).__name__}: {str(e)[:200]}"
        except Exception as e:  # z. B. Server kennt response_format nicht
            fehler = f"{type(e).__name__}: {str(e)[:200]}"
    return Extraktion(), 3, fehler


def cache_key(key):
    return EXTRACTION_PREFIX + key.removeprefix("akten/")[:-4] + ".json"


def extraktionen_rechnen(keys, args):
    vorhanden = set(list_keys(s3, SILVER_BUCKET, EXTRACTION_PREFIX))
    offen = [k for k in keys if args.neu or cache_key(k) not in vorhanden]
    print(f"Extraktion: {len(keys) - len(offen)} im Cache, {len(offen)} zu rechnen "
          f"(Modell {LLM_MODEL}, {args.parallel} parallel).")
    t0, fehler = time.time(), 0
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        futures = {pool.submit(extrahiere, k): k for k in offen}
        for n, fut in enumerate(as_completed(futures), 1):
            key = futures[fut]
            ergebnis, versuche, fehlertext = fut.result()
            vorgang, typ = meta(key)
            eintrag = {
                "dokument": key, "vorgangsnummer": vorgang, "dokumenttyp": typ,
                "modell": LLM_MODEL, "versuche": versuche, "fehler": fehlertext,
                "zeit": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **ergebnis.model_dump(),
            }
            s3.put_object(Bucket=SILVER_BUCKET, Key=cache_key(key),
                          Body=json.dumps(eintrag, ensure_ascii=False, indent=1).encode("utf-8"))
            fehler += fehlertext is not None
            if n % 10 == 0 or n == len(offen):
                rest = (time.time() - t0) / n * (len(offen) - n)
                print(f"  {n}/{len(offen)} · Fehler {fehler} · Rest ca. {rest / 60:.0f} min")


def lade_extraktionen():
    alle = []
    for key in list_keys(s3, SILVER_BUCKET, EXTRACTION_PREFIX):
        if key.endswith(".json"):
            alle.append(json.loads(s3.get_object(Bucket=SILVER_BUCKET, Key=key)["Body"].read()))
    return alle


def norm(name):
    return " ".join((name or "").split())


def graph_bauen(extraktionen):
    """Baut den Graphen bei jedem Lauf frisch – kein inkrementelles MERGE auf altem Stand."""
    tmp = os.path.dirname(GRAPH_LOKAL)
    for f in os.listdir(tmp):
        if f.startswith("knowledge.lbug"):
            os.remove(os.path.join(tmp, f))
    db = lbug.Database(GRAPH_LOKAL)
    con = lbug.Connection(db)
    con.execute("CREATE NODE TABLE Dokument(id STRING, vorgangsnummer STRING, typ STRING, PRIMARY KEY(id))")
    con.execute("CREATE NODE TABLE Entity(name STRING, type STRING, PRIMARY KEY(name))")
    con.execute("CREATE REL TABLE ERWAEHNT(FROM Dokument TO Entity)")
    con.execute("CREATE REL TABLE RELATED_TO(FROM Entity TO Entity, relation STRING, context STRING, dokument STRING)")

    typen = defaultdict(Counter)  # Name → gesehene Typen (zeigt Inkonsistenz ohne Ontologie)
    n_rel = 0
    for ex in extraktionen:
        con.execute("CREATE (:Dokument {id: $id, vorgangsnummer: $v, typ: $t})",
                    {"id": ex["dokument"], "v": ex["vorgangsnummer"], "t": ex["dokumenttyp"]})
        namen = set()
        for e in ex["entities"]:
            name, typ = norm(e["name"]), norm(e["type"]) or "unbekannt"
            if not name:
                continue
            typen[name][typ] += 1
            con.execute("MERGE (e:Entity {name: $n}) ON CREATE SET e.type = $t", {"n": name, "t": typ})
            namen.add(name)
        for r in ex["relationships"]:
            src, tgt = norm(r["source"]), norm(r["target"])
            if not src or not tgt:
                continue
            for n in (src, tgt):  # Endpunkte, die in entities fehlen, trotzdem anlegen
                if n not in namen:
                    con.execute("MERGE (e:Entity {name: $n}) ON CREATE SET e.type = 'unbekannt'", {"n": n})
                    typen[n]["unbekannt"] += 1
                    namen.add(n)
            con.execute(
                "MATCH (a:Entity {name: $s}), (b:Entity {name: $t}) "
                "CREATE (a)-[:RELATED_TO {relation: $r, context: $c, dokument: $d}]->(b)",
                {"s": src, "t": tgt, "r": norm(r["relation"]).upper(), "c": norm(r["context"]), "d": ex["dokument"]},
            )
            n_rel += 1
        for n in namen:
            con.execute("MATCH (d:Dokument {id: $d}), (e:Entity {name: $n}) CREATE (d)-[:ERWAEHNT]->(e)",
                        {"d": ex["dokument"], "n": n})

    con.close()
    db.close()  # schreibt alles in die eine .lbug-Datei
    return typen, n_rel


def schritt_graph(args):
    ensure_buckets(s3, SILVER_BUCKET)
    extraktionen_rechnen(dokumente(args), args)

    extraktionen = lade_extraktionen()
    typen, n_rel = graph_bauen(extraktionen)
    s3.upload_file(GRAPH_LOKAL, SILVER_BUCKET, GRAPH_KEY)  # S3-PUT ist atomar

    # Entitäten einbetten → semantischer Einstieg für den Agenten
    namen = sorted(typen)
    zeilen = [{"name": n, "type": typen[n].most_common(1)[0][0]} for n in namen]
    for z, v in zip(zeilen, einbetten([f"{z['name']} ({z['type']})" for z in zeilen])):
        z["vector"] = v
    lance().create_table("entities", data=als_tabelle(zeilen, ["name", "type"]), mode="overwrite")

    alle_typen = Counter(t for c in typen.values() for t in c)
    manifest = {
        "erstellt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "modell": LLM_MODEL, "embedding": EMBED_MODEL,
        "dokumente": len(extraktionen),
        "dokumente_mit_fehler": sum(1 for e in extraktionen if e.get("fehler")),
        "entitaeten": len(namen), "beziehungen": n_rel,
        "entitaetstypen": len(alle_typen),
        "namen_mit_mehreren_typen": sum(1 for c in typen.values() if len(c) > 1),
        "haeufigste_typen": alle_typen.most_common(15),
    }
    s3.put_object(Bucket=SILVER_BUCKET, Key="graph/manifest.json",
                  Body=json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8"))
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"Graph → s3://{SILVER_BUCKET}/{GRAPH_KEY}")


# --------------------------------------------------------------------------- CLI
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("schritt", choices=["vektor", "graph", "alle"], nargs="?", default="alle")
    p.add_argument("--vorgaenge", type=int, help="nur die ersten N Vorgänge (Teilmenge für Übungen)")
    p.add_argument("--vorgang", action="append", help="nur diese Vorgangsnummer(n), mehrfach möglich")
    p.add_argument("--parallel", type=int, default=2, help="gleichzeitige LLM-Anfragen (Standard 2)")
    p.add_argument("--neu", action="store_true", help="Extraktions-Cache ignorieren und neu rechnen")
    args = p.parse_args()

    try:
        if args.schritt in ("vektor", "alle"):
            schritt_vektor(args)
        if args.schritt in ("graph", "alle"):
            schritt_graph(args)
    except ClientError as e:
        raise SystemExit(f"S3-Fehler: {e}")


if __name__ == "__main__":
    main()
