#!/usr/bin/env bash
# Levanta llama-server con el modelo de PapoiBot en la GPU.
# Uso: scripts/serve.sh [ruta/al/modelo.gguf]
# Variables: PAPOI_MODEL, PAPOI_LLAMA_PORT, PAPOI_PARALLEL (peticiones a la vez; igual a workers en config.toml),
#            PAPOI_LLAMA_EXTRA (flags extra para pruebas).
set -euo pipefail
cd "$(dirname "$0")/.."
MODEL="${1:-${PAPOI_MODEL:-models/gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf}}"
PORT="${PAPOI_LLAMA_PORT:-8091}"
PARALLEL="${PAPOI_PARALLEL:-1}"
# -ngl 99: todas las capas en la GPU. 8192 tokens por petición (slot): 22 líneas de chat normal son ~1500,
# y el bot compacta el contexto con spam de emojis o zalgo; si aun así no cabe, juzga el mensaje solo.
# --swa-full: gemma-4 usa atención con ventana deslizante; guardar su caché completa deja reutilizar el
# principio de cada prompt sin recalcularlo (exacto, mismo F1; medido de 84 a 38 ms por mensaje junto
# con el contexto por bloques). Unos cientos de MB más de VRAM.
# shellcheck disable=SC2086
exec llama-server -m "$MODEL" --host 127.0.0.1 --port "$PORT" -ngl 99 -c $((PARALLEL * 8192)) --parallel "$PARALLEL" \
  --swa-full ${PAPOI_LLAMA_EXTRA:-}
