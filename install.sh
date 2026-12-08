#!/usr/bin/env bash
set -e

echo "=== Instalando backend THEMOY Telegram Bot Controller ==="
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 no está instalado."
  exit 1
fi

python3 -m pip install --upgrade pip || true
python3 -m pip install --break-system-packages -r requirements.txt || python3 -m pip install -r requirements.txt

echo "Iniciando servidor API en http://0.0.0.0:8000 ..."
exec uvicorn main:app --host 0.0.0.0 --port 8000
