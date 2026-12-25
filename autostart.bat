@echo off
set "F=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\kombos-server.bat"
if exist "%F%" (
  del "%F%"
  echo  O server den xekinaei pia monos tou.
) else (
  > "%F%" echo @start "Kombos Server" /min cmd /c call "%~dp0start.bat"
  echo  O server tha xekinaei monos tou otan mpaineis sta Windows.
  echo  Trexe xana auto to arxeio gia na to vgaleis.
)
pause
