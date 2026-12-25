@echo off
rem Opens Nowzuka Studio in its own window. Starts WanGP first when it is not running.
cd /d "%~dp0"
set "SERVER=http://localhost:7860/"
title Nowzuka Studio

curl -s -o nul --max-time 4 %SERVER%
if not errorlevel 1 goto OPEN

echo Starting Nowzuka Studio. This can take a minute or two.
echo Keep the minimised WanGP window open while you work.
start "WanGP" /min cmd /c "scripts\run.bat"
set /a TRIES=0

:WAIT
timeout /t 3 /nobreak >nul
curl -s -o nul --max-time 4 %SERVER%
if not errorlevel 1 goto OPEN
set /a TRIES+=1
if %TRIES% lss 100 goto WAIT
echo WanGP did not start. Open the minimised WanGP window to see why.
pause
exit /b 1

:OPEN
start "" msedge --app=%SERVER%nowzuka/ --start-maximized
exit /b 0
