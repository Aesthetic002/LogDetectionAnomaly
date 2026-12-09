"""LogPulse dashboard (note 13). Live mode for the projector, Investigate mode for drill-down.

    streamlit run dashboard/app.py          (API_URL defaults to http://localhost:9000)

Everything is read from the detector API, so a recorded run can be replayed by picking it
in the sidebar ("Live but reproducible").
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import httpx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

API = os.environ.get("API_URL", "http://localhost:9000")
ROOT = Path(os.environ.get("LOGPULSE_ROOT", Path(__file__).resolve().parents[1]))
SERVICE_COLOR = {"gateway": "#2a78d6", "orders": "#eb6834", "inventory": "#1baf7a", "payment": "#eda100",
                 "db": "#898781", "fluent-bit": "#898781"}
STATUS = {"green": "#0ca30c", "amber": "#fab219", "red": "#d03b3b", "grey": "#898781"}
STATUS_LABEL = {"green": "● healthy", "amber": "▲ suspicious", "red": "■ alerting", "grey": "infra"}
DETECTOR_LABEL = {"B1_keyword": "Keyword alert", "B2_error_rate": "Error-rate threshold", "B3_health": "Health check",
                  "rf": "Random Forest", "deeplog_vanilla": "Vanilla DeepLog", "deeplog_matcher": "+ matcher",
                  "deeplog_topp": "+ top-p", "deeplog_both": "+ matcher + top-p",
                  "deeplog_full": "Our model (step-wise)"}
POS = {"gateway": (0, 1), "orders": (1, 1), "inventory": (2, 1.6), "payment": (2, 0.4), "db": (3, 1.6),
       "fluent-bit": (0.5, -0.1)}

st.set_page_config(page_title="LogPulse", layout="wide", page_icon="📈")
st.markdown("""<style>
.chip{display:inline-block;padding:1px 6px;margin:1px;border-radius:4px;font:12px ui-monospace,monospace;
      border:1px solid rgba(0,0,0,.12)}
.chip.unseen{border:1px dashed #d03b3b}.chip.bad{outline:2px solid #d03b3b}
.logline{font:12px ui-monospace,monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card{border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:8px 10px;margin-bottom:8px;
      font:12.5px ui-monospace,monospace}
.lit{border-radius:6px;padding:6px;text-align:center;font-size:13px;margin:2px}
.inc{border:1px solid rgba(128,128,128,.35);border-left:4px solid #d03b3b;border-radius:8px;padding:10px 14px;
     margin:6px 0 2px 0;font-size:14px;line-height:1.5}
.inc-t{font-size:17px;font-weight:600;margin:2px 0 4px 0}
.muted{opacity:.72;font-size:13px}
.badge{display:inline-block;font-size:11px;font-weight:600;padding:1px 7px;border-radius:9px;margin-right:6px;
       background:rgba(128,128,128,.2)}
.badge.red{background:#d03b3b;color:#fff}.badge.amber{background:#fab219;color:#222}
.banner{border-radius:8px;padding:10px 14px;font-size:16px;font-weight:600;margin-bottom:8px}
table.grid{border-collapse:collapse;width:100%;font-size:13.5px}
table.grid th,table.grid td{border:1px solid rgba(128,128,128,.3);padding:6px 8px;text-align:center}
table.grid td:first-child,table.grid th:first-child{text-align:left}
.story{border-radius:10px;padding:12px 16px;margin:4px 0 6px 0;background:rgba(42,120,214,.12);
       border:1px solid rgba(42,120,214,.45);font-size:15px;line-height:1.5}
.story-k{font-size:11.5px;letter-spacing:.06em;opacity:.75;font-weight:600}
.story-t{font-size:21px;font-weight:700;margin:2px 0 4px 0}
.story-w{margin-top:4px}
.tlrow{margin:2px 0 4px 0}
.tl{display:inline-block;font-size:12px;padding:2px 9px;margin:2px 4px 2px 0;border-radius:10px;
    border:1px solid rgba(128,128,128,.4);opacity:.6}
.tl.done{opacity:.85;background:rgba(128,128,128,.15)}.tl.on{opacity:1;background:#2a78d6;color:#fff;border-color:#2a78d6}
table.grid td.hit{background:rgba(12,163,12,.16)}table.grid td.miss{background:rgba(208,59,59,.10);opacity:.8}
</style>""", unsafe_allow_html=True)


def get(path, **params):
    try:
        r = httpx.get(f"{API}{path}", params={k: v for k, v in params.items() if v is not None}, timeout=10)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        st.error(f"API {path}: {e}")
        return None


def post(path, **kw):
    try:
        return httpx.post(f"{API}{path}", timeout=60, **kw).json()
    except httpx.HTTPError as e:
        st.error(f"API {path}: {e}")


def chip(eid, service, tooltip="", unseen=False, bad=False):
    c = SERVICE_COLOR.get(service, "#c3c2b7")
    cls = "chip" + (" unseen" if unseen else "") + (" bad" if bad else "")
    return f'<span class="{cls}" style="background:{c}33" title="{tooltip}">E{eid}</span>'


# ------------------------------------------------------------------ sidebar
st.sidebar.title("LogPulse")
runs = get("/api/runs") or []
status = get("/api/status") or {}
live_run = status.get("run")
choice = st.sidebar.selectbox("Run", ["● live"] + [r for r in runs if r != live_run], key="run_choice",
                              help="Pick a recorded run to look at it")
RUN = None if choice == "● live" else choice
st.sidebar.caption(f"live run: `{live_run}` · mode `{status.get('mode')}` · model `{(status.get('version') or {}).get('model')}`")
refresh = st.sidebar.slider("Refresh (s)", 1, 10, 2)

st.sidebar.divider()
st.sidebar.subheader("Story mode")
_pb0 = get("/api/playback") or {}
_story_runs = [r for r in runs if not r.startswith(("story_", "playback_", "idle"))]
_gold = _pb0.get("gold_run", "fixcheck2")
_srun = st.sidebar.selectbox("Recorded run to play", _story_runs,
                             index=_story_runs.index(_gold) if _gold in _story_runs else 0)


def _play():
    post("/api/playback/start", json={"run": _srun, "speed": 1})
    st.session_state["run_choice"] = "● live"


_c1, _c2 = st.sidebar.columns(2)
_c1.button("▶ Play story", on_click=_play, width="stretch", type="primary")
if _c2.button("■ Stop", width="stretch"):
    post("/api/playback/stop")
st.sidebar.caption("Replays a recorded run through the detector as a new live run, with narration on the "
                   "Overview tab. The gold run takes about 7 minutes. No Docker needed.")
templates = {t["event_id"]: t for t in (get("/api/templates", run=RUN) or [])}

tab_story, tab_live, tab_inv, tab_flow, tab_tpl, tab_inc, tab_bench = st.tabs(
    ["Overview", "Live", "Investigate", "Normal flow graph", "Template library", "Incident reports", "Benchmarks"])

FAULT_NAME = {"F1": "Slow payment", "F2": "Payment down", "F3": "Stock step skipped", "F4": "Retry storm",
              "F5": "Database exhaustion", "F6": "Inventory paused", "F7": "Bad deploy (reworded logs)"}
STORY_COLS = [("B1_keyword", "Keyword alert"), ("B2_error_rate", "Error-rate threshold"), ("B3_health", "Health check"),
              ("deeplog_vanilla", "Vanilla DeepLog"), ("deeplog_full", "LogPulse")]


def _hms(ts):
    return pd.to_datetime(ts, unit="s").strftime("%H:%M:%S") if ts else "—"


def incident_card(c):
    v = c.get("verdict") or {}
    ok = v.get("is_fault")
    badge = ('<span class="badge red">OPEN</span>' if c.get("open") and not RUN else '<span class="badge">resolved</span>')
    silent = '<span class="badge amber">SILENT FAILURE</span>' if c.get("silent") else ""
    ttd = f" · detected <b>{v['ttd_s']:.1f} s</b> after the fault started" if ok and v.get("ttd_s") is not None else ""
    others = " · ".join(f"{o['name']} {'✔ ' + format(o['delta_s'], '+.1f') + ' s' if o['fired'] else '✘ silent'}"
                        for o in c.get("others", []))
    verdict = (f"✅ {v['label']}" if ok else f"❌ {v['label']}") if v else ""
    st.markdown(
        f'<div class="inc"><div class="inc-h">{badge}{silent} <span class="muted">{c["id"]} · '
        f'{_hms(c["confirmed_ts"])} – {_hms(c["last_ts"])} · {c["service"]}</span></div>'
        f'<div class="inc-t">{c["title"]}</div>'
        f'<div>{c["what"]}</div><div><b>Impact:</b> {c["impact"]}</div>'
        f'<div class="muted">{c["silent_text"]}</div>'
        f'<div class="muted"><b>Conventional alerts:</b> {others or "—"}</div>'
        f'<div class="muted">{verdict}{ttd}</div></div>', unsafe_allow_html=True)
    with st.expander(f"Evidence: {len(c['evidence'])} raw lines of request {c['trace_id']}"):
        st.code("\n".join(f"{_hms(e['ts'])} {e['where']:<18} {e['level']:<5} {e['msg']}" + ("   ◀ broke here" if e["bad"] else "")
                           for e in c["evidence"]), language=None)


def _mmss(sec):
    sec = int(sec or 0)
    return f"{sec // 60}:{sec % 60:02d}"


def narration():
    pb = get("/api/playback") or {}
    ch = pb.get("chapter")
    if not ch or not (pb.get("active") or pb.get("finished")):
        return
    if (get("/api/status") or {}).get("run") != pb.get("name"):
        return  # the live run moved on since the story was played
    total = len(pb["chapters"]) + 1  # + the scoreboard
    head = ("STORY MODE · finished" if pb.get("finished") else
            f"STORY MODE · chapter {ch['n']} of {total} · {_mmss(pb['elapsed_s'])} / {_mmss(pb['duration_s'])}")
    st.markdown(f'<div class="story"><div class="story-k">{head} · run <code>{pb["run"]}</code></div>'
                f'<div class="story-t">{ch["title"]}</div><div>{ch["say"]}</div>'
                f'<div class="story-w"><b>Watch:</b> {ch["watch"]}</div></div>', unsafe_allow_html=True)
    chips = []
    for c in pb["chapters"]:
        if c["key"] == "after":  # pauses between faults are narrated, not shown on the timeline
            continue
        cls = "on" if c["n"] == ch["n"] else ("done" if c["end"] <= pb["elapsed_s"] else "")
        chips.append(f'<span class="tl {cls}">{c["title"].split(":")[0]}</span>')
    chips.append(f'<span class="tl {"on" if pb.get("finished") else ""}">Scoreboard</span>')
    st.markdown('<div class="tlrow">' + "".join(chips) + "</div>", unsafe_allow_html=True)
    st.progress(min(1.0, pb.get("progress", 0.0)))


def who_caught(story):
    faults = story.get("faults", [])
    dets = story.get("detectors", {})
    if not faults:
        st.info("No faults injected in this run yet. Inject one from the Live tab, or pick a recorded run.")
        return
    head = "".join(f"<th>{n}</th>" for _, n in STORY_COLS)
    rows = []
    for f in faults:
        tag = ' <span class="badge amber">silent</span>' if f["silent"] else ""
        cells = []
        for d, _ in STORY_COLS:
            t = f["ttd"].get(d)
            cells.append(f'<td class="{"hit" if t is not None else "miss"}">' +
                         (f"✔ {t:.1f} s" if t is not None else "✘") + "</td>")
        rows.append(f"<tr><td><b>{f['fault']}</b> {FAULT_NAME.get(f['fault'], f['type'])}{tag}<br>"
                    f'<span class="muted">on {f["target"]}</span></td>{"".join(cells)}</tr>')
    tot = "".join(f"<td><b>{dets[d]['faults_detected']}/{dets[d]['faults_total']}</b></td>" for d, _ in STORY_COLS)
    st.markdown(f'<table class="grid"><tr><th>Fault</th>{head}</tr>{"".join(rows)}'
                f'<tr><td><b>Caught</b></td>{tot}</tr></table>', unsafe_allow_html=True)
    st.caption("Cell = time from fault start to a confirmed incident about the faulty service. ✘ = never fired.")


# ------------------------------------------------------------------ panel 1 topology
def topology(svc):
    fig = go.Figure()
    nodes = {n["id"]: n for n in svc["nodes"]}
    for e in svc["edges"]:
        (x0, y0), (x1, y1) = POS[e["source"]], POS[e["target"]]
        w = 1.5 + min((e["req_per_s"] or 0) / 4, 6)
        fig.add_trace(go.Scatter(x=[x0, x1], y=[y0, y1], mode="lines", hoverinfo="text",
                                 text=f"{e['source']} → {e['target']}: {e['req_per_s']} req/s",
                                 line={"width": w, "color": "#d03b3b" if e["anomalous"] else "#c3c2b7"}))
    xs, ys, colors, text, hover = [], [], [], [], []
    for nid, n in nodes.items():
        x, y = POS[nid]
        xs.append(x)
        ys.append(y)
        colors.append(STATUS[n["color"]])
        text.append(f"<b>{nid}</b><br>{n['lines_per_s']} lines/s" + ("" if n["infra"] else f"<br>{n['anomalous_per_min']} anom/min"))
        hover.append(f"{nid}: {STATUS_LABEL[n['color']]} · health {n['health']}")
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="markers+text", text=text, textposition="bottom center",
                             hovertext=hover, hoverinfo="text",
                             marker={"size": 34, "color": colors, "line": {"width": 2, "color": "white"},
                                     "symbol": ["square" if nodes[n]["infra"] else "circle" for n in nodes]}))
    fig.update_layout(showlegend=False, height=330, margin=dict(l=10, r=10, t=10, b=10),
                      xaxis=dict(visible=False, range=[-0.4, 3.4]), yaxis=dict(visible=False, range=[-0.6, 2.1]))
    return fig


# ------------------------------------------------------------------ overview tab
with tab_story:
    st.markdown("**LogPulse catches the failures that never print \"ERROR\", tells you which step broke, "
                "and stays quiet when developers change their log messages.**")

    @st.fragment(run_every=refresh)
    def overview():
        if RUN is None:
            narration()
        inc = get("/api/incident_cards", run=RUN) or {"cards": [], "open": 0, "n_suspects": 0}
        story = get("/api/story", run=RUN) or {}
        if RUN:
            st.markdown(f'<div class="banner" style="background:rgba(128,128,128,.18)">Recorded run <code>{RUN}</code>: '
                        f'{len(inc["cards"])} incident(s), {inc["n_suspects"]} suspect request(s) held back</div>',
                        unsafe_allow_html=True)
        elif inc["open"]:
            st.markdown(f'<div class="banner" style="background:#d03b3b;color:#fff">■ {inc["open"]} open '
                        f'incident{"s" if inc["open"] > 1 else ""}</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="banner" style="background:rgba(12,163,12,.18)">● All quiet: no open incidents</div>',
                        unsafe_allow_html=True)
        left, right = st.columns([3, 2])
        with left:
            st.subheader("Incidents")
            for c in inc["cards"]:
                incident_card(c)
            if not inc["cards"]:
                st.caption("No incidents yet.")
            st.caption(f"{inc['n_suspects']} single odd request(s) held back as suspects (not paged): an incident needs "
                       "3 requests agreeing within 30 s, or one never-seen error message.")
        with right:
            st.subheader("Who caught it?")
            who_caught(story)
            dets = story.get("detectors", {})
            if dets and story.get("faults"):
                van, ours = dets.get("deeplog_vanilla", {}), dets.get("deeplog_full", {})
                if van.get("deploy_requests_total"):
                    st.subheader("Deploy check")
                    tot = van["deploy_requests_total"]
                    fig = go.Figure(go.Bar(y=["Vanilla DeepLog", "LogPulse"], orientation="h",
                                           x=[van["deploy_requests_flagged"], ours["deploy_requests_flagged"]],
                                           marker_color=["#898781", "#2a78d6"],
                                           text=[f"{van['deploy_requests_flagged']:,}", f"{ours['deploy_requests_flagged']:,}"],
                                           textposition="outside"))
                    fig.update_layout(height=150, margin=dict(l=10, r=40, t=10, b=10), xaxis=dict(range=[0, tot * 1.15]))
                    st.plotly_chart(fig, width="stretch", key="deploy")
                    st.caption(f"Requests flagged while a new payment version with reworded log messages was live "
                               f"({tot:,} requests in total, none of them faulty).")
                st.subheader("False incidents")
                rows = [{"detector": n, "false incidents": dets[d]["false_incidents"],
                         "per hour": None if dets[d]["false_incidents_per_h"] is None else round(dets[d]["false_incidents_per_h"], 1),
                         "median TTD s": None if dets[d]["median_ttd_s"] is None else round(dets[d]["median_ttd_s"], 1)}
                        for d, n in STORY_COLS if d in dets]
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
                ff = next(iter(dets.values()))["fault_free_min"]
                st.caption(f"Over {ff} fault-free minutes (deploy time counts as fault-free). Short runs make "
                           "per-hour rates jumpy; use the counts.")

    overview()


# ------------------------------------------------------------------ live tab
with tab_live:
    @st.fragment(run_every=refresh)
    def live_panels():
        svc = get("/api/services", run=RUN)
        board = get("/api/scoreboard", run=RUN) or {}
        top_l, top_r = st.columns([3, 2])
        with top_l:
            st.subheader("1 · Live topology")
            if svc:
                st.plotly_chart(topology(svc), width="stretch", key="topo")
                st.caption(" · ".join(f"{STATUS_LABEL[k]}" for k in ("green", "amber", "red")) +
                           " — colour from the step-wise model's alerts in the last 30 s and B3 health")
        with top_r:
            st.subheader("8 · Scoreboard")
            lit = board.get("lit", {})
            cols = st.columns(3)
            for c, d in zip(cols, ["B1_keyword", "B2_error_rate", "deeplog_full"]):
                on = lit.get(d)
                c.markdown(f'<div class="lit" style="background:{"#d03b3b" if on else "rgba(128,128,128,.15)"};'
                           f'color:{"white" if on else "inherit"}">{"🔔 " if on else ""}{DETECTOR_LABEL[d]}</div>',
                           unsafe_allow_html=True)
            rows = []
            for d, v in (board.get("detectors") or {}).items():
                rows.append({"detector": DETECTOR_LABEL.get(d, d), "faults detected": v["faults_detected"],
                             "missed": v["faults_missed"], "TP alerts": v["tp_alerts"], "FP (debounced)": v["fp_alerts"],
                             "median TTD s": None if v["mttd"] is None else round(v["mttd"], 1),
                             "FA / h": None if v["fa_per_h"] is None else round(v["fa_per_h"], 1)})
            if rows:
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=300)
            c = board.get("counts", {})
            st.caption(f"F7 deploy check — alerts so far: vanilla DeepLog **{c.get('deeplog_vanilla', 0)}** · "
                       f"ours **{c.get('deeplog_full', 0)}**")

        mid_l, mid_r = st.columns([3, 2])
        with mid_l:
            st.subheader("2 · Log wall → event chips")
            s = get("/api/stream", run=RUN, limit=40) or {"lines": []}
            st.caption(f"raw lines last minute: **{s.get('lines_last_min', 0):,}** · distinct events: "
                       f"**{s.get('distinct_events_last_min', 0)}**")
            a, b = st.columns([3, 1])
            html_l, html_r = [], []
            for ln in s["lines"][-22:]:
                col = "#d03b3b" if ln["level"] == "ERROR" else SERVICE_COLOR.get(ln["service"], "inherit")
                html_l.append(f'<div class="logline"><span style="color:{col}">[{ln["service"]}]</span> '
                              f'{ln["level"][:4]} {ln["trace_id"][:6]} {ln["msg"]}</div>')
                html_r.append(chip(ln["event_id"], ln["service"], ln["template"], ln["unseen"]))
            a.markdown("".join(html_l), unsafe_allow_html=True)
            b.markdown("<br>".join(html_r), unsafe_allow_html=True)
        with mid_r:
            st.subheader("6 · Alerts")
            alerts = get("/api/alerts", run=RUN, limit=6, detector="deeplog_full") or []
            for al in alerts:
                exp = json.loads(al["expected"]) if al.get("expected") else []
                exp_txt = "<br>".join(f"&nbsp;&nbsp;E{e} {t[:46]} p={p:.2f}" for e, p, t in exp[:3])
                verdict = {"TP": "✅ TRUE POSITIVE", "FP": "❌ FALSE POSITIVE", "?": "… in fault window"}[al["verdict"]]
                ttd = f" (fault start +{al['ts'] - al['fault_start']:.1f} s)" if al.get("fault_start") else ""
                st.markdown(
                    f'<div class="card"><b>ALERT</b> · trace {al["trace_id"]} · {al["service"]} · step {al["step"]}{ttd}<br>'
                    f'expected:<br>{exp_txt}<br>observed: E{al["observed"]} {str(al["observed_template"])[:50]} '
                    f'p={al["p_observed"] or 0:.3f}<br><i>{al["reason"]}</i><br>{verdict}</div>',
                    unsafe_allow_html=True)

        low_l, low_r = st.columns([3, 2])
        with low_l:
            st.subheader("3 · Untangling view")
            tr = get("/api/traces", run=RUN, seconds=20, limit=14) or {"traces": [], "interleaved": []}
            st.caption("as it arrives (interleaved):")
            st.markdown("".join(chip(e["event_id"], e["service"]) for e in tr["interleaved"][-45:]), unsafe_allow_html=True)
            st.caption("one lane per trace_id:")
            lanes = []
            for t in tr["traces"]:
                chips = "".join(chip(e, s, templates.get(e, {}).get("template", ""), bad=(t["bad_step"] == i))
                                for i, (e, s) in enumerate(zip(t["events"], t["services"])))
                flag = "🟥" if t["anomalous"] else "▫️"
                lanes.append(f'<div>{flag} <code>{t["trace_id"]}</code> {chips}</div>')
            st.markdown("".join(lanes), unsafe_allow_html=True)
        with low_r:
            st.subheader("7 · Fault control")
            if RUN:
                st.info("Replaying a recorded run — fault buttons act on the live system only.")
            faults = get("/api/faults")
            active = {f["fault_id"].split("-")[0] for f in (faults or {}).get("active", [])}
            cat = (faults or {}).get("catalogue", {})
            grid = st.columns(2)
            for i, (fid, f) in enumerate(cat.items()):
                lab = f"{'⏹ ' if fid in active else ''}{fid} · {f['label']}"
                if grid[i % 2].button(lab, key=f"btn{fid}", width="stretch"):
                    post(f"/api/faults/{fid}/end" if fid in active else f"/api/faults/{fid}",
                         params={} if fid in active or fid == "F7" else {"duration": 90})
            if st.button("Restore all", width="stretch"):
                post("/api/faults/restore")
            st.caption("Each fault is applied by the injector, which records it in the ground truth "
                       "(auto-restores after 90 s; F7 stays until pressed again).")

    live_panels()


# ------------------------------------------------------------------ investigate
with tab_inv:
    st.subheader("Investigate an alert")
    al = get("/api/alerts", run=RUN, limit=200) or []
    det = st.selectbox("Detector", list(DETECTOR_LABEL), index=list(DETECTOR_LABEL).index("deeplog_full"),
                       format_func=lambda d: DETECTOR_LABEL[d])
    opts = sorted([a for a in al if a["detector"] == det and a.get("trace_id")],
                  key=lambda a: {"TP": 0, "?": 1, "FP": 2}[a["verdict"]])  # true positives first
    pick = st.selectbox("Alert", opts, format_func=lambda a: f"{a['verdict']} · {a['trace_id']} · {a['service']} · "
                                                                f"{str(a['observed_template'])[:50]}") if opts else None
    tid = st.text_input("…or a trace id", value=pick["trace_id"] if pick else "")
    if tid:
        t = get(f"/api/traces/{tid}", run=RUN)
        if t and t["events"]:
            alerts_t = [a for a in t["alerts"] if a["detector"] == det]
            bad = alerts_t[0]["step"] if alerts_t else None
            st.markdown("**1 · Sequence**")
            st.markdown("".join(chip(e["event_id"], e["service"], e["template"], bool(e["unseen"]), i == bad)
                                for i, e in enumerate(t["events"])), unsafe_allow_html=True)
            decs = pd.DataFrame(t["decisions"])
            c1, c2 = st.columns(2)
            if len(decs):
                with c1:
                    st.markdown("**2 · Predicted distribution at the bad step**")
                    row = decs[decs["step"] == bad] if bad is not None and (decs["step"] == bad).any() else decs.iloc[[-1]]
                    r = row.iloc[0]
                    top = json.loads(r["top5"])
                    obs = int(r["event_id"])
                    labels = [f"E{e}" for e, _ in top] + ([f"E{obs} (observed)"] if obs not in [e for e, _ in top] else [])
                    vals = [p for _, p in top] + ([r["p_actual"]] if obs not in [e for e, _ in top] else [])
                    colors = ["#2a78d6" if i < r["allowed_k"] else "#c3c2b7" for i in range(len(top))] + \
                             (["#d03b3b"] if len(vals) > len(top) else [])
                    fig = go.Figure(go.Bar(x=labels, y=vals, marker_color=colors,
                                           hovertext=[templates.get(int(lb[1:].split()[0]), {}).get("template", "")
                                                      for lb in labels]))
                    fig.update_layout(height=280, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="p")
                    st.plotly_chart(fig, width="stretch")
                    st.caption(f"blue = allowed set (k={r['allowed_k']}), red = observed outside it")
                with c2:
                    st.markdown("**3 · Per-step surprise  −log p(actual)**")
                    s = -decs["p_actual"].clip(lower=1e-12).map(math.log)
                    fig = go.Figure(go.Scatter(x=decs["step"], y=s, mode="lines+markers", line={"color": "#2a78d6"}))
                    if bad is not None:
                        fig.add_vline(x=bad, line_color="#d03b3b", line_dash="dash")
                    fig.update_layout(height=280, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="step")
                    st.plotly_chart(fig, width="stretch")
            st.markdown("**4 · Raw evidence**")
            ev = pd.DataFrame(t["events"])[["container", "line_no", "ts", "level", "event_id", "msg"]]
            ev["ts"] = pd.to_datetime(ev["ts"], unit="s").dt.strftime("%H:%M:%S.%f").str[:-3]
            st.dataframe(ev.style.apply(lambda r: ["background:#d03b3b33" if r.name == bad else "" for _ in r], axis=1),
                         hide_index=True, width="stretch")
            st.markdown("**6 · Ground-truth verdict**")
            for v in t["verdicts"]:
                st.write(f"{DETECTOR_LABEL.get(v['detector'], v['detector'])}: **{v['verdict']}** {v['fault_id'] or ''}")
            if st.button("Mark false alarm (feedback for retraining)"):
                post("/api/feedback", json={"trace_id": tid})
                st.success("feedback stored")
            st.session_state["overlay"] = [e["event_id"] for e in t["events"]]
            st.caption("Path on the normal flow graph: see the *Normal flow graph* tab (overlay = this trace).")


# ------------------------------------------------------------------ flow graph
with tab_flow:
    st.subheader("5 · Normal flow graph — what the model learned")
    tr = get("/api/transitions") or {"nodes": [], "edges": []}
    if tr["nodes"]:
        min_p = st.slider("Hide transitions below probability", 0.0, 0.2, 0.005, 0.005)
        nodes = {str(n["id"]): n for n in tr["nodes"]}
        order = ["START"] + [str(n["id"]) for n in sorted(tr["nodes"], key=lambda n: -n["count"])] + ["END"]
        # layered layout: BFS depth from START along the most likely edges
        depth = {"START": 0}
        edges = [e for e in tr["edges"] if e["prob"] >= min_p]
        for _ in range(30):
            for e in edges:
                s, d = str(e["source"]), str(e["target"])
                if s in depth and d not in depth:
                    depth[d] = depth[s] + 1
        for n in order:
            depth.setdefault(n, max(depth.values()) + 1)
        by_layer: dict = {}
        for n in order:
            by_layer.setdefault(depth[n], []).append(n)
        pos = {n: (layer, i - len(ns) / 2) for layer, ns in by_layer.items() for i, n in enumerate(ns)}
        overlay = st.session_state.get("overlay", [])
        path = list(zip(["START"] + [str(x) for x in overlay], [str(x) for x in overlay] + ["END"])) if overlay else []
        known = {(str(e["source"]), str(e["target"])) for e in tr["edges"]}
        fig = go.Figure()
        for e in edges:
            s, d = str(e["source"]), str(e["target"])
            (x0, y0), (x1, y1) = pos[s], pos[d]
            fig.add_trace(go.Scatter(x=[x0, x1], y=[y0, y1], mode="lines", line={"width": 0.5 + 6 * e["prob"],
                                     "color": "#86b6ef"}, hoverinfo="text", text=f"{s}→{d} {e['prob']:.0%}"))
        for s, d in path:
            if s in pos and d in pos:
                (x0, y0), (x1, y1) = pos[s], pos[d]
                ok = (s, d) in known
                fig.add_trace(go.Scatter(x=[x0, x1], y=[y0, y1], mode="lines",
                                         line={"width": 3, "color": "#0b0b0b" if ok else "#d03b3b",
                                               "dash": "solid" if ok else "dash"}, hoverinfo="skip"))
        xs = [pos[n][0] for n in order]
        ys = [pos[n][1] for n in order]
        cols = [SERVICE_COLOR.get(nodes.get(n, {}).get("services", ["-"])[0], "#898781") for n in order]
        hov = [nodes[n]["template"] if n in nodes else n for n in order]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="markers+text", text=[n if n in ("START", "END") else f"E{n}" for n in order],
                                 textposition="top center", hovertext=hov, hoverinfo="text",
                                 marker={"size": 16, "color": cols, "line": {"width": 1, "color": "white"}}))
        fig.update_layout(showlegend=False, height=620, margin=dict(l=10, r=10, t=10, b=10),
                          xaxis=dict(visible=False), yaxis=dict(visible=False))
        st.plotly_chart(fig, width="stretch")
        st.caption("Nodes = templates (colour = service); edge width = transition probability in training. "
                   "Overlay (from Investigate): black = a road that exists, red dashed = a road that does not. "
                   "This is a first-order view; the LSTM uses the last h events, so it also catches "
                   "\"a retry is fine once, not five times\".")
    else:
        st.info("No trained model yet (artifacts/demo/transitions.json).")


# ------------------------------------------------------------------ template library
with tab_tpl:
    st.subheader("4 · Template library")
    if templates:
        df = pd.DataFrame(templates.values())
        df["first_seen"] = pd.to_datetime(df["first_seen"], unit="s").dt.strftime("%H:%M:%S")
        df["status"] = [s if s != "new-matched" else f"new → matched to E{int(m)} ({sc:.2f})"
                        for s, m, sc in zip(df["status"], df["matched_to"].fillna(0), df["match_score"].fillna(0))]
        st.dataframe(df[["event_id", "template", "service", "count", "first_seen", "level", "status"]],
                     hide_index=True, width="stretch", height=480)
        cum = df.sort_values("event_id")
        fs = pd.to_datetime(pd.DataFrame(templates.values())["first_seen"], unit="s").sort_values()
        fig = go.Figure(go.Scatter(x=fs, y=list(range(1, len(fs) + 1)), mode="lines", line={"shape": "hv"}))
        fig.update_layout(height=240, margin=dict(l=10, r=10, t=30, b=10), title="templates over time",
                          yaxis_title="distinct templates")
        st.plotly_chart(fig, width="stretch")


# ------------------------------------------------------------------ incidents
with tab_inc:
    st.subheader("Incident reports (one per injected fault)")
    inc = get("/api/incidents", run=RUN)
    if inc:
        s = inc["summary"]
        c = st.columns(4)
        c[0].metric("Requests processed", f"{s['requests_processed']:,}")
        c[1].metric("Faults detected", s["faults_detected"])
        c[2].metric("New templates", s["new_templates"])
        c[3].metric("False alarms / h", "—" if s["false_alarms_per_h"] is None else f"{s['false_alarms_per_h']:.1f}")
        for r in inc["reports"][::-1]:
            with st.expander(r["fault_id"]):
                st.markdown(r["markdown"])
                st.download_button("Download .md", r["markdown"], file_name=f"incident_{r['fault_id']}.md",
                                   key=f"dl{r['fault_id']}")


# ------------------------------------------------------------------ benchmarks
with tab_bench:
    st.subheader("Benchmarks and headline results")
    res_path = ROOT / "reports" / "results.csv"
    tables = ROOT / "reports" / "tables.md"
    if tables.exists():
        st.markdown(tables.read_text(encoding="utf-8"))
    figs = sorted((ROOT / "reports" / "figures").glob("*.png"))
    for i in range(0, len(figs), 2):
        cols = st.columns(2)
        for c, f in zip(cols, figs[i:i + 2]):
            c.image(str(f), caption=f.stem)
    if res_path.exists():
        with st.expander("results.csv (every reported number)"):
            st.dataframe(pd.read_csv(res_path), width="stretch")
