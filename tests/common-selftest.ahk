#Requires AutoHotkey v2.0
#SingleInstance Off
; Self-test for the GUI-side helpers New Automation, the home window and
; Workflow Studio share (lib\_Common.ahk + lib\Theme.ahk): the snippet parser,
; validator and check-and-restore write; AhkStrLit and the write-then-load-
; check helpers; the companion-hotkey replace (an old key must survive a
; replacement that won't load); module unwiring and delete; the tool lists;
; the workflow-stub marker; the snippet codec (SnipEncode/SnipDecode), the
; JSON parser, the bridge-key allocator, the naming helpers, the workflow
; and macro deletes; the per-user file seed + shipped-line merge
; (SeedUserFiles); the editable tools' Start Menu entries, made once
; (ToolShortcutsOnce); and ThemeShowModal's dialog-lifetime contract.
;
; Every file lives in a %TEMP% sandbox standing in for the VoiceKit root —
; never the real hotkeys\, bridge-map.txt or Start Menu: VoiceMacrosDir()
; is pointed at a sandbox folder before anything runs (and checked), so the
; shortcut helpers create and delete .lnk files there, never in the user's
; real "Voice Macros" folder. Nothing here reloads the master: no delete
; below retires a companion hotkey, the one thing that would trigger it
; (the one delete that has a companion -- a tool's -- must keep it).
; The dialog checks drive two throwaway windows of this script's own.
; Writes PASS/FAIL to common-selftest.result, ending ALL PASSED / N FAILURE(S).
#Include "%A_ScriptDir%\..\lib\_Common.ahk"
#Include "%A_ScriptDir%\..\lib\Theme.ahk"
#Include "%A_ScriptDir%\..\lib\Json.ahk"

#Include "%A_ScriptDir%\_harness.ahk"
TestBegin("common-selftest")

Put(path, text) {
    try FileDelete(path)
    FileAppend(text, path, "UTF-8")
}
Has(path, needle) => FileExist(path) && InStr(FileRead(path, "UTF-8"), needle, true) > 0
Count(path, needle) {
    n := 0
    if FileExist(path)
        Loop Parse FileRead(path, "UTF-8"), "`n", "`r"
            if InStr(A_LoopField, needle)
                n += 1
    return n
}

box := A_Temp "\vk-common-selftest"
try DirDelete(box, true)
DirCreate(box "\hotkeys\bodies")
DirCreate(box "\logs\module-backups")
DirCreate(box "\macros")
DirCreate(sm := box "\startmenu")
; Before ANY helper runs: every shortcut the helpers touch now lives here.
; If the redirect ever stops working, stop -- the deletes below would
; otherwise reach the real Start Menu.
if (VoiceMacrosDir(sm) != sm || VoiceMacrosDir() != sm) {
    Check("VoiceMacrosDir can be pointed at a sandbox", false, VoiceMacrosDir())
    TestEnd()
}

; ---------- 1. the snippet line parser -----------------------------------
s := SnippetParseLine(":*:/sig::Best``nMe")
Check("parses opts / abbrev / on-disk text", IsObject(s) && s.opts = "*" && s.abbrev = "/sig"
    && s.text = "Best``nMe", IsObject(s) ? s.opts "|" s.abbrev "|" s.text : "no match")
s := SnippetParseLine("::btw::by the way")
Check("an options-less hotstring parses too", IsObject(s) && s.opts = "" && s.abbrev = "btw")
Check("a comment line is not a snippet", SnippetParseLine("; :*:/x::y") = "")
s := SnippetParseLine(":*:/date:: {")
Check("a code-block snippet's text is its brace", IsObject(s) && Trim(s.text) = "{")

; ---------- 2. the snippet rules ------------------------------------------
Check("empty abbreviation refused", SnippetValidate("", "x") != "")
Check("colon refused", SnippetValidate("a:b", "x") != "")
Check("backtick refused (Invalid hotkey otherwise)", SnippetValidate("ab``", "x") != "")
Check("blank text refused", SnippetValidate("/x", " `r`n ") != "")
Check("lone brace refused", SnippetValidate("/x", " { ") != "")
Check("a normal snippet passes", SnippetValidate("/x", "hello `; world") = "")

; ---------- 3. snippet file edits, load-checked with a byte-exact restore -
snip := box "\hotkeys\Snippets.ahk"
Put(snip, "#Requires AutoHotkey v2.0`n; my snippets`n:*:/one::First`n::two::Second`n")
Check("SnippetExists is caseless", SnippetExists(snip, "/ONE") && SnippetExists(snip, "TWO"))
Check("SnippetExists misses what isn't there", !SnippetExists(snip, "/nope"))
ok := SnippetFileChange(snip, () => ReplaceSnippetLine(snip, "/one", "/uno", "Primero"), &err)
Check("a good edit stands", ok && err = "", err)
Check("...rewritten in place, options and comment kept", Has(snip, ":*:/uno::Primero")
    && !Has(snip, "/one") && Has(snip, "::two::Second") && Has(snip, "; my snippets"))
before := FileRead(snip, "RAW")
beforeText := FileRead(snip, "UTF-8")
ok := SnippetFileChange(snip, () => (FileAppend("`n:*:ab``::hello", snip, "UTF-8"), true), &err)
after := FileRead(snip, "RAW")
Check("a change that breaks the file is refused", !ok && err != "", SubStr(err, 1, 80))
Check("...and the file is put back byte for byte", after.Size = before.Size
    && FileRead(snip, "UTF-8") == beforeText, before.Size " -> " after.Size)
Check("...so it still loads", AhkValidate(snip).ok)
ok := SnippetFileChange(snip, () => RemoveSnippetLine(snip, "/missing"), &err)
Check("nothing to change reports not-found, not an error", !ok && err = "")
Check("RemoveSnippetLine matches caselessly", RemoveSnippetLine(snip, "TWO") && !Has(snip, "::two::"))

; ---------- 4. AhkStrLit + write-then-load-check --------------------------
Check("AhkStrLit escapes a space-semicolon", AhkStrLit("a `;b") = '"a ``;b"', AhkStrLit("a `;b"))
Check("AhkStrLit escapes quote, backtick, newline", AhkStrLit('say "hi" ``x' "`r`n" "y")
    = '"say ``"hi``" ````x``ny"', AhkStrLit('say "hi" ``x' "`r`ny"))
typed := HotkeyInProcessContent("Typed Probe", "Q", "SendText(" AhkStrLit("SELECT 1 `; SELECT 2") ")",
    "Types the saved text")
ok := HotkeyWriteChecked(box, "hotkeys\TypedProbe.ahk", typed, &err)
Check("a no-code module typing a space-semicolon now loads", ok, err)
ok := AhkWriteChecked(box "\macros\Broken.ahk", "#Requires AutoHotkey v2.0`nx := `"never closed`n", &err)
Check("a file that won't load is refused", !ok && InStr(err, "load check"), SubStr(err, 1, 80))
Check("...and deleted again", !FileExist(box "\macros\Broken.ahk"))

; ---------- 5. companion hotkeys: create, replace, and a failed replace ---
root := box
Put(root "\hotkeys\_index.ahk", "#Requires AutoHotkey v2.0`n")
Put(root "\bridge-map.txt", "; bridge map`n")
comp := HotkeyCompanionFile(root, "Demo")
Check("companion created", HotkeyCompanionCreate(root, "Demo", "open demo", "Q") = ""
    && HotkeyCompanionKey(root, "Demo") = "Q" && Has(comp, "^!+Q::"))
err := HotkeyCompanionCreate(root, "Demo", "open demo", '"')   ; a quote breaks the literals: can't load
Check("a replacement that won't load is refused", err != "", SubStr(err, 1, 60))
Check("...and the OLD key is untouched (module, map, index)", HotkeyCompanionKey(root, "Demo") = "Q"
    && Has(comp, "^!+Q::") && Count(root "\hotkeys\_index.ahk", "Demo.hotkey.ahk") = 1)
Check("a good replacement swaps the key", HotkeyCompanionCreate(root, "Demo", "open demo", "W") = ""
    && HotkeyCompanionKey(root, "Demo") = "W" && Has(comp, "^!+W::"))
Check("...leaving one map line and one index line", Count(root "\bridge-map.txt", "Demo.hotkey.ahk") = 1
    && Count(root "\hotkeys\_index.ahk", "Demo.hotkey.ahk") = 1)
Check("remove retires it", HotkeyCompanionRemove(root, "Demo") && !FileExist(comp)
    && !Count(root "\bridge-map.txt", "Demo.hotkey") && !Count(root "\hotkeys\_index.ahk", "Demo.hotkey"))
Check("removing again is a no-op", !HotkeyCompanionRemove(root, "Demo"))

; ---------- 6. deleting a hotkey module takes everything with it ----------
Put(root "\hotkeys\Mod.ahk", "modProbe := 1`n")
Put(root "\hotkeys\ModExtra.ahk", "modExtra := 1`n")
Put(HotkeyBodyFile(root, "Mod"), "x := 1`n")
Put(ModuleBackupFile(root, "Mod"), "old := 1`n")
DirCreate(ModuleBackupDir(root, "Mod"))
Put(ModuleBackupDir(root, "Mod") "\20261223-101500-123_0123456789ab.ahk", "older := 1`n")
Put(HotkeyDraftFile(root, "Mod"), "draft := 1`n")
Put(BodyLastRunFile("Mod", root), "20261223101500|20261223100000|press")
Put(root "\logs\module-backups\ModExtra.prev.ahk", "keep := 1`n")     ; a sibling's: must stay
BodyStatus("Mod", "3 / 766", root)
Put(BodyStopFile("Mod", root), "")
BridgeRegisterModule(root, "K", "mod", "hotkeys\Mod.ahk")
BridgeRegisterModule(root, "L", "mod extra", "hotkeys\ModExtra.ahk")
Check("the version folder, draft and last-run names", ModuleBackupDir(root, "Mod") = root "\logs\module-backups\Mod"
    && MacroBackupDir(root, "Mod") = root "\logs\macro-backups\Mod"
    && HotkeyDraftFile(root, "Mod") = root "\hotkeys\bodies\Mod.draft.ahk"
    && BodyLastRunFile("M o/d!", root) = root "\logs\body-lastrun-Mod.txt", BodyLastRunFile("M o/d!", root))
Check("DeleteHotkeyModuleArtifacts reports it deleted", DeleteHotkeyModuleArtifacts(root, "mod"))
Check("...the module, body, backup, status and stop flag are gone", !FileExist(root "\hotkeys\Mod.ahk")
    && !FileExist(HotkeyBodyFile(root, "Mod")) && !FileExist(ModuleBackupFile(root, "Mod"))
    && !IsObject(BodyStatusRead("Mod", root)) && !FileExist(BodyStopFile("Mod", root)))
Check("...and so are its version folder, draft body and last-run file", !DirExist(ModuleBackupDir(root, "Mod"))
    && !FileExist(HotkeyDraftFile(root, "Mod")) && !FileExist(BodyLastRunFile("Mod", root)))
Check("...while the backups folder and another module's backup stay", DirExist(root "\logs\module-backups")
    && FileExist(root "\logs\module-backups\ModExtra.prev.ahk"))
; An empty base, '..' or a slash must never reach a DirDelete: the first would
; name the whole backups folder, the others a folder outside it.
for b in ["", "..", " . ", "a\b", "a/b"]
    Check("DeleteBackupDir refuses the base [" b "]",
        !DeleteBackupDir(root "\logs\module-backups" (b != "" ? "\" b : ""), b) && DirExist(root "\logs\module-backups"))
Check("...its lines went (caselessly), a longer name's stayed",
    !Count(root "\hotkeys\_index.ahk", "\Mod.ahk") && !Count(root "\bridge-map.txt", "|hotkeys\Mod.ahk|")
    && Count(root "\hotkeys\_index.ahk", "ModExtra.ahk") = 1 && Count(root "\bridge-map.txt", "ModExtra.ahk") = 1)
Check("Snippets.ahk is never deleted as a module", !DeleteHotkeyModuleArtifacts(root, "snippets")
    && FileExist(snip))

; ---------- 7. tool lists, stub marker, entry names -----------------------
Check("builtin tools are caseless", VkBuiltinTools().Has("askai") && VkBuiltinTools().Has("WORKFLOWSTUDIO"))
Check("Split Pages is delete-protected but not a builtin", VkDeleteProtected("splitpages")
    && !VkBuiltinTools().Has("SplitPages") && !VkDeleteProtected("MorningTabs"))
Put(root "\macros\SplitPages.ahk", "; a tool`n")
Check("DeleteMacroArtifacts refuses a protected tool", !DeleteMacroArtifacts(root, "SplitPages", "Split Pages")
    && FileExist(root "\macros\SplitPages.ahk"))
Check("Sort Files is delete-protected (any case) but not a builtin", VkDeleteProtected("sortfiles")
    && VkDeleteProtected("SORTFILES") && !VkBuiltinTools().Has("SortFiles"))
Check("the editable tools are Split Pages and Sort Files", JoinList(VkEditableTools()) == "SplitPages|SortFiles",
    JoinList(VkEditableTools()))
Put(root "\macros\SortFiles.ahk", "; a tool`n")
Check("DeleteMacroArtifacts refuses Sort Files", !DeleteMacroArtifacts(root, "SortFiles", "Sort Files")
    && FileExist(root "\macros\SortFiles.ahk"))
Put(root "\macros\Stub.ahk", ";  Generated by Workflow Studio — don't edit steps here.`n")
Put(root "\macros\Mentions.ahk", "; opens Workflow Studio for you`n")
Check("a generated stub is recognized", IsWorkflowStub(root "\macros\Stub.ahk"))
Check("merely mentioning the Studio is not a stub", !IsWorkflowStub(root "\macros\Mentions.ahk"))
Check("a missing file is not a stub", !IsWorkflowStub(root "\macros\Nope.ahk"))
Check("the home window's entry is 'Voice Kit'", VoiceShortcutName("VoiceKitHome") = "Voice Kit"
    && VoiceShortcutName("MorningTabs") = "Morning Tabs")

; ---------- 8. the snippet codec: SnipEncode / SnipDecode ------------------
; SnipEncode puts any text on ONE line of Snippets.ahk; a bad line there
; stops every snippet loading, so the round trip AND the load both matter.
; (Byte parity with voicekit_writer.snip_encode: test_generators_match_ahk.)
CrlfOnly(t) => StrReplace(StrReplace(StrReplace(t, "`r`n", "`n"), "`r", "`n"), "`n", "`r`n")
nasty := ["a;b", "``", "line1`r`nline2`rline3`nline4", "tab`there `; semi", " `; comment-like",
    "caf" Chr(0xE9) " " Chr(0x2014) " " Chr(0x2713), "``n stays literal", "trailing``",
    "```;", "say `"hi`" {Enter}", "100% | done"]
snipLines := "#Requires AutoHotkey v2.0`n"
oneLine := true, noBareSemi := true, roundTrip := true, rtDetail := ""
for t in nasty {
    enc := SnipEncode(t)
    if InStr(enc, "`n") || InStr(enc, "`r")
        oneLine := false
    if RegExMatch(enc, "(?<!``);")
        noBareSemi := false
    if !(SnipDecode(enc) == CrlfOnly(t))
        roundTrip := false, rtDetail .= "[" t "] -> [" enc "] -> [" SnipDecode(enc) "] "
    snipLines .= ":*:/zz" A_Index "::" enc "`n"
}
Check("SnipEncode keeps every text on one line", oneLine)
Check("...with every semicolon escaped", noBareSemi)
Check("SnipDecode(SnipEncode(t)) gives t back (newlines as CRLF)", roundTrip, rtDetail)
Put(box "\hotkeys\SnipCodec.ahk", snipLines)
v := AhkValidate(box "\hotkeys\SnipCodec.ahk")
Check("...and a Snippets file of every encoded line loads", v.ok, SubStr(v.text, 1, 120))
Check("SnipDecode reads a hand-written ``t as a tab", SnipDecode("a``tb") == "a`tb")
Check("SnipDecode drops a stray ``r", SnipDecode("a``rb") == "ab")
Check("SnipDecode reads an unknown escape as its character", SnipDecode("``x``;``{") == "x;{")
Check("SnipDecode keeps a lone trailing backtick", SnipDecode("ab``") == "ab``")
Check("empty text encodes and decodes to empty", SnipEncode("") == "" && SnipDecode("") == "")

; ---------- 9. JsonParse / JsonEscape -------------------------------------
; The parser behind every AI reply and New Automation's AI draft: strict on
; purpose, so the malformed cases must THROW rather than half-parse.
JsonThrows(s) {
    try JsonParse(s)
    catch
        return true
    return false
}
j := ""
try j := JsonParse('{"a": [1, -2.5, 3e2, true, false, null], "b": {"c": "d"}, "": "empty key"}')
Check("a nested document parses into Map / Array", Type(j) = "Map" && Type(j["a"]) = "Array"
    && Type(j["b"]) = "Map", Type(j))
if (Type(j) = "Map") {
    a := j["a"]
    Check("numbers: int, negative float, exponent", a[1] = 1 && a[2] = -2.5 && a[3] = 300,
        a[1] " " a[2] " " a[3])
    Check("true / false / null -> 1 / 0 / empty", a[4] == 1 && a[5] == 0 && a[6] == "")
    Check("a nested object's value", j["b"]["c"] == "d")
    Check("an empty key is a key", j.Has("") && j[""] == "empty key")
}
k := JsonParse('{"K": 1, "k": 2}')
Check("keys are case-sensitive, like JSON", k.Count = 2 && k["K"] = 1 && k["k"] = 2)
Check("string escapes decode", JsonParse('"q\"b\\s\/n\nt\tué"')
    == 'q"b\s/n' "`n" "t`t" "u" Chr(0xE9))
Check("a \uXXXX escape decodes", JsonParse('"café A"') == "caf" Chr(0xE9) " A")
Check("an escaped surrogate pair is one character", JsonParse('"😀"') == Chr(0x1F600))
Check("a literal supplementary character passes through", JsonParse('"😀"') == Chr(0x1F600))
Check("whitespace anywhere between tokens", JsonParse(" `r`n`t[ 1 ,`n 2 ]`n ").Length = 2)
Check("empty containers", JsonParse("{}").Count = 0 && JsonParse("[]").Length = 0
    && Type(JsonParse("[]")) = "Array" && Type(JsonParse("{}")) = "Map")
Check("a top-level scalar", JsonParse('"x"') == "x" && JsonParse("42") = 42 && IsInteger(JsonParse("0")))
bad := ["", "   ", "[1,]", '{"a":1,}', "{a:1}", "{'a':1}", "[1 2]", '"unterminated', "tru", "True",
    "01", "1.", "-", '"bad \x"', '"\u12"', "[1]x", "NaN", '{"a" 1}']
notThrown := ""
for s in bad
    if !JsonThrows(s)
        notThrown .= "[" s "] "
Check("malformed input throws, every time", notThrown = "", "parsed: " notThrown)
raw := 'q"b\s' "`n`r`t`b`f" Chr(1) Chr(0x1F) Chr(0xE9) "/"
Check("JsonEscape round-trips through JsonParse", JsonParse('"' JsonEscape(raw) '"') == raw)
Check("JsonEscape writes control characters as \u escapes", InStr(JsonEscape(Chr(1)), "\u0001"))

; ---------- 10. BridgeFreeKeys: the AHK key allocator ---------------------
; (Rule parity with voicekit_writer._used_bridge_keys: test_used_bridge_keys_match_ahk.)
mapf := box "\free-keys-map.txt"
Put(mapf, "; header: pressing Ctrl+Alt+Shift+G is mentioned, not registered`n"
    . "Ctrl+Alt+Shift+B|bee|hotkeys\B.ahk|2026-01-01`n"
    . "; Ctrl+Alt+Shift+D|parked|hotkeys\D.ahk|2026-01-01`n"
    . "  Ctrl+Alt+Shift+f | padded | hotkeys\F.ahk | 2026-01-01`n"
    . "Ctrl+Alt+Shift+[|bracket|hotkeys\Br.ahk|2026-01-01`n")
free := JoinList(BridgeFreeKeys(mapf), "")
Check("used keys (plain, commented-out, padded + lowercase, punctuation) are skipped, pool order kept",
    free == "AGJKLMOPQSTUVWYZ0123456789];',./-=\", free)
Check("a missing map leaves the whole pool free", JoinList(BridgeFreeKeys(box "\no-such-map.txt"), "")
    == BridgeKeyPool())
Check("the reserved keys are never in the pool", !RegExMatch(BridgeKeyPool(), "[ENRXHIC]"))

; ---------- 11. naming helpers ----------------------------------------------
; (Byte parity with voicekit_writer: test_generators_match_ahk.)
Check("CleanPhrase title-cases", CleanPhrase("meeting notes") == "Meeting Notes"
    && CleanPhrase("MEETING NOTES") == "Meeting Notes")
Check("CleanPhrase: no capital after a digit (StrTitle)", CleanPhrase("open2tabs") == "Open2tabs")
Check("CleanPhrase deletes punctuation, not spaces it", CleanPhrase("meeting-notes!!") == "Meetingnotes")
Check("CleanPhrase collapses and trims whitespace", CleanPhrase("  a   b`t c  ") == "A B C",
    "[" CleanPhrase("  a   b`t c  ") "]")
Check("CleanPhrase trims AFTER stripping (no leading space left)", CleanPhrase("! foo !") == "Foo"
    && CleanPhrase(" `n foo `n ") == "Foo", "[" CleanPhrase("! foo !") "]")
Check("CleanPhrase of nothing is nothing", CleanPhrase("") == "" && CleanPhrase("!!!") == "")
Check("SpaceOut splits camel case and digits", SpaceOut("OpenPublicUserFolder") == "Open Public User Folder"
    && SpaceOut("Plan9Tabs") == "Plan9 Tabs")
Check("SpaceOut leaves capitals-only runs alone", SpaceOut("ABCDef") == "ABCDef")
Check("Abbrev cuts long text only", Abbrev("abcdef", 3) == "abc..." && Abbrev("ab", 3) == "ab")
Check("AhkStrEsc escapes backtick then quote", AhkStrEsc('a"b``c') == 'a``"b````c')
Check("JoinList", JoinList(["a", "b", "c"]) == "a|b|c" && JoinList([], ",") == "")
Check("reserved device names are caught, caselessly", IsReservedName("con") && IsReservedName("COM1")
    && IsReservedName("lpt9") && !IsReservedName("Con1") && !IsReservedName("Notes"))
Check("a companion's parent is recovered from its file", HotkeyCompanionParent(HotkeyCompanionRel("MorningTabs"))
    == "MorningTabs" && HotkeyCompanionParent("hotkeys\MorningTabs.ahk") == "")
Check("the body layout", HotkeyBodyRel("Scrape") == "hotkeys\bodies\Scrape.body.ahk")

; ---------- 12. deleting a workflow takes all its artifacts ----------------
DirCreate(box "\workflows")
DirCreate(box "\logs\loop-journal")
DirCreate(box "\prompts")
stubText := ";  Generated by Workflow Studio — don't edit steps here.`n"
for f in ["workflows\ZzFlow.steps.txt", "workflows\ZzFlow.inputs.csv", "workflows\ZzFlow.results.csv",
        "workflows\ZzFlowLonger.steps.txt", "logs\loop-journal\ZzFlow.20260101010101-1.jnl",
        "logs\loop-journal\ZzFlow.notajournal.jnl", "logs\loop-journal\ZzFlowLonger.20260101010101-1.jnl"]
    Put(root "\" f, "x`n")
Put(root "\macros\ZzFlow.ahk", stubText)
Put(root "\macros\ZzFlowLonger.ahk", stubText)
for f in ["Zz Flow.lnk", "loop Zz Flow.lnk", "Zz Flow Longer.lnk", "loop Zz Flow Longer.lnk"]
    Put(sm "\" f, "x")
DeleteWorkflowArtifacts(root, "ZzFlow", "Zz Flow")
Check("steps, inputs sheet and results overflow are gone", !FileExist(root "\workflows\ZzFlow.steps.txt")
    && !FileExist(root "\workflows\ZzFlow.inputs.csv") && !FileExist(root "\workflows\ZzFlow.results.csv"))
Check("its loop journal is gone, a non-journal file is kept",
    !FileExist(root "\logs\loop-journal\ZzFlow.20260101010101-1.jnl")
    && FileExist(root "\logs\loop-journal\ZzFlow.notajournal.jnl"))
Check("the generated stub and both Start Menu entries are gone", !FileExist(root "\macros\ZzFlow.ahk")
    && !FileExist(sm "\Zz Flow.lnk") && !FileExist(sm "\loop Zz Flow.lnk"))
Check("a workflow whose name merely STARTS the same is untouched",
    FileExist(root "\workflows\ZzFlowLonger.steps.txt") && FileExist(root "\macros\ZzFlowLonger.ahk")
    && FileExist(root "\logs\loop-journal\ZzFlowLonger.20260101010101-1.jnl")
    && FileExist(sm "\Zz Flow Longer.lnk") && FileExist(sm "\loop Zz Flow Longer.lnk"))
Put(root "\workflows\ZzHand.steps.txt", "x`n")
Put(root "\macros\ZzHand.ahk", "; my own hand-written macro`n")
DeleteWorkflowArtifacts(root, "ZzHand", "Zz Hand")
Check("a hand-written macro of the same name is never deleted", FileExist(root "\macros\ZzHand.ahk")
    && !FileExist(root "\workflows\ZzHand.steps.txt"))
Put(root "\macros\SplitPages.ahk", stubText)          ; even one carrying the marker
Put(sm "\Split Pages.lnk", "x")
Put(sm "\loop Split Pages.lnk", "x")
Put(root "\workflows\SplitPages.steps.txt", "x`n")
DeleteWorkflowArtifacts(root, "SplitPages", "Split Pages")
Check("a tool's name keeps the tool's script and its Start Menu entry",
    FileExist(root "\macros\SplitPages.ahk") && FileExist(sm "\Split Pages.lnk"))
Check("...but the workflow's own steps and loop entry go",
    !FileExist(root "\workflows\SplitPages.steps.txt") && !FileExist(sm "\loop Split Pages.lnk"))
Put(root "\macros\SortFiles.ahk", stubText)
Put(sm "\Sort Files.lnk", "x")
Put(sm "\loop Sort Files.lnk", "x")
Put(root "\workflows\SortFiles.steps.txt", "x`n")
DeleteWorkflowArtifacts(root, "SortFiles", "Sort Files")
Check("the same for Sort Files: its script and entry stay, the workflow's steps and loop entry go",
    FileExist(root "\macros\SortFiles.ahk") && FileExist(sm "\Sort Files.lnk")
    && !FileExist(root "\workflows\SortFiles.steps.txt") && !FileExist(sm "\loop Sort Files.lnk"))
; A legacy workflow saved under RecordMySteps: the tool's SHIPPED companion
; (^!+W) is keyed by the same base, and must survive the workflow's delete.
; (Were it retired, the delete would also reload -- the one path in this
; file that could; a regression shows up as a timeout, never a pass.)
Put(root "\hotkeys\RecordMySteps.hotkey.ahk", "; companion`n")
Put(root "\bridge-map.txt", "; bridge map`nCtrl+Alt+Shift+W|open record my steps|hotkeys\RecordMySteps.hotkey.ahk|2026-07-23`n")
Put(root "\workflows\RecordMySteps.steps.txt", "x`n")
DeleteWorkflowArtifacts(root, "RecordMySteps", "Record My Steps")
Check("a tool-named workflow's delete keeps the tool's companion hotkey",
    FileExist(root "\hotkeys\RecordMySteps.hotkey.ahk")
    && Count(root "\bridge-map.txt", "RecordMySteps.hotkey.ahk") = 1
    && HotkeyCompanionKey(root, "RecordMySteps") = "W"
    && !FileExist(root "\workflows\RecordMySteps.steps.txt"))

; ---------- 13. macros: shortcut, name claim, delete -----------------------
Put(root "\macros\ZzMac.ahk", "; an AI action`n")
lnk := EnsureVoiceShortcut("Zz Mac", root "\macros\ZzMac.ahk")
Check("EnsureVoiceShortcut creates the entry (in the sandbox)", lnk = sm "\Zz Mac.lnk" && FileExist(lnk))
Check("ClaimNewMacroName refuses nothing when the name is free", ClaimNewMacroName(root, "ZzFree", 0) == "Zz Free")
Put(root "\prompts\ZzMac.prompt.txt", "prompt`n")
DirCreate(box "\logs\macro-backups")
Put(MacroBackupFile(root, "ZzMac"), "old`n")
DirCreate(MacroBackupDir(root, "ZzMac"))
Put(MacroBackupDir(root, "ZzMac") "\20261223-101500-123_0123456789ab.ahk", "older`n")
Check("DeleteMacroArtifacts reports it deleted", DeleteMacroArtifacts(root, "ZzMac", "Zz Mac", true))
Check("...the script, prompt, Start Menu entry and undo backup are gone",
    !FileExist(root "\macros\ZzMac.ahk") && !FileExist(root "\prompts\ZzMac.prompt.txt")
    && !FileExist(lnk) && !FileExist(MacroBackupFile(root, "ZzMac")))
Check("...and so is its version folder, the backups folder stays",
    !DirExist(MacroBackupDir(root, "ZzMac")) && DirExist(root "\logs\macro-backups"))

; ---------- 13b. per-user files: seed from defaults, merge shipped lines -----
; A root of its own (box\seed) so nothing above can colour the result.
sd := box "\seed"
DirCreate(sd "\hotkeys")
incW := '#Include "%A_ScriptDir%\hotkeys\Ship.hotkey.ahk"'
incS := '#Include "%A_ScriptDir%\hotkeys\Snippets.ahk"'
Put(sd "\hotkeys\_index.default.ahk", "; manifest`n" incS "`n`n" incW "`n")
Put(sd "\bridge-map.default.txt", "; map`nCtrl+Alt+Shift+W|open ship|hotkeys\Ship.hotkey.ahk|2026-01-01`n")
Put(sd "\hotkeys\Snippets.default.ahk", "; snippets`n:*:/d::x`n")
Put(sd "\hotkeys\Ship.hotkey.ahk", "; shipped companion`n")
; (1) missing live files: all three are created, byte-identical.
r := SeedUserFiles(sd)
Check("missing live files are created from their defaults", r.created.Length = 3
    && FileRead(sd "\hotkeys\_index.ahk", "RAW").Size = FileRead(sd "\hotkeys\_index.default.ahk", "RAW").Size
    && FileRead(sd "\bridge-map.txt", "UTF-8") == FileRead(sd "\bridge-map.default.txt", "UTF-8"),
    r.created.Length)
Check("...and a fresh index counts as changed, with nothing merged", r.indexChanged && !r.merged.Length)
r := SeedUserFiles(sd)
Check("a second run does nothing", !r.created.Length && !r.merged.Length && !r.indexChanged)
; (2) an upgrade: the live files predate the shipped companion, and hold
; user lines (unterminated last line, like the tools leave it).
userInc := '#Include "%A_ScriptDir%\hotkeys\Mine.ahk"'
Put(sd "\hotkeys\_index.ahk", "; manifest`n" incS "`n" userInc)
Put(sd "\bridge-map.txt", "; map`nCtrl+Alt+Shift+A|mine|hotkeys\Mine.ahk|2026-02-02`n")
Put(sd "\hotkeys\Snippets.ahk", "; my snippets only`n")
r := SeedUserFiles(sd)
idx := FileRead(sd "\hotkeys\_index.ahk", "UTF-8"), bm := FileRead(sd "\bridge-map.txt", "UTF-8")
Check("a missing shipped include and map line are added", r.indexChanged && r.merged.Length = 2
    && Count(sd "\hotkeys\_index.ahk", "Ship.hotkey.ahk") = 1 && Count(sd "\bridge-map.txt", "Ship.hotkey.ahk") = 1, idx)
Check("user lines are kept, in order, ahead of the added one",
    InStr(idx, userInc "`n" incW) && InStr(bm, "hotkeys\Mine.ahk|2026-02-02`nCtrl+Alt+Shift+W|"), idx)
Check("Snippets.ahk is never merged into", FileRead(sd "\hotkeys\Snippets.ahk", "UTF-8") == "; my snippets only`n")
r := SeedUserFiles(sd)
Check("...and merging twice adds nothing", !r.merged.Length && Count(sd "\hotkeys\_index.ahk", "Ship.hotkey.ahk") = 1)
; (3) the user commented the shipped line out: it stays out.
Put(sd "\hotkeys\_index.ahk", "; manifest`n" incS "`n; " incW "    parked by me`n")
Put(sd "\bridge-map.txt", "; map`n; Ctrl+Alt+Shift+W|open ship|hotkeys\Ship.hotkey.ahk|2026-01-01`n")
r := SeedUserFiles(sd)
Check("a commented-out shipped line is not resurrected", !r.merged.Length
    && Count(sd "\hotkeys\_index.ahk", "Ship.hotkey.ahk") = 1 && Count(sd "\bridge-map.txt", "Ship.hotkey.ahk") = 1)
; (4) the user moved the companion to another key: present by FILE.
Put(sd "\hotkeys\_index.ahk", "; manifest`n" incS "`n" incW "`n")
Put(sd "\bridge-map.txt", "; map`nCtrl+Alt+Shift+Q|open ship|hotkeys\Ship.hotkey.ahk|2026-03-03`n")
r := SeedUserFiles(sd)
Check("a companion re-keyed by the user isn't re-added under the shipped key",
    !r.merged.Length && !InStr(FileRead(sd "\bridge-map.txt", "UTF-8"), "Shift+W"))
; (5) the shipped key is already someone else's: neither line is added.
Put(sd "\hotkeys\_index.ahk", "; manifest`n" incS "`n")
Put(sd "\bridge-map.txt", "; map`nCtrl+Alt+Shift+W|other|hotkeys\Other.ahk|2026-04-04`n")
r := SeedUserFiles(sd)
Check("a shipped hotkey whose key is taken is held back (include too)", !r.merged.Length
    && !Count(sd "\hotkeys\_index.ahk", "Ship.hotkey.ahk"))
; (6) the shipped module file is gone (the user removed the companion).
Put(sd "\bridge-map.txt", "; map`n")
FileDelete(sd "\hotkeys\Ship.hotkey.ahk")
r := SeedUserFiles(sd)
Check("a shipped hotkey whose file is gone is not wired", !r.merged.Length
    && !Count(sd "\bridge-map.txt", "Ship.hotkey.ahk"))
; (7) CRLF live file: the added line follows its style.
FileAppend("; shipped companion`n", sd "\hotkeys\Ship.hotkey.ahk", "UTF-8")
Put(sd "\hotkeys\_index.ahk", "; manifest`r`n" incS "`r`n")
Put(sd "\bridge-map.txt", "; map`r`n")
SeedUserFiles(sd)
Check("an added line matches a CRLF file's line endings",
    InStr(FileRead(sd "\hotkeys\_index.ahk", "UTF-8"), incS "`r`n" incW "`r`n"))
; (8) no defaults at all (a test fixture, a dev tree): nothing happens.
nd := box "\nodefaults"
DirCreate(nd "\hotkeys")
r := SeedUserFiles(nd)
Check("a root without defaults is left alone", !r.created.Length && !r.merged.Length
    && !FileExist(nd "\hotkeys\_index.ahk") && !FileExist(nd "\bridge-map.txt"))

; ---------- 13c. VkPythonExe: a module's own Python environment -------------
; <root>\tools\python\<env>\Scripts\python.exe (made by the MCP), or "".
; Only existence is checked, so an empty stand-in file does for python.exe.
pyRoot := box "\pyroot"
DirCreate(pyRoot "\tools\python\karbon\Scripts")
Put(pyRoot "\tools\python\karbon\Scripts\python.exe", "")
DirCreate(pyRoot "\tools\Scripts")                       ; where ".." would lead
Put(pyRoot "\tools\Scripts\python.exe", "")
DirCreate(pyRoot "\tools\python\dirlike\Scripts\python.exe")
Check("VkPythonExe finds an environment's python.exe",
    VkPythonExe("karbon", pyRoot) = VkLongPath(pyRoot "\tools\python\karbon\Scripts\python.exe"),
    VkPythonExe("karbon", pyRoot))
Check("...and returns '' for one that doesn't exist", VkPythonExe("nope", pyRoot) = "")
Check("...keeping only [\w\-.] of the name", VkPythonExe("kar bon/", pyRoot) != "")
Check("...so a name can't climb out of tools\python\",
    VkPythonExe("..", pyRoot) = "" && VkPythonExe("../..", pyRoot) = "" && VkPythonExe(".", pyRoot) = ""
    && VkPythonExe("..\..", pyRoot) = "")
Check("...an empty name is no environment", VkPythonExe("", pyRoot) = "" && VkPythonExe("!!", pyRoot) = "")
Check("...a folder named python.exe is not one", VkPythonExe("dirlike", pyRoot) = "")
Check("...and the default root is the install's", VkPythonExe("zz-no-such-env-zq") = "")

; ---------- 13d. ToolShortcutsOnce: each editable tool's entry, once -----
; A throwaway root (box\toolroot) and the sandboxed Start Menu above.
tr := box "\toolroot"
DirCreate(tr "\macros")
trIni := tr "\logs\settings.ini"
Mark(name) {
    v := ""
    try v := IniRead(trIni, "Shortcuts", name, "")
    return v
}
for f in ["Split Pages.lnk", "Sort Files.lnk"]
    try FileDelete(sm "\" f)
Put(tr "\macros\SplitPages.ahk", "; a tool`n")
ToolShortcutsOnce(tr)
Check("ToolShortcutsOnce makes a tool's missing entry and writes its mark",
    FileExist(sm "\Split Pages.lnk") && Mark("SplitPages") = "1")
lnkArgs := ""
try FileGetShortcut(sm "\Split Pages.lnk", &lnkTarget, , &lnkArgs)
Check("...an entry that runs the tool's script", InStr(lnkArgs, tr "\macros\SplitPages.ahk"), lnkArgs)
Check("...a tool whose script is missing is skipped (no entry, no mark)",
    !FileExist(sm "\Sort Files.lnk") && Mark("SortFiles") = "")
FileDelete(sm "\Split Pages.lnk")                     ; the user deletes it
Put(tr "\macros\SortFiles.ahk", "; a tool`n")       ; an upgrade brings Sort Files
ToolShortcutsOnce(tr)
Check("...the next start makes the new tool's entry once its script is there",
    FileExist(sm "\Sort Files.lnk") && Mark("SortFiles") = "1")
Check("...and an entry the user deleted stays deleted", !FileExist(sm "\Split Pages.lnk"))
FileDelete(sm "\Sort Files.lnk")
ToolShortcutsOnce(tr)
Check("...each entry is made only once", !FileExist(sm "\Sort Files.lnk") && !FileExist(sm "\Split Pages.lnk"))
tr2 := box "\toolroot2"
DirCreate(tr2 "\macros")
Put(tr2 "\macros\SortFiles.ahk", "; a tool`n")
Put(sm "\Sort Files.lnk", "made by the first run")
ToolShortcutsOnce(tr2)
v := ""
try v := IniRead(tr2 "\logs\settings.ini", "Shortcuts", "SortFiles", "")
Check("an entry the first run already made is kept as it is, and marked",
    v = "1" && FileRead(sm "\Sort Files.lnk", "UTF-8") == "made by the first run")
FileDelete(sm "\Sort Files.lnk")
; An entry that can't be made (the Start Menu folder is really a file) gets
; no mark, so the next start tries again.
tr3 := box "\toolroot3"
DirCreate(tr3 "\macros")
Put(tr3 "\macros\SortFiles.ahk", "; a tool`n")
Put(box "\not-a-folder.txt", "x")
VoiceMacrosDir(box "\not-a-folder.txt")
ToolShortcutsOnce(tr3)
VoiceMacrosDir(sm)
v := ""
try v := IniRead(tr3 "\logs\settings.ini", "Shortcuts", "SortFiles", "")
Check("...an entry that couldn't be made gets no mark", v = "", v)
ToolShortcutsOnce(tr3)
v := ""
try v := IniRead(tr3 "\logs\settings.ini", "Shortcuts", "SortFiles", "")
Check("...and is made, and marked, at the next start", FileExist(sm "\Sort Files.lnk") && v = "1", v)
FileDelete(sm "\Sort Files.lnk")
; VoiceKit.ahk makes the call at every start, right after its own entry.
vkSrc := FileRead(A_ScriptDir "\..\VoiceKit.ahk", "UTF-8")
Check("VoiceKit.ahk calls ToolShortcutsOnce right after EnsureCoreShortcuts at start",
    RegExMatch(vkSrc, "m)^EnsureCoreShortcuts\(\)\R+ToolShortcutsOnce\(A_ScriptDir\)\s*$"))

; ---------- 14. ThemeShowModal --------------------------------------------
WS_DISABLED := 0x8000000
owner := Gui("+AlwaysOnTop", "vk common-selftest owner")
owner.AddText("w220", "owner")
owner.Show("NoActivate")
ownerHwnd := owner.Hwnd
state := {during: -1, hook: false, fn: false}

d := Gui("+AlwaysOnTop +Owner" ownerHwnd, "vk common-selftest dialog")
ed := d.AddEdit("w220")
lbl := d.AddText("w220", "hint")
dHwnd := d.Hwnd
Probe() {
    global state, ownerHwnd, d
    try state.during := (WinGetStyle("ahk_id " ownerHwnd) & 0x8000000) ? 1 : 0   ; WS_DISABLED
    try d.Destroy()
}
SetTimer(Probe, -400)
ThemeShowModal(d, owner, [lbl, (*) => state.fn := true], ed, (g) => (state.hook := true, g.Show()))
Check("the owner is disabled while the dialog is up", state.during = 1, state.during)
Check("...and enabled again after", !(WinGetStyle("ahk_id " ownerHwnd) & WS_DISABLED))
Check("the placement hook showed it", state.hook)
Check("a function in dims runs after theming", state.fn)
Check("the dialog is gone", !WinExist("ahk_id " dHwnd))

; The dialog-lifetime trap: destroyed the instant it appears (a fast Enter or
; a voice click). A property read after Show would throw "Gui has no window".
d2 := Gui("+AlwaysOnTop +Owner" ownerHwnd, "vk common-selftest dialog 2")
d2.AddButton("Default w120", "OK")
threw := ""
try ThemeShowModal(d2, owner, , , (g) => (g.Show(), g.Destroy()))
catch as e
    threw := e.Message
Check("a dialog destroyed as it appears doesn't throw", threw = "", threw)
Check("...and the owner is still enabled", !(WinGetStyle("ahk_id " ownerHwnd) & WS_DISABLED))
owner.Destroy()

; ---------- 15. VkResult / VkTestMode, and lib\TestShim.ahk ----------------
; The env vars run_automation sets are set HERE, by the test itself (and
; cleared after): VkResult/VkTestMode read them in this process, and the
; shim child below inherits them.
resFile := box "\vkresult.txt"
EnvSet("VOICEKIT_RESULT_FILE")
EnvSet("VOICEKIT_TEST")
EnvSet("VOICEKIT_RUN_SCRIPT")
Check("VkResult is a no-op without a result file (a voice run)",
    VkResult("x") = false && !FileExist(resFile))
Check("VkTestMode is false outside a test run", !VkTestMode())
; The run variables are for ONE script (%VOICEKIT_RUN_SCRIPT%): a process
; that merely inherited them (anything the run's script Run()s) ignores them.
EnvSet("VOICEKIT_RESULT_FILE", resFile)
EnvSet("VOICEKIT_TEST", "1")
EnvSet("VOICEKIT_RUN_SCRIPT", A_ScriptDir "\some-other-macro.ahk")
Check("VkResult is a no-op in a script the run didn't launch",
    VkResult("x") = false && !FileExist(resFile))
Check("VkTestMode is false in a script the run didn't launch", !VkTestMode())
EnvSet("VOICEKIT_RUN_SCRIPT", A_ScriptDir "\..\tests\" StrUpper(A_ScriptName))
Check("VkTestMode is true under VOICEKIT_TEST=1 for the run's own script (any spelling)", VkTestMode())
; A result file whose run has ended (its folder deleted) is a no-op, never
; a throw -- a throw there was an error dialog on a voice run.
EnvSet("VOICEKIT_RESULT_FILE", box "\no-such-run\result.txt")
threw := ""
try got := VkResult("late")
catch as e
    threw := e.Message
Check("VkResult after its run folder is gone returns false, no throw",
    threw = "" && got = false && !DirExist(box "\no-such-run"), threw)
EnvSet("VOICEKIT_RESULT_FILE", resFile)
VkResult("two`nlines `"q`" \ tab`t")
VkResult(42)
VkResult(1.5)
VkResult(["a", 2, Map("k", "v")])
VkResult({name: "x"})
threw := ""
try VkResult(VkResult)
catch TypeError as e
    threw := e.Message
Check("VkResult refuses a value it can't represent, naming its type", InStr(threw, "not a Func"), threw)
resLines := StrSplit(Trim(FileRead(resFile, "UTF-8"), "`n"), "`n")
Check("VkResult: one line per value", resLines.Length = 5, resLines.Length)
for i, w in ['"two\nlines \"q\" \\ tab\t"', '42', '1.5', '["a",2,{"k":"v"}]', '{"name":"x"}']
    Check("VkResult record " i " is " w, resLines.Length >= i && resLines[i] == w,
        resLines.Length >= i ? resLines[i] : "missing")
EnvSet("VOICEKIT_RESULT_FILE")
EnvSet("VOICEKIT_TEST")
EnvSet("VOICEKIT_RUN_SCRIPT")

; ---------- 15b. VkStatus / VkAlert: the run folder (2026-12-23) -----------
; On a run the MCP launched (the run variables name THIS script and the
; result file's folder exists) the progress line and the alerts go to that
; folder and NOTHING is shown; on a voice run VkAlert is a plain MsgBox.
; A box this process shows is closed and counted by a timer, so a bug reads
; as a failure, never a hang.
runBox := box "\run"
DirCreate(runBox)
boxSeen := 0
CloseOwnBoxes() {
    global boxSeen
    try for hw in WinGetList("ahk_class #32770 ahk_pid " DllCall("GetCurrentProcessId", "UInt")) {
        boxSeen += 1
        WinClose("ahk_id " hw)
    }
}
SetTimer(CloseOwnBoxes, 50)
Check("a voice run: no run folder", VkRunDir() = "")
Check("...VkStatus returns its text and writes nothing", VkStatus("Page 1 of 7") = "Page 1 of 7"
    && !FileExist(runBox "\status.txt"))
got := VkAlert("vk common selftest alert", "vk common selftest")
Check("...VkAlert is a MsgBox there (shown, then closed by the suite)", boxSeen = 1 && got = "OK",
    "boxes=" boxSeen " got=" got)
boxSeen := 0
EnvSet("VOICEKIT_RESULT_FILE", runBox "\result.txt")
EnvSet("VOICEKIT_RUN_SCRIPT", A_ScriptFullPath)
Check("an MCP run of this script: the run folder is the result file's", VkRunDir() = runBox, VkRunDir())
Check("VkStatus returns its text", VkStatus("Page 3`nof 7") = "Page 3`nof 7")
stRaw := FileExist(runBox "\status.txt") ? FileRead(runBox "\status.txt", "RAW") : Buffer(0)
stTxt := FileExist(runBox "\status.txt") ? FileRead(runBox "\status.txt", "UTF-8") : ""
Check("...status.txt: one stamped line, newlines flattened, UTF-8 with BOM",
    RegExMatch(stTxt, "^\d{14}\|Page 3 of 7$") && stRaw.Size >= 3 && NumGet(stRaw, 0, "UChar") = 0xEF
        && NumGet(stRaw, 1, "UChar") = 0xBB && NumGet(stRaw, 2, "UChar") = 0xBF, stTxt)
VkStatus("Page 4 of 7")
Check("...and overwritten: the latest line only",
    RegExMatch(FileRead(runBox "\status.txt", "UTF-8"), "^\d{14}\|Page 4 of 7$"), FileRead(runBox "\status.txt", "UTF-8"))
got1 := VkAlert("Smith totals: 3 rows", "Zz Probe", "YesNo")
got2 := VkAlert('two`n"q"')
Check("VkAlert shows nothing on an MCP run and answers the default button", boxSeen = 0 && got1 = "Yes" && got2 = "OK",
    "boxes=" boxSeen " got=" got1 "/" got2)
alRaw := FileExist(runBox "\alerts.txt") ? FileRead(runBox "\alerts.txt", "RAW") : Buffer(0)
alLines := FileExist(runBox "\alerts.txt") ? StrSplit(Trim(FileRead(runBox "\alerts.txt", "UTF-8"), "`n"), "`n") : []
Check("...it records each alert as a JSON line in alerts.txt (no BOM)",
    alLines.Length = 2 && alLines[1] == '{"title":"Zz Probe","text":"Smith totals: 3 rows"}'
        && alLines[2] == '{"title":"","text":"two\n\"q\""}' && alRaw.Size && NumGet(alRaw, 0, "UChar") = 0x7B,
    alLines.Length ? JoinList(alLines, " / ") : "no alerts.txt")
; VkAlert on an MCP run answers what the test shim answers: the box's default
; button. One table, run here and (below) through the shim in a child.
alertTable := [["", "OK"], ["YesNo", "Yes"], ["YesNo Default2", "No"], ["4", "Yes"],
    ["0x104", "No"], ["1 256 16", "Cancel"], ["OKCancel", "OK"], ["Y/N/C Default3", "Cancel"],
    ["YN Default3", "Yes"], ["ARI 512", "Ignore"], ["Iconi T30", "OK"], ["CTC Default2", "TryAgain"],
    ["RC 256", "Cancel"], ["yesnocancel 0x200", "Cancel"]]
alertWant := ""
for row in alertTable
    alertWant .= row[1] "=" row[2] "|"
alertMcp := ""
for row in alertTable
    alertMcp .= row[1] "=" VkAlert("Zz table", "Zz Table", row[1]) "|"
Check("VkAlert on an MCP run answers the box's default button (Yes for YesNo, Default2/3 honoured)",
    alertMcp == alertWant && boxSeen = 0, alertMcp)
EnvSet("VOICEKIT_RUN_SCRIPT", A_ScriptDir "\some-other-macro.ahk")
Check("a script the run didn't launch has no run folder", VkRunDir() = "")
EnvSet("VOICEKIT_RUN_SCRIPT", A_ScriptFullPath)
EnvSet("VOICEKIT_RESULT_FILE", box "\no-such-run\result.txt")
Check("a run whose folder is gone has none either", VkRunDir() = "" && VkStatus("late") = "late"
    && !DirExist(box "\no-such-run"))
EnvSet("VOICEKIT_RESULT_FILE")
EnvSet("VOICEKIT_RUN_SCRIPT")
SetTimer(CloseOwnBoxes, 0)

; ---------- 15c. VkFixtureDir and VkNoticeClose's guards ---------------------
; VkFixtureDir is pointed at a root of the suite's own: the real
; %TEMP%\VoiceKit-fixtures belongs to whatever else is running.
fxRoot := box "\VoiceKit-fixtures"   ; a root of its own must carry this name
DirCreate(fxRoot "\old-20200101000000")
DirCreate(fxRoot "\fresh-20991231000000")
DirCreate(fxRoot "\keepme")
FileSetTime(DateAdd(A_Now, -4, "Days"), fxRoot "\old-20200101000000", "M", "D")
FileSetTime(DateAdd(A_Now, -4, "Days"), fxRoot "\keepme", "M", "D")
fx1 := VkFixtureDir("Zebra Holdings!", fxRoot)
fx2 := VkFixtureDir("Zebra Holdings!", fxRoot)
fx3 := VkFixtureDir("", fxRoot)
Check("VkFixtureDir makes a fresh folder named <label>-<stamp> under the root",
    DirExist(fx1) && RegExMatch(fx1, "\\VoiceKit-fixtures\\ZebraHoldings-\d{14}$"), fx1)
Check("...in long form", fx1 = VkLongPath(fx1) && !InStr(fx1, "~") || InStr(VkLongPath(A_Temp), "~"), fx1)
Check("...a second one in the same second is another folder", DirExist(fx2) && fx2 != fx1
    && RegExMatch(fx2, "\\ZebraHoldings-\d{14}(-\d+)?$"), fx2)
Check("...an empty label is 'fixture'", RegExMatch(fx3, "\\fixture-\d{14}(-\d+)?$"), fx3)
Check("...a fixture folder over 3 days old is pruned, a fresh one kept",
    !DirExist(fxRoot "\old-20200101000000") && DirExist(fxRoot "\fresh-20991231000000"))
Check("...and a folder not named like a fixture is never touched, however old", DirExist(fxRoot "\keepme"))
Check('...a root that can`'t be made gives ""', VkFixtureDir("x", box "\no:such*\VoiceKit-fixtures") = "")
; Any other root is refused before anything is made or pruned: an old folder
; named like a fixture there (another tool's dated backup) survives.
otherRoot := box "\backups"
DirCreate(otherRoot "\backup-20251201093000")
FileSetTime(DateAdd(A_Now, -4, "Days"), otherRoot "\backup-20251201093000", "M", "D")
Check('...a root not named VoiceKit-fixtures is refused: "", nothing pruned, nothing made',
    VkFixtureDir("x", otherRoot) = "" && DirExist(otherRoot "\backup-20251201093000")
    && !FileExist(otherRoot "\x-*") && VkFixtureDir("x", box "\new-root") = "" && !DirExist(box "\new-root")
    && VkFixtureDir("x", fxRoot "\..") = "" && VkFixtureDir("x", box "\My-VoiceKit-fixtures") = "")
fx4 := VkFixtureDir("x", fxRoot "\")
Check("...a trailing backslash on its own root is fine", RegExMatch(fx4, "\\VoiceKit-fixtures\\x-\d{14}(-\d+)?$"), fx4)
noticeBase := "ZzCommonNotice"
Put(VkNoticePidFile(noticeBase), DllCall("GetCurrentProcessId", "UInt") "|vk common selftest no such title")
Check("VkNoticeClose: our own pid but no window with that title closes nothing", !VkNoticeClose(noticeBase))
Check("...and consumes the pid file", !FileExist(VkNoticePidFile(noticeBase)))
Put(VkNoticePidFile(noticeBase), "0|x")
Check("...a junk pid file closes nothing", !VkNoticeClose(noticeBase) && !FileExist(VkNoticePidFile(noticeBase)))
Check("...no pid file: nothing to do", !VkNoticeClose(noticeBase))
Check("the pid file's name keeps only [A-Za-z0-9_-] of the base",
    VkNoticePidFile("Zz Mod/1") = A_Temp "\voicekit-notice-ZzMod1.pid")

; The shim, loaded the way run_automation loads it (/include ahead of the
; macro), into a child that includes a SANDBOX copy of _Common.ahk (so an
; error that slipped past the shim would log to box\logs, never the real
; logs\). Every MsgBox must answer with its default button -- the table
; was measured against real dialogs on a private desktop (lib\TestShim.ahk)
; -- with no dialog on screen, and the uncaught error at the end must exit
; 3 through the shim's OnError, not a dialog.
DirCreate(box "\lib")
DirCreate(box "\logs")
FileCopy(A_ScriptDir "\..\lib\_Common.ahk", box "\lib\_Common.ahk", true)
shimChild := box "\macros\ShimChild.ahk"
shimLog := box "\shim-log.txt"
shimOut := box "\shim-out.txt"
Put(shimChild, JoinList([
    '#Requires AutoHotkey v2.0',
    '#SingleInstance Off',
    '#Include "%A_ScriptDir%\..\lib\_Common.ahk"',
    'acc := ""',
    'for opt in ["", "OKCancel", "YesNo", "YesNoCancel Default2", "4 256", "3 512", '
        . '"AbortRetryIgnore", "2 512", "RetryCancel Default2", "CancelTryAgainContinue", '
        . '"6 Default3", "YN", "Y/N/C Default3", "O/C", "1 256 16 262144", "YesNo Default3", '
        . '"OK Default2", "4 Default4", "0x104", "Iconx T30 Owner123"]',
    '    acc .= MsgBox("t", "vk shim child", opt) "|"',
    'ib := InputBox("p", "vk shim child")',
    'tt := ToolTip("tip")',
    'ttOk := tt && WinExist("ahk_id " tt) && WinGetClass("ahk_id " tt) = "tooltips_class32"',
    'WinSetTransparent(200, "ahk_id " tt)',
    'WinMove(5, 5, , , "ahk_id " tt)',
    'ttOk := ttOk && ToolTip("again") = tt && ToolTip() = 0 && !WinExist("ahk_id " tt)',
    'acc .= Type(ib) ":" ib.Result ":" ib.Value "|" Type(FileSelect("M")) "|" FileSelect() "|" '
        . 'DirSelect() "|" (ttOk ? "tt" : "no-tt:" tt) "|" TrayTip("tray", "vk shim child")',
    'FileAppend(acc, A_Args[1], "UTF-8")',
    'm := Map()',
    'gone := m["no such key"]',
    'FileAppend("not reached", A_Args[1], "UTF-8")'], "`n") "`n")
shimPid := 0, shimSawDialog := ""
ShimWatch() {
    global shimSawDialog
    for t in ["vk shim child ahk_class #32770", "ShimChild.ahk ahk_class #32770",
            "ahk_class #32770 ahk_pid " shimPid]
        if WinExist(t)
            shimSawDialog := t
}
ShimKill() {
    global shimPid
    try ProcessClose(shimPid)
}
; The env a test run gets (run_automation's _run_env): the child is the
; run's script, so VkTestMode() is true in it and _Common's
; LogUncaughtError stays out of errors.log.
ShimEnv(child, log) {
    EnvSet("VOICEKIT_TEST", "1")
    EnvSet("VOICEKIT_TEST_LOG", log)
    EnvSet("VOICEKIT_RUN_SCRIPT", child)
}
ShimEnvClear() {
    for v in ["VOICEKIT_TEST", "VOICEKIT_TEST_LOG", "VOICEKIT_RUN_SCRIPT", "VOICEKIT_RESULT_FILE"]
        EnvSet(v)
}
ShimEnv(shimChild, shimLog)
SetTimer(ShimWatch, 50)
SetTimer(ShimKill, -20000)
shimExit := RunWait('"' A_AhkPath '" /ErrorStdOut /include "' A_ScriptDir '\..\lib\TestShim.ahk" "'
    . shimChild '" "' shimOut '"', , "Hide", &shimPid)
SetTimer(ShimWatch, 0)
SetTimer(ShimKill, 0)
ShimEnvClear()
Check("shim: no dialog appeared", shimSawDialog = "", shimSawDialog)
Check("shim: an uncaught error exits 3, through the shim", shimExit = 3, shimExit)
got := FileExist(shimOut) ? FileRead(shimOut, "UTF-8") : ""
Check("shim: every MsgBox answers its default button",
    InStr(got, "OK|OK|Yes|No|No|Cancel|Abort|Ignore|Cancel|Cancel|Continue|Yes|Cancel|OK|Cancel|Yes|OK|Yes|No|OK|") = 1,
    got)
Check("shim: InputBox cancels as a plain {Result, Value} object; pickers cancel; "
    . "ToolTip returns a real window ahk_id finds (one per number, gone on hide -> 0)",
    InStr(got, "|Object:Cancel:|Array|||tt|"), got)
Check("shim: nothing ran past the error", !InStr(got, "not reached"))
logTxt := FileExist(shimLog) ? FileRead(shimLog, "UTF-8") : ""
Check("shim: each MsgBox logged as one JSON line", Count(shimLog, '{"kind":"MsgBox"') = 20,
    Count(shimLog, '{"kind":"MsgBox"'))
Check("shim: the error is logged with its type and line",
    InStr(logTxt, '"kind":"error"') && InStr(logTxt, '"type":"UnsetItemError"') && InStr(logTxt, '"line":16'),
    SubStr(logTxt, -300))
Check("shim: InputBox / TrayTip / ToolTip / FileSelect / DirSelect logged",
    InStr(logTxt, '"kind":"InputBox"') && InStr(logTxt, '"kind":"TrayTip"') && InStr(logTxt, '"kind":"ToolTip"')
    && Count(shimLog, '"kind":"FileSelect"') = 2 && InStr(logTxt, '"kind":"DirSelect"'))
Check("shim: _Common's own error logger never ran (errors.log untouched)", !FileExist(box "\logs\errors.log"))

; The macro's OWN OnError handlers run first, as on a voice run: one that
; returns -1 has handled the error and the macro goes on. Only an error
; nobody handles ends the run (exit 3, logged) -- even with an OnExit
; callback that vetoes every exit (ExitApp from the handler used to be
; vetoed, and the stock error dialog then appeared). Along the way it
; RunWaits a grandchild that includes _Common: it inherits the run's
; variables but is not the run's script, so VkTestMode() and VkResult()
; are off in it.
handled := box "\macros\HandledChild.ahk"
grand := box "\macros\Grandchild.ahk"
hLog := box "\handled-log.txt"
hOut := box "\handled-out.txt"
hRes := box "\handled-result.txt"
Put(grand, JoinList([
    '#Requires AutoHotkey v2.0',
    '#SingleInstance Off',
    '#Include "%A_ScriptDir%\..\lib\_Common.ahk"',
    'FileAppend("gc:" VkTestMode() ":" VkResult("from grandchild") "|", A_Args[1], "UTF-8")'], "`n") "`n")
Put(handled, JoinList([
    '#Requires AutoHotkey v2.0',
    '#SingleInstance Off',
    '#Include "%A_ScriptDir%\..\lib\_Common.ahk"',
    'OnExit((*) => 1)',
    'OnError(Handled)',
    'Handled(e, m) {',
    '    FileAppend("handled:" e.Extra "|", A_Args[1], "UTF-8")',
    '    return -1',
    '}',
    'x := Map()["first"]',
    'FileAppend("continued:" VkTestMode() ":" VkResult("from child") "|", A_Args[1], "UTF-8")',
    "RunWait('`"' A_AhkPath '`" `"' A_ScriptDir '\Grandchild.ahk`" `"' A_Args[1] '`"')",
    'OnError(Handled, 0)',
    'y := Map()["second"]',
    'FileAppend("not reached", A_Args[1], "UTF-8")'], "`n") "`n")
shimSawDialog := ""
ShimEnv(handled, hLog)
EnvSet("VOICEKIT_RESULT_FILE", hRes)
SetTimer(ShimWatch, 50)
SetTimer(ShimKill, -20000)
hExit := RunWait('"' A_AhkPath '" /ErrorStdOut /include "' A_ScriptDir '\..\lib\TestShim.ahk" "'
    . handled '" "' hOut '"', , "Hide", &shimPid)
SetTimer(ShimWatch, 0)
SetTimer(ShimKill, 0)
ShimEnvClear()
hGot := FileExist(hOut) ? FileRead(hOut, "UTF-8") : ""
hLogTxt := FileExist(hLog) ? FileRead(hLog, "UTF-8") : ""
hResTxt := FileExist(hRes) ? FileRead(hRes, "UTF-8") : ""
Check("shim: the macro's own OnError handler ran and the macro went on",
    InStr(hGot, "handled:first|continued:1:1|") = 1, hGot)
Check("shim: a grandchild that inherited the run's variables ignores them",
    InStr(hGot, "|gc:0:0|"), hGot)
Check("shim: only the run's own script reached the result file",
    InStr(hResTxt, "from child") && !InStr(hResTxt, "from grandchild"), hResTxt)
Check("shim: the unhandled error still ends it with 3 despite a vetoing OnExit", hExit = 3, hExit)
Check("shim: ...with no dialog", shimSawDialog = "", shimSawDialog)
Check("shim: ...nothing ran past it", !InStr(hGot, "not reached"), hGot)
Check("shim: only the UNHANDLED error is logged",
    InStr(hLogTxt, '"kind":"error"') && InStr(hLogTxt, '"extra":"second"') && !InStr(hLogTxt, '"extra":"first"'),
    hLogTxt)
Check("shim: errors.log still untouched", !FileExist(box "\logs\errors.log"))

; Under the test shim VkAlert and VkFinish are MsgBoxes the shim logs and
; answers (its default button) -- and VkFinish then ends the run with its
; exit code, nothing after it running. Nothing goes to the run folder's
; alerts.txt there (the dialogs are in the shim's log already).
finChild := box "\macros\FinishChild.ahk"
finLog := box "\finish-log.txt"
finOut := box "\finish-out.txt"
finTab := box "\finish-table.txt"
DirCreate(box "\finrun")
finOpts := ""
for row in alertTable
    finOpts .= (A_Index > 1 ? ", " : "") '"' row[1] '"'
Put(finChild, JoinList([
    '#Requires AutoHotkey v2.0',
    '#SingleInstance Off',
    '#Include "%A_ScriptDir%\..\lib\_Common.ahk"',
    't := ""',
    'for o in [' finOpts ']',
    '    t .= o "=" VkAlert("Zz table", "Zz Table", o) "|"',
    'FileAppend(t, A_Args[2], "UTF-8")',
    'a := VkAlert("Smith totals", "Zz Alert", "YesNo")',
    'VkStatus("Page 2 of 2")',
    'FileAppend("alert=" a "|", A_Args[1], "UTF-8")',
    'try {',
    '    VkFinish("Zebra Holdings done", "Zz Finish", "Iconi", 7)',
    '} finally',
    '    FileAppend("finally ran", A_Args[1], "UTF-8")',
    'FileAppend("not reached", A_Args[1], "UTF-8")'], "`n") "`n")
shimSawDialog := ""
ShimEnv(finChild, finLog)
EnvSet("VOICEKIT_RESULT_FILE", box "\finrun\result.txt")
SetTimer(ShimWatch, 50)
SetTimer(ShimKill, -20000)
finExit := RunWait('"' A_AhkPath '" /ErrorStdOut /include "' A_ScriptDir '\..\lib\TestShim.ahk" "'
    . finChild '" "' finOut '" "' finTab '"', , "Hide", &shimPid)
SetTimer(ShimWatch, 0)
SetTimer(ShimKill, 0)
ShimEnvClear()
fGot := FileExist(finOut) ? FileRead(finOut, "UTF-8") : ""
fLog := FileExist(finLog) ? FileRead(finLog, "UTF-8") : ""
Check("shim: VkAlert is a logged MsgBox answering its default", fGot == "alert=Yes|"
    && InStr(fLog, '"text":"Smith totals","title":"Zz Alert"'), fGot " / " fLog)
fTab := FileExist(finTab) ? FileRead(finTab, "UTF-8") : ""
Check("shim: VkAlert answers the same table as an MCP run does", fTab == alertWant, fTab)
Check("shim: VkFinish is a logged MsgBox, then the run ends with its exit code",
    finExit = 7 && InStr(fLog, '"text":"Zebra Holdings done","title":"Zz Finish"') && !InStr(fGot, "not reached"),
    finExit " / " fGot)
; What VkFinish's comment tells authors (call it last, outside any try): the
; finally around it does not run. If this ever changes, so must the comment.
Check("shim: ...and a finally around VkFinish does not run (ExitApp does not unwind)",
    !InStr(fGot, "finally ran"), fGot)
Check("shim: ...with no dialog on screen", shimSawDialog = "", shimSawDialog)
Check("shim: VkStatus still writes the run's status.txt; no alerts.txt under test",
    FileExist(box "\finrun\status.txt") && InStr(FileRead(box "\finrun\status.txt", "UTF-8"), "|Page 2 of 2")
    && !FileExist(box "\finrun\alerts.txt"))

try DirDelete(box, true)
TestEnd()
