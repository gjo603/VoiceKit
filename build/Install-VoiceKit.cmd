@echo off
setlocal enableextensions
rem ============================================================
rem  VoiceKit installer (ships INSIDE VoiceKit-Setup.zip).
rem  Copies VoiceKit to a permanent per-user folder and starts it.
rem  Self-contained: the bundled AutoHotkey64.exe means nothing
rem  needs to be preinstalled (no winget, no admin).
rem
rem  Advanced/testing env vars:
rem    VK_TARGET   install somewhere other than the default
rem    VK_NOLAUNCH install without starting VoiceKit
rem ============================================================
set "SRC=%~dp0"
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"
if defined VK_TARGET (set "TARGET=%VK_TARGET%") else set "TARGET=%LOCALAPPDATA%\Programs\VoiceKit"
rem Pass the path to PowerShell via the environment (not interpolated into the
rem script text) so a target containing a space OR an apostrophe (C:\Users\O'Brien)
rem can't break the quoting and silently no-op the hardening below.
set "VK_T=%TARGET%"

echo.
echo   VoiceKit installer
echo   From: %SRC%
echo   To:   %TARGET%
echo.

rem Release ONLY VoiceKit's own interpreter (the master, any running loop, and
rem Workflow Studio all run from %TARGET%\AutoHotkey64.exe) so unrelated
rem AutoHotkey scripts the user runs are left alone. A blanket
rem "taskkill /im AutoHotkey64.exe" would kill those too.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Process -Name AutoHotkey64 -ErrorAction SilentlyContinue | Where-Object { try { $_.Path -like ($env:VK_T + '\*') } catch { $false } } | Stop-Process -Force -ErrorAction SilentlyContinue" >nul 2>&1

if not exist "%TARGET%" mkdir "%TARGET%" 2>nul
rem VoiceKit's editable tools (Split Pages, Sort Files) are scripts the user
rem may have changed, and the copy below replaces them with the shipped
rem version. So when the installed copy differs from the shipped one, it is
rem kept first as the tool's previous version - for Sort Files that is
rem logs\macro-backups\SortFiles.prev.ahk, the file read_macro_source
rem (previous=True) shows - and an edited tool, or the user's own macro of
rem that name, can be put back. If that copy fails, nothing is installed.
set "KEEPFAIL="
for %%N in (SplitPages SortFiles) do if exist "%TARGET%\macros\%%N.ahk" if exist "%SRC%\macros\%%N.ahk" (
    fc /b "%SRC%\macros\%%N.ahk" "%TARGET%\macros\%%N.ahk" >nul 2>&1 || (
        if not exist "%TARGET%\logs\macro-backups" mkdir "%TARGET%\logs\macro-backups" 2>nul
        copy /y "%TARGET%\macros\%%N.ahk" "%TARGET%\logs\macro-backups\%%N.prev.ahk" >nul 2>&1 || set "KEEPFAIL=1"
    )
)
if defined KEEPFAIL goto :keepfail

rem Whether this upgrade changes the Claude connection's own code (the
rem server a running Claude Desktop has loaded), for the restart advice below.
set "MCPNEW="
if exist "%TARGET%\mcp\.venv\Scripts\python.exe" for %%F in ("%SRC%\mcp\*.py") do fc /b "%%~fF" "%TARGET%\mcp\%%~nxF" >nul 2>&1 || set "MCPNEW=1"

rem Additive copy (keeps any automations the user already made); never copies
rem this installer or the legacy Setup.bat into the install.
rem USER STATE: the snippet file, the hotkey include manifest and the
rem bridge-key registry are the user's own. The package ships only their
rem defaults (*.default.*); VoiceKit makes the live copies on first start
rem and adds any line a newer version ships (SeedUserFiles in _Common.ahk),
rem so an upgrade gets new shipped hotkeys without losing a snippet or a
rem registration. The live names are still excluded here (a package built
rem from an older tree carried them), and this copy never purges: no /MIR,
rem no /PURGE, so nothing the user made is ever removed.
set "XFILES="Install-VoiceKit.cmd" "Setup.bat" "Snippets.ahk" "_index.ahk" "bridge-map.txt""
robocopy "%SRC%" "%TARGET%" /E /XF %XFILES% /NFL /NDL /NJH /NJS /NP >nul
set "RC=%ERRORLEVEL%"
if %RC% GEQ 8 goto :copyfail
if not exist "%TARGET%\VoiceKit.ahk" goto :missing
if not exist "%TARGET%\VoiceKitLauncher.ahk" goto :missing
if not exist "%TARGET%\AutoHotkey64.exe" goto :missing

rem Strip Mark-of-the-Web. If the zip was emailed / downloaded, every extracted
rem file (including the unsigned bundled exe) carries an internet-zone tag; the
rem first launch and every voice-launched macro would then trip a Windows
rem security-warning prompt. Unblock-File clears it before anything runs.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-ChildItem -LiteralPath $env:VK_T -Recurse -File | Unblock-File" >nul 2>&1

rem List VoiceKit under Settings > Apps > Installed apps, so it can be removed
rem the way every other program is (per-user key: no admin). Skipped for a
rem VK_TARGET install, which is a test copy and must not claim the entry.
if defined VK_TARGET goto :registered
set "VK_VER="
if exist "%TARGET%\VERSION" set /p VK_VER=<"%TARGET%\VERSION"
if not defined VK_VER set "VK_VER=0.0.0"
set "UKEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceKit"
reg add "%UKEY%" /v DisplayName /d "VoiceKit" /f >nul 2>&1
reg add "%UKEY%" /v DisplayVersion /d "%VK_VER%" /f >nul 2>&1
reg add "%UKEY%" /v Publisher /d "VoiceKit" /f >nul 2>&1
reg add "%UKEY%" /v InstallLocation /d "%TARGET%" /f >nul 2>&1
reg add "%UKEY%" /v DisplayIcon /d "%TARGET%\AutoHotkey64.exe" /f >nul 2>&1
reg add "%UKEY%" /v UninstallString /d "\"%TARGET%\Uninstall.bat\"" /f >nul 2>&1
reg add "%UKEY%" /v NoModify /t REG_DWORD /d 1 /f >nul 2>&1
reg add "%UKEY%" /v NoRepair /t REG_DWORD /d 1 /f >nul 2>&1
:registered

rem The Claude connection (mcp\.venv, made by Setup-MCP.bat) has its own
rem Python packages and is never shipped. When this copy already has one,
rem the upgraded server may need newer packages, so bring them to the
rem tested set with Setup-MCP.bat's own pip line, and when that fails (no
rem ready-made package of a pinned version for this Python), once more
rem without the pins, as Setup-MCP.bat does. Logged and never fatal:
rem VoiceKit itself doesn't use them. It takes Setup-MCP.bat's lock, so it
rem never runs while a setup of this copy is changing the same packages.
if not exist "%TARGET%\mcp\.venv\Scripts\python.exe" goto :mcpdone
if not exist "%TARGET%\logs" mkdir "%TARGET%\logs" 2>nul
set "MLOG=%TARGET%\logs\mcp-setup.log"
rem The lock and its two PowerShell lines are Setup-MCP.bat's (:takelock):
rem a lock whose setup has ended is taken over, a live one never is.
set "LOCK=%TARGET%\logs\mcp-setup.lock"
mkdir "%LOCK%" >nul 2>nul
if not errorlevel 1 goto :mcpownlock
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l = $env:LOCK; if (-not (Test-Path -LiteralPath $l)) { exit 0 }; $t = $null; try { $t = [IO.File]::ReadAllText((Join-Path $l 'owner')) } catch { }; $live = $true; if ($t) { $w = $t.Trim() -split ' '; try { $p = Get-Process -Id ([int]$w[0]) -ErrorAction Stop; try { $live = ($p.StartTime.ToUniversalTime().Ticks -eq [long]$w[1]) } catch { } } catch { $live = $false } } else { try { $live = ((Get-Date) - (Get-Item -LiteralPath $l).LastWriteTime).TotalMinutes -lt 25 } catch { $live = $false } }; if ($live) { exit 1 }; try { $c = (Get-Item -LiteralPath $l).CreationTimeUtc.Ticks; $g = $l + '.stale-' + $PID; Rename-Item -LiteralPath $l -NewName (Split-Path $g -Leaf) -ErrorAction Stop } catch { exit 1 }; if ((Get-Item -LiteralPath $g).CreationTimeUtc.Ticks -ne $c) { try { Rename-Item -LiteralPath $g -NewName (Split-Path $l -Leaf) -ErrorAction Stop } catch { }; exit 1 }; Remove-Item -LiteralPath $g -Recurse -Force -ErrorAction SilentlyContinue; exit 0" >nul 2>nul
if errorlevel 1 goto :mcpbusy
mkdir "%LOCK%" >nul 2>nul
if errorlevel 1 goto :mcpbusy
:mcpownlock
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $o = (Get-CimInstance Win32_Process -Filter ('ProcessId=' + $PID)).ParentProcessId; $s = (Get-Process -Id $o).StartTime.ToUniversalTime().Ticks; [IO.File]::WriteAllText((Join-Path $env:LOCK 'owner'), ([string]$o + ' ' + $s)) } catch { }" >nul 2>nul
echo   Updating the Claude connection...
pushd "%TARGET%\mcp"
"%TARGET%\mcp\.venv\Scripts\python.exe" -m pip install --upgrade --disable-pip-version-check --no-input -r requirements.txt -c constraints.txt >"%MLOG%" 2>&1 <nul
set "PIPRC=%ERRORLEVEL%"
if "%PIPRC%"=="0" goto :mcppip
findstr /i /c:"WinError 5]" /c:"WinError 32]" /c:"being used by another process" /c:"Access is denied" "%MLOG%" >nul 2>nul
if not errorlevel 1 goto :mcppip
echo The tested versions couldn't be installed - trying again without constraints.txt.>>"%MLOG%"
"%TARGET%\mcp\.venv\Scripts\python.exe" -m pip install --upgrade --disable-pip-version-check --no-input -r requirements.txt >>"%MLOG%" 2>&1 <nul
set "PIPRC=%ERRORLEVEL%"
:mcppip
rem Claude Desktop needs a restart only when it is running VoiceKit's
rem server from this copy (a running server keeps the old code and packages).
set "DRESTART="
if not "%PIPRC%"=="0" goto :mcpstatus_done
rem Exit 0 = Claude Desktop is connected to this copy and running.
"%TARGET%\mcp\.venv\Scripts\python.exe" connect_claude.py --status --needs-restart >nul 2>nul <nul
if not errorlevel 1 set "DRESTART=1"
:mcpstatus_done
popd
rmdir /s /q "%LOCK%" >nul 2>nul
if "%PIPRC%"=="0" goto :mcpok
findstr /i /c:"WinError 5]" /c:"WinError 32]" /c:"being used by another process" /c:"Access is denied" "%MLOG%" >nul 2>nul
if errorlevel 1 goto :mcpfail
echo   The Claude connection couldn't be updated: Claude Desktop (or another
echo   program) is holding its files. Quit Claude Desktop from its tray icon,
echo   then open VoiceKit and click Connect Claude to finish the update.
goto :mcpdone
:mcpfail
echo   The Claude connection couldn't be updated (the details are in
echo   logs\mcp-setup.log). Open VoiceKit and click Connect Claude to repair it.
goto :mcpdone
:mcpbusy
echo   The Claude connection is being set up right now, so it wasn't updated.
echo   When that is done, open VoiceKit and click Connect Claude.
goto :mcpdone
:mcpok
set "PKGNEW="
findstr /c:"Successfully installed" "%MLOG%" >nul 2>nul
if not errorlevel 1 set "PKGNEW=1"
if defined PKGNEW echo   Updated the Claude connection's packages.
if not defined PKGNEW if not defined MCPNEW goto :mcpdone
if defined DRESTART echo   Restart Claude Desktop (quit it from its tray icon, then open it) to load the updated VoiceKit tools.
:mcpdone

if defined VK_NOLAUNCH goto :nolaunch

rem Start through the launcher, never VoiceKit.ahk directly: it load-checks
rem first and parks any module that won't compile, so a bad module can't
rem leave the machine with no hotkeys and no snippets at all.
echo   Starting VoiceKit...
start "" "%TARGET%\AutoHotkey64.exe" "%TARGET%\VoiceKitLauncher.ahk"
echo.
echo   Done. A welcome window is opening - it walks you through the rest.
echo   No voice yet? Double-click the green "H" icon near the clock.
echo.
echo   To let Claude build and run automations for you: open VoiceKit
echo   (say "open voice kit") and click Connect Claude.
echo.
exit /b 0

:nolaunch
echo   Installed. Launch skipped because VK_NOLAUNCH is set.
exit /b 0

:copyfail
echo   Install FAILED while copying files.
pause
exit /b 1

:keepfail
echo   Install FAILED: your copy of a VoiceKit tool you may have changed
echo   could not be saved to logs\macro-backups, so nothing was replaced.
pause
exit /b 1

:missing
echo   Install FAILED: expected files are missing after the copy.
pause
exit /b 1
