#Requires AutoHotkey v2.0
#SingleInstance Off
; lib\AI.ahk's window rule: which windows an AI feature may copy from or type
; into. AIRefusedWindow is pure (class + process name), so every listed shell
; class is checked without creating such a window; AIUsableTargetWin is
; checked against windows that already exist (this script's own, the
; taskbar) by reading only. No network, no key, no settings file is touched.
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\AI.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("ai-selftest")

shell := ["Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "NotifyIconOverflowWindow"
    , "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow", "XamlExplorerHostIslandWindow_WASDK"
    , "AutoHotkeyGUI"]
for cls in shell
    Check("refused class: " cls, AIRefusedWindow(cls, "explorer.exe") = true)
Check("an empty class is refused", AIRefusedWindow("", "notepad.exe") = true)
for exe in ["VoiceAccess.exe", "TextInputHost.exe", "SearchHost.exe", "StartMenuExperienceHost.exe"
    , "ShellExperienceHost.exe", "searchhost.EXE"]
    Check("refused process: " exe, AIRefusedWindow("SomeAppClass", exe) = true)
for pair in [["Notepad", "notepad.exe"], ["Chrome_WidgetWin_1", "chrome.exe"], ["XLMAIN", "EXCEL.EXE"]
    , ["CabinetWClass", "explorer.exe"]]
    Check("an ordinary window is allowed: " pair[1], AIRefusedWindow(pair[1], pair[2]) = false)
; Near misses of a listed class are not refused (the pattern is anchored).
Check("a class that only starts like a listed one is allowed", AIRefusedWindow("Shell_TrayWndX", "app.exe") = false)
Check("a process that only ends like a listed one is allowed", AIRefusedWindow("App", "MySearchHost.exe") = false)

Check("AIUsableTargetWin(0) is 0", AIUsableTargetWin(0) = 0)
g := Gui(, "VK ai selftest " A_TickCount)
g.AddText(, "x")
g.Show("x40 y40 NoActivate")
Check("this script's own window is refused", AIUsableTargetWin(g.Hwnd) = 0)
g.Destroy()
if (tray := WinExist("ahk_class Shell_TrayWnd"))
    Check("the taskbar is refused", AIUsableTargetWin(tray) = 0)
Check("a window that is gone is refused", AIUsableTargetWin(0x7FFFFFF0) = 0)
TestEnd()
