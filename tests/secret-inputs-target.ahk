#Requires AutoHotkey v2.0
#SingleInstance Force
; ============================================================
;  The throwaway window tests\secret-inputs-selftest.ahk runs workflows
;  against (its own process: the engine's collect step reads it through
;  MSAA/UIA, which must never point at the suite's own process).
;
;  A Client box, a Password box, a read-only Reference box (R-1, R-2...)
;  and a Check button. Check notes what each run typed -- the client, and
;  for the password only its LENGTH and a checksum, never its text -- then
;  empties both boxes and puts the focus back in Client for the next run.
;  The notes go to the suite through TargetServe's state file.
;
;  ASCII only.
; ============================================================
#Include "%A_ScriptDir%\_target.ahk"

g := Gui("+AlwaysOnTop", "VK Secret Target")
g.SetFont("s10", "Segoe UI")
g.AddText("w240", "Client")
edClient := g.AddEdit("w240")
g.AddText("w240", "Password")
edPw := g.AddEdit("w240 Password")
g.AddText("w240", "Reference")
refNo := 1
edRef := g.AddEdit("w240 ReadOnly", "R-1")
btn := g.AddButton("w120", "Check")
notes := ""
btn.OnEvent("Click", Checked)
Checked(*) {
    global notes, refNo
    notes .= (notes != "" ? "," : "") edClient.Value ":" StrLen(edPw.Value) ":" PwSum(edPw.Value)
    edClient.Value := "", edPw.Value := ""
    refNo += 1
    edRef.Value := "R-" refNo
    try ControlFocus(edClient)
}
; A checksum of the text: enough to tell which password arrived, useless to
; read one back from.
PwSum(t) {
    s := 0
    loop parse t
        s := Mod(s + Ord(A_LoopField) * (A_Index + 7), 1000003)
    return s
}
g.Show("x480 y80")
ControlFocus(edClient)
TargetServe("secret-inputs-selftest", () => "notes=" (notes = "" ? "-" : notes) "`n", g)
