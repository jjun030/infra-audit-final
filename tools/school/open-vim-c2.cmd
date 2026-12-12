@echo off
title auditlab-vim
cd /d "%~dp0"
mode con cols=100 lines=16
"C:\Program Files\Git\usr\bin\vim.exe" -n -i NONE -u vim-evidence.vim -c "5s/= 1$/= 2/" -c "write" school.tfvars
