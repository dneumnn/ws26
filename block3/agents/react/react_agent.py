"""React agent: the context engineering formula as a ReAct agent – and the base of all agents.

The context of every LLM call is assembled explicitly from the components of the formula
(Mei et al. 2025, arXiv 2507.13334; course map in brackets):

    C = A(c_instr, c_tools, c_mem, c_query, c_state)        with |C| ≤ budget

    c_instr  system prompt with rules          [Taktisches Wissen]
    c_tools  tool definitions                  [Taktisches Wissen]
    c_mem    previous chat turns               [Interaktionshistorie]
    c_query  the user's question               [Absicht]
    c_state  ReAct trace: thoughts, actions,   [Dynamischer Zustand]
             observations – observations carry
             the retrieved knowledge c_know    [Persistente Daten, Sem. Beschreibung, Allg. Wissen]

ReAct loop (Yao et al. 2023):  assemble C → LLM → tool call? → run tool → append observation to
c_state → repeat, until the LLM answers without a tool call or MAX_STEPS is reached.

Every agent derives from ReActAgent and only overrides what differs:

    class MyAgent(ReActAgent):
        name = "my"
        def system_prompt(self, ctx): ...      # c_instr
        def tools(self, request=None): ...     # c_tools (knowledge enters through them)
        def ready(self): ...                   # optional: raise if a data source is missing → HTTP 503
        def health_info(self): ...             # optional: extra fields for GET /health

    app = MyAgent().create_app()               # POST /ask, GET /health

Run standalone (demo tools: today, days_between, calculate):
    uvicorn react_agent:app --port 8001      docs: http://localhost:8001/docs

Settings (LLM_BASE_URL, LLM_MODEL, EMBED_BASE_URL, THINKING, MAX_STEPS, MAX_CONTEXT_CHARS, CORS_ORIGINS) come from the
environment or, for local runs, from the nearest .env file (block3/.env) via python-dotenv.
"""
import ast
from contextlib import asynccontextmanager
import json
import operator
import os
import sys
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Literal

from dotenv import find_dotenv, load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from openai import OpenAI
from pydantic import BaseModel, Field

import logging
logger = logging.getLogger("app")


# All settings live in block3/.env – there are no defaults in the code. Inside a container,
# docker compose passes them (env_file: .env). For local runs (without Docker) they are read from
# the nearest .env file above this module. Variables already set always win (override=False).
IN_CONTAINER = os.path.exists("/.dockerenv")
_dotenv = find_dotenv()
if not _dotenv and not IN_CONTAINER and "LLM_BASE_URL" not in os.environ:
    raise RuntimeError("No .env found: create it in block3/ with 'cp .env.example .env'.")
load_dotenv(_dotenv, override=False)


DOCKER_HOSTS = ("host.docker.internal", "rustfs", "cube", "oxigraph")


def local_url(url: str) -> str:
    """Configured URLs target the containers (host.docker.internal, rustfs:9000, cube:4000, ...).
    A local run (uvicorn without Docker) reaches the same services via localhost on the same port."""
    if IN_CONTAINER:
        return url
    for host in DOCKER_HOSTS:
        url = re.sub(rf"//{re.escape(host)}(?=[:/]|$)", "//localhost", url)
    return url


def llm_base_url() -> str:
    """OpenAI-compatible endpoint of Ollama/oMLX."""
    return local_url(os.environ["LLM_BASE_URL"])


def embed_base_url() -> str:
    """OpenAI-compatible endpoint of the embedding model – may be a different engine than the LLM."""
    return local_url(os.environ["EMBED_BASE_URL"])

# Thinking off: Ollama reads reasoning_effort, oMLX reads chat_template_kwargs (each ignores the other).
NO_THINKING = {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
HISTORY_TURNS = 6


def env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


# --------------------------------------------------------------------------- API models
class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class Question(BaseModel):
    question: str
    history: list[Message] = Field(default_factory=list, description="previous chat turns (c_mem)")


class Answer(BaseModel):
    answer: str
    steps: list[dict] = Field(default_factory=list, description="ReAct trace: one entry per tool call")
    sources: list[str] = Field(default_factory=list, description="documents the answer is based on")
    context_chars: dict = Field(default_factory=dict,
                                description="size of each context component in the last LLM call")
    duration_s: float = 0.0


# --------------------------------------------------------------------------- tools
@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[[dict, "Context"], str]

    def schema(self) -> dict:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


# --------------------------------------------------------------------------- the context
@dataclass
class Context:
    """C = A(c_instr, c_tools, c_mem, c_query, c_state) for one request."""
    request: Question
    instr: str = ""                                    # c_instr  – Taktisches Wissen
    tools: dict = field(default_factory=dict)          # c_tools  – Taktisches Wissen
    mem: list = field(default_factory=list)            # c_mem    – Interaktionshistorie
    query: str = ""                                    # c_query  – Absicht
    state: list = field(default_factory=list)          # c_state  – Dynamischer Zustand (incl. c_know)
    budget: int = 12000                                # remaining characters for observations
    sources: list = field(default_factory=list)        # documents seen in observations
    step: dict = field(default_factory=dict)           # extra fields a tool attaches to the current step

    def assemble(self) -> list[dict]:
        """The assembly function A: the order is stable parts first, changing parts last."""
        return ([{"role": "system", "content": self.instr}]
                + self.mem
                + [{"role": "user", "content": self.query}]
                + self.state)

    def sizes(self) -> dict:
        size = lambda msgs: sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", "")))
                                for m in msgs)
        s = {"instr": len(self.instr),
             "tools": len(json.dumps([t.schema() for t in self.tools.values()], ensure_ascii=False)),
             "mem": size(self.mem), "query": len(self.query), "state": size(self.state)}
        s["total"] = sum(s.values())
        return s

    def add_sources(self, *documents: str):
        for doc in documents:
            if doc and doc not in self.sources:
                self.sources.append(doc)


# --------------------------------------------------------------------------- the ReAct agent
class ReActAgent:
    name = "react"
    question_model = Question     # subclasses may extend the request (e.g. a retrieval mode)
    thinking_default = False      # overridable per container with THINKING=true|false

    def __init__(self):
        self.model = os.environ["LLM_MODEL"]
        self.thinking = env_flag("THINKING", self.thinking_default)
        self.max_steps = int(os.environ["MAX_STEPS"])
        self.max_context_chars = int(os.environ["MAX_CONTEXT_CHARS"])
        self.llm = OpenAI(base_url=llm_base_url(), api_key="local", timeout=300)

    # ---- hooks for subclasses -------------------------------------------------------------
    def system_prompt(self, ctx: Context) -> str:
        return ("You are a helpful assistant. Use a tool whenever it gives you facts or exact results "
                "you do not have; never guess them. Answer briefly, in German.")

    def tools(self, request: Question | None = None) -> list[Tool]:
        """Demo tools of the standalone react agent: knowledge the model cannot have (today's date)
        and exact work it does badly (date arithmetic, arithmetic). Subclasses replace them."""
        return [
            Tool("today", "Returns today's date (ISO 8601). The model itself does not know it.",
                 {"type": "object", "properties": {}},
                 lambda args, ctx: date.today().isoformat()),
            Tool("days_between", "Number of days between two dates (YYYY-MM-DD).",
                 {"type": "object", "required": ["start", "end"],
                  "properties": {"start": {"type": "string"}, "end": {"type": "string"}}},
                 lambda args, ctx: str(days_between(args.get("start", ""), args.get("end", "")))),
            Tool("calculate", "Evaluates an arithmetic expression exactly, e.g. '(17 + 4) * 3'.",
                 {"type": "object", "required": ["expression"],
                  "properties": {"expression": {"type": "string"}}},
                 lambda args, ctx: str(safe_eval(args.get("expression", "")))),
        ]

    def ready(self) -> None:
        """Raise an exception if a required data source is not available."""

    def health_info(self) -> dict:
        return {}

    # ---- context ------------------------------------------------------------------------------
    def build_context(self, request: Question) -> Context:
        ctx = Context(request=request, query=request.question, budget=self.max_context_chars,
                      mem=[m.model_dump() for m in request.history[-HISTORY_TURNS:]],
                      tools={t.name: t for t in self.tools(request)})
        ctx.instr = self.system_prompt(ctx)
        return ctx

    # ---- ReAct loop ---------------------------------------------------------------------------
    def run(self, request: Question) -> Answer:
        ctx = self.build_context(request)
        kwargs = {"tools": [t.schema() for t in ctx.tools.values()]} if ctx.tools else {}
        trace = []

        for _ in range(self.max_steps):
            logger.info(ctx.assemble())
            response = self.llm.chat.completions.create(                     # Thought (+ Action)
                model=self.model, messages=ctx.assemble(), temperature=0.1,
                extra_body={} if self.thinking else NO_THINKING, **kwargs)
            msg = response.choices[0].message

            logger.info(msg)

            if not msg.tool_calls:                                           # no action → answer
                return Answer(answer=msg.content or "", steps=trace, sources=ctx.sources,
                              context_chars=ctx.sizes())

            calls = [{"id": tc.id or str(uuid.uuid4()), "type": "function",
                      "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                     for tc in msg.tool_calls]
            ctx.state.append({"role": "assistant", "content": msg.content or "", "tool_calls": calls})

            for call in calls:                                               # Action → Observation
                name = call["function"]["name"]
                ctx.step = {}
                try:
                    args = json.loads(call["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args, observation = {}, "Arguments are not valid JSON."
                else:
                    observation = self.call_tool(ctx, name, args)
                observation = self.fit_budget(ctx, observation)
                trace.append({"thought": msg.content or None, "tool": name, "arguments": args,
                              **ctx.step, "observation": observation[:2000]})
                ctx.state.append({"role": "tool", "tool_call_id": call["id"], "content": observation})

        return Answer(answer=f"Stopped after {self.max_steps} steps without an answer.",
                      steps=trace, sources=ctx.sources, context_chars=ctx.sizes())

    def call_tool(self, ctx: Context, name: str, args: dict) -> str:
        tool = ctx.tools.get(name)
        if tool is None:
            return f"Unknown tool '{name}'. Available: {', '.join(ctx.tools) or 'none'}."
        try:
            return tool.run(args, ctx)
        except Exception as e:  # the error goes back to the model so it can correct itself
            return f"Tool error: {type(e).__name__}: {str(e)[:500]}"

    @staticmethod
    def fit_budget(ctx: Context, observation: str) -> str:
        """|C| ≤ budget: all observations of one request share MAX_CONTEXT_CHARS."""
        if ctx.budget <= 0:
            return "[context budget exhausted – answer with the information you already have]"
        if len(observation) > ctx.budget:
            observation = observation[:ctx.budget] + "\n[… truncated to the context budget]"
        ctx.budget -= len(observation)
        return observation

    # ---- web service ----------------------------------------------------------------------------
    def create_app(self) -> FastAPI:

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            handler = logging.StreamHandler(sys.stdout)
            handler.setFormatter(
                logging.Formatter("%(levelname)s:     %(name)s - %(message)s")
            )
            logger.handlers = [handler]
            logger.setLevel(logging.INFO)
            logger.propagate = False

            logger.info("LLM-Provider %s", llm_base_url())
            logger.info("Embeddings   %s", embed_base_url())
            logger.info("LLM-Model    %s", os.environ["LLM_MODEL"])

            yield

        app = FastAPI(title=f"Mini-Palantir · {self.name} agent", lifespan=lifespan)
        
        # CORS: lets a browser chat client (other port or opened as file) call the agent.
        # CORS_ORIGINS is a comma-separated list; default "*" is fine for a local teaching setup.
        origins = [o.strip() for o in os.environ["CORS_ORIGINS"].split(",") if o.strip()]
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                           allow_headers=["Content-Type"])
        agent, request_model = self, self.question_model

        @app.post("/ask", response_model=Answer)
        def ask(req: request_model):

            logger.info(req)
            try:
                agent.ready()
            except Exception as e:
                raise HTTPException(503, f"{agent.name} agent not ready: {e}")
            t0 = time.time()
            answer = agent.run(req)
            answer.duration_s = round(time.time() - t0, 1)
            return answer

        @app.get("/health")
        def health():
            try:
                agent.ready()
                status = "ok"
            except Exception as e:
                status = f"not ready: {e}"
            return {"agent": agent.name, "status": status, "model": agent.model, "thinking": agent.thinking,
                    "tools": [t.name for t in agent.tools()], **agent.health_info()}

        return app


# --------------------------------------------------------------------------- helpers for the demo tools
_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
              ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
              ast.USub: operator.neg, ast.UAdd: operator.pos}


def safe_eval(expression: str) -> float:
    """Arithmetic only (numbers, + - * / // % **, brackets) – no names, no calls."""
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](ev(node.operand))
        raise ValueError("only numbers and + - * / // % ** are allowed")
    return ev(ast.parse(expression, mode="eval"))


def days_between(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


app = ReActAgent().create_app()
