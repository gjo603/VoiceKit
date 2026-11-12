#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for the Workflow Studio's Add/Edit step dialog side of the
;  file steps (2026-11-10): waitfile / renamefile / movefile rows, Insert
;  Value, the file-box prefill, Browse for Folder's text, the save-time
;  lines.
;
;  1. The pure helpers at the end of lib\Workflow.ahk, in-process.
;  2. The REAL StepDialog: macros\WorkflowStudio.ahk can't be launched
;     (#SingleInstance Force would kill the user's open Studio, and its
;     top level registers hotkeys and a Start Menu entry), so StepDialog
;     and the typeIds / typeConds / typeLabels arrays are LIFTED out of its
;     source into a throwaway child script in %TEMP% -- the same way
;     engine-capture-selftest lifts ParseDraft -- with _Common.ahk,
;     Workflow.ahk and Theme.ahk, stubs for the three recorder helpers the
;     dialog's Grab/Pick buttons call (never pressed here), and the driver
;     code at the end of THIS file. The child opens the dialog over its own
;     throwaway owner window; this suite drives it from outside, pinned to
;     the child's PID: reads every control's class, caption and visibility,
;     picks rows, types, clicks OK (WM_COMMAND, so no real mouse), reads the
;     validator's MsgBox and closes it. No hotkey is registered, nothing is
;     written outside %TEMP%, the module list points at an empty fixture.
;
;  3. The REAL TestRun, lifted the same way into a second child, with
;     Hotkey, SB and StopRecording replaced by recorders: the Esc stop
;     ends a 30-second waitfile within a couple of seconds, the abort hook
;     and the hotkey are put back, and a second Test press while one runs
;     is refused instead of nesting a run.
;
;  ASCII only: the em-dash in the Studio's texts is built with Chr().
; ============================================================
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("studio-steps-selftest")
wfLogFolder := A_Temp "\vk-studio-steps-logs-" DllCall("GetCurrentProcessId", "uint")
wfTrayOff := true
dash := Chr(0x2014)
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-studio-steps-" myPid
try DirDelete(fx, true)
DirCreate(fx)
DirCreate(fx "\modules")
childPid := 0
OnExit(KillChild)
KillChild(*) {          ; returns 0: a non-zero OnExit return would veto the exit
    global childPid
    if (childPid && ProcessExist(childPid))
        ProcessClose(childPid)
    return 0
}

Labels(list) {
    s := ""
    for v in list
        s .= (A_Index > 1 ? "|" : "") v.label "=" v.token
    return s
}

; ---------- 1. pure helpers ----------------------------------------------
st := [["waitfile", "Download", "", ""]
    , ["fill", "Tax App", "Amount", "{{Client}}"]
    , ["set", "Total", "x", ""]]
base := "|today's date={{date}}|the file selected in File Explorer={{selected_file}}"
    . "|the Downloads folder={{downloads}}|the Documents folder={{documents}}|the Desktop folder={{desktop}}"
newv := "|a new value I'll type each time...="
got := Labels(WfValueChoices(st, 2, "renamefile"))
Check("values offered: names defined above, the inputs, built-ins, file_name for a rename, a new value",
    got == "Download={{Download}}|Client={{Client}}" base "|the file's current name={{file_name}}" newv, got)
got := Labels(WfValueChoices(st, 2, "text"))
Check("...no {{file_name}} outside a rename", got == "Download={{Download}}|Client={{Client}}" base newv, got)
got := Labels(WfValueChoices(st, -1, "text"))
Check("...above = -1 sees every step (defined names first, then inputs)",
    got == "Download={{Download}}|Total={{Total}}|Client={{Client}}" base newv, got)
got := Labels(WfValueChoices(st, 0, "movefile"))
Check("...nothing above: the inputs (asked before step 1), then the built-ins",
    got == "Client={{Client}}" base newv, got)
got := Labels(WfValueChoices([["text", "x", "", ""], ["fill", "w", "Box", "{{Tax Year}}"]], 1, "text"))
Check("...an input first used BELOW is offered above it", got == "Tax Year={{Tax Year}}" base newv, got)
for t in ["ask", "wait", "module", "else", "endif"]
    Check("...no values offered for " t, WfValueChoices(st, 3, t).Length = 0)

st := [["waitfile", "Scan A", "", ""], ["waitfile", "  ", "", ""], ["waitfile", "Scan B", "", ""], ["text", "x", "", ""]]
Check("file box prefill: the nearest waitfile name above", WfFileBoxPrefill(st, 4) == "{{Scan B}}")
Check("...a blank waitfile name is skipped", WfFileBoxPrefill(st, 2) == "{{Scan A}}")
Check("...none above: {{selected_file}}", WfFileBoxPrefill(st, 0) == "{{selected_file}}")
Check("...above = -1 means all", WfFileBoxPrefill(st, -1) == "{{Scan B}}")

Check("waitfile name prefill: Download", WfWaitfileNamePrefill([]) == "Download")
Check("...Download 2 when Download is taken",
    WfWaitfileNamePrefill([["set", "Download", "x", ""]]) == "Download 2")
Check("...taken names compared caselessly",
    WfWaitfileNamePrefill([["waitfile", "download", "", ""], ["ask", "DOWNLOAD 2", "", ""]]) == "Download 3")

r := WfInsertToken("abc", 1, 1, "{{x}}")
Check("Insert Value: at the caret", r.text == "a{{x}}bc" && r.caret = 6, r.text " " r.caret)
r := WfInsertToken("abc", 0, 3, "{{x}}")
Check("...replaces the selection", r.text == "{{x}}" && r.caret = 5, r.text " " r.caret)
r := WfInsertToken("abc", 3, 1, "{{x}}")
Check("...a reversed selection is ordered", r.text == "a{{x}}" && r.caret = 6, r.text " " r.caret)
r := WfInsertToken("abc", 99, 120, "{{x}}")
Check("...out-of-range offsets are clamped", r.text == "abc{{x}}" && r.caret = 8, r.text " " r.caret)
r := WfInsertToken("", 0, 0, "{{date}}")
Check("...into an empty box", r.text == "{{date}}" && r.caret = 8, r.text " " r.caret)
r := WfInsertToken("ab", "", "", "{{x}}")
Check("...a missing caret appends", r.text == "ab{{x}}" && r.caret = 7, r.text " " r.caret)

; Browse for Folder's text: Downloads is redirected to a fixture NAME (never
; listed); Documents/Desktop are only compared as path names.
wfDownloadsOverride := fx "\Downloads"
Check("browse (waitfile): a folder in Downloads is written with {{downloads}}, the *.pdf kept",
    WfWhereWithFolder("*.pdf", StrUpper(fx) "\DOWNLOADS\Zebra Holdings") == "{{downloads}}\Zebra Holdings\*.pdf",
    WfWhereWithFolder("*.pdf", StrUpper(fx) "\DOWNLOADS\Zebra Holdings"))
Check("...Downloads itself", WfWhereWithFolder("", fx "\Downloads\") == "{{downloads}}")
Check("...a lookalike folder is not Downloads", WfWhereWithFolder("", fx "\Downloads2") == fx "\Downloads2")
Check("...another folder's wildcard pattern moves along",
    WfWhereWithFolder("C:\Old\*.p?f", "D:\New\") == "D:\New\*.p?f", WfWhereWithFolder("C:\Old\*.p?f", "D:\New\"))
Check("...an exact name (no wildcard) is dropped", WfWhereWithFolder("statement.pdf", "D:\New") == "D:\New")
Check("...a drive root", WfWhereWithFolder("*.pdf", "D:\") == "D:\*.pdf", WfWhereWithFolder("*.pdf", "D:\"))
Check("...no folder (cancelled) gives empty", WfWhereWithFolder("*.pdf", "") == "")
Check("browse (movefile): WfKnownFolderShorten writes the built-in",
    WfKnownFolderShorten(fx "\Downloads\Quokka") == "{{downloads}}\Quokka")

st := [["ask", "Client", "", ""], ["renamefile", "{{selected_file}}", "{{Tax year}} {{Client}} W-2", ""]]
want := "This workflow asks for: Client, Tax year " dash " each time it runs, or from your sheet."
Check("save: the inputs line", WfInputsLine(st) == want, WfInputsLine(st))
Check("...no inputs, no line", WfInputsLine([["text", "hi {{date}}", "", ""]]) == "")
Check("...only inputs: no warning", WfUndefinedWarning(st) == "")
st.Push(["keys", "{{Nope}}", "", ""])
st.Push(["renamefile", "{{Downlaod}}", "x", ""])
want := "These values are used but never set by this workflow:`n`n    {{Nope}}`n`n"
    . "They'll be typed exactly as written. Add an Ask, Collect or Set step "
    . "if you meant them to hold something.`n`n"
    . "A Rename or Move step names its file by a value nothing sets:`n`n    {{Downlaod}}`n`n"
    . "The run would stop at that step. Check the spelling, or add a `"Wait for a new file`" "
    . "step above it.`n`n"
    . "This workflow asks for: Client, Tax year " dash " each time it runs, or from your sheet."
    . "`n`nCarry on anyway?"
Check("save: typed names and a rename/move's FILE get their own sentences, plus the inputs line",
    WfUndefinedWarning(st) == want, WfUndefinedWarning(st))
want := "A Rename or Move step names its file by a value nothing sets:`n`n    {{Scna}}`n`n"
    . "The run would stop at that step. Check the spelling, or add a `"Wait for a new file`" "
    . "step above it.`n`nCarry on anyway?"
got := WfUndefinedWarning([["waitfile", "Scan", "", ""], ["movefile", "{{Scna}}", "C:\x", ""]])
Check("...a misspelt waitfile name alone: only the file sentence", got == want, got)

; The status bar's one-line form of the inputs, after a save.
Check("save: the brief inputs, up to three", WfInputsBrief(st) == "it asks for: Client, Tax year", WfInputsBrief(st))
Check("...none: empty", WfInputsBrief([["text", "hi", "", ""]]) == "")
st5 := [["fill", "w", "x", "{{A}} {{B}} {{C}} {{D}} {{E}}"]]
Check("...more than three: the count and the first three",
    WfInputsBrief(st5) == "it asks for 5 values: A, B, C, ...", WfInputsBrief(st5))

; The name typed for "a new value I'll type each time...".
for pr in [["", "Type a short name for the value, like Client."]
        , ["   ", "Type a short name for the value, like Client."]
        , ["{{Client}}", 'Just the name ' dash ' no braces and no "|".']
        , ["a|b", 'Just the name ' dash ' no braces and no "|".']
        , ["a`tb", "The name can't contain a line break or a tab."]
        , ["a`nb", "The name can't contain a line break or a tab."]
        , ["DATE", '"DATE" is one of VoiceKit' "'" 's own values ' dash ' pick another name.']
        , [" File_Name ", '"File_Name" is one of VoiceKit' "'" 's own values ' dash ' pick another name.']
        , ["date:YYYY", '"date:YYYY" is one of VoiceKit' "'" 's own values ' dash ' pick another name.']
        , [" Tax Year ", ""], ["Client 2", ""]]
    Check("new value name [" StrReplace(StrReplace(pr[1], "`t", "<tab>"), "`n", "<LF>") "]: "
        . (pr[2] = "" ? "fine" : "refused"),
        WfNewValueNameProblem(pr[1]) == pr[2], WfNewValueNameProblem(pr[1]))

; ---------- 2. the real StepDialog, lifted -------------------------------
src := FileRead(A_ScriptDir "\..\macros\WorkflowStudio.ahk", "UTF-8")
lifted := ""
if RegExMatch(src, "ms)^typeIds\s+:=.*?^typeLabels\s+:=.*?\]\h*$", &m)
    lifted .= m[0] "`n`n"
else
    Check("lift: found the typeIds..typeLabels arrays in WorkflowStudio.ahk", false)
for fn in ["StepDialog", "NewValueDialog"] {
    if RegExMatch(src, "ms)^" fn "\(.*?^\}", &m)
        lifted .= m[0] "`n`n"
    else
        Check("lift: found " fn " in WorkflowStudio.ahk", false)
}
me := FileRead(A_ScriptFullPath, "UTF-8")
driver := RegExMatch(me, "s)CHILD-BEGIN\R(.*?)\R;\s*CHILD-END", &m) ? m[1] : ""
Check("lift: found the child driver at the end of this file", driver != "")

root := WfRootDir()
probeOut := fx "\probe.out"
probe := fx "\studio-probe.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' root '\lib\_Common.ahk"' "`n"
    . '#Include "' root '\lib\Workflow.ahk"' "`n"
    . '#Include "' root '\lib\Theme.ahk"' "`n"
    . 'global probeOut := "' probeOut '"' "`n"
    . 'wfModuleRoot := "' fx '\modules"' "`n"
    . 'wfDownloadsOverride := "' fx '\Downloads"' "`n"
    . "ClassifyWindow(hwnd) => `"`"`nPickNameAt(x, y, hwnd) => `"`"`nWinRelPoint(hwnd, x, y) => `"`"`n"
    . lifted . driver "`n", probe, "UTF-8")

; Warnings go to stdout (not a dialog nobody can answer) via the same
; include the load checks use.
Run('"' A_AhkPath '" /ErrorStdOut /include "' root '\lib\ValidateWarnings.ahk" "' probe '"', fx, "Hide", &childPid)

ProbeLines() {
    global probeOut
    txt := ""
    try txt := FileRead(probeOut, "UTF-8")
    return StrSplit(RTrim(StrReplace(txt, "`r"), "`n"), "`n")
}
ProbeLine(prefix, timeoutMs := 8000) {
    start := A_TickCount
    loop {
        for ln in ProbeLines()
            if (InStr(ln, prefix) = 1)
                return ln
        for ln in ProbeLines()
            if (InStr(ln, "ERROR|") = 1)
                return ln
        if (A_TickCount - start > timeoutMs)
            return ""
        Sleep(100)
    }
}

arr := ProbeLine("ARRAYS|")
p := StrSplit(arr, "|")
Check("the three arrays are parallel (same length)", p.Length = 4 && p[2] = p[3] && p[3] = p[4] && p[2] > 0, arr)
Check("...waitfile row: no condition, its caption",
    ProbeLine("ROW|waitfile|") == "ROW|waitfile||Wait for a new file (a download)", ProbeLine("ROW|waitfile|"))
Check("...renamefile row", ProbeLine("ROW|renamefile|") == "ROW|renamefile||Rename a file")
Check("...movefile row", ProbeLine("ROW|movefile|") == "ROW|movefile||Move a file to a folder")

; ---- driving helpers (everything pinned to the child's PID) ----
Dlg(title) {
    global childPid
    return WinWait(title " ahk_class AutoHotkeyGUI ahk_pid " childPid, , 10)
}
; Every control of the dialog, in creation order: {h, cls, text, vis}.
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
OfClass(dlg, cls) {
    out := []
    for c in Ctls(dlg)
        if (c.cls = cls)
            out.Push(c.h)
    return out
}
; A visible control of class cls whose caption is exactly text (0 if none).
Shown(dlg, cls, text) {
    for c in Ctls(dlg)
        if (c.cls = cls && c.vis && c.text == text)
            return c.h
    return 0
}
AnyCtl(dlg, cls, text) {
    for c in Ctls(dlg)
        if (c.cls = cls && c.text == text)
            return c.h
    return 0
}
; edA, edB, edT and dt (Action), ddMod, ddVal, by creation order.
Ed(dlg, n) => OfClass(dlg, "Edit")[n]
Combo(dlg, n) => OfClass(dlg, "ComboBox")[n]
Pick(dlg, label) {
    dt := Combo(dlg, 1)
    for i, it in ControlGetItems(dt)
        if (it == label) {
            ControlChooseIndex(i, dt)
            Sleep(150)
            return true
        }
    return false
}
PickValue(dlg, label) {
    dd := Combo(dlg, 3)
    for i, it in ControlGetItems(dd)
        if (it == label) {
            ControlChooseIndex(i, dd)
            return true
        }
    return false
}
; A click as the dialog sees one (WM_COMMAND / BN_CLICKED), posted so a
; MsgBox the handler opens can't block this suite.
Press(dlg, h) {
    id := DllCall("GetDlgCtrlID", "ptr", h, "int")
    PostMessage(0x111, id, h, , "ahk_id " dlg)
}
PressCaption(dlg, caption) {
    h := Shown(dlg, "Button", caption)
    if h
        Press(dlg, h)
    return h
}
; The owned MsgBox the OK handler shows: its text (statics joined), then
; closed. "" when none appeared.
TakeMsgBox() {
    global childPid
    if !(mb := WinWait("ahk_class #32770 ahk_pid " childPid, , 5))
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
Items(dlg, n) {
    s := ""
    for it in ControlGetItems(Combo(dlg, n))
        s .= (A_Index > 1 ? "|" : "") it
    return s
}
; Is h the dialog's default button? Read with an Edit focused: while a
; BUTTON has the focus Windows lends it BS_DEFPUSHBUTTON, so reading the
; style right after a click (or with Insert Value focused) said "not the
; default" now and then.
IsDefault(dlg, h) {
    try ControlFocus(Ed(dlg, 1))
    Sleep(100)
    return (ControlGetStyle(h) & 0xF) = 1      ; BS_DEFPUSHBUTTON
}

; ---- case 1: Add -> Wait for a new file ----
d := Dlg("Add Step")
Check("case 1: the Add Step dialog opened in the child", d != 0)
if !d {
    TestEnd()
}
Check("case 1: the waitfile row is in the Action list", Pick(d, "Wait for a new file (a download)"))
Check("...its first label", Shown(d, "Static", "Short name for the new file " dash " later steps call it {{Download}}:"))
Check("...its folder label", Shown(d, "Static", "Folder to watch (blank = Downloads). Only PDFs? Write *.pdf:"))
Check("...its seconds label", Shown(d, "Static", "Give up after this many seconds (blank = 120):"))
Check("...the name box is prefilled with Download", ControlGetText(Ed(d, 1)) == "Download", ControlGetText(Ed(d, 1)))
Check("...Browse for Folder... is offered", Shown(d, "Button", "Browse for Folder..."))
Check("...no Browse for File...", !Shown(d, "Button", "Browse for File..."))
Check("...the create box is hidden", !Shown(d, "Button", "Create the folder if it's missing")
    && AnyCtl(d, "Button", "Create the folder if it's missing"))
Check("...Insert Value is offered", Shown(d, "Button", "Insert Value"))
vals := Items(d, 3)
Check("...the value list: the input, then the built-ins (no {{file_name}}), then a new value",
    vals == "Client|today's date|the file selected in File Explorer|the Downloads folder|the Documents folder|the Desktop folder"
    . "|a new value I'll type each time...", vals)
Check("...the first value is chosen to start with", ControlGetText(Combo(d, 3)) == "Client", ControlGetText(Combo(d, 3)))
Check("...OK is still the Default button", IsDefault(d, Shown(d, "Button", "OK")))
ControlSetText("junk", Ed(d, 3))
PressCaption(d, "OK")
mb := TakeMsgBox()
Check("...OK with bad seconds shows the validator's sentence",
    mb == "The time limit must be a number of seconds above 0 and at most 3600 (blank = 120).", mb)
ControlSetText("*.pdf", Ed(d, 2))
ControlSetText("300", Ed(d, 3))
PressCaption(d, "OK")
r := ProbeLine("RESULT|1|")
Check("...OK with good input returns the 4-field step", r == "RESULT|1|4|waitfile|Download|*.pdf|300", r)

; ---- case 2: Add -> Rename a file, below a waitfile ----
d := Dlg("Add Step")
Check("case 2: the renamefile row", d && Pick(d, "Rename a file"))
Check("...its labels", Shown(d, "Static", "File to rename:")
    && Shown(d, "Static", "New name " dash " its file type (.pdf) is kept for you. Example: {{date}} {{Client}} W-2:"))
Check("...the file box is prefilled with the nearest waitfile name above",
    ControlGetText(Ed(d, 1)) == "{{Scan}}", ControlGetText(Ed(d, 1)))
Check("...no Browse button, no create box, no seconds box",
    !Shown(d, "Button", "Browse for Folder...") && !Shown(d, "Button", "Browse for File...")
    && !Shown(d, "Button", "Create the folder if it's missing") && !ControlGetVisible(Ed(d, 3)))
vals := Items(d, 3)
Check("...the value list ends with the file's current name, then a new value",
    vals == "Scan|today's date|the file selected in File Explorer|the Downloads folder|the Documents folder|the Desktop folder"
    . "|the file's current name|a new value I'll type each time...", vals)
edB := Ed(d, 2)
ControlSetText("W-2", edB)
ControlFocus(edB)
SendMessage(0xB1, 0, 0, edB)                       ; caret at the start
Sleep(100)
PickValue(d, "today's date")
PressCaption(d, "Insert Value")
Sleep(300)
Check("Insert Value: the token goes in at the caret of the box last clicked",
    ControlGetText(edB) == "{{date}}W-2", ControlGetText(edB))
ControlFocus(Ed(d, 1))                             ; now the FILE box had the focus last...
Sleep(100)
PickValue(d, "the file's current name")
PressCaption(d, "Insert Value")
Sleep(300)
Check("...{{file_name}} still goes into the new name (after the caret left by the last insert)",
    ControlGetText(edB) == "{{date}}{{file_name}}W-2" && ControlGetText(Ed(d, 1)) == "{{Scan}}",
    ControlGetText(edB) " / " ControlGetText(Ed(d, 1)))
ControlSetText("C:\Old\file.pdf", Ed(d, 1))
ControlFocus(Ed(d, 1))
SendMessage(0xB1, 0, -1, Ed(d, 1))                 ; select the whole file box
Sleep(100)
PickValue(d, "Scan")
PressCaption(d, "Insert Value")
Sleep(300)
Check("...a selection is replaced", ControlGetText(Ed(d, 1)) == "{{Scan}}", ControlGetText(Ed(d, 1)))
ControlSetText("W-2: Smith", edB)
PressCaption(d, "OK")
mb := TakeMsgBox()
Check("...OK with a colon in the new name shows the validator's sentence",
    mb == "The new name isn't a valid file name " dash ' it contains ":".', mb)
ControlSetText("{{date}} W-2", edB)
PressCaption(d, "OK")
r := ProbeLine("RESULT|2|")
Check("...OK returns the step, paramC blank", r == "RESULT|2|4|renamefile|{{Scan}}|{{date}} W-2|", r)

; ---- case 3: Add -> Move a file to a folder, nothing above ----
d := Dlg("Add Step")
Check("case 3: the movefile row", d && Pick(d, "Move a file to a folder"))
Check("...its labels", Shown(d, "Static", "File to move:") && Shown(d, "Static", "Move it to this folder:"))
Check("...the file box is prefilled with {{selected_file}}",
    ControlGetText(Ed(d, 1)) == "{{selected_file}}", ControlGetText(Ed(d, 1)))
chk := Shown(d, "Button", "Create the folder if it's missing")
Check("...ONE create check box, captioned, in the seconds box's place", chk && !ControlGetVisible(Ed(d, 3)))
Check("...Browse for Folder... is offered", Shown(d, "Button", "Browse for Folder..."))
ControlSetText("Clients\Smith", Ed(d, 2))
PressCaption(d, "OK")
mb := TakeMsgBox()
Check("...OK with a relative folder shows the validator's sentence",
    mb == "The folder to move it to must be a full path, like C:\Clients\Smith.", mb)
ControlSetText("C:\Clients\{{Client}}", Ed(d, 2))
if chk
    ControlSetChecked(1, chk)
PressCaption(d, "OK")
r := ProbeLine("RESULT|3|")
Check("...OK with the box ticked returns create in paramC",
    r == "RESULT|3|4|movefile|{{selected_file}}|C:\Clients\{{Client}}|create", r)

; ---- case 4: Edit a movefile step ----
d := Dlg("Edit Step")
Check("case 4: Edit Step opened on the movefile row", d && ControlGetText(Combo(d, 1)) == "Move a file to a folder")
chk := Shown(d, "Button", "Create the folder if it's missing")
Check("...the create box is ticked from 'Create' (any case, trimmed)", chk && ControlGetChecked(chk))
Check("...the fields are the step's own (no prefill)", ControlGetText(Ed(d, 1)) == "{{Download}}"
    && ControlGetText(Ed(d, 2)) == "C:\Clients\Smith", ControlGetText(Ed(d, 1)))
if chk
    ControlSetChecked(0, chk)
PressCaption(d, "OK")
r := ProbeLine("RESULT|4|")
Check("...unticked, OK returns a blank paramC", r == "RESULT|4|4|movefile|{{Download}}|C:\Clients\Smith|", r)

; ---- case 5: Edit a waitfile step ----
d := Dlg("Edit Step")
Check("case 5: Edit Step on the waitfile row, seconds in the seconds box",
    d && ControlGetText(Combo(d, 1)) == "Wait for a new file (a download)" && ControlGetText(Ed(d, 3)) == "45"
    && ControlGetText(Ed(d, 1)) == "Scan" && ControlGetText(Ed(d, 2)) == "C:\Scans\*.pdf")
PressCaption(d, "OK")
r := ProbeLine("RESULT|5|")
Check("...OK returns it unchanged", r == "RESULT|5|4|waitfile|Scan|C:\Scans\*.pdf|45", r)

; ---- case 6: a prefill follows type changes, never what was typed ----
d := Dlg("Add Step")
Pick(d, "Rename a file")
Check("case 6: prefill on a type change", ControlGetText(Ed(d, 1)) == "{{Download}}", ControlGetText(Ed(d, 1)))
Pick(d, "Type text")
Check("...switching to Type text clears the prefill", ControlGetText(Ed(d, 1)) == "", ControlGetText(Ed(d, 1)))
ControlSetText("hello", Ed(d, 1))
Pick(d, "Move a file to a folder")
Check("...but never replaces typed text", ControlGetText(Ed(d, 1)) == "hello", ControlGetText(Ed(d, 1)))
PressCaption(d, "Cancel")
r := ProbeLine("RESULT|6|")
Check("...Cancel returns nothing", r == "RESULT|6|NONE", r)

; ---- case 7: existing step types keep their layout ----
d := Dlg("Add Step")
Pick(d, "Move a file to a folder")
Pick(d, "Open app / file / website")
Check("case 7: Open app gets Browse for File... back after a file row",
    Shown(d, "Button", "Browse for File...") && !Shown(d, "Button", "Browse for Folder..."))
Check("...and no create box", !Shown(d, "Button", "Create the folder if it's missing"))
Pick(d, "Wait (pause for milliseconds, or a random range like 600-1400)")
Check("...a Wait has no Insert Value row", !Shown(d, "Button", "Insert Value") && !ControlGetVisible(Combo(d, 3)))
Pick(d, "Ask me for input (asks before the run; types the answer here)")
Check("...nor does Ask", !Shown(d, "Button", "Insert Value"))
Pick(d, "Collect the selected text (saves it to the workflow's sheet)")
Check("...nor a Collect of the selection (no value box on show)", !Shown(d, "Button", "Insert Value"))
Pick(d, "Fill in a box by its label (types the value, then checks it took)")
Check("...a Fill has it, Grab and Pick, and its wide value box",
    Shown(d, "Button", "Insert Value") && Shown(d, "Button", "Grab a Window (3 sec)")
    && Shown(d, "Button", "Pick element (3 sec)") && ControlGetVisible(Ed(d, 3)))
Pick(d, "Type text")
Check("...Type text has it", Shown(d, "Button", "Insert Value"))
ControlSetText("abc", Ed(d, 1))
PressCaption(d, "OK")
r := ProbeLine("RESULT|7|")
Check("...and OK returns the plain Type step", r == "RESULT|7|4|text|abc||", r)

; ---- case 8: Insert Value before any box was clicked; a new value ----
d := Dlg("Add Step")
Check("case 8: Rename below a waitfile, nothing clicked yet", d && Pick(d, "Rename a file"))
ControlSetText("W-2", Ed(d, 2))
PickValue(d, "today's date")
PressCaption(d, "Insert Value")
Sleep(300)
Check("...the token goes at the END of the LAST value box (the new name), the file box untouched",
    ControlGetText(Ed(d, 2)) == "W-2{{date}}" && ControlGetText(Ed(d, 1)) == "{{Download}}",
    ControlGetText(Ed(d, 1)) " / " ControlGetText(Ed(d, 2)))
PickValue(d, "a new value I'll type each time...")
PressCaption(d, "Insert Value")
nv := Dlg("New Value")
Check("...a new value asks for its name in a native dialog", nv && AnyCtl(nv, "Button", "OK")
    && AnyCtl(nv, "Button", "Cancel"))
if nv {
    Press(nv, AnyCtl(nv, "Button", "OK"))                  ; blank name
    Sleep(300)
    Check("...a blank name is refused in the dialog, which stays open",
        WinExist("ahk_id " nv) && AnyCtl(nv, "Static", "Type a short name for the value, like Client."))
    ControlSetText("Date", OfClass(nv, "Edit")[1])
    Press(nv, AnyCtl(nv, "Button", "OK"))
    Sleep(300)
    Check("...a built-in's name is refused",
        WinExist("ahk_id " nv) && AnyCtl(nv, "Static", '"Date" is one of VoiceKit' "'" 's own values ' dash ' pick another name.'))
    ControlSetText(" Tax Year ", OfClass(nv, "Edit")[1])
    Press(nv, AnyCtl(nv, "Button", "OK"))
    WinWaitClose("ahk_id " nv, , 5)
    Sleep(300)
}
Check("...OK inserts {{Tax Year}} where the last insert left the caret",
    ControlGetText(Ed(d, 2)) == "W-2{{date}}{{Tax Year}}", ControlGetText(Ed(d, 2)))
PickValue(d, "a new value I'll type each time...")
PressCaption(d, "Insert Value")
if (nv := Dlg("New Value")) {
    Press(nv, AnyCtl(nv, "Button", "Cancel"))
    WinWaitClose("ahk_id " nv, , 5)
    Sleep(300)
}
Check("...Cancel inserts nothing", ControlGetText(Ed(d, 2)) == "W-2{{date}}{{Tax Year}}", ControlGetText(Ed(d, 2)))
PressCaption(d, "OK")
r := ProbeLine("RESULT|8|")
Check("...OK returns the step", r == "RESULT|8|4|renamefile|{{Download}}|W-2{{date}}{{Tax Year}}|", r)

; ---- case 9: a Fill's value box is the last value box ----
d := Dlg("Add Step")
Check("case 9: a Fill, nothing clicked", d && Pick(d, "Fill in a box by its label (types the value, then checks it took)"))
ControlSetText("Tax App", Ed(d, 1))
ControlSetText("Amount", Ed(d, 2))
PickValue(d, "Client")
PressCaption(d, "Insert Value")
Sleep(300)
Check("...Insert Value fills the VALUE box", ControlGetText(Ed(d, 3)) == "{{Client}}"
    && ControlGetText(Ed(d, 1)) == "Tax App" && ControlGetText(Ed(d, 2)) == "Amount",
    ControlGetText(Ed(d, 1)) " / " ControlGetText(Ed(d, 2)) " / " ControlGetText(Ed(d, 3)))
PressCaption(d, "Cancel")
r := ProbeLine("RESULT|9|")
Check("...Cancel returns nothing", r == "RESULT|9|NONE", r)

; ---- case 10: a password input takes no suggested answer ----
d := Dlg("Add Step")
Check("case 10: Ask for a password with a suggestion", d && Pick(d, "Ask me for input (asks before the run; types the answer here)"))
ControlSetText("Portal password", Ed(d, 1))
ControlSetText("Kx81!zz", Ed(d, 2))
PressCaption(d, "OK")
mb := TakeMsgBox()
Check("...OK refuses it: a password is never saved", InStr(mb, "A password is never saved, so it can't have a suggested answer."), mb)
Check("...and the dialog stays open", WinExist("ahk_id " d))
if WinExist("ahk_id " d)             ; (a dialog that closed has nothing left to press)
    try {
        ControlSetText("", Ed(d, 2))
        PressCaption(d, "OK")
    }
r := ProbeLine("RESULT|10|")
Check("...with the box emptied, OK returns the ask step with no suggestion", r == "RESULT|10|4|ask|Portal password||", r)

done := ProbeLine("DONE", 5000)
Check("the child finished without an error", done == "DONE", done)
if (childPid && ProcessExist(childPid))
    ProcessClose(childPid)
childPid := 0

; ---------- 3. the real TestRun, lifted ----------------------------------
lifted := ""
for fn in ["UndefinedVarsOk", "TestRun", "BlockBalanceError"] {
    if RegExMatch(src, "ms)^" fn "\(.*?^\}", &m)
        lifted .= m[0] "`n`n"
    else
        Check("lift: found " fn " in WorkflowStudio.ahk", false)
}
driver2 := RegExMatch(me, "s)CHILD2-BEGIN\R(.*?)\R;\s*CHILD2-END", &m) ? m[1] : ""
Check("lift: found the TestRun driver at the end of this file", driver2 != "")
DirCreate(fx "\watch")
probeOut := fx "\probe2.out"
probe2 := fx "\studio-probe2.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' root '\lib\_Common.ahk"' "`n"
    . '#Include "' root '\lib\Workflow.ahk"' "`n"
    . '#Include "' root '\lib\Theme.ahk"' "`n"
    . 'global probeOut := "' probeOut '"' "`n"
    . 'global fx := "' fx '"' "`n"
    . 'wfDownloadsOverride := "' fx '\Downloads"' "`n"
    . 'wfLogFolder := "' fx '\logs"' "`n"
    . lifted . driver2 "`n", probe2, "UTF-8")
Run('"' A_AhkPath '" /ErrorStdOut /include "' root '\lib\ValidateWarnings.ahk" "' probe2 '"', fx, "Hide", &childPid)
t1 := ProbeLine("T1|", 20000)
tp := StrSplit(t1, "|")
Check("TestRun: Esc ends a 30-second waitfile quickly, as 'stopped'",
    tp.Length >= 6 && tp[2] < 6000 && tp[3] == "stopped", t1)
Check("...the abort hook is put back and the Studio shown again",
    tp.Length >= 6 && tp[4] == "1" && tp[5] == "1", t1)
Check("...the Esc hotkey was switched on for the test and off after it",
    tp.Length >= 6 && tp[6] == "~$Esc:On,~$Esc:Off", t1)
Check("...the status line says the test was stopped",
    ProbeLine("SB1|") == "SB1|Test stopped " dash " you pressed Esc.", ProbeLine("SB1|"))
t2 := ProbeLine("T2|", 20000)
tp := StrSplit(t2, "|")
Check("TestRun: a second Test press while one runs is refused at once, nothing nested",
    tp.Length >= 5 && tp[2] < 400 && tp[3] == "A test is already running " dash " press Esc to stop it."
    && tp[4] == "0", t2)
Check("...and the first test still ends by its Esc, everything put back",
    tp.Length >= 7 && tp[5] == "stopped" && tp[6] == "1" && tp[7] == "~$Esc:On,~$Esc:Off", t2)
done := ProbeLine("DONE", 5000)
Check("the TestRun child finished without an error", done == "DONE", done)
if (childPid && ProcessExist(childPid))
    ProcessClose(childPid)
childPid := 0
try DirDelete(fx, true)
try DirDelete(wfLogFolder, true)
TestEnd()

/* The child's driver, appended after the lifted StepDialog (never run here).
CHILD-BEGIN
; A real error must not become an AutoHotkey dialog (or a line in the dev
; tree's logs): note it for the suite and leave.
OnError(LogUncaughtError, 0)
OnError(ProbeError)
ProbeError(e, mode) {
    PW("ERROR|" e.Message " (line " e.Line ")")
    ExitApp(9)
}
; Every line this child writes goes through here: the suite reads the same
; file while it polls, and a write that meets its read throws -- so retry.
PW(s) {
    global probeOut
    loop 50 {
        try {
            FileAppend(s "`n", probeOut, "UTF-8")
            return
        }
        Sleep(20)
    }
}
global g := Gui("+AlwaysOnTop", "VK Studio Probe Owner " DllCall("GetCurrentProcessId"))
g.Show("x0 y0 w240 h60 NoActivate")
dialogOpen := false
steps := []
PW("ARRAYS|" typeIds.Length "|" typeConds.Length "|" typeLabels.Length)
for i, id in typeIds
    if (id = "waitfile" || id = "renamefile" || id = "movefile")
        PW("ROW|" id "|" typeConds[i] "|" typeLabels[i])
cases := [
    {steps: [["fill", "Tax App", "Amount", "{{Client}}"]], ex: "", above: 1},
    {steps: [["waitfile", "Scan", "", ""], ["text", "x", "", ""]], ex: "", above: 2},
    {steps: [], ex: "", above: 0},
    {steps: [], ex: ["movefile", "{{Download}}", "C:\Clients\Smith", " Create "], above: 0},
    {steps: [], ex: ["waitfile", "Scan", "C:\Scans\*.pdf", "45"], above: 0},
    {steps: [["waitfile", "Download", "", ""]], ex: "", above: 1},
    {steps: [], ex: "", above: 0},
    {steps: [["waitfile", "Download", "", ""]], ex: "", above: 1},
    {steps: [["ask", "Client", "", ""]], ex: "", above: 1},
    {steps: [], ex: "", above: 0}]
for k, cs in cases {
    steps := cs.steps
    r := StepDialog(cs.ex, cs.above)
    PW("RESULT|" k "|" (IsObject(r) ? r.Length "|" r[1] "|" r[2] "|" r[3] "|" r[4] : "NONE"))
}
PW("DONE")
ExitApp
; CHILD-END

The TestRun child's driver (after the lifted TestRun, UndefinedVarsOk and
BlockBalanceError). Hotkey, SB and StopRecording are replaced by recorders
(a script's own function replaces a built-in of that name): no real hotkey
is registered, the Esc press is the recorded callback, called directly.
CHILD2-BEGIN
OnError(LogUncaughtError, 0)
OnError(ProbeError)
ProbeError(e, mode) {
    PW("ERROR|" e.Message " (line " e.Line ")")
    ExitApp(9)
}
; Every line this child writes, retried (the suite polls the same file).
PW(s) {
    global probeOut
    loop 50 {
        try {
            FileAppend(s "`n", probeOut, "UTF-8")
            return
        }
        Sleep(20)
    }
}
global g := Gui("+AlwaysOnTop", "VK Studio TestRun Owner " DllCall("GetCurrentProcessId"))
g.Show("x0 y0 w240 h60 NoActivate")
global steps := [], currentPhrase := "", wfRunName := "", wfSelection := ""
global hotLog := "", escFn := "", lastSB := ""
wfTrayOff := true
wfRunQuiet := true
wfFilePollMs := 50
Hotkey(key, action := "", opts := "") {
    global hotLog, escFn
    if IsObject(action)
        escFn := action
    hotLog .= (hotLog != "" ? "," : "") key ":" (IsObject(action) ? opts : action)
}
StopRecording(review := true) {
}
SB(t) {
    global lastSB
    lastSB := t
}
PressEsc() {
    global escFn
    if IsObject(escFn)
        escFn.Call()
}
Visible() => DllCall("IsWindowVisible", "ptr", g.Hwnd) ? 1 : 0
sentinel := (*) => false
wfRunAbortCheck := sentinel

; T1: a 30-second waitfile on an empty folder; Esc after 1.5 s.
steps := [["waitfile", "D", fx "\watch", "30"]]
t0 := A_TickCount
SetTimer(PressEsc, -1500)
TestRun()
PW("T1|" (A_TickCount - t0) "|" WfRunOutcome() "|" (wfRunAbortCheck == sentinel ? 1 : 0) "|" Visible() "|" hotLog)
PW("SB1|" lastSB)

; T2: Test pressed again 100 ms in (still before the Studio hides).
hotLog := "", escFn := ""
inner := ""
Second() {
    global inner, lastSB
    t := A_TickCount
    TestRun()
    inner := (A_TickCount - t) "|" lastSB "|" Visible()
}
t0 := A_TickCount
SetTimer(Second, -100)
SetTimer(PressEsc, -1500)
TestRun()
PW("T2|" inner "|" WfRunOutcome() "|" (wfRunAbortCheck == sentinel ? 1 : 0) "|" hotLog)
PW("DONE")
ExitApp
; CHILD2-END
*/
