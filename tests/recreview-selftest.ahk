#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for lib\RecReview.ahk: after a recording, which typed
;  values could change each run, the inputs they make, their names, and
;  writing {{Name}} into the steps -- plus the REAL "Recording Finished"
;  dialog.
;
;  1. The pure functions, in-process, by table: every item kind, the
;     punctuation rules, 8 vs 9 words, numbers per slot, tokens left
;     alone, movefile's last folder only, every date format with a fixed
;     "today" plus the boundary and tie-break cases, caption de-duplication,
;     the 18-item cap; groups; default names; every name-check sentence;
;     Apply's byte-exactness; then properties over generated takes and
;     garbage input.
;  2. The dialog, in a child process (tests\recreview-dialog-target.ahk)
;     pinned to the PID it was launched with, driven only by control
;     handle (WM_COMMAND, BM_SETCHECK, WM_SETTEXT -- no Send, no
;     foreground dependence). The child writes what each dialog returned
;     to a file in %TEMP%. Every caption is measured against its control,
;     every control checked against the client area, and the dialog's
;     height against 680 logical pixels.
;
;  Fixture values are made up (Smith, James, Zebra Holdings). ASCII only:
;  the ellipsis and the dash are built with Chr().
; ============================================================
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\RecReview.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("recreview-selftest")
ELL := Chr(0x2026)
DASH := Chr(0x2014)
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-build4-recreview-" myPid
try DirDelete(fx, true)
DirCreate(fx)
childPid := 0
OnExit(KillChild)
; Every exit path (the early ones too) ends the child and removes the
; fixture folder. Returns 0: a non-zero OnExit return would veto the exit.
KillChild(*) {
    global childPid, fx
    if (childPid && ProcessExist(childPid)) {
        ProcessClose(childPid)
        ProcessWaitClose(childPid, 3)
    }
    try DirDelete(fx, true)
    return 0
}
T := "20261110"

; ---------- helpers --------------------------------------------------------

Ser(steps) {
    if !(steps is Array)
        return "<not an array>"
    s := ""
    for i, st in steps {
        f := ""
        if (st is Array) {
            for j, v in st
                f .= (j > 1 ? "|" : "") (IsObject(v) ? "<obj>" : v)
        } else
            f := "<" Type(st) ">"
        s .= (i > 1 ? " // " : "") f
    }
    return s
}
Caps(m) {
    s := ""
    for i, it in m.items
        s .= (i > 1 ? " / " : "") it.caption
    return s
}
Ids(m) {
    s := ""
    for i, it in m.items
        s .= (i > 1 ? " / " : "") it.id
    return s
}
Grp(gs) {
    s := ""
    for i, g in gs
        s .= (i > 1 ? " / " : "") g.text "=" g.key "=" g.kind
    return s
}
Arr(a) {
    s := ""
    for i, v in a
        s .= (i > 1 ? " / " : "") v
    return s
}
Ticks(ids*) {
    m := Map()
    for id in ids
        m[id] := true
    return m
}
Model1(text, today := "20261110") => RecReviewModel([["text", text, "", ""]], today)
ItemOf(m, kind) {
    for it in m.items
        if (it.kind = kind)
            return it
    return 0
}

; ---------- 1a. items: words and punctuation ------------------------------
m := Model1("Smith, John")
Check("words: one item per word, punctuation off", Caps(m) == "Smith / John" && Ids(m) == "smith / john", Caps(m))
m := Model1('Paid (Smith) "James" ' "'Zebra'" ' Holdings. Done!')
Check("words: leading ( [ quote and trailing ) ] quote . ! come off",
    Caps(m) == "Paid / Smith / James / Zebra / Holdings / Done", Caps(m))
m := Model1("[Smith]; James: Zebra? Holdings,")
Check("words: brackets, semicolon, colon, ? and comma come off", Caps(m) == "Smith / James / Zebra / Holdings", Caps(m))
m := Model1("etc.. Inc.,")
Check("words: only ONE trailing . comes off", Caps(m) == "etc. / Inc", Caps(m))
m := Model1("Smith ( . `" James")
Check("words: a run with nothing left is not a word", Caps(m) == "Smith / James", Caps(m))
m := Model1("Smith - James & Zebra")
Check("words: a run with no letter or digit (- &) is not offered", Caps(m) == "Smith / James / Zebra", Caps(m))
Check("...but it still separates the words around it",
    Grp(RecReviewGroups(m, Ticks("smith", "james"))) == "Smith=smith=words / James=james=words", Grp(RecReviewGroups(m, Ticks("smith", "james"))))
m := Model1("11/10/2026-11/10/2026 Smith")
Check("...nor the dash between two dates", Caps(m) == "11/10/2026  (today's date) / Smith", Caps(m))
m := Model1("Smith's 2025 return for Smith")
Check("words: a trailing 's comes off (Smith's is the word Smith)", Caps(m) == "Smith / 2025 / return / for" && Ids(m) == "smith / 2025 / return / for", Caps(m))
r := RecReviewApply([["text", "Smith's 2025 return for Smith", "", ""]], Ticks("smith"), Map(), T)
Check("...and stays as typed after the input", Ser(r) == "text|{{Client}}'s 2025 return for {{Client}}||", Ser(r))
m := Model1("Smith" Chr(0x2019) "s file, James's, it's")
Check("...a curly apostrophe too, and after other punctuation", Caps(m) == "Smith / file / James / it", Caps(m))
m := Model1("SMITH, smith Smith")
Check("words: distinct without case, caption = first spelling", Caps(m) == "SMITH" && Ids(m) == "smith", Caps(m))
m := Model1("Smith Smithson")
Check("words: a longer word is its own word", Caps(m) == "Smith / Smithson", Caps(m))
m := Model1("W-2 Smith-James")
Check("words: a hyphenated run is one word", Caps(m) == "W-2 / Smith-James", Caps(m))
m := Model1("{Enter} Smith num:1 date:x whole:y")
Check("words: a brace or an id spelling is never offered", Caps(m) == "Smith", Caps(m))

; ---------- 1b. 8 vs 9 words, whole values ---------------------------------
m := Model1("a b c d e f g h")
Check("8 words: one item per word", m.items.Length = 8 && ItemOf(m, "word") && !ItemOf(m, "whole"), Caps(m))
m := Model1("a b c d e f g h i")
Check("9 words: one WHOLE item, no word items", m.items.Length = 1 && m.items[1].kind = "whole"
    && m.items[1].caption == "a b c d e f g h i" && m.items[1].id == "whole:a b c d e f g h i", Caps(m))
long := "Zebra Holdings paid Smith and James for the tax return work"
m := Model1(long)
Check("whole: caption = first 40 characters + an ellipsis",
    m.items.Length = 1 && m.items[1].caption == SubStr(long, 1, 40) ELL, Caps(m))
m := RecReviewModel([["text", long, "", ""], ["fill", "W", "L", long], ["text", long " ok", "", ""]], T)
Check("whole: one item per distinct value (exact text)", m.items.Length = 2
    && m.items[1].id == "whole:" long && m.items[2].id == "whole:" long " ok", Ids(m))
m := Model1("{{Client}} a b c d e f g h i")
Check("whole: a long value holding a {{token}} offers nothing", m.items.Length = 0, Caps(m))
m := Model1("a b c d e f g h {{Client}}")
Check("8 words plus a {{token}} is still short (tokens don't count)", m.items.Length = 8 && !ItemOf(m, "whole"), Caps(m))
v40 := "Zebra paid Smith and James for tax job x"
m := Model1(v40)
Check("whole: a 40-character value is shown whole, no ellipsis", StrLen(v40) = 40 && m.items.Length = 1
    && m.items[1].caption == v40, Caps(m))
m := RecReviewModel([["text", long, "", ""], ["text", StrUpper(long), "", ""]], T)
Check("whole: two values that differ only in case get (1st) / (2nd)",
    m.items.Length = 2 && m.items[1].caption == SubStr(long, 1, 40) ELL " (1st)"
    && m.items[2].caption == SubStr(StrUpper(long), 1, 40) ELL " (2nd)", Caps(m))
m := Model1("Nov 10, 2026 a b c d e f g")
Check("a date stretch counts as ONE word (date + 7 words = short)",
    m.items.Length = 8 && m.items[1].kind = "date" && m.items[8].caption == "g", Caps(m))
m := Model1("Nov 10, 2026 a b c d e f g h")
Check("...date + 8 words = long: whole item plus the date",
    m.items.Length = 2 && m.items[1].kind = "whole" && m.items[2].kind = "date", Caps(m))

; ---------- 1c. numbers ----------------------------------------------------
for v in ["0", "1,250.00", "$45", "123-45-6789", " (12.5%) ", "+1 555 0100", "-3"] {
    m := Model1(v)
    Check("number: '" v "' is ONE number item, caption = the value",
        m.items.Length = 1 && m.items[1].kind = "number" && m.items[1].caption == Trim(v)
        && m.items[1].id == "num:1", Caps(m))
}
for v in ["1.2.3", "12a", "1/2"] {
    m := Model1(v)
    Check("not a number: '" v "' (a word instead)", m.items.Length = 1 && m.items[1].kind = "word", Caps(m))
}
for v in ["-", "$"] {
    m := Model1(v)
    Check("not a number and not a word: '" v "'", m.items.Length = 0, Caps(m))
}
m := Model1(".")
Check("not a number and not a word: '.'", m.items.Length = 0)
m := RecReviewModel([["text", "0", "", ""], ["fill", "W", "Amount", "0"]], T)
Check("numbers: two slots holding 0 are two items, captions made unique",
    Ids(m) == "num:1 / num:2" && Caps(m) == "0 (1st) / 0 (2nd)", Caps(m))
m := RecReviewModel([["text", "45", "", ""], ["text", "Box 45", "", ""]], T)
Check("numbers: a number slot and the same word elsewhere stay separate",
    Ids(m) == "num:1 / box / 45" && Caps(m) == "45 (1st) / Box / 45 (2nd)", Caps(m))
r := RecReviewApply([["text", "45", "", ""], ["text", "Box 45", "", ""]], Ticks("45"), Map(), T)
Check("numbers: a word is never matched inside a number slot",
    Ser(r) == "text|45|| // text|Box {{Client}}||", Ser(r))

; ---------- 1d. slots and tokens -------------------------------------------
m := RecReviewModel([["fill", "Smith Window", "Smith Label", "Zebra Holdings"]
    , ["renamefile", "{{Download}} James", "Bravo W-2", "Charlie"]
    , ["text", "Delta", "Echo", "Foxtrot"]
    , ["keys", "Golf", "", ""], ["ask", "Hotel", "", ""], ["focus", "India", "", ""]
    , ["TEXT", "Juliet", "", ""], ["collect", "Kilo", "", ""]], T)
Check("slots: fill c, renamefile b, text a (type without case) -- nothing else",
    Caps(m) == "Zebra / Holdings / Bravo / W-2 / Delta / Juliet", Caps(m))
for v in ["C:\Clients\Smith", "C:\Clients\Smith\", "Smith"] {
    m := RecReviewModel([["movefile", "{{Download}}", v, ""]], T)
    Check("movefile: only the last folder of '" v "'", Caps(m) == "Smith", Caps(m))
}
m := RecReviewModel([["movefile", "{{Download}}", "C:\Clients\{{Client}}", ""]], T)
Check("movefile: a last folder that is a token offers nothing", m.items.Length = 0, Caps(m))
m := RecReviewModel([["text", "   ", "", ""], ["fill", "a", "b", ""], ["text", "{{Client}}", "", ""]], T)
Check("slots: blank slots and lone tokens offer nothing", m.items.Length = 0, Caps(m))
m := Model1("{{Client}} Smith {{Smith}}")
Check("tokens: never offered, the text around them is", Caps(m) == "Smith", Caps(m))
m := Model1("{{x}}5")
Check("tokens: a slot with a token is never a number slot", m.items.Length = 1 && m.items[1].kind = "word", Caps(m))
; a Backspace after the slot deletes the end of whatever is typed there each
; run, so nothing but its dates is offered
m := RecReviewModel([["click", "W", "Last name", ""], ["text", "Smithh", "", ""], ["wait", "6000", "", ""]
    , ["keys", "{Backspace}", "", ""], ["keys", "{Tab}", "", ""]], T)
Check("backspace: a slot a Backspace follows (waits between) offers no word", m.items.Length = 0, Caps(m))
for k in ["{BS}", "^{Backspace}", "{Backspace 3}", "+{BS}"] {
    m := RecReviewModel([["text", "250", "", ""], ["keys", k, "", ""]], T)
    Check("backspace: " k " counts too (a number slot offers nothing)", m.items.Length = 0, Caps(m))
}
m := RecReviewModel([["text", "2026-11-10 Smith", "", ""], ["keys", "{Backspace}", "", ""]], T)
Check("backspace: its dates are still offered", Ids(m) == "date:2026-11-10", Ids(m))
m := RecReviewModel([["text", "Smith", "", ""], ["keys", "{Tab}", "", ""], ["keys", "{Backspace}", "", ""]], T)
Check("backspace: a key between leaves the slot alone", Ids(m) == "smith", Ids(m))
r := RecReviewApply([["text", "Smith", "", ""], ["text", "Smith", "", ""], ["keys", "{Backspace}", "", ""]], Ticks("smith"), Map(), T)
Check("backspace: Apply leaves that slot as typed", Ser(r) == "text|{{Client}}|| // text|Smith|| // keys|{Backspace}||", Ser(r))

; ---------- 1e. dates --------------------------------------------------------
fmts := RecReviewDateFormats()
Check("21 date formats, YYYY-MM-DD first", fmts.Length = 21 && fmts[1] == "YYYY-MM-DD")
for today in ["20260305", "20261110"] {
    strs := Map()
    for f in fmts {
        ok := false
        strs[f] := WfDateFormat(f, &ok, today)
    }
    for f in fmts {
        s := strs[f]
        want := ""
        for g in fmts
            if (want = "" && StrCompare(strs[g], s) = 0)
                want := g
        m := Model1("Paid " s " ok", today)
        it := ItemOf(m, "date")
        defWant := SubStr(want, 1, 2) != "DD"     ; both test days are 12 or less
        Check("date " today " " f ": '" s "' found, format " want (defWant ? ", pre-ticked" : ", not pre-ticked"),
            IsObject(it) && it.fmt == want && it.caption == s "  (today's date)" && it.def = defWant
            && it.id == "date:" s && Caps(m) == "Paid / " s "  (today's date) / ok", Caps(m))
        r := RecReviewApply([["text", "Paid " s " ok", "", ""]], Ticks("date:" s), Map(), today)
        tok := want = "YYYY-MM-DD" ? "{{date}}" : "{{date:" want "}}"
        Check("...applied as " tok, Ser(r) == "text|Paid " tok " ok||", Ser(r))
    }
}
Check("tie-break: day = month gives MM-DD-YYYY", ItemOf(Model1("11-11-2026", "20261111"), "date").fmt == "MM-DD-YYYY")
it := ItemOf(Model1("10/11/2026"), "date")
Check("day-first 10/11/2026 (also October 11) is offered but not pre-ticked",
    IsObject(it) && it.fmt == "DD/MM/YYYY" && it.def = false)
it := ItemOf(Model1("25/11/2026", "20261125"), "date")
Check("day-first 25/11/2026 (day over 12) is pre-ticked", IsObject(it) && it.fmt == "DD/MM/YYYY" && it.def = true)
it := ItemOf(Model1("13.11.2026", "20261113"), "date")
Check("...13.11.2026 too", IsObject(it) && it.fmt == "DD.MM.YYYY" && it.def = true)
Check("tie-break: M/D/YYYY that equals MM/DD/YYYY reads as MM/DD/YYYY",
    ItemOf(Model1("11/10/2026"), "date").fmt == "MM/DD/YYYY")
it := ItemOf(Model1("11/10/2020", "20201110"), "date")
Check("longest match at a position: 11/10/2020 is MM/DD/YYYY, not MM/DD/YY + 20",
    IsObject(it) && it.fmt == "MM/DD/YYYY" && it.text == "11/10/2020")
for v in ["x2026-11-10", "2026-11-10x", "12026-11-10", "2026-11-101", "2026-11-09", "W2026-11-10"]
    Check("date boundary: no date in '" v "'", !ItemOf(Model1(v), "date"), Caps(Model1(v)))
for v in ["(2026-11-10)", "2026-11-10.", "Due:2026-11-10", "2026-11-10,"]
    Check("date boundary: a date in '" v "'", IsObject(ItemOf(Model1(v), "date")), Caps(Model1(v)))
mn := FormatTime(T, "MMMM")
it := ItemOf(Model1(StrUpper(mn) " 10, 2026"), "date")
Check("month names without case; caption as typed", IsObject(it) && it.fmt == "MMMM D, YYYY"
    && it.caption == StrUpper(mn) " 10, 2026  (today's date)", IsObject(it) ? it.caption : "")
m := Model1("20261110")
Check("a slot that is today's YYYYMMDD is a date, not a number",
    m.items.Length = 1 && m.items[1].kind = "date" && m.items[1].fmt == "YYYYMMDD", Caps(m))
m := Model1("2026-11-10 to 11/10/2026")
Check("two date stretches in one slot", Ids(m) == "date:2026-11-10 / to / date:11/10/2026", Ids(m))
m := RecReviewModel([["text", "2026-11-10", "", ""], ["renamefile", "x", "2026-11-10 W-2", ""]], T)
Check("the same date text twice is one item", Ids(m) == "date:2026-11-10 / w-2", Ids(m))
m := RecReviewModel([["text", "2026-11-10", "", ""]], "garbage")
Check("today garbage = now (the YYYYMMDD of now is found)",
    RecReviewModel([["text", FormatTime(A_Now, "yyyy-MM-dd"), "", ""]], "garbage").items[1].kind = "date")

; ---------- 1f. captions and the cap ----------------------------------------
m := Model1("Save Smith")
Check("a word equal to a button caption gets (typed)", Caps(m) == "Save (typed) / Smith", Caps(m))
m := Model1("save keep")
Check("...compared without case", Caps(m) == "save (typed) / keep", Caps(m))
m := RecReviewModel([["text", "0", "", ""], ["text", "0", "", ""], ["text", "0", "", ""], ["text", "0", "", ""]], T)
Check("ordinals: (1st) (2nd) (3rd) (4th)", Caps(m) == "0 (1st) / 0 (2nd) / 0 (3rd) / 0 (4th)", Caps(m))
Check("ordinal spelling", RecReviewOrdinal(1) "," RecReviewOrdinal(2) "," RecReviewOrdinal(3) ","
    RecReviewOrdinal(11) "," RecReviewOrdinal(12) "," RecReviewOrdinal(13) "," RecReviewOrdinal(21) ","
    RecReviewOrdinal(22) == "1st,2nd,3rd,11th,12th,13th,21st,22nd")
many := [["text", "Alpha Bravo Charlie Delta Echo Foxtrot Golf", "", ""]
    , ["text", "Hotel India Juliet Kilo Lima Mike November", "", ""]
    , ["text", "Oscar Papa Quebec Romeo Sierra Tango Uniform", "", ""]]
m := RecReviewModel(many, T)
Check("cap: at most 18 items, more = the rest", m.items.Length = 18 && m.more = 3
    && m.items[18].caption == "Romeo" && m.items[1].caption == "Alpha", m.items.Length " " m.more)
Check("order: step order, then position", m.items[8].caption == "Hotel" && m.items[15].caption == "Oscar")

; ---------- 1g. groups -----------------------------------------------------
st := [["text", "Smith, John Paid", "", ""]]
m := RecReviewModel(st, T)
Check("groups: ticked words next to each other are ONE group, punctuation kept inside",
    Grp(RecReviewGroups(m, Ticks("smith", "john"))) == "Smith, John=smith, john=words",
    Grp(RecReviewGroups(m, Ticks("smith", "john"))))
Check("groups: nothing ticked = none", RecReviewGroups(m, Map()).Length = 0)
m := RecReviewModel([["text", "Smith John Paul", "", ""]], T)
Check("groups: an unticked word splits a run",
    Grp(RecReviewGroups(m, Ticks("smith", "paul"))) == "Smith=smith=words / Paul=paul=words")
m := RecReviewModel([["text", "Smith 2026-11-10 James", "", ""]], T)
Check("groups: a date splits a run (and never forms a group)",
    Grp(RecReviewGroups(m, Ticks("smith", "james", "date:2026-11-10"))) == "Smith=smith=words / James=james=words")
m := RecReviewModel([["text", "Smith {{X}} James", "", ""]], T)
Check("groups: a token splits a run",
    Grp(RecReviewGroups(m, Ticks("smith", "james"))) == "Smith=smith=words / James=james=words")
m := RecReviewModel([["text", "Smith", "", ""], ["renamefile", "x", "SMITH W-2", ""], ["movefile", "x", "C:\C\smith", ""]], T)
Check("groups: one key in several slots is one group",
    Grp(RecReviewGroups(m, Ticks("smith"))) == "Smith=smith=words")
m := RecReviewModel([["text", "John Smith", "", ""], ["renamefile", "x", "Smith W-2", ""]], T)
Check("groups: 'John Smith' and a lone 'Smith' are two groups",
    Grp(RecReviewGroups(m, Ticks("john", "smith"))) == "John Smith=john smith=words / Smith=smith=words")
m := RecReviewModel([["text", "Zebra  Holdings", "", ""], ["fill", "a", "b", "zebra holdings"]], T)
Check("groups: key lower-cased, spaces made one; text as first typed",
    Grp(RecReviewGroups(m, Ticks("zebra", "holdings"))) == "Zebra  Holdings=zebra holdings=words")
m := RecReviewModel([["text", "0", "", ""], ["fill", "W", "A", "0"], ["text", long, "", ""]], T)
Check("groups: each ticked number is its own group; a ticked whole value too",
    Grp(RecReviewGroups(m, Ticks("num:1", "num:2", "whole:" long))) == "0=num:1=number / 0=num:2=number / "
    long "=whole:" long "=whole")
m := RecReviewModel([["text", "Smith, John", "", ""]], T)
Check("groups: ticked may be an array parallel to the items",
    Grp(RecReviewGroups(m, [true, true])) == "Smith, John=smith, john=words")

; ---------- 1g2. how many name rows the dialog needs -------------------------
mg := RecReviewModel([["text", "John", "", ""], ["keys", "{Tab}", "", ""], ["text", "Smith", "", ""]
    , ["keys", "{Tab}", "", ""], ["text", "John Smith", "", ""]], T)
Check("max groups: John / Smith / John Smith can make 3 inputs from 2 words",
    RecReviewMaxGroups(mg) = 3 && Grp(RecReviewGroups(mg, Ticks("john", "smith"))) == "John=john=words / Smith=smith=words / John Smith=john smith=words",
    RecReviewMaxGroups(mg) " " Grp(RecReviewGroups(mg, Ticks("john", "smith"))))
mg := RecReviewModel([["text", "Smith, John", "", ""], ["text", "11/10/2026", "", ""], ["fill", "P", "A", "1,250.00"]
    , ["renamefile", "x", "2026-11-10 Smith W-2", ""], ["movefile", "x", "C:\Clients\Smith", ""]], T)
Check("max groups: a run of words gives one per two words, a number one, dates none", RecReviewMaxGroups(mg) = 4, RecReviewMaxGroups(mg))
Check("max groups: a separator starts a new run (Smith John - Zebra Holdings: 2)", RecReviewMaxGroups(Model1("Smith John - Zebra Holdings")) = 2
    , RecReviewMaxGroups(Model1("Smith John - Zebra Holdings")))
Check("max groups: only dates = 0; garbage = 0", RecReviewMaxGroups(Model1("2026-11-10")) = 0
    && RecReviewMaxGroups("x") = 0 && RecReviewMaxGroups({}) = 0)
mg := RecReviewModel([["text", long, "", ""], ["fill", "W", "L", long], ["text", "a b c", "", ""]], T)
Check("max groups: one whole value in two slots is one; a b c can make 2", RecReviewMaxGroups(mg) = 3, RecReviewMaxGroups(mg))

; ---------- 1h. default names ------------------------------------------------
gs := [{key: "num:1", text: "1", kind: "number"}, {key: "a", text: "a", kind: "words"}
    , {key: "num:2", text: "2", kind: "number"}, {key: "b", text: "b", kind: "words"}, {key: "w", text: "w", kind: "whole"}]
Check("names: Amount N for numbers, Client then Value N for the rest",
    Arr(RecReviewDefaultNames(gs)) == "Amount 1 / Client / Amount 2 / Value 2 / Value 3", Arr(RecReviewDefaultNames(gs)))
Check("names: taken (any case) moves on in the series",
    Arr(RecReviewDefaultNames(gs, ["client", "AMOUNT 1"])) == "Amount 2 / Value 1 / Amount 3 / Value 2 / Value 3",
    Arr(RecReviewDefaultNames(gs, ["client", "AMOUNT 1"])))
Check("names: Value 2 taken -> later groups step past it",
    Arr(RecReviewDefaultNames(gs, ["Value 2"])) == "Amount 1 / Client / Amount 2 / Value 3 / Value 4",
    Arr(RecReviewDefaultNames(gs, ["Value 2"])))
Check("names: a group whose value is 'Client' is never called Client",
    Arr(RecReviewDefaultNames([{key: "client", text: "Client", kind: "words"}])) == "Value 1")
Check("names: none for no groups", RecReviewDefaultNames([]).Length = 0)

; ---------- 1i. name checks --------------------------------------------------
m := RecReviewModel([["text", "Smith, John", "", ""], ["fill", "W", "A", "45"]], T)
tk := Ticks("smith", "john", "num:1")
gs := RecReviewGroups(m, tk)
Check("check: two groups for the check table", Grp(gs) == "Smith, John=smith, john=words / 45=num:1=number", Grp(gs))
CN(names) {
    global m, tk, gs, cnBad
    cnBad := 0
    return RecReviewCheckNames(gs, names, m.items, tk, &cnBad)
}
Check("check: good names pass", CN(["Client", "Fee"]) == "" && cnBad = 0)
Check("check: names are trimmed first", CN(["  Client  ", "Fee "]) == "")
Check("check: blank", CN(["Client", "  "]) == "Give every ticked value a short name " DASH
    " you'll be asked for it by that name." && cnBad = 2, CN(["Client", "  "]))
Check("check: braces", CN(["Cli{ent", "Fee"]) == "A name can't contain { } or |." && cnBad = 1)
Check("check: closing brace", CN(["Client", "Fee}"]) == "A name can't contain { } or |." && cnBad = 2)
Check("check: pipe", CN(["Cli|ent", "Fee"]) == "A name can't contain { } or |.")
long41 := ""
loop 41
    long41 .= "a"
Check("check: longer than 40", CN([long41, "Fee"]) == "Keep each name short " DASH " 40 characters at most."
    && cnBad = 1)
Check("check: exactly 40 is fine", CN([SubStr(long41, 1, 40), "Fee"]) == "")
Check("check: a built-in name", CN(["Client", "date"]) == '"date" already means something to VoiceKit '
    DASH " pick another name." && cnBad = 2, CN(["Client", "date"]))
Check("check: date:FORMAT is built in too", InStr(CN(["date:MM", "Fee"]), "already means something"))
Check("check: two the same (any case)", CN(["Client", "client"]) == 'Two values are both called "Client" '
    DASH " give each its own name." && cnBad = 1, CN(["Client", "client"]))
Check("check: the value itself (a group's text)", CN(["smith, john", "Fee"])
    == "A name can't be the value itself " DASH " call it what it is, like Client." && cnBad = 1)
Check("check: the value itself (a ticked word)", CN(["John", "Fee"])
    == "A name can't be the value itself " DASH " call it what it is, like Client.")
Check("check: the value itself (a number's text)", InStr(CN(["Client", "45"]), "the value itself") && cnBad = 2)
Check("check: an unticked word is a fine name", RecReviewCheckNames(RecReviewGroups(m, Ticks("smith"))
    , ["John"], m.items, Ticks("smith")) == "")
Check("check: names may be a Map by group key", RecReviewCheckNames(gs, Map("smith, john", "Client", "num:1", ""), m.items, tk, &cnBad)
    == "Give every ticked value a short name " DASH " you'll be asked for it by that name." && cnBad = 2)
Check("check: the first problem, groups in order", CN(["", "date"]) != "" && cnBad = 1)
w40 := ""
loop 40
    w40 .= "W"
Check("check: a long name is quoted cut to 20 characters", CN([w40, w40]) == 'Two values are both called "'
    SubStr(w40, 1, 20) ELL '" ' DASH " give each its own name." && cnBad = 1, CN([w40, w40]))
Check("...a name of 20 is quoted whole", InStr(CN([SubStr(w40, 1, 20), SubStr(w40, 1, 20)]), '"' SubStr(w40, 1, 20) '" '))
; defined: the names the workflow's own steps make (a waitfile's Download,
; a set's Total) can't be given to a value; a name it only asks for can
CD(names, defined) {
    global m, tk, gs, cnBad
    cnBad := 0
    return RecReviewCheckNames(gs, names, m.items, tk, &cnBad, defined)
}
Check("defined: a name the workflow makes itself is refused (any case, trimmed)",
    CD(["Client", " download "], ["Download", "Total"]) == '"download" is already a value this workflow makes itself '
    DASH " pick another name." && cnBad = 2, CD(["Client", " download "], ["Download", "Total"]))
Check("...quoted cut to 20 characters like the other refusals",
    CD([w40, "Fee"], [w40]) == '"' SubStr(w40, 1, 20) ELL '" is already a value this workflow makes itself '
    DASH " pick another name." && cnBad = 1, CD([w40, "Fee"], [w40]))
Check("...a name not in defined passes (an input the workflow already asks for is reused)",
    CD(["Client", "Fee"], ["Download", "Total"]) == "" && cnBad = 0)
Check("...no defined (left out, a non-array, junk entries) changes nothing",
    CN(["Client", "Download"]) == "" && CD(["Client", "Download"], "Download") == ""
    && CD(["Client", "Download"], [42, ["Download"], ""]) == "")
Check("...the built-in check still comes first", InStr(CD(["Client", "date"], ["date"]), "already means something to VoiceKit"))
r := RecReviewApplyFull([["text", "Smith", "", ""]], Ticks("smith"), ["Total"], T, [], ["total"])
Check("defined: applying never uses such a name, the default instead", Ser(r.steps) == "text|{{Client}}||"
    && Arr(r.names) == "Client", Ser(r.steps) " " Arr(r.names))
r := RecReviewApplyFull([["text", "Smith", "", ""]], Ticks("smith"), Map(), T, [], ["Client"])
Check("...and the defaults step past the defined names", Ser(r.steps) == "text|{{Value 1}}||", Ser(r.steps))
Check("...RecReviewApply passes it on", Ser(RecReviewApply([["text", "Smith", "", ""]], Ticks("smith"), ["Client"], T, [], ["CLIENT"]))
    == "text|{{Value 1}}||")
r := RecReviewApplyFull([["text", "Smith", "", ""]], Ticks("smith"), ["Client"], T, ["Client"], [])
Check("...an asked name typed again is reused, not replaced", Ser(r.steps) == "text|{{Client}}||", Ser(r.steps))

; ---------- 1j. apply --------------------------------------------------------
st := [["text", "  Smith,  John  ", "", ""]]
r := RecReviewApply(st, Ticks("smith"), Map(), T)
Check("apply: every other character byte for byte", Ser(r) == "text|  {{Client}},  John  ||", Ser(r))
r := RecReviewApply([["text", "Smith Smithson", "", ""]], Ticks("smith"), Map(), T)
Check("apply: Smith is not in Smithson", Ser(r) == "text|{{Client}} Smithson||", Ser(r))
r := RecReviewApply([["text", "Smith", "", ""], ["renamefile", "x", "SMITH W-2", ""], ["fill", "smith", "smith", "sMiTh"]]
    , Ticks("smith"), Map(), T)
Check("apply: occurrences without case, slots only",
    Ser(r) == "text|{{Client}}|| // renamefile|x|{{Client}} W-2| // fill|smith|smith|{{Client}}", Ser(r))
r := RecReviewApply([["movefile", "{{Download}}", "C:\Smith\Smith\", ""]], Ticks("smith"), Map(), T)
Check("apply: movefile's last folder only, trailing backslash kept",
    Ser(r) == "movefile|{{Download}}|C:\Smith\{{Client}}\|", Ser(r))
r := RecReviewApply([["text", "{{Smith}} Smith", "", ""]], Ticks("smith"), Map(), T)
Check("apply: tokens left alone", Ser(r) == "text|{{Smith}} {{Client}}||", Ser(r))
r := RecReviewApply([["fill", "Portal", "Amount", " $45 "]], Ticks("num:1"), Map("num:1", "Fee"), T)
Check("apply: a number slot keeps its surrounding spaces; names by group key", Ser(r) == "fill|Portal|Amount| {{Fee}} ", Ser(r))
r := RecReviewApply([["text", long, "", ""]], Ticks("whole:" long), Map(), T)
Check("apply: a whole value", Ser(r) == "text|{{Client}}||", Ser(r))
r := RecReviewApply([["text", "Smith, John", "", ""], ["renamefile", "x", "2026-11-10 Smith", ""]]
    , Ticks("smith", "john", "date:2026-11-10"), Map("smith, john", "Client Name", "smith", "Last Name"), T)
Check("apply: groups and dates together",
    Ser(r) == "text|{{Client Name}}|| // renamefile|x|{{date}} {{Last Name}}|", Ser(r))
r := RecReviewApply([["text", "Smith", "", ""]], Ticks("smith"), Map("smith", "{bad}"), T)
Check("apply: an unusable name gets the default", Ser(r) == "text|{{Client}}||", Ser(r))
r := RecReviewApply([["text", "Smith", "", ""], ["text", "James", "", ""]], Ticks("smith", "james"), Map("smith", "Value 2"), T)
Check("apply: a default never repeats a typed name (the next in its series)", Ser(r) == "text|{{Value 2}}|| // text|{{Value 3}}||", Ser(r))
r := RecReviewApplyFull([["text", "Smith", "", ""], ["text", "James", "", ""]], Ticks("smith", "james"), ["X", "x"], T)
Check("apply: two groups typed the same name: the first keeps it, the other gets its default",
    Arr(r.names) == "X / Value 2" && Ser(r.steps) == "text|{{X}}|| // text|{{Value 2}}||", Arr(r.names) " " Ser(r.steps))
r := RecReviewApplyFull([["text", "Smith", "", ""], ["text", "James", "", ""]], Ticks("smith", "james"), Map("smith", "X", "james", "X"), T)
Check("...also as a Map by group key", Arr(r.names) == "X / Value 2", Arr(r.names))
r := RecReviewApply([["text", "Smith", "", ""]], Ticks("smith"), Map(), T, ["Client"])
Check("apply: taken names are skipped", Ser(r) == "text|{{Value 1}}||", Ser(r))
r := RecReviewApplyFull([["text", "Smith 45", "", ""], ["fill", "a", "b", "7"]], Ticks("smith", "num:1"), Map(), T)
Check("apply: the names it used (the inputs)", Arr(r.names) == "Client / Amount 1", Arr(r.names))
src := [["focus", "Tax App", "", ""], ["text", "Smith, John", "x", 5], ["fill", "W", "L", "2026-11-10"], ["keys", "{Tab}"], "odd"]
before := Ser(src)
r := RecReviewApply(src, Map(), Map(), T)
Check("apply: nothing ticked = identical (a copy, 4 fields)", Ser(r) == "focus|Tax App|| // text|Smith, John|x|5 // fill|W|L|2026-11-10 // keys|{Tab}|| // <String>"
    && r != src && r[1] != src[1], Ser(r))
r := RecReviewApply(src, Ticks("smith", "date:2026-11-10"), Map(), T)
Check("apply: the input is never changed", Ser(src) == before && Ser(r) != before, Ser(src))
; a different step list than the one the model was built from
ma := RecReviewModel([["text", "Smith", "", ""]], T)
other := [["text", "Paid Smith", "", ""], ["movefile", "x", "C:\Clients\Smith", ""]]
r := RecReviewApply(other, Ticks(ma.items[1].id), Map(), T)
Check("apply: works on a different step list (ids survive a rebuild)",
    Ser(r) == "text|Paid {{Client}}|| // movefile|x|C:\Clients\{{Client}}|", Ser(r))
r := RecReviewApply([["text", "0", "", ""], ["text", "0", "", ""]], Ticks("num:2"), Map(), T)
Check("apply: a number by its place among the number slots", Ser(r) == "text|0|| // text|{{Amount 1}}||", Ser(r))

; ---------- 1j2. a ticked word still left in the steps ------------------------
q := Chr(39)
LN(steps, ids*) => RecReviewLeftoverNote(steps, Ticks(ids*), T)
NoteOf(word, n) => n = 1 ? '"' word '" is still in 1 step that wasn' q 't changed ' DASH ' click Keep Editing to change it by hand.'
    : '"' word '" is still in ' n ' steps that weren' q 't changed ' DASH ' click Keep Editing to change those by hand.'
lst := [["focus", "Smith ahk_class CabinetWClass", 'explorer.exe "C:\Clients\Smith"', ""]
    , ["click", "ahk_exe chrome.exe", "Smith, John", ""], ["text", "Smith", "", ""]
    , ["movefile", "{{Download}}", "C:\Clients\Smith\2026", ""]
    , ["text", "Dear Mr Smith thank you for sending the documents we asked for", "", ""]]
Check("note: a ticked word left in a window title, a click, a folder and a long text",
    LN(lst, "smith") == NoteOf("Smith", 4), LN(lst, "smith"))
Check("note: nothing left = no note", LN([["text", "Smith", "", ""], ["text", "Paid Smith", "", ""]], "smith") == "")
Check("note: one step = singular", LN([["text", "Smith", "", ""], ["click", "W", "SMITH row", ""]], "smith") == NoteOf("Smith", 1),
    LN([["text", "Smith", "", ""], ["click", "W", "SMITH row", ""]], "smith"))
Check("note: Smithson is not Smith; a {{token}} is not looked in",
    LN([["text", "Smith", "", ""], ["click", "W", "Smithson", ""], ["text", "{{Smith}}", "", ""]], "smith") == "")
Check("note: a slot a Backspace follows is reported",
    LN([["text", "Smith", "", ""], ["text", "Smith", "", ""], ["keys", "{Backspace}", "", ""]], "smith") == NoteOf("Smith", 1))
Check("note: an unticked word is never reported", LN([["text", "Smith James", "", ""], ["click", "W", "James", ""]], "smith") == "")
Check("note: ticked words in item order, the first one left wins",
    LN([["text", "James Smith", "", ""], ["click", "W", "Smith", ""], ["click", "W", "James", ""], ["click", "W", "James", ""]], "smith", "james")
    == NoteOf("James", 2))
lw := "Zebraholdingsincorporated"
Check("note: a long word is quoted cut to 20 characters",
    LN([["text", lw, "", ""], ["click", "W", lw, ""]], StrLower(lw)) == NoteOf(SubStr(lw, 1, 20) ELL, 1))
Check("note: a word with regex characters is found literally",
    LN([["text", "W-2 (a+b)", "", ""], ["click", "W", "W-2", ""]], "w-2") == NoteOf("W-2", 1))
Check("note: garbage gives no note", RecReviewLeftoverNote("x", Map(), T) == "" && RecReviewLeftoverNote([["text", "a"]], "x", T) == ""
    && RecReviewLeftoverNote([1, "x", {}], Ticks("a"), T) == "")

; ---------- 1k. properties over generated takes -----------------------------
vocab := ["Smith", "smith", "James", "Zebra", "Holdings", "W-2", "(Smith)", "James,", "2026-11-10", "11/10/2026"
    , "0", "45", "$1,250.00", "{{Client}}", "{{date}}", "Smithson", "Nov", "10,", "2026", "a", "b", "Ltd.", "&", "-"]
seps := [" ", "  ", ", ", " - "]
RndVal() {
    global vocab, seps
    n := Random(1, 11), s := ""
    loop n
        s .= (A_Index > 1 ? seps[Random(1, seps.Length)] : "") vocab[Random(1, vocab.Length)]
    return s
}
RxEsc(s) => RegExReplace(s, "[\\.*?+^$|()\[\]{}]", "\$0")
; The original field must match the new one with each token read as
; "itself or any run": every literal character kept, in order.
Kept(orig, now) {
    rx := "s)^", pos := 1
    while RegExMatch(now, "\{\{[^{}]*\}\}", &mm, pos) {
        rx .= RxEsc(SubStr(now, pos, mm.Pos - pos)) "(?:" RxEsc(mm[0]) "|.+?)"
        pos := mm.Pos + mm.Len
    }
    rx .= RxEsc(SubStr(now, pos)) "$"
    return RegExMatch(orig, rx)
}
TokCount(s, tok) {
    StrReplace(s, tok, , , &n)
    return n
}
types := ["text", "fill", "renamefile", "movefile", "keys", "focus", "wait", "click", "ask"]
slotField := Map("text", 2, "fill", 4, "renamefile", 3, "movefile", 3)
badProp := 0, badDetail := ""
loop 300 {
    take := []
    loop Random(1, 8) {
        t := types[Random(1, types.Length)]
        s := [t, RndVal(), RndVal(), RndVal()]
        if (t = "movefile")
            s[3] := Random(0, 1) ? "C:\Clients\" RndVal() : RndVal() "\"
        take.Push(s)
    }
    before := Ser(take)
    mm := RecReviewModel(take, T)
    tick := Map()
    for it in mm.all
        if Random(0, 2) = 0
            tick[it.id] := true
    names := Map()
    for g in RecReviewGroups(mm, tick)
        names[g.key] := Random(0, 3) = 0 ? "{bad}" : Random(0, 1) ? "" : "N" A_Index
    r := RecReviewApply(take, tick, names, T)
    problem := ""
    if (Ser(take) != before)
        problem := "input changed"
    else if (r.Length != take.Length)
        problem := "length"
    else if (Ser(RecReviewApply(take, Map(), Map(), T)) != before)
        problem := "nothing ticked changed something"
    else if (mm.items.Length > 18)
        problem := "more than 18 items"
    else {
        seen := Map(), seen.CaseSense := false
        for it in mm.items {
            if seen.Has(it.caption)
                problem := "duplicate caption " it.caption
            seen[it.caption] := 1
        }
        for i, s in take {
            loop 4 {
                f := A_Index
                o := s[f], n := r[i][f]
                isSlot := slotField.Has(s[1]) && slotField[s[1]] = f
                if (!isSlot && o !== n)
                    problem := "non-slot field changed (step " i " field " f ")"
                else if (isSlot && !Kept(o, n))
                    problem := "slot characters not kept (step " i ")"
                else if isSlot {
                    pos := 1
                    while RegExMatch(o, "\{\{[^{}]*\}\}", &tm, pos) {
                        if (TokCount(n, tm[0]) < TokCount(o, tm[0]))
                            problem := "a token was changed (step " i ")"
                        pos := tm.Pos + tm.Len
                    }
                }
                if (isSlot && s[1] = "movefile") {
                    core := RTrim(o, "\")
                    p := InStr(core, "\", , -1)
                    if (SubStr(n, 1, p) !== SubStr(o, 1, p))
                        problem := "movefile folder changed above its last segment"
                }
            }
        }
    }
    if (problem != "") {
        badProp += 1
        if (badDetail = "")
            badDetail := problem
    }
}
Check("properties: 300 generated takes -- input untouched, non-slot fields and tokens kept, "
    . "every slot character kept in order, captions unique, at most 18", badProp = 0, badProp " bad; first: " badDetail)

garbage := ["", 0, 5, "text", Map(), {}, [1, 2], [[]], [["text"]], [["text", Map()]], [["fill", "a", "b"]]
    , [[1, 2, 3, 4]], [["movefile", "x", [], ""]], [["text", 12345, "", ""]], [{}, Map(), ""], [["text", "a", "b", "c", "d", "e"]]]
threw := 0, threwAt := ""
for g in garbage {
    try {
        mg := RecReviewModel(g, T)
        RecReviewGroups(mg, Map("num:1", true))
        RecReviewGroups(g, g)
        RecReviewDefaultNames(g, g)
        RecReviewCheckNames(g, g, g, g)
        RecReviewApply(g, Map("num:1", true, "smith", 1), Map(), T)
        RecReviewApply(g, g, g, g, g)
        RecReviewModel(g, g)
    } catch as e {
        threw += 1
        threwAt .= A_Index ":" e.Message " "
    }
}
Check("garbage input never throws", threw = 0, threwAt)
r := RecReviewApply([["text", 12345, "", ""]], Map("num:1", true), Map(), T)
Check("a numeric field is read as text", Ser(r) == "text|{{Amount 1}}||", Ser(r))
r := RecReviewApply([["text", "a", "b", "c", "d", "e"]], Map("a", true), Map(), T)
Check("extra fields are kept", Ser(r) == "text|{{Client}}|b|c|d|e", Ser(r))

; ---------- 2. the real dialog, in a child pinned by PID ---------------------
; A dialog that closed too early makes the next Control* call throw: that
; is a failure to report, never an error dialog that wedges the suite.
OnError(SuiteError)
SuiteError(e, mode) {
    global fails
    fails += 1
    Say("FAIL  unexpected error (a dialog closed early?): " e.Message " (line " e.Line ")")
    ChildSaid()
    TestEnd()
    return 1
}
outFile := fx "\dialog.out"
; What the child wrote so far (made-up fixture steps only), for a failure
; report: which dialog returned what, and how.
ChildSaid() {
    global outFile
    txt := ""
    try txt := FileRead(outFile, "UTF-8")
    for ln in StrSplit(RTrim(StrReplace(txt, "`r"), "`n"), "`n")
        if (ln != "")
            Say("      child: " SubStr(StrReplace(StrReplace(ln, Chr(31), "|"), Chr(30), " // "), 1, 160))
}
root := A_ScriptDir "\.."
childStart := A_TickCount
Run('"' A_AhkPath '" /ErrorStdOut /include "' root '\lib\ValidateWarnings.ahk" "' A_ScriptDir
    '\recreview-dialog-target.ahk" "' outFile '"', fx, , &childPid)

OutLines() {
    global outFile
    txt := ""
    try txt := FileRead(outFile, "UTF-8")
    return StrSplit(RTrim(StrReplace(txt, "`r"), "`n"), "`n")
}
OutLine(prefix, timeoutMs := 8000) {
    start := A_TickCount
    loop {
        for ln in OutLines() {
            if (InStr(ln, prefix) = 1)
                return StrReplace(StrReplace(ln, Chr(31), "|"), Chr(30), " // ")
            if (InStr(ln, "ERROR|") = 1)
                return ln
        }
        if (A_TickCount - start > timeoutMs)
            return ""
        Sleep(100)
    }
}
lastDlg := 0
NextDialog() {
    global childPid, lastDlg, childStart
    if lastDlg
        WinWaitClose("ahk_id " lastDlg, , 5)
    d := WinWait("Recording Finished ahk_class AutoHotkeyGUI ahk_pid " childPid, , 15)
    if !d {
        ; no dialog: say why (the child's error line, or that it is gone)
        ; and stop here rather than drive a window that isn't there
        Check("the next dialog opened in the child", false, OutLine("ERROR|", 100) " child "
            . (ProcessExist(childPid) ? "still running" : "gone") " after " (A_TickCount - childStart) " ms")
        ChildSaid()
        TestEnd()
    }
    lastDlg := d
    Sleep(400)
    return d
}
Ctls(dlg) {
    out := []
    try for h in WinGetControlsHwnd("ahk_id " dlg) {
        c := {h: h, cls: WinGetClass("ahk_id " h), text: "", vis: false, style: 0}
        try c.text := ControlGetText(h)
        try c.vis := ControlGetVisible(h)
        try c.style := ControlGetStyle(h)
        out.Push(c)
    }
    return out
}
IsCheck(c) => c.cls = "Button" && (c.style & 0xF) = 3
Unesc(s) => StrReplace(s, "&&", "&")
CheckBoxes(dlg) {
    out := []
    for c in Ctls(dlg)
        if IsCheck(c)
            out.Push(c)
    return out
}
CB(dlg, caption) {
    for c in CheckBoxes(dlg)
        if (Unesc(c.text) == caption)
            return c.h
    return 0
}
Shown(dlg, cls, text) {
    for c in Ctls(dlg)
        if (c.cls = cls && c.vis && c.text == text)
            return c.h
    return 0
}
AnyCtl(dlg, cls, text) {
    for c in Ctls(dlg)
        if (c.cls = cls && c.text == text)
            return c.h
    return 0
}
; The Edits a user types into (the read-only notes box is not one).
Edits(dlg) {
    out := []
    for c in Ctls(dlg)
        if (c.cls = "Edit" && !(c.style & 0x800))      ; ES_READONLY
            out.Push(c.h)
    return out
}
; The read-only notes box, or 0.
NotesEdit(dlg) {
    for c in Ctls(dlg)
        if (c.cls = "Edit" && (c.style & 0x800))
            return c.h
    return 0
}
RowLabels(dlg) {
    s := ""
    for c in Ctls(dlg)
        if (c.cls = "Static" && c.vis && SubStr(c.text, -8) == " call it")
            s .= (s != "" ? " / " : "") c.text
    return s
}
RowNames(dlg, n) {
    s := ""
    for i, h in Edits(dlg) {
        if (i > n)
            break
        if ControlGetVisible(h)
            s .= (s != "" ? " / " : "") ControlGetText(h)
    }
    return s
}
StartsShown(dlg, prefix) {
    for c in Ctls(dlg)
        if (c.cls = "Static" && c.vis && InStr(c.text, prefix) = 1)
            return c.text
    return ""
}
; A click as the dialog sees one (WM_COMMAND / BN_CLICKED), posted.
Press(dlg, h) {
    id := DllCall("GetDlgCtrlID", "ptr", h, "int")
    PostMessage(0x111, id, h, , "ahk_id " dlg)
}
PressCaption(dlg, caption) {
    global lostFg
    lostFg := false
    NoteFg(dlg)
    h := Shown(dlg, "Button", caption)
    if h
        Press(dlg, h)
    Sleep(350)
    NoteFg(dlg)
    return h
}
; Tick or untick a check box the way a click does: state, then BN_CLICKED.
SetTick(dlg, caption, on := 1) {
    global lostFg
    lostFg := false
    NoteFg(dlg)
    h := CB(dlg, caption)
    if !h
        return 0
    DllCall("SendMessage", "ptr", h, "uint", 0xF1, "ptr", on ? 1 : 0, "ptr", 0)     ; BM_SETCHECK
    Press(dlg, h)
    Sleep(350)
    NoteFg(dlg)
    return h
}
Enabled(h) => DllCall("IsWindowEnabled", "ptr", h, "int") != 0
Ticked(h) => DllCall("SendMessage", "ptr", h, "uint", 0xF0, "ptr", 0, "ptr", 0) = 1   ; BM_GETCHECK
SetEdit(h, text) {
    ControlSetText(text, h)
    Sleep(200)
}
; A focus check, polled for up to 2 s. Other GUI tests share this PC: when
; one of them takes the foreground from the dialog, Windows moves the focus
; back to the control that had it when the dialog is activated again, which
; is not the dialog's doing. So a miss while the dialog lost the foreground
; at some point since the last action (lostFg) is noted as SKIP, not FAIL.
lostFg := false
NoteFg(dlg) {
    global lostFg
    if !WinActive("ahk_id " dlg)
        lostFg := true
}
FocusCheck(name, dlg, want, extra := "", detail := "") {
    global lostFg
    start := A_TickCount
    loop {
        NoteFg(dlg)
        if (FocusOf(dlg) = want && (!extra || extra()))
            return Check(name, true)
        if (A_TickCount - start > 2000)
            break
        Sleep(100)
    }
    if lostFg {
        Say("SKIP  " name "   [the dialog lost the foreground to another window: focus not checked]")
        return
    }
    Check(name, false, detail " focus=" FocusOf(dlg) " want=" want)
}
FocusOf(dlg) {
    tid := DllCall("GetWindowThreadProcessId", "ptr", dlg, "ptr", 0, "uint")
    gti := Buffer(72, 0)
    NumPut("uint", 72, gti)
    DllCall("GetGUIThreadInfo", "uint", tid, "ptr", gti)
    return NumGet(gti, 16, "ptr")
}
Sel(h) {
    r := DllCall("SendMessage", "ptr", h, "uint", 0xB0, "ptr", 0, "ptr", 0, "ptr")   ; EM_GETSEL
    return (r & 0xFFFF) "-" ((r >> 16) & 0xFFFF)
}
MsgCtl(dlg) {
    last := 0
    for c in Ctls(dlg)
        if (c.cls = "Static")
            last := c.h
    return last
}
MsgText(dlg) {
    ; the message line is the last Static created
    last := ""
    for c in Ctls(dlg)
        if (c.cls = "Static")
            last := c.text
    return last
}

; ---- measuring (fonts made here as the dialog makes them: Segoe UI 10) ----
scale := A_ScreenDPI / 96
fontN := DllCall("CreateFont", "int", -Round(10 * A_ScreenDPI / 72), "int", 0, "int", 0, "int", 0, "int", 400
    , "uint", 0, "uint", 0, "uint", 0, "uint", 1, "uint", 0, "uint", 0, "uint", 5, "uint", 0, "str", "Segoe UI", "ptr")
fontB := DllCall("CreateFont", "int", -Round(10 * A_ScreenDPI / 72), "int", 0, "int", 0, "int", 0, "int", 700
    , "uint", 0, "uint", 0, "uint", 0, "uint", 1, "uint", 0, "uint", 0, "uint", 5, "uint", 0, "str", "Segoe UI", "ptr")
; {w, h} of text in a font; width = 0 measures one line, else wraps at width.
TextBox(text, font, width := 0, noPrefix := false) {
    hdc := DllCall("GetDC", "ptr", 0, "ptr")
    old := DllCall("SelectObject", "ptr", hdc, "ptr", font, "ptr")
    rc := Buffer(16, 0)
    NumPut("int", width, rc, 8)
    flags := 0x400 | (width ? 0x10 : 0x20) | (noPrefix ? 0x800 : 0)   ; CALCRECT | WORDBREAK or SINGLELINE
    DllCall("DrawText", "ptr", hdc, "str", text, "int", -1, "ptr", rc, "uint", flags)
    DllCall("SelectObject", "ptr", hdc, "ptr", old)
    DllCall("ReleaseDC", "ptr", 0, "ptr", hdc)
    return {w: NumGet(rc, 8, "int"), h: NumGet(rc, 12, "int")}
}
BOLD := ["What changes each time you run this?"]
; Every visible control: inside the client area, not overlapping another,
; its caption not clipped; the window no taller than 680 logical pixels.
; Returns "" or what failed.
Layout(dlg) {
    global scale, fontN, fontB
    WinGetClientPos(, , &cw, &ch, "ahk_id " dlg)
    WinGetPos(, , , &wh, "ahk_id " dlg)
    bad := ""
    if (wh / scale > 680)
        bad .= "window " Round(wh / scale) " logical px high; "
    rects := []
    glyph := DllCall("GetSystemMetrics", "int", 71) + Round(3 * scale)
    for c in Ctls(dlg) {
        if !c.vis
            continue
        ControlGetPos(&x, &y, &w, &h, c.h)
        if (x < 0 || y < 0 || x + w > cw || y + h > ch)
            bad .= "outside: " c.cls " '" c.text "'; "
        for r in rects
            if (x < r.x + r.w && r.x < x + w && y < r.y + r.h && r.y < y + h)
                bad .= "overlap: '" c.text "' and '" r.t "'; "
        rects.Push({x: x, y: y, w: w, h: h, t: c.text})
        if (c.text = "" || c.cls = "Edit")
            continue
        font := (InStr(c.text, "Recorded ") = 1 || HasVal(BOLD, c.text)) ? fontB : fontN
        if (c.cls = "Button") {
            tb := TextBox(c.text, font)
            need := tb.w + (IsCheck(c) ? glyph : Round(8 * scale))
            if (need > w)
                bad .= "clipped: '" c.text "' needs " need " has " w "; "
        } else if (c.cls = "Static") {
            tb := TextBox(c.text, font, w, (c.style & 0x80) != 0)
            if (tb.w > w || tb.h > h)
                bad .= "clipped: '" c.text "' needs " tb.w "x" tb.h " has " w "x" h "; "
        }
    }
    return bad
}
HasVal(arr, v) {
    for x in arr
        if (x == v)
            return true
    return false
}
; Captions a voice user can say: every visible check box, button and
; text, compared without case. Returns "" or the repeated caption.
Repeated(dlg) {
    seen := Map(), seen.CaseSense := false
    for c in Ctls(dlg) {
        if (!c.vis || c.text = "" || c.cls = "Edit")
            continue
        t := c.cls = "Button" ? Unesc(c.text) : c.text
        if seen.Has(t)
            return t
        seen[t] := 1
    }
    return ""
}

; ---- case 1: the full dialog, Save ----
d := NextDialog()
Check("case 1: the dialog opened in the child, titled Recording Finished", d != 0)
if !d {
    Say("FAIL  child output: " OutLine("ERROR|", 100))
    TestEnd()
}
cbs := CheckBoxes(d)
capsSeen := "", ticksSeen := ""
for c in cbs
    capsSeen .= (A_Index > 1 ? " / " : "") Unesc(c.text), ticksSeen .= Ticked(c.h) ? 1 : 0
Check("case 1: one check box per item in order, then Keep every step exactly as recorded",
    capsSeen == "Smith / John / 11/10/2026  (today's date) / 1,250.00 / 2026-11-10  (today's date) / W-2"
    . " / Keep every step exactly as recorded", capsSeen)
Check("...the dates pre-ticked, nothing else", ticksSeen == "0010100", ticksSeen)
Check("...first line counts the tidy steps", Shown(d, "Static", "Recorded 7 steps."))
Check("...the summary sentence under it", Shown(d, "Static", "Tidied up: 1 pause at the start or end."))
Check("...the question and the hint", Shown(d, "Static", "What changes each time you run this?")
    && Shown(d, "Static", "Tick the words that will be different next time. Leave the rest."))
Check("...no more-line for 6 items", !StartsShown(d, ELL "and "))
Check("...Each run will ask for: exists but is hidden while nothing forms a group",
    AnyCtl(d, "Static", "Each run will ask for:") && !Shown(d, "Static", "Each run will ask for:"))
Check("...Name it: shown (no name yet)", Shown(d, "Static", "Name it:"))
Check("...no notes box when there are no notes", !NotesEdit(d))
hSave := Shown(d, "Button", "Save")
Check("...Save and Keep Editing buttons", hSave && Shown(d, "Button", "Keep Editing"))
; the default-button look follows the focus, which Windows only hands out
; while the dialog is the foreground window (see FocusCheck)
lostFg := false
DefCheck() {
    global hSave
    return (ControlGetStyle(hSave) & 0xF) = 1
}
FocusCheck("...Save is the Default button (focus in the name box)", d, Edits(d)[Edits(d).Length], DefCheck)
ControlGetPos(&x1, &y1, , , CB(d, "Smith"))
ControlGetPos(&x2, &y2, , , CB(d, "John"))
ControlGetPos(&x4, &y4, , , CB(d, "1,250.00"))
Check("...two columns, down the first column first", x4 > x1 && y4 = y1 && x2 = x1 && y2 > y1)
Check("...captions unique", Repeated(d) == "", Repeated(d))
nb := Edits(d)
nameBox := nb[nb.Length]
nRows := nb.Length - 1
Check("...name rows made up front (one per possible input, here 4) plus the name box", nRows = 4, nb.Length)

SetTick(d, "Smith")
Check("tick Smith: a row with its default name", RowLabels(d) == '"Smith" call it' && RowNames(d, nRows) == "Client"
    , RowLabels(d) " / " RowNames(d, nRows))
Check("...Each run will ask for: now shown", Shown(d, "Static", "Each run will ask for:"))
FocusCheck("...focus in the new name box, the name selected", d, nb[1], () => Sel(nb[1]) == "0-6", Sel(nb[1]))
SetTick(d, "John")
Check("tick John: 'Smith, John' is one input; the lone Smith (rename, folder) another",
    RowLabels(d) == '"Smith, John" call it / "Smith" call it' && RowNames(d, nRows) == "Client / Value 2"
    , RowLabels(d) " / " RowNames(d, nRows))
FocusCheck("...focus on the NEW group's box", d, nb[1])
SetTick(d, "1,250.00")
Check("tick the number: Amount 1, rows in order of first appearance",
    RowNames(d, nRows) == "Client / Amount 1 / Value 2"
    && RowLabels(d) == '"Smith, John" call it / "1,250.00" call it / "Smith" call it'
    , RowNames(d, nRows) " | " RowLabels(d))
FocusCheck("...focus on its name box", d, nb[2])
lay := Layout(d)
Check("case 1 layout: inside the client area, no overlap, no caption clipped, at most 680 high", lay == "", lay)
; every sentence the message line can show fits it whole -- the longest
; forms, with a 20-character name of W (the widest letter)
W20 := "WWWWWWWWWWWWWWWWWWWW" ELL
longest := ['Two values are both called "' W20 '" ' DASH " give each its own name."
    , '"' W20 '" already means something to VoiceKit ' DASH " pick another name."
    , '"' W20 '" is still in 99 steps that weren' Chr(39) 't changed ' DASH ' click Keep Editing to change those by hand.'
    , "Every value stays as typed " DASH " untick Keep every step exactly as recorded to choose values."
    , "At most 6 values can change each run " DASH " untick one first."
    , "Give every ticked value a short name " DASH " you'll be asked for it by that name."
    , "A name can't be the value itself " DASH " call it what it is, like Client."
    , "That name couldn" Chr(39) "t be checked " DASH " try another name, or click Keep Editing."
    , "Give it a name " DASH " that's what you'll say to run it."
    , '"' W20 '" is already a value this workflow makes itself ' DASH " pick another name."]
ControlGetPos(, , &mw, &mh, MsgCtl(d))
tooBig := ""
for sentence in longest {
    tb := TextBox(sentence, fontN, mw, true)
    if (tb.w > mw || tb.h > mh)
        tooBig .= sentence " (" tb.w "x" tb.h " in " mw "x" mh "); "
}
Check("the message line holds the longest form of every sentence it shows", tooBig == "", tooBig)
Check("...captions unique with rows showing", Repeated(d) == "", Repeated(d))
SetEdit(nb[1], "Client Name")
SetEdit(nb[3], "Last Name")
SetEdit(nameBox, "Monthly Filing")
Check("the name line follows the box", StartsShown(d, "You'll say:") == "You'll say: open Monthly Filing"
    , StartsShown(d, "You'll say:"))
SetEdit(nameBox, "Smith's return #2")
Check("...as the phrase the Studio makes of it (CleanPhrase)", StartsShown(d, "You'll say:") == "You'll say: open Smiths Return 2"
    , StartsShown(d, "You'll say:"))
SetEdit(nameBox, Chr(0xE9) Chr(0xE8))
Check("...blank for a name that makes no phrase", StartsShown(d, "You'll say:") == "", StartsShown(d, "You'll say:"))
PressCaption(d, "Save")
Check("Save with a name that makes no phrase: refused like an empty one",
    MsgText(d) == "Give it a name " DASH " that's what you'll say to run it." && WinExist("ahk_id " d), MsgText(d))
SetEdit(nameBox, "")
Check("...and is blank while the box is empty", StartsShown(d, "You'll say:") == "")
PressCaption(d, "Save")
Check("Save with no name: refused with the sentence, dialog stays",
    MsgText(d) == "Give it a name " DASH " that's what you'll say to run it." && WinExist("ahk_id " d), MsgText(d))
SetEdit(nameBox, "Monthly Filing")
SetEdit(nb[3], "")
PressCaption(d, "Save")
Check("Save with a blank input name: refused",
    MsgText(d) == "Give every ticked value a short name " DASH " you'll be asked for it by that name."
    && WinExist("ahk_id " d), MsgText(d))
FocusCheck("...focus on that box", d, nb[3])
SetEdit(nb[3], "client name")
PressCaption(d, "Save")
Check("Save with two the same: refused", MsgText(d) == 'Two values are both called "Client Name" ' DASH " give each its own name.", MsgText(d))
FocusCheck("...focus on the first", d, nb[1])
SetEdit(nb[3], "smith")
PressCaption(d, "Save")
Check("Save with the value as a name: refused", MsgText(d) == "A name can't be the value itself " DASH
    " call it what it is, like Client.", MsgText(d))
FocusCheck("...focus on it", d, nb[3])
SetEdit(nb[3], "date")
PressCaption(d, "Save")
Check("Save with a built-in name: refused", MsgText(d) == '"date" already means something to VoiceKit ' DASH
    " pick another name.", MsgText(d))
FocusCheck("...focus on it", d, nb[3])
SetEdit(nb[3], "Last Name")
SetEdit(nameBox, "Taken Flow")
PressCaption(d, "Save")
Check("Save: validateName's sentence is shown, dialog stays",
    MsgText(d) == "A workflow called Taken Flow already exists." && WinExist("ahk_id " d), MsgText(d))
SetEdit(nameBox, "  Monthly Filing ")
PressCaption(d, "Save")
r := OutLine("RESULT|1|")
Check("Save writes the expected steps, name trimmed, inputs listed",
    r == "RESULT|1|save|0|Monthly Filing|Client Name;Amount 1;Last Name|focus|Tax App|| // text|{{Client Name}}|| // "
    . "keys|{Tab}|| // text|{{date:MM/DD/YYYY}}|| // fill|Portal|Amount|{{Amount 1}} // "
    . "renamefile|{{Download}}|{{date}} {{Last Name}} W-2| // movefile|{{Download}}|C:\Clients\{{Last Name}}|", r)

; ---- case 2: a remembered name, Keep Editing with ticks applied ----
d := NextDialog()
nb := Edits(d)
Check("case 2: no Name it: when the workflow has a name", d && !AnyCtl(d, "Static", "Name it:") && !StartsShown(d, "You'll say"))
SetTick(d, "James")
SetEdit(nb[1], "Payee")
SetTick(d, "James", 0)
Check("...untick hides the row", RowLabels(d) == "" && !Shown(d, "Static", "Each run will ask for:"), RowLabels(d))
SetTick(d, "James")
Check("...tick again brings back the name typed", RowNames(d, nb.Length) == "Payee", RowNames(d, nb.Length))
SetEdit(nb[1], "{bad}")
SetTick(d, "Zebra")
Check("...a second input gets Value 2", RowNames(d, nb.Length) == "{bad} / Value 2", RowNames(d, nb.Length))
SetEdit(nb[1], "Value 2")
Check("...typing another row's default name moves that default on (Value 3)",
    RowNames(d, nb.Length) == "Value 2 / Value 3", RowNames(d, nb.Length))
SetEdit(nb[1], "{bad}")
Check("...and back when it is no longer typed", RowNames(d, nb.Length) == "{bad} / Value 2", RowNames(d, nb.Length))
PressCaption(d, "Keep Editing")
r := OutLine("RESULT|2|")
Check("Keep Editing returns edit, ticks applied, a bad name silently defaulted",
    r == "RESULT|2|edit|0||Client;Value 2|text|{{Client}}|| // text|{{Value 2}} Holdings Ltd||", r)

; ---- case 3: Escape ----
d := NextDialog()
Check("case 3: only a date -- no name rows at all", d && Edits(d).Length = 0
    && !AnyCtl(d, "Static", "Each run will ask for:") && Ticked(CB(d, "2026-11-10  (today's date)")))
PostMessage(0x100, 0x1B, 0x00010001, CB(d, "2026-11-10  (today's date)"))      ; WM_KEYDOWN Escape
r := OutLine("RESULT|3|", 4000)
Check("Escape returns edit with the date tick applied", r == "RESULT|3|edit|0|||text|{{date}}||", r)

; ---- case 4: the window's X ----
d := NextDialog()
WinClose("ahk_id " d)
r := OutLine("RESULT|4|", 4000)
Check("the window's X returns edit with ticks applied", r == "RESULT|4|edit|0|||text|{{date}}||", r)

; ---- case 5: keep every step exactly as recorded ----
d := NextDialog()
Check("case 5: Recorded 1 step. (singular) and the summary", d && Shown(d, "Static", "Recorded 1 step.")
    && Shown(d, "Static", "Tidied up: 1 pause at the start or end."))
SetTick(d, "Keep every step exactly as recorded")
Check("...ticked: the raw count and Kept exactly as recorded.", Shown(d, "Static", "Recorded 3 steps.")
    && Shown(d, "Static", "Kept exactly as recorded."))
SetTick(d, "Keep every step exactly as recorded", 0)
Check("...unticked: back to the tidy count and summary", Shown(d, "Static", "Recorded 1 step.")
    && Shown(d, "Static", "Tidied up: 1 pause at the start or end."))
SetTick(d, "Smith")
Check("...a tick shows its row", RowLabels(d) == '"Smith" call it', RowLabels(d))
hSmith := CB(d, "Smith")
SetTick(d, "Keep every step exactly as recorded")
Check("...keep exactly: the value boxes unticked and greyed, the rows hidden, the reason shown",
    !Ticked(hSmith) && !Enabled(hSmith) && RowLabels(d) == "" && !Shown(d, "Static", "Each run will ask for:")
    && MsgText(d) == "Every value stays as typed " DASH " untick Keep every step exactly as recorded to choose values.", MsgText(d))
SetTick(d, "Smith")
Check("...a greyed box can't be ticked", !Ticked(hSmith) && RowLabels(d) == "", RowLabels(d))
SetTick(d, "Keep every step exactly as recorded", 0)
Check("...unticking keep brings the ticks and the row back", Ticked(hSmith) && Enabled(hSmith)
    && RowLabels(d) == '"Smith" call it' && MsgText(d) == "", RowLabels(d) " | " MsgText(d))
SetTick(d, "Keep every step exactly as recorded")
PressCaption(d, "Save")
r := OutLine("RESULT|5|")
Check("...Save returns the RAW take exactly as recorded, keptRaw 1, no inputs",
    r == "RESULT|5|save|1|||focus|Tax App|| // text|Smith|| // wait|2000||", r)

; ---- case 6: nothing to offer ----
d := NextDialog()
cbs := CheckBoxes(d)
Check("case 6 (no items): no question, no word boxes, no name rows",
    d && !AnyCtl(d, "Static", "What changes each time you run this?") && cbs.Length = 1
    && Unesc(cbs[1].text) == "Keep every step exactly as recorded" && Edits(d).Length = 0)
Check("...Recorded 2 steps., buttons there", Shown(d, "Static", "Recorded 2 steps.")
    && Shown(d, "Button", "Save") && Shown(d, "Button", "Keep Editing"))
lay := Layout(d)
Check("...layout clean", lay == "", lay)
WinGetPos(, , , &h6, "ahk_id " d)
PressCaption(d, "Save")
r := OutLine("RESULT|6|")
Check("...Save returns the steps unchanged", r == "RESULT|6|save|0|||focus|Tax App|| // keys|{Enter}||", r)

; ---- case 7: 21 words, the cap, the seventh input, the tallest layout ----
d := NextDialog()
cbs := CheckBoxes(d)
nb := Edits(d)
nRows := nb.Length - 1
Check("case 7: 18 word boxes plus keep, six name rows", d && cbs.Length = 19 && nRows = 6, cbs.Length " " nRows)
Check("...the more-line", Shown(d, "Static", ELL "and 3 more. Click Keep Editing to change those by hand."))
Check("...the name hint pre-filled, the name line follows it",
    ControlGetText(nb[7]) == "Morning Run" && StartsShown(d, "You'll say:") == "You'll say: open Morning Run")
ControlGetPos(&xa, &ya, , , CB(d, "Alpha"))
ControlGetPos(&xi, &yi, , , CB(d, "India"))
ControlGetPos(&xj, &yj, , , CB(d, "Juliet"))
Check("...nine down the first column, then the second", xi = xa && yi > ya && xj > xa && yj = ya)
for w in ["Alpha", "Charlie", "Echo", "Golf", "Hotel", "Juliet"]
    SetTick(d, w)
Check("...six separate words: six inputs", RowNames(d, nRows) == "Client / Value 2 / Value 3 / Value 4 / Value 5 / Value 6"
    , RowNames(d, nRows))
SetTick(d, "Lima")
Check("the seventh input is refused: box unticked, the reason shown",
    !Ticked(CB(d, "Lima")) && MsgText(d) == "At most 6 values can change each run " DASH " untick one first."
    && RowNames(d, nRows) == "Client / Value 2 / Value 3 / Value 4 / Value 5 / Value 6", MsgText(d))
lay := Layout(d)
Check("case 7 layout (18 items, 6 rows, name box): inside, no overlap, nothing clipped, at most 680 high", lay == "", lay)
Check("...captions unique", Repeated(d) == "", Repeated(d))
WinGetPos(, , , &h7, "ahk_id " d)
Check("...taller than the no-items layout", h7 > h6, h7 " vs " h6)
SetTick(d, "Bravo")
Check("a tick that joins two inputs is allowed (5 left)",
    InStr(RowLabels(d), '"Alpha Bravo Charlie" call it') = 1 && MsgText(d) == "", RowLabels(d))
SetTick(d, "Lima")
Check("...then a sixth again", Ticked(CB(d, "Lima")) && InStr(RowLabels(d), '"Lima" call it'), RowLabels(d))
PressCaption(d, "Keep Editing")
r := OutLine("RESULT|7|")
Check("...Keep Editing: six inputs, the name given back",
    r == "RESULT|7|edit|0|Morning Run|Client;Value 2;Value 3;Value 4;Value 5;Value 6|"
    . "text|{{Client}} Delta {{Value 2}} Foxtrot {{Value 3}}|| // text|{{Value 4}} India {{Value 5}} Kilo {{Value 6}} Mike November|| // "
    . "text|Oscar Papa Quebec Romeo Sierra Tango Uniform||", r)

; ---- case 8: more inputs than words, and a ticked word left elsewhere ----
d := NextDialog()
nb := Edits(d)
Check("case 8: John / Smith / John Smith: three name rows for two words", d && nb.Length = 3, nb.Length)
SetTick(d, "John")
Check("...a ticked word still in a step that isn't changed is pointed out",
    MsgText(d) == '"John" is still in 1 step that wasn' Chr(39) 't changed ' DASH ' click Keep Editing to change it by hand.', MsgText(d))
SetTick(d, "Smith")
Check("...three inputs, each with its row", RowLabels(d) == '"John" call it / "Smith" call it / "John Smith" call it'
    && RowNames(d, 3) == "Client / Value 2 / Value 3", RowLabels(d) " | " RowNames(d, 3))
lay := Layout(d)
Check("case 8 layout with the note: nothing clipped", lay == "", lay)
PressCaption(d, "Save")
r := OutLine("RESULT|8|")
Check("...Save makes all three inputs",
    r == "RESULT|8|save|0||Client;Value 2;Value 3|text|{{Client}}|| // keys|{Tab}|| // text|{{Value 2}}|| // "
    . "keys|{Tab}|| // text|{{Value 3}}|| // click|ahk_exe chrome.exe|Smith, John|", r)

; ---- case 9: a long name in a refusal, and a name check that fails ----
d := NextDialog()
nb := Edits(d)
nameBox := nb[nb.Length]
SetTick(d, "Smith")
SetTick(d, "James")
w40 := ""
loop 40
    w40 .= "W"
SetEdit(nb[1], w40)
SetEdit(nb[2], w40)
SetEdit(nameBox, "Monthly Filing")
PressCaption(d, "Save")
Check("case 9: a refusal quotes a long name cut to 20 characters",
    MsgText(d) == 'Two values are both called "' SubStr(w40, 1, 20) ELL '" ' DASH " give each its own name.", MsgText(d))
lay := Layout(d)
Check("...the message line shows it whole", lay == "", lay)
SetEdit(nb[2], "Payee")
PressCaption(d, "Save")
Check("...a name check that fails (throws) never saves: the dialog stays and says so",
    MsgText(d) == "That name couldn" Chr(39) "t be checked " DASH " try another name, or click Keep Editing." && WinExist("ahk_id " d), MsgText(d))
PressCaption(d, "Keep Editing")
r := OutLine("RESULT|9|")
Check("...Keep Editing still leaves", r == "RESULT|9|edit|0|Monthly Filing|" w40 ";Payee|text|{{" w40 "}}|| // text|{{Payee}}||", r)

; ---- case 10: notes, the tallest layout, a name the workflow makes itself ----
d := NextDialog()
nb := Edits(d)
nameBox := nb[nb.Length]
nRows := nb.Length - 1
hNotes := NotesEdit(d)
Check("case 10: the notes box is there, read-only, multi-line, scrolling", hNotes
    && (ControlGetStyle(hNotes) & 0x804) = 0x804 && (ControlGetStyle(hNotes) & 0x200000), hNotes)
NOTES := ["Saw a download - added a Wait for a new file step."
    , "Your renaming and moving of it in File Explorer became file steps (3 File Explorer steps left out)."
    , "Anything else you did in File Explorer at that point was left out too - add it back by hand if you need it."]
want := NOTES[1] "`r`n" NOTES[2] "`r`n" NOTES[3]
Check("...holding the notes, one per line, exactly", hNotes && ControlGetText(hNotes) == want, hNotes ? ControlGetText(hNotes) : "")
lh := TextBox("Ag", fontN).h
rcN := Buffer(16, 0)
DllCall("GetClientRect", "ptr", hNotes, "ptr", rcN)
nH := NumGet(rcN, 12, "int")
Check("...three lines high", nH >= 3 * lh && nH < 4 * lh, nH " px for lines of " lh)
ControlGetPos(, &yN, , &hN, hNotes)
ControlGetPos(, &yS, , &hS, Shown(d, "Static", "Tidied up: 1 pause at the start or end."))
ControlGetPos(, &yQ, , , Shown(d, "Static", "What changes each time you run this?"))
Check("...under the summary, above the question", yN >= yS + hS && yN + hN <= yQ, yS "+" hS " / " yN "+" hN " / " yQ)
Check("...no caption of its own: the check boxes are the 18 words and keep", CheckBoxes(d).Length = 19 && nRows = 6
    , CheckBoxes(d).Length " " nRows)
ControlGetPos(&xa, &ya, , , CB(d, "Alpha"))
ControlGetPos(&xf, &yf, , , CB(d, "Foxtrot"))
ControlGetPos(&xg, &yg, , , CB(d, "Golf"))
ControlGetPos(&xm, &ym, , , CB(d, "Mike"))
Check("...the 18 words in three columns of six, so the window still fits", xf = xa && yf > ya && xg > xa && yg = ya
    && xm > xg && ym = ya, xa "," ya " " xf "," yf " " xg "," yg " " xm "," ym)
lay := Layout(d)
Check("case 10 layout (3 note lines, 18 items, 6 name rows, name box): inside, no overlap, nothing clipped, at most 680 high"
    , lay == "", lay)
Check("...captions unique", Repeated(d) == "", Repeated(d))
SetTick(d, "Alpha")
Check("...a new input's default steps past the taken names", RowNames(d, nRows) == "Value 1", RowNames(d, nRows))
SetEdit(nb[1], " download ")
SetEdit(nameBox, "Zebra Run")
PressCaption(d, "Save")
Check("Save with a name the workflow makes itself: refused, dialog stays",
    MsgText(d) == '"download" is already a value this workflow makes itself ' DASH " pick another name."
    && WinExist("ahk_id " d), MsgText(d))
FocusCheck("...focus on that box", d, nb[1])
SetEdit(nb[1], "client")
PressCaption(d, "Save")
r := OutLine("RESULT|10|")
Check("...a name the workflow already ASKS for is accepted: one input reused",
    r == "RESULT|10|save|0|Zebra Run|client|text|{{client}} Bravo Charlie Delta Echo Foxtrot Golf|| // "
    . "text|Hotel India Juliet Kilo Lima Mike November|| // text|Oscar Papa Quebec Romeo Sierra Tango Uniform||", r)

; ---- case 11: a raw take: no keep box ----
d := NextDialog()
Check("case 11 (rawOnly): no Keep every step exactly as recorded box",
    d && !CB(d, "Keep every step exactly as recorded") && !AnyCtl(d, "Button", "Keep every step exactly as recorded"))
Check("...one note: the box is there with it", NotesEdit(d) && ControlGetText(NotesEdit(d)) == "James was typed into a box.")
Check("...Save and Keep Editing still there, the message line empty", Shown(d, "Button", "Save")
    && Shown(d, "Button", "Keep Editing") && MsgText(d) == "", MsgText(d))
lay := Layout(d)
Check("...layout clean", lay == "", lay)
Check("...captions unique", Repeated(d) == "", Repeated(d))
SetTick(d, "James")
PressCaption(d, "Save")
r := OutLine("RESULT|11|")
Check("...Save applies the ticks to the take", r == "RESULT|11|save|0||Client|text|{{Client}}|| // keys|{Enter}||", r)

done := OutLine("DONE", 5000)
Say("--- the dialog part took " (A_TickCount - childStart) " ms")
Check("the child finished without an error", done == "DONE", done)
DllCall("DeleteObject", "ptr", fontN)
DllCall("DeleteObject", "ptr", fontB)
TestEnd()                               ; KillChild ends the child, removes fx
