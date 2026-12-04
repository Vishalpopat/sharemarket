@echo off
REM Options Signal Engine: backend API + dashboard.
REM   run_app.bat        -> builds the UI if needed, serves everything on http://localhost:8000
REM   run_app.bat dev    -> API on :8000 plus Vite dev server with hot reload on http://localhost:5173
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First run: setting up with install.py ...
  python install.py --skip-tests || exit /b 1
)
if not exist web\node_modules (
  pushd web & call npm install & popd
)
if "%1"=="dev" (
  start "api" cmd /k .venv\Scripts\python -m uvicorn src.api.app:app --reload --port 8000
  pushd web & call npm run dev & popd
  exit /b 0
)
if not exist web\dist\index.html (
  pushd web & call npm run build & popd
)
echo Open http://localhost:8000
.venv\Scripts\python -m uvicorn src.api.app:app --port 8000
