"""AgentTrace Lab engine. Pure stdlib.

Normalises agent run traces (simple steps format, LangSmith-style runs or
OpenTelemetry spans) and analyses them for loops, retries, latency and token
hotspots, cost, idle gaps and the critical path. The same module powers the
Vercel serverless handler below and the local FastAPI backend.
"""
import hashlib
import json
import re
from http.server import BaseHTTPRequestHandler

# USD per 1M tokens (input, output). Estimates only. Override per request.
PRICING = [
    ("gpt-4o-mini", 0.15, 0.60),
    ("gpt-4o", 2.50, 10.00),
    ("gpt-4.1-mini", 0.40, 1.60),
    ("gpt-4.1", 2.00, 8.00),
    ("o4-mini", 1.10, 4.40),
    ("claude-3-5-haiku", 0.80, 4.00),
    ("claude-haiku", 1.00, 5.00),
    ("claude-sonnet", 3.00, 15.00),
    ("claude-opus", 15.00, 75.00),
    ("gemini-2.5-flash", 0.30, 2.50),
    ("gemini-2.5-pro", 1.25, 10.00),
    ("llama", 0.20, 0.60),
    ("deepseek", 0.27, 1.10),
]
DEFAULT_RATE = (1.00, 4.00)


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _pick(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


def _signature(step):
    raw = json.dumps(step.get("args") if step.get("args") is not None
                     else step.get("input") or "", sort_keys=True, default=str)
    raw = re.sub(r"\d+", "#", raw.lower())[:400]
    return step["name"] + "|" + hashlib.sha1(raw.encode()).hexdigest()[:10]


def _price(model, override):
    if override and _num(override.get("input_per_m")) >= 0 and override.get("input_per_m") not in (None, ""):
        return _num(override.get("input_per_m")), _num(override.get("output_per_m"))
    m = (model or "").lower()
    for prefix, i, o in PRICING:
        if prefix in m:
            return i, o
    return DEFAULT_RATE


def _normalise_otel(spans):
    steps = []
    for s in spans:
        attrs = s.get("attributes") or {}
        if isinstance(attrs, list):  # OTLP key/value list form
            attrs = {a.get("key"): (a.get("value") or {}).get("stringValue",
                     (a.get("value") or {}).get("intValue")) for a in attrs}
        start = _num(_pick(s, "startTimeUnixNano", "start_time_unix_nano")) / 1e6
        end = _num(_pick(s, "endTimeUnixNano", "end_time_unix_nano")) / 1e6
        steps.append({
            "id": _pick(s, "spanId", "span_id"), "parent": _pick(s, "parentSpanId", "parent_span_id"),
            "name": _pick(s, "name", default="span"),
            "type": _pick(attrs, "gen_ai.operation.name", "span.kind", default="span"),
            "start_ms": start, "end_ms": end,
            "model": _pick(attrs, "gen_ai.request.model", "llm.model_name", "model"),
            "tokens_in": _num(_pick(attrs, "gen_ai.usage.input_tokens", "llm.token_count.prompt", default=0)),
            "tokens_out": _num(_pick(attrs, "gen_ai.usage.output_tokens", "llm.token_count.completion", default=0)),
            "status": "error" if str((s.get("status") or {}).get("code", "")).upper() in ("2", "STATUS_CODE_ERROR") else "ok",
            "input": _pick(attrs, "input.value", "gen_ai.prompt"),
        })
    return steps


def normalise(trace):
    """Accept: list of steps, {steps|runs|trace:[...]}, OTel {spans:[...]}."""
    if isinstance(trace, str):
        trace = json.loads(trace)
    if isinstance(trace, dict) and isinstance(trace.get("spans"), list):
        raw = _normalise_otel(trace["spans"])
    elif isinstance(trace, dict):
        raw = None
        for k in ("steps", "runs", "trace", "events", "spans"):
            if isinstance(trace.get(k), list):
                raw = trace[k]
                break
        if raw is None:
            raise ValueError("Expected a list of steps or an object with steps/runs/spans.")
    elif isinstance(trace, list):
        raw = trace
    else:
        raise ValueError("Trace must be a JSON list or object.")
    if not raw:
        raise ValueError("Trace has no steps.")
    if len(raw) > 2000:
        raise ValueError("Trace too large (max 2000 steps).")

    steps, cursor = [], 0.0
    for i, r in enumerate(raw):
        if not isinstance(r, dict):
            raise ValueError(f"Step {i + 1} is not an object.")
        usage = r.get("usage") or r.get("token_usage") or {}
        start = _pick(r, "start_ms", "startMs", "start")
        end = _pick(r, "end_ms", "endMs", "end")
        dur = _pick(r, "duration_ms", "durationMs", "latency_ms", "duration")
        if start is None:
            start = cursor
        start = _num(start)
        if end is not None:
            end = _num(end)
            dur = max(0.0, end - start)
        elif dur is not None:
            dur = max(0.0, _num(dur))
            end = start + dur
        else:
            dur, end = 0.0, start
        cursor = max(cursor, end)
        status = str(_pick(r, "status", "state", default="ok")).lower()
        if r.get("error"):
            status = "error"
        step = {
            "index": i,
            "id": str(_pick(r, "id", "run_id", "spanId", default=f"s{i + 1}")),
            "parent": (str(r["parent"]) if r.get("parent") else
                       str(r["parent_id"]) if r.get("parent_id") else None),
            "name": str(_pick(r, "name", "tool", "node", "operation", default=f"step-{i + 1}"))[:120],
            "type": str(_pick(r, "type", "kind", "run_type", default="step")).lower()[:30],
            "start_ms": round(start, 2), "end_ms": round(end, 2),
            "duration_ms": round(dur, 2),
            "model": _pick(r, "model", "model_name"),
            "tokens_in": int(_num(_pick(r, "tokens_in", "input_tokens", "prompt_tokens",
                                         default=_pick(usage, "input_tokens", "prompt_tokens", default=0)))),
            "tokens_out": int(_num(_pick(r, "tokens_out", "output_tokens", "completion_tokens",
                                          default=_pick(usage, "output_tokens", "completion_tokens", default=0)))),
            "status": "error" if status in ("error", "failed", "failure", "timeout") else "ok",
            "error": (str(r["error"])[:300] if r.get("error") else None),
            "input": _pick(r, "input", "args", "arguments", "query"),
            "args": _pick(r, "args", "arguments"),
        }
        step["signature"] = _signature(step)
        steps.append(step)

    # Rebase so the run starts at 0 (OTel epochs become readable offsets).
    base = min(s["start_ms"] for s in steps)
    if base:
        for s in steps:
            s["start_ms"] = round(s["start_ms"] - base, 2)
            s["end_ms"] = round(s["end_ms"] - base, 2)
    return steps


def _critical_path(steps):
    by_id = {s["id"]: s for s in steps}
    children = {}
    for s in steps:
        if s["parent"] in by_id:
            children.setdefault(s["parent"], []).append(s)
    memo = {}

    def best(s, seen):
        if s["id"] in memo:
            return memo[s["id"]]
        if s["id"] in seen:  # parent cycle guard
            return (s["duration_ms"], [s["name"]])
        kids = [best(c, seen | {s["id"]}) for c in children.get(s["id"], [])]
        if kids:
            total, path = max(kids, key=lambda x: x[0])
            res = (s["duration_ms"] + total, [s["name"]] + path)
        else:
            res = (s["duration_ms"], [s["name"]])
        memo[s["id"]] = res
        return res

    roots = [s for s in steps if s["parent"] not in by_id] or steps
    total, path = max((best(r, set()) for r in roots), key=lambda x: x[0])
    return {"duration_ms": round(total, 2), "path": path}


def analyse(trace, pricing_override=None):
    steps = normalise(trace)
    wall = max(s["end_ms"] for s in steps) - min(s["start_ms"] for s in steps)
    busy = sum(s["duration_ms"] for s in steps)
    for s in steps:
        ri, ro = _price(s["model"], pricing_override)
        s["cost_usd"] = round((s["tokens_in"] * ri + s["tokens_out"] * ro) / 1e6, 6)
        s["latency_share"] = round(100 * s["duration_ms"] / wall, 1) if wall else 0
        s.pop("args", None)
        if isinstance(s["input"], (dict, list)):
            s["input"] = json.dumps(s["input"], default=str)[:300]
        elif s["input"] is not None:
            s["input"] = str(s["input"])[:300]

    total_cost = round(sum(s["cost_usd"] for s in steps), 6)
    tokens_in = sum(s["tokens_in"] for s in steps)
    tokens_out = sum(s["tokens_out"] for s in steps)
    errors = [s for s in steps if s["status"] == "error"]
    by_type = {}
    for s in steps:
        t = by_type.setdefault(s["type"], {"steps": 0, "duration_ms": 0, "cost_usd": 0.0})
        t["steps"] += 1
        t["duration_ms"] = round(t["duration_ms"] + s["duration_ms"], 2)
        t["cost_usd"] = round(t["cost_usd"] + s["cost_usd"], 6)

    findings = []

    def add(sev, title, detail, fix):
        findings.append({"severity": sev, "title": title, "detail": detail, "fix": fix})

    # Loops: identical signature repeated.
    sig_groups = {}
    for s in steps:
        sig_groups.setdefault(s["signature"], []).append(s)
    for sig, group in sorted(sig_groups.items(), key=lambda kv: -len(kv[1])):
        if len(group) >= 3:
            add("critical" if len(group) >= 5 else "high",
                f"Possible loop: '{group[0]['name']}' ran {len(group)}× with near-identical input",
                f"Steps {[g['index'] + 1 for g in group]} repeat the same call; "
                f"{round(sum(g['duration_ms'] for g in group))} ms and "
                f"${sum(g['cost_usd'] for g in group):.4f} spent on repeats.",
                "Stop it repeating: set a limit on how many times this step may run, "
                "or make the result actually change what the agent does next.")
    # Name cycles A→B→A→B.
    names = [s["name"] for s in steps]
    for a in set(names):
        for b in set(names):
            if a < b:
                pairs = sum(1 for i in range(len(names) - 1)
                            if {names[i], names[i + 1]} == {a, b} and names[i] != names[i + 1])
                if pairs >= 4:
                    add("high", f"Going back and forth: '{a}' ↔ '{b}'",
                        f"The run bounces between these two steps {pairs} times without finishing.",
                        "Check whether each round brings anything new and set a hard limit on rounds.")
    # Retries after errors.
    for s in errors:
        later = [x for x in steps if x["index"] > s["index"] and x["name"] == s["name"]]
        if later:
            add("medium", f"'{s['name']}' errored then retried {len(later)}×",
                f"Step {s['index'] + 1} failed" + (f" ({s['error']})" if s["error"] else "") +
                f"; the same step ran again at step(s) {[x['index'] + 1 for x in later]}.",
                "Wait a bit longer between tries, change something before retrying and cap the attempts. Trying the exact same thing rarely fixes it.")
    if errors:
        add("high" if len(errors) >= 3 else "medium",
            f"{len(errors)} of {len(steps)} steps errored",
            "Failing: " + ", ".join(f"#{s['index'] + 1} {s['name']}" for s in errors[:8]) + ".",
            "Handle the failure inside that step, so one error makes the answer a bit worse instead of killing the whole run.")
    # Latency concentration.
    slowest = max(steps, key=lambda s: s["duration_ms"])
    if wall and slowest["duration_ms"] / wall > 0.5 and len(steps) > 2:
        add("medium", f"'{slowest['name']}' takes {slowest['latency_share']}% of the total time",
            f"Step {slowest['index'] + 1} took {round(slowest['duration_ms'])} ms of {round(wall)} ms.",
            "Start here. This is where your time goes. Try a smaller model, stream the reply, cache repeats or run its inputs side by side.")
    # Idle gaps between top-level sequential steps.
    ordered = sorted(steps, key=lambda s: s["start_ms"])
    gaps = [(ordered[i + 1]["start_ms"] - ordered[i]["end_ms"], ordered[i], ordered[i + 1])
            for i in range(len(ordered) - 1)]
    big = [g for g in gaps if wall and g[0] > 0.15 * wall]
    if big:
        g, prev, nxt = max(big, key=lambda x: x[0])
        add("low", f"Nothing happened for {round(g)} ms before '{nxt['name']}'",
            f"Nothing ran between step {prev['index'] + 1} ending and step {nxt['index'] + 1} starting.",
            "Look for something blocking, a slow start or a queue wait between these steps.")
    # Context growth across LLM calls.
    llm = [s for s in steps if s["tokens_in"] > 0]
    if len(llm) >= 3 and llm[0]["tokens_in"] and llm[-1]["tokens_in"] > 3 * llm[0]["tokens_in"]:
        add("medium", "Context ballooning. Each model call carries more text than the last",
            f"Input tokens grew {llm[0]['tokens_in']} → {llm[-1]['tokens_in']} "
            f"({llm[-1]['tokens_in'] / llm[0]['tokens_in']:.1f}×) over {len(llm)} calls.",
            "Summarise or trim the history, cap how much text tools return and pass links or IDs instead of whole documents.")
    # Token / cost hotspot.
    if total_cost > 0:
        pricey = max(steps, key=lambda s: s["cost_usd"])
        if pricey["cost_usd"] / total_cost > 0.5 and len(steps) > 2:
            add("low", f"'{pricey['name']}' is {round(100 * pricey['cost_usd'] / total_cost)}% of the total cost",
                f"${pricey['cost_usd']:.4f} of ${total_cost:.4f} (model: {pricey['model'] or 'unknown'}).",
                "Try a smaller model or a shorter prompt, for this step. Then check the answer is still good.")
    if not any(s["tokens_in"] or s["tokens_out"] for s in steps):
        add("info", "No token counts in this log",
            "Cost shows as $0 because no step says how many tokens it used.",
            "Add tokens_in / tokens_out to your model steps (or gen_ai.usage.* in OpenTelemetry) and we can price the run.")

    sev_weight = {"critical": 25, "high": 15, "medium": 8, "low": 3, "info": 0}
    score = max(0, 100 - sum(sev_weight[f["severity"]] for f in findings))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else "D" if score >= 40 else "F"
    findings.sort(key=lambda f: -sev_weight[f["severity"]])

    return {
        "score": score, "grade": grade,
        "summary": {
            "steps": len(steps), "wall_ms": round(wall, 2), "busy_ms": round(busy, 2),
            "parallelism": round(busy / wall, 2) if wall else 0,
            "tokens_in": tokens_in, "tokens_out": tokens_out,
            "cost_usd": total_cost, "errors": len(errors),
            "llm_calls": sum(1 for s in steps if s["type"] in ("llm", "chat", "model")),
            "tool_calls": sum(1 for s in steps if s["type"] in ("tool", "function")),
            "models": sorted({s["model"] for s in steps if s["model"]}),
        },
        "by_type": by_type,
        "critical_path": _critical_path(steps),
        "slowest": sorted(steps, key=lambda s: -s["duration_ms"])[:5],
        "findings": findings,
        "steps": steps,
    }


def compare(a, b, pricing_override=None):
    ra, rb = analyse(a, pricing_override), analyse(b, pricing_override)

    def delta(key, src="summary"):
        va, vb = ra[src][key], rb[src][key]
        pct = round(100 * (vb - va) / va, 1) if va else None
        return {"a": va, "b": vb, "delta": round(vb - va, 6), "pct": pct}

    return {
        "a": {k: ra[k] for k in ("score", "grade", "summary", "findings")},
        "b": {k: rb[k] for k in ("score", "grade", "summary", "findings")},
        "deltas": {k: delta(k) for k in ("wall_ms", "cost_usd", "tokens_in", "tokens_out", "steps", "errors")},
        "verdict": ("The second run is faster and cheaper" if rb["summary"]["wall_ms"] < ra["summary"]["wall_ms"]
                    and rb["summary"]["cost_usd"] <= ra["summary"]["cost_usd"] else
                    "The second run is slower or costlier. See the numbers below" if rb["summary"]["wall_ms"] > ra["summary"]["wall_ms"]
                    else "Mixed. Some things better, some worse. See the numbers below"),
    }


SAMPLES = {
    "healthy": [
        {"id": "root", "name": "research-agent", "type": "agent", "start_ms": 0, "end_ms": 4200},
        {"id": "p", "parent": "root", "name": "planner", "type": "llm", "model": "gpt-4o-mini", "start_ms": 0, "end_ms": 600, "tokens_in": 900, "tokens_out": 180, "input": "Plan research on EV batteries"},
        {"id": "s1", "parent": "root", "name": "web_search", "type": "tool", "start_ms": 650, "end_ms": 1500, "input": {"q": "EV battery cost 2026"}},
        {"id": "s2", "parent": "root", "name": "web_search", "type": "tool", "start_ms": 650, "end_ms": 1700, "input": {"q": "solid state battery timeline"}},
        {"id": "r", "parent": "root", "name": "retriever", "type": "retriever", "start_ms": 1750, "end_ms": 2050, "input": "battery cost drivers"},
        {"id": "w", "parent": "root", "name": "writer", "type": "llm", "model": "gpt-4o", "start_ms": 2100, "end_ms": 4100, "tokens_in": 5200, "tokens_out": 900, "input": "Write brief from sources"},
    ],
    "looping": [
        {"name": "router", "type": "llm", "model": "gpt-4o-mini", "duration_ms": 400, "tokens_in": 1200, "tokens_out": 60, "input": "decide next step"},
        {"name": "web_search", "type": "tool", "duration_ms": 900, "input": {"q": "best CRM pricing"}},
        {"name": "router", "type": "llm", "model": "gpt-4o-mini", "duration_ms": 420, "tokens_in": 2600, "tokens_out": 60, "input": "decide next step"},
        {"name": "web_search", "type": "tool", "duration_ms": 880, "input": {"q": "best CRM pricing"}},
        {"name": "router", "type": "llm", "model": "gpt-4o-mini", "duration_ms": 430, "tokens_in": 4100, "tokens_out": 60, "input": "decide next step"},
        {"name": "web_search", "type": "tool", "duration_ms": 910, "input": {"q": "best CRM pricing"}},
        {"name": "router", "type": "llm", "model": "gpt-4o-mini", "duration_ms": 450, "tokens_in": 5800, "tokens_out": 60, "input": "decide next step"},
        {"name": "web_search", "type": "tool", "duration_ms": 870, "input": {"q": "best CRM pricing"}},
        {"name": "router", "type": "llm", "model": "gpt-4o-mini", "duration_ms": 460, "tokens_in": 7900, "tokens_out": 80, "input": "decide next step"},
        {"name": "web_search", "type": "tool", "duration_ms": 900, "input": {"q": "best CRM pricing"}},
        {"name": "writer", "type": "llm", "model": "gpt-4o", "duration_ms": 3000, "tokens_in": 14000, "tokens_out": 700, "input": "summarise"},
    ],
    "failing": [
        {"name": "planner", "type": "llm", "model": "claude-sonnet-4", "duration_ms": 1200, "tokens_in": 3000, "tokens_out": 400, "input": "plan refund flow"},
        {"name": "orders_api", "type": "tool", "duration_ms": 2500, "status": "error", "error": "504 gateway timeout", "input": {"order": "A-1042"}},
        {"name": "orders_api", "type": "tool", "duration_ms": 2600, "status": "error", "error": "504 gateway timeout", "input": {"order": "A-1042"}},
        {"name": "orders_api", "type": "tool", "duration_ms": 2400, "input": {"order": "A-1042"}},
        {"name": "refund_llm", "type": "llm", "model": "claude-sonnet-4", "duration_ms": 5200, "tokens_in": 18000, "tokens_out": 1500, "input": "draft refund decision with full policy doc"},
    ],
}


def handle(payload):
    if not isinstance(payload, dict):
        raise ValueError("JSON object expected.")
    if payload.get("sample"):
        name = payload["sample"]
        if name not in SAMPLES:
            raise ValueError(f"Unknown sample '{name}'.")
        return {"sample": name, "trace": SAMPLES[name], "report": analyse(SAMPLES[name], payload.get("pricing"))}
    if "trace" not in payload:
        raise ValueError("Provide 'trace' (or 'sample').")
    if payload.get("compare_trace") is not None:
        return {"comparison": compare(payload["trace"], payload["compare_trace"], payload.get("pricing")),
                "report": analyse(payload["trace"], payload.get("pricing"))}
    return {"report": analyse(payload["trace"], payload.get("pricing"))}


class handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200, {"ok": True, "service": "agenttrace-lab",
                         "samples": list(SAMPLES),
                         "usage": "POST {trace: [...]} or {sample: 'looping'} or {trace, compare_trace}"})

    def do_POST(self):
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 2_000_000)
            payload = json.loads(self.rfile.read(length) or b"{}")
            self._send(200, handle(payload))
        except (ValueError, json.JSONDecodeError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:  # pragma: no cover
            self._send(500, {"error": f"internal: {e}"})

    def log_message(self, *args):
        pass
