@echo off
rem Double-click this file to start TrackKit on Windows.
rem The first run sets things up (1-3 minutes); afterwards it starts in a few seconds.
rem It finds a Python version that all of TrackKit's libraries support (3.10 - 3.14) and, if there is none,
rem installs Python 3.13 next to the Python you have (yours is not changed).
setlocal EnableExtensions
title TrackKit
cd /d "%~dp0"
set "APP=%~dp0"

rem --- "--quiet": started from the TrackKit icon, the installed app's Start button or at login. If everything is
rem     ready, TrackKit starts in the background (no window stays open); if something must be set up first,
rem     this file opens again in a normal window so you can see what happens.
set "QUIET="
set "ARGS=%*"
if /i "%~1"=="--quiet" (
  set "QUIET=1"
  set "ARGS=%2 %3 %4"
)

rem --- Started from inside the downloaded .zip? (Windows then runs it from a temporary folder)
echo "%APP%" | find /i "\AppData\Local\Temp" >nul && goto rem --- Something must be set up first: show it in a normal window
:visible
start "TrackKit" "%ComSpec%" /c ""%~f0" %ARGS%"
exit /b 0

:inzip

set "OKVER=import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,14) else 1)"

rem --- Python: a version TrackKit's libraries support, newest well-tested first
set "PY="
for %%v in (3.13 3.12 3.14 3.11 3.10) do (
  if not defined PY py -%%v -c "%OKVER%" >nul 2>nul && set "PY=py -%%v"
)
if not defined PY py -3 -c "%OKVER%" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "%OKVER%" >nul 2>nul && set "PY=python"
if not defined PY if defined QUIET goto :visible
if not defined PY call :getpython
if not defined PY goto :nopython
%PY% -c "import sys; print(sys.executable)" > "%TEMP%\trackkit-python.txt" 2>nul
set /p PYEXE=<"%TEMP%\trackkit-python.txt"
del "%TEMP%\trackkit-python.txt" >nul 2>nul
if not defined PYEXE goto :nopython

if exist ".git" ( set GIT_TERMINAL_PROMPT=0& git pull --ff-only --quiet 2>nul )

rem --- TrackKit's libraries live in their own folder in your user folder, NOT inside the TrackKit folder:
rem     that folder may be in OneDrive, a linked folder or a redirected one, which breaks or freezes the setup.
set "VENV=%USERPROFILE%\.trackkit\venv"
set "VPY=%VENV%\Scripts\python.exe"
set "SYSMARK=%USERPROFILE%\.trackkit\use-system-python"
if exist "%SYSMARK%" goto :system

rem an environment made with a Python that is too new (e.g. 3.15) is made again
"%VPY%" -c "%OKVER%" >nul 2>nul && goto :deps
if defined QUIET goto :visible

echo.
echo  Setting up TrackKit - 1 to 3 minutes, only this once.
echo    Python used:          %PYEXE%
echo    TrackKit's libraries:  %VENV%
echo "%PYEXE%" | find /i "WindowsApps" >nul && (
  echo.
  echo    Note: this is the Microsoft Store version of Python. If the setup fails, install Python 3.13 from
  echo    https://www.python.org/downloads/ - tick "Add python.exe to PATH" - and start again.
)
echo.
echo  [1/2] Creating TrackKit's environment...
if exist "%VENV%" rmdir /s /q "%VENV%"
if not exist "%USERPROFILE%\.trackkit" mkdir "%USERPROFILE%\.trackkit"
"%PYEXE%" -m venv "%VENV%"
"%VPY%" -m pip --version >nul 2>nul || goto :novenv

:deps
fc /b requirements.txt "%VENV%\requirements.installed" >nul 2>nul && goto :run
if defined QUIET goto :visible
echo.
echo  [2/2] Downloading the libraries TrackKit needs. Progress below:
echo.
"%VPY%" -m pip install --disable-pip-version-check --prefer-binary --timeout 60 -r requirements.txt && goto :depsok
call :corelibs "%VPY%" || goto :pipfail
:depsok
copy /y requirements.txt "%VENV%\requirements.installed" >nul
echo.
echo  Setup finished.

:run
if defined QUIET if exist "%VENV%\Scripts\pythonw.exe" (
  start "" "%VENV%\Scripts\pythonw.exe" app.py %ARGS%
  exit /b 0
)
echo.
echo  Starting TrackKit... You can minimise this window. Closing it stops TrackKit.
"%VPY%" app.py %ARGS%
pause
exit /b 0

rem --- Plan B: no separate environment possible - install the libraries for this Python itself
:novenv
echo.
echo  Could not create a separate environment - using your Python directly instead.
:system
"%PYEXE%" -c "import flask, PIL, numpy, scipy, cv2, requests" >nul 2>nul && goto :runsys
if defined QUIET goto :visible
echo.
echo  Downloading the libraries TrackKit needs. Progress below:
echo.
"%PYEXE%" -m pip install --user --disable-pip-version-check --prefer-binary --timeout 60 -r requirements.txt && goto :runsys
call :corelibs "%PYEXE%" --user || goto :pipfail
:runsys
echo used> "%SYSMARK%"
set "PYW=%PYEXE:python.exe=pythonw.exe%"
if defined QUIET if exist "%PYW%" (
  start "" "%PYW%" app.py %ARGS%
  exit /b 0
)
echo.
echo  Starting TrackKit... You can minimise this window. Closing it stops TrackKit.
"%PYEXE%" app.py %ARGS%
pause
exit /b 0

rem --- Some libraries failed (usually: no ready-made version for this Python yet). Install the essential ones,
rem     so TrackKit starts; it then says which file types can't be opened.
:corelibs
echo.
echo  Some libraries could not be installed. Installing the essential ones, so TrackKit can start...
findstr /v /i /r "^h5py ^pynwb ^ndx-pose" requirements.txt > "%TEMP%\trackkit-core.txt"
%1 -m pip install %2 --disable-pip-version-check --prefer-binary --timeout 60 -r "%TEMP%\trackkit-core.txt"
if errorlevel 1 exit /b 1
echo.
echo  TrackKit will start, but .h5 / .nwb files (SLEAP, DeepLabCut .h5, Facemap, NWB) can't be opened
echo  until those libraries are installed. TrackKit tells you more when it starts.
exit /b 0

rem --- No suitable Python: install Python 3.13 (next to any other version; nothing is removed)
:getpython
echo.
echo  TrackKit needs Python 3.10 - 3.14: some of its libraries are not ready for newer versions yet.
set "OTHER="
py -c "import sys; print(sys.version.split()[0])" > "%TEMP%\trackkit-pyver.txt" 2>nul
set /p OTHER=<"%TEMP%\trackkit-pyver.txt"
del "%TEMP%\trackkit-pyver.txt" >nul 2>nul
if defined OTHER echo  Your Python %OTHER% stays as it is; Python 3.13 is added for TrackKit.
echo.
echo  Installing Python 3.13 - a few minutes...
py install 3.13 2>nul
py -3.13 -c "%OKVER%" >nul 2>nul && set "PY=py -3.13" && exit /b 0
winget --version >nul 2>nul && winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements
set "P313=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%P313%" "%P313%" -c "%OKVER%" >nul 2>nul && set PY="%P313%"
exit /b 0

rem --- Something must be set up first: show it in a normal window
:visible
start "TrackKit" "%ComSpec%" /c ""%~f0" %ARGS%"
exit /b 0

:inzip
echo.
echo  TrackKit is still inside the downloaded .zip file.
echo  Close this window, right-click the .zip, choose "Extract All...", open the extracted
echo  TrackKit folder and double-click start.bat there.
echo  Tip: extract it to a normal folder such as C:\Users\%USERNAME%\TrackKit, not into OneDrive.
echo.
pause
exit /b 1

:nopython
echo.
echo  No suitable Python was found and it could not be installed automatically.
echo  Install Python 3.13 from https://www.python.org/downloads/ (tick "Add python.exe to PATH"),
echo  then start TrackKit again. Other Python versions you have can stay.
echo.
pause
exit /b 1

:pipfail
echo.
echo  The libraries could not be downloaded - see the message above.
echo  Check the internet connection - or a company proxy/VPN - and start again.
echo.
pause
exit /b 1
