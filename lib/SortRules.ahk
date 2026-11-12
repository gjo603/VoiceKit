#Requires AutoHotkey v2.0
; ============================================================
;  SortRules.ahk — the rules half of Sort Files: read the rules
;  sheet, decide which rule (if any) a file matches, and build
;  the folder and the name a file is filed under.
;
;  #Included AFTER lib\Workflow.ahk by its host: it calls the
;  engine's own checks directly (WfFolderProblem, WfFileNameProblem,
;  WfFileExt, WfDateFormat, WfCsvParse, WfCleanPath, WfJoinPath,
;  WfPathRootLen, WfDecodeBytes) and runs the PDF helper through
;  WfCapture, so a value can never send a file somewhere the
;  engine itself would refuse.
;
;  Public functions (every name this file defines starts with
;  "SortRules" — keep that prefix out of the host):
;    SortRulesSeed(path)                 create the starter sheet
;    SortRulesLoad(path)                 -> {rules, problems}
;    SortRulesTextPhrases(rules)         the distinct "text inside" phrases
;    SortRulesMatch(rules, stem, hits, &how)  the first matching rule or ""
;    SortRulesDest(parent, cell, inside, today) -> {folder, problem}
;    SortRulesNewName(pattern, stem, today)     -> {name, problem}
;    SortRulesCaption(folderName, fixed) the button caption for a folder
;    SortRulesPdfHits(pdf, phrases, &status, secs) which phrases a PDF holds
;    SortRulesPdfCacheClear()            forget the PDF answers
;    SortRulesPypdfInstall(secs)         the one-time pypdf install
;
;  Nothing here asks the user anything, shows anything or writes
;  a log: the window decides what to say. No function throws.
;  The only disk writes: SortRulesSeed's sheet, and the short-lived
;  phrases file SortRulesPdfHits puts in %TEMP% (deleted before it
;  returns). File names, folder names, phrases and PDF text are
;  client data, so no sentence returned here ever contains one.
;
;  Test seams (globals the host or a test may set after #Include):
;    sortRulesPdfCmd  the command that runs the PDF matcher; the PDF
;                     path and the phrases file are appended, each in
;                     double quotes. "" = python "<lib>\pdf_match.py".
;                     (They reach the command line through the variables
;                     VK_SORT_PDF and VK_SORT_PHRASES, so a "%" in a file
;                     name is never expanded by cmd.)
;
;  Tokens: {{date}} and {{date:FORMAT}} are today's date; {{tax_year}} is
;  the year before today's (papers filed early in a year belong to last
;  year); {{file_name}} (names only) is the file's name without its type.
;    sortRulesPipCmd  the install command. "" = python -m pip install pypdf.
; ============================================================

global sortRulesPdfCmd := ""
global sortRulesPipCmd := ""
global sortRulesPdfCache := Map()

; The four column headers, as the starter sheet writes them. Columns are
; found by this text (trimmed, case and runs of spaces ignored), in any order.
SortRulesHdrName()   => "When the name contains"
SortRulesHdrText()   => "Or the text inside contains"
SortRulesHdrFolder() => "Move to folder"
SortRulesHdrRename() => "Rename to"

; The date-format letters WfDateFormat knows, for the problem sentences.
SortRulesDateHelp() => "use YYYY, YY, MMMM, MMM, MM, M, DD or D"

; ---- the sheet -----------------------------------------------------------

; Create the starter rules sheet at `path` when no file is there: the header
; row plus two example rows that can never match (their first cell starts
; with "#"). UTF-8 with a BOM and CRLF line ends, like the workflow sheets,
; so Excel opens it cleanly. The folder is created when missing. Written to a
; temp file and moved in WITHOUT replacing, so an existing sheet is never
; touched, even by a race. Returns true when it created the sheet, false when
; a file was already there or it couldn't be written.
SortRulesSeed(path) {
    tmp := ""
    try {
        if FileExist(path)
            return false
        SplitPath(path, , &dir)
        if (dir != "" && !DirExist(dir))
            DirCreate(dir)
        text := SortRulesHdrName() "," SortRulesHdrText() "," SortRulesHdrFolder() "," SortRulesHdrRename() "`r`n"
            . "# w2; w-2,Wage and Tax Statement,W-2,{{tax_year}} W-2 {{file_name}}`r`n"
            . "# 1099-INT; 1099 INT,Interest Income,1099,`r`n"
        tmp := path ".tmp-" DllCall("GetCurrentProcessId", "uint") "-" A_TickCount
        f := FileOpen(tmp, "w", "UTF-8")          ; "UTF-8" writes the BOM
        f.Write(text)
        f.Close()
        FileMove(tmp, path, 0)                    ; 0 = never replace
        tmp := ""
        return true
    } catch {
        return false
    } finally {
        if (tmp != "")
            try FileDelete(tmp)
    }
}

; Read the rules sheet. Returns {rules, problems}:
;   rules     an Array of {row, names, texts, folder, rename}, in sheet order:
;             row = the sheet's row number (as Excel shows it), names / texts
;             = Arrays of phrases (each trimmed, every run of white space made
;             one space), folder / rename = the cells as written, trimmed
;             (rename "" = keep the name).
;   problems  an Array of sentences, one per thing wrong, by row number. A row
;             with a problem is left out; every good row still works.
; A missing sheet, or an empty one, gives no rules and no problems.
; The file is read as UTF-8 when it is valid UTF-8 (BOM or not), else in
; the Windows code page — what Excel's plain "CSV" format saves.
; A cell's phrases are separated by ";" or by a line break inside the cell
; (Alt+Enter in Excel).
; Fixed sentences (N = the row number, <tail> = the engine's reason):
;   The rules sheet couldn't be read — if it is open in Excel, close it there and click Reload Rules.
;   The rules sheet has a quote mark (") that is never closed, so no rules were used — fix it in Excel and save it again.
;   The rules sheet looks like it was saved with semicolons between the columns — in Excel, save it as "CSV (Comma delimited)".
;   The rules sheet has no "Move to folder" column.
;   The rules sheet has no "When the name contains" or "Or the text inside contains" column.
;   The rules sheet has two "<header>" columns — only the first one is used.   (the good rows still work)
;   Row N: "When the name contains" and "Or the text inside contains" are both empty.
;   Row N: "Move to folder" is empty.
;   Row N: "Move to folder" has a {{...}} that can't be filled in — only {{date}}, {{date:FORMAT}} and {{tax_year}} work there.
;   Row N: "Move to folder" has a date format that isn't known — use YYYY, YY, MMMM, MMM, MM, M, DD or D.
;   Row N: "Move to folder" isn't a valid folder — <tail>.
;   Row N: "Rename to" has a {{...}} that can't be filled in — only {{file_name}}, {{date}}, {{date:FORMAT}} and {{tax_year}} work there.
;   Row N: "Rename to" has a date format that isn't known — use YYYY, YY, MMMM, MMM, MM, M, DD or D.
;   Row N: "Rename to" doesn't make a valid file name — <tail>.
; Ignored without a word: a blank row, and a row whose first non-empty cell
; starts with "#" (a note, or an example).
SortRulesLoad(path) {
    out := {rules: [], problems: []}
    try {
        if !FileExist(path) || InStr(FileExist(path), "D")
            return out
        try {
            buf := FileRead(path, "RAW")
            text := buf.Size ? WfDecodeBytes(buf.Ptr, buf.Size) : ""
        } catch {
            out.problems.Push("The rules sheet couldn't be read — if it is open in Excel, close it there and click Reload Rules.")
            return out
        }
        ; A quoted cell that never closes swallows every row after it into
        ; one cell, so nothing read from such a sheet can be trusted.
        if SortRulesCsvUnclosed(text) {
            out.problems.Push('The rules sheet has a quote mark (") that is never closed, so no rules were used '
                . Chr(0x2014) ' fix it in Excel and save it again.')
            return out
        }
        recs := WfCsvParse(text)
        ; The header is the first row with anything in it.
        hdrAt := 0
        for i, rec in recs
            if SortRulesRowHasText(rec) {
                hdrAt := i
                break
            }
        if !hdrAt
            return out
        known := [SortRulesHdrName(), SortRulesHdrText(), SortRulesHdrFolder(), SortRulesHdrRename()]
        cols := Map(), twice := Map()
        for j, h in recs[hdrAt] {
            k := SortRulesKey(h)
            if (k = "")
                continue
            if !cols.Has(k)
                cols[k] := j
            else
                twice[k] := true
        }
        cName := cols.Get(SortRulesKey(SortRulesHdrName()), 0)
        cText := cols.Get(SortRulesKey(SortRulesHdrText()), 0)
        cFolder := cols.Get(SortRulesKey(SortRulesHdrFolder()), 0)
        cRename := cols.Get(SortRulesKey(SortRulesHdrRename()), 0)
        ; Excel set to a European list separator saves "a;b;c": one column
        ; holding every header. Say that, not "no such column".
        if (!cName && !cText && !cFolder) {
            for h in recs[hdrAt]
                for piece in StrSplit(h, ";")
                    for kh in known
                        if (SortRulesKey(piece) = SortRulesKey(kh)) {
                            out.problems.Push("The rules sheet looks like it was saved with semicolons between the columns "
                                . Chr(0x2014) ' in Excel, save it as "CSV (Comma delimited)".')
                            return out
                        }
        }
        if !cFolder
            out.problems.Push('The rules sheet has no "' SortRulesHdrFolder() '" column.')
        if (!cName && !cText)
            out.problems.Push('The rules sheet has no "' SortRulesHdrName() '" or "' SortRulesHdrText() '" column.')
        if out.problems.Length
            return out
        for kh in known
            if twice.Has(SortRulesKey(kh))
                out.problems.Push('The rules sheet has two "' kh '" columns ' Chr(0x2014) ' only the first one is used.')
        i := hdrAt
        while (++i <= recs.Length) {
            rec := recs[i]
            if !SortRulesRowHasText(rec)
                continue
            for cell in rec                     ; the first non-empty cell
                if (Trim(cell, " `t`r`n") != "") {
                    if (SubStr(Trim(cell, " `t`r`n"), 1, 1) = "#")
                        continue 2
                    break
                }
            names := SortRulesPhrases(SortRulesCell(rec, cName))
            texts := SortRulesPhrases(SortRulesCell(rec, cText))
            folder := Trim(SortRulesCell(rec, cFolder), " `t`r`n")
            rename := Trim(SortRulesCell(rec, cRename), " `t`r`n")
            bad := false
            if (!names.Length && !texts.Length) {
                out.problems.Push("Row " i ': "' SortRulesHdrName() '" and "' SortRulesHdrText() '" are both empty.')
                bad := true
            }
            if (folder = "") {
                out.problems.Push("Row " i ': "' SortRulesHdrFolder() '" is empty.')
                bad := true
            } else if ((p := SortRulesFolderCellProblem(folder)) != "") {
                out.problems.Push("Row " i ': "' SortRulesHdrFolder() '" ' p)
                bad := true
            }
            if (rename != "" && (p := SortRulesRenameCellProblem(rename)) != "") {
                out.problems.Push("Row " i ': "' SortRulesHdrRename() '" ' p)
                bad := true
            }
            if !bad
                out.rules.Push({row: i, names: names, texts: texts, folder: folder, rename: rename})
        }
    } catch {
        out := {rules: [], problems: ["The rules sheet couldn't be read — if it is open in Excel, close it there and click Reload Rules."]}
    }
    return out
}

; Every "text inside" phrase of `rules`, each once (case ignored), in the
; order they first appear. Their positions (1, 2, ...) are what the PDF helper
; reports, so the host passes exactly this Array to SortRulesPdfHits.
; Returns an Array (empty when no rule has a text phrase).
SortRulesTextPhrases(rules) {
    out := []
    try {
        seen := Map()
        for r in rules
            for p in r.texts
                if !seen.Has(StrLower(p)) {
                    seen[StrLower(p)] := true
                    out.Push(p)
                }
    }
    return out
}

; The first rule (in sheet order) that matches a file: one of its name
; phrases is in `fileStem` (the file's name WITHOUT its type), or one of its
; text phrases is a key of `textHits` (a Map of phrase -> true for this file,
; as SortRulesPdfHits returns it; "" = no text answer). "Contains", case
; ignored, every run of white space treated as one space. Returns the rule
; object, or "" when none matches; `how` says why it matched: "name" (one of
; its name phrases is in the name), "text" (only words inside the PDF), or "".
SortRulesMatch(rules, fileStem, textHits := "", &how := "") {
    how := ""
    try {
        ; StrLower is the Windows lower-casing, so "É" and "é" are one letter
        ; (InStr's own case-insensitivity covers A-Z only).
        stem := StrLower(SortRulesNorm(fileStem))
        hitKeys := Map()
        if IsObject(textHits)
            for k in textHits
                hitKeys[StrLower(SortRulesNorm(k))] := true
        for r in rules {
            for p in r.names
                if (p != "" && InStr(stem, StrLower(p), true)) {
                    how := "name"
                    return r
                }
            for p in r.texts
                if hitKeys.Has(StrLower(p)) {
                    how := "text"
                    return r
                }
        }
    }
    return ""
}

; ---- destinations and names ----------------------------------------------

; The folder a file goes to: `folderCell` (a folder under `parent` — "W-2",
; "Smith\2025", "{{date:YYYY}}\W-2" — or a full path), then `inside` (the
; "Inside that folder" box, "" = nothing) under it. {{date}} and
; {{date:FORMAT}} are filled in from `today` (a YYYYMMDD... timestamp; "" =
; now). The result goes through WfFolderProblem, so a cell like "..", "N/A"
; or " Smith" can never send the file anywhere else: "Smith." and " Smith"
; become the folder "Smith". Never touches the disk.
; Returns {folder, problem}: folder = the normalised full path ("" on a
; problem); problem = "" or one of these fixed sentences (<tail> is
; WfFolderProblem's):
;   There is no folder to move it to.
;   The folder for sorted files isn't a full path — pick it again with Change Folder.
;   The folder name has a {{...}} that can't be filled in — only {{date}}, {{date:FORMAT}} and {{tax_year}} work there.
;   The folder name has a date format that isn't known — use YYYY, YY, MMMM, MMM, MM, M, DD or D.
;   The "Inside that folder" box has a {{...}} that can't be filled in — only {{date}}, {{date:FORMAT}} and {{tax_year}} work there.
;   The "Inside that folder" box has a date format that isn't known — use YYYY, YY, MMMM, MMM, MM, M, DD or D.
;   The "Inside that folder" box must name a folder inside it, not a full path.
;   The folder to move it to isn't a valid folder — <tail>.
;   The folder to move it to couldn't be worked out.
SortRulesDest(parent, folderCell, inside, today := "") {
    r := {folder: "", problem: ""}
    try {
        cell := WfCleanPath(folderCell)
        if (cell = "") {
            r.problem := "There is no folder to move it to."
            return r
        }
        f := SortRulesRender(cell, "", false, today, &err)
        if (err != "") {
            r.problem := "The folder name " SortRulesRenderSentence(err, false)
            return r
        }
        if WfPathRootLen(f)
            base := f
        else {
            p := WfCleanPath(parent)
            if !WfPathRootLen(p) {
                r.problem := "The folder for sorted files isn't a full path — pick it again with Change Folder."
                return r
            }
            base := WfJoinPath(p, f)
        }
        ins := WfCleanPath(inside)
        if (ins != "") {
            ri := SortRulesRender(ins, "", false, today, &err)
            if (err != "") {
                r.problem := 'The "Inside that folder" box ' SortRulesRenderSentence(err, false)
                return r
            }
            if WfPathRootLen(ri) {
                r.problem := 'The "Inside that folder" box must name a folder inside it, not a full path.'
                return r
            }
            base := WfJoinPath(base, ri)
        }
        if ((prob := WfFolderProblem(base, &norm)) != "") {
            r.problem := "The folder to move it to isn't a valid folder — " prob "."
            return r
        }
        r.folder := norm
    } catch {
        r.folder := ""
        r.problem := "The folder to move it to couldn't be worked out."
    }
    return r
}

; The name a file is filed under, WITHOUT its type (the host adds the file's
; own type back — WfFileExt's rule). `pattern` is a rule's "Rename to" or
; whatever is in the Name box: {{file_name}} becomes `fileStem` (the current
; name without its type), {{date}} / {{date:FORMAT}} the date of `today`
; ("" = now). The result is trimmed of spaces at both ends and checked with
; WfFileNameProblem. An empty pattern is refused ("it is empty") — the host
; calls this for a rule only when its rename is not "".
; Returns {name, problem}: name = the new name ("" on a problem); problem =
; "" or one of these fixed sentences (<tail> is WfFileNameProblem's):
;   The new name has a {{...}} that can't be filled in — only {{file_name}}, {{date}}, {{date:FORMAT}} and {{tax_year}} work there.
;   The new name has a date format that isn't known — use YYYY, YY, MMMM, MMM, MM, M, DD or D.
;   The new name isn't a valid file name — <tail>.
;   The new name is too long — keep it under 200 characters.
;   The new name couldn't be worked out.
SortRulesNewName(pattern, fileStem, today := "") {
    r := {name: "", problem: ""}
    try {
        n := SortRulesRender(pattern, fileStem, true, today, &err)
        if (err != "") {
            r.problem := "The new name " SortRulesRenderSentence(err, true)
            return r
        }
        n := Trim(n, " ")
        if ((prob := WfFileNameProblem(n)) != "") {
            r.problem := "The new name isn't a valid file name — " prob "."
            return r
        }
        if (StrLen(n) > 200) {
            r.problem := "The new name is too long — keep it under 200 characters."
            return r
        }
        r.name := n
    } catch {
        r.name := ""
        r.problem := "The new name couldn't be worked out."
    }
    return r
}

; The caption of the button (or list row) for a folder. Voice Access clicks
; a button by its caption, so a folder must never share one with a fixed
; control: when `folderName` equals one of `fixedCaptions` (an Array, or a
; Map's keys) — case ignored, "&" accelerator marks ignored, and trailing
; dots ignored so "New Folder" clashes with "New Folder..." — " (folder)" is
; added, as often as needed ("Skip" -> "Skip (folder)"). The host may add the
; captions it has already handed out to `fixedCaptions` to keep folder
; captions apart too. Returns the caption READY FOR A Button: every "&" is
; doubled ("Smith & James" -> "Smith && James"), so it shows and is read out
; as written instead of underlining the next letter; a ListBox row wants the
; plain name instead.
SortRulesCaption(folderName, fixedCaptions) {
    cap := folderName
    try {
        loop 20 {
            k := SortRulesCapKey(cap), clash := false
            if IsObject(fixedCaptions)
                for c in fixedCaptions
                    if (SortRulesCapKey(c) = k) {
                        clash := true
                        break
                    }
            if !clash
                break
            cap .= " (folder)"
        }
    }
    return StrReplace(cap, "&", "&&")
}

; ---- words inside a PDF --------------------------------------------------

; Which of `phrases` (an Array — SortRulesTextPhrases' answer) occur in the
; text of the first 5 pages of `pdfPath`, asked of lib\pdf_match.py. The
; phrases go to the helper in a file under %TEMP% (UTF-8, one per line),
; deleted before this returns; the helper prints only the NUMBERS of the
; phrases it found. Run hidden with a time limit of `secs`; the whole process
; tree is ended at the limit (WfCapture).
; Returns a Map of phrase -> true (case ignored), empty for anything but a
; match, and sets `status` to one of:
;   "ok"           the helper read the PDF; the Map holds its matches (may be none)
;   "skipped"      not a .pdf, or no phrases — nothing was run
;   "no python"    Python isn't installed (the command wasn't found)
;   "needs pypdf"  Python ran but has no pypdf
;   "timed out"    the helper was still running after `secs` and was stopped
;   "failed"       anything else: the file is missing, unreadable, encrypted,
;                  not really a PDF, or the helper answered nonsense
; "ok", "timed out" and "failed" are remembered for the session per file
; (path, size and time last changed) and phrase list, so a file is read once;
; SortRulesPdfCacheClear() forgets them. "no python" and "needs pypdf" are
; never remembered (they change once Python or pypdf is installed).
SortRulesPdfHits(pdfPath, phrases, &status := "", secs := 10) {
    global sortRulesPdfCmd, sortRulesPdfCache
    static seq := 0
    hits := Map()
    hits.CaseSense := false
    status := "skipped"
    tmp := ""
    try {
        SplitPath(pdfPath, &fname)
        if (!IsObject(phrases) || !phrases.Length || WfFileExt(fname) != "pdf")
            return hits
        attr := FileExist(pdfPath)
        if (attr = "" || InStr(attr, "D")) {
            status := "failed"
            return hits
        }
        list := ""
        for p in phrases
            list .= (A_Index > 1 ? "`n" : "") SortRulesNorm(p)
        key := ""
        try key := StrLower(pdfPath) "|" FileGetSize(pdfPath) "|" FileGetTime(pdfPath, "M") "|" list
        if (key != "" && IsObject(sortRulesPdfCache) && sortRulesPdfCache.Has(key)) {
            c := sortRulesPdfCache[key]
            status := c.status
            for p in c.found
                hits[p] := true
            return hits
        }
        seq += 1
        tmp := A_Temp "\vk-sortrules-" DllCall("GetCurrentProcessId", "uint") "-" A_TickCount "-" seq ".txt"
        f := FileOpen(tmp, "w", "UTF-8-RAW")
        f.Write(list "`n")
        f.Close()
        cmd := (IsSet(sortRulesPdfCmd) && sortRulesPdfCmd != "") ? sortRulesPdfCmd
            : 'python "' SortRulesLibDir() '\pdf_match.py"'
        ; The two paths go in as variables that cmd expands once: written into
        ; the command line itself, a name like "a %OS% b.pdf" would be expanded.
        savedPdf := EnvGet("VK_SORT_PDF"), savedPhr := EnvGet("VK_SORT_PHRASES")
        EnvSet("VK_SORT_PDF", pdfPath)
        EnvSet("VK_SORT_PHRASES", tmp)
        try
            r := WfCapture(cmd ' "%VK_SORT_PDF%" "%VK_SORT_PHRASES%"', secs)
        finally {
            (savedPdf = "") ? EnvSet("VK_SORT_PDF") : EnvSet("VK_SORT_PDF", savedPdf)
            (savedPhr = "") ? EnvSet("VK_SORT_PHRASES") : EnvSet("VK_SORT_PHRASES", savedPhr)
        }
        status := SortRulesPdfStatus(r, phrases, hits)
        if (key != "" && (status = "ok" || status = "timed out" || status = "failed")) {
            found := []
            for p in hits
                found.Push(p)
            if !IsObject(sortRulesPdfCache)
                sortRulesPdfCache := Map()
            sortRulesPdfCache[key] := {status: status, found: found}
        }
    } catch {
        status := "failed"
        hits := Map()
        hits.CaseSense := false
    } finally {
        if (tmp != "")
            WfDeleteSoon(tmp)
    }
    return hits
}

; Forget every remembered PDF answer (after pypdf is installed, say).
; Returns nothing.
SortRulesPdfCacheClear() {
    global sortRulesPdfCache
    sortRulesPdfCache := Map()
}

; Run the one-time pypdf install hidden (`python -m pip install pypdf`, or
; the sortRulesPipCmd seam), with a time limit of `secs`. Only call it after
; the user said yes. Returns true when the command finished with exit code 0
; (pypdf is then installed), false otherwise. Clears the PDF answers either way.
SortRulesPypdfInstall(secs := 180) {
    global sortRulesPipCmd
    ok := false
    try {
        cmd := (IsSet(sortRulesPipCmd) && sortRulesPipCmd != "") ? sortRulesPipCmd : "python -m pip install pypdf"
        r := WfCapture(cmd, secs)
        ok := (r.code != "" && r.code = 0)
    }
    SortRulesPdfCacheClear()
    return ok
}

; ---- internals (not for the host) ----------------------------------------

; The folder this file is in (lib\).
SortRulesLibDir() {
    SplitPath(A_LineFile, , &dir)
    return dir
}

; The helper's answer -> status, filling `hits`. cmd ends with 9009 when the
; command isn't found (and the Microsoft Store "python" stand-in does too).
SortRulesPdfStatus(r, phrases, hits) {
    if (r.code != "" && r.code = 9009)
        return "no python"
    if (r.code = "" && InStr(r.reason, "still running"))
        return "timed out"
    if !r.ok {
        if InStr(r.errTail, "is not recognized as an internal or external command")
            return "no python"
        return "failed"
    }
    st := "failed"
    loop parse r.value, "`n", "`r" {
        ln := Trim(A_LoopField)
        if (ln = "NEEDS_PYPDF")
            return "needs pypdf"
        if RegExMatch(ln, "^PDF_MATCH_OK:([\d ]*)$", &m) {
            st := "ok"
            for n in StrSplit(Trim(m[1]), " ")
                if (n != "" && IsInteger(n) && n >= 1 && n <= phrases.Length)
                    hits[phrases[Integer(n)]] := true
        }
    }
    return st
}

; Text for matching: every run of white space made one space, ends trimmed.
; "White space" is what Python's str.split() splits on (the PDF helper's
; side): Unicode spaces such as the non-breaking space, the line and
; paragraph separators U+2028 / U+2029, U+0085 and the controls 1C-1F. The
; two sides must agree, or the phrases file would hold a different number of
; lines than this side wrote and phrase N would be credited to another rule.
SortRulesNorm(s) => Trim(RegExReplace(s, "(*UCP)[\s\x{85}\x{A0}\x{1C}-\x{1F}\x{2028}\x{2029}]+", " "), " ")

; A header cell as a lookup key: normalised, lower case.
SortRulesKey(s) => StrLower(SortRulesNorm(s))

; A cell's phrases: split at ";" and at line breaks inside the cell (Alt+Enter
; in Excel puts one phrase per line), each normalised, empty ones dropped.
SortRulesPhrases(cell) {
    out := []
    for p in StrSplit(StrReplace(StrReplace(cell, "`r", ";"), "`n", ";"), ";") {
        p := SortRulesNorm(p)
        if (p != "")
            out.Push(p)
    }
    return out
}

; Cell `col` of a record ("" when the column is missing or the row short).
SortRulesCell(rec, col) => (col && col <= rec.Length) ? rec[col] : ""

; True when any cell of the record holds more than white space.
SortRulesRowHasText(rec) {
    for c in rec
        if (Trim(c, " `t`r`n") != "")
            return true
    return false
}

; A caption as a comparison key: "&&" kept as "&", lone "&" marks dropped,
; normalised, trailing dots and spaces dropped, lower case.
SortRulesCapKey(c) {
    c := StrReplace(StrReplace(StrReplace(c, "&&", Chr(1)), "&"), Chr(1), "&")
    return StrLower(RTrim(SortRulesNorm(c), ". "))
}

; Fill in {{file_name}} (only when allowFileName), {{date}},
; {{date:FORMAT}} and {{tax_year}} (the year before today's) — names case
; ignored, spaces inside the braces allowed, as in the engine. err = "" when
; every {{...}} was filled in, "token" for any other name ({{time}},
; {{datetime}}, {{Client}}, ...), "date" for a date format WfDateFormat
; doesn't know. Text outside {{...}} is kept as written.
SortRulesRender(text, stem, allowFileName, today, &err) {
    err := ""
    if !InStr(text, "{{")
        return text
    out := "", pos := 1
    while (at := RegExMatch(text, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
        name := m[1]
        if (name = "date")
            val := WfDateFormat("", &ok, today)
        else if (name = "tax_year") {
            y := WfDateFormat("YYYY", &ok, today)
            val := IsInteger(y) ? Integer(y) - 1 : ""
            if (val = "") {
                err := "date"
                return ""
            }
        } else if RegExMatch(name, "i)^date\s*:(.*)$", &d) {
            val := WfDateFormat(d[1], &ok, today)
            if !ok {
                err := "date"
                return ""
            }
        } else if (allowFileName && name = "file_name")
            val := stem
        else {
            err := "token"
            return ""
        }
        out .= SubStr(text, pos, at - pos) val
        pos := at + StrLen(m[0])
    }
    return out SubStr(text, pos)
}

; The end of a sentence for a SortRulesRender error.
SortRulesRenderSentence(err, allowFileName) {
    if (err = "date")
        return "has a date format that isn't known — " SortRulesDateHelp() "."
    return "has a {{...}} that can't be filled in — only "
        . (allowFileName ? "{{file_name}}, {{date}}, {{date:FORMAT}} and {{tax_year}}" : "{{date}}, {{date:FORMAT}} and {{tax_year}}")
        . " work there."
}

; True when a quoted cell of the CSV text never closes — read with the same
; rules as WfCsvParse (a quote opens a cell only at its start; "" inside a
; quoted cell is a literal quote; a stray quote mid-cell is just a character).
SortRulesCsvUnclosed(text) {
    text := StrReplace(text, "`r", "`n")
    inQ := false, atStart := true
    n := StrLen(text), i := 1
    while (i <= n) {
        ch := SubStr(text, i, 1)
        if inQ {
            if (ch = '"') {
                if (SubStr(text, i + 1, 1) = '"') {
                    i += 2
                    continue
                }
                inQ := false
            }
        } else if (ch = '"' && atStart)
            inQ := true
        else
            atStart := (ch = "," || ch = "`n")
        if (!inQ && ch = '"')
            atStart := false
        i += 1
    }
    return inQ
}

; What is wrong with a rule's "Move to folder" cell (the end of the row's
; sentence), or "". Checked with today's date, under a stand-in parent when
; it is not a full path, so only the cell's own text can be at fault.
SortRulesFolderCellProblem(cell) {
    f := SortRulesRender(WfCleanPath(cell), "", false, "", &err)
    if (err != "")
        return SortRulesRenderSentence(err, false)
    if ((prob := WfFolderProblem(WfPathRootLen(f) ? f : "C:\Sorted\" f)) != "")
        return "isn't a valid folder — " prob "."
    return ""
}

; What is wrong with a rule's "Rename to" cell (the end of the row's
; sentence), or "". Checked with a stand-in file name and today's date.
SortRulesRenameCellProblem(cell) {
    n := SortRulesRender(cell, "Sample", true, "", &err)
    if (err != "")
        return SortRulesRenderSentence(err, true)
    if ((prob := WfFileNameProblem(Trim(n, " "))) != "")
        return "doesn't make a valid file name — " prob "."
    return ""
}
