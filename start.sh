#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

find_python() {
  local candidates=(
    "./.venv/bin/python"
    "/opt/homebrew/bin/python3.12"
    "/opt/homebrew/bin/python3.11"
    "/opt/homebrew/bin/python3"
    "/usr/local/bin/python3"
    "$(command -v python3 2>/dev/null || true)"
  )
  for py in "${candidates[@]}"; do
    if [ -n "$py" ] && [ -x "$py" ]; then
      if "$py" -c "import fastapi, uvicorn, openpyxl, reportlab, PIL" >/dev/null 2>&1; then
        echo "$py"
        return 0
      fi
    fi
  done
  for py in "${candidates[@]}"; do
    if [ -n "$py" ] && [ -x "$py" ]; then
      echo "$py"
      return 0
    fi
  done
  return 1
}

PY_BIN="${PYTHON_BIN:-$(find_python || true)}"
if [ -z "$PY_BIN" ]; then
  echo "未找到可用的 Python 3 环境，请先安装 Python 3.10+ 并执行 pip install -r requirements.txt" >&2
  exit 1
fi

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-4194}"
export DEFAULT_TAB="${DEFAULT_TAB:-prepress}"

echo "使用 Python 环境：$PY_BIN"
echo "启动印刷文件印前一键出图工作台：http://${HOST}:${PORT}/?tab=prepress"
echo "健康检查：http://${HOST}:${PORT}/api/health"

exec "$PY_BIN" -m uvicorn server.app:app --host "$HOST" --port "$PORT"
