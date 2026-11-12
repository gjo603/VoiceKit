#Requires AutoHotkey v2.0
; ============================================================
;  lib\RecTidy.ahk -- cleans the steps of ONE recording take.
;
;  A recording is written down literally: every Alt+Tab, every window the
;  mouse passed over on its way somewhere, every typo and its Backspace, the
;  pause while the user reached for the mouse. Played back, most of that is
;  noise -- or worse (Alt+Tab goes to whatever window happens to be next).
;  RecTidy(steps, meta, ctx) removes that noise and says in one plain
;  sentence what it removed.
;
;  Pure: includes nothing, needs nothing, never throws, never touches the
;  disk, the clipboard, a window or a global, and never changes the arrays it
;  is given (it works on copies). If anything inside goes wrong it hands the
;  take back untouched -- never half cleaned.
;
;  Privacy: the steps hold what the user typed (client data). Nothing here
;  writes any of it anywhere; it only lives in the returned arrays.
;
;  The rules, applied in this order, the whole sequence repeated until a full
;  pass changes nothing (at most 8 passes), so tidying a tidied take changes
;  nothing:
;    1. Alt+Tab / Win+Tab / Win+1..9 presses go when the recorder wrote a
;       focus step right after them (that step already names the window that
;       was meant). Without one -- two windows of the same program, a remote
;       desktop -- the key press is the only record of the switch and stays.
;    2. Typing: Backspaces right after a typed text, when more typing
;       follows them, are folded into it, and typed text split by a short
;       pause is joined back together.
;    3. Windows only passed through (a window switch with nothing done there)
;       go; a window that comes straight back is not switched to twice.
;    4. Pauses next to each other become one pause.
;    5. Pauses before the take's first step and after its last action go
;       (and the getting-ready pause after a window that was already in
;       front when recording started).
;
;  Step = [type, a, b, c]; a missing field reads as "". Every name here starts
;  RecTidy (functions and variables share one namespace in AutoHotkey v2).
; ============================================================

; Clean one take. steps = that take's steps in order; meta = "" or an array
; parallel to steps whose items are "" or {tick, hwnd} (when the input
; happened, the window it was aimed at); ctx = "" or {stopTick, startTick} (A_TickCount when Stop / Record was
; pressed; either may be missing).
; Returns {steps, meta, counts, summary, changed}.
RecTidy(steps, meta := "", ctx := "") {
    try {
        if !(steps is Array)
            return RecTidyUntouched(steps, meta)
        hasMeta := RecTidyMetaOk(steps, meta)
        ents := RecTidyWrap(steps, hasMeta ? meta : "")
        counts := RecTidyNewCounts()
        changed := false
        loop 8 {
            pass := 0
            r := RecTidyDoSwitchKeys(ents), ents := r.ents, pass += r.n
            counts["switchKeys"] += r.n
            r := RecTidyDoCorrections(ents), ents := r.ents, pass += r.hits
            counts["corrections"] += r.n
            r := RecTidyDoJoin(ents), ents := r.ents, pass += r.n
            counts["joined"] += r.n
            r := RecTidyDoPassThrough(ents, ctx), ents := r.ents, pass += r.n
            counts["switches"] += r.n
            r := RecTidyDoRejoin(ents), ents := r.ents, pass += r.n
            r := RecTidyDoWaits(ents), ents := r.ents, pass += r.n
            r := RecTidyDoEdgePauses(ents, ctx), ents := r.ents, pass += r.n
            counts["pauses"] += r.n
            if !pass
                break
            changed := true
        }
        out := RecTidyUnwrap(ents, hasMeta)
        return {steps: out.steps, meta: out.meta, counts: counts,
            summary: changed ? RecTidySummary(counts) : "", changed: changed}
    } catch {
        return RecTidyUntouched(steps, meta)
    }
}

; The sentence for a set of counts: "" when every count is 0, else
; "Tidied up: " + the non-zero parts + ".".
RecTidySummary(counts) {
    defs := [["switches", "window switch", "window switches", " you only passed through"]
           , ["switchKeys", "Alt+Tab or Windows-key press", "Alt+Tab or Windows-key presses", ""]
           , ["corrections", "typing correction", "typing corrections", ""]
           , ["joined", "split piece", "split pieces", " of typing joined"]
           , ["pauses", "pause", "pauses", " at the start or end"]]
    parts := []
    for d in defs {
        n := 0
        try n := counts[d[1]]
        if !IsInteger(n) || n <= 0
            continue
        parts.Push(n " " (n = 1 ? d[2] : d[3]) d[4])
    }
    if !parts.Length
        return ""
    s := parts[1]
    loop parts.Length - 1
        s .= (A_Index = parts.Length - 1 ? " and " : ", ") parts[A_Index + 1]
    return "Tidied up: " s "."
}

; ---- the rules, one at a time ------------------------------------------
; Each RecTidyRule* applies ONE rule once (a rule that feeds itself, like the
; Backspace fold, runs until it settles) and returns {steps, meta, n}: n = how
; many changes it made (0 = steps are an unchanged copy). Same inputs and
; the same never-throw promise as RecTidy.

RecTidyRuleSwitchKeys(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoSwitchKeys, steps, meta, ctx)
RecTidyRuleCorrections(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoCorrections, steps, meta, ctx)
RecTidyRuleJoin(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoJoin, steps, meta, ctx)
RecTidyRulePassThrough(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoPassThrough, steps, meta, ctx)
RecTidyRuleRejoin(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoRejoin, steps, meta, ctx)
RecTidyRuleWaits(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoWaits, steps, meta, ctx)
RecTidyRuleEdgePauses(steps, meta := "", ctx := "") => RecTidyApplyRule(RecTidyDoEdgePauses, steps, meta, ctx)

; ---- step tests ----------------------------------------------------------

; True for a step that does something (any type but focus, move and wait).
RecTidyIsAction(step) {
    t := StrLower(RecTidyF(step, 1))
    return !(t = "focus" || t = "move" || t = "wait")
}

; True for a keys step that is exactly {Backspace} (spaces around ignored).
RecTidyIsBackspace(step) => StrLower(RecTidyF(step, 1)) = "keys" && Trim(RecTidyF(step, 2)) == "{Backspace}"

; True for a keys step that switches windows: Alt+Tab, Shift+Alt+Tab,
; Win+Tab, Win+1..9 -- exactly as the recorder writes them. Win+H (voice
; typing), Win+V, Win+., Ctrl+Tab and Tab are not.
RecTidyIsSwitchKey(step) => StrLower(RecTidyF(step, 1)) = "keys"
    && RegExMatch(Trim(RecTidyF(step, 2)), "^(!\{Tab\}|!\+\{Tab\}|\+!\{Tab\}|#\{Tab\}|#\{[1-9]\})$")

; ---- internals ------------------------------------------------------------
; The working list is an array of entries {s, m, fx}: s = the step (a copy),
; m = its metadata ("" when none), fx = it has been counted as corrected.
; Keeping the metadata on the entry is what keeps it parallel through every
; removal, merge and move.

RecTidyNewCounts() {
    c := Map()
    for k in ["switchKeys", "corrections", "joined", "switches", "pauses"]
        c[k] := 0
    return c
}

; A copy of the input with nothing changed (also the fail-safe answer).
RecTidyUntouched(steps, meta) {
    out := steps, outMeta := ""
    try {
        if steps is Array {
            out := []
            loop steps.Length {
                s := steps.Has(A_Index) ? steps[A_Index] : ""
                out.Push(s is Array ? s.Clone() : s)
            }
            if RecTidyMetaOk(steps, meta)
                outMeta := meta.Clone()
        }
    } catch {
        out := steps, outMeta := ""
    }
    return {steps: out, meta: outMeta, counts: RecTidyNewCounts(), summary: "", changed: false}
}

; Metadata counts only as an array exactly as long as the steps.
RecTidyMetaOk(steps, meta) => (steps is Array) && (meta is Array) && meta.Length = steps.Length

RecTidyWrap(steps, meta) {
    ents := []
    loop steps.Length {
        s := steps.Has(A_Index) ? steps[A_Index] : ""
        if s is Array
            s := s.Clone()
        m := ""
        if (meta is Array) && meta.Has(A_Index)
            m := meta[A_Index]
        ents.Push({s: s, m: m, fx: false})
    }
    return ents
}

RecTidyUnwrap(ents, hasMeta) {
    steps := [], meta := hasMeta ? [] : ""
    for e in ents {
        steps.Push(e.s)
        if hasMeta
            meta.Push(e.m)
    }
    return {steps: steps, meta: meta}
}

RecTidyApplyRule(fn, steps, meta, ctx) {
    try {
        if !(steps is Array) {
            u := RecTidyUntouched(steps, meta)
            return {steps: u.steps, meta: u.meta, n: 0}
        }
        hasMeta := RecTidyMetaOk(steps, meta)
        ents := RecTidyWrap(steps, hasMeta ? meta : "")
        r := fn.MaxParams >= 2 ? fn(ents, ctx) : fn(ents)
        out := RecTidyUnwrap(r.ents, hasMeta)
        n := r.HasOwnProp("hits") ? r.hits : r.n
        return {steps: out.steps, meta: out.meta, n: n}
    } catch {
        u := RecTidyUntouched(steps, meta)
        return {steps: u.steps, meta: u.meta, n: 0}
    }
}

; Field i of a step as a string: "" when missing, unset, or not text/number.
RecTidyF(s, i) {
    if !(s is Array) || i > s.Length || !s.Has(i)
        return ""
    v := s[i]
    if v is String
        return v
    if v is Number
        return String(v)
    return ""
}

; True when field i is missing, unset, a string or a number -- i.e. RecTidyF
; reports it faithfully (an object in a field must not be rewritten as "").
RecTidyFieldPlain(s, i) {
    if !(s is Array) || i > s.Length || !s.Has(i)
        return true
    v := s[i]
    return (v is String) || (v is Number)
}

RecTidyT(e) => StrLower(RecTidyF(e.s, 1))

; A copy of step s (at least 4 fields, unset ones read as "") with field
; idx set to val. Every other field keeps its value.
RecTidyWith(s, idx, val) {
    ns := []
    n := (s is Array) ? Max(4, s.Length) : 4
    loop n
        ns.Push(((s is Array) && A_Index <= s.Length && s.Has(A_Index)) ? s[A_Index] : "")
    ns[idx] := val
    return ns
}

; The milliseconds of a plain wait (a = a whole number), else -1 (not a
; wait, or a range like 600-1400, or anything else).
RecTidyWaitMs(e) {
    if RecTidyT(e) != "wait"
        return -1
    a := Trim(RecTidyF(e.s, 2))
    if !RegExMatch(a, "^[0-9]+$")
        return -1
    a := LTrim(a, "0")
    if (a = "")
        return 0
    if StrLen(a) > 9
        return 999999999
    return Integer(a)
}

; Walk the waits starting at j. Returns {k, gap, ok}: k = the first step that
; isn't a wait (ents.Length + 1 at the end), gap = the waits' total ms, ok =
; false when a wait that isn't plain milliseconds stood in the way.
RecTidyGap(ents, j) {
    gap := 0, k := j
    while (k <= ents.Length && RecTidyT(ents[k]) = "wait") {
        ms := RecTidyWaitMs(ents[k])
        if (ms < 0)
            return {k: k, gap: gap, ok: false}
        gap += ms, k++
    }
    return {k: k, gap: gap, ok: true}
}

RecTidyShortGap(g) => g.ok && g.gap <= 5000

RecTidyHasBraces(str) => InStr(str, "{{") || InStr(str, "}}")

; A text step the typing rule may touch: plain value with no {{ or }}.
RecTidyTextOk(e) => RecTidyT(e) = "text" && RecTidyFieldPlain(e.s, 2)
    && !RecTidyHasBraces(RecTidyF(e.s, 2))

; The characters of a string, a surrogate pair kept together as one.
RecTidyChars(str) {
    out := [], n := StrLen(str), i := 1
    while (i <= n) {
        u := NumGet(StrPtr(str), (i - 1) * 2, "UShort")
        if (u >= 0xD800 && u <= 0xDBFF && i < n) {
            u2 := NumGet(StrPtr(str), i * 2, "UShort")
            if (u2 >= 0xDC00 && u2 <= 0xDFFF) {
                out.Push(SubStr(str, i, 2)), i += 2
                continue
            }
        }
        out.Push(SubStr(str, i, 1)), i += 1
    }
    return out
}

; Rule 1: drop the window-switching key presses that a focus step follows.
RecTidyDoSwitchKeys(ents) {
    out := [], n := 0
    for i, e in ents {
        if RecTidyIsSwitchKey(e.s) && RecTidySwitchCovered(ents, i) {
            n++
            continue
        }
        out.Push(e)
    }
    return {ents: out, n: n}
}

; Is the switch key at i noise? Only when the recorder wrote the window it
; led to: the next step that is not a wait or another switch key is a focus.
; The recorder writes no focus step when both windows have the same identity
; (two workbooks of one program, the mail window and an open email) or the
; switch happened inside a remote desktop -- then replaying the key press is
; the only way to reach the other window. A Win+1..9 press also starts its
; program when it isn't running, so it stays unless that focus step can start
; the program itself (it has a launch command).
RecTidySwitchCovered(ents, i) {
    k := i + 1
    while (k <= ents.Length && (RecTidyT(ents[k]) = "wait" || RecTidyIsSwitchKey(ents[k].s)))
        k++
    if (k > ents.Length || RecTidyT(ents[k]) != "focus")
        return false
    if RegExMatch(Trim(RecTidyF(ents[i].s, 2)), "^#\{[1-9]\}$")
        return Trim(RecTidyF(ents[k].s, 3)) != ""
    return true
}

; Rule 2a: a typed text followed (only short pauses between) by Backspaces
; and then by more typing: each Backspace takes one character off the end of
; the text. Only when more typing follows: the recorder joins a Backspace
; into the typing itself while the user keeps typing, so a separate Backspace
; step comes after a pause -- exactly when inline completion (a spreadsheet
; cell, an address bar, a search box) may have filled in a selected
; suggestion, and a Backspace that only rejected that suggestion must stay.
; Typing again after the Backspaces is what says they deleted typed
; characters. Runs until it
; settles, because a text emptied this way can leave Backspaces that reach
; back to the text before it. n = text steps corrected (each counted once),
; hits = corrections made.
RecTidyDoCorrections(ents) {
    n := 0, hits := 0
    loop {
        r := RecTidyCorrectOnce(ents)
        ents := r.ents, n += r.n, hits += r.hits
        if !r.hits
            break
    }
    return {ents: ents, n: n, hits: hits}
}

RecTidyCorrectOnce(ents) {
    out := [], n := 0, hits := 0, i := 1, len := ents.Length
    while (i <= len) {
        e := ents[i]
        if RecTidyTextOk(e) {
            chars := RecTidyChars(RecTidyF(e.s, 2))
            used := 0, last := i, j := i + 1
            while (used < chars.Length) {
                g := RecTidyGap(ents, j)
                if !RecTidyShortGap(g) || g.k > len || !RecTidyIsBackspace(ents[g.k].s)
                    break
                used++, last := g.k, j := g.k + 1
            }
            if used {
                ; more typing must follow (only waits and further Backspaces
                ; between), else the Backspaces stay as recorded
                k := last + 1
                while (k <= len && (RecTidyT(ents[k]) = "wait" || RecTidyIsBackspace(ents[k].s)))
                    k++
                if (k > len || RecTidyT(ents[k]) != "text")
                    used := 0
            }
            if used {
                hits++
                if !e.fx
                    n++
                keep := ""
                loop chars.Length - used
                    keep .= chars[A_Index]
                if (keep != "")
                    out.Push({s: RecTidyWith(e.s, 2, keep), m: e.m, fx: true})
                i := last + 1           ; the Backspaces used and the waits between go
                continue
            }
        }
        out.Push(e), i++
    }
    return {ents: out, n: n, hits: hits}
}

; Rule 2b: typed texts split only by a short pause become one text step.
; n = texts joined onto the one before them.
RecTidyDoJoin(ents) {
    out := [], n := 0, i := 1, len := ents.Length
    while (i <= len) {
        e := ents[i]
        if RecTidyTextOk(e) {
            val := RecTidyF(e.s, 2), j := i + 1, joined := false
            loop {
                g := RecTidyGap(ents, j)
                if !RecTidyShortGap(g) || g.k > len || !RecTidyTextOk(ents[g.k])
                    break
                nv := val RecTidyF(ents[g.k].s, 2)
                if RecTidyHasBraces(nv)
                    break
                val := nv, n++, joined := true, j := g.k + 1
            }
            if joined {
                out.Push({s: RecTidyWith(e.s, 2, val), m: e.m, fx: e.fx})
                i := j
                continue
            }
        }
        out.Push(e), i++
    }
    return {ents: out, n: n}
}

; The take's segments: each focus step and everything up to the next focus.
; Returns [{f, e, gone}] (first and last index). Steps before the first
; focus belong to no segment.
RecTidySegments(ents) {
    segs := []
    loop ents.Length {
        if (RecTidyT(ents[A_Index]) = "focus") {
            if segs.Length
                segs[segs.Length].e := A_Index - 1
            segs.Push({f: A_Index, e: ents.Length, gone: false})
        }
    }
    return segs
}

; Did the user stay on the take's last window? True when Stop came 2 s or
; more after the switch, and also when that can't be known.
RecTidyStayed(m, ctx) {
    stop := RecTidyProp(ctx, "stopTick"), tick := RecTidyProp(m, "tick")
    if !IsNumber(stop) || !IsNumber(tick)
        return true
    return stop - tick >= 2000
}

; Was this focus step recorded as the take began (within 1.5 s of
; ctx.startTick)? False when that can't be known.
RecTidyAtStart(m, ctx) {
    start := RecTidyProp(ctx, "startTick"), tick := RecTidyProp(m, "tick")
    if !IsNumber(start) || !IsNumber(tick)
        return false
    return tick - start <= 1500
}

RecTidyProp(obj, name) {
    if !IsObject(obj)
        return ""
    try {
        if obj is Map
            return obj.Has(name) ? obj[name] : ""
        if obj.HasOwnProp(name)
            return obj.%name%
    }
    return ""
}

; Rule 3a + 3b: a window switch where nothing was done is dropped -- its
; focus step and its moves of that same window go; its waits stay (the time
; still passed), and so does a move of ANOTHER window (a click elsewhere can
; queue a maximize that lands after the next window's focus step). The
; take's last segment stays when the user stayed there. A dropped move comes
; back right after the focus of the first LATER surviving segment on the
; same window, unless that segment already makes the same move.
; n = segments dropped.
RecTidyDoPassThrough(ents, ctx := "") {
    segs := RecTidySegments(ents)
    n := 0
    for k, sg in segs {
        act := false
        loop sg.e - sg.f {
            if RecTidyIsAction(ents[sg.f + A_Index].s) {
                act := true
                break
            }
        }
        if act || (k = segs.Length && RecTidyStayed(ents[sg.f].m, ctx))
            continue
        sg.gone := true, n++
    }
    if !n
        return {ents: ents, n: 0}
    adds := Map(), drop := Map(), focusSeg := Map()
    for k, sg in segs {
        focusSeg[sg.f] := k
        if !sg.gone
            continue
        drop[sg.f] := true
        win := RecTidyF(ents[sg.f].s, 2)
        loop sg.e - sg.f {
            idx := sg.f + A_Index
            if (RecTidyT(ents[idx]) != "move" || RecTidyF(ents[idx].s, 2) != win)
                continue                ; (!= compares without case)
            drop[idx] := true
            RecTidyCarryMove(ents, segs, k, win, ents[idx], adds)
        }
    }
    out := []
    loop ents.Length {
        if drop.Has(A_Index)
            continue
        out.Push(ents[A_Index])
        if focusSeg.Has(A_Index) && adds.Has(focusSeg[A_Index])
            for mv in adds[focusSeg[A_Index]]
                out.Push(mv)
    }
    return {ents: out, n: n}
}

; Rule 3b for one dropped move: find the first later surviving segment whose
; focus names the same window (without case); queue the move after its
; focus unless that segment (or what is already queued for it) makes the
; same move (same a and b).
RecTidyCarryMove(ents, segs, k, win, mv, adds) {
    loop segs.Length - k {
        j := k + A_Index, tg := segs[j]
        if tg.gone || RecTidyF(ents[tg.f].s, 2) != win
            continue
        queued := adds.Has(j) ? adds[j] : []
        if !RecTidyHasMove(ents, tg, queued, mv) {
            queued.Push(mv)
            adds[j] := queued
        }
        return
    }
}

RecTidyMoveKey(e) => RecTidyF(e.s, 2) Chr(1) RecTidyF(e.s, 3)

RecTidyHasMove(ents, sg, queued, mv) {
    key := RecTidyMoveKey(mv)
    loop sg.e - sg.f {
        x := ents[sg.f + A_Index]
        if (RecTidyT(x) = "move" && RecTidyMoveKey(x) == key)
            return true
    }
    for x in queued
        if (RecTidyMoveKey(x) == key)
            return true
    return false
}

; Rule 3c: a focus on the same window (without case) as the focus before it
; goes, joining the two segments; in a joined segment a move that repeats an
; earlier one (same a and b) goes. n = steps removed.
RecTidyDoRejoin(ents) {
    out := [], n := 0, inSeg := false, prevWin := "", joined := false, seen := Map()
    for e in ents {
        t := RecTidyT(e)
        if (t = "focus") {
            w := RecTidyF(e.s, 2)
            if (inSeg && w = prevWin) {
                n++, joined := true
                continue
            }
            inSeg := true, prevWin := w, joined := false, seen := Map()
        } else if (t = "move" && inSeg) {
            key := RecTidyMoveKey(e)
            if (joined && seen.Has(key)) {
                n++
                continue
            }
            seen[key] := true
        }
        out.Push(e)
    }
    return {ents: out, n: n}
}

; Rule 4: waits next to each other (plain milliseconds only -- never a
; range) become one wait holding the sum, at most 30000. n = merges.
RecTidyDoWaits(ents) {
    out := [], n := 0
    for e in ents {
        ms := RecTidyWaitMs(e)
        if (ms >= 0 && out.Length) {
            prev := out[out.Length]
            pm := RecTidyWaitMs(prev)
            if (pm >= 0) {
                out[out.Length] := {s: RecTidyWith(prev.s, 2, String(Min(pm + ms, 30000))),
                    m: prev.m, fx: prev.fx}
                n++
                continue
            }
        }
        out.Push(e)
    }
    return {ents: out, n: n}
}

; Rule 5: waits before the take's first step that isn't a wait, and after
; its last action, go (every wait, when there is no action). A wait between a
; window switch and the first action stays: the recorder timed it from the
; switch, so it is the time the program took to be ready (a replay may have
; to start the program). The one exception is a switch to the window that was
; already in front when recording started (ctx.startTick known and the focus
; step recorded within 1.5 s of it): the waits after it, up to the first
; action or the next focus, were the user getting ready, and they go too.
; n = waits removed.
RecTidyDoEdgePauses(ents, ctx := "") {
    first := 0, last := 0, lead := 0
    for e in ents {
        if (!lead && RecTidyT(e) != "wait")
            lead := A_Index
        if RecTidyIsAction(e.s) {
            if !first
                first := A_Index
            last := A_Index
        }
    }
    cut := lead                         ; waits before this index go
    if (first && lead < first && RecTidyT(ents[lead]) = "focus" && RecTidyAtStart(ents[lead].m, ctx)) {
        cut := lead + 1
        while (cut < first && RecTidyT(ents[cut]) != "focus")
            cut++
    }
    out := [], n := 0
    for e in ents {
        if (RecTidyT(e) = "wait" && (!first || A_Index < cut || A_Index > last)) {
            n++
            continue
        }
        out.Push(e)
    }
    return {ents: out, n: n}
}
