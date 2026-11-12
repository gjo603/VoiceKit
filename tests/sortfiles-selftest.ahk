#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; test-timeout: 240
; (tests\Run-Tests.ps1 reads the line above: this suite takes about 95 s,
; because every click waits out the tool's settle time first.)
; Self-test for macros\SortFiles.ahk, the real window in a child process:
;   - nothing usable on the command line gives the plain dialog;
;   - a fixture parent with 3 folders and 5 files: buttons captioned by
;     folder; a click files the file (exactly one file, the right folder),
;     and a double-click still files only one; a clash gets a number and
;     nothing is replaced; the file is opened for a look as a read-only copy,
;     so a viewer holding that copy doesn't stop the move; the Name box
;     renames and keeps the type; a bad name and a bad "Inside" folder are
;     refused and the file stays; the Inside box starts empty and is never
;     saved; Undo twice; Skip; a rule making its button the Default and
;     filling in the name, and no Default left over for the next file; Sort
;     All Matches asks first, leaves a file matched only by words inside a
;     PDF, and reports a busy file; a locked file gets the Try Again / Skip
;     dialog; the summary line; only Undo and Close usable at the end;
;   - a subfolder called Skip gets "Skip (folder)"; New Folder...; Rule
;     Problems on load; Edit Rules and Reload Rules; no Python -> the "off"
;     line and Set It Up (the install command is a fake that only counts);
;   - 30 folders: the Find box (case ignored), the list and Move Here; a rule
;     pre-selects its row and makes Move Here the Default; with nothing picked
;     Move Here asks for a pick instead of using the first row; "needs pypdf"
;     makes the one-time offer, and Not Now turns the PDF rules off without
;     running the install;
;   - Edit Rules makes the starter sheet when there is none;
;   - Sort All Matches: Cancel moves nothing; a typed name is used for the
;     file on screen; skipped files are left; a PDF whose words couldn't be
;     read is left when a rule on words comes before its name rule;
;   - start-up and Close: a click while the first PDF is still being read is
;     ignored; Close during a read waits for it and leaves nothing in %TEMP%;
;     a second launch leaves the open window alone;
;   - opening and missing things: a type that could run a program is never
;     opened, another unknown type only on Open It; the same file given twice
;     counts once; a folder renamed after the window opened is not made again
;     (nor the folder for sorted files); a file gone before its turn is said
;     in plain words; Undo makes the folder it came from again, and says so
;     plainly when it can't;
;   - folder names too long for a button switch to the list;
;   - a folder deleted under the window: two clicks on its button (0, 150
;     and 300 ms apart, both on the SAME control, which then shows another
;     folder) are refused once and the second is ignored, so the file lands
;     in no folder; a click after the settle time files into the folder the
;     button shows now; a click on a button that shows no folder any more is
;     ignored; a click while the tool writes its "done" line is acted on;
;   - the same in list mode (their own pick deleted, two clicks on Move Here);
;     a few letters typed in the Find box then Move Here (or Enter) at once
;     files into the row shown;
;   - a click while a PDF is read adds "Still working ..." to the status
;     line, once, and when the read ends the line is exactly what a run
;     without that click shows; the button then files; the same for a click
;     on a button that shows no folder; Close then says only its own
;     sentence, and a click after it adds no notice;
;   - a burst of three clicks (200 and 170 ms apart) on a folder that has
;     gone, or as the next file appears, files nothing after the first;
;   - a key typed in the Find box right behind a Move Here click doesn't
;     change the folder it files into;
;   - a sentence put back after an ignored click (the PDF read after a busy
;     file, the one-time setup) is the same as without the click;
;   - privacy: no file under the fixture's logs folder, the counter file,
;     the seam file or the fake logs holds a fixture file or folder name; the
;     seam file holds only its four fixed lines; no phrases file, capture
;     file or viewing copy is left in %TEMP%; the tool raises no tray notes.
;
; The tool's "done" seam (VOICEKIT_SORTFILES_DONE, see its header) is where a
; test learns that an action has ended when the screen can't show it (the
; same file shown again after Sort All Matches or Reload Rules), and why a
; click did nothing ("dropped busy" / "dropped settle" / "dropped stale").
;
; The tool is pointed at fixture settings and rules and a fake PDF matcher by
; its own environment variables (see its header), and it counts "open it"
; instead of starting a viewer. Its windows are found by the child's PID and
; driven by control handle (WM_COMMAND, WM_SETTEXT, list-box messages) -- never
; the foreground, never Send. Fixtures live under %TEMP%\vk-sortfiles-<pid>
; and are removed at the end; names are made up.
; In section A, the first click that has no effect is written down with the
; state of the window at that moment (see AfterClick), in the FAIL lines that
; follow it.
; SORTFILES_SELFTEST_TOOL (optional) runs another copy of the tool (mutants).
; Writes PASS/FAIL to sortfiles-selftest.result, ending ALL PASSED / N FAILURE(S).
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("sortfiles-selftest")
SetTitleMatchMode(3)

global EM := Chr(0x2014)
global ELL := Chr(0x2026)
global myPid := DllCall("GetCurrentProcessId", "uint")
global fx := A_Temp "\vk-sortfiles-" myPid
global tool := EnvGet("SORTFILES_SELFTEST_TOOL")
if (tool = "")
    tool := A_ScriptDir "\..\macros\SortFiles.ahk"
global ini := fx "\logs\settings.ini"
global openLog := fx "\open.log"
global doneLog := fx "\done.log"
global NOTICE := "Still working " Chr(0x2014) " try that again in a moment."
global lastGap := 0                      ; the gap PressTwice really made, in ms
global lastGaps := ""                    ; the gaps PressBurst really made, in ms
global lastDone := 0                     ; "done" lines just before Press posted its click
global kids := []                        ; every child PID, for the cleanup and the temp check
global year := FormatTime(A_Now, "yyyy")
global taxYear := year - 1
global t0 := A_TickCount
Secs() => Round((A_TickCount - t0) / 1000) " s"
try DirDelete(fx, true)
DirCreate(fx "\logs")

; ---- helpers --------------------------------------------------------------
Put(path, text := "x") {
    SplitPath(path, , &dir)
    if !DirExist(dir)
        DirCreate(dir)
    f := FileOpen(path, "w", "UTF-8")
    f.Write(text)
    f.Close()
}
Body(path) {
    try return FileRead(path, "UTF-8")
    return "<missing>"
}
; Keys are overwritten, never the file deleted: whatever the tool wrote in an
; earlier section is still there for the privacy check at the end.
Settings(parent) {
    IniWrite(parent, ini, "SortFiles", "Parent")
    IniWrite(1, ini, "SortFiles", "OpenEach")
}
Lines(path) {
    n := 0
    try loop parse FileRead(path, "UTF-8"), "`n", "`r"
        if (Trim(A_LoopField) != "")
            n += 1
    return n
}
FileCount(dir) {
    n := 0
    loop files dir "\*", "FR"
        n += 1
    return n
}
WaitUntil(fn, ms := 10000, every := 100) {
    start := A_TickCount
    loop {
        try {
            if fn()
                return true
        }
        if (A_TickCount - start > ms)
            return false
        Sleep(every)
    }
}
; Start the tool on `files` with the seams in `env` (a Map); returns its PID.
; Every launch gets the "done" seam file.
Launch(files, env) {
    global kids
    if !env.Has("DONE")
        env["DONE"] := doneLog
    cmd := '"' A_AhkPath '" "' tool '"'
    for f in files
        cmd .= ' "' f '"'
    for k, v in env
        EnvSet("VOICEKIT_SORTFILES_" k, v)
    Run(cmd, , , &pid)
    for k, v in env
        EnvSet("VOICEKIT_SORTFILES_" k)
    kids.Push(pid)
    return pid
}
Win(title, pid, secs := 15) => WinWait(title " ahk_pid " pid, , secs)
Txt(win, nn) {
    try return ControlGetText(nn, "ahk_id " win)
    return "<none>"
}
SetTxt(win, nn, text) {
    try ControlSetText(text, nn, "ahk_id " win)
}
; The visible Button (or CheckBox) whose caption is exactly `cap`, else 0.
Btn(win, cap) {
    try {
        for h in WinGetControlsHwnd("ahk_id " win)
            try if (ControlGetClassNN(h) ~= "^Button\d+$" && ControlGetText(h) == cap && ControlGetVisible(h))
                return h
    }
    return 0
}
; Every visible Button caption of a window, in creation order.
Caps(win) {
    out := []
    try {
        for h in WinGetControlsHwnd("ahk_id " win)
            try if (ControlGetClassNN(h) ~= "^Button\d+$" && ControlGetVisible(h))
                out.Push(ControlGetText(h))
    }
    return out
}
Has(arr, v) {
    for x in arr
        if (x == v)
            return true
    return false
}
Join(arr) {
    s := ""
    for x in arr
        s .= (A_Index > 1 ? " | " : "") x
    return s
}
; A click as the window sees one: WM_COMMAND / BN_CLICKED, posted. The tool
; ignores a click while it is still finishing an action (and while one of its
; dialogs is up), and a filing click that comes within a moment of a new file
; appearing (a double-click), so wait until the window is enabled, then a
; beat longer than that moment.
; It also notes how many "done" lines the seam file has just before the click
; (lastDone): by then the action before has been over for that long beat, so
; its own "done" is in, and a later "done" belongs to this click's action.
Press(win, cap) {
    global lastDone
    h := Btn(win, cap)
    if !h
        return false
    WaitUntil(() => !(WinGetStyle("ahk_id " win) & 0x08000000), 5000)       ; WS_DISABLED
    Sleep(450)
    lastDone := DoneCount()
    PostMessage(0x111, DllCall("GetDlgCtrlID", "ptr", h, "int"), h, , "ahk_id " win)
    return true
}
; Two clicks on one button `gap` ms apart: a double-click, or a click that
; arrives just as the next file is put on screen.
PressTwice(win, cap, gap := 150) {
    global lastGap
    h := Btn(win, cap)
    if !h
        return false
    WaitUntil(() => !(WinGetStyle("ahk_id " win) & 0x08000000), 5000)
    Sleep(450)
    id := DllCall("GetDlgCtrlID", "ptr", h, "int")
    t1 := A_TickCount
    PostMessage(0x111, id, h, , "ahk_id " win)
    Sleep(gap)
    PostMessage(0x111, id, h, , "ahk_id " win)
    lastGap := A_TickCount - t1
    return true
}
; Clicks on one button, `gaps` ms apart (a burst: a triple-click, a bouncing
; mouse button), all posted to the SAME control.
PressBurst(win, cap, gaps*) {
    global lastGaps
    h := Btn(win, cap)
    if !h
        return false
    WaitUntil(() => !(WinGetStyle("ahk_id " win) & 0x08000000), 5000)
    Sleep(450)
    id := DllCall("GetDlgCtrlID", "ptr", h, "int")
    PostMessage(0x111, id, h, , "ahk_id " win)
    t := A_TickCount, lastGaps := ""
    for g in gaps {
        Sleep(g)
        PostMessage(0x111, id, h, , "ahk_id " win)
        lastGaps .= (lastGaps = "" ? "" : "/") (A_TickCount - t)
        t := A_TickCount
    }
    return true
}
; One click posted to the control `h` at once: no wait for the settle time.
PostClick(win, h) {
    try PostMessage(0x111, DllCall("GetDlgCtrlID", "ptr", h, "int"), h, , "ahk_id " win)
}
; The settle wait of Press without a click: the window is enabled and a new
; file or new folder buttons have been on screen longer than the tool's
; double-click rule.
Settle(win) {
    WaitUntil(() => !(WinGetStyle("ahk_id " win) & 0x08000000), 5000)
    Sleep(450)
}

; ---- the "done" seam ------------------------------------------------------
; The lines of the seam file (one fixed line per event, see the tool header).
DoneLines() {
    out := []
    try loop parse FileRead(doneLog, "UTF-8"), "`n", "`r"
        if (Trim(A_LoopField) != "")
            out.Push(Trim(A_LoopField))
    return out
}
; How many lines say `kind`.
DoneCount(kind := "done") {
    n := 0
    for l in DoneLines()
        if (l == kind)
            n += 1
    return n
}
; The last n lines, joined with " / " (for a check and for StallState).
DoneTail(n) {
    ls := DoneLines(), s := ""
    loop Min(n, ls.Length)
        s .= (s = "" ? "" : " / ") ls[ls.Length - Min(n, ls.Length) + A_Index]
    return s
}
; The last n lines in alphabetical order: two clicks handled close together
; may log in either order.
SortedTail(n) {
    ls := DoneLines(), s := ""
    loop Min(n, ls.Length)
        s .= (s = "" ? "" : "`n") ls[ls.Length - Min(n, ls.Length) + A_Index]
    return StrReplace(Sort(s), "`n", " / ")
}
; Press a button and wait until the action it started has ended (the next
; "done" line): for an action whose end the screen can't show.
PressDone(win, pid, cap, ms := 10000) {
    if !Press(win, cap)
        return false
    n0 := lastDone
    return AfterClick(win, pid, () => DoneCount() > n0, ms)
}
; How often `part` occurs in `s`.
Occurs(s, part) {
    StrReplace(s, part, , true, &n)
    return n
}
IsDefault(win, cap) {
    h := Btn(win, cap)
    return h && (ControlGetStyle(h) & 0xF) = 1          ; BS_DEFPUSHBUTTON
}
Enabled(win, cap) {
    h := 0
    try {
        for c in WinGetControlsHwnd("ahk_id " win)
            try if (ControlGetText(c) == cap && ControlGetVisible(c))
                h := c
    }
    return h ? ControlGetEnabled(h) : -1
}
LbCount(win) {
    try return SendMessage(0x18B, 0, 0, "ListBox1", "ahk_id " win)        ; LB_GETCOUNT
    return -1
}
LbSel(win) {
    try return SendMessage(0x188, 0, 0, "ListBox1", "ahk_id " win)        ; LB_GETCURSEL
    return -2
}
LbText(win, i) {
    try return ControlGetItems("ListBox1", "ahk_id " win)[i + 1]
    return ""
}
; The row whose text is exactly `text` (-1 when none), and picking it.
LbFind(win, text) {
    try return SendMessage(0x1A2, -1, StrPtr(text), "ListBox1", "ahk_id " win)     ; LB_FINDSTRINGEXACT
    return -2
}
LbPick(win, text) {
    try SendMessage(0x186, LbFind(win, text), 0, "ListBox1", "ahk_id " win)          ; LB_SETCURSEL
}
; A control's caption and class, "" when it is gone.
Cap(h) {
    try return ControlGetText(h)
    return ""
}
Cls(h) {
    try return ControlGetClassNN(h)
    return ""
}
Unique(arr) {
    m := Map(), m.CaseSense := false
    for c in arr {
        if m.Has(c)
            return false
        m[c] := 1
    }
    return true
}
Gone(pid, secs := 6) {
    ProcessWaitClose(pid, secs)
    return !ProcessExist(pid)
}
; What a child left in %TEMP%: phrases files, capture files, viewing copies.
TempLeft(pid) {
    s := ""
    for pat in ["\vk-sortrules-" pid "-*", "\vk-capture-" pid "-*"]
        loop files A_Temp pat
            s .= A_LoopFileName " "
    if DirExist(A_Temp "\vk-sortfiles-view-" pid)
        s .= "vk-sortfiles-view-" pid " "
    return s
}
Attr(path) {
    try return FileGetAttrib(path)
    return ""
}
View(pid, pos, name) => A_Temp "\vk-sortfiles-view-" pid "\" pos "\" name
FakeCmd(mode) => '"' A_AhkPath '" /ErrorStdOut "' fx '\fake-matcher.ahk" ' mode

; ---- when a click has no effect -------------------------------------------
; Section A's clicks are each followed by a wait for what the click should do.
; When that never happens, the first such moment is written down, so a failure
; that only shows up under load explains itself: the header, the status line,
; the "Looks like" line, whether the window is enabled and still answering,
; the buttons that are off, every window of the tool (hidden ones too: a dialog
; nobody can see still holds the window), whether the tool still runs its own
; handlers (the Find box re-fills the folder list without any action), whether
; it still runs an action (Open It is counted, never launched), the end of
; its error log, and the last lines of its "done" seam file (which says
; whether the click was dropped, and by which rule). Only fixed captions,
; fixed seam words and fixture names appear.
global stall := ""
AfterClick(win, pid, fn, ms := 10000) {
    global stall
    if WaitUntil(fn, ms)
        return true
    if (stall = "")
        stall := StallState(win, pid)
    return false
}
; The detail for a FAIL line: what it says, plus the moment above once known.
Why(detail := "") => detail (stall != "" ? "  || at the first click with no effect: " stall : "")
StallState(win, pid) {
    ; The tool's own word on the click, read before the probes below add
    ; lines of their own: the last lines of the seam file. "dropped busy",
    ; "dropped settle" or "dropped stale" = it ignored the click, and by which
    ; rule; a "done" with a sentence on the status line = an action ran and
    ; refused; no new line at all = the click was never handled.
    seam := DoneTail(5)
    seam := (seam = "") ? "no lines" : seam
    s := "header '" Txt(win, "Static1") "' | status '" Txt(win, "Static8") "' | looks '" Txt(win, "Static4") "'"
    try s .= " | window " ((WinGetStyle("ahk_id " win) & 0x08000000) ? "disabled" : "enabled")
    ok := DllCall("SendMessageTimeoutW", "ptr", win, "uint", 0, "ptr", 0, "ptr", 0, "uint", 2, "uint", 3000, "ptr*", &got := 0, "ptr")
    s .= ok ? ", answering" : ", NOT answering (3 s)"
    off := ""
    try {
        for h in WinGetControlsHwnd("ahk_id " win)
            try if (ControlGetClassNN(h) ~= "^Button\d+$" && ControlGetVisible(h) && !ControlGetEnabled(h))
                off .= (off = "" ? "" : ", ") ControlGetText(h)
    }
    s .= " | buttons off: " (off = "" ? "none" : off)
    wins := ""
    dhw := A_DetectHiddenWindows
    DetectHiddenWindows(true)
    try {
        for h in WinGetList("ahk_pid " pid)
            if (h != win && !(WinGetClass("ahk_id " h) ~= "^(AutoHotkey|IME|MSCTFIME UI)$"))      ; not its own message window or the input-method ones
                wins .= (wins = "" ? "" : ", ") "'" WinGetTitle("ahk_id " h) "'" (DllCall("IsWindowVisible", "ptr", h) ? "" : " (hidden)")
    }
    DetectHiddenWindows(dhw)
    s .= " | other windows: " (wins = "" ? "none" : wins)
    ; handlers: the Find box's Change event re-fills the folder list (hidden in
    ; button mode, filled all the same), with no action and no busy check
    n0 := LbCount(win)
    SetTxt(win, "Edit2", "zz no folder has this")
    ran := WaitUntil(() => LbCount(win) = 0, 2000)
    SetTxt(win, "Edit2", "")
    WaitUntil(() => LbCount(win) = n0, 2000)
    s .= " | handlers " (ran ? "run" : "do NOT run")
    ; actions: Open It goes through the same busy check as a folder button
    c0 := Lines(openLog)
    if (h := Btn(win, "Open It"))
        PostMessage(0x111, DllCall("GetDlgCtrlID", "ptr", h, "int"), h, , "ahk_id " win)
    s .= " | actions " (WaitUntil(() => Lines(openLog) > c0, 2000) ? "run (Open It counted)" : "do NOT run (Open It ignored)")
    t := ""
    try t := FileRead(fx "\logs\errors.log", "UTF-8")
    tail := ""
    if (t != "") {
        ls := StrSplit(Trim(t, "`r`n"), "`n", "`r")
        loop Min(3, ls.Length)
            tail .= (tail = "" ? "" : " / ") ls[ls.Length - Min(3, ls.Length) + A_Index]
    }
    return s " | error log: " (tail = "" ? "none" : tail) " | seam: " seam
}

; The fake PDF matcher: answers by mode, counts its calls (no names). "slow"
; takes 3 s, as a big PDF can; "slowbad" takes 3 s and then answers nothing
; the tool understands (a PDF whose words couldn't be read); "bad" answers
; that at once. It writes "seam"
; when it can see one of the tool's test seams: the tool removes them from
; its environment, so nothing it starts inherits them.
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . "FileAppend('call``n', '" fx "\fake.log', 'UTF-8')`n"
    . "for k in ['SETTINGS', 'RULES', 'OPEN', 'PDFCMD', 'PIPCMD', 'LOCKMS', 'DONE']`n"
    . "    if (EnvGet('VOICEKIT_SORTFILES_' k) != '')`n"
    . "        FileAppend('seam``n', '" fx "\fake.log', 'UTF-8')`n"
    . "mode := A_Args[1], pdf := A_Args[2]`n"
    . "if (mode = 'slow' || mode = 'slowbad')`n    Sleep(3000)`n"
    . "out := (mode = 'pypdf') ? 'NEEDS_PYPDF' : (mode = 'slowbad' || mode = 'bad') ? 'NOT AN ANSWER' : InStr(pdf, 'Receipt') ? 'PDF_MATCH_OK: 1' : 'PDF_MATCH_OK:'`n"
    . "FileAppend(out '``n', '*')`nExitApp(0)`n", fx "\fake-matcher.ahk", "UTF-8")

H := "When the name contains,Or the text inside contains,Move to folder,Rename to`r`n"

; ==== D. nothing usable on the command line =================================
Say("-- D: nothing selected  (at " Secs() ")")
pid := Launch([fx "\logs", fx "\no-such-file.pdf"], Map("SETTINGS", ini, "RULES", fx "\none.csv", "OPEN", openLog))
dlg := Win("Sort Files", pid)
Check("D: a dialog appears", dlg != 0)
if dlg {
    t := ""
    try t := WinGetText("ahk_id " dlg)
    Check("D: it says what to do", InStr(t, 'Select the files to sort in File Explorer first, then say "open sort files".'), t)
    Check("D: it is the plain dialog (no Name box, no folder list)", !InStr(t, "Name:") && Caps(dlg).Length = 1, Join(Caps(dlg)))
    Press(dlg, "OK")
}
Check("D: the tool ends after OK", Gone(pid))

; ==== A. the main run: 3 folders, 5 files ===================================
Say("-- A: three folders, five files  (at " Secs() ")")
pa := fx "\SortedA", inbox := fx "\inA"
for d in ["James", "Smith", "Zebra Holdings"]
    DirCreate(pa "\" d)
Put(pa "\Smith\Smith letter.pdf", "ORIGINAL")
fA := [inbox "\Smith letter.pdf", inbox "\James notes.txt", inbox "\Zebra Holdings W2.pdf", inbox "\Receipt.pdf", inbox "\Memo.docx"]
for i, f in fA
    Put(f, "NEW" i)
Put(fx "\rulesA.csv", H "w2; w-2,,W-2,{{tax_year}} W-2 {{file_name}}`r`n,Wage and Tax Statement,James,`r`n")
Settings(pa)
IniWrite("2024", ini, "SortFiles", "Inside")          ; as an older copy might have left it
pid := Launch(fA, Map("SETTINGS", ini, "RULES", fx "\rulesA.csv", "OPEN", openLog, "PDFCMD", FakeCmd("hits"), "LOCKMS", 300))
w := Win("Sort Files", pid)
Check("A: the window appears", w != 0)
if !w {
    TestEnd()
}
WaitUntil(() => Txt(w, "Static1") = "File 1 of 5")
Check("A: header", Txt(w, "Static1") = "File 1 of 5", Txt(w, "Static1"))
Check("A: the file's name", Txt(w, "Static2") == "Smith letter.pdf", Txt(w, "Static2"))
Check("A: the Name box holds the name without its type", Txt(w, "Edit1") == "Smith letter", Txt(w, "Edit1"))
Check("A: the Inside box starts empty (never carried over)", Txt(w, "Edit3") == "", Txt(w, "Edit3"))
IniDelete(ini, "SortFiles", "Inside")
cs := Caps(w)
Check("A: one button per folder, plus the rule's folder", Has(cs, "James") && Has(cs, "Smith") && Has(cs, "Zebra Holdings") && Has(cs, "W-2"), Join(cs))
Check("A: no rule for this file: no 'Looks like' line, no Default folder", Txt(w, "Static4") = "" && !IsDefault(w, "Smith"), Txt(w, "Static4"))
Check("A: Sort All Matches shows (a file matches by name)", Btn(w, "Sort All Matches") != 0)
Check("A: list mode is off (no Find box)", !ControlGetVisible("Edit2", "ahk_id " w))
Check("A: every visible caption is unique", Unique(cs), Join(cs))
WinGetPos(, , &ww, &wh, "ahk_id " w)
sc := A_ScreenDPI / 96
Check("A: the window fits a 1366 x 768 screen", wh / sc <= 690 && ww / sc <= 1366, Round(ww / sc) " x " Round(wh / sc))
Check("A: the first file was opened for a look (counted, not launched)", WaitUntil(() => Lines(openLog) = 1, 3000), Lines(openLog))
v1 := View(pid, 1, "Smith letter.pdf")
Check("A: ... as a read-only copy in %TEMP%", Body(v1) = "NEW1" && InStr(Attr(v1), "R"), v1)

Press(w, "Open It")
Check("A: Open It opens it again", AfterClick(w, pid, () => Lines(openLog) = 2, 3000), Why(Lines(openLog)))

; a name Windows can't use
SetTxt(w, "Edit1", "Smith:letter")
Press(w, "Smith")
Check("A: a bad name is refused in plain words", AfterClick(w, pid, () => InStr(Txt(w, "Static8"), 'it contains ":"')), Why(Txt(w, "Static8")))
Check("A: ... and the file stays", FileExist(fA[1]) && Txt(w, "Static1") = "File 1 of 5" && FileCount(pa) = 1)

; a bad "Inside that folder" value can't send it anywhere else
SetTxt(w, "Edit1", "Smith letter")
SetTxt(w, "Edit3", "..")
Press(w, "Smith")
Check("A: '..' in the Inside box is refused", AfterClick(w, pid, () => InStr(Txt(w, "Static8"), "only dots")), Why(Txt(w, "Static8")))
Check("A: ... and the file stays (Inside)", FileExist(fA[1]) && FileCount(pa) = 1)
SetTxt(w, "Edit3", "")

; a clash: numbered, nothing replaced; a double-click; a viewer holding the copy
viewLock := ""
try viewLock := FileOpen(v1, "r -d")                   ; as a PDF viewer holds what it shows
L0 := DoneLines().Length
PressTwice(w, "Smith", 150)
Check("A: Smith files it and moves on", AfterClick(w, pid, () => Txt(w, "Static1") = "File 2 of 5"), Why(Txt(w, "Static1")))
; Both clicks have been handled once the seam has a line for each: the
; filing ("done") and the second half of the double-click ("dropped ...").
Check("A: the double-click's second half was handled (and ignored)", AfterClick(w, pid, () => DoneLines().Length >= L0 + 2)
    && InStr(DoneTail(2), "done") && InStr(DoneTail(2), "dropped "), Why(DoneTail(2)))
Check("A: ... without a word: no 'Still working' on the status line", !InStr(Txt(w, "Static8"), "Still working"), Txt(w, "Static8"))
try viewLock.Close()
Check("A: the clash got a number", Body(pa "\Smith\Smith letter (2).pdf") = "NEW1")
Check("A: the file already there is untouched", Body(pa "\Smith\Smith letter.pdf") = "ORIGINAL")
Check("A: a double-click filed exactly one file; the next one is still waiting", !FileExist(fA[1]) && FileCount(pa) = 2
    && Body(fA[2]) = "NEW2" && Txt(w, "Static1") = "File 2 of 5", FileCount(pa) " / " Txt(w, "Static1"))
Check("A: the viewer holding its copy didn't make it busy", !WinExist("File Is Busy ahk_pid " pid))
Check("A: the status line says so", InStr(Txt(w, "Static8"), "Moved to Smith.") && InStr(Txt(w, "Static8"), "a number was added"), Txt(w, "Static8"))
Check("A: the next file was opened for a look", WaitUntil(() => Lines(openLog) = 3, 3000), Lines(openLog))

; rename (typed with its type), and the Inside box
SetTxt(w, "Edit1", "James notes final.txt")
SetTxt(w, "Edit3", "2025")
Press(w, "James")
Check("A: James files it", AfterClick(w, pid, () => Txt(w, "Static1") = "File 3 of 5"), Why(Txt(w, "Static1")))
Check("A: renamed, type kept once, inside 2025", Body(pa "\James\2025\James notes final.txt") = "NEW2" && !FileExist(pa "\James\2025\James notes final.txt.txt"))
Check("A: status 'Renamed and moved to'", InStr(Txt(w, "Static8"), "Renamed and moved to James\2025."), Txt(w, "Static8"))
Check("A: the Inside box is not saved", IniRead(ini, "SortFiles", "Inside", "?") = "?")

; a rule: Looks like (with the Inside box shown), Default button, name filled in
Check("A: 'Looks like' names the rule's folder, Inside included", Txt(w, "Static4") == "Looks like: W-2\2025  (rule 2)", Txt(w, "Static4"))
Check("A: the rule's folder button is the Default", WaitUntil(() => IsDefault(w, "W-2"), 3000) && !IsDefault(w, "Smith") && !IsDefault(w, "James"))
Check("A: the name comes from Rename to ({{tax_year}})", Txt(w, "Edit1") == taxYear " W-2 Zebra Holdings W2", Txt(w, "Edit1"))
SetTxt(w, "Edit3", "")
Check("A: emptying the Inside box updates 'Looks like'", WaitUntil(() => Txt(w, "Static4") == "Looks like: W-2  (rule 2)", 3000), Txt(w, "Static4"))

; Undo twice, then once too often
Press(w, "Undo")
Check("A: Undo shows the last filed file again", AfterClick(w, pid, () => Txt(w, "Static1") = "File 2 of 5"), Why(Txt(w, "Static1")))
Check("A: ... put back under its old name", Body(fA[2]) = "NEW2" && !FileExist(pa "\James\2025\James notes final.txt"))
Check("A: status 'Put back.'", InStr(Txt(w, "Static8"), "Put back."), Txt(w, "Static8"))
Press(w, "Undo")
Check("A: Undo again goes one further back", AfterClick(w, pid, () => Txt(w, "Static1") = "File 1 of 5"), Why(Txt(w, "Static1")))
Check("A: ... the numbered copy is back as it was", Body(fA[1]) = "NEW1" && !FileExist(pa "\Smith\Smith letter (2).pdf") && Body(pa "\Smith\Smith letter.pdf") = "ORIGINAL")
Press(w, "Undo")
Check("A: a third Undo has nothing to put back", AfterClick(w, pid, () => InStr(Txt(w, "Static8"), "nothing to put back")), Why(Txt(w, "Static8")))

; Skip twice
Press(w, "Skip")
Check("A: Skip moves on", AfterClick(w, pid, () => Txt(w, "Static1") = "File 2 of 5"), Why(Txt(w, "Static1")))
Press(w, "Skip")
Check("A: Skip again", AfterClick(w, pid, () => Txt(w, "Static1") = "File 3 of 5"), Why(Txt(w, "Static1")))
Check("A: skipped files stay where they are", FileExist(fA[1]) && FileExist(fA[2]))

; Sort All Matches: asks first; the file matched by words inside is left; a busy file is counted
lock := FileOpen(fA[3], "r -d")
Press(w, "Sort All Matches")
n0 := lastDone
dlg := Win("Sort By Rule", pid, 10)
Check("A: Sort All Matches asks first", dlg != 0)
if dlg {
    Check("A: ... how many, and where (only the name match)", InStr(WinGetText("ahk_id " dlg), "Sort 1 file by rule?")
        && Txt(dlg, "Edit1") == "W-2:  1", Txt(dlg, "Edit1"))
    Check("A: ... and that a match by words inside is left", InStr(WinGetText("ahk_id " dlg), "only by words inside a PDF"))
    Press(dlg, "Sort Them")
}
Check("A: Sort All Matches reports", AfterClick(w, pid, () => InStr(Txt(w, "Static8"), "Sorted ")), Why(Txt(w, "Static8")))
; The same file is shown again, so neither the header nor the status line
; (set before the file is shown) proves the action has ended: the seam does.
Check("A: ... and has ended (the window takes clicks again)", AfterClick(w, pid, () => DoneCount() > n0), Why(DoneTail(3)))
Check("A: ... its result line", InStr(Txt(w, "Static8"), "Sorted 0 by rule. 3 left for you. 1 was open in another program."), Txt(w, "Static8"))
Check("A: the busy file was left", Body(fA[3]) = "NEW3")
Check("A: the PDF matched only by words inside was not filed", Body(fA[4]) = "NEW4")
lock.Close()
Check("A: the busy file is on screen again with its rule", WaitUntil(() => Txt(w, "Static1") = "File 3 of 5") && WaitUntil(() => IsDefault(w, "W-2"), 3000), Txt(w, "Static1"))
Press(w, "W-2")
Check("A: the rule's button files and renames it", AfterClick(w, pid, () => Body(pa "\W-2\" taxYear " W-2 Zebra Holdings W2.pdf") = "NEW3"), Why())
Check("A: the text rule picked James for the next PDF", AfterClick(w, pid, () => Txt(w, "Static1") = "File 4 of 5")
    && Txt(w, "Static4") == "Looks like: James  (rule 3)" && WaitUntil(() => IsDefault(w, "James"), 3000), Why(Txt(w, "Static4")))
Press(w, "James")
Check("A: the PDF files", AfterClick(w, pid, () => Txt(w, "Static1") = "File 5 of 5") && Body(pa "\James\Receipt.pdf") = "NEW4", Why(Txt(w, "Static1")))
Sleep(400)
Check("A: no Default button left over from the last file's rule", Txt(w, "Static4") = "" && !IsDefault(w, "James") && !IsDefault(w, "W-2"), Why())

; a locked file gets the retry dialog
lock := FileOpen(fA[5], "r -d")
Press(w, "Zebra Holdings")
dlg := Win("File Is Busy", pid, 10)
if !dlg
    AfterClick(w, pid, () => false, 0)
Check("A: a locked file gets the File Is Busy dialog", dlg != 0, Why())
Check("A: ... with Try Again and Skip", dlg && Btn(dlg, "Try Again") && Btn(dlg, "Skip") && FileExist(fA[5]), Why())
lock.Close()
if dlg
    Press(dlg, "Try Again")
Check("A: Try Again files it", AfterClick(w, pid, () => Body(pa "\Zebra Holdings\Memo.docx") = "NEW5"), Why())
Check("A: the summary line", AfterClick(w, pid, () => Txt(w, "Static1") == "All done " EM " 3 moved, 2 skipped."), Why(Txt(w, "Static1")))
Check("A: only Undo and Close stay usable", Enabled(w, "Undo") = 1 && Enabled(w, "Close") = 1
    && Enabled(w, "Skip") = 0 && Enabled(w, "New Folder...") = 0 && Enabled(w, "Open It") = 0
    && Enabled(w, "Smith") = 0 && Enabled(w, "Edit Rules") = 0 && Enabled(w, "Change Folder...") = 0
    && !ControlGetEnabled("Edit1", "ahk_id " w))
filedBeforeClose := FileCount(pa)
Check("A: nothing else ended up in the folders", filedBeforeClose = 4, Why(filedBeforeClose))
Press(w, "Close")
Check("A: Close ends the tool", Gone(pid), Why(Txt(w, "Static8")))
; A click that did nothing may only have been held up: it is then acted on
; late, once whatever held the window lets go.
if (stall != "")
    Say("NOTE  A: files in the folders before Close: " filedBeforeClose ", once the tool had ended: " FileCount(pa))
Check("A: the Inside box was never written to the settings", IniRead(ini, "SortFiles", "Inside", "?") = "?")
Check("A: Close removed the viewing copies", !DirExist(A_Temp "\vk-sortfiles-view-" pid))

; ==== B. a subfolder called Skip, New Folder, rule problems, no Python ======
Say("-- B: Skip folder, New Folder, rules, no Python  (at " Secs() ")")
pb := fx "\SortedB", inB := fx "\inB"
for d in ["Skip", "Smith"]
    DirCreate(pb "\" d)
fB := [inB "\Smith 1099.pdf", inB "\James 1099.pdf", inB "\Memo.txt"]
for i, f in fB
    Put(f, "B" i)
Put(fx "\rulesB.csv", H "1099,,Smith,`r`n,Interest Income,James,`r`n,,Zebra,`r`n")
Settings(pb)
pipLog := fx "\pip.log"
pid := Launch(fB, Map("SETTINGS", ini, "RULES", fx "\rulesB.csv", "OPEN", openLog
    , "PDFCMD", "vk-no-such-python-" myPid, "PIPCMD", 'echo pip>>"' pipLog '"', "LOCKMS", 300))
w := Win("Sort Files", pid)
dlg := Win("Rule Problems", pid, 10)
Check("B: Rule Problems appears on load", dlg != 0)
if dlg {
    Check("B: ... naming the row in plain words", InStr(Txt(dlg, "Edit1"), 'Row 4: "When the name contains" and "Or the text inside contains" are both empty.'), Txt(dlg, "Edit1"))
    Check("B: ... and no cell text", !InStr(Txt(dlg, "Edit1"), "Zebra"))
    Press(dlg, "OK")
    WinWaitClose("ahk_id " dlg, , 5)
}
cs := Caps(w)
Check("B: a folder named Skip gets 'Skip (folder)'", Has(cs, "Skip (folder)") && Has(cs, "Skip") && Has(cs, "Smith"), Join(cs))
Check("B: the rules line counts rules and problems", InStr(Txt(w, "Static10"), "2 rules in use.") && InStr(Txt(w, "Static10"), "1 row has a problem."), Txt(w, "Static10"))
Check("B: no Python: the off line and Set It Up", WaitUntil(() => ControlGetVisible("Static11", "ahk_id " w)) && Btn(w, "Set It Up")
    && Txt(w, "Static11") == "Rules on words inside a PDF are off " EM " they need Python.", Txt(w, "Static11"))
Check("B: name rules still work", Txt(w, "Static4") == "Looks like: Smith  (rule 2)" && WaitUntil(() => IsDefault(w, "Smith"), 3000), Txt(w, "Static4"))

Press(w, "Set It Up")
dlg := Win("One-Time Setup", pid, 10)
Check("B: Set It Up makes the install offer", dlg != 0)
if dlg
    Press(dlg, "Install")
Check("B: the install command ran once (the fake)", WaitUntil(() => Lines(pipLog) = 1), Lines(pipLog))
Check("B: still no Python: it stays off and says so", WaitUntil(() => InStr(Txt(w, "Static8"), "stay off")) && Btn(w, "Set It Up"), Txt(w, "Static8"))

Press(w, "Skip (folder)")
Check("B: 'Skip (folder)' files into the folder Skip", WaitUntil(() => Txt(w, "Static1") = "File 2 of 3") && Body(pb "\Skip\Smith 1099.pdf") = "B1", Txt(w, "Static1"))
Check("B: status 'Moved to Skip.'", InStr(Txt(w, "Static8"), "Moved to Skip."), Txt(w, "Static8"))

n0 := Lines(openLog)
Press(w, "Edit Rules")
Check("B: Edit Rules opens the sheet (counted)", WaitUntil(() => Lines(openLog) = n0 + 1) && InStr(Txt(w, "Static8"), "Opened the rules sheet."), Txt(w, "Static8"))
Put(fx "\rulesB.csv", H "1099,,Smith,`r`n,Interest Income,James,`r`n")
Press(w, "Reload Rules")
n0 := lastDone
Check("B: Reload Rules re-reads it", WaitUntil(() => InStr(Txt(w, "Static8"), "Rules reloaded " EM " 2 rules in use.")), Txt(w, "Static8"))
; The sentence comes before the same file is shown again (and before a Rule
; Problems dialog would open): the action has ended only at its "done".
Check("B: ... and has ended", WaitUntil(() => DoneCount() > n0), DoneTail(3))
Check("B: ... no problems this time", !WinExist("Rule Problems ahk_pid " pid) && Txt(w, "Static10") == "2 rules in use.", Txt(w, "Static10"))

Press(w, "New Folder...")
dlg := Win("New Folder", pid, 10)
Check("B: New Folder... asks for a name", dlg != 0)
if dlg {
    SetTxt(dlg, "Edit1", "Zebra Holdings")
    Press(dlg, "Make It and Move")
}
Check("B: the new folder is made and the file filed in it", WaitUntil(() => Body(pb "\Zebra Holdings\James 1099.pdf") = "B2"))
Check("B: ... and it has a button now", WaitUntil(() => Btn(w, "Zebra Holdings") != 0 && Txt(w, "Static1") = "File 3 of 3"),
    Txt(w, "Static1") " / " Join(Caps(w)))           ; the button comes before the header, which is set last

lock := FileOpen(fB[3], "r -d")
Press(w, "Smith")
dlg := Win("File Is Busy", pid, 10)
Check("B: a locked file gets the dialog", dlg != 0)
if dlg
    Press(dlg, "Skip")
Check("B: Skip in the dialog leaves it and counts it", WaitUntil(() => Txt(w, "Static1") == "All done " EM " 2 moved, 1 skipped."), Txt(w, "Static1"))
lock.Close()
Check("B: ... the file is where it was", Body(fB[3]) = "B3" && !FileExist(pb "\Smith\Memo.txt"))
Press(w, "Close")
Check("B: Close ends the tool", Gone(pid))

; ==== C. 30 folders: the Find box and the list; needs pypdf ================
Say("-- C: 30 folders  (at " Secs() ")")
pc := fx "\SortedC", inC := fx "\inC"
loop 30
    DirCreate(pc "\Client " Format("{:02}", A_Index))
fC := [inC "\Client 07 return.pdf", inC "\Other.txt"]
for i, f in fC
    Put(f, "C" i)
Put(fx "\rulesC.csv", H "client 07,,Client 07,`r`n,Wage and Tax Statement,Client 11,`r`n")
Settings(pc)
pipLogC := fx "\pipC.log"
pid := Launch(fC, Map("SETTINGS", ini, "RULES", fx "\rulesC.csv", "OPEN", openLog
    , "PDFCMD", FakeCmd("pypdf"), "PIPCMD", 'echo pip>>"' pipLogC '"'))
w := Win("Sort Files", pid)
dlg := Win("One-Time Setup", pid, 10)
Check("C: 'needs pypdf' makes the one-time offer", dlg != 0)
if dlg
    Press(dlg, "Not Now")
Check("C: Not Now turns PDF rules off", WaitUntil(() => ControlGetVisible("Static11", "ahk_id " w)))
Check("C: ... and runs no install", !FileExist(pipLogC))
Check("C: more than 24 folders: Find box, list and Move Here", ControlGetVisible("Edit2", "ahk_id " w) && ControlGetVisible("ListBox1", "ahk_id " w) && Btn(w, "Move Here"))
Check("C: no folder buttons", !Btn(w, "Client 07") && !Btn(w, "Client 01"))
Check("C: the list holds every folder", LbCount(w) = 30, LbCount(w))
WaitUntil(() => Txt(w, "Static1") = "File 1 of 2")
Check("C: the rule's row is selected", LbText(w, LbSel(w)) == "Client 07" && Txt(w, "Static4") == "Looks like: Client 07  (rule 2)", LbText(w, LbSel(w)))
Check("C: ... and Move Here is the Default (Enter files it there)", WaitUntil(() => IsDefault(w, "Move Here"), 3000))
SetTxt(w, "Edit2", "client 2")
Check("C: the Find box filters (contains, case ignored)", WaitUntil(() => LbCount(w) = 10), LbCount(w))
idx := SendMessage(0x1A2, -1, StrPtr("Client 21"), "ListBox1", "ahk_id " w)       ; LB_FINDSTRINGEXACT
SendMessage(0x186, idx, 0, "ListBox1", "ahk_id " w)                                ; LB_SETCURSEL
Press(w, "Move Here")
Check("C: Move Here files into the selected row", WaitUntil(() => Body(pc "\Client 21\Client 07 return.pdf") = "C1"), "sel=" idx "/" LbSel(w) " n=" LbCount(w) " " Txt(w, "Static1") " | " Txt(w, "Static8"))
Check("C: next file, whole list again", WaitUntil(() => Txt(w, "Static1") = "File 2 of 2") && Txt(w, "Edit2") = "" && LbCount(w) = 30, Txt(w, "Static1") " / " LbCount(w))
Sleep(400)
Check("C: no rule and nothing picked: Move Here is not the Default", LbSel(w) = -1 && !IsDefault(w, "Move Here"), LbSel(w))
SetTxt(w, "Edit1", "Memo Zebra 2025")
Press(w, "Move Here")
Check("C: Move Here with nothing picked asks for a pick", WaitUntil(() => InStr(Txt(w, "Static8"), "Pick a folder in the list first.")), Txt(w, "Static8"))
Check("C: ... and nothing moved", Body(fC[2]) = "C2" && !FileExist(pc "\Client 01\Memo Zebra 2025.txt") && Txt(w, "Static1") = "File 2 of 2")
SetTxt(w, "Edit2", "CLIENT 3")
Check("C: the Find box ignores case", WaitUntil(() => LbCount(w) = 1), LbCount(w))
Check("C: one row left: Move Here is the Default", WaitUntil(() => IsDefault(w, "Move Here"), 3000))
Press(w, "Move Here")
Check("C: Move Here with one row left files there", WaitUntil(() => Body(pc "\Client 30\Memo Zebra 2025.txt") = "C2"))
Check("C: summary", WaitUntil(() => Txt(w, "Static1") == "All done " EM " 2 moved, 0 skipped."), Txt(w, "Static1"))
Press(w, "Close")
Check("C: Close ends the tool", Gone(pid))

; ==== E. Edit Rules makes the starter sheet ================================
Say("-- E: the starter sheet  (at " Secs() ")")
inE := fx "\inE"
Put(inE "\Memo.txt", "E1")
rulesE := fx "\rulesE\SortFiles.rules.csv"
Settings(pb)
pid := Launch([inE "\Memo.txt"], Map("SETTINGS", ini, "RULES", rulesE, "OPEN", openLog))
w := Win("Sort Files", pid)
Check("E: no sheet: 'No rules yet.'", WaitUntil(() => Txt(w, "Static10") == "No rules yet."), Txt(w, "Static10"))
; The rules line is there before the first file has been put on screen (and
; opened for a look); a click before the header is ignored as too early.
Check("E: the first file is on screen", WaitUntil(() => Txt(w, "Static1") = "File 1 of 1"), Txt(w, "Static1"))
n0 := Lines(openLog)
Press(w, "Edit Rules")
Check("E: Edit Rules makes the sheet and opens it", WaitUntil(() => FileExist(rulesE) && Lines(openLog) = n0 + 1))
Check("E: ... header first, examples commented out", SubStr(Body(rulesE), 1, 22) == "When the name contains")
Check("E: ... and says so", InStr(Txt(w, "Static8"), "Made a new rules sheet"), Txt(w, "Static8"))
Press(w, "Close")
Check("E: Close ends the tool", Gone(pid))

; ==== F. Sort All Matches: Cancel, a typed name, skipped files, unread PDFs =
Say("-- F: Sort All Matches  (at " Secs() ")")
pf := fx "\SortedF", inF := fx "\inF"
DirCreate(pf "\W-2")
fF := [inF "\Skipped W2.txt", inF "\Typed W2.txt", inF "\Alpha W2.txt", inF "\Beta W2.txt", inF "\Gamma W2.pdf", inF "\Delta.txt"]
for i, f in fF
    Put(f, "F" i)
; Row 2 is a rule on words inside, so a PDF whose words can't be read (no
; Python here) can't be trusted to row 3's name rule.
Put(fx "\rulesF.csv", H ",Wage and Tax Statement,James,`r`nw2,,W-2,{{tax_year}} W-2 {{file_name}}`r`n")
Settings(pf)
pid := Launch(fF, Map("SETTINGS", ini, "RULES", fx "\rulesF.csv", "OPEN", openLog, "PDFCMD", "vk-no-such-python-" myPid, "LOCKMS", 300))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") = "File 1 of 6")
Press(w, "Skip")
Check("F: skipped the first", WaitUntil(() => Txt(w, "Static1") = "File 2 of 6"), Txt(w, "Static1"))
SetTxt(w, "Edit1", "Typed Final")
lock := FileOpen(fF[4], "r -d")
Press(w, "Sort All Matches")
dlg := Win("Sort By Rule", pid, 10)
Check("F: the question counts the name matches still to do (not the skipped one, not the unread PDF)",
    dlg && InStr(WinGetText("ahk_id " dlg), "Sort 3 files by rule?") && Txt(dlg, "Edit1") == "W-2:  3", dlg ? Txt(dlg, "Edit1") : "")
if dlg
    Press(dlg, "Cancel")
Check("F: Cancel sorts nothing", WaitUntil(() => InStr(Txt(w, "Static8"), "Nothing was sorted.")) && FileCount(pf) = 0, Txt(w, "Static8"))
Press(w, "Sort All Matches")
dlg := Win("Sort By Rule", pid, 10)
if dlg
    Press(dlg, "Sort Them")
Check("F: the result line", WaitUntil(() => InStr(Txt(w, "Static8"), "Sorted 2 by rule. 3 left for you. 1 was open in another program.")), Txt(w, "Static8"))
lock.Close()
Check("F: the file on screen went under the name typed for it", Body(pf "\W-2\Typed Final.txt") = "F2")
Check("F: another went under the rule's name", Body(pf "\W-2\" taxYear " W-2 Alpha W2.txt") = "F3")
Check("F: the skipped file was left alone", Body(fF[1]) = "F1")
Check("F: the busy file was left", Body(fF[4]) = "F4")
Check("F: the PDF whose words couldn't be read was left (a rule on words comes first)", Body(fF[5]) = "F5")
Check("F: nothing else moved", FileCount(pf) = 2, FileCount(pf))
Press(w, "Close")
Check("F: Close ends the tool", Gone(pid))

; ==== G. start-up, Close during a read, a second launch =====================
Say("-- G: start-up and Close  (at " Secs() ")")
pg := fx "\SortedG", inG := fx "\inG"
for d in ["James", "Smith"]
    DirCreate(pg "\" d)
fG := [inG "\Alpha Smith.pdf", inG "\Beta James.pdf", inG "\Gamma.txt"]
for i, f in fG
    Put(f, "G" i)
Put(fx "\rulesG.csv", H ",Zebra phrase,James,`r`n")
Settings(pg)
n0 := DoneCount(), b0 := DoneCount("dropped busy")
pid := Launch(fG, Map("SETTINGS", ini, "RULES", fx "\rulesG.csv", "OPEN", openLog, "PDFCMD", FakeCmd("slow")))
w := Win("Sort Files", pid)
Check("G: the first PDF is being read", WaitUntil(() => InStr(Txt(w, "Static8"), "Reading the words inside the PDF" ELL), 5000), Txt(w, "Static8"))
PostMessage(0x111, DllCall("GetDlgCtrlID", "ptr", Btn(w, "Skip"), "int"), Btn(w, "Skip"), , "ahk_id " w)
Check("G: the first file is shown once read", WaitUntil(() => Txt(w, "Static1") = "File 1 of 3"), Txt(w, "Static1"))
Check("G: the start-up action has ended", WaitUntil(() => DoneCount() > n0), DoneTail(3))
Check("G: ... the Skip was dropped because it was still working", DoneCount("dropped busy") = b0 + 1, DoneTail(3))
Check("G: ... and the notice went with the read", !InStr(Txt(w, "Static8"), "Still working"), Txt(w, "Static8"))
Check("G: a Skip clicked during the read was ignored: name, Name box and header all belong to file 1",
    Txt(w, "Static1") = "File 1 of 3" && Txt(w, "Static2") == "Alpha Smith.pdf" && Txt(w, "Edit1") == "Alpha Smith",
    Txt(w, "Static1") " / " Txt(w, "Static2") " / " Txt(w, "Edit1"))

pid2 := Launch([fG[3]], Map("SETTINGS", ini, "RULES", fx "\rulesG.csv", "OPEN", openLog))
dlg := Win("Sort Files", pid2, 10)
t := ""
try t := WinGetText("ahk_id " dlg)
Check("G: a second launch says the window is already open", dlg && InStr(t, "Sort Files is already open"), t)
Check("G: ... and leaves the open window alone", ProcessExist(pid) && WinExist("ahk_id " w))
if dlg
    Press(dlg, "OK")
Check("G: ... and ends after OK", Gone(pid2))

; A double-click on Skip: the second half lands while the next PDF is read,
; and is ignored without a word (it is not a click the user made after looking).
s0 := DoneCount("dropped settle")
PressTwice(w, "Skip", 150)
Check("G: the next PDF is being read", WaitUntil(() => InStr(Txt(w, "Static8"), "Reading the words inside the PDF" ELL), 5000), Txt(w, "Static8"))
Check("G: ... the second half of the double-click was ignored without a word", WaitUntil(() => DoneCount("dropped settle") = s0 + 1, 3000)
    && !InStr(Txt(w, "Static8"), "Still working") && Txt(w, "Static2") == "Beta James.pdf", DoneTail(2) " | " Txt(w, "Static8"))
; A click on a button that shows no folder (Button5 is the third folder
; position; there are two folders) while it is still working is a click
; ignored because it is busy, and is told like any other.
Sleep(450)          ; later than a double-click of the click before
b0 := DoneCount("dropped busy")
try PostClick(w, ControlGetHwnd("Button5", "ahk_id " w))
Check("G: a click on a button with no folder during the read: 'Still working' on the status line", WaitUntil(() => DoneCount("dropped busy") = b0 + 1
    && SubStr(Txt(w, "Static8"), -StrLen(NOTICE)) == NOTICE, 2000), DoneTail(2) " | " Txt(w, "Static8"))
Press(w, "Close")
Check("G: Close during a read waits for it", ProcessExist(pid) && WaitUntil(() => InStr(Txt(w, "Static8"), "Closing as soon as this is done"), 2000), Txt(w, "Static8"))
Check("G: ... and says only that (the notice is gone)", Txt(w, "Static8") == "Closing as soon as this is done" ELL, Txt(w, "Static8"))
b0 := DoneCount("dropped busy")
PostClick(w, Btn(w, "Open It"))
Check("G: ... a click after Close adds no notice", WaitUntil(() => DoneCount("dropped busy") = b0 + 1, 2000)
    && !WaitUntil(() => Txt(w, "Static8") != "Closing as soon as this is done" ELL, 300, 20), DoneTail(2) " | " Txt(w, "Static8"))
Check("G: ... then ends", Gone(pid, 12))
Sleep(300)
Check("G: nothing it made is left in %TEMP% (phrases, capture output, viewing copies)", TempLeft(pid) = "", TempLeft(pid))
Check("G: nothing was filed", FileCount(pg) = 0 && Body(fG[1]) = "G1" && Body(fG[2]) = "G2")

; ==== H. what may be opened, missing files and folders =====================
Say("-- H: opening, missing files and folders  (at " Secs() ")")
ph := fx "\SortedH", inH := fx "\inH"
for d in ["James", "Smith"]
    DirCreate(ph "\" d)
Put(inH "\Setup.bat", "@echo H1")
Put(inH "\Archive.zip", "H2")
Put(inH "\one\Note Smith.txt", "H3")
Put(inH "\Gone.txt", "H4")
Put(inH "\two\Last.txt", "H5")
fH := [inH "\Setup.bat", inH "\Archive.zip", inH "\one\Note Smith.txt", inH "\one\.\note smith.TXT", inH "\Gone.txt", inH "\two\Last.txt"]
Settings(ph)
n0 := Lines(openLog)
pid := Launch(fH, Map("SETTINGS", ini, "RULES", fx "\none.csv", "OPEN", openLog, "LOCKMS", 300))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") != "")
FileDelete(inH "\Gone.txt")                            ; gone before its turn
Check("H: the same file given twice counts once", Txt(w, "Static1") = "File 1 of 5", Txt(w, "Static1"))
Check("H: a .bat is not opened by itself, and says why", Lines(openLog) = n0 && InStr(Txt(w, "Static8"), "could run a program")
    && !FileExist(View(pid, 1, "Setup.bat")), Txt(w, "Static8"))
Press(w, "Open It")
Check("H: ... nor by Open It", WaitUntil(() => InStr(Txt(w, "Static8"), "Not opened " EM " this kind of file could run a program."), 3000)
    && Lines(openLog) = n0, Txt(w, "Static8"))
Press(w, "Skip")
Check("H: a .zip is not opened by itself", WaitUntil(() => Txt(w, "Static1") = "File 2 of 5") && InStr(Txt(w, "Static8"), "click Open It")
    && Lines(openLog) = n0, Txt(w, "Static8"))
Press(w, "Open It")
Check("H: ... but Open It opens it", WaitUntil(() => Lines(openLog) = n0 + 1, 3000), Lines(openLog))
Press(w, "Skip")
Check("H: a .txt is opened by itself", WaitUntil(() => Txt(w, "Static1") = "File 3 of 5") && WaitUntil(() => Lines(openLog) = n0 + 2, 3000), Lines(openLog))

DirMove(ph "\James", ph "\James Family")
Press(w, "James")
Check("H: a folder renamed after the window opened is not made again", WaitUntil(() => InStr(Txt(w, "Static8"), "That folder isn't there any more"))
    && !DirExist(ph "\James") && Body(fH[3]) = "H3", Txt(w, "Static8"))
Check("H: ... and the buttons are up to date", WaitUntil(() => Btn(w, "James Family") != 0, 3000) && !Btn(w, "James"), Join(Caps(w)))
DirMove(ph, ph "-moved")
Press(w, "Smith")
Check("H: a folder for sorted files that has gone is not made again", WaitUntil(() => InStr(Txt(w, "Static8"), "The folder for sorted files isn't there any more " EM " pick it again with Change Folder."))
    && !DirExist(ph) && Body(fH[3]) = "H3", Txt(w, "Static8"))
DirMove(ph "-moved", ph)
Press(w, "Smith")
Check("H: once it is back, Smith files it", WaitUntil(() => Txt(w, "Static1") = "File 4 of 5") && Body(ph "\Smith\Note Smith.txt") = "H3", Txt(w, "Static1"))
DirMove(inH "\one", inH "\one-moved")
Press(w, "Undo")
; The file is back before the window has finished showing it (the header is
; blank while it is being put on screen), so the wait covers both.
Check("H: Undo makes the folder it came from again and puts it back there",
    WaitUntil(() => Body(fH[3]) = "H3" && Txt(w, "Static1") = "File 3 of 5") && !FileExist(ph "\Smith\Note Smith.txt"),
    Txt(w, "Static1") " / " Txt(w, "Static8"))
Press(w, "Skip")
Check("H: on to the file that has gone", WaitUntil(() => Txt(w, "Static1") = "File 4 of 5"), Txt(w, "Static1"))
Press(w, "Smith")
Check("H: a file gone before its turn is said in plain words", WaitUntil(() => InStr(Txt(w, "Static8"), "That file isn't there any more " EM " it may have been moved or renamed.")), Txt(w, "Static8"))
Press(w, "Skip")
WaitUntil(() => Txt(w, "Static1") = "File 5 of 5")
Press(w, "Smith")
Check("H: the last file is filed", WaitUntil(() => InStr(Txt(w, "Static1"), "All done")) && Body(ph "\Smith\Last.txt") = "H5", Txt(w, "Static1"))
DirDelete(inH "\two")
Put(inH "\two", "a file where the folder was")
Press(w, "Undo")
Check("H: Undo that can't make the folder again says so (not 'open in another program')",
    WaitUntil(() => InStr(Txt(w, "Static8"), "The folder it came from couldn't be made again, so it wasn't put back."))
    && Body(ph "\Smith\Last.txt") = "H5", Txt(w, "Static8"))
Press(w, "Close")
Check("H: Close ends the tool", Gone(pid))

; ==== I. folder names too long for a button =================================
Say("-- I: long folder names  (at " Secs() ")")
pi := fx "\SortedI", inboxI := fx "\inI"      ; not "inI": that is the variable ini
longA := "Zebra Holdings Family Limited Partnership 2024", longB := "Zebra Holdings Family Limited Partnership 2025"
; "{{date}}" is a legal folder name, but the folder check would fill it in and
; file into a folder named after today, so it gets no row.
for d in [longA, longB, "{{date}}"]
    DirCreate(pi "\" d)
Put(inboxI "\Memo.txt", "I1")
Settings(pi)
pid := Launch([inboxI "\Memo.txt"], Map("SETTINGS", ini, "RULES", fx "\none.csv", "OPEN", openLog))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") = "File 1 of 1")
Check("I: two folders whose names don't fit a button: the list, with whole names (and no row for a folder named {{date}})", ControlGetVisible("ListBox1", "ahk_id " w)
    && LbCount(w) = 2 && LbText(w, 0) == longA && LbText(w, 1) == longB && !Btn(w, longA), LbCount(w))
Press(w, "Close")
Check("I: Close ends the tool", Gone(pid))

; ==== J. a folder gone under the window: buttons ============================
; The first click is refused and the buttons are rebuilt, so the button that
; was clicked now stands for the next folder. The second click goes to the
; SAME control: it must be ignored, never filed into that next folder.
Say("-- J: a folder gone, two clicks on its button  (at " Secs() ")")
pj := fx "\SortedJ", inJ := fx "\inJ"
for d in ["James", "Smith", "Taylor", "Walker", "Young", "Zebra Holdings"]
    DirCreate(pj "\" d)
Put(inJ "\Memo.txt", "J1")
Settings(pj)
pid := Launch([inJ "\Memo.txt"], Map("SETTINGS", ini, "RULES", fx "\rulesJ.csv", "OPEN", openLog))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") = "File 1 of 1")
hJ := Btn(w, "Smith"), hLast := Btn(w, "Zebra Holdings")
Check("J: six buttons, Smith second", hJ && hLast && Cls(hJ) = "Button4", Join(Caps(w)))
goneJ := ["Smith", "Taylor", "Walker"], nextJ := ["Taylor", "Walker", "Young"]
for i, gap in [0, 150, 300] {
    try DirDelete(pj "\" goneJ[i])           ; not empty only when an earlier click went wrong
    L0 := DoneLines().Length
    same := (Btn(w, goneJ[i]) = hJ)
    PressTwice(w, goneJ[i], gap)
    handled := AfterClick(w, pid, () => DoneLines().Length >= L0 + 2)
    tag := "J: " gap " ms apart (" lastGap " ms measured)"
    Check(tag ": both clicks went to the same control", same)
    Check(tag ": the first click was refused, the second ignored", handled && SortedTail(2) = "done / dropped settle", Why(DoneTail(2)))
    Check(tag ": ... it says the folder isn't there any more", Txt(w, "Static8") == "That folder isn't there any more " EM
        " it may have been renamed or moved. The folders shown are up to date again.", Txt(w, "Static8"))
    Check(tag ": ... the buttons are up to date (that button now reads " nextJ[i] ")",
        Cap(hJ) == nextJ[i] && !Btn(w, goneJ[i]) && Txt(w, "Static1") = "File 1 of 1", Join(Caps(w)))
    Check(tag ": ... and the file is in no folder", Body(inJ "\Memo.txt") = "J1" && FileCount(pj) = 0, FileCount(pj))
}
; A button that shows no folder any more (six folders became three).
L0 := DoneLines().Length
Settle(w)
PostClick(w, hLast)
Check("J: a click on a button that shows no folder is ignored", WaitUntil(() => DoneLines().Length > L0) && DoneTail(1) = "dropped stale"
    && FileCount(pj) = 0 && Body(inJ "\Memo.txt") = "J1", DoneTail(1))
; A folder click while one of its dialogs is up is ignored and said so; when
; the dialog is cancelled the status line is exactly what it was before.
stBefore := Txt(w, "Static8")
b0 := DoneCount("dropped busy")
Press(w, "New Folder...")
n0 := lastDone
dlg := Win("New Folder", pid, 10)
Check("J: New Folder... asks for a name", dlg != 0)
Sleep(450)          ; later than a double-click of the click that opened it
PostClick(w, hJ)
Check("J: a folder click while that dialog is up: 'Still working' on the status line", WaitUntil(() => DoneCount("dropped busy") = b0 + 1, 3000)
    && SubStr(Txt(w, "Static8"), -StrLen(NOTICE)) == NOTICE && Occurs(Txt(w, "Static8"), "Still working") = 1, Txt(w, "Static8"))
if dlg
    Press(dlg, "Cancel")
Check("J: ... Cancel ends the action and the status line is what it was", WaitUntil(() => DoneCount() > n0) && Txt(w, "Static8") == stBefore
    && FileCount(pj) = 0 && Body(inJ "\Memo.txt") = "J1", "'" Txt(w, "Static8") "' vs '" stBefore "'")
; "done" is written once the window takes clicks again: a click that arrives
; while that line is still being written (held up here by a reader that
; won't share the file) is acted on, not dropped as "still working".
n0 := Lines(openLog), d0 := DoneCount()
hold := ""
try hold := FileOpen(doneLog, "r -w")             ; (no file at all: a tool without the seam)
Press(w, "Open It")
counted := WaitUntil(() => Lines(openLog) = n0 + 1, 3000, 10)
PostClick(w, Btn(w, "Open It"))
; (held at most 700 ms after the first open was counted: the tool gives up a
; line after about a second of retries)
ran := WaitUntil(() => Lines(openLog) = n0 + 2 || InStr(Txt(w, "Static8"), "Still working"), 700, 10)
st := Txt(w, "Static8")
if hold
    hold.Close()
Check("J: a click while 'done' is being written is acted on", hold && counted && ran && Lines(openLog) = n0 + 2 && !InStr(st, "Still working"),
    Lines(openLog) - n0 " | " st)
Check("J: ... and both 'done' lines arrive once the file is free", WaitUntil(() => DoneCount() >= d0 + 2, 3000), DoneTail(3))
; After the settle time the same button files into the folder it shows now.
Check("J: that button now reads Young", Btn(w, "Young") = hJ, Join(Caps(w)))
Press(w, "Young")
Check("J: a click after the settle time files into the folder the button shows", AfterClick(w, pid, () => InStr(Txt(w, "Static1"), "All done"))
    && Body(pj "\Young\Memo.txt") = "J1" && FileCount(pj) = 1, Why(Txt(w, "Static8")))
Press(w, "Close")
Check("J: Close ends the tool", Gone(pid))

; ==== K. a folder gone under the window: the list; the Find box ============
Say("-- K: list mode, a folder gone, the Find box  (at " Secs() ")")
pk := fx "\SortedK", inK := fx "\inK"
loop 30
    DirCreate(pk "\Client " Format("{:02}", A_Index))
fK := [inK "\Zebra memo.txt", inK "\Other notes.txt", inK "\Third.txt"]
for i, f in fK
    Put(f, "K" i)
Put(fx "\rulesK.csv", H "zebra,,Client 07,`r`n")
Settings(pk)
pid := Launch(fK, Map("SETTINGS", ini, "RULES", fx "\rulesK.csv", "OPEN", openLog))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") = "File 1 of 3")
Check("K: the rule's row is selected", LbText(w, LbSel(w)) == "Client 07", LbText(w, LbSel(w)))
; The user picks another row; that folder is deleted; two clicks on Move Here. The
; refresh selects the rule's row again, which the second click must not file into.
LbPick(w, "Client 05")
DirDelete(pk "\Client 05")
L0 := DoneLines().Length
PressTwice(w, "Move Here", 150)
handled := AfterClick(w, pid, () => DoneLines().Length >= L0 + 2)
Check("K: the pick gone: the first click was refused, the second ignored", handled && SortedTail(2) = "done / dropped settle", Why(DoneTail(2)))
Check("K: ... it says the folder isn't there any more", InStr(Txt(w, "Static8"), "That folder isn't there any more"), Txt(w, "Static8"))
Check("K: ... the list is up to date", LbCount(w) = 29 && LbFind(w, "Client 05") = -1, LbCount(w))
Check("K: ... and the file is in no folder", Body(fK[1]) = "K1" && FileCount(pk) = 0, FileCount(pk))
; A few letters, then Move Here at once (no pause): the list has narrowed to
; one row, and that row is where it goes.
Settle(w)
L0 := DoneLines().Length
SetTxt(w, "Edit2", "client 3")
PostClick(w, Btn(w, "Move Here"))
Check("K: a few letters then Move Here at once files into the one row left", WaitUntil(() => DoneLines().Length > L0) && DoneTail(1) = "done"
    && Body(pk "\Client 30\Zebra memo.txt") = "K1", DoneTail(1) " | " Txt(w, "Static8"))
Check("K: next file", WaitUntil(() => Txt(w, "Static1") = "File 2 of 3"), Txt(w, "Static1"))
; A few letters, their own pick, then Move Here at once.
Settle(w)
L0 := DoneLines().Length
SetTxt(w, "Edit2", "client 2")
WaitUntil(() => LbCount(w) = 10)
LbPick(w, "Client 22")
PostClick(w, Btn(w, "Move Here"))
Check("K: a few letters, a pick, then Move Here at once files into that pick", WaitUntil(() => DoneLines().Length > L0) && DoneTail(1) = "done"
    && Body(pk "\Client 22\Other notes.txt") = "K2", DoneTail(1) " | " Txt(w, "Static8"))
Check("K: last file", WaitUntil(() => Txt(w, "Static1") = "File 3 of 3"), Txt(w, "Static1"))
; A few letters, then Enter at once in the Find box (Move Here is the Default
; once one row is left).
Settle(w)
L0 := DoneLines().Length
SetTxt(w, "Edit2", "client 3")
try PostMessage(0x100, 0x0D, 0x001C0001, "Edit2", "ahk_id " w)                        ; WM_KEYDOWN Enter
try PostMessage(0x101, 0x0D, 0xC01C0001, "Edit2", "ahk_id " w)                        ; WM_KEYUP
Check("K: a few letters then Enter at once files into the one row left", WaitUntil(() => DoneLines().Length > L0) && DoneTail(1) = "done"
    && Body(pk "\Client 30\Third.txt") = "K3", DoneTail(1) " | " Txt(w, "Static8"))
Check("K: summary", WaitUntil(() => Txt(w, "Static1") == "All done " EM " 3 moved, 0 skipped."), Txt(w, "Static1"))
Press(w, "Close")
Check("K: Close ends the tool", Gone(pid))

; ==== L. a click while a PDF is read says "Still working" =====================
; The same fixture twice: once with no click during the read, once with two.
; The status line once the read is over must be the same, character for
; character: the notice never outlives the action or joins a sentence.
Say("-- L: Still working  (at " Secs() ")")
statusL := []
loop 2 {
    runL := A_Index
    pl := fx "\SortedL" runL, inL := fx "\inL" runL
    for d in ["James", "Smith"]
        DirCreate(pl "\" d)
    fL := [inL "\Alpha.txt", inL "\Beta James.pdf"]
    for i, f in fL
        Put(f, "L" i)
    Put(fx "\rulesL.csv", H ",Zebra phrase,James,`r`n")
    Settings(pl)
    pid := Launch(fL, Map("SETTINGS", ini, "RULES", fx "\rulesL.csv", "OPEN", openLog, "PDFCMD", FakeCmd("slowbad")))
    w := Win("Sort Files", pid)
    WaitUntil(() => Txt(w, "Static1") = "File 1 of 2")
    b0 := DoneCount("dropped busy")
    Press(w, "Smith")
    n0 := lastDone
    reading := WaitUntil(() => InStr(Txt(w, "Static8"), "Reading the words inside the PDF" ELL), 5000)
    Check("L" runL ": the next PDF is being read", reading, Txt(w, "Static8"))
    if (runL = 2) {
        Sleep(450)      ; later than a double-click of the click that started the read
        PostClick(w, Btn(w, "James"))
        Check("L2: a click during the read: the status line ends with the notice", WaitUntil(() => SubStr(Txt(w, "Static8"), -StrLen(NOTICE)) == NOTICE, 2000)
            && InStr(Txt(w, "Static8"), "Reading the words inside the PDF" ELL " " NOTICE), Txt(w, "Static8"))
        ; the second on the button whose click started the read: it reaches the
        ; tool too, and is told the same way
        PostClick(w, Btn(w, "Smith"))
        Check("L2: a second click during the read (on the button that started it) adds it no second time", WaitUntil(() => DoneCount("dropped busy") = b0 + 2, 2000)
            && Occurs(Txt(w, "Static8"), "Still working") = 1, Txt(w, "Static8"))
        Check("L2: ... and filed nothing", Body(fL[2]) = "L2" && FileCount(pl) = 1, FileCount(pl))
    }
    Check("L" runL ": the action ends", WaitUntil(() => DoneCount() > n0, 10000), DoneTail(3))
    Check("L" runL ": the header is set", Txt(w, "Static1") = "File 2 of 2", Txt(w, "Static1"))
    statusL.Push(Txt(w, "Static8"))
    if (runL = 2) {
        Check("L2: the notice is gone once the read is over", !InStr(statusL[2], "Still working"), statusL[2])
        Check("L2: the status line is exactly what it is without the extra clicks", statusL[2] == statusL[1], "'" statusL[2] "' vs '" statusL[1] "'")
        Press(w, "James")
        Check("L2: the button pressed again files the file", AfterClick(w, pid, () => Body(pl "\James\Beta James.pdf") = "L2"), Why(Txt(w, "Static8")))
    }
    Press(w, "Close")
    Check("L" runL ": Close ends the tool", Gone(pid))
}
Check("L: ... that line holds the sentences both actions left", statusL[1] == "Moved to Smith. The words inside this PDF couldn't be read, so only its name was checked.", statusL[1])

; ==== M. a burst of clicks; typing right behind a click =====================
; Three clicks 200 ms apart on a folder that has gone: the first is refused
; and the buttons are rebuilt, the second is a double-click half, and the
; third, 400 ms after the rebuild, is still part of the same burst: none of
; them may file into the folder that moved onto that button. The same after
; a file was filed and the next one appeared. Then list mode: a keystroke in
; the Find box that arrives right behind a Move Here click doesn't change
; where the file goes.
Say("-- M: a burst of clicks, typing behind a click  (at " Secs() ")")
pm := fx "\SortedM", inM := fx "\inM"
for d in ["James", "Smith", "Taylor", "Walker"]
    DirCreate(pm "\" d)
fM := [inM "\Memo.txt", inM "\Notes.txt"]
for i, f in fM
    Put(f, "M" i)
Settings(pm)
pid := Launch(fM, Map("SETTINGS", ini, "RULES", fx "\none.csv", "OPEN", openLog))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") = "File 1 of 2")
hM := Btn(w, "Smith")
for i, gaps in [[200, 200], [170, 170]] {
    goneM := ["Smith", "Taylor"][i], nextM := ["Taylor", "Walker"][i]
    try DirDelete(pm "\" goneM)              ; not empty only when an earlier click went wrong
    L0 := DoneLines().Length
    same := (Btn(w, goneM) = hM)
    PressBurst(w, goneM, gaps*)
    handled := AfterClick(w, pid, () => DoneLines().Length >= L0 + 3)
    tag := "M: three clicks " gaps[1] " ms apart (" lastGaps " ms measured)"
    Check(tag ": all on the same control", same && hM)
    Check(tag ": the first was refused, the other two ignored", handled && SortedTail(3) = "done / dropped settle / dropped settle", Why(DoneTail(3)))
    Check(tag ": ... it says the folder isn't there any more", InStr(Txt(w, "Static8"), "That folder isn't there any more"), Txt(w, "Static8"))
    Check(tag ": ... that button now reads " nextM ", and the file is in no folder", Cap(hM) == nextM
        && Body(fM[1]) = "M1" && FileCount(pm) = 0, Cap(hM) " / " FileCount(pm))
}
; James and Walker are left. Three clicks on Walker: the first files the
; file and the next one appears, the other two are ignored.
L0 := DoneLines().Length
PressBurst(w, "Walker", 200, 200)
handled := AfterClick(w, pid, () => DoneLines().Length >= L0 + 3)
tag := "M: three clicks 200 ms apart as the next file appears (" lastGaps " ms measured)"
Check(tag ": the first filed, the other two ignored", handled && SortedTail(3) = "done / dropped settle / dropped settle", Why(DoneTail(3)))
Check(tag ": ... exactly one file was filed, the next one waits", Body(pm "\Walker\Memo.txt") = "M1" && Body(fM[2]) = "M2"
    && FileCount(pm) = 1 && Txt(w, "Static1") = "File 2 of 2", FileCount(pm) " / " Txt(w, "Static1"))
Press(w, "Close")
Check("M: Close ends the tool", Gone(pid))

pm2 := fx "\SortedM2", inM2 := fx "\inM2"
loop 30
    DirCreate(pm2 "\Client " Format("{:02}", A_Index))
Put(inM2 "\Memo.txt", "M3")
Settings(pm2)
pid := Launch([inM2 "\Memo.txt"], Map("SETTINGS", ini, "RULES", fx "\none.csv", "OPEN", openLog))
w := Win("Sort Files", pid)
WaitUntil(() => Txt(w, "Static1") = "File 1 of 1")
SetTxt(w, "Edit2", "client 2")
WaitUntil(() => LbCount(w) = 10)
LbPick(w, "Client 22")
Settle(w)
L0 := DoneLines().Length
; Move Here, and at once a "9" typed in the Find box (which leaves only
; Client 29 in the list), a letter in the Name box and one in the "Inside
; that folder" box.
PostClick(w, Btn(w, "Move Here"))
try PostMessage(0x102, Ord("9"), 0, "Edit2", "ahk_id " w)                           ; WM_CHAR
try PostMessage(0x102, Ord("q"), 0, "Edit1", "ahk_id " w)
try PostMessage(0x102, Ord("q"), 0, "Edit3", "ahk_id " w)
Check("M: keys typed right behind Move Here: the file goes into the row picked at the click, under its name", WaitUntil(() => DoneLines().Length > L0)
    && DoneTail(1) = "done" && Body(pm2 "\Client 22\Memo.txt") = "M3" && FileCount(pm2) = 1,
    DoneTail(1) " | " Txt(w, "Static8"))
Press(w, "Close")
Check("M: Close ends the tool (list)", Gone(pid))

; ==== N. a sentence put back after an ignored click ========================
; Two places put back a sentence they read earlier in the same action: the
; PDF read (here after a busy file was retried) and the one-time setup (after
; its offer). A click ignored before such a read-back must not be carried
; into the sentence: the line at the end is the same as in a run without it.
NRun(kind, click) {
    global pid, w
    p := fx "\SortedN" StrLen(kind) click, inN := fx "\inN" StrLen(kind) click     ; no fixture word in a path
    for d in ["James", "Smith"]
        DirCreate(p "\" d)
    Put(fx "\rulesN.csv", H ",Zebra phrase,James,`r`n")
    Settings(p)
    noticed := !click
    if (kind = "busy") {
        fs := [inN "\Alpha.txt", inN "\Beta.pdf"]
        for i, f in fs
            Put(f, "N" i)
        pid := Launch(fs, Map("SETTINGS", ini, "RULES", fx "\rulesN.csv", "OPEN", openLog, "PDFCMD", FakeCmd("bad"), "LOCKMS", 300))
        w := Win("Sort Files", pid)
        WaitUntil(() => Txt(w, "Static1") = "File 1 of 2")
        lk := FileOpen(fs[1], "r -d")
        Press(w, "Smith")
        n0 := lastDone
        dlg := Win("File Is Busy", pid, 10)
        if click {
            Sleep(450)
            PostClick(w, Btn(w, "James"))
            noticed := WaitUntil(() => SubStr(Txt(w, "Static8"), -StrLen(NOTICE)) == NOTICE, 2000)
        }
        lk.Close()
        if dlg
            Press(dlg, "Try Again")
    } else {
        fs := [inN "\Beta.pdf"]
        Put(fs[1], "N1")
        n0 := DoneCount()
        pid := Launch(fs, Map("SETTINGS", ini, "RULES", fx "\rulesN.csv", "OPEN", openLog, "PDFCMD", FakeCmd("pypdf")
            , "PIPCMD", 'echo pip>>"' fx '\pipN.log"'))
        w := Win("Sort Files", pid)
        dlg := Win("One-Time Setup", pid, 10)
        if click {          ; (no folder buttons yet: the first file is still being put on screen)
            Sleep(450)
            PostClick(w, Btn(w, "Open It"))
            noticed := WaitUntil(() => SubStr(Txt(w, "Static8"), -StrLen(NOTICE)) == NOTICE, 2000)
        }
        if dlg
            Press(dlg, "Install")
    }
    ended := WaitUntil(() => DoneCount() > n0, 10000)
    line := Txt(w, "Static8")
    Press(w, "Close")
    Gone(pid)
    return {line: line, ok: dlg && noticed && ended}
}
Say("-- N: a sentence put back after an ignored click  (at " Secs() ")")
for kind in ["busy", "setup"] {
    a := NRun(kind, 0), b := NRun(kind, 1)
    tag := (kind = "busy") ? "N: a click during File Is Busy, then the next PDF read" : "N: a click during the one-time setup offer, then the install"
    Check(tag ": the run without the click ends", a.ok, a.line)
    Check(tag ": the click gets the notice, and the action ends", b.ok, b.line)
    Check(tag ": the status line is exactly what it is without the click", b.line == a.line && !InStr(b.line, "Still working"), "'" b.line "' vs '" a.line "'")
    if (kind = "busy")
        Check(tag ": ... which holds what both steps said", a.line == "Moved to Smith. The words inside this PDF couldn't be read, so only its name was checked.", a.line)
}

; ==== privacy ===============================================================
Say("-- privacy  (at " Secs() ")")
names := ["Smith", "James", "Zebra", "Holdings", "letter", "notes", "Receipt", "Memo", "Client", "return", "Other", "1099", "W2", "W-2",
    "Alpha", "Beta", "Gamma", "Delta", "Typed", "Skipped", "Setup", "Archive", "Note", "Last", "Gone", "Family", "Partnership",
    "Taylor", "Walker", "Young", "Third"]
leaks := ""
scan := []
loop files fx "\logs\*", "FR"
    scan.Push(A_LoopFileFullPath)
for p in [openLog, fx "\fake.log", pipLog]
    scan.Push(p)
for p in scan {
    t := ""
    try t := FileRead(p)                     ; IniWrite's UTF-16 has a BOM, which FileRead follows
    for n in names
        if InStr(t, n)
            leaks .= p " has " n "; "
}
Check("privacy: no fixture name in the logs folder, the counter or the fake logs", leaks = "", leaks)
Check("privacy: the counter holds only 'open N' / 'rules' lines", !RegExMatch(Body(openLog), "m)^(?!open \d+$|rules$).+$"))
seamText := Body(doneLog), seamLeaks := ""
for n in names
    if InStr(seamText, n)
        seamLeaks .= n " "
Check("privacy: no fixture name in the seam file", seamLeaks = "", seamLeaks)
Check("privacy: the seam file holds only its four fixed lines", DoneCount() > 0
    && !RegExMatch(seamText, "m)^(?!done\r?$|dropped busy\r?$|dropped settle\r?$|dropped stale\r?$).+$"), SubStr(seamText, 1, 200))
noticeIn := ""
for p in scan
    try if InStr(FileRead(p), "Still working")
        noticeIn .= p " "
Check("privacy: the 'Still working' notice is never written to a log or the seam file", noticeIn = "" && !InStr(seamText, "Still working"), noticeIn)
Check("privacy: no error was logged", !FileExist(fx "\logs\errors.log"))
Check("privacy: the PDF matcher never saw a test seam (the tool removes them from its environment)", Lines(fx "\fake.log") > 0
    && !InStr(Body(fx "\fake.log"), "seam"), Lines(fx "\fake.log"))
left := ""
for k in kids
    left .= TempLeft(k)
Check("privacy: no phrases file, capture file or viewing copy left in %TEMP%", left = "", left)
src := Body(tool)
Check("privacy: the tool raises no tray note and writes no log line", !RegExMatch(src, "i)\b(TrayTip|Notify|ToolTip)\(|(?<![\w])Log\(") && InStr(src, "wfTrayOff := true"))

; ==== cleanup ===============================================================
for k in kids
    if ProcessExist(k)
        ProcessClose(k)
for k in kids
    if DirExist(A_Temp "\vk-sortfiles-view-" k) {
        loop files A_Temp "\vk-sortfiles-view-" k "\*", "FR"
            try FileSetAttrib("-R", A_LoopFileFullPath)
        try DirDelete(A_Temp "\vk-sortfiles-view-" k, true)
    }
try DirDelete(fx, true)
TestEnd()
