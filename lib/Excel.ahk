#Requires AutoHotkey v2.0
; ============================================================
;  lib\Excel.ahk — Excel through COM without the plumbing every
;  Excel automation used to copy: attach, pick a workbook, retry
;  while Excel is busy, read a range as rows, find columns and
;  tables, and a hidden instance of its own for fixtures.
;
;  WHERE TO USE IT
;  Out-of-process scripts only: a hotkey module BODY, a launch macro,
;  or a run_ahk_snippet probe —
;      #Include "%A_ScriptDir%\..\..\lib\Excel.ahk"     (a body)
;      #Include "%A_ScriptDir%\..\lib\Excel.ahk"        (a macro)
;  NEVER VoiceKit.ahk: a busy Excel holds a COM call for seconds, and
;  inside the resident master that would block every hotkey. The file
;  includes nothing and needs nothing from lib\_Common.ahk.
;
;  NOTHING THROWS to the caller (unless a function's comment says
;  so): a miss is "" / 0 / false / an empty array, and a trailing
;  &why says why ("" on success).
;
;  COM FACTS, as rules (how each is known is in brackets):
;  - A COM call made while a cell is being edited, or while Excel shows
;    a dialog, is refused with 0x800AC472 / 0x80010001 / 0x8001010A
;    until the user presses Enter or Esc. ExcelTry retries those for a
;    while; every read and write here goes through it (starting and
;    quitting a hidden instance don't). [reported by field sessions
;    2026-12: at least 7 refused calls in one session]
;  - A write through COM clears Excel's undo history: the user can't
;    Ctrl+Z what the script did, or anything they did before it. Ask
;    before writing into a workbook the user has open. [reported by
;    field sessions 2026-12]
;  - A formula written into the first cell of an EMPTY table column
;    fills the whole column (a calculated column), when
;    Application.AutoCorrect.AutoFillFormulasInLists is true. [measured
;    2026-12-23 on a hidden instance, Excel 16.0 build 20625: the
;    setting was TRUE in a new automation instance, and writing
;    =[@Amount]*2 into the first row filled every row. Field sessions
;    reported it off in theirs: read the setting, don't assume it]
;  - The FullName of a workbook synced from OneDrive / SharePoint is a
;    web address, not a path: pick a workbook by its file name
;    (ExcelWorkbook), never by FullName. [reported by field sessions
;    2026-12]
;  - COM errors reach AutoHotkey as a plain Error whose Message starts
;    "(0x800A03EC) " — the code is in the text, there is no Number.
;    [measured 2026-12-23, AutoHotkey 2.0, Excel 16.0]
;  - ComObjActive("Excel.Application") also finds a HIDDEN automation
;    instance (one a script started), and Windows offers no cheap way
;    to list every instance: ExcelAttach refuses an invisible one
;    unless asked. [measured 2026-12-23: with only a hidden instance
;    running, ComObjActive returned it]
;  - A Range's Value is a 1-based SAFEARRAY for more than one cell and
;    a bare value for one cell; an empty cell is "" and a date comes
;    back as text in the PC's short date form. ExcelGrid makes both a
;    list of rows. [measured 2026-12-23]
;  - An error cell (#N/A, #DIV/0!, #REF!...) comes back as a VT_ERROR
;    ComValue, alone or inside the SAFEARRAY, and String() of it throws.
;    ExcelGrid and ExcelGridFrom turn it into Excel's own text ("#N/A"),
;    so a grid holds only text, numbers and "" (a cell whose TEXT is
;    "#N/A" reads the same). A currency cell comes back as text too.
;    [measured 2026-12-23 on a hidden instance: =NA() gave vt 10, value
;    0x800A07FA; =1/0 gave 0x800A07D7]
;  - Releasing every reference ends a hidden instance after Quit; a
;    workbook object the caller still holds keeps EXCEL.EXE alive.
;    ExcelQuit waits for the process and ends it if needed. [measured
;    2026-12-23: gone within 2 s once all were released; still running
;    1.5 s after Quit while a workbook reference was held]
;  - Never attach to the user's Excel for a test: start ExcelHidden,
;    write a made-up workbook with ExcelFixture under %TEMP%, and
;    ExcelQuit it in a finally.
;  - dump_uia_tree on an Excel grid shows cell addresses, not values:
;    read cells through COM (ExcelGrid).
; ============================================================

; ---- errors and retries ----

; The HRESULT a COM failure carries, as 0xXXXXXXXX: from an Error's Number
; (an OSError, or a test's fake) or from the "(0x........)" its Message
; starts with (what AutoHotkey's COM errors give). A bare number is taken as
; the code itself.
; Returns the code as a non-negative integer, or 0 when there is none.
ExcelErrorCode(err) {
    if (err is Integer)
        return err & 0xFFFFFFFF
    if !IsObject(err)
        return RegExMatch(String(err), "\(?0x([0-9A-Fa-f]{8})\)?", &m) ? Integer("0x" m[1]) : 0
    try {
        if (err.HasProp("Number") && err.Number is Integer && (err.Number & 0x80000000))
            return err.Number & 0xFFFFFFFF
    }
    try {
        if RegExMatch(err.Message, "^\s*\(0x([0-9A-Fa-f]{8})\)", &m)
            return Integer("0x" m[1])
    }
    return 0
}

; True for the codes Excel answers while it is busy (a cell being edited, a
; dialog open, a recalculation): 0x80010001 RPC_E_CALL_REJECTED, 0x8001010A
; RPC_E_SERVERCALL_RETRYLATER, 0x800AC472 (Excel's own "busy" code).
; Returns true when `err` (an Error, a code or text) is one of them, else
; false.
ExcelIsBusy(err) {
    code := ExcelErrorCode(err)
    return code = 0x80010001 || code = 0x8001010A || code = 0x800AC472
}

; A plain sentence for a COM failure from Excel, for a status line or a
; popup. Known codes get a sentence of their own; any other error is
; "Excel call failed: " plus the first line of its message.
; Returns the sentence; "" when `err` is "" or 0.
ExcelErrorText(err) {
    if !IsObject(err) && (err = "" || err = 0)
        return ""
    code := ExcelErrorCode(err)
    switch code {
        case 0x800AC472, 0x80010001, 0x8001010A:
            return "Excel is busy: a cell is being edited or a dialog is open (press Enter or Esc in Excel, then try again)."
        case 0x800401E3:
            return "Excel isn't running."
        case 0x800401F3:
            return "Excel isn't installed on this PC (no Excel.Application)."
        case 0x80080005:
            return "Excel could not be started."
        case 0x800706BA, 0x80010108, 0x800706BE:
            return "Excel closed or stopped responding while it was being used."
        case 0x8002000B:
            return "Excel has no item with that name or number (a sheet, workbook or table)."
        case 0x800A03EC:
            return "Excel refused the call: a bad range address, a protected sheet, or a value it can't take."
        case 0x80020005:
            return "Excel got a value of the wrong type."
    }
    msg := ""
    try msg := IsObject(err) ? (err.HasProp("Message") ? String(err.Message) : "") : String(err)
    parts := StrSplit(msg, "`n")                   ; an empty message gives no parts at all
    msg := parts.Length ? Trim(parts[1], " `t`r") : ""
    return "Excel call failed: " (msg != "" ? msg : Format("0x{:08X}", code)) (SubStr(msg, -1) = "." ? "" : ".")
}

; Call fn() (no arguments) and retry while Excel is busy (ExcelIsBusy),
; every 200 ms until timeoutMs has passed; any other error stops at once.
; fn may make several COM calls; when one is refused the whole fn runs
; again, so keep a retried fn to reads or to writes that can be repeated.
; Returns fn's value, or "" when it failed or Excel stayed busy, with &why
; then holding ExcelErrorText's sentence ("" on success — test &why, not the
; value, when fn may return "").
ExcelTry(fn, timeoutMs := 5000, &why := "") {
    why := "", start := A_TickCount
    loop {
        try
            return fn()
        catch as e {
            if (ExcelIsBusy(e) && A_TickCount - start < timeoutMs) {
                Sleep(200)
                continue
            }
            why := ExcelErrorText(e)
            return ""
        }
    }
}

; ---- the user's Excel ----

; The running Excel (ComObjActive), retried while it is busy (about 2 s).
; Windows hands back ONE registered instance and can't cheaply list the
; others; by default an invisible one (an automation instance some script
; started, not the user's window) is refused. Pass visibleOnly := false to
; accept it.
; Returns the Excel.Application object, or "" with &why saying why (Excel
; isn't running, it is busy, only a hidden instance is running).
ExcelAttach(visibleOnly := true, &why := "") {
    app := ExcelTry(() => ComObjActive("Excel.Application"), 2000, &why)
    if !IsObject(app) {
        if (why = "")
            why := "Excel isn't running."
        return ""
    }
    if visibleOnly {
        vis := ExcelTry(() => app.Visible, 2000, &why)
        if (why != "")
            return ""
        if !vis {
            why := "The Excel that is running is a hidden one (started by a script), not the user's window."
            return ""
        }
    }
    return app
}

; A workbook open in `app`, by its FILE NAME, caseless ("Report.xlsx"; a
; path or a web address is cut to the part after its last \ or /). A name
; without its extension matches when exactly one open workbook has it.
; By name, because a synced workbook's FullName is a web address.
; Returns the Workbook object, or "" with &why saying why (none open, no
; such name, two match, Excel busy).
ExcelWorkbook(app, fileName, &why := "") {
    why := ""
    want := IsObject(fileName) ? "" : RegExReplace(Trim(fileName), "^.*[\\/]")
    if (want = "") {
        why := "No workbook name was given."
        return ""
    }
    found := ExcelTry(() => _ExcelFindWorkbook(app, want), 5000, &why)
    if (why != "")
        return ""
    if (found.count = 0) {
        why := found.open ? "No open workbook is called '" want "'." : "Excel has no workbook open."
        return ""
    }
    if (found.count > 1) {
        why := found.count " open workbooks match '" want "': give the name with its extension."
        return ""
    }
    return found.wb
}

; ExcelWorkbook's search, inside its ExcelTry: {count, wb, open}.
_ExcelFindWorkbook(app, want) {
    exact := "", loose := [], open := 0
    for wb in app.Workbooks {
        open += 1
        nm := wb.Name
        if (nm = want)
            exact := wb
        else if (RegExReplace(nm, "\.[^.\\/]*$") = want)
            loose.Push(wb)
    }
    if IsObject(exact)
        return {count: 1, wb: exact, open: open}
    return {count: loose.Length, wb: loose.Length = 1 ? loose[1] : "", open: open}
}

; ---- reading ----

; A Range's Value (or any value shaped like one) as a list of rows: a
; SAFEARRAY of any base becomes an Array of row Arrays, 1-based; a single
; value (an empty cell's "" included) becomes [[value]], and an Array is
; taken as rows already (its cells as they are). An error cell (a VT_ERROR
; ComValue) becomes Excel's text for it: "#N/A", "#DIV/0!", "#REF!", ...,
; "#ERROR!" for a code Excel doesn't name. No COM call is made.
; Returns the rows (an Array of Arrays), never "".
ExcelGridFrom(value) {
    if (value is ComObjArray) {
        rows := []
        r0 := value.MinIndex(1)
        if (_ExcelDims(value) = 1) {                   ; one dimension: one row
            row := []
            loop value.MaxIndex(1) - r0 + 1
                row.Push(_ExcelCell(value[r0 + A_Index - 1]))
            return [row]
        }
        c0 := value.MinIndex(2)
        loop value.MaxIndex(1) - r0 + 1 {
            r := r0 + A_Index - 1, row := []
            loop value.MaxIndex(2) - c0 + 1
                row.Push(_ExcelCell(value[r, c0 + A_Index - 1]))
            rows.Push(row)
        }
        return rows
    }
    if (value is Array)
        return value
    return [[_ExcelCell(value)]]
}

; One cell's value from Range.Value: a VT_ERROR ComValue as Excel's text for
; it (the codes are Excel's xlErr* constants), anything else unchanged.
_ExcelCell(v) {
    if !(v is ComValue) || (v is ComObjArray)
        return v
    try {
        if (ComObjType(v) != 0xA)
            return v
        code := ComObjValue(v) & 0xFFFFFFFF
        if ((code & 0xFFFF0000) = 0x800A0000)
            switch code & 0xFFFF {                     ; xlErr* (decimal, as Excel documents them)
                case 2000: return "#NULL!"
                case 2007: return "#DIV/0!"
                case 2015: return "#VALUE!"
                case 2023: return "#REF!"
                case 2029: return "#NAME?"
                case 2036: return "#NUM!"
                case 2042: return "#N/A"
                case 2043: return "#GETTING_DATA"
                case 2045: return "#SPILL!"
                case 2046: return "#CONNECT!"
                case 2047: return "#BLOCKED!"
                case 2048: return "#UNKNOWN!"
                case 2049: return "#FIELD!"
                case 2050: return "#CALC!"
            }
        return "#ERROR!"
    }
    return v
}

; `v` as header text: a string or number as it is, an error cell as its text
; (_ExcelCell), any other object as "".
_ExcelText(v) {
    v := _ExcelCell(v)
    return IsObject(v) ? "" : String(v)
}

; The number of dimensions of a SAFEARRAY.
_ExcelDims(arr) {
    return DllCall("oleaut32\SafeArrayGetDim", "ptr", ComObjValue(arr), "uint")
}

; A range's values in one COM call (Range.Value), as ExcelGridFrom's rows —
; a single cell included. `rng` is a Range object (ws.UsedRange,
; ws.Range("A1:D20"), a table's .Range).
; Returns the rows (each cell text, a number or "", an error cell as its text
; such as "#N/A", a date as text), or an empty array with &why saying why
; (Excel busy, not a range).
ExcelGrid(rng, &why := "") {
    v := ExcelTry(() => rng.Value, 5000, &why)
    return (why != "") ? [] : ExcelGridFrom(v)
}

; Header text -> column number for one row of a grid (ExcelGrid's rows),
; caseless, the text trimmed; blank headers are skipped and the first of two
; equal headers wins. An error cell counts by its text ("#REF!"); any other
; object in the row counts as blank.
; Returns a Map (CaseSense off), empty when the row doesn't exist.
ExcelHeaderMap(grid, row := 1) {
    m := Map()
    m.CaseSense := "Off"
    if !(grid is Array) || !IsInteger(row) || row < 1 || row > grid.Length || !(grid[Integer(row)] is Array)
        return m
    for i, v in grid[Integer(row)] {
        h := Trim(_ExcelText(v), " `t`r`n")
        if (h != "" && !m.Has(h))
            m[h] := i
    }
    return m
}

; A table (ListObject) by name, caseless, on any sheet of the workbook.
; Returns the ListObject, or "" with &why saying why (no table by that name,
; Excel busy).
ExcelTable(wb, name, &why := "") {
    if IsObject(name) || Trim(name) = "" {
        why := "No table name was given."
        return ""
    }
    t := ExcelTry(() => _ExcelFindTable(wb, name), 5000, &why)
    if (why != "")
        return ""
    if !IsObject(t) {
        why := "No table called '" name "' is in this workbook."
        return ""
    }
    return t
}

; ExcelTable's search, inside its ExcelTry: the ListObject or "".
_ExcelFindTable(wb, name) {
    for ws in wb.Worksheets
        for lo in ws.ListObjects
            if (lo.Name = name)
                return lo
    return ""
}

; ---- column letters ----

; A column number as its letters: 1 -> "A", 27 -> "AA", 16384 -> "XFD".
; Returns the letters, or "" for anything that is not a whole number from 1
; to 16384 (Excel's last column).
ExcelColLetter(n) {
    if !(n is Integer) && !(IsNumber(n) && Integer(n) = n)
        return ""
    n := Integer(n)
    if (n < 1 || n > 16384)
        return ""
    s := ""
    while (n > 0) {
        r := Mod(n - 1, 26)
        s := Chr(65 + r) s
        n := (n - 1 - r) // 26
    }
    return s
}

; A column's letters as its number, caseless, a leading $ allowed: "A" -> 1,
; "xfd" -> 16384.
; Returns the number, or 0 for anything else (digits, a cell address, past
; XFD).
ExcelColNumber(s) {
    if IsObject(s)
        return 0
    s := RegExReplace(Trim(String(s)), "^\$")
    if !RegExMatch(s, "i)^[A-Z]{1,3}$")
        return 0
    n := 0
    loop parse StrUpper(s)
        n := n * 26 + Ord(A_LoopField) - 64
    return n <= 16384 ? n : 0
}

; ---- a hidden instance of its own (fixtures, tests, batch work) ----

; Start a NEW Excel that nobody sees: invisible, no alerts, no events, and
; macros in any file it opens disabled (AutomationSecurity 3). It is never
; the user's Excel, and the check fails closed: the EXCEL.EXE processes are
; listed before and after, and the instance is used only when its process
; is in the second list and not the first, is an EXCEL.EXE, and is
; invisible, not under the user's control and has no workbook open. When
; the first list can't be made nothing is started; any other refusal only
; releases the object (never Quit, never ends a process), which ends a new
; automation instance by itself. Quit it with ExcelQuit in a finally.
; Returns {app, pid} (the Excel.Application and its process id; the handle
; also holds that process open for ExcelQuit), or "" with
; &why saying why (Excel isn't installed, couldn't start, the processes
; couldn't be listed, not provably a new process).
ExcelHidden(&why := "") {
    why := ""
    before := _ExcelPids()
    if !(before is Map) {
        why := "The running Excel processes couldn't be listed, so a new Excel couldn't be told from the user's; none was started."
        return ""
    }
    try
        app := ComObject("Excel.Application")
    catch as e {
        why := ExcelErrorText(e)
        return ""
    }
    pid := 0
    try {
        prev := A_DetectHiddenWindows
        DetectHiddenWindows(true)
        try pid := WinGetPID("ahk_id " app.Hwnd)
        finally DetectHiddenWindows(prev)
    }
    ; A handle on the process, opened now: while it is held Windows never
    ; gives the id to another process, and ExcelQuit waits on and ends only
    ; it. The COM calls below succeed only while the instance is alive, so the
    ; handle is provably its process, not a later one with the same id.
    proc := pid ? _ExcelProcess(pid) : ""
    after := pid ? _ExcelPids() : ""
    if (!pid || before.Has(pid) || !(after is Map) || !after.Has(pid) || !_ExcelPidIsExcel(pid) || !proc.handle) {
        why := !pid ? "The new Excel's process could not be found; it was left alone."
             : before.Has(pid) ? "Windows handed back an Excel that was already running; it was left alone."
             : !proc.handle ? "The new Excel's process couldn't be opened; it was left alone."
             : "The new Excel couldn't be proven to be a new EXCEL.EXE (the process list failed or didn't show it); it was left alone."
        app := "", proc := ""
        return ""
    }
    fresh := false                                  ; what a new automation instance looks like
    try fresh := !app.Visible && !app.UserControl && app.Workbooks.Count = 0 && !proc.Ended()
    if !fresh {
        proc := ""
        why := "The new Excel was visible, under the user's control or had a workbook open; it was left alone."
        app := ""
        return ""
    }
    for prop, val in Map("Visible", false, "DisplayAlerts", false, "EnableEvents", false
        , "AskToUpdateLinks", false, "AutomationSecurity", 3)
        try app.%prop% := val
    return {app: app, pid: pid, vkHidden: true, vkProc: proc}
}

; A handle on one process (SYNCHRONIZE | PROCESS_TERMINATE), closed when the
; object is released; .handle is 0 when it couldn't be opened. Holding it
; keeps the process id from being reused, and Ended / Wait / End act on the
; handle only, never on the id. The suite builds one on a throwaway process.
class _ExcelProcess {
    __New(pid) {
        this.handle := 0
        try this.handle := DllCall("OpenProcess", "uint", 0x00100001, "int", 0, "uint", pid, "ptr")
    }
    __Delete() {
        if this.handle
            DllCall("CloseHandle", "ptr", this.handle)
        this.handle := 0
    }
    ; True once the process has ended (WAIT_OBJECT_0); a failed wait is not "ended".
    Ended() => this.handle && DllCall("WaitForSingleObject", "ptr", this.handle, "uint", 0, "uint") = 0
    ; Wait up to ms for it to end, polling so the script stays responsive.
    Wait(ms) {
        t0 := A_TickCount
        loop {
            if this.Ended()
                return true
            if (A_TickCount - t0 >= ms)
                return false
            Sleep(50)
        }
    }
    End() => this.handle && DllCall("TerminateProcess", "ptr", this.handle, "uint", 1)
}

; The process ids of every EXCEL.EXE now running, as a Map; "" when the
; list can't be made (WMI failed). A test makes it fail through a function
; called _ExcelPidsSeam (looked up by name, so inert without one): when it
; returns true the list fails.
_ExcelPids() {
    try {
        if %"_ExcelPidsSeam"%()
            return ""
    }
    pids := Map()
    try {
        for p in ComObjGet("winmgmts:").ExecQuery("SELECT ProcessId FROM Win32_Process WHERE Name='EXCEL.EXE'")
            pids[p.ProcessId] := true
    } catch
        return ""
    return pids
}

; End a hidden instance from ExcelHidden: close its workbooks without
; saving, Quit, drop the handle's reference, wait up to waitMs for its
; process, and end that process if it is still there (a workbook or sheet
; object the caller still holds keeps it alive). Only a handle from
; ExcelHidden is accepted: it never quits the user's Excel. It waits on and
; ends only the process handle ExcelHidden opened, never a process id, so an
; id Windows has since given to another program (the user's own Excel) is
; never touched; the handle is released once the process is gone.
; Returns true when the process is gone (&why "" — or a note that it had to
; be ended), false when it is left over (&why names its process id; the
; handle is kept, so a second ExcelQuit can try again) or the handle is not
; one from ExcelHidden.
ExcelQuit(h, waitMs := 5000, &why := "") {
    why := ""
    if !IsNumber(waitMs) || waitMs < 0
        waitMs := 5000
    if !IsObject(h) || !h.HasProp("vkHidden") || !h.HasProp("pid") || !h.pid
        || !h.HasProp("vkProc") || !(h.vkProc is _ExcelProcess) || !h.vkProc.handle {
        why := "Not a hidden instance from ExcelHidden; nothing was quit."
        return false
    }
    pid := h.pid, proc := h.vkProc
    if IsObject(h.app) {
        app := h.app
        loop 50 {                                       ; never enumerate a collection being emptied
            try {
                if (app.Workbooks.Count = 0)
                    break
                app.Workbooks(1).Close(false)
            } catch
                break
        }
        try app.Quit()
        app := ""
        h.app := ""
    }
    if proc.Wait(waitMs) {
        h.pid := 0, h.vkProc := ""
        return true
    }
    proc.End()
    if proc.Wait(3000) {
        h.pid := 0, h.vkProc := ""
        why := "Excel didn't exit within " Round(waitMs / 1000, 1) " s (something still held a reference to it); its process was ended."
        return true
    }
    why := "A hidden Excel is left over: process " pid " would not end."
    return false
}

; True when process `pid` is still an EXCEL.EXE (not a reused id).
_ExcelPidIsExcel(pid) {
    try return ProcessGetName(pid) = "EXCEL.EXE"
    return false
}

; Write a small made-up workbook with a hidden instance from ExcelHidden:
; `headers` (an Array) in row 1 of the first sheet, `rows` (an Array of
; Arrays) below, optionally made a table called tableName, saved as .xlsx at
; `path` and closed. The path must be a new file under %TEMP% (it never
; replaces a file and never writes elsewhere); its folder must exist. The
; path is made canonical first (GetFullPathNameW: "..", ".", trailing dots
; and spaces, forward slashes; then the long form of an 8.3 name), and a
; folder that is a link (a junction or symbolic link) between %TEMP% and the
; file is refused, so no spelling of the path leads out of %TEMP%. Use
; neutral sample names (Smith, James, Zebra Holdings, Example Ltd), never a
; client's data.
; Returns the saved file's full path, or "" with &why saying why (not a
; hidden instance, a path outside %TEMP% or already there, Excel's error).
ExcelFixture(h, path, headers, rows, tableName := "", &why := "") {
    why := ""
    if !IsObject(h) || !h.HasProp("vkHidden") || !IsObject(h.app) {
        why := "Not a hidden instance from ExcelHidden; nothing was written."
        return ""
    }
    canon := IsObject(path) ? "" : _ExcelFullPath(path)
    if !RegExMatch(canon, "i)\.xlsx$") {
        why := "A fixture workbook's name must end in .xlsx."
        return ""
    }
    SplitPath(canon, &fname, &dir)
    if RegExMatch(fname, "[<>:`"|?*]") {
        why := "A fixture workbook's name can't hold < > : `" | ? *."
        return ""
    }
    full := _ExcelLongPath(dir)
    tmp := _ExcelLongPath(A_Temp)
    if (full = "" || !DirExist(full)) {
        why := "The fixture's folder doesn't exist."
        return ""
    }
    if (tmp = "" || !(full = tmp || SubStr(full, 1, StrLen(tmp) + 1) = tmp "\")) {
        why := "A fixture workbook goes under %TEMP%, nowhere else."
        return ""
    }
    p := full                                       ; no link between %TEMP% and the file
    while (StrLen(p) > StrLen(tmp)) {
        attr := ""
        try attr := FileGetAttrib(p)
        if (attr = "" || InStr(attr, "L")) {
            why := "A fixture workbook goes under %TEMP%, nowhere else (not through a linked folder)."
            return ""
        }
        p := RegExReplace(p, "\\[^\\]*$")
    }
    target := full "\" fname
    if FileExist(target) {
        why := "A file of that name is already there; a fixture never replaces one."
        return ""
    }
    if !(headers is Array) || headers.Length = 0 || !(rows is Array) {
        why := "headers must be a non-empty Array and rows an Array of Arrays."
        return ""
    }
    app := h.app
    wb := ExcelTry(() => app.Workbooks.Add(), 10000, &why)
    if (why != "")
        return ""
    try {
        nCols := headers.Length
        for r in rows
            if (r is Array && r.Length > nCols)
                nCols := r.Length
        arr := ComObjArray(0xC, rows.Length + 1, nCols)        ; VT_VARIANT
        for i, v in headers
            arr[0, i - 1] := v
        for ri, r in rows
            if (r is Array)
                for ci, v in r
                    arr[ri, ci - 1] := v
        ws := wb.Worksheets(1)
        rng := ws.Range("A1").Resize(rows.Length + 1, nCols)
        ExcelTry(() => rng.Value := arr, 5000, &why)
        if (why = "" && tableName != "")
            ExcelTry(() => ws.ListObjects.Add(1, rng, , 1).Name := tableName, 5000, &why)
        if (why = "")
            ExcelTry(() => wb.SaveAs(target, 51), 10000, &why)    ; xlOpenXMLWorkbook
    } catch as e
        why := ExcelErrorText(e)
    try wb.Close(false)
    rng := "", ws := "", wb := ""
    return (why = "" && FileExist(target)) ? target : ""
}

; `p` made canonical (GetFullPathNameW: absolute, "." and ".." gone,
; trailing dots and spaces dropped, / as \); "" when that fails.
_ExcelFullPath(p) {
    if (p = "")
        return ""
    n := DllCall("GetFullPathNameW", "str", p, "uint", 0, "ptr", 0, "ptr", 0, "uint")
    if !n
        return ""
    buf := Buffer(n * 2 + 2, 0)
    if !DllCall("GetFullPathNameW", "str", p, "uint", n + 1, "ptr", buf, "ptr", 0, "uint")
        return ""
    return StrGet(buf)
}

; `p` canonical (_ExcelFullPath) and in long form, no trailing backslash; ""
; when it doesn't exist.
_ExcelLongPath(p) {
    p := RTrim(_ExcelFullPath(p), "\")
    if (p = "")
        return ""
    n := DllCall("GetLongPathNameW", "str", p, "ptr", 0, "uint", 0, "uint")
    if !n
        return ""
    buf := Buffer(n * 2 + 2, 0)
    DllCall("GetLongPathNameW", "str", p, "ptr", buf, "uint", n + 1, "uint")
    return RTrim(StrGet(buf), "\")
}

; ---- what Excel is doing ----

; A snapshot of an Excel instance (the running one when app is "", through
; ExcelAttach), read only: {version, build, visible, ready, busy,
; calculation ("automatic" / "manual" / "semiautomatic" / "" with no
; workbook open), activeWorkbook, workbooks: [{name, location ("local" /
; "web" / "unsaved"), sheets (an Array of names), activeSheet, selection (an
; address, "" when no range is selected), windows, saved, autoSave (only
; where Excel has the property)}]}. Paths and web addresses are left out:
; a workbook's name is enough to pick it with ExcelWorkbook. Edit mode
; can't be asked directly: a refused call (ExcelIsBusy) or Ready false is
; reported as busy true, and nothing else is read then.
; Returns the object, or "" with &why saying why (Excel isn't running, a
; hidden one only); when Excel is busy the object has busy true and &why the
; busy sentence.
ExcelState(app := "", &why := "") {
    why := ""
    if !IsObject(app) {
        app := ExcelAttach(true, &why)
        if !IsObject(app)
            return ""
    }
    st := {version: "", build: "", visible: "", ready: "", busy: false, calculation: ""
        , activeWorkbook: "", workbooks: []}
    try {
        st.version := app.Version
        st.build := app.Build
        st.visible := app.Visible ? true : false
        st.ready := app.Ready ? true : false
    } catch as e {
        if ExcelIsBusy(e) {
            st.busy := true
            why := ExcelErrorText(e)
            return st
        }
        why := ExcelErrorText(e)
        return ""
    }
    if !st.ready {
        st.busy := true
        why := ExcelErrorText(0x800AC472)
        return st
    }
    try {
        switch app.Calculation {
            case -4105: st.calculation := "automatic"
            case -4135: st.calculation := "manual"
            case 2: st.calculation := "semiautomatic"
        }
    }
    try st.activeWorkbook := app.ActiveWorkbook.Name
    try {
        for wb in app.Workbooks
            st.workbooks.Push(_ExcelBookState(wb))
    } catch as e {
        st.busy := ExcelIsBusy(e)
        why := ExcelErrorText(e)
    }
    return st
}

; One workbook of ExcelState; a field Excel won't give stays "".
_ExcelBookState(wb) {
    b := {name: "", location: "", sheets: [], activeSheet: "", selection: "", windows: 0, saved: ""}
    try b.name := wb.Name
    try {
        full := wb.FullName, path := wb.Path
        b.location := (path = "") ? "unsaved" : (full ~= "i)^https?://") ? "web" : "local"
    }
    try {
        for ws in wb.Worksheets
            b.sheets.Push(ws.Name)
    }
    try b.activeSheet := wb.ActiveSheet.Name
    try b.windows := wb.Windows.Count
    try b.selection := wb.Windows(1).RangeSelection.Address
    try b.saved := wb.Saved ? true : false
    try b.autoSave := wb.AutoSaveOn ? true : false
    return b
}
