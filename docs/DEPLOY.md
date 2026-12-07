# Hosting and configuration

Back to the [README](../README.md).

- [Command-line options and environment variables](#command-line-options-and-environment-variables)
- [Settings](#settings)
- [Running on Azure App Service](#running-on-azure-app-service)

## Command-line options and environment variables

| Flag | Environment variable | Default | What it does |
|---|---|---|---|
| `--port` | `PORT` | `8765` | Port to listen on |
| `--bind` | `DESK_BUDDY_BIND` | `127.0.0.1` | Address to listen on. `0.0.0.0` listens on every network address. |
| `--max-users` | `DESK_BUDDY_MAX_USERS` | `20` | How many browsers can use Desk Buddy at once |
| `--no-browser` | | | Don't open a browser tab on start |
| | `DESK_BUDDY_HOME` | `~/.desk_buddy` | Where settings, calibration, study data, and downloads are kept |
| | `OLLAMA_HOST` | `http://localhost:11434` | The Ollama server. It can be an `https://` URL. |
| | `DESK_BUDDY_MODEL` | `laya` | The Ollama model to ask |
| | `DESK_BUDDY_SECURE_COOKIES` | off | Set to `1` to send the session cookie over HTTPS only |
| | `DESK_BUDDY_RESEARCH_KEY` | unset | Turns on the research tools; at least 16 characters (see [STUDY.md](STUDY.md)) |

The Ollama server and model apply to everyone, so they come from the environment instead of the page.

## Settings

Each browser has its own settings, saved as soon as they change to
`<DESK_BUDDY_HOME>/users/<session id>/settings.json`, next to that browser's calibration. The browser
remembers the camera choice.

| Setting | Default | What it does |
|---|---|---|
| Slouch reminder after | 20 s | How long poor posture lasts before a reminder |
| Phone reminder after | 30 s | How long phone use lasts before a reminder |
| Repeat reminders every | 2 min | Cooldown before reminding again about the same episode |
| Ignore corrections shorter than | 3 s | Brief good readings that don't reset the timer |
| Sensitivity | Medium | Low and high scale the posture thresholds by 1.4× and 0.7× |
| Detect phone use | On | Turns phone detection and reminders on or off |
| Desktop notifications, sound | On | How the browser delivers reminders |
| Sound | Chime | Gentle, standard, or attention sounds. Choosing one plays it. |
| Camera | Default | Which camera the browser uses |

During a study block, the block's condition can set these and lock them. They go back when the block ends.

## Running on Azure App Service

Create a Linux web app with the Python 3.13 runtime and configure it once:

```sh
az appservice plan create -g <resource-group> -n <plan> --is-linux --sku B1
az webapp create -g <resource-group> -p <plan> -n <app-name> --runtime "PYTHON:3.13"
az webapp config set -g <resource-group> -n <app-name> \
  --startup-file "python -m desk_buddy --no-browser --bind 0.0.0.0 --port 8000"
az webapp config appsettings set -g <resource-group> -n <app-name> --settings \
  DESK_BUDDY_HOME=/home/desk_buddy DESK_BUDDY_SECURE_COOKIES=1 \
  SCM_DO_BUILD_DURING_DEPLOYMENT=true PYTHONUNBUFFERED=1
az webapp update -g <resource-group> -n <app-name> --https-only true
```

Then deploy from the project folder (repeat this to redeploy):

```sh
python -m zipfile -c release.zip desk_buddy requirements.txt pyproject.toml
az webapp deploy -g <resource-group> -n <app-name> --src-path release.zip --type zip
```

App Service sends traffic to port 8000. The app settings do this:

| App setting | Value | Why |
|---|---|---|
| `DESK_BUDDY_HOME` | `/home/desk_buddy` | Only `/home` survives restarts, so settings and downloads persist. |
| `DESK_BUDDY_SECURE_COOKIES` | `1` | Browsers only send the session cookie over HTTPS, which `--https-only` enforces. |
| `SCM_DO_BUILD_DURING_DEPLOYMENT` | `true` | Installs `requirements.txt` on deploy. |
| `PYTHONUNBUFFERED` | `1` | Shows startup messages in the log stream right away. |

### Automated deploys (template)

[azure-app-service.yml](../.github/workflow-templates/azure-app-service.yml) builds, tests, and deploys on
each push to `main`, and applies the settings above itself. It's inactive until you move it to
`.github/workflows/` and add these to the repository:

| Name | Kind | Value |
|---|---|---|
| `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `AZURE_TENANT_ID` | Secrets | A service principal that can deploy to the web app |
| `AZURE_SUBSCRIPTION_ID` | Secret | The subscription the web app is in |
| `AZURE_RESOURCE_GROUP` | Variable | The web app's resource group |
| `AZURE_WEBAPP_NAME` | Variable | The web app's name |

### Laya on a hosted app

App Service has no Ollama server, so the hosted app uses Laya's stored answers and the header shows
**Laya (precomputed)**. To use live Laya instead, run Ollama somewhere else and set its URL:

```sh
az webapp config appsettings set -g <resource-group> -n <app-name> --settings OLLAMA_HOST=https://<host>
```

App settings survive redeploys. Before you set it:

- **Protect the server.** Ollama has no authentication, so anyone who can reach a public URL can use it and
  pull or delete models. Desk Buddy can't send credentials yet, so a URL behind a password or token check
  won't work.
- **The URL must serve** Ollama's `/api/tags` and `/v1/systemone`, with a certificate App Service trusts.
  Otherwise Desk Buddy keeps using the stored answers, and the log stream says why.
- **Expect slow judging without a GPU.** A question that takes over 2 seconds counts as a failure. After a
  failure, Desk Buddy uses the stored answers and tries again every 30 seconds.
- **Only sentences are sent.** Video and landmarks never reach that server, and visitors can't see its URL.

### Limits to know before you share the URL

- Each browser gets its own private Desk Buddy, tied to a cookie. A new browser or cleared cookies means
  calibrating again.
- There's no login, so anyone with the URL can use it, but nobody can see anyone else's data.
- Keep it to **one instance and one process**. Sessions live in memory, so don't scale out or run
  multi-worker gunicorn.
- Up to 20 browsers can use it at once (not load tested). When it's full, sessions without a running camera
  make room first.
- The browser only allows the camera over HTTPS or on `localhost`. The `azurewebsites.net` address is HTTPS.
