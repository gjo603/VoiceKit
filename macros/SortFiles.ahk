#Requires AutoHotkey v2.0
#SingleInstance Off             ; one window at a time is kept by a named mutex (see below)
; ============================================================
;  Sort Files — file a pile of documents one at a time, by voice.
; About: files the documents you select into folders, one click each
;  Say "open sort files" with files selected in File Explorer.
;
;  For each file the window shows its name, can open it so you
;  can look at it, and files it into the folder you pick by
;  saying the folder's name ("click W-2"). The folders are the
;  subfolders of one folder you choose once ("Where do sorted
;  files go?"). You can rename the file as it is filed, put it in
;  a folder inside the one you pick, make a new folder, skip it,
;  or undo the last few moves.
;
;  Looking at a file: it is opened as a read-only COPY in %TEMP%,
;  so the viewer (Acrobat keeps a PDF locked while it shows it)
;  never holds the file that is being filed. The copies are deleted
;  when the window closes (one still open in a viewer is deleted
;  the next time Sort Files starts). Only document types are opened
;  by themselves; a type that could run a program (.exe, .bat, .js,
;  .lnk, ...) is never opened at all.
;
;  Rules (optional): a sheet you edit in Excel —
;  workflows\SortFiles.rules.csv, made by Edit Rules — says which
;  folder a file goes to when its name, or the words inside a PDF,
;  contain a phrase. A matching rule makes its folder's button the
;  default (Enter files it) and can rename the file. Sort All
;  Matches files every file whose NAME matches a rule, after one
;  confirmation that lists where they go; a file matched only by
;  words inside a PDF is left for you to look at and confirm one at
;  a time. Reading words inside a PDF needs Python 3 with the small
;  pypdf library (a one-time install is offered, your consent
;  first); everything else works without it. There is no OCR: a
;  scanned PDF without a text layer matches name rules only.
;
;  Safety: every folder goes through the engine's folder check
;  before anything touches the disk, an existing file is never
;  replaced (a number is added), nothing is ever deleted, and Undo
;  moves a file back the same way. A folder that has gone missing
;  since the window opened (the folder for sorted files, or a
;  folder button's folder) is never made again behind your back:
;  the move is refused and the file stays. One click files one
;  file: a second click that lands just as the next file appears,
;  or just as the folder buttons or the list are brought up to
;  date (a double-click), is ignored — after the update the same
;  button may stand for another folder — and so is every further
;  click of a quick burst, until the clicks stop. The folder and
;  the name a click files with are read when the click is handled,
;  so typing that comes right behind it changes nothing. A click
;  that comes while the window is still busy (reading a PDF,
;  retrying a busy file) is ignored too, and the status line says
;  "Still working — try that again in a moment." until the busy
;  part ends. File names,
;  folder names, rule phrases and PDF text are never written to a
;  log or a tray note.
;  The only files it writes: its settings in logs\settings.ini
;  ([SortFiles] Parent / OpenEach — the "Inside that folder" box
;  is not remembered, it starts empty every time), the rules
;  sheet, the short-lived phrases file and the viewing copies in
;  %TEMP%.
;
;  One window at a time: saying "open sort files" while it is open
;  says so in a small dialog and leaves the open window (and its
;  Undo history) alone.
;
;  Files come from the command line when given (files dropped on
;  the shortcut, and the self-test), else from the File Explorer
;  selection. Folders are left out.
;
;  Test seams — environment variables read once at start by this
;  script only, then removed from its environment so nothing it
;  starts inherits them:
;    VOICEKIT_SORTFILES_SETTINGS  the settings file to use instead of
;                                 logs\settings.ini. Also sends the
;                                 error log line to <its folder>\..\logs,
;                                 skips the Start Menu self-heal, and
;                                 makes the one-window check per settings
;                                 file, so a test never meets the real
;                                 window.
;    VOICEKIT_SORTFILES_RULES     the rules sheet to use instead of
;                                 workflows\SortFiles.rules.csv
;    VOICEKIT_SORTFILES_OPEN      a counter file: opening a file appends
;                                 "open <position>" (the viewing copy is
;                                 still made), Edit Rules appends
;                                 "rules", instead of starting a program
;    VOICEKIT_SORTFILES_PDFCMD    the command that runs the PDF matcher
;                                 (lib\SortRules.ahk sortRulesPdfCmd)
;    VOICEKIT_SORTFILES_PIPCMD    the pypdf install command
;                                 (lib\SortRules.ahk sortRulesPipCmd)
;    VOICEKIT_SORTFILES_LOCKMS    how long a move retries a busy file
;                                 before asking (the engine's wfFileLockMs)
;    VOICEKIT_SORTFILES_DONE      a file that gets one fixed line per
;                                 event, so a test knows when an action
;                                 has ended even when the screen looks
;                                 the same: "done" (an action ended and
;                                 the window takes clicks again, the
;                                 start-up one included), "dropped busy"
;                                 (a click came while an action ran),
;                                 "dropped settle" (a click came just
;                                 after a new file or new folder buttons
;                                 appeared, or just after the click that
;                                 started the running action: a double-
;                                 click), "dropped stale" (a folder-
;                                 button click for a position that shows
;                                 no folder, or Move Here while the
;                                 folders are buttons). Never a name.
; ============================================================
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\ExplorerSel.ahk"
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\..\lib\SortRules.ahk"

global sfRoot := RegExReplace(A_ScriptDir, "\\[^\\]+$")
global sfSeam := SortFilesSeams()
global sfTest := (sfSeam.SETTINGS != "")
global sfIni := sfTest ? sfSeam.SETTINGS : sfRoot "\logs\settings.ini"
global sfRulesPath := (sfSeam.RULES != "") ? sfSeam.RULES : sfRoot "\workflows\SortFiles.rules.csv"
global sfErrRoot := sfTest ? WfDirOf(WfDirOf(sfIni)) : ""
global sfBusy := false          ; an action is running: further clicks are ignored
global sfHwnd := 0
global sfUi := {}               ; the window's controls
global sfFiles := []            ; {path, state, hits, checked, rule}
global sfCur := 0               ; the file shown (0 = all done)
global sfOpened := 0            ; the file last opened for a look
global sfParent := ""
global sfRules := []
global sfPhrases := []
global sfProblems := []
global sfDests := []            ; {name, cell, key, cap}
global sfRuleKey := Map()       ; rule row -> index in sfDests
global sfRows := []             ; list mode: ListBox row -> index in sfDests
global sfMatchDest := 0         ; the current file's rule folder (index in sfDests)
global sfUndo := []             ; this session's moves, newest last (memory only)
global sfPdfOn := true
global sfOffered := false       ; the one-time pypdf offer was made this session
global sfMsg := ""
global sfStatus := ""           ; the status line's sentence, without the "still working" notice
global sfNotice := false        ; a click was ignored while the running action works: the notice shows
global sfQuit := false          ; Close was clicked while an action was running
global sfGridMax := 24
global sfListMode := false      ; the folders are shown as the Find box + list
global sfShownAt := 0           ; A_TickCount when the current file was put on screen
global sfSettleMs := 350        ; a filing click sooner than this after a new file appeared is ignored
global sfActAt := 0            ; A_TickCount when the running clicked action was clicked
global sfMutex := 0
global sfViewDir := A_Temp "\vk-sortfiles-view-" DllCall("GetCurrentProcessId", "uint")
; Every fixed caption in the window: a folder whose name is one of these
; gets " (folder)" added, so a spoken "click Skip" can only mean one thing.
global sfFixed := ["Open It", "Open each file so I can look at it", "Move Here", "New Folder...",
    "Skip", "Undo", "Close", "Sort All Matches", "Change Folder...", "Edit Rules",
    "Reload Rules", "Set It Up"]

wfTrayOff := true               ; the engine's tray notes stay quiet: this window says it all
if (sfSeam.PDFCMD != "")
    sortRulesPdfCmd := sfSeam.PDFCMD
if (sfSeam.PIPCMD != "")
    sortRulesPipCmd := sfSeam.PIPCMD
if (sfSeam.LOCKMS != "" && IsInteger(sfSeam.LOCKMS))
    wfFileLockMs := Integer(sfSeam.LOCKMS)
OnError(SortFilesOnError, -1)   ; first in line: no error text (it can name a file) reaches a log
OnExit(SortFilesCleanup)
if !SortFilesOnlyOne() {
    SortFilesInfo("Sort Files", "Sort Files is already open",
        'Finish the files in the open Sort Files window, or click Close there. Then select the new files '
        . 'and say "open sort files" again.')
    ExitApp()
}
if !sfTest
    try EnsureVoiceShortcut(VoiceShortcutName("SortFiles"), A_ScriptFullPath)   ; self-heal "open sort files"
SortFilesSweepViews()

sfFiles := SortFilesGather()
if !sfFiles.Length {
    SortFilesInfo("Sort Files", "Nothing selected",
        'Select the files to sort in File Explorer first, then say "open sort files".')
    ExitApp()
}

sfParent := SortFilesSetting("Parent", "")
if (sfParent = "" || WfFolderProblem(sfParent, &pnorm) != "" || !DirExist(pnorm)) {
    sfParent := SortFilesPickParent("")
    if (sfParent = "")
        ExitApp()
} else
    sfParent := pnorm

SortFilesLoadRules()
SortFilesBuild()
SortFilesBuildDests()
sfCur := SortFilesNext(0)
; Guarded like every other action: the first file can take seconds (its PDF
; is read, the one-time install may be offered), and a click or Close in
; that time must wait instead of acting on a half-shown file.
SortFilesGuardNow(SortFilesStart)
return

; ============================================================
;  Start-up pieces
; ============================================================

; The test seams, read once and removed from this process's environment
; (Run hands the environment to every child, and the matcher or a viewer has
; no business seeing them).
SortFilesSeams() {
    s := {}
    for k in ["SETTINGS", "RULES", "OPEN", "PDFCMD", "PIPCMD", "LOCKMS", "DONE"] {
        v := EnvGet("VOICEKIT_SORTFILES_" k)
        s.%k% := v
        if (v != "")
            EnvSet("VOICEKIT_SORTFILES_" k)
    }
    return s
}

; One window at a time. A second "open sort files" must not replace the
; open window: that would end it mid-action and throw its Undo history
; away. A named mutex (held until this process ends) tells the second
; launch to step back. The name follows the settings file, so a test
; pointed at its own settings never meets the real window. True = this is
; the only one.
SortFilesOnlyOne() {
    global sfMutex, sfIni
    h := 5381
    for ch in StrSplit(StrLower(sfIni))
        h := Mod(h * 33 + Ord(ch), 4294967296)
    sfMutex := DllCall("CreateMutexW", "ptr", 0, "int", 0, "str", "Local\VoiceKit-SortFiles-" h, "ptr")
    return !(sfMutex && A_LastError = 183)          ; ERROR_ALREADY_EXISTS
}

; On the way out, however it ends: nothing this window put in %TEMP% stays
; there. The phrases file and the matcher's output files normally go when
; the read finishes; this catches an exit in the middle of one. Viewing
; copies a viewer still holds are left for the next start's sweep.
SortFilesCleanup(*) {
    global sfViewDir
    me := DllCall("GetCurrentProcessId", "uint")
    for pat in ["\vk-sortrules-" me "-*", "\vk-capture-" me "-*"]
        loop files A_Temp pat
            try FileDelete(A_LoopFileFullPath)
    SortFilesDropViews(sfViewDir)
}

; Delete a folder of viewing copies (read-only, so the attribute goes first).
SortFilesDropViews(dir) {
    if !DirExist(dir)
        return
    loop files dir "\*", "FR"
        try FileSetAttrib("-R", A_LoopFileFullPath)
    try DirDelete(dir, true)
}

; Viewing copies left by an earlier window whose viewer still held them.
SortFilesSweepViews() {
    loop files A_Temp "\vk-sortfiles-view-*", "D" {
        pid := SubStr(A_LoopFileName, StrLen("vk-sortfiles-view-") + 1)
        if (IsInteger(pid) && !ProcessExist(Integer(pid)))
            SortFilesDropViews(A_LoopFileFullPath)
    }
}

; The files to sort: the command line when it has anything, else the File
; Explorer selection. Only existing files with a full path, each once, in
; the order given; folders are left out.
SortFilesGather() {
    src := []
    if A_Args.Length
        src := A_Args
    else
        try src := ExplorerSelectedFiles()
    out := [], seen := Map(), seen.CaseSense := false
    for p in src {
        p := WfCleanPath(p)
        if (WfSourcePathProblem(p) != "")       ; judged as text first: FileExist takes wildcards
            continue
        a := FileExist(p)
        if (a = "" || InStr(a, "D"))
            continue
        p := WfFullPath(p)
        if seen.Has(p)
            continue
        seen[p] := true
        out.Push({path: p, state: "pending", hits: "", checked: false, read: false, rule: ""})
    }
    return out
}

SortFilesSetting(key, default) {
    global sfIni
    try return IniRead(sfIni, "SortFiles", key, default)
    return default
}

SortFilesSaveSetting(key, val) {
    global sfIni
    try {
        SplitPath(sfIni, , &dir)
        EnsureDir(dir)
        IniWrite(val, sfIni, "SortFiles", key)
    }
}

; Ask where sorted files go. Returns the folder (normalised), or "" when the user
; cancelled; the answer is remembered.
SortFilesPickParent(start) {
    global sfHwnd
    if sfHwnd
        try sfUi.g.Opt("+OwnDialogs")
    sel := ""
    try sel := DirSelect("*" start, 3, "Where do sorted files go?")
    if (sel = "" || WfFolderProblem(WfCleanPath(sel), &norm) != "" || !DirExist(norm))
        return ""
    SortFilesSaveSetting("Parent", norm)
    return norm
}

; An uncaught error: one line in the error log WITHOUT the error's message
; (it can quote a file or folder name), a plain notice, and the window stays
; usable. Returning 1 stops the stock dialog and the shared handler, which
; would log the message.
SortFilesOnError(err, mode) {
    global sfBusy, sfErrRoot, sfNotice
    sfBusy := false
    if sfNotice {                       ; the window takes clicks again: no "still working"
        sfNotice := false
        SortFilesPaint()
    }
    where := ""
    try {
        SplitPath(err.File, &fn)
        where := " at line " err.Line " of " fn
    }
    ErrorLogAppend("Sort Files stopped an action after an unexpected error" where ".", sfErrRoot)
    try MsgBox("Sort Files ran into something it didn't expect and stopped what it was doing. "
        . "Check the file in File Explorer before going on.", "Sort Files", "Icon! 262144")
    return 1
}

; The start-up action: the first file, then the rows of the rules sheet that
; were left out. One action, so a click that lands between the two can't
; start an action of its own and keep the Rule Problems dialog from showing.
SortFilesStart() {
    global sfProblems
    SortFilesShow()
    if sfProblems.Length
        SortFilesProblemsDialog(sfProblems)
}

; An action that files, skips or puts back a file. A click that arrives
; within sfSettleMs of a new file appearing, or of the folder buttons or the
; list being put on screen again (sfShownAt, see SortFilesShowDests), is
; ignored without a word: it is the second half of a double-click (or a click
; queued while the last action ran), and acting on it would file the NEXT
; file, which the user has not even seen, or file into whichever folder now sits
; where the clicked one was. A spoken "click ..." can't come that fast.
; Each click ignored this way starts the time again, so a burst (a triple-
; click, a mouse button that bounces) is ignored until the clicks stop:
; otherwise its third click would land on a caption the user had no time to read.
SortFilesAct(fn, args*) {
    global sfShownAt, sfSettleMs
    if (A_TickCount - sfShownAt < sfSettleMs) {
        sfShownAt := A_TickCount
        SortFilesDone("dropped settle")
        return
    }
    SortFilesGuard(fn, args*)
}

; A clicked window action, one at a time: a click while another action is
; still working (a PDF being read, a busy file being retried, one of its
; dialogs) is ignored, and the status line says so until that action ends
; (SortFilesBusyNotice) — unless it came within sfSettleMs of the click that
; started that action: that is the second half of a double-click, ignored
; without a word like any other (and, like there, starts that time again).
; The action runs in a thread of its own (a timer), so the click's own thread
; ends at once: AutoHotkey drops a click on a button whose previous click is
; still being handled, before this script sees it (measured), so a second
; "click James" while the file the first one brought up is being read would
; otherwise vanish without a word.
SortFilesGuard(fn, args*) {
    global sfBusy, sfActAt, sfSettleMs
    if sfBusy {
        if (A_TickCount - sfActAt < sfSettleMs) {
            sfActAt := A_TickCount
            SortFilesDone("dropped settle")
            return
        }
        SortFilesDone("dropped busy")
        SortFilesBusyNotice()
        return
    }
    sfBusy := true
    sfActAt := A_TickCount
    SetTimer(SortFilesRun.Bind(fn, args), -1)
}

; The same for the start-up actions, run straight away (the window can't be
; clicked before them anyway: every click until they end is ignored and said).
SortFilesGuardNow(fn, args*) {
    global sfBusy
    if sfBusy
        return
    sfBusy := true
    SortFilesRun(fn, args)
}

; Run a guarded action (sfBusy is already set) and let the window take clicks
; again afterwards, however it ended.
SortFilesRun(fn, args) {
    global sfBusy, sfNotice
    try
        fn(args*)
    finally {
        sfBusy := false
        if sfNotice {                           ; the notice never outlives the action
            sfNotice := false
            SortFilesPaint()
        }
        if sfQuit
            SortFilesQuit()
        else {
            SetTimer(SortFilesRefocus, -150)    ; a dialog it showed may have moved the Default look
            SortFilesDone("done")               ; last: the window takes clicks again
        }
    }
}

; A click was ignored because an action is still running: "Still working"
; goes after what the status line shows, once, and only on the screen — it
; never becomes part of sfStatus, so nothing that reads the sentence back
; carries it along. Not while the window is closing: that has its own words.
SortFilesBusyNotice() {
    global sfNotice, sfQuit
    if (sfNotice || sfQuit)
        return
    sfNotice := true
    SortFilesPaint()
}

; One fixed line in the test seam's file (see the header), retried like
; SortFilesCount. Nothing at all without the seam.
SortFilesDone(line) {
    global sfSeam
    if (sfSeam.DONE = "")
        return
    loop 20 {
        try {
            FileAppend(line "`n", sfSeam.DONE, "UTF-8")
            return
        }
        Sleep(50)
    }
}

; ============================================================
;  The window
; ============================================================

SortFilesBuild() {
    global sfHwnd, sfUi
    u := sfUi
    g := Gui("+AlwaysOnTop", "Sort Files")
    u.g := g
    g.SetFont("s10", "Segoe UI")
    g.MarginX := 16, g.MarginY := 12
    g.SetFont("s12 bold")
    u.head := g.AddText("x16 y12 w606 h24 +0x80", "")                 ; 0x80 = show & as written
    g.SetFont("s10 norm")
    u.fname := g.AddText("x16 y38 w606 h20 +0x4080", "")              ; 0x4000 = "..." when too long
    u.open := g.AddButton("x16 y64 w110 h30", "Open It")
    u.each := g.AddCheckBox("x138 y64 w484 h30" (SortFilesSetting("OpenEach", 1) ? " Checked" : ""),
        "Open each file so I can look at it")
    g.AddText("x16 y106 w50 h20", "Name:")
    u.name := g.AddEdit("x70 y102 w552 h24 r1")
    u.looks := g.AddText("x16 y134 w606 h20 +0x80", "")
    u.moveLbl := g.AddText("x16 y158 w606 h20 +0x80", "Move it to:")
    u.btns := []
    loop sfGridMax {
        k := A_Index - 1
        b := g.AddButton("x" (16 + Mod(k, 4) * 153) " y" (180 + (k // 4) * 36) " w147 h30 Hidden", "")
        b.OnEvent("Click", SortFilesGridClick.Bind(A_Index))
        u.btns.Push(b)
    }
    u.findLbl := g.AddText("x16 y184 w100 h20 Hidden", "Find a folder:")
    u.find := g.AddEdit("x120 y180 w360 h24 r1 Hidden")
    u.here := g.AddButton("x492 y177 w130 h30 Hidden", "Move Here")
    u.list := g.AddListBox("x16 y212 w606 h176 Hidden +0x100", [])     ; 0x100 = exact height
    g.AddText("x16 y402 w200 h20", "Inside that folder, put it in:")
    u.inside := g.AddEdit("x220 y398 w402 h24 r1")      ; empty every time: never carried over
    u.newF := g.AddButton("x16 y432 w130 h32", "New Folder...")
    u.skip := g.AddButton("x152 y432 w90 h32", "Skip")
    u.undo := g.AddButton("x248 y432 w90 h32", "Undo")
    u.all := g.AddButton("x344 y432 w160 h32 Hidden", "Sort All Matches")
    u.close := g.AddButton("x510 y432 w112 h32", "Close")
    u.status := g.AddText("x16 y474 w606 h40 +0x80", "")
    u.parent := g.AddText("x16 y528 w470 h20 +0x8080", "")             ; 0x8000 = "..." mid-path
    u.change := g.AddButton("x492 y522 w130 h30", "Change Folder...")
    u.rules := g.AddText("x16 y564 w330 h20", "")
    u.edit := g.AddButton("x352 y558 w130 h30", "Edit Rules")
    u.reload := g.AddButton("x488 y558 w134 h30", "Reload Rules")
    u.pdfOff := g.AddText("x16 y600 w470 h20 Hidden", "Rules on words inside a PDF are off — they need Python.")
    u.setup := g.AddButton("x492 y594 w130 h30 Hidden", "Set It Up")

    u.open.OnEvent("Click", (*) => SortFilesGuard(SortFilesOpenNow))
    u.each.OnEvent("Click", (*) => SortFilesSaveSetting("OpenEach", u.each.Value ? 1 : 0))
    u.find.OnEvent("Change", (*) => SortFilesFilter())
    u.list.OnEvent("Change", (*) => SortFilesHereDefault())
    u.inside.OnEvent("Change", (*) => SortFilesLooksLine())
    u.here.OnEvent("Click", (*) => SortFilesHereClick())
    u.list.OnEvent("DoubleClick", (*) => SortFilesHereClick())
    u.newF.OnEvent("Click", (*) => SortFilesAct(SortFilesNewFolder))
    u.skip.OnEvent("Click", (*) => SortFilesAct(SortFilesSkip))
    u.undo.OnEvent("Click", (*) => SortFilesAct(SortFilesUndo))
    u.all.OnEvent("Click", (*) => SortFilesAct(SortFilesSortAll))
    u.close.OnEvent("Click", (*) => SortFilesQuit())
    u.change.OnEvent("Click", (*) => SortFilesGuard(SortFilesChangeFolder))
    u.edit.OnEvent("Click", (*) => SortFilesGuard(SortFilesEditRules))
    u.reload.OnEvent("Click", (*) => SortFilesGuard(SortFilesReload))
    u.setup.OnEvent("Click", (*) => SortFilesGuard(SortFilesSetUp))
    g.OnEvent("Close", (*) => SortFilesQuit())

    SortFilesRulesLine()
    ThemeApply(g, u.status)
    for c in [u.looks, u.pdfOff]
        ThemeDim(c)
    ; Right-hand side of the screen, so the document opened for a look on
    ; the left stays visible. The hwnd is read before Show.
    sfHwnd := g.Hwnd
    g.Show("w638 h636 Hide")
    try {
        MonitorGetWorkArea(MonitorGetPrimary(), &l, &t, &r, &b)
        WinGetPos(, , &w, &h, sfHwnd)
        WinMove(Max(l, r - w - 16), Max(t, b - h - 16), , , sfHwnd)
    }
    g.Show()
}

; The status line. Its sentence lives in sfStatus; what is on screen is that
; sentence plus, while a click is being ignored (sfNotice), the "still
; working" notice. Code that wants to put back what the line said reads
; SortFilesStatus(), never the control, so the notice is never written back.
SortFilesSay(text) {
    global sfStatus
    sfStatus := text
    SortFilesPaint()
}

; Add a sentence after what the status line already says.
SortFilesAdd(text) {
    global sfStatus
    SortFilesSay(Trim(sfStatus " " text))
}

; The status line's sentence, without the notice.
SortFilesStatus() => sfStatus

SortFilesPaint() {
    global sfStatus, sfNotice
    t := sfStatus
    if sfNotice
        t := Trim(t " Still working " Chr(0x2014) " try that again in a moment.")
    try sfUi.status.Value := t
}

; The folders the user can file into: the parent's subfolders by name, then the
; folder of every rule that isn't one of them yet (made when it is used).
SortFilesBuildDests() {
    global sfDests, sfRuleKey, sfParent, sfRules, sfFixed, sfListMode, sfGridMax
    names := []
    try {
        loop files WfJoinPath(sfParent, "*"), "D" {
            if !(InStr(A_LoopFileAttrib, "H") || InStr(A_LoopFileAttrib, "S"))
                names.Push(A_LoopFileName)
        }
    }
    if names.Length {
        s := ""
        for n in names
            s .= (A_Index > 1 ? "`n" : "") n
        names := StrSplit(Sort(s, "CL"), "`n")
    }
    dests := [], byKey := Map(), byKey.CaseSense := false
    for n in names {
        d := SortRulesDest(sfParent, n, "")
        ; A folder whose name the folder check would change (" Smith",
        ; "Smith.", a "{{...}}" that would be filled in) can't be filed into
        ; as it is: its button would make and use a different folder.
        if (d.folder = "" || d.folder != RTrim(sfParent, "\") "\" n || byKey.Has(d.folder))
            continue
        dests.Push({name: n, cell: n, key: d.folder, disk: d.folder})
        byKey[d.folder] := dests.Length
    }
    sfRuleKey := Map()
    for r in sfRules {
        d := SortRulesDest(sfParent, r.folder, "")
        if (d.folder = "")
            continue
        if !byKey.Has(d.folder) {
            dests.Push({name: SortFilesRel(d.folder), cell: r.folder, key: d.folder, disk: ""})
            byKey[d.folder] := dests.Length
        }
        sfRuleKey[r.row] := byKey[d.folder]
    }
    taken := sfFixed.Clone()
    for d in dests {
        d.cap := SortRulesCaption(d.name, taken)
        taken.Push(d.cap)
    }
    sfDests := dests
    sfListMode := (dests.Length > sfGridMax) || SortFilesTooWide(dests)
    try sfUi.parent.Value := "Sorted files go to:  " sfParent
}

; True when some folder's caption wouldn't fit on its button: two long names
; that differ only at the end would then look the same, and a caption the user
; can't read whole can't be said. The list shows whole names instead.
SortFilesTooWide(dests) {
    try {
        b := sfUi.btns[1]
        ControlGetPos(, , &bw, , b.Hwnd)
        room := bw - Round(14 * A_ScreenDPI / 96)
        hdc := DllCall("GetDC", "ptr", b.Hwnd, "ptr")
        font := SendMessage(0x31, 0, 0, b.Hwnd)              ; WM_GETFONT
        old := DllCall("SelectObject", "ptr", hdc, "ptr", font, "ptr")
        sz := Buffer(8, 0), wide := false
        for d in dests {
            DllCall("GetTextExtentPoint32W", "ptr", hdc, "str", d.name, "int", StrLen(d.name), "ptr", sz)
            if (NumGet(sz, 0, "int") > room) {
                wide := true
                break
            }
        }
        DllCall("SelectObject", "ptr", hdc, "ptr", old)
        DllCall("ReleaseDC", "ptr", b.Hwnd, "ptr", hdc)
        return wide
    }
    return false
}

; The folders changed under the window (one went missing): rebuild the
; buttons or list and point the Default at the current file's rule again.
SortFilesRefreshDests() {
    global sfMatchDest, sfCur, sfFiles, sfRuleKey
    SortFilesBuildDests()
    sfMatchDest := 0
    if (sfCur && IsObject(sfFiles[sfCur].rule))
        sfMatchDest := sfRuleKey.Get(sfFiles[sfCur].rule.row, 0)
    SortFilesShowDests()
    SortFilesLooksLine()
}

; A folder as the user knows it: its path under the parent, else the full path.
SortFilesRel(folder) {
    global sfParent
    p := RTrim(sfParent, "\") "\"
    if (StrLen(folder) > StrLen(p) && SubStr(folder, 1, StrLen(p)) = p)
        return SubStr(folder, StrLen(p) + 1)
    return folder
}

; A name without its type (WfFileExt's rule: "Smith Jr. final" has none).
SortFilesStem(nm) {
    ext := WfFileExt(nm)
    return (ext != "") ? SubStr(nm, 1, StrLen(nm) - StrLen(ext) - 1) : nm
}

; Show the folder buttons (24 or fewer) or the Find box and list (more).
; A button click carries only its position and a list pick only its row, so
; once they are put on screen again the same button or row can stand for
; another folder: the settle time restarts here (see SortFilesAct), whoever
; calls this, and a click queued from before is not filed into the folder
; that now sits where theirs was. Typing in the Find box re-fills the list
; through SortFilesFilter alone and does NOT restart it: their own keystroke
; comes before their Enter, so Enter files the row the user sees picked (or the one
; row left), and a few letters then Enter at once must keep working.
SortFilesShowDests() {
    global sfDests, sfMatchDest, sfGridMax, sfCur, sfListMode, sfShownAt
    u := sfUi
    listMode := sfListMode
    done := (sfCur = 0)
    for k, b in u.btns {
        try b.Opt("-Default")
        if (!listMode && k <= sfDests.Length) {
            b.Text := sfDests[k].cap
            b.Visible := true
            b.Enabled := !done
        } else
            b.Visible := false
    }
    for c in [u.findLbl, u.find, u.here, u.list]
        c.Visible := listMode
    for c in [u.find, u.here, u.list]
        c.Enabled := !done
    if listMode {
        SortFilesFilter()               ; also decides whether Move Here is the Default
    } else {
        try u.here.Opt("-Default")
        if (!done && sfMatchDest && sfMatchDest <= sfDests.Length)
            try u.btns[sfMatchDest].Opt("+Default")
    }
    u.moveLbl.Value := sfDests.Length ? "Move it to:"
        : "Move it to:  there are no folders yet — click New Folder... to make one."
    sfShownAt := A_TickCount
}

; List mode: the rows whose name contains what is in the Find box (case
; ignored); the rule's folder is selected when it is in the list.
SortFilesFilter() {
    global sfRows, sfDests, sfMatchDest
    u := sfUi
    q := StrLower(Trim(u.find.Value))
    sfRows := [], items := []
    for i, d in sfDests
        if (q = "" || InStr(StrLower(d.name), q, true)) {
            sfRows.Push(i)
            items.Push(d.name)
        }
    u.list.Delete()
    if items.Length
        u.list.Add(items)
    if sfMatchDest
        for j, i in sfRows
            if (i = sfMatchDest) {
                u.list.Choose(j)
                break
            }
    SortFilesHereDefault()
}

; Move Here is the Default button (Enter files) only while a row is picked
; — by the user, by a rule, or because the Find box left a single row.
SortFilesHereDefault() {
    global sfRows, sfCur, sfListMode
    u := sfUi
    on := sfListMode && sfCur && (u.list.Value || sfRows.Length = 1)
    try u.here.Opt(on ? "+Default" : "-Default")
}

; "Looks like: W-2  (rule 3)" for the current file's rule, with whatever
; is in the "Inside that folder" box shown as part of the folder, so a value
; that changes every destination is always in sight.
SortFilesLooksLine() {
    global sfCur, sfFiles, sfMatchDest, sfDests, sfParent
    u := sfUi
    if (!sfCur || !sfMatchDest || sfMatchDest > sfDests.Length || !IsObject(sfFiles[sfCur].rule)) {
        u.looks.Value := ""
        return
    }
    d := sfDests[sfMatchDest]
    shown := d.name
    if (Trim(u.inside.Value) != "") {
        x := SortRulesDest(sfParent, d.cell, Trim(u.inside.Value))
        if (x.problem = "")
            shown := SortFilesRel(x.folder)
    }
    u.looks.Value := "Looks like: " shown "  (rule " sfFiles[sfCur].rule.row ")"
}

; Bring the window up to date for the current file (or the end).
SortFilesShow(openIt := true) {
    global sfCur, sfFiles, sfMatchDest, sfRuleKey, sfDests, sfOpened, sfShownAt
    u := sfUi
    if !sfCur {
        SortFilesDoneView()
        return
    }
    f := sfFiles[sfCur]
    SplitPath(f.path, &nm)
    u.fname.Value := nm
    for c in [u.open, u.each, u.name, u.inside, u.newF, u.skip, u.all, u.change, u.edit, u.reload, u.setup]
        c.Enabled := true
    head := "File " sfCur " of " sfFiles.Length
    if (u.head.Value != head) {
        u.find.Value := ""                  ; a new file starts with the whole list
        u.head.Value := ""                  ; the header comes back once the file is ready
    }
    i := sfCur
    if (openIt && u.each.Value && sfOpened != sfCur)
        SortFilesOpen(sfCur, true)
    note := SortFilesEvaluate(sfCur)
    if (sfCur != i)                         ; something else moved on meanwhile: it showed its own file
        return
    stem := SortFilesStem(nm)
    val := stem
    sfMatchDest := 0
    rule := f.rule
    if IsObject(rule)
        sfMatchDest := sfRuleKey.Get(rule.row, 0)
    if (sfMatchDest && rule.rename != "") {
        n := SortRulesNewName(rule.rename, stem)
        if (n.problem = "")
            val := n.name
    }
    u.name.Value := val
    SortFilesLooksLine()
    SortFilesShowDests()
    SortFilesAllButton()
    SortFilesPdfLine()
    if (note != "")
        SortFilesAdd(note)
    ; The caret in the Name box: Enter then means the Default (the rule's
    ; folder), never whichever button last had the focus.
    try u.name.Focus()
    ; Once more a moment later: when a dialog of this window has just closed
    ; (the pypdf offer, Sort By Rule, File Is Busy), Windows gives the focus
    ; back to whichever button had it before, and a focused push button takes
    ; over the Default look — Enter would then press THAT button.
    SetTimer(SortFilesRefocus, -150)
    sfShownAt := A_TickCount
    u.head.Value := head                    ; last: the window is ready for this file
}

SortFilesRefocus() {
    global sfCur, sfBusy, sfHwnd
    if (!sfCur || sfBusy)
        return
    try {
        if !DllCall("IsWindowEnabled", "ptr", sfHwnd)       ; one of its dialogs is up
            return
        if WinActive("ahk_id " sfHwnd)
            sfUi.name.Focus()
        SortFilesApplyDefault()
    }
}

; Put the Default look back where it belongs: the rule's folder button, or
; Move Here in list mode while a row is picked; nothing otherwise.
SortFilesApplyDefault() {
    global sfListMode, sfMatchDest, sfDests
    u := sfUi
    if sfListMode {
        SortFilesHereDefault()
        return
    }
    for k, b in u.btns
        if (k != sfMatchDest)
            try b.Opt("-Default")
    if (sfMatchDest && sfMatchDest <= sfDests.Length)
        try u.btns[sfMatchDest].Opt("+Default")
}

; After the last file: the summary, and only Undo and Close stay usable.
SortFilesDoneView() {
    global sfMatchDest, sfShownAt
    u := sfUi
    moved := 0, skipped := 0
    for f in sfFiles {
        if (f.state = "moved")
            moved += 1
        else if (f.state = "skipped")
            skipped += 1
    }
    u.head.Value := "All done — " moved " moved, " skipped " skipped."
    u.fname.Value := ""
    u.looks.Value := ""
    u.name.Value := ""
    sfMatchDest := 0
    for c in [u.open, u.each, u.name, u.inside, u.newF, u.skip, u.all, u.change, u.edit, u.reload, u.setup]
        c.Enabled := false
    SortFilesShowDests()
    u.undo.Enabled := true
    u.close.Enabled := true
    sfShownAt := A_TickCount
}

; Sort All Matches shows once any file still to do can be filed by rule
; without the user looking at it (see SortFilesByName).
SortFilesAllButton() {
    show := false
    for i, f in sfFiles
        if (f.state = "pending" && SortFilesByName(i)) {
            show := true
            break
        }
    sfUi.all.Visible := show
}

; The rule folder (index in sfDests) Sort All Matches may file file i into
; without asking about it one by one, else 0. Only a match on the file's
; NAME counts: words found inside a PDF can come from an attached copy or a
; letter quoting a form, so such a file is left for the user to look at. And a
; PDF whose words couldn't be read is left too when a rule on words comes
; before its name rule — that earlier rule might have been the right one.
SortFilesByName(i) {
    global sfFiles, sfRules, sfRuleKey, sfPhrases
    f := sfFiles[i]
    SplitPath(f.path, &nm)
    r := SortRulesMatch(sfRules, SortFilesStem(nm), f.hits, &how)
    if (!IsObject(r) || how != "name" || !(di := sfRuleKey.Get(r.row, 0)))
        return 0
    if (WfFileExt(nm) = "pdf" && sfPhrases.Length && !f.read)
        for q in sfRules {
            if (q = r)
                break
            if q.texts.Length
                return 0
        }
    return di
}

SortFilesPdfLine() {
    global sfPdfOn, sfPhrases
    off := (!sfPdfOn && sfPhrases.Length > 0)
    sfUi.pdfOff.Visible := off
    sfUi.setup.Visible := off
}

SortFilesRulesLine() {
    global sfRules, sfProblems
    n := sfRules.Length, p := sfProblems.Length
    t := (n = 0) ? "No rules yet." : n " rule" (n = 1 ? "" : "s") " in use."
    if p
        t .= "  " p " row" (p = 1 ? " has a problem." : "s have problems.")
    try sfUi.rules.Value := t
}

; Which rule file i matches, reading its PDF words first when a rule needs
; them (the first matching ROW wins, so text has to be known before names
; are trusted). Returns a sentence for the status line, or "".
SortFilesEvaluate(i) {
    global sfFiles, sfPdfOn, sfPhrases, sfOffered, sfRules
    f := sfFiles[i]
    SplitPath(f.path, &nm)
    note := ""
    isPdf := (WfFileExt(nm) = "pdf")
    if (!f.checked && isPdf && sfPhrases.Length && sfPdfOn) {
        before := SortFilesStatus()
        SortFilesSay("Reading the words inside the PDF…")
        hits := SortRulesPdfHits(f.path, sfPhrases, &st)
        SortFilesSay(before)
        switch st {
            case "ok":
                f.hits := hits, f.checked := true, f.read := true
            case "timed out", "failed":
                f.hits := "", f.checked := true
                note := "The words inside this PDF couldn't be read, so only its name was checked."
            case "no python":
                sfPdfOn := false
            case "needs pypdf":
                sfPdfOn := false
                if !sfOffered {
                    sfOffered := true
                    if (SortFilesOffer() && SortFilesInstall()) {
                        sfPdfOn := true
                        return SortFilesEvaluate(i)
                    }
                }
            default:
                f.checked := true
        }
    } else if (!isPdf || !sfPhrases.Length)
        f.checked := true
    f.rule := SortRulesMatch(sfRules, SortFilesStem(nm), f.hits)
    return note
}

; ============================================================
;  Actions
; ============================================================

; Every filing click decides WHERE in its own thread, as it is handled: the
; folder, the Name box and the "Inside that folder" box are read here and
; handed to the action, which runs a moment later from a timer. A keystroke
; or a pick that arrives right behind the click is handled before that timer,
; and must not change where the file goes or what it is called.

; Folder button k: the folder at that position NOW (the buttons are only
; ever put on screen by SortFilesShowDests, which restarts the settle time).
SortFilesGridClick(k, *) {
    global sfListMode, sfDests
    if (sfListMode || k > sfDests.Length)
        return SortFilesStale()
    d := sfDests[k]
    SortFilesAct(SortFilesFileTo, d.cell, d.disk, sfUi.name.Value, sfUi.inside.Value)
}

; Move Here, Enter while it is the Default, or a double-click on a row.
SortFilesHereClick() {
    global sfListMode
    if !sfListMode
        return SortFilesStale()
    SortFilesAct(SortFilesMoveHere, SortFilesHerePick(), sfUi.name.Value, sfUi.inside.Value)
}

; A click on a control that stands for no folder now (a folder button with
; no folder, Move Here while the folders are buttons: a click queued from
; before they changed) is ignored without a word — unless an action is
; running: then it is a click ignored because the window is busy, and is told
; like any other (SortFilesAct never starts an action while one runs).
SortFilesStale() {
    global sfBusy
    if sfBusy
        return SortFilesAct(SortFilesFileTo)
    SortFilesDone("dropped stale")
}

; List mode: the row picked — or, with nothing picked, the one row the Find
; box left — as an sfDests entry; else the sentence that asks for one, so a
; name typed and confirmed with Enter never lands in whatever folder is first.
SortFilesHerePick() {
    global sfRows, sfDests
    if !sfRows.Length
        return "No folder matches what is in the Find box."
    j := sfUi.list.Value
    if (!j || j > sfRows.Length) {
        if (sfRows.Length != 1)
            return "Pick a folder in the list first."
        j := 1
    }
    return sfDests[sfRows[j]]
}

; List mode: file into the row read when the click was handled.
SortFilesMoveHere(pick, nameText, inside) {
    global sfCur
    if !sfCur
        return
    if !IsObject(pick) {
        SortFilesSay(pick)
        return
    }
    SortFilesFileTo(pick.cell, pick.disk, nameText, inside)
}

; File the current file into `cell` (a folder under the parent, as the
; buttons and rules name it), under nameText inside `inside` (as the click
; read the Name box and the "Inside that folder" box; when not given, they
; are read now). disk = the folder's path when the button came from the disk
; listing ("" for a rule's folder not made yet, or a new one): that folder
; must still be there.
SortFilesFileTo(cell, disk := "", nameText := unset, inside := unset) {
    global sfCur, sfMsg
    if !sfCur
        return
    i := sfCur
    res := SortFilesMove(i, cell, IsSet(nameText) ? nameText : sfUi.name.Value, true, disk,
        IsSet(inside) ? inside : sfUi.inside.Value)
    if (res = "gone") {
        SortFilesSay(sfMsg)              ; the file stays; the buttons are brought up to date
        SortFilesRefreshDests()
        return
    }
    if (res = "refused") {
        SortFilesSay(sfMsg)              ; the file stays; nothing else changes
        return
    }
    SortFilesBuildDests()
    sfCur := SortFilesNext(i)
    SortFilesSay(sfMsg)
    SortFilesShow()
}

; ONE move of file i into <parent>\<cell>[\<inside>] under the name
; `nameText` (its own type always kept). interactive: a busy file gets the
; Try Again / Skip dialog; otherwise it is reported as "busy". disk: see
; SortFilesFileTo. inside = the "Inside that folder" text the caller read.
; Returns "ok", "skipped", "busy", "refused" or "gone" (that folder has
; disappeared), with the sentence for the status line in sfMsg.
; Never replaces a file; never deletes one; never makes again a folder that
; has gone missing since the window opened.
SortFilesMove(i, cell, nameText, interactive, disk, inside) {
    global sfFiles, sfParent, sfUndo, sfMsg
    f := sfFiles[i]
    a := FileExist(f.path)
    if (a = "" || InStr(a, "D")) {
        sfMsg := SortFilesGoneText()
        return "refused"
    }
    SplitPath(f.path, &cur)
    curDir := WfDirOf(f.path)
    ext := WfFileExt(cur)
    stem := SortFilesStem(cur)
    t := Trim(nameText)
    ; "Smith.pdf" typed for a PDF means the name Smith, not "Smith.pdf.pdf".
    if (ext != "" && StrLen(t) > StrLen(ext) + 1 && SubStr(t, -(StrLen(ext) + 1)) = "." ext)
        t := SubStr(t, 1, StrLen(t) - StrLen(ext) - 1)
    n := SortRulesNewName(t, stem)
    if (n.problem != "") {
        sfMsg := n.problem
        return "refused"
    }
    inside := Trim(inside)
    d := SortRulesDest(sfParent, cell, inside)
    if (d.problem != "") {
        sfMsg := d.problem
        return "refused"
    }
    ; Checked once more right before the disk is touched: only the
    ; normalised folder is ever used from here on.
    if ((tail := WfFolderProblem(d.folder, &folder)) != "") {
        sfMsg := "The folder to move it to isn't a valid folder — " tail "."
        return "refused"
    }
    final := n.name (ext != "" ? "." ext : "")
    ; Only the part BELOW an existing folder is ever made. A folder for
    ; sorted files that has been renamed, deleted or disconnected (a share
    ; that came back as another path) is not quietly made again, and
    ; neither is a folder button's folder: the file would go into an empty
    ; copy nobody looks in.
    if (SortFilesRel(folder) != folder && !DirExist(sfParent)) {
        sfMsg := "The folder for sorted files isn't there any more — pick it again with Change Folder."
        return "refused"
    }
    if (disk != "" && !DirExist(disk)) {
        sfMsg := "That folder isn't there any more — it may have been renamed or moved. The folders shown are up to date again."
        return "gone"
    }
    if !DirExist(folder) {
        if FileExist(folder) {
            sfMsg := "There is a file where that folder would go, so the folder couldn't be made."
            return "refused"
        }
        try DirCreate(folder)
        if !DirExist(folder) {
            sfMsg := "The folder couldn't be made."
            return "refused"
        }
    }
    if (final == cur && StrCompare(RTrim(WfFullPath(curDir), "\"), RTrim(WfFullPath(folder), "\")) = 0) {
        f.state := "moved"
        sfMsg := "It was already in " SortFilesRel(folder) "."
        return "ok"
    }
    loop {
        r := WfFileResult()
        WfFilePlace(f.path, folder, final, true, r)
        if r.ok
            break
        if SortFilesIsBusy(r.reason) {
            if !interactive {
                sfMsg := "It is open in another program."
                return "busy"
            }
            if SortFilesBusyDialog("Skip")
                continue
            f.state := "skipped"
            sfMsg := "Skipped — the file is still open in another program."
            return "skipped"
        }
        sfMsg := SortFilesMoveReason(r.reason)
        return "refused"
    }
    sfUndo.Push({i: i, from: r.newPath, backDir: curDir, backName: cur})
    f.path := r.newPath
    f.state := "moved"
    SplitPath(r.newPath, &got)
    sfMsg := (final == cur ? "Moved to " : "Renamed and moved to ") SortFilesRel(folder) "."
    if (got != final)
        sfMsg .= " A file with that name was already there, so a number was added."
    return "ok"
}

SortFilesGoneText() => "That file isn't there any more — it may have been moved or renamed."

; The engine's reason for a failed move, in plain words for the common
; Windows errors (the engine says "error N").
SortFilesMoveReason(reason) {
    if (reason = "")
        return "Windows wouldn't move the file."
    if (InStr(reason, "(error 2)") || InStr(reason, "(error 3)"))
        return SortFilesGoneText()
    if InStr(reason, "(error 206)")
        return "The folder path is too long for Windows — pick a shorter name or folder."
    return reason
}

; The engine's reasons for a file another program still holds.
SortFilesIsBusy(reason) {
    return InStr(reason, "open in another program") || InStr(reason, "Windows didn't allow")
}

; The next file still to do after i (then any earlier one), 0 when none.
SortFilesNext(i) {
    global sfFiles
    loop sfFiles.Length - i
        if (sfFiles[i + A_Index].state = "pending")
            return i + A_Index
    for j, f in sfFiles
        if (f.state = "pending")
            return j
    return 0
}

SortFilesSkip() {
    global sfCur, sfFiles
    if !sfCur
        return
    sfFiles[sfCur].state := "skipped"
    sfCur := SortFilesNext(sfCur)
    SortFilesSay("Skipped.")
    SortFilesShow()
}

; Put the most recently filed file back where it was, under its old name
; (a number is added if that name has been taken since). The file becomes
; the current one again.
SortFilesUndo() {
    global sfUndo, sfFiles, sfCur
    if !sfUndo.Length {
        SortFilesSay("There is nothing to put back.")
        return
    }
    rec := sfUndo[sfUndo.Length]
    a := FileExist(rec.from)
    if (a = "" || InStr(a, "D")) {
        sfUndo.Pop()
        SortFilesSay("That file isn't where it was filed any more, so it couldn't be put back.")
        return
    }
    ; The folder it came from is made again if it has gone: that path is
    ; exactly where the user selected the file, so putting it back there is what
    ; Undo promises. When even that fails, say so plainly.
    if !DirExist(rec.backDir)
        try DirCreate(rec.backDir)
    if !DirExist(rec.backDir) {
        SortFilesSay("The folder it came from couldn't be made again, so it wasn't put back.")
        return
    }
    loop {
        r := WfFileResult()
        WfFilePlace(rec.from, rec.backDir, rec.backName, true, r)
        if r.ok
            break
        if (SortFilesIsBusy(r.reason) && SortFilesBusyDialog("Cancel"))
            continue
        SortFilesSay(SortFilesIsBusy(r.reason) ? "It wasn't put back — the file is still open in another program."
            : (r.reason != "" ? r.reason : "Windows wouldn't move the file back."))
        return
    }
    sfUndo.Pop()
    f := sfFiles[rec.i]
    f.path := r.newPath
    f.state := "pending"
    sfCur := rec.i
    SplitPath(r.newPath, &got)
    SortFilesBuildDests()
    SortFilesSay("Put back." (got != rec.backName ? " A file with that name was there, so a number was added." : ""))
    SortFilesShow()
}

; File every file still to do whose NAME matches a rule (SortFilesByName),
; after one confirmation that says how many go where. A busy file is left
; for the user (counted); then the rest go on one by one. Files the user skipped are
; not touched.
SortFilesSortAll() {
    global sfFiles, sfCur, sfDests, sfMsg, sfParent
    keep := sfUi.name.Value, keepAt := sfCur
    before := SortFilesStatus()
    SortFilesSay("Checking the files…")
    plan := []
    for i, f in sfFiles {
        if (f.state != "pending")
            continue
        SortFilesEvaluate(i)
        if (di := SortFilesByName(i))
            plan.Push({i: i, di: di})
    }
    SortFilesSay(before)
    if !plan.Length {
        SortFilesSay("No file still to do matches a rule by its name.")
        SortFilesAllButton()
        return
    }
    ; Where they go, as the confirmation shows it (the "Inside" box included,
    ; read once: the moves below use the same text).
    inside := Trim(sfUi.inside.Value)
    counts := Map(), order := []
    for p in plan {
        x := SortRulesDest(sfParent, sfDests[p.di].cell, inside)
        where := (x.problem = "") ? SortFilesRel(x.folder) : sfDests[p.di].name
        if !counts.Has(where) {
            counts[where] := 0
            order.Push(where)
        }
        counts[where] += 1
    }
    if !SortFilesConfirmAll(plan.Length, order, counts) {
        SortFilesSay("Nothing was sorted.")
        return
    }
    sorted := 0, busy := 0, refused := 0
    SortFilesSay("Sorting by rule…")
    for p in plan {
        f := sfFiles[p.i]
        if (f.state != "pending")
            continue
        r := f.rule
        ; The file on screen goes under the name in the box (the rule's name,
        ; unless the user changed it); the others under the rule's own name.
        nameText := (p.i = keepAt) ? keep : (r.rename != "" ? r.rename : "{{file_name}}")
        res := SortFilesMove(p.i, sfDests[p.di].cell, nameText, false, sfDests[p.di].disk, inside)
        if (res = "ok")
            sorted += 1
        else if (res = "busy")
            busy += 1
        else
            refused += 1
    }
    left := 0
    for f in sfFiles
        if (f.state = "pending")
            left += 1
    SortFilesBuildDests()
    sfCur := SortFilesNext(0)
    msg := "Sorted " sorted " by rule. " left " left for you."
    if busy
        msg .= " " busy (busy = 1 ? " was" : " were") " open in another program."
    if refused
        msg .= " " refused " couldn't be filed by rule " Chr(0x2014) " file " (refused = 1 ? "it" : "them") " by hand."
    SortFilesSay(msg)
    SortFilesShow()
}

SortFilesNewFolder() {
    global sfCur, sfMsg
    if !sfCur
        return
    nm := SortFilesAskFolder()
    if (nm = "")
        return
    if (nm = Chr(1)) {
        SortFilesSay("Type a name for the new folder.")
        return
    }
    if (WfPathRootLen(nm) || SubStr(nm, 1, 1) = "\") {
        SortFilesSay("Type just the new folder's name — it is made inside the folder for sorted files.")
        return
    }
    SortFilesFileTo(nm)
}

SortFilesOpenNow() {
    if sfCur
        SortFilesOpen(sfCur)
}

; Open file i so the user can look at it: a read-only copy in its usual program
; (or counted, under the test seam). auto = opened because its turn came.
; The copy keeps the viewer's lock off the real file, so filing it never
; waits on a window the user would have to close by hand; read-only, so a change
; made in the viewer is not quietly saved into a copy that goes away.
SortFilesOpen(i, auto := false) {
    global sfOpened, sfSeam, sfFiles, sfViewDir
    sfOpened := i
    SplitPath(sfFiles[i].path, &nm)
    kind := SortFilesOpenKind(nm)
    ; When it opens by itself the status line already says what just
    ; happened ("Moved to W-2."), so the reason is added after it.
    tell := auto ? SortFilesAdd : SortFilesSay
    if (kind = "never") {
        tell("Not opened " Chr(0x2014) " this kind of file could run a program. Look at it in File Explorer instead.")
        return
    }
    if (auto && kind != "auto") {
        tell("Not opened by itself " Chr(0x2014) " click Open It to look at this kind of file.")
        return
    }
    view := sfViewDir "\" i "\" nm
    if !FileExist(view) {
        try {
            DirCreate(sfViewDir "\" i)
            FileCopy(sfFiles[i].path, view, 0)
            FileSetAttrib("+R", view)
        } catch {
            tell("A copy to look at couldn't be made " Chr(0x2014) " look at the file in File Explorer.")
            return
        }
    }
    if (sfSeam.OPEN != "") {
        SortFilesCount("open " i)
        return
    }
    try Run('"' view '"')
    catch {
        SortFilesSay("Windows has no program set up to open this kind of file.")
        return
    }
    SetTimer(SortFilesBack, -1500)
}

; How a file may be opened for a look: "auto" (a document type, opened as
; its turn comes), "ask" (only when the user clicks Open It) or "never" (a type
; Windows would RUN rather than show — an emailed "invoice.pdf.js" must not
; start because it was selected).
SortFilesOpenKind(nm) {
    ext := StrLower(WfFileExt(nm))
    if (ext = "")
        return "ask"
    run := " exe com bat cmd vbs vbe js jse wsf wsh msc lnk url hta scr msi msp mst reg ps1 psm1 psc1 "
        . "pif cpl jar appref-ms application gadget inf scf ahk ws vb chm settingcontent-ms library-ms "
    for e in StrSplit(EnvGet("PATHEXT"), ";")
        run .= StrLower(LTrim(Trim(e), ".")) " "
    if InStr(run, " " ext " ")
        return "never"
    docs := " pdf jpg jpeg png tif tiff gif bmp heic doc docx xls xlsx csv txt rtf msg eml "
    return InStr(docs, " " ext " ") ? "auto" : "ask"
}

; One line in the test seam's counter file, retried: a reader holding the
; file for a moment must not make a count go missing.
SortFilesCount(line) {
    global sfSeam
    loop 20 {
        try {
            FileAppend(line "`n", sfSeam.OPEN, "UTF-8")
            return
        }
        Sleep(50)
    }
}

; Bring the window back to the front once the viewer has opened, so the
; next spoken "click ..." reaches it — unless one of its dialogs is up.
SortFilesBack() {
    global sfHwnd
    try {
        if (WinExist("ahk_id " sfHwnd) && DllCall("IsWindowEnabled", "ptr", sfHwnd))
            WinActivate("ahk_id " sfHwnd)
    }
}

SortFilesEditRules() {
    global sfRulesPath, sfSeam
    made := SortRulesSeed(sfRulesPath)
    if !FileExist(sfRulesPath) {
        SortFilesSay("The rules sheet couldn't be made.")
        return
    }
    if (sfSeam.OPEN != "") {
        SortFilesCount("rules")
    } else {
        try Run('"' sfRulesPath '"')
        catch {
            SortFilesSay("The rules sheet couldn't be opened — open workflows\SortFiles.rules.csv in Excel.")
            return
        }
    }
    SortFilesSay((made ? "Made a new rules sheet with two examples and opened it." : "Opened the rules sheet.")
        . " Save it in Excel, then click Reload Rules.")
}

; Read the rules sheet (again): rules, their PDF phrases, the problem list.
SortFilesLoadRules() {
    global sfRules, sfPhrases, sfProblems, sfRulesPath, sfFiles
    r := SortRulesLoad(sfRulesPath)
    sfRules := r.rules
    sfProblems := r.problems
    sfPhrases := SortRulesTextPhrases(sfRules)
    for f in sfFiles
        f.checked := false, f.read := false, f.hits := "", f.rule := ""
    SortFilesRulesLine()
}

SortFilesReload() {
    global sfProblems, sfRules
    SortFilesLoadRules()
    SortFilesBuildDests()
    SortFilesSay("Rules reloaded — " sfRules.Length " rule" (sfRules.Length = 1 ? "" : "s") " in use.")
    SortFilesShow(false)
    if sfProblems.Length
        SortFilesProblemsDialog(sfProblems)
}

SortFilesChangeFolder() {
    global sfParent
    p := SortFilesPickParent(sfParent)
    if (p = "")
        return
    sfParent := p
    SortFilesBuildDests()
    SortFilesSay("Sorted files now go to the folder shown below.")
    SortFilesShow(false)
}

SortFilesSetUp() {
    global sfPdfOn, sfFiles
    if !SortFilesOffer()
        return
    if !SortFilesInstall()
        return
    sfPdfOn := true
    for f in sfFiles
        f.checked := false
    SortFilesSay("")
    SortFilesShow(false)
    SortFilesSay(sfPdfOn ? "It is set up — words inside PDFs are checked again."
        : "Python still couldn't run the PDF reader, so rules on words inside a PDF stay off.")
}

; The consented one-time pypdf install. True when it worked.
SortFilesInstall() {
    before := SortFilesStatus()
    SortFilesSay("Setting it up — this can take a minute…")
    ok := SortRulesPypdfInstall()
    SortFilesSay(before)
    if !ok
        SortFilesInfo("Python Is Needed", "It couldn't be set up",
            "Reading words inside PDFs needs Python 3 (free, from python.org). Install Python, "
            . "then click Set It Up again. Everything else in Sort Files works without it.", sfHwnd)
    return ok
}

; Close. While an action is still running (a PDF being read, a busy file
; being retried) it waits for that action to finish, so no temp file or
; half-done move is left behind.
SortFilesQuit() {
    global sfBusy, sfQuit, sfNotice
    if sfBusy {
        sfQuit := true
        sfNotice := false                   ; "try that again" means nothing once it is closing
        SortFilesSay("Closing as soon as this is done…")
        return
    }
    ExitApp()
}

; ============================================================
;  Dialogs (each one modal over the window, voice-clickable)
; ============================================================

SortFilesDialog(title, heading) {
    global sfHwnd
    d := Gui("+AlwaysOnTop" (sfHwnd ? " +Owner" sfHwnd : ""), title)
    d.SetFont("s10", "Segoe UI")
    d.MarginX := 20, d.MarginY := 16
    d.SetFont("s12 bold")
    d.AddText("xm", heading)
    d.SetFont("s10 norm")
    return d
}

SortFilesInfo(title, heading, text, owner := 0) {
    d := SortFilesDialog(title, heading)
    d.AddText("xm y+8 w440", text)
    b := d.AddButton("xm y+14 w120 h34 Default", "OK")
    b.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, owner)
}

; Shown when a move gave up on a file another program still holds. True =
; try again. second: "Skip" (filing) or "Cancel" (putting one back).
SortFilesBusyDialog(second) {
    retry := false
    d := SortFilesDialog("File Is Busy", "This file couldn't be moved")
    d.AddText("xm y+8 w440", "It is still open in another program — usually the window showing it. "
        . "Close that window, then click Try Again."
        . (second = "Skip" ? " Skip leaves the file where it is." : " Cancel leaves it where it is now."))
    bRetry := d.AddButton("xm y+14 w150 h34 Default", "Try Again")
    bOther := d.AddButton("x+8 w120 h34", second)
    bRetry.OnEvent("Click", (*) => (retry := true, d.Destroy()))
    bOther.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, sfHwnd)
    return retry
}

; Sort All Matches' one question before anything moves: how many files go
; into which folder. True = Sort Them.
SortFilesConfirmAll(n, order, counts) {
    ok := false
    lines := ""
    for where in order
        lines .= (A_Index > 1 ? "`r`n" : "") where ":  " counts[where]
    d := SortFilesDialog("Sort By Rule", "Sort " n " file" (n = 1 ? "" : "s") " by rule?")
    hint := d.AddText("xm y+6 w480", "These files match a rule by their name and go into these folders:")
    ed := d.AddEdit("xm y+8 w480 r6 ReadOnly -Wrap +VScroll", lines)
    d.AddText("xm y+8 w480", "A file that matched only by words inside a PDF is left for you to look at, one at a time.")
    bYes := d.AddButton("xm y+14 w150 h34 Default", "Sort Them")
    bNo := d.AddButton("x+8 w110 h34", "Cancel")
    bYes.OnEvent("Click", (*) => (ok := true, d.Destroy()))
    bNo.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, sfHwnd, hint, bYes)
    return ok
}

; The new folder's name: the text typed, Chr(1) for an empty name, "" when
; the user cancelled.
SortFilesAskFolder() {
    out := ""
    d := SortFilesDialog("New Folder", "New folder")
    hint := d.AddText("xm y+6 w440", "It is made in the folder for sorted files, and this file goes into it.")
    ed := d.AddEdit("xm y+10 w440 r1")
    bOk := d.AddButton("xm y+14 w190 h34 Default", "Make It and Move")
    bNo := d.AddButton("x+8 w110 h34", "Cancel")
    bOk.OnEvent("Click", (*) => (out := (Trim(ed.Value) = "" ? Chr(1) : Trim(ed.Value)), d.Destroy()))
    bNo.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, sfHwnd, hint, ed)
    return out
}

; The one-time pypdf offer (the same component Split Pages uses).
SortFilesOffer() {
    ok := false
    d := SortFilesDialog("One-Time Setup", "One-time setup")
    d.AddText("xm y+8 w440", "Reading words inside PDFs needs a small free component (pypdf, ~2 MB). "
        . "Install it now? This downloads once from the official Python package index.")
    bYes := d.AddButton("xm y+14 w150 h34 Default", "Install")
    bNo := d.AddButton("x+8 w110 h34", "Not Now")
    bYes.OnEvent("Click", (*) => (ok := true, d.Destroy()))
    bNo.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, sfHwnd)
    return ok
}

; The rows of the rules sheet that were left out, by row number.
SortFilesProblemsDialog(problems) {
    text := ""
    for p in problems
        text .= (A_Index > 1 ? "`r`n" : "") p
    d := SortFilesDialog("Rule Problems", "Some rows of the rules sheet were left out")
    hint := d.AddText("xm y+6 w480", "The other rules still work. Fix these rows in Excel, save, then click Reload Rules.")
    ed := d.AddEdit("xm y+10 w480 r8 ReadOnly -Wrap +VScroll +HScroll", text)
    b := d.AddButton("xm y+14 w120 h34 Default", "OK")
    b.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, sfHwnd, hint, b)
}
