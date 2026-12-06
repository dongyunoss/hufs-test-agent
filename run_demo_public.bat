@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 인터넷으로 시연하기: 이 노트북의 감독 서버에 Cloudflare 임시 공개 주소를 붙입니다.
rem 학생 화면·감독관 화면을 https://....trycloudflare.com 주소로 어디서나 열 수 있습니다 (이 창이 켜져 있는 동안만).
rem 사용법:  run_demo_public.bat [--no-demo] [--no-station] [--no-browser] [--port 8780]
rem 필요한 것: tools\cloudflared.exe (없으면 받는 곳을 알려 줍니다)
if not exist ".venv\Scripts\python.exe" (
  echo [처음 실행] 필요한 것을 준비합니다. 1~2분 걸릴 수 있습니다...
  python -m venv .venv
  if errorlevel 1 goto nopython
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
)
".venv\Scripts\python.exe" deploy\public_demo.py %*
pause
goto :eof

:nopython
echo.
echo Python이 설치되어 있지 않습니다. https://www.python.org 에서 설치한 뒤 다시 실행해 주세요.
pause
