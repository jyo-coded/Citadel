#!/usr/bin/env bash
# Picks, downloads and checks the evaluation model that fits this machine's GPU (Linux/macOS).
#
#   ./scripts/setup-llm.sh                 # detect and pull
#   ./scripts/setup-llm.sh --vram 8192 --no-pull
#
# Every laptop that runs FINAL evaluations for one event must run the same model: Citadel pins the
# model digest at the first final evaluation and only matching workers take the rest.
set -euo pipefail

VRAM=-1
PULL=1
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
while [ $# -gt 0 ]; do
  case "$1" in
    --vram) VRAM="$2"; shift 2 ;;
    --no-pull) PULL=0; shift ;;
    --url) OLLAMA_URL="$2"; shift 2 ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
done

if [ "$VRAM" -lt 0 ]; then
  if command -v nvidia-smi >/dev/null 2>&1; then
    VRAM=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | tr -d ' ')
  elif [ "$(uname -s)" = "Darwin" ]; then
    # Apple Silicon shares memory with the GPU; budget about 60% of it.
    VRAM=$(( $(sysctl -n hw.memsize) / 1024 / 1024 * 6 / 10 ))
  else
    VRAM=0
  fi
fi

pick() {
  if   [ "$VRAM" -ge 22000 ]; then echo "qwen2.5-coder:32b 8192 24GB-class"
  elif [ "$VRAM" -ge 14000 ]; then echo "qwen2.5-coder:14b 16384 16GB-class"
  elif [ "$VRAM" -ge 11000 ]; then echo "qwen2.5-coder:14b 8192 12GB-class"
  elif [ "$VRAM" -ge 7500 ];  then echo "qwen2.5-coder:7b 16384 8GB-class"
  elif [ "$VRAM" -ge 5500 ];  then echo "qwen2.5-coder:3b 16384 6GB-class"
  elif [ "$VRAM" -ge 3500 ];  then echo "qwen2.5-coder:3b 8192 4GB-class"
  else                             echo "qwen2.5-coder:1.5b 8192 CPU-only(use-quick-depth)"
  fi
}
read -r MODEL CTX NOTE <<<"$(pick)"
echo
echo "GPU memory : ${VRAM} MiB"
echo "Model tier : ${MODEL}, context ${CTX} tokens (${NOTE})"

command -v ollama >/dev/null 2>&1 || { echo "Install Ollama from https://ollama.com/download first."; exit 1; }
curl -fsS "${OLLAMA_URL}/api/version" >/dev/null || { echo "Ollama is not running at ${OLLAMA_URL}. Start it (ollama serve) and retry."; exit 1; }

if [ "$PULL" -eq 1 ]; then
  echo; echo "Downloading ${MODEL}..."
  ollama pull "$MODEL"
fi

echo
echo "Add to .env:"
echo "  CITADEL_LLM_MODEL=${MODEL}"
echo "  CITADEL_LLM_NUM_CTX=${CTX}"
echo
echo "Recommended for small GPUs (Ollama server environment): OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0"
echo "Check this machine: python -m app.cli llm-check  and  python -m app.cli llm-bench --repo <git repo>"
ollama list | grep -E "^${MODEL}\s" || true
