#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
export CCWEB_WORKDIR="${CCWEB_WORKDIR:-$(pwd)}"
exec node server.js
