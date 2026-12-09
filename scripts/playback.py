"""Story mode from the terminal: replay a recorded run through the real detector, narrated. No Docker.

    python scripts/playback.py                      # default: the gold run (F1 slow payment, F3 skipped step, F7 deploy)
    python scripts/playback.py fixcheck2 --speed 2  # faster (times to detect are then not comparable)
    python scripts/playback.py --no-dashboard       # detector only

Starts the detector (and the dashboard) if they are not running, then asks the detector to play the
run (POST /api/playback/start): the recorded raw log lines are fed through the pipeline at their
original pace and the injector's ground truth is added when each fault starts and ends. The same
story can be started from the dashboard sidebar ("Story mode"). Open http://localhost:8501, Overview tab.

Health-check alerts (B3) need live services, so they do not fire in playback.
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
from logpulse.online.playback import GOLD_RUN as GOLD  # noqa: E402
from logpulse.paths import DEMO, RUNS  # noqa: E402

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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", nargs="?", default=GOLD, help=f"recorded run in data/demo/runs (default {GOLD})")
    ap.add_argument("--speed", type=float, default=1.0, help="1 = original pace (default)")
    ap.add_argument("--api", default="http://localhost:9000")
    ap.add_argument("--dashboard-port", type=int, default=8501)
    ap.add_argument("--no-dashboard", action="store_true")
    ap.add_argument("--exit", action="store_true", help="stop the servers this script started when playback ends")
    a = ap.parse_args()

    if not (RUNS / f"{a.run}.db").exists():
        sys.exit(f"no recorded run {a.run}; recorded runs: {', '.join(sorted(p.stem for p in RUNS.glob('*.db')))}")
    procs = []
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    if up(a.api):
        say(f"detector already running on {a.api}")
    else:
        port = a.api.rsplit(":", 1)[-1]
        live_dir = DEMO / "playback"
        live_dir.mkdir(parents=True, exist_ok=True)
        say(f"starting the detector on port {port} (loads the model, ~10 s)")
        det = subprocess.Popen([PY, "-m", "uvicorn", "logpulse.online.ingest_api:app", "--port", port,
                                "--log-level", "warning"], cwd=ROOT,
                               env={**env, "LOGPULSE_RUN": "idle", "LOGPULSE_MODE": "detect", "SERVICE_URLS": "",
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

    try:
        st = httpx.post(f"{a.api}/api/playback/start", json={"run": a.run, "speed": a.speed}, timeout=900)
        st.raise_for_status()
        st = st.json()
        say(f"playing '{a.run}' as run '{st['name']}': {st['lines_total']:,} lines, "
            f"{st['duration_s'] / a.speed / 60:.1f} min at {a.speed:g}x"
            + ("" if a.speed == 1 else "  (times to detect are only faithful at 1x)"))
        seen = None
        while True:
            st = httpx.get(f"{a.api}/api/playback", timeout=30).json()
            ch = st.get("chapter") or {}
            if ch.get("n") != seen:
                seen = ch.get("n")
                say(f"[{ch.get('n')}/{len(st['chapters'])}] {ch.get('title')}: {ch.get('say')}")
                say(f"      watch: {ch.get('watch')}")
            if st.get("error"):
                sys.exit(f"playback failed: {st['error']}")
            if not st["active"]:
                break
            time.sleep(1)
        if not st.get("finished"):
            sys.exit("playback stopped before the end")
        say(f"playback done; run saved as data/demo/runs/{st['name']}.db")
        subprocess.run([PY, str(ROOT / "scripts" / "story.py"), st["name"]], cwd=ROOT, env=env)
        if procs and not a.exit:
            say("servers still running for the dashboard; press Ctrl+C to stop")
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        httpx.post(f"{a.api}/api/playback/stop", timeout=10)
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
