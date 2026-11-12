#Requires AutoHotkey v2.0
#SingleInstance Off
; Self-test for the pointer steps' click rule (lib\Workflow.ahk
; WfPointerStep / WfFindElementNear / WfSpotHasName, lib\Acc.ahk
; AccNodesNear / AccParent), part 1 of 2:
;
;   a named click acts on the thing with that name, at the spot it was
;   recorded at when that spot is still inside it; and when the name can't
;   be found it stops and says so -- it never clicks a spot nobody checked.
;
; Drives a SEPARATE process (engine-clickspot-selftest-target.ahk) that
; reports where every press landed and counts every press on its windows,
; plus a cover window of a third process (engine-clickspot-selftest-cover-
; target.ahk) and one of this process. Covered here: AccNodesNear's walk
; limits and AccParent, same-named elements (both trees, UIA only, and MSAA
; elsewhere vs UIA at the spot), a large element, a moved element, a missing
; name with something else at the spot (another control, a client row,
; another program's window, a window of this process), the same name under
; the spot, and a name that appears late. Part 2
; (engine-clickspot2-selftest.ahk) covers the unchanged paths, hover, Stop,
; the record and the log, the dry run and the real time limits. The setup
; and helpers are in engine-clickspot-selftest-shared.ahk.
;
; The time limits are shortened for speed (wfPointerFindMs /
; wfPointerGiveUpMs).
; Writes PASS/FAIL to engine-clickspot-selftest.result.
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("engine-clickspot-selftest")
#Include "%A_ScriptDir%\engine-clickspot-selftest-shared.ahk"

; ---------- 0. preconditions ------------------------------------------------
Say("about to: preconditions")
Check("precondition: MSAA's walk can't see the deep twins",
    AccFindOnce(hwndD, "Deep Twin Zz", A_TickCount + 1500) = "")
Check("precondition: UIA sees both deep twins", UiaFindAll(hwndD, "Deep Twin Zz", 2000).Length = 2)
mixAcc := AccFindOnce(hwndD, "Mixed Zz", A_TickCount + 1500)
rMs := CRect("MixedShallow")
Check("precondition: MSAA's only Mixed Zz is the shallow one",
    IsObject(mixAcc) && mixAcc.x = rMs.x && mixAcc.y = rMs.y)
rPop := CRect("Popup")
pPop := Mid(rPop)
Check("precondition: the popup is not in the main window's trees",
    WfFindElementNear(mainT, "Popup Item Zz", pPop.x, pPop.y, 0) = "")
top := DllCall("GetAncestor", "ptr", DllCall("WindowFromPoint", "int64", (pPop.y << 32) | (pPop.x & 0xFFFFFFFF), "ptr"), "uint", 2, "ptr")
Check("precondition: the popup is on top at its spot", top = WinExist("VKSpotPopup_ZZ ahk_pid " tpid), top)

; ---------- 1. AccNodesNear / AccParent -------------------------------------
Say("about to: AccNodesNear walk limits")
cut := UiaFindAll(hwndL, "Cut Zz", 2000)
rows := []
for e in cut {                  ; a row answers twice (the item and its text cell): one per row
    if !IsObject(rr := UiaRect(e))
        continue
    dup := false
    for q in rows
        dup := dup || Abs(q.y - rr.y) < 4
    if !dup
        rows.Push(rr)
}
; the visible "Cut Zz" rows, lowest (the last row) first
loop rows.Length - 1 {
    k := 1
    while (k < rows.Length) {
        if (rows[k].y < rows[k + 1].y) {
            tmp := rows[k], rows[k] := rows[k + 1], rows[k + 1] := tmp
        }
        k += 1
    }
}
Check("precondition: the last three rows are on screen", rows.Length >= 3, rows.Length " rects")
t0 := A_TickCount
all := AccNodesNear(hwndL, "Cut Zz", A_TickCount + 20000, -50000, -50000)
fullMs := A_TickCount - t0
Check("a walk cut by the 6000-node limit still returns what it found",
    all.Length = 3, all.Length " found in " fullMs " ms (the 4th Cut Zz, row 1, lies past the limit)")
okLoc := true
for nd in all
    okLoc := okLoc && IsObject(nd.loc)
Check("...each with its rect", okLoc)
Check("...and maxItems caps the list", AccNodesNear(hwndL, "Cut Zz", A_TickCount + 20000, -50000, -50000, 2).Length = 2)
t0 := A_TickCount
AccNodesNear(hwndL, "Cut Zz", A_TickCount + 50, -50000, -50000)
cutMs := A_TickCount - t0
Check("...and the deadline cuts the walk short", cutMs < 200, cutMs " ms with a 50 ms deadline (full walk " fullMs " ms)")
if (rows.Length >= 3) {
    p := Mid(rows[1])
    t0 := A_TickCount
    one := AccNodesNear(hwndL, "Cut Zz", A_TickCount + 20000, p.x, p.y)
    oneMs := A_TickCount - t0
    Check("a match containing the point ends the walk at once",
        one.Length = 1 && WfRectHas(one[1].loc, p.x, p.y), one.Length " in " oneMs " ms (full walk " fullMs " ms)")
    p := Mid(rows[2])
    two := AccNodesNear(hwndL, "Cut Zz", A_TickCount + 20000, p.x, p.y)
    Check("...after the matches met before it, the containing one last",
        two.Length = 2 && WfRectHas(two[2].loc, p.x, p.y) && !WfRectHas(two[1].loc, p.x, p.y), two.Length)
}
Say("about to: AccParent")
smith := UiaFind(hwndM, "Smith, J", 2000)
rSmith := smith ? UiaRect(smith) : ""
Check("precondition: the client row has a rect", IsObject(rSmith))
pSmith := IsObject(rSmith) ? {x: rSmith.x + 30, y: rSmith.y + rSmith.h // 2} : {x: 0, y: 0}
ap := AccFromPoint(pSmith.x, pSmith.y)
Check("precondition: MSAA at the row is a simple child named Smith, J",
    IsObject(ap) && ap.child != 0 && AccName(ap.acc, ap.child) = "Smith, J",
    IsObject(ap) ? ap.child " " AccName(ap.acc, ap.child) : "none")
par := AccParent(ap)
Check("AccParent of a simple child is its holder with child 0",
    IsObject(par) && par.child = 0 && ComObjValue(par.acc) = ComObjValue(ap.acc) && AccRole(par.acc) = 0x21,
    IsObject(par) ? par.child " role " AccRole(par.acc) : "none")
p2 := AccParent(par)
Check("...and of an object, its accParent (the list's window object)",
    IsObject(p2) && AccRole(p2.acc) = 0x09 && AccWindowOf(p2.acc) = Hw("List"),
    IsObject(p2) ? AccRole(p2.acc) " " AccWindowOf(p2.acc) : "none")
nd := p2, hops := 0
while (IsObject(nd) && hops < 15)
    nd := AccParent(nd), hops += 1
Check("...ending in empty at the top of the tree", !IsObject(nd) && nd = "", hops " hops")
Check("AccParent of nothing is empty", AccParent("") = "")

; ---------- 2. two same-named buttons, both trees ---------------------------
Say("about to: twins (both trees)")
rA := CRect("TwinA"), rB := CRect("TwinB")
d0 := DownsAfterQuiet()
x := rA.x + 30, y := rA.y + 12
o := Run1(["click", mainT, "Twin Zz", Rel(mainT, x, y)])
Check("twins: the one at the recorded spot is clicked, at the spot",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("TwinA", x, y), o.r.err " " Last())
Check("...with no note", o.r.notes.Length = 0, Notes(o.r))
foundAtSpotMs := o.ms
x := rB.x + 100, y := rB.y + 30
o := Run1(["click", mainT, "Twin Zz", Rel(mainT, x, y)])
Check("twins: the other one when the spot is on it",
    o.r.err = "" && DownsNow(d0 + 2) = d0 + 2 && Last() = Spot("TwinB", x, y) && o.r.notes.Length = 0,
    o.r.err " " Last() " " Notes(o.r))
x := rB.x + 30, y := rB.y - 25           ; outside both, nearer B
o := Run1(["click", mainT, "Twin Zz", Rel(mainT, x, y)])
c := Mid(rB)
Check("twins: spot on neither -> the nearer one, at its centre",
    o.r.err = "" && DownsNow(d0 + 3) = d0 + 3 && Last() = Spot("TwinB", c.x, c.y), o.r.err " " Last())
Check("...and only then the nearest note", Notes(o.r) == NOTE_NEAR, Notes(o.r))
foundAwayMs := o.ms
Say("INFO  found click, match at the spot: " foundAtSpotMs " ms; nearest of two, away from the spot: " foundAwayMs " ms (both include the 400 ms settle and 150 ms beat)")

; ---------- 3. two same-named buttons only UIA can see ----------------------
Say("about to: twins (UIA only)")
rA := CRect("DeepTwinA"), rB := CRect("DeepTwinB")
d0 := DownsAfterQuiet()
x := rB.x + 20, y := rB.y + 10
o := Run1(["click", deepT, "Deep Twin Zz", Rel(deepT, x, y)])
Check("UIA-only twins: the one at the spot, at the spot",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("DeepTwinB", x, y) && o.r.notes.Length = 0,
    o.r.err " " Last() " " Notes(o.r))
x := rA.x + 120, y := rA.y + 5
o := Run1(["click", deepT, "Deep Twin Zz", Rel(deepT, x, y)])
Check("UIA-only twins: the other one when the spot is on it",
    o.r.err = "" && DownsNow(d0 + 2) = d0 + 2 && Last() = Spot("DeepTwinA", x, y) && o.r.notes.Length = 0,
    o.r.err " " Last() " " Notes(o.r))
x := rB.x + 20, y := rB.y - 20           ; outside both, nearer B
o := Run1(["click", deepT, "Deep Twin Zz", Rel(deepT, x, y)])
c := Mid(rB)
Check("UIA-only twins: spot on neither -> the nearer one, at its centre, with the note",
    o.r.err = "" && DownsNow(d0 + 3) = d0 + 3 && Last() = Spot("DeepTwinB", c.x, c.y) && Notes(o.r) == NOTE_NEAR,
    o.r.err " " Last() " " Notes(o.r))

; ---------- 4. MSAA's match elsewhere, UIA's at the spot ---------------------
Say("about to: mixed trees")
rMd := CRect("MixedDeep")
d0 := DownsAfterQuiet()
x := rMd.x + 40, y := rMd.y + 15
o := Run1(["click", deepT, "Mixed Zz", Rel(deepT, x, y)])
Check("an MSAA match away from the spot loses to a UIA-only match at it",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("MixedDeep", x, y) && o.r.notes.Length = 0,
    o.r.err " " Last() " " Notes(o.r))
; A browser window's round in the long wait (a single round: deadline 0)
; still gives MSAA its full walk: with the spot on neither "Mixed Zz" but
; nearer the deep one, MSAA's shallow match is the answer (MSAA's matches
; come first). A walk cut at once would leave only UIA's, and the nearer,
; deep one would win.
x := rMd.x + 40, y := rMd.y - 4
wr := WfNearRound(hwndD, "Mixed Zz", x, y, true, 0)
Check("a browser round in the long wait gets its full MSAA turn",
    IsObject(wr) && !wr.at && wr.loc.x = rMs.x && wr.loc.y = rMs.y,
    IsObject(wr) ? wr.loc.x "," wr.loc.y " (shallow " rMs.x "," rMs.y ", deep " rMd.x "," rMd.y ")" : "none")

; ---------- 5. a large element, and the element moved ------------------------
Say("about to: large element")
rBig := CRect("Big")
d0 := DownsAfterQuiet()
x := rBig.x + 15, y := rBig.y + 12
o := Run1(["click", mainT, "Big Pad Zz", Rel(mainT, x, y)])
Check("a large element is clicked at the recorded spot, not its middle",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Big", x, y), o.r.err " " Last())
x := rBig.x, y := rBig.y + 50            ; on its very edge
o := Run1(["click", mainT, "Big Pad Zz", Rel(mainT, x, y)])
Check("...a spot on its edge is pulled 2 px inside",
    o.r.err = "" && DownsNow(d0 + 2) = d0 + 2 && Last() = Spot("Big", rBig.x + 2, y), o.r.err " " Last())
wfClickJitterPx := 3
x := rBig.x + 60, y := rBig.y + 40
o := Run1(["click", mainT, "Big Pad Zz", Rel(mainT, x, y)])
DownsNow(d0 + 3)
lx := 0, ly := 0
if RegExMatch(Last(), "^Big@(-?\d+),(-?\d+),L$", &m)
    lx := Integer(m[1]), ly := Integer(m[2])
Check("...with jitter on, within 3 px of the spot",
    o.r.err = "" && Abs(lx - x) <= 3 && Abs(ly - y) <= 3, Last() " vs " x "," y)
wfClickJitterPx := 0
; Move it away from the recorded spot: then its centre, as before.
ControlMove(320, 130, 160, 100, Hw("Big"))     ; client coordinates
Sleep(200)
rMoved := CRect("Big")
x := rBig.x + 15, y := rBig.y + 12
Check("precondition: the moved element no longer holds the spot", !WfRectHas(rMoved, x, y))
o := Run1(["click", mainT, "Big Pad Zz", Rel(mainT, x, y)])
c := Mid(rMoved)
Check("an element that moved off the spot is clicked at its centre",
    o.r.err = "" && DownsNow(d0 + 4) = d0 + 4 && Last() = Spot("Big", c.x, c.y) && o.r.notes.Length = 0,
    o.r.err " " Last() " " Notes(o.r))
ControlMove(200, 80, 280, 160, Hw("Big"))
Sleep(200)

; ---------- 6. the name is gone: something else at the spot ------------------
Say("about to: name gone, another control at the spot")
rO := CRect("Other")
d0 := DownsAfterQuiet()
x := rO.x + 30, y := rO.y + 15
o := Run1(["click", mainT, "Gone Zz", Rel(mainT, x, y)])
Check("name gone, another control at the spot: the step FAILS with the fixed reason",
    o.r.err == Gone("Gone Zz"), o.r.err)
Check("...the local popup line is the detail", o.r.detail == DETAIL, o.r.detail)
Check("...after the long wait", o.ms >= 400 + wfPointerGiveUpMs - 100 && o.ms < 400 + wfPointerGiveUpMs + 2000, o.ms " ms")
Check("...and nothing was clicked anywhere", DownsAfterQuiet() = d0, Downs() - d0 " presses")
gaveUpMs := o.ms

Say("about to: name gone, a client row at the spot")
d0 := DownsAfterQuiet()
an := AccFromPoint(pSmith.x, pSmith.y)
Check("precondition: a row with another name is under the spot",
    IsObject(an) && AccName(an.acc, an.child) = "Smith, J")
o := Run1(["click", mainT, "Zebra Holdings", Rel(mainT, pSmith.x, pSmith.y)])
Check("name gone, a client row with another name at the spot: FAILS",
    o.r.err == Gone("Zebra Holdings") && o.r.detail == DETAIL, o.r.err)
Check("...nothing clicked", DownsAfterQuiet() = d0, Downs() - d0 " presses")

; ---------- 7. the search misses it, but the same name is under the spot -----
Say("about to: same name under the spot")
d0 := DownsAfterQuiet()
x := rPop.x + 25, y := rPop.y + 10
o := Run1(["click", mainT, "Popup Item Zz", Rel(mainT, x, y)])
Check("the same name under the spot: clicked at the recorded position, exactly",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Popup", x, y), o.r.err " " Last())
Check("...with the same-name note", Notes(o.r) == NOTE_SAME, Notes(o.r))
Check("...right after the first lookup", o.ms < 400 + wfPointerFindMs + 1800, o.ms " ms")
d0 := DownsAfterQuiet()
x := rPop.x + 60, y := rPop.y + 20
o := Run1(["click", mainT, "  popup   ITEM zz ", Rel(mainT, x, y)])
Check("...the name compared ignoring case and runs of spaces",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Popup", x, y) && Notes(o.r) == NOTE_SAME,
    o.r.err " " Last() " " Notes(o.r))
Say("about to: hover, same name under the spot")
x := rPop.x + 100, y := rPop.y + 30
wfClickJitterPx := 5                     ; a hover never jitters
o := Run1(["hover", mainT, "Popup Item Zz", Rel(mainT, x, y)])
wfClickJitterPx := 0
Check("hover: the same name under the spot -> the pointer goes exactly there",
    o.r.err = "" && TargetState("move", "Popup@" x "," y) = "Popup@" x "," y && Notes(o.r) == NOTE_SAME,
    o.r.err " " TargetState("move") " " Notes(o.r))
Check("...and nothing pressed", DownsAfterQuiet() = d0 + 1)

; ---------- 8. a window of another program / of this process over the spot --
Say("about to: another process's window over the spot")
; A blank part of the main window (between "Early Zz" and the popup), so the
; cover is the only thing over the spot. Both covers hold a button named
; "Popup Item Zz" -- the step's own name -- so a missing process check would
; click it.
WinGetClientPos(&mcx, &mcy, , , mainT)
rCov := {x: mcx + 20, y: mcy + 150, w: 140, h: 40}
Run('"' A_AhkPath '" "' A_ScriptDir '\engine-clickspot-selftest-cover-target.ahk" '
    . rCov.x " " rCov.y " " rCov.w " " rCov.h, , , &coverPid)
hc := WinWait("VKSpotCover_ZZ ahk_pid " coverPid, , 10)
WinSetAlwaysOnTop(0, mainT)     ; the cover stays in front of it (see clickspot2's covered dry run)
Sleep(500)
x := rCov.x + 25, y := rCov.y + 10
Check("the cover window is up, over the spot", hc && CoverDowns() = 0 && TopAt(x, y) = hc, hc " " CoverDowns())
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Popup Item Zz", Rel(mainT, x, y)])
Check("another program's window over the spot (holding the same name) is something else: FAILS",
    o.r.err == Gone("Popup Item Zz") && o.r.detail == DETAIL, o.r.err)
Check("...nothing clicked in the target", DownsAfterQuiet() = d0, Downs() - d0 " presses")
Check("...nor in the other program", CoverDowns() = 0, CoverDowns() " presses")
try FileAppend("stop", A_ScriptDir "\engine-clickspot-cover.stop", "UTF-8")
ProcessWaitClose(coverPid, 5)
WinSetAlwaysOnTop(1, mainT)
try FileDelete(A_ScriptDir "\engine-clickspot-cover.state")
try FileDelete(A_ScriptDir "\engine-clickspot-cover.stop")
coverPid := 0

Say("about to: a window of this process over the spot")
ownClicks := 0
ownCover := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKSpotOwnCover_ZZ")
ownCover.MarginX := 0, ownCover.MarginY := 0
ownBtn := ownCover.AddButton("x0 y0 w" rCov.w " h" rCov.h, "Popup Item Zz")
ownBtn.OnEvent("Click", OwnClick)
OwnClick(*) {
    global ownClicks
    ownClicks += 1
}
OwnRaise() {
    global ownCover
    try DllCall("SetWindowPos", "ptr", ownCover.Hwnd, "ptr", -1, "int", 0, "int", 0, "int", 0, "int", 0, "uint", 0x13)
}
ownCover.Show("NoActivate x" rCov.x " y" rCov.y " w" rCov.w " h" rCov.h)
SetTimer(OwnRaise, 50)
Sleep(300)
Check("this process's cover is over the spot", TopAt(x, y) = ownCover.Hwnd)
d0 := DownsAfterQuiet()
o := Run1(["click", mainT, "Popup Item Zz", Rel(mainT, x, y)])
Sleep(600)
Check("a window of this process over the spot (a Stop bar, a note) is something else: FAILS",
    o.r.err == Gone("Popup Item Zz") && o.r.detail == DETAIL, o.r.err)
Check("...nothing clicked in the target", Downs() = d0, Downs() - d0 " presses")
Check("...nor in this process's window", ownClicks = 0, ownClicks " presses")
SetTimer(OwnRaise, 0)
ownCover.Destroy()

; ---------- 9. a name that appears half way through the long wait ----------
Say("about to: late name")
rL := CRect("Late")
hLate := Hw("Late")
d0 := DownsAfterQuiet()
x := rL.x + 20, y := rL.y + 10
wfPointerGiveUpMs := 3000              ; long enough that it appears after the first lookup
SetTimer(() => ControlSetText("Late Zz", hLate), -(400 + wfPointerGiveUpMs // 2))
o := Run1(["click", mainT, "Late Zz", Rel(mainT, x, y)])
Check("a name that appears half way through the long wait is clicked by name, at the spot",
    o.r.err = "" && DownsNow(d0 + 1) = d0 + 1 && Last() = Spot("Late", x, y) && o.r.notes.Length = 0,
    o.r.err " " Last() " " Notes(o.r) " " o.ms " ms")
Check("...after it appeared", o.ms >= 400 + wfPointerGiveUpMs // 2, o.ms " ms")
ControlSetText("Early Zz", hLate)
wfPointerGiveUpMs := 1000

Say("INFO  missing name, shortened limits: " gaveUpMs " ms")

TargetStop()
Say("INFO  suite time " (A_TickCount - suiteT0) " ms")
; Clean up BEFORE the verdict line: the runner may end this process as soon
; as it reads that line, before OnExit has removed the fixtures.
Cleanup()
TestEnd()
