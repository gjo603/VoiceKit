#Requires AutoHotkey v2.0
; ============================================================
;  Shared helpers.
;  - VoiceKit.ahk includes this automatically.
;  - Standalone macros include it with:
;      #Include "%A_ScriptDir%\..\lib\_Common.ahk"
; ============================================================

; Create a folder (and parents) if it doesn't exist.
; Returns "" (nothing); a folder that can't be created throws.
EnsureDir(path) {
    if !DirExist(path)
        DirCreate(path)
}

; Small tray notification. The Sleep keeps it visible even when
; a one-shot macro exits immediately after calling this.
; Returns "" once ms milliseconds have passed (it waits them out).
Notify(text, ms := 2500) {
    TrayTip(text, "VoiceKit")
    Sleep(ms)
}

; Bring an app to the front if it's running, otherwise launch it.
;   winTitle: "ahk_exe notepad.exe"  or a window title
;   runCmd:   "notepad.exe"  or a full path
; Returns "" whether it activated, launched, or the launched window never
; appeared (it waits up to 10 s for it); a runCmd that can't start throws.
RunOrActivate(winTitle, runCmd) {
    if WinExist(winTitle) {
        WinActivate(winTitle)
        return
    }
    Run(runCmd)
    if WinWait(winTitle, , 10)
        WinActivate(winTitle)
}

; Normalize a raw name into a clean, speakable Title Case phrase. Trimmed
; AFTER the strip too: "! foo" (or a leading newline, which Trim leaves)
; would otherwise keep a leading space that no base or .lnk name carries.
; voicekit_writer.clean_phrase mirrors this (test_generators_match_ahk).
CleanPhrase(raw) {
    p := RegExReplace(Trim(raw), "[^A-Za-z0-9 ]", "")
    p := RegExReplace(p, "\s+", " ")
    return StrTitle(Trim(p))
}

; "MorningTabs" -> "Morning Tabs" — the spoken phrase for a file base. The
; inverse convention to how bases are formed, so shortcuts regenerate the
; same name on any machine.
SpaceOut(camel) {
    return Trim(RegExReplace(camel, "([a-z0-9])([A-Z])", "$1 $2"))
}

; s cut to n characters (plus "...") for a one-line display.
Abbrev(s, n) {
    return StrLen(s) > n ? SubStr(s, 1, n) "..." : s
}

; ---- Generating AHK source ---------------------------------------------------
; The two escapes any generated string literal needs: the escape character
; itself first, then the quote. (Header comments that quote a phrase use
; this bare form; AhkStrLit below is the full literal.)
AhkStrEsc(s) {
    return StrReplace(StrReplace(s, "``", "````"), '"', '``"')
}

; A value as an AutoHotkey v2 double-quoted string literal. Every ";" is
; escaped too: one preceded by whitespace starts a COMMENT even inside a
; string (see the traps in CLAUDE.md), so an Always-On Hotkey typing
; "SELECT 1 ; SELECT 2" generated a module that couldn't load. `; decodes
; back to ; inside a string, so escaping every one is harmless.
; mcp\voicekit_writer.ahk_str_lit mirrors this byte for byte —
; test_ahk_str_lit_matches_ahk runs both on the same inputs.
AhkStrLit(s) {
    s := AhkStrEsc(s)
    s := StrReplace(s, ";", "``;")
    s := StrReplace(s, "`r", "")
    s := StrReplace(s, "`n", "``n")
    return '"' s '"'
}

; ---- Snippets (hotstrings) --------------------------------------------------
; A snippet lives on ONE line of hotkeys\Snippets.ahk (:*:abbrev::replacement),
; so the replacement text is stored escaped: real newlines are folded into `n
; (an AHK escape the hotstring expands back to a newline when it fires), so a
; multi-line snippet still occupies a single line the listing/delete/edit code
; can match. SnipEncode/SnipDecode are inverses.

; Plain (possibly multi-line) text -> its single-line on-disk form. Mirrors
; mcp\voicekit_writer.create_snippet's escaping EXACTLY — keep them in sync.
SnipEncode(text) {
    text := StrReplace(text, "``", "````")     ; literal backticks first (the escape char)
    text := StrReplace(text, ";", "``;")       ; a bare ; would start a comment mid-line
    text := StrReplace(text, "`r`n", "`n")     ; normalize newlines...
    text := StrReplace(text, "`r", "`n")
    text := StrReplace(text, "`n", "``n")      ; ...then fold each into a literal `n
    return text
}

; On-disk replacement text -> plain text (newlines as CRLF, ready for a
; multi-line Edit). One left-to-right pass so backtick escapes decode cleanly;
; also handles `t and hand-edited `x from snippets we didn't generate.
SnipDecode(s) {
    out := "", i := 1, n := StrLen(s)
    while (i <= n) {
        c := SubStr(s, i, 1)
        if (c = "``" && i < n) {
            switch SubStr(s, i + 1, 1) {
                case "n": out .= "`r`n"
                case "r": out .= ""            ; encode folds CR into `n; drop a stray one
                case "t": out .= "`t"
                default:  out .= SubStr(s, i + 1, 1)   ; `; -> ;   `` -> `   `x -> x
            }
            i += 2
        } else {
            out .= c
            i += 1
        }
    }
    return out
}

; One hotstring line (":*:abbrev::text") -> {opts, abbrev, text}, or "" for
; any other line. opts is what sits between the first two colons ("*" for
; ours); text is the ON-DISK (still encoded) replacement. THE parser — Home's
; listing, its editor and delete, and New Automation all come through here.
; Compare abbreviations with = (caseless): hotstrings fire caselessly, so a
; case-differing duplicate would load but never fire.
SnippetParseLine(line) {
    return RegExMatch(line, "^:([^:]*):(.+?)::(.*)$", &m)
        ? {opts: m[1], abbrev: m[2], text: m[3]} : ""
}

; True when `file` already has a snippet for `abbr` (caselessly).
SnippetExists(file, abbr) {
    if !FileExist(file)
        return false
    Loop Parse FileRead(file, "UTF-8"), "`n", "`r" {
        s := SnippetParseLine(A_LoopField)
        if (IsObject(s) && s.abbrev = abbr)
            return true
    }
    return false
}

; Why (abbr, expansion) can't be a snippet, or "" when it can. abbr is
; already whitespace-stripped. Every rule exists because ONE bad line makes
; hotkeys\Snippets.ahk fail to load, and the reload preflight then parks the
; whole file — every snippet the user owns: a colon ends the abbreviation
; early, a backtick is AHK's escape character (measured: ":*:ab`::hello" is
; "Invalid hotkey"), and a lone "{" opens a code block. The expansion itself
; is safe once SnipEncode has escaped it. voicekit_writer.create_snippet
; applies the same rules.
SnippetValidate(abbr, expansion) {
    if (abbr = "")
        return "The abbreviation can't be empty."
    if (InStr(abbr, ":") || InStr(abbr, "``"))
        return "The abbreviation can't contain a colon (:) or a backtick (``) — either one breaks the snippets file."
    if (Trim(expansion, " `t`r`n") = "")
        return "Give it the text to expand into."
    if (Trim(expansion) = "{")
        return "The text can't be just '{' — that's code syntax in the snippets file. Add the rest of the text."
    return ""
}

; Remove one hotstring by its abbreviation. True if a line went.
RemoveSnippetLine(file, abbr) {
    if !FileExist(file)
        return false
    out := "", found := false
    Loop Parse FileRead(file, "UTF-8"), "`n", "`r" {
        s := SnippetParseLine(A_LoopField)
        if (IsObject(s) && s.abbrev = abbr) {
            found := true
            continue
        }
        out .= A_LoopField "`n"
    }
    if !found
        return false
    f := FileOpen(file, "w", "UTF-8")
    f.Write(RTrim(out, "`n") "`n")
    f.Close()
    return true
}

; Rewrite one hotstring in place, matched by its current abbreviation.
; Preserves its position, its options (:*: vs ::), and any comment above it —
; only the abbreviation and replacement change. True if it was found.
ReplaceSnippetLine(file, oldAbbr, newAbbr, encoded) {
    if !FileExist(file)
        return false
    out := "", found := false
    Loop Parse FileRead(file, "UTF-8"), "`n", "`r" {
        s := SnippetParseLine(A_LoopField)
        if (!found && IsObject(s) && s.abbrev = oldAbbr) {
            out .= ":" s.opts ":" newAbbr "::" encoded "`n"
            found := true
        } else {
            out .= A_LoopField "`n"
        }
    }
    if found {
        f := FileOpen(file, "w", "UTF-8")
        f.Write(RTrim(out, "`n") "`n")
        f.Close()
    }
    return found
}

; Change the snippets file through `change` (a function that edits it and
; returns true when it did), then load-check the result. A file that no
; longer loads is put back byte for byte — left in place, the next reload
; would park it and switch off every snippet. Returns true when the change
; stands; false with err = "" when change() found nothing to do, or with the
; load check's text when it was rolled back.
; (voicekit_writer.create_snippet does the same check-and-restore.)
SnippetFileChange(file, change, &err := "") {
    err := ""
    existed := FileExist(file) != ""
    before := existed ? FileRead(file, "RAW") : ""
    if !change()
        return false
    v := AhkValidate(file)
    if v.ok
        return true
    if existed {
        h := FileOpen(file, "w")               ; no encoding given = no BOM added:
        h.RawWrite(before)                     ; the old bytes go back exactly
        h.Close()
    } else
        try FileDelete(file)
    err := (v.text != "" ? v.text : "The snippets file failed its load check.")
    return false
}

; Append one line to logs\created.log (root = the VoiceKit folder), stamped
; "yyyy-MM-dd HH:mm | " in front of text.
; Returns ""; a log that can't be written throws.
Log(root, text) {
    EnsureDir(root "\logs")
    LogTrimIfOver(root "\logs\created.log")
    FileAppend(FormatTime(A_Now, "yyyy-MM-dd HH:mm") " | " text "`n", root "\logs\created.log", "UTF-8")
}

; The cap for logs\created.log and logs\errors.log: past it, the oldest half
; goes (cut at a line boundary so the file never starts mid-line). The same
; rule the engine's WfLogTrim applies to workflow-runs.log — the engine keeps
; its own copy on purpose (it includes no _Common). A crash-looping body or a
; year of watchdog lines used to grow these without bound.
; mcp\voicekit_writer._log_trim_if_over mirrors this (Python writes created.log too).
LogCapBytes() {
    return 1048576
}

; The kept half is written to a temp file beside the log and moved over it
; (never delete-then-append: a process killed between the two used to lose
; the WHOLE log). If the move is refused — another writer holds the log
; without delete-sharing — the log is left as it was, over the cap until
; the next append tries again.
LogTrimIfOver(path, cap := 0) {
    try {
        if !FileExist(path) || FileGetSize(path) <= (cap ? cap : LogCapBytes())
            return false
        txt := FileRead(path, "UTF-8")
        cut := InStr(txt, "`n", , StrLen(txt) // 2)
        return FileReplaceText(path, cut ? SubStr(txt, cut + 1) : "")
    }
    return false
}

; Replace a file's whole content crash-safely: write <path>.tmp-<pid>
; (UTF-8 with BOM, like FileAppend creating a file) and move it over the
; original, so a kill mid-write leaves the old file whole. True on success;
; on failure the original is untouched and the temp file removed. Never throws.
FileReplaceText(path, text) {
    tmp := path ".tmp-" DllCall("GetCurrentProcessId", "uint")
    try {
        try FileDelete(tmp)
        FileAppend(text, tmp, "UTF-8")
        FileMove(tmp, path, 1)
        return true
    }
    try FileDelete(tmp)
    return false
}

; Move a file that something may still be holding. The race every "save a
; file an app just showed" flow loses eventually: a rename is blocked by ANY
; open handle without delete-sharing, so a bare FileMove throws for the
; second or two a PDF viewer / indexer / AV scan outlives its window
; (Split Pages hit exactly this at its FileMove line — 2026-07-27). Retry
; briefly; if the lock outlives the timeout, fall back to copying (a read
; lock blocks renaming, not reading) — the caller keeps its source file in
; that case and cleans it up when it can. Never throws.
; Returns "moved", "copied", or "" (both failed — e.g. an exclusive lock).
RobustMove(src, dst, timeoutMs := 1200, overwrite := false) {
    deadline := A_TickCount + timeoutMs
    loop {
        try {
            FileMove(src, dst, overwrite)
            return "moved"
        }
        if (A_TickCount >= deadline)
            break
        Sleep(150)
    }
    try {
        FileCopy(src, dst, overwrite)
        return "copied"
    }
    return ""
}

; ============================================================
;  Uncaught-error capture — logs\errors.log
;
;  A macro or body process that hits an uncaught error pops a
;  modal dialog and leaves NOTHING behind once it's dismissed,
;  so "it keeps crashing" has to be reconstructed by interview
;  (2026-08-05 feedback, from the Split Pages debugging run).
;  Every script that includes _Common.ahk now logs the error
;  first: one line — script name, message, file+line, the same
;  text the dialog shows — readable back through the MCP's
;  read_log("errors"). Returning 0 keeps stock behavior (the
;  dialog still appears; a host's own OnError still runs after
;  this one), so this observes, never changes outcomes. The
;  MASTER's richer handler (VoiceKit.ahk MasterError: status
;  file + TrayTip + return 1) runs second, relies on this line,
;  and no longer writes its own.
; ============================================================

ErrorLogFile(root := "") {
    if (root = "")
        root := A_LineFile "\..\.."            ; lib\_Common.ahk -> repo root
    return root "\logs\errors.log"
}

; One line for a thrown value: message plus file and line when it has them.
ErrorLogLine(err) {
    txt := "unknown error"
    try txt := (err is Error)
        ? err.Message (err.HasProp("File") && err.File != "" ? "   [" err.File " line " err.Line "]" : "")
        : String(err)
    return StrReplace(StrReplace(txt, "`r", " "), "`n", " ")
}

; Append one stamped line. Root is overridable so the self-test never
; writes into the user's real logs\. Never throws — an error logger that
; can itself error would recurse into the hole it exists to close.
ErrorLogAppend(line, root := "") {
    try {
        f := ErrorLogFile(root)
        SplitPath(f, , &dir)
        EnsureDir(dir)
        LogTrimIfOver(f)
        FileAppend(FormatTime(A_Now, "yyyy-MM-dd HH:mm:ss") " | " A_ScriptName " | " line "`n",
            f, "UTF-8")
    }
}

LogUncaughtError(err, mode) {
    ; A test run (run_automation test=True): lib\TestShim.ahk reports what is
    ; still uncaught once the macro's own handlers have had their say -- an
    ; error a macro handles itself is not an error there -- and none of it
    ; belongs in the user's errors.log.
    if VkTestMode()
        return 0
    ErrorLogAppend(ErrorLogLine(err))
    if VkModuleScoped()
        VkModuleErrorNote(ErrorLogLine(err))
    else if (VkBodyBase() != "")
        VkBodyErrorNote(err)
    return 0            ; observe only — dialogs and later handlers proceed
}

; ---- a body run by a workflow's module step (2026-10-12) ----------------
;  The engine's `module` step (lib\Workflow.ahk WfModuleRun) waits for an
;  isolated body and reads its EXIT CODE: 0 = it worked. An uncaught error
;  must therefore END the body with a nonzero code, not leave AutoHotkey's
;  modal error dialog holding it open until the step times out. The engine
;  names the body in %VOICEKIT_MODULE_SCRIPT% (scoped like VkRunScoped —
;  Run() hands the environment to every child) and a note file in
;  %VOICEKIT_MODULE_ERROR%; only that script is affected. A voice or
;  hotkey press of the same body sets neither, and behaves as it always did.
;
;  The body's own OnError handlers still decide first: this only NOTES the
;  error and arms a WH_CBT hook; if no later handler returns nonzero,
;  AutoHotkey creates its error dialog (a #32770) and the hook ends the
;  process before it shows, with exit code 3 (measured 2026-10-12: exit 3,
;  nothing on screen; a later handler returning 1 -> the hook stays quiet,
;  exit 0). ExitApp from a handler is no good — an OnExit callback can veto
;  it and the dialog appears anyway (lib\TestShim.ahk, measured 2026-10-01).
;  A handler that shows its OWN dialog while it decides makes a #32770 too,
;  so the hook acts only on AutoHotkey's error dialog, told apart by its
;  module (CREATESTRUCT.hInstance). Measured on 2.0.26, 2026-10-14, every
;  #32770 vetoed by a probe's own hook: the error dialog 0, MsgBox user32,
;  InputBox the exe, FileSelect comdlg32, DirSelect shell32. (An OnError
;  callback added mid-chain is NOT called for that error — measured — so
;  "arm last" can't be done by registering one.)
;
;  Ending the process this way skips the script's OnExit callbacks (a vetoed
;  ExitApp is exactly what it avoids), so cleanup a body needs after an
;  uncaught error — a restored clipboard, a released modifier key — belongs
;  in try/finally or its own OnError handler, not in OnExit.
;
;  The two variables are read ONCE, at load, and then removed from this
;  process's environment: Run() hands the environment to every child, and a
;  long-lived one (a reloaded master, the Voice Kit window) would otherwise
;  carry this run's scope to a later key press of the same body.
VkModuleEnv() {
    static env := ""
    if !IsObject(env) {
        env := {script: EnvGet("VOICEKIT_MODULE_SCRIPT"), error: EnvGet("VOICEKIT_MODULE_ERROR")}
        if (env.script != "" || env.error != "") {
            EnvSet("VOICEKIT_MODULE_SCRIPT")
            EnvSet("VOICEKIT_MODULE_ERROR")
        }
    }
    return env
}
VkModuleEnv()       ; at load, before the script can Run() anything

VkModuleScoped() {
    want := VkModuleEnv().script
    return want != "" && VkLongPath(want) = VkLongPath(A_ScriptFullPath)
}

; Note the error for the engine (its LOCAL popup only) and arm the hook.
VkModuleErrorNote(line) {
    try {
        f := VkModuleEnv().error
        if (f != "") {
            h := FileOpen(f, "w", "UTF-8")
            h.Write(line)
            h.Close()
        }
    }
    VkModuleArm()
}

; Armed for good, never "unpended". Nothing in AutoHotkey says when an
; OnError chain is over, and both ways of guessing failed (2026-10-14): a
; one-shot timer ran INSIDE a later handler's own MsgBox (it pumps
; messages), cleared the flag, and AutoHotkey's dialog came up after all;
; holding the timer back with Thread "NoTimers" fixed that, but a handler
; returning -1 continues the thread, which then kept NoTimers — none of
; the body's own SetTimer callbacks ran again, and the flag stayed set
; anyway. Staying armed is safe because the hook only acts on AutoHotkey's
; OWN error dialog (hInstance 0, above), never on a MsgBox / InputBox /
; FileSelect / DirSelect the body shows later, and nothing reaches that
; dialog without an uncaught error — which arrives here first and is noted
; afresh (the notice describes the latest one).
VkModuleArm() {
    VkModulePending(true)
    VkModuleHook()
}

; An uncaught error has been noted in this process (see VkModuleArm).
VkModulePending(set := "") {
    static held := false
    if (set != "")
        held := set
    return held
}

; A WH_CBT hook on this thread, installed on the first scoped error.
VkModuleHook() {
    static hook := 0
    if !hook
        try hook := DllCall("SetWindowsHookExW", "Int", 5, "Ptr", CallbackCreate(VkModuleCbt, "F", 3),
            "Ptr", 0, "UInt", DllCall("GetCurrentThreadId", "UInt"), "Ptr")
    return hook
}

; HCBT_CREATEWND (3) of AutoHotkey's error dialog (a #32770 with hInstance
; 0) once an error is noted: end the body before the dialog exists. Any
; other #32770 — a dialog of the body's own — goes through (see above).
VkModuleCbt(nCode, wParam, lParam) {
    if (nCode = 3 && VkModulePending()) {
        cls := Buffer(64, 0)
        DllCall("GetClassNameW", "Ptr", wParam, "Ptr", cls, "Int", 32)
        if (StrGet(cls) = "#32770") {
            hInst := -1
            try hInst := NumGet(NumGet(lParam, 0, "Ptr"), A_PtrSize, "Ptr")   ; CREATESTRUCT.hInstance
            if (hInst = 0) {
                VkBodyErrorEnd()            ; a pressed body: status + timed notice
                DllCall("kernel32\ExitProcess", "UInt", 3)
            }
        }
    }
    return DllCall("CallNextHookEx", "Ptr", 0, "Int", nCode, "Ptr", wParam, "Ptr", lParam, "Ptr")
}

; ---- a body run by a key press (2026-10-14, Karbon File feedback) --------
;  The same uncaught error in a body a PRESS started used to leave
;  AutoHotkey's error dialog up — often behind the browser the body was
;  driving — with the process alive behind it, holding the body's mutex,
;  so BodySingleInstance quietly refused every later press: "it's hung".
;  Now such a body ends the way a module step's does (the same note +
;  WH_CBT hook above, exit 3, the body's own OnError handlers still
;  deciding first), and on the way out it publishes a final BodyStatus
;  line and starts lib\BodyErrorNotice.ahk: a separate tiny process that
;  shows an always-on-top notice which closes itself after 30 s, naming
;  the module, the error and its line, and saying a press retries. A
;  separate process because the body is in the middle of a CBT hook (a
;  window being created) and ends a moment later — no place for a modal.
;  The errors.log line is LogUncaughtError's, as before. Two things a
;  pressed body no longer gets: AutoHotkey's "Continue" on an error no
;  handler took (the body ends instead), and its OnExit callbacks when an
;  uncaught error ends it (ExitProcess — see the module-step notes above).
;
;  A body says it IS one by calling BodySingleInstance(base), which every
;  generated body does first thing — so every existing body gets this
;  without being regenerated. Left as they were: a workflow's module step
;  (VkModuleScoped: exit 3, no notice — the engine reports it) and a test
;  run (VkTestMode: TestShim reports it).
;
;  Tests redirect the notice: %VOICEKIT_BODY_NOTICE_OUT% names a file the
;  notice process writes its text to instead of showing it, and applies
;  only when %VOICEKIT_BODY_NOTICE_SCRIPT% names this script (scoped like
;  VkModuleScoped). Read once, in BodySingleInstance — before the body can
;  Run() anything — and then removed from this process's environment.

; The base this process runs as a body for, "" when it isn't one.
VkBodyBase(set := "") {
    static base := ""
    if (set != "")
        base := set
    return base
}

; The test redirect (see above): the notice's output file, or "".
VkBodyNoticeOut() {
    static out := ""
    static read := false
    if !read {
        read := true
        script := EnvGet("VOICEKIT_BODY_NOTICE_SCRIPT"), file := EnvGet("VOICEKIT_BODY_NOTICE_OUT")
        if (script != "" || file != "") {
            EnvSet("VOICEKIT_BODY_NOTICE_SCRIPT")
            EnvSet("VOICEKIT_BODY_NOTICE_OUT")
        }
        if (script != "" && VkLongPath(script) = VkLongPath(A_ScriptFullPath))
            out := file
    }
    return out
}

; The notice that VkBodyErrorEnd hands over, kept from the moment the error
; is noted (while a later handler may still take it) to the moment the
; body ends. "" = nothing to say.
VkBodyPendingNotice(set := "") {
    static held := ""
    if (set != "")
        held := set
    return held
}

; Note an uncaught error in a pressed body and arm the hook. Everything the
; notice needs is worked out HERE, in an ordinary OnError callback, so the
; hook itself only writes two small files and starts one process.
VkBodyErrorNote(err) {
    try VkBodyPendingNotice(VkBodyNoticeText(VkBodyBase(), err))
    VkModuleArm()
}

; Title line, then the message. The module is named by its bridge-map phrase
; and key when the map has them (what the user says / presses), else by its
; spaced-out base.
VkBodyNoticeText(base, err) {
    root := A_LineFile "\..\.."                ; lib\_Common.ahk -> repo root
    name := SpaceOut(base), key := ""
    try for e in BridgeMapEntries(root)
        if (e.file = "hotkeys\" base ".ahk") {
            name := e.phrase, key := e.combo
            break
        }
    msg := "unknown error", where := "", extra := ""
    try {
        if (err is Error) {
            msg := err.Message
            if (err.HasProp("File") && err.File != "") {
                SplitPath(err.File, &fname)
                where := "Line " err.Line " of " fname
            }
            if (err.HasProp("Extra") && err.Extra != "")
                extra := "Specifically: " Abbrev(String(err.Extra), 200)
        } else
            msg := String(err)
    }
    return "VoiceKit: " name " stopped`n"
        . "'" name "'" (key != "" ? " (" key ")" : "") " stopped because of an error, and has been closed.`n`n"
        . msg (extra != "" ? "`n" extra : "") (where != "" ? "`n" where : "") "`n`n"
        . "The error is also in logs\errors.log.`n"
        . "Press " (key != "" ? key : "the key") " again to try again.`n`n"
        . "(This message closes itself in 30 seconds.)"
}

; Called from the hook just before the body ends (a no-op outside a pressed
; body): the final status line, then the notice in its own process.
VkBodyErrorEnd() {
    base := VkBodyBase(), text := VkBodyPendingNotice()
    if (base = "" || text = "")
        return
    ; The LAST "Line N of <file>" line (VkBodyNoticeText puts it after the
    ; message, which could itself contain such a line). The file is named
    ; because an error inside an #Included library (UIA.ahk) carries THAT
    ; file's line number, not the body's.
    where := ""
    if RegExMatch(text, "s)^.*\nLine (\d+) of ([^\n]+)", &m)
        where := " at line " m[1] " of " m[2]
    BodyStatus(base, "Stopped by an error" where " - see logs\errors.log; press the key again to retry")
    SplitPath(A_LineFile, , &libDir)
    notice := libDir "\BodyErrorNotice.ahk"
    if !FileExist(notice)       ; never Run a missing script: that's a dialog too
        return
    f := A_Temp "\voicekit-body-error-" DllCall("GetCurrentProcessId", "UInt") "-" A_TickCount ".txt"
    try {
        h := FileOpen(f, "w", "UTF-8")
        h.Write(text)
        h.Close()
        out := VkBodyNoticeOut()
        Run('"' A_AhkPath '" "' notice '" "' f '"' (out != "" ? ' "' out '"' : ""))
    } catch
        try FileDelete(f)       ; the notice deletes it; without one, nobody would
}

; Top-level on purpose: it registers during the include, so every host —
; macros, bodies, the Studio, the master — gets the log line with no code
; of its own. (With VkModuleEnv() above, _Common.ahk's only auto-execute
; code.)
OnError(LogUncaughtError)

; Launch an .ahk through the AutoHotkey interpreter explicitly, instead
; of relying on the .ahk file association (which a machine migrated from
; an old PC may have pointed at VS Code / Notepad++ / Notepad). A_AhkPath
; is the exe running the current script — always the v2 interpreter here.
; pid (optional out-param) receives the started process's id; the watchdog
; uses it to wait for the launcher it started rather than restart over it.
RunAhk(ahkFile, &pid := 0) {
    Run('"' A_AhkPath '" "' ahkFile '"', , , &pid)
}

; Create a Start Menu / Startup shortcut that runs an .ahk through the
; interpreter (association-proof). Voice Access "open <name>" opens the
; .lnk, which runs the exe with the script as its quoted argument — so
; it works even if .ahk is associated with something else. Defaults the
; working dir to the script's own folder. `args` are appended after the
; script path (already-quoted by the caller if they contain spaces).
MakeAhkShortcut(linkFile, ahkFile, workingDir := "", args := "") {
    if (workingDir = "")
        workingDir := RegExReplace(ahkFile, "\\[^\\]+$")
    target := '"' ahkFile '"'
    if (args != "")
        target .= " " args
    FileCreateShortcut(A_AhkPath, linkFile, workingDir, target)
}

; Create/refresh a "loop <phrase>" Start Menu entry that runs the workflow
; <base> repeatedly via lib\LoopRunner.ahk. Voice: "open loop <phrase>".
; root is the VoiceKit root folder; base is the workflow file base
; (e.g. MorningTabs); phrase is its spoken/display form (e.g. Morning Tabs).
MakeLoopShortcut(root, base, phrase) {
    vmDir := VoiceMacrosDir()
    EnsureDir(vmDir)
    MakeAhkShortcut(vmDir "\loop " phrase ".lnk", root "\lib\LoopRunner.ahk", root, '"' base '"')
}

; ---- Voice Macros (the Start Menu folder Voice Access opens from) ----------
; testDir: self-tests only — VoiceMacrosDir(sandbox) points every shortcut
; helper (create, collision check, delete) at a %TEMP% folder for the rest
; of that process, so a test can never touch the user's real entries (the
; MCP side's _sandbox retargets voicekit_writer.VOICE_MACROS the same way).
VoiceMacrosDir(testDir := "") {
    static dir := ""
    if (testDir != "")
        dir := testDir
    return (dir != "") ? dir : A_Programs "\Voice Macros"
}

; A macro base's Start Menu entry name, which IS its spoken phrase: SpaceOut
; of the base, with the one exception that the home window is "Voice Kit"
; (say "open voice kit"). The names must stay byte-identical to what
; mcp\voicekit_writer creates and checks — both sides' phrase-collision
; checks look for these exact files.
VoiceShortcutName(base) {
    return (base = "VoiceKitHome") ? "Voice Kit" : SpaceOut(base)
}

; Self-heal one entry: create <disp>.lnk for `script` if it's missing.
; Returns the .lnk path.
EnsureVoiceShortcut(disp, script) {
    dir := VoiceMacrosDir()
    EnsureDir(dir)
    lnk := dir "\" disp ".lnk"
    if !FileExist(lnk)
        MakeAhkShortcut(lnk, script)
    return lnk
}

; A new macro's name must be free wherever its voice phrase lives: no
; macros\<base>.ahk yet, and no Start Menu entry already answering to the
; phrase. Returns the entry name — SpaceOut(base), the name Home's list, its
; Delete and a reinstall all reconstruct, so they never drift (phrases with
; digits, like "Plan 9", don't round-trip through SpaceOut otherwise) — or
; "" after saying why in a MsgBox owned by the calling dialog.
ClaimNewMacroName(root, base, ownerHwnd, title := "New Automation") {
    if FileExist(root "\macros\" base ".ahk") {
        MsgBox("An automation named '" base "' already exists. Pick another name.",
            title, "Icon! Owner" ownerHwnd)
        return ""
    }
    disp := SpaceOut(base)
    if FileExist(VoiceMacrosDir() "\" disp ".lnk") {
        MsgBox("The voice phrase `"open " disp "`" is already taken by another entry. Pick another name.",
            title, "Icon! Owner" ownerHwnd)
        return ""
    }
    return disp
}

; ============================================================
;  VoiceKit's own tools — the ONE AHK list. Home shows them as
;  tools (not deletable, nothing to edit); the Studio refuses to
;  save a workflow over one (a workflow stub would overwrite the
;  tool's own source). mcp\voicekit_writer._BUILTINS mirrors the
;  names, and test_builtin_tools_match_ahk runs this code to
;  compare the two.
; ============================================================
VkBuiltinTools() {
    static tools := 0
    if !tools {
        tools := Map()
        tools.CaseSense := false        ; "Ask AI" cleans to base AskAi; NTFS matches AskAI.ahk
        tools.Set("NewAutomation",  "create any new automation",
                  "WorkflowStudio", "record or edit step workflows",
                  "RecordMySteps",  "start recording a new workflow now",
                  "AskAI",          "ask the AI anything, hands-free",
                  "VoiceKitHome",   "this window",
                  "VoiceKitHelp",   "this window (older phrase)")
    }
    return tools
}

; Shipped tools that are delete-protected but stay EDITABLE — hand-written
; scripts someone may well need to fix in place (Split Pages is the case that
; prompted it). voicekit_writer._DELETE_PROTECTED_LOWER mirrors the union.
VkEditableTools() {
    return ["SplitPages", "SortFiles"]
}

; The Start Menu entry ("open split pages", "open sort files") of each
; editable tool, made ONCE per install. A fresh install already makes an
; entry for every macro, but an upgrade does not (its first-run marker is
; set), and a tool can't be started by voice before its entry exists. The
; mark [Shortcuts] <name>=1 in logs\settings.ini is written after the entry
; is made, so an entry the user deletes later stays deleted. A tool whose
; macro isn't there is skipped (and gets its entry once it is). VoiceKit.ahk
; calls this at every start.
ToolShortcutsOnce(root) {
    ini := root "\logs\settings.ini"
    for name in VkEditableTools() {
        file := root "\macros\" name ".ahk"
        if !FileExist(file)
            continue
        done := ""
        try done := IniRead(ini, "Shortcuts", name, "")
        if (done = "1")
            continue
        try {
            EnsureVoiceShortcut(VoiceShortcutName(name), file)
            EnsureDir(root "\logs")
            IniWrite("1", ini, "Shortcuts", name)
        }
    }
}

; True for anything in either list (caseless).
VkDeleteProtected(base) {
    if VkBuiltinTools().Has(base)
        return true
    for t in VkEditableTools()
        if (t = base)
            return true
    return false
}

; ============================================================
;  A macro's RESULT, for whoever ran it -- and test mode (2026-10-01)
;
;  A launched macro has no console, so FileAppend(x, "*") used to
;  crash it ("no stdout") and there was no standard way to hand a
;  value back to the MCP's run_automation. Now:
;
;    VkResult(value)   one record per call, in call order, to the
;        file named by %VOICEKIT_RESULT_FILE% -- run_automation sets it
;        for every run it waits on (wait_seconds > 0, and test=True) and
;        returns the values as its `result` list. Unset (a voice run, a
;        fire-and-forget run): does NOTHING and returns false, so a
;        macro calls it unconditionally. Returns true when recorded.
;        Each record is one line of JSON, so a value holding newlines
;        survives: text -> a string, Integer/Float -> a number (inf/nan
;        as text), Array -> a list, Map / plain {..} object -> an object
;        (keys as text), nested up to 20 levels. Anything else (a Func,
;        a Gui, a COM object...) throws a TypeError naming its type --
;        only while a result file is set, so a voice run can never fail
;        on a result call. A write blocked by another reader (AV, an
;        indexer) is retried for ~1 s, then throws: a result that
;        silently vanished would read as "the macro returned nothing".
;        A result file whose folder is gone (the run that asked for it
;        has ended) is a no-op too, never a throw.
;
;    VkTestMode()      true when %VOICEKIT_TEST% is "1" -- set by
;        run_automation(test=True), which also loads lib\TestShim.ahk
;        (MsgBox/TrayTip/InputBox/ToolTip logged, not shown). A macro
;        can skip a real side effect (sending the email, moving the
;        file) when it is being tested.
;
;    VkDryRun()        true when lib\DryRunShim.ahk is loaded -- by
;        run_automation(dry_run=True), which implies test mode too.
;        Keystrokes, clicks and UIA actions are already logged instead
;        of sent; what the shim can't intercept (Run, file writes,
;        clipboard writes, the script's own COM / DllCall) a script
;        skips itself when this is true. Scoped by construction: only
;        the process loaded with the shim has it, never a child.
;
;  Both act ONLY in the script the run launched: %VOICEKIT_RUN_SCRIPT%
;  holds its full path and must name A_ScriptFullPath (VkRunScoped).
;  AutoHotkey's Run() hands the environment to every child, so without
;  that a macro the tested macro started -- or a master reloaded from a
;  Home window a waited run opened, and every macro THAT launched later
;  -- reported into a run folder deleted when the run ended (VkResult
;  threw: an error dialog on a voice run), or believed it was under
;  test and skipped its real work (found in review, 2026-10-01).
; ============================================================

; Is this script running under run_automation(test=True) (or dry_run=True)?
; MsgBox / InputBox / TrayTip / ToolTip are logged, not shown, so a macro can
; skip a real side effect it would otherwise have (sending, moving a file).
; Returns true in the script a test or dry run launched, false otherwise
; (a voice run, or a child of the tested script).
VkTestMode() {
    return EnvGet("VOICEKIT_TEST") = "1" && VkRunScoped()
}

; Is this a dry run (run_automation(dry_run=True), lib\DryRunShim.ahk loaded)?
; Gate what the shim can't intercept -- a COM write, Run, a file write -- on
; it, and describe the skipped action in `what`: under the dry run it goes
; into the reply's actions as {fn: "VkDryRun", what: ...}, e.g.
;     if VkDryRun("Summary rows 33-42, 10 lines")
;         return                ; the plan is logged; nothing is written
;     sheet.Range("A33:F42").Value := rows
; Returns true under a dry run (after logging `what`, when it isn't ""),
; false in every other run, where it logs nothing.
;
; The shim's hook is looked up by name: undefined in every normal run, where
; the dynamic reference throws "Variable not found" (caught -- measured, no
; #Warn VarUnset warning). lib\UIA.ahk's UiaDryRun does the same lookup.
VkDryRun(what := "") {
    try {
        note := %"_VkDryRunNote"%
        if !(note is Func)
            return false
    } catch
        return false
    if !(IsObject(what) || what = "")
        try note("VkDryRun", Map("what", String(what)))
    return true
}

; Are the run variables for THIS script? (see above)
VkRunScoped() {
    want := EnvGet("VOICEKIT_RUN_SCRIPT")
    return want != "" && VkLongPath(want) = VkLongPath(A_ScriptFullPath)
}

; A path as a full long-name path, so a short (8.3) or relative spelling
; of the same file compares equal -- with =, which is caseless. (This PC's
; %TEMP% can be an 8.3 path: A_LoopFileFullPath expands it, A_LoopFilePath
; doesn't.)
; Returns the full long-form path; the part of a path that doesn't exist
; yet is kept as written (never "" for a non-empty p).
VkLongPath(p) {
    buf := Buffer(65536)
    if DllCall("GetFullPathNameW", "Str", p, "UInt", 32768, "Ptr", buf, "Ptr", 0, "UInt")
        p := StrGet(buf)
    if DllCall("GetLongPathNameW", "Str", p, "Ptr", buf, "UInt", 32768, "UInt")
        p := StrGet(buf)
    return p
}

; ---- a module's own Python (2026-10-14, Karbon File feedback) ------------
;  A module that needs a Python package (pypdf for a combined PDF) gets its
;  own virtual environment under <root>\tools\python\<env>\ — made by the
;  MCP, never VoiceKit's own mcp\.venv, and per machine (tools\ is
;  gitignored and never shipped). A body runs it as:
;      py := VkPythonExe("karbon")
;      if (py = "")
;          throw Error("The 'karbon' Python environment isn't set up on this PC.")
;      RunWait('"' py '" "' A_ScriptDir '\..\..\tools\combine.py" ...')
;  The name keeps only [\w\-.] (so it can't leave tools\python\), and a name
;  left empty or all dots, or longer than 64, is no environment — exactly
;  the names ensure_python_env refuses (_pyenv_name).
;  Returns the environment's python.exe (long-form path), or "" when it doesn't exist.
VkPythonExe(env, root := "") {
    env := RegExReplace(env, "[^\w\-.]")
    if (Trim(env, ".") = "" || StrLen(env) > 64)
        return ""
    if (root = "")
        root := A_LineFile "\..\.."            ; lib\_Common.ahk -> repo root
    exe := root "\tools\python\" env "\Scripts\python.exe"
    return FileExist(exe) && !InStr(FileExist(exe), "D") ? VkLongPath(exe) : ""
}

; Hand one value back to whoever ran this macro over the MCP: one record per
; call, in call order, in run_automation's `result` list. Text, a number, an
; Array, a Map or a plain {...} object (nested up to 20 levels); safe to call
; unconditionally -- outside such a run it does nothing.
; Returns true when the value was recorded, false when there is no run to
; record it for (a voice run, a script the run didn't launch, or a run whose
; folder is gone); throws a TypeError for a value it can't represent, and an
; Error when the result file stays locked for about a second.
VkResult(value) {
    path := EnvGet("VOICEKIT_RESULT_FILE")
    if (path = "" || !VkRunScoped())
        return false
    SplitPath(path, , &dir)
    if (dir = "" || !DirExist(dir))
        return false        ; the run that asked for it has ended and taken its folder
    line := VkResultJson(value) "`n"
    loop 20 {
        try {
            FileAppend(line, path, "UTF-8-RAW")
            return true
        }
        if !DirExist(dir)
            return false
        Sleep(50)
    }
    throw Error("VkResult couldn't write its result file (another program kept it locked): " path, -1)
}

; One value as JSON (see VkResult for what is accepted).
VkResultJson(v, depth := 0) {
    if (depth > 20)
        throw ValueError("VkResult: the value is nested more than 20 levels deep (does it contain itself?).", -1)
    if (v is Integer)
        return String(v)
    if (v is Float) {
        s := String(v)
        return RegExMatch(s, "i)^-?\d+(\.\d+)?(e[+-]?\d+)?$") ? s : VkResultStr(s)
    }
    if (v is String)
        return VkResultStr(v)
    acc := ""
    if (v is Array) {
        for x in v
            acc .= (A_Index > 1 ? "," : "") (IsSet(x) ? VkResultJson(x, depth + 1) : "null")
        return "[" acc "]"
    }
    if (v is Map) {
        for k, x in v
            acc .= (A_Index > 1 ? "," : "") VkResultStr(String(k)) ":" VkResultJson(x, depth + 1)
        return "{" acc "}"
    }
    if (Type(v) = "Object") {
        for k, x in v.OwnProps()
            acc .= (A_Index > 1 ? "," : "") VkResultStr(k) ":" VkResultJson(x, depth + 1)
        return "{" acc "}"
    }
    throw TypeError("VkResult takes text, a number, an Array, a Map or a plain {...} object -- not a "
        . Type(v) ".", -1)
}

VkResultStr(s) {
    s := StrReplace(s, "\", "\\")
    s := StrReplace(s, '"', '\"')
    s := StrReplace(s, "`r", "\r")
    s := StrReplace(s, "`n", "\n")
    s := StrReplace(s, "`t", "\t")
    while RegExMatch(s, "[\x01-\x1F]", &m)
        s := StrReplace(s, m[0], Format("\u{:04X}", Ord(m[0])))
    return '"' s '"'
}

; ---- progress, alerts and the final message (2026-12-23) --------------------
;  A macro run over the MCP had no way to say how far it had got, and a
;  MsgBox it showed either blocked the agent's wait (nobody at the PC saw
;  it) or, at the end of a hotkey body, held the body's mutex and its
;  #SingleInstance Ignore until somebody clicked it, so every later press
;  of the key was quietly ignored (field feedback: 278 s, and a dry run
;  refused meanwhile). Three helpers, right for every kind of run:
;
;    VkStatus(text)    "where am I now" -- in a body its BodyStatus line;
;        on an MCP launch the run folder's status.txt, which the reply reads.
;    VkAlert(text)     a box on a voice run; on an MCP run only a record
;        (alerts.txt) -- a box from any process mid-run takes the focus,
;        and the macro's next Send would land in it.
;    VkFinish(text)    the LAST message: the run ends at once and the box
;        is shown by lib\BodyErrorNotice.ahk in a process of its own, so
;        the key is free while it is up, and the next press closes it.
;
;  The run folder is the folder of %VOICEKIT_RESULT_FILE%, used only while
;  VkRunScoped() (the script the run launched) and only while it exists.
;  Files there: status.txt holds ONE line '<yyyyMMddHHmmss>|<text>' (UTF-8
;  with BOM, overwritten, CR/LF in the text turned into spaces -- the shape
;  of a body status file); alerts.txt holds one JSON object per line,
;  {"title":"..","text":".."} plus ',"final":true' for VkFinish (UTF-8
;  without BOM, appended, like result.txt).

; The run folder of an MCP launch of THIS script, or "" (see above).
VkRunDir() {
    path := EnvGet("VOICEKIT_RESULT_FILE")
    if (path = "" || !VkRunScoped())
        return ""
    SplitPath(path, , &dir)
    return (dir != "" && DirExist(dir)) ? dir : ""
}

; Append one alerts.txt record, retried for ~1 s like VkResult's write. A
; message is not data, so a failure is dropped, never thrown. True if written.
VkAlertRecord(dir, text, title, final := false) {
    line := '{"title":' VkResultStr(String(title)) ',"text":' VkResultStr(String(text))
        . (final ? ',"final":true' : "") "}`n"
    loop 20 {
        try {
            FileAppend(line, dir "\alerts.txt", "UTF-8-RAW")
            return true
        }
        if !DirExist(dir)
            return false
        Sleep(50)
    }
    return false
}

; Say where the run has got to ("Page 3 of 7"). In a hotkey body (after
; BodySingleInstance) it is the body's status line (BodyStatus); on a run
; started over the MCP it is also the run's status.txt, which run_automation's
; reply and read_job show; on a voice run of a launch macro it does nothing.
; Overwrites: the latest line is what counts. Never throws.
; Returns text, as given.
VkStatus(text) {
    try {
        if (VkBodyBase() != "")
            BodyStatus(VkBodyBase(), String(text))
        if ((dir := VkRunDir()) != "") {
            h := FileOpen(dir "\status.txt", "w", "UTF-8")
            h.Write(A_Now "|" StrReplace(StrReplace(Trim(String(text)), "`r", " "), "`n", " "))
            h.Close()
        }
    }
    return text
}

; A message the person should see, mid-run. On a voice run it is a MsgBox
; (title and options as MsgBox takes them). On a run started over the MCP it
; shows NOTHING and is recorded for the reply instead: a box from any process
; mid-run takes the focus, and the macro's next keystroke would land in it.
; Under run_automation(test=True) / dry_run=True it is a MsgBox, which the
; test shim logs as a dialog and answers with its default button. An MCP run
; answers that same default button (VkAlertButton), so a branch a test run
; took is the branch the real run takes: "Yes" for "YesNo", "No" for
; "YesNo Default2", "OK" for no options.
; Returns the button MsgBox returns ("OK", "Yes", ...), or on an MCP run the
; default button of the box options describe.
VkAlert(text, title := "", options := "") {
    if !VkTestMode() && (dir := VkRunDir()) != "" {
        VkAlertRecord(dir, text, title)
        return VkAlertButton(options)
    }
    return (title != "") ? MsgBox(text, title, options) : MsgBox(text, , options)
}

; The button pressing Enter answers on a MsgBox with these options: the
; DEFAULT button of its button set. The same rule, token for token, as
; lib\TestShim.ahk's _VkTestMsgBoxDefault (names, abbreviations and numbers
; all parse; Default2/3 or 256/512 pick the 2nd/3rd button; a DefaultN past
; the last button means the first) -- tests\common-selftest.ahk runs one
; table of options through both and compares.
VkAlertButton(options) {
    static sets := [["OK"], ["OK", "Cancel"], ["Abort", "Retry", "Ignore"],
        ["Yes", "No", "Cancel"], ["Yes", "No"], ["Retry", "Cancel"],
        ["Cancel", "TryAgain", "Continue"]]
    static names := Map("ok", 0, "okcancel", 1, "o/c", 1, "oc", 1,
        "abortretryignore", 2, "a/r/i", 2, "ari", 2,
        "yesnocancel", 3, "y/n/c", 3, "ync", 3,
        "yesno", 4, "y/n", 4, "yn", 4,
        "retrycancel", 5, "r/c", 5, "rc", 5,
        "canceltryagaincontinue", 6, "canceltrycontinue", 6, "c/t/c", 6, "ctc", 6)
    num := 0, btnSet := -1, defIdx := 0
    opt := ""
    try opt := String(options)
    for tok in StrSplit(RegExReplace(Trim(opt), "\s+", " "), " ") {
        low := StrLower(tok)
        if (low = "")
            continue
        if RegExMatch(low, "^(0x[0-9a-f]+|\d+)$")
            num |= Integer(low)
        else if names.Has(low)
            btnSet := names[low]
        else if RegExMatch(low, "^default(\d)$", &m)
            defIdx := Integer(m[1])
    }
    if (btnSet < 0)
        btnSet := num & 0xF
    if !defIdx
        defIdx := ((num >> 8) & 0xF) + 1
    buttons := (btnSet >= 0 && btnSet < sets.Length) ? sets[btnSet + 1] : sets[1]
    return (defIdx >= 1 && defIdx <= buttons.Length) ? buttons[defIdx] : buttons[1]
}

; End the run with a final message, freeing the key at once. Use it instead
; of a MsgBox as a body's (or macro's) last line: a MsgBox holds the body's
; mutex and #SingleInstance until it is clicked, so every press meanwhile is
; ignored. Here the process ends with exitCode straight away (ExitApp, so
; OnExit callbacks run -- one that returns true keeps it alive, as ExitApp
; always allows) and the box (options as MsgBox takes them, always on top)
; is shown by lib\BodyErrorNotice.ahk in a process of its own; the next
; press of the same body closes it. In a body the status line becomes the
; title ("Finished" without one), never the text. On an MCP run the text is
; also recorded for the reply. A workflow's module step shows nothing (the
; workflow reports); a test or dry run shows a logged MsgBox, then exits.
; text "" ends with no box at all. The end is immediate: ExitApp does not
; unwind, so a try/finally around the call never runs its finally (measured
; 2026-12-23) -- call VkFinish as the LAST statement, outside any try, and
; do cleanup (ExcelQuit, a lock, a temp file) before it or in an OnExit
; callback.
; Returns nothing: the script ends here.
VkFinish(text := "", title := "", options := "Iconi", exitCode := 0) {
    text := String(text), title := StrReplace(StrReplace(Trim(String(title)), "`r", " "), "`n", " ")
    if VkTestMode() {
        if (text != "")
            (title != "") ? MsgBox(text, title, options) : MsgBox(text, , options)
        ExitApp(exitCode)
    }
    if VkModuleScoped()
        ExitApp(exitCode)
    base := VkBodyBase()
    if (base != "")
        BodyStatusDone(base, title != "" ? title : "Finished")
    if (text != "") {
        if ((dir := VkRunDir()) != "")
            VkAlertRecord(dir, text, title, true)
        shown := title != "" ? title
            : SpaceOut(base != "" ? base : RegExReplace(A_ScriptName, "i)\.ahk$"))
        if !VkNoticeRun(shown, text, options, base)
            MsgBox(text, shown, options)    ; no notice script (an old install): the box holds the key
    }
    ExitApp(exitCode)
}

; Start lib\BodyErrorNotice.ahk with a title and a message:
;     <text file> <out file or ""> <options> <base or "">
; options lose any Owner (this process is about to end) and gain 262144
; (always on top). base names the pid file VkNoticeClose reads. The test
; redirect (VkBodyNoticeOut) applies as on the error path. True if started.
VkNoticeRun(title, text, options, base := "") {
    SplitPath(A_LineFile, , &libDir)
    notice := libDir "\BodyErrorNotice.ahk"
    if !FileExist(notice)            ; never Run a missing script: that's a dialog too
        return false
    opts := Trim(RegExReplace(String(options), "i)(^|\s)Owner\S*", " "))
    if !RegExMatch(opts, "(^|\s)262144(\s|$)")
        opts := Trim(opts " 262144")
    f := A_Temp "\voicekit-notice-" DllCall("GetCurrentProcessId", "UInt") "-" A_TickCount ".txt"
    try {
        h := FileOpen(f, "w", "UTF-8")
        h.Write(title "`n" text)
        h.Close()
        Run('"' A_AhkPath '" "' notice '" "' f '" "' VkBodyNoticeOut() '" "' opts '" "'
            . RegExReplace(base, "[^\w\-]") '"')
        return true
    } catch {
        try FileDelete(f)               ; the notice deletes it; without one, nobody would
        return false
    }
}

; The pid file a finish notice for base leaves while it is up: one line
; '<pid>|<title>' (UTF-8 with BOM), written by lib\BodyErrorNotice.ahk.
VkNoticePidFile(base) {
    return A_Temp "\voicekit-notice-" RegExReplace(base, "[^\w\-]") ".pid"
}

; Close the finish notice an earlier run of base left up (BodySingleInstance
; calls this once a new press holds the mutex, so the old box goes as the new
; run starts). Only a #32770 window with exactly the stored title, in a
; process that still runs this AutoHotkey (A_AhkPath), is closed -- a reused
; pid closes nothing. The pid file is consumed either way.
; Returns true when it closed a notice, false otherwise.
VkNoticeClose(base) {
    f := VkNoticePidFile(base)
    if !FileExist(f)
        return false
    txt := ""
    try txt := Trim(FileRead(f, "UTF-8"), " `t`r`n")
    try FileDelete(f)
    p := InStr(txt, "|"), pid := 0
    try pid := Integer(SubStr(txt, 1, p - 1))
    title := SubStr(txt, p + 1)
    if (!p || pid <= 0 || title = "" || !ProcessExist(pid))
        return false
    path := ""
    try path := ProcessGetPath(pid)
    if (path = "" || VkLongPath(path) != VkLongPath(A_AhkPath))
        return false
    closed := false
    try for hw in WinGetList("ahk_class #32770 ahk_pid " pid)
        if (WinGetTitle("ahk_id " hw) == title) {
            WinClose("ahk_id " hw)
            closed := true
        }
    return closed
}

; A fresh, empty folder for a test fixture, under %TEMP%\VoiceKit-fixtures,
; named <label>-<yyyyMMddHHmmss> with the label cut to [A-Za-z0-9_-] (40
; characters, "fixture" when nothing is left). Fixture folders there more
; than 3 days old are deleted first -- only folders named that way, never
; anything else. root is for VoiceKit's own self-test: it must be a folder
; whose last name is VoiceKit-fixtures (any case, e.g. <box>\VoiceKit-fixtures),
; so the pruning only ever runs in a folder that is the fixtures' own; any
; other root is refused before anything is created or deleted. Write the
; contents and dates yourself (FileAppend, FileSetTime) with neutral sample
; names (Smith, James, Zebra Holdings, Example Ltd), never a client's file.
; Returns the new folder's full long-form path (never an 8.3 short name), or
; "" when root is refused or the folder could not be created.
VkFixtureDir(label := "fixture", root := "") {
    try {
        if (root = "")
            root := A_Temp "\VoiceKit-fixtures"
        root := RTrim(String(root), "\/ ")
        if !RegExMatch(root, "i)(^|[\\/])VoiceKit-fixtures$")
            return ""
        EnsureDir(root)
        root := VkLongPath(root)
        if !RegExMatch(root, "i)\\VoiceKit-fixtures$")
            return ""
        old := []
        Loop Files root "\*", "D"
            if RegExMatch(A_LoopFileName, "^[\w\-]+-\d{14}(-\d+)?$")
                && DateDiff(A_Now, A_LoopFileTimeModified, "Seconds") > 3 * 86400
                old.Push(A_LoopFileFullPath)
        for d in old
            try DirDelete(d, true)
        clean := SubStr(RegExReplace(String(label), "[^\w\-]"), 1, 40)
        dir := root "\" (clean != "" ? clean : "fixture") "-" A_Now
        n := 1
        while FileExist(dir (n > 1 ? "-" n : ""))
            n += 1
        dir .= (n > 1 ? "-" n : "")
        DirCreate(dir)
        return VkLongPath(dir)
    }
    return ""
}

; ============================================================
;  Workflow Studio, seen from outside. It is #SingleInstance
;  Force, so launching it over an open session silently kills
;  that session, unsaved steps and all — and it HIDES its main
;  window while recording or testing, so a plain WinExist says
;  "not open" at exactly the moment a relaunch loses the most.
; ============================================================

; {hwnd, visible}: hwnd 0 = not running; visible false = busy (recording or
; testing). The caller's hidden-window setting is restored, not forced off.
StudioWindow() {
    prev := A_DetectHiddenWindows
    DetectHiddenWindows(true)
    hwnd := 0
    try hwnd := WinExist("Workflow Studio ahk_class AutoHotkeyGUI")
    DetectHiddenWindows(prev)
    return {hwnd: hwnd, visible: hwnd ? !!DllCall("IsWindowVisible", "ptr", hwnd) : false}
}

; Open the Studio without ever replacing a live one. arg (optional) is its
; command-line argument — a steps file to load, or /record. Returns:
;   "launched"   none was running; started with arg
;   "activated"  one is open and idle — brought to the front; arg NOT applied
;   "busy"       one is recording or testing (window hidden) — left alone;
;                busyMsg, when given, is shown in an always-on-top MsgBox
OpenStudioSafely(root, arg := "", busyMsg := "") {
    s := StudioWindow()
    if (s.hwnd && !s.visible) {
        if (busyMsg != "")
            MsgBox(busyMsg, "VoiceKit", "Icon! 262144")
        return "busy"
    }
    if s.hwnd {
        try WinActivate("ahk_id " s.hwnd)
        return "activated"
    }
    cmd := '"' A_AhkPath '" "' root '\macros\WorkflowStudio.ahk"'
    if (arg != "")
        cmd .= ' "' arg '"'
    Run(cmd)
    return "launched"
}

; The line every generated workflow stub (macros\<Base>.ahk) carries. The
; Studio's overwrite guard and DeleteWorkflowArtifacts look for it, so a
; hand-written macro is never clobbered. The full line, not just "Workflow
; Studio": several of VoiceKit's own tools merely MENTION the Studio, and
; the looser check let a workflow named "New Automation" overwrite that
; tool. voicekit_writer.STUDIO_MARKER is the same string.
IsWorkflowStub(file) {
    txt := ""
    try txt := FileRead(file, "UTF-8")
    return InStr(txt, "Generated by Workflow Studio") > 0
}

; True if a bare filename (no extension) is a reserved Windows device
; name. Writing "<name>.ahk" for these silently hits the device instead
; of creating a file, producing a broken automation with no error.
IsReservedName(name) {
    return name ~= "i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$"
}

; Rewrite a text file without the lines that contain `needle`.
; (Used to retire hotkey modules from _index.ahk / bridge-map.txt.)
; Left untouched when nothing matches — no churn on unrelated files.
; Caseless (InStr's default). True if any line went.
RemoveLinesContaining(file, needle) {
    if !FileExist(file)
        return false
    out := ""
    found := false
    Loop Parse FileRead(file, "UTF-8"), "`n", "`r" {
        if InStr(A_LoopField, needle) {
            found := true
            continue
        }
        out .= A_LoopField "`n"
    }
    if !found
        return false
    f := FileOpen(file, "w", "UTF-8")
    f.Write(RTrim(out, "`n") "`n")
    f.Close()
    return true
}

; Comment out every line of `file` that contains `needle` (lines already
; commented are left alone), tagging each with why. hotkeys\_index.ahk's
; own header documents ";" as the way to disable a module — this is that,
; done for the user when a module won't load.
CommentOutLinesContaining(file, needle, note := "") {
    if !FileExist(file)
        return false
    out := "", found := false
    Loop Parse FileRead(file, "UTF-8"), "`n", "`r" {
        line := A_LoopField
        if (InStr(line, needle) && SubStr(LTrim(line), 1, 1) != ";") {
            found := true
            ; No second ";" in the tag — the whole line is a comment now.
            ; (A space-preceded ";" inside a string starts a comment in AHK
            ;  v2 and would break this file; see SnipEncode for the same trap.)
            line := "; " line (note != "" ? "    " note : "")
        }
        out .= line "`n"
    }
    if !found
        return false
    f := FileOpen(file, "w", "UTF-8")
    f.Write(RTrim(out, "`n") "`n")
    f.Close()
    return true
}

; ============================================================
;  Reloading the master — the one chokepoint.
;
;  VoiceKit.ahk pulls hotkeys\_index.ahk in at COMPILE time, so a
;  single module that doesn't parse means the master never starts:
;  every hotkey AND every snippet dies with it, and it stays dead
;  until someone restarts it by hand. So: never reload into a
;  config that hasn't been load-checked first. A module that fails
;  is parked (its #Include commented out) and everything else
;  keeps working; a broken CORE file leaves the running master
;  alone entirely.
; ============================================================

; The command interpreter, even from a stripped environment. A_ComSpec is
; the ComSpec environment variable, and a process started with a scrubbed
; environment has none (errors.log, 2026-08-05: the launcher died at login
; because RunWait was handed an empty program) — and then no SystemRoot
; either, so that is no fallback. A_WinDir comes from GetWindowsDirectory,
; not the environment, so it survives.
; Returns the full path of cmd.exe (never "").
ComSpecPath() {
    return (A_ComSpec != "") ? A_ComSpec : A_WinDir "\System32\cmd.exe"
}

; Load-check a script. Returns {ok, text, timedOut} — text is the
; /ErrorStdOut output, whose first line names the file and line that failed.
;
; The output goes through a cmd.exe file redirect, not a pipe: AutoHotkey
; is a GUI-subsystem exe, so /ErrorStdOut only lands somewhere when a real
; stdout handle exists, and a WScript.Shell.Exec pipe does NOT qualify —
; it comes back empty, which would silently disable quarantining (an empty
; error text names no module to park). Measured, not assumed.
;
; Bounded, because /validate is NOT always dialog-free: a #Warn warning
; still pops its MsgBox under /validate /ErrorStdOut (measured — and with
; the Hide flag nobody can even see it), so an unbounded wait hung every
; reload, every preflight and the login launcher forever. After timeoutMs
; the whole tree (cmd + its AutoHotkey child) is killed and the check
; fails with timedOut=true and a note saying what blocked it.
;
; Warnings (2026-10-14, Karbon File feedback): AutoHotkey warns at load BY
; DEFAULT — an unassigned variable, a call to a function that doesn't exist
; yet (a half-finished edit) — and shows it as a dialog, so such a check
; used to hang its whole bound and then blame #Warn. lib\ValidateWarnings.ahk,
; passed with /include, routes the default warnings to stdout instead:
; measured, the check then ends in ~60 ms with exit 0 and the text
; '<file> (N) : ==> Warning: ...'. Any such warning FAILS the check (ok
; false, timedOut false) — it would be a dialog at every real run — and has
; the shape of a load error, so MasterPreflight parks the module it names.
; A file with its OWN #Warn line is checked as before (its author chose,
; and the line would win over the /include anyway). Python validate_ahk
; applies the same rule.
AhkValidate(file, timeoutMs := 20000) {
    outFile := A_Temp "\voicekit-validate-" DllCall("GetCurrentProcessId") "-" A_TickCount ".txt"
    try FileDelete(outFile)
    inc := AhkValidateWarnInclude(file)
    cmd := ComSpecPath() ' /c ""' A_AhkPath '" /ErrorStdOut=UTF-8'
        . (inc != "" ? ' /include "' inc '"' : "") ' /validate "' file '"'
        . ' > "' outFile '" 2>&1"'
    readOut() {
        t := ""
        try t := Trim(FileRead(outFile, "UTF-8"))
        try FileDelete(outFile)
        return t
    }
    pid := 0
    try Run(cmd, , "Hide", &pid)
    catch as e {
        readOut()
        return {ok: false, timedOut: false,
            text: "Couldn't run the load check for " file ": " e.Message}
    }
    ; SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION: a handle keeps the
    ; exit code readable after the process ends.
    h := DllCall("OpenProcess", "uint", 0x101000, "int", 0, "uint", pid, "ptr")
    deadline := A_TickCount + timeoutMs
    if !h {
        ; No handle (in practice: already gone before we could look), so no
        ; exit code either. Still bounded: wait out the same deadline by PID,
        ; then judge by the output — /ErrorStdOut writes text only on failure.
        while ProcessExist(pid) {
            if (A_TickCount >= deadline) {
                try RunWait('"' A_WinDir '\System32\taskkill.exe" /T /F /PID ' pid, , "Hide")
                readOut()
                return {ok: false, timedOut: true,
                    text: "The load check of " file " didn't finish within "
                    . Round(timeoutMs / 1000) " s, so it was stopped."}
            }
            Sleep(30)
        }
        t := readOut()
        return {ok: (t = ""), timedOut: false, text: t}   ; a warning is text too
    }
    timedOut := false
    while (DllCall("WaitForSingleObject", "ptr", h, "uint", 0, "uint") = 258) {   ; WAIT_TIMEOUT
        if (A_TickCount >= deadline) {
            timedOut := true
            break
        }
        Sleep(30)                       ; pumps messages, like RunWait did
    }
    if timedOut {
        ; /T takes the AutoHotkey child with the cmd.exe that started it.
        try RunWait('"' A_WinDir '\System32\taskkill.exe" /T /F /PID ' pid, , "Hide")
        DllCall("WaitForSingleObject", "ptr", h, "uint", 3000, "uint")
        DllCall("CloseHandle", "ptr", h)
        partial := readOut()
        return {ok: false, timedOut: true,
            text: "The load check of " file " didn't finish within " Round(timeoutMs / 1000)
            . " s, so it was stopped. Something in it is waiting on a dialog nobody can see"
            . " — almost always a #Warn warning, which pops a message box even during a"
            . " load check. Remove #Warn (or fix what it warns about) and try again."
            . (partial != "" ? "`n" partial : "")}
    }
    rc := 1
    DllCall("GetExitCodeProcess", "ptr", h, "uint*", &rc)
    DllCall("CloseHandle", "ptr", h)
    t := readOut()
    ; A warning exits 0 (re-measured 2026-10-14, 2.0.26: 84 ms, exit 0, the
    ; text on stdout) — its text is what fails it. That holds for a file
    ; with its OWN '#Warn ..., StdOut' too: it used to pass, and now fails
    ; on its warnings, exactly as Python validate_ahk does.
    return {ok: (rc = 0 && !InStr(t, "==> Warning:")), timedOut: false, text: t}
}

; lib\ValidateWarnings.ahk for AhkValidate's /include, or "" when the file
; being checked has its own #Warn line (same pattern as MasterWarnModules;
; Python _OWN_WARN_RE) or the include file is missing (an old install: the
; check then behaves as it did before it existed).
AhkValidateWarnInclude(file) {
    SplitPath(A_LineFile, , &libDir)
    inc := libDir "\ValidateWarnings.ahk"
    if !FileExist(inc)
        return ""
    txt := ""
    try txt := FileRead(file, "UTF-8")
    return RegExMatch(txt, "im)^[ \t]*#Warn\b") ? "" : inc
}

; The repo-relative module an AHK load error points at ("hotkeys\Foo.ahk"),
; or "" when the failure isn't in a module we're allowed to park. Error
; lines look like:  C:\...\hotkeys\Foo.ahk (12) : ==> Missing "}"
MasterErrorModule(errText) {
    if (errText = "")
        return ""
    if !RegExMatch(errText, "m)^\s*(\S.*?\.ahk) \(\d+\)", &m)
        return ""
    ; A module whose FILE is gone (deleted by hand, or a delete that missed
    ; its manifest line): AutoHotkey blames the file doing the including,
    ;   ...\hotkeys\_index.ahk (7) : ==> #Include file "...\hotkeys\Gone.ahk" cannot be opened.
    ; and the manifest can't park itself — so name the MISSING module, whose
    ; line in the manifest is what gets commented out. Only when the manifest
    ; is the includer: a missing file included from inside a module already
    ; blames that module, which is the right one to park.
    if RegExMatch(m[1], "i)\\hotkeys\\_index\.ahk$")
        return RegExMatch(errText, 'i)#Include file "[^"]*\\(hotkeys\\[^"\\]+\.ahk)" cannot be opened', &miss)
            ? miss[1] : ""
    ; Only hotkeys\ modules get parked. A broken lib\ or VoiceKit.ahk is
    ; ours to fix — disabling it would just break VoiceKit differently.
    return RegExMatch(m[1], "i)\\(hotkeys\\[^\\]+\.ahk)$", &rel) ? rel[1] : ""
}

; Active modules that carry a #Warn directive — the suspects when the
; master's load check times out (see AhkValidate: a #Warn warning is the
; one thing that turns /validate into a dialog nobody can see).
MasterWarnModules(root) {
    out := []
    for rel in IndexModules(root).active {
        txt := ""
        try txt := FileRead(root "\" rel, "UTF-8")
        if RegExMatch(txt, "im)^[ \t]*#Warn\b")
            out.Push(rel)
    }
    return out
}

; Make sure the master will load, parking broken modules until it does.
; Returns {ok, note}: ok=false means don't reload (the note explains why);
; a non-empty note with ok=true means it will load, but something was
; parked and the user should hear about it.
MasterPreflight(root, validateMs := 20000) {   ; validateMs: per-check bound (tests shorten it)
    master := root "\VoiceKit.ahk"
    index  := root "\hotkeys\_index.ahk"
    parked := []
    stamp  := FormatTime(A_Now, "yyyy-MM-dd")
    ; The live per-user files first: a fresh install has none (they are
    ; made from the shipped *.default files), and an upgrade may ship a
    ; hotkey the live manifest doesn't list yet. Every start path — the
    ; launcher, every reload, the MCP — comes through here.
    SeedUserFilesLogged(root)
    Loop 6 {                        ; one broken module can hide the next
        v := AhkValidate(master, validateMs)
        ; A timeout is USUALLY a #Warn dialog, but a slow login, an
        ; antivirus scan or disk contention can do it too — and parking
        ; (or refusing to start) on that would punish modules that load
        ; fine. So one retry at twice the bound before believing it.
        if v.timedOut
            v := AhkValidate(master, validateMs * 2)
        if v.ok
            return {ok: true, note: parked.Length ? MasterParkedNote(parked) : ""}
        if v.timedOut {
            ; No error text to read — a dialog blocked the check. The
            ; suspects are the modules carrying #Warn; park them all at once.
            hit := false
            for rel in MasterWarnModules(root) {
                if !CommentOutLinesContaining(index, "\" rel,
                        "quarantined " stamp " — its #Warn warning blocked the load check")
                    continue
                hit := true
                parked.Push(rel)
                Log(root, "quarantined | " rel " | #Warn blocked the load check")
            }
            if !hit
                return {ok: false, note: MasterBrokenNote(parked, v.text)}
            continue
        }
        rel := MasterErrorModule(v.text)
        why := (rel != "" && !FileExist(root "\" rel)) ? "this file is missing"
                                                       : "this file failed to load"
        if (rel = "" || !CommentOutLinesContaining(index, "\" rel,
                "quarantined " stamp " — " why))
            return {ok: false, note: MasterBrokenNote(parked, v.text)}
        parked.Push(rel)
        Log(root, "quarantined | " rel " | " StrReplace(StrReplace(v.text, "`r", " "), "`n", " "))
    }
    v := AhkValidate(master, validateMs)       ; six in a row — stop churning the manifest
    return v.ok ? {ok: true, note: MasterParkedNote(parked)}
                : {ok: false, note: MasterBrokenNote(parked, v.text)}
}

MasterParkedNote(parked) {
    list := ""
    for p in parked
        list .= "`n    • " p
    return "VoiceKit turned off " parked.Length " file" (parked.Length = 1 ? "" : "s")
        . " that wouldn't load, so everything else keeps working:" list
        . "`n`nFix the file and reload VoiceKit (Ctrl+Alt+Shift+R) — each one's line in "
        . "hotkeys\_index.ahk is commented out, ready to turn back on."
}

MasterBrokenNote(parked, errText) {
    note := "VoiceKit couldn't be reloaded: the files as they stand won't load, so the "
        . "copy that's already running was left alone."
    if parked.Length
        note .= "`n`n" MasterParkedNote(parked)
    return note (errText != "" ? "`n`n" errText : "")
}

; Reload the resident master so a new module / snippet goes live — after
; making sure it will actually load (a refused reload leaves the running
; master intact, which is the entire point). Speaks up if anything had to
; be parked or the reload was refused; returns that note ("" = all well).
; The message goes up BEFORE the relaunch on purpose: when the MASTER
; itself calls this (Ctrl+Alt+Shift+R), the new instance replaces this
; process the moment RunAhk returns, taking any dialog it owns with it.
; launched (optional out-param) is true when a replacement master was
; started — a master calling this from its own auto-execute section must
; then stop at once (see VoiceKit.ahk), not race its replacement.
;
; The status file gets [Master] reload_at = A_Now just before the relaunch
; (only when the file exists — never creating one), so a watchdog restart
; that follows a reload whose new master never came up says so. A reload
; that works writes no watchdog line: the old master heartbeats through the
; preflight (AhkValidate's wait pumps messages, so its timer runs) and the
; new one stamps a fresh heartbeat as it starts.
ReloadMasterNotify(root, &launched := false) {
    launched := false
    r := MasterPreflight(root)
    if (r.note != "")
        MsgBox(r.note, "VoiceKit", "Icon! 262144")   ; 262144 = always-on-top
    if r.ok {
        if FileExist(MasterStatusFile(root))
            try IniWrite(A_Now, MasterStatusFile(root), "Master", "reload_at")
        RunAhk(root "\VoiceKit.ahk")
        launched := true
    }
    return r.note
}

; Join an array into a delimited string.
; Returns the joined text, "" for an empty array.
JoinList(arr, sep := "|") {
    out := ""
    for v in arr
        out .= (out != "" ? sep : "") v
    return out
}

; The modules hotkeys\_index.ahk lists, split into the ones that load and
; the ones the preflight parked. Both are repo-relative ("hotkeys\Foo.ahk").
; mcp\voicekit_writer.index_modules mirrors this.
IndexModules(root) {
    active := [], parked := []
    idx := root "\hotkeys\_index.ahk"
    if FileExist(idx) {
        Loop Parse FileRead(idx, "UTF-8"), "`n", "`r" {
            line := Trim(A_LoopField)
            if !RegExMatch(line, "i)#Include\s+`"%A_ScriptDir%\\(hotkeys\\[^`"]+)`"", &m)
                continue
            (SubStr(line, 1, 1) = ";") ? parked.Push(m[1]) : active.Push(m[1])
        }
    }
    return {active: active, quarantined: parked}
}

; ============================================================
;  Per-user files: shipped defaults vs live copies (2026-09-30)
;
;  hotkeys\_index.ahk, bridge-map.txt and hotkeys\Snippets.ahk are
;  both what VoiceKit ships AND what every create/delete rewrites,
;  so tracking them in git kept personal wiring one `commit -a`
;  away from the remote, and an upgrade could not add a newly
;  shipped hotkey without overwriting the user's copy (the
;  RecordMySteps ^!+W companion never reached upgraded installs).
;  Now git tracks <name>.default.<ext>; the live files are
;  gitignored, never shipped, and made here on every start:
;   - a missing live file is created from its default (byte copy);
;   - a SHIPPED _index include / bridge-map line missing from the
;     live file is appended — never reordering or duplicating user
;     lines, and never resurrecting one the user commented out (a
;     commented copy counts as present). Keyed by the module FILE,
;     so a companion whose key the user changed is still "present".
;     Skipped when the module file doesn't exist (a removed
;     companion stays removed) or when its key is already taken by
;     another line (two ^!+<k> definitions would stop the master
;     loading).
;  Snippets.ahk is seeded only, never merged: a snippet deleted in
;  Home must stay deleted.
;  Mirrored by mcp\voicekit_writer.seed_user_files — keep in step.
; ============================================================
UserFilePairs() {
    return [["hotkeys\_index.ahk", "hotkeys\_index.default.ahk"],
            ["bridge-map.txt", "bridge-map.default.txt"],
            ["hotkeys\Snippets.ahk", "hotkeys\Snippets.default.ahk"]]
}

; Returns {created: [rel...], merged: [line...], indexChanged: bool}.
; Never throws — this runs before the master exists.
SeedUserFiles(root) {
    out := {created: [], merged: [], indexChanged: false}
    for pair in UserFilePairs() {
        live := root "\" pair[1], def := root "\" pair[2]
        if (FileExist(live) || !FileExist(def))
            continue
        try {
            SplitPath(live, , &dir)
            EnsureDir(dir)
            FileCopy(def, live)
            out.created.Push(pair[1])
            if (pair[1] = "hotkeys\_index.ahk")
                out.indexChanged := true
        }
    }
    try SeedMergeShipped(root, out)
    return out
}

; SeedUserFiles, with anything it did written to logs\created.log.
SeedUserFilesLogged(root) {
    s := SeedUserFiles(root)
    for rel in s.created
        try Log(root, "seeded | " rel " | created from its shipped default")
    for l in s.merged
        try Log(root, "seeded | shipped line added | " l)
    return s
}

; The repo-relative module an _index line includes ("hotkeys\X.ahk"),
; commented-out lines included; "" when the line is no #Include of one.
SeedIncludeRel(line) {
    return RegExMatch(line, "i)#Include\s+`"%A_ScriptDir%\\(hotkeys\\[^`"]+)`"", &m) ? m[1] : ""
}

; {combo, file} of a bridge-map record line (a leading ; is stripped, so a
; commented-out record still parses), or "" for headers/blank/short lines.
SeedMapRecord(line) {
    line := LTrim(line, "; `t")
    parts := StrSplit(line, "|")
    if (parts.Length < 3 || Trim(parts[1]) = "" || Trim(parts[3]) = "")
        return ""
    return {combo: Trim(parts[1]), file: Trim(parts[3])}
}

SeedMergeShipped(root, out) {
    idx := root "\hotkeys\_index.ahk", idxDef := root "\hotkeys\_index.default.ahk"
    bmap := root "\bridge-map.txt", bmapDef := root "\bridge-map.default.txt"
    readOr(f) {
        t := ""
        try t := FileRead(f, "UTF-8")
        return t
    }
    liveIdx := readOr(idx), liveMap := readOr(bmap)
    ; Shipped includes (active lines only) and shipped records, by file.
    shipInc := [], shipRec := Map()
    shipRec.CaseSense := false
    if FileExist(idxDef)
        Loop Parse readOr(idxDef), "`n", "`r" {
            if (SubStr(LTrim(A_LoopField), 1, 1) != ";" && (rel := SeedIncludeRel(A_LoopField)) != "")
                shipInc.Push({rel: rel, line: Trim(A_LoopField)})
        }
    if FileExist(bmapDef)
        Loop Parse readOr(bmapDef), "`n", "`r" {
            if (SubStr(LTrim(A_LoopField), 1, 1) != ";" && IsObject(r := SeedMapRecord(A_LoopField)))
                shipRec[r.file] := {combo: r.combo, line: Trim(A_LoopField)}
        }
    ; What the live files already hold (commented-out lines count).
    haveInc := Map(), haveRec := Map()
    haveInc.CaseSense := false, haveRec.CaseSense := false
    Loop Parse liveIdx, "`n", "`r"
        if ((rel := SeedIncludeRel(A_LoopField)) != "")
            haveInc[rel] := true
    Loop Parse liveMap, "`n", "`r"
        if IsObject(r := SeedMapRecord(A_LoopField))
            haveRec[r.file] := true
    free := Map()
    for k in BridgeFreeKeys(bmap)
        free[k] := true
    prefix := "Ctrl+Alt+Shift+"
    keyFree(combo) => (SubStr(combo, 1, StrLen(prefix)) = prefix)
        && free.Has(StrUpper(SubStr(combo, StrLen(prefix) + 1)))

    addIdx := [], addMap := []
    blocked := Map()
    blocked.CaseSense := false
    ; A shipped record is merged only when its key is free; if it isn't,
    ; its include is held back too (the module would bind a taken key).
    for file, rec in shipRec {
        if (haveRec.Has(file) || !FileExist(root "\" file))
            continue
        if !keyFree(rec.combo) {
            blocked[file] := true
            continue
        }
        addMap.Push(rec.line)
        free.Delete(StrUpper(SubStr(rec.combo, StrLen(prefix) + 1)))
    }
    for inc in shipInc {
        if (haveInc.Has(inc.rel) || blocked.Has(inc.rel) || !FileExist(root "\" inc.rel))
            continue
        addIdx.Push(inc.line)
    }
    if addIdx.Length && SeedAppendLines(idx, liveIdx, addIdx)
        out.indexChanged := true
    if addMap.Length
        SeedAppendLines(bmap, liveMap, addMap)
    for l in addIdx
        out.merged.Push(l)
    for l in addMap
        out.merged.Push(l)
}

; Append lines to a live file in its own line-ending style, after a
; separator if its last line is unterminated. True on success.
SeedAppendLines(file, current, lines) {
    eol := InStr(current, "`r`n") ? "`r`n" : "`n"
    txt := (current != "" && SubStr(current, -1) != "`n") ? eol : ""
    for l in lines
        txt .= l eol
    try {
        FileAppend(txt, file, "UTF-8")
        return true
    }
    return false
}

; ============================================================
;  Master status — logs\master-status.ini
;
;  A heartbeat the watchdog reads to tell "crashed" apart from
;  "reloaded" (#SingleInstance Force kills the old process on
;  every reload, so a vanished PID proves nothing on its own),
;  and the file mcp\voicekit_writer._health() reports from, so
;  every MCP response can say whether the layer is actually up.
; ============================================================

MasterStatusFile(root) {
    return root "\logs\master-status.ini"
}

; True when the watchdog had to start the master with every module
; parked after a crash loop.
SafeModeFlag(root) {
    return root "\logs\safe-mode.flag"
}

; Stamp a fresh run: pid, start time, generation, module counts.
MasterStatusInit(root) {
    EnsureDir(root "\logs")
    f := MasterStatusFile(root)
    gen := 0
    try gen := Integer(IniRead(f, "Master", "generation", "0"))
    mods := IndexModules(root)
    try {
        IniWrite(DllCall("GetCurrentProcessId"), f, "Master", "pid")
        IniWrite(A_Now, f, "Master", "started")
        IniWrite(A_Now, f, "Master", "heartbeat")
        IniWrite(gen + 1, f, "Master", "generation")
        IniWrite(mods.active.Length, f, "Master", "modules")
        IniWrite(JoinList(mods.quarantined), f, "Master", "quarantined")
        IniWrite(FileExist(SafeModeFlag(root)) ? 1 : 0, f, "Master", "safe_mode")
        IniWrite(0, f, "Master", "clean_exit")
    }
}

; Called on a timer — the only thing the watchdog actually watches.
MasterStatusBeat(root) {
    try IniWrite(A_Now, MasterStatusFile(root), "Master", "heartbeat")
}

; Record that this exit was deliberate, so the watchdog stands down
; instead of resurrecting a master the user just closed. Also clears the
; watchdog's restart tally: a deliberate stop means the user is in
; control, and stale stamps must not count toward a later crash loop.
MasterStatusCleanExit(root) {
    try {
        IniWrite(1, MasterStatusFile(root), "Master", "clean_exit")
        IniWrite("", MasterStatusFile(root), "Watchdog", "restarts")
        IniWrite("", MasterStatusFile(root), "Watchdog", "hold_until")
    }
}

; Start the watchdog unless it's already up (Watchdog.ahk is #SingleInstance
; Ignore, so re-running after a reload leaves the running one in place — it
; keeps its restart stamps on disk and watches whichever master heartbeats). It is
; the only thing that can recover a HARD crash — an access violation from
; a bad ComCall leaves no exception to catch and no dialog to dismiss.
StartWatchdog(root) {
    wd := root "\lib\Watchdog.ahk"
    if FileExist(wd)
        try RunAhk(wd)
}

; ---- Watchdog decisions ---------------------------------------------
; Pure (no I/O): lib\Watchdog.ahk gathers the facts, these decide, and
; tests\preflight-selftest.ahk drives every branch without a master or a
; watchdog process in sight. They live here, not in Watchdog.ahk, because
; that file starts its poll timer the moment it is included.

; One poll's verdict. f = {statusExists, tickNow, lastTick, pollMs,
; holdActive, heartbeatFresh, cleanExit}; tickNow/lastTick are A_TickCount
; readings (lastTick 0 = first poll). Returns:
;   "idle"       no status file — nothing has ever started
;   "resumed"    this poll timer was frozen far past its interval, i.e. the
;                machine slept. On wake the watchdog's 3 s timer and the
;                master's 5 s heartbeat both come due at once, and whichever
;                runs first wins — so every heartbeat looks hours stale for
;                a moment, and a healthy master used to get "restarted" after
;                most resumes (114 such lines in one errors.log, each lining
;                up with a Power-Troubleshooter resume event). The caller
;                holds for the grace period instead. GetTickCount keeps
;                counting through sleep, which is what makes the gap visible.
;   "hold"       a hold (post-restart grace, resume, back-off) is running
;   "alive"      heartbeat fresh
;   "standdown"  the master exited on purpose
;   "launching"  stale, but the watchdog's own last launch is still working
;                (f.launchWait, from WatchdogLaunchWait; optional, false when
;                absent): the launcher's preflight can outlast the 20 s grace
;                — a load check is bounded at 20 s and retried once at 40 s —
;                and restarting over it produced a second restart exactly
;                21 s after the first (four times in one errors.log)
;   "restart"    stale heartbeat, no clean exit — it died
WatchdogDecide(f) {
    if !f.statusExists
        return "idle"
    if (f.lastTick && f.tickNow - f.lastTick > 3 * f.pollMs)
        return "resumed"
    if f.holdActive
        return "hold"
    if f.heartbeatFresh
        return "alive"
    if f.cleanExit
        return "standdown"
    if (f.HasOwnProp("launchWait") && f.launchWait)
        return "launching"
    return "restart"
}

; Should the watchdog keep waiting for the launch it started last, instead
; of restarting over it? l = {pending (a launch is being tracked), running
; (its process is still up), ageS (seconds since it was started), exitCode
; (when it ended; "" unknown), endedAgeS (seconds since it ended; ""
; unknown), maxS (the most a launch is given), settleS (how long a launcher
; that ended with exit 0 — it started the master — is given for that master
; to write its first heartbeat)}. True = wait.
WatchdogLaunchWait(l) {
    if !l.pending
        return false
    if l.running
        return l.ageS < l.maxS
    return l.exitCode = 0 && l.endedAgeS != "" && l.endedAgeS < l.settleS
}

; What became of the watchdog's previous launch, for the line of the restart
; that follows it (same l as WatchdogLaunchWait, plus pid). "" when no
; launch was pending.
WatchdogLaunchNote(l) {
    if !l.pending
        return ""
    head := "the previous launch (pid " l.pid ", " WatchdogDuration(l.ageS) " ago) "
    if l.running
        return head "was still running after " WatchdogDuration(l.ageS) " - started again over it"
    switch l.exitCode {
        case "":
            how := "ended (exit code unknown)"
        case 0:
            how := "ended with exit 0 (it started the master)"
        case 1:
            how := "ended with exit 1 (VoiceKit couldn't start: its files don't load - its message says why)"
        default:
            how := "ended with exit code " l.exitCode
    }
    return head how ", and no heartbeat followed"
}

; Seconds from stamp to now (both yyyyMMddHHmmss), or "" when either is
; unreadable or stamp is in the future. An empty `now` is unreadable too
; (DateDiff would read "" as the time now: an uptime "to now" for a master
; with no heartbeat stamp).
WatchdogAgeS(now, stamp) {
    if (stamp = "" || now = "")
        return ""
    try {
        s := DateDiff(now, stamp, "Seconds")
        return s >= 0 ? s : ""
    }
    return ""
}

; Seconds as a short duration: "45 s", "12 min", "3 h 12 min", "2 d 4 h"
; ("?" for anything that isn't a number of seconds).
WatchdogDuration(s) {
    if !IsNumber(s) || s < 0
        return "?"
    s := Integer(s)
    if (s < 120)
        return s " s"
    m := s // 60
    if (m < 120)
        return m " min"
    h := m // 60, m := Mod(m, 60)
    if (h < 48)
        return h " h" (m ? " " m " min" : "")
    d := h // 24, h := Mod(h, 24)
    return d " d" (h ? " " h " h" : "")
}

; A master process's exit code in plain words ("" = unknown: the watchdog
; held no handle on it — it started after the master was gone, or never saw
; it alive; "running" = it has not ended, WatchdogHandleExitCode).
WatchdogExitCodeText(code) {
    if (code = "")
        return "exit code unknown (no handle on it was held: the watchdog started after it, or never saw it alive)"
    if (code = "running")
        return "exit code 259 = still running but not heartbeating: hung, or held by a dialog or a debugger"
    static readings := Map(
        259, "it ended with the code Windows also uses for 'still running'",
        0, "it ended normally but not by Exit: replaced by a new start that never came up",
        1, "ended from outside (Task Manager, taskkill) or by an exit with code 1",
        2, "AutoHotkey couldn't load or run the script",
        0xC0000005, "an access violation: a crash inside the process (a bad DllCall / ComCall or COM pointer)",
        0xC00000FD, "a stack overflow (runaway recursion)",
        0xC0000409, "Windows ended it (fail-fast / stack buffer overrun)",
        0xC0000374, "heap corruption",
        0xC000013A, "ended by Ctrl+C or a closed console",
        0xC0000142, "a DLL failed to start (often at logoff or shutdown)",
        0x40010004, "ended by a debugger or at logoff")
    if !IsInteger(code)
        return "exit code " code
    num := code >= 0x10000 ? Format("0x{:08X}", code) : String(code)
    return "exit code " num (readings.Has(code) ? " = " readings[code] : "")
}

; Why the master is being restarted, as far as it can be known. f = {now,
; heartbeat, started, reloadAt, lastErrorAt (yyyyMMddHHmmss stamps from
; logs\master-status.ini, "" = none), exitCode (from the watchdog's handle,
; "" = unknown, "running" = not ended), launchNote (WatchdogLaunchNote,
; "" = none)}. One line, the parts joined with "; ".
WatchdogRestartCause(f) {
    parts := []
    hb := WatchdogAgeS(f.now, f.heartbeat)
    parts.Push(hb = "" ? "no readable heartbeat" : "heartbeat " WatchdogDuration(hb) " old")
    up := WatchdogAgeS(f.heartbeat, f.started)
    if (up != "")
        parts.Push("up " WatchdogDuration(up) " before it went quiet")
    parts.Push(WatchdogExitCodeText(f.exitCode))
    rl := WatchdogAgeS(f.now, f.reloadAt)
    parts.Push(rl != "" && rl <= 600 ? "a reload was started " WatchdogDuration(rl) " before"
                                     : "no reload in the last 10 min")
    er := WatchdogAgeS(f.now, f.lastErrorAt)
    if (er != "")
        parts.Push("its last runtime error was " WatchdogDuration(er) " before")
    if (f.launchNote != "")
        parts.Push(f.launchNote)
    return JoinList(parts, "; ")
}

; Restart stamps (a comma-separated list of A_Now values) still inside the
; crash window as of `now`, oldest first. Unreadable and future stamps drop.
WatchdogStampsInWindow(raw, now, windowS) {
    out := []
    for t in StrSplit(raw, ",") {
        t := Trim(t)
        if (t = "")
            continue
        age := -1
        try age := DateDiff(now, t, "Seconds")
        catch
            continue
        if (age >= 0 && age <= windowS)
            out.Push(t)
    }
    return out
}

; The bookkeeping for one restart about to happen at `now`: the stamps to
; save (in-window ones plus this one), the count of early restarts to save
; (`early` is the saved one, "" or unreadable = 0; this restart adds 1) and
; whether that makes a crash loop: `limit` restarts inside the window, OR
; `limit` restarts in a row with no master between them that stayed up
; (WatchdogStableUp resets the saved count). The second rule is what catches
; a master that dies before -- or just after -- its first heartbeat: each
; cycle then also holds the launcher's preflight and the settle time
; (WatchdogLaunchWait), and with a slow preflight three cycles no longer fit
; inside the window, so the window alone restarted it forever.
WatchdogRestartPlan(raw, now, windowS, limit, early := "") {
    stamps := WatchdogStampsInWindow(raw, now, windowS)
    stamps.Push(now)
    n := 0
    try n := Integer(Trim(early))
    n := (n > 0 ? n : 0) + 1
    return {stamps: stamps, early: n, crashLoop: stamps.Length >= limit || n >= limit}
}

; Did the master the status file describes stay up long enough to count as
; having started properly? heartbeat and started are its yyyyMMddHHmmss
; stamps (logs\master-status.ini). True when its latest heartbeat is at least
; stableS after its start; false when either is missing or unreadable.
WatchdogStableUp(heartbeat, started, stableS) {
    up := WatchdogAgeS(heartbeat, started)
    return up != "" && up >= stableS
}

; The note a restart line carries once restarts come in a row with no master
; that stayed up between them ("" for the first such restart).
WatchdogEarlyNote(early, stableS) {
    return (IsInteger(early) && early >= 2)
        ? early " restarts in a row without a master that stayed up " WatchdogDuration(stableS) : ""
}

; A launch's start tick, moved forward by the time this poll timer spent
; frozen (the machine slept): a launch's age counts only time awake. tick,
; tickNow, lastTick are A_TickCount readings (lastTick 0 = first poll), and
; the frozen time is the gap past one poll interval.
WatchdogLaunchTick(tick, tickNow, lastTick, pollMs) {
    if (!lastTick || tickNow - lastTick <= pollMs)
        return tick
    return tick + (tickNow - lastTick - pollMs)
}

; The exit code a process handle reads, in the terms WatchdogExitCodeText
; takes: "running" while the process has not ended (WaitForSingleObject says
; so), else its exit code -- 259 included, which a process can exit with and
; which GetExitCodeProcess also returns for a running one -- or "" when it
; can't be read. h needs SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION.
WatchdogHandleExitCode(h) {
    if !h
        return ""
    rc := 0
    if !DllCall("GetExitCodeProcess", "ptr", h, "uint*", &rc)
        return ""
    if (rc = 259 && DllCall("WaitForSingleObject", "ptr", h, "uint", 0, "uint") = 258)   ; WAIT_TIMEOUT
        return "running"
    return rc
}

; The hold_until to save when asking for `seconds` of hold at `now`, given
; the one already saved (`existing`, "" = none). A hold only ever EXTENDS:
; a resume in the middle of the 10-minute crash-loop back-off must not cut
; it to the 20 s grace and relaunch a master that was still crash-looping
; (its restart stamps were cleared when the back-off began, so it would
; take three more crashes to back off again). An unreadable stamp is ignored.
WatchdogHoldUntil(existing, now, seconds) {
    target := DateAdd(now, seconds, "Seconds")
    if (existing != "") {
        later := false
        try later := DateDiff(existing, target, "Seconds") > 0
        if later
            return existing
    }
    return target
}

; ============================================================
;  Body status — logs\body-status-<Base>.txt
;
;  A hotkey body runs in its own process and can run for hours
;  (a queue of a few hundred items is a real case). Until now the
;  only way it could say where it had got to was its own ToolTip,
;  which nobody sees unless they're at the machine and which says
;  nothing once the run ends. So a body had no way to answer "is
;  it still going, and how far in?" — the same question the
;  master's heartbeat file answers for the layer itself.
;
;  Same shape as MasterStatusBeat, one file per body: overwrite a
;  single line, stamped, and let anyone read the latest. The home
;  window shows it on the module's row and list_automations
;  carries it, so the answer is one look or one MCP call away.
;
;  In a body:
;      #Include "%A_ScriptDir%\..\..\lib\_Common.ahk"
;      BodyStatus("MyModule", "3 / 766  —  Acme Holdings")
;      ...
;      BodyStatusDone("MyModule", "766 done")
;
;  Every call is try-wrapped: a status write must never be the
;  thing that stops the work it is reporting on.
;  (mcp\voicekit_writer.py body_status mirrors the read side.)
; ============================================================

; Where a body publishes. The base is sanitized rather than trusted: it
; usually comes from CleanPhrase, but a body may pass anything.
BodyStatusFile(base, root := "") {
    if (root = "")
        root := A_LineFile "\..\.."            ; lib\_Common.ahk -> repo root
    return root "\logs\body-status-" RegExReplace(base, "[^\w\-]") ".txt"
}

; Publish one line. Overwrites — this is "where am I now", not a log.
; (VkStatus(text) does the same in a body without repeating the base.)
; Returns text, as given (a failed write is ignored, never thrown).
BodyStatus(base, text, root := "") {
    try {
        f := BodyStatusFile(base, root)
        SplitPath(f, , &dir)
        EnsureDir(dir)
        h := FileOpen(f, "w", "UTF-8")
        h.Write(A_Now "|" StrReplace(StrReplace(Trim(text), "`r", " "), "`n", " "))
        h.Close()
    }
    return text
}

; The finishing line. Nothing special on disk — it exists so a body reads
; as saying it FINISHED, rather than leaving its last progress line up
; forever looking like a run that stalled.
; Returns text, as given.
BodyStatusDone(base, text := "Finished", root := "") {
    return BodyStatus(base, text, root)
}

; The latest published line. `age` is seconds since it was written — a
; body that died leaves a line that simply stops getting older.
; Returns {text, when, age} (when = yyyyMMddHHmmss), or "" if the body never
; published a line.
BodyStatusRead(base, root := "") {
    f := BodyStatusFile(base, root)
    if !FileExist(f)
        return ""
    txt := ""
    try txt := FileRead(f, "UTF-8")
    catch
        return ""
    txt := Trim(txt, " `t`r`n")
    if (txt = "")
        return ""
    p := InStr(txt, "|")
    when := p ? SubStr(txt, 1, p - 1) : ""
    text := p ? SubStr(txt, p + 1) : txt
    age := ""
    try age := DateDiff(A_Now, when, "Seconds")
    return {text: text, when: when, age: age}
}

BodyStatusClear(base, root := "") {
    try FileDelete(BodyStatusFile(base, root))
}

; ---- cooperative stop (2026-08-03) -------------------------------------
;  The status channel's other half: BodyStatus says where a body IS,
;  the stop flag says it should STOP. The MCP's stop_module drops
;  logs\body-stop-<Base>.flag and waits its grace period; a body that
;  checks BodyStopRequested() each loop pass gets to finish the item in
;  hand and exit cleanly instead of being force-killed mid-write.
;  Checking is opt-in — a body that never checks is force-killed after
;  the grace period, which is no worse than what happened before.

; Where a stop is requested. Mirrors BodyStatusFile: same root default,
; same sanitize — the two sides (this and voicekit_writer._body_stop_file)
; must derive the same name or a graceful stop can never happen.
BodyStopFile(base, root := "") {
    if (root = "")
        root := A_LineFile "\..\.."            ; lib\_Common.ahk -> repo root
    return root "\logs\body-stop-" RegExReplace(base, "[^\w\-]") ".flag"
}

; True once per request: the flag is CONSUMED on sight, so one request
; stops one run and a stale flag can't kill the next press.
;
; In a body a workflow's module step started (VkModuleScoped), a consumed
; request also leaves "<note file>.stopped" for the engine: the body then
; ends with ExitApp() — exit 0 — and the step must not read that as done.
; Returns true once per stop request (the flag is consumed), false when no
; stop is waiting.
BodyStopRequested(base, root := "") {
    f := BodyStopFile(base, root)
    if !FileExist(f)
        return false
    try FileDelete(f)
    if VkModuleScoped() && (note := VkModuleEnv().error) != ""
        try FileAppend("", note ".stopped")
    return true
}

; ---- one instance per body (2026-08-03) --------------------------------
;  #SingleInstance is not enough for a body: it compares hidden-window
;  titles, and a starting script only creates that window once it has
;  finished loading — so two launches inside that gap BOTH pass the
;  check. Measured while investigating a real duplicate-scraper report:
;  two no-gap launches of a "#SingleInstance Ignore" script both
;  survived, while the other suspects were cleared (replacing the file
;  mid-run and a message-blocked instance were both still detected).
;  A kernel mutex is claimed atomically, so the second process ALWAYS
;  sees it, however narrow the gap. Generated bodies call this first
;  thing; the handle is held for the life of the process on purpose.
;
;  It is also where a body says it IS one (2026-10-14): from here on an
;  uncaught error ends it with a timed notice instead of a dialog that
;  holds the mutex forever (VkBodyBase / VkBodyErrorNote, above).
;
;  And (2026-12-23) where a REAL run leaves its trace: a press or a workflow's
;  module step (never a test or dry run, never a draft body) closes the finish
;  notice an earlier run left up (VkNoticeClose, VkFinish) and writes the
;  last-run file (BodyLastRunFile), so the MCP can tell a body that has been
;  edited since it last ran for real.
;
; Call it first thing in a hotkey body (generated bodies do).
; Returns true when this process holds the body's mutex; when another run
; already holds it, ends this process quietly (ExitApp 0) instead of returning.
BodySingleInstance(base) {
    static hMutex := 0
    if hMutex                          ; this process already holds it
        return true
    name := BodyMutexName(base)
    hMutex := DllCall("CreateMutexW", "ptr", 0, "int", 0, "wstr", name, "ptr")
    if (A_LastError = 183) {           ; ERROR_ALREADY_EXISTS — another run won
        try DllCall("CloseHandle", "ptr", hMutex)
        ExitApp(0)                     ; mirror #SingleInstance Ignore: leave quietly
    }
    if !hMutex
        hMutex := 0                    ; CreateMutex failed outright — never let
    VkBodyBase(base)                   ;   the guard stop legitimate work
    VkBodyNoticeOut()                  ; read (and drop) the test redirect now
    if !VkTestMode() {
        try VkNoticeClose(base)
        if !(A_ScriptName ~= "i)\.draft\.ahk$")
            try {
                f := BodyLastRunFile(base)
                SplitPath(f, , &dir)
                EnsureDir(dir)
                h := FileOpen(f, "w", "UTF-8")
                h.Write(A_Now "|" FileGetTime(A_ScriptFullPath, "M") "|" (VkModuleScoped() ? "workflow" : "press"))
                h.Close()
            }
    }
    return true
}

; Where BodySingleInstance records a body's last REAL run (a press or a
; workflow's module step): one line '<when>|<body mtime>|<via>' -- both
; stamps yyyyMMddHHmmss (local time; the mtime as FileGetTime gives it),
; via = press | workflow -- UTF-8 with BOM, overwritten on each run. Same
; root default and sanitize as BodyStatusFile (voicekit_writer mirrors it).
BodyLastRunFile(base, root := "") {
    if (root = "")
        root := A_LineFile "\..\.."            ; lib\_Common.ahk -> repo root
    return root "\logs\body-lastrun-" RegExReplace(base, "[^\w\-]") ".txt"
}

; The mutex a running body holds (voicekit_writer._body_mutex_held builds
; the same name: AutoHotkey's \w is ASCII).
BodyMutexName(base) => "Local\VoiceKitBody_" RegExReplace(base, "[^\w\-]")

; Is a run of <base>'s body holding its mutex right now? ACCESS_DENIED (5)
; counts as held: the mutex exists but belongs to a process we may not open
; (an elevated body) — still running. Same rule as voicekit_writer
; _body_mutex_held.
BodyMutexHeld(base) {
    h := DllCall("OpenMutexW", "UInt", 0x00100000, "Int", 0, "WStr", BodyMutexName(base), "Ptr")  ; SYNCHRONIZE
    if h {
        DllCall("CloseHandle", "Ptr", h)
        return true
    }
    return A_LastError = 5
}

; ============================================================
;  Bridge keys (Ctrl+Alt+Shift+<key>) — shared by the scaffolder
;  and the home window so they draw from ONE pool.
; ============================================================

; The allocatable keys, iterated one CHARACTER at a time. E, N, R are
; VoiceKit's own hotkeys, X is Workflow Studio's stop-recording / loop-stop
; key, and H / I / C are its mark-hover, ask-for-input and collect keys while
; recording — all seven stay out.
;
; Punctuation comes AFTER the letters and digits so auto-allocation still
; hands out a letter first and the symbols stay available for someone who
; asks for one. Every symbol here was measured (2026-07-31) to satisfy all
; three requirements: a generated module using it LOADS, Hotkey() can
; register ^!+<k>, and a synthesized `Send "^!+<k>"` at SendLevel 1 actually
; fires it (Ctrl+Alt+Shift+[ must not arrive as "{"). Deliberately absent:
; `"` breaks the string literals the generators emit, backtick is AHK's
; escape character, `|` is bridge-map.txt's field delimiter, and Space /
; Enter register fine but a synthesized press never fires them.
; (mcp\voicekit_writer.py BRIDGE_POOL mirrors this string.)
BridgeKeyPool() {
    return "ABDFGJKLMOPQSTUVWYZ0123456789[];',./-=\"
}

; Pool keys bridge-map.txt doesn't already hold, in pool order. THE rule
; for "is this key taken" — voicekit_writer._used_bridge_keys applies the
; identical one (test_used_bridge_keys_match_ahk runs both on one tricky
; map), because two rules that disagreed handed a key out twice. A key is
; used when EITHER
;   - the raw text holds "Ctrl+Alt+Shift+<k>|" anywhere (caseless), or
;   - a line — commented-out lines too, leading ; and blanks stripped — has
;     a first "|" field that, trimmed, is "Ctrl+Alt+Shift+<k>" (so a
;     hand-padded "Ctrl+Alt+Shift+B | ..." counts).
; Commented lines count on purpose: a parked registration may be switched
; back on, and handing its key to something else would make them collide.
BridgeFreeKeys(mapFile) {
    text := FileExist(mapFile) ? FileRead(mapFile, "UTF-8") : ""
    prefix := "Ctrl+Alt+Shift+"
    used := Map()
    Loop Parse text, "`n", "`r" {
        line := LTrim(A_LoopField, "; `t")
        bar := InStr(line, "|")                 ; (StrSplit("") is an EMPTY array)
        first := Trim(bar ? SubStr(line, 1, bar - 1) : line, " `t")
        if (SubStr(first, 1, StrLen(prefix)) = prefix) {       ; = is caseless
            k := StrUpper(Trim(SubStr(first, StrLen(prefix) + 1), " `t"))
            if (StrLen(k) = 1)
                used[k] := true
        }
    }
    free := []
    Loop Parse BridgeKeyPool() {
        if !used.Has(A_LoopField) && !InStr(text, prefix A_LoopField "|")
            free.Push(A_LoopField)
    }
    return free
}

; Parse bridge-map.txt into an Array of {combo, key, phrase, file}
; (fields Trim'd; comments/blank/short lines skipped). The one AHK
; reader of the record format — voicekit_writer.get_bridge_map mirrors it.
BridgeMapEntries(root) {
    entries := []
    mapFile := root "\bridge-map.txt"
    if !FileExist(mapFile)
        return entries
    Loop Parse FileRead(mapFile, "UTF-8"), "`n", "`r" {
        if (A_LoopField = "" || SubStr(A_LoopField, 1, 1) = ";")
            continue
        parts := StrSplit(A_LoopField, "|")
        if (parts.Length < 3)
            continue
        combo := Trim(parts[1])
        entries.Push({combo: combo, key: SubStr(combo, StrLen("Ctrl+Alt+Shift+") + 1),
            phrase: Trim(parts[2]), file: Trim(parts[3])})
    }
    return entries
}

; Wire a module in: manifest line + bridge-map record. The one AHK
; writer of both formats — NewAutomation and the companion creator
; both come through here. relModule is repo-relative ("hotkeys\X.ahk").
BridgeRegisterModule(root, key, phrase, relModule) {
    FileAppend('`n#Include "%A_ScriptDir%\' relModule '"', root "\hotkeys\_index.ahk", "UTF-8")
    FileAppend("Ctrl+Alt+Shift+" key "|" phrase "|" relModule "|" FormatTime(A_Now, "yyyy-MM-dd") "`n",
        root "\bridge-map.txt", "UTF-8")
}

; ============================================================
;  Isolated hotkey modules.
;
;  VoiceKit is ONE process holding every always-on hotkey and
;  every snippet. Custom module code can end that process
;  outright — a bad ComCall offset, an unpinned COM vtable (see
;  lib\Acc.ahk) — with no exception to catch: every other hotkey
;  and every snippet dies with it. So custom code doesn't live in
;  the master any more. hotkeys\<Base>.ahk is a key binding that
;  launches hotkeys\bodies\<Base>.body.ahk in its OWN process; a
;  crash there ends one short-lived process and nothing else.
;
;  The no-code generators (Open Something / Type Text) stay
;  in-process: they emit a single Run() or SendText() line that
;  cannot crash, and a process launch would only add latency.
;
;  mcp\voicekit_writer.py mirrors this convention (BODY_SUBDIR,
;  _body_rel, _hotkey_launcher_content, _hotkey_body_content).
; ============================================================

; <base>'s body script, repo-relative. The one definition of the layout.
HotkeyBodyRel(base) {
    return "hotkeys\bodies\" base ".body.ahk"
}

HotkeyBodyFile(root, base) {
    return root "\" HotkeyBodyRel(base)
}

; The key binding that goes in hotkeys\ and gets #Included by the master.
; date ("yyyy-MM-dd", default today) is only ever passed by the generator
; parity check (mcp\_conformance\generators.ahk), which pins it.
HotkeyLauncherContent(phrase, base, key, date := "") {
    ; A_ScriptDir below resolves to VoiceKit.ahk's folder, not this file's —
    ; the module is #Included into the master, like the companion modules.
    return "#Requires AutoHotkey v2.0`n"
        . "; ============================================================`n"
        . ";  " phrase "   (created " VkDateStamp(date) ")`n"
        . ";  Loaded by VoiceKit.ahk — do not run this file directly.`n"
        . ";`n"
        . ";  Trigger key:  Ctrl+Alt+Shift+" key "`n"
        . ";`n"
        . ";  EDIT THE STEPS IN:  " HotkeyBodyRel(base) "`n"
        . ";  They run in their own process on purpose. VoiceKit is one`n"
        . ";  process holding every hotkey and every snippet, and code that`n"
        . ";  crashes hard would take the whole lot down with it. Out there,`n"
        . ";  a crash ends one short-lived process and nothing else.`n"
        . ";`n"
        . ";  To trigger it by voice (one-time setup, ~30 seconds):`n"
        . ';    1. Say: "show voice shortcuts"`n'
        . ";    2. Create new shortcut  ->  When I say:  " phrase "`n"
        . ";    3. Action: Press keys   ->  Ctrl + Alt + Shift + " key "`n"
        . ";  This pairing is recorded in bridge-map.txt.`n"
        . "; ============================================================`n`n"
        . "^!+" key ":: {`n"
        . '    body := A_ScriptDir "\' HotkeyBodyRel(base) '"`n'
        . "    if !FileExist(body) {`n"
        ; ``n, not `n: single-quoted strings still process backtick escapes in
        ; AHK v2, so a bare `n here would put a REAL newline in the generated
        ; file and leave that TrayTip string unterminated. The trailing `n IS
        ; meant to be a real newline — it ends this output line.
        . '        TrayTip("The steps for Ctrl+Alt+Shift+' key ' are missing:``n" body, "VoiceKit")`n'
        . "        return`n"
        . "    }`n"
        . "    q := Chr(34)                     `; association-proof: run via the interpreter`n"
        . "    Run(q A_AhkPath q ' ' q body q)`n"
        . "}`n"
}

; The body script itself. `body` is the user's code (blank = a placeholder
; that says where to type).
HotkeyBodyContent(phrase, base, key, body := "", date := "") {
    say := AhkStrEsc(phrase)
    if (Trim(body) = "")
        body := "`; ==== YOUR STEPS BELOW — replace the VkFinish line once it works ====`n"
            . 'VkFinish("' "'" say "'" ' is wired up! Now edit this file:``n" A_LineFile)'   ; ``n stays literal
    return "#Requires AutoHotkey v2.0`n"
        . "#SingleInstance Ignore`n"
        . "; ============================================================`n"
        . ';  Steps for "' say '"  —  Ctrl+Alt+Shift+' key "   (created "
        . VkDateStamp(date) ")`n"
        . ";`n"
        . ";  Runs in its own process, started by hotkeys\" base ".ahk every`n"
        . ";  time the key is pressed. A crash in here ends only this`n"
        . ";  process — VoiceKit, the other hotkeys and the snippets carry on.`n"
        . ";`n"
        . ";  #SingleInstance Ignore: pressing the key again while this is`n"
        . ";  still running is ignored rather than piling up processes.`n"
        . ";`n"
        . ";  Long job? Say where you are with BodyStatus — the Voice Kit`n"
        . ";  home window and the MCP listing both show the latest line, so`n"
        . ";  progress is visible without watching a ToolTip:`n"
        . ';    BodyStatus("' base '", "3 / 766  -  Acme Holdings")`n'
        . ';    BodyStatusDone("' base '", "766 done")`n'
        . ";`n"
        . ";  Long LOOP? Check the stop flag each pass - the stop_module`n"
        . ";  tool asks nicely (BodyStopRequested), waits, then force-kills:`n"
        . ';    if BodyStopRequested("' base '")`n'
        . ";        ExitApp()`n"
        . ";`n"
        . ';  Finished with a message? VkFinish("...") shows it and frees the`n'
        . ";  key at once - a MsgBox holds the key until it is clicked.`n"
        . "; ============================================================`n"
        . '#Include "%A_ScriptDir%\..\..\lib\_Common.ahk"' "`n"
        . "`n"
        . "; One instance per module: #SingleInstance can lose a startup race`n"
        . "; (two presses in quick succession); the kernel mutex below cannot.`n"
        . 'BodySingleInstance("' base '")' "`n"
        . "`n"
        . body "`n"
}

; An always-on NO-CODE module (New Automation's Open Something / Type Text
; choices): one Run() or SendText() line, kept in-process — it can't crash,
; and launching a process would only add latency. actionLine is already
; valid AHK (build its literal with AhkStrLit); actionDesc is the header's
; one-line description of it.
HotkeyInProcessContent(phrase, key, actionLine, actionDesc) {
    return "#Requires AutoHotkey v2.0`n"
        . "; ============================================================`n"
        . ";  " phrase "   (created " FormatTime(A_Now, "yyyy-MM-dd") ")`n"
        . ";  Loaded by VoiceKit.ahk — do not run this file directly.`n"
        . ";  Trigger key:  Ctrl+Alt+Shift+" key "`n"
        . ";  " actionDesc "`n"
        . ";`n"
        . ";  Voice pairing (one-time, ~30 sec):`n"
        . ';    1. Say: "show voice shortcuts"`n'
        . ";    2. Create new shortcut  ->  When I say:  " phrase "`n"
        . ";    3. Action: Press keys   ->  Ctrl + Alt + Shift + " key "`n"
        . ";  This pairing is recorded in bridge-map.txt.`n"
        . "; ============================================================`n`n"
        . "^!+" key ":: {`n"
        . "    " actionLine "`n"
        . "}`n"
}

; New Automation's no-code "Open Something" launch macro: a header plus one
; Run() line. Keep the ";  Opens:  <target>" header line — the home window
; parses it for the row's detail text. An existing path with a space gets
; embedded quotes (Run needs them). mcp\voicekit_writer._opens_content
; mirrors this byte for byte (test_generators_match_ahk runs both).
VkOpensMacroContent(phrase, target, date := "") {
    runArg := (InStr(target, " ") && FileExist(target)) ? '"' target '"' : target
    return "#Requires AutoHotkey v2.0`n"
        . "#SingleInstance Force`n"
        . "; ============================================================`n"
        . ";  " phrase "   (created " VkDateStamp(date) ")`n"
        . ';  Trigger by voice:  "open ' phrase '"`n'
        . ";  Opens:  " target "`n"
        . ";`n"
        . ";  Created by New Automation — no code needed. To add steps,`n"
        . ";  edit below (building blocks: templates\launch-template.ahk).`n"
        . "; ============================================================`n"
        . '#Include "%A_ScriptDir%\..\lib\_Common.ahk"`n'
        . "Run(" AhkStrLit(runArg) ")`n"
}

; The header date the generators stamp: date as given, else today.
VkDateStamp(date := "") {
    return (date != "") ? date : FormatTime(A_Now, "yyyy-MM-dd")
}

; Write a generated script and load-check it BEFORE anything wires it in
; (a module that doesn't parse would take every hotkey and snippet down on
; the next reload); on failure it is deleted again. Returns true, or false
; with err set — the load check's own text included, so the message can
; name the line that broke.
AhkWriteChecked(file, content, &err := "") {
    err := ""
    SplitPath(file, , &dir)
    EnsureDir(dir)
    try FileDelete(file)
    FileAppend(content, file, "UTF-8")
    v := AhkValidate(file)
    if v.ok
        return true
    try FileDelete(file)
    err := "The generated file failed its load check — nothing was changed."
        . (v.text != "" ? "`n`n" v.text : "")
    return false
}

; The same for a hotkeys\ module (rel is repo-relative, "hotkeys\X.ahk").
HotkeyWriteChecked(root, rel, content, &err := "") {
    return AhkWriteChecked(root "\" rel, content, &err)
}

; Write both halves of an isolated module and load-check the launcher BEFORE
; the caller wires anything in. Returns "" on success, else the error (and
; neither file is left behind).
HotkeyIsolatedCreate(root, base, phrase, key, body := "") {
    EnsureDir(root "\hotkeys\bodies")
    bodyFile := HotkeyBodyFile(root, base)
    try FileDelete(bodyFile)
    FileAppend(HotkeyBodyContent(phrase, base, key, body), bodyFile, "UTF-8")
    ; Only the LAUNCHER is load-checked: it's the half the master #Includes,
    ; so a parse error there would take every hotkey down on the next reload.
    ; The body is deliberately not gated — it runs in its own process, where a
    ; mistake costs that process and nothing else, and the user is usually
    ; about to edit it anyway.
    if !HotkeyWriteChecked(root, "hotkeys\" base ".ahk", HotkeyLauncherContent(phrase, base, key), &err) {
        try FileDelete(bodyFile)
        return err
    }
    return ""
}

; ============================================================
;  Companion hotkeys — "also press Ctrl+Alt+Shift+<key>" for any
;  voice automation, assigned from the Voice Kit home window (for
;  when voice isn't available). One generated module per
;  assignment: hotkeys\<Base>.hotkey.ahk — the .hotkey suffix is
;  the marker (scaffolded names come from CleanPhrase and can
;  never contain a dot). The module registers in _index.ahk and
;  bridge-map.txt like any other, so the key allocator and MCP
;  press_hotkey see it; listings fold it into its automation's
;  row instead of showing a second entry.
; ============================================================

; The convention's single source of truth: <base>'s companion module is
; hotkeys\<Base>.hotkey.ahk, repo-relative (the bridge-map FILE field).
; voicekit_writer.py COMPANION_SUFFIX mirrors the suffix.
HotkeyCompanionRel(base) {
    return "hotkeys\" base ".hotkey.ahk"
}

; Parent automation base for a bridge-map FILE field, or "" when the
; file isn't a companion module. The one recognizer.
HotkeyCompanionParent(relFile) {
    return RegExMatch(relFile, "i)^hotkeys\\(.+)\.hotkey\.ahk$", &m) ? m[1] : ""
}

; The companion module's full path for an automation base.
HotkeyCompanionFile(root, base) {
    return root "\" HotkeyCompanionRel(base)
}

; The key currently assigned to <base>, or "".
HotkeyCompanionKey(root, base) {
    rel := HotkeyCompanionRel(base)
    for e in BridgeMapEntries(root)
        if (e.file = rel)
            return e.key
    return ""
}

; The companion module's text. sayPhrase is the spoken phrase.
HotkeyCompanionContent(base, sayPhrase, key) {
    ; base/say come from our own generators, but hand-dropped macro
    ; files can be named anything — escape ` and " for the literals.
    say := AhkStrEsc(sayPhrase)
    return "#Requires AutoHotkey v2.0`n"
        . "; ============================================================`n"
        . ';  Hotkey for "' say '"   (created ' FormatTime(A_Now, "yyyy-MM-dd") ")`n"
        . ";  Loaded by VoiceKit.ahk — do not run this file directly.`n"
        . ";`n"
        . ";  Trigger key:  Ctrl+Alt+Shift+" key "`n"
        . ";  Runs:  macros\" base ".ahk — the same automation as saying`n"
        . ';  "' say '".`n'
        . ";`n"
        . ';  Companion hotkey, managed in Voice Kit (say "open voice kit",`n'
        . ";  select the automation, click Hotkey). No Voice Access pairing`n"
        . ";  needed — this key is for when you can't use your voice.`n"
        . "; ============================================================`n`n"
        . "^!+" key ":: {`n"
        . '    target := A_ScriptDir "\macros\' base '.ahk"`n'
        . "    if !FileExist(target) {`n"
        . '        TrayTip("The automation for Ctrl+Alt+Shift+' key ' is gone — remove its hotkey in Voice Kit.", "VoiceKit")`n'
        . "        return`n"
        . "    }`n"
        . "    q := Chr(34)                     `; association-proof: run via the interpreter`n"
        . "    Run(q A_AhkPath q ' ' q target q)`n"
        . "}`n"
}

; Give <base> the companion key `key` — replacing the one it has, if any —
; load-checked BEFORE anything is wired in (a module that fails to parse
; would take every hotkey and snippet down when the master reloads).
; Returns "" on success, else an error message, and then NOTHING changed:
; the new module is checked in a scratch file first, so an automation that
; already had a key never loses it to a replacement that won't load.
; The CALLER reloads the master. sayPhrase is the spoken phrase.
HotkeyCompanionCreate(root, base, sayPhrase, key) {
    content := HotkeyCompanionContent(base, sayPhrase, key)
    scratch := A_Temp "\vk-companion-check-" DllCall("GetCurrentProcessId") "-" A_TickCount ".ahk"
    ok := AhkWriteChecked(scratch, content, &err)   ; self-contained: loads the same anywhere
    try FileDelete(scratch)
    if !ok
        return err
    HotkeyCompanionRemove(root, base)                ; a replace retires the old key (no-op if none)
    modFile := HotkeyCompanionFile(root, base)
    try FileDelete(modFile)
    FileAppend(content, modFile, "UTF-8")            ; the exact bytes that just passed
    BridgeRegisterModule(root, key, sayPhrase, HotkeyCompanionRel(base))
    return ""
}

; Take a module out of the master: delete its file and its _index.ahk and
; bridge-map.txt lines (caselessly — NTFS names are). rel is repo-relative
; ("hotkeys\X.ahk"). True if there was anything to remove. The CALLER
; reloads the master so the key stops working now.
HotkeyModuleUnwire(root, rel) {
    f := root "\" rel
    had := FileExist(f) != ""
    try FileDelete(f)
    inIdx := RemoveLinesContaining(root "\hotkeys\_index.ahk", "\" rel)
    inMap := RemoveLinesContaining(root "\bridge-map.txt", "|" rel "|")
    return had || inIdx || inMap
}

; Remove <base>'s companion hotkey (module + _index + bridge-map lines).
; Returns true if there was one — the caller reloads the master so the
; key stops working now. No-op (and no file churn) when none exists.
HotkeyCompanionRemove(root, base) {
    if (!FileExist(HotkeyCompanionFile(root, base)) && HotkeyCompanionKey(root, base) = "")
        return false
    HotkeyModuleUnwire(root, HotkeyCompanionRel(base))
    return true
}

; Remove <base>'s companion and, when there was one, reload the master
; so the key stops working now — the delete flows' one-liner.
HotkeyCompanionRetire(root, base) {
    if HotkeyCompanionRemove(root, base)
        ReloadMasterNotify(root)
}

; ---- Deleting (Home's Delete and the Studio's; the MCP's delete_automation
; is the Python mirror and keeps the same artifact lists) -------------------

; The one-step-deep undo copies the MCP banks when a replace/update
; overwrites a module or a macro (voicekit_writer._module_backup_file /
; _macro_backup_file). A delete must take them too: left behind, a later
; automation given the same name would offer the deleted one's code as
; its "previous" version.
ModuleBackupFile(root, base) {
    return root "\logs\module-backups\" base ".prev.ahk"
}
MacroBackupFile(root, base) {
    return root "\logs\macro-backups\" base ".prev.ahk"
}

; The version folders beside those single files (the MCP's version store:
; logs\module-backups\<Base>\ and logs\macro-backups\<Base>\), and a module's
; draft body (hotkeys\bodies\<Base>.draft.ahk, tested before it goes live).
; voicekit_writer uses the same names.
ModuleBackupDir(root, base) {
    return root "\logs\module-backups\" base
}
MacroBackupDir(root, base) {
    return root "\logs\macro-backups\" base
}
HotkeyDraftFile(root, base) {
    return root "\hotkeys\bodies\" base ".draft.ahk"
}

; Delete one base's version folder -- only for a base that is a plain file
; name: an empty base would name the whole backups folder, and a '..' or a
; slash would reach outside it.
DeleteBackupDir(dir, base) {
    if (base = "" || Trim(base, ". ") = "" || RegExMatch(base, '[\\/:*?"<>|]'))
        return false
    if !DirExist(dir)
        return false
    try DirDelete(dir, true)
    return !DirExist(dir)
}

; Delete a hotkey module and everything it leaves behind: the key binding
; and its wiring, the isolated body and its draft, the undo backup and the
; version folder, its status line, last-run file and any pending stop flag —
; so a module later given the same name inherits nothing (a stale status
; line would show up as its progress). Refuses VoiceKit's own files in
; hotkeys\ — Snippets.ahk holds every snippet the user owns. True if it
; deleted. The CALLER reloads the master.
DeleteHotkeyModuleArtifacts(root, base) {
    if (base = "Snippets" || base = "_index")
        return false
    HotkeyModuleUnwire(root, "hotkeys\" base ".ahk")
    try FileDelete(HotkeyBodyFile(root, base))
    if (base != "")
        try FileDelete(HotkeyDraftFile(root, base))
    try FileDelete(ModuleBackupFile(root, base))
    DeleteBackupDir(ModuleBackupDir(root, base), base)
    BodyStatusClear(base, root)
    try FileDelete(BodyStopFile(base, root))
    try FileDelete(BodyLastRunFile(base, root))
    return true
}

; Delete a launch macro or an AI action (isAi: its prompts\ file too): the
; script, its Start Menu entry (disp = the entry name), the undo backup and
; the version folder, and any companion hotkey (reloading the master if there
; was one). Refuses VoiceKit's own tools. True if it deleted.
DeleteMacroArtifacts(root, base, disp, isAi := false) {
    if VkDeleteProtected(base)
        return false
    try FileDelete(root "\macros\" base ".ahk")
    if isAi
        try FileDelete(root "\prompts\" base ".prompt.txt")
    try FileDelete(VoiceMacrosDir() "\" disp ".lnk")
    try FileDelete(MacroBackupFile(root, base))
    DeleteBackupDir(MacroBackupDir(root, base), base)
    HotkeyCompanionRetire(root, base)
    return true
}

; Delete a saved workflow's artifacts, all of them: steps file, loop
; inputs sheet, generated stub (only when it IS a generated stub — see
; IsWorkflowStub — and never one of VoiceKit's own tools), the phrase
; and "loop <phrase>" Start Menu entries, and any companion hotkey
; (reloading the master if one existed). disp is the spoken/display
; phrase the .lnk files are named by. Home and Workflow Studio both
; delete through here. A tool's name keeps the tool's companion hotkey
; as well as its script: the companion is keyed by base, so retiring it
; here would take the TOOL's key (RecordMySteps ships ^!+W).
DeleteWorkflowArtifacts(root, base, disp) {
    try FileDelete(root "\workflows\" base ".steps.txt")
    try FileDelete(root "\workflows\" base ".inputs.csv")
    try FileDelete(root "\workflows\" base ".results.csv")   ; collect overflow (sheet was locked)
    ; Unsaved loop results (lib\WorkflowLoop.ahk's journal) — left behind they
    ; would be merged into the sheet of the NEXT workflow given this name.
    try {
        Loop Files root "\logs\loop-journal\" base ".*.jnl"
            if RegExMatch(A_LoopFileName, "^\Q" base "\E\.\d{14}-\d+\.jnl$")
                try FileDelete(A_LoopFileFullPath)
    }
    stub := root "\macros\" base ".ahk"
    ; A tool's name (only reachable from a workflow saved before the Studio
    ; refused them) keeps its script, its Start Menu entry AND its companion
    ; hotkey (below).
    tool := VkDeleteProtected(base)
    if (FileExist(stub) && !tool && IsWorkflowStub(stub))
        try FileDelete(stub)
    if !tool
        try FileDelete(VoiceMacrosDir() "\" disp ".lnk")
    try FileDelete(VoiceMacrosDir() "\loop " disp ".lnk")
    if !tool
        HotkeyCompanionRetire(root, base)
}
