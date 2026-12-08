@echo off
REM Starts BurnRate on http://127.0.0.1:8000 (only this computer can reach it)
cd /d "%~dp0"
if not exist .venv (
  echo First run: creating Python environment...
  py -m venv .venv || goto :error
  call .venv\Scripts\activate.bat
  pip install -r requirements.txt || goto :error
) else (
  call .venv\Scripts\activate.bat
)
if not exist .env (
  python scripts\setup.py || goto :error
)
start "" http://127.0.0.1:8000
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
goto :eof

:error
echo.
echo Something went wrong. Copy the error above and send it to Claude.
pause
