"""One-command demo (~8 min): known-good scenarios from the demo script in docs/12.

    python scripts/demo.py            # then open http://localhost:8501 (and :9000/ui)
    python scripts/demo.py faults_rest --faults F2 F4 F5 F6   # measure other faults, 60 s each, 30 s apart
    python scripts/demo.py quiet_2h --fault-free 120 --rate 20  # no faults: false incidents per hour (O3)

  0:00  warm-up, normal traffic (topology all green)
  1:00  F1 Slow payment        error-visible: keyword alert AND our model fire
  2:30  F3 Skip stock step     silent: no ERROR line, keyword / error-rate stay dark, our model fires
  4:00  F7 Deploy reworded logs  vanilla DeepLog alerts on every request, ours stays calm
  6:30  restore, run exported + scored, incident reports written
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
# Host ports can be moved if Windows has reserved 9000/9100: DETECTOR_PORT / CHAOS_PORT (same as docker compose)
DET = f"http://localhost:{os.environ.get('DETECTOR_PORT', '9000')}"
CHAOS = f"http://localhost:{os.environ.get('CHAOS_PORT', '9100')}"
STEPS = [(60, None, 0), (0, "F1", 60), (30, None, 0), (0, "F3", 60), (30, None, 0), (0, "F7", 150), (30, None, 0)]


def steps_for(faults, dur, gap):
    """Warm-up, then each fault for `dur` s (F7: 150 s) with `gap` s of normal traffic after it."""
    out = [(60, None, 0)]
    for f in faults:
        out += [(0, f, 150 if f == "F7" else dur), (gap, None, 0)]
    return out


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", nargs="?", default=time.strftime("demo_%H%M"))
    ap.add_argument("--faults", nargs="+", help="fault ids in order (default: the F1, F3, F7 demo)")
    ap.add_argument("--dur", type=int, default=60, help="seconds per fault (F7 always 150)")
    ap.add_argument("--gap", type=int, default=30, help="seconds of normal traffic after each fault")
    ap.add_argument("--fault-free", type=float, metavar="MIN", help="no faults at all: MIN minutes of normal traffic")
    ap.add_argument("--rate", type=float, default=10, help="requests per second (the measurement protocol uses 20)")
    args = ap.parse_args()
    run = args.run
    if args.fault_free:
        steps = [(int(args.fault_free * 60), None, 0)]
    else:
        steps = steps_for(args.faults, args.dur, args.gap) if args.faults else STEPS
    httpx.post(f"{CHAOS}/restore", timeout=120)
    httpx.post(f"{DET}/api/admin/reset", json={"run": run, "mode": "detect"}, timeout=900).raise_for_status()
    total = sum(w + d for w, _, d in steps) + 10
    load = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "load.py"), "--rate", str(args.rate), "--duration", str(total)],
                            stdout=subprocess.DEVNULL)
    say(f"run '{run}' started — dashboard http://localhost:8501 · React page {DET}/ui")
    for wait, fault, dur in steps:
        if wait:
            say(f"normal traffic {wait}s")
            time.sleep(wait)
        if fault:
            if fault == "F7":
                httpx.post(f"{CHAOS}/faults/F7", params={"run": run}, timeout=120).raise_for_status()
                say("F7 deploy payment:v2 (reworded logs) — watch vanilla vs ours")
                time.sleep(dur)
                httpx.post(f"{CHAOS}/faults/F7/end", timeout=120)
                say("F7 rolled back")
            else:
                httpx.post(f"{CHAOS}/faults/{fault}", params={"duration": dur, "run": run}, timeout=120).raise_for_status()
                say(f"{fault} injected for {dur}s")
                time.sleep(dur)
    load.wait()
    time.sleep(8)
    httpx.post(f"{DET}/api/admin/export", timeout=900)
    say("exported; scoring")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "demo_summary.py"), run])
    subprocess.run([sys.executable, str(ROOT / "scripts" / "story.py"), run])
    subprocess.run([sys.executable, str(ROOT / "scripts" / "incident_report.py"), "--run", run])


if __name__ == "__main__":
    main()
