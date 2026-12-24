#Requires AutoHotkey v2.0
#SingleInstance Force
#NoTrayIcon
; ============================================================
;  Target for tests\claudeconnect-selftest.ahk: shows the REAL
;  Connect Claude dialog (lib\ClaudeConnect.ahk) in its own process,
;  pointed at fixtures by the VOICEKIT_CONNECT_* variables the suite
;  sets before launching it. Publishes to claudeconnect-selftest.state:
;    dialog=open|closed   whether ClaudeConnectDialog has returned
;    errors=N             uncaught errors (each noted, never a dialog)
;    last=<message>       the last one's message
;    note=, result=       the note and result areas: lines of text,
;                         lines that fit, scroll bar shown (1/0),
;                         text length -- measured here, in the
;                         dialog's own process (ClaudeConnectBoxFit)
;  Stays alive after the dialog closes (a background program may still
;  be finishing) until the suite drops the .stop file. ASCII only.
; ============================================================
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\ClaudeConnect.ahk"
#Include "%A_ScriptDir%\_target.ahk"

Persistent()
ccErrors := 0
ccLast := ""
ccOpen := true
OnError(CcNoteError)
CcNoteError(e, mode) {
    global ccErrors, ccLast
    ccErrors += 1
    ccLast := StrReplace(StrReplace(e.Message, "`r", " "), "`n", " ")
    return 1                    ; noted: no error dialog
}
; "lines,visible,scroll,length" of one of the dialog's read-only Edits
; (Edit1 = the note, Edit4 = the result), or "" when it isn't there.
CcBox(nn) {
    try {
        w := WinExist("Connect Claude ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId", "uint"))
        if !w
            return ""
        h := ControlGetHwnd(nn, "ahk_id " w)
        fit := ClaudeConnectBoxFit(h)
        scroll := (DllCall("GetWindowLongPtrW", "ptr", h, "int", -16, "ptr") & 0x200000) ? 1 : 0   ; WS_VSCROLL
        return fit.lines "," fit.visible "," scroll "," StrLen(ControlGetText(h))
    }
    return ""
}
TargetServe("claudeconnect-selftest"
    , () => "dialog=" (ccOpen ? "open" : "closed") "`nerrors=" ccErrors "`nlast=" ccLast
        . "`nnote=" CcBox("Edit1") "`nresult=" CcBox("Edit4") "`n")
ClaudeConnectDialog(0)
ccOpen := false
