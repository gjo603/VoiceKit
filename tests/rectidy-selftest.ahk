#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for lib\RecTidy.ahk -- cleaning one recording take.
;
;  Pure functions only: no window, no file but the result file, no clipboard.
;  1. Each rule alone, by table (RecTidyRule*), with its counter-examples.
;  2. The whole tidy (RecTidy): rule interplay, the last-window rule with and
;     without metadata, metadata kept parallel, the summary sentence.
;  3. The fail-safe: an internal error hands the take back untouched.
;  4. Properties over a few hundred generated takes (a fixed-seed generator
;     written here, never Random): tidying twice changes nothing, the input
;     is never modified, metadata stays parallel, only the allowed kinds of
;     action ever disappear; and garbage never throws.
;
;  Takes are written in a short notation (see TakeOf): "F:A | C:OK | T:Smith"
;  = focus A, click OK, type Smith. Typed values are made up.
;  ASCII only: the one non-ASCII character (an emoji) is built with Chr().
; ============================================================
#Include "%A_ScriptDir%\..\lib\RecTidy.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("rectidy-selftest")

; ---- notation ------------------------------------------------------------
; Tokens split by " | ":  F:win  M:win,pos  W:ms  T:text  B (Backspace)
; K:keys  C:element (click in "Win")  A:label (ask)  H:element (hover)
; X:type,a,b,c (anything else, kept literally).
TakeOf(spec) {
    steps := []
    if (spec = "")
        return steps
    for tok in StrSplit(spec, " | ") {
        if (tok = "B") {
            steps.Push(["keys", "{Backspace}", "", ""])
            continue
        }
        p := InStr(tok, ":"), k := SubStr(tok, 1, p - 1), v := SubStr(tok, p + 1)
        switch k, true {
            case "F": steps.Push(["focus", v, "", ""])
            case "M":
                mp := StrSplit(v, ",", , 2)
                steps.Push(["move", mp[1], mp.Length > 1 ? mp[2] : "", ""])
            case "W": steps.Push(["wait", v, "", ""])
            case "T": steps.Push(["text", v, "", ""])
            case "K": steps.Push(["keys", v, "", ""])
            case "C": steps.Push(["click", "Win", v, ""])
            case "A": steps.Push(["ask", v, "", ""])
            case "H": steps.Push(["hover", "Win", v, ""])
            case "X":
                xp := StrSplit(v, ",", , 4)
                while xp.Length < 4
                    xp.Push("")
                steps.Push(xp)
        }
    }
    return steps
}

; The notation back from steps (also the comparison form).
ShowTake(steps) {
    if !(steps is Array)
        return "<" Type(steps) ">"
    out := ""
    for s in steps
        out .= (A_Index > 1 ? " | " : "") ShowStep(s)
    return out
}

ShowStep(s) {
    if !(s is Array)
        return "<" Type(s) ">"
    f := []
    loop 4
        f.Push((A_Index <= s.Length && s.Has(A_Index)) ? (IsObject(s[A_Index]) ? "<obj>" : String(s[A_Index])) : "")
    extra := s.Length > 4 ? "+" (s.Length - 4) : ""
    switch f[1], true {
        case "focus": if (f[3] = "" && f[4] = "" && !extra && f[1] == "focus")
                return "F:" f[2]
        case "move": if (f[4] = "" && !extra && f[1] == "move")
                return "M:" f[2] "," f[3]
        case "wait": if (f[3] = "" && f[4] = "" && !extra && f[1] == "wait")
                return "W:" f[2]
        case "text": if (f[3] = "" && f[4] = "" && !extra && f[1] == "text")
                return "T:" f[2]
        case "keys": if (f[3] = "" && f[4] = "" && !extra && f[1] == "keys")
                return f[2] == "{Backspace}" ? "B" : "K:" f[2]
        case "click": if (f[2] == "Win" && f[4] = "" && !extra && f[1] == "click")
                return "C:" f[3]
        case "ask": if (f[3] = "" && f[4] = "" && !extra && f[1] == "ask")
                return "A:" f[2]
        case "hover": if (f[2] == "Win" && f[4] = "" && !extra && f[1] == "hover")
                return "H:" f[3]
    }
    return "X:" f[1] "," f[2] "," f[3] "," f[4] extra
}

; A deep, type-aware fingerprint (for "the input was not modified").
Ser(v) {
    if v is Array {
        s := "["
        loop v.Length
            s .= (A_Index > 1 ? "," : "") (v.Has(A_Index) ? Ser(v[A_Index]) : "~")
        return s "]"
    }
    if v is Map
        return "Map#" ObjPtr(v)
    if IsObject(v) {
        s := "{"
        for k, x in v.OwnProps()
            s .= k "=" Ser(x) ";"
        return s "}#" ObjPtr(v)
    }
    if v is Integer
        return "i" v
    if v is Float
        return "f" v
    return "'" v "'"
}

; Meta with one {tick, hwnd} per step: tick = base + 1000 * (index - 1)
; unless ticks (an array) says otherwise.
MetaFor(steps, ticks := "") {
    m := []
    loop steps.Length
        m.Push({tick: (ticks is Array) ? ticks[A_Index] : 1000 * A_Index, hwnd: 0})
    return m
}

CountsText(c) => "sw=" c["switches"] " keys=" c["switchKeys"] " corr=" c["corrections"]
    . " join=" c["joined"] " pause=" c["pauses"]

; One rule alone: in -> want, n = the rule's change count when given.
RuleIs(name, fn, inSpec, want, n := "", meta := "", ctx := "") {
    steps := TakeOf(inSpec)
    before := Ser(steps)
    r := fn(steps, meta, ctx)
    got := ShowTake(r.steps)
    ok := got == want && (n = "" || r.n = n) && Ser(steps) == before
    Check(name, ok, "got " got " n=" r.n)
}

; The whole tidy: in -> want; counts = expected CountsText when given.
TidyIs(name, inSpec, want, counts := "", meta := "", ctx := "") {
    steps := TakeOf(inSpec)
    if (meta = "auto")
        meta := MetaFor(steps)
    r := RecTidy(steps, meta, ctx)
    got := ShowTake(r.steps)
    ok := got == want && (counts = "" || CountsText(r.counts) == counts)
        && r.changed = (got !== inSpec)
    Check(name, ok, "got " got " | " CountsText(r.counts) " changed=" r.changed)
    return r
}

R1 := RecTidyRuleSwitchKeys, R2a := RecTidyRuleCorrections, R2b := RecTidyRuleJoin
R3a := RecTidyRulePassThrough, R3c := RecTidyRuleRejoin, R4 := RecTidyRuleWaits
R5 := RecTidyRuleEdgePauses

; ---------- 1. Switch keys ----------------------------------------------
Say("--- rule 1: switch keys")
for k in ["!{Tab}", "!+{Tab}", "+!{Tab}", "#{Tab}", "  !{Tab} "]
    RuleIs("switch key removed: [" k "]", R1, "F:A | K:" k " | F:B | C:OK", "F:A | F:B | C:OK", 1)
for k in ["#{1}", "#{5}", "#{9}"]
    RuleIs("Win+number removed before a focus that can launch the program: [" k "]", R1,
        "F:A | K:" k " | X:focus,B,b.exe, | C:OK", "F:A | X:focus,B,b.exe, | C:OK", 1)
; no focus step after it: the recorder writes none when both windows have the
; same identity (two workbooks, the mail window and an open email) or the
; switch happened inside a remote desktop -- the key press is the only record
RuleIs("Alt+Tab with no focus after it stays (two workbooks of one program)", R1,
    "F:ahk_exe EXCEL.EXE | C:Book1 cell | T:Smith | K:{Enter} | K:!{Tab} | W:1500 | T:Smith | K:{Enter}",
    "F:ahk_exe EXCEL.EXE | C:Book1 cell | T:Smith | K:{Enter} | K:!{Tab} | W:1500 | T:Smith | K:{Enter}", 0)
RuleIs("Alt+Tab followed by a click (mail window to an open email) stays", R1,
    "T:Dear Smith | K:!{Tab} | W:2000 | C:Calendar", "T:Dear Smith | K:!{Tab} | W:2000 | C:Calendar", 0)
RuleIs("Alt+Tab at the end of the take stays", R1, "C:x | K:!{Tab}", "C:x | K:!{Tab}", 0)
RuleIs("Alt+Tab, wait, Alt+Tab, then a focus: both go", R1,
    "C:x | K:!{Tab} | W:300 | K:!+{Tab} | F:B | C:y", "C:x | W:300 | F:B | C:y", 2)
RuleIs("Win+3 before a focus with no launch command stays (it may start the program)", R1,
    "C:Total | K:#{3} | W:2500 | F:Calculator | T:1250", "C:Total | K:#{3} | W:2500 | F:Calculator | T:1250", 0)
RuleIs("Alt+Tab before a focus with no launch command still goes", R1,
    "C:Total | K:!{Tab} | W:2500 | F:Calculator | T:1250", "C:Total | W:2500 | F:Calculator | T:1250", 1)
TidyIs("the whole tidy leaves the two-workbook Alt+Tab alone",
    "F:ahk_exe EXCEL.EXE | M:ahk_exe EXCEL.EXE,max | C:Book1 cell | T:Smith | K:{Enter} | K:!{Tab} | W:1500 | T:Smith | K:{Enter}",
    "F:ahk_exe EXCEL.EXE | M:ahk_exe EXCEL.EXE,max | C:Book1 cell | T:Smith | K:{Enter} | K:!{Tab} | W:1500 | T:Smith | K:{Enter}",
    "sw=0 keys=0 corr=0 join=0 pause=0")
for k in ["#{h}", "#{v}", "#{.}", "^{Tab}", "{Tab}", "#{0}", "#{10}", "!{Tab}{Tab}", "^!{Tab}", "!{tab}"]
    RuleIs("not a switch key: [" k "]", R1, "C:OK | K:" k, "C:OK | K:" k, 0)
TidyIs("Win+H (voice typing) survives a full tidy", "F:A | C:Name | K:#{h} | T:Smith",
    "F:A | C:Name | K:#{h} | T:Smith")
RuleIs("type name compares without case", R1, "X:KEYS,!{Tab},, | F:B | C:OK", "F:B | C:OK", 1)
Check("RecTidyIsSwitchKey on garbage is false", !RecTidyIsSwitchKey("x") && !RecTidyIsSwitchKey([]) && !RecTidyIsSwitchKey([1]))

; ---------- 2a. Corrections ------------------------------------------------
Say("--- rule 2a: typing corrections")
RuleIs("one Backspace takes one character (more typing follows)", R2a, "T:Smitj | B | T:h", "T:Smit | T:h", 1)
RuleIs("Backspaces with short waits between", R2a, "T:Smitj | W:300 | B | W:200 | B | T:th", "T:Smi | T:th", 1)
RuleIs("exactly 5000 ms is still short", R2a, "T:Smith | W:5000 | B | T:y", "T:Smit | T:y", 1)
RuleIs("waits are summed: 3000 + 3000 is long", R2a, "T:Smith | W:3000 | W:3000 | B | T:y", "T:Smith | W:3000 | W:3000 | B | T:y", 0)
RuleIs("a 6 s gap blocks the fold", R2a, "T:Smith | W:6000 | B | T:y", "T:Smith | W:6000 | B | T:y", 0)
RuleIs("a long gap between two Backspaces stops the fold there", R2a,
    "T:Smith | B | W:6000 | B | T:y", "T:Smit | W:6000 | B | T:y", 1)
RuleIs("a click between text and Backspace blocks the fold", R2a, "T:Smith | C:OK | B | T:y", "T:Smith | C:OK | B | T:y", 0)
RuleIs("a key between blocks", R2a, "T:Smith | K:{Left} | B | T:y", "T:Smith | K:{Left} | B | T:y", 0)
RuleIs("a focus between blocks", R2a, "T:Smith | F:A | B | T:y", "T:Smith | F:A | B | T:y", 0)
RuleIs("a move between blocks", R2a, "T:Smith | M:A,max | B | T:y", "T:Smith | M:A,max | B | T:y", 0)
RuleIs("a range wait between blocks", R2a, "T:Smith | W:600-1400 | B | T:y", "T:Smith | W:600-1400 | B | T:y", 0)
RuleIs("Backspaces beyond the text's length stay", R2a, "T:ab | B | W:100 | B | W:200 | B | T:c", "W:200 | B | T:c", 1)
RuleIs("a text emptied exactly goes with its waits", R2a, "C:x | T:ab | W:100 | B | B | T:cd | C:y", "C:x | T:cd | C:y", 1)
RuleIs("text with {{ is skipped", R2a, "T:{{Client}} | B | T:x", "T:{{Client}} | B | T:x", 0)
RuleIs("text with }} is skipped", R2a, "T:ab}} | B | T:x", "T:ab}} | B | T:x", 0)
RuleIs("Shift+Backspace is not a plain Backspace", R2a, "T:ab | K:+{Backspace} | T:c", "T:ab | K:+{Backspace} | T:c", 0)
RuleIs("a spaced {Backspace} still counts (trimmed)", R2a, "T:ab | K: {Backspace}  | T:c", "T:a | T:c", 1)
RuleIs("type names compare without case", R2a, "X:Text,James,, | X:KEYS,{Backspace},, | X:TEXT,s,,", "X:Text,Jame,, | X:TEXT,s,,", 1)
RuleIs("a leftover Backspace reaches the text before (settles in one go)", R2a,
    "T:abc | B | T:x | B | B | T:y", "T:a | T:y", 3)
; inline completion: after a pause the program may have filled in a selected
; suggestion ("Jo" -> "John", "hn" selected); a Backspace then only rejects
; the suggestion. Nothing typed after it = it stays as recorded.
RuleIs("an AutoComplete rejection stays: Backspace then Enter", R2a,
    "F:EXCEL | C:A2 | T:Jo | W:2000 | B | K:{Enter}", "F:EXCEL | C:A2 | T:Jo | W:2000 | B | K:{Enter}", 0)
RuleIs("...Backspace then Tab", R2a, "T:Jo | W:2000 | B | K:{Tab}", "T:Jo | W:2000 | B | K:{Tab}", 0)
RuleIs("...Backspace at the end of the take", R2a, "T:Jo | W:2000 | B", "T:Jo | W:2000 | B", 0)
RuleIs("...Backspace then a click", R2a, "T:Jo | B | W:300 | C:OK", "T:Jo | B | W:300 | C:OK", 0)
RuleIs("...Backspace then a wait then typing still folds", R2a, "T:Jo | B | W:9000 | T:hn", "T:J | W:9000 | T:hn", 1)
emo := Chr(0x1F600)
st := [["text", "a" emo, "", ""], ["keys", "{Backspace}", "", ""], ["text", "b", "", ""]]
r := RecTidyRuleCorrections(st)
Check("a surrogate pair counts as one character", r.steps.Length = 2 && r.steps[1][2] == "a", ShowTake(r.steps))
st := [["text", "a" Chr(0x1F400), "", ""], ["keys", "{Backspace}", "", ""], ["text", "b", "", ""]]
r := RecTidyRuleCorrections(st)
Check("...also one whose low half is DC00 (U+1F400)", r.steps.Length = 2 && r.steps[1][2] == "a", ShowTake(r.steps))
st := [["text", emo, "", ""], ["keys", "{Backspace}", "", ""], ["keys", "{Backspace}", "", ""], ["text", "b", "", ""]]
r := RecTidyRuleCorrections(st)
Check("an emoji alone takes one Backspace, the second stays", ShowTake(r.steps) == "B | T:b", ShowTake(r.steps))
r := RecTidy(TakeOf("T:abc | B | T:x | B | B | T:y"))
Check("corrections counts text steps corrected, once each", r.counts["corrections"] = 2 && ShowTake(r.steps) == "T:ay",
    CountsText(r.counts) " " ShowTake(r.steps))
r := RecTidy(TakeOf("F:A | T:abc | B | T:d | F:B | F:A | B | T:e"))
Check("a joined text corrected again in a later pass is not counted twice",
    ShowTake(r.steps) == "F:A | T:abe" && CountsText(r.counts) == "sw=1 keys=0 corr=1 join=2 pause=0",
    ShowTake(r.steps) " " CountsText(r.counts))

; ---------- 2b. Join ---------------------------------------------------------
Say("--- rule 2b: joining split typing")
RuleIs("two pieces with a short wait join", R2b, "T:Zebra | W:1200 | T: Holdings", "T:Zebra Holdings", 1)
RuleIs("three pieces join into one", R2b, "T:a | T:b | W:100 | T:c", "T:abc", 2)
RuleIs("a 6 s gap blocks the join", R2b, "T:Smith | W:6000 | T:James", "T:Smith | W:6000 | T:James", 0)
RuleIs("a key between blocks", R2b, "T:a | K:{Tab} | T:b", "T:a | K:{Tab} | T:b", 0)
RuleIs("a click between blocks", R2b, "T:a | C:OK | T:b", "T:a | C:OK | T:b", 0)
RuleIs("an ask between blocks", R2b, "T:a | A:Client | T:b", "T:a | A:Client | T:b", 0)
RuleIs("a hover between blocks", R2b, "T:a | H:Menu | T:b", "T:a | H:Menu | T:b", 0)
RuleIs("a focus between blocks", R2b, "T:a | F:A | T:b", "T:a | F:A | T:b", 0)
RuleIs("never join into a {{", R2b, "T:x{ | T:{y", "T:x{ | T:{y", 0)
RuleIs("never join into a }}", R2b, "T:x} | W:10 | T:}y", "T:x} | W:10 | T:}y", 0)
RuleIs("a piece holding {{token}} never joins", R2b, "T:a | T:{{Client}}", "T:a | T:{{Client}}", 0)
RuleIs("a blocked join leaves the next pair free", R2b, "T:x{ | T:{y | T:z", "T:x{ | T:{yz", 1)

; ---------- 3. Windows passed through ------------------------------------
Say("--- rule 3: windows passed through")
RuleIs("an actionless segment goes", R3a, "F:A | C:OK | F:B | F:C | C:Go", "F:A | C:OK | F:C | C:Go", 1)
RuleIs("its waits stay where they are", R3a, "F:A | C:OK | F:B | W:800 | M:B,max | F:C | C:Go",
    "F:A | C:OK | W:800 | F:C | C:Go", 1)
RuleIs("steps before the first focus are left alone", R3a, "M:X,max | W:100 | F:A | C:OK",
    "M:X,max | W:100 | F:A | C:OK", 0)
RuleIs("a move of ANOTHER window stays where it is (a maximize queued by the click before)", R3a,
    "F:portal | C:Open statement | F:Acrobat | M:portal,max | W:3000 | F:portal | C:Next",
    "F:portal | C:Open statement | M:portal,max | W:3000 | F:portal | C:Next", 1)
RuleIs("...and is not carried when the dropped window comes back", R3a,
    "F:portal | C:Open | F:Acrobat | M:portal,max | F:portal | C:Next | F:Acrobat | C:Print",
    "F:portal | C:Open | M:portal,max | F:portal | C:Next | F:Acrobat | C:Print", 1)
RuleIs("a window's own move is matched without case", R3a,
    "F:A | C:x | F:Bee | M:BEE,max | F:C | C:y", "F:A | C:x | F:C | C:y", 1)
RuleIs("hover / ask count as actions", R3a, "F:A | H:Menu | F:B | A:Client | F:C | C:x",
    "F:A | H:Menu | F:B | A:Client | F:C | C:x", 0)
; the last window: kept when the user stayed 2 s, or when it can't be known
st := TakeOf("F:A | C:OK | F:B")
RuleIs("no meta = last focus kept", R3a, "F:A | C:OK | F:B", "F:A | C:OK | F:B", 0)
RuleIs("meta but no ctx = kept", R3a, "F:A | C:OK | F:B", "F:A | C:OK | F:B", 0, MetaFor(st))
RuleIs("ctx without stopTick = kept", R3a, "F:A | C:OK | F:B", "F:A | C:OK | F:B", 0, MetaFor(st), {other: 1})
RuleIs("the focus's meta is blank = kept", R3a, "F:A | C:OK | F:B", "F:A | C:OK | F:B", 0, [{tick: 1}, {tick: 2}, ""], {stopTick: 9})
RuleIs("a meta length mismatch means no meta = kept", R3a, "F:A | C:OK | F:B", "F:A | C:OK | F:B", 0, [{tick: 1}], {stopTick: 3001})
RuleIs("a final focus the user stayed on for 2 s survives", R3a, "F:A | C:OK | F:B", "F:A | C:OK | F:B", 0, MetaFor(st), {stopTick: 5000})
RuleIs("a final focus passed in 300 ms goes", R3a, "F:A | C:OK | F:B", "F:A | C:OK", 1, MetaFor(st), {stopTick: 3300})
RuleIs("1999 ms goes", R3a, "F:A | C:OK | F:B", "F:A | C:OK", 1, MetaFor(st), {stopTick: 4999})
RuleIs("a Map ctx works too", R3a, "F:A | C:OK | F:B", "F:A | C:OK", 1, MetaFor(st), Map("stopTick", 3300))
RuleIs("a take that only brings up a window survives (no meta)", R3a, "F:A | M:A,max", "F:A | M:A,max", 0)
RuleIs("a final segment WITH an action is never in question", R3a, "F:A | C:OK", "F:A | C:OK", 0, MetaFor(TakeOf("F:A | C:OK")), {stopTick: 2100})
; the travelling move
RuleIs("a dropped move travels to the window's next surviving segment", R3a,
    "F:A | C:OK | F:B | M:B,max | F:C | C:Go | F:b | C:Save",
    "F:A | C:OK | F:C | C:Go | F:b | M:B,max | C:Save", 1)
RuleIs("not added when that segment already makes the same move", R3a,
    "F:B | M:B,max | F:C | C:Go | F:B | C:x | M:B,max | C:Save",
    "F:C | C:Go | F:B | C:x | M:B,max | C:Save", 1)
RuleIs("a different position is not the same move", R3a,
    "F:B | M:B,max | F:C | C:Go | F:B | M:B,left | C:Save",
    "F:C | C:Go | F:B | M:B,max | M:B,left | C:Save", 1)
RuleIs("first such segment only", R3a,
    "F:B | M:B,max | F:C | C:y | F:B | C:x | F:D | C:y | F:B | C:z",
    "F:C | C:y | F:B | M:B,max | C:x | F:D | C:y | F:B | C:z", 1)
RuleIs("lost when the window never comes back", R3a,
    "F:A | C:x | F:B | M:B,max | F:C | C:y", "F:A | C:x | F:C | C:y", 1)
RuleIs("two dropped segments of one window add the move once", R3a,
    "F:B | M:B,max | F:C | C:y | F:B | W:5 | M:B,max | F:D | C:z | F:B | C:w",
    "F:C | C:y | W:5 | F:D | C:z | F:B | M:B,max | C:w", 2)
; 3c
RuleIs("a focus on the same window as the previous one goes (no case)", R3c,
    "F:A | C:x | F:a | C:y", "F:A | C:x | C:y", 1)
RuleIs("a repeated move inside the joined segment goes", R3c,
    "F:A | M:A,max | C:x | F:A | M:A,max | C:y", "F:A | M:A,max | C:x | C:y", 2)
RuleIs("a move with another position stays", R3c,
    "F:A | M:A,max | C:x | F:A | M:A,left | C:y", "F:A | M:A,max | C:x | M:A,left | C:y", 1)
RuleIs("a repeated move in a segment that was not joined stays", R3c,
    "F:A | M:A,max | C:x | M:A,max", "F:A | M:A,max | C:x | M:A,max", 0)
RuleIs("a move seen in an EARLIER window's segment doesn't count in a joined one", R3c,
    "F:A | M:X,max | C:a | F:B | C:b | F:B | M:X,max", "F:A | M:X,max | C:a | F:B | C:b | M:X,max", 1)
RuleIs("different windows are not joined", R3c, "F:A | C:x | F:B | C:y", "F:A | C:x | F:B | C:y", 0)
TidyIs("passing through B back to A joins the A segments",
    "F:A | C:x | F:B | W:300 | F:A | C:y", "F:A | C:x | W:300 | C:y",
    "sw=1 keys=0 corr=0 join=0 pause=0")
TidyIs("the whole tidy keeps the portal's maximize before Next",
    "F:portal | C:Open statement | F:Acrobat | M:portal,max | W:3000 | F:portal | C:Next",
    "F:portal | C:Open statement | M:portal,max | W:3000 | C:Next", "sw=1 keys=0 corr=0 join=0 pause=0")
TidyIs("the whole rule: a final window passed in 300 ms goes",
    "F:A | C:OK | F:B | W:200", "F:A | C:OK", "sw=1 keys=0 corr=0 join=0 pause=1",
    MetaFor(TakeOf("F:A | C:OK | F:B | W:200")), {stopTick: 3300})

; ---------- 4. Waits ---------------------------------------------------------
Say("--- rule 4: waits merge")
RuleIs("neighbouring waits merge into the sum", R4, "C:x | W:500 | W:700 | C:y", "C:x | W:1200 | C:y", 1)
RuleIs("three merge in one go", R4, "C:x | W:1 | W:2 | W:3", "C:x | W:6", 2)
RuleIs("the sum is capped at 30000", R4, "C:x | W:20000 | W:20000 | C:y", "C:x | W:30000 | C:y", 1)
RuleIs("a single long wait is left alone", R4, "C:x | W:45000 | C:y", "C:x | W:45000 | C:y", 0)
RuleIs("a range is never merged", R4, "C:x | W:500 | W:600-1400 | W:700 | C:y",
    "C:x | W:500 | W:600-1400 | W:700 | C:y", 0)
RuleIs("waits apart are not merged", R4, "W:500 | C:x | W:700", "W:500 | C:x | W:700", 0)
RuleIs("a non-number wait is not merged", R4, "C:x | W:abc | W:5", "C:x | W:abc | W:5", 0)

; ---------- 5. Edge pauses ---------------------------------------------------
Say("--- rule 5: pauses at the edges")
RuleIs("waits before the first step and after the last action go; the wait after the switch stays", R5,
    "W:500 | F:A | W:300 | C:x | W:100 | C:y | W:900", "F:A | W:300 | C:x | W:100 | C:y", 2)
RuleIs("the app-load pause between a focus and the first keystroke stays", R5,
    "F:TaxApp | W:6000 | T:Smith | K:{Tab}", "F:TaxApp | W:6000 | T:Smith | K:{Tab}", 0)
st := TakeOf("W:500 | F:A | W:300 | C:x | W:100 | C:y | W:900")
RuleIs("the getting-ready pause after the window already in front at Record goes", R5,
    "W:500 | F:A | W:300 | C:x | W:100 | C:y | W:900", "F:A | C:x | W:100 | C:y", 3, MetaFor(st), {startTick: 1000})
RuleIs("...exactly 1.5 s after Record still counts as already in front", R5,
    "W:500 | F:A | W:300 | C:x | W:100 | C:y | W:900", "F:A | C:x | W:100 | C:y", 3, MetaFor(st), {startTick: 500})
RuleIs("...a focus 1.6 s after Record was a switch: its wait stays", R5,
    "W:500 | F:A | W:300 | C:x | W:100 | C:y | W:900", "F:A | W:300 | C:x | W:100 | C:y", 2, MetaFor(st), {startTick: 400})
RuleIs("...a Map ctx works too", R5,
    "W:500 | F:A | W:300 | C:x | W:100 | C:y | W:900", "F:A | C:x | W:100 | C:y", 3, MetaFor(st), Map("startTick", 1000))
st := TakeOf("F:A | W:300 | M:A,max | W:200 | F:B | W:6000 | T:x")
RuleIs("...only up to the next focus: the switch to B keeps its wait", R5,
    "F:A | W:300 | M:A,max | W:200 | F:B | W:6000 | T:x", "F:A | M:A,max | F:B | W:6000 | T:x", 2, MetaFor(st), {startTick: 900})
TidyIs("a wait left in front by a dropped window goes; the wait after the switch stays",
    "F:B | W:800 | F:A | W:4000 | C:x", "F:A | W:4000 | C:x", "sw=1 keys=0 corr=0 join=0 pause=1")
RuleIs("no action at all: every wait goes", R5, "W:1 | F:A | M:A,max | W:600-1400", "F:A | M:A,max", 2)
RuleIs("a range wait at the edge goes too", R5, "C:x | W:600-1400", "C:x", 1)
TidyIs("bring-up-this-window take: the focus stays, the pauses go",
    "W:400 | F:A | W:300", "F:A", "sw=0 keys=0 corr=0 join=0 pause=2")

; ---------- 6. Interplay -----------------------------------------------------
Say("--- the whole tidy")
TidyIs("a typo fixed then the rest typed: one text",
    "F:A | C:Name | T:Smitj | B | W:500 | T:h", "F:A | C:Name | T:Smith",
    "sw=0 keys=0 corr=1 join=1 pause=0")
TidyIs("Alt+Tab, a passed window and edge pauses",
    "W:800 | F:A | C:OK | K:!{Tab} | F:B | W:200 | F:C | C:Go | W:1500",
    "F:A | C:OK | W:200 | F:C | C:Go", "sw=1 keys=1 corr=0 join=0 pause=2")
TidyIs("typing split across a passed window joins after the windows rejoin",
    "F:A | T:Zebra | W:300 | F:B | W:300 | F:A | T: Holdings", "F:A | T:Zebra Holdings",
    "sw=1 keys=0 corr=0 join=1 pause=0")
TidyIs("a Backspace with no typing after it keeps its window (it may have rejected a suggestion)",
    "F:A | C:x | F:B | T:q | B | F:C | C:y", "F:A | C:x | F:B | T:q | B | F:C | C:y",
    "sw=0 keys=0 corr=0 join=0 pause=0")
TidyIs("a take that needs three passes settles (each pass uncovers the next)",
    "K:#{1} | F:B | K:#{1} | F:A | K:#{1} | X:focus,A,x.exe,", "X:focus,A,x.exe,",
    "sw=2 keys=3 corr=0 join=0 pause=0")
TidyIs("nothing to do = unchanged", "F:A | C:OK | T:Smith | K:{Enter}", "F:A | C:OK | T:Smith | K:{Enter}",
    "sw=0 keys=0 corr=0 join=0 pause=0")
TidyIs("an empty take", "", "", "sw=0 keys=0 corr=0 join=0 pause=0")
r := TidyIs("only waits merged: changed, but no sentence", "C:x | W:500 | W:500 | C:y", "C:x | W:1000 | C:y")
Check("... summary is blank", r.summary == "", r.summary)
r := RecTidy(TakeOf("C:x"))
Check("unchanged: summary blank, changed false, meta blank", r.summary == "" && !r.changed && r.meta == "")
Check("counts is a Map with every key at 0", r.counts is Map && r.counts.Count = 5
    && CountsText(r.counts) == "sw=0 keys=0 corr=0 join=0 pause=0")
r := RecTidy(TakeOf("F:A | C:OK | F:B"), MetaFor(TakeOf("F:A | C:OK | F:B")), {stopTick: 3300})
r2 := RecTidy(r.steps)
Check("RecTidy(RecTidy(x).steps).changed is false", !r2.changed, ShowTake(r2.steps))

; ---------- 7. Metadata stays parallel -----------------------------------
Say("--- metadata")
st := TakeOf("W:9 | F:A | T:Smi | W:100 | T:th | C:x | W:5 | W:6 | C:y | F:B | M:B,max | F:C | C:z | F:B | C:w")
mt := MetaFor(st)
r := RecTidy(st, mt, {stopTick: 99999})
want := "F:A | T:Smith | C:x | W:11 | C:y | F:C | C:z | F:B | M:B,max | C:w"
ticks := ""
for m in r.meta
    ticks .= (A_Index > 1 ? "," : "") (IsObject(m) ? m.tick : "-")
Check("the take", ShowTake(r.steps) == want, ShowTake(r.steps))
; F:A=2, joined text keeps the first piece's (3), C:x=6, merged wait keeps
; the first (7), C:y=9, F:C=12, C:z=13, F:B=14, the travelling move keeps
; its own (11), C:w=15
Check("each kept step carries its own metadata", ticks == "2000,3000,6000,7000,9000,12000,13000,14000,11000,15000", ticks)
Check("the metadata objects are the ones given (not rebuilt)", r.meta.Length && r.meta[1] == mt[2])
r := RecTidy(st, [{tick: 1}])
Check("a length mismatch returns meta blank", r.meta == "")
r := RecTidy(TakeOf("C:x"), [""])
Check("blank meta items are kept as blank", (r.meta is Array) && r.meta.Length = 1 && r.meta[1] == "")

; ---------- 8. Summary sentences ---------------------------------------------
Say("--- summary")
SumOf(sw, k, c, j, p) {
    m := RecTidyNewCounts()
    m["switches"] := sw, m["switchKeys"] := k, m["corrections"] := c, m["joined"] := j, m["pauses"] := p
    return RecTidySummary(m)
}
Check("nothing = blank", SumOf(0, 0, 0, 0, 0) == "")
Check("one part, singular", SumOf(1, 0, 0, 0, 0) == "Tidied up: 1 window switch you only passed through.", SumOf(1, 0, 0, 0, 0))
Check("one part, plural", SumOf(2, 0, 0, 0, 0) == "Tidied up: 2 window switches you only passed through.", SumOf(2, 0, 0, 0, 0))
Check("two parts joined with and",
    SumOf(2, 1, 0, 0, 0) == "Tidied up: 2 window switches you only passed through and 1 Alt+Tab or Windows-key press.",
    SumOf(2, 1, 0, 0, 0))
Check("three parts: commas then and",
    SumOf(0, 2, 1, 0, 3) == "Tidied up: 2 Alt+Tab or Windows-key presses, 1 typing correction and 3 pauses at the start or end.",
    SumOf(0, 2, 1, 0, 3))
Check("all five, in order",
    SumOf(1, 1, 2, 3, 1) == "Tidied up: 1 window switch you only passed through, 1 Alt+Tab or Windows-key press, 2 typing corrections, 3 split pieces of typing joined and 1 pause at the start or end.",
    SumOf(1, 1, 2, 3, 1))
Check("joined singular", SumOf(0, 0, 0, 1, 0) == "Tidied up: 1 split piece of typing joined.", SumOf(0, 0, 0, 1, 0))
Check("garbage counts give blank", RecTidySummary("x") == "" && RecTidySummary(Map()) == "")
r := RecTidy(TakeOf("W:800 | F:A | C:OK | K:!{Tab} | K:#{Tab} | F:B | F:C | T:Smitg | B | T:h | W:100 | T: Ltd | C:Go | W:1500"))
Check("a real take's sentence",
    r.summary == "Tidied up: 1 window switch you only passed through, 2 Alt+Tab or Windows-key presses, 1 typing correction, 2 split pieces of typing joined and 2 pauses at the start or end.",
    r.summary " / " ShowTake(r.steps))

; ---------- 9. Fail-safe -------------------------------------------------------
Say("--- fail-safe")
class TidyBadStep extends Array {
    Has(i) {
        throw Error("boom")
    }
}
bad := TidyBadStep()
bad.Push("click", "Win", "OK", "")
st := [["keys", "!{Tab}", "", ""], ["wait", "500", "", ""], bad]
mt := [{tick: 1}, {tick: 2}, {tick: 3}]
r := ""
threw := false
try r := RecTidy(st, mt, {stopTick: 5})
catch
    threw := true
Check("an internal error does not escape", !threw)
Check("... and the take comes back untouched (a copy, nothing half cleaned)",
    IsObject(r) && r.steps.Length = 3 && r.steps[1][2] == "!{Tab}" && r.steps[1] != st[1]
    && !r.changed && r.summary == "" && r.meta is Array && r.meta.Length = 3)
r := RecTidyRuleSwitchKeys(st)
Check("a single rule fails safe too", r.n = 0 && r.steps.Length = 3)
class TidyBadTake extends Array {
    Has(i) {
        throw Error("boom")
    }
}
bt := TidyBadTake()
bt.Push(["keys", "!{Tab}", "", ""])
threw := false
try r := RecTidy(bt)
catch
    threw := true
Check("even a take whose copy throws comes back (as given)", !threw && !r.changed && r.steps == bt)

; ---------- 10. Garbage --------------------------------------------------------
Say("--- garbage")
holes := []
holes.Length := 3
holes[2] := ["click", "Win", "OK"]
garbage := ["", 0, 42, 1.5, "text", {}, Map(), [], [1], [[]], [["text"]], [["keys"]], [["text", {}]]
    , [["text", {}], ["keys", "{Backspace}"]], [[1, 2, 3, 4, 5, 6]], [["wait"], ["wait", "x"], ["wait", "-5"]]
    , [{}, Map(), 3, "x"], holes, [["focus"], ["focus"], ["move"]], [["wait", 500], ["wait", 700], ["click"]]
    , [["text", 12], ["text", 34]], [["wait", "99999999999999999999"], ["wait", "1"], ["click"]]
    , [["focus", {}], ["click"], ["focus", {}]], [["text", "a", {x: 1}], ["text", "b"]]]
metas := ["", "x", 5, [], [1, 2], Map()]
ctxs := ["", "x", {stopTick: "abc"}, Map("stopTick", 5000), {stopTick: {}}]
gFail := 0, gDetail := ""
for g in garbage {
    gi := A_Index
    for m in metas {
        for c in ctxs {
            try {
                r := RecTidy(g, m, c)
                if !(IsObject(r) && r.HasOwnProp("steps") && r.HasOwnProp("summary") && (r.counts is Map))
                    throw Error("bad shape")
                if (g is Array) && !(r.steps is Array)
                    throw Error("lost the array")
            } catch as e {
                gFail++, gDetail := "garbage #" gi ": " e.Message
            }
        }
    }
}
Check("garbage never throws (" garbage.Length * metas.Length * ctxs.Length " calls)", !gFail, gDetail)
r := RecTidy([["text", 12], ["text", 34]])
Check("number fields are read as text (12 + 34 joins to 1234)", r.steps.Length = 1 && r.steps[1][2] == "1234", ShowTake(r.steps))
r := RecTidy([["text", "a", {x: 1}], ["text", "b"]])
Check("an object in a field survives the join untouched", r.steps.Length = 1 && IsObject(r.steps[1][3]))
r := RecTidy([["text", {}], ["keys", "{Backspace}"]])
Check("a text whose value is an object is not touched", r.steps.Length = 2)
r := RecTidy([["wait", "99999999999999999999"], ["wait", "1"], ["click"]])
Check("huge wait numbers don't overflow (edge pauses remove them)", r.steps.Length = 1, ShowTake(r.steps))
r := RecTidy([["click"], ["wait", "99999999999999999999"], ["wait", "1"], ["click"]])
Check("huge wait numbers merge to the cap", r.steps.Length = 3 && r.steps[2][2] == "30000", ShowTake(r.steps))
r := RecTidy("not a take")
Check("a non-array take comes back as given", r.steps == "not a take" && !r.changed)

; ---------- 11. Properties over generated takes --------------------------------
Say("--- properties")
seed := 20261110
Rnd(n) {        ; 1..n, from a fixed-seed linear congruential generator
    global seed
    seed := Mod(seed * 1103515245 + 12345, 2147483648)
    return Mod(seed // 65536, n) + 1
}
Pick(arr) => arr[Rnd(arr.Length)]

GenStep() {
    switch Rnd(16) {
        case 1, 2: return ["focus", Pick(["Notepad", "Excel", "Ledger", "notepad", "EXCEL"]), Pick(["", "notepad.exe"]), ""]
        case 3: return ["move", Pick(["Notepad", "Excel", "Ledger"]), Pick(["max", "left"]), ""]
        case 4, 5, 6: return [Pick(["wait", "wait", "Wait"]), Pick(["100", "800", "1500", "3000", "4999", "5001", "6000", "25000", "600-1400", "0"]), "", ""]
        case 7, 8: return [Pick(["text", "text", "Text"]), Pick(["Smith", "James", "Zebra", " Holdings", "x", "{", "}", "{{Client}}", "ab", Chr(0x1F600)]), "", ""]
        case 9, 10: return ["keys", "{Backspace}", "", ""]
        case 11: return ["keys", Pick(["!{Tab}", "#{1}", "!+{Tab}", "#{Tab}"]), "", ""]
        case 12: return ["keys", Pick(["{Tab}", "#{h}", "{Enter}", "^{Tab}", "+{Backspace}"]), "", ""]
        case 13: return ["click", "Win", Pick(["OK", "Save", "Name"]), ""]
        case 14: return [Pick(["ask", "hover", "collect"]), "Client", "", ""]
        case 15: return ["dblclick", "Win", "Row", ""]
        default: return Pick([["run", "notepad.exe", "", ""], ["rclick", "Win", "Cell", ""], ["close", "Notepad", "", ""]])
    }
}

; The actions that must never disappear (anything but a text, a plain
; Backspace and a switch key), in order, as one string.
KeptActions(steps) {
    s := ""
    for st in steps {
        if !RecTidyIsAction(st) || RecTidyIsSwitchKey(st) || RecTidyIsBackspace(st)
            || StrLower(RecTidyF(st, 1)) = "text"
            continue
        s .= ShowStep(st) " / "
    }
    return s
}
; A switch key left in the result although a focus step follows it.
CoveredSwitchLeft(steps) {
    ents := RecTidyWrap(steps, "")
    for i, e in ents
        if RecTidyIsSwitchKey(e.s) && RecTidySwitchCovered(ents, i)
            return true
    return false
}
CountIf(steps, fn) {
    n := 0
    for st in steps
        n += fn(st) ? 1 : 0
    return n
}

N := 400
pf := Map()
for name in ["idem", "idemMeta", "untouched", "metaPar", "actions", "noSwitch", "bsCount", "unchangedEq", "summary", "determ", "threw", "fresh"]
    pf[name] := ""
loop N {
    take := []
    loop Rnd(15) - 1
        take.Push(GenStep())
    meta := "", ctx := ""
    mode := Rnd(4)
    if (mode >= 2) {
        meta := [], t := 10000
        for s in take {
            t += Rnd(3000)
            meta.Push(Rnd(10) = 1 ? "" : {tick: t, hwnd: Rnd(5)})
        }
        if (mode >= 3)
            ctx := {stopTick: t + Rnd(4000)}
        if (mode = 4)
            ctx.startTick := 10000 + Rnd(3000)
    }
    if (mode = 1 && Rnd(2) = 1)
        meta := [{tick: 1}]            ; a mismatch
    spec := ShowTake(take)
    before := Ser(take), beforeMeta := Ser(meta)
    try {
        r := RecTidy(take, meta, ctx)
        if (Ser(take) != before || Ser(meta) != beforeMeta)
            pf["untouched"] := pf["untouched"] || spec
        if RecTidy(r.steps).changed
            pf["idem"] := pf["idem"] || spec
        if RecTidy(r.steps, r.meta, ctx).changed
            pf["idemMeta"] := pf["idemMeta"] || spec
        ; metadata parallel
        if RecTidyMetaOk(take, meta) {
            idx := Map()
            for m in meta
                if IsObject(m)
                    idx[ObjPtr(m)] := A_Index
            ok := (r.meta is Array) && r.meta.Length = r.steps.Length
            if ok {
                for m in r.meta {
                    if !IsObject(m)
                        continue
                    if !idx.Has(ObjPtr(m)) || StrLower(RecTidyF(take[idx[ObjPtr(m)]], 1)) != StrLower(RecTidyF(r.steps[A_Index], 1)) {
                        ok := false
                        break
                    }
                }
            }
            if !ok
                pf["metaPar"] := pf["metaPar"] || spec
        } else if (r.meta !== "")
            pf["metaPar"] := pf["metaPar"] || spec
        ; the result is built of new arrays: no step array is shared with
        ; the input, so a caller editing the result can't edit the take
        mine := Map()
        for s in take
            mine[ObjPtr(s)] := true
        for s in r.steps
            if mine.Has(ObjPtr(s))
                pf["fresh"] := pf["fresh"] || spec
        if (KeptActions(take) !== KeptActions(r.steps))
            pf["actions"] := pf["actions"] || spec
        if CoveredSwitchLeft(r.steps)
            pf["noSwitch"] := pf["noSwitch"] || spec
        if CountIf(r.steps, RecTidyIsBackspace) > CountIf(take, RecTidyIsBackspace)
            pf["bsCount"] := pf["bsCount"] || spec
        if (!r.changed && Ser(r.steps) != before)
            pf["unchangedEq"] := pf["unchangedEq"] || spec
        if (r.summary != "" && !r.changed) || (r.summary = "" && RecTidySummary(r.counts) != "")
            pf["summary"] := pf["summary"] || spec
        r2 := RecTidy(take, meta, ctx)
        if (Ser(r2.steps) != Ser(r.steps) || r2.summary !== r.summary)
            pf["determ"] := pf["determ"] || spec
    } catch as e {
        pf["threw"] := pf["threw"] || spec " (" e.Message ")"
    }
}
Check("P: tidying the result again changes nothing (" N " takes)", pf["idem"] == "", pf["idem"])
Check("P: ... also with the metadata and stop time", pf["idemMeta"] == "", pf["idemMeta"])
Check("P: the input steps and meta are never modified", pf["untouched"] == "", pf["untouched"])
Check("P: the result's steps are new arrays (none shared with the input)", pf["fresh"] == "", pf["fresh"])
Check("P: meta stays parallel (same length, each item the one its step came with)", pf["metaPar"] == "", pf["metaPar"])
Check("P: no action disappears but a used Backspace, a joined/emptied text, a switch key", pf["actions"] == "", pf["actions"])
Check("P: no switch key is left that a focus step follows", pf["noSwitch"] == "", pf["noSwitch"])
Check("P: never more Backspaces than went in", pf["bsCount"] == "", pf["bsCount"])
Check("P: changed=false means the steps are identical", pf["unchangedEq"] == "", pf["unchangedEq"])
Check("P: a sentence only with a change, and always with a count", pf["summary"] == "", pf["summary"])
Check("P: the same take tidies the same way twice", pf["determ"] == "", pf["determ"])
Check("P: never throws", pf["threw"] == "", pf["threw"])

TestEnd()
