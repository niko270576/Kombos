@echo off
echo.
echo  Na trexoun kai programmata Nous se afton ton server?
echo  Mono me ton diko sou kodiko diaxeiristi.
choice /c NO /m " (N=nai, O=oxi)"
if errorlevel 2 (call "%~dp0start.bat" --share) else (call "%~dp0start.bat" --share --code)
