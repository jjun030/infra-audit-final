@echo off
title auditlab-%1-%2
cd /d "%~dp0"
mode con cols=140 lines=36
C:\Python310\python.exe -I tf_stage.py %1 %2
pause >nul
