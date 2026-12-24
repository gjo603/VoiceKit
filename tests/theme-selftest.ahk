#Requires AutoHotkey v2.0
#SingleInstance Off
; Pins lib\Theme.ahk's dark mode by reading PIXELS of a throwaway window
; (its own Gui, always on top, at a fixed spot): a Radio's and a CheckBox's
; caption must be drawn light on the dark window, a ComboBox's text box and
; the drop-down lists of a ComboBox and a DDL, and a ListBox, dark. The same
; window in light mode must keep dark captions on white boxes. Field feedback
; 2026-12 (G2): dark mode left Radio / CheckBox captions black and a ComboBox's
; text box and list white. Nothing else on screen is touched; the window is
; destroyed before the verdict.
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("theme-selftest")

; Luminance of 0xRRGGBB (0..255).
TtLum(c) => 0.299 * ((c >> 16) & 0xFF) + 0.587 * ((c >> 8) & 0xFF) + 0.114 * (c & 0xFF)

; A screen rect as an array of 0xRRGGBB values, read in one BitBlt (a
; PixelGetColor per pixel took over 30 s for one caption).
TtGrab(x, y, w, h) {
    px := []
    if (w <= 0 || h <= 0)
        return px
    sdc := DllCall("GetDC", "ptr", 0, "ptr")
    mdc := DllCall("gdi32\CreateCompatibleDC", "ptr", sdc, "ptr")
    bi := Buffer(40, 0)
    NumPut("uint", 40, bi, 0), NumPut("int", w, bi, 4), NumPut("int", -h, bi, 8)
    NumPut("ushort", 1, bi, 12), NumPut("ushort", 32, bi, 14)
    hbm := DllCall("gdi32\CreateDIBSection", "ptr", mdc, "ptr", bi, "uint", 0, "ptr*", &bits := 0, "ptr", 0, "uint", 0, "ptr")
    old := DllCall("gdi32\SelectObject", "ptr", mdc, "ptr", hbm, "ptr")
    DllCall("gdi32\BitBlt", "ptr", mdc, "int", 0, "int", 0, "int", w, "int", h, "ptr", sdc, "int", x, "int", y, "uint", 0x00CC0020)
    loop w * h
        px.Push(NumGet(bits, (A_Index - 1) * 4, "uint") & 0xFFFFFF)
    DllCall("gdi32\SelectObject", "ptr", mdc, "ptr", old)
    DllCall("gdi32\DeleteObject", "ptr", hbm)
    DllCall("gdi32\DeleteDC", "ptr", mdc)
    DllCall("ReleaseDC", "ptr", 0, "ptr", sdc)
    return px
}

; What a control's pixels say: {bg: the commonest colour, lighter / darker:
; how many pixels are clearly lighter / darker than it (the ink)}. skipLeft
; leaves out a check box's glyph. Read in physical pixels (WinGetPos).
TtInk(hwnd, skipLeft := 0) {
    WinGetPos(&x, &y, &w, &h, "ahk_id " hwnd)
    px := TtGrab(x + skipLeft, y + 2, w - skipLeft - 2, h - 4)
    counts := Map(), bg := 0, n := 0
    for v in px
        counts[v] := (counts.Has(v) ? counts[v] : 0) + 1
    for k, cnt in counts
        if (cnt > n)
            bg := k, n := cnt
    lighter := 0, darker := 0, lb := TtLum(bg)
    for v in px {
        if (TtLum(v) > lb + 60)
            lighter++
        else if (TtLum(v) < lb - 60)
            darker++
    }
    return {bg: bg, lighter: lighter, darker: darker, total: px.Length
        , text: Format("bg {:06X}, {} lighter / {} darker of {}", bg, lighter, darker, px.Length)}
}

; The window at the centre of a control is that control's own top-level
; window (nothing covers it), so a pixel read is about the theme.
TtOnTop(hwnd, top) {
    WinGetPos(&x, &y, &w, &h, "ahk_id " hwnd)
    at := DllCall("WindowFromPoint", "int64", ((y + h // 2) << 32) | ((x + w // 2) & 0xFFFFFFFF), "ptr")
    return at && DllCall("GetAncestor", "ptr", at, "uint", 2, "ptr") = top
}

; COMBOBOXINFO's hwndItem / hwndList.
TtComboParts(hwnd, &item, &list) {
    info := Buffer(40 + 3 * A_PtrSize, 0)
    NumPut("uint", info.Size, info, 0)
    DllCall("SendMessage", "ptr", hwnd, "uint", 0x164, "ptr", 0, "ptr", info, "ptr")
    item := NumGet(info, 40 + A_PtrSize, "ptr")
    list := NumGet(info, 40 + 2 * A_PtrSize, "ptr")
}

; Build the throwaway window in one mode, read it, destroy it.
TtRun(dark) {
    global _themeThemed
    mode := dark ? "dark" : "light"
    g := Gui("+AlwaysOnTop", "VK theme selftest " mode " " A_TickCount)
    g.SetFont("s11", "Segoe UI")
    r := g.AddRadio("x10 y10 w260 h28", "Radio caption WWWW")
    c := g.AddCheckBox("x10 y44 w260 h28", "Check caption WWWW")
    cb := g.AddComboBox("x10 y80 w260", ["Alpha", "Beta", "Gamma"])
    dl := g.AddDropDownList("x10 y124 w260", ["Alpha", "Beta"])
    lb := g.AddListBox("x290 y10 w200 h80", ["Alpha", "Beta"])
    ThemeApply(g, 0, dark)
    hwnd := g.Hwnd
    g.Show("x40 y40 w520 h200")
    Sleep(700)
    pal := ThemePalette(dark)
    try {
        Check(mode ": the window is not covered", TtOnTop(r.Hwnd, hwnd) && TtOnTop(lb.Hwnd, hwnd))
        glyph := Round(28 * A_ScreenDPI / 96)            ; the glyph and its gap, in physical pixels
        for ctl in [r, c] {
            ink := TtInk(ctl.Hwnd, glyph)
            if dark
                Check(mode ": the " ctl.Type " caption is light on the dark window"
                    , ink.bg = pal.win && ink.lighter > 200 && ink.lighter > 4 * ink.darker, ink.text)
            else
                Check(mode ": the " ctl.Type " caption is dark on the light window"
                    , ink.bg = pal.win && ink.darker > 200 && ink.darker > 4 * ink.lighter, ink.text)
            themed := DllCall("uxtheme\GetWindowTheme", "ptr", ctl.Hwnd, "ptr")
            Check(mode ": the " ctl.Type " is " (dark ? "drawn without a visual theme" : "still themed")
                , dark ? !themed : !!themed)
        }
        TtComboParts(cb.Hwnd, &item, &list)
        Check(mode ": CB_GETCOMBOBOXINFO names the combo's text box and list", item && list && item != cb.Hwnd)
        Check(mode ": ThemeApply registered both parts for the colour hook"
            , _themeThemed.Has(item) && _themeThemed.Has(list))
        cb.Text := ""
        Sleep(150)
        box := TtInk(item)
        if dark
            Check(mode ": the ComboBox text box is dark", box.bg = pal.card, box.text)
        else
            Check(mode ": the ComboBox text box is white", TtLum(box.bg) > 240, box.text)
        cb.Text := "Beta"
        Sleep(150)
        box := TtInk(item)
        Check(mode ": typed text in it is readable"
            , dark ? box.lighter > 50 : box.darker > 50, box.text)
        for which in [cb, dl] {
            TtComboParts(which.Hwnd, &item, &list)
            DllCall("SendMessage", "ptr", which.Hwnd, "uint", 0x14F, "ptr", 1, "ptr", 0)   ; CB_SHOWDROPDOWN
            Sleep(400)
            ink := TtInk(list)
            DllCall("SendMessage", "ptr", which.Hwnd, "uint", 0x14F, "ptr", 0, "ptr", 0)
            Sleep(150)
            if dark
                Check(mode ": the " which.Type " drop-down list is dark with light items"
                    , ink.bg = pal.card && ink.lighter > 100, ink.text)
            else
                Check(mode ": the " which.Type " drop-down list is white with dark items"
                    , TtLum(ink.bg) > 240 && ink.darker > 100, ink.text)
        }
        ink := TtInk(lb.Hwnd)
        if dark
            Check(mode ": the ListBox is dark with light items", ink.bg = pal.card && ink.lighter > 50, ink.text)
        else
            Check(mode ": the ListBox is white with dark items", TtLum(ink.bg) > 240 && ink.darker > 50, ink.text)
    } finally
        g.Destroy()
}

Say("about to: the dark window")
TtRun(1)
Say("about to: the light window")
TtRun(0)
TestEnd()
