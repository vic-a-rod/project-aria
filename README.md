# Project Aria

Aria is a local-first productivity assistant focused on sustainable planning. The first milestone is intentionally useful without an AI model: manage tasks, explain priority recommendations, and keep personal data on the user's computer.

## Current milestone

The repository is building Version 1: the complete local, typed Aria. The current
foundation provides:

- Task creation, editing, completion, deletion, search, and filtering
- User-defined categories and tags
- Deadlines, estimated effort, importance, and fixed/flexible scheduling
- Deterministic, explainable priority scores
- SQLite persistence
- A responsive dashboard
- Lightweight local profiles for two-person demo testing (no login or verification)
- Task and event creation, editing, deletion, and profile separation in the dashboard
- Backend tests

Version 1 will add the complete task/event/application model, deterministic planning,
typed natural-language commands, and email/calendar connections. Version 2 adds
speech input and output; Version 3 moves the same core to a permanent server for apps
and web; Version 4 adds dedicated household speaker/microphone devices. See
[`docs/roadmap.md`](docs/roadmap.md).

## Repository layout

```text
backend/   FastAPI API, SQLite persistence, and scheduling domain logic
frontend/  React and TypeScript dashboard
docs/      Architecture and project decisions
```

## Run locally

After completing the one-time backend and frontend setup below, Windows users can
double-click **`Start Aria.cmd`** in the repository root. It starts both local
services, waits until they are ready, and opens the dashboard automatically. Use
**`Stop Aria.cmd`** to stop services created by the launcher.

### Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`; interactive documentation is at `http://localhost:8000/docs`.

### Frontend

In another terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

Use the profile control in the header to create and switch between local demo
profiles. Profiles deliberately have no password, verification, or access control;
they are a testing convenience for trusted people sharing this installation. Tasks
and events are separated by profile. Authentication and full per-user isolation
remain Version 3 work.

Developers can set `VITE_ENABLE_TESTER_CONSOLE=true` before starting the frontend to
show the local diagnostics panel. The flag only hides the panel from the normal demo
interface and must not be treated as a security boundary.

### Optional local model for Plan with Aria

The deterministic assistant works with the model disabled, the default. The local
model adds phrasing support for tasks, all-day events, and timed events that start
and end on the same date. For a timed event, include a range such as
`December 18 from 2–4 PM`. Aria uses your local time zone and asks when the date or
time range is unclear. Confirm the preview to save a change.

After you provision a compatible Ollama runtime, run the standalone Ollama
server in its own terminal with cloud features and
inference request logging disabled:

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11434"
$env:OLLAMA_NO_CLOUD = "1"
$env:OLLAMA_DEBUG_LOG_REQUESTS = "0"
$env:OLLAMA_DEBUG = "0"
$env:OLLAMA_NUM_PARALLEL = "1"
ollama serve
```

Aria checks the cloud status before providing text to the runtime. This integration
requires an Ollama release with the local `/api/status` endpoint, such as 0.40.20.
The configured model must already be available locally. For a connectivity check:

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:11434/api/status |
  Select-Object -ExpandProperty cloud
```

The response should show `disabled = True`. With that server running, provision
the exact model separately from another terminal:

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11434"
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

Start Aria from a terminal with these settings, or put them in the backend's
local `.env`. If Aria is already running, stop its existing launcher processes
before starting it with the new settings:

```powershell
$env:ARIA_LOCAL_MODEL_ENABLED = "true"
$env:ARIA_LOCAL_MODEL_NAME = "qwen3:4b-instruct-2507-q4_K_M"
$env:ARIA_LOCAL_MODEL_TIMEOUT_SECONDS = "25"
.\scripts\start-aria.ps1
```

With Aria running, request a fictional preview through its API:

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/assistant/messages `
  -Method Post -ContentType "application/json" `
  -Body '{"text":"I need to review the fictional syllabus; it takes 90 minutes for school."}'
```

Expect `requires_confirmation` and an Education task preview with 90 estimated
minutes. Check the draft in the UI before confirming. When the runtime is unavailable,
the same app continues to support the deterministic commands.

To repeat the fictional end-to-end regression with the running local model,
run the following from the repository root. The test uses a temporary database.

```powershell
$env:ARIA_TEST_LIVE_OLLAMA = "1"
Push-Location backend
try { .\.venv\Scripts\python.exe -m pytest -q tests/test_ollama_assistant.py -k live_qwen }
finally { Pop-Location; Remove-Item Env:\ARIA_TEST_LIVE_OLLAMA }
```

## Data and privacy

Every clone starts empty. Aria does not ship with the maintainer's tasks, calendar,
applications, preferences, database, credentials, or machine-specific configuration.

Local databases, environment files, credentials, tokens, and real personal data are
ignored by Git. Only fictional sample data should appear in issues, tests,
screenshots, or documentation. See [docs/privacy.md](docs/privacy.md) for the data
boundary contributors must preserve.

## Development principles

- Keep calculations and state changes in deterministic application code.
- Require previews or confirmation before consequential future actions.
- Treat rest and unscheduled time as valid planning results.
- Keep integrations read-only until users explicitly grant narrower permissions.
- Prefer small, reviewable changes with tests.

## License

Project Aria is available under the [MIT License](LICENSE).
