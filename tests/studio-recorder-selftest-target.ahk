#Requires AutoHotkey v2.0
#SingleInstance Force
; The windows tests\studio-recorder-selftest.ahk points the recorder's name
; capture and browser warm-up at. A SEPARATE process: the capture asks UIA,
; and UIA against your own process deadlocks.
;
;   VKRecTarget_ZZ  an ordinary window: a button "Rec Save Zz", a button
;                   captioned exactly like the window's title, a 150-
;                   character label.
;   VKRecWeb_ZZ     a bare top-level window of class Chrome_WidgetWin_1 (the
;                   class Chrome / Edge / Electron use), with nothing in it:
;                   MSAA answers with its client area, UIA with a pane.
;   VKRecFox_ZZ     the same with class MozillaWindowClass (Firefox).
;   VKRecMin_ZZ     a MINIMIZED Chrome_WidgetWin_1 window (never warmed at
;                   the start of a take).
;   and a CHILD window of class Chrome_WidgetWin_1 inside VKRecTarget_ZZ
;   (not a top-level window, so never warmed).

#Include "%A_ScriptDir%\_target.ahk"

bx := Max(0, A_ScreenWidth - 1000), by := 40
g := Gui("+AlwaysOnTop -DPIScale", "VKRecTarget_ZZ")
g.MarginX := 0, g.MarginY := 0
save := g.AddButton("x20 y20 w160 h40", "Rec Save Zz")
same := g.AddButton("x20 y80 w160 h40", "VKRecTarget_ZZ")
longText := ""
loop 15
    longText .= "Long label " A_Index " "
longLbl := g.AddText("x20 y140 w440 h60", SubStr(longText, 1, 150))
g.Show("x" bx " y" by " w480 h220")

web := RawWindow("Chrome_WidgetWin_1", "VKRecWeb_ZZ", bx + 500, by, 300, 200)
fox := RawWindow("MozillaWindowClass", "VKRecFox_ZZ", bx + 500, by + 230, 300, 200)
webMin := RawWindow("Chrome_WidgetWin_1", "VKRecMin_ZZ", bx + 500, by + 460, 300, 120, 0x20000000)  ; WS_MINIMIZE
; WS_CHILD | WS_VISIBLE, class registered by the first RawWindow call
webChild := DllCall("CreateWindowExW", "uint", 0, "str", "Chrome_WidgetWin_1", "str", "child"
    , "uint", 0x40000000 | 0x10000000, "int", 300, "int", 20, "int", 100, "int", 40
    , "ptr", g.Hwnd, "ptr", 0, "ptr", DllCall("GetModuleHandle", "ptr", 0, "ptr"), "ptr", 0, "ptr")

; A visible, always-on-top top-level window of class `cls` whose window
; procedure is DefWindowProcW (nothing to call back into). extraStyle is
; added to the style (WS_MINIMIZE for a minimized one).
RawWindow(cls, title, x, y, w, h, extraStyle := 0) {
    hInst := DllCall("GetModuleHandle", "ptr", 0, "ptr")
    wc := Buffer(80, 0)                                  ; WNDCLASSEXW (x64)
    NumPut("uint", 80, wc, 0)
    NumPut("ptr", DllCall("GetProcAddress", "ptr", DllCall("GetModuleHandle", "str", "user32", "ptr")
        , "astr", "DefWindowProcW", "ptr"), wc, 8)
    NumPut("ptr", hInst, wc, 24)
    NumPut("ptr", DllCall("LoadCursor", "ptr", 0, "ptr", 32512, "ptr"), wc, 40)
    NumPut("ptr", 16, wc, 48)
    className := Buffer(StrPut(cls, "UTF-16") * 2)
    StrPut(cls, className, "UTF-16")
    NumPut("ptr", className.Ptr, wc, 64)
    DllCall("RegisterClassExW", "ptr", wc, "ushort")
    ; WS_OVERLAPPEDWINDOW | WS_VISIBLE; WS_EX_TOPMOST
    return DllCall("CreateWindowExW", "uint", 0x8, "str", cls, "str", title
        , "uint", 0x00CF0000 | 0x10000000 | extraStyle, "int", x, "int", y, "int", w, "int", h
        , "ptr", 0, "ptr", 0, "ptr", hInst, "ptr", 0, "ptr")
}

StateLines() {
    global save, same, longLbl, web, fox, g, webChild, webMin
    return "save=" save.Hwnd "`nsame=" same.Hwnd "`nlong=" longLbl.Hwnd "`nweb=" web "`nfox=" fox
        . "`nmain=" g.Hwnd "`nwebchild=" webChild "`nwebmin=" webMin "`n"
}
TargetServe("studio-recorder-selftest", StateLines, g)
