@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Kombos
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (python --version >nul 2>&1 && set "PY=python")
if not defined PY goto nopython
%PY% -c "import numpy" >nul 2>&1 || (echo  Egkathisto ti numpy gia ta montela tis glossas Nous... & %PY% -m pip install --user -q numpy)
where ollama >nul 2>&1 && goto run
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" goto run
echo.
echo  To Ollama trexei ta topika montela kai den einai egkatestimeno.
choice /c NO /m " Na to egkatastiso tora? (N=nai, O=oxi)"
if errorlevel 2 goto run
winget install -e --id Ollama.Ollama
:run
%PY% server.py %*
pause
exit /b
:nopython
echo.
echo  Xreiazetai i Python kai den einai egkatestimeni.
choice /c NO /m " Na tin egkatastiso tora? (N=nai, O=oxi)"
if errorlevel 2 exit /b
winget install -e --id Python.Python.3.13
echo.
echo  Kleise auto to parathyro kai anoixe xana to start.bat
pause
