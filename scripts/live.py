"""Live demo in one command: a fresh run plus steady checkout traffic until Ctrl+C.

    .venv/Scripts/python scripts/live.py

Then open http://localhost:8501, Live tab, "7 · Fault control", and click a fault
(click it again to end it early). Ctrl+C here stops the traffic and restores every fault.
The Docker stack must be running. The detector port comes from DETECTOR_PORT, else 9000,
else 7900 (used where Windows reserves 9000).
"""
import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load import main as load_main  # noqa: E402


def find_detector() -> str:
    ports = [os.environ["DETECTOR_PORT"]] if os.environ.get("DETECTOR_PORT") else ["9000", "7900"]
    for port in ports:
        url = f"http://localhost:{port}"
        try:
            httpx.get(f"{url}/api/status", timeout=5).raise_for_status()
            return url
        except httpx.HTTPError:
            continue
    sys.exit(f"No detector on port {' or '.join(ports)}. Start Docker Desktop and the stack first "
             "(docs/17 - How to Run, section 1).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run", nargs="?", default=time.strftime("live_%H%M"))
    ap.add_argument("--rate", type=float, default=10)
    a = ap.parse_args()

    det = find_detector()
    httpx.post(f"{det}/api/playback/stop", timeout=30)          # in case a story is playing
    httpx.post(f"{det}/api/faults/restore", timeout=120)        # start from a healthy system
    httpx.post(f"{det}/api/admin/reset", json={"run": a.run, "mode": "detect"}, timeout=900).raise_for_status()
    print(f"Live run '{a.run}' started: {a.rate:g} checkouts per second.")
    print("Open http://localhost:8501 -> Live tab -> 'Fault control' and click a fault.")
    print("Press Ctrl+C here to stop the traffic.", flush=True)
    try:
        asyncio.run(load_main("http://localhost:8000", a.rate, 0, 42))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            httpx.post(f"{det}/api/faults/restore", timeout=120)
        except httpx.HTTPError:
            pass
        print("Traffic stopped; all faults restored.")
