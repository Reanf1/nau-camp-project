#!/usr/bin/env bash
set -euo pipefail

# macOS / Linux launcher for nau-camp-project
# Usage:
#   ./scripts/start.sh              # default ports 8000 / 5173
#   ./scripts/start.sh 8001 5174    # custom backend & frontend ports

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND_DIR="$ROOT/backend"
FRONTEND_DIR="$ROOT/frontend"
LOG_DIR="$ROOT/logs"
RUN_DIR="$ROOT/.run"

BACKEND_PORT="${1:-8000}"
FRONTEND_PORT="${2:-5173}"
PROXY_TARGET="http://127.0.0.1:${BACKEND_PORT}"

mkdir -p "$LOG_DIR" "$RUN_DIR"

is_backend_cmd() {
  local cmd="$1" cwd="$2"
  # Only match actual python execution of uvicorn app.main:app or backend/run.py (reject -m pytest / -m py_compile / etc.)
  if [[ "$cmd" =~ (^|[[:space:]])([^[:space:]]*/)?python([0-9.]*)?[[:space:]]+-m[[:space:]]+uvicorn([[:space:]]|$) && "$cmd" == *"app.main:app"* ]]; then
    return 0
  fi
  if [[ "$cmd" =~ (^|[[:space:]])([^[:space:]]*/)?uvicorn([[:space:]]|$) && "$cmd" == *"app.main:app"* ]]; then
    return 0
  fi
  if [[ "$cmd" =~ (^|[[:space:]])([^[:space:]]*/)?python([0-9.]*)?([[:space:]]+-[^m[:space:]][^[:space:]]*)*[[:space:]]+([^[:space:]]*/)?backend/run\.py([[:space:]]|$) ]]; then
    return 0
  fi
  if [[ "$cwd" == "$BACKEND_DIR" && "$cmd" =~ (^|[[:space:]])([^[:space:]]*/)?python([0-9.]*)?([[:space:]]+-[^m[:space:]][^[:space:]]*)*[[:space:]]+(\./)?run\.py([[:space:]]|$) ]]; then
    return 0
  fi
  return 1
}

is_frontend_cmd() {
  local cmd="$1"
  # Reject node --test or non-Vite test runners; match only real node_modules Vite CLI or npm dev server
  [[ "$cmd" =~ (^|[[:space:]])--test([[:space:]=]|$) ]] && return 1
  if [[ "$cmd" =~ node_modules/(\.bin/vite|vite/bin/vite\.js)([[:space:]]|$) ]]; then
    [[ "$cmd" =~ node_modules/(\.bin/vite|vite/bin/vite\.js)[[:space:]]+(build|preview|optimize)([[:space:]]|$) ]] && return 1
    return 0
  fi
  return 1
}

is_project_process() {
  local pid="$1"
  local role="${2:-any}"
  local cmd cwd
  cmd="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ -z "$cmd" ]] && return 2
  cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1 || true)"
  # Must match THIS project's canonical root AND the expected server entrypoint (never match generic pytest/python/node jobs)
  local in_project=0
  if [[ -n "$cwd" && ( "$cwd" == "$ROOT" || "$cwd" == "$ROOT/"* ) ]]; then
    in_project=1
  elif [[ "$cmd" == *"$ROOT/"* || "$cmd" == *"$ROOT "* ]]; then
    in_project=1
  fi
  [[ "$in_project" -eq 1 ]] || return 1
  case "$role" in
    backend)
      is_backend_cmd "$cmd" "$cwd" && return 0
      ;;
    frontend)
      is_frontend_cmd "$cmd" && return 0
      ;;
    *)
      ( is_backend_cmd "$cmd" "$cwd" || is_frontend_cmd "$cmd" ) && return 0
      ;;
  esac
  return 1
}

stop_by_pidfile() {
  local file="$1"
  local label="$2"
  [[ -f "$file" ]] || return 0
  local pid
  pid="$(head -n 1 "$file" | tr -d '[:space:]')"
  rm -f "$file"
  [[ -n "$pid" ]] || return 0
  if is_project_process "$pid" "$label"; then
    echo "[..] stopping $label pid $pid"
    kill "$pid" 2>/dev/null || true
  else
    local rc=$?
    if [[ $rc -eq 1 ]]; then
      echo "[WARN] pid $pid from $file does not belong to this project's $label service, skipping kill"
    fi
  fi
}

stop_by_port() {
  local port="$1"
  local label="$2"
  local pids
  pids="$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  [[ -n "$pids" ]] || return 0
  local pid
  for pid in $pids; do
    if is_project_process "$pid" "$label"; then
      echo "[..] stopping project $label listening on port $port (pid $pid)"
      kill "$pid" 2>/dev/null || true
    else
      echo "[ERR] port $port is occupied by unrelated process pid $pid ($(ps -p "$pid" -o command= 2>/dev/null || echo unknown))" >&2
      echo "      refusing to kill foreign process; stop it manually or pass custom ports" >&2
      return 1
    fi
  done
}

wait_ports_free() {
  local i
  for i in $(seq 1 25); do
    if [[ -z "$(lsof -t -iTCP:"$BACKEND_PORT" -sTCP:LISTEN 2>/dev/null || true)" ]] && \
       [[ -z "$(lsof -t -iTCP:"$FRONTEND_PORT" -sTCP:LISTEN 2>/dev/null || true)" ]]; then
      return 0
    fi
    sleep 0.2
  done
  echo "[ERR] ports $BACKEND_PORT / $FRONTEND_PORT did not release in time" >&2
  return 1
}

wait_http() {
  local url="$1"
  local tries="${2:-60}"
  local i
  for i in $(seq 1 "$tries"); do
    if [[ "$(curl -s -o /dev/null -m 2 -w '%{http_code}' "$url" || true)" == "200" ]]; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

if [[ ! -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  echo "[ERR] backend/.venv not found. Run: cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt" >&2
  exit 1
fi

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "[ERR] node/npm not found. Install Node.js 20.19+ or 22.12+ (recommended Node 24)" >&2
  exit 1
fi

if ! node -e "const [M,m]=process.versions.node.split('.').map(Number); process.exit((M>22||(M===22&&m>=12)||(M===20&&m>=19))?0:1)"; then
  echo "[ERR] Node.js $(node --version) is too old for Vite 8. Install Node.js 20.19+ or 22.12+ (recommended Node 24)" >&2
  exit 1
fi

if [[ ! -d "$FRONTEND_DIR/node_modules" ]]; then
  echo "[ERR] frontend/node_modules not found. Run: cd frontend && npm ci" >&2
  exit 1
fi

stop_by_pidfile "$RUN_DIR/backend.pid" backend
stop_by_pidfile "$RUN_DIR/frontend.pid" frontend
stop_by_port "$BACKEND_PORT" backend
stop_by_port "$FRONTEND_PORT" frontend
wait_ports_free

echo "[..] starting backend on 0.0.0.0:$BACKEND_PORT ..."
python3 - "$BACKEND_DIR" "$BACKEND_PORT" "$LOG_DIR/backend.log" <<'PY'
import subprocess, sys
bdir, port, logp = sys.argv[1:4]
with open(logp, "ab") as f:
    subprocess.Popen(
        [f"{bdir}/.venv/bin/python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", port],
        cwd=bdir, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
    )
PY

if ! wait_http "http://127.0.0.1:${BACKEND_PORT}/api/v1/time" 60; then
  echo "[ERR] backend failed to start; see $LOG_DIR/backend.log" >&2
  exit 1
fi
lsof -t -iTCP:"$BACKEND_PORT" -sTCP:LISTEN | head -n 1 > "$RUN_DIR/backend.pid"
echo "[OK] backend ready: http://127.0.0.1:${BACKEND_PORT}/docs (pid $(cat "$RUN_DIR/backend.pid"))"

echo "[..] starting frontend on 0.0.0.0:$FRONTEND_PORT (proxy -> $PROXY_TARGET) ..."
python3 - "$FRONTEND_DIR" "$FRONTEND_PORT" "$PROXY_TARGET" "$LOG_DIR/frontend.log" <<'PY'
import os, subprocess, sys
fdir, port, target, logp = sys.argv[1:5]
env = os.environ.copy()
env["VITE_API_PROXY_TARGET"] = target
with open(logp, "ab") as f:
    subprocess.Popen(
        ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", port],
        cwd=fdir, env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
    )
PY

if ! wait_http "http://127.0.0.1:${FRONTEND_PORT}/" 60 || ! wait_http "http://127.0.0.1:${FRONTEND_PORT}/api/v1/time" 30; then
  echo "[ERR] frontend failed to start or proxy check failed; see $LOG_DIR/frontend.log" >&2
  exit 1
fi
lsof -t -iTCP:"$FRONTEND_PORT" -sTCP:LISTEN | head -n 1 > "$RUN_DIR/frontend.pid"
echo "[OK] frontend ready: http://127.0.0.1:${FRONTEND_PORT}/ (pid $(cat "$RUN_DIR/frontend.pid"))"
