@echo off
REM Start Santa's Workshop automatically whenever this user logs in to Windows.
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "TARGET=%~dp0keep-running.bat"
(
  echo @echo off
  echo start "Santa's Workshop" /min cmd /c ""%TARGET%""
) > "%STARTUP%\Santas Workshop.bat"
echo Santa's Workshop will now start (minimized) every time you log in.
echo To undo, run remove-autostart.bat.
pause
