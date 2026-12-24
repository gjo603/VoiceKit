#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; ============================================================
;  lib\BodyErrorNotice.ahk — the timed notice a hotkey body leaves when an
;  uncaught error ends it (lib\_Common.ahk VkBodyErrorEnd, 2026-10-14), and
;  the final message a run ends with (VkFinish, 2026-12-23).
;
;      AutoHotkey64.exe BodyErrorNotice.ahk <text file> [<out file>] [<options>] [<base>]
;
;  The text file (UTF-8, deleted here) holds the title on its first line
;  and the message after it. The body starts this from inside a window
;  hook and ends a moment later, so the notice can't be the body's own
;  dialog: it lives here, in a process of its own, always on top, and
;  closes itself after 30 s so it never waits on anyone.
;
;  <options> (VkFinish): the MsgBox options to use instead of the error
;  notice's "Iconx 262144 T30" ("" = those). <base> (VkFinish in a body):
;  while the box is up, %TEMP%\voicekit-notice-<base>.pid holds
;  '<pid>|<title>' (UTF-8), so the body's next press can close this box
;  (VkNoticeClose); the file goes when the box does, if it is still ours.
;  Measured 2026-12-23: a box shown here stays up, visible and topmost after
;  the process that started this one has exited, and WinClose ends it
;  (and this process) in about 0.2 s.
;
;  <out file> (tests only): append the text there instead of showing it —
;  title, message, and an "options: <options>" line when options were given.
;  Deliberately standalone — no lib\_Common.ahk, nothing that can error.
; ============================================================
if (A_Args.Length < 1)
    ExitApp(1)
noticeTxt := ""
try noticeTxt := FileRead(A_Args[1], "UTF-8")
try FileDelete(A_Args[1])
if (noticeTxt = "")
    ExitApp(1)
nl := InStr(noticeTxt, "`n")
noticeTitle := nl ? SubStr(noticeTxt, 1, nl - 1) : "VoiceKit"
noticeMsg := nl ? SubStr(noticeTxt, nl + 1) : noticeTxt
noticeOpts := (A_Args.Length >= 3) ? A_Args[3] : ""
if (A_Args.Length >= 2 && A_Args[2] != "") {
    try FileAppend(noticeTitle "`n" noticeMsg "`n" (noticeOpts != "" ? "options: " noticeOpts "`n" : ""),
        A_Args[2], "UTF-8")
    ExitApp(0)
}
noticePid := ""
if (A_Args.Length >= 4 && A_Args[4] != "") {
    noticePid := A_Temp "\voicekit-notice-" RegExReplace(A_Args[4], "[^\w\-]") ".pid"
    try {
        noticeH := FileOpen(noticePid, "w", "UTF-8")
        noticeH.Write(DllCall("GetCurrentProcessId", "UInt") "|" noticeTitle)
        noticeH.Close()
    }
}
MsgBox(noticeMsg, noticeTitle, noticeOpts != "" ? noticeOpts : "Iconx 262144 T30")    ; 262144 = always-on-top
if (noticePid != "") {
    noticeHeld := ""
    try noticeHeld := FileRead(noticePid, "UTF-8")
    if (InStr(noticeHeld, DllCall("GetCurrentProcessId", "UInt") "|") = 1)
        try FileDelete(noticePid)
}
ExitApp(0)
