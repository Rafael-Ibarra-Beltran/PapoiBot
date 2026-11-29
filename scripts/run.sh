#!/usr/bin/env bash
# Arranca todo para un stream: llama-server (si no está corriendo) y el bot.
# Ctrl+C detiene el bot y el llama-server que este script haya arrancado.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PAPOI_LLAMA_PORT:-8091}"
started=""
if ! curl -sf "http://127.0.0.1:$PORT/health" >/dev/null; then
  mkdir -p logs
  scripts/serve.sh >logs/llama-server.log 2>&1 &
  started=$!
  trap '[ -n "$started" ] && kill "$started" 2>/dev/null' EXIT
  echo "esperando a llama-server..."
  for _ in $(seq 60); do curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep 1; done
  curl -sf "http://127.0.0.1:$PORT/health" >/dev/null || { echo "llama-server no arrancó, revisa logs/llama-server.log"; exit 1; }
fi
uv run papoibot "$@"
