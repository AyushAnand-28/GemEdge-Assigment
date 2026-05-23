# ui/server.py
# ---------------------------------------------------------------------------
# FastAPI dashboard server for the GeMScraper pipeline.
# Provides REST + WebSocket endpoints consumed by the browser UI.
#
# Start with:
#   python ui/server.py
# or (from the project root):
#   uvicorn ui.server:app --host 0.0.0.0 --port 8080 --reload
# ---------------------------------------------------------------------------

import asyncio
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Any

import pandas as pd
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# ── Project root on sys.path ─────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="GemEdge Scraper Dashboard", version="1.0.0")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ═══════════════════════════════════════════════════════════════════════════════
# WebSocket connection manager
# ═══════════════════════════════════════════════════════════════════════════════

class ConnectionManager:
    def __init__(self) -> None:
        self._conns: List[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._conns.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._conns.discard(ws) if hasattr(self._conns, "discard") else None
        if ws in self._conns:
            self._conns.remove(ws)

    async def broadcast(self, payload: dict) -> None:
        text = json.dumps(payload, ensure_ascii=False)
        dead: List[WebSocket] = []
        for ws in list(self._conns):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


ws_manager = ConnectionManager()


# ═══════════════════════════════════════════════════════════════════════════════
# Pipeline state
# ═══════════════════════════════════════════════════════════════════════════════

class PipelineState:
    IDLE      = "idle"
    RUNNING   = "running"
    COMPLETED = "completed"
    ERROR     = "error"

    def __init__(self) -> None:
        self.status: str = self.IDLE
        self.process: Optional[asyncio.subprocess.Process] = None
        self.log_buffer: List[str] = []
        self._MAX_BUFFER = 600

    @property
    def is_running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def add_log(self, line: str) -> None:
        self.log_buffer.append(line)
        if len(self.log_buffer) > self._MAX_BUFFER:
            self.log_buffer = self.log_buffer[-self._MAX_BUFFER:]


state = PipelineState()


# ═══════════════════════════════════════════════════════════════════════════════
# Async subprocess helper
# ═══════════════════════════════════════════════════════════════════════════════

async def _stream_process(process: asyncio.subprocess.Process, label: str) -> None:
    """Read stdout+stderr and broadcast every line to WS clients."""

    async def _read(stream: asyncio.StreamReader) -> None:
        while True:
            raw = await stream.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                state.add_log(line)
                await ws_manager.broadcast({"type": "log", "label": label, "text": line})

    await asyncio.gather(_read(process.stdout), _read(process.stderr))
    await process.wait()

    rc = process.returncode
    state.status = PipelineState.COMPLETED if rc == 0 else PipelineState.ERROR
    state.process = None

    await ws_manager.broadcast({
        "type": "done",
        "status": state.status,
        "returncode": rc,
        "label": label,
    })


# ═══════════════════════════════════════════════════════════════════════════════
# Helper: read stats from output CSV
# ═══════════════════════════════════════════════════════════════════════════════

def _quick_stats() -> Dict[str, Any]:
    for csv_path in [
        ROOT / "output" / "gem_bids_final.csv",
        ROOT / "output" / "mock_gem_bids.csv",
    ]:
        if csv_path.exists():
            try:
                df = pd.read_csv(csv_path)
                return {
                    "total_rows":   int(len(df)),
                    "total_bids":   int(df["bid_id"].nunique()),
                    "anomalies":    int(df.get("is_anomaly", pd.Series(dtype=bool)).sum()),
                    "data_file":    csv_path.name,
                }
            except Exception:
                pass
    return {"total_rows": 0, "total_bids": 0, "anomalies": 0, "data_file": None}


# ═══════════════════════════════════════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/", response_class=FileResponse)
async def serve_ui():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def api_status():
    stats = _quick_stats()
    checkpoint = ROOT / "checkpoints" / "progress.jsonl"
    cp_rows = 0
    if checkpoint.exists():
        try:
            cp_rows = sum(1 for _ in checkpoint.open(encoding="utf-8"))
        except Exception:
            pass
    return JSONResponse({
        "status":       state.status,
        "is_running":   state.is_running,
        "checkpoint_rows": cp_rows,
        **stats,
    })


@app.post("/api/start")
async def api_start(request: Request):
    if state.is_running:
        return JSONResponse({"error": "Scraper is already running."}, status_code=409)

    body = await request.json()
    cmd = [sys.executable, str(ROOT / "main.py")]
    if body.get("headful"):
        cmd.append("--headful")
    if body.get("clear"):
        cmd.append("--clear")
    count = body.get("count")
    if count:
        cmd += ["--count", str(int(count))]

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(ROOT),
    )
    state.process = process
    state.status  = PipelineState.RUNNING
    state.log_buffer.clear()

    asyncio.create_task(_stream_process(process, "scraper"))
    return JSONResponse({"ok": True, "pid": process.pid, "cmd": " ".join(cmd)})


@app.post("/api/mock")
async def api_mock(request: Request):
    if state.is_running:
        return JSONResponse({"error": "A process is already running."}, status_code=409)

    body  = await request.json()
    cmd   = [
        sys.executable, str(ROOT / "generate_mock_data.py"),
        "--bids", str(int(body.get("bids", 30))),
    ]
    seed = body.get("seed")
    if seed is not None:
        cmd += ["--seed", str(int(seed))]

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(ROOT),
    )
    state.process = process
    state.status  = PipelineState.RUNNING
    state.log_buffer.clear()

    asyncio.create_task(_stream_process(process, "mock"))
    return JSONResponse({"ok": True, "pid": process.pid})


@app.post("/api/stop")
async def api_stop():
    if not state.is_running:
        return JSONResponse({"error": "No process is running."}, status_code=400)
    state.process.terminate()
    return JSONResponse({"ok": True})


@app.post("/api/clear")
async def api_clear():
    if state.is_running:
        return JSONResponse({"error": "Stop the process first."}, status_code=409)
    cp = ROOT / "checkpoints" / "progress.jsonl"
    if cp.exists():
        cp.unlink()
    state.log_buffer.clear()
    return JSONResponse({"ok": True})


@app.get("/api/data")
async def api_data(source: str = "auto"):
    """Return rows from the output CSV as JSON for the data table."""
    paths = {
        "live": ROOT / "output" / "gem_bids_final.csv",
        "mock": ROOT / "output" / "mock_gem_bids.csv",
    }
    if source == "auto":
        path = paths["live"] if paths["live"].exists() else paths["mock"]
    else:
        path = paths.get(source, paths["mock"])

    if not path.exists():
        return JSONResponse({"rows": [], "columns": [], "total": 0, "file": None})

    try:
        df = pd.read_csv(path)
        # Round floats for clean display
        df = df.round(2)
        columns = list(df.columns)
        rows    = json.loads(df.fillna("").to_json(orient="records"))
        return JSONResponse({
            "rows":    rows,
            "columns": columns,
            "total":   len(rows),
            "file":    path.name,
        })
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/summary")
async def api_summary(source: str = "auto"):
    """Compute and return summary insight stats."""
    paths = {
        "live": ROOT / "output" / "gem_bids_final.csv",
        "mock": ROOT / "output" / "mock_gem_bids.csv",
    }
    if source == "auto":
        path = paths["live"] if paths["live"].exists() else paths["mock"]
    else:
        path = paths.get(source, paths["mock"])

    if not path.exists():
        return JSONResponse({"error": "No data file found."}, status_code=404)

    try:
        df = pd.read_csv(path)

        total_bids    = int(df["bid_id"].nunique())
        total_rows    = int(len(df))
        total_vendors = int(df["vendor_name"].nunique()) if "vendor_name" in df.columns else 0
        anomalies     = int(df["is_anomaly"].sum()) if "is_anomaly" in df.columns else 0

        # % bids with > 2 participants
        if "num_bidders" in df.columns:
            nb = pd.to_numeric(df.groupby("bid_id")["num_bidders"].first(), errors="coerce")
            pct_multi = round(float((nb > 2).mean() * 100), 1)
        else:
            pct_multi = None

        # L1 → L2 price gap
        gap_pct = None
        if "vendor_rank" in df.columns and "vendor_price" in df.columns:
            l1 = (df[df["vendor_rank"].astype(str).str.upper() == "L1"]
                  .set_index("bid_id")["vendor_price"])
            l2 = (df[df["vendor_rank"].astype(str).str.upper() == "L2"]
                  .set_index("bid_id")["vendor_price"])
            common = l1.index.intersection(l2.index)
            if len(common) > 0:
                l1n = pd.to_numeric(l1[common], errors="coerce")
                l2n = pd.to_numeric(l2[common], errors="coerce")
                gap_pct = round(float(((l2n - l1n) / l1n * 100).mean()), 2)

        # Repeat winners
        repeat_winners: Dict[str, int] = {}
        if "winner_name" in df.columns:
            wc = df.drop_duplicates("bid_id")["winner_name"].value_counts()
            repeat_winners = wc[wc > 1].head(8).to_dict()

        # Status breakdown
        status_counts: Dict[str, int] = {}
        if "status_flag" in df.columns:
            status_counts = df["status_flag"].value_counts().to_dict()

        # Top categories
        top_categories: Dict[str, int] = {}
        if "category" in df.columns:
            top_categories = (df.drop_duplicates("bid_id")["category"]
                              .value_counts().head(6).to_dict())

        return JSONResponse({
            "total_bids":              total_bids,
            "total_rows":              total_rows,
            "total_vendors":           total_vendors,
            "anomaly_count":           anomalies,
            "pct_more_than_2_bidders": pct_multi,
            "avg_l1_l2_gap_pct":       gap_pct,
            "repeat_winners":          repeat_winners,
            "status_counts":           status_counts,
            "top_categories":          top_categories,
            "file":                    path.name,
        })
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/logs")
async def api_logs():
    return JSONResponse({"logs": state.log_buffer})


# ═══════════════════════════════════════════════════════════════════════════════
# WebSocket endpoint
# ═══════════════════════════════════════════════════════════════════════════════

@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await ws_manager.connect(websocket)
    # Replay last 100 buffered log lines to the new client
    for line in state.log_buffer[-100:]:
        await websocket.send_text(json.dumps({"type": "log", "text": line}))
    # Send current status
    await websocket.send_text(json.dumps({"type": "status", "status": state.status}))
    try:
        while True:
            await websocket.receive_text()   # keep-alive ping from client
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)


# ═══════════════════════════════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    print("\n  GemEdge Dashboard -> http://localhost:8080\n")
    uvicorn.run(app, host="0.0.0.0", port=8080, reload=False)
