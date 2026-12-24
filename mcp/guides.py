"""The on-demand guides read_reference serves (kind 'guide').

The tool descriptions stay short; the rules a caller needs only for one kind
of job live here and are read once, when that job comes up. Each entry is
GUIDES[name] = (one-line description, text). The text starts with a short
lead saying what it covers and when to read it, then '== Title ==' sections
(the heading style of the generated library references), which is what
read_reference(name, find=...) narrows to. Each guide ends with a short
'See also' section naming the tools and guides relevant next.

Plain ASCII on purpose: the text is returned byte for byte (it rides in the
reply's 'code' field, which is exempt from path normalisation and masking).
Every guide is paid for in tokens each time it is read: say a rule once, in
the guide it belongs to, and point at it from the others.
"""

WORKFLOW_STEPS = r"""
What every create_workflow step type takes, and the rules for values,
inputs, files, commands, forms and modules. Read it before writing or
changing a workflow's steps (create_workflow, or read_workflow then
create_workflow, which replaces a same-named workflow in place).

== Fields per step type ==
Set only the fields the type uses. A step is checked when the workflow is
saved, and a bad one is named ('Step N: ...'); nothing is saved then.

  run        target - a program, file, folder or https:// URL to open
  focus      window (+ launch: the command that starts the app if its window
             isn't open yet)
  waitwin    window (+ seconds, default 10)
  wait       ms (+ ms_max: pause a random time between ms and ms_max)
  waitfor    condition + window (+ element for the element/text conditions,
             + seconds, default 10) - waits for something to HAPPEN
  text       text - the literal text to type
  keys       keys - an AutoHotkey Send string: '{Enter}', '{Tab 2}', '^s'
  fill       window + element (the input's label) + value - see Filling forms
  ask        label (+ suggestion) - asks the user for an input
  collect    label (+ element) - grabs a value and saves it to the sheet
  set        label + value - names a value for later steps
  capture    label + command (+ seconds, default 30) - see Commands
  module     module (+ seconds, default 60, at most 3600) - see Modules
  waitfile   label (+ folder, + pattern, + seconds, default 120, at most
             3600) - see Files
  renamefile file + new_name - see Files
  movefile   file + folder (+ create) - see Files
  click / dblclick / rclick
             window + element (the name on screen) [or xy]
  hover      window + element (or xy) - moves the mouse there and pauses
  drag       window + xy 'x1,y1,x2,y2' - press, travel, release
  move       window + position: left, right, top, bottom or max
  close      window
  if         window + condition (+ element for the element/text conditions)
  else       no fields - the branch run when the `if` was false
  endif      no fields - closes the `if` block

window is a window criterion: 'ahk_exe notepad.exe', 'ahk_class
CabinetWClass', or part of a title. Every type that acts on a window needs
one (a waitfor on clipboardchanged needs none).

Example steps (JSON as create_workflow takes them):
  {"type": "focus",   "window": "ahk_exe notepad.exe", "launch": "notepad.exe"}
  {"type": "waitfor", "window": "ahk_exe notepad.exe", "condition": "textvisible",
   "element": "Untitled", "seconds": 15}
  {"type": "wait",    "ms": 600, "ms_max": 1400}
  {"type": "ask",     "label": "Customer name", "suggestion": "Zebra Holdings"}
  {"type": "text",    "text": "Dear {{Customer name}},"}
  {"type": "set",     "label": "Greeting", "value": "Hi {{Customer name}}"}
  {"type": "click",   "window": "Untitled - Notepad", "element": "File"}
  {"type": "drag",    "window": "ahk_exe mspaint.exe", "xy": "100,200,400,200"}
  {"type": "collect", "label": "Order number", "element": "Order no."}

== Waiting ==
Reach for `waitfor` before `wait`. A `wait` is a guess at how long an app
takes and is wrong on a slower day; a `waitfor` carries on the moment its
condition is true and otherwise fails saying what never happened, instead of
typing into a window that was never ready. Use `wait` only for a deliberate
pause with nothing to watch. waitfor/waitwin `seconds` is how long to keep
waiting before the run stops (raise it for slow pages or big exports).

ms is whole milliseconds. With ms_max the pause is random between the two
(ms=600, ms_max=1400): use it whenever the workflow will be looped against a
website, since the same pause every pass is the easiest bot pattern to spot.

== Conditions (if and waitfor) ==
  winexists / winnotexists       is `window` open
  elementexists / elementnotexists
                                 is an element named exactly `element` in
                                 `window`
  textvisible / textnotvisible   does `element` appear anywhere in `window`
                                 as a case-insensitive substring - use these
                                 when you know the words on screen but not an
                                 element's exact name ('No matches found')
  clipboardchanged               waitfor only: waits for a copy to land (an
                                 `if` has no before-value to compare with)

Branching is optional and deterministic: an `if` runs the steps after it
only when its condition holds, an optional `else` holds the other branch,
and every `if` needs its `endif` (checked when saved):
  {"type": "if",    "window": "ahk_exe notepad.exe", "condition": "winexists"}
  {"type": "text",  "text": "already open"}
  {"type": "else"}
  {"type": "run",   "target": "notepad.exe"}
  {"type": "endif"}

== Clicking by name ==
click / dblclick / rclick / hover take `element`, the on-screen name (a
button caption, link text, a file name; dump_uia_tree shows the names).
Prefer it over `xy`: a name survives the window moving. `xy` is the
window-relative 'x,y' where the step was recorded. With a name, xy picks
which same-named element to use (the one at that spot, else the nearest);
if the name isn't found there, the step clicks only when the same name is
under the spot, otherwise it fails. Without a name, xy is the exact point.
A named step never clicks into a window in front of the element (another
program, or another window of the same app) or a point off the screen: it
waits up to 10 s, then fails. drag needs xy as 'x1,y1,x2,y2' (press and
release points, window-relative) and takes no element.

== Named values and inputs ==
Every ask label, collect label and set / capture / waitfile name can be
reused in any later step as {{Name}}: in text, keys, run targets, focus
launch commands, window criteria, element names, a fill's label and value,
set values, capture commands and the file steps' files, names and folders
(not in an ask, a module step or a name being defined). That is how one
answer reaches two places without the clipboard. Give a name WITHOUT braces
in `label`.

A {{Name}} that no step sets is an INPUT of the workflow, exactly like an
ask label: a run asks for it up front, it is a column of the inputs sheet and
of a run_workflow_batch row, and read_workflow lists it under `inputs`. The
exceptions, where an unknown name stays as written: a keys step, a capture
command, and a renamefile / movefile step's `file`.

ask: every ask is collected in dialogs BEFORE the run starts; the answer is
typed at the ask step's position. `suggestion` prefills the dialog.
collect: the value is read from the box named `element` in the ACTIVE window
(put a focus step before it), or, with no element, copied from the current
selection; it is saved under `label`, a column of the workflow's
<Base>.inputs.csv sheet: a single run appends a row; a loop fed by the sheet
fills the row that ran.
set: `value` may contain other {{names}} and built-ins, so values compose
('Hi {{First Name}}'). A set value is run-local: never written to the sheet.

Built-ins (never inputs):
  {{clipboard}}
  {{date}} 2026-03-07 (YYYY-MM-DD), {{time}} 14:05 (HH:mm, 24-hour),
  {{datetime}} 2026-03-07 14:05 - the time when the step runs
  {{date:FORMAT}} built from YYYY, YY, MMMM, MMM, MM, M, DD, D
                  ({{date:MM-DD-YYYY}}; MMMM / MMM are the month's name)
  {{downloads}}, {{documents}}, {{desktop}} - those folders' paths (not
                  quoted for you in a command line)
  {{selected_file}}, {{selected_files}} - see Selected files
  {{file_name}} - in a renamefile new_name only: the file's current name,
                  without its type

Substitution is single-pass. To TYPE literal braces, set a value that is
just '{{' (label 'Open', value '{{'), then write {{Open}}x}} to type {{x}}.

== Passwords ==
An input whose name contains "password", "passcode", "passphrase" or the
word "PIN" (case ignored) is a password. It is asked on the user's screen, in
a masked box, every run, and is never saved, logged or shown anywhere but
the box it is typed into. A workflow that needs one uses an ask step named
like 'Password' with NO suggestion (a suggestion is refused), never a typed
value. read_workflow lists them as `secret_inputs`, and a password's stored
suggestion (an older workflow may hold one) reads (hidden): send it back
empty. A set value named Password is an ordinary value. Batches:
read_reference('batch').

== Selected files ==
{{selected_file}} is the one file selected in File Explorer when the run
starts (its full path). With none selected the run refuses to start: it never
guesses. {{selected_files}} is every selected path, each in double quotes,
space-joined.

Several files selected for a workflow that uses {{selected_file}} and not
{{selected_files}}: a plain run (voice, a hotkey, or run_automation without
test / args) hands them to the loop, which asks once on the user's screen
and then runs the workflow once per file; that run records itself as
`cancelled`, meaning handed over, not that the user said no, and the loop's
own record follows ('open loop <name>' does the same). While another loop is
running it stops with a popup instead.

In a COMMAND LINE (a capture `command`, a run `target`) both always arrive
correctly quoted, whether or not you write quotes around them, so
  python "C:\tools\invoice.py" {{selected_file}}
is right for a path with spaces. Elsewhere (text, set values)
{{selected_file}} is the bare path. Any OTHER value inside a command is
inserted as it is: quote it yourself. Both come from one snapshot taken
before any step or ask dialog. When testing, run_automation's `args` stand in
for the selection.

== Files: waitfile, renamefile, movefile ==
waitfile waits for a NEW file to arrive and FINISH (no partial .crdownload,
nobody still writing it); files already there when the run started don't
count. Its full path is saved as {{label}} (label 'Download', then
file '{{Download}}' in a rename). `folder` blank = the Downloads folder.
`pattern` narrows it by NAME ('*.pdf', 'statement*.pdf'; * = any run of
characters, ? = one; case-insensitive); with a folder it must contain * or
? (to wait for one exact name, give it a *: 'Report*.pdf'). A folder can't
end in a name holding * or ?: put that in `pattern`. seconds: default 120,
at most 3600; then the run stops.

renamefile gives `file` a new NAME, never a path. Its type (.pdf) is always
kept, {{file_name}} is its current name, and {{time}} / {{datetime}} can't
be in a name (they hold a colon). movefile moves `file` into `folder`,
keeping its name. Neither ever replaces a file: on a clash a number is added
(' (2)'). A missing folder stops the run unless create=True (then every
level is made), so a mistyped client name never starts a new folder tree.

`file` is almost always a value: '{{Download}}' or '{{selected_file}}', or a
full path; one file, never {{selected_files}}. When `file` is one {{Name}},
that value follows the file through a rename or move, so a later step can
use it again (rename, then move, '{{Download}}' both times). Folders are
full paths ('C:\Scans', 'C:\Clients\{{Client}}'; {{downloads}} /
{{documents}} / {{desktop}} work too, and a folder under those is stored that
way). A value can never steer a file elsewhere: '..', '/' and wildcards from a
value are refused at run time. Each file step takes only its own fields: a
rename given `folder` (a move) is refused, not quietly done in place.

The run record holds fixed wording and the step as written, never a
resolved path. A test run really waits, renames and moves; a dry run only
logs them.

A chain - wait for a downloaded statement, name it, file it:
  {"type": "ask",        "label": "Client"}
  {"type": "waitfile",   "label": "Download", "pattern": "*.pdf", "seconds": 300}
  {"type": "renamefile", "file": "{{Download}}",
   "new_name": "{{date:YYYY-MM-DD}} {{Client}} Statement"}
  {"type": "movefile",   "file": "{{Download}}",
   "folder": "C:\\Clients\\{{Client}}", "create": true}

== Commands: capture ==
A capture step runs a cmd.exe command line hidden, from the VoiceKit folder,
and keeps its stdout (UTF-8, else the ANSI code page; trailing whitespace
trimmed) as a run-local {{label}}, never a sheet column. stderr never enters
the value. More than 1 MB of output fails the step. A nonzero exit code stops
the run, and the run record says only "Command exited with code N" (no
stderr, no filled-in command: they can carry client data). `seconds`
(default 30) and Stop Looping end its whole process tree. The command may use
{{names}}; the selection names arrive quoted for you.
  {"type": "capture", "label": "Invoice Data",
   "command": "python \"C:\\tools\\invoice.py\" {{selected_file}}", "seconds": 120}
A workflow with a capture step runs programs, so treat it like a script:
never build a command from an ask answer unless you quote it, and keep
destructive commands out of workflows. A capture runs even under dry_run.

== Filling forms: fill ==
fill finds an input by its label (its accessible name: for a web form the
field's <label>; dump_uia_tree shows it), clicks it, refuses to type unless
the keyboard focus actually landed there, types `value` and reads it back. A
box that reformats still passes (1234.5 matches 1,234.50; 123456789 matches
123-45-6789) but a different value never does. A password box is filled but
not read back.

value is REQUIRED: usually a {{Column}} of a batch row; '' clears the box on
purpose; one line only (a line break would press Enter and could submit the
form - use a text step for multi-line text). It is substituted like any
value, and a {{Name}} nothing sets is an input.

element, several inputs with one label: 'Amount#2' is the second; without #N
the first is filled (the run log says so); '##' is a literal '#'. When every
box shares one name, name the TEXT before the box instead:
  after "Insurance"                the first input after the element saying
                                   Insurance (exact name first, else the
                                   first name containing it)
  after "Insurance"#2              the 2nd input after it
  after "Deductions" > "Insurance" Insurance within Deductions: when the
                                   Deductions element contains its content (a
                                   group named after the heading) the search
                                   stays inside it and a miss fails by name
                                   instead of reaching the next section; a
                                   bare heading only orders the search (logged)
Each text in double quotes, no quote inside one. Failure reasons never
contain the value; in a batch keep values as {{Column}} so the run log shows
the placeholder, not client data.
  {"type": "fill", "window": "ahk_exe chrome.exe", "element": "Invoice total",
   "value": "{{Amount}}"}
  {"type": "fill", "window": "ahk_exe chrome.exe",
   "element": "after \"Deductions\" > \"Insurance\"", "value": "{{Insurance}}"}

== Modules: module ==
Pressing a hotkey module's key only STARTS it. A module step runs an
ISOLATED module's body and waits until it exits: exit code 0 carries on;
ExitApp(1) in the body, or an uncaught error (which ends a body this step
started with exit 3 instead of a dialog), stops the workflow; a timeout or
Stop ends its whole process tree. Name the module as list_automations shows
it (its voice phrase or name); it is stored as its bridge-map phrase and is
never substituted. Refused for a module that runs inside VoiceKit
(isolate=False: nothing can wait on it), and at run time while the same body
is already running. The run record names only the module and its exit code;
the body's error text and last BodyStatus line go to the local popup. A test
or dry run of the workflow runs the body under the same shim (VkTestMode() is
true in it; under dry_run its keystrokes are logged, not sent). A body that
stops on a stop request fails the step: it didn't finish.
  {"type": "module", "module": "send number", "seconds": 120}

== See also ==
read_workflow (inputs, secret_inputs) before changing a workflow;
read_reference('testing') to try one on a fixture; read_reference('batch')
to run it per row or as a loop; read_reference('modules') to write a body.
"""

# What a script tells the person and the caller while it runs (lib\_Common.ahk
# VkStatus / VkAlert / VkFinish, 2026-12) and where each comes back over the
# MCP (a run's record: run_automation's reply, read_job).
RUN_MESSAGES = r"""
== Progress and messages from a script ==
VkStatus("Page 3 of 7") reports progress: in a body it is the BodyStatus line
(read_module_status, list_running); on a run started over the MCP it also
overwrites status.txt in the run's folder; on a voice run of a macro it does
nothing. VkAlert(text) is a message mid-run: a MsgBox on a voice run, but on a
run started over the MCP (not a test) it shows nothing, appends the text to
alerts.txt there and returns the box's DEFAULT button, as a test run does
("Yes" for "YesNo", "No" for "YesNo Default2", "OK" with no options) - a box
takes the focus and the next Send would land in it. Nobody was asked, so
never let VkAlert's answer alone allow a destructive step: check
VkTestMode() or skip the step. VkFinish(text) is the last line: it ends the
run at once (exit code optional) and a separate process shows the box, so a
hotkey's next press starts a fresh run and closes the old box - a MsgBox at
the end of a body keeps its single-instance guard until it is clicked.
VkFinish ends the script at once (ExitApp does not unwind), so a finally
around it never runs: call it last, outside any try, with cleanup
(ExcelQuit, a lock, a temp file) before it or in OnExit. Under test=True
VkAlert and VkFinish are a logged MsgBox like any other (`dialogs`).
Over the MCP the status line comes back as `status` {text, when,
age_seconds} - in a reply whose wait ended while the run still goes, in a
test run's reply, and in read_job - and the alerts as `alerts` [{title,
text}], in order (VkFinish's message last, with "final": true). Generated
hotkey bodies end their placeholder with VkFinish.
"""

TESTING = r"""
How to try an automation without disturbing the user: quiet test runs
(run_automation test=True), dry runs (dry_run=True), fixtures, VkResult, and
what each one does NOT cover. Read it before the first test run of a session.

== The pattern ==
1. Make a fixture under %TEMP% - a sample file you created, never a client
   document, and with sample names (Smith, James, Zebra Holdings - never a
   name read off the user's lists or files). In AHK, VkFixtureDir("label")
   (lib\_Common.ahk) makes a fresh folder under %TEMP%\VoiceKit-fixtures and
   returns it in long-path form; folders it made more than 3 days ago are
   deleted on the next call. Its root argument is for VoiceKit's own
   self-tests: a root not named VoiceKit-fixtures returns "".
2. Pass it in `args` (it stands in for the File Explorer selection of a
   workflow, or is A_Args of a script).
3. run_automation(name, args=[...], test=True), and in a script report what
   to check with VkResult(value).
4. Read `ok`, and `result`, `dialogs` and the workflow's `run` report when
   they are there; never read success from exit_code.

Example - try a 'Rename Statement' workflow on a sample PDF:
  run_ahk_snippet with the code (two lines of AHK):
      DirCreate(A_Temp "\vk-fixture")
      FileAppend("sample", A_Temp "\vk-fixture\Statement Smith.pdf")
  run_automation('Rename Statement',
                 args=['%TEMP%\vk-fixture\Statement Smith.pdf'], test=True)
  check_path('%TEMP%\vk-fixture\Statement Smith.pdf')   -> gone once renamed

== test=True: a quiet run ==
MsgBox / TrayTip / InputBox / ToolTip / FileSelect / DirSelect are logged and
returned in `dialogs` instead of shown: MsgBox answers its default button
(what Enter would - a Yes default takes the Yes branch), InputBox and the
file/folder pickers are CANCELLED, and ToolTip returns a real but invisible
window. The macro's own OnError handlers run as on a voice run; an error none
of them handles comes back as `uncaught_error` (exit 3, no dialog, its OnExit
callbacks skipped). VkTestMode() is true in the macro only, not in programs
it starts: use it to skip a real side effect (sending, moving, deleting).

wait_seconds 0 means wait up to the call cap (a test run always reports); on
a timeout the run and everything it started are KILLED.

It returns ok, finished, exit_code and duration_s, plus each of these only
when it has something: result, dialogs, uncaught_error, stdout, stderr,
warnings, load_errors (exit 2 with AutoHotkey's load error), timed_out,
killed, cancelled and wait_capped. left_running lists programs it started on purpose that were
still running after a clean finish (not killed); possibly_left_running lists
COM servers such as EXCEL.EXE started during a run that timed out, which no
kill reaches. A module step's body that hit an uncaught error is reported in
module_errors, its text withheld.

== What a test run does NOT cover ==
It is quiet, not a sandbox: custom Gui windows still appear, anything the
macro Run()s in another process is untouched, and real side effects - file
writes, keystrokes, clicks, emails - still happen. A workflow's waitfile
really waits (bounded by the cap) and its renamefile / movefile really rename
and move, so give them a fixture in args. For a workflow the engine's own
popups are suppressed too: their text is withheld and `run` says what failed;
the failure popup carries only the record-safe reason and the step as
written, never resolved paths or filled-in values.

== Refused test runs ==
test=True and dry_run=True are refused for loops ('loop <name>'), Workflow
Studio, VoiceKit's own tools, a macro with a dialog-mode #Warn line, and a
workflow with inputs (ask steps or a {{Name}} no step sets: a run would ask
for them in a dialog nobody answers - test a copy whose inputs are set steps,
or check rows with run_workflow_batch(rows=..., dry_run=True)).

A workflow that takes the File Explorer selection and renames or moves files
needs a fixture in args for any run from here (plain or test: it would act
on whatever the user has selected; a dry run is allowed). Its loop is refused
even so, and so are run_workflow_batch (except a dry run, which launches
nothing) and press_hotkey on its companion hotkey.

A workflow with a renamefile or movefile step is refused a test run when any
of its waitfile steps watches Downloads, a folder written with a {{value}}
({{downloads}} / {{documents}} / {{desktop}} included, so any folder under
Documents), or a folder outside %TEMP% - a file arriving there would really
be renamed. Use dry_run=True, or a copy that watches a folder under %TEMP%.

== dry_run=True: nothing typed or clicked ==
A dry run is the same quiet run (it implies test=True) with the input
built-ins replaced (lib\DryRunShim.ahk): keystrokes, clicks, mouse moves and
control writes (Send / SendText / SendInput..., Click, MouseClick / Drag /
Move, ControlSend / Click / SetText / Focus / SetChecked / Choose* / AddItem /
DeleteItem / SetEnabled / Show / Hide / Move / SetStyle / ShowDropDown...,
EditPaste, MenuSelect) and lib\UIA.ahk's UiaSetValue / UiaInvoke / UiaFocus
are LOGGED instead of performed and returned in order as `actions`. A paste
records the clipboard it would paste; a Control* call still throws if its
control is missing. For a workflow the typed text is withheld (lengths only).

NOT covered (these really happen, if the script does them): what it Run()s,
file and clipboard writes, window commands (WinActivate, WinClose...),
PostMessage / SendMessage, and COM / DllCall it makes itself. VkDryRun() is
true in the script so it can skip those: `if VkDryRun("Summary rows 33-42, 10
lines")` also logs that text, and it comes back in `actions` as {fn:
'VkDryRun', what: ...}, so the reply says what a skipped COM write would have
done. In a workflow, waitfile /
renamefile / movefile are logged (fn + step number) and not done - nothing is
waited for, renamed or moved; a capture step's command still runs. A step
that checks an action's effect (a fill's read-back, a wait for a window) sees
the screen unchanged and may fail there. A dry run's reply names only the
items of this list that the script does (for a workflow, the steps that
really run); this paragraph is the whole list.

== Hotkey modules by name ==
test=True and dry_run=True also take an ISOLATED hotkey module's name or
phrase: its body (hotkeys\bodies\<Base>.body.ahk) runs directly under the
shim in its own folder - the way to run a body's full sequence without
touching a live document (press_hotkey runs a module for real). While the
module has a draft (draft=True on create / edit / update_hotkey_module), the
DRAFT is what runs, and the reply says draft: true. Refused for a module
running right now (its single-instance guard would end the test at once and
read as a pass) and for an isolate=False module (no script of its own).

== The result channel ==
Any run run_automation waits on returns `result` - the values the macro
passed to VkResult(value) (lib\_Common.ahk: text, numbers, Arrays, Maps), in
order - and its `stdout` (FileAppend(x, "*")) and `stderr` (FileAppend(x,
"**")), each when non-empty. VkResult is a no-op in a voice run. The channel
is the launched macro's alone: a macro or program it Run()s inherits the
variables, but VkResult / VkTestMode ignore them there. Don't use
FileAppend(x, "*") as a script's only output: a voice-launched macro has no
stdout.
""" + RUN_MESSAGES + r"""
== Waiting on a real run ==
Without test, run_automation drives the real desktop like the user saying
'open <name>', in the macro's own folder (relative paths resolve there). A
failing workflow step stops with a popup on the user's screen naming it.
wait_seconds 0 starts it and returns; above 0 it waits (up to the cap) and,
for a workflow, reports ok, outcome, the failing step and why. Every launch
from here leaves a record (read_job() lists it, and the activity log has an
'mcp run' line): a run that hasn't finished when the call returns comes with
job_id. A run still going when the wait ends keeps running; still_running
names its processes, `status` / `alerts` say how far it got, and `dialog`
the box it waits on (a workflow's popup text is withheld: `run` says what
failed). read_job(job_id) reports how it ends; stop_job(job_id) ends it:
grace_s first asks it to close (its OnExit runs), then it and the
AutoHotkey scripts it started are ended - any other program it opened (an
Excel, a Notepad) is left running and listed in left_running. Workflow
Studio, VoiceKit itself and its windows (Home, New Automation...), and
another run's scripts are never stopped this way (left_running: reason). A
test or dry run with background=True returns job_id at once and read_job
returns the same report once it ends (its lifetime: wait_seconds, or 600 s).

== See also ==
check_path to confirm what a run did to a fixture; read_job / list_processes
for what is still running; read_reference('batch') for rows of inputs;
read_reference('modules') for VkResult in a body.
"""

BATCH = r"""
Running a workflow once per row - run_workflow_batch from rows you pass or
from a CSV / Excel range - and its loop, and reading the results back. Read
it before the first batch or loop, and before mapping a spreadsheet's
columns.

== What a batch is ==
run_workflow_batch runs a workflow once per row of inputs: the programmatic
version of its loop, with no dialogs ('do X for each of these'). It drives
the real desktop and stops by itself after the last row; the floating Stop
Looping bar (or Ctrl+Alt+Shift+X) lets the user end it early, and a failing
step stops the batch. Only one loop or batch runs at a time: a new one is
refused while another is running (poll read_workflow_sheet's loop_running
first), because a second launch would cut the first short.

The workflow's inputs are its ask labels plus every {{Name}} no step sets;
read_workflow returns them as `inputs`.

== A loop ==
run_automation('loop <name>') starts the workflow's own loop, as the user's
'open loop <name>' does. A workflow with inputs first shows a chooser on
the user's screen (its inputs sheet, a CSV, typed rows, or ask every pass).
Fed rows, it stops after the last one; with several files selected, a
{{selected_file}} workflow runs once per file and ends. Otherwise it
REPEATS UNTIL THE USER STOPS IT (Stop Looping / Ctrl+Alt+Shift+X) or a step
fails. Start a loop only when the user asks for one; for rows you have, use
run_workflow_batch.

== Rows you pass ==
rows: one object per pass, keys = the workflow's inputs (case-insensitive),
values = that pass's answers. Every row must answer every input except a
password, and a row whose answers are all blank is refused. dry_run=True
checks the rows the same way and launches nothing: it reports passes,
each_row_answers and ignored_keys (keys that answer no input - a typo).

== Rows from a file ==
source: the full path of a .csv / .tsv / .txt or .xlsx / .xlsm
(%USERPROFILE%\... and %TEMP%\... forms are fine). It is never written to.
Save an open workbook first: the last SAVED version is what is read.
  sheet       xlsx only: the tab (default: the active tab); cell_range may
              carry it too, as 'Invoices!A2:C40'
  cell_range  'A2:C40', 'A2:C' (row 2 down to the last used row), 'A:C'
              (every row); default the whole used area. Row numbers are sheet
              rows (CSV: record numbers)
  header      True (default): the FIRST row of the range holds the headers.
              False: no header - map every input with 'col:X' or a number
  columns     input -> source column: a header name (case-insensitive),
              'col:C' (a letter) or a number (A = 1). An input left out
              matches a header of the same name
  require     inputs whose cell must be filled - a row with any blank is
              skipped (['Amount'])
  skip_if_filled
              columns (header, 'col:B' or a number) that mark a row as done -
              a row with any of them filled is skipped (['col:B'])
  skip_blank  True (default): skip rows whose mapped cells are all blank
  date_format xlsx date cells: a strftime pattern ('%m/%d/%Y'); default ISO
              YYYY-MM-DD
  dry_run     True: map, filter and report - including a preview of the
              first rows' VALUES (preview_rows, default 10, at most 50) -
              and launch nothing. Do this first.

Every skip happens before launch, so pass N is the Nth row kept, and the
reply says which sheet rows ran (pass_rows), which were skipped and why (by
row number), which column each input read (columns), the file's
source_modified time, and next_cell_range / resume_with for the next call.

== Example: Invoices.xlsx ==
A 'Send Amount' workflow whose inputs are Amount and Label, fed from the
Invoices tab where A = amount, B = a 'done' mark, C = label, headers in row 3:
  run_workflow_batch('Send Amount',
      source='%USERPROFILE%\Documents\Invoices.xlsx', sheet='Invoices',
      cell_range='A3:C', columns={'Amount': 'col:A', 'Label': 'col:C'},
      require=['Amount'], skip_if_filled=['col:B'], dry_run=True)
Check the preview and the skipped rows, then send the same call with
dry_run=False.

== Values ==
CSV text passes exactly as written (00123 keeps its zeros). A CSV is read as
UTF-8 (BOM or not), else Windows-1252; ',' vs ';' vs tab is detected from the
first line holding one. An xlsx cell passes its stored value, not the
displayed format: integers without .0 (7, not 7.0), floats at Excel's
15-digit precision (1234.5, never 1234.4999...; '$1,234.50' arrives as
1234.5, '25%' as 0.25); a number formatted '00000' keeps its zeros; dates are
YYYY-MM-DD unless date_format says otherwise. A cell holding an Excel error
(#N/A, #REF!, ...) refuses the whole batch, naming its row. Only a dry run's
preview shows cell values - they are client data.

Known limits: rows hidden by an Excel filter are still read (use require /
skip_if_filled / a range instead), a formula Excel never calculated reads as
blank. xlsx needs openpyxl (installed by Setup-MCP.bat; a CSV never needs
it).

== Passwords ==
A password input (read_workflow's `secret_inputs`: a name with password,
passcode, passphrase or the word PIN) never goes through a batch, because the
batch is written to a file. Leave it out of `rows` (a row that gives it a
value is refused, naming the input and the row, never the value). A source
file's password column is never mapped or read: `columns`, `require` or
`skip_if_filled` naming one is refused. Before the first row the loop asks
the user for it once, on their screen, in a masked box, and waits for the
answer: the reply names it under `asks_on_screen` (with `asks_note`), so
`finished: false` then means it is waiting for the user. Only the workflow's
own inputs sheet, which the user fills in by hand, can carry a password per
row; the loop reads that column itself, nothing is asked when every row has
one, and a dry run's preview shows (hidden) for a filled cell. A workflow
whose only input is a password has nothing a batch can feed: run its loop
instead.

== Refused batches ==
A workflow that takes the File Explorer selection and renames or moves files
is refused (every pass would act on whatever the user has selected); a dry
run, which launches nothing, is still allowed. Test it on a
fixture instead: read_reference('testing'), Refused test runs.

== Waiting and results ==
wait_seconds 0 (default) is fire-and-forget; above 0 the call waits (up to
the cap) for the whole batch and reports what the run actually did: ok,
outcome, the failing step's number, description and reason, passes done vs
planned, and a step-by-step trace. Never read success from exit_code. For a
longer batch pass 0, then poll read_workflow_sheet: loop_running=False means
it is done and any collected values are final.

Where collected values (collect steps) land: with the workflow's own inputs
sheet (workflows\<Base>.inputs.csv) as source, beside each row in that sheet;
any other source, appended to that sheet as new rows (inputs used + values
collected). The source file is never written. Read them back with
read_workflow_sheet: it returns the newest rows (`rows`, default 50;
rows_total counts them all) of the inputs sheet and of the results overflow
file when there is one, loop_running, and last_run (outcome, failing step and
reason, passes done) when the workflow has a run record; an empty sheet gets
a note telling never-ran from failed from ran-but-collected-nothing. A column
whose header names a password keeps its place in `columns`, but each filled
cell reads (hidden) (`hidden_columns` lists them).

== See also ==
read_workflow (inputs, secret_inputs) before the first batch;
read_workflow_sheet for results; read_reference('workflow-steps') for collect
and the input rule; read_reference('privacy') for a masked source path.
"""

MODULES = r"""
Writing and changing code: hotkey modules (create / read / edit / update),
launch macros with code, what each kind of code #Includes, running a
module's functions from run_ahk_snippet, and a module's own Python. Read it
before writing a body or a macro's ahk_body.

== Kinds of code and what they include ==
- run_ahk_snippet code gets lib\_Common.ahk, lib\Browser.ahk (with
  lib\UIA.ahk and lib\Clip.ahk), lib\ExplorerSel.ahk and Out(value).
- A hotkey module body (isolate=True, the default) and a
  create_launch_macro(ahk_body=...) macro #Include lib\_Common.ahk.
- An isolate=False module runs inside VoiceKit.ahk: it sees that process's
  _Common.ahk, Theme.ahk and every other module.
- A hand-written macro includes what its source says.
Names those includes define are taken at the top level of your code (the
session instructions list them); inside a function any local name is fine.

Every script is load-checked before it is kept: if it fails - a load
WARNING counts as a failure - nothing changes (an edit or replace is rolled
back byte for byte, and edits check a copy first). Code that assigns a
string or number to `base` (obj.base := "x", {base: "x"}) is refused too:
`base` is every object's prototype and that fails at run time.

== Hotkey modules ==
create_hotkey_module binds code to Ctrl+Alt+Shift+<key> (registered in
bridge-map.txt) and reloads VoiceKit so the key is live. `key` asks for a
specific free key - one character; the symbols [ ] ; ' , . / - = \ are
allowed (get_bridge_map lists free keys); only honoured when creating.

isolate=True (default, recommended): the body lands in
hotkeys\bodies\<Base>.body.ahk and runs as its own process on each press;
hotkeys\<Base>.ahk is just the key binding the master loads. A crash in the
body ends one short-lived process instead of every hotkey and snippet the
user owns. Set isolate=False ONLY when the module must keep state between
presses (a toggle with a variable that has to persist). isolate=False code
is load-checked on its own and then again inside VoiceKit on the reload: if
it clashes with something loaded there (a function or hotkey another file
defines), it is rolled back and the call fails with the load error.

Only a brand-new module returns voice_pairing steps - the one-time Voice
Access setup the user does by hand; their last line says how to change the
spoken phrase later. Returns body_sha256: pass it as expected_sha256 on the
first edit, no read needed.

== Changing a module ==
Never delete and recreate a module, and never invent a near-identical name
to get around a collision: the Voice Access pairing was made by hand and
can't be recreated. Read first (read_hotkey_module: for an isolated module,
the body that actually runs), then:
- edit_hotkey_module: exact-match splices (old_string/new_string, or
  edits=[...] when several changes only load together - one load check).
  The reply is only the new body_sha256. Undo =
  update_hotkey_module(name, restore="previous").
- update_hotkey_module: the whole file, written verbatim (UTF-8, LF). For an
  isolated module keep its #Include and BodySingleInstance lines. An
  in-process module's code must still define its registered combo - a
  '^!+<key>::' hotkey line (any modifier order) or a Hotkey("^!+<key>", ...)
  call outside a comment - or the write is refused.
- create_hotkey_module with an EXISTING name replaces the module in place but
  wraps ahk_body in a fresh generated header: it is for regenerating from a
  bare body. Never feed read_hotkey_module's output to it (that nests a
  second header). A replace keeps the key, adds no duplicate registry line,
  switches a quarantined #Include back on, and does not echo the old code:
  it reports previous_body_sha256.
Saved versions: every edit, update and replace keeps the file it overwrote
(the last 10; the same text once). read_hotkey_module(name, version='list')
lists them (id, saved, chars), version='previous' or an id reads one, and
update_hotkey_module(name, restore='<id>') puts it back through the same load
check, keeping what it replaces (so a restore can be undone too). The ids are
the start of body_sha256. An update whose code equals the file is no write
(unchanged). A version goes back only into the kind of file it came from:
after a replace that switched isolate, the old version is read with
version=, and recreating with the old isolate setting brings that kind back.
They live in logs\module-backups\<Base>\ (macros:
logs\macro-backups\<Base>\), never shipped; a delete moves them into its
kept copy (logs\deleted\, 30 days). A delete moves everything or nothing: a
file held open refuses it with nothing deleted.
A big file in parts: part='outline' (functions, classes, hotkeys, #Includes
with their lines), part='120-180' (at most 400 lines and 20,000 characters),
part='find:Excel' (each line holding it, 3 lines around; a line over 2,000
characters shows its start), or part='<FunctionName>' (with its comment
block; part='fn:Outline' for one named like a part word). A cut part says
what was cut in its note. code / hits are the file's own text, so a piece can
be an old_string; body_sha256 is still the WHOLE file's, so expected_sha256 works
after a part read. The same part= and version= work on read_macro_source.
expected_sha256 on an edit or update makes it refuse when someone else
changed the file since you read it. body_sha256 / source_sha256 hash the
TEXT, not the file's bytes: the decoded text without its BOM, CRLF turned
into LF, encoded as UTF-8 - so sha256 of the file on disk differs when it has
a BOM or CRLF endings, which is not an outside edit. An isolated body is live on the next
press with no reload; an in-process module reloads VoiceKit (and is rolled
back if VoiceKit won't load with it).
A create, edit or update reply may carry `warnings` (advice; the code is
saved): a local named like the function or class it calls (s := S(v),
gui := Gui(), a parameter max with Max(...) - inside a function an assigned
name is a local, so the call reaches the variable and fails at run time),
one variable assigned in two casings (rb / rB are one variable), base: in an
object literal. An edit reports only warnings its change added.

== Drafts: try a change before a key press runs it ==
An isolated module's change is live on the next press. To try it first,
pass draft=True: create_hotkey_module, edit_hotkey_module and
update_hotkey_module then write hotkeys\bodies\<Base>.draft.ahk and leave
the body alone (a new module gets its key, with a placeholder body that says
it isn't switched on yet and exits with code 4, so a workflow's module step
using it stops). An isolate=False replace is refused while a draft exists
(switch it in or discard it first). The reply has draft_sha256, which the next
draft=True call's expected_sha256 is checked against; the first draft edit
starts from a copy of the body. A press and a workflow's module step always
run the body; run_automation(test=True / dry_run=True) and
run_ahk_snippet(include_module=) run the draft while there is one (draft:
true in the reply). read_hotkey_module(version='draft') reads it, and
list_automations / read_hotkey_module say has_draft. enable_module(name)
makes the draft the body (load-checked; the body it replaces is a saved
version, so update_hotkey_module(name, restore='previous') undoes it);
enable_module(name, discard=True) deletes the draft. Isolated modules only.

== Long-running bodies ==
Report progress with BodyStatus("<Base>", "msg") (lib\_Common.ahk; generated
bodies include it): the home window, list_automations and read_module_status
show the latest line. A long LOOP should check BodyStopRequested("<Base>")
each pass so stop_module can end it cleanly (it drops the stop flag, waits
grace_s - default 5 - then force-kills only that module's own processes).
VkStatus(text) writes the same line without the base, and VkFinish(text)
ends a body with a final message that frees its key at once (a MsgBox at
the end holds it until clicked). It does not unwind, so a finally around it
never runs: call it last, outside any try, with cleanup before it or in
OnExit (read_reference('testing'), Progress and messages).
BodySingleInstance keeps one instance per module. list_running
shows which bodies are executing; read_module_status says whether one is
alive and how far in, and a body sitting on a dialog (AutoHotkey's error
dialog above all: its key is ignored meanwhile) carries 'dialog'.

press_hotkey presses a module's registered combo for real; it needs the
VoiceKit master running.

== A module a workflow waits on ==
A workflow's `module` step waits for the body: exit code 0 means it worked,
so end with ExitApp(1) when it failed, or the workflow carries on
(read_reference('workflow-steps'), section Modules).

== Library helpers ==
A body #Includes them by paths relative to its file:
  ..\..\lib\_Common.ahk  progress (BodyStatus, VkStatus), alerts and the
                         final message (VkAlert, VkFinish), BodyStopRequested,
                         BodySingleInstance, VkResult, VkTestMode, VkDryRun,
                         VkFixtureDir, VkPythonExe, VkLongPath, EnsureDir, Log
  ..\..\lib\UIA.ahk      UI Automation - the eyes on modern apps (browsers
                         publish nothing over MSAA)
  ..\..\lib\Browser.ahk  keyboard-driven browser helpers: verify the domain
                         before typing, grab page text, type and read back
  ..\..\lib\Excel.ahk    Excel over COM: attach, pick a workbook by name,
                         retry while busy, ranges as rows, a hidden instance
Full signatures and contracts: read_reference('common') / ('uia') /
('browser') / ('excel') (find='...' for part of one, brief=True for one line
per function). For a scraping job start from read_reference('web-scrape')
rather than writing the walk / capture / dedupe / resume machinery again; a
table read in place, pages turned in the app: read_reference('web-table').

A_Temp can be an 8.3 short path on a PC (C:\Users\ABCDEF~1\...):
A_LoopFileFullPath expands it and A_LoopFilePath doesn't, so two spellings of
one folder compare unequal. Compare paths through VkLongPath(p); VkFixtureDir
and VkPythonExe return the long form already.

Contracts that bite: UiaRect returns an OBJECT {x,y,w,h}, or "" when the
element has no rectangle (offscreen or virtualized) - check IsObject()
before member access. The click helpers scroll a rect-less target into view
first and on false say why in an optional &why out-param - check it instead
of assuming the click landed. Every find takes a trailing optional &why.
Web pages VIRTUALIZE: only content near the viewport is in the tree, so a
miss may mean scroll it into view or navigate by URL. inspect_focus and
dump_uia_tree show the real names before you write a find. A browser's dump
starts at the page (include_browser_ui=True adds its tabs, toolbars and
bookmarks); named_only, control_types and start_line (a cut dump's
next_line) narrow or continue the listing without changing the walk or the
fingerprint. show='values' adds each element's value - page content, sent as
it is (masking covers only paths in it); show='lengths' prints every value
and every name as [N chars], the window title and the root included, except
the names of Button, SplitButton, MenuItem, Menu, MenuBar, ToolBar,
CheckBox, RadioButton, Header, HeaderItem and ScrollBar (a program's own
captions; a tab or an input is a length). It hides content, not structure:
types, automation ids and those captions stay (a web page's ids and a
column header can carry record data), and name_filter / root_name are
refused with it. Excel's
grid shows cell addresses only: read cells over COM (read_reference('excel')).

== Launch macros with code ==
create_launch_macro(name, ahk_body=...) writes a standalone script with a
Start Menu entry ('open <name>'); `opens` is the no-code form for opening an
app, file, folder or URL. An existing name is refused: change a macro with
read_macro_source then edit_macro / update_macro (source_sha256 is their
expected_sha256; undo is update_macro(name, restore='previous'): Saved
versions, above).

A script that acts on the files the user selected in File Explorer takes
them like this, so it can be tested on a fixture through
run_automation(args=[...]) without touching the user's windows:
  #Include "%A_ScriptDir%\..\lib\ExplorerSel.ahk"
  files := A_Args.Length ? A_Args : ExplorerSelectedFiles()
ExplorerSelectedFiles() returns full paths from the ACTIVE tab of the
front-most Explorer window ([] if none): insist on the count you need rather
than taking files[1] of several.

The file create_launch_macro writes is this header, a blank line, then
ahk_body from line 10 (a load error's line minus 9 is ahk_body's line):
  #Requires AutoHotkey v2.0
  #SingleInstance Force
  ; ============================================================
  ;  <Name>   (created <date>, via MCP)
  ;  Trigger by voice:  "open <Name>"
  ;  Runs top to bottom, then exits.
  ; ============================================================
  #Include "%A_ScriptDir%\..\lib\_Common.ahk"
Put more #Include lines at the top of ahk_body, from the same folder:
UIA.ahk, Browser.ahk (with UIA and Clip), Clip.ahk, ExplorerSel.ahk,
Json.ahk, Acc.ahk, Excel.ahk, Workflow.ahk; Theme.ahk then AI.ahk only in
that order; never TestShim.ahk or DryRunShim.ahk (the test runs load them).
- Arguments: run_automation(args=['sheet=%TEMP%\x.csv', ...]) arrives as
  A_Args; parse name=value pairs. %TEMP%, %USERPROFILE% and privacy tokens
  are expanded anywhere inside an argument, so a name=value pair works.
- Python: py := VkPythonExe('<env>') (ensure_python_env makes it), never a
  hard-coded python path.
- Logs: Log(A_ScriptDir "\..", text) appends to logs\created.log
  (read_log('activity')); progress and messages: VkStatus / VkAlert /
  VkFinish (read_reference('testing'), Progress and messages).
- A helper script the macro runs (a Python worker) is the macro's own
  business: no VoiceKit tool reads, edits, backs up or deletes it.
- File writes, COM calls (Excel), Run and DllCall are not intercepted by
  test=True or dry_run=True: gate each with `if VkDryRun("what it would
  write")` / `if VkTestMode()`.

VkResult(value) hands a value back to run_automation (`result`); VkTestMode()
is true under test=True, so skip the real side effect there
(read_reference('testing'), The result channel).

== Calling a module's functions from a snippet ==
run_ahk_snippet(code, include_module='<module name>') includes that module's
FUNCTIONS and CLASSES (the isolated body - its draft while it has one - or
the module file of an isolate=False module), so code can call them without
its startup code running. A macro's name works too (a launch macro with
code, or a tool): its own file, with A_ScriptDir its macros\ folder, and the
reply's included_module says kind: macro. A workflow stub, an AI action and
a no-code opener are refused (nothing in them is code to try). Everything else in it - top-level statements, hotkeys, labels,
directives - becomes a blank line (line numbers stay the real file's; an
error in it names the real file and line). Globals its top-level code would
set are unset: the reply's included_module lists them (unset_globals) -
assign them in your code first. Class static initializers still run at load
(static_initializers). A_ScriptDir / A_ScriptFullPath / A_ScriptName /
A_LineFile in its code are the REAL body's, so a path built from them points
where the body's does (a write lands there too); A_WorkingDir is a temp
folder, and VoiceKit's own library functions see the snippet, not the body,
as the running script. Files it #Includes (included_module's includes) come
in whole: their top-level code runs. included_module gives counts (functions,
classes): part='outline' of read_hotkey_module / read_macro_source names
them. There is no
whole-file mode: that would run the automation. Call read-only functions
first.

Snippet errors never vanish: an uncaught runtime error exits 3 with the
message and failing snippet line in 'output' (in sequence with your Out()
lines) and in 'errors' - one raised in an included module or a library
names its file and line, then 'called from snippet line N'; a syntax error exits 2 with the load error in
'errors'. A name clash or a v1-style "" quote gets a 'Hint:' line naming the
cause (which library defines the name). Out() takes ANY value: objects print
their properties, and a caught error (Out(e) in a catch) prints its type,
message, extra, the line it names (snippet line N for your code, the real
file and line for an included module) and up to 8 lines of its stack. The process exits when the code finishes, so hotkeys,
timers and GUIs don't persist.

== Python for a module ==
ensure_python_env(env, packages) makes (or reuses) a virtual environment at
<VoiceKit>\tools\python\<env>\ from the interpreter this server runs on and
pip-installs the specs (a name with optional [extras] and version
specifiers: 'pypdf', 'pypdf>=5'; URLs, paths, VCS links, markers and pip
options are refused). In a body: py := VkPythonExe('<env>') ("" when the
environment is missing), then RunWait the script with it. Details of the
install job: read_reference('processes'). Installing runs code from the
package index with the user's privileges - install only what the task needs.

== See also ==
read_reference('uia') / ('browser') with find= for signatures;
read_reference('testing') to try a body (dry_run=True by name);
inspect_focus / dump_uia_tree for element names; get_bridge_map for keys.
"""

PRIVACY = r"""
How paths and names appear in replies (%USERPROFILE%, %TEMP%, <dir#..> /
<file#..> tokens), how to pass them back, and how to see a real name when
you must (reveal, unmask, check_path). Read it when a reply shows tokens or
before acting on a masked path.

== What you see ==
Every reply shows the user's profile folder as %USERPROFILE% and the temp
folder as %TEMP% (in AHK code: EnvGet("USERPROFILE") / A_Temp). Privacy
masking is on by default: file and folder names under the profile are
replaced by stable tokens that keep the extension:
  %USERPROFILE%\Documents\<dir#1c2e>\<dir#9b07>\<file#3a9f>.pdf
The same name always gets the same token, across calls and restarts, so you
can still say 'page 7 of <file#3a9f>.pdf failed'.

What stays readable: the well-known profile folders (Desktop, Documents,
Downloads, Pictures, Videos, Music, OneDrive and its Desktop / Documents,
AppData and its Local / Roaming / Temp / Programs), the VoiceKit folder and
everything in it (automation names), the Voice Macros Start Menu folder,
Python and program folders, and VoiceKit's own temp folders (background
jobs, test runs, run_ahk_snippet's vk-snippet-..., the UIA probe's). Everything
else under the profile - %TEMP% included - is masked, and so are folders the
user listed in MaskRoots and redirected Desktop / Documents / ... folders
outside the profile. A name masked as part of a path is also masked where it
appears on its own in the same reply (not a one-word key before '=' that a
path or quoted value follows, and not inside a readable path). Status lines,
log lines, alerts and dialog text also have each file name with an extension
masked ('Pasted <file#3a9f>.xlsx'; 'Saved Smith, Jane.pdf' becomes 'Saved
<file#..>.pdf'): the name runs back from the extension to a delimiter (| = >
a tab, a quote, a path separator, ': ') and starts after the last word like
Wrote, Saved or 'written to'. A window title (inspect_focus, dump_uia_tree)
has its document part masked when an app name follows its last ' - '
('<file#3a9f> - Excel'; pass it back as dump_uia_tree's window as shown); a
File Explorer title and a page dump's root page title are masked whole; any
other title (no app part, or an AutoHotkey window) only has its file names
with an extension masked.

== Passing paths back ==
Pass a path or token back exactly as shown, as an ARGUMENT of a tool that
acts on it now: run_automation args, run_workflow_batch rows and source (a
read_workflow_sheet row handed back as shown), check_path, run_process exe /
args / cwd, and quoted strings in run_ahk_snippet code. It is expanded to
the real name on this PC, locally. An unknown token is an error, never a
guess.

In run_ahk_snippet a masked path is expanded only INSIDE a quoted string
("%USERPROFILE%\Documents\<dir#1c2e>\<file#3a9f>.pdf"); a token outside a
string literal is refused.

Never write a token into saved code or saved workflow steps. The read tools
return what was saved verbatim, unmasked: a token in saved code, a prompt, a
snippet or a step's text (a renamefile new_name included) is refused, and in
a step's path field (run target, focus launch, capture command, a file step's
file or folder) or create_launch_macro(opens=) it is stored as the REAL path,
which read_workflow / read_macro_source then show in clear. Instead keep the
client part a value - a {{Client}} input ('C:\Clients\{{Client}}'),
{{selected_file}}, a waitfile's {{name}} - or let the user pick the folder
(in the Studio, or by selecting the file in File Explorer).

== check_path: does it exist? ==
check_path(path) answers without revealing any name (not audited): exists,
kind ('file' / 'dir' / 'missing', or 'unresolved' when a token in it won't
expand), size and modified for a file, items for a folder (counted up to
10 000), and tokens_resolved / unknown_tokens. It splits the two cases a bare
"doesn't exist" can't: a token this PC never issued (unknown_tokens lists it
- re-read the listing that showed the path) versus a path that expanded but
has nothing there (moved, renamed, deleted) - then deepest_existing is the
longest part that still exists and missing_part the first part that doesn't
(both masked). The "isn't there" errors of run_automation (workflow args),
run_workflow_batch (source) and run_process (exe, cwd) say which case it is
too.

== reveal and unmask: when you need the real name ==
You rarely need either: pass tokens back as they are. reveal(token) returns
the real name behind one token or a whole masked path - call it only when
you must read the name itself (to tell the user which file failed). Each
reveal is logged locally (token and time, never the name). <ssn#..> /
<ein#..> tokens (strict mode) are one-way and refused.

To read names where they appear in a run's output, run_ahk_snippet,
run_process and read_job take unmask=[...]: the tokens to show in CLEAR in
this one answer - a list of tokens exactly as a response showed them
(['<file#3a9f>', '<dir#1c2e>']) or whole masked paths (every token in one
counts). Everything else stays masked; the reply's 'unmasked' lists the
tokens shown and 'unmask_unused' any not in the answer. An unknown or
one-way token refuses the call before anything runs. Each use is audited in
logs\privacy-audit.log (tool + tokens, never names). unmask=True (everything
in clear) is refused unless the user set [Privacy] AllowBlanketUnmask=1 in
logs\settings.ini.

== Settings (the user's, not a tool's) ==
No tool can change these; only the user, in VoiceKit's settings or
logs\settings.ini:
  [Privacy] Mode = paths (default) | strict | off
  [Privacy] MaskRoots = extra folders whose contents are masked, ;-separated
  [Privacy] AllowBlanketUnmask = 1 allows unmask=True (default 0)
strict adds SSN (123-45-6789) and EIN (12-3456789) masking, plus nine bare
digits right after an SSN / TIN / EIN / Social Security / Tax ID label; they
become <ssn#..> / <ein#..> tokens that can never be revealed or expanded.
off keeps only the %USERPROFILE% / %TEMP% normalisation.

== What masking is not ==
It stops INCIDENTAL leakage - paths in listings, errors, logs, snippet
output, file names with an extension in status / log / alert / dialog text,
the document part of a window title. It is not data-loss prevention: text a
snippet deliberately Out()s (a document's contents), program output,
VkResult values, page and UIA text other than window and page titles (an
inspect_focus / dump_uia_tree of a client's form, its show='values'
included - dump with show='lengths' to see
the structure with names and values as [N chars]; it hides content, not
structure: types, automation ids and the names of buttons, menus, check
boxes, radio buttons, headers and scroll bars stay), sheet cells
(read_workflow_sheet, a batch dry run's preview) and dialog text other than
its file names are sent as they are (apart from paths in them and, in strict
mode, the ID patterns; strict mode also sends a script's message box or
VkAlert text as its length only). Names that never appear in a path - 'Done: Smith
John' in a status line, a figure in a dialog - are not caught, nor a file
name whose extension starts with a digit ('.7z'). A window title is masked
only as far as its shape tells: a title with no app part and no extension
('Smith John' in a viewer), or one whose app uses another separator ('Smith
John | Portal'), is sent as it is unless the same name was masked elsewhere
in the reply; a long app part masks the whole title. A one-word name found
all lowercase ('zephyr', a technical folder) is masked on its own only in
that spelling or in ALL CAPS, so a client folder typed all in lowercase
('jamesltd') leaves 'Jamesltd' in prose; one found Capitalised or in capitals is
masked in any case. An everyday word ('out', 'index', 'Final') or an
automation's own name is never masked on its own - its path occurrences stay
tokens. A word a status line puts before a file name ('Wrote', 'written to')
starts the masked part, so a file name holding such a word keeps only what
follows it masked, and words before the name that are not such a word are
masked with it ('Saved 3 files to Smith Jane.pdf' becomes 'Saved
<file#..>.pdf'). The
authored source the read tools return (read_macro_source,
read_hotkey_module, read_workflow, read_ai_prompt, read_reference) is never
touched at all, so don't hard-code client names in automations. A path
wrapped onto a second line is masked only up to the line break. Passwords
are never taken, read back or logged by any tool.

== See also ==
check_path before acting on a masked path; reveal only to tell the user a
name; read_reference('batch') for a masked source file.
"""

PROCESSES = r"""
Running programs from the server: run_process (foreground and background
jobs), read_job, stop_job, list_processes, and how the call cap and
cancellation end what a call started. Read it before running a program, or
anything that may take longer than one call.

== The call cap ==
No call blocks longer than the server's cap: 50 s unless the user set [MCP]
MaxWaitSeconds (5 to 230) in logs\settings.ini. Each waiting parameter's
description states the number in use; a larger value is clamped and the reply
says so (timeout_capped / wait_capped / grace_capped). Longer work:
run_process(background=True) + read_job, or a fire-and-forget run you poll.
When a call is cancelled or times out, the processes it started (a snippet,
run_process, the UIA probe) are ended with their whole tree. An
ensure_python_env install is ended only on a cancel: if it outlasts the wait
it carries on as a background job (job_id). The user's own automations
(run_automation, press_hotkey, loops, batches) are never put in a job and
keep running.

== run_process: foreground ==
run_process(exe, args) runs a program directly - no shell, no AutoHotkey,
no quoting layers. Use it instead of a run_ahk_snippet that wraps
'cmd /c python ...' in an AHK string.
  exe      a name found on PATH ('python', 'git', 'ffmpeg') or a full path
           to an .exe (%USERPROFILE% / %TEMP% forms and tokens accepted).
           .bat / .cmd / .ps1 / .py are refused with the explicit form:
           exe='cmd.exe', args=['/d', '/c', 'x.bat']
  args     one list entry per argument - an argv list, NO shell: spaces,
           quotes and & need no escaping, nothing is redirected or piped. An
           argument may span lines (python -c with multi-line code), except
           for cmd.exe: there an argument with a line break is refused (cmd
           would silently drop the rest)
  cwd      working folder (full path); default %TEMP% (a background job: its
           own folder)
  timeout_s  default 30; 0 = up to the cap
  stdin    text fed to standard input (UTF-8); default empty, so a program
           waiting for input gets end-of-file, never a hang
  env      variables set (or, with null, removed) on top of the server's;
           values are never echoed back. PYTHONIOENCODING=utf-8 and
           PYTHONUNBUFFERED=1 are set unless present or named here

It blocks until the program exits or timeout_s, then returns exit_code,
stdout, stderr (decoded as UTF-8, else the console code page; line endings
as \n; each capped at 100 KB - the first and last 50 KB around a '... N bytes
omitted ...' line, with *_truncated saying so; an empty stderr is left out),
timed_out, killed (pid + image of every process ended, when any was) and
duration_s. It runs hidden in a Windows
job object: on a timeout or a cancelled request the program AND every
process it started are ended, and so is anything it leaves running when it
exits. Not reached: a COM server it drives (Excel.Application from win32com,
New-Object -ComObject) or an app it hands work to through the shell -
Windows starts those itself, outside the job. After a timeout such COM
servers are listed in possibly_left_running (never killed: one could be the
user's); check list_processes before re-running on the same file.

Output is masked like every reply; unmask=[tokens] shows just those names
(read_reference('privacy')). It runs real programs with the user's
privileges - as powerful as run_ahk_snippet.

== Background jobs ==
background=True starts the program as a JOB and returns job_id at once:
stdout / stderr go to files in %TEMP%\VoiceKit\jobs\<id>\, timeout_s is its
maximum lifetime (default 3600 s; 0 = no limit). A job outlives this server
(its exit code is then unknown). While a job's program runs the PC doesn't go
to sleep on its own - with no limit, until it ends or stop_job; what it leaves
running doesn't hold it (a closed lid or Start > Sleep still sleeps it; after
a server restart that hold is gone). Finished job folders are pruned after 7 days (at
most 50 kept, and 100 run records besides: run_automation launches and
background test runs and snippets share the folder and read_job).
  read_job(job_id)   state (running / exited / killed - its lifetime ran out
                     - / stopped; exiting in the instant it ends: read
                     again), exit code, duration, the tail of stdout and
                     stderr (tail_lines, default 50, at most 500) with their
                     sizes, and any processes it left running. Returns at
                     once: poll it instead of blocking. No job_id = a brief
                     list of every job, newest first.
  stop_job(job_id)   ends the job's whole process tree (grace_s: wait for it
                     to finish first, default 0) and reports what was killed;
                     also ends processes a finished job left running. After a
                     server restart it falls back to taskkill /T from the
                     job's pid, checked against the start time so a reused
                     pid is never hit.
Example:
  run_process('python', ['%TEMP%\work\convert.py'], background=True)
    -> {'job_id': '...'}
  read_job('<job_id>')   ... until state is 'exited'

== list_processes ==
Running processes with pid, parent pid, image and start time, VoiceKit's
own first and tagged ('this MCP server', 'VoiceKit MCP server (other
instance)', 'VoiceKit master', 'module body <name>', 'macro <name>', 'loop
<name>', 'job <id>', 'snippet', 'run_process'). Without name= only
VoiceKit's own are listed and the others counted in others_not_listed;
name='excel' lists every process whose image contains it. Command lines come
on VoiceKit's own rows only unless include_command_line=True (False: none);
max_rows (default 50) cuts the list and the note says how many more there
are. 'python.exe' includes
this MCP server itself: to know whether YOUR program is still running, check
its pid (or read_job), never ProcessExist("python.exe").

== Snippets and installs ==
run_ahk_snippet's timeout_s (default 15; 0 = up to the cap) ends the snippet
and everything it started (background=True: a job_id at once, timeout_s its
lifetime, 0 = 600 s; read_job shows Out()'s lines as output_tail while it
runs and the snippet's report once it ends); a timeout still returns what Out() wrote before
it, 'killed' lists what was ended, and a COM server it drove
(ComObject('Excel.Application')) is started by Windows outside its tree:
possibly_left_running names it. Don't run programs from a snippet: use
run_process.

ensure_python_env installs as a background job: if pip outlasts wait_s
(default: as long as the cap allows) the reply carries job_id - read_job
shows pip's progress, stop_job cancels it, and calling again afterwards only
checks. Its state is 'ready', 'installing', 'incomplete' or 'failed'; when
everything is already satisfied it is one check, no pip. upgrade=True
reinstalls even what is satisfied (needs the network).

== See also ==
read_reference('privacy') for masked paths in args and unmask;
read_reference('modules') for a module's Python (VkPythonExe).
"""


def _clean(text: str) -> str:
    return text.strip("\n") + "\n"


GUIDES = {
    "workflow-steps": (
        "Every workflow step type and its fields, {{Name}} values and inputs, built-ins, "
        "file steps, selected files, capture, fill, module, conditions and passwords. "
        "Read before create_workflow.",
        _clean(WORKFLOW_STEPS)),
    "testing": (
        "Quiet test runs (test=True), dry runs (dry_run=True), fixtures and VkResult: "
        "what each returns, refuses and does not cover.",
        _clean(TESTING)),
    "batch": (
        "run_workflow_batch: rows or a CSV / Excel range, column mapping, skips, value "
        "rules, passwords, reading results back; a workflow's loop and how it ends.",
        _clean(BATCH)),
    "modules": (
        "Writing code: hotkey modules (create / edit / update, isolate, key, drafts), "
        "launch macros with code, includes, include_module snippets, a module's Python.",
        _clean(MODULES)),
    "privacy": (
        "%USERPROFILE% / %TEMP% paths and <dir#..> / <file#..> tokens: passing them back, "
        "never saving them, check_path, reveal, unmask, the user's privacy settings.",
        _clean(PRIVACY)),
    "processes": (
        "run_process (foreground and background jobs), read_job, stop_job, "
        "list_processes, the call cap and cancellation.",
        _clean(PROCESSES)),
}
