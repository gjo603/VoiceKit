#Requires AutoHotkey v2.0
#SingleInstance Ignore
; ============================================================
;  WORKED REFERENCE: read a paginated table IN PLACE, over UIA.
;
;  Not a generator template — nothing fills this in. It is a
;  complete, load-checked body to COPY into
;  hotkeys\bodies\<YourModule>.body.ahk and edit. MCP agents can
;  read it with read_reference("web-table").
;
;  The job: a web app shows a table one page at a time (a client
;  list, a transaction register, a search result grid) with a
;  "Next" button under it. Read the header row into a column map,
;  read every row on the page, press Next, wait until the page has
;  REALLY turned, repeat — and write the rows to a CSV. Unlike
;  read_reference("web-scrape") nothing is opened, typed or
;  copied: the table is read where it is.
;
;  CONFIRM THE SHAPE FIRST. How Chromium exposes an HTML table over
;  UIA (rows as DataItem or as Custom, cells as the rows' children,
;  header cells as HeaderItem) is NOT measured here — the defaults
;  in CONFIGURE ME are a guess to check, not a fact. Look before
;  you run it, with the page showing:
;      dump_uia_tree(window="ahk_exe chrome.exe", root_id="<table id>",
;                    control_types=["Table","HeaderItem","DataItem"],
;                    show="lengths")
;  (show="lengths" prints the structure with names as [N chars], so
;  the client data stays out of the transcript). Then set ROW_TYPE,
;  HEADER_TYPE and the table lookup to what the dump shows, e.g.
;      Table [14 chars] <id=clients>
;        HeaderItem "Name"
;        DataItem [24 chars]
;  means rows are DataItems, and a row's children are its cells.
;
;  What each part is for:
;   - the page-turn check: a click on Next returns before the app
;     has redrawn, and reading at once reads the OLD page again.
;     A turn counts only when the row count or the first or last
;     row changed AND two reads 300 ms apart agree (a half-drawn
;     page reads differently twice).
;   - UiaClickEl with retryMs: a "Next" under a fading overlay or
;     a page still laying itself out is refused once and fine a
;     moment later.
;   - the seen-file: rows already saved are skipped, so pressing
;     the key again after a stop RESUMES on whatever page the app
;     shows without saving a row twice. A row is known by its page
;     (PageSignature) and its place among the identical rows on that
;     page, so two identical rows (the same date, payee and amount
;     twice in a register) are both saved - identical rows are data,
;     and the summary counts them. A page whose first or last row
;     changed since (a row added) is a new page: its rows are saved
;     again, so check the CSV after a resume on a changing list.
;   - BodyStatus / BodyStopRequested: an agent can watch it and
;     stop it between pages (read_module_status, stop_module).
;
;  WHILE IT RUNS IT CLICKS IN THE BROWSER. Say so. Stop it with
;  Esc, or from an agent with stop_module.
; ============================================================
#Include "%A_ScriptDir%\..\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\..\lib\UIA.ahk"

; ---- CONFIGURE ME (confirm every line with dump_uia_tree first) --------
BASE        := "WebTable"                      ; this module's file base
WIN         := "ahk_exe chrome.exe"            ; the window showing the table
TABLE_ID    := ""                              ; the table's AutomationId, if it has one
TABLE_NAME  := ""                              ; else a RegEx for its name ("" = the first Table)
ROW_TYPE    := UIA_TYPE_DATAITEM()             ; unmeasured guess: may be Custom (50025)
HEADER_TYPE := UIA_TYPE_HEADERITEM()           ; unmeasured guess
NEXT_REGEX  := "i)^next( page)?$"              ; the Next button's (or link's) name
MAX_PAGES   := 200                             ; stop after this many pages
WORKDIR     := A_ScriptDir "\..\..\logs\" BASE ; the CSV and the seen list
; -----------------------------------------------------------------------

BodySingleInstance(BASE)

; A test run (run_automation(test=True)) writes to %TEMP%, never to logs\;
; a dry run writes nothing, not even the folder (VkDryRun logs what it
; would have written).
if VkTestMode()
    WORKDIR := A_Temp "\" BASE "-test"
if !VkDryRun("create the folder " WORKDIR)
    EnsureDir(WORKDIR)
outFile  := WORKDIR "\rows.csv"
seenFile := WORKDIR "\seen.txt"

global gStop := false

hwnd := WinExist(WIN)
if !hwnd {
    MsgBox("No window matches " WIN " — open the page with the table first.", "Nothing to read")
    ExitApp()
}
if UiaIsWebBrowser(hwnd) && !UiaPageDocument(hwnd, &pwhy) {
    ; The page may not be in the tree yet: bring the window forward, look again.
    try WinActivate("ahk_id " hwnd)
    Sleep(800)
    if !UiaPageDocument(hwnd, &pwhy) {
        MsgBox(UiaNoPageText(), "No page to read")
        ExitApp()
    }
}

seen := Map()
if FileExist(seenFile) {
    for line in StrSplit(FileRead(seenFile, "UTF-8"), "`n", "`r")
        if (line := Trim(line)) != ""
            seen[line] := true
}

table := TableFind(hwnd, &twhy)
if !table {
    MsgBox("Couldn't find the table: " twhy, "Nothing to read")
    ExitApp()
}
cols := HeaderMap(table)
if cols.Count && !FileExist(outFile) && !VkDryRun("write the header row to " outFile)
    FileAppend(CsvLine(ColumnNames(cols)), outFile, "UTF-8")

pages := 0, saved := 0, repeats := 0, skipped := 0, why := ""
loop MAX_PAGES {
    pages := A_Index
    rows := ReadRows(table)
    BodyStatus(BASE, "page " pages " (at most " MAX_PAGES "): " rows.Length " rows, " saved " saved")
    sig := PageSignature(rows)
    keys := RowKeys(rows, sig, &same)
    repeats += same                             ; identical to an earlier row: still rows
    for i, row in rows {
        key := keys[i]
        if seen.Has(key) {
            skipped += 1                        ; saved by an earlier run
            continue
        }
        seen[key] := true
        if VkDryRun("append one row of " row.Length " cells to " outFile)
            continue
        FileAppend(CsvLine(row), outFile, "UTF-8")
        FileAppend(key "`n", seenFile, "UTF-8")
        saved += 1
    }
    if (VkDryRun("press Next and read the following pages") || StopNow())
        break
    if !TurnPage(hwnd, sig, &why)               ; no Next, Next disabled, or no change
        break
    if !(table := TableFind(hwnd, &twhy)) {      ; a page turn can rebuild the table
        why := "the table went away after the page turned: " twhy
        break
    }
}

summary := (gStop ? "stopped" : "finished") " after " pages " page" (pages = 1 ? "" : "s")
         . ", " saved " new row" (saved = 1 ? "" : "s")
         . (repeats ? ", " repeats " of the rows read identical to another on the same page (kept)" : "")
         . (skipped ? ", " skipped " already saved before (skipped)" : "")
         . (why != "" ? " (" why ")" : "")
BodyStatusDone(BASE, summary)
VkResult({pages: pages, saved: saved, identical: repeats, skipped: skipped, file: outFile, stopped_because: why})
MsgBox(summary "`n`n" outFile, "Table read")
ExitApp()

; ---------------------------------------------------------------- helpers ---

; The table: by AutomationId, else by a name pattern, else the first Table
; in the window. Each is a window-level find, so a miss's why carries the
; no-page sentence in a browser whose page isn't in the tree.
TableFind(hwnd, &why?) {
    global TABLE_ID, TABLE_NAME
    if (TABLE_ID != "")
        return UiaFindById(hwnd, TABLE_ID, 3000, 1, &why)
    if (TABLE_NAME != "")
        return UiaFindRegex(hwnd, TABLE_NAME, UIA_TYPE_TABLE(), 3000, 1, &why)
    all := UiaFindAllCond(hwnd, UiaIntCondition(UIA_PROP_CONTROLTYPE(), UIA_TYPE_TABLE()), 3000, 1, &why)
    return all.Length ? all[1] : ""
    ; Holding a cell instead (say, from UiaFindRegex on its text)? Walk UP:
    ;     UiaFindAncestorOfType(cell, UIA_TYPE_TABLE())
}

; Header text (lower case) -> column number, in the order the header cells
; come. Empty when the table has no header cells of HEADER_TYPE.
HeaderMap(table) {
    global HEADER_TYPE
    cols := Map()
    for h in UiaFindElements(table, UiaIntCondition(UIA_PROP_CONTROLTYPE(), HEADER_TYPE), 4) {
        name := StrLower(CellText(h))
        if (name != "" && !cols.Has(name))
            cols[name] := cols.Count + 1
    }
    return cols
}

; The header row for the CSV, in column order (empty when there is none).
ColumnNames(cols) {
    names := []
    Loop cols.Count
        names.Push("")
    for name, i in cols
        names[i] := name
    return names
}

; A row's cells as one text, joined by the unit separator (no cell holds
; it); an empty cell still counts, so ["", "a"] and ["a"] differ.
JoinCells(cells) {
    out := ""
    for c in cells
        out .= (A_Index > 1 ? Chr(31) : "") c
    return out
}

; One key per row, for the seen-file: the page (its signature), the row's
; place among the identical rows on that page, and its text - so two
; identical rows on one page get two keys (both are saved), and the same
; page read again after a resume gets the same keys (nothing saved twice).
; `same` = how many rows were identical to an earlier one on the page.
RowKeys(rows, sig, &same?) {
    same := 0
    keys := [], occ := Map()                    ; Map: case-sensitive, like ==
    for row in rows {
        content := JoinCells(row)
        n := occ.Has(content) ? occ[content] + 1 : 1
        occ[content] := n
        if (n > 1)
            same += 1
        keys.Push(sig Chr(30) n Chr(30) content)
    }
    return keys
}

; Every row on the page as an array of cell texts. Rows are ROW_TYPE
; elements INSIDE the table (UiaFindElements checks they really are);
; cells are each row's children in order. A row made only of header cells
; is the header row, and is left out. Reading a cell by its header:
;     row[cols["amount"]]   (Smith, James | Zebra Holdings | 1,250.00 ...)
ReadRows(table) {
    global ROW_TYPE, HEADER_TYPE
    rows := []
    for r in UiaFindElements(table, UiaIntCondition(UIA_PROP_CONTROLTYPE(), ROW_TYPE), 4) {
        cells := [], headers := 0
        c := UiaFirstChild(r)
        while (c != "") {
            if (UiaControlType(c) = HEADER_TYPE)
                headers += 1
            cells.Push(CellText(c))
            c := UiaNextSibling(c)
        }
        if (cells.Length && headers < cells.Length)
            rows.Push(cells)
    }
    return rows
}

; What a cell says: its value where it has one (an input in a cell, a link's
; address in Chrome — reported, not measured here), else its name.
CellText(el) {
    v := UiaValueOnly(el, &has)
    t := (has && v != "") ? v : UiaName(el, true)
    return Trim(StrReplace(StrReplace(t, "`r", " "), "`n", " "))
}

; What tells one page from the next: the row count and the first and last
; rows' text.
PageSignature(rows) {
    if !rows.Length
        return "0"
    return rows.Length "|" JoinCells(rows[1]) "|" JoinCells(rows[rows.Length])
}

; Press Next and wait until the page has really turned: the signature
; differs from sigBefore AND two reads 300 ms apart agree, within 10 s.
; False (with why) when there is no Next, it is disabled (the last page),
; the click is refused, or the page never changed.
TurnPage(hwnd, sigBefore, &why?) {
    global NEXT_REGEX
    why := ""
    nxt := UiaFindRegex(hwnd, NEXT_REGEX, UIA_TYPE_BUTTON(), 1500, 1, &fwhy)
    if !nxt
        nxt := UiaFindRegex(hwnd, NEXT_REGEX, UIA_TYPE_HYPERLINK(), 500, 1, &fwhy)
    if !nxt {
        why := "no Next button (" fwhy ")"
        return false
    }
    if !UiaEnabled(nxt) {
        why := "Next is disabled: the last page"
        return false
    }
    if !UiaClickEl(nxt, 2, "Left", 1, &cwhy, , 3000) {
        why := "couldn't press Next: " cwhy
        return false
    }
    deadline := A_TickCount + 10000
    while (A_TickCount < deadline) {
        Sleep(Random(250, 450))
        if StopNow()
            return false
        if !(t := TableFind(hwnd))
            continue
        ; == : exact, case included ('SMITH' and 'Smith' are different rows).
        sig := PageSignature(ReadRows(t))
        if (sig == sigBefore)
            continue
        Sleep(300)
        if (t2 := TableFind(hwnd)) && PageSignature(ReadRows(t2)) == sig
            return true
    }
    why := "the page didn't change within 10 s of pressing Next"
    return false
}

; Esc (the user is at the machine) or stop_module (an agent). True = stop.
StopNow() {
    global gStop, BASE
    if (GetKeyState("Esc", "P") || BodyStopRequested(BASE))
        gStop := true
    return gStop
}

; One CSV line: every field quoted, quotes doubled, a line break folded.
CsvLine(fields) {
    out := ""
    for f in fields
        out .= (A_Index > 1 ? "," : "") '"' StrReplace(StrReplace(f, '"', '""'), "`n", " ") '"'
    return out "`r`n"
}
