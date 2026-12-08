#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
backend_root="$project_root/backend"
frontend_root="$project_root/frontend"
data_dir="${ARIA_DEMO_DATA_DIR:-$project_root/.aria}"
api_port="${ARIA_DEMO_API_PORT:-8010}"
preview_port="${ARIA_DEMO_PREVIEW_PORT:-3000}"
python="$backend_root/.venv/bin/python"
vite="$frontend_root/node_modules/.bin/vite"

if [[ ! -x "$python" || ! -x "$vite" ]]; then
    echo "Install the backend and frontend dependencies from README.md first." >&2
    exit 1
fi

umask 077
mkdir -p -- "$data_dir"
data_dir="$(cd -- "$data_dir" && pwd)"
database="$data_dir/demo.sqlite"

# One launcher owns a demo database at a time.
exec 9>"$data_dir/demo.lock"
if ! flock -n 9; then
    echo "The demo is already running for this data directory." >&2
    exit 1
fi

api_pid=
preview_pid=
stop_demo() {
    if [[ -n "$preview_pid" ]]; then kill "$preview_pid" 2>/dev/null || true; fi
    if [[ -n "$api_pid" ]]; then kill "$api_pid" 2>/dev/null || true; fi
    wait || true
}
trap stop_demo EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Aria demo database: $database"
(
    cd -- "$frontend_root"
    VITE_API_URL= npm run build
)
(
    cd -- "$backend_root"
    export ARIA_DATABASE_URL="sqlite:///$database"
    exec "$python" -m uvicorn app.main:app --host 127.0.0.1 --port "$api_port"
) &
api_pid=$!

deadline=$((SECONDS + 30))
until curl --fail --silent --max-time 1 "http://127.0.0.1:$api_port/health" >/dev/null; do
    if ! kill -0 "$api_pid" 2>/dev/null || (( SECONDS >= deadline )); then
        echo "The Aria API did not become ready." >&2
        exit 1
    fi
    sleep 0.25
done

(
    cd -- "$frontend_root"
    export ARIA_DEMO_API_PORT="$api_port"
    exec "$vite" preview --config "$project_root/scripts/cloud-vite.config.mjs" \
        --host 0.0.0.0 --port "$preview_port" --strictPort
) &
preview_pid=$!

wait -n "$api_pid" "$preview_pid"
