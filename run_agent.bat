@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 사용법:  run_agent.bat [감독 서버 주소] [--dry-run]
rem   --dry-run = 연습 모드 (검사만 하고 아무 프로그램도 끄지 않음)
set SERVER=%1
if "%SERVER%"=="" set /p SERVER=감독 서버 주소 (예: http://192.168.0.5:8780 / 이 컴퓨터면 그냥 Enter): 
if "%SERVER%"=="" set SERVER=http://localhost:8780
python agent\hufs_test_agent.py --server %SERVER% %2 %3
pause
