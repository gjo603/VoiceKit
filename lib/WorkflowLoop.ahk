#Requires AutoHotkey v2.0
; ============================================================
;  WorkflowLoop.ahk — run a saved workflow's steps over and over
;  until the user stops it. Powers the "loop <name>" shortcuts.
;
;  Self-contained: it pulls in its own dependencies so it loads
;  cleanly on its own as well as via LoopRunner.ahk —
;    Workflow.ahk -> WorkflowLoad, RunWorkflowSteps (and Acc.ahk)
;    Theme.ahk    -> ThemeBar, ShowBottomLeft
;  (%A_LineFile% resolves relative to THIS file, so it works no
;  matter which script includes it. Do not also #Include these
;  from the host, or AHK will report duplicate definitions.)
;
;  Stop while looping: the floating "Stop Looping" button
;  (voice: "click stop looping") or Ctrl+Alt+Shift+X. Stopping is
;  immediate — the engine polls the abort hook (wfRunAbortCheck)
;  between steps and inside its waits, so even a long Wait step or
;  a window-wait ends right away, with no failure popup. A loop
;  also stops on its own if a step fails (so a broken workflow
;  can't spin).
;
;  Workflows with `ask` steps: before looping starts, a chooser
;  offers ways to feed the loop. The lead option is the workflow's
;  own INPUTS SHEET — workflows\<Base>.inputs.csv, created on
;  demand with one column per input and opened in Excel/Notepad;
;  fill one row per run, save, and "Run from my sheet" runs the
;  list (the sheet stays there to edit and re-run later). The
;  chooser also imports any CSV, takes typed-in rows, or falls
;  back to asking each pass, and sets the pause between runs
;  (remembered per workflow in logs\settings.ini [Loop]). With a
;  batch, the loop runs the rows in order and stops by itself.
;
;  Workflows with `collect` steps write what they grabbed back to
;  the sheet after the loop: a batch fed BY the sheet fills the
;  collect columns of each row that ran; any other pass appends a
;  row (inputs used + values collected). If the sheet is locked
;  (open in Excel), results go to <Base>.results.csv instead. Each
;  pass's results are also journaled to logs\loop-journal as it
;  completes, so a loop that is replaced, killed or crashes before
;  that save loses nothing: the next save of the same workflow
;  merges the leftovers in (see WfLoopSaveResults).
; ============================================================
#Include "%A_LineFile%\..\Workflow.ahk"
#Include "%A_LineFile%\..\Theme.ahk"

global wfLoopStop := false

; Run stepsFile top-to-bottom repeatedly, pausing delayMs between passes,
; until stopped or a step fails. Shows a small always-on-top status bar.
; batchFile (the MCP's run_workflow_batch, via LoopRunner's 2nd argument)
; skips the chooser entirely: the CSV's rows are the batch — one pass per
; row, the workflow's remembered pause, Stop bar still up. Passing the
; workflow's own sheet as batchFile fills collected values into its rows.
;
; Returns the run's outcome as a string — "ok", "failed", "stopped",
; "cancelled" or "error" — so LoopRunner.ahk can exit with a code that
; means something. Before this it always exited 0, and a batch that died
; halfway was indistinguishable from one that worked.
;
; ONE PASS PER SELECTED FILE (2026-11-10, "open loop <name>"): a workflow
; that uses {{selected_file}} — and not {{selected_files}} — started with
; several files selected asks once (locally, naming the first few files),
; then runs once per file with the selection pinned to that one file, in
; selection order, and ends by itself. Its inputs are asked PER FILE, each
; dialog saying which file it is for and prefilled with the previous
; file's answers: asking once would rename the second client's W-2 under
; the first client's name, hidden behind a " (2)". One file selected keeps
; the old behaviour exactly (the chooser, sheet rows on that one file); a
; headless batch never enters this mode.
;
; handOver: a plain "open <name>" with several files selected started this
; loop (lib\Workflow.ahk WfSelectionHandOver, LoopRunner's third argument).
; Such a loop runs one pass per file or nothing: the selection is read again
; here, a moment after the run saw several files, and when it no longer
; holds several (one, none, or the workflow was changed and no longer works
; on one file) nothing runs — the ordinary loop would repeat until stopped,
; with no question asked, and a plain "open <name>" must never become that.
; It is recorded as cancelled and the user is told to select the files
; again. "Only folders are selected" keeps its own error. Ignored for a
; headless batch.
RunWorkflowLoop(stepsFile, phrase, delayMs := 1500, batchFile := "", handOver := false) {
    global wfLoopStop, wfRunName, wfRunQuiet, wfSelection, wfFileModeSeam
    wfLoopStop := false
    wfRunName := WfRunNameFromFile(stepsFile)
    seam := wfFileModeSeam
    ; A headless batch has no one to dismiss a modal: failures are recorded
    ; and tray-notified instead, so the process can actually exit and report.
    ; The file-mode test seam is quiet for the same reason (a test has no
    ; one to dismiss it either).
    wfRunQuiet := (batchFile != "") || IsObject(seam)

    if !FileExist(stepsFile)
        return WfLoopEarlyError("Workflow file not found: " stepsFile
            , "Workflow file not found:`n" stepsFile)
    steps := WorkflowLoad(stepsFile)
    if !steps.Length
        return WfLoopEarlyError("This workflow has no steps to loop.", , "Icon!")
    ; {{selected_file(s)}}: ONE snapshot for the whole loop, taken before the
    ; chooser — every pass works on the same files, even if a pass opens
    ; another Explorer window. The engine's per-pass check reuses it. (A
    ; loop is its own fresh process, so nothing has been snapshotted yet —
    ; unless the host pinned a selection on purpose, which is kept.)
    ; files: the snapshot when this is a one-pass-per-file loop, else "".
    ; Decided BEFORE the precheck, which refuses several files for the
    ; singular — the very case this mode exists for.
    ; folders: how many selected FOLDERS file mode leaves out (a workflow
    ; that renames or moves files must not stop at the first folder).
    folders := 0, ferr := ""
    files := (batchFile = "") ? WfLoopFileModeFiles(steps, &ferr, &folders) : ""
    if (ferr != "")
        return WfLoopEarlyError(ferr, , "Icon!")
    if (handOver && batchFile = "" && !IsObject(files))
        return WfLoopHandOverGone(phrase)
    if (!IsObject(files) && (serr := WfSelectionPrecheck(steps)))
        return WfLoopEarlyError(serr, , "Icon!")

    ; Workflows that ask for input: batch the answers up front (the
    ; workflow's inputs sheet, any CSV, or typed-in rows — one loop pass
    ; per row), or fall back to asking every pass. rows = "" means no
    ; batch. The chooser also sets the pause between passes.
    rows := ""
    fromSheet := false
    SplitPath(stepsFile, &fname, &fdir)
    base := RegExReplace(fname, "i)\.steps\.txt$")
    sheetPath := fdir "\" base ".inputs.csv"
    labels := WfAskLabels(steps)
    if IsObject(files) {
        ; The files are the rows: no chooser. The pause is the workflow's
        ; remembered one, as a batch uses.
        if !WfLoopConfirmFiles(files, phrase, folders) {
            WfRunRecordSimple(wfRunName, "cancelled", "Cancelled at the question about running it once for each selected file.")
            return "cancelled"
        }
        delayMs := (IsObject(seam) && seam.HasProp("pauseMs")) ? seam.pauseMs
            : Round(Number(WfLoopDelayLoad(base)) * 1000)
    } else if (batchFile != "") {
        ; Headless batch: the CSV must name every input in its header, same
        ; validation as the chooser's import. No dialogs — this path is for
        ; programmatic callers (Claude via MCP); the Stop bar still shows.
        err := ""
        batchRows := ""
        try batchRows := WfLoopCsvRows(labels, FileRead(batchFile, "UTF-8"), &err)
        catch
            err := "Couldn't read the batch file:`n" batchFile
        if !IsObject(batchRows)
            return WfLoopEarlyError(err, "Can't run the batch.`n`n" err)
        rows := batchRows
        fromSheet := WfLoopIsOwnSheet(batchFile, sheetPath)
        ; The remembered pause — or the file-mode test seam's, so a self-test
        ; never depends on logs\settings.ini (let alone writes it).
        delayMs := (IsObject(seam) && seam.HasProp("pauseMs")) ? seam.pauseMs
            : Round(Number(WfLoopDelayLoad(base)) * 1000)
    } else if labels.Length {
        plan := WfLoopInputPlan(labels, phrase, base, sheetPath)
        if !IsObject(plan) {
            WfRunRecordSimple(wfRunName, "cancelled", "Cancelled at the loop input chooser.")
            return "cancelled"                   ; cancelled
        }
        if (plan.mode = "rows") {
            rows := plan.rows
            fromSheet := plan.fromSheet          ; sheet rows get results written back beside them
        }
        delayMs := plan.delayMs
    }
    ; A secret input (a password) the rows don't carry — no column for it,
    ; or an empty cell — is asked for ONCE, here, before the first pass, and
    ; kept in memory for this loop only: a looped sign-in never needs the
    ; password in a file. A cell the user filled in by hand is used as is.
    if (IsObject(rows) && !WfLoopFillSecrets(rows, labels, phrase)) {
        WfRunRecordSimple(wfRunName, "cancelled", "Cancelled at the question for a password.")
        return "cancelled"
    }
    colLabels := WfCollectLabels(steps)
    results := []                                ; {src, ins, out} per completed pass that collected

    ; Every completed pass that collected something is ALSO appended to a
    ; journal on disk the moment it finishes, so a loop that never reaches
    ; its own save below — replaced by another loop (#SingleInstance Force),
    ; killed, crashed — leaves its rows behind instead of losing hours of
    ; them. The save merges the journal's leftovers from dead runs of this
    ; workflow too, and deletes a journal only once its rows landed. OnExit
    ; covers the polite exits (a replacing loop, Exit from the tray).
    journal := WfLoopJournalNew(base)
    savedResults := false
    SaveResults() {
        savedResults := true
        return WfLoopSaveResults(sheetPath, labels, colLabels, results, base, journal)
    }
    FlushOnExit(reason, code) {
        if savedResults
            return 0
        try {
            if (WfRunOutcome() != "failed")      ; mid-pass or between passes: it didn't finish
                WfRunRecordUpdate(Map("outcome", "stopped"
                    , "reason", "The loop was closed (" reason ") before it finished."))
        }
        try SaveResults()
        return 0                                 ; never block the exit
    }
    OnExit(FlushOnExit)

    ; Make each pass abortable from the inside: the engine polls this
    ; between steps and inside its waits, so Stop cuts in mid-pass (a
    ; captured 20 s Wait step can't hold the loop hostage) instead of
    ; waiting for the pass to finish.
    global wfRunAbortCheck
    wfRunAbortCheck := (*) => wfLoopStop

    ; ---- floating status bar (bottom-left, clear of the taskbar) ----
    bar := Gui("+AlwaysOnTop +ToolWindow -Caption +Border")
    bar.MarginX := 14, bar.MarginY := 11
    bar.SetFont("s10 bold", "Segoe UI")
    bar.AddText("ym", "Looping")
    bar.SetFont("s10 norm", "Segoe UI")
    barNote := bar.AddText("x+12 yp w280", phrase)
    barCount := bar.AddText("x+8 yp w80 Right", "run 0")
    bar.SetFont("s11 bold", "Segoe UI")
    barBtn := bar.AddButton("x+12 yp-8 w160 h36 Default", "■  Stop Looping")
    bar.SetFont("s10 norm", "Segoe UI")
    barBtn.OnEvent("Click", (*) => WfLoopRequestStop())
    ThemeBar(bar, barNote, barCount, barBtn)
    ShowBottomLeft(bar)

    i := 0
    ok := true
    passes := 0                                  ; passes that actually completed
    cancelled := false
    loopStarted := A_Now                         ; the engine re-stamps per pass; this is the whole run
    ; How many passes are planned: the batch's rows or the selected files
    ; (limited); otherwise it runs until stopped.
    limited := IsObject(rows) || IsObject(files)
    planned := IsObject(rows) ? rows.Length : IsObject(files) ? files.Length : 0
    prevVals := ""                               ; file mode: the previous file's answers
    ; Every other loop shares ONE selection snapshot across its passes, and
    ; each pass gets its own copy of it: a rename or move of
    ; {{selected_file}} updates the pass's selection (the value follows the
    ; file), and that must not reach the next pass — row 2 of a sheet would
    ; rename or move the very file row 1 already did (2026-11-10). With a
    ; copy, pass 2 finds the file gone and stops ("isn't there").
    snapshot := (!IsObject(files) && IsObject(wfSelection)) ? wfSelection.Clone() : ""
    loop {
        if wfLoopStop
            break
        if (limited && i >= planned)
            break
        i += 1
        barCount.Text := IsObject(rows) ? ("row " i "/" planned)
            : IsObject(files) ? ("file " i "/" planned) : ("run " i)
        ; A fresh one-file array per pass: the engine's precheck reuses a
        ; pinned selection, and a renamefile/movefile on {{selected_file}}
        ; updates wfSelection[1] — which must never reach the shared list.
        if IsObject(files)
            wfSelection := [files[i]]
        else if IsObject(snapshot)
            wfSelection := snapshot.Clone()
        ; Ask-each-pass mode gathers HERE (not inside the engine) so the
        ; answers can be saved beside anything the pass collects.
        passVals := ""
        if (!IsObject(rows) && labels.Length) {
            if IsObject(files) {
                SplitPath(files[i], &fileName)
                passVals := WfGatherInputs(steps, "File " i " of " planned ": " fileName, prevVals)
            } else
                passVals := WfGatherInputs(steps)
            if !IsObject(passVals) {
                cancelled := true
                break                      ; cancelled an ask dialog — stop quietly
            }
            prevVals := passVals
        }
        collected := Map()
        collected.CaseSense := false
        ok := RunWorkflowSteps(steps, IsObject(rows) ? rows[i] : passVals, collected)
        if ok
            passes += 1
        ; ins never holds a secret input: the results, the journal and the
        ; sheet only ever see the other inputs.
        if (ok && collected.Count) {
            results.Push({src: (fromSheet && rows[i].HasProp("srcRec")) ? rows[i].srcRec : 0
                , ins: WfInputsWithoutSecrets(IsObject(rows) ? rows[i] : passVals)
                , out: collected})
            WfLoopJournalAppend(journal, results[results.Length])
        }
        if !ok                             ; a step failed (its popup already showed) or Stop cut the pass short
            break
        if (limited && i >= planned)
            break                          ; last row / file done — skip the trailing pause
        WfLoopSleep(delayMs)               ; interruptible pause; also returns at once if stop was requested
    }
    bar.Destroy()
    wfRunAbortCheck := ""                  ; runs outside the loop are not abortable
    ; Save whatever the completed passes collected — even after a stop or a
    ; failed pass, the earlier rows' results are worth keeping.
    resNote := SaveResults()
    OnExit(FlushOnExit, 0)

    ; Finish the record the engine started for the last pass by adding what
    ; only the loop knows: how many passes completed out of how many were
    ; planned. The engine's own outcome already covers ok / failed / stopped
    ; mid-pass; the two cases it can't see are a cancelled input dialog and a
    ; Stop pressed during the pause BETWEEN passes.
    if (cancelled)
        WfRunRecordUpdate(Map("outcome", "cancelled"))
    else if (wfLoopStop && WfRunOutcome() != "failed")
        WfRunRecordUpdate(Map("outcome", "stopped"))
    WfRunRecordUpdate(Map("passes_done", passes
        , "passes_total", limited ? planned : passes
        , "collected_rows", results.Length
        , "loop_started", loopStarted
        , "loop_started_text", FormatTime(loopStarted, "yyyy-MM-dd HH:mm:ss")))
    outcome := WfRunOutcome()

    ; A finished loop reports on the TRAY, never with a dialog — batches and
    ; user-driven loops alike. The run is recorded and logged by now
    ; (logs\workflow-runs.ini / .log) and any collected values are already
    ; saved, so a modal at the end said nothing new and had to be dismissed
    ; before the user could get on with anything. It was also the reason a
    ; headless batch could sit forever with its caller waiting on the process.
    if (limited && ok && !cancelled && !wfLoopStop && i >= planned) {
        done := IsObject(files)                  ; a count only — never a file name
            ? "Done — ran '" phrase "' for " planned " files."
            : "Done — ran '" phrase "' for all " planned " row" (planned = 1 ? "" : "s") "."
        WfTray(done (resNote != "" ? "`n" resNote : ""), "VoiceKit", "Iconi")
    } else if (IsObject(files) && !cancelled) {
        ; One pass per file, cut short by a failure or a Stop: say how far
        ; it got — counts only, never a file name — so the user knows which
        ; files are done and which are untouched (2026-11-10).
        far := (!ok && !wfLoopStop) ? "File " i " of " planned " didn't finish, so the loop stopped. " passes " "
                . (passes = 1 ? "file was" : "files were") " done before it; the rest were left alone."
            : "Stopped after " passes " of " planned " files; the rest were left alone."
        WfTray(far (resNote != "" ? "`n" resNote : ""), "VoiceKit", "Icon!")
    } else if (resNote != "")
        WfTray(resNote, "VoiceKit", "Iconi")
    return outcome
}

; A loop that can't start: record it FIRST (whoever launched a headless
; batch reads the record, and a popup blocks), then tell the user — on the
; tray for a headless batch (wfRunQuiet: nobody may be there, and a modal
; would hold the process open so it never exits with its code), a dialog
; otherwise. Returns "error", so callers can `return WfLoopEarlyError(...)`.
WfLoopEarlyError(reason, popup := "", icon := "Iconx") {
    global wfRunName, wfRunQuiet
    WfRunRecordSimple(wfRunName, "error", reason)
    msg := popup != "" ? popup : reason
    if wfRunQuiet
        WfTray(WfOneLine(msg, 200), "VoiceKit loop", icon)
    else
        MsgBox(msg, "VoiceKit loop", icon " 262144")      ; 262144 = always-on-top
    return "error"
}

; A handed-over loop that found no longer several files selected: nothing
; runs. Recorded as cancelled with fixed words (no file name), then one
; sentence for the user: on the tray when quiet (the file-mode test seam),
; otherwise an always-on-top popup, as the loop's other refusals do.
; Returns "cancelled" (LoopRunner exits 2, as for any cancel).
WfLoopHandOverGone(phrase) {
    global wfRunName, wfRunQuiet
    WfRunRecordSimple(wfRunName, "cancelled", "Handed over for several selected files, but they were no "
        . "longer selected when the loop started - nothing ran.")
    msg := "The files were no longer selected when the loop started, so nothing ran "
        . Chr(0x2014) " select them again in File Explorer and say `"open " phrase "`"."
    if wfRunQuiet
        WfTray(msg, "VoiceKit loop", "Icon!")
    else
        MsgBox(msg, "VoiceKit loop", "Icon! 262144")      ; 262144 = always-on-top
    return "cancelled"
}

; The selection to run one pass per file over, or "" when this loop is not
; that kind: the workflow uses {{selected_file}} and NOT {{selected_files}}
; (in a pass the selection is one file, so the plural would silently shrink
; to it), and more than one file is selected. Takes the snapshot if the
; host hasn't pinned one. A copy, in selection order: each pass replaces
; wfSelection with its own one-file array.
;
; Folders (2026-11-10): when the workflow renames or moves files, the
; selected FOLDERS are left out — a stray Ctrl+A in a client folder with
; subfolders would otherwise stop the loop at the first one ("That's a
; folder"), after the confirmation promised every item. `folders` = how
; many were left out; only folders selected sets `err` (the run can't
; start). A workflow without such a step keeps every item: a folder may be
; what it wants. File mode still needs MORE than one selected ITEM.
WfLoopFileModeFiles(steps, &err := "", &folders := 0) {
    global wfSelection
    err := "", folders := 0
    u := WfSelectionUsage(steps)
    if (!u.single || u.plural)
        return ""
    if !IsObject(wfSelection)
        wfSelection := ExplorerSelectedFiles()
    if (wfSelection.Length <= 1)
        return ""
    if !WfLoopMovesFiles(steps)
        return wfSelection.Clone()
    files := []
    for p in wfSelection
        if DirExist(p)
            folders += 1
        else
            files.Push(p)
    if !files.Length {
        err := "Only folders are selected — this workflow renames or moves files."
        return ""
    }
    return files
}

; Before a loop that has its rows: every secret input (WfIsSecretInput) that
; some row leaves empty — the sheet has no column for it, or the cell is
; blank — is asked for once (a masked box, the workflow's name above it) and
; the answer put into those rows, in memory only. Rows that have it keep
; their own. False when the question was cancelled.
WfLoopFillSecrets(rows, labels, phrase) {
    for l in labels {
        if !WfIsSecretInput(l)
            continue
        missing := false
        for row in rows
            if (row.Get(l, "") = "") {
                missing := true
                break
            }
        if !missing
            continue
        ans := WfAskInputDialog(l, "", "Used for every row of " phrase ". Not saved anywhere.")
        if !IsObject(ans)
            return false
        for row in rows
            if (row.Get(l, "") = "")
                row[l] := ans.text
    }
    return true
}

; Does the workflow have a renamefile or movefile step?
WfLoopMovesFiles(steps) {
    for s in steps
        if (s[1] = "renamefile" || s[1] = "movefile")
            return true
    return false
}

; "Run it once for each file?" — asked once, before anything runs, on THIS
; machine only: it names the first five files, so it is never recorded or
; logged. Default Yes; above 20 files default No, because a stray Ctrl+A in
; a client folder should not start a hundred renames on one Enter. True to
; go ahead. The test seam (wfFileModeSeam) answers instead and keeps what
; would have been asked. folders: how many selected folders were left out
; (WfLoopFileModeFiles) — then the question counts both and says so.
WfLoopConfirmFiles(files, phrase, folders := 0) {
    global wfFileModeSeam
    n := files.Length
    lot := n > 20
    if folders
        msg := (lot ? "That's a lot of files — " : "") (n + folders) " items are selected: "
            . n (n = 1 ? " file" : " files") " and " folders (folders = 1 ? " folder" : " folders") ". "
            . (n = 1 ? "Run `"" phrase "`" on that one file?"
                : "Run `"" phrase "`" once for each of the " n " files, one after another?")
            . (folders = 1 ? " (The folder is left alone.)`n" : " (The folders are left alone.)`n")
    else
        msg := (lot ? "That's a lot of files — " : "") n " files are selected. Run `"" phrase
            . "`" once for each file, one after another?`n"
    loop Min(5, n) {
        SplitPath(files[A_Index], &nm)
        msg .= "`n    " nm
    }
    if (n > 5)
        msg .= "`n    …and " (n - 5) " more"
    if IsObject(wfFileModeSeam) {
        wfFileModeSeam.asked := msg
        wfFileModeSeam.defaultNo := lot
        return wfFileModeSeam.HasProp("confirm") && wfFileModeSeam.confirm
    }
    return MsgBox(msg, "VoiceKit loop", "YesNo Icon? 262144" (lot ? " Default2" : "")) = "Yes"   ; 262144 = always-on-top
}

; ------------------------------------------------------------
;  The results journal — collected values that survive a loop
;  which never reaches its own save (replaced, killed, crashed).
;
;  One file per loop run: <logs>\loop-journal\<Base>.<stamp>-<pid>.jnl,
;  one line per completed pass that collected something:
;      src|<nIns>|<nOut>|in-label|in-value|...|out-label|out-value|...
;  every field WfEncode'd (so | % and newlines survive). Lives under
;  the logs folder (WfLogDir — the self-tests redirect it), never
;  beside the workflow, so it isn't mistaken for user data.
; ------------------------------------------------------------
WfLoopJournalDir() => WfLogDir() "\loop-journal"

WfLoopJournalNew(base) {
    return WfLoopJournalDir() "\" base "." A_Now "-" DllCall("GetCurrentProcessId", "uint") ".jnl"
}

; Append one pass's {src, ins, out}. Never throws — a journal hiccup must not
; be what stops the loop (the in-memory copy still gets saved at the end).
WfLoopJournalAppend(path, r) {
    try {
        line := WfEncode(r.src) "|" r.ins.Count "|" r.out.Count
        for k, v in r.ins
            line .= "|" WfEncode(k) "|" WfEncode(v)
        for k, v in r.out
            line .= "|" WfEncode(k) "|" WfEncode(v)
        SplitPath(path, , &dir)
        if !DirExist(dir)
            DirCreate(dir)
        loop 5 {
            try {
                FileAppend(line "`n", path, "UTF-8")
                return true
            }
            Sleep(50)
        }
    }
    return false
}

; A journal file back into results ([{src, ins, out}, ...]). Malformed lines
; (a write cut off by a hard kill) are skipped rather than trusted.
WfLoopJournalRead(path) {
    out := []
    txt := ""
    try txt := FileRead(path, "UTF-8")
    Loop Parse txt, "`n", "`r" {
        if (A_LoopField = "")
            continue
        f := StrSplit(A_LoopField, "|")
        if (f.Length < 3 || !IsInteger(f[2]) || !IsInteger(f[3]))
            continue
        nIn := Integer(f[2]), nOut := Integer(f[3])
        if (f.Length != 3 + 2 * (nIn + nOut))
            continue
        ins := Map(), outs := Map()
        ins.CaseSense := false, outs.CaseSense := false
        idx := 4
        loop nIn {
            ins[WfDecode(f[idx])] := WfDecode(f[idx + 1])
            idx += 2
        }
        loop nOut {
            outs[WfDecode(f[idx])] := WfDecode(f[idx + 1])
            idx += 2
        }
        src := WfDecode(f[1])
        out.Push({src: IsInteger(src) ? Integer(src) : 0, ins: ins, out: outs})
    }
    return out
}

; Journals of this workflow left behind by loops that are no longer running
; (a live process's journal is its own business). Oldest first.
WfLoopJournalOrphans(base, own) {
    found := []
    try {
        Loop Files WfLoopJournalDir() "\" base ".*.jnl" {
            if (A_LoopFileFullPath = own)
                continue
            if !RegExMatch(A_LoopFileName, "i)^\Q" base "\E\.\d{14}-(\d+)\.jnl$", &m)
                continue
            pid := Integer(m[1])
            if (pid != DllCall("GetCurrentProcessId", "uint") && ProcessExist(pid))
                continue
            found.Push(A_LoopFileFullPath)
        }
    }
    return found
}

; Save this run's results plus any orphaned journals' into the sheet (or its
; .results.csv fallback). Journals are deleted only once their rows have
; landed somewhere; if nothing could be written they stay for the next save.
; Returns the tray note ("" when there was nothing to save).
;
; NEWER RESULTS WIN. The usual way to recover from a crashed sheet loop is to
; run it from the sheet again, so a leftover journal's row and this run's row
; are often the same row. The row-filling results (src > 1) therefore go to
; WfSheetApplyResults newest first — this run's, then the leftovers from the
; newest journal/line back — so the newest one claims the row, and a leftover
; is marked `old`: when its row is already taken it is DROPPED, never
; appended (appending would duplicate the inputs, and the next "Run from my
; sheet" would run that row twice). Appended rows (src = 0) keep their
; chronological order, leftovers first.
WfLoopSaveResults(sheetPath, labels, colLabels, results, base, journal) {
    old := [], merged := []
    for f in WfLoopJournalOrphans(base, journal) {
        rs := WfLoopJournalRead(f)
        for x in rs {
            x.old := true
            old.Push(x)
        }
        merged.Push(f)
    }
    all := []
    for x in results
        if (x.src > 1)
            all.Push(x)
    loop old.Length {
        x := old[old.Length - A_Index + 1]
        if (x.src > 1)
            all.Push(x)
    }
    for x in old
        if !(x.src > 1)
            all.Push(x)
    for x in results
        if !(x.src > 1)
            all.Push(x)
    if !all.Length {
        for f in merged                          ; empty leftovers: nothing to keep
            try FileDelete(f)
        try FileDelete(journal)
        return ""
    }
    ; A leftover journal may carry columns this version of the workflow no
    ; longer has — keep them rather than drop what was collected.
    ins := WfLoopLabelUnion(labels, all, "ins")
    outs := WfLoopLabelUnion(colLabels, all, "out")
    r := WfSheetApplyResults(sheetPath, ins, outs, all)
    if (r.err != "")
        return r.err " (Kept in logs\loop-journal — they'll be saved next time this loop runs.)"
    for f in merged
        try FileDelete(f)
    try FileDelete(journal)
    note := "Collected values saved to " r.name "."
    kept := old.Length - r.skipped
    if (kept > 0)
        note .= " (Including " kept " row(s) an interrupted earlier loop left behind.)"
    if (r.skipped > 0)
        note .= " (" r.skipped " older value(s) from an interrupted loop were replaced by this run's.)"
    return note
}

; labels, plus any key the results' `which` Maps carry that it doesn't
; (case-insensitive), in first-seen order.
WfLoopLabelUnion(labels, results, which) {
    seen := Map()
    seen.CaseSense := false
    out := []
    for l in labels
        if !seen.Has(l) {
            seen[l] := true
            out.Push(l)
        }
    for r in results
        for k in r.%which%
            if !seen.Has(k) {
                seen[k] := true
                out.Push(k)
            }
    return out
}

; Open a CSV in its default app (Excel if present), falling back to
; Notepad when .csv has no association.
; Under a self-test, wfFileModeSeam.OpenFile (a Func(path)) stands in, so
; "Edit my sheet" can be pressed without opening the user's own Excel.
WfLoopOpenFile(path) {
    global wfFileModeSeam
    if (IsObject(wfFileModeSeam) && wfFileModeSeam.HasProp("OpenFile")) {
        f := wfFileModeSeam.OpenFile
        return f(path)
    }
    try Run('"' path '"')
    catch
        try Run('notepad.exe "' path '"')
}

; ------------------------------------------------------------
;  Batched inputs for looping workflows that ask for input
; ------------------------------------------------------------

; Chooser: how should this loop get its inputs, and how long should it
; pause between runs? Leads with the workflow's own inputs sheet
; (<Base>.inputs.csv beside the steps file — created on demand, edited
; in Excel/Notepad, re-read every time, so a list is easy to tweak and
; re-run). Returns
;   {mode:"rows", rows:[Map(label->answer), ...], delayMs}  — batch
;   {mode:"each", delayMs}                                  — ask every pass
;   ""                                                      — cancelled
WfLoopInputPlan(labels, phrase, base, sheetPath) {
    result := ""
    joined := ""
    for l in labels
        joined .= (A_Index > 1 ? "  ·  " : "") l
    d := Gui("+AlwaysOnTop", "Loop " phrase)
    dh := 0                             ; d.Hwnd, captured below pre-Show
    d.SetFont("s10", "Segoe UI")
    d.AddText("xm w460", "Each run of '" phrase "' needs these answers:")
    d.SetFont("s10 bold")
    d.AddText("xm y+4 w460", joined)
    d.SetFont("s10 norm")
    d.AddText("xm y+12 Section", "Pause between runs:")
    edDelay := d.AddEdit("x+8 yp-3 w56 Right", WfLoopDelayLoad(base))
    d.AddText("x+6 ys", "seconds  (remembered for this workflow)")
    hint := d.AddText("xm y+12 w460 r3", "")
    ThemeDim(hint)
    btnSheetRun  := d.AddButton("xm y+8 w460 h34", "▶  Run from my sheet")
    btnSheetEdit := d.AddButton("xm y+8 w460 h34", "✎  Edit my sheet")
    other := d.AddText("xm y+12 w460", "Other ways to feed it:")
    ThemeDim(other)
    btnCsv  := d.AddButton("xm y+4 w460 h30", "Import a CSV file I already have")
    btnType := d.AddButton("xm y+8 w460 h30", "Type the rows in here")
    btnEach := d.AddButton("xm y+8 w460 h30", "Ask me before each run")
    btnCancel := d.AddButton("xm y+12 w120", "Cancel")

    ; Rows currently in the sheet: -1 no sheet yet, 0 sheet but nothing
    ; usable, N ready rows. Cheap and never throws (the watcher calls it).
    SheetRows() {
        if !FileExist(sheetPath)
            return -1
        rows := "", err := ""
        try rows := WfLoopCsvRows(labels, FileRead(sheetPath, "UTF-8"), &err)
        return IsObject(rows) ? rows.Length : 0
    }
    ; Reflect the sheet's state in the two sheet buttons; the ready one
    ; gets the Default accent so Enter (and the eye) lands right.
    Refresh() {
        n := SheetRows()
        if (n > 0) {
            btnSheetRun.Text := "▶  Run from my sheet  (" n " row" (n = 1 ? "" : "s") " ready)"
            btnSheetEdit.Text := "✎  Edit my sheet"
            btnSheetEdit.Opt("-Default"), btnSheetRun.Opt("+Default")
        } else {
            btnSheetRun.Text := "▶  Run from my sheet"
            btnSheetEdit.Text := (n < 0) ? "✎  Create my sheet  (one row per run)" : "✎  Edit my sheet"
            btnSheetRun.Opt("-Default"), btnSheetEdit.Opt("+Default")
        }
    }
    ; The pause box, parsed to ms: -1 means junk (caller explains).
    Delay() {
        t := StrReplace(Trim(edDelay.Value), ",", ".")
        if (t = "")
            return 0
        if (!IsNumber(t) || t < 0)
            return -1
        return Min(Round(t * 1000), 3600000)
    }
    ; Every way of starting the loop funnels through here so the pause
    ; is validated and remembered no matter which button was clicked.
    ; fromSheet marks a batch read from the workflow's own sheet — only
    ; those rows may have collected values written back beside them.
    Start(mode, rowsArr, fromSheet := false) {
        ms := Delay()
        if (ms < 0) {
            hint.Text := "The pause needs to be a number of seconds — e.g. 1.5"
            return false
        }
        WfLoopDelaySave(base, ms)
        result := {mode: mode, delayMs: ms, fromSheet: fromSheet}
        if IsObject(rowsArr)
            result.rows := rowsArr
        d.Destroy()
        return true
    }
    SheetRun(*) {
        if !FileExist(sheetPath) {
            hint.Text := "No sheet yet — click '" btnSheetEdit.Text "' below, fill one row per run, and save it."
            return
        }
        rows := "", err := ""
        try rows := WfLoopCsvRows(labels, FileRead(sheetPath, "UTF-8"), &err)
        catch
            err := "Couldn't read the sheet. If it's open in another program, save and close it there first."
        if !IsObject(rows) {
            MsgBox("The sheet isn't ready to run yet.`n`n" err, "VoiceKit loop", "Icon! Owner" dh)
            return
        }
        Start("rows", rows, true)
    }
    SheetEdit(*) {
        if !FileExist(sheetPath) {
            ; header row only: one column per input — none for a secret one
            ; (a password is asked when the loop starts, never kept in a file)
            try WfSheetWrite(sheetPath, [WfLabelsWithoutSecrets(labels)])
            catch as e {
                MsgBox("Couldn't create the sheet:`n" e.Message, "VoiceKit loop", "Iconx Owner" dh)
                return
            }
        }
        WfLoopOpenFile(sheetPath)
        hint.Text := "The top row is the column names — fill one row per run underneath, save, then come back and click 'Run from my sheet'."
        Refresh()
    }
    Csv(*) {
        rows := WfLoopImportCsv(labels, d)
        if IsObject(rows)
            Start("rows", rows)
    }
    TypeIn(*) {
        d.Hide()
        rows := WfLoopTypeRows(labels)
        if (IsObject(rows) && Start("rows", rows))
            return
        d.Show()
    }
    btnSheetRun.OnEvent("Click", SheetRun)
    btnSheetEdit.OnEvent("Click", SheetEdit)
    btnCsv.OnEvent("Click", Csv)
    btnType.OnEvent("Click", TypeIn)
    btnEach.OnEvent("Click", (*) => Start("each", ""))
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    Refresh()
    hint.Text := SheetRows() > 0
        ? "Each sheet row is one run — the loop stops by itself after the last row."
        : "Easiest: keep the answers in a sheet. Create it once, fill one row per run (Excel or Notepad), and run the whole list."
    ; Watch the sheet while the dialog is up, so saving it in Excel
    ; updates the row count without reopening the dialog. Everything is
    ; try-guarded: the timer can fire between Destroy and the wait below.
    lastStamp := "?"
    Watch() {
        stamp := ""
        try stamp := FileExist(sheetPath) ? FileGetTime(sheetPath, "M") . FileGetSize(sheetPath) : ""
        if (stamp = lastStamp)
            return
        lastStamp := stamp
        try Refresh()
    }
    SetTimer(Watch, 800)
    ThemeApply(d)
    dh := hwnd := d.Hwnd                ; pre-Show: reads on a destroyed Gui throw
    d.Show()
    try WinActivate("ahk_id " hwnd)     ; dialog may be dismissed before this runs
    WinWaitClose("ahk_id " hwnd)
    SetTimer(Watch, 0)
    return result
}

; Pick and read any CSV whose header row names every ask label. Returns
; [Map(label->answer),...] or "" if cancelled / invalid (the problem is
; explained, chooser stays up).
WfLoopImportCsv(labels, owner) {
    ; Owned by the chooser: it is AlwaysOnTop, and an unowned file dialog
    ; opens UNDER it, partly covered (the Studio's dialog-ownership trap).
    ; +OwnDialogs is per-thread, so it affects only this handler's dialogs.
    owner.Opt("+OwnDialogs")
    f := FileSelect(1, , "Pick the CSV file", "CSV / text (*.csv; *.txt)")
    if (f = "")
        return ""
    text := ""
    try text := FileRead(f, "UTF-8")
    catch {
        MsgBox("Couldn't read that file.", "VoiceKit loop", "Iconx Owner" owner.Hwnd)
        return ""
    }
    err := ""
    rows := WfLoopCsvRows(labels, text, &err)
    if !IsObject(rows)
        MsgBox(err, "VoiceKit loop", "Icon! Owner" owner.Hwnd)
    return rows
}

; Is a headless batch file the workflow's own inputs sheet (so collected
; values go back beside each row instead of being appended)? Compared as
; FULL paths: LoopRunner spells the steps file "<root>\lib\..\workflows\...",
; so the plain string compare this replaced never matched the MCP's
; canonical path, and an own-sheet batch silently appended a copy of every
; row instead of filling them in (measured, 2026-09-30).
WfLoopIsOwnSheet(batchFile, sheetPath) {
    return StrLower(WfFullPath(batchFile)) = StrLower(WfFullPath(sheetPath))
}

; Turn CSV text into loop rows. The header row must name every ask label
; (case-insensitive; extra columns are ignored) except a secret one (a
; password: a missing column is asked for when the loop starts, see
; WfLoopFillSecrets); each later non-empty record becomes one
; Map(label->answer). Returns the rows array, or "" with &err set to a
; user-facing explanation. Shared by the inputs-sheet path and the
; import-a-CSV path so both validate identically.
WfLoopCsvRows(labels, text, &err) {
    err := ""
    recs := ""
    try recs := WfCsvParse(text)
    catch {
        err := "Couldn't read that file."
        return ""
    }
    if (!IsObject(recs) || recs.Length < 2) {
        err := "It needs a header row (the input names) plus at least one row of answers."
        return ""
    }
    ; header -> column index per label
    cols := Map()
    cols.CaseSense := false
    for j, h in recs[1]
        if (Trim(h) != "" && !cols.Has(Trim(h)))
            cols[Trim(h)] := j
    missing := ""
    for l in labels
        if (!cols.Has(l) && !WfIsSecretInput(l))
            missing .= (missing != "" ? ", " : "") l
    if (missing != "") {
        err := "It's missing a column for: " missing
             . "`n`nThe header row must name every input (extra columns are fine)."
        return ""
    }
    rows := []
    Loop recs.Length - 1 {
        rec := recs[A_Index + 1]
        blank := true                          ; skip fully-empty lines
        for v in rec
            if (Trim(v) != "") {
                blank := false
                break
            }
        if blank
            continue
        row := Map()
        row.CaseSense := false
        row.srcRec := A_Index + 1   ; a PROPERTY (not an item): which CSV record
                                    ; this row came from, so collected values can
                                    ; be written back beside it when the batch
                                    ; came from the workflow's own sheet
        for l in labels {
            j := cols.Get(l, 0)
            row[l] := (j && j <= rec.Length) ? rec[j] : ""
        }
        rows.Push(row)
    }
    if !rows.Length {
        err := "It has a header row but no rows of answers."
        return ""
    }
    return rows
}

; ---- the pause between runs, remembered per workflow ----
; Self-tests point wfLoopSettingsOverride at a file in %TEMP%, so the
; chooser never writes the install's own logs\settings.ini.
global wfLoopSettingsOverride := ""
WfLoopSettingsFile() {
    global wfLoopSettingsOverride
    if (wfLoopSettingsOverride != "")
        return wfLoopSettingsOverride
    return RegExReplace(A_LineFile, "\\lib\\[^\\]+$") "\logs\settings.ini"
}
; Stored ms -> the seconds string the dialog's box shows ("1.5", "2").
WfLoopDelayLoad(base) {
    ms := IniRead(WfLoopSettingsFile(), "Loop", base, 1500)
    if !IsNumber(ms)
        ms := 1500
    return RTrim(RTrim(Format("{:.1f}", ms / 1000.0), "0"), ".")
}
WfLoopDelaySave(base, ms) {
    ini := WfLoopSettingsFile()
    dir := RegExReplace(ini, "\\[^\\]+$")
    if !DirExist(dir)
        try DirCreate(dir)
    try IniWrite(ms, ini, "Loop", base)
}

; Type a batch of rows by hand: one edit per label, "Add Row" stores the
; set and clears the fields, "Start Loop" finishes (adding any half-typed
; row first). Returns [Map(label->answer),...] or "" if cancelled.
WfLoopTypeRows(labels) {
    rows := []
    result := ""
    d := Gui("+AlwaysOnTop", "Loop inputs — type the rows in")
    d.SetFont("s10", "Segoe UI")
    edits := Map()
    for l in labels {
        d.AddText(A_Index = 1 ? "xm w400" : "xm y+8 w400", l ":")
        edits[l] := d.AddEdit("xm y+2 w400" (WfIsSecretInput(l) ? " Password" : ""))   ; a password: masked
    }
    cnt := d.AddText("xm y+10 w400", "0 rows added")
    btnAdd := d.AddButton("xm y+8 w190 h32 Default", "＋  Add Row")
    btnGo  := d.AddButton("x+8 w202 h32", "▶  Start Loop")
    btnCancel := d.AddButton("xm y+8 w120", "Cancel")
    Grab() {                                  ; current fields -> a row, if anything is filled in
        any := false
        for l in labels
            if (Trim(edits[l].Value) != "")
                any := true
        if !any
            return false
        row := Map()
        row.CaseSense := false
        for l in labels {
            row[l] := edits[l].Value
            edits[l].Value := ""
        }
        rows.Push(row)
        return true
    }
    Add(*) {
        if !Grab() {
            cnt.Text := rows.Length " rows added — fill in the boxes first"
            return
        }
        cnt.Text := rows.Length " row" (rows.Length = 1 ? "" : "s") " added — keep going, or Start Loop"
        try ControlFocus(edits[labels[1]].Hwnd, "ahk_id " d.Hwnd)
    }
    Go(*) {
        Grab()                                ; a half-typed row counts as the last one
        if !rows.Length {
            cnt.Text := "Nothing yet — fill in the boxes, then Add Row"
            return
        }
        result := rows
        d.Destroy()
    }
    btnAdd.OnEvent("Click", Add)
    btnGo.OnEvent("Click", Go)
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeApply(d)
    hwnd := d.Hwnd, edHwnd := edits[labels[1]].Hwnd   ; pre-Show, see WfAskInputDialog
    d.Show()
    try {                               ; dialog may be dismissed before these run
        WinActivate("ahk_id " hwnd)
        ControlFocus(edHwnd, "ahk_id " hwnd)
    }
    WinWaitClose("ahk_id " hwnd)
    return result
}

; (WfCsvParse and the CSV field quoting now live in Workflow.ahk — the
; engine needs them too, for writing collected values to the sheet.)

; Ask the running loop to stop. Takes effect immediately: the engine's
; abort hook reads this flag between steps and inside its waits, so the
; current pass ends right where it is (quietly — no failure popup).
WfLoopRequestStop() {
    global wfLoopStop
    wfLoopStop := true
}

; Sleep in small slices so a Stop click/hotkey during the pause is honored promptly.
WfLoopSleep(ms) {
    global wfLoopStop
    left := ms
    while (left > 0 && !wfLoopStop) {
        Sleep(100)
        left -= 100
    }
}

; Backup stop hotkey — the voice-clickable "Stop Looping" button is primary.
^!+x:: WfLoopRequestStop()
