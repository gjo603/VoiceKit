#Requires AutoHotkey v2.0
; Exercises lib\Browser.ahk against a pretend browser in ANOTHER process
; (browser-selftest-target.ahk) — never a real one. Each check restages a
; real incident from the web-scraping session: the stranded-omnibox
; grab, the query-into-Google keystroke leak, the blind type-then-Enter.
#Include "%A_ScriptDir%\..\lib\Browser.ahk"

#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("browser-selftest")

; ---- bring up the pretend browser, pinned to its fresh PID ------------
; BrowserWindows is a before/after diff by design (BrowserOpenWindow), so
; the list is taken before the target exists, by the exe it will run as.
ahkExe := ""
SplitPath(A_AhkPath, &ahkExe)
winsBefore := BrowserWindows(ahkExe)
if !(hwnd := TargetLaunch("browser-selftest-target.ahk", "VKBrowserTarget_ZZ"))
    ExitApp(1)
Say("target up, hwnd=" hwnd)

; ---- BrowserWindows / BrowserOpenWindow (2026-12) ----------------------
; A real browser is never started here: BrowserOpenWindow is checked only
; on the paths that refuse before anything runs.
Say("about to: BrowserWindows")
InList(list, h) {
    for x in list
        if (x = h)
            return true
    return false
}
winsAfter := BrowserWindows(ahkExe)
Check("BrowserWindows lists the new window by its program", InList(winsAfter, hwnd) && !InList(winsBefore, hwnd),
    winsBefore.Length " before, " winsAfter.Length " after")
Check("...and nothing for a program with no windows", BrowserWindows("no-such-browser-zz.exe").Length = 0)
Say("about to: BrowserOpenWindow refusals (nothing is started)")
; Review 2026-12-23: every refusal check passes an exe that can't exist,
; so even a broken guard starts nothing (never the user's own browser).
; The url is checked first, so these still prove the url refusal.
noExe := "no-such-browser-zz.exe"
Check("a url that isn't http(s) is refused",
    BrowserOpenWindow("file:///C:/x.html", noExe, 500, &whyO) = 0 && InStr(whyO, "refused: the url") = 1, whyO)
Check("...so is one with a quote or a line break",
    BrowserOpenWindow('https://example.com/a"b', noExe, 500, &whyO) = 0 && InStr(whyO, "refused: the url") = 1
    && BrowserOpenWindow("https://example.com/`n", noExe, 500, &whyO) = 0, whyO)
Check("...and an exe that isn't a browser it knows",
    BrowserOpenWindow("https://example.com/", noExe, 500, &whyO) = 0 && InStr(whyO, "refused: not a browser") = 1, whyO)
; The command line it would run, split the way the browser splits it
; (CommandLineToArgvW): the url must arrive as ONE argument, unchanged,
; whatever it ends with.
ArgvOf(cmd) {
    p := DllCall("shell32\CommandLineToArgvW", "str", cmd, "int*", &n := 0, "ptr")
    out := []
    Loop n
        out.Push(StrGet(NumGet(p, (A_Index - 1) * A_PtrSize, "ptr"), "UTF-16"))
    DllCall("LocalFree", "ptr", p)
    return out
}
okArgv := true, badUrl := ""
for u in ["https://host/path\", "https://host/p\\", "https://host/a b ", "https://host/?a=1&b=%PATH%", "https://host/x\y"] {
    av := ArgvOf(_BrowserOpenCmd(noExe, "--new-window", u))
    if !(av.Length = 3 && av[1] == noExe && av[2] == "--new-window" && av[3] == u)
        okArgv := false, badUrl .= " [" u "]"
}
Check("the url reaches the browser as one argument, a trailing backslash, space, & or % included", okArgv, badUrl)

; ---- BrowserUrl -------------------------------------------------------
A_Clipboard := "sentinel-clip-zz"
Say("about to: BrowserUrl")
url := BrowserUrl(hwnd)
Check("BrowserUrl reads the omnibox", url = "https://example.com/things", "got '" url "'")
Check("...and restores the clipboard", A_Clipboard = "sentinel-clip-zz")
Check("BrowserUrl of a dead hwnd is empty", BrowserUrl(0) = "")

; ---- BrowserGrabPage: plain, then the stranded-omnibox incident -------
Say("about to: BrowserGrabPage (focus on the page)")
txt := BrowserGrabPage(hwnd)
Check("grab returns the page text", InStr(txt, "line 3 of the pretend page") > 0)
Check("grab is longer than the URL threshold", StrLen(txt) >= 400, StrLen(txt) " chars")
Check("...and restores the clipboard", A_Clipboard = "sentinel-clip-zz")

Say("about to: BrowserGrabPage with focus STRANDED in the omnibox")
; Strand it the way real life does — ^l, the URL-reading keystroke, which
; leaves keyboard focus sitting in the omnibox. (Not ControlFocus: passing
; a control HWND there throws on a miss, and an uncaught throw in a test
; pops a modal dialog that reads as a timeout rather than a failure.)
if BrowserActivate(hwnd) {
    BrowserSend("^l")
    Sleep(300)
}
txt := BrowserGrabPage(hwnd)
Check("the strand is detected and retried past", InStr(txt, "line 3 of the pretend page") > 0,
    "got '" SubStr(txt, 1, 60) "...'")

Check("BrowserLooksLikeUrlOnly flags a bare URL",
    BrowserLooksLikeUrlOnly("https://example.com/x?y=1", 400) = true)
Check("BrowserLooksLikeUrlOnly passes real text",
    BrowserLooksLikeUrlOnly(txt, 400) = false)

; ---- BrowserEnsureDomain ---------------------------------------------
Say("about to: BrowserEnsureDomain (already there)")
t0 := A_TickCount
Check("already-on-domain is true", BrowserEnsureDomain(hwnd, "example.com") = true)
Check("...and quick about it", A_TickCount - t0 < 6000, (A_TickCount - t0) " ms")

Say("about to: BrowserEnsureDomain (must navigate)")
Check("navigation reaches the domain", BrowserEnsureDomain(hwnd, "other.org/page", 8000) = true)
Check("the pretend browser really navigated", InStr(TargetState("omni"), "other.org") > 0,
    "omni='" TargetState("omni") "'")

Say("about to: BrowserEnsureDomain (site can't be reached)")
Check("an unreachable domain comes back false",
    BrowserEnsureDomain(hwnd, "unreachable.zzz", 3000) = false)
Check("empty fragment is refused", BrowserEnsureDomain(hwnd, "  ") = false)

; ---- BrowserTypeVerified ---------------------------------------------
Say("about to: BrowserTypeVerified into the Search field")
Check("typing into a real field verifies true",
    BrowserTypeVerified(hwnd, "Search", "hello world search") = true)
Check("the field really holds the text", TargetState("search", "hello world search") = "hello world search",
    "got '" TargetState("search") "'")
Check("...and restores the clipboard", A_Clipboard = "sentinel-clip-zz")

Say("about to: BrowserTypeVerified into a read-only field (must fail honestly)")
Check("a field that ignores typing verifies false",
    BrowserTypeVerified(hwnd, "Locked", "nope") = false)

Say("about to: BrowserTypeVerified where the text lands in ANOTHER control")
Check("text that landed elsewhere verifies false, even though the target is empty",
    BrowserTypeVerified(hwnd, "Decoy", "misdirected zz") = false)
Check("...it really did land elsewhere (the staging worked)",
    TargetState("sink", "misdirected zz") = "misdirected zz", "sink='" TargetState("sink") "'")
Check("...and the clipboard survived that too", A_Clipboard = "sentinel-clip-zz")

Say("about to: BrowserTypeVerified on a missing field")
Check("a missing field is false, not an error",
    BrowserTypeVerified(hwnd, "No Such Field Zz", "x", 800) = false)

; ---- templates\web-table-body.ahk (review 2026-12-23) -------------------
; A body can't be run here (it clicks in a browser and writes logs\), so its
; pure helpers are LIFTED into a %TEMP% child, and the two one-line rules
; are read from the source.
Say("about to: the web-table template's row keys and page-turn check")
tplSrc := FileRead(A_ScriptDir "\..\templates\web-table-body.ahk", "UTF-8")
lifted := ""
for fn in ["JoinCells", "PageSignature", "RowKeys"]
    lifted .= RegExMatch(tplSrc, "ms)^" fn "\(.*?^\}", &mf) ? mf[0] "`n" : ""
childAhk := A_Temp "\vk-browser-selftest-webtable.ahk"
childOut := A_Temp "\vk-browser-selftest-webtable.txt"
try FileDelete(childOut)
try FileDelete(childAhk)
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n" lifted "
(
rows := [["1 Jan", "Smith", "10.00"], ["1 Jan", "Smith", "10.00"], ["2 Jan", "James", "5.00"]]
k1 := RowKeys(rows, PageSignature(rows), &same1)
k2 := RowKeys(rows, PageSignature(rows), &same2)
seen := Map()
for k in k1
    seen[k] := true
again := 0
for k in k2
    again += seen.Has(k) ? 1 : 0
up := [["1 Jan", "SMITH", "10.00"]], low := [["1 Jan", "Smith", "10.00"]]
caseDiff := (PageSignature(up) == PageSignature(low)) ? 0 : 1
caseKeys := (RowKeys(up, "p")[1] == RowKeys(low, "p")[1]) ? 0 : 1
FileAppend("keys=" k1.Length " distinct=" seen.Count " same=" same1 " again=" again " casesig=" caseDiff " casekey=" caseKeys, A_Args[1], "UTF-8")
)", childAhk, "UTF-8")
t0 := A_TickCount
Run('"' A_AhkPath '" /ErrorStdOut "' childAhk '" "' childOut '"', , "Hide", &cpid)
if ProcessWaitClose(cpid, 20)
    ProcessClose(cpid), Say("the template child did not finish in 20 s")
Say("template child took " (A_TickCount - t0) " ms")
wtRes := ""
try wtRes := FileRead(childOut, "UTF-8")
try FileDelete(childOut)
try FileDelete(childAhk)
Check("two identical rows on a page get two keys (both saved), and the summary counts one repeat",
    InStr(wtRes, "keys=3 distinct=3 same=1 "), wtRes)
Check("...the same page read again (a resume) gets the same keys: nothing saved twice", InStr(wtRes, " again=3 "), wtRes)
Check("...and rows that differ only in case are different rows and pages", InStr(wtRes, " casesig=1 casekey=1"), wtRes)
turnSrc := RegExMatch(tplSrc, "ms)^TurnPage\(.*?^\}", &mt) ? mt[0] : ""
Check("TurnPage compares page signatures exactly (==), case included",
    InStr(turnSrc, "(sig == sigBefore)") && InStr(turnSrc, "PageSignature(ReadRows(t2)) == sig")
    && !RegExMatch(turnSrc, "sig = sigBefore|\) = sig\b"), SubStr(turnSrc, 1, 200))
Check("a dry run of the template creates no folder (EnsureDir only when VkDryRun is false)",
    RegExMatch(tplSrc, "m)^if !VkDryRun\([^\r\n]*\)\R\h+EnsureDir\(WORKDIR\)$") && !RegExMatch(tplSrc, "m)^EnsureDir\(WORKDIR\)"))
Check("...and the main loop keys rows with RowKeys, not by their text alone",
    InStr(tplSrc, "keys := RowKeys(rows, sig, &same)") && !RegExMatch(tplSrc, "m)^\h+key := JoinCells\(row\)"))

TargetStop()
TestEnd()
