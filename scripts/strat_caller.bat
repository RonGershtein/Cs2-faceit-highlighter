@echo off
title CS2 Strat Caller
rem Discord strat caller: listens to CS2 (GSI) and calls a strat every freezetime. Settings: data\strat_caller\secrets.toml
for %%I in ("%~dp0..") do set "APPROOT=%%~fI"
cd /d "%APPROOT%"
call scripts\ensure_uv.bat || ( pause & exit /b 1 )
"%UV%" sync --frozen --no-dev
if errorlevel 1 ( echo Installing failed. Check your internet connection and run this again. & pause & exit /b 1 )
".venv\Scripts\python.exe" -m strat_caller
echo.
echo The strat caller has stopped. Press any key to close this window.
pause >nul
