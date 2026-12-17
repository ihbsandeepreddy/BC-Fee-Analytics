@echo off
REM Double-click to open the Lekhaparikska BC Fee Analytics dashboards in your browser.
REM Uses python.exe directly, so it works where bcfee.exe is blocked (Smart App Control).
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m bcfee ui %*
) else (
  py -m bcfee ui %*
)
if errorlevel 1 pause
