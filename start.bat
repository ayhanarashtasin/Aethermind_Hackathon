@echo off
REM Builds the dashboard (first run) and starts the PAPER trading engine + dashboard on http://127.0.0.1:8000
cd /d %~dp0
if not exist frontend\dist\index.html (
  pushd frontend && call npm install && call npm run build && popd
)
start "" http://127.0.0.1:8000
.venv\Scripts\python.exe -m backend.app.main --port 8000
