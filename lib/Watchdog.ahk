#Requires AutoHotkey v2.0
; #SingleInstance Ignore, NOT Force: the master calls StartWatchdog on
; every start, so Force would replace this process on each restart and
; wipe whatever it was keeping track of. Ignore lets the original keep
; watching; a new one only starts when none is running.
#SingleInstance Ignore
; ============================================================
;  VoiceKit watchdog.
;
;  The master is a single AutoHotkey process holding every
;  always-on hotkey and every snippet. Some things a module can
;  do end that process outright — an unpinned COM vtable call
;  (see lib\Acc.ahk), a bad ComCall offset — with no exception
;  to catch and no dialog to dismiss. Nothing running INSIDE the
;  master can recover from that, so this watches from outside.
;
;  Rule: the master is alive while its heartbeat in
;  logs\master-status.ini stays fresh. A reload is invisible here
;  (the file is only ~1 s stale while the new process takes over),
;  while a crash goes stale and stays stale. If it does, restart
;  through VoiceKitLauncher.ahk, which load-checks first — and wait
;  for that launch while it is still working instead of restarting
;  over it (2026-12-23). Each restart line says why: heartbeat age,
;  uptime, the master's exit code (from a handle held while it was
;  alive), a recent reload, the last runtime error, and what became
;  of the previous launch (WatchdogRestartCause in _Common.ahk).
;
;  If restarting keeps happening, stop trusting the modules: park
;  them all and come up bare. Hotkeys off is bad; a dead layer
;  nobody mentions is worse — that was the original bug.
;
;  Started by VoiceKit.ahk. Only _Common.ahk is included, and it
;  pulls in nothing itself, so no user module can break this file.
; ============================================================
#Include "%A_LineFile%\..\_Common.ahk"

root := RegExReplace(A_ScriptDir, "\\[^\\]+$")   ; parent of \lib

; Heartbeat is written every 5 s; 20 s of silence is well past any
; reload gap but still a quick recovery.
STALE_SECONDS  := 20
POLL_MS        := 3000
GRACE_SECONDS  := 20     ; after a restart, give the new master room to appear
CRASH_WINDOW_S := 120    ; restarts inside this window...
CRASH_LIMIT    := 3      ; ...this many, and the modules lose our trust
; ...and so do this many restarts IN A ROW with no master between them that
; stayed up STABLE_SECONDS (its heartbeat that long after its start; a master
; that never heartbeats, or heartbeats once and dies, never does). Counted on
; disk, not by the clock: a restart cycle also holds the launcher's preflight
; and LAUNCH_SETTLE_S, so with a slow preflight three cycles of a master that
; died before its first heartbeat no longer fitted the window, and it was
; restarted forever (WatchdogRestartPlan).
STABLE_SECONDS := 60
BACKOFF_SECONDS := 600   ; still crashing with nothing left to park: stand back
; A restart's launcher is waited for, not restarted over, while it runs —
; up to this bound, which covers its preflight at its worst: six modules
; parked one at a time, each check bounded at 20 s and retried once at
; 40 s, then a final 20 s check (MasterPreflight) = 380 s.
LAUNCH_WAIT_S   := 400
LAUNCH_SETTLE_S := 30    ; a launcher that started the master: time for its first heartbeat

; What the watchdog holds between polls (memory only: a restarted watchdog
; just knows less, and says "exit code unknown"). A handle on the master
; it last saw heartbeating, so a stale heartbeat can be told apart by the
; process's exit code, and the launch of its own last restart.
masterH := 0, masterPid := 0
wdLaunch := ""           ; {pid, h, tick} until a heartbeat arrives

SetTimer(Watch, POLL_MS)     ; a live timer keeps the script persistent

Watch() {
    global root, POLL_MS, GRACE_SECONDS
    static lastTick := 0
    ; The decision itself is WatchdogDecide in _Common.ahk (pure, so the
    ; self-test can drive it); this only gathers the facts and acts.
    tickNow := A_TickCount
    fresh := MasterHeartbeatFresh(root)
    if fresh
        WdTrackMaster(root)
    f := {statusExists: FileExist(MasterStatusFile(root)) != "",
          tickNow: tickNow, lastTick: lastTick, pollMs: POLL_MS,
          holdActive: HoldActive(root), heartbeatFresh: fresh,
          cleanExit: MasterExitedCleanly(root),
          launchWait: WatchdogLaunchWait(WdLaunchFacts())}
    prevTick := lastTick
    lastTick := tickNow
    switch WatchdogDecide(f) {
        case "resumed":
            ; Woke from sleep: the master's own heartbeat is just as overdue
            ; as this poll was. Give it the grace period to land — quietly;
            ; a line per wake would bury real crashes in errors.log. A longer
            ; hold already running (the crash-loop back-off) is kept whole.
            SetHold(root, GRACE_SECONDS)
            WdLaunchSkipSleep(tickNow, prevTick)   ; a launch's age counts time awake only
        case "alive":
            WdForgetLaunch()        ; the restart worked: nothing left to wait for
            WdNoteStable()
        case "standdown":
            ; The user closed it on purpose — stand down and let go.
            WatchdogLog(root, "master exited cleanly — watchdog stopping")
            ExitApp(0)
        case "restart":
            RestartMaster()
    }
}

; The master is alive while its heartbeat is recent. Deliberately the ONLY
; liveness test: a PID check would misfire on every reload, because
; #SingleInstance Force kills the old process each time.
MasterHeartbeatFresh(root) {
    global STALE_SECONDS
    hb := ""
    try hb := IniRead(MasterStatusFile(root), "Master", "heartbeat", "")
    if (hb = "")
        return false
    age := 0
    try age := DateDiff(A_Now, hb, "Seconds")
    catch
        return false            ; unreadable stamp — treat as not alive
    return age <= STALE_SECONDS
}

MasterExitedCleanly(root) {
    v := "0"
    try v := IniRead(MasterStatusFile(root), "Master", "clean_exit", "0")
    return v = "1"
}

; ---- restart bookkeeping ------------------------------------------------
; Kept on disk, not in memory. This process can itself be restarted (or
; killed), and an in-memory counter then resets on every crash and never
; reaches the limit — measured: the log read "1 restart in the last 120s"
; three consecutive crashes running, and safe mode never fired.

HoldActive(root) {
    heldTo := ""            ; not "until" — that's a reserved word in AHK v2
    try heldTo := IniRead(MasterStatusFile(root), "Watchdog", "hold_until", "")
    if (heldTo = "")
        return false
    try return DateDiff(heldTo, A_Now, "Seconds") > 0
    return false
}

; Extends a running hold, never shortens it (WatchdogHoldUntil) — a resume
; during the crash-loop back-off must not cut the back-off to the grace.
SetHold(root, seconds) {
    existing := ""
    try existing := IniRead(MasterStatusFile(root), "Watchdog", "hold_until", "")
    try IniWrite(WatchdogHoldUntil(existing, A_Now, seconds), MasterStatusFile(root),
        "Watchdog", "hold_until")
}

; The raw restart-stamp list as saved (WatchdogRestartPlan prunes it).
RestartStampsRaw(root) {
    raw := ""
    try raw := IniRead(MasterStatusFile(root), "Watchdog", "restarts", "")
    return raw
}

SaveRestartStamps(root, stamps) {
    try IniWrite(JoinList(stamps, ","), MasterStatusFile(root), "Watchdog", "restarts")
}

; The count of restarts in a row with no master between them that stayed up
; (raw, as saved: WatchdogRestartPlan reads "" or junk as 0).
EarlyRestartsRaw(root) {
    raw := ""
    try raw := IniRead(MasterStatusFile(root), "Watchdog", "early_restarts", "")
    return raw
}

SaveEarlyRestarts(root, n) {
    try IniWrite(n, MasterStatusFile(root), "Watchdog", "early_restarts")
}

; Called on every poll that sees a fresh heartbeat: once the master has
; stayed up STABLE_SECONDS, the restarts before it were not in a row.
WdNoteStable() {
    global root, STABLE_SECONDS
    n := EarlyRestartsRaw(root)
    if (n = "" || n = "0")
        return
    st := Map()
    for k in ["heartbeat", "started"] {
        st[k] := ""
        try st[k] := IniRead(MasterStatusFile(root), "Master", k, "")
    }
    if WatchdogStableUp(st["heartbeat"], st["started"], STABLE_SECONDS)
        SaveEarlyRestarts(root, 0)
}

RestartMaster() {
    global root, CRASH_WINDOW_S, CRASH_LIMIT, GRACE_SECONDS, BACKOFF_SECONDS, STABLE_SECONDS
    ; Why, gathered before anything changes (WatchdogRestartCause decides
    ; the wording; this only collects the facts).
    why := WdRestartCause()
    WdForgetLaunch()
    plan := WatchdogRestartPlan(RestartStampsRaw(root), A_Now, CRASH_WINDOW_S, CRASH_LIMIT,
        EarlyRestartsRaw(root))
    stamps := plan.stamps
    SaveRestartStamps(root, stamps)
    SaveEarlyRestarts(root, plan.early)
    if ((early := WatchdogEarlyNote(plan.early, STABLE_SECONDS)) != "")
        why .= "; " early

    if plan.crashLoop {
        SaveRestartStamps(root, [])
        SaveEarlyRestarts(root, 0)
        if !EnterSafeMode() {
            ; Nothing left to turn off and it is STILL dying — the fault is
            ; in VoiceKit itself, not a module. Restarting on a loop would
            ; just churn, so back off and leave a note.
            WatchdogLog(root, "crash loop with no modules left to park — backing off for "
                . (BACKOFF_SECONDS // 60) " minutes. See logs\errors.log. Why: " why)
            SetHold(root, BACKOFF_SECONDS)
            return
        }
    }
    launcher := root "\VoiceKitLauncher.ahk"
    target := FileExist(launcher) ? launcher : root "\VoiceKit.ahk"
    pid := 0
    try RunAhk(target, &pid)
    catch as e {
        WatchdogLog(root, "couldn't restart the master: " e.Message ". Why it was restarted: " why)
        return
    }
    WdTrackLaunch(pid)
    WatchdogLog(root, "master was gone — restarted it (" stamps.Length
        . " restart(s) inside the crash window). Why: " why)
    SetHold(root, GRACE_SECONDS)
}

; ---- facts for the restart line and the launch wait ---------------------

; The facts WatchdogRestartCause words, read now.
WdRestartCause() {
    global root
    st := Map()
    for k in ["pid", "heartbeat", "started", "reload_at", "last_error_at"] {
        st[k] := ""
        try st[k] := IniRead(MasterStatusFile(root), "Master", k, "")
    }
    return WatchdogRestartCause({now: A_Now, heartbeat: st["heartbeat"], started: st["started"],
        reloadAt: st["reload_at"], lastErrorAt: st["last_error_at"],
        exitCode: WdMasterExitCode(st["pid"]), launchNote: WatchdogLaunchNote(WdLaunchFacts())})
}

; A handle (SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION — it keeps the
; exit code readable after the process ends) on pid, only while pid runs
; an AutoHotkey exe; 0 otherwise.
WdOpenAhk(pid) {
    if !IsInteger(pid) || pid <= 0
        return 0
    h := DllCall("OpenProcess", "uint", 0x101000, "int", 0, "uint", pid, "ptr")
    if !h
        return 0
    buf := Buffer(2048, 0), n := 1024
    if DllCall("QueryFullProcessImageNameW", "ptr", h, "uint", 0, "ptr", buf, "uint*", &n)
        && RegExMatch(StrGet(buf), "i)\\AutoHotkey[^\\]*\.exe$")
        return h
    DllCall("CloseHandle", "ptr", h)
    return 0
}

; Called while the heartbeat is fresh: hold a handle on the master the
; status file names, re-opened when that pid changes (every reload).
WdTrackMaster(root) {
    global masterH, masterPid
    pid := 0
    try pid := Integer(IniRead(MasterStatusFile(root), "Master", "pid", "0"))
    if (masterH && pid = masterPid)
        return
    if masterH
        DllCall("CloseHandle", "ptr", masterH)
    masterH := WdOpenAhk(pid), masterPid := masterH ? pid : 0
}

; The exit code of the master the status file names, as WatchdogHandleExitCode
; reads it: from the handle held while it heartbeat ("running" = it has not
; ended), else "" (unknown) — except that a process found running now under
; that pid still reads "running".
WdMasterExitCode(filePid) {
    global masterH, masterPid
    pid := 0
    try pid := Integer(filePid)
    if (masterH && pid = masterPid)
        return WatchdogHandleExitCode(masterH)
    if !(h := WdOpenAhk(pid))
        return ""
    code := WatchdogHandleExitCode(h)
    DllCall("CloseHandle", "ptr", h)
    return code = "running" ? code : ""
}

WdTrackLaunch(pid) {
    global wdLaunch
    h := pid ? DllCall("OpenProcess", "uint", 0x101000, "int", 0, "uint", pid, "ptr") : 0
    wdLaunch := {pid: pid, h: h, tick: A_TickCount}
}

; On a resume: the time the machine slept doesn't count toward the launch's
; age (a launcher suspended mid-preflight is not "still running after 7 min").
WdLaunchSkipSleep(tickNow, prevTick) {
    global wdLaunch, POLL_MS
    if IsObject(wdLaunch)
        wdLaunch.tick := WatchdogLaunchTick(wdLaunch.tick, tickNow, prevTick, POLL_MS)
}

WdForgetLaunch() {
    global wdLaunch
    if IsObject(wdLaunch) && wdLaunch.h
        DllCall("CloseHandle", "ptr", wdLaunch.h)
    wdLaunch := ""
}

; The launch facts WatchdogLaunchWait / WatchdogLaunchNote decide on.
WdLaunchFacts() {
    global wdLaunch, LAUNCH_WAIT_S, LAUNCH_SETTLE_S
    l := {pending: false, pid: 0, running: false, ageS: 0, exitCode: "", endedAgeS: "",
          maxS: LAUNCH_WAIT_S, settleS: LAUNCH_SETTLE_S}
    if !IsObject(wdLaunch)
        return l
    l.pending := true, l.pid := wdLaunch.pid
    l.ageS := (A_TickCount - wdLaunch.tick) // 1000
    if !wdLaunch.h {
        l.running := wdLaunch.pid && ProcessExist(wdLaunch.pid)   ; no handle: by pid, at worst
        return l
    }
    l.running := DllCall("WaitForSingleObject", "ptr", wdLaunch.h, "uint", 0, "uint") = 258   ; WAIT_TIMEOUT
    if !l.running {
        rc := 0
        if DllCall("GetExitCodeProcess", "ptr", wdLaunch.h, "uint*", &rc)
            l.exitCode := rc
        ; GetProcessTimes' exit time against now, both FILETIMEs (100 ns).
        times := Buffer(32, 0), nowFt := 0
        if DllCall("GetProcessTimes", "ptr", wdLaunch.h, "ptr", times, "ptr", times.Ptr + 8,
                "ptr", times.Ptr + 16, "ptr", times.Ptr + 24) {
            DllCall("GetSystemTimeAsFileTime", "int64*", &nowFt)
            l.endedAgeS := Max(0, (nowFt - NumGet(times, 8, "int64")) // 10000000)
        }
    }
    return l
}

; Repeated crashes mean one of the modules is killing the process. We
; can't tell which — a hard crash leaves no stack — so park them all,
; drop a flag the master reports at startup, and come up bare.
; Returns false when there was nothing left to park.
EnterSafeMode() {
    global root
    mods := IndexModules(root)
    if !mods.active.Length
        return false
    stamp := FormatTime(A_Now, "yyyy-MM-dd")
    for rel in mods.active
        CommentOutLinesContaining(root "\hotkeys\_index.ahk", "\" rel,
            "safe mode " stamp " — VoiceKit kept crashing with this loaded")
    try FileAppend("safe mode entered " FormatTime(A_Now, "yyyy-MM-dd HH:mm:ss") "`n",
        SafeModeFlag(root), "UTF-8")
    WatchdogLog(root, "SAFE MODE — parked " mods.active.Length
        . " module(s) after repeated crashes")
    try TrayTip("VoiceKit kept crashing, so it restarted with all hotkey modules turned off."
        . "`nTurn them back on one at a time in hotkeys\_index.ahk.", "VoiceKit", "Icon!")
    return true
}

; errors.log through the one writer (never throws). The line's script
; column reads "Watchdog.ahk", so read_log("errors", filter="watchdog")
; still finds every one of these.
WatchdogLog(root, msg) {
    ErrorLogAppend(msg, root)
}
