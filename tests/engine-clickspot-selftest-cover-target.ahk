#Requires AutoHotkey v2.0
#SingleInstance Force
; A window of ANOTHER process for tests\engine-clickspot-selftest.ahk: it
; covers a screen rectangle (x y w h from the command line) with one button
; named "Popup Item Zz" -- the very name the step under test looks for -- and
; counts every press on it. A named step must never click it: it belongs to
; another program than the step's window.

#Include "%A_ScriptDir%\_target.ahk"

downs := 0
x := A_Args.Length >= 4 ? Integer(A_Args[1]) : 100
y := A_Args.Length >= 4 ? Integer(A_Args[2]) : 100
w := A_Args.Length >= 4 ? Integer(A_Args[3]) : 140
h := A_Args.Length >= 4 ? Integer(A_Args[4]) : 40

c := Gui("+AlwaysOnTop -DPIScale -Caption +ToolWindow", "VKSpotCover_ZZ")
c.MarginX := 0, c.MarginY := 0
c.AddButton("x0 y0 w" w " h" h, "Popup Item Zz")
c.Show("NoActivate x" x " y" y " w" w " h" h)

OnMessage(0x201, OnPress)       ; WM_LBUTTONDOWN
OnMessage(0x203, OnPress)       ; WM_LBUTTONDBLCLK
OnMessage(0x204, OnPress)       ; WM_RBUTTONDOWN
OnPress(*) {
    global downs
    downs += 1
}

; Stay on top of the windows the engine activates.
Reraise() {
    global c
    try DllCall("SetWindowPos", "ptr", c.Hwnd, "ptr", -1, "int", 0, "int", 0, "int", 0, "int", 0
        , "uint", 0x13)         ; HWND_TOPMOST; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
}
SetTimer(Reraise, 50)

TargetServe("engine-clickspot-cover", () => "downs=" downs "`n", c)
