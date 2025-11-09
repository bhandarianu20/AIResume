#!/usr/bin/env bash

# Myntra Multi‑Agent — macOS deploy helper
# Mirrors myntra/deploy/windows.bat behavior:
# - Ensures venv and installs requirements
# - Prewarms Silero VAD
# - Stops any existing services (by PID then by port)
# - Starts: LiveKit server, WebSocket bridge, MCP routing server,
#           Myntra agent, Web token server, Admin API, and static web server
# - Writes PID files under ./logs/*.pid and logs stdout/stderr
#
# Usage:
#   ./myntra/deploy/macos.sh up       # start all services, wait, then on Enter stop
#   ./myntra/deploy/macos.sh down     # stop all services
#   ./myntra/deploy/macos.sh status   # show ports and brief status

set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "$0")"/../.. && pwd)"
cd "$ROOT_DIR"

LOG_DIR="$ROOT_DIR/logs"
VENV_DIR="$ROOT_DIR/.venv"
PY="$VENV_DIR/bin/python"
PIP="$VENV_DIR/bin/pip"
PYTHONIOENCODING=UTF-8
export PYTHONIOENCODING

# Ensure common brew paths are in PATH for non-login shells
if [ -d "/opt/homebrew/bin" ] && ! printf "%s" "$PATH" | grep -q "/opt/homebrew/bin"; then
  export PATH="/opt/homebrew/bin:$PATH"
fi
if [ -d "/usr/local/bin" ] && ! printf "%s" "$PATH" | grep -q "/usr/local/bin"; then
  export PATH="/usr/local/bin:$PATH"
fi

PORT_LIVEKIT=7880
PORT_BRIDGE=8765
PORT_MCP=8791
PORT_ADMIN=8799
PORT_WEB=8080
PORT_TOKEN=8787

LIVEKIT_BIN="$ROOT_DIR/livekit_server/livekit-server"
LIVEKIT_CFG="$ROOT_DIR/config/livekit.yaml"

mkdir -p "$LOG_DIR"

say() { printf "%s\n" "$*"; }
ok() { printf "[OK] %s\n" "$*"; }
warn() { printf "[WARN] %s\n" "$*" >&2; }
err() { printf "[ERROR] %s\n" "$*" >&2; }

has() { command -v "$1" >/dev/null 2>&1; }

# Wait for a TCP port to be listening (timeout seconds)
wait_for_port() {
  local port="$1"; local timeout="${2:-10}"; local i=0
  while [ $i -lt $timeout ]; do
    if lsof -nP -iTCP -sTCP:LISTEN | grep -q ":$port"; then
      return 0
    fi
    sleep 1; i=$((i+1))
  done
  return 1
}

# ---- venv/deps ----
ensure_venv() {
  if [ ! -x "$PY" ]; then
    say "[.venv] Creating virtual environment at $VENV_DIR ..."
    python3.11 -m venv "$VENV_DIR"
  fi
}

install_deps() {
  say "Ensuring dependencies (requirements.lock) ..."
  if has uv; then
    # Use uv pip if available for speed
    uv pip install -r requirements.lock --python "$PY"
  else
    "$PY" -m pip install --upgrade pip
    "$PY" -m pip install -r requirements.lock
  fi
}

prewarm_assets() {
  say "[PREWARM] Caching Silero VAD assets ..."
  if ! "$PY" - <<'PY'
from livekit.plugins import silero
silero.VAD.load()
print('Silero VAD cached')
PY
  then
    warn "Prewarm failed (will download on first run)"
  else
    ok "Silero VAD cached"
  fi
}

# ---- process helpers ----
kill_pidfile() {
  # $1: pidfile
  local pf="$1"
  [ -f "$pf" ] || return 0
  local pid
  pid="$(cat "$pf" 2>/dev/null || true)"
  if [ -n "${pid:-}" ]; then
    if kill -0 "$pid" 2>/dev/null; then
      say "  - Stopping PID $pid from $(basename "$pf") ..."
      kill "$pid" 2>/dev/null || true
      sleep 0.5
      if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null || true
      fi
    fi
  fi
  rm -f "$pf" 2>/dev/null || true
}

kill_port() {
  # $1: port number
  local port="$1"
  if has lsof; then
    local pids
    pids="$(lsof -ti tcp:"$port" 2>/dev/null || true)"
    if [ -n "$pids" ]; then
      say "  - Killing processes on port $port ..."
      # shellcheck disable=SC2086
      kill -9 $pids 2>/dev/null || true
    fi
  elif has fuser; then
    fuser -k "$port"/tcp 2>/dev/null || true
  else
    warn "Neither lsof nor fuser found; cannot free port $port automatically"
  fi
}

start_bg() {
  # $1: command (string), $2: pidfile, $3: stdout, $4: stderr (optional)
  local cmd="$1" pf="$2" out="$3" errpath="$4"
  say "Starting: $cmd"
  if [ -z "$errpath" ]; then errpath="$out"; fi
  # shellcheck disable=SC2086
  nohup bash -lc "$cmd" >>"$out" 2>>"$errpath" &
  local pid=$!
  echo "$pid" >"$pf"
  sleep 0.8
  ok "Started (pid=$pid)"
}

# ---- stop / start groups ----
stop_all() {
  say "Stopping all services ..."
  kill_pidfile "$LOG_DIR/livekit.pid"
  kill_pidfile "$LOG_DIR/bridge.pid"
  kill_pidfile "$LOG_DIR/mcp_routing.pid"
  kill_pidfile "$LOG_DIR/myntra_agent.pid"
  kill_pidfile "$LOG_DIR/webserver.pid"
  kill_pidfile "$LOG_DIR/token_server.pid"
  kill_pidfile "$LOG_DIR/admin_api.pid"

  say "[FALLBACK] Kill by ports if anything is left ..."
  kill_port "$PORT_LIVEKIT"
  kill_port "$PORT_BRIDGE"
  kill_port "$PORT_MCP"
  kill_port "$PORT_ADMIN"
  kill_port "$PORT_WEB"
  kill_port "$PORT_TOKEN"
}

# Ensure LiveKit server is available (install via Homebrew if missing)
ensure_livekit() {
  # If already running, nothing to do
  if lsof -nP -iTCP -sTCP:LISTEN | grep -q ":$PORT_LIVEKIT"; then
    return 0
  fi
  # If already installed, OK
  if has livekit-server; then
    return 0
  fi
  # Optional auto-install (enabled by default)
  if [ "${AUTO_INSTALL_LIVEKIT:-1}" != "1" ]; then
    warn "AUTO_INSTALL_LIVEKIT disabled; skipping installation"
    return 1
  fi
  # Install with Homebrew when available
  if has brew; then
    say "LiveKit not found; installing via Homebrew..."
    if [ "${NO_BREW_UPDATE:-}" != "1" ]; then
      brew update || warn "brew update failed; continuing"
    fi
    if brew list --formula livekit >/dev/null 2>&1; then
      ok "livekit already installed"
    else
      brew install livekit || {
        err "Failed to install livekit via Homebrew"
        return 1
      }
    fi
    return 0
  fi
  warn "Homebrew not found, cannot auto-install LiveKit. Install Homebrew (https://brew.sh) or add a macOS livekit-server to livekit_server/."
  return 1
}

start_livekit() {
  # If 7880 is already in use, assume LiveKit is running and skip starting it
  if lsof -nP -iTCP -sTCP:LISTEN | grep -q ":$PORT_LIVEKIT"; then
    ok "LiveKit already running on port $PORT_LIVEKIT — using existing instance"
    return
  fi
  # Ensure we have a server available; try to install via brew if missing
  ensure_livekit || return 0
  # Prefer a native macOS installation (brew or manual PATH)
  if has livekit-server; then
    local lk_cmd
    if [ "${USE_LIVEKIT_DEV:-0}" = "1" ]; then
      lk_cmd="livekit-server --dev"
    else
      lk_cmd="livekit-server --config '$LIVEKIT_CFG'"
    fi
    start_bg "$lk_cmd" \
             "$LOG_DIR/livekit.pid" "$LOG_DIR/livekit.log" "$LOG_DIR/livekit.err"
    wait_for_port "$PORT_LIVEKIT" 10 || warn "LiveKit did not open :$PORT_LIVEKIT within 10s; continuing"
    return
  fi
  # Fallback: try repo binary only if it's a Mach-O (macOS) executable
  if [ -f "$LIVEKIT_BIN" ]; then
    local ftype
    ftype="$(file -b "$LIVEKIT_BIN" 2>/dev/null || true)"
    if printf "%s" "$ftype" | grep -qi "Mach-O"; then
      chmod +x "$LIVEKIT_BIN" 2>/dev/null || true
      start_bg "'$LIVEKIT_BIN' --config '$LIVEKIT_CFG'" \
               "$LOG_DIR/livekit.pid" "$LOG_DIR/livekit.log" "$LOG_DIR/livekit.err"
      return
    else
      warn "Embedded LiveKit binary is not macOS (found: $ftype). Skipping."
    fi
  fi
  warn "LiveKit server not found. Install with: 'brew install livekit' or download from releases, then rerun."
}

start_bridge() {
  start_bg "'$PY' connections/websocket/server.py" \
           "$LOG_DIR/bridge.pid" "$LOG_DIR/websocket_bridge.log" "$LOG_DIR/websocket_bridge.err"
}

start_mcp_routing() {
  # Server reads .env and myntra/config/mcp.yaml
  export MCP_ENABLED=true
  start_bg "'$PY' myntra/src/agents/routing/mcp/server.py" \
           "$LOG_DIR/mcp_routing.pid" "$LOG_DIR/mcp_routing.log" "$LOG_DIR/mcp_routing.err"
}

start_agent() {
  start_bg "'$PY' myntra/src/myntra_multi_agent_fixed.py dev" \
           "$LOG_DIR/myntra_agent.pid" "$LOG_DIR/myntra_multi_agent.log" "$LOG_DIR/myntra_multi_agent.err"
}

start_token_server() {
  start_bg "'$PY' connections/webrtc/token_server.py" \
           "$LOG_DIR/token_server.pid" "$LOG_DIR/token_server.log" "$LOG_DIR/token_server.err"
}

start_admin_api() {
  start_bg "'$PY' -m myntra.src.admin.server" \
           "$LOG_DIR/admin_api.pid" "$LOG_DIR/admin_api.log" "$LOG_DIR/admin_api.err"
}

start_web_server() {
  # Optionally vendor LiveKit browser UMD for offline use
  local vendor_js="$ROOT_DIR/myntra/client/vendor/livekit-client.umd.min.js"
  if [ ! -f "$vendor_js" ]; then
    say "Vendoring LiveKit browser SDK (optional) ..."
    mkdir -p "$(dirname "$vendor_js")"
    if has curl; then
      curl -fsSL -o "$vendor_js" \
        https://cdn.jsdelivr.net/npm/livekit-client@2/dist/livekit-client.umd.min.js \
        || warn "Could not download livekit-client SDK (will use CDN at runtime)."
    elif has wget; then
      wget -O "$vendor_js" \
        https://cdn.jsdelivr.net/npm/livekit-client@2/dist/livekit-client.umd.min.js \
        || warn "Could not download livekit-client SDK (will use CDN at runtime)."
    else
      warn "Neither curl nor wget found; skipping vendoring"
    fi
  fi

  # Serve the client folder on port 8080
  local cmd="cd '$ROOT_DIR/myntra/client' && '$PY' -m http.server $PORT_WEB"
  start_bg "$cmd" "$LOG_DIR/webserver.pid" "$LOG_DIR/webserver.log" "$LOG_DIR/webserver.err"
}

status() {
  say "SERVICE STATUS:"
  printf "  LiveKit:        http://localhost:%s\n" "$PORT_LIVEKIT"
  printf "  Bridge (WS):    ws://localhost:%s\n" "$PORT_BRIDGE"
  printf "  MCP (routing):  http://localhost:%s\n" "$PORT_MCP"
  printf "  Myntra Agent:   (background, see logs)\n"
  printf "  Web Client:     http://localhost:%s\n" "$PORT_WEB"
  printf "  Token Server:   http://127.0.0.1:%s/token\n" "$PORT_TOKEN"
  printf "  Admin API:      http://127.0.0.1:%s\n" "$PORT_ADMIN"

  if has lsof; then
    say "\nLISTEN PORTS (expected):"
    lsof -nP -iTCP -sTCP:LISTEN | grep -E ":($PORT_LIVEKIT|$PORT_BRIDGE|$PORT_MCP|$PORT_ADMIN|$PORT_WEB|$PORT_TOKEN)" || true
  fi
}

bring_up() {
  ensure_venv
  install_deps
  prewarm_assets

  say "[1/4] Stopping existing services (if any) ..."
  stop_all
  sleep 1

  say "[2/4] Starting LiveKit server ..."
  start_livekit
  sleep 1

  say "[3/4] Starting core services ..."
  start_bridge
  start_mcp_routing
  start_agent
  start_token_server
  start_admin_api
  start_web_server

  say "\n========================================"
  say "   MYNTRA AGENT - RUNNING (macOS)"
  say "========================================"
  status
  say "\nOpen UI:"
  say "  WebSocket UI:  http://localhost:$PORT_WEB/"
  say "  WebRTC UI:     http://localhost:$PORT_WEB/index_webrtc.html"
  say "  Admin UI:      http://localhost:$PORT_WEB/admin/"
  say "\nPress Enter to stop all services (Ctrl+C also works) ..."
  # shellcheck disable=SC2162
  read _
  down
}

down() {
  stop_all
  say "[DONE] All services stopped."
}

case "${1:-up}" in
  up)
    bring_up ;;
  down|stop)
    down ;;
  status)
    status ;;
  *)
    say "Usage: $0 {up|down|status}"
    exit 2 ;;
esac
