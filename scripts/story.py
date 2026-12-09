"""Print a run's story: who caught each fault, the incident cards, false incidents, the deploy check.

    python scripts/story.py fixcheck2           # also writes reports/incidents/<run>__story.md

The same numbers as the dashboard's Overview tab, from data/demo/runs/<run>.db.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from logpulse import store  # noqa: E402
from logpulse.online import incidents as I  # noqa: E402
from logpulse.paths import ARTIFACTS, REPORTS, RUNS  # noqa: E402

COLS = [("B1_keyword", "Keyword"), ("B2_error_rate", "Error rate"), ("B3_health", "Health"),
        ("deeplog_vanilla", "Vanilla DeepLog"), ("deeplog_full", "LogPulse")]
NAMES = {"F1": "Slow payment", "F2": "Payment down", "F3": "Stock step skipped", "F4": "Retry storm",
         "F5": "Database exhaustion", "F6": "Inventory paused"}


def hms(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M:%S") if ts else "—"


def story(run: str) -> str:
    con = store.connect(RUNS / f"{run}.db", readonly=True)
    sc = I.score(con, [d for d, _ in COLS])
    cards = I.cards(con, "deeplog_full", ARTIFACTS / "demo", include_suspects=True)[::-1]
    con.close()
    dets = sc["detectors"]
    out = [f"# Run `{run}`: who caught what", ""]
    if sc["faults"]:
        out += ["| Fault | " + " | ".join(n for _, n in COLS) + " |", "|---" * (len(COLS) + 1) + "|"]
        for f in sc["faults"]:
            cells = [f"✔ {f['ttd'][d]:.1f} s" if f["ttd"][d] is not None else "✘" for d, _ in COLS]
            silent = " *(silent)*" if f["silent"] else ""
            out.append(f"| {f['fault']} {NAMES.get(f['fault'], f['type'])}{silent} | " + " | ".join(cells) + " |")
        out.append("| **Caught** | " + " | ".join(f"**{dets[d]['faults_detected']}/{dets[d]['faults_total']}**"
                                                  for d, _ in COLS) + " |")
        out += ["", "Cell = seconds from fault start to a confirmed incident about the faulty service.", ""]
    ff = dets["deeplog_full"]["fault_free_min"]
    out += [f"**False incidents** over {ff} fault-free minutes (deploy time counts as fault-free): "
            + ", ".join(f"{n} {dets[d]['false_incidents']}" for d, n in COLS) + ".", ""]
    v, o = dets["deeplog_vanilla"], dets["deeplog_full"]
    if v["deploy_requests_total"]:
        out += [f"**Deploy check (F7, reworded log messages, nothing broken):** requests flagged: vanilla DeepLog "
                f"**{v['deploy_requests_flagged']:,}**, LogPulse **{o['deploy_requests_flagged']:,}** "
                f"of {v['deploy_requests_total']:,}.", ""]
    conf = [c for c in cards if c["status"] == "incident"]
    sus = [c for c in cards if c["status"] == "suspect"]
    out += [f"## LogPulse incidents ({len(conf)} paged, {len(sus)} single odd requests held back as suspects)", ""]
    for c in conf:
        out += [f"### {c['id']} · {hms(c['confirmed_ts'])}–{hms(c['last_ts'])} UTC · {c['title']}", "",
                c["what"], "", f"**Impact:** {c['impact']}  ", f"{c['silent_text']}  ",
                "**Conventional alerts:** " + " · ".join(
                    f"{x['name']} " + (f"fired ({x['delta_s']:+.1f} s)" if x["fired"] else "silent") for x in c["others"]) + "  "]
        if c.get("verdict"):
            vv = c["verdict"]
            out.append(f"**Verdict:** {vv['label']}" + (f", detected {vv['ttd_s']:.1f} s after it started"
                                                        if vv.get("ttd_s") is not None else ""))
        out += ["", "```"] + [f"{hms(e['ts'])} {e['where']:<18} {e['level']:<5} {e['msg']}" + ("   <-- broke here" if e["bad"] else "")
                              for e in c["evidence"]] + ["```", ""]
    return "\n".join(out)


if __name__ == "__main__":
    run = sys.argv[1]
    md = story(run)
    dest = REPORTS / "incidents" / f"{run}__story.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(md, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(md.split("## LogPulse incidents")[0].rstrip())
    print(f"\nincident cards: {dest.relative_to(ROOT)}")
