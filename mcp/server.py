"""VoiceKit MCP server.

Exposes VoiceKit's automations as MCP tools so Claude (Desktop or Claude Code)
can BUILD them from natural language — launch macros, snippets, hotkey modules,
step-workflows, and AI text actions, the same artifacts the GUI scaffolder /
recorder write — and TRIGGER them (run_automation, press_hotkey), the same way
Voice Access does.

All file-writing lives in voicekit_writer.py (kept byte-compatible with the
AutoHotkey generators and proven so by test_conformance.py). This file is just
the MCP surface: schema, validation, thin wrappers, and the wire middleware
that keeps tools/list and every reply small.

Run:  python server.py         (stdio)   — or:  fastmcp run server.py
"""

from __future__ import annotations

import os
import sys

# Before fastmcp is imported: no update check (a request to pypi.org at every
# start, about 3 s when offline) and no banner on stderr.
os.environ.setdefault("FASTMCP_CHECK_FOR_UPDATES", "off")
os.environ.setdefault("FASTMCP_SHOW_SERVER_BANNER", "false")

import inspect
import logging
import logging.handlers
import re
import subprocess
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

import privacy
import voicekit_writer as vk

_LOG = logging.getLogger("voicekit.mcp")


def _running_as_server() -> bool:
    """True when this file is the server process itself (python server.py, or
    the fastmcp CLI) — not a test or script importing it."""
    if __name__ == "__main__":
        return True
    argv0 = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    return argv0.lower().startswith("fastmcp")


def _log_path() -> Path:
    """<root>\\logs\\mcp-server.log, or VOICEKIT_MCP_LOG (the wire tests point
    it at a temp file)."""
    return Path(os.environ.get("VOICEKIT_MCP_LOG") or (Path(vk.REPO_ROOT) / "logs" / "mcp-server.log"))


def _setup_file_log() -> bool:
    """A small rotating log for the 'voicekit' logger: the start line, startup
    problems and uncaught tool errors. Never stdout (that is the MCP pipe);
    warnings and errors also still reach stderr, which Claude Desktop keeps in
    its own MCP log. A log that can't be opened never stops the server."""
    root = logging.getLogger("voicekit")
    if getattr(root, "_vk_file_log", False):
        return True
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(path, maxBytes=256 * 1024, backupCount=1,
                                                  encoding="utf-8", delay=True)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        fh.setLevel(logging.INFO)
        err = logging.StreamHandler(sys.stderr)
        err.setLevel(logging.WARNING)
        root.addHandler(fh)
        root.addHandler(err)
        root.setLevel(logging.INFO)
        root._vk_file_log = True
        return True
    except Exception:                   # noqa: BLE001
        return False


if _running_as_server():
    _setup_file_log()

try:
    import fastmcp
    from fastmcp import FastMCP
    from fastmcp.exceptions import ToolError
except Exception:                       # noqa: BLE001 — say why in the log, then fail as before
    _LOG.exception("fastmcp could not be imported (run Setup-MCP.bat)")
    raise

try:
    from mcp.types import ToolAnnotations
except Exception:                       # noqa: BLE001 — an SDK without annotations: tools list without them
    ToolAnnotations = None


def _startup_problem(text: str) -> None:
    """Record a sentence health() and server_info report (vk.STARTUP_PROBLEMS,
    created here if the writer doesn't define it) and log it."""
    probs = getattr(vk, "STARTUP_PROBLEMS", None)
    if probs is None:
        probs = []
        vk.STARTUP_PROBLEMS = probs
    if text not in probs:
        probs.append(text)
    _LOG.warning(text)


def _fastmcp_major() -> int:
    try:
        return int(str(getattr(fastmcp, "__version__", "0")).split(".")[0])
    except (TypeError, ValueError):
        return 0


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


QUIET_CANCEL = _install_quiet_cancel()
if not QUIET_CANCEL:
    _startup_problem("This mcp SDK version isn't one VoiceKit's cancel fix knows, so a cancelled "
                     "call may drop the connection. Re-run Setup-MCP.bat.")
if _fastmcp_major() < 3:
    _startup_problem(f"VoiceKit's MCP needs fastmcp 3.x (this is "
                     f"{getattr(fastmcp, '__version__', 'unknown')}): calls run one at a time "
                     f"and a cancel can't end them. Re-run Setup-MCP.bat.")

# Used only when the session instructions can't be built from lib\ at start.
_FALLBACK_INSTRUCTIONS = (
    "VoiceKit builds and runs AutoHotkey v2 automations (v1 syntax does not load). "
    "Library signatures: read_reference('uia'), read_reference('browser'); guides: "
    "read_reference(). Paths show the profile as %USERPROFILE% and may hold privacy tokens "
    "(<file#..>): pass them back exactly as shown. Change an automation by reading it first, "
    "then edit or update it; never delete and recreate. The full instructions couldn't be "
    "built at start: call server_info.")


def _make_server() -> FastMCP:
    """FastMCP with VoiceKit's session-level instructions (built once at start
    from the libraries, see vk.server_instructions — a short static text and a
    startup problem when that fails) and its version in serverInfo when the
    installed SDK takes one."""
    kwargs: dict = {"name": "VoiceKit"}
    try:
        kwargs["instructions"] = vk.server_instructions()
    except Exception as e:                 # noqa: BLE001 — never a reason not to start
        _LOG.exception("instructions")
        kwargs["instructions"] = _FALLBACK_INSTRUCTIONS
        _startup_problem(f"The session instructions couldn't be built from lib\\ "
                         f"({type(e).__name__}); a short fallback was sent instead.")
    try:
        if "version" in inspect.signature(FastMCP.__init__).parameters:
            kwargs["version"] = vk.VERSION
    except (TypeError, ValueError):
        pass
    return FastMCP(**kwargs)


mcp = _make_server()

# The honest blocking cap (vk.max_wait_s: [MCP] MaxWaitSeconds in
# logs\settings.ini, default vk.MAX_WAIT_S = 50). Read at start for the
# parameter descriptions; every call clamps against the live setting and says
# so when it does.
_CAP = vk.max_wait_s()
# The session instructions say the cap once ("No call waits over 50 s"); a
# parameter only names it, and the reply says when it clamped.
_CAP_TEXT = f"Capped at {_CAP} s (clamped)."

# The scoped privacy opt-out shared by run_ahk_snippet, run_process and
# read_job (privacy.unmask_spec / privacy.protect, applied in _guard). The
# instructions explain unmask; the parameter only says what to pass.
_UNMASK_TEXT = ("Privacy tokens to show in clear in this answer only, e.g. ['<file#3a9f>'] "
                "(audited; read_reference('privacy')).")

# Tool annotations (MCP hints a host may use for its permission prompts).
if ToolAnnotations is not None:
    _RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    _NEW = ToolAnnotations(destructiveHint=False, openWorldHint=False)
    _REPLACE = ToolAnnotations(destructiveHint=True, idempotentHint=True, openWorldHint=False)
    _EDIT = ToolAnnotations(destructiveHint=True, idempotentHint=False, openWorldHint=False)
    _ACT = ToolAnnotations(destructiveHint=True, openWorldHint=True)
    _ENV = ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=True)
    # reveal shows a name masking hides: not marked read-only, so a host that
    # auto-approves read-only tools still asks.
    _REVEAL = ToolAnnotations(destructiveHint=False, openWorldHint=False)
else:
    _RO = _NEW = _REPLACE = _EDIT = _ACT = _ENV = _REVEAL = None


# ---------------------------------------------------------------------------
# Workflow step schema — semantic fields the LLM fills, mapped to type|a|b|c
# ---------------------------------------------------------------------------
# The fields each step type uses, in the Literal's order; '?' marks an
# optional one. WorkflowStep.to_abc refuses any other field, and the step
# schema's docstring is generated from this table, so the two can't drift.
_STEP_TABLE = {
    "run": ("target",),
    "focus": ("window", "launch?"),
    "waitwin": ("window", "seconds?"),
    "wait": ("ms", "ms_max?"),
    "waitfor": ("condition", "window", "element?", "seconds?"),
    "text": ("text",),
    "fill": ("window", "element", "value"),
    "ask": ("label", "suggestion?"),
    "collect": ("label", "element?"),
    "set": ("label", "value"),
    "capture": ("label", "command", "seconds?"),
    "module": ("module", "seconds?"),
    "waitfile": ("label", "folder?", "pattern?", "seconds?"),
    "renamefile": ("file", "new_name"),
    "movefile": ("file", "folder", "create?"),
    "keys": ("keys",),
    "click": ("window", "element?", "xy?"),
    "dblclick": ("window", "element?", "xy?"),
    "rclick": ("window", "element?", "xy?"),
    "hover": ("window", "element?", "xy?"),
    "drag": ("window", "xy"),
    "move": ("window", "position"),
    "close": ("window",),
    "if": ("condition", "window", "element?"),
    "else": (),
    "endif": (),
}
_STEP_FIELDS = {t: tuple(f.rstrip("?") for f in fs) for t, fs in _STEP_TABLE.items()}


def _step_doc() -> str:
    """WorkflowStep's docstring: the per-type field table from _STEP_TABLE
    (types with the same fields share a line entry) plus the rules a first
    call needs; the depth is in read_reference('workflow-steps')."""
    entries, seen = [], {}
    for t, fs in _STEP_TABLE.items():
        key = fs
        if key in seen:
            entries[seen[key]][0].append(t)
            continue
        seen[key] = len(entries)
        entries.append(([t], fs))
    cells = [f"{'/'.join(ts)}: {', '.join(fs) if fs else '(no fields)'}" for ts, fs in entries]
    lines, line = [], ""
    for c in cells:
        if line and len(line) + len(c) + 3 > 92:
            lines.append(line)
            line = c
        else:
            line = f"{line} | {c}" if line else c
    lines.append(line)
    return (
        "One workflow step: `type` plus the fields that type uses (? = optional); any other "
        "field is refused.\n" + "\n".join(lines) + "\n"
        "Prefer waitfor to wait, fill to click+text for a form field, and element names to xy. "
        "{{Name}} reuses an ask/collect/set/capture/waitfile value; a {{Name}} no step sets is "
        "an input of the workflow. Built-ins: {{clipboard}} {{date}} (YYYY-MM-DD) "
        "{{date:MM-DD-YYYY}} {{time}} (HH:mm) {{datetime}} {{downloads}} {{documents}} {{desktop}} {{selected_file}} "
        "{{selected_files}}. A password (password/passcode/passphrase/PIN) is an ask step with "
        "no suggestion. A capture runs a command line: quote any value in it and keep "
        "destructive commands out. More: read_reference('workflow-steps').")


class WorkflowStep(BaseModel):
    """(generated from _STEP_TABLE below — see _step_doc)"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["run", "focus", "waitwin", "wait", "waitfor", "text", "fill", "ask", "collect",
                  "set", "capture", "module", "waitfile", "renamefile", "movefile", "keys", "click",
                  "dblclick", "rclick", "hover", "drag", "move", "close", "if", "else", "endif"]
    module: Optional[str] = Field(
        None, description="An isolated hotkey module's phrase or name (list_automations).")
    window: Optional[str] = Field(
        None, description="'ahk_exe notepad.exe', 'ahk_class X' or part of the title.")
    target: Optional[str] = Field(None, description="Program, file, folder or https:// URL.")
    launch: Optional[str] = Field(None, description="Command that starts the app if no window is open.")
    seconds: Optional[int] = Field(
        None, description="Whole-second timeout (defaults: waitwin/waitfor 10, capture 30, "
        "module 60, waitfile 120; module and waitfile at most 3600).")
    file: Optional[str] = Field(
        None, description="One file: '{{Download}}', '{{selected_file}}' or a full path.")
    new_name: Optional[str] = Field(None, description="A name, not a path; the extension is kept.")
    folder: Optional[str] = Field(
        None, description="Full path (waitfile: blank = Downloads; movefile: destination).")
    pattern: Optional[str] = Field(None, description="Name pattern, e.g. '*.pdf' (* and ?).")
    create: Optional[bool] = Field(None, description="True: make a missing folder (else the run stops).")
    command: Optional[str] = Field(
        None, description="cmd.exe command line, run hidden; {{selected_file(s)}} arrive quoted, "
        "quote any other value yourself.")
    ms: Optional[int] = Field(None, description="Milliseconds (the minimum when ms_max is set).")
    ms_max: Optional[int] = Field(
        None, description="Upper bound of a random pause; use it in loops against websites.")
    text: Optional[str] = Field(None, description="Literal text to type.")
    label: Optional[str] = Field(
        None, description="The value's name, without braces (collect: its sheet column).")
    value: Optional[str] = Field(
        None, description="set: what the name stands for. fill: required, one line; '' clears.")
    suggestion: Optional[str] = Field(None, description="Prefilled answer (never for a password).")
    keys: Optional[str] = Field(None, description="AutoHotkey Send string, e.g. '{Enter}', '^s'.")
    element: Optional[str] = Field(
        None, description="On-screen name; fill: the input's label ('Amount#2', "
        "'after \"Insurance\"'); collect: blank = copy the selection; if/waitfor: the name "
        "(element*) or text (text*) to look for.")
    xy: Optional[str] = Field(
        None, description="Window-relative 'x,y' (with element: which same-named one); "
        "drag: 'x1,y1,x2,y2'.")
    position: Optional[Literal["left", "right", "top", "bottom", "max"]] = None
    condition: Optional[Literal["winexists", "winnotexists",
                                "elementexists", "elementnotexists",
                                "textvisible", "textnotvisible",
                                "clipboardchanged"]] = Field(
        None, description="win*: window open; element*: exact name present; text*: substring "
        "visible; clipboardchanged: waitfor only, needs no window.")

    def to_abc(self) -> tuple:
        """Map the semantic fields onto the on-disk type|a|b|c — nothing more.
        Every rule about what a step NEEDS lives in vk.create_workflow, so the
        writer imported directly (the fallback when the MCP connection is
        down) enforces exactly what this server does; a missing field maps
        to "" and the writer's "Step N: ..." error names it."""
        t = self.type
        # A field the type doesn't use is refused, not dropped: a rename given
        # folder= (meaning a move) must not silently become a rename in place,
        # and a set given text= must not save an empty value. Names only —
        # never the values. What a client fills in for a field it doesn't
        # mean (null, "", false, 0) carries nothing and passes; a true, a
        # non-zero number or any text is refused.
        used = _STEP_FIELDS.get(t, ())
        stray = [n for n in type(self).model_fields
                 if n != "type" and n not in used and not _unset(getattr(self, n))]
        if stray:
            article = "an" if t[:1] in "aeiou" else "a"
            uses = f"it uses {', '.join(used)}" if used else "it takes no fields"
            raise ValueError(f"{article} '{t}' step doesn't take {', '.join(stray)} — {uses}.")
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
            # element is accepted with any condition and dropped for the win*
            # and clipboard ones, which don't look for one.
            cond = self.condition or ""
            needs_elem = cond in vk.CONDS_NEEDING_ELEMENT
            if t == "waitfor" and self.seconds is not None:
                cond = f"{cond},{self.seconds}"        # waitfor|window|element|cond[,secs]
            return (t, self.window or "", (self.element or "") if needs_elem else "", cond)
        if t in ("else", "endif"):
            return (t, "", "", "")
        raise ValueError(f"unknown step type '{t}'")


WorkflowStep.__doc__ = _step_doc()


def _unset(v: Any) -> bool:
    """True for a value that says nothing: None, '', False or 0 (a stray
    field filled with a client's harmless default)."""
    return v is None or v is False or v == "" or (type(v) is int and v == 0)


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


def _int_or_text(v: str):
    """A stored number field as an int when it is one, else the text (which
    then fails the round-trip check and the step is shown raw)."""
    return int(v) if re.fullmatch(r"\d+", v.strip()) else v


def _from_abc(t: str, a: str = "", b: str = "", c: Any = "") -> dict:
    """The inverse of WorkflowStep.to_abc: an on-disk step as create_workflow's
    named fields, empty fields left out (a fill's value is kept even when
    empty: '' clears the box)."""
    d: dict = {"type": t}

    def put(k, v):
        if v not in (None, ""):
            d[k] = v

    if t == "run":
        put("target", a)
    elif t == "focus":
        put("window", a), put("launch", b)
    elif t == "waitwin":
        put("window", a)
        if b.strip():
            put("seconds", _int_or_text(b))
    elif t == "wait":
        if "-" in a:
            lo, _, hi = a.partition("-")
            put("ms", _int_or_text(lo)), put("ms_max", _int_or_text(hi))
        elif a.strip():
            put("ms", _int_or_text(a))
    elif t in ("waitfor", "if"):
        put("window", a), put("element", b)
        cond, _, secs = (c or "").partition(",")
        put("condition", cond.strip())
        if t == "waitfor" and secs.strip():
            put("seconds", _int_or_text(secs))
    elif t in ("text", "keys"):
        put(t, a)
    elif t == "fill":
        put("window", a), put("element", b)
        d["value"] = c if c is not None else ""
    elif t == "ask":
        put("label", a), put("suggestion", b)
    elif t == "collect":
        put("label", a), put("element", b)
    elif t == "set":
        put("label", a), put("value", b)
    elif t == "capture":
        put("label", a), put("command", b)
        if (c or "").strip():
            put("seconds", _int_or_text(c))
    elif t == "module":
        put("module", a)
        if b.strip():
            put("seconds", _int_or_text(b))
    elif t == "waitfile":
        put("label", a)
        if b:
            parts = vk.where_parts(b)
            put("folder", parts["folder"]), put("pattern", parts["pattern"])
        if (c or "").strip():
            put("seconds", _int_or_text(c))
    elif t == "renamefile":
        put("file", a), put("new_name", b)
    elif t == "movefile":
        put("file", a), put("folder", b)
        if (c or "").strip().lower() == "create":
            d["create"] = True
    elif t in ("click", "dblclick", "rclick", "hover"):
        put("window", a), put("element", b), put("xy", c)
    elif t == "drag":
        put("window", a), put("xy", c)
    elif t == "move":
        put("window", a), put("position", b)
    elif t == "close":
        put("window", a)
    return d


def _step_for_caller(s: dict) -> dict:
    """One read_workflow step ({type,a,b,c}) in create_workflow's named-field
    shape — checked by mapping it straight back, so what a caller sends back
    saves the same line. A step that can't be expressed that way (a hand-edited
    line) stays {type,a,b,c} with raw=True."""
    t, a, b, c = s.get("type", ""), s.get("a", ""), s.get("b", ""), s.get("c", "")
    tries = [_from_abc(t, a, b, c)]
    if t == "waitfile" and b:
        # where_parts tidies a <where>; the untouched text as folder or
        # pattern alone may be the exact original.
        tries += [{**tries[0], "folder": b, "pattern": None}, {**tries[0], "folder": None, "pattern": b}]
    for d in tries:
        d = {k: v for k, v in d.items() if v is not None}
        try:
            if WorkflowStep(**d).to_abc() == (t, a, b, c):
                return d
        except Exception:               # noqa: BLE001 — not expressible: shown raw
            pass
    return {"type": t, "a": a, "b": b, "c": c, "raw": True}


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
                           segment_fields=vk.SEGMENT_FIELDS.get(fn_name, ()),
                           text_fields=vk.TEXT_FIELDS.get(fn_name, ()))


# The replies that always carry the full health block; every other reply
# carries a slim one, and only when something is wrong.
_FULL_HEALTH = ("server_info", "list_automations")
# Fields that describe a healthy install, or repeat the note ('problems'),
# and are left out of the slim block.
_HEALTH_ROUTINE = {"version", "install_root", "pid", "heartbeat_age_s", "modules_loaded", "privacy",
                   "problems", "privacy_not_masked"}
# What the privacy mode does NOT mask, one fixed sentence per mode, on
# server_info's block only (read once a session; field feedback 2026-12-23:
# 'privacy: paths' alone read as "everything private is hidden"). Fixed
# text, never built from data, so it can't drift from what protect() does:
# change it with privacy.protect and the guide's 'What masking is not'.
_PRIVACY_NOT_MASKED = {
    "paths": ("Not masked: page and UIA text, Out() and program output, VkResult values, "
              "sheet cells, dialog text (only file names with an extension in it are), names "
              "that never appear in a path, and authored source - read_reference('privacy', "
              "find='masking is not')."),
    "strict": ("Not masked: page and UIA text, Out() and program output, VkResult values, "
               "sheet cells, error dialogs (file names with an extension in them are; a "
               "script's message goes as its length), names never in a path, and authored "
               "source; SSN/EIN numbers are, outside source - read_reference('privacy', "
               "find='masking is not')."),
    "off": "Nothing is masked: only %USERPROFILE% and %TEMP% are shortened.",
}
_HEALTH_OK = {"master_running": True, "server_stale": False, "ahk_found": True, "cancel_safe": True}
_HEALTH_ALARMS = {"master_running", "master_restarting", "quarantined", "safe_mode", "last_error",
                  "server_stale"}


def _health_block(name: str) -> dict | None:
    """What the reply of tool `name` carries as 'voicekit': the full health
    (plus the privacy mode) for server_info and list_automations; for any
    other tool nothing when all is well, else only the abnormal fields and
    the note — VoiceKit is one process holding every hotkey, and a reply is
    how a caller learns it went down."""
    h = vk.health()
    ps = privacy.settings(vk.REPO_ROOT)
    h["privacy"] = ps["mode"]
    if ps.get("note"):
        h["note"] = (h.get("note", "") + " " + ps["note"]).strip()
    if name in _FULL_HEALTH:
        if name == "server_info":
            # server_info's own reply carries these (so they arrive even if
            # this block can't be built): once is enough.
            for k in ("version", "install_root", "server_stale"):
                h.pop(k, None)
            h["privacy_not_masked"] = _PRIVACY_NOT_MASKED.get(ps["mode"],
                                                              _PRIVACY_NOT_MASKED["strict"])
        return h
    slim = {k: v for k, v in h.items()
            if k not in _HEALTH_ROUTINE and _HEALTH_OK.get(k, object()) != v
            and v not in (None, "", [], {})}
    if not h.get("note") and not (set(slim) & _HEALTH_ALARMS):
        return None
    if ps.get("note"):
        slim["privacy"] = ps["mode"]
    return slim


def _raised_by_popen(e: BaseException) -> bool:
    tb = e.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_name in ("_execute_child", "__init__") and \
                "subprocess" in tb.tb_frame.f_code.co_filename:
            return True
        tb = tb.tb_next
    return False


def _ahk_missing(e: OSError) -> bool:
    """True when the OSError is AutoHotkey itself not being there: its path in
    the error, or a launch that failed while the exe is missing."""
    fn = getattr(e, "filename", None)
    try:
        if fn and os.path.normcase(os.path.abspath(str(fn))) == \
                os.path.normcase(os.path.abspath(str(vk.AHK_EXE))):
            return True
    except (TypeError, ValueError):
        pass
    return (fn is None and isinstance(e, FileNotFoundError) and _raised_by_popen(e)
            and not os.path.isfile(str(vk.AHK_EXE)))


def _os_error_text(e: BaseException) -> str:
    """The plain-words text of an OSError or subprocess failure _guard caught.
    A path comes LAST: privacy masking turns a missing name under the profile
    into a token that runs on to the next '.word', so words after a path
    would be swallowed (the same shape as vk._ahk_missing_note)."""
    if isinstance(e, OSError):
        what = getattr(e, "filename", None)
        reason = getattr(e, "strerror", None)
        if not reason:
            reason = str(e)
            if what:                     # str(e) carries the path itself: keep it last only
                reason = reason.replace(f": '{what}'", "").replace(str(what), "the file")
        reason = str(reason).rstrip(". ")
        if _ahk_missing(e):
            return (f"Couldn't run AutoHotkey ({reason}). Is AutoHotkey v2 installed? Set the "
                    f"VOICEKIT_AHK env var if it's somewhere else. Looked for: {vk.AHK_EXE}")
        the_file = f" The file: {what}" if what else ""
        if isinstance(e, FileNotFoundError):
            return f"File error: a file isn't there ({reason}).{the_file}"
        return (f"File error ({type(e).__name__}): {reason}. Is it open in another program, or "
                f"read-only?{the_file}")
    if isinstance(e, subprocess.CalledProcessError):
        tail = e.stderr or e.output or ""
        if isinstance(tail, bytes):
            tail = tail.decode("utf-8", "replace")
        tail = " ".join(str(tail).split())[-300:]
        return (f"A command VoiceKit ran failed (exit code {e.returncode})"
                + (f": {tail}" if tail else "."))
    if isinstance(e, subprocess.TimeoutExpired):
        return f"A command VoiceKit ran didn't finish within {e.timeout} s."
    return f"A command VoiceKit ran failed: {e}"


def _guard(fn, *args, _unmask=False, **kwargs):
    """Run a writer call, turning its errors into ToolErrors — and attach the
    state of the always-on layer (see _health_block) to dict results.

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
        raise ToolError(_protect_error(_os_error_text(e), name, privacy.take_expanded()))
    except Exception as e:              # noqa: BLE001
        # Anything else (a KeyError carrying a path, a bug) would otherwise
        # reach the client as FastMCP's own error text — unmasked.
        _LOG.exception("tool %s", name)
        raise ToolError(_protect_error(f"Internal error in {name or 'the tool'} "
                                       f"({type(e).__name__}): {e}", name,
                                       privacy.take_expanded()))
    finally:
        vk.CURRENT_REQUEST.reset(req_token)
        vk.request_done(req_key)    # a cancel that arrived is no longer pending
    known = privacy.take_expanded()
    # Only dict results carry it: to_abc() and friends return tuples.
    if isinstance(result, dict) and "voicekit" not in result:
        try:
            block = _health_block(name)
            if block is not None:
                result["voicekit"] = block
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
        _LOG.exception("privacy masking")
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
# Wire middleware: a small tools/list, text-only replies, plain-words
# argument errors, two safe argument coercions, and a filter that keeps
# argument values out of fastmcp's own log.
# ---------------------------------------------------------------------------
def _unwrap_null(schema: dict) -> tuple[dict, bool]:
    """(the schema without a 'null' alternative, whether null was allowed)."""
    if not isinstance(schema, dict):
        return {}, False
    alts = schema.get("anyOf")
    if isinstance(alts, list) and any(isinstance(a, dict) and a.get("type") == "null" for a in alts):
        rest = [a for a in alts if not (isinstance(a, dict) and a.get("type") == "null")]
        base = dict(rest[0]) if len(rest) == 1 else {"anyOf": rest}
        return base, True
    return schema, schema.get("type") == "null"


def _compact_prop(schema: dict) -> dict:
    """One property's listed schema without pydantic's noise: an anyOf of [X,
    null] becomes X and a null default goes. What a call may send is
    unchanged — arguments are validated against the Python signature, which
    still takes null."""
    if not isinstance(schema, dict):
        return schema
    base, nullable = _unwrap_null(schema)
    out = dict(base) if nullable else dict(schema)
    if nullable:
        for k, v in schema.items():
            if k not in ("anyOf",) and k not in out:
                out[k] = v
    if out.get("default", 0) is None:
        out.pop("default")
    return _compact_schema(out)


def _compact_schema(schema: dict) -> dict:
    """Compact every property of an object schema, its array items' and its
    $defs' properties (the step model's fields) — never a dict's value
    schema, where null can mean something (run_process's env)."""
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    if isinstance(out.get("properties"), dict):
        out["properties"] = {k: _compact_prop(v) for k, v in out["properties"].items()}
    if isinstance(out.get("items"), dict) and "properties" in out["items"]:
        out["items"] = _compact_schema(out["items"])
    if isinstance(out.get("$defs"), dict):
        out["$defs"] = {k: _compact_schema(v) for k, v in out["$defs"].items()}
    return out


def _fold_case(p: dict, v: Any) -> Any:
    """v lowercased when it differs only by case from an option of an
    all-lowercase enum (step types, conditions, read_log's log); else v."""
    base, _ = _unwrap_null(p)
    opts = base.get("enum")
    if isinstance(v, str) and isinstance(opts, list) and v not in opts \
            and all(isinstance(o, str) and o == o.lower() for o in opts) and v.lower() in opts:
        return v.lower()
    return v


def _item_props(schema: dict, p: dict) -> dict:
    """The properties of an array parameter's object items ($ref resolved
    against the tool's $defs), or {}."""
    base, _ = _unwrap_null(p)
    items = base.get("items") if base.get("type") == "array" else None
    if not isinstance(items, dict):
        return {}
    ref = items.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        items = ((schema or {}).get("$defs") or {}).get(ref[len("#/$defs/"):]) or {}
    props = items.get("properties")
    return props if isinstance(props, dict) else {}


def _coerce_args(schema: dict, args: dict) -> dict:
    """Two safe repairs before validation: null for an optional parameter
    that isn't nullable and isn't true/false means 'not given' (its default);
    and a value that differs only by case from an all-lowercase option is
    that option — top-level parameters and the fields of a list's objects (a
    step's type, condition, position) alike. Nothing else is repaired: a
    string where a list is wanted, or null for a true/false flag (test,
    dry_run, ...), is refused in plain words rather than turned into a
    different call."""
    props = (schema or {}).get("properties") or {}
    out, changed = dict(args), False
    for k, v in args.items():
        p = props.get(k)
        if not isinstance(p, dict):
            continue
        base, nullable = _unwrap_null(p)
        if v is None:
            if not nullable and base.get("type") != "boolean" and "default" in p:
                del out[k]
                changed = True
            continue
        if isinstance(v, list):
            ip = _item_props(schema, p)
            if ip:
                items, touched = [], False
                for it in v:
                    if isinstance(it, dict):
                        new = {f: (_fold_case(ip[f], x) if isinstance(ip.get(f), dict) else x)
                               for f, x in it.items()}
                        if new != it:
                            it, touched = new, True
                    items.append(it)
                if touched:
                    out[k], changed = items, True
            continue
        folded = _fold_case(p, v)
        if folded is not v:
            out[k], changed = folded, True
    return out if changed else args


def _expects(schema: dict | None) -> str:
    """'must be ...' for a parameter, in words, from its schema."""
    base, _ = _unwrap_null(schema or {})
    if "enum" in base:
        # Every option, so a caller can see the one it meant exists (the 26
        # step types fit); only a list far longer than that is cut.
        opts = ", ".join(str(o) for o in base["enum"])
        if len(opts) > 260:
            opts = opts[:257].rsplit(", ", 1)[0] + ", ..."
        return f"must be one of {opts}"
    t = base.get("type")
    if t == "array":
        it = (base.get("items") or {}).get("type")
        return {"string": "must be a list of strings", "object": "must be a list of objects"}.get(
            it, "must be a list")
    words = {"integer": "must be a whole number", "number": "must be a number",
             "boolean": "must be true or false", "string": "must be a string",
             "object": "must be an object"}
    if t in words:
        return words[t]
    if "anyOf" in base:
        kinds = []
        for a in base["anyOf"]:
            k = {"boolean": "true/false", "string": "a string", "array": "a list",
                 "integer": "a whole number", "object": "an object"}.get(a.get("type"), "")
            if k and k not in kinds:
                kinds.append(k)
        if kinds:
            return "must be " + " or ".join(kinds)
    return "has the wrong type"


_ERR_WORDS = {"string_type": "must be a string", "int_type": "must be a whole number",
              "int_parsing": "must be a whole number", "int_from_float": "must be a whole number",
              "bool_type": "must be true or false", "bool_parsing": "must be true or false",
              "list_type": "must be a list", "dict_type": "must be an object",
              "model_type": "must be an object", "model_attributes_type": "must be an object",
              "float_type": "must be a number", "float_parsing": "must be a number"}


# What a list parameter looks like, for the caller who sent something else
# (a string is never turned into a one-item list: 'status --short' as one
# argument is a different call).
_LIST_FORMS = {
    ("run_process", "args"): "one entry per argument, e.g. ['-c', 'print(1)']",
    ("run_automation", "args"): "one entry per argument, e.g. ['%TEMP%\\sample.pdf']",
    ("ensure_python_env", "packages"): "one entry per package, e.g. ['pypdf>=5', 'requests']",
    ("run_workflow_batch", "rows"): "one {input: value} object per pass, e.g. [{'Client': 'Smith'}]",
    ("run_workflow_batch", "require"): "one input name per entry, e.g. ['Amount']",
    ("run_workflow_batch", "skip_if_filled"): "one column per entry, e.g. ['Done']",
    ("create_workflow", "steps"): "one object per step, e.g. [{'type': 'wait', 'ms': 500}]",
    ("edit_macro", "edits"): "e.g. [{'old_string': 'a', 'new_string': 'b'}]",
    ("edit_hotkey_module", "edits"): "e.g. [{'old_string': 'a', 'new_string': 'b'}]",
}


def _arg_error_text(tool: str, schema: dict, errors: list, args: dict) -> str:
    """A failed argument validation in plain words, from the tool's own
    schema: names the parameter and what it accepts, never an argument's
    value (it may be client data) and never a key the caller sent that isn't
    one of the schema's own names. Never raises: a shape it can't describe
    gets one generic sentence."""
    props = (schema or {}).get("properties") or {}
    takes = ", ".join(props) or "no parameters"
    try:
        return _arg_error_parts(tool, props, takes, errors, args or {})
    except Exception:                    # noqa: BLE001 — any shape: a plain sentence
        return f"{tool}: the arguments don't match its parameters ({takes})."


def _nearest_name(given, names) -> str:
    """The one schema name clearly close to what the caller typed (case
    ignored), or ''. Only the schema's own name is ever printed: the
    caller's key or value is compared, never shown."""
    import difflib
    if not isinstance(given, str) or not given:
        return ""
    low: dict = {}
    for n in names:
        if isinstance(n, str):
            low.setdefault(n.lower(), n)
    if given.lower() in low:
        return ""                        # the same name: not a near miss
    hit = difflib.get_close_matches(given.lower(), list(low), n=1, cutoff=0.75)
    return low[hit[0]] if hit else ""


def _did_you_mean(given, names) -> str:
    near = _nearest_name(given, names)
    return f" Did you mean {near}?" if near else ""


def _arg_error_parts(tool: str, props: dict, takes: str, errors: list, args: dict) -> str:
    # Names that may appear in a message: the schema's own. Anything else in
    # a loc is what the caller typed.
    known = set(props) | set(WorkflowStep.model_fields) | set(SpliceEdit.model_fields)

    def nm(x, alt: str) -> str:
        return x if isinstance(x, str) and x in known else alt

    parts: list = []
    for err in errors if isinstance(errors, list) else []:
        if not isinstance(err, dict):
            continue
        loc = tuple(err.get("loc") or ())
        typ = str(err.get("type") or "")
        top = loc[0] if loc else ""
        if typ in ("unexpected_keyword_argument", "extra_forbidden") and len(loc) <= 1:
            parts.append(f"{tool} was given an unknown parameter."
                         f"{_did_you_mean(top, props)} It takes: {takes}.")
            continue
        if not (isinstance(top, str) and top in props):
            parts.append(f"{tool}: the arguments don't match its parameters ({takes}).")
            continue
        base, _ = _unwrap_null(props[top])
        given = args.get(top, ...)
        if len(loc) <= 1:
            if typ in ("missing_argument", "missing"):
                parts.append(f"{tool} needs {top}.")
            elif given is None and base.get("type") == "boolean":
                dflt = props[top].get("default")
                parts.append(f"{tool}: {top} can't be null - give true or false"
                             + (f" (or leave it out for {str(dflt).lower()})."
                                if isinstance(dflt, bool) else "."))
            elif base.get("type") == "array" and not isinstance(given, list):
                form = _LIST_FORMS.get((tool, top))
                parts.append(f"{tool}: {top} must be a list, {form}." if form
                             else f"{tool}: {top} {_expects(props[top])}.")
            elif typ in ("greater_than_equal", "greater_than"):
                ctx = err.get("ctx") or {}
                lim = ctx.get("ge", ctx.get("gt"))
                parts.append(f"{tool}: {top} must be {lim} or more." if typ == "greater_than_equal"
                             else f"{tool}: {top} must be more than {lim}.")
            else:
                parts.append(f"{tool}: {top} {_expects(props[top])}.")
            continue
        if top == "steps" and isinstance(loc[1], int):
            n = loc[1] + 1
            field = nm(loc[2], "") if len(loc) > 2 else ""
            st = None
            try:
                st = (args.get("steps") or [])[loc[1]].get("type")
            except (AttributeError, IndexError, TypeError, KeyError):
                pass
            st = st if isinstance(st, str) and st in _STEP_FIELDS else None
            if typ == "extra_forbidden":
                uses = f" - a '{st}' step uses {', '.join(_STEP_FIELDS[st]) or 'no fields'}" \
                    if st else ""
                fields = _STEP_FIELDS[st] if st else \
                    [f for f in WorkflowStep.model_fields if f != "type"]
                near = _did_you_mean(loc[2] if len(loc) > 2 else None, fields)
                parts.append(f"step {n} has an unknown field{uses}.{near} See "
                             f"read_reference('workflow-steps').")
            elif typ == "missing":
                parts.append(f"step {n} needs {field or 'a type'}.")
            elif typ in ("literal_error", "enum") and field:
                step_props = (WorkflowStep.model_json_schema().get("properties") or {})
                near = ""
                if field == "type":
                    try:
                        near = _nearest_name((args.get("steps") or [])[loc[1]].get("type"),
                                             _STEP_FIELDS)
                    except (AttributeError, IndexError, TypeError, KeyError):
                        pass
                parts.append(f"step {n}: {field} {_expects(step_props.get(field))}."
                             + (f" Did you mean {near}?" if near else ""))
            else:
                parts.append(f"step {n}: {field or 'it'} {_ERR_WORDS.get(typ, 'has the wrong type')}.")
            continue
        if isinstance(loc[1], str):
            # A dict's key (it may be client data, never shown) or the member
            # of a union pydantic tried: one sentence for the parameter.
            if base.get("type") == "object" and not base.get("properties"):
                parts.append(f"{tool}: a value in {top} {_ERR_WORDS.get(typ, 'has the wrong type')}.")
            else:
                parts.append(f"{tool}: {top} {_expects(props[top])}.")
            continue
        idx = next((x for x in loc[1:] if isinstance(x, int)), None)
        where = f"{top} entry {idx + 1}" if idx is not None else top
        last = loc[-1]
        if typ == "extra_forbidden":
            parts.append(f"{tool}: {where} has an unknown field.")
        elif typ == "missing":
            parts.append(f"{tool}: {where} needs {nm(last, 'a field')}.")
        elif typ == "literal_error":
            exp = str((err.get("ctx") or {}).get("expected") or "")
            parts.append(f"{tool}: {where} must be {exp}." if exp and len(exp) < 160
                         else f"{tool}: {where} isn't one of the allowed values.")
        else:
            inner = "a value in " if len(loc) > 2 else ""
            parts.append(f"{tool}: {inner}{where} {_ERR_WORDS.get(typ, 'has the wrong type')}.")
    out: list = []
    for i, p in enumerate(dict.fromkeys(parts)):
        if i == 0 and not p.startswith(tool):
            p = f"{tool}: {p}"
        elif i and p.startswith(f"{tool}: "):
            p = p[len(tool) + 2:]
        if out and len(" ".join(out)) + len(p) > 240:
            rest = len(dict.fromkeys(parts)) - len(out)
            out.append(f"(+{rest} more)")
            break
        out.append(p)
    text = " ".join(out) or f"{tool}: the arguments don't match its parameters ({takes})."
    return text if len(text) <= 300 else text[:297] + "..."


try:
    from fastmcp.exceptions import ValidationError as _ArgValidationError
    from fastmcp.server.middleware import Middleware as _Middleware
    from fastmcp.tools import ToolResult as _ToolResult
except Exception:                        # noqa: BLE001 — older fastmcp: no wire middleware
    _Middleware = None


_LISTED_CLASSES: dict = {}


def _drop_listed_meta(tool) -> None:
    """A listed tool copy without fastmcp's own _meta ({"fastmcp": {"tags":
    []}} on every tool, about 1.2K of tools/list that no client reads): the
    copy's class becomes a subclass whose to_mcp_tool sends no _meta. A tool
    that sets meta of its own keeps it."""
    if getattr(tool, "meta", None) or getattr(tool, "tags", None):
        return
    cls = type(tool)
    sub = _LISTED_CLASSES.get(cls)
    if sub is None:
        def to_mcp_tool(self, **overrides):
            overrides.setdefault("_meta", None)
            return cls.to_mcp_tool(self, **overrides)
        sub = type(cls.__name__, (cls,), {"to_mcp_tool": to_mcp_tool, "__module__": __name__})
        _LISTED_CLASSES[cls] = sub
    object.__setattr__(tool, "__class__", sub)


if _Middleware is not None:
    class VkWire(_Middleware):
        """tools/list: no outputSchema, no fastmcp _meta and compact input
        schemas. tools/call:
        the argument coercions of _coerce_args, a validation failure in plain
        words (_arg_error_text), and a successful reply as its text content
        only — the same JSON was sent a second time as structuredContent."""

        async def on_list_tools(self, context, call_next):
            tools = await call_next(context)
            out = []
            for t in tools:
                try:
                    c = t.model_copy(update={"parameters": _compact_schema(t.parameters),
                                             "output_schema": None})
                    _drop_listed_meta(c)
                    out.append(c)
                except Exception:        # noqa: BLE001 — a tool listed as it was beats none
                    out.append(t)
            return out

        async def on_call_tool(self, context, call_next):
            msg = context.message
            name = getattr(msg, "name", "") or ""
            args = msg.arguments if isinstance(getattr(msg, "arguments", None), dict) else {}
            schema: dict = {}
            try:
                tool = await context.fastmcp_context.fastmcp.get_tool(name)
                schema = getattr(tool, "parameters", None) or {}
            except Exception:            # noqa: BLE001 — unknown tool: the server says so
                tool = None
            if schema and args:
                fixed = _coerce_args(schema, args)
                if fixed is not args:
                    context = context.copy(message=msg.model_copy(update={"arguments": fixed}))
                    args = fixed
            try:
                result = await call_next(context)
            except _ArgValidationError as e:
                errors = []
                try:
                    cause = e.__cause__
                    errors = cause.errors(include_url=False) if hasattr(cause, "errors") else []
                except Exception:        # noqa: BLE001 — the generic sentence then
                    pass
                # Through the privacy pipeline like every other error text.
                raise ToolError(_protect_error(_arg_error_text(name, schema, errors, args),
                                               name)) from None
            if isinstance(result, _ToolResult) and not result.is_error \
                    and result.structured_content is not None:
                return _ToolResult(content=result.content, meta=result.meta)
            return result

    mcp.add_middleware(VkWire())


class _NoArgValues(logging.Filter):
    """fastmcp logs a failed argument validation with pydantic's error list,
    which carries every rejected INPUT value — a password in a batch row, a
    client's path — to stderr, which a client keeps in its MCP log on disk.
    The record keeps the tool name only; the caller already got the
    plain-words reason."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if str(record.msg).startswith("Invalid arguments for tool"):
                if isinstance(record.args, tuple) and record.args:
                    tool = str(record.args[0])
                else:               # a pre-formatted message: the name is at its start
                    m = re.match(r"Invalid arguments for tool '([\w.-]{1,64})'", str(record.msg))
                    tool = m.group(1) if m else "?"
                record.msg = "Invalid arguments for tool %r (the values are not logged)"
                record.args = (tool,)
                record.exc_info = record.exc_text = None
        except Exception:                # noqa: BLE001 — never drop a record by accident
            record.msg, record.args = "Invalid arguments for a tool (the values are not logged)", ()
        return True


_ARG_LOG_FILTER = _NoArgValues()
for _lg in ("fastmcp.server.server", "fastmcp.server"):
    logging.getLogger(_lg).addFilter(_ARG_LOG_FILTER)



# ---------------------------------------------------------------------------
# Create tools
# ---------------------------------------------------------------------------
@mcp.tool(annotations=_NEW)
def create_launch_macro(
    name: Annotated[str, "Spoken name without 'open ', e.g. 'Meeting Notes'."],
    ahk_body: Annotated[Optional[str], "AutoHotkey v2 code, run top to bottom (it #Includes "
                        "lib\\_Common.ahk). Omit for a placeholder."] = None,
    opens: Annotated[Optional[str], "Instead of code: an app, file, folder or https:// URL "
                     "to open."] = None,
) -> dict:
    """Create a launch macro: a script with a Start Menu entry, run by saying 'open <name>'.
    Give `opens` (no code) or `ahk_body`, not both; it is load-checked and nothing is kept on
    failure. A taken name is refused: change an existing macro with edit_macro / update_macro.
    Taking the File Explorer selection, returning values (VkResult), test mode:
    read_reference('modules')."""
    return _guard(vk.create_launch_macro, name, ahk_body, opens)


# One text each for both read tools and both update tools.
_VERSION_TEXT = "'list', 'previous' or a listed id: a saved earlier version."
_PART_TEXT = ("'outline', 'N-M' (lines), 'find:<text>' or a function's name; the sha256 "
              "is still the whole file's.")
_RESTORE_TEXT = "Instead of new code: 'previous' or a version id to put back."
_DRAFT_TEXT = "Its draft, which no press runs (enable_module)."


@mcp.tool(annotations=_RO)
def read_macro_source(
    name: Annotated[str, "The macro, e.g. 'Split Pages'."],
    version: Annotated[Optional[str], _VERSION_TEXT] = None,
    part: Annotated[Optional[str], _PART_TEXT] = None,
) -> dict:
    """The full source of a macros\\ script (launch macro, raw_script tool, AI action, or a
    workflow stub, whose steps file is canonical), with kind and source_sha256 (edit_macro /
    update_macro's expected_sha256). Read before changing a macro."""
    return _guard(vk.read_macro_source, name, False, version, part)


class SpliceEdit(BaseModel):
    # No docstring or field descriptions: the edits parameter's text says it
    # all, and this schema is listed under edit_macro and edit_hotkey_module.
    model_config = ConfigDict(extra="forbid")
    old_string: str
    new_string: str


def _edits_arg(edits):
    """edits as plain dicts for the writer (None stays None)."""
    return None if edits is None else [e.model_dump() if isinstance(e, BaseModel) else e
                                       for e in edits]


_EDITS_TEXT = ("Or several {old_string, new_string} splices, applied in order with one load "
               "check (changes that only load together).")
_SHA_TEXT = "refused if the file changed since."
_SPLICE_OLD = "Exact text to replace; must match exactly once (whitespace included)."


@mcp.tool(annotations=_REPLACE)
def update_macro(
    name: Annotated[str, "The macro, exactly as listed."],
    ahk_source: Annotated[Optional[str], "The complete new AutoHotkey v2 file; keep its "
                          "#Include lines."] = None,
    expected_sha256: Annotated[Optional[str], "read_macro_source's source_sha256; " + _SHA_TEXT] = None,
    restore: Annotated[Optional[str], _RESTORE_TEXT] = None,
) -> dict:
    """Replace a macro's whole source (for a small change prefer edit_macro). Load-checked as
    a copy first, so a failure changes nothing; the last 10 versions are kept
    (read_macro_source(version='list')). Refused for VoiceKit's own tools and workflow stubs
    (use create_workflow)."""
    return _guard(vk.update_macro, name, ahk_source, expected_sha256=expected_sha256,
                  restore=restore)


@mcp.tool(annotations=_EDIT)
def edit_macro(
    name: Annotated[str, "The macro, exactly as listed."],
    old_string: Annotated[Optional[str], _SPLICE_OLD] = None,
    new_string: Annotated[Optional[str], "The replacement text."] = None,
    edits: Annotated[Optional[list[SpliceEdit]], _EDITS_TEXT] = None,
    expected_sha256: Annotated[Optional[str], "read_macro_source's source_sha256; " + _SHA_TEXT] = None,
) -> dict:
    """Exact-match splice edit of a macro, like a file Edit tool: old_string/new_string, or
    edits=[...]; read it with read_macro_source first. Load-checked as a copy first; a change
    that wouldn't load is never written. Returns source_sha256. Undo: update_macro(name,
    restore='previous')."""
    return _guard(vk.edit_macro, name, old_string, new_string, edits=_edits_arg(edits),
                  expected_sha256=expected_sha256)


@mcp.tool(annotations=_NEW)
def create_ai_action(
    name: Annotated[str, "Spoken name without 'open ', e.g. 'Fix Grammar'."],
    prompt: Annotated[str, "What to do with the selected text, e.g. 'Fix the grammar. Return "
                      "only the corrected text.'"],
) -> dict:
    """Create an AI text action: the user selects text anywhere, says 'open <name>', and the
    AI's answer replaces it. It works once the user has saved an OpenRouter key; creating it
    calls no network. A taken name is refused."""
    return _guard(vk.create_ai_action, name, prompt)


@mcp.tool(annotations=_RO)
def read_ai_prompt(
    name: Annotated[str, "The AI action."],
) -> dict:
    """The full prompt of an AI action (list_automations shows a preview)."""
    return _guard(vk.read_ai_prompt, name)


@mcp.tool(annotations=_REPLACE)
def update_ai_prompt(
    name: Annotated[str, "The AI action, exactly as listed."],
    prompt: Annotated[str, "The new prompt."],
) -> dict:
    """Replace an AI action's prompt; live on its next run. Returns the previous prompt (only
    its length when over 3000 characters)."""
    return _guard(vk.update_ai_prompt, name, prompt)


@mcp.tool(annotations=_REPLACE)
def create_hotkey_module(
    name: Annotated[str, "Name / suggested voice phrase, e.g. 'Toggle Timer'."],
    ahk_body: Annotated[Optional[str], "AutoHotkey v2 body (an isolated body #Includes "
                        "lib\\_Common.ahk). Omit for a placeholder."] = None,
    isolate: Annotated[bool, "Its own process, so a crash can't take VoiceKit down; False "
                       "only for state kept between presses."] = True,
    key: Annotated[Optional[str], "One free key, e.g. 'J' or '[' (get_bridge_map); new "
                   "modules only. Omit to auto-pick."] = None,
    draft: Annotated[bool, _DRAFT_TEXT] = False,
) -> dict:
    """Create - or REPLACE, by name - a hotkey module on Ctrl+Alt+Shift+<key>, then reload
    VoiceKit; everything is load-checked and nothing changes on failure. A replace keeps the
    key (its Voice Access pairing is made by hand) but re-wraps ahk_body in a new header: to
    change a module use edit_hotkey_module / update_hotkey_module, never delete-and-recreate
    or a near-identical name. Helpers, drafts, a workflow's module step:
    read_reference('modules'); a scraper: read_reference('web-scrape')."""
    return _guard(vk.create_hotkey_module, name, ahk_body, isolate, key, draft=bool(draft))


@mcp.tool(annotations=_RO)
def read_hotkey_module(
    name: Annotated[str, "The module, e.g. 'Toggle Timer'."],
    version: Annotated[Optional[str], _VERSION_TEXT + " 'draft': the draft."] = None,
    part: Annotated[Optional[str], _PART_TEXT] = None,
) -> dict:
    """A hotkey module's code (an isolated module's body file) and body_sha256 for
    edit/update's expected_sha256. Don't pass it to create_hotkey_module (that nests a second
    header)."""
    return _guard(vk.read_hotkey_module, name, False, version, part)


@mcp.tool(annotations=_EDIT)
def edit_hotkey_module(
    name: Annotated[str, "The module, exactly as listed."],
    old_string: Annotated[Optional[str], _SPLICE_OLD] = None,
    new_string: Annotated[Optional[str], "The replacement text."] = None,
    edits: Annotated[Optional[list[SpliceEdit]], _EDITS_TEXT] = None,
    expected_sha256: Annotated[Optional[str], "read_hotkey_module's body_sha256; " + _SHA_TEXT] = None,
    draft: Annotated[bool, _DRAFT_TEXT] = False,
) -> dict:
    """Exact-match splice edit of a hotkey module (old_string/new_string, or edits=[...]).
    Load-checked as a copy and swapped in only if it loads; an isolated body is live on its
    next press. Returns body_sha256. Undo:
    update_hotkey_module(name, restore='previous')."""
    return _guard(vk.edit_hotkey_module, name, old_string, new_string,
                  edits=_edits_arg(edits), expected_sha256=expected_sha256, draft=bool(draft))


@mcp.tool(annotations=_REPLACE)
def update_hotkey_module(
    name: Annotated[str, "The module, exactly as listed."],
    code: Annotated[Optional[str], "The complete new file; an isolated body keeps its "
                    "#Include and BodySingleInstance lines."] = None,
    expected_sha256: Annotated[Optional[str], "read_hotkey_module's body_sha256; " + _SHA_TEXT] = None,
    restore: Annotated[Optional[str], _RESTORE_TEXT] = None,
    draft: Annotated[bool, _DRAFT_TEXT] = False,
) -> dict:
    """Replace a hotkey module's whole file with `code`, verbatim (no header added). Its key is
    kept; an in-process module's code must still define its ^!+<key> hotkey or the write is
    refused. Load-checked as a copy first; the last 10 versions are kept."""
    return _guard(vk.update_hotkey_module, name, code, expected_sha256=expected_sha256,
                  restore=restore, draft=bool(draft))


@mcp.tool(annotations=_REPLACE)
def enable_module(
    name: Annotated[str, "The module, exactly as listed."],
    discard: Annotated[bool, "Delete the draft instead."] = False,
) -> dict:
    """Make a module's draft its live body (load-checked; the old body kept as a version)."""
    return _guard(vk.enable_module, name, bool(discard))


@mcp.tool(annotations=_NEW)
def create_snippet(
    abbrev: Annotated[str, "What the user types, e.g. '/addr' - no spaces, colons or "
                      "backticks."],
    expansion: Annotated[str, "The text it becomes; newlines are kept."],
) -> dict:
    """Create a text snippet: typing `abbrev` expands to `expansion`. Reloads VoiceKit
    (reload_status); a change that would break Snippets.ahk is rolled back. An existing
    abbreviation is refused."""
    return _guard(vk.create_snippet, abbrev, expansion)


@mcp.tool(annotations=_REPLACE)
def create_workflow(
    name: Annotated[str, "Spoken name without 'open ', e.g. 'Morning Setup'."],
    steps: Annotated[list[WorkflowStep], "Ordered steps."],
) -> dict:
    """Create a step workflow (what the recorder makes), run by saying 'open <name>'. A
    same-named workflow is REPLACED in place, keeping its companion hotkey - never delete and
    recreate. Every step is checked first ('Step N: ...') and nothing changes on failure; step
    details: read_reference('workflow-steps')."""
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
@mcp.tool(annotations=_RO)
def list_automations(
    kind: Annotated[Optional[Literal["workflow", "launch_macro", "ai_action", "hotkey_module",
                                     "snippet", "tool"]], "One category only."] = None,
    name_contains: Annotated[Optional[str], "Only names holding this (case ignored)."] = None,
) -> dict:
    """Everything VoiceKit has, with exact voice phrases: workflows, launch macros ('opens' or 'raw_script'), AI actions, hotkey modules (+ key), snippets, VoiceKit's
    tools, companion hotkeys, plus VoiceKit's health (as server_info). Check it before creating
    (names collide) and to find what to run, edit or delete. Each entry's `name` is what every
    tool takes: a tool that changes or deletes one takes only that name, never the spoken
    'open <name>' form."""
    return _guard(vk.list_automations, kind, name_contains)


@mcp.tool(annotations=_RO)
def read_log(
    log: Annotated[Literal["activity", "errors", "runs"], "Which log."] = "activity",
    tail: Annotated[int, Field(ge=1, description=f"Lines from the end, 1 or more (max "
                                                 f"{vk.LOG_TAIL_MAX}).")] = 20,
    filter: Annotated[Optional[str], "Case-insensitive substring, applied before the "
                      "tail."] = None,
) -> dict:
    """The tail of a VoiceKit log: 'activity' (creations, deletions, quarantines, tools' run
    lines), 'errors' (uncaught AutoHotkey errors with script and line) or 'runs' (the workflow
    engine's step log). Repeated lines are folded into one with a count."""
    return _guard(vk.read_log, log, tail, filter)


@mcp.tool(annotations=_RO)
def read_workflow(name: Annotated[str, "Workflow name, e.g. 'Morning Setup'."]) -> dict:
    """A workflow's steps (in create_workflow's field shape: change one and send them all back)
    with `inputs` (what a run asks for; a batch row's keys) and `secret_inputs` (passwords:
    asked on the user's screen, never passed in)."""
    res = _guard(vk.read_workflow, name)
    # Reshaped after _guard (whose privacy pass already ran on the result):
    # the writer keeps {type,a,b,c} for its own callers.
    if isinstance(res, dict) and isinstance(res.get("steps"), list):
        res["steps"] = [_step_for_caller(s) if isinstance(s, dict) else s for s in res["steps"]]
        notes = []
        # A password ask can't carry a suggestion (create_workflow refuses
        # one), so a stored one — shown as (hidden) — is left out of the
        # step: the steps go back as they are and the next save drops it.
        dropped = []
        for i, s in enumerate(res["steps"], 1):
            if isinstance(s, dict) and s.get("type") == "ask" and not s.get("raw") \
                    and s.get("suggestion") == vk.SECRET_SHOWN \
                    and vk.is_secret_input(str(s.get("label", ""))):
                del s["suggestion"]
                dropped.append(i)
        raw = [i for i, s in enumerate(res["steps"], 1) if isinstance(s, dict) and s.get("raw")]
        if raw:
            notes.append(f"Step(s) {', '.join(map(str, raw))} can't be shown in "
                         f"create_workflow's fields (the line was written by hand): "
                         f"they are shown as their raw a/b/c and must be rewritten "
                         f"before the steps are sent back.")
        if dropped:
            notes.append(f"Step(s) {', '.join(map(str, dropped))}: a password ask has a stored "
                         f"suggested answer, left out here because a password can't have one; "
                         f"saving these steps removes it.")
        if notes:
            res["steps_note"] = " ".join(notes)
    return res


@mcp.tool(annotations=_RO)
def get_bridge_map() -> dict:
    """The Ctrl+Alt+Shift key registry: bindings, free keys, reserved keys."""
    return _guard(vk.get_bridge_map)


@mcp.tool(annotations=_RO)
def server_info() -> dict:
    """VoiceKit's health - whether it is running, safe mode, parked (quarantined) modules and
    hotkey modules that are not loaded, its last error, install problems: start here when hotkeys or snippets stopped working. Also this
    server's version, root, pid and stale-code flag, other VoiceKit servers running, and the
    client configs that register one; call it when tools show up twice or one is missing."""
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


@mcp.tool(annotations=_RO)
def inspect_focus() -> dict:
    """What has keyboard focus now, over UI Automation: name, type, value, rect, ancestors,
    window. A focused element's name often differs from the copied text - check before
    matching on it."""
    return _guard(vk.inspect_focus)


@mcp.tool(annotations=_RO)
def dump_uia_tree(
    window: Annotated[Optional[str], "'ahk_exe chrome.exe', 'ahk_class ...' or a title "
                      "substring; omit for the active window."] = None,
    max_depth: Annotated[int, "Walk depth (max 100); raise it when cut_at_depth > 0."] = 8,
    name_filter: Annotated[Optional[str], "List only names containing this "
                           "(case-insensitive); the walk is unchanged."] = None,
    max_lines: Annotated[int, "Output line cap (max 2000); it cuts the output, not the walk - "
                         "lower max_depth for a quick look."] = 150,
    root_id: Annotated[Optional[str], "Start at the element with this automation id."] = None,
    root_name: Annotated[Optional[str], "Start at the first element named exactly this."] = None,
    positions: Annotated[bool, "Add ' @x,y wxh' screen rects."] = False,
    visible_only: Annotated[bool, "List only elements a click could reach."] = False,
    include_browser_ui: Annotated[bool, "Browser: its tabs and toolbars too (default: the page "
                                  "only)."] = False,
    named_only: Annotated[bool, "Drop nameless Pane/Group/Custom lines."] = False,
    control_types: Annotated[Optional[list[str]], "Only these, e.g. ['Button','Edit']."] = None,
    start_line: Annotated[int, "A cut dump's next_line, to continue it."] = 1,
    show: Annotated[Literal["names", "values", "lengths"],
                    "values: add values; lengths: most names and values as [N chars]."] = "names",
) -> dict:
    """A window's UI Automation tree as an outline, one space per level (type, name,
    automation id): real element names before a step or UiaFind. Web pages virtualize; read
    the note (cut_at_depth, budget_hit) before concluding a match isn't there. `fingerprint`
    hashes every node visited, not the listing: compare it at the same max_depth."""
    return _guard(vk.dump_uia_tree, window, max_depth, name_filter, max_lines,
                  root_id, root_name, bool(positions), bool(visible_only),
                  bool(include_browser_ui), bool(named_only), control_types, start_line, show)


# ---------------------------------------------------------------------------
# Trigger / delete
# ---------------------------------------------------------------------------
@mcp.tool(annotations=_ACT)
def run_automation(
    name: Annotated[str, "A workflow, launch macro, AI action or VoiceKit tool. 'loop <name>' "
                    "starts a workflow's loop, which repeats until the user stops it (Stop "
                    "Looping / Ctrl+Alt+Shift+X) or a step fails: only when the user asked for "
                    "one. With test/dry_run also an isolated hotkey module."],
    wait_seconds: Annotated[int, "0 = start and return (test/dry_run: wait up to the cap); "
                            ">0 = wait for the outcome; a run still going keeps running. "
                            + _CAP_TEXT] = 0,
    args: Annotated[Optional[list[str]], "The script's A_Args, one per entry (no shell). For a "
                    "workflow each is an existing file standing in for the File Explorer "
                    "selection: a sample under %TEMP%, never a client file. Refused for "
                    "loops."] = None,
    test: Annotated[bool, "Quiet run: dialogs logged as `dialogs` (a MsgBox answers its "
                    "default button, as Enter would; InputBox and file pickers are cancelled), "
                    "an uncaught error returned, killed at the cap; VkTestMode() is true. Not a "
                    "sandbox: Guis appear and files, keys and emails really happen. Refused for "
                    "loops, VoiceKit tools and workflows with inputs."] = False,
    dry_run: Annotated[bool, "Quiet run with keys, clicks, control writes and UiaSetValue/"
                       "Invoke/Focus logged as `actions`, not done. Still real: Run(), file and "
                       "clipboard writes, window commands, PostMessage/SendMessage, the script's "
                       "own COM/DllCall calls (VkDryRun() is true so it can skip them), a "
                       "workflow's capture commands; its file steps are only logged. Refused "
                       "for a workflow with inputs: preview with run_workflow_batch(rows=..., "
                       "dry_run=True)."] = False,
    background: Annotated[bool, "With test/dry_run: a job_id now (read_job: the "
                          "report)."] = False,
) -> dict:
    """Run an automation now, as if the user said 'open <name>' - it drives the real desktop
    (an AI action acts on the current selection), in the macro's own folder; a failing workflow
    step stops with a popup on the user's screen. wait_seconds > 0 returns what happened (ok,
    outcome, failing step, VkResult values, status, alerts, dialog); exit_code is not success.
    Unfinished: job_id (read_job, stop_job). test / dry_run are quiet runs (rules: read_reference('testing')). A workflow that renames or moves
    the File Explorer selection runs from here only on a fixture in args or as a dry run; a
    loop is refused while another loop or batch runs."""
    return _guard(vk.run_automation, name, wait_seconds, args, test, dry_run, bool(background))


@mcp.tool(annotations=_ACT)
def run_workflow_batch(
    name: Annotated[str, "The workflow, e.g. 'Send Invoice'."],
    rows: Annotated[Optional[list[dict[str, str]]], "Or source: one {input: value} object per "
                    "pass, for every input in read_workflow's `inputs` except passwords."] = None,
    source: Annotated[Optional[str], "Or rows: full path to a .csv/.tsv/.txt/.xlsx/.xlsm "
                      "(last saved version; never written)."] = None,
    sheet: Annotated[Optional[str], "xlsx tab (default: active)."] = None,
    cell_range: Annotated[Optional[str], "'A2:C40', 'A2:C' or 'A:C' (default: the used "
                          "area); may carry 'Tab!'."] = None,
    header: Annotated[bool, "True: the range's first row is headers. False: map with 'col:X' "
                      "or numbers."] = True,
    columns: Annotated[Optional[dict[str, str | int]], "input -> column: header name, 'col:C' "
                       "or number (A=1). Unmapped inputs match a same-named header."] = None,
    require: Annotated[Optional[list[str]], "Inputs that must be filled; rows with any blank "
                       "are skipped."] = None,
    skip_if_filled: Annotated[Optional[list[str | int]], "Columns that mark a row done "
                              "(header, 'col:B' or number)."] = None,
    skip_blank: Annotated[bool, "Skip rows whose mapped cells are all blank."] = True,
    date_format: Annotated[Optional[str], "xlsx dates as strftime, e.g. '%m/%d/%Y' (default "
                           "YYYY-MM-DD)."] = None,
    dry_run: Annotated[bool, "Check the rows (or map and preview a source) and launch "
                       "nothing."] = False,
    preview_rows: Annotated[int, "Rows a dry run previews (max 50)."] = 10,
    wait_seconds: Annotated[int, "0 = start and return (then poll read_workflow_sheet); >0 = "
                            "wait for the outcome. " + _CAP_TEXT] = 0,
) -> dict:
    """Run a workflow once per row of inputs (its loop, no dialogs) on the real desktop, from
    `rows` or a CSV/Excel `source`; do dry_run=True first. Refused while a loop or batch runs
    (read_workflow_sheet's loop_running) and for a workflow that renames/moves the File
    Explorer selection. Passwords never go in a batch: leave them out and the loop asks on
    screen (asks_on_screen; finished: false then may mean it waits for the user's answer). Read
    ok / outcome, never exit_code. Mapping, skips, formats, resume: read_reference('batch')."""
    return _guard(vk.run_workflow_batch, name, rows, wait_seconds, source=source, sheet=sheet,
                  cell_range=cell_range, header=header, columns=columns, require=require,
                  skip_if_filled=skip_if_filled, skip_blank=skip_blank,
                  date_format=date_format, dry_run=dry_run, preview_rows=preview_rows)


@mcp.tool(annotations=_RO)
def read_workflow_sheet(
    name: Annotated[str, "The workflow."],
    rows: Annotated[int, f"How many of the newest rows of each file (max {vk.SHEET_ROWS_CAP})."] = 50,
) -> dict:
    """A workflow's inputs sheet (with collected values) and results file, plus loop_running
    (False = a batch is done) and last_run. Password columns read (hidden)
    (hidden_columns)."""
    return _guard(vk.read_workflow_sheet, name, rows)


@mcp.tool(annotations=_ACT)
def run_ahk_snippet(
    code: Annotated[str, "AutoHotkey v2 (not v1). _Common, UIA, Browser and ExplorerSel are "
                    "included and Out(any) defined; their names are taken at top level. A "
                    "quote inside \"...\" is `\"."],
    timeout_s: Annotated[int, "Kill it and all it started after this many seconds (0 = the "
                         "cap). " + _CAP_TEXT] = 15,
    unmask: Annotated[bool | str | list[str], _UNMASK_TEXT] = False,
    include_module: Annotated[Optional[str], "A hotkey module or macro whose functions and "
                              "classes to include, without its startup code: its globals start "
                              "unset, and A_ScriptDir in it is the real script's, so a write "
                              "lands there (read_reference('modules'))."] = None,
    background: Annotated[bool, "A job_id now (timeout_s = its lifetime, 0 = 600 s; "
                          "read_job)."] = False,
) -> dict:
    """Run throwaway AutoHotkey v2 code once in its own process; every Out(value) line comes
    back in `output`. It really runs on the user's desktop: keep it read-only unless asked, and
    use run_process for programs (python, git). A masked path works only inside a quoted
    string. inspect_focus / dump_uia_tree need no code; signatures: read_reference('uia') /
    ('browser')."""
    return _guard(vk.run_ahk_snippet, code, timeout_s, include_module, bool(background),
                  _unmask=unmask)


@mcp.tool(annotations=_ACT)
def run_process(
    exe: Annotated[str, "On PATH ('python', 'git') or a full .exe path. .bat/.cmd/.ps1/.py: "
                   "run their interpreter (exe='cmd.exe', args=['/d','/c','x.bat'])."],
    args: Annotated[Optional[list[str]], "One entry per argument (no shell, no quoting, no "
                    "pipes); for cmd.exe an entry with a line break is refused."] = None,
    cwd: Annotated[Optional[str], "Working folder (default %TEMP%)."] = None,
    timeout_s: Annotated[Optional[int], "Kill after this many seconds (default 30; 0 = the "
                         "cap). " + _CAP_TEXT + " Background: its lifetime (0 = none)."] = None,
    stdin: Annotated[Optional[str], "Text for standard input (default: none, EOF)."] = None,
    env: Annotated[Optional[dict[str, Optional[str]]], "Variables to set (null removes); "
                   "never echoed back."] = None,
    background: Annotated[bool, f"True: a background job, for anything over {_CAP} s."] = False,
    unmask: Annotated[bool | str | list[str], _UNMASK_TEXT] = False,
) -> dict:
    """Run a program directly - no shell, no AHK quoting - and get exit_code, stdout, stderr. A
    timeout or cancel ends it and everything it started (not COM servers it drives:
    possibly_left_running). background=True returns a job_id at once (read_job / stop_job).
    Runs with the user's privileges. More: read_reference('processes')."""
    return _guard(vk.run_process, exe, args, cwd, timeout_s, stdin, env, bool(background),
                  _unmask=unmask)


@mcp.tool(annotations=_RO)
def read_job(
    job_id: Annotated[Optional[str], "A job_id from a run or background start; omit to list "
                      "them."] = None,
    tail_lines: Annotated[int, "Last lines of stdout/stderr (max 500)."] = 50,
    unmask: Annotated[bool | str | list[str], _UNMASK_TEXT] = False,
) -> dict:
    """A job's or run's state (running/exited/killed/stopped), exit code, output tails, a
    run's results/status/alerts/dialog or finished report; omit job_id to list.
    Returns at once - poll it."""
    return _guard(vk.read_job, job_id, tail_lines, _unmask=unmask)


@mcp.tool(annotations=_REPLACE)
def stop_job(
    job_id: Annotated[str, "The job."],
    grace_s: Annotated[int, "Seconds to let it finish first. " + _CAP_TEXT] = 0,
) -> dict:
    """End a background job's whole process tree (and what a finished job left running);
    reports what was killed. A run: grace_s asks it to close first; only its own AutoHotkey scripts
    end (left_running: the rest)."""
    return _guard(vk.stop_job, job_id, grace_s)


@mcp.tool(annotations=_ENV)
def ensure_python_env(
    env: Annotated[str, "Short name: letters, digits, _ - ."],
    packages: Annotated[Optional[list[str]], "Specs like 'pypdf>=5' or 'requests[socks]==2.32.3' "
                        "(no URLs, paths or pip options)."] = None,
    upgrade: Annotated[bool, "True: pip install --upgrade."] = False,
    wait_s: Annotated[Optional[int], "Wait this long before handing the install back as a job "
                      "(default: the cap). " + _CAP_TEXT] = None,
) -> dict:
    """Make or reuse a Python venv at tools\\python\\<env>\\ for a hotkey module and
    pip-install packages; a body runs it with VkPythonExe('<env>'). A long install continues
    as a job (job_id: read_job). It runs package-index code with the user's privileges:
    install only what the task needs."""
    return _guard(vk.ensure_python_env, env, packages, bool(upgrade), wait_s)


@mcp.tool(annotations=_RO)
def list_processes(
    name: Annotated[Optional[str], "Image name contains this (case-insensitive)."] = None,
    include_command_line: Annotated[Optional[bool], "Command lines: omit for VoiceKit's own "
                                    "rows only; true for every row, false for none."] = None,
    max_rows: Annotated[int, "Row cap (max 2000)."] = 50,
) -> dict:
    """Running processes (pid, parent, image, start) with VoiceKit's own tagged; without
    name= only VoiceKit's own are listed and the rest counted. python.exe includes this
    server: track your program by pid, not by name."""
    return _guard(vk.list_processes, name, include_command_line, max_rows)


@mcp.tool(annotations=_REVEAL)
def reveal(
    token: Annotated[str, "'<file#3a9f>', '<dir#1c2e>' or a whole masked path."],
) -> dict:
    """The real name behind a privacy token or masked path (logged locally). Rarely needed -
    tools take masked paths as shown; use it only to read or tell the user a name, and
    check_path to test existence."""
    return _guard(vk.reveal, token)


@mcp.tool(annotations=_RO)
def check_path(
    path: Annotated[str, "A path exactly as a response showed it."],
) -> dict:
    """Does a (possibly masked) path exist? kind file/dir/missing/unresolved, size or item
    count, and for a missing path the deepest part that exists - revealing no name."""
    return _guard(vk.check_path, path)


@mcp.tool(annotations=_ACT)
def press_hotkey(
    name_or_key: Annotated[str, "Voice phrase ('Toggle Timer'), file base, bare key ('A'), or "
                           "the automation a companion hotkey belongs to."],
) -> dict:
    """Press a hotkey module's combo (or an automation's companion hotkey) for real; it starts
    the module and returns, and needs VoiceKit running. Refused for the companion hotkey of a
    workflow that renames/moves the File Explorer selection. Test a body quietly with
    run_automation(test/dry_run)."""
    return _guard(vk.press_hotkey, name_or_key)


@mcp.tool(annotations=_RO)
def read_reference(
    name: Annotated[Optional[str], "The topic, e.g. 'workflow-steps' or 'uia'."] = None,
    find: Annotated[Optional[str], "Only the parts of the topic that mention this "
                    "(case-insensitive)."] = None,
    brief: Annotated[bool, "One line per function, or a guide's headings."] = False,
) -> dict:
    """On-demand reference: guides workflow-steps, testing, batch, modules, privacy, processes;
    libraries uia, browser, common, excel (signatures generated from the source); examples
    web-scrape, web-table; instructions (this session's). Omit `name` for the catalogue."""
    return _guard(vk.read_reference, name or "", find or "", bool(brief))


@mcp.tool(annotations=_RO)
def read_module_status(
    name: Annotated[str, "The module."],
) -> dict:
    """Is a module's body still running, and how far in: its last BodyStatus line (with age)
    joined with whether its process is alive; a body stuck on a dialog carries `dialog`
    (stop_module ends it)."""
    return _guard(vk.read_module_status, name)


@mcp.tool(annotations=_RO)
def list_running() -> dict:
    """Isolated module bodies running now: name, pid, runtime, last BodyStatus line, and any
    dialog one is stuck on; runs: MCP launches still going."""
    return _guard(vk.list_running)


@mcp.tool(annotations=_REPLACE)
def stop_module(
    name: Annotated[str, "The module, exactly as listed."],
    grace_s: Annotated[int, "Seconds to wait for a clean exit (0 = kill now). " + _CAP_TEXT] = 5,
) -> dict:
    """Stop a module's running body: set the flag BodyStopRequested() reads, then kill its own
    pids after grace_s. Reports stopped, or still_running."""
    return _guard(vk.stop_module, name, grace_s)


@mcp.tool(annotations=_REPLACE)
def delete_automation(
    name: Annotated[str, "Its name exactly as list_automations shows it (a snippet: its "
                         "abbreviation); 'open <name>' is refused with the name to pass."],
    type: Annotated[Optional[Literal["launch_macro", "workflow", "hotkey_module", "snippet",
                                     "ai_action"]],
                    "Which kind; omit it when the name is one kind only."] = None,
    confirm: Annotated[bool, "True once the user agreed, where settings ask to confirm."] = False,
) -> dict:
    """Delete an automation with its files, shortcuts, registry lines and companion hotkey (its
    code is kept 30 days: kept_copy). To change one, edit or replace it instead: a hotkey
    module's Voice Access pairing can't be recreated. VoiceKit's own tools can't be deleted."""
    return _guard(vk.delete_automation, name, type, bool(confirm))


def _log_start() -> None:
    """One line at start: versions, root, and whether AutoHotkey was found."""
    try:
        from importlib.metadata import version as _ver
        try:
            mcp_ver = _ver("mcp")
        except Exception:               # noqa: BLE001
            mcp_ver = "unknown"
        _LOG.info("start: python %s, fastmcp %s, mcp %s, root %s, AutoHotkey %s, pid %s",
                  sys.version.split()[0], getattr(fastmcp, "__version__", "unknown"), mcp_ver,
                  vk.REPO_ROOT, "found" if os.path.isfile(str(vk.AHK_EXE)) else
                  f"missing at {vk.AHK_EXE}", os.getpid())
    except Exception:                   # noqa: BLE001 — logging never stops the server
        pass


def main() -> None:
    _setup_file_log()
    _log_start()
    try:
        params = inspect.signature(mcp.run).parameters
    except (TypeError, ValueError):
        params = {}
    try:
        if "show_banner" in params:
            mcp.run(show_banner=False)
        else:
            mcp.run()
    except Exception:                   # noqa: BLE001
        _LOG.exception("the server stopped with an error")
        raise


if __name__ == "__main__":
    main()
