@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
if not defined GOLD_INTELLIGENCE_DB_PATH set "GOLD_INTELLIGENCE_DB_PATH=%~dp0data\gold_intelligence.sqlite3"
set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=%~dp0.venv\Scripts\python.exe"
if not exist "%PYW%" (
  echo Gold Intelligence is not ready.
  echo Follow the Setup section in README.md to create the Python environment first.
  pause
  exit /b 1
)
start "" "%PYW%" -m gold_intelligence.app
exit /b 0
