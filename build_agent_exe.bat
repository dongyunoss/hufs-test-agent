@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem HUFS-Test-Agent.exe 만들기: 도우미 프로그램을 Python 없이 실행되는 파일 하나로 묶습니다.
rem   결과: agent\HUFS-Test-Agent.exe  (시험 사이트의 [프로그램 내려받기]가 이 파일을 내려 줍니다)
rem   도우미 프로그램(agent\hufs_test_agent.py)을 고친 뒤에는 다시 실행해야 exe 에도 반영됩니다.
rem   빌드 도구(PyInstaller, Pillow, bleak)는 이 폴더의 .venv-build 에만 설치됩니다. 인터넷이 필요합니다.
rem 사용법:  build_agent_exe.bat [--no-pause]
if exist ".venv-build\Scripts\python.exe" goto :deps
echo 빌드 준비 중입니다. 처음 한 번은 1~2분 걸립니다...
python -m venv .venv-build
if errorlevel 1 goto :fail
:deps
".venv-build\Scripts\python.exe" -m pip install -q --disable-pip-version-check "pyinstaller>=6.6" "pillow>=10" "bleak>=0.22"
if errorlevel 1 goto :fail
".venv-build\Scripts\python.exe" agent\build_exe.py
if errorlevel 1 goto :fail
goto :end
:fail
echo.
echo 만들지 못했습니다. 위에 나온 메시지를 확인해 주세요.
if not "%1"=="--no-pause" pause
exit /b 1
:end
if not "%1"=="--no-pause" pause
exit /b 0
