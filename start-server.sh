#!/bin/bash
set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
PORT="${WXV_PORT:-18762}"
URL="http://127.0.0.1:${PORT}/api/health"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

if curl -fsS --max-time 1 "$URL" >/dev/null 2>&1; then
  exit 0
fi

PY="${WXV_PYTHON:-}"
if [ -z "$PY" ]; then
  for candidate in /opt/anaconda3/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3 2>/dev/null)"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ] && "$candidate" -c "import flask" >/dev/null 2>&1; then
      PY="$candidate"
      break
    fi
  done
fi
if [ -z "$PY" ]; then
  echo "找不到带 Flask 的 Python。请用 pip install flask 安装依赖。" >&2
  exit 1
fi

mkdir -p "$ROOT/runtime"
cd "$ROOT" || exit 1
nohup "$PY" app.py --port "$PORT" >> "$ROOT/runtime/server.log" 2>&1 < /dev/null &
echo $! > "$ROOT/runtime/server.pid"

for _ in $(seq 1 50); do
  if curl -fsS --max-time 1 "$URL" >/dev/null 2>&1; then
    exit 0
  fi
  sleep 0.2
done

echo "取片器服务没有及时启动。请查看：$ROOT/runtime/server.log" >&2
tail -n 20 "$ROOT/runtime/server.log" >&2 2>/dev/null || true
exit 1
