#Requires AutoHotkey v2.0
; ============================================================
;  RecReview.ahk — after a recording: what could change each run?
;
;  Pure part (no disk, no clipboard, no window, no global; never
;  throws; never changes the arrays it is given):
;    RecReviewModel(steps, today)        the check boxes to offer
;    RecReviewGroups(model, ticked)      the inputs those ticks make
;    RecReviewDefaultNames(groups, taken) a name for each input
;    RecReviewCheckNames(...)            the first problem, as a sentence
;    RecReviewApply(steps, ticked, names, today, taken)
;                                        the steps with {{Name}} written in
;    RecReviewLeftoverNote(steps, ticked, today)
;                                        a ticked word Apply left in place
;  Dialog part:
;    RecReviewDialog(ownerHwnd, opts)    the "Recording Finished" window
;
;  The host must already include lib\_Common.ahk, lib\Theme.ahk and
;  lib\Workflow.ahk (WfDateFormat, WfIsBuiltinName, ThemeShowModal,
;  ThemeDim). This file includes nothing itself.
;
;  What a user typed during a recording is client data: it lives in
;  memory and in the dialog's own controls, and nothing here writes it
;  to a log, a file, a tray note or an error message.
;
;  Words used below:
;    SLOT   a field holding something the user typed or chose: a text
;           step's text, a fill step's value, a renamefile's new name,
;           and the LAST folder of a movefile's destination (the rest of
;           that folder stays fixed). {{tokens}} inside a slot are never
;           offered and never changed. A slot whose step is followed by a
;           Backspace (only waits between) offers its dates only: the
;           Backspace deletes the end of whatever is typed there, so a
;           value typed in its place each run would lose characters.
;    ITEM   one check box: a DATE (today's date as typed), a NUMBER (a
;           slot that is only a number — one per slot), a WORD (from a
;           slot of 8 words or fewer) or a WHOLE value (a longer slot).
;    GROUP  one input: ticked words next to each other in a slot, a
;           ticked number or a ticked whole value.
; ============================================================

; ---------- small helpers --------------------------------------------------

; A field as a string: objects and missing values read as "".
RecReviewStr(v) {
    if IsObject(v)
        return ""
    try return String(v)
    return ""
}

; A deep copy of a step list: each array step becomes a new array of at
; least 4 fields (a missing field reads as ""); anything else is passed on
; as it is. Not an array -> an empty list.
RecReviewCopySteps(steps) {
    out := []
    if !(steps is Array)
        return out
    for s in steps {
        if (s is Array) {
            c := []
            loop Max(4, s.Length)
                c.Push(s.Has(A_Index) ? s[A_Index] : "")
            out.Push(c)
        } else
            out.Push(IsSet(s) ? s : "")
    }
    return out
}

; A YYYYMMDD stamp for "today": the given one when it starts with a real
; date, else now.
RecReviewToday(today) {
    t := RecReviewStr(today)
    if RegExMatch(t, "^\d{8}", &m) {
        try {
            if (FormatTime(m[0], "yyyyMMdd") = m[0])
                return m[0]
        }
    }
    return SubStr(A_Now, 1, 8)
}

; The date formats looked for, in tie-break order (the first that matches
; the text wins when two give the same characters).
RecReviewDateFormats() => ["YYYY-MM-DD", "MM-DD-YYYY", "MM/DD/YYYY", "M/D/YYYY", "MM.DD.YYYY"
    , "MM-DD-YY", "MM/DD/YY", "M/D/YY", "YYYY/MM/DD", "YYYY.MM.DD", "YYYYMMDD", "MMDDYYYY"
    , "MMMM D, YYYY", "MMM D, YYYY", "MMMM D YYYY", "MMM D YYYY", "D MMMM YYYY", "D MMM YYYY"
    , "DD-MM-YYYY", "DD/MM/YYYY", "DD.MM.YYYY"]

; Today's date written in every known format: [{fmt, str}], tie-break order.
RecReviewDateStrings(today) {
    out := []
    for f in RecReviewDateFormats() {
        ok := false
        s := WfDateFormat(f, &ok, today)
        if (ok && s != "")
            out.Push({fmt: f, str: s})
    }
    return out
}

; The token a ticked date becomes.
RecReviewDateToken(fmt) => fmt = "YYYY-MM-DD" ? "{{date}}" : "{{date:" fmt "}}"

RecReviewIsAlnum(ch) => ch != "" && RegExMatch(ch, "^[\p{L}\p{N}]$")

; 1st, 2nd, 3rd, 4th ... 11th, 12th, 13th, 21st ...
RecReviewOrdinal(n) {
    if (Mod(n, 100) >= 11 && Mod(n, 100) <= 13)
        return n "th"
    switch Mod(n, 10) {
        case 1: return n "st"
        case 2: return n "nd"
        case 3: return n "rd"
    }
    return n "th"
}

; Spaces trimmed off, lower case, runs of white space made one: how two
; values or names are compared.
RecReviewNorm(s) => RegExReplace(StrLower(Trim(RecReviewStr(s), " `t`r`n")), "\s+", " ")

; ---------- slots ------------------------------------------------------------

; Every slot of a step list, in step order: [{si, field, off, text, bsAfter}]
; where text is what is examined, off is how many characters of the field
; come before it, and bsAfter = the next step that isn't a wait presses
; Backspace.
RecReviewSlots(steps) {
    out := []
    for i, s in steps {
        if !(s is Array) || s.Length < 1
            continue
        t := StrLower(Trim(RecReviewStr(s[1])))
        switch t {
            case "text":       f := 2
            case "fill":       f := 4
            case "renamefile": f := 3
            case "movefile":   f := 3
            default: continue
        }
        v := s.Has(f) ? RecReviewStr(s[f]) : ""
        off := 0, txt := v
        if (t = "movefile") {
            ; only the last folder; trailing backslashes don't make an
            ; empty last folder ("C:\Clients\Smith\" still offers Smith)
            core := RTrim(v, "\")
            p := InStr(core, "\", , -1)
            off := p, txt := SubStr(core, p + 1)
        }
        if (Trim(txt, " `t`r`n") = "")
            continue
        out.Push({si: i, field: f, off: off, text: txt, bsAfter: RecReviewBackspaceAfter(steps, i)})
    }
    return out
}

; Does the step after step i (waits skipped) press Backspace? Any keys step
; holding {Backspace} or {BS} counts, with or without modifiers or a count.
RecReviewBackspaceAfter(steps, i) {
    j := i + 1
    while (j <= steps.Length) {
        s := steps.Has(j) ? steps[j] : ""
        t := (s is Array && s.Length >= 1) ? StrLower(Trim(RecReviewStr(s[1]))) : ""
        if (t = "wait") {
            j += 1
            continue
        }
        return t = "keys" && s.Length >= 2 && RegExMatch(RecReviewStr(s[2]), "i)\{(Backspace|BS)[ }]")
    }
    return false
}

; Read one slot into ATOMS, in order: words, date stretches, {{tokens}} and
; "other" runs (a run that can't be offered but still separates words).
; Sets kind: "number", "short" (8 words or fewer), "long", or "fixed" (a
; Backspace follows the slot: only its dates are offered).
RecReviewAnalyze(slot, dates) {
    text := slot.text, n := StrLen(text)
    atoms := [], hasToken := false
    pos := 1
    while (pos <= n) {
        if RegExMatch(text, "\{\{[^{}]*\}\}", &m, pos)
            tp := m.Pos, tl := m.Len
        else
            tp := n + 1, tl := 0
        if (tp > pos)
            RecReviewScanPiece(text, pos, tp - 1, dates, atoms)
        if (tp > n)
            break
        atoms.Push({type: "token", pos: tp, len: tl})
        hasToken := true
        pos := tp + tl
    }
    words := 0, nDates := 0
    for a in atoms {
        if (a.type = "date")
            nDates += 1
        if (a.type != "token")
            words += 1
    }
    slot.atoms := atoms, slot.hasToken := hasToken, slot.words := words
    RegExMatch(text, "s)^\s*(.*?)\s*$", &v)
    slot.valPos := v.Pos[1], slot.valLen := v.Len[1], slot.value := v[1]
    if slot.bsAfter
        slot.kind := "fixed"
    else if (!nDates && RecReviewIsNumber(slot.value))
        slot.kind := "number"
    else
        slot.kind := words <= 8 ? "short" : "long"
    return slot
}

; A value that is only a number: with $ , % ( ) + - and spaces taken out,
; only digits remain, with at most one "." and at least one digit.
RecReviewIsNumber(v) {
    r := RegExReplace(v, "[$,%()+\-\s]")
    return RegExMatch(r, "^\d*\.?\d*$") && RegExMatch(r, "\d")
}

; One stretch of literal text (between tokens) from a to b: date stretches
; first (longest match at a position wins, ties go to the earlier format),
; everything else split at white space into runs.
RecReviewScanPiece(text, a, b, dates, atoms) {
    n := StrLen(text)
    i := a, rs := 0
    while (i <= b) {
        prev := i > 1 ? SubStr(text, i - 1, 1) : ""
        best := 0, bestLen := 0
        if !RecReviewIsAlnum(prev) {
            for d in dates {
                L := StrLen(d.str)
                if (L > bestLen && i + L - 1 <= b && StrCompare(SubStr(text, i, L), d.str) = 0
                    && !RecReviewIsAlnum(i + L <= n ? SubStr(text, i + L, 1) : ""))
                    best := d, bestLen := L
            }
        }
        if best {
            if rs
                RecReviewAddRun(text, rs, i - 1, atoms), rs := 0
            atoms.Push({type: "date", pos: i, len: bestLen, text: SubStr(text, i, bestLen), fmt: best.fmt})
            i += bestLen
            continue
        }
        if RegExMatch(SubStr(text, i, 1), "^\s$") {
            if rs
                RecReviewAddRun(text, rs, i - 1, atoms), rs := 0
        } else if !rs
            rs := i
        i += 1
    }
    if rs
        RecReviewAddRun(text, rs, b, atoms)
}

; One run of non-space characters: leading ( [ " ' and trailing , ; : ! ? ) ] " '
; plus one trailing "." come off, then a trailing 's (straight or curly
; apostrophe, so "Smith's" is the word Smith); what is left is the word.
; Nothing left = not a word (and it doesn't separate words either). A word
; with no letter or digit ("-", "&"), one holding a brace, or one spelled
; like an item identity (num:, date:, whole:) is not offered -- it still
; separates the words around it.
RecReviewAddRun(text, rs, re, atoms) {
    seg := SubStr(text, rs, re - rs + 1)
    L := StrLen(seg)
    lead := 0
    while (lead < L && InStr("([`"'", SubStr(seg, lead + 1, 1)))
        lead += 1
    k := L
    trail := ",;:!?)]`"'"
    while (k > lead && InStr(trail, SubStr(seg, k, 1)))
        k -= 1
    if (k > lead && SubStr(seg, k, 1) = ".")
        k -= 1
    while (k > lead && InStr(trail, SubStr(seg, k, 1)))
        k -= 1
    if (k - lead >= 3 && RegExMatch(SubStr(seg, k - 1, 2), "^['\x{2019}][sS]$"))
        k -= 2
    if (k <= lead)
        return
    core := SubStr(seg, lead + 1, k - lead)
    lc := StrLower(core)
    if (!RegExMatch(core, "[\p{L}\p{N}]") || InStr(core, "{") || InStr(core, "}")
        || RegExMatch(lc, "^(num|date|whole):")) {
        atoms.Push({type: "other", pos: rs, len: L})
        return
    }
    atoms.Push({type: "word", pos: rs + lead, len: k - lead, core: core, id: lc})
}

; ---------- the model -----------------------------------------------------

; Everything about a step list the other functions need: the analysed
; slots and EVERY item (no cap), in order of first appearance.
RecReviewBuild(steps, today := "") {
    stamp := RecReviewToday(today)
    dates := RecReviewDateStrings(stamp)
    ; a day-first date is pre-ticked only when it can't be read month-first
    ; (day over 12): 10/11/2026 is also October 11, a fixed date
    dayFirstOk := Integer(SubStr(stamp, 7, 2)) > 12
    slots := RecReviewSlots(steps)
    all := [], byId := Map()
    numOrd := 0
    Add(it) {
        if byId.Has(it.id)
            return
        byId[it.id] := it
        all.Push(it)
    }
    for slot in slots {
        RecReviewAnalyze(slot, dates)
        if (slot.kind = "number") {
            numOrd += 1
            slot.numOrd := numOrd
            Add({id: "num:" numOrd, kind: "number", text: slot.value
                , plain: RegExReplace(slot.value, "\s+", " "), def: false})
            continue
        }
        if (slot.kind = "long" && !slot.hasToken) {
            flat := RegExReplace(slot.value, "\s+", " ")
            Add({id: "whole:" slot.value, kind: "whole", text: slot.value
                , plain: StrLen(flat) > 40 ? SubStr(flat, 1, 40) "…" : flat, def: false})
        }
        for a in slot.atoms {
            if (a.type = "date")
                Add({id: "date:" a.text, kind: "date", text: a.text, fmt: a.fmt
                    , plain: a.text "  (today's date)", def: SubStr(a.fmt, 1, 2) != "DD" || dayFirstOk})
            else if (a.type = "word" && slot.kind = "short")
                Add({id: a.id, kind: "word", text: a.core, plain: a.core, def: false})
        }
    }
    return {slots: slots, all: all}
}

; Captions that would read the same to Voice Access (case ignored) each
; get " (1st)", " (2nd)" ... in order; one equal to a button of the
; dialog gets " (typed)". Sets caption and suffix on each item.
RecReviewUniqueCaptions(items) {
    fixed := Map(), fixed.CaseSense := false
    for c in ["Save", "Keep Editing", "Keep every step exactly as recorded"]
        fixed[c] := true
    count := Map(), count.CaseSense := false
    for it in items
        count[it.plain] := (count.Has(it.plain) ? count[it.plain] : 0) + 1
    seen := Map(), seen.CaseSense := false
    for it in items {
        if (count[it.plain] > 1) {
            seen[it.plain] := (seen.Has(it.plain) ? seen[it.plain] : 0) + 1
            it.suffix := " (" RecReviewOrdinal(seen[it.plain]) ")"
        } else
            it.suffix := fixed.Has(it.plain) ? " (typed)" : ""
        it.caption := it.plain it.suffix
    }
}

; The check boxes to offer for a take. today = a YYYYMMDD... stamp ("" =
; now). Returns {items, more}: at most 18 items in order of first
; appearance — each {id, kind, caption, text, def} (def = ticked to start
; with: dates only, and a day-first date only when its day is over 12; a
; date item also has fmt) — and how many more there
; were; on garbage input, no items and more 0. (It also carries slots and
; all — every item, uncapped — which RecReviewGroups reads.)
RecReviewModel(steps, today := "") {
    try {
        b := RecReviewBuild(RecReviewCopySteps(steps), today)
        items := []
        for it in b.all {
            if (A_Index > 18)
                break
            items.Push(it)
        }
        RecReviewUniqueCaptions(items)
        return {items: items, more: Max(0, b.all.Length - 18), slots: b.slots, all: b.all}
    }
    return {items: [], more: 0, slots: [], all: []}
}

; ticked (a Map keyed by item id, or an Array parallel to model.items) as a
; Map id -> true.
RecReviewTickMap(model, ticked) {
    t := Map()
    try {
        if (ticked is Map) {
            for k, v in ticked
                if v
                    t[k] := true
        } else if (ticked is Array) {
            for i, v in ticked
                if (v && i <= model.items.Length)
                    t[model.items[i].id] := true
        }
    }
    return t
}

; ---------- groups ---------------------------------------------------------

; Groups plus where each one occurs: {groups, occ} with occ = [{slot, pos,
; len, key}] (positions in the slot's text).
RecReviewGroupsFull(model, tick) {
    groups := [], byKey := Map(), occ := []
    Add(slot, pos, len, key, text, kind) {
        if !byKey.Has(key) {
            byKey[key] := true
            groups.Push({key: key, text: text, kind: kind})
        }
        occ.Push({slot: slot, pos: pos, len: len, key: key})
    }
    for slot in model.slots {
        if (slot.kind = "number") {
            if tick.Has("num:" slot.numOrd)
                Add(slot, slot.valPos, slot.valLen, "num:" slot.numOrd, slot.value, "number")
            continue
        }
        if (slot.kind = "long") {
            if (!slot.hasToken && tick.Has("whole:" slot.value))
                Add(slot, slot.valPos, slot.valLen, "whole:" slot.value, slot.value, "whole")
            continue
        }
        if (slot.kind = "fixed")
            continue
        first := 0, last := 0
        ; (the slot is passed in: a for-loop variable can't be read from a
        ; nested function)
        Flush(sl) {
            if !first
                return
            t := SubStr(sl.text, first.pos, last.pos + last.len - first.pos)
            Add(sl, first.pos, last.pos + last.len - first.pos, RecReviewNorm(t), t, "words")
            first := 0, last := 0
        }
        for a in slot.atoms {
            if (a.type = "word" && tick.Has(a.id)) {
                if !first
                    first := a
                last := a
            } else
                Flush(slot)
        }
        Flush(slot)
    }
    return {groups: groups, occ: occ}
}

; The inputs the ticks make, in order of first appearance: [{key, text,
; kind}] — kind "words", "number" or "whole"; text as typed ("Smith, John");
; key = the text lower-cased with runs of spaces made one ("num:N" for the
; Nth number slot, "whole:" + the value for a whole value). The same key in
; several slots is one group. Empty array when nothing forms a group.
RecReviewGroups(model, ticked) {
    try return RecReviewGroupsFull(model, RecReviewTickMap(model, ticked)).groups
    return []
}

; The most inputs any ticks of model.items could make: per short slot, a run
; of offered words next to each other gives at most one group per two words
; (ticked runs need an unticked word between them); each number slot and each
; whole value one more. Returns that count (0 for garbage).
RecReviewMaxGroups(model) {
    n := 0
    try {
        offered := Map(), wholes := Map()
        for it in model.items
            offered[it.id] := true
        for slot in model.slots {
            if (slot.kind = "number") {
                n += offered.Has("num:" slot.numOrd) ? 1 : 0
            } else if (slot.kind = "long") {
                if (!slot.hasToken && offered.Has("whole:" slot.value) && !wholes.Has(slot.value))
                    wholes[slot.value] := true, n += 1
            } else if (slot.kind = "short") {
                run := 0
                for a in slot.atoms {
                    if (a.type = "word" && offered.Has(a.id))
                        run += 1
                    else
                        n += Ceil(run / 2), run := 0
                }
                n += Ceil(run / 2)
            }
        }
    }
    return n
}

; ---------- names ----------------------------------------------------------

; One default name per group: numbers "Amount 1", "Amount 2" ...; the first
; other group "Client", later ones "Value N" (N = its place among the
; non-number groups). A name in taken (any case), used by an earlier group,
; or equal to a group's own value moves on to the next in its series
; ("Client" taken -> "Value 1"). Returns an array of names, parallel to
; groups (empty for garbage).
RecReviewDefaultNames(groups, taken := []) {
    names := []
    try {
        used := Map(), used.CaseSense := false
        if (taken is Array) {
            for t in taken
                if !IsObject(t) && Trim(t) != ""
                    used[Trim(t)] := true
        } else if (taken is Map) {
            for t in taken
                if !IsObject(t) && Trim(t) != ""
                    used[Trim(t)] := true
        }
        vals := Map()
        for g in groups
            try vals[RecReviewNorm(g.text)] := true
        Free(nm) => !used.Has(nm) && !vals.Has(RecReviewNorm(nm))
        numN := 0, othN := 0
        for g in groups {
            kind := ""
            try kind := g.kind
            if (kind = "number") {
                numN += 1, k := numN
                while !Free(nm := "Amount " k)
                    k += 1
            } else {
                othN += 1
                if (othN = 1 && Free("Client"))
                    nm := "Client"
                else {
                    k := othN
                    while !Free(nm := "Value " k)
                        k += 1
                }
            }
            used[nm] := true
            names.Push(nm)
        }
    }
    return names
}

; A group's typed name: names is an Array parallel to groups or a Map from
; group key to name. Trimmed; "" when none.
RecReviewNameOf(names, groups, i) {
    v := ""
    try {
        if (names is Array)
            v := names.Has(i) ? names[i] : ""
        else if (names is Map && names.Has(groups[i].key))
            v := names[groups[i].key]
    }
    return Trim(RecReviewStr(v))
}

; The values a name must not be: every group's text and every ticked
; word item's word, compared as RecReviewNorm does.
RecReviewValueSet(groups, items, tick) {
    vals := Map()
    try for g in groups
        vals[RecReviewNorm(g.text)] := true
    try for it in items
        if (it.kind = "word" && tick.Has(it.id))
            vals[RecReviewNorm(it.text)] := true
    return vals
}

; The first problem with the names, groups in order (names trimmed first),
; as one sentence, or "" when they are all fine. A sentence that repeats a
; name quotes at most its first 20 characters (then "…"), so it fits the
; dialog's message line. badIndex = that group's index (0 when none).
; defined = an array of the names the workflow's own steps make (a waitfile,
; capture, set or collect name, ...): a typed name equal to one of them,
; without case, is refused — the typed value would quietly become that
; other value (a file path, for instance). A name the workflow only ASKS
; for is not in it: typing that name again reuses the input.
RecReviewCheckNames(groups, names, items, ticked, &badIndex := 0, defined := "") {
    badIndex := 0
    try {
        tick := RecReviewTickMap({items: items}, ticked)
        vals := RecReviewValueSet(groups, items, tick)
        made := RecReviewNameSet(defined)
        nm := []
        for i, g in groups
            nm.Push(RecReviewNameOf(names, groups, i))
        for i, g in groups {
            n := nm[i]
            badIndex := i
            if (n = "")
                return "Give every ticked value a short name — you'll be asked for it by that name."
            if RegExMatch(n, "[{}|]")
                return "A name can't contain { } or |."
            if (StrLen(n) > 40)
                return "Keep each name short — 40 characters at most."
            q := StrLen(n) > 20 ? SubStr(n, 1, 20) "…" : n
            if WfIsBuiltinName(n)
                return '"' q '" already means something to VoiceKit — pick another name.'
            if made.Has(n)
                return '"' q '" is already a value this workflow makes itself — pick another name.'
            for j, other in nm
                if (j != i && StrLower(other) == StrLower(n))
                    return 'Two values are both called "' q '" — give each its own name.'
            if vals.Has(RecReviewNorm(n))
                return "A name can't be the value itself — call it what it is, like Client."
        }
    }
    badIndex := 0
    return ""
}

; The names in an array, as a caseless Map (anything that is not an array,
; and any entry that is not a non-blank string, is left out).
RecReviewNameSet(list) {
    m := Map()
    m.CaseSense := false
    try {
        if (list is Array)
            for v in list
                if (!IsObject(v) && Trim(RecReviewStr(v)) != "")
                    m[Trim(RecReviewStr(v))] := true
    }
    return m
}

; The name each group will really get: its typed name when that passes
; every check (and no earlier group has it), else its default name —
; defaults chosen around the typed names that stay, taken and defined.
RecReviewResolveNames(groups, names, items, tick, taken := [], defined := []) {
    vals := RecReviewValueSet(groups, items, tick)
    made := RecReviewNameSet(defined)
    kept := [], usedU := Map(), usedU.CaseSense := false
    for i, g in groups {
        n := RecReviewNameOf(names, groups, i)
        ok := n != "" && !RegExMatch(n, "[{}|]") && StrLen(n) <= 40 && !WfIsBuiltinName(n)
            && !vals.Has(RecReviewNorm(n)) && !usedU.Has(n) && !made.Has(n)
        kept.Push(ok ? n : "")
        if ok
            usedU[n] := true
    }
    takenAll := []
    if (taken is Array)
        for t in taken
            takenAll.Push(t)
    if (defined is Array)
        for t in defined
            takenAll.Push(t)
    for n in kept
        if (n != "")
            takenAll.Push(n)
    defs := RecReviewDefaultNames(groups, takenAll)
    out := []
    for i, n in kept
        out.Push(n != "" ? n : defs[i])
    return out
}

; ---------- applying ---------------------------------------------------------

; Apply with what it decided: {steps, groups, names} (names parallel to
; groups — the inputs the steps now ask for).
RecReviewApplyFull(steps, ticked, names, today := "", taken := [], defined := []) {
    out := RecReviewCopySteps(steps)
    b := RecReviewBuild(out, today)
    model := {slots: b.slots, items: b.all}
    tick := RecReviewTickMap(model, ticked is Map ? ticked : Map())
    gf := RecReviewGroupsFull(model, tick)
    nm := RecReviewResolveNames(gf.groups, names, b.all, tick, taken, defined)
    nameOf := Map()
    for i, g in gf.groups
        nameOf[g.key] := nm[i]
    spans := Map()                      ; slot object -> [{pos, len, rep}]
    AddSpan(slot, pos, len, rep) {
        if !spans.Has(slot)
            spans[slot] := []
        spans[slot].Push({pos: pos, len: len, rep: rep})
    }
    for o in gf.occ
        AddSpan(o.slot, o.pos, o.len, "{{" nameOf[o.key] "}}")
    for slot in b.slots {
        if (slot.kind = "number")
            continue
        if (slot.kind = "long" && !slot.hasToken && tick.Has("whole:" slot.value))
            continue                    ; the whole value is replaced already
        for a in slot.atoms
            if (a.type = "date" && tick.Has("date:" a.text))
                AddSpan(slot, a.pos, a.len, RecReviewDateToken(a.fmt))
    }
    for slot, list in spans {
        ; right to left, so earlier positions stay valid
        sorted := RecReviewSortSpans(list)
        t := slot.text
        i := sorted.Length
        while (i >= 1) {
            sp := sorted[i]
            t := SubStr(t, 1, sp.pos - 1) sp.rep SubStr(t, sp.pos + sp.len)
            i -= 1
        }
        v := RecReviewStr(out[slot.si][slot.field])
        out[slot.si][slot.field] := SubStr(v, 1, slot.off) t SubStr(v, slot.off + StrLen(slot.text) + 1)
    }
    return {steps: out, groups: gf.groups, names: nm}
}

RecReviewSortSpans(list) {
    a := []
    for sp in list {
        j := a.Length + 1
        while (j > 1 && a[j - 1].pos > sp.pos)
            j -= 1
        a.InsertAt(j, sp)
    }
    return a
}

; New steps with the ticks written in: every occurrence of every group
; becomes {{Name}}, every ticked date stretch its date token, and every
; other character stays exactly as it was. The model and groups are rebuilt
; from steps itself, so any step list works. ticked = a Map keyed by item
; id (a word by its lower-cased word, "date:" + its text, "num:" + the
; number slot's place, "whole:" + its text); names = a Map from group key
; to name (a group without a usable name gets its default; a name in
; defined, the names the workflow's own steps make, is not usable). Returns the new
; step list — equal to the input when nothing is ticked; a copy of the input
; if anything goes wrong; a non-array input comes back as it is.
RecReviewApply(steps, ticked, names, today := "", taken := [], defined := []) {
    if !(steps is Array)
        return IsSet(steps) ? steps : ""
    try return RecReviewApplyFull(steps, ticked, names, today, taken, defined).steps
    return RecReviewCopySteps(steps)
}

; A ticked word that is still in the steps after Apply: in a field that is
; not a slot (a window title, a clicked element's name, the fixed folders of
; a movefile), in a long text, or in a slot a Backspace follows. Ticked
; words are tried in item order; the first one found anywhere (whole word,
; any case, {{tokens}} ignored) gives the sentence
;   "<word>" is still in N steps that weren't changed — click Keep Editing
;   to change those by hand.
; (the word cut to 20 characters + "…"). Returns "" when every ticked word
; was replaced, or for garbage.
RecReviewLeftoverNote(steps, ticked, today := "") {
    try {
        if !(steps is Array) || !(ticked is Map)
            return ""
        b := RecReviewBuild(RecReviewCopySteps(steps), today)
        tick := RecReviewTickMap({items: b.all}, ticked)
        applied := RecReviewApplyFull(steps, ticked, Map(), today).steps
        for it in b.all {
            if (it.kind != "word" || !tick.Has(it.id))
                continue
            rx := "i)(?<![\p{L}\p{N}])" RegExReplace(it.text, "[\\.*?+^$|()\[\]{}/#-]", "\$0") "(?![\p{L}\p{N}])"
            n := 0
            for st in applied {
                if !(st is Array)
                    continue
                loop st.Length - 1 {
                    v := RegExReplace(RecReviewStr(st[A_Index + 1]), "\{\{[^{}]*\}\}", " ")
                    if RegExMatch(v, rx) {
                        n += 1
                        break
                    }
                }
            }
            if !n
                continue
            w := StrLen(it.text) > 20 ? SubStr(it.text, 1, 20) "…" : it.text
            return n = 1
                ? '"' w '" is still in 1 step that wasn' "'" 't changed — click Keep Editing to change it by hand.'
                : '"' w '" is still in ' n ' steps that weren' "'" 't changed — click Keep Editing to change those by hand.'
        }
    }
    return ""
}

; ============================================================
;  The dialog
; ============================================================

; One value of the options object (a missing one is def).
RecReviewOpt(opts, name, def) {
    try {
        if (opts is Map)
            return opts.Has(name) ? opts[name] : def
        if IsObject(opts) && opts.HasOwnProp(name)
            return opts.%name%
    }
    return def
}

; The width text takes in a control, in the control's own font, in screen
; pixels. prefix = true for a control that reads & as an underline marker.
RecReviewTextWidth(hCtl, text, prefix := false) {
    hdc := DllCall("GetDC", "ptr", hCtl, "ptr")
    hf := DllCall("SendMessage", "ptr", hCtl, "uint", 0x31, "ptr", 0, "ptr", 0, "ptr")   ; WM_GETFONT
    old := hf ? DllCall("SelectObject", "ptr", hdc, "ptr", hf, "ptr") : 0
    rc := Buffer(16, 0)
    ; DT_CALCRECT | DT_SINGLELINE (| DT_NOPREFIX)
    DllCall("DrawText", "ptr", hdc, "str", text, "int", -1, "ptr", rc, "uint", 0x400 | 0x20 | (prefix ? 0 : 0x800))
    if old
        DllCall("SelectObject", "ptr", hdc, "ptr", old)
    DllCall("ReleaseDC", "ptr", hCtl, "ptr", hdc)
    return NumGet(rc, 8, "int") - NumGet(rc, 0, "int")
}

; A control's client width in screen pixels.
RecReviewCtlWidth(hCtl) {
    rc := Buffer(16, 0)
    DllCall("GetClientRect", "ptr", hCtl, "ptr", rc)
    return NumGet(rc, 8, "int")
}

; text cut (with "…") until it fits room pixels in the control; suffix is
; kept whole after the cut. prefix as in RecReviewTextWidth.
RecReviewFit(hCtl, text, suffix, room, prefix := false) {
    Esc(s) => prefix ? StrReplace(s, "&", "&&") : s
    if (RecReviewTextWidth(hCtl, Esc(text suffix), prefix) <= room)
        return Esc(text suffix)
    k := StrLen(text)
    while (k > 1) {
        k -= 1
        s := Esc(SubStr(text, 1, k) "…" suffix)
        if (RecReviewTextWidth(hCtl, s, prefix) <= room)
            return s
    }
    return Esc(SubStr(text, 1, 1) "…" suffix)
}

; The "Recording Finished" window: how many steps, what was tidied, which
; words change each run (and what to call them), the workflow's name when
; it has none yet, and "keep every step exactly as recorded".
;   ownerHwnd  the window it belongs to (disabled while it is up), or 0
;   opts       {tidy, raw, summary, notes, rawOnly, needName, nameHint, taken,
;              defined, today, validateName}
;              notes    an array of plain sentences (what the recorder
;                       changed or couldn't), shown under the summary in a
;                       read-only box three lines high that scrolls; left
;                       out when there are none
;              rawOnly  true: the take was recorded as raw input, so there
;                       is nothing to keep "exactly" — the Keep every step
;                       exactly as recorded box is left out
;              defined  an array of the names the workflow's own steps make;
;                       a value can't be given one of them (see
;                       RecReviewCheckNames)
; Returns {action, steps, name, keptRaw, inputs}: action "save" or "edit";
; steps = the take to keep with the ticks written in (the raw take exactly
; as recorded when "keep exactly" is ticked: no ticks apply to it, see
; below); name = the trimmed workflow name as typed in the box ("" when not
; asked; also given back on "edit", so the caller can offer it again --
; the caller turns it into the spoken phrase with CleanPhrase, which the
; "You'll say" line shows); keptRaw = true when "keep exactly" was ticked;
; inputs = the names the steps now ask for. Never throws: if it cannot
; show, action "edit" with tidy unchanged.
;
; While "Keep every step exactly as recorded" is ticked, the value check
; boxes are unticked and greyed and the name rows hidden: ticks made against
; the tidied take can't be carried onto the raw one (its typing may still be
; in pieces, with Backspaces), so an exact recording keeps every value as
; typed. Unticking it brings the ticks back.
RecReviewDialog(ownerHwnd, opts) {
    tidy := RecReviewOpt(opts, "tidy", [])
    if !(tidy is Array)
        tidy := []
    try {
        r := RecReviewDialogRun(ownerHwnd, opts, tidy)
        if IsObject(r)
            return r
    }
    return {action: "edit", steps: RecReviewCopySteps(tidy), name: "", keptRaw: false, inputs: []}
}

RecReviewDialogRun(ownerHwnd, opts, tidy) {
    raw := RecReviewOpt(opts, "raw", tidy)
    if !(raw is Array)
        raw := tidy
    summary := RecReviewStr(RecReviewOpt(opts, "summary", ""))
    needName := RecReviewOpt(opts, "needName", false) ? true : false
    nameHint := RecReviewStr(RecReviewOpt(opts, "nameHint", ""))
    taken := RecReviewOpt(opts, "taken", [])
    if !(taken is Array)
        taken := []
    defined := RecReviewOpt(opts, "defined", [])
    if !(defined is Array)
        defined := []
    notes := []
    nl := RecReviewOpt(opts, "notes", [])
    if (nl is Array)
        for v in nl
            if ((v is String) && Trim(v) != "")
                notes.Push(Trim(v))
    rawOnly := RecReviewOpt(opts, "rawOnly", false) ? true : false
    ; one "today" for the whole dialog: a dialog left open over midnight
    ; must save what it showed
    today := RecReviewToday(RecReviewOpt(opts, "today", ""))
    validateName := RecReviewOpt(opts, "validateName", "")
    if !(IsObject(validateName) && HasMethod(validateName, "Call"))
        validateName := ""
    owner := 0
    try owner := (ownerHwnd && WinExist("ahk_id " ownerHwnd)) ? ownerHwnd : 0

    model := RecReviewModel(tidy, today)
    items := model.items
    ticked := Map()
    for it in items
        if it.def
            ticked[it.id] := true
    userNames := Map()                  ; group key -> the name the user typed
    groups := []
    rowKeys := []
    shown := []                         ; the name Refill last wrote in each row
    result := ""
    done := false
    filling := false
    MSG_SEVEN := "At most 6 values can change each run — untick one first."
    MSG_EXACT := "Every value stays as typed — untick Keep every step exactly as recorded to choose values."
    exact := false                      ; "keep exactly" is ticked

    ; ---- build (all sizes in the dialog's own units, 100% = pixels) ----
    d := Gui("+AlwaysOnTop -MinimizeBox" (owner ? " +Owner" owner : ""), "Recording Finished")
    d.SetFont("s10", "Segoe UI")
    W := 640, M := 16, CW := 300, C2 := M + CW + 8
    MAXH := 636                         ; the client area a 680-pixel-high screen leaves under the title bar
    y := 10
    d.SetFont("s10 bold")
    txCount := d.AddText("x" M " y" y " w" (W - 2 * M) " h20 +0x80", "")
    d.SetFont("s10 norm")
    txSum := d.AddText("x" M " y" (y + 22) " w" (W - 2 * M) " h38 +0x80", "")
    y += 22 + 38 + 6
    edNotes := 0
    if notes.Length {
        ; read-only and without a caption of its own: nothing new to click,
        ; and a screen reader or Voice Access can still read it
        txt := ""
        for i, v in notes
            txt .= (i > 1 ? "`r`n" : "") v
        edNotes := d.AddEdit("x" M " y" (y - 4) " w" (W - 2 * M) " r3 ReadOnly Multi VScroll -WantReturn", txt)
        edNotes.GetPos(, , , &nh)
        y += nh + 2
    }
    cbs := [], rowLbl := [], rowEd := [], txAsk := 0, txMore := 0, txTick := 0
    if items.Length {
        d.SetFont("s10 bold")
        d.AddText("x" M " y" y " w" (W - 2 * M) " h20", "What changes each time you run this?")
        d.SetFont("s10 norm")
        txTick := d.AddText("x" M " y" (y + 22) " w" (W - 2 * M) " h20"
            , "Tick the words that will be different next time. Leave the rest.")
        y += 22 + 24
        ; two columns, or three when two would make the window taller than a
        ; 680-pixel screen (a long list of words plus three lines of notes):
        ; what follows the boxes is known before they are placed
        nRows := Min(6, RecReviewMaxGroups(model))
        after := (model.more > 0 ? 20 : 0) + 4 + (nRows ? 22 + nRows * 28 : 0) + 6
            + (needName ? 34 : 0) + 76
        cols := (y + Ceil(items.Length / 2) * 20 + after > MAXH) ? 3 : 2
        ICW := (W - 2 * M - (cols - 1) * 8) // cols
        perCol := Ceil(items.Length / cols)
        for k, it in items {
            col := (k - 1) // perCol
            r := k - 1 - col * perCol
            cb := d.AddCheckBox("x" (M + col * (ICW + 8)) " y" (y + r * 20) " w" ICW " h20"
                . (ticked.Has(it.id) ? " Checked" : ""), "")
            cbs.Push(cb)
        }
        y += perCol * 20
        if (model.more > 0) {
            txMore := d.AddText("x" M " y" y " w" (W - 2 * M) " h20"
                , "…and " model.more " more. Click Keep Editing to change those by hand.")
            y += 20
        }
        y += 4
        ; the name rows, all made up front: as many as any ticks could ever
        ; need (a date never asks; at most 6), so the dialog doesn't carry
        ; empty space it can never fill
        if nRows {
            txAsk := d.AddText("x" M " y" y " w" (W - 2 * M) " h20 Hidden", "Each run will ask for:")
            y += 22
            loop nRows {
                rowLbl.Push(d.AddText("x" M " y" (y + 4) " w" CW " h20 Hidden +0x80", ""))
                rowEd.Push(d.AddEdit("x" C2 " y" y " w" CW " h26 Hidden"))
                y += 28
            }
        }
        y += 6
    }
    edName := 0, txSay := 0
    if needName {
        d.AddText("x" M " y" (y + 4) " w64 h20", "Name it:")
        edName := d.AddEdit("x" (M + 68) " y" y " w230 h26", nameHint)
        txSay := d.AddText("x" (M + 310) " y" (y + 4) " w" (W - 2 * M - 310) " h20 +0x80", "")
        y += 26 + 8
    }
    ; the message line sits to the right of the keep box and the buttons:
    ; three lines without making the dialog taller
    cbKeep := 0, by := y
    if !rawOnly {
        cbKeep := d.AddCheckBox("x" M " y" y " w256 h20", "Keep every step exactly as recorded")
        by := y + 31
    }
    btnSave := d.AddButton("x" M " y" by " w110 h31 Default", "Save")
    btnEdit := d.AddButton("x" (M + 118) " y" by " w130 h31", "Keep Editing")
    txMsg := d.AddText("x" (M + 266) " y" y " w" (W - 2 * M - 266) " h66 +0x80", "")
    y += 28 + 38 + 10
    H := y

    ; ---- every hwnd captured before Show (the dialog-lifetime rule) ----
    hwnd := d.Hwnd
    hCbs := []
    for cb in cbs
        hCbs.Push(cb.Hwnd)
    hRowLbl := [], hRowEd := []
    for c in rowLbl
        hRowLbl.Push(c.Hwnd)
    for c in rowEd
        hRowEd.Push(c.Hwnd)
    hSay := txSay ? txSay.Hwnd : 0
    hName := edName ? edName.Hwnd : 0
    hMsg := txMsg.Hwnd
    hCount := txCount.Hwnd, hSum := txSum.Hwnd
    hAsk := txAsk ? txAsk.Hwnd : 0

    ; check-box captions: escaped, cut to fit the column, still unique
    glyph := DllCall("GetSystemMetrics", "int", 71) + Round(6 * A_ScreenDPI / 96)
    caps := []
    for k, it in items {
        room := RecReviewCtlWidth(hCbs[k]) - glyph
        caps.Push(RecReviewFit(hCbs[k], it.plain, it.suffix, room, true))
    }
    loop 2 {                            ; a cut can make two captions alike
        cnt := Map(), cnt.CaseSense := false
        for c in caps
            cnt[c] := (cnt.Has(c) ? cnt[c] : 0) + 1
        seen := Map(), seen.CaseSense := false, again := false
        for k, c in caps {
            if (cnt[c] < 2)
                continue
            seen[c] := (seen.Has(c) ? seen[c] : 0) + 1
            room := RecReviewCtlWidth(hCbs[k]) - glyph
            caps[k] := RecReviewFit(hCbs[k], items[k].plain
                , items[k].suffix " (" RecReviewOrdinal(seen[c]) ")", room, true)
            again := true
        }
        if !again
            break
    }
    for k, cb in cbs
        cb.Text := caps[k]

    ; ---- behaviour ----
    Alive() => !done && WinExist("ahk_id " hwnd)

    ShowCounts() {
        keep := false
        try keep := cbKeep ? cbKeep.Value : false
        n := keep ? raw.Length : tidy.Length
        txCount.Value := "Recorded " n " step" (n = 1 ? "" : "s") "."
        txSum.Value := keep ? "Kept exactly as recorded." : summary
    }

    ; The names on show: what the user typed for a group, else its default
    ; (chosen around the typed names in use and taken).
    CurrentNames() {
        tk := []
        for t in taken
            tk.Push(t)
        for t in defined
            tk.Push(t)
        for g in groups
            if userNames.Has(g.key)
                tk.Push(userNames[g.key])
        defs := RecReviewDefaultNames(groups, tk)
        out := []
        for i, g in groups
            out.Push(userNames.Has(g.key) ? userNames[g.key] : defs[i])
        return out
    }

    Refill() {
        groups := exact ? [] : RecReviewGroups(model, ticked)
        names := CurrentNames()
        labels := []
        for g in groups {
            t := RegExReplace(g.text, "\s+", " ")
            labels.Push(StrLen(t) > 28 ? SubStr(t, 1, 28) "…" : t)
        }
        cnt := Map(), cnt.CaseSense := false
        for l in labels
            cnt[l] := (cnt.Has(l) ? cnt[l] : 0) + 1
        seen := Map(), seen.CaseSense := false
        rowKeys := []
        shown := []
        loop rowEd.Length
            shown.Push("")
        filling := true
        try {
            for i, ed in rowEd {
                if (i <= groups.Length) {
                    l := labels[i]
                    suf := ""
                    if (cnt[l] > 1) {
                        seen[l] := (seen.Has(l) ? seen[l] : 0) + 1
                        suf := " (" RecReviewOrdinal(seen[l]) ")"
                    }
                    room := RecReviewCtlWidth(hRowLbl[i]) - 2
                    full := '"' l '"' suf " call it"
                    if (RecReviewTextWidth(hRowLbl[i], full) > room) {
                        ; cut the quoted value until the row fits
                        k := StrLen(l)
                        while (k > 1) {
                            k -= 1
                            full := '"' SubStr(l, 1, k) '…"' suf " call it"
                            if (RecReviewTextWidth(hRowLbl[i], full) <= room)
                                break
                        }
                    }
                    rowLbl[i].Value := full
                    if (ed.Value != names[i])
                        ed.Value := names[i]
                    shown[i] := names[i]
                    rowLbl[i].Visible := true
                    ed.Visible := true
                    rowKeys.Push(groups[i].key)
                } else {
                    rowLbl[i].Visible := false
                    ed.Visible := false
                    rowLbl[i].Value := ""
                }
            }
            if txAsk
                txAsk.Visible := groups.Length > 0
        } finally
            filling := false
    }

    ; The message line when nothing is being refused: a ticked word still
    ; left in the steps, or why the boxes are greyed.
    ShowNote() {
        txMsg.Value := exact ? MSG_EXACT : RecReviewLeftoverNote(tidy, ticked, today)
    }

    OnTick(k, *) {
        Critical
        if !Alive()
            return
        try {
            if exact {
                cbs[k].Value := 0       ; greyed while keeping exactly
                return
            }
            id := items[k].id
            now := cbs[k].Value ? true : false
            before := Map()
            for g in groups
                before[g.key] := true
            if now
                ticked[id] := true
            else if ticked.Has(id)
                ticked.Delete(id)
            if (RecReviewGroups(model, ticked).Length > 6) {
                ; undo the change: a seventh input is refused
                if now
                    ticked.Delete(id)
                else
                    ticked[id] := true
                cbs[k].Value := now ? 0 : 1
                txMsg.Value := MSG_SEVEN
                return
            }
            Refill()
            ShowNote()
            if now {
                for i, g in groups {
                    if !before.Has(g.key) {
                        ; a new input: its name box, name selected, so
                        ; saying a name replaces the default
                        rowEd[i].Focus()
                        DllCall("SendMessage", "ptr", hRowEd[i], "uint", 0xB1, "ptr", 0, "ptr", -1)
                        break
                    }
                }
            }
        }
    }

    OnRowChange(i, *) {
        Critical
        if (filling || !Alive())
            return
        try {
            if (i > rowKeys.Length)
                return
            v := rowEd[i].Value
            if (v == shown[i])
                return                  ; the default Refill wrote, not typed
            shown[i] := ""
            if (Trim(v) = "")
                (userNames.Has(rowKeys[i]) && userNames.Delete(rowKeys[i]))
            else
                userNames[rowKeys[i]] := v
            ; the other rows' default names move out of the way of what the user
            ; typed (a typed "Client" sends the default Client on to Value 1)
            cur := CurrentNames()
            filling := true
            try {
                for j, key in rowKeys {
                    if (j = i || userNames.Has(key) || rowEd[j].Value == cur[j])
                        continue
                    rowEd[j].Value := cur[j]
                    shown[j] := cur[j]
                }
            } finally
                filling := false
        }
    }

    ; The phrase the user will say: the name as the Studio cleans it (CleanPhrase
    ; in lib\_Common.ahk; the name itself if that isn't loaded).
    Phrase(v) {
        try return WfCommonFn("CleanPhrase")(v)
        return Trim(v)
    }

    ; The dim line under the name: what the user will say to run it.
    UpdateSay() {
        try {
            v := Phrase(edName.Value)
            room := RecReviewCtlWidth(hSay) - 2
            txSay.Value := v = "" ? "" : RecReviewFit(hSay, "You'll say: open " v, "", room)
        }
    }

    OnNameChange(*) {
        Critical
        if Alive()
            UpdateSay()
    }

    OnKeep(*) {
        Critical
        if !Alive()
            return
        try {
            exact := (cbKeep && cbKeep.Value) ? true : false
            for k, cb in cbs {
                cb.Value := (!exact && ticked.Has(items[k].id)) ? 1 : 0
                cb.Enabled := !exact
            }
            ShowCounts()
            Refill()
            ShowNote()
        }
    }

    ; The names typed in the rows, as a Map group key -> name.
    RowNames() {
        m := Map()
        for i, key in rowKeys
            try m[key] := rowEd[i].Value
        return m
    }

    Finish(action) {
        if done
            return
        keep := exact, nm := ""
        if needName
            try nm := Trim(edName.Value)
        if keep {
            result := {action: action, steps: RecReviewCopySteps(raw), name: nm, keptRaw: true, inputs: []}
        } else {
            try {
                r := RecReviewApplyFull(tidy, ticked, RowNames(), today, taken, defined)
                result := {action: action, steps: r.steps, name: nm, keptRaw: false, inputs: r.names}
            } catch
                result := {action: "edit", steps: RecReviewCopySteps(tidy), name: nm, keptRaw: false, inputs: []}
        }
        done := true
        try d.Destroy()
    }

    OnSave(*) {
        Critical
        if !Alive()
            return
        try {
            names := []
            for i, key in rowKeys
                names.Push(rowEd[i].Value)
            bad := 0
            msg := RecReviewCheckNames(groups, names, items, ticked, &bad, defined)
            if (msg != "") {
                txMsg.Value := msg
                if (bad >= 1 && bad <= rowEd.Length) {
                    rowEd[bad].Focus()
                    DllCall("SendMessage", "ptr", hRowEd[bad], "uint", 0xB1, "ptr", 0, "ptr", -1)
                }
                return
            }
            if needName {
                nm := Trim(edName.Value)
                if (Phrase(nm) = "") {
                    txMsg.Value := "Give it a name — that's what you'll say to run it."
                    edName.Focus()
                    return
                }
                if validateName {
                    why := ""
                    try why := RecReviewStr(validateName.Call(nm))
                    catch               ; an unchecked name never saves
                        why := "That name couldn't be checked — try another name, or click Keep Editing."
                    if !Alive()
                        return
                    if (why != "") {
                        txMsg.Value := why
                        edName.Focus()
                        DllCall("SendMessage", "ptr", hName, "uint", 0xB1, "ptr", 0, "ptr", -1)
                        return
                    }
                }
            }
            Finish("save")
        } catch {
            ; never leave the user stuck: an unexpected failure keeps editing
            Finish("edit")
        }
    }

    OnEdit(*) {
        Critical
        try Finish("edit")
        catch
            done := true
        return 0
    }

    for k, cb in cbs
        cb.OnEvent("Click", OnTick.Bind(k))
    for i, ed in rowEd
        ed.OnEvent("Change", OnRowChange.Bind(i))
    if edName
        edName.OnEvent("Change", OnNameChange)
    if cbKeep
        cbKeep.OnEvent("Click", OnKeep)
    btnSave.OnEvent("Click", OnSave)
    btnEdit.OnEvent("Click", OnEdit)
    d.OnEvent("Escape", OnEdit)
    d.OnEvent("Close", OnEdit)

    ShowCounts()
    Refill()
    ShowNote()
    if edName
        UpdateSay()
    dims := []
    for c in [txSum, txTick, txMore, txSay]
        if IsObject(c)
            dims.Push(c)
    ThemeShowModal(d, owner, dims, edName ? edName : 0, "w" W " h" H)
    if !IsObject(result) {
        ; closed some other way: keep editing, with the ticks
        r := RecReviewApplyFull(tidy, ticked, Map(), today, taken, defined)
        result := {action: "edit", steps: r.steps, name: "", keptRaw: false, inputs: r.names}
    }
    return result
}
