@echo off
setlocal enableextensions
cd /d "%~dp0"

rem Connect VoiceKit to Claude: find Python, make (or repair) .venv, install
rem the tested packages, start the server once the way Claude will, then
rem register it with Claude Desktop and Claude Code.
rem
rem   Setup-MCP.bat         the same steps, with prompts and pauses
rem   Setup-MCP.bat quiet   never pauses or prompts; everything goes to
rem                         <VoiceKit>\logs\mcp-setup.log. Exit codes (the
rem                         same in both modes):
rem     0  set up, and at least one Claude app is connected
rem     10 no Python 3.10 or newer was found
rem     11 the Python environment could not be created
rem     12 installing the packages failed; the log's "Likely cause:" line
rem        names why: locked (a program, usually Claude Desktop, holds the
rem        files), network, python (no packages for this Python) or other
rem     13 the server did not pass its self-check
rem     14 set up, but no Claude app was found
rem     15 set up and a Claude app was found, but connecting to it failed
rem     16 another setup of this copy is already running (nothing was done)
rem
rem A working .venv is used as it is, without looking for a base Python: a
rem window opened before Python was installed has the old PATH and might not
rem find it. When the tested versions (constraints.txt) can't be installed,
rem it tries once more without them; the log keeps both attempts.
rem Only one setup runs at a time: logs\mcp-setup.lock is a folder made
rem atomically at the start and removed at the end; one whose setup has
rem ended (a window closed mid-way) is taken over (see :takelock).
rem Paths are only ever used inside quotes, and a path the console shows is
rem printed in quotes too, so a folder with a space or an '&' works.

for %%I in ("%~dp0..") do set "VKROOT=%%~fI"
set "LOG=%VKROOT%\logs\mcp-setup.log"
set "LOCK=%VKROOT%\logs\mcp-setup.lock"
set "PIPLOG=%VKROOT%\logs\mcp-setup-pip.tmp"
set "PYVERF=%VKROOT%\logs\mcp-setup-pyver.tmp"
set "VPY=%~dp0.venv\Scripts\python.exe"
set "REBUILD=%~dp0.venv\voicekit-rebuild"
set "PYHINT="
set "QUIET="
set "PIPCAUSE="
set "PIPWHY="
set "PYVER="
if not exist "%VKROOT%\logs\" mkdir "%VKROOT%\logs" >nul 2>nul
if /i "%~1"=="quiet" set "QUIET=1"

call :takelock
if errorlevel 1 goto :busy
call :run
set "RC=%ERRORLEVEL%"
rmdir /s /q "%LOCK%" >nul 2>nul
if not defined QUIET pause
exit /b %RC%

:busy
if defined QUIET exit /b 16
echo.
echo  VoiceKit's Claude setup is already running (in another window, or from
echo  the Connect Claude dialog). Wait for it to finish, then try again.
echo.
pause
exit /b 16

rem Makes the lock folder; mkdir fails when it exists, so only one setup gets
rem it. The lock's "owner" file names the process that holds it (this
rem window's cmd.exe: its id and start time, so a reused id doesn't count).
rem A lock whose owner has ended (closed, or stopped by the Connect Claude
rem dialog) is stale and is taken over at once; one with no owner file (an
rem older VoiceKit's, or one being made this instant) only after 25 minutes.
rem A lock whose owner still runs is never taken. A stale lock is renamed
rem away before it is removed, and only when it is still the same folder
rem (its creation time), so two setups can't both take it over.
rem The installer (build\Install-VoiceKit.cmd) uses these two lines too.
:takelock
mkdir "%LOCK%" >nul 2>nul
if not errorlevel 1 goto :ownlock
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l = $env:LOCK; if (-not (Test-Path -LiteralPath $l)) { exit 0 }; $t = $null; try { $t = [IO.File]::ReadAllText((Join-Path $l 'owner')) } catch { }; $live = $true; if ($t) { $w = $t.Trim() -split ' '; try { $p = Get-Process -Id ([int]$w[0]) -ErrorAction Stop; try { $live = ($p.StartTime.ToUniversalTime().Ticks -eq [long]$w[1]) } catch { } } catch { $live = $false } } else { try { $live = ((Get-Date) - (Get-Item -LiteralPath $l).LastWriteTime).TotalMinutes -lt 25 } catch { $live = $false } }; if ($live) { exit 1 }; try { $c = (Get-Item -LiteralPath $l).CreationTimeUtc.Ticks; $g = $l + '.stale-' + $PID; Rename-Item -LiteralPath $l -NewName (Split-Path $g -Leaf) -ErrorAction Stop } catch { exit 1 }; if ((Get-Item -LiteralPath $g).CreationTimeUtc.Ticks -ne $c) { try { Rename-Item -LiteralPath $g -NewName (Split-Path $l -Leaf) -ErrorAction Stop } catch { }; exit 1 }; Remove-Item -LiteralPath $g -Recurse -Force -ErrorAction SilentlyContinue; exit 0" >nul 2>nul
if errorlevel 1 exit /b 1
mkdir "%LOCK%" >nul 2>nul
if errorlevel 1 exit /b 1
:ownlock
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $o = (Get-CimInstance Win32_Process -Filter ('ProcessId=' + $PID)).ParentProcessId; $s = (Get-Process -Id $o).StartTime.ToUniversalTime().Ticks; [IO.File]::WriteAllText((Join-Path $env:LOCK 'owner'), ([string]$o + ' ' + $s)) } catch { }" >nul 2>nul
exit /b 0

:run
if defined QUIET goto :quiet
echo.
echo  Connect VoiceKit to Claude
echo  ==========================
echo.
echo  This lets Claude (Desktop or Claude Code) build and run VoiceKit
echo  automations for you. It needs Python 3.10 or newer.
echo.
call :prepare >"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
if "%RC%"=="10" goto :offerpy
goto :report

:offerpy
echo  Python 3.10 or newer was not found on this PC.
where winget >nul 2>nul
if errorlevel 1 goto :report
choice /C YN /M "  Install Python now (through winget)"
if errorlevel 2 goto :report
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
rem A per-user winget install always lands here, so carry on with it in
rem this same window instead of asking for a second run.
set "PYHINT=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PYHINT%" goto :pyagain
call :prepare >>"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
goto :report

:pyagain
echo.
echo  Python is installed. Close this window and run Setup-MCP.bat again
echo  (a new window is needed for Windows to see it).
exit /b 10

:report
if "%RC%"=="0" goto :connect
echo.
if "%RC%"=="10" echo  Install Python 3.12 from https://www.python.org/downloads/windows/ - tick "Add python.exe to PATH" in its installer - then run this again.
if "%RC%"=="11" echo  The Python environment could not be created. Install Python 3.12 from https://www.python.org/downloads/windows/ and run this again.
if "%RC%"=="12" echo  Installing the packages failed. %PIPWHY%
if "%RC%"=="13" echo  The server did not start. Run this again; if it still fails, the details are in the log below.
if "%RC%"=="10" goto :fail_end
if "%RC%"=="11" goto :fail_end
echo.
echo  Last lines of the log:
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Content -LiteralPath $env:LOG -Tail 8 | ForEach-Object { '    ' + $_ }"
:fail_end
echo.
echo  Full log: "%LOG%"
echo.
exit /b %RC%

:connect
echo.
echo  Connecting to Claude...
echo.
"%VPY%" connect_claude.py
set "CRC=%ERRORLEVEL%"
if "%CRC%"=="2" goto :noapp
if not "%CRC%"=="0" goto :connfail
echo.
echo  Done. Then just ask Claude, for example:
echo    "Make a VoiceKit workflow that opens Notepad and types my address."
echo.
echo  Using another MCP client? Point it at:
echo    command : "%VPY%"
echo    args    : "%~dp0server.py"
echo.
exit /b 0

:noapp
echo.
echo  VoiceKit's server is ready, but no Claude app was found - see the line above.
echo.
exit /b 14

:connfail
echo.
echo  VoiceKit's server is ready, but connecting to Claude didn't work - see the lines above.
echo.
exit /b 15

:quiet
call :prepare >"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" exit /b %RC%
"%VPY%" connect_claude.py --connect >>"%LOG%" 2>&1
set "CRC=%ERRORLEVEL%"
if "%CRC%"=="0" exit /b 0
if "%CRC%"=="2" exit /b 14
exit /b 15


rem ---------------------------------------------------------------------
rem :prepare - every step before connecting. Its output is the log; each
rem step's one-line progress note also goes to the console unless quiet.
rem Returns 0, 10, 11, 12 or 13 (the codes above).
rem ---------------------------------------------------------------------
:prepare
echo VoiceKit MCP setup, %DATE% %TIME%
rem A venv that runs is used as it is (unless the last install found no
rem packages for its Python: then a better Python is looked for).
if not exist "%VPY%" goto :needpy
if exist "%REBUILD%" goto :needpy
"%VPY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" <nul >nul 2>nul
if errorlevel 1 goto :needpy
echo Using the existing Python environment.
goto :venvok

:needpy
call :say "Looking for Python 3.10 or newer..."
call :findpy
if not defined PY exit /b 10
echo Python: %PY%
rem A venv whose base Python was removed (or is too old) is rebuilt, not
rem reported as a download problem.
if not exist "%VPY%" goto :mkvenv
call :say "Rebuilding the Python environment (the Python it was made from is gone or can't be used)..."
echo The Python environment is broken or needs a better Python - rebuilding it.
%PY% -m venv --clear .venv
goto :venvcheck
:mkvenv
call :say "Setting up the Python environment, one time only..."
%PY% -m venv .venv
:venvcheck
"%VPY%" -c "import sys" <nul >nul 2>nul
if errorlevel 1 exit /b 11
:venvok
"%VPY%" -c "import sys, platform; print(f'{sys.version_info[0]}.{sys.version_info[1]} {platform.machine()}')" <nul >"%PYVERF%" 2>nul
set /p PYVER=<"%PYVERF%"
del "%PYVERF%" >nul 2>nul
echo Python environment: %PYVER%

call :say "Installing what the server needs - this can take a minute..."
echo Installing the tested versions (constraints.txt)...
"%VPY%" -m pip install --upgrade --disable-pip-version-check --no-input -r requirements.txt -c constraints.txt >"%PIPLOG%" 2>&1 <nul
set "PIPRC=%ERRORLEVEL%"
type "%PIPLOG%"
if "%PIPRC%"=="0" goto :pipok
call :pipcause
if "%PIPCAUSE%"=="locked" goto :pipfail
if "%PIPCAUSE%"=="network" goto :pipfail
echo The tested versions couldn't be installed on this Python - trying again with the newest versions that fit it.
call :say "Trying again with the newest versions that fit this Python..."
"%VPY%" -m pip install --upgrade --disable-pip-version-check --no-input -r requirements.txt >"%PIPLOG%" 2>&1 <nul
set "PIPRC=%ERRORLEVEL%"
type "%PIPLOG%"
if "%PIPRC%"=="0" goto :pipok
call :pipcause
:pipfail
del "%PIPLOG%" >nul 2>nul
if "%PIPCAUSE%"=="python" echo.>"%REBUILD%"
echo Likely cause: %PIPCAUSE% - %PIPWHY%
exit /b 12
:pipok
del "%PIPLOG%" >nul 2>nul

call :say "Checking that the server starts..."
"%VPY%" connect_claude.py --check <nul
if errorlevel 1 exit /b 13
exit /b 0

rem Names the likely cause of a failed pip run from its output: a file a
rem running program holds, no network, or no packages for this Python.
rem PIPWHY is echoed unquoted, so it must never hold a > < | or &.
:pipcause
findstr /i /c:"WinError 5]" /c:"WinError 32]" /c:"being used by another process" /c:"Access is denied" "%PIPLOG%" >nul 2>nul
if errorlevel 1 goto :pipcause_net
set "PIPCAUSE=locked"
set "PIPWHY=A program is holding the server's files - usually Claude Desktop. Quit Claude Desktop from its tray icon (right-click it, then Quit), then try again."
exit /b 0
:pipcause_net
findstr /i /c:"NewConnectionError" /c:"getaddrinfo failed" /c:"Failed to establish a new connection" /c:"ConnectTimeoutError" /c:"ReadTimeoutError" /c:"Temporary failure in name resolution" /c:"No connection could be made" /c:"ProxyError" /c:"SSLError" /c:"Could not fetch URL" "%PIPLOG%" >nul 2>nul
if errorlevel 1 goto :pipcause_py
set "PIPCAUSE=network"
set "PIPWHY=The packages couldn't be downloaded. Check the internet connection, then try again."
exit /b 0
:pipcause_py
findstr /i /c:"No matching distribution found" /c:"Could not find a version that satisfies" /c:"requires a different Python" /c:"ResolutionImpossible" /c:"Failed to build" /c:"Failed building wheel" /c:"metadata-generation-failed" /c:"Microsoft Visual C++" "%PIPLOG%" >nul 2>nul
if errorlevel 1 goto :pipcause_other
set "PIPCAUSE=python"
set "PIPWHY=Python %PYVER% has no ready-made packages for the server yet. Install Python 3.12 (winget install Python.Python.3.12, or https://www.python.org/downloads/windows/), then try again."
exit /b 0
:pipcause_other
set "PIPCAUSE=other"
set "PIPWHY=The details are in the log."
exit /b 0

rem Picks the first Python 3.10+ it finds: the one winget just installed;
rem the py launcher's 3.12, 3.13, 3.14, 3.11 (a brand-new Python may have
rem no ready-made packages yet) - the launcher from PATH or from where its
rem installers put it; the folders the python.org installers and the Python
rem install manager put them in (a window opened before the install has the
rem old PATH); then "python", then any "py -3". The Microsoft Store stub
rem answers to "python" but fails the version test.
:findpy
set "PY="
if defined PYHINT if exist "%PYHINT%" call :trypy "%PYHINT%"
if defined PY exit /b 0
set "PYL="
where py >nul 2>nul
if not errorlevel 1 set "PYL=py"
if not defined PYL if exist "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" set PYL="%LOCALAPPDATA%\Programs\Python\Launcher\py.exe"
if not defined PYL if exist "%SystemRoot%\py.exe" set PYL="%SystemRoot%\py.exe"
if not defined PYL goto :findpy_dirs
for %%V in (3.12 3.13 3.14 3.11) do if not defined PY call :trypy %PYL% -%%V
if defined PY exit /b 0
:findpy_dirs
for %%V in (312 313 314 311) do if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" call :trypy "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if defined PY exit /b 0
for %%V in (312 313 314 311) do if not defined PY if exist "%ProgramFiles%\Python%%V\python.exe" call :trypy "%ProgramFiles%\Python%%V\python.exe"
if defined PY exit /b 0
for %%V in (3.12 3.13 3.14 3.11) do if not defined PY if exist "%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe" call :trypy "%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe"
if defined PY exit /b 0
call :trypy python
if defined PY exit /b 0
if defined PYL call :trypy %PYL% -3
exit /b 0

:trypy
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" <nul >nul 2>nul
if errorlevel 1 exit /b 0
rem No quotes around the assignment: a quoted path keeps its own quotes.
set PY=%*
exit /b 0

:say
echo %~1
if not defined QUIET >con echo  %~1
exit /b 0
