"""Cube agent: answers metric questions about the offence records via the semantic layer (Cube).

Built on ReActAgent (react_agent.py) with two tools:
  describe_view(view)   returns the measures and dimensions of a view with descriptions
                        (the semantic description is pulled into the context only on demand)
  query(view, …)        runs a Cube query (REST /load); the trace also shows the Cube query and SQL

The agent only sees the views (cube/model/views/), never the raw tables.
Start: uvicorn cube_agent:app --port 8002  ·  docs: /docs
   or from block3/: python -m uvicorn agents.cube.cube_agent:app --port 8002
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

import httpx

try:
    from react_agent import ReActAgent, Context, Tool, local_url
except ModuleNotFoundError:  # local run outside the image: react_agent.py lies in ../react
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "react"))
    from react_agent import ReActAgent, Context, Tool, local_url

CUBE_URL = local_url(os.environ.get("CUBE_URL", "http://cube:4000")).rstrip("/")
CUBE_API_SECRET = os.environ.get("CUBE_API_SECRET", "nur-lokal-aendern")
MAX_ROWS = 50


# --------------------------------------------------------------------------- Cube REST API
def token():
    """JWT (HS256) signed with CUBEJS_API_SECRET – Cube requires it even in dev mode."""
    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).rstrip(b"=")
    now = int(time.time())
    header_payload = b64({"alg": "HS256", "typ": "JWT"}) + b"." + b64({"iat": now, "exp": now + 3600})
    signature = hmac.new(CUBE_API_SECRET.encode(), header_payload, hashlib.sha256).digest()
    return (header_payload + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()


def cube(method, path, **kwargs):
    """Call the API and wait on 'Continue wait' (Cube may compute longer than one request)."""
    for _ in range(30):
        response = httpx.request(method, f"{CUBE_URL}/cubejs-api/v1/{path}",
                                 headers={"Authorization": token()}, timeout=60, **kwargs)
        data = response.json()
        if data.get("error") == "Continue wait":
            time.sleep(1)
            continue
        if response.status_code >= 400 or "error" in data:
            raise ValueError(data.get("error", f"HTTP {response.status_code}"))
        return data
    raise TimeoutError("Cube does not answer (Continue wait > 30 s)")


_meta_cache = {"time": 0, "views": {}}


def views():
    """Views from /meta, cached for one minute (model changes arrive without restart)."""
    if time.time() - _meta_cache["time"] > 60:
        members = cube("GET", "meta")["cubes"]
        only_views = [c for c in members if c.get("type") == "view"] or members
        _meta_cache.update(time=time.time(), views={c["name"]: c for c in only_views})
    return _meta_cache["views"]


def short(member):
    return member.split(".", 1)[-1]


def describe_view(view: str) -> str:
    v = views().get(view)
    if v is None:
        return f"Unknown view '{view}'. Available: {', '.join(views())}"
    lines = [f"View {view}: {v.get('description', '')}".strip(), "Measures:"]
    for m in v.get("measures", []):
        lines.append(f"  - {short(m['name'])} [{m.get('type')}] {m.get('description', '')}".rstrip())
    lines.append("Dimensions:")
    for d in v.get("dimensions", []):
        lines.append(f"  - {short(d['name'])} [{d.get('type')}] {d.get('description', '')}".rstrip())
    return "\n".join(lines)


def build_query(view, measures=(), dimensions=(), filters=(), time_dimension=None, order=None,
                limit=MAX_ROWS):
    def full(member):
        return member if member.startswith(view + ".") else f"{view}.{short(member)}"

    q = {"measures": [full(m) for m in measures], "dimensions": [full(d) for d in dimensions],
         "limit": min(int(limit or MAX_ROWS), MAX_ROWS)}
    if filters:
        q["filters"] = [{"member": full(f["member"]), "operator": f["operator"],
                         **({"values": [str(x) for x in f["values"]]} if f.get("values") else {})}
                        for f in filters]
    if time_dimension:
        td = {"dimension": full(time_dimension["dimension"])}
        if time_dimension.get("granularity"):
            td["granularity"] = time_dimension["granularity"]
        if time_dimension.get("from") and time_dimension.get("to"):
            td["dateRange"] = [time_dimension["from"], time_dimension["to"]]
        q["timeDimensions"] = [td]
    if order:
        q["order"] = [[full(o["member"]), o.get("direction", "desc")] for o in order]
    return q


def sql_for(q):
    try:
        return cube("GET", "sql", params={"query": json.dumps(q)})["sql"]["sql"][0]
    except Exception:
        return None


# --------------------------------------------------------------------------- tools
QUERY_ARGS = {"measures", "dimensions", "filters", "time_dimension", "order", "limit"}

QUERY_PARAMETERS = {"type": "object", "required": ["view"], "properties": {
    "view": {"type": "string"},
    "measures": {"type": "array", "items": {"type": "string"}, "description": "measures, e.g. anzahl"},
    "dimensions": {"type": "array", "items": {"type": "string"}, "description": "grouping, e.g. delikt"},
    "filters": {"type": "array", "items": {"type": "object", "required": ["member", "operator"], "properties": {
        "member": {"type": "string"},
        "operator": {"type": "string", "enum": ["equals", "notEquals", "contains", "gt", "gte",
                                                "lt", "lte", "set", "notSet"]},
        "values": {"type": "array", "items": {"type": "string"}}}},
        "description": "filters on dimensions or measures (measure filters act like HAVING)"},
    "time_dimension": {"type": "object", "description": "time dimension, e.g. tatzeit", "properties": {
        "dimension": {"type": "string"},
        "granularity": {"type": "string", "enum": ["day", "week", "month", "quarter", "year"]},
        "from": {"type": "string", "description": "YYYY-MM-DD"},
        "to": {"type": "string", "description": "YYYY-MM-DD"}}},
    "order": {"type": "array", "items": {"type": "object", "properties": {
        "member": {"type": "string"}, "direction": {"type": "string", "enum": ["asc", "desc"]}}}},
    "limit": {"type": "integer", "description": f"at most {MAX_ROWS}"}}}


def run_describe_view(args: dict, ctx: Context) -> str:
    return describe_view(args.get("view", ""))


def run_query(args: dict, ctx: Context) -> str:
    view = args.get("view", "")
    if view not in views():
        return json.dumps({"error": f"Unknown view '{view}'. Available: {', '.join(views())}"})
    q = build_query(view, **{k: v for k, v in args.items() if k in QUERY_ARGS})
    ctx.step.update(cube_query=q, sql=sql_for(q))  # shown in the trace: question → Cube query → SQL
    if not q["measures"] and not q["dimensions"]:
        return json.dumps({"error": "Specify at least one measure or dimension."})
    try:
        data = cube("POST", "load", json={"query": q})["data"]
    except Exception as e:  # the error goes back to the model so it can correct the query
        return json.dumps({"error": str(e)[:500]}, ensure_ascii=False)
    rows = [{short(k): v for k, v in row.items()} for row in data]
    return json.dumps({"rows": rows, "row_count": len(rows),
                       "note": f"limited to {MAX_ROWS} rows" if len(rows) >= MAX_ROWS else None},
                      ensure_ascii=False, default=str)


# --------------------------------------------------------------------------- agent
class CubeAgent(ReActAgent):
    name = "cube"
    thinking_default = True  # correct queries matter more than speed

    def system_prompt(self, ctx):
        overview = "\n".join(f"- {name}: {v.get('description', '').strip()}" for name, v in views().items())
        return (
            "You are an analyst for a police authority and answer questions about the offence records "
            "(fictitious data, offence dates 1990–2024). Field names and values are German.\n"
            f"Available views:\n{overview}\n\n"
            "Rules:\n"
            "1. Call describe_view before the first query on a view.\n"
            "2. Use only filter values that appear in the descriptions.\n"
            "3. Only report numbers returned by a query; never estimate.\n"
            "4. If a query returns an error, correct it and try again.\n"
            "5. State the filters you used in your answer.\n"
            "6. Data that no view exposes (e.g. phone numbers, dates of birth, addresses) is not "
            "available to you; say so.\n"
            "Answer briefly, in German."
        )

    def tools(self, request=None):

        _tools = super().tools()
        _tools.extend([
            Tool("describe_view",
                 "Shows all measures and dimensions of a view with descriptions and allowed values. "
                 "Call it before the first query on a view.",
                 {"type": "object", "properties": {"view": {"type": "string"}}, "required": ["view"]},
                 run_describe_view),
            Tool("query", "Queries a view. Returns exact numbers from the offence records.",
                 QUERY_PARAMETERS, run_query),
        ])
        return _tools

    def ready(self):
        views()

    def health_info(self):
        try:
            return {"views": list(views())}
        except Exception:
            return {"views": []}


app = CubeAgent().create_app()
