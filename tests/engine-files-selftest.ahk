#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for the file steps in lib\Workflow.ahk:
;      waitfile|<name>|<where>|<seconds>
;      renamefile|<file>|<new name>|
;      movefile|<file>|<to folder>|<create>
;  plus the built-ins {{downloads}} / {{documents}} / {{desktop}} /
;  {{date:FORMAT}}, the shared helpers the other surfaces mirror
;  (WfFileNameProblem, WfIsFullPath, WfFolderProblem, WfFileStepProblem,
;  WfKnownFolderShorten, WfWaitfileSecs, WfDateFormat, WfWhereParts), the
;  input rule ({{Name}} anywhere a value goes) and the loop's one pass
;  per selected file.
;
;  Every file it touches lives under %TEMP%\vk-files-selftest-<pid>; the
;  Downloads folder is REDIRECTED there (wfDownloadsOverride) -- the
;  real one is never read or written; Documents/Desktop are only resolved
;  as names. Runs are quiet (wfRunQuiet: a failure is a tray note, never
;  a MsgBox) and the tray is off (wfTrayOff), timings are shortened
;  (polls 50 ms, timeouts 0.5 s), so the whole file takes seconds. Files
;  that "arrive while waiting" are written by timers in this process,
;  which fire inside the engine's WfSleep. The dry-run and test-shim
;  cases run in children (under /include lib\DryRunShim.ahk and
;  lib\TestShim.ahk): loading a shim here would change every call here.
;
;  Privacy: paths, file names and client-like values reach the steps only
;  as {{values}} -- the fixture root holds the marker "Zorbel", the
;  client-like names are "Zebra Holdings" and "Quokka 1099" -- and the
;  run log is never deleted mid-suite, so section 10 can demand that
;  neither the WHOLE log nor the run record holds any of them.
;  ASCII only: the engine's em-dash is Chr(0x2014).
; ============================================================
; WorkflowLoop.ahk brings Workflow.ahk (and Theme.ahk) with it: the file-mode
; section drives RunWorkflowLoop.
#Include "%A_ScriptDir%\..\lib\WorkflowLoop.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("engine-files-selftest")
myPid := DllCall("GetCurrentProcessId", "uint")
; PID in both folders: two runs at once (the runner and a manual run) must
; not delete each other's fixtures or mix their logs.
wfLogFolder := A_Temp "\vk-files-selftest-logs-" myPid   ; never the user's real run history
wfTrayOff := true
wfRunQuiet := true
wfRunName := "VKFilesTest"
wfFilePollMs := 50
wfFileZeroHoldMs := 300
wfFileLockMs := 300
wfFileNoteMs := 150

dash := Chr(0x2014)
root := A_Temp "\vk-files-selftest-" myPid
try DirDelete(root, true)
try DirDelete(wfLogFolder, true)
fx := root "\Zorbel"                 ; the marker the privacy section looks for
DirCreate(fx)
dl := fx "\Downloads"
DirCreate(dl)
wfDownloadsOverride := dl
failRecs := ""                       ; every failing run's reason + step (privacy section)
lastVars := Map()
held := 0
caseNo := 0

; ---- helpers ---------------------------------------------------------------

; A fresh, empty folder for one case.
NewDir(tag) {
    global fx, caseNo
    caseNo += 1
    d := fx "\" caseNo "-" tag
    DirCreate(d)
    return d
}

MakeFile(p, content := "x") {
    try FileAppend(content, p)
}

MakeEmpty(p) {
    try FileOpen(p, "w").Close()
}

MoveLater(a, b) {
    try FileMove(a, b)
}

; Map from "name", value, "name", value...
V(kv*) {
    m := Map()
    m.CaseSense := false
    i := 1
    while (i < kv.Length) {
        m[kv[i]] := kv[i + 1]
        i += 2
    }
    return m
}

; Run steps with these values as the run's inputs; lastVars = the run's
; values afterwards.
RunSteps(steps, vals := "") {
    global lastVars
    lastVars := Map()
    lastVars.CaseSense := false
    a := IsObject(vals) ? vals : V()
    return RunWorkflowSteps(steps, a, "", lastVars)
}

; A run that must fail at `stepNo` with exactly `want` (== : the text is
; recorded as built, so it must match to the character).
MustFail(name, ok, want, stepNo := 1) {
    global wfRun, failRecs
    got := wfRun.Has("reason") ? wfRun["reason"] : ""
    ; Never throws: a run that wrongly SUCCEEDED has no failed_step, and an
    ; error dialog here would hang the suite instead of failing the check.
    fs := wfRun.Has("failed_step") ? wfRun["failed_step"] : ""
    failRecs .= got " || " (wfRun.Has("step") ? wfRun["step"] : "") "`n"
    Check(name, !ok && WfRunOutcome() = "failed" && fs = stepNo && got == want,
        "ok=" ok " outcome=" WfRunOutcome() " step=" fs " reason=" got)
}

; File names in a folder, sorted, "|"-joined (real case).
Names(dir) {
    out := ""
    loop files dir "\*", "F"
        out .= A_LoopFileName "`n"
    out := Sort(RTrim(out, "`n"))
    return StrReplace(out, "`n", "|")
}

; Folder names in a folder, sorted, "|"-joined.
Dirs(dir) {
    out := ""
    loop files dir "\*", "D"
        out .= A_LoopFileName "`n"
    out := Sort(RTrim(out, "`n"))
    return StrReplace(out, "`n", "|")
}

; The run log, whole, and what was added to it since a mark (its length
; then) -- the log is never deleted mid-suite, so the privacy section can
; read all of it.
LogAll() {
    t := ""
    try t := FileRead(WfLogFile(), "UTF-8")
    return t
}
LogMark() => StrLen(LogAll())
LogSince(mark) => SubStr(LogAll(), mark + 1)

; Hold a file the way a program writing it does (write access, readers
; allowed) -- sharing is enforced per handle, so this process counts.
HoldForWrite(p) {
    global held
    held := DllCall("CreateFileW", "str", p, "uint", 0x40000000, "uint", 1, "ptr", 0
        , "uint", 2, "uint", 0x80, "ptr", 0, "ptr")
    buf := Buffer(100, 65)
    DllCall("WriteFile", "ptr", held, "ptr", buf, "uint", 100, "uint*", &w := 0, "ptr", 0)
}

; Hold a file open for reading WITHOUT delete sharing (an open document).
HoldNoDelete(p) {
    global held
    held := DllCall("CreateFileW", "str", p, "uint", 0x80000000, "uint", 1, "ptr", 0
        , "uint", 3, "uint", 0x80, "ptr", 0, "ptr")
    return held != -1 && held != 0
}

Release() {
    global held
    if (held && held != -1)
        DllCall("CloseHandle", "ptr", held)
    held := 0
}

; ---------- 1. the shared helpers -------------------------------------------
probs := [["CON", "Windows reserves that name"], ["con.pdf", "Windows reserves that name"]
    , ["COM1.txt", "Windows reserves that name"], ["LPT9", "Windows reserves that name"]
    , ["CON .txt", "Windows reserves that name"], ["COM0", ""], ["CONSOLE.pdf", ""]
    , ["a.", "it ends with a dot or a space"], ["a ", "it ends with a dot or a space"]
    , [" a", ""], ["a/b", 'it contains "/"'], ["a:b?", 'it contains ":"'], ['a"b', 'it contains """']
    , ["a|b", 'it contains "|"'], ["a`tb", "it contains a control character"], ["", "it is empty"]
    , ["2025.11.10 Smith.pdf", ""], ["Smith (2).pdf", ""]]
for c in probs
    Check("WfFileNameProblem('" StrReplace(c[1], "`t", "<tab>") "') = '" c[2] "'",
        WfFileNameProblem(c[1]) == c[2], WfFileNameProblem(c[1]))

full := [["C:\x", 1], ["C:\", 1], ["\\srv\share\x", 1], ["\\srv\share", 1], ["\\srv\share\", 1]
    , ["C:x", 0], ["\x", 0], ["x\y", 0], ["C:/x", 0], ["C:\x\", 0], ["C:\a\\b", 0]
    , ["\\?\C:\x", 0], ["\\.\C:\x", 0], ["\\srv", 0], ["", 0], ["c:\Clients\Smith", 1]
    , ["C:\Clients\..", 0], ["C:\Clients\.", 0], ["C:\a\...\b", 0], ["C:\Clients\a/b", 0]
    , ["C:\Clients\/", 0], ["C:\*.pdf", 0], ["C:\a\b?", 0], ["\\srv\share\..", 0]
    , ["C:\Clients\.hidden", 1], ["C:\a b\ c", 1]]
; A line break after dots is not "only dots" (the old $ let a final LF
; through): these are full paths by their text, and the folder and file
; checks then refuse the control character.
full.Push(["C:\a\..`n\b", 1], ["C:\a\..`n", 1], ["C:\a\. . .", 1], ["C:\a\.`r\b", 1])
for c in full
    Check("WfIsFullPath('" StrReplace(StrReplace(c[1], "`n", "<LF>"), "`r", "<CR>") "') = " c[2],
        WfIsFullPath(c[1]) = c[2])

; The folder check a value can never get past: [folder, tail, norm].
folders := [["C:\Clients\ Smith", "", "C:\Clients\Smith"], ["C:\Clients\Smith.", "", "C:\Clients\Smith"]
    , ["C:\Clients\ Smith . \2025\", "", "C:\Clients\Smith\2025"], ["C:\", "", "C:\"]
    , ["C:\Clients\Smith\", "", "C:\Clients\Smith"]
    , ["\\srv\share", "", "\\srv\share"], ["\\srv\share\", "", "\\srv\share"]
    , ["\\srv\share\ A \b.", "", "\\srv\share\A\b"], ["C:\Clients\Smith James", "", "C:\Clients\Smith James"]
    , ["C:\a\ \b", "one of its folder names is empty", ""], ["C:\a\\b", "one of its folder names is empty", ""]
    , ["C:\a\.", "one of its folder names is only dots", ""], ["C:\a\..", "one of its folder names is only dots", ""]
    , ["C:\a\...", "one of its folder names is only dots", ""], ["C:\a\ . ", "one of its folder names is only dots", ""]
    , ["C:\a\b\..\..\c", "one of its folder names is only dots", ""]
    , ["C:\a\.. .", "one of its folder names is only dots", ""], ["C:\a\. .", "one of its folder names is only dots", ""]
    , ["C:\a\. . .\b", "one of its folder names is only dots", ""]
    , ["C:\a\b:c", 'one of its folder names contains ":"', ""], ["C:\a\Smith*", 'one of its folder names contains "*"', ""]
    , ["C:\a\x?", 'one of its folder names contains "?"', ""], ['C:\a\x"y', 'one of its folder names contains """', ""]
    , ["C:\a\b`tc", "one of its folder names contains a control character", ""]
    , ["C:\a\nul", "Windows reserves one of its folder names", ""], ["C:\a\COM1.x", "Windows reserves one of its folder names", ""]
    , ["C:\a\CON. ", "Windows reserves one of its folder names", ""]
    , ["C:\a/b", 'it contains "/"', ""], ["C:\Clients\N/A", 'it contains "/"', ""], ["C:\Clients\/", 'it contains "/"', ""]
    , ["C:x", "it isn't a full path", ""], ["Clients\Smith", "it isn't a full path", ""], ["", "it isn't a full path", ""]]
for c in folders {
    got := WfFolderProblem(c[1], &norm)
    Check("WfFolderProblem('" StrReplace(c[1], "`t", "<tab>") "') = '" c[2] "'" (c[3] != "" ? " -> " c[3] : ""),
        got == c[2] && norm == c[3], got " / " norm)
}

srcs := [["C:\a\b.pdf", ""], ["C:\a\ b.pdf", ""], ["\\srv\share\x.pdf", ""], ["C:\a\Smith Jr. final", ""]
    , ["relative.pdf", "not full"], ["C:b.pdf", "not full"], ["C:/a/b.pdf", "not full"], ["", "not full"]
    , ["C:\a\*.pdf", "not valid"], ["C:\a\*", "not valid"], ["C:\a\..\b.pdf", "not valid"], ["C:\a\.\b.pdf", "not valid"]
    , ["C:\a/b.pdf", "not valid"], ["C:\a\\b.pdf", "not valid"], ["C:\a\", "not valid"], ["C:\", "not valid"]
    , ["\\srv\share", "not valid"], ["C:\a\b.pdf:s", "not valid"], ["C:\a\b?.pdf", "not valid"], ['C:\a\<b>.pdf', "not valid"]]
for c in srcs
    Check("WfSourcePathProblem('" c[1] "') = '" c[2] "'", WfSourcePathProblem(c[1]) == c[2], WfSourcePathProblem(c[1]))

exts := [["a.pdf", "pdf"], ["Smith Jr. final", ""], [".hidden", ""], ["a.tar.gz", "gz"], ["a.", ""], ["README", ""]
    , ["x.abcdefghijk", ""], ["x.abcdefghij", "abcdefghij"], ["2025.11.10 Smith", ""], ["Smith (2).PDF", "PDF"]]
for c in exts
    Check("WfFileExt('" c[1] "') = '" c[2] "'", WfFileExt(c[1]) == c[2], WfFileExt(c[1]))

secs := [["", 120, 0], ["0", 120, 1], ["0.5", 0.5, 0], ["3600", 3600, 0], ["3601", 120, 1]
    , ["1e3", 120, 1], [" 5", 5, 0], ["junk", 120, 1], ["-5", 120, 1], [".5", 0.5, 0]]
for c in secs {
    got := WfWaitfileSecs(c[1], &e)
    Check("WfWaitfileSecs('" c[1] "') = " c[2] (c[3] ? " with an error" : ""),
        got = c[2] && (e != "") = c[3], got " / " e)
}
; A final line feed once slipped past PCRE's $ to Number(), which threw
; (2026-11-10) — the check must refuse it, never throw.
try got := WfWaitfileSecs("5`n", &e), threw := false
catch
    got := "", e := "", threw := true
Check("WfWaitfileSecs('5<LF>') = 120 with an error, no throw", !threw && got = 120 && e != "", got " / " e)
WfWaitfileSecs("junk", &e)
Check("WfWaitfileSecs's error text", e == "The time limit must be a number of seconds above 0 and at most 3600 (blank = 120).", e)

when := "20250307"
mmmm := FormatTime(when, "MMMM"), mmm := FormatTime(when, "MMM")
dates := [["YYYY-MM-DD", "2025-03-07"], ["mm-dd-yyyy", "03-07-2025"], ["M/D/YY", "3/7/25"]
    , ["MMMM D, YYYY", mmmm " 7, 2025"], ["MMM", mmm], ["", "2025-03-07"], ["YYYYMMDD", "20250307"]
    , ["dd.mm.yyyy", "07.03.2025"], ["  YY  ", "25"], ["Mm-Dd-yYyY", "03-07-2025"], ["D", "7"], ["M", "3"]
    , ["YYYY_MM", "2025_03"]]
for c in dates {
    got := WfDateFormat(c[1], &ok, when)
    Check("WfDateFormat('" c[1] "') = '" c[2] "'", ok && got == c[2], got)
}
; Each maximal run of one letter is one token and must be a whole token.
for bad in ["Client", "YYY", "HH:mm", "MM-DD-YYYYx", "Time", "DDD", "MMMMM", "YYYYY", "Y", "ddd", "MMMMMM-DD"] {
    got := WfDateFormat(bad, &ok, when)
    Check("WfDateFormat('" bad "') is an unknown format", !ok && got = "", got)
}

wheres := [["", "", "", 1], ["*.pdf", "", "*.pdf", 1], ["statement.pdf", "", "statement.pdf", 1]
    , ["C:\Scans", "C:\Scans", "", 0], ["C:\Scans\", "C:\Scans", "", 0]
    , ["C:\Scans\*.pdf", "C:\Scans", "*.pdf", 0], ["C:\*.pdf", "C:\", "*.pdf", 0]
    , ['  "C:\Scans\st?.pdf"  ', "C:\Scans", "st?.pdf", 0]
    , ["C:\Scans\{{Client}}", "C:\Scans\{{Client}}", "", 0], ["Scans\x", "Scans\x", "", 0]
    , ["\\srv\share\*.pdf", "\\srv\share", "*.pdf", 0]]
for c in wheres {
    p := WfWhereParts(c[1])
    Check("WfWhereParts('" c[1] "')", p.folder == c[2] && p.pattern == c[3] && p.downloads = c[4],
        p.folder " / " p.pattern " / " p.downloads)
}
rx := WfWildRegex("*.pdf")
Check("pattern *.pdf: Y.PDF yes, y.pdfx no, x.pdf.crdownload no",
    RegExMatch("Y.PDF", rx) && !RegExMatch("y.pdfx", rx) && !RegExMatch("x.pdf.crdownload", rx))
rx := WfWildRegex("st[1]?.pdf")
Check("pattern ? = one character, brackets literal",
    RegExMatch("st[1]a.pdf", rx) && !RegExMatch("st[1].pdf", rx) && !RegExMatch("st1a.pdf", rx))

; WfFileStepProblem: THE authoring check (Studio, Draft With AI, the MCP
; writer's mirror). This corpus is the one the Python parity test uses.
msgNameBlank := "Give the new file a short name " dash " later steps use it as {{name}}, like {{Download}}."
msgUnknown(tok) => '"' tok '" isn' "'" 't a date format VoiceKit knows ' dash ' build it from YYYY, YY, '
    . "MMMM, MMM, MM, M, DD and D, like {{date:MM-DD-YYYY}}."
msgWatchBad(tail) => "The folder to watch isn't a valid folder " dash " " tail "."
msgMoveBad(tail) => "The folder to move it to isn't a valid folder " dash " " tail "."
msgPlural(verb) => "The file to " verb " can't be {{selected_files}} " dash " use {{selected_file}}: "
    . "this step works on one file at a time."
msgFileBlank(verb) => "Choose the file to " verb " " dash " for example {{Download}} or {{selected_file}}."
msgTime := "The new name can't use {{time}} or {{datetime}} " dash " they contain a colon, "
    . "which a file name can't have. Use {{date}} instead."
stepProbs := [
    ["waitfile", "", "", "", msgNameBlank], ["waitfile", "  ", "*.pdf", "", msgNameBlank]
    , ["waitfile", "{{Download}}", "", "", "Just the name here " dash " no braces. Write  Download , then use  {{Download}}  in later steps."]
    , ["waitfile", "Down}load", "", "", "Just the name here " dash " no braces. Write  Download , then use  {{Download}}  in later steps."]
    , ["waitfile", "Down|load", "", "", 'The name can' "'" 't contain "|".']
    , ["waitfile", "Download", "{{Inbox}}\{{date:DDD}}", "", msgUnknown("{{date:DDD}}")]
    , ["waitfile", "Download", "C:\Scans\{{ DATE:yyyy-mmmmm }}\*.pdf", "", msgUnknown("{{ DATE:yyyy-mmmmm }}")]
    , ["waitfile", "Download", "Scans\x", "", "The folder to watch must be a full path, like C:\Scans."]
    , ["waitfile", "Download", "C:x\*.pdf", "", "The folder to watch must be a full path, like C:\Scans."]
    , ["waitfile", "Download", "C:\Scans\..\*.pdf", "", msgWatchBad("one of its folder names is only dots")]
    , ["waitfile", "Download", "C:\Sc:ans\*.pdf", "", msgWatchBad('one of its folder names contains ":"')]
    , ["waitfile", "Download", "C:\a/b\*.pdf", "", msgWatchBad('it contains "/"')]
    , ["waitfile", "Download", "C:\Scans\CON\*.pdf", "", msgWatchBad("Windows reserves one of its folder names")]
    , ["waitfile", "Download", "*.pdf", "3601", "The time limit must be a number of seconds above 0 and at most 3600 (blank = 120)."]
    , ["waitfile", "Download", "*.pdf", "1e3", "The time limit must be a number of seconds above 0 and at most 3600 (blank = 120)."]
    , ["waitfile", "Download", "{{Inbox}}\..\*.pdf", "", msgWatchBad("one of its folder names is only dots")]
    , ["waitfile", "Download", "", "120", ""]
    , ["waitfile", "Download", "C:\Scans\{{date:YYYY}}", "", ""], ["waitfile", " Scan ", "\\srv\share\*.pdf", " 5", ""]
    , ["waitfile", "Download", "statement.pdf", "", ""], ["waitfile", "Download", "C:\Scans\ Smith.\*.pdf", "", ""]
    , ["renamefile", "", "x", "", msgFileBlank("rename")], ["renamefile", "{{ Selected_Files }}", "x", "", msgPlural("rename")]
    , ["renamefile", "{{Download}}", " ", "", "Type the new name " dash " for example {{date}} {{Client}} W-2."]
    , ["renamefile", "{{Download}}", "{{Client}} {{TIME}}", "", msgTime], ["renamefile", "{{Download}}", "{{ datetime }}", "", msgTime]
    , ["renamefile", "{{Download}}", "{{date:MMMMM}} x", "", msgUnknown("{{date:MMMMM}}")]
    , ["renamefile", "{{Download}}", "{{date:MM/DD/YYYY}} x", "", '"{{date:MM/DD/YYYY}}" would put "/" in the file name, '
        . "which Windows doesn't allow " dash " use - or . between the parts, like {{date:MM-DD-YYYY}}."]
    , ["renamefile", "{{Download}}", "{{Client}}: W-2", "", "The new name isn't a valid file name " dash ' it contains ":".']
    , ["renamefile", "{{Download}}", "a{{x}}?", "", "The new name isn't a valid file name " dash ' it contains "?".']
    , ["renamefile", "{{Download}}", "x", "create", "A renamefile step has nothing in its last field " dash " leave it blank."]
    , ["renamefile", "{{Download}}", "{{Client}} {{Form}}", "", ""], ["renamefile", "{{Download}}", "{{date:MM-DD-YYYY}} {{Client}} W-2", "", ""]
    , ["renamefile", "{{selected_file}}", "{{file_name}} - signed", "", ""], ["renamefile", "C:\x\a.pdf", "2025.11.10 Smith", "", ""]
    , ["movefile", " ", "C:\x", "", msgFileBlank("move")], ["movefile", "{{selected_files}}", "C:\x", "", msgPlural("move")]
    , ["movefile", "{{Download}}", "", "", "Give the folder to move it to " dash " for example C:\Clients\{{Client}}."]
    , ["movefile", "{{Download}}", "C:\Clients\{{date:YYY}}", "", msgUnknown("{{date:YYY}}")]
    , ["movefile", "{{Download}}", "Clients\Smith", "", "The folder to move it to must be a full path, like C:\Clients\Smith."]
    , ["movefile", "{{Download}}", "\Clients", "", "The folder to move it to must be a full path, like C:\Clients\Smith."]
    , ["movefile", "{{Download}}", "C:\Clients\..", "", msgMoveBad("one of its folder names is only dots")]
    , ["movefile", "{{Download}}", "C:\Clients\N/A", "", msgMoveBad('it contains "/"')]
    , ["movefile", "{{Download}}", "C:\Clients\a\\b", "", msgMoveBad("one of its folder names is empty")]
    , ["movefile", "{{Download}}", "C:\Clients\Smith *", "", msgMoveBad('one of its folder names contains "*"')]
    , ["movefile", "{{Download}}", "C:\Clients\Smith", "yes", 'The last field is "create" (make the folder when it'
        . "'" 's missing) or blank ' dash ' not "yes".']
    , ["movefile", "{{Download}}", "C:\Clients\Smith", " create", 'The last field is "create" (make the folder when it'
        . "'" 's missing) or blank ' dash ' not " create".']
    , ["movefile", "{{Download}}", '"C:\Clients\Smith\"', "create", ""], ["movefile", "{{Download}}", "C:\Clients\Smith", "CREATE", ""]
    , ["movefile", "{{Download}}", "C:\Clients\{{Client}}", "create", ""], ["movefile", "{{Download}}", "C:\", "", ""]
    , ["movefile", "{{Download}}", "C:\Clients\ Smith.", " ", ""], ["movefile", "{{Download}}", "{{documents}}\{{Client}}", "", ""]
    , ["text", "", "", "", ""], ["capture", "", "", "", ""]]
; 2026-11-10 review: the name, stray braces, folders written with values,
; and the file to rename or move written as a path.
msgBraces(what) => "The " what " has a {{ or }} that isn't part of a {{value}} " dash " check the braces."
msgOwn(nm) => '"' nm '" is one of VoiceKit' "'" 's own values ' dash ' pick another name, like Download.'
stepProbs.Push(
    ["waitfile", "Down`tload", "", "", "The name can't contain a line break or a tab."]
    , ["waitfile", "Date", "", "", msgOwn("Date")], ["waitfile", "file_name", "", "", msgOwn("file_name")]
    , ["waitfile", "Download", "C:\Scans\{{x}", "", msgBraces("folder or pattern to watch")]
    , ["waitfile", "Download", "Clients\{{Client}}\*.pdf", "", "The folder to watch must be a full path, like C:\Scans."]
    , ["waitfile", "Download", "C:\Scans\{{Client}}*\*.pdf", "", msgWatchBad('one of its folder names contains "*"')]
    , ["waitfile", "Download", "{{Inbox}}\*.pdf", "", ""]
    , ["waitfile", "Download", "a/b.pdf", "", "The folder to watch must be a full path, like C:\Scans."]
    , ["waitfile", "Download", "a<b", "", 'No file name can contain "<", so nothing would ever match it.']
    , ["renamefile", "Download", "x", "", "The file to rename must be a full path, or a value like {{Download}}."]
    , ["renamefile", "{{Download}", "x", "", msgBraces("file to rename")]
    , ["renamefile", "C:\x\..", "x", "", "The file to rename isn't a valid file path."]
    , ["renamefile", "{{Download}}", "{{x}", "", msgBraces("new name")]
    , ["movefile", "x.pdf", "C:\y", "", "The file to move must be a full path, or a value like {{Download}}."]
    , ["movefile", "{{Download}}", "C:\Clients\{{Client}", "", msgBraces("folder to move it to")]
    , ["movefile", "{{Download}}", "Clients\{{Client}}", "", "The folder to move it to must be a full path, like C:\Clients\Smith."]
    , ["movefile", "{{Download}}", "C:\Clients\{{Client}}\..", "", msgMoveBad("one of its folder names is only dots")]
    , ["movefile", "{{Download}}", "{{documents}}\a\NUL", "", msgMoveBad("Windows reserves one of its folder names")]
    , ["movefile", "{{Download}}", "\\srv\share\{{Client}}", "", ""])
for c in stepProbs {
    got := WfFileStepProblem(c[1], c[2], c[3], c[4])
    Check("WfFileStepProblem " c[1] "|" StrReplace(c[2], "`t", "<tab>") "|" c[3] "|" c[4]
        . (c[5] = "" ? " is fine" : " is refused"), got == c[5], got)
}
Check("WfStrayBraces: complete tokens are fine, a lone {{ or }} is not",
    !WfStrayBraces("a {{x}} b {{ y }}") && WfStrayBraces("{{x}") && WfStrayBraces("x}}") && WfStrayBraces("{{x}}{{")
    && !WfStrayBraces("a { b } c"))

; A value may not add a folder level or widen a waitfile's pattern; a
; {{Name}} that is the whole field or its whole first part may hold a path.
vp := V("P", "C:\x", "C", "James\Smith", "S", "N/A", "W", "*", "Q", "a?", "N", "Smith")
for c in [["{{P}}", 0, ""], ["{{P}}\{{N}}", 0, ""], ["C:\x\{{C}}", 0, "The value {{C}} holds a `"\`", which would add a folder level here."]
        , ["C:\x\{{S}}", 0, "The value {{S}} holds a `"/`", which would add a folder level here."]
        , ["C:\x\{{N}}", 0, ""], ["C:\x\{{W}}", 0, ""], ["C:\x\{{W}}", 1, ""]
        , ["C:\x\{{W}}*.pdf", 1, "The value {{W}} holds a `"*`", which would make this step wait for other files too."]
        , ["{{Q}}.pdf", 1, "The value {{Q}} holds a `"?`", which would make this step wait for other files too."]
        , ["{{W}}", 1, ""], ['  "C:\x\{{C}}\"  ', 0, "The value {{C}} holds a `"\`", which would add a folder level here."]
        , ["C:\x\{{documents}}", 0, "The value {{documents}} holds a `"\`", which would add a folder level here."]
        , ["{{documents}}\{{N}}", 0, ""]]
    Check("WfValuePathProblem " c[1] (c[2] ? " (waitfile)" : "") (c[3] = "" ? " is fine" : " is refused"),
        WfValuePathProblem(c[1], vp, c[2]) == c[3], WfValuePathProblem(c[1], vp, c[2]))

; WfKnownFolderShorten: the Downloads override stands in for Downloads;
; Documents/Desktop are only resolved as names here, never touched.
docs := WfDocumentsDir(), desk := WfDesktopDir()
shorts := [[dl, "{{downloads}}"], [dl "\x\y.pdf", "{{downloads}}\x\y.pdf"], [StrUpper(dl) "\x", "{{downloads}}\x"]
    , [dl "\", "{{downloads}}\"], [dl "2\x", dl "2\x"], [docs "\Clients", "{{documents}}\Clients"], [desk, "{{desktop}}"]
    , ["Q:\Elsewhere\x", "Q:\Elsewhere\x"], ["", ""], ["{{downloads}}\x", "{{downloads}}\x"]]
for c in shorts
    Check("WfKnownFolderShorten #" A_Index " (" StrReplace(StrReplace(c[2], dl, "<dl>"), docs, "<docs>") ")",
        WfKnownFolderShorten(c[1]) == c[2], WfKnownFolderShorten(c[1]))
; A known folder that is a drive or share ROOT is never shortened: its
; built-in would read "Q:\" and "{{downloads}}\x" would mean "Q:\\x".
for rt in ["Q:\", "\\srv\share"] {
    wfDownloadsOverride := rt
    Check("WfKnownFolderShorten: Downloads at the root " rt " is never shortened",
        WfKnownFolderShorten(RTrim(rt, "\") "\Clients") == RTrim(rt, "\") "\Clients" && WfKnownFolderShorten(rt) == rt,
        WfKnownFolderShorten(RTrim(rt, "\") "\Clients"))
}
wfDownloadsOverride := docs "\Downloads"            ; a known folder inside another: the longest wins
Check("WfKnownFolderShorten: the longest known folder wins",
    WfKnownFolderShorten(docs "\Downloads\a") == "{{downloads}}\a"
    && WfKnownFolderShorten(docs "\Down\a") == "{{documents}}\Down\a")
wfDownloadsOverride := dl

; ---------- 2. built-in values ----------------------------------------------
for nm in WfBuiltinNames() {
    WfBuiltinVar(nm, &found)
    Check("built-in '" nm "' is resolved by WfBuiltinVar", found && WfIsBuiltinName(StrUpper(nm)))
}
Check("date: prefix is a built-in name, any case", WfIsBuiltinName("date:MM-DD-YYYY")
    && WfIsBuiltinName("DATE:x") && !WfIsBuiltinName("file_name") && !WfIsBuiltinName("dates"))
WfBuiltinVar("nope", &found)
Check("an unknown name is not found", !found)
none := V()
Check("{{downloads}} = the (overridden) Downloads folder", WfSubst("{{downloads}}", none) == dl,
    WfSubst("{{downloads}}", none))
Check("{{Documents}} / {{desktop}} are full paths with no trailing backslash",
    WfIsFullPath(WfSubst("{{Documents}}", none)) && WfIsFullPath(WfSubst("{{desktop}}", none)))
Check("{{date:mm-dd-yyyy}} = today, tokens any case",
    WfSubst("{{date:mm-dd-yyyy}}", none) == FormatTime(A_Now, "MM-dd-yyyy"), WfSubst("{{date:mm-dd-yyyy}}", none))
Check("{{ DATE:YYYY }} works padded and upper-case", WfSubst("{{ DATE:YYYY }}", none) == A_YYYY)
Check("{{date:}} = {{date}}", WfSubst("{{date:}}", none) == FormatTime(A_Now, "yyyy-MM-dd"))
Check("{{date:Client}} (unknown letters) is left as written",
    WfSubst("x {{date:Client}} y", none) == "x {{date:Client}} y")
Check("{{date:DDD}} (a run no token is) is left as written", WfSubst("{{date:DDD}}", none) == "{{date:DDD}}")
Check("a user value named date:YYYY wins", WfSubst("{{date:YYYY}}", V("date:YYYY", "MINE")) == "MINE")
Check("{{file_name}} outside renamefile stays as written", WfSubst("{{file_name}}", none) == "{{file_name}}")

; Typing literal double braces: Set the opening pair alone, then write
; {{Open}}x}} -- one substitution pass, so it is {{x}} and nothing is asked.
recipe := [["set", "Open", "{{", ""], ["set", "Out", "{{Open}}x}}", ""]]
Check("braces recipe: no input is asked", WfAskLabels(recipe).Length = 0 && WfUndefinedVars(recipe).Length = 0)
ok := RunSteps(recipe)
Check("braces recipe: set|Open|{{ then {{Open}}x}} gives {{x}}", ok && lastVars["Out"] == "{{x}}",
    lastVars.Has("Out") ? lastVars["Out"] : "")
Check("braces: {{x}} in a Set value IS an input now (the old recipe asks)",
    WfAskLabels([["set", "Braces", "{{x}}", ""]]).Length = 1)

; ---------- 3. step plumbing: WfDesc, substitution, names ------------------
descs := [[["waitfile", "Download", "", ""], "Wait for a new file  in Downloads  ->  {{Download}}"]
    , [["waitfile", "Download", "*.pdf", ""], "Wait for a new file  *.pdf  in Downloads  ->  {{Download}}"]
    , [["waitfile", "Scan", "C:\Scans\{{Client}}", "300"]
        , "Wait for a new file  in  C:\Scans\{{Client}}  ->  {{Scan}}    (up to 300s)"]
    , [["renamefile", "{{Download}}", "{{date}} {{Client}} W-2", ""]
        , 'Rename file  {{Download}}  ->  "{{date}} {{Client}} W-2"']
    , [["movefile", "{{Download}}", "C:\Clients\{{Client}}", ""], "Move file  {{Download}}  ->  C:\Clients\{{Client}}"]
    , [["movefile", "{{Download}}", "C:\Clients\{{Client}}", "create"]
        , "Move file  {{Download}}  ->  C:\Clients\{{Client}}    (makes the folder if it's missing)"]]
for c in descs
    Check("WfDesc: " c[2], WfDesc(c[1]) == c[2], WfDesc(c[1]))
vv := V("A", "1", "B", "2")
sub := WfSubstStep(["waitfile", "{{A}}", "{{B}}", "{{A}}"], vv)
Check("waitfile: only <where> is substituted", sub[2] == "{{A}}" && sub[3] == "2" && sub[4] == "{{A}}")
sub := WfSubstStep(["renamefile", "{{A}}", "{{B}}", "{{A}}"], vv)
Check("renamefile: a and b substituted, never c", sub[2] == "1" && sub[3] == "2" && sub[4] == "{{A}}")
sub := WfSubstStep(["movefile", "{{A}}", "{{B}}", "{{A}}"], vv)
Check("movefile: a and b substituted, never c", sub[2] == "1" && sub[3] == "2" && sub[4] == "{{A}}")
Check("WfStepSubstText follows the same fields",
    WfStepSubstText(["waitfile", "n", "w", "c"]) == "w"
    && WfStepSubstText(["renamefile", "a", "b", "c"]) == "a`nb"
    && WfStepSubstText(["movefile", "a", "b", "c"]) == "a`nb")
mixed := [["ask", "Client", "", ""], ["waitfile", "Download", "*.pdf", ""]
    , ["fill", "App", "Amount", "{{Box 1}}"], ["renamefile", "{{Downlaod}}", "{{Client}} W-2", ""]
    , ["movefile", "{{Download}}", "C:\Clients\{{Client}}", "create"]]
vnames := WfVarNames(mixed)
Check("WfVarNames includes a waitfile name", vnames.Length = 2 && vnames[2] = "Download")
labels := WfAskLabels(mixed)
Check("WfAskLabels still lists the ask and the fill input", labels.Length >= 2
    && labels[1] = "Client" && labels[2] = "Box 1")
und := WfUndefinedVars(mixed)
hasTypo := false
for nm in und
    if (nm = "Downlaod")
        hasTypo := true
Check("WfUndefinedVars flags a typo of a waitfile name in renamefile's file", hasTypo)
Check("{{selected_file}} in renamefile needs exactly one file",
    WfSelectionNeeds([["renamefile", "{{selected_file}}", "x", ""]]) = 2)

; ---------- 4. waitfile -------------------------------------------------------
; 4a. arrived after the run started, before the step (a client-like name:
; the log note must not carry it)
w := NewDir("before")
mark := LogMark()
SetTimer(MakeFile.Bind(w "\Quokka 1099.pdf"), -150)
ok := RunSteps([["wait", "500", "", ""], ["waitfile", "D", "{{W}}", "5"]], V("W", w))
Check("waitfile: a file that arrived before the step is returned", ok && lastVars["D"] == w "\Quokka 1099.pdf",
    WfRunOutcome() " " (lastVars.Has("D") ? lastVars["D"] : ""))
tail := LogSince(mark)
Check("...the log note is exactly 'a new file arrived' (no name, no path)",
    InStr(tail, "  note: a new file arrived`n") && !InStr(tail, "Quokka") && !InStr(tail, "Zorbel"), tail)

; 4b. arrives while waiting
w := NewDir("during")
SetTimer(MakeFile.Bind(w "\file.pdf"), -300)
t0 := A_TickCount
ok := RunSteps([["waitfile", "D", "{{W}}\*.pdf", "5"]], V("W", w))
Check("waitfile: a file arriving during the wait is returned", ok && lastVars["D"] == w "\file.pdf"
    && A_TickCount - t0 >= 250, A_TickCount - t0 " ms")

; 4c. .crdownload, then renamed to its real name
w := NewDir("crdownload")
SetTimer(MakeFile.Bind(w "\the.pdf.crdownload", "partial"), -50)
SetTimer(MoveLater.Bind(w "\the.pdf.crdownload", w "\the.pdf"), -700)
t0 := A_TickCount
wfTrayLast := ""
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
Check("waitfile: a .crdownload is never returned; its finished file is", ok
    && lastVars["D"] == w "\the.pdf" && A_TickCount - t0 >= 650, A_TickCount - t0 " ms")
Check("...a wait past wfFileNoteMs raised the local note (tray off: never shown)",
    wfTrayLast == "Waiting for a new file" Chr(0x2026), wfTrayLast)
Check("...and the note was taken down when the step ended", !wfFileNoteUp)

; 4d. a writer still holding the file open
w := NewDir("held")
SetTimer(HoldForWrite.Bind(w "\the.pdf"), -50)
SetTimer(Release, -800)
t0 := A_TickCount
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
Release()
Check("waitfile: waits while a writer holds the file, returns it after", ok
    && lastVars["D"] == w "\the.pdf" && A_TickCount - t0 >= 750, A_TickCount - t0 " ms")

; 4e. a file there before the run is not new -- until it is rewritten
w := NewDir("preexisting")
MakeFile(w "\old.pdf", "one")
ok := RunSteps([["waitfile", "D", "{{W}}", "0.5"]], V("W", w))
MustFail("waitfile: a file there before the run is not returned (timeout)", ok,
    'No new file matching "{{W}}" showed up within 0.5 s.')
SetTimer(MakeFile.Bind(w "\old.pdf", "two"), -150)
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
Check("...the same name REWRITTEN (size changed) is returned", ok && lastVars["D"] == w "\old.pdf")

; 4f. *.pdf does not return x.pdfx
w := NewDir("pdfx")
SetTimer(MakeFile.Bind(w "\x.pdfx"), -50)
ok := RunSteps([["waitfile", "D", "{{W}}\*.pdf", "0.5"]], V("W", w))
MustFail("waitfile: *.pdf never returns x.pdfx", ok, 'No new file matching "{{W}}\*.pdf" showed up within 0.5 s.')
SetTimer(MakeFile.Bind(w "\Y.PDF"), -50)
ok := RunSteps([["waitfile", "D", "{{W}}\*.pdf", "5"]], V("W", w))
Check("...but returns Y.PDF (case-insensitive)", ok && lastVars["D"] == w "\Y.PDF")

; 4g. two waitfile steps get two files, in arrival order (not name order)
w := NewDir("two")
SetTimer(MakeFile.Bind(w "\zeta.pdf"), -60)
SetTimer(MakeFile.Bind(w "\alpha.pdf"), -260)
ok := RunSteps([["wait", "600", "", ""], ["waitfile", "D1", "{{W}}", "5"], ["waitfile", "D2", "{{W}}", "5"]], V("W", w))
Check("waitfile x2: the earlier arrival first, the other second", ok && lastVars["D1"] == w "\zeta.pdf"
    && lastVars["D2"] == w "\alpha.pdf", (lastVars.Has("D1") ? lastVars["D1"] : "") " / "
    . (lastVars.Has("D2") ? lastVars["D2"] : ""))

; 4g2. a CHANGED old file and a brand-new file in the same poll: the new one
; first (names that weren't there at all before names that changed), even
; though the old one was created earlier.
w := NewDir("fresh")
MakeFile(w "\old.pdf", "one")
SetTimer(MakeFile.Bind(w "\old.pdf", "two"), -100)
SetTimer(MakeFile.Bind(w "\new.pdf"), -200)
ok := RunSteps([["wait", "500", "", ""], ["waitfile", "D1", "{{W}}", "5"], ["waitfile", "D2", "{{W}}", "5"]], V("W", w))
Check("waitfile: a brand-new file comes before a changed old one", ok && lastVars["D1"] == w "\new.pdf"
    && lastVars["D2"] == w "\old.pdf", (lastVars.Has("D1") ? lastVars["D1"] : "") " / "
    . (lastVars.Has("D2") ? lastVars["D2"] : ""))

; 4h. waitfile -> renamefile in the same folder -> waitfile: nothing new
w := NewDir("claimed")
SetTimer(MakeFile.Bind(w "\the.pdf"), -50)
ok := RunSteps([["waitfile", "D", "{{W}}", "5"], ["renamefile", "{{D}}", "Smith", ""]
    , ["waitfile", "D2", "{{W}}", "0.5"]], V("W", w))
MustFail("waitfile after a rename in the same folder times out (the renamed file is claimed)", ok,
    'No new file matching "{{W}}" showed up within 0.5 s.', 3)
Check("...the file was renamed and {{D}} followed it", Names(w) == "Smith.pdf"
    && lastVars["D"] == w "\Smith.pdf", Names(w))

; 4i. blank <where> = the Downloads folder (overridden), and its reasons
SetTimer(MakeFile.Bind(dl "\the.pdf"), -100)
ok := RunSteps([["waitfile", "D", "", "5"]])
Check("waitfile: blank <where> watches the Downloads folder", ok && lastVars["D"] == dl "\the.pdf")
ok := RunSteps([["waitfile", "D", "", "0.5"]])
MustFail("waitfile: blank <where> timeout reason", ok, "No new file showed up in the Downloads folder within 0.5 s.")
ok := RunSteps([["waitfile", "D", "*.txt", "0.5"]])
MustFail("waitfile: a pattern in Downloads timeout reason", ok, 'No new file matching "*.txt" showed up within 0.5 s.')
; The popup detail (local only) says where it looked and what was unfinished.
MakeFile(dl "\late.pdf.crdownload")
r := WfWaitFile("", "", 0.5)
Check("waitfile timeout detail: the folder, the unfinished download, the browser hint",
    !r.ok && InStr(r.detail, dl) && InStr(r.detail, "1 download hadn't finished")
    && InStr(r.detail, "If your browser saves somewhere else"), r.detail)
w := NewDir("scanner")
SetTimer(MakeFile.Bind(w "\scan1.pdf.part"), -30)    ; after the baseline: new, unfinished
SetTimer(MakeFile.Bind(w "\scan2.pdf.part"), -30)
r := WfWaitFile(w, "{{W}}", 0.4)
Check("waitfile timeout detail outside Downloads says 'file', not 'download', and no browser hint",
    !r.ok && InStr(r.detail, "2 files hadn't finished") && !InStr(r.detail, "download")
    && !InStr(r.detail, "browser"), r.detail)
wfDownloadsOverride := fx "\no-such-downloads"
ok := RunSteps([["waitfile", "D", "", "0.5"]])
wfDownloadsOverride := dl
MustFail("waitfile: a missing Downloads folder", ok, "The Downloads folder doesn't exist.")

; 4j. a folder known only mid-run is listed when its step starts
w := NewDir("midrun")
MakeFile(w "\pre.pdf")
SetTimer(MakeFile.Bind(w "\new.pdf"), -300)
ok := RunSteps([["set", "Folder", "{{Base}}", ""], ["waitfile", "D", "{{Folder}}", "5"]], V("Base", w))
Check("waitfile: a folder set mid-run sees files from the step's start on", ok
    && lastVars["D"] == w "\new.pdf", lastVars.Has("D") ? lastVars["D"] : "")

; 4k. reasons
w := NewDir("reasons")
ok := RunSteps([["waitfile", "D", "{{W}}\nope", "0.5"]], V("W", w))
MustFail("waitfile: a missing folder", ok, "That folder doesn't exist: `"{{W}}\nope`".")
ok := RunSteps([["waitfile", "D", "{{Rel}}\*.pdf", "0.5"]], V("Rel", "relative\dir"))
MustFail("waitfile: a relative folder", ok, "The folder to watch must be a full path, like C:\Scans.")
ok := RunSteps([["waitfile", "D", "{{W}}\{{Nobody}}", "0.5"]], V("W", w))
MustFail("waitfile: an unresolved value", ok, '"{{W}}\{{Nobody}}" still has {{Nobody}} in it ' dash
    ' nothing has set that value.')
ok := RunSteps([["waitfile", "D", "{{W}}\{{Empty}}", "0.5"]], V("W", w, "Empty", "  "))
MustFail("waitfile: a blank value", ok, "The value {{Empty}} is blank.")
SetTimer(MakeFile.Bind(w "\~$x.pdf"), -50)
SetTimer(MakeFile.Bind(w "\desktop.ini"), -50)
SetTimer(MakeFile.Bind(w "\y.pdf.part"), -50)
SetTimer(MakeFile.Bind(w "\z.tmp"), -50)
wfTrayLast := ""
ok := RunSteps([["waitfile", "D", "{{W}}", "0.5"]], V("W", w))
MustFail("waitfile: scratch/partial names are never returned", ok, 'No new file matching "{{W}}" showed up within 0.5 s.')

; 4l. a 0-byte file must stay 0 bytes for wfFileZeroHoldMs
w := NewDir("zero")
SetTimer(MakeEmpty.Bind(w "\empty.pdf"), -50)
t0 := A_TickCount
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
Check("waitfile: a 0-byte file is returned only after the hold", ok && lastVars["D"] == w "\empty.pdf"
    && A_TickCount - t0 >= 350, A_TickCount - t0 " ms")

; 4l2. Firefox's shape: a 0-byte placeholder x.pdf beside a growing
; x.pdf.part, for longer than the 0-byte hold; at the end the placeholder
; goes and the .part becomes x.pdf. The empty placeholder must never be
; returned -- the sibling .part says the download isn't finished.
ffFile := "", ffPart := "", ffN := 0, ffBytes := 0, ffDone := false
FfStart() {
    global
    MakeEmpty(ffFile)
    FfChunk()
    SetTimer(FfTick, 60)
}
FfChunk() {
    global
    try {
        FileAppend("chunk-", ffPart)
        ffBytes += 6
    }
}
FfTick() {
    global
    if (ffN < 10) {
        ffN += 1
        FfChunk()
        return
    }
    try FileDelete(ffFile)
    try FileMove(ffPart, ffFile)
    if !FileExist(ffPart) {
        SetTimer(FfTick, 0)
        ffDone := true
    }
}
w := NewDir("firefox")
ffFile := w "\x.pdf", ffPart := w "\x.pdf.part"
SetTimer(FfStart, -50)
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
SetTimer(FfTick, 0)
sz := -1
try sz := FileGetSize(w "\x.pdf")
Check("waitfile: a 0-byte placeholder beside a growing .part waits for the real file", ok
    && lastVars["D"] == w "\x.pdf" && ffDone && sz = ffBytes && sz > 0,
    "ok=" ok " done=" ffDone " size=" sz "/" ffBytes)

; 4l3. a file written in chunks and CLOSED between writes (a scanner, a copy
; tool): readable all along, but its size changes on every poll -- it is
; returned only when two polls in a row see the same size and time.
ckFile := "", ckN := 0, ckBytes := 0, ckDone := false
CkTick() {
    global
    try {
        FileAppend("0123456789", ckFile)
        ckBytes += 10
    }
    ckN += 1
    if (ckN >= 15) {
        SetTimer(CkTick, 0)
        ckDone := true
    }
}
w := NewDir("chunks")
ckFile := w "\scan.pdf"
wfFilePollMs := 150                  ; every poll window holds several writes
SetTimer(CkTick, 30)
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
SetTimer(CkTick, 0)
wfFilePollMs := 50
sz := -1
try sz := FileGetSize(w "\scan.pdf")
Check("waitfile: a file still growing between closed writes is returned only when it stops", ok
    && lastVars["D"] == w "\scan.pdf" && ckDone && sz = ckBytes, "ok=" ok " done=" ckDone " size=" sz "/" ckBytes)

; 4m. Stop mid-wait: "stopped", no failure, quickly
w := NewDir("stop")
stopAt := A_TickCount + 300
wfRunAbortCheck := () => A_TickCount >= stopAt
t0 := A_TickCount
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
wfRunAbortCheck := ""
Check("waitfile: Stop ends the wait at once, quietly", !ok && WfRunOutcome() = "stopped"
    && wfRun["failed_step"] = 0 && wfRun["reason"] = "" && A_TickCount - t0 < 1500,
    WfRunOutcome() " " (A_TickCount - t0) " ms")

; 4n. a VALUE can't redirect the watched folder: dots, wildcards, and a
; value holding a folder level ("\" or "/") are refused before anything is
; watched; " Smith" and "Smith." watch the existing Smith folder.
wr := NewDir("watchroot")
DirCreate(wr "\Inbox\Smith")
watchBad(tail) => "The folder to watch isn't a valid folder " dash " " tail "."
levelBad(c) => "The value {{Sub}} holds a `"" c "`", which would add a folder level here."
for c in [["..", watchBad("one of its folder names is only dots")], [".", watchBad("one of its folder names is only dots")]
        , ["/", levelBad("/")], ["N/A", levelBad("/")], ["Smith*", watchBad('one of its folder names contains "*"')]
        , ["a\..\..\b", levelBad("\")], ["Sm?th", watchBad('one of its folder names contains "?"')]
        , [".. .", watchBad("one of its folder names is only dots")], ["James\Smith", levelBad("\")]
        , ["Smith\2024", levelBad("\")]] {
    ok := RunSteps([["waitfile", "D", "{{Root}}\Inbox\{{Sub}}", "0.5"]], V("Root", wr, "Sub", c[1]))
    MustFail("waitfile: the value '" c[1] "' can't redirect the watched folder", ok, c[2])
}
; Only the author's wildcards are wildcards: a value in the PATTERN part
; holding * or ? would widen what the step waits for.
wp := NewDir("watchpat")
DirCreate(wp "\Inbox\Pat")
MakeFile(wp "\Inbox\Pat\old.pdf")
ok := RunSteps([["waitfile", "D", "{{Root}}\Inbox\Pat\{{Pre}}*.pdf", "0.5"]], V("Root", wp, "Pre", "*"))
MustFail("waitfile: a value holding * in the pattern is refused", ok,
    "The value {{Pre}} holds a `"*`", which would make this step wait for other files too.")
ok := RunSteps([["waitfile", "D", "{{Pre}}?.pdf", "0.5"]], V("Pre", "st?"))
MustFail("waitfile: ...and ? in a Downloads pattern", ok,
    "The value {{Pre}} holds a `"?`", which would make this step wait for other files too.")
SetTimer(MakeFile.Bind(wp "\Inbox\Pat\Smith 1099.pdf"), -100)
ok := RunSteps([["waitfile", "D", "{{Root}}\Inbox\Pat\{{Pre}}*.pdf", "5"]], V("Root", wp, "Pre", "Smith"))
Check("waitfile: a plain value in the pattern still matches", ok
    && lastVars["D"] == wp "\Inbox\Pat\Smith 1099.pdf", lastVars.Has("D") ? lastVars["D"] : WfRunOutcome())
; A value that IS the whole field, or its whole first part, may be a path.
SetTimer(MakeFile.Bind(wp "\Inbox\Pat\whole.pdf"), -100)
ok := RunSteps([["waitfile", "D", "{{P}}\*.pdf", "5"]], V("P", wp "\Inbox\Pat"))
Check("waitfile: a path value as the whole first part is fine", ok
    && lastVars["D"] == wp "\Inbox\Pat\whole.pdf", lastVars.Has("D") ? lastVars["D"] : WfRunOutcome())
SetTimer(MakeFile.Bind(wr "\Inbox\Smith\Quokka 1099.pdf"), -100)
ok := RunSteps([["waitfile", "D", "{{Root}}\Inbox\{{Sub}}", "5"]], V("Root", wr, "Sub", " Smith"))
Check("waitfile: ' Smith' watches the existing Smith folder", ok
    && lastVars["D"] == wr "\Inbox\Smith\Quokka 1099.pdf", lastVars.Has("D") ? lastVars["D"] : WfRunOutcome())
SetTimer(MakeFile.Bind(wr "\Inbox\Smith\second.pdf"), -100)
ok := RunSteps([["waitfile", "D", "{{Root}}\Inbox\{{Sub}}\*.pdf", "5"]], V("Root", wr, "Sub", "Smith."))
Check("waitfile: 'Smith.' watches the existing Smith folder too", ok
    && lastVars["D"] == wr "\Inbox\Smith\second.pdf", lastVars.Has("D") ? lastVars["D"] : WfRunOutcome())
Check("...and no second folder was ever made", Dirs(wr "\Inbox") == "Smith", Dirs(wr "\Inbox"))

; ---------- 5. renamefile -----------------------------------------------------
; 5a. the extension is always kept
w := NewDir("ext")
MakeFile(w "\the.pdf")
ok := RunSteps([["renamefile", "{{F}}", "2025.11.10 Smith", ""]], V("F", w "\the.pdf"))
Check("rename: a dotted name gets the extension added", ok && Names(w) == "2025.11.10 Smith.pdf", Names(w))
ok := RunSteps([["renamefile", "{{F}}", "James.PDF", ""]], V("F", w "\2025.11.10 Smith.pdf"))
Check("rename: a name already ending in .pdf (any case) is used as is", ok && Names(w) == "James.PDF", Names(w))
ok := RunSteps([["renamefile", "{{F}}", "Jamespdf", ""]], V("F", w "\James.PDF"))
Check("rename: 'Jamespdf' is not '.pdf' -- the extension is added", ok && Names(w) == "Jamespdf.PDF", Names(w))
MakeFile(w "\README")
ok := RunSteps([["renamefile", "{{F}}", "Notes", ""]], V("F", w "\README"))
Check("rename: a file without an extension gets none", ok && InStr(Names(w), "|Notes") && !InStr(Names(w), "Notes."),
    Names(w))

; 5a2. what is NOT an extension: a "last dot" part with a space, a
; dotfile; an extensionless source takes the name exactly as typed and a
; clash numbers at the end.
w := NewDir("noext")
MakeFile(w "\Smith Jr. final")
ok := RunSteps([["renamefile", "{{F}}", "James", ""]], V("F", w "\Smith Jr. final"))
Check("rename: 'Smith Jr. final' (no extension) -> 'James'", ok && Names(w) == "James", Names(w))
MakeFile(w "\.hidden")
ok := RunSteps([["renamefile", "{{F}}", "new", ""]], V("F", w "\.hidden"))
Check("rename: '.hidden' (a dotfile, no extension) -> 'new'", ok && Names(w) == "James|new", Names(w))
MakeFile(w "\Smith Jr. final")
ok := RunSteps([["renamefile", "{{F}}", "James", ""]], V("F", w "\Smith Jr. final"))
Check("rename: an extensionless name that clashes numbers at the end: 'James (2)'", ok
    && Names(w) == "James|James (2)|new", Names(w))
MakeFile(w "\Smith Jr. final")
ok := RunSteps([["renamefile", "{{F}}", "{{file_name}} v2", ""]], V("F", w "\Smith Jr. final"))
Check("rename: {{file_name}} of an extensionless 'Smith Jr. final' is the whole name", ok
    && Names(w) == "James|James (2)|new|Smith Jr. final v2", Names(w))

; 5b. numbering: never replaces (a client-like new name, given as a value:
; the note must name nothing)
w := NewDir("number")
MakeFile(w "\the.pdf", "new")
MakeFile(w "\Quokka 1099.pdf", "keep1")
MakeFile(w "\Quokka 1099 (2).pdf", "keep2")
wfTrayLast := ""
mark := LogMark()
ok := RunSteps([["renamefile", "{{F}}", "{{N}}", ""]], V("F", w "\the.pdf", "N", "Quokka 1099"))
Check("rename: a clash adds the next free number", ok
    && Names(w) == "Quokka 1099 (2).pdf|Quokka 1099 (3).pdf|Quokka 1099.pdf"
    && FileRead(w "\Quokka 1099.pdf") = "keep1" && FileRead(w "\Quokka 1099 (3).pdf") = "new", Names(w))
tail := LogSince(mark)
Check("...with exactly the log note (no name) and a local note",
    InStr(tail, "  note: renamed with a number added, so nothing was replaced`n") && !InStr(tail, "Quokka")
    && wfTrayLast == "A file with that name was already there, so a number was added to the new name.", tail)

; 5c. same name, case-only change
w := NewDir("same")
MakeFile(w "\smith.pdf")
ok := RunSteps([["renamefile", "{{F}}", "smith", ""]], V("F", w "\smith.pdf"))
Check("rename: the same name is success, nothing done", ok && Names(w) == "smith.pdf", Names(w))
ok := RunSteps([["renamefile", "{{F}}", "Smith", ""]], V("F", w "\smith.pdf"))
Check("rename: a case-only change really renames", ok && Names(w) == "Smith.pdf", Names(w))

; 5d. every WfFileNameProblem reason through the engine
w := NewDir("badname")
MakeFile(w "\the.pdf")
MakeFile(w "\noext")
bads := [["{{F}}", "a:b", "The new name isn't a valid file name " dash ' it contains ":".']
    , ["{{F}}", "   ", "The new name isn't a valid file name " dash " it is empty."]
    , ["{{G}}", "Notes.", "The new name isn't a valid file name " dash " it ends with a dot or a space."]
    , ["{{F}}", "CON", "The new name isn't a valid file name " dash " Windows reserves that name."]
    , ["{{F}}", "a{{Tab}}b", "The new name isn't a valid file name " dash " it contains a control character."]]
for c in bads {
    ok := RunSteps([["renamefile", c[1], c[2], ""]], V("F", w "\the.pdf", "G", w "\noext", "Tab", "`tz"))
    MustFail("rename refuses '" StrReplace(c[2], "{{Tab}}", "<tab>") "'", ok, c[3])
}
long := ""
loop 250
    long .= "n"
ok := RunSteps([["renamefile", "{{F}}", long, ""]], V("F", w "\the.pdf"))
MustFail("rename: a name too long for Windows", ok, "The new name is too long for Windows.")
Check("...and nothing was renamed", Names(w) == "noext|the.pdf", Names(w))
w9 := NewDir("toomany")
MakeFile(w9 "\Smith.pdf")
loop 998
    MakeFile(w9 "\Smith (" (A_Index + 1) ").pdf")
MakeFile(w9 "\the.pdf")
ok := RunSteps([["renamefile", "{{F}}", "Smith", ""]], V("F", w9 "\the.pdf"))
MustFail("rename: 999 taken names", ok, "Too many files already have that name.")
Check("...the file kept its name", FileExist(w9 "\the.pdf") != "")

; 5e. the file itself. The new-name value is a common word -- "file", "the"
; -- which WfUnsubst would put back into "The file to rename isn't there."
; ("The {{N}} to rename...", "isn't {{N}}re."): recorded as built.
for word in ["file", "the"] {
    ok := RunSteps([["renamefile", "{{F}}", "{{N}}", ""]], V("F", w "\gone.pdf", "N", word))
    MustFail("rename: a missing file (value '" word "': reason recorded exactly as built)", ok, "The file to rename isn't there.")
    ok := RunSteps([["renamefile", "{{F}}", "{{N}}", ""]], V("F", w, "N", word))
    MustFail("rename: a folder (value '" word "')", ok, "That's a folder " dash " this step renames a file.")
    ok := RunSteps([["renamefile", "{{F}}", "{{N}}", ""]], V("F", "the.pdf", "N", word))
    MustFail("rename: not a full path (value '" word "')", ok, "The file to rename must be a full path.")
}
; A wildcard, a dot segment or a "/" in the file's path is refused before
; Windows is asked (FileExist would match "*" against the folder).
for bad in ["\*", "\..\badname\the.pdf", "\the?.pdf", "/the.pdf"] {
    ok := RunSteps([["renamefile", "{{F}}", "{{N}}", ""]], V("F", w bad, "N", "the"))
    MustFail("rename: a file path ending '" bad "' isn't a valid path", ok, "The file to rename isn't a valid file path.")
}
Check("...none of them touched a file", Names(w) == "noext|the.pdf", Names(w))

; 5f. a file another program holds open without delete sharing
w := NewDir("locked")
MakeFile(w "\the.pdf")
HoldNoDelete(w "\the.pdf")
ok := RunSteps([["renamefile", "{{F}}", "Smith", ""]], V("F", w "\the.pdf"))
Release()
MustFail("rename: a file held open", ok, "The file is open in another program, so it couldn't be renamed.")
Check("...and there is still exactly one file, under its old name", Names(w) == "the.pdf", Names(w))

; 5f2. a lock that clears after ~150 ms (a browser or the virus scanner
; holding a fresh download for a moment): rename and move wait it out.
w := NewDir("lockclears")
d5 := NewDir("lockclears-dest")
MakeFile(w "\Quokka 1099.pdf")
wfFileLockMs := 1500
HoldNoDelete(w "\Quokka 1099.pdf")
SetTimer(Release, -150)
ok := RunSteps([["renamefile", "{{F}}", "Smith", ""]], V("F", w "\Quokka 1099.pdf"))
Release()
Check("rename: a lock that clears in a moment is waited out", ok && Names(w) == "Smith.pdf", Names(w))
HoldNoDelete(w "\Smith.pdf")
SetTimer(Release, -150)
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\Smith.pdf", "T", d5))
Release()
Check("move: a lock that clears in a moment is waited out, exactly one file", ok
    && Names(w) == "" && Names(d5) == "Smith.pdf", Names(w) " -> " Names(d5))
wfFileLockMs := 300

; 5g. the value follows the file
w := NewDir("follow")
MakeFile(w "\the.pdf")
ok := RunSteps([["set", "Download", "{{P}}", ""], ["renamefile", " {{Download}} ", "Smith", ""]
    , ["set", "After", "{{Download}}", ""]], V("P", w "\the.pdf"))
Check("rename: {{Download}} follows the file", ok && lastVars["After"] == w "\Smith.pdf",
    lastVars.Has("After") ? lastVars["After"] : "")
wfSelection := [w "\Smith.pdf"]
ok := RunSteps([["renamefile", '"{{selected_file}}"', "James", ""]])
Check("rename: {{selected_file}} follows the file (the selection snapshot)", ok
    && wfSelection[1] == w "\James.pdf" && Names(w) == "James.pdf", wfSelection[1])
wfSelection := ""

; 5h. {{file_name}}, and a user value that shadows it
w := NewDir("filename")
MakeFile(w "\the report.pdf")
ok := RunSteps([["renamefile", "{{F}}", "{{file_name}} - signed", ""]], V("F", w "\the report.pdf"))
Check("rename: {{file_name}} = the current name without its extension", ok
    && Names(w) == "the report - signed.pdf", Names(w))
ok := RunSteps([["renamefile", "{{F}}", "{{file_name}} v2", ""]], V("F", w "\the report - signed.pdf", "file_name", "Zed"))
Check("rename: a user value named file_name wins", ok && Names(w) == "Zed v2.pdf", Names(w))

; 5i. unresolved and blank values
ok := RunSteps([["renamefile", "{{Nope}}", "x", ""]])
MustFail("rename: an unresolved file value", ok, '"{{Nope}}" still has {{Nope}} in it ' dash ' nothing has set that value.')
ok := RunSteps([["renamefile", "{{F}}", "{{Client}} W-2", ""]], V("F", w "\Zed v2.pdf"))
MustFail("rename: an unresolved new-name value", ok, "The new name still has {{Client}} in it " dash
    " nothing has set that value.")
ok := RunSteps([["renamefile", "{{F}}", "{{Client}} W-2", ""]], V("F", w "\Zed v2.pdf", "Client", ""))
MustFail("rename: a blank new-name value", ok, "The value {{Client}} is blank.")
ok := RunSteps([["renamefile", "{{F}}", "x", ""]], V("F", " "))
MustFail("rename: a blank file value", ok, "The value {{F}} is blank.")
Check("...none of them touched the file", Names(w) == "Zed v2.pdf", Names(w))

; ---------- 6. movefile -------------------------------------------------------
; 6a. plain move into a client-like folder, the value follows
w := NewDir("move")
dest := NewDir("dest") "\Zebra Holdings"
DirCreate(dest)
MakeFile(w "\the.pdf", "doc")
ok := RunSteps([["set", "D", "{{P}}", ""], ["movefile", "{{D}}", "{{Dest}}", ""]], V("P", w "\the.pdf", "Dest", dest))
Check("move: the file is in the folder and gone from the old one", ok && Names(dest) == "the.pdf"
    && Names(w) == "" && lastVars["D"] == dest "\the.pdf", Names(dest))

; 6b. a missing folder: stops without create, made with create
MakeFile(w "\file.pdf")
ok := RunSteps([["movefile", "{{F}}", "{{Dest}}\Smith\2025", ""]], V("F", w "\file.pdf", "Dest", dest))
MustFail("move: a missing folder stops the run", ok, "The folder to move it to doesn't exist.")
Check("...and no folder was made", !DirExist(dest "\Smith"))
ok := RunSteps([["movefile", "{{F}}", "{{Dest}}\Smith\2025\", "create"]], V("F", w "\file.pdf", "Dest", dest))
Check("move: create makes every level and moves the file", ok && Names(dest "\Smith\2025") == "file.pdf")

; 6b2. the create flag: junk is NOT create (a mistyped client name must not
; quietly start a new folder tree); "create" in any case is.
MakeFile(w "\junk.pdf")
ok := RunSteps([["movefile", "{{F}}", "{{Dest}}\James", "yes"]], V("F", w "\junk.pdf", "Dest", dest))
MustFail("move: a junk create flag ('yes') is read as blank", ok, "The folder to move it to doesn't exist.")
Check("...and no folder was made", !DirExist(dest "\James"))
ok := RunSteps([["movefile", "{{F}}", "{{Dest}}\James", "Create"]], V("F", w "\junk.pdf", "Dest", dest))
Check("move: 'Create' (any case) makes the folder", ok && Names(dest "\James") == "junk.pdf")
MakeFile(w "\junk2.pdf")
ok := RunSteps([["movefile", "{{F}}", "{{Dest}}\Brown", " CREATE "]], V("F", w "\junk2.pdf", "Dest", dest))
Check("move: ' CREATE ' makes the folder too", ok && Names(dest "\Brown") == "junk2.pdf")

; 6c. folders that aren't full paths
for c in [["relative\dir", "relative"], ["C:x", "drive-relative"], ["\x", "rooted"]] {
    MakeFile(w "\a.pdf")
    ok := RunSteps([["movefile", "{{F}}", "{{T}}", "create"]], V("F", w "\a.pdf", "T", c[1]))
    MustFail("move: a " c[2] " folder is refused", ok, "The folder to move it to must be a full path, like C:\Clients\Smith.")
}
ok := RunSteps([["movefile", "{{F}}", "{{T}}", "create"]], V("F", w "\a.pdf", "T", dest "\\sub"))
MustFail("move: an empty folder name is refused", ok, "The folder to move it to isn't a valid folder " dash
    " one of its folder names is empty.")
Check("...and the file never moved", Names(w) == "a.pdf", Names(w))

; 6c2. a VALUE can never send the file outside Clients\<one valid name>,
; with or without create. " Smith" and "Smith." go into the EXISTING
; Smith folder; everything else fails with a fixed reason and the file
; stays where it was. ("Smith*" must not match "Smith James" either.)
cr := NewDir("d1")
clients := cr "\Clients"
DirCreate(clients "\Smith"), DirCreate(clients "\Smith James")
src := NewDir("d1-src")
moveBad(tail) => "The folder to move it to isn't a valid folder " dash " " tail "."
clientLevel(c) => "The value {{Client}} holds a `"" c "`", which would add a folder level here."
d1 := [[".", moveBad("one of its folder names is only dots")], ["..", moveBad("one of its folder names is only dots")]
    , ["/", clientLevel("/")], ["N/A", clientLevel("/")], ["Smith*", moveBad('one of its folder names contains "*"')]
    , ["a\..\..\b", clientLevel("\")]
    , ["Smith James\..\..\..", clientLevel("\")], ["CON", moveBad("Windows reserves one of its folder names")]
    , [".. .", moveBad("one of its folder names is only dots")]
    , ["James\Smith", clientLevel("\")], ["Smith\2024", clientLevel("\")]]
for c in d1
    for cflag in ["", "create"] {
        MakeFile(src "\Quokka 1099.pdf")
        ok := RunSteps([["movefile", "{{F}}", "{{Root}}\Clients\{{Client}}", cflag]]
            , V("F", src "\Quokka 1099.pdf", "Root", cr, "Client", c[1]))
        MustFail("move: the value '" c[1] "' (" (cflag = "" ? "no create" : "create") ") is refused", ok, c[2])
    }
Check("...'James\Smith' filed nothing inside the James folder", !DirExist(clients "\James"))
Check("...every refused file stayed where it was", Names(src) == "Quokka 1099.pdf", Names(src))
ok := RunSteps([["movefile", "{{F}}", "{{Root}}\Clients\{{Client}}", "create"]]
    , V("F", src "\Quokka 1099.pdf", "Root", cr, "Client", " Smith"))
Check("move: ' Smith' goes into the existing Smith folder, the value follows the NORMALISED path", ok
    && Names(clients "\Smith") == "Quokka 1099.pdf" && lastVars["F"] == clients "\Smith\Quokka 1099.pdf",
    Names(clients "\Smith") " / " (lastVars.Has("F") ? lastVars["F"] : ""))
MakeFile(src "\Quokka 1099.pdf")
ok := RunSteps([["movefile", "{{F}}", "{{Root}}\Clients\{{Client}}", ""]]
    , V("F", src "\Quokka 1099.pdf", "Root", cr, "Client", "Smith."))
Check("move: 'Smith.' goes into the existing Smith folder too (numbered)", ok
    && Names(clients "\Smith") == "Quokka 1099 (2).pdf|Quokka 1099.pdf", Names(clients "\Smith"))
Check("...nothing landed anywhere else: no new folder, no stray file",
    Dirs(clients) == "Smith|Smith James" && Names(clients) == "" && Names(clients "\Smith James") == ""
    && Names(cr) == "" && Dirs(cr) == "Clients" && Names(src) == "" && Names(fx) == "",
    Dirs(clients) " / " Names(clients) " / " Names(cr) " / " Names(fx))

; 6d. numbering; same folder
d2 := NewDir("dest2")
MakeFile(d2 "\a.pdf", "keep")
mark := LogMark()
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\a.pdf", "T", d2))
Check("move: a clash adds a number, nothing replaced", ok && Names(d2) == "a (2).pdf|a.pdf"
    && FileRead(d2 "\a.pdf") = "keep", Names(d2))
Check("...with exactly the log note", InStr(LogSince(mark), "  note: moved with a number added, so nothing was replaced`n"))
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", d2 "\a.pdf", "T", d2 "\"))
Check("move: to its own folder is success, nothing done", ok && Names(d2) == "a (2).pdf|a.pdf", Names(d2))
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", d2 "\a.pdf", "T", d2 " ."))
Check("move: to its own folder written 'x .' is the same folder", ok && Names(d2) == "a (2).pdf|a.pdf", Names(d2))

; 6e. the copy-then-delete path (another drive), forced on one volume
w := NewDir("copysrc")
d3 := NewDir("copydst")
MakeFile(w "\the.pdf", "payload")
FileSetAttrib("+R", w "\the.pdf")
wfFileForceCopy := true
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\the.pdf", "T", d3))
Check("move (copy path): the file arrives, the read-only source is gone", ok && Names(d3) == "the.pdf"
    && Names(w) == "" && FileRead(d3 "\the.pdf") = "payload", Names(w) " -> " Names(d3))
try FileSetAttrib("-R", d3 "\the.pdf")
MakeFile(w "\held.pdf", "payload")
MakeFile(d3 "\held.pdf", "other")
HoldNoDelete(w "\held.pdf")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\held.pdf", "T", d3))
Release()
wfFileForceCopy := false
MustFail("move (copy path): a source that can't be deleted fails", ok,
    "The file is open in another program, so it couldn't be moved.")
Check("...and its copy was removed again: never two copies", Names(w) == "held.pdf"
    && Names(d3) == "held.pdf|the.pdf" && FileRead(d3 "\held.pdf") = "other", Names(w) " / " Names(d3))

; 6f. rename after move (the value followed the file)
w := NewDir("moverename")
d4 := NewDir("moverename-dest")
MakeFile(w "\the.pdf")
ok := RunSteps([["set", "D", "{{P}}", ""], ["movefile", "{{D}}", "{{T}}", ""], ["renamefile", "{{D}}", "Smith", ""]]
    , V("P", w "\the.pdf", "T", d4))
Check("move then rename acts on the moved file", ok && Names(d4) == "Smith.pdf" && Names(w) == "", Names(d4))

; 6g. reasons
ok := RunSteps([["movefile", "{{F}}", "{{T}}\{{Client}}", "create"]], V("F", d4 "\Smith.pdf", "T", d4, "Client", ""))
MustFail("move: a blank folder value never files into the parent", ok, "The value {{Client}} is blank.")
ok := RunSteps([["movefile", "{{F}}", "{{T}}\{{Nobody}}", "create"]], V("F", d4 "\Smith.pdf", "T", d4))
MustFail("move: an unresolved folder value", ok, '"{{T}}\{{Nobody}}" still has {{Nobody}} in it ' dash
    ' nothing has set that value.')
Check("...no folder named {{Nobody}} was made", Names(d4) == "Smith.pdf" && !DirExist(d4 "\{{Nobody}}"))
ok := RunSteps([["movefile", "{{F}}", "{{T}}\sub", "create"]], V("F", d4 "\Smith.pdf", "T", d4 "\Smith.pdf"))
MustFail("move: a folder that can't be made (a file is in the way)", ok, "The folder couldn't be created.")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", d4 "\Smith.pdf", "T", d4 "\Smith.pdf"))
MustFail("move: a FILE named as the folder", ok, "The folder to move it to doesn't exist.")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", d4, "T", d2))
MustFail("move: a folder as the file", ok, "That's a folder " dash " this step moves a file.")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", d4 "\nope.pdf", "T", d2))
MustFail("move: a missing file", ok, "The file to move isn't there.")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", "nope.pdf", "T", d2))
MustFail("move: a file that isn't a full path", ok, "The file to move must be a full path.")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", d4 "\*.pdf", "T", d2))
MustFail("move: a wildcard in the file's path", ok, "The file to move isn't a valid file path.")
Check("...the file stayed", Names(d4) == "Smith.pdf", Names(d4))

; ---------- 7. dry run, and the test shim (children) -------------------------
; A child process: `extra` is "/include <shim>" -- loading a shim here would
; change every call in this suite. Returns the child's out file's text.
RunChild(name, body, extra) {
    global fx, hpid
    host := fx "\" name ".ahk"
    out := fx "\" name ".out"
    FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n"
        . '#Include "' A_ScriptDir '\..\lib\Workflow.ahk"' "`n" body "`nExitApp(0)`n", host, "UTF-8")
    hpid := 0
    SetTimer(KillHost, -30000)
    RunWait('"' A_AhkPath '" /ErrorStdOut ' extra ' "' host '"', fx, "Hide", &hpid)
    SetTimer(KillHost, 0)
    t := ""
    try t := FileRead(out, "UTF-8")
    return t
}
hpid := 0
KillHost() {
    global hpid
    if hpid
        WfKillTree(hpid)
}
w := NewDir("dry")
dryDest := fx "\dry-dest-never-made"
MakeFile(w "\the.pdf")
tlog := fx "\dry-test-log.txt"
EnvSet("VOICEKIT_TEST_LOG", tlog)
hout := RunChild("dry-host"
    , 'wfLogFolder := "' wfLogFolder '"' "`n"
    . "wfTrayOff := true`nwfRunQuiet := true`nwfRunName := `"VKFilesDry`"`n"
    . 'wfDownloadsOverride := "' dl '"' "`n"
    . "vals := Map()`nvals.CaseSense := false`n"
    . 'vals["W"] := "' w '"' "`n"
    . 'vals["F"] := "' w '\the.pdf"' "`n"
    . 'vals["Dest"] := "' dryDest '"' "`n"
    . "seen := Map()`nt0 := A_TickCount`n"
    . 'ok := RunWorkflowSteps([["waitfile", "D", "{{W}}\*.pdf", "3"], ["renamefile", "{{F}}", "Smith", ""]'
    . ', ["movefile", "{{F}}", "{{Dest}}", "create"]], vals, "", seen)' "`n"
    . 'FileAppend(ok "|" (A_TickCount - t0) "|" seen["D"] "|" seen["F"], "' fx '\dry-host.out", "UTF-8")'
    , '/include "' A_ScriptDir '\..\lib\DryRunShim.ahk"')
EnvSet("VOICEKIT_TEST_LOG")
tl := ""
try tl := FileRead(tlog, "UTF-8")
hp := StrSplit(hout, "|")
Check("dry run: the run succeeds without waiting", hp.Length = 4 && hp[1] = "1" && hp[2] < 2000, hout)
Check("dry run: the waitfile value is a placeholder from the step as written",
    hp.Length = 4 && hp[3] == "{{W}}\*.pdf\(dry run - no file)", hout)
Check("dry run: nothing renamed, nothing moved, no folder made, the value unchanged",
    Names(w) == "the.pdf" && !DirExist(dryDest) && hp.Length = 4 && hp[4] == w "\the.pdf", Names(w))
Check("dry run: each step logged to the shim with its step number",
    RegExMatch(tl, '"fn":"waitfile"[^\n]*"step":1\b') && RegExMatch(tl, '"fn":"renamefile"[^\n]*"step":2\b')
    && RegExMatch(tl, '"fn":"movefile"[^\n]*"step":3\b'), tl)

; Under the test shim (run_automation(test=True)) the failure popup is
; WRITTEN to the test log, which travels: it must say only what the record
; says -- no resolved folder (`detail`), no "with values filled in".
; Same for the quiet tray note.
w := NewDir("shim")
MakeFile(w "\Quokka 1099.pdf")
slog := fx "\shim-test-log.txt"
EnvSet("VOICEKIT_TEST_LOG", slog)
sout := RunChild("shim-host"
    , 'wfLogFolder := "' wfLogFolder '"' "`n"
    . "wfTrayOff := true`nwfRunQuiet := false`nwfRunName := `"VKFilesShim`"`n"
    . "vals := Map()`nvals.CaseSense := false`n"
    . 'vals["F"] := "' w '\Quokka 1099.pdf"' "`n"
    . 'vals["Dest"] := "' fx '\Zebra Holdings"' "`n"
    . 'vals["Client"] := "Zebra Holdings"' "`n"
    . 'vals["Win"] := "Zebra Holdings Window"' "`n"
    . 'ok1 := RunWorkflowSteps([["movefile", "{{F}}", "{{Dest}}\{{Client}}", ""]], vals)' "`n"
    . "wfRunQuiet := true`nwfTrayOff := false`n"
    . 'ok2 := RunWorkflowSteps([["waitwin", "{{Win}}", "0.3", ""]], vals)' "`n"
    . 'FileAppend(ok1 "|" ok2 "|" WfTestShimLoaded(), "' fx '\shim-host.out", "UTF-8")'
    , '/include "' A_ScriptDir '\..\lib\TestShim.ahk"')
EnvSet("VOICEKIT_TEST_LOG")
sl := ""
try sl := FileRead(slog, "UTF-8")
mbox := "", tip := ""
loop parse sl, "`n", "`r" {
    if InStr(A_LoopField, '"kind":"MsgBox"')
        mbox := A_LoopField
    else if InStr(A_LoopField, '"kind":"TrayTip"')
        tip := A_LoopField
}
Check("test shim: both runs failed, and the engine saw the shim", sout == "0|0|1", sout)
Check("test shim: the popup holds the reason and the step AS WRITTEN",
    InStr(mbox, "The folder to move it to doesn't exist.") && InStr(mbox, "Move file  {{F}}  ->  {{Dest}}\\{{Client}}"), mbox)
Check("test shim: ...and no resolved value, no detail, no 'with values filled in'",
    mbox != "" && !InStr(mbox, "Zebra") && !InStr(mbox, "Zorbel") && !InStr(mbox, "Quokka")
    && !InStr(mbox, "with values filled in") && !InStr(mbox, "Check the name"), mbox)
Check("test shim: the quiet tray note carries the record's reason (the window as written)",
    InStr(tip, "{{Win}}") && !InStr(tip, "Zebra"), tip)
Check("test shim: outside a test run the engine finds no shim", !WfTestShimLoaded())

; ---------- 8. inputs: {{Name}} anywhere a value goes ------------------------
Joined(arr) {
    out := ""
    for x in arr
        out .= (A_Index > 1 ? "|" : "") x
    return out
}
; Asks first (step order), then every other input in step order, fields a,
; b, c within a step. Excepted: a keys step, a capture command line, a
; renamefile/movefile's FILE. Built-ins and names a step defines never are.
inSteps := [["text", "{{Tax Year}} {{Client}}", "", ""]
    , ["ask", "Client", "", ""]
    , ["fill", "App", "{{Field}}", "{{Amount}} {{documents}}"]
    , ["waitfile", "Download", "{{Inbox}}\*.pdf", ""]
    , ["renamefile", "{{Download}}", "{{date:MM-DD-YYYY}} {{Client}} {{Form}} {{file_name}}", ""]
    , ["movefile", "{{Downlaod}}", "{{downloads}}\{{Year Folder}}", "create"]
    , ["keys", "^a{{Enter}}", "", ""]
    , ["capture", "Out", "tool.exe {{Cmd}} {{desktop}}", ""]
    , ["text", "{{Download}} {{Out}} {{date}}", "", ""]
    , ["ask", "Phone", "", ""]]
Check("inputs: asks first, then the rest in step order (fields a, b, c)",
    Joined(WfAskLabels(inSteps)) == "Client|Phone|Tax Year|Field|Amount|Inbox|Form|Year Folder",
    Joined(WfAskLabels(inSteps)))
Check("inputs: WfValueInputNames lists the non-ask inputs in the same order",
    Joined(WfValueInputNames(inSteps)) == "Tax Year|Field|Amount|Inbox|Form|Year Folder",
    Joined(WfValueInputNames(inSteps)))
Check("inputs: WfUndefinedVars reports only names in the excepted fields",
    Joined(WfUndefinedVars(inSteps)) == "Downlaod|Enter|Cmd", Joined(WfUndefinedVars(inSteps)))
Check("inputs: file_name is an ordinary name outside a rename's new name",
    Joined(WfAskLabels([["text", "{{file_name}}", "", ""]])) == "file_name"
    && Joined(WfAskLabels([["renamefile", "{{selected_file}}", "{{file_name}} old", ""]])) == ""
    && Joined(WfUndefinedVars([["renamefile", "{{selected_file}}", "{{file_name}} old", ""]])) == "")
Check("inputs: a waitfile name is a value, not an input, wherever it is used",
    Joined(WfAskLabels([["waitfile", "Scan", "", ""], ["set", "X", "{{scan}}", ""], ["text", "{{Scan}}", "", ""]])) == "")
Check("inputs: renamefile/movefile's file is never an input (a typo stays a warning)",
    Joined(WfAskLabels([["renamefile", "{{Statement}}", "x", ""], ["movefile", "{{Statement}}", "C:\x", ""]])) == ""
    && Joined(WfUndefinedVars([["renamefile", "{{Statement}}", "x", ""]])) == "Statement")
Check("inputs: a name in BOTH an excepted field and a value field is an input, not flagged",
    Joined(WfAskLabels([["keys", "{{K}}", "", ""], ["text", "{{K}}", "", ""]])) == "K"
    && WfUndefinedVars([["keys", "{{K}}", "", ""], ["text", "{{K}}", "", ""]]).Length = 0)
; Names only: the authoring checks never READ a value -- not the selection
; snapshot (selected_file would take one from Explorer), not the clipboard,
; not a known folder. wfBuiltinReads counts every WfBuiltinVar call.
saveSel := wfSelection, wfSelection := ""
allB := [["text", "{{clipboard}} {{date}} {{time}} {{datetime}} {{selected_file}} {{selected_files}} "
        . "{{downloads}} {{documents}} {{desktop}} {{date:YYYY}} {{Client}}", "", ""]
    , ["fill", "{{clipboard}}", "{{downloads}}", "{{date:MM-DD}}"], ["keys", "{{clipboard}}", "", ""]
    , ["capture", "Out", "x {{desktop}}", ""], ["waitfile", "W", "{{downloads}}\{{date:YYYY}}", ""]
    , ["renamefile", "{{selected_file}}", "{{file_name}} {{date:MM-DD}}", ""]
    , ["movefile", "{{W}}", "{{documents}}\{{Client}}", "create"]]
reads := wfBuiltinReads
WfUndefinedVars(allB), WfValueInputNames(allB), WfAskLabels(allB), WfVarNames(allB)
for s in allB
    WfFileStepProblem(s[1], s[2], s[3], s[4])
Check("inputs: the authoring checks never read a built-in value", wfBuiltinReads = reads,
    (wfBuiltinReads - reads) " reads")
WfSubst("{{date}}", V())
Check("...(the counter does count a real read)", wfBuiltinReads = reads + 1)
Check("inputs: the authoring check never takes a selection snapshot", wfSelection == "")
wfSelection := saveSel

; A batch row feeds a set step's path and a rename's new name -- both inputs
; now, so both are columns (before 2026-11-10 the batch dropped them). The
; seam's pause stands in for the remembered one: the suite must not depend
; on logs\settings.ini.
w := NewDir("batch")
MakeFile(w "\a.pdf"), MakeFile(w "\b.pdf")
bSteps := fx "\BatchRename.steps.txt"
FileAppend("set|F|{{Dir}}\{{Which}}.pdf|`nrenamefile|{{F}}|{{Client}} W-2|`n", bSteps, "UTF-8")
bCsv := fx "\batch-rename.csv"
FileAppend("Dir,Which,Client`r`n" w ",a,Smith`r`n" w ",b,James`r`n", bCsv, "UTF-8")
Check("inputs: the batch's columns are the workflow's inputs",
    Joined(WfAskLabels(WorkflowLoad(bSteps))) == "Dir|Which|Client")
wfFileModeSeam := {pauseMs: 20}
t0 := A_TickCount
rb := RunWorkflowLoop(bSteps, "batch rename", 50, bCsv)
wfFileModeSeam := ""
Check("inputs: a batch row feeds a rename (the seam's pause, not settings.ini's)", rb = "ok"
    && Names(w) == "James W-2.pdf|Smith W-2.pdf" && A_TickCount - t0 < 1400, rb " " Names(w) " " (A_TickCount - t0) " ms")
wfRunQuiet := true, wfRunName := "VKFilesTest"

; ---------- 9. one pass per selected file ("open loop <name>") ---------------
; Through the real RunWorkflowLoop with a PINNED selection (Explorer is
; never read) and the test seam wfFileModeSeam: it answers the question,
; stands in for every input dialog, sets the pause and keeps the loop quiet.
Rec(sect, key) => IniRead(WfRecordFile(), sect, key, "")
seamLog := []                        ; what each input dialog would have shown
seamAnswers := []
SeamAnswer(label, suggestion, context) {
    global seamLog, seamAnswers
    seamLog.Push(label "=" suggestion "@" context)
    return seamLog.Length <= seamAnswers.Length ? {text: seamAnswers[seamLog.Length]} : ""
}
NewSeam(confirm := true, pauseMs := 50) {
    global seamLog
    seamLog := []
    return {confirm: confirm, pauseMs: pauseMs, Answer: SeamAnswer, asked: "", defaultNo: ""}
}
StepsFile(name, lines) {
    global fx
    p := fx "\" name ".steps.txt"
    try FileDelete(p)
    FileAppend(lines, p, "UTF-8")
    return p
}

; 9a. three files, an input asked PER FILE, prefilled with the last answer
w := NewDir("filemode")
MakeFile(w "\a.pdf"), MakeFile(w "\b.pdf"), MakeFile(w "\c.pdf")
fm := StepsFile("FilesDemo", "renamefile|{{selected_file}}|{{Client}} W-2|`n")
wfSelection := [w "\a.pdf", w "\b.pdf", w "\c.pdf"]
pinned := wfSelection
seamAnswers := ["Smith", "James", "James"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(fm, "files demo")
Check("file mode: 3 passes, each file renamed with its OWN answer", r = "ok"
    && Names(w) == "James W-2 (2).pdf|James W-2.pdf|Smith W-2.pdf", r " " Names(w))
Check("file mode: asked once, naming the files, default Yes",
    InStr(wfFileModeSeam.asked, '3 files are selected. Run "files demo" once for each file')
    && InStr(wfFileModeSeam.asked, "a.pdf") && InStr(wfFileModeSeam.asked, "c.pdf")
    && wfFileModeSeam.defaultNo = false, wfFileModeSeam.asked)
Check("file mode: each question says which file, prefilled with the previous answer",
    Joined(seamLog) == "Client=@File 1 of 3: a.pdf|Client=Smith@File 2 of 3: b.pdf|Client=James@File 3 of 3: c.pdf",
    Joined(seamLog))
Check("file mode: the record counts files, the loop ended by itself",
    Rec("FilesDemo", "outcome") = "ok" && Rec("FilesDemo", "passes_done") = "3"
    && Rec("FilesDemo", "passes_total") = "3", Rec("FilesDemo", "passes_done") "/" Rec("FilesDemo", "passes_total"))
Check("file mode: the finishing note says for 3 files", wfTrayLast == "Done " dash " ran 'files demo' for 3 files.",
    wfTrayLast)
Check("file mode: the snapshot list itself was never changed",
    pinned.Length = 3 && pinned[1] == w "\a.pdf" && pinned[3] == w "\c.pdf")

; 9b. a failing second file stops the third (quiet: the seam is set)
w := NewDir("filefail")
MakeFile(w "\x1.pdf"), MakeFile(w "\x3.pdf")
fm2 := StepsFile("FilesFail", "renamefile|{{selected_file}}|done {{file_name}}|`n")
wfSelection := [w "\x1.pdf", w "\x2.pdf", w "\x3.pdf"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(fm2, "files fail")
failRecs .= Rec("FilesFail", "reason") " || " Rec("FilesFail", "step") "`n"
Check("file mode: a failing second file stops the third", r = "failed"
    && Names(w) == "done x1.pdf|x3.pdf" && Rec("FilesFail", "failed_step") = "1"
    && Rec("FilesFail", "reason") == "The file to rename isn't there."
    && Rec("FilesFail", "passes_done") = "1" && Rec("FilesFail", "passes_total") = "3",
    r " " Names(w) " " Rec("FilesFail", "reason"))

; 9c. Stop pressed in the pause between files
w := NewDir("filestop")
MakeFile(w "\s1.pdf"), MakeFile(w "\s2.pdf"), MakeFile(w "\s3.pdf")
fm3 := StepsFile("FilesStop", "renamefile|{{selected_file}}|done {{file_name}}|`n")
wfSelection := [w "\s1.pdf", w "\s2.pdf", w "\s3.pdf"]
wfFileModeSeam := NewSeam(true, 2000)
SetTimer(WfLoopRequestStop, -700)
r := RunWorkflowLoop(fm3, "files stop")
Check("file mode: Stop between files ends it quietly, the rest untouched", r = "stopped"
    && Names(w) == "done s1.pdf|s2.pdf|s3.pdf" && Rec("FilesStop", "passes_done") = "1"
    && Rec("FilesStop", "passes_total") = "3", r " " Names(w))

; 9d. answered No: nothing runs
w := NewDir("fileno")
MakeFile(w "\n1.pdf"), MakeFile(w "\n2.pdf")
wfSelection := [w "\n1.pdf", w "\n2.pdf"]
wfFileModeSeam := NewSeam(false)
r := RunWorkflowLoop(StepsFile("FilesNo", "renamefile|{{selected_file}}|done {{file_name}}|`n"), "files no")
Check("file mode: No = cancelled, nothing renamed", r = "cancelled" && Names(w) == "n1.pdf|n2.pdf"
    && Rec("FilesNo", "outcome") = "cancelled", r " " Names(w))

; 9e. more than 20 files: default No, five names, "...and K more"
many := []
loop 23
    many.Push(w "\m" A_Index ".pdf")
wfSelection := many
wfFileModeSeam := NewSeam(false)
RunWorkflowLoop(StepsFile("FilesMany", "renamefile|{{selected_file}}|x|`n"), "files many")
Check("file mode: over 20 files defaults to No and says so",
    wfFileModeSeam.defaultNo = true && InStr(wfFileModeSeam.asked, "That's a lot of files " dash " 23 files")
    && InStr(wfFileModeSeam.asked, "m5.pdf") && !InStr(wfFileModeSeam.asked, "m6.pdf")
    && InStr(wfFileModeSeam.asked, Chr(0x2026) "and 18 more"), wfFileModeSeam.asked)

; 9e2. folders in the selection. A workflow that renames or moves
; files leaves them out: the passes, the counter and passes_total count
; files, and the question says so. Only folders: refused before anything.
; A workflow without such a step keeps every item.
w := NewDir("filedirs")
MakeFile(w "\f1.pdf"), MakeFile(w "\f2.pdf"), DirCreate(w "\Sub A"), DirCreate(w "\Sub B")
wfSelection := [w "\f1.pdf", w "\Sub A", w "\f2.pdf"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(StepsFile("FilesDirs", "renamefile|{{selected_file}}|done {{file_name}}|`n"), "files dirs")
Check("file mode: a selected folder is left out, the files are renamed", r = "ok"
    && Names(w) == "done f1.pdf|done f2.pdf" && Dirs(w) == "Sub A|Sub B"
    && Rec("FilesDirs", "passes_done") = "2" && Rec("FilesDirs", "passes_total") = "2", r " " Names(w))
Check("file mode: the question counts files and folders",
    InStr(wfFileModeSeam.asked, '3 items are selected: 2 files and 1 folder. Run "files dirs" once for each of '
    . "the 2 files, one after another? (The folder is left alone.)"), wfFileModeSeam.asked)
wfSelection := [w "\done f1.pdf", w "\Sub A", w "\Sub B"]
wfFileModeSeam := NewSeam(false)
RunWorkflowLoop(StepsFile("FilesDirs1", "renamefile|{{selected_file}}|x {{file_name}}|`n"), "files dirs")
Check("file mode: one file and two folders -- 'on that one file?'",
    InStr(wfFileModeSeam.asked, '3 items are selected: 1 file and 2 folders. Run "files dirs" on that one file? '
    . "(The folders are left alone.)"), wfFileModeSeam.asked)
wfSelection := [w "\Sub A", w "\Sub B"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(StepsFile("FilesOnlyDirs", "movefile|{{selected_file}}|{{downloads}}|`n"), "files only dirs")
Check("file mode: only folders selected -- refused, nothing asked or moved", r = "error"
    && wfFileModeSeam.asked == "" && Rec("FilesOnlyDirs", "reason")
    == "Only folders are selected " dash " this workflow renames or moves files." && Dirs(w) == "Sub A|Sub B",
    r " " Rec("FilesOnlyDirs", "reason"))
wfSelection := [w "\done f1.pdf", w "\Sub A"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(StepsFile("FilesKeepDirs", "set|F|{{selected_file}}|`n"), "files keep dirs")
Check("file mode: a workflow that doesn't rename or move keeps the folders", r = "ok"
    && Rec("FilesKeepDirs", "passes_total") = "2" && InStr(wfFileModeSeam.asked, "2 files are selected"),
    r " " Rec("FilesKeepDirs", "passes_total"))

; 9f. what stays exactly as before
oneSteps := StepsFile("FilesOne", "set|F|{{selected_file}}|`n")
wfSelection := [w "\done f1.pdf"]
wfFileModeSeam := NewSeam()
SetTimer(WfLoopRequestStop, -500)
r := RunWorkflowLoop(oneSteps, "files one", 50)
Check("one file selected: the ordinary loop (no question, runs until stopped)",
    r = "stopped" && wfFileModeSeam.asked == "" && Rec("FilesOne", "passes_done") >= 1
    && Rec("FilesOne", "passes_total") = Rec("FilesOne", "passes_done"), r " asked=" wfFileModeSeam.asked)
wfSelection := []
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(oneSteps, "files one")
Check("nothing selected: the same refusal as before", r = "error" && wfFileModeSeam.asked == ""
    && InStr(Rec("FilesOne", "reason"), "found 0"), Rec("FilesOne", "reason"))
bothSteps := StepsFile("FilesBoth", "set|F|{{selected_file}}|`nset|G|{{selected_files}}|`n")
wfSelection := [w "\n1.pdf", w "\n2.pdf", w "\n3.pdf"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(bothSteps, "files both")
Check("singular + plural with 3 files: refused as before", r = "error" && wfFileModeSeam.asked == ""
    && InStr(Rec("FilesBoth", "reason"), "found 3"), Rec("FilesBoth", "reason"))
wfFileModeSeam := ""
oneCsv := fx "\one-row.csv"
FileAppend("Unused`r`nx`r`n", oneCsv, "UTF-8")
wfSelection := [w "\n1.pdf", w "\n2.pdf", w "\n3.pdf"]
r := RunWorkflowLoop(oneSteps, "files one", , oneCsv)
Check("a headless batch with 3 files: refused as before (never file mode)", r = "error"
    && InStr(Rec("FilesOne", "reason"), "found 3"), Rec("FilesOne", "reason"))
wfSelection := [w "\n1.pdf"]
r := RunWorkflowLoop(oneSteps, "files one", , oneCsv)
Check("a headless batch with 1 file: runs its rows as before", r = "ok"
    && Rec("FilesOne", "passes_total") = "1", r)
wfSelection := [w "\n1.pdf"]
r := RunWorkflowLoop(oneSteps, "files one", , oneCsv, true)
Check("...and the same with the hand-over flag: a batch ignores it, its rows run", r = "ok"
    && Rec("FilesOne", "passes_total") = "1", r)

; 9f2. a loop handed over by a plain "open <name>" with several files
; (handOver, LoopRunner's "handover" argument): one pass per file, or
; nothing -- never the ordinary loop, never a question. The workflow has an
; input, so a question would show in the seam's log. A hand-over that ran
; the ordinary loop instead would ask for its input in a window and then
; never end on its own: 3 s in, that window is closed and Stop pressed, so
; it shows as a failure rather than a hang.
HandOverGuard() {
    try WinClose("Loop files hand ahk_pid " DllCall("GetCurrentProcessId", "uint"))
    WfLoopRequestStop()
}
R_GONE := "Handed over for several selected files, but they were no longer selected when the loop started - nothing ran."
hoSteps := StepsFile("FilesHand", "set|F|{{selected_file}}|`nset|G|{{Client}}|`n")
hw := NewDir("handover")
MakeFile(hw "\Smith 1099.pdf"), MakeFile(hw "\James W-2.pdf")
for sel in [[hw "\Smith 1099.pdf"], []] {
    what := sel.Length ? "one file" : "no file"
    wfSelection := sel, wfTrayLast := ""
    wfFileModeSeam := NewSeam()
    try IniDelete(WfRecordFile(), "FilesHand")
    SetTimer(HandOverGuard, -3000)
    r := RunWorkflowLoop(hoSteps, "files hand", 50, , true)
    SetTimer(HandOverGuard, 0)
    Check("hand-over, " what " still selected: cancelled, no pass, no question, no input asked",
        r = "cancelled" && wfFileModeSeam.asked == "" && seamLog.Length = 0 && Rec("FilesHand", "passes_done") = "",
        r " asked=" wfFileModeSeam.asked " inputs=" seamLog.Length " passes=" Rec("FilesHand", "passes_done"))
    Check("...recorded as cancelled with the fixed reason (no file name)",
        Rec("FilesHand", "outcome") = "cancelled" && Rec("FilesHand", "reason") == R_GONE, Rec("FilesHand", "reason"))
    Check("...and one sentence tells the user to select the files again and say the phrase",
        wfTrayLast == "The files were no longer selected when the loop started, so nothing ran " dash
        . ' select them again in File Explorer and say "open files hand".', wfTrayLast)
}
wfSelection := [hw "\Smith 1099.pdf", hw "\James W-2.pdf"]
seamAnswers := ["Zebra Holdings", "Zebra Holdings"]
wfFileModeSeam := NewSeam()
r := RunWorkflowLoop(hoSteps, "files hand", 50, , true)
Check("hand-over, two files still selected: asked once, then one pass per file, as before",
    r = "ok" && InStr(wfFileModeSeam.asked, '2 files are selected. Run "files hand" once for each file')
    && seamLog.Length = 2 && Rec("FilesHand", "passes_done") = "2" && Rec("FilesHand", "passes_total") = "2",
    r " asked=" wfFileModeSeam.asked " inputs=" seamLog.Length " passes=" Rec("FilesHand", "passes_done"))
wfSelection := [w "\done f1.pdf"]
wfFileModeSeam := NewSeam()
SetTimer(WfLoopRequestStop, -500)
r := RunWorkflowLoop(oneSteps, "files one", 50, , false)
Check("the plain way (no hand-over) with one file: still the ordinary loop, until stopped",
    r = "stopped" && wfFileModeSeam.asked == "" && Rec("FilesOne", "passes_done") >= 1, r)
wfFileModeSeam := ""

; A plain run ("open <name>") with several files: still refused, and now it
; says what to say. (No _Common.ahk here, so the phrase is the file base.)
; Singular + plural, files dropped on the shortcut (arguments -- the loop
; reads Explorer, not them), and a run with no phrase (a Studio test) keep
; the old text.
wfRunQuiet := true
wfSelection := [w "\n1.pdf", w "\n2.pdf", w "\n3.pdf"]
RunWorkflow(oneSteps)
Check("plain run, 3 files: the refusal says to use the loop",
    Rec("FilesOne", "reason") == '3 files are selected, and "open FilesOne" works on one file at a time. '
    . "To run it once for each selected file, say: open loop FilesOne", Rec("FilesOne", "reason"))
wfSelection := [w "\n1.pdf", w "\n2.pdf", w "\n3.pdf"]
RunWorkflow(bothSteps)
Check("plain run, singular + plural: the old refusal", InStr(Rec("FilesBoth", "reason"), "found 3"),
    Rec("FilesBoth", "reason"))
wfSelection := ""
A_Args.Push(w "\n1.pdf", w "\n2.pdf")
RunWorkflow(oneSteps)
A_Args.Length := 0
Check("plain run, 2 files DROPPED on the shortcut: the old 'Select exactly one' text",
    InStr(Rec("FilesOne", "reason"), "Select exactly one file in File Explorer first " dash " found 2.")
    && !InStr(Rec("FilesOne", "reason"), "open loop"), Rec("FilesOne", "reason"))
wfSelection := [w "\n1.pdf", w "\n2.pdf"]
RunWorkflowSteps(WorkflowLoad(oneSteps), V())
Check("a run with no phrase (a Studio test): the old refusal", InStr(wfRun["reason"], "found 2"), wfRun["reason"])
wfSelection := "", wfRunQuiet := true, wfRunName := "VKFilesTest", wfFileModeSeam := ""

; The real dialog (no seam): the context line above the question and the
; prefilled answer. A timer in this process (the dialog is this suite's own
; window) reads its text first, then presses OK by control handle -- the
; button's WM_COMMAND posted to the dialog -- and keeps pressing until the
; window is gone, so a press lost on a busy desktop is simply repeated.
dlgSeen := "", dlgTitle := "VoiceKit " dash " Zq Client ahk_pid " myPid
AnswerDlg() {
    global dlgSeen, dlgTitle
    if !(hw := WinExist(dlgTitle)) {
        SetTimer(AnswerDlg, -100)
        return
    }
    if (dlgSeen = "")
        try dlgSeen := WinGetText("ahk_id " hw)
    try {
        btn := ControlGetHwnd("OK", "ahk_id " hw)
        id := DllCall("GetDlgCtrlID", "ptr", btn, "int")
        PostMessage(0x0111, id, btn, , "ahk_id " hw)      ; WM_COMMAND, BN_CLICKED (0) in the high word
    }
    SetTimer(AnswerDlg, -150)
}
KillDlg() {
    global dlgTitle
    try WinClose(dlgTitle)
}
SetTimer(AnswerDlg, -200)
SetTimer(KillDlg, -5000)
ans := WfAskInputDialog("Zq Client", "Smith", "File 2 of 5: b.pdf")
SetTimer(KillDlg, 0)
SetTimer(AnswerDlg, 0)
Check("input dialog: shows the file it is for and starts with the previous answer",
    IsObject(ans) && ans.text == "Smith" && InStr(dlgSeen, "File 2 of 5: b.pdf") && InStr(dlgSeen, "Zq Client:"),
    (IsObject(ans) ? ans.text : "cancelled") " / " dlgSeen)

; ---------- 9g. review fixes (2026-11-10) ----------------------------------
; A one-pass-per-file loop cut short says how far it got: counts only.
w := NewDir("fileshowfar")
MakeFile(w "\h1.pdf"), MakeFile(w "\h3.pdf")
wfSelection := [w "\h1.pdf", w "\h2.pdf", w "\h3.pdf"]
wfFileModeSeam := NewSeam()
wfTrayLast := ""
r := RunWorkflowLoop(StepsFile("FilesFar", "renamefile|{{selected_file}}|done {{file_name}}|`n"), "files far")
failRecs .= Rec("FilesFar", "reason") " || " Rec("FilesFar", "step") "`n"
Check("file mode: a failure says which file stopped it and how many were done", r = "failed"
    && wfTrayLast == "File 2 of 3 didn't finish, so the loop stopped. 1 file was done before it; "
    . "the rest were left alone.", wfTrayLast)
w := NewDir("fileshowstop")
MakeFile(w "\t1.pdf"), MakeFile(w "\t2.pdf"), MakeFile(w "\t3.pdf")
wfSelection := [w "\t1.pdf", w "\t2.pdf", w "\t3.pdf"]
wfFileModeSeam := NewSeam(true, 2000)
wfTrayLast := ""
SetTimer(WfLoopRequestStop, -700)
r := RunWorkflowLoop(StepsFile("FilesFarStop", "renamefile|{{selected_file}}|done {{file_name}}|`n"), "files far stop")
Check("file mode: a Stop says how many were done", r = "stopped"
    && wfTrayLast == "Stopped after 1 of 3 files; the rest were left alone.", wfTrayLast)
Check("...the tray notes never name a file", !InStr(wfTrayLast, ".pdf"))

; 20 files is not "a lot"; 21 is (the question defaults to No above 20).
for n in [20, 21] {
    many := []
    loop n
        many.Push(w "\m" A_Index ".pdf")
    wfSelection := many
    wfFileModeSeam := NewSeam(false)
    RunWorkflowLoop(StepsFile("FilesEdge", "renamefile|{{selected_file}}|x|`n"), "files edge")
    Check("file mode: " n " files " (n = 20 ? "default Yes" : "default No"),
        wfFileModeSeam.defaultNo = (n > 20), wfFileModeSeam.asked)
}

; A batch over ONE selected file: each row gets its own copy of the
; selection, so row 2 never renames the file row 1 already renamed.
w := NewDir("batchsel")
MakeFile(w "\b1.pdf")
twoCsv := fx "\two-rows.csv"
try FileDelete(twoCsv)
FileAppend("Client`r`nSmith`r`nJames`r`n", twoCsv, "UTF-8")
wfSelection := [w "\b1.pdf"]
wfFileModeSeam := ""
r := RunWorkflowLoop(StepsFile("BatchSel", "renamefile|{{selected_file}}|{{Client}}|`n"), "batch sel", , twoCsv)
failRecs .= Rec("BatchSel", "reason") " || " Rec("BatchSel", "step") "`n"
Check("batch over one selected file: row 1 renames it, row 2 finds it gone and stops", r = "failed"
    && Names(w) == "Smith.pdf" && Rec("BatchSel", "reason") == "The file to rename isn't there."
    && Rec("BatchSel", "passes_done") = "1", r " " Names(w) " " Rec("BatchSel", "reason"))
wfSelection := "", wfFileModeSeam := ""

; ---------- 9h. review fixes: the file itself ------------------------------
; A source written with a trailing dot is the same file to Windows: its
; extension is kept and {{file_name}} is its real name.
w := NewDir("trailingdot")
MakeFile(w "\the.pdf")
ok := RunSteps([["renamefile", "{{F}}", "Smith", ""]], V("F", w "\the.pdf."))
Check("rename: a source written 'the.pdf.' keeps its .pdf", ok && Names(w) == "Smith.pdf", Names(w))
ok := RunSteps([["renamefile", "{{F}}", "x {{file_name}}", ""]], V("F", w "\Smith.pdf. "))
Check("rename: ...and its {{file_name}} is 'Smith'", ok && Names(w) == "x Smith.pdf", Names(w))
; A short 8.3 path: the file keeps its long name (when the volume makes
; short names at all).
w := NewDir("shortname")
longP := w "\Zebra Holdings statement.pdf"
MakeFile(longP)
n := DllCall("GetShortPathNameW", "str", longP, "ptr", 0, "uint", 0, "uint")
buf := Buffer(n * 2 + 2, 0)
DllCall("GetShortPathNameW", "str", longP, "ptr", buf, "uint", n + 1, "uint")
shortP := StrGet(buf)
if (shortP != "" && shortP != longP) {
    ok := RunSteps([["renamefile", "{{F}}", "{{file_name}} signed", ""]], V("F", shortP))
    Check("rename: a short 8.3 path still gives the LONG {{file_name}}", ok
        && Names(w) == "Zebra Holdings statement signed.pdf", Names(w))
    n := DllCall("GetShortPathNameW", "str", w "\Zebra Holdings statement signed.pdf", "ptr", 0, "uint", 0, "uint")
    buf := Buffer(n * 2 + 2, 0)
    DllCall("GetShortPathNameW", "str", w "\Zebra Holdings statement signed.pdf", "ptr", buf, "uint", n + 1, "uint")
    d5 := NewDir("shortname-dest")
    ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", StrGet(buf), "T", d5))
    Check("move: a short 8.3 path arrives under its long name", ok
        && Names(d5) == "Zebra Holdings statement signed.pdf", Names(d5))
} else
    Check("rename: short names are off on this volume (nothing to check)", true)

; A hidden or system file in the watched folder is never the new file.
w := NewDir("hidden")
stage := NewDir("hidden-stage")
MakeFile(stage "\desktop-thing.pdf"), MakeFile(stage "\sys-thing.pdf")
FileSetAttrib("+H", stage "\desktop-thing.pdf"), FileSetAttrib("+S", stage "\sys-thing.pdf")
SetTimer(MoveLater.Bind(stage "\desktop-thing.pdf", w "\desktop-thing.pdf"), -100)
SetTimer(MoveLater.Bind(stage "\sys-thing.pdf", w "\sys-thing.pdf"), -150)
SetTimer(MakeFile.Bind(w "\real.pdf"), -900)
ok := RunSteps([["waitfile", "D", "{{W}}", "5"]], V("W", w))
Check("waitfile: hidden and system files are passed over, the real file returned", ok
    && lastVars["D"] == w "\real.pdf", lastVars.Has("D") ? lastVars["D"] : WfRunOutcome())

; A move to another drive (forced) with a FOLDER of the file's name in the
; way: numbered, as on one drive -- not "Windows didn't allow".
w := NewDir("copyclash")
d6 := NewDir("copyclash-dest")
DirCreate(d6 "\the.pdf")
MakeFile(w "\the.pdf", "payload")
wfFileForceCopy := true
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\the.pdf", "T", d6))
wfFileForceCopy := false
Check("move (copy path): a folder of the same name is a clash, numbered", ok
    && Names(d6) == "the (2).pdf" && Names(w) == "", Names(d6) " / " Names(w))

; The fault seam (wfFileFault) stands in for answers Windows gives only
; under load. Error 5 ("access denied", what an antivirus scan gives for a
; moment) is retried within the lock wait.
w := NewDir("fault5")
d7 := NewDir("fault5-dest")
MakeFile(w "\the.pdf")
faultN := 0
Fault5(stage, src, dst) {
    global faultN
    if (stage = "move" && faultN < 1) {
        faultN += 1
        return 5
    }
    return 0
}
wfFileFault := Fault5
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\the.pdf", "T", d7))
wfFileFault := ""
Check("move: a passing 'access denied' is retried, then the move succeeds", ok && faultN = 1
    && Names(d7) == "the.pdf", Names(d7))
FaultAlways5(stage, src, dst) => (stage = "move") ? 5 : 0
MakeFile(w "\stuck.pdf")
wfFileFault := FaultAlways5
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\stuck.pdf", "T", d7))
wfFileFault := ""
MustFail("move: an 'access denied' that lasts fails with its fixed reason", ok,
    "Windows didn't allow changing that file or folder.")
; The source vanishes after the copy (another program took it): the copy IS
; the file now -- success, one copy.
w := NewDir("faultgone")
d8 := NewDir("faultgone-dest")
MakeFile(w "\the.pdf", "payload")
FaultGone(stage, src, dst) {
    if (stage = "copied")
        try FileDelete(src)
    return 0
}
wfFileFault := FaultGone
wfFileForceCopy := true
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\the.pdf", "T", d8))
wfFileForceCopy := false, wfFileFault := ""
Check("move (copy path): a source gone after the copy is success", ok && Names(d8) == "the.pdf"
    && Names(w) == "" && FileRead(d8 "\the.pdf") = "payload", Names(w) " -> " Names(d8))
; A read-only source that can't be deleted: the copy goes and the source
; gets its read-only attribute back.
w := NewDir("rohold")
d9 := NewDir("rohold-dest")
MakeFile(w "\ro.pdf", "payload")
FileSetAttrib("+R", w "\ro.pdf")
HoldNoDelete(w "\ro.pdf")
wfFileForceCopy := true
ok := RunSteps([["movefile", "{{F}}", "{{T}}", ""]], V("F", w "\ro.pdf", "T", d9))
wfFileForceCopy := false
Release()
MustFail("move (copy path): a held read-only source fails", ok,
    "The file is open in another program, so it couldn't be moved.")
Check("...the copy is gone and the source is read-only again", Names(d9) == "" && Names(w) == "ro.pdf"
    && InStr(FileGetAttrib(w "\ro.pdf"), "R"), Names(d9) " / " FileGetAttrib(w "\ro.pdf"))
try FileSetAttrib("-R", w "\ro.pdf")
; create with a FILE where the folder should be: refused, nothing made.
w := NewDir("filefolder")
MakeFile(w "\a.pdf"), MakeFile(w "\Smith")
ok := RunSteps([["movefile", "{{F}}", "{{T}}", "create"]], V("F", w "\a.pdf", "T", w "\Smith"))
MustFail("move: create with a FILE at the folder's path is refused", ok, "The folder to move it to doesn't exist.")
Check("...nothing made, nothing moved", Names(w) == "a.pdf|Smith" && Dirs(w) == "", Names(w) " / " Dirs(w))
; Claims: a renamed or moved file's old path is free again.
WfFileRunBegin([], V())
WfFileClaim(w "\a.pdf")
WfFileClaim(w "\b.pdf", w "\a.pdf")
Check("claims: the new path is claimed, the old one free again",
    WfFileClaimed(w "\b.pdf", "") && !WfFileClaimed(w "\a.pdf", ""))

; "{{ }}" names nothing: no input, no warning.
Check("inputs: '{{ }}' is not an input", WfAskLabels([["text", "a {{ }} b {{`t}}", "", ""]]).Length = 0)
Check("...nor a value used but never set", WfUndefinedVars([["text", "a {{ }} b", "", ""]]).Length = 0)

; ---------- 10. privacy: no record or log line holds a resolved path ----------
; The WHOLE run log (never deleted mid-suite) and the WHOLE run record, for
; every fixture marker: the root's "Zorbel", the temp folder, the
; client-like folder and file names -- all of which reached steps only as
; values.
logTxt := LogAll()
recTxt := ""
try recTxt := FileRead(WfRecordFile())
Check("privacy: failure records were collected", StrLen(failRecs) > 200, StrLen(failRecs))
privOk := !InStr(failRecs, "Zorbel") && !InStr(failRecs, A_Temp)
Check("privacy: no failure reason or step names the fixture folder", privOk, privOk ? "" : failRecs)
for marker in ["Zorbel", A_Temp, "Zebra", "Quokka", "Holdings"] {
    Check("privacy: the whole run log never holds '" (marker = A_Temp ? "%TEMP%" : marker) "'",
        StrLen(logTxt) > 1000 && !InStr(logTxt, marker))
    Check("privacy: the whole run record never holds '" (marker = A_Temp ? "%TEMP%" : marker) "'",
        StrLen(recTxt) > 500 && !InStr(recTxt, marker))
}

try DirDelete(root, true)
try DirDelete(wfLogFolder, true)
TestEnd()
