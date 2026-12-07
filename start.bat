@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'http://127.0.0.1:5050/api/meta' -UseBasicParsing -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 (
  start "" "http://127.0.0.1:5050"
  exit /b 0
)
python -c "import flask" >nul 2>nul
if errorlevel 1 (
  echo Installing Flask...
  python -m pip install -r requirements.txt
)
python app.py
if errorlevel 1 pause
