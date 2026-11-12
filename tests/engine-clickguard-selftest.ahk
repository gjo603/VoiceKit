#Requires AutoHotkey v2.0
#SingleInstance Off
; Self-test for the guards around a named pointer step with a recorded
; position (lib\Workflow.ahk WfPointerStep / WfFindElementNear /
; WfSpotHasName / WfSpotOwned / WfSpotAxis / WfRectHas, lib\Acc.ahk
; AccNodesNear / AccIsContainer), part 1 of 2 (part 2,
; engine-clickguard2-selftest.ahk, covers a named step without a position,
; the screen's edge and the dry run):
;
;   - a container is never "the thing with that name": a step named after
;     the window's title, a panel's title or a list's label clicks nothing,
;     and a same-process popup TITLED like the step's name does not vouch
;     for the button under the spot;
;   - found is not enough to click: when another program's window, or one
;     of this process (the loop's Stop bar), covers the spot, the element's
;     visible centre is clicked, and when all of it is covered the step
;     fails with the local "in front of it" line -- never a click into the
;     covering window;
;   - the same name up to three levels above the element under the spot is
;     accepted, four levels up is not (a tree nested only in UIA);
;   - a window that moves during the long wait is followed;
;   - a click at the spot never leaves the element's rectangle, with jitter
;     at its maximum and the spot on the edge;
;   - another window of the SAME program in front (an owned dialog, a
;     window without a title bar, a second main window) is never clicked,
;     unless it is a pop-up of the step's window carrying the step's name;
;     a second main window never vouches for the spot, even with that name.
;
; Drives a SEPARATE process (engine-clickguard-selftest-target.ahk) that
; reports where every press landed, plus a cover window of a third process
; (engine-clickspot-selftest-cover-target.ahk) and one of this process; the
; setup and helpers are in engine-clickguard-selftest-shared.ahk.
; Time limits are shortened (wfPointerFindMs / wfPointerGiveUpMs).
; Writes PASS/FAIL to engine-clickguard-selftest.result.
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("engine-clickguard-selftest")
#Include "%A_ScriptDir%\engine-clickguard-selftest-shared.ahk"

; ---------- 0. where a click at the spot may land (no windows) -------------
Say("about to: spot arithmetic")
r := {x: 100, y: 200, w: 50, h: 30}
Check("WfRectHas: the left and top edges are inside", WfRectHas(r, 100, 200))
Check("WfRectHas: the last pixel is inside", WfRectHas(r, 149, 229))
Check("WfRectHas: the pixel just past the right edge is outside", !WfRectHas(r, 150, 210))
Check("WfRectHas: the pixel just below the bottom edge is outside", !WfRectHas(r, 120, 230))
Check("WfRectHas: the pixel just left of it is outside", !WfRectHas(r, 99, 210))
bad := ""
loop 300 {
    for p in [{x: 100, y: 200}, {x: 101, y: 201}, {x: 149, y: 229}, {x: 148, y: 228}] {
        q := WfSpotPoint(r, p.x, p.y, 3)
        if (q.x < 102 || q.x > 147 || q.y < 202 || q.y > 227)
            bad .= q.x "," q.y " "
    }
}
Check("WfSpotPoint: with jitter 3 and the spot 0 or 1 px from an edge, always 2 px inside", bad = "", bad)
q := WfSpotPoint({x: 10, y: 10, w: 4, h: 40}, 10, 12, 3)
Check("WfSpotPoint: an axis under 5 px is clicked at its centre", q.x = 12 && q.y >= 12 && q.y <= 47, q.x "," q.y)
q := WfSpotPoint({x: 10, y: 10, w: 5, h: 5}, 14, 14, 3)
Check("WfSpotPoint: an axis of exactly 5 px has one pixel 2 px inside", q.x = 12 && q.y = 12, q.x "," q.y)

; ---------- 1. containers are never the named thing ------------------------
Say("about to: containers")
rDel := CRect("Delete")
Check("precondition: the popup titled 'Zebra Holdings' is on top over its button",
    TopAt(rDel.x + 30, rDel.y + 15) = hwndZ)
FailsQuietly("a same-process popup TITLED like the step's name, another button under the spot",
    ["click", mainT, "Zebra Holdings", Rel(mainT, rDel.x + 30, rDel.y + 15)], DETAIL)
rOth := CRect("Other")
FailsQuietly("a step named after the window's title (any case), another control under the spot",
    ["click", mainT, "vkguardmain_zz", Rel(mainT, rOth.x + 30, rOth.y + 15)], DETAIL)
rRem := CRect("Remove")
p := {x: rRem.x + 30, y: rRem.y + 15}
Check("a panel's title is not a match in either tree (the search finds nothing)",
    WfFindElementNear(mainT, "Panel Zz", p.x, p.y, 0) = "")
FailsQuietly("a step named after a child panel's title, a button inside it under the spot",
    ["click", mainT, "Panel Zz", Rel(mainT, p.x, p.y)], DETAIL)
lvR := CRect("List")
rowP := {x: lvR.x + 40, y: lvR.y + 40}      ; a client row, below the header
an := AccFromPoint(rowP.x, rowP.y)
Check("precondition: a client row lies under the spot, inside a list labelled 'Clients Zz'",
    IsObject(an) && an.child != 0 && InStr(AccName(an.acc, an.child), ",") && AccName(an.acc, 0) = "Clients Zz",
    IsObject(an) ? AccName(an.acc, an.child) " / " AccName(an.acc, 0) : "none")
FailsQuietly("a step named after a list's label, a client row under the spot",
    ["click", mainT, "Clients Zz", Rel(mainT, rowP.x, rowP.y)], DETAIL)

; ---------- 2. the same name above the element under the spot ---------------
Say("about to: ancestors")
r5 := ItemRect("Lvl5 Zz")
Check("precondition: the deepest tree item has a rect", IsObject(r5))
if IsObject(r5) {
    p := {x: r5.x + 8, y: r5.y + r5.h // 2}
    Check("precondition: the tree's items are not in the main window's trees",
        WfFindElementNear(mainT, "Lvl2 Zz", p.x, p.y, 0) = "")
    for row in [["Lvl4 Zz", 1], ["Lvl2 Zz", 3]] {
        d0 := DownsAfterQuiet()
        o := Run1(["click", mainT, row[1], Rel(mainT, p.x, p.y)])
        Check("the same name " row[2] " level(s) above the item under the spot: clicked at the spot, with the note",
            o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Tree", p.x, p.y) && Notes(o.r) == NOTE_SAME,
            o.r.err " " Last() " " Notes(o.r))
    }
    FailsQuietly("the same name FOUR levels above the item under the spot",
        ["click", mainT, "Lvl1 Zz", Rel(mainT, p.x, p.y)], DETAIL)
}

; ---------- 3. found, but something covers the spot --------------------------
Say("about to: covered spot, another program")
rSave := CRect("Save")
sp := {x: rSave.x + 25, y: rSave.y + 20}
ctr := Mid(rSave)
hc := StartCover(rSave.x + 5, rSave.y + 5, 60, 40)
Check("the other program's window covers the spot but not the middle",
    hc && TopAt(sp.x, sp.y) = hc && TopAt(ctr.x, ctr.y) = hwndM && CoverDowns() = 0, hc)
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Save Zz", Rel(mainT, sp.x, sp.y)])
Check("found at a covered spot: clicked at its visible centre instead",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Save", ctr.x, ctr.y), o.r.err " " Last())
Check("...and the covering program got no click", CoverDowns() = 0, CoverDowns() " presses")
StopCover()

Say("about to: covered element, another program")
hc := StartCover(rSave.x - 10, rSave.y - 10, rSave.w + 20, rSave.h + 20)
Check("the other program's window covers all of it", hc && TopAt(sp.x, sp.y) = hc && TopAt(ctr.x, ctr.y) = hc, hc)
FailsQuietly("found, but all of it covered by another program",
    ["click", mainT, "Save Zz", Rel(mainT, sp.x, sp.y)], DETAIL_COVERED)
Check("...and the covering program got no click", CoverDowns() = 0, CoverDowns() " presses")
FailsQuietly("hover: found, but all of it covered",
    ["hover", mainT, "Save Zz", Rel(mainT, sp.x, sp.y)], DETAIL_COVERED)
StopCover()

Say("about to: covered spot, this process")
ownClicks := 0
own := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKGuardOwnCover_ZZ")
own.MarginX := 0, own.MarginY := 0
own.AddButton("x0 y0 w60 h40", "Stop").OnEvent("Click", OwnClick)
own.Show("NoActivate x" (rSave.x + 5) " y" (rSave.y + 5) " w60 h40")
SetTimer(OwnRaise, 50)
Sleep(300)
Check("this process's window covers the spot but not the middle",
    TopAt(sp.x, sp.y) = own.Hwnd && TopAt(ctr.x, ctr.y) = hwndM)
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Save Zz", Rel(mainT, sp.x, sp.y)])
Sleep(300)
Check("found under this process's window (a Stop bar): clicked at its visible centre",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Save", ctr.x, ctr.y), o.r.err " " Last())
Check("...and this process's window got no click", ownClicks = 0, ownClicks " presses")
SetTimer(OwnRaise, 0)
own.Destroy()

; ---------- 4. the window moves during the long wait ------------------------
Say("about to: window moved during the wait")
rW := CRect("Wide")
WinGetPos(&mx0, &my0, , , mainT)
x := rW.x + 30, y := rW.y + 15
relSpot := Rel(mainT, x, y)
hWide := Hw("Wide")
wfPointerGiveUpMs := 3000
; Moved first, renamed a while later, so the step has refreshed the spot
; between the two (a round's MSAA turn sleeps, so a timer can fire inside it).
MoveMain() {
    global mainT, mx0, my0
    WinMove(mx0 - 40, my0 - 30, , , mainT)
}
SetTimer(MoveMain, -(400 + wfPointerFindMs + 300))
SetTimer(() => ControlSetText("Moved Zz", hWide), -(400 + wfPointerFindMs + 1300))
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Moved Zz", relSpot])
Check("a window moved during the wait is followed: clicked at the recorded spot in its new place",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Wide", x - 40, y - 30),
    o.r.err " " Last() " want " (x - 40) "," (y - 30) " (recorded at " x "," y ") " o.ms " ms")
wfPointerGiveUpMs := 1000
ControlSetText("Wide Zz", hWide)
WinMove(mx0, my0, , , mainT)

; ---------- 5b. another window of the same program, the screen's edge -------
; The cover rule is about WINDOWS, not programs: a dialog of the app, or a
; second window of it (another File Explorer or Chrome window may show
; another client), in front of the element is not the element.
Say("about to: another window of the same program")
SecondOrder(txt) {
    f := A_ScriptDir "\engine-clickguard-selftest.order"
    try FileDelete(f ".tmp")
    FileAppend(txt, f ".tmp", "UTF-8")
    FileMove(f ".tmp", f, true)         ; whole, never half-written
}
ShowSecond(kind, r, btn) {
    global tpid
    NoSecond()
    SecondOrder(kind " " r.x " " r.y " " r.w " " r.h " " btn)
    hs := WinWait("VKGuardSecond_ZZ ahk_pid " tpid, , 5)
    Sleep(400)
    return hs
}
NoSecond() {
    global tpid
    if !WinExist("VKGuardSecond_ZZ ahk_pid " tpid)
        return
    SecondOrder("none")
    WinWaitClose("VKGuardSecond_ZZ ahk_pid " tpid, , 5)
    Sleep(200)
}
rSave := CRect("Save")
ctr := Mid(rSave)
sp := {x: rSave.x + 25, y: rSave.y + 20}
big := {x: rSave.x - 10, y: rSave.y - 10, w: rSave.w + 20, h: rSave.h + 20}
wfPointerGiveUpMs := 400        ; these only fail or click: no need to wait long
for row in [["owned", "a dialog of the app, owned by the step's window"]
        , ["bare", "an unowned window of the app without a title bar"]] {
    hs := ShowSecond(row[1], big, "Yes Zz")
    Check("precondition: " row[2] " covers all of 'Save Zz'", hs && TopAt(ctr.x, ctr.y) = hs && TopAt(sp.x, sp.y) = hs, hs)
    FailsQuietly("no position, covered by " row[2] " (another name)", ["click", mainT, "Save Zz", ""], DETAIL_COVERED)
    FailsQuietly("with a position, covered by " row[2] " (another name)",
        ["click", mainT, "Save Zz", Rel(mainT, sp.x, sp.y)], DETAIL_COVERED)
}
hs := ShowSecond("main", big, "Save Zz")
Check("precondition: a second main window of the app, with a 'Save Zz' of its own, covers all of it",
    hs && TopAt(ctr.x, ctr.y) = hs && TopAt(sp.x, sp.y) = hs, hs)
FailsQuietly("no position, covered by a second main window of the app holding the SAME name",
    ["click", mainT, "Save Zz", ""], DETAIL_COVERED)
FailsQuietly("with a position, the same name at the spot but in a second main window of the app",
    ["click", mainT, "Save Zz", Rel(mainT, sp.x, sp.y)], DETAIL_COVERED)
hs := ShowSecond("owned", big, "Save Zz")
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Save Zz", ""])
Check("a pop-up of the step's window (owned) with the SAME name at the point: clicked there",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Second", ctr.x, ctr.y), o.r.err " " Last())
NoSecond()
wfPointerGiveUpMs := 1000

TargetStop()
Say("INFO  suite time " (A_TickCount - suiteT0) " ms")
; Clean up BEFORE the verdict line: the runner may end this process as soon
; as it reads that line, before OnExit has removed the fixtures.
Cleanup()
TestEnd()
