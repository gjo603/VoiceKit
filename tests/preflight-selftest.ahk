#Requires AutoHotkey v2.0
; Self-test for lib\_Common.ahk: the reload-preflight helpers (the machinery
; that keeps one bad module from taking the whole master down) and the body
; status channel the home window reads.
; Fixtures are written under %TEMP% — nothing lands in the repo.
; Writes PASS/FAIL to preflight-selftest.result — never pops a dialog.
#Include "%A_ScriptDir%\..\lib\_Common.ahk"

#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("preflight-selftest")

; ---- fixtures (in %TEMP%, cleaned at the end) -----------------------
dir := A_Temp "\vk-preflight-selftest"
DirCreate(dir)
good := dir "\fx_good.ahk"
bad  := dir "\fx_bad.ahk"
try FileDelete(good)
try FileDelete(bad)
FileAppend("#Requires AutoHotkey v2.0`nx := 1`n", good, "UTF-8")
FileAppend("#Requires AutoHotkey v2.0`nMsgBox(`"unterminated`n", bad, "UTF-8")

; ---- 1. AhkValidate on a good file ----------------------------------
v := AhkValidate(good)
Check("AhkValidate(good).ok", v.ok = true)

; ---- 2. AhkValidate on a broken file: must capture the ERROR TEXT ----
v := AhkValidate(bad)
Check("AhkValidate(bad).ok is false", v.ok = false)
Check("AhkValidate(bad) captured stdout", v.text != "", "text=" SubStr(StrReplace(v.text, "`n", " | "), 1, 90))
Check("error text names the file", InStr(v.text, "fx_bad.ahk") > 0)

; ---- 3. MasterErrorModule picks a hotkeys\ module -------------------
e1 := 'C:\Automations\VoiceKit\hotkeys\Foo.ahk (12) : ==> Missing "}"' "`n     Specifically: blah"
Check("MasterErrorModule finds module", MasterErrorModule(e1) = "hotkeys\Foo.ahk",
    "got=" MasterErrorModule(e1))

; a path with spaces still parses
e2 := 'C:\My Voice Kit\hotkeys\Bar Baz.ahk (3) : ==> Missing ")"'
Check("MasterErrorModule handles spaces", MasterErrorModule(e2) = "hotkeys\Bar Baz.ahk",
    "got=" MasterErrorModule(e2))

; ---- 4. a broken CORE file is NOT parkable --------------------------
e3 := "C:\Automations\VoiceKit\lib\Acc.ahk (40) : ==> Missing `"}`""
Check("MasterErrorModule refuses lib\", MasterErrorModule(e3) = "", "got=" MasterErrorModule(e3))
Check("MasterErrorModule refuses empty", MasterErrorModule("") = "")

; ---- 5. CommentOutLinesContaining ----------------------------------
idx := dir "\fx_index.ahk"
try FileDelete(idx)
FileAppend('#Include "%A_ScriptDir%\hotkeys\Keep.ahk"' "`n"
    . '#Include "%A_ScriptDir%\hotkeys\Foo.ahk"' "`n"
    . '; #Include "%A_ScriptDir%\hotkeys\Already.ahk"' "`n", idx, "UTF-8")

hit := CommentOutLinesContaining(idx, "\hotkeys\Foo.ahk", "quarantined selftest")
txt := FileRead(idx, "UTF-8")
Check("CommentOut reports a hit", hit = true)
Check("target line commented", InStr(txt, '; #Include "%A_ScriptDir%\hotkeys\Foo.ahk"    quarantined') > 0)
Check("untouched line intact", InStr(txt, "`n#Include `"%A_ScriptDir%\hotkeys\Keep.ahk`"") > 0
    || InStr(txt, '#Include "%A_ScriptDir%\hotkeys\Keep.ahk"') = 1)
; Build the needles from Chr(59): a space-preceded ";" inside a string
; literal starts a comment in AHK v2 (the trap this whole file exercises).
semi := Chr(59)
Check("already-commented not doubled",
    !InStr(txt, semi semi " #Include") && !InStr(txt, semi " " semi " #Include"))
Check("no-match returns false", CommentOutLinesContaining(idx, "\hotkeys\Nope.ahk") = false)

; ---- 6. the parked file really is out of the build ------------------
; A file that #Includes the fixture index must now LOAD, because the
; broken module's line is commented out.
host := dir "\fx_host.ahk"
brokenMod := dir "\hotkeys_broken.ahk"
try FileDelete(host)
try FileDelete(brokenMod)
FileAppend("#Requires AutoHotkey v2.0`nMsgBox(`"unterminated`n", brokenMod, "UTF-8")
idx2 := dir "\fx_index2.ahk"
try FileDelete(idx2)
FileAppend('#Include "' brokenMod '"' "`n", idx2, "UTF-8")
FileAppend('#Requires AutoHotkey v2.0`n#Include "' idx2 '"`n', host, "UTF-8")
Check("host with broken module fails", AhkValidate(host).ok = false)
CommentOutLinesContaining(idx2, "hotkeys_broken.ahk", "quarantined selftest")
Check("host loads once parked", AhkValidate(host).ok = true)

; ---- 7. body status -------------------------------------------------
; A long-running hotkey body publishes where it has got to; the home window
; reads it back. Both halves live in _Common.ahk, so this is where they are
; tested. `dir` stands in for the repo root, so nothing touches the user's
; real logs\ folder. (The Python read half has its own conformance test —
; it parses the same file independently.)
Check("nothing published yet reads as nothing", BodyStatusRead("ZzProbe", dir) = "")
BodyStatus("ZzProbe", "3 / 766  -  Acme Holdings", dir)
st := BodyStatusRead("ZzProbe", dir)
Check("a published line reads back", IsObject(st))
Check("...with its text intact", IsObject(st) && st.text = "3 / 766  -  Acme Holdings",
    IsObject(st) ? st.text : "nothing")
Check("...and an age in seconds", IsObject(st) && IsInteger(st.age) && st.age >= 0 && st.age < 120,
    IsObject(st) ? "age=" st.age : "nothing")
BodyStatusDone("ZzProbe", "766 done", dir)
Check("publishing again overwrites (it is 'where am I', not a log)",
    BodyStatusRead("ZzProbe", dir).text = "766 done")
; A multi-line status would break the one-line format both readers assume.
BodyStatus("ZzProbe", "line one`nline two", dir)
Check("newlines are folded so the format survives",
    !InStr(BodyStatusRead("ZzProbe", dir).text, "`n"), BodyStatusRead("ZzProbe", dir).text)
; The base names the file, so it must not be able to escape logs\.
BodyStatus("../../evil Zz", "nope", dir)
Check("a hostile base is sanitized, not obeyed",
    !DirExist(dir "\..\..\evil") && FileExist(dir "\logs\body-status-evilZz.txt"))
BodyStatusClear("ZzProbe", dir)
Check("clearing removes it", BodyStatusRead("ZzProbe", dir) = "")

; ---- 8. RobustMove --------------------------------------------------
; The "move a file an app just touched" race, extracted from Split Pages
; (2026-08-05 feedback): a rename is blocked by ANY open handle without
; delete-sharing, so RobustMove retries, then falls back to copying (a
; read lock blocks renaming, not reading), and never throws.
mvSrc := dir "\mv_src.txt", mvDst := dir "\mv_dst.txt"
FileAppend("payload", mvSrc, "UTF-8")
Check("RobustMove moves an unheld file", RobustMove(mvSrc, mvDst, 300) = "moved")
Check("...source gone", !FileExist(mvSrc))
Check("...destination there", FileExist(mvDst) != "")

; The viewer-style lock: a handle sharing read/write but DENYING delete —
; rename blocked, reading allowed. Exactly what a PDF viewer holds for a
; beat after its window closes.
lk := dir "\mv_locked.txt", lkDst := dir "\mv_locked_dst.txt"
FileAppend("payload2", lk, "UTF-8")
h := FileOpen(lk, "r-d")
got := RobustMove(lk, lkDst, 400)
Check("a delete-denying lock falls back to copy", got = "copied", "got=" got)
Check("...destination has the bytes", FileRead(lkDst, "UTF-8") = "payload2")
Check("...source left behind for later cleanup", FileExist(lk) != "")
h.Close()

; An exclusive lock beats even the copy: quiet "", no exception, nothing
; half-written.
h2 := FileOpen(lk, "r-rwd")
got2 := RobustMove(lk, dir "\mv_never.txt", 300)
Check("an exclusive lock fails quietly", got2 = "", "got=" got2)
Check("...nothing written", !FileExist(dir "\mv_never.txt"))
h2.Close()
Check("a missing source fails quietly too", RobustMove(dir "\mv_ghost.txt", dir "\mv_x.txt", 100) = "")

; ---- 9. uncaught-error capture --------------------------------------
; _Common.ahk registers LogUncaughtError during its include, so a macro
; that dies leaves its error text in logs\errors.log instead of only a
; dismissed dialog (2026-08-05 feedback: "it keeps crashing" had to be
; reconstructed by interview). The helpers first, then the real thing:
; a child process that includes a COPY of _Common (so its A_LineFile-
; derived root is our fixture dir, and the user's real log stays clean)
; and throws.
line := ErrorLogLine(Error("boom message"))
Check("ErrorLogLine carries the message", InStr(line, "boom message") > 0, line)
Check("ErrorLogLine names file and line", InStr(line, "preflight-selftest.ahk line ") > 0, line)
Check("ErrorLogLine survives a non-Error throw", ErrorLogLine("bare string") = "bare string")
ErrorLogAppend("probe line Zz", dir)
Check("ErrorLogAppend writes under the given root",
    InStr(FileRead(dir "\logs\errors.log", "UTF-8"), "probe line Zz") > 0)

DirCreate(dir "\lib")
FileCopy(A_ScriptDir "\..\lib\_Common.ahk", dir "\lib\_Common.ahk", 1)
child := dir "\fx_err.ahk"
try FileDelete(child)
; The child suppresses the error DIALOG with its own OnError registered
; AFTER the include — _Common's logger runs first (registration order),
; then this returns 1 so RunWait comes straight back instead of wedging
; on a modal.
FileAppend("#Requires AutoHotkey v2.0`n"
    . "#SingleInstance Off`n"
    . '#Include "' dir '\lib\_Common.ahk"' "`n"
    . "OnError((e, m) => 1)`n"
    . 'throw Error("BoomProbeZz")' "`n", child, "UTF-8")
RunWait('"' A_AhkPath '" /ErrorStdOut "' child '"', , "Hide")
errTxt := ""
try errTxt := FileRead(dir "\logs\errors.log", "UTF-8")
Check("an uncaught error lands in errors.log", InStr(errTxt, "BoomProbeZz") > 0,
    SubStr(StrReplace(errTxt, "`n", " | "), 1, 120))
Check("...tagged with the script that hit it", InStr(errTxt, "| fx_err.ahk |") > 0)
Check("...naming the failing line", InStr(errTxt, "line 5") > 0)

; ---- 10. a module file that no longer exists ------------------------
; AutoHotkey blames the MANIFEST for a missing #Include, not the module:
;   ...\hotkeys\_index.ahk (3) : ==> #Include file "...\hotkeys\Gone.ahk" cannot be opened.
; and the manifest can't park itself — so the preflight used to refuse
; every reload, and the launcher refused to start VoiceKit at login.
eMiss := 'C:\VK\hotkeys\_index.ahk (3) : ==> #Include file "C:\VK\hotkeys\Gone Module.ahk" cannot be opened.'
Check("missing module is named, not the manifest",
    MasterErrorModule(eMiss) = "hotkeys\Gone Module.ahk", "got=" MasterErrorModule(eMiss))
; A missing file included from INSIDE a module still blames that module.
eInner := 'C:\VK\hotkeys\Foo.ahk (2) : ==> #Include file "C:\VK\hotkeys\helper.ahk" cannot be opened.'
Check("a module's own missing include parks the module",
    MasterErrorModule(eInner) = "hotkeys\Foo.ahk", "got=" MasterErrorModule(eInner))
Check("the manifest itself is never returned",
    MasterErrorModule('C:\VK\hotkeys\_index.ahk (4) : ==> Missing "}"') = "")

; End to end against a scratch master in %TEMP% (never the real one).
fr := dir "\fx_root"
DirCreate(fr "\hotkeys")
FileAppend("#Requires AutoHotkey v2.0`n#Include `"%A_ScriptDir%\hotkeys\_index.ahk`"`n",
    fr "\VoiceKit.ahk", "UTF-8")
FileAppend("keepProbe := 1`n", fr "\hotkeys\Keep.ahk", "UTF-8")
FileAppend("#Requires AutoHotkey v2.0`n"
    . '#Include "%A_ScriptDir%\hotkeys\Keep.ahk"' "`n"
    . '#Include "%A_ScriptDir%\hotkeys\Gone Module.ahk"' "`n", fr "\hotkeys\_index.ahk", "UTF-8")
r := MasterPreflight(fr, 15000)
idxTxt := FileRead(fr "\hotkeys\_index.ahk", "UTF-8")
Check("preflight parks a missing module and loads", r.ok = true, r.note)
Check("...its manifest line is commented out, saying why",
    InStr(idxTxt, semi ' #Include "%A_ScriptDir%\hotkeys\Gone Module.ahk"') && InStr(idxTxt, "missing"),
    StrReplace(idxTxt, "`n", " | "))
Check("...and the healthy module stays on",
    InStr(idxTxt, "`n#Include `"%A_ScriptDir%\hotkeys\Keep.ahk`""))
Check("...and the note names it", InStr(r.note, "Gone Module.ahk") > 0)

; ---- 11. a #Warn warning can't hang the load check ------------------
; /validate /ErrorStdOut still pops #Warn's message box (hidden, with the
; Hide flag), so an unbounded check waited forever. Bounded now: the tree
; is killed, the result says what blocked it, and nothing is left running.
warnFx := dir "\fx_warn.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#Warn`nMsgBox(neverAssignedZz)`n", warnFx, "UTF-8")
t0 := A_TickCount
w := AhkValidate(warnFx, 3000)
took := A_TickCount - t0
Check("#Warn fixture fails the check", w.ok = false)
Check("...flagged as timed out", w.timedOut = true)
Check("...within the bound", took < 9000, "took=" took "ms")
Check("...saying a #Warn/dialog blocked it", InStr(w.text, "#Warn") > 0, SubStr(w.text, 1, 90))
Sleep(300)
leftover := 0
for proc in ComObjGet("winmgmts:").ExecQuery("Select CommandLine from Win32_Process"
        . " where Name = 'AutoHotkey64.exe' or Name = 'cmd.exe'")
    if InStr(proc.CommandLine, "fx_warn.ahk")
        leftover += 1
Check("...and no process is left behind", leftover = 0, "leftover=" leftover)
t0 := A_TickCount
Check("a normal file still checks fast", AhkValidate(good).ok && A_TickCount - t0 < 5000,
    "took=" (A_TickCount - t0) "ms")

; The preflight parks the #Warn module (the only suspect) and loads.
FileAppend("#Warn`nwarnProbe := neverAssignedZz2`n", fr "\hotkeys\Warny.ahk", "UTF-8")
FileAppend('#Include "%A_ScriptDir%\hotkeys\Warny.ahk"' "`n", fr "\hotkeys\_index.ahk", "UTF-8")
r := MasterPreflight(fr, 3000)
idxTxt := FileRead(fr "\hotkeys\_index.ahk", "UTF-8")
Check("preflight parks a #Warn module whose warning blocks the check", r.ok = true, r.note)
Check("...commenting out its line", InStr(idxTxt, semi ' #Include "%A_ScriptDir%\hotkeys\Warny.ahk"') > 0)

; ---- 11b. a DEFAULT warning fails fast, with its text (2026-10-14) ----
; No #Warn anywhere, and AutoHotkey still warns (an unassigned variable; a
; call to a function that doesn't exist yet -- a half-finished edit) -- as a
; dialog, so the check used to wait out its whole bound. lib\ValidateWarnings
; .ahk (passed with /include) routes it to stdout: the check now fails at
; once, naming the file, line and warning.
unset1 := dir "\fx_unset.ahk"
FileAppend("#Requires AutoHotkey v2.0`nMsgBox(neverAssignedZq)`n", unset1, "UTF-8")
t0 := A_TickCount
w := AhkValidate(unset1, 20000)
took := A_TickCount - t0
Check("a default-mode warning fails the check", w.ok = false, w.text)
Check("...fast, not at the bound", took < 5000, "took=" took "ms")
Check("...not as a timeout", w.timedOut = false)
Check("...with the warning text, file and line",
    InStr(w.text, "fx_unset.ahk (2) : ==> Warning:") && InStr(w.text, "neverAssignedZq"), w.text)
half := dir "\fx_halfedit.ahk"
FileAppend("#Requires AutoHotkey v2.0`nNotWrittenYetZq(1)`n", half, "UTF-8")
w := AhkValidate(half, 20000)
Check("a call to a function that isn't there yet fails fast with its warning",
    !w.ok && !w.timedOut && InStr(w.text, "==> Warning:") && InStr(w.text, "NotWrittenYetZq"), w.text)
; Only the types AutoHotkey enables by default: LocalSameAsGlobal is off by
; default (no dialog at run time), so it must not start failing checks.
lsg := dir "\fx_lsg.ahk"
FileAppend("#Requires AutoHotkey v2.0`nzqG := 1`nF() {`n    zqG := 2`n    return zqG`n}`nF()`n", lsg, "UTF-8")
w := AhkValidate(lsg, 20000)
Check("a warning that is off by default doesn't fail the check", w.ok && w.text = "", w.text)
; A file's own #Warn wins: no include, so its author's choice stands.
own := dir "\fx_ownoff.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#Warn All, Off`nMsgBox(neverAssignedZq2)`n", own, "UTF-8")
t0 := A_TickCount
w := AhkValidate(own, 20000)
Check("a file with its own '#Warn All, Off' passes, fast", w.ok && A_TickCount - t0 < 5000,
    "ok=" w.ok " took=" (A_TickCount - t0) "ms " w.text)
Check("AhkValidateWarnInclude: the include unless the file has its own #Warn",
    InStr(AhkValidateWarnInclude(unset1), "\lib\ValidateWarnings.ahk") && AhkValidateWarnInclude(own) = ""
    && AhkValidateWarnInclude(warnFx) = "")

; The preflight parks a module that warns exactly as it parks a load error:
; named from the warning line, its manifest line commented out, at once.
FileAppend("warnlessProbe := neverAssignedZq3`n", fr "\hotkeys\Warnless.ahk", "UTF-8")
FileAppend('#Include "%A_ScriptDir%\hotkeys\Warnless.ahk"' "`n", fr "\hotkeys\_index.ahk", "UTF-8")
t0 := A_TickCount
r := MasterPreflight(fr, 20000)
took := A_TickCount - t0
idxTxt := FileRead(fr "\hotkeys\_index.ahk", "UTF-8")
Check("preflight parks a module whose default warning fails the check", r.ok = true, r.note)
Check("...at once (no timeout, no retry at twice the bound)", took < 10000, "took=" took "ms")
Check("...commenting out its line", InStr(idxTxt, semi ' #Include "%A_ScriptDir%\hotkeys\Warnless.ahk"') > 0,
    StrReplace(idxTxt, "`n", " | "))
Check("...and the note names it", InStr(r.note, "hotkeys\Warnless.ahk") > 0, r.note)
Check("...and the healthy module stays on", InStr(idxTxt, "`n#Include `"%A_ScriptDir%\hotkeys\Keep.ahk`""))
pfLog := ""
Loop Files fr "\logs\*.*"
    try pfLog .= FileRead(A_LoopFileFullPath, "UTF-8")
Check("...and the log line carries the warning text", InStr(pfLog, "Warnless.ahk") && InStr(pfLog, "neverAssignedZq3"),
    SubStr(pfLog, -300))

; ---- 12. watchdog decisions (pure) ----------------------------------
; Resume from sleep used to read as a crash: the watchdog's poll and the
; master's heartbeat both come due at wake, and a stale heartbeat alone
; triggered a restart of a healthy master.
wdFacts := {statusExists: true, tickNow: 100000, lastTick: 97000, pollMs: 3000,
         holdActive: false, heartbeatFresh: false, cleanExit: false}
WdWith(over) {
    global wdFacts
    o := {}
    for k, v in wdFacts.OwnProps()
        o.%k% := v
    for k, v in over.OwnProps()
        o.%k% := v
    return o
}
Check("stale heartbeat, normal poll gap -> restart", WatchdogDecide(wdFacts) = "restart")
Check("stale heartbeat after a long gap -> resumed (hold, don't restart)",
    WatchdogDecide(WdWith({lastTick: 100000 - 3 * 3000 - 1})) = "resumed")
Check("a gap just inside 3 polls is still a normal poll",
    WatchdogDecide(WdWith({lastTick: 100000 - 3 * 3000})) = "restart")
Check("first poll (lastTick 0) never reads as a resume", WatchdogDecide(WdWith({lastTick: 0})) = "restart")
Check("fresh heartbeat -> alive", WatchdogDecide(WdWith({heartbeatFresh: true})) = "alive")
Check("hold active -> hold", WatchdogDecide(WdWith({holdActive: true})) = "hold")
Check("clean exit -> standdown", WatchdogDecide(WdWith({cleanExit: true})) = "standdown")
Check("no status file -> idle", WatchdogDecide(WdWith({statusExists: false})) = "idle")

now := "20260928120000"
old1 := DateAdd(now, -300, "Seconds"), in1 := DateAdd(now, -90, "Seconds"), in2 := DateAdd(now, -10, "Seconds")
kept := WatchdogStampsInWindow(old1 "," in1 ",junk, " in2 "," DateAdd(now, 60, "Seconds"), now, 120)
Check("stamps: only in-window ones survive", kept.Length = 2 && kept[1] = in1 && kept[2] = in2,
    "n=" kept.Length)
p1 := WatchdogRestartPlan(in1, now, 120, 3)
Check("restart plan: 2 in window is not a crash loop", p1.stamps.Length = 2 && !p1.crashLoop)
p2 := WatchdogRestartPlan(in1 "," in2, now, 120, 3)
Check("restart plan: the 3rd inside the window is", p2.stamps.Length = 3 && p2.crashLoop)
p3 := WatchdogRestartPlan(old1 "," old1, now, 120, 3)
Check("restart plan: stale stamps don't count", p3.stamps.Length = 1 && !p3.crashLoop)

; A hold only extends. A wake 2 minutes into the 10-minute crash-loop
; back-off used to overwrite it with the 20 s grace, and the next stale
; poll relaunched a master that was still crash-looping.
backoffEnd := DateAdd(now, 480, "Seconds")
Check("resume inside the back-off keeps the back-off",
    WatchdogHoldUntil(backoffEnd, now, 20) = backoffEnd, "got=" WatchdogHoldUntil(backoffEnd, now, 20))
Check("resume with no hold starts the grace",
    WatchdogHoldUntil("", now, 20) = DateAdd(now, 20, "Seconds"))
Check("an expired hold is replaced",
    WatchdogHoldUntil(DateAdd(now, -5, "Seconds"), now, 20) = DateAdd(now, 20, "Seconds"))
Check("a longer request extends a shorter hold",
    WatchdogHoldUntil(DateAdd(now, 10, "Seconds"), now, 600) = DateAdd(now, 600, "Seconds"))
Check("an unreadable stamp is ignored",
    WatchdogHoldUntil("junk", now, 20) = DateAdd(now, 20, "Seconds"))

; ---- 13. the watchdog's own launch is waited for (2026-12-23) ---------
; errors.log held a second restart exactly 21 s after the first, four
; times: the 20 s grace ran out while the launcher was still load-checking,
; and the next stale poll restarted over it.
Check("a launch still working -> launching, not restart",
    WatchdogDecide(WdWith({launchWait: true})) = "launching")
Check("...a fresh heartbeat still wins (alive)", WatchdogDecide(WdWith({launchWait: true, heartbeatFresh: true})) = "alive")
Check("...a hold still wins", WatchdogDecide(WdWith({launchWait: true, holdActive: true})) = "hold")
Check("...a clean exit still wins (standdown)", WatchdogDecide(WdWith({launchWait: true, cleanExit: true})) = "standdown")
Check("...launchWait false (or absent, above) -> restart", WatchdogDecide(WdWith({launchWait: false})) = "restart")
lf := {pending: true, pid: 4242, running: true, ageS: 25, exitCode: "", endedAgeS: "", maxS: 400, settleS: 30}
LfWith(over) {
    global lf
    o := {}
    for k, v in lf.OwnProps()
        o.%k% := v
    for k, v in over.OwnProps()
        o.%k% := v
    return o
}
Check("launch wait: nothing pending -> go", !WatchdogLaunchWait(LfWith({pending: false})))
Check("launch wait: the launcher still running inside the bound -> wait", WatchdogLaunchWait(lf))
Check("launch wait: still running at the bound -> go", !WatchdogLaunchWait(LfWith({ageS: 400})))
Check("launch wait: ended with exit 0 moments ago -> wait for the master's first beat",
    WatchdogLaunchWait(LfWith({running: false, exitCode: 0, endedAgeS: 5})))
Check("launch wait: ended with exit 0 past the settle time -> go",
    !WatchdogLaunchWait(LfWith({running: false, exitCode: 0, endedAgeS: 30})))
Check("launch wait: ended with exit 1 (the preflight refused) -> go",
    !WatchdogLaunchWait(LfWith({running: false, exitCode: 1, endedAgeS: 2})))
Check("launch wait: ended, exit code and end time unknown -> go",
    !WatchdogLaunchWait(LfWith({running: false, exitCode: "", endedAgeS: ""})))
Check("launch note: nothing pending -> no note", WatchdogLaunchNote(LfWith({pending: false})) = "")
Check("launch note: still running",
    WatchdogLaunchNote(LfWith({ageS: 400})) == "the previous launch (pid 4242, 6 min ago) was still running after 6 min - started again over it",
    WatchdogLaunchNote(LfWith({ageS: 400})))
Check("launch note: exit 0",
    WatchdogLaunchNote(LfWith({running: false, exitCode: 0, endedAgeS: 31}))
        == "the previous launch (pid 4242, 25 s ago) ended with exit 0 (it started the master), and no heartbeat followed",
    WatchdogLaunchNote(LfWith({running: false, exitCode: 0, endedAgeS: 31})))
Check("launch note: exit 1 says the files don't load",
    InStr(WatchdogLaunchNote(LfWith({running: false, exitCode: 1})), "ended with exit 1 (VoiceKit couldn't start: its files don't load"))
Check("launch note: another code is named",
    InStr(WatchdogLaunchNote(LfWith({running: false, exitCode: 5})), "ended with exit code 5, and no heartbeat followed"))
Check("launch note: an unknown code says so",
    InStr(WatchdogLaunchNote(LfWith({running: false, exitCode: ""})), "ended (exit code unknown), and no heartbeat followed"))

; ---- 14. the restart line says why (2026-12-23) -------------------------
; 71 of 76 errors.log lines were "master was gone - restarted it" with no cause.
for pair in [[45, "45 s"], [119, "119 s"], [120, "2 min"], [7199, "119 min"], [7200, "2 h"],
        [11520, "3 h 12 min"], [187200, "2 d 4 h"], [172800, "2 d"], [-1, "?"], ["x", "?"]]
    Check("duration " pair[1] " -> " pair[2], WatchdogDuration(pair[1]) == pair[2], WatchdogDuration(pair[1]))
Check("exit code unknown says why", InStr(WatchdogExitCodeText(""), "exit code unknown (no handle") = 1)
Check("running = still running but not heartbeating",
    WatchdogExitCodeText("running") == "exit code 259 = still running but not heartbeating: hung, or held by a dialog or a debugger")
Check("259 read from a process that ENDED is an exit code, not 'still running'",
    WatchdogExitCodeText(259) == "exit code 259 = it ended with the code Windows also uses for 'still running'",
    WatchdogExitCodeText(259))
Check("0xC0000005 is shown in hex, as an access violation",
    InStr(WatchdogExitCodeText(0xC0000005), "exit code 0xC0000005 = an access violation") = 1, WatchdogExitCodeText(0xC0000005))
Check("1 = ended from outside", InStr(WatchdogExitCodeText(1), "exit code 1 = ended from outside (Task Manager, taskkill)") = 1)
Check("0 = ended without a deliberate exit", InStr(WatchdogExitCodeText(0), "exit code 0 = it ended normally but not by Exit"))
Check("a code with no reading is just the number", WatchdogExitCodeText(77) == "exit code 77")
Check("age: a future stamp is no age", WatchdogAgeS(now, DateAdd(now, 5, "Seconds")) = "")
Check("age: an unreadable stamp is no age", WatchdogAgeS(now, "junk") = "" && WatchdogAgeS(now, "") = "")
Check("age: an empty 'now' is no age (not the time now)", WatchdogAgeS("", now) = "")
hbAt := DateAdd(now, -23, "Seconds")
cause := WatchdogRestartCause({now: now, heartbeat: hbAt, started: DateAdd(hbAt, -11520, "Seconds"),
    reloadAt: DateAdd(now, -8, "Seconds"), lastErrorAt: DateAdd(now, -130, "Seconds"),
    exitCode: 0xC0000005, launchNote: ""})
Check("the cause names heartbeat age, uptime, exit code, the reload and the last error",
    cause == "heartbeat 23 s old; up 3 h 12 min before it went quiet; exit code 0xC0000005 = an access violation: "
        . "a crash inside the process (a bad DllCall / ComCall or COM pointer); a reload was started 8 s before; "
        . "its last runtime error was 2 min before", cause)
cause := WatchdogRestartCause({now: now, heartbeat: "", started: "", reloadAt: DateAdd(now, -601, "Seconds"),
    lastErrorAt: "", exitCode: "", launchNote: "the previous launch (pid 1) ended"})
Check("...and with nothing known, says so and carries the launch note",
    cause == "no readable heartbeat; " WatchdogExitCodeText("") "; no reload in the last 10 min; the previous launch (pid 1) ended",
    cause)
cause := WatchdogRestartCause({now: now, heartbeat: hbAt, started: "junk", reloadAt: DateAdd(now, 30, "Seconds"),
    lastErrorAt: "", exitCode: "running", launchNote: ""})
Check("...an unreadable start drops the uptime, a future reload stamp is no reload",
    cause == "heartbeat 23 s old; " WatchdogExitCodeText("running") "; no reload in the last 10 min", cause)

; ---- 15. early restarts in a row, the launch age, a real 259 (2026-12-23) --
; A master that dies before (or just after) its first heartbeat made cycles of
; preflight + settle + poll; with a 40 s preflight three no longer fitted the
; 120 s crash window and it was restarted forever. Now restarts in a row with
; no master between them that stayed up also make a crash loop.
pe := WatchdogRestartPlan("", now, 120, 3)
Check("plan: the first restart counts 1 early restart", pe.early = 1 && !pe.crashLoop, pe.early)
pe := WatchdogRestartPlan("", now, 120, 3, "1")
Check("plan: the 2nd in a row (outside the window) is not yet a loop", pe.early = 2 && !pe.crashLoop
    && pe.stamps.Length = 1)
pe := WatchdogRestartPlan(old1, now, 120, 3, "2")
Check("plan: the 3rd in a row is a crash loop, however far apart", pe.early = 3 && pe.crashLoop
    && pe.stamps.Length = 1)
pe := WatchdogRestartPlan(in1 "," in2, now, 120, 3, "0")
Check("plan: 3 inside the window is still a loop with no early count", pe.crashLoop && pe.early = 1)
pe := WatchdogRestartPlan("", now, 120, 3, "junk")
Check("plan: an unreadable early count reads as 0", pe.early = 1 && !pe.crashLoop)
Check("stable: up 60 s after its start counts", WatchdogStableUp(DateAdd(now, 60, "Seconds"), now, 60))
Check("stable: 59 s does not", !WatchdogStableUp(DateAdd(now, 59, "Seconds"), now, 60))
Check("stable: a missing or unreadable stamp does not", !WatchdogStableUp("", now, 60)
    && !WatchdogStableUp(now, "junk", 60) && !WatchdogStableUp(now, DateAdd(now, 5, "Seconds"), 60))
Check("early note: none for the first", WatchdogEarlyNote(1, 60) = "")
Check("early note: from the second on",
    WatchdogEarlyNote(2, 60) == "2 restarts in a row without a master that stayed up 60 s", WatchdogEarlyNote(2, 60))

; The watchdog's polls through the pure decisions, against a simulated
; master and launcher (time in seconds, a poll every 3 s): RestartMaster's
; bookkeeping, Watch's "alive" reset, the launcher's preflight taking p s and
; ending with exit 0. mode: "never" (dies before its first heartbeat), "once"
; (its start's heartbeat, dead 2 s later), "up" (beats every 5 s for upS).
; useEarly false = the window alone (the old rule). {safeAt, restarts}.
WdSim(p, mode, upS := 0, useEarly := true, endS := 3600) {
    base := "20261223100000"
    At(s) => DateAdd(base, s, "Seconds")
    cur := {start: -10000, die: -100, beats: true}   ; the master that just died
    hbS := -100, startedS := -10000, holdT := -1, raw := "", early := "", restarts := 0
    launch := "", lastTick := 0, t := 0
    while (t <= endS) {
        if (cur.beats && t >= cur.start)
            hbS := cur.start + ((Min(t, cur.die) - cur.start) // 5) * 5, startedS := cur.start
        l := {pending: false, pid: 1, running: false, ageS: 0, exitCode: "", endedAgeS: "", maxS: 400, settleS: 30}
        if IsObject(launch) {
            l.pending := true, l.running := t < launch.endAt, l.ageS := t - launch.start
            if !l.running
                l.exitCode := 0, l.endedAgeS := t - launch.endAt
        }
        tickNow := t * 1000 + 1
        v := WatchdogDecide({statusExists: true, tickNow: tickNow, lastTick: lastTick, pollMs: 3000,
            holdActive: holdT > t, heartbeatFresh: t - hbS <= 20, cleanExit: false,
            launchWait: WatchdogLaunchWait(l)})
        lastTick := tickNow
        if (v = "alive") {
            launch := ""
            if (early != "" && early != 0 && WatchdogStableUp(At(hbS), At(startedS), 60))
                early := 0
        } else if (v = "restart") {
            plan := WatchdogRestartPlan(raw, At(t), 120, 3, useEarly ? early : "")
            raw := JoinList(plan.stamps, ","), early := plan.early, restarts += 1
            if plan.crashLoop
                return {safeAt: t, restarts: restarts}
            launch := {start: t, endAt: t + p}
            cur := {start: t + p, die: t + p + (mode = "once" ? 2 : upS), beats: mode != "never"}
            holdT := t + 20
        }
        t += 3
    }
    return {safeAt: "", restarts: restarts}
}
s := WdSim(40, "never", 0, false)
Check("timeline: never heartbeats, launcher 40 s, the window alone: restarted forever (the bug)",
    s.safeAt = "" && s.restarts >= 10, "safeAt=" s.safeAt " restarts=" s.restarts)
s := WdSim(40, "never")
Check("timeline: never heartbeats, launcher 40 s -> safe mode at the 3rd restart",
    s.safeAt != "" && s.restarts = 3, "safeAt=" s.safeAt " restarts=" s.restarts)
s := WdSim(40, "once")
Check("timeline: heartbeats once, then crashes, launcher 40 s -> safe mode at the 3rd restart",
    s.safeAt != "" && s.restarts = 3, "safeAt=" s.safeAt " restarts=" s.restarts)
s := WdSim(380, "never")
Check("timeline: never heartbeats, launcher at its 380 s worst -> safe mode at the 3rd restart",
    s.safeAt != "" && s.restarts = 3, "safeAt=" s.safeAt " restarts=" s.restarts)
s := WdSim(2, "up", 25)
s0 := WdSim(2, "up", 25, false)
Check("timeline: up 25 s then crashes, quick launcher -> safe mode, as the window always did",
    s.safeAt != "" && s.restarts = 3 && s0.safeAt != "" && s0.restarts = 3,
    "safeAt=" s.safeAt "/" s0.safeAt " restarts=" s.restarts "/" s0.restarts)
s := WdSim(40, "up", 300)
Check("timeline: a master that stays up 5 min between crashes is restarted, never parked",
    s.safeAt = "" && s.restarts >= 5, "safeAt=" s.safeAt " restarts=" s.restarts)
s := WdSim(2, "up", 70)
Check("timeline: up 70 s between crashes (past the stable time) -> restarted, never parked",
    s.safeAt = "" && s.restarts >= 10, "safeAt=" s.safeAt " restarts=" s.restarts)

; A launch's age counts time awake only: the poll gap past one interval
; (the machine slept) moves its start tick forward.
Check("launch tick: a normal poll leaves it", WatchdogLaunchTick(1000, 13000, 10000, 3000) = 1000)
Check("launch tick: the first poll leaves it", WatchdogLaunchTick(1000, 13000, 0, 3000) = 1000)
Check("launch tick: an hour asleep is not counted",
    WatchdogLaunchTick(1000, 10000 + 3000 + 3600000, 10000, 3000) = 1000 + 3600000)
lfAge := ((10000 + 3000 + 3600000) - WatchdogLaunchTick(1000, 10000 + 3000 + 3600000, 10000, 3000)) // 1000
Check("...so a launcher 12 s into its preflight before the sleep is still waited for after it",
    WatchdogLaunchWait(LfWith({ageS: lfAge})) && lfAge = 12, lfAge)

; 259 is 'still running' only while the process has not ended: real processes.
wdExit := dir "\wd-exit259-target.ahk"
wdRun := dir "\wd-running-target.ahk"
try FileDelete(wdExit)
try FileDelete(wdRun)
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`nSleep(300)`nExitApp(259)`n", wdExit, "UTF-8")
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`nSleep(15000)`nExitApp(0)`n", wdRun, "UTF-8")
Run('"' A_AhkPath '" "' wdExit '"', , , &pidE)
Run('"' A_AhkPath '" "' wdRun '"', , , &pidR)
hE := DllCall("OpenProcess", "uint", 0x101000, "int", 0, "uint", pidE, "ptr")
hR := DllCall("OpenProcess", "uint", 0x101000, "int", 0, "uint", pidR, "ptr")
waitE := hE ? DllCall("WaitForSingleObject", "ptr", hE, "uint", 10000, "uint") : -1
Check("exit code: a process that ended with 259 reads 259, not running",
    waitE = 0 && WatchdogHandleExitCode(hE) == 259, "wait=" waitE " code=" (hE ? WatchdogHandleExitCode(hE) : "no handle"))
Check("exit code: a running process reads running", hR && WatchdogHandleExitCode(hR) == "running",
    hR ? WatchdogHandleExitCode(hR) : "no handle")
Check("exit code: no handle reads unknown", WatchdogHandleExitCode(0) == "")
try ProcessClose(pidR)
if hE
    DllCall("CloseHandle", "ptr", hE)
if hR
    DllCall("CloseHandle", "ptr", hR)

try DirDelete(dir, true)
TestEnd()
