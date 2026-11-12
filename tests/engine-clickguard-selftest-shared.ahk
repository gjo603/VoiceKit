#Requires AutoHotkey v2.0
; Shared by engine-clickguard-selftest.ahk and engine-clickguard2-selftest.ahk
; (one suite split in two so each part stays well inside the runner's 120 s
; limit): the fixture folder, the shortened time limits, the expected
; sentences, the target process and the helpers both parts use. Included
; right after TestBegin; not a suite of its own (the runner runs only
; *-selftest.ahk files).
; Both parts drive the same target, which publishes to
; engine-clickguard-selftest.state and closes on engine-clickguard-selftest.stop.
testName := "engine-clickguard-selftest"
suiteT0 := A_TickCount
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-clickguard-selftest-" myPid
try DirDelete(fx, true)
DirCreate(fx)
wfLogFolder := fx "\logs"
wfTrayOff := true
wfClickJitterPx := 0
wfPointerFindMs := 400
wfPointerGiveUpMs := 1000
coverPid := 0
tpid := 0
OnExit(Cleanup)
Cleanup(*) {            ; returns 0: a non-zero OnExit return would veto the exit
    global coverPid, fx
    StopCover()
    TargetGone()
    try FileDelete(A_ScriptDir "\engine-clickguard-selftest.order")
    try FileDelete(A_ScriptDir "\engine-clickguard-selftest.order.tmp")
    try DirDelete(fx, true)
    return 0
}

DETAIL := "Something else is at the spot where this was recorded. If you want whatever is at that "
    . "spot, edit the step and clear the name. If you want this exact thing, record the click "
    . "again while it is on the screen."
DETAIL_COVERED := "It is on the screen, but another window is in front of it. Move or close "
    . "that window, then run the workflow again."
DETAIL_OFF := "It is in that window, but off the edge of the screen. Move the window so all "
    . "of it is on the screen, then run the workflow again."
NOTE_SAME := "Used the recorded position (same name)"
Gone(nm) => "Couldn't find anything named `"" nm "`" in that window."

; ---------- the target ------------------------------------------------------
; The target's state and stop files are shared by both parts: a part run
; right after the other would otherwise read the last part's state file (a
; dead target's window handles and press count) until the new target
; publishes its own. Gone before the target starts, and again once it has
; ended (TargetGone, from Cleanup).
ForgetTargetFiles() {
    global testName
    try FileDelete(A_ScriptDir "\" testName ".state")
    try FileDelete(A_ScriptDir "\" testName ".stop")
}
TargetGone() {
    global tpid
    if (IsSet(tpid) && tpid && ProcessExist(tpid)) {
        TargetStop()
        ProcessWaitClose(tpid, 5)
    }
    ForgetTargetFiles()
}
ForgetTargetFiles()
if !TargetLaunch("engine-clickguard-selftest-target.ahk", "VKGuardMain_ZZ", &tpid, 15, 300)
    TestEnd()
TargetState("downs", "0", 10000)
mainT := "VKGuardMain_ZZ ahk_pid " tpid
hwndM := WinExist(mainT)
hwndT := WinExist("VKGuardTree_ZZ ahk_pid " tpid)
hwndZ := WinExist("Zebra Holdings ahk_pid " tpid)
Check("the target's windows are up", hwndM && hwndT && hwndZ && TargetState("h_Save") != "",
    hwndM " " hwndT " " hwndZ)

Downs() => Integer(TargetState("downs"))
Hw(nm) => Integer(TargetState("h_" nm))
CRect(nm) {
    WinGetPos(&x, &y, &w, &h, "ahk_id " Hw(nm))
    return {x: x, y: y, w: w, h: h}
}
Mid(r) => {x: r.x + r.w // 2, y: r.y + r.h // 2}
Rel(win, x, y) {
    WinGetPos(&wx, &wy, , , win)
    return (x - wx) "," (y - wy)
}
Run1(st) {
    t0 := A_TickCount
    r := WfPointerStep(st)
    return {r: r, ms: A_TickCount - t0}
}
Notes(r) {
    s := ""
    for nt in r.notes
        s .= (A_Index > 1 ? " | " : "") nt
    return s
}
DownsNow(want, timeoutMs := 2000) => Integer(TargetState("downs", String(want), timeoutMs))
DownsAfterQuiet() {
    Sleep(350)
    return Downs()
}
Last() => TargetState("last")
Spot(nm, x, y, kind := "L") => nm "@" x "," y "," kind
TopAt(px, py) => DllCall("GetAncestor", "ptr", DllCall("WindowFromPoint", "int64", (py << 32) | (px & 0xFFFFFFFF), "ptr"), "uint", 2, "ptr")
; A tree item's screen rect (UIA: MSAA lists the items flat, UIA nests them).
ItemRect(nm) {
    global hwndT
    el := UiaFind(hwndT, nm, 2000)
    return el ? UiaRect(el) : ""
}
; A step that must FAIL with the fixed reason and click nothing anywhere.
FailsQuietly(label, st, wantDetail) {
    d0 := DownsAfterQuiet()
    o := Run1(st)
    want := st[1] = "hover" ? "Couldn't find anything named `"" st[3] "`" to hover over in that window." : Gone(st[3])
    Check(label ": FAILS with the fixed reason", o.r.err == want, o.r.err " (" o.ms " ms)")
    Check("...with the local line", o.r.detail == wantDetail, o.r.detail)
    Check("...and nothing was clicked anywhere", DownsAfterQuiet() = d0, (Downs() - d0) " presses, last " Last())
    return o
}

; A cover window of a third process, and its press count. The target's main
; window is always-on-top too, and each step activates it (WfPointerStep's
; WinActivate): an activation that wins lifts it over the cover until the
; cover's own re-raise comes round, and a step that looks in that gap finds
; nothing in front. While a cover is up the main window is an ordinary one,
; so the cover stays in front of it whatever the timing.
StartCover(x, y, w, h) {
    global coverPid, mainT
    Run('"' A_AhkPath '" "' A_ScriptDir '\engine-clickspot-selftest-cover-target.ahk" ' x " " y " " w " " h, , , &coverPid)
    hc := WinWait("VKSpotCover_ZZ ahk_pid " coverPid, , 10)
    try WinSetAlwaysOnTop(0, mainT)
    Sleep(500)
    return hc
}
StopCover() {
    global coverPid, mainT
    if coverPid {
        try FileAppend("stop", A_ScriptDir "\engine-clickspot-cover.stop", "UTF-8")
        ProcessWaitClose(coverPid, 5)
        if ProcessExist(coverPid)
            ProcessClose(coverPid)
        try WinSetAlwaysOnTop(1, mainT)
    }
    coverPid := 0
    try FileDelete(A_ScriptDir "\engine-clickspot-cover.state")
    try FileDelete(A_ScriptDir "\engine-clickspot-cover.stop")
}
CoverDowns() {                  ; retries across the target's delete + rewrite gap
    loop 20 {
        txt := ""
        try txt := FileRead(A_ScriptDir "\engine-clickspot-cover.state", "UTF-8")
        if RegExMatch(txt, "m)^downs=(\d+)", &m)
            return Integer(m[1])
        Sleep(50)
    }
    return -1
}
; A cover window of THIS process (a Stop bar): its presses, kept on top.
OwnClick(*) {
    global ownClicks
    ownClicks += 1
}
OwnRaise() {
    global own
    try DllCall("SetWindowPos", "ptr", own.Hwnd, "ptr", -1, "int", 0, "int", 0, "int", 0, "int", 0, "uint", 0x13)
}
