# AgentTrace Lab — Debug Agent Runs: Loops, Cost, Latency

**Live: https://agenttrace-lab.vercel.app**

Your LangGraph / multi-agent run looped, burned tokens, or took 40 seconds.
AgentTrace Lab tells you exactly why — paste the run trace, get a health
score, a latency waterfall, cost breakdown, critical path, and a concrete
fix for every finding. No sign-up, nothing stored.

Built by **Nikhil Kumar Jha**, Software Engineer (Python · FastAPI · LangGraph · Graph RAG · MCP · AWS).

## What it does

- **Loop detection** — the same tool/node called 3+ times with near-identical
  input, plus A→B→A→B ping-pong cycles between router nodes.
- **Retry & error analysis** — steps that errored and retried identically,
  error rate, and which nodes are failing.
- **Cost & token hotspots** — per-step cost from a built-in per-model price
  table (GPT, Claude, Gemini, Llama, DeepSeek; overridable per request),
  context-ballooning detection when input tokens grow across LLM calls.
- **Latency waterfall + critical path** — every step on a timeline,
  parallelism factor (busy ÷ wall), idle-gap detection, slowest steps, and
  the longest parent→child chain that actually bounds your run.
- **A/B comparison** — paste a second run (e.g. after your fix) and get
  wall-time / cost / token / error deltas with a verdict.
- **Exports** — Markdown or JSON report download, copy-to-clipboard.
- **Three one-click samples** — healthy parallel research agent, a looping
  agent, and a failing API with a retry storm.

## Accepted trace formats

```jsonc
// 1. Simple steps (also {"steps": [...]})
[{"name": "planner", "type": "llm", "model": "gpt-4o-mini",
  "duration_ms": 600, "tokens_in": 900, "tokens_out": 180},
 {"name": "web_search", "type": "tool", "duration_ms": 900,
  "input": {"q": "EV battery cost 2026"}}]

// 2. LangSmith-style  {"runs": [{name, run_type, usage: {input_tokens, output_tokens}, ...}]}
// 3. OpenTelemetry    {"spans": [{name, spanId, parentSpanId,
//                       startTimeUnixNano, endTimeUnixNano,
//                       attributes: {"gen_ai.request.model": "...",
//                                    "gen_ai.usage.input_tokens": 1000}}]}
```

Step fields: `name, type (llm/tool/agent/retriever), model, duration_ms`
or `start_ms/end_ms, tokens_in, tokens_out, status, error, input, id, parent`.

## Architecture

```
index.html          Single-page UI (no build step, mobile responsive)
api/trace.py        Analysis engine + Vercel serverless handler (pure stdlib)
backend/main.py     FastAPI backend importing the same engine module
tests/              unittest suite (samples, OTel, LangSmith, compare, errors)
```

The deployed serverless API and the local FastAPI backend import the **same
engine module**, so production behaviour and local behaviour cannot drift apart.

## Run locally

```bash
python -m unittest discover -s tests -v        # no dependencies needed
pip install -r requirements.txt
uvicorn backend.main:app --reload              # http://127.0.0.1:8000
```

## API

```bash
curl -X POST https://agenttrace-lab.vercel.app/api/trace \
  -H 'Content-Type: application/json' \
  -d '{"sample": "looping"}'
# or {"trace": [...]}  ·  {"trace": [...], "compare_trace": [...]}
# optional: {"pricing": {"input_per_m": 2.5, "output_per_m": 10}}
```

Cost figures are per-model estimates for relative comparison — override the
pricing for exact billing.
