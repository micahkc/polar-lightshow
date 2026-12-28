@echo off
REM Runs Santa's Workshop and starts it again if it ever stops (used by the autostart shortcut).
title Santa's Workshop
cd /d "%~dp0.."
REM tells the app it is looked after by this loop (an app update just exits and gets restarted here)
set LIGHTSHOW_SUPERVISED=1
:loop
call run.bat
echo.
echo Santa's Workshop stopped. Starting again in a few seconds (close this window to stop for good)...
timeout /t 3 /nobreak >nul
goto loop
