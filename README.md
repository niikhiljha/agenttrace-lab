# AgentTrace Lab: why did my AI agent get stuck, slow or expensive?

**Live: https://agenttrace-lab.vercel.app**

Your agent kept repeating itself. Or it took 40 seconds. Or it cost more
than it should.

Paste the log of that one run, meaning the list of steps it took. AgentTrace
shows where it got stuck, where the time went and what it cost. It also
tells you what to fix first. No sign-up, nothing stored. New here? The live page has
one-click examples, so you can see it work before pasting anything.

Built by **Nikhil Kumar Jha**, Software Engineer (Python · FastAPI · LangGraph · Graph RAG · MCP · AWS).

## What you get

- **Loops**. The same step running 3+ times with almost the same input,
 and two steps bouncing back and forth (A→B→A→B).
- **Errors and retries**. Steps that failed, then tried the exact same
 thing again.
- **Cost**. What each step cost, from built-in per-model prices (GPT,
 Claude, Gemini, Llama, DeepSeek. Or set your own). It also flags when
 each model call carries more and more text.
- **Where the time went**. Every step as a bar on a timeline, the slowest
 steps, dead time where nothing ran and the chain of steps that sets
 the total time.
- **Before vs after**. Paste a second run (say, after your fix) and see
 plainly whether it got faster, cheaper or neither.
- **Save it**. Download or copy a short summary (Markdown or JSON).
- **Three one-click examples**. A healthy run, an agent stuck in a loop,
 and errors with retries.

## What log formats work

```jsonc
// 1. Simple steps (also {"steps": [...]})
[{"name": "planner", "type": "llm", "model": "gpt-4o-mini",
 "duration_ms": 600, "tokens_in": 900, "tokens_out": 180},
 {"name": "web_search", "type": "tool", "duration_ms": 900,
 "input": {"q": "EV battery cost 2026"}}]

// 2. LangSmith-style {"runs": [{name, run_type, usage: {input_tokens, output_tokens}, ...}]}
// 3. OpenTelemetry  {"spans": [{name, spanId, parentSpanId,
//            startTimeUnixNano, endTimeUnixNano,
//            attributes: {"gen_ai.request.model": "...",
//                  "gen_ai.usage.input_tokens": 1000}}]}
```

Step fields: `name, type (llm/tool/agent/retriever), model, duration_ms`
or `start_ms/end_ms, tokens_in, tokens_out, status, error, input, id, parent`.

## Architecture

```
index.html     Single-page UI (no build step, mobile responsive)
api/trace.py    Analysis engine + Vercel serverless handler (pure stdlib)
backend/main.py   FastAPI backend importing the same engine module
tests/       unittest suite (samples, OTel, LangSmith, compare, errors)
```

The live API and the local FastAPI backend run the **same engine code**,
so what you test locally is what runs in production.

## Run locally

```bash
python -m unittest discover -s tests -v    # no dependencies needed
pip install -r requirements.txt
uvicorn backend.main:app --reload       # http://127.0.0.1:8000
```

## API

```bash
curl -X POST https://agenttrace-lab.vercel.app/api/trace \
 -H 'Content-Type: application/json' \
 -d '{"sample": "looping"}'
# or {"trace": [...]} · {"trace": [...], "compare_trace": [...]}
# optional: {"pricing": {"input_per_m": 2.5, "output_per_m": 10}}
```

Costs are estimates from per-model prices, good for comparing runs.
Set your own prices if you need exact billing.
