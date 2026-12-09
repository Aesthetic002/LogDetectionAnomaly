"""Story mode: replay a recorded run through the live pipeline, with narration.

The recorded raw lines are fed to the running Pipeline at their original pace (timestamps shifted
to now), and the injector's ground truth is added when each fault starts and ends, so the
detector parses, sessionizes, scores and groups them exactly as it does live. Chapters are built
from the run's ground truth: normal traffic, then one chapter per fault (and a short "aftermath"
pause after each), then the scoreboard. The dashboard's Overview tab shows the current chapter.

Started by POST /api/playback/start (dashboard button or scripts/playback.py).
"""
from __future__ import annotations

import threading
import time

from logpulse import store
from logpulse.paths import RUNS

GOLD_RUN = "fixcheck2"  # F1 slow payment, F3 skipped stock step, F7 deploy

NARRATION = {
    "normal": ("Normal traffic",
               "Four services handle checkouts. Every request writes about 15 log lines across gateway, orders, "
               "inventory and payment. LogPulse has learned which step normally follows which.",
               "The banner says All quiet. A rare-but-normal request (a restock) may show up as a held-back suspect: "
               "one odd request is not worth waking anyone."),
    "F1": ("Slow payment",
           "Payment now takes 3 s to answer; orders gives up after 2 s and retries. This failure prints errors, "
           "so the keyword alert will catch it too, and that is fair.",
           "An incident card “Payment is failing its callers… retry loop” within about 5 s. In Who caught it?, "
           "the keyword alert also gets a ✔."),
    "F2": ("Payment down",
           "The payment container is stopped, like a crashed pod. Loud failure: errors everywhere.",
           "Everyone catches this one, including the health check. LogPulse names payment as the culprit."),
    "F3": ("Stock step skipped: a silent failure",
           "A logic bug: orders forgets to reserve stock but still charges the card and completes the order. "
           "Customers get 200 OK. Not a single line says ERROR.",
           "Keyword, error-rate and health-check alerts stay ✘. LogPulse raises “Requests skipped the inventory "
           "step” with a SILENT FAILURE badge. This is the reason the project exists."),
    "F4": ("Retry storm",
           "The payment processor answers “busy” half the time instead of 2%. Each request retries; most still "
           "succeed in the end.",
           "Few error lines, so keyword alerting barely notices. LogPulse sees the same step repeating in one request."),
    "F5": ("Database exhaustion",
           "Postgres stops answering; inventory queries time out.",
           "The health check stays green (the services are up). LogPulse and the keyword alert fire."),
    "F6": ("Inventory frozen",
           "The inventory service hangs: it does not crash, it just stops answering.",
           "Requests stop at the inventory step. LogPulse flags the missing steps; the health check fires after 30 s."),
    "deploy": ("A deploy that rewords log messages",
               "A new payment version goes live. It rewords two log messages (“Charging card…” becomes “Charging "
               "customer card…”). Nothing is broken.",
               "Deploy check: vanilla DeepLog treats every reworded line as an anomaly and flags almost every request. "
               "LogPulse maps the new messages to the old ones and stays quiet."),
    "after": ("Aftermath",
              "The fault is over and traffic is healthy again.",
              "Read the incident card on the left: what broke, how many requests, and the raw evidence."),
    "end": ("The scoreboard",
            "Playback finished. The run is saved and can be opened again from the sidebar.",
            "Who caught it? on the right: each fault against each detector, then the deploy check and the false "
            "incidents. In the gold run no conventional alert catches the silent fault, and LogPulse flags the fewest "
            "requests during the deploy."),
}


def _code(fault_type: str) -> str:
    return "deploy" if fault_type == "deploy" else str(fault_type).split("_")[0]


def chapters(gt: list[dict], t0: float, t1: float) -> list[dict]:
    """[{start, end, key, title, say, watch}] in run-relative seconds."""
    out = []

    def add(start, key, fault=None):
        title, say, watch = NARRATION.get(key, NARRATION["normal"])
        if out:
            out[-1]["end"] = start
        out.append({"start": max(0.0, start), "end": None, "key": key, "title": title, "say": say,
                    "watch": watch, "fault": fault})

    add(0.0, "normal")
    for f in sorted(gt, key=lambda r: r["start_ts"]):
        code = _code(f["type"])
        add(f["start_ts"] - t0, code, f"{'F7' if code == 'deploy' else code} on {f['target_service']}")
        if f.get("end_ts"):
            add(f["end_ts"] - t0, "after")
    out[-1]["end"] = t1 - t0
    for n, c in enumerate(out, 1):
        c["n"] = n
    return out


class Player:
    def __init__(self, run: str, speed: float, get_pipeline, restart):
        path = RUNS / f"{run}.db"
        if not path.exists():
            raise FileNotFoundError(f"no recorded run {run}")
        con = store.connect(path, readonly=True)
        self.lines = [dict(r) for r in con.execute(
            "SELECT ts, received_at, container, service, level, trace_id, msg FROM raw_lines ORDER BY received_at, id")]
        self.gt = [dict(r) for r in con.execute("SELECT * FROM ground_truth ORDER BY start_ts")]
        con.close()
        if not self.lines:
            raise ValueError(f"run {run} has no log lines")
        self.run, self.speed = run, max(speed, 0.1)
        self.t0 = self.lines[0]["received_at"]
        self.t1 = self.lines[-1]["received_at"]
        self.chapters = chapters(self.gt, self.t0, self.t1)
        self.name = f"story_{run}_{time.strftime('%H%M%S')}"
        self.get_pipeline, self.restart = get_pipeline, restart
        self.stop_evt = threading.Event()
        self.started = None
        self.sent = 0
        self.finished = False
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    # ------------------------------------------------------------ control
    def start(self):
        self.restart(self.name)
        self.started = time.time()
        self.thread.start()

    def stop(self):
        self.stop_evt.set()

    @property
    def active(self) -> bool:
        return self.thread.is_alive()

    def elapsed(self) -> float:
        """Run-relative seconds played so far."""
        if self.started is None:
            return 0.0
        return min((time.time() - self.started) * self.speed, self.t1 - self.t0)

    def status(self) -> dict:
        el = self.elapsed()
        dur = self.t1 - self.t0
        cur = self.chapters[-1]
        for c in self.chapters:
            if c["start"] <= el < c["end"]:
                cur = c
                break
        if self.finished:
            title, say, watch = NARRATION["end"]
            cur = {"n": len(self.chapters) + 1, "key": "end", "title": title, "say": say, "watch": watch,
                   "start": dur, "end": dur, "fault": None}
        return {"active": self.active, "finished": self.finished, "error": self.error, "run": self.run,
                "name": self.name, "speed": self.speed, "elapsed_s": el, "duration_s": dur,
                "progress": el / dur if dur else 1.0, "lines_sent": self.sent, "lines_total": len(self.lines),
                "chapter": cur, "chapters": self.chapters}

    # ------------------------------------------------------------ feeding
    def _run(self):
        try:
            shift = lambda ts: self.started + (ts - self.t0) / self.speed  # noqa: E731
            events = []
            for f in self.gt:
                events.append((f["start_ts"], "start", f))
                if f.get("end_ts"):
                    events.append((f["end_ts"], "end", f))
            events.sort(key=lambda e: e[0])
            i = 0
            while (i < len(self.lines) or events) and not self.stop_evt.is_set():
                now_rel = (time.time() - self.started) * self.speed + self.t0
                p = self.get_pipeline()
                while events and events[0][0] <= now_rel:
                    _, kind, f = events.pop(0)
                    p.add_ground_truth({**f, "run_id": self.name, "start_ts": shift(f["start_ts"]),
                                        "end_ts": shift(f["end_ts"]) if kind == "end" else None})
                batch = []
                while i < len(self.lines) and self.lines[i]["received_at"] <= now_rel:
                    r = self.lines[i]
                    batch.append({"ts": shift(r["ts"]), "service": r["service"], "level": r["level"],
                                  "trace_id": r["trace_id"], "msg": r["msg"], "container_name": r["container"]})
                    i += 1
                if batch:
                    p.submit(batch)
                    self.sent += len(batch)
                time.sleep(0.2)
            if not self.stop_evt.is_set():
                time.sleep(8)  # let the last requests close and be scored
                self.get_pipeline().export(RUNS / f"{self.name}.db")
                self.finished = True
        except Exception as e:  # surfaced in /api/playback
            self.error = repr(e)
            raise
