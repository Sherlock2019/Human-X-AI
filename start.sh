#!/usr/bin/env bash
# HumanXai launcher:  ./start.sh [start|stop|restart|status|test|dana]
#   start   install what is missing, build the UI, serve UI + API on http://127.0.0.1:${HX_PORT:-9350}
#   dana    install the Dana runtime (own venv); without it the same rules run in the Python mirror
#   test    run the backend tests
# Env: HX_PORT (default 9350) · HX_HOST (127.0.0.1, or 0.0.0.0 to expose: no login!) · HX_VENV · HX_DANA_VENV
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${HX_PORT:-9350}"
HOST="${HX_HOST:-127.0.0.1}"
VENV="${HX_VENV:-$HOME/.cache/humanxai-venv}"
DANA_VENV="${HX_DANA_VENV:-$HOME/.cache/humanxai-dana}"
LOG="$ROOT/logs/server.log"
mkdir -p "$ROOT/logs"

pid_on() { ss -ltnpH "sport = :$1" 2>/dev/null | grep -oE 'pid=[0-9]+' | head -1 | cut -d= -f2 || true; }
uvx_bin() { command -v uv || echo "$HOME/.local/bin/uv"; }

install() {
  if [ ! -x "$VENV/bin/python" ]; then
    if [ -x "$(uvx_bin)" ]; then "$(uvx_bin)" venv -q -p 3.12 "$VENV"; else python3 -m venv "$VENV"; fi
  fi
  if ! "$VENV/bin/python" -c "import fastapi, uvicorn" 2>/dev/null; then
    if [ -x "$(uvx_bin)" ]; then VIRTUAL_ENV="$VENV" "$(uvx_bin)" pip install -q -r "$ROOT/backend/requirements.txt"
    else "$VENV/bin/pip" install -q -r "$ROOT/backend/requirements.txt"; fi
  fi
  [ -d "$ROOT/frontend/node_modules" ] || (cd "$ROOT/frontend" && npm install --no-audit --no-fund)
}

build_ui() {
  local newest_src dist="$ROOT/frontend/dist/index.html"
  newest_src=$(find "$ROOT/frontend/src" "$ROOT/frontend/index.html" -newer "$dist" 2>/dev/null | head -1 || true)
  if [ ! -f "$dist" ] || [ -n "$newest_src" ]; then (cd "$ROOT/frontend" && npm run build --silent); fi
}

stop() {
  local pid; pid="$(pid_on "$PORT")"
  if [ -z "$pid" ]; then echo "HumanXai: nothing running on port $PORT"; return 0; fi
  if [ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" != "$ROOT/backend" ]; then
    echo "Port $PORT is used by another program (pid $pid): not stopping it. Use HX_PORT=… ./start.sh"; exit 1
  fi
  kill "$pid"; for _ in $(seq 1 20); do [ -z "$(pid_on "$PORT")" ] && break; sleep 0.25; done
  echo "HumanXai stopped (pid $pid)"
}

start() {
  install; build_ui; stop
  cd "$ROOT/backend"
  setsid nohup "$VENV/bin/python" -m uvicorn app.main:app --host "$HOST" --port "$PORT" < /dev/null > "$LOG" 2>&1 &
  for _ in $(seq 1 60); do
    curl -fsS -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break; sleep 0.5
  done
  if ! curl -fsS -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then echo "Did not start: see $LOG"; tail -20 "$LOG"; exit 1; fi
  local engine; engine=$(curl -fsS -m 60 "http://127.0.0.1:$PORT/api/status" | grep -oE '"engine":"[a-z-]+"' | cut -d'"' -f4 || true)
  echo "HumanXai is running (diagnosis engine: ${engine:-unknown})"
  echo "  Knowledge Studio http://127.0.0.1:$PORT/#studio   (home)"
  echo "  Train & validate http://127.0.0.1:$PORT/#training
  Simulation       http://127.0.0.1:$PORT/#simulation"
  echo "  Evaluation       http://127.0.0.1:$PORT/#evaluation"
  echo "  API              http://127.0.0.1:$PORT/docs"
  echo "  Log $LOG   ·  stop: ./start.sh stop"
  [ "$engine" = "dana" ] || echo "  Tip: ./start.sh dana installs the Dana runtime (a few minutes), then ./start.sh restart"
}

dana() {
  local uvb; uvb="$(uvx_bin)"
  [ -x "$uvb" ] || { echo "Needs uv (https://docs.astral.sh/uv/): pip resolution of Dana's dependencies is very slow"; exit 1; }
  [ -x "$DANA_VENV/bin/python" ] || "$uvb" venv -q -p 3.12 "$DANA_VENV"
  VIRTUAL_ENV="$DANA_VENV" "$uvb" pip install -q "dana==0.6.0.3.post3" pypdf  # pypdf: imported by Dana but not declared
  "$DANA_VENV/bin/python" -c "import dana; print('Dana', dana.__version__, 'ready')"
}

STUDIO_PORT="${HX_STUDIO_PORT:-9360}"
studio() {  # Aitomatic's own Dana Agent Studio, next to HumanXai (author/run Dana agents in the browser)
  [ -x "$DANA_VENV/bin/dana" ] || dana
  local pid; pid="$(pid_on "$STUDIO_PORT")"
  [ -n "$pid" ] && { echo "Dana Studio already running: http://127.0.0.1:$STUDIO_PORT"; return 0; }
  cd "$ROOT/backend/dana"
  setsid nohup "$DANA_VENV/bin/dana" studio --host 127.0.0.1 --port "$STUDIO_PORT" < /dev/null > "$ROOT/logs/dana-studio.log" 2>&1 &
  for _ in $(seq 1 90); do curl -s -m 2 -o /dev/null "http://127.0.0.1:$STUDIO_PORT/" && break; sleep 1; done
  if curl -s -m 3 -o /dev/null "http://127.0.0.1:$STUDIO_PORT/"; then
    echo "Dana Studio: http://127.0.0.1:$STUDIO_PORT   (log logs/dana-studio.log · stop: ./start.sh studio-stop)"
    echo "  HumanXai's Dana program to open there: backend/dana/digital_engineer.na"
  else echo "Dana Studio did not answer: see logs/dana-studio.log"; tail -15 "$ROOT/logs/dana-studio.log"; exit 1; fi
}
studio_stop() {
  local pid; pid="$(pid_on "$STUDIO_PORT")"
  [ -z "$pid" ] && { echo "Dana Studio not running"; return 0; }
  [ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" = "$ROOT/backend/dana" ] || { echo "Port $STUDIO_PORT is another program: not stopping"; exit 1; }
  kill "$pid"; echo "Dana Studio stopped (pid $pid)"
}

case "${1:-start}" in
  studio) studio ;;
  studio-stop) studio_stop ;;
  start) start ;;
  restart) start ;;
  stop) stop ;;
  status) p="$(pid_on "$PORT")"; [ -n "$p" ] && echo "running on $PORT (pid $p)" || echo "not running" ;;
  test) install; cd "$ROOT/backend" && "$VENV/bin/python" -m pytest -q ;;
  dana) dana ;;
  *) echo "usage: ./start.sh [start|stop|restart|status|test|dana]"; exit 1 ;;
esac
