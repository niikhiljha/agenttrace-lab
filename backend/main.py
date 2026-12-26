"""FastAPI backend — imports the same engine the Vercel function runs."""
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
import trace as engine  # noqa: E402

app = FastAPI(title="AgentTrace Lab", version="1.0.0")


class TraceRequest(BaseModel):
    trace: Optional[Any] = None
    compare_trace: Optional[Any] = None
    sample: Optional[str] = None
    pricing: Optional[dict] = None


@app.get("/")
def index():
    return FileResponse(Path(__file__).resolve().parents[1] / "index.html")


@app.get("/api/trace")
def info():
    return {"ok": True, "samples": list(engine.SAMPLES)}


@app.post("/api/trace")
def analyse(req: TraceRequest):
    try:
        return engine.handle(req.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(400, str(e))
