#Requires AutoHotkey v2.0
; ============================================================
;  lib\Browser.ahk — driving a web browser through its keyboard UI
;  without the four ways that reliably goes wrong.
;
;  Every helper here is a distilled incident from a real scraping
;  session (docs\feedback-web-scrape.md, theme 4):
;    - queries typed into the omnibox became GOOGLE searches, because
;      nothing checked what window/tab the keys were landing in
;      -> BrowserEnsureDomain
;    - a "page grab" captured the address bar, because ^l strands
;      keyboard focus in the omnibox and the next ^a^c copies the URL
;      -> BrowserGrabPage (retry after Esc when the grab looks like a
;         bare URL), and BrowserUrl documents the ordering trap
;    - typing into a field found by rect missed after a layout shift,
;      and the Enter that followed searched the wrong site
;      -> BrowserTypeVerified (click, type, READ IT BACK, only then
;         report true)
;
;  WHERE TO USE IT
;  In a hotkey module BODY (or a run_ahk_snippet probe) — the same
;  out-of-process rule as UIA.ahk, which this file includes itself:
;      #Include "%A_ScriptDir%\..\..\lib\Browser.ahk"
;
;  KEYBOARD OWNERSHIP
;  These helpers activate the target window and send real keystrokes
;  (^l, ^a, ^c, Esc, Enter). While one runs, the browser owns the
;  keyboard — don't interleave them with the user typing. Sends go out
;  at SendLevel 1, which real browsers can't tell apart from level 0
;  but AHK-implemented windows (the self-test's pretend browser) can
;  hear — the same reason press_hotkey sends at level 1.
;
;  THE CLIPBOARD IS ALWAYS RESTORED. Helpers that copy go through
;  lib\Clip.ahk's ClipCapture, which saves ClipboardAll first and
;  puts it back in a finally.
; ============================================================
#Include "%A_LineFile%\..\UIA.ahk"
#Include "%A_LineFile%\..\Clip.ahk"

; Send at level 1, restoring the caller's level. See header.
; Returns nothing.
BrowserSend(keys) {
    prev := A_SendLevel
    SendLevel(1)
    try Send(keys)
    finally SendLevel(prev)
}

; SendText at level 1, restoring the caller's level (see BrowserSend).
; Returns nothing.
BrowserSendText(text) {
    prev := A_SendLevel
    SendLevel(1)
    try SendText(text)
    finally SendLevel(prev)
}

; Bring the browser window forward; false if it can't be. Every
; keystroke helper starts here — sending into whatever happens to be
; active is exactly the incident this lib exists to prevent.
; Returns true when the window is active, false when it doesn't exist or
; didn't activate within 2 s.
BrowserActivate(hwnd) {
    if !WinExist("ahk_id " hwnd)
        return false
    try WinActivate("ahk_id " hwnd)
    return WinWaitActive("ahk_id " hwnd, , 2) != 0
}

; The omnibox URL, via the proven ^l ^c Esc sequence (browser-agnostic;
; UIA can't do this portably — omnibox names differ per browser and
; locale). Empty string when it can't be read. ORDERING TRAP this lib
; is built around: ^l leaves keyboard focus in the omnibox, so grab the
; PAGE first when you need both — or use BrowserGrabPage, which
; recovers on its own.
; Returns the URL text, or "" when the window can't be activated or the copy
; got nothing.
BrowserUrl(hwnd, timeoutMs := 2000) {
    if !BrowserActivate(hwnd)
        return ""
    url := ""
    try url := Trim(ClipCapture(() => (BrowserSend("^l"), Sleep(150), BrowserSend("^c"))
        , timeoutMs / 1000.0), " `t`r`n")
    finally {
        BrowserSend("{Esc}")               ; hand focus back to the page
        Sleep(100)
    }
    return url
}

; True when a grab is suspicious: empty, too short, or shaped like a
; bare URL — the signature of ^a^c fired while focus sat in the omnibox.
; Returns true when the grab is suspicious, false for text that looks like a
; real page.
BrowserLooksLikeUrlOnly(text, minChars := 400) {
    t := Trim(text, " `t`r`n")
    return t = "" || StrLen(t) < minChars || RegExMatch(t, "^https?://\S+$") != 0
}

; The page's text via select-all + copy, hardened: when the first grab
; looks like a stranded-omnibox result (see above), Esc back to the
; page and try once more, then return whatever the second attempt got —
; a genuinely short page stays reportable. Clipboard restored.
; Returns the copied text (possibly short), or "" when the window can't be
; activated or nothing was copied.
BrowserGrabPage(hwnd, minChars := 400, timeoutMs := 3000) {
    if !BrowserActivate(hwnd)
        return ""
    text := ""
    Loop 2 {
        text := ClipCapture(() => (BrowserSend("^a"), Sleep(120), BrowserSend("^c"))
            , timeoutMs / 1000.0)
        if !BrowserLooksLikeUrlOnly(text, minChars)
            break
        BrowserSend("{Esc}")
        Sleep(250)
    }
    return text
}

; Make sure the window is ON a domain before any keystrokes are trusted
; to it: read the omnibox; if the fragment (case-insensitive substring,
; e.g. "example.com/listings") isn't there, navigate to it and poll
; until it is. False if the omnibox never shows it. This is the "are you
; sure?" keystroke automation doesn't naturally have.
;
; What true does NOT prove: that the page has LOADED, or loaded at all. A
; real Chromium omnibox shows the navigated URL as soon as Enter is pressed,
; and keeps the attempted URL on a "This site can't be reached" page — so
; the first poll can succeed mid-load, and an unreachable site can pass.
; (The self-test's pretend browser swaps in an error URL instead, which a
; real browser doesn't.) When it matters, follow this with a check for
; landmark text only the real page carries — UiaTextPresent(hwnd, ...).
; Returns true once the omnibox shows `fragment`; false for an empty fragment,
; a window that won't activate, or a timeout.
BrowserEnsureDomain(hwnd, fragment, timeoutMs := 15000) {
    fragment := Trim(fragment)
    if (fragment = "")
        return false
    if InStr(BrowserUrl(hwnd), fragment)
        return true
    if !BrowserActivate(hwnd)
        return false
    BrowserSend("{Esc}")                   ; close anything that eats keys
    Sleep(100)
    BrowserSend("^l")
    Sleep(150)
    BrowserSendText(RegExMatch(fragment, "^https?://") ? fragment : "https://" fragment)
    Sleep(100)
    BrowserSend("{Enter}")
    deadline := A_TickCount + timeoutMs
    loop {
        Sleep(500)
        if InStr(BrowserUrl(hwnd), fragment)
            return true
        if (A_TickCount >= deadline)
            return false
    }
}

; Type into a NAMED field and prove it landed. Finds the field over UIA
; (UiaFindEdit first — the label and its input share one accessible
; name, and the label must not win), clicks it for real (rect-Invoke
; misses after layout shifts, and Invoke focuses nothing), Esc to close
; any password-manager dropdown (they eat Enter/Tab), select-all, type,
; then READS THE FIELD BACK — true only when it holds `text` exactly.
; On false, fall back rather than pressing Enter blind: a blind Enter
; after a missed click is how queries end up on Google.
;
; Verification asks the ELEMENT, not the keyboard: UiaValueOnly reads the
; control we aimed at, so a click that missed (or an Esc that moved focus
; in this particular app) fails instead of passing on the strength of
; text that landed somewhere else. Measured — the clipboard-only version
; of this check reported success while typing into the wrong control.
; Controls with no ValuePattern (plenty of web inputs) still fall back to
; select-all + copy, which is the field-proven recipe. The clipboard is
; restored; the field is left with its text selected.
;
; A field that HAS a ValuePattern is judged by it even when it reads EMPTY:
; an empty target is precisely what a missed click leaves behind, and the
; old "empty -> try the clipboard" fallback then copied whatever control
; had focus — the one the text really landed in — and reported success.
; One short re-read allows for controls that publish their value a beat
; after the keystrokes.
; Returns true only when the field reads back exactly `text`; false when the
; field isn't found, the window won't activate, the click has nowhere to land,
; or the readback differs.
BrowserTypeVerified(hwnd, elementName, text, timeoutMs := 3000) {
    el := UiaFindEdit(hwnd, elementName, timeoutMs)
    if (el = "")
        el := UiaFind(hwnd, elementName, 800)
    if (el = "")
        return false
    if !BrowserActivate(hwnd)
        return false
    if !UiaClickEl(el)
        return false
    Sleep(150)
    BrowserSend("{Esc}")
    Sleep(100)
    BrowserSend("^a")
    Sleep(80)
    BrowserSendText(text)
    Sleep(200)
    v := UiaValueOnly(el, &hasValue)
    if hasValue {
        if (v == text)
            return true
        Sleep(250)
        return UiaValueOnly(el) == text
    }
    got := ClipCapture(() => (BrowserSend("^a"), Sleep(80), BrowserSend("^c")), 2)
    return Trim(got, "`r`n") == text
}

; ---- a window of your own -----------------------------------------------
;  2026-12 field report: two modules each opened a URL in a NEW browser
;  window and then diffed window lists by hand to find it, so they could
;  drive that window and leave the user's own windows alone.

; The program's browser windows as a person sees them: visible, top-level,
; titled, not tool windows, in z-order (front first). exeName is the
; program's file name ("chrome.exe", "msedge.exe", "firefox.exe").
; Returns an array of HWNDs, empty when there are none.
BrowserWindows(exeName) {
    out := []
    dhw := A_DetectHiddenWindows
    DetectHiddenWindows(false)
    try {
        for h in WinGetList("ahk_exe " exeName) {
            try {                                       ; a window can close mid-list
                if !DllCall("IsWindowVisible", "ptr", h)
                    continue
                if (WinGetExStyle("ahk_id " h) & 0x80)     ; WS_EX_TOOLWINDOW
                    continue
                if (WinGetTitle("ahk_id " h) = "")
                    continue
                out.Push(h)
            }
        }
    }
    DetectHiddenWindows(dhw)
    return out
}

; Opens url in a NEW window of the browser and returns that window, so a
; module drives its own window instead of whatever the user has in front.
; exe: chrome.exe, msedge.exe, brave.exe, vivaldi.exe or opera.exe (started
; with --new-window) or firefox.exe (-new-window). Refused before anything
; starts: a url that isn't http:// or https://, or holds a quote or a line
; break, and any other exe. The url goes to the browser as ONE quoted
; argument (_BrowserOpenCmd): a backslash run at its end is doubled, so it
; can't escape the closing quote, and a space, & or % inside it is plain
; text (no shell reads the line). It notes the browser's windows, starts
; it, and polls every 200 ms for a window that wasn't there; the first new
; one in z-order (the front-most) is returned - not necessarily the newest.
; Not measured on a live browser here: with session restore several windows
; can appear at once, and a profile picker can put the page in a tab of an
; existing window instead (then nothing new appears, and why says so).
; Under a dry run the browser still opens (Run() is not replaced).
; Returns the front-most new window's HWND, or 0; `why` is "" on success,
; else why not (the url or exe refused, the start failed, or no new window
; in time).
BrowserOpenWindow(url, exe := "chrome.exe", timeoutMs := 10000, &why?) {
    why := ""
    if !RegExMatch(url, "i)^https?://\S") || RegExMatch(url, "[`"`r`n]") {
        why := "refused: the url must start with http:// or https:// and hold no quote or line break"
        return 0
    }
    flags := Map()
    flags.CaseSense := false                         ; only while the Map is empty
    flags.Set("chrome.exe", "--new-window", "msedge.exe", "--new-window", "brave.exe", "--new-window",
              "vivaldi.exe", "--new-window", "opera.exe", "--new-window", "firefox.exe", "-new-window")
    if !flags.Has(exe) {
        why := "refused: not a browser this opens (chrome.exe, msedge.exe, brave.exe, vivaldi.exe, opera.exe, firefox.exe)"
        return 0
    }
    before := Map()
    for h in BrowserWindows(exe)
        before[h] := true
    try Run(_BrowserOpenCmd(exe, flags[exe], url))
    catch as e {
        why := "couldn't start " exe ": " e.Message
        return 0
    }
    deadline := A_TickCount + timeoutMs
    loop {
        for h in BrowserWindows(exe)
            if !before.Has(h)
                return h
        if (A_TickCount >= deadline)
            break
        Sleep(200)
    }
    why := "no new " exe " window appeared within " timeoutMs " ms (the browser may have opened a tab in an existing window instead)"
    return 0
}

; BrowserOpenWindow's command line: "exe" flag "url", the url one argument
; by the Windows argument rules (CommandLineToArgvW, which Chromium and
; Firefox follow): backslashes are literal except before a quote, so a run
; of them at the url's end is doubled to stay in front of the closing
; quote. The url holds no quote (BrowserOpenWindow refuses one).
_BrowserOpenCmd(exe, flag, url) {
    tail := RegExMatch(url, "\\+$", &m) ? m[0] : ""
    return '"' exe '" ' flag ' "' url tail '"'
}
