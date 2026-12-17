@echo off
REM Copies the app to your user profile and puts a "BC Fee Analytics" shortcut on the desktop.
REM No administrator rights are needed. Your engagements are kept elsewhere
REM (%USERPROFILE%\Lekha\bc-fee-engagements) and are not touched by installing or updating.
setlocal
set "SRC=%~dp0."
set "DEST=%LOCALAPPDATA%\Programs\BC Fee Analytics"

if not exist "%SRC%\python\python.exe" (
  echo Extract the whole zip first, then run this file from the extracted folder.
  pause
  exit /b 1
)
if /i "%~dp0"=="%DEST%\" goto :check

echo Installing to %DEST% ...
echo If the app is open, close its window first.
robocopy "%SRC%" "%DEST%" /MIR /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
  echo Copying failed. Close the app and try again.
  pause
  exit /b 1
)

:check
echo Checking that Windows allows every part of the app ...
for /l %%i in (1,1,6) do (
  "%DEST%\python\python.exe" "%DEST%\app\selfcheck.py" && goto :shortcut
)
echo.
echo Windows is blocking part of the app. Run this file again in a few minutes.
pause
exit /b 1

:shortcut
REM One-click shortcuts on the desktop and in the Start menu. They start the signed
REM pythonw.exe (no console) and the app opens in its own window.
powershell -NoProfile -Command "$sh=New-Object -ComObject WScript.Shell; foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { $s=$sh.CreateShortcut([IO.Path]::Combine($d,'BC Fee Analytics.lnk')); $s.TargetPath=$env:DEST+'\python\pythonw.exe'; $s.Arguments='-m bcfee desktop --window'; $s.WorkingDirectory=$env:DEST; $s.IconLocation=$env:DEST+'\app\desktop\dist\bcfee.ico'; $s.Description='Lekhaparikska BC Fee Analytics'; $s.Save() }"
if errorlevel 1 (
  echo Could not create the shortcuts. Start the app with "%DEST%\Start BC Fee Analytics.cmd".
) else (
  echo Done. Start the app with the "BC Fee Analytics" icon on your desktop or in the Start menu.
  echo It opens in its own window; closing the window stops the app.
)
pause
