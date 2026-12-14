#!/bin/sh
# Запуск ccweb.
# Ключ можно не задавать здесь — вставить его в приложении: шестерёнка → Ключ.

cd "$(dirname "$0")" || exit 1

export CCWEB_PORT="${CCWEB_PORT:-8777}"
export CCWEB_WORKDIR="${CCWEB_WORKDIR:-$PWD}"

# export CCWEB_API_BASE="https://openrouter.ai/api/v1"
# export CCWEB_API_KEY="sk-..."
# export CCWEB_MODEL="deepseek/deepseek-chat"

echo "ccweb → http://127.0.0.1:$CCWEB_PORT"
exec python3 server.py
