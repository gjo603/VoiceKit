#Requires AutoHotkey v2.0
; ============================================================
;  lib\RecFiles.ahk -- a download seen while recording becomes file steps.
;
;  While a take is recorded the Downloads folder is watched. At Stop, every
;  file that arrived becomes a "Wait for a new file" step at the point in the
;  take where it was ready, and what the user then did with it in File
;  Explorer (renamed it, moved it to a client folder) becomes Rename / Move
;  steps on {{Download}} -- instead of a replay of their mouse and keyboard in
;  File Explorer, which never replays reliably. Deterministic; no AI.
;
;  When it can't be sure which recorded steps were the user's handling of
;  the file, it changes none of them: the take keeps their File Explorer steps
;  exactly as recorded and a note says so. A wrong guess would replay as
;  something they never did.
;
;  The time the user sat watching a download is in the take as a pause (the
;  recorder keeps pauses as Wait steps); after the new wait for the file it
;  is counted from the moment the file was ready, so a replay doesn't wait
;  for the file and then that long again.
;
;  Two halves:
;    RecFilesApply   pure: rewrites one take, given the downloads seen.
;    RecFilesBegin / RecFilesPoll / RecFilesFinish, with RecFilesSnapshot,
;    RecFilesIsPartial and RecFilesPathById: watch a folder while recording
;    and say which files arrived and where each one is at Stop. These read
;    the disk and never write it; every handle they open is closed again,
;    and they open files for attributes only, sharing everything, so they
;    can never lock a download a browser is still writing.
;
;  Includes nothing, needs nothing, never throws. No top-level variables;
;  every name starts RecFiles (functions and variables share one
;  case-insensitive namespace in AutoHotkey v2).
;
;  Privacy: file and folder names seen while recording are client data. They
;  only live in the returned values (the steps, the downloads array); no
;  note sentence here ever contains one, and nothing is logged.
;
;  A step is [type, a, b, c]; a missing field reads as "". meta is "" or an
;  array parallel to the steps whose items are "" or {tick, hwnd} (when that
;  step's input happened, on the A_TickCount clock; the window it was aimed
;  at).
; ============================================================

; ---- the rewrite (pure) ----------------------------------------------------

; Rewrite ONE take for the downloads seen while it was recorded.
; downloads = array of {name, arrivedTick, readyAfterTick, finalPath,
; origDir, doubt} (what RecFilesFinish returns; readyAfterTick may be
; missing); ctx = "" or {sawSaveAs, taken}: taken = an array
; of value names the steps BEFORE this take already use (a take appended to
; a workflow), which a new wait's name must not take over either.
; Returns {steps, meta, notes, counts, changed}: new arrays (the inputs are
; never changed); meta is parallel to steps when a parallel meta came in,
; else ""; notes = plain sentences for the review dialog; counts = Map of
; downloads / renamed / moved / notFollowed / unusable / notSure /
; keptAsRecorded / explorerSteps / pauses; changed = false (and the take as
; it came) when no wait was added or anything went wrong.
RecFilesApply(steps, meta, downloads, ctx := "") {
    try {
        if !(steps is Array)
            return RecFilesUntouched(steps, meta)
        for s in steps
            if !(s is Array)
                return RecFilesUntouched(steps, meta)
        hasMeta := (meta is Array) && meta.Length = steps.Length
        ents := []
        for i, s in steps
            ents.Push({s: RecFilesStepCopy(s), m: hasMeta ? RecFilesMetaCopy(meta[i]) : "", kind: "", dl: ""})
        counts := RecFilesNewCounts()
        dls := []
        for d in RecFilesValidDownloads(downloads) {
            if d.doubt
                counts["notSure"] += 1          ; older than the recording: maybe not a download
            else
                dls.Push(d)
        }
        counts["downloads"] := dls.Length
        notes := []
        if !dls.Length {
            if counts["notSure"]
                notes.Push(RecFilesNoteNotSure())
            if RecFilesSawSaveAs(ctx)
                notes.Push(RecFilesNoteSaveAs())
            return RecFilesResult(ents, hasMeta, notes, counts, false)
        }
        taken := RecFilesTakenNames(steps)
        RecFilesCtxTaken(taken, ctx)
        wanted := 0                     ; downloads the user renamed or moved
        for d in dls {
            d.vname := RecFilesFreeName(taken)
            taken[d.vname] := true
            d.ch := RecFilesChange(d)
            pos := RecFilesWaitPos(ents, d.arrivedTick)
            ents.InsertAt(pos, {s: ["waitfile", d.vname, "", ""], m: {tick: d.arrivedTick, hwnd: 0}, kind: "wait", dl: d})
            if d.ch.lost
                counts["notFollowed"] += 1
            else if d.ch.braces
                counts["unusable"] += 1
            if (d.ch.rename != "" || d.ch.move != "")
                wanted += 1
        }
        files := 0, didRename := false, didMove := false
        if wanted {
            plan := RecFilesPlan(ents, dls, hasMeta)
            if plan.ok {
                ents := RecFilesReplace(ents, dls, plan, counts)
                for d in dls
                    if (d.ch.rename != "" || d.ch.move != "")
                        files += 1
                didRename := counts["renamed"] > 0, didMove := counts["moved"] > 0
            } else
                counts["keptAsRecorded"] := wanted
        }
        ents := RecFilesTrimPauses(ents, counts)
        notes.Push(RecFilesNoteWaits(dls.Length))
        if counts["pauses"]
            notes.Push(RecFilesNotePauses(dls.Length))
        if files {
            notes.Push(RecFilesNoteFileSteps(didRename, didMove, files, counts["explorerSteps"]))
            if counts["explorerSteps"]
                notes.Push(RecFilesNoteElse())
        }
        if counts["keptAsRecorded"]
            notes.Push(RecFilesNoteKept())
        if counts["notFollowed"]
            notes.Push(RecFilesNoteLost())
        if counts["unusable"]
            notes.Push(RecFilesNoteBraces())
        if counts["notSure"]
            notes.Push(RecFilesNoteNotSure())
        return RecFilesResult(ents, hasMeta, notes, counts, true)
    } catch {
        return RecFilesUntouched(steps, meta)
    }
}

; The take handed back as it came (copies), nothing changed.
RecFilesUntouched(steps, meta) {
    out := []
    try {
        if (steps is Array)
            for s in steps
                out.Push((s is Array) ? RecFilesStepCopy(s) : s)
    }
    m := ""
    try {
        if ((meta is Array) && (steps is Array) && meta.Length = steps.Length) {
            m := []
            for x in meta
                m.Push(RecFilesMetaCopy(x))
        }
    }
    return {steps: out, meta: m, notes: [], counts: RecFilesNewCounts(), changed: false}
}

RecFilesNewCounts() {
    c := Map()
    for k in ["downloads", "renamed", "moved", "notFollowed", "unusable", "notSure", "keptAsRecorded", "explorerSteps"
            , "pauses"]
        c[k] := 0
    return c
}

RecFilesResult(ents, hasMeta, notes, counts, changed) {
    st := [], mt := hasMeta ? [] : ""
    for e in ents {
        st.Push(e.s)
        if hasMeta
            mt.Push(e.m)
    }
    return {steps: st, meta: mt, notes: notes, counts: counts, changed: changed}
}

; A step as a new 4-field array (a missing field reads as "").
RecFilesStepCopy(s) {
    out := []
    loop 4
        out.Push((A_Index <= s.Length && s.Has(A_Index)) ? s[A_Index] : "")
    return out
}

RecFilesMetaCopy(m) {
    if !IsObject(m)
        return ""
    t := "", h := 0
    try t := m.tick
    try h := m.hwnd
    return {tick: t, hwnd: h}
}

; The usable downloads as new objects, sorted by arrivedTick (stable). An
; entry without a name or without a numeric arrivedTick can't be placed and
; is skipped. doubt is true only when it says exactly true. readyAfterTick
; is kept only when it is a number no later than arrivedTick; otherwise it
; is arrivedTick.
RecFilesValidDownloads(downloads) {
    out := []
    if !(downloads is Array)
        return out
    for d in downloads {
        try {
            if !IsObject(d)
                continue
            nm := d.name, at := d.arrivedTick
            if (!(nm is String) || Trim(nm) = "" || !(at is Number))
                continue
            fp := "", od := "", db := false, ra := ""
            try fp := d.finalPath
            try od := d.origDir
            try db := (d.doubt = true)
            try ra := d.readyAfterTick
            out.Push({name: nm, arrivedTick: at, finalPath: (fp is String) ? fp : ""
                , origDir: (od is String) ? od : "", doubt: db
                , readyAfterTick: ((ra is Number) && ra <= at) ? ra : at})
        }
    }
    ; insertion sort: stable, and a take never has many downloads
    i := 2
    while (i <= out.Length) {
        x := out[i], j := i - 1
        while (j >= 1 && out[j].arrivedTick > x.arrivedTick) {
            out[j + 1] := out[j]
            j -= 1
        }
        out[j + 1] := x
        i += 1
    }
    return out
}

RecFilesSawSaveAs(ctx) {
    try return IsObject(ctx) && ctx.HasProp("sawSaveAs") && ctx.sawSaveAs = true
    return false
}

; Every value name the take already uses, without case: the names a
; waitfile / set / capture / collect / ask step defines (a blank collect is
; the engine's "Collected", a blank ask its "Input") and every {{Name}}
; written in any field -- a name in use must never be taken over.
RecFilesTakenNames(steps) {
    taken := Map()
    taken.CaseSense := false
    for s in steps {
        t := StrLower(Trim(RecFilesField(s, 1)))
        nm := ""
        switch t {
            case "waitfile", "set", "capture": nm := Trim(RecFilesField(s, 2))
            case "collect":
                nm := Trim(RecFilesField(s, 2))
                if (nm = "")
                    nm := "Collected"
            case "ask":
                nm := Trim(RecFilesField(s, 2))
                if (nm = "")
                    nm := "Input"
        }
        if (nm != "")
            taken[nm] := true
        loop 4 {
            v := RecFilesField(s, A_Index), pos := 1
            while (at := RegExMatch(v, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
                taken[m[1]] := true
                pos := at + StrLen(m[0])
            }
        }
    }
    return taken
}

; Adds ctx.taken (an array of names; anything else is ignored) to the taken
; Map, so "Download" is not handed out again when an earlier part of the
; workflow already has a Download: the second would silently overwrite the
; first at run time.
RecFilesCtxTaken(taken, ctx) {
    try {
        if !(IsObject(ctx) && ctx.HasProp("taken") && (ctx.taken is Array))
            return
        for nm in ctx.taken
            if ((nm is String) && Trim(nm) != "")
                taken[Trim(nm)] := true
    }
}

RecFilesField(s, i) {
    try {
        if ((s is Array) && i <= s.Length && s.Has(i)) {
            v := s[i]
            return IsObject(v) ? "" : String(v)
        }
    }
    return ""
}

RecFilesType(s) => StrLower(Trim(RecFilesField(s, 1)))

; "Download", then "Download 2", "Download 3" ... -- the first not taken.
RecFilesFreeName(taken) {
    if !taken.Has("Download")
        return "Download"
    n := 2
    while taken.Has("Download " n)
        n += 1
    return "Download " n
}

; An ACTION is any step but focus / move / wait.
RecFilesIsAction(s) {
    t := RecFilesType(s)
    return !(t = "focus" || t = "move" || t = "wait")
}

; A hand movement: what the recorder writes for the mouse and keyboard.
; Everything else (run, ask, collect, set, ...) is not a hand movement.
RecFilesIsGesture(s) {
    switch RecFilesType(s) {
        case "focus", "move", "wait", "click", "dblclick", "rclick", "drag", "hover", "keys", "text":
            return true
    }
    return false
}

RecFilesTickOfEnt(e) {
    try {
        if (IsObject(e.m) && (e.m.tick is Number))
            return e.m.tick
    }
    return ""
}

; Where the wait for a download that was ready at arrivedTick goes (an index
; to insert at): right after the last action that comes before the first
; action known to be later than arrivedTick + 500 -- an action without a
; tick might be the click that started the download, so the wait goes after
; it (late is harmless: the engine's wait also takes a file that finished
; before it began; early would wait for a file that only comes after the
; next click). With no action before that point, before the first action;
; with no action at all, at the end.
RecFilesWaitPos(ents, arrivedTick) {
    limit := arrivedTick + 500
    k := 0
    for i, e in ents {
        if !RecFilesIsAction(e.s)
            continue
        t := RecFilesTickOfEnt(e)
        if (t != "" && t > limit) {
            k := i
            break
        }
    }
    stop := k ? k : ents.Length + 1
    last := 0
    loop stop - 1
        if RecFilesIsAction(ents[A_Index].s)
            last := A_Index
    if last
        return last + 1
    return k ? k : ents.Length + 1
}

; What the user did with one download: {lost, braces, rename, move, folder,
; fname}. lost = it can't be followed (no final path); braces = its final
; name or folder holds {{ or }}, which a step would read as a value; rename =
; the new name without its type ("" = not renamed: the name without its type
; is the same, compared with case -- a change of type alone is ignored);
; move = the folder it is in now ("" = still in the folder it arrived in,
; compared without case, a trailing "\" ignored); folder / fname = where it
; is now.
RecFilesChange(d) {
    out := {lost: false, braces: false, rename: "", move: "", folder: "", fname: ""}
    fp := Trim(d.finalPath)
    p := InStr(fp, "\", , -1)
    if (fp = "" || !p || p = StrLen(fp)) {
        out.lost := true
        return out
    }
    folder := SubStr(fp, 1, p - 1), fname := SubStr(fp, p + 1)
    if RegExMatch(folder, "^[A-Za-z]:$")
        folder .= "\"                       ; "C:" alone would mean the current folder on C:
    out.folder := folder, out.fname := fname
    nowBase := RecFilesNoType(fname)
    rename := (nowBase !== RecFilesNoType(d.name)) ? nowBase : ""
    move := (StrLower(RTrim(folder, "\")) != StrLower(RTrim(Trim(d.origDir), "\"))) ? folder : ""
    if (RecFilesHasBraces(rename) || RecFilesHasBraces(move)) {
        out.braces := true
        return out
    }
    out.rename := rename, out.move := move
    return out
}

RecFilesHasBraces(v) => InStr(v, "{{") || InStr(v, "}}")

; A file name without its type, by the engine's rule for a type: the text
; after the LAST dot, 1-10 characters, no space, the dot not the first
; character ("2025.11.10 Smith" has none; ".hidden" has none). Never throws.
RecFilesNoType(name) {
    try {
        name := String(name)
        dot := InStr(name, ".", , -1)
        if (dot <= 1)
            return name
        ext := SubStr(name, dot + 1)
        if (StrLen(ext) >= 1 && StrLen(ext) <= 10 && !InStr(ext, " "))
            return SubStr(name, 1, dot - 1)
        return name
    }
    return ""
}

; The File Explorer VISITS of a take: a run of focus SEGMENTS (a focus step
; and everything up to the next focus) that starts in a File Explorer folder
; window and goes on through further folder windows and Explorer's own
; dialogs and menus (a Replace box, a context menu), up to the next focus
; on any other window. Returns [{start, end}] (indexes into ents; inserted
; steps are inside whatever segment they sit in). Steps before the take's
; first focus are in no segment.
RecFilesVisits(ents) {
    visits := [], cur := ""
    for i, e in ents {
        if (e.kind = "" && RecFilesType(e.s) = "focus") {
            a := RecFilesField(e.s, 2)
            if RecFilesIsExplorerCrit(a) {
                if !IsObject(cur) {
                    cur := {start: i, end: i}
                    visits.Push(cur)
                }
            } else if !(IsObject(cur) && RecFilesIsExplorerOwn(a))
                cur := ""
        }
        if IsObject(cur)
            cur.end := i
    }
    return visits
}

; Is a focus step's window a File Explorer folder window?
RecFilesIsExplorerCrit(a) {
    a := StrLower(Trim(a))
    tail := "ahk_class cabinetwclass"
    return StrLen(a) >= StrLen(tail) && SubStr(a, -StrLen(tail)) == tail
}

; Is it one of File Explorer's other windows (its dialogs and menus)? The
; recorder names every explorer.exe window that isn't a folder window so.
RecFilesIsExplorerOwn(a) => StrLower(Trim(a)) == "ahk_exe explorer.exe"

; Can the File Explorer steps be replaced by file steps? Only when it is
; clear which visits were the user's handling of the downloads: meta came in
; (so the waits sit where the files arrived); every download they renamed or
; moved has a visit after its wait (its handling visit = the first visit
; after, or around, its wait); every visit after the first wait is some
; download's handling visit (a later, extra visit might have touched a file
; too); and no handling visit belongs to a download that can't be followed
; (what was done to it there can't be rewritten). Returns {ok, visits,
; first}.
RecFilesPlan(ents, dls, hasMeta) {
    no := {ok: false, visits: [], first: 0}
    if !hasMeta
        return no
    visits := RecFilesVisits(ents)
    first := 0
    for i, e in ents
        if (e.kind = "wait") {
            e.dl.wi := i
            if !first
                first := i
        }
    used := Map()
    for d in dls {
        d.visit := 0
        for vi, v in visits
            if (v.end >= d.wi) {
                d.visit := vi
                break
            }
        if ((d.ch.rename != "" || d.ch.move != "") && !d.visit)
            return no
        if ((d.ch.lost || d.ch.braces) && d.visit)
            return no
        if d.visit
            used[d.visit] := true
    }
    for vi, v in visits
        if (v.end >= first && !used.Has(vi))
            return no
    return {ok: true, visits: visits, first: first}
}

; Replace every visit after the first wait: its hand movements go (and a
; double-click that opened a FOLDER, which is just finding their way); other
; steps stay where they were -- a file they opened stays, and when it is a
; download it opens {{Name}} after that download's file steps. A Win+E
; press that opened the visit goes too. Each visit's file steps go where
; the visit began, or right after the last wait inside it. Counts renamed /
; moved / explorerSteps. Returns the new ents.
RecFilesReplace(ents, dls, plan, counts) {
    drop := Map(), groups := Map()
    for vi, v in plan.visits {
        if (v.end < plan.first)
            continue
        ip := v.start
        i := v.start
        while (i <= v.end) {
            if (ents[i].kind = "wait")
                ip := i + 1
            i += 1
        }
        group := []
        for d in dls {
            if (d.visit != vi)
                continue
            if (d.ch.rename != "")
                group.Push({s: ["renamefile", "{{" d.vname "}}", d.ch.rename, ""], m: "", kind: "file", dl: d})
                , counts["renamed"] += 1
            if (d.ch.move != "")
                group.Push({s: ["movefile", "{{" d.vname "}}", d.ch.move, ""], m: "", kind: "file", dl: d})
                , counts["moved"] += 1
        }
        i := v.start
        while (i <= v.end) {
            e := ents[i]
            if (e.kind = "") {
                if RecFilesIsGesture(e.s) {
                    drop[i] := true, counts["explorerSteps"] += 1
                } else if (RecFilesType(e.s) = "run") {
                    d := RecFilesRunOf(e.s, dls, ip)
                    if IsObject(d) {
                        drop[i] := true
                        group.Push({s: ["run", "{{" d.vname "}}", RecFilesField(e.s, 3), RecFilesField(e.s, 4)]
                            , m: e.m, kind: "run", dl: d})
                    } else if RecFilesLooksLikeFolder(RecFilesField(e.s, 2)) {
                        drop[i] := true, counts["explorerSteps"] += 1
                    }
                }
            }
            i += 1
        }
        ; the Win+E that opened this visit (only waits and window moves after it)
        j := v.start - 1
        while (j >= 1 && (ents[j].kind != "" || RecFilesType(ents[j].s) = "wait" || RecFilesType(ents[j].s) = "move"))
            j -= 1
        if (j >= 1 && !drop.Has(j) && RecFilesType(ents[j].s) = "keys"
                && RegExMatch(Trim(RecFilesField(ents[j].s, 2)), "i)^#(e|\{e\})$"))
            drop[j] := true, counts["explorerSteps"] += 1
        if !groups.Has(ip)
            groups[ip] := []
        for g in group
            groups[ip].Push(g)
    }
    out := []
    dflt := dls[1].arrivedTick
    loop ents.Length + 1 {
        i := A_Index
        if groups.Has(i)
            for g in groups[i] {
                if (g.kind = "file")
                    g.m := {tick: RecFilesTickBefore(out, dflt), hwnd: 0}
                out.Push(g)
            }
        if (i <= ents.Length && !drop.Has(i))
            out.Push(ents[i])
    }
    return out
}

; The download a recorded `run` opened, or "": its path (without case) is
; where that download was at some point -- the folder it arrived in or its
; final folder, under its first or its final name -- and its wait comes
; before `before` (so {{Name}} is defined where the run will go).
RecFilesRunOf(s, dls, before) {
    p := StrLower(Trim(Trim(RecFilesField(s, 2)), '"'))
    if (p = "")
        return ""
    for d in dls {
        if (d.ch.lost || d.ch.braces || !d.HasProp("wi") || d.wi >= before)
            continue
        dirs := [RTrim(Trim(d.origDir), "\")]
        names := [d.name]
        if (d.ch.folder != "")
            dirs.Push(RTrim(d.ch.folder, "\"))
        if (d.ch.fname != "")
            names.Push(d.ch.fname)
        for dr in dirs
            for nm in names
                if (p = StrLower(dr "\" nm))
                    return d
    }
    return ""
}

; Does a path look like a folder (its last part has no type)? A double-click
; on a folder in File Explorer is recorded as a `run` of that folder.
RecFilesLooksLikeFolder(p) {
    p := Trim(Trim(p), '"')
    if (p = "" || SubStr(p, -1) = "\")
        return true
    last := SubStr(p, InStr(p, "\", , -1) + 1)
    return RecFilesNoType(last) == last
}

; The tick of the last item of `list` that has one, else `dflt`.
RecFilesTickBefore(list, dflt) {
    i := list.Length
    while (i >= 1) {
        t := RecFilesTickOfEnt(list[i])
        if (t != "")
            return t
        i -= 1
    }
    return dflt
}

; The recorder keeps a pause as a Wait step, and while a file downloads the
; user does nothing -- so the time they sat watching the download is in the
; take as a pause, and on replay it would come on top of the wait for the
; file. A recorded pause that follows one or more added waits for a file,
; with no action between them and it, is therefore counted from the moment
; the file was ready (the latest of those waits' files, when there are
; several): what came before that moment is left out, as the wait for the
; file does that waiting now. That moment is the file's readyAfterTick --
; the last look at the folder that did NOT yet see it -- not arrivedTick,
; the first look that did: the folder is looked at only now and then (about
; every 10 s when it is slow), and counting from the later look would cut
; time the user spent after the file was already there. Counting from the
; earlier one can only keep a little more of the pause, never less. The part after it is kept the way the recorder
; would have written it -- left out when it is under the recorder's floor
; for what follows (0.7 s before typing or a key press, 1.5 s before
; anything else), else rounded to 0.1 s. A pause whose end tick or length
; is not known exactly stays as recorded: never guessed. Counts each pause
; shortened or left out in counts["pauses"]. Returns the new ents.
RecFilesTrimPauses(ents, counts) {
    out := []
    arrive := ""                ; the latest file among the waits since the last action
    for i, e in ents {
        if (e.kind = "wait") {
            at := e.dl.readyAfterTick
            if (arrive = "" || at > arrive)
                arrive := at
        } else if (e.kind = "" && RecFilesType(e.s) = "wait") {
            if (arrive != "") {
                len := RecFilesPauseAfter(e, arrive, RecFilesPauseFloor(ents, i))
                if (len = 0) {
                    counts["pauses"] += 1
                    continue                            ; the step goes, and its meta item with it
                }
                if (len != "") {
                    e.s[2] := String(len)
                    counts["pauses"] += 1
                }
            }
        } else if RecFilesIsAction(e.s)
            arrive := ""
        out.Push(e)
    }
    return out
}

; The recorder's floor for a pause at ents[i]: 700 ms when the next action
; after it is typing, a key press or an ask / collect step (the recorder
; marks the pause before those as it does before a key press), 1500 ms
; otherwise (any other action, an added file step, or no action at all).
RecFilesPauseFloor(ents, i) {
    j := i + 1
    while (j <= ents.Length) {
        if RecFilesIsAction(ents[j].s) {
            t := RecFilesType(ents[j].s)
            return (t = "text" || t = "keys" || t = "ask" || t = "collect") ? 700 : 1500
        }
        j += 1
    }
    return 1500
}

; What a recorded pause becomes when the file it waited for was ready at
; `arrive`: "" = it stays as it is (its end tick or its length isn't known
; exactly, or all of it came after the file was ready), 0 = it goes (what is
; left is under `floorMs`), else its new length in ms. The pause's tick is
; when it ENDED (the input that ended it); its length must be a plain whole
; number of ms, as the recorder writes it.
RecFilesPauseAfter(e, arrive, floorMs) {
    tw := RecFilesTickOfEnt(e)
    dur := RecFilesField(e.s, 2)
    if (tw = "" || !RegExMatch(dur, "^\d{1,15}\z"))   ; \z, not $: "$" lets a final newline through
        return ""
    dur := Integer(dur)
    rest := tw - arrive
    if (rest >= dur)
        return ""
    if (rest < floorMs)
        return 0
    len := Round(rest / 100) * 100
    return (len < dur) ? len : ""               ; rounding never makes a pause longer
}

; ---- the notes (fixed wording; never a file or folder name) ---------------

RecFilesNoteWaits(n) {
    if (n = 1)
        return 'Saw a download — added a "Wait for a new file" step.'
    return "Saw " n ' downloads — added ' n ' "Wait for a new file" steps.'
}

RecFilesNotePauses(n) {
    if (n = 1)
        return "The time you waited for it is left out — that step waits as long as the download takes."
    return "The time you waited for them is left out — those steps wait as long as the downloads take."
}

RecFilesNoteFileSteps(didRename, didMove, files, removed) {
    what := (didRename && didMove) ? "renaming and moving" : didRename ? "renaming" : "moving"
    s := "Your " what " of " (files = 1 ? "it" : "them") " in File Explorer became file steps"
    if removed
        s .= " (" removed " File Explorer step" (removed = 1 ? "" : "s") " left out)"
    return s "."
}

RecFilesNoteElse() {
    return "Anything else you did in File Explorer at that point was left out too — add it back"
        . " by hand if you need it."
}

RecFilesNoteKept() {
    return "What you did with the downloaded file was kept exactly as recorded, because it wasn't"
        . " clear which steps did it — so no Rename or Move step was added."
}

RecFilesNoteLost() {
    return "A downloaded file could not be followed after it arrived (deleted, or moved to"
        . " another drive) — add a Rename or Move step by hand if you need one."
}

RecFilesNoteBraces() {
    return "A downloaded file was given a name or folder with {{ or }} in it, which a step"
        . " can't hold — add a Rename or Move step by hand if you need one."
}

RecFilesNoteNotSure() {
    return "A file that turned up in the Downloads folder is older than the recording, so it was"
        . ' not treated as a download — if it was one, add a "Wait for a new file" step by hand.'
}

RecFilesNoteSaveAs() {
    return 'A "Save As" box was used. If the file was saved outside the Downloads folder,'
        . ' add a "Wait for a new file" step for that folder by hand.'
}

; ---- watching the folder (reads the disk, never writes it) ---------------

; A browser's in-progress download, an Office lock file, a program's
; scratch file, or Explorer's own files -- never a finished download.
; Without case.
RecFilesIsPartial(name) {
    try {
        name := String(name)
        return RegExMatch(name, "i)\.(crdownload|part|partial|tmp|download|opdownload)$")
            || SubStr(name, 1, 2) = "~$" || name = "desktop.ini" || name = "Thumbs.db"
    }
    return false
}

; A browser's in-progress download name only (not a program's .tmp file).
RecFilesIsBrowserPartial(name) {
    try return RegExMatch(String(name), "i)\.(crdownload|part|partial|download|opdownload)$") > 0
    return false
}

; Every FILE directly in dir (no folders, no recursion): Map(name ->
; {name, id, size, ctime, mtime}), names without case; id = the file's
; identity "<volume serial>-<file index>" ("" when it can't be read);
; ctime/mtime = raw UTC FILETIMEs. An unreadable or missing folder gives an
; empty Map.
RecFilesSnapshot(dir) {
    out := RecFilesList(dir)
    try {
        for nm, f in out
            f.id := RecFilesIdOf(RecFilesJoin(dir, nm))
    }
    return out
}

; The files directly in dir without their ids: Map(name -> {name, size,
; ctime, mtime, id: ""}). listed = whether the folder could be listed at all
; (an empty Map can mean either). One FindFirstFileExW walk; never throws.
RecFilesList(dir, &listed := false) {
    listed := false
    out := Map()
    out.CaseSense := false
    try {
        if (!(dir is String) || Trim(dir) = "")
            return out
        fd := Buffer(592, 0)                     ; WIN32_FIND_DATAW
        h := DllCall("FindFirstFileExW", "str", RTrim(dir, "\") "\*", "int", 1, "ptr", fd
            , "int", 0, "ptr", 0, "uint", 2, "ptr")      ; FindExInfoBasic, FIND_FIRST_EX_LARGE_FETCH
        if (h = -1)
            return out
        listed := true
        try {
            loop {
                if !(NumGet(fd, 0, "UInt") & 0x10) {     ; not FILE_ATTRIBUTE_DIRECTORY
                    nm := StrGet(fd.Ptr + 44, "UTF-16")
                    out[nm] := {name: nm, id: "", ctime: NumGet(fd, 4, "Int64"), mtime: NumGet(fd, 20, "Int64")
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

; The file's identity, "<volume serial>-<file index>" -- the same string the
; engine's WfFileId gives -- or "" when the file system has none or the file
; can't be opened. Opened for attributes only, sharing read, write and
; delete, so a browser writing or renaming it is never in the way.
RecFilesIdOf(path) {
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

; dir + "\" + name, without doubling the backslash of a root. Never throws.
RecFilesJoin(dir, nm) {
    try return (SubStr(dir, -1) = "\" ? dir : dir "\") nm
    return ""
}

; Now, as a UTC FILETIME (100-ns units since 1601) -- the clock a file's
; creation time is kept on, whatever the time zone.
RecFilesNowUtc() {
    ft := 0
    try DllCall("GetSystemTimePreciseAsFileTime", "Int64*", &ft)
    catch
        DllCall("GetSystemTimeAsFileTime", "Int64*", &ft)
    return ft
}

; Start watching dir: the files there now are not downloads of this take.
; Returns the state RecFilesPoll and RecFilesFinish work on: {dir, before
; (the snapshot taken now -- not called "base", which in an AutoHotkey
; object is its prototype), baseIds, startTick, startUtc (one moment read on
; both clocks), pending, seen, ...}.
RecFilesBegin(dir) {
    base := RecFilesSnapshot(dir)
    baseIds := Map()
    for nm, f in base
        if (f.id != "")
            baseIds[f.id] := true
    startTick := A_TickCount
    startUtc := RecFilesNowUtc()
    return {dir: (dir is String) ? dir : "", before: base, baseIds: baseIds, startTick: startTick
        , startUtc: startUtc, pending: Map(), seen: [], seenKeys: Map(), ids: RecFilesNameMap()
        , partials: Map(), polls: 0, lastTick: startTick, listedTick: startTick}
}

RecFilesNameMap() {
    m := Map()
    m.CaseSense := false
    return m
}

; One look at the folder (nowTick = A_TickCount now; 0 reads it here). A
; file that was not there at the start (by identity; by name when it has
; none), is not a partial download, and has had the same non-zero size in
; two consecutive polls is added ONCE to state.seen as {id, name,
; arrivedTick, readyAfterTick, lastName, ctime, doubt}: name = the name it
; arrived with, arrivedTick = the tick of the first poll that saw it under
; a finished name (never before the file existed, whatever its creation
; time says), readyAfterTick = the tick of the last poll before that one
; whose listing worked (the start, for the first poll; never later than
; arrivedTick) -- the file was finished at some moment between the two;
; doubt = it was created before the recording began and never seen as a
; browser's partial download. Only files whose listing changed are opened,
; so a poll of a big, quiet folder is one directory listing. Never throws.
RecFilesPoll(state, nowTick := 0) {
    try RecFilesPollInner(state, nowTick, false)
}

RecFilesPollInner(state, nowTick, final) {
    tick := ((nowTick is Number) && nowTick != 0) ? nowTick : A_TickCount
    state.polls += 1
    state.lastTick := tick
    readyAfter := state.listedTick      ; the last look that could have missed the file
    listed := false
    list := RecFilesList(state.dir, &listed)
    if listed
        state.listedTick := tick
    cur := [], present := Map()
    for nm, f in list {
        if RecFilesIsPartial(nm) {
            ; remember which identity a browser's partial download has: when
            ; it turns up finished, it is certainly a download, and the
            ; partial's name says what it was called when it arrived
            if RecFilesIsBrowserPartial(nm) {
                pid := RecFilesCachedId(state, nm, f)
                if (pid != "")
                    state.partials[pid] := nm
            }
            continue
        }
        id := RecFilesCachedId(state, nm, f)
        if (id != "") {
            if state.baseIds.Has(id)
                continue
            key := "id:" id
        } else {
            if state.before.Has(nm)
                continue
            key := "name:" StrLower(nm)
        }
        present[key] := true
        cur.Push({nm: nm, f: f, id: id, key: key})
    }
    for c in cur {
        if state.seenKeys.Has(c.key) {
            state.seen[state.seenKeys[c.key]].lastName := c.nm
            continue
        }
        if (!state.pending.Has(c.key) && RecFilesFollowsOn(state, c, present))
            continue
        if state.pending.Has(c.key) {
            p := state.pending[c.key]
            steady := p.poll = state.polls - 1 && p.size = c.f.size
            p.size := c.f.size, p.poll := state.polls, p.lastName := c.nm, p.ctime := c.f.ctime
        } else {
            p := {size: c.f.size, name: RecFilesArrivalName(state, c.id, c.nm), lastName: c.nm
                , ctime: c.f.ctime, id: c.id, poll: state.polls, firstTick: tick, readyAfter: readyAfter
                , browser: c.id != "" && state.partials.Has(c.id)}
            state.pending[c.key] := p
            steady := false
        }
        if (c.f.size > 0 && (steady || final))
            RecFilesAccept(state, c.key, p)
    }
    if final {
        ; a finished file seen earlier but gone from the folder now (moved
        ; away before a second look): still a download of this take
        for key, p in state.pending.Clone()
            if (!present.Has(key) && !state.seenKeys.Has(key) && p.size > 0)
                RecFilesAccept(state, key, p)
    }
}

RecFilesAccept(state, key, p) {
    if state.pending.Has(key)
        state.pending.Delete(key)
    ; created over 2 s before the recording began: an old file moved in, or
    ; one already there saved again by a program (Windows hands the new copy
    ; the old creation time) -- or, rarely, a download taking a name freed
    ; seconds earlier. Unless it was seen as a browser's partial download,
    ; it can't be told apart, so it is not taken as a download.
    doubt := !p.browser && (p.ctime < state.startUtc - 20000000)
    ; never later than the first sighting (a caller's clock may run behind
    ; the one RecFilesBegin read)
    ra := p.firstTick
    try {
        if ((p.readyAfter is Number) && p.readyAfter <= p.firstTick)
            ra := p.readyAfter
    }
    state.seen.Push({id: p.id, name: p.name, lastName: p.lastName, arrivedTick: p.firstTick
        , readyAfterTick: ra, ctime: p.ctime, doubt: doubt})
    state.seenKeys[key] := state.seen.Length
}

; The name a new file arrived with: its own, or -- when it was seen as a
; browser's partial download under another name ("statement.pdf.crdownload")
; and renamed before a poll saw it finished -- the partial's name without
; its partial ending. Chrome's placeholder "Unconfirmed 123" is no name.
RecFilesArrivalName(state, id, nm) {
    if (id != "" && state.partials.Has(id)) {
        pn := RegExReplace(state.partials[id], "i)\.(crdownload|part|partial|download|opdownload)$")
        if (pn != "" && !RegExMatch(pn, "i)^Unconfirmed \d+$") && !RecFilesIsPartial(pn))
            return pn
    }
    return nm
}

; A file with a new identity under the name a download had, with that
; download's exact creation time, while the download's own identity is gone:
; the download saved again by a program (write a copy, swap it in, delete
; the old one -- Windows hands the copy the old creation time). It is the
; same download: a seen one takes the new identity (returns true); a
; pending one is handed on (its first sighting and arrival name kept).
RecFilesFollowsOn(state, c, present) {
    if (c.id = "")
        return false
    lname := StrLower(c.nm)
    for i, e in state.seen
        if (e.id != "" && e.id != c.id && e.ctime = c.f.ctime && StrLower(e.lastName) = lname
                && RecFilesPathById(e.id, state.dir) = "") {
            e.id := c.id, e.lastName := c.nm
            state.seenKeys[c.key] := i
            return true
        }
    for key, p in state.pending.Clone()
        if (!present.Has(key) && p.id != "" && p.ctime = c.f.ctime && StrLower(p.lastName) = lname
                && RecFilesPathById(p.id, state.dir) = "") {
            state.pending.Delete(key)
            state.pending[c.key] := {size: c.f.size, name: p.name, lastName: c.nm, ctime: c.f.ctime
                , id: c.id, poll: state.polls, firstTick: p.firstTick, readyAfter: p.readyAfter
                , browser: p.browser || state.partials.Has(c.id)}
            return false
        }
    return false
}

; A file's identity without opening it again when its listing is unchanged
; since it was last opened (or since the start). The listing (size, times)
; is compared, not the name alone: a name is reused all the time in
; Downloads.
RecFilesCachedId(state, nm, f) {
    sig := f.size "|" f.ctime "|" f.mtime
    if state.before.Has(nm) {
        b := state.before[nm]
        if ((b.size "|" b.ctime "|" b.mtime) = sig)
            return b.id
    }
    if (state.ids.Has(nm) && state.ids[nm].sig = sig)
        return state.ids[nm].id
    id := RecFilesIdOf(RecFilesJoin(state.dir, nm))
    state.ids[nm] := {sig: sig, id: id}
    return id
}

; The current full path of the file with this identity on the volume that
; holds hintDir, or "" -- deleted (a file in the Recycle Bin counts as
; deleted), on another volume, or on a file system without stable ids.
; OpenFileById + GetFinalPathNameByHandleW; every handle is closed.
RecFilesPathById(id, hintDir) {
    try {
        if !RegExMatch(id, "i)^([0-9A-F]{8})-([0-9A-F]{8})([0-9A-F]{8})$", &m)
            return ""
        hv := DllCall("CreateFileW", "str", hintDir, "uint", 0, "uint", 7, "ptr", 0
            , "uint", 3, "uint", 0x02000000, "ptr", 0, "ptr")   ; OPEN_EXISTING, BACKUP_SEMANTICS
        if (hv = -1)
            return ""
        try {
            bi := Buffer(52, 0)
            if !DllCall("GetFileInformationByHandle", "ptr", hv, "ptr", bi)
                return ""
            if (Format("{:08X}", NumGet(bi, 28, "UInt")) != StrUpper(m[1]))
                return ""                                       ; another volume
            fid := Buffer(24, 0)                                ; FILE_ID_DESCRIPTOR
            NumPut("UInt", 24, fid, 0)                          ; dwSize
            NumPut("Int", 0, fid, 4)                            ; FileIdType
            NumPut("UInt", Integer("0x" m[3]), fid, 8)          ; FileId, low part
            NumPut("UInt", Integer("0x" m[2]), fid, 12)         ; FileId, high part
            h := DllCall("OpenFileById", "ptr", hv, "ptr", fid, "uint", 0x80, "uint", 7
                , "ptr", 0, "uint", 0x02000000, "ptr")          ; FILE_READ_ATTRIBUTES, share all
            if (h = -1 || h = 0)
                return ""
            try p := RecFilesHandlePath(h)
            finally
                DllCall("CloseHandle", "ptr", h)
        } finally
            DllCall("CloseHandle", "ptr", hv)
        return RecFilesCleanPath(p)
    }
    return ""
}

; The full path Windows gives an open handle (GetFinalPathNameByHandleW,
; with its \\?\ prefix still on), or "".
RecFilesHandlePath(h) {
    n := DllCall("GetFinalPathNameByHandleW", "ptr", h, "ptr", 0, "uint", 0, "uint", 0, "uint")
    if !n
        return ""
    buf := Buffer((n + 1) * 2, 0)
    if !DllCall("GetFinalPathNameByHandleW", "ptr", h, "ptr", buf, "uint", n + 1, "uint", 0, "uint")
        return ""
    return StrGet(buf, "UTF-16")
}

; A path as GetFinalPathNameByHandleW gives it, made usable: "\\?\C:\..."
; becomes "C:\...", "\\?\UNC\server\share\..." becomes "\\server\share\...",
; and a path where Windows keeps DELETED files gives "": a drive's Recycle
; Bin (a deleted file keeps its identity there, under a made-up name), and
; the file system's own store (see RecFilesInDeletedStore). Pure; never
; throws.
RecFilesCleanPath(p) {
    try {
        p := String(p)
        if (SubStr(p, 1, 8) = "\\?\UNC\")
            p := "\\" SubStr(p, 9)
        else if (SubStr(p, 1, 4) = "\\?\")
            p := SubStr(p, 5)
        return (RecFilesInRecycleBin(p) || RecFilesInDeletedStore(p)) ? "" : p
    }
    return ""
}

; Is this path inside a drive's Recycle Bin?
RecFilesInRecycleBin(p) {
    try return RegExMatch(p, "i)^[A-Za-z]:\\\$Recycle\.Bin(\\|$)") > 0
    return false
}

; Is this path inside the file system's own folder ("C:\$Extend\...")?
; A file that is deleted while another program still has it open (a virus
; scanner or the search indexer reading a fresh download) lives on in
; "C:\$Extend\$Deleted" under a made-up name until that program lets go, and
; its identity still opens there. Such a file is deleted: without this test
; it would come out as "renamed to a row of digits and moved to $Deleted".
RecFilesInDeletedStore(p) {
    try return RegExMatch(p, "i)^[A-Za-z]:\\\$Extend(\\|$)") > 0
    return false
}

; A folder as the file system names it -- a junction or a subst drive
; resolved to where it really is -- or "" when it can't be opened.
RecFilesRealDir(dir) {
    try {
        h := DllCall("CreateFileW", "str", dir, "uint", 0, "uint", 7, "ptr", 0
            , "uint", 3, "uint", 0x02000000, "ptr", 0, "ptr")   ; OPEN_EXISTING, BACKUP_SEMANTICS
        if (h = -1)
            return ""
        try p := RecFilesHandlePath(h)
        finally
            DllCall("CloseHandle", "ptr", h)
        return RecFilesCleanPath(p)
    }
    return ""
}

; Stop watching: one last poll that also accepts a finished file seen only
; once (or seen once and gone since), then each file found where it is now.
; A path inside the watched folder's real location (when the folder is a
; junction or on a subst drive) is given under the folder as it was named.
; Returns the downloads for RecFilesApply, in arrivedTick order: {name,
; arrivedTick, readyAfterTick, finalPath, origDir, id, doubt}; finalPath ""
; when the file can't be followed. Never throws.
RecFilesFinish(state) {
    out := []
    try {
        RecFilesPollInner(state, A_TickCount, true)
        real := RTrim(RecFilesRealDir(state.dir), "\")
        mine := RTrim(state.dir, "\")
        for s in state.seen {
            path := (s.id != "") ? RecFilesPathById(s.id, state.dir) : ""
            if (path = "") {
                here := RecFilesJoin(state.dir, s.lastName)
                ; still in the folder under its last name -- and the same
                ; file, when it has an identity to compare
                if (FileExist(here) && !InStr(FileExist(here), "D")
                        && (s.id = "" || RecFilesIdOf(here) = s.id))
                    path := here
            }
            if (path != "" && real != "" && StrLower(real) != StrLower(mine)
                    && StrLower(SubStr(path, 1, StrLen(real) + 1)) = StrLower(real "\"))
                path := mine "\" SubStr(path, StrLen(real) + 2)
            out.Push({name: s.name, arrivedTick: s.arrivedTick, readyAfterTick: s.readyAfterTick, finalPath: path
                , origDir: state.dir, id: s.id, doubt: s.doubt})
        }
        i := 2                                  ; insertion sort: stable
        while (i <= out.Length) {
            x := out[i], j := i - 1
            while (j >= 1 && out[j].arrivedTick > x.arrivedTick) {
                out[j + 1] := out[j]
                j -= 1
            }
            out[j + 1] := x
            i += 1
        }
    }
    return out
}
