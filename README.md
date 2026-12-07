# Desk Buddy

Desk Buddy is a webcam habit coach that notices when you've been slouching or using your phone for a while
and sends a gentle reminder. MediaPipe in the browser measures your posture. The server turns those
measurements into plain-English sentences, and [Laya](https://ollama.com/library/laya), a small text-only
decision model, judges them. Video never leaves your browser tab (no one sees it except you), and you don't have to log anything yourself.

## Requirements

### Hardware

| What | Notes |
|---|---|
| A laptop or desktop with a webcam | A built-in camera is fine. We developed and tested on an Apple M1 Pro MacBook Pro. |
| GPU | Optional. MediaPipe uses the GPU when it can and falls back to the CPU. |
| Disk | About 25 MB for the MediaPipe files. About 1 GB more if you run Laya live (the model is 846 MB). |

### Software

| What | Version | Needed for |
|---|---|---|
| Python | 3.13 ([conda](https://docs.conda.io/projects/conda/en/latest/user-guide/install/index.html) recommended) | The server |
| Flask | ≥ 3.0 | The only runtime dependency |
| pytest | ≥ 8 | Running the tests |
| Chrome, Edge, Safari, or Firefox | Recent | Camera, pose detection, reminders |
| [Ollama](https://ollama.com) + `laya` | ≥ 0.40 | Optional: running Laya live. Without it, Desk Buddy uses Laya's precomputed answers. |
| Internet connection | First run only | Downloads the MediaPipe web runtime 1.0.1 and two models (hash-checked, then cached in `~/.desk_buddy/web`) |

## Architecture

```mermaid
---
config:
  flowchart: { nodeSpacing: 30, rankSpacing: 50 }
---
flowchart LR
    subgraph B["1. Browser (your machine)"]
        direction TB
        CAM["Webcam"]
        subgraph MP["MediaPipe"]
            direction TB
            POSE["Pose Landmarker<br/>33 landmarks<br/>~15 per second"]
            OBJ["Object Detector<br/>cell phone<br/>2 per second"]
            POSE ~~~ OBJ
        end
        TICK["Worker ticker<br/>keeps pace in<br/>background tabs"]
        ALERT["Notifications<br/>+ Web Audio<br/>reminders"]
        CAM --> MP
        MP ~~~ TICK ~~~ ALERT
    end
    subgraph S["2. Python server (Flask)"]
        direction TB
        HUB["hub.py<br/>one session per<br/>browser cookie"]
        FEED["feed.py<br/>validate and<br/>buffer readings"]
        POSTURE["posture.py<br/>compare with<br/>calibration,<br/>describe it"]
        JUDGE["judge.py<br/>decide posture<br/>+ phone use"]
        MON["monitor.py<br/>episode timers:<br/>delay, grace,<br/>cooldown"]
        STUDY["study.py<br/>export.py<br/>research.py"]
        HUB --> FEED --> POSTURE --> JUDGE --> MON
        MON -.->|"study<br/>participants only"| STUDY
    end
    subgraph D["3. Decision (fallback chain)"]
        direction TB
        LAYA["Ollama + Laya<br/>choice: posture<br/>yes/no: phone"]
        STORED["laya_answers.json<br/>precomputed<br/>answers"]
        RULE["Threshold rule"]
        LAYA -.->|"unreachable<br/>or > 2 s"| STORED
        STORED -.->|"missing<br/>or stale"| RULE
    end
    B <-->|"→ POST<br/>/api/reading<br/>landmarks +<br/>phone box,<br/>no pixels<br/><br/>← GET<br/>/api/status<br/>every 0.5 s:<br/>reminders"| S
    S -->|"POST<br/>/v1/systemone<br/>sentences only"| D
```

### How it works, once a second for each user

1. **Sense.** The browser runs MediaPipe on the webcam and posts only body-landmark coordinates and an
   optional phone box.
2. **Measure.** The server computes head height, shoulder width, shoulder tilt, and head pitch, smooths them
   over one second, and compares them with your calibrated upright position.
3. **Describe.** The differences become sentences such as *"The person's head has sunk well down toward their
   shoulders."* There are only 32 possible sentences, because Laya can't reason over raw numbers.
4. **Decide.** Laya answers a four-way posture question (upright, slouching, leaning in, tilted) and a yes/no
   phone question. If Ollama isn't running, its precomputed answers are used; if those are missing, a
   threshold rule is used.
5. **Remind.** If poor posture or phone use lasts longer than the delay you set, the server records a
   reminder, and the page shows a notification and plays a sound.

## Privacy

Video and images never leave the browser. Only coordinates reach the server, and only sentences reach Laya.
By default the server listens on `127.0.0.1` only.

## Setup and run locally

1. Create and activate a Python 3.13 environment, then install the dependencies from this folder:

   ```sh
   conda create -n desk-buddy python=3.13
   conda activate desk-buddy
   pip install -r requirements.txt
   ```

2. Optional: to run Laya live, install [Ollama](https://ollama.com), start it, and pull the model:

   ```sh
   ollama pull laya
   ```

3. Start Desk Buddy:

   ```sh
   python -m desk_buddy
   ```

   It opens <http://127.0.0.1:8765>. Useful flags: `--port 9000`, `--no-browser`, and `--bind 0.0.0.0` (to
   listen on every network address). Press Ctrl+C to stop.

4. In the page, **allow camera access**, press **Turn on alerts**, then sit up straight and press
   **Calibrate**. Keep the tab open while you work (it can be in the background). Recalibrate if you move
   your chair or camera.

Run the tests with `pytest`. The Laya tests skip themselves if Ollama isn't running.

| Problem | Fix |
|---|---|
| `Address already in use` | Another program is using port 8765. Run `python -m desk_buddy --port 9000`. |
| Header says **Laya (precomputed)** | Nothing is wrong: Ollama isn't running, so Desk Buddy uses Laya's stored answers. Start Ollama and click the header to check again. |
| **Camera unavailable** | Allow camera access for the page. On macOS, also allow your browser in System Settings > Privacy & Security > Camera. |
| No notifications or sound | Press **Test reminder** and allow notifications. On macOS, also check System Settings > Notifications and Focus modes. |

## Project layout

- See [docs/PROJECT_LAYOUT.md](docs/PROJECT_LAYOUT.md) for what each folder and module does.

- To host Desk Buddy for several people, or to change its configuration and settings, see [docs/DEPLOY.md](docs/DEPLOY.md).

## Research and results

We ran a within-subjects lab study with **12 participants**. Each used Desk Buddy for one block in each of
three conditions, in counterbalanced order:

| Condition | Reminders |
|---|---|
| **Off** | Posture tracked, no reminders sent |
| **Sparse** | First reminder after 60 s of poor posture, repeats every 5 min |
| **Frequent** | First reminder after 10 s of poor posture, repeats every 30 s |

The median block lasted about nine minutes. Eleven participants completed all three blocks, so the paired
tests use **n = 11**. Nine participants also gave a semi-structured interview. Compared with our original
plan, we dropped a "moderate" condition, ran no out-of-lab field days, and didn't analyse NASA-TLX or task
scores.

**Table 1.** Medians across participants. The p-values are Wilcoxon signed-rank tests against reminders off,
doubled because we ran two tests.

| Measure | Off | Sparse | Frequent |
|---|---|---|---|
| Time in poor posture | 42.6% | 25.9% (p = .48) | **18.3% (p = .027)** |
| Slouches of 20 s or more, per hour | 39.6 | 30.7 (p = .93) | **0.0 (p = .020)** |
| Mean slouching episode length | 10.5 s | 8.6 s (p = 1.0) | **5.9 s (p = .027)** |

```mermaid
xychart-beta
    title "Median time in poor posture (%)"
    x-axis ["Off", "Sparse", "Frequent"]
    y-axis "% of block" 0 --> 50
    bar [42.6, 25.9, 18.3]
```

```mermaid
xychart-beta
    title "Median time to sit up straight (s)"
    x-axis ["After a frequent reminder", "Reminders off"]
    y-axis "seconds" 0 --> 20
    bar [3.7, 15.1]
```

With reminders off, the time to sit up straight is measured from the moment a reminder would have been sent.

### Key findings

- **Frequent reminders improved posture.** Time in poor posture fell from 42.6% to 18.3%, and 10 of 11
  participants improved. Nobody's slouch reached 20 s, because the reminder came at 10 s.
- **Reminders worked quickly.** Participants sat up a median of 3.7 s after a frequent reminder, compared with
  15.1 s with reminders off. Reminders were faster for all 10 participants with both measurements.
- **Sparse reminders weren't fairly tested.** In nine-minute blocks, a 60 s delay meant only 8 sparse
  reminders were sent, against 61 frequent ones. Longer sessions are needed.
- **Delivery and detection need work.** The sound played for all 121 reminders, but the pop-up appeared for
  only 26, and 3 of 9 interviewees missed reminders while on other tabs. Phone detection was weak: only two
  phone reminders fired.
- **Laya and the threshold rule agreed about 90% of the time** on whether someone was slouching. Without
  human-labelled video, this measures agreement, not accuracy.
- **Interviews.** All nine interviewees became more aware of their posture, and most described reminders as a
  gentle nudge (*"Now even when the app is not running I correct my posture."*). Five of nine felt watched or
  uneasy about the camera at first, a sign of the Hawthorne effect. Seven of nine said reminders didn't hurt
  their focus. Every "Was this right?" answer (38 of 38) said the reminder was right, but 83 went unanswered.

**Limitations:** a small sample, short lab blocks (which limited sparse reminders), and no field days,
workload measures, or video labels.

- **Run the study yourself:** [docs/STUDY.md](docs/STUDY.md) covers the research tools, lab sessions, and
  what every downloaded column means.
- **Regenerate Laya's precomputed answers:** [docs/LAYA_ANSWERS.md](docs/LAYA_ANSWERS.md).

## Team and credits

Built by team gJABS (team 04): Aditya, Bree, Guleid, Salma, and Joe, for CS 4605/7470 Mobile & Ubiquitous
Computing at Georgia Tech, Fall 2026.

- Pose and phone detection: [MediaPipe](https://ai.google.dev/edge/mediapipe) (Google).
- Decision model: [Laya](https://ollama.com/library/laya), served by [Ollama](https://ollama.com).
- Reminder sounds: CC0 recordings listed in
  [desk_buddy/static/sounds/CREDITS.md](desk_buddy/static/sounds/CREDITS.md). The font is under the SIL Open
  Font License ([OFL.txt](desk_buddy/static/fonts/OFL.txt)).

**License:** this repository doesn't have a license yet. Until one is added, all rights are reserved.

## AI usage

We used Claude (Anthropic, Opus & Sonnet) to consult architecture, help debug and fix issues, figure out Laya
connections & deployment pipelines, and revise wording. All project content, data, and decisions are the
team's own, and we reviewed all AI-edited code & text before finalizing anything.
