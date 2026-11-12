#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for SECRET inputs (lib\Workflow.ahk, lib\WorkflowLoop.ahk):
;  an input whose label says password, passcode, passphrase or PIN
;  (WfIsSecretInput) is typed into a masked box, typed into the target
;  where its step says, and written or shown nowhere else.
;
;   1. WfIsSecretInput by table; the helpers that strip and hide secrets
;      (a short secret only as a word of its own); a secret input's
;      suggestion is neither shown (WfDesc) nor offered (WfGatherInputs).
;   2. The masked boxes: WfAskInputDialog (Client plain, Password and
;      "Portal password" masked) and the loop's typed-rows dialog.
;   3. A single run (RunWorkflow) of Client + Password + a collect against
;      a throwaway window in another process (tests\secret-inputs-target.ahk):
;      the password arrives in its box; the sheet row gets Client and the
;      collected value, and no Password column.
;   4. A loop with typed rows, through the real chooser: the second row's
;      empty password is asked ONCE before the first pass.
;   5. A loop from the workflow's own sheet: no Password column -> asked
;      once, the rows filled with what was collected; a Password column
;      the user filled in by hand is used as is, an empty cell asked once.
;      With the sheet and its results file locked, the results stay in
;      the loop's journal -- without the password.
;   6. A failing step whose text holds the password: the log, the record
;      and the tray note say (hidden); a reason only the secret rule can
;      hide, in the record and in the real (not quiet) popup, whose text
;      is read and closed here; a log line during a run.
;   7. "Create my sheet" in the chooser: the new sheet has no Password
;      column (opening it is a stand-in, never the user's Excel).
;   8. A dry run (lib\DryRunShim.ahk, in a child): its log of what would
;      have been typed says (hidden) for the password.
;   9. Every file the runs left (sheets, journal, log, record, settings,
;      the target's state, the dry run's log) searched for every typed
;      password, as UTF-8 and as UTF-16: none of them holds one.
;
;  Fixtures live in %TEMP%; the run log and record are redirected there
;  (wfLogFolder), and so is the loop chooser's remembered pause
;  (wfLoopSettingsOverride): the tree's own logs\settings.ini is never
;  written. Names and passwords are made up.
;
;  ASCII only. Writes PASS/FAIL to secret-inputs-selftest.result.
; ============================================================
#Include "%A_ScriptDir%\..\lib\WorkflowLoop.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("secret-inputs-selftest")
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-secret-selftest-" myPid
try DirDelete(fx, true)
DirCreate(fx)
wfLogFolder := fx "\logs"
DirCreate(wfLogFolder)
wfTrayOff := true
wfRunQuiet := true                   ; a failure becomes a tray note, never a modal that hangs the suite
loopBase := "VkSecretSuite" myPid    ; the [Loop] key the chooser writes
realSettings := WfLoopSettingsFile()
wfLoopSettingsOverride := fx "\settings.ini"
tPid := 0, dPid := 0
OnExit(Cleanup)
Cleanup(*) {                         ; returns 0: never veto the exit
    global tPid, dPid, fx
    static done := false
    if done                          ; called before the footer, and again on exit
        return 0
    done := true
    TargetStop()
    Sleep(400)
    for p in [tPid, dPid]
        if (p && ProcessExist(p))
            ProcessClose(p)
    EnvSet("VOICEKIT_TEST_LOG")
    try FileDelete(A_ScriptDir "\secret-inputs-selftest.state")
    try FileDelete(A_ScriptDir "\secret-inputs-selftest.stop")
    try DirDelete(fx, true)
    return 0
}
MapOf(pairs*) {
    m := Map()
    m.CaseSense := false
    i := 1
    while (i < pairs.Length) {
        m[pairs[i]] := pairs[i + 1]
        i += 2
    }
    return m
}
Joined(arr) {
    s := ""
    for x in arr
        s .= (A_Index > 1 ? "," : "") x
    return s
}
PwSum(t) {                            ; the target's checksum (secret-inputs-target.ahk)
    s := 0
    loop parse t
        s := Mod(s + Ord(A_LoopField) * (A_Index + 7), 1000003)
    return s
}
Note(client, pw) => client ":" StrLen(pw) ":" PwSum(pw)
ReadSheet(path) => WfCsvParse(FileRead(path, "UTF-8"))
SheetLine(recs, r) => r <= recs.Length ? Joined(recs[r]) : "<none>"
; Own-process dialogs only (never UIA): find, read and click by hwnd.
OwnWin(title) => WinExist(title " ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId"))
EditsOf(hwnd) {
    out := []
    try for h in WinGetControlsHwnd("ahk_id " hwnd)
        if (WinGetClass("ahk_id " h) = "Edit")
            out.Push(h)
    return out
}
ButtonOf(hwnd, start) {
    try for h in WinGetControlsHwnd("ahk_id " hwnd)
        if (WinGetClass("ahk_id " h) = "Button" && InStr(ControlGetText(h), start))
            return h
    return 0
}
Masked(h) => (ControlGetStyle(h) & 0x20) ? 1 : 0
Press(h) => h ? PostMessage(0xF5, 0, 0, h) : 0          ; BM_CLICK

PW1 := "Kx81!zz", PW2 := "Mq55#ab", PWASK := "Asked7&q", PWCELL := "Cellpw1", PWFAIL := "Fq20$wx", PWDRY := "Dr44%yk"

; ---------- 1. the rule and its helpers --------------------------------
for row in [["Password", true], ["password", true], ["Password 2", true], ["Portal PASSWORD", true]
        , ["Passcode", true], ["State passcode", true], ["Passphrase", true], ["PIN", true], ["Self-Select PIN", true]
        , ["ERO pin 2", true], ["Client", false], ["Pass", false], ["Passport number", false], ["Pinned note", false]
        , ["Shipping", false], ["Spin", false], ["", false]]
    Check("WfIsSecretInput(" row[1] ") = " row[2], WfIsSecretInput(row[1]) = row[2])
Check("WfLabelsWithoutSecrets keeps the order of the rest"
    , Joined(WfLabelsWithoutSecrets(["Client", "Password", "Amount", "Portal password"])) == "Client,Amount")
m := WfInputsWithoutSecrets(MapOf("Client", "Smith", "Password", PW1, "Amount", "7"))
Check("WfInputsWithoutSecrets drops the secret input", m.Count = 2 && m.Has("client") && !m.Has("Password"))
Check("...and gives an empty Map for no inputs", WfInputsWithoutSecrets("").Count = 0)
sv := WfSecretValues(MapOf("Password", "ab", "Portal password", "xabx", "Client", "Smith", "Password 2", ""))
Check("WfSecretValues: the non-empty secrets, longest first", Joined(sv) == "xabx,ab", Joined(sv))
Check("WfHideSecrets with a list hides each, the longer one whole", WfHideSecrets("1 xabx 2 ab", sv) == "1 (hidden) 2 (hidden)")
Check("WfHideSecrets outside a run changes nothing", WfHideSecrets("x " PW1) == "x " PW1)
Check("...a secret under 4 characters is hidden only as a word of its own"
    , WfHideSecrets("step 2/2  Focus  Zebra Holdings - Excel  pin e.", ["e"]) == "step 2/2  Focus  Zebra Holdings - Excel  pin (hidden)."
    , WfHideSecrets("step 2/2  Focus  Zebra Holdings - Excel  pin e.", ["e"]))
Check("...and one with regex characters in it is matched as written", WfHideSecrets("a 1.\E b 1x\E", ["1.\E"]) == "a (hidden) b 1x\E"
    , WfHideSecrets("a 1.\E b 1x\E", ["1.\E"]))
Check("WfDesc: a secret input's stored suggestion is never shown", !InStr(WfDesc(["ask", "Portal password", PW1, ""]), PW1)
    && InStr(WfDesc(["ask", "Client", "Smith", ""]), "(suggested: Smith)"), WfDesc(["ask", "Portal password", PW1, ""]))
offered := []
OfferSeam(label, suggestion, context) {
    global offered
    offered.Push(label "=" suggestion)
    return {text: "x"}
}
wfFileModeSeam := {Answer: OfferSeam}
WfGatherInputs([["ask", "Client", "Smith", ""], ["ask", "Portal password", PW1, ""]])
wfFileModeSeam := ""
Check("WfGatherInputs: a secret input's stored suggestion is not offered", Joined(offered) == "Client=Smith,Portal password="
    , StrReplace(Joined(offered), PW1, "<the password>"))

; ---------- 2. masked boxes --------------------------------------------
seen := ""
AnswerAsk() {
    global seen
    d := WinExist("VoiceKit ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId"))
    if !d
        return
    SetTimer(AnswerAsk, 0)
    e := EditsOf(d)
    seen := e.Length ? Masked(e[1]) : -1
    Press(ButtonOf(d, "Cancel"))
}
for row in [["Client", 0], ["Password", 1], ["Portal password", 1]] {
    seen := ""
    SetTimer(AnswerAsk, 50)
    WfAskInputDialog(row[1], "", "Zebra Holdings")
    Check("the ask dialog for " row[1] ": " (row[2] ? "a masked box" : "a plain box"), seen = row[2], seen)
}
typed := ""
TypeRowsPeek() {
    global typed
    d := OwnWin("Loop inputs")
    if !d
        return
    SetTimer(TypeRowsPeek, 0)
    e := EditsOf(d)
    typed := e.Length = 2 ? Masked(e[1]) "," Masked(e[2]) : "edits " e.Length
    Press(ButtonOf(d, "Cancel"))
}
SetTimer(TypeRowsPeek, 50)
WfLoopTypeRows(["Client", "Password"])
Check("the typed-rows dialog: Client plain, Password masked", typed == "0,1", typed)

; ---------- 3. a single run --------------------------------------------
hT := TargetLaunch("secret-inputs-target.ahk", "VK Secret Target", &tPid)
win := "VK Secret Target ahk_pid " tPid
stepsFile := fx "\" loopBase ".steps.txt"
FileAppend("focus|" win "||`n"
    . "ask|Client||`n"
    . "keys|{Tab}||`n"
    . "ask|Password||`n"
    . "focus|" win "||`n"             ; the collect reads the ACTIVE window: make sure it is the target
    . "collect|Ref|Reference|`n"
    . "click|" win "|Check|`n", stepsFile, "UTF-8")
sheet := WfSheetPath(stepsFile)
Check("the workflow's inputs are Client and Password", Joined(WfAskLabels(WorkflowLoad(stepsFile))) == "Client,Password")
asked := []
AnswerReal() {
    global asked
    d := WinExist("VoiceKit ahk_class AutoHotkeyGUI ahk_pid " DllCall("GetCurrentProcessId"))
    if !d
        return
    e := EditsOf(d)
    if !e.Length
        return
    lab := ""
    try lab := WinGetTitle("ahk_id " d)
    if InStr(lab, "Client") {
        asked.Push("Client:" Masked(e[1]))
        ControlSetText("Smith", e[1])
    } else {
        asked.Push("Password:" Masked(e[1]))
        ControlSetText(PW1, e[1])
    }
    Press(ButtonOf(d, "OK"))
    Sleep(300)
    if (asked.Length >= 2)
        SetTimer(AnswerReal, 0)
}
SetTimer(AnswerReal, 50)
ok := hT ? RunWorkflow(stepsFile) : false
SetTimer(AnswerReal, 0)
Check("single run: it finished", ok, WfRunOutcome() " " IniRead(WfRecordFile(), loopBase, "reason", ""))
Check("single run: asked for Client in a plain box, Password in a masked one", Joined(asked) == "Client:0,Password:1", Joined(asked))
Check("single run: the target got the client and the password", TargetState("notes", Note("Smith", PW1), 4000) == Note("Smith", PW1)
    , TargetState("notes"))
recs := FileExist(sheet) ? ReadSheet(sheet) : []
Check("single run: the sheet has Client and the collected Ref, no Password column", SheetLine(recs, 1) == "Client,Ref", SheetLine(recs, 1))
Check("single run: its row holds the client and R-1", SheetLine(recs, 2) == "Smith,R-1" && recs.Length = 2, SheetLine(recs, 2))

; ---------- 4. a loop with typed rows, through the chooser -------------
seamAsks := []
SeamAnswer(label, suggestion, context) {
    global seamAsks, PWASK
    seamAsks.Push(label "|" context)
    return {text: PWASK}
}
wfFileModeSeam := {Answer: SeamAnswer}
chooser := 0, typedRows := ""
DriveChooser() {
    global chooser, typedRows, PW2
    if !chooser {
        d := OwnWin("Loop secret loop")
        if !d
            return
        chooser := d
        e := EditsOf(d)
        if e.Length
            ControlSetText("0", e[1])                  ; no pause between runs
        Press(ButtonOf(d, "Type the rows in here"))
        return
    }
    t := OwnWin("Loop inputs")
    if !t
        return
    SetTimer(DriveChooser, 0)
    e := EditsOf(t)
    typedRows := Masked(e[1]) "," Masked(e[2])
    ControlSetText("James", e[1]), ControlSetText(PW2, e[2])
    Press(ButtonOf(t, "Add Row"))
    Sleep(300)
    ControlSetText("Zebra Holdings", e[1])             ; this row's password left empty
    Press(ButtonOf(t, "Start Loop"))
}
SetTimer(DriveChooser, 50)
FileDelete(sheet)
r := RunWorkflowLoop(stepsFile, "secret loop")
SetTimer(DriveChooser, 0)
Check("typed rows: the loop ran both rows", r = "ok", r " " IniRead(WfRecordFile(), loopBase, "reason", ""))
Check("typed rows: the password box was masked there too", typedRows == "0,1", typedRows)
Check("typed rows: the empty password was asked ONCE, before the first pass, saying what for"
    , seamAsks.Length = 1 && seamAsks[1] == "Password|Used for every row of secret loop. Not saved anywhere.", Joined(seamAsks))
want := Note("Smith", PW1) "," Note("James", PW2) "," Note("Zebra Holdings", PWASK)
Check("typed rows: each row's password arrived (the asked one in the second)", TargetState("notes", want, 4000) == want, TargetState("notes"))
recs := FileExist(sheet) ? ReadSheet(sheet) : []
Check("typed rows: the results went to a new sheet with no Password column"
    , SheetLine(recs, 1) == "Client,Ref" && SheetLine(recs, 2) == "James,R-2" && SheetLine(recs, 3) == "Zebra Holdings,R-3"
    , SheetLine(recs, 1) " / " SheetLine(recs, 2) " / " SheetLine(recs, 3))

; ---------- 5. loops from the workflow's own sheet ---------------------
WfSheetWrite(sheet, [["Client", "Ref"], ["James", ""], ["Smith", ""]])
seamAsks := []
wfFileModeSeam := {Answer: SeamAnswer, pauseMs: 0}
r := RunWorkflowLoop(stepsFile, "secret loop", , sheet)
Check("sheet without a Password column: the loop ran", r = "ok", r " " IniRead(WfRecordFile(), loopBase, "reason", ""))
Check("...the password was asked once", seamAsks.Length = 1 && InStr(seamAsks[1], "Password|") = 1, Joined(seamAsks))
want .= "," Note("James", PWASK) "," Note("Smith", PWASK)
Check("...and typed for every row", TargetState("notes", want, 4000) == want, TargetState("notes"))
recs := ReadSheet(sheet)
Check("...the rows got what was collected, and still no Password column"
    , SheetLine(recs, 1) == "Client,Ref" && SheetLine(recs, 2) == "James,R-4" && SheetLine(recs, 3) == "Smith,R-5" && recs.Length = 3
    , SheetLine(recs, 1) " / " SheetLine(recs, 2) " / " SheetLine(recs, 3))
WfSheetWrite(sheet, [["Client", "Password", "Ref"], ["James", PWCELL, ""], ["Smith", "", ""]])
seamAsks := []
r := RunWorkflowLoop(stepsFile, "secret loop", , sheet)
Check("sheet with a Password column: the loop ran", r = "ok", r)
Check("...only the empty cell was asked for, once", seamAsks.Length = 1, Joined(seamAsks))
want .= "," Note("James", PWCELL) "," Note("Smith", PWASK)
Check("...the filled cell used as it is, the asked one for the empty row", TargetState("notes", want, 4000) == want, TargetState("notes"))
recs := ReadSheet(sheet)
Check("...the column left alone: the user's own cell kept, the empty one still empty"
    , SheetLine(recs, 2) == "James," PWCELL ",R-6" && SheetLine(recs, 3) == "Smith,,R-7", SheetLine(recs, 2) " / " SheetLine(recs, 3))
; the sheet and its results file both locked: the results stay in the
; loop's journal (logs\loop-journal) -- which section 7 searches too
WfSheetWrite(sheet, [["Client", "Ref"], ["James", ""]])
altFile := RegExReplace(sheet, "i)\.inputs\.csv$") ".results.csv"
FileAppend("", altFile, "UTF-8")
lock1 := "", lock2 := ""
LockThenAnswer(label, suggestion, context) {     ; asked after the rows were read: lock now
    global lock1, lock2, sheet, altFile, PWASK
    lock1 := FileOpen(sheet, "rw -rwd"), lock2 := FileOpen(altFile, "rw -rwd")
    return {text: PWASK}
}
wfFileModeSeam := {Answer: LockThenAnswer, pauseMs: 0}
r := RunWorkflowLoop(stepsFile, "secret loop", , sheet)
try lock1.Close()
try lock2.Close()
jn := 0
loop files WfLoopJournalDir() "\*.jnl"
    jn += 1
Check("sheet locked: the loop ran and kept its results in the journal", r = "ok" && jn >= 1, r " journals=" jn)
want .= "," Note("James", PWASK)
seamAsks := []
CancelAsk(label, suggestion, context) => ""
wfFileModeSeam := {Answer: CancelAsk, pauseMs: 0}
WfSheetWrite(sheet, [["Client", "Ref"], ["James", ""]])
r := RunWorkflowLoop(stepsFile, "secret loop", , sheet)
Check("cancelling the password question cancels the loop before any pass", r = "cancelled"
    && TargetState("notes", want, 4000) == want, r " " TargetState("notes"))
wfFileModeSeam := ""

; ---------- 6. a failing step that holds the password ------------------
failSteps := [["set", "Login", "james-{{Password}}", ""], ["waitwin", "Zebra {{Login}}", "1", ""]]
wfRunName := loopBase "Fail"
ok := RunWorkflowSteps(failSteps, MapOf("Password", PWFAIL))
Check("a failing step: it failed", !ok && WfRunOutcome() = "failed")
Check("...the tray note says (hidden), not the password", InStr(wfTrayLast, "(hidden)") && !InStr(wfTrayLast, PWFAIL), wfTrayLast)
recReason := IniRead(WfRecordFile(), loopBase "Fail", "reason", "")
Check("...the record names the value as written", InStr(recReason, "{{Login}}") && !InStr(recReason, PWFAIL), recReason)
Check("...and the secrets are let go when the run ends", wfRunSecrets.Length = 0 && WfHideSecrets(PWFAIL) == PWFAIL)
wfRunSecrets := [PWFAIL]             ; as during a run: any tray note hides it too
WfTray("Couldn't sign in as " PWFAIL, "VoiceKit")
wfRunSecrets := []
Check("...a tray note during a run hides it on its own", wfTrayLast == "Couldn't sign in as (hidden)", wfTrayLast)
wfRunSecrets := [PWFAIL]
WfLog("Signing in with " PWFAIL)
wfRunSecrets := []
lg := ""
try lg := FileRead(WfLogFile(), "UTF-8")
Check("...so does a log line during a run", InStr(lg, "Signing in with (hidden)") && !InStr(lg, PWFAIL), StrLen(lg))
; a reason that holds the password in a way WfUnsubst can't put back (a
; step that records its reason as built), shown in the real popup
wfRunName := loopBase "Fail2"
WfRunBegin(1)
wfRunSecrets := [PWFAIL]
popup := ""
ReadPopup() {
    global popup
    mb := WinExist("VoiceKit workflow ahk_class #32770 ahk_pid " DllCall("GetCurrentProcessId"))
    if !mb
        return
    SetTimer(ReadPopup, 0)
    try popup := WinGetText("ahk_id " mb)
    WinClose("ahk_id " mb)
}
wfRunQuiet := false
SetTimer(ReadPopup, 50)
WfRunFail(1, 1, ["waitwin", "Zebra {{Login}}", "1", ""], ["waitwin", "Zebra james-" PWFAIL, "1", ""]
    , "Signed in as james-" PWFAIL " but the page didn't change.", "The window title was: Zebra james-" PWFAIL, true)
SetTimer(ReadPopup, 0)
wfRunQuiet := true
wfRunSecrets := []
recReason := IniRead(WfRecordFile(), loopBase "Fail2", "reason", "")
Check("...a reason recorded as built: the record says (hidden)", InStr(recReason, "james-(hidden)") && !InStr(recReason, PWFAIL), recReason)
Check("...and the popup (step, values filled in, reason, detail) never shows it"
    , InStr(popup, "Workflow stopped at step 1 of 1.") && InStr(popup, "(hidden)") && !InStr(popup, PWFAIL)
    , StrReplace(popup, PWFAIL, "<the password>"))

; ---------- 7. "Create my sheet": no Password column ------------------
opened := "", sheetHead := ""
OpenSeam(path) {
    global opened
    opened := path
}
DriveCreate() {
    global sheetHead, sheet
    d := OwnWin("Loop secret loop")
    if !d
        return
    SetTimer(DriveCreate, 0)
    Press(ButtonOf(d, "Create my sheet"))
    Sleep(600)
    try sheetHead := SheetLine(ReadSheet(sheet), 1)
    Press(ButtonOf(d, "Cancel"))
}
try FileDelete(sheet)
wfFileModeSeam := {OpenFile: OpenSeam}
SetTimer(DriveCreate, 50)
r := RunWorkflowLoop(stepsFile, "secret loop")
SetTimer(DriveCreate, 0)
wfFileModeSeam := ""
Check("Create my sheet: the new sheet's header has no Password column", sheetHead == "Client", sheetHead)
Check("...the sheet was handed to the opener (a stand-in here), and the loop cancelled", opened = sheet && r = "cancelled", opened " " r)

; ---------- 8. a dry run's log -------------------------------------------
dryLog := fx "\dry-log.txt", dryOut := fx "\dry-out.txt"
FileAppend('#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n#Include "' A_ScriptDir '\..\lib\Workflow.ahk"`n'
    . 'wfLogFolder := "' fx '\logs-dry"`nwfTrayOff := true`nwfRunQuiet := true`n'
    . 'vals := Map()`nvals.CaseSense := false`nvals["Client"] := "Smith"`nvals["Password"] := "' PWDRY '"`n'
    . 'ok := RunWorkflowSteps([["ask", "Client", "", ""], ["ask", "Password", "", ""], ["text", "user {{Client}} pw {{Password}}", "", ""]], vals)`n'
    . 'FileAppend("DONE|" ok, "' dryOut '", "UTF-8")`nExitApp(0)`n', fx "\dry-child.ahk", "UTF-8")
EnvSet("VOICEKIT_TEST_LOG", dryLog)
Run('"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 /include "' A_ScriptDir '\..\lib\DryRunShim.ahk" "' fx '\dry-child.ahk" 2> "' fx '\dry-err.txt""'
    , fx, "Hide", &dPid)
if ProcessWaitClose(dPid, 30)
    RunWait('taskkill /T /F /PID ' dPid, , "Hide")
EnvSet("VOICEKIT_TEST_LOG")
dl := "", dOut := "", dErr := ""
try dl := FileRead(dryLog, "UTF-8")
try dOut := FileRead(dryOut, "UTF-8")
try dErr := FileRead(fx "\dry-err.txt", "UTF-8")
Check("a dry run with a password input ran", dOut == "DONE|1", dOut " " dErr)
Check("...its log of what would be typed has the client and (hidden), never the password"
    , InStr(dl, "Smith") && InStr(dl, "user Smith pw (hidden)") && !InStr(dl, PWDRY), StrReplace(dl, PWDRY, "<the password>"))

; ---------- 9. no typed password in any file ---------------------------
TargetStop()
Sleep(600)
if ProcessExist(tPid)
    ProcessClose(tPid)
files := []
loop files fx "\*.*", "R"
    if (A_LoopFileExt != "ahk")      ; the dry run's child script quotes its made-up password
        files.Push(A_LoopFileFullPath)
loop files A_ScriptDir "\secret-inputs-selftest.state"
    files.Push(A_LoopFileFullPath)
leak := ""
for f in files {
    t8 := "", t16 := ""
    try t8 := FileRead(f, "UTF-8")
    try t16 := FileRead(f, "UTF-16")
    SplitPath(f, &nm)
    for pw in [PW1, PW2, PWASK, PWFAIL, PWDRY]
        if (InStr(t8, pw, true) || InStr(t16, pw, true))
            leak .= nm ":" pw " "
}
Check("no file holds a typed or asked password (" files.Length " files: sheet, journal, log, record, state)", leak = "" && files.Length >= 4, leak)
lg := ""
try lg := FileRead(WfLogFile(), "UTF-8")
Check("...the log is there and saw the runs", InStr(lg, loopBase), StrLen(lg))
rs := ""
try rs := FileRead(realSettings)
Check("the tree's own settings file was not written", !InStr(rs, loopBase) && WfLoopSettingsFile() = fx "\settings.ini")
; tidy up BEFORE the footer: a runner may end this process as soon as it
; reads the verdict, before an OnExit handler gets to run
Cleanup()
TestEnd()
