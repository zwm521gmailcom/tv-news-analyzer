#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$ROOT_DIR/logs"
NEWS_LOG="$LOG_DIR/news.log"
WEB_LOG="$LOG_DIR/web.log"
NEWS_PID="$LOG_DIR/news.pid"
WEB_PID="$LOG_DIR/web.pid"
PYTHON_BIN="${PYTHON_BIN:-}"
STOP_TIMEOUT="${STOP_TIMEOUT:-20}"
LAUNCHD_DOMAIN="gui/$(id -u)"
LAUNCHD_TEMPLATE_DIR="$ROOT_DIR/scripts/launchd"
LAUNCHD_DIR="${HOME}/Library/LaunchAgents"
NEWS_LABEL="com.tvnews.analyzer.news"
WEB_LABEL="com.tvnews.analyzer.web"
NEWS_PLIST="$LAUNCHD_DIR/$NEWS_LABEL.plist"
WEB_PLIST="$LAUNCHD_DIR/$WEB_LABEL.plist"
NEWS_SCREEN_SESSION="tvnews-analyzer-news"
WEB_SCREEN_SESSION="tvnews-analyzer-web"

mkdir -p "$LOG_DIR"

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

resolve_python_bin() {
  python_supported() {
    [[ -x "$1" ]] && "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
  }

  if [[ -n "$PYTHON_BIN" ]]; then
    if [[ "$PYTHON_BIN" != */* ]]; then
      PYTHON_BIN="$(command -v "$PYTHON_BIN" || true)"
    fi
    if [[ -n "$PYTHON_BIN" ]] && python_supported "$PYTHON_BIN"; then
      return 0
    fi
    log "Configured Python is missing or older than 3.10: ${PYTHON_BIN:-unset}"
    PYTHON_BIN=""
  fi

  local candidate
  local candidates=(
    "$ROOT_DIR/venv/bin/python3"
    "/opt/homebrew/bin/python3"
    "/usr/local/bin/python3"
    "$(command -v python3 || true)"
  )
  for candidate in "${candidates[@]}"; do
    if python_supported "$candidate"; then
      PYTHON_BIN="$candidate"
      return 0
    fi
  done

  log "Cannot find Python 3.10+ executable"
  return 1
}

read_pid() {
  local pid_file="$1"
  if [[ -f "$pid_file" ]]; then
    tr -d '[:space:]' < "$pid_file"
  fi
}

is_running() {
  local pid="${1:-}"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

process_command() {
  local pid="${1:-}"
  ps -p "$pid" -o command= 2>/dev/null | sed -e 's/^[[:space:]]*//'
}

pid_matches_script() {
  local pid="${1:-}"
  local script="${2:-}"
  [[ -n "$pid" && -n "$script" ]] || return 1
  is_running "$pid" || return 1
  [[ "$(process_command "$pid")" == *"$script"* ]]
}

is_current_process_ancestor() {
  local candidate="${1:-}"
  local probe="$$"
  while [[ "$probe" =~ ^[0-9]+$ && "$probe" -gt 1 ]]; do
    [[ "$probe" == "$candidate" ]] && return 0
    probe="$(ps -p "$probe" -o ppid= 2>/dev/null | tr -d '[:space:]')"
  done
  return 1
}

# Find workers by their exact project script path instead of trusting a screen
# session or a stale/reused pid file.  A screen/login wrapper is intentionally
# included: it also has to be stopped when it outlives the process manager.
project_process_pids() {
  local script="$1"
  local pid state command
  while read -r pid state command; do
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    [[ "$pid" == "$$" ]] && continue
    [[ "$state" == Z* ]] && continue
    [[ "$command" == *"$script"* ]] || continue
    is_current_process_ancestor "$pid" && continue
    printf '%s\n' "$pid"
  done < <(ps -axo pid=,state=,command= 2>/dev/null || true)
}

format_pids() {
  printf '%s' "${1:-}" | tr '\n' ' ' | sed -e 's/[[:space:]]*$//'
}

stop_project_processes() {
  local name="$1"
  local script="$2"
  local pids
  pids="$(project_process_pids "$script" || true)"
  if [[ -z "$pids" ]]; then
    return 0
  fi

  log "Stopping unmanaged $name process(es) (pid(s) $(format_pids "$pids"))..."
  while read -r pid; do
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    kill "$pid" 2>/dev/null || true
  done <<< "$pids"

  local waited=0
  while [[ "$waited" -lt "$STOP_TIMEOUT" ]]; do
    pids="$(project_process_pids "$script" || true)"
    [[ -z "$pids" ]] && return 0
    sleep 1
    waited=$((waited + 1))
  done

  pids="$(project_process_pids "$script" || true)"
  while read -r pid; do
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    kill -9 "$pid" 2>/dev/null || true
  done <<< "$pids"
  log "$name process(es) force-stopped after ${STOP_TIMEOUT}s"
}

service_pid() {
  local pid_file="$1"
  local script="${2:-}"
  local pid
  pid="$(read_pid "$pid_file" || true)"

  if is_running "$pid" && { [[ -z "$script" ]] || pid_matches_script "$pid" "$script"; }; then
    printf '%s\n' "$pid"
    return 0
  fi

  if [[ -n "${pid:-}" ]]; then
    rm -f "$pid_file"
  fi
}

start_service() {
  local name="$1"
  local pid_file="$2"
  local log_file="$3"
  local script="$ROOT_DIR/run.py"
  [[ "$name" == "Web" ]] && script="$ROOT_DIR/web/server.py"
  shift 3

  local existing_pid
  existing_pid="$(service_pid "$pid_file" "$script")"
  if [[ -n "$existing_pid" ]]; then
    log "$name already running (pid $existing_pid)"
    return 0
  fi

  if [[ -n "$(project_process_pids "$script" || true)" ]]; then
    log "$name found an unmanaged worker; reconciling it before start"
    stop_project_processes "$name" "$script"
  fi

  log "Starting $name..."
  (
    cd "$ROOT_DIR"
    nohup "$@" >> "$log_file" 2>&1 &
    printf '%s\n' "$!" > "$pid_file"
  )

  sleep 1
  local pid
  pid="$(read_pid "$pid_file")"

  if is_running "$pid"; then
    log "$name started (pid $pid)"
    return 0
  fi

  rm -f "$pid_file"
  log "$name failed to start. Check $log_file"
  tail -n 20 "$log_file" 2>/dev/null || true
  return 1
}

stop_service() {
  local name="$1"
  local pid_file="$2"
  local script="${3:-}"

  local pid
  pid="$(service_pid "$pid_file" "$script")"
  if [[ -z "$pid" ]]; then
    rm -f "$pid_file"
    log "$name not running"
    return 0
  fi

  log "Stopping $name..."
  kill "$pid" 2>/dev/null || true
  local waited=0
  while [[ "$waited" -lt "$STOP_TIMEOUT" ]]; do
    if ! is_running "$pid"; then
      rm -f "$pid_file"
      log "$name stopped"
      return 0
    fi

    sleep 1
    waited=$((waited + 1))
  done

  kill -9 "$pid" 2>/dev/null || true
  rm -f "$pid_file"
  log "$name stopped forcefully after ${STOP_TIMEOUT}s"
}

status_service() {
  local name="$1"
  local pid_file="$2"
  local script="${3:-}"

  local pid
  pid="$(service_pid "$pid_file" "$script")"
  if [[ -n "$pid" ]]; then
    log "$name running (pid $pid)"
  elif [[ -n "$script" && -n "$(project_process_pids "$script" || true)" ]]; then
    log "$name running outside manager (pid(s) $(format_pids "$(project_process_pids "$script" || true)"))"
  else
    log "$name stopped"
  fi
}

launchd_available() {
  [[ "$(uname -s)" == "Darwin" ]] && command -v launchctl >/dev/null 2>&1
}

screen_available() {
  command -v screen >/dev/null 2>&1
}

launchd_installed() {
  launchd_available && [[ -f "$NEWS_PLIST" || -f "$WEB_PLIST" ]]
}

launchd_job_loaded() {
  local label="$1"
  launchctl print "$LAUNCHD_DOMAIN/$label" >/dev/null 2>&1
}

launchd_job_pid() {
  local label="$1"
  launchctl print "$LAUNCHD_DOMAIN/$label" 2>/dev/null \
    | awk '/pid =/ { print $3; exit }'
}

render_launchd_plist() {
  local template="$1"
  local destination="$2"
  local python_path="$PYTHON_BIN"

  if [[ "$python_path" != */* ]]; then
    python_path="$(command -v "$python_path" || true)"
  fi
  if [[ -z "$python_path" ]]; then
    log "Cannot resolve Python executable: $PYTHON_BIN"
    return 1
  fi

  sed \
    -e "s|__ROOT_DIR__|$ROOT_DIR|g" \
    -e "s|__PYTHON_BIN__|$python_path|g" \
    "$template" > "$destination"
}

load_launchd_service() {
  local name="$1"
  local label="$2"
  local template="$3"
  local plist="$4"

  mkdir -p "$LAUNCHD_DIR"
  render_launchd_plist "$template" "$plist"
  launchctl bootout "$LAUNCHD_DOMAIN/$label" >/dev/null 2>&1 || true
  launchctl bootstrap "$LAUNCHD_DOMAIN" "$plist"
  log "$name installed under launchd (label $label)"
}

install_launchd() {
  if ! launchd_available; then
    log "launchd is unavailable; using local process mode"
    return 1
  fi

  load_launchd_service "News" "$NEWS_LABEL" \
    "$LAUNCHD_TEMPLATE_DIR/$NEWS_LABEL.plist" "$NEWS_PLIST"
  load_launchd_service "Web" "$WEB_LABEL" \
    "$LAUNCHD_TEMPLATE_DIR/$WEB_LABEL.plist" "$WEB_PLIST"
}

stop_launchd_service() {
  local name="$1"
  local label="$2"
  if launchd_job_loaded "$label"; then
    launchctl bootout "$LAUNCHD_DOMAIN/$label"
    log "$name stopped (launchd job unloaded)"
  else
    log "$name not running"
  fi
}

status_launchd_service() {
  local name="$1"
  local label="$2"
  local script="$3"
  if launchd_job_loaded "$label"; then
    local pid
    pid="$(launchd_job_pid "$label")"
    if [[ -n "$pid" ]] && pid_matches_script "$pid" "$script"; then
      log "$name running under launchd (pid $pid)"
    elif [[ -n "$(project_process_pids "$script" || true)" ]]; then
      log "$name running outside manager (pid(s) $(format_pids "$(project_process_pids "$script" || true)"))"
    else
      log "$name launchd job loaded but process is not running"
    fi
  else
    log "$name stopped"
  fi
}

screen_session_exists() {
  local session="$1"
  local sessions
  screen_available || return 1
  sessions="$(screen -ls 2>/dev/null || true)"
  [[ "$sessions" == *".${session}"* ]]
}

start_screen_service() {
  local name="$1"
  local session="$2"
  local log_file="$3"
  local script="$4"

  local existing_pids
  existing_pids="$(project_process_pids "$script" || true)"
  if screen_session_exists "$session"; then
    if [[ -n "$existing_pids" ]]; then
      log "$name already running in screen (session $session)"
      return 0
    fi
    log "$name has a stale screen session; closing it before start"
    screen -S "$session" -X quit >/dev/null 2>&1 || true
  elif [[ -n "$existing_pids" ]]; then
    log "$name found an unmanaged worker; reconciling it before start"
    stop_project_processes "$name" "$script"
  fi

  screen -dmS "$session" /bin/bash -lc \
    "cd \"$ROOT_DIR\" && exec \"$PYTHON_BIN\" -u \"$script\" >> \"$log_file\" 2>&1"
  sleep 1
  if screen_session_exists "$session" && [[ -n "$(project_process_pids "$script" || true)" ]]; then
    log "$name started in screen (session $session)"
    return 0
  fi

  log "$name failed to start in screen. Check $log_file"
  tail -n 20 "$log_file" 2>/dev/null || true
  return 1
}

stop_screen_service() {
  local name="$1"
  local session="$2"
  if screen_session_exists "$session"; then
    screen -S "$session" -X quit >/dev/null 2>&1 || true
    log "$name stopped (screen session closed)"
  fi
}

status_screen_service() {
  local name="$1"
  local session="$2"
  local script="$3"
  local pids
  pids="$(project_process_pids "$script" || true)"
  if screen_session_exists "$session" && [[ -n "$pids" ]]; then
    log "$name running in screen (session $session)"
  elif [[ -n "$pids" ]]; then
    log "$name running outside manager (pid(s) $(format_pids "$pids"))"
  elif screen_session_exists "$session"; then
    log "$name has a screen session but its worker is not running"
  else
    log "$name stopped"
  fi
}

launchd_services_active() {
  local attempts=0
  while [[ "$attempts" -lt 5 ]]; do
    if [[ -n "$(launchd_job_pid "$NEWS_LABEL")" ]] && \
       [[ -n "$(launchd_job_pid "$WEB_LABEL")" ]]; then
      return 0
    fi
    sleep 1
    attempts=$((attempts + 1))
  done
  return 1
}

start_screen_all() {
  local failed=0
  start_screen_service "News" "$NEWS_SCREEN_SESSION" "$NEWS_LOG" "$ROOT_DIR/run.py" || failed=1
  start_screen_service "Web" "$WEB_SCREEN_SESSION" "$WEB_LOG" "$ROOT_DIR/web/server.py" || failed=1
  return "$failed"
}

start_persistent() {
  resolve_python_bin || return 1

  # Do not switch managers while a healthy screen/process worker already owns
  # the project. Loading launchd in that state briefly starts a second web
  # server, which can race for port 5888 and make a healthy site look broken.
  if screen_available && {
    screen_session_exists "$NEWS_SCREEN_SESSION" ||
    screen_session_exists "$WEB_SCREEN_SESSION" ||
    [[ -n "$(project_process_pids "$ROOT_DIR/run.py" || true)" ]] ||
    [[ -n "$(project_process_pids "$ROOT_DIR/web/server.py" || true)" ]]
  }; then
    log "Using existing persistent manager (screen/process); reconciling workers"
    start_screen_all
    return $?
  fi

  if launchd_available; then
    install_launchd
    if launchd_services_active; then
      log "News and Web are active under launchd"
      return 0
    fi

    log "launchd jobs loaded but could not start; falling back to screen"
    stop_launchd_service "Web" "$WEB_LABEL"
    stop_launchd_service "News" "$NEWS_LABEL"
  fi

  if screen_available; then
    start_screen_all
    return $?
  fi

  log "No persistent process manager available; using local process mode"
  local failed=0
  start_service "News" "$NEWS_PID" "$NEWS_LOG" "$PYTHON_BIN" -u run.py || failed=1
  start_service "Web" "$WEB_PID" "$WEB_LOG" "$PYTHON_BIN" -u web/server.py || failed=1
  return "$failed"
}

start_all() {
  start_persistent
}

stop_all() {
  if launchd_available; then
    stop_launchd_service "Web" "$WEB_LABEL"
    stop_launchd_service "News" "$NEWS_LABEL"
  fi
  stop_screen_service "Web" "$WEB_SCREEN_SESSION"
  stop_screen_service "News" "$NEWS_SCREEN_SESSION"
  stop_service "Web" "$WEB_PID" "$ROOT_DIR/web/server.py"
  stop_service "News" "$NEWS_PID" "$ROOT_DIR/run.py"
  stop_project_processes "Web" "$ROOT_DIR/web/server.py"
  stop_project_processes "News" "$ROOT_DIR/run.py"
}

status_all() {
  if launchd_job_loaded "$NEWS_LABEL"; then
    status_launchd_service "News" "$NEWS_LABEL" "$ROOT_DIR/run.py"
  elif screen_session_exists "$NEWS_SCREEN_SESSION"; then
    status_screen_service "News" "$NEWS_SCREEN_SESSION" "$ROOT_DIR/run.py"
  else
    status_service "News" "$NEWS_PID" "$ROOT_DIR/run.py"
  fi
  if launchd_job_loaded "$WEB_LABEL"; then
    status_launchd_service "Web" "$WEB_LABEL" "$ROOT_DIR/web/server.py"
  elif screen_session_exists "$WEB_SCREEN_SESSION"; then
    status_screen_service "Web" "$WEB_SCREEN_SESSION" "$ROOT_DIR/web/server.py"
  else
    status_service "Web" "$WEB_PID" "$ROOT_DIR/web/server.py"
  fi
}

usage() {
  cat <<EOF
Usage: $(basename "$0") [start|stop|status|restart]

Commands:
  start    Start news downloader and web server
  stop     Stop news downloader and web server
  status   Show current service status
  restart  Stop and then start both services
  install  Install persistent macOS launchd services and start them

If no command is given, start is used.
EOF
}

main() {
  local cmd="${1:-start}"

  case "$cmd" in
    start)
      start_all
      ;;
    install)
      start_persistent
      ;;
    stop)
      stop_all
      ;;
    status)
      status_all
      ;;
    restart)
      stop_all
      start_all
      ;;
    -h|--help|help)
      usage
      ;;
    *)
      usage >&2
      return 1
      ;;
  esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
