#!/bin/bash
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
PORT="${WXV_PORT:-18762}"
if "$ROOT/start-server.sh"; then
  open "http://127.0.0.1:${PORT}/"
fi
