#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for what the Workflow Studio does around a recording take
;  (macros\WorkflowStudio.ahk):
;
;  - Take metadata: every step pushed during a take gets {tick, hwnd} in
;    recMeta (RecPush), the three in-place rewrites (double-click, the
;    Explorer "Open" rewrite, the drag) keep it, a text step's tick is its
;    last character's, and nothing is pushed or rewritten once the take
;    has ended -- not even by a hook whose label dialog was up at Stop.
;  - Downloads during the take: the poll runs every 4th RecTick before
;    every early return (raw mode, same window), backs off to every 40th
;    after a poll over 50 ms; a browser's Save As box (class #32770 of a
;    browser's process) is noted, nothing else is.
;  - Stop: StopRecording / RecFinishTake with stand-ins for the three
;    libraries and the dialog -- the order (file steps, tidy, dialog,
;    save), every option the dialog gets, the steps list and the autosave
;    while the dialog is up and after it, raw mode, review off, an empty
;    take, a failing library, a tidy-up that leaves nothing, Keep Editing
;    remembering the typed name, Stop while the ask label dialog is open.
;  - The REAL libraries and the REAL Recording Finished dialog once, driven
;    from here: a download into a %TEMP% Downloads folder becomes a
;    "Wait for a new file" step whose name doesn't collide with the
;    earlier steps' Download, the dialog refuses a name of one of
;    VoiceKit's own tools and a name whose "open loop" phrase another
;    automation has (its sentence fits the dialog's message line,
;    measured with the dialog's font), and Save gets the cleaned name.
;  - WorkflowNameProblem against a sandboxed install root and a sandboxed
;    Start Menu folder (VoiceMacrosDir), and Save's name rules by a table
;    of names (the outcomes the code before this change gave for the same
;    names): a new name whose "loop <name>" entry exists is refused, a
;    workflow saved before (its steps file or its stub) and a name with
;    only its own "<name>" entry are not.
;  - Where things sit in the source (read, not run): the poll and the Save
;    As check in RecTick, the Downloads watch in StartRecording, the first
;    statement of StopRecording, which callers review, the includes.
;
;  The Studio is never launched (#SingleInstance Force would kill an open
;  Studio): its functions are LIFTED out of the source into throwaway child
;  scripts in %TEMP%, with stand-ins for what they call, the way
;  tests\studio-recorder-selftest.ahk does. Each child writes
;  CHECK|<1 or 0>|<name>|<detail> lines (retried), relayed here. Fixture
;  names are made up (Smith, James, Zebra Holdings).
;
;  ASCII only. Writes PASS/FAIL to studio-stop-selftest.result.
; ============================================================
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("studio-stop-selftest")
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-studio-stop-" myPid
try DirDelete(fx, true)
DirCreate(fx)
childPid := 0, boxPids := []
OnExit(Cleanup)
Cleanup(*) {            ; returns 0: a non-zero OnExit return would veto the exit
    global childPid, boxPids, fx
    if (childPid && ProcessExist(childPid))
        RunWait('taskkill /T /F /PID ' childPid, , "Hide")
    for p in boxPids
        if ProcessExist(p)
            ProcessClose(p)
    Sleep(200)
    try DirDelete(fx, true)
    return 0
}
DASH := Chr(0x2014)

; ---- lift the functions out of the sources ----
root := A_ScriptDir "\.."
src := FileRead(root "\macros\WorkflowStudio.ahk", "UTF-8")
common := FileRead(root "\lib\_Common.ahk", "UTF-8")
LiftFrom(text, names, what) {
    out := ""
    for fn in names {
        if RegExMatch(text, "ms)^" fn "\([^\r\n]*\{\h*\R.*?^\}", &m)     ; the definition, not a call
            out .= m[0] "`n`n"
        else
            Check("lift: found " fn " in " what, false)
    }
    return out
}
Lift(names) => LiftFrom(src, names, "WorkflowStudio.ahk")
me := FileRead(A_ScriptFullPath, "UTF-8")
Block(tag) => RegExMatch(me, "s)" tag "-BEGIN\R(.*?)\R;\s*" tag "-END", &m) ? m[1] : ""
drvCommon := Block("CHILDCOMMON"), drvN := Block("CHILDN"), drvK := Block("CHILDK")
drvS := Block("CHILDS"), drvR := Block("CHILDR"), boxSrc := Block("BOX")
Check("lift: found every child driver at the end of this file", drvCommon != "" && drvN != "" && drvK != ""
    && drvS != "" && drvR != "" && boxSrc != "")
Head := "#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
Inc(names*) {
    global root
    s := ""
    for n in names
        s .= '#Include "' root '\lib\' n '.ahk"' "`n"
    return s
}

; Run a child to its end (warnings to stdout, never a dialog) and relay it.
RunChild(path, args, timeoutS := 90) {
    global childPid
    StartChild(path, args)
    ProcessWaitClose(childPid, timeoutS)
    if ProcessExist(childPid) {
        RunWait('taskkill /T /F /PID ' childPid, , "Hide")
        SplitPath(path, &nm)
        Check("child " nm " finished", false, "killed after " timeoutS " s")
    }
    childPid := 0
    return Relay(path)
}
StartChild(path, args) {
    global childPid, fx, root
    try FileDelete(path ".out")
    cmd := '"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 /include "' root '\lib\ValidateWarnings.ahk" "'
        . path '" "' path '.out" ' args ' 2> "' path '.err""'
    Run(cmd, fx, "Hide", &childPid)
}
ChildText(path) {
    txt := ""
    try txt := FileRead(path ".out", "UTF-8")
    return txt
}
Relay(path) {
    txt := ChildText(path), err := ""
    try err := FileRead(path ".err", "UTF-8")
    n := 0
    for ln in StrSplit(StrReplace(txt, "`r"), "`n") {
        p := StrSplit(ln, "|", , 4)
        if (p.Length >= 3 && p[1] = "CHECK")
            Check(p[3], p[2] = "1", p.Length >= 4 ? p[4] : ""), n += 1
        else if (p.Length >= 2 && p[1] = "INFO")
            Say("INFO  " p[2])
    }
    ok := InStr(txt, "DONE|")
    SplitPath(path, &nm)
    Check("child " nm " ran its checks to the end", ok, ok ? "" : Trim(err) != "" ? err : SubStr(txt, -300))
    return n
}

; ---------- 1. where things sit in the source ----------------------------
Body(fn) => RegExMatch(src, "ms)^" fn "\([^\r\n]*\{\h*\R(.*?)^\}", &m) ? m[1] : ""
bTick := Body("RecTick"), bStart := Body("StartRecording"), bStop := Body("StopRecording")
pFlush := InStr(bTick, "FlushTypedText()"), pPoll := InStr(bTick, "RecPollDownloads()")
pRaw := InStr(bTick, "if optRawInput"), pSame := InStr(bTick, "hwnd = recLastHwnd")
Check("RecTick: the download poll comes after the idle flush and before the raw-mode and same-window returns"
    , pFlush && pPoll > pFlush && pPoll < pRaw && pRaw < pSame, pFlush " " pPoll " " pRaw " " pSame)
pWarm := InStr(bTick, "RecWarmBrowser(")
Check("...and after the browser warm-up (neither skips the other)", pWarm && pWarm < pPoll, pWarm " " pPoll)
pLet := InStr(bTick, "recLastHwnd := hwnd"), pSave := InStr(bTick, "RecNoteSaveAs("), pClass := InStr(bTick, "ClassifyWindow(")
Check("RecTick: the Save As check runs once a NEW window is let through, before it is classified"
    , pSame < pLet && pLet < pSave && pSave < pClass, pLet " " pSave " " pClass)
pTabs := InStr(bStart, "CloseBrowserTabs()"), pBegin := InStr(bStart, "RecFilesBegin(dl)")
pHook := InStr(bStart, "StartKeyHook()"), pAsk := InStr(bStart, "Add recorded steps")
Check("StartRecording: the Downloads watch starts after the append question and closing the tabs, before the key hook"
    , pAsk && pTabs && pBegin > pTabs && pTabs > pAsk && pBegin < pHook, pAsk " " pTabs " " pBegin " " pHook)
Check("...not in raw-input mode, and not on a network drive (noted instead)", RegExMatch(bStart
    , "if !optRawInput \{\R\s*dl := WfDownloadsDir\(\)\R\s*if !RecDownloadsLocal\(dl\)\R\s*recFilesSkipped := true\R\s*else\R\s*try recFiles := RecFilesBegin\(dl\)"))
Check("StartRecording does nothing while Recording Finished is up", RegExMatch(bStart, "^\s*global [^\r\n]*\R(\s*global [^\r\n]*\R)*\s*if \(recording \|\| recReviewing\)"))
bFin := Body("RecFinishTake")
Check("RecFinishTake: recReviewing is on exactly while the dialog is up"
    , RegExMatch(bFin, "s)recReviewing := true\R\s*try r := RecReviewDialog\(.*?\R\s*finally recReviewing := false"), "")
Check("F9 and Del act only while the Studio takes input (not under a modal dialog)"
    , InStr(src, "#HotIf WinActive(`"ahk_id `" g.Hwnd) && DllCall(`"IsWindowEnabled`", `"ptr`", g.Hwnd)`nF9:: StartRecording()"))
pHide := InStr(bStart, "g.Hide()", , , -1), pT0 := InStr(bStart, "recStartTick := A_TickCount")
Check("StartRecording: recStartTick is set right after the Studio hides, before the warm-up"
    , pHide && pT0 > pHide && pT0 < InStr(bStart, "RecWarmAll()"), pHide " " pT0)
first := RegExMatch(bStop, "s)if !recording\R\s*return\R\s*(?:;[^\r\n]*\R\s*)*([^\r\n]+)", &m) ? Trim(m[1]) : ""
Check("StopRecording: stopTick and recording := false are its first statement", first == "stopTick := A_TickCount, recording := false", first)
Check("StopRecording: the flow function is called only with review and a take", RegExMatch(bStop
    , "if \(review && steps\.Length > recStartCount\) \{\R\s*RecFinishTake\(stopTick\)"))
StrCount(h, n) => (StrLen(h) - StrLen(StrReplace(h, n))) // StrLen(n)
Check("the REC bar's Stop and Ctrl+Alt+Shift+X review the take", StrCount(src, "StopRecording(true)") = 2
    && InStr(src, "^!+x:: StopRecording(true)") && InStr(src, "btnStop.OnEvent(`"Click`", (*) => StopRecording(true))"))
Check("Test, Save and closing the Studio don't", InStr(Body("TestRun"), "StopRecording(false)")
    && InStr(Body("SaveWorkflow"), "StopRecording(false)") && InStr(Body("CloseStudio"), "StopRecording(false)")
    && StrCount(src, "StopRecording(false)") = 3 && !InStr(src, "StopRecording()"))
bad := ""
for fn in ["RecClick", "RecDragEnd", "RecHover", "RecAskInput", "RecCollect", "RecKeyDown", "RecChar", "FlushTypedText"
        , "RecTick", "RecMarkPause", "RecEnsureMax", "RecFocusIfNew", "RecDeferredMax", "StopRecording", "RecFinishTake"] {
    b := Body(fn)
    if (b = "" || InStr(b, "steps.Push(") || InStr(b, "steps.RemoveAt(") || InStr(b, "steps.InsertAt(")
            || RegExMatch(b, "steps\[[^\]]+\](\[[^\]]+\])?\s*:="))
        bad .= fn " "
}
Check("during a take only RecPush adds a step and only RecRewrite changes one in place", bad = "", bad)
pW := InStr(src, "#Include `"%A_ScriptDir%\..\lib\Workflow.ahk`""), pT := InStr(src, "#Include `"%A_ScriptDir%\..\lib\Theme.ahk`"")
pF := InStr(src, "#Include `"%A_ScriptDir%\..\lib\RecFiles.ahk`""), pTi := InStr(src, "#Include `"%A_ScriptDir%\..\lib\RecTidy.ahk`"")
pRv := InStr(src, "#Include `"%A_ScriptDir%\..\lib\RecReview.ahk`"")
Check("the Studio includes the three recorder libraries after Workflow.ahk and Theme.ahk"
    , pW && pT && pF > pW && pF > pT && pTi > pF && pRv > pTi, pW " " pT " " pF " " pTi " " pRv)

; ---------- 2. the name rules (child N) ------------------------------------
Say("about to: child N (WorkflowNameProblem, Save's name rules)")
sbox := fx "\root"
DirCreate(sbox "\macros")
DirCreate(sbox "\workflows")
FileAppend("; a hand-written macro`n", sbox "\macros\Handmade.ahk", "UTF-8")
FileAppend("; a hand-written macro`n", sbox "\macros\AVeryLongHandmadeAutomationName.ahk", "UTF-8")
FileAppend("; Generated by Workflow Studio`n", sbox "\macros\OldFlow.ahk", "UTF-8")
FileAppend("; Generated by Workflow Studio`n", sbox "\macros\Existing.ahk", "UTF-8")
FileAppend("text|x||`n", sbox "\workflows\Existing.steps.txt", "UTF-8")
FileAppend("; a hand-written macro`n", sbox "\macros\ExistingHand.ahk", "UTF-8")
FileAppend("text|x||`n", sbox "\workflows\ExistingHand.steps.txt", "UTF-8")
; The Start Menu folder the children see (VoiceMacrosDir(sandbox)): a
; launch macro answering "open loop Smith Filing" and one with a long name;
; the loop entries of a saved workflow (Existing) and of one whose stub
; alone is there (Old Flow); a plain "James Filing" entry with no loop one.
vm := fx "\Voice Macros"
DirCreate(vm)
for nm in ["loop Smith Filing", "loop Zebra Holdings Tax Return", "loop Existing", "loop Old Flow", "James Filing"]
    FileAppend("not a real shortcut", vm "\" nm ".lnk")
childN := fx "\stop-n.ahk"
FileAppend(Head . LiftFrom(common, ["CleanPhrase", "SpaceOut", "IsReservedName", "VkDeleteProtected", "VkBuiltinTools"
        , "VkEditableTools", "IsWorkflowStub", "VoiceMacrosDir"], "_Common.ahk")
    . Lift(["WorkflowNameProblem", "SaveWorkflow", "SavedWorkflowBase"])
    . drvCommon "`n" drvN "`n", childN, "UTF-8")
RunChild(childN, '"' sbox '" new "' vm '"')

; ---------- 3. pushes, rewrites, the poll, Save As (child K) ----------------
Say("about to: child K (take metadata, the download poll, the Save As box)")
; three throwaway windows: a standard dialog and a plain window of a process
; NAMED chrome.exe (a copy of AutoHotkey), and a standard dialog of AutoHotkey
FileCopy(A_AhkPath, fx "\chrome.exe", true)
FileAppend(Head . boxSrc "`n", fx "\box.ahk", "UTF-8")
Box(exe, kind) {
    global fx, boxPids
    tag := kind "-" A_TickCount
    Run('"' exe '" "' fx '\box.ahk" ' kind ' ' tag, fx, , &p)
    boxPids.Push(p)
    return WinWait("VK Stop Box " tag " ahk_pid " p, , 10)
}
hFakeDlg := Box(fx "\chrome.exe", "dialog")
hFakeWin := Box(fx "\chrome.exe", "window")
hAhkDlg := Box(A_AhkPath, "dialog")
Check("the three throwaway windows opened", hFakeDlg && hFakeWin && hAhkDlg, hFakeDlg " " hFakeWin " " hAhkDlg)
childK := fx "\stop-k.ahk"
FileAppend(Head . Lift(["RecPush", "RecRewrite", "RecMarkPause", "RecClick", "RecDragEnd", "RecHover", "RecKeyDown"
        , "RecChar", "FlushTypedText", "RecTick", "RecFocusIfNew", "RecEnsureMax", "RecDeferredMax", "RecAskInput"
        , "RecCollect", "RecPollDownloads", "RecQpcMs", "RecBrowserExes", "RecIsSaveAsBox", "RecNoteSaveAs"
        , "RecDownloadsLocal", "RecPwEditKey", "RecPwStartKey"])
    . drvCommon "`n" drvK "`n", childK, "UTF-8")
RunChild(childK, hFakeDlg " " hFakeWin " " hAhkDlg)
for p in boxPids
    if ProcessExist(p)
        ProcessClose(p)
boxPids := []

; ---------- 4. Stop, with stand-ins for the libraries (child S) ------------
Say("about to: child S (the Stop flow with stand-ins)")
childS := fx "\stop-s.ahk"
FileAppend(Head . Inc("_Common", "Workflow", "Theme")
    . Lift(["StopRecording", "RecFinishTake", "RecStopHint", "RecPositionNote", "RecStepCopy", "RecStepsCopy", "RecJoin"
        , "RecStepsOk", "RecValueNames", "RecDefinedNames", "RecCloseLabelDialog", "RecPush", "FlushTypedText"
        , "WriteAutosave", "WorkflowNameProblem", "RecAskInput", "AskLabelDialog", "NewWorkflowState"])
    . drvCommon "`n" drvS "`n", childS, "UTF-8")
RunChild(childS, '"' fx '" "' sbox '" "' vm '"')

; ---------- 5. the real libraries and the real dialog (child R) ------------
Say("about to: child R (real libraries, the real Recording Finished dialog)")
DirCreate(fx "\Downloads")
FileAppend("an older file", fx "\Downloads\James old.pdf", "UTF-8")
childR := fx "\stop-r.ahk"
FileAppend(Head . Inc("_Common", "Workflow", "Theme", "RecFiles", "RecTidy", "RecReview")
    . Lift(["StartRecording", "StopRecording", "RecFinishTake", "RecStopHint", "RecPositionNote", "RecStepCopy"
        , "RecStepsCopy", "RecJoin", "RecStepsOk", "RecValueNames", "RecDefinedNames", "RecCloseLabelDialog", "RecPush"
        , "FlushTypedText", "WriteAutosave", "WorkflowNameProblem", "RecPollDownloads", "RecQpcMs", "RecDownloadsLocal"])
    . drvCommon "`n" drvR "`n", childR, "UTF-8")
StartChild(childR, '"' fx '" "' sbox '" "' vm '"')
ChildLine(path, prefix, timeoutMs := 15000) {
    start := A_TickCount
    loop {
        for ln in StrSplit(StrReplace(ChildText(path), "`r"), "`n")
            if (InStr(ln, prefix) = 1)
                return ln
        if (A_TickCount - start > timeoutMs)
            return ""
        Sleep(100)
    }
}
Ctls(dlg) {
    out := []
    try for h in WinGetControlsHwnd("ahk_id " dlg) {
        c := {h: h, cls: WinGetClass("ahk_id " h), text: "", vis: false, style: 0}
        try c.text := ControlGetText(h)
        try c.vis := ControlGetVisible(h)
        try c.style := ControlGetStyle(h)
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
MsgText(dlg) {
    last := ""
    for c in Ctls(dlg)
        if (c.cls = "Static")
            last := c.text
    return last
}
Press(dlg, h) {
    id := DllCall("GetDlgCtrlID", "ptr", h, "int")
    PostMessage(0x111, id, h, , "ahk_id " dlg)
    Sleep(400)
}
; Does the dialog's message line (its last Static) hold its text? Measured
; with a font made here as the dialog makes it (Segoe UI 10 at this
; screen's DPI), word-wrapped at the control's width, no prefix
; characters (the control is SS_NOPREFIX). need/have: heights in pixels.
MsgFits(dlg, &need := 0, &have := 0) {
    last := 0
    for c in Ctls(dlg)
        if (c.cls = "Static")
            last := c
    if !IsObject(last)
        return false
    ControlGetPos(, , &w, &h, last.h)
    hf := DllCall("CreateFontW", "int", -Round(10 * A_ScreenDPI / 72), "int", 0, "int", 0, "int", 0, "int", 400
        , "uint", 0, "uint", 0, "uint", 0, "uint", 1, "uint", 0, "uint", 0, "uint", 5, "uint", 0, "str", "Segoe UI", "ptr")
    hdc := DllCall("GetDC", "ptr", 0, "ptr")
    old := DllCall("SelectObject", "ptr", hdc, "ptr", hf, "ptr")
    r := Buffer(16, 0), NumPut("int", w, r, 8)
    DllCall("DrawTextW", "ptr", hdc, "wstr", last.text, "int", -1, "ptr", r, "uint", 0x400 | 0x10 | 0x800)  ; CALCRECT|WORDBREAK|NOPREFIX
    DllCall("SelectObject", "ptr", hdc, "ptr", old)
    DllCall("ReleaseDC", "ptr", 0, "ptr", hdc)
    DllCall("DeleteObject", "ptr", hf)
    need := NumGet(r, 12, "int"), have := h
    return NumGet(r, 8, "int") <= w && need <= have
}
pidLn := ChildLine(childR, "PID|")
gLn := ChildLine(childR, "G|")
rPid := pidLn != "" ? Integer(StrSplit(pidLn, "|")[2]) : 0
gHwnd := gLn != "" ? Integer(StrSplit(gLn, "|")[2]) : 0
d := rPid ? WinWait("Recording Finished ahk_class AutoHotkeyGUI ahk_pid " rPid, , 20) : 0
Check("real dialog: Recording Finished opened in the child", d, d ? "" : pidLn " / " gLn " / " SubStr(ChildText(childR), -300))
if d {
    Sleep(500)
    Check("...owned by the Studio window, which is showing", DllCall("GetWindow", "ptr", d, "uint", 4, "ptr") = gHwnd
        && DllCall("IsWindowVisible", "ptr", gHwnd), gHwnd)
    Check("...the tidied take with its download wait: Recorded 3 steps.", Shown(d, "Static", "Recorded 3 steps."))
    notesTxt := "", nameBox := 0
    for c in Ctls(d)
        if (c.cls = "Edit")
            (c.style & 0x800) ? (notesTxt := c.text) : (nameBox := c.h)
    Check("...the notes box says a download was seen", InStr(notesTxt, "Saw a download " DASH " added a `"Wait for a new file`" step.") = 1
        , notesTxt)
    Check("...no value to tick, the name box there, and the keep box", nameBox && Shown(d, "Static", "Name it:")
        && Shown(d, "Button", "Keep every step exactly as recorded"))
    ControlSetText("workflow studio", nameBox)
    Sleep(200)
    Press(d, Shown(d, "Button", "Save"))
    Check("...a name of one of VoiceKit's own tools is refused there, by WorkflowNameProblem"
        , MsgText(d) == '"Workflow Studio" is one of VoiceKit' Chr(39) 's own tools ' DASH ' pick another name.'
        && WinExist("ahk_id " d), MsgText(d))
    ControlSetText("Zebra Holdings Tax Return", nameBox)
    Sleep(200)
    Press(d, Shown(d, "Button", "Save"))
    LOOPMSG := 'The phrase "open loop Zebra Holdings Tax R' Chr(0x2026) '" is already taken ' DASH ' pick another name.'
    Check("...a new name whose `"open loop`" phrase another automation answers is refused there with the same sentence"
        , MsgText(d) == LOOPMSG && WinExist("ahk_id " d), MsgText(d))
    ; Saved instead of refused, the dialog is gone: the checks left on it fail
    ; rather than touch a closed window.
    open := WinExist("ahk_id " d), need := 0, have := 0
    Check("...and the sentence (a name cut at 20 characters) fits the message line at " A_ScreenDPI " dpi"
        , open && MsgFits(d, &need, &have), open ? need " needed, " have " there" : "the dialog closed")
    Say("INFO  the loop-phrase sentence in the dialog: " StrLen(LOOPMSG) " characters, " need " of " have " px high at " A_ScreenDPI " dpi")
    if open {
        ControlSetText("  zebra   holdings! ", nameBox)
        Sleep(200)
        Press(d, Shown(d, "Button", "Save"))
    }
}
done := ChildLine(childR, "DONE|", 20000)
if (childPid && ProcessExist(childPid))
    ProcessWaitClose(childPid, 10)
if (childPid && ProcessExist(childPid))
    RunWait('taskkill /T /F /PID ' childPid, , "Hide")
childPid := 0
Relay(childR)

TestEnd()

/* The child drivers, appended after the lifted functions (never run here).

Shared by every child: its output file (first argument), the retried
writer and the error trap.
CHILDCOMMON-BEGIN
global outFile := A_Args[1]
OnError(ChildErr)
ChildErr(e, mode) {
    Out(0, "no error in the child", e.Message " (line " e.Line ")")
    ExitApp(9)
}
; every line goes through here, retried: the suite may be reading the file
Emit2(line) {
    global outFile
    loop 50 {
        try {
            FileAppend(line "`n", outFile, "UTF-8")
            return
        }
        Sleep(20)
    }
}
Out(ok, name, detail := "") {
    Emit2("CHECK|" (ok ? 1 : 0) "|" name "|" StrReplace(StrReplace(StrReplace(detail, "`r", ""), "`n", " "), "|", "/"))
    return ok
}
Info(t) => Emit2("INFO|" t)
; steps as one line: fields joined by "|", steps by " // "
Ser(list) {
    s := ""
    if !(list is Array)
        return "<" Type(list) ">"
    for i, st in list {
        f := ""
        if (st is Array)
            loop 4
                f .= (A_Index > 1 ? "|" : "") ((A_Index <= st.Length && st.Has(A_Index)) ? st[A_Index] : "")
        else
            f := "<" Type(st) ">"
        s .= (i > 1 ? " // " : "") f
    }
    return s
}
Names(list) {
    s := ""
    if !(list is Array)
        return "<" Type(list) ">"
    for i, v in list
        s .= (i > 1 ? "," : "") v
    return s
}
CopyList(list) {
    out := []
    for s in list
        out.Push([s[1], s[2], s[3], s[4]])
    return out
}
; CHILDCOMMON-END

Child N: WorkflowNameProblem and Save's name rules (lifted SaveWorkflow,
WorkflowNameProblem, SavedWorkflowBase and five _Common helpers; no
_Common include, so nothing can reach the real Start Menu). The second
argument is the sandboxed install root; the third is "new" (this Studio)
or "old" (a SaveWorkflow from before this change, for the comparison).
CHILDN-BEGIN
global root := A_Args[2], which := A_Args.Length >= 3 ? A_Args[3] : "new"
VoiceMacrosDir(A_Args[4])                   ; the sandboxed Start Menu folder, never the real one
global steps := [["text", "Smith", "", ""]], dirty := true, currentPhrase := "", recPendingName := ""
global g := {Hwnd: 0}, msgs := [], asked := 0, confirmAnswer := true, nextName := "", nameDefault := "-", lastSB := ""
StopRecording(review := true) {
}
SB(t) {
    global lastSB
    lastSB := t
}
BlockBalanceError(s) => ""
UndefinedVarsOk(s) => true
MsgBox(text := "", title := "", opts := "") {
    global msgs
    msgs.Push(text)
    return "OK"
}
SaveNameDialog(defaultName := "") {
    global nextName, nameDefault
    nameDefault := defaultName
    return CleanPhrase(nextName)            ; what the real prompt returns
}
ConfirmReplaceDialog(disp, count) {
    global asked, confirmAnswer
    asked += 1
    return confirmAnswer
}
WfEncode(v) => v
WfStubContent(phrase, base) => "; Generated by Workflow Studio`n"
EnsureVoiceShortcut(*) {
}
MakeLoopShortcut(*) {
}
Log(*) {
}
ClearAutosave() {
}
RefreshWorkflowList(*) {
}
Notify(*) {
}
WfInputsLine(s) => ""
WfInputsBrief(s) => ""
; One Save: "refused" (a message other than the first-save note), "saved",
; or "nothing"; "+asked" when the replace question came. Files the save
; made are removed again, so every row starts from the same sandbox.
Attempt(name, resavePhrase := "", typed := "") {
    global msgs, asked, nextName, currentPhrase, root, dirty
    msgs := [], asked := 0, nextName := name, currentPhrase := resavePhrase, dirty := true
    before := Map()
    loop files root "\*.*", "R"
        before[A_LoopFileFullPath] := true
    if (typed != "")
        %"SaveWorkflow"%(false, typed)     ; by name: the older Save took one parameter
    else
        SaveWorkflow()
    made := []
    loop files root "\*.*", "R"
        if !before.Has(A_LoopFileFullPath)
            made.Push(A_LoopFileFullPath)
    for f in made
        FileDelete(f)
    refused := false
    for m in msgs
        if (InStr(m, "Saved.") != 1)
            refused := true
    return (refused ? "refused" : !dirty ? "saved" : "nothing") (asked ? "+asked" : "")
}
D := Chr(0x2014), E := Chr(0x2026), Q := Chr(39)
if (which = "new") {
    for row in [["", "Give it a name " D " that's what you'll say to run it."]
            , ["  !!! ", "Give it a name " D " that's what you'll say to run it."]
            , ["con", '"Con" is a name Windows keeps for itself ' D ' pick another name.']
            , [" lpt9 ", '"Lpt9" is a name Windows keeps for itself ' D ' pick another name.']
            , ["workflow studio", '"Workflow Studio" is one of VoiceKit' Q 's own tools ' D ' pick another name.']
            , ["Ask AI", '"Ask Ai" is one of VoiceKit' Q 's own tools ' D ' pick another name.']
            , ["split pages", '"Split Pages" is one of VoiceKit' Q 's own tools ' D ' pick another name.']
            , ["handmade!", 'Another automation is already called "Handmade" ' D ' pick another name.']
            , ["a very long handmade automation name", 'Another automation is already called "A Very Long Handmade'
                . E '" ' D ' pick another name.']
            , ["Old Flow", ""], ["existing", ""], ["Zebra Holdings", ""]
            , ["smith filing", 'The phrase "open loop Smith Filing" is already taken ' D ' pick another name.']
            , ["Zebra Holdings Tax Return", 'The phrase "open loop Zebra Holdings Tax R' E '" is already taken ' D ' pick another name.']
            , ["James Filing", ""]] {
        got := WorkflowNameProblem(row[1])
        Out(got == row[2], "name rule [" row[1] "]: " (row[2] = "" ? "fine" : "refused with its sentence"), got)
        Out(StrLen(got) <= 90, "...at most 90 characters", StrLen(got))
    }
}
; Save, new names (the replace question answered Replace It): the outcome of
; each row is what the Studio before this change did with the same name.
for row in [["Zebra Holdings", "saved"], [" zebra-holdings! ", "saved"], ["con", "refused"], ["Com1", "refused"]
        , ["lpt9", "refused"], ["NUL ", "refused"], ["Workflow Studio", "refused"], ["workflowstudio", "refused"]
        , ["Split Pages", "refused"], ["record my steps", "refused"], ["Ask AI", "refused"], ["Handmade", "refused"]
        , ["Old Flow", "saved"], ["Existing", "saved"], ["Existing Hand", "refused"]
        , [Chr(0xE9) Chr(0xE8), "nothing"]] {
    got := Attempt(row[1])
    Out(StrSplit(got, "+")[1] = row[2], "save (" which ") [" row[1] "]: " row[2], got)
}
got := Attempt("Existing")
Out(got = "saved+asked", "save (" which "): a name an existing workflow has still asks before replacing", got)
confirmAnswer := false
got := Attempt("Existing")
Out(got = "nothing+asked", "save (" which "): ...and Cancel saves nothing", got)
confirmAnswer := true
; re-saves (the workflow already has its name)
for row in [["Zebra Holdings", "saved"], ["Con", "refused"], ["Handmade", "refused"], ["Workflow Studio", "refused"]] {
    got := Attempt("", row[1])
    Out(StrSplit(got, "+")[1] = row[2], "re-save (" which ") [" row[1] "]: " row[2], got)
}
Attempt("", "Workflow Studio")
Out(currentPhrase = "", "re-save (" which "): a tool's name forgets the name, so the next Save asks for one", currentPhrase)
if (which = "new") {
    got := Attempt("Handmade")
    Out(msgs.Length && msgs[1] == WorkflowNameProblem("Handmade"), "save: the refusal is WorkflowNameProblem's sentence"
        , msgs.Length ? msgs[1] : "")
    ; "open loop <name>" already answered by another automation
    got := Attempt("Smith Filing")
    Out(got = "refused" && msgs.Length = 1 && msgs[1] == WorkflowNameProblem("Smith Filing")
        && InStr(msgs[1], '"open loop Smith Filing" is already taken'), "save: a new name whose loop entry exists is refused with that sentence"
        , got " / " (msgs.Length ? msgs[1] : ""))
    got := Attempt("James Filing")
    Out(got = "saved", "save: a new name with only its own plain entry (no loop entry) is saved", got)
    got := Attempt("", "Existing")
    Out(got = "saved", "re-save: a workflow saved before keeps its own loop entry, never refused for it", got)
    got := Attempt("Existing")
    Out(got = "saved+asked", "save: the name of a saved workflow that has its loop entry asks before replacing, as before", got)
    got := Attempt("Old Flow")
    Out(got = "saved", "save: a workflow whose stub alone is there owns its loop entry too", got)
    loopLnk := VoiceMacrosDir() "\loop Smith Filing.lnk"
    FileMove(loopLnk, loopLnk ".off")
    got := Attempt("Smith Filing")
    FileMove(loopLnk ".off", loopLnk)
    Out(got = "saved", "save: the same name once that loop entry is gone is saved", got)
    ; a name typed in the Recording Finished dialog
    nameDefault := "-"
    got := Attempt("Ignored", "", "Zebra Run")
    Out(got = "saved" && nameDefault = "-" && currentPhrase = "Zebra Run"
        , "save with the dialog's name: no name prompt, saved under it", got " / " nameDefault " / " currentPhrase)
    got := Attempt("Ignored", "", "Workflow Studio")
    Out(got = "refused", "...the same rules apply to it", got)
    ; a name typed there but not saved is the prompt's default
    recPendingName := "James Filing"
    got := Attempt("James Filing")
    Out(nameDefault == "James Filing" && got = "saved", "save: the name prompt offers the name typed in the dialog", nameDefault)
    Out(recPendingName == "", "...and a successful save forgets it", recPendingName)
    recPendingName := "James Filing"
    confirmAnswer := false
    Attempt("Existing")
    Out(recPendingName == "James Filing", "...a save that stopped at its question keeps it", recPendingName)
    confirmAnswer := true
}
Emit2("DONE|")
ExitApp(0)
; CHILDN-END

Child K: the pushes, the rewrites, the poll and the Save As box (lifted
recorder functions; the window lookups, the capture, the dialogs and the
folder poll are stand-ins). Arguments: the fake browser's dialog and
window, AutoHotkey's dialog.
CHILDK-BEGIN
global hFakeDlg := Integer(A_Args[2]), hFakeWin := Integer(A_Args[3]), hAhkDlg := Integer(A_Args[4])
global steps := [["text", "Earlier one", "", ""], ["keys", "{Enter}", "", ""]], recStartCount := 2, recMeta := []
global recording := true, recStopping := false, dirty := false, typedBuf := "", lastCharTick := 0
global lastClick := {tick: 0, x: 0, y: 0, idx: 0}, recDragPend := 0, recLastHwnd := 0, recLastCrit := ""
global recLastAct := 0, recSuppress := false, recMaxed := Map(), recFiles := "", recPollTicks := 0, recPollEvery := 4
global recSawSaveAs := false
global optRawInput := 0, optMaxWins := 0, optCoordsOnly := 0, recPwBurst := 0
global fakeCrit := "ahk_exe zebra.exe", fakeSel := "", warmN := 0, pollN := 0, pollSleep := 0, autosaves := 0
global askEndsTake := false, typedAfter := ""
global pushInSave := false, stopInFlush := false, stopInCopy := false, askShown := 0, collectShown := 0
; the practice answer RecAskInput would type into the app, kept instead
SendText(t) {
    global typedAfter
    typedAfter .= t
}
ClassifyWindow(hwnd) {
    global fakeCrit
    return {crit: fakeCrit, cmd: ""}
}
global captureSleep := 0
CaptureTarget(mx, my, hwnd, nameToo) {      ; reading the name can take a while (MSAA, UIA)
    global captureSleep
    if captureSleep
        Sleep(captureSleep)
    return {elem: "Get Statement", rel: "5,5"}
}
global stopInSel := false
ExplorerSelection(hwnd) {
    global fakeSel, stopInSel, recording
    if stopInSel
        recording := false              ; Stop came while Explorer was asked
    return fakeSel
}
UpdateRecBar(note, whole := false) {
}
; the password check and name (studio-door-selftest tests the real ones):
; no box is ever a password box here
global recPwBox := "", recPwSame := false
RecFocusRead(mem := "") => {}
RecPwBegin(markPause := false, onlySame := false) => false
RecPwAfterOk(mem, steps, meta, startCount) => false
RecPwStillIn(mem, f) => false
RecPasswordName() => "Password"
WriteAutosave() {
    global autosaves, pushInSave, stopInFlush, recording
    autosaves += 1
    if pushInSave {                     ; another thread pushes right after this push
        pushInSave := false
        RecPush(["focus", "ahk_exe other.exe", "", ""], "n")
    }
    if stopInFlush {                    ; Stop came while the typing was written down
        stopInFlush := false
        recording := false
    }
}
AskLabelDialog() {
    global askEndsTake, recording, askShown
    askShown += 1
    if askEndsTake
        recording := false              ; Stop came while the dialog was up
    return {label: "Client", sample: askEndsTake ? "James" : ""}
}
CollectLabelDialog(preview) {
    global askEndsTake, recording, collectShown
    collectShown += 1
    if askEndsTake
        recording := false
    return "Total"
}
WfCopySelection(&e) {
    global stopInCopy, recording
    if stopInCopy                       ; Stop came while the keys were still held
        recording := false
    return ""
}
WfDurDesc(ms) => ms " ms"
WfIsSecretInput(label) => false     ; this child asks for Client only (secret-inputs-selftest tests the rule)
RecWarmBrowser(h) {
    global warmN
    warmN += 1
}
RecFilesPoll(state, nowTick := 0) {
    global pollN, pollSleep
    pollN += 1
    if pollSleep
        Sleep(pollSleep)
}
own := Gui("+Resize +MaximizeBox", "VK Stop Own " DllCall("GetCurrentProcessId"))
own.Show("x40 y40 w300 h150 NoActivate")
Par() => recMeta.Length = steps.Length - recStartCount
Inv(what) => Out(Par(), "recMeta stays parallel to the take after " what, recMeta.Length " meta, " steps.Length " steps")
LastMeta() => recMeta.Length ? recMeta[recMeta.Length] : {tick: "", hwnd: ""}

; ---- every kind of push ----
fg := WinExist("A")
t0 := A_TickCount
RecTick()
Out(steps.Length = 3 && steps[3][1] = "focus", "a new window: a focus step", Ser(steps))
Inv("a focus step (RecTick)")
Out(LastMeta().hwnd = fg && Abs(LastMeta().tick - t0) < 200, "...its window and tick", LastMeta().hwnd " " fg)
t1 := A_TickCount
recLastAct := t1 - 2000
RecMarkPause("mouse", t1)
Out(steps[steps.Length][1] = "wait" && LastMeta().tick = t1, "a pause: a wait step, its tick the moment given", Ser(steps))
Inv("a wait step (RecMarkPause)")
MouseGetPos(, , &mh)
recLastAct := 0
n := steps.Length
captureSleep := 200, tPress := A_TickCount
RecClick("L")
captureSleep := 0
Out(steps.Length = n + 1 && steps[n + 1][1] = "click", "a click step", Ser(steps))
Inv("a click step")
cm := LastMeta()
Out(cm.hwnd = mh && cm.tick > 0, "...with the window under the mouse", cm.hwnd " " mh)
Out(cm.tick - tPress < 120, "...dated by the press, not by when its name had been read and it was pushed", cm.tick - tPress " ms")
RecClick("L")                            ; the second press of a double-click
Out(steps.Length = n + 1 && steps[n + 1][1] = "dblclick" && steps[n + 1][3] = "Get Statement"
    , "the double-click upgrade: the same step becomes a dblclick", Ser(steps))
Inv("the double-click upgrade")
Out(recMeta[recMeta.Length] == cm, "...its metadata stays the press's", "")
Sleep(DllCall("GetDoubleClickTime") + 80)
RecClick("L")
fakeSel := "C:\Zebra Holdings\Smith.pdf"
RecClick("L")
fakeSel := ""
Out(steps[steps.Length][1] = "run" && steps[steps.Length][2] = "C:\Zebra Holdings\Smith.pdf"
    , "the Explorer rewrite: a double-clicked file becomes a run step in place", Ser(steps))
Inv("the Explorer run rewrite")
Sleep(DllCall("GetDoubleClickTime") + 80)
RecClick("L")
dm := LastMeta()
MouseGetPos(&ux, &uy)
recDragPend.x := ux - 40, recDragPend.hwnd := own.Hwnd
RecDragEnd()
Out(steps[steps.Length][1] = "drag", "the drag rewrite: the click becomes a drag in place", Ser(steps))
Inv("the drag rewrite")
Out(LastMeta() == dm, "...its metadata stays the press's")
RecHover()
Out(steps[steps.Length][1] = "hover" && LastMeta().hwnd = mh, "a hover step, with the window under the mouse", Ser(steps))
Inv("a hover step")
RecKeyDown(0, 0x0D, 0x1C)
Out(steps[steps.Length][1] = "keys" && steps[steps.Length][2] = "{Enter}", "a key step", Ser(steps))
Inv("a key step")
RecKeyDown(0, 0x08, 0x0E)
Out(steps[steps.Length][2] = "{Backspace}", "a Backspace with nothing typed: its own key step", Ser(steps))
Inv("a Backspace key step")
n := steps.Length
RecChar(0, "S"), RecChar(0, "m"), RecChar(0, "x")
lc := lastCharTick
Sleep(150)
RecKeyDown(0, 0x08, 0x0E)
Out(steps.Length = n && typedBuf == "Sm", "a Backspace while typing un-types a character and removes no step", typedBuf)
Sleep(300)
FlushTypedText()
Out(steps[steps.Length][1] = "text" && steps[steps.Length][2] == "Sm", "the typing becomes a text step", Ser(steps))
Out(LastMeta().tick = lc && A_TickCount - lc >= 400, "...its tick is when its last character was typed, not when it was written"
    , LastMeta().tick " " lc)
Inv("a text step")
RecAskInput()
Out(steps[steps.Length][1] = "ask" && steps[steps.Length][2] = "Client", "an ask step", Ser(steps))
Inv("an ask step")
RecCollect()
Out(steps[steps.Length][1] = "collect", "a collect step", Ser(steps))
Inv("a collect step")
optMaxWins := 1
RecEnsureMax(own.Hwnd, "VK Stop Own")
optMaxWins := 0
try WinRestore("ahk_id " own.Hwnd)
Out(steps[steps.Length][1] = "move" && LastMeta().hwnd = own.Hwnd, "a maximize step, with its window", Ser(steps))
Inv("a maximize step")
; another thread pushes in the moment after a click's push (its autosave
; write is where AutoHotkey can switch): the double-click and drag watchers
; still point at the click, not at whatever came after it
Sleep(DllCall("GetDoubleClickTime") + 80)
recLastAct := 0, pushInSave := true
RecClick("L")
ci := lastClick.idx
Out(ci && steps[ci][1] = "click" && IsObject(recDragPend) && recDragPend.idx = ci && steps[steps.Length][1] = "focus"
    , "a push from another thread right after a click's: the double-click and drag watchers keep the click", ci " / " Ser(steps))
RecClick("L")
Out(ci && steps[ci][1] = "dblclick" && steps[steps.Length][1] = "focus", "...and the second press makes that click a double-click", Ser(steps))
Inv("a push between a click's push and its next line")

; ---- after the take has ended ----
recording := false
n := steps.Length, nm := recMeta.Length
RecPush(["text", "late", "", ""], "late")
Out(steps.Length = n && recMeta.Length = nm, "once the take has ended RecPush adds nothing")
RecClick("L")
RecHover()
RecKeyDown(0, 0x0D, 0x1C)
Out(steps.Length = n, "...nor a click, a hover or a key press", Ser(steps))
lastClick := {tick: A_TickCount, x: 0, y: 0, idx: n}
was := Ser(steps)
recording := true
steps[n] := ["click", "w", "Get", "1,1"]
recording := false
RecClick("L")
recDragPend := {idx: n, x: -999, y: -999, hwnd: own.Hwnd, crit: "w"}
RecDragEnd()
Out(steps[n][1] = "click", "...nor a rewrite in place", Ser(steps))
Out(!RecRewrite(n, ["run", "C:\Zebra Holdings\Late.pdf", "", ""]) && steps[n][1] = "click"
    , "RecRewrite itself refuses once the take has ended", Ser(steps))
; Stop while the double-click's Explorer lookup runs: the dblclick stays
recording := true
Sleep(DllCall("GetDoubleClickTime") + 80)
RecClick("L")
fakeSel := "C:\Zebra Holdings\Smith.pdf", stopInSel := true
RecClick("L")
fakeSel := "", stopInSel := false
Out(!recording && steps[steps.Length][1] = "dblclick" && Par()
    , "Stop during a double-click's Explorer lookup: the step stays a double-click", Ser(steps))
recording := false
n := steps.Length
recStopping := true, typedBuf := "James"
FlushTypedText()
recStopping := false
Out(steps.Length = n + 1 && steps[n + 1][2] == "James" && Par(), "Stop's own last flush still gets through", Ser(steps))
; Stop while the ask / collect label dialog was up: nothing at all
recording := true, askEndsTake := true, fakeCrit := "ahk_exe other.exe", recLastAct := A_TickCount - 5000
n := steps.Length
RecAskInput()
Out(steps.Length = n, "Stop during the ask label dialog: no ask, no focus, no wait step", Ser(steps))
Out(typedAfter == "", "...and its practice answer is not typed into the app", typedAfter)
recording := true, recLastAct := A_TickCount - 5000
RecCollect()
Out(steps.Length = n, "Stop during the collect label dialog: nothing either", Ser(steps))
askEndsTake := false, fakeCrit := "ahk_exe zebra.exe"
; Stop before the label dialog was even up: it never shows
recording := true, typedBuf := "James", stopInFlush := true, askShown := 0, n := steps.Length
RecAskInput()
Out(askShown = 0 && !recording, "Stop while the ask hotkey wrote the typing down: its label dialog never shows", askShown)
Out(steps.Length = n + 1 && steps[n + 1][2] == "James" && Par(), "...the typing before it is kept", Ser(steps))
recording := true, stopInCopy := true, collectShown := 0, n := steps.Length
RecCollect()
stopInCopy := false
Out(collectShown = 0 && steps.Length = n && !recording, "Stop while the collect hotkey waited for its keys: no dialog, no step", collectShown)
recording := false

; ---- which Downloads folder is watched ----
Out(!RecDownloadsLocal("\\zebra-server\share\Downloads") && !RecDownloadsLocal("\\?\UNC\zebra-server\share\Downloads")
    , "a Downloads folder on a network share is not watched")
Out(RecDownloadsLocal(A_Temp) && RecDownloadsLocal("\\?\" A_Temp), "...one on this PC's own drive is", A_Temp)
Out(!RecDownloadsLocal("") && !RecDownloadsLocal("Downloads"), "...and a folder that isn't a full path is not")

; ---- the download poll ----
recording := true, recFiles := {dir: "fixture"}, recPollTicks := 0, recPollEvery := 4, pollN := 0, warmN := 0
optRawInput := 1
loop 8
    RecTick()
Out(pollN = 2 && warmN = 8, "raw mode: every 4th tick still polls (and warms), before the raw return", pollN " polls " warmN " warm-ups")
optRawInput := 0
recLastHwnd := WinExist("A"), n := steps.Length
loop 4
    RecTick()
Out(pollN = 3 && steps.Length = n, "the same window as last tick: still polled", pollN)
recording := false
loop 4
    RecTick()
Out(pollN = 3, "a stopped take: no poll", pollN)
recording := true, recFiles := ""
loop 8
    RecTick()
Out(pollN = 3, "no watch (raw mode at the start): no poll", pollN)
recFiles := {dir: "fixture"}, recPollTicks := 0, pollSleep := 30
loop 4
    RecTick()
Out(pollN = 4 && recPollEvery = 4, "a 30 ms poll: still every 4th tick", pollN " " recPollEvery)
recPollTicks := 0, pollSleep := 80
loop 4
    RecTick()
pollSleep := 0
Out(pollN = 5 && recPollEvery = 40, "a poll over 50 ms: from then on every 40th tick", pollN " " recPollEvery)
loop 35
    RecTick()
Out(pollN = 5, "...none for the next 35 ticks", pollN)
RecTick()
Out(pollN = 6, "...the 40th polls", pollN)

; ---- the Save As box ----
Out(RecIsSaveAsBox("#32770", "chrome.exe") && RecIsSaveAsBox("#32770", "MSEDGE.EXE") && RecIsSaveAsBox("#32770", "firefox.exe")
    && RecIsSaveAsBox("#32770", "opera_gx.exe"), "Save As: a standard dialog of a browser's process (any case)")
Out(!RecIsSaveAsBox("#32770", "notepad.exe") && !RecIsSaveAsBox("Chrome_WidgetWin_1", "chrome.exe")
    && !RecIsSaveAsBox("", ""), "...not another program's dialog, nor the browser's own window")
Front(h) {
    try WinActivate("ahk_id " h)
    return WinWaitActive("ahk_id " h, , 3)
}
recSawSaveAs := false, recLastHwnd := 0
ok := Front(hAhkDlg)
RecTick()
Out(ok && !recSawSaveAs, "a dialog of a program that isn't a browser: not a Save As box", ok)
recLastHwnd := 0
ok := Front(hFakeWin)
RecTick()
Out(ok && !recSawSaveAs, "a browser's ordinary window: not a Save As box", ok)
optRawInput := 1, recLastHwnd := 0
ok := Front(hFakeDlg)
RecTick()
Out(ok && !recSawSaveAs, "raw mode: not looked at", ok)
optRawInput := 0
RecTick()
Out(ok && recSawSaveAs, "a browser's standard dialog in front: noted as a Save As box", ok)
own.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDK-END

Child S: the Stop flow (lifted StopRecording, RecFinishTake and helpers,
RecPush, FlushTypedText, WriteAutosave, RecAskInput and AskLabelDialog),
with stand-ins for RecFilesFinish / RecFilesApply / RecTidy /
RecReviewDialog and the save. Arguments: the fixture folder, the sandboxed
install root.
CHILDS-BEGIN
global fixDir := A_Args[2], root := A_Args[3]
VoiceMacrosDir(A_Args[4])                   ; the sandboxed Start Menu folder, never the real one
global steps := [], recStartCount := 0, recMeta := [], recording := false, recStopping := false, dirty := false
global typedBuf := "", lastCharTick := 0, recFiles := "", recSawSaveAs := false, recStartTick := 0
global currentPhrase := "", recPendingName := "", recLabelHwnd := 0, recSuppress := false, recLastAct := 0
global recLastHwnd := 0, recLastCrit := ""
global optRawInput := 0, optCoordsOnly := 0, recPwBurst := 0, recReviewing := false, recFilesSkipped := false
global g := Gui("+AlwaysOnTop", "VK Stop Studio " DllCall("GetCurrentProcessId"))
global lv := {Modify: (*) => 0}, recBar := {Hide: (*) => 0}
global calls := "", mode := "", lastSB := "", rec := Map(), saveOk := true, focusCalls := 0
RecTick() {
}
StopKeyHook() {
}
UpdateRecBar(n, whole := false) {
}
RefreshLV() {
}
SB(t) {
    global lastSB
    lastSB := t
}
RecPasswordName() => "Password"
; the practice answer RecAskInput would type into the app, kept instead
global typedS := ""
SendText(t) {
    global typedS
    typedS .= t
}
AutosaveFile() => fixDir "\recording.autosave"
ReadAutosave() {
    txt := ""
    try txt := FileRead(AutosaveFile(), "UTF-8")
    s := ""
    for ln in StrSplit(StrReplace(txt, "`r"), "`n")
        if (ln != "" && SubStr(ln, 1, 1) != ";")
            s .= (s != "" ? " // " : "") ln
    return s
}
ClassifyWindow(h) => {crit: "ahk_exe zebra.exe", cmd: ""}
RecMarkPause(kind := "mouse", atTick := 0) {
}
RecFocusIfNew(info, hwnd) {
    global focusCalls
    focusCalls += 1
}
Note(what) {
    global calls
    calls .= (calls != "" ? "," : "") what
}
RecFilesFinish(state) {
    global rec
    Note("finish")
    rec["finishState"] := state
    rec["labelAtFinish"] := (rec.Has("labelHwnd") && WinExist("ahk_id " rec["labelHwnd"])) ? 1 : 0
    return [{name: "Smith.pdf", arrivedTick: A_TickCount, finalPath: "", origDir: "", doubt: false}]
}
RecFilesApply(st, meta, dls, ctx := "") {
    global rec, mode
    Note("apply")
    rec["applySteps"] := Ser(st), rec["applyMeta"] := meta, rec["applyCtx"] := ctx, rec["applyDl"] := dls
    if (mode = "throwApply")
        throw Error("a library failed")
    out := CopyList(st)
    if (mode = "junkApply")
        return {steps: [["waitfile", "Download 2"]], meta: "", notes: [], counts: Map(), changed: true}
    out.Push(["waitfile", "Download 2", "", ""])
    out.Push(["movefile", "{{Download 2}}", WfDocumentsDir() "\Clients\Smith", ""])
    out.Push(["movefile", "{{Download 2}}", "C:\Zebra Holdings\2026", ""])
    m := ""
    if (meta is Array) {
        m := meta.Clone()
        loop 3
            m.Push({tick: A_TickCount, hwnd: 0})
    }
    return {steps: out, meta: m, notes: ["Saw a download " Chr(0x2014) " added a `"Wait for a new file`" step."]
        , counts: Map(), changed: true}
}
RecTidy(st, meta := "", ctx := "") {
    global rec, mode
    Note("tidy")
    rec["tidySteps"] := Ser(st), rec["tidyMeta"] := meta, rec["tidyCtx"] := ctx
    if (mode = "emptyTidy")
        return {steps: [], meta: "", summary: "Tidied up: 1 pause at the start or end.", counts: Map(), changed: true}
    if (mode = "junkTidy")
        return {steps: [["text", {}, "", ""]], meta: "", summary: "x", counts: Map(), changed: true}
    out := CopyList(st)
    if (out.Length && out[1][1] = "wait")
        out.RemoveAt(1)
    return {steps: out, meta: "", summary: "Tidied up: 1 pause at the start or end.", counts: Map(), changed: true}
}
; The dialog stand-in: what it was given and the state while it is "up",
; then the answer the case set in dlgAnswer (a function of the options).
global dlgAnswer := ""
RecReviewDialog(owner, opts) {
    global rec, g, steps, recLabelHwnd, dlgAnswer, recReviewing
    Note("dialog")
    rec["owner"] := owner, rec["opts"] := opts, rec["visible"] := DllCall("IsWindowVisible", "ptr", g.Hwnd)
    rec["stepsUp"] := Ser(steps), rec["autosaveUp"] := ReadAutosave()
    rec["labelUp"] := rec.Has("labelHwnd") && WinExist("ahk_id " rec["labelHwnd"]) ? 1 : 0
    rec["reviewingUp"] := recReviewing
    return IsObject(dlgAnswer) ? dlgAnswer(opts) : dlgAnswer
}
SaveWorkflow(closeAfter := false, typedName := "") {
    global rec, recPendingName, saveOk
    Note("save")
    rec["saveName"] := typedName, rec["saveClose"] := closeAfter, rec["pendingAtSave"] := recPendingName
    if saveOk
        recPendingName := ""
}
EARLIER := [["waitfile", "Download", "", ""], ["ask", "Client", "", ""], ["set", "Total", "1", ""]]
; A fresh take on top of `earlier`: recording, the stand-ins reset.
Begin(earlier, phrase := "") {
    global
    steps := CopyList(earlier), recStartCount := earlier.Length, recMeta := [], recording := true
    recStopping := false, typedBuf := "", recFiles := {watch: "fixture"}, recSawSaveAs := false
    recStartTick := A_TickCount - 5000, currentPhrase := phrase, calls := "", mode := "", lastSB := ""
    rec := Map(), optRawInput := 0, optCoordsOnly := 0, saveOk := true, recFilesSkipped := false
    try FileDelete(AutosaveFile())
    g.Hide()
}
; The take every case records: a pause, a window, a click, then typing that
; is still waiting to be written when Stop comes.
Record() {
    global
    t := A_TickCount
    RecPush(["wait", "1500", "", ""], "n", 0, t - 4000)
    RecPush(["focus", "ahk_exe zebra.exe", "C:\Zebra\zebra.exe", ""], "n", 0x1234, t - 3000)
    RecPush(["click", "ahk_exe zebra.exe", "Get Statement", "10,10"], "n", 0x1234, t - 2000)
    typedBuf := "Smith", lastCharTick := t - 900
}
RAW := "wait|1500|| // focus|ahk_exe zebra.exe|C:\Zebra\zebra.exe| // click|ahk_exe zebra.exe|Get Statement|10,10 // text|Smith||"
SEARLIER := Ser(EARLIER)
SUMMARY := "Tidied up: 1 pause at the start or end."
NOTE1 := "Saw a download " Chr(0x2014) " added a `"Wait for a new file`" step."
; the dialog's answer: Save with the steps it was given, Smith made an input
SaveAnswer(opts) {
    out := CopyList(opts.tidy)
    for s in out
        if (s[1] = "text" && s[2] = "Smith")
            s[2] := "{{Client}}"
    return {action: "save", steps: out, name: "  zebra   run! ", keptRaw: false, inputs: ["Client"]}
}
EditAnswer(opts) => {action: "edit", steps: CopyList(opts.tidy), name: " Smith Filing ", keptRaw: false, inputs: []}
KeepAnswer(opts) => {action: "edit", steps: CopyList(opts.raw), name: "", keptRaw: true, inputs: []}

; ---- case 1: the whole flow, Save ----
Begin(EARLIER)
Record()
watch := recFiles
recSawSaveAs := true
dlgAnswer := SaveAnswer
t0 := A_TickCount
StopRecording(true)
t1 := A_TickCount
o := rec.Has("opts") ? rec["opts"] : {}
Out(calls == "finish,apply,tidy,dialog,save", "Stop: file steps, then the tidy-up, then the dialog, then the save", calls)
Out(rec.Has("finishState") && rec["finishState"] == watch && recFiles == "", "...the take's Downloads watch is finished and let go")
Out(rec["applySteps"] == RAW, "...the file steps get the take as recorded, the waiting typing included", rec["applySteps"])
am := rec["applyMeta"]
Out((am is Array) && am.Length = 4 && am[2].hwnd = 0x1234 && am[4].tick = lastCharTick
    , "...with its metadata, parallel (the text's tick its last character's)", (am is Array) ? am.Length : Type(am))
c := rec["applyCtx"]
Out(c.sawSaveAs = true && (c.taken is Array) && Names(c.taken) == "Download,Client,Total"
    , "...and ctx: the Save As box, and taken = the names the earlier steps define or ask for (an array)"
    , Names(c.taken))
Out(InStr(rec["tidySteps"], "movefile|{{Download 2}}|{{documents}}\Clients\Smith|")
    && InStr(rec["tidySteps"], "movefile|{{Download 2}}|C:\Zebra Holdings\2026|")
    , "an added Move step under Documents is written with {{documents}}; one elsewhere is kept as it is", rec["tidySteps"])
tc := rec["tidyCtx"]
Out(tc.stopTick >= t0 && tc.stopTick <= t1 && tc.startTick = recStartTick, "the tidy-up gets both ticks: Stop and the take's start"
    , tc.stopTick " " t0 "-" t1 " / " tc.startTick)
Out((rec["tidyMeta"] is Array) && rec["tidyMeta"].Length = 7, "...and the file steps' metadata")
Out(rec["owner"] = g.Hwnd && rec["visible"], "the dialog is owned by the Studio window, which is showing first")
TIDY := "focus|ahk_exe zebra.exe|C:\Zebra\zebra.exe| // click|ahk_exe zebra.exe|Get Statement|10,10 // text|Smith|| // "
    . "waitfile|Download 2|| // movefile|{{Download 2}}|{{documents}}\Clients\Smith| // movefile|{{Download 2}}|C:\Zebra Holdings\2026|"
Out(Ser(o.tidy) == TIDY && Ser(o.raw) == RAW, "dialog options: tidy = the tidied take, raw = the take as recorded", Ser(o.tidy))
Out(o.summary == SUMMARY && (o.notes is Array) && Names(o.notes) == NOTE1, "...summary from the tidy-up, notes from the file steps"
    , o.summary " / " Names(o.notes))
Out(o.rawOnly = false && o.needName = true && o.nameHint == "", "...rawOnly false, needName (no name yet), no hint")
Out((o.taken is Array) && Names(o.taken) == "Download,Client,Total,Download 2"
    , "...taken: every value name of the earlier steps and the take (an array)", Names(o.taken))
Out((o.defined is Array) && Names(o.defined) == "Download,Total,Download 2"
    , "...defined: the names the steps make themselves, not the asked Client (an array)", Names(o.defined))
Out(HasMethod(o.validateName, "Call") && o.validateName.Call("workflow studio") == WorkflowNameProblem("workflow studio")
    && WorkflowNameProblem("workflow studio") != "", "...validateName is WorkflowNameProblem")
Out(rec["stepsUp"] == SEARLIER " // " TIDY, "while the dialog is up the steps list holds the earlier steps and the tidied take"
    , rec["stepsUp"])
Out(rec["autosaveUp"] == SEARLIER " // " RAW, "...and the autosave still holds the take as recorded", rec["autosaveUp"])
FINAL := StrReplace(TIDY, "text|Smith||", "text|{{Client}}||")
Out(Ser(steps) == SEARLIER " // " FINAL, "after the dialog: the earlier steps untouched, then the dialog's steps", Ser(steps))
Out(ReadAutosave() == SEARLIER " // " FINAL, "...and only now the autosave holds them", ReadAutosave())
Out(rec["saveName"] == "Zebra Run" && rec["saveClose"] = false, "Save: the save path gets the cleaned name", rec["saveName"])
Out(rec["pendingAtSave"] == "zebra   run!", "...kept as typed until the save succeeds", rec["pendingAtSave"])
Out(!recording && recMeta.Length = 0 && dirty, "recording off, the metadata let go, the list marked changed")
Out(rec["reviewingUp"] = true && recReviewing = false, "recReviewing is on while the dialog is up (F9 starts nothing), off after")

; ---- case 2: Keep Editing remembers the typed name ----
Begin(EARLIER)
Record()
dlgAnswer := EditAnswer
StopRecording(true)
Out(calls == "finish,apply,tidy,dialog", "Keep Editing: no save", calls)
Out(Ser(steps) == SEARLIER " // " TIDY, "...the tidied steps stay", Ser(steps))
Out(lastSB == SUMMARY, "...the status line shows the summary", lastSB)
Out(recPendingName == "Smith Filing", "...the typed name is remembered for the next Save", recPendingName)
Begin(steps, "")
RecPush(["keys", "{Tab}", "", ""], "n")
dlgAnswer := KeepAnswer
StopRecording(true)
Out(rec["opts"].nameHint == "Smith Filing", "...and offered again by the next take's dialog", rec["opts"].nameHint)
Out(lastSB == RecStopHint([["keys", "{Tab}", "", ""]]) && lastSB != SUMMARY
    , "Keep exactly + Keep Editing: today's hint, not the summary", lastSB)
recPendingName := ""
Begin(EARLIER, "Smith Filing")
Record()
dlgAnswer := EditAnswer
StopRecording(true)
Out(rec["opts"].needName = false, "a workflow that has a name: needName false")

; ---- case 3: raw input mode ----
Begin(EARLIER)
Record()
optRawInput := 1
recFiles := ""
dlgAnswer := KeepAnswer
StopRecording(true)
o := rec["opts"]
Out(calls == "dialog", "raw mode: no file steps and no tidy-up, straight to the dialog", calls)
Out(Ser(o.tidy) == RAW && Ser(o.raw) == RAW && o.summary == "" && o.notes.Length = 0 && o.rawOnly = true
    , "...tidy = the take as recorded, no summary, rawOnly (no keep box)", Ser(o.tidy))

; ---- case 4: review off ----
Begin(EARLIER)
Record()
StopRecording(false)
Out(calls == "" && Ser(steps) == SEARLIER " // " RAW && recFiles == "" && !recording
    , "review off (Test, Save, Close): no file steps, no tidy-up, no dialog", calls " / " Ser(steps))
Out(InStr(lastSB, "Recorded ") = 1, "...today's status line", lastSB)

; ---- case 5: an empty take ----
Begin(EARLIER)
StopRecording(true)
Out(calls == "" && InStr(lastSB, "Nothing was captured") = 1, "an empty take: no dialog, Nothing was captured", lastSB)

; ---- cases 6-10: when a library fails ----
for cs in [["throwApply", "finish,apply,dialog", "a library that throws"]
        , ["junkApply", "finish,apply,dialog", "file steps that aren't 4-field steps"]
        , ["emptyTidy", "finish,apply,tidy,dialog", "a tidy-up that leaves no steps"]
        , ["junkTidy", "finish,apply,tidy,dialog", "a tidy-up that returns something else"]] {
    Begin(EARLIER)
    Record()
    mode := cs[1]
    dlgAnswer := EditAnswer
    StopRecording(true)
    o := rec.Has("opts") ? rec["opts"] : {tidy: "", summary: "?", notes: ["?"]}
    Out(calls == cs[2] && Ser(o.tidy) == RAW && o.summary == "" && o.notes.Length = 0
        , cs[3] ": the dialog still comes, with the take as recorded", calls " / " Ser(o.tidy))
    Out(Ser(steps) == SEARLIER " // " RAW, "...and the list holds the take as recorded", Ser(steps))
}
; no metadata (a length mismatch: never guessed)
Begin(EARLIER)
Record()
recMeta.Pop()
dlgAnswer := EditAnswer
StopRecording(true)
Out(rec["applyMeta"] == "", "metadata that isn't parallel to the take: none is passed", Type(rec["applyMeta"]))
; the position-only note
Begin(EARLIER)
RecPush(["click", "ahk_exe zebra.exe", "", "40,12"], "n")
dlgAnswer := EditAnswer
StopRecording(true)
o := rec["opts"]
Out(o.notes.Length = 2 && o.notes[2] == "1 click was recorded by position only (" Chr(0x26A0) ") because nothing readable was"
    . " under the mouse. They replay less reliably.", "a click by position: its note after the file steps' notes", Names(o.notes))
; a dialog that hands back nothing usable keeps the tidied take
Begin(EARLIER)
Record()
dlgAnswer := ""
StopRecording(true)
Out(Ser(steps) == SEARLIER " // " TIDY && lastSB == SUMMARY, "a dialog answer that isn't one: the tidied take stays", Ser(steps))

; ---- case 11: Stop while the ask label dialog is open ----
Begin([])
RecPush(["focus", "ahk_exe zebra.exe", "", ""], "n", 0x1234)
dlgAnswer := EditAnswer
focusCalls := 0
WatchLabel() {
    global recLabelHwnd, rec
    if recLabelHwnd {
        rec["labelHwnd"] := recLabelHwnd
        SetTimer(WatchLabel, 0)
        SetTimer(() => StopRecording(true), -400)
    }
}
SetTimer(WatchLabel, 50)
RecAskInput()
SetTimer(WatchLabel, 0)
Out(rec.Has("labelHwnd"), "the ask label dialog opened (its window kept while it shows)")
Out(calls == "finish,apply,tidy,dialog" && rec.Has("labelUp") && rec["labelUp"] = 0
    , "Stop with it open: it is closed (as Cancel) before the dialog", calls)
Out(InStr(Ser(steps), "ask|") = 0 && focusCalls = 0 && Ser(steps) == "focus|ahk_exe zebra.exe|| // waitfile|Download 2|| // "
    . "movefile|{{Download 2}}|{{documents}}\Clients\Smith| // movefile|{{Download 2}}|C:\Zebra Holdings\2026|"
    , "...and no step was added after the take (no ask, no focus)", Ser(steps))
Out(recLabelHwnd = 0, "...the label dialog's window is let go")
Out(rec.Has("labelAtFinish") && rec["labelAtFinish"] = 0, "...and it is gone before the take is finished (closed, then waited for)")
; a dialog that takes a moment to close (here another process's window,
; whose Close handler is slow): RecCloseLabelDialog waits until it is gone
slowAhk := fixDir "\slow-close.ahk"
try FileDelete(slowAhk)
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . "w := Gui(, `"VK Slow Close " DllCall("GetCurrentProcessId") "`")`n"
    . "w.OnEvent(`"Close`", (*) => (Sleep(700), ExitApp()))`nw.Show(`"x60 y60 w200 h60 NoActivate`")`n"
    . "SetTimer(() => ExitApp(), -20000)`n", slowAhk, "UTF-8")
Run('"' A_AhkPath '" "' slowAhk '"', , , &slowPid)
slowH := WinWait("VK Slow Close " DllCall("GetCurrentProcessId") " ahk_pid " slowPid, , 10)
recLabelHwnd := slowH
RecCloseLabelDialog()
Out(slowH && !WinExist("ahk_id " slowH), "...a label dialog slow to close is waited for until it is gone", slowH)
recLabelHwnd := 0
if ProcessExist(slowPid)
    ProcessClose(slowPid)
try FileDelete(slowAhk)

; ---- case 12: Downloads on a network drive ----
NETNOTE := "Downloads weren't watched: your Downloads folder is on a network drive. "
    . "Add a `"Wait for a new file`" step yourself if you need one."
Begin(EARLIER)
Record()
recFiles := "", recFilesSkipped := true
dlgAnswer := EditAnswer
StopRecording(true)
o := rec["opts"]
Out(o.notes.Length = 2 && o.notes[2] == NETNOTE && !recFilesSkipped, "Downloads on a network drive: the dialog says they weren't watched"
    , Names(o.notes))
Begin(EARLIER)
Record()
recFiles := "", recFilesSkipped := true, optRawInput := 1
StopRecording(true)
Out(rec["opts"].notes.Length = 0, "...not in raw mode, where nothing is watched anyway", Names(rec["opts"].notes))

; ---- case 13: an ask for a password ----
Begin([])
global maskSeen := ""
typedS := ""
FillLabel() {
    global recLabelHwnd, maskSeen
    if !recLabelHwnd
        return
    SetTimer(FillLabel, 0)
    h := recLabelHwnd, eds := [], ok := 0
    for c in WinGetControlsHwnd("ahk_id " h) {
        cls := WinGetClass("ahk_id " c)
        if (cls = "Edit")
            eds.Push(c)
        else if (cls = "Button" && ControlGetText(c) == "OK")
            ok := c
    }
    if (eds.Length < 2 || !ok)
        return
    before := (ControlGetStyle(eds[2]) & 0x20) ? 1 : 0
    ControlSetText("Portal password", eds[1])
    Sleep(150)
    maskSeen := before "," ((ControlGetStyle(eds[2]) & 0x20) ? 1 : 0)
    ControlSetText("Kx81!zz", eds[2])
    PostMessage(0x111, DllCall("GetDlgCtrlID", "ptr", ok, "int"), ok, , "ahk_id " h)
}
askApp := Gui("+AlwaysOnTop", "VK Stop Ask App " DllCall("GetCurrentProcessId"))   ; the app the answer goes to
askApp.Show("x80 y80 w260 h90")
WinWaitActive("ahk_id " askApp.Hwnd, , 3)
SetTimer(FillLabel, 50)
RecAskInput()
SetTimer(FillLabel, 0)
askApp.Destroy()
Out(maskSeen == "0,1", "the ask label dialog: a label naming a password masks the practice answer box", maskSeen)
Out(Ser(steps) == "ask|Portal password||", "...the ask step keeps no suggestion (the password is not saved)", Ser(steps))
Out(typedS == "Kx81!zz", "...the practice answer is still typed into the app", StrLen(typedS))
Out(!InStr(ReadAutosave(), "Kx81"), "...and it is not in the autosave")
recording := false

; ---- a new workflow forgets the typed name ----
recPendingName := "Smith Filing"
NewWorkflowState()
Out(recPendingName == "" && steps.Length = 0 && currentPhrase == "", "a new workflow forgets a name typed in Recording Finished"
    , recPendingName)
g.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDS-END

Child R: the real libraries and the real dialog (the suite drives the
dialog). Arguments: the fixture folder (with Downloads), the sandboxed root.
CHILDR-BEGIN
global fixDir := A_Args[2], root := A_Args[3]
VoiceMacrosDir(A_Args[4])                   ; the sandboxed Start Menu folder, never the real one
wfDownloadsOverride := fixDir "\Downloads"
global steps := [["waitfile", "Download", "", ""], ["ask", "Client", "", ""]], recStartCount := 0, recMeta := []
global recording := false, recStopping := false, dirty := false, typedBuf := "", lastCharTick := 0
global recFiles := "", recSawSaveAs := false, recStartTick := 0, recPollTicks := 0, recPollEvery := 4
global currentPhrase := "", recPendingName := "", recLabelHwnd := 0, recLastHwnd := 0, recLastCrit := ""
global lastClick := 0, recDragPend := 0, recMaxed := Map(), recLastAct := 0, recSuppress := false
global optRawInput := 0, optCoordsOnly := 0, optCloseTabs := 0, recPwBurst := 0, recReviewing := false
global recFilesSkipped := false
global g := Gui("+AlwaysOnTop", "VK Stop Studio R " DllCall("GetCurrentProcessId"))
g.Show("x60 y60 w300 h120 NoActivate")
global recBar := Gui("+AlwaysOnTop +ToolWindow -Caption", "VK Stop Bar")
recBar.AddText("w120", "REC")
global lv := {Modify: (*) => 0}, lastSB := "", saved := ""
MsgBox(text := "", title := "", opts := "") => "Yes"     ; the append question: Yes
CloseBrowserTabs() {
}
StartKeyHook() {
}
StopKeyHook() {
}
RecWarmAll() {
}
UpdateRecBar(n, whole := false) {
}
RecTick() {
}
RecPasswordName() => "Password"
RefreshLV() {
}
SB(t) {
    global lastSB
    lastSB := t
}
AutosaveFile() => fixDir "\recording-r.autosave"
SaveWorkflow(closeAfter := false, typedName := "") {
    global saved
    saved := typedName
}
Emit2("PID|" DllCall("GetCurrentProcessId"))
StartRecording()
Out(recording && IsObject(recFiles) && recStartTick > 0, "StartRecording: recording, the Downloads watch begun, the start tick set")
Out(recMeta.Length = 0 && recStartCount = 2, "...the metadata reset, the take after the 2 earlier steps")
t := A_TickCount
RecPush(["focus", "ahk_exe zebra.exe", "", ""], "n", 0, t)
Sleep(60)
RecPush(["click", "ahk_exe zebra.exe", "Get Statement", "10,10"], "n", 0, A_TickCount)
Sleep(100)
FileAppend("%PDF- a made-up statement for Smith", fixDir "\Downloads\Smith 2026.pdf")
loop 8 {
    Sleep(40)
    RecPollDownloads()
}
Out(recFiles.seen.Length = 1, "two polls: the new file is seen once (the older one is not a download)", recFiles.seen.Length)
; F9 or "open record my steps" while the dialog is up (a timer runs during
; it, like a hotkey would): no take starts
global startedDuring := ""
TryStartDuringReview() {
    global startedDuring, recording
    if !WinExist("Recording Finished ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId"))
        return
    SetTimer(TryStartDuringReview, 0)
    StartRecording()
    startedDuring := recording ? "started" : "refused"
    if recording
        StopRecording(false)
}
SetTimer(TryStartDuringReview, 100)
Emit2("G|" g.Hwnd)
StopRecording(true)
SetTimer(TryStartDuringReview, 0)
Out(startedDuring == "refused", "Record while Recording Finished is up: no take starts", startedDuring)
Out(saved == "Zebra Holdings", "Save in the real dialog: the save path gets the cleaned name", saved)
Out(Ser(steps) == "waitfile|Download|| // ask|Client|| // focus|ahk_exe zebra.exe|| // click|ahk_exe zebra.exe|Get Statement|10,10"
    . " // waitfile|Download 2||", "the download became a wait after the click, named Download 2: the earlier Download is left alone"
    , Ser(steps))
asv := ""
try asv := FileRead(AutosaveFile(), "UTF-8")
Out(InStr(asv, "waitfile|Download 2||"), "the autosave holds the answered take")
g.Destroy()
recBar.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDR-END

A throwaway window for the Save As checks: "dialog" = a standard dialog,
"window" = a plain window; the title carries the tag (second argument).
BOX-BEGIN
SetTimer(() => ExitApp(), -100000)
if (A_Args[1] = "dialog")
    MsgBox("Zebra Holdings statement", "VK Stop Box " A_Args[2])
else {
    w := Gui("+AlwaysOnTop", "VK Stop Box " A_Args[2])
    w.Show("x80 y80 w300 h120 NoActivate")
}
; BOX-END
*/
