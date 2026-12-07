# Project layout

Back to the [README](../README.md).

```text
desk-buddy/
├── desk_buddy/              Python package (Flask server + pipeline)
│   ├── static/              The web pages: plain HTML, CSS, and ES modules, no build step
│   │   ├── fonts/           Source Serif 4 (SIL Open Font License)
│   │   └── sounds/          CC0 reminder sounds and their CREDITS.md
│   └── laya_answers.json    Laya's precomputed answers (generated)
├── tests/                   pytest tests (offline, except test_judge_live.py)
├── docs/                    Guides for the study, deployment, and Laya's answers
├── .github/
│   ├── workflows/           CI: runs the tests on pushes and pull requests
│   └── workflow-templates/  Azure deploy workflow, inactive until moved to workflows/
├── pyproject.toml           Package metadata and pytest settings
└── requirements.txt         Flask and pytest
```

## The pipeline

Every second, each user's readings pass through these modules in order:

```text
feed.py  →  posture.py  →  judge.py  →  monitor.py
validate    measure,        Laya, then     episode timers,
readings    describe in     stored         reminders,
            sentences       answers,       stats
                            then a rule
```

## Python modules (`desk_buddy/`)

| File | Purpose |
|---|---|
| [`__main__.py`](../desk_buddy/__main__.py) | Command-line entry point: `python -m desk_buddy` and its flags |
| [`server.py`](../desk_buddy/server.py) | Flask routes and static files |
| [`hub.py`](../desk_buddy/hub.py) | Keeps one session per browser cookie, and drops idle ones |
| [`app.py`](../desk_buddy/app.py) | One user's session: calibration, pause, settings, status, the once-a-second tick |
| [`config.py`](../desk_buddy/config.py) | User settings, the calibration record, and study enrollment, saved as JSON |
| [`feed.py`](../desk_buddy/feed.py) | Validates and buffers the readings the browser posts |
| [`posture.py`](../desk_buddy/posture.py) | Measurements, comparison with calibration, and the plain-language sentences |
| [`judge.py`](../desk_buddy/judge.py) | Asks Laya over `/v1/systemone`, then uses the stored answers, then a threshold rule |
| [`laya_answers.json`](../desk_buddy/laya_answers.json) | Laya's stored answers to all 32 sentences (see [LAYA_ANSWERS.md](LAYA_ANSWERS.md)) |
| [`build_answers.py`](../desk_buddy/build_answers.py) | Rebuilds the stored answers from a running Ollama |
| [`monitor.py`](../desk_buddy/monitor.py) | Decides when a habit has lasted long enough to remind; cooldowns and stats |
| [`assets.py`](../desk_buddy/assets.py) | Downloads the MediaPipe web runtime and models, and checks their pinned hashes |
| [`study.py`](../desk_buddy/study.py) | The study: protocol, participants, invites, blocks, and the append-only log |
| [`export.py`](../desk_buddy/export.py) | Turns study logs into episodes, summaries, the reminder effect, and zip downloads |
| [`research.py`](../desk_buddy/research.py) | The `/research` page's API, behind the research key |

## Web pages (`desk_buddy/static/`)

| File | Purpose |
|---|---|
| [`index.html`](../desk_buddy/static/index.html) | The participant page |
| [`camera.js`](../desk_buddy/static/camera.js) | Camera access, MediaPipe pose and phone detection, overlay drawing |
| [`alerts.js`](../desk_buddy/static/alerts.js) | Desktop notifications and sounds |
| [`app.js`](../desk_buddy/static/app.js) | The rest of the participant page: status, "What Laya sees", stats, settings, the study card |
| [`research.html`](../desk_buddy/static/research.html), [`research.js`](../desk_buddy/static/research.js) | The research page: participants, blocks, protocol, summaries, downloads |
| [`style.css`](../desk_buddy/static/style.css) | Styles shared by both pages |

## Docs (`docs/`)

| File | Purpose |
|---|---|
| [`STUDY.md`](STUDY.md) | How to run the study, and what every downloaded column means |
| [`LAYA_ANSWERS.md`](LAYA_ANSWERS.md) | How to regenerate Laya's precomputed answers |
| [`DEPLOY.md`](DEPLOY.md) | Hosting on Azure App Service, environment variables, and settings |
