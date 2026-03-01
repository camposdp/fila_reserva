from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .models import RunRequest, SimulationConfig, StreamRequest
from .simulator import RestaurantSimulator, aggregate_reports


BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="Simulador de Filas para Restaurante",
    version="1.0.0",
    description=(
        "Simulação configurável de filas de restaurante com reservas, grupos, buffet e "
        "alocação de mesas por capacidade."
    ),
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/default-config")
def default_config() -> dict:
    return SimulationConfig().model_dump()


@app.post("/api/simulate")
def run_simulation(request: RunRequest) -> dict:
    reports = []
    timeseries = []

    for idx in range(request.replications):
        seed = request.config.seed + idx
        sim = RestaurantSimulator(request.config, seed=seed)
        result = sim.run(
            include_timeseries=request.include_timeseries and idx == 0,
            snapshot_interval_minutes=request.config.snapshot_interval_minutes,
        )
        reports.append(result["report"])
        if idx == 0 and request.include_timeseries:
            timeseries = result["timeseries"]

    if request.replications == 1:
        return {
            "mode": "single_run",
            "replications": 1,
            "report": reports[0],
            "aggregate": aggregate_reports(reports),
            "timeseries": timeseries,
        }

    return {
        "mode": "monte_carlo",
        "replications": request.replications,
        "aggregate": aggregate_reports(reports),
        "report_sample": reports[0],
        "timeseries_sample": timeseries,
    }


@app.websocket("/ws/simulate")
async def stream_simulation(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        payload = await websocket.receive_json()
        request = StreamRequest.model_validate(payload)

        sim = RestaurantSimulator(request.config, seed=request.config.seed)
        interval = request.config.snapshot_interval_minutes
        delay_seconds = (interval * request.base_ms_per_sim_minute) / max(request.speed, 0.05) / 1000.0

        for snapshot in sim.iter_snapshots(snapshot_interval_minutes=interval):
            await websocket.send_json({"type": "snapshot", "snapshot": snapshot})
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)

        await websocket.send_json({"type": "final", "report": sim.build_report()})
    except WebSocketDisconnect:
        return
    except Exception as exc:  # pragma: no cover - defensive path for runtime payload issues
        await websocket.send_json({"type": "error", "message": str(exc)})
    finally:
        try:
            await websocket.close()
        except RuntimeError:
            pass
