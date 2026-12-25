@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo  Anevazo ton Kombo sto GitHub
echo  ------------------------------------------------
where git >nul 2>&1 && goto havegit
echo  Xreiazetai to Git. To vazo tora...
winget install -e --id Git.Git --accept-source-agreements --accept-package-agreements
echo.
echo  Kleise auto to parathyro kai anoixe xana to push.bat
pause
exit /b
:havegit
set "REPO="
set /p REPO= Repository (Enter gia niko270576/Kombos): 
if "%REPO%"=="" set "REPO=niko270576/Kombos"
echo.
echo  PROSOXI: ola ta arxeia tou https://github.com/%REPO%
echo  tha antikatastathoun me ta arxeia autou tou fakelou.
choice /c NO /m " Synexeia? (N=nai, O=oxi)"
if errorlevel 2 exit /b
if exist .git rmdir /s /q .git
git init -q
git checkout -q -b main
git config core.quotepath false
git config core.autocrlf false
git config user.name "niko270576"
git config user.email "niko270576@users.noreply.github.com"
echo push.bat>> .git\info\exclude
git remote add origin https://github.com/%REPO%.git
echo  An anoixei parathyro tou GitHub, kane syndesi ekei.
git fetch -q origin 2>nul
git checkout -q origin/main -- LICENSE 2>nul && echo  Kratao to LICENSE pou yparxei sto GitHub.
git add -A
git commit -q -m "Kombos 2.0"
echo.
git push -f origin main
if errorlevel 1 goto failed
echo.
echo  Etoimo! Anoixe to https://github.com/%REPO%
pause
exit /b
:failed
echo.
echo  Den anevike. Des oti yparxei to repository %REPO% sto GitHub
echo  kai oti ekanes syndesi me ton diko sou logariasmo.
pause
