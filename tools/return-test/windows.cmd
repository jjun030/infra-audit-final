@echo off
setlocal
set "runner=%LOCALAPPDATA%\JY-Return\venv\Scripts\python.exe"
where ssh.exe >nul 2>nul || (echo Windows OpenSSH Client is required. & exit /b 1)
if not exist "%runner%" (
  py -3 -m venv "%LOCALAPPDATA%\JY-Return\venv" || exit /b 1
)
"%runner%" -I -c "import playwright.sync_api" >nul 2>nul
if errorlevel 1 (
  "%runner%" -I -m pip install playwright==1.56.0 || exit /b 1
)
set "PYTHONUTF8=1"
chcp 65001 >nul
powershell -NoProfile -Command "Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object InterfaceAlias,@{n='IPv4';e={$_.IPv4Address.IPAddress}}"
"%runner%" -I "%~dp0run.py" windows %*
set "result=%errorlevel%"
pause
exit /b %result%
