#Requires AutoHotkey v2.0
#SingleInstance Off
; Self-test for "open <name>" with several files selected handing over to
; the loop (lib\Workflow.ahk RunWorkflow's selection refusal,
; WfSelectionHandOver, WfScriptRunning):
;
;   - a plain run of a one-file workflow ({{selected_file}}, not
;     {{selected_files}}) with several files in the snapshot starts
;     "<AutoHotkey>" "<lib>\LoopRunner.ahk" "<Base>" "" "handover" -- no
;     batch file, the fixed word, nothing else on the command line --
;     records itself as cancelled with the fixed reason BEFORE the launch,
;     shows no popup, runs no step and returns false;
;   - each condition switched off on its own keeps today's refusal (its
;     record, its popup or tray note) and starts nothing: a quiet run, a
;     test run and a dry run (the shims), command-line files, a workflow
;     that also uses {{selected_files}}, one file, no file, no loop runner
;     beside the engine, a steps file anywhere but <lib>\..\workflows, and
;     RunWorkflowSteps called directly (the Studio's Test);
;   - the steps file spelled another way (forward slashes, another case)
;     still hands over, with the base as the file is stored;
;   - a real launch (no seam) of a stand-in runner gets exactly three
;     arguments, the base, an empty batch file and "handover", even for a
;     base with &, %, ^, quotes and brackets;
;   - lib\LoopRunner.ahk itself (a copy, with stand-ins for the two files
;     it includes, so no loop ever runs) hands RunWorkflowLoop exactly what
;     it got: the Start Menu shape ("<Base>") and a headless batch ("<Base>"
;     "<batch.csv>") as before, with no hand-over; the hand-over shape with
;     it; a third argument that is not the word is no hand-over; and the
;     exit code follows the outcome;
;   - a folder named LoopRunner.ahk is not a runner;
;   - a launch that throws falls back to the refusal;
;   - a loop already running (a stand-in script at the runner's path) is
;     never replaced: one popup with fixed words, the run recorded as an
;     error with the fixed reason BEFORE the popup shows, nothing started;
;     the popup names the spoken phrase ("open Hand Zz") when _Common.ahk is
;     there, as in a real stub; a script of the same name elsewhere doesn't
;     count; once it ends, the hand-over is back.
;
; Every run happens in a CHILD process whose engine is a copy of lib\ in a
; %TEMP% tree (so its workflows folder is a fixture, and its LoopRunner.ahk
; a stand-in that is never started by the engine: the launch goes through
; the wfLoopHandOverSeam seam -- except in the one real-launch case, where a
; second stand-in that only writes down its arguments and exits takes its
; place for the run). The child replaces MsgBox with a counter, so
; a popup can't block; the shim runs use the shims' own MsgBox. The
; selection snapshot is set by the child (wfSelection := [...] with %TEMP%
; fixture files) -- never read from File Explorer.
; Writes PASS/FAIL to engine-handover-selftest.result.
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("engine-handover-selftest")
suiteT0 := A_TickCount
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-handover-selftest-" myPid
try DirDelete(fx, true)
DirCreate(fx)
standPids := []
OnExit(Cleanup)
Cleanup(*) {            ; returns 0: a non-zero OnExit return would veto the exit
    global standPids, fx
    for p in standPids
        try ProcessClose(p)
    try DirDelete(fx, true)
    return 0
}

; ---------- the fixture tree ------------------------------------------------
vk := fx "\vk"
DirCreate(vk "\lib")
DirCreate(vk "\workflows")
DirCreate(vk "\macros")
DirCreate(fx "\files")
DirCreate(fx "\other\lib")
Loop Files A_ScriptDir "\..\lib\*.ahk"
    if (A_LoopFileName != "LoopRunner.ahk")
        FileCopy(A_LoopFileFullPath, vk "\lib\" A_LoopFileName)
; The stand-in runner: sits until it is closed (or a minute has passed).
STAND := "#Requires AutoHotkey v2.0`n#SingleInstance Force`n#NoTrayIcon`nPersistent`n"
    . "SetTimer(() => ExitApp(), -60000)`n"
runner := vk "\lib\LoopRunner.ahk"
FileAppend(STAND, runner, "UTF-8")
FileAppend(STAND, fx "\other\lib\LoopRunner.ahk", "UTF-8")
FileAppend(STAND, vk "\lib\LoopRunner.ahkx", "UTF-8")
f1 := fx "\files\Smith W2 2025.pdf"
f2 := fx "\files\James 1099.pdf"
FileAppend("x", f1)
FileAppend("x", f2)
; One-file workflow; one that also uses the plural; the same file elsewhere.
ONE := "set|Copy|{{selected_file}}|`nset|Again|done|`n"
FileAppend(ONE, vk "\workflows\HandZz.steps.txt", "UTF-8")
FileAppend("set|A|{{selected_file}}|`nset|B|{{selected_files}}|`n", vk "\workflows\HandPlZz.steps.txt", "UTF-8")
FileAppend(ONE, fx "\other\HandZz.steps.txt", "UTF-8")
ODD := "Smith & James 100% ^x 'q' (a)"
FileAppend(ONE, vk "\workflows\" ODD ".steps.txt", "UTF-8")
stepsOne := vk "\workflows\HandZz.steps.txt"
WANT_CMD := '"' A_AhkPath '" "' runner '" "HandZz" "" "handover"'
R_HAND := "Several files are selected - handed over to the loop, which asks first and then runs it once for each file."
R_BUSY := "Several files are selected, and a loop is already running."
BOX_BUSY := "A loop is already running. Stop it first (the Stop Looping button, or Ctrl+Alt+Shift+X), then say: open HandZz"
BOX_BUSY_SPACED := "A loop is already running. Stop it first (the Stop Looping button, or Ctrl+Alt+Shift+X), then say: open Hand Zz"
; (the record folds the sentence's double space before "open loop"; the popup keeps it)
R_LOOP := "2 files are selected, and `"open HandZz`" works on one file at a time. To run it once for each selected file, say:"
R_ONE := "Select exactly one file in File Explorer first"

; ---------- the child -------------------------------------------------------
; opts: steps (the file RunWorkflow is given), sel (the snapshot, "" = none
; set), quiet, seam ("" none / "ok" / "throw"), shim (path to /include),
; args (command-line files), direct (call RunWorkflowSteps instead), dhw
; (DetectHiddenWindows before the run), common (include _Common.ahk first,
; as a real stub does).
n := 0
RunChild(opts) {
    global fx, n
    n += 1
    tag := "c" n
    file := fx "\" tag ".ahk", outF := fx "\" tag ".out", errF := fx "\" tag ".err"
    sel := opts.HasProp("sel") ? opts.sel : ""
    src := "#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
        . (opts.HasProp("common") && opts.common ? '#Include "' fx '\vk\lib\_Common.ahk"' "`n" : "")
        . '#Include "' fx '\vk\lib\Workflow.ahk"' "`n"
        . "global boxes := 0, boxText := `"`", boxRec := `"`", launches := [], recAtLaunch := `"`"`n"
    ; The record as it stands when the popup comes up: a real popup blocks,
    ; so the record must already be written by then.
    if !opts.HasProp("shim")
        src .= "MsgBox(text := `"`", title := `"`", options := `"`") {`n"
            . "    global boxes, boxText, boxRec`n"
            . "    boxes += 1, boxText .= text`n"
            . "    if (boxes = 1)`n"
            . "        try boxRec := WfRunOutcome() `"/`" wfRun[`"reason`"]`n"
            . "        catch`n"
            . "            boxRec := `"no record yet`"`n"
            . "    return `"OK`"`n}`n"
    src .= 'wfLogFolder := "' fx '\logs-' tag '"' "`n"
        . "wfTrayOff := true`n"
        . "DetectHiddenWindows(" (opts.HasProp("dhw") ? opts.dhw : 0) ")`n"
    if (sel != "")
        src .= "wfSelection := [" sel "]`n"
    if (opts.HasProp("quiet") && opts.quiet)
        src .= "wfRunQuiet := true`n"
    if (opts.HasProp("seam") && opts.seam != "")
        src .= "Seam(cmd) {`n"
            . "    global launches, recAtLaunch`n"
            . "    launches.Push(cmd)`n"
            . "    recAtLaunch := WfRunOutcome() `"/`" wfRun[`"reason`"]`n"
            . (opts.seam = "throw" ? "    throw Error(`"no launch`")`n" : "")
            . "}`n"
            . "wfLoopHandOverSeam := Seam`n"
    if (opts.HasProp("direct") && opts.direct)
        src .= 'ok := RunWorkflowSteps(WorkflowLoad("' opts.steps '"))' "`n"
    else
        src .= 'ok := RunWorkflow("' opts.steps '")' "`n"
    src .= "logTxt := `"`"`ntry logTxt := FileRead(WfLogFile(), `"UTF-8`")`n"
        . "recTxt := `"`"`ntry recTxt := IniRead(WfRecordFile(), wfRunName, `"outcome`", `"`")`n"
        . "o := `"ret=`" ok `"``nboxes=`" boxes `"``nbox=`" StrReplace(boxText, `"``n`", `" `")"
        . " `"``nlaunches=`" launches.Length `"``ncmd=`" (launches.Length ? launches[1] : `"`")"
        . " `"``nrecAtLaunch=`" recAtLaunch `"``nboxRec=`" boxRec `"``noutcome=`" WfRunOutcome() `"``nreason=`" wfRun[`"reason`"]"
        . " `"``nrecOutcome=`" recTxt `"``ntray=`" StrReplace(wfTrayLast, `"``n`", `" `")"
        . " `"``nstepsRan=`" (InStr(logTxt, `"run started: 2 steps`") ? 1 : 0)"
        . " `"``ndhw=`" A_DetectHiddenWindows `"``n`"`n"
        . "FileAppend(o, `"" outF "`", `"UTF-8`")`nExitApp(0)`n"
    FileAppend(src, file, "UTF-8")
    args := ""
    if opts.HasProp("args")
        for a in opts.args
            args .= ' "' a '"'
    inc := opts.HasProp("shim") ? '/include "' opts.shim '" ' : ""
    if opts.HasProp("testLog")
        EnvSet("VOICEKIT_TEST_LOG", opts.testLog)
    Run('"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 ' inc '"' file '"' args ' > "' errF '" 2>&1"', fx, "Hide", &pid)
    if ProcessWaitClose(pid, 30) {
        RunWait('taskkill /T /F /PID ' pid, , "Hide")
        Say("FAIL  child " tag " did not finish (a popup blocked it?)")
    }
    EnvSet("VOICEKIT_TEST_LOG")
    m := Map()
    txt := ""
    try txt := FileRead(outF, "UTF-8")
    Loop Parse txt, "`n", "`r"
        if (p := InStr(A_LoopField, "="))
            m[SubStr(A_LoopField, 1, p - 1)] := SubStr(A_LoopField, p + 1)
    if !m.Count {
        e := ""
        try e := FileRead(errF, "UTF-8")
        m["error"] := e
    }
    return m
}
V(m, k) => m.Has(k) ? m[k] : "<none>"
Brief(m) {
    s := ""
    for k in ["error", "ret", "boxes", "box", "launches", "outcome", "reason", "tray", "stepsRan"]
        if m.Has(k)
            s .= k "=" m[k] "; "
    return s
}
SEL2 := '"' f1 '", "' f2 '"'
SEL1 := '"' f1 '"'
; Today's refusal, nothing started: the record (outcome + reason start),
; the popup (or none, quiet), no launch, no step.
Refused(label, m, reasonStart, wantBox := true) {
    global R_LOOP
    Check(label ": today's refusal, nothing started",
        V(m, "ret") = "0" && V(m, "launches") = "0" && V(m, "outcome") = "error"
        && InStr(V(m, "reason"), reasonStart) = 1 && V(m, "stepsRan") = "0"
        && (reasonStart != R_LOOP || InStr(V(m, "reason"), "open loop HandZz"))
        && (wantBox ? V(m, "boxes") = "1" && InStr(V(m, "box"), reasonStart) = 1 : V(m, "boxes") = "0"), Brief(m))
}

; ---------- 1. the hand-over ------------------------------------------------
Say("about to: hand-over")
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok"})
Check("several files, a one-file workflow: the loop is started with exactly its runner and the base",
    V(m, "launches") = "1" && V(m, "cmd") == WANT_CMD, V(m, "cmd") " | want " WANT_CMD " | " Brief(m))
Check("...the run recorded as cancelled with the fixed reason, before the launch",
    V(m, "recAtLaunch") == "cancelled/" R_HAND, V(m, "recAtLaunch"))
Check("...and still so afterwards, on disk too",
    V(m, "outcome") = "cancelled" && V(m, "reason") == R_HAND && V(m, "recOutcome") = "cancelled", Brief(m))
Check("...no popup, no tray note, no step ran, RunWorkflow returned false",
    V(m, "boxes") = "0" && V(m, "tray") = "" && V(m, "stepsRan") = "0" && V(m, "ret") = "0", Brief(m))
Check("...and no file name on the command line", !InStr(V(m, "cmd"), "Smith") && !InStr(V(m, "cmd"), "James"), V(m, "cmd"))
m := RunChild({steps: StrUpper(fx) "\vk\macros\..\WORKFLOWS\HandZz.steps.txt", sel: SEL2, seam: "ok"})
Check("...the steps file's folder spelled another way (case, ..) is still the runner's own",
    V(m, "launches") = "1" && V(m, "cmd") == WANT_CMD && V(m, "outcome") = "cancelled", Brief(m) V(m, "cmd"))
m := RunChild({steps: StrReplace(stepsOne, "\", "/"), sel: SEL2, seam: "ok"})
Check("...spelled with forward slashes: the same file, the same command line",
    V(m, "launches") = "1" && V(m, "cmd") == WANT_CMD && V(m, "outcome") = "cancelled", Brief(m) V(m, "cmd"))
m := RunChild({steps: vk "\workflows\handzz.STEPS.txt", sel: SEL2, seam: "ok"})
Check("...its name in another case: the base on the command line is the name as stored",
    V(m, "launches") = "1" && V(m, "cmd") == WANT_CMD && V(m, "outcome") = "cancelled", Brief(m) V(m, "cmd"))

; The real launch, once, with no seam: a stand-in at the runner's path
; writes down what it was given and exits at once.
Say("about to: real launch")
argsF := fx "\stand-args.txt"
REC := "#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . "s := A_Args.Length `"`"`nfor a in A_Args`n    s .= `"|`" a`n"
    . 'FileAppend(s, "' argsF '", "UTF-8")' "`nExitApp(0)`n"
FileMove(runner, runner ".off")
FileAppend(REC, runner, "UTF-8")
RealLaunch(steps) {
    global argsF
    try FileDelete(argsF)
    m := RunChild({steps: steps, sel: SEL2})
    got := ""
    loop 100 {
        try got := FileRead(argsF, "UTF-8")
        if (got != "")
            break
        Sleep(100)
    }
    m["got"] := got
    return m
}
m := RealLaunch(stepsOne)
Check("a real launch: the runner gets exactly three arguments, the base, no batch file and the word handover",
    V(m, "got") == "3|HandZz||handover" && V(m, "outcome") = "cancelled" && V(m, "boxes") = "0", V(m, "got") " | " Brief(m))
m := RealLaunch(vk "\workflows\" ODD ".steps.txt")
Check("...a base with &, %, ^, quotes and brackets: still exactly those three, the base unchanged",
    V(m, "got") == "3|" ODD "||handover" && V(m, "outcome") = "cancelled" && V(m, "boxes") = "0", V(m, "got") " | " Brief(m))
FileDelete(runner)
FileMove(runner ".off", runner)
try FileDelete(argsF)

; ---------- 1b. LoopRunner hands on what it was given ------------------------
; A copy of the real lib\LoopRunner.ahk in its own %TEMP% tree, with
; stand-ins for _Common.ahk (SpaceOut) and WorkflowLoop.ahk (a
; RunWorkflowLoop that writes down its arguments and returns "ok", or
; "cancelled" for a hand-over): the three ways a loop is started, side by
; side, and nothing ever loops.
Say("about to: LoopRunner's arguments")
lr := fx "\lr"
DirCreate(lr "\lib")
FileCopy(A_ScriptDir "\..\lib\LoopRunner.ahk", lr "\lib\LoopRunner.ahk")
lrOut := fx "\lr-got.txt"
FileAppend("SpaceOut(s) => RegExReplace(s, `"(?<=[a-z])(?=[A-Z])`", `" `")`n", lr "\lib\_Common.ahk", "UTF-8")
FileAppend("RunWorkflowLoop(stepsFile, phrase, delayMs := 1500, batchFile := `"`", handOver := false) {`n"
    . "    SplitPath(stepsFile, &nm)`n"
    . '    FileAppend(nm "|" phrase "|" delayMs "|" batchFile "|" handOver, "' lrOut '", "UTF-8")' "`n"
    . "    return handOver ? `"cancelled`" : `"ok`"`n}`n", lr "\lib\WorkflowLoop.ahk", "UTF-8")
RunRunner(args) {
    global lr, lrOut
    try FileDelete(lrOut)
    code := RunWait('"' A_AhkPath '" /ErrorStdOut "' lr '\lib\LoopRunner.ahk" ' args, lr, "Hide")
    got := ""
    try got := FileRead(lrOut, "UTF-8")
    return {code: code, got: got}
}
r := RunRunner('"HandZz"')
Check("LoopRunner, the Start Menu shape (the base alone): no batch, no hand-over, exit 0",
    r.got == "HandZz.steps.txt|Hand Zz|1500||0" && r.code = 0, r.got " exit " r.code)
r := RunRunner('"HandZz" "' fx '\mcp-batch.csv"')
Check("LoopRunner, a headless batch (the base and the batch file): the batch, no hand-over, exit 0",
    r.got == "HandZz.steps.txt|Hand Zz|1500|" fx "\mcp-batch.csv|0" && r.code = 0, r.got " exit " r.code)
r := RunRunner('"HandZz" "" "handover"')
Check("LoopRunner, the hand-over shape: no batch, the hand-over, and a cancel exits 2",
    r.got == "HandZz.steps.txt|Hand Zz|1500||1" && r.code = 2, r.got " exit " r.code)
r := RunRunner('"HandZz" "" "Handover2"')
Check("LoopRunner: a third argument that is not exactly the word is no hand-over",
    r.got == "HandZz.steps.txt|Hand Zz|1500||0" && r.code = 0, r.got " exit " r.code)
try FileDelete(lrOut)

; ---------- 1c. a hand-over that found the files gone: its popup ------------
; Not a quiet run: the sentence is a MsgBox over whatever is in front, so it
; must be always-on-top (262144). A child with the real loop (which brings
; the engine) replaces MsgBox with a recorder and calls lib\WorkflowLoop.ahk's
; WfLoopHandOverGone directly (its run record goes to a fixture folder).
Say("about to: the hand-over popup")
goneOut := fx "\gone.txt", goneChild := fx "\gone.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' A_ScriptDir '\..\lib\WorkflowLoop.ahk"' "`n"
    . 'wfLogFolder := "' fx '\logs-gone"' "`nwfRunName := `"HandZz`"`nwfRunQuiet := false`n"
    . "MsgBox(text := `"`", title := `"`", opts := `"`") {`n"
    . '    FileAppend(text "|" title "|" opts "``n", "' goneOut '", "UTF-8")' "`n"
    . "    return `"OK`"`n}`n"
    . "WfLoopHandOverGone(`"Hand Zz`")`nExitApp(0)`n", goneChild, "UTF-8")
RunWait('"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 "' goneChild '" > "' fx '\gone-err.txt" 2>&1"', fx, "Hide")
got := ""
try got := FileRead(goneOut, "UTF-8")
if (got = "")
    try got := "(no popup) " FileRead(fx "\gone-err.txt", "UTF-8")
Check("a hand-over that found the files gone: one popup, always on top, saying what to do",
    got == "The files were no longer selected when the loop started, so nothing ran " Chr(0x2014)
        . " select them again in File Explorer and say `"open Hand Zz`".|VoiceKit loop|Icon! 262144`n", got)

; ---------- 2. each condition off, one at a time ----------------------------
Say("about to: conditions")
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok", quiet: true})
Refused("a quiet run", m, R_LOOP, false)
Check("...its tray note is today's", InStr(V(m, "tray"), "2 files are selected"), V(m, "tray"))

tlog := fx "\test.log"
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok", shim: A_ScriptDir "\..\lib\TestShim.ahk", testLog: tlog})
tl := ""
try tl := FileRead(tlog, "UTF-8")
Check("a test run (TestShim): today's refusal, nothing started",
    V(m, "ret") = "0" && V(m, "launches") = "0" && V(m, "outcome") = "error" && InStr(V(m, "reason"), R_LOOP) = 1
    && InStr(tl, "open loop HandZz"), Brief(m) " log: " tl)
dlogF := fx "\dry.log"
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok", shim: A_ScriptDir "\..\lib\DryRunShim.ahk", testLog: dlogF})
dl := ""
try dl := FileRead(dlogF, "UTF-8")
Check("a dry run (DryRunShim): today's refusal, nothing started",
    V(m, "ret") = "0" && V(m, "launches") = "0" && V(m, "outcome") = "error" && InStr(V(m, "reason"), R_LOOP) = 1
    && InStr(dl, "open loop HandZz"), Brief(m) " log: " dl)

m := RunChild({steps: stepsOne, seam: "ok", args: [f1, f2]})
Refused("files on the command line (they stand in for Explorer)", m, R_ONE)

m := RunChild({steps: vk "\workflows\HandPlZz.steps.txt", sel: SEL2, seam: "ok"})
Refused("a workflow that also uses {{selected_files}}", m, R_ONE)

m := RunChild({steps: stepsOne, sel: SEL1, seam: "ok"})
Check("one file: no refusal, no hand-over -- the steps run",
    V(m, "ret") = "1" && V(m, "launches") = "0" && V(m, "boxes") = "0" && V(m, "outcome") = "ok" && V(m, "stepsRan") = "1", Brief(m))
; An empty snapshot (never none: the child would then read File Explorer).
m := RunChild({steps: stepsOne, sel: " ", seam: "ok"})
Refused("no file selected", m, R_ONE)

m := RunChild({steps: fx "\other\HandZz.steps.txt", sel: SEL2, seam: "ok"})
Refused("the same workflow's steps file somewhere else", m, R_LOOP)

FileMove(runner, runner ".off")
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok"})
Refused("no loop runner beside the engine", m, R_LOOP)
DirCreate(runner)
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok"})
DirDelete(runner)
FileMove(runner ".off", runner)
Refused("a FOLDER named LoopRunner.ahk beside the engine", m, R_LOOP)

m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok", direct: true})
Check("RunWorkflowSteps called directly (the Studio's Test): today's refusal, nothing started",
    V(m, "ret") = "0" && V(m, "launches") = "0" && V(m, "outcome") = "error" && V(m, "boxes") = "1"
    && InStr(V(m, "box"), R_ONE) = 1, Brief(m))

; ---------- 3. a launch that fails -------------------------------------------
Say("about to: failed launch")
m := RunChild({steps: stepsOne, sel: SEL2, seam: "throw"})
Check("a launch that throws: it was tried once", V(m, "launches") = "1" && V(m, "recAtLaunch") == "cancelled/" R_HAND, Brief(m))
Check("...then today's refusal: its record replaces the hand-over's, its popup shows",
    V(m, "ret") = "0" && V(m, "outcome") = "error" && InStr(V(m, "reason"), R_LOOP) = 1
    && V(m, "boxes") = "1" && InStr(V(m, "box"), R_LOOP) = 1 && V(m, "stepsRan") = "0", Brief(m))

; ---------- 4. a loop already running ----------------------------------------
Say("about to: running loop")
StartStand(path) {
    global standPids
    Run('"' A_AhkPath '" "' path '"', , , &pid)
    standPids.Push(pid)
    loop 50 {
        if WfScriptRunning(path)
            break
        Sleep(100)
    }
    return pid
}
StopStand(pid) {
    try ProcessClose(pid)
    ProcessWaitClose(pid, 5)
}
Check("the detector: the runner is not running yet", !WfScriptRunning(runner))
sOther := StartStand(fx "\other\lib\LoopRunner.ahk")
sExt := StartStand(vk "\lib\LoopRunner.ahkx")
Check("precondition: a runner of another tree and a longer name at this path are running",
    WfScriptRunning(fx "\other\lib\LoopRunner.ahk") && WfScriptRunning(vk "\lib\LoopRunner.ahkx"))
Check("the detector: neither counts as this tree's runner", !WfScriptRunning(runner))
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok"})
Check("...and the hand-over still happens", V(m, "launches") = "1" && V(m, "outcome") = "cancelled", Brief(m))
StopStand(sOther), StopStand(sExt)

sRun := StartStand(vk "\macros\..\lib\LoopRunner.ahk")      ; started the way a shortcut might spell it
Check("the detector: this tree's runner is running (any spelling, any case)",
    WfScriptRunning(runner) && WfScriptRunning(StrLower(vk) "\LIB\looprunner.ahk"))
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok"})
Check("a loop already running: nothing launched", V(m, "launches") = "0", Brief(m))
Check("...one popup with the fixed words", V(m, "boxes") = "1" && V(m, "box") == BOX_BUSY, V(m, "box"))
Check("...the run recorded as an error with the fixed reason",
    V(m, "outcome") = "error" && V(m, "reason") == R_BUSY && V(m, "recOutcome") = "error", Brief(m))
Check("...already recorded when the popup came up", V(m, "boxRec") == "error/" R_BUSY, V(m, "boxRec"))
Check("...handled: no other refusal, no step, false", V(m, "ret") = "0" && V(m, "stepsRan") = "0", Brief(m))
Check("...and DetectHiddenWindows is back as it was (off)", V(m, "dhw") = "0", V(m, "dhw"))
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok", dhw: 1})
Check("...(on)", V(m, "dhw") = "1" && V(m, "launches") = "0" && V(m, "reason") == R_BUSY, Brief(m))
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok", common: true})
Check("...with _Common.ahk there, as in a real stub: the popup names the spoken phrase",
    V(m, "boxes") = "1" && V(m, "box") == BOX_BUSY_SPACED && V(m, "launches") = "0" && V(m, "reason") == R_BUSY, V(m, "box"))
Check("the running loop was left alone", ProcessExist(sRun))
StopStand(sRun)
Check("the detector: ended", !WfScriptRunning(runner))
m := RunChild({steps: stepsOne, sel: SEL2, seam: "ok"})
Check("once it ended: the hand-over again", V(m, "launches") = "1" && V(m, "cmd") == WANT_CMD
    && V(m, "outcome") = "cancelled" && V(m, "boxes") = "0", Brief(m))

Say("INFO  suite time " (A_TickCount - suiteT0) " ms")
; Clean up BEFORE the verdict line: the runner may end this process as soon
; as it reads that line, before OnExit has removed the fixtures.
Cleanup()
TestEnd()
