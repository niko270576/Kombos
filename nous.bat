@echo off
chcp 65001 >nul
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (python --version >nul 2>&1 && set "PY=python")
if not defined PY (echo Anoixe prota to start.bat gia na mpei i Python. & exit /b 1)
%PY% "%~dp0nous.py" %*
