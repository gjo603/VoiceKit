#Requires AutoHotkey v2.0
#SingleInstance Force
; The windows tests\engine-clickspot-selftest.ahk drives.
;
; A SEPARATE process: the engine's lookups use UIA, and UIA against your own
; process deadlocks. It reports WHERE every mouse press landed (which
; control, at which screen point) and counts every press on any of its
; windows, so the suite can prove both "the right thing was clicked at the
; right spot" and "nothing was clicked anywhere".
;
; Windows:
;   VKSpotMain_ZZ   both trees see everything: two buttons named "Twin Zz",
;                   "Other Zz", a large "Big Pad Zz", "Early Zz" (the suite
;                   renames it to "Late Zz" mid-step), a ListView of client
;                   rows, and a button "Main Item Zz".
;   VKSpotPopup_ZZ  a separate (unowned) top-level window of this process
;                   holding one button "Popup Item Zz", kept on top of a
;                   blank part of VKSpotMain_ZZ: the name is under the spot
;                   but not in the main window's trees.
;   VKSpotDeep_ZZ   two "Deep Twin Zz" buttons and a "Mixed Zz" button nine
;                   nested panels deep, where the engine's MSAA walk (depth
;                   14) can't reach and UIA can, plus a SHALLOW "Mixed Zz".
;   VKSpotList_ZZ   a ListView of 6500 rows for the MSAA walk limits: the
;                   last three rows and the first are named "Cut Zz".

#Include "%A_ScriptDir%\_target.ahk"

downs := 0                      ; every button press on any window of this process
lastDown := "none"              ; <control>@<x>,<y>,<kind> of the latest press
lastMove := "none"              ; <control>@<x>,<y> of the latest pointer move
names := Map()                  ; hwnd -> the control's test name
panels := []
; Bottom-right, clear of the top-left corner where most test windows open.
bx := Max(0, A_ScreenWidth - 1000), by := Max(0, A_ScreenHeight - 700)

g := Gui("+AlwaysOnTop -DPIScale", "VKSpotMain_ZZ")
g.MarginX := 0, g.MarginY := 0
Track(g.AddButton("x20 y20 w140 h40", "Twin Zz"), "TwinA")
Track(g.AddButton("x20 y300 w140 h40", "Twin Zz"), "TwinB")
Track(g.AddButton("x200 y20 w140 h40", "Other Zz"), "Other")
big := Track(g.AddButton("x200 y80 w280 h160", "Big Pad Zz"), "Big")
late := Track(g.AddButton("x20 y100 w140 h40", "Early Zz"), "Late")
lv := Track(g.AddListView("x200 y260 w280 h100", ["Client"]), "List")
lv.Add(, "Smith, J")
lv.Add(, "James, K")
Track(g.AddButton("x360 y20 w120 h40", "Main Item Zz"), "MainItem")
g.Show("x" bx " y" by " w500 h380")
names[g.Hwnd] := "MainBg"

; ---- the unowned popup over a blank part of the main window ----
pop := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKSpotPopup_ZZ")
pop.MarginX := 0, pop.MarginY := 0
Track(pop.AddButton("x0 y0 w140 h40", "Popup Item Zz"), "Popup")
WinGetClientPos(&cx, &cy, , , g)
pop.Show("NoActivate x" (cx + 20) " y" (cy + 200) " w140 h40")
names[pop.Hwnd] := "PopupBg"

; ---- the deep window ----
dw := Gui("+AlwaysOnTop -DPIScale", "VKSpotDeep_ZZ")
dw.MarginX := 0, dw.MarginY := 0
deep := DeepPanel(dw, 9, "x10 y10 w400 h200")
Track(deep.AddButton("x5 y5 w150 h30", "Deep Twin Zz"), "DeepTwinA")
Track(deep.AddButton("x5 y130 w150 h30", "Deep Twin Zz"), "DeepTwinB")
Track(deep.AddButton("x200 y5 w150 h30", "Mixed Zz"), "MixedDeep")
Track(dw.AddButton("x10 y230 w150 h30", "Mixed Zz"), "MixedShallow")
dw.Show("NoActivate x" (bx + 540) " y" by " w420 h280")
names[dw.Hwnd] := "DeepBg"

; ---- the long list ----
lw := Gui("+AlwaysOnTop -DPIScale", "VKSpotList_ZZ")
big2 := lw.AddListView("x5 y5 w300 h200", ["Row"])
names[big2.Hwnd] := "BigList"
big2.Opt("-Redraw")
big2.Add(, "Cut Zz")
loop 6496
    big2.Add(, "Row " A_Index)
loop 3
    big2.Add(, "Cut Zz")
big2.Opt("+Redraw")
big2.Modify(6500, "Vis")        ; the last rows on screen, so they have real rects
lw.Show("NoActivate x" (bx + 540) " y" (by + 320) " w310 h210")

Track(ctl, nm) {
    global names
    names[ctl.Hwnd] := nm
    return ctl
}

; `levels` nested borderless child Guis inside `host`; returns the innermost.
DeepPanel(host, levels, opts) {
    global panels
    parent := host.Hwnd
    loop levels {
        p := Gui("-Caption -DPIScale +Parent" parent)
        p.MarginX := 0, p.MarginY := 0
        p.Show(A_Index = 1 ? opts : "x2 y2 w" (400 - A_Index * 4) " h" (200 - A_Index * 4))
        parent := p.Hwnd
        panels.Push(p)
    }
    return p
}

; Mouse messages are POSTED to the window under the pointer, so one monitor
; sees every press on every control of this process.
OnMessage(0x201, OnPress)       ; WM_LBUTTONDOWN
OnMessage(0x203, OnPress)       ; WM_LBUTTONDBLCLK
OnMessage(0x204, OnPress)       ; WM_RBUTTONDOWN
OnMessage(0x200, OnMove)        ; WM_MOUSEMOVE

ScreenPt(hwnd, lParam) {
    pt := Buffer(8)
    NumPut("int", (lParam << 48) >> 48, pt, 0)          ; signed low word
    NumPut("int", (lParam << 32) >> 48, pt, 4)          ; signed high word
    DllCall("ClientToScreen", "ptr", hwnd, "ptr", pt)
    return NumGet(pt, 0, "int") "," NumGet(pt, 4, "int")
}
NameOf(hwnd) {
    global names
    return names.Has(hwnd) ? names[hwnd] : "other"
}
OnPress(wParam, lParam, msg, hwnd) {
    global downs, lastDown
    downs += 1
    lastDown := NameOf(hwnd) "@" ScreenPt(hwnd, lParam) "," (msg = 0x204 ? "R" : msg = 0x203 ? "D" : "L")
}
OnMove(wParam, lParam, msg, hwnd) {
    global lastMove
    lastMove := NameOf(hwnd) "@" ScreenPt(hwnd, lParam)
}

; Keep the popup above the main window: the engine activates the main
; window, which raises it to the top of the always-on-top band.
Reraise() {
    global pop
    try DllCall("SetWindowPos", "ptr", pop.Hwnd, "ptr", -1, "int", 0, "int", 0, "int", 0, "int", 0
        , "uint", 0x13)         ; HWND_TOPMOST; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
}
SetTimer(Reraise, 50)

StateLines() {
    global downs, lastDown, lastMove, names
    s := "downs=" downs "`nlast=" lastDown "`nmove=" lastMove "`n"
    for h, nm in names
        s .= "h_" nm "=" h "`n"
    return s
}
TargetServe("engine-clickspot-selftest", StateLines, g)
