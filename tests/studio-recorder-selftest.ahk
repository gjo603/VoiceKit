#Requires AutoHotkey v2.0
#SingleInstance Off
; ============================================================
;  Self-test for the Workflow Studio recorder's name capture and its
;  remembered settings (macros\WorkflowStudio.ahk):
;
;  - RecNameUsable: which names a recording may keep, by table (MSAA roles
;    and UIA control types both).
;  - CaptureTarget / PickNameAt: MSAA first, then ONE UIA point lookup only
;    when MSAA's answer can't be used; position-only mode asks neither.
;  - RecWarmBrowser: one UIA point query per new browser window in a take
;    -- none for the Studio's own process, a window already warmed, a
;    non-browser, a child window or a window covered at its middle.
;  - RecWarmAll (StartRecording's warm-up): UIA started once, the previous
;    take forgotten, hidden and minimized browser windows skipped; and, by
;    reading the source, that the warm-up runs only from StartRecording
;    (before RecTick starts) and RecTick (before its raw-mode return) --
;    never from the click or hover hooks.
;  - LoadSettings / SaveSettings: "Record clicks by position only" is never
;    carried over to the next session, and every other setting is.
;  - The time CaptureTarget takes inside the click hook in the worst case
;    (MSAA unusable, UIA asked), against real windows of another process.
;
;  The Studio is never launched (#SingleInstance Force would kill an open
;  Studio, and its top level registers hotkeys): the functions are LIFTED
;  out of its source into two throwaway child scripts in %TEMP%, the way
;  tests\studio-steps-selftest.ahk lifts StepDialog. Child A replaces MSAA,
;  UIA and the warm-up query with counting stand-ins; child B uses the real
;  libraries against studio-recorder-selftest-target.ahk. Each child writes
;  CHECK|<1 or 0>|<name>|<detail> lines, relayed here.
;
;  ASCII only. Writes PASS/FAIL to studio-recorder-selftest.result.
; ============================================================
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("studio-recorder-selftest")
suiteT0 := A_TickCount
myPid := DllCall("GetCurrentProcessId", "uint")
fx := A_Temp "\vk-recorder-selftest-" myPid
try DirDelete(fx, true)
DirCreate(fx)
childPid := 0
OnExit(Cleanup)
Cleanup(*) {            ; returns 0: a non-zero OnExit return would veto the exit
    global childPid, fx
    if (childPid && ProcessExist(childPid))
        ProcessClose(childPid)
    try FileSetAttrib("-R", fx "\settings-ro.ini")
    try DirDelete(fx, true)
    return 0
}

if !TargetLaunch("studio-recorder-selftest-target.ahk", "VKRecTarget_ZZ", &tpid, 10, 300)
    TestEnd()
TargetState("webchild", , 5000)
St(k) => Integer(TargetState(k))

; ---- lift the functions out of the Studio's source ----
src := FileRead(A_ScriptDir "\..\macros\WorkflowStudio.ahk", "UTF-8")
Lift(names) {
    global src
    out := ""
    for fn in names {
        if RegExMatch(src, "ms)^" fn "\([^\r\n]*\{\h*\R.*?^\}", &m)     ; the definition, not a call
            out .= m[0] "`n`n"
        else
            Check("lift: found " fn " in WorkflowStudio.ahk", false)
    }
    return out
}
me := FileRead(A_ScriptFullPath, "UTF-8")
Block(tag) => RegExMatch(me, "s)" tag "-BEGIN\R(.*?)\R;\s*" tag "-END", &m) ? m[1] : ""
drvA := Block("CHILDA"), drvB := Block("CHILDB")
Check("lift: found both child drivers at the end of this file", drvA != "" && drvB != "")

; Run a child (warnings to stdout, never a dialog) and relay its lines.
RunChild(path, args, timeoutS := 60) {
    global childPid, fx
    outF := path ".out", errF := path ".err"
    try FileDelete(outF)
    root := A_ScriptDir "\.."
    cmd := '"' A_ComSpec '" /c ""' A_AhkPath '" /ErrorStdOut=UTF-8 /include "' root '\lib\ValidateWarnings.ahk" "'
        . path '" "' outF '" ' args ' 2> "' errF '""'
    Run(cmd, fx, "Hide", &childPid)
    if ProcessWaitClose(childPid, timeoutS) {
        RunWait('taskkill /T /F /PID ' childPid, , "Hide")
        Check("child " path " finished", false, "killed after " timeoutS " s")
    }
    childPid := 0
    txt := "", err := ""
    try txt := FileRead(outF, "UTF-8")
    try err := FileRead(errF, "UTF-8")
    n := 0
    for ln in StrSplit(StrReplace(txt, "`r"), "`n") {
        p := StrSplit(ln, "|", , 4)
        if (p.Length >= 3 && p[1] = "CHECK")
            Check(p[3], p[2] = "1", p.Length >= 4 ? p[4] : ""), n += 1
        else if (p.Length >= 2 && p[1] = "INFO")
            Say("INFO  " p[2])
    }
    Check("child " path " ran its checks to the end", InStr(txt, "DONE|"), Trim(err) != "" ? err : txt)
    return n
}

; ---------- child A: stand-ins for MSAA, UIA and the warm-up query ----------
Say("about to: child A (decisions, warm-up bookkeeping, settings)")
childA := fx "\recorder-a.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . Lift(["RecNameUsable", "PickNameAt", "CaptureTarget", "WinRelPoint", "RecWarmBrowser", "RecWarmAll", "LoadSettings", "SaveSettings"])
    . drvA "`n", childA, "UTF-8")
RunChild(childA, St("web") " " St("fox") " " St("main") " " St("webchild") ' "' fx '" ' St("webmin"))

; ---------- where the warm-up may run (read from the source) ---------------
Say("about to: warm-up call sites")
Body(fn) => RegExMatch(src, "ms)^" fn "\([^\r\n]*\{\h*\R(.*?)^\}", &m) ? m[1] : ""
bStart := Body("StartRecording"), bTick := Body("RecTick")
pWarm := InStr(bStart, "RecWarmAll()"), pTimer := InStr(bStart, "SetTimer(RecTick")
Check("StartRecording warms up before the recorder's timer starts", pWarm && pTimer && pWarm < pTimer, pWarm " " pTimer)
pTickWarm := InStr(bTick, "RecWarmBrowser("), pRaw := InStr(bTick, "if optRawInput")
Check("RecTick warms the active window before its raw-mode return", pTickWarm && pRaw && pTickWarm < pRaw, pTickWarm " " pRaw)
StrCount(h, n) => (StrLen(h) - StrLen(StrReplace(h, n))) // StrLen(n)
Check("...with one warm-up call per tick", StrCount(bTick, "RecWarm") = 1, StrCount(bTick, "RecWarm"))
for fn in ["RecClick", "RecHover", "CaptureTarget", "PickNameAt"] {
    b := Body(fn)
    Check(fn " makes no warm-up call and no UIA search (a click hook must return fast)",
        b != "" && !InStr(b, "RecWarm") && !InStr(b, "UiaFind") && !InStr(b, "Sleep"), StrLen(b) " chars")
}

; ---------- child B: the real libraries, real windows ----------------------
Say("about to: child B (real trees, timing)")
childB := fx "\recorder-b.ahk"
FileAppend("#Requires AutoHotkey v2.0`n#SingleInstance Off`n#NoTrayIcon`n"
    . '#Include "' A_ScriptDir '\..\lib\Workflow.ahk"' "`n"
    . Lift(["RecNameUsable", "CaptureTarget", "WinRelPoint"])
    . drvB "`n", childB, "UTF-8")
RunChild(childB, St("web") " " St("save") " " St("same") " " St("long") " " St("main"))

TargetStop()
Say("INFO  suite time " (A_TickCount - suiteT0) " ms")
TestEnd()

/* The two child drivers, appended after the lifted functions (never run here).
CHILDA-BEGIN
global outFile := A_Args[1]
global hWeb := Integer(A_Args[2]), hFox := Integer(A_Args[3]), hMain := Integer(A_Args[4])
global hWebChild := Integer(A_Args[5]), fixDir := A_Args[6], hWebMin := Integer(A_Args[7])
OnError(ChildErr)
ChildErr(e, mode) {
    global outFile
    try FileAppend("CHECK|0|no error in child A|" e.Message " (line " e.Line ")`n", outFile, "UTF-8")
    ExitApp(9)
}
Out(ok, name, detail := "") {
    global outFile
    FileAppend("CHECK|" (ok ? 1 : 0) "|" name "|" StrReplace(StrReplace(detail, "`n", " "), "|", "/") "`n", outFile, "UTF-8")
}

; ---- stand-ins (the real ones live in lib\Acc.ahk / lib\UIA.ahk) ----
global accAns := "", uiaAns := "", accCalls := 0, uiaCalls := 0, warmCalls := 0, warmPts := []
AccFromPoint(x, y) {
    global accAns, accCalls
    accCalls += 1
    return IsObject(accAns) ? {acc: accAns, child: 0} : ""
}
AccName(acc, child := 0) => Trim(acc.name)
AccRole(acc, child := 0) => acc.role
UiaElementAtPoint(x, y, &why?) {
    global uiaAns, uiaCalls
    uiaCalls += 1
    return uiaAns
}
UiaFromPoint(x, y) => UiaElementAtPoint(x, y)
global uiaAutoCalls := 0
UiaAuto() {
    global uiaAutoCalls
    uiaAutoCalls += 1
}
UiaName(el, stripIcons := false) => el.name
UiaControlType(el) => el.type
RecWarmPoint(x, y) {
    global warmCalls, warmPts
    warmCalls += 1
    warmPts.Push(x "," y)
}
global recWarmed := Map()
; the options (globals the Options dialog sets and the recorder reads)
global optCloseTabs := 0, optMaxWins := 0, optCoordsOnly := 0
global optRawInput := 0, optJitter := 0, wfClickJitterPx := ""
global settingsPath := fixDir "\settings.ini"
SettingsFile() => settingsPath
EnsureDir(d) {
    if !DirExist(d)
        DirCreate(d)
}

; ---- 1. RecNameUsable by table ----
long100 := "", long101 := ""
loop 100
    long100 .= "a"
long101 := long100 "b"
for row in [["Save Return", "Tax App", 0x2B, true, "an MSAA push button"]
        , ["  Save Return  ", "Tax App", 0x2B, true, "surrounding spaces are ignored"]
        , ["", "Tax App", 0x2B, false, "no name"]
        , ["   ", "Tax App", 0x2B, false, "only spaces"]
        , ["Chrome Legacy Window", "Tax App", 0x0A, false, "Chrome Legacy Window"]
        , ["Chrome Legacy Window", "Tax App", 0x2B, false, "Chrome Legacy Window whatever its role"]
        , ["Zebra Holdings - Tax App", "Zebra Holdings - Tax App", 0x2B, false, "the window's title"]
        , ["zebra holdings - tax app", "Zebra Holdings - Tax App ", 0x2B, false, "the window's title, any case"]
        , [long100, "Tax App", 0x29, true, "100 characters"]
        , [long101, "Tax App", 0x29, false, "101 characters"]
        , ["Smith, J", "Tax App", 0x22, true, "an MSAA list item (a client row is a name)"]
        , ["Main", "Tax App", 0x09, false, "MSAA window 0x09"]
        , ["Main", "Tax App", 0x0A, false, "MSAA client 0x0A"]
        , ["Main", "Tax App", 0x0F, false, "MSAA document 0x0F"]
        , ["Main", "Tax App", 0x10, false, "MSAA pane 0x10"]
        , ["Main", "Tax App", 0x12, false, "MSAA dialog 0x12"]
        , ["Clients", "Tax App", 0x21, false, "MSAA list 0x21 (the label of the rows, not a row)"]
        , ["Clients", "Tax App", 0x18, false, "MSAA table 0x18"]
        , ["Clients", "Tax App", 0x23, false, "MSAA outline 0x23"]
        , ["Smith, J", "Tax App", 0x24, true, "MSAA outline item 0x24"]
        , ["Smith, J", "Tax App", 0x1D, true, "MSAA cell 0x1D"]
        , ["Clients", "Tax App", 50008, false, "UIA List 50008"]
        , ["Clients", "Tax App", 50028, false, "UIA DataGrid 50028"]
        , ["Clients", "Tax App", 50036, false, "UIA Table 50036"]
        , ["Clients", "Tax App", 50023, false, "UIA Tree 50023"]
        , ["Smith, J", "Tax App", 50007, true, "UIA ListItem 50007"]
        , ["Smith, J", "Tax App", 50024, true, "UIA TreeItem 50024"]
        , ["Smith, J", "Tax App", 50029, true, "UIA DataItem 50029"]
        , ["Main", "Tax App", 0x11, true, "MSAA 0x11 (a neighbour of the refused roles)"]
        , ["Main", "Tax App", 50030, false, "UIA Document 50030"]
        , ["Main", "Tax App", 50032, false, "UIA Window 50032"]
        , ["Main", "Tax App", 50033, false, "UIA Pane 50033"]
        , ["Main", "Tax App", 50000, true, "UIA Button 50000"]
        , ["Main", "Tax App", 50031, true, "UIA SplitButton 50031 (between the refused types)"]
        , ["Main", "Tax App", 50005, true, "UIA Hyperlink 50005"]
        , ["Main", "Tax App", 0, true, "no type known"]]
    Out(RecNameUsable(row[1], row[2], row[3]) = row[4], "RecNameUsable: " row[5] " -> " (row[4] ? "kept" : "refused"))

; ---- 2. CaptureTarget: MSAA first, ONE UIA lookup only when MSAA can't be used ----
own := Gui("-DPIScale +ToolWindow", "Zebra Holdings - Tax App")
own.Show("NoActivate x300 y300 w200 h100")
WinGetPos(&ox, &oy, , , own)
Cap(acc, uia, nameToo := true) {
    global accAns, uiaAns, accCalls, uiaCalls, own, ox, oy
    accAns := acc, uiaAns := uia, accCalls := 0, uiaCalls := 0
    return CaptureTarget(ox + 10, oy + 20, own.Hwnd, nameToo)
}
r := Cap({name: "Save Return", role: 0x2B}, {name: "Other", type: 50000})
Out(r.elem == "Save Return" && accCalls = 1 && uiaCalls = 0, "capture: a usable MSAA name is kept and UIA is not asked", r.elem " acc=" accCalls " uia=" uiaCalls)
Out(r.rel == "10,20", "capture: the position is kept with the name, relative to the window", r.rel)
r := Cap({name: "Main Pane", role: 0x10}, {name: "Save Return", type: 50000})
Out(r.elem == "Save Return" && accCalls = 1 && uiaCalls = 1, "capture: an MSAA pane -> one UIA lookup, whose button name is kept", r.elem " acc=" accCalls " uia=" uiaCalls)
r := Cap({name: "", role: 0x0F}, {name: "  Open client file  ", type: 50005})
Out(r.elem == "Open client file", "capture: a nameless MSAA document (a cold browser page) -> UIA's name, trimmed", r.elem)
r := Cap({name: "Zebra Holdings - Tax App", role: 0x2B}, {name: "Save Return", type: 50000})
Out(r.elem == "Save Return" && uiaCalls = 1, "capture: an MSAA name equal to the window title -> UIA asked", r.elem)
r := Cap({name: "Chrome Legacy Window", role: 0x0A}, {name: "", type: 50033})
Out(r.elem == "" && r.rel == "10,20" && uiaCalls = 1, "capture: both unusable -> no name (a position-only step)", r.elem " " r.rel)
r := Cap({name: "Main Pane", role: 0x10}, {name: "Whole Page", type: 50030})
Out(r.elem == "", "capture: a UIA Document name is refused too", r.elem)
r := Cap({name: "Main Pane", role: 0x10}, {name: "Zebra Holdings - Tax App", type: 50000})
Out(r.elem == "", "capture: a UIA name equal to the title is refused too", r.elem)
r := Cap({name: "Clients", role: 0x21}, {name: "Smith, J", type: 50020})
Out(r.elem == "Smith, J" && uiaCalls = 1, "capture: an MSAA list (a grid that publishes no rows) -> UIA's row text", r.elem)
r := Cap({name: "Clients", role: 0x21}, {name: "Clients", type: 50008})
Out(r.elem == "", "capture: both trees give only the list -> no name (a position-only step)", r.elem)
r := Cap("", {name: "Save Return", type: 50000})
Out(r.elem == "Save Return" && uiaCalls = 1, "capture: no MSAA answer at all -> UIA's name", r.elem)
r := Cap({name: "Main Pane", role: 0x10}, "")
Out(r.elem == "" && uiaCalls = 1, "capture: no UIA answer -> no name", r.elem)
r := Cap({name: "Save Return", role: 0x2B}, {name: "Other", type: 50000}, false)
Out(r.elem == "" && accCalls = 0 && uiaCalls = 0 && r.rel == "10,20", "capture: position-only mode asks neither tree", r.elem " acc=" accCalls " uia=" uiaCalls)

; ---- 3. PickNameAt: the same rule ----
Pick(acc, uia) {
    global accAns, uiaAns, accCalls, uiaCalls, own, ox, oy
    accAns := acc, uiaAns := uia, accCalls := 0, uiaCalls := 0
    return PickNameAt(ox + 10, oy + 20, own.Hwnd)
}
nm := Pick({name: "Save Return", role: 0x2B}, {name: "Other", type: 50000})
Out(nm == "Save Return" && uiaCalls = 0, "pick: a usable MSAA name, UIA not asked", nm)
nm := Pick({name: "Main", role: 0x10}, {name: "Taxpayer SSN", type: 50004})
Out(nm == "Taxpayer SSN", "pick: an MSAA pane -> UIA's name", nm)
nm := Pick({name: "Chrome Legacy Window", role: 0x0A}, {name: "", type: 50033})
Out(nm == "", "pick: both unusable -> nothing (never the pane's name)", nm)

; ---- 4. RecWarmBrowser bookkeeping ----
; a top-level window of class Chrome_WidgetWin_1 in THIS process (the
; Studio's own, as far as the warm-up can tell)
hInst := DllCall("GetModuleHandle", "ptr", 0, "ptr")
wc := Buffer(80, 0)
NumPut("uint", 80, wc, 0)
NumPut("ptr", DllCall("GetProcAddress", "ptr", DllCall("GetModuleHandle", "str", "user32", "ptr"), "astr", "DefWindowProcW", "ptr"), wc, 8)
NumPut("ptr", hInst, wc, 24)
clsName := Buffer(64, 0)
StrPut("Chrome_WidgetWin_1", clsName, "UTF-16")
NumPut("ptr", clsName.Ptr, wc, 64)
DllCall("RegisterClassExW", "ptr", wc, "ushort")
hOwnWeb := DllCall("CreateWindowExW", "uint", 0x80, "str", "Chrome_WidgetWin_1", "str", "own web"
    , "uint", 0x00CF0000 | 0x10000000, "int", 300, "int", 560, "int", 200, "int", 80
    , "ptr", 0, "ptr", 0, "ptr", hInst, "ptr", 0, "ptr")
WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " hWeb)
warmCalls := 0, warmPts := []
Out(RecWarmBrowser(hWeb) = true && warmCalls = 1, "warm-up: a new browser window of another process: one query", warmCalls)
Out(warmPts.Length && warmPts[1] == (wx + ww // 2) "," (wy + wh // 2), "warm-up: ...at the middle of the window", warmPts.Length ? warmPts[1] : "none")
Out(RecWarmBrowser(hWeb) = false && warmCalls = 1, "warm-up: the same window again: none", warmCalls)
Out(RecWarmBrowser(hFox) = true && warmCalls = 2, "warm-up: a Firefox-class window: one query", warmCalls)
Out(RecWarmBrowser(hMain) = false && warmCalls = 2, "warm-up: a window that is not a browser: none", warmCalls)
Out(RecWarmBrowser(hWebChild) = false && warmCalls = 2, "warm-up: a browser-class CHILD window: none", warmCalls)
Out(hOwnWeb && RecWarmBrowser(hOwnWeb) = false && warmCalls = 2, "warm-up: a browser-class window of this (the Studio's) process: none", hOwnWeb " " warmCalls)
Out(RecWarmBrowser(0) = false && warmCalls = 2, "warm-up: no window: none", warmCalls)
Out(!recWarmed.Has(hMain) && !recWarmed.Has(hOwnWeb) && recWarmed.Has(hWeb), "warm-up: only warmed windows are remembered")
recWarmed := Map()                 ; a new take
Out(RecWarmBrowser(hWeb) = true && warmCalls = 3, "warm-up: a new take warms it again", warmCalls)
DllCall("DestroyWindow", "ptr", hOwnWeb)
; A point query reaches whatever is on top at the point: a browser window
; covered at its middle is not queried and not marked, so it is warmed
; later, once it is on top.
recWarmed := Map(), warmCalls := 0
cover := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKRecCover_ZZ")
cover.Show("NoActivate x" (wx + ww // 2 - 40) " y" (wy + wh // 2 - 30) " w80 h60")
Sleep(100)
Out(RecWarmBrowser(hWeb) = false && warmCalls = 0 && !recWarmed.Has(hWeb), "warm-up: a browser window covered at its middle: no query, not marked", warmCalls)
cover.Destroy()
Sleep(100)
Out(RecWarmBrowser(hWeb) = true && warmCalls = 1, "warm-up: ...warmed once it is uncovered", warmCalls)

; ---- 4b. RecWarmAll: StartRecording's warm-up ----
; It walks the real window list, so other browser windows open on this PC
; may be warmed too -- harmless here (the query is a counting stand-in);
; the checks look only at this test's windows.
recWarmed := Map(), recWarmed[hWeb] := true, warmCalls := 0, warmPts := [], uiaAutoCalls := 0
n := RecWarmAll()
Out(uiaAutoCalls = 1, "warm-all: UIA is started once", uiaAutoCalls)
Out(recWarmed.Has(hWeb) && InStr("|" JoinPts() "|", "|" (wx + ww // 2) "," (wy + wh // 2) "|"),
    "warm-all: the previous take's set is forgotten (a window warmed before is warmed again)", JoinPts())
Out(recWarmed.Has(hFox), "warm-all: every visible browser window is warmed", n)
Out(!recWarmed.Has(hWebMin), "warm-all: a minimized browser window is not", hWebMin)
Out(n >= 2 && n <= 8 && warmCalls = n, "warm-all: at most 8, one query each", n " warmed, " warmCalls " queries")
JoinPts() {
    global warmPts
    s := ""
    for p in warmPts
        s .= (A_Index > 1 ? "|" : "") p
    return s
}

; ---- 5. "Record clicks by position only" is not carried over ----
; Written the way IniWrite writes a new file: UTF-16 LE with a BOM.
WriteIni(path, text) {
    f := FileOpen(path, "w", "UTF-16")
    f.Write(text)
    f.Close()
}
Bom(path) {
    f := FileOpen(path, "r")
    f.Pos := 0                      ; FileOpen steps over a BOM it recognises
    b := Buffer(2)
    f.RawRead(b, 2)
    f.Close()
    return NumGet(b, 0, "uchar") = 0xFF && NumGet(b, 1, "uchar") = 0xFE
}
Ini(sect, key) => IniRead(settingsPath, sect, key, "<absent>")
WriteIni(settingsPath, "[Studio]`r`nCloseBrowserTabs=1`r`nMaximizeWhileRecording=0`r`nCoordsOnly=1`r`n"
    . "RawInput=1`r`nKeepMe=yes`r`n[Workflow]`r`nClickJitter=5`r`n[Privacy]`r`nMode=mask`r`n")
optCoordsOnly := 1
LoadSettings()
Out(optCoordsOnly = 0, "settings: a saved CoordsOnly=1 loads as OFF", optCoordsOnly)
Out(Ini("Studio", "CoordsOnly") = "0", "settings: ...and is turned off in the file once", Ini("Studio", "CoordsOnly"))
Out(optCloseTabs = 1 && optMaxWins = 0 && optRawInput = 1 && optJitter = 1 && wfClickJitterPx = 5
    , "settings: every other option loads as saved", optCloseTabs optMaxWins optRawInput optJitter " " wfClickJitterPx)
Out(Ini("Studio", "KeepMe") = "yes" && Ini("Workflow", "ClickJitter") = "5" && Ini("Privacy", "Mode") = "mask"
    , "settings: other keys survive the write", Ini("Studio", "KeepMe") " " Ini("Workflow", "ClickJitter") " " Ini("Privacy", "Mode"))
Out(Bom(settingsPath), "settings: the file is still UTF-16 with its BOM")
optCoordsOnly := 1           ; ticked for this session
SaveSettings()
Out(Ini("Studio", "CoordsOnly") = "0", "settings: saving with it ticked does not store it", Ini("Studio", "CoordsOnly"))
Out(Ini("Studio", "CloseBrowserTabs") = "1" && Ini("Studio", "RawInput") = "1" && Ini("Studio", "KeepMe") = "yes"
    , "settings: saving still stores the other options and keeps other keys")
LoadSettings()
Out(optCoordsOnly = 0, "settings: the next session starts with it off", optCoordsOnly)
; a file without the key: nothing is added
WriteIni(settingsPath, "[Studio]`r`nRawInput=0`r`n")
LoadSettings()
optCoordsOnly := 1
SaveSettings()
Out(Ini("Studio", "CoordsOnly") = "<absent>", "settings: a file that never had the key does not get one", Ini("Studio", "CoordsOnly"))
; a write that fails must not stop the Studio starting
roPath := fixDir "\settings-ro.ini"
WriteIni(roPath, "[Studio]`r`nCoordsOnly=1`r`n")
FileSetAttrib("+R", roPath)
settingsPath := roPath
threw := ""
try LoadSettings()
catch as e
    threw := e.Message
FileSetAttrib("-R", roPath)
Out(threw = "" && optCoordsOnly = 0, "settings: a read-only file still loads, with it off", threw)
FileAppend("DONE|`n", outFile, "UTF-8")
ExitApp(0)
; CHILDA-END

CHILDB-BEGIN
global outFile := A_Args[1]
global hWeb := Integer(A_Args[2]), hSave := Integer(A_Args[3]), hSame := Integer(A_Args[4])
global hLong := Integer(A_Args[5]), hMain := Integer(A_Args[6])
OnError(ChildErr)
ChildErr(e, mode) {
    global outFile
    try FileAppend("CHECK|0|no error in child B|" e.Message " (line " e.Line ")`n", outFile, "UTF-8")
    ExitApp(9)
}
Out(ok, name, detail := "") {
    global outFile
    FileAppend("CHECK|" (ok ? 1 : 0) "|" name "|" StrReplace(StrReplace(detail, "`n", " "), "|", "/") "`n", outFile, "UTF-8")
}
Info(text) {
    global outFile
    FileAppend("INFO|" text "`n", outFile, "UTF-8")
}
Qpc() {
    static f := 0
    if !f
        DllCall("QueryPerformanceFrequency", "int64*", &f)
    DllCall("QueryPerformanceCounter", "int64*", &c := 0)
    return c * 1000.0 / f
}
MidOf(h) {
    WinGetPos(&x, &y, &w, &h2, "ahk_id " h)
    return {x: x + w // 2, y: y + h2 // 2}
}
Stats(arr) {
    s := arr.Clone()
    loop s.Length - 1 {             ; small: a plain bubble sort
        k := 1
        while (k < s.Length) {
            if (s[k] > s[k + 1]) {
                t := s[k], s[k] := s[k + 1], s[k + 1] := t
            }
            k += 1
        }
    }
    return Format("{:.1f}/{:.1f}/{:.1f} ms (min/median/max of {})", s[1], s[(s.Length + 1) // 2], s[s.Length], s.Length)
}
pWeb := MidOf(hWeb), pSave := MidOf(hSave), pSame := MidOf(hSame), pLong := MidOf(hLong)
ap := AccFromPoint(pWeb.x, pWeb.y)
Out(IsObject(ap) && !RecNameUsable(AccName(ap.acc, ap.child), WinGetTitle("ahk_id " hWeb), AccRole(ap.acc, ap.child))
    , "real: MSAA's answer over the bare browser window is unusable (the worst case asks UIA too)"
    , IsObject(ap) ? AccName(ap.acc, ap.child) " role " AccRole(ap.acc, ap.child) : "none")
t0 := Qpc()
UiaAuto()
Info("UiaAuto() in a fresh process: " Format("{:.1f}", Qpc() - t0) " ms (StartRecording pays this before the first click)")
t0 := Qpc()
r := CaptureTarget(pWeb.x, pWeb.y, hWeb, true)
Info("CaptureTarget worst case (MSAA unusable, UIA asked), first call after UiaAuto(): " Format("{:.1f}", Qpc() - t0) " ms")
Out(r.elem == "", "real: over the bare browser window no name is recorded (pane / title)", r.elem)
times := []
loop 30 {
    t0 := Qpc()
    CaptureTarget(pWeb.x, pWeb.y, hWeb, true)
    times.Push(Qpc() - t0)
}
Info("CaptureTarget worst case, warm: " Stats(times))
times := []
loop 30 {
    t0 := Qpc()
    r := CaptureTarget(pSave.x, pSave.y, hMain, true)
    times.Push(Qpc() - t0)
}
Info("CaptureTarget over a named Win32 button (MSAA only): " Stats(times))
Out(r.elem == "Rec Save Zz", "real: a Win32 button's name is recorded", r.elem)
r := CaptureTarget(pSame.x, pSame.y, hMain, true)
Out(r.elem == "", "real: a button captioned like the window title is not recorded by name", r.elem)
r := CaptureTarget(pLong.x, pLong.y, hMain, true)
Out(r.elem == "", "real: a 150-character label is not recorded by name", StrLen(r.elem) " chars")
FileAppend("DONE|`n", outFile, "UTF-8")
ExitApp(0)
; CHILDB-END
*/
