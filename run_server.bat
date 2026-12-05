@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [처음 실행] 필요한 것을 준비합니다. 1~2분 걸릴 수 있습니다...
  python -m venv .venv
  if errorlevel 1 goto nopython
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
)
".venv\Scripts\python.exe" server\app.py %*
pause
goto :eof

:nopython
echo.
echo Python이 설치되어 있지 않습니다. https://www.python.org 에서 설치한 뒤 다시 실행해 주세요.
pause
