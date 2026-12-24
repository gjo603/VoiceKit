#Requires AutoHotkey v2.0
#SingleInstance Force
; ============================================================
;  Workflow Studio — build, record, test and save multi-step
;  workflows in a dialog. No code required.
;
;  Open it by voice:  "open workflow studio"
;  (or: New Automation -> Record My Steps)
;
;  Record captures what you actually do:
;    - window switches            -> Focus steps
;    - clicks (double/right too)  -> Click steps, stored by the
;      clicked element's on-screen NAME (button caption, link,
;      file name) AND the spot clicked, which tells playback
;      which of several same-named things it was and where in it
;    - double-clicking a file in Explorer -> "Open <full path>"
;    - typing                     -> editable Type-text steps
;    - special keys / shortcuts   -> Press-keys steps
;  While recording, the Studio hides and a small REC bar floats
;  bottom-left; finish with its Stop button, by voice ("click
;  stop"), or with Ctrl+Alt+Shift+X.
;
;  Then Test plays it, and Save makes it a voice command:
;  "open <name>". Reopen the Studio any time to edit.
;
;  Typing into a password box VoiceKit recognises is not
;  recorded: the take gets an "ask" step instead, and the workflow
;  asks for the password when it runs. A box counts when Windows
;  marks it as one or when its name says password, passcode,
;  passphrase or PIN; typing again into the box of the last
;  password (after a click in it, or on its "show password" eye)
;  goes on with that same password. It can't tell in a Remote
;  Desktop or Citrix window, a Java program, a custom-drawn box, or
;  when a password manager types — there the keystrokes ARE
;  recorded, so don't type a real password there while recording.
;  The same goes for a page that moves the focus into a password
;  box by itself in the middle of typing: the focus is read once,
;  when a burst of typing starts (a click, Tab or a 1.5 s pause
;  before the password starts a new burst, and is safe).
; ============================================================
; No key history: AutoHotkey otherwise keeps the last keys pressed (the
; KeyHistory window, A_PriorKey) in memory, password keys included.
KeyHistory(0)
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
; What happens to a take at Stop: downloads become file steps (RecFiles),
; recording noise goes (RecTidy), and the Recording Finished dialog asks what
; changes each run (RecReview). They need the three includes above.
#Include "%A_ScriptDir%\..\lib\RecFiles.ahk"
#Include "%A_ScriptDir%\..\lib\RecTidy.ahk"
#Include "%A_ScriptDir%\..\lib\RecReview.ahk"

CoordMode("Mouse", "Screen")

root := RegExReplace(A_ScriptDir, "\\[^\\]+$")
EnsureDir(root "\workflows")
; Self-heal the Start Menu entry so "open workflow studio" works even on
; installs made before this feature existed.
EnsureVoiceShortcut(VoiceShortcutName("WorkflowStudio"), A_ScriptFullPath)

; ---- state ----
steps := []             ; array of [type, paramA, paramB, paramC]
currentPhrase := ""     ; name of the loaded workflow ("" = new)
dirty := false
recording := false
recLastHwnd := 0
recLastCrit := ""
dialogOpen := false
prevIndex := 1
ddlMap := Map()         ; DDL display text -> steps-file base name
ih := ""                ; InputHook while recording
typedBuf := ""          ; keystrokes waiting to become a Type step
lastCharTick := 0
lastClick := {tick: 0, x: 0, y: 0, idx: 0}
recDragPend := 0        ; set on left-button-down (the just-recorded click step +
                        ; press point); button-up turns it into a drag step if
                        ; the mouse travelled far enough — see RecDragEnd
recMaxed := Map()       ; window crits already maximize-handled this take
recStartCount := 0      ; steps.Length when recording started (for the stop summary)
recLastAct := 0         ; tick of the last captured input — the pause-capture anchor
recSuppress := false    ; true while the recorder itself is typing (an ask step's
                        ; practice answer) — RecChar/RecKeyDown ignore that input
recWarmed := Map()      ; browser windows whose accessibility was woken this take
recMeta := []           ; one {tick, hwnd} per step of THIS take, in step order:
                        ; when its input happened and the window it went to
                        ; (RecPush keeps the two in step; see RecFinishTake)
recStartTick := 0       ; A_TickCount when this take began (the Studio hid)
recStopping := false    ; true while StopRecording writes the last typing down
recFiles := ""          ; this take's watch on the Downloads folder (RecFilesBegin), or ""
recSawSaveAs := false   ; a browser's Save As box came up during this take
recPollTicks := 0       ; RecTick calls this take; the download poll runs on
recPollEvery := 4       ; every recPollEvery-th one (40 once a poll was slow)
recLabelHwnd := 0       ; the ask / collect label dialog while it is up, else 0
recPendingName := ""    ; a name typed in Recording Finished that hasn't been saved yet
recPwBurst := 0         ; while typing goes into a password box: the tick of its last
                        ; character (what was typed is never kept), else 0
recPwBox := ""          ; the box of this take's last password burst, so typing that
                        ; comes back to it goes on with the same password (RecPwBegin):
                        ; {win, ctrl, classic, el, rect, idx, name} - its top-level
                        ; window, the focused control, whether that is a classic edit,
                        ; the UIA element and its screen rectangle (a UIA box), and the
                        ; index and name of the ask step its burst pushed (idx 0 while
                        ; that burst is still being typed). Never anything typed.
recPwSame := false      ; the burst going on continues recPwBox's ask: no new step at its end
recReviewing := false   ; true while Recording Finished is up (nothing may start a take)
recFilesSkipped := false ; this take's Downloads folder is on a network drive: not watched
; The options (OptionsDialog), filled from logs\settings.ini by LoadSettings.
optCloseTabs := 0       ; "Close browser tabs before recording"
optMaxWins := 1         ; "Maximize windows while recording"
optCoordsOnly := 0      ; "Record clicks by position only" (this session only)
optRawInput := 0        ; "Record raw input only"
optJitter := 1          ; "Vary click positions slightly when running"

; Advanced if/else/endif entries live at the END so they're never the default
; and don't clutter ordinary recording. The four "if" rows all save as type
; "if"; typeConds carries the condition kind (paramC of the step).
; The "Wait until …" rows all save as type "waitfor" and share their condition
; vocabulary with the "if" rows below — anything testable is also waitable.
; The three file rows (waitfile / renamefile / movefile, 2026-11-10) sit just
; above the if-block: ordinary steps, but never a sensible default.
; The three arrays are PARALLEL — same length, same order;
; tests\studio-steps-selftest.ahk lifts them and checks it.
; They sit next to the dumb millisecond Wait on purpose: someone hunting for
; "wait" should see the versions that don't need a guessed number.
typeIds    := ["focus", "run", "waitwin", "wait"
             , "waitfor", "waitfor", "waitfor", "waitfor", "waitfor"
             , "text", "fill", "ask", "keys", "click", "dblclick", "rclick", "hover", "drag", "move", "close"
             , "collect", "collect", "set", "capture", "module"
             , "waitfile", "renamefile", "movefile"
             , "if", "if", "if", "if", "if", "if", "else", "endif"]
typeConds  := ["", "", "", ""
             , "elementexists", "elementnotexists", "winnotexists", "textvisible", "clipboardchanged"
             , "", "", "", "", "", "", "", "", "", "", ""
             , "", "elem", "", "", ""
             , "", "", ""
             , "winexists", "winnotexists", "elementexists", "elementnotexists"
             , "textvisible", "textnotvisible", "", ""]
typeLabels := ["Focus window (launch it if needed)"
             , "Open app / file / website"
             , "Wait for a window to appear"
             , "Wait (pause for milliseconds, or a random range like 600-1400)"
             , "Wait until something appears on screen"
             , "Wait until something disappears from screen"
             , "Wait until a window closes"
             , "Wait until some text appears on screen"
             , "Wait until something new is copied (clipboard)"
             , "Type text"
             , "Fill in a box by its label (types the value, then checks it took)"
             , "Ask me for input (asks before the run; types the answer here)"
             , "Press keys (e.g. {Enter}, ^s)"
             , "Left-click something in a window (by its name)"
             , "Double-click something in a window"
             , "Right-click something in a window"
             , "Hover over something in a window (reveals menus / tooltips)"
             , "Drag the mouse (press, move, release — e.g. select part of the screen)"
             , "Position window (left / right / top / bottom / max)"
             , "Close window"
             , "Collect the selected text (saves it to the workflow's sheet)"
             , "Collect what's in a named box (saves it to the workflow's sheet)"
             , "Set a value (reuse it anywhere later as {{name}})"
             , "Run a command and save its output"
             , "Run a hotkey module and wait for it to finish"
             , "Wait for a new file (a download)"
             , "Rename a file"
             , "Move a file to a folder"
             , "— If a window IS open …"
             , "— If a window is NOT open …"
             , "— If something IS on screen …"
             , "— If something is NOT on screen …"
             , "— If some text IS on screen …"
             , "— If some text is NOT on screen …"
             , "— Otherwise (else) …"
             , "— End if"]

; ---- click capture + stop hotkey (active only while recording) ----
#HotIf recording
~*LButton:: RecClick("L")
~*LButton up:: RecDragEnd()  ; a press that travels before releasing becomes a Drag step
~*RButton:: RecClick("R")
^!+h:: RecHover()           ; mark a hover point (menus/tooltips can't be clicked)
^!+i:: RecAskInput()        ; mark an ask-for-input point (label it; playback asks up front)
^!+c:: RecCollect()         ; mark a collect point (select text first; playback copies it to the sheet)
^!+x:: StopRecording(true)  ; backup stop — works even if the REC bar is covered
#HotIf

; ---- main window ----
; Layout: a header (which workflow), the step list, a compact toolbar
; for editing steps, then a prominent row for the three actions that
; matter (Record / Test / Save). Every button keeps a real word in its
; caption so Voice Access can still click it ("click record", etc.);
; the leading glyph is decoration only. See lib\Theme.ahk for the look.
g := Gui("+AlwaysOnTop", "Workflow Studio")
g.SetFont("s10", "Segoe UI")
g.MarginX := 16, g.MarginY := 14
g.AddText("xm ym+6", "Workflow:")
ddl := g.AddDropDownList("x+10 yp-4 w468", [])
btnDel := g.AddButton("x+10 yp-1 w120", "Delete")

lv := g.AddListView("xm y+14 w720 r13 -Multi Grid NoSortHdr NoSort", ["#", "Step"])

g.SetFont("s9")
btnAdd  := g.AddButton("xm y+10 w96 h30",  "＋  Add")
btnEdit := g.AddButton("x+6 w96 h30",      "✎  Edit")
btnRem  := g.AddButton("x+6 w112 h30",     "✕  Remove")
btnUp   := g.AddButton("x+22 w96 h30",     "↑  Up")
btnDown := g.AddButton("x+6 w96 h30",      "↓  Down")

; The five options live behind the Options button (OptionsDialog), so the
; main window holds only what is used every time.
g.SetFont("s11")
btnRec  := g.AddButton("xm y+14 w200 h44 Default", "●  Record (F9)")   ; Default: Enter starts recording
btnTest := g.AddButton("x+10 w120 h44",   "▶  Test")
btnSave := g.AddButton("x+10 w160 h44",   "🖫  Save")
; "and Close" spelled out, not "&" — an ampersand in a button caption is a
; keyboard-mnemonic marker, and the caption IS what Voice Access matches on.
btnSaveClose := g.AddButton("x+10 w210 h44", "🖫  Save and Close")

g.SetFont("s9")
statusBar := g.AddText("xm y+14 w560 h30", "")
btnOptions := g.AddButton("x+8 yp w80 h30", "Options")
btnHelp := g.AddButton("x+8 yp w64 h30", "Help")

; ---- floating REC bar (shown while recording) ----
recBar := Gui("+AlwaysOnTop +ToolWindow -Caption +Border")
recBar.MarginX := 14
recBar.MarginY := 11
recBar.SetFont("s10 bold cRed", "Segoe UI")
recBar.AddText("ym", "●  REC")
recBar.SetFont("s10 norm", "Segoe UI")
recNote := recBar.AddText("x+12 yp w340 r2", "Recording...")   ; two lines: the password note needs both
recCount := recBar.AddText("x+8 yp w70 Right", "0 steps")
recBar.SetFont("s11 bold", "Segoe UI")
btnStop := recBar.AddButton("x+12 yp-8 w120 h36 Default", "■  Stop Recording")
btnStop.OnEvent("Click", (*) => StopRecording(true))
recBar.SetFont("s10 norm", "Segoe UI")
ThemeBar(recBar, recNote, recCount, btnStop)   ; keep the "REC" label red — set at build time above

ddl.OnEvent("Change", PickWorkflow)
btnDel.OnEvent("Click", DeleteWorkflow)
lv.OnEvent("DoubleClick", EditStep)
btnAdd.OnEvent("Click", AddStep)
btnEdit.OnEvent("Click", EditStep)
btnRem.OnEvent("Click", RemoveStep)
btnUp.OnEvent("Click", MoveUp)
btnDown.OnEvent("Click", MoveDown)
btnRec.OnEvent("Click", (*) => StartRecording())
btnTest.OnEvent("Click", TestRun)
btnSave.OnEvent("Click", (*) => SaveWorkflow())
btnSaveClose.OnEvent("Click", (*) => SaveWorkflow(true))
btnOptions.OnEvent("Click", OptionsDialog)
btnHelp.OnEvent("Click", ShowHelp)
g.OnEvent("Close", CloseStudio)

; ---- keys while the main Studio window is active ----
; (scoped by hwnd so they never fire on a dialog, MsgBox, or edit field;
; note the main window itself has no text inputs — if one is ever added,
; Del must move to an LVN_KEYDOWN notify so it can't eat typed input)
; ...and only while it takes input: a modal dialog over it (Recording
; Finished, Add Step) disables it, and F9 or Del must not reach the steps
; behind that dialog's back.
#HotIf WinActive("ahk_id " g.Hwnd) && DllCall("IsWindowEnabled", "ptr", g.Hwnd)
F9:: StartRecording()
Del:: RemoveStep()       ; same as the Remove button — acts on the selected row
NumpadDel:: RemoveStep()
#HotIf

RefreshWorkflowList()
NewWorkflowState()
LoadSettings()
ThemeApply(g, statusBar)
g.Show()
btnRec.Focus()           ; land on Record so pressing Enter starts recording
recovered := OfferRecovery()   ; restore an interrupted recording, if any
if (A_Args.Length >= 1) {
    if (StrLower(A_Args[1]) = "/record") {
        ; "Record My Steps" (macro / hotkey): jump straight into recording a
        ; new workflow. Recovery still wins — auto-recording on top of just-
        ; recovered steps would append to them behind the user's back.
        if recovered
            SB("Recovered steps kept — click Record when you're ready to add more.")
        else
            StartRecording()
    } else if recovered
        SB("Recovered steps kept — the file passed on the command line was not loaded.")
    else
        LoadStartupFile(A_Args[1])
}

; ============================================================
;  Workflow list / load / new
; ============================================================
RefreshWorkflowList(selectDisplay := "") {
    global ddl, ddlMap, root, prevIndex
    ddlMap := Map()
    items := ["New workflow..."]
    Loop Files root "\workflows\*.steps.txt" {
        base := StrReplace(A_LoopFileName, ".steps.txt")
        disp := SpaceOut(base)
        ddlMap[disp] := base
        items.Push(disp)
    }
    ddl.Delete()
    ddl.Add(items)
    pick := 1
    for i, it in items
        if (it = selectDisplay)
            pick := i
    ddl.Choose(pick)
    prevIndex := pick
}

PickWorkflow(*) {
    global ddl, ddlMap, dirty, prevIndex
    if (ddl.Value = prevIndex)
        return
    if (dirty && !ConfirmDiscard()) {
        ddl.Choose(prevIndex)
        return
    }
    prevIndex := ddl.Value
    sel := ddl.Text
    if ddlMap.Has(sel)
        LoadWorkflow(ddlMap[sel])
    else
        NewWorkflowState()
}

LoadWorkflow(base) {
    global steps, currentPhrase, dirty, root
    steps := WorkflowLoad(root "\workflows\" base ".steps.txt")
    currentPhrase := SpaceOut(base)
    dirty := false
    RefreshLV()
    SB("Loaded '" currentPhrase "' — " steps.Length " steps. Say `"open " currentPhrase "`" to run it any time.")
}

NewWorkflowState() {
    global steps, currentPhrase, dirty, recPendingName
    steps := []
    currentPhrase := ""
    recPendingName := ""
    dirty := false
    RefreshLV()
    SB("New workflow — click Record and just do the thing, or build it up with Add.")
}

; Open the Studio "on" a file passed as a command-line argument:
;   - a saved workflow's own steps file -> load it as that workflow
;     (the Voice Kit home window's Edit button does this);
;   - any other steps file (the AI draft that New Automation writes to
;     logs\ai-draft.steps.txt) -> load as an unsaved draft for review.
; Never auto-saves either way — Save stays a deliberate act.
LoadStartupFile(path) {
    global root, steps, currentPhrase, dirty
    if !FileExist(path)
        return
    if (RegExMatch(path, "i)\\workflows\\([^\\]+)\.steps\.txt$", &m)
        && FileExist(root "\workflows\" m[1] ".steps.txt")) {
        RefreshWorkflowList(SpaceOut(m[1]))
        LoadWorkflow(m[1])
        return
    }
    loaded := WorkflowLoad(path)
    if !loaded.Length
        return
    steps := loaded
    currentPhrase := ""
    dirty := true
    RefreshLV()
    SB("AI draft loaded (" steps.Length " steps) — review each one, click Test, then Save to make it a voice command.")
}

; ============================================================
;  Step list editing
; ============================================================
RefreshLV() {
    global lv, steps
    lv.Delete()
    depth := 0
    for i, s in steps {
        t := s[1]
        shown := (t = "else" || t = "endif") ? Max(0, depth - 1) : depth   ; dedent else/endif
        indent := ""
        Loop shown
            indent .= "      "
        desc := WfDesc(s)
        if ((t = "click" || t = "dblclick" || t = "rclick" || t = "hover" || t = "drag") && s[3] = "" && s[4] != "")
            desc .= "      ⚠ by position only — may break if the window moves"
        lv.Add(, i, indent desc)
        if (t = "if")
            depth += 1
        else if (t = "endif")
            depth := Max(0, depth - 1)
    }
    lv.ModifyCol(1, 44)
    lv.ModifyCol(2, 656)
}

SelectedRow() {
    global lv
    return lv.GetNext(0)
}

AddStep(*) {
    global steps, dirty, lv
    ; Where the step will go is known BEFORE the dialog opens: it offers
    ; only the values defined above that point.
    r := SelectedRow()
    idx := r ? r + 1 : steps.Length + 1
    st := StepDialog(, idx - 1)
    if !IsObject(st)
        return
    steps.InsertAt(idx, st)
    dirty := true
    RefreshLV()
    lv.Modify(idx, "Select Focus Vis")
    SB("Added step " idx " of " steps.Length ". New steps insert after the selected row.")
}

EditStep(*) {
    global steps, dirty, lv
    r := SelectedRow()
    if !r {
        SB("Select a step first (click its row).")
        return
    }
    st := StepDialog(steps[r], r - 1)
    if !IsObject(st)
        return
    steps[r] := st
    dirty := true
    RefreshLV()
    lv.Modify(r, "Select Focus Vis")
    SB("Updated step " r ".")
}

RemoveStep(*) {
    global steps, dirty, lv
    r := SelectedRow()
    if !r {
        SB("Select a step first (click its row).")
        return
    }
    steps.RemoveAt(r)
    dirty := true
    RefreshLV()
    if steps.Length
        lv.Modify(Min(r, steps.Length), "Select Focus Vis")
    SB("Removed step " r ".")
}

MoveUp(*) {
    global steps, dirty, lv
    r := SelectedRow()
    if (r <= 1) {
        SB(r ? "Already at the top." : "Select a step first.")
        return
    }
    tmp := steps[r - 1]
    steps[r - 1] := steps[r]
    steps[r] := tmp
    dirty := true
    RefreshLV()
    lv.Modify(r - 1, "Select Focus Vis")
}

MoveDown(*) {
    global steps, dirty, lv
    r := SelectedRow()
    if (!r || r >= steps.Length) {
        SB(r ? "Already at the bottom." : "Select a step first.")
        return
    }
    tmp := steps[r + 1]
    steps[r + 1] := steps[r]
    steps[r] := tmp
    dirty := true
    RefreshLV()
    lv.Modify(r + 1, "Select Focus Vis")
}

; ============================================================
;  Add / Edit step dialog
; ============================================================
; above = how many steps sit above the new/edited step (-1 = all of them):
; the Insert Value list and the file-box prefill only offer what exists there.
StepDialog(existing := "", above := -1) {
    global g, dialogOpen, typeIds, typeLabels, typeConds, steps
    dialogOpen := true
    result := ""
    preservedC := (IsObject(existing) && existing.Length >= 4) ? existing[4] : ""
    isNew := !IsObject(existing)
    autoA := ""          ; what UpdateFields last prefilled into edA (replaced on a type change)
    lastBox := ""        ; the value box that last had the focus — where Insert Value goes
    valTokens := []      ; the {{tokens}} behind the Insert Value drop-down's items

    d := Gui("+AlwaysOnTop +Owner" g.Hwnd, IsObject(existing) ? "Edit Step" : "Add Step")
    d.SetFont("s10", "Segoe UI")
    d.AddText("xm", "Action:")
    dt := d.AddDropDownList("xm w480", typeLabels)
    laA := d.AddText("xm y+12 w480", "")
    edA := d.AddEdit("xm w480")
    ddMod := d.AddDropDownList("xp yp w480")   ; module steps: the isolated modules, in edA's place
    laB := d.AddText("xm y+10 w480", "")
    edB := d.AddEdit("xm w480")
    laT := d.AddText("xm y+10 w480", "")        ; timeout — "Wait until …" rows only
    edT := d.AddEdit("xm w120")
    ; movefile's create flag: one native, captioned box in edT's place (a
    ; voice user says "click Create the folder if it's missing").
    ; Same box as edT (xp yp hp), so the rows below don't move.
    chkCreate := d.AddCheckBox("xp yp w480 hp Hidden","Create the folder if it's missing")
    btnGrab := d.AddButton("xm y+12 w210", "Grab a Window (3 sec)")
    btnPick := d.AddButton("x+8 w210", "Pick element (3 sec)")
    btnBrowse := d.AddButton("xm yp w180", "Browse for File...")   ; same row; shown only for 'run'
    btnSpot := d.AddButton("xm y+8 w210", "Pick a spot (3 sec)")   ; click a POSITION, no name needed
    laC := d.AddText("xm y+6 w480", "")                            ; the picked spot, dimmed
    laVars := d.AddText("xm y+2 w480 r2", "")                      ; values usable here, dimmed
    ; Insert Value (2026-11-10): typing {{double braces}} by voice is very
    ; hard, so every value a step can use is a pick in a native drop-down
    ; plus one captioned button. Hidden for types with no value field.
    ddVal := d.AddDropDownList("xm y+6 w340")
    btnIns := d.AddButton("x+8 yp-1 w132", "Insert Value")
    btnOK := d.AddButton("xm y+14 w120 Default", "OK")
    btnCancel := d.AddButton("x+8 w120", "Cancel")

    ; The dim hint above the Insert Value row. It used to LIST the values
    ; (two lines, and every one of them had to be typed with braces); the
    ; drop-down offers them now (2026-11-10), so the hint says how to use it.
    ; Blank when the row is hidden (no field of this type takes values).
    ShowVarHint(t, rowShown) {
        if !rowShown {
            laVars.Text := ""
            return
        }
        ; Two lines at most, each short enough for the box at any DPI
        ; (2026-11-10: a longer first sentence wrapped and pushed the
        ; command-line note out of sight).
        laVars.Text := "Pick a value below, then click Insert Value."
            . ((t = "capture" || t = "run")      ; command lines: WfSubst quotes the selection
                ? "`nThe selected file comes quoted here; quote folders yourself."
                : "")
    }

    ; The value boxes of type t that are on show now — the Insert Value
    ; targets. WfSubstFieldIdx is the engine's list of substituted fields
    ; (2 = paramA in edA, 3 = paramB in edB, 4 = paramC, which only fill
    ; substitutes, in edT); a hidden box (a collect of the selection has no
    ; box name) is no target.
    ValueBoxes(t) {
        boxes := []
        for fieldIdx in WfSubstFieldIdx(t) {
            box := (fieldIdx = 2) ? edA : (fieldIdx = 3) ? edB : edT
            if box.Visible
                boxes.Push(box)
        }
        return boxes
    }

    ; Fill the Insert Value drop-down for type t; true when the row is shown.
    ShowValueRow(t) {
        valTokens := []
        items := []
        if ValueBoxes(t).Length {
            for v in WfValueChoices(steps, above, t) {
                items.Push(v.label)
                valTokens.Push(v.token)
            }
        }
        ddVal.Delete()
        if items.Length {
            ddVal.Add(items)
            ddVal.Choose(1)
        }
        ddVal.Visible := btnIns.Visible := (items.Length > 0)
        return items.Length > 0
    }

    ; Put the picked value's {{token}} where the caret was in the value box
    ; that last had the focus. The Edit keeps its selection while the
    ; drop-down and the button have the focus, so EM_GETSEL still reports
    ; it. When no value box of this type has had the focus yet, the token
    ; goes at the END of the LAST value box on show — never into the
    ; prefilled file box of a new Rename/Move (2026-11-10: picking a value
    ; and clicking Insert Value turned {{Download}} into
    ; {{date}}{{Download}}). {{file_name}} exists only in a rename's new
    ; name, so it always goes there. "a new value I'll type each time..."
    ; (token "") asks for the value's name first (NewValueDialog).
    InsertValue(*) {
        choice := ddVal.Value
        if (!choice || choice > valTokens.Length)
            return
        tok := valTokens[choice]
        t := typeIds[dt.Value]
        boxes := ValueBoxes(t)
        if !boxes.Length
            return
        if (tok = "") {
            nm := NewValueDialog(d)
            if (nm = "")
                return
            tok := "{{" nm "}}"
        }
        box := "", atEnd := false
        if (tok = "{{file_name}}" && t = "renamefile")
            box := edB
        else
            for bx in boxes
                if (IsObject(lastBox) && bx.Hwnd = lastBox.Hwnd)
                    box := bx
        if !IsObject(box)
            box := boxes[boxes.Length], atEnd := true
        selS := Buffer(4, 0), selE := Buffer(4, 0)
        if atEnd
            NumPut("UInt", StrLen(box.Value), selS), NumPut("UInt", StrLen(box.Value), selE)
        else
            try SendMessage(0xB0, selS.Ptr, selE.Ptr, box)      ; EM_GETSEL
        r := WfInsertToken(box.Value, NumGet(selS, "UInt"), NumGet(selE, "UInt"), tok)
        box.Value := r.text
        try {
            box.Focus()
            SendMessage(0xB1, r.caret, r.caret, box)            ; EM_SETSEL: caret after the token
        }
        lastBox := box
    }

    ; A type change: lay the fields out (UpdateFieldsInner), then — for a NEW
    ; step only — prefill the first box: a renamefile/movefile's file with
    ; the nearest waitfile name above ({{Download}}) or {{selected_file}}, a
    ; waitfile's name with "Download". A prefill replaces only an empty box
    ; or the previous prefill, never what the user typed. Then the hint and
    ; the Insert Value row.
    UpdateFields(*) {
        UpdateFieldsInner()
        t := typeIds[dt.Value]
        if isNew {
            want := (t = "renamefile" || t = "movefile") ? WfFileBoxPrefill(steps, above)
                : (t = "waitfile") ? WfWaitfileNamePrefill(steps) : ""
            if (edA.Value = "" || edA.Value == autoA) {
                edA.Value := want
                autoA := want
            }
        }
        ShowVarHint(t, ShowValueRow(t))
    }

    ; Element/text conditions need something to look FOR; the window ones don't.
    CondNeedsElem(cond) {
        return cond = "elementexists" || cond = "elementnotexists"
            || cond = "textvisible" || cond = "textnotvisible"
    }
    CondIsText(cond) {
        return cond = "textvisible" || cond = "textnotvisible"
    }

    UpdateFieldsInner() {
        t := typeIds[dt.Value], cond := typeConds[dt.Value]
        laT.Visible := edT.Visible := false      ; only the "Wait until" rows use it
        edT.Move(, , 120)                        ; fill widens it for its value
        ddMod.Visible := false                   ; only the module step uses it
        chkCreate.Visible := false               ; only movefile uses it
        btnBrowse.Text := "Browse for File..."   ; waitfile/movefile pick a folder instead
        ; else / endif are block markers — no fields at all.
        if (t = "else" || t = "endif") {
            laA.Visible := edA.Visible := laB.Visible := edB.Visible := false
            btnGrab.Visible := btnPick.Visible := btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; set: name a value here, use it as {{name}} in any later step.
        if (t = "set") {
            laA.Text := "Name this value — you'll use it later as {{name}}:"
            laA.Visible := edA.Visible := true
            laB.Text := "Value — can include other values, e.g. Hi {{First Name}}, or {{clipboard}}:"
            laB.Visible := edB.Visible := true
            btnGrab.Visible := btnPick.Visible := btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; capture: a name, the command line, and a timeout (paramC, in the
        ; timeout box — like waitfor's seconds, not the second box).
        if (t = "capture") {
            laA.Text := "Name the output — you'll use it later as {{name}}:"
            laA.Visible := edA.Visible := true
            laB.Text := "Command line, e.g.  python `"C:\tools\invoice.py`" {{selected_file}}"
            laB.Visible := edB.Visible := true
            laT.Text := "Give up after this many seconds (blank = 30):"
            laT.Visible := edT.Visible := true
            btnGrab.Visible := btnPick.Visible := btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; module: which isolated hotkey module (a dropdown of them — the phrase
        ; is what's saved) and the most seconds to wait for it (paramB, shown
        ; in the timeout box).
        if (t = "module") {
            laA.Text := ddMod.Value
                ? "Hotkey module to run — the workflow waits for it, and stops if it fails:"
                : "No isolated hotkey modules yet — make one with New Automation."
            laA.Visible := ddMod.Visible := true
            edA.Visible := laB.Visible := edB.Visible := false
            laT.Text := "Give up after this many seconds (blank = 60):"
            laT.Visible := edT.Visible := true
            btnGrab.Visible := btnPick.Visible := btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; fill: window, the box's label (Pick element fills it — point at the
        ; BOX, not the text beside it), and the value, which rides in paramC
        ; and so uses the third box, widened.
        if (t = "fill") {
            laA.Text := "Window:"
            laA.Visible := edA.Visible := true
            laB.Text := "Box label (Amount#2 = 2nd box, ## = #) — or after `"Total`" = the box after it:"
            laB.Visible := edB.Visible := true
            laT.Text := "Value to put in it — can use {{name}} (blank clears the box):"
            laT.Visible := edT.Visible := true
            edT.Move(, , 480)
            btnGrab.Visible := btnPick.Visible := true
            btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; collect: a label (the sheet column); the "named box" variant also
        ; takes the element to read.
        if (t = "collect") {
            needElem := (cond = "elem")
            laA.Text := "Save the value as — the column name in your sheet, e.g. 'Price':"
            laA.Visible := edA.Visible := true
            laB.Text := "Name of the box to read, exactly as shown on screen:"
            laB.Visible := edB.Visible := needElem
            btnGrab.Visible := false
            btnPick.Visible := needElem
            btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; waitfor: block until something is actually true, instead of betting on
        ; a number of milliseconds. Same conditions as `if`, plus a timeout.
        if (t = "waitfor") {
            needWin := (cond != "clipboardchanged")
            needElem := CondNeedsElem(cond)
            laA.Text := "Window to watch — click Grab a Window, or type the start of its title:"
            laA.Visible := edA.Visible := needWin
            laB.Text := CondIsText(cond)
                ? "Text to wait for, as it appears on screen:"
                : "Name of the thing to wait for, exactly as shown on screen:"
            laB.Visible := edB.Visible := needElem
            laT.Text := "Give up after this many seconds (blank = 10):"
            laT.Visible := edT.Visible := true
            btnGrab.Visible := needWin
            btnPick.Visible := (cond = "elementexists" || cond = "elementnotexists")
            btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; if: a window to check for, plus an element name / text for the
        ; "on screen" tests.
        if (t = "if") {
            needElem := CondNeedsElem(cond)
            laA.Text := "Window to check for — click Grab a Window, or type the start of its title:"
            laA.Visible := edA.Visible := true
            laB.Text := CondIsText(cond)
                ? "Text to check for, as it appears on screen:"
                : "Name of the thing to check for, exactly as shown on screen:"
            laB.Visible := edB.Visible := needElem
            btnGrab.Visible := true          ; Grab fills in the window for you
            btnPick.Visible := (cond = "elementexists" || cond = "elementnotexists")
            btnBrowse.Visible := false
            btnSpot.Visible := laC.Visible := false
            return
        }
        ; The file steps (2026-11-10). No window, so no Grab/Pick/spot. The
        ; Browse button picks a FOLDER for the two that have one (waitfile's
        ; folder to watch, movefile's destination — both in edB).
        if (t = "waitfile" || t = "renamefile" || t = "movefile") {
            laA.Visible := edA.Visible := laB.Visible := edB.Visible := true
            btnGrab.Visible := btnPick.Visible := false
            btnSpot.Visible := laC.Visible := false
            btnBrowse.Text := "Browse for Folder..."
            btnBrowse.Visible := (t != "renamefile")
            if (t = "waitfile") {
                laA.Text := "Short name for the new file — later steps call it {{Download}}:"
                laB.Text := "Folder to watch (blank = Downloads). Only PDFs? Write *.pdf:"
                laT.Text := "Give up after this many seconds (blank = 120):"
                laT.Visible := edT.Visible := true
            } else if (t = "renamefile") {
                laA.Text := "File to rename:"
                laB.Text := "New name — its file type (.pdf) is kept for you. Example: {{date}} {{Client}} W-2:"
            } else {
                laA.Text := "File to move:"
                laB.Text := "Move it to this folder:"
                chkCreate.Visible := true
            }
            return
        }
        labels := Map(
            "focus",    ["Window — click Grab a Window, or type the start of its title:",
                         "If it isn't running, launch this (path or command) — optional:"],
            "run",      ["What to open — a program, file, folder path, or https:// address:", ""],
            "waitwin",  ["Window to wait for — the start of its title (it gets focused when it appears):",
                         "Give up after this many seconds (blank = 10):"],
            "wait",     ["Pause in milliseconds (1000 = 1 second) — or a range like 600-1400 to vary it:", ""],
            "text",     ["Text to type into the focused window:", ""],
            "ask",      ["What should I ask you for? — the input's label, e.g. 'Customer name':",
                         "Suggested answer, prefilled in the ask box — optional:"],
            "keys",     ["Keys to press — like {Enter} or {Tab}; ^s means Ctrl+S:", ""],
            "click",    ["Window:", "What to click — its name exactly as shown on screen:"],
            "dblclick", ["Window:", "What to double-click — its name exactly as shown on screen:"],
            "rclick",   ["Window:", "What to right-click — its name exactly as shown on screen:"],
            "hover",    ["Window:", "What to hover over — its name exactly as shown on screen:"],
            "drag",     ["Window:", "Drag path — start then end, window-relative pixels: x1,y1,x2,y2"],
            "move",     ["Window to position — the start of its title:", "Where: left / right / top / bottom / max"],
            "close",    ["Window to close — the start of its title:", ""])
        needB := (labels[t][2] != "")
        laA.Text := labels[t][1]
        laA.Visible := edA.Visible := true
        laB.Text := labels[t][2]
        laB.Visible := needB
        edB.Visible := needB
        btnGrab.Visible := (t != "run" && t != "wait" && t != "text" && t != "ask" && t != "keys")
        isPtr := (t = "click" || t = "dblclick" || t = "rclick" || t = "hover")
        btnPick.Visible := isPtr                 ; capture by element name...
        btnSpot.Visible := laC.Visible := isPtr  ; ...or by position (no name needed)
        btnBrowse.Visible := (t = "run")
    }

    Grab(*) {
        Loop 3 {
            ToolTip("Click / focus the window you want...  " (4 - A_Index))
            Sleep(1000)
        }
        ToolTip()
        info := ClassifyWindow(WinExist("A"))
        if !IsObject(info) {
            MsgBox("Couldn't use that window (it may be VoiceKit's own, or the desktop). Try again.", "Grab a Window", "Owner" d.Hwnd)
            return
        }
        edA.Value := info.crit
        if (typeIds[dt.Value] = "focus" && info.cmd != "")
            edB.Value := info.cmd
        WinActivate("ahk_id " d.Hwnd)
    }

    ; Point at an on-screen element and capture its accessible NAME (the same
    ; name playback matches on) into the element box — and its window into the
    ; window box. The dialog hides during the countdown so it isn't in the way.
    Pick(*) {
        d.Hide()
        g.Hide()                                   ; the always-on-top Studio would cover the target
        Loop 3 {
            ToolTip("Point the mouse at the thing, then wait...  " (4 - A_Index))
            Sleep(1000)
        }
        ToolTip()
        MouseGetPos(&mx, &my, &winHwnd)
        name := PickNameAt(mx, my, winHwnd)        ; query while the windows are hidden
        info := ClassifyWindow(winHwnd)            ; "" for VoiceKit's own window / desktop / shell
        g.Show()
        d.Show()
        WinActivate("ahk_id " d.Hwnd)
        if !IsObject(info) {
            MsgBox("Point at your app's window — not VoiceKit or the desktop. Try again.", "Pick element", "Owner" d.Hwnd)
            return
        }
        if (name = "") {
            MsgBox("Couldn't read a name there. Point at a button, link, menu item or other labeled control — or type its name.", "Pick element", "Owner" d.Hwnd)
            return
        }
        ; A fill label reads "#<digits>" at its end as "the Nth box" and "##"
        ; as a literal "#" (WfFillLabel) — so a picked name is written with
        ; every "#" doubled, or "Unit #2" would silently mean "the 2nd box
        ; labelled Unit".
        edB.Value := (typeIds[dt.Value] = "fill") ? StrReplace(name, "#", "##") : name
        ; Also capture the window it's in, if not set yet — but not for
        ; collect, whose first box is the value's label, not a window.
        if (edA.Value = "" && typeIds[dt.Value] != "collect")
            edA.Value := info.crit
    }

    ; The dim caption under the buttons: the window-relative spot (paramC)
    ; this step carries. Also surfaces a recorded click's fallback spot when
    ; editing — the name, when one is set, is still tried first at playback.
    SpotCaption() {
        laC.Text := (preservedC = "") ? ""
            : "Spot: " preservedC " (window-relative) ⚠ — used when the name box is empty."
    }

    ; Point at an exact SPOT and capture its window-relative position — for
    ; targets without a readable name (maps, canvases, custom toolbars).
    ; Saves a position-only step (the ⚠ kind), with the recorder's exact
    ; capture math so playback lands on the same pixel.
    PickSpot(*) {
        d.Hide()
        g.Hide()                                   ; the always-on-top Studio would cover the target
        Loop 3 {
            ToolTip("Point the mouse at the exact spot, then wait...  " (4 - A_Index))
            Sleep(1000)
        }
        ToolTip()
        MouseGetPos(&mx, &my, &winHwnd)
        info := ClassifyWindow(winHwnd)
        ; "" when the window vanished mid-countdown
        rel := IsObject(info) ? WinRelPoint(winHwnd, mx, my) : ""
        g.Show()
        d.Show()
        WinActivate("ahk_id " d.Hwnd)
        if (rel = "") {
            MsgBox("Point at a spot inside your app's window — not VoiceKit or the desktop. Try again.", "Pick a spot", "Owner" d.Hwnd)
            return
        }
        preservedC := rel
        if (edA.Value = "")
            edA.Value := info.crit
        SpotCaption()
    }

    Browse(*) {
        t := typeIds[dt.Value]
        ; A folder for waitfile / movefile. A folder under Downloads,
        ; Documents or Desktop is written with {{downloads}} / {{documents}}
        ; / {{desktop}} (WfKnownFolderShorten): the step works on another PC
        ; and the Windows user name stays out of it. waitfile keeps a *.pdf
        ; the box already held. +OwnDialogs: the dialog is AlwaysOnTop, and an
        ; unowned picker would open behind it.
        if (t = "waitfile" || t = "movefile") {
            d.Opt("+OwnDialogs")
            dir := DirSelect(, 3, (t = "waitfile") ? "Pick the folder to watch" : "Pick the folder to move the file to")
            if (dir = "")
                return
            edB.Value := (t = "waitfile") ? WfWhereWithFolder(edB.Value, dir) : WfKnownFolderShorten(dir)
            return
        }
        f := FileSelect(3, , "Pick the file to open")
        if (f != "")
            edA.Value := f
    }

    OK(*) {
        t := typeIds[dt.Value], cond := typeConds[dt.Value]
        ; else / endif: block markers with no params.
        if (t = "else" || t = "endif") {
            result := [t, "", "", ""]
            d.Destroy()
            return
        }
        a := Trim(edA.Value)
        b := Trim(edB.Value)
        ; set: a name plus the value it stands for. Handled before the generic
        ; path below, which would otherwise blank paramB.
        if (t = "set") {
            if (a = "") {
                MsgBox("Give the value a name — that's what you'll type as {{name}} later.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if (InStr(a, "{") || InStr(a, "}")) {
                MsgBox("Just the name here — no braces. Write  Greeting , then use  {{Greeting}}  in later steps.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["set", a, b, ""]
            d.Destroy()
            return
        }
        ; capture: name + command required; the timeout box is paramC (blank =
        ; the engine's 30 s). Handled here because the generic path below
        ; would blank paramC.
        if (t = "capture") {
            if (a = "") {
                MsgBox("Give the output a name — that's what you'll type as {{name}} later.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if (InStr(a, "{") || InStr(a, "}")) {
                MsgBox("Just the name here — no braces. Write  Invoice Data , then use  {{Invoice Data}}  in later steps.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if (b = "") {
                MsgBox("Give the command to run.", "Add Step", "Owner" d.Hwnd)
                return
            }
            secs := Trim(edT.Value)
            if (secs != "" && (!IsNumber(secs) || Number(secs) <= 0)) {
                MsgBox("The timeout must be a number of seconds, e.g. 120 — or blank for 30.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["capture", a, b, secs]
            d.Destroy()
            return
        }
        ; module: a module the engine can run (isolated, registered) and an
        ; optional wait in seconds (paramB; blank = the engine's 60).
        if (t = "module") {
            a := Trim(ddMod.Text)
            if (a = "") {
                MsgBox("Pick the hotkey module to run.", "Add Step", "Owner" d.Hwnd)
                return
            }
            m := WfModuleResolve(a)
            if (m.kind != "ok") {
                MsgBox(WfModuleRefusal(m, a), "Add Step", "Owner" d.Hwnd)
                return
            }
            secs := Trim(edT.Value)
            if (secs != "" && (!IsNumber(secs) || Number(secs) <= 0 || Number(secs) > 3600)) {
                MsgBox("The wait must be a number of seconds up to 3600, e.g. 120 — or blank for 60.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["module", a, secs, ""]
            d.Destroy()
            return
        }
        ; The file steps: ONE check, the engine's own authoring validator
        ; (WfFileStepProblem — the MCP writer and Draft With AI ask the same
        ; function), its sentence shown as is. No rule is repeated here.
        if (t = "waitfile" || t = "renamefile" || t = "movefile") {
            fc := (t = "waitfile") ? Trim(edT.Value)
                : (t = "movefile" && chkCreate.Value) ? "create" : ""
            if ((why := WfFileStepProblem(t, a, b, fc)) != "") {
                MsgBox(why, "Add Step", "Owner" d.Hwnd)
                return
            }
            result := [t, a, b, fc]
            d.Destroy()
            return
        }
        ; fill: window + label required; the value (paramC) is kept exactly as
        ; typed — spaces included — and may be blank (clears the box). A line
        ; break is refused, as the engine would at run time.
        if (t = "fill") {
            if (a = "") {
                MsgBox("Give the window the box is in — Grab a Window fills it in.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if (b = "") {
                MsgBox("Give the box's label as shown on screen — or point Pick element at the box.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if ((lerr := WfFillLabel(b).err) != "") {
                MsgBox(lerr, "Add Step", "Owner" d.Hwnd)
                return
            }
            if RegExMatch(edT.Value, "[\r\n]") {
                MsgBox("The value can't contain a line break (it would press Enter and could submit the form). Use a Type text step for multi-line text.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["fill", a, b, edT.Value]
            d.Destroy()
            return
        }
        ; collect: label required; the named-box variant needs its element too.
        if (t = "collect") {
            if (a = "") {
                MsgBox("Give the value a name — it becomes a column in your sheet.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if (cond = "elem" && b = "") {
                MsgBox("Give the name of the box to read, as shown on screen.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["collect", a, (cond = "elem" ? b : ""), ""]
            d.Destroy()
            return
        }
        ; waitfor: window + what to watch for + a timeout. The condType and the
        ; seconds share paramC ("<condType>[,<seconds>]"), so this has to run
        ; before the generic path below — a clipboard wait has no window at all.
        if (t = "waitfor") {
            needWin := (cond != "clipboardchanged")
            needElem := CondNeedsElem(cond)
            if (needWin && a = "") {
                MsgBox("Give the window to watch.", "Add Step", "Owner" d.Hwnd)
                return
            }
            if (needElem && b = "") {
                MsgBox(CondIsText(cond)
                    ? "Give the text to wait for, as it appears on screen."
                    : "Give the name of the thing to wait for, as shown on screen.",
                    "Add Step", "Owner" d.Hwnd)
                return
            }
            secs := Trim(edT.Value)
            if (secs != "" && (!IsNumber(secs) || Number(secs) <= 0)) {
                MsgBox("The timeout must be a number of seconds, e.g. 30 — or blank for 10.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["waitfor", (needWin ? a : ""), (needElem ? b : ""),
                cond (secs != "" ? "," secs : "")]
            d.Destroy()
            return
        }
        ; if: window required; element/text required for the "on screen" conditions.
        if (t = "if") {
            if (a = "") {
                MsgBox("Give the window to check for.", "Add Step", "Owner" d.Hwnd)
                return
            }
            needElem := CondNeedsElem(cond)
            if (needElem && b = "") {
                MsgBox(CondIsText(cond)
                    ? "Give the text to check for, as it appears on screen."
                    : "Give the name of the thing to check for, as shown on screen.",
                    "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["if", a, (needElem ? b : ""), cond]     ; if|window|element|condType
            d.Destroy()
            return
        }
        if (a = "") {
            MsgBox("Fill in the first box.", "Add Step", "Owner" d.Hwnd)
            return
        }
        ; A range (600-1400) pauses a random amount inside it — the same
        ; parser the engine uses, so what the box accepts is what runs.
        if (t = "wait" && WfWaitMs(a).err != "") {
            MsgBox("Milliseconds must be a whole number, e.g. 1500 — or a range like 600-1400 "
                . "to pause a random amount in between (useful when a workflow loops against a "
                . "website: identical pauses every pass look automated).", "Add Step", "Owner" d.Hwnd)
            return
        }
        if (t = "waitwin" && b != "" && !IsInteger(b)) {
            MsgBox("The timeout must be a whole number of seconds, or blank.", "Add Step", "Owner" d.Hwnd)
            return
        }
        if (t = "move") {
            b := StrLower(b = "" ? "left" : b)
            if !(b ~= "^(left|right|top|bottom|max)$") {
                MsgBox("Position must be one of: left, right, top, bottom, max.", "Add Step", "Owner" d.Hwnd)
                return
            }
        }
        ; drag: the edB box carries the coordinate path, which lives in paramC
        ; on disk (paramB stays empty — a drag has no element name).
        if (t = "drag") {
            path := (b != "") ? b : preservedC
            xy := StrSplit(path, ",")
            bad := (xy.Length != 4)
            if !bad {
                for part in xy
                    if !IsInteger(Trim(part))
                        bad := true
            }
            if bad {
                MsgBox("Give the drag path as four numbers — start then end, window-relative: x1,y1,x2,y2 (e.g. 100,200,400,200) — or record it by dragging.", "Add Step", "Owner" d.Hwnd)
                return
            }
            result := ["drag", a, "", Trim(xy[1]) "," Trim(xy[2]) "," Trim(xy[3]) "," Trim(xy[4])]
            d.Destroy()
            return
        }
        isPointer := (t = "click" || t = "dblclick" || t = "rclick" || t = "hover")
        if (isPointer && b = "" && preservedC = "") {
            MsgBox("Give the element's name as shown on screen — or use `"Pick a spot`" to click a position instead.", "Add Step", "Owner" d.Hwnd)
            return
        }
        ; a password (WfIsSecretInput) is never saved: no suggested answer
        if (t = "ask" && b != "" && WfIsSecretInput(a)) {
            MsgBox("A password is never saved, so it can't have a suggested answer. Empty the second box "
                . "— the workflow asks for the password each time it runs.", "Add Step", "Owner" d.Hwnd)
            return
        }
        if !(t = "focus" || t = "waitwin" || t = "move" || t = "ask" || isPointer)
            b := ""
        result := [t, a, b, isPointer ? preservedC : ""]
        d.Destroy()
    }

    dt.OnEvent("Change", UpdateFields)
    btnGrab.OnEvent("Click", Grab)
    btnPick.OnEvent("Click", Pick)
    btnSpot.OnEvent("Click", PickSpot)
    btnBrowse.OnEvent("Click", Browse)
    btnIns.OnEvent("Click", InsertValue)
    for vb in [edA, edB, edT]            ; Insert Value goes into the box last clicked
        vb.OnEvent("Focus", NoteBox)
    NoteBox(ctl, *) {
        lastBox := ctl
    }
    btnOK.OnEvent("Click", OK)
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())

    ; The module dropdown: every isolated module, plus the one an edited step
    ; already names (even if it has gone since — it is kept, not swapped).
    modNames := []
    try {
        for c in WfModuleChoices()
            modNames.Push(c.phrase)
    }
    modIdx := modNames.Length ? 1 : 0
    if (IsObject(existing) && existing[1] = "module" && Trim(existing[2]) != "") {
        modIdx := 0
        for nm in modNames
            if (!modIdx && nm = Trim(existing[2]))
                modIdx := A_Index
        if !modIdx {
            modNames.InsertAt(1, Trim(existing[2]))
            modIdx := 1
        }
    }
    ddMod.Add(modNames)
    if modIdx
        ddMod.Choose(modIdx)       ; by index: Choose("text") picks the first PREFIX match

    if IsObject(existing) {
        idx := 1
        exCond := (existing.Length >= 4) ? existing[4] : ""
        if (existing[1] = "waitfor")         ; paramC is "<condType>[,<seconds>]"
            exCond := WfWaitParts(exCond).cond
        for i, id in typeIds {
            if (id != existing[1])
                continue
            if (id = "if" || id = "waitfor") {   ; pick the row whose condition matches
                if (typeConds[i] = exCond)
                    idx := i
            } else if (id = "collect") {     ; selection vs named-box variant
                if ((typeConds[i] = "elem") = (existing[3] != ""))
                    idx := i
            } else
                idx := i
        }
        dt.Choose(idx)
        UpdateFields()
        edA.Value := existing[2]
        edB.Value := (existing[1] = "drag")     ; drag edits its paramC path in edB
            ? ((existing.Length >= 4) ? existing[4] : "")
            : existing[3]
        if (existing[1] = "waitfor")            ; the seconds half of paramC
            edT.Value := WfWaitParts((existing.Length >= 4) ? existing[4] : "").secs
        if (existing[1] = "capture" || existing[1] = "fill" || existing[1] = "waitfile")   ; paramC whole: the timeout / the value
            edT.Value := (existing.Length >= 4) ? existing[4] : ""
        if (existing[1] = "movefile")           ; the engine's reading: Trim(c) = "create", any case
            chkCreate.Value := (Trim((existing.Length >= 4) ? existing[4] : "") = "create")
        if (existing[1] = "module")             ; paramA is in the dropdown already; paramB = seconds
            edT.Value := existing[3]
        SpotCaption()                           ; show a pointer step's saved spot
    } else {
        dt.Choose(1)
        UpdateFields()
    }

    ThemeShowModal(d, g, [laC, laVars])  ; modal over the Studio, then refocus it
    dialogOpen := false
    return result
}

; "a new value I'll type each time..." in the Add/Edit Step dialog's value
; list: asks for the new value's NAME and returns it trimmed ("" on
; Cancel), so a new input ({{Client}}) never has to be typed with its
; braces by voice. The name is checked by the engine (WfNewValueNameProblem)
; and a refusal is shown in the dialog itself, which stays open. Native
; controls (Voice Access clicks OK / Cancel by caption), owned by the step
; dialog `owner`, themed like the Studio's other dialogs.
NewValueDialog(owner) {
    result := ""
    nd := Gui("+AlwaysOnTop +Owner" owner.Hwnd, "New Value")
    nd.SetFont("s10", "Segoe UI")
    nd.MarginX := 18, nd.MarginY := 14
    nd.AddText("xm w420", "Name of the new value — the workflow asks for it each time it runs (or takes it from your sheet):")
    edName := nd.AddEdit("xm y+10 w420")
    note := nd.AddText("xm y+6 w420 r2", "")
    btnOK := nd.AddButton("xm y+10 w120 Default", "OK")
    btnCancel := nd.AddButton("x+8 w120", "Cancel")
    OK(*) {
        if ((why := WfNewValueNameProblem(edName.Value)) != "") {
            note.Text := why
            return
        }
        result := Trim(edName.Value, " `t")
        nd.Destroy()
    }
    btnOK.OnEvent("Click", OK)
    btnCancel.OnEvent("Click", (*) => nd.Destroy())
    nd.OnEvent("Close", (*) => nd.Destroy())
    nd.OnEvent("Escape", (*) => nd.Destroy())
    ThemeShowModal(nd, owner, note, edName)
    return result
}

; ============================================================
;  Save-name dialog — themed replacement for InputBox.
; ============================================================
SaveNameDialog(defaultName := "") {
    global g
    result := ""

    d := Gui("+AlwaysOnTop +Owner" g.Hwnd, "Save Workflow")
    d.SetFont("s10", "Segoe UI")
    d.AddText("xm ym w420", "Name this workflow — the name becomes its voice phrase:")
    d.SetFont("s10 italic", "Segoe UI")
    d.AddText("xm y+6 w420", "`"open <name>`"")
    d.SetFont("s10 norm", "Segoe UI")
    edName := d.AddEdit("xm y+12 w420", defaultName)
    btnOK := d.AddButton("xm y+14 w120 Default", "OK")
    btnCancel := d.AddButton("x+8 w120", "Cancel")

    OK(*) {
        v := Trim(edName.Value)
        if (v = "")
            return
        result := CleanPhrase(v)
        d.Destroy()
    }
    btnOK.OnEvent("Click", OK)
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())

    ThemeShowModal(d, g)
    return result
}

; A brand-new name that's already a saved workflow: ask before replacing it
; (it used to be overwritten without a word). Owned by the Studio and themed
; like its other dialogs; Cancel is the Default button, so a reflexive Enter
; can't destroy anything. True = replace.
ConfirmReplaceDialog(disp, count) {
    global g
    doReplace := false
    d := Gui("+AlwaysOnTop +Owner" g.Hwnd, "Replace Workflow?")
    d.SetFont("s10", "Segoe UI")
    d.MarginX := 18, d.MarginY := 14
    d.SetFont("s11 bold")
    d.AddText("xm w440", "A workflow named '" disp "' already exists.")
    d.SetFont("s10 norm")
    note := d.AddText("xm y+6 w440", "Replacing it overwrites its saved steps with the " count
        . " step" (count = 1 ? "" : "s") " here — its voice phrase stays the same. This can't be undone.")
    btnReplace := d.AddButton("xm y+14 w150 h32", "Replace It")
    btnCancel := d.AddButton("x+8 w120 h32 Default", "Cancel")
    btnReplace.OnEvent("Click", (*) => (doReplace := true, d.Destroy()))
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, g, note, btnCancel)
    return doReplace
}

; The exact on-disk name of a saved workflow with this base, or "". NTFS is
; caseless, so "Morningtabs" finds MorningTabs.steps.txt — and a replace
; keeps that spelling, so its voice phrase and Start Menu entries don't move.
SavedWorkflowBase(base) {
    global root
    Loop Files root "\workflows\" base ".steps.txt"
        return StrReplace(A_LoopFileName, ".steps.txt")
    return ""
}

; ============================================================
;  Recorder — captures window switches, clicks and typing.
;  Clicks are stored by accessible element NAME plus the spot
;  clicked (which of several same-named things, and where in it);
;  keystrokes become visible, editable steps.
; ============================================================
StartRecording() {
    global recording, recLastHwnd, recLastCrit, typedBuf, lastClick, g, recBar, optCloseTabs, steps
    global recMaxed, recStartCount, recLastAct, recSuppress, recDragPend, optRawInput
    global recMeta, recStartTick, recFiles, recSawSaveAs, recPollTicks, recPollEvery, recReviewing, recFilesSkipped
    if (recording || recReviewing)  ; Recording Finished is still up: answer it first
        return
    ; Recording APPENDS to the current step list, so an accidental start
    ; (Enter on the Default button, F9, a stray click) on a loaded or
    ; in-progress workflow would tack junk on — and Save could then overwrite
    ; the saved file. Confirm when there's already something to append to.
    if (steps.Length > 0
        && MsgBox("Add recorded steps to the end of this workflow (" steps.Length " so far)?",
                  "Record", "YesNo Icon? Owner" g.Hwnd) != "Yes")
        return
    ; Optional clean slate: close existing browser windows first, so the
    ; recording starts from a fresh browser instead of whatever tabs were
    ; already open (which shift positions and break playback). Done before
    ; we start capturing, so none of this closing is recorded as steps.
    if optCloseTabs {
        g.Hide()                     ; so the always-on-top Studio can't hide a browser's prompt
        CloseBrowserTabs()
    }
    ; Watch the Downloads folder for this take: what arrives in it becomes a
    ; "Wait for a new file" step at Stop. Not in raw-input mode (that keeps
    ; exactly what the user did). Before the key hook starts: it reads every file
    ; there once. Not on a network drive either (Stop says so).
    recFiles := "", recSawSaveAs := false, recPollTicks := 0, recPollEvery := 4, recFilesSkipped := false
    if !optRawInput {
        dl := WfDownloadsDir()
        if !RecDownloadsLocal(dl)
            recFilesSkipped := true
        else
            try recFiles := RecFilesBegin(dl)
    }
    recMeta := []
    recording := true
    typedBuf := ""
    recLastHwnd := 0
    recLastCrit := ""
    lastClick := {tick: 0, x: 0, y: 0, idx: 0}
    recDragPend := 0                ; never inherit a half-finished gesture
    recMaxed := Map()
    recStartCount := steps.Length
    recLastAct := 0                 ; no pause before a take's first action
    recSuppress := false            ; never inherit a stuck suppression flag
    recPwBurst := 0                 ; nor a password burst
    recPwBox := "", recPwSame := false
    StartKeyHook()
    g.Hide()
    recStartTick := A_TickCount     ; the take begins as the Studio goes
    RecWarmAll()                    ; UIA's start-up cost and the browsers' warm-up, before RecTick runs
    UpdateRecBar("Recording — just do the task, then click Stop.")
    ShowBottomLeft(recBar)                    ; bottom-left, clear of the taskbar
    SetTimer(RecTick, 250)
}

; End the take. review = true (the REC bar's Stop button, Ctrl+Alt+Shift+X):
; a take with steps goes through RecFinishTake — downloads become file
; steps, the noise is tidied away and the Recording Finished dialog shows.
; review = false (Test, Save and closing the Studio, which can only be
; pressed with the Studio showing, so recording is normally off already):
; the take stays exactly as recorded, with the status-line hint only.
StopRecording(review := true) {
    global recording, recStopping, steps, lv, g, recBar, recStartCount, recFiles, recMeta, recPwBox, recPwSame
    if !recording
        return
    ; first of all: from here on nothing that started during the take adds
    ; a step (RecPush refuses), except the typing still waiting below
    stopTick := A_TickCount, recording := false
    RecCloseLabelDialog()           ; an ask / collect label dialog still up: as Cancel
    SetTimer(RecTick, 0)
    StopKeyHook()
    recStopping := true
    try FlushTypedText()
    finally recStopping := false
    recPwBox := "", recPwSame := false  ; the take is over: let go of the remembered box (and its UIA element)
    recBar.Hide()
    if (review && steps.Length > recStartCount) {
        RecFinishTake(stopTick)
        return
    }
    recFiles := ""
    recMeta := []
    RefreshLV()
    g.Show()
    WinActivate("ahk_id " g.Hwnd)
    if steps.Length
        lv.Modify(steps.Length, "Select Focus Vis")
    take := []
    loop Max(0, steps.Length - recStartCount)
        take.Push(steps[recStartCount + A_Index])
    SB(RecStopHint(take))
}

; The status line after a take (or after Keep Editing without a summary):
; what to look out for in it. take = this take's steps; none = "Nothing was
; captured".
RecStopHint(take) {
    global optCoordsOnly, optRawInput
    posOnly := 0, pauses := 0
    for s in take {
        if ((s[1] = "click" || s[1] = "dblclick" || s[1] = "rclick" || s[1] = "hover") && s[3] = "" && s[4] != "")
            posOnly += 1
        else if (s[1] = "wait")
            pauses += 1
    }
    pNote := !pauses ? ""
        : "  Kept " pauses " pause" (pauses = 1 ? "" : "s") " as Wait step" (pauses = 1 ? "" : "s")
        . " so playback matches your pace — edit or delete any."
    if !take.Length
        return "Nothing was captured — recording sees window switches, clicks and typing in normal app windows (the Start menu and taskbar don't count). Try again."
    if (posOnly && optCoordsOnly)
        return "Recorded — " posOnly " step" (posOnly = 1 ? "" : "s") " captured by position (⚠), as chosen. They replay by screen location, so keep the same window layout — the Maximize option helps." pNote
    if posOnly
        return "Recorded — " posOnly " click" (posOnly = 1 ? " was" : "s were") " captured by position only (⚠ in the list) because nothing readable was under the mouse. They replay less reliably — prefer clicking labeled controls." pNote
    if optRawInput
        return "Recorded raw — no Wait or window-switch steps were added, so playback sends the keys and clicks straight to whatever window is active then."
    return "Recorded — trim or edit steps if needed, then click Test and Save." pNote
}

; The dialog's sentence about steps recorded by position only (the ⚠ rows),
; or "" when there are none.
RecPositionNote(take) {
    global optCoordsOnly
    n := 0
    for s in take
        if ((s[1] = "click" || s[1] = "dblclick" || s[1] = "rclick" || s[1] = "hover") && s[3] = "" && s[4] != "")
            n += 1
    if !n
        return ""
    if optCoordsOnly
        return n " step" (n = 1 ? " was" : "s were") " recorded by position (⚠), as chosen. They replay by screen location, so keep the same window layout."
    return n " click" (n = 1 ? " was" : "s were") " recorded by position only (⚠) because nothing readable was under the mouse. They replay less reliably."
}

; After a reviewed Stop (recording is off, the typing written down, the REC
; bar hidden): the take's downloads become file steps, the take is tidied,
; and the Recording Finished dialog (owned by the Studio, shown first)
; offers what changes each run, a name and Save.
;   - The steps list holds the tidied take while the dialog is up, so
;     Escape leaves a sensible list; the autosave keeps the take AS
;     RECORDED until the dialog is answered, so a crash loses nothing.
;   - Any failure in the file steps or the tidy-up, or a tidy-up that
;     leaves no steps, shows the take as recorded instead: the dialog
;     always comes.
;   - Raw-input mode: no file steps, no tidy-up, and no "keep exactly" box.
; stopTick = when Stop was pressed (the tidy-up trims the pause before it).
RecFinishTake(stopTick) {
    global steps, recStartCount, recMeta, recFiles, recSawSaveAs, recStartTick, currentPhrase
    global optRawInput, g, lv, dirty, recPendingName, recReviewing, recFilesSkipped
    earlier := [], raw := []
    for i, s in steps {
        if (i <= recStartCount)
            earlier.Push(RecStepCopy(s))
        else
            raw.Push(RecStepCopy(s))
    }
    ; metadata only when it is exactly parallel to the take (a recovered
    ; take has none): never guessed
    meta := ""
    if ((recMeta is Array) && recMeta.Length = raw.Length) {
        meta := []
        for m in recMeta
            meta.Push(IsObject(m) ? {tick: m.tick, hwnd: m.hwnd} : "")
    }
    watch := recFiles, recFiles := "", recMeta := []
    rawOnly := optRawInput ? true : false
    tidy := RecStepsCopy(raw), summary := "", notes := []
    if !rawOnly {
        try {
            f := RecFilesApply(raw, meta, RecFilesFinish(watch)
                , {sawSaveAs: recSawSaveAs, taken: RecValueNames(earlier)})
            if !RecStepsOk(f.steps)
                throw Error("file steps")
            ; the recorder never writes a movefile, so each one here was
            ; added: a folder under Downloads / Documents / Desktop is kept
            ; as {{downloads}}\... etc., so the step works on another PC
            for s in f.steps
                if (s[1] = "movefile")
                    s[3] := WfKnownFolderShorten(s[3])
            t := RecTidy(f.steps, f.meta, {stopTick: stopTick, startTick: recStartTick})
            if !RecStepsOk(t.steps)
                throw Error("tidy")
            if t.steps.Length {
                tidy := t.steps
                summary := (t.summary is String) ? t.summary : ""
                if (f.notes is Array)
                    for n in f.notes
                        if ((n is String) && n != "")
                            notes.Push(n)
            }
        } catch {
            tidy := RecStepsCopy(raw), summary := "", notes := []
        }
    }
    if ((pn := RecPositionNote(tidy)) != "")
        notes.Push(pn)
    if (recFilesSkipped && !rawOnly)
        notes.Push("Downloads weren't watched: your Downloads folder is on a network drive. "
            . "Add a `"Wait for a new file`" step yourself if you need one.")
    recFilesSkipped := false
    all := RecJoin(earlier, tidy)
    steps := all
    dirty := true
    RefreshLV()
    g.Show()
    WinActivate("ahk_id " g.Hwnd)
    if steps.Length
        lv.Modify(steps.Length, "Select Focus Vis")
    ; while it is up, F9 / "open record my steps" must not start a take: this
    ; function puts the answered take back over the steps list afterwards
    recReviewing := true
    try r := RecReviewDialog(g.Hwnd, {tidy: tidy, raw: raw, summary: summary, notes: notes, rawOnly: rawOnly
        , needName: currentPhrase = "", nameHint: recPendingName
        , taken: RecValueNames(all), defined: RecDefinedNames(all)
        , today: "", validateName: WorkflowNameProblem})
    finally recReviewing := false
    final := tidy, act := "edit", nm := "", kept := false
    try {
        if RecStepsOk(r.steps)
            final := r.steps
        act := r.action, kept := r.keptRaw ? true : false
        nm := Trim(r.name)
    }
    steps := RecJoin(earlier, final)
    RefreshLV()
    if steps.Length
        lv.Modify(steps.Length, "Select Focus Vis")
    WriteAutosave()                 ; now the answered take replaces the recorded one
    ; a typed name is offered again by the next Save (and the next take's
    ; dialog) until a save succeeds: a voice user never dictates it twice
    if (nm != "")
        recPendingName := nm
    if (act = "save") {
        SaveWorkflow(false, nm != "" ? CleanPhrase(nm) : "")
        return
    }
    SB((!kept && summary != "") ? summary : RecStopHint(final))
}

; A step as a new 4-field array.
RecStepCopy(s) {
    out := []
    loop 4
        out.Push((A_Index <= s.Length && s.Has(A_Index)) ? s[A_Index] : "")
    return out
}

RecStepsCopy(list) {
    out := []
    for s in list
        out.Push(RecStepCopy(s))
    return out
}

RecJoin(a, b) {
    out := []
    for s in a
        out.Push(s)
    for s in b
        out.Push(s)
    return out
}

; True when x is a list of steps the Studio can keep: an array of 4-field
; arrays of plain values. Anything else from a library counts as a failure.
RecStepsOk(x) {
    if !(x is Array)
        return false
    for s in x {
        if !((s is Array) && s.Length = 4)
            return false
        loop 4
            if (!s.Has(A_Index) || IsObject(s[A_Index]))
                return false
    }
    return true
}

; Every value name the steps define or ask for, each once (case ignored).
RecValueNames(list) {
    seen := Map(), seen.CaseSense := false, out := []
    for src in [WfVarNames(list), WfAskLabels(list)]
        for nm in src
            if !seen.Has(nm)
                seen[nm] := true, out.Push(nm)
    return out
}

; The value names the steps MAKE themselves (a waitfile, capture, set or
; collect name), plus every secret input (WfIsSecretInput: an ask label, or
; a {{Name}} the input rule makes an input), each once: a value typed in each run must not be given one —
; the typed text would quietly become that other value.
RecDefinedNames(list) {
    seen := Map(), seen.CaseSense := false, out := []
    for s in list {
        nm := ""
        switch s[1] {
            case "waitfile", "capture", "set": nm := Trim(s[2])
            case "collect": nm := WfCollectLabel(s)
            case "ask": nm := WfIsSecretInput(WfAskLabel(s)) ? WfAskLabel(s) : ""
        }
        if (nm != "" && !seen.Has(nm))
            seen[nm] := true, out.Push(nm)
    }
    for nm in WfAskLabels(list)     ; a secret input made one by a {{Name}} alone
        if (WfIsSecretInput(nm) && !seen.Has(nm))
            seen[nm] := true, out.Push(nm)
    return out
}

; Close the ask / collect label dialog if Stop came while it was up — the
; same as its Cancel; the hook that opened it then adds nothing.
RecCloseLabelDialog() {
    global recLabelHwnd
    h := recLabelHwnd
    if !(h && WinExist("ahk_id " h))
        return
    try WinClose("ahk_id " h)
    try WinWaitClose("ahk_id " h, , 2)
}

; Add one step to the take, with its metadata: when its input happened (tick,
; 0 = now) and the window it went to (hwnd, 0 = not known). The step and its
; metadata go in together, uninterrupted — the timer, the hotkeys and the
; keyboard observer all push, and AutoHotkey can switch between them between
; any two lines. Refused once the take has ended (only Stop's own last
; flush gets through), so a hook still running when Stop came adds nothing.
; Returns the step's index (read in the same uninterrupted stretch: another
; thread may push before the caller's next line), or 0 when refused.
RecPush(step, note, hwnd := 0, tick := 0) {
    global steps, dirty, recMeta, recording, recStopping
    prev := A_IsCritical
    Critical
    if !(recording || recStopping) {
        Critical(prev)
        return 0
    }
    steps.Push(step), recMeta.Push({tick: tick ? tick : A_TickCount, hwnd: hwnd}), idx := steps.Length
    Critical(prev)
    dirty := true
    UpdateRecBar(note)
    WriteAutosave()
    return idx
}

; Rewrite a step of this take in place (the double-click upgrade, the
; Explorer "Open" rewrite, the drag): the length, the index and the step's
; metadata (the press's tick and window) stay. Refused once the take has
; ended. Returns true when it wrote.
RecRewrite(idx, step) {
    global steps, dirty, recording, recStartCount
    prev := A_IsCritical
    Critical
    ok := recording && idx > recStartCount && idx <= steps.Length
    if ok
        steps[idx] := step
    Critical(prev)
    if ok {
        dirty := true
        WriteAutosave()
    }
    return ok
}

; The REC bar's note (cut to one line, unless whole: the password note
; takes both of its lines) and the step count.
UpdateRecBar(note, whole := false) {
    global recNote, recCount, steps
    recNote.Text := whole ? note : Abbrev(note, 52)
    recCount.Text := steps.Length " steps"
}

; Reproduce the user's own pacing. Called right before a captured action is
; pushed: if a meaningful pause separated it from the previous captured input,
; save that pause as an ordinary (visible, editable, deletable) Wait step, so
; playback waits roughly as long as the recording did — for the page to load,
; the autocomplete list to appear, the menu to open. The anchor (recLastAct)
; is the time of the previous INPUT event, never of a step push: flushing the
; typed-text buffer pushes its Type step long after the typing happened, and
; must not count as fresh activity. Below the floor the engine's built-in
; pacing already covers the gap — click/hover/focus steps window-wait and
; settle (~0.4–1.5 s) before acting, while keystroke steps get only a 150 ms
; beat, so keyboard boundaries use the lower floor. Long distractions (a
; phone call mid-recording) are capped; the first action of a take gets no
; Wait at all — that gap is just the user getting ready, not the app.
RecMarkPause(kind := "mouse", atTick := 0) {
    global recLastAct, optRawInput
    if (optRawInput || !recLastAct)   ; raw-input mode: no auto Wait steps at all
        return
    if !atTick
        atTick := A_TickCount
    gap := atTick - recLastAct
    if (gap < (kind = "key" ? 700 : 1500))
        return
    gap := Round(Min(gap, 30000) / 100) * 100        ; ~0.1 s grain, 30 s cap
    RecPush(["wait", String(gap), "", ""], "Paused " WfDurDesc(gap) " — kept as a Wait step", 0, atTick)
}

; ---- crash-safe autosave of an in-progress recording ----
; #SingleInstance Force means re-launching the Studio kills this instance;
; if that happens mid-recording the steps would be lost. Mirror them to a
; recovery file after each captured step (same format as a saved workflow,
; via the engine's WfEncode) and offer to restore on the next launch. The
; file lives in logs\ so it never shows up in the workflow dropdown, and is
; cleared on a clean save or a clean close — so its presence means "an
; interrupted session left unsaved steps".
AutosaveFile() {
    global root
    return root "\logs\recording.autosave"
}
WriteAutosave() {
    global steps
    if !steps.Length
        return
    content := "; VoiceKit recording autosave`n"
    for s in steps
        content .= s[1] "|" WfEncode(s[2]) "|" WfEncode(s[3]) "|" WfEncode(s.Length >= 4 ? s[4] : "") "`n"
    try {
        EnsureDir(RegExReplace(AutosaveFile(), "\\[^\\]+$"))
        f := FileOpen(AutosaveFile(), "w", "UTF-8")
        f.Write(content)
        f.Close()
    }
}
ClearAutosave() {
    try FileDelete(AutosaveFile())
}
OfferRecovery() {
    global steps, dirty, g
    if !FileExist(AutosaveFile())
        return false
    recovered := WorkflowLoad(AutosaveFile())   ; reuse the engine's parser
    if !recovered.Length {
        ClearAutosave()
        return false
    }
    if (MsgBox("A recording from an interrupted session was found ("
        recovered.Length " steps). Recover it?", "Workflow Studio", "YesNo Icon? Owner" g.Hwnd) = "Yes") {
        steps := recovered
        dirty := true
        RefreshLV()
        SB("Recovered " steps.Length " steps — review them, then click Save.")
        return true
    }
    ClearAutosave()
    return false
}

RecTick() {
    global recording, typedBuf, recPwBurst, lastCharTick, recLastHwnd, recLastCrit, recLastAct, optRawInput
    if !recording
        return
    try RecWarmBrowser(WinExist("A"))     ; a browser not yet warmed: one point query
    ; (a password burst is not ended by a pause: RecChar reads the focus again)
    if (typedBuf != "" && A_TickCount - lastCharTick > 1500)
        FlushTypedText()
    RecPollDownloads()              ; before every return below: a tick on the same window counts
    if optRawInput            ; raw-input mode: no window-switch Focus steps,
        return                      ; no maximizing — the idle flush above still runs
    hwnd := WinExist("A")
    if (!hwnd || hwnd = recLastHwnd)
        return
    recLastHwnd := hwnd
    ; here, before the window is classified: a browser's Save As box
    ; classifies as the browser itself, so a check further down never runs
    RecNoteSaveAs(hwnd)
    info := ClassifyWindow(hwnd)
    if (!IsObject(info) || info.crit = recLastCrit)
        return
    FlushTypedText()
    RecMarkPause()                  ; e.g. idle until an app popped this window itself
    recLastCrit := info.crit
    RecPush(["focus", info.crit, info.cmd, ""], "Switch to " info.crit, hwnd)
    recLastAct := A_TickCount
    RecEnsureMax(hwnd, info.crit)
}

; Is this folder on a drive of this PC? A network folder (\\server\share, or
; a drive letter mapped to one) can take many seconds to answer when the
; server can't be reached (21 s measured), and watching it would freeze the
; Record button and the click hook, which shares the recorder's thread.
; Asks Windows for the drive's type only; reads nothing on the drive.
RecDownloadsLocal(dir) {
    if RegExMatch(dir, "^\\\\\?\\([A-Za-z]:)", &m)      ; \\?\C:\...
        dir := m[1]
    else if (SubStr(dir, 1, 2) = "\\")                  ; \\server\share, \\?\UNC\...
        return false
    if !RegExMatch(dir, "^[A-Za-z]:", &m)
        return false
    t := ""
    try t := DriveGetType(m[0] "\")
    return t != "Network"
}

; One look at the Downloads folder about once a second (every 4th tick of the
; 250 ms timer). The click hook shares this thread, so a slow folder
; (OneDrive, a network drive, a virus scanner) must not hold it up: once a
; poll takes over 50 ms, the rest of the take polls only every 40th tick
; (about 10 s). RecFilesPoll never throws.
RecPollDownloads() {
    global recFiles, recPollTicks, recPollEvery
    recPollTicks += 1
    if (!IsObject(recFiles) || Mod(recPollTicks, recPollEvery))
        return
    t0 := RecQpcMs()
    RecFilesPoll(recFiles, A_TickCount)
    if (RecQpcMs() - t0 > 50)
        recPollEvery := 40
}

; Now, in milliseconds with sub-millisecond resolution (A_TickCount moves
; in steps of about 16 ms, too coarse to time a 50 ms poll).
RecQpcMs() {
    c := 0, f := 0
    DllCall("QueryPerformanceCounter", "int64*", &c)
    DllCall("QueryPerformanceFrequency", "int64*", &f)
    return c * 1000 / f
}

; The browsers whose windows "Close browser tabs before recording" closes,
; and whose Save As box counts as one (by process name).
RecBrowserExes() {
    return ["chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe"]
}

; A browser's Save As box: a standard Windows dialog (class #32770) of a
; browser's process. Class and process only — a title is in the user's
; language and can hold a file name.
RecIsSaveAsBox(cls, exe) {
    if (cls != "#32770")
        return false
    for b in RecBrowserExes()
        if (exe = b)
            return true
    return false
}

; A Save As box in front: noted for this take. A file saved there may be
; outside the Downloads folder, which the dialog then says.
RecNoteSaveAs(hwnd) {
    global recSawSaveAs
    try {
        if RecIsSaveAsBox(WinGetClass("ahk_id " hwnd), WinGetProcessName("ahk_id " hwnd))
            recSawSaveAs := true
    }
}

; If a window newly entering the recording is maximizable, maximize it now
; and record a "move max" step, so playback reproduces the exact geometry
; the recording saw — coordinate fallbacks stay valid and apps that open
; half-screen (snap layouts) stop breaking takes. Once per window identity
; per take. A window with no maximize box (a dialog) is left alone AND
; leaves the slot open: dialogs share their app's "ahk_exe" identity, so
; marking them handled would block the app's real main window later.
RecEnsureMax(hwnd, crit) {
    global optMaxWins, recMaxed, optRawInput
    if (optRawInput || !optMaxWins || recMaxed.Has(crit))
        return
    try {
        if !(WinGetStyle(hwnd) & 0x10000)          ; WS_MAXIMIZEBOX
            return
        recMaxed[crit] := true
        if (WinGetMinMax(hwnd) != 1)
            WinMaximize(hwnd)
        RecPush(["move", crit, "max", ""], "Maximize " crit, hwnd)
    }
}

; Deferred entry for the CLICK path. Maximizing synchronously inside the
; button-down hook would reflow the window mid-gesture: the second half of
; a live double-click lands on shifted content (and the Explorer rewrite
; could then record the WRONG file), and even a single click can be
; cancelled when the pressed control moves out from under the held button.
; So clicks schedule this to run after the double-click window has passed.
RecDeferredMax(hwnd, crit) {
    global recording
    if (!recording || !WinExist("ahk_id " hwnd))
        return
    RecEnsureMax(hwnd, crit)
}

; A Focus step for the window a capture happened in, when it isn't the one
; the take is already in — so playback lands the next action in the right
; app. Skipped in raw-input mode (no window-switch steps there). Does NOT
; touch recLastAct: the pause anchor tracks input events, never step pushes.
; (RecTick keeps its own copy: it flushes and marks the pause in between.)
RecFocusIfNew(info, hwnd) {
    global recLastCrit, recLastHwnd, optRawInput
    if (optRawInput || !IsObject(info) || info.crit = recLastCrit)
        return
    RecPush(["focus", info.crit, info.cmd, ""], "Switch to " info.crit, hwnd)
    recLastCrit := info.crit
    recLastHwnd := hwnd
}

; Can a name read at a point be recorded as the thing clicked? The one rule
; the recorder (CaptureTarget) and Add Step's Pick element (PickNameAt) share.
; kind is the element's MSAA role (AccRole) or its UIA control type
; (UiaControlType) — the two number ranges don't overlap. Unusable: no name;
; "Chrome Legacy Window"; the window's own title; over 100 characters
; (paragraph-length text changes between runs); a name that belongs to a
; whole window, client area, dialog, document or pane (MSAA 0x09 / 0x0A /
; 0x12 / 0x0F / 0x10, UIA Document 50030 / Window 50032 / Pane 50033) —
; replaying such a name would click whatever is at the spot inside it, and
; the replay never accepts those kinds as a match; or the name of a list,
; table or tree that holds rows (MSAA list 0x21 / table 0x18 / outline 0x23,
; UIA List 50008 / DataGrid 50028 / Table 50036 / Tree 50023) — that is the
; container's label, not the row that was clicked, so UIA is asked for the
; row's own name instead, and with none the click is position-only.
; Returns true when the name can be recorded, false otherwise.
RecNameUsable(name, title, kind) {
    name := Trim(name)
    if (name = "" || name = "Chrome Legacy Window" || name = Trim(title) || StrLen(name) > 100)
        return false
    for k in [0x09, 0x0A, 0x12, 0x0F, 0x10, 0x21, 0x18, 0x23
            , 50030, 50032, 50033, 50008, 50028, 50036, 50023]
        if (kind = k)
            return false
    return true
}

; The accessible name under a screen point, for Pick element: MSAA first (the
; names recorded workflows were built against, and what playback tries first),
; then UI Automation when MSAA's answer can't be used (RecNameUsable) — Chrome
; publishes no page content over MSAA until a UIA client has asked, so without
; the second look Pick read nothing, or just the browser pane, on a web form.
; Safe from the own-process hang: UiaFromPoint refuses a point over one of the
; Studio's windows (and the caller hides them first anyway).
PickNameAt(mx, my, winHwnd) {
    title := ""
    try title := WinGetTitle("ahk_id " winHwnd)
    ap := AccFromPoint(mx, my)
    if IsObject(ap) {
        name := AccName(ap.acc, ap.child)
        if RecNameUsable(name, title, AccRole(ap.acc, ap.child))
            return name
    }
    el := UiaFromPoint(mx, my)
    if el {
        name := Trim(UiaName(el))
        if RecNameUsable(name, title, UiaControlType(el))
            return name
    }
    return ""
}

; What a pointer capture points at: {elem, rel} — the accessible name under
; (mx, my) when nameToo (position-only mode passes false), and the
; window-relative position, kept with every name: it tells the replay which
; of several same-named things was clicked, and where inside it.
; This runs inside the click hotkey on button-DOWN, which must return fast:
; a slow handler loses the second press of the user's own double-click and
; breaks drag detection. So it makes at most one MSAA point lookup and, only
; when that answer can't be used (RecNameUsable), ONE UIA point lookup (a few
; ms once UIA is warm — StartRecording pays its start-up cost) — never a
; search, never a sleep. And no second look a moment later: by then the page
; may have turned into whatever the click opened (a menu, a drop-down), and a
; wrong name is far worse than none. Both unusable: no name, a position-only
; step. UiaElementAtPoint refuses a point over the Studio's own windows.
CaptureTarget(mx, my, hwnd, nameToo) {
    elem := ""
    if nameToo {
        title := ""
        try title := WinGetTitle("ahk_id " hwnd)
        ap := AccFromPoint(mx, my)
        if IsObject(ap) {
            nm := AccName(ap.acc, ap.child)
            if RecNameUsable(nm, title, AccRole(ap.acc, ap.child))
                elem := nm
        }
        if (elem = "") {
            el := UiaElementAtPoint(mx, my)
            if el {
                nm := Trim(UiaName(el))
                if RecNameUsable(nm, title, UiaControlType(el))
                    elem := nm
            }
        }
    }
    return {elem: elem, rel: WinRelPoint(hwnd, mx, my)}
}

; ---- browser warm-up ----
; Called by StartRecording after the Studio hides, before RecTick starts.
; Pays UI Automation's one-time start-up cost now rather than in the first
; click (the click hook may ask UIA for a name), forgets the previous take's
; warmed windows, and wakes every visible browser window's accessibility
; tree (RecWarmBrowser) - at most 8. Creating the UIA object is only a few
; ms; most of the cost is the process's FIRST query (measured: 15-32 ms,
; then 1-4 ms), so when no browser query paid it, one point query at the
; middle of the screen does (read-only; refused if the Studio's own window
; is there). Returns the number of browser windows warmed.
RecWarmAll() {
    global recWarmed
    try UiaAuto()
    recWarmed := Map()
    warmed := 0
    for cls in ["Chrome_WidgetWin_1", "MozillaWindowClass"] {
        for h in WinGetList("ahk_class " cls) {
            if (warmed >= 8)
                break
            try {
                if (!(WinGetStyle("ahk_id " h) & 0x10000000) || WinGetMinMax("ahk_id " h) = -1)
                    continue            ; not WS_VISIBLE, or minimized
            } catch
                continue
            if RecWarmBrowser(h)
                warmed += 1
        }
    }
    if !warmed
        try RecWarmPoint(A_ScreenWidth // 2, A_ScreenHeight // 2)
    return warmed
}

; Chrome, Edge (and other Chromium / Electron windows) and Firefox build
; their page's accessibility tree only after some UI Automation client asks:
; until then an MSAA lookup over a web page answers with the bare document
; and no name, and the first UIA answer is the pane — measured: the right
; element arrives about 50-70 ms after the first UIA contact, and MSAA names
; page elements from then on too. So each browser window entering a take
; gets ONE UIA point query at its middle before anyone clicks in it.
; Called by StartRecording (every visible browser window) and RecTick (the
; active window) — never from the click hook. recWarmed: the windows already
; warmed this take. A point query reaches whatever window is on top at that
; point, so a browser window whose middle is covered by another window is
; NOT marked warmed: RecTick warms it once it is active and on top.
; Returns true when it queried, false otherwise.
RecWarmBrowser(hwnd) {
    global recWarmed
    if (!hwnd || recWarmed.Has(hwnd))
        return false
    try {
        if (DllCall("GetAncestor", "ptr", hwnd, "uint", 2, "ptr") != hwnd)   ; GA_ROOT: top-level only
            return false
        cls := WinGetClass("ahk_id " hwnd)
        if (cls != "Chrome_WidgetWin_1" && cls != "MozillaWindowClass")
            return false
        if (WinGetPID("ahk_id " hwnd) = DllCall("GetCurrentProcessId", "uint"))
            return false            ; never point UIA at the Studio's own process
        WinGetPos(&x, &y, &w, &h, "ahk_id " hwnd)
    } catch
        return false
    mx := x + w // 2, my := y + h // 2
    under := DllCall("WindowFromPoint", "int64", (my << 32) | (mx & 0xFFFFFFFF), "ptr")
    if (!under || DllCall("GetAncestor", "ptr", under, "uint", 2, "ptr") != hwnd)
        return false                ; covered there: the query would reach another window
    recWarmed[hwnd] := true
    try RecWarmPoint(mx, my)
    return true
}

; The warm-up's one query (its own function so a self-test can count calls).
RecWarmPoint(x, y) {
    return UiaElementAtPoint(x, y)
}

; Screen point -> "x,y" relative to hwnd's window (the recorder's one piece
; of offset math), or "" when the window is gone.
WinRelPoint(hwnd, mx, my) {
    try {
        WinGetPos(&wx, &wy, , , hwnd)
        return (mx - wx) "," (my - wy)
    }
    return ""
}

RecClick(btn) {
    global recording, steps, recLastHwnd, recLastCrit, lastClick, optCoordsOnly, recLastAct, recDragPend, optRawInput
    if !recording
        return
    MouseGetPos(&mx, &my, &hwnd)
    info := ClassifyWindow(hwnd)
    if !IsObject(info)
        return
    FlushTypedText()
    ; The second press of a live double-click also lands here; its gap since
    ; the first press is under the double-click time, far below the floor,
    ; so RecMarkPause stays silent and can't split the pair.
    RecMarkPause()
    RecFocusIfNew(info, hwnd)
    now := A_TickCount
    if (btn = "L" && lastClick.idx && lastClick.idx <= steps.Length
        && now - lastClick.tick < DllCall("GetDoubleClickTime")
        && Abs(mx - lastClick.x) < 8 && Abs(my - lastClick.y) < 8
        && steps[lastClick.idx][1] = "click") {
        ; second click of a double-click: upgrade the recorded step
        was := steps[lastClick.idx]
        RecRewrite(lastClick.idx, ["dblclick", was[2], was[3], was[4]])
        path := ExplorerSelection(hwnd)
        if (path != "") {
            if RecRewrite(lastClick.idx, ["run", path, "", ""])
                UpdateRecBar("Open " path)
        } else {
            UpdateRecBar("Double-click " was[3])
        }
        recLastAct := now
        lastClick := {tick: 0, x: 0, y: 0, idx: 0}
        recDragPend := 0        ; the step is a dblclick/run now — button-up must not touch it
        return
    }
    ; position-only mode records the spot, not the name
    t := CaptureTarget(mx, my, hwnd, !optCoordsOnly)
    elem := t.elem, rel := t.rel
    if (elem = "" && rel = "") {             ; the window closed under the click
        UpdateRecBar("Click ignored — its window closed")
        return
    }
    stepType := (btn = "R") ? "rclick" : "click"
    idx := RecPush([stepType, info.crit, elem, rel],
        (btn = "R" ? "Right-click " : "Click ") (elem != "" ? "`"" elem "`"" : "at " rel), hwnd, now)
    if (btn = "L" && idx) {
        lastClick := {tick: now, x: mx, y: my, idx: idx}
        ; Arm the drag watcher: if the button releases far from here, the
        ; click step just pushed is rewritten into a Drag step (RecDragEnd).
        recDragPend := {idx: idx, x: mx, y: my, hwnd: hwnd, crit: info.crit}
    }
    recLastAct := now
    ; Maximize LATER, not now: this hotkey runs on button-DOWN, and moving
    ; the window mid-gesture would break the user's own click/double-click
    ; (see RecDeferredMax). The captured element/coords above deliberately
    ; reflect the geometry the user actually clicked in.
    SetTimer((*) => RecDeferredMax(hwnd, info.crit), -(DllCall("GetDoubleClickTime") + 150))
}

; Left-button-UP: finish click-vs-drag disambiguation. RecClick records every
; left press as a click step immediately (it can't know yet); if the button
; releases beyond the travel threshold, that step is rewritten in place into
; drag|<window>||x1,y1,x2,y2 — press and release points, window-relative, so
; playback re-selects the same region (text selections, marquee selections,
; sliders). Both points use the window's position at RELEASE time: one
; consistent frame, and if the window moved mid-drag the user's own gesture
; was landing in the moved window anyway. Like every coordinate step it's
; positional (⚠ in the list) — same window layout required.
RecDragEnd() {
    global recording, steps, recDragPend, lastClick, recLastAct
    if (!recording || !IsObject(recDragPend))
        return
    p := recDragPend
    recDragPend := 0
    MouseGetPos(&ux, &uy)
    ; Travel threshold: well past double-click slop (8 px), so hand jitter on
    ; a normal click never fabricates a drag, but a one-word text selection
    ; (~15+ px) still counts.
    if (Abs(ux - p.x) < 12 && Abs(uy - p.y) < 12)
        return                                       ; a click — leave the step as recorded
    if (p.idx > steps.Length || steps[p.idx][1] != "click")
        return                                       ; something else rewrote it (e.g. Explorer run)
    if !WinExist("ahk_id " p.hwnd)
        return
    WinGetPos(&wx, &wy, , , "ahk_id " p.hwnd)
    path := (p.x - wx) "," (p.y - wy) "," (ux - wx) "," (uy - wy)
    if !RecRewrite(p.idx, ["drag", p.crit, "", path])
        return
    lastClick := {tick: 0, x: 0, y: 0, idx: 0}       ; a drag can't be half of a double-click
    UpdateRecBar("Drag from (" (p.x - wx) "," (p.y - wy) ") to (" (ux - wx) "," (uy - wy) ")")
    recLastAct := A_TickCount
}

; Mark a HOVER at the current mouse position — Ctrl+Alt+Shift+H while recording.
; Hovers (revealing a menu or tooltip) aren't clicks, so they can't be captured
; automatically; this is the deliberate "do it here" gesture. Same capture as a
; click: the element's accessible name (unless position-only mode is on) with the
; window-relative position beside it. The engine's hover step moves
; the pointer there and pauses so the menu/tooltip appears.
RecHover() {
    global recording, recLastHwnd, recLastCrit, optCoordsOnly, recLastAct, optRawInput
    if !recording
        return
    MouseGetPos(&mx, &my, &hwnd)
    info := ClassifyWindow(hwnd)
    if !IsObject(info) {
        UpdateRecBar("Hover ignored — point at an app window first")
        return
    }
    FlushTypedText()
    RecMarkPause()
    RecFocusIfNew(info, hwnd)
    t := CaptureTarget(mx, my, hwnd, !optCoordsOnly)
    elem := t.elem, rel := t.rel
    if (elem = "" && rel = "") {
        UpdateRecBar("Hover ignored — its window closed")
        return
    }
    RecPush(["hover", info.crit, elem, rel],
        "Hover " (elem != "" ? "`"" elem "`"" : "at " rel), hwnd)
    recLastAct := A_TickCount
    ; Maximize AFTER capturing (like the click path) so the recorded coords/name
    ; reflect the geometry the mouse was actually over; the deferred timer avoids
    ; reflowing the window synchronously under the just-pressed hotkey.
    SetTimer((*) => RecDeferredMax(hwnd, info.crit), -(DllCall("GetDoubleClickTime") + 150))
}

; Mark an ASK-FOR-INPUT at the current focus — Ctrl+Alt+Shift+I while recording.
; A small dialog labels the input (typing into it isn't captured — RecChar and
; RecKeyDown ignore the Studio's own windows via ClassifyWindow) and takes an
; optional PRACTICE ANSWER: the recorder itself types it into the app right
; away — unrecorded, via the recSuppress flag — so the app gets real input to
; react to (autocomplete, validation, enabled buttons) without the sample also
; replaying at run time on top of the asked answer. The practice answer is
; saved as the step's suggestion, so run dialogs come pre-filled with it —
; except for a password (WfIsSecretInput): typed, masked, never saved.
; Playback asks for every labeled input BEFORE the run starts and types the
; answer at this step's position, so a recorded workflow takes a fresh value
; each run. If the focused window is new to the take, a Focus step is pushed
; first so the answer lands in the same app the user was in at the hotkey.
RecAskInput() {
    global recording, recLastHwnd, recLastCrit, recLastAct, recSuppress, optRawInput
    if !recording
        return
    pressTick := A_TickCount        ; any pause ends at the hotkey press — time
                                    ; spent in the label dialog is not app time
    hwnd := WinExist("A")
    info := ClassifyWindow(hwnd)
    FlushTypedText()
    if !recording                   ; Stop came while the typing was written down
        return
    ans := AskLabelDialog()
    if !recording                   ; Stop came while the dialog was up: the take is over
        return
    if (hwnd && WinExist("ahk_id " hwnd))       ; hand focus back either way, so
        WinActivate("ahk_id " hwnd)             ; the recording continues seamlessly
    if !IsObject(ans) {
        recLastAct := A_TickCount   ; dialog time must not leak into the next gap
        UpdateRecBar("Ask-for-input cancelled")
        return
    }
    RecMarkPause("key", pressTick)  ; before the anchor reset — it reads recLastAct
    recLastAct := A_TickCount
    RecFocusIfNew(info, hwnd)
    ; the practice answer is kept as the suggestion — never a password's
    RecPush(["ask", ans.label, WfIsSecretInput(ans.label) ? "" : ans.sample, ""], "Ask for `"" ans.label "`"", hwnd)
    ; Type the practice answer into the app for the user — suppressed, so the
    ; keyboard hook never turns it into a Type step (playback types the asked
    ; answer at exactly this spot instead).
    if (ans.sample != "" && hwnd && WinExist("ahk_id " hwnd)) {
        recSuppress := true
        try {
            WinActivate("ahk_id " hwnd)
            Sleep(300)              ; same settle beat playback's focus step takes
            SendText(ans.sample)
        } finally {
            recSuppress := false
        }
        UpdateRecBar("Ask for `"" ans.label "`" — typed the practice answer")
    }
    recLastAct := A_TickCount       ; the auto-typing isn't part of the next gap
}

; Mark a COLLECT point at the current focus — Ctrl+Alt+Shift+C while
; recording, pressed AFTER selecting the text to grab. The selecting
; itself is recorded (double-click a word, Ctrl+A, ...), so playback
; re-selects the same way and the collect step copies the selection into
; the workflow's sheet under this label. The dialog previews what is
; selected right now — grabbed under recSuppress, so the preview's own
; Ctrl+C is never recorded. A Focus step is pushed first if the window
; is new to the take, like ask.
RecCollect() {
    global recording, recLastHwnd, recLastCrit, recLastAct, recSuppress, optRawInput
    if !recording
        return
    pressTick := A_TickCount        ; any pause ends at the hotkey press
    hwnd := WinExist("A")
    info := ClassifyWindow(hwnd)
    FlushTypedText()
    preview := ""
    if IsObject(info) {
        recSuppress := true
        try {
            KeyWait("Ctrl", "T2"), KeyWait("Alt", "T2"), KeyWait("Shift", "T2")
            e := ""
            if recording                        ; not after Stop: its Ctrl+C would go to the Studio
                preview := WfCopySelection(&e)  ; same grab playback will do
        } finally {
            recSuppress := false
        }
    }
    if !recording                   ; Stop came while the keys were still held
        return
    label := CollectLabelDialog(preview)
    if !recording                   ; Stop came while the dialog was up: the take is over
        return
    if (hwnd && WinExist("ahk_id " hwnd))       ; hand focus back either way
        WinActivate("ahk_id " hwnd)
    if (label = "") {
        recLastAct := A_TickCount   ; dialog time must not leak into the next gap
        UpdateRecBar("Collect cancelled")
        return
    }
    RecMarkPause("key", pressTick)  ; before the anchor reset — it reads recLastAct
    recLastAct := A_TickCount
    RecFocusIfNew(info, hwnd)
    RecPush(["collect", label, "", ""], "Collect `"" label "`"", hwnd)
}

; Themed dialog naming a collect step's value — the column it becomes in
; the workflow's sheet. Shows what's selected right now so the user knows
; the grab will work. Returns the trimmed label, or "" if cancelled.
CollectLabelDialog(preview) {
    global recLabelHwnd
    result := ""
    d := Gui("+AlwaysOnTop", "Collect this value")
    d.SetFont("s10", "Segoe UI")
    d.AddText("xm w400", "Save the selected text as — the column name in your sheet:")
    hint := d.AddText("xm y+4 w400", "e.g.  Price   ·   Tracking number   ·   Status")
    ed := d.AddEdit("xm y+10 w400")
    pv := d.AddText("xm y+10 w400 r3", preview != ""
        ? "Selected right now:  " Abbrev(StrReplace(StrReplace(preview, "`r", ""), "`n", "  "), 90)
        : "Nothing seems to be selected right now — usually you select the text FIRST, then press Ctrl+Alt+Shift+C. You can still add the step: playback copies whatever the steps before it leave selected.")
    btnOK := d.AddButton("xm y+12 w120 Default", "OK")
    btnCancel := d.AddButton("x+8 w120", "Cancel")
    OK(*) {
        v := Trim(ed.Value)
        if (v = "")
            return
        result := v
        d.Destroy()
    }
    btnOK.OnEvent("Click", OK)
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ; no owner: the Studio is hidden while recording, so the REC bar's Stop
    ; can be pressed while this is up — StopRecording closes it (as Cancel)
    recLabelHwnd := d.Hwnd
    try ThemeShowModal(d, 0, [hint, pv], ed)
    finally recLabelHwnd := 0
    return result
}

; Themed always-on-top dialog for an ask-for-input step: the label (required)
; and an optional practice answer. Returns {label, sample} or "" if cancelled.
; No owner — the Studio window is hidden while recording.
AskLabelDialog() {
    global recLabelHwnd
    result := ""
    d := Gui("+AlwaysOnTop", "Ask me for input")
    d.SetFont("s10", "Segoe UI")
    d.AddText("xm w400", "Label this input — what should playback ask you for?")
    hint := d.AddText("xm y+4 w400", "e.g.  Customer name   ·   Order number   ·   Today's notes")
    ed := d.AddEdit("xm y+10 w400")
    d.AddText("xm y+14 w400", "Answer to use while recording  (optional):")
    HINT_PLAIN := "VoiceKit types this into the app for you now, WITHOUT recording it — so the app reacts normally while you record, and only the real answer is typed when the workflow runs. It's also offered as the suggested answer."
    HINT_SECRET := "VoiceKit types this into the app for you now, WITHOUT recording it. A password is never saved: the workflow asks for it each time it runs."
    hint2 := d.AddText("xm y+4 w400 r3", HINT_PLAIN)
    edSample := d.AddEdit("xm y+6 w400")
    ; a label that names a password (WfIsSecretInput): the answer box is
    ; masked and the answer is not kept as the suggestion
    secretNow := false
    LabelChanged(*) {
        s := WfIsSecretInput(ed.Value)
        if (s = secretNow)
            return
        secretNow := s
        edSample.Opt(s ? "+Password" : "-Password")
        hint2.Text := s ? HINT_SECRET : HINT_PLAIN
    }
    ed.OnEvent("Change", LabelChanged)
    btnOK := d.AddButton("xm y+14 w120 Default", "OK")
    btnCancel := d.AddButton("x+8 w120", "Cancel")
    OK(*) {
        v := Trim(ed.Value)
        if (v = "")
            return
        result := {label: v, sample: edSample.Value}
        d.Destroy()
    }
    btnOK.OnEvent("Click", OK)
    btnCancel.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    recLabelHwnd := d.Hwnd          ; Stop closes it (as Cancel), like the collect dialog
    try ThemeShowModal(d, 0, [hint, hint2], ed)
    finally recLabelHwnd := 0
    return result
}

; Full path of THE item selected in an Explorer window's active tab, or ""
; (nothing, several, or a virtual item such as a file inside a .zip — the
; double-click then stays a plain double-click step). lib\ExplorerSel.ahk
; is the one copy of the tab-correct lookup; this used to read whichever tab
; Shell.Application listed first, so a recorded double-click could become a
; `run` of a file in a BACKGROUND tab.
ExplorerSelection(hwnd) {
    sel := ExplorerSelectedFiles(hwnd)
    return sel.Length = 1 ? sel[1] : ""
}

; Full path of the folder an Explorer window's active tab is showing, or "".
ExplorerPath(hwnd) => ExplorerFolderPath(hwnd)

; ---- keyboard capture ----
StartKeyHook() {
    global ih, recording
    ; V: observe, never block keys. L0: keep no copy of what is typed (the
    ; hook's own Input buffer would otherwise hold the last 1023 characters,
    ; a password among them); RecChar is told each character as it comes.
    ih := InputHook("V L0")
    ih.KeyOpt("{All}", "N")
    ih.OnChar := RecChar
    ih.OnKeyDown := RecKeyDown
    ih.OnEnd := (h) => (recording ? h.Start() : 0)   ; restart if buffer limit ends it
    ih.Start()
}

StopKeyHook() {
    global ih
    if IsObject(ih)
        try ih.Stop()
    ih := ""
}

RecChar(h, char) {
    global recording, typedBuf, lastCharTick, recLastAct, recSuppress, recPwBurst
    if (!recording || recSuppress || Ord(char) < 32)
        return
    ; Critical for the rest of this character (it ends with this thread): the
    ; password check below is a cross-process UIA call, during which
    ; AutoHotkey would otherwise run the NEXT characters' callbacks first —
    ; they would start the burst themselves, and this one land after them.
    Critical
    if !IsObject(ClassifyWindow(WinExist("A")))   ; ignore typing into Start menu / own UI
        return
    ; A new burst of typing starts here; whatever it later flushes into a Type
    ; step, the pause the user took BEFORE typing belongs in front of it — and
    ; every flush trigger pushes the Type step next, so the Wait lands right
    ; before it. Pauses WITHIN a burst don't split it (the buffer only flushes
    ; after 1.5 s idle, and a fresh burst after that gets its own Wait).
    ; Whether the burst goes into a password box is read once, here.
    ; A password burst is not ended by a pause (one spelled out letter by
    ; letter has many): after one over 1.5 s the focus is read again, and
    ; only a box that is neither a password box nor the burst's own ends it.
    if (recPwBurst && A_TickCount - recPwBurst > 1500 && !RecPwStillIn(recPwBox, RecFocusRead(recPwBox)))
        FlushTypedText()
    if (typedBuf = "" && !recPwBurst) {
        RecMarkPause("key")
        if RecPwBegin()
            return
    }
    ; A password burst keeps only WHEN each character came, never which one:
    ; nothing of it reaches typedBuf, a step, the autosave or the REC bar.
    if recPwBurst {
        recPwBurst := lastCharTick := recLastAct := A_TickCount
        return
    }
    typedBuf .= char
    lastCharTick := A_TickCount
    recLastAct := lastCharTick
    UpdateRecBar("Typing: `"" typedBuf "`"")
}

; What the keyboard focus is, read once when a burst of typing starts (and
; again after a pause inside a password burst), on the recorder's one thread
; (the keyboard observer's callback). A classic edit control is read first,
; with no COM: its class and its ES_PASSWORD style (Windows' own dialogs,
; WinForms, Delphi, MFC); it has no name of its own. Anything else asks UIA,
; in one try (browsers, WPF, Qt): is it a password box, does its name pass
; the engine's secret rule (WfIsSecretInput: a box called "Password" whose
; "show password" eye turned it into plain text), and - only when that
; matters - its rectangle and whether it is mem's element. The name itself
; (a box's label, never what was typed) is kept as label, so a box rebuilt
; in the same place can be told from a different box there. UiaFocused gives
; nothing while one of the Studio's own windows is in front, and RecChar
; never gets here for those. A failed read is "no", so ordinary typing is
; never lost. The caller holds its thread Critical around it, so the next
; characters wait for the answer. Returns plain values:
;   {win, ctrl, cls, style, uia, named, same, el, rect, label}
; win = the active window, ctrl = its focused control, uia / named / same
; = 1 or 0, rect = {x, y, w, h} or "" (read only for a password box),
; label = the UIA name ("" for a classic edit or a failed read).
RecFocusRead(mem := "") {
    f := {win: WinExist("A"), ctrl: 0, cls: "", style: 0, uia: 0, named: 0, same: 0, el: "", rect: "", label: ""}
    f.ctrl := WfFocusedHwnd(f.win)
    if f.ctrl {
        try f.cls := WinGetClass("ahk_id " f.ctrl)
        try f.style := WinGetStyle("ahk_id " f.ctrl)
    }
    if !RecPasswordClassic(f.cls) {
        try {
            el := UiaFocused()
            if el {
                f.el := el
                f.uia := UiaIsPassword(el) ? 1 : 0
                f.label := UiaName(el)
                f.named := WfIsSecretInput(f.label) ? 1 : 0
                if (f.uia || f.named)
                    f.rect := UiaRect(el)
                if (IsObject(mem) && mem.el && mem.win = f.win)
                    f.same := UiaSameElement(el, mem.el) ? 1 : 0
            }
        }
    }
    return f
}

; A burst of typing (or a paste, or an AltGr key) starts now: is it going
; into a password box? Reads the focus and decides (RecPwStartKind). A
; password burst starts here - markPause first notes the pause before it,
; for a caller that has not - and the REC bar says so. The same box as the
; last password's goes on with that password (recPwSame: no new step at its
; end); another password box becomes the remembered box. onlySame: start
; only a burst that goes on with the last password (an editing key such as
; End pressed first after a click back into its box). True when a password
; burst started.
RecPwBegin(markPause := false, onlySame := false) {
    global recPwBurst, recPwBox, recPwSame, lastCharTick, recLastAct, steps, recMeta, recStartCount
    f := RecFocusRead(recPwBox)
    kind := RecPwStartKind(recPwBox, f, steps, recMeta, recStartCount)
    if (kind = "" || onlySame && kind != "same")
        return false
    if markPause
        RecMarkPause("key")
    if (kind = "new")
        recPwBox := {win: f.win, ctrl: f.ctrl, classic: RecPasswordClassic(f.cls), el: f.el, rect: f.rect, label: f.label, idx: 0, name: ""}
    recPwSame := (kind = "same")
    recPwBurst := lastCharTick := recLastAct := A_TickCount
    UpdateRecBar("Typing into a password box — not recorded.`nThe workflow will ask for it.", true)
    return true
}

; The decision for a burst starting now, from plain values: "same" - the box
; of the last password (mem), with nothing but clicks in it and noted pauses
; since its ask step, so it goes on with that password; "new" - a password
; box (Windows' mark, or its name); "" - an ordinary box, typed as text.
; mem = recPwBox, f = RecFocusRead's answer, steps / meta / startCount = the
; steps, this take's metadata (recMeta, parallel to the steps after
; startCount) and where the take began.
RecPwStartKind(mem, f, steps, meta, startCount) {
    if (RecPwAfterOk(mem, steps, meta, startCount) && RecPwSameSpot(mem, f))
        return "same"
    return RecIsPasswordBox(f.cls, f.style, f.uia, f.named) ? "new" : ""
}

; Since mem's ask step, has nothing happened but clicks in its window and
; pauses? True when the ask is still at its index (same type and name), and
; every step after it is a click, double-click, right-click or drag (a
; drag-select of the text) in mem's top-level window, or a pause the
; recorder noted itself (a wait: only RecMarkPause pushes one during a take,
; with no window) - no typed text, no key, no window switch, nothing else.
RecPwAfterOk(mem, steps, meta, startCount) {
    if (!IsObject(mem) || !mem.idx || mem.idx <= startCount || mem.idx > steps.Length)
        return false
    s := steps[mem.idx]
    if (s[1] != "ask" || s[2] != mem.name)
        return false
    i := mem.idx
    while (++i <= steps.Length) {
        k := i - startCount
        m := (k >= 1 && k <= meta.Length && IsObject(meta[k])) ? meta[k] : ""
        if !IsObject(m)
            return false
        t := steps[i][1]
        if (t = "wait") {
            if m.hwnd
                return false
        } else if (t = "click" || t = "dblclick" || t = "rclick" || t = "drag") {
            if (m.hwnd != mem.win)
                return false
        } else
            return false
    }
    return true
}

; Is the focus f the box mem remembers? It must be in mem's top-level window.
; A classic edit control (then or now): the same control handle. Anything
; else: UIA says it is the same element, or its rectangle overlaps the
; remembered one by more than half of the smaller of the two AND it is a
; password box in its own right AND it has the remembered box's name (a page
; that rebuilt the box when its eye was clicked keeps its label - while an
; ordinary box put in the same place afterwards, a one-time code, and a
; masked "PIN" or "Security code" box on the next page are not taken for it).
RecPwSameSpot(mem, f) {
    if (!IsObject(mem) || !mem.win || f.win != mem.win)
        return false
    if (mem.classic || RecPasswordClassic(f.cls))
        return f.ctrl && f.ctrl = mem.ctrl
    if f.same
        return true
    return RecRectsOverlapHalf(mem.rect, f.rect) && RecIsPasswordBox(f.cls, f.style, f.uia, f.named)
        && f.label == mem.label
}

; After a pause inside a password burst: does the focus still belong to it?
; Yes for a password box, and for the burst's own box (mem) whatever Windows
; says about it now (its eye was clicked during the pause).
RecPwStillIn(mem, f) {
    return RecIsPasswordBox(f.cls, f.style, f.uia, f.named) || RecPwSameSpot(mem, f)
}

; Do two rectangles ({x, y, w, h}) overlap by more than half of the smaller
; one's area? False when either is missing.
RecRectsOverlapHalf(a, b) {
    if (!IsObject(a) || !IsObject(b))
        return false
    w := Min(a.x + a.w, b.x + b.w) - Max(a.x, b.x)
    h := Min(a.y + a.h, b.y + b.h) - Max(a.y, b.y)
    if (w <= 0 || h <= 0)
        return false
    return 2 * w * h > Min(a.w * a.h, b.w * b.h)
}

; Does the classic test alone decide for a control of this class? True for
; an edit control (its class names "Edit": Windows' own, RichEdit, WinForms,
; Delphi, MFC), whose ES_PASSWORD style says it all.
RecPasswordClassic(cls) {
    return InStr(cls, "Edit") ? true : false
}

; The decision, from what was read: an edit control is a password box when
; its style has ES_PASSWORD (0x20); any other control when UIA said so
; (uia = 1) or its name passes the secret rule (named = 1). Nothing read,
; or a failed read, is "not a password box".
RecIsPasswordBox(cls, style, uia, named := 0) {
    if RecPasswordClassic(cls)
        return (style & 0x20) ? true : false
    return uia = 1 || named = 1
}

; The input name a password burst becomes: "Password", or "Password 2",
; "Password 3"... — the first that no value of the workflow (this take
; included) already uses.
RecPasswordName() {
    global steps
    taken := Map(), taken.CaseSense := false
    for nm in RecValueNames(steps)
        taken[nm] := true
    nm := "Password", k := 1
    while taken.Has(nm)
        k += 1, nm := "Password " k
    return nm
}

; Does this key edit a password being typed (so it belongs to the burst)?
; Backspace, Delete, Insert, the left/right arrows, Home and End with or
; without Ctrl/Shift; Ctrl+A/C/V/X/Y/Z; any Ctrl+Alt+character (AltGr). Not
; Tab, Enter, Escape, Up/Down or a Win or Alt shortcut: those move on.
RecPwEditKey(key, ctrl, alt, win) {
    if win
        return false
    if (ctrl && alt)
        return StrLen(key) = 1
    if alt
        return false
    if (key ~= "i)^(Backspace|Delete|Del|Insert|Ins|Left|Right|Home|End)$")
        return true
    return ctrl && (key ~= "i)^[acvxyz]$")
}

; May this key put the start of a password into a box: a paste (Ctrl+V,
; Shift+Insert) or an AltGr character (Ctrl+Alt+character)?
RecPwStartKey(key, ctrl, alt, win, shift) {
    if win
        return false
    if (ctrl && alt)
        return StrLen(key) = 1
    if (ctrl && !alt && key = "v")
        return true
    return shift && !ctrl && !alt && (key ~= "i)^(Insert|Ins)$")
}

RecKeyDown(h, vk, sc) {
    global recording, typedBuf, recLastAct, recSuppress, recPwBurst, lastCharTick, recPwBox, steps, recMeta, recStartCount
    if (!recording || recSuppress)
        return
    key := GetKeyName(Format("vk{:x}sc{:x}", vk, sc))
    if (key = "" || key ~= "i)^(L|R)?(Shift|Ctrl|Control|Alt|Win)$")
        return
    if !IsObject(ClassifyWindow(WinExist("A")))
        return
    ctrl := GetKeyState("Ctrl")
    alt := GetKeyState("Alt")
    win := GetKeyState("LWin") || GetKeyState("RWin")
    shift := GetKeyState("Shift")
    if (key = "x" && ctrl && alt && shift)
        return                              ; the stop-recording hotkey, not a workflow step
    if (key = "h" && ctrl && alt && shift)
        return                              ; the mark-hover hotkey, not a workflow step
    if (key = "i" && ctrl && alt && shift)
        return                              ; the ask-for-input hotkey, not a workflow step
    if (key = "c" && ctrl && alt && shift)
        return                              ; the mark-collect hotkey, not a workflow step
    mods := (ctrl ? "^" : "") (alt ? "!" : "") (win ? "#" : "")
    ; Inside a password burst, a key that edits the password (Backspace,
    ; Delete, the arrows, Home/End, select-all, cut/copy/paste, undo, or an
    ; AltGr character, which arrives as Ctrl+Alt+key) is part of it: nothing
    ; is recorded, and the burst goes on.
    if (recPwBurst && RecPwEditKey(key, ctrl, alt, win)) {
        recLastAct := A_TickCount
        return
    }
    ; A paste, or an AltGr character, with nothing typed yet may be the
    ; start of a password (pasted from a password manager): the focus is
    ; read, as for a typed first character, and a password box starts a
    ; burst instead of a key step. Critical, like RecChar: the next
    ; characters wait for the answer.
    if (!recPwBurst && typedBuf = "" && RecPwStartKey(key, ctrl, alt, win, shift)) {
        Critical
        if RecPwBegin(true)
            return
    }
    ; An editing key (End, Backspace, an arrow...) pressed first after a
    ; click back into the last password's box goes on with that password,
    ; like a typed character would: otherwise it would become a key step
    ; that edits the password at replay, and the typing after it a second
    ; password. The focus is read only when the steps since that password's
    ; ask allow it (RecPwAfterOk, no COM).
    if (!recPwBurst && typedBuf = "" && RecPwEditKey(key, ctrl, alt, win)
            && RecPwAfterOk(recPwBox, steps, recMeta, recStartCount)) {
        Critical
        if RecPwBegin(true, true) {
            recLastAct := A_TickCount
            return
        }
    }
    if (key = "Backspace" && mods = "") {
        if (typedBuf != "") {               ; natural correction: un-type the last char
            typedBuf := SubStr(typedBuf, 1, -1)
            recLastAct := A_TickCount       ; a correction is activity too
            UpdateRecBar("Typing: `"" typedBuf "`"")
        } else {
            RecMarkPause("key")
            RecPush(["keys", "{Backspace}", "", ""], "Press Backspace", WinExist("A"))
            recLastAct := A_TickCount
        }
        return
    }
    isSpecial := key ~= "i)^(Enter|NumpadEnter|Tab|Escape|Backspace|Delete|Del|Insert|Ins|Home|End|PgUp|PgDn|Up|Down|Left|Right|AppsKey|PrintScreen|Pause|F\d\d?)$"
    if (mods = "" && !isSpecial)
        return                              ; plain character — OnChar records it
    if (mods != "" && !isSpecial && StrLen(key) != 1)
        return                              ; modifier + exotic key (volume etc.) — skip
    FlushTypedText()
    RecMarkPause("key")             ; e.g. typed a name, waited for the
                                    ; suggestion list, THEN pressed Down
    combo := mods (shift ? "+" : "") "{" key "}"
    RecPush(["keys", combo, "", ""], "Press " combo, WinExist("A"))
    recLastAct := A_TickCount
}

; Write the typing waiting in typedBuf down as a Type step. A password burst
; becomes an ask step instead — the workflow asks for the password each run —
; dated by its last character, like the Type step. A burst that went on with
; the last password (recPwSame) pushes nothing: that ask stands for it all.
FlushTypedText() {
    global typedBuf, lastCharTick, recPwBurst, recPwBox, recPwSame
    if recPwBurst {
        tk := recPwBurst
        recPwBurst := 0
        if recPwSame {
            recPwSame := false
            return
        }
        nm := RecPasswordName()
        idx := RecPush(["ask", nm, "", ""], "Password box — the workflow will ask for `"" nm "`"", 0, tk)
        if IsObject(recPwBox)
            recPwBox.idx := idx, recPwBox.name := nm
        return
    }
    if (typedBuf = "")
        return
    RecPush(["text", typedBuf, "", ""], "Typed `"" typedBuf "`"", 0, lastCharTick)   ; when it was typed, not flushed
    typedBuf := ""
}

; Identify a window for focusing later; "" = not usable (our own
; GUI, the taskbar/desktop, Voice Access itself, etc.).
ClassifyWindow(hwnd) {
    if !hwnd
        return ""
    try {
        pid := WinGetPID(hwnd)
        exe := WinGetProcessName(hwnd)
        cls := WinGetClass(hwnd)
        title := WinGetTitle(hwnd)
    } catch
        return ""
    if (pid = DllCall("GetCurrentProcessId"))
        return ""
    if (cls = "" || cls ~= "^(Shell_TrayWnd|Shell_SecondaryTrayWnd|Progman|WorkerW|NotifyIconOverflowWindow|Windows\.UI\.Core\.CoreWindow|XamlExplorerHostIslandWindow|XamlExplorerHostIslandWindow_WASDK)$")
        return ""
    if (exe ~= "i)^(VoiceAccess|TextInputHost|SearchHost|StartMenuExperienceHost|ShellExperienceHost)\.exe$")
        return ""
    ; Explorer folders: generic exe, useful title. Grab the folder's
    ; real path too, so playback can reopen it if it's been closed.
    if (cls = "CabinetWClass" && title != "") {
        folder := RegExReplace(title, "\s-\sFile Explorer$", "")
        path := ExplorerPath(hwnd)
        return {crit: folder " ahk_class CabinetWClass"
              , cmd: path != "" ? 'explorer.exe "' path '"' : ""}
    }
    ; UWP apps: also a generic exe; scope the title to the host.
    if (exe = "ApplicationFrameHost.exe" && title != "")
        return {crit: title " ahk_exe ApplicationFrameHost.exe", cmd: ""}
    cmd := ""
    try cmd := WinGetProcessPath(hwnd)
    return {crit: "ahk_exe " exe, cmd: cmd}
}

; ============================================================
;  Test run / save / delete
; ============================================================

; "" if the if/else/endif blocks are balanced, else a message naming the first
; problem. Unbalanced blocks silently skip the rest of a run (a false-positive
; "all steps ran"), so Test and Save refuse until it's fixed.
BlockBalanceError(steps) {
    depth := 0
    for i, s in steps {
        switch s[1] {
            case "if":    depth += 1
            case "else":  if (depth = 0)
                              return "Step " i ": 'Otherwise (else)' has no matching 'If' above it."
            case "endif": if (depth = 0)
                              return "Step " i ": 'End if' has no matching 'If' above it."
                          else
                              depth -= 1
        }
    }
    if (depth > 0)
        return depth " 'If' step" (depth > 1 ? "s are" : " is") " missing a matching 'End if'."
    return ""
}

; {{names}} nothing in this workflow sets — since the input rule (2026-11-10)
; only names in the excepted fields (a keys step, a capture command line, a
; rename/move's file; WfUndefinedVars): every other unknown name is an INPUT
; and is asked for, not warned about. A WARNING, never a block: a Set inside
; an if-branch is perfectly legitimate — so this asks rather than refuses.
; The text is WfUndefinedWarning's (pinned by tests\studio-steps-selftest.ahk);
; it carries the inputs line too when there is one. Silent in the normal case.
UndefinedVarsOk(steps) {
    global g
    warn := WfUndefinedWarning(steps)
    if (warn = "")
        return true
    return MsgBox(warn, "Workflow Studio", "YesNo Icon! Owner" g.Hwnd) = "Yes"
}

TestRun(*) {
    global steps, g, currentPhrase, wfRunName, wfSelection, wfRunAbortCheck
    ; One test at a time: a second Test press while one runs (the button is
    ; still there during the half-second before the Studio hides) would
    ; nest a run, show the Studio mid-test, and its clean-up would switch
    ; the first test's Esc stop off (2026-11-10).
    static testing := false
    if testing {
        SB("A test is already running " Chr(0x2014) " press Esc to stop it.")
        return
    }
    StopRecording(false)
    if !steps.Length {
        SB("Nothing to run — record or add steps first.")
        return
    }
    if (berr := BlockBalanceError(steps)) {
        MsgBox(berr, "Workflow Studio", "Icon! Owner" g.Hwnd)
        return
    }
    if !UndefinedVarsOk(steps)
        return
    ; Collect steps run for real during a test (so their grabbing is
    ; verified), but the values are only SHOWN — a test never writes to
    ; the workflow's sheet.
    collected := Map()
    collected.CaseSense := false
    vars := Map()                       ; every named value, so a test shows
    vars.CaseSense := false             ; what each {{Name}} actually became
    ; Name the run so its log lines and record say which workflow this was
    ; (an unnamed one lands under "Unnamed" and tells you nothing later).
    wfRunName := currentPhrase != "" ? StrReplace(currentPhrase, " ") : "StudioDraft"
    ; A fresh Explorer-selection snapshot per test ({{selected_file}}): the
    ; Studio lives on between tests, and the user may pick another file.
    wfSelection := ""
    ; Esc stops a test (2026-11-10): a waitfile step can wait two minutes
    ; with the Studio hidden. Same mechanism as the loop's Stop button — the
    ; engine's abort hook (wfRunAbortCheck), polled between steps and inside
    ; every wait, ends the run quietly as "stopped". The hotkey exists only
    ; for the test's duration and everything is put back in the finally.
    ; "~": Esc still reaches whatever has the focus — the engine's own input
    ; and failure dialogs close on Esc too. "$" (keyboard hook): the engine's
    ; own Send of {Esc} in a keys step doesn't stop the test.
    testStop := false
    prevAbort := wfRunAbortCheck
    escHot := false
    ok := false
    SB("Testing — Press Esc to stop the test.")
    testing := true
    try {
        wfRunAbortCheck := (*) => testStop
        try {
            Hotkey("~$Esc", (*) => (testStop := true), "On")
            escHot := true
        }
        g.Hide()
        Sleep(500)
        ok := RunWorkflowSteps(steps, , collected, vars)
    } finally {
        if escHot
            try Hotkey("~$Esc", "Off")
        wfRunAbortCheck := prevAbort
        testing := false
        g.Show()
    }
    if (!ok && WfRunOutcome() = "stopped") {
        SB("Test stopped — you pressed Esc.")
        return
    }
    if (ok && vars.Count) {
        ; A secret input (a password) is never shown: "(hidden)" — nor
        ; inside another value built from it (a Set of {{Password}}).
        got := "", secrets := WfSecretValues(vars)
        for l, v in vars
            got .= (got != "" ? "`n" : "") "{{" l "}}:  "
                . (WfIsSecretInput(l) ? "(hidden)"
                    : Abbrev(StrReplace(StrReplace(WfHideSecrets(v, secrets), "`r", ""), "`n", "  "), 80))
                . (collected.Has(l) ? "     (a real run saves this to your sheet)" : "")
        MsgBox("Test run completed — all " steps.Length " steps ran.`n`n"
            . "Values:`n" got, "Workflow Studio", "Owner" g.Hwnd)
        SB("Test run completed — all " steps.Length " steps ran.")
        return
    }
    SB(ok ? "Test run completed — all " steps.Length " steps ran."
        : WfRunOutcome() = "error" ? "Test run didn't start (details were just shown)."
          : "Test run stopped — a step failed (details were just shown).")
}

; Write the workflow's three artifacts (+ its Start Menu entries).
;
; A workflow that already has a name saves straight over itself: no name
; prompt, no "here's your phrase" popup. Nothing about a re-save needs
; deciding or announcing — the name can't have changed and the phrase is
; already known — so the dialogs were pure friction on the edit-test-save
; loop. Only a brand-new workflow is asked for a name, and only it gets the
; popup teaching the two phrases it just gained.
;
; closeAfter (the "Save and Close" button): exit once saved. Recording is
; stopped and the autosave cleared by then, so this is the same clean exit
; CloseStudio does — minus its discard prompt, which can't fire on a list
; that was just saved.
;
; typedName: the phrase already typed in the Recording Finished dialog,
; used instead of asking when the workflow has no name yet. Otherwise the
; name prompt offers a name typed there but not saved (recPendingName).
SaveWorkflow(closeAfter := false, typedName := "") {
    global steps, dirty, currentPhrase, root, g, recPendingName
    StopRecording(false)
    if !steps.Length {
        SB("Nothing to save — record or add steps first.")
        return
    }
    if (berr := BlockBalanceError(steps)) {
        MsgBox(berr, "Workflow Studio", "Icon! Owner" g.Hwnd)
        return
    }
    if !UndefinedVarsOk(steps)
        return
    resave := (currentPhrase != "")     ; loaded from the dropdown, or saved earlier
    phrase := resave ? currentPhrase : typedName != "" ? typedName : SaveNameDialog(recPendingName)
    if (phrase = "")
        return
    base := StrReplace(phrase, " ")
    ; The name rules (WorkflowNameProblem, shared with the Recording Finished
    ; dialog). VoiceKit's own tools are refused even on a re-save (a
    ; workflow saved under such a name before the check): a workflow stub
    ; under one of their names would overwrite the tool's own script — the
    ; Studio's included, whose source carries the stub marker text itself.
    ; The next Save then asks for a new name.
    if ((why := WorkflowNameProblem(phrase)) != "") {
        if (resave && VkDeleteProtected(base)) {
            MsgBox("'" phrase "' is the name of one of VoiceKit's own tools, so a workflow can't use it."
                . " Click Save again to give this workflow a different name.", "Workflow Studio", "Icon! Owner" g.Hwnd)
            currentPhrase := ""
        } else
            MsgBox(why, "Workflow Studio", "Icon! Owner" g.Hwnd)
        return
    }
    ; A NEW name that's already a saved workflow used to replace it without
    ; a word. Ask first. (Re-saving the loaded workflow is what Save is for,
    ; and stays silent.)
    if (!resave && (existing := SavedWorkflowBase(base)) != "") {
        if !ConfirmReplaceDialog(SpaceOut(existing), steps.Length)
            return
        base := existing
    }
    macroFile := root "\macros\" base ".ahk"

    content := "; " phrase " — VoiceKit workflow. Edit it by saying: open workflow studio`n"
    for s in steps
        content .= s[1] "|" WfEncode(s[2]) "|" WfEncode(s[3]) "|" WfEncode(s.Length >= 4 ? s[4] : "") "`n"
    f := FileOpen(root "\workflows\" base ".steps.txt", "w", "UTF-8")
    f.Write(content)
    f.Close()

    f := FileOpen(macroFile, "w", "UTF-8")
    f.Write(WfStubContent(phrase, base))
    f.Close()

    ; Name the shortcut by SpaceOut(base) — the same name the dropdown,
    ; DeleteWorkflow and first-run reinstall all use — so they never drift
    ; apart (they did for names with a digit right after a letter, which
    ; orphaned the .lnk on delete).
    disp := SpaceOut(base)
    EnsureVoiceShortcut(disp, macroFile)
    MakeLoopShortcut(root, base, disp)     ; companion "loop <disp>" entry (repeats until stopped)

    Log(root, "workflow | " phrase " | workflows\" base ".steps.txt")
    currentPhrase := disp
    recPendingName := ""
    dirty := false
    ClearAutosave()          ; the take is safely persisted now
    RefreshWorkflowList(disp)
    ; Its inputs, as information, not a warning (2026-11-10: every {{Name}}
    ; nothing sets is asked for now — "a {{Column}} is a column").
    inputsLine := WfInputsLine(steps)
    if !resave                       ; first save: teach the phrases it just gained
        MsgBox("Saved.`n`nTo run it, say:   open " disp
            . "`nTo repeat it over and over, say:   open loop " disp "   (click Stop Looping to end)"
            . (inputsLine != "" ? "`n`n" inputsLine : "")
            . "`n`n(First time only: give Windows a few seconds to learn the new phrases.)", "Workflow Studio", "Owner" g.Hwnd)
    else if !closeAfter {
        ; One line: the status bar shows one (2026-11-10: a second line
        ; with the inputs was cut off). With inputs, the short form.
        brief := WfInputsBrief(steps)
        SB(brief != "" ? "Saved '" disp "' " Chr(0x2014) " " brief "."
            : "Saved '" disp "' — " steps.Length " steps. Say `"open " disp "`" to run it.")
    }
    if !closeAfter
        return
    g.Hide()                         ; go away instantly; the tray confirms the save
    if resave
        Notify("Saved '" disp "' — " steps.Length " steps.")
    ExitApp()
}

; The rules for a NEW workflow name — one copy, used by the Recording
; Finished dialog's name box and by Save: "" when the name can be used, else
; one plain sentence of at most 90 characters (the dialog's message line
; holds three lines). typed is cleaned first, as Save cleans it. Refused, in
; this order: a name that cleans to nothing; a Windows device name; one of
; VoiceKit's own tools; a macros\<name>.ahk that exists and is not a
; workflow's; for a workflow not saved yet, a Start Menu entry "loop <name>"
; that already answers "open loop <name>". A saved WORKFLOW of that name is
; not refused here: Save asks before replacing it.
WorkflowNameProblem(typed) {
    global root
    phrase := CleanPhrase(typed)
    base := StrReplace(phrase, " ")
    q := StrLen(phrase) > 20 ? SubStr(phrase, 1, 20) "…" : phrase
    if (phrase = "")
        return "Give it a name — that's what you'll say to run it."
    if IsReservedName(base)
        return '"' q '" is a name Windows keeps for itself — pick another name.'
    if VkDeleteProtected(base)
        return '"' q '" is one of VoiceKit' "'" 's own tools — pick another name.'
    macroFile := root "\macros\" base ".ahk"
    if (FileExist(macroFile) && !IsWorkflowStub(macroFile))
        return 'Another automation is already called "' q '" — pick another name.'
    ; A NEW workflow also gets an "open loop <name>" entry, and must not take
    ; that phrase from another automation (a launch macro someone named
    ; "loop ..."). A workflow saved before (its steps file or its stub is
    ; there) owns its loop entry, so a re-save is never refused for it.
    if (!FileExist(root "\workflows\" base ".steps.txt") && !FileExist(macroFile)
        && FileExist(VoiceMacrosDir() "\loop " SpaceOut(base) ".lnk"))
        return 'The phrase "open loop ' q '" is already taken — pick another name.'
    return ""
}

DeleteWorkflow(*) {
    global ddl, ddlMap, root, g
    sel := ddl.Text
    if !ddlMap.Has(sel) {
        SB("Pick a saved workflow in the dropdown first.")
        return
    }
    if (MsgBox("Delete workflow '" sel "'?`n`nThis removes the workflow and its voice phrases (open " sel " and open loop " sel "). It can't be undone.",
        "Workflow Studio", "YesNo Icon! Owner" g.Hwnd) != "Yes")
        return
    base := ddlMap[sel]
    DeleteWorkflowArtifacts(root, base, sel)     ; steps, stub, .lnks, companion hotkey
    Log(root, "deleted workflow | " sel)
    NewWorkflowState()
    RefreshWorkflowList()
    SB("Deleted '" sel "'.")
}

; ============================================================
;  Misc
; ============================================================
ShowHelp(*) {
    global g
    MsgBox("Recording (the easy way):`n"
        . "  1.  Click Record (or press F9) — the Studio hides, a REC bar floats bottom-left.`n"
        . "  2.  Just do the task. Window switches, clicks, drags and typing are captured.`n"
        . "       Clicks are remembered by the NAME of what you clicked, so they keep`n"
        . "       working when windows move. Double-clicking a file in Explorer records`n"
        . "       `"Open <that file>`" with its full path.`n"
        . "  3.  Click Stop on the REC bar (or say `"click stop`"). Recording Finished`n"
        . "       says what was tidied: tick what changes each run, name it, Save.`n"
        . "  4.  Test plays it. Save makes it a voice command: say `"open <name>`".`n`n"
        . "Keys while recording — hold Ctrl+Alt+Shift and press:`n"
        . "  H   hover: point at something whose menu opens when the mouse rests on it`n"
        . "  I   ask: playback asks you for a value here each run (you label it)`n"
        . "  C   collect: select text first; playback copies it to the workflow's sheet`n"
        . "  X   stop: the same as the Stop button`n`n"
        . "Passwords: what you type into a password box VoiceKit recognises is not`n"
        . "recorded — the workflow asks for it when it runs and never saves it.`n"
        . "A box whose `"show password`" eye you clicked is still left out when its`n"
        . "name says password or PIN, or when you had already begun typing into it.`n"
        . "An input with password, passcode, passphrase or PIN in its name is hidden too.`n"
        . "In a Remote Desktop or Citrix window, a Java program, a custom-drawn box,`n"
        . "or when a password manager types for you, VoiceKit can't tell a password`n"
        . "box from a normal one; nor can it when a page moves you into one by itself`n"
        . "as you type. The password IS recorded there — don't type a real one there.`n"
        . "A password typed into a loop's sheet is used as it is — that file is plain text.`n`n"
        . "The Options button: close browser tabs before recording, maximize windows`n"
        . "while recording, record clicks by position only (for this session), record`n"
        . "raw input only, and vary click positions when running.`n`n"
        . "Pauses you take while recording become Wait steps — delete any you don't`n"
        . "want. Steps marked ⚠ were captured by position only and are the first thing`n"
        . "to fix if playback misses. Scrolling isn't recorded. Every button is`n"
        . "voice-clickable — say `"click`" plus its word.`n`n"
        . "See everything you've made in one place: say `"open voice kit`".",
        "Workflow Studio — help", "Owner" g.Hwnd)
}

CloseStudio(*) {
    global dirty
    StopRecording(false)
    if (dirty && !ConfirmDiscard())
        return true
    ClearAutosave()          ; clean exit — nothing to recover
    ExitApp()
}

ConfirmDiscard() {
    global g
    return MsgBox("Discard unsaved changes to this workflow?", "Workflow Studio", "YesNo Icon? Owner" g.Hwnd) = "Yes"
}

; ---- "Close browser tabs before recording" toggle ----
; Close every open window of the common browsers, so a recording starts from
; a clean browser. WinGetList (hidden-window detection off) returns only the
; real, visible top-level windows. WinClose is graceful (WM_CLOSE): a window
; with nothing unsaved closes on its own. If a window is STILL up after a few
; seconds, a browser prompt is holding it open — almost always the "Leave
; site? / Changes you made may not be saved" (beforeunload) dialog. We must
; NOT blindly confirm that: its default button discards the user's unsaved
; work, and session restore only brings back URLs, not typed-but-unsaved
; content. So we leave any such window open and report the count, letting the
; user decide. Returns the number of windows that refused to close.
CloseBrowserTabs() {
    exes := RecBrowserExes()
    ToolTip("Closing browser tabs...")
    stuck := 0
    for exe in exes {
        for hwnd in WinGetList("ahk_exe " exe) {
            if !WinExist("ahk_id " hwnd)
                continue
            try WinClose(hwnd)
            if !WinWaitClose("ahk_id " hwnd, , 3)   ; blocked by an unsaved-changes prompt
                stuck++
        }
    }
    ToolTip()
    if stuck
        Notify(stuck " browser window(s) look like they have unsaved changes, so they were "
             . "left open (nothing was discarded). Close them yourself for a clean recording.")
    Sleep(300)                       ; let focus settle before recording
    return stuck
}

; The options persist across sessions in logs\settings.ini — all but
; "Record clicks by position only", which lasts only for the session it is
; ticked in (see LoadSettings).
SettingsFile() {
    global root
    return root "\logs\settings.ini"
}
; Fills the five option globals (optCloseTabs, optMaxWins, optCoordsOnly,
; optRawInput, optJitter) at start-up. The recorder reads these globals, never
; a check box: the boxes live in the Options dialog, and a control of a
; closed dialog can't be read.
LoadSettings() {
    global optCloseTabs, optMaxWins, optCoordsOnly, optRawInput, optJitter, wfClickJitterPx
    optCloseTabs := (IniRead(SettingsFile(), "Studio", "CloseBrowserTabs", "0") = "1")
    optMaxWins := (IniRead(SettingsFile(), "Studio", "MaximizeWhileRecording", "1") = "1")
    ; Position-only recording is never carried over: left on by accident it
    ; silently recorded every later click without a name, and a click without
    ; a name replays by screen position alone. A value saved by an older
    ; version is turned off in the file once; a failed write must not stop
    ; the Studio starting.
    optCoordsOnly := 0
    if (IniRead(SettingsFile(), "Studio", "CoordsOnly", "0") = "1")
        try IniWrite(0, SettingsFile(), "Studio", "CoordsOnly")
    optRawInput := (IniRead(SettingsFile(), "Studio", "RawInput", "0") = "1")
    ; [Workflow] ClickJitter is pixels, not a flag — the option is the
    ; on/off face of it, and someone who wants a different amount can put a
    ; number in the file without the option overwriting it on load. Try-wrapped:
    ; this runs at startup, and a hand-edited non-number must not kill the
    ; Studio launch (every other read here compares strings and can't throw).
    jit := 3
    try jit := Integer(IniRead(SettingsFile(), "Workflow", "ClickJitter", "3"))
    optJitter := (jit > 0)
    ; Also prime the engine's in-process override: Test runs the engine in
    ; THIS process, and WfClickJitter() caches its ini read — without this,
    ; toggling the option wouldn't affect Test until the Studio restarted.
    wfClickJitterPx := jit
}
SaveSettings(*) {
    global optCloseTabs, optMaxWins, optRawInput, optJitter, wfClickJitterPx
    EnsureDir(RegExReplace(SettingsFile(), "\\[^\\]+$"))
    IniWrite(optCloseTabs ? 1 : 0, SettingsFile(), "Studio", "CloseBrowserTabs")
    IniWrite(optMaxWins ? 1 : 0, SettingsFile(), "Studio", "MaximizeWhileRecording")
    IniWrite(optRawInput ? 1 : 0, SettingsFile(), "Studio", "RawInput")
    ; Ticking restores the default 3 px only when it was off; a custom amount
    ; already in the file survives a tick of any other option.
    cur := 3
    try cur := Integer(IniRead(SettingsFile(), "Workflow", "ClickJitter", "3"))
    jit := optJitter ? (cur > 0 ? cur : 3) : 0
    IniWrite(jit, SettingsFile(), "Workflow", "ClickJitter")
    wfClickJitterPx := jit          ; keep this process's Test in step (see LoadSettings)
}

; The Options button: the four recording options and the one playback option,
; in a small dialog of their own so the main window stays calm. The boxes are
; built from the option globals each time it opens. A click sets its global
; and saves at once, as the boxes on the main window used to, so Close,
; Escape and the X all keep the change. Raw-input mode records only what the
; user actually does, so the Maximize box (which both resizes windows and
; records move|max steps) is greyed while it is ticked; its own value is
; kept, so unticking raw brings back whatever it was.
OptionsDialog(*) {
    global g, optCloseTabs, optMaxWins, optCoordsOnly, optRawInput, optJitter
    d := Gui("+AlwaysOnTop +Owner" g.Hwnd, "Options")
    d.SetFont("s10", "Segoe UI")
    d.MarginX := 18, d.MarginY := 14
    cTabs := d.AddCheckBox("xm", "Close browser tabs before recording")
    cMax := d.AddCheckBox("xm y+8", "Maximize windows while recording  (steadier playback)")
    cPos := d.AddCheckBox("xm y+8", "Record clicks by position only  (skip element names — for maps, canvases, games)")
    cRaw := d.AddCheckBox("xm y+8", "Record raw input only  (no auto Waits, window switches, or maximizing — just what you do)")
    ; The one PLAYBACK option: the others change what gets recorded. It is
    ; stored under [Workflow] (not [Studio]) because the engine reads it —
    ; every run, not just the ones started from the Studio.
    cJit := d.AddCheckBox("xm y+8", "Vary click positions slightly when running  (clicking the same pixel every pass looks automated)")
    btnClose := d.AddButton("xm y+16 w120 Default", "Close")
    cTabs.Value := optCloseTabs ? 1 : 0
    cMax.Value := optMaxWins ? 1 : 0
    cPos.Value := optCoordsOnly ? 1 : 0
    cRaw.Value := optRawInput ? 1 : 0
    cJit.Value := optJitter ? 1 : 0
    cMax.Enabled := !optRawInput
    Clicked(*) {
        global optCloseTabs, optMaxWins, optCoordsOnly, optRawInput, optJitter
        optCloseTabs := cTabs.Value, optMaxWins := cMax.Value, optCoordsOnly := cPos.Value
        optRawInput := cRaw.Value, optJitter := cJit.Value
        cMax.Enabled := !optRawInput
        SaveSettings()
    }
    for c in [cTabs, cMax, cPos, cRaw, cJit]
        c.OnEvent("Click", Clicked)
    btnClose.OnEvent("Click", (*) => d.Destroy())
    d.OnEvent("Close", (*) => d.Destroy())
    d.OnEvent("Escape", (*) => d.Destroy())
    ThemeShowModal(d, g, , btnClose)
}

SB(text) {
    global statusBar
    statusBar.Text := text          ; status is a themed Text control, not a StatusBar
}
