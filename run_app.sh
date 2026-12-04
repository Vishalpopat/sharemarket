#!/usr/bin/env sh
# Options Signal Engine: backend API + dashboard (macOS / Linux).
#   ./run_app.sh        -> serves everything on http://localhost:8000
#   ./run_app.sh dev    -> API on :8000 plus Vite dev server with hot reload on http://localhost:5173
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up with install.py ..."
  python3 install.py --skip-tests
fi
if [ "$1" = "dev" ]; then
  .venv/bin/python -m uvicorn src.api.app:app --reload --port 8000 &
  (cd web && npm run dev)
  exit 0
fi
if [ ! -f web/dist/index.html ]; then
  (cd web && npm install && npm run build)
fi
echo "Open http://localhost:8000"
exec .venv/bin/python -m uvicorn src.api.app:app --port 8000
