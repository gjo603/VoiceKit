#Requires AutoHotkey v2.0
; Shared by engine-clickspot-selftest.ahk and engine-clickspot2-selftest.ahk
; (one suite split in two so each part stays well inside the runner's 120 s
; limit): the fixture folder, the shortened time limits, the expected
; sentences, the target process and the helpers both parts use. Included
; right after TestBegin; not a suite of its own (the runner runs only
; *-selftest.ahk files).
; Both parts drive the same target, which publishes to
; engine-clickspot-selftest.state and closes on engine-clickspot-selftest.stop.
testName := "engine-clickspot-selftest"
suiteT0 := A_TickCount
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-clickspot-selftest-" myPid
try DirDelete(fx, true)
DirCreate(fx)
wfLogFolder := fx "\logs"
wfTrayOff := true
wfClickJitterPx := 0
wfPointerFindMs := 400
wfPointerGiveUpMs := 1000
coverPid := 0
ownCover := ""
tpid := 0
OnExit(Cleanup)
Cleanup(*) {            ; returns 0: a non-zero OnExit return would veto the exit
    global coverPid, fx
    if (coverPid && ProcessExist(coverPid))
        ProcessClose(coverPid)
    TargetGone()
    try FileDelete(A_ScriptDir "\engine-clickspot-cover.state")
    try FileDelete(A_ScriptDir "\engine-clickspot-cover.stop")
    try DirDelete(fx, true)
    return 0
}

DETAIL := "Something else is at the spot where this was recorded. If you want whatever is at that "
    . "spot, edit the step and clear the name. If you want this exact thing, record the click "
    . "again while it is on the screen."
NOTE_SAME := "Used the recorded position (same name)"
NOTE_NEAR := "Several things have that name - used the one nearest to where it was recorded"
Gone(nm) => "Couldn't find anything named `"" nm "`" in that window."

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
if !(hwndM := TargetLaunch("engine-clickspot-selftest-target.ahk", "VKSpotMain_ZZ", &tpid, 15, 300))
    TestEnd()
; The state file appears only once the target has built every window
; (the 6500-row list takes a moment).
TargetState("downs", "0", 20000)
mainT := "VKSpotMain_ZZ ahk_pid " tpid
deepT := "VKSpotDeep_ZZ ahk_pid " tpid
hwndD := WinExist(deepT)
hwndL := WinExist("VKSpotList_ZZ ahk_pid " tpid)
Check("the target's windows are up", hwndM && hwndD && hwndL && TargetState("h_TwinA") != "",
    "main=" hwndM " deep=" hwndD " list=" hwndL)

; ---- helpers -------------------------------------------------------------
Downs() => Integer(TargetState("downs"))
Hw(nm) => Integer(TargetState("h_" nm))
; A control's screen rect {x, y, w, h}.
CRect(nm) {
    WinGetPos(&x, &y, &w, &h, "ahk_id " Hw(nm))
    return {x: x, y: y, w: w, h: h}
}
Mid(r) => {x: r.x + r.w // 2, y: r.y + r.h // 2}
; A screen point as the recorder stores it: relative to the window's top-left.
Rel(win, x, y) {
    WinGetPos(&wx, &wy, , , win)
    return (x - wx) "," (y - wy)
}
; Run one pointer step; {r, ms}.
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
; Wait for the press count to reach want (the state file is a 250 ms
; snapshot); returns the count seen.
DownsNow(want, timeoutMs := 2000) => Integer(TargetState("downs", String(want), timeoutMs))
; The press count once the last press has had time to reach the state file
; (a 250 ms snapshot): the baseline before a step, and the check after a step
; that must NOT press anything.
DownsAfterQuiet() {
    Sleep(350)
    return Downs()
}
Last() => TargetState("last")
Spot(nm, x, y, kind := "L") => nm "@" x "," y "," kind

; The top-level window at a screen point.
TopAt(px, py) => DllCall("GetAncestor", "ptr", DllCall("WindowFromPoint", "int64", (py << 32) | (px & 0xFFFFFFFF), "ptr"), "uint", 2, "ptr")
; The cover window's press count.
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
