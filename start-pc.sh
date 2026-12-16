#!/usr/bin/env bash
cd "$(dirname "$0")"
echo "Запуск ccweb..."
( sleep 1; python3 -m webbrowser http://127.0.0.1:8777 >/dev/null 2>&1 || true ) &
python3 server.py
