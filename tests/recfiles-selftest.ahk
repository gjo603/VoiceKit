#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for lib\RecFiles.ahk -- downloads seen while recording become
;  file steps.
;
;  1. RecFilesApply by table: the everyday take (expected steps exactly),
;     where the wait goes, rename / move / both / neither, the File Explorer
;     visits (what is replaced, what is kept, when it is all kept as
;     recorded), several downloads, value names, files that can't be
;     followed, files older than the recording, the Save As note, the pause
;     while a download ran (counted from when the file was ready), meta, the
;     input left alone, garbage. Every result is also checked against the
;     engine: each file step passes WfFileStepProblem, and no {{Download}}
;     is used before its wait; and every result has counts["pauses"], with
;     the pause note exactly when it is not 0, right after the first note.
;  2. The note sentences, word for word, and never a fixture name in one.
;  3. The small pure pieces: partial names (and agreement with the engine's
;     WfIsTempName), a final path made usable, the UTC clock.
;  4. The disk, read-only, on real files under %TEMP%\vk-recfiles-<pid>
;     only (never the real Downloads): snapshot, identity = WfFileId, the
;     two-poll rule, a .crdownload renamed into place, rename and move
;     followed by identity, a name freed and taken again, a file older than
;     the recording, a download saved again by a program, a rename before
;     the first look, a junction, a deleted file, no handle left open,
;     when the file was ready (the look before the one that saw it, also
;     when the folder is looked at only every 10 s or a look failed),
;     Finish into Apply end to end, nothing left behind.
;
;  Takes are written in a short notation (see TakeOf). Every file and folder
;  name is made up (Smith, James, Zebra Holdings). ASCII only: the em dash
;  in the notes is built with Chr().
; ============================================================
#Include "%A_ScriptDir%\..\lib\RecFiles.ahk"
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("recfiles-selftest")

DASH := Chr(0x2014)
BR := "ahk_exe chrome.exe"
EXDL := "Downloads ahk_class CabinetWClass"
EXSM := "Smith ahk_class CabinetWClass"
EXE := "ahk_exe explorer.exe"
DLDIR := "C:\Users\Someone\Downloads"
allNotes := []          ; every note any Apply returned -- checked for names at the end
engineBad := ""         ; engine checks over every Apply result (see Ap)
pauseBad := ""          ; the pause count and note over every Apply result (see Ap)
apCount := 0

N_WAIT1 := "Saw a download " DASH " added a `"Wait for a new file`" step."
N_ELSE := "Anything else you did in File Explorer at that point was left out too " DASH " add it back by hand if you need it."
N_KEPT := "What you did with the downloaded file was kept exactly as recorded, because it wasn't clear which steps did it "
    . DASH " so no Rename or Move step was added."
N_LOST := "A downloaded file could not be followed after it arrived (deleted, or moved to another drive) "
    . DASH " add a Rename or Move step by hand if you need one."
N_BRACES := "A downloaded file was given a name or folder with {{ or }} in it, which a step can't hold "
    . DASH " add a Rename or Move step by hand if you need one."
N_NOTSURE := "A file that turned up in the Downloads folder is older than the recording, so it was not treated as a download "
    . DASH " if it was one, add a `"Wait for a new file`" step by hand."
N_SAVEAS := "A `"Save As`" box was used. If the file was saved outside the Downloads folder, add a `"Wait for a new file`" step for that folder by hand."
N_PAUSE1 := "The time you waited for it is left out " DASH " that step waits as long as the download takes."
N_PAUSES := "The time you waited for them is left out " DASH " those steps wait as long as the downloads take."

; ---- notation ------------------------------------------------------------
; Tokens split by " | ", each optionally ending "@tick" (its meta tick;
; without one its meta item is ""):
;   F:crit (focus)  M:crit (maximize)  W:ms  C:elem (click)  T:text  K:keys
;   X:type,a,b,c (anything else)
; TakeOf returns {steps, meta}.
TakeOf(spec) {
    steps := [], meta := []
    if (spec = "")
        return {steps: steps, meta: meta}
    for tok in StrSplit(spec, " | ") {
        tick := ""
        if RegExMatch(tok, "@(-?\d+)$", &mm)
            tick := Integer(mm[1]), tok := SubStr(tok, 1, -StrLen(mm[0]))
        p := InStr(tok, ":"), k := SubStr(tok, 1, p - 1), v := SubStr(tok, p + 1)
        switch k, true {
            case "F": s := ["focus", v, "", ""]
            case "M": s := ["move", v, "max", ""]
            case "W": s := ["wait", v, "", ""]
            case "C": s := ["click", BrOf(), v, ""]
            case "T": s := ["text", v, "", ""]
            case "K": s := ["keys", v, "", ""]
            case "X":
                s := StrSplit(v, ",", , 4)
                while s.Length < 4
                    s.Push("")
        }
        steps.Push(s)
        meta.Push(tick = "" ? "" : {tick: tick, hwnd: 0x1234})
    }
    return {steps: steps, meta: meta}
}
BrOf() => "ahk_exe chrome.exe"
; A result's pauses count, or "none" when it has none (so a check fails
; instead of throwing).
PC(r) {
    try return r.counts.Has("pauses") ? r.counts["pauses"] : "none"
    return "none"
}

; Steps as one comparable string: "type|a|b|c >> type|a|b|c".
Ser(steps) {
    out := ""
    for s in steps {
        line := ""
        loop 4
            line .= (A_Index > 1 ? "|" : "") ((A_Index <= s.Length && s.Has(A_Index)) ? s[A_Index] : "")
        out .= (out = "" ? "" : " >> ") line
    }
    return out
}
SerMeta(meta) {
    if !(meta is Array)
        return "<" Type(meta) ":" (IsObject(meta) ? "" : meta) ">"
    out := ""
    for m in meta
        out .= (out = "" ? "" : " >> ") (IsObject(m) ? m.tick "/" m.hwnd : "-")
    return out
}
Notes(r) {
    out := ""
    for n in r.notes
        out .= (out = "" ? "" : " || ") n
    return out
}
DL(name, arrived, finalPath, origDir := "C:\Users\Someone\Downloads", doubt := false) {
    return {name: name, arrivedTick: arrived, finalPath: finalPath, origDir: origDir, doubt: doubt}
}
; Apply, remember the notes for the name check, and hold the result to the
; engine's rules: every file step passes WfFileStepProblem, and no value an
; inserted wait defines is used before that wait. Also: counts["pauses"] is
; there, and the pause note comes exactly when it is not 0, as the second
; note (right after the "Saw ..." one), never anywhere else.
Ap(steps, meta, dls, ctx := "") {
    global allNotes, engineBad, apCount, pauseBad, N_PAUSE1, N_PAUSES
    r := RecFilesApply(steps, meta, dls, ctx)
    apCount += 1
    for n in r.notes
        allNotes.Push(n)
    if !((r.counts is Map) && r.counts.Has("pauses"))
        pauseBad .= "[" apCount ": no pauses count]"
    else {
        at := 0
        for i, n in r.notes
            if (n == N_PAUSE1 || n == N_PAUSES)
                at := at ? -1 : i
        if (PC(r) != 0 && !(at = 2 && SubStr(r.notes[1], 1, 4) == "Saw "))
            pauseBad .= "[" apCount ": count " PC(r) ", note at " at "]"
        if (PC(r) = 0 && at != 0)
            pauseBad .= "[" apCount ": a pause note with no pause]"
    }
    waits := Map(), defined := Map()
    for s in r.steps
        if (s is Array && s.Length >= 2 && s[1] = "waitfile")
            waits[s[2]] := true
    for i, s in r.steps {
        if !(s is Array) || s.Length < 4
            continue
        if (s[1] = "waitfile" || s[1] = "renamefile" || s[1] = "movefile")
            if ((why := WfFileStepProblem(s[1], s[2], s[3], s[4])) != "")
                engineBad .= "[" apCount ": step " i " " s[1] ": " why "]"
        loop 4 {
            pos := 1, v := s[A_Index]
            while (at := RegExMatch(v, "\{\{\s*([^{}]+?)\s*\}\}", &m, pos)) {
                if (waits.Has(m[1]) && !defined.Has(m[1]))
                    engineBad .= "[" apCount ": step " i " uses {{" m[1] "}} before its wait]"
                pos := at + StrLen(m[0])
            }
        }
        if (s[1] = "waitfile")
            defined[s[2]] := true
    }
    return r
}
; One table row: take notation, downloads, expected steps (Ser form).
Row(name, spec, dls, expect, ctx := "") {
    t := TakeOf(spec)
    r := Ap(t.steps, t.meta, dls, ctx)
    Check(name, Ser(r.steps) == expect, "got: " Ser(r.steps))
    return r
}

WAIT1 := "waitfile|Download||"
WAIT2 := "waitfile|Download 2||"

; ==== 1. the everyday take ===============================================
; Click Download on a portal page; in File Explorer rename the file and move
; it to C:\Clients\Smith (cut in Downloads, paste in the Smith folder). Stop.
take := TakeOf("F:" BR "@0 | C:Download@1000 | F:" EXDL "@4000 | C:statement-88.pdf@4500"
    . " | K:{F2}@5000 | T:2026-11-10 Smith statement@6000 | K:{Enter}@7000 | K:^x@7500"
    . " | F:" EXSM "@9000 | K:^v@9500")
dls := [DL("statement-88.pdf", 1200, "C:\Clients\Smith\2026-11-10 Smith statement.pdf")]
r := Ap(take.steps, take.meta, dls)
Check("scenario: the steps exactly", Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1
    . " >> renamefile|{{Download}}|2026-11-10 Smith statement| >> movefile|{{Download}}|C:\Clients\Smith|"
    , Ser(r.steps))
Check("scenario: changed", r.changed = true)
Check("scenario: notes", Notes(r) == N_WAIT1
    . " || Your renaming and moving of it in File Explorer became file steps (8 File Explorer steps left out)."
    . " || " N_ELSE, Notes(r))
Check("scenario: counts", r.counts["downloads"] = 1 && r.counts["renamed"] = 1 && r.counts["moved"] = 1
    && r.counts["notFollowed"] = 0 && r.counts["explorerSteps"] = 8 && r.counts["keptAsRecorded"] = 0
    && r.counts["notSure"] = 0 && r.counts["unusable"] = 0)
Check("scenario: meta parallel, inserted ticks", SerMeta(r.meta) == "0/4660 >> 1000/4660 >> 1200/0 >> 1200/0 >> 1200/0"
    , SerMeta(r.meta))

; the recorder's pause before the Explorer window came up stays where it was
Row("scenario + a pause before File Explorer: the pause stays after the wait"
    , "F:" BR "@0 | C:Download@1000 | W:2500 | F:" EXDL "@4000 | K:{F2}@5000 | T:Smith@6000"
    , [DL("statement-88.pdf", 1200, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> wait|2500|| >> renamefile|{{Download}}|Smith|")

; ==== 1b. where the wait goes =============================================
d := (at) => [DL("James.pdf", at, DLDIR "\James.pdf")]
Row("wait: after the click that began it", "F:" BR "@0 | C:A@1000 | C:B@5000", d(1100)
    , "focus|" BR "|| >> click|" BR "|A| >> " WAIT1 " >> click|" BR "|B|")
Row("wait: a later click within +500 ms counts", "F:" BR "@0 | C:A@1000 | C:B@1600", d(1200)
    , "focus|" BR "|| >> click|" BR "|A| >> click|" BR "|B| >> " WAIT1)
Row("wait: exactly +500 ms counts", "F:" BR "@0 | C:A@1000 | C:B@1700", d(1200)
    , "focus|" BR "|| >> click|" BR "|A| >> click|" BR "|B| >> " WAIT1)
Row("wait: +501 ms does not", "F:" BR "@0 | C:A@1000 | C:B@1701", d(1200)
    , "focus|" BR "|| >> click|" BR "|A| >> " WAIT1 " >> click|" BR "|B|")
Row("wait: late arrival - after the last action before it"
    , "F:" BR "@0 | C:A@1000 | T:Smith@2000 | C:B@9000", d(6000)
    , "focus|" BR "|| >> click|" BR "|A| >> text|Smith|| >> " WAIT1 " >> click|" BR "|B|")
Row("wait: focus/move/wait never count as the cause"
    , "F:" BR "@0 | C:A@1000 | W:800@2100 | F:Notepad ahk_exe notepad.exe@2100 | M:x@2100 | C:B@3000", d(1300)
    , "focus|" BR "|| >> click|" BR "|A| >> " WAIT1 " >> wait|800|| >> focus|Notepad ahk_exe notepad.exe|| >> move|x|max| >> click|" BR "|B|")
Row("wait: no action before it - before the first action, after leading focus/move/wait"
    , "F:" BR "@0 | M:" BR "@0 | W:800 | C:A@2000 | C:B@3000", d(500)
    , "focus|" BR "|| >> move|" BR "|max| >> wait|800|| >> " WAIT1 " >> click|" BR "|A| >> click|" BR "|B|")
Row("wait: actions without a tick might be the cause - after them, before the first known-later action"
    , "F:" BR "@0 | C:A | C:B | C:C@9000", d(5000)
    , "focus|" BR "|| >> click|" BR "|A| >> click|" BR "|B| >> " WAIT1 " >> click|" BR "|C|")
Row("wait: never before a tickless click between a known-earlier and a known-later one"
    , "F:" BR "@0 | C:Prev@500 | C:Download | C:Next@9000", d(1100)
    , "focus|" BR "|| >> click|" BR "|Prev| >> click|" BR "|Download| >> " WAIT1 " >> click|" BR "|Next|")
Row("wait: no action at all - at the end", "F:" BR "@0 | M:" BR "@0 | W:900@10", d(5000)
    , "focus|" BR "|| >> move|" BR "|max| >> wait|900|| >> " WAIT1)
Row("wait: an empty take gets just the wait", "", d(5000), WAIT1)
Row("wait: a negative or huge tick works the same"
    , "F:" BR "@-5000 | C:A@-4000 | C:B@99999999999999", d(-3900)
    , "focus|" BR "|| >> click|" BR "|A| >> " WAIT1 " >> click|" BR "|B|")
t := TakeOf("F:" BR "@0 | C:A@1000 | C:B@5000")
r := Ap(t.steps, "", d(1100))
Check("wait: no meta at all - after the last action (never before the cause), meta stays empty"
    , Ser(r.steps) == "focus|" BR "|| >> click|" BR "|A| >> click|" BR "|B| >> " WAIT1 && r.meta == ""
    , Ser(r.steps) " / " SerMeta(r.meta))
t2 := TakeOf("F:" BR "@0 | C:A@1000 | C:B@5000")
t2.meta.Pop()
r := Ap(t2.steps, t2.meta, d(1100))
Check("wait: meta of the wrong length = no meta", Ser(r.steps) == "focus|" BR "|| >> click|" BR "|A| >> click|" BR "|B| >> " WAIT1
    && r.meta == "", Ser(r.steps))
; a Save As box: the file only shows up finished after the user typed its name and
; pressed Enter, so the wait (placed by when it was first seen finished)
; comes after both
Row("wait: Save As - after the typed name and Enter"
    , "F:" BR "@0 | C:Download@1000 | T:Smith statement@3000 | K:{Enter}@3500 | C:Logout@9000"
    , [DL("Smith statement.pdf", 4100, DLDIR "\Smith statement.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> text|Smith statement|| >> keys|{Enter}|| >> " WAIT1 " >> click|" BR "|Logout|"
    , {sawSaveAs: true})

; ==== 1c. what the user did with the file ================================
; (a File Explorer visit after the download, where they handled it)
base := "F:" BR "@0 | C:Get@1000"
baseX := base " | F:" EXDL "@3000 | K:{F2}@3100"
pre := "focus|" BR "|| >> click|" BR "|Get| >> " WAIT1
keptX := " >> focus|" EXDL "|| >> keys|{F2}||"
Row("rename only (still in Downloads)", baseX, [DL("statement-88.pdf", 1100, DLDIR "\Smith statement.pdf")]
    , pre " >> renamefile|{{Download}}|Smith statement|")
Row("move only", baseX, [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , pre " >> movefile|{{Download}}|C:\Clients\Smith|")
Row("both: the rename first, then the move", baseX, [DL("statement-88.pdf", 1100, "D:\Zebra Holdings\2026 Zebra.pdf")]
    , pre " >> renamefile|{{Download}}|2026 Zebra| >> movefile|{{Download}}|D:\Zebra Holdings|")
r := Row("neither: just the wait, File Explorer steps untouched", baseX, [DL("statement-88.pdf", 1100, DLDIR "\statement-88.pdf")], pre keptX)
Check("neither: one note only", Notes(r) == N_WAIT1, Notes(r))
Row("a change of type alone is ignored", baseX, [DL("statement-88.pdf", 1100, DLDIR "\statement-88.PDF")], pre keptX)
Row("... also a different type", baseX, [DL("statement-88.pdf", 1100, DLDIR "\statement-88.txt")], pre keptX)
Row("... and a type removed", baseX, [DL("statement-88.pdf", 1100, DLDIR "\statement-88")], pre keptX)
Row("a change of case in the name is a rename", baseX, [DL("statement-88.pdf", 1100, DLDIR "\Statement-88.pdf")]
    , pre " >> renamefile|{{Download}}|Statement-88|")
Row("a dotted name without a type is all name", baseX, [DL("statement-88.pdf", 1100, DLDIR "\2025.11.10 Smith")]
    , pre " >> renamefile|{{Download}}|2025.11.10 Smith|")
Row("the folder compares without case", baseX, [DL("statement-88.pdf", 1100, "c:\users\someone\DOWNLOADS\statement-88.pdf")], pre keptX)
Row("... and a trailing backslash in origDir is ignored", baseX
    , [DL("statement-88.pdf", 1100, DLDIR "\statement-88.pdf", DLDIR "\")], pre keptX)
Row("a move to a drive's root names the root with its backslash", baseX
    , [DL("statement-88.pdf", 1100, "E:\statement-88.pdf")], pre " >> movefile|{{Download}}|E:\|")
Row("a sub-folder of Downloads is a move", baseX, [DL("statement-88.pdf", 1100, DLDIR "\Smith\statement-88.pdf")]
    , pre " >> movefile|{{Download}}|" DLDIR "\Smith|")
r := Row("renamed, but no File Explorer visit after the download: kept as recorded, no file step"
    , base " | F:Notepad ahk_exe notepad.exe@3500 | T:James@3600"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , pre " >> focus|Notepad ahk_exe notepad.exe|| >> text|James||")
Check("no visit: notes say it was kept as recorded", Notes(r) == N_WAIT1 " || " N_KEPT, Notes(r))
Check("no visit: counts", r.counts["keptAsRecorded"] = 1 && r.counts["moved"] = 0 && r.counts["explorerSteps"] = 0)

; ==== 1d. File Explorer visits ===========================================
ex := " | F:" EXDL "@3000 | C:Smith.pdf@3100 | K:{F2}@3200 | T:Smith 2026@3300 | K:{Enter}@3400"
Row("Explorer visit after the wait removed, file steps where it began, the browser after it kept"
    , base ex " | F:" BR "@5000 | C:Logout@5100"
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith 2026.pdf")]
    , pre " >> renamefile|{{Download}}|Smith 2026| >> focus|" BR "|| >> click|" BR "|Logout|")
r := Row("nothing derived: the Explorer visit stays", base ex
    , [DL("statement-88.pdf", 1100, DLDIR "\statement-88.pdf")]
    , pre " >> focus|" EXDL "|| >> click|" BR "|Smith.pdf| >> keys|{F2}|| >> text|Smith 2026|| >> keys|{Enter}||")
Check("nothing derived: no steps counted as left out", r.counts["explorerSteps"] = 0)
Row("an Explorer visit BEFORE the wait stays"
    , "F:" EXDL "@0 | C:Old.pdf@100 | F:" BR "@500 | C:Get@1000" ex
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith 2026.pdf")]
    , "focus|" EXDL "|| >> click|" BR "|Old.pdf| >> focus|" BR "|| >> click|" BR "|Get| >> " WAIT1
    . " >> renamefile|{{Download}}|Smith 2026|")
r := Row("two Explorer visits with another window between: not clear which handled it - all kept as recorded"
    , base " | F:" EXDL "@3000 | K:^x@3100 | F:Notepad ahk_exe notepad.exe@3500 | T:James@3600"
    . " | F:" EXSM "@4000 | K:^v@4100"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , pre " >> focus|" EXDL "|| >> keys|^x|| >> focus|Notepad ahk_exe notepad.exe|| >> text|James|| >> focus|" EXSM "|| >> keys|^v||")
Check("two visits: kept-as-recorded note, nothing counted as left out", Notes(r) == N_WAIT1 " || " N_KEPT
    && r.counts["explorerSteps"] = 0 && r.counts["keptAsRecorded"] = 1, Notes(r))
Row("steps before the take's first focus are never a segment"
    , "C:Get@1000 | K:{F2}@2000 | F:" EXDL "@3000 | K:{Delete}@3100"
    , [DL("statement-88.pdf", 1100, DLDIR "\James.pdf")]
    , "click|" BR "|Get| >> " WAIT1 " >> keys|{F2}|| >> renamefile|{{Download}}|James|")
Row("the class compares without case and must END the focus text"
    , base " | F:Downloads AHK_CLASS cabinetwclass@3000 | K:a@3100 | F:ahk_class CabinetWClass2@4000 | K:b@4100"
    , [DL("statement-88.pdf", 1100, DLDIR "\James.pdf")]
    , pre " >> renamefile|{{Download}}|James| >> focus|ahk_class CabinetWClass2|| >> keys|b||")
Row("a lost download alone derives nothing, so nothing is removed", base ex, [DL("statement-88.pdf", 1100, "")]
    , pre " >> focus|" EXDL "|| >> click|" BR "|Smith.pdf| >> keys|{F2}|| >> text|Smith 2026|| >> keys|{Enter}||")

; slow portal: the user goes to File Explorer before the file exists, so the
; wait lands inside that visit -- the visit is still their handling of the file
r := Row("slow portal: the wait inside the visit - the whole visit replaced, file steps right after the wait"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@1500 | C:Downloads@2500 | C:statement-88.pdf@4300"
    . " | K:{F2}@5000 | T:2026-11-10 Smith statement@6000 | K:{Enter}@7000 | K:^x@7500 | F:" EXSM "@9000 | K:^v@9500"
    , [DL("statement-88.pdf", 4800, "C:\Clients\Smith\2026-11-10 Smith statement.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1
    . " >> renamefile|{{Download}}|2026-11-10 Smith statement| >> movefile|{{Download}}|C:\Clients\Smith|")
Check("slow portal: 9 steps left out, said so", r.counts["explorerSteps"] = 9
    && InStr(Notes(r), "became file steps (9 File Explorer steps left out).") > 0, Notes(r))
r := Row("fast user: renamed before the file was first seen - the wait at the end of the visit, the visit replaced"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@1200 | C:statement-88.pdf@1400 | K:{F2}@2000 | T:Smith@2500 | K:{Enter}@3000"
    , [DL("statement-88.pdf", 2900, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith|")
Check("fast user: the note's claim is true (5 steps left out)", r.counts["explorerSteps"] = 5
    && Notes(r) == N_WAIT1 " || Your renaming of it in File Explorer became file steps (5 File Explorer steps left out). || " N_ELSE, Notes(r))
Row("fast user who goes straight back to the browser: still that visit"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@1200 | C:statement-88.pdf@1400 | K:{F2}@2000 | T:Smith@2500 | K:{Enter}@3000"
    . " | F:" BR "@3200 | C:Logout@4000"
    , [DL("statement-88.pdf", 2900, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith| >> focus|" BR "|| >> click|" BR "|Logout|")

; File Explorer's own dialogs and menus belong to the visit they follow
Row("rename through the right-click menu: the menu's window goes with the visit"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | X:rclick," EXDL ",statement-88.pdf,@3100"
    . " | F:" EXE "@3200 | X:click," EXE ",Rename,@3300 | F:" EXDL "@3400 | T:Smith@3500 | K:{Enter}@3600"
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith|")
Row("a Replace box after the paste goes with the visit"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:^x@3100 | F:" EXSM "@4000 | K:^v@4100"
    . " | F:" EXE "@4300 | X:click," EXE ",Replace the file in the destination,@4400 | F:" EXSM "@4600"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> movefile|{{Download}}|C:\Clients\Smith|")
Row("an Explorer dialog that follows no folder window is no visit and stays"
    , "F:" BR "@0 | C:Download@1000 | F:" EXE "@2000 | X:click," EXE ",OK,@2100 | F:" BR "@2200"
    . " | F:" EXDL "@3000 | K:{F2}@3100"
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> focus|" EXE "|| >> click|" EXE "|OK| >> focus|" BR "||"
    . " >> renamefile|{{Download}}|Smith|")

; what stays inside a replaced visit: a file they opened; a folder they opened
; (finding their way) goes
Row("a workbook opened from File Explorer stays (run), with the Excel work after it"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:{F2}@3100 | T:Smith@3200 | K:{Enter}@3300"
    . " | X:run,C:\Clients\Smith\Budget.xlsx,,@4000 | F:ahk_exe EXCEL.EXE@5000 | T:42@6000"
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith|"
    . " >> run|C:\Clients\Smith\Budget.xlsx|| >> focus|ahk_exe EXCEL.EXE|| >> text|42||")
r := Row("the download opened after the move: run {{Download}} after the file steps; opened folders go"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:^x@3100 | X:run,C:\Clients,,@3900 | X:run,C:\Clients\Smith,,@3950"
    . " | F:" EXSM "@4000 | K:^v@4100 | X:run,C:\Clients\Smith\statement-88.pdf,,@4500 | F:ahk_exe Acrobat.exe@6000 | K:^p@6500"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> movefile|{{Download}}|C:\Clients\Smith|"
    . " >> run|{{Download}}|| >> focus|ahk_exe Acrobat.exe|| >> keys|^p||")
Check("opened download: the run keeps its own tick; folders counted as left out"
    , SerMeta(r.meta) == "0/4660 >> 1000/4660 >> 1100/0 >> 1100/0 >> 4500/4660 >> 6000/4660 >> 6500/4660"
    && r.counts["explorerSteps"] = 6, SerMeta(r.meta) " / " r.counts["explorerSteps"])
Row("the download opened between rename and move (its in-between path) is the download too"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:{F2}@3100 | T:Smith@3200 | K:{Enter}@3300"
    . " | X:run," DLDIR "\Smith.pdf,,@3400 | K:^x@3500 | F:" EXSM "@4000 | K:^v@4100"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith|"
    . " >> movefile|{{Download}}|C:\Clients\Smith| >> run|{{Download}}||")
Row("a Win+E that opened the replaced visit goes too; a pause after it stays"
    , "F:" BR "@0 | C:Download@1000 | K:#{e}@2000 | W:900 | F:" EXDL "@3000 | K:{F2}@3100 | T:Smith@3200"
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> wait|900|| >> renamefile|{{Download}}|Smith|")
Row("... but Win+H (voice typing) before a visit stays"
    , "F:" BR "@0 | C:Download@1000 | K:#{h}@2000 | F:" EXDL "@3000 | K:{F2}@3100"
    , [DL("statement-88.pdf", 1100, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> keys|#{h}|| >> renamefile|{{Download}}|Smith|")
Row("... and a Win+E stays when nothing is replaced"
    , "F:" BR "@0 | C:Download@1000 | K:#e@2000 | F:" EXDL "@3000 | K:{F2}@3100"
    , [DL("statement-88.pdf", 1100, DLDIR "\statement-88.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> keys|#e|| >> focus|" EXDL "|| >> keys|{F2}||")
r := Row("another file renamed in the same visit goes with it - and the note says so"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:^x@3100 | F:" EXSM "@4000 | K:^v@4100"
    . " | C:James old.pdf@5000 | K:{F2}@5100 | T:James 2025@5200 | K:{Enter}@5300"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> movefile|{{Download}}|C:\Clients\Smith|")
Check("same visit: the anything-else note", InStr(Notes(r), N_ELSE) > 0, Notes(r))
r := Row("a later visit after going back to another app: not clear - all kept as recorded"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:^x@3100 | F:" EXSM "@4000 | K:^v@4100"
    . " | F:" BR "@5000 | C:Next@5100 | F:" EXSM "@6000 | C:James old.pdf@6100 | K:{F2}@6200"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> focus|" EXDL "|| >> keys|^x|| >> focus|" EXSM "|| >> keys|^v||"
    . " >> focus|" BR "|| >> click|" BR "|Next| >> focus|" EXSM "|| >> click|" BR "|James old.pdf| >> keys|{F2}||")
Check("later visit: kept note and counts", Notes(r) == N_WAIT1 " || " N_KEPT && r.counts["keptAsRecorded"] = 1
    && r.counts["explorerSteps"] = 0 && r.changed, Notes(r))

; ==== 1e. several downloads ===============================================
r := Row("two downloads: each wait by its own time, file steps together in download order"
    , "F:" BR "@0 | C:First@1000 | C:Second@2000 | F:" EXDL "@3000 | K:{F2}@3100 | T:x@3200 | F:" BR "@6000 | C:Done@6100"
    , [DL("b.pdf", 2100, "C:\Clients\James\b.pdf"), DL("a.pdf", 1100, DLDIR "\Smith a.pdf")]
    , "focus|" BR "|| >> click|" BR "|First| >> " WAIT1 " >> click|" BR "|Second| >> " WAIT2
    . " >> renamefile|{{Download}}|Smith a| >> movefile|{{Download 2}}|C:\Clients\James| >> focus|" BR "|| >> click|" BR "|Done|")
Check("two downloads: notes", Notes(r) == "Saw 2 downloads " DASH " added 2 `"Wait for a new file`" steps."
    . " || Your renaming and moving of them in File Explorer became file steps (3 File Explorer steps left out). || " N_ELSE, Notes(r))
Check("two downloads: meta of the second wait and of the file steps"
    , SerMeta(r.meta) == "0/4660 >> 1000/4660 >> 1100/0 >> 2000/4660 >> 2100/0 >> 2100/0 >> 2100/0 >> 6000/4660 >> 6100/4660"
    , SerMeta(r.meta))
r := Row("two downloads handled in turn: each one's file steps in its own visit, after its own wait"
    , "F:" BR "@0 | C:Get A@1000 | F:" EXDL "@3000 | K:{F2}@3100 | T:Smith a@3200 | K:{Enter}@3300"
    . " | F:" BR "@5000 | C:Get B@6000 | F:" EXDL "@8000 | K:{F2}@8100 | T:James b@8200 | K:{Enter}@8300"
    , [DL("a.pdf", 1100, DLDIR "\Smith a.pdf"), DL("b.pdf", 6100, DLDIR "\James b.pdf")]
    , "focus|" BR "|| >> click|" BR "|Get A| >> " WAIT1 " >> renamefile|{{Download}}|Smith a| >> focus|" BR "||"
    . " >> click|" BR "|Get B| >> " WAIT2 " >> renamefile|{{Download 2}}|James b|")
Check("handled in turn: 8 steps left out", r.counts["explorerSteps"] = 8 && r.counts["renamed"] = 2)
Row("two downloads from one click: in arrival order, one after the other"
    , "F:" BR "@0 | C:Both@1000 | C:Later@9000"
    , [DL("b.pdf", 1300, DLDIR "\b.pdf"), DL("a.pdf", 1200, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> click|" BR "|Both| >> " WAIT1 " >> " WAIT2 " >> click|" BR "|Later|")
r := Row("two downloads, one followed and one lost later (no visit after it)"
    , "F:" BR "@0 | C:A@1000 | F:" EXDL "@3000 | K:{F2}@3100 | F:" BR "@5000 | C:B@6000"
    , [DL("a.pdf", 1100, DLDIR "\Smith.pdf"), DL("b.pdf", 6100, "")]
    , "focus|" BR "|| >> click|" BR "|A| >> " WAIT1 " >> renamefile|{{Download}}|Smith| >> focus|" BR "|| >> click|" BR "|B| >> " WAIT2)
Check("one followed, one lost: four notes, singular 'it'"
    , Notes(r) == "Saw 2 downloads " DASH " added 2 `"Wait for a new file`" steps."
    . " || Your renaming of it in File Explorer became file steps (2 File Explorer steps left out). || " N_ELSE " || " N_LOST, Notes(r))
Check("one followed, one lost: counts", r.counts["downloads"] = 2 && r.counts["notFollowed"] = 1
    && r.counts["renamed"] = 1 && r.counts["moved"] = 0)
r := Row("a lost download handled in the same visit: that visit can't be rewritten - kept as recorded"
    , baseX, [DL("a.pdf", 1100, DLDIR "\Smith.pdf"), DL("b.pdf", 1150, "")]
    , pre " >> " WAIT2 keptX)
Check("lost in the same visit: notes", Notes(r) == "Saw 2 downloads " DASH " added 2 `"Wait for a new file`" steps."
    . " || " N_KEPT " || " N_LOST, Notes(r))
Row("three downloads: Download, Download 2, Download 3", base
    , [DL("a.pdf", 1100, DLDIR "\a.pdf"), DL("b.pdf", 1101, DLDIR "\b.pdf"), DL("c.pdf", 1102, DLDIR "\c.pdf")]
    , pre " >> " WAIT2 " >> waitfile|Download 3||")

; ==== 1f. value names =====================================================
Row("a take that already waits for 'Download' gets 'Download 2'"
    , "F:" BR "@0 | X:waitfile,Download,,@500 | C:Get@1000 | F:" EXDL "@3000 | K:{F2}@3100", [DL("a.pdf", 1100, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> waitfile|Download|| >> click|" BR "|Get| >> " WAIT2 " >> renamefile|{{Download 2}}|Smith|")
Row("names compare without case; set and capture count too"
    , "F:" BR "@0 | X:set,download,x,@500 | X:capture,DOWNLOAD 2,cmd,@600 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> set|download|x| >> capture|DOWNLOAD 2|cmd| >> click|" BR "|Get| >> waitfile|Download 3||")
Row("a collect label and an ask label both count"
    , "F:" BR "@0 | X:collect, Download ,,@500 | X:ask,Download 2,,@600 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> collect| Download || >> ask|Download 2|| >> click|" BR "|Get| >> waitfile|Download 3||")
Row("a {{Download}} the take already uses is taken"
    , "F:" BR "@0 | T:{{ download }}@500 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> text|{{ download }}|| >> click|" BR "|Get| >> " WAIT2)
; ctx.taken: the names the workflow's steps BEFORE this take use (an
; appended take) are taken too, without case and trimmed
Row("ctx.taken: a Download the earlier steps have is not handed out again"
    , "F:" BR "@0 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> click|" BR "|Get| >> " WAIT2, {taken: ["Client", " download "]})
Row("ctx.taken: earlier names and the take's own names together"
    , "F:" BR "@0 | X:set,Download 2,x,@500 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf"), DL("b.pdf", 1101, DLDIR "\b.pdf")]
    , "focus|" BR "|| >> set|Download 2|x| >> click|" BR "|Get| >> waitfile|Download 3|| >> waitfile|Download 5||"
    , {taken: ["DOWNLOAD", "Download 4"], sawSaveAs: true})
Row("ctx.taken: not an array changes nothing"
    , "F:" BR "@0 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> click|" BR "|Get| >> " WAIT1, {taken: "Download"})
Row("...entries that are not strings, or blank, are skipped"
    , "F:" BR "@0 | C:Get@1000", [DL("a.pdf", 1100, DLDIR "\a.pdf")]
    , "focus|" BR "|| >> click|" BR "|Get| >> " WAIT1, {taken: [42, ["Download"], "  ", {name: "Download"}]})
r := Ap(TakeOf("F:" BR "@0 | C:Get@1000").steps, "", [], {taken: ["Download"], sawSaveAs: true})
Check("ctx.taken alone (no download) changes nothing; the Save As note still comes"
    , !r.changed && Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Get|" && Notes(r) == N_SAVEAS, Notes(r))

; ==== 1g. lost, braces, not sure, Save As ================================
r := Row("finalPath empty: the wait only", base, [DL("a.pdf", 1100, "")], pre)
Check("finalPath empty: the could-not-follow note", Notes(r) == N_WAIT1 " || " N_LOST, Notes(r))
r := Row("a final name or folder with {{ }}: nothing derived, the visit stays"
    , baseX, [DL("a.pdf", 1100, "C:\Clients\{{Smith}}\Smith {{2026}}.pdf")], pre keptX)
Check("braces: note and count", Notes(r) == N_WAIT1 " || " N_BRACES && r.counts["unusable"] = 1, Notes(r))
r := Row("braces only in the folder of a rename in place is still a rename (folder unchanged)"
    , baseX, [DL("a.pdf", 1100, "C:\Users\{{x}}\Downloads\Smith.pdf", "C:\Users\{{x}}\Downloads")]
    , pre " >> renamefile|{{Download}}|Smith|")
r := Row("a file older than the recording is not a download: no wait, take unchanged", base
    , [DL("Zebra Holdings budget.xlsx", 1100, DLDIR "\Zebra Holdings budget.xlsx", DLDIR, true)], "focus|" BR "|| >> click|" BR "|Get|")
Check("older file: not-sure note, changed false, counts", Notes(r) == N_NOTSURE && !r.changed
    && r.counts["notSure"] = 1 && r.counts["downloads"] = 0, Notes(r))
r := Row("an older file next to a real download: the download gets its wait, the note comes last", base
    , [DL("old.pdf", 1050, DLDIR "\old.pdf", DLDIR, true), DL("a.pdf", 1100, DLDIR "\a.pdf")], pre)
Check("older + real: notes", Notes(r) == N_WAIT1 " || " N_NOTSURE, Notes(r))
pre := "focus|" BR "|| >> click|" BR "|Get|"      ; from here on: the take before any change
r := Row("Save As with no download: take unchanged", base, [], pre, {sawSaveAs: true})
Check("Save As with no download: changed false + the Save As note", !r.changed && Notes(r) == N_SAVEAS, Notes(r))
r := Row("Save As and only an older file: both notes", base, [DL("old.pdf", 1050, DLDIR "\old.pdf", DLDIR, true)], pre, {sawSaveAs: true})
Check("Save As + older file: notes", Notes(r) == N_NOTSURE " || " N_SAVEAS, Notes(r))
r := Ap(TakeOf(base).steps, TakeOf(base).meta, [DL("a.pdf", 1100, DLDIR "\a.pdf")], {sawSaveAs: true})
Check("Save As WITH a download: no Save As note", Notes(r) == N_WAIT1, Notes(r))
r := Ap(TakeOf(base).steps, TakeOf(base).meta, [], {sawSaveAs: false})
Check("no Save As, no download: no notes, unchanged", !r.changed && r.notes.Length = 0 && Ser(r.steps) == pre)
r := Ap(TakeOf(base).steps, TakeOf(base).meta, [])
Check("no downloads: changed false, steps equal, meta parallel copy"
    , !r.changed && Ser(r.steps) == pre && SerMeta(r.meta) == "0/4660 >> 1000/4660")
t := TakeOf(baseX)
r := Ap(t.steps, "", [DL("a.pdf", 1100, DLDIR "\Smith.pdf")])
Check("no meta: the File Explorer steps are kept as recorded (where the file arrived isn't known)"
    , Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Get|" keptX " >> " WAIT1 && Notes(r) == N_WAIT1 " || " N_KEPT
    , Ser(r.steps) " / " Notes(r))

; ==== 1g2. the pause while a download ran ================================
; The recorder keeps the time the user sat watching a download as a Wait
; step (its tick = when the pause ENDED). After an added wait for the file
; it is counted from when the file was ready: kept as the recorder would
; have written it from that moment, or left out when that is under its floor
; (700 ms before typing / a key press, 1500 ms before anything else).
pd := (at) => [DL("James.pdf", at, DLDIR "\James.pdf")]
takeP := "F:" BR "@0 | C:A@1000 | W:4100@5100 | C:B@5100"
takeT := "F:" BR "@0 | C:A@1000 | W:4000@5000 | T:hello@5000"
expP := "focus|" BR "|| >> click|" BR "|A| >> " WAIT1
expB := " >> click|" BR "|B|"
r := Row("pause: ready at 3000 - the 4.1 s pause becomes 2.1 s", takeP, pd(3000), expP " >> wait|2100||" expB)
Check("pause: shortened - count, notes, meta parallel with the pause's own item kept"
    , PC(r) = 1 && Notes(r) == N_WAIT1 " || " N_PAUSE1
    && SerMeta(r.meta) == "0/4660 >> 1000/4660 >> 3000/0 >> 5100/4660 >> 5100/4660" && r.changed
    , PC(r) " / " Notes(r) " / " SerMeta(r.meta))
r := Row("pause: ready at 4000 - 1100 ms left is under 1500: no pause", takeP, pd(4000), expP expB)
Check("pause: removed - counted, the note, its meta item gone too"
    , PC(r) = 1 && Notes(r) == N_WAIT1 " || " N_PAUSE1
    && SerMeta(r.meta) == "0/4660 >> 1000/4660 >> 4000/0 >> 5100/4660", PC(r) " / " SerMeta(r.meta))
Row("pause: ready at 3600 - exactly the floor (1500) stays", takeP, pd(3600), expP " >> wait|1500||" expB)
Row("pause: ready at 3601 - 1499 is under the floor", takeP, pd(3601), expP expB)
Row("pause: before typing the floor is 700 - 800 left stays", takeT, pd(4200), expP " >> wait|800|| >> text|hello||")
Row("pause: before typing - exactly 700 stays", takeT, pd(4300), expP " >> wait|700|| >> text|hello||")
Row("pause: before typing - 600 left goes", takeT, pd(4400), expP " >> text|hello||")
r := Row("pause: capped at 30 s, all of it after the file was ready - unchanged"
    , "F:" BR "@0 | C:A@1000 | W:30000@100000 | C:B@100000", pd(60000), expP " >> wait|30000||" expB)
Check("pause: unchanged - count 0, no pause note", PC(r) = 0 && Notes(r) == N_WAIT1, Notes(r))
Row("pause: capped at 30 s, the file ready 5 s before it ended - 5 s"
    , "F:" BR "@0 | C:A@1000 | W:30000@100000 | C:B@100000", pd(95000), expP " >> wait|5000||" expB)
r := Row("pause: two pauses with a focus between - the one that ended before the file goes, the next is counted from it"
    , "F:" BR "@0 | C:A@1000 | W:2000@3000 | F:Notepad ahk_exe notepad.exe@3000 | W:6000@9000 | C:B@9000", pd(5000)
    , expP " >> focus|Notepad ahk_exe notepad.exe|| >> wait|4000||" expB)
Check("pause: two pauses - both counted, meta parallel", PC(r) = 2
    && SerMeta(r.meta) == "0/4660 >> 1000/4660 >> 5000/0 >> 3000/4660 >> 9000/4660 >> 9000/4660", SerMeta(r.meta))
r := Row("pause: two files - counted from the later one"
    , "F:" BR "@0 | C:A@1000 | W:6000@7000 | C:B@7000"
    , [DL("b.pdf", 5000, DLDIR "\b.pdf"), DL("a.pdf", 2000, DLDIR "\a.pdf")], expP " >> " WAIT2 " >> wait|2000||" expB)
Check("pause: two files - the plural note, right after the first", PC(r) = 1
    && Notes(r) == "Saw 2 downloads " DASH " added 2 `"Wait for a new file`" steps. || " N_PAUSES, Notes(r))
r := Row("pause: before a File Explorer visit that became a Rename - counted from the file"
    , "F:" BR "@0 | C:Download@1000 | W:2500@3500 | F:" EXDL "@3500 | K:{F2}@3600 | T:Smith@3700"
    , [DL("statement-88.pdf", 1200, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> wait|2300|| >> renamefile|{{Download}}|Smith|")
Check("pause: with a Rename - the pause note before the file-steps note", Notes(r) == N_WAIT1 " || " N_PAUSE1
    . " || Your renaming of it in File Explorer became file steps (3 File Explorer steps left out). || " N_ELSE, Notes(r))
Row("scenario + a pause before File Explorer, with its tick: counted from the file"
    , "F:" BR "@0 | C:Download@1000 | W:2500@4000 | F:" EXDL "@4000 | K:{F2}@5000 | T:Smith@6000"
    , [DL("statement-88.pdf", 2000, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> wait|2000|| >> renamefile|{{Download}}|Smith|")
Row("pause: one that ended before the file was ready goes (the placement row with its old ticks)"
    , "F:" BR "@0 | C:A@1000 | W:800@1100 | F:Notepad ahk_exe notepad.exe@1200 | M:x@1200 | C:B@3000", pd(1300)
    , expP " >> focus|Notepad ahk_exe notepad.exe|| >> move|x|max|" expB)
; the floor is decided by the next ACTION, whatever sits between
Row("floor: a focus between, then a key press - 700", "F:" BR "@0 | C:A@1000 | W:2000@3000 | F:Notepad ahk_exe notepad.exe@3000 | K:^s@3000"
    , pd(2000), expP " >> wait|1000|| >> focus|Notepad ahk_exe notepad.exe|| >> keys|^s||")
Row("floor: a window move between, then typing - 700", "F:" BR "@0 | C:A@1000 | W:2000@3000 | M:x@3000 | T:hi@3000"
    , pd(2000), expP " >> wait|1000|| >> move|x|max| >> text|hi||")
Row("floor: an ask step next - 700, as the recorder marks it", "F:" BR "@0 | C:A@1000 | W:2000@3000 | X:ask,Name,,@3000"
    , pd(2000), expP " >> wait|1000|| >> ask|Name||")
Row("floor: a collect step next - 700, as the recorder marks it", "F:" BR "@0 | C:A@1000 | W:2000@3000 | X:collect,Total,,@3000"
    , pd(2000), expP " >> wait|1000|| >> collect|Total||")
Row("floor: an ask step next - 600 left goes", "F:" BR "@0 | C:A@1000 | W:2000@3000 | X:ask,Name,,@3000"
    , pd(2400), expP " >> ask|Name||")
Row("floor: a focus between, then a click - 1500", "F:" BR "@0 | C:A@1000 | W:2000@3000 | F:Notepad ahk_exe notepad.exe@3000 | C:B@3000"
    , pd(2000), expP " >> focus|Notepad ahk_exe notepad.exe||" expB)
r := Row("floor: another pause between, then typing - 700 for the first; the second, all after the file, stays"
    , "F:" BR "@0 | C:A@1000 | W:1200@3000 | W:900@3900 | T:x@3900", pd(2000)
    , expP " >> wait|1000|| >> wait|900|| >> text|x||")
Check("floor: another pause between - one counted", PC(r) = 1, PC(r))
Row("floor: nothing after - 1500 (1200 left goes)", "F:" BR "@0 | C:A@1000 | W:3000@4000", pd(2800), expP)
Row("floor: nothing after - exactly 1500 stays", "F:" BR "@0 | C:A@1000 | W:3000@4000", pd(2500), expP " >> wait|1500||")
Row("floor: an added Rename next - 1500 (1200 left goes)"
    , "F:" BR "@0 | C:Download@1000 | W:3000@4000 | F:" EXDL "@4000 | K:{F2}@4100 | T:Smith@4200"
    , [DL("statement-88.pdf", 2800, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith|")
r := Row("floor: an added Rename next, typing after it - still 1500 (1200 left goes)"
    , "F:" BR "@0 | C:Download@1000 | W:3000@4000 | F:" EXDL "@4000 | K:{F2}@4100 | T:Smith@4200"
    . " | F:" BR "@6000 | T:x@6100"
    , [DL("statement-88.pdf", 2800, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith| >> focus|" BR "|| >> text|x||")
Check("floor: an added Rename next, typing after it - counted", PC(r) = 1, PC(r))
r := Row("a visit kept as recorded still has its pause judged (a key press next - 700)"
    , "F:" BR "@0 | C:Get@1000 | W:3000@4000 | F:" EXDL "@4000 | K:^x@4100 | F:Notepad ahk_exe notepad.exe@4500 | T:James@4600"
    . " | F:" EXSM "@5000 | K:^v@5100"
    , [DL("statement-88.pdf", 2800, "C:\Clients\Smith\statement-88.pdf")]
    , "focus|" BR "|| >> click|" BR "|Get| >> " WAIT1 " >> wait|1200|| >> focus|" EXDL "|| >> keys|^x||"
    . " >> focus|Notepad ahk_exe notepad.exe|| >> text|James|| >> focus|" EXSM "|| >> keys|^v||")
Check("kept visit: the pause note, then the kept note", Notes(r) == N_WAIT1 " || " N_PAUSE1 " || " N_KEPT
    && PC(r) = 1 && r.counts["keptAsRecorded"] = 1, Notes(r))
; rounding to the recorder's 0.1 s, after the floor test
Row("rounding: 1549 left -> 1500", takeP, pd(3551), expP " >> wait|1500||" expB)
Row("rounding: 1550 left -> 1600", takeP, pd(3550), expP " >> wait|1600||" expB)
Row("rounding never makes a hand-written pause longer", "F:" BR "@0 | C:A@1000 | W:4060@5100 | C:B@5100", pd(1050)
    , expP " >> wait|4060||" expB)
r := Row("rounding back to the same length is no change", "F:" BR "@0 | C:A@1000 | W:4000@5000 | C:B@5000", pd(1049)
    , expP " >> wait|4000||" expB)
Check("rounding back to the same length - count 0, no pause note", PC(r) = 0 && Notes(r) == N_WAIT1, PC(r) " / " Notes(r))
; which pauses are judged
Row("a pause BEFORE the added wait (no action before it) is untouched"
    , "F:" BR "@0 | W:3000@1500 | C:A@2000 | C:B@3000", pd(500)
    , "focus|" BR "|| >> wait|3000|| >> " WAIT1 " >> click|" BR "|A|" expB)
Row("a pause after the next action is untouched, even when its numbers would shorten it"
    , "F:" BR "@0 | C:A@1000 | C:B@5000 | W:4000@7000 | C:C@7000", pd(4000)
    , expP expB " >> wait|4000|| >> click|" BR "|C|")
Row("an added Rename is an action: a pause after it is untouched"
    , "F:" BR "@0 | C:Download@1000 | F:" EXDL "@3000 | K:{F2}@3100 | T:Smith@3200 | F:" BR "@5000 | W:7500@8000 | C:Next@8000"
    , [DL("statement-88.pdf", 1200, DLDIR "\Smith.pdf")]
    , "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1 " >> renamefile|{{Download}}|Smith| >> focus|" BR "||"
    . " >> wait|7500|| >> click|" BR "|Next|")
r := Row("a recorded wait for a file is an action: a pause after it is untouched"
    , "F:" BR "@0 | C:A@1000 | X:waitfile,Report,,@2000 | W:4000@4500 | C:B@4500", pd(1100)
    , expP " >> waitfile|Report|| >> wait|4000||" expB)
Check("a recorded wait for a file - count 0", PC(r) = 0, PC(r))
; when the file was ready: the look at the folder BEFORE the one that saw
; it (readyAfterTick), since the folder is looked at only now and then
pr := (ready, arrived) => [{name: "James.pdf", arrivedTick: arrived, readyAfterTick: ready, finalPath: DLDIR "\James.pdf"
    , origDir: DLDIR, doubt: false}]
takeS := "F:" BR "@0 | C:A@1000 | W:10000@11000 | C:B@11000"
r := Row("ready after: a slow look (seen at 10000, not there at 2000) - counted from 2000", takeS, pr(2000, 10000)
    , expP " >> wait|9000||" expB)
Check("ready after: counted - the note", PC(r) = 1 && Notes(r) == N_WAIT1 " || " N_PAUSE1, PC(r) " / " Notes(r))
Row("ready after: a look before the click - all of the pause kept", takeS, pr(500, 10000), expP " >> wait|10000||" expB)
Row("ready after: missing - counted from arrivedTick", takeS, pd(10000), expP expB)
bad := ""
for ra in ["2000", "", 12000, [], {}] {
    r := Ap(TakeOf(takeS).steps, TakeOf(takeS).meta, pr(ra, 10000))
    if !(Ser(r.steps) == expP expB && PC(r) = 1)
        bad .= "[" A_Index ": " Ser(r.steps) "]"
}
Check("ready after: not a number, or later than arrivedTick - arrivedTick is used", bad == "", bad)
Row("ready after: later than arrivedTick - arrivedTick is used (3000 left stays)"
    , "F:" BR "@0 | C:A@1000 | W:10000@13000 | C:B@13000", pr(12000, 10000), expP " >> wait|3000||" expB)
r := Row("ready after: two files - counted from the later ready moment", takeS
    , [{name: "b.pdf", arrivedTick: 9000, readyAfterTick: 3000, finalPath: DLDIR "\b.pdf", origDir: DLDIR, doubt: false}
    , {name: "a.pdf", arrivedTick: 10000, readyAfterTick: 2000, finalPath: DLDIR "\a.pdf", origDir: DLDIR, doubt: false}]
    , expP " >> " WAIT2 " >> wait|8000||" expB)
r := Row("a download older than the recording never shortens anything", takeP
    , [DL("James.pdf", 3000, DLDIR "\James.pdf", DLDIR, true)], "focus|" BR "|| >> click|" BR "|A| >> wait|4100||" expB)
Check("older download: count 0, unchanged, only the not-sure note", PC(r) = 0 && !r.changed && Notes(r) == N_NOTSURE
    , Notes(r))
r := Row("a take without a download: count 0", takeP, [], "focus|" BR "|| >> click|" BR "|A| >> wait|4100||" expB)
Check("no download: the pauses count is there and 0", PC(r) == 0)
; a pause whose end or length isn't known exactly stays as recorded: never guessed
r := Row("not usable: a pause without a tick stays", "F:" BR "@0 | C:A@1000 | W:4100 | C:B@5100", pd(3000), expP " >> wait|4100||" expB)
Check("not usable: no tick - count 0, no pause note", PC(r) = 0 && Notes(r) == N_WAIT1, Notes(r))
t := TakeOf(takeP)
r := Ap(t.steps, "", pd(3000))
Check("not usable: no meta at all - the pause stays (the wait at the end)"
    , Ser(r.steps) == "focus|" BR "|| >> click|" BR "|A| >> wait|4100||" expB " >> " WAIT1 && PC(r) = 0, Ser(r.steps))
bad := ""
for mi in ["", {tick: "5100", hwnd: 0}, {tick: "", hwnd: 0}, {hwnd: 0}, {tick: [], hwnd: 0}, "5100"] {
    t := TakeOf(takeP)
    t.meta[3] := mi
    r := Ap(t.steps, t.meta, pd(3000))
    if !(Ser(r.steps) == expP " >> wait|4100||" expB && PC(r) = 0)
        bad .= "[meta " A_Index ": " Ser(r.steps) "]"
}
Check("not usable: a meta item that is empty, or a tick that is not a number - the pause stays", bad == "", bad)
bad := ""
for pzLen in ["600-1400", "", "-500", " 4100", "4100 ", "41 00", "41OO", "4100ms", "4.1e3", "4100.0", "+4100", "0x1004"
        , "1234567890123456", "4100`n", "4100`r`n"] {
    t := TakeOf(takeP)
    t.steps[3][2] := pzLen
    r := Ap(t.steps, t.meta, pd(3000))
    if !(Ser(r.steps) == expP " >> wait|" pzLen "||" expB && PC(r) = 0)
        bad .= "[" pzLen ": " Ser(r.steps) "]"
}
Check("not usable: a length that is not a plain whole number of ms - the pause stays", bad == "", bad)
; the input is never touched, also by a run that removes a pause
t := TakeOf(takeP)
before := Ser(t.steps), beforeM := SerMeta(t.meta)
dlIn := pd(4000)
r := Ap(t.steps, t.meta, dlIn)
Check("a run that removes a pause leaves the input steps, meta and downloads alone", r.steps.Length = 4
    && Ser(t.steps) == before && SerMeta(t.meta) == beforeM && t.steps.Length = 4 && t.meta.Length = 4
    && dlIn.Length = 1 && dlIn[1].arrivedTick = 4000 && ObjOwnPropCount(dlIn[1]) = 5, Ser(t.steps))
t := TakeOf(takeP)
r := Ap(t.steps, t.meta, pd(3000))
Check("a run that shortens a pause leaves the input step alone", t.steps[3][2] == "4100" && r.steps[4][2] == "2100"
    && r.steps[4] != t.steps[3])

; ==== 1h. input untouched, copies, garbage ================================
t := TakeOf("F:" BR "@0 | C:Download@1000 | F:" EXDL "@4000 | K:{F2}@5000 | T:Smith@6000")
t.steps[2] := ["click", BR, "Download"]          ; a short step reads its missing field as ""
before := Ser(t.steps), beforeM := SerMeta(t.meta), nIn := t.steps.Length
dlIn := [DL("a.pdf", 1100, "C:\Clients\Smith\Smith.pdf")]
r := Ap(t.steps, t.meta, dlIn)
Check("input steps and meta are not modified", Ser(t.steps) == before && SerMeta(t.meta) == beforeM
    && t.steps.Length = nIn && t.steps[2].Length = 3, Ser(t.steps))
Check("the downloads array is not modified", dlIn.Length = 1 && dlIn[1].name == "a.pdf" && dlIn[1].arrivedTick = 1100
    && ObjOwnPropCount(dlIn[1]) = 5)
Check("result steps are new 4-field arrays", r.steps[2] != t.steps[2] && r.steps[2].Length = 4 && r.steps[1] != t.steps[1])
r.steps[1][2] := "changed", r.meta[1].tick := -1
Check("changing the result doesn't reach the input", t.steps[1][2] == BR && t.meta[1].tick = 0)
r0 := Ap(t.steps, t.meta, [])
Check("unchanged result is still a copy", r0.steps[1] != t.steps[1] && Ser(r0.steps) == before)
r1 := Ap(t.steps, t.meta, dlIn), r2 := Ap(t.steps, t.meta, dlIn)
Check("the same input gives the same result", Ser(r1.steps) == Ser(r2.steps) && SerMeta(r1.meta) == SerMeta(r2.meta)
    && Notes(r1) == Notes(r2))

threw := ""
garbage := [["not an array", "", [DL("a", 1, "")]], [[["click", "x"], "junk"], "", [DL("a", 1, "")]]
    , [[], 5, 7], [TakeOf(base).steps, "meta", Map()], [TakeOf(base).steps, [1, 2], [5, "x", {name: 3}]]
    , [TakeOf(base).steps, TakeOf(base).meta, [{name: "a.pdf", arrivedTick: "soon"}, {arrivedTick: 5}, ""]]
    , [TakeOf(base).steps, TakeOf(base).meta, [{name: "a.pdf", arrivedTick: 1100, finalPath: 42, origDir: [], doubt: "yes"}]]
    , [TakeOf(base).steps, [{tick: "x"}, {hwnd: 1}], [DL("a.pdf", 1100, "nowhere")]]
    , [TakeOf(base).steps, TakeOf(base).meta, [DL("a.pdf", 1100, "C:\")]]
    , [TakeOf(base).steps, TakeOf(base).meta, [DL("a.pdf", 1.5, DLDIR "\b.pdf")]]
    , [TakeOf(baseX).steps, TakeOf(baseX).meta, [DL("a.pdf", 1100, DLDIR "\b.pdf"), DL("a.pdf", 1100, DLDIR "\b.pdf")]]
    , [[["focus", [], {}, ""], ["run", {}, "", ""], ["keys", "#{e}", "", ""], ["focus", EXDL, "", ""]], ["", "", "", ""]
        , [DL("a.pdf", 0, "C:\x\y.pdf")]]
    , [[[1, 2, 3, 4], [{}, [], Map(), ""]], [{tick: {}}, ""], [DL("a.pdf", 0, "C:\x\y.pdf")]]]
for g in garbage {
    try {
        rr := RecFilesApply(g[1], g[2], g[3], {sawSaveAs: "x"})
        if !(IsObject(rr) && (rr.steps is Array) && (rr.notes is Array) && (rr.counts is Map))
            threw .= "[bad shape " A_Index "]"
    } catch as e
        threw .= "[" A_Index ": " e.Message "]"
}
try RecFilesApply(TakeOf(base).steps, TakeOf(base).meta, [DL("a.pdf", 1100, "")], "ctx")
catch as e
    threw .= "[ctx: " e.Message "]"
Check("garbage never throws and always returns the shape", threw == "", threw)
rr := RecFilesApply("not an array", "", [DL("a", 1, "")])
Check("garbage: the untouched result has the pauses count, 0", PC(rr) == 0)
rr := RecFilesApply("not an array", "", [DL("a", 1, "")])
Check("garbage: not an array -> empty steps, unchanged", !rr.changed && rr.steps.Length = 0 && rr.meta == "")
rr := RecFilesApply([["click", "x"], "junk"], "", [DL("a", 1, "")])
Check("garbage: a step that isn't an array -> the take as it came, unchanged", !rr.changed && rr.steps.Length = 2 && rr.steps[2] == "junk")
rr := RecFilesApply(TakeOf(base).steps, TakeOf(base).meta, [{name: "a.pdf", arrivedTick: "soon"}, {arrivedTick: 5}, "", 7])
Check("garbage: downloads without a name or a numeric tick are skipped", !rr.changed && Ser(rr.steps) == pre)
rr := RecFilesApply(TakeOf(base).steps, TakeOf(base).meta, [DL("a.pdf", 1100, "nowhere")])
Check("garbage: a finalPath that isn't a path counts as not followed", rr.counts["notFollowed"] = 1
    && Ser(rr.steps) == pre " >> " WAIT1)
rr := RecFilesApply(TakeOf(base).steps, TakeOf(base).meta, [{name: "a.pdf", arrivedTick: 1100, finalPath: "", origDir: "", doubt: 1}])
Check("garbage: doubt counts only when exactly true (1 is true in AutoHotkey)", rr.counts["notSure"] = 1)
rr := RecFilesApply(TakeOf(base).steps, TakeOf(base).meta, [{name: "a.pdf", arrivedTick: 1100, finalPath: "", origDir: "", doubt: "yes"}])
Check("garbage: a doubt that isn't true is ignored", rr.counts["notSure"] = 0 && rr.counts["downloads"] = 1)

; ==== 2. notes, word for word, and never a name ===========================
Check("note: moving only, singular", RecFilesNoteFileSteps(false, true, 1, 1)
    == "Your moving of it in File Explorer became file steps (1 File Explorer step left out).")
Check("note: renaming only, plural", RecFilesNoteFileSteps(true, false, 2, 5)
    == "Your renaming of them in File Explorer became file steps (5 File Explorer steps left out).")
Check("note: none left out = no brackets", RecFilesNoteFileSteps(true, true, 1, 0)
    == "Your renaming and moving of it in File Explorer became file steps.")
Check("note: waits", RecFilesNoteWaits(1) == N_WAIT1
    && RecFilesNoteWaits(3) == "Saw 3 downloads " DASH " added 3 `"Wait for a new file`" steps.")
Check("note: the time waited, word for word", RecFilesNotePauses(1) == N_PAUSE1 && RecFilesNotePauses(2) == N_PAUSES
    && RecFilesNotePauses(3) == N_PAUSES)
Check("note: the fixed sentences", RecFilesNoteElse() == N_ELSE && RecFilesNoteKept() == N_KEPT
    && RecFilesNoteLost() == N_LOST && RecFilesNoteBraces() == N_BRACES && RecFilesNoteNotSure() == N_NOTSURE
    && RecFilesNoteSaveAs() == N_SAVEAS)
r := Row("moving only via Apply: note says moving", base " | F:" EXSM "@3000 | K:^v@3100"
    , [DL("statement-88.pdf", 1100, "C:\Clients\Smith\statement-88.pdf")]
    , pre " >> " WAIT1 " >> movefile|{{Download}}|C:\Clients\Smith|")
Check("moving only via Apply: the note", InStr(Notes(r), "Your moving of it in File Explorer became file steps (2 File Explorer steps left out).") > 0, Notes(r))
bad := ""
for n in allNotes
    for w in ["Smith", "James", "Zebra", "statement", "Clients", "Someone", ".pdf", ".xlsx", "C:\", "E:\", "D:\", "Download|", "Budget"]
        if InStr(n, w)
            bad .= "[" w " in: " n "]"
Check("no note ever contains a file or folder name (" allNotes.Length " notes)", bad == "" && allNotes.Length > 40, bad)
n1 := 0, n2 := 0
for n in allNotes
    n1 += (n == N_PAUSE1), n2 += (n == N_PAUSES)
Check("... and both pause notes are among them (" n1 " / " n2 ")", n1 > 0 && n2 > 0)

; ==== 3. small pure pieces ================================================
partialYes := ["a.pdf.crdownload", "Unconfirmed 1234.crdownload", "a.PDF.CRDOWNLOAD", "a.pdf.part", "a.partial"
    , "x.tmp", "a.pdf.download", "a.pdf.opdownload", "~$Smith.docx", "desktop.ini", "Desktop.INI", "Thumbs.db", "thumbs.DB"]
partialNo := ["a.pdf", "Smith part.pdf", "crdownload.pdf", "a.parts", "a.tmp.pdf", "~Smith.docx", "x~$.docx"
    , "desktop.ini.pdf", "", "a.download.pdf"]
bad := ""
for n in partialYes
    if !RecFilesIsPartial(n)
        bad .= "[should: " n "]"
for n in partialNo
    if RecFilesIsPartial(n)
        bad .= "[should not: " n "]"
Check("RecFilesIsPartial: browser partials, Office locks, Explorer's own", bad == "", bad)
Check("RecFilesIsPartial: garbage is not partial and never throws", !RecFilesIsPartial([]) && !RecFilesIsPartial(5))
bad := ""
for n in partialYes
    if (n != "a.pdf.opdownload" && !WfIsTempName(n))
        bad .= "[engine disagrees: " n "]"
for n in partialNo
    if WfIsTempName(n)
        bad .= "[engine disagrees: " n "]"
Check("agrees with the engine's WfIsTempName (Opera's .opdownload is the one addition)", bad == "", bad)
Check("a browser's partial name is not a program's scratch file", RecFilesIsBrowserPartial("a.pdf.crdownload")
    && RecFilesIsBrowserPartial("a.pdf.PART") && RecFilesIsBrowserPartial("a.opdownload")
    && !RecFilesIsBrowserPartial("~WRL0001.tmp") && !RecFilesIsBrowserPartial("~$a.docx")
    && !RecFilesIsBrowserPartial("a.pdf") && !RecFilesIsBrowserPartial([]))

cases := [["\\?\C:\Clients\Smith\a.pdf", "C:\Clients\Smith\a.pdf"], ["\\?\UNC\server\share\Smith\a.pdf", "\\server\share\Smith\a.pdf"]
    , ["C:\Clients\a.pdf", "C:\Clients\a.pdf"], ["\\?\C:\$Recycle.Bin\S-1-5-21-1\$RAB12CD.pdf", ""]
    , ["\\?\d:\$RECYCLE.BIN", ""], ["\\?\C:\Clients\$Recycle.Bin\a.pdf", "C:\Clients\$Recycle.Bin\a.pdf"]
    , ["\\?\C:\$Recycle.Bins\a.pdf", "C:\$Recycle.Bins\a.pdf"], ["", ""]
    , ["\\?\C:\$Extend\$Deleted\00D30000001564BD48075B8C", ""], ["\\?\d:\$EXTEND", ""]
    , ["\\?\C:\Clients\$Extend\a.pdf", "C:\Clients\$Extend\a.pdf"]
    , ["\\?\C:\$Extended\a.pdf", "C:\$Extended\a.pdf"]]
bad := ""
for c in cases
    if (RecFilesCleanPath(c[1]) !== c[2])
        bad .= "[" c[1] " -> " RecFilesCleanPath(c[1]) "]"
Check("a final path made usable: \\?\ and \\?\UNC\ off, the Recycle Bin = deleted", bad == "" && RecFilesCleanPath([]) == "", bad)
Check("a file deleted while a program still had it open (kept in \$Extend\$Deleted) is deleted"
    , RecFilesInDeletedStore("C:\$Extend\$Deleted\00D30000001564BD48075B8C") && RecFilesInDeletedStore("d:\$extend")
    && !RecFilesInDeletedStore("C:\Clients\$Extend\a.pdf") && !RecFilesInDeletedStore("C:\$Extended\a.pdf")
    && !RecFilesInDeletedStore([]))
Check("the Recycle Bin test alone", RecFilesInRecycleBin("C:\$Recycle.Bin\S-1-5-21-1\$RAB12CD.pdf")
    && RecFilesInRecycleBin("d:\$RECYCLE.BIN") && !RecFilesInRecycleBin("C:\Clients\$Recycle.Bin\a.pdf")
    && !RecFilesInRecycleBin("C:\$Recycle.Bins\a.pdf") && !RecFilesInRecycleBin([]))
Check("helpers usable on their own never throw on garbage", RecFilesNoType([]) == "" && RecFilesJoin([], "x") == ""
    && RecFilesNoType("Smith.pdf") == "Smith" && RecFilesJoin("C:\", "a") == "C:\a" && RecFilesJoin("C:\x", "a") == "C:\x\a")
Check("a path looks like a folder when its last part has no type", RecFilesLooksLikeFolder("C:\Clients\Smith")
    && RecFilesLooksLikeFolder("C:\Clients\") && RecFilesLooksLikeFolder("C:\Clients\Smith Inc.")
    && !RecFilesLooksLikeFolder("C:\Clients\a.pdf") && !RecFilesLooksLikeFolder('"C:\Clients\a b.xlsx"'))
nowFt := RecFilesNowUtc()
utcFt := (DateDiff(A_NowUTC, "16010101", "Seconds")) * 10000000
locFt := (DateDiff(A_Now, "16010101", "Seconds")) * 10000000
zone := Round((locFt - utcFt) / 36000000000, 2)
Check("RecFilesNowUtc is UTC, not local time (this PC is UTC" (zone >= 0 ? "+" : "") zone ")"
    , Abs(nowFt - utcFt) < 30000000, "diff " (nowFt - utcFt) / 10000 " ms")

; ==== 4. the disk (fixture only) ==========================================
FX := A_Temp "\vk-recfiles-" DllCall("GetCurrentProcessId")
try DirDelete(FX, true)
DOWN := FX "\Downloads", CLI := FX "\Clients\Smith"
DirCreate(DOWN), DirCreate(CLI), DirCreate(DOWN "\Zebra Holdings")
HC() {
    n := 0
    DllCall("GetProcessHandleCount", "ptr", DllCall("GetCurrentProcess", "ptr"), "uint*", &n)
    return n
}
; Set a file's creation time (a UTC FILETIME), the way Windows hands a new
; file the creation time of one that just gave up its name.
SetCtime(path, ft) {
    h := DllCall("CreateFileW", "str", path, "uint", 0x100, "uint", 7, "ptr", 0, "uint", 3, "uint", 0x02000000, "ptr", 0, "ptr")
    if (h = -1)
        return false
    ok := DllCall("SetFileTime", "ptr", h, "Int64*", ft, "ptr", 0, "ptr", 0)
    DllCall("CloseHandle", "ptr", h)
    return ok
}
CtimeOf(path) {
    SplitPath(path, &nm, &dir)
    l := RecFilesList(dir)
    return l.Has(nm) ? l[nm].ctime : 0
}
Polls(st, n := 2) {
    loop n
        RecFilesPoll(st, A_TickCount)
}
OLD_FT := 132223104000000000          ; 2020-01-01, UTC
; a junction for the Downloads-through-a-junction test, made before the
; handle count starts (RunWait itself keeps two handles the first time)
REAL := FX "\RealDownloads", JN := FX "\DownJ"
DirCreate(REAL)
RunWait(A_ComSpec ' /c mklink /J "' JN '" "' REAL '"', , "Hide")
FileAppend("old", DOWN "\James old.pdf")
FileAppend("", DOWN "\Smith empty.txt")
FileAppend("12345", DOWN "\Zebra Holdings\inner.pdf")
h0 := HC()

snap := RecFilesSnapshot(DOWN)
Check("snapshot: files only, no sub-folders, no recursion", snap.Count = 2 && snap.Has("James old.pdf")
    && snap.Has("smith EMPTY.txt") && !snap.Has("Zebra Holdings") && !snap.Has("inner.pdf"))
Check("snapshot: size and id (= the engine's WfFileId)", snap["James old.pdf"].size = 3 && snap["Smith empty.txt"].size = 0
    && snap["James old.pdf"].id != "" && snap["James old.pdf"].id == WfFileId(DOWN "\James old.pdf")
    && snap["Smith empty.txt"].id == WfFileId(DOWN "\Smith empty.txt"), snap["James old.pdf"].id)
Check("snapshot: a missing folder / garbage gives an empty Map", RecFilesSnapshot(FX "\nope").Count = 0
    && RecFilesSnapshot("").Count = 0 && RecFilesSnapshot([]).Count = 0 && (RecFilesSnapshot(FX "\nope") is Map))

; the two-poll rule: a file written in two chunks
st := RecFilesBegin(DOWN)
lookBefore := A_TickCount
RecFilesPoll(st, lookBefore)
Check("begin + poll: what was there is never seen", st.seen.Length = 0)
f := FileOpen(DOWN "\Smith chunks.pdf", "w")
f.Write("first"), f.Close()
firstLook := A_TickCount
RecFilesPoll(st, firstLook)
c1 := st.seen.Length
FileAppend(" second", DOWN "\Smith chunks.pdf")
RecFilesPoll(st, A_TickCount)
c2 := st.seen.Length
RecFilesPoll(st, A_TickCount)
c3 := st.seen.Length
RecFilesPoll(st, A_TickCount)
Check("two chunks: not seen until the size holds for two polls, then once", c1 = 0 && c2 = 0 && c3 = 1 && st.seen.Length = 1
    , c1 "/" c2 "/" c3 "/" st.seen.Length)
Check("two chunks: arrivedTick = the poll that first saw it, not the one that accepted it"
    , st.seen.Length && st.seen[1].arrivedTick = firstLook && !st.seen[1].doubt)
Check("two chunks: readyAfterTick = the look before the one that first saw it"
    , st.seen.Length && st.seen[1].readyAfterTick = lookBefore, st.seen.Length ? st.seen[1].readyAfterTick - lookBefore : "")
FileAppend("", DOWN "\James zero.pdf")
Polls(st, 3)
Check("a 0-byte file is never seen by a poll", st.seen.Length = 1)
FileAppend("more", DOWN "\James old.pdf")
Polls(st, 3)
Check("a file that was there at the start and changed is not a download", st.seen.Length = 1)
FileMove(DOWN "\Smith empty.txt", DOWN "\Smith renamed.txt")
FileAppend("x", DOWN "\Smith renamed.txt")
Polls(st, 3)
Check("a file that was there at the start, renamed, is not a download (same identity)", st.seen.Length = 1)

; a .crdownload renamed into place: it counts from when it showed up
; FINISHED -- a browser can fill its partial file while a Save As box is
; still open, so the partial's creation time is no guide
FileAppend("partial bytes", DOWN "\Zebra Holdings 2026.pdf.crdownload")
Polls(st, 2)
Check("a .crdownload is never seen", st.seen.Length = 1)
Sleep(1500)
renameTick := A_TickCount
FileMove(DOWN "\Zebra Holdings 2026.pdf.crdownload", DOWN "\Zebra Holdings 2026.pdf")
Polls(st, 4)
afterTick := A_TickCount
z := st.seen.Length >= 2 ? st.seen[2] : {name: "", arrivedTick: -999999, id: "", doubt: true}
Check("the renamed-in .crdownload is seen once, by its finished name", st.seen.Length = 2 && z.name == "Zebra Holdings 2026.pdf"
    && z.id == WfFileId(DOWN "\Zebra Holdings 2026.pdf"), st.seen.Length " " z.name)
Check("... arrivedTick at or after it was renamed into place, not when the partial began"
    , z.arrivedTick >= renameTick && z.arrivedTick <= afterTick, "rename " renameTick " arrived " z.arrivedTick " after " afterTick)
Check("... it isn't in doubt, and every arrivedTick is an integer", !z.doubt && (z.arrivedTick is Integer)
    && (st.seen[1].arrivedTick is Integer))

; renamed after it was seen: keeps the name it arrived with; moves are followed
FileMove(DOWN "\Smith chunks.pdf", DOWN "\2026-11-10 Smith statement.pdf")
FileMove(DOWN "\2026-11-10 Smith statement.pdf", CLI "\2026-11-10 Smith statement.pdf")
FileMove(DOWN "\Zebra Holdings 2026.pdf", DOWN "\Zebra Holdings final.pdf")
idZ := st.seen[2].id
Check("PathById follows a rename + move on the same drive", RecFilesPathById(st.seen[1].id, DOWN) = CLI "\2026-11-10 Smith statement.pdf"
    , RecFilesPathById(st.seen[1].id, DOWN))
Check("PathById: no \\?\ prefix, the case as on disk", SubStr(RecFilesPathById(idZ, DOWN), 1, 4) != "\\?\"
    && RecFilesPathById(idZ, DOWN) == DOWN "\Zebra Holdings final.pdf", RecFilesPathById(idZ, DOWN))
Check("PathById: any folder on the volume works as the hint", RecFilesPathById(idZ, A_Temp) == DOWN "\Zebra Holdings final.pdf")
; seen once, then moved out before a second poll; and one only seen by Finish
FileAppend("abc", DOWN "\James once.pdf")
RecFilesPoll(st, A_TickCount)
FileMove(DOWN "\James once.pdf", CLI "\James once.pdf")
RecFilesPoll(st, A_TickCount)
FileAppend("abcd", DOWN "\Smith last.pdf")
; one seen and then deleted
FileAppend("gone", DOWN "\James deleted.pdf")
Polls(st, 2)
delId := WfFileId(DOWN "\James deleted.pdf")
FileDelete(DOWN "\James deleted.pdf")
Check("PathById: a deleted file gives empty", RecFilesPathById(delId, DOWN) == "")
Check("PathById: garbage ids, another volume's serial, a missing hint give empty"
    , RecFilesPathById("", DOWN) == "" && RecFilesPathById("zz", DOWN) == "" && RecFilesPathById([], DOWN) == ""
    && RecFilesPathById("00000001-" SubStr(idZ, 10), DOWN) == "" && RecFilesPathById(idZ, FX "\nope") == "")
; a 0-byte file seen once and then moved away is no download either
FileAppend("", DOWN "\Smith blank.pdf")
RecFilesPoll(st, A_TickCount)
FileMove(DOWN "\Smith blank.pdf", CLI "\Smith blank.pdf")

dls := RecFilesFinish(st)
names := ""
for x in dls
    names .= (names = "" ? "" : ",") x.name
sortedOk := true
loop dls.Length - 1
    sortedOk := sortedOk && dls[A_Index].arrivedTick <= dls[A_Index + 1].arrivedTick
got := StrSplit(names, ","), gotSorted := ""
for n in ["James deleted.pdf", "James once.pdf", "Smith chunks.pdf", "Smith last.pdf", "Zebra Holdings 2026.pdf"]
    for g in got
        if (g == n)
            gotSorted .= n ","
Check("Finish: every download once, in arrivedTick order", dls.Length = 5 && gotSorted
    == "James deleted.pdf,James once.pdf,Smith chunks.pdf,Smith last.pdf,Zebra Holdings 2026.pdf," && sortedOk, names " " TicksOf(dls))
byName := Map()
for x in dls
    byName[x.name] := x
Check("Finish: renamed + moved file -> its path now", byName.Has("Smith chunks.pdf")
    && byName["Smith chunks.pdf"].finalPath == CLI "\2026-11-10 Smith statement.pdf")
Check("Finish: renamed in place -> its path now", byName.Has("Zebra Holdings 2026.pdf")
    && byName["Zebra Holdings 2026.pdf"].finalPath == DOWN "\Zebra Holdings final.pdf")
Check("Finish: deleted -> empty", byName.Has("James deleted.pdf") && byName["James deleted.pdf"].finalPath == "")
Check("Finish: seen once then moved away -> still found", byName.Has("James once.pdf")
    && byName["James once.pdf"].finalPath == CLI "\James once.pdf")
Check("Finish: seen only by the final poll -> accepted, where it is", byName.Has("Smith last.pdf")
    && byName["Smith last.pdf"].finalPath == DOWN "\Smith last.pdf")
ok := true
for x in dls
    ok := ok && x.origDir == DOWN && (x.arrivedTick is Integer) && x.doubt = false
Check("Finish: origDir is the watched folder, arrivedTick an integer, none in doubt", ok)
Check("Finish: 0-byte files are not downloads (still there, or seen once and moved away)", !byName.Has("James zero.pdf")
    && !byName.Has("Smith blank.pdf"))
Check("Finish twice gives nothing new", RecFilesFinish(st).Length = dls.Length)
Check("Finish / Poll on garbage state never throw", RecFilesFinish({}).Length = 0 && (RecFilesPoll("x", 0), true)
    && RecFilesFinish("").Length = 0)

; end to end: a take + the real Finish output -> file steps
take := TakeOf("F:" BR "@" st.startTick " | C:Download@" (st.startTick + 10) " | F:" EXDL "@" (st.startTick + 999999)
    . " | K:{F2}@" (st.startTick + 1000000))
one := [byName["Smith chunks.pdf"]]
r := Ap(take.steps, take.meta, one)
Check("end to end: Finish output -> wait + rename + move", Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Download| >> " WAIT1
    . " >> renamefile|{{Download}}|2026-11-10 Smith statement| >> movefile|{{Download}}|" CLI "|", Ser(r.steps))
; ...with the pause the user sat through while it downloaded: the click 3 s
; before the file was ready (the last look that didn't see it), the pause
; from the click to 2 s after it, so 2 s of it stay
ea := one[1].arrivedTick, er := one[1].readyAfterTick
take := TakeOf("F:" BR "@" (er - 4000) " | C:Download@" (er - 3000) " | W:5000@" (er + 2000)
    . " | F:" EXDL "@" (ea + 999999) " | K:{F2}@" (ea + 1000000))
r := Ap(take.steps, take.meta, one)
Check("end to end with a pause: counted from when the file was ready", Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Download| >> "
    . WAIT1 " >> wait|2000|| >> renamefile|{{Download}}|2026-11-10 Smith statement| >> movefile|{{Download}}|" CLI "|"
    && PC(r) = 1, Ser(r.steps))
ok := true
for x in dls
    ok := ok && (x.readyAfterTick is Integer) && x.readyAfterTick <= x.arrivedTick
Check("Finish: readyAfterTick an integer, never after arrivedTick", ok)

; ---- when the folder is looked at only every 10 s (a slow folder) --------
; The file is ready about 2 s into the take, but the next look is at 10 s:
; the pause the user spent after it was ready must all stay.
DS := FX "\DownSlow"
DirCreate(DS)
stS := RecFilesBegin(DS)
s0 := A_TickCount
RecFilesPoll(stS, s0)
FileAppend("Smith pdf", DS "\Smith slow.pdf")
RecFilesPoll(stS, s0 + 10000)
RecFilesPoll(stS, s0 + 20000)
dlS := RecFilesFinish(stS)
Check("slow folder: arrivedTick = the look that saw it, readyAfterTick = the look before"
    , dlS.Length = 1 && dlS[1].arrivedTick = s0 + 10000 && dlS[1].readyAfterTick = s0
    , dlS.Length ? (dlS[1].arrivedTick - s0) "/" (dlS[1].readyAfterTick - s0) : "none")
take := TakeOf("F:" BR "@" s0 " | C:Download@" (s0 + 1000) " | W:10000@" (s0 + 11000) " | C:Next@" (s0 + 11000))
r := Ap(take.steps, take.meta, dlS)
Check("slow folder: the 9 s spent after the file was ready all stay", Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Download| >> "
    . WAIT1 " >> wait|10000|| >> click|" BR "|Next|" && PC(r) = 0, Ser(r.steps))
; a look that could not list the folder (it was gone for a moment) is not a
; look that missed the file
DF := FX "\DownGone"
DirCreate(DF)
stF := RecFilesBegin(DF)
f0 := A_TickCount
RecFilesPoll(stF, f0)
; renamed with MoveFileW: DirMove leaves about 200 handles open in this process
; (measured), which the handle-count check below would read as a leak
DllCall("MoveFileW", "str", DF, "str", DF "-away")
RecFilesPoll(stF, f0 + 5000)
DllCall("MoveFileW", "str", DF "-away", "str", DF)
FileAppend("James pdf", DF "\James back.pdf")
RecFilesPoll(stF, f0 + 10000)
RecFilesPoll(stF, f0 + 20000)
dlF := RecFilesFinish(stF)
Check("a failed look is not counted: readyAfterTick = the last look that listed the folder"
    , dlF.Length = 1 && dlF[1].readyAfterTick = f0 && dlF[1].arrivedTick = f0 + 10000
    , dlF.Length ? (dlF[1].arrivedTick - f0) "/" (dlF[1].readyAfterTick - f0) : "none")
Check("RecFilesList says whether the folder could be listed", (RecFilesList(DF, &okL), okL = true)
    && (RecFilesList(FX "\nope", &okN), okN = false) && (RecFilesList("", &okE), okE = false))

; ---- a name freed and taken again (the same statement name, twice) -------
; Windows hands a file that takes a just-freed name the old file's creation
; time; the second download must still count from when it showed up.
D2 := FX "\Down2"
DirCreate(D2)
st2 := RecFilesBegin(D2)
FileAppend("Smith pdf", D2 "\statement.pdf.crdownload")
FileMove(D2 "\statement.pdf.crdownload", D2 "\statement.pdf")
Polls(st2)
FileMove(D2 "\statement.pdf", D2 "\Smith statement.pdf")     ; the user renames it
Sleep(600)
clickB := A_TickCount                                        ; the next client's Download
FileAppend("James pdf, longer", D2 "\statement.pdf.crdownload")
FileMove(D2 "\statement.pdf.crdownload", D2 "\statement.pdf")
Polls(st2)
FileMove(D2 "\statement.pdf", D2 "\James statement.pdf")
dl2 := RecFilesFinish(st2)
Check("name taken again: two downloads, each followed to its own new name", dl2.Length = 2
    && dl2[1].finalPath == D2 "\Smith statement.pdf" && dl2[2].finalPath == D2 "\James statement.pdf"
    && dl2[1].name == "statement.pdf" && dl2[2].name == "statement.pdf", dl2.Length)
Check("name taken again: the second counts from when it showed up, never before the click that made it"
    , dl2.Length = 2 && dl2[2].arrivedTick >= clickB && !dl2[2].doubt, dl2.Length = 2 ? (dl2[2].arrivedTick - clickB) " ms" : "")
; the first one filed away (out of sight, still on the disk), then a new one
; under its name with its creation time: two downloads, not one saved again
D2b := FX "\Down2b"
DirCreate(D2b)
st2b := RecFilesBegin(D2b)
FileAppend("Smith pdf", D2b "\statement.pdf")
Polls(st2b)
ct2b := CtimeOf(D2b "\statement.pdf")
FileMove(D2b "\statement.pdf", CLI "\statement.pdf")
FileAppend("James pdf, longer", D2b "\statement.pdf")
SetCtime(D2b "\statement.pdf", ct2b)
Polls(st2b)
dl2b := RecFilesFinish(st2b)
Check("a download filed away and a new one under its name: two downloads, each where it is"
    , dl2b.Length = 2 && dl2b[1].finalPath == CLI "\statement.pdf" && dl2b[2].finalPath == D2b "\statement.pdf", dl2b.Length)
FileDelete(CLI "\statement.pdf")

; ---- older than the recording: maybe not a download ----------------------
D3 := FX "\Down3"
DirCreate(D3)
FileAppend("old budget", D3 "\Zebra Holdings budget.xlsx")
FileAppend("old letter", CLI "\Smith old letter.pdf")
SetCtime(CLI "\Smith old letter.pdf", OLD_FT)
SetCtime(D3 "\Zebra Holdings budget.xlsx", OLD_FT)
FileAppend("aaa", D3 "\statement.pdf")
st3 := RecFilesBegin(D3)
; a program saves the old workbook: copy written, original renamed away, the
; copy renamed into its name, the original deleted (Windows hands the copy
; the old creation time -- set here too, so the test doesn't hang on timing)
FileAppend("new budget!!", D3 "\~WRL0001.tmp")
FileMove(D3 "\Zebra Holdings budget.xlsx", D3 "\~WRL0002.tmp")
FileMove(D3 "\~WRL0001.tmp", D3 "\Zebra Holdings budget.xlsx")
SetCtime(D3 "\Zebra Holdings budget.xlsx", OLD_FT)
FileDelete(D3 "\~WRL0002.tmp")
FileMove(CLI "\Smith old letter.pdf", D3 "\Smith old letter.pdf")       ; an old file moved in
FileDelete(D3 "\statement.pdf")                                         ; a name there at the start...
FileAppend("a new statement", D3 "\statement.pdf")                      ; ...taken by a new file
Polls(st3, 3)
dl3 := RecFilesFinish(st3)
by3 := Map()
for x in dl3
    by3[x.name] := x
Check("older: a program's save of a file that was there, and an old file moved in, are in doubt"
    , by3.Has("Zebra Holdings budget.xlsx") && by3["Zebra Holdings budget.xlsx"].doubt = true
    && by3.Has("Smith old letter.pdf") && by3["Smith old letter.pdf"].doubt = true, dl3.Length)
Check("a new file under a name that was there at the start is seen (its listing changed)", by3.Has("statement.pdf"))
r := Ap([["focus", BR, "", ""], ["click", BR, "Get", ""]], [{tick: st3.startTick, hwnd: 0}, {tick: st3.startTick + 5, hwnd: 0}]
    , [by3.Has("Zebra Holdings budget.xlsx") ? by3["Zebra Holdings budget.xlsx"] : ""])
Check("older -> Apply: no wait for it, the not-sure note", !r.changed && Notes(r) == N_NOTSURE && r.steps.Length = 2, Notes(r))
; seen as a browser's partial download first: certainly a download, even old
D3b := FX "\Down3b"
DirCreate(D3b)
st3b := RecFilesBegin(D3b)
FileAppend("James bytes", D3b "\James 1099.pdf.crdownload")
SetCtime(D3b "\James 1099.pdf.crdownload", OLD_FT)
Polls(st3b, 1)
FileMove(D3b "\James 1099.pdf.crdownload", D3b "\James 1099.pdf")
Polls(st3b)
dl3b := RecFilesFinish(st3b)
Check("an old creation time on a file seen as a .crdownload: not in doubt", dl3b.Length = 1 && dl3b[1].doubt = false
    && dl3b[1].name == "James 1099.pdf")

; ---- the download saved again by a program, then filed ------------------
D4 := FX "\Down4"
DirCreate(D4)
st4 := RecFilesBegin(D4)
FileAppend("pdf bytes", D4 "\statement-88.pdf.crdownload")
FileMove(D4 "\statement-88.pdf.crdownload", D4 "\statement-88.pdf")
Polls(st4)
ct := CtimeOf(D4 "\statement-88.pdf")
FileAppend("pdf bytes + a note", D4 "\~ed1.tmp")
FileMove(D4 "\statement-88.pdf", D4 "\~ed2.tmp")
FileMove(D4 "\~ed1.tmp", D4 "\statement-88.pdf")
SetCtime(D4 "\statement-88.pdf", ct)
FileDelete(D4 "\~ed2.tmp")
Polls(st4, 3)
FileMove(D4 "\statement-88.pdf", CLI "\statement-88.pdf")
dl4 := RecFilesFinish(st4)
Check("saved again by a program: still ONE download, followed to where it was filed", dl4.Length = 1
    && dl4[1].finalPath == CLI "\statement-88.pdf" && dl4[1].name == "statement-88.pdf" && !dl4[1].doubt
    , dl4.Length ": " (dl4.Length ? StrReplace(dl4[1].finalPath, FX, "<FX>") : ""))
FileDelete(CLI "\statement-88.pdf")
; ...saved again between the first look and the second: the one download
; keeps the look before its first sighting as its ready moment
D4b := FX "\Down4b"
DirCreate(D4b)
st4b := RecFilesBegin(D4b)
g0 := A_TickCount
RecFilesPoll(st4b, g0)
FileAppend("pdf bytes", D4b "\Smith 4b.pdf")
RecFilesPoll(st4b, g0 + 10000)
ct := CtimeOf(D4b "\Smith 4b.pdf")
FileAppend("pdf bytes + a note", D4b "\~ed1.tmp")
FileMove(D4b "\Smith 4b.pdf", D4b "\~ed2.tmp")
FileMove(D4b "\~ed1.tmp", D4b "\Smith 4b.pdf")
SetCtime(D4b "\Smith 4b.pdf", ct)
FileDelete(D4b "\~ed2.tmp")
RecFilesPoll(st4b, g0 + 20000)
RecFilesPoll(st4b, g0 + 30000)
dl4b := RecFilesFinish(st4b)
Check("saved again before the second look: one download, ready after the look before it was first seen"
    , dl4b.Length = 1 && dl4b[1].arrivedTick = g0 + 10000 && dl4b[1].readyAfterTick = g0
    , dl4b.Length ": " (dl4b.Length ? (dl4b[1].arrivedTick - g0) "/" (dl4b[1].readyAfterTick - g0) : ""))
; a caller whose ticks run behind the clock RecFilesBegin read: the ready
; moment is never after the first sighting
D4c := FX "\Down4c"
DirCreate(D4c)
st4c := RecFilesBegin(D4c)
FileAppend("James bytes", D4c "\James 4c.pdf")
RecFilesPoll(st4c, 5)
RecFilesPoll(st4c, 6)
dl4c := RecFilesFinish(st4c)
Check("ready after: never later than the first sighting", dl4c.Length = 1 && dl4c[1].arrivedTick = 5
    && dl4c[1].readyAfterTick = 5, dl4c.Length ? dl4c[1].readyAfterTick : "none")
; ...but a different file put under a deleted download's name is not it
D5 := FX "\Down5"
DirCreate(D5)
st5 := RecFilesBegin(D5)
FileAppend("first", D5 "\James gone.pdf")
Polls(st5)
FileDelete(D5 "\James gone.pdf")
FileAppend("something else entirely", D5 "\James gone.pdf")
SetCtime(D5 "\James gone.pdf", OLD_FT)
dl5 := RecFilesFinish(st5)
first5 := ""
for x in dl5
    if (x.doubt = false)
        first5 := x
Check("a deleted download whose name another file took: finalPath empty (never the other file)"
    , IsObject(first5) && first5.finalPath == "" && dl5.Length = 2, dl5.Length)

; ---- renamed before the first look: the name it arrived with ------------
D6 := FX "\Down6"
DirCreate(D6)
st6 := RecFilesBegin(D6)
FileAppend("bytes", D6 "\statement-77.pdf.crdownload")
Polls(st6, 1)
FileMove(D6 "\statement-77.pdf.crdownload", D6 "\statement-77.pdf")
FileMove(D6 "\statement-77.pdf", D6 "\Smith 77.pdf")
Polls(st6)
dl6 := RecFilesFinish(st6)
Check("renamed before a poll saw it finished: arrival name from its partial, so the rename isn't lost"
    , dl6.Length = 1 && dl6[1].name == "statement-77.pdf" && dl6[1].finalPath == D6 "\Smith 77.pdf"
    , dl6.Length ? dl6[1].name : "none")
FileAppend("bytes", D6 "\Unconfirmed 4242.crdownload")
st6b := RecFilesBegin(D6)
FileAppend("more", D6 "\Unconfirmed 4243.crdownload")
Polls(st6b, 1)
FileMove(D6 "\Unconfirmed 4243.crdownload", D6 "\James 88.pdf")
Polls(st6b)
dl6b := RecFilesFinish(st6b)
Check("... Chrome's 'Unconfirmed' placeholder is no name: the finished name stands", dl6b.Length = 1
    && dl6b[1].name == "James 88.pdf", dl6b.Length ? dl6b[1].name : "none")

; ---- a Downloads folder reached through a junction ----------------------
if DirExist(JN) {
    stj := RecFilesBegin(JN)
    FileAppend("abc", JN "\Smith j.pdf")
    Polls(stj)
    dlj := RecFilesFinish(stj)
    Check("junction: a file left where it arrived is reported under the folder as named (no made-up move)"
        , dlj.Length = 1 && dlj[1].finalPath == JN "\Smith j.pdf", dlj.Length ? StrReplace(dlj[1].finalPath, FX, "<FX>") : "")
    r := Ap([["focus", BR, "", ""], ["click", BR, "Get", ""], ["focus", EXDL, "", ""], ["keys", "{F2}", "", ""]]
        , [{tick: stj.startTick, hwnd: 0}, {tick: stj.startTick + 5, hwnd: 0}, {tick: stj.startTick + 99999, hwnd: 0}
        , {tick: stj.startTick + 99999, hwnd: 0}], dlj)
    Check("junction -> Apply: just the wait", Ser(r.steps) == "focus|" BR "|| >> click|" BR "|Get| >> " WAIT1
        . " >> focus|" EXDL "|| >> keys|{F2}||", Ser(r.steps))
    try DirDelete(JN)
} else
    Check("junction: could be made in the fixture", false, "mklink /J failed")

; a folder that holds 3,000 files: what one snapshot and one quiet poll cost
BIG := FX "\Big"
DirCreate(BIG)
loop 3000
    FileAppend("", BIG "\Zebra Holdings " A_Index ".txt")
DllCall("QueryPerformanceFrequency", "Int64*", &qf := 0)
QPC() {
    DllCall("QueryPerformanceCounter", "Int64*", &c := 0)
    return c
}
t0 := QPC(), sb := RecFilesSnapshot(BIG), snapMs := Round((QPC() - t0) * 1000 / qf, 1)
stB := RecFilesBegin(BIG)
t0 := QPC(), RecFilesPoll(stB, A_TickCount), pollMs := Round((QPC() - t0) * 1000 / qf, 1)
Check("3,000 files: snapshot " snapMs " ms, a quiet poll " pollMs " ms (poll under 100 ms)", sb.Count = 3000 && pollMs < 100
    && stB.seen.Length = 0)

h1 := HC()
Check("no handle left open (process handle count " h0 " -> " h1 ")", h1 <= h0, h0 " -> " h1)
try FileOpen(CLI "\2026-11-10 Smith statement.pdf", "rw -rwd").Close(), lockOk := true
catch
    lockOk := false
Check("a followed file opens exclusively afterwards (nothing holds it)", lockOk)
Check("every Apply result passes the engine's checks (" apCount " results)", engineBad == "", engineBad)
Check("every Apply result has the pauses count, and the pause note exactly when it is not 0", pauseBad == "", pauseBad)
try DirDelete(JN)
try DirDelete(FX, true)
Check("nothing left behind in %TEMP%", !DirExist(FX))

TestEnd()

TicksOf(dls) {
    out := ""
    for x in dls
        out .= x.arrivedTick - dls[1].arrivedTick ","
    return out
}
