#Requires AutoHotkey v2.0
; Read-only UIA inspection probe for the MCP server (inspect_focus /
; dump_uia_tree in voicekit_writer.py). Runs as its own short-lived process
; for the same reason every UIA user here does: lib\UIA.ahk must never run
; inside the resident master, and a probe that dies takes nothing with it.
;
; Usage:
;   AutoHotkey64.exe uia_probe.ahk <outfile> focus
;   AutoHotkey64.exe uia_probe.ahk <outfile> tree <window> [maxDepth] [maxLines]
;       [nameFilter] [rootId] [rootName] [positions 0|1] [visibleOnly 0|1]
;
; <window> is an AutoHotkey WinTitle ("ahk_exe chrome.exe", a title
; substring, ...); empty means the active window. Output is UTF-8 key=value
; lines; tree mode follows the header with a blank line and the indented
; tree. A report starting "error=" is an ANSWER, not a crash — the exit code
; is 0 unless the invocation itself was malformed.
;
; The four trailing tree arguments (2026-10-14) are optional and positional
; — a missing or empty one means the old behaviour. rootId / rootName start
; the dump at the first element with that AutomationId / Name (both = an
; element with both; neither = the window), and the header then carries
; root=<the element, as a dump line names it>; a root that can't be found
; is an error= answer with the find's reason. positions=1 appends
; " @x,y wxh" to every line; visibleOnly=1 keeps only visible elements
; (lib\UIA.ahk UiaDumpSubtree).
;
; Five more (2026-12), the same rule — missing or empty = the old behaviour:
;   tree <window> ... [visibleOnly] [includeBrowserUi 0|1] [namedOnly 0|1]
;       [types] [startLine] [show names|values|lengths]
; includeBrowserUi: given at all, a real web browser's window (UiaIsWebBrowser)
; is checked for its page (UiaPageDocument, once more after 600 ms). 0 = the
; dump starts at the page's Document (header scope=page, root=<the Document>)
; and rootId / rootName are searched inside the page only; no page = an
; error= answer with UiaNoPageText. 1 = the whole window, as before, plus a
; page_why=<UiaNoPageText> header line when there is no page. namedOnly,
; types (a comma list of control type names or ids), startLine and show are
; UiaDumpTree's opts; an unknown type or show mode is an error= answer that
; names the entry's position, never its text. show=lengths redacts here, in
; the probe: every tree line, the root= line and window_title (as
; "[N chars]") carry a name only where it is the program's own caption
; (lib\UIA.ahk _UiaDumpKeepsName: buttons, menus, toolbars, check boxes,
; radio buttons, headers, scroll bars - not tabs, not inputs), and a
; nameFilter or rootName with it is an error= answer, since a match would
; confirm a hidden name. Kept as they are: window_class, window_exe and
; AutomationIds (an id can still carry data).
;
; Test seam: VOICEKIT_PROBE_AS_BROWSER=1 in the environment makes any window
; count as a web browser here (never in the library), so the page branch can
; be tested on a Win32 window. VOICEKIT_PROBE_SPENT_MS=<ms> starts the
; probe's budget (ProbeLeft, not the backstop) that much spent, as if the
; calls before the walk had been that slow.
#Include "%A_ScriptDir%\..\lib\UIA.ahk"

#SingleInstance Off
SetTitleMatchMode 2
; Never outlive the caller's wait (30 s). This is the backstop; the work is
; budgeted to end 2 s before it (ProbeLeft): the root lookup's walk gets at
; most UIA_WALK_TIME_MS and leaves the dump 8 s, and the dump gets what is
; left (at most UIA_DUMP_TIME_MS), stops its own walk there and reports
; what it saw (time_hit=1). Neither starts when too little is left for it
; (the calls before can be slow: the page lookups, a provider's FindFirst):
; a walk is then not made (its reason says so), and the dump is reported as
; cut by time with nothing seen, never one the backstop would end.
probeT0 := A_TickCount
SetTimer(() => ExitApp(3), -25000)
try probeT0 -= Max(0, Integer(EnvGet("VOICEKIT_PROBE_SPENT_MS")))
ProbeLeft() => 23000 - (A_TickCount - probeT0)

; The root lookup's walk, bounded so the dump keeps its time; "" with &wwhy
; saying so when too little is left to start one.
ProbeWalk(el, pred, &wwhy) {
    ms := Min(UIA_WALK_TIME_MS(), Max(500, ProbeLeft() - 8000), ProbeLeft() - 1000)
    if (ms < 250) {
        wwhy := "not made: the probe's time ran out first"
        return ""
    }
    return UiaFindFirstWalkBy(el, pred, UIA_SCOPE_SUBTREE(), &wwhy, ms)
}

; The dump's time: what is left, or 0 when too little is left to start one.
ProbeDumpMs() {
    left := ProbeLeft()
    return left >= 250 ? left : 0
}

if (A_Args.Length < 2)
    ExitApp(2)
outFile := A_Args[1]
mode := A_Args[2]

; One line, always: a name/value with a newline in it must not break the
; key=value format the Python side parses.
OneLine(s) {
    return StrReplace(StrReplace(s, "`r", " "), "`n", " ")
}

Report(text) {
    global outFile
    try FileDelete(outFile)
    FileAppend(text, outFile, "UTF-8")
    ExitApp(0)
}

; The element as the dump's first line names it, in the dump's show mode —
; so show=lengths redacts the root= header line exactly as it redacts the
; tree (a one-node dump: depth 0, one line).
DumpLine(el, show) {
    return OneLine(UiaDumpSubtree(el, 0, "", 1, , false, false, {show: show}))
}

; Every control type name, for the unknown-type error.
KnownTypes() {
    s := ""
    Loop 41
        s .= (s = "" ? "" : ", ") UiaControlTypeName(49999 + A_Index)
    return s
}

if !UiaAvailable()
    Report("error=UI Automation is not available on this system")

if (mode = "focus") {
    el := UiaFocused()
    if (el = "")
        Report("error=Nothing reports keyboard focus right now")
    tid := UiaControlType(el)
    out := "focused=1`n"
    out .= "name=" OneLine(UiaName(el)) "`n"
    out .= "control_type=" UiaControlTypeName(tid) "`n"
    out .= "control_type_id=" tid "`n"
    out .= "value=" OneLine(UiaValue(el)) "`n"
    out .= "automation_id=" OneLine(UiaAutomationId(el)) "`n"
    out .= "enabled=" (UiaEnabled(el) ? 1 : 0) "`n"
    r := UiaRect(el)
    out .= "rect=" (IsObject(r) ? r.x "," r.y "," r.w "," r.h : "") "`n"
    node := el
    Loop 3 {
        node := UiaParent(node)
        if (node = "")
            break
        out .= "ancestor_" A_Index "=" UiaControlTypeName(UiaControlType(node))
            . ' "' OneLine(UiaName(node)) '"' "`n"
    }
    fg := WinExist("A")
    if fg {
        try out .= "window_title=" OneLine(WinGetTitle(fg)) "`n"
        try out .= "window_class=" WinGetClass(fg) "`n"
        try out .= "window_exe=" WinGetProcessName(fg) "`n"
    }
    Report(out)
}

if (mode = "tree") {
    crit := A_Args.Length >= 3 ? A_Args[3] : ""
    maxDepth := 8, maxLines := 300, nameFilter := ""
    if (A_Args.Length >= 4 && A_Args[4] != "")
        try maxDepth := Max(1, Integer(A_Args[4]))
    if (A_Args.Length >= 5 && A_Args[5] != "")
        try maxLines := Max(1, Integer(A_Args[5]))
    if (A_Args.Length >= 6)
        nameFilter := A_Args[6]
    rootId := A_Args.Length >= 7 ? A_Args[7] : ""
    rootName := A_Args.Length >= 8 ? A_Args[8] : ""
    positions := A_Args.Length >= 9 && A_Args[9] = "1"
    visibleOnly := A_Args.Length >= 10 && A_Args[10] = "1"
    pageCheck := A_Args.Length >= 11 && A_Args[11] != ""
    pageMode := pageCheck && A_Args[11] = "0"
    namedOnly := A_Args.Length >= 12 && A_Args[12] = "1"
    typesArg := A_Args.Length >= 13 ? Trim(A_Args[13]) : ""
    startLine := 1
    if (A_Args.Length >= 14 && A_Args[14] != "")
        try startLine := Max(1, Integer(A_Args[14]))
    show := (A_Args.Length >= 15 && Trim(A_Args[15]) != "") ? StrLower(Trim(A_Args[15])) : "names"
    if !(show = "names" || show = "values" || show = "lengths")
        Report("error=Unknown show mode (expected names, values or lengths)")
    ; A name match would confirm a name that lengths mode hides.
    if (show = "lengths" && nameFilter != "")
        Report("error=name_filter can't be used with show='lengths': it would match the names that mode hides (use control_types, or show='names')")
    if (show = "lengths" && rootName != "")
        Report("error=root_name can't be used with show='lengths': it would match the names that mode hides (use root_id, or show='names')")
    if (typesArg != "") {
        for i, t in StrSplit(typesArg, ",")
            if (Trim(t) != "" && !UiaControlTypeId(Trim(t)))
                Report("error=Unknown control type (entry " i " of control_types); known: " KnownTypes())
    }
    opts := {namedOnly: namedOnly, types: typesArg, startLine: startLine, show: show}

    ; Retry briefly: the caller may have just launched the window.
    hwnd := 0
    deadline := A_TickCount + 3000
    loop {
        hwnd := (crit = "") ? WinExist("A") : WinExist(crit)
        if (hwnd || A_TickCount >= deadline)
            break
        Sleep(250)
    }
    if !hwnd
        Report("error=Window not found: " (crit = "" ? "(active window)" : OneLine(crit)))

    ; The page check (only when includeBrowserUi was given): a browser's tree
    ; can lack the page for a moment, so look twice before saying so.
    page := "", pageWhy := ""
    if (pageCheck && (UiaIsWebBrowser(hwnd) || EnvGet("VOICEKIT_PROBE_AS_BROWSER") = "1")) {
        page := UiaPageDocument(hwnd, &pwhy)
        if !page {
            Sleep(600)
            page := UiaPageDocument(hwnd, &pwhy)
        }
        if (!page && (InStr(pwhy, "no Document") = 1 || InStr(pwhy, "none with content")))
            pageWhy := UiaNoPageText()
        else if (!page && pageMode)
            Report("error=UIA cannot read that window: " OneLine(pwhy))
        if (!page && pageMode) {
            Report("error=" StrUpper(SubStr(pageWhy, 1, 1)) SubStr(pageWhy, 2)
                . ". Only the browser's own tabs and toolbars are there (include_browser_ui dumps them)")
        }
    }
    scopeEl := pageMode ? page : ""

    rootLine := ""
    if (rootId != "" || rootName != "") {
        what := rootId != "" && rootName != "" ? "AutomationId '" rootId "' and Name '" rootName "'"
              : rootId != "" ? "AutomationId '" rootId "'" : "Name '" rootName "'"
        if (rootId != "" && rootName != "")
            cond := UiaAndCondition(UiaPropCondition(UIA_PROP_AUTOMATIONID(), rootId),
                                    UiaPropCondition(UIA_PROP_NAME(), rootName))
        else if (rootId != "")
            cond := UiaPropCondition(UIA_PROP_AUTOMATIONID(), rootId)
        else
            cond := UiaPropCondition(UIA_PROP_NAME(), rootName)
        ; The fallback compares what it reads itself: an id the raw dump
        ; printed has been missed by the provider's own FindFirst (2026-12).
        pred := (n) => (rootId = "" || UiaAutomationId(n) == rootId) && (rootName = "" || UiaName(n) == rootName)
        ; ONE bounded walk at most (review 2026-12-23): it reads what it
        ; compares itself, so it also covers the walk UiaFindFirst would make
        ; for an out-of-scope answer - doing both could take two full walks.
        if scopeEl {
            hit := UiaFindFirstRaw(scopeEl, cond, UIA_SCOPE_SUBTREE(), &ferr)
            start := (hit && UiaIsWithin(hit, scopeEl)) ? hit : ""
            fwhy := ferr != "" ? "FindFirst failed: " ferr
                  : !hit ? "no match"
                  : "the provider's FindFirst returned an element OUTSIDE the start element "
                  . "(a known Chrome behaviour) — searched the start element's own subtree by walking instead"
            if !start {
                start := ProbeWalk(scopeEl, pred, &wwhy)
                if !start
                    Report("error=No element with " OneLine(what) " in the page: " OneLine(fwhy)
                        . "; a walk of the page's raw tree found none either: " OneLine(wwhy)
                        . " - the browser's own UI is left out (include_browser_ui searches the whole window)")
            }
        } else if !pageCheck {
            ; The old 10-argument call: the old lookup and error, unchanged.
            start := UiaFindCond(hwnd, cond, 3000, 1, &fwhy)
            if !start
                Report("error=No element with " OneLine(what) " in that window: " OneLine(fwhy))
        } else {
            start := UiaFindCond(hwnd, cond, 1500, 1, &fwhy)
            if (!start && InStr(fwhy, "no match") = 1) {
                start := ProbeWalk(UiaFromWindow(hwnd), pred, &wwhy)
                if !start
                    fwhy .= "; a walk of the raw tree found none either: " wwhy
            }
            if !start
                Report("error=No element with " OneLine(what) " in that window: " OneLine(fwhy))
        }
        rootLine := DumpLine(start, show)
        dumpFrom := start
    } else if scopeEl {
        rootLine := DumpLine(scopeEl, show)
        dumpFrom := scopeEl
    } else
        dumpFrom := ""                              ; the whole window
    ; Too little time left to start the dump: an answer cut by time that saw
    ; nothing, not a dump the backstop would end (review 2026-12-23).
    tree := "", stats := {visited: 0, cutAtDepth: 0, budgetHit: false, timeHit: true, linesHit: false, fingerprint: "", why: ""}
    if (opts.timeMs := ProbeDumpMs()) {
        if dumpFrom
            tree := UiaDumpSubtree(dumpFrom, maxDepth, nameFilter, maxLines, &stats, positions, visibleOnly, opts)
        else
            tree := UiaDumpTree(hwnd, maxDepth, nameFilter, maxLines, &stats, positions, visibleOnly, opts)
    }
    ; Nothing visited = the window itself couldn't be read (a filter that
    ; matched nothing still visits nodes, and is an answer, not an error).
    if (stats.visited = 0 && !stats.timeHit)
        Report("error=UIA cannot read that window" (stats.why != "" ? ": " OneLine(stats.why) : ""))
    cnt := (tree = "") ? 0 : StrSplit(tree, "`n").Length
    out := ""
    ; In lengths mode the title too is only its length (a browser's or
    ; Excel's title is the page's or the workbook's).
    try out .= "window_title=" (show = "lengths" ? "[" StrLen(WinGetTitle(hwnd)) " chars]" : OneLine(WinGetTitle(hwnd))) "`n"
    try out .= "window_class=" WinGetClass(hwnd) "`n"
    try out .= "window_exe=" WinGetProcessName(hwnd) "`n"
    if scopeEl
        out .= "scope=page`n"
    if (pageWhy != "")
        out .= "page_why=" pageWhy "`n"
    if (rootLine != "")
        out .= "root=" rootLine "`n"
    ; How complete the walk was, and what it saw (see UiaDumpTree): the
    ; writer turns these into the note that says a short answer was cut.
    out .= "max_depth=" maxDepth "`n"
    out .= "visited=" stats.visited "`n"
    out .= "cut_at_depth=" stats.cutAtDepth "`n"
    out .= "budget_hit=" (stats.budgetHit ? 1 : 0) "`n"
    out .= "time_hit=" (stats.timeHit ? 1 : 0) "`n"
    out .= "lines_hit=" (stats.linesHit ? 1 : 0) "`n"
    out .= "fingerprint=" stats.fingerprint "`n"
    out .= "lines=" cnt "`n`n" tree
    Report(out)
}

ExitApp(2)
