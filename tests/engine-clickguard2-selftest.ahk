#Requires AutoHotkey v2.0
#SingleInstance Off
; Self-test for the guards around a named pointer step (lib\Workflow.ahk
; WfPointerStep / WfPointerNamedFound / WfSpotOwned / WfSpotOffScreen),
; part 2 of 2 (part 1, engine-clickguard-selftest.ahk, covers containers,
; ancestors, covered spots, a moving window, the click's rectangle and
; another window of the same program):
;
;   - a named step WITHOUT a position follows the same cover rule: clicked
;     at its centre when nothing is in front (in today's time), and when
;     another program's window or one of this process covers it, it waits,
;     clicks nothing, and fails naming nothing but the step; the cover going
;     away during the wait, Stop, a hover, a malformed position, a step
;     window of this process, the element going away or its window moving
;     out from under the cover during the wait, and a give-up time counted
;     from the first lookup;
;   - an element off the edge of the screen fails with its own local line;
;   - a dry run, covered (both paths: a note, no wait).
;
; Drives the same target process as part 1 (engine-clickguard-selftest-
; target.ahk), plus a cover window of a third process (engine-clickspot-
; selftest-cover-target.ahk) and one of this process; the setup and helpers
; are in engine-clickguard-selftest-shared.ahk.
; Time limits are shortened (wfPointerFindMs / wfPointerGiveUpMs).
; Writes PASS/FAIL to engine-clickguard2-selftest.result.
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("engine-clickguard2-selftest")
#Include "%A_ScriptDir%\engine-clickguard-selftest-shared.ahk"

; ---------- 5. a named step WITHOUT a recorded position ---------------------
; Same rule as with a position: the point (the centre, jittered for a click)
; is acted on only when it reaches the app itself; covered, the step waits
; for it to be uncovered and then fails -- never a click into the window in
; front, of another program or of this process.
Say("about to: no position, uncovered")
rSave := CRect("Save")
ctr := Mid(rSave)
CoordMode("Mouse", "Screen")
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Save Zz", ""])
Check("no position, nothing in front: clicked at the centre, exactly one press",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && DownsAfterQuiet() = d0 + 1 && Last() = Spot("Save", ctr.x, ctr.y)
    && o.r.notes.Length = 0 && o.r.detail = "", o.r.err " " Last() " " (Downs() - d0) " presses")
; Today's cost: the 400 ms settle, one lookup of a plain desktop window, the
; 150 ms beat (the uncovered check is one WindowFromPoint on top).
Check("...in today's time", o.ms < 400 + 150 + 900, o.ms " ms")
Say("INFO  no position, found and uncovered: " o.ms " ms")
o := Run1(["hover", mainT, "Save Zz", ""])
MouseGetPos(&hx, &hy)
Check("hover, no position, nothing in front: the pointer rests on the centre, nothing pressed",
    o.r.err = "" && hx = ctr.x && hy = ctr.y && DownsAfterQuiet() = d0 + 1, o.r.err " " hx "," hy)
wfClickJitterPx := 20
o := Run1(["hover", mainT, "Save Zz", ""])
MouseGetPos(&hx, &hy)
wfClickJitterPx := 0
Check("hover with the click jitter at 20 px: still exactly the centre", o.r.err = "" && hx = ctr.x && hy = ctr.y,
    o.r.err " " hx "," hy)
; The same click the way it was done before the cover check (the lookup, the
; jittered centre, the click), interleaved with the step, best of two
; each: the check may cost nothing you can see.
OldWay() {
    global mainT
    t0 := A_TickCount
    WinActivate(mainT)
    WfSleep(400)
    loc := WfFindElement(mainT, "Save Zz")
    if !IsObject(loc)
        return 99999
    p := WfClickPoint(loc)
    WfPointerAct("click", p.x, p.y)
    return A_TickCount - t0
}
oldBest := 99999, newBest := 99999
loop 2 {
    oldBest := Min(oldBest, OldWay())
    newBest := Min(newBest, Run1(["click", mainT, "Save Zz", ""]).ms)
}
Check("...and no slower than the old way, side by side (best of two each)", newBest - oldBest < 120,
    newBest " ms vs " oldBest " ms")

Say("about to: no position, covered by another program")
hc := StartCover(rSave.x - 10, rSave.y - 10, rSave.w + 20, rSave.h + 20)
Check("the other program's window covers all of it", hc && TopAt(ctr.x, ctr.y) = hc, hc)
o := FailsQuietly("no position, all of it covered by another program",
    ["click", mainT, "Save Zz", ""], DETAIL_COVERED)
Check("...after the give-up time", o.ms >= wfPointerGiveUpMs - 50 && o.ms < 400 + wfPointerGiveUpMs + 1500, o.ms " ms")
Check("...and the covering program got no click", CoverDowns() = 0, CoverDowns() " presses")
o := FailsQuietly("hover, no position, covered by another program",
    ["hover", mainT, "Save Zz", ""], DETAIL_COVERED)
Check("...and the covering program got no press", CoverDowns() = 0, CoverDowns() " presses")
o := FailsQuietly("a malformed position, the name found but covered",
    ["click", mainT, "Save Zz", "abc"], DETAIL_COVERED)
Check("...and the covering program got no click", CoverDowns() = 0, CoverDowns() " presses")

Say("about to: no position, covered, what the record and the log carry")
try FileDelete(WfLogFile())
try FileDelete(WfRecordFile())
wfRunQuiet := true, wfRunName := "VKClickGuardCover"
ok := RunWorkflowSteps([["click", mainT, "Save Zz", ""]], Map())
logTxt := "", recTxt := ""
try logTxt := FileRead(WfLogFile(), "UTF-8")
try recTxt := FileRead(WfRecordFile())
Check("a covered step fails the run with the fixed reason", ok = false && WfRunOutcome() = "failed"
    && wfRun["reason"] == Gone("Save Zz") && InStr(logTxt, "FAILED at step 1/1: " Gone("Save Zz")),
    WfRunOutcome() " " wfRun["reason"])
leak := ""
for w in ["VKSpotCover", "Popup Item", "front of it", "AutoHotkey", "VKGuardOwnCover"]
    if (InStr(logTxt, w) || InStr(recTxt, w) || InStr(wfTrayLast, w))
        leak .= w " "
Check("...and neither the log, the record nor the tray note names the window in front",
    leak = "" && recTxt != "", leak)
Check("...and the covering program got no click", CoverDowns() = 0, CoverDowns() " presses")
wfRunQuiet := false

Say("about to: no position, covered, Stop during the wait")
wfPointerGiveUpMs := 10000
d0 := DownsAfterQuiet()
abortAt := A_TickCount + 400 + 1200
wfRunAbortCheck := () => A_TickCount >= abortAt
wfRunQuiet := true, wfRunName := "VKClickGuardStop"
t0 := A_TickCount
ok := RunWorkflowSteps([["click", mainT, "Save Zz", ""]], Map())
stopMs := A_TickCount - t0
wfRunAbortCheck := ""
wfRunQuiet := false
Check("Stop during the wait ends it at once and the run is stopped, not failed",
    ok = false && WfRunOutcome() = "stopped" && stopMs < 400 + 1200 + 900, WfRunOutcome() " " stopMs " ms")
Check("...nothing clicked anywhere", DownsAfterQuiet() = d0 && CoverDowns() = 0, (Downs() - d0) " / " CoverDowns())

Say("about to: no position, the cover goes away during the wait")
wfPointerGiveUpMs := 4000
d0 := DownsAfterQuiet()
KillCover() {
    global coverPid
    try ProcessClose(coverPid)
}
SetTimer(KillCover, -(400 + 1200))
o := Run1(["click", mainT, "Save Zz", ""])
Check("the cover removed during the wait: the click then lands on the element, at its centre",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Save", ctr.x, ctr.y) && o.ms >= 400 + 1200,
    o.r.err " " Last() " " o.ms " ms")
StopCover()
wfPointerGiveUpMs := 1000

Say("about to: no position, covered by this process")
ownClicks := 0
own := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKGuardOwnCover_ZZ")
own.MarginX := 0, own.MarginY := 0
own.AddButton("x0 y0 w" (rSave.w + 20) " h" (rSave.h + 20), "Save Zz").OnEvent("Click", OwnClick)
own.Show("NoActivate x" (rSave.x - 10) " y" (rSave.y - 10) " w" (rSave.w + 20) " h" (rSave.h + 20))
SetTimer(OwnRaise, 50)
Sleep(300)
Check("this process's window (a Stop bar) covers all of it", TopAt(ctr.x, ctr.y) = own.Hwnd)
FailsQuietly("no position, all of it covered by this process's window",
    ["click", mainT, "Save Zz", ""], DETAIL_COVERED)
Sleep(300)
Check("...and this process's window got no click", ownClicks = 0, ownClicks " presses")
SetTimer(OwnRaise, 0)
own.Destroy()

; The step window itself belongs to the engine's own process (the Studio's
; Test runs the engine inside the Studio): its point is never "the app's".
; Called directly with the element's rect and no time left, so no lookup is
; ever made on a window of this process.
Say("about to: no position, the step window is this process's own")
ownClicks := 0
own := Gui("+AlwaysOnTop -DPIScale", "VKGuardOwnStep_ZZ")
own.MarginX := 0, own.MarginY := 0
ob := own.AddButton("x0 y0 w120 h40", "Own Zz")
ob.OnEvent("Click", OwnClick)
own.Show("NoActivate x" (rSave.x) " y" (rSave.y + 400) " w120 h40")
Sleep(300)
ControlGetPos(&obx, &oby, &obw, &obh, ob)
WinGetClientPos(&ocx, &ocy, , , own)
oloc := {x: ocx + obx, y: ocy + oby, w: obw, h: obh}
Check("precondition: this process's window is on top at its button", TopAt(oloc.x + 60, oloc.y + 20) = own.Hwnd)
wfPointerGiveUpMs := 0
o := WfPointerNamedFound("click", "VKGuardOwnStep_ZZ ahk_id " own.Hwnd, "Own Zz", oloc, A_TickCount
    , {err: "", detail: "", notes: []})
wfPointerGiveUpMs := 1000
Sleep(300)
Check("a step window of this very process: no click, the covered failure",
    o.err == Gone("Own Zz") && o.detail == DETAIL_COVERED && ownClicks = 0, o.err " / " ownClicks " presses")
own.Destroy()

; The element and a frame 10 px around it, as part 1 measures them.
big := {x: rSave.x - 10, y: rSave.y - 10, w: rSave.w + 20, h: rSave.h + 20}

; Covered by another program, then the element goes away during the wait:
; the failure has no local line (nothing is "in front of" a missing thing).
Say("about to: no position, covered, then the element goes away")
hSave := Hw("Save")
hc := StartCover(big.x, big.y, big.w, big.h)
wfPointerGiveUpMs := 1500
SetTimer(() => ControlSetText("Gone Zz", hSave), -(350 + 400 + 600))
FailsQuietly("no position, covered, then renamed away during the wait", ["click", mainT, "Save Zz", ""], "")
ControlSetText("Save Zz", hSave)
Sleep(200)

; The window moves out from under the cover during the wait: each round
; looks the element up again, so the click lands at its NEW centre.
Say("about to: no position, covered, the window moves away from the cover")
WinGetPos(&mx0, &my0, , , mainT)
SetTimer(() => WinMove(mx0, my0 - 100, , , mainT), -(350 + 400 + 600))
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Save Zz", ""])
Check("covered, then the window moved out from under it: clicked at the element's new centre",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Save", ctr.x, ctr.y - 100),
    o.r.err " " Last() " want " ctr.x "," (ctr.y - 100) " " o.ms " ms")
WinMove(mx0, my0, , , mainT)
Sleep(300)
StopCover()

; The give-up time counts from the step's FIRST lookup, not from the moment
; the element was found: a name that turns up late, covered, still gives up
; on time.
Say("about to: no position, the give-up time counts from the first lookup")
rW := CRect("Wide"), hWide := Hw("Wide")
wfPointerGiveUpMs := 2000
hc := StartCover(rW.x - 10, rW.y - 10, rW.w + 20, rW.h + 20)
SetTimer(() => ControlSetText("Late Zz", hWide), -(350 + 400 + 1000))
o := FailsQuietly("no position, a name that appears late under a cover", ["click", mainT, "Late Zz", ""], DETAIL_COVERED)
Check("...given up 2 s after the first lookup began, not 2 s after the name turned up",
    o.ms >= 2000 - 50 && o.ms < 400 + 2000 + 700, o.ms " ms")
ControlSetText("Wide Zz", hWide)
StopCover()
wfPointerGiveUpMs := 1000

; Off the edge of the screen: not "in front of it" -- its own local line.
; WindowFromPoint still names the window there, but the pointer stops at the
; screen's edge, so a click would land on whatever is at the edge instead.
Say("about to: off the edge of the screen")
wfPointerGiveUpMs := 400
WinGetPos(&mx0, &my0, , , mainT)
vRight := SysGet(76) + SysGet(78)        ; SM_XVIRTUALSCREEN + SM_CXVIRTUALSCREEN
WinMove(vRight - (rSave.x - mx0) - 60, my0, , , mainT)     ; Save's left 60 px on screen
Sleep(400)
rOff := CRect("Save")
cOff := Mid(rOff)
Check("precondition: the middle of 'Save Zz' lies off every screen", WfSpotOffScreen(cOff.x, cOff.y), cOff.x "," cOff.y)
FailsQuietly("no position, the element's middle off the edge of the screen", ["click", mainT, "Save Zz", ""], DETAIL_OFF)
FailsQuietly("with a position off the edge of the screen",
    ["click", mainT, "Save Zz", Rel(mainT, cOff.x + 20, cOff.y)], DETAIL_OFF)
WinMove(mx0, my0, , , mainT)
Sleep(300)
wfPointerGiveUpMs := 1000

; ---------- 6. dry run: covered, both paths ----------------------------------
Say("about to: dry run, covered")
hc := StartCover(rSave.x - 10, rSave.y - 10, rSave.w + 20, rSave.h + 20)
Check("the other program's window covers all of it (dry run)", hc && TopAt(ctr.x, ctr.y) = hc, hc)
child := fx "\dry.ahk"
dryOut := fx "\dry.out"
dryLog := fx "\dry.log"
dryErr := fx "\dry.err"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' A_ScriptDir '\..\lib\Workflow.ahk"' "`n"
    . 'wfLogFolder := "' fx '\logs-dry"' "`n"
    . "wfClickJitterPx := 0`nwfPointerFindMs := 400`nwfPointerGiveUpMs := 3000`n"
    . "t0 := A_TickCount`n"
    . "r1 := WfPointerStep([`"click`", A_Args[2], `"Save Zz`", `"`"])`n"
    . "ms1 := A_TickCount - t0`n"
    . "t0 := A_TickCount`n"
    . "r2 := WfPointerStep([`"click`", A_Args[2], `"Save Zz`", A_Args[3]])`n"
    . "ms2 := A_TickCount - t0`n"
    . "wfRunAbortCheck := () => true`n"
    . "r3 := WfPointerStep([`"click`", A_Args[2], `"Save Zz`", `"`"])`n"
    . "FileAppend(`"err1=`" r1.err `"``nms1=`" ms1 `"``nerr2=`" r2.err `"``nms2=`" ms2 `"``nerr3=`" r3.err `"``n`", A_Args[1], `"UTF-8`")`n"
    . "ExitApp(0)`n", child, "UTF-8")
EnvSet("VOICEKIT_TEST_LOG", dryLog)
d0 := DownsAfterQuiet()
cmd := '"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 /include "' A_ScriptDir '\..\lib\DryRunShim.ahk" "'
    . child '" "' dryOut '" "' mainT '" "' Rel(mainT, rSave.x + 25, rSave.y + 20) '" 2> "' dryErr '""'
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
NOTE_DRY := "Another window is in front of it. A real run would wait for it to be uncovered."
Check("dry run, no position, covered: carries on as done without the wait",
    DryVal("err1") = "" && DryVal("ms1") != "<none>" && Integer(DryVal("ms1")) < 400 + 1500,
    DryVal("err1") " " DryVal("ms1") " ms " derr)
Check("dry run, with a position, covered: carries on as done without the wait",
    DryVal("err2") = "" && DryVal("ms2") != "<none>" && Integer(DryVal("ms2")) < 400 + 400 + 1500,
    DryVal("err2") " " DryVal("ms2") " ms")
Check("...each noting the window in front in fixed words, naming nothing",
    StrSplit(dlog, NOTE_DRY).Length - 1 = 2 && !InStr(dlog, "VKSpotCover") && !InStr(dlog, "Popup Item"), dlog)
Check("...logging no click", !InStr(dlog, "MouseClick"), dlog)
Check("...and nothing was really clicked", DownsAfterQuiet() = d0 && CoverDowns() = 0, (Downs() - d0) " / " CoverDowns())
Check("dry run with Stop pressed: the covered step stops instead of carrying on as done",
    DryVal("err3") != "" && DryVal("err3") != "<none>", DryVal("err3"))
StopCover()

TargetStop()
Say("INFO  suite time " (A_TickCount - suiteT0) " ms")
; Clean up BEFORE the verdict line: the runner may end this process as soon
; as it reads that line, before OnExit has removed the fixtures.
Cleanup()
TestEnd()
