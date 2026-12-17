@echo off
REM Same app, with a console window that shows messages. Use it if Start BC Fee Analytics.cmd shows
REM nothing. Close this window to stop the app.
cd /d "%~dp0"
title BC Fee Analytics - close this window to stop the app
"python\python.exe" -m bcfee desktop --window %*
if errorlevel 1 pause
