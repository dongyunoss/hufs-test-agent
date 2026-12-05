@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 감독 서버를 클라우드에 올렸을 때, 교실 노트북에서 실행합니다.
rem 주변 블루투스·와이파이 신호를 듣고 결과만 감독 서버로 보냅니다. 감독관 코드를 물어봅니다.
rem 사용법:  run_station.bat [감독 서버 주소] [--demo]
rem   --demo = 감독관 화면에 '시연용 가짜 신호' 버튼 표시
set SERVER=%1
if "%SERVER%"=="" set /p SERVER=감독 서버 주소 (예: http://1.2.3.4:8780): 
if not exist ".venv\Scripts\python.exe" (
  echo [처음 실행] 필요한 것을 준비합니다. 1~2분 걸릴 수 있습니다...
  python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
)
".venv\Scripts\python.exe" server\station.py --server %SERVER% %2
pause
