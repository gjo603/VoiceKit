#Requires AutoHotkey v2.0
#SingleInstance Off
; Self-test for the pointer steps' click rule (lib\Workflow.ahk
; WfPointerStep / WfFindElementNear / WfSpotHasName), part 2 of 2 (part 1,
; engine-clickspot-selftest.ahk, covers the walk limits, same-named
; elements, large and moved elements, a missing name with something else at
; the spot, the same name under it and a late name):
;
;   a named click acts on the thing with that name, at the spot it was
;   recorded at when that spot is still inside it; and when the name can't
;   be found it stops and says so -- it never clicks a spot nobody checked.
;
; Covered here: the unchanged paths (a name without a position, a position
; without a name, a malformed position, double and right clicks), hover,
; Stop, what the record and the log may carry, the dry run (incl. a found
; element with another program's window in front: a note, no wait, with and
; without a position), and the real time limits once. Drives the same
; target process as part 1 (engine-clickspot-selftest-target.ahk) and a
; cover window of a third process; the setup and helpers are in
; engine-clickspot-selftest-shared.ahk.
;
; The time limits are shortened for speed (wfPointerFindMs /
; wfPointerGiveUpMs) except in the one case that runs the real defaults.
; Writes PASS/FAIL to engine-clickspot2-selftest.result.
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("engine-clickspot2-selftest")
#Include "%A_ScriptDir%\engine-clickspot-selftest-shared.ahk"

; The popup holding "Popup Item Zz", as part 1 measures it.
rPop := CRect("Popup")

; ---------- 10. the paths that did not change -------------------------------
Say("about to: unchanged paths")
rO := CRect("Other")
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Other Zz", ""])
c := Mid(rO)
Check("a name without a position: its centre, as before",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Other", c.x, c.y) && o.r.notes.Length = 0,
    o.r.err " " Last())
o := Run1(["click", mainT, "Gone Zz", ""])
Check("a missing name without a position: the old failure, no detail",
    o.r.err == Gone("Gone Zz") && o.r.detail = "" && o.r.notes.Length = 0, o.r.err)
Check("...after the old 3 s lookup (not the shortened limits)", o.ms >= 3300 && o.ms < 4800, o.ms " ms")
Check("...nothing clicked", DownsAfterQuiet() = d0 + 1)
x := rO.x + 7, y := rO.y + 33
o := Run1(["click", mainT, "", Rel(mainT, x, y)])
Check("a position without a name: exactly there, as before",
    o.r.err = "" && DownsNow(d0 + 2) = d0 + 2 && Last() = Spot("Other", x, y) && o.r.notes.Length = 0,
    o.r.err " " Last())
Check("...after the readiness wait", o.ms >= 1200 && o.ms < 4000, o.ms " ms")
o := Run1(["click", mainT, "Other Zz", "abc"])
Check("a malformed position with a found name: the name's centre, as before",
    o.r.err = "" && DownsNow(d0 + 3) = d0 + 3 && Last() = Spot("Other", c.x, c.y), o.r.err " " Last())
rA := CRect("TwinA")
x := rA.x + 50, y := rA.y + 20
o := Run1(["dblclick", mainT, "Twin Zz", Rel(mainT, x, y)])
Check("dblclick at the spot", o.r.err = "" && DownsNow(d0 + 5) = d0 + 5 && Last() = Spot("TwinA", x, y, "D"),
    o.r.err " " Last())
o := Run1(["rclick", mainT, "Twin Zz", Rel(mainT, x, y)])
Check("rclick at the spot", o.r.err = "" && DownsNow(d0 + 6) = d0 + 6 && Last() = Spot("TwinA", x, y, "R"),
    o.r.err " " Last())
Check("WfRunStep returns the step's reason", WfRunStep(["click", mainT, "", "abc"]) == "Bad click position: abc")

; ---------- 11. hover ---------------------------------------------------------
Say("about to: hover")
rB := CRect("TwinB")
x := rB.x + 10, y := rB.y + 8
wfClickJitterPx := 5
o := Run1(["hover", mainT, "Twin Zz", Rel(mainT, x, y)])
wfClickJitterPx := 0
Check("hover: the same-named one at the spot, exactly at the spot",
    o.r.err = "" && TargetState("move", "TwinB@" x "," y) = "TwinB@" x "," y && o.r.notes.Length = 0,
    o.r.err " " TargetState("move"))
d0 := DownsAfterQuiet()
x := rO.x + 30, y := rO.y + 15
o := Run1(["hover", mainT, "Gone Zz", Rel(mainT, x, y)])
Check("hover: name gone, something else at the spot: FAILS with the hover reason",
    o.r.err == "Couldn't find anything named `"Gone Zz`" to hover over in that window." && o.r.detail == DETAIL, o.r.err)
Check("...nothing pressed", DownsAfterQuiet() = d0)

; ---------- 12. Stop ends the long wait ----------------------------------------
Say("about to: abort")
wfPointerGiveUpMs := 10000
abortAt := A_TickCount + 1800
wfRunAbortCheck := () => A_TickCount >= abortAt
o := Run1(["click", mainT, "Gone Zz", Rel(mainT, x, y)])
Check("Stop ends the long wait", o.r.err != "" && o.ms < 1800 + 1300, o.ms " ms (stop at 1800)")
abortAt := A_TickCount + 1800
wfRunQuiet := true, wfRunName := "VKClickSpotStop"
t0 := A_TickCount
ok := RunWorkflowSteps([["click", mainT, "Gone Zz", Rel(mainT, x, y)]], Map())
Check("...and a run reports it as stopped, not failed", ok = false && WfRunOutcome() = "stopped",
    WfRunOutcome() " " (A_TickCount - t0) " ms")
wfRunAbortCheck := ""
wfPointerGiveUpMs := 1000
Check("...nothing pressed", DownsAfterQuiet() = d0)
; Stop pressed during the first lookup, with the SAME name under the spot:
; the spot rule must not act after Stop.
wfRunAbortCheck := () => true
px := rPop.x + 60, py := rPop.y + 20
o := Run1(["click", mainT, "Popup Item Zz", Rel(mainT, px, py)])
wfRunAbortCheck := ""
Check("Stop before the spot check: the same name under the spot is NOT clicked",
    o.r.err != "" && DownsAfterQuiet() = d0, o.r.err " " Last())

; ---------- 13. what the record and the log may carry ------------------------
Say("about to: record and log")
try FileDelete(WfLogFile())
wfRunName := "VKClickSpotRecord"
ok := RunWorkflowSteps([["click", mainT, "{{Client}}", Rel(mainT, x, y)]], Map("Client", "Gone Zz"))
want := Gone("{{Client}}")
Check("a failed run is recorded as failed", ok = false && WfRunOutcome() = "failed", WfRunOutcome())
Check("...the record's reason is the fixed reason with the name AS WRITTEN", wfRun["reason"] == want, wfRun["reason"])
logTxt := ""
try logTxt := FileRead(WfLogFile(), "UTF-8")
Check("...the log has that reason", InStr(logTxt, "FAILED at step 1/1: " want), logTxt)
Check("...and neither the local line nor the filled-in name",
    !InStr(logTxt, "Something else is at the spot") && !InStr(logTxt, "Gone Zz"))
Check("...nor does the quiet tray note carry the local line", !InStr(wfTrayLast, "Something else"), wfTrayLast)
rB := CRect("TwinB")
try FileDelete(WfLogFile())
ok := RunWorkflowSteps([["click", mainT, "Popup Item Zz", Rel(mainT, rPop.x + 25, rPop.y + 10)]
    , ["click", mainT, "Twin Zz", Rel(mainT, rB.x + 30, rB.y - 25)]], Map())
logTxt := ""
try logTxt := FileRead(WfLogFile(), "UTF-8")
Check("the notes reach the run log in fixed words", ok = true
    && InStr(logTxt, "       note: " NOTE_SAME) && InStr(logTxt, "       note: " NOTE_NEAR), logTxt)
wfRunQuiet := false

; ---------- 14. dry run through lib\DryRunShim.ahk ------------------------------
Say("about to: dry run")
rO := CRect("Other")
child := fx "\dry.ahk"
dryOut := fx "\dry.out"
dryLog := fx "\dry.log"
dryErr := fx "\dry.err"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' A_ScriptDir '\..\lib\Workflow.ahk"' "`n"
    . 'wfLogFolder := "' fx '\logs-dry"' "`n"
    . "wfClickJitterPx := 0`nwfPointerFindMs := 400`nwfPointerGiveUpMs := 1000`n"
    . "t0 := A_TickCount`n"
    . "r1 := WfPointerStep([`"click`", A_Args[2], `"Gone Zz`", A_Args[3]])`n"
    . "ms1 := A_TickCount - t0`n"
    . "r2 := WfPointerStep([`"click`", A_Args[2], `"Other Zz`", A_Args[3]])`n"
    . "wfRunAbortCheck := () => true`n"
    . "r3 := WfPointerStep([`"click`", A_Args[2], `"Gone Zz`", A_Args[3]])`n"
    . "FileAppend(`"err1=`" r1.err `"``nms1=`" ms1 `"``nerr2=`" r2.err `"``nerr3=`" r3.err `"``n`", A_Args[1], `"UTF-8`")`n"
    . "ExitApp(0)`n", child, "UTF-8")
EnvSet("VOICEKIT_TEST_LOG", dryLog)
d0 := DownsAfterQuiet()
cmd := '"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 /include "' A_ScriptDir '\..\lib\DryRunShim.ahk" "'
    . child '" "' dryOut '" "' mainT '" "' Rel(mainT, rO.x + 30, rO.y + 15) '" 2> "' dryErr '""'
Run(cmd, fx, "Hide", &dpid)
if ProcessWaitClose(dpid, 40) {
    RunWait('taskkill /T /F /PID ' dpid, , "Hide")
    Check("the dry-run child finished", false, "killed after 40 s")
}
EnvSet("VOICEKIT_TEST_LOG")
DryVal(k) {
    global dryOut
    txt := ""
    try txt := FileRead(dryOut, "UTF-8")
    return RegExMatch(txt, "m)^" k "=(.*)$", &m) ? Trim(m[1], "`r") : "<none>"
}
dlog := "", derr := ""
try dlog := FileRead(dryLog, "UTF-8")
try derr := FileRead(dryErr, "UTF-8")
Check("dry run: a missing name with a recorded position carries on as done", DryVal("err1") = "", DryVal("err1") " " derr)
Check("...without the long wait", DryVal("ms1") != "<none>" && Integer(DryVal("ms1")) < 400 + 400 + 1200, DryVal("ms1") " ms")
Check("...saying the name was not found and a real run would check the spot",
    InStr(dlog, "Couldn't find that name") && InStr(dlog, "recorded"), dlog)
Check("...without logging a click for it (only the found step's click is logged)",
    DryVal("err2") = "" && StrSplit(dlog, "MouseClick").Length - 1 = 1, dlog)
Check("...and nothing was really clicked", DownsAfterQuiet() = d0)
Check("dry run with Stop pressed: the step stops instead of carrying on as done",
    DryVal("err3") != "" && DryVal("err3") != "<none>", DryVal("err3"))

; A dry run sends no clicks, so a window an earlier click would have closed
; may still be in front of a FOUND element: it notes that and carries on,
; with or without a position, instead of waiting for it to go away.
Say("about to: dry run, found but covered")
Run('"' A_AhkPath '" "' A_ScriptDir '\engine-clickspot-selftest-cover-target.ahk" '
    . (rO.x - 10) " " (rO.y - 10) " " (rO.w + 20) " " (rO.h + 20), , , &coverPid)
hc := WinWait("VKSpotCover_ZZ ahk_pid " coverPid, , 10)
; The main window is always-on-top too, and each step activates it
; (WfPointerStep's WinActivate), lifting it over the cover until the cover's
; 50 ms re-raise comes round: a step that looks in that gap finds nothing in
; front. While the cover is up the main window is an ordinary one, so the
; cover is in front of it whatever the timing.
WinSetAlwaysOnTop(0, mainT)
Sleep(500)
cO := Mid(rO)
Check("another program's window covers all of 'Other Zz'", hc && TopAt(cO.x, cO.y) = hc && TopAt(rO.x + 30, rO.y + 15) = hc, hc)
child2 := fx "\dry2.ahk"
dryOut := fx "\dry2.out"
dryLog2 := fx "\dry2.log"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' A_ScriptDir '\..\lib\Workflow.ahk"' "`n"
    . 'wfLogFolder := "' fx '\logs-dry"' "`n"
    . "wfClickJitterPx := 0`nwfPointerFindMs := 400`nwfPointerGiveUpMs := 3000`n"
    . "t0 := A_TickCount`n"
    . "r1 := WfPointerStep([`"click`", A_Args[2], `"Other Zz`", A_Args[3]])`n"
    . "ms1 := A_TickCount - t0`n"
    . "t0 := A_TickCount`n"
    . "r2 := WfPointerStep([`"click`", A_Args[2], `"Other Zz`", `"`"])`n"
    . "ms2 := A_TickCount - t0`n"
    . "wfRunAbortCheck := () => true`n"
    . "r3 := WfPointerStep([`"click`", A_Args[2], `"Other Zz`", A_Args[3]])`n"
    . "FileAppend(`"err1=`" r1.err `"``nms1=`" ms1 `"``nerr2=`" r2.err `"``nms2=`" ms2 `"``nerr3=`" r3.err `"``n`", A_Args[1], `"UTF-8`")`n"
    . "ExitApp(0)`n", child2, "UTF-8")
EnvSet("VOICEKIT_TEST_LOG", dryLog2)
d0 := DownsAfterQuiet()
cmd := '"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 /include "' A_ScriptDir '\..\lib\DryRunShim.ahk" "'
    . child2 '" "' dryOut '" "' mainT '" "' Rel(mainT, rO.x + 30, rO.y + 15) '" 2> "' dryErr '""'
Run(cmd, fx, "Hide", &dpid)
if ProcessWaitClose(dpid, 40) {
    RunWait('taskkill /T /F /PID ' dpid, , "Hide")
    Check("the second dry-run child finished", false, "killed after 40 s")
}
EnvSet("VOICEKIT_TEST_LOG")
dlog := ""
try dlog := FileRead(dryLog2, "UTF-8")
NOTE_DRY := "Another window is in front of it. A real run would wait for it to be uncovered."
Check("dry run, found but covered, with a position: carries on as done without the wait",
    DryVal("err1") = "" && DryVal("ms1") != "<none>" && Integer(DryVal("ms1")) < 400 + 400 + 1500, DryVal("err1") " " DryVal("ms1") " ms")
Check("dry run, found but covered, no position: carries on as done without the wait",
    DryVal("err2") = "" && DryVal("ms2") != "<none>" && Integer(DryVal("ms2")) < 400 + 1500, DryVal("err2") " " DryVal("ms2") " ms")
Check("...each noting the window in front in fixed words, naming nothing, logging no click",
    StrSplit(dlog, NOTE_DRY).Length - 1 = 2 && !InStr(dlog, "VKSpotCover") && !InStr(dlog, "Popup Item")
    && !InStr(dlog, "MouseClick"), dlog)
Check("...and nothing was really clicked", DownsAfterQuiet() = d0 && CoverDowns() = 0, (Downs() - d0) " / " CoverDowns())
Check("dry run with Stop pressed, found but covered, with a position: stops instead of carrying on as done",
    DryVal("err3") != "" && DryVal("err3") != "<none>", DryVal("err3"))
try FileAppend("stop", A_ScriptDir "\engine-clickspot-cover.stop", "UTF-8")
ProcessWaitClose(coverPid, 5)
WinSetAlwaysOnTop(1, mainT)
try FileDelete(A_ScriptDir "\engine-clickspot-cover.state")
try FileDelete(A_ScriptDir "\engine-clickspot-cover.stop")
coverPid := 0

; ---------- 15. the real time limits, once -----------------------------------------
Say("about to: real defaults")
wfPointerFindMs := 3000, wfPointerGiveUpMs := 10000
d0 := DownsAfterQuiet()
x := rO.x + 30, y := rO.y + 15
o := Run1(["click", mainT, "Gone Zz", Rel(mainT, x, y)])
Check("with the real limits, a missing name fails after about 10 s",
    o.r.err == Gone("Gone Zz") && o.ms >= 10400 - 100 && o.ms < 10400 + 2500, o.ms " ms")
Check("...nothing clicked", DownsAfterQuiet() = d0)
Say("INFO  missing name, real limits: " o.ms " ms (the old blind fallback clicked after ~3.4 s)")

TargetStop()
Say("INFO  suite time " (A_TickCount - suiteT0) " ms")
; Clean up BEFORE the verdict line: the runner may end this process as soon
; as it reads that line, before OnExit has removed the fixtures.
Cleanup()
TestEnd()
