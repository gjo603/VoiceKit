#Requires AutoHotkey v2.0
#SingleInstance Force
; The windows tests\engine-clickguard-selftest.ahk drives.
;
; A SEPARATE process: the engine's lookups use UIA, and UIA against your own
; process deadlocks. It reports WHERE every mouse press landed (which
; control, at which screen point) and counts every press on any of its
; windows, so the suite can prove both "the right thing was clicked" and
; "nothing was clicked anywhere".
;
; Windows:
;   VKGuardMain_ZZ  "Save Zz" (a wide button the suite covers in part or in
;                   whole), "Other Zz", "Wide Zz" (renamed mid-step), and a
;                   child panel window titled "Panel Zz" holding "Remove Zz".
;   Zebra Holdings  an unowned popup of this process TITLED like a client,
;                   holding a button "Delete Zz": a same-process window whose
;                   title is the step's name must not vouch for its button.
;   VKGuardTree_ZZ  an unowned popup of this process (so its names are not in
;                   the main window's trees, only under the spot): a tree five
;                   levels deep ("Lvl1 Zz" > ... > "Lvl5 Zz", nested in UIA,
;                   flat in MSAA) and a list of client rows labelled
;                   "Clients Zz".
;   VKGuardSecond_ZZ  shown on request (the suite writes "<kind> x y w h
;                   <button>" to engine-clickguard-selftest.order; "none"
;                   closes it): ANOTHER window of this process holding one
;                   button that fills it. kind "owned" = a dialog owned by
;                   the main window (title bar); "main" = an unowned window
;                   with a title bar, like a program's second main window;
;                   "bare" = an unowned window without a title bar.

#Include "%A_ScriptDir%\_target.ahk"

downs := 0                      ; every button press on any window of this process
lastDown := "none"              ; <control>@<x>,<y>,<kind> of the latest press
names := Map()                  ; hwnd -> the control's test name
; Bottom-right, clear of the top-left corner where most test windows open.
bx := Max(0, A_ScreenWidth - 1000), by := Max(0, A_ScreenHeight - 700)

g := Gui("+AlwaysOnTop -DPIScale", "VKGuardMain_ZZ")
g.MarginX := 0, g.MarginY := 0
Track(g.AddButton("x20 y20 w200 h60", "Save Zz"), "Save")
Track(g.AddButton("x260 y20 w140 h40", "Other Zz"), "Other")
Track(g.AddButton("x20 y240 w300 h60", "Wide Zz"), "Wide")
pnl := Gui("-Caption -DPIScale +Parent" g.Hwnd, "Panel Zz")
pnl.MarginX := 0, pnl.MarginY := 0
Track(pnl.AddButton("x0 y0 w140 h40", "Remove Zz"), "Remove")
pnl.Show("x260 y100 w140 h40")
names[pnl.Hwnd] := "PanelBg"
g.Show("x" bx " y" by " w460 h320")
names[g.Hwnd] := "MainBg"

; ---- the popup titled like a client, over a blank part of the main window ----
WinGetClientPos(&cx, &cy, , , g)
pop := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "Zebra Holdings")
pop.MarginX := 0, pop.MarginY := 0
Track(pop.AddButton("x0 y0 w140 h40", "Delete Zz"), "Delete")
pop.Show("NoActivate x" (cx + 20) " y" (cy + 160) " w140 h40")
names[pop.Hwnd] := "PopBg"

; ---- the tree and the list, beside the main window ----
tw := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKGuardTree_ZZ")
tw.MarginX := 0, tw.MarginY := 0
tv := Track(tw.AddTreeView("x0 y0 w260 h130"), "Tree")
parent := 0
loop 5
    parent := tv.Add("Lvl" A_Index " Zz", parent, "Expand")
tw.AddText("x0 y140 w260 h18", "Clients Zz")
lv := Track(tw.AddListView("x0 y160 w260 h90", ["Client"]), "List")
lv.Add(, "Smith, J")
lv.Add(, "James, K")
tw.Show("NoActivate x" (bx + 480) " y" by " w260 h250")
names[tw.Hwnd] := "TreeBg"

Track(ctl, nm) {
    global names
    names[ctl.Hwnd] := nm
    return ctl
}

; Mouse messages are POSTED to the window under the pointer, so one monitor
; sees every press on every control of this process.
OnMessage(0x201, OnPress)       ; WM_LBUTTONDOWN
OnMessage(0x203, OnPress)       ; WM_LBUTTONDBLCLK
OnMessage(0x204, OnPress)       ; WM_RBUTTONDOWN

ScreenPt(hwnd, lParam) {
    pt := Buffer(8)
    NumPut("int", (lParam << 48) >> 48, pt, 0)          ; signed low word
    NumPut("int", (lParam << 32) >> 48, pt, 4)          ; signed high word
    DllCall("ClientToScreen", "ptr", hwnd, "ptr", pt)
    return NumGet(pt, 0, "int") "," NumGet(pt, 4, "int")
}
OnPress(wParam, lParam, msg, hwnd) {
    global downs, lastDown, names
    downs += 1
    lastDown := (names.Has(hwnd) ? names[hwnd] : "other") "@" ScreenPt(hwnd, lParam) ","
        . (msg = 0x204 ? "R" : msg = 0x203 ? "D" : "L")
}

; Keep the popups above the main window: the engine activates the main
; window, which raises it to the top of the always-on-top band.
Reraise() {
    global pop, tw
    for w in [pop, tw]
        try DllCall("SetWindowPos", "ptr", w.Hwnd, "ptr", -1, "int", 0, "int", 0, "int", 0, "int", 0
            , "uint", 0x13)     ; HWND_TOPMOST; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
}
SetTimer(Reraise, 50)

; ---- the second window, on request ----
sec := ""
secTop := false
Orders() {
    global sec, secTop, g, names
    f := A_ScriptDir "\engine-clickguard-selftest.order"
    if !FileExist(f)
        return
    txt := ""
    try txt := Trim(FileRead(f, "UTF-8"), " `t`r`n")
    try FileDelete(f)
    if IsObject(sec)
        try sec.Destroy()
    sec := "", secTop := false
    a := StrSplit(txt, " ", , 6)
    if (a.Length < 6)
        return
    opts := a[1] = "owned" ? "-DPIScale -MinimizeBox +Owner" g.Hwnd
        : a[1] = "main" ? "+AlwaysOnTop -DPIScale" : "+AlwaysOnTop -DPIScale -Caption +ToolWindow"
    sec := Gui(opts, "VKGuardSecond_ZZ")
    sec.MarginX := 0, sec.MarginY := 0
    Track(sec.AddButton("x0 y0 w" a[4] " h" a[5], a[6]), "Second")
    sec.Show("NoActivate x" a[2] " y" a[3])
    ; Its CLIENT area goes where asked, so the button covers exactly that.
    WinGetClientPos(&cx, &cy, , , sec)
    WinGetPos(&wx, &wy, , , sec)
    sec.Move(a[2] - (cx - wx), a[3] - (cy - wy))
    names[sec.Hwnd] := "SecondBg"
    secTop := a[1] != "owned"
}
SetTimer(Orders, 50)
ReraiseSecond() {
    global sec, secTop
    if (secTop && IsObject(sec))
        try DllCall("SetWindowPos", "ptr", sec.Hwnd, "ptr", -1, "int", 0, "int", 0, "int", 0, "int", 0
            , "uint", 0x13)
}
SetTimer(ReraiseSecond, 50)

StateLines() {
    global downs, lastDown, names
    s := "downs=" downs "`nlast=" lastDown "`n"
    for h, nm in names
        s .= "h_" nm "=" h "`n"
    return s
}
TargetServe("engine-clickguard-selftest", StateLines, g)
