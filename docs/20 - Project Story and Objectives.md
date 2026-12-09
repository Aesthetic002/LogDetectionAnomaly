---
tags: [aiml, el-project, log-anomaly-detection, objectives, research-questions, story]
created: 2026-12-09
updated: 2026-12-09
status: canonical — this note is the project's framing; the other notes are detail
---

# Project Story and Objectives

Related: [[00 - Project Hub]] · [[14 - Metrics and Baselines]] · [[15 - Our Improvements]] · [[16 - Fault Catalogue Explained]]

## Table of Contents

- [[#The one-line pitch|The one-line pitch]]
- [[#The problem in one example|The problem in one example]]
- [[#Research questions|Research questions]]
- [[#Objectives and targets|Objectives and targets]]
- [[#What we found so far|What we found so far]]
- [[#How the pieces map to the questions|How the pieces map to the questions]]
- [[#The three-minute story|The three-minute story]]
- [[#What we say openly|What we say openly]]

## The one-line pitch

**LogPulse catches the failures that never print "ERROR", tells you which step broke, and stays quiet when developers change their log messages.**

Everything in the repo serves that sentence. The faults (F1–F7), detectors (B1–B3, DeepLog variants, RF) and experiments (E1–E13) are the evidence for it, not the goal.

## The problem in one example

A customer checks out on our demo shop. The orders service is supposed to reserve stock, then charge the card. After a bad code change it **skips the stock reservation**: the card is charged, the order "completes", and the customer gets `200 OK`. Every log line is an ordinary INFO line.

| Conventional monitoring | Fires? | Why not |
|---|---|---|
| Keyword alert (`ERROR`, `timeout`, `failed`) | no | no such word appears |
| Error-rate threshold (> 5% non-2xx) | no | every response is 200 |
| Health check (`/health`) | no | every service is up |
| **LogPulse** | **yes, in seconds** | the request took a road that never exists in normal traffic: `Created order` → `Calling payment`, with no `Calling inventory` in between |

This is fault **F3**. Industry surveys (TrainTicket, IEEE TSE) report that many real microservice faults look like this: they span services and print no obvious error. That gap is the reason the project exists.

## Research questions

| | Question | Why it matters | Evidence |
|---|---|---|---|
| **RQ1** | Can a model of *normal request flow* catch silent failures that keyword, error-rate and health-check alerts miss? | Conventional monitoring only sees loud failures. | Live runs, faults F1–F6, "who caught it" scoreboard |
| **RQ2** | Can the detector stay accurate when log messages change (new versions, rewordings)? | Real logs change constantly; a detector that floods after every deploy gets switched off. | BGL chronological split (E10), live deploy F7 |
| **RQ3** | How much does the evaluation method change the score, and when do simple classical models win? | Published F1 scores are inflated by random splits; practitioners need honest numbers. | HDFS + BGL, random vs chronological (E2, E3) |
| **RQ4** | Is it usable by an on-call engineer: fast, quiet and explained? | A practitioner survey (312 engineers, IEEE TSE 2025) asks for detection within ~5 s, precision/recall above 60% and explanations. | Time to detect, false incidents per hour, lines to read per incident |

## Objectives and targets

Each objective has a number we either meet or report as missed. Targets come from the practitioner survey (Ma et al., TSE 2025) where one exists.

| # | Objective | Target | RQ |
|---|---|---|---|
| O1 | **Detect** injected faults, including the silent one (F3 skipped step; F4 retry storm turned out only partly visible) | ≥ 5 of the 6 fault types F1–F6 (F7 is a deploy, measured by O3); conventional alerts expected to miss the silent ones | RQ1 |
| O2 | **Detect fast** | median time to detect ≤ 5 s | RQ4 |
| O3 | **Stay quiet** on healthy traffic and through a deploy that rewords logs | ≤ 1 false incident per hour; vanilla DeepLog for comparison | RQ2, RQ4 |
| O4 | **Explain** every incident in plain English | names the service, the broken step (expected vs observed), impact, and ≤ 20 raw lines of evidence | RQ4 |
| O5 | **Robust to changing logs** on a public benchmark | BGL chronological F1 above the best classical model and above vanilla DeepLog | RQ2 |
| O6 | **Evaluate honestly** | chronological splits, parser fitted on training data only, random-split gap reported per model | RQ3 |

An **incident** is what a person is paged for: anomalous requests grouped by the service they blame and by time, confirmed once at least 3 requests agree or one request shows a never-seen error message. One stray odd request is logged as *suspect*, not paged. See [[#How the pieces map to the questions]].

## What we found so far

Reduced protocol (seed 0, short live runs); numbers come from `reports/results.csv` and the recorded runs in `data/demo/runs/`.

**RQ2 — the main result.** On BGL with a chronological split, **48% of test windows contain a log template never seen in training**. Vanilla DeepLog treats every one of them as an anomaly and scores **F1 0.19** (precision 0.11). With the unseen-template policy and adaptive top-p the same trained model scores **F1 0.73**, about **twice the best classical model** (Decision Tree, 0.36), and it needs no anomaly labels.

| BGL, chronological | F1 |
|---|---|
| Vanilla DeepLog (unseen = anomaly, top-g) | 0.19 |
| Best classical, supervised (Decision Tree) | 0.36 |
| Random Forest | 0.36 |
| DeepLog + severity fallback (P3) + top-p | 0.72 |
| **DeepLog + semantic matcher (P4) + top-p (ours)** | **0.73** |

On BGL most of the jump comes from *not* treating new INFO-level templates as anomalies; the word-similarity matcher adds a little on top. Its job shows in the live deploy (F7), where reworded messages are mapped back to their old templates.

**RQ3 — classical models are strong on HDFS.** With a chronological split, Random Forest and Decision Tree reach F1 0.998 on HDFS while DeepLog reaches 0.3–0.6 depending on seed. We say this openly; a 2025 Q1 study (Ali et al., EMSE) found the same. DeepLog's value is that it needs no labels and it catches order faults (F3) that count-based models cannot see.

**RQ3: a random split flatters every model on BGL (E3).** Same parse, same models, one seed; only the split changes. On BGL, log messages change over time, so testing on randomly chosen windows lets models see "the future" during training:

| BGL, F1 | Random split | Chronological | Inflation |
|---|---|---|---|
| Random Forest | 0.99 | 0.35 | +0.64 |
| Logistic regression | 0.99 | 0.23 | +0.76 |
| Decision tree | 0.97 | 0.26 | +0.71 |
| PCA | 0.86 | 0.40 | +0.46 |
| DeepLog | 0.52 | 0.19 | +0.33 |

On HDFS, whose messages do not drift, the split barely matters for the supervised models (RF 0.998 both ways; DeepLog 0.67 vs 0.59). So the split matters exactly when logs change, which is the setting LogPulse is built for. Figure: `reports/figures/fig_random_vs_chrono.png`. E3 fits the parser on all data (it isolates the split), so its chronological numbers differ slightly from E2's honest-parse table above.

**RQ1 / RQ4 — live, incident level.** Gold run `fixcheck2` (7.2 min: F1 slow payment, F3 skipped stock step, F7 deploy), scored with `scripts/story.py`, and the same run replayed through the detector with `scripts/playback.py`:

| Fault | Keyword | Error rate | Health check | Vanilla DeepLog | **LogPulse** |
|---|---|---|---|---|---|
| F1 Slow payment | ✔ 3.2 s | ✔ 13.5 s | ✘ | ✔ 10.3 s | **✔ 4.3 s** |
| F3 Stock step skipped *(silent)* | ✘ | ✘ | ✘ | ✔ 2.6 s | **✔ 2.6 s** |
| Caught | 1/2 | 1/2 | 0/2 | 2/2 | **2/2** |
| Requests flagged during the deploy (2,530, none faulty) | — | — | — | 2,431 | **16** |

Playback of the same run: F1 4.2 s, F3 3.3 s, 12 requests flagged during the deploy, so the result reproduces.

- Incident grouping turns ~1,500 flagged requests into **3 incidents**; 8 one-off odd requests (rare restocks) are held back as suspects, not paged.
- LogPulse raised **1 false incident** in 4.2 fault-free minutes: while the deploy swapped the payment container, 12 requests really failed with `Payment service unreachable`. The keyword alert fired on it too. It counts against us because no fault was injected.
- 7-minute runs are too short for a per-hour false-incident rate (one incident = 14/h), so O3 was measured separately (below).

**The other four faults** (run `faults_rest`, 7 min: F2, F4, F5, F6, 60 s each; `scripts/demo.py faults_rest --faults F2 F4 F5 F6`). Together with the gold run, every fault type F1–F6 has been tested once:

| Fault | Keyword | Error rate | Health check | Vanilla DeepLog | **LogPulse** |
|---|---|---|---|---|---|
| F1 Slow payment | ✔ 3.2 s | ✔ 13.5 s | ✘ | ✔ 10.3 s | **✔ 4.3 s** |
| F2 Payment down | ✔ 0.5 s | ✔ 11.5 s | ✔ 33.6 s | ✔ 2.7 s | **✔ 2.3 s** |
| F3 Stock step skipped *(silent)* | ✘ | ✘ | ✘ | ✔ 2.6 s | **✔ 2.6 s** |
| F4 Retry storm | ✔ 1.7 s | ✔ 52.6 s | ✘ | ✔ 7.0 s | **✔ 3.4 s** |
| F5 Database exhaustion | ✔ 2.6 s | ✔ 22.9 s | ✘ | ✔ 4.7 s | **✔ 4.7 s** |
| F6 Inventory paused | ✔ 3.0 s | ✔ 53.9 s | ✔ 24.6 s | ✔ 4.7 s | **✔ 4.7 s** |
| **Caught** | 5/6 | 5/6 | 2/6 | 6/6 | **6/6** |
| Median time to detect | 2.6 s | 22.9 s | 29.1 s | 4.7 s | **3.9 s** |

What this says, stated plainly:
- **LogPulse caught all six fault types; the only one conventional alerts missed is the silent one (F3).**
- **On loud faults the keyword alert is faster** (0.5–3.2 s against 2.3–4.7 s). LogPulse waits for three requests to agree before paging; that costs about 2 s and is what keeps one-off odd requests from waking anyone.
- **F4 is only partly silent.** It was designed as a silent fault, but about 7% of its orders end in `Order … failed after 4 payment attempts`, which the keyword alert catches. We reclassified it (`SILENT = {"F3"}` in `eval/live.py`).
- Vanilla DeepLog also catches all six, but it is slower on F1 and F4 and it floods during the deploy (2,431 requests against 16).
- One extra LogPulse incident in `faults_rest`: 3 inventory requests timed out 35 s into F2 (payment down). It falls inside a fault window, so it is not scored as false; its card says "likely a side effect".
- One run per fault (reduced protocol); the full protocol repeats each fault 10 times.

**Two hours of healthy traffic** (run `quiet_2h`; `scripts/demo.py quiet_2h --fault-free 120 --rate 20`; 120.2 minutes, 139,644 requests, no faults, no deploy):

| | Keyword | Error rate | Health check | Vanilla DeepLog | **LogPulse** |
|---|---|---|---|---|---|
| False incidents in 2 h | 1 | 0 | 0 | 1 | **0** |
| Per hour | 0.5 | 0 | 0 | 0.5 | **0** |

- LogPulse flagged 25 single odd requests (0.02% of traffic) and held all of them back as suspects; none reached three agreeing traces, so nothing was paged.
- Without the grouping step those 25 requests would have been 25 pages, about 12 per hour (the old trace-level count in `quiet_2h__summary.md`). Grouping is what makes O3 achievable.
- This window has no deploy. The deploy is covered by the gold run, where LogPulse flagged 16 of 2,530 requests and raised the one false incident described above.

| Objective | Status (reduced protocol) |
|---|---|
| O1 detect, incl. silent | **met**: 6 of 6 fault types caught (one run each); conventional alerts miss F3 |
| O2 ≤ 5 s | **met**: median 3.9 s over F1–F6 (range 2.3–4.7 s) |
| O3 ≤ 1 false incident / h | **met**: 0 false incidents in 2 hours of healthy traffic (keyword and vanilla DeepLog: 1 each); the deploy in the gold run caused 1 |
| O4 explained | met: every incident has a card with the broken step, impact and evidence |
| O5 BGL above classical | met: 0.73 vs 0.36 |
| O6 honest evaluation | **met**: chronological splits throughout; E3 shows a random split inflates BGL F1 by 0.33–0.76 per model, and barely changes HDFS |

## How the pieces map to the questions

```mermaid
flowchart LR
    L[Raw logs<br/>4 services] --> P[Parse<br/>Drain3 templates]
    P --> S[Group by trace ID]
    S --> D[Score each step<br/>DeepLog + top-p]
    P --> M[Semantic matcher<br/>new template → known]
    M --> D
    D --> I[Incident grouping<br/>service + time, ≥3 requests]
    I --> E[Plain-English card<br/>what broke, impact, evidence]
    I --> SB[Who-caught-it scoreboard<br/>vs keyword / error-rate / health]
```

| Piece | Code | Answers |
|---|---|---|
| Drain3 parser, GA metric | `src/logpulse/parsing/drain_parser.py` | O6 |
| Trace-ID sessions | `src/logpulse/online/sessionizer.py` | RQ1 |
| DeepLog, top-p, step-wise scoring | `src/logpulse/models/deeplog.py`, `online/detector.py` | O1, O2 |
| Semantic template matcher | `src/logpulse/models/template_matcher.py` | O3, O5 |
| Incident grouping and plain-English cards | `src/logpulse/online/incidents.py` | O3, O4 |
| Who-caught-it scoreboard | `src/logpulse/eval/live.py`, dashboard *Story* tab | O1, O2 |
| Conventional baselines B1–B3 | `online/detector.py` | RQ1 |
| Chronological vs random splits | `src/logpulse/eval/experiments.py` | O6 |
| Playback of recorded runs (no Docker) | `scripts/playback.py` | demo |

## The three-minute story

Use this order in the review, the expo and the report.

1. **The problem (30 s).** Show the F3 example table above. "Three standard alarms, all silent."
2. **The idea (30 s).** Logs → templates → one sequence per request → a model that learned which step follows which.
3. **Live (90 s).** Playback or live run: slow payment (keyword and error-rate alerts catch it too), skipped stock step (no conventional alert fires; the learned models do, and LogPulse's incident card explains it), deploy with reworded logs (vanilla DeepLog floods, LogPulse stays quiet).
4. **The scoreboard (15 s).** Faults × detectors grid with times to detect.
5. **The honest numbers (15 s).** BGL 0.19 → 0.73; classical models win on HDFS and we say so.

## What we say openly

- Reduced protocol: one training seed for most rows, short live runs. Scripts take flags for the full protocol ([[17 - How to Run]]).
- The demo app is small (4 services, ~35 templates). TrainTicket is the generalisation target, not done.
- Parameter-value anomalies (a normal message with an unusual number in it) are not detected; see HitAnomaly in the research background.
- Incident grouping trades a little time to detect (waiting for 3 agreeing requests) for far fewer pages. Both numbers are reported.
