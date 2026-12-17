@echo off
REM Double-click to open the Lekhaparikska BC Fee Analytics desktop app (React) in your browser.
REM Uses python.exe directly, so it works where bcfee.exe is blocked (Smart App Control).
REM The first time, it builds the app with Node.js (npm) if desktop\dist is missing.
cd /d "%~dp0"
if not exist "desktop\dist\index.html" (
  where npm >nul 2>nul || (
    echo The desktop app is not built and Node.js is not installed.
    echo Install Node.js LTS from https://nodejs.org, then run this file again.
    pause
    exit /b 1
  )
  pushd desktop
  call npm install --no-audit --no-fund || (popd & pause & exit /b 1)
  call npm run build || (popd & pause & exit /b 1)
  popd
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m bcfee desktop %*
) else (
  py -m bcfee desktop %*
)
if errorlevel 1 pause
