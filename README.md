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

On Windows, install Python 3.11 or newer and Node.js 24. Extract the project to a
folder you plan to keep and double-click **`Set Up Aria.cmd`** once. After that,
**`Start Aria.cmd`** starts both services and opens the dashboard at
`http://localhost:5173`. You can close the browser and reopen the same address
while Aria is running. Use **`Stop Aria.cmd`** to stop the services.

To start Aria in the background when you sign in to Windows, double-click
**`Start Aria at Sign-in.cmd`** after setup. To disable automatic startup, open
`shell:startup` from Windows Run and remove the **Aria** shortcut. By default,
the Windows launcher saves your data in `backend/aria.db`. Keep using the same
installation folder so the launcher reopens your database.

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

### Optional local language model

On Windows, run **`Set Up Aria AI.cmd`** after the normal setup. It downloads
the CPU build of llama.cpp and the 2.5 GB Qwen3 4B model into `.aria/model`.
Run **`Stop Aria.cmd`** and then **`Start Aria.cmd`** so the app starts the model.
The sign-in shortcut also starts it on subsequent sign-ins.

For manual setup, download [llama.cpp](https://github.com/ggml-org/llama.cpp/releases)
and a compatible GGUF model such as
[Qwen3-4B-Instruct-2507 Q4_K_M](https://huggingface.co/bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF).
Start the server in a separate terminal:

```sh
llama-server --model path/to/model.gguf --alias aria-demo --host 127.0.0.1 --port 8086
```

Set `ARIA_LOCAL_MODEL=aria-demo` in `backend/.env` and restart Aria. If you choose a
different port, set `ARIA_LOCAL_MODEL_PORT` to match. Try “Could you pull up everything
on my to-do list?” in **Ask Aria**. The model interprets paraphrased task and event
list requests and extracts fields from natural-language creation requests. For
example, try “Add an event for 12/21 called Fictional Winter Workshop and have it
block the entire day” or “Add a task to review the draft by tomorrow, about
45 minutes.” Aria validates the fields, resolves yearless dates to their next
occurrence, and displays a proposal before saving to the active profile.
Built-in commands such as “show my tasks” and “add task: Review fictional brief”
work offline, and saving a proposed change still requires confirmation.

To evaluate the configured model against task and event paraphrases, run
`ARIA_LIVE_MODEL=aria-demo python -m pytest tests/test_live_assistant_model.py`
from `backend` on Linux. Set `ARIA_LIVE_MODEL_PORT` if the server uses another port.

### Run the demo in Codex Cloud

After creating `backend/.venv` and installing the frontend dependencies, run
`bash scripts/start-cloud-demo.sh` from the checkout. The launcher serves the
dashboard on the Cloud HTTP preview port (3000) and saves profiles, tasks, and
events in `.aria/demo.sqlite` in the checkout. Stop with Ctrl+C and rerun the same
command to pick up where you left off. With a new browser or preview URL, select
your saved profile in **Using Aria as**.

Set `ARIA_DEMO_DATA_DIR` to another directory in the workspace to keep the
database outside the checkout or to run an isolated smoke test. Use the same
directory each time you resume the demo. To move data to a replacement
workspace, stop the demo, copy `demo.sqlite` to private storage, and place it in
the new data directory before starting. Keep the database out of Git.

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

