"""VoiceKit MCP server.

Exposes VoiceKit's automations as MCP tools so Claude (Desktop or Claude Code)
can BUILD them from natural language — launch macros, snippets, hotkey modules,
step-workflows, and AI text actions, the same artifacts the GUI scaffolder /
recorder write — and TRIGGER them (run_automation, press_hotkey), the same way
Voice Access does.

All file-writing lives in voicekit_writer.py (kept byte-compatible with the
AutoHotkey generators and proven so by test_conformance.py). This file is just
the MCP surface: schema, validation, and thin wrappers.

Run:  python server.py         (stdio)   — or:  fastmcp run server.py
"""

from __future__ import annotations

import inspect
import logging
import re
import subprocess
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

import privacy
import voicekit_writer as vk


def _install_quiet_cancel() -> bool:
    """A client-cancelled request must go quiet, never be answered.

    Measured 2026-08-03, from a real session: the client cancelled a slow
    dump_uia_tree after ~3.4 s and discarded the message id — then the mcp
    SDK's RequestResponder.cancel() sent an error reply ("Request cancelled")
    for that id. The client treated the orphaned reply as a protocol fault,
    closed the stdio pipes, and every later call returned -32000 Connection
    closed for the rest of the session. The spec agrees with the client
    keeping no state: after a cancellation notification the receiver SHOULD
    NOT send a response for that request at all. So: cancel the work, mark
    the request done, write nothing.

    Version-guarded — if the SDK's internals move (verified against mcp
    1.28.1), stock behavior is left alone and the conformance test
    (test_mcp_cancellation_is_not_connection_fatal) fails loudly at dev time
    instead of this silently doing nothing.

    respond() is patched too — a real race, not load timing (2026-09-30: the
    wire test flaked once with "Request already responded to" in the
    server's stderr). A sync tool runs in a worker thread that a cancel
    can't interrupt; when the thread finishes, the handler can reach
    respond() without passing another checkpoint, so the cancellation never
    raises — and respond() then asserts on the _completed flag cancel() just
    set. The AssertionError escaped the request handler into the server's
    task group. A request the client cancelled is now simply never answered,
    however late its work finishes."""
    try:
        from mcp.shared.session import RequestResponder
    except Exception:
        return False
    orig = getattr(RequestResponder, "cancel", None)
    orig_respond = getattr(RequestResponder, "respond", None)
    if (orig is None or not inspect.iscoroutinefunction(orig)
            or orig_respond is None or not inspect.iscoroutinefunction(orig_respond)):
        return False

    async def _cancel_without_reply(self):
        scope = getattr(self, "_cancel_scope", None)
        if scope is None:                       # unknown SDK shape — stock path
            return await orig(self)
        self._vk_client_cancelled = True        # respond() below goes quiet for good
        scope.cancel()
        self._completed = True                  # drops it from the in-flight table
        # The worker thread can't be interrupted, but the processes it
        # started can: end every bounded child this request registered
        # (run_ahk_snippet, run_process, the UIA probe) — a bridge that gave
        # up used to leave them running unseen, holding their files open.
        killed = []
        try:
            killed = vk.kill_request((id(getattr(self, "_session", None)), str(self.request_id)))
        except Exception:
            pass
        try:
            logging.getLogger("voicekit.mcp").info(
                "request %s cancelled by client; suppressing the reply; ended %d process(es)",
                self.request_id, len(killed))
        except Exception:
            pass

    async def _respond_unless_cancelled(self, response):
        if getattr(self, "_vk_client_cancelled", False):
            return                              # late result of a cancelled request: drop it
        return await orig_respond(self, response)

    RequestResponder.cancel = _cancel_without_reply
    RequestResponder.respond = _respond_unless_cancelled
    return True


_install_quiet_cancel()


def _make_server() -> FastMCP:
    """FastMCP with VoiceKit's session-level instructions (loaded once per
    session, not once per tool — the list of taken names is generated from
    the libraries at start, see vk.server_instructions) and its version in
    serverInfo when the installed SDK takes one (fastmcp 2.x may not)."""
    kwargs: dict = {"name": "VoiceKit"}
    try:
        kwargs["instructions"] = vk.server_instructions()
    except Exception:                      # never a reason not to start
        logging.getLogger("voicekit.mcp").exception("instructions")
    try:
        if "version" in inspect.signature(FastMCP.__init__).parameters:
            kwargs["version"] = vk.VERSION
    except (TypeError, ValueError):
        pass
    return FastMCP(**kwargs)


mcp = _make_server()

# The honest blocking cap (vk.max_wait_s: [MCP] MaxWaitSeconds in
# logs\settings.ini, default vk.MAX_WAIT_S = 50 — under the 60 s a remote
# bridge waits). Read at start for the parameter descriptions; every call
# clamps against the live setting and says so when it does.
_CAP = vk.max_wait_s()
_CAP_TEXT = (f"Capped at {_CAP} s on this server (a remote bridge gives up at 60 s; "
             f"[MCP] MaxWaitSeconds in logs\\settings.ini sets it) — a larger value is "
             f"clamped and the reply says so.")

# The scoped privacy opt-out shared by run_ahk_snippet, run_process and
# read_job (privacy.unmask_spec / privacy.protect, applied in _guard).
_UNMASK_TEXT = ("Privacy: the tokens to show in CLEAR in this one answer — a list of tokens "
                "exactly as a response showed them (['<file#3a9f>', '<dir#1c2e>']) or whole "
                "masked paths (every token in one counts). Everything else stays masked; "
                "'unmasked' lists the tokens shown and 'unmask_unused' any not in the "
                "answer. An unknown or one-way (<ssn#..>/<ein#..>) token refuses the call "
                "before anything runs. Audited in logs\\privacy-audit.log (tool + tokens, "
                "never names). unmask=True (everything in clear) is refused unless the user "
                "set [Privacy] AllowBlanketUnmask=1 in logs\\settings.ini. To learn one name "
                "without running anything: reveal(token); to test whether a masked path "
                "exists: check_path.")


# ---------------------------------------------------------------------------
# Workflow step schema — semantic fields the LLM fills, mapped to type|a|b|c
# ---------------------------------------------------------------------------
class WorkflowStep(BaseModel):
    """One step of a workflow. Set the fields relevant to `type`:

      run      -> target
      focus    -> window   (+ launch to open it if not running)
      waitwin  -> window   (+ seconds, default 10)
      wait     -> ms (+ ms_max for a random pause in between)
      waitfor  -> condition + window (+ element/text, + seconds) — waits for
                  something to HAPPEN. Prefer this over `wait`.
      text     -> text
      fill     -> window + element (the input's label, "#2" for the 2nd with
                  that label) + value — clicks the box, types the value and
                  READS IT BACK; prefer it over click + text for form fields
      ask      -> label (+ suggestion)   collects an input from the user
      collect  -> label (+ element)      grabs a value and saves it to the sheet
      set      -> label (+ value)        names a value for later steps to reuse
      capture  -> label + command (+ seconds, default 30) — runs a command line
                  hidden and saves what it printed as {{label}}
      module   -> module (+ seconds, default 60, at most 3600) — runs an ISOLATED
                  hotkey module and WAITS for it; a nonzero exit stops the run
      waitfile -> label (+ folder, + pattern, + seconds, default 120, at most
                  3600) — waits for a NEW, finished file and saves its path as
                  {{label}}
      renamefile -> file + new_name — a name, never a path; the type is kept
      movefile -> file + folder (+ create) — the file keeps its name
      keys     -> keys
      click/dblclick/rclick -> window + element (name on screen)   [or xy]
      hover    -> window + element (or xy) — moves the mouse there and pauses
      drag     -> window + xy "x1,y1,x2,y2" — press, travel, release (selects a region)
      move     -> window + position (left/right/top/bottom/max)
      close    -> window
      if       -> window + condition (+ element for the *element* conditions)
      else     -> (no fields)   branch to run when the `if` was false
      endif    -> (no fields)   closes the `if` block

    Branching is optional. An `if` runs its following steps only when the
    condition holds; pair it with an optional `else` and a closing `endif`.

    WAITING: reach for `waitfor` before `wait`. A `wait` is a guess at how long
    an app will take and is wrong on a slower day; a `waitfor` continues the
    moment its condition is true and otherwise fails saying what never
    happened, instead of typing into a window that was never ready. Use `wait`
    only for a deliberate pause with nothing observable to wait on.

    NAMED VALUES: every ask label, collect label and set / capture / waitfile
    name can be reused anywhere later in the run by writing {{Name}} — in
    `text`, `keys`, `run` targets, window criteria, element names, a `fill`
    value and the file steps' files, names and folders. That is how one
    answer reaches two places without the clipboard. A {{Name}} that no step
    sets is an INPUT, exactly like an ask label: a run asks for it up front,
    and it is a column of a batch row / the inputs sheet (read_workflow lists
    `inputs`) — except in a keys step, a capture command and a rename/move
    step's `file`, where it stays as written. An input whose name contains
    "password", "passcode", "passphrase" or the word "PIN" is asked masked on
    the user's screen and never saved — so a drafted workflow that needs a
    password uses an ask step named Password with no suggested answer, never
    a typed-in value. Built-ins (never inputs):
    {{clipboard}}, {{date}}, {{time}}, {{datetime}}, {{date:FORMAT}} (built
    from YYYY, YY, MMMM, MMM, MM, M, DD, D — {{date:MM-DD-YYYY}}),
    {{downloads}}, {{documents}}, {{desktop}} (those folders' paths; not
    auto-quoted in a command line). To TYPE literal braces, set|Open|{{ then
    write {{Open}}x}} (substitution is single-pass).

    FILES: `waitfile` waits for a new file to arrive and FINISH (no partial
    .crdownload, nobody still writing it) — files already there when the run
    started don't count — and saves its full path as {{label}} (e.g.
    label='Download', then file='{{Download}}' in a rename). `folder` blank =
    the Downloads folder; `pattern` narrows it ('*.pdf'; * and ? are the
    only wildcards). It really waits under run_automation(test=True)
    (bounded by the call cap); dry_run=True returns at once. `renamefile`
    gives the file a new NAME — its type (.pdf) is always kept, an existing
    file is never replaced (a number is added: ' (2)'), and {{file_name}} is
    its current name; {{time}} can't be in a name (a colon). `movefile`
    moves it into `folder`; a missing folder stops the run unless
    create=True. The value that named the file ({{Download}},
    {{selected_file}}) follows it to its new place. Folders are full paths
    (C:\\Clients\\{{Client}}); a value can't steer a file elsewhere ('..',
    '/', wildcards are refused at run time).

    SELECTED FILES: {{selected_file}} is the one file selected in File Explorer
    when the run starts (its full path). With none selected the run refuses
    to start — it never guesses. With several, a plain run (voice, a hotkey,
    or run_automation without test / args) hands them to the loop, which asks
    once on the user's screen and then runs it once per file; that run
    records itself as `cancelled` — meaning handed over, not that the user
    said no — and the loop's own record follows ('open loop <name>' does the
    same). {{selected_files}} is
    every selected path, each in double quotes, space-joined. In a COMMAND
    LINE (a capture `command`, a run `target`) both always arrive correctly
    quoted, whether or not you write quotes around them — so
    `python "C:\\tools\\invoice.py" {{selected_file}}` is right for a path with
    spaces. Elsewhere (text, set values) {{selected_file}} is the bare path.
    Any OTHER value inside a command is inserted as-is: quote it yourself.
    Both come from one snapshot taken before any step or ask dialog;
    run_automation's `args` stand in for the selection when testing.

    COMMANDS: a `capture` step runs a cmd.exe command line (cwd = the VoiceKit
    folder, stdout decoded as UTF-8) and keeps its stdout, trailing whitespace
    trimmed, as a run-local value — never a sheet column. stderr never enters
    the value; a nonzero exit code stops the run and the run record says only
    "Command exited with code N" (no stderr, no filled-in command — they can
    carry client data). A workflow with a capture step runs programs, so treat
    it like a script: never build a command from an `ask` answer unless you
    quote it, and keep destructive commands out of workflows.

    FILLING FORMS: `fill` finds an input by its label (its accessible name —
    for a web form, the field's <label>; dump_uia_tree shows it), clicks it,
    refuses to type unless the keyboard focus actually landed there, types the
    value and reads it back. A reformatted box still passes (1234.5 matches
    1,234.50; 123456789 matches 123-45-6789) but a different value never does.
    Several inputs with one label: "Amount#2" is the second, and without #N the
    first is filled (the run log says so) — write "##" for a literal "#". When
    every box shares one name (a page naming each input "expanded detail
    input"), name the TEXT before the box instead: element='after "Insurance"'
    is the first input after the element saying Insurance (exact name first,
    else the first name containing it), 'after "Deductions" > "Insurance"' finds
    Insurance within Deductions — when Deductions' element contains its content
    (a group named after the heading) the search stays inside it and a miss
    fails by name instead of reaching the next section; a bare heading only
    orders it (logged) — and '#2' after the last quote picks the 2nd input
    after it. Each text in double quotes, no quote inside it. A
    password box is filled but not read back. Failure reasons never contain the
    value; in a batch keep values as {{Column}} so the run log shows the
    placeholder, not client data.

    MODULES: pressing a hotkey module's key only STARTS it. A `module` step
    runs an isolated module's body and waits until it exits — exit code 0
    carries on; ExitApp(1) in the body (or an uncaught error, which ends it
    with exit 3 instead of a dialog) stops the workflow; a timeout or Stop ends
    its whole process tree. Name the module as list_automations shows it (its
    voice_phrase or name); it is stored as its bridge-map phrase. Refused for a
    module that runs inside VoiceKit (isolate=False) — nothing can wait on it —
    and at run time while the same body is already running. The run record
    names only the module and its exit code; the body's own error text and its
    last BodyStatus line go to the local popup. A test / dry run of the
    workflow runs the body as a test run under the same shim (VkTestMode() is
    true in it; under dry_run its keystrokes are logged, not sent); a body
    that stops on a stop request fails the step.
    """

    type: Literal["run", "focus", "waitwin", "wait", "waitfor", "text", "fill", "ask", "collect",
                  "set", "capture", "module", "waitfile", "renamefile", "movefile", "keys", "click",
                  "dblclick", "rclick", "hover", "drag", "move", "close", "if", "else", "endif"]
    module: Optional[str] = Field(
        None, description="module: the hotkey module to run and wait for — its voice phrase or "
        "name as list_automations shows it (hotkey_modules). Must be an isolated module.")
    window: Optional[str] = Field(
        None, description="Window criterion: 'ahk_exe notepad.exe', 'ahk_class CabinetWClass', "
        "or a partial title. For focus/waitwin/click/dblclick/rclick/hover/drag/move/close/fill, "
        "and for if/waitfor (a waitfor on clipboardchanged needs none).")
    target: Optional[str] = Field(
        None, description="run: a program, file, folder, or https:// URL to open.")
    launch: Optional[str] = Field(
        None, description="focus: command to start the app if its window isn't open yet (optional).")
    seconds: Optional[int] = Field(
        None, description="Whole seconds. waitwin/waitfor: how long to keep waiting before giving up "
        "(default 10). Raise it for slow pages or big exports. capture: how long the "
        "command may run before its whole process tree is killed and the run stops "
        "(default 30). module: how long to wait for the module to finish before ending it "
        "and stopping the run (default 60, at most 3600). waitfile: how long to wait for the "
        "new file before the run stops (default 120, at most 3600).")
    file: Optional[str] = Field(
        None, description="renamefile/movefile: the file to act on — almost always a value: "
        "'{{Download}}' (a waitfile's label) or '{{selected_file}}'; or a full path. One file: "
        "never {{selected_files}}.")
    new_name: Optional[str] = Field(
        None, description="renamefile: the new NAME, not a path, e.g. '{{date}} {{Client}} W-2'. "
        "The file's type (.pdf) is kept for you; {{file_name}} is its current name.")
    folder: Optional[str] = Field(
        None, description="waitfile: the folder to watch — blank = the Downloads folder. "
        "movefile: the folder to move the file into. A full path, e.g. 'C:\\Scans' or "
        "'C:\\Clients\\{{Client}}'; {{downloads}} / {{documents}} / {{desktop}} work too.")
    pattern: Optional[str] = Field(
        None, description="waitfile: only files whose NAME matches, e.g. '*.pdf' or "
        "'statement*.pdf' (* = any run of characters, ? = one; case-insensitive). With a "
        "folder it must contain * or ? (to wait for one exact name, give it a *).")
    create: Optional[bool] = Field(
        None, description="movefile: True = make the folder (all levels) when it's missing. "
        "Default: a missing folder stops the run, so a mistyped client name never starts a "
        "new folder tree.")
    command: Optional[str] = Field(
        None, description="capture: the cmd.exe command line to run, e.g. "
        "'python \"C:\\tools\\invoice.py\" {{selected_file}}'. Runs hidden from the VoiceKit "
        "folder; may use {{names}} (the selection names arrive quoted for you).")
    ms: Optional[int] = Field(
        None, description="wait: milliseconds to pause (the shortest, if ms_max is set too).")
    ms_max: Optional[int] = Field(
        None, description="wait: pause a RANDOM time between 'ms' and this, e.g. ms=600 "
        "ms_max=1400. Use it whenever the workflow will be looped against a website: "
        "pausing the exact same number of milliseconds every pass is the easiest bot "
        "pattern to spot. Omit for a fixed pause.")
    text: Optional[str] = Field(None, description="text: the literal text to type.")
    label: Optional[str] = Field(
        None, description="ask: what to ask the user for (e.g. 'Customer name'). Every ask input "
        "is collected in dialogs BEFORE the run starts; the answer is typed at this step's "
        "position. Loop runs can batch the answers (typed-in rows or a CSV whose columns are "
        "these labels, one pass per row). collect: the name the grabbed value is saved under — "
        "a column in the workflow's <Base>.inputs.csv sheet (single runs append a row; a loop "
        "fed by the sheet fills the row that ran). set: the name being defined — later steps "
        "use it as {{name}}. capture: the name the command's output is saved under. waitfile: "
        "the name the new file's full path is saved under (e.g. 'Download'). "
        "Give the name WITHOUT braces.")
    value: Optional[str] = Field(
        None, description="set: what the name stands for. May itself contain {{other}} "
        "references, so values compose (e.g. 'Hi {{First Name}}'), including the built-ins "
        "{{clipboard}}, {{date}}, {{date:MM-DD-YYYY}}, {{time}}, {{datetime}}, {{downloads}}, "
        "{{documents}}, {{desktop}}, {{selected_file}}, {{selected_files}}; a name no step "
        "sets is an input of the workflow. Unlike collect, a set value is "
        "run-local — it is NOT written to the workflow's sheet. fill: REQUIRED — the value to "
        "put in the box, usually a {{Column}} of a batch row; '' clears the box; one line only.")
    suggestion: Optional[str] = Field(
        None, description="ask: optional answer to prefill in the input dialog. Never for a "
        "password (a label with password, passcode, passphrase or the word PIN): that is asked "
        "on the user's screen each run and never saved, so a suggestion is refused.")
    keys: Optional[str] = Field(
        None, description="keys: an AutoHotkey Send string, e.g. '{Enter}', '{Tab 2}', '^s'.")
    element: Optional[str] = Field(
        None, description="click/dblclick/rclick/hover: the on-screen name of what to click or "
        "hover over (button caption, link text, file name). Preferred — survives windows moving. "
        "collect: the named box whose content to read (omit to copy the current selection instead). "
        "fill: the input's label exactly as its accessible name reads (a web form's field label); "
        "append #2, #3... when several inputs share it, and write ## for a literal #. Or, when the "
        "boxes all share one name, the text before the box: 'after \"Insurance\"', "
        "'after \"Deductions\" > \"Insurance\"', 'after \"Insurance\"#2'.")
    xy: Optional[str] = Field(
        None, description="click/dblclick/rclick/hover: the window-relative 'x,y' where it was "
        "recorded. With a name, it picks which same-named element to use (the one at that spot, "
        "else the nearest); if the name is missing there, it clicks only when the same name is "
        "under the spot, otherwise the step fails. Without a name, the exact point. With or "
        "without xy, a named step never clicks into a window in front of the element (another "
        "program, or another window of the same app) or a point off the screen: it waits up to "
        "10 s, then fails. "
        "drag: required, the window-relative press and release points 'x1,y1,x2,y2'.")
    position: Optional[Literal["left", "right", "top", "bottom", "max"]] = Field(
        None, description="move: where to snap the window.")
    condition: Optional[Literal["winexists", "winnotexists",
                                "elementexists", "elementnotexists",
                                "textvisible", "textnotvisible",
                                "clipboardchanged"]] = Field(
        None, description="if / waitfor: which check to run. winexists/winnotexists test whether "
        "'window' is open; elementexists/elementnotexists test whether 'element' (an exact "
        "on-screen name) is present in 'window'; textvisible/textnotvisible test whether "
        "'element' appears anywhere in 'window' as a case-insensitive substring — use these when "
        "you know the words on screen but not an element's exact name, e.g. waiting for results "
        "or detecting 'No matches found'. clipboardchanged is waitfor-only (an `if` has no "
        "before-value to compare against) and waits for a copy to actually land.")

    def to_abc(self) -> tuple:
        """Map the semantic fields onto the on-disk type|a|b|c — nothing more.
        Every rule about what a step NEEDS lives in vk.create_workflow, so the
        writer imported directly (the fallback when the MCP connection is
        down) enforces exactly what this server does; a missing field maps
        to "" and the writer's "Step N: ..." error names it."""
        t = self.type
        if t in _FILE_STEP_FIELDS:
            # A field the file step doesn't use is refused, not dropped: a
            # rename given folder= (meaning a move) must not silently become
            # a rename in place. Names only — never the values.
            used = _FILE_STEP_FIELDS[t]
            stray = [n for n in type(self).model_fields
                     if n != "type" and n not in used and getattr(self, n) is not None]
            if stray:
                raise ValueError(f"a '{t}' step doesn't take {', '.join(stray)} — it uses "
                                 f"{', '.join(used)}.")
        if t == "run":
            return (t, self.target or "", "", "")
        if t == "focus":
            return (t, self.window or "", self.launch or "", "")
        if t == "waitwin":
            return (t, self.window or "", "" if self.seconds is None else str(self.seconds), "")
        if t == "wait":
            if self.ms is None:
                return (t, "", "", "")
            if self.ms_max is not None:
                lo, hi = sorted((int(self.ms), int(self.ms_max)))
                return (t, f"{lo}-{hi}", "", "")     # engine pauses Random(lo, hi)
            return (t, str(self.ms), "", "")
        if t == "text":
            return (t, self.text or "", "", "")
        if t == "ask":
            return (t, self.label or "", self.suggestion or "", "")
        if t == "collect":
            # on disk: collect|label|element| — empty element = copy the
            # current selection; a name = read that box's accessible value.
            return (t, self.label or "", self.element or "", "")
        if t == "set":
            # on disk: set|name|value| — the name is an identifier, never
            # substituted; the value is, so values can compose.
            return (t, self.label or "", self.value or "", "")
        if t == "capture":
            # on disk: capture|name|command|seconds — the name is never
            # substituted, the command is, the timeout rides in paramC.
            return (t, self.label or "", self.command or "",
                    "" if self.seconds is None else str(self.seconds))
        if t == "module":
            # on disk: module|module|seconds| — the wait rides in paramB.
            return (t, self.module or "", "" if self.seconds is None else str(self.seconds), "")
        if t == "waitfile":
            # on disk: waitfile|name|<where>|seconds — <where> joins folder
            # and pattern (_waitfile_where); name and seconds are never
            # substituted.
            return (t, self.label or "", _waitfile_where(self.folder, self.pattern),
                    "" if self.seconds is None else str(self.seconds))
        if t == "renamefile":
            # on disk: renamefile|file|new name| — paramC stays blank.
            return (t, self.file or "", self.new_name or "", "")
        if t == "movefile":
            # on disk: movefile|file|folder|create-or-blank.
            return (t, self.file or "", self.folder or "", "create" if self.create else "")
        if t == "fill":
            # on disk: fill|window|label|value — the value is passed through
            # as given, None included, so the writer can tell "forgot it"
            # from "" (which deliberately clears the box).
            return (t, self.window or "", self.element or "", self.value)
        if t == "keys":
            return (t, self.keys or "", "", "")
        if t in ("click", "dblclick", "rclick", "hover"):
            return (t, self.window or "", self.element or "", _xy(self.xy))
        if t == "drag":
            # on disk: drag|window||x1,y1,x2,y2 (no element name — positional)
            return (t, self.window or "", "", _xy(self.xy))
        if t == "move":
            return (t, self.window or "", self.position or "", "")
        if t == "close":
            return (t, self.window or "", "", "")
        if t in ("waitfor", "if"):
            cond = self.condition or ""
            needs_elem = cond in vk.CONDS_NEEDING_ELEMENT
            if t == "waitfor" and self.seconds is not None:
                cond = f"{cond},{self.seconds}"        # waitfor|window|element|cond[,secs]
            return (t, self.window or "", (self.element or "") if needs_elem else "", cond)
        if t in ("else", "endif"):
            return (t, "", "", "")
        raise ValueError(f"unknown step type '{t}'")


# The fields each file step uses (WorkflowStep.to_abc refuses any other).
_FILE_STEP_FIELDS = {"waitfile": ("label", "folder", "pattern", "seconds"),
                     "renamefile": ("file", "new_name"),
                     "movefile": ("file", "folder", "create")}


def _xy(xy: Optional[str]) -> str:
    """'120, 44' -> '120,44' (positions are stored without spaces)."""
    return ",".join(p.strip() for p in xy.split(",")) if xy else ""


def _waitfile_where(folder: Optional[str], pattern: Optional[str]) -> str:
    """A waitfile's separate folder and pattern -> its one on-disk <where>.
    The engine splits <where> at its LAST backslash and calls that segment a
    pattern only when it holds * or ? (vk.where_parts) — so two joins would be
    read as something else, and are refused here, where the two halves are
    still apart: a pattern with no wildcard after a folder (it would become
    one more folder name), and a folder whose last name holds one (it would
    become the pattern). Everything else — what the folder may be — is the
    writer's check (vk.file_step_problem)."""
    f, p = (folder or "").strip(), (pattern or "").strip()
    if f and not p and re.search(r"[*?]", f.rstrip("\\").rsplit("\\", 1)[-1]):
        raise ValueError("a waitfile folder can't end in a name with * or ? — put the file "
                         "pattern in `pattern`, e.g. folder='C:\\Scans', pattern='*.pdf'.")
    if not f or not p:
        return f or p
    if not re.search(r"[*?]", p):
        stem, dot, ext = p.rpartition(".") if "." in p else (p, "", "")
        raise ValueError(f"a waitfile pattern after a folder needs a * or ? — '{p}' would be read "
                         f"as one more folder name. To wait for one exact name, give it a *: "
                         f"pattern='{stem}*{dot}{ext}'.")
    if len(f) >= 2 and f[0] == '"' and f[-1] == '"':
        f = f[1:-1].strip()
    return (f if f.endswith("\\") else f + "\\") + p


def _protect(obj, fn_name: str = "", unmask=None, known: dict | None = None,
             report: dict | None = None):
    """The outbound privacy pipeline (WP9): phase-1 path normalization
    (always on) and phase-2 masking (privacy.py — the [Privacy] mode in
    logs\\settings.ini). Exempt fields are authored source a caller sends
    back, left byte-for-byte. `unmask` is privacy.unmask_spec's answer: None,
    a tuple of tokens to show in clear, or True (blanket, when allowed)."""
    return privacy.protect(obj, root=vk.REPO_ROOT, normalize=vk.normalize_paths_text,
                           exempt=vk.NORMALIZE_EXEMPT.get(fn_name, ()), unmask=unmask or False,
                           known=known, report=report,
                           path_fields=vk.PATH_FIELDS.get(fn_name, ()),
                           segment_fields=vk.SEGMENT_FIELDS.get(fn_name, ()))


def _guard(fn, *args, _unmask=False, **kwargs):
    """Run a writer call, turning its errors into ToolErrors — and attach the
    state of the always-on layer to every dict result.

    Health rides on EVERY response on purpose. VoiceKit is one AutoHotkey
    process holding every hotkey and every snippet, and a single module can
    take it down (or be parked for having taken it down). Before this, nothing
    said so: the hotkeys just quietly stopped working and stayed that way.

    Every dict result and every error message also goes through _protect —
    the ONE outbound privacy chokepoint (a new response path must too):
    vk.normalize_paths (WP9 phase 1, always on — the profile and temp
    prefixes become %USERPROFILE% / %TEMP%, so a response never carries the
    Windows user name), then privacy.protect (phase 2 — file/folder names
    under the profile become <dir#..>/<file#..> tokens; strict mode adds
    SSN/EIN masks). Authored source a caller will send back
    (vk.NORMALIZE_EXEMPT — read_macro_source's 'source' and friends) is left
    byte-for-byte.

    _unmask is the audited opt-out of run_ahk_snippet / run_process /
    read_job, checked by privacy.unmask_spec BEFORE the tool runs (an
    unknown or one-way token, or a blanket True this PC doesn't allow,
    refuses the call with nothing run): a list of tokens is masked as usual
    and then only those exact tokens are shown in clear (the reply's
    'unmasked' / 'unmask_unused' list tokens, never names); True skips the
    tokens for that one response — only with [Privacy] AllowBlanketUnmask=1.
    Errors are never unmasked."""
    name = getattr(fn, "__name__", "")
    try:
        unmask = privacy.unmask_spec(_unmask, vk.REPO_ROOT)
    except Exception as e:              # noqa: BLE001 — refused before anything runs
        raise ToolError(_protect_error(str(e) if isinstance(e, ValueError) else
                                       f"unmask couldn't be checked ({type(e).__name__}); "
                                       f"nothing was run.", name))
    privacy.start_call()
    # Every bounded child the call starts registers under this request, so a
    # client (or a remote bridge) that cancels it stops that work too — see
    # _install_quiet_cancel and vk.kill_request.
    req_key = _request_key()
    req_token = vk.CURRENT_REQUEST.set(req_key)
    try:
        result = fn(*args, **kwargs)
    except (vk.VoiceKitError, ValueError) as e:
        raise ToolError(_protect_error(str(e), name, privacy.take_expanded()))
    except (OSError, subprocess.SubprocessError) as e:
        raise ToolError(_protect_error(
            f"Couldn't run AutoHotkey/PowerShell: {e}. Is AutoHotkey v2 installed at "
            f"{vk.AHK_EXE}? Set the VOICEKIT_AHK env var if it's somewhere else.", name,
            privacy.take_expanded()))
    except Exception as e:              # noqa: BLE001
        # Anything else (a KeyError carrying a path, a bug) would otherwise
        # reach the client as FastMCP's own error text — unmasked.
        logging.getLogger("voicekit.mcp").exception("tool %s", name)
        raise ToolError(_protect_error(f"Internal error in {name or 'the tool'} "
                                       f"({type(e).__name__}): {e}", name,
                                       privacy.take_expanded()))
    finally:
        vk.CURRENT_REQUEST.reset(req_token)
        vk.request_done(req_key)    # a cancel that arrived is no longer pending
    known = privacy.take_expanded()
    # Only dict results carry it: to_abc() and friends return tuples.
    if isinstance(result, dict):
        try:
            h = vk.health()
            h["privacy"] = privacy.settings(vk.REPO_ROOT)["mode"]
            note = privacy.settings(vk.REPO_ROOT)["note"]
            if note:
                h["note"] = (h.get("note", "") + " " + note).strip()
            result.setdefault("voicekit", h)
        except Exception:
            pass          # health is a courtesy, never a reason to fail a call
    # EVERY result is protected, whatever its type — a list or a bare string
    # would otherwise go out untouched.
    report: dict = {}
    try:
        result = _protect(result, name, unmask=unmask, known=known, report=report)
    except Exception as e:          # noqa: BLE001 — fail CLOSED, never open
        # Masking itself failed (e.g. no key file could be created): the
        # unmasked result is never sent — only that it was withheld.
        logging.getLogger("voicekit.mcp").exception("privacy masking")
        raise ToolError(f"Privacy masking failed ({type(e).__name__}); the result was "
                        f"withheld rather than sent unmasked. Check that the VoiceKit "
                        f"logs folder is writable (logs/privacy.key, "
                        f"logs/privacy-tokens.json).")
    # Audited only once the answer is on its way — by tool and TOKEN, never
    # the name (privacy.audit never raises).
    if unmask is True:
        privacy.audit(vk.REPO_ROOT, name or "tool", "unmask=True (output returned "
                      "without path tokens)")
    elif unmask:
        shown, unused = report.get("unmasked", []), report.get("unused", [])
        privacy.audit(vk.REPO_ROOT, name or "tool",
                      "unmask " + (", ".join(shown) if shown else "(none in the output)")
                      + (f" (requested, not in the output: {', '.join(unused)})"
                         if unused else ""))
        if isinstance(result, dict):
            # Tokens only — the very strings the caller sent.
            result["unmasked"] = list(shown)
            if unused:
                result["unmask_unused"] = list(unused)
    return result


def _request_key():
    """(id(session), request id) of the MCP request this tool call serves —
    the same pair _install_quiet_cancel's patched cancel sees on its
    RequestResponder (_session, request_id) — or None outside a request (a
    test calling a tool function directly). Never raises."""
    try:
        from fastmcp.server.dependencies import get_context
        rc = get_context().request_context
        if rc is None:
            return None
        return (id(rc.session), str(rc.request_id))
    except Exception:                   # noqa: BLE001
        return None


def _protect_error(msg: str, fn_name: str, known: dict | None = None) -> str:
    """An error message through the same pipeline — and, if masking itself
    fails, withheld rather than sent unmasked."""
    try:
        return _protect(msg, fn_name, known=known)
    except Exception:                   # noqa: BLE001
        return ("The call failed, and its error text was withheld because privacy masking "
                "failed (check that the VoiceKit logs folder is writable).")


# ---------------------------------------------------------------------------
# Create tools
# ---------------------------------------------------------------------------
@mcp.tool
def create_launch_macro(
    name: Annotated[str, "Spoken name / voice phrase, e.g. 'Meeting Notes'. Becomes 'open <name>'."],
    ahk_body: Annotated[Optional[str], "Optional AutoHotkey v2 code to run (top to bottom). "
                        "The generated file #Includes lib\\_Common.ahk, so its names are "
                        "taken at top level (see the server instructions). Omit to "
                        "scaffold a placeholder you fill in later."] = None,
    opens: Annotated[Optional[str], "No-code alternative to ahk_body: an app, file path, folder "
                     "path, or https:// URL — VoiceKit writes the macro itself (the same "
                     "'Open Something' generator the GUI uses). A path may start with "
                     "%USERPROFILE% or %TEMP%, as responses show them."] = None,
) -> dict:
    """Create a launch macro: a standalone script with a Start Menu shortcut, so
    Voice Access can run it with 'open <name>'. Prefer `opens` for open-a-thing
    automations (no code); use `ahk_body` for custom steps. The generated script
    is load-checked; if it fails, nothing is kept. No Voice Access setup needed.
    An existing name is refused — update_macro / edit_macro change an existing
    macro's code (returns source_sha256, their expected_sha256).

    A script that acts on the file(s) the user selected in File Explorer should
    take them like this, so it can be tested on a fixture through
    run_automation(args=[...]) without touching the user's windows:
        #Include "%A_ScriptDir%\\..\\lib\\ExplorerSel.ahk"
        files := A_Args.Length ? A_Args : ExplorerSelectedFiles()
    ExplorerSelectedFiles() returns full paths from the ACTIVE tab of the
    front-most Explorer window ([] if none) — insist on the count you need
    rather than taking files[1] of several.

    To hand a value back to whoever ran it, call VkResult(value) (from
    lib\\_Common.ahk; text, numbers, Arrays, Maps): run_automation returns
    each call's value in `result` when it waits on the run, and it is a
    no-op in a voice run. VkTestMode() is true under run_automation(test=True)
    — skip the real side effect (sending, moving, deleting) there. Don't use
    FileAppend(x, "*") as the only output: a voice-launched macro has no
    stdout."""
    return _guard(vk.create_launch_macro, name, ahk_body, opens)


@mcp.tool
def read_macro_source(
    name: Annotated[str, "The macro to read, e.g. 'Split Pages'."],
    previous: Annotated[bool, "True = return the version the last update_macro "
                        "overwrote (the undo path) instead of the current "
                        "source."] = False,
) -> dict:
    """The full source of a macros\\ script — launch macros, hand-written tool
    scripts (kind 'raw_script' in list_automations), AI-action macros, even
    workflow stubs (with a note that the steps file is canonical). Debugging a
    macro used to mean a human opening the file and pasting its 250 lines into
    chat; this is that, as one call. Read before update_macro / edit_macro so
    you change what's there instead of rewriting from memory. Also returns
    'kind', the header-comment 'description' when the script carries one, and
    source_sha256 — pass it as expected_sha256 to edit_macro / update_macro
    to have them refuse if someone else changed the file in between."""
    return _guard(vk.read_macro_source, name, previous)


class SpliceEdit(BaseModel):
    """One exact-match splice of an edits=[...] batch."""
    old_string: str = Field(description="Exact text to find — must match exactly once in "
                                        "the code as the earlier edits of this list left it.")
    new_string: str = Field(description="The replacement text.")


def _edits_arg(edits):
    """edits as plain dicts for the writer (None stays None)."""
    return None if edits is None else [e.model_dump() if isinstance(e, BaseModel) else e
                                       for e in edits]


_EDITS_TEXT = ("Several splices in ONE call, applied in order to the current code — each must "
               "match exactly once in the code as the earlier ones left it — then one load "
               "check and one write. Use it for any change that only loads once every part "
               "is in (a new function and its callers): sent one call at a time, the first "
               "half fails its check. Pass this OR old_string/new_string, not both. A failure "
               "names the edit ('Edit 3 of 5: ...') and changes nothing.")
_SHA_TEXT = ("Optional: the hash you last saw (from the read tool or your last edit/update). "
             "If the file has changed since — another session edited it — the call is "
             "refused and nothing changes; read again and redo the change.")
_SPLICE_OLD = ("Exact text to find in the current code. Must match exactly once — include "
               "enough surrounding lines to be unique. Whitespace must match exactly.")


@mcp.tool
def update_macro(
    name: Annotated[str, "The existing macro to replace, e.g. 'Split Pages'."],
    ahk_source: Annotated[str, "The complete new AutoHotkey v2 source for the file. Keep "
                          "its #Include lines; a name its includes define (e.g. Notify "
                          "from lib\\_Common.ahk) can't be a top-level variable."],
    expected_sha256: Annotated[Optional[str], "read_macro_source's source_sha256. " + _SHA_TEXT] = None,
) -> dict:
    """Replace an existing macro's source in full — the write half of the
    read/patch loop (read_macro_source is the read half; for one-function
    fixes prefer edit_macro, which sends only the changed lines). The new
    source is load-checked as a copy before it replaces the file, so a failure
    leaves it untouched; the overwritten source is banked (one step deep) and
    retrievable via read_macro_source(name, previous=True), so an unwanted
    overwrite stays undoable. Returns the new source_sha256. Refused for
    VoiceKit's own tools and for generated workflow stubs (their steps file
    is canonical — use create_workflow)."""
    return _guard(vk.update_macro, name, ahk_source, expected_sha256=expected_sha256)


@mcp.tool
def edit_macro(
    name: Annotated[str, "The macro to edit, e.g. 'Split Pages'."],
    old_string: Annotated[Optional[str], _SPLICE_OLD] = None,
    new_string: Annotated[Optional[str], "The replacement text."] = None,
    edits: Annotated[Optional[list[SpliceEdit]], _EDITS_TEXT] = None,
    expected_sha256: Annotated[Optional[str], "read_macro_source's source_sha256. " + _SHA_TEXT] = None,
) -> dict:
    """Splice-edit a macro in place — same semantics as a file Edit tool, and
    the cheap way to apply a patch: a session that diagnosed a one-function
    bug used to end with 'here's the fix, please apply it by hand'. Read the
    current source with read_macro_source first, then splice — one change
    (old_string/new_string) or several at once (edits=[...]). The edited text
    is load-checked as a copy before it replaces the file, so a change that
    wouldn't load is never written. Returns the new source_sha256. Undo =
    call again with the two strings swapped (a batch: edits=undo_edits, from
    the reply). Live on the macro's next run."""
    return _guard(vk.edit_macro, name, old_string, new_string, edits=_edits_arg(edits),
                  expected_sha256=expected_sha256)


@mcp.tool
def create_ai_action(
    name: Annotated[str, "Spoken name, e.g. 'Fix Grammar'. Becomes 'open <name>'."],
    prompt: Annotated[str, "What the AI should do with the user's selected text, e.g. "
                      "'Fix the grammar and spelling. Return only the corrected text.'"],
) -> dict:
    """Create an AI text action: a saved prompt with its own voice phrase. The
    user selects text in any app, says 'open <name>', and the AI's answer types
    itself in, replacing the selection. Part of VoiceKit's opt-in OpenRouter
    layer — it runs only once the user has saved an API key in AI Settings;
    creating the action makes no network calls."""
    return _guard(vk.create_ai_action, name, prompt)


@mcp.tool
def read_ai_prompt(
    name: Annotated[str, "The AI action to read, e.g. 'Fix Grammar'."],
) -> dict:
    """The full current prompt of an AI action (list_automations only shows a
    120-char preview). Read it before update_ai_prompt when refining a prompt."""
    return _guard(vk.read_ai_prompt, name)


@mcp.tool
def update_ai_prompt(
    name: Annotated[str, "The AI action to change, e.g. 'Fix Grammar'."],
    prompt: Annotated[str, "The new prompt text."],
) -> dict:
    """Rewrite an existing AI action's saved prompt (prompts/<Base>.prompt.txt).
    Takes effect the next time the action runs. Returns the previous prompt so
    an unwanted overwrite can be undone."""
    return _guard(vk.update_ai_prompt, name, prompt)


@mcp.tool
def create_hotkey_module(
    name: Annotated[str, "Name / suggested voice phrase, e.g. 'Toggle Timer'."],
    ahk_body: Annotated[Optional[str], "Optional AutoHotkey v2 code for the hotkey body. "
                        "An isolated body #Includes lib\\_Common.ahk, so its names "
                        "(Notify, EnsureDir, Log, ... — see the server instructions) are "
                        "taken at top level. Omit for a placeholder."] = None,
    isolate: Annotated[bool, "Run the body in its own process (default, recommended). "
                       "VoiceKit is one process holding every hotkey and every snippet, "
                       "and code that crashes hard — a bad ComCall, an unpinned COM "
                       "vtable — takes all of it down. Isolated bodies can't. Set False "
                       "ONLY when the module must keep state between presses (a toggle "
                       "with a variable that has to persist); a separate process starts "
                       "fresh each time."] = True,
    key: Annotated[Optional[str], "Ask for a specific Ctrl+Alt+Shift key instead of taking "
                   "the next free one — a single character, e.g. 'J' or '['. Symbols are "
                   "allowed: [ ] ; ' , . / - = \\. Must be free (get_bridge_map lists free "
                   "keys); only honoured when creating, since a replace keeps its existing "
                   "key. Omit to auto-allocate."] = None,
) -> dict:
    """Create — or REPLACE — an always-on hotkey module bound to a
    Ctrl+Alt+Shift+<key>, registered in bridge-map.txt. Reloads VoiceKit so the
    key is live. Both the key binding and (for an isolated module) the body are
    load-checked; if either fails, nothing is changed.

    Calling this with an EXISTING name replaces that module in place rather than
    erroring, the same way create_workflow does — but it wraps ahk_body in a
    fresh generated header, so it is for regenerating a module from a bare body.
    To CHANGE an existing module, use edit_hotkey_module (exact-match splices,
    cheapest) or update_hotkey_module (the whole file read_hotkey_module
    returned, written verbatim) — feeding read_hotkey_module's output back in
    here would nest a second generated header inside the first. Do NOT
    delete-then-recreate, and do not invent a near-identical new name to get
    around a collision. A replace keeps the module's existing key (its Voice
    Access pairing was made by hand and can't be recreated by API), adds no
    duplicate registry lines, and switches its #Include back on if it had been
    quarantined. The overwritten code is NOT echoed back — a replace reports
    previous_body_sha256 / length / first lines and banks the full text,
    retrievable via read_hotkey_module(name, previous=True) if you need to undo.
    Only a brand-new module returns voice_pairing steps; their last line says
    how to change the spoken phrase later (in Voice Access: "show voice
    shortcuts", edit the phrase or add a second one on the same keys) — the
    key, the module and VoiceKit stay as they are. Returns body_sha256 —
    pass it as expected_sha256 on the first edit, no read needed.

    isolate=False code is load-checked on its own and then again inside
    VoiceKit on the reload: if it clashes with something already loaded there
    (a function or hotkey another file also defines), it is rolled back and the
    call fails with the load error.

    Long-running bodies should report progress with BodyStatus("<Base>", "msg")
    from _Common.ahk (generated bodies already include it) — the home window and
    list_automations surface the latest line. A long LOOP should also check
    BodyStopRequested("<Base>") each pass so stop_module can end it cleanly.

    A workflow can run an isolated module and WAIT for it (a `module` step):
    exit code 0 means it worked, so a body should end with ExitApp(1) when it
    failed — that is what makes the workflow stop instead of carrying on. An
    uncaught error ends it with exit 3 (no dialog) when a module step started it.

    LIBRARY HELPERS a body can #Include (paths relative to the body file):
      ..\\..\\lib\\_Common.ahk  — BodyStatus / BodyStatusDone / BodyStopRequested,
        BodySingleInstance (one instance per module, immune to the launch race
        #SingleInstance loses), EnsureDir, Notify, Log
      ..\\..\\lib\\UIA.ahk  — the eyes on modern apps (browsers publish NOTHING
        over MSAA): UiaFromWindow, UiaFind / UiaFindById / UiaFindEdit (prefer
        this for form fields — a label and its input share one accessible
        name), UiaFindAll, UiaWaitFor, UiaName / UiaValue / UiaValueOnly /
        UiaRect (an OBJECT {x,y,w,h}, or "" for offscreen/virtualized — never
        a string) / UiaControlType, UiaFocused, UiaClickCenter / UiaClickEl
        (click for real; UiaInvoke does nothing to many inputs; the click
        helpers scroll a rect-less target into view and on false say why via
        an optional &why out-param), UiaScrollIntoView, UiaSetValue,
        UiaTextPresent, UiaDumpText, UiaDumpTree, UiaTreeFingerprint. Every
        find (UiaFromWindow, UiaFind*, UiaFindAll*, UiaFindFirst,
        UiaFindElements) takes a trailing optional &why: "" on success, else
        why it came back empty (no match after N ms, window gone, the search
        threw...). A search from a SUB-element can come back with an element
        outside it in Chrome — UiaFindFirst / UiaFindElements check and fall
        back to walking (UiaFindFirstWalk); never call ComCall(5/6) raw
      ..\\..\\lib\\Browser.ahk  — driving a browser through its keyboard UI
        without the four ways that goes wrong: BrowserEnsureDomain (verify the
        tab BEFORE typing — this is what stops a query becoming a Google
        search), BrowserGrabPage (page text, retried when the grab looks like
        a stranded-omnibox URL), BrowserUrl, BrowserTypeVerified (click, type,
        read the FIELD back — never press Enter after an unverified type)
    Full signatures and contracts: read_reference('uia') / ('browser').
    For a scraping job, start from read_reference("web-scrape") rather than
    writing the walk/capture/dedupe/resume machinery again.

    By default the code you pass lands in hotkeys/bodies/<Base>.body.ahk and
    runs as its own process; hotkeys/<Base>.ahk is just the key binding the
    master loads. That way a crash in your code ends one short-lived process
    instead of every hotkey and snippet the user owns."""
    return _guard(vk.create_hotkey_module, name, ahk_body, isolate, key)


@mcp.tool
def read_hotkey_module(
    name: Annotated[str, "The hotkey module to read, e.g. 'Toggle Timer'."],
    previous: Annotated[bool, "True = return the version the last replace "
                        "overwrote (the undo path) instead of the current "
                        "code."] = False,
) -> dict:
    """Return a hotkey module's current code. For an isolated module (the
    default) this is the body that actually runs — the half holding the steps.
    Read before changing a module, so you edit what's there instead of
    rewriting it from memory: then edit_hotkey_module (exact-match splices)
    or update_hotkey_module (pass the whole changed file back, verbatim). Don't
    feed this text to create_hotkey_module — that wraps it in a second
    generated header. body_sha256 is the content hash to pass as
    expected_sha256 to the edit/update, which then refuses if someone else
    changed the file in between. previous=True reads the replace-undo
    snapshot instead — the full text a replace or update no longer echoes
    back."""
    return _guard(vk.read_hotkey_module, name, previous)


@mcp.tool
def edit_hotkey_module(
    name: Annotated[str, "The hotkey module to edit, e.g. 'Toggle Timer'."],
    old_string: Annotated[Optional[str], _SPLICE_OLD] = None,
    new_string: Annotated[Optional[str], "The replacement text."] = None,
    edits: Annotated[Optional[list[SpliceEdit]], _EDITS_TEXT] = None,
    expected_sha256: Annotated[Optional[str], "read_hotkey_module's body_sha256. " + _SHA_TEXT] = None,
) -> dict:
    """Splice-edit a hotkey module in place — same semantics as a file Edit
    tool. This is the cheap way to fix one function: a create_hotkey_module
    replace resends the whole body, an edit sends only the changed lines.
    Read the current code with read_hotkey_module first, then splice — one
    change (old_string/new_string) or several that only load together
    (edits=[...], one load check). For an isolated module (the default) the
    change is live immediately — the body runs fresh on each press, no
    reload. The edited text is load-checked as a copy and only then moved
    into place, so a press never runs a half-edited or broken file and a
    typo'd splice never bricks anything. Returns the new body_sha256 (pass it
    as expected_sha256 next time to catch someone else's edit in between).
    Undo = call again with the two strings swapped (a batch: edits=undo_edits,
    from the reply)."""
    return _guard(vk.edit_hotkey_module, name, old_string, new_string,
                  edits=_edits_arg(edits), expected_sha256=expected_sha256)


@mcp.tool
def update_hotkey_module(
    name: Annotated[str, "The hotkey module to rewrite, e.g. 'Toggle Timer'."],
    code: Annotated[str, "The complete new file content (AutoHotkey v2), written "
                    "verbatim. For an isolated module (the default kind) this "
                    "replaces the BODY file read_hotkey_module returns — keep its "
                    "#Include and BodySingleInstance lines, the body needs them. "
                    "An in-process module's code must still define its registered "
                    "^!+<key>:: combo."],
    expected_sha256: Annotated[Optional[str], "read_hotkey_module's body_sha256. " + _SHA_TEXT] = None,
) -> dict:
    """Replace a hotkey module's code in full — read_hotkey_module's write
    half, for rewrites too broad for edit_hotkey_module's splices.
    Unlike create_hotkey_module (which wraps what you pass in a fresh
    generated header), nothing is re-wrapped: `code` IS the new file, so
    read → change → update round-trips exactly (saved as UTF-8 with LF line
    endings), and passing read_hotkey_module(name, previous=True)'s text back
    restores the banked version's content. The module's registered
    Ctrl+Alt+Shift key is always kept; an in-process module's new code must
    still define that combo — a '^!+<key>::' hotkey line (any modifier order)
    or a Hotkey("^!+<key>", ...) call, outside a comment — or the write is
    refused (the Voice Access pairing is hand-made and would silently die).
    The new code is load-checked as a copy before it replaces the file, so a
    failure leaves the file untouched; the overwritten file is banked for
    undo. Returns the new body_sha256. An isolated body is live on the next
    press with no reload; an in-process module reloads the resident master
    (and is rolled back if VoiceKit won't load with it)."""
    return _guard(vk.update_hotkey_module, name, code, expected_sha256=expected_sha256)


@mcp.tool
def create_snippet(
    abbrev: Annotated[str, "Abbreviation to type, e.g. '/addr'. No spaces, colons or backticks."],
    expansion: Annotated[str, "Text it expands to. May be multiple lines (newlines are preserved)."],
) -> dict:
    """Create a text snippet (hotstring): typing the abbreviation expands it.
    Fully automated — reloads VoiceKit (reload_note says whether it did). The
    change is load-checked and rolled
    back if it would break Snippets.ahk."""
    return _guard(vk.create_snippet, abbrev, expansion)


@mcp.tool
def create_workflow(
    name: Annotated[str, "Spoken name, e.g. 'Morning Setup'. Becomes 'open <name>'."],
    steps: Annotated[list[WorkflowStep], "Ordered steps. See WorkflowStep for the fields per type."],
) -> dict:
    """Create a multi-step workflow (the recorder's output, authored instead of
    recorded): writes workflows/<Base>.steps.txt, a generated macro stub, and a
    Start Menu shortcut. Prefer clicking by `element` name over `xy`. An
    existing workflow of the same name is replaced ('replaced': true) — only
    its steps and stub change: a companion hotkey (and the Voice Access
    pairing made by hand for it) is kept, and the result carries it as
    "hotkey" (e.g. 'Ctrl+Alt+Shift+V'; absent when there is none, as in
    list_automations). So replace in place — never delete and recreate. The
    stub is load-checked; if it fails, nothing is changed — a workflow being
    replaced is put back exactly as it was. Every step is checked first and a
    bad one is named ('Step N: ...'). Run it by saying 'open <name>'; nothing
    needs reloading."""
    abc = []
    for i, s in enumerate(steps, 1):
        try:
            abc.append(s.to_abc())
        except ValueError as e:
            # Through the privacy pipeline like every other error text: a
            # pattern echoed back can hold a path.
            raise ToolError(_protect_error(f"Step {i}: {e}", "create_workflow"))
    return _guard(vk.create_workflow, name, abc)


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------
@mcp.tool
def list_automations() -> dict:
    """List everything VoiceKit knows, with the exact voice phrases: workflows
    (+ their loop phrase), launch macros, AI actions (+ prompt preview),
    hotkey modules (+ key combo), snippets (+ expansion), and VoiceKit's own
    tools. Each launch-macro entry says what KIND it is: 'opens' (a no-code
    opener, + its target) or 'raw_script' (a hand-written application — its
    header comment rides along as 'description', and read_macro_source
    returns its full code). An automation with a companion hotkey (assigned
    via the home window's Hotkey button, for voice-free triggering) carries it
    as "hotkey"; such combos are also press_hotkey-able. Use before creating
    (name collisions) or to find what to run/edit/delete."""
    return _guard(vk.list_automations)


@mcp.tool
def read_log(
    log: Annotated[Literal["activity", "errors", "runs"],
                   "Which log: 'activity' (logs\\created.log — creations, deletions, "
                   "quarantines, and per-run lines tools write, e.g. Split Pages' "
                   "'split-pages | <saved> of <pages> | <file>'), 'errors' "
                   "(logs\\errors.log — uncaught AutoHotkey errors from VoiceKit and "
                   "every macro/body process, with script name and failing line), or "
                   "'runs' (logs\\workflow-runs.log — the engine's per-step log)."] = "activity",
    tail: Annotated[int, "How many lines from the end (default 50, max 500)."] = 50,
    filter: Annotated[Optional[str], "Case-insensitive substring; applied BEFORE the "
                      "tail, so filter='split-pages' gives that tool's last N runs "
                      "however much else happened in between."] = None,
) -> dict:
    """Read the tail of a VoiceKit log — turn 'it keeps crashing' from an
    interview into one call. A tool that fails at a DIFFERENT point each run
    (the activity log shows 'died at page 7, then 12, then 4') is the
    signature of a race; the same failure point every run is a logic bug; and
    'errors' holds the text of the error popup nobody was at the machine to
    read. Read-only."""
    return _guard(vk.read_log, log, tail, filter)


@mcp.tool
def read_workflow(name: Annotated[str, "Workflow name, e.g. 'Morning Setup'."]) -> dict:
    """Return a saved workflow's decoded steps (type + params), so you can review
    or rebuild it, and its `inputs`: what a run asks for up front and a batch
    row must answer — the ask labels, then every {{Name}} no step sets.
    `secret_inputs` lists the inputs that are passwords (a name with
    password, passcode, passphrase or the word PIN): these are asked on the
    user's screen, masked, and are never passed in, read back or saved. A
    password's stored suggested answer (an older workflow may hold one) reads
    (hidden); send it back empty."""
    return _guard(vk.read_workflow, name)


@mcp.tool
def get_bridge_map() -> dict:
    """Show the hotkey bridge registry: existing Ctrl+Alt+Shift+<key> bindings,
    which keys are still free, and the reserved keys."""
    return _guard(vk.get_bridge_map)


@mcp.tool
def server_info() -> dict:
    """Which VoiceKit MCP server you are talking to, and what else is out
    there: version, install root, the Python running it, this server's pid
    and start time, whether its code changed on disk since it started (then
    reconnect it), every other VoiceKit server.py process running, and the
    client configs that register a VoiceKit server (Claude Code's
    ~/.claude.json, Claude Desktop's config) with their command paths. Call
    it when VoiceKit's tools show up twice or one seems missing — each
    registration starts its own server with its own copy of the tools; the
    note says which duplicates are in the SAME client (the real problem) and
    which are just different clients (normal). connected_client is the
    client of this session (its MCP clientInfo name and version). Tool-name
    prefixes (mcp__voicekit__..., mcp__remote-devices__voicekit__...) come
    from the client or a bridge and can change on a reconnect; the names
    after them are stable — re-list the tools and retry. Read-only."""
    return _guard(vk.server_info, connected_client=_connected_client())


def _connected_client() -> dict | None:
    """The MCP clientInfo ({name, version[, title]}) of the session this tool
    call serves, from the FastMCP context — None outside a request or when
    the client sent none. Never raises."""
    try:
        from fastmcp.server.dependencies import get_context
        rc = get_context().request_context
        params = getattr(getattr(rc, "session", None), "client_params", None) if rc else None
        info = getattr(params, "clientInfo", None)
        if info is None:
            return None
        out = {"name": str(getattr(info, "name", "") or ""),
               "version": str(getattr(info, "version", "") or "")}
        title = getattr(info, "title", None)
        if title:
            out["title"] = str(title)
        return out
    except Exception:                   # noqa: BLE001
        return None


@mcp.tool
def inspect_focus() -> dict:
    """What currently has keyboard focus, read over UI Automation: the
    element's name, control type, value, rect, up to three ancestors, and the
    window it lives in. Read-only and side-effect-free — call it freely while
    building or debugging a module that walks focus (e.g. Tab-walking a result
    grid). The accessible name a FOCUSED element reports often differs from
    the text you'd copy off the same page, and matching against the copied
    form is the classic reason a walk silently finds nothing — check here
    before writing the predicate."""
    return _guard(vk.inspect_focus)


@mcp.tool
def dump_uia_tree(
    window: Annotated[Optional[str], "Which window: 'ahk_exe chrome.exe', 'ahk_class ...', or "
                      "a title substring. Omit for the active window."] = None,
    max_depth: Annotated[int, "How deep into the tree to walk (default 8, max 100). Web "
                         "forms nest deep — if the result's cut_at_depth is above 0, "
                         "subtrees were cut off there and a match may be below; raise "
                         "it."] = 8,
    name_filter: Annotated[Optional[str], "Case-insensitive substring; only elements whose name "
                           "contains it are listed. The walk still covers everything, so a match "
                           "keeps its real indent depth."] = None,
    max_lines: Annotated[int, "Cap on output lines (default 300, max 2000)."] = 300,
    root_id: Annotated[Optional[str], "Start the dump at the element with this automation id "
                       "instead of the whole window (max_depth then counts from it). The "
                       "result's 'root' names the element used; one that isn't there is an "
                       "error."] = None,
    root_name: Annotated[Optional[str], "Start the dump at the first element whose name is "
                         "exactly this (when there's no automation id to use; with root_id "
                         "too, the element that has both)."] = None,
    positions: Annotated[bool, "True: each line ends ' @x,y wxh' (screen pixels) or ' @none' "
                         "(no rectangle — offscreen or virtualized)."] = False,
    visible_only: Annotated[bool, "True: list only elements a click could reach — with a "
                            "rectangle, not IsOffscreen, not clipped away by a scrolling "
                            "panel or their window, and on a monitor. A line filter like "
                            "name_filter — the walk, counts and fingerprint are "
                            "unchanged."] = False,
) -> dict:
    """A window's UI Automation tree as an indented text outline — control
    types, accessible names, automation ids. Read-only and side-effect-free.
    This answers 'what is actually on screen and what is it called' before you
    write element names into a workflow or a module's UiaFind calls, instead
    of guessing from copied page text (the two routinely differ). Browsers
    expose their whole page here (they publish nothing over MSAA) — but web
    pages VIRTUALIZE: only content near the viewport is realized, so what's
    scrolled out of view can be missing from the dump entirely. Scroll and
    dump again, or navigate to items directly by URL instead of hunting.
    The result says how complete the walk was: nodes (visited), cut_at_depth
    (subtrees not shown because max_depth stopped there), budget_hit (the
    node budget ran out), and a note in plain words whenever something was
    cut — read it before concluding a name_filter match "isn't there". The
    fingerprint hashes every visited node (independent of name_filter and
    max_lines): compare it across calls at the same max_depth to see that
    the page changed even when the window title didn't — only for a walk
    that completed: a time_hit walk has none (not reproducible), and with
    budget_hit it covers only the nodes visited. The walk doesn't stop at
    max_lines, so an unfiltered dump of a big page can take seconds (up to
    the 15 s cap); lower max_depth for a quick look. To look at ONE part of
    a page (a panel, a list, a message) start at it with root_id /
    root_name, and add positions=True to see where each element sits and
    visible_only=True to leave out what is scrolled away.
    Long-run helpers for module bodies live in lib/UIA.ahk — UiaFocused,
    UiaFind, UiaFindEdit, UiaDumpTree (its &stats carries the same numbers),
    UiaTreeFingerprint and friends; every find takes an optional &why that
    says why it came back empty."""
    return _guard(vk.dump_uia_tree, window, max_depth, name_filter, max_lines,
                  root_id, root_name, bool(positions), bool(visible_only))


# ---------------------------------------------------------------------------
# Trigger / delete
# ---------------------------------------------------------------------------
@mcp.tool
def run_automation(
    name: Annotated[str, "Any spoken automation: a workflow, launch macro, AI action, "
                    "or VoiceKit tool — e.g. 'Morning Tabs'. 'loop Morning Tabs' starts "
                    "the workflow's loop companion (repeats until the user stops it). A "
                    "workflow that uses the File Explorer selection and renames or moves files "
                    "is refused without a fixture in args (a plain or test run), its loop is "
                    "refused even with args, and dry_run=True is allowed when it has no "
                    "inputs. With "
                    "test=True or dry_run=True, also an ISOLATED hotkey module's name or "
                    "phrase: its body runs directly under the shims (press_hotkey runs a "
                    "module for real)."],
    wait_seconds: Annotated[int, "0 (default) = fire-and-forget. >0 = wait up to this long "
                            "for it to finish and report the outcome. " + _CAP_TEXT +
                            " Longer runs: pass 0 and check back (read_workflow_sheet, "
                            "list_processes). A run still going when the wait ends keeps "
                            "running; still_running names its processes."] = 0,
    args: Annotated[Optional[list[str]], "Optional command-line arguments for the script "
                    "(its A_Args), one list entry per argument — passed as an argv list, no "
                    "shell, so spaces and & need no quoting. For a WORKFLOW each must be an "
                    "existing file or folder (full path; %USERPROFILE%/%TEMP% forms accepted): "
                    "they replace the File Explorer selection as {{selected_file}} / "
                    "{{selected_files}}, so a selected-file workflow can be tried on a fixture "
                    "file. Test on a sample you created under %TEMP%, not a real client file. "
                    "A raw script decides what its arguments mean; for any script, "
                    "%USERPROFILE%/%TEMP% forms and privacy tokens (<dir#..>, <file#..>) "
                    "arrive as the real path. Refused for Workflow "
                    "Studio and for 'loop <name>'."] = None,
    test: Annotated[bool, "True = a QUIET test run: MsgBox / TrayTip / InputBox / ToolTip / "
                    "FileSelect / DirSelect are logged (returned in `dialogs`) instead of "
                    "shown — MsgBox answers its default button (what Enter would), InputBox "
                    "and the file/folder pickers are CANCELLED, ToolTip returns a real but "
                    "invisible window; the macro's own OnError handlers run as on a voice "
                    "run, and an error none of them handles comes back as `uncaught_error` "
                    "(exit 3, no dialog, its OnExit callbacks skipped); VkTestMode() is true "
                    "in the macro (only — not in programs it starts). wait_seconds 0 = wait up to "
                    "the cap; on timeout the run and everything it started are KILLED. Quiet, "
                    "NOT sandboxed: Gui windows still appear and real side effects (files, "
                    "keystrokes, emails) still happen — a workflow's waitfile really waits "
                    "(within the cap; dry_run returns at once) and renamefile/movefile really "
                    "act. Refused for loops, Workflow Studio and "
                    "VoiceKit's own tools, a workflow with inputs (ask steps or a {{Name}} no "
                    "step sets), a workflow that renames/moves the selected file with no "
                    "fixture in args, a workflow that renames/moves the file a Wait for a new "
                    "file step finds in Downloads or a folder outside %TEMP% (a file arriving "
                    "there would really be renamed — use dry_run=True, or a copy watching a "
                    "folder under %TEMP%), a macro with a dialog-mode #Warn."] = False,
    dry_run: Annotated[bool, "True = a DRY run (implies test=True): keystrokes, clicks, mouse "
                       "moves and control writes (Send/SendText/SendInput..., Click, "
                       "MouseClick/Drag/Move, ControlSend/Click/SetText/Focus/SetChecked/"
                       "Choose*/AddItem/DeleteItem/SetEnabled/Show/Hide/Move/SetStyle/"
                       "ShowDropDown..., EditPaste, MenuSelect) and lib\\UIA.ahk's "
                       "UiaSetValue / UiaInvoke / UiaFocus are LOGGED instead of performed, returned in order as "
                       "`actions` (a paste records the clipboard it would paste; a Control* "
                       "call still throws if its control is missing). For a workflow the "
                       "typed text is withheld (lengths only). NOT covered: what the script "
                       "Run()s, its file and clipboard writes, window commands (WinActivate/"
                       "WinClose...), PostMessage/SendMessage, and COM/DllCall it makes "
                       "itself — VkDryRun() is true in "
                       "the script so it can skip those. A workflow's waitfile / renamefile / "
                       "movefile steps ARE covered (logged as fn + step, nothing waited for, "
                       "renamed or moved); its capture commands still run. A step that checks an action's "
                       "effect (a fill's read-back, a wait for a window) sees the screen "
                       "unchanged and may fail there."] = False,
) -> dict:
    """Trigger an automation now — the MCP equivalent of the user saying
    'open <name>', with the same working directory the voice shortcut uses
    (the macro's own folder). NOTE: this drives the real desktop (moves
    windows, types, clicks); a failing workflow step stops with a popup naming
    it. AI actions act on whatever the user currently has selected/focused.
    Loop runs repeat until stopped (Stop Looping button / Ctrl+Alt+Shift+X / a
    failing step; a workflow using {{selected_file}} with several files
    selected runs once per file and ends) — only start one when the user asked
    for looping; a loop is refused while another loop or batch is still
    running (only one runs at a time, and a second launch would cut the first
    short). A workflow that takes the File Explorer selection and renames or
    moves files would act on whatever the user has selected, so from here it
    runs only on a fixture: its loop is refused, and so is a plain or test run
    without args — pass a sample file under %TEMP% in args (with test=True), or
    use dry_run=True when it has no inputs; with inputs (which a test run
    can't answer), test a copy whose inputs are set steps. One that also
    waits for a new file in Downloads (or outside %TEMP%) is refused a test
    run too: its copy must watch a folder under %TEMP%. For workflows,
    waiting (wait_seconds > 0) returns what the run did: ok, outcome, the
    failing step and why. exit_code is not a success signal.

    Any run it waits on returns `result` — the values the macro passed to
    VkResult(value) (lib\\_Common.ahk), in order — and its `stdout`
    (FileAppend(x, "*")) and `stderr` (FileAppend(x, "**")), each when
    non-empty. The result channel is the launched macro's alone: a macro or
    program it Run()s inherits the variables but VkResult / VkTestMode
    ignore them there.

    To TEST without disturbing the user: a fixture file you created under
    %TEMP% in `args`, test=True, and VkResult in the macro for what to check
    (VkTestMode() lets it skip a real side effect). test=True returns ok,
    exit_code, result, dialogs, uncaught_error, stdout, stderr, warnings,
    load_errors (only when it didn't load: exit 2 with AutoHotkey's load
    error), timed_out and killed (possibly_left_running: COM servers such as
    EXCEL.EXE started during a run that timed out, which no kill reaches).
    What it does NOT cover: custom Gui
    windows (they still appear), anything the macro Run()s in another
    process, and real side effects — file writes, keystrokes, clicks and
    emails still happen; it is quiet, not a sandbox. For a workflow, the
    engine's own popups are suppressed too (their text is withheld — `run`
    says what failed; under a test run the engine's failure popup carries
    only the record-safe reason and the step as written, never resolved
    paths or filled-in values). A workflow's waitfile really waits (bounded
    by the call cap) and its renamefile / movefile really rename and move —
    give them a fixture in args.

    dry_run=True is the same quiet run with the input built-ins replaced
    (lib\\DryRunShim.ahk): nothing is typed or clicked, and `actions` lists
    what would have been, in order. It takes an isolated hotkey module's name
    too — the way to run a body's full sequence without touching a live
    document. Refused for a module running right now (its single-instance
    guard would end the test at once and read as a pass) and for an
    isolate=False module (no script of its own)."""
    return _guard(vk.run_automation, name, wait_seconds, args, test, dry_run)


@mcp.tool
def run_workflow_batch(
    name: Annotated[str, "The workflow to run, e.g. 'Send Invoice' (with or without a "
                    "leading 'loop')."],
    rows: Annotated[Optional[list[dict[str, str]]], "EITHER this or source. One object per "
                    "run: keys are the workflow's inputs — its ask labels plus every {{Name}} "
                    "no step sets (case-insensitive; read_workflow lists them as `inputs`), "
                    "values are that pass's answers. Every row must answer "
                    "every input except a password (read_workflow's `secret_inputs`), and a row "
                    "whose answers are all blank is refused. A row that gives a password a "
                    "value is refused: leave it out — the loop asks for it on screen."] = None,
    source: Annotated[Optional[str], "EITHER this or rows. Full path to a .csv / .tsv / .txt "
                      "or .xlsx / .xlsm whose rows feed the passes (%USERPROFILE%\\... and "
                      "%TEMP%\\... forms are fine). A CSV is read as UTF-8 (BOM or not), else "
                      "Windows-1252; ',' vs ';' vs tab is detected from the first line holding one. Save an "
                      "open workbook first — the last SAVED version is what's read. Never "
                      "written to."] = None,
    sheet: Annotated[Optional[str], "xlsx only: the tab to read (default: the active tab). "
                     "cell_range may also carry it, as 'Invoices!A2:C40'."] = None,
    cell_range: Annotated[Optional[str], "Which cells: 'A2:C40', 'A2:C' (row 2 down to the last "
                          "used row), 'A:C' (every row). Default: the whole used area. Row "
                          "numbers are sheet rows (CSV: record numbers)."] = None,
    header: Annotated[bool, "True (default): the FIRST row of the range holds the column "
                      "headers. False: no header — map every label with 'col:X' or a "
                      "number."] = True,
    columns: Annotated[Optional[dict[str, str | int]], "input (read_workflow's `inputs`) -> source column: a header "
                       "name (case-insensitive), 'col:C' (a column letter) or a column number "
                       "(A = 1). Labels left out match a header of the same name."] = None,
    require: Annotated[Optional[list[str]], "Inputs whose cell must be filled — a row "
                       "where any is blank is skipped (e.g. ['Amount'])."] = None,
    skip_if_filled: Annotated[Optional[list[str | int]], "Columns (header, 'col:B' or number) "
                              "that mark a row as already done — a row with any of them filled "
                              "is skipped (e.g. ['col:B'] for a 'done' column)."] = None,
    skip_blank: Annotated[bool, "True (default): skip rows whose mapped cells are all "
                          "blank."] = True,
    date_format: Annotated[Optional[str], "xlsx date cells: a strftime pattern, e.g. "
                           "'%m/%d/%Y'. Default ISO 'YYYY-MM-DD'."] = None,
    dry_run: Annotated[bool, "True: map, filter and report — including a preview of the "
                       "first rows' VALUES — and launch nothing. Do this first."] = False,
    preview_rows: Annotated[int, "How many mapped rows a dry run previews (default 10, "
                            "max 50)."] = 10,
    wait_seconds: Annotated[int, "0 (default) = fire-and-forget. >0 = wait up to this long "
                            "for the whole batch to finish and report the outcome. " +
                            _CAP_TEXT + " For a longer batch pass 0, then poll "
                            "read_workflow_sheet: loop_running=False means it's done and any "
                            "collected values are final."] = 0,
) -> dict:
    """Run a workflow once per row of inputs — the programmatic version of its
    loop, with no dialogs. Use this for 'do X for each of these' requests:
    e.g. a personalized message per person, one pass per row. NOTE: this
    drives the real desktop; the floating Stop Looping bar lets the user end
    it early, and a failing step stops the batch. Refused while any loop or
    batch is still running (poll read_workflow_sheet's loop_running first):
    only one runs at a time, and a second launch would cut the first short.
    Refused for a workflow that takes the File Explorer selection and
    renames or moves files: every pass would act on whatever the user has
    selected (a source dry_run, which launches nothing, is still allowed).
    Test such a workflow on a fixture instead: run_automation(name,
    args=[fixture], test=True) — or, when it has inputs (a test run can't
    answer them), the same call on a copy whose inputs are set steps; when
    it also waits for a new file in Downloads (or outside %TEMP%), that copy
    must watch a folder under %TEMP% (without inputs, run_automation(name,
    dry_run=True) previews the original).
    The workflow's inputs are its ask labels plus every {{Name}} no step
    sets — read_workflow returns them as `inputs`.

    PASSWORDS (read_workflow's `secret_inputs`) never go through a batch:
    the batch is written to a file. Leave them out of `rows`; a source
    file's password column is never mapped or read (`columns`, `require` or
    `skip_if_filled` naming one is refused). Before the first row the loop
    asks the user for the password once, on their screen, and waits for the
    answer — the reply's `asks_on_screen` names it, so `finished: false`
    then means it's waiting for the user. Only the workflow's own inputs
    sheet, which the user fills in by hand, can carry a password per row; the
    loop reads that column itself, and a dry run's preview shows (hidden)
    for a filled cell. A workflow whose only input is a password is refused
    (run its loop instead).

    Rows come from `rows` (objects you pass) OR `source` (a CSV or Excel
    range). With source, every skip happens before launch, so pass N is the
    Nth row kept and the reply says which sheet rows ran (pass_rows), which
    were skipped and why (by row number), which column each label read
    (columns), the file's source_modified time, and next_cell_range /
    resume_with for the next call. Example — a 'Send Amount' workflow whose
    inputs are Amount and Label, fed from an Invoices tab where A = amount,
    B = a 'done' mark, C = label, headers in row 3:
      run_workflow_batch('Send Amount', source='%USERPROFILE%\\Documents\\Invoices.xlsx',
        sheet='Invoices', cell_range='A3:C', columns={'Amount': 'col:A', 'Label': 'col:C'},
        require=['Amount'], skip_if_filled=['col:B'], dry_run=True)
    then the same call with dry_run=False. Values: CSV text passes exactly as
    written (leading zeros kept); an xlsx number is its stored value at
    Excel's 15-digit precision (1234.5, not 1234.4999…; 7, not 7.0; not the
    displayed '$1,234.50'), a '00000'-formatted number keeps its zeros, dates
    are YYYY-MM-DD unless date_format says otherwise, and a cell with an
    Excel error (#N/A, #REF!, ...) refuses the whole batch naming its row.
    Only a dry run's preview shows cell values.

    Where collected values (collect steps) land: with the workflow's own
    inputs sheet as source, beside each row in that sheet; otherwise
    appended to that sheet as new rows. The source file is never written.
    Read them back with read_workflow_sheet when the batch is done.

    When you wait for it (wait_seconds > 0) the reply carries what the run
    actually did, not just that the process ended: ok, outcome, the failing
    step's number/description/reason, passes done vs planned, and a
    step-by-step trace. Never read success from exit_code."""
    return _guard(vk.run_workflow_batch, name, rows, wait_seconds, source=source, sheet=sheet,
                  cell_range=cell_range, header=header, columns=columns, require=require,
                  skip_if_filled=skip_if_filled, skip_blank=skip_blank,
                  date_format=date_format, dry_run=dry_run, preview_rows=preview_rows)


@mcp.tool
def read_workflow_sheet(
    name: Annotated[str, "The workflow whose data to read, e.g. 'Send Invoice'."],
) -> dict:
    """Read a workflow's data files: its inputs sheet (ask columns plus any
    collect columns that runs have filled) and, if present, its results
    overflow file. This is how collected values get back to you after
    run_workflow_batch or a user-driven loop. Also returns loop_running —
    after a fire-and-forget batch, poll this: results are written when the
    loop ends, so loop_running=False means the data is final.

    Includes last_run (outcome, failing step and reason, passes done) whenever
    this workflow has a run record, and an empty sheet gets a note that tells
    never-ran from failed from ran-but-collected-nothing rather than reporting
    all three the same way.

    Passwords are never shown: a column whose header names one (password,
    passcode, passphrase or the word PIN) keeps its place in `columns`, but
    each filled cell reads (hidden) and an empty one stays empty (for a
    password input, the loop asks for it on screen); each file lists them as
    `hidden_columns`. That includes a collected value named like one (an
    'IP PIN' collect step): it stays in the sheet for the user only."""
    return _guard(vk.read_workflow_sheet, name)


@mcp.tool
def run_ahk_snippet(
    code: Annotated[str, "AutoHotkey v2 code (v1 will not run), executed once top to bottom. "
                    "lib\\_Common.ahk, lib\\UIA.ahk, lib\\Browser.ahk and lib\\ExplorerSel.ahk "
                    "are pre-included (UiaFocused, UiaFind, UiaFindEdit, UiaDumpTree, "
                    "UiaClickCenter, BodyStatus, BrowserEnsureDomain, BrowserGrabPage, "
                    "BrowserTypeVerified, ExplorerSelectedFiles, ...), and Out(value) is predefined — every Out() line comes back in "
                    "'output', and it takes ANY value: objects print their properties, so "
                    "Out(UiaRect(el)) just works. The process exits when the code finishes, "
                    "so hotkeys/timers/GUIs won't persist. Every pre-included name (Out, "
                    "Log, Notify, Uia*, Browser*, ...) is taken at top level — `out := 1` "
                    "won't load; use it inside a function or rename. Quote inside \"...\" "
                    "as `\" (v1's \"\" won't load), or use single quotes."],
    timeout_s: Annotated[int, "Kill the snippet — and everything it started — after this "
                         "many seconds (default 15; 0 = up to the cap). " + _CAP_TEXT +
                         " A timeout still "
                         "returns whatever Out() wrote before it, and 'killed' lists the "
                         "processes ended (a COM server it drove — ComObject('Excel."
                         "Application') — is started by Windows outside its tree: "
                         "possibly_left_running names it). To run a PROGRAM (python, git, a CLI) use "
                         "run_process instead — no cmd /c inside an AHK string; for longer "
                         "work, run_process(background=True) + read_job."] = 15,
    unmask: Annotated[bool | str | list[str], _UNMASK_TEXT] = False,
    include_module: Annotated[Optional[str], "A hotkey module's name: its FUNCTIONS and "
                              "CLASSES are included too (the isolated body, or the module "
                              "file of an isolate=False module), so you can call them without "
                              "its startup code running. Everything else in it — top-level "
                              "statements, hotkeys, labels, directives — becomes a blank line "
                              "(line numbers stay the real file's; an error in it names the "
                              "real file and line). Globals its top-level code would set are "
                              "unset: 'included_module' lists them (unset_globals) — assign "
                              "them in your code first. Class static initializers still run "
                              "at load (static_initializers). A_ScriptDir / A_ScriptFullPath / "
                              "A_ScriptName / A_LineFile in its code are the REAL body's, so a "
                              "path built from them points where the body's does (a write "
                              "lands there too); A_WorkingDir is a temp folder. There is no "
                              "whole-file mode: that would run the automation."] = None,
) -> dict:
    """Run a one-off AutoHotkey v2 snippet in a throwaway process — diagnostics
    without the registry. No bridge key, no module file, no Voice Access
    pairing, nothing to delete afterwards. Use it for probes and experiments:
    'what window titles exist right now?', 'Tab 5 times and Out() each focused
    element's name', 'does this UiaFind match anything?'. For the two commonest
    probes, inspect_focus and dump_uia_tree need no code at all. NOTE: the code
    really runs on the user's desktop — it can type and click like any module,
    so keep snippets read-only unless the user asked for action. It runs for
    at most timeout_s seconds, and that is capped at this server's per-call
    limit (the number is stated under timeout_s; a larger value is clamped
    and the reply says so).

    Errors never vanish: an uncaught runtime error exits 3 with the message
    and failing snippet line in 'output' (in sequence with your Out() lines)
    and in 'errors'; a syntax error exits 2 with the load error in 'errors'.
    A name clash or a v1-style "" quote gets a 'Hint:' line naming the cause
    (e.g. which library defines the name).

    Contracts that bite (from a real session): UiaRect returns an OBJECT
    {x,y,w,h} on success and "" when the element has no rectangle (offscreen
    or virtualized) — never a string, so check IsObject() before member
    access. UiaClickEl / UiaClickCenter / UiaClickName / UiaInvoke scroll a
    rect-less target into view first (UiaScrollIntoView) and on false name
    the reason in an optional &why out-param, e.g.
    UiaClickCenter(hwnd, name, 3000, 0, &why) — check it instead of assuming
    the click landed. Web pages VIRTUALIZE: only content near the viewport
    exists in the UIA tree, so a find that misses something 'on the page'
    means scroll it into view or navigate directly by URL —
    read_reference('web-scrape') shows the robust pattern. Every UIA /
    Browser helper with its exact signature and contract:
    read_reference('uia') / read_reference('browser').

    Privacy: a masked path pasted back INSIDE a quoted string ("%USERPROFILE%
    \\Documents\\<dir#1c2e>\\<file#3a9f>.pdf") is expanded to the real path on
    this PC; a token outside a string literal is refused. The output is masked
    like every response; unmask=[tokens] shows just those names in clear
    (audited). Masking stops
    incidental leakage only — text a snippet deliberately Out()s (a document's
    contents) is sent as is.

    Testing a module's pieces: include_module='Karbon File' plus code that
    calls one of its functions (read-only ones first) — no copy-and-cut of
    the body file needed."""
    return _guard(vk.run_ahk_snippet, code, timeout_s, include_module, _unmask=unmask)


@mcp.tool
def run_process(
    exe: Annotated[str, "The program: a name found on PATH ('python', 'git', 'ffmpeg') or a "
                   "full path to an .exe (%USERPROFILE% / %TEMP% forms and privacy tokens "
                   "accepted). .bat/.cmd/.ps1/.py are refused with the explicit form "
                   "(e.g. exe='cmd.exe', args=['/d', '/c', 'x.bat'])."],
    args: Annotated[Optional[list[str]], "Arguments, one list entry per argument — an argv "
                    "list, NO shell: spaces, quotes and & need no escaping, and nothing is "
                    "redirected or piped. An argument may span lines (python -c with "
                    "multi-line code works) — except for cmd.exe, which stops at the first "
                    "line break. %USERPROFILE%/%TEMP% forms and privacy tokens "
                    "arrive as the real path."] = None,
    cwd: Annotated[Optional[str], "Working folder (full path). Default: %TEMP% for a "
                   "foreground run, the job's own folder for a background job."] = None,
    timeout_s: Annotated[Optional[int], "Foreground: kill the program and everything it "
                         "started after this many seconds (default 30; 0 = up to the "
                         "cap). " + _CAP_TEXT +
                         " Background: its maximum lifetime (default "
                         f"{vk.JOB_DEFAULT_LIFETIME_S} s; 0 = no limit)."] = None,
    stdin: Annotated[Optional[str], "Text fed to its standard input (UTF-8). Default: "
                     "empty — a program that waits for input gets end-of-file, never a "
                     "hang."] = None,
    env: Annotated[Optional[dict[str, Optional[str]]], "Environment variables set (or, with "
                   "null, removed) on top of this server's environment. Values are never "
                   "echoed back. PYTHONIOENCODING=utf-8 and PYTHONUNBUFFERED=1 are set "
                   "unless already present (or named here), so python children print any "
                   "character and their output reaches read_job / a timed-out reply as "
                   "it is printed."] = None,
    background: Annotated[bool, "True: start it as a background JOB and return its job_id at "
                          "once — read_job polls it, stop_job ends it. For anything that "
                          f"may take longer than {_CAP} s."] = False,
    unmask: Annotated[bool | str | list[str], _UNMASK_TEXT] = False,
) -> dict:
    """Run a program directly and get its exit code, stdout and stderr — no
    shell, no AutoHotkey, no quoting layers. Use this instead of a
    run_ahk_snippet that wraps 'cmd /c python ...' in an AHK string.

    Foreground (default): blocks until it exits or timeout_s, then returns
    exit_code, stdout, stderr (decoded: UTF-8, else the console code page;
    line endings as \\n; each capped at 100 KB — the first and last 50 KB
    around a '... N bytes omitted ...' line, with *_truncated saying so),
    timed_out, killed (pid + image of every process ended) and duration_s.
    It runs hidden in a Windows job object: on a timeout — or when the
    request is cancelled — the program AND every process it started are
    ended (no orphan left holding a log file open), and so is anything it
    leaves running when it exits. NOT reached: a COM server it drives
    (Excel.Application from win32com, New-Object -ComObject) or an app it
    hands work to through the shell — Windows starts those itself, outside
    the job. After a timeout such COM servers are listed in
    possibly_left_running (never killed: one could be the user's); check
    list_processes before re-running on the same file. Start something
    meant to keep running with background=True.

    Background: returns job_id immediately; stdout/stderr go to files in
    %TEMP%\\VoiceKit\\jobs\\<id>\\. read_job(job_id) gives its state, exit
    code and output tails; stop_job ends its whole tree. A job outlives this
    server (then its exit code is unknown); timeout_s is its maximum
    lifetime. Finished job folders are pruned after 7 days (at most 50 kept).

    Output is masked like every response (paths under the profile become
    tokens); unmask=[tokens] shows just those names in clear (audited). This
    runs real programs with the user's privileges — it is as
    powerful as run_ahk_snippet."""
    return _guard(vk.run_process, exe, args, cwd, timeout_s, stdin, env, bool(background),
                  _unmask=unmask)


@mcp.tool
def read_job(
    job_id: Annotated[Optional[str], "A job_id from run_process(background=True). Omit to "
                      "list every job (id, program, state, exit code, start, duration)."] = None,
    tail_lines: Annotated[int, "How many of the last stdout/stderr lines to return "
                          "(default 50, max 500)."] = 50,
    unmask: Annotated[bool | str | list[str], _UNMASK_TEXT] = False,
) -> dict:
    """A background job's state — running / exited / killed (its lifetime
    ran out) / stopped — its exit code, duration, the tail of its stdout and
    stderr with their sizes, and any processes it left running after it
    exited. Poll this instead of blocking: it returns at once. A job started
    before this server restarted still shows its output, but its exit code
    can't be known (the reply says so). Read-only."""
    return _guard(vk.read_job, job_id, tail_lines, _unmask=unmask)


@mcp.tool
def stop_job(
    job_id: Annotated[str, "The job to stop (from run_process(background=True) or read_job)."],
    grace_s: Annotated[int, "Seconds to wait for it to finish on its own first (default 0 = "
                       "stop now). " + _CAP_TEXT] = 0,
) -> dict:
    """End a background job and everything it started (its whole process
    tree, through the Windows job object it runs in) and report what was
    killed (pid + image). Also ends processes a finished job left running.
    After a server restart it falls back to taskkill /T from the job's pid
    (checked against the process's start time, so a reused pid is never
    hit)."""
    return _guard(vk.stop_job, job_id, grace_s)


@mcp.tool
def ensure_python_env(
    env: Annotated[str, "A short name for the environment, e.g. 'pdf' — letters, digits, "
                   "'_', '-', '.'. It is the folder tools\\python\\<env>\\ in the VoiceKit "
                   "folder, and what a body passes to VkPythonExe(env)."],
    packages: Annotated[Optional[list[str]], "Requirement specs to have installed: a package "
                        "name with optional [extras] and version specifiers — 'pypdf', "
                        "'pypdf>=5', 'requests[socks]==2.32.3'. URLs, file paths, VCS links, "
                        "markers and pip options are refused. Omit to just make the "
                        "environment."] = None,
    upgrade: Annotated[bool, "True: pip install --upgrade even what is already satisfied "
                       "(needs the network; never read-only)."] = False,
    wait_s: Annotated[Optional[int], "How long to wait for an install before handing it back "
                      "as a background job (default and 0: as long as the cap allows). " +
                      _CAP_TEXT] = None,
) -> dict:
    """Give a hotkey module Python packages without touching VoiceKit's own
    Python: makes (or reuses) a virtual environment at
    <VoiceKit>\\tools\\python\\<env>\\ from the base interpreter this server
    runs on, and pip-installs the given specs into it. Returns python (the
    environment's python.exe), installed (name==version of each requested
    package), ok / state ('ready', 'installing', 'incomplete', 'failed') and
    how_to_use — AutoHotkey for a body: py := VkPythonExe('<env>')
    (lib\\_Common.ahk; "" when the environment is missing) then RunWait the
    script with it. Read-only when everything is already satisfied (one
    check, no pip). An install runs as a background job: if it outlasts the
    wait the reply carries job_id — read_job shows pip's progress, stop_job
    cancels it, and calling again afterwards only checks. Installing runs
    code from the package index with the user's privileges — install only
    what the user's task needs."""
    return _guard(vk.ensure_python_env, env, packages, bool(upgrade), wait_s)


@mcp.tool
def list_processes(
    name: Annotated[Optional[str], "Only processes whose image name contains this "
                    "(case-insensitive), e.g. 'python' or 'excel'. Omit for all."] = None,
    include_command_line: Annotated[bool, "Include each command line (default True; capped "
                                    "at 2000 characters each)."] = True,
    max_rows: Annotated[int, "Cap on rows returned (default 200, max 2000); VoiceKit's own "
                        "processes are listed first."] = 200,
) -> dict:
    """Running processes with pid, parent pid, image, start time and command
    line — and a 'voicekit' tag on VoiceKit's own: 'this MCP server',
    'VoiceKit MCP server (other instance)', 'VoiceKit master', 'module body
    <name>', 'macro <name>', 'loop <name>', 'job <id>', 'snippet',
    'run_process'. Note that 'python.exe' includes this MCP server itself:
    to know whether YOUR program is still running, check its pid (or
    read_job), never ProcessExist('python.exe'). Read-only."""
    return _guard(vk.list_processes, name, include_command_line, max_rows)


@mcp.tool
def reveal(
    token: Annotated[str, "A privacy token exactly as a response showed it — '<file#3a9f>', "
                     "'<dir#1c2e>' — or a whole masked path "
                     "('%USERPROFILE%\\Documents\\<dir#1c2e>\\<file#3a9f>.pdf')."],
) -> dict:
    """The real file/folder name behind a privacy token (WP9). Masking is on by
    default: names under the user's profile show as <dir#..>/<file#..> tokens
    because on a PC that handles client files they are often client names.
    You rarely need this — pass tokens back as-is wherever a tool acts on a path or value (they're
    expanded locally). Call reveal only when you must read the name itself
    (e.g. to tell the user which file failed). To read a name where it
    appears in a run's output instead, pass unmask=['<file#..>'] to
    run_ahk_snippet / run_process / read_job: only the tokens you list are
    shown in clear (a blanket unmask=True is refused unless the user allowed
    it in logs\\settings.ini). To learn whether a masked path still exists,
    use check_path — it reveals nothing. Every reveal is logged locally
    (token and time, never the name). <ssn#..>/<ein#..> (strict mode) are
    one-way and refused. Read-only."""
    return _guard(vk.reveal, token)


@mcp.tool
def check_path(
    path: Annotated[str, "A path exactly as a response showed it — %USERPROFILE% / %TEMP% "
                    "forms and privacy tokens welcome ('%USERPROFILE%\\Documents\\<dir#1c2e>"
                    "\\<file#3a9f>.pdf'); surrounding quotes are stripped."],
) -> dict:
    """Does this (possibly masked) path exist — without revealing any name?
    Returns exists, kind ('file' / 'dir' / 'missing', or 'unresolved' when a
    token in it won't expand), size and modified for a file, items for a
    folder (counted up to 10 000), and tokens_resolved / unknown_tokens. That
    splits the two cases a bare "doesn't exist" can't: a token this PC never
    issued (unknown_tokens lists it — re-read the listing that showed the
    path) versus a path that expanded fine but has nothing there (moved,
    renamed, deleted) — then deepest_existing is the longest part that still
    exists and missing_part the first part that doesn't (the last segment
    of the masked missing_path, so masked even when it is short or
    all digits). Read-only; not audited (nothing is revealed)."""
    return _guard(vk.check_path, path)


@mcp.tool
def press_hotkey(
    name_or_key: Annotated[str, "A hotkey module's voice phrase ('Toggle Timer'), its "
                           "file base ('ToggleTimer'), its bare key ('A', or a symbol "
                           "like '['), or — for a companion hotkey — the name of the "
                           "automation list_automations shows it under ('Record My "
                           "Steps')."],
) -> dict:
    """Trigger an always-on hotkey module by synthesizing its registered
    Ctrl+Alt+Shift combo (only combos in bridge-map.txt can be pressed, and
    the key must be one character of VoiceKit's key pool — letters, digits
    and a few measured-safe symbols). Requires the resident VoiceKit master to
    be running. Refused for the companion hotkey of a workflow that uses the
    File Explorer selection and renames or moves files: pressed from here it
    would act on whatever the user has selected."""
    return _guard(vk.press_hotkey, name_or_key)


@mcp.tool
def read_reference(
    name: Annotated[Optional[str], "A worked example ('web-scrape') or a library's "
                    "function reference — signatures and return values ('uia', "
                    "'browser'). Omit for the catalogue."] = None,
) -> dict:
    """Worked example code to copy, or a library's function reference
    (signatures and return values).

    'uia' / 'browser': every function lib\\UIA.ahk / lib\\Browser.ahk defines
    — the signature exactly as written (optional params with their defaults,
    &why / &stats out-params), a '->' line under it saying what it returns
    (including the empty / failure value — "" / 0 / false / an empty array —
    and what each &out-param holds), and the comment above it, in file order, under
    a short preamble of the rules that hold for all of them (own-process rule,
    nothing throws, UiaRect's object, search from the window root). Generated
    from the source on each read, so it matches this install — read it
    instead of probing for names with run_ahk_snippet.

    'web-scrape': start here for a 'scrape a website' request instead of
    writing a body from scratch — a complete, load-checked scraper body:
    search term, keyboard walk of the results, background-tab capture, dedupe
    file, resumable queue, varied pacing, and a stop the user (Esc) or
    stop_module can trigger. Every guard in it is there because its absence
    cost a real failed run. Copy it into hotkeys/bodies/<Base>.body.ahk and
    edit the CONFIGURE ME block; its #Include paths are already correct for
    that folder."""
    return _guard(vk.read_reference, name or "")


@mcp.tool
def read_module_status(
    name: Annotated[str, "The hotkey module to ask about, e.g. 'Web Scrape'."],
) -> dict:
    """Is this module's body still going, and how far in? Joins the two halves
    that answer it — the latest BodyStatus line it published (with how long
    ago) and whether its process is actually alive — because either alone
    misleads: a fresh-looking line from a body that died hours ago reads as
    progress, and a running body with no line reads as nothing happening. Poll
    this instead of scheduling something to notice a long run finishing.
    A body that is alive but sitting on a dialog — AutoHotkey's error dialog
    above all, the usual cause of 'the hotkey hung': every press of its key is
    ignored meanwhile — carries 'dialog' {title, text, kind, failing_line} and
    a note saying so; stop_module ends it. Read-only."""
    return _guard(vk.read_module_status, name)


@mcp.tool
def list_running() -> dict:
    """Which isolated module bodies are executing right now — name, pid, start
    time, how long, and the latest BodyStatus line each has published. The
    lifecycle view: press_hotkey starts a body, this shows it running,
    stop_module ends it. A long harvest that died shows up by being ABSENT
    here while its status line in list_automations goes stale. A body alive
    but sitting on a dialog (an error dialog above all — its key is ignored
    meanwhile) carries 'dialog' and the top note names it. Read-only."""
    return _guard(vk.list_running)


@mcp.tool
def stop_module(
    name: Annotated[str, "The hotkey module whose running body to stop, e.g. "
                    "'Web Scrape'."],
    grace_s: Annotated[int, "Seconds to wait for a graceful exit before force-killing "
                       "(default 5; 0 = kill immediately). " + _CAP_TEXT + " Less the ~10 s "
                       "the call spends around the wait (process scans, the post-kill wait), "
                       "so the whole call stays inside the cap — grace_capped says when "
                       "it was clamped."] = 5,
) -> dict:
    """Stop a module's running body process. Graceful first: drops the stop
    flag that BodyStopRequested() (lib/_Common.ahk) consumes — a body that
    checks it each loop pass finishes the item in hand and exits cleanly —
    then force-kills whatever is still alive after grace_s. Scoped to the
    named module's own PIDs, never a name-pattern kill. list_running shows
    what can be stopped; the flag is cleaned up in every path so a stop can
    never leak into the module's next run. A process this server may not end
    (e.g. one running elevated) is reported as stopped=False with
    still_running, never as stopped; a pid this server couldn't even open is
    listed in could_not_open, and a stop involving one is never "graceful"
    (how="exited" when it went away — whether it saw the flag can't be told)."""
    return _guard(vk.stop_module, name, grace_s)


@mcp.tool
def delete_automation(
    name: Annotated[str, "Name of the automation (for snippets, the abbreviation)."],
    type: Annotated[Literal["launch_macro", "workflow", "hotkey_module", "snippet", "ai_action"],
                    "Which kind to delete."],
) -> dict:
    """Delete an automation and its artifacts (script/steps file, generated stub,
    prompt file, Start Menu shortcuts, index/bridge-map/snippet line, and any
    companion hotkey the user assigned in the home window). Destructive.
    VoiceKit's own tools can't be deleted; a macro without the 'Workflow Studio'
    marker is only removed via type='launch_macro' (or 'ai_action' if it has a
    prompt file)."""
    return _guard(vk.delete_automation, name, type)


if __name__ == "__main__":
    mcp.run()
