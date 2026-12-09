"""Play a recorded run back through the real detector: no Docker, no services, same result every time.

    python scripts/playback.py                      # default: the gold run (F1 slow payment, F3 skipped step, F7 deploy)
    python scripts/playback.py fixcheck2 --speed 2  # faster (times to detect are then not comparable)
    python scripts/playback.py --no-dashboard       # detector only

The recorded raw log lines are re-sent to the detector's /ingest endpoint at their original pace
(shifted to "now"), and the injector's ground truth is posted when each fault starts and ends. The
detector parses, sessionizes, scores and groups them exactly as it does live, using the current
artifacts in artifacts/demo. Open http://localhost:8501 (Overview tab) while it runs.

If a detector is already listening on --api, playback starts a new run there instead of launching
one. Health-check alerts (B3) need live services, so they do not fire in playback.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from logpulse import store  # noqa: E402
from logpulse.paths import DEMO, RUNS  # noqa: E402

GOLD = "fixcheck2"
PY = sys.executable


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def up(api: str) -> bool:
    try:
        return httpx.get(f"{api}/api/status", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def wait_up(api: str, proc, timeout=120):
    t = time.time()
    while time.time() - t < timeout:
        if up(api):
            return
        if proc is not None and proc.poll() is not None:
            sys.exit(f"detector exited with code {proc.returncode}; see the output above")
        time.sleep(0.5)
    sys.exit(f"detector did not come up on {api}")


def load(run: str):
    path = RUNS / f"{run}.db"
    if not path.exists():
        sys.exit(f"no recorded run {path}; recorded runs: {', '.join(sorted(p.stem for p in RUNS.glob('*.db')))}")
    con = store.connect(path, readonly=True)
    lines = [dict(r) for r in con.execute(
        "SELECT ts, received_at, container, service, level, trace_id, msg FROM raw_lines ORDER BY received_at, id")]
    gt = [dict(r) for r in con.execute("SELECT * FROM ground_truth ORDER BY start_ts")]
    con.close()
    if not lines:
        sys.exit(f"run {run} has no log lines")
    return lines, gt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", nargs="?", default=GOLD, help=f"recorded run in data/demo/runs (default {GOLD})")
    ap.add_argument("--speed", type=float, default=1.0, help="1 = original pace (default)")
    ap.add_argument("--api", default="http://localhost:9000")
    ap.add_argument("--dashboard-port", type=int, default=8501)
    ap.add_argument("--no-dashboard", action="store_true")
    ap.add_argument("--exit", action="store_true", help="stop the servers this script started when playback ends")
    a = ap.parse_args()

    lines, gt = load(a.run)
    name = f"playback_{a.run}_{time.strftime('%H%M%S')}"
    procs = []
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    if up(a.api):
        say(f"detector already running on {a.api}: starting run '{name}' there")
        httpx.post(f"{a.api}/api/admin/reset", json={"run": name, "mode": "detect"}, timeout=900).raise_for_status()
    else:
        port = a.api.rsplit(":", 1)[-1]
        live_dir = DEMO / "playback"
        live_dir.mkdir(parents=True, exist_ok=True)
        say(f"starting the detector on port {port} (loads the model, ~10 s)")
        det = subprocess.Popen([PY, "-m", "uvicorn", "logpulse.online.ingest_api:app", "--port", port,
                                "--log-level", "warning"], cwd=ROOT,
                               env={**env, "LOGPULSE_RUN": name, "LOGPULSE_MODE": "detect", "SERVICE_URLS": "",
                                    "LOGPULSE_LIVE_RUNS": str(live_dir)})
        procs.append(det)
        wait_up(a.api, det)
    if not a.no_dashboard:
        try:
            httpx.get(f"http://localhost:{a.dashboard_port}", timeout=2)
            say(f"dashboard already running on :{a.dashboard_port}")
        except httpx.HTTPError:
            procs.append(subprocess.Popen([PY, "-m", "streamlit", "run", str(ROOT / "dashboard" / "app.py"),
                                           "--server.headless", "true", "--server.port", str(a.dashboard_port)],
                                          cwd=ROOT, env={**env, "API_URL": a.api},
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        say(f"dashboard: http://localhost:{a.dashboard_port}  (Overview tab, Run = ● live)")

    t0 = lines[0]["received_at"]
    dur = (lines[-1]["received_at"] - t0) / a.speed
    say(f"playing '{a.run}': {len(lines):,} lines, {dur / 60:.1f} min at {a.speed:g}x"
        + ("" if a.speed == 1 else "  (times to detect are only faithful at 1x)"))
    events = []  # (offset, kind, row)
    for f in gt:
        events.append(((f["start_ts"] - t0) / a.speed, "start", f))
        if f.get("end_ts"):
            events.append(((f["end_ts"] - t0) / a.speed, "end", f))
    events.sort(key=lambda e: e[0])
    T0 = time.time()
    shift = lambda ts: T0 + (ts - t0) / a.speed  # noqa: E731
    client = httpx.Client(timeout=30)
    i = 0
    last_note = 0.0
    try:
        while i < len(lines) or events:
            now = time.time() - T0
            while events and events[0][0] <= now:
                _, kind, f = events.pop(0)
                row = {**f, "start_ts": shift(f["start_ts"]), "run_id": name,
                       "end_ts": shift(f["end_ts"]) if kind == "end" else None}
                client.post(f"{a.api}/api/ground_truth", json=row).raise_for_status()
                code = str(f["type"]).split("_")[0]
                say(f"{'▶' if kind == 'start' else '■'} {code if f['type'] != 'deploy' else 'F7 deploy'} "
                    f"({f['type']}) on {f['target_service']} {'starts' if kind == 'start' else 'ends'}")
            batch = []
            while i < len(lines) and (lines[i]["received_at"] - t0) / a.speed <= now:
                r = lines[i]
                batch.append({"ts": shift(r["ts"]), "service": r["service"], "level": r["level"],
                              "trace_id": r["trace_id"], "msg": r["msg"], "container_name": r["container"]})
                i += 1
            if batch:
                client.post(f"{a.api}/ingest", json=batch).raise_for_status()
            if now - last_note >= 60:
                last_note = now
                say(f"  {now / 60:.0f} min · {i:,}/{len(lines):,} lines sent")
            time.sleep(0.2)
        time.sleep(8)  # let the last traces close and score
        client.post(f"{a.api}/api/admin/export", timeout=900)
        say(f"playback done; run exported to data/demo/runs/{name}.db")
        subprocess.run([PY, str(ROOT / "scripts" / "story.py"), name], cwd=ROOT, env=env)
        if procs and not a.exit:
            say("servers still running for the dashboard; press Ctrl+C to stop")
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
