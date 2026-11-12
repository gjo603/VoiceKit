#Requires AutoHotkey v2.0
; ============================================================
;  Workflow engine — loads and runs the .steps.txt files that
;  Workflow Studio creates (say "open workflow studio").
;
;  Steps file format: one step per line,
;      type|paramA|paramB|paramC
;  Params are percent-encoded (%, |, newlines) so any text
;  survives the pipe-delimited format. paramC of a click/hover
;  step is the recorded window-relative position: where to click
;  when the step has no name, and where inside the named element
;  (and which of several with that name) when it has one — never a
;  blind fallback for a name that can't be found (WfPointerStep).
;
;  The `ask` step (ask|<label>|<suggested answer>|) collects a
;  text input from the user: every ask in the workflow is asked
;  UP FRONT (one dialog per unique label, before step 1 runs),
;  and the answer is typed at the step's position like a `text`
;  step. Cancelling any dialog cancels the whole run quietly.
;
;  The `collect` step (collect|<label>|<element name>|) is the
;  mirror image: it GRABS a value at its position and saves it
;  under the label — with no element name it copies the current
;  selection (clipboard preserved), with one it reads that named
;  box's accessible value in the active window. Collected values
;  land in the workflow's sheet (<Base>.inputs.csv): a single run
;  appends a row (inputs used + values collected); a loop fed by
;  the sheet fills the collect columns of the row that ran.
;
;  Named values: every `ask` label, `collect` label and `set`
;  name can be reused anywhere later in the run by writing
;  {{Name}} — in typed text, key sequences, window criteria and
;  element names. `set|<name>|<value>|` names one outright and
;  may itself contain {{Name}} (so values compose, and
;  {{clipboard}} / {{date}} / {{time}} / {{datetime}} are there
;  as fallbacks). A name nothing defines is an INPUT of the
;  workflow (asked before step 1, a column of its sheet and of a
;  batch — WfValueInputNames), except in a keys step, a capture
;  command line or a renamefile/movefile's file, where it stays
;  literal and the Studio warns at save time (2026-11-10; until
;  then only a fill value's names were inputs). To TYPE double
;  braces, name the opening pair alone — set|Open|{{| — and write
;  {{Open}}x}}: substitution is one pass, so that types {{x}} and
;  asks for nothing ({{x}} in a Set value is an input like any).
;
;  {{selected_file}} / {{selected_files}} are the file(s) selected
;  in File Explorer when the run STARTED (one snapshot, taken
;  before any dialog or step can move focus — see wfSelection).
;  The singular is one path: with nothing selected the run refuses
;  to start, and with several files selected a plain run hands over
;  to the loop (WfSelectionHandOver), which asks once and then runs
;  it once per file — as "open loop <name>" does; the plural is
;  every path in double quotes, space-joined. In a COMMAND LINE (a capture step's command,
;  a run step's target) both always arrive correctly quoted, with or
;  without quotes written around them — see WfSubst. A workflow
;  launched with arguments (run_automation(args=...), a file dropped
;  on its shortcut) uses those instead of Explorer.
;
;  The `capture` step runs a command hidden and keeps what it
;  printed as a named value:
;      capture|<name>|<command line>|<timeout seconds, blank = 30>
;  stdout becomes {{name}}; stderr is kept apart (a warning can't
;  pollute the value) and a nonzero exit code stops the run. It is
;  the first step that EXECUTES something, so a shared workflow
;  deserves the trust you'd give a script — see WfCapture.
;
;  The `module` step runs an isolated hotkey module and WAITS for it:
;      module|<module phrase>|<seconds, blank = 60>|
;  Exit code 0 carries on; anything else (ExitApp(1), an uncaught
;  error, a timeout) stops the run. See WfModuleRun.
;
;  The `fill` step puts a value into an input box found by its
;  label, then reads it back:
;      fill|<window>|<label>[#N]|<value>
;  It clicks the box for real, refuses to type unless the keyboard
;  focus actually landed there, and fails if the box doesn't hold
;  the value afterwards — a failure reason never contains the value
;  (it may be client data). "Amount#2" is the 2nd input labelled
;  Amount; "##" is a literal "#". When every box shares one name, the
;  label can name the TEXT before the box instead:
;      after "Insurance"   /   after "Deductions" > "Insurance"#2
;  See WfFill and WfFillAfterFind.
;
;  The `waitfor` step waits for something to HAPPEN rather than
;  for a guessed number of milliseconds:
;      waitfor|<window>|<element or text>|<condType>[,<seconds>]
;  It shares its condition vocabulary with `if` (WfEvalCond), so
;  anything testable is waitable, and it fails with a message
;  naming what never happened instead of pressing on regardless.
;
;  Three steps work on FILES (2026-11-10) — see "File steps" below:
;      waitfile|<name>|<where>|<seconds, blank = 120>
;      renamefile|<file>|<new name>|
;      movefile|<file>|<to folder>|<blank or create>
;  waitfile waits for a NEW, finished file (a download) and keeps
;  its full path as {{name}}. <where> blank = the Downloads folder;
;  "*.pdf" = that pattern in Downloads; "C:\Scans" = any new file
;  there; "C:\Scans\*.pdf" = that pattern there. renamefile gives a
;  file a new NAME (its extension is always kept; {{file_name}} there
;  is its current name); movefile puts it in another folder ("create"
;  = make the folder when it is missing). Neither ever replaces a
;  file — a clash adds " (2)" — and when <file> is one {{Name}} that
;  value follows the file to its new place. Their reasons never hold
;  a resolved path or name; a dry run logs them and changes nothing.
;
;  Built-in values besides those above: {{downloads}}, {{documents}},
;  {{desktop}} (the user's real folders, no trailing backslash) and
;  {{date:FORMAT}} (YYYY YY MMMM MMM MM M DD D, any case — see
;  WfDateFormat; any other letter leaves it as written).
;
;  Finding things on screen: Acc (MSAA) FIRST, then UIA. Current
;  Chrome publishes no web page content over MSAA at all — only
;  its own toolbars and tabs — so anything that clicked or read
;  inside a page found nothing, saved workflows included. Both
;  trees are now searched, interleaved (see WfFindElement), which
;  leaves desktop apps behaving exactly as they did and stops
;  browsers being invisible. No steps file changes.
;
;  A `wait` step may be a RANGE — wait|600-1400 pauses a random
;  600-1400 ms — and element clicks land a few pixels off centre.
;  Both exist because a workflow looping against a website with
;  metronome timing and pixel-identical clicks is the easiest
;  pattern in the world to flag as a robot. Jitter is clamped
;  inside the element, so it can never miss; position-only clicks
;  stay exact (see WfClickJitter).
; ============================================================
#Include "%A_LineFile%\..\Acc.ahk"
#Include "%A_LineFile%\..\UIA.ahk"
#Include "%A_LineFile%\..\Clip.ahk"
#Include "%A_LineFile%\..\ExplorerSel.ahk"

; Optional abort hook: a host (the loop runner's Stop button) sets this to
; a callable returning true when the run should stop. The engine polls it
; between steps and inside its long waits (Wait steps, window waits, the
; settle pauses), so a stop cuts in mid-run instead of after the pass.
; An aborted run returns false QUIETLY — no failure popup, like cancel.
global wfRunAbortCheck := ""

; True when the host asked the current run to stop.
WfAborted() {
    global wfRunAbortCheck
    return IsObject(wfRunAbortCheck) && wfRunAbortCheck.Call()
}

; Sleep in slices so the abort hook can cut it short. False if aborted.
WfSleep(ms) {
    left := ms
    while (left > 0) {
        if WfAborted()
            return false
        chunk := Min(100, left)
        Sleep(chunk)
        left -= chunk
    }
    return !WfAborted()
}

; WinWait, sliced the same way. Returns the HWND, or 0 on timeout/abort.
WfWinWait(crit, timeoutSec) {
    deadline := A_TickCount + Round(timeoutSec * 1000)
    loop {
        if (hwnd := WinExist(crit))
            return hwnd
        if (WfAborted() || A_TickCount >= deadline)
            return 0
        Sleep(100)
    }
}

; ============================================================
;  Run log and run record — evidence that a run happened.
;
;  A run used to leave nothing behind but a modal popup: a batch
;  that died at step 7 looked exactly like one that worked, and
;  the reason string built for the popup was thrown away. Two
;  artifacts now, both under logs\ (user data, gitignored):
;
;    workflow-runs.log   one line per step, rolling, human-read
;    workflow-runs.ini   the LAST run of each workflow, machine-
;                        readable — the MCP add-on reports from it
;
;  Both are best-effort and fully wrapped: a logging failure must
;  never be the thing that stops an automation. The record is
;  written BEFORE the failure popup, so a caller that gave up
;  waiting can still find out what happened while the dialog is
;  still sitting there.
;
;  Steps are logged AS WRITTEN, not with {{Name}} values filled
;  in — the placeholder is the diagnostic part, and an ask answer
;  (which may be a password) has no business on disk.
; ============================================================
global wfRunName := ""          ; what to call the current run — the workflow's file base
global wfRunQuiet := false      ; headless caller: record failures, don't pop a modal
global wfRun := Map()           ; the current run's record (written to the ini)
global wfTrayOff := false       ; self-tests: swallow tray notifications (see WfTray)
global wfTrayLast := ""         ; the last notification's text, shown or not
global wfRunSecrets := []       ; this run's secret input values, longest first, while
                                ; RunWorkflowSteps runs (see WfHideSecrets), else empty

; Every engine/loop tray notification goes through here. Self-tests set
; wfTrayOff: Windows keeps a toast on screen for as long as the user is idle
; and hands it the FOREGROUND when a window closes, after which no background
; process can activate anything — one test's toast failed the next suite's
; every activation (measured on an unattended run). Hiding the tray icon does
; NOT pull a toast on Windows 11 (measured too), so the only fix is not to
; raise one. wfTrayLast keeps the text either way, so a test can still check
; what would have been said.
WfTray(text, title, icon := "") {
    global wfTrayOff, wfTrayLast
    text := WfHideSecrets(text)
    wfTrayLast := text
    if !wfTrayOff
        TrayTip(text, title, icon)
}

; Where the two artifacts live. Self-tests point wfLogFolder at a temp folder
; so running the suite never writes into the user's real run history. (Named
; wfLogFolder, not wfLogDir: functions and variables share one case-insensitive
; namespace, so a `wfLogDir` variable would collide with `WfLogDir()`.)
global wfLogFolder := ""

WfLogDir() {
    global wfLogFolder
    return wfLogFolder != "" ? wfLogFolder : A_LineFile "\..\..\logs"
}
WfLogFile()    => WfLogDir() "\workflow-runs.log"
WfRecordFile() => WfLogDir() "\workflow-runs.ini"
WfLogCap()     => 1048576       ; 1 MB, then the oldest half goes

; Collapse anything to one line — a log line and an ini value are both
; single-line formats, and a step description or error may not be.
WfOneLine(s, maxLen := 300) {
    s := Trim(RegExReplace(s, "\s+", " "))
    return StrLen(s) > maxLen ? SubStr(s, 1, maxLen) "..." : s
}

; Append one timestamped line to the rolling log. Never throws. A secret
; input's value never reaches it (WfHideSecrets).
WfLog(text) {
    global wfRunName
    try {
        text := WfHideSecrets(text)
        path := WfLogFile()
        SplitPath(path, , &dir)
        if !DirExist(dir)
            DirCreate(dir)
        if (FileExist(path) && FileGetSize(path) > WfLogCap())
            WfLogTrim(path)
        FileAppend(FormatTime(A_Now, "yyyy-MM-dd HH:mm:ss") "  "
            . (wfRunName != "" ? wfRunName : "(unnamed)") "  " text "`n", path, "UTF-8")
    }
}

; Drop the oldest half when the log passes its cap, cutting at a line
; boundary so the file never starts mid-sentence. Written to a temp file
; and moved over the log (like _Common.ahk FileReplaceText — the engine keeps
; its own copy, it includes no _Common), so a kill mid-trim can't empty it;
; a refused move leaves the log as it was.
WfLogTrim(path) {
    tmp := path ".tmp-" DllCall("GetCurrentProcessId", "uint")
    try {
        txt := FileRead(path, "UTF-8")
        cut := InStr(txt, "`n", , StrLen(txt) // 2)
        try FileDelete(tmp)
        FileAppend(cut ? SubStr(txt, cut + 1) : "", tmp, "UTF-8")
        FileMove(tmp, path, 1)
        return
    }
    try FileDelete(tmp)
}

; The workflow's file base ("MorningTabs"), which names it in both artifacts.
WfRunNameFromFile(stepsFile) {
    SplitPath(stepsFile, &fname)
    return RegExReplace(fname, "i)\.steps\.txt$")
}

; The voice phrase for a workflow base ("MorningTabs" -> "Morning Tabs"),
; the way its Start Menu shortcut is named. SpaceOut lives in _Common.ahk,
; which a workflow stub includes; without it the base itself is the best
; there is.
WfRunPhrase(base) {
    try return WfCommonFn("SpaceOut")(base)
    return base
}

; Start a fresh record. Called at the top of every run (so every pass of a
; loop gets its own — the loop adds the pass counts at the end).
WfRunBegin(n) {
    global wfRun
    wfRun := Map("started", A_Now, "started_text", FormatTime(A_Now, "yyyy-MM-dd HH:mm:ss")
        , "steps_total", n, "outcome", "running", "failed_step", 0, "step", "", "reason", "")
    WfLog("---- run started: " n " step" (n = 1 ? "" : "s"))
}

; Stamp, log and persist the finished run. Returns true only for "ok", so
; callers can `return WfRunFinish(...)`.
WfRunFinish(outcome) {
    global wfRun
    if !wfRun.Count
        WfRunBegin(0)
    wfRun["outcome"] := outcome
    wfRun["ended"] := A_Now
    WfLog("---- run " outcome (wfRun["reason"] != "" ? ": " wfRun["reason"] : ""))
    WfRunRecordWrite()
    return outcome = "ok"
}

; The outcome of the current/last run ("" when nothing has run yet).
WfRunOutcome() {
    global wfRun
    return (wfRun.Count && wfRun.Has("outcome")) ? wfRun["outcome"] : ""
}

; Add fields to the record after the fact — the loop's pass counts, which
; only it knows. Re-persists, so the file always holds the whole story.
WfRunRecordUpdate(fields) {
    global wfRun
    if !wfRun.Count
        WfRunBegin(0)
    for k, v in fields
        wfRun[k] := v
    WfRunRecordWrite()
}

; Persist the record under a section named for the workflow. NOTE IniWrite
; creates the file as UTF-16LE with a BOM — anything reading it outside AHK
; must sniff that (the Python side already does, for master-status.ini).
;
; The WHOLE section is written in one call (IniWrite's section form replaces
; it wholesale). It used to be one IniWrite per key, which never removed
; anything: a loop's passes_done / loop_started outlived it, and a later
; plain run of the same workflow was reported with the old loop's start time
; and pass counts. wfRun always holds the complete record (WfRunBegin
; replaces it, WfRunRecordUpdate merges into it), so replacing is safe — and
; a reader now sees one consistent snapshot instead of a half-written mix.
WfRunRecordWrite() {
    global wfRun, wfRunName
    try {
        path := WfRecordFile()
        SplitPath(path, , &dir)
        if !DirExist(dir)
            DirCreate(dir)
        sect := wfRunName != "" ? wfRunName : "Unnamed"
        pairs := ""
        for k, v in wfRun
            pairs .= (pairs = "" ? "" : "`n") k "=" WfOneLine(v)
        IniWrite(pairs, path, sect)
    }
}

; One place a step failure is recorded, logged and reported — every failing
; step in the engine funnels through here. Returns false, so a caller can
; `return WfRunFail(...)`.
;
; In quiet mode (a headless batch) the modal popup becomes a TrayTip: nobody
; may be at the machine, and a modal dialog holds the process open, which is
; exactly why every batch used to exit 0 and report "finished cleanly".
;
; detail: extra text for the LOCAL popup only (a capture step's stderr tail) —
; never recorded, logged or shown in the quiet-mode tray note, because the
; record travels (MCP responses) and detail may carry client data.
;
; The RECORD and the LOG get the reason with every filled-in value put back
; as written (WfUnsubst): "Window not found: {{Client}} - Excel", never the
; client's name — the record travels (run_automation / read_log -> MCP -> a
; cloud model). The local popup and tray note still show what was tried.
;
; asBuilt: the reason holds ONLY fixed wording and as-written step text (the
; file steps build theirs that way), so it is recorded exactly as given.
; WfUnsubst would put a value back wherever its text appears, and a value
; that is a common word ("file") would rewrite "The file to rename isn't
; there." into "The {{Name}} to rename..." — nothing leaks, but the record
; would no longer say what happened.
;
; Under a test run (lib\TestShim.ahk loaded — run_automation(test=True) or
; dry_run=True) the popup is not shown but WRITTEN to the test log, which
; travels to the MCP caller as `dialogs` — so then it says only what the
; record says: the record-safe reason and the step AS WRITTEN, no `detail`
; (resolved folders, a capture's stderr tail, a fill's typed-vs-held) and no
; "with values filled in" (2026-11-10). Same for the quiet tray note, which
; the shim logs too. The shim is found by name, inert in a normal run.
WfRunFail(i, n, s, sr, reason, detail := "", asBuilt := false) {
    global wfRun, wfRunQuiet, wfRunSecrets
    recReason := asBuilt ? reason : WfUnsubst(reason, s, sr)
    ; A secret input's value (a password) is shown nowhere, not even in the
    ; local popup: "(hidden)" stands in for it in every text below (the
    ; record's reason has its values put back as written already; this
    ; catches one WfUnsubst could not place).
    shown := WfStepDesc(s, sr)
    if wfRunSecrets.Length {
        reason := WfHideSecrets(reason), detail := WfHideSecrets(detail)
        shown := WfHideSecrets(shown), recReason := WfHideSecrets(recReason)
    }
    wfRun["failed_step"] := i
    wfRun["steps_total"] := n
    wfRun["step"] := WfOneLine(WfDesc(s))
    wfRun["reason"] := WfOneLine(recReason)
    WfLog("FAILED at step " i "/" n ": " WfOneLine(recReason))
    WfRunFinish("failed")            ; record first — the popup below blocks
    if WfTestShimLoaded()
        reason := recReason, detail := "", shown := WfDesc(s)
    if wfRunQuiet
        WfTray("Stopped at step " i " of " n ".`n" WfOneLine(reason, 120), "VoiceKit workflow", "Icon!")
    else
        MsgBox("Workflow stopped at step " i " of " n ".`n`n"
            . shown "`n`n" reason (detail != "" ? "`n`n" detail : ""),
            "VoiceKit workflow", "Icon! 262144")   ; 262144 = always-on-top
    return false
}

; Is lib\TestShim.ahk loaded (a quiet test run, or a dry run, which includes
; it)? Looked up by name like _VkDryRunNote in WfFileDryRun: a direct call
; would fail to load without the shim. Its _VkTestLog writes every popup the
; run would have shown to the test log.
WfTestShimLoaded() {
    try return %"_VkTestLog"% is Func
    return false
}

; Record a run that never got as far as its steps (missing file, no steps,
; a cancelled chooser) — "it never ran" and "it ran and failed" must not
; look the same to whoever reads the record later.
WfRunRecordSimple(name, outcome, reason := "") {
    global wfRunName
    wfRunName := name
    WfRunBegin(0)
    WfRunRecordUpdate(Map("reason", WfOneLine(reason)))
    return WfRunFinish(outcome)
}

; The generated macros\<Base>.ahk stub Workflow Studio writes on save: a
; header carrying the "Generated by Workflow Studio" marker (the overwrite
; and delete guards look for it — see IsWorkflowStub) and one RunWorkflow
; call. date ("yyyy-MM-dd", default today) is pinned only by the generator
; parity check. mcp\voicekit_writer.workflow_stub mirrors this byte for
; byte (test_generators_match_ahk runs both).
WfStubContent(phrase, base, date := "") {
    if (date = "")
        date := FormatTime(A_Now, "yyyy-MM-dd")
    return "#Requires AutoHotkey v2.0`n"
        . "#SingleInstance Force`n"
        . "; ============================================================`n"
        . ";  " phrase "   (workflow, saved " date ")`n"
        . ';  Trigger by voice:  "open ' phrase '"`n'
        . ";`n"
        . ";  Generated by Workflow Studio — don't edit steps here.`n"
        . ';  Edit by voice:  "open workflow studio"  ->  pick "' phrase '"`n'
        . ";  Steps live in:  workflows\" base ".steps.txt`n"
        . "; ============================================================`n"
        . '#Include "%A_ScriptDir%\..\lib\_Common.ahk"`n'
        . '#Include "%A_ScriptDir%\..\lib\Workflow.ahk"`n'
        . 'RunWorkflow(A_ScriptDir "\..\workflows\' base '.steps.txt")`n'
}

; Run a saved workflow file. Returns true if every step ran.
;
; Arguments on the command line (the stub's A_Args — run_automation(args=...)
; or files dropped on the workflow's shortcut) ARE the selection: they stand
; in for File Explorer, so a selected-file workflow can be tried on a fixture
; file without touching anyone's Explorer windows. Only this entry point
; reads them — LoopRunner's arguments mean something else. The generated stub
; text is unchanged (A_Args is a built-in, readable from in here).
RunWorkflow(stepsFile) {
    global wfRunName, wfSelection
    wfRunName := WfRunNameFromFile(stepsFile)
    if !FileExist(stepsFile) {
        WfRunRecordSimple(wfRunName, "error", "Workflow file not found: " stepsFile)
        MsgBox("Workflow file not found:`n" stepsFile, "VoiceKit workflow", "Iconx 262144")   ; 262144 = always-on-top
        return false
    }
    steps := WorkflowLoad(stepsFile)
    if A_Args.Length {
        wfSelection := []
        for a in A_Args
            wfSelection.Push(WfFullPath(a))
    }
    ; The selection is read BEFORE the ask dialogs below: a dialog (or the
    ; user alt-tabbing to answer it) must not change which file is acted on,
    ; and a run that can't have its file should say so before asking anything.
    ; The "say: open loop <name>" hint only for an Explorer selection: the
    ; loop reads Explorer, not files dropped on the shortcut (or passed as
    ; run_automation args), so those keep the "Select exactly one" text.
    if (serr := WfSelectionPrecheck(steps, A_Args.Length ? "" : WfRunPhrase(wfRunName))) {
        ; Several Explorer files for a one-file workflow: the loop runs it once
        ; per file, so a plain voice run starts the loop instead of refusing.
        if WfSelectionHandOver(steps, stepsFile)
            return false
        WfRunRecordSimple(wfRunName, "error", serr)
        WfSelectionReport(serr)
        return false
    }
    ; Gather inputs HERE rather than inside RunWorkflowSteps, so a run that
    ; also collects values can save the inputs it used beside the results.
    askVals := ""
    askLabels := WfAskLabels(steps)
    if askLabels.Length {
        askVals := WfGatherInputs(steps)
        if !IsObject(askVals) {
            ; Quiet (no popup), but never unrecorded: a caller waiting on the
            ; run record would otherwise be told "nothing recorded yet" forever.
            WfRunRecordSimple(wfRunName, "cancelled", "Cancelled at an ask-for-input dialog.")
            return false
        }
    }
    collected := Map()
    collected.CaseSense := false
    ok := RunWorkflowSteps(steps, askVals, collected)
    ; A finished run that collected values appends one row (inputs used +
    ; values collected) to the workflow's sheet — the same file loop batches
    ; read from and fill in.
    ; A secret input (a password) is left out: never written, not even here.
    if (ok && collected.Count) {
        r := WfSheetApplyResults(WfSheetPath(stepsFile), askLabels, WfCollectLabels(steps),
            [{src: 0, ins: WfInputsWithoutSecrets(askVals), out: collected}])
        WfTray(r.err = ""
            ? "Saved " collected.Count " collected value" (collected.Count = 1 ? "" : "s") " to " r.name
            : r.err, "VoiceKit", "Iconi")
    }
    return ok
}

; Parse a steps file into an array of [type, paramA, paramB, paramC].
WorkflowLoad(stepsFile) {
    steps := []
    Loop Parse FileRead(stepsFile, "UTF-8"), "`n", "`r" {
        line := Trim(A_LoopField)
        if (line = "" || SubStr(line, 1, 1) = ";")
            continue
        parts := StrSplit(line, "|")
        while (parts.Length < 4)
            parts.Push("")
        steps.Push([parts[1], WfDecode(parts[2]), WfDecode(parts[3]), WfDecode(parts[4])])
    }
    return steps
}

; Run steps in order; stop and explain if one fails. The `if`/`else`/`endif`
; steps add optional branching: an `if` whose condition is false skips its
; block (to the matching `else`, or past `endif`); everything else runs
; straight through, so ordinary (recorded) workflows behave exactly as before.
; varsOut: pass a Map to watch the run's named values fill in. It IS the
; working namespace, so it stays populated even when a step fails — which is
; exactly when you want to see what {{Name}} actually resolved to.
RunWorkflowSteps(steps, askVals := "", collected := "", varsOut := "") {
    ; The run itself is WfRunStepsInner; this only makes sure the run's
    ; secret values (WfHideSecrets) are let go however it ends.
    global wfRunSecrets
    try return WfRunStepsInner(steps, askVals, collected, varsOut)
    finally wfRunSecrets := []
}

WfRunStepsInner(steps, askVals, collected, varsOut) {
    global wfRunSecrets
    ; Collect every `ask` input before anything runs, so the user answers
    ; up front and the rest of the run is hands-free. A caller (the loop
    ; runner feeding CSV rows) may pass a ready Map(label -> answer)
    ; instead, which skips the dialogs entirely. `collected` is the mirror:
    ; pass a Map and every `collect` step deposits its value there under
    ; its label — callers decide what to do with them (sheet, display).
    WfRunBegin(steps.Length)
    ; {{selected_file(s)}}: snapshot the Explorer selection (unless the host
    ; already did — RunWorkflow, a loop) BEFORE any dialog, and refuse to
    ; start when the singular form has 0 or several files to choose from.
    if (serr := WfSelectionPrecheck(steps)) {
        WfRunRecordUpdate(Map("reason", WfOneLine(serr)))
        WfRunFinish("error")            ; no step ran — "it never got as far as running"
        WfSelectionReport(serr)
        return false
    }
    if !IsObject(askVals) {
        askVals := WfGatherInputs(steps)
        if !IsObject(askVals) {
            WfRunFinish("cancelled")
            return false                ; cancelling is deliberate — no error popup
        }
    }
    ; One namespace of named values for the run, seeded with every ask answer
    ; so {{Label}} works from step 1 — including batches, whose rows arrive as
    ; this same Map. `collect` and `set` add to it as the run goes.
    vars := IsObject(varsOut) ? varsOut : Map()
    if !vars.Count                      ; CaseSense can only be set on an EMPTY Map —
        vars.CaseSense := false         ; a caller's pre-seeded one keeps its own setting
    for k, v in askVals
        vars[k] := v
    ; A secret input's value (a password) is typed where its steps say, and
    ; shown or written nowhere: the log, the record and the popups hide it.
    wfRunSecrets := WfSecretValues(askVals)
    ; waitfile: what each watched folder holds NOW, so a file counts as new
    ; only when it arrived (or changed) after the run started — and a fresh
    ; claim list, so this run never hands out the same file twice.
    WfFileRunBegin(steps, vars)

    i := 1, n := steps.Length
    while (i <= n) {
        if WfAborted() {                ; host asked the run to stop — quiet, like cancel
            WfRunFinish("stopped")
            return false
        }
        s := steps[i]
        sr := WfSubstStep(s, vars)      ; {{Name}} resolved for this step only
        t := sr[1]
        WfLog("step " i "/" n "  " WfOneLine(WfDesc(s)))
        if (t = "ask") {                ; type the answer collected up front
            SendText(WfDryRunSafe(askVals.Get(WfAskLabel(sr), "")))
            Sleep(150)
            i += 1
            continue
        }
        if (t = "set") {                ; name a value for later steps to reuse
            nm := Trim(sr[2])
            if (nm != "")
                vars[nm] := sr[3]
            i += 1
            continue
        }
        if (t = "collect") {            ; grab a value here and remember it by label
            cerr := ""
            val := ""
            if (Trim(sr[3]) != "") {    ; read the named box's content (in the active window)
                hwndA := WinExist("A")
                r := hwndA ? WfFieldValue(hwndA, sr[3]) : {found: false, value: ""}   ; MSAA first, then UIA
                if !r.found
                    cerr := "Couldn't find a box named `"" Trim(sr[3]) "`" in the active window."
                else
                    val := r.value
            } else {
                val := WfCopySelection(&cerr)
            }
            if (cerr != "") {
                if WfAborted() {
                    WfRunFinish("stopped")
                    return false
                }
                return WfRunFail(i, n, s, sr, cerr)
            }
            if IsObject(collected)
                collected[WfCollectLabel(sr)] := val
            vars[WfCollectLabel(sr)] := val     ; usable as {{Label}} from here on
            Sleep(150)
            i += 1
            continue
        }
        if (t = "capture") {            ; run a command; what it printed becomes {{Name}}
            r := WfCapture(sr[3], WfCaptureSecs(sr[4]))
            if !r.ok {
                if (r.aborted || WfAborted()) {     ; Stop killed it — quiet, like any stop
                    WfRunFinish("stopped")
                    return false
                }
                ; The record/log/MCP get only r.reason ("exited with code N"):
                ; a traceback routinely names the client file it choked on.
                ; The stderr tail is for the person at THIS machine — the popup.
                return WfRunFail(i, n, s, sr, r.reason, r.errTail != ""
                    ? "What it printed as errors (last lines):`n" r.errTail : "")
            }
            nm := Trim(sr[2])
            if (nm != "")
                vars[nm] := r.value     ; run-local like set — never a sheet column
            i += 1
            continue
        }
        if (t = "module") {             ; run an isolated hotkey module and wait for it
            r := WfModuleRun(sr[2], WfModuleSecs(sr[3]))
            if !r.ok {
                if (r.aborted || WfAborted()) {     ; Stop ended it — quiet, like any stop
                    WfRunFinish("stopped")
                    return false
                }
                ; r.reason names only the module and its exit code / timeout;
                ; the body's own words (its error, its last status line) may
                ; name a client, so they go to the local popup alone.
                return WfRunFail(i, n, s, sr, r.reason, r.detail)
            }
            i += 1
            continue
        }
        if (t = "fill") {               ; put a value in a box by its label, read it back
            ; The as-written window and label name the box in the reason (like
            ; `run` below): the reason travels (record -> MCP), and a filled-in
            ; field may carry client data. The VALUE is never in it at all.
            r := WfFill(sr[2], sr[3], WfDryRunSafe(sr[4]), s[2], s[3])
            for note in r.notes
                WfLog("       note: " WfOneLine(note))
            if (r.err != "") {
                if WfAborted() {
                    WfRunFinish("stopped")
                    return false
                }
                return WfRunFail(i, n, s, sr, r.err, r.detail)
            }
            i += 1
            continue
        }
        if (t = "click" || t = "dblclick" || t = "rclick" || t = "hover") {
            ; The reason names the element AS WRITTEN (WfRunFail unsubstitutes
            ; it); the advice about the recorded spot is local-only detail.
            try
                r := WfPointerStep(sr)
            catch as e      ; e.g. WinGetPos on a window that closed mid-step
                r := {err: "Unexpected error: " e.Message, detail: "", notes: []}
            for note in r.notes
                WfLog("       note: " note)
            if (r.err != "") {
                if WfAborted() {        ; the Stop cut this step's wait short — not a real failure
                    WfRunFinish("stopped")
                    return false
                }
                return WfRunFail(i, n, s, sr, r.err, r.detail)
            }
            i += 1
            continue
        }
        if (t = "waitfile") {           ; wait for a new, finished file; its path becomes {{Name}}
            r := WfWaitFileStep(i, s, vars)
            for note in r.notes
                WfLog("       note: " note)
            if !r.ok {
                if (r.aborted || WfAborted()) {     ; Stop ended the wait — quiet, like any stop
                    WfRunFinish("stopped")
                    return false
                }
                ; Fixed wording + the as-written <where> only, recorded as
                ; built; the folder it resolved to goes to the popup alone.
                return WfRunFail(i, n, s, sr, r.reason, r.detail, true)
            }
            nm := Trim(s[2])
            if (nm != "")
                vars[nm] := r.value     ; run-local like capture — never a sheet column
            i += 1
            continue
        }
        if (t = "renamefile" || t = "movefile") {   ; never replaces, never duplicates
            r := WfFileChangeStep(i, s, vars)
            for note in r.notes
                WfLog("       note: " note)
            if !r.ok {
                if (r.aborted || WfAborted()) {
                    WfRunFinish("stopped")
                    return false
                }
                return WfRunFail(i, n, s, IsObject(r.sr) ? r.sr : sr, r.reason, r.detail, true)
            }
            if (r.newPath != "")        ; "" = a dry run: nothing moved, so no value moves
                WfFileFollow(s[2], vars, r.newPath)
            i += 1
            continue
        }
        if (t = "if") {
            res := WfEvalCond(sr)
            if (res.err != "")
                return WfRunFail(i, n, s, sr, res.err)
            i := res.val ? i + 1 : WfSkipToElseOrEndif(steps, i) + 1
            continue
        }
        if (t = "else") {                       ; reached while running the true branch — skip to endif
            i := WfSkipToEndif(steps, i) + 1
            continue
        }
        if (t = "endif") {
            i += 1
            continue
        }
        ; WfRunStep converts expected failures into a returned message,
        ; but a few ops (e.g. WinGetPos on a window that closed mid-step)
        ; can THROW. Catch those so the run stops with the same friendly
        ; popup instead of a raw unhandled-exception dialog.
        try
            err := WfRunStep(sr)
        catch as e
            err := "Unexpected error: " e.Message
        if (err != "") {
            if WfAborted() {            ; the Stop cut this step's wait short — not a real failure
                WfRunFinish("stopped")
                return false
            }
            ; A run target filled in from {{selected_file}} (or any value) names
            ; a client's file, and the reason travels (record -> MCP). Record
            ; the target AS WRITTEN; the popup's step line still shows what
            ; was actually tried.
            if (t = "run" && s[2] != sr[2])
                err := "Couldn't open: " s[2]
            return WfRunFail(i, n, s, sr, err)
        }
        i += 1
    }
    ; A stop during the LAST step must still report "didn't finish".
    return WfRunFinish(WfAborted() ? "stopped" : "ok")
}

; ============================================================
;  Named values — {{Name}}
;
;  Every `ask` label, `collect` label and `set` name is a value
;  the rest of the run can reuse by writing {{Name}} in a step.
;  Before this, an ask answer was typed at exactly one position
;  and the clipboard was the only way to carry it anywhere else.
;
;  Resolution happens per step, just before it runs (see
;  WfSubstStep), so a {{Name}} filled in by a `collect` earlier
;  in the run is available to every step after it.
; ============================================================

; The names resolved when nothing user-defined claims them. Deliberately a
; FALLBACK, not reserved: an ask labelled "Date" still wins, so no label is
; off-limits.
;
; selected_file / selected_files only READ the run's snapshot (wfSelection)
; — never Explorer itself — so the authoring-time check (WfUndefinedVars)
; stays free of COM, and every step of a run sees the same files.
;
; The NAMES come from WfIsBuiltinName alone (so the two can't drift): a name
; it doesn't know is never found here. A {{date:FORMAT}} whose format
; WfDateFormat doesn't know is a built-in NAME but not found — it stays as
; written, like any unknown name.
;
; wfBuiltinReads counts the calls, for the self-test's proof that the
; authoring checks (WfUndefinedVars, WfValueInputNames, WfAskLabels,
; WfFileStepProblem) never read a value — none of them may call this.
global wfBuiltinReads := 0
WfBuiltinVar(name, &found) {
    global wfSelection, wfBuiltinReads
    wfBuiltinReads += 1
    found := false
    if !WfIsBuiltinName(name)
        return ""
    if (SubStr(StrLower(name), 1, 5) = "date:") {
        v := WfDateFormat(SubStr(name, 6), &ok)
        found := ok
        return v
    }
    found := true
    switch StrLower(name) {
        case "downloads": return WfDownloadsDir()
        case "documents": return WfDocumentsDir()
        case "desktop":   return WfDesktopDir()
        case "clipboard": return A_Clipboard
        case "date":      return FormatTime(A_Now, "yyyy-MM-dd")
        case "time":      return FormatTime(A_Now, "HH:mm")
        case "datetime":  return FormatTime(A_Now, "yyyy-MM-dd HH:mm")
        case "selected_file":
            return (IsObject(wfSelection) && wfSelection.Length = 1) ? wfSelection[1] : ""
        case "selected_files":
            out := ""
            if IsObject(wfSelection)
                for p in wfSelection                ; a Windows path can't contain `"`,
                    out .= (out = "" ? "" : " ") '"' p '"'   ; so the quoting is exact
            return out
    }
    found := false
    return ""
}

; ============================================================
;  The Explorer selection — {{selected_file}} / {{selected_files}}
;
;  wfSelection is "" until a run takes its snapshot, then an
;  Array of full paths. It is taken ONCE per run, at the start,
;  before the ask dialogs and before any step can raise another
;  Explorer window (a `run|C:\folder` step would change which
;  window is topmost). Hosts own its lifetime: a workflow stub is
;  one short process; a loop takes it once for all its passes;
;  Studio Test clears it before each test. Nothing touches
;  Explorer unless a step actually uses one of the two names.
; ============================================================
global wfSelection := ""

; Which of the two names the workflow uses, not counting a user value of the
; same name (which wins, like every built-in): 0 neither, 1 only the plural,
; 2 the singular (with or without the plural).
WfSelectionNeeds(steps) {
    u := WfSelectionUsage(steps)
    return u.single ? 2 : u.plural ? 1 : 0
}

; Which of the two names the workflow uses, each on its own: {single, plural}.
; The loop needs the split (2026-11-10): one pass per selected file is only
; offered when the workflow uses the singular and NOT the plural — in a pass
; the selection is just that one file, so {{selected_files}} would quietly
; shrink from all of them to one.
WfSelectionUsage(steps) {
    defined := Map()
    defined.CaseSense := false
    for nm in WfVarNames(steps)
        defined[nm] := true
    single := false, plural := false
    for s in steps {
        txt := WfStepSubstText(s), pos := 1
        while (at := RegExMatch(txt, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
            nm := StrLower(m[1])
            if !defined.Has(nm) {
                if (nm = "selected_file")
                    single := true
                else if (nm = "selected_files")
                    plural := true
            }
            pos := at + StrLen(m[0])
        }
    }
    return {single: single, plural: plural}
}

; "" when the run may start; otherwise the reason it can't. Takes the
; snapshot if the host hasn't. Never guesses: the singular with 0 or several
; files selected is an error, not "the first one".
;
; phrase: given only by a plain run ("open <phrase>"). With several files
; selected and a workflow that uses the singular alone, the refusal then
; says what to say instead — the loop runs it once per file (2026-11-10).
; Every other caller (a Studio test, a loop, a batch) keeps the old text:
; "open loop" would be no help there, and the loop refuses a workflow that
; also uses the plural.
WfSelectionPrecheck(steps, phrase := "") {
    global wfSelection
    need := WfSelectionNeeds(steps)
    if !need
        return ""
    if !IsObject(wfSelection)
        wfSelection := ExplorerSelectedFiles()
    n := wfSelection.Length
    if (need = 2 && n > 1 && phrase != "" && !WfSelectionUsage(steps).plural)
        return n " files are selected, and `"open " phrase "`" works on one file at a time. "
            . "To run it once for each selected file, say:  open loop " phrase
    if (need = 2 && n != 1)
        return "Select exactly one file in File Explorer first — found " n ". "
            . "This workflow uses {{selected_file}}: the one file selected in the "
            . "front-most File Explorer window when it starts."
    if (n = 0)
        return "Select the files in File Explorer first — found 0. "
            . "This workflow uses {{selected_files}}: the files selected in the "
            . "front-most File Explorer window when it starts."
    return ""
}

; Tell the user a run couldn't start for want of a selection: a popup, or a
; tray note in quiet mode (a headless caller reads the run record instead).
WfSelectionReport(reason) {
    global wfRunQuiet
    if wfRunQuiet
        WfTray(WfOneLine(reason, 200), "VoiceKit workflow", "Icon!")
    else
        MsgBox(reason, "VoiceKit workflow", "Icon! 262144")   ; 262144 = always-on-top
}

; Test seam for the hand-over below: set it to a function and it is called
; with the loop's command line INSTEAD of starting it (a throw counts as a
; failed launch). Nothing else sets it.
global wfLoopHandOverSeam := ""

; "open <name>" with several files selected in File Explorer, for a workflow
; that works on one file ({{selected_file}} and not {{selected_files}}):
; start the loop (lib\LoopRunner.ahk "<Base>"), which asks once, then runs
; it once per file. Called by RunWorkflow at the selection refusal, after the
; snapshot. True when the run was handled (handed over, or refused because a
; loop is already running); false leaves the refusal to the caller.
;
; Only a plain run hands over, and only when the loop would run THIS steps
; file on the files the user selected:
;   - no command-line files (A_Args stand in for Explorer; the loop reads
;     Explorer, so it would work on other files);
;   - not quiet, not a test or dry run (those never start anything);
;   - the singular alone, and more than one item in the snapshot;
;   - the loop runner beside this engine, and the steps file the very one it
;     loads for that base (<lib>\..\workflows\<Base>.steps.txt; a copy or a
;     fixture elsewhere would be swapped for the installed workflow).
; A running loop is never replaced (LoopRunner is #SingleInstance Force):
; the run is refused with fixed words instead. The record is written BEFORE
; the launch, so the loop's own record under the same name is the later
; one. Nothing but the base and a fixed word goes on the command line:
;     "<AutoHotkey>" "<lib>\LoopRunner.ahk" "<Base>" "" "handover"
; A file name must not show in a process list, and the loop re-reads the
; selection itself. The word (third, after an empty batch file, so the base
; stays first and a batch file second, where every reader of a loop's
; command line looks for them) tells the loop it was handed over: it then
; runs one pass per selected file or nothing at all, never the ordinary
; run-until-stopped loop (the selection may have shrunk to one file by the
; time it reads it). An argument reaches only the loop itself, unlike an
; environment variable, which every program a pass starts would inherit.
WfSelectionHandOver(steps, stepsFile) {
    global wfRunQuiet, wfSelection, wfRunName, wfLoopHandOverSeam
    if (A_Args.Length || wfRunQuiet || WfTestShimLoaded())
        return false
    u := WfSelectionUsage(steps)
    if (!u.single || u.plural || !IsObject(wfSelection) || wfSelection.Length < 2)
        return false
    runner := WfLongPath(A_LineFile "\..\LoopRunner.ahk")
    attr := FileExist(runner)
    if (attr = "" || InStr(attr, "D"))
        return false
    base := ""
    Loop Files WfLongPath(stepsFile)    ; the name as stored, however it was spelled
        base := WfRunNameFromFile(A_LoopFileName)
    if (base = "" || WfLongPath(A_LineFile "\..\..\workflows\" base ".steps.txt") != WfLongPath(stepsFile))
        return false                    ; != ignores case
    if WfScriptRunning(runner) {
        WfRunRecordSimple(wfRunName, "error", "Several files are selected, and a loop is already running.")
        MsgBox("A loop is already running. Stop it first (the Stop Looping button, or Ctrl+Alt+Shift+X), "
            . "then say: open " WfRunPhrase(base), "VoiceKit workflow", "Icon! 262144")   ; 262144 = always-on-top
        return true
    }
    WfRunRecordSimple(wfRunName, "cancelled", "Several files are selected - handed over to the loop, "
        . "which asks first and then runs it once for each file.")
    cmd := '"' A_AhkPath '" "' runner '" "' base '" "" "handover"'
    try {
        if IsObject(wfLoopHandOverSeam) {
            f := wfLoopHandOverSeam
            f(cmd)
        } else
            Run(cmd, WfLongPath(A_LineFile "\..\.."))     ; the root, as the loop's shortcut starts it
    } catch
        return false                    ; the caller's refusal replaces the record above
    return true
}

; Is the AutoHotkey script at scriptPath running? Every AutoHotkey script has
; a hidden main window of class AutoHotkey titled "<its full path> -
; AutoHotkey v2.x" (measured on 2.0.26: the path is the long, normalised one
; whatever spelling started it). Only this exact path counts, case ignored:
; another install's copy of the same script is not it.
WfScriptRunning(scriptPath) {
    want := WfLongPath(scriptPath) " - AutoHotkey"
    prev := A_DetectHiddenWindows
    DetectHiddenWindows(true)
    try {
        for h in WinGetList("ahk_class AutoHotkey") {
            t := ""
            try t := WinGetTitle("ahk_id " h)
            if (SubStr(t, 1, StrLen(want)) = want)
                return true
        }
    } finally
        DetectHiddenWindows(prev)
    return false
}

; An argument as a full path (a relative one is taken against the working
; directory, as the launching shell meant it). Never throws.
WfFullPath(p) {
    try {
        n := DllCall("GetFullPathNameW", "str", p, "uint", 0, "ptr", 0, "ptr", 0, "uint")
        if n {
            buf := Buffer(n * 2)
            if DllCall("GetFullPathNameW", "str", p, "uint", n, "ptr", buf, "ptr", 0, "uint")
                return StrGet(buf)
        }
    }
    return p
}

; ============================================================
;  The capture step — capture|<name>|<command line>|<seconds>
;
;  Runs a command hidden and keeps what it printed (stdout) as a
;  run-local value, like `set`. What it takes to make that honest:
;
;  - It is a real cmd.exe command line (quotes, &, |, %VAR% all
;    mean what they mean in cmd). The command reaches a NESTED
;    cmd through an environment variable (!VK_CAPTURE_CMD!,
;    delayed expansion), so the outer cmd that owns the redirects
;    never parses it: nothing in the command can escape the
;    redirects, and the nested cmd starts AFTER `chcp 65001` —
;    a cmd reads its code page once at startup, so a chcp in the
;    same instance leaves its own echo output in the OEM code page
;    (measured: "café" came back as caf\x82). PYTHONIOENCODING
;    covers Python, which ignores the console code page when
;    redirected. Output is decoded as UTF-8, falling back to the
;    ANSI code page (CP0) when it isn't valid UTF-8.
;  - stdin is NUL: the console is hidden, so nobody could answer a
;    prompt (`set /p`, Python's input(), `pause`) — without this a
;    command that asks for input sat there until its timeout
;    (measured); with it the prompt reads end-of-input at once.
;  - stdout and stderr go to SEPARATE temp files (a warning on
;    stderr can't end up inside the value — the Split Pages bug),
;    unique per process/tick/call, deleted in `finally` because
;    they may hold client data.
;  - Working directory = the VoiceKit root, whatever launched the
;    run (a stub runs in macros\, a loop in the root), so a
;    relative path means one thing everywhere.
;  - A timer watches the clock and the abort hook; either one
;    kills the WHOLE process tree (taskkill /T /F — killing cmd
;    alone would orphan the python under it).
;  - The reason a failure records is only "exited with code N" /
;    "still running after Ns": no stderr, no resolved command.
;    The record travels (workflow-runs.ini -> the MCP), and a
;    traceback or a filled-in command names the client's file.
;    The stderr tail comes back separately for the local popup.
; ============================================================

; A capture step's timeout: a positive number of seconds, else 30.
WfCaptureSecs(c) {
    c := Trim(c)
    return (c != "" && IsNumber(c) && Number(c) > 0) ? Number(c) : 30
}

WfCaptureCap() => 1048576       ; 1 MB of output is the most a value may hold

; The VoiceKit root (the folder holding lib\), as a full path.
WfRootDir() => WfFullPath(A_LineFile "\..\..")

; Run `command` and return {ok, value, reason, errTail, aborted, code}.
; ok = exit code 0 (an empty value is legitimate). Never throws.
WfCapture(command, secs := 30) {
    static seq := 0
    r := {ok: false, value: "", reason: "", errTail: "", aborted: false, code: ""}
    if (Trim(command) = "") {
        r.reason := "There is no command to run."
        return r
    }
    ; cmd.exe's command-line limit is 8191; the nested cmd adds a few.
    if (StrLen(command) > 8000) {
        r.reason := "The command is too long for Windows (" StrLen(command) " characters; "
            . "about 8,000 is the limit). With {{selected_files}}, select fewer files."
        return r
    }
    seq += 1
    base := A_Temp "\vk-capture-" DllCall("GetCurrentProcessId", "uint") "-" A_TickCount "-" seq
    outF := base ".out", errF := base ".err"
    env := ["VK_CAPTURE_CMD", "VK_CAPTURE_OUT", "VK_CAPTURE_ERR", "PYTHONIOENCODING"]
    saved := Map()
    for k in env
        saved[k] := EnvGet(k)
    pid := 0, why := "", deadline := A_TickCount + Round(secs * 1000)

    ; Runs on a timer WHILE RunWait waits (RunWait's pid is filled in as the
    ; process starts, so a timer can see it — measured).
    Watch() {
        if (why != "" || !pid)
            return
        if WfAborted()
            why := "abort"
        else if (A_TickCount >= deadline)
            why := "timeout"
        else
            return
        WfKillTree(pid)
    }

    try {
        EnvSet("VK_CAPTURE_CMD", command)
        EnvSet("VK_CAPTURE_OUT", outF)
        EnvSet("VK_CAPTURE_ERR", errF)
        EnvSet("PYTHONIOENCODING", "utf-8")
        cs := '"' A_ComSpec '"'
        line := cs ' /d /v:on /s /c "chcp 65001 >nul & ' cs ' /d /s /c "!VK_CAPTURE_CMD!"'
            . ' 0<nul 1>"!VK_CAPTURE_OUT!" 2>"!VK_CAPTURE_ERR!""'
        SetTimer(Watch, 100)
        try
            code := RunWait(line, WfRootDir(), "Hide", &pid)
        catch {
            r.reason := "Couldn't start the command."      ; no detail: it would name the command
            return r
        }
        SetTimer(Watch, 0)
        if (why = "abort") {
            r.aborted := true
            r.reason := "Stopped while the command was running."
            return r
        }
        if (why = "timeout") {
            r.reason := "The command was still running after " secs "s and was stopped."
            r.errTail := WfCaptureTail(errF)
            return r
        }
        r.code := code
        if (code != 0) {
            r.reason := "Command exited with code " code "."
            r.errTail := WfCaptureTail(errF)
            return r
        }
        size := FileExist(outF) ? FileGetSize(outF) : 0
        if (size > WfCaptureCap()) {
            r.reason := "The command printed more than 1 MB — too much to keep as a value."
            return r
        }
        txt := ""
        if (size > 0) {
            buf := FileRead(outF, "RAW")
            txt := WfDecodeBytes(buf.Ptr, buf.Size)
        }
        r.value := RTrim(StrReplace(txt, "`r`n", "`n"), " `t`r`n")
        r.ok := true
        return r
    } catch as e {
        r.reason := "The command's output couldn't be read."
        return r
    } finally {
        SetTimer(Watch, 0)
        for k, v in saved
            (v = "") ? EnvSet(k) : EnvSet(k, v)       ; EnvSet(k) alone removes it
        WfDeleteSoon(outF)
        WfDeleteSoon(errF)
    }
}

; Delete a file, retrying briefly: a process taskkill just ended can hold its
; redirect handles for a moment after it is reported gone (measured: the
; abort path left both temp files behind on a plain FileDelete).
WfDeleteSoon(path) {
    loop 20 {
        try FileDelete(path)
        if !FileExist(path)
            return
        Sleep(50)
    }
}

; Kill a process and everything it started. Waits, so the tree is gone when
; this returns.
WfKillTree(pid) {
    try RunWait('"' A_WinDir '\System32\taskkill.exe" /T /F /PID ' pid, , "Hide")
}

; Bytes -> text: UTF-8 (BOM skipped) when the bytes are valid UTF-8, else the
; ANSI code page — a console program that ignores chcp still reads sensibly.
WfDecodeBytes(ptr, n) {
    if (n >= 3 && NumGet(ptr, 0, "UChar") = 0xEF && NumGet(ptr, 1, "UChar") = 0xBB
        && NumGet(ptr, 2, "UChar") = 0xBF)
        ptr += 3, n -= 3
    if (n <= 0)
        return ""
    ; MB_ERR_INVALID_CHARS (8): 0 = not valid UTF-8
    if DllCall("MultiByteToWideChar", "uint", 65001, "uint", 8, "ptr", ptr, "int", n, "ptr", 0, "int", 0)
        return StrGet(ptr, n, "UTF-8")
    return StrGet(ptr, n, "CP0")
}

; The last few lines a command wrote to stderr (read from the file's end, so a
; chatty command can't make this slow). "" when there were none.
WfCaptureTail(path, maxLines := 10) {
    try {
        f := FileOpen(path, "r")
        size := f.Length
        if !size {
            f.Close()
            return ""
        }
        take := Min(size, 65536)
        buf := Buffer(take)
        f.Pos := size - take
        f.RawRead(buf, take)
        f.Close()
        off := 0                    ; a mid-file cut may land inside a UTF-8 sequence
        if (take < size)
            while (off < take && (NumGet(buf, off, "UChar") & 0xC0) = 0x80)
                off += 1
        lines := StrSplit(RTrim(StrReplace(WfDecodeBytes(buf.Ptr + off, take - off), "`r`n", "`n"), " `t`r`n"), "`n")
        out := ""
        loop Min(maxLines, lines.Length) {
            ln := lines[lines.Length - Min(maxLines, lines.Length) + A_Index]
            out .= (out = "" ? "" : "`n") (StrLen(ln) > 300 ? SubStr(ln, 1, 300) "..." : ln)
        }
        return out
    }
    return ""
}

; ============================================================
;  The module step — module|<module>|<seconds>|   (2026-10-12)
;
;  Pressing a hotkey module's key only STARTS it, so a workflow
;  could never hold off until the module had done its job — the
;  whole sequence had to move into the module instead. This step
;  runs an ISOLATED module's body (hotkeys\bodies\<Base>.body.ahk)
;  and waits for it to exit:
;
;  - paramA names the module as list_automations / bridge-map.txt
;    show it (WfModuleResolve). Not substituted: which program a
;    run starts is fixed when the workflow is written, never
;    chosen by a batch row.
;  - A module that runs inside VoiceKit.ahk (isolate=False) has no
;    process of its own to wait on — refused, saying so. So is a
;    body already running: its BodySingleInstance mutex would make
;    the new instance exit 0 at once, which reads as success.
;  - Started the way the generated launcher starts it (the
;    interpreter + the body path), plus /ErrorStdOut, so a body
;    that doesn't LOAD exits 2 instead of showing a load-error
;    dialog nobody answers (measured: plain -> dialog; with the
;    switch -> exit 2, nothing on screen, even with no stdout).
;  - Exit code 0 = it worked; anything else stops the run. A body
;    says it failed with ExitApp(1). A body that ends on a stop
;    request (BodyStopRequested -> ExitApp(), exit 0) did NOT finish:
;    it leaves "<note>.stopped" and the step fails. An uncaught error ends it with
;    exit 3 instead of a modal dialog — only for a body THIS step
;    started (VOICEKIT_MODULE_SCRIPT, see lib\_Common.ahk
;    VkModuleScoped); a voice press of the same body is untouched.
;  - paramB is the most seconds to wait (blank = 60, at most 3600);
;    a timeout or Stop ends the body's whole process tree.
;  - Under a test / dry run of the workflow (lib\TestShim.ahk /
;    DryRunShim.ahk loaded in THIS process) the body runs under the
;    same shim, so a dry run never types through a module — and as a
;    test run of its own (VOICEKIT_RUN_SCRIPT = the body), so
;    VkTestMode() is true there and its errors stay out of errors.log.
;  - The reason the run records says only "Module '<phrase>' failed
;    (exit code N)" / "didn't finish within N s": the body's error
;    text and its last BodyStatus line can name a client, so they
;    go to the local popup (WfRunFail's detail) and nowhere else.
; ============================================================

; Tests point this at a sandbox holding bridge-map.txt + hotkeys\ (and a
; lib\ copy for the bodies' #Include) — never the user's own files.
global wfModuleRoot := ""

WfModuleRootDir() {
    global wfModuleRoot
    return (wfModuleRoot != "") ? wfModuleRoot : WfRootDir()
}

; A lib\_Common.ahk function, looked up by name. The engine is also loaded
; WITHOUT _Common.ahk (the conformance probes, several suites), where a
; direct call to an undefined function is a load-time #Warn dialog; a
; dynamic reference just throws, caught here (measured for VkDryRun). Every
; host that RUNS a workflow includes _Common.ahk first.
WfCommonFn(name) {
    try {
        f := %name%
        if (f is Func)
            return f
    }
    throw Error("lib\_Common.ahk isn't loaded (" name " is missing).")
}

; A module step's wait: a positive number of seconds (at most an hour),
; else 60. mcp\voicekit_writer.py refuses what this would quietly default.
WfModuleSecs(b) {
    b := Trim(b)
    return (b != "" && IsNumber(b) && Number(b) > 0) ? Min(Number(b), 3600) : 60
}

; The bridge-map entry a module step names -> {kind, phrase, module, body}.
; kind: "ok", "unknown", "companion" (a keyboard shortcut FOR another
; automation, not a module) or "inprocess" (runs inside VoiceKit.ahk).
; Matched in precedence order — the phrase exactly (trimmed, caseless),
; then the phrase ignoring a leading "open " on either side, then the
; module's file base ("Send Number" / "SendNumber") — first entry in file
; order within a pass. voicekit_writer.module_step_target mirrors this
; (test_module_step_target_matches_the_engine runs both on one map).
WfModuleResolve(name, root := "") {
    if (root = "")
        root := WfModuleRootDir()
    want := Trim(name)
    out := {kind: "unknown", phrase: want, module: "", body: ""}
    if (want = "")
        return out
    noOpen(s) => RegExReplace(Trim(s), "i)^open\s+")
    wantBase := StrReplace(WfCommonFn("CleanPhrase")(want), " ")
    entries := WfCommonFn("BridgeMapEntries")(root)
    Find() {
        for pass in [1, 2, 3]
            for e in entries {
                if (pass = 1 && e.phrase = want)                     ; = is caseless
                    || (pass = 2 && noOpen(e.phrase) = noOpen(want))
                    || (pass = 3 && wantBase != "" && WfModuleFileBase(e.file) = wantBase)
                    return e
            }
        return ""
    }
    if !IsObject(hit := Find())
        return out
    out.phrase := hit.phrase
    if RegExMatch(hit.file, "i)\.hotkey\.ahk$") {
        out.kind := "companion"
        return out
    }
    out.module := WfModuleFileBase(hit.file)
    out.body := root "\" WfCommonFn("HotkeyBodyRel")(out.module)
    out.kind := FileExist(out.body) ? "ok" : "inprocess"
    return out
}

; "hotkeys\SendNumber.ahk" -> "SendNumber" (a bridge-map FILE field).
WfModuleFileBase(file) => RegExReplace(file, "i)^hotkeys\\|\.ahk$")

; Why a module step can't use `name` ("" when it can).
WfModuleRefusal(m, name) {
    switch m.kind {
        case "unknown":
            return "No hotkey module answers to `"" Trim(name) "`" — the Voice Kit window "
                . "(or list_automations) shows each module's phrase."
        case "companion":
            return "`"" m.phrase "`" is a keyboard shortcut for another automation, not a hotkey "
                . "module — a module step runs hotkey modules only."
        case "inprocess":
            return "Module '" m.phrase "' runs inside VoiceKit (it isn't isolated), so a workflow "
                . "can't wait for it to finish. Recreate it as an isolated module to use it here."
    }
    return ""
}

; Run the module's body and wait. -> {ok, reason, detail, aborted, code}.
; Never throws.
WfModuleRun(name, secs := 60) {
    static seq := 0
    r := {ok: false, reason: "", detail: "", aborted: false, code: ""}
    root := WfModuleRootDir()
    try {
        m := WfModuleResolve(name, root)
        busy := (m.kind = "ok") && WfCommonFn("BodyMutexHeld")(m.module)
        ; A test / dry run of this workflow runs the body under the same shim.
        shim := WfCommonFn("VkDryRun")() ? "DryRunShim.ahk"
            : (WfCommonFn("VkTestMode")() ? "TestShim.ahk" : "")
    } catch as e {
        r.reason := "A module step can't run here: " e.Message
        return r
    }
    if (m.kind != "ok") {
        r.reason := WfModuleRefusal(m, name)
        return r
    }
    if busy {
        r.reason := "Module '" m.phrase "' is already running — wait for it to finish (or stop "
            . "it) before running it from a workflow."
        return r
    }
    inc := (shim != "") ? '/include "' A_LineFile '\..\' shim '" ' : ""
    seq += 1
    errF := A_Temp "\vk-module-" DllCall("GetCurrentProcessId", "uint") "-" A_TickCount "-" seq ".err"
    env := ["VOICEKIT_MODULE_SCRIPT", "VOICEKIT_MODULE_ERROR", "VOICEKIT_RUN_SCRIPT",
        "VOICEKIT_TEST", "VOICEKIT_RESULT_FILE"]
    saved := Map()
    for k in env
        saved[k] := EnvGet(k)
    pid := 0, why := "", deadline := A_TickCount + Round(secs * 1000)
    started := A_Now

    Watch() {           ; on a timer WHILE RunWait waits (as in WfCapture)
        if (why != "" || !pid)
            return
        if WfAborted()
            why := "abort"
        else if (A_TickCount >= deadline)
            why := "timeout"
        else
            return
        WfKillTree(pid)
    }

    try {
        EnvSet("VOICEKIT_MODULE_SCRIPT", m.body)
        EnvSet("VOICEKIT_MODULE_ERROR", errF)
        if (shim != "") {
            ; Under a shim the body IS a test run: VkTestMode() true in it
            ; (a body that skips its real side effect when tested skips it
            ; here too), its uncaught error stays out of the user's
            ; errors.log and lands in the shared test log, tagged with its
            ; own script. Its VkResult values aren't the run's.
            EnvSet("VOICEKIT_RUN_SCRIPT", m.body)
            EnvSet("VOICEKIT_TEST", "1")
            EnvSet("VOICEKIT_RESULT_FILE")
        }
        SetTimer(Watch, 100)
        try
            code := RunWait('"' A_AhkPath '" /ErrorStdOut ' inc '"' m.body '"', root, , &pid)
        catch {
            r.reason := "Couldn't start module '" m.phrase "'."
            return r
        }
        SetTimer(Watch, 0)
        if (why = "abort") {
            r.aborted := true
            r.reason := "Stopped while module '" m.phrase "' was running."
            return r
        }
        if (why = "timeout") {
            r.reason := "Module '" m.phrase "' didn't finish within " secs " s and was stopped."
            r.detail := WfModuleDetail(m.module, root, started, "")
            return r
        }
        r.code := code
        if (code != 0) {
            r.reason := "Module '" m.phrase "' failed (exit code " code ")."
            r.detail := WfModuleDetail(m.module, root, started, errF, code)
            return r
        }
        ; A cooperative stop (stop_module / the Stop flag) ends a body with
        ; ExitApp() = exit 0 — but it did NOT finish its job. BodyStopRequested
        ; leaves this marker in a body a module step started.
        if FileExist(errF ".stopped") {
            r.reason := "Module '" m.phrase "' was stopped before it finished."
            return r
        }
        r.ok := true
        return r
    } catch {
        r.reason := "Module '" m.phrase "' couldn't be run."
        return r
    } finally {
        SetTimer(Watch, 0)
        for k, v in saved
            (v = "") ? EnvSet(k) : EnvSet(k, v)       ; EnvSet(k) alone removes it
        WfDeleteSoon(errF)
        WfDeleteSoon(errF ".stopped")
    }
}

; The LOCAL popup's extra lines for a failed module: what it said last
; (BodyStatus, only if written during this run) and, after an uncaught
; error, the error's text. Never recorded — either may name a client.
WfModuleDetail(base, root, started, errF, code := "") {
    out := ""
    try {
        st := WfCommonFn("BodyStatusRead")(base, root)
        if (IsObject(st) && st.when >= started)
            out .= "Its last status:  " st.text
    }
    try {
        if (errF != "" && FileExist(errF))
            out .= (out = "" ? "" : "`n") "Its error:  " Trim(FileRead(errF, "UTF-8"), " `t`r`n")
        else if (code = 2)
            out .= (out = "" ? "" : "`n") "Exit code 2 usually means its script doesn't load — "
                . "open it in an editor, or check it with the Voice Kit window."
    }
    return out
}

; The isolated modules a module step can run, as {phrase, module} in
; bridge-map order — the Studio's dropdown.
WfModuleChoices(root := "") {
    if (root = "")
        root := WfModuleRootDir()
    out := []
    for e in WfCommonFn("BridgeMapEntries")(root) {
        base := WfModuleFileBase(e.file)
        if !RegExMatch(e.file, "i)\.hotkey\.ahk$") && FileExist(root "\" WfCommonFn("HotkeyBodyRel")(base))
            out.Push({phrase: e.phrase, module: base})
    }
    return out
}

; ============================================================
;  File steps — waitfile / renamefile / movefile (2026-11-10)
;
;      waitfile|<name>|<where>|<seconds, blank = 120>
;      renamefile|<file>|<new name>|
;      movefile|<file>|<to folder>|<blank or create>
;
;  What it takes to make them safe on an office's client files:
;
;  - A reason that travels (run record, log, MCP) holds ONLY fixed
;    wording plus the step's as-written text — never a resolved
;    folder, file name or value. The resolved detail goes to the
;    local popup alone (WfRunFail's detail), and the reason is
;    recorded as built (WfRunFail asBuilt), not run through
;    WfUnsubst.
;  - Nothing is ever replaced and nothing is ever duplicated:
;    MoveFileExW WITHOUT MOVEFILE_REPLACE_EXISTING, a clash adds
;    " (2)", " (3)"... before the extension, and a move between
;    drives copies (fail-if-exists) then deletes the source — or
;    deletes the copy again when the source won't go.
;  - "New" is measured, not guessed: each watched folder is listed
;    when the run starts (WfFileRunBegin) and a file counts only if
;    its name is not in that list or its size / last-write time
;    (100-ns FILETIMEs from FindFirstFileExW, not FileGetTime's
;    1-second strings) changed. A file this run already returned,
;    renamed or moved is CLAIMED — by NTFS file identity (volume
;    serial + file index, which survives a rename and a same-volume
;    move — measured), by path where a file system has no IDs — and
;    is never returned again. Without that, waitfile -> renamefile
;    in Downloads -> waitfile returned the first download twice: its
;    new name isn't in the start-of-run list.
;  - "Finished" = not a partial name, no <name>.crdownload / .part
;    beside it, it opens for reading while denying writers, and its
;    size and write time held still across two polls (a 0-byte file
;    must also stay 0 bytes for wfFileZeroHoldMs).
;  - Patterns are matched HERE (WfWildRegex), never by Windows: the
;    folder is listed with "\*", because Windows' own wildcard rules
;    make *.pdf match "y.pdfx" (measured).
;  - Stop is quick and quiet: every wait is WfSleep slices.
;  - A dry run (lib\DryRunShim.ahk loaded) logs the step through
;    _VkDryRunNote and changes nothing.
; ============================================================

; Self-tests point the Downloads folder somewhere in %TEMP%: a test must
; never touch the real one. Read through WfDownloadsDir(), which {{downloads}}
; uses too, so one setting redirects both.
global wfDownloadsOverride := ""
; The timings, as globals so the self-test can shorten them.
global wfFilePollMs := 250          ; how often waitfile lists the folder
global wfFileZeroHoldMs := 2000     ; a 0-byte file must stay 0 bytes this long
global wfFileLockMs := 5000         ; how long rename/move retry a file another program has open
global wfFileNoteMs := 2000         ; a wait longer than this shows the local "waiting" note
; Self-test seam: take the move-between-drives path (copy, then delete the
; source) on one volume, where MoveFileExW would never report error 17.
global wfFileForceCopy := false
; The current run's state (WfFileRunBegin resets it): folder -> listing,
; and the files this run has claimed (file IDs, and paths as a fallback).
global wfFileBases := Map()
global wfFileClaimIds := Map()
global wfFileClaimPaths := Map()

; ---- shared helpers (Workflow Studio, Draft With AI and the MCP writer
; ---- check steps with these; mcp\voicekit_writer.py mirrors them) -------

; Why `name` can't be a file name, or "" when it can. `name` is checked
; EXACTLY as given — no trimming (renamefile trims the typed name before it
; adds the extension, and checks the FINAL name). Returns the tail of the
; sentence "The new name isn't a valid file name — <tail>.", first match in
; this order:
;   "it is empty"                       name is ""
;   'it contains "<c>"'                 the FIRST character (left to right)
;                                       that is one of \ / : * ? " < > | ,
;                                       quoted (it contains ":" — a bare
;                                       character before the full stop was
;                                       easy to miss, 2026-11-10); a character
;                                       below U+0020 met first is reported as
;                                       "it contains a control character"
;   "it ends with a dot or a space"     last character is "." or " "
;   "Windows reserves that name"        the part before the FIRST dot, with
;                                       trailing spaces removed, is CON PRN
;                                       AUX NUL COM1-COM9 LPT1-LPT9 (any case):
;                                       "con.pdf", "COM1.txt", "CON" — not
;                                       "COM0", not "CONSOLE"
; A leading space is allowed (Windows allows it).
WfFileNameProblem(name) {
    if (name = "")
        return "it is empty"
    if ((c := WfBadNameChar(name)) != "")
        return c = "control" ? "it contains a control character" : 'it contains "' c '"'
    last := SubStr(name, -1)
    if (last = "." || last = " ")
        return "it ends with a dot or a space"
    dot := InStr(name, ".")
    stem := RTrim(dot ? SubStr(name, 1, dot - 1) : name, " ")
    if RegExMatch(stem, "i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$")
        return "Windows reserves that name"
    return ""
}

; The first character of `s` (left to right) that no file or folder name
; may hold: one of \ / : * ? " < > | (returned as itself), or a character
; below U+0020 (returned as the word "control"). "" when there is none.
WfBadNameChar(s) {
    loop parse s {
        if (Ord(A_LoopField) < 32)
            return "control"
        if InStr('\/:*?"<>|', A_LoopField)
            return A_LoopField
    }
    return ""
}

; How many characters of `path` are its ROOT, judged by the text alone:
;   X:\                 3   (a drive letter, a colon, a backslash)
;   \\server\share      the length of that text, without a following "\":
;                       server and share non-empty and free of \ and /,
;                       server not "?" or "." (no \\?\ or \\.\ device paths)
; 0 when there is no root ("C:x", "\x", "x\y", "C:/x", "", "\\srv").
WfPathRootLen(path) {
    if RegExMatch(path, "^[A-Za-z]:\\")
        return 3
    if (RegExMatch(path, "^\\\\([^\\/]+)\\([^\\/]+)(?=\\|$)", &m) && m[1] != "?" && m[1] != ".")
        return StrLen(m[0])
    return 0
}

; True when `path` is a FULL path, judged by its text alone (never the disk):
; it has a root (WfPathRootLen) and the rest — the segments after the root —
; has no empty segment (it doesn't start or end with "\" and holds no "\\";
; a bare root may end in "\"), no segment made only of dots (".", "..",
; "..."), and no "/", "*" or "?" anywhere: Windows takes "/" as a separator
; and FileExist/DirExist take * and ? as wildcards, so none of them can be
; part of a path a step names (2026-11-10: "C:\Clients\.." and
; "C:\Clients\N/A" passed before and sent a client's file elsewhere). So
; "C:\", "C:\x", "\\srv\share", "\\srv\share\", "\\srv\share\x" are full;
; "C:x", "\x", "x\y", "C:/x", "C:\x\", "C:\a\\b", "C:\a\..", "C:\a/b",
; "C:\*.pdf" are not. The caller trims and strips one pair of quotes
; (WfCleanPath) first.
WfIsFullPath(path) {
    if !(n := WfPathRootLen(path)) || InStr(path, "/") || RegExMatch(path, "[*?]")
        return false
    rest := SubStr(path, n + 1)
    if (n > 3) {                        ; \\server\share: the rest starts at its "\"
        if (rest = "" || rest = "\")
            return true
        rest := SubStr(rest, 2)
    }
    if (rest = "")
        return true
    for seg in StrSplit(rest, "\")
        if (seg = "" || RegExMatch(seg, "^\.+\z"))
            return false
    return true
}

; A FOLDER a step will create, move into or watch, after its values are
; filled in (2026-11-10: a value must never redirect a file). `folder` is
; the text after WfCleanPath; one trailing "\" is ignored. Returns "" when
; the folder is usable — and `norm` then holds it NORMALISED, which is what
; every later use must see — or the tail of "The folder to move it to /
; The folder to watch isn't a valid folder — <tail>.":
;   "it isn't a full path"          no root (WfPathRootLen = 0); callers
;                                   check the root first and say "must be
;                                   a full path" instead
;   'it contains "/"'               a "/" anywhere
; then, segment by segment after the root, left to right, the first of:
;   "one of its folder names is empty"          the segment is "" or only spaces
;   "one of its folder names is only dots"      ".", "..", "..." (after trimming spaces)
;   'one of its folder names contains "<c>"'    WfBadNameChar's character
;   "one of its folder names contains a control character"
;   "Windows reserves one of its folder names"  CON, PRN, NUL.txt, ...
; Normalising a segment = trim spaces at both ends, strip trailing dots,
; trim spaces again — what File Explorer does to a folder named by hand,
; so " Smith" and "Smith." are the folder "Smith", not a second folder
; beside it (Windows itself would make " Smith"). norm = the root (with its
; "\" for a drive) + the normalised segments joined by "\"; a bare root
; stays "C:\" / "\\srv\share".
WfFolderProblem(folder, &norm := "") {
    norm := ""
    p := WfFolderNoSlash(folder)
    if !(n := WfPathRootLen(p))
        return "it isn't a full path"
    if InStr(p, "/")
        return 'it contains "/"'
    root := SubStr(p, 1, n), rest := SubStr(p, n + 1)
    if (n > 3) {                        ; \\server\share
        if (rest = "" || rest = "\") {
            norm := root
            return ""
        }
        rest := SubStr(rest, 2), root .= "\"
    }
    if (rest = "") {
        norm := root
        return ""
    }
    out := ""
    for seg in StrSplit(rest, "\") {
        t := Trim(seg, " ")
        if (t = "")
            return "one of its folder names is empty"
        if RegExMatch(t, "^\.+\z")
            return "one of its folder names is only dots"
        ; Until it stops changing: one pass turned ".. ." into ".." (and
        ; ". ." into "."), so C:\Clients\{{Client}} with the value ".. ."
        ; meant C:\ (2026-11-10, found by the Python mirror's parity test).
        ; A name that ends up empty or only dots is refused like "..".
        loop {
            nt := Trim(RTrim(t, "."), " ")
            if (nt == t)
                break
            t := nt
        }
        if (t = "" || RegExMatch(t, "^\.+\z"))
            return "one of its folder names is only dots"
        if ((c := WfBadNameChar(t)) != "")
            return c = "control" ? "one of its folder names contains a control character"
                : 'one of its folder names contains "' c '"'
        if (WfFileNameProblem(t) = "Windows reserves that name")
            return "Windows reserves one of its folder names"
        out .= (out = "" ? "" : "\") t
    }
    norm := root out
    return ""
}

; The FILE a rename/move acts on, after its values are filled in and
; WfCleanPath: "" when its text is a usable full path to a file, else
;   "not full"    no root (WfPathRootLen = 0)  -> "... must be a full path."
;   "not valid"   a root, but the rest has an empty segment (a doubled or
;                 trailing "\"), a segment made only of dots, or one of
;                 / : * ? " < > | or a control character
;                                              -> "... isn't a valid file path."
; Nothing is trimmed: a real file name may start with a space. Checked
; BEFORE FileExist/DirExist, which take * and ? as wildcards (2026-11-10: a
; source ending "\*" read as "That's a folder").
WfSourcePathProblem(src) {
    if !(n := WfPathRootLen(src))
        return "not full"
    rest := SubStr(src, n + 1)
    if (n > 3)
        rest := SubStr(rest, 2)         ; \\server\share\<rest>
    if (rest = "")
        return "not valid"              ; a bare root is a folder, never the file
    for seg in StrSplit(rest, "\")
        if (seg = "" || RegExMatch(seg, "^\.+\z") || WfBadNameChar(seg) != "")
            return "not valid"
    return ""
}

; A file name's EXTENSION for renamefile/movefile, "" when it has none:
; the text after the LAST dot, when it is 1-10 characters long, holds no
; space, and the dot isn't the name's first character. SplitPath calls
; " final" the extension of "Smith Jr. final" and "hidden" that of
; ".hidden" (2026-11-10: "James. final" and "new.hidden" came out of a
; rename) — by this rule both have none. "a.pdf" -> "pdf", "a.tar.gz" ->
; "gz", "a." -> "", "2025.11.10 Smith" -> "" ("10 Smith" holds a space).
WfFileExt(name) {
    dot := InStr(name, ".", , -1)
    if (dot <= 1)
        return ""
    ext := SubStr(name, dot + 1)
    return (StrLen(ext) >= 1 && StrLen(ext) <= 10 && !InStr(ext, " ")) ? ext : ""
}

; A path as written by a person: surrounding spaces/tabs trimmed, then ONE
; surrounding pair of double quotes removed (a Windows path can't contain a
; quote, so they can only be cmd habit), then trimmed again.
WfCleanPath(p) {
    p := Trim(p)
    if (StrLen(p) >= 2 && SubStr(p, 1, 1) = '"' && SubStr(p, -1) = '"')
        p := Trim(SubStr(p, 2, -1))
    return p
}

; One trailing backslash removed, except from a root ("C:\").
WfFolderNoSlash(f) {
    if (SubStr(f, -1) = "\" && !RegExMatch(f, "^[A-Za-z]:\\$"))
        return SubStr(f, 1, -1)
    return f
}

; A waitfile step's timeout. raw blank -> 120. Otherwise, after trimming, it
; must be digits with an optional fraction ("5", "0.5", ".5" — no sign, no
; exponent: "1e3" is refused) and its value above 0 and at most 3600. Junk
; returns 120 with `err` set to a sentence the authoring surfaces show
; (the engine just runs with 120); a good value returns the number, err "".
WfWaitfileSecs(raw, &err := "") {
    err := ""
    v := Trim(raw)
    if (v = "")
        return 120
    ; \z, not $: PCRE's $ also matches before a final line feed, and "5`n"
    ; then reached Number(), which throws (2026-11-10).
    if RegExMatch(v, "^(\d+(\.\d+)?|\.\d+)\z") {
        x := Number(v)
        if (x > 0 && x <= 3600)
            return x
    }
    err := "The time limit must be a number of seconds above 0 and at most 3600 (blank = 120)."
    return 120
}

; A {{date:FORMAT}} format -> today's date in it (or `when`'s, a YYYYMMDD...
; timestamp — the self-test pins one). The format is read left to right in
; RUNS: each maximal run of ONE ASCII letter repeated (any case — "Mm" is
; one run of two M's) is one token, and the run must be exactly one of
;   YYYY 2025   YY 25   MMMM March   MMM Mar   MM 03   M 3   DD 07   D 7
; (month names in the user's language). Any other run — "DDD", "MMMMM",
; "YYY", "YYYYY", "Y" — or any other ASCII letter makes the format unknown:
; returns "" and ok = false, and the caller leaves {{date:...}} as written
; (2026-11-10: greedy matching turned "DDD" into "077" and "MMMMM" into
; "March3" with ok = true). Every other character (digits, "-", ".",
; spaces, non-ASCII) is copied as a separator. The format is trimmed first;
; an empty one is {{date}} (YYYY-MM-DD).
; AutoHotkey's own FormatTime codes are case-sensitive and mean other things
; in the other case — "MM-DD-YYYY" gives "11-DD-YYYY", "yyyy-mm-dd" puts the
; MINUTES in the middle (measured) — so they are never handed raw.
WfDateFormat(fmt, &ok := false, when := "") {
    ok := false
    try {
        if (when = "")
            when := A_Now
        fmt := Trim(fmt)
        y := SubStr(when, 1, 4), mo := SubStr(when, 5, 2), d := SubStr(when, 7, 2)
        if (fmt = "") {
            ok := true
            return y "-" mo "-" d
        }
        out := "", i := 1, n := StrLen(fmt)
        while (i <= n) {
            ch := SubStr(fmt, i, 1)
            if !RegExMatch(ch, "^[A-Za-z]$") {
                out .= ch, i += 1
                continue
            }
            j := i + 1
            while (j <= n && SubStr(fmt, j, 1) = ch)         ; = ignores case, on purpose
                j += 1
            switch StrUpper(SubStr(fmt, i, j - i)), true {
                case "YYYY": out .= y
                case "YY":   out .= SubStr(y, 3)
                case "MMMM": out .= FormatTime(when, "MMMM")
                case "MMM":  out .= FormatTime(when, "MMM")
                case "MM":   out .= mo
                case "M":    out .= Integer(mo)
                case "DD":   out .= d
                case "D":    out .= Integer(d)
                default:     return ""
            }
            i := j
        }
        ok := true
        return out
    }
    return ""
}

; A waitfile <where>, split by its TEXT alone (never the disk) — works on
; the as-written or the resolved text. -> {folder, pattern, downloads}:
;   ""                -> folder "", pattern "",       downloads true  (any new file in Downloads)
;   no backslash      -> folder "", pattern = text,   downloads true  ("*.pdf", "statement.pdf")
;   otherwise split at the LAST backslash: when the last segment holds * or ?
;   it is the pattern and the rest the folder ("C:\Scans\*.pdf" -> "C:\Scans",
;   "*.pdf"); when it holds neither, the WHOLE text is the folder, any file
;   ("C:\Scans\{{Client}}" -> that folder, pattern "") — so a folder that
;   doesn't exist yet fails as a folder instead of becoming a file name.
; The text is cleaned first (WfCleanPath); the folder loses one trailing
; backslash unless it is a root ("C:\*.pdf" -> "C:\"). pattern "" = any file.
; The caller checks the folder (WfPathRootLen, then WfFolderProblem — see
; WfWatchTarget). Pattern rules: WfWildRegex.
WfWhereParts(where) {
    w := WfCleanPath(where)
    if !InStr(w, "\")
        return {folder: "", pattern: w, downloads: true}
    pos := InStr(w, "\", , -1)
    last := SubStr(w, pos + 1)
    if RegExMatch(last, "[*?]")
        folder := SubStr(w, 1, pos), pattern := last
    else
        folder := w, pattern := ""
    return {folder: WfFolderNoSlash(folder), pattern: pattern, downloads: false}
}

; A waitfile pattern as an anchored, case-insensitive regex: * = any run of
; characters, ? = exactly one, everything else literal. "" for "" (any file).
WfWildRegex(pat) {
    if (pat = "")
        return ""
    rx := "i)^"
    loop parse pat {
        ch := A_LoopField
        if (ch = "*")
            rx .= ".*"
        else if (ch = "?")
            rx .= "."
        else
            rx .= InStr("\.^$+()[]{}|", ch) ? "\" ch : ch
    }
    return rx "$"
}

; THE authoring-time check of a file step (2026-11-10): Workflow Studio's
; OK button, Draft With AI's parser (ParseDraft) and — through its mirror
; file_step_problem — mcp\voicekit_writer.create_workflow all call it, and a
; conformance test compares the two on one corpus, character for character.
; t, a, b, c = the step's type and fields AS WRITTEN. Returns "" or ONE plain
; sentence (no "Step N:" prefix; the caller adds its own). Never touches the
; disk and never reads a value: a {{Name}} is checked as text only. Any type
; other than waitfile/renamefile/movefile returns "". Authoring only: nothing
; at run or load time calls it, so a saved workflow always runs as written.
;
; Rules, checked in this order — the first problem wins. "Trimmed" = spaces
; and tabs at both ends removed. A {{token}} is \{\{\s*([^{}]+?)\s*\}\}; a
; DATE token is one whose name starts "date:" (any case), its format being
; the rest (WfDateFormat decides whether it is known). STRAY braces = a "{{"
; or "}}" left in the text once every {{token}} is removed ("{{Client}" is
; one brace short — at run time it would be taken literally). An EMPTY token
; = one whose name holds nothing but spaces and characters below U+0020
; ("{{ }}", "{{`t}}", a line break): no value can be named that, so at run
; time the step always stops with "still has {{ }} in it".
;   waitfile|<name>|<where>|<seconds>
;     1 name trimmed is ""                      -> MSG_NAME_BLANK
;     2 name holds "{" or "}"                   -> MSG_NAME_BRACES
;     3 name holds "|"                          -> MSG_NAME_PIPE
;     4 name holds a control character (a line break, a tab inside it)
;                                                -> MSG_NAME_CONTROL
;     5 name is a built-in's (WfIsBuiltinName) or "file_name", any case — it
;       would change what that built-in means in every later step
;                                                -> MSG_NAME_BUILTIN(name)
;     6 <where>: each date token, left to right, whose format is unknown
;                                                -> MSG_DATE_UNKNOWN(token)
;     7 <where> holds an empty token            -> MSG_WATCH_EMPTY
;     8 <where> holds stray braces              -> MSG_WATCH_BRACES
;     9 <where> holds a "\": its folder (WfWhereParts) is checked — with no
;       "{{" in <where>: no root -> MSG_WATCH_NOT_FULL, or a WfFolderProblem
;       tail -> MSG_WATCH_BAD(tail); with "{{": WfFolderTextProblem says
;       "not full" -> MSG_WATCH_NOT_FULL, or a tail -> MSG_WATCH_BAD(tail)
;    10 <where> holds no "\": its text outside the {{tokens}} holds "/" or
;       ":" (a folder written without a backslash: "C:/Scans", "D:")
;                                                -> MSG_WATCH_NOT_FULL
;       or one of " < > | or a control character, which no file name has
;                                                -> MSG_WATCH_NEVER(c)
;    11 WfWaitfileSecs(<seconds>) sets an error -> that error text
;   renamefile|<file>|<new name>|  and  movefile|<file>|<folder>|<create>
;     1 file trimmed is ""                      -> MSG_FILE_BLANK(verb)
;     2 file holds a {{selected_files}} token (any case)
;                                                -> MSG_FILE_PLURAL(verb)
;     3 file holds an empty token               -> MSG_FILE_EMPTY(verb)
;     4 file holds stray braces                 -> MSG_FILE_BRACES(verb)
;     5 file holds no "{{": WfSourcePathProblem(WfCleanPath(file)) says
;       "not full" -> MSG_FILE_NOT_FULL(verb), "not valid" ->
;       MSG_FILE_NOT_VALID(verb) ("Download" without braces is no file)
;   renamefile, then:
;     6 new name trimmed is ""                  -> MSG_NEWNAME_BLANK
;     7 a {{time}} or {{datetime}} token (any case) -> MSG_NEWNAME_TIME
;     8 each date token, left to right: unknown -> MSG_DATE_UNKNOWN(token);
;       its format holds a WfBadNameChar        -> MSG_DATE_BADCHAR(token, c)
;     9 the new name trimmed, with every {{token}} removed, holds a WfBadNameChar
;                                                -> MSG_NEWNAME_CHAR(c)
;       (the character check only: a name made only of values is fine; a
;       tab at either end is trimmed by the rename, so it is no problem)
;    10 the new name holds an empty token       -> MSG_NEWNAME_EMPTY
;    11 the new name holds stray braces         -> MSG_NEWNAME_BRACES
;    12 the new name trimmed, every {{token}} standing in as "_" (a letter
;       could complete a reserved word: "AU{{x}}" is not "AUX"), plus
;       ".pdf", gets a WfFileNameProblem tail — in practice only
;       "Windows reserves that name": the rename only adds the extension
;       after the typed name, and Windows judges the part before the first
;       dot, so "CON", "lpt1", "NUL.txt", "con .pdf" and "CON.{{Client}}"
;       fail at every run, while "CON{{Client}}" (the value joins that
;       part) and "{{Client}}" can work         -> MSG_NEWNAME_BAD(tail)
;    13 the new name with every {{token}} removed, trimmed, is longer than
;       255 characters (StrLen: UTF-16 units) — no file name is that long,
;       whatever the folder (a shorter name can still be too long for a
;       deep folder: the run says so)          -> MSG_NEWNAME_LONG
;    14 the last field trimmed isn't ""         -> MSG_RENAME_C
;   movefile, then:
;     6 folder trimmed is ""                    -> MSG_FOLDER_BLANK
;     7 each date token in the folder, left to right, whose format is
;       unknown                                 -> MSG_DATE_UNKNOWN(token)
;     8 the folder holds an empty token         -> MSG_MOVE_EMPTY
;     9 the folder holds stray braces           -> MSG_MOVE_BRACES
;    10 the folder after WfCleanPath, one trailing "\" off — with no "{{":
;       no root -> MSG_MOVE_NOT_FULL, or a WfFolderProblem tail ->
;       MSG_MOVE_BAD(tail); with "{{": WfFolderTextProblem says "not full"
;       -> MSG_MOVE_NOT_FULL, or a tail -> MSG_MOVE_BAD(tail)
;    11 the last field trimmed is "", or is exactly "create" (any case, NOT
;       trimmed) -> fine; anything else          -> MSG_CREATE(c)
; A {{selected_file}}, {{downloads}}... in a new name is NOT refused here: a
; workflow's own value of that name wins over the built-in at run time, and
; this check sees one step, never the workflow. (Rule 7 is the exception
; that predates this: a workflow that sets its own "time" value is refused
; {{time}} in a new name.)
; The message texts are the strings in the function body, nothing else;
; verb = "rename" or "move", token = the {{...}} exactly as written, c = the
; character (a control character is reported in words).
WfFileStepProblem(t, a, b, c := "") {
    static tokRx := "\{\{\s*([^{}]+?)\s*\}\}"
    try {
        if (t = "waitfile") {
            nm := Trim(a, " `t")
            if (nm = "")
                return "Give the new file a short name — later steps use it as {{name}}, like {{Download}}."
            if (InStr(nm, "{") || InStr(nm, "}"))
                return "Just the name here — no braces. Write  Download , then use  {{Download}}  in later steps."
            if InStr(nm, "|")
                return 'The name can`'t contain "|".'
            if RegExMatch(nm, "[\x00-\x1F]")
                return "The name can't contain a line break or a tab."
            if (WfIsBuiltinName(nm) || StrLower(nm) == "file_name")
                return '"' nm '" is one of VoiceKit`'s own values — pick another name, like Download.'
            if ((why := WfFileStepDates(b, false)) != "")
                return why
            if WfEmptyToken(b)
                return "The folder or pattern to watch has an empty {{ }} — put a name between the braces, or take them out."
            if WfStrayBraces(b)
                return "The folder or pattern to watch has a {{ or }} that isn't part of a {{value}} — check the braces."
            if InStr(b, "\") {
                folder := WfWhereParts(b).folder
                tail := InStr(b, "{{") ? WfFolderTextProblem(folder)
                    : !WfPathRootLen(folder) ? "not full" : WfFolderProblem(folder)
                if (tail = "not full")
                    return "The folder to watch must be a full path, like C:\Scans."
                if (tail != "")
                    return "The folder to watch isn't a valid folder — " tail "."
            } else {
                lit := RegExReplace(b, tokRx)
                if RegExMatch(lit, "[/:]")
                    return "The folder to watch must be a full path, like C:\Scans."
                if RegExMatch(lit, '[\x00-\x1F"<>|]', &m)
                    return "No file name can contain " (Ord(m[0]) < 32 ? "a control character" : '"' m[0] '"')
                        . ", so nothing would ever match it."
            }
            WfWaitfileSecs(c, &err)
            return err
        }
        if (t != "renamefile" && t != "movefile")
            return ""
        verb := (t = "renamefile") ? "rename" : "move"
        if (Trim(a, " `t") = "")
            return "Choose the file to " verb " — for example {{Download}} or {{selected_file}}."
        if RegExMatch(a, "i)\{\{\s*selected_files\s*\}\}")
            return "The file to " verb " can't be {{selected_files}} — use {{selected_file}}: "
                . "this step works on one file at a time."
        if WfEmptyToken(a)
            return "The file to " verb " has an empty {{ }} — put a name between the braces, or take them out."
        if WfStrayBraces(a)
            return "The file to " verb " has a {{ or }} that isn't part of a {{value}} — check the braces."
        if !InStr(a, "{{") {
            switch WfSourcePathProblem(WfCleanPath(a)) {
                case "not full":
                    return "The file to " verb " must be a full path, or a value like {{Download}}."
                case "not valid":
                    return "The file to " verb " isn't a valid file path."
            }
        }
        if (t = "renamefile") {
            if (Trim(b, " `t") = "")
                return "Type the new name — for example {{date}} {{Client}} W-2."
            if RegExMatch(b, "i)\{\{\s*(date)?time\s*\}\}")
                return "The new name can't use {{time}} or {{datetime}} — they contain a colon, "
                    . "which a file name can't have. Use {{date}} instead."
            if ((why := WfFileStepDates(b, true)) != "")
                return why
            if ((ch := WfBadNameChar(RegExReplace(Trim(b, " `t"), tokRx))) != "")
                return "The new name isn't a valid file name — "
                    . (ch = "control" ? "it contains a control character." : 'it contains "' ch '".')
            if WfEmptyToken(b)
                return "The new name has an empty {{ }} — put a name between the braces, or take them out."
            if WfStrayBraces(b)
                return "The new name has a {{ or }} that isn't part of a {{value}} — check the braces."
            if ((why := WfFileNameProblem(Trim(RegExReplace(b, tokRx, "_"), " `t") ".pdf")) != "")
                return "The new name isn't a valid file name — " why "."
            if (StrLen(Trim(RegExReplace(b, tokRx), " `t")) > 255)
                return "The new name is too long — Windows allows at most 255 characters in a file name."
            if (Trim(c, " `t") != "")
                return "A renamefile step has nothing in its last field — leave it blank."
            return ""
        }
        if (Trim(b, " `t") = "")
            return "Give the folder to move it to — for example C:\Clients\{{Client}}."
        if ((why := WfFileStepDates(b, false)) != "")
            return why
        if WfEmptyToken(b)
            return "The folder to move it to has an empty {{ }} — put a name between the braces, or take them out."
        if WfStrayBraces(b)
            return "The folder to move it to has a {{ or }} that isn't part of a {{value}} — check the braces."
        f := WfCleanPath(b)
        tail := InStr(b, "{{") ? WfFolderTextProblem(WfFolderNoSlash(f))
            : !WfPathRootLen(WfFolderNoSlash(f)) ? "not full" : WfFolderProblem(f)
        if (tail = "not full")
            return "The folder to move it to must be a full path, like C:\Clients\Smith."
        if (tail != "")
            return "The folder to move it to isn't a valid folder — " tail "."
        if !(Trim(c, " `t") = "" || c = "create")
            return 'The last field is "create" (make the folder when it`'s missing) or blank — not "' c '".'
        return ""
    }
    return ""
}

; Does `text` hold a "{{" or "}}" that isn't part of a complete {{token}}?
WfStrayBraces(text) {
    rest := RegExReplace(text, "\{\{\s*([^{}]+?)\s*\}\}")
    return InStr(rest, "{{") || InStr(rest, "}}")
}

; Does `text` hold a {{token}} whose name is empty once spaces and characters
; below U+0020 are taken out ("{{ }}", "{{`t}}", a line break)? No value can
; be named that (names are trimmed, and the Studio refuses a control
; character in one), so such a token never resolves.
WfEmptyToken(text) {
    pos := 1
    while (at := RegExMatch(text, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
        if (RegExReplace(m[1], "[\x00-\x20]") = "")
            return true
        pos := at + StrLen(m[0])
    }
    return false
}

; A FOLDER written with {{values}} in it, judged by its text alone before
; any value is known (WfFileStepProblem; WfFolderProblem judges it once the
; values are in). `f` = the folder as written, cleaned (WfCleanPath), one
; trailing "\" off. Returns "" when nothing in the TEXT is wrong yet,
; "not full" when it neither starts with a {{token}} nor has a root
; (WfPathRootLen: "Clients\{{Client}}", "C:/x\{{Client}}"), else a
; WfFolderProblem tail: 'it contains "/"' for a "/" outside the tokens,
; then segment by segment after the root (after the first segment when
; the text starts with a token, "{{downloads}}\..."), left to right: a
; segment holding no token is judged exactly as WfFolderProblem judges
; one (empty, only dots, a bad character, a reserved name); a segment
; holding one is judged by its literal characters only (the value's part
; is unknown), so "{{Client}}*" is refused and "{{Client}} 2024" is not.
WfFolderTextProblem(f) {
    ph := RegExReplace(f, "\{\{\s*([^{}]+?)\s*\}\}", Chr(1))
    if (SubStr(ph, 1, 1) = Chr(1)) {
        p := InStr(ph, "\")
        rest := p ? SubStr(ph, p + 1) : ""
    } else {
        if !(n := WfPathRootLen(ph))
            return "not full"
        rest := SubStr(ph, n + 1)
        if (n > 3)
            rest := SubStr(rest, 2)         ; \\server\share\<rest>
    }
    if InStr(ph, "/")
        return 'it contains "/"'
    if (rest = "")
        return ""
    for seg in StrSplit(rest, "\") {
        if (seg = "")
            return "one of its folder names is empty"
        lit := StrReplace(seg, Chr(1))
        if (lit == seg) {
            if ((tail := WfFolderProblem("C:\" seg)) != "")
                return tail
        } else if ((ch := WfBadNameChar(lit)) != "")
            return ch = "control" ? "one of its folder names contains a control character"
                : 'one of its folder names contains "' ch '"'
    }
    return ""
}

; WfFileStepProblem's date-token rule over `text`: "" or the message for the
; first {{date:...}} (left to right) whose format is unknown — or, when
; inName, whose format holds a character no file name may have.
WfFileStepDates(text, inName) {
    pos := 1
    while (at := RegExMatch(text, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
        pos := at + StrLen(m[0])
        if (StrLower(SubStr(m[1], 1, 5)) != "date:")
            continue
        fmt := SubStr(m[1], 6)
        WfDateFormat(fmt, &ok)
        if !ok
            return '"' m[0] '" isn`'t a date format VoiceKit knows — build it from YYYY, YY, '
                . "MMMM, MMM, MM, M, DD and D, like {{date:MM-DD-YYYY}}."
        if (inName && (ch := WfBadNameChar(fmt)) != "")
            return '"' m[0] '" would put ' (ch = "control" ? "a control character" : '"' ch '"')
                . " in the file name, which Windows doesn't allow — use - or . between the parts, "
                . "like {{date:MM-DD-YYYY}}."
    }
    return ""
}

; ---- known folders -------------------------------------------------------

; A Windows known folder by its FOLDERID GUID string, "" when Windows won't
; say. No trailing backslash (except a bare root). Never throws.
WfKnownFolder(guid) {
    try {
        g := Buffer(16)
        if (DllCall("ole32\CLSIDFromString", "str", guid, "ptr", g, "int") != 0)
            return ""
        p := 0
        hr := DllCall("shell32\SHGetKnownFolderPath", "ptr", g, "uint", 0, "ptr", 0, "ptr*", &p, "int")
        out := (hr = 0 && p) ? StrGet(p, "UTF-16") : ""
        if p
            DllCall("ole32\CoTaskMemFree", "ptr", p)
        return WfFolderNoSlash(out)
    }
    return ""
}

; The Downloads folder: the override (self-tests), else the real known folder
; (the user may have moved it), else %USERPROFILE%\Downloads.
WfDownloadsDir() {
    global wfDownloadsOverride
    if (wfDownloadsOverride != "")
        return WfFolderNoSlash(wfDownloadsOverride)
    d := WfKnownFolder("{374DE290-123F-4565-9164-39C4925E467B}")
    return d != "" ? d : EnvGet("USERPROFILE") "\Downloads"
}

WfDocumentsDir() {
    d := WfKnownFolder("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")
    return d != "" ? d : WfFolderNoSlash(A_MyDocuments)
}

WfDesktopDir() {
    d := WfKnownFolder("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}")
    return d != "" ? d : WfFolderNoSlash(A_Desktop)
}

; A LITERAL path written with the built-in for the known folder it is in, so
; a step stays portable between PCs and keeps the Windows user name out of
; its text (Browse for Folder in the Studio; the MCP writer's mirror,
; known_folder_shorten, sees expanded paths). When `path` starts with the
; user's Downloads, Documents or Desktop folder — WfDownloadsDir /
; WfDocumentsDir / WfDesktopDir, each with any trailing "\" removed —
; compared case-insensitively (StrLower of both), as a WHOLE segment (path
; equals the folder, or the next character is "\"), that prefix is replaced
; by {{downloads}} / {{documents}} / {{desktop}}: "<Documents>\Clients" ->
; "{{documents}}\Clients". The LONGEST matching folder wins (one may sit
; inside another; equal lengths: downloads, documents, desktop). Anything
; else — no match, "<Documents>2", an empty path, or a known folder that is
; a bare drive or share root ("D:\", "\\srv\share": WfPathRootLen of it plus
; "\" covers all of it) — is returned unchanged. Never touches the disk (the
; three folders are names, not listings).
WfKnownFolderShorten(path) {
    try {
        best := "", bestLen := 0
        for pair in [[WfDownloadsDir(), "{{downloads}}"], [WfDocumentsDir(), "{{documents}}"]
                , [WfDesktopDir(), "{{desktop}}"]] {
            f := RTrim(pair[1], "\"), n := StrLen(f)
            if (n = 0 || n <= bestLen || StrLen(path) < n)
                continue
            ; A known folder that is a drive or share ROOT is skipped: its
            ; built-in is "D:\", so "{{downloads}}\Clients" would mean
            ; "D:\\Clients", which no step can use (2026-11-10).
            if (WfPathRootLen(f "\") >= n)
                continue
            if (StrLower(SubStr(path, 1, n)) == StrLower(f)
                    && (StrLen(path) = n || SubStr(path, n + 1, 1) = "\"))
                best := pair[2], bestLen := n
        }
        if bestLen
            return best SubStr(path, bestLen + 1)
    }
    return path
}

; ---- the run's state: baselines and claims -------------------------------

; Start of RunWorkflowSteps (once per run, once per loop pass), after the
; inputs are in `vars`: forget the last run's claims and list every folder a
; waitfile step watches whose <where> resolves completely now. A folder that
; is missing, or only known once a step has set its value, is listed when
; its step starts instead (it then sees files that arrive from that moment).
WfFileRunBegin(steps, vars) {
    global wfFileBases, wfFileClaimIds, wfFileClaimPaths
    wfFileBases := Map(), wfFileBases.CaseSense := false
    wfFileClaimIds := Map()
    wfFileClaimPaths := Map(), wfFileClaimPaths.CaseSense := false
    for s in steps {
        if (s[1] != "waitfile")
            continue
        try {
            chk := WfFileValueCheck(s[3], vars)
            if (chk.missing != "" || chk.blank != "" || WfValuePathProblem(s[3], vars, true) != "")
                continue
            w := WfWatchTarget(WfSubst(s[3], vars), s[3])
            if (w.reason = "" && DirExist(w.folder))
                WfFileBaseline(w.folder)
        }
    }
}

; Where a waitfile step watches: `where` = its <where> with values filled in,
; `shown` = as written. -> {folder, pattern, downloads, reason, detail}; a
; reason (record-safe: fixed wording) means the step can't watch anything.
; The folder is NORMALISED (WfFolderProblem), so " Smith" watches "Smith" —
; and the baseline, keyed by folder, is the same one either way.
; A value can't turn a folder name into a pattern (2026-11-10): when the
; text AS WRITTEN names a folder (it has a "\" and its last part holds no *
; or ?), the whole filled-in text is the folder — so C:\Clients\{{Client}}
; with Client = "Smith*" is refused instead of watching C:\Clients for
; "Smith*". A <where> written as one value ({{Where}}) is split as filled in.
WfWatchTarget(where, shown) {
    p := WfWhereParts(where)
    w := {folder: "", pattern: p.pattern, downloads: p.downloads, reason: "", detail: ""}
    asW := WfWhereParts(shown)
    if (!asW.downloads && asW.pattern = "" && p.pattern != "")
        w.pattern := "", w.downloads := false, p := {folder: WfFolderNoSlash(WfCleanPath(where))}
    if w.downloads {
        w.folder := WfDownloadsDir()
        return w
    }
    if !WfPathRootLen(p.folder) {
        w.reason := "The folder to watch must be a full path, like C:\Scans."
        return w
    }
    if ((tail := WfFolderProblem(p.folder, &norm)) != "") {
        w.reason := "The folder to watch isn't a valid folder — " tail "."
        w.detail := "The folder:  " p.folder
        return w
    }
    w.folder := norm
    return w
}

; The run's listing of `folder`, taken now if this run hasn't yet.
WfFileBaseline(folder) {
    global wfFileBases
    if !wfFileBases.Has(folder)
        wfFileBases[folder] := WfListFolder(folder)
    return wfFileBases[folder]
}

; The FILES in `dir` (not folders): Map(name -> {name, attr, size, ctime,
; mtime}), caseless, times as raw 100-ns FILETIMEs, attr the file's
; attribute bits. One FindFirstFileExW walk, which
; lists a 5000-file folder in about 6 ms (measured). An unreadable folder
; gives an empty Map. Never throws.
WfListFolder(dir) {
    out := Map(), out.CaseSense := false
    try {
        fd := Buffer(592, 0)                     ; WIN32_FIND_DATAW
        h := DllCall("FindFirstFileExW", "str", RTrim(dir, "\") "\*", "int", 1, "ptr", fd
            , "int", 0, "ptr", 0, "uint", 2, "ptr")      ; FindExInfoBasic, FIND_FIRST_EX_LARGE_FETCH
        if (h = -1)
            return out
        try {
            loop {
                if !(NumGet(fd, 0, "UInt") & 0x10) {     ; not FILE_ATTRIBUTE_DIRECTORY
                    nm := StrGet(fd.Ptr + 44, "UTF-16")
                    out[nm] := {name: nm, attr: NumGet(fd, 0, "UInt")
                        , ctime: NumGet(fd, 4, "Int64"), mtime: NumGet(fd, 20, "Int64")
                        , size: (NumGet(fd, 28, "UInt") << 32) | NumGet(fd, 32, "UInt")}
                }
                if !DllCall("FindNextFileW", "ptr", h, "ptr", fd)
                    break
            }
        } finally
            DllCall("FindClose", "ptr", h)
    }
    return out
}

; The file's NTFS identity ("<volume serial>-<file index>"), "" when the
; file system has none or the file can't be opened. Opened for attributes
; only, sharing everything, so it can't get in a browser's way.
WfFileId(path) {
    try {
        h := DllCall("CreateFileW", "str", path, "uint", 0x80, "uint", 7, "ptr", 0
            , "uint", 3, "uint", 0x02000000, "ptr", 0, "ptr")   ; FILE_READ_ATTRIBUTES, OPEN_EXISTING, BACKUP_SEMANTICS
        if (h = -1)
            return ""
        try {
            bi := Buffer(52, 0)                  ; BY_HANDLE_FILE_INFORMATION
            if DllCall("GetFileInformationByHandle", "ptr", h, "ptr", bi) {
                hi := NumGet(bi, 44, "UInt"), lo := NumGet(bi, 48, "UInt")
                if (hi || lo)
                    return Format("{:08X}-{:08X}{:08X}", NumGet(bi, 28, "UInt"), hi, lo)
            }
        } finally
            DllCall("CloseHandle", "ptr", h)
    }
    return ""
}

; Mark a file as this run's: waitfile never returns it again. oldPath: where
; it was before a rename/move (that path is free again — a new download may
; take the name and must not be mistaken for this file).
WfFileClaim(path, oldPath := "") {
    global wfFileClaimIds, wfFileClaimPaths
    if (oldPath != "" && wfFileClaimPaths.Has(oldPath))
        wfFileClaimPaths.Delete(oldPath)
    if ((id := WfFileId(path)) != "")
        wfFileClaimIds[id] := true
    wfFileClaimPaths[path] := true
}

; Has this run claimed the file? By identity when the file has one (a name
; is reused all the time in Downloads), by path only when it has none.
WfFileClaimed(path, id) {
    global wfFileClaimIds, wfFileClaimPaths
    return (id != "") ? wfFileClaimIds.Has(id) : wfFileClaimPaths.Has(path)
}

; ---- small pieces --------------------------------------------------------

; A browser's or Office's half-written / scratch file, or Explorer's own.
WfIsTempName(nm) {
    return RegExMatch(nm, "i)\.(crdownload|part|partial|tmp|download)$")
        || SubStr(nm, 1, 2) = "~$" || nm = "desktop.ini" || nm = "Thumbs.db"
}

; Does the file open for reading while denying writers? False while any
; program still holds it for writing. FileOpen THROWS (OSError 32) on a
; sharing violation rather than returning 0 (measured), hence the try. The
; probe shares delete, so it can't break a browser's final rename (measured).
WfFileReadable(path) {
    try {
        f := FileOpen(path, "r -w")
        if !IsObject(f)
            return false
        f.Close()
        return true
    }
    return false
}

; `dir` + "\" + `nm`, without doubling the backslash of a root.
WfJoinPath(dir, nm) => (SubStr(dir, -1) = "\" ? dir : dir "\") nm

; The folder a file is in, as a usable folder ("C:\" for a file at a root,
; where SplitPath says "C:" — which would mean the current folder on C:).
WfDirOf(path) {
    SplitPath(path, , &dir)
    return RegExMatch(dir, "^[A-Za-z]:$") ? dir "\" : dir
}

; Seconds for a reason: "120", "0.5" — never "0.50000000000000000".
WfSecsText(x) {
    try {
        if (x = Floor(x))
            return String(Integer(x))
        return RTrim(RTrim(Format("{:.2f}", x), "0"), ".")
    }
    return String(x)
}

; The local "Waiting for a new file…" note (text "" removes it). A ToolTip,
; not a toast: a toast steals the foreground when a window closes (see
; WfTray). Self-tests (wfTrayOff) never see one; wfTrayLast keeps the text.
; Fixed wording only — under a quiet test run the shim logs it, and that log
; travels. wfFileNoteUp says whether it is up, kept even with the tray off,
; so a self-test can see that a step which raised it also took it down.
global wfFileNoteUp := false
WfFileNote(text) {
    global wfTrayOff, wfTrayLast, wfFileNoteUp
    wfFileNoteUp := (text != "")
    if wfTrayOff {
        if (text != "")
            wfTrayLast := text
        return
    }
    try {
        if (text = "") {
            ToolTip(, , , 19)
            return
        }
        cm := A_CoordModeToolTip
        CoordMode("ToolTip", "Screen")
        ToolTip(text, 16, A_ScreenHeight - 140, 19)
        CoordMode("ToolTip", cm)
    }
}

; Is a dry run on (lib\DryRunShim.ahk loaded)? Then log the step and say
; true: the caller must act as if it succeeded and change nothing. The hook
; is looked up by name, like UiaDryRun — undefined in every normal run.
WfFileDryRun(stepType, stepNo) {
    try note := %"_VkDryRunNote"%
    catch
        return false
    if !(note is Func)
        return false
    try note(stepType, Map("step", stepNo))
    return true
}

; Which {{Name}} of an AS-WRITTEN file-step field can't be used, resolved
; the way WfSubst resolves it (a run value first, then a built-in):
; {missing, blank} — missing = the first name that resolves to nothing
; (WfSubst would leave it literal), blank = the first that resolved to
; empty/whitespace; "" when none. Read from the as-written text, never the
; resolved one: a value may itself contain braces.
WfFileValueCheck(text, vars) {
    out := {missing: "", blank: ""}
    pos := 1
    while (at := RegExMatch(text, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
        nm := m[1], val := ""
        if (IsObject(vars) && vars.Has(nm))
            val := vars[nm], found := true
        else
            val := WfBuiltinVar(nm, &found)
        if !found {
            if (out.missing = "")
                out.missing := nm
        } else if (out.blank = "" && Trim(val, " `t`r`n") = "")
            out.blank := nm
        pos := at + StrLen(m[0])
    }
    return out
}

; A value must not add folder levels, or widen what a waitfile waits for
; (2026-11-10: C:\Clients\{{Client}} with Client = "James\Smith" filed
; Smith's document INSIDE the James client folder, and the run said ok).
; `text` = a folder field AS WRITTEN — movefile's folder, or waitfile's
; <where> (isWait) — and every {{Name}} in it has a value by now
; (WfFileValueCheck passed). A value holding "\" or "/" is refused, except
; for a {{Name}} that is the whole field or its whole first part
; ({{Folder}}, {{downloads}}\Scans): a built-in folder or a path an earlier
; step saved is meant to be a path. In waitfile's PATTERN part — after the
; last "\" when that part holds * or ? as written, or all of a <where>
; with no "\" — a value holding * or ? is refused as well: only the
; author's wildcards are wildcards. Read from the cleaned as-written text
; (WfCleanPath), the way WfWhereParts splits it. Returns "" or the
; record-safe reason, which names the value as written, never what it
; holds.
WfValuePathProblem(text, vars, isWait := false) {
    try {
        w := WfCleanPath(text)
        patFrom := 0                                ; where the pattern part starts (0 = none)
        if isWait {
            if !InStr(w, "\")
                patFrom := 1
            else {
                pos := InStr(w, "\", , -1)
                if RegExMatch(SubStr(w, pos + 1), "[*?]")
                    patFrom := pos + 1
            }
        }
        pos := 1
        while (at := RegExMatch(w, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
            nm := m[1], pos := at + StrLen(m[0])
            if (at = 1 && (pos > StrLen(w) || SubStr(w, pos, 1) = "\"))
                continue                            ; the whole field, or its whole first part
            if (IsObject(vars) && vars.Has(nm))
                val := vars[nm]
            else
                val := WfBuiltinVar(nm, &found)
            if RegExMatch(val, "[\\/]", &c)
                return "The value {{" nm "}} holds a `"" c[0] "`", which would add a folder level here."
            if (patFrom && at >= patFrom && RegExMatch(val, "[*?]", &c))
                return "The value {{" nm "}} holds a `"" c[0] "`", which would make this step wait for other files too."
        }
    }
    return ""
}

; THE VALUE FOLLOWS THE FILE: when a rename/move's <file> is written as one
; {{Name}} (spaces, or one pair of quotes, around it are fine), later steps
; must find the file at its new place — a run value is set to the new path,
; {{selected_file}} updates the run's selection snapshot.
WfFileFollow(asWritten, vars, newPath) {
    global wfSelection
    if !RegExMatch(asWritten, '^\s*"?\s*\{\{\s*([^{}]+?)\s*\}\}\s*"?\s*$', &m)
        return
    nm := m[1]
    if vars.Has(nm)
        vars[nm] := newPath
    else if (StrLower(nm) = "selected_file" && IsObject(wfSelection) && wfSelection.Length = 1)
        wfSelection[1] := newPath
}

WfFileResult() => {ok: false, value: "", reason: "", detail: "", aborted: false, notes: []
    , newPath: "", sr: ""}

; ---- waitfile ------------------------------------------------------------

; A waitfile step, from its as-written fields. -> WfFileResult (value = the
; file's full path). i = the step number (for the dry-run note). Never throws.
WfWaitFileStep(i, s, vars) {
    r := WfFileResult()
    try {
        where := s[3]
        chk := WfFileValueCheck(where, vars)
        if (chk.missing != "") {
            r.reason := '"' where '" still has {{' chk.missing '}} in it — nothing has set that value.'
            return r
        }
        if (chk.blank != "") {
            r.reason := "The value {{" chk.blank "}} is blank."
            return r
        }
        if ((why := WfValuePathProblem(where, vars, true)) != "") {
            r.reason := why
            return r
        }
        if WfFileDryRun("waitfile", i) {
            r.ok := true
            r.value := where "\(dry run - no file)"
            r.notes.Push("dry run: did not wait for a file")
            return r
        }
        return WfWaitFile(WfSubst(where, vars), where, WfWaitfileSecs((s.Length >= 4) ? s[4] : ""))
    } catch {
        r.reason := "The wait for a new file couldn't run."
    }
    return r
}

; Wait up to `secs` for a new, finished file in the folder `where` names.
; shown = <where> as written, the only form a reason may quote. Never throws.
WfWaitFile(where, shown, secs) {
    global wfFilePollMs, wfFileZeroHoldMs, wfFileNoteMs
    r := WfFileResult()
    noted := false
    try {
        p := WfWatchTarget(where, shown)
        if (p.reason != "") {
            r.reason := p.reason, r.detail := p.detail
            return r
        }
        folder := p.folder
        if !DirExist(folder) {
            r.reason := p.downloads ? "The Downloads folder doesn't exist."
                : "That folder doesn't exist: `"" shown "`"."
            r.detail := "The folder:  " folder
            return r
        }
        base := WfFileBaseline(folder)
        rx := WfWildRegex(p.pattern)
        prev := Map(), prev.CaseSense := false          ; name -> "size|mtime" at the last poll
        zeroSince := Map(), zeroSince.CaseSense := false
        unfinished := 0
        start := A_TickCount, deadline := start + Round(secs * 1000)
        loop {
            list := WfListFolder(folder)
            cur := Map(), cur.CaseSense := false
            best := "", unfinished := 0
            for nm, f in list {
                sig := f.size "|" f.mtime
                cur[nm] := sig
                if (base.Has(nm) && base[nm].size = f.size && base[nm].mtime = f.mtime)
                    continue                                ; there before the run, unchanged
                ; A hidden or system file is a sync client's or an app's
                ; bookkeeping (OneDrive and Dropbox drop them into
                ; Downloads); a browser never saves a download hidden.
                if (f.attr & 0x6)                          ; FILE_ATTRIBUTE_HIDDEN | SYSTEM
                    continue
                if WfIsTempName(nm) {               ; a download still in progress counts as unfinished
                    stripped := RegExReplace(nm, "i)\.(crdownload|part|partial|download)$", , &partial)
                    if (partial && (rx = "" || RegExMatch(stripped, rx)))
                        unfinished += 1
                    continue
                }
                if (rx != "" && !RegExMatch(nm, rx))
                    continue
                path := WfJoinPath(folder, f.name)
                if WfFileClaimed(path, WfFileId(path))
                    continue                                ; this run's already
                if (list.Has(nm ".crdownload") || list.Has(nm ".part")
                    || !prev.Has(nm) || prev[nm] != sig) {     ; still being written, or just appeared
                    unfinished += 1
                    continue
                }
                if (f.size = 0) {
                    if !zeroSince.Has(nm)
                        zeroSince[nm] := A_TickCount
                    if (A_TickCount - zeroSince[nm] < wfFileZeroHoldMs) {
                        unfinished += 1
                        continue
                    }
                }
                if !WfFileReadable(path) {
                    unfinished += 1
                    continue
                }
                cand := {path: path, name: f.name, fresh: !base.Has(nm), ctime: f.ctime}
                if (!IsObject(best) || WfFileBefore(cand, best))
                    best := cand
            }
            for nm in zeroSince.Clone()                     ; a 0-byte file that grew starts over
                if !(list.Has(nm) && list[nm].size = 0)
                    zeroSince.Delete(nm)
            prev := cur
            if IsObject(best) {
                WfFileClaim(best.path)
                r.ok := true, r.value := best.path
                r.notes.Push("a new file arrived")
                return r
            }
            if (A_TickCount >= deadline)
                break
            if (!noted && A_TickCount - start >= wfFileNoteMs) {
                WfFileNote("Waiting for a new file…")
                noted := true
            }
            if !WfSleep(Min(wfFilePollMs, Max(1, deadline - A_TickCount))) {
                r.aborted := true
                r.reason := "Stopped while waiting for a new file."
                return r
            }
        }
        r.reason := p.downloads && p.pattern = ""
            ? "No new file showed up in the Downloads folder within " WfSecsText(secs) " s."
            : "No new file matching `"" shown "`" showed up within " WfSecsText(secs) " s."
        ; "download" only where downloads land: a scanner's file in C:\Scans
        ; is just a file (2026-11-10).
        what := p.downloads ? "download" : "file"
        r.detail := "The folder it watched:  " folder
            . (unfinished ? "`n" unfinished " " what (unfinished = 1 ? " hadn't" : "s hadn't")
                . " finished." : "")
            . (p.downloads ? "`nIf your browser saves somewhere else, put that folder in this step." : "")
        return r
    } catch {
        r.reason := "The wait for a new file couldn't run."
        return r
    } finally {
        if noted
            WfFileNote("")
    }
}

; waitfile's choice among several finished new files: names that weren't
; there at all before names that changed, then the earliest created, then
; the name.
WfFileBefore(a, b) {
    if (a.fresh != b.fresh)
        return a.fresh
    if (a.ctime != b.ctime)
        return a.ctime < b.ctime
    return StrCompare(a.name, b.name) < 0
}

; ---- renamefile / movefile -----------------------------------------------

; A renamefile or movefile step, from its as-written fields. -> WfFileResult
; (newPath = where the file is now; sr = the step with its values filled in,
; for the local popup). Never throws.
WfFileChangeStep(i, s, vars) {
    r := WfFileResult()
    try {
        t := s[1], mv := (t = "movefile")
        c := (s.Length >= 4) ? s[4] : ""
        chk := WfFileValueCheck(s[2], vars)
        if (chk.missing != "") {
            r.reason := '"' s[2] '" still has {{' chk.missing '}} in it — nothing has set that value.'
            return r
        }
        if (chk.blank != "") {
            r.reason := "The value {{" chk.blank "}} is blank."
            return r
        }
        src := WfSubst(s[2], vars)
        if mv {
            vb := vars
            what := '"' s[3] '"'
        } else {
            ; {{file_name}} = the file's current name without its extension —
            ; here only, and a user value of that name still wins.
            ; Its extension by WfFileExt's rule, so "Smith Jr. final" is all
            ; name and ".hidden" keeps its dot.
            vb := vars.Clone()
            if !vb.Has("file_name") {
                ; From the name Windows stores (WfLongPath): a short 8.3
                ; path would otherwise give "SMITHJ~1".
                cp := WfCleanPath(src)
                if (WfSourcePathProblem(cp) = "" && FileExist(cp) && !DirExist(cp))
                    cp := WfLongPath(cp)
                SplitPath(cp, &cur)
                ext := WfFileExt(cur)
                vb["file_name"] := (ext != "") ? SubStr(cur, 1, StrLen(cur) - StrLen(ext) - 1) : cur
            }
            what := "The new name"
        }
        chk := WfFileValueCheck(s[3], vb)
        if (chk.missing != "") {
            r.reason := what " still has {{" chk.missing "}} in it — nothing has set that value."
            return r
        }
        if (chk.blank != "") {
            r.reason := "The value {{" chk.blank "}} is blank."
            return r
        }
        if (mv && (why := WfValuePathProblem(s[3], vb)) != "") {
            r.reason := why
            return r
        }
        b := WfSubst(s[3], vb)
        r.sr := [t, src, b, c]
        if WfFileDryRun(t, i) {
            r.ok := true
            r.notes.Push(mv ? "dry run: nothing was moved" : "dry run: nothing was renamed")
            return r
        }
        return mv ? WfMoveFile(src, b, Trim(c) = "create", r) : WfRenameFile(src, b, r)
    } catch {
        r.reason := "The file step couldn't run."
    }
    return r
}

; The checks both steps make of <file>: "" when it is a full path to an
; existing file, else the reason (verb: "rename" / "move"). The text is
; judged before the disk is asked (WfSourcePathProblem): FileExist and
; DirExist take * and ? as wildcards.
WfFileSourceProblem(src, verb, r) {
    switch WfSourcePathProblem(src) {
        case "not full":  return "The file to " verb " must be a full path."
        case "not valid":
            r.detail := "The file it looked for:  " src
            return "The file to " verb " isn't a valid file path."
    }
    if DirExist(src)                    ; first: MoveFileExW renames folders too (measured)
        return "That's a folder — this step " verb "s a file."
    if !FileExist(src) {
        r.detail := "The file it looked for:  " src
        return "The file to " verb " isn't there."
    }
    return ""
}

; The file `src` names, spelled the way Windows stores it: Windows drops a
; trailing dot or space and expands a short 8.3 name ("ZEBRAH~1.PDF") when
; it opens a file, so FileExist passes for both — but a name or extension
; read from that TEXT would be wrong: "Smith.pdf." has no extension, and a
; move would rename the file to its short name (2026-11-10). Call it only
; once WfFileSourceProblem has passed. Returns `src` unchanged when
; Windows can't say. Never throws.
WfLongPath(src) {
    try {
        f := WfFullPath(src)                ; drops trailing dots and spaces
        n := DllCall("GetLongPathNameW", "str", f, "ptr", 0, "uint", 0, "uint")
        if n {
            buf := Buffer(n * 2)
            if DllCall("GetLongPathNameW", "str", f, "ptr", buf, "uint", n, "uint")
                return StrGet(buf)
        }
        return f
    }
    return src
}

; Give `src` the name `newName` (typed; trimmed here) in its own folder,
; keeping its extension. -> r. Never replaces another file.
WfRenameFile(src, newName, r) {
    src := WfCleanPath(src)
    if ((why := WfFileSourceProblem(src, "rename", r)) != "") {
        r.reason := why
        return r
    }
    src := WfLongPath(src)
    SplitPath(src, &curName)
    ext := WfFileExt(curName)
    dir := WfDirOf(src)
    typed := Trim(newName)
    if (typed = "") {
        r.reason := "The new name isn't a valid file name — it is empty."
        return r
    }
    ; The extension is ALWAYS kept, so a rename can never change a file's
    ; type and a dotted name ("2025.11.10 Smith") isn't mistaken for one.
    ; A source with no extension by WfFileExt's rule ("Smith Jr. final",
    ; ".hidden") takes the typed name exactly as typed.
    final := typed
    if (ext != "" && !(StrLen(typed) > StrLen(ext) + 1 && SubStr(typed, -(StrLen(ext) + 1)) = "." ext))
        final := typed "." ext
    if ((why := WfFileNameProblem(final)) != "") {
        r.reason := "The new name isn't a valid file name — " why "."
        return r
    }
    if (final == curName) {             ; == : a case-only change is a real rename
        r.ok := true, r.newPath := src
        WfFileClaim(src)
        r.notes.Push("the file already had that name")
        return r
    }
    return WfFilePlace(src, dir, final, false, r)
}

; Put `src` into the folder `toFolder` under its own name. create: make the
; folder (all levels) when it's missing — otherwise a missing folder stops
; the run (a mistyped client name must not quietly start a new folder
; tree). -> r. Never replaces another file, never leaves two copies.
WfMoveFile(src, toFolder, create, r) {
    src := WfCleanPath(src)
    if ((why := WfFileSourceProblem(src, "move", r)) != "") {
        r.reason := why
        return r
    }
    src := WfLongPath(src)
    ; The folder as text first (2026-11-10: a value of ".", "..", "/", "N/A"
    ; or " Smith" filed the document somewhere else, or built a new tree);
    ; from here on only its NORMALISED form is used — DirExist, the create,
    ; the move, "already there", the value that follows the file.
    raw := WfFolderNoSlash(WfCleanPath(toFolder))
    if !WfPathRootLen(raw) {
        r.reason := "The folder to move it to must be a full path, like C:\Clients\Smith."
        return r
    }
    if ((tail := WfFolderProblem(raw, &folder)) != "") {
        r.reason := "The folder to move it to isn't a valid folder — " tail "."
        r.detail := "The folder:  " raw
        return r
    }
    if !DirExist(folder) {
        hint := "The folder:  " folder "`nCheck the name, or make the folder first. (To have "
            . "this step make new folders, edit it and tick Create the folder if it's missing.)"
        if (!create || FileExist(folder)) {
            r.reason := "The folder to move it to doesn't exist."
            r.detail := hint
            return r
        }
        try DirCreate(folder)
        if !DirExist(folder) {
            r.reason := "The folder couldn't be created."
            r.detail := "The folder:  " folder
            return r
        }
        r.notes.Push("made the folder it was moved to")
    }
    SplitPath(src, &nm)
    if (StrCompare(RTrim(WfFullPath(WfDirOf(src)), "\"), RTrim(WfFullPath(folder), "\")) = 0) {
        r.ok := true, r.newPath := src          ; already there
        WfFileClaim(src)
        r.notes.Push("the file was already in that folder")
        return r
    }
    return WfFilePlace(src, folder, nm, true, r)
}

; Move/rename `src` to `dir`\`nm`, numbering on a clash: "nm (2).ext" ...
; up to 999 — before nm's own extension by WfFileExt's rule (so a dotted
; name numbers before the real extension, and one without an extension
; numbers at the end: "Smith Jr. final (2)"). -> r.
WfFilePlace(src, dir, nm, isMove, r) {
    global wfFileLockMs
    ext := WfFileExt(nm)
    stem := (ext != "") ? SubStr(nm, 1, StrLen(nm) - StrLen(ext) - 1) : nm
    k := 1
    while (k <= 999) {
        dst := WfJoinPath(dir, k = 1 ? nm : stem " (" k ")" (ext != "" ? "." ext : ""))
        if (!isMove && StrLen(dst) > 259) {
            r.reason := "The new name is too long for Windows."
            return r
        }
        got := WfFileMoveOnce(src, dst, isMove, r)
        if (got = "exists") {
            k += 1
            continue
        }
        if (got != "ok")
            return r                            ; r.reason / r.aborted set
        r.ok := true, r.newPath := dst
        WfFileClaim(dst, src)
        if (k > 1) {
            r.notes.Push((isMove ? "moved" : "renamed") " with a number added, so nothing was replaced")
            WfTray("A file with that name was already there, so a number was added to the "
                . (isMove ? "file's name." : "new name."), "VoiceKit workflow", "Iconi")
        }
        return r
    }
    r.reason := isMove ? "Too many files already have that name there."
        : "Too many files already have that name."
    return r
}

; One attempt at `dst`. -> "ok", "exists" (try the next number), "fail"
; (r.reason set) or "aborted". A file another program has open (errors
; 32/33/5) is retried for wfFileLockMs in WfSleep slices. Never a copy as a
; fallback for a rename: a lock that won't clear is a failure.
WfFileMoveOnce(src, dst, isMove, r) {
    global wfFileLockMs, wfFileForceCopy
    deadline := A_TickCount + wfFileLockMs
    loop {
        ; 17 = another drive (forced by a self-test); a self-test's fault
        ; hook may also stand in for Windows' answer (WfFileFaultAt).
        err := (isMove && wfFileForceCopy) ? 17 : WfFileFaultAt("move", src, dst)
        if !err
            err := DllCall("MoveFileExW", "str", src, "str", dst, "uint", 0, "int") ? 0 : A_LastError
        if !err
            return "ok"
        if (err = 183 || err = 80)              ; ERROR_ALREADY_EXISTS / ERROR_FILE_EXISTS
            return "exists"
        if (err = 17 && isMove)                 ; ERROR_NOT_SAME_DEVICE: another drive
            return WfFileCopyMove(src, dst, r)
        if ((err = 32 || err = 33 || err = 5) && A_TickCount < deadline) {
            if !WfSleep(100) {
                r.aborted := true
                r.reason := "Stopped while waiting for the file to be free."
                return "aborted"
            }
            continue
        }
        r.reason := WfFileErrReason(err, isMove)
        r.detail := "The file:  " src
        return "fail"
    }
}

; Self-test seam for the error paths a test can't make Windows produce on
; demand ("" in every real run). A self-test sets it to a Func(stage, src,
; dst): at stage "move" (before each MoveFileExW attempt) a nonzero return
; is used as Windows' error code instead of trying; at stage "copied"
; (after the copy of a move to another drive, before the source is
; deleted) it may change the disk, and its return is ignored. Returns the
; error code, 0 for none. Never throws.
global wfFileFault := ""
WfFileFaultAt(stage, src, dst) {
    global wfFileFault
    if !(wfFileFault is Func)
        return 0
    try {
        f := wfFileFault
        e := f(stage, src, dst)
        return IsInteger(e) ? e : 0
    }
    return 0
}

; The record-safe reason for a Windows error code from a rename/move.
WfFileErrReason(err, isMove) {
    if (err = 32 || err = 33)
        return "The file is open in another program, so it couldn't be " (isMove ? "moved." : "renamed.")
    if (err = 5)
        return isMove ? "Windows didn't allow changing that file or folder."
            : "Windows didn't allow changing that file."
    return "Windows wouldn't " (isMove ? "move" : "rename") " the file (error " err ")."
}

; A move to another drive: copy (fail-if-exists, so numbering still
; applies), then delete the source. When the source won't go, the copy is
; deleted again — a move never leaves two copies. -> as WfFileMoveOnce.
WfFileCopyMove(src, dst, r) {
    global wfFileLockMs
    if !DllCall("CopyFileW", "str", src, "str", dst, "int", 1, "int") {
        err := A_LastError
        ; Taken: a file (80/183) — or a FOLDER of that name, which CopyFile
        ; reports as error 5 where a same-drive move says 183 (2026-11-10:
        ; the same step numbered on one drive and failed on another).
        if (err = 80 || err = 183 || FileExist(dst))
            return "exists"
        r.reason := WfFileErrReason(err, true)
        r.detail := "The file:  " src
        return "fail"
    }
    WfFileFaultAt("copied", src, dst)
    ; A read-only source can't be deleted until the attribute is cleared.
    attr := DllCall("GetFileAttributesW", "str", src, "uint")
    roCleared := (attr != 0xFFFFFFFF && (attr & 1))
    if roCleared
        DllCall("SetFileAttributesW", "str", src, "uint", attr & ~1)
    deadline := A_TickCount + wfFileLockMs
    aborted := false
    loop {
        if DllCall("DeleteFileW", "str", src, "int")
            return "ok"
        err := A_LastError
        if (err = 2)                            ; gone already: the copy is the file now
            return "ok"
        if ((err = 32 || err = 33 || err = 5) && A_TickCount < deadline) {
            if WfSleep(100)
                continue
            aborted := true
        }
        break
    }
    ; The source stays, so the copy must go (CopyFile copied the read-only
    ; attribute too).
    cattr := DllCall("GetFileAttributesW", "str", dst, "uint")
    if (cattr != 0xFFFFFFFF && (cattr & 1))
        DllCall("SetFileAttributesW", "str", dst, "uint", cattr & ~1)
    copyGone := DllCall("DeleteFileW", "str", dst, "int")
    if roCleared
        DllCall("SetFileAttributesW", "str", src, "uint", attr)
    r.detail := "The file:  " src (copyGone ? "" : "`nIts copy couldn't be removed either:  " dst)
    if aborted {
        r.aborted := true
        r.reason := "Stopped while waiting for the file to be free."
        return "aborted"
    }
    r.reason := "The file is open in another program, so it couldn't be moved."
    return "fail"
}

; Replace every {{Name}} in `text` with its value. An UNKNOWN name is left
; exactly as written, on purpose: no workflow saved before this existed can
; change behaviour, and a mistyped name shows up on screen instead of
; silently typing nothing. Never throws — it runs on every step of every run.
;
; cmdLine: the text is a COMMAND LINE (a capture step's command, a run step's
; target). There, {{selected_file}} / {{selected_files}} always come out
; correctly quoted — "C:\Invoice 2025\Smith.pdf" — whether or not the author put
; quotes around them. The rule is cmd's own quote parity: OUTSIDE a quoted
; argument (an even number of " so far) the path arrives wrapped in quotes;
; INSIDE one the author opened ("{{selected_file}}", "--in={{selected_file}}")
; it arrives bare, because the author's quotes already cover it. The plural
; hugged by the author's own quotes ("{{selected_files}}") absorbs them, since
; several paths can't share one pair. Client file names are full of spaces,
; and "remember to quote it" is exactly the rule that fails silently on the
; first file with one. Only the two selection names are treated this way; any
; other value lands as-is, so quote it yourself ("{{Customer}}"). A user value
; that shadows the name is never touched.
WfSubst(text, vars, cmdLine := false) {
    if (text = "" || !InStr(text, "{{"))
        return text
    out := "", pos := 1
    while (at := RegExMatch(text, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
        lit := SubStr(text, pos, at - pos)
        after := at + StrLen(m[0])
        name := m[1]
        if (IsObject(vars) && vars.Has(name))
            val := vars[name]
        else {
            val := WfBuiltinVar(name, &found)
            if !found
                val := m[0]                  ; unknown -> leave it literal
            else if (cmdLine && WfIsSelectionName(name)) {
                StrReplace(out lit, '"', '"', , &nq)      ; quotes cmd has seen so far
                hugged := SubStr(lit, -1) = '"' && SubStr(text, after, 1) = '"'
                if (StrLower(name) = "selected_files") {
                    val := WfSelectionQuoted(name)
                    if (hugged && Mod(nq, 2))            ; "{{selected_files}}": absorb the pair
                        lit := SubStr(lit, 1, -1), after += 1
                } else if Mod(nq, 2)                     ; inside the author's quotes: bare
                    val := WfBuiltinVar(name, &found)
                else
                    val := WfSelectionQuoted(name)
            }
        }
        out .= lit val
        pos := after
    }
    return out SubStr(text, pos)
}

; The two File Explorer selection built-ins.
WfIsSelectionName(name) {
    n := StrLower(name)
    return n = "selected_file" || n = "selected_files"
}

; A selection name in its command-line form: every path wrapped in double
; quotes (a Windows path can't contain one, so the quoting is exact). The
; singular is "" unless exactly one file is selected — the run's precheck
; refuses to start before that could ever reach a command.
WfSelectionQuoted(name) {
    global wfSelection
    if (StrLower(name) = "selected_files")
        return WfBuiltinVar(name, &found)          ; already quoted
    return (IsObject(wfSelection) && wfSelection.Length = 1) ? '"' wfSelection[1] '"' : ""
}

; A copy of the step with {{Name}} resolved in the fields where a value makes
; sense. Done out here so WfRunStep needs no knowledge of values at all.
;
; Deliberately NOT substituted: `wait` milliseconds, recorded coordinates and
; condition types (paramC — with ONE exception, below), `move` positions, a
; `module` step's module and seconds (which program a run starts is fixed
; when the workflow is written — never picked by a batch row), a `waitfile`
; step's name and seconds, a `movefile` step's create flag, and an `ask`
; step's label or suggestion — asks are gathered before step 1, so nothing
; would be resolvable there anyway.
;
; The exception: a `fill` step's paramC is the VALUE to put in the box, and a
; value is exactly what {{Name}} is for (a batch row's column, an ask answer).
; It is the first — and so far only — paramC that is substituted.
WfSubstStep(s, vars) {
    t := s[1], a := s[2], b := s[3]
    c := (s.Length >= 4) ? s[4] : ""
    switch t {
        case "run":                          ; a command line: selections arrive quoted
            a := WfSubst(a, vars, true)
        case "text", "keys", "waitwin", "move", "close", "drag":
            a := WfSubst(a, vars)
        case "focus", "click", "dblclick", "rclick", "hover", "if", "waitfor":
            a := WfSubst(a, vars), b := WfSubst(b, vars)
        case "collect", "set":               ; a is the NAME — never substituted
            b := WfSubst(b, vars)
        case "capture":                      ; a is the name; b the command line
            b := WfSubst(b, vars, true)      ; (c, the timeout, is never substituted)
        case "fill":                         ; window, label AND the value (paramC)
            a := WfSubst(a, vars), b := WfSubst(b, vars), c := WfSubst(c, vars)
        case "waitfile":                     ; a is the name, c the seconds — never substituted
            b := WfSubst(b, vars)
        case "renamefile", "movefile":       ; the file, and the new name / the folder (not c)
            a := WfSubst(a, vars), b := WfSubst(b, vars)
    }
    return [t, a, b, c]
}

; The step text {{Name}} is resolved in — the same fields WfSubstStep touches.
; Used by the authoring-time check below, so the two can't drift.
WfStepSubstText(s) {
    out := ""
    for k, idx in WfSubstFieldIdx(s[1])
        out .= (k > 1 ? "`n" : "") ((s.Length >= idx) ? s[idx] : "")
    return out
}

; Which fields of a step type {{Name}} is resolved in, in field order
; (2 = paramA, 3 = paramB, 4 = paramC) — the table WfStepSubstText and the
; input rule (WfValueInputNames) both read. Must list what WfSubstStep
; substitutes; mcp\voicekit_writer._SUBST_FIELDS mirrors it.
WfSubstFieldIdx(t) {
    switch t {
        case "text", "keys", "run", "waitwin", "move", "close", "drag":
            return [2]
        case "focus", "click", "dblclick", "rclick", "hover", "if", "waitfor", "renamefile", "movefile":
            return [2, 3]
        case "collect", "set", "capture", "waitfile":
            return [3]
        case "fill":
            return [2, 3, 4]
    }
    return []
}

; The substituted fields where a {{Name}} nothing defines is NOT an input
; (the input rule, 2026-11-10). It stays a save-time warning there instead
; (WfUndefinedVars):
;   - a keys step: its own syntax is braces ({Enter}, {{} types a brace);
;   - a capture step's command line: it is code, and {{.State}}-style
;     templates of the programs it runs are not questions for the user;
;   - the FILE of a renamefile/movefile: it is almost always a run value or
;     {{selected_file}}, so an unknown name there is a typo of a waitfile
;     name ({{Downlaod}}) — asking "Downlaod:" for a path would hide it.
; mcp\voicekit_writer._input_labels mirrors this table.
WfInputExcepted(t, idx) {
    switch t {
        case "keys":                    return true
        case "capture":                 return idx = 3
        case "renamefile", "movefile":  return idx = 2
    }
    return false
}

; A name the step itself provides in that field — never an input, never
; undefined. Only {{file_name}} in a renamefile's new name (the file's
; current name without its extension; WfFileChangeStep adds it unless a
; user value of that name exists). Anywhere else file_name is an ordinary
; name.
WfStepProvides(t, idx, nm) {
    return t = "renamefile" && idx = 3 && StrLower(Trim(nm)) == "file_name"
}

; Every name this workflow defines, in step order — what the Studio offers
; as "values you can use here".
WfVarNames(steps) {
    seen := Map()
    seen.CaseSense := false
    out := []
    for s in steps {
        nm := ""
        switch s[1] {
            case "ask":     nm := WfAskLabel(s)
            case "collect": nm := WfCollectLabel(s)
            case "set", "capture", "waitfile": nm := Trim(s[2])
        }
        if (nm != "" && !seen.Has(nm)) {
            seen[nm] := true
            out.Push(nm)
        }
    }
    return out
}

; {{Name}} references that nothing defines, no built-in covers and no input
; answers. An authoring-time WARNING only — never a block: the reference
; still runs (it stays as written), and a `set` inside an if-branch is
; legitimate. Since the input rule (2026-11-10) every other unknown name IS
; an input, so what is left here are names in the excepted fields only
; (WfInputExcepted: a keys step, a capture command line, a renamefile /
; movefile's file).
;
; Names only, never values: it used to test built-ins by CALLING
; WfBuiltinVar, which reads the clipboard — and now the known folders — at
; authoring time, on every Studio save.
WfUndefinedVars(steps) {
    defined := Map()
    defined.CaseSense := false
    for nm in WfVarNames(steps)
        defined[nm] := true
    for nm in WfValueInputNames(steps)  ; the workflow's inputs — asked, not undefined
        defined[nm] := true
    seen := Map()
    seen.CaseSense := false
    out := []
    for s in steps
        for idx in WfSubstFieldIdx(s[1]) {
            txt := (s.Length >= idx) ? s[idx] : "", pos := 1
            while (at := RegExMatch(txt, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
                nm := m[1]
                ; "{{ }}" names nothing: it stays literal, never a blank-labelled input.
                if !(defined.Has(nm) || seen.Has(nm) || WfIsBuiltinName(nm)
                        || WfStepProvides(s[1], idx, nm) || RegExMatch(nm, "^\s+$")) {
                    seen[nm] := true
                    out.Push(nm)
                }
                pos := at + StrLen(m[0])
            }
        }
    return out
}

; The label an `ask` step is keyed by ("Input" if somehow blank — the
; Studio and the MCP writer both require one at authoring time).
WfAskLabel(s) {
    label := Trim(s[2])
    return label != "" ? label : "Input"
}

; The workflow's INPUTS, in step order: every unique `ask` label, then every
; other input (WfValueInputNames). The loop runner uses this to batch
; inputs (typed-in rows or a CSV whose columns are these labels), a single
; run asks for each up front, and the sheet's input columns are these.
; Mirrored by mcp\voicekit_writer._input_labels (batch validation).
WfAskLabels(steps) {
    seen := Map()
    seen.CaseSense := false
    labels := []
    for s in steps {
        if (s[1] != "ask")
            continue
        l := WfAskLabel(s)
        if !seen.Has(l) {
            seen[l] := true
            labels.Push(l)
        }
    }
    for l in WfValueInputNames(steps)
        if !seen.Has(l) {
            seen[l] := true
            labels.Push(l)
        }
    return labels
}

; Is this input SECRET? True when its label contains "password", "passcode"
; or "passphrase", or the word "PIN", case ignored ("Password", "Password 2",
; "Portal password", "Self-Select PIN"; not "Pinned"). The one rule: a
; secret input is typed into a masked box, its value is never written to a
; sheet, a results file, a journal, the log or the run record, and never
; shown (the Studio's Test list says "(hidden)"). A recorded password box
; becomes an ask step named "Password".
WfIsSecretInput(label) {
    return RegExMatch(label, "i)password|passcode|passphrase|\bpin\b") ? true : false
}

; labels without the secret ones, in order.
WfLabelsWithoutSecrets(labels) {
    out := []
    for l in labels
        if !WfIsSecretInput(l)
            out.Push(l)
    return out
}

; A copy of an inputs Map (label -> value) without the secret inputs; a
; non-object gives an empty Map. What a run hands to anything that writes.
WfInputsWithoutSecrets(vals) {
    out := Map()
    out.CaseSense := false
    if IsObject(vals)
        for k, v in vals
            if !WfIsSecretInput(k)
                out[k] := v
    return out
}

; The non-empty values of the secret inputs in vals, longest first (so a
; value that contains another is hidden whole).
WfSecretValues(vals) {
    out := []
    if IsObject(vals)
        for k, v in vals
            if (WfIsSecretInput(k) && v != "") {
                at := out.Length + 1
                for i, x in out
                    if (StrLen(v) > StrLen(x)) {
                        at := i
                        break
                    }
                out.InsertAt(at, v)
            }
    return out
}

; text with every secret value of the current run (wfRunSecrets) — or of
; vals, a list from WfSecretValues — replaced by "(hidden)", for anything the
; engine logs, records or shows. Unchanged outside a run, or when the run
; has no secret input. A secret under 4 characters (a short PIN) is hidden
; only where it stands as a word of its own: replaced inside other words it
; would garble every line and spell out which letters it is.
WfHideSecrets(text, vals := "") {
    global wfRunSecrets
    if !IsObject(vals)
        vals := wfRunSecrets
    if (!IsObject(vals) || !vals.Length || text = "")
        return text
    for v in vals {
        if (StrLen(v) >= 4)
            text := StrReplace(text, v, "(hidden)", true)
        else
            text := RegExReplace(text, "(?<![\p{L}\p{N}])\Q" StrReplace(v, "\E", "\E\\E\Q") "\E(?![\p{L}\p{N}])", "(hidden)")
    }
    return text
}

; Under a dry run (lib\DryRunShim.ahk loaded) the shim writes every key it
; would have sent to its log, and that log travels to the caller: a secret
; input's value goes there as "(hidden)". A dry run types nothing either
; way. The shim is found by name, like WfFileDryRun — in every other run
; this returns text unchanged.
WfDryRunSafe(text) {
    try {
        if (%"_VkDryRunNote"% is Func)
            return WfHideSecrets(text)
    }
    return text
}

; {{Name}}s that no step defines (not an ask, collect, set, capture or
; waitfile name) and no built-in covers, in step order (fields a, b, c within
; a step), each once. They are INPUTS of the workflow, exactly like an ask
; label — asked up front on a single run, a column of the inputs sheet, a
; column of a batch — only nothing is typed where they are declared: the
; step that uses them does that itself.
;
; History: until 2026-11-10 only a FILL VALUE's names counted (fill types
; them into the right box, so a batch row reached fill steps without an
; `ask` typing it somewhere). The rule is "a {{Column}} is a
; column", so now every substituted field counts — a Type step's
; {{Client}}, a folder's C:\Clients\{{Client}}, a renamed file's
; "{{Client}} W-2" — EXCEPT the fields in WfInputExcepted, and
; {{file_name}} inside a renamefile's new name (WfStepProvides). A
; deliberate change: a workflow that used to type a literal {{x}} now asks
; for x — and so does `set|Braces|{{x}}` (a Set value is a value field: a
; value built from inputs must ask for them). To type braces, set the
; opening pair ALONE — `set|Open|{{` — and write `{{Open}}x}}`: "{{" holds
; no name, and substitution is single-pass, so this types {{x}} and asks
; nothing (the self-test pins the recipe).
; mcp\voicekit_writer._input_labels mirrors this.
WfValueInputNames(steps) {
    defined := Map()
    defined.CaseSense := false
    for nm in WfVarNames(steps)
        defined[nm] := true
    seen := Map()
    seen.CaseSense := false
    out := []
    for s in steps
        for idx in WfSubstFieldIdx(s[1]) {
            if WfInputExcepted(s[1], idx)
                continue
            txt := (s.Length >= idx) ? s[idx] : "", pos := 1
            while (at := RegExMatch(txt, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
                nm := m[1]
                ; "{{ }}" names nothing: it stays literal, never a blank-labelled input.
                if !(defined.Has(nm) || seen.Has(nm) || WfIsBuiltinName(nm)
                        || WfStepProvides(s[1], idx, nm) || RegExMatch(nm, "^\s+$")) {
                    seen[nm] := true
                    out.Push(nm)
                }
                pos := at + StrLen(m[0])
            }
        }
    return out
}

; True for a built-in value name, without reading any of them. THE list of
; built-in names: WfBuiltinVar resolves exactly these, and
; mcp\voicekit_writer._is_builtin_value_name mirrors it — the set below
; (any case) plus every name starting "date:" (any case). {{file_name}} is
; not here: it exists only inside a renamefile step's new name.
WfBuiltinNames() => ["clipboard", "date", "time", "datetime", "selected_file", "selected_files"
    , "downloads", "documents", "desktop"]

WfIsBuiltinName(nm) {
    n := StrLower(nm)
    if (SubStr(n, 1, 5) = "date:")
        return true
    for b in WfBuiltinNames()
        if (n == b)
            return true
    return false
}

; The label a `collect` step saves its value under ("Collected" if somehow
; blank — every authoring surface requires one).
WfCollectLabel(s) {
    label := Trim(s[2])
    return label != "" ? label : "Collected"
}

; Unique `collect` labels in step order — the sheet's output columns.
WfCollectLabels(steps) {
    seen := Map()
    seen.CaseSense := false
    labels := []
    for s in steps {
        if (s[1] != "collect")
            continue
        l := WfCollectLabel(s)
        if !seen.Has(l) {
            seen[l] := true
            labels.Push(l)
        }
    }
    return labels
}

; Copy whatever is selected right now, preserving the user's clipboard.
; err is set when nothing landed on the clipboard (nothing selected, or
; the app puts nothing textual there).
WfCopySelection(&err) {
    err := ""
    text := ClipCapture(() => Send("^c"), 1, &ok)      ; lib\Clip.ahk: restores in a finally
    if !ok
        err := "Nothing was copied — the steps before this one should leave the text selected."
    return text
}

; Ask the user for every `ask` step's answer, in step order, one dialog per
; unique label (case-insensitive — the same label twice is asked once and
; typed at both spots). Returns Map(label -> answer), or "" if the user
; cancelled any dialog. Asks even for `ask` steps inside an if-branch that
; may later be skipped — branch outcomes aren't knowable before the run.
;
; context: one LOCAL line shown above each question ("File 2 of 5: W-2.pdf"
; in the loop's one-pass-per-file mode) — on screen only, never recorded.
; prefill: a Map of earlier answers (the previous file's) that replaces each
; box's starting text, so "the same client for all five" is Enter, Enter
; and "a different one each" is just typing.
WfGatherInputs(steps, context := "", prefill := "") {
    vals := Map()
    vals.CaseSense := false
    Start(label, suggestion) => (IsObject(prefill) && prefill.Has(label)) ? prefill[label] : suggestion
    for s in steps {
        if (s[1] != "ask")
            continue
        label := WfAskLabel(s)
        if vals.Has(label)
            continue
        ; a secret input never takes a suggestion: one stored in an older
        ; workflow would be a password in plain text, offered every run
        ans := WfAskInputDialog(label, Start(label, WfIsSecretInput(label) ? "" : s[3]), context)
        if !IsObject(ans)
            return ""
        vals[label] := ans.text
    }
    for label in WfValueInputNames(steps) {     ; the other inputs (no suggestion of their own)
        if vals.Has(label)
            continue
        ans := WfAskInputDialog(label, Start(label, ""), context)
        if !IsObject(ans)
            return ""
        vals[label] := ans.text
    }
    return vals
}

; Test seam for the loop's one-pass-per-file mode (and the input dialogs it
; opens). "" in every real run. A selftest sets an object:
;   confirm   true/false — answers "Run it once for each file?" (the loop
;             writes what it would have asked to .asked, and .defaultNo)
;   pauseMs   the pause between files, instead of the remembered one
;             (which lives in logs\settings.ini — a test must not depend
;             on it, let alone write it)
;   Answer    optional Func(label, suggestion, context) -> {text} or "" to
;             cancel — stands in for every WfAskInputDialog
; While it is set the loop is quiet like a headless batch (wfRunQuiet), so
; a failing file is a tray note, never a MsgBox that blocks the suite.
global wfFileModeSeam := ""

; One input dialog: label as the prompt, optional prefilled suggestion and
; an optional context line above it (local only). Returns {text: answer} or
; "" on cancel. Deliberately a plain Gui — the engine has no Theme
; dependency — with native controls so Voice Access can click OK/Cancel by
; name; always-on-top because a run's dialogs appear over arbitrary apps.
WfAskInputDialog(label, suggestion := "", context := "") {
    global wfFileModeSeam
    if (IsObject(wfFileModeSeam) && wfFileModeSeam.HasProp("Answer")) {
        f := wfFileModeSeam.Answer                ; fetched, not called as a method: no `this`
        return f(label, suggestion, context)
    }
    result := ""
    d := Gui("+AlwaysOnTop", "VoiceKit — " label)
    d.SetFont("s10", "Segoe UI")
    if (context != "") {
        d.SetFont("s10 bold")
        d.AddText("xm w380", context)
        d.SetFont("s10 norm")
    }
    d.AddText("xm w380", label ":")
    ; A secret input (a password) is typed into a masked box.
    ed := d.AddEdit("xm y+8 w380" (WfIsSecretInput(label) ? " Password" : ""), suggestion)
    btnOK := d.AddButton("xm y+14 w120 Default", "OK")
    btnCancel := d.AddButton("x+8 w120", "Cancel")
    btnOK.OnEvent("Click", (*) => (result := {text: ed.Value}, d.Destroy()))
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ; Capture the HWNDs BEFORE Show: the dialog can be answered/destroyed
    ; the instant it appears (voice click, fast Enter), and a property read
    ; on a destroyed Gui throws "Gui has no window" — which would pop an
    ; error dialog and hang the run. Raw hwnds stay safe to pass around:
    ; WinWaitClose on an already-gone window just returns.
    hwnd := d.Hwnd, edHwnd := ed.Hwnd
    d.Show()
    try {
        WinActivate("ahk_id " hwnd)
        ControlFocus(edHwnd, "ahk_id " hwnd)
    }
    ; Wait for the dialog, but let the abort hook close it: in the loop's
    ; "ask me before each run" mode, clicking Stop Looping while a question
    ; is up should end things right there — a quiet cancel.
    while WinExist("ahk_id " hwnd) {
        if WfAborted() {
            try d.Destroy()
            break
        }
        Sleep(100)
    }
    return result
}

; Evaluate an `if` step. Format: if|<window>|<element>|<condType>.
; Returns {err, val}: a non-empty err (unknown condition) stops the run;
; otherwise val is the boolean result. Conditions are deterministic state
; tests only (window present / accessible element present), no guessing.
WfEvalCond(s) {
    win := s[2], name := s[3], cond := (s.Length >= 4) ? s[4] : ""
    ; An empty window would make WinExist("") match the LAST-FOUND window
    ; (whatever the previous step touched) and silently take the wrong branch.
    if (Trim(win) = "")
        return {err: "This step has no window to check.", val: false}
    switch cond {
        case "winexists":        return {err: "", val: (WinExist(win) != 0)}
        case "winnotexists":     return {err: "", val: (WinExist(win) = 0)}
        case "elementexists":    return {err: "", val: WfElementPresent(win, name)}
        case "elementnotexists": return {err: "", val: !WfElementPresent(win, name)}
        case "textvisible":      return {err: "", val: WfTextVisible(win, name)}
        case "textnotvisible":   return {err: "", val: !WfTextVisible(win, name)}
        case "clipboardchanged":
            ; Needs a "before" to compare against, which only a wait has —
            ; an `if` has no baseline, so this is a waitfor-only condition.
            return {err: "'clipboard changed' only works on a Wait-until step, not an If.", val: false}
    }
    return {err: "Unknown condition: " cond, val: false}
}

; True if `text` appears anywhere in the window — the loose test that answers
; "did the search return anything?", where an exact element NAME can't.
WfTextVisible(win, text) {
    hwnd := WinExist(win)
    if (!hwnd || Trim(text) = "")
        return false
    ; Cheap first: classic Win32 controls hand over their captions in one
    ; call, no accessibility tree walk needed. VISIBLE controls only: v2's
    ; DetectHiddenText defaults to On, and Win32 apps often pre-create a
    ; hidden "No results found" static — which made `if textvisible` true
    ; and `waitfor textnotvisible` time out while nothing was showing. The
    ; setting is thread-local; the caller's is put back either way.
    prevHidden := A_DetectHiddenText
    DetectHiddenText(false)
    try {
        if InStr(WinGetText("ahk_id " hwnd), Trim(text))
            return true
    } catch {
        ; window gone mid-check — fall through to the tree walks
    } finally {
        DetectHiddenText(prevHidden)
    }
    ; Then both accessibility trees, splitting one budget between them — a
    ; browser answers only over UIA, a desktop app usually only over MSAA.
    if AccTextPresent(hwnd, text, 350)
        return true
    return UiaAvailable() ? UiaTextPresent(hwnd, text, 350) : false
}

; ============================================================
;  Waiting for something to HAPPEN, instead of guessing at ms.
;
;  A `wait` step is a bet that the app will be ready in N
;  milliseconds — hand-tuned, and wrong on a slower morning. A
;  `waitfor` step blocks until the thing it names is actually
;  true, then continues immediately, and FAILS with a message
;  naming what never happened instead of typing into the void.
;
;  On disk: waitfor|<window>|<element or text>|<condType>[,<seconds>]
;  The condition vocabulary is shared with `if` (WfEvalCond), so
;  anything testable is also waitable. Seconds default to 10, and
;  live in paramC beside the condType — paramC is already the
;  comma-delimited "typed extra" slot (click coords, drag paths).
; ============================================================

; Block until the condition holds. Returns "" once it does, or the reason it
; never did. Aborts (Stop Looping) come back as an error the caller suppresses,
; exactly like a WfWinWait timeout does.
WfWaitFor(win, name, cond, timeoutSec) {
    deadline := A_TickCount + Round(timeoutSec * 1000)
    ; The clipboard test is the one condition with memory: "changed" is
    ; relative to whatever was on it when this step began.
    before := (cond = "clipboardchanged") ? A_Clipboard : ""
    loop {
        if (cond = "clipboardchanged") {
            if (A_Clipboard !== before)
                return ""
        } else {
            r := WfEvalCond(["waitfor", win, name, cond])
            if (r.err != "")
                return r.err                ; authoring error, not a timeout
            if r.val
                return ""
        }
        if (A_TickCount >= deadline)
            return WfWaitForTimeoutMsg(cond, win, name, timeoutSec)
        if !WfSleep(150)                    ; abort-aware: false = run stopped
            return "Stopped."
    }
}

; Say what never happened. This message IS the feature — the old failure mode
; was typing into a window that never became ready and never saying why.
WfWaitForTimeoutMsg(cond, win, name, secs) {
    switch cond {
        case "elementexists":
            return "Waited " secs "s but `"" name "`" never appeared in  " win
        case "elementnotexists":
            return "Waited " secs "s but `"" name "`" never went away in  " win
        case "winexists":     return "Waited " secs "s but this window never opened:  " win
        case "winnotexists":  return "Waited " secs "s but this window never closed:  " win
        case "textvisible":
            return "Waited " secs "s but the text `"" name "`" never appeared in  " win
        case "textnotvisible":
            return "Waited " secs "s but the text `"" name "`" never went away in  " win
        case "clipboardchanged":
            return "Waited " secs "s but nothing new was copied to the clipboard."
    }
    return "Waited " secs "s but the condition never came true."
}

; Split a waitfor step's paramC ("<condType>[,<seconds>]") into both parts.
; Junk seconds fall back to the 10 s default rather than failing the step.
WfWaitParts(c) {
    parts := StrSplit(c, ",")
    cond := parts.Length ? Trim(parts[1]) : ""
    secs := 10
    if (parts.Length >= 2 && IsNumber(Trim(parts[2])) && Number(Trim(parts[2])) > 0)
        secs := Number(Trim(parts[2]))
    return {cond: cond, secs: secs}
}

; True if an accessible element named `name` is present in window `win`.
; A condition is a point-in-time snapshot, so use a short budget — not the
; click path's 3 s wait-for-late-render budget, which would stall every
; absent-element check (painful inside a loop) for ~3 s per pass. The budget
; is SPLIT between the two trees rather than doubled, so adding the UIA half
; costs nothing in wall-clock.
;
; Each round is ONE look in each tree, then a short pause — not a 350 ms
; retry loop in MSAA before UIA is even asked. The answer here is only
; "present or not", so the order can't change WHICH element matches; the
; old shape just made a browser (which answers only over UIA) pay ~0.5 s of
; futile MSAA sleeps per check, and a `waitfor elementexists` re-test only
; every ~0.85 s instead of every poll. (WfFindElement below keeps its
; 400 ms MSAA head start on purpose: there the winner IS the element that
; gets clicked, and recorded desktop workflows must keep matching MSAA's.)
WfElementPresent(win, name, budgetMs := 700) {
    hwnd := WinExist(win)
    if !hwnd
        return false
    name := Trim(name)          ; see WfFindElement
    deadline := A_TickCount + budgetMs
    loop {
        ; A huge MSAA tree must not eat the whole budget before UIA looks.
        if IsObject(AccFindOnce(hwnd, name, Min(deadline, A_TickCount + budgetMs // 2)))
            return true
        if IsObject(WfUiaRect(hwnd, name, 0))            ; 0 = a single attempt
            return true
        if (A_TickCount >= deadline || WfAborted())
            return false
        Sleep(150)
    }
}

; ============================================================
;  Finding an element: MSAA first, UIA second.
;
;  Acc.ahk was the engine's only pair of eyes, which was fine
;  until it wasn't: current Chrome exposes no page content over
;  MSAA, so every named click inside a web page failed with
;  "Couldn't find anything named ..." — including workflows that
;  used to work. UIA sees those pages in full.
;
;  Acc still goes first, because recorded desktop workflows were
;  built against the names IT reports and must keep matching them.
;  But the two are INTERLEAVED in short passes rather than run
;  back to back: a straight "3 s of Acc, then 3 s of UIA" would
;  make every browser click pay three seconds of futile MSAA
;  walking before it could succeed, and would double the wait
;  before a genuinely missing element is reported. Alternating
;  keeps the total budget at the 3 s it always was.
;
;  BROWSERS get a shorter MSAA turn (2026-09-30). A desktop window keeps
;  the 400 ms head start, whose retry sleeps are what let a late-rendering
;  desktop control be matched by MSAA before UIA answers. Chromium's MSAA
;  tree holds only its own chrome (tabs, toolbar, caption buttons), which
;  is drawn before the page — so ONE walk per round answers everything
;  MSAA will ever answer there, and the retries were pure delay: measured
;  against the pretend browser in tests\engine-hybrid-selftest-target.ahk,
;  a UIA-only button took ~580 ms to find, nearly all of it futile MSAA
;  sleeping (~45 ms after). MSAA still goes first every round, so anything
;  already on screen that it can see (a recorded "Reload" or tab name —
;  or, in Firefox, which does publish page content over MSAA, the page)
;  matches exactly as before. What changes is only an element that
;  renders during what used to be MSAA's retry sleep: UIA may now answer
;  for it first. That is the tradeoff desktop windows keep refusing.
; ============================================================

; True for a top-level window whose page content MSAA can't be relied on
; to show: Chromium (Chrome, Edge — and Electron apps, which share the
; class) and Firefox. Only used to PACE the lookup, never to skip a tree.
WfIsBrowserWindow(hwnd) {
    try {
        root := DllCall("GetAncestor", "ptr", hwnd, "uint", 2, "ptr") || hwnd   ; GA_ROOT
        cls := WinGetClass("ahk_id " root)
        return (cls = "Chrome_WidgetWin_1" || cls = "MozillaWindowClass")
    }
    return false
}

; The screen rect of the element named `name` in window `win`, or "".
; The needle is trimmed: a stray space typed around a name can't match any
; element in either tree (MSAA's walk already trimmed; UIA's exact-match
; condition did not).
WfFindElement(win, name, budgetMs := 3000) {
    hwnd := WinExist(win)
    name := Trim(name)
    if (!hwnd || name = "")
        return ""
    deadline := A_TickCount + budgetMs
    web := WfIsBrowserWindow(hwnd)
    loop {
        if web {        ; one MSAA walk (browser chrome is already drawn)
            if IsObject(loc := AccFindOnce(hwnd, name, Min(deadline, A_TickCount + 400)))
                return loc
        } else if IsObject(loc := AccFindByName(hwnd, name, 400))
            return loc
        if IsObject(loc := WfUiaRect(hwnd, name, 400))
            return loc
        if (A_TickCount >= deadline || WfAborted())
            return ""
    }
}

; The UIA half: the rect of the first element of that Name that HAS one.
; A zero rect means collapsed/offscreen, which is unclickable — and it is
; also how the label-vs-input trap shows up, so when the first match has no
; rect the other matches get a look before giving up.
WfUiaRect(hwnd, name, budgetMs := 400) {
    name := Trim(name)
    if !UiaAvailable()
        return ""
    el := UiaFind(hwnd, name, budgetMs)
    if (el && IsObject(r := UiaRect(el)))
        return r
    if !el
        return ""
    for e in UiaFindAll(hwnd, name, 0, 8)
        if IsObject(r := UiaRect(e))
            return r
    return ""
}

; ============================================================
;  Finding a named element NEAR where it was recorded.
;
;  A recorded click stores the element's name AND the spot it was
;  clicked at. The name says which thing; the spot says which one
;  of several things with that name, and where inside it. So when
;  several elements share a name (two "Edit" buttons, a row and a
;  heading with the same client name), the one at the recorded
;  spot wins, and failing that the nearest.
;
;  Same pacing as WfFindElement: MSAA first (the 400 ms turn with
;  retries for a desktop window, one walk for a browser), then UIA,
;  repeated until the budget runs out. What differs is only which
;  match is chosen. A first match that contains the point costs
;  nothing extra; a match elsewhere makes the MSAA walk run to its
;  end (or its 400 ms) and asks UIA for its matches too, so a
;  same-named element at the spot that only UIA can see (a link on
;  a web page beside a browser tab MSAA listed first) still wins.
; ============================================================

; {loc, at, several} for the element named `name` in window `win` chosen by
; the screen point (px, py), or "" when neither tree has a match in time.
; at: its rectangle contains the point. several: it was the nearest of two
; or more matches, none of which contained the point.
WfFindElementNear(win, name, px, py, budgetMs := 3000) {
    hwnd := WinExist(win)
    name := Trim(name)
    if (!hwnd || name = "")
        return ""
    deadline := A_TickCount + budgetMs
    web := WfIsBrowserWindow(hwnd)
    loop {
        if IsObject(r := WfNearRound(hwnd, name, px, py, web, budgetMs > 0 ? deadline : 0))
            return r
        if (A_TickCount >= deadline || WfAborted())
            return ""
    }
}

; One round of WfFindElementNear: one MSAA turn, then one UIA turn.
; deadline 0 = a single round (the long wait's), which gets the full turn.
; A container never counts as the match, in either tree (AccIsContainer,
; WfUiaIsContainer): a window, client, dialog, pane or document is named
; after a window's or a page's title (old recordings hold the page title or
; "Chrome Legacy Window"), a list, table or tree after its label, and
; "found" there would click whatever control or row sits at the spot in it.
WfNearRound(hwnd, name, px, py, web, deadline) {
    if web {            ; one MSAA walk (browser chrome is already drawn)
        turnEnd := A_TickCount + 400
        acc := AccNodesNear(hwnd, name, deadline ? Min(deadline, turnEnd) : turnEnd, px, py)
    } else {            ; AccFindByName's turn: walk, and retry every 250 ms for 400 ms
        turnEnd := A_TickCount + 400
        loop {
            acc := AccNodesNear(hwnd, name, turnEnd, px, py)
            if (acc.Length || A_TickCount > turnEnd)
                break
            Sleep(250)
        }
    }
    ; A rect already listed is the same thing seen twice — MSAA lists every
    ; Win32 control as its window object AND its client object, same name,
    ; same rect — and must not count as "several things have that name".
    accRects := []
    for nd in acc {
        if WfRectHas(nd.loc, px, py)
            return {loc: nd.loc, at: true, several: false}
        if !WfRectListed(accRects, nd.loc)
            accRects.Push(nd.loc)
    }
    ; UIA is asked even when MSAA has matches elsewhere. Its first match is
    ; one call; only when that one is not at the spot are all of them read.
    ; With MSAA matches in hand there is no point retrying UIA for 400 ms.
    uiaRects := []
    if UiaAvailable() {
        el := UiaFind(hwnd, name, accRects.Length ? 0 : 400)
        if el {
            r := WfUiaIsContainer(el) ? "" : UiaRect(el)
            if (IsObject(r) && WfRectHas(r, px, py))
                return {loc: r, at: true, several: false}
            for e in UiaFindAll(hwnd, name, 0, 64) {
                if (WfUiaIsContainer(e) || !IsObject(r2 := UiaRect(e)))
                    continue
                if WfRectHas(r2, px, py)
                    return {loc: r2, at: true, several: false}
                if !WfRectListed(uiaRects, r2)
                    uiaRects.Push(r2)
            }
            if (!uiaRects.Length && IsObject(r))
                uiaRects.Push(r)
        }
    }
    ; Nothing at the spot: MSAA's matches if it had any (the tree recorded
    ; desktop workflows were built against), else UIA's — the nearest wins,
    ; ties to the earlier.
    cands := accRects.Length ? accRects : uiaRects
    if !cands.Length
        return ""
    best := 1, bestD := WfRectDist2(cands[1], px, py)
    k := 2
    while (k <= cands.Length) {
        if ((d := WfRectDist2(cands[k], px, py)) < bestD)
            best := k, bestD := d
        k += 1
    }
    return {loc: cands[best], at: false, several: cands.Length >= 2}
}

; True when `list` already holds a rect identical to r.
WfRectListed(list, r) {
    for q in list
        if (q.x = r.x && q.y = r.y && q.w = r.w && q.h = r.h)
            return true
    return false
}

; True when the screen point lies inside rect r ({x, y, w, h}).
WfRectHas(r, px, py) {
    return px >= r.x && px < r.x + r.w && py >= r.y && py < r.y + r.h
}

; The squared distance from the point to the nearest pixel of rect r
; (0 inside it).
WfRectDist2(r, px, py) {
    dx := px < r.x ? r.x - px : (px > r.x + r.w - 1 ? px - (r.x + r.w - 1) : 0)
    dy := py < r.y ? r.y - py : (py > r.y + r.h - 1 ? py - (r.y + r.h - 1) : 0)
    return dx * dx + dy * dy
}

; Where a click on rect r lands when r contains the recorded point: that
; point, pulled at least 2 px inside the rect, with the usual jitter around
; it, clamped inside the rect again. A rect too small for a 2 px margin
; (under 5 px) is clicked at its centre on that axis. jitterPx 0 = exact.
; Returns {x, y}.
WfSpotPoint(r, px, py, jitterPx := 0) {
    return {x: WfSpotAxis(r.x, r.w, px, jitterPx), y: WfSpotAxis(r.y, r.h, py, jitterPx)}
}

WfSpotAxis(lo, extent, p, jitterPx) {
    a := lo + 2, b := lo + extent - 3
    if (a > b)
        return lo + extent // 2
    v := Min(Max(p, a), b)
    if (jitterPx > 0)
        v := Min(Max(v + UiaJitter(jitterPx, extent), a), b)
    return v
}

; A name as compared at the recorded spot: trimmed, runs of white space as
; one space, lower case.
WfNameKey(s) => StrLower(Trim(RegExReplace(s, "\s+", " ")))

; True when a UIA element is a container rather than a thing to click: a
; Document, Window or Pane (control types 50030 / 50032 / 50033) or a List,
; DataGrid, Table or Tree (50008 / 50028 / 50036 / 50023) — the UIA side of
; AccIsContainer, and the same types the recorder refuses.
WfUiaIsContainer(el) {
    ct := UiaControlType(el)
    return ct = 50030 || ct = 50032 || ct = 50033
        || ct = 50008 || ct = 50028 || ct = 50036 || ct = 50023
}

; May the engine act at screen point (px, py) on behalf of window `win`?
; True only when the top-level window under the point (the one a click
; there would reach) belongs to win's process and NOT to this script's
; process. Another program on top, a VoiceKit window (the loop's Stop bar, a
; note) or a point outside the app is false.
WfSpotOwned(win, px, py) {
    try wpid := WinGetPID(win)
    catch
        return false
    pt := (py << 32) | (px & 0xFFFFFFFF)
    h := DllCall("WindowFromPoint", "int64", pt, "ptr")
    top := h ? DllCall("GetAncestor", "ptr", h, "uint", 2, "ptr") : 0     ; GA_ROOT
    if !top
        return false
    tpid := 0
    DllCall("GetWindowThreadProcessId", "ptr", top, "uint*", &tpid)
    return tpid = wpid && tpid != DllCall("GetCurrentProcessId", "uint")
}

; Is the thing at the recorded spot the thing the step names? Asked only
; after the name search came up empty. The spot counts only when the
; top-level window under it belongs to the step window's process and NOT to
; this script's process: another program on top, a VoiceKit window (the
; loop's Stop bar, a note) or a point now outside the app is "something
; else" — and no point lookup is ever made on a window of this process (the
; Studio's Test runs the engine inside the Studio). Then the element at the
; point and up to three parents are read in each tree (a point lookup may
; answer with the text inside a button, or in Chrome with an ancestor). A
; container is never a candidate (AccIsContainer / WfUiaIsContainer: a
; window, panel or page is named after its title — a popup titled like a
; client must not vouch for its Delete button — and a list's label must not
; vouch for whichever row is now at the spot), and the walk stops at the
; top-level window. True only for the SAME name —
; a row or a tab with another name at the spot is never accepted for a named
; step: in an office that name is another client, another file, another
; year.
WfSpotHasName(win, name, px, py) {
    want := WfNameKey(name)
    if (want = "" || !WfSpotOwned(win, px, py))
        return false
    node := AccFromPoint(px, py)
    hops := 0
    while (IsObject(node) && hops <= 3) {
        if AccIsContainer(node.acc, node.child) {
            w := AccWindowOf(node.acc)
            if (w && DllCall("GetAncestor", "ptr", w, "uint", 2, "ptr") = w)
                break                   ; the top-level window (or its client area)
        } else if (WfNameKey(AccName(node.acc, node.child)) == want)
            return true
        node := AccParent(node)
        hops += 1
    }
    el := UiaElementAtPoint(px, py)
    hops := 0
    while (el && hops <= 3) {
        if UiaIsWindowRoot(el)
            break
        if (!WfUiaIsContainer(el) && WfNameKey(UiaName(el)) == want)
            return true
        el := UiaParent(el)
        hops += 1
    }
    return false
}

; ============================================================
;  Reading a named box: `collect|<label>|<element name>|`.
;
;  The same two trees, the same order, the same 3 s budget as a
;  click. It used to be MSAA only (AccValueByName), so a collect
;  inside a web page — the read half of any fill-and-verify or
;  extraction workflow — always failed with "Couldn't find a box".
;
;  Semantics kept from the MSAA-only version, deliberately:
;  - A value found by MSAA wins. MSAA goes first every round, so a
;    recorded desktop workflow reads exactly the box it always did.
;  - Found-but-EMPTY is a legitimate empty box, not a failure — but
;    only at the deadline: until then the lookup keeps trying, in
;    case the box fills in late (the 3 s it always waited).
;  - Not found at all is a step failure.
;
;  The UIA half asks for the EDIT of that name (UiaFindEdit), never
;  the first element of that name: on real web forms the label and
;  the input share their accessible name and the label comes first,
;  so a plain find reads the label. It reads with UiaValueOnly — no
;  Name fallback, which would hand back the needle itself. When no
;  Edit carries the name, any same-named element WITH a ValuePattern
;  counts (a combo box, a spinner); one without a ValuePattern (a
;  label, a button) does not — there is no box there to read.
; ============================================================

; {found, value} for the box named `name` in window hwnd.
WfFieldValue(hwnd, name, budgetMs := 3000) {
    name := Trim(name)
    if (!hwnd || name = "")
        return {found: false, value: ""}
    deadline := A_TickCount + budgetMs
    web := WfIsBrowserWindow(hwnd)
    foundEmpty := false
    loop {
        ; MSAA: a same-named element WITH a value wins at once; one with
        ; only an empty value (or a label sharing the name) is remembered.
        if web {        ; one walk per round, as in WfFindElement
            node := AccNodeOnce(hwnd, name, Min(deadline, A_TickCount + 400), true, &foundEmpty)
            if IsObject(node)
                return {found: true, value: AccValue(node.acc, node.child)}
        } else {
            r := AccValueByName(hwnd, name, 400)
            if (r.found && r.value != "")
                return r
            if r.found
                foundEmpty := true
        }
        r := WfUiaFieldValue(hwnd, name)
        if (r.found && r.value != "")
            return r
        if r.found
            foundEmpty := true
        if (A_TickCount >= deadline || WfAborted())
            return {found: foundEmpty, value: ""}
        if web
            Sleep(150)
    }
}

; The UIA half of WfFieldValue: one look, no retries (the caller paces).
WfUiaFieldValue(hwnd, name) {
    if !UiaAvailable()
        return {found: false, value: ""}
    if (el := UiaFindEdit(hwnd, name, 0)) {
        v := UiaValueOnly(el, &has)
        if has
            return {found: true, value: v}
    }
    for el in UiaFindAll(hwnd, name, 0, 8) {
        v := UiaValueOnly(el, &has)
        if has
            return {found: true, value: v}
    }
    return {found: false, value: ""}
}

; ============================================================
;  Filling a box by its label: `fill|<window>|<label>[#N]|<value>`.
;
;  The write half of fill-and-verify (an office typing invoice
;  figures into a web app's input screens, one batch row per
;  client). Clicking a box and typing into it was always possible;
;  what was not was KNOWING it worked — a click that missed, a
;  pop-up that stole the focus, a box that rejected or trimmed the
;  value all looked exactly like success. So a fill:
;
;  1. FINDS the input by its accessible name (what a screen reader
;     announces — for a web form, its <label>). UIA first, and only
;     the INPUT kinds: Edit, ComboBox (an editable one — its inner
;     Edit is the same box and is not counted twice), Spinner (a
;     number box). Never the Text label that shares the name (the
;     label-vs-input trap). Not Document either: a browser page's
;     root IS a Document, named after the page, so a label that
;     happened to match the page title would select-all the whole
;     page. MSAA is the fallback, for desktop inputs only it can see
;     (role editable text / combo / spin button — the same filter).
;     "Amount#2" = the 2nd input labelled Amount in tree order;
;     "##" writes a literal "#". Several matches and no #N: the FIRST
;     is filled and the run log says so. 3 s budget, abort-aware.
;     OR by the text before it — `after "Insurance"` (WfFillAfterFind):
;     the label then never has to match the box's own name.
;  2. Refuses a DISABLED box, before anything is typed.
;  3. CLICKS it for real (UiaClickEl: only on its visible part, scroll-
;     into-view rescue, refuses when hidden or covered). Only when there
;     is nowhere visible to click (never when something covers it)
;     does it set the value through UIA's ValuePattern instead — a
;     rescue, not the default: a set skips the app's own keyboard and
;     validation handlers, which matters in form software.
;  4. FOCUS GATE, before any keystroke: the keyboard focus must be ON
;     that box (or a child of it — a combo's inner edit). Otherwise
;     nothing is typed and the step fails: a readback alone can pass
;     while the text went into a different box (measured once, see
;     lib\Browser.ahk BrowserTypeVerified).
;  5. ^a, then SendText. No {Esc}: it reverts a cell being edited in
;     some apps and closes dialogs in others. A browser's autofill
;     drop-down does not take the keyboard focus, so it can't eat
;     the typing; if one ever does, the focus gate refuses (nothing
;     typed) and a `keys|{Esc}` step before the fill is the fix.
;  6. READS IT BACK (ValuePattern; select-all + copy, clipboard kept,
;     for a box without one) and compares with WfFillMatches, retried
;     for a second so a box that reformats as you type can settle.
;     A password box is filled but never read back — noted in the log.
;
;  PRIVACY: values may be client data (an SSN, an amount). No
;  failure reason and no log note ever contains the value; the local
;  popup (WfRunFail's detail) may show typed vs held, because the
;  person at THIS machine is the one who can fix it. Steps are still
;  logged as written, so a batch's {{SSN}} stays a placeholder — a
;  value written literally into a step is part of the workflow, like
;  a Type text step's.
; ============================================================

; Self-tests only: true skips the UIA half so the MSAA fallback can be proved
; against a real classic edit (Win32 controls show up in BOTH trees, so no
; ordinary control is MSAA-only). Never set in production.
global wfFillUiaOff := false

; A fill label -> {name, occ, explicit, err, anchors}. "Amount#2" -> Amount,
; 2nd input. "##" is a literal "#" ("Line ##4" is the label "Line #4"), and a
; single "#" not followed by digits at the end is literal too ("Box #A").
; Spaces before the "#N" are dropped with the rest of the trim. anchors is []
; for a label — see WfFillAfterLabel for the `after "..."` form.
; Mirrored by mcp\voicekit_writer.fill_label (same table in both tests).
WfFillLabel(raw) {
    s := Trim(raw)
    ; [ \t\n\r\f], not \s: Python's \s also takes a vertical tab, and the
    ; writer's mirror (_fill_after_label) must parse exactly this.
    if RegExMatch(s, "i)^after[ \t\n\r\f]*`"")
        return WfFillAfterLabel(s)
    occ := 1, explicit := false
    ; An ODD run of # before the trailing digits: the last one is the
    ; separator, the rest are ## pairs. An even run is all pairs — literal.
    if (RegExMatch(s, "^(.*?)(#+)(\d+)$", &m) && Mod(StrLen(m[2]), 2) = 1) {
        occ := StrLen(m[3]) > 6 ? 999999 : Integer(m[3])
        explicit := true
        s := m[1] SubStr(m[2], 2)
    }
    name := Trim(StrReplace(s, "##", "#"))
    err := ""
    if (name = "")
        err := "This fill step has no label — give the input's label as it appears on screen."
    else if (explicit && occ < 1)
        err := "`"#0`" isn't an input number — count from #1 (the first input with that label)."
    return {name: name, occ: occ, explicit: explicit, err: err, anchors: []}
}

; The RELATIVE form (2026-10-12): the box is found by the text BEFORE it, for
; a page whose boxes all carry one accessible name (a tax app named every
; input "expanded detail input"):
;     after "Insurance"                   the first input after that text
;     after "Deductions" > "Insurance"    "Insurance" after "Deductions"
;     after "Insurance"#2                 the 2nd input after it
; Each text is in double quotes (so it can hold > or # freely — no ##
; escaping inside quotes) and can't contain a double quote. name is the
; canonical spelling, anchors the texts; on an error name is the trimmed
; input and anchors is []. The error texts never repeat the label (a
; {{Name}} filled in could be client data).
WfFillAfterLabel(s) {
    out := {name: s, occ: 1, explicit: false, err: "", anchors: []}
    RegExMatch(s, "i)^after[ \t\n\r\f]*", &m)
    rest := SubStr(s, m.Len + 1)            ; starts at the first quote
    anchors := []
    loop {
        if !RegExMatch(rest, "^`"([^`"]*)`"[ \t\n\r\f]*", &q) {
            out.err := (SubStr(rest, 1, 1) = "`"")
                ? "A quote in this fill label is never closed — write after `"Insurance`" "
                . "(a double quote can't be part of the text itself)."
                : "`"after`" needs its text in double quotes — after `"Insurance`", or "
                . "after `"Deductions`" > `"Insurance`"."
            return out
        }
        a := Trim(q[1])
        if (a = "") {
            out.err := "An after `"`" in this fill label is empty — put the text that comes "
                . "just before the box between the quotes."
            return out
        }
        anchors.Push(a)
        rest := SubStr(rest, q.Len + 1)
        if (rest = "")
            break
        if (SubStr(rest, 1, 1) = ">") {
            rest := LTrim(SubStr(rest, 2))
            if (rest = "") {
                out.err := "This fill label ends with `">`" — follow it with the next quoted "
                    . "text: after `"Deductions`" > `"Insurance`"."
                return out
            }
            continue
        }
        if RegExMatch(rest, "^#(\d+)\z", &n) {         ; \z: PCRE's $ also passes a final CR/LF
            out.occ := StrLen(n[1]) > 6 ? 999999 : Integer(n[1])
            out.explicit := true
            if (out.occ < 1) {
                out.err := "`"#0`" isn't an input number — count from #1 (the first input "
                    . "after the text)."
                return out
            }
            break
        }
        out.err := "Unexpected text after a quoted part of this fill label — chain texts with > "
            . "(after `"Deductions`" > `"Insurance`"), end with #2 to pick the 2nd box, and "
            . "leave double quotes out of the text itself."
        return out
    }
    name := "after"
    for i, a in anchors
        name .= (i = 1 ? " " : " > ") "`"" a "`""
    out.name := name, out.anchors := anchors
    return out
}

; Put `value` into the input labelled `label` in window `win` and check it
; took. Returns {err, detail, notes}: err "" on success; detail is for the
; LOCAL popup only (may show values); notes go to the run log (never values).
; shownWin / shownLabel: the step AS WRITTEN, used to name the box in any
; message (a {{Name}} filled in could carry client data).
WfFill(win, label, value, shownWin := "", shownLabel := "") {
    global wfFillAfterBudgetMs
    r := {err: "", detail: "", notes: []}
    lab := WfFillLabel(label)
    shown := WfFillLabel(shownLabel != "" ? shownLabel : label)
    ; How every message names the box: `input labelled "Amount" #2`, or for
    ; the relative form `input after "Deductions" > "Insurance" #2`.
    q := "`"" shown.name "`"" (shown.explicit ? " #" shown.occ : "")
    box := shown.anchors.Length ? "input " shown.name (shown.explicit ? " #" shown.occ : "")
        : "input labelled " q
    shownWin := (shownWin != "") ? shownWin : win
    if (lab.err != "") {
        r.err := lab.err
        return r
    }
    ; SendText turns a line break into Enter — which submits a web form.
    if RegExMatch(value, "[\r\n]") {
        r.err := "The value for the " box " has a line break in it. A fill types "
            . "one line (a line break would press Enter, which can submit the form) — use a "
            . "Type text step for multi-line text."
        return r
    }
    if (Trim(win) = "") {
        r.err := "This fill step has no window."
        return r
    }
    if (!WinExist(win) && !WfWinWait(win, 10))        ; same grace as click
        return (r.err := "Window not found: " shownWin, r)
    try WinActivate(win)
    if !WfSleep(400)
        return (r.err := "Stopped.", r)
    if !(hwnd := WinExist(win))
        return (r.err := "Window not found: " shownWin, r)

    if lab.anchors.Length {             ; after "..." — found by the text before it
        f := WfFillAfterFind(hwnd, lab, shown, shownWin, box
            , wfFillAfterBudgetMs > 0 ? wfFillAfterBudgetMs : 3000)
        for note in f.notes
            r.notes.Push(note)
        if !f.found
            return (r.err := WfAborted() ? "Stopped." : f.reason, r)
        return WfFillUia(f.el, value, box, r)
    }
    f := WfFillFind(hwnd, lab.name, lab.occ)
    if !f.found {
        if WfAborted()
            r.err := "Stopped."
        else if (f.count > 0)
            r.err := "Only " f.count " input" (f.count = 1 ? " is" : "s are") " labelled `"" shown.name
                . "`" in that window — #" lab.occ " asks for input number " lab.occ "."
        else if f.sawName
            r.err := "No input labelled " q " in  " shownWin "  — something there IS named that, but "
                . "it isn't a box you can type into (a label or a button). Point Pick element at the "
                . "box itself to get its own name."
        else
            r.err := "No input labelled " q " in  " shownWin "  — the label must match the box's "
                . "accessible name exactly (Pick element on the box shows it). Web pages only build "
                . "what's near the screen: scroll to it, or add a Wait-until step first."
        return r
    }
    if (f.count > 1 && !lab.explicit)
        r.notes.Push(f.count " inputs are labelled `"" shown.name "`" — filled the FIRST. Write `""
            . shown.name "#2`" (and so on) in the label to pick another.")
    return (f.kind = "uia") ? WfFillUia(f.el, value, box, r) : WfFillAcc(f.node, value, box, r)
}

; The UIA half of WfFill, from "found it" on. box names the input in every
; message (`input labelled "Amount"`) — never the value.
WfFillUia(el, value, box, r) {
    if !UiaEnabled(el)
        return (r.err := "The " box " is disabled — nothing was typed.", r)
    pw := UiaIsPassword(el)
    ; why never names other windows or programs (safe for the run record);
    ; detail does, so it goes to the LOCAL popup only.
    if UiaClickEl(el, WfClickJitter(), "Left", 1, &why, &cdetail) {
        gate := WfFillFocusGate(el)
        if !gate.ok
            return WfFillGateFail(box, gate.desc, r)
        WfFillType(value)
    } else if (InStr(why, "nowhere visible to click") = 1 && UiaSetValue(el, value)) {
        ; Nowhere to click (virtualized / collapsed) but the box takes a value
        ; directly: set it, and let the readback decide whether that counted.
        ; Only for THAT refusal: a box something else COVERS ("something
        ; else is in the way" — a pinned header, a dialog) is a page the user
        ; can't see the box on, and setting it behind their back would hide
        ; the very problem the refusal names (2026-10-14).
        r.notes.Push("the " box " had nowhere to click, so its value was set "
            . "directly through UI Automation — no keystrokes reached the app")
        Sleep(200)
    } else {
        r.detail := cdetail
        return (r.err := "Couldn't click the " box ": " why, r)
    }
    if pw {
        r.notes.Push("the " box " is a password box — filled, not verified (a password box can't be read back)")
        Sleep(150)
        return r
    }
    ReadUia(&readable) {
        v := UiaValueOnly(el, &has)
        if has {
            readable := true
            return v
        }
        ; No ValuePattern: select-all + copy, the user's clipboard put back.
        ; Only after the gate proved the focus is on this box — so the copy
        ; reads THIS box, not whichever control has focus.
        ; Nothing copied means "couldn't read it" — unless the box was being
        ; CLEARED, where an empty box copies nothing too.
        text := ClipCapture(() => (Send("^a"), Sleep(50), Send("^c")), 1, &copied)
        readable := copied || value = ""
        return text
    }
    return WfFillVerify(ReadUia, value, box, r)
}

; The MSAA half of WfFill: a desktop input only MSAA exposes. Same rules —
; enabled, a real click, the focus gate, the readback.
WfFillAcc(node, value, box, r) {
    st := AccState(node.acc, node.child)
    if (st & ACC_STATE_UNAVAILABLE())
        return (r.err := "The " box " is disabled — nothing was typed.", r)
    p := WfClickPoint(node.loc)
    prev := A_CoordModeMouse
    CoordMode("Mouse", "Screen")
    try MouseClick("Left", p.x, p.y)
    finally CoordMode("Mouse", prev)
    deadline := A_TickCount + 1000
    while !WfFillAccFocused(node) {
        if (A_TickCount >= deadline || WfAborted())
            return WfFillGateFail(box, "(another control — MSAA doesn't name it)", r)
        Sleep(100)
    }
    WfFillType(value)
    if (st & ACC_STATE_PROTECTED()) {
        r.notes.Push("the " box " is a password box — filled, not verified (a password box can't be read back)")
        Sleep(150)
        return r
    }
    ReadAcc(&readable) {
        readable := true
        return AccValue(node.acc, node.child)
    }
    return WfFillVerify(ReadAcc, value, box, r)
}

WfFillGateFail(box, focusDesc, r) {
    r.err := WfAborted() ? "Stopped."
        : "Clicked the " box ", but the keyboard focus went somewhere else — "
        . "nothing was typed, so nothing landed in the wrong box. (A pop-up or the page itself "
        . "moved the focus; a Press keys {Esc} step before this one clears a pop-up.)"
    r.detail := "The keyboard focus was on:  " focusDesc
    return r
}

; ^a then the value — or Delete, to clear. Default SendLevel, like `text`.
WfFillType(value) {
    Send("^a")
    Sleep(80)
    if (value = "")
        Send("{Delete}")
    else
        SendText(value)
    Sleep(200)
}

; Read the box back (readFn(&readable) -> text) and compare. Retried for up
; to a second: a box that reformats as you type settles a moment later.
WfFillVerify(readFn, value, box, r) {
    deadline := A_TickCount + 1000
    loop {
        got := readFn.Call(&readable)
        if (readable && WfFillMatches(value, got)) {
            Sleep(150)                  ; the same beat the text/click steps give the app
            return r
        }
        if (A_TickCount >= deadline || WfAborted())
            break
        Sleep(150)
    }
    if WfAborted()
        return (r.err := "Stopped.", r)
    if !readable
        return (r.err := "Typed into the " box " but couldn't read it back to "
            . "check it — use a Type text step if this box can't be verified.", r)
    r.err := "Value in the " box " did not match after typing — the app rejected, "
        . "cut short or changed it. (The values are left out of this message on purpose.)"
    r.detail := "Typed:  " value "`nThe box holds:  " got
    return r
}

; Is the keyboard focus on `el` — the element itself, or something inside it
; (an editable combo's own edit)? Polled briefly: a browser moves focus a
; beat after the click. {ok, desc}: desc names where it WAS, for the popup.
WfFillFocusGate(el, budgetMs := 1000) {
    deadline := A_TickCount + budgetMs
    loop {
        f := UiaFocused()
        g := f
        loop 4 {                        ; the focused element, then up to 3 ancestors
            if !g
                break
            if UiaSameElement(g, el)
                return {ok: true, desc: ""}
            g := UiaParent(g)
        }
        if (A_TickCount >= deadline || WfAborted())
            return {ok: false, desc: f ? UiaControlTypeName(UiaControlType(f)) " `"" UiaName(f) "`""
                : "(nothing UI Automation can see)"}
        Sleep(100)
    }
}

; The MSAA focus test: the node says it is focused, or the Win32 control it
; belongs to (or a child of it) holds the thread's keyboard focus.
;
; The window test speaks only for a node that IS a window of its own (a Win32
; edit or combo, whose window rect matches the node's rect). A simple element
; (a child id) or a windowless box shares its HOST's window with every other
; box in it, and "the focus is somewhere in that window" says nothing about
; WHICH box has it — accepting that would let the gate pass while the typing
; went into a sibling box.
WfFillAccFocused(node) {
    if (AccState(node.acc, node.child) & ACC_STATE_FOCUSED())
        return true
    if (node.child != 0)
        return false
    h := AccWindowOf(node.acc)
    if (!h || !WfWinRectNear(h, node.loc))
        return false
    fh := WfFocusedHwnd(h)
    return fh != 0 && (fh = h || DllCall("IsChild", "ptr", h, "ptr", fh, "int"))
}

; True when window h's screen rect is within tolPx of rect loc ({x,y,w,h})
; on every edge — a Win32 edit's client rect (what MSAA reports) sits a
; 2 px client edge inside its window rect.
WfWinRectNear(h, loc, tolPx := 8) {
    rc := Buffer(16, 0)
    if (!IsObject(loc) || !DllCall("GetWindowRect", "ptr", h, "ptr", rc))
        return false
    return Abs(NumGet(rc, 0, "int") - loc.x) <= tolPx
        && Abs(NumGet(rc, 4, "int") - loc.y) <= tolPx
        && Abs(NumGet(rc, 8, "int") - (loc.x + loc.w)) <= tolPx
        && Abs(NumGet(rc, 12, "int") - (loc.y + loc.h)) <= tolPx
}

; The control holding the keyboard focus in the thread that owns hwnd.
WfFocusedHwnd(hwnd) {
    tid := DllCall("GetWindowThreadProcessId", "ptr", hwnd, "ptr", 0, "uint")
    gti := Buffer(A_PtrSize = 8 ? 72 : 48, 0)          ; GUITHREADINFO
    NumPut("uint", gti.Size, gti, 0)
    if !DllCall("GetGUIThreadInfo", "uint", tid, "ptr", gti, "int")
        return 0
    return NumGet(gti, 8 + A_PtrSize, "ptr")           ; hwndFocus (after cbSize, flags, hwndActive)
}

; Find input number `occ` labelled `name`. {found, kind, el|node, count,
; sawName}: count = inputs of that label seen; sawName = SOMETHING (a label,
; a button) carries the name, which makes "not found" say more.
WfFillFind(hwnd, name, occ, budgetMs := 3000) {
    global wfFillUiaOff
    deadline := A_TickCount + budgetMs
    web := WfIsBrowserWindow(hwnd)
    saw := false
    loop {
        count := 0                      ; this round's answer, not a stale one
        if (!wfFillUiaOff && UiaAvailable()) {
            res := WfFillUiaInputs(hwnd, name)
            saw := saw || res.sawName
            count := res.inputs.Length
            if (count >= occ)
                return {found: true, kind: "uia", el: res.inputs[occ], count: count, sawName: true}
        }
        if (count = 0) {                ; UIA sees no input of that name: MSAA's turn
            nodes := AccInputNodes(hwnd, name, Min(deadline, A_TickCount + (web ? 300 : 400)))
            count := nodes.Length
            if (count >= occ)
                return {found: true, kind: "acc", node: nodes[occ], count: count, sawName: true}
        }
        if (A_TickCount >= deadline || WfAborted())
            return {found: false, count: count, sawName: saw}
        if !WfSleep(150)
            return {found: false, count: count, sawName: saw}
    }
}

; Every UIA INPUT named `name`, tree order: Edit, ComboBox, Spinner — see the
; section header for why not Text or Document. An Edit inside a same-named
; ComboBox is that combo's own box and is not counted twice.
WfFillUiaInputs(hwnd, name) {
    out := [], saw := false
    for e in UiaFindAll(hwnd, name, 0, 30) {
        saw := true
        ct := UiaControlType(e)
        if (ct = UIA_TYPE_EDIT()) {
            p := UiaParent(e)
            if (p && UiaControlType(p) = UIA_TYPE_COMBOBOX() && Trim(UiaName(p)) = name)
                continue
            out.Push(e)
        } else if (ct = UIA_TYPE_COMBOBOX() || ct = UIA_TYPE_SPINNER())
            out.Push(e)
    }
    return {inputs: out, sawName: saw}
}

; ---- the relative form: `after "Deductions" > "Insurance"#2` -------------
;  For a page whose inputs all share one accessible name (measured: every box
;  on a tax app's screen was "expanded detail input"), so no label can tell
;  them apart — but the text BEFORE each box can. Deterministic, in UIA tree
;  (document) order:
;   - ONE FindAll(TrueCondition) from the WINDOW ROOT, never a search started
;     from a sub-element (lib\UIA.ahk's header: Chrome can answer those with an
;     element from outside the start), read up to the node budget.
;   - In a browser (WfIsBrowserWindow) the scan covers ONLY the first
;     Document — the page — and its subtree: the tab strip and address bar
;     come first in the tree and carry the page's title (the first input
;     after a TAB is the address bar, and what is typed there goes to the
;     search provider), and browser UI after the page (a side panel's search
;     box) must not be counted either. Tree order is pre-order, so the
;     page's subtree is one contiguous run after the Document; its end is
;     found by a binary search over UiaIsWithin (WfFillSubtreeEnd). No Document
;     yet (a tab still building, a discarded one) = not found, retried like
;     any miss — never a fallback to the whole window.
;     The root (the window, named by its title) never counts.
;   - Each anchor is the first element after the previous one whose Name
;     EQUALS its text (trimmed, case-insensitive); only when none does, the
;     first whose Name CONTAINS it. A note says when several matched or the
;     contains rule was used — never the matched element's own text (page
;     text can be client data). Matches nested inside the first one (a web
;     heading's own text node, a group named after its heading) aren't
;     counted as "several".
;   - `>` means WITHIN (2026-10-12, feedback #4: "the input after Insurance,
;     within section X"). An anchor followed by another is a SECTION; when
;     its element is a CONTAINER — its subtree holds an input, or a named
;     element whose name isn't part of its own (WfFillSectionEnd) — the
;     next anchor and the input are searched ONLY inside that subtree (its
;     tree-order end, like the page's), and a miss there FAILS naming the
;     section ('No "Insurance" inside "Deductions"', "Only K inputs come
;     after ... inside ...") instead of reaching the next section's box.
;     A bare heading (nothing inside it, or only its own text — a browser
;     heading's text is a child node) can't bound anything: the next anchor
;     is looked for AFTER it, as before, and the run log says the search was
;     ordered, not bounded. Bounds nest: a bare heading inside a container
;     section still stops at the container's end.
;   - The input is then the Nth input after the last anchor (inside the
;     innermost container section, if any): Edit, ComboBox, Spinner — the
;     same kinds as a label fill, a combo's inner Edit counted once (as the
;     combo, which comes first in the tree).
;  UIA only (Win32 controls are in the UIA tree too); no MSAA fallback.
;  Everything after "found it" is the label fill's own WfFillUia.

; Self-tests only: lowers the node budget a relative find reads, to prove the
; "stopped at N elements" message (0 = UIA_NODE_BUDGET()).
global wfFillNodeBudget := 0
; Self-tests only: a Win32 test window is never a browser and has no
; Document, so these let a test drive the browser rule — "" = detect
; (WfIsBrowserWindow), true/false = treat the window as one or not; and the
; control type that counts as the page (0 = UIA_TYPE_DOCUMENT()).
global wfFillAsBrowser := ""
global wfFillPageType := 0
; Self-tests only: shortens the 3 s retry a relative find gives a page that
; builds late (0 = 3000 ms), so a suite proving its many refusals stays
; inside the runner's time limit.
global wfFillAfterBudgetMs := 0

; The last index in all[i..last] (a pre-order FindAll; last 0 = the end)
; that lies inside all[i]: the subtree is one contiguous run, so a binary
; search over UiaIsWithin finds its end in log2(n) parent walks. The page's
; end (a browser's Document) and a container section's end.
WfFillSubtreeEnd(all, i, last := 0) {
    lo := i, hi := last ? last : all.Length
    if UiaIsWithin(all[hi], all[i])
        return hi
    while (hi - lo > 1) {
        mid := (lo + hi) // 2
        if UiaIsWithin(all[mid], all[i])
            lo := mid
        else
            hi := mid
    }
    return lo
}

; Is the anchor at all[i] a SECTION that contains its content? Returns the
; tree-order end of its subtree (capped at last), or 0 for a bare heading.
; A container holds an input, or a named element whose name isn't part of
; its own — so a browser heading, whose only child is its own text node
; (or a link saying the same), stays a heading. nameAt(j) is the caller's
; cached lower-cased trimmed name.
WfFillSectionEnd(all, i, last, nameAt) {
    if (i >= last || !UiaIsWithin(all[i + 1], all[i]))
        return 0                                ; pre-order: no child = nothing inside
    e := WfFillSubtreeEnd(all, i, last)
    own := nameAt(i)
    loop e - i {
        j := i + A_Index
        ct := UiaControlType(all[j])
        if (ct = UIA_TYPE_EDIT() || ct = UIA_TYPE_COMBOBOX() || ct = UIA_TYPE_SPINNER())
            return e
        s := nameAt(j)
        if (s != "" && !InStr(own, s, true))
            return e
    }
    return 0
}

; How many of the matches at idx (ascending indices into all) are NOT nested
; inside the first — a web heading's own text node, a group named after its
; heading, say the same thing once.
WfFillDistinct(all, idx) {
    n := 1
    loop idx.Length - 1
        if !UiaIsWithin(all[idx[A_Index + 1]], all[idx[1]])
            n += 1
    return n
}

; {found, el, reason, notes}: retried for 3 s like a label fill (a page builds
; late), abort-aware. reason names the anchors as WRITTEN (shown).
WfFillAfterFind(hwnd, lab, shown, shownWin, box, budgetMs := 3000) {
    deadline := A_TickCount + budgetMs
    loop {
        res := WfFillAfterOnce(hwnd, lab, shown, shownWin, box)
        if (res.found || res.final || A_TickCount >= deadline || WfAborted())
            return res
        if !WfSleep(150)
            return res
    }
}

WfFillAfterOnce(hwnd, lab, shown, shownWin, box) {
    global wfFillUiaOff, wfFillNodeBudget, wfFillAsBrowser, wfFillPageType
    res := {found: false, final: false, el: "", reason: "", notes: []}
    ; The k-th anchor as written ("part k" if a {{Name}} changed the shape).
    Said(k) => (shown.anchors.Length = lab.anchors.Length) ? "`"" shown.anchors[k] "`"" : "part " k " of the label"
    if (wfFillUiaOff || !UiaAvailable()) {
        res.final := true
        res.reason := "Finding the " box " needs UI Automation, which isn't available here."
        return res
    }
    if !(root := UiaFromWindow(hwnd, &why)) {
        res.reason := "Couldn't search  " shownWin "  for the " box ": " why
        return res
    }
    budget := (wfFillNodeBudget > 0) ? wfFillNodeBudget : UIA_NODE_BUDGET()
    all := UiaFindAllRaw(root, UiaTrueCondition(), UIA_SCOPE_SUBTREE(), budget + 1, &err)
    if (err != "") {
        res.reason := "Couldn't search  " shownWin "  for the " box ": the search failed (" err ")."
        return res
    }
    cut := all.Length > budget
    if cut
        all.Length := budget
    cutNote := cut ? " (The search stopped at this window's first " budget " elements, so it may "
        . "simply be further on — anchor on a text nearer the box.)"
        : " Web pages only build what's near the screen: scroll to it, or add a Wait-until step first."
    n := all.Length
    pos := 1                                    ; candidates lie in (pos, n] (the root never counts)
    browser := (wfFillAsBrowser != "") ? wfFillAsBrowser : WfIsBrowserWindow(hwnd)
    if browser {
        pageType := wfFillPageType ? wfFillPageType : UIA_TYPE_DOCUMENT()
        doc := 0
        loop n - 1
            if (UiaControlType(all[A_Index + 1]) = pageType) {
                doc := A_Index + 1
                break
            }
        if !doc {
            ; Never the whole window instead: its first box is the address bar.
            res.reason := "Couldn't find the page in  " shownWin "  (no page document in its UI "
                . "Automation tree yet) — couldn't find the " box "; the browser's own boxes, like "
                . "the address bar, are never searched."
                . (cut ? cutNote : " Wait until the page has loaded (a Wait-until step), then try again.")
            return res
        }
        pos := doc, n := WfFillSubtreeEnd(all, doc)
    }
    names := Map()
    NameAt(i) {
        if !names.Has(i)
            names[i] := StrLower(Trim(UiaName(all[i])))
        return names[i]
    }
    within := 0                                 ; the anchor whose subtree bounds the search (0 = none)
    for k, text in lab.anchors {
        if (k > 1) {
            ; `>` = within: the previous anchor is a section. A container
            ; bounds everything after it to its subtree; a bare heading
            ; only orders (and the log says so).
            if (secEnd := WfFillSectionEnd(all, pos, n, NameAt))
                n := secEnd, within := k - 1
            else
                res.notes.Push(Said(k - 1) " has nothing inside it in the UI Automation tree (a "
                    . "heading, not a section around its content), so " Said(k) " was looked for "
                    . "AFTER it, not inside it — the search for the " box " is ordered, not bounded "
                    . "by that section's end.")
        }
        want := StrLower(text)
        exactIdx := [], partIdx := []
        loop n - pos {
            i := pos + A_Index
            s := NameAt(i)
            if (s = "")
                continue
            if (s == want)
                exactIdx.Push(i)
            else if InStr(s, want, true)
                partIdx.Push(i)
        }
        after := (k > 1) ? (within = k - 1 ? " inside " : " after ") Said(k - 1) : ""
        if exactIdx.Length {
            pos := exactIdx[1]
            if ((m := WfFillDistinct(all, exactIdx)) > 1)
                res.notes.Push(m " elements say " Said(k) after " — used the first, for the " box ".")
        } else if partIdx.Length {
            pos := partIdx[1]
            m := WfFillDistinct(all, partIdx)
            res.notes.Push("nothing says exactly " Said(k) after " — used the first element whose "
                . "name contains it" (m > 1 ? " (" m " do)" : "") ", for the " box ".")
        } else {
            res.reason := (k = 1)
                ? "Nothing in  " shownWin "  says " Said(k) " (exactly, or as part of its name) — "
                    . "couldn't find the " box "." cutNote
                : (within = k - 1)
                ? "No " Said(k) " inside " Said(k - 1) " in  " shownWin "  — couldn't find the " box
                    . ". " Said(k - 1) " holds its own content, so the search stays inside it "
                    . "(it never reaches the next section's boxes)." cutNote
                : "No " Said(k) " after " Said(k - 1) (within ? " inside " Said(within) : "")
                    . " in  " shownWin "  — couldn't find the " box "." cutNote
            return res
        }
    }
    inside := within ? " inside " Said(within) : ""
    got := 0, prevEdit := ""
    loop n - pos {
        e := all[pos + A_Index]
        ct := UiaControlType(e)
        if (ct = UIA_TYPE_EDIT()) {
            p := UiaParent(e)
            pt := p ? UiaControlType(p) : 0
            if (pt = UIA_TYPE_COMBOBOX() || pt = UIA_TYPE_SPINNER())
                continue                        ; a combo's / spinner's own box, already counted
            prevEdit := e
        } else if (ct = UIA_TYPE_SPINNER()) {
            ; A Win32 up-down is its edit's BUDDY: a Spinner right after that
            ; edit, beside it. Counted with the edit, not as a second input
            ; (an #N would otherwise land on the arrows, and a click there
            ; changes the value).
            buddy := prevEdit, prevEdit := ""
            if (buddy != "" && UiaSameElement(all[pos + A_Index - 1], buddy)
                && UiaSameElement(UiaParent(buddy), UiaParent(e)))
                continue
        } else if (ct = UIA_TYPE_COMBOBOX()) {
            prevEdit := ""
        } else {
            continue
        }
        got += 1
        if (got = lab.occ) {
            res.found := true, res.el := e
            return res
        }
    }
    last := Said(lab.anchors.Length)
    res.reason := (got = 0)
        ? "Found " last " in  " shownWin ", but no input box comes after it" inside "." cutNote
        : "Only " got " input" (got = 1 ? " comes" : "s come") " after " last inside " in  " shownWin
            . "  — #" lab.occ " asks for input number " lab.occ "." (cut ? cutNote : "")
    return res
}

; Does the box hold what was typed? Deterministic, and never accepts a
; different digit sequence:
;   - identical, or equal after trimming, case-insensitively ("acme" = "ACME")
;   - both NUMBERS once currency symbols, thousands separators and spaces are
;     dropped, equal after dropping TRAILING decimal zeros:
;     1234.5 = 1,234.50 = $1,234.50; (12) and 12- are -12. Two numbers that
;     differ are a mismatch, full stop (1.5 is never 15, 01234 is not 1234).
;   - a MASK that only added or dropped separators (- space ( ) / _), with
;     no . or , on either side: 123456789 = 123-45-6789 (an SSN box),
;     01152025 = 01/15/2025. The same characters in the same order — which
;     is the whole rule.
WfFillMatches(want, got) {
    if (want == got)
        return true
    w := Trim(want), g := Trim(got)
    if (w = g)                                  ; = is case-insensitive in v2
        return true
    nw := WfFillNum(w), ng := WfFillNum(g)
    if (nw != "" && ng != "")
        return nw == ng
    mask := "^[\w\-\s()/]*$"
    if (RegExMatch(w, mask) && RegExMatch(g, mask)
        && StrLower(RegExReplace(w, "[\-\s()/_]")) == StrLower(RegExReplace(g, "[\-\s()/_]"))
        && RegExReplace(w, "[\-\s()/_]") != "")
        return true
    return false
}

; A number's canonical text ("-1234.5"), or "" if s isn't one. Currency
; symbols, spaces (incl. no-break) and a trailing % are dropped; (n) or a
; trailing minus means negative. A comma counts only as a THOUSANDS separator
; in its proper place (1,234,567.5): "1,5" or "12,34" is not a number here, so
; typing "1,5" (a decimal comma — 1.5) into a box that kept "15" can never
; pass as the same digits.
WfFillNum(s) {
    s := RegExReplace(s, "[\s\x{00A0}\x{202F}$€£¥]")
    s := RegExReplace(s, "%$")
    neg := false
    if RegExMatch(s, "^\((.*)\)$", &m)
        s := m[1], neg := true
    if (SubStr(s, 1, 1) = "-")
        s := SubStr(s, 2), neg := !neg
    else if (SubStr(s, -1) = "-")
        s := SubStr(s, 1, -1), neg := !neg
    else if (SubStr(s, 1, 1) = "+")
        s := SubStr(s, 2)
    if InStr(s, ",") {
        if !RegExMatch(s, "^\d{1,3}(?:,\d{3})+(?:\.\d*)?$")
            return ""
        s := StrReplace(s, ",")
    }
    if !RegExMatch(s, "^(\d*)(?:\.(\d*))?$", &m) || (m[1] = "" && m[2] = "")
        return ""
    ; Trailing decimal zeros go (1234.50 = 1234.5); LEADING zeros stay: a box
    ; that turned ZIP 01234 into 1234 changed the value, whatever a
    ; calculator says. Only a bare ".5" gains its "0".
    whole := (m[1] = "") ? "0" : m[1], frac := RTrim(m[2], "0")
    out := whole (frac != "" ? "." frac : "")
    return (neg && out != "0") ? "-" out : out
}

; From an `if` at fromIdx, index of its matching `else` (if one precedes the
; matching `endif`) or that `endif`, honoring nesting. Unterminated -> past end.
WfSkipToElseOrEndif(steps, fromIdx) {
    depth := 0, i := fromIdx + 1
    while (i <= steps.Length) {
        t := steps[i][1]
        if (t = "if")
            depth += 1
        else if (t = "endif") {
            if (depth = 0)
                return i
            depth -= 1
        } else if (t = "else" && depth = 0)
            return i
        i += 1
    }
    return i                                     ; steps.Length + 1: fall off the end
}

; From an `if`/`else` at fromIdx, index of the matching `endif` (honoring
; nesting), or past the end if the block is never closed.
WfSkipToEndif(steps, fromIdx) {
    depth := 0, i := fromIdx + 1
    while (i <= steps.Length) {
        t := steps[i][1]
        if (t = "if")
            depth += 1
        else if (t = "endif") {
            if (depth = 0)
                return i
            depth -= 1
        }
        i += 1
    }
    return i
}

; Execute one step. Returns "" on success, or the reason it failed.
WfRunStep(s) {
    t := s[1], a := s[2], b := s[3]
    c := (s.Length >= 4) ? s[4] : ""
    switch t {
        case "run":
            target := (InStr(a, " ") && FileExist(a)) ? '"' a '"' : a
            try Run(target)
            catch
                return "Couldn't open: " a
        case "focus":
            if WinExist(a) {
                WinActivate(a)
                WfSleep(300)        ; let the app take focus before keys arrive
                return ""
            }
            if (b = "") {
                ; Recorded timing is coarse (and older recordings captured
                ; none at all), so a window that appears a beat later (a
                ; dialog, a loading app) is normal — wait for it like
                ; waitwin does instead of failing instantly.
                if !WfWinWait(a, 10)
                    return "Window not found (and no launch command is set): " a
                WinActivate(a)
                WfSleep(300)
                return ""
            }
            try Run(b)
            catch
                return "Couldn't launch: " b
            if !WfWinWait(a, 10)
                return "Launched, but the window never appeared: " a
            WinActivate(a)
            WfSleep(300)
        case "waitwin":
            timeout := 10
            if (b != "")
                try timeout := Number(b)
            if !WfWinWait(a, timeout)
                return "Window didn't appear within " timeout "s: " a
            WinActivate(a)
            WfSleep(300)
        case "wait":
            w := WfWaitMs(a)
            if (w.err != "")
                return w.err
            WfSleep(w.ms)           ; sliced, so a loop Stop cuts it short
        case "waitfor":
            ; a = window, b = element / text, c = "<condType>[,<seconds>]".
            ; Deliberately does NOT activate anything — it only observes.
            w := WfWaitParts(c)
            return WfWaitFor(a, b, w.cond, w.secs)
        case "text":
            SendText(WfDryRunSafe(a))
            Sleep(150)          ; same beat the ask/click steps give the app
        case "fill":
            ; a = window, b = label (optionally "#N"), c = value. RunWorkflowSteps
            ; handles fill itself (for the local-only popup detail and the log
            ; notes); this branch serves direct callers.
            return WfFill(a, b, c).err
        case "keys":
            try Send(WfDryRunSafe(a))
            catch
                return "Bad key syntax (see AHK v2 Send docs): " a
            ; Recorded keystroke steps replay machine-fast: without a beat
            ; between them, {Down} after typed text races the app's own UI
            ; (an autocomplete list that hasn't populated yet). Bigger gaps
            ; the user actually took are recorded as Wait steps.
            Sleep(150)
        case "click", "dblclick", "rclick", "hover":
            ; a = window, b = element name (may be ""), c = "x,y" window-relative
            ; position (may be ""). RunWorkflowSteps runs these itself (for the
            ; local-only popup detail and the log notes); this serves direct
            ; callers.
            return WfPointerStep([t, a, b, c]).err
        case "drag":
            ; a = window, c = "x1,y1,x2,y2" window-relative press/release points
            ; (paramB is reserved — a drag has no element name; it's inherently
            ; positional, like a position-only click, and gets the same care).
            if (!WinExist(a) && !WfWinWait(a, 10))   ; same grace as click/focus
                return "Window not found: " a
            WinActivate(a)
            WfPosOnlySettle(a)      ; drags always fire blind at recorded coords
            p := StrSplit(c, ",")
            if (p.Length != 4 || !IsInteger(Trim(p[1])) || !IsInteger(Trim(p[2]))
                || !IsInteger(Trim(p[3])) || !IsInteger(Trim(p[4])))
                return "Bad drag path (need x1,y1,x2,y2): " c
            WinGetPos(&wx, &wy, , , a)
            x1 := wx + Trim(p[1]), y1 := wy + Trim(p[2])
            x2 := wx + Trim(p[3]), y2 := wy + Trim(p[4])
            CoordMode("Mouse", "Screen")
            ; Press, travel in small increments, release. Apps only treat a
            ; gesture as a drag when they see intermediate move events past
            ; the system drag threshold — a single teleporting MouseMove
            ; (SendMode Input) would select nothing in many of them.
            MouseMove(x1, y1, 0)
            Sleep(100)              ; let the app see the hover before the press
            Click("Down")
            Sleep(100)              ; and register the press before movement
            segs := 16
            Loop segs {
                MouseMove(x1 + (x2 - x1) * A_Index // segs,
                          y1 + (y2 - y1) * A_Index // segs, 0)
                Sleep(10)
            }
            Sleep(100)              ; settle on the end point before releasing
            Click("Up")
            Sleep(150)              ; same beat the click steps give the app
        case "move":
            if !WinExist(a)
                return "Window not found: " a
            halfW := A_ScreenWidth // 2, halfH := A_ScreenHeight // 2
            switch b {
                case "max":
                    WinMaximize(a)
                case "left":
                    WinRestore(a)
                    WinMove(0, 0, halfW, A_ScreenHeight, a)
                case "right":
                    WinRestore(a)
                    WinMove(halfW, 0, halfW, A_ScreenHeight, a)
                case "top":
                    WinRestore(a)
                    WinMove(0, 0, A_ScreenWidth, halfH, a)
                case "bottom":
                    WinRestore(a)
                    WinMove(0, halfH, A_ScreenWidth, halfH, a)
                default:
                    return "Unknown position (use left / right / top / bottom / max): " b
            }
        case "close":
            if WinExist(a)
                WinClose(a)
        default:
            return "Unknown step type: " t
    }
    return ""
}

; ============================================================
;  Pointer steps: click / dblclick / rclick / hover
;
;  click|<window>|<element name>|<x,y>  (the name or the position
;  may be empty; the position is relative to the window's top-left
;  corner, as the recorder stores it).
;
;  - No name: the recorded position, exactly, after the readiness
;    wait (WfPosOnlySettle).
;  - A name, no position: the first element of that name (one 3 s
;    lookup, WfFindElement), at its jittered centre — or a failure.
;    Found but covered by another window: it waits for the point to
;    be uncovered, then fails (WfPointerNamedFound).
;  - A name AND a position: the element of that name at the spot
;    clicked when recording wins (WfFindElementNear), and the click
;    lands on that spot inside it — so a name that belongs to a big
;    thing (a grid, a list, a page) no longer sends the click to its
;    middle. An element that has moved away from the spot is clicked
;    at its jittered centre. When the name can't be found, the step
;    looks at the spot (WfSpotHasName) and clicks it only when the
;    same name is there; otherwise it keeps looking until the give-up
;    time and then FAILS. It never clicks a spot nobody checked: in a
;    client list whatever is there now may be another client's row.
; ============================================================

; How long a named step with a recorded position looks for its name before
; it starts checking the spot, and how long (from the same start, after the
; 400 ms settle) it keeps looking before it fails; the give-up time also
; bounds how long a named step WITHOUT a position waits for a covered element
; (from its first lookup). Read when the step runs.
; Globals only so a self-test can shorten them; nothing else changes them.
global wfPointerFindMs := 3000
global wfPointerGiveUpMs := 10000

; The line the LOCAL popup adds when a named step with a recorded position
; fails (WfRunFail's detail — never recorded, logged or sent anywhere).
; covered: the element WAS found, but another window sat in front of it;
; "offscreen": it was found, but the point to click lies off every screen.
WfSpotMissDetail(covered := false) {
    if (covered = "offscreen")
        return "It is in that window, but off the edge of the screen. Move the window so all "
            . "of it is on the screen, then run the workflow again."
    if covered
        return "It is on the screen, but another window is in front of it. Move or close "
            . "that window, then run the workflow again."
    return "Something else is at the spot where this was recorded. If you want whatever "
        . "is at that spot, edit the step and clear the name. If you want this exact thing, "
        . "record the click again while it is on the screen."
}

; Run one pointer step (s already has its {{Name}} values filled in).
; Returns {err, detail, notes}: err "" on success, else the reason; detail
; for the local popup only; notes are fixed-wording run-log lines.
WfPointerStep(s) {
    t := s[1], a := s[2], b := s[3]
    c := (s.Length >= 4) ? s[4] : ""
    hover := (t = "hover")
    out := {err: "", detail: "", notes: []}
    if (!WinExist(a) && !WfWinWait(a, 10)) {     ; same grace as focus/waitwin
        out.err := "Window not found: " a
        return out
    }
    WinActivate(a)
    if (b = "")
        WfPosOnlySettle(a)      ; a position-only step: wait for the app to be ready
    else
        WfSleep(400)
    CoordMode("Mouse", "Screen")
    rel := WfPointParse(c)
    if (b != "" && IsObject(rel))
        return WfPointerNamedAtSpot(t, a, b, rel, out)
    if (b != "") {
        start := A_TickCount
        loc := WfFindElement(a, b)      ; MSAA first, then UIA
        if IsObject(loc)
            return WfPointerNamedFound(t, a, b, loc, start, out)
        if (c = "") {
            out.err := hover ? "Couldn't find anything named `"" b "`" to hover over in that window."
                : "Couldn't find anything named `"" b "`" in that window."
            return out
        }
    }
    if (c = "") {
        out.err := hover ? "Nothing to hover over — no element name and no recorded position."
            : "Nothing to click — no element name and no recorded position."
        return out
    }
    if !IsObject(rel) {
        out.err := (hover ? "Bad hover position: " : "Bad click position: ") c
        return out
    }
    WinGetPos(&wx, &wy, , , a)
    WfPointerAct(t, wx + rel.x, wy + rel.y)
    return out
}

; A named step without a usable position whose element was found (loc,
; after the lookup that began at `start`). The point is the one it always
; was: a hover's centre (never jittered: it is aimed at a menu strip or a
; tooltip target, and the centre is least likely to slip onto a neighbour),
; a click's jittered centre. It is acted on only when the point reaches the
; window itself (WfSpotClear): another program's window, another window of
; the same program, or one of VoiceKit's own (the loop's Stop bar) in front
; of it is never clicked. Covered (or off the screen), the step looks again
; every 150 ms until the point is clear or the give-up time (from `start`)
; has passed, then fails with the not-found reason and a local line saying
; why ("in front of it" / "off the edge of the screen"). A dry run notes a
; cover and carries on.
WfPointerNamedFound(t, a, b, loc, start, out) {
    global wfPointerGiveUpMs
    hover := (t = "hover")
    loop {
        covered := false        ; the last round decides which local line a failure gets
        if IsObject(loc) {
            p := hover ? {x: loc.x + loc.w // 2, y: loc.y + loc.h // 2} : WfClickPoint(loc)
            if WfSpotClear(a, b, p.x, p.y) {
                WfPointerAct(t, p.x, p.y)
                return out
            }
            covered := WfSpotOffScreen(p.x, p.y) ? "offscreen" : true
            if (covered = true && !WfAborted() && WfDryRunSpotNote(t, true))
                return out
        }
        if (WfAborted() || A_TickCount - start >= wfPointerGiveUpMs || !WfSleep(150))
            break
        loc := WfFindElement(a, b, 0)
    }
    out.err := hover ? "Couldn't find anything named `"" b "`" to hover over in that window."
        : "Couldn't find anything named `"" b "`" in that window."
    out.detail := covered ? WfSpotMissDetail(covered) : ""
    return out
}

; May a named step act at screen point (px, py) on the element it found in
; window `win`? True when the click there reaches that very window, or a
; pop-up of it (WfSpotReach) where the thing under the point carries the
; step's name (an owned dialog or a drop-down list the lookup reached). A
; second main window of the same program in front -- another File Explorer,
; Chrome or Excel window, which may show another client -- is never it,
; even when something of the same name sits at that point.
WfSpotClear(win, name, px, py) {
    r := WfSpotReach(win, px, py)
    return r = "self" || (r = "popup" && WfSpotHasName(win, name, px, py))
}

; Which window a click at screen point (px, py) reaches, for window `win`:
; "self" = win itself; "popup" = another window of the same program that is
; a pop-up of win -- owned by it, at any depth (a dialog), or without a title
; bar (a menu, a drop-down list, a tooltip); "" = anything else: another
; program, VoiceKit's own windows (WfSpotOwned), a second main window of the
; same program (it has a title bar and no owner), or nothing at all. A point
; off every screen is "" too: WindowFromPoint still answers for it, but the
; pointer stops at the screen's edge, so the click would land on whatever is
; there instead.
WfSpotReach(win, px, py) {
    if (WfSpotOffScreen(px, py) || !WfSpotOwned(win, px, py))
        return ""
    hwnd := 0
    try hwnd := WinExist(win)
    h := DllCall("WindowFromPoint", "int64", (py << 32) | (px & 0xFFFFFFFF), "ptr")
    top := h ? DllCall("GetAncestor", "ptr", h, "uint", 2, "ptr") : 0     ; GA_ROOT
    if (!hwnd || !top)
        return ""
    if (top = hwnd)
        return "self"
    o := top
    loop 16 {
        o := DllCall("GetWindow", "ptr", o, "uint", 4, "ptr")              ; GW_OWNER
        if !o
            break
        if (o = hwnd)
            return "popup"
    }
    style := 0
    try style := WinGetStyle("ahk_id " top)
    return (style & 0xC00000) = 0xC00000 ? "" : "popup"                    ; WS_CAPTION
}

; True when screen point (px, py) lies on no monitor (off the edge of the
; screen, or in a gap between monitors).
WfSpotOffScreen(px, py) {
    return !DllCall("MonitorFromPoint", "int64", (py << 32) | (px & 0xFFFFFFFF), "uint", 0, "ptr")
}

; A named step with a recorded position (see the section header).
WfPointerNamedAtSpot(t, a, b, rel, out) {
    global wfPointerFindMs, wfPointerGiveUpMs
    hover := (t = "hover")
    start := A_TickCount
    pt := WfSpotScreen(a, rel)
    f := IsObject(pt) ? WfFindElementNear(a, b, pt.x, pt.y, wfPointerFindMs) : ""
    ; A dry run sends no clicks, so a screen only an earlier click opens never
    ; appears: say so and carry on, without checking the spot or waiting.
    if (!IsObject(f) && !WfAborted() && WfDryRunSpotNote(t))
        return out
    ; The give-up time is checked BETWEEN calls: a lookup that blocks inside a
    ; hung app can run past it, and a Stop takes effect when that call returns.
    ; Found is not enough to click: the point must reach the window itself
    ; (WfSpotClear). When another program's window, another window of the
    ; same program or one of VoiceKit's own (the loop's Stop bar) covers the
    ; recorded spot, the element's centre is tried; when that is covered too
    ; (or off the screen), the round counts as not found.
    loop {
        covered := false        ; the last round decides which local line a failure gets
        if IsObject(f) {
            p := ""
            if f.at {
                p := WfSpotPoint(f.loc, pt.x, pt.y, hover ? 0 : WfClickJitter())
                if !WfSpotClear(a, b, p.x, p.y)
                    p := ""
            }
            if !IsObject(p) {
                p := hover ? {x: f.loc.x + f.loc.w // 2, y: f.loc.y + f.loc.h // 2} : WfClickPoint(f.loc)
                if !WfSpotClear(a, b, p.x, p.y)
                    covered := WfSpotOffScreen(p.x, p.y) ? "offscreen" : true
            }
            if !covered {
                if f.several
                    out.notes.Push("Several things have that name - used the one nearest to where it was recorded")
                WfPointerAct(t, p.x, p.y)
                return out
            }
            ; A dry run sends no clicks, so a window an earlier click would
            ; have closed may still be in front: say so, never wait for it.
            if (covered = true && !WfAborted() && WfDryRunSpotNote(t, true))
                return out
        }
        if WfAborted()
            break
        ; Only the step's window or a pop-up of it may vouch: a second main
        ; window of the same program at the spot is someone else's.
        if (IsObject(pt) && WfSpotReach(a, pt.x, pt.y) != "" && WfSpotHasName(a, b, pt.x, pt.y)) {
            ; The search missed it, but it is there, under the spot: the same thing.
            out.notes.Push("Used the recorded position (same name)")
            WfPointerAct(t, pt.x, pt.y)
            return out
        }
        if (A_TickCount - start >= wfPointerGiveUpMs || !WfSleep(150))
            break
        pt := WfSpotScreen(a, rel)      ; follow the window if it moved meanwhile
        f := IsObject(pt) ? WfFindElementNear(a, b, pt.x, pt.y, 0) : ""
    }
    out.err := hover ? "Couldn't find anything named `"" b "`" to hover over in that window."
        : "Couldn't find anything named `"" b "`" in that window."
    out.detail := WfSpotMissDetail(covered)
    return out
}

; A recorded position "x,y" -> {x, y} (integers, window-relative), or ""
; when c is empty or not two whole numbers.
WfPointParse(c) {
    xy := StrSplit(c, ",")
    if (xy.Length != 2 || !IsInteger(Trim(xy[1])) || !IsInteger(Trim(xy[2])))
        return ""
    return {x: Integer(Trim(xy[1])), y: Integer(Trim(xy[2]))}
}

; The recorded point on screen now: the window's CURRENT top-left plus the
; stored offset (a moved window is followed; after a resize the point keeps
; its offset from the top-left corner). "" when the window is gone.
WfSpotScreen(win, rel) {
    try {
        WinGetPos(&wx, &wy, , , win)
        return {x: wx + rel.x, y: wy + rel.y}
    }
    return ""
}

; Move or click at a screen point, with the beat each kind always had.
WfPointerAct(t, x, y) {
    if (t = "hover") {
        MouseMove(x, y, 0)
        WfSleep(700)                    ; dwell so the hover registers
        return
    }
    MouseClick(t = "rclick" ? "Right" : "Left", x, y, t = "dblclick" ? 2 : 1)
    Sleep(150)
}

; Under a dry run (lib\DryRunShim.ahk loaded): log that the name was not
; found and that a real run would check the recorded spot — or, covered:
; that the element was found with another window in front of it — and say
; true: the step then counts as done. Fixed words only, never the name nor
; the window in front. The hook is looked up by name, like WfFileDryRun —
; undefined in every normal run.
WfDryRunSpotNote(t, covered := false) {
    try note := %"_VkDryRunNote"%
    catch
        return false
    if !(note is Func)
        return false
    try note(t, Map("note", covered
        ? "Another window is in front of it. A real run would wait for it to be uncovered."
        : "Couldn't find that name. A real run would look at the spot where it "
        . "was recorded and click there only if the same name is there."))
    return true
}

; ============================================================
;  Pacing and aim — the two things that make a run look automated
;
;  A `wait` step is a fixed number of milliseconds and an element
;  click has always landed on the exact centre of its rect. Loop
;  that against a website and you get metronome timing and
;  pixel-identical clicks, which is the cheapest bot signal there
;  is. Neither of these makes a run non-deterministic in any way
;  that matters: the SAME steps run in the SAME order, they just
;  don't run like a machine gun.
; ============================================================

; A wait step's paramA -> {ms, err}. Accepts a plain number of milliseconds
; ("1500") or a RANGE ("600-1400"), which pauses for a random duration in
; that span. A reversed range is read the way it was obviously meant.
WfWaitMs(a) {
    a := Trim(a)
    if RegExMatch(a, "^(\d+)\s*-\s*(\d+)$", &m) {
        lo := Integer(m[1]), hi := Integer(m[2])
        if (lo > hi) {
            t := lo, lo := hi, hi := t
        }
        return {ms: Random(lo, hi), err: ""}
    }
    if IsInteger(a)
        return {ms: Integer(a), err: ""}
    return {ms: 0, err: "Not a number of milliseconds (or a range like 600-1400): " a}
}

; How far an element click may stray from dead centre, in pixels. 0 disables
; it. Set the global to override for one process (the self-tests do, so their
; assertions can be exact); otherwise it comes from logs\settings.ini
; [Workflow] ClickJitter, read once.
;
; Named wfClickJitterPx rather than wfClickJitter: functions and variables
; share one case-insensitive namespace, so a variable spelled like the
; WfClickJitter() below is a load error, not a shadowing subtlety.
global wfClickJitterPx := ""

WfClickJitter() {
    global wfClickJitterPx
    static cached := -1
    if (wfClickJitterPx != "")
        return Max(0, Integer(wfClickJitterPx))
    if (cached < 0) {
        cached := 3
        try cached := Max(0, Integer(IniRead(WfLogDir() "\settings.ini", "Workflow", "ClickJitter", "3")))
    }
    return cached
}

; Where a click on this element rect actually lands. The offset is clamped
; to a third of the rect in each direction, so however large the jitter
; setting is, the click cannot leave the element it was aimed at.
; Acc and UIA rects share the {x, y, w, h} shape, so the maths is UIA.ahk's
; one copy (UiaJitteredCenter) — UiaClickEl lands its clicks the same way.
WfClickPoint(loc) {
    return UiaJitteredCenter(loc, WfClickJitter())
}

; Kept as an alias of UiaJitter (the self-tests and older notes name it):
; a random offset in [-maxPx, +maxPx], never more than a third of the extent.
WfJitter(maxPx, extent) => UiaJitter(maxPx, extent)

; A position-only click/hover fires blind at recorded coordinates, so unlike
; a named step it can't retry while content renders (AccFindByName's 3 s
; budget does that for named clicks — position-only steps got only a 400 ms
; pause, which clicked into half-loaded windows). Wait for real readiness
; instead: the window must be active, its process must reach input-idle
; (a just-launched app whose window exists while it's still building its
; UI), and late-drawing content gets a longer settle pause. All waits are
; deterministic with fixed caps; content that loads later still needs an
; explicit Wait step before the click.
WfPosOnlySettle(win) {
    deadline := A_TickCount + 3000                   ; WinWaitActive, sliced for the abort hook
    while (!WinActive(win) && A_TickCount < deadline && !WfAborted())
        Sleep(100)
    try {
        pid := WinGetPID(win)
        ; SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION — enough for
        ; WaitForInputIdle on Vista+, and openable on more processes than
        ; full query rights. A failed open just skips straight to the pause.
        hProc := DllCall("OpenProcess", "uint", 0x101000, "int", 0, "uint", pid, "ptr")
        if hProc {
            deadline := A_TickCount + 5000           ; sliced too (258 = WAIT_TIMEOUT)
            loop {
                if (DllCall("user32\WaitForInputIdle", "ptr", hProc, "uint", 250) != 258)
                    break
                if (WfAborted() || A_TickCount >= deadline)
                    break
            }
            DllCall("CloseHandle", "ptr", hProc)
        }
    }
    WfSleep(1200)
}

; A failure reason with the step's filled-in fields put back AS WRITTEN: each
; field {{Name}} changed (sr vs s) is replaced in the text by its original —
; longest first, and its trimmed form too, since several messages quote a
; Trim()med name. What a {{Name}} resolved to can be client data, and the
; run record / log travel (MCP -> a cloud model); the local popup keeps the
; resolved form. Never throws.
WfUnsubst(reason, s, sr) {
    try {
        pairs := []
        k := 2
        while (k <= s.Length && k <= sr.Length) {
            if (sr[k] != "" && sr[k] != s[k]) {
                pairs.Push([sr[k], s[k]])
                if (Trim(sr[k]) != sr[k] && Trim(sr[k]) != "")
                    pairs.Push([Trim(sr[k]), Trim(s[k])])
            }
            k += 1
        }
        ; longest resolved text first, so a field that contains another's
        ; value is put back whole
        loop pairs.Length {
            best := A_Index
            j := A_Index + 1
            while (j <= pairs.Length) {
                if (StrLen(pairs[j][1]) > StrLen(pairs[best][1]))
                    best := j
                j += 1
            }
            if (best != A_Index) {
                tmp := pairs[A_Index], pairs[A_Index] := pairs[best], pairs[best] := tmp
            }
        }
        for p in pairs
            reason := StrReplace(reason, p[1], p[2], true)
    }
    return reason
}

; A failing step, described as WRITTEN and — when they differ — as actually
; resolved. A popup that only says {{Customer}} hides what was really tried.
WfStepDesc(s, sr) {
    d := WfDesc(s), r := WfDesc(sr)
    return (d = r) ? d : d "`n(with values filled in:  " r ")"
}

; One-line description of a step (Studio list + error messages).
WfDesc(s) {
    t := s[1], a := s[2], b := s[3]
    c := (s.Length >= 4) ? s[4] : ""
    switch t {
        case "run":      return "Open  " a
        case "focus":    return "Focus  " a (b != "" ? "    (launches: " b ")" : "")
        case "waitwin":  return "Wait for window  " a "    (up to " (b != "" ? b : "10") "s)"
        case "wait":     return "Wait  " WfDurDesc(a)
        case "waitfor":  return "Wait until  " WfWaitDesc(c, a, b)
        case "text":     return "Type  `"" a "`""
        case "ask":      return "Ask me for  `"" a "`""     ; a secret input's suggestion is never shown
            . ((b != "" && !WfIsSecretInput(a)) ? "    (suggested: " b ")" : "") "    — the answer is typed here"
        case "collect":  return "Collect  `"" a "`""
            . (b != "" ? "    (what's in the box named `"" b "`")" : "    (copies the selected text)")
        case "set":      return "Set  {{" a "}}  to  `"" b "`""
        case "capture":  return "Run  " b "  and save its output as  {{" a "}}"
            . (Trim(c) != "" ? "    (up to " Trim(c) "s)" : "")
        case "keys":     return "Press keys  " a
        case "module":   return "Run hotkey module  `"" a "`"  and wait for it to finish"
            . "    (up to " (Trim(b) != "" ? Trim(b) : "60") "s)"
        case "fill":     return "Fill  " (RegExMatch(Trim(b), "i)^after\s*`"") ? "the box " Trim(b) : "`"" b "`"")
                             . "  with  `"" c "`"    in  " a
        case "waitfile": return "Wait for a new file  " WfWaitfileWhereDesc(b) "  ->  {{" Trim(a) "}}"
                             . (Trim(c) != "" ? "    (up to " Trim(c) "s)" : "")
        case "renamefile": return "Rename file  " a "  ->  `"" b "`""
        case "movefile": return "Move file  " a "  ->  " b
                             . (Trim(c) = "create" ? "    (makes the folder if it's missing)" : "")
        case "click":    return "Click  " (b != "" ? "`"" b "`"" : "at (" c ")") "    in  " a
        case "dblclick": return "Double-click  " (b != "" ? "`"" b "`"" : "at (" c ")") "    in  " a
        case "rclick":   return "Right-click  " (b != "" ? "`"" b "`"" : "at (" c ")") "    in  " a
        case "hover":    return "Hover over  " (b != "" ? "`"" b "`"" : "at (" c ")") "    in  " a
        case "drag":     return "Drag  " WfDragDesc(c) "    in  " a
        case "move":     return "Position  " a "  ->  " b
        case "close":    return "Close  " a
        case "if":       return "If  " WfCondDesc(c, a, b)     ; a=window, b=element, c=condType
        case "else":     return "Otherwise:"
        case "endif":    return "End if"
    }
    return t "  " a "  " b
}

; A waitfile <where> as written, for WfDesc: "in Downloads", "*.pdf  in
; Downloads", "in  C:\Scans\{{Client}}". Renders the error popup too, so it
; must never throw.
WfWaitfileWhereDesc(where) {
    try {
        p := WfWhereParts(where)
        if p.downloads
            return (p.pattern != "" ? p.pattern "  " : "") "in Downloads"
        return "in  " WfCleanPath(where)
    }
    return "in  " where
}

; Friendly form of a drag step's "x1,y1,x2,y2" path. Junk is shown raw —
; like WfDurDesc, this renders the error popup and must never throw.
WfDragDesc(c) {
    p := StrSplit(c, ",")
    if (p.Length != 4)
        return "(" c ")"
    return "from (" Trim(p[1]) "," Trim(p[2]) ") to (" Trim(p[3]) "," Trim(p[4]) ")"
}

; Friendly duration for a wait step's milliseconds: "2.6 s", "2 s", "800 ms".
; A range reads as "0.6 s to 1.4 s (random)". Integer math only (no float
; formatting surprises), and junk is shown raw — WfDesc must never throw, it
; renders the error popup for a failing step.
WfDurDesc(ms) {
    if RegExMatch(Trim(ms), "^(\d+)\s*-\s*(\d+)$", &m)
        return WfDurDesc(Integer(m[1])) " to " WfDurDesc(Integer(m[2])) " (random)"
    if (!IsInteger(ms) || ms < 1000)
        return ms " ms"
    whole := ms // 1000, tenth := Mod(ms // 100, 10)
    return whole (tenth ? "." tenth : "") " s"
}

; Human-readable form of an `if` condition. cond = condType, win = window,
; name = element name (used only by the element / text conditions).
WfCondDesc(cond, win, name) {
    switch cond {
        case "winexists":        return "window  " win "  is open"
        case "winnotexists":     return "window  " win "  is NOT open"
        case "elementexists":    return "`"" name "`"  is on screen in  " win
        case "elementnotexists": return "`"" name "`"  is NOT on screen in  " win
        case "textvisible":      return "the text `"" name "`"  is showing in  " win
        case "textnotvisible":   return "the text `"" name "`"  is NOT showing in  " win
    }
    return cond "  " win "  " name
}

; Friendly form of a waitfor step. c is "<condType>[,<seconds>]" and, like
; WfDurDesc, this renders the error popup — it must never throw.
WfWaitDesc(c, win, name) {
    w := WfWaitParts(c)
    body := (w.cond = "clipboardchanged")
        ? "something new is copied to the clipboard"
        : WfCondDesc(w.cond, win, name)
    return body "    (up to " w.secs "s)"
}

; Percent-encode / decode params so they survive the pipe format.
WfEncode(s) {
    s := StrReplace(s, "%", "%25")
    s := StrReplace(s, "|", "%7C")
    s := StrReplace(s, "`r", "%0D")
    return StrReplace(s, "`n", "%0A")
}
WfDecode(s) {
    s := StrReplace(s, "%0A", "`n")
    s := StrReplace(s, "%0D", "`r")
    s := StrReplace(s, "%7C", "|")
    return StrReplace(s, "%25", "%")
}

; ============================================================
;  CSV + the workflow's sheet (<Base>.inputs.csv)
;  The sheet is the workflow's data file: ask labels are its
;  input columns, collect labels its output columns. The loop
;  reads batches from it; collect steps write results back.
; ============================================================

; Minimal RFC-4180 CSV parser: quoted fields may hold commas, doubled
; quotes and even newlines. Returns an array of records (arrays of strings).
WfCsvParse(text) {
    if (SubStr(text, 1, 1) = Chr(0xFEFF))             ; a BOM that survived the read
        text := SubStr(text, 2)                       ; would glue itself to header 1
    text := StrReplace(StrReplace(text, "`r`n", "`n"), "`r", "`n")
    recs := []
    rec := []
    field := ""
    inQ := false
    len := StrLen(text)
    i := 1
    while (i <= len) {
        ch := SubStr(text, i, 1)
        if inQ {
            if (ch = '"') {
                if (SubStr(text, i + 1, 1) = '"') {   ; doubled quote -> literal quote
                    field .= '"'
                    i += 2
                    continue
                }
                inQ := false
                i += 1
                continue
            }
            field .= ch
            i += 1
            continue
        }
        switch ch {
            case '"':
                if (field = "")
                    inQ := true
                else
                    field .= ch                       ; stray quote mid-field: keep it
            case ",":
                rec.Push(field)
                field := ""
            case "`n":
                rec.Push(field)
                field := ""
                recs.Push(rec)
                rec := []
            default:
                field .= ch
        }
        i += 1
    }
    if (field != "" || rec.Length) {                  ; file didn't end with a newline
        rec.Push(field)
        recs.Push(rec)
    }
    return recs
}

; Quote a CSV field when it holds a comma, quote or newline (RFC-4180).
WfCsvField(s) {
    if !RegExMatch(s, '[,"`n`r]')
        return s
    return '"' StrReplace(s, '"', '""') '"'
}

; The workflow's sheet path, derived from its steps file.
WfSheetPath(stepsFile) {
    return RegExReplace(stepsFile, "i)\.steps\.txt$") ".inputs.csv"
}

; Ensure the sheet's header row (recs[1]) names every label; returns
; Map(label -> column index). Matching is case-insensitive on trimmed
; header cells, exactly like the loop's CSV reader; missing labels are
; appended as new columns (existing columns are never moved or renamed).
WfSheetEnsureCols(recs, labels) {
    hdr := recs[1]
    cols := Map()
    cols.CaseSense := false
    for j, h in hdr
        if (Trim(h) != "" && !cols.Has(Trim(h)))
            cols[Trim(h)] := j
    out := Map()
    out.CaseSense := false
    for l in labels {
        if !cols.Has(l) {
            hdr.Push(l)
            cols[l] := hdr.Length
        }
        out[l] := cols[l]
    }
    return out
}

; Set one cell, padding the record out to the column if it's short.
WfSheetSetCell(rec, idx, val) {
    while (rec.Length < idx)
        rec.Push("")
    rec[idx] := val
}

; A COLLECTED value made safe for a sheet Excel will open. Collect scrapes
; third-party pages, and a value starting with = + - or @ (=HYPERLINK(...),
; say) would become a live formula. Such values get a leading apostrophe —
; Excel's own "this is text" mark. Numbers are left alone, so a negative
; amount like -12.50 (or -$1,234.56) survives as a number. Only collected
; cells go through this: the user's own inputs and headers round-trip as-is.
WfSheetSafeCell(v) {
    if (v = "" || !InStr("=+-@", SubStr(v, 1, 1)))
        return v
    if IsNumber(StrReplace(StrReplace(StrReplace(v, ",", ""), "$", ""), "%", ""))
        return v
    return "'" v
}

; Does record `rec` still hold the inputs a result was produced from? Used
; before writing a result back into the row it came from: the sheet may
; have been edited (rows inserted, deleted, sorted) while a long batch ran,
; and a row number captured at the start would then point at somebody
; else's row.
WfSheetRowMatches(rec, inCols, ins) {
    for l, ci in inCols {
        cell := (ci <= rec.Length) ? rec[ci] : ""
        if !(cell == ins.Get(l, ""))
            return false
    }
    return true
}

; Serialize records back to a CSV file — UTF-8 BOM + CRLF so Excel is happy.
; Written to a temp file beside it and then moved over it, so a process
; killed mid-write (the loop's OnExit save runs while a #SingleInstance Force
; replacement is waiting to terminate it) leaves the old sheet whole, never a
; truncated one. Throws on failure like the plain write did (a locked sheet),
; after cleaning up the temp file.
WfSheetWrite(path, recs) {
    out := ""
    for rec in recs {
        line := ""
        for j, v in rec
            line .= (j > 1 ? "," : "") WfCsvField(v)
        out .= line "`r`n"
    }
    tmp := path ".tmp-" DllCall("GetCurrentProcessId", "uint")
    try {
        f := FileOpen(tmp, "w", "UTF-8")
        f.Write(out)
        f.Close()
        FileMove(tmp, path, 1)
    } catch as e {
        try f.Close()
        try FileDelete(tmp)
        throw e
    }
}

; Write collected results into the workflow's sheet. Each result is
; {src, ins, out}: src > 1 fills the collect columns of that record index
; (a loop pass fed by the sheet's own row — 1 is the header) as long as that
; row still holds `ins` (else the matching row, else a new row — see
; WfSheetRowMatches), src = 0 appends a new row holding the inputs used plus
; the values collected. Collected cells go through WfSheetSafeCell. A result
; flagged `old` (a leftover journal row — see WfLoopSaveResults, which passes
; newer results first) is dropped instead of appended when its row is already
; filled; `skipped` in the return value counts those.
; Creates the sheet if needed; input columns come before collect columns;
; extra columns and existing cells are preserved. Returns {name, err} —
; name is the file the results actually landed in: if the sheet can't be
; read or written (open in Excel, which locks CSVs), the results are
; appended to <Base>.results.csv beside it so nothing is lost. Never
; overwrites a file it couldn't read.
WfSheetApplyResults(sheetPath, askLabels, colLabels, results) {
    ; A secret input (a password) gets no column, a row written here leaves
    ; an existing one empty, and matching a result to its row compares the
    ; other inputs only — so its value is never written, whatever ins holds.
    askLabels := WfLabelsWithoutSecrets(askLabels)
    readOk := true
    recs := []
    if FileExist(sheetPath) {
        try recs := WfCsvParse(FileRead(sheetPath, "UTF-8"))
        catch
            readOk := false
    }
    if readOk {
        if !recs.Length
            recs.Push([])                              ; header row, filled in below
        inCols := WfSheetEnsureCols(recs, askLabels)
        outCols := WfSheetEnsureCols(recs, colLabels)
        claimed := Map()                               ; record index -> already filled by this save
        skipped := 0
        for r in results {
            ; A result goes back into the row it came from ONLY if that row
            ; still holds the inputs that produced it. Otherwise (the sheet
            ; was edited mid-run) find the unclaimed row that does, and failing
            ; that append it as a new row — never into someone else's row.
            dest := 0
            if (r.src > 1 && r.src <= recs.Length && !claimed.Has(r.src)
                && WfSheetRowMatches(recs[r.src], inCols, r.ins))
                dest := r.src
            else if (r.src > 1) {
                loop recs.Length - 1 {
                    k := A_Index + 1
                    if (!claimed.Has(k) && WfSheetRowMatches(recs[k], inCols, r.ins)) {
                        dest := k
                        break
                    }
                }
            }
            if (!dest && r.src > 1 && r.HasProp("old") && r.old) {
                ; A leftover from an interrupted earlier loop whose row a
                ; NEWER result already filled (the caller passes newer ones
                ; first): drop it. Appending would duplicate the row's inputs.
                superseded := false
                loop recs.Length - 1
                    if WfSheetRowMatches(recs[A_Index + 1], inCols, r.ins) {
                        superseded := true
                        break
                    }
                if superseded {
                    skipped += 1
                    continue
                }
            }
            if dest {
                claimed[dest] := true
                for l, ci in outCols
                    WfSheetSetCell(recs[dest], ci, WfSheetSafeCell(r.out.Get(l, "")))
            } else {
                rec := []
                for l, ci in inCols
                    WfSheetSetCell(rec, ci, r.ins.Get(l, ""))
                for l, ci in outCols
                    WfSheetSetCell(rec, ci, WfSheetSafeCell(r.out.Get(l, "")))
                recs.Push(rec)
            }
        }
        try {
            WfSheetWrite(sheetPath, recs)
            SplitPath(sheetPath, &name)
            return {name: name, err: "", path: sheetPath, skipped: skipped}
        }
    }
    ; Sheet unreadable or unwritable — append the results to a side file.
    alt := RegExReplace(sheetPath, "i)\.inputs\.csv$") ".results.csv"
    try {
        altRecs := FileExist(alt) ? WfCsvParse(FileRead(alt, "UTF-8")) : []
        if !altRecs.Length {
            hdr := []
            for l in askLabels
                hdr.Push(l)
            for l in colLabels
                hdr.Push(l)
            altRecs.Push(hdr)
        }
        inCols := WfSheetEnsureCols(altRecs, askLabels)
        outCols := WfSheetEnsureCols(altRecs, colLabels)
        for r in results {
            rec := []
            for l, ci in inCols
                WfSheetSetCell(rec, ci, r.ins.Get(l, ""))
            for l, ci in outCols
                WfSheetSetCell(rec, ci, WfSheetSafeCell(r.out.Get(l, "")))
            altRecs.Push(rec)
        }
        WfSheetWrite(alt, altRecs)
        SplitPath(alt, &name)
        return {name: name, err: "", path: alt, skipped: 0}
    } catch {
        return {name: "", err: "Couldn't save the collected values — the sheet and its results file "
            . "are both locked (close them in Excel and run again).", path: "", skipped: 0}
    }
}

; ============================================================
;  Studio helpers for the Add/Edit step dialog (2026-11-10)
;
;  Pure functions — text in, text out, never the disk or a built-in
;  value — so tests\studio-steps-selftest.ahk can pin what the dialog
;  offers and writes without opening the Studio. They live here (not in
;  macros\WorkflowStudio.ahk) because the Studio is a GUI macro a test
;  can't #Include.
; ============================================================

; The first `above` steps (all of them when above < 0 or too big): what a
; step inserted after them — or the step being edited at above + 1 — can
; see.
WfStepsAbove(steps, above) {
    n := (above < 0 || above > steps.Length) ? steps.Length : above
    part := []
    Loop n
        part.Push(steps[A_Index])
    return part
}

; The values the dialog's "Insert Value" drop-down offers for a step of type
; t inserted below the first `above` steps. Typing {{double braces}} by voice
; is very hard, so every value a step can use is one pick away.
; Returns an array of {label, token}: the names those steps define
; (WfVarNames of the steps above — a Set or a waitfile has a value only
; after it ran), then EVERY input of the workflow (WfAskLabels of all the
; steps — inputs are asked before step 1, so one first used further down is
; just as available here), each as itself; then the built-ins in plain
; words: today's date, the file selected in File Explorer, the Downloads,
; Documents and Desktop folders, and — for a renamefile only — the file's current
; name ({{file_name}} means something only in a rename's new name); last
; "a new value I'll type each time...", whose token is "" — the dialog then
; asks for its name (WfNewValueNameProblem) and inserts it, so a new input
; never needs braces typed by voice. Empty array for a type with no
; substituted field (ask, wait, module, else, endif), which shows no row.
WfValueChoices(steps, above, t) {
    out := []
    if !WfSubstFieldIdx(t).Length
        return out
    part := WfStepsAbove(steps, above)
    seen := Map()
    seen.CaseSense := false
    for list in [WfVarNames(part), WfAskLabels(steps)]
        for nm in list
            if !seen.Has(nm) {
                seen[nm] := true
                out.Push({label: nm, token: "{{" nm "}}"})
            }
    out.Push({label: "today's date", token: "{{date}}"})
    out.Push({label: "the file selected in File Explorer", token: "{{selected_file}}"})
    out.Push({label: "the Downloads folder", token: "{{downloads}}"})
    out.Push({label: "the Documents folder", token: "{{documents}}"})
    out.Push({label: "the Desktop folder", token: "{{desktop}}"})
    if (t = "renamefile")
        out.Push({label: "the file's current name", token: "{{file_name}}"})
    out.Push({label: "a new value I'll type each time...", token: ""})
    return out
}

; The name typed for "a new value I'll type each time..." (Insert Value):
; "" when `nm`, trimmed, can be a new input's name, else the sentence the
; dialog shows. Refused: blank; braces or "|" (the token is built from it);
; a line break or a tab; a built-in's name or file_name (it would insert
; that built-in, not a question).
WfNewValueNameProblem(nm) {
    nm := Trim(nm, " `t")
    if (nm = "")
        return "Type a short name for the value, like Client."
    if (InStr(nm, "{") || InStr(nm, "}") || InStr(nm, "|"))
        return 'Just the name — no braces and no "|".'
    if RegExMatch(nm, "[\x00-\x1F]")
        return "The name can't contain a line break or a tab."
    if (WfIsBuiltinName(nm) || StrLower(nm) == "file_name")
        return '"' nm '" is one of VoiceKit`'s own values — pick another name.'
    return ""
}

; What the file box of a NEW renamefile/movefile step starts with: the
; nearest waitfile name above the insertion point as {{Name}} (the file that
; step waited for is almost always the one to rename or move next), else
; {{selected_file}}. Returns that token, never "".
WfFileBoxPrefill(steps, above) {
    part := WfStepsAbove(steps, above)
    i := part.Length
    while (i >= 1) {
        s := part[i]
        if (s[1] = "waitfile" && Trim(s[2]) != "")
            return "{{" Trim(s[2]) "}}"
        i -= 1
    }
    return "{{selected_file}}"
}

; The name a NEW waitfile step starts with: "Download", or "Download 2",
; "Download 3" … when the workflow already defines that name anywhere (two
; waitfile steps under one name would make the second overwrite the first).
; Returns the first free one ("Download 100" past 99, never "").
WfWaitfileNamePrefill(steps) {
    taken := Map()
    taken.CaseSense := false
    for nm in WfVarNames(steps)
        taken[nm] := true
    if !taken.Has("Download")
        return "Download"
    Loop 98 {
        nm := "Download " (A_Index + 1)
        if !taken.Has(nm)
            return nm
    }
    return "Download 100"
}

; Insert Value: `token` put into `text` in place of the selection selStart …
; selEnd (0-based character offsets, as an Edit control's EM_GETSEL reports
; them; an empty selection is just the caret). Out-of-range or reversed
; offsets are clamped and ordered, so a stale caret can't throw. Returns
; {text, caret} — the new text and the offset just after the token.
WfInsertToken(text, selStart, selEnd, token) {
    n := StrLen(text)
    s := IsInteger(selStart) ? Max(0, Min(n, selStart)) : n
    e := IsInteger(selEnd) ? Max(0, Min(n, selEnd)) : s
    if (e < s)
        tmp := s, s := e, e := tmp
    return {text: SubStr(text, 1, s) token SubStr(text, e + 1), caret: s + StrLen(token)}
}

; A waitfile <where> after Browse for Folder picked `folder`: the folder,
; written with {{downloads}} / {{documents}} / {{desktop}} when it is in one
; of those (WfKnownFolderShorten), plus the wildcard pattern the box already
; held ("*.pdf" stays "only PDFs", now in that folder). A pattern without *
; or ? (one exact name in Downloads) is dropped: after a "\" it would read
; as a folder name (WfWhereParts); to wait for one exact name in another
; folder, give the name a *. Returns the new <where>, "" for "".
WfWhereWithFolder(where, folder) {
    if (folder = "")
        return ""
    f := WfKnownFolderShorten(WfFolderNoSlash(folder))
    pat := ""
    try pat := WfWhereParts(where).pattern
    if !RegExMatch(pat, "[*?]")
        return f
    return (SubStr(f, -1) = "\" ? f : f "\") pat
}

; The save-time information line for a workflow's INPUTS (WfAskLabels: the
; ask labels and every {{Name}} nothing defines — "a {{Column}} is a
; column", 2026-11-10): "" when it has none, else
; "This workflow asks for: Client, Tax year — each time it runs, or from your sheet."
WfInputsLine(steps) {
    labels := WfAskLabels(steps)
    if !labels.Length
        return ""
    s := ""
    for l in labels
        s .= (A_Index > 1 ? ", " : "") l
    return "This workflow asks for: " s " — each time it runs, or from your sheet."
}

; The inputs in a few words, for the Studio's one-line status bar after a
; save: "" when there are none, "it asks for: Client, Tax year" for up to
; three, "it asks for 5 values: Client, Tax year, Amount, ..." above that.
WfInputsBrief(steps) {
    labels := WfAskLabels(steps)
    if !labels.Length
        return ""
    s := ""
    for l in labels {
        if (A_Index > 3) {
            s .= ", ..."
            break
        }
        s .= (A_Index > 1 ? ", " : "") l
    }
    return "it asks for" (labels.Length > 3 ? " " labels.Length " values" : "") ": " s
}

; The save-time WARNING text (a Yes/No question) for the names
; WfUndefinedVars still reports — only names in the excepted fields now: ""
; when there are none. Two groups, each with advice that fits what happens:
; a name in a keys step or a capture command line stays exactly as written
; there (the old wording); a name only in a rename/move's FILE is no text at
; all — the run stops at that step — so it gets its own sentence (a typo of
; a waitfile name, or a missing "Wait for a new file" step). The inputs
; line (WfInputsLine) rides along when there is one, so the one dialog tells
; the whole story.
WfUndefinedWarning(steps) {
    u := WfUndefinedVars(steps)
    if !u.Length
        return ""
    typed := Map(), typed.CaseSense := false        ; names in a keys step / a command line
    for s in steps
        for idx in WfSubstFieldIdx(s[1]) {
            if !(WfInputExcepted(s[1], idx) && !(s[1] = "renamefile" || s[1] = "movefile"))
                continue
            txt := (s.Length >= idx) ? s[idx] : "", pos := 1
            while (at := RegExMatch(txt, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
                typed[m[1]] := true
                pos := at + StrLen(m[0])
            }
        }
    lt := "", lf := ""
    for nm in u
        if typed.Has(nm)
            lt .= "`n    {{" nm "}}"
        else
            lf .= "`n    {{" nm "}}"
    info := WfInputsLine(steps)
    out := ""
    if (lt != "")
        out .= "These values are used but never set by this workflow:`n" lt "`n`n"
            . "They'll be typed exactly as written. Add an Ask, Collect or Set step "
            . "if you meant them to hold something."
    if (lf != "")
        out .= (out != "" ? "`n`n" : "")
            . "A Rename or Move step names its file by a value nothing sets:`n" lf "`n`n"
            . "The run would stop at that step. Check the spelling, or add a "
            . "`"Wait for a new file`" step above it."
    return out (info != "" ? "`n`n" info : "") "`n`nCarry on anyway?"
}
