#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; test-timeout: 240
; Self-test for lib\ClaudeConnect.ahk (the Connect Claude dialog that
; Home's "Connect Claude" button and the tray item open):
;   - the pure pieces: state words -> status lines with a next step in
;     the buttons' words, setup exit codes (0, 10-16) -> sentences and
;     extra buttons, the --connect / --remove / --check reports, what the
;     setup window changed, the queued-click sentence, the privacy mode
;     <-> caption mapping, the longest-wait check, the folder list
;     (append, tidy, the server's full-path rule, a ';' in a picked
;     name), the child PATH merge, JSON from a program's output;
;   - settings.ini's encoding: UTF-8 (with or without a BOM) is rewritten
;     as UTF-16 with its text unchanged (an [AI] key and other sections
;     included), ASCII and UTF-16 are left alone, a locked file is left
;     untouched and named; a [Privacy] or [MCP] setting written twice is
;     folded into one with the value the server uses (checked against
;     mcp\privacy.py's own reader), and the dialog shows that value;
;   - the long-message layout: every fixed message the dialog can show
;     fits its area at 100% and 150% (measured offscreen with the
;     dialog's font and width), and in the live dialog a longer one
;     scrolls instead of being cut off;
;   - the REAL dialog in a child (tests\claudeconnect-target.ahk), driven
;     by control handle, against fakes in %TEMP%: AutoHotkey plays the
;     venv's python (VOICEKIT_CONNECT_PY) running a fake connect_claude
;     (VOICEKIT_CONNECT_SCRIPT) that prints canned JSON, and a fake
;     "Setup-MCP.bat quiet" (VOICEKIT_CONNECT_SETUP) that exits with a
;     chosen code;
;   - not set up: each setup exit code's sentence and extra button;
;     Install Python waits for the setup window, steps the dialog back
;     from always-on-top meanwhile, then checks again and says what
;     changed; after it set Python up, Connect connects (no setup loop);
;   - set up: every status word; Connect with restart_desktop; a failed
;     connect; Disconnect asks first; Test Connection ok / failing / no
;     JSON; a click while a step runs is kept and runs next (the latest
;     wins), also one made while the opening status check runs;
;   - not ready: Connect looks again first (a server set up meanwhile is
;     connected, not set up again); exit 12, 15 (the per-app reason from
;     --connect --json, Open Log) and 16;
;   - settings: read, saved (only the changed keys, read back), refused,
;     a folder list the server reads never blocks another setting, a
;     UTF-8 settings.ini with a BOM converted first and updated in place
;     (no second section), and read by the server's own reader;
;   - the dialog closed while a program runs: no error, temp files gone.
; The dialog writes one line to VOICEKIT_CONNECT_DONE when an action ends,
; so every wait here is on that signal or on a control's text, never a
; bare sleep. Nothing here touches the real install, the real
; settings.ini or a Claude config.
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\ClaudeConnect.ahk"
#Include "%A_ScriptDir%\_harness.ahk"

TestBegin("claudeconnect-selftest")
fx := A_Temp "\vk-claudeconnect-" DllCall("GetCurrentProcessId", "uint")
doneF := fx "\done.log"
runsF := fx "\runs.log"
tpid := 0
EM := Chr(0x2014)
ELL := Chr(0x2026)
try DirDelete(fx, true)
DirCreate(fx)

; ============================================================
;  1. The pure pieces
; ============================================================
Check("state word: connected", ClaudeConnectStateText("connected") == "Connected")
Check("state word: other_copy", ClaudeConnectStateText("other_copy") == "Connected to another copy of VoiceKit")
Check("state word: not_installed", ClaudeConnectStateText("not_installed") == "Not installed")
Check("state word: not_connected", ClaudeConnectStateText("not_connected") == "Not connected")
Check("state word: unknown reads as not connected", ClaudeConnectStateText("zzz") == "Not connected")

; Every status ends with what to do, in the words of a button (or the
; one place to get Claude Desktop).
NextOk(t) => RegExMatch(t, "Click (Connect|Disconnect|Test Connection|Install Python|Open Log|Save Settings|Add Folder)\b|click (Connect|Disconnect|Test Connection|Install Python|Open Log|Save Settings|Add Folder)\b|claude\.ai/download")

l := ClaudeConnectStatusLines("")
Check("no venv: not set up line", l.server == "VoiceKit server: Not set up yet" && !l.ready, l.server)
Check("no venv: next step is Connect", InStr(l.note, "Click Connect to set it up") && NextOk(l.note), l.note)
Check("no venv: apps not connected", l.desktop == "Claude Desktop: Not connected" && l.code == "Claude Code: Not connected")
st := JsonParse('{"server_ready": true, "problem": "", "ahk_found": true, "desktop": {"state": "other_copy", "running": true}, "code": {"state": "not_installed"}}')
l := ClaudeConnectStatusLines(st)
Check("status: ready line", l.server == "VoiceKit server: Ready" && l.ready, l.server)
Check("status: desktop other copy", l.desktop == "Claude Desktop: Connected to another copy of VoiceKit", l.desktop)
Check("status: code not installed", l.code == "Claude Code: Not installed", l.code)
Check("status: desktop running seen", l.desktopRunning = true)
Check("status: other copy -> click Connect to use this copy", InStr(l.note, "Click Connect to connect Claude Desktop to this copy of VoiceKit."), l.note)
l := ClaudeConnectStatusLines(JsonParse('{"server_ready": true, "problem": "", "ahk_found": true, "desktop": {"state": "connected", "running": false}, "code": {"state": "not_installed"}}'))
Check("status: all set -> Test Connection", InStr(l.note, "All set") && InStr(l.note, "Click Test Connection"), l.note)
l := ClaudeConnectStatusLines(JsonParse('{"server_ready": true, "problem": "", "ahk_found": true, "desktop": {"state": "not_connected", "running": false}, "code": {"state": "not_connected"}}'))
Check("status: neither connected -> connect both", InStr(l.note, "Click Connect to connect both."), l.note)
l := ClaudeConnectStatusLines(JsonParse('{"server_ready": true, "problem": "", "ahk_found": true, "desktop": {"state": "not_installed", "running": false}, "code": {"state": "not_installed"}}'))
Check("status: no Claude app -> claude.ai/download", InStr(l.note, "claude.ai/download") && InStr(l.note, "click Connect"), l.note)
st := JsonParse('{"server_ready": false, "problem": "A package the server needs is missing (No module named fastmcp) - run mcp\\Setup-MCP.bat.", "ahk_found": false, "desktop": {"state": "connected", "running": false}, "code": {"state": "connected"}}')
l := ClaudeConnectStatusLines(st)
Check("status: not ready line", l.server == "VoiceKit server: Not ready" && !l.ready, l.server)
Check("status: problem, missing AutoHotkey, then Connect", InStr(l.note, "No module named fastmcp).") && InStr(l.note, "AutoHotkey v2 wasn't found")
    && InStr(l.note, "Click Connect to repair it") && !InStr(l.note, "Setup-MCP.bat"), l.note)
l := ClaudeConnectStatusLines("", "The status check didn't answer in time and was stopped.")
Check("status check failed: couldn't be checked, not 'not set up'", l.server == "VoiceKit server: Couldn't be checked" && !InStr(l.note, "Not set up")
    && InStr(l.note, "Click Test Connection") && InStr(l.note, "click Connect to repair it"), l.server " | " l.note)
Check("status: a bare state word is tolerated", ClaudeConnectStatusLines(Map("server_ready", 1, "desktop", "connected")).desktop == "Claude Desktop: Connected")
Check("problem text: the Setup-MCP.bat advice is dropped", ClaudeConnectProblemText("VoiceKit's Python environment is broken (gone) - run mcp\Setup-MCP.bat to rebuild it.") == "VoiceKit's Python environment is broken (gone)."
    && ClaudeConnectProblemText("The Python environment is missing (x). Run mcp\Setup-MCP.bat first.") == "The Python environment is missing (x).")

r := ClaudeConnectSetupSentence(10)
Check("setup 10: Python, Install Python button", InStr(r.text, "Python 3.10") && InStr(r.text, "Click Install Python") && r.button = "python", r.text)
for code in [11, 12, 13] {
    r := ClaudeConnectSetupSentence(code)
    Check("setup " code ": log named, Open Log button", InStr(r.text, "logs\mcp-setup.log") && InStr(r.text, "click Open Log") && r.button = "log", r.text)
}
Check("setup 11 says the environment", InStr(ClaudeConnectSetupSentence(11).text, "environment couldn't be created"))
r := ClaudeConnectSetupSentence(12)
Check("setup 12: not the internet alone", InStr(r.text, "packages") && InStr(r.text, "internet") && InStr(r.text, "Claude Desktop may be holding") && !InStr(r.text, "is open: quit"), r.text)
Check("setup 12 with Claude Desktop open: quit it first", InStr(ClaudeConnectSetupSentence(12, true).text, "Claude Desktop is open: quit it from its tray icon"))
Check("setup 13 says the self-check", InStr(ClaudeConnectSetupSentence(13).text, "self-check"))
r := ClaudeConnectSetupSentence(14)
Check("setup 14: no Claude app found -> install Claude Desktop", InStr(r.text, "neither Claude Desktop nor Claude Code was found") && InStr(r.text, "claude.ai/download") && r.button = "", r.text)
r := ClaudeConnectSetupSentence(15)
Check("setup 15: connecting failed, never 'install Claude Desktop'", InStr(r.text, "connecting to Claude didn't work") && !InStr(r.text, "claude.ai/download") && r.button = "log", r.text)
r := ClaudeConnectSetupSentence(16)
Check("setup 16: already running", r.text == "Setup is already running " EM " give it a minute, then click Connect again." && r.button = "", r.text)
Check("setup 0: connected", InStr(ClaudeConnectSetupSentence(0).text, "set up and connected") && ClaudeConnectSetupSentence(0).button = "")
Check("setup other code: named, log", InStr(ClaudeConnectSetupSentence(7).text, "(code 7)") && ClaudeConnectSetupSentence(7).button = "log")
Check("setup timeout: stopped, log", InStr(ClaudeConnectSetupSentence("timeout").text, "stopped") && ClaudeConnectSetupSentence("timeout").button = "log")
for code in [10, 11, 12, 13, 14, 15, 16, 7, "timeout"]
    Check("setup " code ": ends with what to do", NextOk(ClaudeConnectSetupSentence(code).text) || code = 15, ClaudeConnectSetupSentence(code).text)

Check("queued: connect", ClaudeConnectQueuedSentence("connect") == "One moment " EM " the last step is still running. Connecting next" ELL)
Check("queued: the others", InStr(ClaudeConnectQueuedSentence("remove"), "Disconnecting next") && InStr(ClaudeConnectQueuedSentence("check"), "Testing next")
    && InStr(ClaudeConnectQueuedSentence("python"), "setup window next"))
b := ClaudeConnectStatusLines("")
a := ClaudeConnectStatusLines(JsonParse('{"server_ready": true, "problem": "", "ahk_found": true, "desktop": {"state": "connected", "running": false}, "code": {"state": "not_installed"}}'))
t := ClaudeConnectChangeSentence(b, a)
Check("setup window: says what changed, then what to do", InStr(t, "Now VoiceKit server: Ready; Claude Desktop: Connected; Claude Code: Not installed.") && InStr(t, "Click Test Connection"), t)
t := ClaudeConnectChangeSentence(b, ClaudeConnectStatusLines(""))
Check("setup window: nothing changed, then what to do", InStr(t, "nothing changed") && InStr(t, "Click Connect to set it up"), t)
Check("setup window: no status before", InStr(ClaudeConnectChangeSentence("", a), "Now VoiceKit server: Ready"))

rs := ClaudeConnectRestartSentence()
Check("restart sentence: tray icon, closing not enough", InStr(rs, "tray icon") && InStr(rs, "closing the window is not enough"))
t := ClaudeConnectConnectReport(JsonParse('{"desktop": "connected", "code": "already", "restart_desktop": true, "messages": ["x"]}'))
Check("connect report: per app + restart", InStr(t, "Claude Desktop: connected.") && InStr(t, "Claude Code: was already connected.") && InStr(t, "tray icon") && !InStr(t, " x"), t)
t := ClaudeConnectConnectReport(JsonParse('{"desktop": "failed", "code": "replaced", "restart_desktop": false, "messages": ["Claude Desktop config is locked."]}'))
Check("connect report: failure carries the messages and the next step", InStr(t, "couldn't be changed") && InStr(t, "another copy") && InStr(t, "config is locked") && !InStr(t, "tray icon") && InStr(t, "click Connect again"), t)
t := ClaudeConnectConnectReport(JsonParse('{"desktop": "connected", "code": "absent", "restart_desktop": false, "messages": []}'))
Check("connect report: success -> Test Connection", InStr(t, "Click Test Connection"), t)
t := ClaudeConnectConnectReport(JsonParse('{"desktop": "absent", "code": "absent", "restart_desktop": false, "messages": []}'))
Check("connect report: neither app", InStr(t, "No Claude app was found") && InStr(t, "claude.ai/download"), t)
Check("connect report: no answer", InStr(ClaudeConnectConnectReport(""), "gave no answer") && NextOk(ClaudeConnectConnectReport("")))
t := ClaudeConnectConnectReport(JsonParse('{"error": "OSError: boom"}'))
Check("connect report: connect_claude's own error", InStr(t, "Connecting didn't work: OSError: boom.") && NextOk(t), t)
t := ClaudeConnectRemoveReport(JsonParse('{"desktop": "removed", "code": "other_copy", "messages": []}'))
Check("remove report", InStr(t, "Claude Desktop: disconnected.") && InStr(t, "left alone") && InStr(t, "quit it from its tray icon") && InStr(t, "Click Connect"), t)
t := ClaudeConnectRemoveReport(JsonParse('{"desktop": "absent", "code": "removed", "messages": []}'))
Check("remove report: absent desktop, no restart note", InStr(t, "not installed") && InStr(t, "Claude Code: disconnected.") && !InStr(t, "tray icon"), t)
Check("check report ok", ClaudeConnectCheckReport(JsonParse('{"ok": true, "tools": 41, "seconds": 1.3, "error": ""}')) == "Working " EM " 41 tools ready. Ask Claude to make a VoiceKit automation.")
t := ClaudeConnectCheckReport(JsonParse('{"ok": false, "tools": 0, "seconds": 30, "error": "No answer in 30 s"}'))
Check("check report failing: reason, then what to do", InStr(t, "The test didn't pass: No answer in 30 s.") && InStr(t, "Click Connect to repair the server"), t)
Check("check report: no reason", InStr(ClaudeConnectCheckReport(Map("ok", false)), "no reason was given"))

caps := ClaudeConnectModeCaptions()
Check("mode captions", caps.Length = 3 && caps[1] == "Yes (recommended)" && caps[2] == "Yes, and ID numbers too" && caps[3] == "No")
Check("mode -> caption", ClaudeConnectModeCaption("paths") == caps[1] && ClaudeConnectModeCaption("STRICT") == caps[2]
    && ClaudeConnectModeCaption("off") == caps[3] && ClaudeConnectModeCaption("") == caps[1] && ClaudeConnectModeCaption("bogus") == caps[1]
    && ClaudeConnectModeCaption('"strict"') == caps[2])
Check("caption -> mode", ClaudeConnectCaptionMode(caps[1]) == "paths" && ClaudeConnectCaptionMode(caps[2]) == "strict"
    && ClaudeConnectCaptionMode(caps[3]) == "off")

Check("wait 5 ok", ClaudeConnectWaitProblem("5") == "")
Check("wait 230 ok", ClaudeConnectWaitProblem(" 230 ") == "")
Check("wait 4 refused", InStr(ClaudeConnectWaitProblem("4"), "from 5 to 230 seconds") && InStr(ClaudeConnectWaitProblem("4"), "4 is outside"))
Check("wait 231 refused", InStr(ClaudeConnectWaitProblem("231"), "231 is outside"))
Check("wait empty refused", InStr(ClaudeConnectWaitProblem(""), "whole number"))
Check("wait text refused", InStr(ClaudeConnectWaitProblem("1.5"), "whole number") && InStr(ClaudeConnectWaitProblem("abc"), "whole number"))
Check("wait shown: default 50", ClaudeConnectWaitShown("") = 50 && ClaudeConnectWaitShown("x") = 50)
Check("wait shown: 0 is the default, as the server reads it", ClaudeConnectWaitShown("0") = 50)
Check("wait shown: clamped, quotes stripped", ClaudeConnectWaitShown("500") = 230 && ClaudeConnectWaitShown("1") = 5 && ClaudeConnectWaitShown("80") = 80
    && ClaudeConnectWaitShown('"80"') = 80)

Check("roots append to empty", ClaudeConnectRootsAppend("", "D:\Clients") == "D:\Clients")
Check("roots append", ClaudeConnectRootsAppend("C:\Zebra Holdings", "D:\Clients\") == "C:\Zebra Holdings;D:\Clients")
Check("roots append: no duplicate (case, slash)", ClaudeConnectRootsAppend(" C:\Zebra Holdings `; `;", "c:\zebra holdings\") == "C:\Zebra Holdings")
Check("roots append: a drive root keeps its slash", ClaudeConnectRootsAppend("", "E:\") == "E:\")
Check("roots tidy (quotes too)", ClaudeConnectRootsNormal(' C:\A `;`; "D:\B" ') == "C:\A;D:\B")
Check("roots: full paths ok", ClaudeConnectRootsProblem("C:\A;\\server\share\x;") == "")
Check("roots: what the server accepts is accepted", ClaudeConnectRootsProblem("%USERPROFILE%\Clients;D:/Zebra Holdings;D:;" '"E:\Smith"') == "")
Check("roots: relative refused", InStr(ClaudeConnectRootsProblem("C:\A;Clients\Smith"), "'Clients\Smith' isn't a full folder path"))
Check("roots: an unknown variable stays relative", InStr(ClaudeConnectRootsProblem("%VK_NO_SUCH_VAR_123%\Clients"), "isn't a full folder path"))
Check("picked folder with ';' is named", InStr(ClaudeConnectPickProblem("D:\Smith;James"), "'D:\Smith;James' has a semicolon (;)") && ClaudeConnectPickProblem("D:\Smith") == "")

Check("child PATH: machine, user, then this process's, each once", ClaudeConnectMergePath("C:\Win;C:\Py\", "C:\py;D:\Tools", "D:\Tools\;E:\Own;;")
    == "C:\Win;C:\Py\;D:\Tools;E:\Own", ClaudeConnectMergePath("C:\Win;C:\Py\", "C:\py;D:\Tools", "D:\Tools\;E:\Own;;"))
Check("child PATH: read from the registry, keeps this process's", InStr(";" ClaudeConnectChildPath() ";", ";" StrSplit(EnvGet("PATH"), ";")[1] ";"))

Check("json: last object line", ClaudeConnectGet(ClaudeConnectParseJson("noise`r`n{`"a`": 1}`r`n{`"a`": 2}`r`n"), "a", 0) = 2)
Check("json: none -> empty", ClaudeConnectParseJson("Traceback (most recent call last):`nboom") == "")
Check("json: BOM tolerated", ClaudeConnectGet(ClaudeConnectParseJson(Chr(0xFEFF) '{"ok": true}'), "ok", 0) = 1)
Check("first line", ClaudeConnectFirstLine("`r`n  `nModuleNotFoundError: x`nmore") == "ModuleNotFoundError: x")

; ============================================================
;  1b. settings.ini's encoding
; ============================================================
; A settings.ini as a hand edit in Notepad leaves it: UTF-8 with a BOM,
; an [AI] key (encrypted, as AI.ahk writes it) and other sections, a
; non-ASCII value. It must come out as UTF-16 with exactly this text.
iniBody := "[AI]`r`nKey=AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAAx9yQ+3Zk0Uq1hD8lNnB2fQ==`r`nModel=openrouter/auto`r`n`r`n"
    . "[Privacy]`r`nMode=off`r`nMaskRoots=C:\Zebra Holdings`r`n`r`n[Theme]`r`nAccent=Zo" Chr(0xEB) " Caf" Chr(0xE9) "`r`n"
WriteBytes(path, text, enc) {
    try FileDelete(path)
    f := FileOpen(path, "w", enc)
    f.Write(text)
    f.Close()
}
Bytes(path) {
    b := FileRead(path, "RAW")
    s := ""
    loop Min(b.Size, 4)
        s .= Format("{:02X}", NumGet(b, A_Index - 1, "uchar"))
    return s
}
encF := fx "\enc\settings.ini"
DirCreate(fx "\enc")
WriteBytes(encF, iniBody, "UTF-8")
Check("fixture: UTF-8 with a BOM", Bytes(encF) = "EFBBBF5B" && ClaudeConnectIniKind(encF) = "utf8bom")
Check("BOM file: IniRead can't see its first section (why it is converted)", IniRead(encF, "AI", "Model", "<none>") == "<none>")
why := ClaudeConnectIniPrepare(encF, &conv)
Check("BOM file: converted", why == "" && conv, why)
Check("BOM file: now UTF-16 with a BOM", Bytes(encF) = "FFFE5B00" && ClaudeConnectIniKind(encF) = "utf16")
Check("BOM file: the text is unchanged, character for character", FileRead(encF, "UTF-16") == iniBody)
Check("BOM file: the [AI] key reads back whole", IniRead(encF, "AI", "Key", "") == "AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAAx9yQ+3Zk0Uq1hD8lNnB2fQ==")
Check("BOM file: the other values read", IniRead(encF, "Privacy", "Mode", "") == "off" && IniRead(encF, "Theme", "Accent", "") == "Zo" Chr(0xEB) " Caf" Chr(0xE9))
left := 0
Loop Files fx "\enc\settings.ini.tmp-*"
    left += 1
Check("BOM file: no temp file left", left = 0)
why := ClaudeConnectIniPrepare(encF, &conv)
Check("UTF-16 file: left alone", why == "" && !conv && FileRead(encF, "UTF-16") == iniBody)
WriteBytes(encF, iniBody, "UTF-8-RAW")
Check("UTF-8 without a BOM, non-ASCII text: seen as UTF-8", ClaudeConnectIniKind(encF) = "utf8")
why := ClaudeConnectIniPrepare(encF, &conv)
Check("UTF-8 without a BOM: converted, text unchanged", why == "" && conv && Bytes(encF) = "FFFE5B00" && FileRead(encF, "UTF-16") == iniBody)
ascii := "[MCP]`r`nMaxWaitSeconds=80`r`n"
WriteBytes(encF, ascii, "UTF-8-RAW")
why := ClaudeConnectIniPrepare(encF, &conv)
Check("ASCII file: left alone", why == "" && !conv && ClaudeConnectIniKind(encF) = "ascii" && FileRead(encF, "UTF-8") == ascii)
WriteBytes(encF, iniBody, "UTF-8")
lock := FileOpen(encF, "r -wd")              ; readable, but it can't be replaced
why := ClaudeConnectIniPrepare(encF, &conv)
lock.Close()
Check("locked file: not converted, said so", why != "" && !conv && InStr(why, "couldn't be converted"), why)
Check("locked file: untouched", Bytes(encF) = "EFBBBF5B" && FileRead(encF, "UTF-8") == iniBody)
left := 0
Loop Files fx "\enc\settings.ini.tmp-*"
    left += 1
Check("locked file: no temp file left", left = 0)
Check("no file: nothing to do", ClaudeConnectIniPrepare(fx "\enc\none.ini", &conv) == "" && !conv && !FileExist(fx "\enc\none.ini"))

; A setting written twice is folded into one, keeping what the server uses
; (mcp\privacy.py _privacy_from: the strictest Mode, every folder, a blanket
; unmask only when every value allows it; the first MaxWaitSeconds).
AIKEY := "Key=AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAAx9yQ+3Zk0Uq1hD8lNnB2fQ=="
twice := "[Privacy]`r`nMode=off`r`nMaskRoots=C:\Zebra Holdings`r`nAllowBlanketUnmask=1`r`n`r`n"
    . "[AI]`r`n" AIKEY "`r`n`r`n[MCP]`r`nMaxWaitSeconds=80`r`n`r`n"
    . "[privacy]`r`n; added by hand`r`nMode=strict`r`nMaskRoots=D:\Smith`;c:\zebra holdings`r`nAllowBlanketUnmask=0`r`n`r`n"
    . "[MCP]`r`nMaxWaitSeconds=200`r`n"
want := "[Privacy]`r`nMode=strict`r`nMaskRoots=C:\Zebra Holdings`;D:\Smith`r`nAllowBlanketUnmask=0`r`n; added by hand`r`n`r`n"
    . "[AI]`r`n" AIKEY "`r`n`r`n[MCP]`r`nMaxWaitSeconds=80`r`n`r`n"
got := ClaudeConnectIniFold(twice, &fo)
Check("fold: two [Privacy] and two [MCP] sections become one each", fo && got == want, StrReplace(got, "`r`n", " / "))
got := ClaudeConnectIniFold("[Privacy]`nMode=strict`nmode=off`n[Theme]`nA=1", &fo)
Check("fold: a key twice in one section, LF ends kept", fo && got == "[Privacy]`nMode=strict`n[Theme]`nA=1", StrReplace(got, "`n", " / "))
got := ClaudeConnectIniFold("[Privacy]`r`nMode=paths`r`n[Privacy]`r`nMode=off`r`nAllowBlanketUnmask=1", &fo)
Check("fold: a weaker later value loses, a later-only unmask is dropped", fo && got == "[Privacy]`r`nMode=paths`r`n", StrReplace(got, "`r`n", " / "))
got := ClaudeConnectIniFold("[MCP]`r`nX=1`r`n[Privacy]`r`nMaskRoots=C:\A`r`n[Privacy]`r`nMode=bogus`r`n", &fo)
Check("fold: an unknown Mode word reads strict, a later-only Mode moves up", fo
    && got == "[MCP]`r`nX=1`r`n[Privacy]`r`nMaskRoots=C:\A`r`nMode=strict`r`n", StrReplace(got, "`r`n", " / "))
plain := "[Privacy]`r`nMode=off`r`n[AI]`r`n" AIKEY "`r`n[Privacy2]`r`nMode=x`r`n"
Check("fold: nothing twice -> unchanged", ClaudeConnectIniFold(plain, &fo) == plain && !fo)
; Through IniPrepare: a UTF-16 file (what IniWrite makes) is folded in
; place, crash-safely, and IniRead then sees what the server uses.
WriteBytes(encF, twice, "UTF-16")
why := ClaudeConnectIniPrepare(encF, &conv, &fo)
Check("fold: UTF-16 file folded, not 'converted'", why == "" && fo && !conv && Bytes(encF) = "FFFE5B00" && FileRead(encF, "UTF-16") == want, why)
Check("fold: IniRead now sees the stricter setting", IniRead(encF, "Privacy", "Mode", "") == "strict" && IniRead(encF, "Privacy", "AllowBlanketUnmask", "") == "0"
    && IniRead(encF, "MCP", "MaxWaitSeconds", "") == "80")
Check("fold: the [AI] key reads back whole", IniRead(encF, "AI", "Key", "") == SubStr(AIKEY, 5))
why := ClaudeConnectIniPrepare(encF, &conv, &fo)
Check("fold: a folded file is left alone next time", why == "" && !fo && !conv)
WriteBytes(encF, "[MCP]`r`nMaxWaitSeconds=80`r`nMaxWaitSeconds=90`r`n", "UTF-8-RAW")
why := ClaudeConnectIniPrepare(encF, &conv, &fo)
Check("fold: an ASCII file stays ASCII", why == "" && fo && !conv && ClaudeConnectIniKind(encF) = "ascii"
    && FileRead(encF, "UTF-8") == "[MCP]`r`nMaxWaitSeconds=80`r`n", FileRead(encF, "UTF-8"))
WriteBytes(encF, twice, "UTF-8")
why := ClaudeConnectIniPrepare(encF, &conv, &fo)
Check("fold: a UTF-8 BOM file is converted and folded in one write", why == "" && fo && conv && FileRead(encF, "UTF-16") == want, why)
WriteBytes(encF, twice, "UTF-16")
lock := FileOpen(encF, "r -wd")
why := ClaudeConnectIniPrepare(encF, &conv, &fo)
lock.Close()
Check("fold: a locked file is untouched and named", InStr(why, "couldn't be tidied") && !fo && FileRead(encF, "UTF-16") == twice, why)
left := 0
Loop Files fx "\enc\settings.ini.tmp-*"
    left += 1
Check("fold: no temp file left", left = 0)
; The server's own reader gives the same settings before and after.
pyF := A_ScriptDir "\..\mcp\.venv\Scripts\python.exe"
if FileExist(pyF) {
    WriteBytes(fx "\enc\before.ini", twice, "UTF-16")
    WriteBytes(fx "\enc\after.ini", want, "UTF-16")
    outF := fx "\pyfold.txt"
    code := "import sys; sys.path.insert(0, sys.argv[1]); import privacy; r = []`n"
        . "for p in sys.argv[2:]:`n"
        . "    t, h, _ = privacy._ini_text(open(p, 'rb').read()); s = privacy._privacy_from(t, h)`n"
        . "    r.append(s['mode'] + '|' + ';'.join(s['mask_roots']).lower() + '|' + str(s['allow_blanket_unmask']))`n"
        . "print(' / '.join(r))"
    FileOpen(fx "\pyfold.py", "w", "UTF-8-RAW").Write(code)
    rc := RunWait('"' ComSpecPath() '" /c ""' pyF '" -I "' fx '\pyfold.py" "' A_ScriptDir '\..\mcp" "' fx '\enc\before.ini" "' fx '\enc\after.ini" > "' outF '" 2>&1"', , "Hide")
    got := ""
    try got := Trim(FileRead(outF, "UTF-8"), " `r`n")
    if (rc = 0)
        Check("fold: the server reads the same settings before and after", got == "strict|c:\zebra holdings;d:\smith|False / strict|c:\zebra holdings;d:\smith|False", got)
    else
        Say("SKIP  the server's reader couldn't be loaded (exit " rc ")   [" SubStr(StrReplace(got, "`n", " "), 1, 200) "]")
} else
    Say("SKIP  no mcp\.venv: the server's reader wasn't run for the fold")

; ============================================================
;  1c. Every fixed message fits its area at 100% and 150%
; ============================================================
; Lines `text` takes in an Edit of logical width w (the dialog's 520) in
; Segoe UI 10 pt at dpi, as the Edit wraps it.
MeasureLines(text, dpi, w := 520) {
    hdc := DllCall("CreateCompatibleDC", "ptr", 0, "ptr")
    hf := DllCall("CreateFontW", "int", -Round(10 * dpi / 72), "int", 0, "int", 0, "int", 0, "int", 400
        , "uint", 0, "uint", 0, "uint", 0, "uint", 1, "uint", 0, "uint", 0, "uint", 5, "uint", 0, "str", "Segoe UI", "ptr")
    old := DllCall("SelectObject", "ptr", hdc, "ptr", hf, "ptr")
    rc := Buffer(16, 0)
    NumPut("int", Round(w * dpi / 96) - Round(8 * dpi / 96), rc, 8)       ; less the Edit's margins
    DllCall("DrawTextW", "ptr", hdc, "str", text, "int", -1, "ptr", rc, "uint", 0x2C10)   ; CALCRECT|WORDBREAK|EDITCONTROL|NOPREFIX
    tm := Buffer(64, 0)
    DllCall("GetTextMetricsW", "ptr", hdc, "ptr", tm)
    lh := NumGet(tm, 0, "int")
    DllCall("SelectObject", "ptr", hdc, "ptr", old)
    DllCall("DeleteObject", "ptr", hf)
    DllCall("DeleteDC", "ptr", hdc)
    return Ceil(NumGet(rc, 12, "int") / lh)
}
resultMsgs := []
for code in [0, 10, 11, 12, 13, 14, 15, 16, 7, "timeout"]
    for running in [false, true]
        resultMsgs.Push(ClaudeConnectSetupSentence(code, running).text)
resultMsgs.Push(ClaudeConnectSetupSentence(0).text "  " ClaudeConnectRestartSentence())
; Exit 12 with each cause Setup-MCP.bat can name (its PIPWHY sentences).
causeLog := "Likely cause: locked - A program is holding the server's files - usually Claude Desktop. Quit Claude Desktop from its tray icon (right-click it, then Quit), then try again.`n"
    . "Likely cause: network - The packages couldn't be downloaded. Check the internet connection, then try again.`n"
    . "Likely cause: python - Python 3.15 ARM64 has no ready-made packages for the server yet. Install Python 3.12 (winget install Python.Python.3.12, or https://www.python.org/downloads/windows/), then try again.`n"
for cl in StrSplit(causeLog, "`n")
    if (cl != "")
        resultMsgs.Push(ClaudeConnectSetupSentence(12, true, ClaudeConnectLogCause(cl)).text)
c := ClaudeConnectLogCause("noise`r`n" StrSplit(causeLog, "`n")[2] "`r`n")
Check("log cause: kind and sentence in the dialog's words", c.kind == "network" && c.why == "The packages couldn't be downloaded. Check the internet connection, then click Connect again.", c.kind " | " c.why)
c := ClaudeConnectLogCause("Likely cause: other - The details are in the log.")
Check("log cause: 'other' gives the usual sentence", c.kind == "other" && c.why == "" && InStr(ClaudeConnectSetupSentence(12, false, c).text, "internet connection may be down"))
Check("log cause: none in the log", ClaudeConnectLogCause("pip output").kind == "" && ClaudeConnectSetupSentence(12, false, ClaudeConnectLogCause("")).text == ClaudeConnectSetupSentence(12).text)
c := ClaudeConnectLogCause(StrSplit(causeLog, "`n")[1])
Check("log cause 12: ends with what to do", NextOk(ClaudeConnectSetupSentence(12, true, c).text), ClaudeConnectSetupSentence(12, true, c).text)
resultMsgs.Push(ClaudeConnectSetupSentence(15).text "  " ClaudeConnectConnectReport(JsonParse('{"desktop": "failed", "code": "absent", "restart_desktop": false, "messages": ["Claude Desktop' "'" 's config file isn' "'" 't valid JSON - left it untouched."]}'))
    . "  The setup's details are in logs\mcp-setup.log " EM " click Open Log.")
resultMsgs.Push(ClaudeConnectConnectReport(JsonParse('{"desktop": "replaced", "code": "replaced", "restart_desktop": true, "messages": []}')))
resultMsgs.Push(ClaudeConnectConnectReport(JsonParse('{"desktop": "absent", "code": "absent", "restart_desktop": false, "messages": []}')))
resultMsgs.Push(ClaudeConnectRemoveReport(JsonParse('{"desktop": "removed", "code": "other_copy", "messages": []}')))
resultMsgs.Push(ClaudeConnectCheckReport(Map("ok", false, "error", "The server stopped before it answered: ModuleNotFoundError: No module named 'fastmcp'")))
resultMsgs.Push(ClaudeConnectCheckReport(""))
for k in ["connect", "remove", "check", "python"]
    resultMsgs.Push(ClaudeConnectQueuedSentence(k))
resultMsgs.Push(ClaudeConnectChangeSentence("", ClaudeConnectStatusLines(JsonParse('{"server_ready": true, "problem": "", "ahk_found": true, "desktop": {"state": "other_copy", "running": false}, "code": {"state": "other_copy"}}'))))
resultMsgs.Push("Saved " EM " Claude uses the new settings from its next request. Claude's tool list shows the new longest wait after Claude reconnects (quit Claude and open it again).")
resultMsgs.Push("The longest wait was written, but settings.ini reads back differently " EM " it may be open in another program. Close it, then click Save Settings again.")
resultMsgs.Push("The settings couldn't be saved: settings.ini is saved as UTF-8, and it couldn't be converted (is it open in another program?).  Close it, then click Save Settings again.")
resultMsgs.Push("The settings couldn't be saved: settings.ini sets a privacy or wait setting more than once, and it couldn't be tidied (is it open in another program?).  Close it, then click Save Settings again.")
resultMsgs.Push(ClaudeConnectFoldedSentence())
resultMsgs.Push(ClaudeConnectRootsProblem("C:\Zebra Holdings;Clients\Zebra Holdings\Smith"))
resultMsgs.Push(ClaudeConnectPickProblem("D:\Clients\Zebra Holdings;Smith"))
resultMsgs.Push("Setup is open in its own window " EM " follow it to install Python. This dialog checks again when that window closes.")
noteMsgs := []
probs := ["VoiceKit's Python environment isn't set up yet - run mcp\Setup-MCP.bat."
    , "VoiceKit's Python environment didn't answer within 30 s."
    , "VoiceKit's Python environment is broken (the Python it was made from is gone) - run mcp\Setup-MCP.bat to rebuild it."
    , "VoiceKit's MCP needs fastmcp 3 or newer - run mcp\Setup-MCP.bat."
    , "A package the server needs is missing (ModuleNotFoundError: No module named 'fastmcp') - run mcp\Setup-MCP.bat."]
for p in probs
    for ahk in ["true", "false"]
        noteMsgs.Push(ClaudeConnectStatusLines(JsonParse('{"server_ready": false, "problem": "' StrReplace(p, "\", "\\") '", "ahk_found": ' ahk ', "desktop": {"state": "other_copy", "running": true}, "code": {"state": "other_copy"}}')).note)
for ds in ["connected", "other_copy", "not_connected", "not_installed"]
    noteMsgs.Push(ClaudeConnectStatusLines(JsonParse('{"server_ready": true, "problem": "", "ahk_found": false, "desktop": {"state": "' ds '", "running": true}, "code": {"state": "other_copy"}}')).note)
noteMsgs.Push(ClaudeConnectStatusLines("").note)
noteMsgs.Push(ClaudeConnectStatusLines("", "The status check didn't work (code 1): ModuleNotFoundError: No module named 'json5'.").note)
noteBudget := 3, resultBudget := 4
for dpi in [96, 144] {
    worst := 0, wt := ""
    for t in noteMsgs
        if ((n := MeasureLines(t, dpi)) > worst)
            worst := n, wt := t
    Check("every status note fits its " noteBudget " lines at " Round(dpi / 96 * 100) "%", worst <= noteBudget, worst " lines: " wt)
    worst := 0, wt := ""
    for t in resultMsgs
        if ((n := MeasureLines(t, dpi)) > worst)
            worst := n, wt := t
    Check("every fixed result fits its " resultBudget " lines at " Round(dpi / 96 * 100) "%", worst <= resultBudget, worst " lines: " wt)
}
for t in noteMsgs
    if !NextOk(t) {
        Check("every status note ends with what to do", false, t)
        break
    }

; ============================================================
;  2. The dialog, in a child, against fakes
; ============================================================
WriteFile(fx "\fake-connect.ahk", "
(
#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
OnError((e, m) => ExitApp(99))
Note(line) {
    loop 40 {
        try {
            FileAppend(line . Chr(10), A_ScriptDir . '\runs.log')
            return
        }
        Sleep(25)
    }
}
act := A_Args.Length ? RegExReplace(A_Args[1], '^-+') : 'none'
dir := A_ScriptDir
Note(act)
if FileExist(dir . '\delay-' . act . '.txt')
    Sleep(Integer(Trim(FileRead(dir . '\delay-' . act . '.txt'))))
if FileExist(dir . '\reply-' . act . '.json')
    FileAppend(FileRead(dir . '\reply-' . act . '.json'), '*')
if FileExist(dir . '\stderr-' . act . '.txt')
    FileAppend(FileRead(dir . '\stderr-' . act . '.txt'), '**')
ExitApp(FileExist(dir . '\code-' . act . '.txt') ? Integer(Trim(FileRead(dir . '\code-' . act . '.txt'))) : 0)
)")
; The fake setup reads everything it needs BEFORE it notes its start, so
; the suite may rewrite the files as soon as the note is there.
WriteFile(fx "\fake-setup.ahk", "
(
#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
OnError((e, m) => ExitApp(99))
Note(line) {
    loop 40 {
        try {
            FileAppend(line . Chr(10), A_ScriptDir . '\runs.log')
            return
        }
        Sleep(25)
    }
}
dir := A_ScriptDir
code := Integer(Trim(FileRead(dir . '\setup-code.txt')))
delay := FileExist(dir . '\setup-delay.txt') ? Integer(Trim(FileRead(dir . '\setup-delay.txt'))) : 0
py := FileExist(dir . '\setup-makepy.txt') ? Trim(FileRead(dir . '\setup-makepy.txt'), ' ' . Chr(13) . Chr(10)) : ''
Note('setup')
if delay
    Sleep(delay)
if (py != '') {
    DirCreate(RegExReplace(py, '\\[^\\]+$'))
    FileCopy(A_AhkPath, py, 1)
}
ExitApp(code)
)")

; --- helpers ---------------------------------------------------
WriteFile(path, text) {
    loop 20 {
        try {
            try FileDelete(path)
            FileAppend(text, path, "UTF-8-RAW")
            return
        }
        Sleep(50)
    }
    Say("FAIL  couldn't write the fixture " path)
}
Reply(act, json, code := 0, stderr := "") {
    global fx
    WriteFile(fx "\reply-" act ".json", json)
    WriteFile(fx "\code-" act ".txt", code "")
    if (stderr != "")
        WriteFile(fx "\stderr-" act ".txt", stderr)
    else
        try FileDelete(fx "\stderr-" act ".txt")
}
StatusJson(ready, desk, code, running := false, problem := "") {
    return '{"server_ready": ' (ready ? "true" : "false") ', "problem": "' problem '", "ahk_found": true, '
        . '"desktop": {"state": "' desk '", "running": ' (running ? "true" : "false") '}, "code": {"state": "' code '"}}'
}
; The file's lines; [] when there is no file; "" when it couldn't be read
; (a writer had it open) -- never [] for that, so a count can't drop to 0.
ReadLines(f) {
    loop 20 {
        try {
            t := FileRead(f, "UTF-8")
            t := Trim(StrReplace(t, "`r"), "`n" Chr(0xFEFF))
            return (t = "") ? [] : StrSplit(t, "`n")
        }
        if !FileExist(f)
            return []
        Sleep(25)
    }
    return ""
}
FileLines(f) {
    start := A_TickCount
    loop {
        r := ReadLines(f)
        if IsObject(r)
            return r
        if (A_TickCount - start > 5000) {
            Say("FAIL  " f " stayed unreadable")
            return []
        }
        Sleep(50)
    }
}
DoneCount() => FileLines(doneF).Length
RunCount(word) {
    n := 0
    for ln in FileLines(runsF)
        if (ln == word)
            n += 1
    return n
}
; Wait until the done lines written after the first `since` hold `words`
; in that order (others may come between).
WaitSeq(words, since, ms := 20000) {
    start := A_TickCount
    loop {
        lines := FileLines(doneF), i := 1
        loop lines.Length - since
            if (i <= words.Length && lines[since + A_Index] == words[i])
                i += 1
        if (i > words.Length)
            return true
        if (A_TickCount - start > ms)
            return false
        Sleep(50)
    }
}
WaitDone(word, since, ms := 20000) => WaitSeq([word], since, ms)
NewDone(since) {
    lines := FileLines(doneF), s := ""
    loop lines.Length - since
        s .= (A_Index > 1 ? " | " : "") lines[since + A_Index]
    return s
}
; Every text of the window, joined (the status lines, the note, the result).
Texts(win) {
    s := ""
    try {
        for h in WinGetControlsHwnd("ahk_id " win)
            try if (ControlGetClassNN(h) ~= "^(Static|Edit)\d+$")
                s .= ControlGetText(h) "`n"
    }
    return s
}
HasText(win, frag) => InStr(Texts(win), frag)
WaitText(win, frag, ms := 5000) {
    start := A_TickCount
    while (A_TickCount - start < ms) {
        if HasText(win, frag)
            return true
        Sleep(30)
    }
    return false
}
WaitUntil(fn, ms := 10000) {
    start := A_TickCount
    loop {
        try {
            if fn()
                return true
        }
        if (A_TickCount - start > ms)
            return false
        Sleep(50)
    }
}
Btn(win, cap) {
    try {
        for h in WinGetControlsHwnd("ahk_id " win)
            try if (ControlGetClassNN(h) ~= "^Button\d+$" && ControlGetText(h) == cap)
                return h
    }
    return 0
}
BtnVisible(win, cap) {
    h := Btn(win, cap)
    try return h && ControlGetVisible(h)
    return false
}
; A click as the window sees one: WM_COMMAND / BN_CLICKED, posted.
Press(win, cap) {
    h := Btn(win, cap)
    if !h
        return false
    PostMessage(0x111, DllCall("GetDlgCtrlID", "ptr", h, "int"), h, , "ahk_id " win)
    return true
}
; Press, then wait for the done line `word`.
Act(win, cap, word, ms := 20000) {
    n := DoneCount()
    if !Press(win, cap)
        return false
    return WaitDone(word, n, ms)
}
Topmost(win) {
    try return (WinGetExStyle("ahk_id " win) & 0x8) ? 1 : 0
    return -1
}
; The target's measurement of a read-only area once it holds the text the
; window shows now: {lines, visible, scroll}, or "" when it never did.
AreaFit(win, key, nn) {
    want := 0
    try want := StrLen(ControlGetText(nn, "ahk_id " win))
    start := A_TickCount
    loop {
        v := StrSplit(TargetState(key), ",")
        if (v.Length = 4 && Integer(v[4]) = want)
            return {lines: Integer(v[1]), visible: Integer(v[2]), scroll: Integer(v[3])}
        if (A_TickCount - start > 3000)
            return ""
        Sleep(100)
    }
}
BoxText(b) => IsObject(b) ? b.lines " of " b.visible " lines, scroll " b.scroll : "no measurement"
; Start the target with the seams; returns the dialog's hwnd (0 on failure).
; waitStatus: wait for the opening status check to finish.
Open(pyPath, ini := "", waitStatus := true) {
    global tpid, fx, doneF
    try FileDelete(doneF)
    try FileDelete(A_ScriptDir "\claudeconnect-selftest.state")
    try FileDelete(A_ScriptDir "\claudeconnect-selftest.stop")
    env := Map("PY", pyPath, "SCRIPT", fx "\fake-connect.ahk"
        , "SETUP", '"' A_AhkPath '" "' fx '\fake-setup.ahk"'
        , "INI", ini != "" ? ini : fx "\none\settings.ini", "DONE", doneF, "LOG", fx "\mcp-setup.log")
    for k, v in env
        EnvSet("VOICEKIT_CONNECT_" k, v)
    win := TargetLaunch("claudeconnect-target.ahk", "Connect Claude ahk_class AutoHotkeyGUI", &tpid, 10, 300)
    for k, v in env
        EnvSet("VOICEKIT_CONNECT_" k)
    if win && waitStatus && !WaitDone("status", 0) {
        Say("FAIL  the status check on open never finished   [" NewDone(0) "]")
        return 0
    }
    return win
}
; Close the target and wait until it has gone.
Shut() {
    global tpid
    if !tpid
        return
    TargetStop()
    if !ProcessWaitClose(tpid, 5)
        try ProcessClose(tpid)
    tpid := 0
    try FileDelete(A_ScriptDir "\claudeconnect-selftest.state")
    try FileDelete(A_ScriptDir "\claudeconnect-selftest.stop")
}
NoErrors(label) {
    global tpid
    ok := TargetState("errors") = "0"
    Check(label ": no uncaught error in the dialog", ok, ok ? "" : "last=" TargetState("last"))
    Check(label ": no error dialog", !WinExist("ahk_class #32770 ahk_pid " tpid))
}
NoQueuedText(win, label) {
    Check(label ": no 'one moment' left on screen", !HasText(win, "One moment") && !HasText(win, "next" ELL), Texts(win))
}
Cleanup() {
    global fx
    Shut()
    try DirDelete(fx, true)
}

; --- 2a. not set up --------------------------------------------
noPy := fx "\venv\python.exe"
win := Open(noPy)
if !win {
    Cleanup()
    TestEnd()
}
WinGetPos(, , &ww, &wh, "ahk_id " win)
Check("dialog fits a 720-px-high screen (logical height <= 680)", wh * 96 / A_ScreenDPI <= 680, "logical " Round(wh * 96 / A_ScreenDPI) " x " Round(ww * 96 / A_ScreenDPI))
b := AreaFit(win, "note", "Edit1")
Check("the note area has " noteBudget " lines", IsObject(b) && b.visible = noteBudget, BoxText(b))
b := AreaFit(win, "result", "Edit4")
Check("the result area has " resultBudget " lines", IsObject(b) && b.visible = resultBudget, BoxText(b))
for cap in ["Connect", "Disconnect", "Test Connection", "Close", "Save Settings", "Add Folder"]
    Check("button '" cap "' is there and visible", BtnVisible(win, cap))
Check("Install Python and Open Log hidden at first", Btn(win, "Install Python") && !BtnVisible(win, "Install Python") && Btn(win, "Open Log") && !BtnVisible(win, "Open Log"))
Check("not set up: says so, and what to do", HasText(win, "Not set up yet") && HasText(win, "Click Connect to set it up"), Texts(win))
Check("not set up: apps not connected", HasText(win, "Claude Desktop: Not connected") && HasText(win, "Claude Code: Not connected"))
Check("not set up: nothing was run on open", FileLines(runsF).Length = 0)
Check("says when settings apply", HasText(win, "Changes apply to Claude's next request."))
Check("the dialog is always on top", Topmost(win) = 1)

Check("not set up: Test Connection answers", Act(win, "Test Connection", "check"), NewDone(0))
Check("not set up: Test Connection says click Connect first", HasText(win, "click Connect first"))
Check("not set up: Disconnect answers", Act(win, "Disconnect", "remove"))
Check("not set up: Disconnect says there's nothing to do", HasText(win, "Nothing to disconnect"))
Check("not set up: still nothing run", FileLines(runsF).Length = 0)

; Connect runs the setup; each exit code gets its sentence.
cases := [[10, "Python 3.10", "python"], [11, "environment couldn't be created", "log"]
    , [12, "packages the server needs", "log"], [13, "self-check", "log"]
    , [14, "claude.ai/download", ""], [16, "Setup is already running", ""], [7, "(code 7)", "log"]]
for c in cases {
    WriteFile(fx "\setup-code.txt", c[1] "")
    before := RunCount("setup")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["setup " c[1], "status"], n)
    Check("setup exit " c[1] ": Connect ran the setup once", ok && RunCount("setup") = before + 1, NewDone(n))
    Check("setup exit " c[1] ": its sentence", HasText(win, c[2]), Texts(win))
    Check("setup exit " c[1] ": the right extra button", BtnVisible(win, "Install Python") = (c[3] = "python")
        && BtnVisible(win, "Open Log") = (c[3] = "log"))
    Check("setup exit " c[1] ": still not set up", HasText(win, "Not set up yet"))
    if (c[1] = 10) {
        ; The visible setup: the dialog steps back from always-on-top while
        ; its window is open, waits for it, then looks again.
        WriteFile(fx "\setup-delay.txt", "1500")
        before := RunCount("setup")
        n := DoneCount()
        Press(win, "Install Python")
        Check("Install Python: the setup runs", WaitUntil(() => RunCount("setup") = before + 1, 10000))
        Check("Install Python: says to follow the setup window", WaitText(win, "Setup is open in its own window"), Texts(win))
        Check("Install Python: the dialog is not on top meanwhile", WaitUntil(() => Topmost(win) = 0, 3000))
        Check("Install Python: done after the window closed", WaitSeq(["status", "python"], n), NewDone(n))
        Check("Install Python: on top again", Topmost(win) = 1)
        Check("Install Python: says nothing changed, then what to do", HasText(win, "The setup window closed, and nothing changed.") && HasText(win, "Click Connect to set it up"), Texts(win))
        try FileDelete(fx "\setup-delay.txt")
    }
}

; A slow setup: progress is shown while it runs.
WriteFile(fx "\setup-code.txt", "0")
WriteFile(fx "\setup-delay.txt", "1500")
WriteFile(fx "\setup-makepy.txt", noPy)
Reply("status", StatusJson(true, "connected", "not_installed", true))
n := DoneCount()
Press(win, "Connect")
Check("setup: progress text while it runs", WaitText(win, "this can take a minute or two"))
ok := WaitSeq(["setup 0", "status"], n)
Check("setup exit 0: done, then a status check", ok, NewDone(n))
Check("setup exit 0: the python it made is used for the status", RunCount("status") = 1)
Check("setup exit 0: Ready", HasText(win, "VoiceKit server: Ready"), Texts(win))
Check("setup exit 0: connected sentence + restart (Desktop is open)", HasText(win, "set up and connected") && HasText(win, "closing the window is not enough"), Texts(win))
Check("setup exit 0: desktop line", HasText(win, "Claude Desktop: Connected") && HasText(win, "Claude Code: Not installed"))
Check("setup exit 0: no extra button", !BtnVisible(win, "Install Python") && !BtnVisible(win, "Open Log"))
try FileDelete(fx "\setup-delay.txt")
try FileDelete(fx "\setup-makepy.txt")
NoErrors("not set up")
Press(win, "Close")
Check("Close closes the dialog", TargetState("dialog", "closed", 3000) = "closed")
Shut()
try DirDelete(fx "\venv", true)           ; the python the fake setup made

; --- 2a2. Install Python sets things up: Connect then connects ----------
try FileDelete(runsF)
win := Open(noPy)
if win {
    WriteFile(fx "\setup-code.txt", "10")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["setup 10", "status"], n)
    Check("python loop: setup says Python is missing", ok && BtnVisible(win, "Install Python"), NewDone(n))
    ; The visible setup installs Python and sets the server up.
    WriteFile(fx "\setup-code.txt", "0")
    WriteFile(fx "\setup-makepy.txt", noPy)
    Reply("status", StatusJson(true, "not_connected", "not_installed"))
    n := DoneCount()
    ok := Press(win, "Install Python") && WaitSeq(["status", "python"], n)
    Check("python loop: the dialog looked again by itself", ok && RunCount("status") = 1, NewDone(n))
    Check("python loop: says what changed", HasText(win, "The setup window closed. Now VoiceKit server: Ready") && HasText(win, "Click Connect to connect Claude Desktop."), Texts(win))
    Check("python loop: Install Python hidden again", !BtnVisible(win, "Install Python"))
    try FileDelete(fx "\setup-makepy.txt")
    Reply("connect", '{"desktop": "connected", "code": "absent", "restart_desktop": false, "messages": []}')
    Reply("status", StatusJson(true, "connected", "not_installed"))
    before := RunCount("setup")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["connect", "status"], n)
    Check("python loop: Connect now connects, no second setup", ok && RunCount("setup") = before && RunCount("connect") = 1, NewDone(n))
    Check("python loop: connected", HasText(win, "Claude Desktop: connected.") && HasText(win, "Claude Desktop: Connected`n"), Texts(win))
    NoErrors("python loop")
    Shut()
} else
    Check("python loop: dialog opened", false)
try DirDelete(fx "\venv", true)

; --- 2b. set up -------------------------------------------------
try FileDelete(runsF)
Reply("status", StatusJson(true, "connected", "connected"))
win := Open(A_AhkPath)
if win {
    Check("set up: the status check ran once on open", RunCount("status") = 1)
    Check("status: Ready", HasText(win, "VoiceKit server: Ready"), Texts(win))
    Check("status: both connected", HasText(win, "Claude Desktop: Connected`n") && HasText(win, "Claude Code: Connected`n"), Texts(win))
    Check("status: all set, then Test Connection", HasText(win, "All set") && HasText(win, "Click Test Connection"), Texts(win))

    ; Connect with restart_desktop; the status afterwards shows the new words.
    Reply("connect", '{"desktop": "replaced", "code": "already", "restart_desktop": true, "messages": ["Claude Desktop now uses this copy."]}')
    Reply("status", StatusJson(true, "other_copy", "not_installed"))
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["connect", "status"], n)
    Check("connect: done, then a status check", ok && RunCount("connect") = 1 && RunCount("setup") = 0, NewDone(n))
    Check("connect: per app", HasText(win, "another copy of VoiceKit before") && HasText(win, "Claude Code: was already connected"), Texts(win))
    Check("connect: restart sentence", HasText(win, "Quit Claude Desktop from its tray icon") && HasText(win, "closing the window is not enough"))
    Check("status: other copy", HasText(win, "Claude Desktop: Connected to another copy of VoiceKit"))
    Check("status: other copy -> Connect", HasText(win, "Click Connect to connect Claude Desktop to this copy of VoiceKit."), Texts(win))
    Check("status: not installed", HasText(win, "Claude Code: Not installed"))

    ; A failed connect says so and carries connect_claude.py's messages.
    Reply("connect", '{"desktop": "failed", "code": "absent", "restart_desktop": false, "messages": ["The Claude Desktop config is locked."]}', 1)
    Reply("status", StatusJson(true, "not_connected", "not_connected"))
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["connect", "status"], n)
    Check("connect failed: reported", ok && HasText(win, "couldn't be changed") && HasText(win, "config is locked") && !HasText(win, "tray icon"), Texts(win))
    Check("status: not connected", HasText(win, "Claude Desktop: Not connected") && HasText(win, "Claude Code: Not connected"))

    ; A long answer scrolls instead of being cut off.
    longMsg := "Claude Code couldn't be changed: claude mcp add --scope user voicekit -- " '\"C:\\Zebra Holdings\\VoiceKit\\mcp\\.venv\\Scripts\\python.exe\" \"C:\\Zebra Holdings\\VoiceKit\\mcp\\server.py\"'
    loop 4
        longMsg .= " failed with: error: a server named voicekit already exists in the user configuration, remove it first."
    Reply("connect", '{"desktop": "failed", "code": "failed", "restart_desktop": false, "messages": ["' longMsg '"]}', 1)
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["connect", "status"], n)
    b := AreaFit(win, "result", "Edit4")
    Check("a long result scrolls (it is all there)", ok && IsObject(b) && b.lines > b.visible && b.scroll = 1 && HasText(win, "remove it first.  Fix that, then click Connect again."), BoxText(b))

    ; Disconnect asks first; No changes nothing.
    n := DoneCount()
    Press(win, "Disconnect")
    box := WinWait("ahk_class #32770 ahk_pid " tpid, , 5)
    Check("disconnect: asks first", box && InStr(WinGetText("ahk_id " box), "Disconnect VoiceKit"))
    if box
        PostMessage(0x111, 7, 0, , "ahk_id " box)        ; IDNO
    Check("disconnect No: nothing run", WaitDone("remove cancelled", n) && RunCount("remove") = 0 && HasText(win, "Nothing changed"))
    Reply("remove", '{"desktop": "removed", "code": "other_copy", "messages": []}')
    n := DoneCount()
    Press(win, "Disconnect")
    box := WinWait("ahk_class #32770 ahk_pid " tpid, , 5)
    if box
        PostMessage(0x111, 6, 0, , "ahk_id " box)        ; IDYES
    ok := WaitSeq(["remove", "status"], n)
    Check("disconnect Yes: removed, reported per app", ok && RunCount("remove") = 1 && HasText(win, "Claude Desktop: disconnected") && HasText(win, "left alone"), Texts(win))
    b := AreaFit(win, "result", "Edit4")
    Check("a fixed result fits without scrolling", IsObject(b) && b.lines <= b.visible && b.scroll = 0, BoxText(b))

    ; Test Connection: ok, failing, no JSON at all.
    Reply("check", '{"ok": true, "tools": 41, "seconds": 1.2, "error": ""}')
    Check("test ok: answers", Act(win, "Test Connection", "check"))
    Check("test ok: Working - 41 tools ready", HasText(win, "41 tools ready") && HasText(win, "Working"), Texts(win))
    Reply("check", '{"ok": false, "tools": 0, "seconds": 30.0, "error": "The server didn' "'" 't answer within 30 s"}', 1)
    Check("test failing: answers", Act(win, "Test Connection", "check"))
    Check("test failing: the error, then what to do", HasText(win, "The test didn't pass: The server didn't answer within 30 s.") && HasText(win, "Click Connect to repair the server"), Texts(win))
    Reply("check", "", 3, "ModuleNotFoundError: No module named 'fastmcp'")
    Check("test no JSON: answers", Act(win, "Test Connection", "check"))
    Check("test no JSON: code, first error line, try again", HasText(win, "(code 3): ModuleNotFoundError") && HasText(win, "Click Test Connection to try again."), Texts(win))
    ; After a failed test, Connect repairs the server (runs the setup)
    ; although its files look ready - what the failed test told the user.
    WriteFile(fx "\setup-code.txt", "0")
    n := DoneCount(), beforeS := RunCount("setup")
    ok := Press(win, "Connect") && WaitSeq(["setup 0", "status"], n)
    Check("after a failed test: Connect runs the setup", ok && RunCount("setup") = beforeS + 1, NewDone(n))

    ; A click while a step runs is kept and runs when it has finished.
    Reply("check", '{"ok": true, "tools": 9, "seconds": 1.0, "error": ""}')
    Reply("connect", '{"desktop": "already", "code": "absent", "restart_desktop": false, "messages": []}')
    WriteFile(fx "\delay-check.txt", "1500")
    n := DoneCount()
    beforeC := RunCount("connect"), beforeK := RunCount("check")
    Press(win, "Test Connection")
    WaitUntil(() => RunCount("check") = beforeK + 1, 5000)
    Press(win, "Connect")
    Check("busy: the click is kept, and the dialog says so", WaitText(win, "Connecting next", 3000), Texts(win))
    ok := WaitSeq(["queued connect", "check", "connect", "status"], n)
    Check("busy: the test finished, then the kept click ran", ok && RunCount("check") = beforeK + 1 && RunCount("connect") = beforeC + 1 && RunCount("setup") = beforeS + 1, NewDone(n))
    Check("busy: the kept click's result is shown", HasText(win, "Claude Desktop: was already connected."), Texts(win))
    NoQueuedText(win, "busy")

    ; Two clicks while it runs: the latest wins, the other never runs.
    n := DoneCount()
    beforeC := RunCount("connect"), beforeK := RunCount("check"), beforeR := RunCount("remove")
    Press(win, "Test Connection")
    WaitUntil(() => RunCount("check") = beforeK + 1, 5000)
    Press(win, "Disconnect")
    WaitDone("queued remove", n, 3000)
    Press(win, "Connect")
    ok := WaitSeq(["queued remove", "queued connect", "check", "connect", "status"], n)
    Check("busy: the latest click wins", ok && RunCount("connect") = beforeC + 1 && RunCount("remove") = beforeR, NewDone(n))
    Check("busy: no question for the dropped Disconnect", !WinExist("ahk_class #32770 ahk_pid " tpid))
    NoQueuedText(win, "latest wins")
    try FileDelete(fx "\delay-check.txt")

    NoErrors("set up")
    Shut()
} else
    Check("set up: dialog opened", false)

; --- 2b2. a click while the opening status check runs ----------------
try FileDelete(runsF)
Reply("status", StatusJson(true, "not_connected", "not_installed"))
Reply("connect", '{"desktop": "connected", "code": "absent", "restart_desktop": false, "messages": []}')
WriteFile(fx "\delay-status.txt", "1500")
win := Open(A_AhkPath, , false)
if win {
    WaitUntil(() => RunCount("status") = 1, 5000)
    Press(win, "Connect")
    Check("opening: a Connect during the status check is kept", WaitText(win, "Connecting next", 3000), Texts(win))
    try FileDelete(fx "\delay-status.txt")
    ok := WaitSeq(["queued connect", "status", "connect", "status"], 0)
    Check("opening: it ran once the status was in", ok && RunCount("connect") = 1 && RunCount("setup") = 0, NewDone(0))
    NoQueuedText(win, "opening")
    NoErrors("opening")
    Shut()
} else
    Check("opening: dialog opened", false)
try FileDelete(fx "\delay-status.txt")

; --- 2c. a server that isn't ready ----------------------------------
try FileDelete(runsF)
Reply("status", StatusJson(false, "not_connected", "not_connected", true, "fastmcp is not installed in the environment."))
win := Open(A_AhkPath)
if win {
    Check("not ready: says so + the problem + Connect", HasText(win, "VoiceKit server: Not ready") && HasText(win, "fastmcp is not installed") && HasText(win, "Click Connect to repair it"), Texts(win))
    ; Set up meanwhile (by another window): Connect looks again and connects.
    Reply("status", StatusJson(true, "not_connected", "not_connected", true))
    Reply("connect", '{"desktop": "connected", "code": "connected", "restart_desktop": false, "messages": []}')
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["status", "connect", "status"], n)
    Check("not ready: Connect looks again first, then connects without a setup", ok && RunCount("setup") = 0 && RunCount("connect") = 1, NewDone(n))
    Reply("status", StatusJson(false, "not_connected", "not_connected", true, "fastmcp is not installed in the environment."))
    n := DoneCount()
    Press(win, "Close")
    TargetState("dialog", "closed", 3000)
    Shut()
    win := Open(A_AhkPath)
}
if win {
    WriteFile(fx "\setup-code.txt", "12")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["status", "setup 12", "status"], n)
    Check("not ready: Connect ran the setup, not --connect", ok && RunCount("setup") = 1 && RunCount("connect") = 1, NewDone(n))
    Check("setup 12 with Claude Desktop open: quit it first, Open Log", HasText(win, "Claude Desktop is open: quit it") && BtnVisible(win, "Open Log"), Texts(win))
    b := AreaFit(win, "result", "Edit4")
    Check("setup 12: the whole sentence fits", IsObject(b) && b.lines <= b.visible && b.scroll = 0, BoxText(b))
    ; With the cause the setup wrote in its log: that cause, not a guess.
    WriteFile(fx "\mcp-setup.log", "pip output`r`nLikely cause: python - Python 3.15 AMD64 has no ready-made packages for the server yet. "
        . "Install Python 3.12 (winget install Python.Python.3.12, or https://www.python.org/downloads/windows/), then try again.`r`n")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["setup 12", "status"], n)
    Check("setup 12: the log's cause is shown", ok && HasText(win, "Python 3.15 AMD64 has no ready-made packages") && HasText(win, "then click Connect again.")
        && !HasText(win, "internet connection may be down") && BtnVisible(win, "Open Log"), Texts(win))
    try FileDelete(fx "\mcp-setup.log")

    ; 15: set up, connecting failed -> the per-app reason from --connect.
    WriteFile(fx "\setup-code.txt", "15")
    Reply("connect", '{"desktop": "failed", "code": "absent", "restart_desktop": false, "messages": ["Claude Desktop' "'" 's config file isn' "'" 't valid JSON - left it untouched."]}', 1)
    before := RunCount("connect")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["status", "setup 15", "status"], n)
    Check("setup 15: --connect --json asked why", ok && RunCount("connect") = before + 1, NewDone(n))
    Check("setup 15: connecting failed, with the reason", HasText(win, "connecting to Claude didn't work") && HasText(win, "isn't valid JSON") && HasText(win, "couldn't be changed"), Texts(win))
    Check("setup 15: never 'install Claude Desktop'", !HasText(win, "claude.ai/download") && !HasText(win, "neither Claude Desktop"), Texts(win))
    Check("setup 15: Open Log", BtnVisible(win, "Open Log") && HasText(win, "click Open Log"))

    WriteFile(fx "\setup-code.txt", "16")
    n := DoneCount()
    ok := Press(win, "Connect") && WaitSeq(["status", "setup 16", "status"], n)
    Check("setup 16: already running, give it a minute", ok && HasText(win, "Setup is already running " EM " give it a minute"), Texts(win))
    NoErrors("not ready")
    Shut()
} else
    Check("not ready: dialog opened", false)

; --- 2d. settings ------------------------------------------------
ini := fx "\cfg\settings.ini"
DirCreate(fx "\cfg")
IniWrite("openrouter/auto", ini, "AI", "Model")
IniWrite("strict", ini, "Privacy", "Mode")
IniWrite("C:\Zebra Holdings", ini, "Privacy", "MaskRoots")
IniWrite("80", ini, "MCP", "MaxWaitSeconds")
IniWrite("yes", ini, "Other", "Keep")
iniText() {
    global ini
    try return FileRead(ini)
    return ""
}
before := iniText()
win := Open(noPy, ini)
if win {
    Check("settings: mode read", ControlGetChoice("ComboBox1", "ahk_id " win) == "Yes, and ID numbers too")
    Check("settings: folders read", ControlGetText("Edit2", "ahk_id " win) == "C:\Zebra Holdings")
    Check("settings: wait read", ControlGetText("Edit3", "ahk_id " win) == "80")
    Check("settings: unchanged save", Act(win, "Save Settings", "save") && HasText(win, "Nothing to save") && iniText() == before)
    for bad in ["300", "4", ""] {
        ControlSetText(bad, "Edit3", "ahk_id " win)
        Check("settings: wait '" bad "' refused", Act(win, "Save Settings", "save refused")
            && (HasText(win, "from 5 to 230") || HasText(win, "whole number")) && iniText() == before, Texts(win))
    }
    ControlSetText("80", "Edit3", "ahk_id " win)
    ControlSetText("C:\Zebra Holdings;Clients\Smith", "Edit2", "ahk_id " win)
    Check("settings: relative folder refused", Act(win, "Save Settings", "save refused") && HasText(win, "isn't a full folder path") && iniText() == before)
    ControlSetText("C:\Zebra Holdings", "Edit2", "ahk_id " win)
    ControlChooseIndex(3, "ComboBox1", "ahk_id " win)
    ControlSetText("120", "Edit3", "ahk_id " win)
    Check("settings: saved", Act(win, "Save Settings", "save") && HasText(win, "Saved") && HasText(win, "from its next request"), Texts(win))
    Check("settings: a changed wait says when Claude's tool list shows it", HasText(win, "after Claude reconnects"), Texts(win))
    Check("settings: Mode = off", IniRead(ini, "Privacy", "Mode", "") == "off")
    Check("settings: MaxWaitSeconds = 120", IniRead(ini, "MCP", "MaxWaitSeconds", "") == "120")
    Check("settings: MaskRoots kept", IniRead(ini, "Privacy", "MaskRoots", "") == "C:\Zebra Holdings")
    Check("settings: other sections untouched", IniRead(ini, "AI", "Model", "") == "openrouter/auto" && IniRead(ini, "Other", "Keep", "") == "yes")
    Check("settings: a second save has nothing to do", Act(win, "Save Settings", "save") && HasText(win, "Nothing to save"))
    ControlSetText(' C:\Zebra Holdings `; "D:\Clients" ', "Edit2", "ahk_id " win)
    Check("settings: folders saved tidy", Act(win, "Save Settings", "save") && IniRead(ini, "Privacy", "MaskRoots", "") == "C:\Zebra Holdings;D:\Clients"
        && ControlGetText("Edit2", "ahk_id " win) == "C:\Zebra Holdings;D:\Clients" && !HasText(win, "after Claude reconnects"), Texts(win))
    NoErrors("settings")
    Shut()
} else
    Check("settings: dialog opened", false)

; A folder list the server reads (a variable, '/', a bare drive) never
; blocks saving another setting, and is written back as it was.
IniWrite("%USERPROFILE%\Clients;D:/Zebra Holdings;E:", ini, "Privacy", "MaskRoots")
win := Open(noPy, ini)
if win {
    ControlSetText("90", "Edit3", "ahk_id " win)
    Check("settings: a hand-edited folder list doesn't block a save", Act(win, "Save Settings", "save") && HasText(win, "Saved")
        && IniRead(ini, "MCP", "MaxWaitSeconds", "") == "90" && IniRead(ini, "Privacy", "MaskRoots", "") == "%USERPROFILE%\Clients;D:/Zebra Holdings;E:", Texts(win))
    Shut()
} else
    Check("settings (hand-edited): dialog opened", false)

; No file at all: defaults shown, nothing written until something changes,
; then only that key.
ini2 := fx "\cfg2\settings.ini"
win := Open(noPy, ini2)
if win {
    Check("defaults: mode", ControlGetChoice("ComboBox1", "ahk_id " win) == "Yes (recommended)")
    Check("defaults: folders empty, wait 50", ControlGetText("Edit2", "ahk_id " win) == "" && ControlGetText("Edit3", "ahk_id " win) == "50")
    Check("defaults: unchanged save writes no file", Act(win, "Save Settings", "save") && !FileExist(ini2))
    ControlSetText("90", "Edit3", "ahk_id " win)
    Check("defaults: only the changed key written", Act(win, "Save Settings", "save") && IniRead(ini2, "MCP", "MaxWaitSeconds", "") == "90"
        && IniRead(ini2, "Privacy", "Mode", "<none>") == "<none>" && IniRead(ini2, "Privacy", "MaskRoots", "<none>") == "<none>")
    Shut()
} else
    Check("defaults: dialog opened", false)

; --- 2f. a settings.ini saved as UTF-8 with a BOM --------------------
ini3 := fx "\cfg3\settings.ini"
DirCreate(fx "\cfg3")
WriteBytes(ini3, iniBody, "UTF-8")
win := Open(noPy, ini3)
if win {
    Check("BOM ini: converted when the dialog opened", InStr(NewDone(0), "ini converted") && Bytes(ini3) = "FFFE5B00", NewDone(0))
    Check("BOM ini: its Mode is read (not the default)", ControlGetChoice("ComboBox1", "ahk_id " win) == "No")
    Check("BOM ini: its folders are read", ControlGetText("Edit2", "ahk_id " win) == "C:\Zebra Holdings")
    ControlChooseIndex(2, "ComboBox1", "ahk_id " win)
    Check("BOM ini: saved", Act(win, "Save Settings", "save") && HasText(win, "Saved"), Texts(win))
    txt := FileRead(ini3, "UTF-16")
    Check("BOM ini: updated in place, no second [Privacy]", txt == StrReplace(iniBody, "Mode=off", "Mode=strict"), StrReplace(txt, "`r`n", " / "))
    Check("BOM ini: the [AI] key survived byte for byte", InStr(txt, "`r`nKey=AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAAx9yQ+3Zk0Uq1hD8lNnB2fQ==`r`n"))
    NoErrors("BOM ini")
    Shut()
    ; The server's own reader sees what the dialog wrote.
    py := A_ScriptDir "\..\mcp\.venv\Scripts\python.exe"
    if FileExist(py) {
        outF := fx "\pyread.txt"
        code := "import sys; sys.path.insert(0, sys.argv[1]); import privacy; s = privacy.read_ini(sys.argv[2])[0]; "
            . "print(s.get('privacy', {}).get('mode', '') + '|' + s.get('privacy', {}).get('maskroots', '') + '|' + s.get('ai', {}).get('key', ''))"
        rc := RunWait('"' ComSpecPath() '" /c ""' py '" -I -c "' code '" "' A_ScriptDir '\..\mcp" "' ini3 '" > "' outF '" 2>&1"', , "Hide")
        got := ""
        try got := Trim(FileRead(outF, "UTF-8"), " `r`n")
        if (rc = 0)
            Check("BOM ini: the server reads the saved settings", got == "strict|C:\Zebra Holdings|AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAAx9yQ+3Zk0Uq1hD8lNnB2fQ==", got)
        else
            Say("SKIP  the server's reader couldn't be loaded (exit " rc ")   [" SubStr(StrReplace(got, "`n", " "), 1, 200) "]")
    } else
        Say("SKIP  no mcp\.venv: the server's reader wasn't run")
} else
    Check("BOM ini: dialog opened", false)

; --- 2f2. a settings.ini that sets a privacy setting twice -------------
; The dialog shows the setting the server uses (strict), says it tidied
; the file, and choosing No then really turns masking off.
ini4 := fx "\cfg4\settings.ini"
DirCreate(fx "\cfg4")
WriteBytes(ini4, twice, "UTF-16")
win := Open(noPy, ini4)
if win {
    Check("twice ini: folded when the dialog opened", InStr(NewDone(0), "ini folded"), NewDone(0))
    Check("twice ini: the setting in force is shown", ControlGetChoice("ComboBox1", "ahk_id " win) == "Yes, and ID numbers too"
        && ControlGetText("Edit2", "ahk_id " win) == "C:\Zebra Holdings;D:\Smith" && ControlGetText("Edit3", "ahk_id " win) == "80")
    Check("twice ini: the dialog says so", WaitText(win, "more than once"), Texts(win))
    ControlChooseIndex(3, "ComboBox1", "ahk_id " win)
    Check("twice ini: No saved", Act(win, "Save Settings", "save") && HasText(win, "Saved"), Texts(win))
    txt := FileRead(ini4, "UTF-16")
    Check("twice ini: one [Privacy], Mode=off, the [AI] key intact", txt == StrReplace(want, "Mode=strict", "Mode=off"), StrReplace(txt, "`r`n", " / "))
    NoErrors("twice ini")
    Shut()
} else
    Check("twice ini: dialog opened", false)

; --- 2g. the dialog closed while a program runs -----------------------
try FileDelete(runsF)
Reply("status", StatusJson(true, "connected", "connected"))
Reply("check", '{"ok": true, "tools": 3, "seconds": 1.0, "error": ""}')
WriteFile(fx "\delay-check.txt", "2500")
win := Open(A_AhkPath)
if win {
    n := DoneCount()
    Press(win, "Test Connection")
    WaitUntil(() => RunCount("check") = 1, 5000)
    PostMessage(0x10, 0, 0, , "ahk_id " win)              ; WM_CLOSE
    Check("closed mid-run: the dialog is gone", TargetState("dialog", "closed", 3000) = "closed")
    Check("closed mid-run: the program still finishes", WaitDone("check", n, 15000), NewDone(n))
    NoErrors("closed mid-run")
    left := 0
    Loop Files A_Temp "\vk-connect-" tpid "-*"
        left += 1
    Check("closed mid-run: its temp files are gone", left = 0, left " left")
    Shut()
} else
    Check("closed mid-run: dialog opened", false)

Cleanup()
TestEnd()
