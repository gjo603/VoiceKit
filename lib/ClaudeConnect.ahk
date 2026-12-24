#Requires AutoHotkey v2.0
; ============================================================
;  ClaudeConnect.ahk — the "Connect Claude" dialog.
;
;  Connects VoiceKit's MCP server to Claude Desktop and Claude Code,
;  tests the connection, and edits the server's settings — all
;  without opening a config file. The work is done by
;  mcp\connect_claude.py (--status / --connect / --remove / --check,
;  each with --json: one JSON line on stdout) and, when the server
;  isn't set up yet, by mcp\Setup-MCP.bat quiet (its exit code says
;  what happened; its details go to logs\mcp-setup.log).
;
;  Every program runs hidden, in the background: the dialog starts it
;  and polls it from a timer, so the window keeps answering clicks
;  and voice for the minute or two a setup can take. One action runs
;  at a time; a click on another one while it runs is remembered (the
;  latest wins) and runs as soon as the first one has finished.
;
;  Settings it writes (logs\settings.ini, IniWrite, only the keys the
;  user changed): [Privacy] Mode = paths | strict | off,
;  [Privacy] MaskRoots = folders separated by ";",
;  [MCP] MaxWaitSeconds = 5..230. The server reads them on its next
;  request. No MCP tool can change them. IniRead / IniWrite can't read
;  or update a UTF-8 file in place (a second section gets appended), so
;  a UTF-8 settings.ini is first rewritten as UTF-16 (what IniWrite
;  makes), crash-safely and with its text unchanged. They also see only
;  the first of a section or key written twice, while the server reads
;  the strictest, so a [Privacy] or [MCP] setting written twice is first
;  folded into one, keeping the value the server uses.
;
;  Test seams, read each time they are used (so a test never touches
;  the real install or the user's Claude configs):
;    VOICEKIT_CONNECT_PY      the Python to run connect_claude.py with
;    VOICEKIT_CONNECT_SCRIPT  a script run in place of connect_claude.py
;    VOICEKIT_CONNECT_SETUP   a command line run in place of
;                             "Setup-MCP.bat quiet" (and of the visible
;                             Setup-MCP.bat that Install Python opens)
;    VOICEKIT_CONNECT_INI     the settings file
;    VOICEKIT_CONNECT_LOG     the setup log (logs\mcp-setup.log): read
;                             for exit 12's "Likely cause" line and
;                             opened by Open Log
;    VOICEKIT_CONNECT_DONE    a file that gets one line each time an
;                             action finishes ("status", "connect",
;                             "setup <code>", "remove", "check", "save",
;                             "queued <action>", ...): fixed words only,
;                             never a path
;
;  Include requirements for hosts:
;    #Include _Common.ahk + Theme.ahk BEFORE this file (it uses
;    EnsureDir, ComSpecPath, ThemeShowModal). Json.ahk is pulled in here.
; ============================================================
#Include "%A_LineFile%\..\Json.ahk"

; ---- where things are ---------------------------------------

ClaudeConnectRoot() {
    return RegExReplace(A_LineFile, "\\lib\\[^\\]+$")
}

ClaudeConnectPython() {
    p := EnvGet("VOICEKIT_CONNECT_PY")
    return (p != "") ? p : ClaudeConnectRoot() "\mcp\.venv\Scripts\python.exe"
}

ClaudeConnectScript() {
    p := EnvGet("VOICEKIT_CONNECT_SCRIPT")
    return (p != "") ? p : ClaudeConnectRoot() "\mcp\connect_claude.py"
}

; The command line that sets the server up without a window or a prompt.
ClaudeConnectSetupCmd() {
    c := EnvGet("VOICEKIT_CONNECT_SETUP")
    if (c != "")
        return c
    return '"' ComSpecPath() '" /d /c ""' ClaudeConnectRoot() '\mcp\Setup-MCP.bat" quiet"'
}

; The command line of the visible setup (Install Python): it offers to
; install Python through winget and asks first.
ClaudeConnectVisibleSetupCmd() {
    c := EnvGet("VOICEKIT_CONNECT_SETUP")
    if (c != "")
        return c
    return '"' ComSpecPath() '" /c ""' ClaudeConnectRoot() '\mcp\Setup-MCP.bat""'
}

ClaudeConnectIni() {
    p := EnvGet("VOICEKIT_CONNECT_INI")
    return (p != "") ? p : ClaudeConnectRoot() "\logs\settings.ini"
}

ClaudeConnectSetupLog() {
    p := EnvGet("VOICEKIT_CONNECT_LOG")
    return (p != "") ? p : ClaudeConnectRoot() "\logs\mcp-setup.log"
}

; Setup-MCP.bat's "Likely cause: <kind> - <sentence>" line (a failed
; package install, exit 12) -> {kind, why}: locked, network, python or
; other, and its sentence with "try again" said in the dialog's words.
; Both are "" when the log has no such line.
ClaudeConnectLogCause(logText) {
    kind := "", why := ""
    for ln in StrSplit(StrReplace(logText, "`r"), "`n")
        if RegExMatch(ln, "^Likely cause: (\w+) - (.+)$", &m)
            kind := m[1], why := Trim(m[2])
    if (kind = "other")
        why := ""
    why := RegExReplace(why, "i),? then try again\.$", ", then click Connect again.")
    return {kind: kind, why: why}
}

; True once the server's Python environment exists (the venv's python.exe
; is a file). Nothing is run to find out.
ClaudeConnectSetUp() {
    a := FileExist(ClaudeConnectPython())
    return (a != "" && !InStr(a, "D"))
}

; One line to the test seam's "done" file (nothing without the seam).
ClaudeConnectDone(word) {
    f := EnvGet("VOICEKIT_CONNECT_DONE")
    if (f = "")
        return
    loop 20 {
        try {
            FileAppend(word "`n", f, "UTF-8-RAW")
            return
        }
        Sleep(50)
    }
}

; ---- the PATH a program is started with --------------------------

; machine;user;current PATH entries, in that order (the order Windows
; builds a new sign-in's PATH), each folder once (case and a trailing
; backslash ignored), empty entries dropped.
ClaudeConnectMergePath(machine, user, current) {
    seen := Map()
    seen.CaseSense := false
    s := ""
    for p in StrSplit(machine ";" user ";" current, ";") {
        p := Trim(p)
        k := RTrim(p, "\")
        if (p = "" || seen.Has(k))
            continue
        seen[k] := true
        s .= (s = "" ? "" : ";") p
    }
    return s
}

ClaudeConnectExpand(s) {
    if !InStr(s, "%")
        return s
    n := DllCall("ExpandEnvironmentStringsW", "str", s, "ptr", 0, "uint", 0, "uint")
    if !n
        return s
    buf := Buffer(n * 2 + 2, 0)
    DllCall("ExpandEnvironmentStringsW", "str", s, "ptr", buf, "uint", n + 1, "uint")
    return StrGet(buf, "UTF-16")
}

; The PATH for a program the dialog starts: the PATH Windows has NOW
; (registry), ahead of the one this process inherited. A Python or
; Claude Code installed after VoiceKit started is then found, which the
; inherited PATH (fixed when VoiceKit started) can't do.
ClaudeConnectChildPath() {
    m := "", u := ""
    try m := RegRead("HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment", "Path")
    try u := RegRead("HKCU\Environment", "Path")
    return ClaudeConnectMergePath(ClaudeConnectExpand(m), ClaudeConnectExpand(u), EnvGet("PATH"))
}

; ---- pure pieces (a test calls these directly) ----------------

; connect_claude.py's state word -> the words the dialog shows.
ClaudeConnectStateText(state) {
    switch StrLower(Trim(state)) {
        case "connected":     return "Connected"
        case "other_copy":    return "Connected to another copy of VoiceKit"
        case "not_installed": return "Not installed"
        default:              return "Not connected"
    }
}

; m[key] when m is a Map holding key, else def.
ClaudeConnectGet(m, key, def := "") {
    return (m is Map && m.Has(key)) ? m[key] : def
}

; A JSON value as text: a string or number as it is, anything else "".
ClaudeConnectStr(v) {
    return (v is String || v is Number) ? v "" : ""
}

; text with a full stop at its end (unless it already ends a sentence).
ClaudeConnectSentence(text) {
    t := Trim(text)
    return (t = "" || t ~= "[.!?…]$") ? t : t "."
}

; An app's entry in --status: an object with "state" (or, tolerated, the
; bare state word).
ClaudeConnectAppState(status, app) {
    v := ClaudeConnectGet(status, app, "")
    if (v is Map)
        return ClaudeConnectGet(v, "state", "")
    return ClaudeConnectStr(v)
}

; connect_claude.py's problem text, without its "run mcp\Setup-MCP.bat"
; advice: in the dialog, the next step is a button (Connect).
ClaudeConnectProblemText(problem) {
    p := Trim(problem)
    p := RegExReplace(p, "i)\s*Run mcp\\Setup-MCP\.bat first\.?", "")
    p := RegExReplace(p, "i)\s+-\s+run mcp\\Setup-MCP\.bat( to rebuild it)?\.?$", ".")
    return ClaudeConnectSentence(p)
}

; The --status JSON (a Map), or "" when the server isn't set up (nothing
; was run) -> {server, desktop, code, note, next, ready, desktopRunning}:
; the three status lines, the note under them (what is wrong, then what
; to do, in the buttons' words), the next step alone, and whether Connect
; can connect straight away. failed: why the status couldn't be checked
; (then nothing is known).
ClaudeConnectStatusLines(status, failed := "") {
    if (failed != "") {
        nx := "Click Test Connection to try the server, or click Connect to repair it."
        return {server: "VoiceKit server: Couldn't be checked", desktop: "Claude Desktop: Couldn't be checked"
            , code: "Claude Code: Couldn't be checked", note: ClaudeConnectSentence(failed) "  " nx, next: nx
            , ready: false, desktopRunning: false}
    }
    if !(status is Map) {
        nx := "Click Connect to set it up — it takes a minute or two."
        return {server: "VoiceKit server: Not set up yet", desktop: "Claude Desktop: Not connected"
            , code: "Claude Code: Not connected", note: nx, next: nx, ready: false, desktopRunning: false}
    }
    ready := !!ClaudeConnectGet(status, "server_ready", false)
    ds := StrLower(Trim(ClaudeConnectAppState(status, "desktop")))
    cs := StrLower(Trim(ClaudeConnectAppState(status, "code")))
    parts := []
    problem := Trim(ClaudeConnectStr(ClaudeConnectGet(status, "problem", "")))
    if (!ready && problem != "")
        parts.Push(ClaudeConnectProblemText(problem))
    if (ClaudeConnectGet(status, "ahk_found", true) = false)
        parts.Push("AutoHotkey v2 wasn't found, so Claude can't check or run automations yet — install it from autohotkey.com.")
    if !ready {
        nx := "Click Connect to repair it — it takes a minute or two."
    } else if (ds = "not_installed" && cs = "not_installed") {
        nx := "Install Claude Desktop from claude.ai/download, open it once, then click Connect."
    } else {
        todo := []
        for app, st in Map("Claude Desktop", ds, "Claude Code", cs)
            if (st != "connected" && st != "not_installed")
                todo.Push(app)
        if todo.Length
            nx := "Click Connect to connect " (todo.Length = 2 ? "both" : todo[1])
                . ((ds = "other_copy" || cs = "other_copy") ? " to this copy of VoiceKit." : ".")
        else
            nx := "All set — ask Claude to make a VoiceKit automation. Click Test Connection to check it."
    }
    parts.Push(nx)
    note := ""
    for p in parts
        note .= (note = "" ? "" : "  ") p
    desk := ClaudeConnectGet(status, "desktop", "")
    return {server: ready ? "VoiceKit server: Ready" : "VoiceKit server: Not ready"
        , desktop: "Claude Desktop: " ClaudeConnectStateText(ds)
        , code: "Claude Code: " ClaudeConnectStateText(cs)
        , note: note, next: nx, ready: ready
        , desktopRunning: !!ClaudeConnectGet(desk, "running", false)}
}

; What the visible setup changed: the status lines before and after it
; ran (StatusLines objects; before may be "") -> one sentence ending with
; the next step.
ClaudeConnectChangeSentence(before, after) {
    changed := ""
    for k in ["server", "desktop", "code"] {
        b := IsObject(before) ? before.%k% : ""
        if (b !== after.%k%)
            changed .= (changed = "" ? "" : "; ") after.%k%
    }
    if (changed = "")
        return "The setup window closed, and nothing changed.  " after.next
    return "The setup window closed. Now " changed ".  " after.next
}

; Setup-MCP.bat quiet's exit code -> {text, button}: one plain sentence
; that ends with what to do, and which extra button to show ("python",
; "log" or ""). desktopRunning: Claude Desktop is open (it holds the
; server's files while it runs, which stops a package update).
ClaudeConnectSetupSentence(code, desktopRunning := false, cause := "") {
    logLine := "The details are in logs\mcp-setup.log — click Open Log to read them, then click Connect to try again."
    ; Exit 12 with the cause the setup found (ClaudeConnectLogCause): that
    ; cause, not a guess.
    if (code = 12 && IsObject(cause) && cause.why != "")
        return {text: "The packages the server needs couldn't be installed. " cause.why
            . " The details are in logs\mcp-setup.log (click Open Log).", button: "log"}
    switch code {
        case 0:
            return {text: "VoiceKit is set up and connected to Claude.", button: ""}
        case 10:
            return {text: "Python 3.10 or newer isn't installed, and the connection needs it. "
                . "Click Install Python, then click Connect again.", button: "python"}
        case 11:
            return {text: "VoiceKit's Python environment couldn't be created. " logLine, button: "log"}
        case 12:
            return {text: "The packages the server needs couldn't be installed — the internet connection may be down, "
                . "or Claude Desktop may be holding the server's files. "
                . (desktopRunning ? "Claude Desktop is open: quit it from its tray icon (right-click it, then Quit) first. " : "")
                . logLine, button: "log"}
        case 13:
            return {text: "The server was set up but didn't pass its self-check. " logLine, button: "log"}
        case 14:
            return {text: "VoiceKit is set up, but neither Claude Desktop nor Claude Code was found on this PC. "
                . "Install Claude Desktop from claude.ai/download, open it once, then click Connect again.", button: ""}
        case 15:
            return {text: "VoiceKit is set up, but connecting to Claude didn't work.", button: "log"}
        case 16:
            return {text: "Setup is already running — give it a minute, then click Connect again.", button: ""}
        case "timeout":
            return {text: "Setting up took longer than 20 minutes and was stopped. " logLine, button: "log"}
    }
    return {text: "Setting up stopped with an unexpected error (code " code "). " logLine, button: "log"}
}

ClaudeConnectRestartSentence() {
    return "Quit Claude Desktop from its tray icon (right-click it, then Quit) and open it again — closing the window is not enough."
}

; What the dialog says when a click arrives while another step runs:
; the click is kept and runs next.
ClaudeConnectQueuedSentence(kind) {
    switch kind {
        case "connect": nx := "Connecting next…"
        case "remove":  nx := "Disconnecting next…"
        case "check":   nx := "Testing next…"
        case "python":  nx := "Opening the setup window next…"
        default:        nx := "Doing that next…"
    }
    return "One moment — the last step is still running. " nx
}

; One app's result word from --connect / --remove, in plain words.
ClaudeConnectResultText(word) {
    word := ClaudeConnectStr(word)
    switch StrLower(Trim(word)) {
        case "connected":  return "connected"
        case "already":    return "was already connected"
        case "replaced":   return "connected (it used another copy of VoiceKit before)"
        case "absent":     return "not installed, skipped"
        case "failed":     return "couldn't be changed"
        case "removed":    return "disconnected"
        case "other_copy": return "left alone — it uses another copy of VoiceKit"
    }
    return (word = "") ? "no answer" : word
}

; The messages connect_claude.py gave, joined, for a failure's detail.
ClaudeConnectMessages(m) {
    msgs := ClaudeConnectGet(m, "messages", [])
    s := ""
    if (msgs is Array)
        for t in msgs
            if ((t := Trim(ClaudeConnectStr(t))) != "")
                s .= (s = "" ? "" : " ") ClaudeConnectSentence(t)
    return s
}

; The --connect JSON -> the sentence for the result area, ending with
; what to do.
ClaudeConnectConnectReport(m) {
    if !(m is Map)
        return "Connecting didn't work — connect_claude.py gave no answer. Click Connect to try again."
    if ((e := Trim(ClaudeConnectStr(ClaudeConnectGet(m, "error", "")))) != "")
        return "Connecting didn't work: " ClaudeConnectSentence(e) "  Click Connect to try again."
    d := StrLower(ClaudeConnectStr(ClaudeConnectGet(m, "desktop", "")))
    c := StrLower(ClaudeConnectStr(ClaudeConnectGet(m, "code", "")))
    if (d = "absent" && c = "absent")
        return "No Claude app was found. Install Claude Desktop from claude.ai/download, open it once, then click Connect again."
    s := "Claude Desktop: " ClaudeConnectResultText(d) ".  Claude Code: " ClaudeConnectResultText(c) "."
    failed := (d = "failed" || c = "failed")
    restart := ClaudeConnectGet(m, "restart_desktop", false)
    if restart
        s .= "  " ClaudeConnectRestartSentence()
    if failed {
        if ((more := ClaudeConnectMessages(m)) != "")
            s .= "  " more
        s .= "  Fix that, then click Connect again."
    } else if !restart {
        s .= "  Click Test Connection to check it."
    }
    return s
}

; The --remove JSON -> the sentence for the result area.
ClaudeConnectRemoveReport(m) {
    if !(m is Map)
        return "Disconnecting didn't work — connect_claude.py gave no answer. Click Disconnect to try again."
    if ((e := Trim(ClaudeConnectStr(ClaudeConnectGet(m, "error", "")))) != "")
        return "Disconnecting didn't work: " ClaudeConnectSentence(e) "  Click Disconnect to try again."
    d := StrLower(ClaudeConnectStr(ClaudeConnectGet(m, "desktop", "")))
    c := StrLower(ClaudeConnectStr(ClaudeConnectGet(m, "code", "")))
    s := "Claude Desktop: " ClaudeConnectResultText(d) ".  Claude Code: " ClaudeConnectResultText(c) "."
    if (d = "removed")
        s .= "  If Claude Desktop is open, quit it from its tray icon and open it again."
    if (d = "failed" || c = "failed") {
        if ((more := ClaudeConnectMessages(m)) != "")
            s .= "  " more
        s .= "  Fix that, then click Disconnect again."
    } else {
        s .= "  Click Connect to connect again."
    }
    return s
}

; The --check JSON -> "Working — N tools ready. ..." or why not.
ClaudeConnectCheckReport(m) {
    if !(m is Map)
        return "The test didn't pass — connect_claude.py gave no answer. Click Connect to repair the server, then click Test Connection again."
    if ClaudeConnectGet(m, "ok", false) {
        n := ClaudeConnectGet(m, "tools", 0)
        return "Working — " (IsNumber(n) ? Round(n) : 0) " tools ready. Ask Claude to make a VoiceKit automation."
    }
    why := Trim(ClaudeConnectStr(ClaudeConnectGet(m, "error", "")))
    return "The test didn't pass: " (why != "" ? ClaudeConnectSentence(why) : "no reason was given.")
        . "  Click Connect to repair the server, then click Test Connection again."
}

; The privacy drop-down: its captions, in order, and the Mode each means.
ClaudeConnectModeCaptions() {
    return ["Yes (recommended)", "Yes, and ID numbers too", "No"]
}

; [Privacy] Mode -> its caption. An unknown or missing mode reads as
; paths, the default the server falls back to.
ClaudeConnectModeCaption(mode) {
    switch StrLower(Trim(Trim(mode), '"')) {
        case "strict": return "Yes, and ID numbers too"
        case "off":    return "No"
    }
    return "Yes (recommended)"
}

ClaudeConnectCaptionMode(caption) {
    switch caption {
        case "Yes, and ID numbers too": return "strict"
        case "No":                      return "off"
    }
    return "paths"
}

; The longest-wait box's text -> "" when it is fine, else the sentence
; that says why not.
ClaudeConnectWaitProblem(text) {
    t := Trim(text)
    if !(t ~= "^\d{1,6}$")
        return "The longest wait must be a whole number of seconds, from 5 to 230."
    n := Integer(t)
    if (n < 5 || n > 230)
        return "The longest wait must be from 5 to 230 seconds — " n " is outside that."
    return ""
}

; [MCP] MaxWaitSeconds as read -> the number the box shows: the server's
; own reading (quotes stripped; a positive number clamped to 5..230;
; 0 or anything else is the default 50).
ClaudeConnectWaitShown(raw) {
    t := Trim(Trim(Trim(raw), '"'))
    if !(t ~= "^\d{1,9}$") || Integer(t) = 0
        return 50
    return Min(230, Max(5, Integer(t)))
}

; A folder list -> its entries, trimmed and without surrounding quotes
; (the server strips them too; IniRead would strip a pair around the
; whole value), empties dropped.
ClaudeConnectRootsParts(list) {
    out := []
    for p in StrSplit(list, ";")
        if ((p := Trim(Trim(Trim(p), '"'))) != "")
            out.Push(p)
    return out
}

; A folder list, tidied: entries trimmed and joined with ";".
ClaudeConnectRootsNormal(list) {
    s := ""
    for p in ClaudeConnectRootsParts(list)
        s .= (s = "" ? "" : ";") p
    return s
}

; Add one folder to the list (the Add Folder button). A folder already in
; it (case and a trailing backslash ignored) is not added twice.
ClaudeConnectRootsAppend(list, folder) {
    f := Trim(folder)
    if (StrLen(f) > 3)
        f := RTrim(f, "\")
    if (f = "")
        return ClaudeConnectRootsNormal(list)
    for p in ClaudeConnectRootsParts(list)
        if (StrLower(RTrim(p, "\")) = StrLower(RTrim(f, "\")))
            return ClaudeConnectRootsNormal(list)
    n := ClaudeConnectRootsNormal(list)
    return n (n = "" ? "" : ";") f
}

; "" when a folder picked with Add Folder can go in the list, else why not:
; the list separates folders with ";", so a name holding one can't.
ClaudeConnectPickProblem(folder) {
    if InStr(folder, ";")
        return "'" folder "' has a semicolon (;) in its name, and the folder list uses semicolons to separate folders. "
            . "Rename that folder, or pick another one with Add Folder."
    return ""
}

; "" when every entry is a folder the server accepts, else the sentence
; naming the first one it would ignore. The server's rule: quotes
; stripped, %VARIABLES% expanded, then a drive (D:\Clients, D:/Clients,
; D:) or a network share (\\server\share).
ClaudeConnectRootsProblem(list) {
    for p in ClaudeConnectRootsParts(list) {
        q := ClaudeConnectExpandVars(p)
        if !(q ~= "^[A-Za-z]:" || SubStr(q, 1, 2) = "\\")
            return "'" p "' isn't a full folder path (like D:\Clients) — fix it or take it out of the list, then click Save Settings."
    }
    return ""
}

; %NAME% -> that environment variable's value, as the server expands it
; (an unknown name stays as it is).
ClaudeConnectExpandVars(s) {
    out := "", pos := 1
    while RegExMatch(s, "%([A-Za-z_][A-Za-z0-9_]*)%", &m, pos) {
        v := EnvGet(m[1])
        out .= SubStr(s, pos, m.Pos - pos) (v != "" ? v : m[0])
        pos := m.Pos + m.Len
    }
    return out SubStr(s, pos)
}

; The last line of a program's output that parses as a JSON object, as a
; Map; "" when there is none.
ClaudeConnectParseJson(text) {
    lines := StrSplit(StrReplace(text, "`r"), "`n")
    i := lines.Length
    while (i >= 1) {
        ln := Trim(lines[i], " `t" Chr(0xFEFF))
        i -= 1
        if (SubStr(ln, 1, 1) != "{")
            continue
        try {
            v := JsonParse(ln)
            if (v is Map)
                return v
        }
    }
    return ""
}

; The first line of a program's error output that says something, cut
; to a readable length ("" when there is none).
ClaudeConnectFirstLine(text) {
    for ln in StrSplit(StrReplace(text, "`r"), "`n")
        if ((ln := Trim(ln)) != "")
            return (StrLen(ln) > 200) ? SubStr(ln, 1, 200) "…" : ln
    return ""
}

; ---- settings.ini's encoding ------------------------------------

; How settings.ini is stored: "utf16" (what IniWrite makes), "utf8bom",
; "utf8" (no BOM, with non-ASCII text that is valid UTF-8), "ascii"
; (nothing outside ASCII: every reader agrees), "ansi" (anything else),
; or "" when there is no file.
ClaudeConnectIniKind(path) {
    if !FileExist(path)
        return ""
    buf := FileRead(path, "RAW")
    n := buf.Size
    if (n >= 2 && ((NumGet(buf, 0, "uchar") = 0xFF && NumGet(buf, 1, "uchar") = 0xFE)
            || (NumGet(buf, 0, "uchar") = 0xFE && NumGet(buf, 1, "uchar") = 0xFF)))
        return "utf16"
    if (n >= 3 && NumGet(buf, 0, "uchar") = 0xEF && NumGet(buf, 1, "uchar") = 0xBB && NumGet(buf, 2, "uchar") = 0xBF)
        return "utf8bom"
    loop n
        if (NumGet(buf, A_Index - 1, "uchar") >= 0x80) {
            ; MB_ERR_INVALID_CHARS: 0 when the bytes aren't valid UTF-8.
            ok := DllCall("MultiByteToWideChar", "uint", 65001, "uint", 8, "ptr", buf, "int", n
                , "ptr", 0, "int", 0, "int")
            return ok ? "utf8" : "ansi"
        }
    return "ascii"
}

; A [Privacy] value as the server reads it: one pair of matching quotes
; around it removed, then trimmed.
ClaudeConnectUnquote(v) {
    v := Trim(v)
    if (StrLen(v) >= 2 && SubStr(v, 1, 1) == SubStr(v, -1) && InStr("`"'", SubStr(v, 1, 1)))
        v := SubStr(v, 2, -1)
    return Trim(v)
}

; settings.ini text with [Privacy] and [MCP] each written once and each of
; their keys once (a hand edit, or a save made before VoiceKit converted a
; UTF-8 file, can leave a section or a key twice). IniRead and IniWrite see
; only the first of each, while the server reads the strictest (mcp\
; privacy.py _privacy_from), so the dialog could show one setting while
; another is in force. Each key keeps the value the server uses: Mode the
; strictest of every value (unknown words read strict, an empty one and a
; missing first-section Mode read paths), MaskRoots every folder of every
; value, AllowBlanketUnmask allowed only when the first section has it and
; every value allows it (else 0), any other key - MaxWaitSeconds too - its
; first value in the first section (a key only in a later section isn't
; read by anyone and is dropped). Comments of a later section move up into
; the first one. Every other line, every other section (the [AI] key) and
; every line end stay exactly as they were. folded: something changed.
ClaudeConnectIniFold(text, &folded := false) {
    folded := false
    lines := []
    pos := 1, n := StrLen(text)
    while (pos <= n) {
        nl := InStr(text, "`n", true, pos)
        if !nl {
            lines.Push({body: SubStr(text, pos), eol: ""})
            break
        }
        piece := SubStr(text, pos, nl - pos)
        if (SubStr(piece, -1) = "`r")
            lines.Push({body: SubStr(piece, 1, -1), eol: "`r`n"})
        else
            lines.Push({body: piece, eol: "`n"})
        pos := nl + 1
    }
    eolOf := "`r`n"
    for ln in lines
        if (ln.eol != "") {
            eolOf := ln.eol
            break
        }
    ; The Win32 profile reader's rules (mcp\privacy.py parse_ini).
    occ := 0, cur := ""
    for ln in lines {
        s := LTrim(Trim(ln.body), Chr(0xFEFF))
        ln.kind := "other", ln.sect := cur, ln.occ := occ, ln.blank := (s = "")
        if (s = "" || InStr(";#", SubStr(s, 1, 1)))
            continue
        if (SubStr(s, 1, 1) = "[") {
            e := InStr(s, "]")
            cur := StrLower(Trim(e ? SubStr(s, 2, e - 2) : SubStr(s, 2)))
            occ += 1
            ln.kind := "header", ln.sect := cur, ln.occ := occ
            continue
        }
        eq := InStr(s, "=")
        k := eq ? Trim(SubStr(s, 1, eq - 1)) : ""
        if (k = "" || occ = 0)
            continue
        ln.kind := "key", ln.keyText := k, ln.key := StrLower(k), ln.val := Trim(SubStr(s, eq + 1))
    }
    drop := Map(), repl := Map(), ins := Map()
    rank := Map("off", 0, "paths", 1, "strict", 2)
    for name in ["privacy", "mcp"] {
        occs := []
        for ln in lines
            if (ln.kind = "header" && ln.sect == name)
                occs.Push(ln.occ)
        if !occs.Length
            continue
        first := occs[1]
        vals := Map(), firstAt := Map(), order := []
        dup := occs.Length > 1
        for i, ln in lines {
            if (ln.kind != "key" || ln.sect !== name)
                continue
            if !vals.Has(ln.key) {
                vals[ln.key] := [], order.Push(ln.key)
            } else
                dup := true
            vals[ln.key].Push(ln.val)
            if (ln.occ = first && !firstAt.Has(ln.key))
                firstAt[ln.key] := i
        }
        if !dup
            continue
        folded := true
        ; Each key's line: "" = leave the first line as it is, false = no line.
        lineFor := Map()
        for k in order {
            v := vals[k], inFirst := firstAt.Has(k)
            keyText := inFirst ? lines[firstAt[k]].keyText : ""
            if (name = "privacy" && k = "mode") {
                best := inFirst ? "" : "paths"
                for x in v {
                    m := StrLower(ClaudeConnectUnquote(x))
                    m := (m = "") ? "paths" : rank.Has(m) ? m : "strict"
                    if (best = "" || rank[m] > rank[best])
                        best := m
                }
                own := inFirst ? StrLower(ClaudeConnectUnquote(lines[firstAt[k]].val)) : ""
                lineFor[k] := (inFirst && own == best) ? "" : (inFirst ? keyText : "Mode") "=" best
            } else if (name = "privacy" && k = "maskroots") {
                all := ""
                for x in v
                    all .= ";" ClaudeConnectUnquote(x)
                union := ""
                for p in ClaudeConnectRootsParts(all)
                    if !InStr(";" StrLower(union) ";", ";" StrLower(p) ";")
                        union .= (union = "" ? "" : ";") p
                lineFor[k] := (inFirst && v.Length = 1) ? "" : (inFirst ? keyText : "MaskRoots") "=" union
            } else if (name = "privacy" && k = "allowblanketunmask") {
                yes := inFirst
                for x in v
                    if !(StrLower(ClaudeConnectUnquote(x)) ~= "^(1|true|yes|on)$")
                        yes := false
                lineFor[k] := !inFirst ? false : yes ? "" : keyText "=0"
            } else
                lineFor[k] := inFirst ? "" : false
        }
        ; The first section's lines, then what moves into it.
        lastFirst := 0, moved := [], seenK := Map()
        for i, ln in lines {
            if (ln.sect !== name)
                continue
            if (ln.occ = first) {
                if !ln.blank
                    lastFirst := i
                if (ln.kind = "key") {
                    if seenK.Has(ln.key)
                        drop[i] := true
                    else {
                        seenK[ln.key] := true
                        if (lineFor[ln.key] != "")
                            repl[i] := lineFor[ln.key]
                    }
                }
                continue
            }
            ; A later section of the same name: folded into the first.
            if (ln.kind = "other" && !ln.blank)
                moved.Push(ln.body)
            drop[i] := true
        }
        add := []
        for k in order
            if (!firstAt.Has(k) && lineFor[k] !== false)
                add.Push(lineFor[k])
        for b in moved
            add.Push(b)
        if add.Length
            ins[lastFirst] := add
    }
    if !folded
        return text
    out := ""
    for i, ln in lines {
        keep := !drop.Has(i)
        if !ins.Has(i) {
            if keep
                out .= (repl.Has(i) ? repl[i] : ln.body) ln.eol
            continue
        }
        ; The lines that move up go after this one (the first section's
        ; last, which may itself be a dropped duplicate).
        if keep
            out .= (repl.Has(i) ? repl[i] : ln.body) (ln.eol != "" ? ln.eol : eolOf)
        add := ins[i]
        for j, b in add
            out .= b ((j < add.Length || ln.eol != "") ? eolOf : "")
    }
    return out
}

; What the dialog says after it folded a setting written twice.
ClaudeConnectFoldedSentence() {
    return "settings.ini set a privacy or wait setting more than once. It now holds each one once, with the "
        . "value Claude was already using (the stricter one) — change it above and click Save Settings if you want another."
}

; Make settings.ini readable and writable by IniRead / IniWrite, and make
; them see the setting the server uses: a UTF-8 file (with or without a
; BOM) is rewritten as UTF-16LE with a BOM, its text unchanged character
; for character; and a [Privacy] or [MCP] section or key written twice is
; folded into one (ClaudeConnectIniFold). Crash-safe: the new file is
; written beside the old one, read back, and only then moved over it, so
; the old file (which also holds the encrypted AI key) is never lost.
; Returns "" (nothing to do, or done: then converted / folded is true) or
; the sentence saying why it couldn't be done (the file is then untouched).
ClaudeConnectIniPrepare(path, &converted := false, &folded := false) {
    converted := false, folded := false
    try kind := ClaudeConnectIniKind(path)
    catch
        return "settings.ini couldn't be read."
    if (kind != "utf8bom" && kind != "utf8" && kind != "utf16" && kind != "ascii")
        return ""
    toUtf16 := (kind = "utf8bom" || kind = "utf8")
    try {
        buf := FileRead(path, "RAW")
        if (kind = "utf16" && NumGet(buf, 0, "uchar") != 0xFF)
            return ""                              ; big-endian: not IniWrite's, left alone
        skip := (kind = "utf8bom") ? 3 : (kind = "utf16") ? 2 : 0
        enc := (kind = "utf16") ? "UTF-16" : "UTF-8"
        unit := (kind = "utf16") ? 2 : 1
        text := (buf.Size > skip) ? StrGet(buf.Ptr + skip, -((buf.Size - skip) // unit), enc) : ""
    } catch
        return "settings.ini couldn't be read."
    newText := ClaudeConnectIniFold(text, &didFold)
    if (!toUtf16 && !didFold)
        return ""
    what := toUtf16 ? "settings.ini is saved as UTF-8, and it couldn't be converted"
        : "settings.ini sets a privacy or wait setting more than once, and it couldn't be tidied"
    tmp := path ".tmp-" DllCall("GetCurrentProcessId", "uint")
    outEnc := (kind = "ascii") ? "UTF-8-RAW" : "UTF-16"     ; UTF-16 writes the FF FE BOM
    try {
        try FileDelete(tmp)
        f := FileOpen(tmp, "w", outEnc)
        f.Write(newText)
        f.Close()
        back := FileRead(tmp, "RAW")
        if (outEnc = "UTF-16") {
            if (back.Size != 2 + StrLen(newText) * 2 || NumGet(back, 0, "uchar") != 0xFF
                    || StrGet(back.Ptr + 2, -(StrLen(newText)), "UTF-16") !== newText)
                throw Error("read back differs")
        } else if (back.Size != StrPut(newText, "UTF-8") - 1
                || StrGet(back.Ptr, -(back.Size), "UTF-8") !== newText)
            throw Error("read back differs")
    } catch {
        try FileDelete(tmp)
        return what (toUtf16 ? " to the form VoiceKit writes." : ".")
    }
    ; MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH: one rename, so the
    ; file is either the old one or the new one. A lock (an editor, an
    ; indexer) is retried briefly; it is never copied over the old file.
    loop 10 {
        if DllCall("MoveFileExW", "str", tmp, "str", path, "uint", 0x9, "int") {
            converted := toUtf16, folded := didFold
            return ""
        }
        Sleep(150)
    }
    try FileDelete(tmp)
    return what " (is it open in another program?)."
}

; ---- the result and note areas -------------------------------------

; {lines, visible}: how many lines a read-only multi-line Edit's text
; takes, and how many fit in it.
ClaudeConnectBoxFit(hwnd) {
    lines := DllCall("SendMessageW", "ptr", hwnd, "uint", 0xBA, "ptr", 0, "ptr", 0, "ptr")   ; EM_GETLINECOUNT
    rc := Buffer(16, 0)
    DllCall("SendMessageW", "ptr", hwnd, "uint", 0xB2, "ptr", 0, "ptr", rc, "ptr")          ; EM_GETRECT
    h := NumGet(rc, 12, "int") - NumGet(rc, 4, "int")
    hFont := DllCall("SendMessageW", "ptr", hwnd, "uint", 0x31, "ptr", 0, "ptr", 0, "ptr")   ; WM_GETFONT
    hdc := DllCall("GetDC", "ptr", hwnd, "ptr")
    old := DllCall("SelectObject", "ptr", hdc, "ptr", hFont, "ptr")
    tm := Buffer(64, 0)
    DllCall("GetTextMetricsW", "ptr", hdc, "ptr", tm)
    DllCall("SelectObject", "ptr", hdc, "ptr", old)
    DllCall("ReleaseDC", "ptr", hwnd, "ptr", hdc)
    lh := Max(1, NumGet(tm, 0, "int"))                                                   ; tmHeight
    return {lines: lines, visible: h // lh}
}

; Put text in a read-only multi-line Edit; its scroll bar shows only when
; the text needs more lines than the box has.
ClaudeConnectBoxSet(ctrl, text) {
    h := ctrl.Hwnd
    DllCall("ShowScrollBar", "ptr", h, "int", 1, "int", 0)     ; SB_VERT
    ctrl.Value := text
    DllCall("ShowScrollBar", "ptr", h, "int", 1, "int", 0)
    fit := ClaudeConnectBoxFit(h)
    if (fit.lines > fit.visible)
        DllCall("ShowScrollBar", "ptr", h, "int", 1, "int", 1)
}

; ---- running a program hidden, in the background --------------

; Start cmdLine hidden, its stdout and stderr in temp files, inside a job
; object (so a timeout ends the whole tree, not just the first process).
; It gets the PATH Windows has now (ClaudeConnectChildPath).
; Returns {hProc, hJob, out, errf, start}, or "" with err set.
; Polled with ClaudeConnectPoll, ended with ClaudeConnectCollect.
ClaudeConnectSpawn(cmdLine, &err := "", workDir := "") {
    static n := 0
    err := ""
    n += 1
    base := A_Temp "\vk-connect-" DllCall("GetCurrentProcessId", "uint") "-" n
    job := {hProc: 0, hJob: 0, out: base ".out", errf: base ".err", start: A_TickCount}
    sa := Buffer(A_PtrSize * 3, 0)                     ; SECURITY_ATTRIBUTES, inheritable
    NumPut("uint", sa.Size, sa, 0)
    NumPut("int", 1, sa, A_PtrSize * 2)
    hOut := DllCall("CreateFileW", "str", job.out, "uint", 0x40000000, "uint", 3, "ptr", sa
        , "uint", 2, "uint", 0x80, "ptr", 0, "ptr")    ; GENERIC_WRITE, CREATE_ALWAYS
    hErr := DllCall("CreateFileW", "str", job.errf, "uint", 0x40000000, "uint", 3, "ptr", sa
        , "uint", 2, "uint", 0x80, "ptr", 0, "ptr")
    hIn := DllCall("CreateFileW", "str", "NUL", "uint", 0x80000000, "uint", 3, "ptr", sa
        , "uint", 3, "uint", 0, "ptr", 0, "ptr")       ; GENERIC_READ, OPEN_EXISTING
    CloseAll() {
        for h in [hOut, hErr, hIn]
            if (h && h != -1)
                DllCall("CloseHandle", "ptr", h)
    }
    if (hOut = -1 || hErr = -1 || hIn = -1) {
        CloseAll()
        try FileDelete(job.out)
        try FileDelete(job.errf)
        err := "its temporary files couldn't be made"
        return ""
    }
    x64 := (A_PtrSize = 8)
    si := Buffer(x64 ? 104 : 68, 0)                    ; STARTUPINFOW
    NumPut("uint", si.Size, si, 0)
    NumPut("uint", 0x101, si, x64 ? 60 : 44)           ; STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW
    NumPut("ushort", 0, si, x64 ? 64 : 48)             ; SW_HIDE
    NumPut("ptr", hIn, si, x64 ? 80 : 56)
    NumPut("ptr", hOut, si, x64 ? 88 : 60)
    NumPut("ptr", hErr, si, x64 ? 96 : 64)
    pi := Buffer(A_PtrSize * 2 + 8, 0)                 ; PROCESS_INFORMATION
    cl := Buffer(StrPut(cmdLine, "UTF-16"), 0)         ; CreateProcessW may write to it
    StrPut(cmdLine, cl, "UTF-16")
    ; Python writes its stdout in the ANSI code page when it goes to a
    ; file; UTF-8 keeps any non-English text in the answer readable.
    oldEnc := EnvGet("PYTHONIOENCODING")
    oldPath := EnvGet("PATH")
    EnvSet("PYTHONIOENCODING", "utf-8")
    try EnvSet("PATH", ClaudeConnectChildPath())
    ok := DllCall("CreateProcessW", "ptr", 0, "ptr", cl, "ptr", 0, "ptr", 0, "int", 1
        , "uint", 0x08000004, "ptr", 0                 ; CREATE_NO_WINDOW | CREATE_SUSPENDED
        , "ptr", (workDir != "" && DirExist(workDir)) ? StrPtr(workDir) : 0
        , "ptr", si, "ptr", pi, "int")
    lastErr := A_LastError
    EnvSet("PATH", oldPath)
    if (oldEnc != "")
        EnvSet("PYTHONIOENCODING", oldEnc)
    else
        EnvSet("PYTHONIOENCODING")
    CloseAll()                                         ; the child has its own copies
    if !ok {
        try FileDelete(job.out)
        try FileDelete(job.errf)
        err := "Windows couldn't start it (error " lastErr ")"
        return ""
    }
    job.hProc := NumGet(pi, 0, "ptr")
    hThread := NumGet(pi, A_PtrSize, "ptr")
    hJob := DllCall("CreateJobObjectW", "ptr", 0, "ptr", 0, "ptr")
    if (hJob && !DllCall("AssignProcessToJobObject", "ptr", hJob, "ptr", job.hProc)) {
        DllCall("CloseHandle", "ptr", hJob)
        hJob := 0
    }
    job.hJob := hJob
    DllCall("ResumeThread", "ptr", hThread)
    DllCall("CloseHandle", "ptr", hThread)
    return job
}

; -1 while the program runs, else its exit code.
ClaudeConnectPoll(job) {
    if (DllCall("WaitForSingleObject", "ptr", job.hProc, "uint", 0, "uint") = 0x102)   ; WAIT_TIMEOUT
        return -1
    code := 0
    DllCall("GetExitCodeProcess", "ptr", job.hProc, "uint*", &code)
    return code
}

; End the program and everything it started.
ClaudeConnectKill(job) {
    if job.hJob
        DllCall("TerminateJobObject", "ptr", job.hJob, "uint", 1)
    else
        DllCall("TerminateProcess", "ptr", job.hProc, "uint", 1)
    DllCall("WaitForSingleObject", "ptr", job.hProc, "uint", 3000)
}

; The program's output {out, err}; closes its handles and removes the
; temp files. (The job is not killed here: a finished setup may leave
; nothing behind, and closing the handle doesn't end anything.)
ClaudeConnectCollect(job) {
    out := "", err := ""
    try out := FileRead(job.out, "UTF-8")
    try err := FileRead(job.errf, "UTF-8")
    try FileDelete(job.out)
    try FileDelete(job.errf)
    if job.hProc
        DllCall("CloseHandle", "ptr", job.hProc)
    if job.hJob
        DllCall("CloseHandle", "ptr", job.hJob)
    job.hProc := 0, job.hJob := 0
    return {out: out, err: err}
}

; ---- the dialog -----------------------------------------------

; Themed "Connect Claude" window, modal over `owner` (a Gui or an hwnd)
; when given. Returns when it closes; a program it started keeps running
; to its end in the background and cleans up after itself.
ClaudeConnectDialog(owner := 0) {
    oHwnd := !owner ? 0 : IsObject(owner) ? owner.Hwnd : owner
    root := ClaudeConnectRoot()
    ; busy: the action running ("" = none); queued: the action clicked while
    ; it ran (one, the latest wins); afterNote: a setup result shown again
    ; once the status is in; lines: the status lines on screen.
    ; repair: Test Connection failed, so the next Connect runs the setup
    ; (which repairs the server) even when the files look ready.
    s := {busy: "", job: "", ready: false, queued: "", afterNote: "", desktopRunning: false, repair: false
        , lines: "", lowered: Map(), ownerTop: false, pyPid: 0, pyActive: false, logHwnd: 0, logStart: 0}
    W := 520

    d := Gui("+AlwaysOnTop" (oHwnd ? " +Owner" oHwnd : ""), "Connect Claude")
    d.SetFont("s10", "Segoe UI")
    d.MarginX := 18, d.MarginY := 14
    d.SetFont("s12 bold")
    d.AddText("xm", "Connect Claude")
    d.SetFont("s10 norm")
    intro := d.AddText("xm y+4 w" W, "Once connected, Claude (the desktop app or Claude Code) can build and run "
        . "VoiceKit automations for you.")

    txtServer := d.AddText("xm y+12 w" W, "VoiceKit server: checking…")
    txtDesktop := d.AddText("xm y+4 w" W, "Claude Desktop: checking…")
    txtCode := d.AddText("xm y+4 w" W, "Claude Code: checking…")
    ; The note and the result are read-only Edits: a long message scrolls
    ; (and can be copied) instead of being cut off.
    txtNote := d.AddEdit("xm y+4 w" W " r3 ReadOnly Multi -E0x200 -WantReturn", "")

    btnConnect := d.AddButton("xm y+6 w120 h34 Default", "Connect")
    btnRemove := d.AddButton("x+8 w120 h34", "Disconnect")
    btnTest := d.AddButton("x+8 w150 h34", "Test Connection")

    d.SetFont("s11 bold")
    d.AddText("xm y+16", "Settings")
    d.SetFont("s10 norm")
    d.AddText("xm y+8", "Hide file and folder names from Claude:")
    ddlMode := d.AddDropDownList("xm y+4 w260", ClaudeConnectModeCaptions())
    d.AddText("xm y+12", "Also hide names inside these folders (separate them with " Chr(59) "):")
    edRoots := d.AddEdit("xm y+4 w400 r1")
    btnAdd := d.AddButton("x+8 yp-2 w112 h30", "Add Folder")
    d.AddText("xm y+12", "Longest wait for one request (seconds):")
    edWait := d.AddEdit("x+8 yp-3 w70 Number Limit6")
    waitHint := d.AddText("x+8 yp+3", "5 to 230 (normally 50)")
    btnSave := d.AddButton("xm y+14 w140 h34", "Save Settings")
    applyNote := d.AddText("x+10 yp+8 w" (W - 150), "Changes apply to Claude's next request.")

    status := d.AddEdit("xm y+12 w" W " r4 ReadOnly Multi -E0x200 -WantReturn", "")
    btnClose := d.AddButton("xm y+8 w100 h34", "Close")
    btnPython := d.AddButton("x+8 w150 h34 Hidden", "Install Python")
    btnLog := d.AddButton("x+8 w120 h34 Hidden", "Open Log")
    dHwnd := d.Hwnd         ; read now: a handler below may outlive the Gui
    ClaudeConnectBoxSet(txtNote, "")       ; no scroll bar until a text needs one
    ClaudeConnectBoxSet(status, "")

    ; ---- settings, as read -------------------------------------
    ini := ClaudeConnectIni()
    iniWhy := ClaudeConnectIniPrepare(ini, &iniConverted, &iniFolded)
    if iniConverted
        ClaudeConnectDone("ini converted")
    iniNote := iniWhy != "" ? iniWhy " The settings shown may not be the ones in the file." : ""
    if iniFolded {
        ClaudeConnectDone("ini folded")
        iniNote := ClaudeConnectFoldedSentence()
    }
    ; What the boxes start with; Save writes only a key whose box differs.
    ReadSettings() {
        s.readMode := ClaudeConnectCaptionMode(ClaudeConnectModeCaption(IniRead(ini, "Privacy", "Mode", "")))
        s.readRoots := ClaudeConnectRootsNormal(IniRead(ini, "Privacy", "MaskRoots", ""))
        s.readWait := ClaudeConnectWaitShown(IniRead(ini, "MCP", "MaxWaitSeconds", ""))
    }
    ReadSettings()
    for i, cap in ClaudeConnectModeCaptions()
        if (cap == ClaudeConnectModeCaption(s.readMode))
            ddlMode.Choose(i)
    edRoots.Value := s.readRoots
    edWait.Value := s.readWait

    Alive() => WinExist("ahk_id " dHwnd)
    Report(text) {
        if Alive()
            try ClaudeConnectBoxSet(status, text)
    }
    ShowExtra(which) {
        if !Alive()
            return
        try {
            btnPython.Visible := (which = "python")
            btnLog.Visible := (which = "log")
        }
    }
    ShowStatus(st, failed := "") {
        lines := ClaudeConnectStatusLines(st, failed)
        s.lines := lines
        s.ready := lines.ready
        s.desktopRunning := lines.desktopRunning
        if !Alive()
            return
        try {
            txtServer.Text := lines.server
            txtDesktop.Text := lines.desktop
            txtCode.Text := lines.code
            ClaudeConnectBoxSet(txtNote, lines.note)
        }
    }

    ; ---- the always-on-top windows step back for another program ------
    ; Home and this dialog are always on top, so a window another program
    ; opens (the setup console, Notepad) would appear behind them. While one
    ; is open they aren't; tag names who asked, and the last one back
    ; restores them.
    LowerTop(tag) {
        if (s.lowered.Count = 0) {
            s.ownerTop := false
            try s.ownerTop := oHwnd && (WinGetExStyle("ahk_id " oHwnd) & 0x8)
            try WinSetAlwaysOnTop(0, "ahk_id " dHwnd)
            if s.ownerTop
                try WinSetAlwaysOnTop(0, "ahk_id " oHwnd)
        }
        s.lowered[tag] := true
    }
    RaiseTop(tag) {
        if !s.lowered.Has(tag)
            return
        s.lowered.Delete(tag)
        if (s.lowered.Count)
            return
        if Alive()
            try WinSetAlwaysOnTop(1, "ahk_id " dHwnd)
        if (s.ownerTop && WinExist("ahk_id " oHwnd))
            try WinSetAlwaysOnTop(1, "ahk_id " oHwnd)
    }
    CloseDialog(*) {
        ; [map*] is a copy of the keys, so RaiseTop can delete while looping.
        for tag in [s.lowered*]
            RaiseTop(tag)
        s.queued := ""
        try d.Destroy()
    }

    ; ---- one action at a time ----------------------------------
    ; A click while an action runs is kept (the latest wins) and starts
    ; when the running one has finished: Idle() ends every action.
    Request(kind) {
        if (s.busy != "") {
            s.queued := kind
            Report(ClaudeConnectQueuedSentence(kind))
            ClaudeConnectDone("queued " kind)
            return
        }
        Start(kind)
    }
    Start(kind) {
        s.busy := kind
        switch kind {
            case "connect": SetTimer(DoConnect, -1)
            case "remove":  SetTimer(DoRemove, -1)
            case "check":   SetTimer(DoTest, -1)
            case "python":  SetTimer(DoPython, -1)
        }
    }
    Idle() {
        s.busy := ""
        if (s.queued = "")
            return
        kind := s.queued
        s.queued := ""
        if Alive()
            Start(kind)
    }

    ; ---- one background program --------------------------------
    Run1(kind, args, timeoutS, onDone) {
        cmd := (kind = "setup") ? ClaudeConnectSetupCmd()
            : '"' ClaudeConnectPython() '" "' ClaudeConnectScript() '" ' args
        job := ClaudeConnectSpawn(cmd, &why, root "\mcp")
        if !IsObject(job) {
            onDone("nostart", {out: "", err: why})
            return
        }
        job.kind := kind, job.limit := timeoutS * 1000, job.onDone := onDone
        s.job := job
        SetTimer(Tick, 250)
    }
    Tick() {
        job := s.job
        if !IsObject(job) {
            SetTimer(Tick, 0)
            return
        }
        code := ClaudeConnectPoll(job)
        if (code = -1) {
            if (A_TickCount - job.start < job.limit) {
                if (job.kind = "setup")
                    Report("Setting up VoiceKit for Claude — this can take a minute or two. ("
                        . (A_TickCount - job.start) // 1000 " s)")
                return
            }
            ClaudeConnectKill(job)
            code := "timeout"
        }
        SetTimer(Tick, 0)
        res := ClaudeConnectCollect(job)
        s.job := ""
        job.onDone.Call(code, res)
    }
    ; Why a program gave no usable answer, in one sentence, then the button
    ; that tries again.
    NoAnswer(what, code, res, again) {
        if (code = "nostart")
            t := what " didn't start: " res.err "."
        else if (code = "timeout")
            t := what " didn't answer in time and was stopped."
        else {
            line := ClaudeConnectFirstLine(res.err)
            t := what " didn't work (code " code ")" (line != "" ? ": " ClaudeConnectSentence(line) : ".")
        }
        return t "  Click " again " to try again."
    }

    ; ---- status ------------------------------------------------
    ; Check the status again, then call then() (or end the action).
    RefreshStatus(then := "") {
        if !ClaudeConnectSetUp() {
            ShowStatus("")
            AfterStatus(then)
            return
        }
        Run1("status", "--status --json", 60, (code, res) => StatusDone(code, res, then))
    }
    StatusDone(code, res, then) {
        m := ClaudeConnectParseJson(res.out)
        if (m is Map && !m.Has("error"))
            ShowStatus(m)
        else if (m is Map)
            ShowStatus("", "The status check failed: " ClaudeConnectStr(m["error"]))
        else
            ShowStatus("", RegExReplace(NoAnswer("The status check", code, res, "Connect"), "\s+Click Connect to try again\.$"))
        AfterStatus(then)
    }
    AfterStatus(then) {
        if (s.afterNote != "") {
            note := s.afterNote
            s.afterNote := ""
            ; Claude Desktop needs a restart only when it is open AND uses
            ; this copy (connect_claude.py --status --needs-restart's rule).
            restart := s.desktopRunning && IsObject(s.lines) && s.lines.desktop == "Claude Desktop: Connected"
            note .= "  " (restart ? ClaudeConnectRestartSentence() : "Click Test Connection to check it.")
            Report(note)
        }
        ClaudeConnectDone("status")
        if IsObject(then)
            then()
        else
            Idle()
    }

    ; ---- Connect -----------------------------------------------
    OnConnect(*) => Request("connect")
    DoConnect() {
        ShowExtra("")
        ; A server that looked not ready may have been set up since (by
        ; the setup window, or another copy of this dialog): look again
        ; before deciding to run the setup.
        if (ClaudeConnectSetUp() && !s.ready && !s.repair) {
            Report("Checking…")
            RefreshStatus(Decide)
            return
        }
        Decide()
    }
    Decide() {
        if (!ClaudeConnectSetUp() || !s.ready || s.repair) {
            Report("Setting up VoiceKit for Claude — this can take a minute or two.")
            Run1("setup", "", 1200, SetupDone)
            return
        }
        Report("Connecting…")
        Run1("connect", "--connect --json", 90, ConnectDone)
    }
    SetupDone(code, res) {
        if (code = "nostart") {
            Report("Setup didn't start: " res.err ".  Click Connect to try again.")
            ClaudeConnectDone("setup nostart")
            Idle()
            return
        }
        cause := ""
        if (code = 12) {
            logText := ""
            try logText := FileRead(ClaudeConnectSetupLog(), "UTF-8")
            cause := ClaudeConnectLogCause(logText)
        }
        if (code != "timeout" && code != 16)
            s.repair := false              ; the setup ran: a repair asked for is done
        r := ClaudeConnectSetupSentence(code, s.desktopRunning, cause)
        Report(r.text)
        ShowExtra(r.button)
        if (code = 15) {
            ; Set up, but connecting failed: ask connect_claude.py why, app
            ; by app (this also tries once more).
            Run1("connect", "--connect --json", 90, Setup15Done)
            return
        }
        if (code = 0)
            s.afterNote := r.text          ; shown again once the status is in, with the restart note if needed
        ClaudeConnectDone("setup " code)
        RefreshStatus()
    }
    Setup15Done(code, res) {
        m := ClaudeConnectParseJson(res.out)
        if (code = 0 && m is Map) {
            Report(ClaudeConnectConnectReport(m))
            ShowExtra("")
        } else {
            why := (m is Map) ? ClaudeConnectConnectReport(m) : NoAnswer("Connecting", code, res, "Connect")
            Report(ClaudeConnectSetupSentence(15).text "  " why "  The setup's details are in logs\mcp-setup.log — click Open Log.")
        }
        ClaudeConnectDone("setup 15")
        RefreshStatus()
    }
    ConnectDone(code, res) {
        m := ClaudeConnectParseJson(res.out)
        Report((m is Map) ? ClaudeConnectConnectReport(m) : NoAnswer("Connecting", code, res, "Connect"))
        ClaudeConnectDone("connect")
        RefreshStatus()
    }

    ; ---- Disconnect --------------------------------------------
    OnRemove(*) => Request("remove")
    DoRemove() {
        ShowExtra("")
        if !ClaudeConnectSetUp() {
            Report("Nothing to disconnect — VoiceKit isn't set up for Claude yet. Click Connect to set it up.")
            ClaudeConnectDone("remove")
            Idle()
            return
        }
        if !Alive() {
            Idle()
            return
        }
        ans := "No"
        try ans := MsgBox("Disconnect VoiceKit from Claude Desktop and Claude Code?`n`n"
            . "Claude won't be able to use VoiceKit until you click Connect again.",
            "Connect Claude", "YesNo Icon? Owner" dHwnd)
        if (ans != "Yes") {
            Report("Nothing changed.")
            ClaudeConnectDone("remove cancelled")
            Idle()
            return
        }
        Report("Disconnecting…")
        Run1("remove", "--remove --json", 60, RemoveDone)
    }
    RemoveDone(code, res) {
        m := ClaudeConnectParseJson(res.out)
        Report((m is Map) ? ClaudeConnectRemoveReport(m) : NoAnswer("Disconnecting", code, res, "Disconnect"))
        ClaudeConnectDone("remove")
        RefreshStatus()
    }

    ; ---- Test Connection ---------------------------------------
    OnTest(*) => Request("check")
    DoTest() {
        ShowExtra("")
        if !ClaudeConnectSetUp() {
            Report("Not set up yet — click Connect first.")
            ClaudeConnectDone("check")
            Idle()
            return
        }
        Report("Testing — starting the server the way Claude does…")
        Run1("check", "--check --json", 120, TestDone)
    }
    TestDone(code, res) {
        m := ClaudeConnectParseJson(res.out)
        ; A failed test says "click Connect to repair the server": make it so.
        s.repair := !((m is Map) && ClaudeConnectGet(m, "ok", false))
        Report((m is Map) ? ClaudeConnectCheckReport(m) : NoAnswer("The test", code, res, "Test Connection"))
        ClaudeConnectDone("check")
        Idle()
    }

    ; ---- Install Python: the visible setup ---------------------
    ; It offers to install Python (winget) and asks first. While its
    ; window is open nothing else runs; when it closes, the status is
    ; checked again and the dialog says what changed.
    OnPython(*) => Request("python")
    DoPython() {
        pid := 0
        oldPath := EnvGet("PATH")
        try EnvSet("PATH", ClaudeConnectChildPath())
        try {
            LowerTop("python")
            Run(ClaudeConnectVisibleSetupCmd(), root "\mcp", , &pid)
        } catch as e {
            EnvSet("PATH", oldPath)
            RaiseTop("python")
            Report("Setup couldn't be opened: " ClaudeConnectSentence(e.Message) "  Click Install Python to try again.")
            ClaudeConnectDone("python")
            Idle()
            return
        }
        EnvSet("PATH", oldPath)
        s.pyPid := pid, s.pyActive := false
        Report("Setup is open in its own window — follow it to install Python. This dialog checks again when that window closes.")
        SetTimer(PyWatch, 400)
    }
    PyWatch() {
        if ProcessExist(s.pyPid) {
            ; Bring the setup window forward once it has appeared.
            if (!s.pyActive && (w := WinExist("ahk_pid " s.pyPid))) {
                s.pyActive := true
                try WinActivate("ahk_id " w)
            }
            return
        }
        SetTimer(PyWatch, 0)
        RaiseTop("python")
        before := s.lines
        Report("The setup window closed — checking again…")
        RefreshStatus(() => PythonAfter(before))
    }
    PythonAfter(before) {
        ShowExtra(s.ready ? "" : "python")
        Report(ClaudeConnectChangeSentence(before, s.lines))
        ClaudeConnectDone("python")
        Idle()
    }

    ; ---- Open Log ----------------------------------------------
    OnLog(*) {
        f := ClaudeConnectSetupLog()
        if !FileExist(f) {
            Report("There's no setup log yet. Click Connect to set VoiceKit up.")
            return
        }
        LowerTop("log")
        try Run('notepad.exe "' f '"')
        catch {
            RaiseTop("log")
            Report("Notepad couldn't be opened. The log is logs\mcp-setup.log in the VoiceKit folder.")
            return
        }
        s.logHwnd := 0, s.logStart := A_TickCount
        SetTimer(LogWatch, 300)
    }
    ; Notepad may hand the file to another process, so its window is found
    ; by its title; until it closes (or 10 s without it) the dialog stays
    ; behind it.
    LogWatch() {
        if !s.logHwnd {
            if (w := WinExist("mcp-setup.log")) {
                s.logHwnd := w
                try WinActivate("ahk_id " w)
                return
            }
            if (A_TickCount - s.logStart < 10000)
                return
        } else if WinExist("ahk_id " s.logHwnd)
            return
        SetTimer(LogWatch, 0)
        RaiseTop("log")
    }

    ; ---- settings ----------------------------------------------
    OnAdd(*) {
        d.Opt("+OwnDialogs")          ; the folder picker is owned: it opens in front
        picked := ""
        try picked := DirSelect("", 0, "A folder whose file and folder names Claude shouldn't see")
        if (picked = "" || !Alive())
            return
        if ((why := ClaudeConnectPickProblem(picked)) != "") {
            Report(why)
            return
        }
        try edRoots.Value := ClaudeConnectRootsAppend(edRoots.Value, picked)
    }
    OnSave(*) {
        ; What the save depends on is read here, in the click's own thread:
        ; anything typed after the click runs before the timer below.
        mode := ClaudeConnectCaptionMode(ddlMode.Text)
        roots := edRoots.Value
        wait := edWait.Value
        SetTimer(() => DoSave(mode, roots, wait), -1)
    }
    DoSave(mode, roots, wait) {
        roots := ClaudeConnectRootsNormal(roots)
        ; The folder list is checked only when it changed: a list the
        ; server already reads must never block saving another setting.
        why := ClaudeConnectWaitProblem(wait)
        if (why = "" && roots !== s.readRoots)
            why := ClaudeConnectRootsProblem(roots)
        if (why != "") {
            Report(why)
            ClaudeConnectDone("save refused")
            return
        }
        if ((why := ClaudeConnectIniPrepare(ini, &conv, &fold)) != "") {
            Report("The settings couldn't be saved: " why "  Close it, then click Save Settings again.")
            ClaudeConnectDone("save failed")
            return
        }
        ; A setting written twice since the dialog opened was just folded
        ; into one: what is on screen is what gets saved.
        if fold
            ReadSettings()
        wait := Integer(Trim(wait))
        written := []
        try {
            SplitPath(ini, , &iniDir)
            EnsureDir(iniDir)
            if (mode !== s.readMode) {
                IniWrite(mode, ini, "Privacy", "Mode")
                written.Push(["Privacy", "Mode", mode, "privacy setting"])
            }
            if (roots !== s.readRoots) {
                IniWrite(roots, ini, "Privacy", "MaskRoots")
                written.Push(["Privacy", "MaskRoots", roots, "folder list"])
            }
            if (wait != s.readWait) {
                IniWrite(wait, ini, "MCP", "MaxWaitSeconds")
                written.Push(["MCP", "MaxWaitSeconds", wait "", "longest wait"])
            }
        } catch as e {
            Report("The settings couldn't be saved: " ClaudeConnectSentence(e.Message) "  Click Save Settings to try again.")
            ClaudeConnectDone("save failed")
            return
        }
        ; Read every written key back: what the file holds is what Claude
        ; gets, so a difference is reported, never called saved.
        bad := ""
        waitChanged := false
        for w in written {
            got := ""
            try got := IniRead(ini, w[1], w[2], "")
            switch w[2] {
                case "Mode":           s.readMode := ClaudeConnectCaptionMode(ClaudeConnectModeCaption(got))
                case "MaskRoots":      s.readRoots := ClaudeConnectRootsNormal(got)
                case "MaxWaitSeconds": s.readWait := ClaudeConnectWaitShown(got), waitChanged := true
            }
            if (got !== w[3] && bad = "")
                bad := w[4]
        }
        if (bad != "") {
            Report("The " bad " was written, but settings.ini reads back differently — it may be open in another "
                . "program. Close it, then click Save Settings again.")
            ClaudeConnectDone("save mismatch")
            return
        }
        if Alive()
            try edRoots.Value := roots
        if !written.Length
            msg := "Nothing to save — the settings are as they were."
        else {
            msg := "Saved — Claude uses the new settings from its next request."
            ; The server names its longest wait in the descriptions of its
            ; tools, which Claude reads when it connects.
            if waitChanged
                msg .= " Claude's tool list shows the new longest wait after Claude reconnects (quit Claude and open it again)."
        }
        Report(msg)
        ClaudeConnectDone("save")
    }

    btnConnect.OnEvent("Click", OnConnect)
    btnRemove.OnEvent("Click", OnRemove)
    btnTest.OnEvent("Click", OnTest)
    btnAdd.OnEvent("Click", OnAdd)
    btnSave.OnEvent("Click", OnSave)
    btnPython.OnEvent("Click", OnPython)
    btnLog.OnEvent("Click", OnLog)
    btnClose.OnEvent("Click", CloseDialog)
    d.OnEvent("Close", CloseDialog)
    d.OnEvent("Escape", CloseDialog)

    ; The status check starts once the dialog is on screen (the timer runs
    ; while ThemeShowModal waits for the dialog to close); until then a
    ; hidden window would take no text. A click before it ends is queued.
    s.busy := "status"
    SetTimer(() => (iniNote != "" ? Report(iniNote) : 0, RefreshStatus()), -1)
    ThemeShowModal(d, oHwnd, [intro, waitHint, applyNote])
}
