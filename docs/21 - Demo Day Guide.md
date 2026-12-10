---
tags: [aiml, el-project, log-anomaly-detection, demo, runbook]
created: 2026-12-10
updated: 2026-12-10
status: the plan for presenting; tested on Windows 11 + Docker Desktop
---

# Demo Day Guide

Related: [[17 - How to Run]] · [[16 - Fault Catalogue Explained]] · [[20 - Project Story and Objectives]]

The short version of [[17 - How to Run]]: only what is needed to present. Main demo = **story mode** (a recorded run replayed with narration). Live fault clicking only if asked.

## Table of Contents

- [[#Before you start|Before you start]]
- [[#1. Start everything|1. Start everything]]
- [[#2. Main demo: story mode (fixcheck2)|2. Main demo: story mode (fixcheck2)]]
- [[#3. Only if asked: live demo with F3 and F7|3. Only if asked: live demo with F3 and F7]]
- [[#4. When finished|4. When finished]]
- [[#If something goes wrong|If something goes wrong]]

## Before you start

- Laptop on charger, sleep turned off.
- One terminal (PowerShell) opened in the project folder `D:\Skills\Projects\EL\EL2k26\LogDetecion`. All commands below go into this one terminal.
- No internet needed. Avoid the React page (`/ui`): it loads React from the internet.
- Rehearse steps 1–2 once the day before.

## 1. Start everything

1. Open **Docker Desktop** and wait until it shows *Engine running*.
2. In the terminal:

```powershell
docker compose -f deploy/docker-compose.yml up -d
```

It finishes in a few seconds and the prompt comes back. Do **not** use Docker Desktop's ▶ button for the whole group: it can also start the spare `payment-v2` container (used only by F7), which would mix reworded logs into normal traffic.

3. Open **http://localhost:8501** in **one** browser tab (two dashboards double the load on the detector).

The ports 7900/7910 this laptop needs (Windows reserves 9000) are set in `deploy/.env`, so the command needs nothing extra.

## 2. Main demo: story mode (fixcheck2)

No command needed.

1. Sidebar: **Run** = `● live`, **Recorded run to play** = `fixcheck2`.
2. Press **▶ Play story**.
3. Open the **Overview** tab and talk over the narration panel. Takes about 7 minutes.

| Time | Chapter | What to point at |
|---|---|---|
| 0:00 | Normal traffic | "All quiet"; a rare restock may show as a held-back suspect, not an incident |
| 1:00 | **F1 Slow payment** (loud) | Incident card within ~4 s; keyword alert also fires; health check misses it |
| 2:30 | **F3 Stock step skipped** (silent) | Card "Requests skipped the inventory step", **SILENT FAILURE** badge; keyword, error-rate and health stay ✘ |
| 4:00 | **F7 Deploy that rewords logs** (not a fault) | Deploy check: vanilla DeepLog flags thousands of requests, LogPulse a handful |
| ~7:00 | Scoreboard | Who caught what, and how fast |

- There is no pause. **■ Stop** ends the replay; **▶ Play story** starts again from the beginning. Nothing breaks either way.
- After it ends, everything stays on screen: explain at your own pace.
- Optional: move **Refresh (s)** from 2 to 5.

## 3. Only if asked: live demo with F3 and F7

In the same terminal:

```powershell
.venv\Scripts\python scripts\live.py
```

It starts a fresh live run and steady checkout traffic, then keeps running (the terminal stays busy; that is expected). On the dashboard: **Live** tab → **7 · Fault control**.

1. **F3 · Skip stock step**: click to start. Show: all responses still OK, yet on the Overview tab a SILENT FAILURE card appears within ~3 s and only LogPulse (and vanilla DeepLog) catch it. Click **F3** again to stop. Wait ~30 s until everything is green and LogPulse goes quiet.
2. **F7 · Deploy**: click to start. Show the deploy check: vanilla DeepLog climbs fast, LogPulse stays low. Click **F7** again to roll back.
3. Press **Ctrl+C** in the terminal: traffic stops and every fault is restored.

Faults other than F7 also stop by themselves after 90 s. Switching tabs while a fault runs is safe. Don't press ▶ Play story while live traffic runs (the story would replace the live run).

## 4. When finished

```powershell
docker compose -f deploy/docker-compose.yml stop
```

Or simply quit Docker Desktop.

## If something goes wrong

| Problem | Fix |
|---|---|
| Dashboard shows *timed out* | Wait 10 s and refresh the tab; make sure only one dashboard tab is open |
| Page does not load at all | Docker Desktop not running, or step 1 not done: run the start command again |
| `scripts/live.py` says *No detector* | Run the start command (step 1) first |
| Anything else during the talk | Sidebar **Run** dropdown → pick `fixcheck2`: the finished results, nothing live needed |
| No laptop / Docker at all | The one-page project site (needs internet) |
