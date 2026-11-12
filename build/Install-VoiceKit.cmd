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
