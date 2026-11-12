#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for the Workflow Studio's front door and its password
;  guard (macros\WorkflowStudio.ahk):
;
;  - Password boxes: what is typed into a password box VoiceKit
;    recognises is not recorded. The decision by table (class, style,
;    UIA's answer); then REAL typing through the lifted recorder (its
;    real keyboard observer) into a throwaway classic window (a normal
;    box, two password boxes) and a throwaway WPF window (a TextBox and a
;    UIA-only PasswordBox): each password burst becomes exactly
;    ask|Password|| (then Password 2), a Backspace inside one changes
;    nothing, a pause does not end one, and the typed characters exist
;    NOWHERE -- not in any global of the child (ListVars), not in the
;    keyboard observer's buffer, not in a step, the autosave, the REC
;    bar's notes or any file under the fixture folder. How long the
;    check takes is reported (INFO lines). Then, with no window (a
;    stand-in for the focus read and the key state): arrows, Delete,
;    Home/End, Ctrl+A, an AltGr character inside a password are part of
;    it; a pause re-reads the focus; a paste or an AltGr first key into a
;    password box starts a burst; Tab or an Alt shortcut ends one; the
;    ask step is dated by the last key. One password box, one question:
;    a box whose name says password counts (its "show password" eye
;    clicked); typing that comes back to the last password's box after
;    nothing but clicks in its window (and noted pauses) goes on with that
;    password -- the decision by table (RecPwStartKind, every case one
;    row), then the same cases typed and clicked through the lifted
;    RecChar / RecClick / FlushTypedText.
;  - Test's list of values: a secret input shows "(hidden)", and so does
;    a value built from it.
;  - The Options dialog: lifted with LoadSettings / SaveSettings; its five
;    captions; a click changes the global and the throwaway settings file
;    at once; position-only is never written; raw mode greys Maximize;
;    Close, Escape and the X all close it; a fake take after it closed
;    reads only the globals.
;  - The main window and the REC bar (their construction lifted, never
;    shown): no check boxes, the Options button between the status line
;    and Help, every caption unclipped, the REC bar's notes fit; Help
;    fits on the screen.
;  - Add Step: every row's captions unclipped (measured with each
;    control's own font; the module row's label also with modules to
;    pick), the plain window and keys labels, no AutoHotkey wording left.
;  - Where things sit in the source (read, not run).
;
;  The Studio is never launched: its functions are LIFTED out of the
;  source into throwaway child scripts in %TEMP% with stand-ins, the way
;  tests\studio-stop-selftest.ahk does. Each child writes
;  CHECK|<1 or 0>|<name>|<detail> lines (retried), relayed here. Fixture
;  names and passwords are made up.
;
;  ASCII only. Writes PASS/FAIL to studio-door-selftest.result.
; ============================================================
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("studio-door-selftest")
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-studio-door-" myPid
try DirDelete(fx, true)
DirCreate(fx)
childPid := 0, helperPids := []
OnExit(Cleanup)
Cleanup(*) {            ; returns 0: a non-zero OnExit return would veto the exit
    global childPid, helperPids, fx
    static done := false
    if done                          ; called before the footer, and again on exit
        return 0
    done := true
    if (childPid && ProcessExist(childPid))
        RunWait('taskkill /T /F /PID ' childPid, , "Hide")
    for p in helperPids
        if ProcessExist(p)
            RunWait('taskkill /T /F /PID ' p, , "Hide")
    Sleep(200)
    try DirDelete(fx, true)
    return 0
}
DASH := Chr(0x2014)

; ---- lift the functions out of the source ----
root := A_ScriptDir "\.."
src := FileRead(root "\macros\WorkflowStudio.ahk", "UTF-8")
Lift(names) {
    global src
    out := ""
    for fn in names {
        if RegExMatch(src, "ms)^" fn "\([^\r\n]*\{\h*\R.*?^\}", &m)     ; the definition, not a call
            out .= m[0] "`n`n"
        else
            Check("lift: found " fn " in WorkflowStudio.ahk", false)
    }
    return out
}
Body(fn) => RegExMatch(src, "ms)^" fn "\([^\r\n]*\{\h*\R(.*?)^\}", &m) ? m[1] : ""
me := FileRead(A_ScriptFullPath, "UTF-8")
Block(tag) => RegExMatch(me, "s)" tag "-BEGIN\R(.*?)\R;\s*" tag "-END", &m) ? m[1] : ""
drvCommon := Block("CHILDCOMMON"), drvP := Block("CHILDP"), drvT := Block("CHILDT"), drvO := Block("CHILDO")
drvM := Block("CHILDM"), drvL := Block("CHILDL"), tgtSrc := Block("TARGET"), wpfSrc := Block("WPF"), drvQ := Block("CHILDQ")
Check("lift: found every child driver at the end of this file", drvCommon != "" && drvP != "" && drvT != ""
    && drvO != "" && drvM != "" && drvL != "" && tgtSrc != "" && wpfSrc != "" && drvQ != "")
Head := "#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
Inc(names*) {
    global root
    s := ""
    for n in names
        s .= '#Include "' root '\lib\' n '.ahk"' "`n"
    return s
}
RunChild(path, args, timeoutS := 100) {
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
    for row in StrSplit(StrReplace(txt, "`r"), "`n") {
        p := StrSplit(row, "|", , 4)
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
ChildLine(path, prefix, timeoutMs := 15000) {
    start := A_TickCount
    loop {
        for row in StrSplit(StrReplace(ChildText(path), "`r"), "`n")
            if (InStr(row, prefix) = 1)
                return row
        if (A_TickCount - start > timeoutMs)
            return ""
        Sleep(100)
    }
}
StrCount(h, n) => (StrLen(h) - StrLen(StrReplace(h, n))) // StrLen(n)

; ---------- 1. where things sit in the source ----------------------------
Say("about to: source checks")
bad := ""
for nm in ["chkCloseTabs", "chkMaxWins", "chkCoordsOnly", "chkRawInput", "chkJitter", "SyncRawUI"]
    if InStr(src, nm)
        bad .= nm " "
Check("no option check box is left on the main window (nor anything that read one)", bad = "", bad)
Check("the five options are plain globals", RegExMatch(src, "m)^optCloseTabs := 0") && RegExMatch(src, "m)^optMaxWins := 1")
    && RegExMatch(src, "m)^optCoordsOnly := 0") && RegExMatch(src, "m)^optRawInput := 0") && RegExMatch(src, "m)^optJitter := 1"))
Check("the status line, then Options (w80), then Help: the row keeps its width"
    , RegExMatch(src, 'statusBar := g\.AddText\("xm y\+14 w560 h30", ""\)\R'
        . 'btnOptions := g\.AddButton\("x\+8 yp w80 h30", "Options"\)\R'
        . 'btnHelp := g\.AddButton\("x\+8 yp w64 h30", "Help"\)'))
Check("Options opens the Options dialog", InStr(src, 'btnOptions.OnEvent("Click", OptionsDialog)'))
Check("LoadSettings fills the globals at start-up", RegExMatch(src, "m)^LoadSettings\(\)\R"))
Check("no key history is kept (KeyHistory, A_PriorKey)", RegExMatch(src, "m)^KeyHistory\(0\)"))
bHook := Body("StartKeyHook")
Check("the keyboard observer keeps no copy of what is typed (L0)", InStr(bHook, 'InputHook("V L0")'), bHook)
bChar := Body("RecChar")
Check("RecChar: a burst's first character is the one with nothing typed and no password burst"
    , InStr(bChar, 'if (typedBuf = "" && !recPwBurst) {'))
pCheck := InStr(bChar, "if RecPwBegin()"), pApp := InStr(bChar, "typedBuf .= char")
pCrit := RegExMatch(bChar, "m)^\s*Critical\s*$")
Check("RecChar holds its thread Critical before the password check (the next characters wait for it)"
    , pCrit && pCheck && pCrit < pCheck, pCrit " " pCheck)
Check("...the password check comes before anything is added to typedBuf", pCheck && pApp && pCheck < pApp, pCheck " " pApp)
Check("RecChar: inside a password burst it returns before typedBuf, the bar or a step"
    , RegExMatch(bChar, "s)if recPwBurst \{\R\s*recPwBurst := lastCharTick := recLastAct := A_TickCount\R\s*return\R\s*\}\R\s*typedBuf \.= char"))
Check("RecTick: a pause does not end a password burst (only typed text is written down when idle)"
    , InStr(Body("RecTick"), 'if (typedBuf != "" && A_TickCount - lastCharTick > 1500)'))
Check("RecChar: after a pause inside a password burst the focus is read again, and only another box ends it"
    , InStr(bChar, "if (recPwBurst && A_TickCount - recPwBurst > 1500 && !RecPwStillIn(recPwBox, RecFocusRead(recPwBox)))`n        FlushTypedText()"))
bKey := Body("RecKeyDown")
pEdit := InStr(bKey, "if (recPwBurst && RecPwEditKey(key, ctrl, alt, win)) {"), pBs := InStr(bKey, 'if (key = "Backspace" && mods = "") {')
pStartK := InStr(bKey, "RecPwStartKey(key, ctrl, alt, win, shift)"), pCritK := RegExMatch(bKey, "m)^\s*Critical\s*$")
Check("RecKeyDown: a key that edits a password is part of its burst, checked before any key is recorded"
    , pEdit && pBs && pEdit < pBs, pEdit " " pBs)
Check("...and a paste or an AltGr key with nothing typed reads the focus (Critical) before it is recorded"
    , pStartK && pCritK > pStartK && pStartK < pBs, pStartK " " pCritK " " pBs)
bStart := Body("StartRecording")
Check("StartRecording: no password burst carries over", InStr(bStart, "recPwBurst := 0"))
Check("...nor a remembered password box", InStr(bStart, 'recPwBox := "", recPwSame := false'))
bStop := Body("StopRecording")
pFl := InStr(bStop, "try FlushTypedText()"), pLet := InStr(bStop, 'recPwBox := "", recPwSame := false')
Check("StopRecording lets go of the remembered box (and its UIA element) after the take's last flush"
    , pFl && pLet > pFl, pFl " " pLet)
bRead := Body("RecFocusRead")
pTry := InStr(bRead, "try {"), pNm := InStr(bRead, "f.label := UiaName(el)")
Check("RecFocusRead: the name is one more read on the focused UIA element, inside the same try (no COM for a classic edit)"
    , pTry && pNm > pTry && InStr(bRead, "f.named := WfIsSecretInput(f.label)") > pNm
    && InStr(bRead, "if !RecPasswordClassic(f.cls) {") < pTry, pTry " " pNm)
Check("the REC bar's first note: just do the task, then click Stop"
    , InStr(bStart, 'UpdateRecBar("Recording ' DASH ' just do the task, then click Stop.")'))
Check("...and no hotkey list on the bar", !InStr(src, "Ctrl+Alt+Shift:  H hover"))
bHelp := Body("ShowHelp")
Check("Help lists the four keys", InStr(bHelp, "hold Ctrl+Alt+Shift and press") && InStr(bHelp, "H   hover")
    && InStr(bHelp, "I   ask") && InStr(bHelp, "C   collect") && InStr(bHelp, "X   stop"))
Check("Help says where a password box can't be recognised, and that a sheet is plain text"
    , InStr(bHelp, "Remote Desktop or Citrix window, a Java program, a custom-drawn box,")
    && InStr(bHelp, "or when a password manager types for you") && InStr(bHelp, "that file is plain text"))
Check("...and no longer tells the user not to type passwords at all", !InStr(bHelp, "don't type passwords while recording"))
Check("...and that a box with its password shown is still left out (its name, or typing already begun)"
    , InStr(bHelp, 'A box whose ``"show password``" eye you clicked is still left out when its')
    && InStr(bHelp, "name says password or PIN, or when you had already begun typing into it."))
Check("the header comment says a password box is not recorded, and where that can't be told"
    , InStr(src, "Typing into a password box VoiceKit recognises is not") && !InStr(src, "Don't type passwords while recording"))
Check("Test's list: a secret input shows (hidden)", InStr(Body("TestRun"), '(WfIsSecretInput(l) ? "(hidden)"'))
Check("the recorder never reads an option from a control",
    !RegExMatch(src, "opt(CloseTabs|MaxWins|CoordsOnly|RawInput|Jitter)\.Value"))

; ---------- 2. password boxes (child P) -----------------------------------
Say("about to: child P (password boxes, real typing)")
FileAppend(Head . tgtSrc "`n", fx "\target.ahk", "UTF-8")
FileAppend(wpfSrc "`n", fx "\wpf.ps1", "UTF-8")
Run('"' A_AhkPath '" "' fx '\target.ahk" ' myPid, fx, , &tPid)
helperPids.Push(tPid)
hT := WinWait("VK Door Target " myPid " ahk_pid " tPid, , 10)
Run('powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "' fx '\wpf.ps1" -Tag ' myPid ' -Out "' fx '\wpf-len.txt"'
    , fx, "Hide", &wPid)
helperPids.Push(wPid)
hW := WinWait("VK Door WPF " myPid, , 30)
Check("the two throwaway windows opened (classic, WPF)", hT && hW, hT " " hW)
childP := fx "\door-p.ahk"
FileAppend(Head . "KeyHistory(0)`n" . Inc("_Common", "Workflow")
    . Lift(["RecChar", "RecKeyDown", "FlushTypedText", "RecTick", "RecPush", "RecMarkPause", "UpdateRecBar"
        , "StartKeyHook", "StopKeyHook", "RecFocusRead", "RecPwBegin", "RecPwStartKind", "RecPwAfterOk", "RecPwSameSpot"
        , "RecPwStillIn", "RecRectsOverlapHalf", "RecPasswordClassic", "RecIsPasswordBox"
        , "RecPasswordName", "RecValueNames", "RecDefinedNames", "ClassifyWindow", "WriteAutosave", "RecPwEditKey", "RecPwStartKey"])
    . drvCommon "`n" drvP "`n", childP, "UTF-8")
RunChild(childP, hT " " hW ' "' fx '"', 110)
wl := ""
try wl := FileRead(fx "\wpf-len.txt", "UTF-8")
for p in helperPids
    if ProcessExist(p)
        RunWait('taskkill /T /F /PID ' p, , "Hide")
helperPids := []
Check("...the WPF PasswordBox really got the typed password (its length, 7)", Trim(wl, " `t`r`n") = "7", wl)
; every file the fixture holds now (the child's autosave, its output, the
; helpers' files): none holds a typed password character run
leak := ""
loop files fx "\*.*", "R" {
    if (A_LoopFileExt = "ahk" || A_LoopFileExt = "ps1")
        continue                      ; the drivers themselves quote the made-up passwords
    t := ""
    try t := FileRead(A_LoopFileFullPath)
    for pw in ["Zq7!p", "Other9", "Wq9pass"]
        if InStr(t, pw, true)
            leak .= A_LoopFileName ":" pw " "
}
Check("no file under the fixture folder holds a typed password", leak = "", leak)

; ---------- 2b. the password burst's keys and pauses (child Q) -------------
Say("about to: child Q (keys and pauses inside a password burst)")
childQ := fx "\door-q.ahk"
FileAppend(Head . Inc("_Common", "Workflow")
    . Lift(["RecChar", "RecKeyDown", "FlushTypedText", "RecTick", "RecPush", "RecMarkPause", "RecPasswordName"
        , "RecValueNames", "RecDefinedNames", "RecPwEditKey", "RecPwStartKey", "RecPwBegin", "RecPwStartKind"
        , "RecPwAfterOk", "RecPwSameSpot", "RecPwStillIn", "RecRectsOverlapHalf", "RecIsPasswordBox", "RecPasswordClassic"
        , "RecClick"])
    . drvCommon "`n" drvQ "`n", childQ, "UTF-8")
RunChild(childQ, "")

; ---------- 3. Test's list of values (child T) ----------------------------
Say("about to: child T (Test's list hides a secret input)")
childT := fx "\door-t.ahk"
FileAppend(Head . Inc("_Common", "Workflow", "Theme") . Lift(["UndefinedVarsOk", "TestRun", "BlockBalanceError"])
    . drvCommon "`n" drvT "`n", childT, "UTF-8")
RunChild(childT, '"' fx '"')

; ---------- 4. the Options dialog (child O) -------------------------------
Say("about to: child O (the Options dialog)")
childO := fx "\door-o.ahk"
iniO := fx "\settings-o.ini"
FileAppend(Head . Inc("_Common", "Workflow", "Theme")
    . Lift(["OptionsDialog", "LoadSettings", "SaveSettings", "RecMarkPause", "RecEnsureMax", "RecStopHint", "RecPositionNote"])
    . drvCommon "`n" drvO "`n", childO, "UTF-8")
StartChild(childO, '"' iniO '"')
oPid := 0
if (row := ChildLine(childO, "PID|"))
    oPid := Integer(StrSplit(row, "|")[2])
gO := (row := ChildLine(childO, "G|")) ? Integer(StrSplit(row, "|")[2]) : 0
OCtls(dlg) {
    out := []
    try for h in WinGetControlsHwnd("ahk_id " dlg) {
        c := {h: h, cls: WinGetClass("ahk_id " h), text: "", style: 0, on: 0, en: 0}
        try c.text := ControlGetText(h)
        try c.style := ControlGetStyle(h)
        try c.on := ControlGetChecked(h)
        try c.en := ControlGetEnabled(h)
        out.Push(c)
    }
    return out
}
Boxes(dlg) {
    out := []
    for c in OCtls(dlg)
        if (c.cls = "Button" && (c.style & 0xF) = 3)           ; BS_AUTOCHECKBOX
            out.Push(c)
    return out
}
BoxBy(dlg, start) {
    for c in Boxes(dlg)
        if (InStr(c.text, start) = 1)
            return c
    return {h: 0, on: -1, en: -1, text: ""}
}
ClickBox(dlg, start) {
    c := BoxBy(dlg, start)
    if c.h
        PostMessage(0xF5, 0, 0, c.h)                              ; BM_CLICK: as a mouse click
    Sleep(500)
}
LastState() {
    global childO
    last := ""
    for row in StrSplit(StrReplace(ChildText(childO), "`r"), "`n")
        if (InStr(row, "STATE|") = 1)
            last := row
    return last
}
Ini(key, sect := "Studio") => IniRead(iniO, sect, key, "<absent>")
CAPS := ["Close browser tabs before recording"
    , "Maximize windows while recording  (steadier playback)"
    , "Record clicks by position only  (skip element names " DASH " for maps, canvases, games)"
    , "Record raw input only  (no auto Waits, window switches, or maximizing " DASH " just what you do)"
    , "Vary click positions slightly when running  (clicking the same pixel every pass looks automated)"]
d := oPid ? WinWait("Options ahk_class AutoHotkeyGUI ahk_pid " oPid, , 15) : 0
Check("Options: the dialog opened in the child", d, d ? "" : SubStr(ChildText(childO), -300))
if d {
    Sleep(400)
    got := ""
    for c in Boxes(d)
        got .= (A_Index > 1 ? "|" : "") c.text
    want := ""
    for c in CAPS
        want .= (A_Index > 1 ? "|" : "") c
    Check("Options: five check boxes with today's captions, in order", got == want, got)
    Check("...and a Close button", ControlGetText(OCtls(d)[OCtls(d).Length].h) == "Close")
    Check("...owned by the Studio window", DllCall("GetWindow", "ptr", d, "uint", 4, "ptr") = gO, gO)
    Check("...built from the globals (tabs off, maximize on and enabled, position off, raw off, vary on)"
        , BoxBy(d, "Close browser").on = 0 && BoxBy(d, "Maximize").on = 1 && BoxBy(d, "Maximize").en = 1
        && BoxBy(d, "Record clicks").on = 0 && BoxBy(d, "Record raw").on = 0 && BoxBy(d, "Vary").on = 1)
    ClickBox(d, "Close browser")
    Check("Options: a click on Close browser tabs sets its global and saves at once"
        , InStr(LastState(), "STATE|1,1,0,0,1") && Ini("CloseBrowserTabs") = "1", LastState() " / " Ini("CloseBrowserTabs"))
    ClickBox(d, "Record raw")
    Check("Options: raw input on: saved, and Maximize greyed (its own tick kept)"
        , InStr(LastState(), "STATE|1,1,0,1,1") && Ini("RawInput") = "1" && BoxBy(d, "Maximize").en = 0
        && BoxBy(d, "Maximize").on = 1 && Ini("MaximizeWhileRecording") = "1", LastState())
    ClickBox(d, "Record raw")
    Check("...raw off again: Maximize back", InStr(LastState(), "STATE|1,1,0,0,1") && BoxBy(d, "Maximize").en = 1
        && Ini("RawInput") = "0", LastState())
    ClickBox(d, "Record clicks")
    Check("Options: position-only sets its global for the session and is never written"
        , InStr(LastState(), "STATE|1,1,1,0,1") && Ini("CoordsOnly") = "<absent>", LastState() " / " Ini("CoordsOnly"))
    ClickBox(d, "Vary")
    Check("Options: vary off: ClickJitter 0 in [Workflow]", InStr(LastState(), "STATE|1,1,1,0,0")
        && Ini("ClickJitter", "Workflow") = "0", Ini("ClickJitter", "Workflow"))
    ClickBox(d, "Vary")
    Check("...on again: the 3 px default", Ini("ClickJitter", "Workflow") = "3", Ini("ClickJitter", "Workflow"))
    ClickBox(d, "Maximize")
    Check("Options: Maximize off: saved", InStr(LastState(), "STATE|1,0,1,0,1") && Ini("MaximizeWhileRecording") = "0", LastState())
    for c in OCtls(d)
        if (c.cls = "Button" && c.text == "Close")
            PostMessage(0xF5, 0, 0, c.h)
    Check("Options: Close closes it", WinWaitClose("ahk_id " d, , 5) && ChildLine(childO, "CLOSED|1", 5000) != "")
    d2 := WinWait("Options ahk_class AutoHotkeyGUI ahk_pid " oPid, , 10)
    Sleep(400)
    Check("Options again: the boxes show the changed globals (tabs on, maximize off, position on)"
        , d2 && BoxBy(d2, "Close browser").on = 1 && BoxBy(d2, "Maximize").on = 0 && BoxBy(d2, "Record clicks").on = 1)
    ClickBox(d2, "Close browser")
    for c in OCtls(d2)
        if (c.cls = "Button" && c.text == "Close")
            ControlSend("{Escape}", c.h)
    Check("Options: Escape closes it, and keeps the change made before it"
        , d2 && WinWaitClose("ahk_id " d2, , 5) && ChildLine(childO, "CLOSED|2", 5000) != "" && Ini("CloseBrowserTabs") = "0")
    d3 := WinWait("Options ahk_class AutoHotkeyGUI ahk_pid " oPid, , 10)
    Sleep(400)
    ClickBox(d3, "Record raw")
    WinClose("ahk_id " d3)
    Check("Options: the X closes it, and keeps the change made before it"
        , d3 && WinWaitClose("ahk_id " d3, , 5) && ChildLine(childO, "CLOSED|3", 5000) != "" && Ini("RawInput") = "1")
}
ChildLine(childO, "DONE|", 30000)
if (childPid && ProcessExist(childPid))
    ProcessWaitClose(childPid, 10)
if (childPid && ProcessExist(childPid))
    RunWait('taskkill /T /F /PID ' childPid, , "Hide")
childPid := 0
Relay(childO)

; ---------- 5. the main window, the REC bar, Help (child M) ---------------
Say("about to: child M (main window, REC bar, Help)")
mainSrc := ""
if RegExMatch(src, 's)\Rg := Gui\("\+AlwaysOnTop", "Workflow Studio"\).*?\RThemeBar\(recBar, [^\r\n]*', &m)
    mainSrc := StrReplace(m[0], '"Workflow Studio")', '"VK Door Main " DllCall("GetCurrentProcessId"))')
Check("lift: found the main window and REC bar construction", mainSrc != "")
childM := fx "\door-m.ahk"
FileAppend(Head . Inc("_Common", "Workflow", "Theme") . "global g := 0, recBar := 0`n"
    . "StopRecording(review := true) {`n}`n" . Lift(["ShowHelp"])
    . drvCommon "`n" drvM "`nMainBuild() {`n    global`n" mainSrc "`n}`n", childM, "UTF-8")
RunChild(childM, "")

; ---------- 6. Add Step captions (child L) --------------------------------
Say("about to: child L (Add Step captions)")
lifted := ""
if RegExMatch(src, "ms)^typeIds\s+:=.*?^typeLabels\s+:=.*?\]\h*$", &m)
    lifted .= m[0] "`n`n"
else
    Check("lift: found the typeIds..typeLabels arrays in WorkflowStudio.ahk", false)
childL := fx "\door-l.ahk"
DirCreate(fx "\modules")
FileAppend(Head . Inc("_Common", "Workflow", "Theme")
    . 'wfModuleRoot := "' fx '\modules"' "`n"
    . "ClassifyWindow(hwnd) => `"`"`nPickNameAt(x, y, hwnd) => `"`"`nWinRelPoint(hwnd, x, y) => `"`"`n"
    . lifted . Lift(["StepDialog", "NewValueDialog"]) . drvCommon "`n" drvL "`n", childL, "UTF-8")
RunChild(childL, "")

; tidy up BEFORE the footer: a runner may end this process as soon as it
; reads the verdict, before an OnExit handler gets to run
Cleanup()
TestEnd()

/* The child drivers, appended after the lifted functions (never run here).

Shared by every child: its output file (first argument), the retried
writer and the error trap.
CHILDCOMMON-BEGIN
global outFile := A_Args[1]
; an error is the suite's to report, never a line in the dev tree's logs
OnError(LogUncaughtError, 0)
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
Ser(list) {
    s := ""
    for i, st in list
        s .= (i > 1 ? " // " : "") st[1] "|" st[2] "|" st[3] "|" st[4]
    return s
}
Qpc() {
    static f := 0
    if !f
        DllCall("QueryPerformanceFrequency", "int64*", &f)
    DllCall("QueryPerformanceCounter", "int64*", &c := 0)
    return c * 1000.0 / f
}
; Does a control's caption fit it, measured with the control's own font?
; A Static wraps: the height its text needs at its width must fit its
; height. A button or check box: one line, plus the box and its gap.
CapFits(h, &need := 0, &have := 0) {
    txt := ControlGetText(h), cls := WinGetClass("ahk_id " h)
    hf := SendMessage(0x31, 0, 0, h)                          ; WM_GETFONT
    rc := Buffer(16, 0)
    DllCall("GetClientRect", "ptr", h, "ptr", rc)
    w := NumGet(rc, 8, "int"), ht := NumGet(rc, 12, "int")
    hdc := DllCall("GetDC", "ptr", h, "ptr")
    old := DllCall("SelectObject", "ptr", hdc, "ptr", hf, "ptr")
    if (cls = "Static") {
        r := Buffer(16, 0), NumPut("int", w, r, 8)
        DllCall("DrawTextW", "ptr", hdc, "wstr", txt, "int", -1, "ptr", r, "uint", 0x410 | 0x10 | 0x40)  ; CALCRECT|WORDBREAK|EXPANDTABS
        need := NumGet(r, 12, "int"), have := ht
    } else {
        sz := Buffer(8)
        DllCall("GetTextExtentPoint32W", "ptr", hdc, "wstr", StrReplace(txt, "&", ""), "int", StrLen(StrReplace(txt, "&", "")), "ptr", sz)
        dpi := DllCall("GetDpiForWindow", "ptr", h, "uint")
        style := ControlGetStyle(h) & 0xF
        extra := (style = 2 || style = 3 || style = 5 || style = 6) ? Round(18 * dpi / 96) : Round(10 * dpi / 96)
        need := NumGet(sz, 0, "int") + extra, have := w
    }
    DllCall("SelectObject", "ptr", hdc, "ptr", old)
    DllCall("ReleaseDC", "ptr", h, "ptr", hdc)
    return need <= have
}
; CHILDCOMMON-END

Child P: the password guard, against real windows. The keyboard observer
is the lifted StartKeyHook (InputHook "V L0"); the keys are sent by this
child, which the observer sees like a user's. Arguments: the classic
target, the WPF target, the fixture folder.
CHILDP-BEGIN
global hT := Integer(A_Args[2]), hW := Integer(A_Args[3]), fixDir := A_Args[4]
global steps := [], recStartCount := 0, recMeta := [], recording := true, recStopping := false, dirty := false
global typedBuf := "", lastCharTick := 0, recLastAct := 0, recSuppress := false, recPwBurst := 0, ih := ""
global recLastHwnd := 0, recLastCrit := "", optRawInput := 1, recPwBox := "", recPwSame := false
PwNow() {                       ; is the focus a password box, as a burst starting now would read it
    f := RecFocusRead()
    return RecIsPasswordBox(f.cls, f.style, f.uia, f.named)
}
class BarNote {
    hist := []
    Text {
        get => this.hist.Length ? this.hist[this.hist.Length] : ""
        set => this.hist.Push(value)
    }
}
global recNote := BarNote(), recCount := BarNote()
AutosaveFile() => fixDir "\recording.autosave"
ExplorerPath(hwnd) => ""
RecWarmBrowser(h) {
}
RecPollDownloads() {
}
Front(h, ctl := 0) {
    try WinActivate("ahk_id " h)
    ok := WinWaitActive("ahk_id " h, , 3)
    if ctl
        try ControlFocus(ctl, "ahk_id " h)
    Sleep(250)
    return ok
}
Ctl(h, n, cls := "Edit") {
    k := 0
    for c in WinGetControlsHwnd("ahk_id " h)
        if (WinGetClass("ahk_id " c) = cls && ++k = n)
            return c
    return 0
}
BarText() {
    s := ""
    for t in recNote.hist
        s .= t " ~ "
    return s
}

; ---- 1. the decision, by table ----
for row in [["Edit", 0x50010020, 0, true, "a classic edit with ES_PASSWORD"]
        , ["Edit", 0x50010000, 1, false, "a classic edit without it (UIA is not asked for an edit)"]
        , ["WindowsForms10.EDIT.app.0.141b42a_r6_ad1", 0x20, 0, true, "a WinForms edit with ES_PASSWORD"]
        , ["TEdit", 0x20, 0, true, "a Delphi edit with ES_PASSWORD"]
        , ["RICHEDIT50W", 0x20, 0, true, "a rich edit with ES_PASSWORD"]
        , ["Chrome_RenderWidgetHostHWND", 0, 1, true, "a browser page whose focus UIA says is a password"]
        , ["Chrome_RenderWidgetHostHWND", 0x20, 0, false, "a browser page UIA says is not (a 0x20 style bit means nothing there)"]
        , ["HwndWrapper[PowerShell;;1]", 0, 1, true, "WPF: UIA says password"]
        , ["Qt5QWindowIcon", 0, 0, false, "Qt: UIA says no (or failed)"]
        , ["", 0, 0, false, "nothing read"]
        , ["Button", 0x20, 0, false, "a button"]]
    Out(RecIsPasswordBox(row[1], row[2], row[3]) = row[4], "decision: " row[5] " -> " (row[4] ? "password" : "not"))
for row in [["Chrome_RenderWidgetHostHWND", 0, 0, 1, true, "a browser box whose name says password (its eye clicked)"]
        , ["HwndWrapper[PowerShell;;1]", 0, 1, 1, true, "WPF: UIA says password and the name does too"]
        , ["Qt5QWindowIcon", 0, 0, 0, false, "neither the mark nor the name"]
        , ["Edit", 0x50010000, 0, 1, false, "a classic edit without ES_PASSWORD: its name is never read (it has none of its own)"]]
    Out(RecIsPasswordBox(row[1], row[2], row[3], row[4]) = row[5], "decision: " row[6] " -> " (row[5] ? "password" : "not"))
Out(RecPasswordClassic("Edit") && RecPasswordClassic("WindowsForms10.EDIT.app") && !RecPasswordClassic("Chrome_WidgetWin_1")
    && !RecPasswordClassic(""), "the classic test alone decides for an edit class, and only for one")

; ---- 2. the name a password burst becomes ----
steps := [["ask", "Password", "", ""], ["fill", "w", "x", "{{password 2}}"]]
Out(RecPasswordName() == "Password 3", "name: Password and Password 2 taken (any case, an input too) -> Password 3", RecPasswordName())
steps := [["set", "Password", "x", ""]]
Out(RecPasswordName() == "Password 2", "name: a Set called Password -> Password 2", RecPasswordName())
steps := []
Out(RecPasswordName() == "Password", "name: nothing taken -> Password")
dn := RecDefinedNames([["ask", "Client", "", ""], ["ask", "Password", "", ""], ["set", "Greeting", "x", ""]])
Out(dn.Length = 2 && dn[1] == "Password" && dn[2] == "Greeting"
    , "a secret input counts as a name the workflow makes (a typed value can't take it); an ordinary input doesn't")
dn := RecDefinedNames([["fill", "w", "Login", "{{Portal password}}"], ["text", "{{Client}}", "", ""]])
Out(dn.Length = 1 && dn[1] == "Portal password", "...so does one made an input by a {{Name}} alone (no ask step)", dn.Length ? dn[1] : "")

; ---- 3. own window: a failed or refused read is "not a password box" ----
own := Gui("+AlwaysOnTop", "VK Door Own " DllCall("GetCurrentProcessId"))
ob := own.AddButton("w200", "Zebra Holdings")
own.Show("x30 y30 NoActivate")
Front(own.Hwnd, ob.Hwnd)
t0 := Qpc()
r := PwNow()
Out(r = false, "own window focused: no, and UIA is never pointed at this process (it would hang)", Format("{:.1f} ms", Qpc() - t0))
own.Destroy()

; ---- 4. real typing into the classic window ----
eNorm := Ctl(hT, 1), ePw1 := Ctl(hT, 2), ePw2 := Ctl(hT, 3)
Out(eNorm && ePw1 && ePw2 && (ControlGetStyle(ePw1) & 0x20) && !(ControlGetStyle(eNorm) & 0x20), "classic target: a normal box and two password boxes")
StartKeyHook()
Front(hT, eNorm)
SetKeyDelay(30, 20)
SendEvent("James")
Sleep(200)
SendEvent("{Tab}")
Sleep(250)
SendEvent("{Raw}Zq7!p")
Sleep(150)
Out(recPwBurst > 0 && typedBuf == "", "a burst into a password box: the burst is on and nothing is in typedBuf", recPwBurst " [" typedBuf "]")
Out(recNote.Text == "Typing into a password box " Chr(0x2014) " not recorded.`nThe workflow will ask for it."
    , "...the REC bar says so, in full", recNote.Text)
SendEvent("{Backspace}")
Sleep(150)
SendEvent("x")
Sleep(200)
Out(steps.Length = 2 && typedBuf == "", "...a Backspace inside it records nothing and un-types nothing", Ser(steps))
SendEvent("{Tab}")
Sleep(250)
SendEvent("Other9")
Sleep(1700)
RecTick()                          ; a pause: the burst goes on
Out(recPwBurst > 0 && steps.Length = 4, "...a pause of 1.7 s does not end a password burst", Ser(steps))
SendEvent("x")                     ; more of the same password after the pause
Sleep(200)
SendEvent("{Tab}")
Sleep(250)
Out(Ser(steps) == "text|James|| // keys|{Tab}|| // ask|Password|| // keys|{Tab}|| // ask|Password 2|| // keys|{Tab}||"
    , "classic: James, Tab, a password, Tab, another with a pause in it, Tab: text, keys, ask Password, keys, ask Password 2, keys", Ser(steps))
Out(recPwBurst = 0 && typedBuf == "", "...the Tab ended the second password burst")
Out(IsObject(ih) && ih.Input == "", "...the keyboard observer's own buffer holds nothing (L0)", IsObject(ih) ? StrLen(ih.Input) : "no hook")
Out(A_PriorKey = "", "...and there is no key history (KeyHistory 0)", A_PriorKey)
Out(recMeta.Length = steps.Length, "...each step with its metadata")
asv := ""
try asv := FileRead(AutosaveFile(), "UTF-8")
Out(InStr(asv, "ask|Password||") && !InStr(asv, "Zq7") && !InStr(asv, "Other9") && !InStr(asv, "q7!p")
    , "the autosave holds the ask step and no typed password", StrLen(asv) " chars")
bt := BarText()
Out(InStr(bt, "James") && !InStr(bt, "Zq7") && !InStr(bt, "Other9") && !InStr(bt, "Z") && !InStr(bt, "Oth")
    , "the REC bar showed the normal typing and no character of a password", bt)

; ---- 5. real typing into WPF (a UIA-only password box) ----
steps := [], recMeta := [], recNote.hist := []
Front(hW)
Sleep(400)
times := []
loop 15 {
    t0 := Qpc()
    a := PwNow()
    times.Push(Qpc() - t0)
}
Info("RecFocusRead, WPF TextBox focused (the UIA read, with the name): " Stats(times))
Out(a = false, "WPF: the TextBox is not a password box", a)
SendEvent("Smith")
Sleep(200)
SendEvent("{Tab}")
Sleep(300)
times := []
loop 15 {
    t0 := Qpc()
    a := PwNow()
    times.Push(Qpc() - t0)
}
Info("RecFocusRead, WPF PasswordBox focused (the UIA read, with the name and the rectangle): " Stats(times))
fp := RecFocusRead()
Out(fp.uia = 1 && IsObject(fp.rect) && fp.rect.w > 0 && fp.rect.h > 0, "WPF: a password box's rectangle is read", IsObject(fp.rect) ? fp.rect.w "x" fp.rect.h : "none")
fp := ""
el := UiaFocused(), times := []
loop 15 {
    t0 := Qpc()
    WfIsSecretInput(UiaName(el))
    times.Push(Qpc() - t0)
}
Info("...of which the name read alone (UiaName + the secret rule): " Stats(times))
el := ""
Out(a = true, "WPF: the PasswordBox is one (UIA only: its window is no edit control)", a)
SendEvent("{Raw}Wq9pass")
Sleep(1700)
RecTick()
SendEvent("{Tab}")
Sleep(300)
Out(Ser(steps) == "text|Smith|| // keys|{Tab}|| // ask|Password|| // keys|{Tab}||", "WPF: Smith, Tab, a password, Tab: text, keys, ask Password, keys", Ser(steps))
; The Tab went on to a plain TextBox whose accessible name is "Password":
; Windows doesn't mark it, its name makes it a password box all the same.
fn := RecFocusRead()
Out(fn.uia = 0 && fn.named = 1 && fn.label == "Password" && PwNow(), "WPF: a plain TextBox named Password counts by its name alone"
    , fn.uia " " fn.named " [" fn.label "]")
Out(IsObject(fn.rect) && fn.rect.w > 0, "...and its rectangle is read (it is a password box)", IsObject(fn.rect) ? fn.rect.w : "none")
fn2 := RecFocusRead({win: fn.win, el: fn.el})
Out(fn2.same = 1, "...read again with it remembered: UIA says the same element", fn2.same)
SendEvent("+{Tab}+{Tab}")      ; back to the first, ordinary TextBox
Sleep(300)
fo := RecFocusRead({win: fn.win, el: fn.el})
Out(fo.same = 0 && fo.named = 0 && fo.uia = 0 && !PwNow(), "...the ordinary TextBox is another element, and no password box"
    , fo.same " " fo.named " " fo.uia " [" fo.label "]")
fn := fn2 := fo := ""
Front(hT, eNorm)
times := []
loop 15 {
    t0 := Qpc()
    PwNow()
    times.Push(Qpc() - t0)
}
Info("RecFocusRead, classic edit focused (no COM): " Stats(times))
StopKeyHook()
recording := false
; the burst Stop flushes (recording off, Stop's own flush let through)
steps := [], recMeta := [], recPwBurst := A_TickCount - 50, recStopping := true
FlushTypedText()
recStopping := false
Out(Ser(steps) == "ask|Password||" && recPwBurst = 0, "Stop during a password burst: its flush writes the ask step", Ser(steps))
try WinClose("ahk_id " hW)
Sleep(800)

; ---- 6. every global of this child ----
ListVars
lv := WinWait("ahk_class AutoHotkey ahk_pid " DllCall("GetCurrentProcessId"), , 5)
vars := ""
try vars := ControlGetText("Edit1", "ahk_id " lv)
try WinHide("ahk_id " lv)
Out(InStr(vars, "recPwBurst") && InStr(vars, "typedBuf"), "ListVars: the child's globals were read", StrLen(vars) " chars")
Out(!InStr(vars, "Zq7") && !InStr(vars, "q7!p") && !InStr(vars, "Other9") && !InStr(vars, "Wq9pass") && !InStr(vars, "Wq9")
    , "no global of the recorder holds a typed password", "")
Emit2("DONE|")
ExitApp(0)
Stats(arr) {
    s := arr.Clone(), n := s.Length
    loop n - 1 {
        k := 1
        while (k < n) {
            if (s[k] > s[k + 1]) {
                t := s[k], s[k] := s[k + 1], s[k + 1] := t
            }
            k += 1
        }
    }
    return Format("{:.1f}/{:.1f}/{:.1f} ms (min/median/max of {})", s[1], s[(n + 1) // 2], s[n], n)
}
; CHILDP-END

Child Q: the password burst's keys and pauses, with no window: the lifted
recorder functions, a stand-in for the focus read (RecFocusRead: pwFocus
and the f* globals), for the key state (keyDown) and for what RecClick
reads (the mouse, the clicked name), so each case is exact.
CHILDQ-BEGIN
global steps := [], recStartCount := 0, recMeta := [], recording := true, recStopping := false, dirty := false
global typedBuf := "", lastCharTick := 0, recLastAct := 0, recSuppress := false, recPwBurst := 0
global optRawInput := 1, recLastHwnd := 0, recLastCrit := "", pwFocus := true, focusReads := 0, keyDown := Map()
global barHist := "", recPwBox := "", recPwSame := false
; what the focus read answers: pwFocus = UIA's password mark; the window,
; control, class, style, name rule, "same element" and rectangle beside it
global fWin := 100, fCtrl := 0, fCls := "", fStyle := 0, fNamed := 0, fSame := 0, fRect := "", fLabel := ""
; what RecClick reads: the mouse (moved on every click, so two never make a
; double-click), the window under it, the name of what is clicked
global mouseX := 10, mouseWin := 100, clickName := "", lastClick := {tick: 0, x: 0, y: 0, idx: 0}
global optCoordsOnly := 0, recDragPend := 0
UpdateRecBar(note, whole := false) {
    global barHist
    barHist .= note " ~ "
}
WriteAutosave() {
}
ClassifyWindow(h) => {crit: "ahk_exe zebra.exe", cmd: ""}
RecFocusRead(mem := "") {
    global
    focusReads += 1
    return {win: fWin, ctrl: fCtrl, cls: fCls, style: fStyle, uia: pwFocus ? 1 : 0, named: fNamed, same: fSame, el: "", rect: fRect, label: fLabel}
}
MouseGetPos(&x := 0, &y := 0, &w := 0, &c := 0, flag := 0) {
    global mouseX, mouseWin
    x := mouseX, y := 10, w := mouseWin
}
CaptureTarget(mx, my, hwnd, byName) => {elem: clickName, rel: "5,5"}
RecFocusIfNew(info, hwnd) {
}
RecDeferredMax(hwnd, crit) {
}
ExplorerSelection(hwnd) => ""
ClickAt(win, name) {
    global mouseX, mouseWin, clickName
    mouseX += 40, mouseWin := win, clickName := name
    RecClick("L")
}
RecWarmBrowser(h) {
}
RecPollDownloads() {
}
GetKeyState(k, m := "") {
    global keyDown
    return keyDown.Has(k) ? keyDown[k] : 0
}
Ch(s) {
    loop parse s
        RecChar(0, A_LoopField)
}
Key(k, mods*) {                ; k = [vk, sc]; mods = the modifiers held
    global keyDown
    keyDown := Map()
    for m in mods
        keyDown[m] := 1
    RecKeyDown(0, k[1], k[2])
    keyDown := Map()
}
Fresh(focus := true) {
    global
    steps := [], recMeta := [], typedBuf := "", recPwBurst := 0, recLastAct := 0, lastCharTick := 0
    pwFocus := focus, focusReads := 0, barHist := "", recPwBox := "", recPwSame := false
    fWin := 100, fCtrl := 0, fCls := "", fStyle := 0, fNamed := 0, fSame := 0, fRect := "", fLabel := ""
    lastClick := {tick: 0, x: 0, y: 0, idx: 0}, recDragPend := 0
}
Back(ms) {                     ; as if the last character came ms ago
    global
    recPwBurst -= ms, lastCharTick -= ms, recLastAct -= ms
}
LEFT := [0x25, 0x14B], RIGHT := [0x27, 0x14D], DEL := [0x2E, 0x153], HOME := [0x24, 0x147], END_ := [0x23, 0x14F]
TAB := [0x09, 0x0F], ENTER := [0x0D, 0x1C], BS := [0x08, 0x0E], KQ := [0x51, 0x10], KV := [0x56, 0x2F]
KA := [0x41, 0x1E], KS := [0x53, 0x1F], INS := [0x2D, 0x152]

Fresh()
Ch("Smi"), Key(LEFT), Key(RIGHT), Ch("X"), Key(BS), Ch("t")
FlushTypedText()
Out(Ser(steps) == "ask|Password||", "a password with arrow keys and a Backspace in it: one ask step", Ser(steps))
Out(!InStr(barHist, "Smi") && !InStr(barHist, "Typing: "), "...and the REC bar never showed a character of it", barHist)
Fresh()
Ch("Ze"), Key(DEL), Key(HOME), Key(END_), Key(HOME, "Shift"), Key(KA, "Ctrl"), Key(BS, "Ctrl"), Ch("bra")
FlushTypedText()
Out(Ser(steps) == "ask|Password||", "...Delete, Home, End, Shift+Home, Ctrl+A, Ctrl+Backspace too", Ser(steps))
Fresh()
Ch("Zeb")
Back(1600)
RecTick()
Out(recPwBurst > 0 && steps.Length = 0, "a pause of 1.6 s inside a password: RecTick does not end it", Ser(steps))
Ch("ra9")
FlushTypedText()
Out(Ser(steps) == "ask|Password||" && focusReads = 2, "...the focus is read again at the next character, still the password box: one ask"
    , Ser(steps) " / reads " focusReads)
Fresh()
Ch("Zeb")
Back(1600)
pwFocus := false               ; the program moved the focus on by itself
Ch("Smith")
FlushTypedText()
Out(steps.Length >= 2 && steps[1][1] = "ask" && Ser([steps[steps.Length]]) == "text|Smith||" && !InStr(Ser(steps), "Zeb")
    , "...a box that is no longer a password box ends it: ask, then the typing", Ser(steps))
Fresh()
Ch("Zeb")
Back(1600)
optRawInput := 0               ; pauses noted: a burst ended and begun again would show one
pwFocus := false, fSame := 1   ; the burst's own box, its characters now shown (its eye toggled from the keyboard)
Ch("ra9")
FlushTypedText()
optRawInput := 1
Out(Ser(steps) == "ask|Password||" && Count(barHist, "Typing into a password box") = 1
    , "...the burst's own box with its characters now shown: the same password goes on (one ask, no pause inside it)"
    , Ser(steps) " / " Count(barHist, "Typing into a password box"))
Fresh()
Ch("ab"), Key(KQ, "Ctrl", "Alt"), Ch("@cd")
FlushTypedText()
Out(Ser(steps) == "ask|Password||", "an AltGr character (Ctrl+Alt+Q) inside a password: one ask, no key step", Ser(steps))
Fresh()
Key(KQ, "Ctrl", "Alt"), Ch("@x")
FlushTypedText()
Out(Ser(steps) == "ask|Password||", "...an AltGr character as the password's first key: the burst starts there", Ser(steps))
Fresh()
Key(KV, "Ctrl"), Key(ENTER)
Out(Ser(steps) == "ask|Password|| // keys|{Enter}||", "Ctrl+V into a password box, then Enter: ask, then the Enter", Ser(steps))
Fresh()
Key(INS, "Shift")
FlushTypedText()
Out(Ser(steps) == "ask|Password||", "...Shift+Insert into one: ask", Ser(steps))
Fresh(false)
Key(KV, "Ctrl")
Out(Ser(steps) == "keys|^{v}||", "Ctrl+V into an ordinary box is still a key step", Ser(steps))
Fresh()
Ch("ab"), Key(TAB)
Out(Ser(steps) == "ask|Password|| // keys|{Tab}||", "Tab ends a password burst: ask, then the Tab", Ser(steps))
Fresh()
Ch("ab"), Key(KS, "Alt")
Out(Ser(steps) == "ask|Password|| // keys|!{s}||", "...an Alt shortcut ends it too (it is not part of the password)", Ser(steps))
Fresh()
Ch("ab")
lc := recPwBurst
Sleep(400)
FlushTypedText()
Out(recMeta.Length = 1 && recMeta[1].tick = lc && A_TickCount - lc >= 300, "the ask step is dated by the password's last key, not by when it was written"
    , (recMeta.Length ? recMeta[1].tick : "") " " lc)

; ---- one password box, one question: the decision by table ----
; A take of the remembered ask (step 1) and the steps after it; mem = the
; remembered box, f = the focus read now. Each row overrides a default.
R0 := {x: 100, y: 200, w: 300, h: 30}
Rect(dx, dy) => {x: 100 + dx, y: 200 + dy, w: 300, h: 30}
Obj(b, over) {
    o := {}
    for k, v in b.OwnProps()
        o.%k% := v
    if IsObject(over)
        for k, v in over.OwnProps()
            o.%k% := v
    return o
}
MEM := {win: 100, ctrl: 7, classic: 0, el: "", rect: R0, label: "", idx: 1, name: "Password"}
FOC := {win: 100, ctrl: 7, cls: "Chrome_RenderWidgetHostHWND", style: 0, uia: 0, named: 0, same: 0, el: "", rect: "", label: ""}
STEP := Map("click", ["click", "ahk_exe zebra.exe", "Show password", "5,5"], "dblclick", ["dblclick", "ahk_exe zebra.exe", "Password", "5,5"]
    , "rclick", ["rclick", "ahk_exe zebra.exe", "Password", "5,5"], "wait", ["wait", "2000", "", ""], "keys", ["keys", "{Tab}", "", ""]
    , "text", ["text", "Smith", "", ""], "focus", ["focus", "ahk_exe zebra.exe", "", ""], "ask", ["ask", "Client", "", ""]
    , "drag", ["drag", "ahk_exe zebra.exe", "", "5,5,60,5"])
KindRow(label, memOver, after, fOver, want, startCount := 0) {
    global MEM, FOC, STEP
    st := [["ask", "Password", "", ""]], mt := [{tick: 1, hwnd: 0}]
    for a in after {                       ; a = [type, the window it went to]
        st.Push(STEP[a[1]].Clone()), mt.Push({tick: 1, hwnd: a[2]})
    }
    if startCount                          ; the ask came before this take: the take's notes start after it
        mt.RemoveAt(1, startCount)
    m0 := (memOver is String) ? "" : Obj(MEM, memOver)     ; (not "mem": names are caseless, that is the global)
    got := RecPwStartKind(m0, Obj(FOC, fOver), st, mt, startCount)
    Out(got == want, "start kind: " label " -> " (want = "" ? "ordinary typing" : want), got)
}
CL := ["click", 100], WT := ["wait", 0]
KindRow("no box remembered, the box's name says password (its eye clicked before any typing)", "none", [], {named: 1}, "new")
KindRow("no box remembered, an ordinary box", "none", [], {}, "")
KindRow("no box remembered, a box Windows marks", "none", [], {uia: 1}, "new")
KindRow("typed, the eye, typed: UIA says the same element (now plain text, an ordinary name)", {}, [CL], {same: 1}, "same")
KindRow("...the page rebuilt the box: another element in the same place, named Password", {}, [CL], {named: 1, rect: R0}, "same")
KindRow("...rebuilt and still marked by Windows, in the same place", {}, [CL], {uia: 1, rect: R0}, "same")
KindRow("typed, a click inside the same box, typed", {}, [CL], {uia: 1, same: 1}, "same")
KindRow("a classic box whose mark went after a click: the same control handle", {classic: 1}, [CL], {cls: "Edit", style: 0x50010000}, "same")
KindRow("a classic box still marked, the same handle", {classic: 1}, [CL], {cls: "Edit", style: 0x50010020}, "same")
KindRow("two classic password boxes, a click between: another handle", {classic: 1}, [CL], {cls: "Edit", style: 0x50010020, ctrl: 8}, "new")
KindRow("...the other classic box unmarked: typed as text", {classic: 1}, [CL], {cls: "Edit", style: 0x50010000, ctrl: 8}, "")
KindRow("a classic box remembered, a UIA box now with the same window handle and its element", {classic: 1}, [CL], {same: 1, ctrl: 9}, "")
KindRow("two UIA password boxes, a click between: another element, apart", {}, [CL], {uia: 1, rect: Rect(0, 60)}, "new")
KindRow("an ordinary box in the same place after a click (a one-time code): typed as text", {}, [CL], {rect: R0}, "")
KindRow("the same box after a Tab (a key step between)", {}, [CL, ["keys", 100]], {uia: 1, same: 1}, "new")
KindRow("...its eye clicked, then a Tab: typed as text", {}, [CL, ["keys", 100]], {same: 1}, "")
KindRow("the same box after a typed step between", {}, [CL, ["text", 0]], {uia: 1, same: 1}, "new")
KindRow("the same box after another ask between", {}, [CL, ["ask", 0]], {uia: 1, same: 1}, "new")
KindRow("the same box after a window switch between (a focus step)", {}, [["focus", 100], CL], {uia: 1, same: 1}, "new")
KindRow("a pause the recorder noted between the click and the typing", {}, [CL, WT], {same: 1}, "same")
KindRow("...and pauses on both sides, a double-click and a right-click in the window", {}, [WT, CL, ["dblclick", 100], ["rclick", 100], WT], {same: 1}, "same")
KindRow("a wait that carries a window is not a pause the recorder noted", {}, [CL, ["wait", 100]], {uia: 1, same: 1}, "new")
KindRow("no step at all since the ask (typing came back after a pause)", {}, [], {same: 1}, "same")
KindRow("the ask no longer at its index", {idx: 2}, [CL], {uia: 1, same: 1}, "new")
KindRow("...another step's name at its index", {name: "Password 2"}, [CL], {uia: 1, same: 1}, "new")
KindRow("...its index past the end of the take", {idx: 5}, [CL], {uia: 1, same: 1}, "new")
KindRow("...its burst still being typed (no ask yet)", {idx: 0}, [], {uia: 1, same: 1}, "new")
KindRow("...the ask came before this take (recorded earlier, then a new recording)", {}, [CL], {uia: 1, same: 1}, "new", 1)
KindRow("another top-level window, a password box in the same place", {}, [CL], {win: 200, uia: 1, rect: R0}, "new")
KindRow("...UIA's same element but the focus in another window", {}, [CL], {win: 200, uia: 1, same: 1}, "new")
KindRow("a click in another window between", {}, [["click", 200]], {uia: 1, same: 1}, "new")
KindRow("the box moved a few pixels (rebuilt, named)", {}, [CL], {named: 1, rect: Rect(4, 3)}, "same")
KindRow("...moved by just over half its height (the overlap is under half)", {}, [CL], {uia: 1, rect: Rect(0, 16)}, "new")
KindRow("...moved by just under half its height (the overlap is just over half)", {}, [CL], {uia: 1, rect: Rect(0, 14)}, "same")
KindRow("...moved away", {}, [CL], {uia: 1, rect: Rect(0, 200)}, "new")
KindRow("...a small box inside a big remembered one counts by the smaller", {rect: {x: 0, y: 0, w: 1000, h: 400}}, [CL], {named: 1, rect: Rect(0, 0)}, "same")
KindRow("...the remembered box had no rectangle", {rect: ""}, [CL], {uia: 1, rect: R0}, "new")
KindRow("a rebuilt box keeps its label: the same place, named Password, as remembered", {label: "Password"}, [CL], {named: 1, rect: R0, label: "Password"}, "same")
KindRow("a masked PIN box on the next page, in the same place, after a click on Next", {label: "Password"}, [CL], {uia: 1, named: 1, rect: R0, label: "PIN"}, "new")
KindRow("a masked one-time code box (marked, named Security code) in the same place", {label: "Password"}, [CL], {uia: 1, rect: R0, label: "Security code"}, "new")
KindRow("...but UIA's same element still counts whatever its name says now", {label: "Password"}, [CL], {same: 1, label: "Password (shown)"}, "same")
KindRow("a drag in the window between (selecting the text)", {}, [["drag", 100]], {same: 1}, "same")
KindRow("...a drag in another window", {}, [["drag", 200]], {uia: 1, same: 1}, "new")
Count(h, n) => (StrLen(h) - StrLen(StrReplace(h, n))) // StrLen(n)
Out(RecRectsOverlapHalf(R0, Rect(0, 15)) = false && RecRectsOverlapHalf(R0, Rect(0, 14)) = true && RecRectsOverlapHalf(R0, "") = false
    && RecRectsOverlapHalf(R0, Rect(300, 0)) = false, "overlap: exactly half is not more than half; touching edges are no overlap")

; ---- the same cases typed and clicked through the lifted recorder ----
Fresh(false), fNamed := 1
ClickAt(100, "Show password"), Ch("Kq3"), ClickAt(100, "Sign in")
Out(Ser(steps) == "click|ahk_exe zebra.exe|Show password|5,5 // ask|Password|| // click|ahk_exe zebra.exe|Sign in|5,5"
    , "the eye clicked first, then typed: the box's name alone makes it a password (one ask, nothing typed kept)", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
pwFocus := false, fSame := 1
Ch("x9")
Out(recPwBurst > 0 && recPwSame && typedBuf == "", "typed, the eye, typed (the same element, now plain text): the burst goes on with the same password"
    , recPwBurst " " recPwSame " [" typedBuf "]")
FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5" && !recPwSame
    , "...one ask, the click kept, no second ask at its end", Ser(steps))
Out(Count(barHist, "Typing into a password box") = 2 && !InStr(barHist, "Typing: ") && !InStr(barHist, "Kq3") && !InStr(barHist, "x9")
    , "...the REC bar said today's sentence both times, and never a character", barHist)
Fresh(), fRect := R0
Ch("Kq3"), ClickAt(100, "Show password")
pwFocus := false, fNamed := 1, fSame := 0, fRect := Rect(2, 1)
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5", "...a page that rebuilt the box (another element, the same place, named Password): one ask", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Password")
fSame := 1
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Password|5,5", "typed, a click inside the same box, typed: one ask", Ser(steps))
Fresh(), fCls := "Edit", fStyle := 0x50010020, fCtrl := 7
Ch("Kq3"), ClickAt(100, "Show characters")
fStyle := 0x50010000
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show characters|5,5", "a classic box whose mark went after a click (the same handle): one ask", Ser(steps))
Fresh(), fCls := "Edit", fStyle := 0x50010020, fCtrl := 7
Ch("Kq3"), ClickAt(100, "Confirm password")
fCtrl := 8
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Confirm password|5,5 // ask|Password 2||"
    , "two different password boxes with a click between: two asks", Ser(steps))
Fresh(), fRect := R0
Ch("Kq3"), ClickAt(100, "Next")
pwFocus := false, fSame := 0, fRect := R0
Ch("482913"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Next|5,5 // text|482913||"
    , "an ordinary box in the same place after a click (not the same element, no mark, an ordinary name): typed as text, as today", Ser(steps))
Fresh()
Ch("Kq3"), Key(TAB), fSame := 1
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // keys|{Tab}|| // ask|Password 2||", "the same box after a Tab: two asks", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
optRawInput := 0, recLastAct -= 2500, fSame := 1, pwFocus := false
Ch("x9"), FlushTypedText()
optRawInput := 1
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5 // wait|2500||"
    , "a pause the recorder noted between the click and the typing: still one ask", Ser(steps))
Fresh(), fRect := R0
Ch("Kq3"), ClickAt(200, "Password")
fWin := 200, fRect := R0
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Password|5,5 // ask|Password 2||"
    , "another top-level window with a password box in the same place: a new ask", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
steps[1] := ["ask", "Client", "", ""]
fSame := 1
Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Client|| // click|ahk_exe zebra.exe|Show password|5,5 // ask|Password||", "the ask no longer at its index: a new ask", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
fSame := 1, pwFocus := false
Ch("x9")
Back(1600)
Ch("z")
FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5", "a pause inside the continued burst: the box is still its own, one ask", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
fSame := 1, pwFocus := false
Key(KV, "Ctrl"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5", "a paste into the same box after the eye: one ask, no key step", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
fSame := 1, pwFocus := false
Ch("x9")
recording := false, recStopping := true    ; Stop: recording off, its own last flush let through
FlushTypedText()
recStopping := false, recording := true
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5" && recPwBurst = 0 && !recPwSame
    , "Stop during a continued burst: no second ask, nothing lost", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Show password")
fSame := 1, pwFocus := false
Ch("x9"), ClickAt(100, "Show password")
Ch("w2"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Show password|5,5 // click|ahk_exe zebra.exe|Show password|5,5"
    , "typed, the eye, typed, the eye, typed: three bursts, one ask", Ser(steps))
Fresh(), fRect := R0, fLabel := "Password"
Ch("Kq3"), ClickAt(100, "Next")
fNamed := 1, fSame := 0, fRect := R0, fLabel := "PIN"
Ch("4821"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Next|5,5 // ask|Password 2||"
    , "a masked PIN box on the next page in the same place: its own ask, typed at replay", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Password")
fSame := 1, pwFocus := false
Key(END_), Key(BS), Ch("x9"), FlushTypedText()
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Password|5,5"
    , "a click back into the box, End and Backspace before more typing: one ask, no key step", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Password")
fSame := 0, fCtrl := 9, pwFocus := false, fRect := Rect(0, 200)
Key(END_)
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Password|5,5 // keys|{End}||"
    , "...End in an ordinary box elsewhere after the click is still a key step", Ser(steps))
Fresh()
Ch("Kq3"), ClickAt(100, "Confirm password")
fSame := 0, fCtrl := 9, fRect := Rect(0, 60)
Key(END_)
Out(Ser(steps) == "ask|Password|| // click|ahk_exe zebra.exe|Confirm password|5,5 // keys|{End}||" && recPwBurst = 0
    , "...End in ANOTHER password box after the click is a key step too (only the same box goes on)", Ser(steps))
Fresh(false)
r0 := focusReads
Key(END_)
Out(Ser(steps) == "keys|{End}||" && focusReads = r0, "...and with no password before it, End is a key step and reads no focus", Ser(steps) " / " focusReads)
Emit2("DONE|")
ExitApp(0)
; CHILDQ-END

Child T: the lifted TestRun runs a workflow whose inputs are Client and
Password (answered through the engine's dialog seam) and only Set steps,
so nothing is typed anywhere; MsgBox, SB, Hotkey and StopRecording are
recorders.
CHILDT-BEGIN
global fixDir := A_Args[2]
global g := Gui("+AlwaysOnTop", "VK Door TestRun " DllCall("GetCurrentProcessId"))
global steps := [], currentPhrase := "", wfRunName := "", wfSelection := "", msgs := [], lastSB := ""
wfTrayOff := true
wfLogFolder := fixDir "\logs-t"
MsgBox(text := "", title := "", opts := "") {
    global msgs
    msgs.Push(text)
    return "Yes"
}
SB(t) {
    global lastSB
    lastSB := t
}
Hotkey(key, action := "", opts := "") {
}
StopRecording(review := true) {
}
Answer(label, suggestion, context) => {text: label = "Client" ? "Smith" : "Kx81!zz"}
wfFileModeSeam := {Answer: Answer}
steps := [["set", "Greeting", "Hi {{Client}}", ""], ["set", "Login", "james:{{Password}}", ""]]
TestRun()
txt := msgs.Length ? msgs[msgs.Length] : ""
Out(InStr(txt, "Test run completed"), "Test ran the workflow", lastSB)
Out(InStr(txt, "{{Client}}:  Smith"), "Test's list shows an ordinary input", txt)
Out(InStr(txt, "{{Password}}:  (hidden)"), "...a secret input as (hidden)", txt)
Out(InStr(txt, "{{Login}}:  james:(hidden)"), "...and a value built from it with the password hidden", txt)
Out(!InStr(txt, "Kx81"), "...the password is nowhere in it")
lg := ""
try lg := FileRead(wfLogFolder "\workflow-runs.log", "UTF-8")
rc := ""
try rc := FileRead(wfLogFolder "\workflow-runs.ini")
Out(lg != "" && !InStr(lg, "Kx81") && !InStr(rc, "Kx81"), "...nor in the run's log or record", StrLen(lg))
g.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDT-END

Child O: the Options dialog (lifted OptionsDialog, LoadSettings,
SaveSettings) over a hidden owner window; the suite clicks its boxes.
STATE lines carry the five globals after each change. Then a fake take
with the dialog closed (lifted RecMarkPause, RecEnsureMax, RecStopHint,
RecPositionNote). Argument: the throwaway settings file.
CHILDO-BEGIN
global iniPath := A_Args[2]
global optCloseTabs := 0, optMaxWins := 0, optCoordsOnly := 0, optRawInput := 0, optJitter := 0, wfClickJitterPx := ""
global g := Gui("+AlwaysOnTop", "VK Door Studio " DllCall("GetCurrentProcessId"))
global recLastAct := 0, recMaxed := Map(), pushed := []
SettingsFile() => iniPath
RecPush(step, note, hwnd := 0, tick := 0) {
    global pushed
    pushed.Push(step)
}
FileAppend("[Studio]`r`nCloseBrowserTabs=0`r`nMaximizeWhileRecording=1`r`nCoordsOnly=1`r`nRawInput=0`r`n[Workflow]`r`nClickJitter=5`r`n"
    , iniPath, "UTF-16")
LoadSettings()
Out(optCloseTabs = 0 && optMaxWins = 1 && optCoordsOnly = 0 && optRawInput = 0 && optJitter = 1 && wfClickJitterPx = 5
    , "LoadSettings fills the globals (a stored position-only 1 loads as 0)"
    , optCloseTabs optMaxWins optCoordsOnly optRawInput optJitter " " wfClickJitterPx)
Out(IniRead(iniPath, "Studio", "CoordsOnly") = "0", "...and turns it off in the file once")
IniDelete(iniPath, "Studio", "CoordsOnly")
lastState := ""
State() {
    global lastState
    s := optCloseTabs "," optMaxWins "," optCoordsOnly "," optRawInput "," optJitter
    if (s != lastState) {
        lastState := s
        Emit2("STATE|" s)
    }
}
State()
SetTimer(State, 100)
Emit2("PID|" DllCall("GetCurrentProcessId"))
Emit2("G|" g.Hwnd)
; the captions measured with the dialog's own font, once it is up
Measure() {
    d := WinExist("Options ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId"))
    if !d
        return
    SetTimer(Measure, 0)
    bad := ""
    for h in WinGetControlsHwnd("ahk_id " d)
        if !CapFits(h, &need, &have)
            bad .= ControlGetText(h) " (" need ">" have ") "
    Out(bad = "", "Options: every caption fits its control", bad)
}
SetTimer(Measure, 50)
OptionsDialog()
Emit2("CLOSED|1")
OptionsDialog()
Emit2("CLOSED|2")
OptionsDialog()
Emit2("CLOSED|3")
SetTimer(State, 0)
State()
; ---- a fake take after the dialog closed: only the globals are read ----
optRawInput := 0, recLastAct := A_TickCount - 3000
RecMarkPause("mouse")
Out(pushed.Length = 1 && pushed[1][1] = "wait", "after Close: a pause is a Wait step with raw input off", pushed.Length)
optRawInput := 1, recLastAct := A_TickCount - 3000, pushed := []
RecMarkPause("mouse")
Out(pushed.Length = 0, "...and none with it on")
w := Gui("+MaximizeBox", "VK Door Max " DllCall("GetCurrentProcessId"))
w.Show("x40 y40 w200 h100 NoActivate")
optRawInput := 0, optMaxWins := 1, pushed := []
RecEnsureMax(w.Hwnd, "VK Door Max")
Out(pushed.Length = 1 && pushed[1][1] = "move", "...Maximize on: a maximize step", pushed.Length)
optMaxWins := 0, recMaxed := Map(), pushed := []
RecEnsureMax(w.Hwnd, "VK Door Max 2")
Out(pushed.Length = 0, "...Maximize off: none")
w.Destroy()
take := [["click", "ahk_exe zebra.exe", "", "40,12"]]
optCoordsOnly := 1, optRawInput := 0
Out(InStr(RecStopHint(take), "as chosen") && InStr(RecPositionNote(take), "as chosen"), "...position-only on: the hints say as chosen")
optCoordsOnly := 0
Out(InStr(RecStopHint(take), "nothing readable") && InStr(RecPositionNote(take), "nothing readable"), "...off: they say nothing readable")
optRawInput := 1
Out(InStr(RecStopHint([["keys", "{Tab}", "", ""]]), "Recorded raw"), "...raw on: the raw hint")
g.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDO-END

Child M: the main window and REC bar construction (lifted between
`g := Gui(...)` and `ThemeBar(recBar, ...)`, retitled, never shown),
then the real ShowHelp's MsgBox measured against the work area.
CHILDM-BEGIN
DetectHiddenWindows(true)          ; the windows are built, never shown
MainBuild()
D := Chr(0x2014)
ctls := []
for h in WinGetControlsHwnd("ahk_id " g.Hwnd)
    ctls.Push({h: h, cls: WinGetClass("ahk_id " h), text: ControlGetText(h), style: ControlGetStyle(h)})
nBox := 0, caps := "", bad := ""
for c in ctls {
    if (c.cls = "Button" && ((c.style & 0xF) = 2 || (c.style & 0xF) = 3))
        nBox += 1
    if (c.cls = "Button") {
        caps .= c.text "|"
        if !CapFits(c.h, &need, &have)
            bad .= c.text " (" need ">" have ") "
    }
}
Out(nBox = 0, "main window: no check boxes", nBox)
Out(caps == "Delete|" Chr(0xFF0B) "  Add|" Chr(0x270E) "  Edit|" Chr(0x2715) "  Remove|" Chr(0x2191) "  Up|" Chr(0x2193) "  Down|"
    . Chr(0x25CF) "  Record (F9)|" Chr(0x25B6) "  Test|" Chr(0xD83D) Chr(0xDDAB) "  Save|" Chr(0xD83D) Chr(0xDDAB) "  Save and Close|Options|Help|"
    , "main window: the buttons, Options between the Save row and Help", caps)
Out(bad = "", "main window: every button caption fits", bad)
ControlGetPos(&sx, &sy, &sw, , statusBar)
ControlGetPos(&ox, &oy, &ow, , btnOptions)
ControlGetPos(&hx, &hy, &hw, , btnHelp)
ControlGetPos(&lx, , &lw, , lv)
Out(ox > sx + sw && hx > ox + ow && oy = sy && hy = sy, "main window: status line, then Options, then Help, on one row", sx " " ox " " hx)
Out(Abs((hx + hw) - (lx + lw)) <= 2, "...ending where the step list ends (the row keeps its width)", (hx + hw) " vs " (lx + lw))
ControlGetPos(, &ay, , &ah, btnAdd)
ControlGetPos(, &ry, , , btnRec)
Out(ry - (ay + ah) <= Round(16 * A_ScreenDPI / 96), "main window: the Record row comes right under the toolbar (the boxes' space is gone)", ry - (ay + ah))
; the REC bar's notes
recNote.Text := "Recording " D " just do the task, then click Stop."
Out(CapFits(recNote.Hwnd, &need, &have), "REC bar: the first note fits", need " " have)
ControlGetPos(, , , &nh, recNote)
recNote.Text := "Typing into a password box " D " not recorded.`nThe workflow will ask for it."
Out(CapFits(recNote.Hwnd, &need, &have) && need > nh // 3, "REC bar: the password note fits, on its two lines", need " " have)
Out(ControlGetText(btnStop) == Chr(0x25A0) "  Stop Recording", "REC bar: its Stop button")
; Help, measured
helpInfo := ""
Grab() {
    global helpInfo
    mb := WinExist("ahk_class #32770 ahk_pid " DllCall("GetCurrentProcessId"))
    if !mb
        return
    SetTimer(Grab, 0)
    WinGetPos(, &y, , &h, "ahk_id " mb)
    MonitorGetWorkArea(MonitorGetPrimary(), , &top, , &bot)
    helpInfo := h "|" (bot - top)
    WinClose("ahk_id " mb)
}
g.Show("x0 y0 Hide")
SetTimer(Grab, 50)
ShowHelp()
p := StrSplit(helpInfo, "|")
Out(p.Length = 2 && p[1] + 0 <= p[2] + 0, "Help fits on the screen", helpInfo)
g.Destroy()
recBar.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDM-END

Child L: the real StepDialog (Add Step) over a hidden owner; a timer picks
every Action row in turn and measures each caption on show with its own
font, then cancels.
CHILDL-BEGIN
global g := Gui("+AlwaysOnTop", "VK Door Owner " DllCall("GetCurrentProcessId"))
global dialogOpen := false, steps := []
D := Chr(0x2014)
seen := Map()
Scan() {
    global seen
    d := WinExist("Add Step ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId"))
    if !d
        return
    SetTimer(Scan, 0)
    dt := 0
    for h in WinGetControlsHwnd("ahk_id " d)
        if (WinGetClass("ahk_id " h) = "ComboBox") {
            dt := h
            break
        }
    bad := "", other := "", dup := "", ahk := ""
    changed := Map()
    for t in ["Window " D " click Grab a Window, or type the start of its title:"
            , "Window to watch " D " click Grab a Window, or type the start of its title:"
            , "Window to check for " D " click Grab a Window, or type the start of its title:"
            , "Window to wait for " D " the start of its title (it gets focused when it appears):"
            , "Window to position " D " the start of its title:", "Window to close " D " the start of its title:"
            , "Keys to press " D " like {Enter} or {Tab}; ^s means Ctrl+S:"]
        changed[t] := true
    for i, lab in typeLabels {
        ControlChooseIndex(i, dt)
        Sleep(60)
        shown := Map()
        firstLabel := ""
        for h in WinGetControlsHwnd("ahk_id " d) {
            cls := WinGetClass("ahk_id " h)
            if (!ControlGetVisible(h) || !(cls = "Static" || cls = "Button"))
                continue
            t := ControlGetText(h)
            if (t = "")
                continue
            if (firstLabel = "" && cls = "Static" && t != "Action:")
                firstLabel := t
            if !CapFits(h, &need, &have) {
                if changed.Has(t)
                    bad .= "[" typeIds[i] "] " t " (" need ">" have ") "
                else if !InStr(other, t)
                    other .= "[" typeIds[i] "] " t " (" need ">" have ") "
            }
            if shown.Has(t)
                dup .= "[" typeIds[i] "] " t " "
            shown[t] := true
            if (InStr(t, "ahk_exe") || InStr(t, "AHK v2"))
                ahk .= "[" typeIds[i] "] " t " "
        }
        seen[typeIds[i] "|" typeConds[i]] := firstLabel
    }
    Out(bad = "", "Add Step: every changed label fits its control, in every row (measured with its own font)", bad)
    Out(other = "", "Add Step: every other label fits its control too", other)
    ; the module row's label when modules exist (this tree may have none):
    ; measured in the same control
    for i, id in typeIds
        if (id = "module")
            ControlChooseIndex(i, dt)
    Sleep(60)
    modLab := 0
    for h in WinGetControlsHwnd("ahk_id " d)
        if (WinGetClass("ahk_id " h) = "Static" && ControlGetVisible(h) && InStr(ControlGetText(h), "hotkey module", false)) {
            modLab := h
            break
        }
    fitsMod := false, needM := 0, haveM := 0
    if modLab {
        ControlSetText("Hotkey module to run " D " the workflow waits for it, and stops if it fails:", modLab)
        fitsMod := CapFits(modLab, &needM, &haveM)
    }
    Out(modLab && fitsMod, "Add Step: the module row's label with modules to pick fits too", needM ">" haveM)
    Out(dup = "", "Add Step: no caption twice in a row's layout", dup)
    Out(ahk = "", "Add Step: no AutoHotkey wording left in a label", ahk)
    for h in WinGetControlsHwnd("ahk_id " d)
        if (WinGetClass("ahk_id " h) = "Button" && ControlGetText(h) == "Cancel")
            PostMessage(0xF5, 0, 0, h)
}
SetTimer(Scan, 50)
StepDialog("", 0)
Want(key, text) => Out(seen.Get(key, "") == text, "Add Step label [" key "]: " text, seen.Get(key, ""))
Want("focus|", "Window " D " click Grab a Window, or type the start of its title:")
Want("waitfor|elementexists", "Window to watch " D " click Grab a Window, or type the start of its title:")
Want("if|winexists", "Window to check for " D " click Grab a Window, or type the start of its title:")
Want("waitwin|", "Window to wait for " D " the start of its title (it gets focused when it appears):")
Want("move|", "Window to position " D " the start of its title:")
Want("close|", "Window to close " D " the start of its title:")
Want("keys|", "Keys to press " D " like {Enter} or {Tab}; ^s means Ctrl+S:")
g.Destroy()
Emit2("DONE|")
ExitApp(0)
; CHILDL-END

The classic target: a normal box and two password boxes (another process,
so the recorder's checks never read their own windows). The argument is
the suite's PID, for a unique title.
TARGET-BEGIN
SetTimer(() => ExitApp(), -110000)
w := Gui("+AlwaysOnTop", "VK Door Target " A_Args[1])
w.SetFont("s10", "Segoe UI")
w.AddText(, "Client:")
w.AddEdit("w240")
w.AddText(, "Password:")
w.AddEdit("w240 Password")
w.AddText(, "Portal password:")
w.AddEdit("w240 Password")
w.Show("x420 y60 NoActivate")
; TARGET-END

The WPF target: a TextBox (focused), a PasswordBox, which only UIA can
tell is one, and a plain TextBox whose accessible name is "Password" (a box
whose "show password" eye was clicked). At the end it writes the PasswordBox's LENGTH (never its
text) to the -Out file. Closes itself after 100 s.
WPF-BEGIN
param([string]$Tag, [string]$Out)
Add-Type -AssemblyName PresentationFramework
$w = New-Object System.Windows.Window
$w.Title = "VK Door WPF $Tag"
$w.Width = 360; $w.Height = 220; $w.Left = 420; $w.Top = 320; $w.Topmost = $true
$sp = New-Object System.Windows.Controls.StackPanel
$tb = New-Object System.Windows.Controls.TextBox
$pb = New-Object System.Windows.Controls.PasswordBox
$nb = New-Object System.Windows.Controls.TextBox
[System.Windows.Automation.AutomationProperties]::SetName($nb, 'Password')
$tb.Margin = '10'; $pb.Margin = '10'; $nb.Margin = '10'
[void]$sp.Children.Add($tb); [void]$sp.Children.Add($pb); [void]$sp.Children.Add($nb)
$w.Content = $sp
$w.Add_ContentRendered({ [void]$tb.Focus() })
$w.Add_Closing({ try { Set-Content -LiteralPath $Out -Value $pb.Password.Length } catch {} })
$t = New-Object System.Windows.Threading.DispatcherTimer
$t.Interval = [TimeSpan]::FromSeconds(100)
$t.Add_Tick({ $w.Close() })
$t.Start()
[void]$w.ShowDialog()
; WPF-END
*/
