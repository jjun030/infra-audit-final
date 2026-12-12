@echo off
setlocal
cd /d "%~dp0"
where py.exe >nul 2>nul
if errorlevel 1 (
  python -I "tools\console\run.py" %*
) else (
  py -3 -I "tools\console\run.py" %*
)
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
