"""Incidents: what a person gets paged for (docs/20, objective O3 and O4).

The detectors flag single requests. On call nobody wants 900 pages for one bad deploy, and one odd
request (a rare restock) is not worth waking anyone. So alerts are grouped:

1. **Blame.** Each alert is assigned to the service it is about: an error about a downstream call
   ("Payment call timed out") blames that downstream, anything else stays with the service that
   logged it.
2. **Group.** Per blamed service, alerts less than ``gap`` seconds apart belong to one incident.
3. **Confirm.** An incident is *confirmed* (paged) once ``min_traces`` distinct requests agree within
   ``window`` seconds, or as soon as one request shows an error message never seen in training.
   Until then it is a *suspect* (shown, not paged). Baseline detectors (keyword, error rate, health
   check) already aggregate on their own, so each of their alerts confirms immediately.

``explain`` turns a confirmed incident into a plain-English card: what broke, where, how many
requests, whether anything printed an error, which conventional alert also fired, and the raw lines.

Pure functions over a run DB: they work the same on the live run and on any recorded run.
"""
from __future__ import annotations

import json
import re
from collections import Counter, deque
from pathlib import Path

import pandas as pd

GAP = 30.0
WINDOW = 30.0
MIN_TRACES = 3
BASELINE_DETECTORS = {"B1_keyword", "B2_error_rate", "B3_health"}
KEYWORD_RE = re.compile(r"ERROR|Exception|Traceback|timeout|failed", re.I)
CALL_RE = re.compile(r"^Calling (\w+)")
BLAME_RE = re.compile(r"^(Payment|Inventory|Orders) (call timed out|service unreachable|service call failed|"
                      r"returned status)")
DETECTOR_NAME = {"B1_keyword": "Keyword alert", "B2_error_rate": "Error-rate threshold", "B3_health": "Health check",
                 "deeplog_vanilla": "Vanilla DeepLog", "deeplog_full": "LogPulse", "rf": "Random Forest"}


def blamed_service(service: str, template: str | None) -> str:
    """An error about a downstream call blames that downstream; anything else stays with the
    service that logged it (e.g. F3's out-of-order 'Calling payment' stays on orders)."""
    m = BLAME_RE.match(template if isinstance(template, str) else "")
    return m.group(1).lower() if m else service


# ------------------------------------------------------------------ grouping
def _valid_trace(t) -> bool:
    return isinstance(t, str) and t not in ("", "-")


def group(alerts: pd.DataFrame, detector: str, gap=GAP, window=WINDOW, min_traces=MIN_TRACES) -> list[dict]:
    """Group one detector's alerts into incidents. ``alerts`` needs id, detector, ts, trace_id,
    service, observed_template, reason."""
    a = alerts[alerts["detector"] == detector].sort_values(["ts", "id"])
    if a.empty:
        return []
    need = 1 if detector in BASELINE_DETECTORS else min_traces
    a = a.assign(blamed=[blamed_service(s, t) for s, t in zip(a["service"], a["observed_template"])],
                 unit=[t if _valid_trace(t) else f"a{i}" for t, i in zip(a["trace_id"], a["id"])])
    out = []
    for svc, g in a.groupby("blamed", sort=False):
        cur: list = []
        last = None
        for r in g.itertuples(index=False):
            if last is not None and r.ts - last > gap:
                out.append(_incident(detector, svc, cur, need, window))
                cur = []
            cur.append(r)
            last = r.ts
        if cur:
            out.append(_incident(detector, svc, cur, need, window))
    out.sort(key=lambda i: i["start_ts"])
    for n, inc in enumerate(out, 1):
        inc["id"] = f"{detector}-{n:03d}"
    return out


def _incident(detector, svc, rows, need, window) -> dict:
    confirmed = None
    recent: deque = deque()
    counts: Counter = Counter()
    for r in rows:
        if str(r.reason or "").startswith("unseen error"):
            confirmed = r.ts
            break
        recent.append(r)
        counts[r.unit] += 1
        while recent and recent[0].ts < r.ts - window:
            old = recent.popleft()
            counts[old.unit] -= 1
            if not counts[old.unit]:
                del counts[old.unit]
        if len(counts) >= need:
            confirmed = r.ts
            break
    traces = list(dict.fromkeys(r.trace_id for r in rows if _valid_trace(r.trace_id)))
    sig = Counter(r.observed_template for r in rows if isinstance(r.observed_template, str))
    return {"detector": detector, "service": svc, "confirmed": confirmed is not None,
            "status": "incident" if confirmed is not None else "suspect",
            "start_ts": float(rows[0].ts), "confirmed_ts": None if confirmed is None else float(confirmed),
            "last_ts": float(rows[-1].ts), "n_alerts": len(rows), "n_traces": len(traces),
            "alert_ids": [int(r.id) for r in rows], "alert_ts": [float(r.ts) for r in rows], "trace_ids": traces,
            "first_alert_id": int(rows[0].id), "signature": sig.most_common(1)[0][0] if sig else None,
            "reasons": dict(Counter(str(r.reason) for r in rows))}


def load_alerts(con, detectors=None) -> pd.DataFrame:
    q = "SELECT id, detector, kind, ts, event_ts, trace_id, service, step, observed_template, reason FROM alerts"
    if detectors:
        q += f" WHERE detector IN ({','.join('?' * len(detectors))})"
    return pd.read_sql_query(q, con, params=list(detectors) if detectors else None)


def incidents(con, detector="deeplog_full", **kw) -> list[dict]:
    return group(load_alerts(con, [detector]), detector, **kw)


# ------------------------------------------------------------------ plain-English cards
def _template_names(con, art_dir: Path | None) -> dict[int, str]:
    names = {}
    if art_dir is not None and (art_dir / "template_map.json").exists():
        tm = json.loads((art_dir / "template_map.json").read_text())
        names = {int(e): d["template"] for e, d in tm["events"].items()}
    for e, t in con.execute("SELECT event_id, template FROM templates").fetchall():
        names.setdefault(int(e), t)
    return names


def readable(template: str | None) -> str:
    """'Calling inventory to reserve <NUM> x <*> for order <NUM>' -> 'Calling inventory to reserve … x … for order …'"""
    return re.sub(r"<[A-Z*]+>", "…", template or "").strip()


def _quote(s: str, n: int = 90) -> str:
    s = s if len(s) <= n else s[: n - 1] + "…"
    return f"“{s}”"


def explain(con, inc: dict, art_dir: Path | None = None, baseline_alerts: pd.DataFrame | None = None,
            ground_truth: pd.DataFrame | None = None, fault_of: dict | None = None) -> dict:
    """A plain-English card for one incident."""
    names = _template_names(con, art_dir)
    first = dict(con.execute("SELECT * FROM alerts WHERE id = ?", (inc["first_alert_id"],)).fetchone())
    # representative request: the first one whose anomalous step shows the incident's usual signature
    rep = first
    if inc["signature"] and first["observed_template"] != inc["signature"]:
        ids = inc["alert_ids"][:500]
        row = con.execute(f"SELECT * FROM alerts WHERE id IN ({','.join('?' * len(ids))}) AND observed_template = ? "
                          "ORDER BY ts LIMIT 1", (*ids, inc["signature"])).fetchone()
        rep = dict(row) if row else first
    tid = rep["trace_id"]
    ev = [dict(r) for r in con.execute(
        "SELECT e.event_id, e.template, e.service, e.level, e.ts, r.msg, r.container, r.line_no FROM events e "
        "JOIN raw_lines r ON r.id = e.raw_id WHERE e.trace_id = ? ORDER BY e.ts, e.id", (tid,))] if _valid_trace(tid) else []
    step = rep["step"] if rep["step"] is not None and rep["step"] < len(ev) else None
    cur = ev[step] if step is not None else None
    prev = ev[step - 1] if step else None
    expected = json.loads(rep["expected"] or "[]")
    exp_eid, exp_p = (int(expected[0][0]), float(expected[0][1])) if expected else (None, None)
    exp_t = names.get(exp_eid, "") if exp_eid is not None else ""
    observed_msg = cur["msg"] if cur else (rep["observed_template"] or "")
    svc = inc["service"]
    touched = {e["service"] for e in ev} | {m.group(1) for e in ev if (m := CALL_RE.match(e["msg"]))}

    # what kind of problem is it?
    reason = str(rep["reason"] or "")
    if reason.startswith("unseen"):
        kind = "new_error"
        title = f"{svc.capitalize()}: a new error message, never seen in normal traffic"
        what = (f"{cur['service'] if cur else rep['service']} logged {_quote(observed_msg)}. "
                f"The model never saw this message while learning normal behaviour, and it is an error-level line.")
    elif exp_t and (m := CALL_RE.match(exp_t)) and m.group(1) not in touched:
        kind = "skipped_step"
        missing = m.group(1)
        title = f"Requests skipped the {missing} step"
        what = (f"After {_quote(prev['msg'] if prev else 'the start of the request')}, {rep['service']} normally goes on to "
                f"{_quote(readable(exp_t))} ({exp_p:.0%} of the time in training). These requests went straight to "
                f"{_quote(observed_msg)}, and {missing} was never called.")
    elif cur and sum(e["event_id"] == cur["event_id"] for e in ev) >= 2:
        k = sum(e["event_id"] == cur["event_id"] for e in ev)
        kind = "repeated"
        title = f"{svc.capitalize()}: the same step repeats within one request (retry loop)"
        what = (f"{_quote(readable(cur['template']))} appears {k} times in one request. "
                f"Normal requests do this step once.")
    else:
        kind = "unexpected_step"
        title = f"{svc.capitalize()}: requests take a step in an order never seen before"
        what = (f"After {_quote(prev['msg'] if prev else 'the start of the request')}, the model expected "
                f"{_quote(readable(exp_t))} ({(exp_p or 0):.0%}). It saw {_quote(observed_msg)}, which it gives "
                f"{(rep['p_observed'] or 0):.1%}.")
    if BLAME_RE.match(rep["observed_template"] or "") and cur:
        title = f"{svc.capitalize()} is failing its callers: {_quote(readable(cur['template']), 60)}"
        if kind == "repeated":
            title += f", {k}× in one request (retry loop)"

    # impact
    lo, hi = inc["start_ts"], inc["last_ts"]
    in_win = con.execute("SELECT COUNT(*) FROM sessions WHERE start_ts BETWEEN ? AND ?", (lo, hi)).fetchone()[0]
    tids = inc["trace_ids"][:2000]
    ok = total = 0
    err_lines = 0
    if tids:
        qm = ",".join("?" * len(tids))
        for code, n in con.execute(f"SELECT status_code, COUNT(*) FROM sessions WHERE trace_id IN ({qm}) "
                                   "GROUP BY status_code", tids).fetchall():
            total += n
            ok += n if code is not None and 200 <= int(code) < 300 else 0
        for lvl, msg in con.execute(f"SELECT level, msg FROM raw_lines WHERE trace_id IN ({qm})", tids).fetchall():
            if lvl == "ERROR" or KEYWORD_RE.search(msg or ""):
                err_lines += 1
    silent = err_lines == 0
    impact = f"{inc['n_traces']:,} requests affected"
    if in_win and inc["n_traces"] >= in_win:
        impact += " (every request that started meanwhile)"
    elif in_win:
        impact += f" ({100 * inc['n_traces'] / in_win:.0f}% of the {in_win:,} that started meanwhile)"
    if total:
        impact += f"; {100 * ok / total:.0f}% of them still returned success to the customer"
    impact += "."

    # who else noticed
    others = []
    if baseline_alerts is not None and len(baseline_alerts):
        b = baseline_alerts[(baseline_alerts["ts"] >= lo - 5) & (baseline_alerts["ts"] <= hi + GAP)]
        for det in ("B1_keyword", "B2_error_rate", "B3_health"):
            d = b[b["detector"] == det]
            if det != "B2_error_rate":
                d = d[d["service"].isin(touched | {svc})]
            ref = inc["confirmed_ts"] or lo
            others.append({"detector": det, "name": DETECTOR_NAME[det], "fired": bool(len(d)),
                           "delta_s": float(d["ts"].min() - ref) if len(d) else None})

    # ground truth
    verdict = _verdict(inc, ground_truth, fault_of or {}) if ground_truth is not None and len(ground_truth) else None

    evidence = [{"ts": e["ts"], "where": f"{e['container']}#{e['line_no']}", "service": e["service"],
                 "level": e["level"], "msg": e["msg"], "bad": i == step} for i, e in enumerate(ev[:20])]
    return {**{k: inc[k] for k in ("id", "detector", "service", "status", "start_ts", "confirmed_ts", "last_ts",
                                   "n_alerts", "n_traces")},
            "kind": kind, "title": title, "what": what, "impact": impact, "silent": silent,
            "silent_text": ("No ERROR line or error keyword was printed by any affected request: keyword alerting "
                            "cannot see this.") if silent else f"{err_lines:,} error-looking lines were printed.",
            "expected": [{"event_id": int(e), "p": float(p), "template": readable(names.get(int(e), t))}
                         for e, p, t in expected[:3]],
            "observed": observed_msg, "trace_id": tid, "others": others, "verdict": verdict, "evidence": evidence}


def cards(con, detector="deeplog_full", art_dir: Path | None = None, include_suspects=False, **kw) -> list[dict]:
    """Grouped incidents for one detector, each with a plain-English card (newest first)."""
    al = load_alerts(con)
    incs = group(al, detector, **kw)
    base = al[al["detector"].isin(BASELINE_DETECTORS)]
    gt = pd.read_sql_query("SELECT * FROM ground_truth", con)
    fault_of = _fault_of(con, al[al["detector"] == detector], gt)
    out = []
    for inc in incs:
        if inc["confirmed"] or include_suspects:
            out.append(explain(con, inc, art_dir, base, gt, fault_of) if inc["confirmed"] else
                       {**{k: inc[k] for k in ("id", "detector", "service", "status", "start_ts", "confirmed_ts",
                                               "last_ts", "n_alerts", "n_traces")},
                        "title": f"Suspect: {inc['n_traces']} odd request(s) in {inc['service']}",
                        "signature": readable(inc["signature"])})
    return out[::-1]


# ------------------------------------------------------------------ ground truth and scoring
def _fault_of(con, alerts: pd.DataFrame, gt: pd.DataFrame) -> dict:
    """alert id -> fault_id, using the same mapping rules as the alert-level scoring (eval.live)."""
    from logpulse.eval import live
    if alerts.empty or gt.empty:
        return {}
    sess = pd.read_sql_query("SELECT trace_id, services, called FROM sessions", con)
    m = live.map_alerts(alerts, gt, sess)
    return {int(i): f for i, f in zip(m["id"], m["fault_id"]) if isinstance(f, str)}


def _verdict(inc: dict, gt: pd.DataFrame, fault_of: dict) -> dict:
    """Which injected fault (if any) the incident is about: the fault most of its alerts map to."""
    hits = Counter(fault_of[a] for a in inc["alert_ids"] if a in fault_of)
    ref = inc["confirmed_ts"] or inc["start_ts"]
    if hits:
        fid = hits.most_common(1)[0][0]
        f = gt.set_index("fault_id").loc[fid]
        code = str(f["type"]).split("_")[0]
        first_hit = min(t for a, t in zip(inc["alert_ids"], inc["alert_ts"]) if fault_of.get(a) == fid)
        return {"fault_id": fid, "type": f["type"], "target": f["target_service"], "is_fault": True,
                "ttd_s": float(max(ref, first_hit) - f["start_ts"]),
                "label": f"matches injected fault {code} ({f['type']}) on {f['target_service']}"}
    for f in gt[gt["type"] == "deploy"].itertuples():
        end = f.end_ts if pd.notna(f.end_ts) else inc["last_ts"]
        if f.start_ts - 5 <= ref <= end + GAP:
            return {"fault_id": None, "type": "deploy", "is_fault": False,
                    "label": "during a deploy, no fault injected: counted as a false incident"}
    from logpulse.eval.live import GRACE as FAULT_GRACE  # same window the scoreboard uses
    for f in gt[gt["type"] != "deploy"].itertuples():
        end = f.end_ts if pd.notna(f.end_ts) else inc["last_ts"]
        if f.start_ts <= ref <= end + FAULT_GRACE:
            code = str(f.type).split("_")[0]
            return {"fault_id": None, "is_fault": False,
                    "label": f"raised during {code} on {f.target_service}, about another service: likely a side "
                             f"effect; not counted as a false incident"}
    return {"fault_id": None, "is_fault": False, "label": "no injected fault: false incident"}


def score(con, detectors) -> dict:
    """Incident-level scoreboard: per fault, which detector raised a confirmed incident about it and
    how fast; per detector, false incidents (per fault-free hour) and requests flagged during deploys."""
    from logpulse.eval import live
    al = load_alerts(con, detectors)
    gt = pd.read_sql_query("SELECT * FROM ground_truth", con)
    span = con.execute("SELECT MIN(ts), MAX(ts) FROM raw_lines").fetchone()
    faults = live.faults_only(gt)
    deploys = gt[gt["type"] == "deploy"] if len(gt) else gt
    hours = live.fault_free_hours(gt, span[0], span[1]) if span[0] is not None else 0.0
    cells: dict = {}
    per_det = {}
    for det in detectors:
        incs = [i for i in group(al, det) if i["confirmed"]]
        fault_of = _fault_of(con, al[al["detector"] == det], gt)
        false_n = 0
        start_of = dict(zip(faults["fault_id"], faults["start_ts"])) if len(faults) else {}
        for inc in incs:
            hits = Counter(fault_of[a] for a in inc["alert_ids"] if a in fault_of)
            if hits:
                for fid in hits:
                    first_hit = min(t for a, t in zip(inc["alert_ids"], inc["alert_ts"]) if fault_of.get(a) == fid)
                    ttd = max(inc["confirmed_ts"], first_hit) - start_of[fid]
                    key = (fid, det)
                    if key not in cells or ttd < cells[key]:
                        cells[key] = float(ttd)
            elif not any(f.start_ts <= inc["confirmed_ts"] <= f.end_ts + live.GRACE for f in faults.itertuples()):
                false_n += 1
        dep_flagged = dep_total = 0
        for d in deploys.itertuples():
            end = d.end_ts if pd.notna(d.end_ts) else span[1]
            a = al[(al["detector"] == det) & (al["ts"] >= d.start_ts) & (al["ts"] <= end + 10)]
            dep_flagged += a.loc[a["trace_id"].map(_valid_trace), "trace_id"].nunique()
            dep_total += con.execute("SELECT COUNT(*) FROM sessions WHERE start_ts BETWEEN ? AND ?",
                                     (d.start_ts, end)).fetchone()[0]
        ttds = [v for (fid, dd), v in cells.items() if dd == det]
        per_det[det] = {"name": DETECTOR_NAME.get(det, det), "incidents": len(incs),
                        "faults_detected": len(ttds), "faults_total": len(faults),
                        "median_ttd_s": float(pd.Series(ttds).median()) if ttds else None,
                        "false_incidents": false_n, "fault_free_min": round(hours * 60, 1),
                        "false_incidents_per_h": false_n / hours if hours > 0 else None,
                        "deploy_requests_flagged": int(dep_flagged), "deploy_requests_total": int(dep_total)}
    rows = []
    for f in faults.sort_values("start_ts").itertuples():
        code = str(f.type).split("_")[0]
        rows.append({"fault_id": f.fault_id, "fault": code, "type": f.type, "target": f.target_service,
                     "silent": code in live.SILENT, "start_ts": f.start_ts,
                     "ttd": {det: cells.get((f.fault_id, det)) for det in detectors}})
    return {"faults": rows, "detectors": per_det}
