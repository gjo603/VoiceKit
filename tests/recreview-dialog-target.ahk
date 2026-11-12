#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; ============================================================
;  Child process for tests\recreview-selftest.ahk: shows the REAL
;  "Recording Finished" dialog (lib\RecReview.ahk) over a throwaway
;  always-on-top owner window, once per case below, and writes what
;  each one returned to the file named by its first argument. The
;  suite drives every dialog from outside, by control handle, pinned to
;  this process's PID.
;
;  Named *-target.ahk so the runner never executes it. ASCII only.
;  Fixture values are made up (Smith, James, Zebra Holdings).
; ============================================================
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\..\lib\RecReview.ahk"

global outFile := A_Args.Length ? A_Args[1] : A_Temp "\recreview-dialog-target.out"

; A real error must not become an AutoHotkey dialog (or a line in the
; tree's logs): note it for the suite and leave.
OnError(LogUncaughtError, 0)
OnError(ChildError)
ChildError(e, mode) {
    try FileAppend("ERROR|" e.Message " (line " e.Line ")`n", outFile, "UTF-8")
    ExitApp(9)
}
SetTimer(() => ExitApp(8), -110000)          ; never outlive the suite

Out(line) {
    loop 20 {
        try {
            FileAppend(line "`n", outFile, "UTF-8")
            return
        }
        Sleep(50)
    }
}

; Steps as one line: fields joined by Chr(31), steps by Chr(30).
Ser(steps) {
    s := ""
    for i, st in steps {
        f := ""
        loop 4
            f .= (A_Index > 1 ? Chr(31) : "") (st.Has(A_Index) ? st[A_Index] : "")
        s .= (i > 1 ? Chr(30) : "") f
    }
    return s
}

Join(arr, sep := ";") {
    s := ""
    for i, v in arr
        s .= (i > 1 ? sep : "") v
    return s
}

owner := Gui("+AlwaysOnTop", "VK RecReview Owner " DllCall("GetCurrentProcessId"))
owner.Show("x0 y0 w240 h60 NoActivate")
ownerHwnd := owner.Hwnd

CheckName(name) => name = "Taken Flow" ? "A workflow called Taken Flow already exists." : ""
BrokenCheck(name) {                 ; a name check with a bug in it
    throw Error("boom")
}

T := "20261110"
main := [["focus", "Tax App", "", ""]
    , ["text", "Smith, John", "", ""]
    , ["keys", "{Tab}", "", ""]
    , ["text", "11/10/2026", "", ""]
    , ["fill", "Portal", "Amount", "1,250.00"]
    , ["renamefile", "{{Download}}", "2026-11-10 Smith W-2", ""]
    , ["movefile", "{{Download}}", "C:\Clients\Smith", ""]]
mainRaw := [["wait", "300", "", ""]]
for s in main
    mainRaw.Push(s)
many := [["text", "Alpha Bravo Charlie Delta Echo Foxtrot Golf", "", ""]
    , ["text", "Hotel India Juliet Kilo Lima Mike November", "", ""]
    , ["text", "Oscar Papa Quebec Romeo Sierra Tango Uniform", "", ""]]
names3 := [["text", "John", "", ""], ["keys", "{Tab}", "", ""], ["text", "Smith", "", ""]
    , ["keys", "{Tab}", "", ""], ["text", "John Smith", "", ""], ["click", "ahk_exe chrome.exe", "Smith, John", ""]]
cases := [
    {tidy: main, raw: mainRaw, summary: "Tidied up: 1 pause at the start or end."
        , needName: true, nameHint: "", taken: [], today: T, validateName: CheckName},
    {tidy: [["text", "James", "", ""], ["text", "Zebra Holdings Ltd", "", ""]]
        , raw: [["text", "James", "", ""], ["text", "Zebra Holdings Ltd", "", ""]]
        , summary: "", needName: false, today: T},
    {tidy: [["text", "2026-11-10", "", ""]], raw: [["text", "2026-11-10", "", ""]]
        , summary: "", needName: false, today: T},
    {tidy: [["text", "2026-11-10", "", ""]], raw: [["text", "2026-11-10", "", ""]]
        , summary: "", needName: false, today: T},
    {tidy: [["text", "Smith", "", ""]]
        , raw: [["focus", "Tax App", "", ""], ["text", "Smith", "", ""], ["wait", "2000", "", ""]]
        , summary: "Tidied up: 1 pause at the start or end.", needName: false, today: T},
    {tidy: [["focus", "Tax App", "", ""], ["keys", "{Enter}", "", ""]]
        , raw: [["focus", "Tax App", "", ""], ["keys", "{Enter}", "", ""]]
        , summary: "", needName: false, today: T},
    {tidy: many, raw: many, summary: "Tidied up: 2 window switches you only passed through, "
        . "3 Alt+Tab or Windows-key presses, 1 typing correction, 2 split pieces of typing joined "
        . "and 2 pauses at the start or end.", needName: true, nameHint: "Morning Run", today: T},
    {tidy: names3, raw: names3, summary: "", needName: false, today: T},
    {tidy: [["text", "Smith", "", ""], ["text", "James", "", ""]], raw: [["text", "Smith", "", ""], ["text", "James", "", ""]]
        , summary: "", needName: true, today: T, validateName: BrokenCheck},
    {tidy: many, raw: many, summary: "Tidied up: 1 pause at the start or end."
        , notes: ["Saw a download - added a Wait for a new file step."
            , "Your renaming and moving of it in File Explorer became file steps (3 File Explorer steps left out)."
            , "Anything else you did in File Explorer at that point was left out too - add it back by hand if you need it."]
        , needName: true, nameHint: "", taken: ["Download", "Client"], defined: ["Download"], today: T},
    {tidy: [["text", "James", "", ""], ["keys", "{Enter}", "", ""]], raw: [["text", "James", "", ""], ["keys", "{Enter}", "", ""]]
        , summary: "", notes: ["James was typed into a box.", "   ", 42], rawOnly: true, needName: false, today: T}]

for k, opts in cases {
    r := RecReviewDialog(ownerHwnd, opts)
    Out("RESULT|" k "|" r.action "|" (r.keptRaw ? 1 : 0) "|" r.name "|" Join(r.inputs) "|" Ser(r.steps))
}
Out("DONE")
ExitApp(0)
