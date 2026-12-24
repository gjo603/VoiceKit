#Requires AutoHotkey v2.0
#SingleInstance Off
; test-timeout: 180
; lib\Excel.ahk. The pure helpers (column letters, error codes and sentences,
; the busy retry with fake functions, the grid conversion, the header map)
; always run. Everything that touches Excel runs ONLY on a hidden instance
; this suite starts itself (ExcelHidden) and a made-up workbook under %TEMP%:
; never ComObjActive, never the user's Excel or files (ExcelAttach and
; ExcelState() with no app are therefore not called). Without Excel the
; Excel checks say SKIP and the suite still ends ALL PASSED. Every instance it
; started is quit, and proven gone, before the verdict: the Excel part runs
; in a try whose finally ends what is left of the instances ExcelHidden
; handed this suite (through a process handle the suite opened on each while
; ExcelHidden's own held the id), so a throw anywhere can't leave one behind,
; and it never ends any other Excel, not even an automation one another
; program started meanwhile. The number of EXCEL.EXE processes must be the
; same at the end as at the start.
#Include "%A_ScriptDir%\..\lib\Excel.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("excel-selftest")

; lib\Excel.ahk's _ExcelPids looks this up by name: true makes that call's
; process list fail (pidsFailOn holds the call numbers that fail).
pidsCall := 0, pidsFailOn := Map()
_ExcelPidsSeam() {
    global pidsCall, pidsFailOn
    pidsCall += 1
    return pidsFailOn.Has(pidsCall)
}
; Run fn and record a FAIL instead of an uncaught error when it throws.
NoThrow(name, fn) {
    try {
        r := fn()
        Check(name, r ? true : false)
    } catch as e
        Check(name, false, "threw: " e.Message)
}

; ---- column letters ----
for pair in [[1, "A"], [26, "Z"], [27, "AA"], [52, "AZ"], [53, "BA"], [702, "ZZ"], [703, "AAA"], [16384, "XFD"]] {
    Check("ExcelColLetter(" pair[1] ") = " pair[2], ExcelColLetter(pair[1]) == pair[2], ExcelColLetter(pair[1]))
    Check("ExcelColNumber(" pair[2] ") = " pair[1], ExcelColNumber(pair[2]) = pair[1])
}
bad := 0
loop 16384
    if (ExcelColNumber(ExcelColLetter(A_Index)) != A_Index)
        bad += 1
Check("letters and numbers round-trip for every column", bad = 0, bad " wrong")
for v in [0, -1, 16385, 2.5, "x", ""]
    Check("ExcelColLetter refuses '" v "'", ExcelColLetter(v) == "")
Check("ExcelColLetter takes a number in a string", ExcelColLetter("3") == "C")
Check("ExcelColNumber is caseless and takes a leading $", ExcelColNumber("xfd") = 16384 && ExcelColNumber("$ab") = 28)
for v in ["A1", "XFE", "", "1", "ABCD", "A B"]
    Check("ExcelColNumber refuses '" v "'", ExcelColNumber(v) = 0)

; ---- error codes and sentences ----
FakeErr(code, msg := "fake") {
    e := Error(msg)
    e.Number := code
    return e
}
Check("the code from an Error's Number", ExcelErrorCode(FakeErr(0x800AC472)) = 0x800AC472)
Check("the code from a COM error's message (how AutoHotkey gives it)"
    , ExcelErrorCode(Error("(0x800A03EC) ")) = 0x800A03EC)
Check("the code from an OSError", ExcelErrorCode(OSError(0x80010001)) = 0x80010001)
Check("a bare number is the code", ExcelErrorCode(0x8001010A) = 0x8001010A)
Check("no code is 0", ExcelErrorCode(Error("plain failure")) = 0 && ExcelErrorCode("") = 0)
for code in [0x800AC472, 0x80010001, 0x8001010A] {
    Check(Format("0x{:08X} is busy", code), ExcelIsBusy(FakeErr(code)) && ExcelIsBusy(code))
    Check(Format("0x{:08X} reads as busy", code), InStr(ExcelErrorText(FakeErr(code)), "Excel is busy") = 1)
}
Check("0x800A03EC is not busy", !ExcelIsBusy(Error("(0x800A03EC) ")))
Check("not running", ExcelErrorText(Error("(0x800401E3) Operation unavailable")) = "Excel isn't running.")
Check("no such item", InStr(ExcelErrorText(Error("(0x8002000B) Invalid index.")), "no item with that name"))
Check("an unknown error keeps its first line"
    , ExcelErrorText(Error("Something odd`nsecond line")) == "Excel call failed: Something odd.", ExcelErrorText(Error("Something odd`nsecond line")))
Check("no error, no sentence", ExcelErrorText("") == "" && ExcelErrorText(0) == "")

; ---- ExcelTry with fake functions (a busy Excel can't be made on a hidden one) ----
calls := 0
BusyThenValue() {
    global calls
    calls += 1
    if (calls < 4)
        throw FakeErr(0x800AC472)
    return 42
}
v := ExcelTry(BusyThenValue, 5000, &why)
Check("ExcelTry retries while busy and returns the value", v = 42 && why == "" && calls = 4, "v=" v " calls=" calls " why=" why)
calls := 0
AlwaysBusy() {
    global calls
    calls += 1
    throw FakeErr(0x80010001)
}
t0 := A_TickCount
v := ExcelTry(AlwaysBusy, 600, &why)
el := A_TickCount - t0
Check("ExcelTry gives up after its timeout", v == "" && InStr(why, "Excel is busy") = 1 && el >= 600 && el < 2500
    , el " ms, " calls " calls, why=" why)
calls := 0
NotBusy() {
    global calls
    calls += 1
    throw Error("(0x800A03EC) ")
}
v := ExcelTry(NotBusy, 5000, &why)
Check("ExcelTry stops at once on any other error", v == "" && calls = 1 && InStr(why, "Excel refused the call") = 1, why)
v := ExcelTry(() => "", 1000, &why)
Check("an empty value with an empty why is success", v == "" && why == "")

; ---- grids and headers (no Excel) ----
a := ComObjArray(0xC, 2, 3)                  ; 0-based, as a test builds one (Excel's are 1-based)
a[0, 0] := "Name", a[0, 1] := "Amount", a[0, 2] := ""
a[1, 0] := "Smith", a[1, 1] := 10, a[1, 2] := "x"
g := ExcelGridFrom(a)
Check("a 2-D array becomes rows", g.Length = 2 && g[1].Length = 3 && g[1][1] = "Name" && g[2][2] = 10)
a1 := ComObjArray(0xC, 3)
a1[0] := "a", a1[1] := "b", a1[2] := "c"
g1 := ExcelGridFrom(a1)
Check("a 1-D array becomes one row", g1.Length = 1 && g1[1].Length = 3 && g1[1][3] = "c")
Check("a single value becomes [[value]]", (s := ExcelGridFrom(7)).Length = 1 && s[1][1] = 7)
Check("an empty cell becomes [[`"`"]]", (s := ExcelGridFrom("")).Length = 1 && s[1][1] == "")
hm := ExcelHeaderMap([["Name", "  Amount ", "", "name", "Due"], ["Smith", 1, 2, 3, 4]])
Check("header map: caseless, trimmed", hm.Has("amount") && hm["AMOUNT"] = 2 && hm["Due"] = 5)
Check("header map: blank skipped, the first of two equal headers wins", !hm.Has("") && hm["name"] = 1 && hm.Count = 3)
Check("header map of a missing row is empty", ExcelHeaderMap([["a"]], 3).Count = 0 && ExcelHeaderMap("", 1).Count = 0)
Check("ExcelQuit refuses a handle not from ExcelHidden", !ExcelQuit({app: "", pid: 4}, 100, &why) && InStr(why, "Not a hidden"))

; ---- ExcelQuit goes by the process handle ExcelHidden opened, never by the id ----
; Two throwaway processes of this suite's own stand in: B is "the hidden
; instance", ended before ExcelQuit runs, and its id is then given (in the
; handle) to A, a live process, as a reused id would be.
sleeper := A_Temp "\vk-excel-selftest-sleeper-" A_TickCount ".ahk"
FileAppend("#SingleInstance Off`n#NoTrayIcon`nSleep(60000)`n", sleeper, "UTF-8")
pidA := 0, pidB := 0
Run('"' A_AhkPath '" "' sleeper '"', , , &pidA)
Run('"' A_AhkPath '" "' sleeper '"', , , &pidB)
killA := _ExcelProcess(pidA), killB := _ExcelProcess(pidB)    ; this suite's own, for the cleanup
procA := _ExcelProcess(pidA), procB := _ExcelProcess(pidB)
Check("a process handle opens on a live process", procA.handle && procB.handle && !procA.Ended() && !procB.Ended())
procB.End()
Check("...ends it and reads it as ended", procB.Wait(5000) && procB.Ended())
hz := {app: "", pid: pidA, vkHidden: true, vkProc: procB}
t0 := A_TickCount
ok := ExcelQuit(hz, 3000, &why)
el := A_TickCount - t0
Check("ExcelQuit of an instance that has already ended returns at once (it waits on the handle)", ok && why == "" && el < 1000, el " ms, why=" why)
Check("...never waiting on or ending the live process that now holds its id", ProcessExist(pidA) && !killA.Ended())
Check("...and releases the handle", hz.pid = 0 && hz.vkProc == "")
Check("ExcelQuit refuses a handle without the process ExcelHidden opened (the old {app, pid} shape)"
    , !ExcelQuit({app: "", pid: pidA, vkHidden: true}, 100, &why) && InStr(why, "Not a hidden") && !killA.Ended(), why)
hy := {app: "", pid: 4, vkHidden: true, vkProc: procA}
ok := ExcelQuit(hy, 200, &why)
Check("ExcelQuit ends the process its handle holds, whatever the id says", ok && killA.Wait(3000) && InStr(why, "was ended"), why)
for k in [killA, killB]
    if !k.Ended()
        k.End()
procA := "", procB := "", hz := "", hy := "", killA := "", killB := ""
try FileDelete(sleeper)

; Error cells: Range.Value gives a VT_ERROR ComValue (measured: #N/A is
; 0x800A07FA, #DIV/0! 0x800A07D7), alone or in the SAFEARRAY; String() of
; one throws. The grid holds Excel's text for it instead.
na := ComValue(0xA, 0x800A07FA), div0 := ComValue(0xA, 0x800A07D7)
ae := ComObjArray(0xC, 2, 4)
ae[0, 0] := na, ae[0, 1] := "Name", ae[0, 2] := div0, ae[0, 3] := ComValue(0xA, 0x800A0FFF)
ae[1, 0] := ComValue(0xA, 0x800A07E7), ae[1, 1] := "Smith", ae[1, 2] := ComValue(0xA, 0x800A07DF), ae[1, 3] := 5   ; 2023 #REF!, 2015 #VALUE!
NoThrow("ExcelGridFrom turns error cells into Excel's text", () => (ge := ExcelGridFrom(ae))[1][1] == "#N/A"
    && ge[1][3] == "#DIV/0!" && ge[1][4] == "#ERROR!" && ge[2][1] == "#REF!" && ge[2][3] == "#VALUE!" && ge[2][2] == "Smith" && ge[2][4] = 5)
NoThrow("...and a single error cell", () => ExcelGridFrom(na)[1][1] == "#N/A")
NoThrow("ExcelHeaderMap of a row with an error cell doesn't throw", () => (hme := ExcelHeaderMap([[na, "Name", div0]])).Count = 3
    && hme["#N/A"] = 1 && hme["name"] = 2 && hme["#DIV/0!"] = 3)
NoThrow("...and counts any other object as blank", () => (hmo := ExcelHeaderMap([[{}, [1], "Due"]])).Count = 1 && hmo["due"] = 3)
NoThrow("...a row number that isn't a whole number gives an empty map", () => ExcelHeaderMap([["a"]], "x").Count = 0
    && ExcelHeaderMap([["a"]], 1.5).Count = 0 && ExcelHeaderMap([["a"]], na).Count = 0)
NoThrow("ExcelColNumber / ExcelColLetter of an object are 0 / `"`"", () => ExcelColNumber(na) = 0 && ExcelColNumber({}) = 0
    && ExcelColLetter(na) == "" && ExcelColLetter([]) == "")
NoThrow("ExcelErrorCode / ExcelIsBusy / ExcelErrorText of an error cell don't throw", () => ExcelErrorCode(na) = 0
    && !ExcelIsBusy(na) && ExcelErrorText(na) != "")
NoThrow("ExcelErrorText of an Error with an empty message doesn't throw", () => ExcelErrorText(Error("")) == "Excel call failed: 0x00000000.")
NoThrow("ExcelWorkbook with an object for the name refuses", () => ExcelWorkbook("", na, &why) == "" && InStr(why, "No workbook name"))
NoThrow("ExcelTable with an object or blank for the name refuses", () => ExcelTable("", na, &why) == "" && InStr(why, "No table name")
    && ExcelTable("", " ", &why) == "")
NoThrow("ExcelQuit with a wait that isn't a number refuses a stranger's handle", () => !ExcelQuit({app: "", pid: 4}, "x", &why) && InStr(why, "Not a hidden"))
Check("ExcelFixture refuses a handle not from ExcelHidden", ExcelFixture({}, A_Temp "\x.xlsx", ["a"], [], , &why) == "" && InStr(why, "Not a hidden"))

; ---- the hidden instance ----
; Every EXCEL.EXE now running: pid -> command line ("" when unreadable).
ExcelProcs() {
    procs := Map()
    for p in ComObjGet("winmgmts:").ExecQuery("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='EXCEL.EXE'") {
        cmd := ""
        try cmd := String(p.CommandLine)
        procs[p.ProcessId] := cmd
    }
    return procs
}
; Automation EXCEL.EXE processes that appeared during the suite (not running
; before it, /automation on the command line, which a window the user opens
; never has). Only looked at, never ended: another program may have started
; one meanwhile.
NewAutomationExcels() {
    global before
    found := []
    try {
        for pid, cmd in ExcelProcs()
            if !before.Has(pid) && InStr(cmd, "/automation") && ProcessGetName(pid) = "EXCEL.EXE"
                found.Push(pid)
    }
    return found
}
; The instances ExcelHidden handed this suite: Own(h) opens the suite's own
; handle on h's process while h's handle still holds its id, so the cleanup
; can end exactly that process and nothing else.
suiteOwn := []
Own(h) {
    global suiteOwn
    if IsObject(h) && h.HasProp("pid") && h.pid
        suiteOwn.Push({pid: h.pid, proc: _ExcelProcess(h.pid)})
    return h
}
; The pids of this suite's own instances still running.
SuiteExcels() {
    global suiteOwn
    left := []
    for o in suiteOwn
        if !o.proc.Ended()
            left.Push(o.pid)
    return left
}
; Wait up to ms for every EXCEL.EXE this suite started to be gone (own =
; false: every new automation one, for an instance ExcelHidden refused).
SuiteExcelsGone(ms, own := true) {
    t0 := A_TickCount
    loop {
        if (own ? SuiteExcels() : NewAutomationExcels()).Length = 0
            return true
        if (A_TickCount - t0 > ms)
            return false
        Sleep(250)
    }
}
JoinList2(arr) {
    s := ""
    for v in arr
        s .= (s = "" ? "" : ", ") v
    return s
}

before := ExcelProcs()
countBefore := before.Count
dir := A_Temp "\vk-excel-selftest-" A_TickCount
DirCreate(dir)
outside := RegExReplace(A_Temp, "\\[^\\]*$") "\vk-never-" A_TickCount ".xlsx"   ; %TEMP%'s parent
jtarget := A_Temp "\vk-excel-selftest-jt-" A_TickCount
h := "", h2 := "", held := "", wb := "", wb2 := "", t := "", ws := "", x := ""
fbase := A_Temp "\vk-excel-selftest-other-" A_TickCount, foreignPid := 0, childPid := 0
try {
    ; ExcelHidden fails closed (F3): when the first process list fails nothing
    ; is started; when the second fails the new instance is only released
    ; (never Quit, never ended by the library), and ends by itself.
    pidsCall := 0, pidsFailOn := Map(1, true)
    r := ExcelHidden(&why)
    pidsFailOn := Map()
    Check("ExcelHidden refuses when the running Excels can't be listed", r == "" && InStr(why, "couldn't be listed"), why)
    Check("...and starts nothing then", NewAutomationExcels().Length = 0 && ExcelProcs().Count = countBefore)
    Check("...asking for the list once", pidsCall = 1, pidsCall " calls")
    pidsCall := 0, pidsFailOn := Map(2, true)
    Say("about to: ExcelHidden with the second process list failing")
    r := ExcelHidden(&why)
    pidsFailOn := Map()
    if InStr(why, "isn't installed")
        Say("SKIP  Excel isn't installed: the fail-closed check of a second list is skipped   [" why "]")
    else {
        Check("ExcelHidden refuses an instance it can't prove is new", r == "" && InStr(why, "couldn't be proven"), why)
        Check("...which ends by itself once released", SuiteExcelsGone(20000, false), JoinList2(NewAutomationExcels()))
    }

    Say("about to: ExcelHidden")
    h := Own(ExcelHidden(&why))
    if !IsObject(h) {
        if InStr(why, "isn't installed")
            Say("SKIP  Excel isn't installed: every check that needs Excel is skipped   [" why "]")
        else
            Check("ExcelHidden starts a hidden instance", false, why)
    } else {
        Check("ExcelHidden starts a NEW process", h.pid && !before.Has(h.pid), "pid " h.pid)
        Check("...and holds it by a process handle", h.HasProp("vkProc") && h.vkProc.handle && !h.vkProc.Ended())
        ; "Another program's" automation Excel, started by a child of this
        ; suite: the cleanup must leave it alone (the child ends it itself).
        FileAppend("#SingleInstance Off`n#NoTrayIcon`napp := ComObject(`"Excel.Application`")`n"
            . "DetectHiddenWindows(true)`nFileAppend(WinGetPID(`"ahk_id `" app.Hwnd), A_Args[1] `".pid`")`n"
            . "while !FileExist(A_Args[1] `".stop`") && A_Index < 1200`n    Sleep(100)`napp := `"`"`nExitApp`n"
            , fbase ".ahk", "UTF-8")
        Run('"' A_AhkPath '" "' fbase '.ahk" "' fbase '"', , , &childPid)
        t0 := A_TickCount
        while !FileExist(fbase ".pid") && A_TickCount - t0 < 30000
            Sleep(200)
        Sleep(200)
        try foreignPid := Integer(FileRead(fbase ".pid"))
        Check("another program's automation Excel starts (for the cleanup check)", foreignPid && ProcessExist(foreignPid), foreignPid)
        Check("...that nobody sees", !h.app.Visible && !h.app.DisplayAlerts)
        hcmd := ""
        try hcmd := ExcelProcs()[h.pid]
        Check("...an automation instance (/automation on its command line, which the cleanup goes by)", InStr(hcmd, "/automation"))
        Say("Excel " h.app.Version " build " h.app.Build)
        f := ExcelFixture(h, dir "\clients.xlsx", ["Name", "Amount", "Due"]
            , [["Smith", 10, "2026-01-31"], ["James", 20.5, ""], ["Zebra Holdings", 30, "x"]], "Clients", &why)
        Check("ExcelFixture writes the workbook", f != "" && FileExist(f) && why == "", why)
        Check("...and closes it", h.app.Workbooks.Count = 0)
        Check("ExcelFixture never replaces a file", ExcelFixture(h, dir "\clients.xlsx", ["a"], [], , &why) == ""
            && InStr(why, "already there"), why)
        Check("ExcelFixture writes only under %TEMP%", ExcelFixture(h, A_WinDir "\vk-never.xlsx", ["a"], [], , &why) == ""
            && InStr(why, "under %TEMP%") && !FileExist(A_WinDir "\vk-never.xlsx"), why)
        Check("ExcelFixture wants .xlsx", ExcelFixture(h, dir "\x.csv", ["a"], [], , &why) == "" && InStr(why, ".xlsx"), why)

        ; F2: the path is canonical before the %TEMP% check.
        SplitPath(outside, &outName)
        for spelling in [A_Temp "\..\" outName, dir "\..\..\" outName, A_Temp "\.\sub\..\..\" outName
                , StrReplace(A_Temp, "\", "/") "/../" outName, A_Temp "\..\" outName ".", A_Temp "\..\" outName " "
                , "\\?\" A_Temp "\..\" outName]
            Check("ExcelFixture refuses a spelling that leaves %TEMP%: " StrReplace(spelling, A_Temp, "%TEMP%")
                , ExcelFixture(h, spelling, ["a"], [], , &why) == "" && InStr(why, "under %TEMP%") && !FileExist(outside), why)
        Check("ExcelFixture refuses an object for the path", ExcelFixture(h, na, ["a"], [], , &why) == "" && why != "", why)
        Check("ExcelFixture refuses a name with a colon (a stream)", ExcelFixture(h, dir "\a.xlsx:b.xlsx", ["a"], [], , &why) == ""
            && InStr(why, "can't hold"), why)
        r := ExcelFixture(h, StrReplace(dir, "\", "/") "/fwd.xlsx", ["a"], [["Smith"]], , &why)
        Check("...takes forward slashes inside %TEMP%, and answers the canonical path", r == dir "\fwd.xlsx" && FileExist(r), r " " why)
        r := ExcelFixture(h, dir "\sub\..\dotted.xlsx. ", ["a"], [["Smith"]], , &why)
        Check("...'..' inside %TEMP% and a trailing dot and space", r == dir "\dotted.xlsx" && FileExist(r), r " " why)
        r := ExcelFixture(h, dir ". \trail.xlsx", ["a"], [["Smith"]], , &why)
        Check("...a folder spelled with a trailing dot and space stays inside %TEMP% or is refused"
            , (r == "" || InStr(r, dir "\") = 1) && !FileExist(outside), r " " why)
        longSub := dir "\a long folder name for the short form"
        DirCreate(longSub)
        n := DllCall("GetShortPathNameW", "str", longSub, "ptr", 0, "uint", 0, "uint")
        sbuf := Buffer(n * 2 + 2, 0)
        DllCall("GetShortPathNameW", "str", longSub, "ptr", sbuf, "uint", n + 1, "uint")
        shortSub := StrGet(sbuf)
        if (shortSub = longSub)
            Say("SKIP  no 8.3 names on this volume: the short-form spelling is not tried")
        else {
            r := ExcelFixture(h, shortSub "\short.xlsx", ["a"], [["Smith"]], , &why)
            Check("...an 8.3 spelling inside %TEMP% is taken and answered in long form", r == longSub "\short.xlsx" && FileExist(r)
                , StrReplace(shortSub, A_Temp, "%TEMP%") " -> " StrReplace(r, A_Temp, "%TEMP%") " " why)
        }
        DirCreate(jtarget)
        RunWait(A_ComSpec ' /c mklink /J "' dir '\link" "' jtarget '"', , "Hide")
        if !DirExist(dir "\link")
            Say("SKIP  a junction couldn't be made: the linked-folder refusal is not tried")
        else
            Check("ExcelFixture refuses a folder reached through a junction"
                , ExcelFixture(h, dir "\link\j.xlsx", ["a"], [], , &why) == "" && InStr(why, "linked folder")
                && !FileExist(jtarget "\j.xlsx"), why)

        wb := ExcelTry(() => h.app.Workbooks.Open(f), 10000, &why)
        Check("the fixture opens in the hidden instance", IsObject(wb), why)
        Check("ExcelWorkbook by file name", IsObject(x := ExcelWorkbook(h.app, "clients.xlsx", &why)) && x.Name = "clients.xlsx", why)
        Check("...caseless and without the extension", IsObject(ExcelWorkbook(h.app, "CLIENTS", &why)), why)
        Check("...from a path or a web address", IsObject(ExcelWorkbook(h.app, "https://example.com/sites/x/Clients.xlsx", &why)), why)
        Check("...a missing name says so", ExcelWorkbook(h.app, "nosuch.xlsx", &why) == "" && InStr(why, "No open workbook"), why)
        wb2 := h.app.Workbooks.Add()
        wb2.SaveAs(dir "\clients.xlsb", 50)
        Check("...two names without the extension are refused", ExcelWorkbook(h.app, "clients", &why) == "" && InStr(why, "2 open workbooks"), why)
        Check("...the full name still picks one", IsObject(ExcelWorkbook(h.app, "clients.xlsb", &why)), why)
        wb2.Close(false), wb2 := ""

        t := ExcelTable(wb, "clients", &why)
        Check("ExcelTable finds the table, caseless", IsObject(t) && t.Name = "Clients", why)
        Check("ExcelTable of a missing name says so", ExcelTable(wb, "Nope", &why) == "" && InStr(why, "No table called"), why)
        grid := ExcelGrid(t.Range, &why)
        Check("ExcelGrid reads the table in one call", grid.Length = 4 && grid[1].Length = 3 && grid[1][1] = "Name"
            && grid[4][1] = "Zebra Holdings" && grid[3][2] = 20.5, why " rows=" grid.Length)
        Check("...an empty cell is `"`"", grid[3][3] == "")
        ws := wb.Worksheets(1)
        one := ExcelGrid(ws.Range("B2"), &why)
        Check("ExcelGrid of one cell is [[value]]", one.Length = 1 && one[1].Length = 1 && one[1][1] = 10, why)
        Check("ExcelGrid of a non-range is empty with a reason", ExcelGrid("A1", &why).Length = 0 && why != "")
        hm := ExcelHeaderMap(grid)
        Check("ExcelHeaderMap on the table's grid", hm["amount"] = 2 && hm["DUE"] = 3)

        ; F1 on real cells: #N/A and #DIV/0! in a header row, read as a range and alone.
        ws.Range("F1").Formula := "=NA()"
        ws.Range("G1").Value := "Client"
        ws.Range("H1").Formula := "=1/0"
        ws.Range("F2").Formula := "=DATE(2026,1,31)"
        ws.Range("G2").Value := "Example Ltd"
        ge := ExcelGrid(ws.Range("F1:H2"), &why)
        Check("ExcelGrid reads real #N/A and #DIV/0! cells as their text", why == "" && ge.Length = 2 && ge[1][1] == "#N/A"
            && ge[1][2] == "Client" && ge[1][3] == "#DIV/0!", why)
        Check("...a date as text", ge.Length = 2 && !IsObject(ge[2][1]) && ge[2][1] != "" && !IsNumber(ge[2][1]), ge.Length = 2 ? ge[2][1] : "")
        ge1 := ExcelGrid(ws.Range("H1"), &why)
        Check("...a single error cell too", why == "" && ge1[1][1] == "#DIV/0!", why)
        hme := ExcelHeaderMap(ge)
        Check("ExcelHeaderMap of that header row doesn't throw", hme.Count = 3 && hme["client"] = 2 && hme["#N/A"] = 1)
        ws.Range("F1:H2").ClearContents()

        ; The calculated-column fact in the header: a formula written into the
        ; first row of an empty table column fills the column exactly when
        ; AutoFillFormulasInLists is on.
        fill := h.app.AutoCorrect.AutoFillFormulasInLists
        ws.Range("D1").Value := "Double"
        ws.Range("D2").Formula := "=[@Amount]*2"
        filled := (ws.Range("D4").Formula = "=[@Amount]*2")
        Say("AutoFillFormulasInLists=" (fill ? "true" : "false") " in this hidden instance; the column " (filled ? "filled" : "did not fill"))
        Check("a formula in an empty table column fills it exactly when AutoFillFormulasInLists is on", (fill ? true : false) = filled)

        st := ExcelState(h.app, &why)
        Check("ExcelState reads the hidden instance", IsObject(st) && why == "" && st.version != "" && !st.visible && !st.busy, why)
        Check("...its calculation mode", IsObject(st) && st.calculation = "automatic", IsObject(st) ? st.calculation : "")
        b := ""
        if IsObject(st)
            for x in st.workbooks
                if (x.name = "clients.xlsx")
                    b := x
        Check("...lists the fixture workbook", IsObject(b))
        if IsObject(b) {
            Check("...as a local file, sheets and active sheet", b.location = "local" && b.sheets.Length >= 1
                && b.activeSheet = b.sheets[1] && b.windows = 1, b.location " " b.activeSheet)
            Check("...its selection address", b.selection ~= "^\$[A-Z]+\$\d+", b.selection)
            Check("...unsaved changes (the formula) show", b.saved = false)
            Check("...and no path in it", !InStr(JoinState(b), dir) && !InStr(JoinState(b), "\"))
        }
        t := "", ws := "", wb := "", x := ""

        ; ExcelQuit when the caller still holds a workbook: the process must end anyway.
        h2 := Own(ExcelHidden(&why))
        if IsObject(h2) {
            held := h2.app.Workbooks.Add()
            p2 := h2.pid
            ok := ExcelQuit(h2, 1500, &why)
            Check("ExcelQuit ends an instance a held reference keeps alive", ok && !ProcessExist(p2), why)
            held := ""
        } else
            Check("a second hidden instance starts", false, why)

        p1 := h.pid
        ok := ExcelQuit(h, 5000, &why)
        Check("ExcelQuit quits the hidden instance", ok && !ProcessExist(p1), why)
        Check("...and a second ExcelQuit refuses the spent handle", !ExcelQuit(h, 100, &why))
    }
} catch as e {
    Check("the Excel checks ran without an error", false, e.Message " line " e.Line)
} finally {
    ; Whatever happened above: quit what is still open, then end what is left
    ; of the instances ExcelHidden handed this suite, through the suite's own
    ; handle on each (never another Excel, never by a pid).
    t := "", ws := "", wb := "", wb2 := "", held := "", x := ""
    for hh in [h2, h]
        if IsObject(hh) && hh.HasProp("pid") && hh.pid
            try ExcelQuit(hh, 3000)
    left := SuiteExcels()
    Check("no EXCEL.EXE this suite started was left for the cleanup", left.Length = 0, left.Length " left: " JoinList2(left))
    for o in suiteOwn
        if !o.proc.Ended()
            o.proc.End()
    if left.Length
        SuiteExcelsGone(5000)
    suiteOwn := []
    if childPid {
        Check("...and leaves an automation Excel another program started", foreignPid && ProcessExist(foreignPid)
            && ProcessGetName(foreignPid) = "EXCEL.EXE", foreignPid)
        try FileAppend("", fbase ".stop")
        if ProcessWaitClose(childPid, 15)
            try ProcessClose(childPid)              ; this suite's own child
        SuiteExcelsGone(20000, false)               ; its Excel ends once released
    }
    for ext in [".ahk", ".pid", ".stop"]
        try FileDelete(fbase ext)
    countAfter := -1
    try countAfter := ExcelProcs().Count
    Check("as many EXCEL.EXE run now as before the suite", countAfter = countBefore, countBefore " before, " countAfter " after")
    try DirDelete(dir "\link")
    try DirDelete(dir, true)
    try DirDelete(jtarget, true)
    try FileDelete(outside)
}

JoinState(b) {
    s := ""
    for k, v in b.OwnProps()
        s .= k "=" (IsObject(v) ? "[list]" : v) ";"
    for v in b.sheets
        s .= v ";"
    return s
}

TestEnd()
