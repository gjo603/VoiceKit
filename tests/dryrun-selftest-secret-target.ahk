#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
; The script tests\dryrun-selftest.ahk runs UNDER lib\TestShim.ahk or
; lib\DryRunShim.ahk (/include): a workflow run whose one input is a
; password, answered through the engine's test seam (wfFileModeSeam.Answer)
; -- never typed by a person. While the run holds the password, every kind
; of record the shims write is made once with the password in it: a popup's
; text and title, a tooltip, a tray note, an input box, a clipboard excerpt
; and -- only under the dry-run shim, where nothing is sent -- typed text,
; keys and a library's own COM action. The suite then searches every file
; the run left for the password. Named *-target.ahk so the runner never runs
; it on its own.
;   A_Args: 1 the password, 2 the out file (key=value lines), 3 the folder
;   for the engine's run log and record, 4 (optional) "throw": after the
;   records, an error nobody catches, its message holding the password --
;   the shim's error record is written while the run still holds it.
#Include "%A_ScriptDir%\..\lib\Workflow.ahk"

secret := A_Args[1]
outFile := A_Args[2]
wfLogFolder := A_Args[3]
wfRunName := "SecretProbeZz"
throwAfter := (A_Args.Length >= 4 && A_Args[4] = "throw")

Put(k, v) {
    global outFile
    FileAppend(k "=" v "`n", outFile, "UTF-8")
}

; Never run bare: without a shim the popups below would show.
logFn := ""
try logFn := %"_VkTestLog"%
if !(logFn is Func)
    ExitApp(1)
dry := false
try dry := (%"_VkDryRunNote"% is Func)
; The typing calls below run only when the dry-run shim really replaced
; them; a test run (TestShim alone) would type for real.
if dry
    for n in ["SendText", "Send"]
        if %n%.IsBuiltIn
            ExitApp(1)
Put("dry", dry ? 1 : 0)

SeamAnswer(label, suggestion, context) {
    global secret
    Put("asked", label)
    return {text: secret}
}
wfFileModeSeam := {Answer: SeamAnswer}

; Called by the engine between steps (WfAborted), so while the run holds the
; password: each record kind once, the password in every text field.
EmitRecords() {
    global secret, dry, logFn, throwAfter
    static done := false
    if done
        return false
    done := true
    MsgBox("Popup with " secret, "Title " secret)
    ToolTip("Tip " secret)
    ToolTip()
    TrayTip("Tray " secret, "VoiceKit")
    InputBox("Prompt " secret, "Box " secret, , "default " secret)
    if dry {
        SendText("forgot " secret)
        Send("{Text}" secret)
        %"_VkDryRunNote"%("UiaSetValue", Map("element", "Box", "text", "uia " secret))
        ; Two real pastes (the shim sends nothing): one whose password
        ; crosses the 200th character the record keeps, one whose clipboard
        ; is the password alone. The clipboard is put back afterwards.
        saved := ClipboardAll()
        try {
            A_Clipboard := StrReplace(Format("{:195}", ""), " ", "a") secret
            Send("^v")
            A_Clipboard := secret
            Send("^v")
        } finally {
            A_Clipboard := saved
        }
    }
    logFn(Map("kind", "input", "fn", "Send", "keys", "^v", "clipboard", "clip " secret))
    Put("emitted", 1)
    if throwAfter
        throw Error("Stopped with " secret)
    return false
}
wfRunAbortCheck := EmitRecords

; A dry run types, so it gets the typing steps; a test run gets none (it
; would type into whatever window has the focus). Both end on a step that
; fails, so the engine's own failure popup is written too.
if dry
    steps := [["ask", "Portal password", "", ""], ["text", "Signed in {{Portal password}}", "", ""],
        ["keys", "{{Portal password}}", "", ""], ["set", "Copy", "{{Portal password}}", ""],
        ["waitwin", "Zebra {{Portal password}} Nowhere", "1", ""]]
else
    steps := [["set", "Copy", "{{Portal password}}", ""],
        ["waitwin", "Zebra {{Portal password}} Nowhere", "1", ""]]
ok := RunWorkflowSteps(steps)
Put("ok", ok ? 1 : 0)
Put("done", 1)
ExitApp(0)
