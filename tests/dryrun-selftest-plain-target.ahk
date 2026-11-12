#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; The script tests\dryrun-selftest.ahk runs UNDER lib\TestShim.ahk or
; lib\DryRunShim.ahk (/include): a hand-written macro that does NOT load the
; workflow engine. Its records must be exactly what they always were -- the
; word in A_Args[1] in every text field, nothing hidden -- so the suite
; compares the shim's log with fixed text, byte for byte. Named
; *-target.ahk so the runner never runs it on its own.
word := A_Args[1]

; Never run bare: without a shim the popups below would show.
logFn := ""
try logFn := %"_VkTestLog"%
if !(logFn is Func)
    ExitApp(1)
dry := false
try dry := (%"_VkDryRunNote"% is Func)
if dry
    for n in ["SendText", "Send"]
        if %n%.IsBuiltIn
            ExitApp(1)

MsgBox("Zebra Holdings " word, "Smith " word)
TrayTip("Tray " word, "James")
if dry {
    SendText("typed " word)
    Send("{Text}" word)
}
logFn(Map("kind", "input", "fn", "Send", "keys", "^v", "clipboard", "clip " word))
ExitApp(0)
