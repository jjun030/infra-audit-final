@echo off
title auditlab-show-%1
cd /d "%~dp0"
mode con cols=160 lines=44
C:\Python310\python.exe -I show.py %*
pause >nul
