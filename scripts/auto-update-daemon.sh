#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PIDFILE="$ROOT/.auto-update/daemon.pid"
LOGFILE="$ROOT/.auto-update/logs/daemon.log"
mkdir -p "$ROOT/.auto-update/logs"

if [ "${1:-start}" = "stop" ]; then
  if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    kill "$(cat "$PIDFILE")" || true
    rm -f "$PIDFILE"
    echo "stopped"
  else
    echo "not running"
  fi
  exit 0
fi

if [ "${1:-start}" = "status" ]; then
  if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    echo "running pid=$(cat "$PIDFILE")"
  else
    echo "not running"
  fi
  exit 0
fi

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "already running pid=$(cat "$PIDFILE")"
  exit 0
fi

nohup python3 "$ROOT/scripts/auto-update.py" watch >>"$LOGFILE" 2>&1 &
echo $! > "$PIDFILE"
echo "started pid=$!"
