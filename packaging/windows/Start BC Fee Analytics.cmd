@echo off
REM Opens Lekhaparikska BC Fee Analytics in its own window. Closing that window stops the app.
REM Uses Python's signed pythonw.exe and Microsoft Edge, so Smart App Control allows it.
start "" "%~dp0python\pythonw.exe" -m bcfee desktop --window %*
