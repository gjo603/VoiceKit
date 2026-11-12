#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; Self-test for lib\SortRules.ahk (the rules half of Sort Files) and its PDF
; helper lib\pdf_match.py:
;   - the rules sheet by table: the starter sheet, header order, phrase
;     splitting, case and spaces, first match wins, "#" rows, every problem
;     sentence, dates with a fixed day, rename patterns, bad {{...}} names;
;   - destinations: "..", "N/A", " Smith", "Smith.", nesting, a full path, the
;     "Inside that folder" box; button captions;
;   - the PDF side through the replaceable matcher command, with a fake
;     matcher (hits, no hits, a time-out, no Python, no pypdf, nonsense), and
;     lib\pdf_match.py for real only when a Python with pypdf is on PATH
;     (otherwise one SKIP line — not a failure), against PDFs written here;
;   - privacy: no sentence names a fixture, no phrases file is left behind.
;
; Every file lives under %TEMP%\vk-sortfiles-<pid>, removed at the end. Fixture
; names are made up. No windows, no real selection, nothing installed.
; Writes PASS/FAIL to sortrules-selftest.result, ending ALL PASSED / N FAILURE(S).
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\..\lib\SortRules.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("sortrules-selftest")

global EM := Chr(0x2014)                  ; the dash in every sentence (file stays ASCII)
global myPid := DllCall("GetCurrentProcessId", "uint")
global fx := A_Temp "\vk-sortfiles-" myPid
global allSaid := []                      ; every sentence the library returned
try DirDelete(fx, true)
DirCreate(fx)

; ---- helpers --------------------------------------------------------------
WriteSheet(name, text) {
    p := fx "\" name
    try FileDelete(p)
    f := FileOpen(p, "w", "UTF-8")
    f.Write(text)
    f.Close()
    return p
}
LoadText(name, text) {
    r := SortRulesLoad(WriteSheet(name, text))
    for s in r.problems
        allSaid.Push(s)
    return r
}
Join(arr, sep := " | ") {
    s := ""
    for v in arr
        s .= (A_Index > 1 ? sep : "") (IsObject(v) ? "<obj>" : v)
    return s
}
Rows(rules) {
    s := ""
    for r in rules
        s .= (A_Index > 1 ? "," : "") r.row
    return s
}
HasLine(arr, want) {
    for v in arr
        if (v == want)
            return true
    return false
}
Dest(parent, cell, inside := "", today := "20260307") {
    r := SortRulesDest(parent, cell, inside, today)
    if (r.problem != "")
        allSaid.Push(r.problem)
    return r
}
NewName(pat, stem, today := "20260307") {
    r := SortRulesNewName(pat, stem, today)
    if (r.problem != "")
        allSaid.Push(r.problem)
    return r
}
H := "When the name contains,Or the text inside contains,Move to folder,Rename to`r`n"

; ==== 1. the starter sheet ==================================================
seedPath := fx "\wf\SortFiles.rules.csv"          ; its folder doesn't exist yet
Check("seed: creates the sheet (and its folder)", SortRulesSeed(seedPath) = true && FileExist(seedPath))
raw := FileRead(seedPath, "RAW")
Check("seed: UTF-8 with a BOM", raw.Size > 3 && NumGet(raw, 0, "UChar") = 0xEF
    && NumGet(raw, 1, "UChar") = 0xBB && NumGet(raw, 2, "UChar") = 0xBF)
seedText := FileRead(seedPath, "UTF-8")
Check("seed: CRLF line ends, header first", InStr(seedText, H) = 1 && !RegExMatch(seedText, "[^\r]\n"), seedText)
sl := SortRulesLoad(seedPath)
Check("seed: its example rows never match (0 rules, 0 problems)", sl.rules.Length = 0 && sl.problems.Length = 0,
    Join(sl.problems))
Check("seed: the W-2 example files under the tax year", InStr(seedText, "{{tax_year}} W-2 {{file_name}}") && !InStr(seedText, "{{date:YYYY}}"), seedText)
Check("seed: a second call says false", SortRulesSeed(seedPath) = false)
FileDelete(seedPath)
FileAppend("custom", seedPath, "UTF-8-RAW")
Check("seed: never replaces an existing sheet", SortRulesSeed(seedPath) = false
    && FileRead(seedPath, "UTF-8") = "custom")
left := 0
loop files fx "\wf\*.tmp-*"
    left += 1
Check("seed: no temp file left beside it", left = 0)

; ==== 2. missing / empty ====================================================
r := SortRulesLoad(fx "\no such sheet.csv")
Check("load: a missing sheet = no rules, no problems", r.rules.Length = 0 && r.problems.Length = 0)
r := LoadText("empty.csv", "")
Check("load: an empty sheet = no rules, no problems", r.rules.Length = 0 && r.problems.Length = 0)

; ==== 3. header order, case, spaces, extra column ===========================
r := LoadText("order.csv", " rename to ,MOVE TO   FOLDER,Notes,or the text inside contains,When the Name Contains`r`n"
    . "{{file_name}} done,W-2,whatever,Wage  and Tax,w2; w-2 `;`; `r`n")
ok := r.rules.Length = 1 && r.problems.Length = 0
if ok {
    q := r.rules[1]
    ok := q.row = 2 && Join(q.names) == "w2 | w-2" && Join(q.texts) == "Wage and Tax"
        && q.folder == "W-2" && q.rename == "{{file_name}} done"
}
Check("header: any order, any case, extra spaces and columns", ok, Join(r.problems))
r := LoadText("onlyname.csv", "Move to folder,When the name contains`r`nSmith,smith`r`n")
Check("header: the text and rename columns are optional", r.rules.Length = 1 && r.rules[1].texts.Length = 0
    && r.rules[1].rename = "" && r.problems.Length = 0, Join(r.problems))
r := LoadText("dupheader.csv", "Move to folder,When the name contains,Move to folder`r`nW-2,w2,Other`r`n")
Check("header: a column given twice: the first one is used, and that is said",
    r.rules.Length = 1 && r.rules[1].folder == "W-2"
    && Join(r.problems) == 'The rules sheet has two "Move to folder" columns ' EM ' only the first one is used.',
    (r.rules.Length ? r.rules[1].folder : "") " / " Join(r.problems))
r := LoadText("semis.csv", "When the name contains;Or the text inside contains;Move to folder;Rename to`r`nw2;;W-2;`r`n")
Check("header: a sheet saved with semicolons says so, and only that",
    r.rules.Length = 0 && Join(r.problems) == "The rules sheet looks like it was saved with semicolons between the columns "
    EM ' in Excel, save it as "CSV (Comma delimited)".', Join(r.problems))
r := LoadText("unclosed.csv", H '"w2,,W-2,' "`r`nsmith,,Smith,`r`n")
Check("header: a quote that never closes: no rules at all, and that is said",
    r.rules.Length = 0 && Join(r.problems) == 'The rules sheet has a quote mark (") that is never closed, so no rules were used '
    EM ' fix it in Excel and save it again.', Join(r.problems))
r := LoadText("strayquote.csv", H '5" binder,,Smith,' "`r`n" '"James, ""Jr""",,James,' "`r`n")
Check("header: a quote in the middle of a cell, and doubled quotes, are fine",
    r.rules.Length = 2 && r.problems.Length = 0 && r.rules[2].names[1] == 'James, "Jr"', Join(r.problems))
r := LoadText("lateheader.csv", "`r`n,,`r`n" H "smith,,Smith,`r`n")
Check("header: the first row with anything in it; rows numbered as Excel shows them",
    r.rules.Length = 1 && r.rules[1].row = 4, Rows(r.rules) " " Join(r.problems))

; ==== 4. phrase splitting ===================================================
r := LoadText("phrases.csv", H "  Smith   James `;  `; ACME`tCo ,,Smith,`r`n"
    . '"James, Inc;Zebra' "`n" 'Holdings",,James,' "`r`n")
Check("phrases: split at ';', trimmed, runs of spaces made one, empties dropped",
    r.rules.Length = 2 && Join(r.rules[1].names) == "Smith James | ACME Co", Join(r.rules.Length ? r.rules[1].names : []))
Check("phrases: a quoted cell keeps its comma; a line break inside a cell separates phrases (Alt+Enter)",
    r.rules.Length = 2 && Join(r.rules[2].names) == "James, Inc | Zebra | Holdings" && r.rules[2].row = 3,
    r.rules.Length = 2 ? Join(r.rules[2].names) : "")
r := LoadText("altenter.csv", H '"w2' "`r`n" 'w-2",,W-2,' "`r`n")
Check("phrases: 'w2' and 'w-2' on two lines of one cell are two phrases, each matching alone",
    r.rules.Length = 1 && Join(r.rules[1].names) == "w2 | w-2" && SortRulesMatch(r.rules, "James w-2 2025") != "",
    r.rules.Length ? Join(r.rules[1].names) : Join(r.problems))
; Characters Python's split() counts as white space must be white space here
; too, or the phrases file and the helper disagree on what line N is.
odd := ["zz" Chr(0x2028) "qq", "zz" Chr(0x85) "qq", "zz" Chr(0x1C) "qq", "zz" Chr(0x2029) "qq", "zz" Chr(0xA0) "qq", "zz" Chr(0x3000) "qq"]
bad := ""
for s in odd
    if (SortRulesNorm(s) != "zz qq")
        bad .= Format("U+{:04X} ", Ord(SubStr(s, 3, 1)))
Check("phrases: line/paragraph separators, U+0085, 1C-1F, NBSP and wide spaces are white space", bad = "", bad)
r := LoadText("u2028.csv", H ",zz" Chr(0x2028) "qq; wage and tax statement,W-2,`r`n")
Check("phrases: a pasted U+2028 inside a phrase stays one phrase", r.rules.Length = 1
    && Join(r.rules[1].texts) == "zz qq | wage and tax statement", r.rules.Length ? Join(r.rules[1].texts) : Join(r.problems))

; ==== 5. matching ===========================================================
r := LoadText("match.csv", H
    . "w2; w-2,Wage and Tax Statement,W-2,`r`n"          ; row 2
    . "1099,,1099s,`r`n"                                 ; row 3
    . "smith,,Smith,`r`n"                                ; row 4
    . ",Interest   Income,Interest,`r`n"                 ; row 5
    . "zebra holdings,,Zebra,`r`n"                       ; row 6
    . ",wage AND tax statement; Form 1099,Misc,`r`n")    ; row 7
rules := r.rules
M(stem, hits := "") => (x := SortRulesMatch(rules, stem, hits)) = "" ? "none" : x.row
Check("match: loaded 6 rules", rules.Length = 6 && r.problems.Length = 0, Rows(rules) " " Join(r.problems))
Check("match: case ignored, the first matching row wins", M("SMITH  W2 2025") = 2, M("SMITH  W2 2025"))
Check("match: sheet order, not phrase order", M("smith 1099") = 3)
Check("match: a later row when the earlier ones miss", M("James   Smith") = 4)
Check("match: any phrase of the cell (w-2)", M("James W-2") = 2)
Check("match: 'w 2' is not 'w2'", M("James w 2") = "none")
Check("match: runs of spaces in the name count as one", M("Zebra    Holdings") = 6)
Check("match: nothing matches -> empty", M("James letter") = "none")
Check("match: a non-breaking space in the name counts as a space", M("Zebra" Chr(0xA0) "Holdings") = 6)
SortRulesMatch(rules, "smith letter", "", &how1)
SortRulesMatch(rules, "James letter", Map("interest income", true), &how2)
SortRulesMatch(rules, "James letter", "", &how3)
Check("match: it says how it matched (name / text / nothing)", how1 = "name" && how2 = "text" && how3 = "", how1 "/" how2 "/" how3)
hm := Map("interest income", true)
Check("match: a text hit matches its rule", M("James letter", hm) = 5)
Check("match: a text hit's case and spacing don't matter", M("James letter", Map("INTEREST  INCOME", true)) = 5)
Check("match: name or text, first row wins", M("Smith letter", Map("Wage and Tax Statement", true)) = 2)
Check("match: an empty hits Map is no text match", M("James letter", Map()) = "none")
tp := SortRulesTextPhrases(rules)
Check("text phrases: distinct (case ignored), in order", Join(tp) == "Wage and Tax Statement | Interest Income | Form 1099",
    Join(tp))
Check("text phrases: none -> empty Array", SortRulesTextPhrases([]).Length = 0)

; ==== 6. '#' rows and blank rows ============================================
r := LoadText("notes.csv", H
    . "# w2,Wage,W-2,`r`n"
    . ",# a note in the text column,Notes,`r`n"
    . ",,,`r`n"
    . "   ,  ,  ,`r`n"
    . "w2,,W-2,`r`n"                                     ; row 6
    . "smith,# not a note,Smith,`r`n")                   ; row 7: '#' is not its first cell
Check("'#' rows and blank rows are ignored without a word", Rows(r.rules) = "6,7" && r.problems.Length = 0,
    Rows(r.rules) " " Join(r.problems))
Check("'#' only counts in the first non-empty cell", r.rules.Length = 2 && Join(r.rules[2].texts) == "# not a note")

; ==== 7. every problem sentence =============================================
r := LoadText("problems.csv", H
    . ",,W-2,`r`n"                                       ; 2  both empty
    . "w2,,,`r`n"                                        ; 3  folder empty
    . "w2,,{{Client}},`r`n"                              ; 4  folder token
    . "w2,,{{date:QQ}},`r`n"                             ; 5  folder date format
    . "w2,,..,`r`n"                                      ; 6  only dots
    . "w2,,N/A,`r`n"                                     ; 7  a slash
    . "w2,,W-2,{{time}} x`r`n"                           ; 8  rename token
    . "w2,,W-2,{{datetime}}`r`n"                         ; 9  rename token
    . "w2,,W-2,{{date:MM/DD}} {{file_name}}`r`n"         ; 10 date makes a slash
    . "w2,,W-2,{{date:YYY}}`r`n"                         ; 11 rename date format
    . "w2,,{{time}},`r`n"                                ; 12 folder token
    . "w2,,W-2,CON`r`n"                                  ; 13 reserved
    . "w2,,W-2,{{file_name}}.`r`n"                       ; 14 ends with a dot
    . "w2,,W-2,{{date:YYYY}} W-2 {{file_name}}`r`n"      ; 15 good
    . "w2,,{{date:YYYY}}\W-2,`r`n"                       ; 16 good
    . "w2,,D:\Archive\W-2,`r`n"                          ; 17 good (a full path)
    . ",,W-2,{{bad}}`r`n"                                ; 18 two problems
    . "w2,,\W-2,`r`n"                                    ; 19 empty folder name
    . "w2,,Smith\CON,`r`n")                              ; 20 reserved folder name
P := r.problems
fT := ' has a {{...}} that can' "'" 't be filled in ' EM ' only {{date}}, {{date:FORMAT}} and {{tax_year}} work there.'
rT := ' has a {{...}} that can' "'" 't be filled in ' EM ' only {{file_name}}, {{date}}, {{date:FORMAT}} and {{tax_year}} work there.'
dT := ' has a date format that isn' "'" 't known ' EM ' use YYYY, YY, MMMM, MMM, MM, M, DD or D.'
want := [
    'Row 2: "When the name contains" and "Or the text inside contains" are both empty.',
    'Row 3: "Move to folder" is empty.',
    'Row 4: "Move to folder"' fT,
    'Row 5: "Move to folder"' dT,
    'Row 6: "Move to folder" isn' "'" 't a valid folder ' EM ' one of its folder names is only dots.',
    'Row 7: "Move to folder" isn' "'" 't a valid folder ' EM ' it contains "/".',
    'Row 8: "Rename to"' rT,
    'Row 9: "Rename to"' rT,
    'Row 10: "Rename to" doesn' "'" 't make a valid file name ' EM ' it contains "/".',
    'Row 11: "Rename to"' dT,
    'Row 12: "Move to folder"' fT,
    'Row 13: "Rename to" doesn' "'" 't make a valid file name ' EM ' Windows reserves that name.',
    'Row 14: "Rename to" doesn' "'" 't make a valid file name ' EM ' it ends with a dot or a space.',
    'Row 18: "When the name contains" and "Or the text inside contains" are both empty.',
    'Row 18: "Rename to"' rT,
    'Row 19: "Move to folder" isn' "'" 't a valid folder ' EM ' one of its folder names is empty.',
    'Row 20: "Move to folder" isn' "'" 't a valid folder ' EM ' Windows reserves one of its folder names.']
for w in want
    Check("problem: " w, HasLine(P, w), Join(P))
Check("problems: exactly those, in row order", Join(P) == Join(want), P.Length " of " want.Length)
Check("problems: the good rows still work", Rows(r.rules) = "15,16,17", Rows(r.rules))
r := LoadText("nofolder.csv", "When the name contains,Rename to`r`nw2,x`r`n")
Check("problem: no 'Move to folder' column", Join(r.problems) == 'The rules sheet has no "Move to folder" column.'
    && r.rules.Length = 0, Join(r.problems))
r := LoadText("nophrase.csv", "Move to folder,Rename to`r`nW-2,x`r`n")
Check("problem: no phrase column", Join(r.problems)
    == 'The rules sheet has no "When the name contains" or "Or the text inside contains" column.', Join(r.problems))
r := LoadText("nothing.csv", "Client,Notes`r`nSmith,x`r`n")
Check("problem: both sheet problems at once", r.problems.Length = 2, Join(r.problems))
lockP := WriteSheet("locked.csv", H "w2,,W-2,`r`n")
lockF := FileOpen(lockP, "rw -rwd")                    ; nobody else may even read it
r := SortRulesLoad(lockP)
lockF.Close()
for s in r.problems
    allSaid.Push(s)
Check("problem: a sheet that can't be read (open elsewhere)", Join(r.problems)
    == "The rules sheet couldn" "'" "t be read " EM " if it is open in Excel, close it there and click Reload Rules."
    && r.rules.Length = 0, Join(r.problems))

; ==== 8. a sheet Excel saved in the Windows code page =======================
ansi := "When the name contains,Move to folder`r`ncaf" Chr(0xE9) ",Caf" Chr(0xE9) "`r`n"
ap := fx "\ansi.csv"
af := FileOpen(ap, "w", "CP1252")
af.Write(ansi)
af.Close()
r := SortRulesLoad(ap)
Check("encoding: a code-page sheet is read as such", r.rules.Length = 1 && r.rules[1].names[1] == "caf" Chr(0xE9)
    && r.rules[1].folder == "Caf" Chr(0xE9), r.rules.Length ? r.rules[1].names[1] : Join(r.problems))
Check("encoding: case is ignored for accented letters too",
    r.rules.Length = 1 && SortRulesMatch(r.rules, "CAF" Chr(0xC9) " 2025") != "")

; ==== 9. destinations =======================================================
par := "C:\Clients Sorted"                   ; text only: nothing here touches the disk
D(cell, inside := "", parent?) => Dest(IsSet(parent) ? parent : par, cell, inside)
Fold(cell, inside := "", parent?) => (x := D(cell, inside, parent?)).problem = "" ? x.folder : "PROBLEM: " x.problem
vf := "The folder to move it to isn" "'" "t a valid folder " EM " "
Check("dest: a subfolder", Fold("W-2") == par "\W-2", Fold("W-2"))
Check("dest: ' Smith' is the folder Smith", Fold(" Smith") == par "\Smith", Fold(" Smith"))
Check("dest: 'Smith.' is the folder Smith", Fold("Smith.") == par "\Smith", Fold("Smith."))
Check("dest: nesting", Fold("Smith\2025") == par "\Smith\2025", Fold("Smith\2025"))
Check("dest: a trailing backslash is ignored", Fold("W-2\") == par "\W-2", Fold("W-2\"))
Check("dest: the parent may end in a backslash", Fold("W-2", "", par "\") == par "\W-2")
Check("dest: '..' is refused", Fold("..") == "PROBLEM: " vf "one of its folder names is only dots.", Fold(".."))
Check("dest: '..\Other' is refused", Fold("..\Other") == "PROBLEM: " vf "one of its folder names is only dots.")
Check("dest: 'Smith\..\..\Windows' is refused", SubStr(Fold("Smith\..\..\Windows"), 1, 8) = "PROBLEM:")
Check("dest: 'N/A' is refused", Fold("N/A") == "PROBLEM: " vf 'it contains "/".', Fold("N/A"))
Check("dest: a reserved name is refused", Fold("CON") == "PROBLEM: " vf "Windows reserves one of its folder names.")
Check("dest: a leading backslash is refused", Fold("\W-2") == "PROBLEM: " vf "one of its folder names is empty.")
Check("dest: 'C:x' (no full path) can't escape", SubStr(Fold("C:x"), 1, 8) = "PROBLEM:", Fold("C:x"))
Check("dest: a full path", Fold("D:\Archive\W-2") == "D:\Archive\W-2", Fold("D:\Archive\W-2"))
Check("dest: a full path keeps the inside box", Fold("D:\Archive\W-2", "2025") == "D:\Archive\W-2\2025")
Check("dest: a network path", Fold("\\srv\share\Clients") == "\\srv\share\Clients", Fold("\\srv\share\Clients"))
Check("dest: dates in the folder", Fold("{{date:YYYY}}\W-2") == par "\2026\W-2", Fold("{{date:YYYY}}\W-2"))
Check("dest: {{date}}", Fold("{{ date }}") == par "\2026-03-07", Fold("{{ date }}"))
Check("dest: {{tax_year}} is the year before", Fold("{{tax_year}}\W-2") == par "\2025\W-2", Fold("{{tax_year}}\W-2"))
Check("dest: {{tax_year}} on New Year's Day", SortRulesDest(par, "W-2", "{{ TAX_YEAR }}", "20260101").folder == par "\W-2\2025")
Check("dest: a date format that makes a slash is refused",
    Fold("{{date:MM/DD}}") == "PROBLEM: " vf 'it contains "/".', Fold("{{date:MM/DD}}"))
Check("dest: the inside box with dates", Fold("W-2", "{{date:YYYY}}\Q{{date:M}}") == par "\W-2\2026\Q3",
    Fold("W-2", "{{date:YYYY}}\Q{{date:M}}"))
Check("dest: quotes around the inside box are dropped", Fold("W-2", '"2025"') == par "\W-2\2025")
Check("dest: the inside box can't climb out", Fold("W-2", "..") == "PROBLEM: " vf "one of its folder names is only dots.")
Check("dest: the inside box can't be a full path", Fold("W-2", "C:\Elsewhere")
    == 'PROBLEM: The "Inside that folder" box must name a folder inside it, not a full path.')
Check("dest: a bad {{...}} in the inside box", Fold("W-2", "{{Client}}")
    == 'PROBLEM: The "Inside that folder" box' fT)
Check("dest: an unknown date in the inside box", Fold("W-2", "{{date:QQ}}")
    == 'PROBLEM: The "Inside that folder" box' dT)
Check("dest: a bad {{...}} in the folder", Fold("{{Client}}") == "PROBLEM: The folder name" fT, Fold("{{Client}}"))
Check("dest: {{time}} in the folder", Fold("{{time}}") == "PROBLEM: The folder name" fT)
Check("dest: an unknown date in the folder", Fold("{{date:QQ}}") == "PROBLEM: The folder name" dT)
Check("dest: no folder", Fold("  ") == "PROBLEM: There is no folder to move it to.")
Check("dest: no parent", Fold("W-2", "", "") == "PROBLEM: The folder for sorted files isn" "'"
    "t a full path " EM " pick it again with Change Folder.")
Check("dest: no parent is fine for a full path", Fold("D:\Archive", "", "") == "D:\Archive")
Check("dest: an ampersand is an ordinary character", Fold("Smith & James") == par "\Smith & James")
Check("dest: a problem leaves folder empty", D("..").folder = "")

; ==== 10. new names =========================================================
NN(pat, stem) => (x := NewName(pat, stem)).problem = "" ? x.name : "PROBLEM: " x.problem
vn := "The new name isn" "'" "t a valid file name " EM " "
Check("name: a rule's pattern", NN("{{date:YYYY}} W-2 {{file_name}}", "Smith") == "2026 W-2 Smith")
Check("name: token case and inner spaces", NN("{{ FILE_NAME }} final", "James") == "James final")
Check("name: {{date}}", NN("{{date}} {{file_name}}", "Zebra") == "2026-03-07 Zebra")
Check("name: {{tax_year}}", NN("{{tax_year}} W-2 {{file_name}}", "Smith") == "2025 W-2 Smith", NN("{{tax_year}} W-2 {{file_name}}", "Smith"))
Check("name: {{tax_year}} in December is still the year before", SortRulesNewName("{{tax_year}}", "x", "20261231").name == "2025")
r := LoadText("taxyear.csv", H "w2,,{{tax_year}}\W-2,{{tax_year}} W-2 {{file_name}}`r`n")
Check("rules: {{tax_year}} is allowed in both cells", r.rules.Length = 1 && r.problems.Length = 0, Join(r.problems))
Check("name: D and M without zeros", NN("{{date:D.M.YY}} x", "Zebra") == "7.3.26 x")
Check("name: trimmed", NN("  {{file_name}}  ", "Smith") == "Smith")
Check("name: a typed name as is", NN("Smith 2025 final", "x") == "Smith 2025 final")
Check("name: a leading/trailing brace is just text", NN("{{date", "x") == "{{date")
Check("name: empty is refused", NN("", "Smith") == "PROBLEM: " vn "it is empty.")
Check("name: blank is refused", NN("   ", "Smith") == "PROBLEM: " vn "it is empty.")
Check("name: an empty file name fills nothing", NN("{{file_name}}", "") == "PROBLEM: " vn "it is empty.")
Check("name: a slash is refused", NN("W/2 Smith", "x") == "PROBLEM: " vn 'it contains "/".')
Check("name: a colon is refused", NN("W-2: Smith", "x") == "PROBLEM: " vn 'it contains ":".')
Check("name: {{time}} is refused", NN("{{time}}", "x") == "PROBLEM: The new name" rT)
Check("name: {{datetime}} is refused", NN("{{datetime}} x", "x") == "PROBLEM: The new name" rT)
Check("name: another {{...}} is refused", NN("{{Client}} W-2", "x") == "PROBLEM: The new name" rT)
Check("name: {{selected_file}} is refused", NN("{{selected_file}}", "x") == "PROBLEM: The new name" rT)
Check("name: an unknown date format", NN("{{date:QQ}}", "x") == "PROBLEM: The new name" dT)
Check("name: a date that makes a slash", NN("{{date:MM/DD}} x", "x") == "PROBLEM: " vn 'it contains "/".')
Check("name: a reserved name", NN("CON", "x") == "PROBLEM: " vn "Windows reserves that name.")
Check("name: a trailing dot", NN("Smith.", "x") == "PROBLEM: " vn "it ends with a dot or a space.")
long := ""
loop 200
    long .= "a"
Check("name: 200 characters is fine", NN(long, "x") == long)
Check("name: 201 is too long", NN(long "b", "x") == "PROBLEM: The new name is too long " EM " keep it under 200 characters.")
Check("name: a problem leaves name empty", NewName("CON", "x").name = "")

; ==== 11. captions ==========================================================
fixed := ["Open It", "Skip", "Undo", "Close", "New Folder...", "Change Folder...", "Move Here",
    "Edit Rules", "Reload Rules", "Sort All Matches", "Set It Up"]
Check("caption: a plain folder", SortRulesCaption("W-2", fixed) == "W-2")
Check("caption: a folder called Skip", SortRulesCaption("Skip", fixed) == "Skip (folder)")
Check("caption: case ignored", SortRulesCaption("skip", fixed) == "skip (folder)")
Check("caption: 'New Folder' clashes with 'New Folder...'", SortRulesCaption("New Folder", fixed) == "New Folder (folder)")
Check("caption: not a clash", SortRulesCaption("Skipper", fixed) == "Skipper")
Check("caption: '&' doubled for a button", SortRulesCaption("Smith & James", fixed) == "Smith && James")
Check("caption: accelerator marks ignored", SortRulesCaption("Undo", ["&Undo"]) == "Undo (folder)")
fixed2 := fixed.Clone()
fixed2.Push("Skip (folder)")
Check("caption: again when the first answer is taken", SortRulesCaption("Skip", fixed2) == "Skip (folder) (folder)")
Check("caption: a Map's keys work too", SortRulesCaption("Close", Map("Close", 1)) == "Close (folder)")

; ==== 12. the PDF side with a fake matcher ==================================
fakeLog := fx "\fake.log"
fake := fx "\fake-matcher.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . "mode := A_Args[1], pdf := A_Args[2], phr := A_Args[3]`n"
    . "FileAppend('CALL ' phr '``n' FileRead(phr, 'UTF-8') '<<END``n', '" fakeLog "', 'UTF-8')`n"
    . "Out(t) => FileAppend(t, '*', 'UTF-8')`n"
    . "switch mode {`n"
    . "case 'hits':`n"
    . "    text := StrLower(FileRead(pdf, 'UTF-8')), o := ''`n"
    . "    for i, row in StrSplit(FileRead(phr, 'UTF-8'), '``n', '``r')`n"
    . "        if (row != '' && InStr(text, StrLower(row)))`n"
    . "            o .= ' ' i`n"
    . "    Out('some noise first``nPDF_MATCH_OK:' o '``n')`n"
    . "case 'none': Out('PDF_MATCH_OK: ``n')`n"
    . "case 'sleep': Sleep(20000)`n"
    . "case 'pypdf': Out('NEEDS_PYPDF``n')`n"
    . "case 'junk': Out('something else``n')`n"
    . "case 'exit1': ExitApp(1)`n"
    . "case 'range': Out('PDF_MATCH_OK: 0 2 99``n')`n"
    . "}`nExitApp(0)`n", fake, "UTF-8")
FakeCmd(mode) => '"' A_AhkPath '" /ErrorStdOut "' fake '" ' mode
fv := WfCapture('"' A_AhkPath '" /ErrorStdOut /validate "' fake '"', 20)
Check("pdf: the fake matcher itself loads", fv.code = 0, fv.value " " fv.errTail)
Calls() {
    n := 0
    try {
        t := FileRead(fakeLog, "UTF-8")
        StrReplace(t, "CALL ", , , &n)
    }
    return n
}
LastCall() {
    try {
        t := FileRead(fakeLog, "UTF-8")
        if RegExMatch(t, "s).*CALL ([^\n]*)\n(.*?)<<END", &m)
            return {path: m[1], text: m[2]}
    }
    return {path: "", text: ""}
}
pdf1 := fx "\Smith W2 2025.pdf"
FileAppend("Form W-2 Wage and Tax Statement 2025`nZebra Holdings payroll; box 1 Form 1099 too", pdf1, "UTF-8-RAW")
phr := ["Wage and Tax Statement", "Interest Income", "form   1099"]
sortRulesPdfCmd := FakeCmd("hits")
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: hits come back as a Map of phrase -> true", st = "ok" && h.Count = 2 && h.Has("Wage and Tax Statement")
    && h.Has("form   1099") && !h.Has("Interest Income"), st " " h.Count)
lc := LastCall()
Check("pdf: the phrases file is under %TEMP%, one normalised phrase per line",
    InStr(lc.path, A_Temp "\vk-sortrules-") = 1 && lc.text == "Wage and Tax Statement`nInterest Income`nform 1099`n",
    lc.text)
Check("pdf: ...and deleted afterwards", lc.path != "" && !FileExist(lc.path))
Check("pdf: hits feed SortRulesMatch", (x := SortRulesMatch(rules, "James scan", h)) != "" && x.row = 2)
n0 := Calls()
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: a second ask for the same file is answered from memory", Calls() = n0 && st = "ok" && h.Count = 2)
SortRulesPdfCacheClear()
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: SortRulesPdfCacheClear forgets", Calls() = n0 + 1 && st = "ok" && h.Count = 2)
pdfOs := fx "\Smith %OS% b.pdf"                         ; %OS% is set on every Windows
FileAppend("Interest Income statement", pdfOs, "UTF-8-RAW")
h := SortRulesPdfHits(pdfOs, phr, &st)
Check("pdf: a name holding %OS% is not expanded by cmd", st = "ok" && h.Has("Interest Income"), st)
Check("pdf: ...and the two path variables don't stay in this process", EnvGet("VK_SORT_PDF") = "" && EnvGet("VK_SORT_PHRASES") = "")
pdf2 := fx "\Smith & James (copy) 100%.pdf"            ; spaces, & ( ) % in the name
FileAppend("Interest Income statement", pdf2, "UTF-8-RAW")
h := SortRulesPdfHits(pdf2, phr, &st)
Check("pdf: a name full of command-line characters still arrives whole", st = "ok" && h.Count = 1
    && h.Has("Interest Income"), st " " h.Count)
n0 := Calls()
FileSetTime("20200101120000", pdf1, "M")                ; same size, saved again
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: a file saved again (new time, same size) is read again", Calls() = n0 + 1 && st = "ok")
n0 := Calls()
h := SortRulesPdfHits(pdf1, ["zz" Chr(0x2028) "qq", "Wage and Tax Statement"], &st)
lc := LastCall()
Check("pdf: a phrase holding U+2028 is one line of the phrases file, so numbers stay in step",
    lc.text == "zz qq`nWage and Tax Statement`n" && h.Count = 1 && h.Has("Wage and Tax Statement"), lc.text)
sortRulesPdfCmd := FakeCmd("none")
SortRulesPdfCacheClear()
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: no hits = ok and an empty Map", st = "ok" && h.Count = 0, st)
sortRulesPdfCmd := FakeCmd("pypdf")
SortRulesPdfCacheClear()
n0 := Calls()
h := SortRulesPdfHits(pdf1, phr, &st)
h2 := SortRulesPdfHits(pdf1, phr, &st2)
Check("pdf: pypdf missing is told apart", st = "needs pypdf" && h.Count = 0, st)
Check("pdf: ...and never remembered", st2 = "needs pypdf" && Calls() = n0 + 2)
sortRulesPdfCmd := FakeCmd("junk")
SortRulesPdfCacheClear()
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: a nonsense answer = failed", st = "failed" && h.Count = 0, st)
SortRulesPdfCacheClear()
sortRulesPdfCmd := FakeCmd("exit1")
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: a crash (exit 1) = failed", st = "failed" && h.Count = 0, st)
SortRulesPdfCacheClear()
sortRulesPdfCmd := FakeCmd("range")
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: numbers out of range are ignored", st = "ok" && h.Count = 1 && h.Has("Interest Income"), st " " h.Count)
SortRulesPdfCacheClear()
sortRulesPdfCmd := FakeCmd("sleep")
t0 := A_TickCount
h := SortRulesPdfHits(pdf1, phr, &st, 1.5)
el := A_TickCount - t0
Check("pdf: a matcher past its time limit = timed out", st = "timed out" && h.Count = 0, st " after " el " ms")
Check("pdf: ...stopped at the limit, not after it finished", el < 8000, el " ms")
lc := LastCall()
Check("pdf: ...its phrases file deleted too", lc.path != "" && !FileExist(lc.path))
leftFake := 0
for p in ComObjGet("winmgmts:").ExecQuery("Select CommandLine from Win32_Process where Name='AutoHotkey64.exe'")
    if InStr(p.CommandLine, fake)
        leftFake += 1
Check("pdf: ...and its process tree is gone", leftFake = 0, leftFake " left")
n0 := Calls()
h := SortRulesPdfHits(pdf1, phr, &st, 1.5)
Check("pdf: a time-out is remembered for the session (not re-run)", st = "timed out" && Calls() = n0)
SortRulesPdfCacheClear()
sortRulesPdfCmd := "vk-no-such-python-" myPid
h := SortRulesPdfHits(pdf1, phr, &st)
Check("pdf: no Python = 'no python'", st = "no python" && h.Count = 0, st)
sortRulesPdfCmd := FakeCmd("hits")
n0 := Calls()
doc := fx "\Smith letter.docx"
FileAppend("Wage and Tax Statement", doc, "UTF-8-RAW")
h := SortRulesPdfHits(doc, phr, &st)
Check("pdf: not a .pdf -> skipped, nothing run", st = "skipped" && h.Count = 0 && Calls() = n0, st)
h := SortRulesPdfHits(pdf1, [], &st)
Check("pdf: no phrases -> skipped, nothing run", st = "skipped" && Calls() = n0, st)
up := fx "\SMITH UPPER.PDF"
FileAppend("Interest Income", up, "UTF-8-RAW")
h := SortRulesPdfHits(up, phr, &st)
Check("pdf: '.PDF' counts as a PDF", st = "ok" && h.Has("Interest Income"), st)
h := SortRulesPdfHits(fx "\James missing.pdf", phr, &st)
Check("pdf: a missing file = failed, nothing run", st = "failed" && Calls() = n0 + 1, st)
sortRulesPipCmd := "exit /b 0"
Check("install: true when the install command succeeds", SortRulesPypdfInstall(20) = true)
sortRulesPipCmd := "exit /b 3"
Check("install: false when it fails", SortRulesPypdfInstall(20) = false)

; ==== 13. lib\pdf_match.py for real (only with Python + pypdf) ==============
; A one-page-per-text PDF written by hand: Helvetica, one text line per page.
MakePdf(path, pages) {
    objs := ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids := ""
    for t in pages {
        pageNo := objs.Length + 1, contNo := objs.Length + 2
        stream := "BT /F1 12 Tf 72 720 Td (" t ") Tj ET"
        objs.Push("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents " contNo " 0 R >>")
        objs.Push("<< /Length " StrLen(stream) " >>`nstream`n" stream "`nendstream")
        kids .= pageNo " 0 R "
    }
    objs[2] := "<< /Type /Pages /Kids [" kids "] /Count " pages.Length " >>"
    out := "%PDF-1.4`n", offs := []
    for o in objs {
        offs.Push(StrLen(out))
        out .= A_Index " 0 obj`n" o "`nendobj`n"
    }
    xref := StrLen(out)
    out .= "xref`n0 " (objs.Length + 1) "`n0000000000 65535 f `n"
    for off in offs
        out .= Format("{:010d}", off) " 00000 n `n"
    out .= "trailer`n<< /Size " (objs.Length + 1) " /Root 1 0 R >>`nstartxref`n" xref "`n%%EOF`n"
    f := FileOpen(path, "w", "CP1252")
    f.Write(out)
    f.Close()
}
probe := WfCapture('python -c "import pypdf"', 30)
if !probe.ok {
    Say("SKIP  lib\pdf_match.py for real: no Python with pypdf on PATH (not a failure)")
} else {
    sortRulesPdfCmd := ""                              ; the real command
    SortRulesPdfCacheClear()
    real1 := fx "\Zebra Holdings W2.pdf"
    MakePdf(real1, ["Form W-2   Wage and Tax Statement 2025 Zebra Holdings"])
    h := SortRulesPdfHits(real1, ["wage and tax statement", "Interest Income", "STATEMENT 2025"], &st, 30)
    Check("real: pdf_match.py finds the phrases (case, spaces ignored)", st = "ok" && h.Count = 2
        && h.Has("wage and tax statement") && h.Has("STATEMENT 2025"), st " " h.Count)
    pf := fx "\phrases.txt"
    FileAppend("wage and tax statement`nInterest Income`nSTATEMENT 2025`n", pf, "UTF-8")   ; with a BOM
    direct := WfCapture('python "' SortRulesLibDir() '\pdf_match.py" "' real1 '" "' pf '"', 30)
    Check("real: it prints only the numbers, never the text", direct.ok && direct.value == "PDF_MATCH_OK: 1 3",
        direct.value)
    real6 := fx "\James six pages.pdf"
    MakePdf(real6, ["page one", "page two", "page three", "page four", "page five", "Interest Income on six"])
    h := SortRulesPdfHits(real6, ["Interest Income", "page five"], &st, 30)
    Check("real: only the first 5 pages are read", st = "ok" && h.Count = 1 && h.Has("page five"), st " " h.Count)
    bad := fx "\Smith broken.pdf"
    FileAppend("this is not a PDF at all", bad, "UTF-8-RAW")
    h := SortRulesPdfHits(bad, ["Interest Income"], &st, 30)
    Check("real: a broken PDF = failed", st = "failed" && h.Count = 0, st)
    pf2 := fx "\phrases2.txt"
    f2 := FileOpen(pf2, "w", "UTF-8-RAW")
    f2.Write("zzz" Chr(0x2028) "qqq`n" "zzz" Chr(0x1C) "q`r`nwage and tax statement`n")
    f2.Close()
    direct := WfCapture('python "' SortRulesLibDir() '\pdf_match.py" "' real1 '" "' pf2 '"', 30)
    Check("real: a line ends at a line feed only (U+2028, 1C and CR don't start a new phrase)",
        direct.ok && direct.value == "PDF_MATCH_OK: 3", direct.value)
    realSs := fx "\Zebra street.pdf"
    MakePdf(realSs, ["Zebra Holdings Stra" Chr(0xDF) "e 12"])
    h := SortRulesPdfHits(realSs, ["STRASSE 12"], &st, 30)
    Check("real: case is folded the Unicode way (Strasse matches STRASSE)", st = "ok" && h.Count = 1, st " " h.Count)
    ownerPdf := fx "\James owner.pdf"
    FileAppend("from pypdf import PdfReader, PdfWriter`nimport sys`nr = PdfReader(sys.argv[1])`nw = PdfWriter()`n"
        . "for p in r.pages:`n    w.add_page(p)`nw.encrypt(user_password='', owner_password='owner', algorithm='AES-128')`n"
        . "with open(sys.argv[2], 'wb') as f:`n    w.write(f)`n", fx "\mkowner.py", "UTF-8-RAW")
    mk := WfCapture('python "' fx '\mkowner.py" "' real1 '" "' ownerPdf '"', 60)
    if (!mk.ok || !FileExist(ownerPdf)) {
        Say("SKIP  real: this pypdf can't write an AES PDF (needs the cryptography library) -- owner-password case not run")
    } else {
        h := SortRulesPdfHits(ownerPdf, ["wage and tax statement"], &st, 30)
        Check("real: a PDF locked only by an owner password is still read", st = "ok" && h.Count = 1, st " " h.Count)
    }
    usage := WfCapture('python "' SortRulesLibDir() '\pdf_match.py"', 30)
    Check("real: wrong arguments exit 2 with a usage line", usage.code = 2, usage.code)
    if WfCapture('python -S -c "import pypdf"', 30).ok {
        Say("SKIP  real: pypdf is importable without site-packages, so 'no pypdf' can't be shown here")
    } else {
        sortRulesPdfCmd := 'python -S "' SortRulesLibDir() '\pdf_match.py"'
        SortRulesPdfCacheClear()
        h := SortRulesPdfHits(real1, ["Interest Income"], &st, 30)
        Check("real: Python without pypdf says needs pypdf", st = "needs pypdf", st)
    }
    sortRulesPdfCmd := FakeCmd("hits")
}

; ==== 14. privacy ===========================================================
names := ["Smith", "James", "Zebra", "Archive", "Clients Sorted", "Caf", "W-2\", "Wage", "Interest", "1099"]
leak := ""
for s in allSaid
    for nm in names
        if InStr(s, nm)
            leak .= " [" nm "]"
Check("privacy: no sentence names a file, folder or phrase (" allSaid.Length " checked)", leak = "", leak)
leftTmp := 0
loop files A_Temp "\vk-sortrules-" myPid "-*"
    leftTmp += 1
Check("privacy: no phrases file left in %TEMP%", leftTmp = 0, leftTmp " left")

try DirDelete(fx, true)
Check("fixture folder removed", !DirExist(fx))
TestEnd()
