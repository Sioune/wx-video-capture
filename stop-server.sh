#!/bin/bash
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$ROOT/runtime/server.pid"
if [ ! -f "$PIDFILE" ]; then
  echo "取片器服务没有 PID 记录。"
  exit 0
fi
PID="$(cat "$PIDFILE")"
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
  kill -TERM "$PID" 2>/dev/null
  echo "已请求停止取片器服务（PID $PID）。"
else
  echo "记录的服务进程已不在运行。"
fi
