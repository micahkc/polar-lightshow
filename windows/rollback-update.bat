@echo off
REM Put back the app version from before the last "Update show computer" (kept in _update_old).
REM Close the Santa's Workshop window first; start it again afterwards.
cd /d "%~dp0.."
if not exist _update_old\server\lightshow (
  echo There is no previous version to go back to.
  pause
  exit /b 1
)
echo Going back to the previous version...
for %%T in (server\lightshow web\dist arduino) do (
  if exist "_update_old\%%T" (
    rmdir /s /q "%%T"
    xcopy /e /i /q /y "_update_old\%%T" "%%T" >nul
  )
)
for %%F in (WINDOWS.md README.md server\requirements.txt windows\install-autostart.bat windows\remove-autostart.bat) do (
  if exist "_update_old\%%F" copy /y "_update_old\%%F" "%%F" >nul
)
echo Done. Start Santa's Workshop again.
pause
