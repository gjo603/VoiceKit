#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for New Automation's Record My Steps and Rename Selected
;  Files cards, the chooser that offers them, and the home window's
;  "About:" line for VoiceKit's own editable tools.
;
;  macros\NewAutomation.ahk and macros\VoiceKitHome.ahk can't be launched
;  (#SingleInstance Force would replace the user's open window, and they
;  write to the real Start Menu and workflows), so the functions under
;  test are LIFTED out of their source into throwaway child scripts in
;  %TEMP% -- the way studio-steps-selftest lifts StepDialog -- with the
;  driver code at the end of THIS file. Every child includes its own copy
;  of lib\ (so an error it logs stays in %TEMP%), points VoiceMacrosDir()
;  at a sandbox Start Menu and writes into a sandbox VoiceKit root. This
;  suite drives the child's dialogs from outside, pinned to the child's
;  PID: control captions, WM_SETTEXT into the boxes, WM_COMMAND for button
;  presses (no real mouse or keyboard), EM_GETSEL / EM_SETSEL for the
;  caret, and the owned MsgBox texts.
;
;  1. pure helpers in a child: the insert rule, the example line, the
;     "You'll say" line, the closing note, MacroDetail; NewWorkflowFiles
;     refusing every pattern that could break the steps file.
;  2. the Record My Steps card runs macros\RecordMySteps.ahk through its
;     seam (a fixture stands in for it; the Studio is never started).
;  3. the chooser's switch wires choices 2 and 7; the chooser shows seven
;     cards in order, unclipped, and fits a 1080-pixel-high screen at 150%.
;  4. the Rename card: caret, buttons, Add a Question, example line,
;     You'll say, every refusal (nothing written), Create into the sandbox
;     (the engine loads the result and lists its inputs), the closing note
;     with and without questions, and a stub that fails its load check
;     leaving no file behind.
;
;  ASCII only: the em-dash, curly quotes and check mark are built with Chr().
; ============================================================
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("newautomation-cards-selftest")
SetTitleMatchMode(2)
dash := Chr(0x2014)
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-cards-selftest-" myPid
try DirDelete(fx, true)
src := WfRootDir()
childLib := fx "\child\lib"
root := fx "\root"
sm := fx "\startmenu"
for d in [childLib, root "\lib", root "\macros", root "\workflows", root "\logs", sm]
    DirCreate(d)
Loop Files src "\lib\*.ahk" {
    FileCopy(A_LoopFileFullPath, childLib "\" A_LoopFileName)
    FileCopy(A_LoopFileFullPath, root "\lib\" A_LoopFileName)
}
childPid := 0
OnExit(KillChild)
KillChild(*) {          ; returns 0: a non-zero OnExit return would veto the exit
    global childPid
    if (childPid && ProcessExist(childPid))
        ProcessClose(childPid)
    return 0
}
; A check that throws (a dialog the child closed too early, say) ends the
; run with a verdict instead of AutoHotkey's error dialog and a timeout.
OnError(Unexpected)
Unexpected(e, mode) {
    global fx
    Check("no unexpected error: " e.Message " (line " e.Line ")", false)
    KillChild()
    try DirDelete(fx, true)
    TestEnd()
}

; ---------- lifting ------------------------------------------------------
Lift(file, names) {
    txt := FileRead(file, "UTF-8"), out := ""
    for fn in names {
        if RegExMatch(txt, "ms)^" fn "\(.*?^\}", &m)
            out .= m[0] "`n`n"
        else
            Check("lift: found " fn " in " file, false)
    }
    return out
}
na := src "\macros\NewAutomation.ahk"
lifted := Lift(na, ["NewRecordMySteps", "NewRenameFiles", "RenameGetSel", "RenameInsert", "RenamePatternProblem", "RenameExample"
    , "RenameSayLine", "RenameDoneNote", "RenameQuestionDialog", "NewWorkflowFiles", "ValidNewName"
    , "DoneDialog", "ChooseType"]) . Lift(src "\macros\VoiceKitHome.ahk", ["MacroDetail"])
me := FileRead(A_ScriptFullPath, "UTF-8")
driver := RegExMatch(me, "s)CHILD-BEGIN\R(.*?)\R;\s*CHILD-END", &m) ? m[1] : ""
Check("lift: found the child driver at the end of this file", driver != "")
probe := fx "\cards-probe.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' childLib '\_Common.ahk"' "`n"
    . '#Include "' childLib '\Theme.ahk"' "`n"
    . '#Include "' childLib '\Workflow.ahk"' "`n"
    . lifted . driver "`n", probe, "UTF-8")

; The chooser's switch, lifted on its own and run with recording stand-ins.
sw := RegExMatch(FileRead(na, "UTF-8"), "ms)^switch choice \{.*?^\}", &m) ? m[0] : ""
Check("lift: found the chooser's switch", sw != "")
swProbe := fx "\switch-probe.ahk"
swOut := fx "\switch.out"
stubs := ""
for fn in ["NewOpenSomething", "NewRecordMySteps", "NewSnippet", "NewAIAction", "NewAIDraft", "NewHotkeyModule", "NewRenameFiles"]
    stubs .= fn "(r) {`n    FileAppend(choice `":" fn "``n`", `"" swOut "`", `"UTF-8`")`n}`n"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`nroot := `"R`"`n" stubs
    . "for choice in [1, 2, 3, 4, 5, 6, 7] {`n" sw "`n}`nExitApp`n", swProbe, "UTF-8")

; ---------- child plumbing ----------------------------------------------
; Start the probe in `mode`; its lines go to fx\<mode>.out.
StartChild(mode, rootArg := "") {
    global childPid, probe, fx, root, sm, src
    out := fx "\" mode ".out"
    try FileDelete(out)
    KillChild()
    Run('"' A_AhkPath '" /ErrorStdOut /include "' src '\lib\ValidateWarnings.ahk" "' probe '" ' mode
        . ' "' out '" "' (rootArg != "" ? rootArg : root) '" "' sm '" "' src '"', fx, "Hide", &childPid)
    return out
}
Lines(out) {
    txt := ""
    try txt := FileRead(out, "UTF-8")
    return StrSplit(RTrim(StrReplace(txt, "`r"), "`n"), "`n")
}
; The first line of `out` starting with prefix (or an ERROR line), waiting.
Line(out, prefix, timeoutMs := 8000) {
    start := A_TickCount
    loop {
        for ln in Lines(out)
            if (InStr(ln, prefix) = 1 || InStr(ln, "ERROR|") = 1)
                return ln
        if (A_TickCount - start > timeoutMs)
            return ""
        Sleep(100)
    }
}
Val(out, key) {
    ln := Line(out, key "|", 4000)
    return (InStr(ln, key "|") = 1) ? SubStr(ln, StrLen(key) + 2) : "<" ln ">"
}
WaitGone(timeoutMs := 8000) {
    global childPid
    start := A_TickCount
    while (childPid && ProcessExist(childPid) && A_TickCount - start < timeoutMs)
        Sleep(100)
    return !ProcessExist(childPid)
}
Dlg(title, timeoutS := 10) {
    global childPid
    return WinWait(title " ahk_class AutoHotkeyGUI ahk_pid " childPid, , timeoutS)
}
; The exact title (not "contains"): DoneDialog's "New Automation" is also
; part of the card's own title.
DlgExact(title, timeoutS := 10) {
    global childPid
    start := A_TickCount
    loop {
        for h in WinGetList("ahk_class AutoHotkeyGUI ahk_pid " childPid)
            if (WinGetTitle("ahk_id " h) == title)
                return h
        if (A_TickCount - start > timeoutS * 1000)
            return 0
        Sleep(100)
    }
}
Ctls(dlg) {
    out := []
    for h in WinGetControlsHwnd("ahk_id " dlg) {
        c := {h: h, cls: WinGetClass("ahk_id " h), text: "", vis: false}
        try c.text := ControlGetText(h)
        try c.vis := ControlGetVisible(h)
        out.Push(c)
    }
    return out
}
Shown(dlg, cls, text) {
    for c in Ctls(dlg)
        if (c.cls = cls && c.vis && c.text == text)
            return c.h
    return 0
}
StaticStarting(dlg, prefix) {
    for c in Ctls(dlg)
        if (c.cls = "Static" && InStr(c.text, prefix) = 1)
            return c.text
    return ""
}
Ed(dlg, n) {
    k := 0
    for c in Ctls(dlg)
        if (c.cls = "Edit" && ++k = n)
            return c.h
    return 0
}
; Every visible caption (Button and Static) differs from every other.
UniqueCaptions(dlg) {
    seen := Map(), dup := ""
    for c in Ctls(dlg)
        if ((c.cls = "Button" || c.cls = "Static") && c.vis && c.text != "") {
            if seen.Has(c.text)
                dup .= "[" c.text "] "
            seen[c.text] := 1
        }
    return dup
}
; A button press as the dialog sees one (WM_COMMAND / BN_CLICKED), posted
; so a dialog the handler opens can't block this suite. focusFirst: give
; the button the focus first, the way a real click would.
Press(dlg, caption, focusFirst := true) {
    h := Shown(dlg, "Button", caption)
    if !h
        return 0
    if focusFirst
        try ControlFocus(h)
    id := DllCall("GetDlgCtrlID", "ptr", h, "int")
    PostMessage(0x111, id, h, , "ahk_id " dlg)
    return h
}
TakeMsgBox(timeoutS := 5) {
    global childPid
    if !(mb := WinWait("ahk_class #32770 ahk_pid " childPid, , timeoutS))
        return ""
    txt := ""
    for c in Ctls(mb)
        if (c.cls = "Static" && c.text != "")
            txt .= (txt != "" ? "|" : "") StrReplace(c.text, "`r", "")
    WinClose("ahk_id " mb)
    WinWaitClose("ahk_id " mb, , 3)
    Sleep(150)
    return txt
}
NoMsgBox() {
    global childPid
    return !WinWait("ahk_class #32770 ahk_pid " childPid, , 1)
}
; EM_GETSEL's return value: low word start, high word end.
Sel(h) {
    r := SendMessage(0xB0, 0, 0, h)
    return (r & 0xFFFF) "," ((r >> 16) & 0xFFFF)
}
; The selection, waiting (up to timeoutMs) for `want`: the child sets the
; text first and the caret just after, so a read in between sees 0,0.
WaitSel(h, want, timeoutMs := 2000) {
    start := A_TickCount
    loop {
        got := Sel(h)
        if (got == want || A_TickCount - start > timeoutMs)
            return got
        Sleep(50)
    }
}
Focused(dlg) {
    f := 0
    try f := ControlGetFocus("ahk_id " dlg)
    return f
}
SetText(h, text) {
    ControlSetText(text, h)
    Sleep(200)
}
WaitText(h, want, timeoutMs := 2000) {
    start := A_TickCount
    loop {
        got := ""
        try got := ControlGetText(h)
        if (got == want || A_TickCount - start > timeoutMs)
            return got
        Sleep(50)
    }
}
WaitStatic(dlg, prefix, want, timeoutMs := 2000) {
    start := A_TickCount
    loop {
        got := StaticStarting(dlg, prefix)
        if (got == want || A_TickCount - start > timeoutMs)
            return got
        Sleep(50)
    }
}
; Ask the child to measure the window titled `title` (its own font, its
; own DC): one line per visible captioned Button/Static, CTL|cls|fits|text,
; then WIN|width|height. -> {bad: "captions that don't fit", h: height, n: count}
Measure(title) {
    global fx
    out := fx "\measure-" A_TickCount ".out"
    FileAppend(title "|" out, fx "\measure.req", "UTF-8")
    start := A_TickCount
    while !InStr(FileExist(out) ? FileRead(out, "UTF-8") : "", "END") && A_TickCount - start < 5000
        Sleep(100)
    r := {bad: "", h: 0, n: 0, style: Map(), lines: ""}
    for ln in Lines(out) {
        p := StrSplit(ln, "|")
        if (p[1] = "CTL") {
            r.n += 1
            if (p[3] != "1")
                r.bad .= "[" p[5] "] "
        } else if (p[1] = "WIN")
            r.h := Integer(p[3])
        else if (p[1] = "STYLE")
            r.style[p[2]] := p[3]
    }
    if !r.n
        r.bad := "nothing measured"
    return r
}
; Every file under the sandbox root (lib\ aside) and the sandbox Start
; Menu, with its size: what "nothing was written" is checked against.
Snap() {
    global root, sm
    s := ""
    for dir in [root, sm]
        Loop Files dir "\*", "FR" {
            if InStr(A_LoopFileFullPath, root "\lib\") = 1
                continue
            s .= A_LoopFileFullPath "=" A_LoopFileSize "`n"
        }
    return s
}
Today(fmt) => FormatTime(A_Now, fmt)
Jn(list, sep := "|") {
    s := ""
    for v in list
        s .= (A_Index > 1 ? sep : "") v
    return s
}
; The lines of snapshot `after` that `before` doesn't have.
Added(before, after) {
    have := Map(), out := []
    for ln in StrSplit(before, "`n")
        have[ln] := 1
    for ln in StrSplit(after, "`n")
        if (ln != "" && !have.Has(ln))
            out.Push(ln)
    return out
}

; ---------- 1. pure helpers ------------------------------------------------
macFx := fx "\macros-fx"
DirCreate(macFx)
FileAppend("; ===`n;  Tool`n; About: does one plain thing`n; ===`nx := 1`n", macFx "\About.ahk", "UTF-8")
FileAppend("; just a macro`nx := 1`n", macFx "\Plain.ahk", "UTF-8")
FileAppend(";  Opens:  notepad.exe`nRun(`"notepad.exe`")`n", macFx "\Opener.ahk", "UTF-8")
FileAppend(";  Opens:  calc.exe`n; About: not this one`n", macFx "\Both.ahk", "UTF-8")
FileAppend("; see the About: line`nx := 1`n", macFx "\Mention.ahk", "UTF-8")
out := StartChild("pure")
; It runs several load checks, each its own AutoHotkey process: wait for it
; to end (a completion barrier, not a guess at how long that takes).
ProcessWaitClose(childPid, 90)
Check("pure: the child ran to its end", Line(out, "DONE", 1000) == "DONE", Line(out, "DONE", 1000))
for pr in [["INS1", "{{date}}|8"], ["INS2", "a {{date}} b|11"], ["INS3", "ab {{date}}|11"]
        , ["INS4", "ab {{date}}|11"], ["INS5", "{{date}} ab|9"], ["INS6", "a {{date}} b|11"]
        , ["INS7", "ab {{date}}|11"]]
    Check("insert rule " pr[1], Val(out, pr[1]) == pr[2], Val(out, pr[1]))
Check("example: the default pattern, for a fixed day",
    Val(out, "EX1") == "Example: 2026-03-07 Client scan0001.pdf", Val(out, "EX1"))
Check("example: {{date:MM-DD-YYYY}}", Val(out, "EX2") == "Example: 03-07-2026 W-2.pdf", Val(out, "EX2"))
Check("example: a name ending in .pdf gets no second .pdf", Val(out, "EX3") == "Example: Client final.pdf", Val(out, "EX3"))
Check("example: ...in any case", Val(out, "EX4") == "Example: Client final.PDF", Val(out, "EX4"))
Check("example: names in any case, a date format",
    Val(out, "EX5") == "Example: 2026-03-07 2026 Tax Year scan0001.pdf", Val(out, "EX5"))
; Patterns no rename could ever carry out: the example shows why instead,
; and Create refuses them.
for pr in [["CON", "Windows reserves that name"], ["lpt1", "Windows reserves that name"]
        , ["NUL.txt", "Windows reserves that name"], ["con {{Client}}.pdf", ""], ["{{Client}}", ""]]
    Check("example: [" pr[1] "] " (pr[2] != "" ? "is refused: " pr[2] : "is fine"),
        pr[2] != "" ? Val(out, "RES" A_Index) == "The new name isn't a valid file name " dash " " pr[2] "."
        : InStr(Val(out, "RES" A_Index), "Example: ") = 1, Val(out, "RES" A_Index))
Check("example: an empty {{ }} is refused",
    Val(out, "EMPTY") == "The new name has an empty {{ }} " dash " put a name between the braces, or take them out.", Val(out, "EMPTY"))
b32 := ""
loop 32
    b32 .= "b"
tooLong := "The new name is too long " dash " Windows allows at most 255 characters in a file name."
Check("example: a 256-character name is refused; in a 200-character one, a run with no space is cut short",
    Val(out, "LONG1") == tooLong
    && Val(out, "LONG2") == "Example: " b32 Chr(0x2026), Val(out, "LONG2"))
Check("example: a long name with spaces is held to 80 characters, ending in an ellipsis",
    Val(out, "LONG3") == "Example: " SubStr(Val(out, "LONG3"), 10, 79) Chr(0x2026) && StrLen(Val(out, "LONG3")) = 89
    && InStr(Val(out, "LONG3"), "Example: Zebra Holdings Zebra") = 1, Val(out, "LONG3"))
for nm in ["clipboard", "Downloads", "selected_file", "selected_files", "documents", "desktop"]
    Check("example: {{" nm "}} is refused (it would put the clipboard or a path in the name)",
        Val(out, "BI" A_Index) == Chr(34) nm Chr(34) " is one of VoiceKit's own values " dash
        . " it can't go in a new name. Use Add a Question to ask for a name instead.", Val(out, "BI" A_Index))
Check("example: one question written twice in two cases shows as it is first written",
    Val(out, "CASE") == "Example: Client Client.pdf", Val(out, "CASE"))
Check("example: just .pdf gets the type added, as the rename would", Val(out, "EX6") == "Example: .pdf.pdf", Val(out, "EX6"))
p := "{{Client W-2"
Check("example: a bad pattern shows the engine's own sentence",
    Val(out, "EX7") == WfFileStepProblem("renamefile", "{{selected_file}}", p, "") && Val(out, "EX7") != "", Val(out, "EX7"))
Check("You'll say: a name with digits is shown as its Start Menu entry",
    Val(out, "SAY1") == "You'll say: open Plan9 Rename", Val(out, "SAY1"))
Check("You'll say: blank for no name, punctuation only, a reserved name",
    Val(out, "SAY2") == "||", Val(out, "SAY2"))
Check("closing note without questions", Val(out, "NOTE1") == 'Select the file or files in File Explorer, then say "open Zz Files". '
    . 'With several files selected it asks once to go ahead, then renames them one by one.', Val(out, "NOTE1"))
Check("closing note with questions, in the engine's order",
    Val(out, "NOTE2") == 'Select the file or files in File Explorer, then say "open Zz Files". '
    . 'With several files selected it asks once to go ahead, then renames them one by one'
    . ', asking for Client and Tax Year for each file (your last answers are filled in).', Val(out, "NOTE2"))
Check("closing note with three questions: the last two joined by 'and'",
    InStr(Val(out, "NOTE3"), ', asking for Client, Tax Year and Amount for each file (your last answers are filled in).'), Val(out, "NOTE3"))
; The rules about renames in general come from the engine's one authoring
; check, word for word: the card keeps no second copy of them (its length
; counts the text outside the values, as the engine does).
reserved := "The new name isn't a valid file name " dash " Windows reserves that name."
emptyTok := "The new name has an empty {{ }} " dash " put a name between the braces, or take them out."
for i, want in [reserved, "", reserved, emptyTok, emptyTok, tooLong, "", "", "", emptyTok, ""]
    Check("the card's verdict is the engine's for rule case " i (want = "" ? " (allowed)" : ": " want),
        Val(out, "RCARD" i) == want && Val(out, "RENG" i) == want, Val(out, "RCARD" i) " / " Val(out, "RENG" i))
Check("MacroDetail: an About line", Val(out, "MD1") == "does one plain thing", Val(out, "MD1"))
Check("MacroDetail: nothing to say", Val(out, "MD2") == "runs its steps", Val(out, "MD2"))
Check("MacroDetail: an Opens line, unchanged", Val(out, "MD3") == "opens  notepad.exe", Val(out, "MD3"))
Check("MacroDetail: Opens wins over About", Val(out, "MD4") == "opens  calc.exe", Val(out, "MD4"))
Check("MacroDetail: Sort Files' own line",
    Val(out, "MD5") == "files the documents you select into folders, one click each", Val(out, "MD5"))
Check("MacroDetail: Split Pages' own line", InStr(Val(out, "MD6"), "splits the PDF you select") = 1, Val(out, "MD6"))
Check("MacroDetail: 'About:' later in a comment line is not the About line", Val(out, "MD7") == "runs its steps", Val(out, "MD7"))
; NewWorkflowFiles itself refuses what could break the pipe format.
for i, why in ["a pipe", "a line break that starts a second step", "braces that don't close", "a carriage return"
        , "a closing pair alone", "a type holding a pipe", "a name holding a line break"]
    Check("writer refuses " why ", nothing written", Val(out, "BAD" i) = "0|0", Val(out, "BAD" i))
Check("...each with the engine's own sentence", Val(out, "BADWHY1") == "Step 1: "
    . WfFileStepProblem("renamefile", "{{selected_file}}", "Smith | James", ""), Val(out, "BADWHY1"))
Check("a pattern with % and a literal %7C is written and comes back exactly (one step, nothing smuggled)",
    Val(out, "ODD") == "1|1|renamefile|{{selected_file}}|{{Client}} 100% %7C x|", Val(out, "ODD"))
Check("...its line on disk is encoded", InStr(Val(out, "ODDLINE"), "renamefile|{{selected_file}}|{{Client}} 100%25 %257C x|") = 1,
    Val(out, "ODDLINE"))
Check("writer refuses over another automation's hand-written macro, which stays as it was",
    Val(out, "OVERMACRO") == "0|0|; mine", Val(out, "OVERMACRO"))
Check("writer refuses a new workflow whose loop entry another automation has, which stays as it was",
    Val(out, "LOOPTAKEN") == "0|0|0|x", Val(out, "LOOPTAKEN"))
Check("writer: a Start Menu entry that can't be made leaves no steps file, stub or entry",
    Val(out, "NOENTRY") == "0|0|0|0", Val(out, "NOENTRY"))
WaitGone()
for f in ["ZzOdd.steps.txt"]
    try FileDelete(root "\workflows\" f)
try FileDelete(root "\macros\ZzOdd.ahk")
try FileDelete(sm "\Zz Odd.lnk")
try FileDelete(sm "\loop Zz Odd.lnk")
try FileDelete(root "\logs\created.log")
try FileDelete(root "\macros\ZzMine.ahk")
try FileDelete(sm "\loop Zz Loop.lnk")
Check("pure: the sandbox is clean again", Snap() == "", Snap())

; ---------- 2. Record My Steps --------------------------------------------
recRoot := fx "\recroot"
DirCreate(recRoot "\macros")
marker := fx "\record-ran.txt"
FileAppend("#Requires AutoHotkey v2.0`n#NoTrayIcon`nFileAppend(A_ScriptFullPath, `"" marker "`", `"UTF-8`")`n"
    , recRoot "\macros\RecordMySteps.ahk", "UTF-8")
out := StartChild("record", recRoot)
Check("Record My Steps: the card hands its macro to the launcher it is given",
    Val(out, "RAN") == recRoot "\macros\RecordMySteps.ahk", Val(out, "RAN"))
start := A_TickCount
while !FileExist(marker) && A_TickCount - start < 8000
    Sleep(100)
got := FileExist(marker) ? FileRead(marker, "UTF-8") : ""
Check("...and by default runs macros\RecordMySteps.ahk through AutoHotkey (here a stand-in)",
    got == recRoot "\macros\RecordMySteps.ahk", got)
WaitGone()

; ---------- 3. the chooser ------------------------------------------------
try FileDelete(swOut)
RunWait('"' A_AhkPath '" /ErrorStdOut "' swProbe '"', fx, "Hide")
sw := FileExist(swOut) ? StrReplace(RTrim(FileRead(swOut, "UTF-8"), "`n"), "`n", " ") : ""
Check("the chooser's switch: 2 starts recording, 7 opens the Rename card, the rest unchanged",
    sw == "1:NewOpenSomething 2:NewRecordMySteps 3:NewSnippet 4:NewAIAction 5:NewAIDraft 6:NewHotkeyModule 7:NewRenameFiles", sw)
out := StartChild("chooser")
cd := DlgExact("New Automation")
Check("chooser: it opened", cd != 0)
if cd {
    Sleep(500)
    caps := ""
    for c in Ctls(cd)
        if (c.cls = "Button")
            caps .= (caps != "" ? "|" : "") c.text
    Check("chooser: seven cards in order, Rename Selected Files third",
        caps == "Open Something|Record My Steps|Rename Selected Files|Type Text For Me|AI Text Action|Draft With AI|Always-On Hotkey|Cancel", caps)
    Check("chooser: every caption is unique", UniqueCaptions(cd) == "", UniqueCaptions(cd))
    ms := Measure("New Automation")
    Check("chooser: no caption or description is clipped (measured with its own font)", ms.bad == "", ms.bad)
    Check("chooser: Record My Steps keeps its accent (Default) style",
        ms.style.Get("Record My Steps", "") = "1", ms.style.Get("Record My Steps", "?"))
    Check("chooser: it fits a 1080-pixel-high screen at 150% (1008 px above the taskbar)",
        A_ScreenDPI = 144 && ms.h > 0 && ms.h <= 1008, "dpi " A_ScreenDPI ", height " ms.h)
    Press(cd, "Rename Selected Files")
    Check("chooser: the Rename Selected Files card is choice 7", Val(out, "CHOICE") == "7", Val(out, "CHOICE"))
}
WaitGone()

; ---------- 4. the Rename card --------------------------------------------
cardTitle := "Rename Selected Files"
pat0 := "{{date}} {{Client}} {{file_name}}"
out := StartChild("card")
d := Dlg(cardTitle)
Check("card: the dialog opened in the child", d != 0)
if !d
    TestEnd()
Sleep(600)
pe := Ed(d, 1), ne := Ed(d, 2)
Check("card: the new name starts as the default pattern", ControlGetText(pe) == pat0, ControlGetText(pe))
Check("card: the caret starts at the END, nothing selected", WaitSel(pe, "33,33") == "33,33", Sel(pe))
Check("card: ...in the new-name box", Focused(d) = pe, Focused(d) " vs " pe)
Check("card: its captions", Shown(d, "Static", "New name:") && Shown(d, "Static", "Name it:")
    && Shown(d, "Button", "Add Date") && Shown(d, "Button", "Add Old Name") && Shown(d, "Button", "Add a Question")
    && Shown(d, "Button", "Create") && Shown(d, "Button", "Cancel"))
Check("card: every caption is unique", UniqueCaptions(d) == "", UniqueCaptions(d))
ms := Measure("New Automation " dash " " cardTitle)
Check("card: nothing is clipped (measured with its own font)", ms.bad == "", ms.bad)
Check("card: the example line for the default pattern",
    StaticStarting(d, "Example:") == "Example: " Today("yyyy-MM-dd") " Client scan0001.pdf", StaticStarting(d, "Example:"))
Check("card: no You'll say line before there is a name", StaticStarting(d, "You'll say") == "")

; The buttons insert at the caret.
before := Snap()
Press(d, "Add Date")
Check("Add Date at the end: one space before, nothing after",
    WaitText(pe, pat0 " {{date}}") == pat0 " {{date}}", ControlGetText(pe))
Check("...the caret after it, nothing selected", WaitSel(pe, "42,42") == "42,42", Sel(pe))
Check("...and the focus back in the box", Focused(d) = pe)
SetText(pe, "AB"), SendMessage(0xB1, 1, 1, pe)
Press(d, "Add Old Name")
Check("Add Old Name between two letters: a space on each side",
    WaitText(pe, "A {{file_name}} B") == "A {{file_name}} B", ControlGetText(pe))
Check("...the caret after the inserted text", WaitSel(pe, "16,16") == "16,16", Sel(pe))
SetText(pe, "Smith James"), SendMessage(0xB1, 0, 5, pe)
Press(d, "Add Date")
Check("a selection is never replaced: the value goes in at its END",
    WaitText(pe, "Smith {{date}} James") == "Smith {{date}} James", ControlGetText(pe))
Check("...caret after it", WaitSel(pe, "14,14") == "14,14", Sel(pe))
SetText(pe, "x "), SendMessage(0xB1, 2, 2, pe)
Press(d, "Add Date")
Check("after a space: no extra space", WaitText(pe, "x {{date}}") == "x {{date}}", ControlGetText(pe))
SetText(pe, " y"), SendMessage(0xB1, 0, 0, pe)
Press(d, "Add Date")
Check("at the start before a space: no extra space", WaitText(pe, "{{date}} y") == "{{date}} y", ControlGetText(pe))
SetText(pe, ""), SendMessage(0xB1, 0, 0, pe)
Press(d, "Add Old Name")
Check("into an empty box: just the value", WaitText(pe, "{{file_name}}") == "{{file_name}}", ControlGetText(pe))

; Add a Question.
SetText(pe, "{{date}} W-2"), SendMessage(0xB1, 8, 8, pe)
Press(d, "Add a Question")
q := Dlg("Add a Question")
Check("Add a Question opens its own small dialog", q != 0)
if q {
    Sleep(300)
    qe := Ed(q, 1)
    Check("...its captions", Shown(q, "Button", "Add It") && Shown(q, "Button", "Cancel") && UniqueCaptions(q) == "")
    mq := Measure("Add a Question")
    Check("...nothing clipped", mq.bad == "", mq.bad)
    for nm in ["", "   ", "{{Client}}", "Cli}ent", "a|b", "a`tb", "a" Chr(1) "b", "date", "DATE:YYYY", "clipboard"
            , "Selected_File", "selected_files", "downloads", "documents", "desktop", "time", "datetime", "file_name", " File_Name "] {
        SetText(qe, nm)
        Press(q, "Add It")
        want := WfNewValueNameProblem(nm)
        got := WaitStatic(q, SubStr(want, 1, 6), want)
        Check("...refuses [" StrReplace(StrReplace(nm, "`t", "<tab>"), Chr(1), "<1>") "] in one sentence",
            want != "" && got == want && WinExist("ahk_id " q), got)
    }
    Press(q, "Cancel")
    WinWaitClose("ahk_id " q, , 3)
    Sleep(300)
    Check("Cancel inserts nothing", ControlGetText(pe) == "{{date}} W-2", ControlGetText(pe))
    Check("...and puts the focus and caret back", Focused(d) = pe && WaitSel(pe, "8,8") == "8,8", Sel(pe))
}
Press(d, "Add a Question")
q := Dlg("Add a Question")
if q {
    Sleep(300)
    SetText(Ed(q, 1), "  Tax Year ")
    Press(q, "Add It")
    WinWaitClose("ahk_id " q, , 3)
}
Check("an ordinary question goes in as {{Tax Year}} at the caret, trimmed",
    WaitText(pe, "{{date}} {{Tax Year}} W-2") == "{{date}} {{Tax Year}} W-2", ControlGetText(pe))
Sleep(200)
Check("...caret after it, focus in the box", WaitSel(pe, "21,21") == "21,21" && Focused(d) = pe, Sel(pe))
Check("nothing was written by the buttons", Snap() == before)

; The example line follows the box.
SetText(pe, "{{date:MM-DD-YYYY}} W-2")
Check("example: a date format, rendered for today",
    WaitStatic(d, "Example:", "Example: " Today("MM-dd-yyyy") " W-2.pdf") == "Example: " Today("MM-dd-yyyy") " W-2.pdf",
    StaticStarting(d, "Example:"))
SetText(pe, "{{Client}} final.pdf")
Check("example: a name ending in .pdf", WaitStatic(d, "Example:", "Example: Client final.pdf") == "Example: Client final.pdf",
    StaticStarting(d, "Example:"))
for p in ["{{Client W-2", "Smith | James", "{{time}} W-2", "W-2: Smith", "{{date:QQ}} x", "   "] {
    want := WfFileStepProblem("renamefile", "{{selected_file}}", p, "")
    SetText(pe, p)
    got := WaitStatic(d, SubStr(want, 1, 8), want)
    Check("example: replaced by the engine's sentence for [" p "]", want != "" && got == want && !StaticStarting(d, "Example:"), got)
}
for pr in [["CON", "The new name isn't a valid file name " dash " Windows reserves that name."]
        , ["x {{ }} y", "The new name has an empty {{ }} " dash " put a name between the braces, or take them out."]
        , ["CON.{{Client}}", "The new name isn't a valid file name " dash " Windows reserves that name."]
        , ["{{clipboard}} W-2", Chr(34) "clipboard" Chr(34) " is one of VoiceKit's own values " dash
        . " it can't go in a new name. Use Add a Question to ask for a name instead."]] {
    SetText(pe, pr[1])
    got := WaitStatic(d, SubStr(pr[2], 1, 8), pr[2])
    Check("example on the card: [" pr[1] "] shows why instead of a name", got == pr[2] && !StaticStarting(d, "Example:"), got)
}
SetText(ne, "Zebra Bad")
SetText(pe, "CON")
Press(d, "Create")
mb := TakeMsgBox()
Check("Create with a name Windows reserves refuses it and writes nothing",
    mb == "The new name isn't a valid file name " dash " Windows reserves that name." && Snap() == before, mb)
long := ""
loop 190
    long .= "W"
SetText(pe, long)
lx := WaitStatic(d, "Example:", "Example: " SubStr(long, 1, 32) Chr(0x2026))
Check("example on the card: a long name is cut short with an ellipsis", lx == "Example: " SubStr(long, 1, 32) Chr(0x2026), lx)
ml := Measure("New Automation " dash " " cardTitle)
Check("...and nothing on the card is clipped", ml.bad == "", ml.bad)
long := ""
loop 6
    long .= "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW "
SetText(pe, long)
lx := WaitStatic(d, "Example:", "Example: " SubStr(long, 1, 79) Chr(0x2026))
Check("example on the card: long words with spaces, held to three lines", lx == "Example: " SubStr(long, 1, 79) Chr(0x2026), lx)
ml := Measure("New Automation " dash " " cardTitle)
Check("...and nothing on the card is clipped", ml.bad == "", ml.bad)
SetText(pe, "{{Client W-2")
Press(d, "Create")
mb := TakeMsgBox()
Check("Create with a bad pattern shows that sentence and writes nothing",
    mb == WfFileStepProblem("renamefile", "{{selected_file}}", "{{Client W-2", "") && Snap() == before, mb)

; You'll say.
SetText(ne, "plan 9 rename")
Check("You'll say: a name with digits, as its Start Menu entry",
    WaitStatic(d, "You'll say", "You'll say: open Plan9 Rename") == "You'll say: open Plan9 Rename", StaticStarting(d, "You'll say"))
SetText(ne, "!!")
Check("You'll say: blank again for a name with no letters", WaitStatic(d, "You'll say", "") == "")

; Every refusal, and nothing written.
SetText(pe, pat0)
FileAppend("x`n", root "\workflows\zebraold.steps.txt", "UTF-8")
FileAppend("; mine`n", root "\macros\JamesTool.ahk", "UTF-8")
FileAppend("x", sm "\Smith Files.lnk", "UTF-8")
FileAppend("x", sm "\loop Zebra Loop.lnk", "UTF-8")
before := Snap()
for pr in [["sort files", "'Sort Files' is the name of one of VoiceKit's own tools. Pick another name."]
        , ["SPLIT PAGES", "'Split Pages' is the name of one of VoiceKit's own tools. Pick another name."]
        , ["workflow studio", "'Workflow Studio' is the name of one of VoiceKit's own tools. Pick another name."]
        , ["Zebra Old", "A workflow named 'Zebra Old' already exists. Pick another name."]
        , ["james tool", "An automation named 'JamesTool' already exists. Pick another name."]
        , ["smith files", "The voice phrase " Chr(34) "open Smith Files" Chr(34) " is already taken by another entry. Pick another name."]
        , ["zebra loop", "The voice phrase " Chr(34) "open loop Zebra Loop" Chr(34) " is already taken by another entry. Pick another name."]
        , ["con", "Windows reserves the name 'con' for itself. Pick another."]
        , ["", "Give it a name made of letters or numbers " dash " that's the phrase you'll say."]] {
    SetText(ne, pr[1])
    Press(d, "Create")
    mb := TakeMsgBox()
    Check("Create refuses [" pr[1] "]: " pr[2], mb == pr[2] && Snap() == before, mb)
}
Check("...and the dialog is still open after every refusal", WinExist("ahk_id " d))

; Create.
SetText(pe, "{{date}} {{Client}} {{Tax Year}} {{file_name}}")
SetText(ne, "zebra rename")
Press(d, "Create")
done := DlgExact("New Automation")
Check("Create closes the card and shows the closing screen", done != 0 && !WinExist("ahk_id " d))
if done {
    Sleep(300)
    Check("...the phrase to say", Shown(done, "Static", Chr(0x201C) "open Zebra Rename" Chr(0x201D)))
    note := StaticStarting(done, "Select the file or files")
    Check("...the note names the questions, in order",
        note == 'Select the file or files in File Explorer, then say "open Zebra Rename". '
        . 'With several files selected it asks once to go ahead, then renames them one by one'
        . ', asking for Client and Tax Year for each file (your last answers are filled in).', note)
    md := Measure("New Automation")
    Check("...nothing clipped on it", md.bad == "", md.bad)
    Press(done, "Done")
}
Check("the card's child finished", Line(out, "DONE") == "DONE", Line(out, "DONE"))
WaitGone()
sf := root "\workflows\ZebraRename.steps.txt"
mf := root "\macros\ZebraRename.ahk"
bom := Chr(0xFEFF)
raw := FileExist(sf) ? FileRead(sf, "RAW") : Buffer(0)
Check("the steps file: UTF-8 with BOM, LF, the header line and ONE renamefile step",
    raw.Size > 3 && NumGet(raw, 0, "UChar") = 0xEF && NumGet(raw, 1, "UChar") = 0xBB && NumGet(raw, 2, "UChar") = 0xBF
    && FileRead(sf, "UTF-8") == "; Zebra Rename " dash " VoiceKit workflow. Edit it by saying: open workflow studio`n"
    . "renamefile|{{selected_file}}|{{date}} {{Client}} {{Tax Year}} {{file_name}}|`n",
    FileExist(sf) ? StrReplace(FileRead(sf, "UTF-8"), "`n", "\n") : "missing")
Check("the stub is the engine's own (WfStubContent), with a BOM",
    FileExist(mf) && FileRead(mf, "UTF-8") == WfStubContent("Zebra Rename", "ZebraRename")
    && NumGet(FileRead(mf, "RAW"), 0, "UChar") = 0xEF)
st := FileExist(sf) ? WorkflowLoad(sf) : []
Check("the real engine loads it: one step, exactly as written",
    st.Length = 1 && st[1][1] == "renamefile" && st[1][2] == "{{selected_file}}"
    && st[1][3] == "{{date}} {{Client}} {{Tax Year}} {{file_name}}" && st[1][4] == "", st.Length)
Check("...and its inputs are the two questions", Jn(WfAskLabels(st)) == "Client|Tax Year", Jn(WfAskLabels(st)))
args := "", largs := ""
try FileGetShortcut(sm "\Zebra Rename.lnk", , , &args)
try FileGetShortcut(sm "\loop Zebra Rename.lnk", , , &largs)
Check("the two Start Menu entries are made, in the sandbox", InStr(args, mf) && InStr(largs, "LoopRunner.ahk")
    && InStr(largs, '"ZebraRename"'), args " / " largs)
logTxt := FileExist(root "\logs\created.log") ? FileRead(root "\logs\created.log", "UTF-8") : ""
Check("the created.log line", InStr(logTxt, "| workflow | Zebra Rename | workflows\ZebraRename.steps.txt"), logTxt)
newFiles := Added(before, Snap())
Check("nothing else was written (a file is never renamed by creating the workflow)",
    newFiles.Length = 5, Jn(newFiles, " "))

; Create without questions: the plain note.
out := StartChild("card")
d := Dlg(cardTitle)
if d {
    Sleep(500)
    SetText(Ed(d, 1), "{{date}} {{file_name}}")
    SetText(Ed(d, 2), "james rename")
    Press(d, "Create")
    done := DlgExact("New Automation")
    note := done ? StaticStarting(done, "Select the file or files") : ""
    Check("closing note without questions",
        note == 'Select the file or files in File Explorer, then say "open James Rename". '
        . 'With several files selected it asks once to go ahead, then renames them one by one.', note)
    if done
        Press(done, "Done")
}
WaitGone()
Check("...and its workflow has no inputs", FileExist(root "\workflows\JamesRename.steps.txt")
    && !WfAskLabels(WorkflowLoad(root "\workflows\JamesRename.steps.txt")).Length)

; A stub that fails its load check leaves nothing behind.
wfLib := root "\lib\Workflow.ahk"
FileMove(wfLib, wfLib ".keep")
FileAppend("#Requires AutoHotkey v2.0`nx := `"never closed`n", wfLib, "UTF-8")
before := Snap()
out := StartChild("card")
d := Dlg(cardTitle)
if d {
    Sleep(500)
    SetText(Ed(d, 2), "smith broken")
    Press(d, "Create")
    got := WaitStatic(d, "The generated", "The generated file failed its load check " dash " nothing was changed.", 25000)
    Check("a stub that fails its load check: the card says so inline",
        got == "The generated file failed its load check " dash " nothing was changed." && NoMsgBox(), got)
    Check("...and no file is left behind (no steps file, stub, entry or log line)", Snap() == before,
        Jn(Added(before, Snap()), " "))
    Check("...the card stays open", WinExist("ahk_id " d))
    Press(d, "Cancel")
}
Check("Cancel closes the card", Line(out, "DONE") == "DONE")
WaitGone()
FileDelete(wfLib)
FileMove(wfLib ".keep", wfLib)

KillChild()
childPid := 0
try DirDelete(fx, true)
TestEnd()

/* The child's driver, appended after the lifted functions (never run here).
CHILD-BEGIN
; A real error must not become an AutoHotkey dialog: note it and leave.
OnError(LogUncaughtError, 0)
OnError(ProbeError)
ProbeError(e, mode) {
    global probeOut
    try FileAppend("ERROR|" e.Message " (line " e.Line ")`n", probeOut, "UTF-8")
    ExitApp(9)
}
global probeOut := A_Args[2]
PW(s) {
    global probeOut
    FileAppend(s "`n", probeOut, "UTF-8")
}
mode := A_Args[1], sandRoot := A_Args[3]
VoiceMacrosDir(A_Args[4])
SetTimer(MeasureReq, 150)
; Measure the captions of one of this process's windows with each control's
; own font, on request (a file <probe folder>\measure.req: "title|outfile").
MeasureReq() {
    SplitPath(probeOut, , &dir)
    req := dir "\measure.req"
    if !FileExist(req)
        return
    p := StrSplit(FileRead(req, "UTF-8"), "|")
    try FileDelete(req)
    o := ""
    hwnd := 0
    for h in WinGetList("ahk_pid " DllCall("GetCurrentProcessId"))
        if (WinGetTitle("ahk_id " h) == p[1])
            hwnd := h
    if hwnd {
        for h in WinGetControlsHwnd("ahk_id " hwnd) {
            cls := WinGetClass("ahk_id " h)
            txt := ControlGetText(h)
            if !(cls = "Button" || cls = "Static") || txt = "" || !DllCall("IsWindowVisible", "ptr", h)
                continue
            rc := Buffer(16, 0)
            DllCall("GetClientRect", "ptr", h, "ptr", rc)
            w := NumGet(rc, 8, "int"), ht := NumGet(rc, 12, "int")
            hdc := DllCall("GetDC", "ptr", h, "ptr")
            old := DllCall("SelectObject", "ptr", hdc, "ptr", SendMessage(0x31, 0, 0, h), "ptr")   ; WM_GETFONT
            calc := Buffer(16, 0)
            if (cls = "Button") {
                NumPut("int", 0, "int", 0, "int", 10000, "int", 100, calc)
                DllCall("DrawTextW", "ptr", hdc, "str", txt, "int", -1, "ptr", calc, "uint", 0x420)  ; CALCRECT|SINGLELINE
                fits := (NumGet(calc, 8, "int") + 8 <= w)
                o .= "STYLE|" txt "|" (ControlGetStyle(h) & 0xF) "`n"
            } else {
                NumPut("int", 0, "int", 0, "int", w, "int", 0, calc)
                DllCall("DrawTextW", "ptr", hdc, "str", txt, "int", -1, "ptr", calc, "uint", 0x410)  ; CALCRECT|WORDBREAK
                fits := (NumGet(calc, 8, "int") <= w && NumGet(calc, 12, "int") <= ht)
            }
            DllCall("SelectObject", "ptr", hdc, "ptr", old)
            DllCall("ReleaseDC", "ptr", h, "ptr", hdc)
            o .= "CTL|" cls "|" (fits ? 1 : 0) "|" w "x" ht "|" StrReplace(StrReplace(txt, "`n", " "), "|", "/") "`n"
        }
        WinGetPos(, , &ww, &wh, "ahk_id " hwnd)
        o .= "WIN|" ww "|" wh "`n"
    }
    FileAppend(o "END`n", p[2], "UTF-8")
}
switch mode {
    case "pure":
        for i, c in [["", 0, 0], ["ab", 1, 1], ["ab", 2, 2], ["ab", 99, 120], ["ab", 0, 0], ["ab", 1, 0], ["ab", -5, 9]] {
            r := RenameInsert(c[1], c[2], c[3], "{{date}}")
            PW("INS" i "|" r.text "|" r.caret)
        }
        PW("EX1|" RenameExample("{{date}} {{Client}} {{file_name}}", "20260307"))
        PW("EX2|" RenameExample("{{date:MM-DD-YYYY}} W-2", "20260307"))
        PW("EX3|" RenameExample("{{Client}} final.pdf", "20260307"))
        PW("EX4|" RenameExample("{{Client}} final.PDF", "20260307"))
        PW("EX5|" RenameExample(" {{DATE}} {{ date:yyyy }} {{Tax Year}} {{File_Name}} ", "20260307"))
        for i, p in ["CON", "lpt1", "NUL.txt", "con {{Client}}.pdf", "{{Client}}"]
            PW("RES" i "|" RenameExample(p, "20260307"))
        PW("EMPTY|" RenameExample("x {{ }} y", "20260307"))
        l256 := "", l200 := "", l255 := ""
        loop 256
            l256 .= "a"
        loop 200
            l200 .= "b"
        loop 255
            l255 .= "c"
        PW("LONG1|" RenameExample(l256, "20260307"))
        PW("LONG2|" RenameExample(l200, "20260307"))
        for i, p in ["CON.{{Client}}", "CON{{Client}}", "  CON", "{{`t}} x", "x {{  }} y", l256
                , "{{Client}} " l255, "{{Client}} {{Form}} {{Tax Year}} " SubStr(l200, 1, 180)
                , "AU{{Client}}", "a {{`n}} b", "`t{{Client}}`t"] {
            PW("RCARD" i "|" RenamePatternProblem(p))
            PW("RENG" i "|" WfFileStepProblem("renamefile", "{{selected_file}}", p, ""))
        }
        l3 := ""
        loop 10
            l3 .= "Zebra Holdings "
        PW("LONG3|" RenameExample(l3, "20260307"))
        for i, nm in ["clipboard", "Downloads", "selected_file", "selected_files", "documents", "desktop"]
            PW("BI" i "|" RenameExample("{{" nm "}} x", "20260307"))
        PW("CASE|" RenameExample("{{Client}} {{client}}", "20260307"))
        PW("EX6|" RenameExample(".pdf", "20260307"))
        PW("EX7|" RenameExample("{{Client W-2", "20260307"))
        PW("SAY1|" RenameSayLine("plan 9 rename"))
        PW("SAY2|" RenameSayLine("") "|" RenameSayLine("!!!") "|" RenameSayLine("con"))
        PW("NOTE1|" RenameDoneNote("Zz Files", [["renamefile", "{{selected_file}}", "{{date}} {{file_name}}", ""]]))
        PW("NOTE2|" RenameDoneNote("Zz Files", [["renamefile", "{{selected_file}}", "{{Client}} {{date}} {{Tax Year}} {{client}}", ""]]))
        PW("NOTE3|" RenameDoneNote("Zz Files", [["renamefile", "{{selected_file}}", "{{Client}} {{Tax Year}} {{Amount}}", ""]]))
        SplitPath(probeOut, , &pdir)
        for i, f in [pdir "\macros-fx\About.ahk", pdir "\macros-fx\Plain.ahk", pdir "\macros-fx\Opener.ahk"
                , pdir "\macros-fx\Both.ahk", A_Args[5] "\macros\SortFiles.ahk", A_Args[5] "\macros\SplitPages.ahk"
                , pdir "\macros-fx\Mention.ahk"]
            PW("MD" i "|" MacroDetail(f))
        bad := [[["renamefile", "{{selected_file}}", "Smith | James", ""]], [["renamefile", "{{selected_file}}", "a`nrenamefile|x|y|", ""]]
            , [["renamefile", "{{selected_file}}", "{{Client W-2", ""]], [["renamefile", "{{selected_file}}", "a`rb", ""]]
            , [["renamefile", "{{selected_file}}", "x}} y", ""]], [["text|x", "a", "", ""]], "name"]
        for i, steps in bad {
            phrase := "Zz Smuggle"
            if !IsObject(steps)
                phrase := "Zz`nSmuggle", steps := [["renamefile", "{{selected_file}}", "{{date}}", ""]]
            ok := NewWorkflowFiles(sandRoot, "ZzSmuggle", phrase, steps, &err)
            PW("BAD" i "|" (ok ? 1 : 0) "|" (FileExist(sandRoot "\workflows\ZzSmuggle.steps.txt") || FileExist(sandRoot "\macros\ZzSmuggle.ahk") ? 1 : 0))
            if (i = 1)
                PW("BADWHY1|" err)
        }
        ok := NewWorkflowFiles(sandRoot, "ZzOdd", "Zz Odd", [["renamefile", "{{selected_file}}", "{{Client}} 100% %7C x", ""]], &err)
        st := WorkflowLoad(sandRoot "\workflows\ZzOdd.steps.txt")
        PW("ODD|" (ok ? 1 : 0) "|" st.Length "|" st[1][1] "|" st[1][2] "|" st[1][3] "|" st[1][4])
        PW("ODDLINE|" StrSplit(FileRead(sandRoot "\workflows\ZzOdd.steps.txt", "UTF-8"), "`n")[2])
        one := [["renamefile", "{{selected_file}}", "{{date}}", ""]]
        FileAppend("; mine", sandRoot "\macros\ZzMine.ahk", "UTF-8")
        ok := NewWorkflowFiles(sandRoot, "ZzMine", "Zz Mine", one, &err)
        PW("OVERMACRO|" (ok ? 1 : 0) "|" (FileExist(sandRoot "\workflows\ZzMine.steps.txt") ? 1 : 0)
            . "|" FileRead(sandRoot "\macros\ZzMine.ahk", "UTF-8"))
        FileAppend("x", A_Args[4] "\loop Zz Loop.lnk", "UTF-8")
        ok := NewWorkflowFiles(sandRoot, "ZzLoop", "Zz Loop", one, &err)
        PW("LOOPTAKEN|" (ok ? 1 : 0) "|" (FileExist(sandRoot "\workflows\ZzLoop.steps.txt") ? 1 : 0)
            . "|" (FileExist(sandRoot "\macros\ZzLoop.ahk") ? 1 : 0) "|" FileRead(A_Args[4] "\loop Zz Loop.lnk", "UTF-8"))
        ; A Start Menu folder that is really a file: the entry can't be made.
        notDir := pdir "\not-a-folder.txt"
        FileAppend("x", notDir, "UTF-8")
        VoiceMacrosDir(notDir)
        ok := NewWorkflowFiles(sandRoot, "ZzNoEntry", "Zz No Entry", one, &err)
        VoiceMacrosDir(A_Args[4])
        PW("NOENTRY|" (ok ? 1 : 0) "|" (FileExist(sandRoot "\workflows\ZzNoEntry.steps.txt") ? 1 : 0)
            . "|" (FileExist(sandRoot "\macros\ZzNoEntry.ahk") ? 1 : 0) "|" (FileExist(A_Args[4] "\Zz No Entry.lnk") ? 1 : 0))
    case "record":
        NewRecordMySteps(sandRoot, (f) => PW("RAN|" f))
        NewRecordMySteps(sandRoot)
    case "chooser":
        PW("CHOICE|" ChooseType())
    case "card":
        NewRenameFiles(sandRoot)
}
PW("DONE")
ExitApp
; CHILD-END
*/
