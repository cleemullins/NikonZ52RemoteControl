@echo off
rem Opens the window, and the camera service with it.   start.cmd -headless   runs only the service with its MCP server.
cd /d "%~dp0"
set PY=python
if exist .venv\Scripts\python.exe set PY=.venv\Scripts\python.exe
if not exist build\nikcam.exe (
  echo Not set up yet. Run:  powershell -ExecutionPolicy Bypass -File setup.ps1
  pause
  exit /b 1
)
if /i "%~1"=="-headless" (
  %PY% -m nikcontrol.server
) else (
  if exist .venv\Scripts\pythonw.exe (start "" .venv\Scripts\pythonw.exe -m nikcontrol.viewer) else (start "" pythonw -m nikcontrol.viewer)
)
