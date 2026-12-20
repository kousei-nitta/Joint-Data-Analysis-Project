@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
where uv.exe >nul 2>&1
if errorlevel 1 (
    echo uv not found. Install uv 0.13.5 ^(see docs/context/OS_SETUP.md^).
    pause
    popd
    exit /b 1
)
uv.exe run --locked python scripts/launch_app.py %*
set "result=%ERRORLEVEL%"
if not "%result%"=="0" (
    echo Startup failed. Check the message above or docs/context/OS_SETUP.md.
    pause
)
popd
exit /b %result%
