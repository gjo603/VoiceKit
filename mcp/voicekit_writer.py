"""VoiceKit write-side port.

Reproduces, in pure Python, exactly what VoiceKit's AutoHotkey generators
(`macros\\NewAutomation.ahk`, `macros\\WorkflowStudio.ahk`) write to disk, so
an MCP server can create the same automations non-interactively.

This module has NO MCP dependency on purpose: the conformance test imports it
directly and feeds its output through the real AutoHotkey engine to prove the
bytes match. Keep every format function in sync with its AHK source (named in
the docstrings); the conformance test is what enforces that.
"""

from __future__ import annotations

import contextlib
import contextvars
import csv
import functools
import hashlib
import io
import itertools
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import privacy

# ---------------------------------------------------------------------------
# Locations (self-locating; overridable by env for tests / odd installs)
# ---------------------------------------------------------------------------
REPO_ROOT = Path(os.environ.get("VOICEKIT_ROOT", Path(__file__).resolve().parent.parent))
def _default_ahk_exe() -> str:
    """The interpreter VoiceKit itself runs on: the one the installer bundles
    beside VoiceKit.ahk when it is there (an installed copy has no AutoHotkey
    under Program Files at all), else the system-wide v2 install."""
    bundled = REPO_ROOT / "AutoHotkey64.exe"
    if bundled.is_file():
        return str(bundled)
    return os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                        "AutoHotkey", "v2", "AutoHotkey64.exe")


AHK_EXE = os.environ.get("VOICEKIT_AHK") or _default_ahk_exe()
# Process creation flag: a console program (PowerShell, taskkill, git) started
# by this server gets no console window. Defined up here because the version
# lookup runs git at import.
_CREATE_NO_WINDOW = 0x08000000
# (Path accessors that derive from REPO_ROOT live with the health helpers
# below and are functions, not constants, so tests can retarget REPO_ROOT.)
VOICE_MACROS = Path(os.environ.get(
    "VOICEKIT_STARTMENU",
    os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows",
                 "Start Menu", "Programs", "Voice Macros"),
))

# Bridge-key pool from lib\_Common.ahk BridgeKeyPool — E,N,R,X,H,I,C excluded
# (H, I and C are Workflow Studio's mark-hover, ask-for-input and collect
# keys while recording).
# (Companion hotkeys — hotkeys\<Base>.hotkey.ahk, assigned in the Voice Kit
# home window — draw from the same pool via bridge-map.txt registration.)
# Punctuation trails the letters/digits so auto-allocation still prefers a
# letter and the symbols stay free for someone who asks for one. Each symbol
# was measured usable end to end (generated module loads, Hotkey() registers
# it, a synthesized SendLevel-1 press fires it). Deliberately absent: '"'
# (breaks generated string literals), backtick (AHK's escape char), '|'
# (bridge-map delimiter), Space/Enter (register but never fire).
BRIDGE_POOL = "ABDFGJKLMOPQSTUVWYZ0123456789[];',./-=\\"
# The letters VoiceKit keeps for itself (E, N, R: the master; X, H, I, C:
# Workflow Studio while recording / looping). Never in the pool, and named in
# every message and listing that explains why a key isn't offered.
RESERVED_BRIDGE_KEYS = "ENRXHIC"

# Step types from lib\Workflow.ahk WfRunStep.
STEP_TYPES = ("run", "focus", "waitwin", "wait", "text", "keys",
              "click", "dblclick", "rclick", "hover", "move", "close",
              # drag|<window>||x1,y1,x2,y2 — press at the first point, travel,
              # release at the second (window-relative). paramB stays empty:
              # a drag has no element name; it is inherently positional.
              "drag",
              # ask|<label>|<suggested answer>| — the run collects every ask
              # input up front (one dialog per unique label) and types the
              # answer at this step's position. The loop runner can batch
              # them (typed-in rows or a CSV whose columns are the labels).
              "ask",
              # collect|<label>|<element name>| — grabs a value at this
              # position and saves it under the label (a column in the
              # workflow's <Base>.inputs.csv sheet). Empty element = copy the
              # current selection; a name = read that box's accessible value
              # in the active window.
              "collect",
              # set|<name>|<value>| — names a value the rest of the run can
              # reuse by writing {{name}}. The value may itself contain
              # {{...}}, so values compose. Every ask label and collect label
              # is a name too; {{clipboard}} / {{date}} / {{time}} /
              # {{datetime}} / {{date:FORMAT}} / {{downloads}} / {{documents}} /
              # {{desktop}} / {{selected_file}} / {{selected_files}} (the
              # File Explorer selection when the run starts) are built-in
              # fallbacks (_is_builtin_value_name). A name nothing sets is an
              # INPUT of the workflow (_input_labels) — asked up front, a sheet
              # or batch column — except in the fields _INPUT_EXCEPT lists.
              "set",
              # capture|<name>|<command line>|<timeout seconds> — runs a cmd.exe
              # command line hidden (cwd = the VoiceKit root, UTF-8 output) and
              # keeps what it printed on stdout as {{name}}, run-local like
              # set. stderr is kept apart; a nonzero exit stops the run with
              # only "Command exited with code N" in the record (a traceback
              # can name a client's file). Timeout default 30 s; the process
              # tree is killed on timeout or Stop. {{selected_file}} /
              # {{selected_files}} arrive QUOTED in the command (and in a run
              # target), written with or without quotes around them.
              "capture",
              # module|<module>|<seconds>| — run an ISOLATED hotkey module's
              # body (hotkeys\\bodies\\<Base>.body.ahk) and WAIT for it: exit
              # code 0 carries on, anything else stops the run (ExitApp(1) is
              # how a body says it failed; an uncaught error ends it with 3,
              # no dialog). paramA = the module's phrase as list_automations
              # shows it (module_step_target; stored as the bridge-map phrase)
              # — never substituted. paramB = most seconds to wait (blank = 60,
              # at most 3600); a timeout or Stop ends its process tree. The run
              # record says only "Module '<phrase>' failed (exit code N)".
              "module",
              # fill|<window>|<label>[#N]|<value> — find an input box by its
              # label (its accessible name; "Amount#2" = the 2nd box with that
              # label, "##" a literal "#") — or by the text BEFORE it, when
              # every box shares one name: after "Insurance", after
              # "Deductions" > "Insurance"#2 (fill_label) — click it, refuse to type unless the
              # keyboard focus landed on it, type the value and READ IT BACK.
              # paramC is the value and — alone among paramC slots — takes
              # {{Name}}. "" clears the box; a line break is refused. A failure
              # reason never contains the value (it may be client data).
              "fill",
              # waitfor|<window>|<element or text>|<condType>[,<seconds>] —
              # block until something is actually true rather than betting on a
              # hand-tuned number of milliseconds, and fail naming what never
              # happened. Shares its condition vocabulary with `if`; seconds
              # default to 10 and ride in paramC beside the condType.
              "waitfor",
              # The file steps (2026-11-10). Every authoring rule is ONE check,
              # file_step_problem (lib\Workflow.ahk WfFileStepProblem, compared
              # message for message by test_file_step_problem_matches_the_engine).
              # waitfile|<name>|<where>|<seconds> — wait for a NEW, finished
              # file and keep its full path as {{name}} (run-local, like set;
              # never substituted). <where>: blank = any new file in Downloads;
              # no backslash = a pattern there (*.pdf); else a folder, or a
              # folder + a last segment holding * or ? (C:\Scans\*.pdf). Seconds
              # blank = 120, at most 3600 (never substituted).
              "waitfile",
              # renamefile|<file>|<new name>| — a NAME, never a path; the file's
              # extension is always kept, nothing is ever replaced (" (2)"), and
              # {{file_name}} there is the current name. The value that named
              # the file follows it to the new path.
              "renamefile",
              # movefile|<file>|<folder>|<create> — the file keeps its name;
              # paramC "create" makes a missing folder, blank stops the run there
              # (a mistyped client name must not start a new folder tree).
              "movefile",
              # Optional branching (engine executes these; recorder never emits them).
              # if|<window>|<element>|<condType> where condType is one of
              # winexists / winnotexists / elementexists / elementnotexists /
              # textvisible / textnotvisible; paired with "else" and "endif".
              "if", "else", "endif")

# What a `wait` step's paramA may hold: whole milliseconds, or a range
# ("600-1400") the engine turns into Random(min, max). The range exists so a
# workflow looping against a website doesn't pause identically every pass —
# metronome timing is the cheapest bot signal there is. Mirrors WfWaitMs.
WAIT_MS_RE = re.compile(r"^\d+(\s*-\s*\d+)?$")

# A capture step's timeout (paramC): blank = the engine's 30 s, else a plain
# positive number of seconds (no sign, no exponent, no nan/inf — the forms
# AHK's IsNumber and Python's float() disagree on). Mirrors WfCaptureSecs.
CAPTURE_SECS_RE = re.compile(r"^\d+(\.\d+)?$")

# A module step's wait (paramB): blank = the engine's 60 s, else a positive
# number of seconds (CAPTURE_SECS_RE's forms) up to this. Mirrors
# WfModuleSecs, which quietly reads junk as 60 and caps at an hour.
MODULE_MAX_SECS = 3600

_FILL_LABEL_RE = re.compile(r"^(.*?)(#+)([0-9]+)$", re.S)


def fill_label(raw: str) -> dict:
    """A fill step's label -> {name, occ, explicit, err, anchors}. Mirrors
    lib\\Workflow.ahk WfFillLabel exactly (tests\\engine-fill-selftest.ahk and
    test_conformance share one table): "Amount#2" is the 2nd input labelled
    Amount; an ODD run of # before trailing digits ends in the separator, the
    rest are "##" pairs meaning a literal "#"; any other "#" is literal.
    A label starting `after "` is the RELATIVE form (_fill_after_label)."""
    s = (raw or "").strip(" \t")          # AHK Trim: spaces and tabs
    if _FILL_AFTER_RE.match(s):
        return _fill_after_label(s)
    occ, explicit = 1, False
    m = _FILL_LABEL_RE.match(s)
    if m and len(m.group(2)) % 2 == 1:
        occ = 999999 if len(m.group(3)) > 6 else int(m.group(3))
        explicit = True
        s = m.group(1) + m.group(2)[1:]
    name = s.replace("##", "#").strip(" \t")
    err = ""
    if not name:
        err = "has no label — give the input's label as it appears on screen"
    elif explicit and occ < 1:
        err = "'#0' isn't an input number — count from #1 (the first input with that label)"
    return {"name": name, "occ": occ, "explicit": explicit, "err": err, "anchors": []}


# The relative fill label: `after "Insurance"`, `after "Deductions" > "Insurance"#2`.
# Whitespace is spelled [ \t\n\r\f] on BOTH sides — Python's \s also takes a
# vertical tab, AutoHotkey's PCRE doesn't — and the #N ends at the very end
# (\Z here, \z there: PCRE's $ also passes a final CR / CR LF, Python's a
# final LF), so the two parse every label the same way (FILL_LABELS pins it).
_FILL_AFTER_RE = re.compile(r"after[ \t\n\r\f]*(?=\")", re.I | re.A)
_FILL_ANCHOR_RE = re.compile(r"\"([^\"]*)\"[ \t\n\r\f]*", re.A)
_FILL_AFTER_OCC_RE = re.compile(r"#([0-9]+)\Z")


def _fill_after_label(s: str) -> dict:
    """The relative form of a fill label — mirrors WfFillAfterLabel: the box is
    the Nth input after the last quoted text, each text found after the one
    before it. Texts are quoted (so > and # are literal inside them) and can't
    contain a double quote. On success name is the canonical spelling; on an
    error it is the trimmed input and anchors is []."""
    out = {"name": s, "occ": 1, "explicit": False, "err": "", "anchors": []}
    rest = s[_FILL_AFTER_RE.match(s).end():]
    anchors = []
    while True:
        q = _FILL_ANCHOR_RE.match(rest)
        if not q:
            out["err"] = ("label has a quote that never closes — write after \"Insurance\" "
                          "(a double quote can't be part of the text itself)"
                          if rest.startswith('"') else
                          "label's 'after' needs its text in double quotes — after \"Insurance\", "
                          "or after \"Deductions\" > \"Insurance\"")
            return out
        a = q.group(1).strip(" \t")
        if not a:
            out["err"] = ("label has an empty after \"\" — put the text that comes just before "
                          "the box between the quotes")
            return out
        anchors.append(a)
        rest = rest[q.end():]
        if not rest:
            break
        if rest.startswith(">"):
            rest = rest[1:].lstrip(" \t")
            if not rest:
                out["err"] = ("label ends with '>' — follow it with the next quoted text: "
                              "after \"Deductions\" > \"Insurance\"")
                return out
            continue
        n = _FILL_AFTER_OCC_RE.match(rest)
        if n:
            out["occ"] = 999999 if len(n.group(1)) > 6 else int(n.group(1))
            out["explicit"] = True
            if out["occ"] < 1:
                out["err"] = "'#0' isn't an input number — count from #1 (the first input after the text)"
                return out
            break
        out["err"] = ("label has unexpected text after a quoted part — chain texts with > "
                      "(after \"Deductions\" > \"Insurance\"), end with #2 to pick the 2nd box, "
                      "and leave double quotes out of the text itself")
        return out
    out["name"] = "after " + " > ".join(f'"{a}"' for a in anchors)
    out["anchors"] = anchors
    return out


# Conditions shared by `if` and `waitfor` (lib\Workflow.ahk WfEvalCond).
# clipboardchanged is waitfor-only: "changed" needs a before-value, which a
# point-in-time `if` has no way to supply.
WAIT_CONDS = ("winexists", "winnotexists", "elementexists", "elementnotexists",
              "textvisible", "textnotvisible", "clipboardchanged")
IF_CONDS = tuple(c for c in WAIT_CONDS if c != "clipboardchanged")
# Conditions that need something to look FOR in paramB.
CONDS_NEEDING_ELEMENT = ("elementexists", "elementnotexists",
                         "textvisible", "textnotvisible")

# Where a `move` step can put a window (lib\Workflow.ahk WfRunStep "move").
MOVE_POSITIONS = ("left", "right", "top", "bottom", "max")
# A pointer step's window-relative position (paramC): "x,y" / "x1,y1,x2,y2".
_XY_RE = re.compile(r"^-?\d+\s*,\s*-?\d+$")
_DRAG_RE = re.compile(r"^-?\d+\s*,\s*-?\d+\s*,\s*-?\d+\s*,\s*-?\d+$")

# Marker line that identifies a generated workflow stub — the overwrite and
# delete guards on both sides look for it (lib\_Common.ahk IsWorkflowStub).
# The whole phrase, not just "Workflow Studio": several of VoiceKit's own
# tools merely MENTION the Studio, and the looser check let a workflow named
# after one of them overwrite (or delete) that tool's script.
STUDIO_MARKER = "Generated by Workflow Studio"

# Companion-hotkey module suffix from lib\_Common.ahk HotkeyCompanionRel:
# hotkeys\<Base>.hotkey.ahk is a keyboard trigger for macros\<Base>.ahk,
# assigned in the home window. The suffix doubles as the marker (scaffolded
# module names come from CleanPhrase and can never contain a dot).
COMPANION_SUFFIX = ".hotkey.ahk"


def _companion_rel(base: str) -> str:
    """Repo-relative bridge-map FILE field of <base>'s companion module."""
    return f"hotkeys\\{base}{COMPANION_SUFFIX}"


def _companion_parent(relfile: str) -> str:
    """Parent automation base for a bridge-map FILE field, or "" when the
    file isn't a companion module (mirrors _Common.ahk HotkeyCompanionParent)."""
    m = re.match(rf"(?i)^hotkeys\\(.+){re.escape(COMPANION_SUFFIX)}$", relfile)
    return m.group(1) if m else ""


class VoiceKitError(Exception):
    """A user-facing problem (bad name, collision, validation failure)."""


# ---------------------------------------------------------------------------
# Naming / encoding — byte-for-byte ports of the AHK helpers
# ---------------------------------------------------------------------------
def _title(s: str) -> str:
    """AHK StrTitle: capitalize the first letter of each SPACE-separated word,
    lowercase the rest. Word boundary is space only (NOT digits) — verified:
    'open2tabs' -> 'Open2tabs'. (Python str.title() differs on digits.)"""
    return " ".join(w[:1].upper() + w[1:].lower() for w in s.split(" "))


def clean_phrase(raw: str) -> str:
    """lib\\_Common.ahk CleanPhrase: strip all but [A-Za-z0-9 ], collapse
    whitespace, Title Case."""
    p = re.sub(r"[^A-Za-z0-9 ]", "", raw.strip())
    p = re.sub(r"\s+", " ", p)
    return _title(p.strip(" "))     # trimmed after the strip too: "! foo" -> "Foo"


def to_base(phrase: str) -> str:
    """Filename base = phrase with spaces removed (NewAutomation / SaveWorkflow)."""
    return phrase.replace(" ", "")


def is_reserved(base: str) -> bool:
    """lib\\_Common.ahk IsReservedName — Windows device names (case-insensitive)."""
    return bool(re.match(r"(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$", base))


def space_out(base: str) -> str:
    """SpaceOut: re-insert a space between a lowercase/digit and a following
    uppercase. 'OpenPublicUserFolder' -> 'Open Public User Folder'."""
    return re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", base).strip()


def ahk_str_lit(s: str) -> str:
    """lib\\_Common.ahk AhkStrLit: render a value as an AutoHotkey v2
    double-quoted string literal (backtick doubled, quote escaped, every ';'
    escaped, CR dropped, LF -> `n). The ';' matters: one preceded by
    whitespace starts a COMMENT even inside a string, so an 'opens' target
    like 'https://x/?q=a ;b' used to generate a file that couldn't load.
    test_ahk_str_lit_matches_ahk runs the AHK original on the same inputs."""
    s = s.replace("`", "``")
    s = s.replace('"', '`"')
    s = s.replace(";", "`;")
    s = s.replace("\r", "")
    s = s.replace("\n", "`n")
    return '"' + s + '"'


def snip_encode(text: str) -> str:
    """lib\\_Common.ahk SnipEncode: a snippet's text as its one-line on-disk
    form — backticks doubled first (the escape char), every ';' escaped (a
    bare one would start a comment mid-line), newlines normalized and folded
    into a literal `n. test_generators_match_ahk runs the AHK original."""
    s = text.replace("`", "``")
    s = s.replace(";", "`;")
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "`n")
    return s


def wf_encode(s: str) -> str:
    """lib\\Workflow.ahk WfEncode — order-sensitive: % first, then | CR LF."""
    s = s.replace("%", "%25")
    s = s.replace("|", "%7C")
    s = s.replace("\r", "%0D")
    s = s.replace("\n", "%0A")
    return s


def wf_decode(s: str) -> str:
    """lib\\Workflow.ahk WfDecode — reverse order: LF CR | then % last."""
    s = s.replace("%0A", "\n")
    s = s.replace("%0D", "\r")
    s = s.replace("%7C", "|")
    s = s.replace("%25", "%")
    return s


_COMBO_PREFIX = "Ctrl+Alt+Shift+"


def _used_bridge_keys() -> set[str]:
    """Pool keys bridge-map.txt already holds — THE rule for "is this key
    taken", shared by the allocator, get_bridge_map's free list and a
    requested key= check, and mirrored exactly by lib\\_Common.ahk
    BridgeFreeKeys (test_used_bridge_keys_match_ahk pins the two).

    A key is used when EITHER
      * the raw text contains 'Ctrl+Alt+Shift+<k>|' anywhere, caselessly
        (so a combo mentioned mid-line in a comment still counts), OR
      * a line — commented-out lines included, leading ';'/blanks stripped —
        has a first '|' field that, trimmed, is 'Ctrl+Alt+Shift+<k>'
        (so a hand-padded 'Ctrl+Alt+Shift+B | ...' counts).
    Commented lines count on purpose: a parked registration is a pairing the
    user may switch back on, and handing its key to something else would
    make the two collide the moment they do. Two rules used to disagree on
    exactly these cases and hand out one key twice."""
    mapfile = _bridge_map_file()
    text = _read_text_any(mapfile) if mapfile.exists() else ""
    used: set[str] = set()
    for k in BRIDGE_POOL:
        # re.A: ASCII-only caseless matching, like AHK's InStr — Unicode case
        # folding could otherwise turn exotic letters into a false match.
        if re.search(re.escape(_COMBO_PREFIX + k + "|"), text, re.I | re.A):
            used.add(k)
    for line in text.split("\n"):       # like AHK: Loop Parse text, "`n", "`r"
        first = line.strip("\r").lstrip("; \t").split("|", 1)[0].strip(" \t")
        if first[:len(_COMBO_PREFIX)].lower() == _COMBO_PREFIX.lower():
            k = first[len(_COMBO_PREFIX):].strip(" \t")
            if len(k) == 1 and k.upper() in BRIDGE_POOL:
                used.add(k.upper())
    return used


def allocate_bridge_key() -> str | None:
    """First pool key _used_bridge_keys() doesn't hold (the same free list
    lib\\_Common.ahk BridgeFreeKeys gives New Automation's key dropdown).
    None if the pool is exhausted."""
    used = _used_bridge_keys()
    return next((k for k in BRIDGE_POOL if k not in used), None)


# ---------------------------------------------------------------------------
# File I/O — reproduce AHK's exact bytes (BOM on create, LF endings)
# ---------------------------------------------------------------------------
def _write_new(path: Path, content: str) -> None:
    """Create a file the way AHK FileOpen(.., 'w', 'UTF-8') does: UTF-8 BOM,
    LF line endings (newline='' stops Python translating \\n to \\r\\n)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(content)


def _append(path: Path, text: str) -> None:
    """Append like AHK FileAppend to an existing file: no BOM, LF preserved."""
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(text)


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def log(text: str) -> None:
    """lib\\_Common.ahk Log — append 'YYYY-MM-DD HH:mm | <text>' to
    logs\\created.log (BOM only when the file is first created)."""
    logs = REPO_ROOT / "logs"
    logs.mkdir(exist_ok=True)
    line = datetime.now().strftime("%Y-%m-%d %H:%M") + " | " + text + "\n"
    p = logs / "created.log"
    _log_trim_if_over(p)
    if p.exists():
        _append(p, line)
    else:
        _write_new(p, line)


LOG_CAP_BYTES = 1048576     # lib\_Common.ahk LogCapBytes


def _log_trim_if_over(p: Path, cap: int = 0) -> bool:
    """Mirror of lib\\_Common.ahk LogTrimIfOver: past the cap, drop the oldest
    half of the log, cut at a line boundary. The kept half goes to a temp
    file beside the log and replaces it (FileReplaceText's rule — a kill
    mid-write must never empty the log); a refused replace (another writer
    holding the log) leaves it untouched. Never raises."""
    try:
        if not p.exists() or p.stat().st_size <= (cap or LOG_CAP_BYTES):
            return False
        text = _read_text_any(p)
        # AHK's InStr(txt, "`n", , StrLen(txt) // 2) — a 1-based start.
        cut = text.find("\n", max(len(text) // 2 - 1, 0))
        return _replace_text(p, text[cut + 1:] if cut >= 0 else "")
    except OSError:
        return False


def _replace_text(p: Path, content: str) -> bool:
    """Replace a file's content crash-safely (lib\\_Common.ahk FileReplaceText):
    write <name>.tmp-<pid> (UTF-8 BOM, LF, like _write_new) and os.replace it
    over the original. False, with the original untouched and the temp file
    removed, when the replace is refused. Never raises."""
    tmp = p.with_name(f"{p.name}.tmp-{os.getpid()}")
    try:
        _write_new(tmp, content)
        os.replace(tmp, p)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _read_template(name: str) -> str:
    """Read a template PRESERVING its on-disk line endings. The AHK generators
    fill templates with FileRead + StrReplace + FileAppend (no EOL translation),
    so they emit whatever endings the template has on disk (CRLF on a normal
    .gitattributes checkout). To stay byte-identical the writer must do the same
    — do NOT normalize here. (An earlier version normalized to LF, so MCP-created
    template macros came out LF while GUI-created ones were CRLF.) Content built
    from Python string literals stays LF, matching AHK's backtick-n literals."""
    p = REPO_ROOT / "templates" / name
    with open(p, encoding="utf-8-sig", newline="") as f:
        return f.read()


# ---------------------------------------------------------------------------
# Windows shortcut + AHK process helpers (PowerShell/subprocess, no pywin32)
# ---------------------------------------------------------------------------
def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


# How long one PowerShell helper call (a Start Menu shortcut) may take. A
# normal one finishes in about a second; an antivirus prompt or a stuck COM
# call would otherwise block the tool call forever.
POWERSHELL_TIMEOUT_S = 30


def _run_powershell(command: str, check: bool = True, what: str = "A PowerShell command",
                    timeout_s: float = POWERSHELL_TIMEOUT_S) -> subprocess.CompletedProcess:
    """Run one PowerShell command hidden, bounded, with no stdin (the server's
    own stdin is the MCP protocol pipe). A failure raises VoiceKitError in
    plain words — `what` names the job — with the tail of PowerShell's
    error output; with check=False only a timeout or a missing PowerShell
    raises."""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
            timeout=timeout_s, creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise VoiceKitError(f"{what} didn't finish within {timeout_s:g} s, so it was stopped "
                            f"(an antivirus prompt or a busy PC can hold PowerShell up). "
                            f"Try again in a moment.") from None
    except OSError as e:
        raise VoiceKitError(f"{what} couldn't start PowerShell: {e.strerror or e}.") from None
    if check and r.returncode != 0:
        tail = " ".join((r.stderr or r.stdout or "").split())[-300:]
        raise VoiceKitError(f"{what} failed (PowerShell exit code {r.returncode})"
                            + (f": {tail}" if tail else "."))
    return r


def make_shortcut(link: str, ahk_file: str, workdir: str | None = None,
                  args: str | None = None) -> None:
    """lib\\_Common.ahk MakeAhkShortcut: a .lnk whose Target is the interpreter
    and whose Arguments is the quoted script path (association-proof). Extra
    `args` are appended after the script path (already quoted by the caller)."""
    if workdir is None:
        workdir = os.path.dirname(ahk_file)
    arguments = chr(34) + ahk_file + chr(34)
    if args:
        arguments += " " + args
    Path(link).parent.mkdir(parents=True, exist_ok=True)
    cmd = (
        "$ws=New-Object -ComObject WScript.Shell;"
        f"$s=$ws.CreateShortcut({_ps_quote(link)});"
        f"$s.TargetPath={_ps_quote(AHK_EXE)};"
        f"$s.Arguments={_ps_quote(arguments)};"
        f"$s.WorkingDirectory={_ps_quote(workdir)};"
        "$s.Save()"
    )
    _run_powershell(cmd, what=f"Creating the Start Menu shortcut '{Path(link).name}'")


@contextlib.contextmanager
def _undo_unless_finished(snap: "_FileSnapshot | None", *links, replaced: bool = False):
    """Around the steps of a create that come AFTER its files were written
    (the Start Menu shortcuts): if one of them fails, the shortcuts this
    call made are removed and the written files go back to their previous
    bytes (or away, if they are new), so a retry doesn't meet 'already
    exists' for a half-made automation. The error then says so, so a caller
    never takes the automation (or its new version) for saved with only a
    shortcut missing; a cancellation is re-raised as it is."""
    existed = [(Path(p), Path(p).exists()) for p in links]
    try:
        yield
    except BaseException as e:
        for p, was in existed:
            if not was:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        if snap is not None:
            snap.restore()
        if not isinstance(e, Exception):
            raise
        # replaced: the call was replacing an existing automation (only
        # create_workflow can), whose previous files are back now.
        undone = (" The previous version was put back, so nothing changed." if replaced else
                  " Nothing was kept: the files this call wrote were removed again.")
        raise VoiceKitError(str(e).rstrip() + undone) from e


def make_loop_shortcut(base: str, disp: str) -> str:
    """lib\\_Common.ahk MakeLoopShortcut: a 'loop <disp>' entry that runs the
    workflow <base> repeatedly via lib\\LoopRunner.ahk. Voice: 'open loop <disp>'."""
    _ensure_voice_dir()
    loop_runner = REPO_ROOT / "lib" / "LoopRunner.ahk"
    link = VOICE_MACROS / f"loop {disp}.lnk"
    make_shortcut(str(link), str(loop_runner), str(REPO_ROOT), chr(34) + base + chr(34))
    return str(link)


# How long one load check may take. /validate is NOT always dialog-free: a
# #Warn warning still pops its message box under /validate /ErrorStdOut
# (measured), and nothing answers it — so an unbounded check hung forever.
VALIDATE_TIMEOUT_S = 20
# validate_ahk's error text starts with this when the check had to be killed.
# master_preflight keys on it (mirrors AhkValidate's timedOut in _Common.ahk).
VALIDATE_BLOCKED = "The load check of "


def _kill_tree(pid: int) -> None:
    """Kill a process and every child it started (taskkill /T), quietly."""
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                       capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                       creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


_OWN_WARN_RE = re.compile(r"(?im)^[ \t]*#Warn\b")
# A load WARNING in AutoHotkey's output (routed to stdout by ValidateWarnings.ahk).
VALIDATE_WARNING = "==> Warning:"


def _validate_warnings_file() -> Path | None:
    """lib\\ValidateWarnings.ahk ('#Warn VarUnset, StdOut' + '#Warn
    Unreachable, StdOut' — the two types AutoHotkey has ON by default; not
    '#Warn All', which would switch LocalSameAsGlobal on and fail scripts that
    run without a word), passed with /include
    to every load check: from the install being checked, else from the code
    this server runs from (a test's sandbox root has no copy). None when
    neither exists — then the check behaves as it did before the file."""
    for root in (REPO_ROOT, Path(__file__).resolve().parent.parent):
        p = root / "lib" / "ValidateWarnings.ahk"
        if p.is_file():
            return p
    return None


def _own_warn(path: str) -> bool:
    """Whether the checked file itself carries a #Warn line — its author chose
    how warnings show, and that line would override the /include anyway."""
    try:
        return bool(_OWN_WARN_RE.search(_read_text_any(Path(path))))
    except OSError:
        return False


_WARNING_ITEM_RE = re.compile(r"==> Warning: (.*?)\s*\n\s*Specifically:\s*([A-Za-z_]\w*)")


def _only_provided_warnings(out: str, provided) -> bool:
    """True when every warning in `out` is 'never assigned' about a name in
    `provided` (lower-case names the including script defines)."""
    items = _WARNING_ITEM_RE.findall(out)
    return bool(items) and len(items) == out.count(VALIDATE_WARNING) and all(
        "never be assigned" in what and name.lower() in provided for what, name in items)


# One message in AutoHotkey's output starts at a '<file> (N) : ==>' line;
# its 'Specifically:' (and any source excerpt) follow on the next lines.
_MSG_HEAD_RE = re.compile(r"^\s*\S.*? \((?:snippet line )?\d+\) : ==>")


def _drop_provided_warnings(out: str, provided) -> str:
    """`out` without the 'never assigned' warnings about names in `provided` —
    so when a check fails for a REAL reason, the text (and the Hint built on
    its first 'Specifically:') names that reason, not Notify. Measured shape
    (2026-10-14, two warnings): 'w.ahk (3) : ==> Warning: This local variable
    appears to never be assigned a value.\\n     Specifically: Notify\\n' then
    the same two lines for the next one."""
    blocks: list[list[str]] = []
    for line in out.splitlines():
        if _MSG_HEAD_RE.match(line) or not blocks:
            blocks.append([line])
        else:
            blocks[-1].append(line)
    kept = []
    for b in blocks:
        m = _WARNING_ITEM_RE.search("\n".join(b))
        if m and "never be assigned" in m.group(1) and m.group(2).lower() in provided:
            continue
        kept.append("\n".join(b))
    return "\n".join(kept)


def _master_provided(exclude: Path | None = None) -> frozenset:
    """Every function/class name VoiceKit.ahk's include chain defines — what
    an in-process module (isolate=False) can call without defining it. Such
    a module is load-checked ON ITS OWN, where a call to Notify reads as a
    never-assigned variable (measured 2026-10-14 on a real one:
    'FaceCam.ahk (39) : ==> Warning: This local variable appears to never be
    assigned a value. Specifically: Notify'); the master reload that follows
    checks it in context, and _undo_if_parked rolls it back if it doesn't fit.

    `exclude` is the module being written: the chain includes it AS IT IS ON
    DISK, so without this an edit that renames a function the module still
    calls would pass on the stale definition and only fail at the reload
    (park, roll back, reload again) instead of being refused here."""
    try:
        chain = ahk_defs_in_chain(_master_path())
    except OSError:
        return frozenset()
    # Cheap per call: each file's parse is cached by mtime (_ahk_file_defs).
    skip = _path_key(exclude) if exclude is not None else None
    return frozenset(lk for lk, defs in chain.items()
                     if skip is None or any(_path_key(f) != skip for _n, _k, f, _l in defs))


def validate_ahk(path: str, timeout_s: float | None = None,
                 provided: frozenset | None = None) -> tuple[bool, str]:
    """Load-check a script with AutoHotkey /validate. Returns (ok, error_text).

    Never raises for a slow check: past the timeout the process tree is
    killed and (False, <text starting with VALIDATE_BLOCKED>) comes back, so
    every write-then-validate caller still reaches its rollback. The error
    text is read as UTF-8 (as run_ahk_snippet reads it) — the ANSI default
    turned the quoted source line's non-Latin characters into '?'. Mirrors
    lib\\_Common.ahk AhkValidate — except `provided` below, which only this
    side has (the AHK writers check in-process modules without it).

    Warnings (2026-10-14, the Karbon File feedback item 4b): AutoHotkey v2
    warns at load BY DEFAULT ('This global variable appears to never be
    assigned a value' — what a half-finished multi-step edit looks like) and
    shows it as a dialog even under /validate, so such a check hung its full
    20 s and then blamed '#Warn'. lib\\ValidateWarnings.ahk (the default-on
    warning types, to StdOut) is passed with /include unless the file has its
    own #Warn line:
    measured, the warning then comes back on STDOUT with exit code 0 in
    ~0.06 s ('<file> (N) : ==> Warning: ...'), while a load error still exits
    2 with its text on stderr. Any warning fails the check, with its text —
    the same shape as a load error, so _error_module parks the module it
    names. A file with its own #Warn keeps the old behaviour (its directive
    wins over the /include either way — measured by the lead).

    `provided` (in-process module checks only — _master_provided) lets a
    'never assigned' warning about a name the including master defines
    pass: the file is checked alone, but runs inside VoiceKit.ahk. When the
    check fails anyway, those warnings are left out of the text, so it names
    only what is really wrong."""
    timeout_s = VALIDATE_TIMEOUT_S if timeout_s is None else timeout_s
    inc = _validate_warnings_file()
    args = [AHK_EXE, "/ErrorStdOut=UTF-8"]
    if inc is not None and not _own_warn(path):
        args += ["/include", str(inc)]
    try:
        proc = subprocess.Popen(
            args + ["/validate", path], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace")
    except OSError as e:
        # No interpreter is not a broken script: raise, so no caller reports
        # it as "that snippet would break Snippets.ahk". Every write caller
        # restores the previous bytes on an exception.
        if isinstance(e, FileNotFoundError) or not os.path.isfile(AHK_EXE):
            raise VoiceKitError(_ahk_missing_note()) from None
        return False, f"Couldn't run the load check for {path}: {e}"
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=5)
        except (subprocess.SubprocessError, OSError):
            pass
        return False, (f"{VALIDATE_BLOCKED}{path} didn't finish within {timeout_s:g} s, so it "
                       f"was stopped. Something in it is waiting on a dialog nobody can see — "
                       f"almost always a #Warn warning, which pops a message box even during a "
                       f"load check. Remove #Warn (or fix what it warns about) and try again.")
    out, err = (out or "").strip(), (err or "").strip()
    if provided and VALIDATE_WARNING in out:
        if proc.returncode == 0 and _only_provided_warnings(out, provided):
            return True, out
        out = _drop_provided_warnings(out, provided).strip()
    if proc.returncode != 0:
        # The load error first: _error_module and _failing_line read the
        # FIRST 'file (N)' in the text.
        return False, "\n".join(t for t in (err, out) if t)
    if VALIDATE_WARNING in out:
        return False, out
    return True, out or err


# ---------------------------------------------------------------------------
# Write, load-check, and roll back to the EXACT previous bytes
#
# Every write-then-validate path goes through here. There used to be five
# hand-written copies with two rollback methods: some restored raw bytes,
# others re-wrote a decoded text snapshot (so a CRLF or BOM-less file came
# back re-encoded while the error said "nothing changed"), none ran when the
# load check itself raised, and create_workflow's "rollback" deleted the
# workflow it was replacing.
# ---------------------------------------------------------------------------
class _FileSnapshot:
    """The exact bytes of files about to be (re)written — None for a file
    that didn't exist, which restore() removes again."""

    def __init__(self, *paths: Path):
        self.saved = [(p, p.read_bytes() if p.exists() else None) for p in paths]
        self.banked: dict = {}          # the reply fields of a bank before the swap
        self.unbank_steps: list = []    # how to take that bank back (_unbank)

    def prev(self, path: Path) -> bytes | None:
        return next((raw for p, raw in self.saved if p == path), None)

    def restore(self) -> None:
        for p, raw in self.saved:
            try:
                if raw is None:
                    p.unlink(missing_ok=True)
                else:
                    p.write_bytes(raw)
            except OSError:
                pass            # best effort: the original error is what matters


def _write_validated(writes: list, check: list, fail_msg: str,
                     also: tuple = (), provided: frozenset | None = None) -> _FileSnapshot:
    """Write each (path, text) in `writes` (BOM + LF, _write_new), then
    load-check every entry of `check` — a path, or (path, its own failure
    message). On a failed check — or ANY exception, a timeout or missing
    AutoHotkey included — every written file goes back to its exact previous
    bytes (or away, if it is new) and the error is raised:
    VoiceKitError(message + the load error) for a failed check, the original
    exception otherwise. `also` names extra files to snapshot (ones the
    caller may delete next). Returns the snapshot for callers that bank the
    previous version or need to undo later."""
    snap = _FileSnapshot(*[p for p, _ in writes], *also)
    try:
        for p, text in writes:
            _write_new(p, text)
        for c in check:
            p, msg = c if isinstance(c, tuple) else (c, fail_msg)
            ok, err = validate_ahk(str(p), provided=provided)
            if not ok:
                # Explained HERE, while the failing file is still on disk
                # (the restore below may remove it).
                raise VoiceKitError(f"{msg}\n{_explain_ahk_error(err, script=p)}")
    except BaseException:
        snap.restore()
        raise
    return snap


def _replace_validated(path: Path, text: str, fail_msg: str) -> bytes | None:
    """One file: write, load-check, byte-exact restore on failure. Returns
    the previous bytes (None when the file is new)."""
    return _write_validated([(path, text)], [path], fail_msg).prev(path)


# The suffix of the copy a live edit is load-checked as. NOT .ahk: no scanner
# (hotkeys\*.ahk, macros\*.ahk, bodies\*.body.ahk, the home window's Loop
# Files) can ever pick it up, and AutoHotkey /validate takes a script path
# with any extension (measured 2026-10-14: 'Foo.ahk.vkcheck.tmp' loads, its
# %A_ScriptDir% includes resolve beside it, and errors name it with the same
# line numbers as the real file would get).
_CHECK_SUFFIX = ".vkcheck.tmp"
_SWAP_RETRY_S = 2.0


def _check_copy(target: Path) -> Path:
    """A unique sibling of `target` to load-check before it moves into place —
    same folder, so relative and %A_ScriptDir% includes resolve identically."""
    return target.with_name(f"{target.name}.{os.getpid()}-{secrets.token_hex(3)}{_CHECK_SUFFIX}")


def _swap_validated(target: Path, text: str, fail_msg: str,
                    provided: frozenset | None = None, against: str | None = None,
                    read_tool: str = "", hint=None, bank=None) -> _FileSnapshot:
    """The live-edit write (Karbon File feedback item 6): never let a press
    load a half-written or not-yet-checked file. _write_validated writes the
    TARGET first and load-checks it in place (up to VALIDATE_TIMEOUT_S), so a
    hotkey pressed in that window ran the broken file — a user got 'local
    variable not assigned' that way between two splices. Here the new text
    goes to a non-.ahk sibling (_check_copy), that copy is load-checked, and
    only a copy that passed is moved over the target with os.replace (one
    rename: a reader sees the old file or the new one, never a mix). The
    copy is always removed. Error text names the REAL file, not the copy.

    `against` is the text the change was computed from (what the caller read
    and checked expected_sha256 on). The target is read again AFTER the load
    check, right before the rename, and the write is refused if it changed in
    between — two sessions are two server processes, so nothing else
    serializes them, and the check can take seconds (item 5).

    Returns the same snapshot _write_validated does (the target's previous
    bytes — taken at that final read), so banking and _undo_if_parked work
    exactly as before. A load check that raises (timeout handling aside, a
    missing AutoHotkey) leaves the target untouched and re-raises.

    `hint`, when given, is called with AutoHotkey's error text after a failed
    load check; a sentence it returns is added to the failure.

    `bank` (see _swap_validated_all) keeps the bytes about to be replaced
    as a saved version before the rename."""
    return _swap_validated_all([(target, text, fail_msg)], provided=provided,
                               against=against, read_tool=read_tool, hint=hint, bank=bank)


def _replace_retrying(tmp: Path, target: Path) -> None:
    """os.replace(tmp, target), retried briefly while something holds the
    target without delete-sharing (an editor, an AV scan)."""
    deadline = time.monotonic() + _SWAP_RETRY_S
    while True:
        try:
            os.replace(tmp, target)
            return
        except PermissionError as e:
            if time.monotonic() >= deadline:
                raise VoiceKitError(
                    f"The change loads, but {target.name} couldn't be replaced "
                    f"(another program has it open: {e.strerror or e}), so nothing "
                    f"changed. Close it and try again.") from None
            time.sleep(0.1)


def _swap_validated_all(items: list, provided: frozenset | None = None, also: tuple = (),
                        against: str | None = None, read_tool: str = "",
                        hint=None, bank=None) -> _FileSnapshot:
    """_swap_validated for several files written together (a create replace:
    launcher + body, steps file + stub). `items` is [(target, text,
    fail_msg)] — fail_msg None for a file that isn't AutoHotkey (not checked,
    still moved into place the same way). Every copy is written and every
    check passes BEFORE the first rename; the renames then run in order, and
    if one fails the files already moved get their previous bytes back.
    `also` names extra files to snapshot (ones the caller may delete next);
    `against` and `hint` (see _swap_validated) apply to the first item.

    `bank(snap)` (_banker) keeps what is about to be replaced as a saved
    version, after the checks and BEFORE the first rename, and returns the
    reply fields (snap.banked). A bank that fails refuses the change with
    nothing changed: banking after the rename lost the old code when the
    store failed, while the tool reported an error for a change that was
    live (review 2026-12-23). A swap refused after a bank is harmless (the
    same content is kept once)."""
    copies: list[Path] = []
    try:
        for target, text, _msg in items:
            copies.append(_check_copy(target))
            _write_new(copies[-1], text)
        for (target, _text, msg), tmp in zip(items, copies):
            if msg is None:
                continue
            ok, err = validate_ahk(str(tmp), provided=provided)
            if not ok:
                # Explained while the copy is on disk (the hint reads the
                # failing line from the file the error names), then renamed back.
                extra = ""
                if hint is not None and target == items[0][0]:
                    try:
                        extra = hint(err) or ""
                    except Exception:
                        extra = ""
                raise VoiceKitError(_unswap_paths(
                    f"{msg}\n{_explain_ahk_error(err, script=tmp)}"
                    + (f"\n{extra}" if extra else ""), tmp, target))
        snap = _FileSnapshot(*[t for t, _x, _m in items], *also)
        if against is not None:
            target = items[0][0]
            now = snap.prev(target)
            if now is None or _text_sha256(_decode_any(now)) != _text_sha256(against):
                raise VoiceKitError(
                    f"Refused: {target.name} changed while this change was being load-checked "
                    f"— someone else edited it. Nothing was changed. Read it again"
                    f"{f' ({read_tool})' if read_tool else ''}, then redo your change against "
                    f"what's there now.")
        if bank is not None:
            try:
                snap.banked = bank(snap) or {}
            except (OSError, VoiceKitError) as e:
                _unbank(snap)
                why = e.strerror if isinstance(e, OSError) and e.strerror else \
                    ("a file is in the way" if isinstance(e, OSError) else str(e))
                raise VoiceKitError(
                    f"The change loads, but the version it would replace couldn't be saved "
                    f"first ({why}), so nothing changed.") from None
        done: list[Path] = []
        try:
            for (target, _t, _m), tmp in zip(items, copies):
                _replace_retrying(tmp, target)
                done.append(target)
        except BaseException:
            for p in done:
                raw = snap.prev(p)
                try:
                    if raw is None:
                        p.unlink(missing_ok=True)
                    else:
                        p.write_bytes(raw)
                except OSError:
                    pass
            _unbank(snap)              # nothing changed: no version of it either
            raise
        return snap
    finally:
        for tmp in copies:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _unswap_paths(text: str, tmp: Path, target: Path) -> str:
    """Error text about the check copy, made to name the real file — the
    full path and the bare file name (AutoHotkey prints either)."""
    return text.replace(str(tmp), str(target)).replace(tmp.name, target.name)



# ---------------------------------------------------------------------------
# Explaining load errors (WP1 — the extraction feedback)
#
# AutoHotkey v2 puts functions, classes and variables in ONE case-insensitive
# namespace, so top-level code that assigns to `LOG` fails with "This Func
# cannot be used as an output variable. Specifically: LOG" — and nothing in
# that text says Log is an AutoHotkey BUILT-IN (it is: the clash in that report was not
# VoiceKit's doing, and a VK_ prefix on our names would not have stopped it),
# or that Notify comes from lib\_Common.ahk. _explain_ahk_error appends one
# plain-English hint naming where the name comes from. It is applied at the
# user-facing raise sites (_write_validated, create_snippet, _clash_error,
# run_ahk_snippet) and deliberately NOT inside validate_ahk: master_preflight
# truncates that text and _error_module parses it. The hint goes at the END,
# so the first "file.ahk (N)" in the text is still AutoHotkey's own.
# ---------------------------------------------------------------------------

# AutoHotkey v2 built-in classes (a clash with one reads "This Class ...").
_AHK_BUILTIN_CLASSES = frozenset(n.lower() for n in """
Any Array BoundFunc Buffer ClipboardAll Class Closure ComObjArray ComObject ComValue
ComValueRef Enumerator Error File Float Func Gui IndexError InputHook Integer Map
MemberError Menu MenuBar MethodError Number Object OSError Primitive PropertyError
RegExMatchInfo String TargetError TimeoutError TypeError UnsetError UnsetItemError
ValueError VarRef ZeroDivisionError
""".split())

# AutoHotkey v2 built-in functions and classes — every name here resolves to a
# Func or Class in a bare v2 process (test_load_error_explains_name_clash
# checks each one against the installed interpreter, so the list can't rot).
# Used to say "an AutoHotkey built-in" without spawning a probe; a name not
# listed here still gets identified by a one-line /validate probe.
AHK_BUILTINS = _AHK_BUILTIN_CLASSES | frozenset(n.lower() for n in """
Abs ACos ASin ATan BlockInput CallbackCreate CallbackFree CaretGetPos Ceil Chr Click
ClipWait ComCall ComObjActive ComObjConnect ComObjFlags ComObjFromPtr ComObjGet
ComObjQuery ComObjType ComObjValue ControlAddItem ControlChooseIndex ControlChooseString
ControlClick ControlDeleteItem ControlFindItem ControlFocus ControlGetChecked
ControlGetChoice ControlGetClassNN ControlGetEnabled ControlGetExStyle ControlGetFocus
ControlGetHwnd ControlGetIndex ControlGetItems ControlGetPos ControlGetStyle
ControlGetText ControlGetVisible ControlHide ControlHideDropDown ControlMove ControlSend
ControlSendText ControlSetChecked ControlSetEnabled ControlSetExStyle ControlSetStyle
ControlSetText ControlShow ControlShowDropDown CoordMode Cos Critical DateAdd DateDiff
DetectHiddenText DetectHiddenWindows DirCopy DirCreate DirDelete DirExist DirMove
DirSelect DllCall Download DriveEject DriveGetCapacity DriveGetFileSystem DriveGetLabel
DriveGetList DriveGetSerial DriveGetSpaceFree DriveGetStatus DriveGetStatusCD
DriveGetType DriveLock DriveRetract DriveSetLabel DriveUnlock Edit EditGetCurrentCol
EditGetCurrentLine EditGetLine EditGetLineCount EditGetSelectedText EditPaste EnvGet
EnvSet Exit ExitApp Exp FileAppend FileCopy FileCreateShortcut FileDelete FileEncoding
FileExist FileGetAttrib FileGetShortcut FileGetSize FileGetTime FileGetVersion
FileInstall FileMove FileOpen FileRead FileRecycle FileRecycleEmpty FileSelect
FileSetAttrib FileSetTime Floor Format FormatTime GetKeyName GetKeySC GetKeyState
GetKeyVK GetMethod GroupActivate GroupAdd GroupClose GroupDeactivate GuiCtrlFromHwnd
GuiFromHwnd HasBase HasMethod HasProp HotIf HotIfWinActive HotIfWinExist
HotIfWinNotActive HotIfWinNotExist Hotkey Hotstring IL_Add IL_Create IL_Destroy
ImageSearch IniDelete IniRead IniWrite InputBox InstallKeybdHook InstallMouseHook InStr
IsAlnum IsAlpha IsDigit IsFloat IsInteger IsLabel IsLower IsNumber IsObject
IsSetRef IsSpace IsTime IsUpper IsXDigit KeyHistory KeyWait ListHotkeys ListLines
ListVars ListViewGetContent Ln LoadPicture Log LTrim Max MenuFromHandle MenuSelect Min
Mod MonitorGet MonitorGetCount MonitorGetName MonitorGetPrimary MonitorGetWorkArea
MouseClick MouseClickDrag MouseGetPos MouseMove MsgBox NumGet NumPut ObjAddRef
ObjBindMethod ObjFromPtr ObjFromPtrAddRef ObjGetBase ObjGetCapacity ObjHasOwnProp
ObjOwnPropCount ObjOwnProps ObjPtr ObjPtrAddRef ObjRelease ObjSetBase ObjSetCapacity
OnClipboardChange OnError OnExit OnMessage Ord OutputDebug Pause Persistent
PixelGetColor PixelSearch PostMessage ProcessClose ProcessExist ProcessGetName
ProcessGetParent ProcessGetPath ProcessSetPriority ProcessWait ProcessWaitClose Random
RegCreateKey RegDelete RegDeleteKey RegExMatch RegExReplace RegRead RegWrite Reload
Round RTrim Run RunAs RunWait Send SendEvent SendInput SendLevel SendMessage SendMode
SendPlay SendText SetCapsLockState SetControlDelay SetDefaultMouseSpeed SetKeyDelay
SetMouseDelay SetNumLockState SetRegView SetScrollLockState SetStoreCapsLockMode
SetTimer SetTitleMatchMode SetWinDelay SetWorkingDir Shutdown Sin Sleep Sort SoundBeep
SoundGetInterface SoundGetMute SoundGetName SoundGetVolume SoundPlay SoundSetMute
SoundSetVolume SplitPath Sqrt StatusBarGetText StatusBarWait StrCompare StrGet StrLen
StrLower StrPtr StrPut StrReplace StrSplit StrTitle StrUpper SubStr Suspend SysGet
SysGetIPAddresses Tan Thread ToolTip TraySetIcon TrayTip Trim Type VarSetStrCapacity
VerCompare WinActivate WinActivateBottom WinActive WinClose WinExist WinGetClass
WinGetClientPos WinGetControls WinGetControlsHwnd WinGetCount WinGetExStyle WinGetID
WinGetIDLast WinGetList WinGetMinMax WinGetPID WinGetPos WinGetProcessName
WinGetProcessPath WinGetStyle WinGetText WinGetTitle WinGetTransColor
WinGetTransparent WinHide WinKill WinMaximize WinMinimize WinMinimizeAll
WinMinimizeAllUndo WinMove WinMoveBottom WinMoveTop WinRedraw WinRestore
WinSetAlwaysOnTop WinSetEnabled WinSetExStyle WinSetRegion WinSetStyle WinSetTitle
WinSetTransColor WinSetTransparent WinShow WinWait WinWaitActive WinWaitClose
WinWaitNotActive
""".split())

# The built-ins most likely to be picked as a variable name — the ones the
# server instructions list by name (the explainer covers every other one).
COMMON_BUILTIN_CLASHES = (
    "Log", "Round", "Max", "Min", "Abs", "Mod", "Exp", "Ln", "Floor", "Ceil",
    "Sort", "Format", "Type", "Random", "Chr", "Ord", "Trim", "Click", "Send",
    "Run", "Sleep", "Edit", "Exit", "Download", "File", "Map", "Array", "Object",
    "Buffer", "Error", "Number", "String", "Integer", "Gui", "Menu",
)

# Column-0 function definitions (`Name(params) {` / `=> expr`) and classes.
# Definitions only — a top-level CALL such as `OnError(LogUncaughtError)`
# has no brace/arrow after its parameter list, so it never counts.
_AHK_DEF_RE = re.compile(r"^([A-Za-z_]\w*)\(.*\)\s*(?:\{|=>)")
_AHK_CLASS_RE = re.compile(r"^class\s+([A-Za-z_]\w*)", re.IGNORECASE)
_AHK_INCLUDE_RE = re.compile(
    r'^[ \t]*#Include(?:Again)?[ \t]+(?:\*i[ \t]+)?"?([^";\r\n]+?)"?[ \t]*(?:[ \t];.*)?$',
    re.IGNORECASE)
_AHK_KEYWORDS = frozenset("if while for loop switch catch return until else try finally "
                          "throw static global local not and or is in contains".split())
_AHK_DEF_CACHE: dict = {}


def _ahk_file_defs(path: Path) -> tuple[dict, list[str]]:
    """({name_lower: (Name, kind, line)}, [raw #Include specs]) for one .ahk
    file. Cached by (path, mtime); an unreadable file gives nothing."""
    try:
        key = (str(path).lower(), path.stat().st_mtime_ns)
    except OSError:
        return {}, []
    if key in _AHK_DEF_CACHE:
        return _AHK_DEF_CACHE[key]
    try:
        lines = _read_text_any(path).splitlines()
    except OSError:
        return {}, []
    defs: dict = {}
    incs: list[str] = []
    for i, line in enumerate(lines, 1):
        m = _AHK_DEF_RE.match(line)
        if m and m.group(1).lower() not in _AHK_KEYWORDS:
            defs.setdefault(m.group(1).lower(), (m.group(1), "function", i))
            continue
        m = _AHK_CLASS_RE.match(line)
        if m:
            defs.setdefault(m.group(1).lower(), (m.group(1), "class", i))
            continue
        m = _AHK_INCLUDE_RE.match(line)
        if m and not m.group(1).startswith("<"):
            incs.append(m.group(1).strip())
    _AHK_DEF_CACHE[key] = (defs, incs)
    return defs, incs


def _resolve_include(spec: str, including: Path, script: Path) -> Path | None:
    """An #Include spec as a file path: %A_LineFile% is the including file,
    %A_ScriptDir% the ROOT script's folder, and a relative spec is taken from
    the including file's folder. A directory include (it only changes the
    include folder) and unknown variables yield None."""
    s = re.sub(r"(?i)%A_LineFile%", lambda _m: str(including), spec)
    s = re.sub(r"(?i)%A_ScriptDir%", lambda _m: str(script.parent), s)
    if "%" in s:
        return None
    p = Path(s)
    if not p.is_absolute():
        p = including.parent / p
    p = Path(os.path.normpath(str(p)))
    return p if p.suffix.lower() == ".ahk" else None


def ahk_defs_in_chain(script: Path) -> dict:
    """Every function/class definition a script sees through its #Include
    chain — itself first, then each include, nested (Browser.ahk pulls in
    UIA.ahk and Clip.ahk): {name_lower: (Name, kind, file, line)}. The first
    definition is listed first; every one is kept, because a "declaration
    conflicts" error is raised AT one of them and names the other."""
    script = Path(script)
    out: dict = {}
    seen: set = set()
    todo = [script]
    while todo and len(seen) < 64:
        f = todo.pop(0)
        k = str(f).lower()
        if k in seen:
            continue
        seen.add(k)
        defs, incs = _ahk_file_defs(f)
        for lk, (name, kind, line) in defs.items():
            out.setdefault(lk, []).append((name, kind, f, line))
        for spec in incs:
            target = _resolve_include(spec, f, script)
            if target is not None:
                todo.append(target)
    return out


def _voicekit_defs() -> dict:
    """Definitions in every VoiceKit library (lib\\*.ahk) and the master —
    the fallback for a clash inside the resident VoiceKit, where the failing
    module doesn't itself include the file that owns the name."""
    out: dict = {}
    for f in sorted((REPO_ROOT / "lib").glob("*.ahk")) + [REPO_ROOT / "VoiceKit.ahk"]:
        for lk, (name, kind, line) in _ahk_file_defs(f)[0].items():
            out.setdefault(lk, (name, kind, f, line))
    return out


def _vk_rel(p: Path) -> str:
    """A path as the user knows it: install-relative when under the install."""
    try:
        return str(Path(p).resolve().relative_to(REPO_ROOT.resolve()))
    except (ValueError, OSError):
        return str(p)


_BUILTIN_PROBE_CACHE: dict = {}
_BUILTIN_PROBE_CLASSES: set = set()   # probe-found built-ins that are classes


def _is_ahk_builtin(name: str) -> bool:
    """Whether `name` is an AutoHotkey built-in function/class: the curated
    list first, then (only for a name it doesn't know) a /validate of
    `<name> := 0` in an otherwise empty script — its error says Func/Class
    exactly when the interpreter already owns the name. Error path only."""
    lk = name.lower()
    if lk in AHK_BUILTINS:
        return True
    if not re.fullmatch(r"[A-Za-z_]\w*", name):
        return False
    if lk not in _BUILTIN_PROBE_CACHE:
        hit = False
        try:
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "probe.ahk"
                p.write_text(f"#Requires AutoHotkey v2.0\n{name} := 0\n", encoding="utf-8-sig")
                ok, err = validate_ahk(str(p), 10)
                m = None if ok else re.search(
                    r"This (Func|Class) cannot be used as an output variable", err)
                hit = bool(m)
                if m and m.group(1) == "Class":
                    _BUILTIN_PROBE_CLASSES.add(lk)
        except (OSError, VoiceKitError):     # VoiceKitError: no interpreter to ask
            hit = False
        _BUILTIN_PROBE_CACHE[lk] = hit
    return _BUILTIN_PROBE_CACHE[lk]


def _name_origin(name: str, script: Path | None, prelude_lines: int = 0,
                 snippet: bool = False, skip_line: int = 0) -> str:
    """Where `name` comes from, as a phrase — "an AutoHotkey built-in
    function", "a VoiceKit function defined in lib\\_Common.ahk line 71,
    which this code includes", "a function defined in this same file at line
    3" — or "" when it can't be placed. `skip_line` (a line of `script`)
    is the definition the error itself points at, never the answer."""
    lk = name.lower()
    chain = ahk_defs_in_chain(script) if script is not None and Path(script).exists() else {}
    own = str(script).lower()
    hits = [h for h in chain.get(lk, []) if not (str(h[2]).lower() == own and h[3] == skip_line)]
    builtin = _is_ahk_builtin(name)
    if hits:
        _n, kind, f, line = hits[0]
        if str(f).lower() == own:
            if snippet and line <= prelude_lines:
                if lk == "out":
                    return ("the Out() helper run_ahk_snippet predefines (Out(value) "
                            "reports a line back to you)")
                return "a helper function run_ahk_snippet predefines"
            if snippet:
                return f"a {kind} your own code defines at snippet line {line - prelude_lines}"
            return f"a {kind} defined in this same file at line {line}"
        also = (f" (it replaces AutoHotkey's built-in {name}(), so the name is taken "
                f"either way)" if builtin else "")
        return (f"a VoiceKit {kind} defined in {_vk_rel(f)} line {line}{also}, which this "
                f"code includes")
    if builtin:
        return "an AutoHotkey built-in " + (
            "class" if lk in _AHK_BUILTIN_CLASSES | _BUILTIN_PROBE_CLASSES else "function")
    hit = _voicekit_defs().get(lk)
    if hit is not None:
        _n, kind, f, line = hit
        return (f"a VoiceKit {kind} defined in {_vk_rel(f)} line {line}, which is loaded "
                f"alongside this code")
    return ""


def _rename_example(name: str) -> str:
    return name[:1].lower() + name[1:] + "Text"


_QUOTE_HINT = ('Hint: AutoHotkey v2 escapes a double quote inside "..." as `" '
               '(backtick-quote), not "" as v1 did: "say `"hi`"". Or put the string '
               'in single quotes: \'say "hi"\'.')
_DOUBLED_QUOTE_RE = re.compile(r'\w""|""\w|"""')
# The file may be a live edit's check copy ('Foo.ahk.<pid>-<hex>.vkcheck.tmp',
# _check_copy): its errors are explained while it is still on disk, and the
# hints read the failing line from it — the real file still holds the OLD text.
_LOAD_ERR_LINE_RE = re.compile(
    r"(?m)^\s*(\S.*?\.ahk(?:\.\d+-[0-9a-f]+\.vkcheck\.tmp)?) \((snippet line )?(\d+)\) : ==>")
_RUNTIME_LINE_RE = re.compile(r"UNCAUGHT \w+: (.*?) — snippet line (\d+)")


def _failing_line(err: str, code: str | None) -> str:
    """The source line a load error points at: from `code` for a snippet (its
    errors are already renumbered to the snippet's own lines), else from the
    file the error names (still on disk at every raise site)."""
    m = _LOAD_ERR_LINE_RE.search(err)
    if not m:
        return ""
    n = int(m.group(3))
    if code is not None and m.group(2):
        lines = code.splitlines()
    else:
        try:
            lines = _read_text_any(Path(m.group(1))).splitlines()
        except OSError:
            return ""
    return lines[n - 1] if 0 < n <= len(lines) else ""


def _explain_ahk_error(text: str, code: str | None = None, script: Path | str | None = None,
                       prelude_lines: int = 0) -> str:
    """`text` plus a plain-English hint when it is one of the v2 errors whose
    raw wording never says what went wrong: a name clash (a variable or
    declaration colliding with a built-in, a VoiceKit library function, or
    run_ahk_snippet's Out) or a v1-style "" inside a string. Unchanged when
    nothing matches — a missed pattern costs the hint, never the error.

    `code` is the user's own code when the file is a run_ahk_snippet script
    (errors there are numbered in the snippet's lines, and runtime errors are
    explained too), `script` the file that failed (default: the one the error
    text names), `prelude_lines` the snippet prelude's length."""
    if not text or "\nHint: " in text:
        return text
    hints: list[str] = []
    snippet = code is not None
    m_file = _LOAD_ERR_LINE_RE.search(text)
    if script is None and m_file:
        script = m_file.group(1)
    script = Path(script) if script is not None else None

    # (1) Name clashes at load time.
    m = re.search(r"==> This (Func|Class) cannot be used as an output variable\.\s*"
                  r"Specifically:\s*([A-Za-z_]\w*)", text)
    if m:
        name = m.group(2)
        own = (_name_origin(name, script, prelude_lines, snippet)
               or f"already a {'function' if m.group(1) == 'Func' else 'class'}")
        hints.append(
            f"Hint: '{name}' is {own}. AutoHotkey v2 keeps functions, classes and "
            f"variables in one case-insensitive namespace, so code at the top level of a "
            f"script can't assign to that name (nor can a function that declares it "
            f"global). Rename your variable (e.g. {_rename_example(name)}), or move the "
            f"code inside a function, where plain variables are local.")
    m = re.search(r"==> This (function|class) declaration conflicts with an existing "
                  r"(Func|Class)\.\s*Specifically:\s*([A-Za-z_]\w*)", text)
    if m:
        name = m.group(3)
        # The error sits AT the second definition; the answer is the other one.
        at = (int(m_file.group(3)) + (prelude_lines if m_file.group(2) else 0)) if m_file else 0
        own = _name_origin(name, script, prelude_lines, snippet, skip_line=at) or "already defined"
        hints.append(
            f"Hint: '{name}' is {own}, so this {m.group(1)} can't be declared under the "
            f"same name (AutoHotkey v2 names are case-insensitive). Give yours a "
            f"different name, e.g. My{name}.")

    # (2) Clashes that only show at run time (run_ahk_snippet, exit 3).
    rt = _RUNTIME_LINE_RE.search(text) if snippet else None
    if rt:
        n = int(rt.group(2))
        lines = code.splitlines()
        line = lines[n - 1] if 0 < n <= len(lines) else ""
        msg = rt.group(1)
        # Names inside string literals are text, not references; a name after
        # a dot is a property/method, not the global of that name.
        bare = re.sub(r'"(?:`.|[^"`])*"|\'(?:`.|[^\'`])*\'', '""', line)
        if re.search(r"but got a (Func|Class)\b", msg):
            for w in dict.fromkeys(re.findall(r"(?<![.\w])([A-Za-z_]\w*)\b(?!\s*\()", bare)):
                if w.lower() in _AHK_KEYWORDS:
                    continue
                origin = _name_origin(w, script, prelude_lines, snippet)
                if origin:
                    hints.append(
                        f"Hint: on that line '{w}' is {origin}, not a variable — a variable "
                        f"of that name was never assigned, so AutoHotkey used the function "
                        f"itself. Rename the variable (e.g. {_rename_example(w)}).")
                    break
        elif re.search(r'has no method named "Call"', msg):
            for w in dict.fromkeys(re.findall(r"(?<![.\w])([A-Za-z_]\w*)\s*\(", bare)):
                if w.lower() in _AHK_KEYWORDS:
                    continue
                # Only a name that IS a function can be "hidden" — calling a
                # variable that holds a string fails with the same message.
                if re.search(rf"(?i)\b{re.escape(w)}\b(?!\s*\()", code) and \
                        _name_origin(w, script, prelude_lines, snippet):
                    hints.append(
                        f"Hint: {w}() is called on that line, but a variable or parameter "
                        f"named {w.lower()} in the same scope hides the function (AutoHotkey "
                        f"v2 names are case-insensitive). Rename the variable, e.g. "
                        f"{w.lower()}Val.")
                    break

    # (3) v1-style doubled quotes.
    if m_file:
        spec = re.search(r"Specifically:\s*(.*)", text)
        if _DOUBLED_QUOTE_RE.search(_failing_line(text, code)) or \
                (spec and '"""' in spec.group(1)):
            hints.append(_QUOTE_HINT)

    # (4) What a half-finished multi-step edit looks like (Karbon File
    # feedback item 4): a call added before the function it calls exists.
    # Measured 2026-10-14: the missing function reads as a variable nobody
    # assigns ('==> Warning: This local/global variable appears to never be
    # assigned a value. Specifically: Later'), a changed signature as
    # 'Too many parameters passed to function.'
    w = re.search(r"==> Warning: This (?:local |global )?variable appears to never be "
                  r"assigned a value\.\s*Specifically:\s*([A-Za-z_]\w*)", text)
    if w:
        hints.append(
            f"Hint: nothing defines or assigns '{w.group(1)}' — usually a call to a function "
            f"that doesn't exist (yet), or a misspelled variable. If you are in the middle of "
            f"a change that adds the function in a later step, send every splice in ONE "
            f"call: edit_hotkey_module / edit_macro take edits=[{{old_string, new_string}}, "
            f"...], applied together with one load check.")
    elif re.search(r"==> Too (?:many|few) parameters passed to function", text):
        hints.append(
            "Hint: the call doesn't match the function's parameter list. If this change "
            "also updates that function, send both splices in ONE call (edits=[...] on "
            "edit_hotkey_module / edit_macro) — each step alone may not load.")

    # (5) A string/number assigned to `base` — loads clean, fails at run time
    # (measured: TypeError 'Expected an Object but got a String.', ValueError
    # 'Invalid base.' for an object literal). _lint_saved_code refuses it in
    # saved code; a snippet only finds out here.
    if rt and BASE_RUNTIME_RE.search(rt.group(1)):
        n = int(rt.group(2))
        lines = code.splitlines()
        line = lines[n - 1] if 0 < n <= len(lines) else ""
        if _base_assignments(line) or re.search(r"(?i)\.base\b|[{,]\s*base\s*:", line):
            hints.append(
                "Hint: 'base' is every object's prototype in AutoHotkey v2, not a property "
                "you can name — it only accepts an object. Rename the field (e.g. baseName).")

    # (6) '??' after something that isn't a plain variable. Measured
    # 2026-12-23 on 2.0.26: `m["a"] ?? 0` and `o.p ?? 0` fail to load with
    # '==> Syntax error.' and 'Specifically: ?? 0'.
    if re.search(r"==> Syntax error\.\s*Specifically:\s*\?\?", text):
        hints.append(
            "Hint: in AutoHotkey 2.0 the left side of ?? must be a plain variable. For an "
            "item or a property write m.Has(\"a\") ? m[\"a\"] : 0, or "
            "o.HasOwnProp(\"p\") ? o.p : 0.")

    # (7) A local that hides the function the same line calls (run time:
    # 'This local variable has not been assigned a value.' with the name as
    # Extra, measured 2026-12-23 for `s := S(v)` and `gui := Gui()` inside a
    # function). _lint_warnings says the same about saved code.
    lv = re.search(r"UNCAUGHT \w+: This local variable has not been assigned a value\..*?"
                   r"\((\w+)\) — snippet line (\d+)", text, re.S) if snippet else None
    if lv:
        name, n = lv.group(1), int(lv.group(2))
        lines = code.splitlines()
        bare = _STR_LIT_RE.sub('""', lines[n - 1] if 0 < n <= len(lines) else "")
        called = re.search(rf"(?i)(?<![\w.%]){re.escape(name)}\s*\(", bare)
        if called and (name.lower() in AHK_BUILTINS
                       or _name_origin(name, script, prelude_lines, snippet)):
            hints.append(
                f"Hint: {name} is assigned in that function, so there it is a local variable, "
                f"and {called.group(0).rstrip('( ')}(...) calls that variable instead of the "
                f"function or class of that name (names ignore case). Rename the variable, "
                f"e.g. {name}Val.")
    if not hints:
        return text
    return text.rstrip() + "\n" + "\n".join(hints)


class _FailedScan(list):
    """What a process scan returns when the query itself failed (a timeout, a
    PowerShell error, output that isn't JSON): an empty list, so a caller that
    only displays rows shows nothing, that still SAYS it failed — a caller
    that decides on the answer must not read "nothing matched" into it."""
    failed = True


def _scan_failed(rows) -> bool:
    return bool(getattr(rows, "failed", False))


# A process scan normally takes about a second. A caller that DECIDES on it
# (launch the Studio over a session? refuse a second loop?) waits this long
# before calling it unknown; a display caller uses the shorter bound below.
_SCAN_DECIDE_TIMEOUT_S = 30


def _scan_display_timeout() -> int:
    return min(30, max(5, max_wait_s() // 3))


def _cim_processes(where: str = "", timeout_s: float | None = None) -> list:
    """Running processes from ONE Win32_Process query (PowerShell CIM):
    [{pid, ppid, name, cmd, started}], optionally narrowed by a WQL `where`
    (e.g. "Name = 'AutoHotkey64.exe'"). `started` is yyyyMMddHHmmss ("" when
    Windows didn't say). A _FailedScan (empty, .failed) when the query itself
    fails, so "failed" and "nothing matched" can be told apart. timeout_s:
    None = the display bound (_scan_display_timeout).

    The one process-listing mechanism in this module: _ahk_processes,
    _python_processes and list_processes are filters over it. There used to
    be three hand-written queries with drifting rules (one hard-coded
    AutoHotkey64.exe and ignored the override, one matched an unanchored
    pattern). Output is forced to UTF-8: PowerShell writes the console's OEM
    code page otherwise, which turned an accented client name in a command
    line into mojibake."""
    filt = (" -Filter \"" + where + "\"") if where else ""
    cmd = (
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); "
        "$list = Get-CimInstance Win32_Process" + filt + " | "
        "ForEach-Object { @{pid = $_.ProcessId; ppid = $_.ParentProcessId; name = $_.Name; "
        "cmd = $_.CommandLine; "
        "started = $(if ($_.CreationDate) { $_.CreationDate.ToString('yyyyMMddHHmmss') } "
        "else { '' })} }; "
        "ConvertTo-Json -InputObject @($list) -Compress"
    )
    try:
        # Normally about a second. The display bound sits well inside
        # max_wait_s(): those callers (list_processes, health) wrap other
        # work around it.
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, timeout=timeout_s or _scan_display_timeout(),
            stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        if r.returncode != 0:
            return _FailedScan()
        rows = json.loads((r.stdout or b"").decode("utf-8-sig", "replace") or "[]")
    except (ValueError, OSError, subprocess.SubprocessError):
        return _FailedScan()
    out = []
    for row in rows if isinstance(rows, list) else [rows]:
        if isinstance(row, dict):     # @($null) serializes as [null] when nothing matched
            out.append({"pid": _as_int(row.get("pid")), "ppid": _as_int(row.get("ppid")),
                        "name": str(row.get("name") or ""), "cmd": str(row.get("cmd") or ""),
                        "started": str(row.get("started") or "")})
    # Leave out the scan itself (this server's PowerShell child running this
    # query) and what it started (its console host): a caller can do nothing
    # with them, and the query's command line is long.
    me = os.getpid()
    scans = {r["pid"] for r in out
             if r["ppid"] == me and "Get-CimInstance Win32_Process" in r["cmd"]}
    return [r for r in out if r["pid"] not in scans and r["ppid"] not in scans]


def _ahk_processes(timeout_s: float = _SCAN_DECIDE_TIMEOUT_S) -> list:
    """Every process running OUR interpreter (basename of AHK_EXE — honors
    the VOICEKIT_AHK override, e.g. a UIA build): [{pid, cmd, started}];
    callers filter these rows in Python. `started` is yyyyMMddHHmmss. A
    _FailedScan when the query failed (see _scan_failed). Its callers mostly
    decide on the answer, so the default bound is the long one."""
    exe = os.path.basename(AHK_EXE).replace("'", "''")
    rows = _cim_processes("Name = '" + exe + "'", timeout_s)
    if _scan_failed(rows):
        return rows
    return [{"pid": r["pid"], "cmd": r["cmd"], "started": r["started"]} for r in rows]


def _script_matches(cmd: str, script_name: str, anchored: bool = True) -> bool:
    """Whether a command line runs `script_name` (repo-relative, e.g.
    "lib\\LoopRunner.ahk"). Anchored on REPO_ROOT so another VoiceKit tree's
    copy (the installed one under %LOCALAPPDATA%, a test's temp root) never
    counts as ours; anchored=False matches `\\<script_name>` in any folder.
    Either way the path separator anchors the name, so a macro whose base
    merely ENDS in it (RestartVoicekit.ahk vs \\VoiceKit.ahk) never matches.
    Caseless, like the PowerShell -like it replaces."""
    needle = ((str(REPO_ROOT) if anchored else "") + "\\" + script_name).lower()
    return needle in cmd.lower()


def _ahk_script_running(script_name: str, anchored: bool = True,
                        timeout_s: float | None = None) -> bool | None:
    """True if our interpreter is running `script_name` (see _script_matches),
    False if it isn't, None when the process scan failed — the caller picks
    the safe answer for its decision. anchored=False is for callers where a
    false "running" is the SAFE mistake (refusing to relaunch a Studio that
    may hold unsaved work). timeout_s: None = the long, deciding bound."""
    procs = _ahk_processes(timeout_s) if timeout_s else _ahk_processes()
    if _scan_failed(procs):
        return None
    return any(_script_matches(p["cmd"], script_name, anchored) for p in procs)


# --- Liveness of one pid, without spawning anything -------------------------
# health() rides on EVERY tool response, and asking PowerShell/CIM "is the
# master running" cost ~0.5 s a call (measured) — most of it PowerShell
# starting up. The master already publishes its pid and a 5-second heartbeat
# in logs\master-status.ini; checking that pid through kernel32 takes well
# under a millisecond.
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_PROCESS_TERMINATE = 0x0001
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                             wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    k.WaitForMultipleObjects.restype = wintypes.DWORD
    k.WaitForMultipleObjects.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                         wintypes.BOOL, wintypes.DWORD)
    k.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    return k


def _pid_image(pid: int) -> str | None:
    """The full image path of a LIVE process, or None when the pid isn't
    running (or can't be opened at all)."""
    import ctypes
    from ctypes import wintypes
    if not pid or os.name != "nt":
        return None
    k = _kernel32()
    h = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return None
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != _STILL_ACTIVE:
            return None
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        k.CloseHandle(h)


def _master_alive() -> bool | None:
    """Fast answer to "is THIS tree's master running", from the pid and
    heartbeat it writes to logs\\master-status.ini (the file sits under
    REPO_ROOT, so another tree's master can never answer for this one).

    True   the pid is alive, runs our interpreter, and the heartbeat is fresh.
    False  the pid is gone and the file settles it: the master exited
           cleanly, or its heartbeat went stale along with it.
    None   can't tell cheaply — no status file; the pid is alive but the
           heartbeat is stale (right after resume from sleep, or a dead
           master's pid reused by some other AutoHotkey process); or the pid
           is gone while its heartbeat is still FRESH and it didn't exit
           cleanly. That last one is a reload in flight: #SingleInstance
           Force has killed the old master and the new one hasn't written
           its pid yet — answering "not running" there would skip a reload
           and tell the caller VoiceKit is down. The caller falls back to
           the process scan for these rare cases."""
    st = read_master_status()
    pid = _as_int(st.get("pid"))
    if not pid:
        return None
    age = _age_seconds(st.get("heartbeat", ""))
    fresh = age is not None and age <= 20
    handover = fresh and st.get("clean_exit") != "1"
    image = _pid_image(pid)
    if image is None:
        return None if handover else False   # handover: let the scan decide
    if image and os.path.basename(image).lower() != os.path.basename(AHK_EXE).lower():
        return False                      # the pid now belongs to something else
    if st.get("clean_exit") == "1" and not fresh:
        return None                       # an exited master's pid, reused by AHK
    return True if fresh else None


def _master_restarting() -> bool:
    """A reload in flight, from the status file alone: the recorded pid is
    gone, but its heartbeat is still fresh and it didn't exit cleanly —
    #SingleInstance Force has replaced the old master and the new one hasn't
    written its pid yet (it does so within its first moments). _master_alive
    answers None for exactly this; this names it, so a caller can wait for
    the new master or say "restarting" instead of "not running"."""
    st = read_master_status()
    pid = _as_int(st.get("pid"))
    if not pid or st.get("clean_exit") == "1":
        return False
    age = _age_seconds(st.get("heartbeat", ""))
    return age is not None and age <= 20 and _pid_image(pid) is None


def _await_master_after_restart(timeout_s: float = 6.0) -> bool | None:
    """If a reload is in flight, wait (briefly) for the new master to report
    in. True once it has; False when the wait ran out mid-restart; None when
    no restart was in flight (the caller's usual check applies)."""
    if not _master_restarting():
        return None
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _master_alive() is True:
            return True
        time.sleep(0.25)
    return _master_alive() is True


def voicekit_running() -> bool | None:
    """True if the resident VoiceKit master (THIS tree's) is running, False
    if it isn't, None when that can't be told (the status file can't answer
    and the process scan failed — each caller treats None as the safe answer
    for what it decides). The status file answers almost every time; the
    process scan only runs when it can't (see _master_alive)."""
    alive = _master_alive()
    if alive is not None:
        return alive
    return _ahk_script_running("VoiceKit.ahk")


# health() rides on every reply. When the status file can't answer (no master
# has ever run, a master died, a stale heartbeat after sleep) the fallback
# scan costs over a second (PowerShell CIM), so health() reuses its answer for
# this long. Only health(): reload and launch decisions call voicekit_running.
_HEALTH_SCAN_TTL_S = 10.0
_HEALTH_SCAN_CACHE: dict = {}       # "scan" -> ((root, interpreter), monotonic, answer)


def _health_running() -> bool | None:
    """voicekit_running for health(): the same live status-file check, with the
    process-scan fallback cached for _HEALTH_SCAN_TTL_S and bounded by the
    short display timeout. None (not cached) when the scan failed."""
    alive = _master_alive()
    if alive is not None:
        return alive
    key = (str(REPO_ROOT), AHK_EXE)
    hit = _HEALTH_SCAN_CACHE.get("scan")
    now = time.monotonic()
    if hit and hit[0] == key and now - hit[1] < _HEALTH_SCAN_TTL_S:
        return hit[2]
    answer = _ahk_script_running("VoiceKit.ahk", timeout_s=_scan_display_timeout())
    if answer is not None:
        _HEALTH_SCAN_CACHE["scan"] = (key, time.monotonic(), answer)
    return answer


# ---------------------------------------------------------------------------
# Master health: preflight, quarantine, status file
#
# VoiceKit.ahk pulls hotkeys\_index.ahk in at COMPILE time, so one module that
# stops parsing means the master never starts and every hotkey AND snippet dies
# with it. Mirrors lib\_Common.ahk MasterPreflight / IndexModules — keep the two
# in step, the same way the bridge allocator and the step formats are kept.
# ---------------------------------------------------------------------------
# Derived paths are functions, not constants: tests retarget REPO_ROOT at a
# temp directory, and an import-time constant would keep pointing at the real
# repo (silently testing — or worse, editing — the live install).
def _master_path() -> Path:
    return REPO_ROOT / "VoiceKit.ahk"


def _hotkeys_index() -> Path:
    _seed_live("hotkeys\\_index.ahk")
    return REPO_ROOT / "hotkeys" / "_index.ahk"


def _launcher_path() -> Path:
    return REPO_ROOT / "VoiceKitLauncher.ahk"


def _status_ini() -> Path:
    return REPO_ROOT / "logs" / "master-status.ini"


def _safe_mode_flag() -> Path:
    return REPO_ROOT / "logs" / "safe-mode.flag"


def _runs_ini() -> Path:
    return REPO_ROOT / "logs" / "workflow-runs.ini"


def _runs_log() -> Path:
    return REPO_ROOT / "logs" / "workflow-runs.log"


_INCLUDE_RE = re.compile(r'(?i)#Include\s+"%A_ScriptDir%\\(hotkeys\\[^"]+)"')

# Set when a reload was refused because the files wouldn't load. Reported by
# health() until a reload succeeds — a silently skipped reload is exactly the
# kind of quiet failure this whole change exists to remove.
_LAST_RELOAD_ERROR = ""
_LAST_RELOAD_ERROR_AT = ""      # AHK-style stamp; a master started later clears it
# What the LAST reload's preflight parked: {lowercased rel: the load error}.
# A module can pass its standalone load check and still break the master —
# a function or hotkey that another loaded file also defines only clashes
# when VoiceKit.ahk compiles everything together — so the preflight parks it
# and the reload goes ahead without it. Callers check this to find out
# whether the module they just wrote is one of those (and roll it back).
_LAST_PARKED: dict = {}
# The last VoiceKitLauncher.ahk this module started (a Popen), so the next
# reload can wait for it — see _wait_for_last_launcher.
_LAST_LAUNCH = None
# FastMCP runs sync tools on a thread pool, so two tool calls can overlap.
# Every tool that reloads the master and then reads what that reload parked
# (_LAST_PARKED) holds this for the whole write-reload-check sequence, so one
# call can never judge its write by another call's reload. Re-entrant: the
# tools nest (delete_automation -> _remove_companion_hotkey -> reload).
_RELOAD_LOCK = threading.RLock()


def _serialized(fn):
    """Run `fn` holding _RELOAD_LOCK (see above)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _RELOAD_LOCK:
            return fn(*args, **kwargs)
    return wrapper


def _read_text_any(path: Path) -> str:
    """Read a file whose encoding we don't control — the ONE text reader here.
    AutoHotkey's IniWrite creates logs\\master-status.ini as UTF-16LE with a
    BOM (measured), Notepad may save a macro as UTF-16 or ANSI, and an older
    or hand-edited file may carry no BOM at all. Line endings are left as
    they are on disk. Lenient (bad bytes read as U+FFFD): for reading and
    showing only — a path that writes the text back uses _read_text_strict."""
    return _decode_any(path.read_bytes())


def _read_text_strict(path: Path) -> str:
    """_read_text_any for a read-modify-write: a file whose bytes aren't
    valid text after its BOM is refused instead of decoded, since writing the
    decoded text back would replace those bytes with U+FFFD for good."""
    raw = path.read_bytes()
    try:
        return _decode_any(raw, strict=True)
    except UnicodeDecodeError as e:
        raise VoiceKitError(
            f"{path.name} has bytes that aren't valid text (at byte {e.start}), so it wasn't "
            f"changed — rewriting it would lose them. Open it in a text editor, fix or re-save "
            f"it as UTF-8, then try again.") from None


def _lf(text: str) -> str:
    """Universal newlines (CRLF / CR -> LF) — what Path.read_text gives."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _decode_any(raw: bytes, strict: bool = False) -> str:
    """Decode bytes the way _read_text_any reads a file. Never raises: a BOM'd
    file with one bad byte, or a UTF-16 file read while AutoHotkey was
    rewriting it (an odd length), decodes with U+FFFD in place of the bad
    part — a strict decode there dropped the session instructions at start
    and the health block on a call. strict=True raises UnicodeDecodeError
    there instead (_read_text_strict); a file without a BOM never raises
    (not UTF-8: ANSI)."""
    errors = "strict" if strict else "replace"
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors)
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig", errors)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def index_modules() -> dict:
    """Modules hotkeys\\_index.ahk lists, split into the ones that load and the
    ones parked by a preflight. Mirrors lib\\_Common.ahk IndexModules."""
    active: list[str] = []
    parked: list[str] = []
    if _hotkeys_index().exists():
        for line in _read_text_any(_hotkeys_index()).splitlines():
            m = _INCLUDE_RE.search(line)
            if not m:
                continue
            (parked if line.lstrip().startswith(";") else active).append(m.group(1))
    return {"active": active, "quarantined": parked}


# ---------------------------------------------------------------------------
# Per-user files: shipped defaults vs live copies (2026-09-30)
#
# hotkeys\_index.ahk, bridge-map.txt and hotkeys\Snippets.ahk are the user's
# data (every create/delete rewrites them), so git tracks only the shipped
# <name>.default.<ext> and the live copies are made on demand. Mirrors
# lib\_Common.ahk SeedUserFiles / SeedMergeShipped exactly —
# test_seed_user_files_matches_ahk runs both on one sandbox. The path
# accessors (_hotkeys_index, _bridge_map_file, _snippets_file) seed a
# MISSING live file on first use, so an MCP call on a fresh clone works
# before VoiceKit has ever started; the merge of newly shipped lines runs
# with the preflight, like the AHK side.
# ---------------------------------------------------------------------------
USER_FILE_PAIRS = (
    ("hotkeys\\_index.ahk", "hotkeys\\_index.default.ahk"),
    ("bridge-map.txt", "bridge-map.default.txt"),
    ("hotkeys\\Snippets.ahk", "hotkeys\\Snippets.default.ahk"),
)


def _repo_rel(rel: str) -> Path:
    return REPO_ROOT.joinpath(*rel.split("\\"))


def _seed_live(rel: str) -> bool:
    """Create live file `rel` from its shipped default when it is missing
    (a byte copy, like AHK FileCopy). True when it was created — and then
    logged to created.log the way AHK SeedUserFilesLogged does, whichever
    path got here (seed_user_files, or a path getter seeding on first use)."""
    default = next((d for l, d in USER_FILE_PAIRS if l == rel), None)
    if default is None:
        return False
    live, src = _repo_rel(rel), _repo_rel(default)
    if live.exists() or not src.exists():
        return False
    try:
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_bytes(src.read_bytes())
    except OSError:
        return False
    try:
        log(f"seeded | {rel} | created from its shipped default")
    except OSError:
        pass
    return True


def _seed_map_record(line: str):
    """(combo, file) of a bridge-map record line — a leading ';' is stripped,
    so a commented-out record still parses — or None. Mirrors SeedMapRecord."""
    parts = line.lstrip("; \t").split("|")
    if len(parts) < 3 or not parts[0].strip(" \t") or not parts[2].strip(" \t"):
        return None
    return parts[0].strip(" \t"), parts[2].strip(" \t")


def _seed_append(path: Path, current: str, lines: list[str]) -> bool:
    """Append lines in the file's own line-ending style (SeedAppendLines)."""
    eol = "\r\n" if "\r\n" in current else "\n"
    txt = eol if current and not current.endswith("\n") else ""
    txt += "".join(l + eol for l in lines)
    try:
        if path.exists():
            _append(path, txt)
        else:
            _write_new(path, txt)
        return True
    except OSError:
        return False


def seed_user_files() -> dict:
    """Make the live per-user files: create a missing one from its default,
    then append any SHIPPED _index include / bridge-map record the live file
    lacks — keyed by module file, commented-out copies counting as present,
    skipped when the module file is gone or its key is taken (and then its
    include is held back too). Snippets.ahk is seeded only, never merged.
    Returns {"created": [rel...], "merged": [line...], "index_changed": bool}.
    Mirrors lib\\_Common.ahk SeedUserFiles."""
    out = {"created": [], "merged": [], "index_changed": False}
    for rel, _default in USER_FILE_PAIRS:
        if _seed_live(rel):
            out["created"].append(rel)
            if rel == "hotkeys\\_index.ahk":
                out["index_changed"] = True
    try:
        _seed_merge_shipped(out)
    except OSError:
        pass
    # (A created file was logged by _seed_live itself.)
    for line in out["merged"]:
        log(f"seeded | shipped line added | {line}")
    return out


def _seed_merge_shipped(out: dict) -> None:
    idx, idx_def = _repo_rel("hotkeys\\_index.ahk"), _repo_rel("hotkeys\\_index.default.ahk")
    bmap, bmap_def = _repo_rel("bridge-map.txt"), _repo_rel("bridge-map.default.txt")

    def read_or(f: Path) -> str:
        try:
            return _read_text_any(f)
        except OSError:
            return ""

    def lines(text: str) -> list[str]:     # Loop Parse text, "`n", "`r"
        return [l.replace("\r", "") for l in text.split("\n")]

    live_idx, live_map = read_or(idx), read_or(bmap)
    ship_inc: list[tuple[str, str]] = []
    ship_rec: dict[str, tuple[str, str, str]] = {}   # lower(file) -> (combo, file, line)
    if idx_def.exists():
        for l in lines(read_or(idx_def)):
            m = _INCLUDE_RE.search(l)
            if m and not l.lstrip(" \t").startswith(";"):
                ship_inc.append((m.group(1), l.strip(" \t")))
    if bmap_def.exists():
        for l in lines(read_or(bmap_def)):
            r = _seed_map_record(l)
            if r and not l.lstrip(" \t").startswith(";"):
                ship_rec[r[1].lower()] = (r[0], r[1], l.strip(" \t"))
    have_inc = {m.group(1).lower() for l in lines(live_idx) if (m := _INCLUDE_RE.search(l))}
    have_rec = {r[1].lower() for l in lines(live_map) if (r := _seed_map_record(l))}
    used = _used_bridge_keys()           # once — it reads and scans the whole map
    free = [k for k in BRIDGE_POOL if k not in used]

    def key_of(combo: str) -> str | None:
        if combo[:len(_COMBO_PREFIX)].lower() != _COMBO_PREFIX.lower():
            return None
        return combo[len(_COMBO_PREFIX):].upper()

    add_idx, add_map, blocked = [], [], set()
    for low, (combo, file, line) in sorted(ship_rec.items()):   # AHK Maps enumerate sorted
        if low in have_rec or not _repo_rel(file).exists():
            continue
        k = key_of(combo)
        if k is None or k not in free:
            blocked.add(low)
            continue
        add_map.append(line)
        free.remove(k)
    for rel, line in ship_inc:
        if rel.lower() in have_inc or rel.lower() in blocked or not _repo_rel(rel).exists():
            continue
        add_idx.append(line)
    if add_idx and _seed_append(idx, live_idx, add_idx):
        out["index_changed"] = True
    if add_map:
        _seed_append(bmap, live_map, add_map)
    out["merged"] += add_idx + add_map


def _error_module(err_text: str) -> str:
    """The repo-relative module an AHK load error points at, or "" when the
    failure isn't in a module we're allowed to park (a broken lib\\ or
    VoiceKit.ahk is ours to fix, not to disable). Mirrors MasterErrorModule."""
    if not err_text:
        return ""
    m = re.search(r"(?m)^\s*(\S.*?\.ahk) \(\d+\)", err_text)
    if not m:
        return ""
    # A module whose FILE is gone: AutoHotkey blames the manifest doing the
    # including ('...\hotkeys\_index.ahk (7) : ==> #Include file "...\Gone.ahk"
    # cannot be opened.'), which can't park itself — so name the missing
    # module instead. Only when the manifest is the includer; a missing file
    # included from inside a module already blames that module.
    if re.search(r"(?i)\\hotkeys\\_index\.ahk$", m.group(1)):
        miss = re.search(r'(?i)#Include file "[^"]*\\(hotkeys\\[^"\\]+\.ahk)" cannot be opened',
                         err_text)
        return miss.group(1) if miss else ""
    rel = re.search(r"(?i)\\(hotkeys\\[^\\]+\.ahk)$", m.group(1))
    return rel.group(1) if rel else ""


def _comment_out_include(rel: str, note: str) -> bool:
    """Comment out every uncommented #Include of `rel`, tagging why.
    hotkeys\\_index.ahk's own header documents ";" as the disable mechanism."""
    if not _hotkeys_index().exists():
        return False
    text = _read_text_strict(_hotkeys_index())      # rewritten below
    out, hit = [], False
    for line in text.splitlines():
        if "\\" + rel in line and not line.lstrip().startswith(";"):
            hit = True
            line = f"; {line}    {note}"
        out.append(line)
    if not hit:
        return False
    # BOM + LF like the AHK mirror (CommentOutLinesContaining). A bare
    # write_text would translate every \n to \r\n on Windows.
    _write_new(_hotkeys_index(), "\n".join(out).rstrip("\n") + "\n")
    return True


def _warn_modules() -> list[str]:
    """Active modules carrying a #Warn directive — the suspects when the
    master's load check times out. Mirrors _Common.ahk MasterWarnModules."""
    out = []
    for rel in index_modules()["active"]:
        try:
            txt = _read_text_any(REPO_ROOT / rel)
        except OSError:
            continue
        if re.search(r"(?im)^[ \t]*#Warn\b", txt):
            out.append(rel)
    return out


def master_preflight(reasons: dict | None = None) -> tuple[bool, list[str], str]:
    """Make sure the master will load, parking broken modules until it does.
    Returns (ok, parked, error_text). ok=False means don't reload. Pass a dict
    as `reasons` to receive {parked rel: the load error that parked it}."""
    parked: list[str] = []
    reasons = {} if reasons is None else reasons
    stamp = _today()
    err = ""
    # The live per-user files first (mirrors MasterPreflight): a fresh clone
    # has none, and an upgrade may ship a hotkey the live manifest lacks.
    seed_user_files()
    for _ in range(6):                    # one broken module can hide the next
        ok, err = validate_ahk(str(_master_path()))
        if not ok and err.startswith(VALIDATE_BLOCKED):
            # Usually a #Warn dialog, but a slow login / AV scan / disk
            # contention can time out too — one retry at twice the bound
            # before parking anything (mirrors MasterPreflight).
            ok, err = validate_ahk(str(_master_path()), VALIDATE_TIMEOUT_S * 2)
        if ok:
            return True, parked, ""
        if err.startswith(VALIDATE_BLOCKED):
            # No error text to read — a dialog blocked the check. Park every
            # active module carrying #Warn (mirrors MasterPreflight).
            hit = False
            for rel in _warn_modules():
                if _comment_out_include(
                        rel, f"quarantined {stamp} — its #Warn warning blocked the load check"):
                    hit = True
                    parked.append(rel)
                    reasons[rel] = err
                    log(f"quarantined | {rel} | #Warn blocked the load check")
            if not hit:
                return False, parked, err
            continue
        rel = _error_module(err)
        why = ("this file is missing" if rel and not (REPO_ROOT / rel).exists()
               else "this file failed to load")
        if not rel or not _comment_out_include(rel, f"quarantined {stamp} — {why}"):
            return False, parked, err
        parked.append(rel)
        reasons[rel] = err
        log(f"quarantined | {rel} | {' '.join(err.split())}")
    ok, err = validate_ahk(str(_master_path()))
    return ok, parked, ("" if ok else err)


def read_master_status() -> dict:
    """logs\\master-status.ini as a flat dict ("" when there is none)."""
    if not _status_ini().exists():
        return {}
    # The lenient IniRead-style reader: a line torn by a read during the
    # master's rewrite costs that line, not the whole file.
    try:
        sections = privacy.read_ini(_status_ini())[0]
    except OSError:
        return {}
    out: dict[str, str] = {}
    for section, items in sections.items():
        for k, v in items.items():
            out[k if section == "master" else f"{section}_{k}"] = v
    return out


def _age_seconds(stamp: str) -> int | None:
    """Seconds since an AutoHotkey YYYYMMDDHH24MISS timestamp."""
    try:
        return int((datetime.now() - datetime.strptime(stamp, "%Y%m%d%H%M%S")).total_seconds())
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Server identity: version, install root, stale code (WP10)
#
# "Two sets of VoiceKit tool names" and "a tool the docs mention is missing"
# both come down to WHICH server a client is talking to: the same install
# registered twice (Claude Code's ~/.claude.json and the Desktop config on
# this machine), a dev checkout and an install both registered, or a server
# process that started before its code changed on disk. The installed copy
# has no .git, so the version comes from a VERSION file the build stamps.
# ---------------------------------------------------------------------------
SERVER_STARTED_AT = datetime.now()
# Every module of the server's own that is imported once and kept: a change to
# any of them on disk needs a reconnect to take effect.
_CODE_FILES = tuple(Path(__file__).resolve().with_name(n) for n in
                    ("voicekit_writer.py", "server.py", "privacy.py", "guides.py"))


def _mtime_ns(p: Path) -> int:
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return 0


# Stamped at import — the server imports this module when it starts.
_CODE_STAMPS = {p: _mtime_ns(p) for p in _CODE_FILES}


def read_version(root: Path | None = None) -> str:
    """The install's version: the first line of <root>\\VERSION ("1.2.0-dev"
    in the repo; the build stamps "+<git hash>.<date>" into the packaged
    copy). A checkout with an unstamped VERSION gets "+<short hash>" from git
    when git answers within a moment; no VERSION at all is "unknown"."""
    root = Path(root or REPO_ROOT)
    try:
        ver = _read_text_any(root / "VERSION").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        ver = ""
    if not ver:
        return "unknown"
    if "+" not in ver and (root / ".git").exists():
        try:
            r = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                               capture_output=True, text=True, timeout=3,
                               stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
            h = (r.stdout or "").strip()
            if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{4,40}", h):
                ver += f"+{h}"
        except (OSError, subprocess.SubprocessError):
            pass
    return ver


VERSION = read_version()


def server_stale_files() -> list[str]:
    """The server's own code files (_CODE_FILES) changed on disk since this
    server process started — four os.stat calls, cheap enough for every
    response."""
    return [p.name for p, t in _CODE_STAMPS.items() if _mtime_ns(p) != t]


STALE_NOTE = ("This VoiceKit MCP server started before its code changed on disk "
              "({files}), so new or changed tools aren't visible yet. Restart the MCP "
              "server / reconnect it (Claude Code: /mcp; Claude Desktop: restart the app).")


# ---------------------------------------------------------------------------
# Path normalization in every response (WP9, phase 1 — always on)
#
# Tool responses used to carry C:\Users\<name>\... everywhere (snippet errors,
# temp files, list_automations' file paths, client configs), and with it the
# Windows user name. The profile and temp prefixes become %USERPROFILE% and
# %TEMP%: lossless for a reader, and expand_user_paths() turns them back into
# the real paths on the way IN, so an agent can pass back what it was shown.
# ---------------------------------------------------------------------------
def _win_path_variant(path: str, long: bool) -> str:
    """The 8.3 short (long=False) or long form of an existing path, "" when
    Windows can't say (or it equals the input)."""
    try:
        import ctypes
        fn = ctypes.windll.kernel32.GetLongPathNameW if long else \
            ctypes.windll.kernel32.GetShortPathNameW
        buf = ctypes.create_unicode_buffer(1024)
        n = fn(path, buf, 1024)
        out = buf.value if 0 < n < 1024 else ""
    except (OSError, AttributeError, ValueError):
        return ""
    return "" if out.lower() == path.lower() else out


_PATH_RULES_CACHE: list = []


def _path_rules() -> list:
    """[(compiled regex, token)], most specific prefix first (the temp dir
    lives inside the profile). Each prefix matches with either slash style,
    as a doubled-backslash (repr/JSON-escaped) spelling, and in its 8.3 form,
    caselessly, and only on a path boundary — C:\\Users\\bob never eats
    C:\\Users\\bobby."""
    if _PATH_RULES_CACHE:
        return _PATH_RULES_CACHE
    pairs: list[tuple[str, str]] = []
    temps = {tempfile.gettempdir(), os.environ.get("TEMP", ""), os.environ.get("TMP", "")}
    profile = os.environ.get("USERPROFILE", "") or str(Path.home())
    for token, bases in (("%TEMP%", temps), ("%USERPROFILE%", {profile})):
        for b in list(bases):
            b = (b or "").rstrip("\\/")
            if len(b) < 4:                   # never a drive root
                continue
            for v in {b, _win_path_variant(b, True), _win_path_variant(b, False)}:
                if v:
                    pairs.append((v.rstrip("\\/"), token))
    seen: set = set()
    rules = []
    for prefix, token in sorted(pairs, key=lambda pt: -len(pt[0])):
        for spelled in (prefix, prefix.replace("\\", "/"), prefix.replace("\\", "\\\\")):
            if spelled.lower() in seen:
                continue
            seen.add(spelled.lower())
            rules.append((re.compile(re.escape(spelled) + r"(?![\w.\-~$])", re.IGNORECASE),
                          token))
    _PATH_RULES_CACHE.extend(rules)
    return rules


def normalize_paths_text(s: str) -> str:
    """One string with the profile/temp prefixes replaced by their tokens."""
    if not s or not isinstance(s, str):
        return s
    for rx, token in _path_rules():
        if rx.search(s):
            s = rx.sub(lambda _m, t=token: t, s)
    return s


def normalize_paths(obj, exempt: tuple = ()):
    """normalize_paths_text over every string in a response — dict values
    AND keys, lists, tuples — recursively. `exempt` names top-level dict keys
    to leave byte-for-byte (authored source a caller may send back)."""
    if isinstance(obj, str):
        return normalize_paths_text(obj)
    if isinstance(obj, dict):
        return {normalize_paths_text(k) if isinstance(k, str) else k:
                (v if k in exempt else normalize_paths(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [normalize_paths(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(normalize_paths(v) for v in obj)
    return obj


# Tool results whose content is authored source that must round-trip exactly
# (a caller reads it, edits it, and hands it back to update_*).
NORMALIZE_EXEMPT = {
    # reveal's answer IS the unmasked text the caller asked for (audited);
    # masking it again would make the tool pointless. It is normalized
    # (%USERPROFILE%) and, in strict mode, ID-masked by reveal itself.
    "reveal": ("text",),
    # A part= read's `code` and `hits` are the file's own text, sent back
    # as old_string (a masked path in them would be refused by _no_tokens).
    "read_macro_source": ("source", "code", "hits"),
    "read_hotkey_module": ("body", "code", "hits"),
    "read_workflow": ("steps",),
    "read_ai_prompt": ("prompt",),
    "read_reference": ("code",),
    # Its undo path: the old prompt, to hand back to update_ai_prompt.
    "update_ai_prompt": ("previous_prompt",),
}

# Tool results whose listed top-level fields each hold exactly ONE path:
# privacy.protect masks such a value to its very end (no prose can follow a
# path there), so a missing name that merely starts like an existing sibling
# ('Smith jr' beside 'Smith') is masked whole, never cut at the sibling.
PATH_FIELDS = {
    "check_path": ("path", "deepest_existing", "missing_path"),
    "ensure_python_env": ("python", "folder"),
}

# Tool results whose (field, path_field) pairs hold a path's LAST segment:
# privacy.protect re-derives the field from the MASKED path field, so the
# segment is exactly as masked as the path that ends in it (a bare segment
# would only get the bare-name pass, which skips 'JD' and '40017788').
SEGMENT_FIELDS = {
    "check_path": (("missing_part", "missing_path"),),
}

# Tool results whose fields name files OUTSIDE any path (a body's status
# line, a dialog's text, a log line, a window title): privacy.protect masks
# what such a field names (its text_fields — see there), and the bare-name
# pass then masks the same name wherever else the reply shows it. Each entry
# is (key_path, kind): key_path is a tuple of dict keys from the top of the
# reply, "*" standing for every item of a list; kind is "status" (every file
# name with an extension), "title" (the document part of a window title; the
# dict's "window_exe" is read too), "uia_root" (a dump line: a Document's
# name, the page title, through the title rule) or "dialog" (the path ends
# at a dialog dict: in strict mode a message the script showed is sent as
# text_chars) or "alert" (a VkAlert record: the same, always a message). A
# new reply field that carries such text adds its key path
# here — and a path that matches nothing masks nothing, silently:
# test_privacy_text_fields_hit_every_reply_shape builds each reply for real.
_DIALOG_FIELDS = (("text",), ("title",), ("default",), ("returned",))


def _dialog_paths(*at: tuple) -> tuple:
    return tuple((p + f, "status") for p in at for f in _DIALOG_FIELDS) + \
        tuple((p, "dialog") for p in at)


def _run_text_paths(*at: tuple) -> tuple:
    """A run's text fields under each prefix in `at` (() = the top): its
    last VkStatus line, its VkAlert records, the script's uncaught error,
    a module step's body errors and the dialogs it showed or sits on."""
    out: tuple = ()
    for p in at:
        out += tuple((p + f, "status") for f in (
            ("uncaught_error", "message"), ("uncaught_error", "extra"),
            ("module_errors", "*", "message"), ("module_errors", "*", "extra"),
            ("status", "text"), ("alerts", "*", "text"), ("alerts", "*", "title")))
        # A VkAlert / VkFinish message is a message box the script showed
        # (on a voice run it is one): strict mode sends it the same way.
        out += ((p + ("alerts", "*"), "alert"),)
        out += _dialog_paths(p + ("dialogs", "*"), p + ("dialog",))
    return out


TEXT_FIELDS = {
    "list_automations": ((("hotkey_modules", "*", "status", "text"), "status"),),
    "read_module_status": ((("status", "text"), "status"),
                           *_dialog_paths(("dialog",), ("dialogs", "*"))),
    "list_running": ((("running", "*", "last_status", "text"), "status"),
                     *_dialog_paths(("running", "*", "dialog"))),
    "run_automation": _run_text_paths(()),
    # A run record (read_job): the same fields as run_automation's reply,
    # and a finished background test run's report. The listing (no id)
    # carries no text: names, states and times only.
    "read_job": _run_text_paths(()),
    # A batch is launched the same way (its loop's status line and alerts).
    "run_workflow_batch": _run_text_paths(()),
    "read_log": ((("lines", "*"), "status"),),
    "inspect_focus": ((("window_title",), "title"),),
    "dump_uia_tree": ((("window_title",), "title"), (("root",), "uia_root")),
}

_PATH_TOKEN_RE = re.compile(r"%(USERPROFILE|TEMP|TMP)%", re.IGNORECASE)


def expand_user_paths(s: str | None) -> str | None:
    """The inverse for tools that ACCEPT a path or a value to act on: the
    privacy tokens a masked response showed (<dir#1c2e>, <file#3a9f>.pdf —
    WP9 phase 2, privacy.py) become the real names, then '%USERPROFILE%\\x'
    becomes the real path. A real path passes unchanged; an unknown or
    one-way (<ssn#..>) token raises."""
    if not s:
        return s
    if "<" in s:
        s = privacy.expand_tokens(s, REPO_ROOT)
    if "%" not in s:
        return s

    def real(m):
        k = m.group(1).upper()
        if k == "USERPROFILE":
            return privacy.profile_dir().rstrip("\\/")
        return privacy.temp_dir().rstrip("\\/")
    return _PATH_TOKEN_RE.sub(real, s)


def _no_tokens(value, what: str) -> None:
    """Authored code, prompts, snippet text and non-path step fields must not
    carry privacy tokens (privacy.refuse_tokens says why and what to do)."""
    if isinstance(value, str) and "<" in value:
        privacy.refuse_tokens(value, what)


def reveal(token: str) -> dict:
    """The real name behind a privacy token (or every token in a masked
    path). Audited in logs\\privacy-audit.log by token, never by value; a
    one-way <ssn#..>/<ein#..> is refused. The answer keeps %USERPROFILE% /
    %TEMP% (phase 1 is always on) and, in strict mode, ID-masks what it
    returns."""
    r = privacy.reveal(token, REPO_ROOT)
    text = privacy.mask_ids_text(normalize_paths_text(r["text"]), REPO_ROOT)
    return {"text": text, "tokens": r["tokens"],
            "note": "Revealed locally and logged (token only) in logs\\privacy-audit.log. "
                    "Pass tokens back as-is where a tool takes a path or value — reveal is "
                    "only for when you must read the name itself."}


CHECK_PATH_COUNT_CAP = 10000


def _missing_hint(given) -> str:
    """The tail every 'nothing at that path' error carries: whether the
    path's privacy tokens expanded (they did — an unknown token raises
    before any existence check, naming itself), and where to look next. The
    case it separates, from the field: a masked path fed back said 'doesn't
    exist', and the agent couldn't tell a token that didn't expand from a
    file that had really been moved."""
    if privacy.find_tokens(given if isinstance(given, str) else ""):
        return (" Its privacy tokens all expanded (this PC issued them), so the path is "
                "spelled right — but nothing is there now (moved, renamed or deleted?). "
                "check_path(path) shows the deepest part that still exists and the first "
                "part that doesn't.")
    return (" check_path(path) shows the deepest part that still exists and the first part "
            "that doesn't.")


def check_path(path: str) -> dict:
    """Does a (possibly masked) path exist — without revealing a name? The
    path may carry %USERPROFILE% / %TEMP% and privacy tokens, quoted or not.
    Every name in the answer is a real path or name that server._guard masks
    on the way out, like any response.

    tokens_resolved / unknown_tokens tell 'a token here isn't one this PC
    issued' (nothing past it can be checked: kind 'unresolved', exists None)
    from 'it expanded, but nothing is there' (kind 'missing'). For a missing
    path, deepest_existing is its longest existing ancestor and missing_part
    the first segment below it (missing_path = the two joined). On the way
    out missing_part is re-derived from the MASKED missing_path
    (SEGMENT_FIELDS), so it is exactly as masked as the path — a bare
    segment would only get the bare-name pass, which skips 'JD' and
    '40017788'."""
    if not isinstance(path, str) or not path.strip():
        raise VoiceKitError("Pass the path to check, e.g. "
                            "'%USERPROFILE%\\Documents\\<dir#1c2e>\\<file#3a9f>.pdf'.")
    raw = path.strip()
    while len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    if any(ch in raw for ch in "\r\n\0"):
        raise VoiceKitError("A path can't contain a line break.")
    if len(raw) > privacy.REVEAL_MAX_CHARS:
        raise VoiceKitError(f"That's {len(raw)} characters — check_path takes one path "
                            f"(up to {privacy.REVEAL_MAX_CHARS}).")
    toks = list(dict.fromkeys(privacy.find_tokens(raw)))
    unknown, one_way = [], []
    for t in toks:
        try:
            privacy.expand_tokens(t, REPO_ROOT)
        except privacy.PrivacyError:
            (one_way if t.startswith(("<ssn#", "<ein#")) else unknown).append(t)
    out: dict = {"tokens_resolved": not (unknown or one_way),
                 "unknown_tokens": unknown + one_way}
    if unknown or one_way:
        bad = (unknown + one_way)[0]
        cut = raw.index(bad)
        # What comes before the first bad token can still be checked: is
        # the folder it sits in there at all?
        head = raw[:cut]
        head = head[:max(head.rfind("\\"), head.rfind("/"))] if ("\\" in head or "/" in head) \
            else ""
        deepest = None
        if head:
            try:
                hp = Path(expand_user_paths(head))
                if hp.is_absolute():
                    deepest = _deepest_existing(hp)[0]
            except (privacy.PrivacyError, OSError, ValueError):
                deepest = None
        notes = []
        if unknown:
            notes.append(f"{', '.join(unknown)}: not a token this PC issued (not in its token "
                         f"map, or retired after the map was trimmed / the key was changed), "
                         f"so the path can't be expanded — this is NOT the same as the file "
                         f"being gone. Re-read the listing or response that showed the path "
                         f"and pass its tokens exactly.")
        if one_way:
            notes.append(f"{', '.join(one_way)}: a one-way ID mask (strict mode) — never "
                         f"part of a path.")
        out.update({"exists": None, "kind": "unresolved", "note": " ".join(notes)})
        if deepest:
            out["deepest_existing"] = deepest
        return out
    real = expand_user_paths(raw)
    p = Path(real)
    if not p.is_absolute():
        raise VoiceKitError(f"'{path}' isn't a full path — give one starting with a drive, "
                            f"\\\\server\\share, %USERPROFILE% or %TEMP%.")
    out["path"] = str(p)
    try:
        st = p.stat()
    except OSError:
        st = None
    if st is not None and p.is_dir():
        n, more = 0, False
        try:
            with os.scandir(p) as it:
                for _e in it:
                    if n >= CHECK_PATH_COUNT_CAP:
                        more = True
                        break
                    n += 1
        except OSError as e:
            out.update({"exists": True, "kind": "dir", "items": None,
                        "note": f"The folder exists but couldn't be listed "
                                f"({type(e).__name__})."})
            return out
        out.update({"exists": True, "kind": "dir", "items": n})
        if more:
            out["items_more"] = True
            out["note"] = f"More than {CHECK_PATH_COUNT_CAP} items — counting stopped there."
        return out
    if st is not None:
        out.update({"exists": True, "kind": "file", "size": st.st_size,
                    "modified": datetime.fromtimestamp(st.st_mtime).strftime(
                        "%Y-%m-%d %H:%M:%S")})
        return out
    deepest, first_missing = _deepest_existing(p)
    out.update({"exists": False, "kind": "missing"})
    if deepest:
        out["deepest_existing"] = deepest
    if first_missing:
        out["missing_path"] = first_missing
        out["missing_part"] = os.path.basename(first_missing)
    out["note"] = (("Every token expanded — this PC issued them — so the path is spelled "
                    "right, but nothing is there now (moved, renamed or deleted?). "
                    if toks else "Nothing is at that path. ")
                   + ("deepest_existing is the longest part that still exists; missing_part "
                      "is the first part that doesn't." if deepest else
                      "Not even its drive or share was found."))
    return out


def _deepest_existing(p: Path) -> tuple:
    """(longest existing ancestor of p, the first missing path below it) as
    strings — (None, None) when not even the root exists."""
    cur = Path(os.path.normpath(str(p)))
    child = None
    while True:
        try:
            if cur.exists():
                return (str(cur), str(child) if child else None)
        except OSError:
            pass
        parent = cur.parent
        if parent == cur:
            return (None, None)
        child, cur = cur, parent


# ---------------------------------------------------------------------------
# server_info: which server is this, and which others are out there
# ---------------------------------------------------------------------------
def _python_processes() -> list:
    """Every running python process: [{pid, ppid, cmd, started}] — a filter
    over _cim_processes, like _ahk_processes. `started` is
    yyyy-MM-dd HH:mm:ss here (server_info shows it as is)."""
    return [{"pid": r["pid"], "ppid": r["ppid"], "cmd": r["cmd"],
             "started": _stamp_text(r["started"])}
            for r in _cim_processes("Name like 'python%'")]


def _stamp_text(stamp: str) -> str:
    """yyyyMMddHHmmss -> 'yyyy-MM-dd HH:mm:ss' ('' stays '')."""
    s = str(stamp or "")
    if len(s) < 14 or not s[:14].isdigit():
        return s
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:{s[12:14]}"


def _mcp_server_processes(rows: list | None = None) -> list:
    """Python processes running a VoiceKit-style server.py, one entry per
    SERVER: a venv's python.exe is a launcher that starts the real
    interpreter as its child with the same command line, so a child whose
    parent is also listed folds into the parent's entry."""
    rows = _python_processes() if rows is None else rows

    def script_of(cmd: str) -> str:
        m = re.search(r'(?i)"([^"]*server\.py)"|(\S*server\.py)\b', cmd)
        return (m.group(1) or m.group(2)) if m else ""

    def voicekit_server(cmd: str) -> bool:
        sp = script_of(cmd)
        if not sp:
            return False
        try:     # a VoiceKit server.py sits beside voicekit_writer.py
            if (Path(sp).parent / "voicekit_writer.py").exists():
                return True
        except (OSError, ValueError):
            pass
        return "voicekit" in cmd.lower()
    hits = [r for r in rows if voicekit_server(r["cmd"])]
    pids = {r["pid"] for r in hits}
    me = {os.getpid(), os.getppid()}
    out = []
    for r in hits:
        if r["ppid"] in pids:
            continue                          # the venv launcher's child: folded
        kids = [k["pid"] for k in hits if k["ppid"] == r["pid"]]
        group = {r["pid"], *kids}
        client, alive = _server_client(r["pid"], r["ppid"])
        out.append({"pids": sorted(group), "this_server": bool(group & me),
                    "started": r["started"], "command": r["cmd"],
                    "script": script_of(r["cmd"]),
                    "client": client, "client_alive": alive})
    return out


def _server_client(pid: int, ppid: int) -> tuple[str, bool]:
    """(image name of the process that started a server — Claude.exe,
    claude.exe, node.exe, ... — or "" when it is gone; whether it is still
    running). A parent created AFTER the server is a reused pid, so not its
    client: the server is then orphaned."""
    img = _pid_image(ppid) if ppid else None
    if img is None:
        return "", False
    p_created, c_created = _process_created(ppid), _process_created(pid)
    if p_created and c_created and p_created > c_created:
        return "", False
    return os.path.basename(img) if img else "?", True


def _client_config_files() -> list[tuple[str, Path]]:
    """The client configs that can register an MCP server on this machine."""
    home = Path(os.environ.get("USERPROFILE", "") or Path.home())
    appdata = Path(os.environ.get("APPDATA", "") or home / "AppData" / "Roaming")
    return [("Claude Code (user)", home / ".claude.json"),
            ("Claude Desktop", appdata / "Claude" / "claude_desktop_config.json"),
            ("Claude Code (project)", REPO_ROOT / ".mcp.json")]


def _registrations_in(client: str, path: Path) -> list:
    """VoiceKit-looking MCP server entries in one client config. Only the
    command and its arguments are reported — never `env`, which can hold
    secrets."""
    try:
        data = json.loads(_read_text_any(path))
    except (OSError, ValueError):
        return []
    blocks = [("", data.get("mcpServers"))] if isinstance(data, dict) else []
    if isinstance(data, dict) and isinstance(data.get("projects"), dict):
        blocks += [(proj, v.get("mcpServers")) for proj, v in data["projects"].items()
                   if isinstance(v, dict)]
    out = []
    for scope, servers in blocks:
        if not isinstance(servers, dict):
            continue
        for key, spec in servers.items():
            if not isinstance(spec, dict):
                continue
            args = [str(a) for a in spec.get("args") or [] if isinstance(a, (str, int, float))]
            cmd = str(spec.get("command") or "")
            blob = " ".join([key, cmd, *args]).lower()
            if "voicekit" not in blob:
                continue
            script = next((a for a in args if a.lower().endswith("server.py")), "")
            try:
                ours = bool(script) and (Path(script).resolve() ==
                                         (REPO_ROOT / "mcp" / "server.py").resolve())
            except OSError:
                ours = False
            entry = {"client": client, "config": str(path), "name": key,
                     "command": cmd, "args": args, "this_install": ours}
            if scope:
                entry["project"] = scope
            out.append(entry)
    return out


TOOL_PREFIX_NOTE = (
    "Tool-name prefixes (mcp__voicekit__, mcp__remote-devices__voicekit__) come from the "
    "client or a bridge and can change on a reconnect, but the names after them are "
    "stable — if a tool vanished, re-list the tools and retry.")


def _client_app(label: str) -> str:
    """'Claude Code' / 'Claude Desktop' for a config label or an MCP clientInfo
    name (Claude Code says 'claude-code', Claude Desktop 'claude-ai'); "" for
    anything else (a bridge, another client)."""
    low = (label or "").lower()
    if "claude code" in low or "claude-code" in low:
        return "Claude Code"
    if "claude desktop" in low or "claude-ai" in low:
        return "Claude Desktop"
    return ""


def _same_path(a: str, b) -> bool:
    try:
        return os.path.normcase(os.path.normpath(str(a))) == \
            os.path.normcase(os.path.normpath(str(b)))
    except (TypeError, ValueError):
        return False


def _same_client_duplicates(regs: list) -> list:
    """The registrations that give ONE client two copies of every tool — the
    real problem behind "two sets of VoiceKit tools" (entries in different
    clients are normal: each client sees its own one set).

    Claude Desktop: every entry in its config loads. Claude Code: user-scope
    entries load in every project, a `projects[P]` entry only in P, the
    repo's .mcp.json only in this repo — and a same-named entry at a narrower
    scope REPLACES the wider one rather than adding to it, so names are
    counted caselessly per place. One dict per place that loads more than one:
    {client, where, names}."""
    out = []
    desk = sorted({r["name"] for r in regs if _client_app(r["client"]) == "Claude Desktop"},
                  key=str.lower)
    if len(desk) > 1:
        out.append({"client": "Claude Desktop", "where": "every chat", "names": desk})
    code = [r for r in regs if _client_app(r["client"]) == "Claude Code"]
    user = {r["name"].lower(): r["name"] for r in code
            if r["client"] == "Claude Code (user)" and "project" not in r}
    if len(user) > 1:
        out.append({"client": "Claude Code", "where": "every project",
                    "names": sorted(user.values(), key=str.lower)})
    places: dict = {}
    for r in code:
        if "project" in r:
            places.setdefault(r["project"], []).append(r["name"])
        elif r["client"] == "Claude Code (project)":
            places.setdefault(str(REPO_ROOT), []).append(r["name"])
    merged: dict = {}
    for place, names in places.items():
        key = next((k for k in merged if _same_path(k, place)), place)
        merged.setdefault(key, []).extend(names)
    for place, names in merged.items():
        here = dict(user)
        here.update({n.lower(): n for n in names})
        if len(here) > 1 and set(here) != set(user):
            out.append({"client": "Claude Code", "where": f"project {place}",
                        "names": sorted(here.values(), key=str.lower)})
    return out


def server_info(connected_client: dict | None = None) -> dict:
    """Which VoiceKit MCP server this is and what else is registered/running
    — the answer to "why do I see two sets of VoiceKit tools?". Read-only;
    paths come back normalized (%USERPROFILE%, %TEMP%).

    connected_client is the MCP clientInfo ({name, version}) of the session
    asking — server.py reads it from the FastMCP context; None when called
    outside a request (this module never imports fastmcp)."""
    import sys
    servers = _mcp_server_processes()
    regs = [e for client, p in _client_config_files() if p.exists()
            for e in _registrations_in(client, p)]
    dups = _same_client_duplicates(regs)
    # Each fact once: version, install_root and server_stale are here (so
    # they arrive even when the health block can't be built, and the server
    # leaves them out of this reply's 'voicekit' block); the install problems
    # and the stale-code note ride in that block. A running server's 'script'
    # and 'python' (the interpreter it runs under) stand for its command
    # line; same_client_duplicates only when there is one;
    # tool_name_prefixes (the session instructions say it too) only for a
    # client that may reach VoiceKit through a bridge.
    try:
        stale = bool(server_stale_files())
    except Exception:          # noqa: BLE001 — a courtesy flag, never a failure
        stale = False

    def interpreter(cmd: str) -> str:
        m = re.match(r'\s*(?:"([^"]+)"|(\S+))', cmd or "")
        return (m.group(1) or m.group(2)) if m else ""
    out = {
        "version": VERSION,
        "install_root": str(REPO_ROOT),
        "server_stale": stale,
        "python": sys.executable,
        "ahk": AHK_EXE,
        "server_pid": os.getpid(),
        "server_started": SERVER_STARTED_AT.strftime("%Y-%m-%d %H:%M:%S"),
        "connected_client": dict(connected_client) if connected_client else None,
        "running_servers": [{**{k: v for k, v in s.items() if k != "command"},
                             "python": interpreter(s.get("command", ""))} for s in servers],
        "registrations": regs,
        "ahk_found": os.path.isfile(AHK_EXE),
    }
    if dups:
        out["same_client_duplicates"] = dups
    # Hotkey modules VoiceKit doesn't load (the same check list_automations
    # makes per module): the usual answer to "my hotkey stopped working"
    # while the master itself is healthy.
    unwired = unwired_modules_problem()
    if unwired:
        out["problems"] = [unwired]
    notes = []
    others = [s for s in servers if not s["this_server"]]
    live = [s for s in others if s.get("client_alive")]
    orphans = [s for s in others if not s.get("client_alive")]
    if live:
        apps = ", ".join(sorted({s.get("client") or "?" for s in live}, key=str.lower))
        notes.append(f"{len(live)} other server.py process(es) belong to a running client "
                     f"({apps}) — normal: each client, and sometimes one client from a single "
                     f"entry, starts its own copy. They act on the same files; a set of tools "
                     f"that looks out of date belongs to an older process — reconnect it.")
    if orphans:
        pids = ", ".join(str(p) for s in orphans for p in s["pids"])
        notes.append(f"{len(orphans)} other server.py process(es) have no client any more "
                     f"(orphaned, pids {pids}) — safe to end in Task Manager.")
    if dups:
        where = "; ".join(f"{d['client']} ({d['where']}): " + " + ".join(
            f"'{n}'" for n in d["names"]) for d in dups)
        notes.append(f"VoiceKit is registered {len(regs)} times in this machine's client "
                     f"configs (see 'registrations'). The real problem is within ONE "
                     f"client, which then shows two sets of every tool — {where}. Keep "
                     f"one entry per client (see 'same_client_duplicates'). Entries in "
                     f"different clients (Claude Code vs Claude Desktop) are normal.")
    elif len(regs) > 1:
        apps = sorted({_client_app(r["client"]) or r["client"] for r in regs})
        notes.append(f"VoiceKit is registered {len(regs)} times in this machine's client "
                     f"configs (see 'registrations'), but never twice in the same client "
                     f"({', '.join(apps)}) — that is normal: each client sees one set of "
                     f"tools.")
    if not any(r["this_install"] for r in regs) and regs:
        notes.append("None of the registrations point at this install's server.py — this "
                     "server was started some other way (or from another copy).")
    if connected_client:
        cname = str(connected_client.get("name") or "")
        app = _client_app(cname)
        mine = [d for d in dups if d["client"] == app] if app else []
        if mine:
            notes.append(f"This session's client ('{cname}') is {app} — the client with "
                         f"the duplicate registration.")
        elif not app:
            notes.append(f"This session's client ('{cname or 'unnamed'}') isn't one whose "
                         f"config this tool reads (Claude Code, Claude Desktop) — it may "
                         f"reach VoiceKit through a bridge or a remote device link, whose "
                         f"registrations aren't listed here. Its tool-name prefix is its own "
                         f"(see 'tool_name_prefixes'). A bridge may also drop the session "
                         f"instructions: read_reference('instructions') returns them.")
            out["tool_name_prefixes"] = TOOL_PREFIX_NOTE
    if not notes:
        notes.append("One VoiceKit server, registered once — nothing to untangle.")
    out["note"] = " ".join(notes)
    return normalize_paths(out)


def server_instructions() -> str:
    """The FastMCP `instructions` block, generated at server start from the
    libraries the code a caller writes actually gets — so the list of taken
    names can't drift from lib\\ (test_instructions_names_exist checks every
    name it lists)."""
    return _instructions_text(*_taken_names())


# Prefix families named as a whole instead of name by name.
NAME_FAMILIES = ("Uia", "UIA_", "Browser", "Body", "Hotkey", "Bridge", "Master", "Wf")


def _snippet_scope_defs() -> dict:
    """What run_ahk_snippet code sees: _Common + Browser's chain +
    ExplorerSel + Out."""
    out: dict = {"out": [("Out", "function", Path("<snippet prelude>"), 0)]}
    # The prelude's own helpers (_SnipErrText, _SnipFmt, _SnipUncaught):
    # taken too, though no listing shows a _private name.
    for m in re.finditer(r"(?m)^(_Snip\w+)\(", _SNIPPET_PRELUDE):
        out.setdefault(m.group(1).lower(), [(m.group(1), "function", Path("<snippet prelude>"), 0)])
    for lib in ("_Common.ahk", "Browser.ahk", "ExplorerSel.ahk"):
        for lk, hits in ahk_defs_in_chain(REPO_ROOT / "lib" / lib).items():
            out.setdefault(lk, hits)
    return out


def _taken_names(cap: int = 22) -> tuple[list[str], list[str]]:
    """(individual names, family labels like 'Uia*'): the pre-included
    names a caller is likeliest to pick as a variable — the shortest ones
    outside a prefix family — plus the families (fixed ones, and any first
    word shared by three or more definitions)."""
    defs = _snippet_scope_defs()
    names = sorted({hits[0][0] for hits in defs.values()
                    if not hits[0][0].startswith("_")}, key=str.lower)

    def first_word(n: str) -> str:
        m = re.match(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z0-9]+|[A-Z]+_?", n)
        return m.group(0) if m else n
    fams = list(NAME_FAMILIES)
    counts: dict = {}
    for n in names:
        w = first_word(n)
        if w != n:
            counts[w] = counts.get(w, 0) + 1
    fams += sorted(w for w, c in counts.items() if c >= 3 and w not in fams)

    def in_family(n: str) -> bool:
        return any(n.startswith(f) and n != f for f in fams)
    solo = sorted((n for n in names if not in_family(n)), key=lambda n: (len(n), n.lower()))
    if "Out" in solo:
        solo.remove("Out")
        solo.insert(0, "Out")
    return solo[:cap], [f + "*" for f in fams]


def _instructions_text(solo: list[str], families: list[str]) -> str:
    # Every session pays for this text, so it holds only what any call may
    # need; the depth is in the guides read_reference serves (mcp\\guides.py).
    return "\n".join([
        "VoiceKit builds and runs AutoHotkey v2 automations (v1 syntax does not load).",
        "",
        "Code: run_ahk_snippet gets lib\\_Common.ahk, lib\\Browser.ahk (+UIA.ahk, Clip.ahk), "
        "lib\\ExplorerSel.ahk and Out(value); module bodies and ahk_body macros #Include "
        "lib\\_Common.ahk. Signatures: read_reference('uia'), ('browser'), ('common'); "
        "find='UiaClick' for part of one.",
        "Top-level names are taken (functions and variables share ONE case-insensitive "
        "namespace: `log := 1` fails to load; locals in a function are fine):",
        "AutoHotkey built-ins: " + ", ".join(COMMON_BUILTIN_CLASHES) + " (and every other "
        "built-in function and class).",
        "VoiceKit functions: " + ", ".join(solo) + ".",
        "VoiceKit prefix families (every name starting with): " + ", ".join(families) + ".",
        "Quotes: escape \" inside \"...\" as `\" (v1's \"\" does not load), or use single quotes.",
        "",
        "Change, don't recreate: read first (read_macro_source, read_hotkey_module, "
        "read_workflow, read_ai_prompt), then edit_macro / edit_hotkey_module (splices) or "
        "update_macro / update_hotkey_module / update_ai_prompt; create_workflow replaces in "
        "place. Never delete-and-recreate: a hotkey's Voice Access pairing is made by hand.",
        "",
        "Paths: the profile shows as %USERPROFILE%, temp as %TEMP%, names under the profile "
        "as tokens (<dir#1c2e>, <file#3a9f>.pdf). Pass them back exactly as shown wherever a "
        "tool takes a path or value (in run_ahk_snippet only inside quoted strings), never "
        "in saved code or steps. check_path, reveal, unmask=[...]: read_reference('privacy').",
        "",
        "Programs: run_process(exe, args), no shell. No call waits over "
        f"{max_wait_s()} s; a timeout or cancel ends its tree; longer: background=True, then "
        "read_job. list_processes tags VoiceKit's own python.exe.",
        "Testing without touching the user's work: run_automation(test=True) (dialogs "
        "logged, VkResult(v) returns data) or dry_run=True (input logged, not sent), on a "
        "fixture under %TEMP%, never a client file: read_reference('testing').",
        "",
        "Guides, read_reference(name) before the first such call: workflow-steps "
        "(create_workflow), testing, batch, modules, privacy, processes.",
        "",
        "Tool-name prefixes come from your client and can change on a reconnect: re-list "
        "tools and retry. Tools twice, or one missing? Call server_info.",
    ])


def health() -> dict:
    """Whether the always-on layer is actually up, and what is turned off.

    Attached to every MCP tool response: a module can take the master down (or
    be parked for taking it down), and until this existed nothing said so — the
    hotkeys just quietly stopped working."""
    global _LAST_RELOAD_ERROR
    running = _health_running()
    mods = index_modules()
    st = read_master_status()
    # The flag file alone: the ini's safe_mode is only stamped at master
    # start, so deleting the flag (the documented way out) used to leave
    # safe mode reported until the next restart.
    safe_mode = _safe_mode_flag().exists()
    # A refused reload stops being news once a master has started since —
    # the user fixed it and reloaded by hand (Ctrl+Alt+Shift+R / launcher).
    if _LAST_RELOAD_ERROR and st.get("started", "") > _LAST_RELOAD_ERROR_AT:
        _LAST_RELOAD_ERROR = ""

    stale = server_stale_files()
    out: dict = {
        "master_running": running,
        "modules_loaded": len(mods["active"]),
        "version": VERSION,
        "install_root": str(REPO_ROOT),
        "server_stale": bool(stale),
    }
    if _master_restarting():
        out["master_restarting"] = True     # mid-reload: hotkeys come back in a moment
    if mods["quarantined"]:
        out["quarantined"] = mods["quarantined"]
    if safe_mode:
        out["safe_mode"] = True
    if st:
        if st.get("pid"):
            out["pid"] = st["pid"]
        age = _age_seconds(st.get("heartbeat", ""))
        if age is not None:
            out["heartbeat_age_s"] = age
        # last_error is never cleared by the master, so only report one this
        # master generation hit (last_error_at >= started), with its age —
        # a months-old error attached to every response read as current.
        err_at = st.get("last_error_at", "")
        if st.get("last_error") and err_at and err_at >= st.get("started", ""):
            out["last_error"] = st["last_error"]
            err_age = _age_seconds(err_at)
            if err_age is not None:
                out["last_error_age_s"] = err_age

    notes = []
    if running is None:
        notes.append("Couldn't tell whether VoiceKit is running: its status file didn't say and "
                     "the process check didn't answer.")
    elif not running:
        notes.append("VoiceKit isn't running, so no hotkey or snippet works. "
                     "Start it with VoiceKitLauncher.ahk.")
    if safe_mode:
        notes.append("Safe mode: VoiceKit kept crashing, so every hotkey module was "
                     "turned off. Re-enable them one at a time in hotkeys\\_index.ahk.")
    elif mods["quarantined"]:
        notes.append(f"{len(mods['quarantined'])} module(s) turned off because they "
                     f"wouldn't load: {', '.join(mods['quarantined'])}. Fix the file, "
                     f"then uncomment its line in hotkeys\\_index.ahk.")
    if _LAST_RELOAD_ERROR:
        notes.append("The last reload was refused (the running copy was left alone): "
                     + _LAST_RELOAD_ERROR)
    if stale:
        notes.append(STALE_NOTE.format(files=", ".join(stale)))
    problems = install_problems() + [p for p in STARTUP_PROBLEMS if p]
    if problems:
        out["problems"] = problems
        notes.extend(problems)
    if notes:
        out["note"] = " ".join(notes)
    return out


# Plain sentences about trouble found while the server started (server.py
# appends to this, e.g. when the session instructions couldn't be built).
# health() adds every one to its 'note'; server_info lists them.
STARTUP_PROBLEMS: list = []


def _ahk_missing_note() -> str:
    # The path comes LAST: privacy masking turns a missing name under the
    # profile into a token that runs on to the next '.word' in the sentence,
    # so any words after the path would be swallowed.
    return (f"AutoHotkey v2 wasn't found — install it from autohotkey.com or set VOICEKIT_AHK; "
            f"nothing can be created or run until then. Looked for: {AHK_EXE}")


def install_problems() -> list[str]:
    """What is wrong with the install itself, as plain sentences ([] when
    nothing is): no AutoHotkey at AHK_EXE, or REPO_ROOT that isn't a
    VoiceKit folder. Two stat calls — cheap enough for every reply."""
    out = []
    if not os.path.isfile(AHK_EXE):
        out.append(_ahk_missing_note())
    if not (REPO_ROOT / "lib" / "_Common.ahk").is_file():
        # The path last, for the reason _ahk_missing_note gives.
        out.append(f"This server's folder isn't a VoiceKit folder (it has no lib\\_Common.ahk) — "
                   f"set VOICEKIT_ROOT to the VoiceKit folder, or run Setup-MCP.bat from the "
                   f"VoiceKit you use. The folder: {REPO_ROOT}")
    return out


def _launch_master(target: Path):
    """Start the master (a separate function so tests can stub the launch).
    Returns the Popen."""
    return subprocess.Popen([AHK_EXE, str(target)])


# How long a reload waits for the previous reload's launcher to finish. A
# launcher normally lives about a second (one /validate of VoiceKit.ahk, then
# it starts the master and exits); the bound covers a slow load check and
# its retry at twice the timeout.
LAUNCHER_WAIT_S = 30


def _wait_for_last_launcher() -> None:
    """Block until the launcher the previous reload started has exited.

    A rolled-back clash reloads twice within a fraction of a second, and the
    second launch used to land while the first launcher was still running
    its preflight: two preflights editing hotkeys\\_index.ahk at once, and —
    because the launcher had no #SingleInstance directive (v2's default is
    Prompt) — the second one sitting on an "already running, replace it?"
    modal on the user's desktop, with the reload the rollback depended on
    held up behind it. The launcher now says #SingleInstance Off too; this
    wait is what keeps the two preflights apart."""
    global _LAST_LAUNCH
    proc, _LAST_LAUNCH = _LAST_LAUNCH, None
    wait = getattr(proc, "wait", None)
    if wait is None:
        return
    try:
        wait(timeout=LAUNCHER_WAIT_S)
    except subprocess.TimeoutExpired:
        # Left running, not killed: a launcher that slow may be showing the
        # user its "VoiceKit couldn't start" message, and killing it would
        # take that away. #SingleInstance Off means the next one won't prompt.
        pass


@_serialized
def reload_voicekit() -> str:
    """Reload the master (so a new snippet/hotkey goes live) by launching it
    again — #SingleInstance Force replaces the running instance. Only acts if
    VoiceKit is already running, to avoid unexpectedly starting the tray app.

    Load-checks FIRST and parks whatever won't compile: reloading into a config
    that doesn't build kills every hotkey and snippet at once, and the master
    stays dead until someone restarts it by hand. What got parked lands in
    _LAST_PARKED.

    Returns 'reloaded', 'not_running' (nothing to reload — the change goes
    live when VoiceKit starts) or 'refused' (running, but the files as they
    stand won't load, so the running copy was left alone)."""
    global _LAST_RELOAD_ERROR, _LAST_RELOAD_ERROR_AT, _LAST_LAUNCH
    _LAST_PARKED.clear()
    # Before even asking whether the master is up: mid-handover the answer
    # can be wrong, and our preflight must not edit _index.ahk while the
    # previous launcher's preflight may still be editing it.
    _wait_for_last_launcher()
    # None (can't tell: the status file is ambiguous and the process scan
    # failed) reloads: skipping would leave a running master on the old code
    # while the reply says the change waits for a start, and the launcher
    # load-checks first either way. A master that quit on purpose says so in
    # its status file (clean_exit), so this never starts one the user closed.
    if voicekit_running() is False:
        return "not_running"
    reasons: dict = {}
    ok, _parked, err = master_preflight(reasons)
    _LAST_PARKED.update({k.lower(): v for k, v in reasons.items()})
    if not ok:
        _LAST_RELOAD_ERROR = " ".join(err.split())[:400]
        _LAST_RELOAD_ERROR_AT = datetime.now().strftime("%Y%m%d%H%M%S")
        return "refused"
    _LAST_RELOAD_ERROR = ""
    _stamp_reload_at()
    if _launcher_path().exists():
        _LAST_LAUNCH = _launch_master(_launcher_path())
    else:
        # The master itself never exits, so there's nothing to wait for next
        # time; its #SingleInstance Force handles a second start.
        _launch_master(_master_path())
    return "reloaded"


def _stamp_reload_at(now: datetime | None = None) -> bool:
    """[Master] reload_at = yyyyMMddHHmmss in logs\\master-status.ini, just
    before a reload launches — what lib\\_Common.ahk ReloadMasterNotify
    writes, so the watchdog's restart line can say a reload was started (it
    reads the key). Only when the file exists (the master made it). Written
    IN PLACE with kernel32 WritePrivateProfileStringW — what IniWrite calls,
    so the file stays UTF-16LE with its BOM and a key the master or the
    watchdog IniWrites the same instant is never lost (a read-edit-replace
    of the whole file could drop it: review 2026-12-23). A UTF-8 file is
    left alone: that call can't edit one in place (it appends a second
    section — the IniWrite trap in CLAUDE.md). The stamp is a courtesy and
    never stops a reload. True when written."""
    p = _status_ini()
    stamp = (now or datetime.now()).strftime("%Y%m%d%H%M%S")
    try:
        if not p.is_file():
            return False
        with open(p, "rb") as f:
            if f.read(3) == b"\xef\xbb\xbf":
                return False
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.WritePrivateProfileStringW.restype = wintypes.BOOL
        k.WritePrivateProfileStringW.argtypes = (wintypes.LPCWSTR,) * 4
        return bool(k.WritePrivateProfileStringW("Master", "reload_at", stamp, str(p)))
    except (OSError, AttributeError):
        return False


def _reload_status() -> str:
    """Reload now and name the outcome. Tolerates a stubbed reload_voicekit
    that returns a bool (True = reloaded; False = refused when a refusal was
    recorded, else not running)."""
    _LAST_PARKED.clear()        # never judge this reload by an earlier one's parking
    st = reload_voicekit()
    if st is True:
        return "reloaded"
    if st is False or st is None:
        return "refused" if _LAST_RELOAD_ERROR else "not_running"
    return st


def _reload_note(status: str, subject: str) -> str:
    """The one wording for "did the reload happen", for every tool that
    reloads. `subject` is what goes live, e.g. "the hotkey"."""
    if status == "reloaded":
        return f"VoiceKit was reloaded, so {subject} is live now."
    if status == "not_running":
        return (f"VoiceKit isn't running, so nothing was reloaded — {subject} goes live "
                f"as soon as it starts (VoiceKitLauncher.ahk).")
    return (f"VoiceKit is running, but the reload was refused because the files as they "
            f"stand won't load — see 'voicekit' in this response. {subject[:1].upper()}"
            f"{subject[1:]} goes live on the next successful reload.")


def _reload_outcome(subject: str) -> dict:
    """Reload and describe it: {'reloaded': bool, 'reload_status', 'reload_note'}."""
    st = _reload_status()
    return {"reloaded": st == "reloaded", "reload_status": st,
            "reload_note": _reload_note(st, subject)}


def _parked_reason(rel: str) -> str | None:
    """The load error, if the last reload parked `rel` (else None)."""
    return _LAST_PARKED.get(rel.lower())


_CLASH_HINT = ("Rename the clashing name (or use isolate=True, which runs the code in "
               "its own process) and try again.")


def _clash_error(rel: str, reason: str, what: str, hint: str = _CLASH_HINT) -> VoiceKitError:
    return VoiceKitError(
        f"{rel} loads on its own, but VoiceKit wouldn't load with it — something in "
        f"it clashes with code already loaded into the resident VoiceKit (a function, "
        f"variable, hotkey or hotstring another file also defines: lib\\_Common.ahk, "
        f"lib\\Theme.ahk, VoiceKit.ahk or another module). The reload turned it off, so "
        f"{what}. {hint} The load error:\n{_explain_ahk_error(reason)}")


def _ensure_voice_dir() -> None:
    VOICE_MACROS.mkdir(parents=True, exist_ok=True)


def _require_name(name: str) -> tuple[str, str]:
    phrase = clean_phrase(name)
    base = to_base(phrase)
    if not base or is_reserved(base):
        raise VoiceKitError(
            f"'{name}' isn't a usable name (empty after cleanup, or a reserved "
            f"Windows device name). Pick another.")
    return phrase, base


def _prefix_rest(n: str, word: str) -> str:
    """What follows a leading `word` + space in `n` (any case), or "" when
    `n` doesn't start that way or nothing follows."""
    w = len(word) + 1
    if n[:w].lower() == word + " " and n[w:].strip():
        return n[w:].strip()
    return ""


def _registered_module_stems() -> list[str]:
    """Stems of the modules hotkeys\\_index.ahk (live or parked) and
    bridge-map.txt register, whether or not their file is still there. A
    companion (Foo.hotkey) or a nested path is never one."""
    stems = [re.sub(r"(?i)^hotkeys\\|\.ahk$", "", rel)
             for mods in index_modules().values() for rel in mods]
    stems += [re.sub(r"(?i)^hotkeys\\|\.ahk$", "", e["file"])
              for e in get_bridge_map()["entries"]]
    return [s for s in stems if s and "." not in s and "\\" not in s
            and not s.startswith("_")]


def _module_registered(base: str) -> bool:
    """Whether a module `base` still has a line in hotkeys\\_index.ahk or
    bridge-map.txt (its file may be gone)."""
    low = (base or "").lower()
    return bool(low) and any(s.lower() == low for s in _registered_module_stems())


def _exists_as_anything(name: str) -> bool:
    """Whether `name`, exactly as given (no prefix handling), is ANY
    automation: a macro of any kind, a workflow steps file, an AI prompt, a
    hotkey module file, or a module line in hotkeys\\_index.ahk /
    bridge-map.txt. The ONE test every name lookup asks before it falls back
    to the name without a leading 'open ' (or 'open loop '): the fallback
    is taken only when the name as given is nothing at all, so a type
    mistake about 'Open X' is refused with what it is, never turned into an
    action on X (2026-11-27: a typed delete removed another automation).
    A snippet abbreviation counts too: list_automations lists snippets."""
    keys = _name_keys(_given(name))
    if not keys:
        return False
    stems = (_on_disk_stems() + _registered_module_stems() + _snippet_abbrevs()
             + _body_stems())
    # A stem keeps its spaces ('Zq 2.ahk'); the keys have none.
    low = {re.sub(r"\s", "", s).lower() for s in stems}
    return any(k in low for k in keys)


def _body_stems() -> list[str]:
    """The bases of the module bodies in hotkeys\\bodies\\ — a body left
    there after its module file went is still something by that name (a
    delete removes it; stop_module and read_module_status answer for it)."""
    d = REPO_ROOT / "hotkeys" / "bodies"
    if not d.is_dir():
        return []
    suffix = ".body.ahk"
    return [p.name[:-len(suffix)] for p in d.iterdir()
            if p.name.lower().endswith(suffix) and p.is_file()
            and p.name[:-len(suffix)] and not p.name.startswith("_")]


def _cleaning_drops(name: str) -> bool:
    """Whether name cleaning (clean_phrase) removes characters from `name`
    other than whitespace and letter case ('Zq!', 'Web-Scrape', 'Open-Zq',
    "Bob's"): the cleaned name is then ANOTHER name, not a spelling of this
    one."""
    n = _given(name)
    lit = re.sub(r"\s", "", n).lower()
    if not lit:
        return False
    try:
        return to_base(clean_phrase(n)).lower() != lit
    except Exception:
        return False


def _literal_exists(name: str) -> bool:
    """Whether something answers to `name` with only its whitespace removed
    — a file stem, a module registry line, a module body or a snippet
    abbreviation spelled exactly so (letter case aside). Read only."""
    lit = re.sub(r"\s", "", _given(name)).lower()
    if not lit:
        return False
    stems = (_on_disk_stems() + _registered_module_stems() + _snippet_abbrevs()
             + _body_stems())
    return any(re.sub(r"\s", "", s).lower() == lit for s in stems)


def _twin_only(name: str) -> bool:
    """True when `name` holds characters name cleaning removes and no FILE
    (or module registry line) is spelled that way: resolving it as a file
    would land on its cleaned twin ('Zq!' -> macros\\Zq.ahk), another
    automation. A tool that changes something never acts on that twin."""
    return _cleaning_drops(name) and not _literal_stem(name)


def _twin_refusal(name: str, verb: str, fits) -> str:
    """The refusal of a tool that changes something, given a name whose
    cleaned twin exists while nothing is spelled as given ('Zq!' when only
    'Zq' is there), or "" when the cleaned name is nothing either. `fits`:
    the kinds this tool works on ('any' for a typeless delete), or a
    predicate on the twin's base. The advice to call again names the twin
    only when it is a kind this tool works on; otherwise it is stated as a
    fact. Nothing is changed by the caller either way."""
    given = _given(name)
    if not _twin_only(given):
        return ""
    try:
        cleaned = clean_phrase(given)
    except Exception:
        return ""
    if not cleaned or not _exists_as_anything(cleaned):
        return ""
    kinds = _kinds_of(cleaned)
    disp = _existing_display(cleaned, kinds)
    if callable(fits):
        try:
            ok = bool(fits(_as_given(cleaned)[1]))
        except VoiceKitError:
            ok = False
        not_this = f"which this tool doesn't {verb}"
    else:
        ok = fits == "any" or any(k in kinds for k in (fits or ()))
        not_this = ("not " + " or ".join(_KIND_WORDS.get(k, k) for k in fits)
                    if fits and fits != "any" else "")
    return _name_refusal(given, disp, kinds, verb, ok, why="", not_this=not_this,
                         literal_snippet=_snippet_named(given))


def _snippet_named(name: str) -> bool:
    """Whether a snippet's abbreviation is `name` with its whitespace removed."""
    return _delete_kind_hit(name, "snippet")


def _existing_display(name: str, kinds: list[str]) -> str:
    """`name` as list_automations shows the automation it resolves to (the
    file's own spelling: 'ZQ' -> 'Zq'); a snippet by its abbreviation."""
    for k in kinds:
        if k == "snippet":
            continue
        try:
            return space_out(_resolve_existing_base(name, k))
        except VoiceKitError:
            break
    if kinds == ["snippet"]:
        return re.sub(r"\s", "", _given(name))
    return _given(name)


def _kind_phrase(name: str, kinds: list[str]) -> str:
    """'a launch macro', 'a workflow and a hotkey module', 'one of
    VoiceKit's own tools' — what `name` is, for a refusal."""
    words = []
    for k in kinds:
        if k == "launch_macro":
            try:
                b = _resolve_existing_base(name, k)
                if _macro_info(b)[2] == "tool" or b.lower() in _DELETE_PROTECTED_LOWER:
                    words.append("one of VoiceKit's own tools")
                    continue
            except VoiceKitError:
                pass
        words.append(_KIND_WORDS[k])
    return " and ".join(words) or "an automation"


def _name_refusal(given: str, disp: str, kinds: list[str], verb: str, fits: bool,
                  why: str, type: str = "", not_this: str = "",
                  extra: str = "", literal_snippet: bool = False) -> str:
    """One refusal sentence set for a tool that changes something and was
    given a name that is not the automation it would act on: what the name
    is not, what DOES exist (`disp`, of `kinds`), and — only when it is a
    kind this tool works on (`fits`) — the name to pass. `why` explains the
    difference ("'open ' is only what you say ..."); `extra` comes first
    (a voice phrase's module, a leftover). Never changes anything."""
    what = _kind_phrase(disp, kinds)
    if fits and "launch_macro" in kinds:
        # VoiceKit's own tools are never deleted, and only the editable ones
        # (Split Pages, Sort Files) are changed: no call that is refused.
        try:
            tb = _resolve_existing_base(disp, "launch_macro").lower()
        except VoiceKitError:
            tb = ""
        if (verb == "delete" and tb in _DELETE_PROTECTED_LOWER) or \
                (verb in ("update", "edit") and tb in _BUILTINS_LOWER):
            fits = False
            not_this = "which can't be " + {"delete": "deleted", "update": "updated"}.get(
                verb, "edited")
    parts = [f"Nothing named '{given}' to {verb}."]
    if literal_snippet:
        parts.append(f"'{re.sub(chr(92) + 's', '', given)}' is a snippet abbreviation, not "
                     f"something this tool {verb}s.")
        fits = False
    if extra:
        parts.append(extra)
    if fits:
        parts.append(f"'{disp}' exists ({what})" + (f" — {why}" if why else "") + ".")
        parts.append(f"Call again with '{disp}'.")
    else:
        parts.append(f"'{disp}' exists ({what})" + (f", {not_this}" if not_this else "")
                     + ".")
    parts.append("Nothing was changed.")
    return " ".join(parts)


def _on_disk_stems() -> list[str]:
    """The stems of every automation file: macros\\, workflows\\, prompts\\
    and hotkeys\\ (VoiceKit's own '_' files and Snippets.ahk left out)."""
    stems: list[str] = []
    for folder, suffix in (("macros", ".ahk"), ("workflows", ".steps.txt"),
                           ("prompts", ".prompt.txt"), ("hotkeys", ".ahk")):
        d = REPO_ROOT / folder
        if d.is_dir():
            stems += [p.name[:-len(suffix)] for p in d.iterdir()
                      if p.name.lower().endswith(suffix) and p.is_file()]
    return [s for s in stems if s and not s.startswith("_")
            and s.lower() not in RESERVED_MODULE_BASES]


def _snippet_abbrevs() -> list[str]:
    """The abbreviations hotkeys\\Snippets.ahk defines (read where it is,
    never seeded)."""
    snip = REPO_ROOT / "hotkeys" / "Snippets.ahk"
    if not snip.exists():
        return []
    try:
        text = _read_text_any(snip)
    except (OSError, UnicodeError):
        return []
    return [a for a in re.findall(r"(?m)^[ \t]*:[^:\n]*:([^:\n]+?)::", text) if a.strip()]


def _literal_stem(name: str) -> str:
    """The real on-disk stem that is `name` as given, when that differs from
    what name cleaning makes of it ('Zq!' with macros\\Zq!.ahk next to
    macros\\Zq.ahk; 'Zq 2' with macros\\Zq 2.ahk next to macros\\Zq2.ahk),
    else "". Whitespace is ignored on BOTH sides, so a stem that keeps its
    spaces ('Zq & Co') answers to its listed name; when several stems differ
    from the name only in whitespace, the one spelled as given wins, and
    with none spelled so there is no literal stem (_spacing_refusal). A file
    that answers to the name as given always wins over its cleaned twin.
    Only stems read from the folders (and the module registry) come back,
    never a path built from the caller's text."""
    given = _given(name)
    lit = re.sub(r"\s", "", given).lower()
    if not lit or "\\" in lit or "/" in lit or lit.strip(".") == "":
        return ""
    try:
        cleaned = to_base(clean_phrase(name)).lower()
    except Exception:
        cleaned = ""
    exact, loose = _spelled_stems(given)
    if exact:
        # Spelled as given (runs of whitespace as one, letter case aside):
        # 'Zq 2' is macros\Zq 2.ahk even when macros\Zq2.ahk is there too.
        return "" if exact.lower() == cleaned else exact
    if len(loose) == 1 and loose[0].lower() != cleaned:
        return loose[0]                    # 'Web - Scrape' is Web-Scrape.ahk
    # Several stems differ from the name only in whitespace and none is
    # spelled as given: no literal one (a changing tool refuses,
    # _spacing_refusal; a read keeps the cleaned name).
    return ""


def _spelled_stems(name: str) -> tuple[str, list[str]]:
    """(the stem spelled exactly as `name` — runs of whitespace as one, case
    aside — or "", every distinct stem equal to `name` with ALL whitespace
    removed on both sides). Stems read from the folders and the module
    registry only; a dotted stem only when it is an automation's own name
    ('Foo.Bar.ahk' lists as 'Foo.Bar'), never a companion or default."""
    given = _given(name)
    lit = re.sub(r"\s", "", given).lower()
    spaced = re.sub(r"\s+", " ", given).lower()
    exact, loose, seen = "", [], set()
    if not lit:
        return exact, loose
    for s in _on_disk_stems() + _registered_module_stems():
        low = s.lower()
        if low.endswith((".hotkey", ".default")) or re.sub(r"\s", "", low) != lit:
            continue
        if not exact and re.sub(r"\s+", " ", low) == spaced:
            exact = s
        if low not in seen:
            seen.add(low)
            loose.append(s)
    return exact, loose


def _spacing_refusal(name: str, verb: str) -> str:
    """The refusal of a tool that changes something, given a name that two or
    more automations answer to once whitespace is ignored ('Z q2' with
    'Zq 2' and 'Zq2' both there) while none is spelled as given; else "".
    Both are named and nothing is changed."""
    given = _given(name)
    exact, loose = _spelled_stems(given)
    if exact or len(loose) < 2:
        return ""
    names = [f"'{space_out(s)}'" for s in loose]
    joined = ", ".join(names[:-1]) + " and " + names[-1]
    return (f"Nothing is named '{given}' exactly, and {joined} differ from it only in "
            f"spacing. Call again with the one you mean, spelled as list_automations "
            f"shows it. Nothing was changed.")


def _as_given(name: str) -> tuple[str, str]:
    """(phrase, base) of the name exactly as given: _require_name, except
    that a file whose stem is the literal name wins over the cleaned base
    (_literal_stem)."""
    phrase, base = _require_name(name)
    lit = _literal_stem(name)
    return (phrase, lit) if lit else (phrase, base)


_KIND_WORDS = {"launch_macro": "a launch macro", "workflow": "a workflow",
               "hotkey_module": "a hotkey module", "snippet": "a snippet",
               "ai_action": "an AI action"}


def _kinds_of(name: str) -> list[str]:
    """The delete types (_DELETE_TYPES) an automation named exactly `name`
    is, in that order; [] when it is none of them."""
    return [k for k in _DELETE_TYPES if _delete_kind_hit(name, k)]


def _stripped_existing(name: str) -> str:
    """The name without a leading 'open ' (or 'open loop '), when THAT is an
    automation of any kind, else "". Only ever used to tell a caller what to
    pass instead: a tool that changes something never acts on it."""
    rest = _prefix_rest(_given(name), "open")
    if not rest:
        return ""
    for c in (rest, _prefix_rest(rest, "loop")):
        # A punctuated rest whose file isn't spelled so would only be its
        # cleaned twin: never offered.
        if c and not _twin_only(c) and _exists_as_anything(c):
            return c
    return ""


def _leftover_note(name: str) -> str:
    """A sentence naming a leftover that answers to `name` but that no
    lookup resolves to — a Start Menu entry with no automation behind it —
    or "". Said instead of pointing the caller at another automation."""
    try:
        base = _require_name(name)[1]
    except VoiceKitError:
        return ""
    left = []
    for nm in dict.fromkeys((space_out(base), f"loop {space_out(base)}")):
        try:
            if (VOICE_MACROS / f"{nm}.lnk").exists():
                left.append(f"'{nm}.lnk'")
        except OSError:
            pass
    if not left:
        return ""
    return (f"Only a Start Menu entry ({', '.join(left)}) is left of '{_given(name)}', with "
            f"no automation behind it.")


def _phrase_module_note(name: str, verb: str) -> str:
    """'open Zq' is the Voice Access phrase of hotkey module 'Foo' — call
    again with 'Foo'.' for a tool that works on hotkey modules, when a
    module's bridge-map phrase is the name as given; else ""."""
    mods = _modules_by_phrase(name)
    if not mods:
        return ""
    names = [space_out(m) for m in mods]
    if len(names) == 1:
        return (f"'{_given(name)}' is the Voice Access phrase of hotkey module "
                f"'{names[0]}' — call again with '{names[0]}' to {verb} it.")
    return (f"'{_given(name)}' is the Voice Access phrase of the hotkey modules "
            + ", ".join(f"'{n}'" for n in names) + " — call again with the one you mean.")


def _phrase_refusal(given: str, rest: str, verb: str, type: str = "",
                    fits: bool = True, module_tool: bool = False) -> str:
    """The refusal of a tool that changes something, given 'open X' when
    nothing answers to it but X exists: it names X and its kind, and says
    what to pass only when X is a kind this tool (or the typed delete's
    `type`) works on; otherwise X is a fact, with no call to make. A
    module's voice phrase equal to the name as given names that module
    (module_tool), and a leftover Start Menu entry is named for what it is.
    'open loop ' is explained as a workflow's loop phrase only when X is a
    workflow. Nothing is changed."""
    kinds = _kinds_of(rest)
    disp = _existing_display(rest, kinds)
    said = re.sub(r"\s+", " ", given[:len(given) - len(rest)].strip().lower())
    looped = said == "open loop"
    if looped and "workflow" not in kinds:
        fits = False
    if type:
        fits = fits and type in kinds
    extra = []
    phrase_mod = _phrase_module_note(given, verb) if module_tool else ""
    if phrase_mod:
        extra.append(phrase_mod)
        fits = False
    left = _leftover_note(given)
    if left:
        extra.append(left)
        fits = False
    why = ("'open loop ' is only what you say to run a workflow in a loop" if looped
           else "'open ' is only what you say before its name")
    if type:
        not_this = f"not {_KIND_WORDS.get(type, 'that kind')}"
    else:
        not_this = f"which this tool doesn't {verb}"
    if extra:
        not_this = "another automation"
    return _name_refusal(given, disp, kinds, verb, fits, why, type=type,
                         not_this=not_this, extra=" ".join(extra))


def _lookup_name(name: str, exists, loop: bool = False, *,
                 changing: bool, verb: str = "change",
                 module_tool: bool = False) -> tuple[str, str]:
    """(phrase, base) of the EXISTING automation a caller named — the one
    resolver every read / run / edit / delete tool looks a name up with.
    Every call site says whether its tool CHANGES something (changing=True:
    an update, edit, stop) or only reads or runs (changing=False).

    The name is always tried as given first (a file whose stem is the
    literal name winning over its cleaned twin, _as_given). A tool that
    changes something resolves ONLY that: a retried, stale or mistaken
    'Open X' must never land on X once 'Open X' is gone. When nothing
    answers to it but the name without 'open ' exists, it is refused
    saying what to pass (_phrase_refusal, `verb` names the action). Nor
    does it land on a cleaned twin: 'Zq!' with no file spelled so is
    refused when 'Zq' exists (_twin_refusal) — only whitespace and letter
    case may differ from the file's name ('web scrape' is WebScrape.ahk).

    A tool that only reads or runs may fall back, because list_automations
    shows voice phrases ("open Email"): only when the name as given exists
    as NOTHING AT ALL (_exists_as_anything, snippets included) is the name
    without a leading 'open ' tried, and with loop=True (a workflow) also
    without a 'loop ' after it ('open loop Send Invoice'). A form that
    exists as another kind stops the walk and comes back, so the caller's
    not-found error says what it is (_near_miss). When nothing matches, the
    most stripped form comes back, so the not-found hints speak of the name
    the caller meant. Never a guess beyond those prefixes. clean_phrase is
    not touched: it mirrors AutoHotkey's CleanPhrase."""
    n = (name or "").strip()
    first = _as_given(n)
    if changing:
        # 'Z q2' with 'Zq 2' and 'Zq2' there: neither is the one named.
        spacing = _spacing_refusal(n, verb)
        if spacing:
            raise VoiceKitError(spacing)
        # 'Zq!' when only 'Zq' is there: the cleaned twin is another
        # automation, never acted on.
        twin = _twin_refusal(n, verb, exists)
        if twin:
            raise VoiceKitError(twin)
        if not exists(first[1]) and not _exists_as_anything(n):
            rest = _stripped_existing(n)
            if rest:
                try:
                    fits = exists(_as_given(rest)[1])
                except VoiceKitError:
                    fits = False
                raise VoiceKitError(_phrase_refusal(n, rest, verb, fits=fits,
                                                    module_tool=module_tool))
        return first
    cands = [n]
    rest = _prefix_rest(n, "open")
    if rest:
        cands.append(rest)
    if loop:
        for c in list(cands):
            r = _prefix_rest(c, "loop")
            if r:
                cands.append(r)
    tried = []
    for c in cands:
        try:
            pb = first if c is n else _as_given(c)
        except VoiceKitError:
            continue
        if exists(pb[1]):
            return pb
        tried.append(pb)
        if _exists_as_anything(c):
            return pb          # something else by this name: never fall further
    return tried[-1] if tried else first


def _given(name) -> str:
    """The name as the caller gave it, for an error message."""
    return str(name if name is not None else "").strip()


def _fallback_note(given, used) -> str:
    """name_note of a read or run that took the name without 'open ' (or
    'open loop '): what was given and what it was read as, or "" when the
    two are the same name."""
    g = re.sub(r"\s+", " ", _given(given))
    u = re.sub(r"\s+", " ", str(used or "").strip())
    if not u or re.sub(r"\s", "", g).lower() == re.sub(r"\s", "", u).lower():
        return ""
    inner = _prefix_rest(_prefix_rest(g, "open"), "loop")
    dropped = ("'open loop '" if inner and re.sub(r"\s", "", inner).lower()
               == re.sub(r"\s", "", u).lower() else "'open '")
    return (f"'{g}' was taken as '{u}': nothing is named '{g}', and {dropped} is only what "
            f"you say before a name.")


def _workflow_fallback_note(given, base: str) -> str:
    """_fallback_note for a workflow lookup (_workflow_base) that resolved
    `given` to `base`."""
    try:
        asked = _as_given(_given(given))[1]
    except VoiceKitError:
        return ""
    if asked.lower() == str(base).lower():
        return ""
    return _fallback_note(given, space_out(base))


def _kind_stems(kind: str) -> list[str]:
    """The stems of what exists of `kind` ('workflow', 'macro', 'ai_action',
    'hotkey_module', or 'any' for all but AI prompts), read from the same
    folders list_automations lists. VoiceKit's own files in hotkeys\\
    (_index, Snippets, *.default, companions) are left out."""
    stems: list[str] = []

    def scan(folder: str, suffix: str) -> None:
        d = REPO_ROOT / folder
        if not d.is_dir():
            return
        for p in d.iterdir():
            if p.name.lower().endswith(suffix) and p.is_file():
                st = p.name[:-len(suffix)]
                if st and "." not in st and not st.startswith("_"):
                    stems.append(st)

    if kind in ("workflow", "any"):
        scan("workflows", ".steps.txt")
    if kind in ("macro", "any"):
        scan("macros", ".ahk")
    if kind == "ai_action":
        scan("prompts", ".prompt.txt")
    if kind in ("hotkey_module", "any"):
        before = len(stems)
        scan("hotkeys", ".ahk")
        stems[before:] = [s for s in stems[before:] if s.lower() not in RESERVED_MODULE_BASES]
    return stems


def _close_matches(base: str, kind: str) -> str:
    """' Did you mean 'Write Email'?' — up to three names of `kind` close to
    `base` (difflib), or "". Only ever a suggestion in an error: no tool
    acts on a guess."""
    import difflib
    by_low: dict = {}
    for s in _kind_stems(kind):
        by_low.setdefault(s.lower(), s)
    want = (base or "").lower()
    hits = [by_low[h] for h in difflib.get_close_matches(want, list(by_low), n=3, cutoff=0.75)
            if h != want]
    if not hits:
        return ""
    names = [f"'{space_out(h)}'" for h in hits]
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]
    return f" Did you mean {joined}?"


def _name_change_note(asked: str, used: str, stripped: bool, shown: str,
                      say: bool) -> str:
    """One sentence when what was saved differs from what the caller asked
    for (an 'open ' dropped, or a name the file naming changed —
    'Notepad Hello 2' is saved as 'Notepad Hello2'), else ""."""
    want = re.sub(r"\s+", " ", used.strip())
    changed = shown.lower() != want.lower()
    if not stripped and not changed:
        return ""
    parts = [f"Saved as '{shown}'" + (f", not '{asked}'" if changed or stripped else "") + "."]
    if stripped:
        parts.append("'open ' is what you say before the name, so it isn't part of it.")
    parts.append(f'Say "open {shown}".' if say else
                 f"'{shown}' is the phrase to pair in Voice Access.")
    return " ".join(parts)


def _create_taken(name: str, kind: str, replaces: str, replace_hint: str) -> str:
    """"'X' already exists (a hotkey module) — choose another name." for a
    create that would be saved as an existing X. The advice to pass X (to
    replace it) or `replace_hint` (how to change it) is given only when X is
    the kind this create tool makes (`kind`) and not one of VoiceKit's own
    tools; `replaces`: the kind it replaces in place, if any."""
    if _twin_only(name):                    # 'Web-Scrape' is taken by its twin WebScrape
        try:
            name = clean_phrase(name) or name
        except Exception:
            pass
    kinds = _kinds_of(name)
    disp = _existing_display(name, kinds)
    what = _kind_phrase(disp, kinds)
    tool = "VoiceKit's own tools" in what
    head = f"'{disp}' already exists ({what})"
    if kind and kind in kinds and not tool:
        if replaces == kind:
            return f"{head} — pass '{disp}' to replace it, or choose another name."
        if replace_hint:
            return f"{head} — {replace_hint.format(name=disp)}."
    return f"{head} — choose another name."


def _create_own_taken(used: str, own: str, cleaned: str, kind: str,
                      replace_hint: str = "") -> str:
    """The refusal of a create given a name that is an existing automation
    spelled with characters name cleaning drops ('Zq!'), while the cleaned
    name ('Zq') — what the create would save and replace — is another one.
    It names 'Zq!' and how to change IT; 'Zq' is stated as a fact only, never
    offered as a name to pass. Nothing is created."""
    kinds = _kinds_of(used)
    disp = _existing_display(used, kinds) or own
    head = f"'{disp}' already exists ({_kind_phrase(disp, kinds)})"
    tool = {"hotkey_module": "create_hotkey_module", "workflow": "create_workflow",
            "launch_macro": "create_launch_macro", "ai_action": "create_ai_action"
            }.get(kind, "this create tool")
    try:
        saved = space_out(to_base(cleaned)) if cleaned else ""
    except Exception:
        saved = ""
    why = (f"{tool} can't save under that name: '{used}' would be saved as '{saved}', "
           f"another name" if saved else f"{tool} can't save under that name")
    tool_owned = "VoiceKit's own tools" in _kind_phrase(disp, kinds)
    if kind == "hotkey_module" and kind in kinds:
        how = (f" read_hotkey_module('{disp}') / edit_hotkey_module('{disp}', ...) / "
               f"update_hotkey_module('{disp}', ...) change it.")
    elif kind == "workflow" and kind in kinds:
        how = (f" read_workflow('{disp}') shows its steps; to save them again, choose a name "
               f"that is saved as you write it.")
    elif replace_hint and kind in kinds and not tool_owned:
        how = f" {replace_hint.format(name=disp)}."
    else:
        how = " Choose another name."
    # The saved name's own automation, when there is one spelled so.
    twin = _spelled_stems(to_base(cleaned))[0] if saved else ""
    others = _kinds_of(twin) if twin else []
    also = (f" '{_existing_display(twin, others)}' exists too "
            f"({_kind_phrase(twin, others)})." if others else "")
    return f"{head} — {why}.{how}{also} Nothing was created."


def _phrase_form_create(exists, say: bool = True, refuse_loop: bool = False,
                        strip: bool = True, replace_hint: str = "", kind: str = "",
                        replaces: str = ""):
    """For create_launch_macro / create_ai_action / create_workflow /
    create_hotkey_module: a name given as lowercase 'open <something>' is the
    phrase form (what list_automations shows), so <something> is CREATED —
    only when neither the as-given name nor <something> exists as anything.
    When the as-given name exists, it is kept (a replace of it, or the
    tool's own already-exists refusal). When <something> exists, the call is
    refused: a stripped name never replaces anything (`replace_hint` says
    how to change the existing one). A name whose own first word is a
    capital 'Open' ('Open Pad') is kept as written, and so is every name
    when strip=False (a hotkey module's phrase has no 'open ' in front).
    The reply gets name_note whenever the saved name differs from the one
    asked for."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(name, *args, **kwargs):
            if not isinstance(name, str):
                return fn(name, *args, **kwargs)
            asked = name.strip()
            used, stripped = asked, False
            rest = _prefix_rest(asked, "open") if strip and asked.startswith("open ") else ""
            if rest:
                # Kept as given when 'Open X' is ANY automation (the lookup
                # rule, _exists_as_anything): a replace of another kind's
                # name must never land on X instead.
                try:
                    taken = exists(_require_name(asked)[1]) or _exists_as_anything(asked)
                except VoiceKitError:
                    taken = False
                if not taken:
                    if refuse_loop and _prefix_rest(rest, "loop"):
                        inner = _prefix_rest(rest, "loop")
                        raise VoiceKitError(
                            f"'{asked}' is the phrase that runs a workflow in a loop — name "
                            f"the workflow '{inner}' (its loop phrase is then \"open loop "
                            f"{inner}\").")
                    if _exists_as_anything(rest):
                        try:
                            saved = _require_name(rest)[0]
                        except VoiceKitError:
                            saved = rest
                        raise VoiceKitError(
                            _create_taken(rest, kind, replaces, replace_hint)
                            + f" Nothing was created ('{asked}' would be saved as "
                              f"'{saved}': 'open ' is what you say before a name).")
                    used, stripped = rest, True
            # 'Zq!' is saved as 'Zq': when that would REPLACE an existing Zq,
            # the replace is of another automation than the one named.
            # So is a name whose file keeps spaces the saved name drops
            # ('Zq 2.steps.txt' while 'Zq 2' is saved as 'Zq2').
            own = _literal_stem(used) if (replaces or kind) else ""
            if (replaces or kind) and (_cleaning_drops(used) or own):
                cleaned = ""
                try:
                    cleaned = clean_phrase(used)
                    hit = bool(cleaned) and bool(replaces) and replaces in _kinds_of(cleaned)
                except VoiceKitError:
                    hit = False
                # Also when 'Zq' doesn't exist: a create given 'Zq!' (of its
                # own kind) must not quietly become a second automation 'Zq'.
                if own and (hit or (replaces or kind) in _kinds_of(used)):
                    # 'Zq!' itself exists: a create can't save it again (it
                    # would be saved as 'Zq'), and Zq is never offered instead.
                    raise VoiceKitError(_create_own_taken(used, own, cleaned, kind,
                                                          replace_hint))
                if hit and _cleaning_drops(used):
                    raise VoiceKitError(
                        _create_taken(cleaned, kind, replaces, replace_hint)
                        + f" Nothing was created ('{used}' would be saved as '{cleaned}', "
                          f"replacing it).")
            out = fn(used, *args, **kwargs)
            if isinstance(out, dict):
                phrase, base = _require_name(used)
                note = _name_change_note(asked, used, stripped,
                                         space_out(base) if say else phrase, say)
                if note:
                    out["name_note"] = note
            return out
        return wrapper
    return deco


def _workflow_base(name: str) -> str:
    """A workflow's base from a name that may carry the voice phrase's
    'open ' and the loop phrase's 'loop ' prefix ('loop Send Invoice' ->
    'SendInvoice') — unless a workflow is literally named that way ('Loop
    Timer' stays 'LoopTimer' when workflows\\LoopTimer.steps.txt exists)."""
    return _lookup_name(name, lambda b: _steps_file(b).exists(), loop=True,
                        changing=False)[1]


# Artifact paths. Functions, not constants: tests retarget REPO_ROOT.
def _macro_file(base: str) -> Path:
    return REPO_ROOT / "macros" / f"{base}.ahk"


def _module_file(base: str) -> Path:
    return REPO_ROOT / "hotkeys" / f"{base}.ahk"


def _disk_base(path: Path, base: str) -> str:
    """`base` as the file on disk spells it ('AskAI', not 'AskAi'): Windows
    finds a file whatever the case, so a lookup works with clean_phrase's
    spelling, but a reply names the file the way the folder and
    list_automations do. `path` is the file `base` names; `base` itself
    comes back when no such file is there."""
    suffix = len(path.name) - len(base)
    if suffix < 0 or not path.name.lower().startswith(base.lower()):
        return base
    want = path.name.lower()
    try:
        for p in path.parent.iterdir():
            if p.name.lower() == want:
                return p.name[:len(p.name) - suffix]
    except OSError:
        pass
    return base


def _rel_path(p) -> str:
    """A file VoiceKit made, as a caller can use it in a reply: relative to the
    install ('macros\\X.ahk'), a Start Menu entry as 'Start Menu: X.lnk', and
    any other path as it is."""
    path = Path(p)
    for root, label in ((VOICE_MACROS, "Start Menu: "), (REPO_ROOT, "")):
        try:
            return label + str(path.relative_to(root))
        except ValueError:
            continue
    return str(path)


def _steps_file(base: str) -> Path:
    return REPO_ROOT / "workflows" / f"{base}.steps.txt"


def _prompt_file(base: str) -> Path:
    return REPO_ROOT / "prompts" / f"{base}.prompt.txt"


def _snippets_file() -> Path:
    _seed_live("hotkeys\\Snippets.ahk")
    return REPO_ROOT / "hotkeys" / "Snippets.ahk"


def _bridge_map_file() -> Path:
    _seed_live("bridge-map.txt")
    return REPO_ROOT / "bridge-map.txt"


# ---------------------------------------------------------------------------
# Content builders
# ---------------------------------------------------------------------------
def _launch_content(phrase: str, ahk_body: str | None) -> str:
    if ahk_body is None:
        tpl = _read_template("launch-template.ahk")
        return tpl.replace("{{PHRASE}}", phrase).replace("{{DATE}}", _today())
    return (
        "#Requires AutoHotkey v2.0\n"
        "#SingleInstance Force\n"
        "; ============================================================\n"
        f";  {phrase}   (created {_today()}, via MCP)\n"
        f';  Trigger by voice:  "open {phrase}"\n'
        ";  Runs top to bottom, then exits.\n"
        "; ============================================================\n"
        '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"\n'
        "\n"
        + ahk_body.strip("\n") + "\n"
    )


def _opens_content(phrase: str, target: str) -> str:
    """lib\\_Common.ahk VkOpensMacroContent: the no-code 'Open Something'
    macro. Keep the ';  Opens:  <target>' header line — the Voice Kit home
    window parses it for the row's detail text. test_generators_match_ahk
    byte-compares the two."""
    run_arg = f'"{target}"' if (" " in target and Path(target).exists()) else target
    return (
        "#Requires AutoHotkey v2.0\n"
        "#SingleInstance Force\n"
        "; ============================================================\n"
        f";  {phrase}   (created {_today()})\n"
        f';  Trigger by voice:  "open {phrase}"\n'
        f";  Opens:  {target}\n"
        ";\n"
        ";  Created by New Automation — no code needed. To add steps,\n"
        ";  edit below (building blocks: templates\\launch-template.ahk).\n"
        "; ============================================================\n"
        '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"\n'
        f"Run({ahk_str_lit(run_arg)})\n"
    )


def _ai_action_content(phrase: str, base: str) -> str:
    """NewAutomation.ahk NewAIAction: fill templates\\ai-template.ahk."""
    tpl = _read_template("ai-template.ahk")
    return (tpl.replace("{{PHRASE}}", phrase)
               .replace("{{BASE}}", base)
               .replace("{{DATE}}", _today()))


def _indent_body(ahk_body: str) -> str:
    lines = ahk_body.strip("\n").split("\n")
    return "\n".join(("    " + ln) if ln.strip() else "" for ln in lines)


def _hotkey_content(phrase: str, key: str, ahk_body: str | None) -> str:
    if ahk_body is None:
        tpl = _read_template("hotkey-template.ahk")
        return (tpl.replace("{{PHRASE}}", phrase)
                   .replace("{{KEY}}", key)
                   .replace("{{DATE}}", _today()))
    return (
        "#Requires AutoHotkey v2.0\n"
        "; ============================================================\n"
        f";  {phrase}   (created {_today()}, via MCP)\n"
        ";  Loaded by VoiceKit.ahk — do not run this file directly.\n"
        f";  Trigger key:  Ctrl+Alt+Shift+{key}\n"
        f';  Voice pairing: say "show voice shortcuts" -> new shortcut ->\n'
        f";    When I say: {phrase}  ->  Press keys  ->  Ctrl+Alt+Shift+{key}\n"
        "; ============================================================\n"
        "\n"
        f"^!+{key}:: {{\n"
        f"{_indent_body(ahk_body)}\n"
        "}\n"
    )


# ---------------------------------------------------------------------------
# Isolated hotkey modules — mirrors lib\_Common.ahk HotkeyBodyRel /
# HotkeyLauncherContent / HotkeyBodyContent.
#
# VoiceKit is ONE process holding every always-on hotkey and every snippet.
# Custom module code can end that process outright — a bad ComCall offset, an
# unpinned COM vtable (see lib\Acc.ahk) — with no exception to catch, and every
# other hotkey and snippet dies with it. So custom code doesn't live in the
# master: hotkeys\<Base>.ahk is a key binding that launches
# hotkeys\bodies\<Base>.body.ahk in its own process.
# ---------------------------------------------------------------------------
BODY_SUBDIR = "bodies"


def _body_rel(base: str) -> str:
    """Repo-relative body script for <base> (mirrors _Common.ahk HotkeyBodyRel)."""
    return f"hotkeys\\{BODY_SUBDIR}\\{base}.body.ahk"


def _draft_rel(base: str) -> str:
    """Repo-relative draft body for <base>: hotkeys\\bodies\\<Base>.draft.ahk
    (mirrors _Common.ahk HotkeyDraftFile). A delete takes it with the body."""
    return f"hotkeys\\{BODY_SUBDIR}\\{base}.draft.ahk"


# A module's DRAFT (C1, 2026-12-23: a new body was live for a minute with a
# bug that would have written into a client workbook). draft=True on
# create / edit / update_hotkey_module writes hotkeys\bodies\<Base>.draft.ahk
# instead of the body: the key's launcher only ever runs <Base>.body.ahk, and
# BodySingleInstance writes no last-run line for a .draft.ahk, so no press
# runs it. A test or dry run of the module and run_ahk_snippet(include_module=)
# take the draft while one exists (their reply says draft: true); a real
# press and a workflow's module step always take the body. enable_module
# swaps the draft in (load-checked, the old body kept as a saved version) or
# throws it away. Same folder as the body, so its %A_ScriptDir% includes and
# its BodySingleInstance(<Base>) mutex are the body's.
_DRAFT_NOTE = ("A press still runs the live body; test runs and include_module use the "
               "draft; enable_module(name) switches it in.")


def _draft_file(base: str) -> Path:
    return REPO_ROOT / _draft_rel(base)


def _require_draftable(base: str) -> Path:
    """The body of an isolated module, which a draft stands beside; refused
    for an in-process module (its code is part of VoiceKit itself)."""
    body = REPO_ROOT / _body_rel(base)
    if not body.exists():
        raise VoiceKitError(
            f"'{space_out(base)}' runs inside VoiceKit (isolate=False), so it has no body for "
            f"a draft to stand beside: a draft is for an isolated module, whose body runs in "
            f"a process of its own.")
    return body


def _hotkey_launcher_content(phrase: str, base: str, key: str) -> str:
    # A_ScriptDir below is VoiceKit.ahk's folder, not this file's — the module
    # is #Included into the master, like the companion modules.
    return (
        "#Requires AutoHotkey v2.0\n"
        "; ============================================================\n"
        f";  {phrase}   (created {_today()})\n"
        ";  Loaded by VoiceKit.ahk — do not run this file directly.\n"
        ";\n"
        f";  Trigger key:  Ctrl+Alt+Shift+{key}\n"
        ";\n"
        f";  EDIT THE STEPS IN:  {_body_rel(base)}\n"
        ";  They run in their own process on purpose. VoiceKit is one\n"
        ";  process holding every hotkey and every snippet, and code that\n"
        ";  crashes hard would take the whole lot down with it. Out there,\n"
        ";  a crash ends one short-lived process and nothing else.\n"
        ";\n"
        ";  To trigger it by voice (one-time setup, ~30 seconds):\n"
        ';    1. Say: "show voice shortcuts"\n'
        f";    2. Create new shortcut  ->  When I say:  {phrase}\n"
        f";    3. Action: Press keys   ->  Ctrl + Alt + Shift + {key}\n"
        ";  This pairing is recorded in bridge-map.txt.\n"
        "; ============================================================\n"
        "\n"
        f"^!+{key}:: {{\n"
        f'    body := A_ScriptDir "\\{_body_rel(base)}"\n'
        "    if !FileExist(body) {\n"
        f'        TrayTip("The steps for Ctrl+Alt+Shift+{key} are missing:`n" body, "VoiceKit")\n'
        "        return\n"
        "    }\n"
        "    q := Chr(34)                     ; association-proof: run via the interpreter\n"
        "    Run(q A_AhkPath q ' ' q body q)\n"
        "}\n"
    )


def _hotkey_body_content(phrase: str, base: str, key: str, body: str | None) -> str:
    say = phrase.replace("`", "``").replace('"', '`"')
    if not (body or "").strip():
        body = ("; ==== YOUR STEPS BELOW — replace the VkFinish line once it works ====\n"
                f'VkFinish("\'{say}\' is wired up! Now edit this file:`n" A_LineFile)')
    return (
        "#Requires AutoHotkey v2.0\n"
        "#SingleInstance Ignore\n"
        "; ============================================================\n"
        f';  Steps for "{say}"  —  Ctrl+Alt+Shift+{key}   (created {_today()})\n'
        ";\n"
        f";  Runs in its own process, started by hotkeys\\{base}.ahk every\n"
        ";  time the key is pressed. A crash in here ends only this\n"
        ";  process — VoiceKit, the other hotkeys and the snippets carry on.\n"
        ";\n"
        ";  #SingleInstance Ignore: pressing the key again while this is\n"
        ";  still running is ignored rather than piling up processes.\n"
        ";\n"
        ";  Long job? Say where you are with BodyStatus — the Voice Kit\n"
        ";  home window and the MCP listing both show the latest line, so\n"
        ";  progress is visible without watching a ToolTip:\n"
        f';    BodyStatus("{base}", "3 / 766  -  Acme Holdings")\n'
        f';    BodyStatusDone("{base}", "766 done")\n'
        ";\n"
        ";  Long LOOP? Check the stop flag each pass - the stop_module\n"
        ";  tool asks nicely (BodyStopRequested), waits, then force-kills:\n"
        f';    if BodyStopRequested("{base}")\n'
        ";        ExitApp()\n"
        ";\n"
        ';  Finished with a message? VkFinish("...") shows it and frees the\n'
        ";  key at once - a MsgBox holds the key until it is clicked.\n"
        "; ============================================================\n"
        '#Include "%A_ScriptDir%\\..\\..\\lib\\_Common.ahk"\n'
        "\n"
        "; One instance per module: #SingleInstance can lose a startup race\n"
        "; (two presses in quick succession); the kernel mutex below cannot.\n"
        f'BodySingleInstance("{base}")\n'
        "\n"
        f"{body}\n"
    )


def workflow_stub(phrase: str, base: str, date: str | None = None) -> str:
    """The generated macros\\<Base>.ahk stub. Mirrors lib\\Workflow.ahk
    WfStubContent (what the Studio's SaveWorkflow writes) byte for byte,
    including the 'Generated by Workflow Studio' marker the overwrite/delete
    guards look for — test_generators_match_ahk runs both."""
    d = date or _today()
    return (
        "#Requires AutoHotkey v2.0\n"
        "#SingleInstance Force\n"
        "; ============================================================\n"
        f";  {phrase}   (workflow, saved {d})\n"
        f';  Trigger by voice:  "open {phrase}"\n'
        ";\n"
        f";  {STUDIO_MARKER} — don't edit steps here.\n"
        f';  Edit by voice:  "open workflow studio"  ->  pick "{phrase}"\n'
        f";  Steps live in:  workflows\\{base}.steps.txt\n"
        "; ============================================================\n"
        '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"\n'
        '#Include "%A_ScriptDir%\\..\\lib\\Workflow.ahk"\n'
        f'RunWorkflow(A_ScriptDir "\\..\\workflows\\{base}.steps.txt")\n'
    )


def steps_to_text(phrase: str, steps: list) -> str:
    """Serialize steps to the .steps.txt format (header + type|encA|encB|encC)."""
    out = f"; {phrase} — VoiceKit workflow. Edit it by saying: open workflow studio\n"
    for s in steps:
        t = s[0]
        a = wf_encode(s[1] if len(s) > 1 and s[1] is not None else "")
        b = wf_encode(s[2] if len(s) > 2 and s[2] is not None else "")
        c = wf_encode(s[3] if len(s) > 3 and s[3] is not None else "")
        out += f"{t}|{a}|{b}|{c}\n"
    return out


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------
def _refuse_tool_name(base: str) -> None:
    """A new launch macro, AI action or workflow may not take the name of one
    of VoiceKit's own tools (macros\\<Tool>.ahk) — whether or not the tool's
    file is there right now: the next upgrade copies the tool over it. The
    sentence New Automation's cards use."""
    if base.lower() in _DELETE_PROTECTED_LOWER:
        raise VoiceKitError(f"'{space_out(base)}' is the name of one of VoiceKit's own tools. "
                            f"Pick another name.")


def _require_free_lnk(disp: str) -> Path:
    """Refuse a voice phrase whose Start Menu entry already exists — creating it
    would silently hijack another automation's phrase (NewAutomation checks the
    same thing since the production review)."""
    _ensure_voice_dir()
    link = VOICE_MACROS / f"{disp}.lnk"
    if link.exists():
        raise VoiceKitError(
            f'The voice phrase "open {disp}" is already taken by another Start Menu '
            f"entry. Pick another name.")
    return link


@_phrase_form_create(lambda b: _macro_file(b).exists(),
                     replace_hint="read_macro_source('{name}') / update_macro('{name}', ...) "
                                  "change it, or choose another name",
                     kind="launch_macro")
def create_launch_macro(name: str, ahk_body: str | None = None,
                        opens: str | None = None) -> dict:
    """A standalone macro + Start Menu entry. Exactly one content source:
    `opens` (the no-code 'Open Something' generator — app/file/folder/URL) or
    `ahk_body` (custom AHK v2 code), or neither (placeholder template).
    The .lnk is named SpaceOut(base) — the same name listing, Delete, and
    first-run reinstall reconstruct — so they never drift (phrases with digits
    don't round-trip otherwise)."""
    _no_tokens(ahk_body, "ahk_body")
    if ahk_body and opens:
        raise VoiceKitError("Give either 'opens' or 'ahk_body', not both.")
    _lint_saved_code(ahk_body, "ahk_body")
    if opens is not None:
        # '%USERPROFILE%\...' (the form responses show) means the real path.
        opens = expand_user_paths(opens.strip())
        if not opens:
            raise VoiceKitError("'opens' is empty — give an app, file, folder, or https:// URL "
                                "(or use 'ahk_body' for custom code).")
        # 'opens' is a single target, advertised as no-code data — a line break
        # would escape the ';  Opens:' comment header and inject executable AHK.
        if "\n" in opens or "\r" in opens:
            raise VoiceKitError("'opens' can't contain line breaks — it names one thing to open. "
                                "For multi-line code use 'ahk_body'.")
    phrase, base = _require_name(name)
    _refuse_tool_name(base)
    macro = _macro_file(base)
    if macro.exists():
        raise VoiceKitError(f"A macro named '{base}' already exists. Pick another name.")
    disp = space_out(base)
    link = _require_free_lnk(disp)
    content = _opens_content(phrase, opens) if opens else _launch_content(phrase, ahk_body)
    try:
        snap = _write_validated([(macro, content)], [macro],
                                "The generated macro failed to load, so nothing was kept:")
    except VoiceKitError as e:
        if opens:
            raise
        raise VoiceKitError(_body_line_note(str(e), macro, content, ahk_body)) from None
    with _undo_unless_finished(snap, link):
        make_shortcut(str(link), str(macro))
    log(f"macro | {disp} | macros\\{base}.ahk" + (f" | opens {opens}" if opens else ""))
    # What the caller needs next: the phrase to tell the user and the hash for
    # a first edit (read_macro_source's source_sha256 of this file). It runs
    # as its own process, so it is live now; read_macro_source has the file.
    return {"voice_phrase": f"open {disp}", "source_sha256": _text_sha256(content),
            **_lint_reply(ahk_body)}


@_phrase_form_create(lambda b: _macro_file(b).exists(),
                     replace_hint="update_ai_prompt('{name}', ...) changes its prompt, or "
                                  "choose another name",
                     kind="ai_action")
def create_ai_action(name: str, prompt: str) -> dict:
    """An AI text action (mirrors NewAutomation.ahk NewAIAction): the prompt is
    saved to prompts\\<Base>.prompt.txt and the macro is templates\\ai-template.ahk
    filled in. Select text anywhere, say 'open <name>' — the AI's answer replaces
    it. Needs the user's OpenRouter key (AI Settings); creating the action never
    calls the network."""
    _no_tokens(prompt, "The prompt")
    phrase, base = _require_name(name)
    _refuse_tool_name(base)
    prompt = prompt.strip()
    if not prompt:
        raise VoiceKitError("The AI action needs a prompt — what should the AI do "
                            "with the selected text?")
    macro = _macro_file(base)
    if macro.exists():
        raise VoiceKitError(f"A macro named '{base}' already exists. Pick another name.")
    disp = space_out(base)
    link = _require_free_lnk(disp)
    prompt_file = _prompt_file(base)
    content = _ai_action_content(phrase, base)
    snap = _write_validated([(prompt_file, prompt + "\n"), (macro, content)],
                            [macro], "The generated AI action failed to load, so nothing was kept:")
    with _undo_unless_finished(snap, link):
        make_shortcut(str(link), str(macro))
    log(f"ai-action | {disp} | macros\\{base}.ahk")
    return {"voice_phrase": f"open {disp}", "source_sha256": _text_sha256(content),
            "note": "Runs on the user's selected text; needs their OpenRouter key "
                    "(home window -> AI Settings) the first time."}


def _ai_prompt_file(name: str, *, changing: bool) -> tuple[str, Path]:
    """(base as on disk, prompts\\<Base>.prompt.txt) of an EXISTING AI action,
    or raise naming what the name is instead. changing: the caller rewrites
    it (_lookup_name's rule)."""
    base = _lookup_name(name, lambda b: _prompt_file(b).exists(),
                        changing=changing, verb="update")[1]
    prompt_file = _prompt_file(base)
    if not prompt_file.exists():
        raise VoiceKitError(f"No AI action named '{_given(name)}' (looked for "
                            f"{prompt_file.name}).{_near_miss(base, 'ai_action')}")
    base = _disk_base(prompt_file, base)
    return base, _prompt_file(base)


# update_ai_prompt echoes the prompt it replaced (its undo) up to this size.
_PREVIOUS_PROMPT_ECHO_MAX = 3000


def read_ai_prompt(name: str) -> dict:
    """The full current prompt of an AI action (list_automations only previews
    the first 120 characters — read before rewriting)."""
    base, prompt_file = _ai_prompt_file(name, changing=False)
    out = {"name": space_out(base), "prompt": _lf(_read_text_any(prompt_file)).strip()}
    if base != space_out(base).replace(" ", ""):
        out["base"] = base
    return out


def update_ai_prompt(name: str, prompt: str) -> dict:
    """Rewrite an existing AI action's prompt (the macro itself is untouched;
    live on its next run). Returns the previous prompt so an unwanted
    overwrite can be undone — up to _PREVIOUS_PROMPT_ECHO_MAX characters;
    a longer one is only measured (read it first to keep a copy)."""
    _no_tokens(prompt, "The prompt")
    base, prompt_file = _ai_prompt_file(name, changing=True)   # + not-found error
    old = _lf(_read_text_any(prompt_file)).strip()
    prompt = prompt.strip()
    if not prompt:
        raise VoiceKitError("The new prompt can't be empty.")
    _write_new(prompt_file, prompt + "\n")
    log(f"ai-prompt updated | {base}")
    if len(old) <= _PREVIOUS_PROMPT_ECHO_MAX:
        return {"previous_prompt": old}
    return {"previous_prompt_length": len(old),
            "note": f"The previous prompt ({len(old)} characters) is too long to echo here; "
                    f"it is not kept, so read_ai_prompt before an update if it may need "
                    f"undoing."}


# Names hotkeys\ already owns. Overwriting Snippets.ahk would wipe EVERY
# snippet the user has — reachable, because clean_phrase("Snippets") is
# "Snippets". _index.ahk needs no entry: clean_phrase strips the underscore,
# so the manifest's name can't come out of the naming pipeline at all.
RESERVED_MODULE_BASES = {"snippets"}


def normalize_bridge_key(requested: str) -> str:
    """A caller-requested bridge key -> the single pool character it means.
    Tolerates a full 'Ctrl+Alt+Shift+K' and lowercase letters. Raises when it
    isn't an allocatable key."""
    k = (requested or "").strip()
    low = k.lower()
    if low.startswith("ctrl+alt+shift+"):
        k = k[len("ctrl+alt+shift+"):].strip()
    if len(k) == 1 and k.isalpha():
        k = k.upper()
    if len(k) != 1 or k not in BRIDGE_POOL:
        raise VoiceKitError(
            f"'{requested}' isn't a usable hotkey key. Pick one character from: "
            f"{BRIDGE_POOL}  ({', '.join(RESERVED_BRIDGE_KEYS[:-1])} and "
            f"{RESERVED_BRIDGE_KEYS[-1]} are reserved by VoiceKit itself, and "
            f"Space/Enter can't be triggered programmatically).")
    return k


def _module_bridge_key(base: str) -> str:
    """The Ctrl+Alt+Shift key already registered to hotkeys\\<base>.ahk, or ""."""
    rel = f"hotkeys\\{base}.ahk".lower()
    for e in get_bridge_map()["entries"]:
        if e["file"].lower() == rel:
            return e["combo"].rsplit("+", 1)[-1]
    return ""


def _uncomment_include(rel: str) -> bool:
    """Undo a quarantine: switch a commented-out #Include of `rel` back on.
    The inverse of _comment_out_include — re-creating a module that got parked
    for not loading is exactly the "I fixed it" signal."""
    index = _hotkeys_index()
    if not index.exists():
        return False
    out, hit = [], False
    for line in _read_text_strict(index).splitlines():        # rewritten below
        if (line.lstrip().startswith(";") and "#Include" in line
                and "\\" + rel in line):
            # Rebuilt canonically rather than un-prefixed, which also drops the
            # "quarantined <date> — ..." tag we appended when parking it.
            out.append(f'#Include "%A_ScriptDir%\\{rel}"')
            hit = True
        else:
            out.append(line)
    if hit:
        _write_new(index, "\n".join(out).rstrip("\n") + "\n")   # BOM + LF, like AHK
    return hit


# ---- Saved versions: the last VERSIONS_KEEP states of a file ----------------
# Every edit, update, replace or restore of a module, body or macro keeps the
# file it overwrote in logs\<kind>\<Base>\<yyyyMMdd-HHmmss-fff>_<sha12>.ahk
# (kind: module-backups | macro-backups; lib\_Common.ahk ModuleBackupDir /
# MacroBackupDir name the same folders and its delete helpers remove them).
# sha12 is the start of _text_sha256 of the decoded text, so a version's id
# equals the body_sha256 / source_sha256 a read showed for that content. The
# files are the RAW previous bytes (encoding and line endings as they were).
# The same content is kept once: banking it again moves it to the newest
# place. The store lives under logs\ only (never shipped): it is code that
# may name clients, like the file itself. Before 2026-12-23 one file
# logs\<kind>\<Base>.prev.ahk held one step; the first WRITE of a base
# moves it into the folder (_versions_migrate), dated by its modified time,
# and a read lists it in place (_version_files(legacy=True)).
_MODULE_BACKUPS = "module-backups"
_MACRO_BACKUPS = "macro-backups"
VERSIONS_KEEP = 10
# A module's version also records which file it came from (review
# 2026-12-23: a restore after an in-process <-> isolated replace wrote the
# old module file into the body): <stamp>_<sha12>.body.ahk or .module.ahk
# (_VERSION_TAGS). A version saved before that has no tag; _version_kind
# tells its kind from its content.
_VERSION_FILE_RE = re.compile(r"(\d{8}-\d{6}-\d{3})_([0-9a-f]{12})(?:\.(body|module))?\.ahk")
_VERSION_TAGS = ("body", "module")


def _backup_file(kind: str, base: str) -> Path:
    """The single-file backup of before 2026-12-23 (migrated on the first write)."""
    return REPO_ROOT / "logs" / kind / f"{base}.prev.ahk"


def _module_backup_file(base: str) -> Path:
    """logs\\module-backups\\<Base>.prev.ahk — the old one-step backup."""
    return _backup_file(_MODULE_BACKUPS, base)


def _store_base_ok(base: str) -> bool:
    """A base a versions folder (or a deleted copy) may be named after: never
    empty, dots/spaces only or with a path character, so no folder built from
    it can be logs\\<kind>\\ itself or lie outside it (lib\\_Common.ahk
    DeleteBackupDir refuses the same)."""
    return bool(base) and base.strip(" .") != "" and not re.search(r'[\\/:*?"<>|]', base)


def _versions_dir(kind: str, base: str) -> Path:
    """logs\\<kind>\\<Base>\\ — mirrors lib\\_Common.ahk ModuleBackupDir /
    MacroBackupDir."""
    if not _store_base_ok(base):
        raise VoiceKitError("That name can't have saved versions.")
    return REPO_ROOT / "logs" / kind / base


def _version_files(kind: str, base: str, legacy: bool = False) -> list[tuple[str, str, Path]]:
    """[(stamp, sha12, file)] of the saved versions, newest first. legacy:
    also the old one-step logs\\<kind>\\<Base>.prev.ahk, read IN PLACE as
    the version it would become (_versions_migrate's stamp, or the newer
    stamp of the same content) — what a READ lists, so a
    read changes no file (review 2026-12-23: read_hotkey_module /
    read_macro_source are readOnlyHint, yet a version= read moved and
    deleted the old backup). Only a write migrates it."""
    out = []
    try:
        d = _versions_dir(kind, base)
        names = os.listdir(d)
    except (OSError, VoiceKitError):
        names = []
    for nm in names:
        m = _VERSION_FILE_RE.fullmatch(nm)
        if m:
            out.append((m.group(1), m.group(2), d / nm))
    if legacy and _store_base_ok(base):
        old = _backup_file(kind, base)
        try:
            if old.is_file():
                stamp = datetime.fromtimestamp(old.stat().st_mtime).strftime(
                    "%Y%m%d-%H%M%S-000")
                sha12 = _text_sha256(_decode_any(old.read_bytes()))[:12]
                same = next((f for f in out if f[1] == sha12), None)
                if same is None:
                    out.append((stamp, sha12, old))
                elif stamp > same[0]:
                    out[out.index(same)] = (stamp, sha12, same[2])
        except OSError:
            pass
    out.sort(reverse=True)
    return out


def _version_stamp(after: str = "") -> str:
    """Now as yyyyMMdd-HHmmss-fff, always later than `after` (two banks in
    one millisecond keep their order)."""
    now = datetime.now()
    if after:
        try:
            last = datetime.strptime(after, "%Y%m%d-%H%M%S-%f")
            if now <= last:
                now = last + timedelta(milliseconds=1)
        except ValueError:
            pass
    return now.strftime("%Y%m%d-%H%M%S-") + f"{now.microsecond // 1000:03d}"


def _version_store(kind: str, base: str, raw: bytes, stamp: str = "", tag: str = "",
                   undo: list | None = None) -> str:
    """Keep `raw` as a saved version of <base>; returns its id (sha12). The
    same content already kept is moved to the newest place instead (a stamp
    given, the old one-step file, never moves a newer copy back). Past
    VERSIONS_KEEP the oldest go. `tag`: the file a module version came from
    (_VERSION_TAGS), kept in its name. `undo`: gets a callable that takes
    the new file (or the move) back, for a change rolled back after its bank
    (an oldest version pruned meanwhile stays gone)."""
    sha12 = _text_sha256(_decode_any(raw))[:12]
    d = _versions_dir(kind, base)
    d.mkdir(parents=True, exist_ok=True)
    files = _version_files(kind, base)
    new = stamp or _version_stamp(files[0][0] if files else "")
    same = next((f for f in files if f[1] == sha12), None)
    if same is not None:
        old_tag = (_VERSION_FILE_RE.fullmatch(same[2].name).group(3) or "")
        if new > same[0] or (tag and tag != old_tag):
            moved = d / (f"{max(new, same[0])}_{sha12}"
                         f"{'.' + (tag or old_tag) if tag or old_tag else ''}.ahk")
            os.replace(same[2], moved)
            if undo is not None:
                undo.append(lambda a=moved, b=same[2]: os.replace(a, b))
    else:
        made = d / f"{new}_{sha12}{'.' + tag if tag else ''}.ahk"
        made.write_bytes(raw)
        if undo is not None:
            undo.append(lambda p=made: p.unlink(missing_ok=True))
    for _st, _h, p in _version_files(kind, base)[VERSIONS_KEEP:]:
        try:
            p.unlink()
        except OSError:
            pass
    return sha12


def _versions_migrate(kind: str, base: str) -> None:
    """Move the old one-step backup logs\\<kind>\\<Base>.prev.ahk into the
    versions folder, dated by its modified time."""
    old = _backup_file(kind, base)
    try:
        if not old.is_file() or not _store_base_ok(base):
            return
        stamp = datetime.fromtimestamp(old.stat().st_mtime).strftime("%Y%m%d-%H%M%S-000")
        _version_store(kind, base, old.read_bytes(), stamp)
        old.unlink()
    except OSError:
        pass


def _bank_previous(kind: str, base: str, raw: bytes | None, prefix: str,
                   tag: str = "", undo: list | None = None) -> dict:
    """Keep `raw` (the bytes a write is about to replace) as a saved version
    of <base>; returns the response field <prefix>_sha256 — _text_sha256 of
    the decoded text, so it equals the body_sha256 / source_sha256 that was
    read for that content (CRLF or not) and lets a caller confirm what was
    overwritten. The copy comes back through read_*(version=...) and
    update_*(restore=...); its path is not in the reply. `tag`: which file
    of a module it is (_VERSION_TAGS)."""
    if raw is None:
        return {}
    _versions_migrate(kind, base)
    _version_store(kind, base, raw, tag=tag, undo=undo)
    return {f"{prefix}_sha256": _text_sha256(_decode_any(raw))}


def _banker(kind: str, base: str, prefix: str, *choices):
    """The `bank` of a _swap_validated(_all) call: keeps the previous bytes
    of the first of `choices` — (path, tag) pairs — that existed, before
    the swap. The ONE way every write path banks (review 2026-12-23). What
    it stored is taken back (snap.unbank) when the swap fails or the change
    is rolled back (_undo_if_parked), so a change that didn't happen leaves
    no version."""
    def bank(snap: "_FileSnapshot") -> dict:
        for path, tag in choices:
            raw = snap.prev(path)
            if raw is not None:
                return _bank_previous(kind, base, raw, prefix, tag, undo=snap.unbank_steps)
        return {}
    return bank


def _unbank(snap: "_FileSnapshot") -> None:
    """Take back what a _banker stored for this snapshot (best effort)."""
    steps = getattr(snap, "unbank_steps", None) or []
    for step in reversed(steps):
        try:
            step()
        except OSError:
            pass
    steps.clear()


def _version_kind(path: Path, text: str, key: str) -> tuple[str, bool]:
    """(body | module, told from its content) of a saved module version: its
    tag, or — a version saved before the tag existed — module when the text
    DEFINES the module's combo the way an in-process module file must
    (_defines_combo), else body. With no bridge-map key (a hand-wired
    module) there is no combo to look for: body when a line starts with the
    BodySingleInstance(...) call every body makes, else module."""
    m = _VERSION_FILE_RE.fullmatch(path.name)
    tag = m.group(3) if m else None
    if tag:
        return tag, False
    if not key:
        return ("body" if re.search(r"(?mi)^[ \t]*BodySingleInstance\(", text) else "module"), True
    return ("module" if _defines_combo(text, key) else "body"), True


def _version_path(kind: str, base: str, vid: str) -> Path | None:
    return next((p for _s, h, p in _version_files(kind, base, legacy=True) if h == vid), None)


def _restore_kind_check(base: str, vid: str, want: str, key: str, text: str) -> str:
    """Refuse restoring a module version into the other kind of file (an
    in-process module file into a body, or a body into the module file);
    returns a note when the kind was told from the content."""
    p = _version_path(_MODULE_BACKUPS, base, vid)
    if p is None:
        return ""
    got, guessed = _version_kind(p, text, key)
    if got != want:
        what = {"module": "its in-process module file (from when it ran inside VoiceKit)",
                "body": "an isolated body (from when it ran in its own process)"}[got]
        now = "an isolated module" if want == "body" else "an in-process module"
        iso = "False" if got == "module" else "True"
        raise VoiceKitError(
            f"Refused: saved version {vid} is {what}, and '{space_out(base)}' is now {now}, "
            f"so it can't go back into that file. To return to it, read it with "
            f"read_hotkey_module(name, version='{vid}') and recreate the module with "
            f"create_hotkey_module(name, <its code>, isolate={iso}) (same key). "
            f"Nothing was changed.")
    return ("That saved version is from before versions recorded their file; it was "
            "told from its content." if guessed else "")


def _versions(kind: str, base: str) -> list[dict]:
    """The saved versions, newest first: {id, saved, chars}. A read: the
    old one-step backup is listed in place, never moved (_version_files)."""
    out = []
    for st, h, p in _version_files(kind, base, legacy=True):
        try:
            chars = len(_read_text_any(p))
        except OSError:
            continue
        out.append({"id": h, "saved": f"{st[0:4]}-{st[4:6]}-{st[6:8]} "
                                      f"{st[9:11]}:{st[11:13]}:{st[13:15]}",
                    "chars": chars})
    return out


_NO_VERSION = ("No saved version of '{base}' yet: the file as it was is kept each time "
               "it is edited, updated or replaced (the last {n}).")


def _read_version(kind: str, base: str, version: str) -> tuple[str, str, str]:
    """(id, saved, text) of the saved version `version` names: 'previous'
    (the newest) or an id (6 or more of its hex characters, matching one)."""
    want = str(version or "").strip().lower()
    vers = _versions(kind, base)
    if not vers:
        raise VoiceKitError(_NO_VERSION.format(base=base, n=VERSIONS_KEEP))
    if want == "previous":
        hit = [vers[0]]
    elif re.fullmatch(r"[0-9a-f]{6,64}", want):
        hit = [v for v in vers if v["id"].startswith(want[:12])]
    else:
        raise VoiceKitError("version takes 'list', 'previous' or a saved version's id "
                            "(6 or more of its characters).")
    ids = ", ".join(v["id"] for v in vers)
    if not hit:
        raise VoiceKitError(f"No saved version of '{base}' has that id. Saved, newest "
                            f"first: {ids}.")
    if len(hit) > 1:
        raise VoiceKitError(f"That id starts {len(hit)} saved versions of '{base}': give "
                            f"more of it. Saved, newest first: {ids}.")
    v = hit[0]
    path = next(p for _s, h, p in _version_files(kind, base, legacy=True) if h == v["id"])
    text = _read_text_any(path)
    if len(want) > 12 and not _text_sha256(text).startswith(want):
        raise VoiceKitError(f"No saved version of '{base}' has that id. Saved, newest "
                            f"first: {ids}.")
    return v["id"], v["saved"], text


def _version_reply(kind: str, base: str, version: str, field: str, update_tool: str,
                   part: str | None) -> dict:
    """read_*(version=...): the saved versions ('list'), or one of them."""
    if str(version).strip().lower() == "list":
        vers = _versions(kind, base)
        if not vers:
            return {"note": _NO_VERSION.format(base=base, n=VERSIONS_KEEP)}
        return {"versions": vers,
                "note": f"Newest first. Read one with version='<id>'; "
                        f"{update_tool}(name, restore='<id>') puts it back."}
    vid, saved, text = _read_version(kind, base, version)
    out = {"version": vid, "saved": saved}
    if part:
        out.update(_source_part(text, part))
    else:
        out[field] = text
    back = f"{update_tool}(name, restore='{vid}') puts this version back."
    if kind == _MODULE_BACKUPS:
        # Only into the kind of file it came from (_restore_kind_check).
        p = _version_path(kind, base, vid)
        got = _version_kind(p, text, _module_bridge_key(base))[0] if p else ""
        now = "body" if (REPO_ROOT / _body_rel(base)).exists() else "module"
        if got and got != now:
            back = ("This version is " + ("its in-process module file" if got == "module"
                                          else "an isolated body")
                    + ", the other kind of file than the module has now: recreate with "
                    f"create_hotkey_module(isolate={'False' if got == 'module' else 'True'}) "
                    "to go back to it.")
    out["note"] = (out.get("note", "") + " " + back).strip()
    return out


# ---- Part of a file: read_macro_source / read_hotkey_module(part=...) ------
# A 50 KB source read whole costs its length every time (a session stopped
# reading back and edited blind, 2026-12-23). part= reads an outline, a line
# range, the lines around a text, or one function; the reply's sha256 is
# still the WHOLE file's, so expected_sha256 works after a partial read, and
# `code` / `hits` are the file's own text (no line numbers in it), so a piece
# of it can be sent back as old_string. A part is capped in characters too
# (review 2026-12-23: a 200,000-character line of JSON came back whole):
# SOURCE_PART_MAX_CHARS of code a reply, and in `hits` a line longer than
# SOURCE_LINE_MAX_CHARS shows only its start; the note says what was cut
# and where the rest is. 'fn:<name>' reads a function or class by name even
# when the name is a part word ('Outline').
SOURCE_PART_MAX_LINES = 400
SOURCE_PART_MAX_CHARS = 20_000
SOURCE_LINE_MAX_CHARS = 2_000
SOURCE_FIND_MAX = 20
SOURCE_FIND_CONTEXT = 3


def _capped_lines(lines: list[str], a: int, b: int) -> tuple[str, int, bool]:
    """(code, last line shown, its last line was cut) of lines a..b (1-based),
    at most SOURCE_PART_MAX_CHARS: whole lines while they fit; a first line
    longer than the cap shows only its start."""
    out: list[str] = []
    used = 0
    for n in range(a, b + 1):
        ln = lines[n - 1]
        if out and used + len(ln) + 1 > SOURCE_PART_MAX_CHARS:
            return "\n".join(out), n - 1, False
        if not out and len(ln) > SOURCE_PART_MAX_CHARS:
            return ln[:SOURCE_PART_MAX_CHARS], n, True
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out), b, False


def _capped_note(lines: list[str], a: int, last: int, b: int, cut: bool) -> str:
    """The note of a capped read: what was cut and how to read the rest."""
    if cut:
        return (f"Line {last} has {len(lines[last - 1]):,} characters; the first "
                f"{SOURCE_PART_MAX_CHARS:,} are shown (code is not an old_string past them). "
                f"Read without part for the whole line"
                + (f"; lines {last + 1}-{b} are the next part." if last < b else "."))
    if last < b:
        return (f"At most {SOURCE_PART_MAX_LINES} lines and {SOURCE_PART_MAX_CHARS:,} "
                f"characters a read: lines {last + 1}-{b} are the next part.")
    return ""


def _source_defs(lines: list[str]) -> tuple[list[tuple[int, int, str, str]], dict]:
    """([(first line, last line, name, 'function'|'class')], parsed) of the
    top-level definitions, 1-based. A definition ends at its last kept line
    before the next one (_ahk_definitions_only blanks everything else)."""
    parsed = _ahk_definitions_only("\n".join(lines))
    kept, incs = parsed["lines"], set(parsed["includes"])
    starts = sorted([(ln, nm, "function") for nm, ln in parsed["functions"]]
                    + [(ln, nm, "class") for nm, ln in parsed["classes"]])
    defs = []
    for k, (ln, nm, kind) in enumerate(starts):
        stop = starts[k + 1][0] - 1 if k + 1 < len(starts) else len(lines)
        end = ln
        for j in range(ln - 1, stop):
            if kept[j].strip() and j not in incs:
                end = j + 1
        defs.append((ln, end, nm, kind))
    return defs, parsed


def _source_outline(lines: list[str]) -> list[str]:
    """'12-40 Foo(a, b)', '44-90 class Bar', '95 ^!+j::', '3 #Include ...'."""
    defs, parsed = _source_defs(lines)

    def short(s: str) -> str:
        s = _ahk_strip_comment(s).strip()
        if s.endswith("{"):
            s = s[:-1].rstrip()
        return s if len(s) <= 100 else s[:100].rstrip() + " …"

    rows = [(a, f"{a}-{b} {short(lines[a - 1])}" if b > a else f"{a} {short(lines[a - 1])}")
            for a, b, _nm, _k in defs]
    rows += [(i + 1, f"{i + 1} {short(lines[i])}") for i in parsed["hotkey_idx"]]
    rows += [(i + 1, f"{i + 1} {short(lines[i])}") for i in parsed["includes"]]
    return [r for _n, r in sorted(rows)]


def _source_part(text: str, part: str) -> dict:
    """The reply fields of a part= read of `text`: lines (the whole file's
    count) and one of outline / code + start_line + end_line / hits."""
    # CRLF -> LF only, as the edit tools match (a piece of `code` is an old_string).
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    total = len(lines)
    p = str(part or "").strip()
    out: dict = {"lines": total}
    rng = re.fullmatch(r"(\d+)\s*-\s*(\d+)", p)
    if p.lower() == "outline":
        rows, used, notes = _source_outline(lines), 0, []
        for k, row in enumerate(rows):          # capped like any part read
            used += len(row) + 1
            if used > SOURCE_PART_MAX_CHARS:
                first = int(re.match(r"\d+", row).group())
                notes.append(f"At most {SOURCE_PART_MAX_CHARS:,} characters a read: the "
                             f"outline stops before line {first}; part='{first}-{total}' "
                             f"or part='find:<text>' reads past it.")
                rows = rows[:k]
                break
        out["outline"] = rows
        named = next((d[2] for d in _source_defs(lines)[0] if d[2].lower() == "outline"), "")
        if named:
            notes.append(f"part='fn:{named}' reads the function named {named}.")
        if notes:
            out["note"] = " ".join(notes)
        return out
    if rng:
        a, b = max(1, int(rng.group(1))), int(rng.group(2))
        if b < a:
            raise VoiceKitError("part 'N-M' needs N no larger than M.")
        if a > total:
            raise VoiceKitError(f"The file has {total} lines.")
        code, last, cut = _capped_lines(lines, a, min(b, total, a + SOURCE_PART_MAX_LINES - 1))
        out.update({"start_line": a, "end_line": last, "code": code})
        note = _capped_note(lines, a, last, min(b, total), cut)
        if note:
            out["note"] = note
        return out
    if p.lower().startswith("find:"):
        needle = p[5:].strip().lower()
        if not needle:
            raise VoiceKitError("part 'find:' needs the text to look for after the colon.")
        hits = [i for i, ln in enumerate(lines) if needle in ln.lower()]
        if not hits:
            out["note"] = "No line contains that text (case ignored)."
            return out
        blocks: list[list[int]] = []
        for i in hits[:SOURCE_FIND_MAX]:
            a, b = max(0, i - SOURCE_FIND_CONTEXT), min(total - 1, i + SOURCE_FIND_CONTEXT)
            if blocks and a <= blocks[-1][1] + 1:
                blocks[-1][1] = max(blocks[-1][1], b)
            else:
                blocks.append([a, b])
        shown, cut, used, dropped, stopped = [], [], 0, 0, 0
        for a, b in blocks:
            parts, its_cut = [], []
            for n in range(a, b + 1):
                ln = lines[n]
                if not shown and parts and used + len("\n".join(parts)) + 1 + min(
                        len(ln), SOURCE_LINE_MAX_CHARS) > SOURCE_PART_MAX_CHARS:
                    stopped, stop_end = n + 1, b + 1   # the first group alone passes the cap
                    break
                if len(ln) > SOURCE_LINE_MAX_CHARS:
                    ln = ln[:SOURCE_LINE_MAX_CHARS]
                    its_cut.append(n + 1)
                parts.append(ln)
            code = "\n".join(parts)
            if shown and used + len(code) > SOURCE_PART_MAX_CHARS:
                dropped += 1
                continue
            used += len(code)
            cut += its_cut
            shown.append({"line": a + 1, "code": code})
            if stopped:
                dropped = len(blocks) - 1
                break
        out["hits"] = shown
        out["matching_lines"] = len(hits)
        notes = []
        if len(hits) > SOURCE_FIND_MAX:
            notes.append(f"The first {SOURCE_FIND_MAX} matching lines are shown, with "
                         f"{SOURCE_FIND_CONTEXT} lines around each.")
        if cut:
            notes.append(f"Line{'s' if len(cut) > 1 else ''} {', '.join(map(str, cut))} "
                         f"{'are' if len(cut) > 1 else 'is'} longer than "
                         f"{SOURCE_LINE_MAX_CHARS:,} characters and only {'their' if len(cut) > 1 else 'its'} "
                         f"start is shown: part='N-N' reads up to {SOURCE_PART_MAX_CHARS:,} of one.")
        if stopped:
            notes.append(f"At most {SOURCE_PART_MAX_CHARS:,} characters a read: the first group "
                         f"stops at line {stopped - 1}, and part='{stopped}-{stop_end}' reads "
                         f"the rest of it.")
        if dropped:
            notes.append(f"{dropped} more group(s) of hits went past {SOURCE_PART_MAX_CHARS:,} "
                         f"characters: a longer find text narrows them.")
        if notes:
            out["note"] = " ".join(notes)
        return out
    defs, _parsed = _source_defs(lines)
    if p.lower().startswith("fn:"):
        p = p[3:].strip()          # a function or class by name, even 'Outline'
    hit = next((d for d in defs if d[2].lower() == p.lower()), None)
    if hit is None:
        import difflib
        names = [d[2] for d in defs]
        close = difflib.get_close_matches(p.lower(), [n.lower() for n in names], n=6, cutoff=0.5)
        shown = [next(n for n in names if n.lower() == c) for c in close]
        raise VoiceKitError(
            "part is 'outline', 'N-M' (lines), 'find:<text>' or the name of a function or "
            "class in the file ('fn:<name>' for one named like a part word), and no "
            "top-level function or class has that name."
            + (f" Close: {', '.join(shown)}." if shown else
               " part='outline' lists them." if names else " The file defines none."))
    a, b = hit[0], hit[1]
    while a > 1 and lines[a - 2].strip().startswith(";"):
        a -= 1                     # its comment block, directly above
    code, last, cut = _capped_lines(lines, a, b)
    out.update({"start_line": a, "end_line": last, "code": code})
    note = _capped_note(lines, a, last, b, cut)
    if note:
        out["note"] = note
    return out


def _require_module(name: str, verb: str, *, changing: bool) -> tuple[str, str, Path]:
    """(phrase, base, module file) of an EXISTING hotkey module, refusing
    VoiceKit's own files in hotkeys\\ and naming what the name is instead
    when there's no such module. changing: the caller rewrites it
    (_lookup_name's rule)."""
    def is_mod(b: str) -> bool:
        return b.lower() not in RESERVED_MODULE_BASES and _module_file(b).exists()

    act = {"edited": "edit", "changed": "update", "enabled": "enable"}.get(verb, verb)
    by_phrase = [] if changing else _phrase_module(name, is_mod)
    if by_phrase:
        # A read: the module whose Voice Access phrase is the name as given
        # (as press_hotkey and run_automation read it), when nothing has
        # that name of its own.
        return space_out(by_phrase), by_phrase, _module_file(by_phrase)
    phrase, base = _lookup_name(name, is_mod, changing=changing, verb=act, module_tool=True)
    if base.lower() in RESERVED_MODULE_BASES:
        raise VoiceKitError(
            f"'{base}' is one of VoiceKit's own files in hotkeys\\ (Snippets.ahk holds "
            f"every snippet you have), not a module, and can't be {verb} this way.")
    module = _module_file(base)
    if not module.exists():
        note = _phrase_module_note(name, act) if changing else ""
        raise VoiceKitError(f"No hotkey module '{_given(name)}' — list_automations shows "
                            f"what exists.{_near_miss(base, 'hotkey_module')}"
                            + (f" {note}" if note else ""))
    return phrase, base, module


def _phrase_module(name: str, is_mod) -> str:
    """For a READ of a hotkey module: the one module whose bridge-map phrase
    is `name` as given, when nothing is named `name` itself
    (_exists_as_anything) — else "". The precedence press_hotkey and
    run_automation share: a name's own automation first, then a module's
    voice phrase, then the name without 'open '."""
    n = _given(name)
    if not n or _exists_as_anything(n):
        return ""
    try:
        if is_mod(_as_given(n)[1]):
            return ""
    except VoiceKitError:
        pass
    mods = [m for m in _modules_by_phrase(n) if is_mod(m)]
    return mods[0] if len(mods) == 1 else ""


def _was_parked(rel: str) -> bool:
    return rel.lower() in [m.lower() for m in index_modules()["quarantined"]]


def _undo_if_parked(rel: str, snap: _FileSnapshot, was_parked: bool,
                    added_index: bool = False, added_map: bool = False,
                    hint: str = _CLASH_HINT) -> None:
    """If the reload just parked `rel` — it loads alone but not inside the
    master — put everything back and raise. The files get their exact
    previous bytes (a brand-new one is removed), registry lines this call
    added are removed again, and a module that was live before is switched
    back on and reloaded — so the user ends up where they started instead of
    with a module that silently stopped working."""
    reason = _parked_reason(rel)
    if reason is None:
        return
    snap.restore()
    _unbank(snap)                  # the change didn't stay: neither does its version
    if added_map:
        _remove_matching_lines(_bridge_map_file(), lambda ln: _map_line_targets(ln, rel))
    if added_index:
        _remove_matching_lines(_hotkeys_index(), lambda ln: _include_targets(ln, rel))
        what = ("nothing was kept" if not (REPO_ROOT / rel).exists()
                else "the previous version was put back")
    elif not was_parked:
        _uncomment_include(rel)
        st = _reload_status()
        if st == "reloaded" and _parked_reason(rel) is not None:
            # The restored version was parked as well, so the clash is with
            # some OTHER file — the module stays off until that is fixed.
            what = ("the previous version was put back, but VoiceKit wouldn't load "
                    "with that either, so it is turned off for now (the clash is "
                    "with another file)")
        elif st == "reloaded":
            what = "the previous version was put back and VoiceKit reloaded with it"
        else:
            what = "the previous version was put back"
    else:
        what = "the previous version was put back (it stays turned off, as it was before)"
    raise _clash_error(rel, reason, what, hint)


def _also_parked_note(rel: str) -> str:
    """Other modules the last reload turned off — possibly because they clash
    with the one just written (AutoHotkey blames whichever of two clashing
    definitions it meets SECOND, which need not be the new one)."""
    others = [r for r in _LAST_PARKED if r != rel.lower()]
    if not others:
        return ""
    return (f" Note: that reload also turned off {', '.join(others)} because VoiceKit "
            f"wouldn't load with it — if that started with this change, the two may "
            f"define the same function or hotkey.")


def _isolated_news(base: str) -> str:
    """What a reply about an isolated body change must say, or "": a body
    runs fresh on every press, so a change is live without a reload — unless
    its key binding is not loaded. (VoiceKit not running is said by the
    health block server._guard attaches.)"""
    off = _module_wiring(base).get("not_loaded")
    return f"The code is saved, but the key does nothing yet: {off}." if off else ""


def _module_wiring(base: str, active: list | None = None,
                   parked: list | None = None, combos: dict | None = None) -> dict:
    """What is missing for hotkeys\\<base>.ahk to work as a hotkey, as reply
    fields, or {} when it is wired in. not_loaded: VoiceKit doesn't load it
    (its #Include is missing from hotkeys\\_index.ahk, or commented out by a
    quarantine), so its key does nothing. unregistered: it loads, but
    bridge-map.txt has no line for it, so press_hotkey and the home window
    don't know its key. `active` / `parked` (lowercased rels) and `combos`
    (lowercased rel -> map entry) save re-reading the files per module."""
    rel = f"hotkeys\\{base}.ahk".lower()
    if active is None or parked is None:
        mods = index_modules()
        active = [m.lower() for m in mods["active"]]
        parked = [m.lower() for m in mods["quarantined"]]
    if combos is None:
        combos = {e["file"].lower(): e for e in get_bridge_map()["entries"]}
    if rel in parked:
        return {"not_loaded": "turned off after a failed load (commented out in "
                              "hotkeys\\_index.ahk)"}
    if rel not in active:
        return {"not_loaded": "not in hotkeys\\_index.ahk"}
    if rel not in combos:
        return {"unregistered": "no line in bridge-map.txt"}
    return {}


def _hotkey_module_files() -> list:
    """The hotkey module files under hotkeys\\ (sorted): not VoiceKit's own
    files or their shipped defaults, not a companion (list_automations folds
    those into their automation)."""
    out = []
    for f in sorted((REPO_ROOT / "hotkeys").glob("*.ahk")):
        low = f.stem.lower()
        if low in ("_index", "snippets") or low.endswith(".default"):
            continue
        if f.name.lower().endswith(COMPANION_SUFFIX):
            continue
        out.append(f)
    return out


def unwired_modules_problem(cap: int = 10) -> str:
    """One sentence naming the hotkey modules that are not loaded or not
    registered (_module_wiring, as list_automations reports them per module),
    and those whose lines remain with the file gone
    (missing_module_files_problem): the first `cap` names of each and a
    count; "" when every module is wired in or the files can't be read."""
    try:
        mods = index_modules()
        active = [m.lower() for m in mods["active"]]
        parked = [m.lower() for m in mods["quarantined"]]
        combos = {e["file"].lower(): e for e in get_bridge_map()["entries"]}
        off, unreg = [], []
        for f in _hotkey_module_files():
            w = _module_wiring(f.stem, active, parked, combos)
            if "not_loaded" in w:
                off.append(f.stem)
            elif "unregistered" in w:
                unreg.append(f.stem)
    except (OSError, ValueError, KeyError):
        return ""

    def names(xs: list) -> str:
        more = f" and {len(xs) - cap} more" if len(xs) > cap else ""
        return ", ".join(xs[:cap]) + more
    parts = []
    if off:
        parts.append(f"{len(off)} hotkey module(s) VoiceKit doesn't load, so their keys do "
                     f"nothing: {names(off)}.")
    if unreg:
        parts.append(f"{len(unreg)} hotkey module(s) load but have no bridge-map.txt line "
                     f"(press_hotkey can't find their key): {names(unreg)}.")
    if parts:
        parts.append("read_hotkey_module(name) says how to wire one in.")
    gone = missing_module_files_problem(cap)
    if gone:
        parts.append(gone)
    return " ".join(parts)


def missing_module_files_problem(cap: int = 10) -> str:
    """One sentence naming the hotkey modules whose hotkeys\\_index.ahk
    #Include or bridge-map.txt line is still there while the file is gone
    (until the next reload parks the include, the key points at nothing):
    the first `cap` names and a count; "" when there are none or the files
    can't be read. server_info's problems and list_automations' note carry
    it."""
    try:
        mods = index_modules()
        rels = list(mods["active"]) + [e["file"] for e in get_bridge_map()["entries"]]
        gone: list = []
        for rel in rels:
            stem = Path(rel.replace("\\", "/")).stem
            if stem and stem not in gone and not _repo_rel(rel).exists():
                gone.append(stem)
    except (OSError, ValueError, KeyError):
        return ""
    if not gone:
        return ""
    more = f" and {len(gone) - cap} more" if len(gone) > cap else ""
    return (f"{len(gone)} hotkey module(s) are still listed in hotkeys\\_index.ahk or "
            f"bridge-map.txt but their file is gone (file missing): "
            f"{', '.join(gone[:cap])}{more}. delete_automation(name, type='hotkey_module') "
            f"removes the lines.")


# The fix read_hotkey_module offers for a module that isn't wired in.
_REWIRE_HINT = ("To wire it in: create_hotkey_module with this name and the code below "
                "its generated header (it keeps a registered key, or takes a free one), "
                "then pair the key in Voice Access.")


def _reload_reply(rl: dict, note: str = "") -> dict:
    """A reload's reply fields: reload_status, and the reload sentence in
    `note` only when it is news (anything but a reload that worked) — the
    status already says 'reloaded'. `note` is what the caller adds."""
    out = {"reload_status": rl["reload_status"]}
    text = note if rl["reload_status"] == "reloaded" else (rl["reload_note"] + " " + note)
    if text.strip():
        out["note"] = text.strip()
    return out


def read_hotkey_module(name: str, previous: bool = False, version: str | None = None,
                       part: str | None = None) -> dict:
    """The current code of a hotkey module, so it can be edited rather than
    rewritten from memory. Returns the body for an isolated module (the half
    that holds the steps) and the module file itself otherwise.

    version='list' lists the saved versions (every edit, update and replace
    keeps the file it overwrote, the last VERSIONS_KEEP, in
    logs\\module-backups\\<Base>\\); 'previous' or an id returns one, which
    update_hotkey_module(restore=...) puts back. previous=True is
    version='previous' (the parameter of before 2026-12-23). part= reads a
    piece of the file (_source_part); body_sha256 stays the whole file's.
    version='draft' reads the module's draft (C1) with its draft_sha256; a
    normal read says has_draft when there is one."""
    phrase, base, module = _require_module(name, "read", changing=False)
    base = _disk_base(module, base)          # the file's own spelling
    module = _module_file(base)
    if previous and not version:
        version = "previous"
    draft = _draft_file(base)
    if str(version or "").strip().lower() == "draft":
        # The draft (C1): its own hash, which draft=True edits check.
        if not draft.exists():
            raise VoiceKitError(f"'{space_out(base)}' has no draft: draft=True on "
                                f"edit_hotkey_module / update_hotkey_module writes one.")
        text = _read_text_any(draft)
        out = {"name": space_out(base), "file": str(draft)}
        if part:
            out.update(_source_part(text, part))
        else:
            out["body"] = text
        out["draft_sha256"] = _text_sha256(text)
        return out
    if version:
        return _version_reply(_MODULE_BACKUPS, base, version, "body", "update_hotkey_module",
                              part)
    body_file = REPO_ROOT / _body_rel(base)
    isolated = body_file.exists()
    src = body_file if isolated else module
    body = _read_text_any(src)
    key = _module_bridge_key(base)
    out = {"name": space_out(base)}
    if base != space_out(base).replace(" ", ""):
        out["base"] = base
    # isolated: this is the body, run in its own process (hotkeys\<Base>.ahk
    # only binds the key); in-process (False): the module file VoiceKit loads.
    out.update({"isolated": isolated, "file": str(src)})
    if isolated and draft.exists():
        out["has_draft"] = True       # read it with version='draft'
    if key:
        out["bridge_key"] = f"Ctrl+Alt+Shift+{key}"
    wiring = _module_wiring(base)
    if wiring:
        out.update(wiring)
        out["note"] = ("Its key does nothing now. " if "not_loaded" in wiring else "") \
            + _REWIRE_HINT
    if part:
        got = _source_part(body, part)
        if "note" in got and out.get("note"):
            got["note"] = out["note"] + " " + got["note"]     # the wiring note stays
        out.update(got)
    else:
        out["body"] = body
    # Pass back as expected_sha256 to edit/update: refused if it changed since.
    # Always the WHOLE file's, a part read included.
    out["body_sha256"] = _text_sha256(body)
    return out


@_phrase_form_create(lambda b: _module_file(b).exists(), say=False, strip=False,
                     kind="hotkey_module", replaces="hotkey_module")
@_serialized
def create_hotkey_module(name: str, ahk_body: str | None = None,
                         isolate: bool = True, key: str | None = None,
                         draft: bool = False) -> dict:
    """Create — or REPLACE — an always-on hotkey module.

    Replacing in place mirrors create_workflow, deliberately: a module used to
    be un-overwritable, so changing one meant delete-then-recreate. That cost
    more than inventing a new name, which is how a session ends up with five
    near-identical throwaway modules.

    A replace KEEPS the module's existing Ctrl+Alt+Shift key. That key is
    paired to a Voice Access shortcut by hand and there is no API to re-pair
    it, so reallocating would silently break the user's voice trigger.

    `key` asks for a specific one instead of taking whatever comes next off
    the pool; it must be free, and it is only honoured when creating.

    draft=True (C1): ahk_body goes into the module's DRAFT, which no press
    runs. A new module is wired in as usual with a placeholder body that says
    it isn't switched on yet; an existing isolated module keeps its body, its
    wiring and VoiceKit as they are (no reload)."""
    _no_tokens(ahk_body, "ahk_body")
    _lint_saved_code(ahk_body, "ahk_body")
    phrase, base = _require_name(name)
    if base.lower() in RESERVED_MODULE_BASES:
        raise VoiceKitError(
            f"'{base}' is one of VoiceKit's own files in hotkeys\\ and can't be used as "
            f"a module name — hotkeys\\Snippets.ahk holds every snippet you have, and "
            f"_index.ahk is the module manifest. Pick another name.")
    module = _module_file(base)
    body_file = REPO_ROOT / _body_rel(base)
    replacing = module.exists()
    if draft and not isolate:
        raise VoiceKitError("A draft is for an isolated module (isolate=True): an in-process "
                            "module's code is part of VoiceKit itself, so there is nothing "
                            "to try it in apart from the real thing.")
    if replacing and not isolate and _draft_file(base).exists():
        # An in-process module has no draft: the replace would have deleted
        # this one with no copy (review 2026-12-23).
        raise VoiceKitError(
            f"Refused: '{space_out(base)}' has a draft that was never switched in, and an "
            f"in-process module (isolate=False) can't keep one. Switch it in "
            f"(enable_module(name)) or throw it away (enable_module(name, discard=True)) "
            f"first. Nothing was changed.")
    if draft and replacing:
        return _create_module_draft(phrase, _disk_base(module, base), ahk_body)

    wanted = normalize_bridge_key(key) if key else ""
    # Reuse the registered key on a replace; only a genuinely new module draws
    # from the pool.
    key = _module_bridge_key(base) if replacing else ""
    registered = bool(key)
    if registered and wanted and wanted != key:
        # Moving an existing module to another key would strand the Voice
        # Access shortcut that was paired to the old one by hand.
        raise VoiceKitError(
            f"'{base}' already answers to Ctrl+Alt+Shift+{key}, and replacing it keeps "
            f"that key so the Voice Access pairing keeps working. To move it to "
            f"Ctrl+Alt+Shift+{wanted}, delete the module and create it again — then "
            f"re-pair the phrase in Voice Access.")
    if not key:
        if wanted:
            if wanted in _used_bridge_keys():
                taken = next((e["phrase"] for e in get_bridge_map()["entries"]
                              if e["combo"].rsplit("+", 1)[-1].upper() == wanted),
                             "a commented-out line in bridge-map.txt")
                free = get_bridge_map()["free_keys"]
                raise VoiceKitError(
                    f"Ctrl+Alt+Shift+{wanted} is already taken (by '{taken}'). "
                    f"Free right now: {', '.join(free) if free else '(none)'}.")
            key = wanted
        else:
            key = allocate_bridge_key()
            if key is None:
                raise VoiceKitError(f"No free bridge keys left (all {len(BRIDGE_POOL)} used). "
                                    "Retire one in bridge-map.txt first.")

    rel = f"hotkeys\\{base}.ahk"
    was_parked = _was_parked(rel)
    # The file a replace overwrites is kept as a saved version BEFORE the swap
    # (_banker), tagged with its kind: the body of an isolated module, else
    # the in-process module file.
    was_isolated = body_file.exists()
    bank = (_banker(_MODULE_BACKUPS, base, "previous_body", (body_file, "body"),
                    (module, "module")) if replacing else None)
    # Load-checked as copies and only then moved into place (_swap_validated_all
    # — a REPLACE rewrites a module that is live and may be pressed during the
    # check; Karbon File feedback item 6), so a failure changes nothing. The
    # launcher is what the MASTER loads, so its check protects every hotkey.
    # The body runs in its own process, where a mistake costs that process and
    # nothing else — its check is there to TELL the caller now, instead of a
    # load-error dialog on the first key press in a process nobody is watching
    # (and before _Common's error logging exists).
    if isolate:
        body_file.parent.mkdir(parents=True, exist_ok=True)
        written = _hotkey_body_content(phrase, base, key, ahk_body)
        steps_msg = ("The steps failed to load, so nothing was changed (they run in their own "
                     "process, so this could never have hurt VoiceKit — this check just tells "
                     "you now rather than on the first key press):")
        items = [(module, _hotkey_launcher_content(phrase, base, key),
                  "The generated module failed to load, so nothing was changed:")]
        steps_file = body_file
        if draft:
            # A new module as a draft: the key runs a placeholder until
            # enable_module, and the code goes into the draft.
            items.append((body_file, _hotkey_body_content(
                phrase, base, key, _draft_placeholder(phrase, base)),
                "The generated module failed to load, so nothing was changed:"))
            steps_file = _draft_file(base)
        items.append((steps_file, written, steps_msg))
        try:
            snap = _swap_validated_all(items, bank=bank)
        except VoiceKitError as e:
            raise VoiceKitError(_body_line_note(str(e), steps_file, written, ahk_body)) from None
    else:
        written = _hotkey_content(phrase, key, ahk_body)
        snap = _swap_validated_all(
            [(module, written, "The generated module failed to load, so nothing was changed:")],
            also=(body_file, _draft_file(base)), provided=_master_provided(exclude=module),
            bank=bank)
        # An isolate=False rewrite of a previously isolated module orphans its
        # body (and a draft of it).
        if body_file.exists():
            body_file.unlink()
        _draft_file(base).unlink(missing_ok=True)

    # Wire it in only where it isn't already — a replace must never append a
    # second #Include or a second bridge-map line.
    listed = [m.lower() for m in index_modules()["active"]]
    unparked = added_index = False
    if was_parked:
        unparked = _uncomment_include(rel)
    elif rel.lower() not in listed:
        _append(_hotkeys_index(), f'\n#Include "%A_ScriptDir%\\{rel}"')
        added_index = True
    if not registered:
        _append(_bridge_map_file(), f"Ctrl+Alt+Shift+{key}|{phrase}|{rel}|{_today()}\n")

    rl = _reload_outcome("the hotkey")
    _undo_if_parked(rel, snap, was_parked, added_index=added_index, added_map=not registered)
    prev = None
    if replacing:
        prev = snap.prev(body_file)
        prev = prev if prev is not None else snap.prev(module)
    switched = replacing and was_isolated != bool(isolate)
    # A replace says which code it replaced with which (the read tools' hash).
    replaced = (f" | replaced {_sha_change(_decode_any(prev), written)}" if prev is not None
                else " | replaced") if replacing else ""
    log(f"hotkey | {phrase} | Ctrl+Alt+Shift+{key} | {rel}"
        + (" | isolated" if isolate else "") + (" | draft" if draft else "") + replaced)
    note = ("Its key runs a placeholder until the draft is switched in. " + _DRAFT_NOTE
            if draft else "")
    if switched:
        # The old file was the other kind: no restore puts it back into the
        # new one (_restore_kind_check), so the note doesn't promise one.
        old = "isolated body" if was_isolated else "in-process module file"
        note = ("Replaced in place on the same key, so the Voice Access pairing still "
                f"works. The old {old} is a saved version "
                "(read_hotkey_module(name, version='previous')); to go back to it, "
                f"recreate with isolate={'True' if was_isolated else 'False'}.")
    elif replacing:
        note = ("Replaced in place on the same key, so the Voice Access pairing still "
                "works; update_hotkey_module(name, restore='previous') puts the old "
                "version back.")
    if unparked:
        note += (" Its #Include had been commented out (quarantined after a failed "
                 "load) and is switched back on.")
    note += _also_parked_note(rel)
    # What the caller needs next: the key, what the user must do in Voice
    # Access (a new module only — a replace keeps the pairing), and the hash
    # for a first edit (what read_hotkey_module would report).
    out = {"bridge_key": f"Ctrl+Alt+Shift+{key}"}
    if replacing:
        out["replaced"] = True
    else:
        out["voice_pairing"] = [
            'Say "show voice shortcuts", then create a new shortcut.',
            f"When I say: {phrase}",
            f"Action: press keys Ctrl + Alt + Shift + {key}",
            VOICE_PHRASE_LATER,
        ]
    out["draft_sha256" if draft else "body_sha256"] = _text_sha256(written)
    out.update(snap.banked)
    # An in-process module's code sits in its hotkey block: lint the file as
    # saved (line numbers are the module file's, what read_hotkey_module shows).
    out.update(_lint_reply(ahk_body if isolate else written))
    out.update(_reload_reply(rl, note))
    return out


# The exit code of a draft-only module's placeholder body: not 0, so a
# workflow's module step stops ("Module '...' failed (exit code 4)") instead of
# carrying on as if the module had done its work (review 2026-12-23).
DRAFT_PLACEHOLDER_EXIT = 4


def _draft_placeholder(phrase: str, base: str) -> str:
    """The steps of a module created as a draft, until enable_module: say it
    isn't switched on yet and end with DRAFT_PLACEHOLDER_EXIT. It first
    removes the last-run line BodySingleInstance just wrote, so the
    placeholder never reads as the module's last real run (its draft has
    never run for real)."""
    say = phrase.replace("`", "``").replace('"', '`"')
    return (f'try FileDelete(BodyLastRunFile("{base}"))\n'
            f'VkFinish("\'{say}\' isn\'t switched on yet: its code is still being tested.", '
            f', , {DRAFT_PLACEHOLDER_EXIT})')


def _create_module_draft(phrase: str, base: str, ahk_body: str | None) -> dict:
    """create_hotkey_module(draft=True) of an existing isolated module: the
    re-wrapped ahk_body becomes its draft; the body, the wiring and the
    running VoiceKit are left alone."""
    _require_draftable(base)
    key = _module_bridge_key(base)
    if not key:
        raise VoiceKitError(
            f"'{space_out(base)}' has no key in bridge-map.txt, so a draft's header couldn't "
            f"name one: create it without draft first (that wires a key in).")
    target = _draft_file(base)
    written = _hotkey_body_content(phrase, base, key, ahk_body)
    old = _read_text_any(target) if target.exists() else None
    try:
        _swap_validated(target, written,
                        "The draft failed to load, so nothing was changed (the live body is "
                        "untouched):", against=old, read_tool="read_hotkey_module(version='draft')")
    except VoiceKitError as e:
        raise VoiceKitError(_body_line_note(str(e), target, written, ahk_body)) from None
    log(f"hotkey draft | {phrase} | {target.name} | "
        + (_sha_change(old, written) if old is not None else _text_sha256(written)[:12]))
    out = {"bridge_key": f"Ctrl+Alt+Shift+{key}", "draft_sha256": _text_sha256(written)}
    out.update(_lint_reply(ahk_body))
    out["note"] = ("The draft replaced the one before it. " if old is not None else "") \
        + _DRAFT_NOTE
    return out


def _body_line_note(msg: str, file: Path, written: str, ahk_body: str | None) -> str:
    """A load error in a file made from ahk_body names a line of the
    GENERATED file, which starts with a header (_hotkey_body_content,
    _launch_content); add the matching line of the caller's ahk_body
    (unchanged when the error names no line inside it). The generator puts
    ahk_body, or ahk_body without its leading/trailing newlines, at the end."""
    if not (ahk_body or "").strip():
        return msg
    inserted, lead = ahk_body, 0
    if not written.endswith(inserted + "\n"):
        inserted = ahk_body.strip("\n")
        lead = len(ahk_body) - len(ahk_body.lstrip("\n"))
        if not written.endswith(inserted + "\n"):
            return msg
    offset = written[: len(written) - len(inserted) - 1].count("\n") - lead
    m = re.search(re.escape(file.name) + r" \((\d+)\) : ==>", msg)
    if not m:
        return msg
    n = int(m.group(1)) - offset
    if not 0 < n <= ahk_body.count("\n") + 1:
        return msg
    return f"{msg}\nThat is line {n} of your ahk_body (the generated header is {offset} lines)."


# create_hotkey_module's voice_pairing, last step: the spoken phrase can change
# later without touching the key (a name Voice Access keeps mishearing).
VOICE_PHRASE_LATER = ("To change the phrase later, edit it in \"show voice shortcuts\" (or add "
                      "a second one on the same keys); the key and module stay.")


# ---------------------------------------------------------------------------
# A static check for code the MCP SAVES (Karbon File feedback item 11): an
# assignment of a string or number to `base`. base is every object's
# PROTOTYPE, not a free property, and it loads clean — measured 2026-10-14,
# AutoHotkey 2.0 run time: `o.base := "text"` throws TypeError "Expected an
# Object but got a String." (an Integer / an empty string likewise), and an
# object literal `{kind: "x", base: "y"}` throws ValueError "Invalid base.".
# `o.base := someObject` is legal (that is what base is for) and never
# flagged; Map keys (`m["base"]`) are unaffected.
# ---------------------------------------------------------------------------
_STR_LIT_RE = re.compile(r'"(?:`.|[^"`])*"|\'(?:`.|[^\'`])*\'')
_BASE_DOT_RE = re.compile(r"(?i)\.base\s*:=\s*(?:[\"']|[-+]?\.?\d)")
_BASE_LIT_RE = re.compile(r"(?i)(?:^|[{,])\s*base\s*:(?![=:])\s*(?:[\"']|[-+]?\.?\d)")
BASE_RUNTIME_RE = re.compile(r"Expected an Object but got (?:a String|an Integer|a Float|"
                             r"an empty string)|Invalid base\.")


def _code_lines(code: str):
    """(line number, code part) of every line outside a comment, with string
    literals emptied — what a static check should look at. A continuation
    section ('(' [options] alone on a line, through the line starting ')') is
    skipped whole: in a body it is almost always TEXT — a JS or JSON snippet
    for a browser, HTML — where 'base: "x"' is data, not AutoHotkey."""
    in_block = in_cont = False
    for n, line in enumerate((code or "").replace("\r\n", "\n").split("\n"), 1):
        s = line.strip()
        if in_cont:
            if s.startswith(")"):
                in_cont = False
            continue
        if in_block:
            if s.startswith("*/") or s.endswith("*/"):
                in_block = False
            continue
        if s.startswith("(") and ")" not in s:
            in_cont = True
            continue
        if s.startswith("/*"):
            in_block = not s.endswith("*/") or len(s) < 4
            continue
        if not s or s.startswith(";"):
            continue
        bare = _STR_LIT_RE.sub('""', line)
        bare = re.split(r"(?:^|\s);", bare, maxsplit=1)[0]
        yield n, bare


def _base_assignments(code: str) -> list[tuple[int, str]]:
    """(line number, the line) of each string/number assigned to `base`."""
    lines = (code or "").replace("\r\n", "\n").split("\n")
    return [(n, lines[n - 1].strip()) for n, bare in _code_lines(code)
            if _BASE_DOT_RE.search(bare) or _BASE_LIT_RE.search(bare)]


def _lint_saved_code(code: str | None, what: str, before: str | None = None) -> None:
    """Refuse code that assigns a string/number to `base` (see above). With
    `before` (the file as it was), only lines it did not already have count —
    an edit is never blocked by a line it didn't write."""
    hits = _base_assignments(code or "")
    if before is not None and hits:
        old = [ln for _n, ln in _base_assignments(before)]
        fresh = []
        for n, ln in hits:
            if ln in old:
                old.remove(ln)
            else:
                fresh.append((n, ln))
        hits = fresh
    if not hits:
        return
    n, ln = hits[0]
    more = f" (and {len(hits) - 1} more line{'s' if len(hits) > 2 else ''})" if len(hits) > 1 else ""
    raise VoiceKitError(
        f"Refused before saving: line {n} of {what} assigns a value to 'base'{more}: {ln}\n"
        f"In AutoHotkey v2, base is every object's prototype, not a property you can "
        f"name — it only accepts an object. This loads fine and then fails when it runs "
        f"(\"Expected an Object but got a String.\", or \"Invalid base.\" in an object "
        f"literal). Rename the field (e.g. baseName, module). Nothing was changed.")


# ---------------------------------------------------------------------------
# Advisory lint for saved code (E12, 2026-12-23: three lost runs in one
# session came from traps a reading of the text can decide). Never a
# refusal: the reply's `warnings` lists what it found, and an edit or update
# reports only what the file before it did not already have. Rules (b) and
# (d) are ones AutoHotkey itself fails at RUN time on 2.0; (a) runs, but two
# spellings of one variable are almost always a slip (measured 2026-12-23,
# 2.0.26): inside a function — or a hotkey's braced block, which runs as one
# (_LINT_HOTKEY_RE) — a name that is assigned is a local variable,
# so `s := S(v)` reads the unset local ("This local variable has not been
# assigned a value", Extra 's'), `gui := Gui()` likewise, and a parameter
# `max` makes `Max(max, 2)` call the number ('has no method named "Call"').
#   (b) a local (parameter, assigned, for / catch variable) that the same
#       function also CALLS by its name, where that name is a function or
#       class (the file's, its includes', VoiceKit's libraries', a built-in);
#   (a) two spellings that differ only in case, both assigned in one
#       function (rb := ... / rB := ...): one variable, names ignore case;
#   (d) base: in an object literal with a value that isn't a string or a
#       number (those are refused, _lint_saved_code) — unless it names a
#       Prototype, which is what base is for.
# A function with a bare `global` line (everything global) is skipped, a
# name it declares global is not a local, and a local assigned a function
# object (a fat arrow, Func(), .Bind(), ObjBindMethod) is meant to be called.
# Not a rule: a local merely NAMED like a built-in (type, count) — legal and
# common; only the call is a bug, and (b) is that.
# ---------------------------------------------------------------------------
LINT_MAX = 5
_LINT_CALL_RE = re.compile(r"(?<![\w.%])([A-Za-z_]\w*)\s*\(")
_LINT_FUNC_VALUE_RE = re.compile(r"=>|\bFunc\(|\.Bind\(|\bObjBindMethod\(|\bCallbackCreate\(",
                                 re.IGNORECASE)
_LINT_DECL_RE = re.compile(r"^\s*(global|local|static)\b(.*)$", re.IGNORECASE)
_LINT_FOR_RE = re.compile(r"^\s*for\s+([\w \t,]+?)\s+in\b", re.IGNORECASE)
_LINT_CATCH_RE = re.compile(r"\bcatch\b[^{]*?\bas\s+([A-Za-z_]\w*)", re.IGNORECASE)
_LINT_BASE_RE = re.compile(r"(?i)(?:^|[{,])\s*base\s*:(?![=:])\s*([^,}\s][^,}]*)")
_LINT_LIB_DEFS: dict = {}
# A hotkey with a braced block ('^!+K:: {', or '{' alone on the next line):
# AutoHotkey runs the block as a function (ThisHotkey its parameter), so its
# names are local like a function's (review 2026-12-23: an in-process
# module, all of whose code is in one, got no warnings). A hotstring
# (':*:abc::') starts with ':' and is not one.
_LINT_HOTKEY_RE = re.compile(r"^\s*([^\s:;'\"{}()=,][^:;'\"{}()=]*?)\s*::\s*(\{)?\s*$")


def _lint_known_functions(own: list[str], path: Path | None) -> set:
    """Lowercased names that are functions or classes for code saved at
    `path`: its own definitions, its #Include chain (when it is on disk),
    VoiceKit's libraries and AutoHotkey's built-ins."""
    names = {n.lower() for n in own} | set(AHK_BUILTINS)
    libs = [REPO_ROOT / "lib" / f for f in ("_Common.ahk", "Browser.ahk", "ExplorerSel.ahk",
                                            "Workflow.ahk", "Excel.ahk")]
    for p in libs + ([path] if path is not None else []):
        try:
            if p.exists():
                key = (str(p).lower(), p.stat().st_mtime)
                if key not in _LINT_LIB_DEFS:
                    _LINT_LIB_DEFS[key] = set(ahk_defs_in_chain(p))
                names |= _LINT_LIB_DEFS[key]
        except (OSError, ValueError, RecursionError):
            continue
    return names


def _lint_scopes(code: str) -> tuple[list[dict], list[str]]:
    """The functions and methods of `code`, each {name, line, params, lines
    [(n, bare)]} (a nested function is a scope of its own, and its lines are
    not its parent's), and the names of the top-level functions."""
    raw = (code or "").replace("\r\n", "\n").split("\n")
    bare = [""] * len(raw)
    for n, b in _code_lines(code or ""):
        bare[n - 1] = b
    # A method may be static; the signature scan wants the name first.
    detect = [re.sub(r"(?i)^(\s*)static\s+(?=[A-Za-z_]\w*\()", r"\1", ln) for ln in raw]
    scopes: list[dict] = []
    stack: list[dict] = []
    top: list[str] = []
    classes: list[int] = []        # the depth each open class body started at
    depth = 0
    i = 0
    while i < len(raw):
        b = bare[i]
        if not b.strip():
            i += 1
            continue
        kind = None
        m = _SNIP_DEF_START_RE.match(detect[i])
        if m and m.group(1).lower() not in _AHK_KEYWORDS:
            try:
                kind = _ahk_def_kind(detect, i)
            except IndexError:
                kind = None
        if kind:
            k_kind, last, _rest = kind
            sig = " ".join(_ahk_code_only(detect[j]) for j in range(i, last + 1))
            inner = sig[sig.index("(") + 1:]
            params = re.findall(r"(?:^|,)\s*(?:&|ByRef\s+)?([A-Za-z_]\w*)", inner.split(")")[0]
                                if ")" in inner else inner)
            sc = {"name": m.group(1), "line": i + 1, "params": params, "lines": [],
                  "depth": depth}
            if not stack and not (classes and depth > classes[-1]):
                top.append(m.group(1))         # not a method
            scopes.append(sc)
            after = " ".join(bare[j] for j in range(i, last + 1))
            after = after[after.find(")") + 1:] if ")" in after else ""
            if k_kind == "arrow":
                sc["lines"].append((i + 1, after))
                i = last + 1
                continue
            stack.append(sc)
            for j in range(i, last + 1):
                depth += bare[j].count("{") - bare[j].count("}")
            sc["lines"].append((i + 1, after))
            if depth <= sc["depth"] and "{" in after:
                stack.pop()               # a one-line braced body
            i = last + 1
            continue
        hk = None if stack else _LINT_HOTKEY_RE.match(b)
        if hk:
            j = i
            if not hk.group(2):
                j = i + 1
                while j < len(raw) and not bare[j].strip():
                    j += 1
                if j >= len(raw) or bare[j].strip() != "{":
                    j = -1                 # a one-line hotkey: no scope of its own
            if j >= 0:
                key = hk.group(1).strip()
                sc = {"name": key, "where": f"the {key} hotkey", "line": i + 1,
                      "params": ["ThisHotkey"], "lines": [], "depth": depth}
                scopes.append(sc)
                stack.append(sc)
                for k in range(i, j + 1):
                    depth += bare[k].count("{") - bare[k].count("}")
                i = j + 1
                continue
        if stack:
            stack[-1]["lines"].append((i + 1, b))
        elif _SNIP_CLASS_RE.match(b):
            classes.append(depth)              # its methods are not top-level names
        depth += b.count("{") - b.count("}")
        while stack and depth <= stack[-1]["depth"]:
            stack.pop()
        while classes and depth <= classes[-1] and "}" in b:
            classes.pop()
        i += 1
    return scopes, top


def _lint_findings(code: str, path: Path | None = None) -> list[tuple[str, str, str, str]]:
    """[(rule, function, name, sentence)] for `code` (see the rules above)."""
    scopes, top = _lint_scopes(code)
    known = None
    out: list = []
    for sc in scopes:
        fn = sc["name"]
        where = sc.get("where") or f"{fn}()"
        assigned: dict = {}            # lower -> [(spelling, line, rhs)]
        globals_: set = set()
        assume_global = False
        calls: dict = {}               # lower -> (spelling, line)
        for p in sc["params"]:
            assigned.setdefault(p.lower(), []).append((p, sc["line"], "", True))
        for n, b in sc["lines"]:
            d = _LINT_DECL_RE.match(b)
            if d:
                names = re.findall(r"(?:^|,)\s*([A-Za-z_]\w*)", d.group(2))
                if d.group(1).lower() == "global":
                    if not d.group(2).strip():
                        assume_global = True
                    globals_ |= {x.lower() for x in names}
                else:
                    for x in names:
                        assigned.setdefault(x.lower(), []).append((x, n, d.group(2), False))
            for mm in _SNIP_ASSIGN_RE.finditer(b):
                nm = mm.group(1)
                if nm.lower() in _AHK_KEYWORDS:
                    continue
                assigned.setdefault(nm.lower(), []).append((nm, n, b[mm.end():], False))
            f = _LINT_FOR_RE.match(b)
            if f:
                for x in re.findall(r"[A-Za-z_]\w*", f.group(1)):
                    assigned.setdefault(x.lower(), []).append((x, n, "", False))
            c = _LINT_CATCH_RE.search(b)
            if c:
                assigned.setdefault(c.group(1).lower(), []).append((c.group(1), n, "", False))
            for mm in _LINT_CALL_RE.finditer(b):
                nm = mm.group(1)
                if nm.lower() not in _AHK_KEYWORDS:
                    calls.setdefault(nm.lower(), (nm, n))
            bm = _LINT_BASE_RE.search(b)
            if bm:
                val = bm.group(1).strip()
                if not re.match(r"[\"'\d+\-.]", val) and not re.search(r"(?i)prototype\s*$", val):
                    out.append(("base", fn, val, f"line {n}: in {where}, base: {val} sets the "
                                f"object's PROTOTYPE, not a field called base, and fails "
                                f"unless {val} is an object meant as one; rename the field "
                                f"(e.g. baseName)."))
        if assume_global:
            continue
        for low, uses in assigned.items():
            if low in globals_:
                continue
            if low in calls:
                if any(_LINT_FUNC_VALUE_RE.search(rhs or "") for _s, _n, rhs, _p in uses):
                    continue
                if known is None:
                    known = _lint_known_functions(top, path)
                if low in known:
                    spell, ln, _rhs, is_param = uses[0]
                    cname, cline = calls[low]
                    what = "a parameter" if is_param else f"a local variable (assigned on line {ln})"
                    out.append(("call", fn, low,
                                f"line {cline}: in {where}, {spell} is {what}, so {cname}(...) "
                                f"calls that variable instead of {cname}() (names ignore "
                                f"case); rename the variable, e.g. {spell}Val."))
            spellings = sorted({s for s, _n, _r, p in uses if not p})
            if len(spellings) > 1:
                out.append(("case", fn, low,
                            f"in {where}, {' and '.join(spellings)} are the same variable "
                            f"(names ignore case): both are assigned, on lines "
                            f"{', '.join(str(n) for s, n, _r, p in uses if not p)}."))
    return out


def _lint_warnings(code: str | None, before: str | None = None,
                   path: Path | None = None) -> list[str]:
    """The advisory warnings for saved `code` (at most LINT_MAX sentences and
    a count); with `before`, only those the file before did not have (by
    rule, function and name)."""
    try:
        found = _lint_findings(code or "", path)
        if before is not None and found:
            old = {(r, f.lower(), n.lower()) for r, f, n, _s in _lint_findings(before, path)}
            found = [x for x in found if (x[0], x[1].lower(), x[2].lower()) not in old]
    except Exception:              # noqa: BLE001 — advisory: a lint bug never blocks a write
        return []
    out = [s for _r, _f, _n, s in found[:LINT_MAX]]
    if len(found) > LINT_MAX:
        out.append(f"(and {len(found) - LINT_MAX} more)")
    return out


def _lint_reply(code: str | None, before: str | None = None, path: Path | None = None) -> dict:
    """{'warnings': [...]} for a create / update / edit reply, or {}."""
    w = _lint_warnings(code, before, path)
    return {"warnings": w} if w else {}


def _dropped_include_hint(target: Path, before: str, after: str, read_tool: str):
    """The hint for _swap_validated when new code for `target` no longer has
    an #Include line the old file had: None when no such line went, else a
    function of AutoHotkey's error text that returns one sentence naming the
    line that was dropped. It is only ever added to a load check that FAILED
    (that check restores nothing because nothing was written): code that
    loads is never blocked, because a reading of the source text can't be
    sure what a dropped include still provides. The sentence matters because
    the failure itself is a 'variable never assigned' warning that never
    says the include is what went missing."""
    def includes(text: str) -> dict:
        # Relative specs resolve from the file's folder, or from the folder
        # the last directory #Include named (that is what one does in v2).
        out: dict = {}
        folder = target.parent
        for ln in text.splitlines():
            m = _AHK_INCLUDE_RE.match(ln)
            if not m or m.group(1).startswith("<"):
                continue
            s = re.sub(r"(?i)%A_LineFile%", lambda _m: str(target), m.group(1).strip())
            s = re.sub(r"(?i)%A_ScriptDir%", lambda _m: str(target.parent), s)
            if "%" in s:
                continue
            p = Path(s)
            p = Path(os.path.normpath(str(p if p.is_absolute() else folder / p)))
            if p.suffix.lower() != ".ahk":
                if p.is_dir():
                    folder = p
                continue
            out.setdefault(str(p).lower(), (p, ln.strip()))
        return out

    old, new = includes(before or ""), includes(after or "")
    dropped = [v for k, v in old.items() if k not in new and v[0].exists()]
    if not dropped:
        return None

    def hint(err: str) -> str:
        words = [w.lower() for w in re.findall(r"[A-Za-z_]\w*", err or "")]
        named = ""
        for p, _line in dropped:
            defs = ahk_defs_in_chain(p)
            hit = next((w for w in words if w in defs and w not in AHK_BUILTINS
                        and w not in _AHK_KEYWORDS), "")
            if hit:
                named = defs[hit][0][0]
                break
        lines = " and ".join(line for _p, line in dropped)
        files = " and ".join(_vk_rel(p) for p, _line in dropped)
        among = f" ({named}() among them)" if named else ""
        return (f"The new code no longer has the line {lines}, so the functions "
                f"{files} defines{among} are no longer available. Put that line back "
                f"({read_tool} shows the current file).")
    return hint


def _text_sha256(text: str) -> str:
    """THE content hash of an editable file, as every read/edit/update tool
    reports it (body_sha256 / source_sha256) and expected_sha256 is checked
    against: the decoded text (BOM dropped), CRLF -> LF, UTF-8 — the exact
    text edits match against, so a file re-saved as CRLF by Notepad keeps
    its hash."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _check_expected_sha(expected: str | None, current: str, file: Path, read_tool: str) -> None:
    """Optional optimistic concurrency (Karbon File feedback item 5): when the
    caller passes the hash it last saw, refuse if the file has changed since
    — another session (or the user) edited it in between."""
    if expected is None or not str(expected).strip():
        return
    want = str(expected).strip().lower()
    have = _text_sha256(current)
    if want != have:
        raise VoiceKitError(
            f"Refused: {file.name} changed since you read it (expected_sha256 "
            f"{want[:12]}…, it is now {have[:12]}…) — someone else edited it. Nothing was "
            f"changed. Read it again ({read_tool}), then redo your change against what's "
            f"there now.")


def _edit_list(old_string, new_string, edits) -> list[tuple[str, str]]:
    """The splices an edit call asked for, as [(old, new)], LF-normalized:
    either the single old_string/new_string pair or `edits` (a list of
    {old_string, new_string}), never both."""
    single = old_string is not None or new_string is not None
    if edits is not None and single:
        raise VoiceKitError("Pass either old_string + new_string (one edit) or edits=[...] "
                            "(several, applied in order) — not both.")
    if edits is None:
        if old_string is None or new_string is None:
            raise VoiceKitError("Pass old_string and new_string, or edits=[{old_string, "
                                "new_string}, ...].")
        pairs = [(old_string, new_string)]
    else:
        if not isinstance(edits, (list, tuple)) or not edits:
            raise VoiceKitError("edits must be a non-empty list of {old_string, new_string}.")
        pairs = []
        for i, e in enumerate(edits, 1):
            if hasattr(e, "model_dump"):
                e = e.model_dump()
            o = e.get("old_string") if isinstance(e, dict) else None
            nw = e.get("new_string") if isinstance(e, dict) else None
            if not isinstance(o, str) or not isinstance(nw, str):
                raise VoiceKitError(f"Edit {i} of {len(edits)}: needs old_string and "
                                    f"new_string, both text.")
            pairs.append((o, nw))
    return [(o.replace("\r\n", "\n"), nw.replace("\r\n", "\n")) for o, nw in pairs]


def _splice_all(src: str, pairs: list[tuple[str, str]], read_hint: str) -> str:
    """Apply every splice in order to an in-memory copy — each one must match
    exactly once in the text as the earlier ones left it (Karbon File
    feedback item 4a: a change to a function and its callers is ONE call, one
    load check and one write, so no half-finished state ever exists on disk
    for a check to fail on or a press to run)."""
    out = src
    for i, (o, nw) in enumerate(pairs, 1):
        try:
            out = _splice_once(out, o, nw, read_hint)
        except VoiceKitError as e:
            if len(pairs) == 1:
                raise
            after = (f" (checked against the code as edits 1-{i - 1} left it)" if i > 2 else
                     " (checked against the code as edit 1 left it)" if i == 2 else "")
            raise VoiceKitError(f"Edit {i} of {len(pairs)}{after}: {e} Nothing was "
                                f"changed.") from None
    return out


def _sha_change(before: str, after: str) -> str:
    """'<old12> -> <new12>' for a created.log line: which state an edit,
    update or restore replaced with which (_text_sha256, the id the saved
    versions and the read tools use)."""
    return f"{_text_sha256(before)[:12]} -> {_text_sha256(after)[:12]}"


def _splice_once(src: str, old_string: str, new_string: str, read_hint: str) -> str:
    """File-Edit-tool semantics shared by edit_hotkey_module and edit_macro:
    old_string must appear in `src` exactly once; distinct errors for empty /
    identical / missing / ambiguous. `read_hint` names the tool that shows
    the current code, so each error points at the right place to look."""
    if old_string == "":
        raise VoiceKitError(f"old_string can't be empty — {read_hint} shows "
                            f"the current code to pick a splice point from.")
    if old_string == new_string:
        raise VoiceKitError("old_string and new_string are identical — nothing to change.")
    n = src.count(old_string)
    if n == 0:
        raise VoiceKitError(
            f"old_string doesn't appear in the current code — {read_hint} "
            f"shows what's there now (whitespace must match exactly).")
    if n > 1:
        raise VoiceKitError(
            f"old_string appears {n} times — include more surrounding context so "
            f"it matches exactly once.")
    return src.replace(old_string, new_string, 1)


@_serialized
def edit_hotkey_module(name: str, old_string: str | None = None, new_string: str | None = None,
                       *, edits: list | None = None, expected_sha256: str | None = None,
                       draft: bool = False) -> dict:
    """Exact-match splice into a hotkey module's code — file-Edit-tool
    semantics: old_string must appear in the current code exactly once.

    draft=True splices the module's DRAFT (no press runs it; started from a
    copy of the body when there is none yet), checked against draft_sha256;
    enable_module switches it in.

    edits=[{old_string, new_string}, ...] applies several splices in order
    to an in-memory copy (each exact-once at its turn), then ONE load check
    and ONE write (Karbon File feedback item 4a). expected_sha256 (the
    body_sha256 read_hotkey_module or the last edit returned) refuses the
    edit if someone else changed the file since (item 5). The write itself
    goes through _swap_validated: a press during the load check runs the
    old file, never the unchecked one (item 6).

    This is the cheap iteration path item 2 of the scrape feedback left
    open: most fixes change one function, and a full create_hotkey_module
    replace costs the whole body in tokens. For an isolated module (the
    default kind) the BODY is edited — the same file read_hotkey_module
    returns — and because a body runs fresh on every press, the edit is live
    with NO master reload. An in-process module (isolate=False) is edited in
    its module file and the master reloaded.

    The edited file must still load: a copy is /validate'd before it replaces
    the file, so a typo'd splice can never brick the module (or, for an
    in-process one, the master). Every edit keeps the file it overwrote as a
    saved version (_bank_previous), so an unwanted edit is undone with
    update_hotkey_module(name, restore='previous') and the reply echoes
    nothing back (before 2026-12-23 it carried the inverse splices,
    undo_edits, up to 1,500 characters)."""
    pairs = _edit_list(old_string, new_string, edits)
    for i, (_o, nw) in enumerate(pairs, 1):
        _no_tokens(nw, "new_string" if len(pairs) == 1 else f"edits[{i}].new_string")
    phrase, base, module = _require_module(name, "edited", changing=True)
    if draft:
        return _draft_write(phrase, base, lambda src: _splice_all(src, pairs, _DRAFT_READ),
                            expected_sha256, "edited")
    body_file = REPO_ROOT / _body_rel(base)
    isolated = body_file.exists()
    target = body_file if isolated else module
    # Normalize to LF before matching: generated files are LF, but a body the
    # user touched in Notepad is CRLF, and an agent's old_string (written with
    # plain \n) would then never match. AHK reads either; LF is canonical.
    src = _read_text_strict(target).replace("\r\n", "\n")     # spliced and written back
    _check_expected_sha(expected_sha256, src, target, "read_hotkey_module")
    edited = _splice_all(src, pairs, "read_hotkey_module")
    _lint_saved_code(edited, target.name, before=src)
    rel = f"hotkeys\\{base}.ahk"
    was_parked = _was_parked(rel)
    snap = _swap_validated(
        target, edited,
        ("That edit" if len(pairs) == 1 else f"Those {len(pairs)} edits (checked together)")
        + " would stop the module loading, so nothing was written and nothing changed:",
        provided=None if isolated else _master_provided(exclude=target),
        against=src, read_tool="read_hotkey_module",
        hint=_dropped_include_hint(target, src, edited, "read_hotkey_module"),
        # The file as it was is a saved version (kept before the swap): undo
        # is update_hotkey_module(name, restore='previous'), so the reply
        # carries only the new hash (expected_sha256 for the next edit) —
        # nothing the caller sent comes back.
        bank=_banker(_MODULE_BACKUPS, base, "previous_body",
                     (target, "body" if isolated else "module")))
    if not isolated:
        rl = _reload_outcome("the change")
        _undo_if_parked(rel, snap, was_parked)
    out = {"body_sha256": _text_sha256(edited), **_lint_reply(edited, before=src)}
    if isolated:
        # A body runs fresh on every press — nothing to reload.
        news = _isolated_news(base)
        if news:
            out["note"] = news
    else:
        out.update(_reload_reply(rl, _also_parked_note(rel)))
    log(f"hotkey edited | {phrase} | {target.name} | {_sha_change(src, edited)}")
    return out


def _defines_combo(code: str, key: str) -> bool:
    """Whether AHK code DEFINES the Ctrl+Alt+Shift+<key> hotkey — as a
    '^!+k::' line (any modifier order, optional ~ * $ prefixes) or a
    Hotkey("^!+k", ...) call — on a line that isn't a comment. A bare
    substring test was satisfied by Send("^!+b"), a comment mentioning the
    old binding, or ^!+backspace::, and a false pass silently strands the
    hand-made Voice Access pairing this check exists to protect."""
    perms = "|".join(re.escape("".join(p)) for p in itertools.permutations("^!+"))
    k = re.escape(key)
    as_label = re.compile(rf"^\s*[~*$]*(?:{perms}){k}\s*::", re.I)
    as_call = re.compile(rf"\bHotkey\(\s*([\"'])[~*$]*(?:{perms}){k}\1", re.I)
    in_block = False
    for line in code.splitlines():
        s = line.strip()
        if in_block:
            if s.startswith("*/") or s.endswith("*/"):
                in_block = False
            continue
        if s.startswith("/*"):
            in_block = not s.endswith("*/") or len(s) < 4
            continue
        if not s or s.startswith(";"):
            continue
        if as_label.match(line):
            return True
        code_part = re.split(r"\s;", line, maxsplit=1)[0]   # drop a trailing comment
        if as_call.search(code_part):
            return True
    return False


_DRAFT_READ = "read_hotkey_module(version='draft')"


def _draft_write(phrase: str, base: str, change, expected_sha256: str | None,
                 verb: str) -> dict:
    """edit / update_hotkey_module(draft=True): `change(src)` -> the new
    draft text, where src is the draft (or, when there is none yet, the
    body it starts from), LF. Load-checked as a copy and moved into place
    like a body (_swap_validated), refused if the draft changed meanwhile;
    no saved version (those are the live body's) and no reload."""
    body = _require_draftable(base)
    target = _draft_file(base)
    had = target.exists()
    src = _read_text_strict(target if had else body).replace("\r\n", "\n")
    _check_expected_sha(expected_sha256, src, target if had else body,
                        _DRAFT_READ if had else "read_hotkey_module")
    new_text = change(src)
    if had and _text_sha256(new_text) == _text_sha256(src):
        return {"draft_sha256": _text_sha256(src), "unchanged": True,
                "note": "The new code is the same as the draft now: nothing was written."}
    _lint_saved_code(new_text, target.name, before=src)
    _swap_validated(target, new_text,
                    "The draft wouldn't load, so nothing was written and nothing changed (the "
                    "live body is untouched):",
                    against=src if had else None, read_tool=_DRAFT_READ,
                    hint=_dropped_include_hint(target, src, new_text, _DRAFT_READ))
    log(f"hotkey draft {verb} | {phrase} | {target.name} | {_sha_change(src, new_text)}")
    out = {"draft_sha256": _text_sha256(new_text), **_lint_reply(new_text, before=src)}
    if not had:
        out["note"] = "A draft now stands beside the live body. " + _DRAFT_NOTE
    return out


@_serialized
def enable_module(name: str, discard: bool = False) -> dict:
    """Switch a hotkey module's draft in as its live body, or (discard=True)
    throw the draft away (C1). The draft is load-checked as the body's copy
    and moved over it (_swap_validated, refused if the body changed during
    the check); the body it replaces becomes a saved version
    (update_hotkey_module(restore='previous') undoes the switch). No reload:
    a body runs fresh on every press."""
    phrase, base, module = _require_module(name, "enabled", changing=True)
    base = _disk_base(module, base)
    draft = _draft_file(base)
    if not draft.exists():
        raise VoiceKitError(f"'{space_out(base)}' has no draft to "
                            f"{'discard' if discard else 'switch in'}: draft=True on "
                            f"create / edit / update_hotkey_module writes one.")
    if discard:
        draft.unlink()
        log(f"hotkey draft discarded | {phrase} | {draft.name}")
        return {"discarded": True}
    body = _require_draftable(base)
    text = _read_text_strict(draft).replace("\r\n", "\n")
    current = _read_text_any(body)
    if _text_sha256(text) == _text_sha256(current):
        draft.unlink()
        return {"body_sha256": _text_sha256(current), "unchanged": True,
                "note": "The draft was the same as the live body: the draft is gone and "
                        "nothing else changed."}
    snap = _swap_validated(body, text,
                           "The draft wouldn't load as the body, so nothing was changed:",
                           against=current, read_tool="read_hotkey_module",
                           bank=_banker(_MODULE_BACKUPS, base, "previous_body", (body, "body")))
    banked = snap.banked
    try:
        draft.unlink()
    except OSError:
        pass
    log(f"hotkey enabled | {phrase} | {body.name} | {_sha_change(current, text)}")
    out = {"body_sha256": _text_sha256(text), **banked}
    news = _isolated_news(base)
    if news:
        out["note"] = news
    return out


@_serialized
def update_hotkey_module(name: str, code: str | None = None, *,
                         expected_sha256: str | None = None, restore: str | None = None,
                         draft: bool = False) -> dict:
    """Replace a hotkey module's code in full — the write half of the
    read_hotkey_module round trip, for rewrites too broad for
    edit_hotkey_module's splices.

    It rewrites exactly the file read_hotkey_module returns: the BODY for an
    isolated module (live on the next press, no reload), the module file
    itself for an in-process one (master reloaded). Unlike
    create_hotkey_module — which wraps what you pass in a fresh generated
    header — nothing is re-wrapped here: `code` IS the new file (saved as
    UTF-8 with LF line endings), so a read → tweak → update loop can never
    nest one generated header inside another, and restoring a banked backup
    is one verbatim call.

    The new code is load-checked as a copy before it replaces the file
    (_swap_validated), so a failure leaves the file untouched; the
    overwritten file is kept as a saved version in
    logs\\module-backups\\<Base>\\ (as a create replace and an edit keep
    theirs). restore='previous' or a version id writes a saved version back
    instead of `code`, through every check below, keeping what it replaces
    too. expected_sha256 refuses the write when the file changed since it
    was read (another session). Code equal to the file's is no write at all.

    An in-process module file IS its key binding, so the new code must still
    define the registered combo — dropping ^!+<key> would leave
    bridge-map.txt, press_hotkey and the user's hand-made Voice Access
    pairing pointing at a dead key. Changing a combo stays
    delete-then-recreate, exactly as it is for a create replace.

    draft=True writes the module's DRAFT instead (_draft_write; a restore
    puts a saved version of the body there), checked against draft_sha256."""
    restore = (restore or "").strip() or None
    if restore is None:
        _no_tokens(code, "code")
    elif code is not None:
        raise VoiceKitError("Pass code (new code) or restore (a saved version), not both.")
    phrase, base, module = _require_module(name, "changed", changing=True)
    if restore is None and not (code or "").strip():
        raise VoiceKitError("The new code is empty — to remove a module, use "
                            "delete_automation.")

    body_file = REPO_ROOT / _body_rel(base)
    isolated = body_file.exists()
    target = body_file if isolated else module
    restored = kind_note = ""
    if restore is not None:
        restored, _saved, code = _read_version(_MODULE_BACKUPS, base, restore)
        # A version goes back only into the kind of file it came from (a
        # draft is a body).
        kind_note = _restore_kind_check(base, restored,
                                        "body" if isolated or draft else "module",
                                        _module_bridge_key(base), code)
    if draft:
        # draft=True: the same full-file write into the draft (a saved
        # version of the body, restore=, included).
        new_draft = code.replace("\r\n", "\n").strip("\n") + "\n"
        out = _draft_write(phrase, base, lambda _src: new_draft, expected_sha256, "updated")
        if restored:
            out["restored"] = restored
        if kind_note:
            out["note"] = (out.get("note", "") + " " + kind_note).strip()
        return out

    key = _module_bridge_key(base)
    if not isolated and key and not _defines_combo(code, key):
        raise VoiceKitError(
            f"Rejected: the new code never defines this module's registered "
            f"combo Ctrl+Alt+Shift+{key} (no '^!+{key}::' hotkey line or "
            f"Hotkey(\"^!+{key}\", ...) call outside a comment), which would "
            f"leave bridge-map.txt, press_hotkey and the user's hand-made "
            f"Voice Access pairing pointing at a dead key. Keep the ^!+{key} "
            f"definition; to change a combo, delete the module and create it "
            f"again, then re-pair the phrase in Voice Access.")

    current = _read_text_any(target)
    _check_expected_sha(expected_sha256, current, target, "read_hotkey_module")
    new_text = code.replace("\r\n", "\n").strip("\n") + "\n"
    rel = f"hotkeys\\{base}.ahk"
    was_parked = _was_parked(rel)
    if _text_sha256(new_text) == _text_sha256(current) and not was_parked:
        # A parked module's same code still goes through: an update that
        # loads is what switches its #Include back on.
        return _unchanged_reply("body_sha256", new_text, restored)
    _lint_saved_code(new_text, "code", before=current)
    # Checked as a copy and moved into place (_swap_validated): a press
    # during the check runs the old file, never the unchecked one.
    snap = _swap_validated(
        target, new_text,
        "The new code failed to load, so the module was left exactly as it was:",
        provided=None if isolated else _master_provided(exclude=target),
        against=current, read_tool="read_hotkey_module",
        hint=_dropped_include_hint(target, current, new_text, "read_hotkey_module"),
        bank=_banker(_MODULE_BACKUPS, base, "previous_body",
                     (target, "body" if isolated else "module")))

    unparked = False
    rl: dict = {}
    if not isolated:
        # An update that makes a parked module load again is the "I fixed it"
        # signal, same as a create replace — and here the file just proven to
        # load IS the file that was parked, so un-parking is safe.
        if was_parked:
            unparked = _uncomment_include(rel)
        rl = _reload_outcome("the change")
        _undo_if_parked(rel, snap, was_parked)
    banked = snap.banked
    log(f"hotkey updated | {phrase} | {target.name} | {_sha_change(current, new_text)}"
        + (f" | restored {restored}" if restored else ""))
    # The new hash and the overwritten one (a saved version now:
    # restore='previous' undoes this); notes only when they are news.
    note = kind_note
    if unparked:
        note = (note + " Its #Include had been commented out (quarantined after a failed "
                "load) and is switched back on.").strip()
    out = {"body_sha256": _text_sha256(new_text), **banked,
           **_lint_reply(new_text, before=current)}
    if restored:
        out["restored"] = restored
    if isolated:
        note = (note + " " + _isolated_news(base)).strip()
        if note:
            out["note"] = note
    else:
        out.update(_reload_reply(rl, note + _also_parked_note(rel)))
    return out


# ---------------------------------------------------------------------------
# Macro source access + near-miss identification
#
# 2026-08-05 feedback (the Split Pages debugging run): the #1 gap was that no
# tool could READ a macro's .ahk source — the session cost a human manually
# pasting 250 lines into chat, and the patch that came back had to be
# hand-applied. read_ai_prompt existed for AI actions; this is the same loop
# closed for every macros\ script, read (read_macro_source) and write
# (update_macro full replace with backup; edit_macro splice) both.
# ---------------------------------------------------------------------------
def _macro_backup_file(base: str) -> Path:
    """logs\\macro-backups\\<Base>.prev.ahk — the source an update overwrote.
    One file per macro, one step deep, same shape as the module backups."""
    return _backup_file(_MACRO_BACKUPS, base)


def _macro_kind(base: str, txt: str) -> str:
    """What a macros\\<base>.ahk actually is. The listing used to leave a
    hand-written application distinguishable from a no-code opener only by a
    MISSING field — a signal the feedback's author nearly missed."""
    if base.lower() in _BUILTINS_LOWER:
        return "tool"
    if STUDIO_MARKER in txt:
        return "workflow_stub"
    if _prompt_file(base).exists():
        return "ai_action"
    if _OPENS_RE.search(txt):
        return "opens"
    return "raw_script"


# The no-code opener's header line, which the home window parses too.
_OPENS_RE = re.compile(r"^;\s+Opens:\s+(\S.*?)\s*$", re.MULTILINE)


def _macro_info(base: str) -> tuple[Path, str, str]:
    """(path, text, kind) of macros\\<base>.ahk — THE classifier every
    caller branches on (the listing, the near-miss errors, the update/edit
    guards, create_workflow's overwrite guard and the delete cross-guards
    used to re-derive it five slightly different ways). kind is "" when
    there is no such file."""
    path = _macro_file(base)
    if not path.exists():
        return path, "", ""
    txt = _read_text_any(path)
    return path, txt, _macro_kind(base, txt)


def _macro_description(txt: str, cap: int = 400) -> str:
    """The leading banner-comment block of a hand-written macro, as prose.

    Split Pages carries an excellent self-describing header that the MCP
    used to throw away — surfacing it answers "what even is this thing" at
    the index level. Border lines (all =/-) are dropped, the ';' prefixes
    stripped, and the result capped for listing use."""
    lines: list[str] = []
    for raw in txt.splitlines():
        s = raw.strip()
        if s.startswith(";"):
            body = s.lstrip(";").strip()
            if body and set(body) <= set("=-—─ "):
                continue                      # banner border, not content
            if body:
                lines.append(body)
            continue                          # blank comment line: stay in block
        if lines:
            break              # first non-comment line after the block ends it
        if not s or s.startswith("#"):
            continue           # directives/blanks before the block
        break                  # code before any comment: no header to surface
    desc = "\n".join(lines)
    return desc if len(desc) <= cap else desc[:cap].rstrip() + " …"


def _near_miss(base: str, kind: str | None = None) -> str:
    """What `base` DOES exist as, for a tool that looked for something it
    isn't. The index knows — an error that stops at "no <X> named that" while
    a same-named script sits in macros\\ costs the caller a whole reasoning
    loop rediscovering it (2026-08-05 feedback, item 4). When it exists as
    nothing and `kind` is given, up to three close names of that kind
    (_close_matches); otherwise ""."""
    wanted_kind = kind
    disp = space_out(base)
    hits: list[str] = []
    if _steps_file(base).exists():
        hits.append(f"a workflow (workflows\\{base}.steps.txt) — "
                    f"read_workflow('{disp}') shows its steps")
    _macro, _txt, kind = _macro_info(base)
    if kind:
        if kind == "tool":
            hits.append(f"one of VoiceKit's own tools (macros\\{base}.ahk) — "
                        f"run it with run_automation('{disp}')")
        elif kind == "workflow_stub" and not hits:
            hits.append(f"a generated workflow stub (macros\\{base}.ahk) whose "
                        f"steps file is missing — recreate it with create_workflow")
        elif kind == "ai_action":
            hits.append(f"an AI action — read_ai_prompt('{disp}') has its prompt")
        elif kind == "opens":
            hits.append(f"a no-code launch macro (macros\\{base}.ahk) — "
                        f"read_macro_source('{disp}') has its code")
        elif kind == "raw_script":
            hits.append(f"a hand-written script (macros\\{base}.ahk, no steps "
                        f"file) — read_macro_source('{disp}') returns its source")
    if _module_file(base).exists():
        hits.append(f"a hotkey module — read_hotkey_module('{disp}') has its "
                    f"code, press_hotkey('{disp}') triggers it")
    elif base.lower() not in RESERVED_MODULE_BASES and _module_registered(base):
        hits.append(f"a hotkey module whose file is gone (hotkeys\\_index.ahk or "
                    f"bridge-map.txt still lists it) — delete_automation('{disp}', "
                    f"type='hotkey_module') removes its lines")
    if not hits:
        return _close_matches(base, wanted_kind) if wanted_kind else ""
    return f" '{base}' does exist, as " + "; and as ".join(hits) + "."


_MACRO_KIND_NOTES = {
    "tool": ("Part of VoiceKit itself — readable for reference, but update_macro "
             "and edit_macro refuse it."),
    "workflow_stub": ("A GENERATED workflow stub — the steps file is canonical and "
                      "this file is regenerated on every save, so don't edit it: "
                      "read_workflow / create_workflow are the right tools."),
    "ai_action": ("An AI action's generated macro — its behavior lives in the "
                  "prompt file (read_ai_prompt / update_ai_prompt), which is "
                  "usually what you want to change."),
}


def read_macro_source(name: str, previous: bool = False, version: str | None = None,
                      part: str | None = None) -> dict:
    """The full source of macros\\<Base>.ahk, so a debugging session never
    again needs a human to open the file and paste 250 lines into chat.

    version= ('list', 'previous' or an id) reads the saved versions every
    edit and update keeps (logs\\macro-backups\\<Base>\\), mirroring
    read_hotkey_module; previous=True is version='previous'. part= reads a
    piece (_source_part); source_sha256 stays the whole file's."""
    phrase, base = _lookup_name(name, lambda b: _macro_file(b).exists(), changing=False)
    macro, txt, kind = _macro_info(base)
    if not kind:
        raise VoiceKitError(f"No macro named '{_given(name)}' (looked for "
                            f"macros\\{base}.ahk).{_near_miss(base, 'macro')}")
    if previous and not version:
        version = "previous"
    if version:
        return _version_reply(_MACRO_BACKUPS, base, version, "source", "update_macro", part)
    # Named as the file on disk spells it (AskAI, as list_automations shows
    # it). The header comment is in `source`, so no separate description.
    base = _disk_base(macro, base)
    out = {"name": space_out(base)}
    if base != space_out(base).replace(" ", ""):
        out["base"] = base
    out.update({"kind": kind, "file": str(_macro_file(base))})
    if part:
        out.update(_source_part(txt, part))
    else:
        out["source"] = txt
    # Pass back as expected_sha256 to edit/update: refused if it changed since.
    # Always the WHOLE file's, a part read included.
    out["source_sha256"] = _text_sha256(txt)
    # A note only where the next step isn't the obvious edit_macro / update_macro
    # (a part read keeps only the two that say "don't edit this").
    if kind in _MACRO_KIND_NOTES and (not part or kind in ("tool", "workflow_stub")):
        out["note"] = _MACRO_KIND_NOTES[kind]
    return out


def _updatable_macro(base: str, verb: str, asked: str = "") -> Path:
    """The macros\\ file `verb` may change, with the guards both write paths
    share: builtins are VoiceKit's own machinery, and a workflow stub is
    regenerated on every save so editing it only creates a lie. `asked`:
    the name as the caller gave it, for the not-found error."""
    macro, _txt, kind = _macro_info(base)
    if not kind:
        raise VoiceKitError(f"No macro named '{asked or base}' to {verb} — create a new one "
                            f"with create_launch_macro.{_near_miss(base, 'macro')}")
    if kind == "tool":
        raise VoiceKitError(f"'{base}' is part of VoiceKit itself and can't be "
                            f"changed this way.")
    if kind == "workflow_stub":
        raise VoiceKitError(
            f"'{base}' is a workflow's GENERATED stub — it is regenerated on every "
            f"save, so an edit here would silently vanish. The steps file is "
            f"canonical: read_workflow('{space_out(base)}') shows it, "
            f"create_workflow replaces it.")
    return macro


def update_macro(name: str, ahk_source: str | None = None, *,
                 expected_sha256: str | None = None, restore: str | None = None) -> dict:
    """Replace a macro's source in full — the write half of the read/patch
    loop (an agent used to produce a patch a human then had to hand-apply).

    The new source (saved as UTF-8 with LF line endings) is load-checked as a
    copy before it replaces the file (_swap_validated — a run started during
    the check gets the old file, never the unchecked one), reusing the
    create-tools' discard rule: a broken write must never be what's left
    behind. The overwritten file is kept as a saved version (logs\\macro-
    backups\\<Base>\\, raw bytes), so an unwanted overwrite stays undoable
    without the response echoing it. restore='previous' or a version id
    (read_macro_source(version='list')) writes that saved version back
    instead of ahk_source, through the same checks, and keeps what it
    replaces too. expected_sha256 (read_macro_source's source_sha256)
    refuses the write when the file changed since it was read. New text
    equal to the file's is no write at all (unchanged)."""
    restore = (restore or "").strip() or None
    if restore is None:
        _no_tokens(ahk_source, "ahk_source")
    elif ahk_source is not None:
        raise VoiceKitError("Pass ahk_source (new code) or restore (a saved version), not both.")
    phrase, base = _lookup_name(name, lambda b: _macro_file(b).exists(), changing=True,
                                verb="update")
    if restore is None and not (ahk_source or "").strip():
        raise VoiceKitError("The new source is empty — to remove a macro, use "
                            "delete_automation.")
    macro = _updatable_macro(base, "update", _given(name))
    current = _read_text_any(macro)
    _check_expected_sha(expected_sha256, current, macro, "read_macro_source")
    restored = ""
    if restore is not None:
        restored, _saved, ahk_source = _read_version(_MACRO_BACKUPS, base, restore)
    new_text = ahk_source.replace("\r\n", "\n").strip("\n") + "\n"
    if _text_sha256(new_text) == _text_sha256(current):
        return _unchanged_reply("source_sha256", new_text, restored)
    _lint_saved_code(new_text, "ahk_source", before=current)
    banked = _swap_validated(
        macro, new_text,
        "The new source failed to load, so the macro was left exactly as it was:",
        against=current, read_tool="read_macro_source",
        hint=_dropped_include_hint(macro, current, new_text, "read_macro_source"),
        bank=_banker(_MACRO_BACKUPS, base, "previous_source", (macro, ""))).banked
    log(f"macro updated | {base} | {_sha_change(current, new_text)}"
        + (f" | restored {restored}" if restored else ""))
    # Live on its next run (a macro runs fresh each time). The new hash and the
    # overwritten one (a saved version now: restore='previous' undoes this).
    out = {"source_sha256": _text_sha256(new_text), **banked,
           **_lint_reply(new_text, before=current)}
    if restored:
        out["restored"] = restored
    return out


def _unchanged_reply(field: str, text: str, restored: str) -> dict:
    """An update whose text equals the file's: nothing is written or kept."""
    return {field: _text_sha256(text), "unchanged": True,
            "note": ("That saved version is" if restored else "The new code is")
                    + " the same as the file now: nothing was written."}


def edit_macro(name: str, old_string: str | None = None, new_string: str | None = None,
               *, edits: list | None = None, expected_sha256: str | None = None) -> dict:
    """Exact-match splice into a macro's source — the patch-shaped tool.
    Same semantics as edit_hotkey_module: old_string must match exactly once
    (or edits=[...]: several splices applied in order, ONE load check, ONE
    write), the edited text is load-checked as a copy before it replaces the
    file, expected_sha256 refuses a file someone changed since it was read,
    and the file as it was is kept as a saved version, so undo is
    update_macro(name, restore='previous')."""
    pairs = _edit_list(old_string, new_string, edits)
    for i, (_o, nw) in enumerate(pairs, 1):
        _no_tokens(nw, "new_string" if len(pairs) == 1 else f"edits[{i}].new_string")
    phrase, base = _lookup_name(name, lambda b: _macro_file(b).exists(), changing=True,
                                verb="edit")
    macro = _updatable_macro(base, "edit", _given(name))
    src = _read_text_strict(macro).replace("\r\n", "\n")      # spliced and written back
    _check_expected_sha(expected_sha256, src, macro, "read_macro_source")
    edited = _splice_all(src, pairs, "read_macro_source")
    _lint_saved_code(edited, macro.name, before=src)
    _swap_validated(macro, edited,
                    ("That edit" if len(pairs) == 1 else
                     f"Those {len(pairs)} edits (checked together)")
                    + " would stop the macro loading, so nothing was written and "
                      "nothing changed:",
                    against=src, read_tool="read_macro_source",
                    hint=_dropped_include_hint(macro, src, edited, "read_macro_source"),
                    bank=_banker(_MACRO_BACKUPS, base, "previous_source", (macro, "")))
    log(f"macro edited | {base} | {_sha_change(src, edited)}")
    # Live on its next run (a macro runs fresh each time). Only the new hash
    # (expected_sha256 for the next edit): the file as it was is a saved
    # version, so undo is update_macro(name, restore='previous').
    return {"source_sha256": _text_sha256(edited), **_lint_reply(edited, before=src)}


# ---------------------------------------------------------------------------
# Logs — the observability the 2026-08-05 feedback found missing: Split Pages
# had written "saved of pageCount | src" on every run, which would have shown
# the varying-failure-point signature of its race BEFORE anyone read code —
# but no tool could read it, so "it keeps crashing" stayed an interview.
# ---------------------------------------------------------------------------
LOG_FILES = {
    "activity": ("created.log",
                 "one line per notable event — automations created ('macro', "
                 "'workflow', 'hotkey', ...), edited or updated (old -> new hash), "
                 "deleted; every MCP launch ('mcp run | <name> | <mode> | <job "
                 "id>') and stop_job of one ('stop run'); quarantines; and per-run "
                 "lines tools write via Log() (Split Pages: 'split-pages | <saved> "
                 "of <pages> | <file>')"),
    "errors": ("errors.log",
               "uncaught AutoHotkey errors from the resident VoiceKit AND every "
               "macro/body process — script name, message, file+line (the text "
               "of the error popup, captured by _Common.ahk's OnError)"),
    "runs": ("workflow-runs.log",
             "the workflow engine's per-step run log (run_automation and "
             "run_workflow_batch already attach the relevant tail as 'trace')"),
}


LOG_TAIL_MAX = 500
# A log line's leading time stamp: created.log '2026-08-05 22:02 | ...',
# errors.log '2026-09-01 19:29:40 | ...', workflow-runs.log '... 17:41:21  Base  ...'.
_LOG_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)(?:\s*\|\s*|\s+)")


def _fold_repeats(lines: list[str]) -> list[str]:
    """Runs of consecutive lines that are the same apart from their time
    stamp become ONE line — the last of the run — with '(xN since <first
    stamp>)' after it. A log tail used to be mostly one line twenty times
    (an edit loop, a watchdog restart every few hours)."""
    out: list[str] = []
    run_key, run_first, run_n = None, "", 0

    def flush(last: str):
        if run_n > 1:
            out[-1] = f"{last}  (x{run_n} since {run_first})"

    for line in lines:
        m = _LOG_STAMP_RE.match(line)
        key = line[m.end():] if m else line
        if key == run_key:
            run_n += 1
            out[-1] = line
            continue
        flush(out[-1] if out else "")
        out.append(line)
        run_key, run_first, run_n = key, (m.group(1) if m else ""), 1
    if out:
        flush(out[-1])
    return out


def read_log(log: str = "activity", tail: int = 20, filter: str | None = None) -> dict:
    """The tail of one of VoiceKit's logs, newest last. `filter` (a
    case-insensitive substring) is applied BEFORE the tail, so
    read_log('activity', 20, 'split-pages') is the last 20 Split Pages runs
    however much else happened in between. Runs of identical lines (apart
    from their time stamp) come back as one line with a count
    (_fold_repeats); `tail` counts those folded lines, and total_lines /
    matched_lines count the file's real lines."""
    key = (log or "activity").strip().lower()
    if key not in LOG_FILES:
        raise VoiceKitError(
            f"No log called '{log}'. Available: "
            + "; ".join(f"'{k}' ({v[0]})" for k, v in LOG_FILES.items()) + ".")
    want = _as_int(tail, 20)
    if want <= 0:
        raise VoiceKitError("tail must be 1 or more: it is how many of the newest lines "
                            "come back (default 20).")
    fname = LOG_FILES[key][0]
    p = REPO_ROOT / "logs" / fname
    notes = []
    if want > LOG_TAIL_MAX:
        notes.append(f"tail={want} was capped at {LOG_TAIL_MAX}.")
        want = LOG_TAIL_MAX
    out: dict = {"log": key}
    if not p.exists():
        out["lines"] = []
        out["note"] = (f"logs\\{fname} doesn't exist yet — nothing has been "
                       f"written to this log on this machine.")
        return out
    lines = [l for l in _read_text_any(p).splitlines() if l.strip()]
    out["total_lines"] = len(lines)
    if filter and str(filter).strip():
        needle = str(filter).strip().lower()
        lines = [l for l in lines if needle in l.lower()]
        out["matched_lines"] = len(lines)
    folded = _fold_repeats(lines)
    out["lines"] = folded[-want:]
    if len(folded) > want:
        notes.append(f"Showing the newest {want} of {len(folded)} "
                     f"{'matching ' if filter else ''}lines (repeats folded) — raise 'tail' "
                     f"(max {LOG_TAIL_MAX}) for more.")
    if notes:
        out["note"] = " ".join(notes)
    return out


def _snippet_abbrev_note(fn):
    """create_snippet joins an abbreviation's spaces away ('/sig two' is
    saved as '/sigtwo'), exactly as the GUI does (NewAutomation.ahk
    NewSnippet strips \\s before SnippetValidate). The reply says so in
    name_note, since typing '/sig two' would never fire it."""
    @functools.wraps(fn)
    def wrapper(abbrev, *args, **kwargs):
        out = fn(abbrev, *args, **kwargs)
        asked = (abbrev or "").strip() if isinstance(abbrev, str) else ""
        joined = re.sub(r"\s", "", asked)
        if isinstance(out, dict) and joined != asked:
            out["name_note"] = (f"Saved as '{joined}', not '{asked}': an abbreviation can't "
                                f"hold spaces, so type '{joined}'.")
        return out
    return wrapper


@_snippet_abbrev_note
@_serialized
def create_snippet(abbrev: str, expansion: str) -> dict:
    _no_tokens(expansion, "The expansion")
    abbrev = re.sub(r"\s", "", abbrev.strip())
    # Same rules as lib\_Common.ahk SnippetValidate: ':' ends the abbreviation
    # early and '`' is AHK's escape character (':*:ab`::hi' is "Invalid
    # hotkey") — either one stops Snippets.ahk loading, every snippet with it.
    if not abbrev or ":" in abbrev or "`" in abbrev:
        raise VoiceKitError("The abbreviation can't be empty or contain a colon (:) or a "
                            "backtick (`) — either one breaks the hotstring format and would "
                            "disable every snippet.")
    # SnippetValidate's "Give it the text to expand into." — checked here so
    # an empty one never reaches the load check (which only says a hotstring
    # is missing its opening brace).
    if not (expansion or "").strip(" \t\r\n"):
        raise VoiceKitError("The expansion is empty — give the text the abbreviation "
                            "should type.")
    if expansion.strip() == "{":
        raise VoiceKitError("The expansion can't be just '{' — that's code-block syntax "
                            "in the snippets file (it would break loading entirely).")
    snip = _snippets_file()
    existing = _read_text_any(snip) if snip.exists() else ""
    # Case-insensitive like the GUI (and like AHK hotstring firing itself):
    # a case-differing duplicate would load fine but never fire (shadowed).
    if re.search(rf"^:[^:]*:{re.escape(abbrev)}::", existing, re.MULTILINE | re.IGNORECASE):
        raise VoiceKitError(f"A snippet for '{abbrev}' already exists. Delete it first to change it.")
    exp = snip_encode(expansion)                # one line: ` ; and newlines escaped
    rel = "hotkeys\\Snippets.ahk"
    was_parked = _was_parked(rel)
    # Appended (not rewritten — the rest of the file keeps its bytes), and on
    # a failed load check or any exception put back exactly as it was.
    snap = _FileSnapshot(snip)
    try:
        _append(snip, f"\n:*:{abbrev}::{exp}")
        ok, err = validate_ahk(str(snip))
        if not ok:
            raise VoiceKitError(f"That snippet would break Snippets.ahk, so it was not kept:\n"
                                f"{_explain_ahk_error(err, script=snip)}")
    except BaseException:
        snap.restore()
        raise
    rl = _reload_outcome("the snippet")
    _undo_if_parked(rel, snap, was_parked,
                    hint="An abbreviation some other file already defines is the usual cause.")
    log(f"snippet | {abbrev}")
    return {"abbrev": abbrev, **_reload_reply(rl, _also_parked_note(rel))}


# ---------------------------------------------------------------------------
# File steps (2026-11-10) — ports of lib\Workflow.ahk's authoring helpers.
#
# Each mirrors its AHK twin exactly, quirks included (the conformance suite
# runs both on one corpus): AHK's Trim() strips spaces and tabs only, its `=`
# folds A-Z only, and its PCRE \d is ASCII (re.A) while its \s is exactly
# [\t\n\f\r ] — no vertical tab, which Python's \s takes even under re.A,
# so _WS spells it out — hence _ahk_caseless below too. They read TEXT
# only: never the disk, never a value.
# ---------------------------------------------------------------------------
_WS = r"[\t\n\f\r ]"     # AutoHotkey's PCRE \s (no vertical tab)
_VAR_RE = re.compile(r"\{\{" + _WS + r"*([^{}]+?)" + _WS + r"*\}\}", re.A)   # a {{Name}} token, as the engine reads one
_BAD_NAME_CHARS = '\\/:*?"<>|'
_RESERVED_NAME_RE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", re.I | re.A)
_DOTS_RE = re.compile(r"\.+\Z")       # used with .match: only dots, to the very end (the engine's ^\.+\z)
_DATE_TOKENS = ("YYYY", "YY", "MMMM", "MMM", "MM", "M", "DD", "D")
WAITFILE_SECS_ERR = ("The time limit must be a number of seconds above 0 and at most 3600 "
                     "(blank = 120).")
# \Z, not $: "5\n" is junk — the engine uses \z for the same reason (its PCRE
# $ let a final LF through to Number(), which threw).
WAITFILE_SECS_RE = re.compile(r"^(\d+(\.\d+)?|\.\d+)\Z", re.A)


def _ahk_trim(s: str) -> str:
    return s.strip(" \t")


def bad_name_char(s: str) -> str:
    """WfBadNameChar: the first character no file or folder name may hold —
    one of \\ / : * ? " < > | as itself, "control" for one below U+0020 —
    or ""."""
    for ch in s:
        if ord(ch) < 32:
            return "control"
        if ch in _BAD_NAME_CHARS:
            return ch
    return ""


def file_name_problem(name: str) -> str:
    """WfFileNameProblem: "" or the tail of "The new name isn't a valid file
    name — <tail>.", checked exactly as given (no trimming)."""
    if name == "":
        return "it is empty"
    c = bad_name_char(name)
    if c:
        return "it contains a control character" if c == "control" else f'it contains "{c}"'
    if name[-1] in ". ":
        return "it ends with a dot or a space"
    dot = name.find(".")
    stem = (name[:dot] if dot >= 0 else name).rstrip(" ")
    if _RESERVED_NAME_RE.fullmatch(stem):
        return "Windows reserves that name"
    return ""


def path_root_len(path: str) -> int:
    """WfPathRootLen: 3 for X:\\, the length of \\\\server\\share (server not
    ? or .), else 0 — judged by the text alone."""
    if re.match(r"[A-Za-z]:\\", path):
        return 3
    m = re.match(r"\\\\([^\\/]+)\\([^\\/]+)(?=\\|$)", path)
    if m and m.group(1) not in ("?", "."):
        return len(m.group(0))
    return 0


def is_full_path(path: str) -> bool:
    """WfIsFullPath: a root, no / * ? anywhere, and no empty or dot-only
    segment after it (a bare root may end in \\). Callers clean_path first."""
    n = path_root_len(path)
    if not n or "/" in path or re.search(r"[*?]", path):
        return False
    rest = path[n:]
    if n > 3:                                   # \\server\share: the rest starts at its "\"
        if rest in ("", "\\"):
            return True
        rest = rest[1:]
    if rest == "":
        return True
    return not any(seg == "" or _DOTS_RE.match(seg) for seg in rest.split("\\"))


def clean_path(p: str) -> str:
    """WfCleanPath: trimmed, one surrounding pair of double quotes removed,
    trimmed again."""
    p = _ahk_trim(p)
    if len(p) >= 2 and p[0] == '"' and p[-1] == '"':
        p = _ahk_trim(p[1:-1])
    return p


def folder_no_slash(f: str) -> str:
    """WfFolderNoSlash: one trailing backslash removed, except from X:\\."""
    if f.endswith("\\") and not re.match(r"^[A-Za-z]:\\$", f):
        return f[:-1]
    return f


def folder_problem(folder: str) -> tuple[str, str]:
    """WfFolderProblem -> (tail, norm): tail "" when the folder is usable,
    norm then the folder normalised (each segment trimmed of spaces, trailing
    dots stripped, trimmed again — File Explorer's rule, so " Smith" and
    "Smith." are the folder Smith). Otherwise the tail of "The folder to ...
    isn't a valid folder — <tail>." and norm ""."""
    p = folder_no_slash(folder)
    n = path_root_len(p)
    if not n:
        return "it isn't a full path", ""
    if "/" in p:
        return 'it contains "/"', ""
    root, rest = p[:n], p[n:]
    if n > 3:
        if rest in ("", "\\"):
            return "", root
        rest, root = rest[1:], root + "\\"
    if rest == "":
        return "", root
    out = []
    for seg in rest.split("\\"):
        t = seg.strip(" ")
        if t == "":
            return "one of its folder names is empty", ""
        if _DOTS_RE.match(t):
            return "one of its folder names is only dots", ""
        # Normalised until it stops changing, as the engine does: one pass
        # turned ".. ." into "..", so C:\Clients\.. . meant C:\. A name
        # that ends up empty or only dots is refused like "..".
        while True:
            nt = t.rstrip(".").strip(" ")
            if nt == t:
                break
            t = nt
        if t == "" or _DOTS_RE.match(t):
            return "one of its folder names is only dots", ""
        c = bad_name_char(t)
        if c:
            return ("one of its folder names contains a control character" if c == "control"
                    else f'one of its folder names contains "{c}"'), ""
        if file_name_problem(t) == "Windows reserves that name":
            return "Windows reserves one of its folder names", ""
        out.append(t)
    return "", root + "\\".join(out)


def source_path_problem(src: str) -> str:
    """WfSourcePathProblem: "" / "not full" / "not valid" for the FILE a
    rename or move acts on. Nothing is trimmed."""
    n = path_root_len(src)
    if not n:
        return "not full"
    rest = src[n:]
    if n > 3:
        rest = rest[1:]
    if rest == "":
        return "not valid"
    for seg in rest.split("\\"):
        if seg == "" or _DOTS_RE.match(seg) or bad_name_char(seg):
            return "not valid"
    return ""


def waitfile_secs(raw: str) -> tuple[float, str]:
    """WfWaitfileSecs -> (seconds, err): blank = 120; digits with an optional
    fraction, above 0 and at most 3600; junk = 120 with err set."""
    v = _ahk_trim(raw or "")
    if v == "":
        return 120, ""
    if WAITFILE_SECS_RE.match(v):
        x = float(v)
        if 0 < x <= 3600:
            return x, ""
    return 120, WAITFILE_SECS_ERR


def date_format_ok(fmt: str) -> bool:
    """Whether lib\\Workflow.ahk WfDateFormat knows a {{date:FORMAT}} format:
    each maximal run of ONE ASCII letter (any case) must be exactly YYYY, YY,
    MMMM, MMM, MM, M, DD or D; every other character is a separator. Blank =
    {{date}}. (Only the verdict is mirrored — the writer never renders a date.)"""
    fmt = _ahk_trim(fmt)
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if not ("A" <= ch <= "Z" or "a" <= ch <= "z"):
            i += 1
            continue
        j = i + 1
        while j < n and _ahk_caseless(fmt[j]) == _ahk_caseless(ch):
            j += 1
        if fmt[i:j].upper() not in _DATE_TOKENS:
            return False
        i = j
    return True


def where_parts(where: str) -> dict:
    """WfWhereParts -> {folder, pattern, downloads}: a waitfile <where> split
    by its text alone (see the engine's comment for the rules)."""
    w = clean_path(where)
    if "\\" not in w:
        return {"folder": "", "pattern": w, "downloads": True}
    pos = w.rfind("\\")
    last = w[pos + 1:]
    if re.search(r"[*?]", last):
        folder, pattern = w[:pos + 1], last
    else:
        folder, pattern = w, ""
    return {"folder": folder_no_slash(folder), "pattern": pattern, "downloads": False}


def _file_step_dates(text: str, in_name: bool) -> str:
    """WfFileStepDates: the message for the first {{date:...}} whose format is
    unknown — or, in a new name, holds a character no file name may have."""
    for m in _VAR_RE.finditer(text):
        if _ahk_caseless(_ahk_strlower(_utf16_slice(m.group(1), 0, 5))) != "date:":
            continue
        fmt = m.group(1)[5:]
        if not date_format_ok(fmt):
            return (f'"{m.group(0)}" isn\'t a date format VoiceKit knows — build it from YYYY, YY, '
                    f"MMMM, MMM, MM, M, DD and D, like {{{{date:MM-DD-YYYY}}}}.")
        ch = bad_name_char(fmt) if in_name else ""
        if ch:
            what = "a control character" if ch == "control" else f'"{ch}"'
            return (f'"{m.group(0)}" would put {what} in the file name, which Windows doesn\'t '
                    f"allow — use - or . between the parts, like {{{{date:MM-DD-YYYY}}}}.")
    return ""


def _stray_braces(text: str) -> bool:
    """WfStrayBraces: a "{{" or "}}" that isn't part of a complete {{token}}."""
    rest = _VAR_RE.sub("", text)
    return "{{" in rest or "}}" in rest


def _empty_token(text: str) -> bool:
    """WfEmptyToken: a {{token}} whose name is empty once spaces and
    characters below U+0020 are taken out ("{{ }}", a tab, a line break) —
    no value can be named that, so it never resolves."""
    return any(re.sub(r"[\x00-\x20]", "", m.group(1)) == "" for m in _VAR_RE.finditer(text))


def _folder_text_problem(f: str) -> str:
    """WfFolderTextProblem: a folder written with {{values}} in it, judged by
    its text alone ("" / "not full" / a folder_problem tail). `f` = the
    folder cleaned (clean_path), one trailing backslash off."""
    ph = _VAR_RE.sub("\x01", f)
    if ph[:1] == "\x01":
        p = ph.find("\\")
        rest = ph[p + 1:] if p >= 0 else ""
    else:
        n = path_root_len(ph)
        if not n:
            return "not full"
        rest = ph[n:]
        if n > 3:
            rest = rest[1:]                       # \\server\share\<rest>
    if "/" in ph:
        return 'it contains "/"'
    if rest == "":
        return ""
    for seg in rest.split("\\"):
        if seg == "":
            return "one of its folder names is empty"
        lit = seg.replace("\x01", "")
        if lit == seg:
            tail, _norm = folder_problem("C:\\" + seg)
            if tail:
                return tail
        else:
            ch = bad_name_char(lit)
            if ch:
                return ("one of its folder names contains a control character" if ch == "control"
                        else f'one of its folder names contains "{ch}"')
    return ""


def file_step_problem(t: str, a: str, b: str, c: str = "") -> str:
    """THE authoring check of a file step — lib\\Workflow.ahk WfFileStepProblem,
    message for message (Workflow Studio's OK button and Draft With AI call
    the engine's; create_workflow calls this). t, a, b, c AS WRITTEN; returns
    "" or one sentence without the "Step N:" prefix. Other types return "".
    The rules and their order are the numbered list above WfFileStepProblem:
    for every field holding values, an empty {{ }} (nothing but spaces and
    control characters between the braces) is refused just before the
    stray-braces check; a new name is then refused when Windows reserves it
    (judged with each value standing in as "_", which can't complete a
    reserved word the way a letter could, plus ".pdf") and when its text
    outside the values, trimmed, is over 255 characters (counted in UTF-16
    units, like StrLen) — longer than any file name can be. A {{selected_file}} or
    {{downloads}} in a new name is allowed: a workflow's own value of that
    name wins at run time, and this check sees one step only."""
    a, b, c = a or "", b or "", c or ""
    t = _ahk_caseless(t or "")                  # the engine compares types with `=`
    if t == "waitfile":
        nm = _ahk_trim(a)
        if nm == "":
            return ("Give the new file a short name — later steps use it as {{name}}, "
                    "like {{Download}}.")
        if "{" in nm or "}" in nm:
            return ("Just the name here — no braces. Write  Download , then use  {{Download}}  "
                    "in later steps.")
        if "|" in nm:
            return 'The name can\'t contain "|".'
        if re.search(r"[\x00-\x1f]", nm):
            return "The name can't contain a line break or a tab."
        if _is_builtin_value_name(nm) or _ahk_strlower(nm) == "file_name":
            return f'"{nm}" is one of VoiceKit\'s own values — pick another name, like Download.'
        why = _file_step_dates(b, False)
        if why:
            return why
        if _empty_token(b):
            return ("The folder or pattern to watch has an empty {{ }} — put a name between "
                    "the braces, or take them out.")
        if _stray_braces(b):
            return ("The folder or pattern to watch has a {{ or }} that isn't part of a "
                    "{{value}} — check the braces.")
        if "\\" in b:
            folder = where_parts(b)["folder"]
            if "{{" in b:
                tail = _folder_text_problem(folder)
            elif not path_root_len(folder):
                tail = "not full"
            else:
                tail = folder_problem(folder)[0]
            if tail == "not full":
                return "The folder to watch must be a full path, like C:\\Scans."
            if tail:
                return f"The folder to watch isn't a valid folder — {tail}."
        else:
            lit = _VAR_RE.sub("", b)
            if re.search(r"[/:]", lit):
                return "The folder to watch must be a full path, like C:\\Scans."
            m = re.search(r'[\x00-\x1f"<>|]', lit)
            if m:
                what = "a control character" if ord(m.group(0)) < 32 else f'"{m.group(0)}"'
                return f"No file name can contain {what}, so nothing would ever match it."
        return waitfile_secs(c)[1]
    if t not in ("renamefile", "movefile"):
        return ""
    verb = "rename" if t == "renamefile" else "move"
    if _ahk_trim(a) == "":
        return f"Choose the file to {verb} — for example {{{{Download}}}} or {{{{selected_file}}}}."
    if re.search(r"\{\{" + _WS + r"*selected_files" + _WS + r"*\}\}", a, re.I | re.A):
        return (f"The file to {verb} can't be {{{{selected_files}}}} — use {{{{selected_file}}}}: "
                f"this step works on one file at a time.")
    if _empty_token(a):
        return (f"The file to {verb} has an empty {{{{ }}}} — put a name between the braces, "
                f"or take them out.")
    if _stray_braces(a):
        return (f"The file to {verb} has a {{{{ or }}}} that isn't part of a {{{{value}}}} "
                f"— check the braces.")
    if "{{" not in a:
        why = source_path_problem(clean_path(a))
        if why == "not full":
            return f"The file to {verb} must be a full path, or a value like {{{{Download}}}}."
        if why == "not valid":
            return f"The file to {verb} isn't a valid file path."
    if t == "renamefile":
        if _ahk_trim(b) == "":
            return "Type the new name — for example {{date}} {{Client}} W-2."
        if re.search(r"\{\{" + _WS + r"*(date)?time" + _WS + r"*\}\}", b, re.I | re.A):
            return ("The new name can't use {{time}} or {{datetime}} — they contain a colon, "
                    "which a file name can't have. Use {{date}} instead.")
        why = _file_step_dates(b, True)
        if why:
            return why
        ch = bad_name_char(_VAR_RE.sub("", _ahk_trim(b)))     # the rename trims end tabs
        if ch:
            return ("The new name isn't a valid file name — "
                    + ("it contains a control character." if ch == "control"
                       else f'it contains "{ch}".'))
        if _empty_token(b):
            return ("The new name has an empty {{ }} — put a name between the braces, or take "
                    "them out.")
        if _stray_braces(b):
            return "The new name has a {{ or }} that isn't part of a {{value}} — check the braces."
        # Windows judges a reserved name by the part before the first dot, and
        # the rename only adds the extension after the typed name: each value
        # stands in as "_" (a letter could complete one — "AU{{x}}" is not
        # AUX), so "CON.{{Client}}" is refused and "CON{{Client}}" (the value
        # joins that part) is not.
        why = file_name_problem(_ahk_trim(_VAR_RE.sub("_", b)) + ".pdf")
        if why:
            return f"The new name isn't a valid file name — {why}."
        if _utf16_len(_ahk_trim(_VAR_RE.sub("", b))) > 255:     # StrLen counts UTF-16 units
            return ("The new name is too long — Windows allows at most 255 characters in a "
                    "file name.")
        if _ahk_trim(c) != "":
            return "A renamefile step has nothing in its last field — leave it blank."
        return ""
    if _ahk_trim(b) == "":
        return "Give the folder to move it to — for example C:\\Clients\\{{Client}}."
    why = _file_step_dates(b, False)
    if why:
        return why
    if _empty_token(b):
        return ("The folder to move it to has an empty {{ }} — put a name between the braces, "
                "or take them out.")
    if _stray_braces(b):
        return ("The folder to move it to has a {{ or }} that isn't part of a {{value}} "
                "— check the braces.")
    f = clean_path(b)
    if "{{" in b:
        tail = _folder_text_problem(folder_no_slash(f))
    elif not path_root_len(folder_no_slash(f)):
        tail = "not full"
    else:
        tail = folder_problem(f)[0]
    if tail == "not full":
        return "The folder to move it to must be a full path, like C:\\Clients\\Smith."
    if tail:
        return f"The folder to move it to isn't a valid folder — {tail}."
    if not (_ahk_trim(c) == "" or _ahk_caseless(c) == "create"):
        return f'The last field is "create" (make the folder when it\'s missing) or blank — not "{c}".'
    return ""


# The user's known folders, for known_folder_shorten (lib\Workflow.ahk
# WfDownloadsDir / WfDocumentsDir / WfDesktopDir). Test hook: a dict
# {"downloads": path, "documents": path, "desktop": path} replaces the lookup
# (a test never reads or writes the real Downloads folder).
KNOWN_FOLDERS_OVERRIDE: dict | None = None
_KNOWN_FOLDER_IDS = (("downloads", "{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"),
                     ("documents", "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}", "Documents"),
                     ("desktop", "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", "Desktop"))


@functools.lru_cache(maxsize=None)
def _known_folder(guid: str) -> str:
    """SHGetKnownFolderPath by FOLDERID string, "" when Windows won't say. A
    NAME only — nothing is listed. No trailing backslash (folder_no_slash)."""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes
        g = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
        p = ctypes.c_wchar_p()
        fn = ctypes.windll.shell32.SHGetKnownFolderPath
        fn.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                       ctypes.POINTER(ctypes.c_wchar_p)]
        fn.restype = ctypes.c_long
        hr = fn(ctypes.byref(g), 0, None, ctypes.byref(p))
        out = p.value if hr == 0 and p.value else ""
        if p:
            ctypes.windll.ole32.CoTaskMemFree(p)
        return folder_no_slash(out)
    except (OSError, AttributeError, ValueError):
        return ""


def known_folders() -> list[tuple[str, str]]:
    """[(built-in name, folder)] in the engine's tie order: downloads,
    documents, desktop. Each falls back to %USERPROFILE%\\<Name>."""
    if KNOWN_FOLDERS_OVERRIDE is not None:
        return [(k, folder_no_slash(KNOWN_FOLDERS_OVERRIDE.get(k, "")))
                for k, _g, _n in _KNOWN_FOLDER_IDS]
    prof = os.environ.get("USERPROFILE", "")
    return [(k, _known_folder(g) or (f"{prof}\\{n}" if prof else ""))
            for k, g, n in _KNOWN_FOLDER_IDS]


def known_folder_shorten(path: str) -> str:
    """lib\\Workflow.ahk WfKnownFolderShorten: a LITERAL path inside the
    user's Downloads / Documents / Desktop written with {{downloads}} /
    {{documents}} / {{desktop}} — portable between PCs, and the Windows user
    name stays out of the step. Longest whole-segment, caseless match wins
    (ties: downloads, documents, desktop); anything else is unchanged."""
    if not isinstance(path, str):
        return path
    best, best_len = "", 0
    plen = _utf16_len(path)                     # StrLen / SubStr count UTF-16 units
    for name, folder in known_folders():
        f = folder.rstrip("\\")
        n = _utf16_len(f)
        if n == 0 or n <= best_len or plen < n:
            continue
        # A known folder that is a drive or share ROOT is skipped: its
        # built-in is "D:\", so "{{downloads}}\Clients" would mean
        # "D:\\Clients", which no step can use.
        if path_root_len(f + "\\") >= len(f):
            continue
        if _ahk_strlower(_utf16_slice(path, 0, n)) == _ahk_strlower(f) and \
                (plen == n or _utf16_slice(path, n, n + 1) == "\\"):
            best, best_len = "{{" + name + "}}", n
    return best + _utf16_slice(path, best_len) if best_len else path


# The step fields that take a path to ACT on (indices into type|a|b|c): a run
# target, a focus launch command, a capture command line, and the file steps'
# files and folders (waitfile's <where>, renamefile/movefile's file, movefile's
# folder). Privacy tokens and %USERPROFILE% / %TEMP% expand there; a token
# anywhere else in a step is refused (it would be typed or matched literally,
# and read_workflow returns steps verbatim) — renamefile's NEW NAME included:
# it is a name, never a path.
_STEP_PATH_FIELD = {"run": (1,), "focus": (2,), "capture": (2,),
                    "waitfile": (2,), "renamefile": (1,), "movefile": (1, 2)}
# Path fields that are files or folders the ENGINE resolves (not a command
# line): a literal Downloads / Documents / Desktop prefix there is stored as
# the built-in (known_folder_shorten), as the Studio's Browse button does. A
# run target or a capture command is left alone — {{documents}} is not
# auto-quoted in a command line, so rewriting one could split a path at a space.
_SHORTEN_PATH_TYPES = ("waitfile", "renamefile", "movefile")


def _expand_step_paths(s, shorten: bool = True):
    """A step with its path fields passed through expand_user_paths (and, in
    a file step, known_folder_shorten unless shorten=False); privacy tokens
    refused in every other field; everything else untouched."""
    if not s:
        return s
    out = list(s)
    idx = _STEP_PATH_FIELD.get(out[0], ())
    for j in range(1, len(out)):
        if j not in idx:
            _no_tokens(out[j], f"A '{out[0]}' step")
    for i in idx:
        if len(out) > i and isinstance(out[i], str):
            out[i] = expand_user_paths(out[i])
            if shorten and out[0] in _SHORTEN_PATH_TYPES:
                out[i] = known_folder_shorten(out[i])
    return tuple(out) if isinstance(s, tuple) else out


def _ahk_caseless(s: str) -> str:
    """AutoHotkey's `=`, InStr and a caseless Map fold A-Z only
    (StringCaseSense Off): "É" and "é" stay different there."""
    return re.sub(r"[A-Z]", lambda m: m.group(0).lower(), s)


def _ahk_strlower(s: str) -> str:
    """AutoHotkey's StrLower: Windows' own lower-casing, CharLowerBuffW —
    measured identical to StrLower for every character of the BMP
    (2026-11-10). Python's str.lower differs on 205 of them: it turns "İ"
    into two characters and the Kelvin sign into "k", lowers Cherokee and
    title-case digraphs, which Windows leaves alone. Falls back to A-Z only
    where Windows can't be asked."""
    if not s:
        return s
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(s)
        n = len(buf) - 1                    # UTF-16 units, as Windows counts them
        ctypes.windll.user32.CharLowerBuffW(buf, n)
        return ctypes.wstring_at(buf, n)    # every unit, an embedded NUL included
    except (OSError, AttributeError, ValueError):
        return _ahk_caseless(s)


def _utf16_len(s: str) -> int:
    """StrLen: AutoHotkey counts UTF-16 units (a character outside the BMP
    is two)."""
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def _utf16_slice(s: str, start: int, end: int | None = None) -> str:
    """SubStr by UTF-16 units (0-based start, end exclusive)."""
    b = s.encode("utf-16-le", "surrogatepass")
    return b[2 * start:(None if end is None else 2 * end)].decode("utf-16-le", "surrogatepass")


def module_step_target(name: str) -> dict:
    """The hotkey module a `module` step names -> {kind, phrase, module, body}.
    Mirrors lib\\Workflow.ahk WfModuleResolve exactly (test_module_step_target_
    matches_the_engine runs both on one bridge map): passes in precedence
    order — the phrase exactly (trimmed, caseless), then ignoring a leading
    "open " on either side, then the module's file base ("Send Number" /
    "SendNumber") — first bridge-map entry in file order within a pass.
    kind: "ok" (an isolated module with a body), "unknown", "companion" (a
    keyboard shortcut FOR another automation) or "inprocess" (runs inside
    VoiceKit.ahk, so nothing can wait for it)."""
    want = str(name or "").strip(" \t")
    out = {"kind": "unknown", "phrase": want, "module": "", "body": ""}
    if not want:
        return out

    def no_open(s):
        return re.sub(r"(?i)^open\s+", "", s.strip(" \t"), flags=re.ASCII)

    def file_base(f):
        return re.sub(r"(?i)^hotkeys\\|\.ahk$", "", f)

    want_base = to_base(clean_phrase(want))
    entries = get_bridge_map()["entries"]
    passes = (
        lambda e: _ahk_caseless(e["phrase"]) == _ahk_caseless(want),
        lambda e: _ahk_caseless(no_open(e["phrase"])) == _ahk_caseless(no_open(want)),
        lambda e: bool(want_base) and _ahk_caseless(file_base(e["file"])) == _ahk_caseless(want_base),
    )
    hit = next((e for match in passes for e in entries if match(e)), None)
    if hit is None:
        return out
    out["phrase"] = hit["phrase"]
    if re.search(r"(?i)\.hotkey\.ahk$", hit["file"]):
        out["kind"] = "companion"
        return out
    out["module"] = file_base(hit["file"])
    body = REPO_ROOT / _body_rel(out["module"])
    out["body"] = str(body)
    out["kind"] = "ok" if body.is_file() else "inprocess"
    return out


def _module_step_refusal(m: dict, name: str) -> str:
    """Why a module step can't run `name` (WfModuleRefusal, in MCP terms)."""
    if m["kind"] == "unknown":
        return (f"no hotkey module answers to '{str(name).strip()}' — list_automations shows each "
                f"module's voice_phrase (hotkey_modules).")
    if m["kind"] == "companion":
        return (f"'{m['phrase']}' is a companion hotkey (a keyboard shortcut for another "
                f"automation), not a hotkey module — a module step runs hotkey modules only.")
    return (f"module '{m['phrase']}' runs inside VoiceKit (isolate=False), so a workflow can't "
            f"wait for it to finish. Recreate it with create_hotkey_module(..., isolate=True) — "
            f"same name: the key and its Voice Access pairing are kept.")


@_phrase_form_create(lambda b: _steps_file(b).exists() or _macro_file(b).exists(),
                     refuse_loop=True, kind="workflow", replaces="workflow")
def create_workflow(name: str, steps: list) -> dict:
    phrase, base = _require_name(name)
    if not steps:
        raise VoiceKitError("A workflow needs at least one step.")
    # Path-taking fields accept what a response showed (%USERPROFILE%\...,
    # %TEMP%\...): the engine's Run() expands no variables, so store the real
    # path — exactly what passing the real path would have stored.
    # The file steps' authoring check reads the paths as GIVEN (expanded, not
    # yet shortened to {{documents}}\...): a literal folder under Documents
    # gets the full folder check, like one anywhere else.
    as_given = [_expand_step_paths(s, shorten=False) for s in steps]
    steps = [_expand_step_paths(s) for s in steps]
    depth = 0
    for i, s in enumerate(steps):
        if not s or s[0] not in STEP_TYPES:
            raise VoiceKitError(f"Step {i + 1}: unknown type '{s[0] if s else ''}'. "
                                f"Valid types: {', '.join(STEP_TYPES)}.")
        t = s[0]
        a = str(s[1]).strip() if len(s) >= 2 and s[1] is not None else ""
        b = str(s[2]).strip() if len(s) >= 3 and s[2] is not None else ""
        c = str(s[3]).strip() if len(s) >= 4 and s[3] is not None else ""
        # Every semantic check lives HERE, not in the MCP schema's to_abc: this
        # module is also imported directly (the fallback surface when the MCP
        # connection is down), and a guard that only the server applied let a
        # malformed drag or an empty click through that door.
        if t == "run" and not a:
            raise VoiceKitError(f"Step {i + 1}: a 'run' step needs a target — a program, "
                                f"file, folder or https:// URL.")
        if t in ("focus", "waitwin", "close", "move", "drag",
                 "click", "dblclick", "rclick", "hover") and not a:
            raise VoiceKitError(f"Step {i + 1}: a '{t}' step needs a window (e.g. "
                                f"'ahk_exe notepad.exe' or part of its title).")
        if t in ("text", "keys") and not (len(s) >= 2 and str(s[1] or "")):
            raise VoiceKitError(f"Step {i + 1}: a '{t}' step needs something to "
                                f"{'type' if t == 'text' else 'send'}.")
        if t in ("click", "dblclick", "rclick", "hover"):
            if not b and not c:
                raise VoiceKitError(f"Step {i + 1}: a '{t}' step needs an element name "
                                    f"(preferred) or a window-relative 'x,y' position.")
            if c and not _XY_RE.match(c):
                raise VoiceKitError(f"Step {i + 1}: a '{t}' position must be window-relative "
                                    f"'x,y' in whole pixels (got '{c}').")
        if t == "drag" and not _DRAG_RE.match(c):
            raise VoiceKitError(f"Step {i + 1}: a 'drag' step needs 'x1,y1,x2,y2' — the "
                                f"window-relative press and release points (got '{c}').")
        if t == "move" and b not in MOVE_POSITIONS:
            raise VoiceKitError(f"Step {i + 1}: a 'move' step needs a position: "
                                f"{', '.join(MOVE_POSITIONS)} (got '{b}').")
        # ask|label|suggestion| — a blank label would collapse every input
        # into the engine's "Input" fallback; require one at create time.
        if s[0] == "ask" and not (len(s) >= 2 and str(s[1]).strip()):
            raise VoiceKitError(f"Step {i + 1}: an 'ask' step needs a label (what to ask the user for).")
        # A password (is_secret_input) is never saved, so it has no suggested
        # answer — the Studio's Add Step refuses one too. Steps read back from
        # read_workflow carry "(hidden)" there and land here as well.
        if t == "ask" and len(s) >= 3 and str(s[2] if s[2] is not None else "") != "" \
                and is_secret_input(a):
            raise VoiceKitError(f"Step {i + 1}: '{a}' is a password, which is asked on the user's "
                                f"screen each run and never saved, so it can't have a suggested "
                                f"answer. Leave the suggestion empty.")
        # collect|label|element| — same rule: a blank label would collapse
        # every collected value into the engine's "Collected" fallback column.
        if s[0] == "collect" and not (len(s) >= 2 and str(s[1]).strip()):
            raise VoiceKitError(f"Step {i + 1}: a 'collect' step needs a label "
                                f"(the sheet column the value is saved under).")
        # wait|ms| — whole milliseconds, or a RANGE ("600-1400") that pauses a
        # random amount in between. lib\Workflow.ahk WfWaitMs is the engine-side
        # parser; keep this in step with it.
        if s[0] == "wait":
            ms = str(s[1]).strip() if len(s) >= 2 else ""
            if not WAIT_MS_RE.match(ms):
                raise VoiceKitError(f"Step {i + 1}: a 'wait' step needs whole milliseconds "
                                    f"(e.g. 1500) or a range (e.g. 600-1400), got '{ms}'.")
        # set|name|value| — a nameless value can never be referenced, and
        # braces in the name mean the author confused it with a {{reference}}.
        if s[0] == "set":
            nm = str(s[1]).strip() if len(s) >= 2 else ""
            if not nm:
                raise VoiceKitError(f"Step {i + 1}: a 'set' step needs a name "
                                    f"(what later steps write as {{{{name}}}}).")
            if "{" in nm or "}" in nm:
                raise VoiceKitError(f"Step {i + 1}: a 'set' name goes in without braces "
                                    f"— use 'Greeting', then {{{{Greeting}}}} in later steps.")
        # capture|name|command|seconds — same naming rule as set (a name is
        # what later steps write as {{name}}); a command to run; and a
        # timeout that is blank (the engine's 30 s) or a positive number of
        # seconds. lib\Workflow.ahk WfCaptureSecs would quietly read junk as
        # 30, so junk is refused here, where the author can still fix it.
        if s[0] == "capture":
            if not a:
                raise VoiceKitError(f"Step {i + 1}: a 'capture' step needs a name "
                                    f"(what later steps write as {{{{name}}}}).")
            if "{" in a or "}" in a:
                raise VoiceKitError(f"Step {i + 1}: a 'capture' name goes in without braces "
                                    f"— use 'Invoice Data', then {{{{Invoice Data}}}} in later steps.")
            if not b:
                raise VoiceKitError(f"Step {i + 1}: a 'capture' step needs a command to run.")
            if c and not (CAPTURE_SECS_RE.match(c) and float(c) > 0):
                raise VoiceKitError(f"Step {i + 1}: a 'capture' timeout must be a positive "
                                    f"number of seconds, or blank for 30 (got '{c}').")
        # module|module|seconds| — an ISOLATED module that exists now (the
        # engine would only find out mid-run), and a wait the engine won't
        # quietly read as 60. Stored as its bridge-map phrase, which is what
        # the Studio's dropdown shows and saves.
        if t == "module":
            if not a:
                raise VoiceKitError(f"Step {i + 1}: a 'module' step needs the hotkey module to "
                                    f"run — its voice phrase or name, as list_automations shows it.")
            if b and not (CAPTURE_SECS_RE.match(b) and 0 < float(b) <= MODULE_MAX_SECS):
                raise VoiceKitError(f"Step {i + 1}: a 'module' wait must be a positive number of "
                                    f"seconds up to {MODULE_MAX_SECS}, or blank for 60 (got '{b}').")
            m = module_step_target(a)
            if m["kind"] != "ok":
                raise VoiceKitError(f"Step {i + 1}: {_module_step_refusal(m, a)}")
            steps[i] = ("module", m["phrase"], b, "")
        # fill|window|label|value — a window and a label to find the box by;
        # the value must be GIVEN ("" clears the box, so a forgotten value
        # must not silently become a clear) and be one line (SendText turns a
        # line break into Enter, which submits a web form). The value is NOT
        # stripped: spaces may matter to the box, and the engine types it as is.
        if t == "fill":
            if not a:
                raise VoiceKitError(f"Step {i + 1}: a 'fill' step needs a window (e.g. "
                                    f"'ahk_exe chrome.exe' or part of its title).")
            lab = fill_label(str(s[2]) if len(s) >= 3 and s[2] is not None else "")
            if lab["err"]:
                raise VoiceKitError(f"Step {i + 1}: a 'fill' step {lab['err']}.")
            if len(s) < 4 or s[3] is None:
                raise VoiceKitError(f"Step {i + 1}: a 'fill' step needs a value — '' clears "
                                    f"the box, so an empty value has to be given on purpose.")
            if "\n" in str(s[3]) or "\r" in str(s[3]):
                raise VoiceKitError(f"Step {i + 1}: a 'fill' value can't contain a line break "
                                    f"(it would press Enter and could submit the form) — use a "
                                    f"'text' step for multi-line text.")
        # waitfile / renamefile / movefile — ONE check, the engine's own
        # (file_step_problem = WfFileStepProblem, word for word), run on the
        # fields AS WRITTEN (not the stripped a/b/c above: the engine trims
        # where it trims, and a " create" flag is refused there too). Path
        # fields expanded but NOT yet shortened to {{downloads}} /
        # {{documents}} / {{desktop}} (as_given): a shortened folder holds a
        # {{token}}, and a literal one deserves the full check.
        if t in ("waitfile", "renamefile", "movefile"):
            raw = [("" if x is None else str(x))
                   for x in (list(as_given[i][1:4]) + ["", "", ""])[:3]]
            why = file_step_problem(t, *raw)
            if why:
                raise VoiceKitError(f"Step {i + 1}: {why}")
        # if|window|element|condType — reject a blank window or bad condType at
        # create time (the engine would otherwise mis-branch or stop mid-run).
        if s[0] == "if":
            if not (len(s) >= 2 and str(s[1]).strip()):
                raise VoiceKitError(f"Step {i + 1}: an 'if' step needs a window to check.")
            cond = s[3] if len(s) >= 4 else ""
            if cond == "clipboardchanged":
                raise VoiceKitError(f"Step {i + 1}: 'clipboardchanged' only works on a waitfor "
                                    f"step, not an if — 'changed' needs a before-value that an "
                                    f"if has no way to supply.")
            if cond not in IF_CONDS:
                raise VoiceKitError(f"Step {i + 1}: 'if' condition must be one of "
                                    f"{', '.join(IF_CONDS)} (got '{cond}').")
            if cond in CONDS_NEEDING_ELEMENT and not (len(s) >= 3 and str(s[2]).strip()):
                raise VoiceKitError(f"Step {i + 1}: '{cond}' needs something to look for.")
            depth += 1
        # waitfor|window|element|condType[,seconds] — a wrong condType would
        # stop the run, and a missing window would make WinExist("") match
        # whatever the previous step touched.
        elif s[0] == "waitfor":
            raw = s[3] if len(s) >= 4 else ""
            cond, _, secs = str(raw).partition(",")
            cond = cond.strip()
            if cond not in WAIT_CONDS:
                raise VoiceKitError(f"Step {i + 1}: 'waitfor' condition must be one of "
                                    f"{', '.join(WAIT_CONDS)} (got '{cond}').")
            if secs.strip():
                try:
                    if float(secs) <= 0:
                        raise ValueError
                except ValueError:
                    raise VoiceKitError(f"Step {i + 1}: 'waitfor' seconds must be a "
                                        f"positive number (got '{secs.strip()}').")
            if cond != "clipboardchanged" and not (len(s) >= 2 and str(s[1]).strip()):
                raise VoiceKitError(f"Step {i + 1}: a 'waitfor' step needs a window to watch.")
            if cond in CONDS_NEEDING_ELEMENT and not (len(s) >= 3 and str(s[2]).strip()):
                raise VoiceKitError(f"Step {i + 1}: '{cond}' needs something to wait for.")
        elif s[0] == "else":
            if depth == 0:
                raise VoiceKitError(f"Step {i + 1}: 'else' has no matching 'if' above it.")
        elif s[0] == "endif":
            if depth == 0:
                raise VoiceKitError(f"Step {i + 1}: 'endif' has no matching 'if' above it.")
            depth -= 1
    if depth > 0:
        raise VoiceKitError(f"{depth} 'if' step(s) are missing a matching 'endif'.")
    macro, _txt, kind = _macro_info(base)
    if kind == "tool":
        raise VoiceKitError(f"'{space_out(base)}' is one of VoiceKit's own tools, so it "
                            f"can't be a workflow name. Pick another name.")
    _refuse_tool_name(base)
    if kind and kind != "workflow_stub":
        raise VoiceKitError(f"A hand-written macro named '{base}' already exists. "
                            f"Pick another name.")
    steps_file = _steps_file(base)
    # A replace snapshots both files first: a stub that fails its load check
    # (a lib file mid-edit, say) puts the OLD workflow back byte for byte —
    # this used to delete the very workflow it was replacing.
    replacing = steps_file.exists()
    # A brand-new workflow must not take an 'open loop <name>' entry that
    # already answers for something else (its own, from an earlier save,
    # comes with its steps file or its stub). NewAutomation.ahk
    # NewWorkflowFiles refuses the same.
    if not replacing and not macro.exists():
        _ensure_voice_dir()
        if (VOICE_MACROS / f"loop {space_out(base)}.lnk").exists():
            raise VoiceKitError(f'The voice phrase "open loop {space_out(base)}" is already taken '
                                f"by another Start Menu entry. Pick another name.")
    # Checked as a copy and moved into place, steps file and stub alike
    # (_swap_validated_all): a run started during a replace's load check reads
    # the old workflow whole, never a new steps file behind an unchecked stub.
    snap = _swap_validated_all([(steps_file, steps_to_text(phrase, steps), None),
                                (macro, workflow_stub(phrase, base),
                                 "The generated workflow stub failed to load, so nothing was "
                                 "changed:")])
    disp = space_out(base)
    link = VOICE_MACROS / f"{disp}.lnk"
    # A shortcut that can't be made puts the old workflow back (or removes
    # the new one) along with any shortcut this call made.
    with _undo_unless_finished(snap, link, VOICE_MACROS / f"loop {disp}.lnk",
                               replaced=snap.prev(steps_file) is not None):
        _ensure_voice_dir()
        if not link.exists():
            make_shortcut(str(link), str(macro))
        loop_link = make_loop_shortcut(base, disp)   # companion 'loop <disp>' entry (repeats until stopped)
    log(f"workflow | {phrase} | workflows\\{base}.steps.txt")
    # What the caller needs next: the phrase (its loop is "open loop <name>"),
    # whether an old workflow was replaced, and what a run will ask for — a
    # {{Name}} typo shows up here as an input nobody meant, without a second
    # call. Inputs are read from the steps as stored (read_workflow's rule).
    out = {"voice_phrase": f"open {disp}"}
    if replacing:
        out["replaced"] = True
    stored = [{"type": s[0], "a": str(s[1]) if len(s) > 1 and s[1] is not None else "",
               "b": str(s[2]) if len(s) > 2 and s[2] is not None else "",
               "c": str(s[3]) if len(s) > 3 and s[3] is not None else ""} for s in steps]
    inputs = _input_labels(stored)
    out["inputs"] = inputs
    secret = [l for l in inputs if is_secret_input(l)]
    if secret:
        out["secret_inputs"] = secret
    # A replace touches only the steps file and the stub: the companion hotkey
    # (and its hand-made Voice Access pairing) and the Start Menu shortcuts
    # stay. Say which key survived, the way list_automations shows
    # it ("hotkey", omitted when there is none), so nobody has to list to check.
    combo = _companion_combos().get(base.lower())
    if combo:
        out["hotkey"] = combo
        out["note"] = (f"Its companion hotkey {combo} was kept." if replacing
                       else f"It answers to the companion hotkey {combo}.")
    return out


# ---------------------------------------------------------------------------
# Read / list
# ---------------------------------------------------------------------------
# VoiceKit's own tools: listed separately, never deletable through MCP.
_BUILTINS = {"NewAutomation", "WorkflowStudio", "RecordMySteps", "VoiceKitHelp", "VoiceKitHome", "AskAI"}
# Deletion guard compares case-insensitively: spoken names round-trip through
# CleanPhrase's Title Case ("Ask AI" -> base "AskAi"), and NTFS would happily
# match AskAi.ahk to AskAI.ahk — an exact-case check would not protect it.
_BUILTINS_LOWER = {b.lower() for b in _BUILTINS}
# Shipped tools that are delete-protected but stay EDITABLE through
# update_macro / edit_macro (a hand-written tool someone may well want to fix
# in place — Split Pages is the case that prompted this; Sort Files is the
# second). lib\_Common.ahk VkEditableTools is the AHK list.
_DELETE_PROTECTED_LOWER = _BUILTINS_LOWER | {"splitpages", "sortfiles"}


def _body_status_file(base: str) -> Path:
    """logs\\body-status-<Base>.txt — mirrors lib\\_Common.ahk BodyStatusFile."""
    # Sanitized out here, not inline: a backslash inside an f-string
    # expression is a syntax error before Python 3.12.
    safe = re.sub(r"[^\w\-]", "", base)
    return REPO_ROOT / "logs" / f"body-status-{safe}.txt"


def body_status(base: str) -> dict | None:
    """The latest line a long-running hotkey body published, or None.

    A body runs in its own process and may run for hours; BodyStatus() in
    _Common.ahk lets it say where it got to, and this is the read half. `age`
    is seconds since the line was written — a body that died leaves a line
    that simply stops getting newer, which is the distinction a caller needs.
    """
    return _status_line(_body_status_file(base))


def _cap_text(s: str, cap: int) -> str:
    """`s` cut to `cap` characters, ' ...' marking a cut (the dialog scan's
    wording)."""
    return s if len(s) <= cap else s[:cap].rstrip() + " ..."


def _status_line(f: Path) -> dict | None:
    """{text, when, age_seconds} from a one-line '<yyyyMMddHHmmss>|<text>'
    status file (BodyStatus's, and VkStatus's status.txt in a run's
    folder), or None."""
    if not f.exists():
        return None
    try:
        raw = _read_text_any(f).strip()
    except OSError:
        return None
    if not raw:
        return None
    stamp, _, text = raw.partition("|")
    # Capped: VkStatus / BodyStatus write whatever they are given (a page's
    # text, a joined list), and every reply and listing carries the line.
    out = {"text": _cap_text(text or raw, ALERT_TEXT_CAP), "when": stamp}
    age = _age_seconds(stamp)
    if age is not None:
        out["age_seconds"] = age
    return out


def _body_stop_file(base: str) -> Path:
    """logs\\body-stop-<Base>.flag — mirrors lib\\_Common.ahk BodyStopFile.
    Same sanitize as _body_status_file: the two sides must derive the same
    name or a graceful stop can never happen."""
    safe = re.sub(r"[^\w\-]", "", base)
    return REPO_ROOT / "logs" / f"body-stop-{safe}.flag"


def _body_lastrun_file(base: str) -> Path:
    """logs\\body-lastrun-<Base>.txt — mirrors lib\\_Common.ahk BodyLastRunFile
    (AutoHotkey's \\w is ASCII, hence re.A). BodySingleInstance writes
    '<when>|<body mtime>|<press|workflow>' there on every REAL run of a body
    (never a test or dry run, never a .draft.ahk), both stamps local
    yyyyMMddHHmmss."""
    safe = re.sub(r"[^\w\-]", "", base, flags=re.A)
    return REPO_ROOT / "logs" / f"body-lastrun-{safe}.txt"


def _body_lastrun(base: str) -> dict | None:
    """{when, mtime, via} of the body's last real run, or None."""
    try:
        raw = _read_text_any(_body_lastrun_file(base)).strip()
    except OSError:
        return None
    parts = raw.split("|")
    if len(parts) < 3 or not re.fullmatch(r"\d{14}", parts[0]):
        return None
    return {"when": parts[0], "mtime": parts[1], "via": parts[2]}


def _lastrun_fields(base: str, with_run: bool = False) -> dict:
    """not_run_since_edit (True only) for an isolated module whose body has
    changed since its last real run, or has no record of one: the user's
    next press is then the first of this code (a test or dry run never
    counts). with_run adds last_real_run {when, via}."""
    body = REPO_ROOT / _body_rel(base)
    try:
        mtime = datetime.fromtimestamp(int(body.stat().st_mtime))
    except (OSError, ValueError, OverflowError):
        return {}
    rec = _body_lastrun(base)
    out: dict = {}
    try:
        seen = datetime.strptime(rec["mtime"], "%Y%m%d%H%M%S") if rec else None
    except ValueError:
        seen = None
    # Exactly one hour apart still matches: AutoHotkey's FileGetTime turns a
    # time stamp into local time with today's daylight-saving offset where
    # Python uses the one of that date (measured 2026-12-23 in winter: a
    # 1 July 12:00 mtime reads 11:00 in AutoHotkey, 12:00 here;
    # test_lastrun_stamp_ahk_writes_reads_as_run_in_python runs the real
    # write). An edit exactly 3600 s after the recorded time is the price.
    if seen is None or abs((mtime - seen).total_seconds()) not in (0, 3600):
        out["not_run_since_edit"] = True
    if with_run and rec is not None:
        out["last_real_run"] = {"when": rec["when"], "via": rec["via"]}
    return out


def _body_processes() -> list:
    """Every running isolated-module body: [{base, pid, started}].

    Matched on OUR interpreter's basename (honors VOICEKIT_AHK) running a
    script under a hotkeys\\bodies\\ folder — the same shape the feedback's
    hand-rolled PowerShell hack matched, but anchored on the path segments
    and the .body.ahk suffix so a coincidental substring can't be caught —
    and on REPO_ROOT, so a same-named body from another VoiceKit tree is
    never listed (or stopped) as this one's. A _FailedScan when the process
    scan failed (see _scan_failed)."""
    prefix = re.escape(str(REPO_ROOT))
    rows = _ahk_processes()
    if _scan_failed(rows):
        return rows
    out = []
    for row in rows:
        m = re.search(prefix + r"\\hotkeys\\bodies\\([^\\/:*?\"<>|]+)\.body\.ahk",
                      row["cmd"], re.I)
        if m:
            out.append({"base": m.group(1), "pid": row["pid"], "started": row["started"]})
    return out


# --- A body sitting on a dialog ----------------------------------------------
# 2026-10-14 feedback ("Karbon File"): an uncaught error in a body showed
# AutoHotkey's error dialog, the process stayed alive behind it, and
# BodySingleInstance quietly refused every later press — the user saw "it's
# hung", and read_module_status said only "running". So both status tools now
# look at the body's visible top-level windows. Shapes MEASURED 2026-10-14
# (AutoHotkey 2.0.26, a script that calls a missing method, its windows read
# with EnumWindows/EnumChildWindows): the error dialog is a '#32770' titled
# with the script's file name, its message in a RICHEDIT50W ("Error: ...",
# the failing line marked with U+25B6, then "Show call stack »") and buttons
# Abort / Help / Edit / Reload / ExitApp / Continue; a MsgBox is a '#32770'
# with its text in a Static and its own buttons. Read-only: WM_GETTEXT with
# SMTO_ABORTIFHUNG (a hung window answers nothing, never blocks the call); a
# plain Edit (an InputBox's typed answer) is never read.
_DIALOG_TEXT_CAP = 600
_WM_GETTEXT = 0x000D
_SMTO_ABORTIFHUNG = 0x0002
_USER32: dict = {}
_USER32_LOCK = threading.Lock()


def _user32() -> dict:
    """user32 entry points for reading windows, declared once (ctypes)."""
    with _USER32_LOCK:
        if _USER32:
            return _USER32
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.restype = wintypes.BOOL
        u.EnumWindows.argtypes = (proto, wintypes.LPARAM)
        u.EnumChildWindows.restype = wintypes.BOOL
        u.EnumChildWindows.argtypes = (wintypes.HWND, proto, wintypes.LPARAM)
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        u.GetClassNameW.restype = ctypes.c_int
        u.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = (wintypes.HWND,)
        u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        u.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                          wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                          ctypes.POINTER(ctypes.c_size_t))
        _USER32.update(u=u, proto=proto, ctypes=ctypes, wintypes=wintypes)
        return _USER32


def _win_class(h) -> str:
    api = _user32()
    buf = api["ctypes"].create_unicode_buffer(256)
    api["u"].GetClassNameW(h, buf, 256)
    return buf.value


def _win_text(h, cap: int = 8192) -> str:
    """A window's text by WM_GETTEXT, bounded: "" when it doesn't answer
    within 300 ms (SMTO_ABORTIFHUNG — a hung window is skipped at once)."""
    api = _user32()
    ct = api["ctypes"]
    buf = ct.create_unicode_buffer(cap)
    res = ct.c_size_t()
    ok = api["u"].SendMessageTimeoutW(h, _WM_GETTEXT, cap, ct.addressof(buf),
                                      _SMTO_ABORTIFHUNG, 300, ct.byref(res))
    return buf.value if ok else ""


def _dialog_report(title: str, statics: list, rich: list, buttons: list) -> dict:
    """{title, text, kind, buttons[, failing_line]} for one dialog. kind is
    'error' / 'warning' for AutoHotkey's own error dialog (its RichEdit text
    starts 'Error' / 'Warning', or it carries the ExitApp + Continue buttons
    only that dialog has — measured, see above), else 'message'."""
    names = [b.replace("&", "").strip() for b in buttons if b.strip()]
    body = "\n".join(t for t in rich if t.strip()) or "\n".join(statics)
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    lead = body.lstrip()
    kind = "message"
    failing = ""
    if rich and (lead.startswith(("Error", "Warning")) or
                 {"ExitApp", "Continue"} <= set(names)):
        kind = "warning" if lead.startswith("Warning") else "error"
        body = re.sub(r"\n*Show call stack\s*»?\s*$", "", body)
        m = re.search(r"^▶\s*(.+)$", body, re.M)       # the failing line's marker
        if m:
            failing = m.group(1).strip()
    text = re.sub(r"\n{3,}", "\n\n", body).strip()
    if len(text) > _DIALOG_TEXT_CAP:
        text = text[:_DIALOG_TEXT_CAP].rstrip() + " ..."
    out = {"title": title, "text": text, "kind": kind, "buttons": names}
    if failing:
        out["failing_line"] = failing
    return out


def _process_dialogs(pids) -> list[dict]:
    """Every VISIBLE dialog ('#32770' top-level window) the given processes
    show, as _dialog_report dicts with the owning pid. [] on any failure:
    this is a courtesy on a status answer, never a reason for it to fail."""
    want = {int(p) for p in pids or () if _as_int(p, 0)}
    if not want:
        return []
    try:
        api = _user32()
        u, ct, wt = api["u"], api["ctypes"], api["wintypes"]
        tops: list = []

        def on_top(h, _lp):
            if u.IsWindowVisible(h):
                pid = wt.DWORD()
                u.GetWindowThreadProcessId(h, ct.byref(pid))
                if pid.value in want and _win_class(h) == "#32770":
                    tops.append((int(pid.value), h))
            return True
        u.EnumWindows(api["proto"](on_top), 0)
        out = []
        for pid, h in tops:
            statics: list = []
            rich: list = []
            buttons: list = []

            def on_child(c, _lp):
                if u.IsWindowVisible(c):
                    cls = _win_class(c).lower()
                    if cls == "static":
                        statics.append(_win_text(c))
                    elif cls.startswith("richedit"):
                        rich.append(_win_text(c))
                    elif cls == "button":
                        buttons.append(_win_text(c, 256))
                return True
            u.EnumChildWindows(h, api["proto"](on_child), 0)
            rep = _dialog_report(_win_text(h, 512), statics, rich, buttons)
            rep["pid"] = pid
            out.append(rep)
        # An error dialog first: it is the one that explains the hang.
        out.sort(key=lambda d: 0 if d["kind"] == "error" else 1)
        return out
    except Exception:               # noqa: BLE001
        return []


def _dialog_note(d: dict) -> str:
    what = {"error": "an error dialog", "warning": "a warning dialog"}.get(d.get("kind"),
                                                                          "a dialog")
    return (f"Alive, but sitting on {what} ({d.get('title') or 'untitled'!r}) — presses "
            f"of its key are ignored until it's closed; stop_module ends it.")


# Worked examples shipped as readable code. Not generator templates —
# nothing fills these in; they are copied and edited. They live here rather
# than in a tool description because an MCP-only client (Claude Desktop) has
# no filesystem access, so "it's in templates\" would be no answer at all.
REFERENCES = {
    "web-scrape": (
        "templates/web-scrape-body.ahk",
        "Worked scraper body: search term -> walk results by keyboard -> "
        "capture each in a background tab -> dedupe -> resumable queue. "
        "Copy into hotkeys\\bodies\\<Base>.body.ahk and edit the CONFIGURE ME "
        "block. Distilled from a real harvest of a few hundred listings.",
    ),
    "web-table": (
        "templates/web-table-body.ahk",
        "Worked body: read a paginated table in place over UIA - header row -> "
        "column map, rows -> records, Next page and a check that the page really "
        "turned (row count / first / last row changed, read twice), resumable. "
        "Copy into hotkeys\\bodies\\<Base>.body.ahk and edit CONFIGURE ME.",
    ),
}

# read_reference('common'): only these lib\_Common.ahk functions are meant for
# automations; the rest of the file is VoiceKit's own (snippet files, the
# master, the watchdog, generators, deletes). Each must carry a 'Returns '
# line (test_library_functions_state_what_they_return).
COMMON_AUTHOR_HELPERS = (
    "EnsureDir", "Notify", "RunOrActivate", "Log", "RobustMove", "JoinList",
    "ComSpecPath", "VkTestMode", "VkDryRun", "VkResult", "VkPythonExe", "VkLongPath",
    "VkStatus", "VkAlert", "VkFinish", "VkFixtureDir", "BodyStatus", "BodyStatusDone",
    "BodyStatusRead", "BodyStopRequested", "BodySingleInstance",
)


# Library references: a function list GENERATED from the library's source on
# every read (_library_reference), so it can never drift from what the file
# defines. Only the preamble is written here — the rules that hold for every
# function, which the source spreads over its long header. Never a hand-kept
# function list (2026-10-12 feedback: UIA.ahk's functions were discoverable
# only by reading the source, a snippet call every session).
LIBRARY_REFERENCES = {
    "uia": (
        "lib/UIA.ahk",
        "Every lib\\UIA.ahk function — signature exactly as defined (with the "
        "optional &why out-params), a '->' line saying what it returns (the empty "
        "/ failure value too) and the comment above it, in file order, "
        "generated from the source on each read. Pre-included in run_ahk_snippet.",
        "Rules that hold for everything below:\n"
        "- Never point it at your own process: UIA against a window of the calling "
        "script deadlocks (no timeout, nothing to catch). UiaFromWindow / UiaFromPoint "
        "/ UiaFocused refuse one and return \"\". Use it from a hotkey body, a macro or "
        "run_ahk_snippet — never inside VoiceKit.ahk.\n"
        "- Nothing throws: a miss is \"\" / 0 / false / an empty array. Every find "
        "takes a trailing optional &why — \"\" on success, else why it came back empty "
        "(no match after N ms, window gone, the search failed: <error>). Pass it "
        "whenever an empty answer would surprise you.\n"
        "- Elements are ComValue wrappers (VT_UNKNOWN), released automatically. Two "
        "finds of one control give two wrappers: compare with UiaSameElement, never =.\n"
        "- UiaRect returns an OBJECT {x, y, w, h}, or \"\" when the element has no "
        "rectangle (offscreen or virtualized) — check IsObject() before member access.\n"
        "- Search from the WINDOW (UiaFind*, UiaFindCond, UiaFindAllCond). A FindFirst "
        "/ FindAll started from a SUB-element can return an element OUTSIDE it in "
        "Chrome — plausible and wrong; UiaFindFirst / UiaFindElements check and fall "
        "back to walking (UiaFindFirstWalk). Never ComCall(5/6) raw from a sub-element.\n"
        "- Web pages virtualize: only content near the viewport is in the tree, so a "
        "miss may need scrolling (UiaScrollIntoView) or a direct URL.\n"
        "- A dump or find that depends on page state: UiaTreeFingerprint before and "
        "after tells \"the page changed\" from \"my find is wrong\" — it is \"\" when "
        "the walk ran out of time (stats.timeHit: not comparable), and with "
        "stats.budgetHit covers only the nodes visited.",
    ),
    "browser": (
        "lib/Browser.ahk",
        "Every lib\\Browser.ahk function (keyboard-driven browser helpers: "
        "verify the domain before typing, grab page text, type-and-read-back) "
        "with its signature and return value, "
        "generated from the source on each read. Pre-included in run_ahk_snippet.",
        "Rules that hold for everything below:\n"
        "- It #Includes lib\\UIA.ahk and lib\\Clip.ahk itself, and has UIA.ahk's "
        "out-of-process rule: a body, a macro or run_ahk_snippet, never VoiceKit.ahk.\n"
        "- These helpers ACTIVATE the window and send real keystrokes (^l, ^a, ^c, "
        "Esc, Enter): while one runs the browser owns the keyboard.\n"
        "- Anything that copies restores the clipboard (lib\\Clip.ahk ClipCapture).\n"
        "- Failure is \"\" / false, never an exception. After a false from "
        "BrowserTypeVerified, never press Enter blind.",
    ),
    "common": (
        "lib/_Common.ahk",
        "The lib\\_Common.ahk helpers meant for automations (progress, alerts and a "
        "final message, test and dry-run checks, the result channel, fixtures, "
        "Python, files), generated from the source on each read. Every body and "
        "code macro includes it; pre-included in run_ahk_snippet.",
        "Rules that hold for everything below:\n"
        "- Included by every hotkey body (#Include \"%A_ScriptDir%\\..\\..\\lib\\_Common.ahk\"), "
        "every code macro (#Include \"%A_ScriptDir%\\..\\lib\\_Common.ahk\"), run_ahk_snippet "
        "and VoiceKit.ahk itself.\n"
        "- Only the helpers listed here are meant for automations. The rest of the file "
        "is VoiceKit's own (the master, the watchdog, generators, deletes): its names are "
        "still taken at the top level of your code, but they are not an interface.\n"
        "- A message at the END of a run is VkFinish (it frees the hotkey at once; it ends "
        "the script without unwinding, so a finally around it never runs: call it last, "
        "outside any try, cleanup before it or in OnExit); a message mid-run is VkAlert (on "
        "a run started over the MCP it is recorded, not shown, and answers the box's "
        "DEFAULT button, as a test run does); progress is VkStatus.",
        COMMON_AUTHOR_HELPERS,
    ),
    "excel": (
        "lib/Excel.ahk",
        "Every lib\\Excel.ahk function (attach to Excel, pick a workbook, retry while "
        "it is busy, read ranges and tables as rows, a hidden instance for fixtures, "
        "what Excel is doing), generated from the source on each read. Not "
        "pre-included anywhere: #Include it.",
        "Rules that hold for everything below:\n"
        "- Out-of-process only: a body (#Include \"%A_ScriptDir%\\..\\..\\lib\\Excel.ahk\"), a "
        "macro (\"%A_ScriptDir%\\..\\lib\\Excel.ahk\") or a run_ahk_snippet probe (#Include it by "
        "its full path) - never VoiceKit.ahk: a busy Excel holds a COM call for seconds. It "
        "is not in run_ahk_snippet's prelude.\n"
        "- Nothing throws: a miss is \"\" / 0 / false / an empty array, with a trailing &why. "
        "An error cell (#N/A, #DIV/0!...) reads as Excel's own text.\n"
        "- Excel refuses calls while a cell is being edited or a dialog is open: every read "
        "and write here retries through ExcelTry; ExcelErrorText turns a code into a "
        "sentence.\n"
        "- Pick a workbook by its file name (ExcelWorkbook): a synced workbook's FullName "
        "is a web address.\n"
        "- A COM write clears Excel's undo history (reported): ask before writing into a "
        "workbook the user has open. A formula written into an empty table column fills "
        "the whole column when AutoCorrect.AutoFillFormulasInLists is on (measured on in a "
        "new hidden instance): read the setting.\n"
        "- Test only on ExcelHidden + an ExcelFixture workbook under %TEMP%, and ExcelQuit "
        "it in a finally - never the user's Excel. Not with VkFinish inside that try: "
        "VkFinish skips finally blocks.\n"
        "- dump_uia_tree shows Excel's cells by address, not their values: read them "
        "here (ExcelGrid).",
    ),
}


def _library_entry(key: str) -> tuple:
    """(rel, description, preamble, only) for a LIBRARY_REFERENCES key — an
    entry's optional 4th element `only` is the tuple of function names the
    reference is limited to (None: every public function)."""
    rel, desc, preamble, *rest = LIBRARY_REFERENCES[key]
    return rel, desc, preamble, (rest[0] if rest else None)

_DEF_RE = re.compile(r"^([A-Za-z_]\w*)\(")
_BANNER_RE = re.compile(r"^-{3,}\s*(.*?)\s*-*$")


_DEF_MAX_SIG_LINES = 20     # a parameter list may wrap over this many lines


def _ahk_strip_comment(text: str) -> str:
    """`text` without its trailing ';' comment — a ';' at the start or after
    whitespace, outside quotes (AutoHotkey's rule; '`' escapes inside a
    quoted string)."""
    quote, j = "", 0
    while j < len(text):
        ch = text[j]
        if quote:
            if ch == "`":
                j += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ";" and (j == 0 or text[j - 1] in " \t"):
            return text[:j].rstrip()
        j += 1
    return text


def _ahk_def_at(lines: list, i: int):
    """(name, params, arrow_body, last_line) when lines[i] starts a top-level
    function definition — a name at column 0, a balanced parameter list
    (which may wrap onto following lines), then '{' (on that line or the
    next, a trailing ';' comment allowed) or '=>' — else None. arrow_body is
    the expression of a fat-arrow one-liner ("" for a braced function);
    last_line is the index of the line holding the definition's '{' or '=>'.
    Inside a quoted default value '`' escapes the next character, as in
    AutoHotkey, so `q := "`"("` doesn't unbalance the scan."""
    m = _DEF_RE.match(lines[i])
    if not m:
        return None
    depth, quote, k = 0, "", i
    j = m.end() - 1
    line = lines[i]
    while True:                                # the matching ')' — quotes respected
        if j >= len(line):
            if quote or k - i >= _DEF_MAX_SIG_LINES or k + 1 >= len(lines):
                return None
            k += 1                             # the list wraps: join the next line
            line += "\n" + lines[k]
            continue
        ch = line[j]
        if quote:
            if ch == "`":
                j += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ";" and line[j - 1] in " \t\n":
            nl = line.find("\n", j)            # a comment inside a wrapped list
            j = len(line) if nl < 0 else nl
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        j += 1
    params = line[m.end():j]
    if "\n" in params:                         # a wrapped list reads as one line
        params = " ".join(_ahk_strip_comment(p).strip() for p in params.split("\n"))
        params = re.sub(r"\s+,", ",", re.sub(r"\(\s+", "(", params)).strip()
    rest = _ahk_strip_comment(line[j + 1:]).strip()
    if rest.startswith("=>"):
        return m.group(1), params, rest[2:].strip(), k
    if rest.startswith("{"):                   # '{' alone, or a one-line body
        return m.group(1), params, "", k
    if rest == "" and k + 1 < len(lines) and _ahk_strip_comment(lines[k + 1]).strip() == "{":
        return m.group(1), params, "", k + 1
    return None                                # a top-level CALL, not a definition


def _ahk_brace_delta(line: str) -> int:
    """'{' minus '}' on one code line, ignoring quoted strings and the
    trailing comment — enough to know when a function body ends."""
    code, quote, n, j = _ahk_strip_comment(line), "", 0, 0
    while j < len(code):
        ch = code[j]
        if quote:
            if ch == "`":
                j += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "{":
            n += 1
        elif ch == "}":
            n -= 1
        j += 1
    return n


def _comment_text(block: list) -> str:
    """A ';' comment block as plain text: the ';' gone, common indent removed."""
    body = [ln.lstrip()[1:].rstrip() for ln in block]
    ind = min((len(b) - len(b.lstrip()) for b in body if b.strip()), default=0)
    return "\n".join(b[ind:] for b in body).strip("\n")


def _returns_sentence(doc: str) -> str:
    """The text of a function doc's 'Returns ...' sentence, without the word
    'Returns': it starts on the first line that begins 'Returns ' and runs to
    the first line ending in '.', a blank line or the end of the doc, joined
    onto one line. "" when the doc has no such line. lib\\UIA.ahk and
    lib\\Browser.ahk give every public function one (the conformance test
    test_library_functions_state_what_they_return enforces it)."""
    out = []
    for ln in doc.split("\n"):
        t = ln.strip()
        if not out:
            if t.startswith("Returns "):
                out.append(t[len("Returns "):])
                if t.endswith("."):
                    break
            continue
        if not t:
            break
        out.append(t)
        if t.endswith("."):
            break
    return " ".join(out)


def _library_reference(rel: str, preamble: str, parts: list | None = None,
                       only: tuple | None = None, brief: list | None = None) -> tuple:
    """(text, function_count) for a library file: every public top-level
    function definition in file order — its signature exactly as written, a
    '-> <what it returns>' line taken from the doc's 'Returns ...' sentence
    (_returns_sentence), then the whole comment block directly above it —
    with section banners ('; ---- x ----') as headings and loose comment
    blocks between functions kept as notes. The file's '; ====' header is
    left out (the preamble says the rules), and so is every _private
    function: it is the file's own plumbing, not something to call (2026-12:
    UIA.ahk's reference had grown 28 of them).

    `only`, when given, limits the reference to the functions it names
    (caseless), in file order with no headings and no loose notes (lib\\_Common.ahk's author helpers; the rest of
    that file is VoiceKit's own).

    `parts`, when given, receives the same text cut into pieces, in order:
    ("preamble", "", text), then ("head", title, text) for each heading
    (with the note under it) and ("def", name, text) for each definition
    (with any loose note after it) — what read_reference(find=) filters.
    `brief`, when given, receives one line per piece after the preamble, in
    the same order: '== title ==' for a heading, the signature and its '->'
    sentence on one line for a definition (read_reference(brief=True))."""
    path = REPO_ROOT / rel
    lines = _lf(_read_text_any(path)).split("\n")
    out = [f"lib\\{Path(rel).name} — generated from the source when read, so it "
           f"matches this install exactly.", "", preamble, ""]
    count, block = 0, []
    marks: list = []                           # (index in out, kind, name) where a piece starts
    lines_of: list = []                        # the brief line of each mark

    def flush_loose(blk):
        # A comment block NOT directly above a definition: a banner (heading)
        # and/or a note. The file header is skipped, and so is the body of a
        # COM vtable-slot table (its banner says "vtable"): that is how the
        # file calls ComCall, not how a caller uses it — its first banner
        # still heads the functions that follow.
        if not blk or any(re.match(r"^;\s*={5,}", b) for b in blk):
            return
        first = _BANNER_RE.match(blk[0].lstrip()[1:].strip())
        if first and "vtable" in first.group(1).lower():
            # (Outside the f-string: a backslash in one is a syntax error
            # before Python 3.12.)
            title = re.sub(r"\s*\([^)]*vtable[^)]*\)|\s*\(\d{4}-\d{2}-\d{2}\)$", "",
                           first.group(1))
            add_head(title)
            return
        emit_block(blk, as_doc=False)

    def add_head(title):
        marks.append((len(out), "head", title))
        lines_of.append(f"== {title} ==")
        out.extend(["", f"== {title} =="])

    def emit_block(blk, as_doc):
        # Banner lines become headings, in place; the rest is text — a note
        # (loose block) goes out as is, a function's doc is returned for the
        # caller to indent under its signature.
        text_lines, docs = [], []

        def text_done():
            if text_lines:
                t = _comment_text(text_lines)
                text_lines.clear()
                if t and as_doc:
                    docs.append(t)
                elif t and only is None:
                    out.extend([t, ""])
        for b in blk:
            bm = _BANNER_RE.match(b.lstrip()[1:].strip())
            if bm:
                text_done()
                # A trailing date in parentheses is history, not a heading.
                title = re.sub(r"\s*\(\d{4}-\d{2}-\d{2}\)$", "", bm.group(1)) or "section"
                add_head(title)
            else:
                text_lines.append(b)
        text_done()
        return "\n\n".join(docs)

    body, skip_to = 0, -1                      # brace depth inside a function body
    for i, line in enumerate(lines):
        if i <= skip_to:                       # the rest of a wrapped signature
            continue
        d = _ahk_def_at(lines, i) if line[:1].strip() and line[:1] not in ";}" else None
        if body > 0 and not d:
            # Inside a body: a column-0 comment there is the function's own
            # note, not a doc or a loose note. A column-0 '}' always closes
            # (house style), so a miscounted brace can't swallow the file.
            body = 0 if line.startswith("}") else body + _ahk_brace_delta(line)
            continue
        body = 0
        if line.startswith(";"):               # top-level comments are at column 0
            block.append(line)
            continue
        if d:
            name, params, arrow, last = d
            skip_to = last
            if not arrow:
                body = sum(_ahk_brace_delta(lines[x]) for x in range(i, last + 1))
            doc = emit_block(block, as_doc=True) if block else ""
            block = []
            if name.startswith("_"):           # private: its banners stay, the rest goes
                continue
            sig = f"{name}({params})" + (f" => {arrow}" if arrow else "")
            ret = _returns_sentence(doc) if doc and not (arrow and not params.strip()) else ""
            count += 1
            marks.append((len(out), "def", name))
            lines_of.append(sig + (f"  -> {ret}" if ret else ""))
            if arrow and not params.strip():
                # A constant: its group's comment reads as a lead-in, then
                # one compact line per value.
                if doc:
                    out.extend([doc, ""] if out[-1] == "" else ["", doc, ""])
                out.append(sig)
            else:
                if out[-1] != "":
                    out.append("")
                out.append(sig)
                if ret:
                    out.append("    -> " + ret)
                if doc:
                    out.extend("    " + ln if ln else "" for ln in doc.split("\n"))
            continue
        if block:                              # a blank or code line ends a loose block
            flush_loose(block)
            block = []
    flush_loose(block)
    ends = [m[0] for m in marks[1:]] + [len(out)]
    pre = "\n".join(out[:marks[0][0]] if marks else out)
    pieces = [(kind, nm, "\n".join(out[start:end]), bl)
              for (start, kind, nm), end, bl in zip(marks, ends, lines_of)]
    if only is not None:
        # Keep the named functions, in file order and without headings: the
        # file's sections are its own layout (lib\_Common.ahk's Log sits
        # under "Snippets", BodyStatus under "Watchdog decisions"), which
        # would mislabel a helper picked out of them.
        want = {n.casefold() for n in only}
        pieces = [p for p in pieces if p[0] == "def" and p[1].casefold() in want]
        count = sum(1 for p in pieces if p[0] == "def")
        text = "\n".join([pre] + [p[2] for p in pieces])
    else:
        text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    if parts is not None:
        parts.append(("preamble", "", pre))
        parts.extend((kind, nm, t) for kind, nm, t, _bl in pieces)
    if brief is not None:
        brief.extend(bl for _k, _n, _t, bl in pieces)
    return text, count


def _guides() -> dict:
    """mcp\\guides.py's GUIDES: name -> (description, text). Imported when
    first needed, so the writer still loads (and says what is missing) in a
    copy that lacks the file."""
    try:
        import guides
    except ImportError as e:
        raise VoiceKitError(f"The guides are missing from this install (mcp\\guides.py): {e}")
    return guides.GUIDES


def _reference_names() -> list:
    return sorted(set(REFERENCES) | set(LIBRARY_REFERENCES) | set(_guides())
                  | {SESSION_REFERENCE[0]})


def _ref_tidy(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def _library_find(rel: str, preamble: str, find: str, only: tuple | None = None,
                  brief: bool = False) -> dict:
    """The part of a library reference that mentions `find` (caseless): its
    preamble, then each definition whose signature or comment contains it,
    under the heading of its section; when `find` is exactly one function's
    name, only that function, with the others that mention it named in
    "also". {"code", "functions", "of"[, "also"]} — or, when nothing
    matches, {"functions": 0, "of", "close"} with a few near names. With
    `brief`, each kept piece is its one brief line (the match is still made
    on the whole text, comments included)."""
    parts: list = []
    blines: list = []
    _text, count = _library_reference(rel, preamble, parts, only=only, brief=blines)
    f = find.casefold()
    exact = any(kind == "def" and nm.casefold() == f for kind, nm, _t in parts)
    # The preamble (the rules for every function) is left out of a find:
    # a caller looking up several helpers would pay for it on each one.
    # A find that only the preamble holds returns it alone ("rules" below).
    keep, head, head_kept, hits, also = [], None, False, 0, []
    for (kind, nm, text), bl in zip(parts[1:], blines):
        shown = bl if brief else text
        if kind == "head":
            head, head_kept = shown, False
        elif f in text.casefold():
            if exact and nm.casefold() != f:
                also.append(nm)
                continue
            if head is not None and not head_kept:
                keep.append(("\n" + head) if brief and keep else head)
                head_kept = True
            keep.append(shown)
            hits += 1
    if hits:
        got = {"code": _ref_tidy("\n".join(keep)), "functions": hits, "of": count}
        if also:
            got["also"] = also
        return got
    if f in parts[0][2].casefold():
        return {"code": _ref_tidy(parts[0][2]), "functions": 0, "of": count, "rules": True}
    import difflib
    names = [nm for kind, nm, _t in parts if kind == "def"]
    low = {n.lower(): n for n in names}
    close = [low[n] for n in difflib.get_close_matches(f, list(low), n=6, cutoff=0.4)]
    if not close:
        close = [n for n in names if n.lower().startswith(f[:3])][:6]
    return {"functions": 0, "of": count, "close": close}


def _guide_find(text: str, find: str) -> tuple:
    """(text, sections matched, sections in all) — a guide's lead (the text
    before its first '== ' heading) plus each '== ' section holding `find`
    (caseless)."""
    blocks = re.split(r"(?m)^(?=== )", text)
    lead, sections = blocks[0], blocks[1:]
    hits = [s for s in sections if find.casefold() in s.casefold()]
    return _ref_tidy(lead + "\n" + "\n".join(hits)), len(hits), len(sections)


def _reference_chars(kind: str, key: str) -> int:
    """How long a reference's text is when read whole (0 when its file is
    missing) — the catalogue says it so a caller knows what a read costs."""
    try:
        if kind == "guide":
            return len(_guides()[key][1])
        if kind == "library":
            rel, _desc, preamble, only = _library_entry(key)
            return len(_library_reference(rel, preamble, only=only)[0])
        if kind == "session":
            return len(server_instructions())
        return len(_read_text_any(REPO_ROOT / REFERENCES[key][0]))
    except (OSError, VoiceKitError):
        return 0


# read_reference('instructions'): the session instructions this server
# sends at connect, for a client that never showed them (2026-12 field
# feedback: they did not arrive over a remote-device bridge, and a project's
# own copy of them had drifted a version behind).
SESSION_REFERENCE = (
    "instructions",
    "The session instructions this server sends at connect (taken names, quoting, "
    "paths, tests). Read them when your client shows none, e.g. through a bridge.")


def _brief_guide(text: str) -> str:
    """A guide's brief form: its section headings, one per line."""
    return "\n".join(re.findall(r"(?m)^== .*? ==\s*$", text)) + "\n"


def _brief_guide_hits(text: str, find: str, width: int = 160) -> str:
    """brief + find on a guide: each '== ' section that holds `find`
    (caseless), its heading then '  ' + its first line holding it, cut at
    `width` characters. "" when no section does. A hit that spans a line
    break (find is matched across the whole section) shows the line it
    starts on."""
    out = []
    for block in re.split(r"(?m)^(?=== )", text)[1:]:
        low = block.casefold()
        at = low.find(find.casefold())
        if at < 0:
            continue
        head, _, body = block.partition("\n")
        start = block.rfind("\n", 0, at) + 1
        end = block.find("\n", at)
        line = " ".join(block[start:end if end >= 0 else len(block)].split())
        if at < len(head):          # the heading itself matched
            line = ""
        if len(line) > width:
            line = line[:width - 4] + " ..."
        out.append(head.strip() + (f"\n  {line}" if line else ""))
    return ("\n".join(out) + "\n") if out else ""


def read_reference(name: str = "", find: str = "", brief: bool = False) -> dict:
    """A worked example to copy, a library's generated function reference, a
    guide (the rules for one kind of job, mcp\\guides.py), the session
    instructions, or the catalogue when asked for nothing. `find` (a
    caseless substring) narrows a library reference to the functions that
    mention it, a guide to the sections that do and the instructions to the
    paragraphs that do; an example is always whole. `brief` (2026-12 field
    feedback: read_reference('uia') is about 70 KB) gives a library one line
    per function — the signature and its '->' sentence — and a guide its
    section headings; it is ignored, with a note, for an example and the
    instructions."""
    find = (find or "").strip()
    brief = bool(brief)
    if not (name or "").strip():
        cat = [{"name": k, "kind": "guide", "description": v[0]}
               for k, v in _guides().items()]
        cat += [{"name": k, "kind": "example", "description": v[1]}
                for k, v in REFERENCES.items()]
        cat += [{"name": k, "kind": "library", "description": v[1]}
                for k, v in LIBRARY_REFERENCES.items()]
        cat.append({"name": SESSION_REFERENCE[0], "kind": "session",
                    "description": SESSION_REFERENCE[1]})
        for c in cat:
            c["chars"] = _reference_chars(c["kind"], c["name"])
        return {"references": cat,
                "note": "Call again with a name: a guide is the rules for one kind of job, "
                        "an example is code to copy, a library is every function's "
                        "signature and return value. A library reference is large ('chars'; "
                        "'uia' is the biggest): pass find='<text>' to get only the functions "
                        "whose signature or comment contains it (find='UiaClick'), or "
                        "brief=True for one line per function (a guide: its headings). find "
                        "narrows a guide to its matching sections too."}
    key = name.strip().lower()
    ignored = []
    if key == SESSION_REFERENCE[0]:
        text = server_instructions()
        out = {"name": key, "kind": "session", "version": VERSION}
        if find:
            paras = text.split("\n\n")
            hits = [p for p in paras if find.casefold() in p.casefold()]
            out.update(find=find, paragraphs=len(hits), of=len(paras))
            text = _ref_tidy("\n\n".join(hits)) if hits else ""
        note = ("The instructions this server sends each session at connect, generated "
                "from this install just now.")
        if find and not text:
            note = f"No paragraph of the instructions mentions '{find}'."
        if brief:
            note += " (brief is ignored for the instructions.)"
        out["note"] = note
        if text:
            out.update(chars=len(text), code=text)
        return out
    guides = _guides()
    if key in guides:
        desc, text = guides[key]
        out = {"name": key, "kind": "guide", "description": desc}
        if brief and not find:
            heads = _brief_guide(text)
            return {**out, "brief": True, "chars": len(heads), "code": heads,
                    "note": f"The '{key}' guide's sections; find='<a heading's words>' "
                            f"reads one, or call without brief for the whole guide "
                            f"({len(text)} characters)."}
        if not find:
            return {**out, "chars": len(text), "code": text}
        part, hits, total = _guide_find(text, find)
        if brief:
            # Review 2026-12-23: brief with find gave bare headings, and a
            # bare newline when nothing matched. Each matching heading now
            # carries the first line that holds `find`; no match = no code.
            part = _brief_guide_hits(text, find)
            out["brief"] = True
        out.update(find=find, sections=hits, of=total)
        if part.strip():
            out.update(chars=len(part), code=part)
        if not hits:
            titles = re.findall(r"(?m)^== (.*?) ==\s*$", text)
            out["note"] = (f"Nothing matched: no section of the '{key}' guide mentions "
                           f"'{find}'" + ("" if brief else " — 'code' is just its opening")
                           + f". Its sections: {'; '.join(titles)}.")
        elif brief:
            out["note"] = (f"Each section that mentions '{find}', with its first line that "
                           f"does; drop brief to read those sections whole.")
        return out
    if key in LIBRARY_REFERENCES:
        rel, desc, preamble, only = _library_entry(key)
        path = REPO_ROOT / rel
        if not path.exists():
            raise VoiceKitError(f"The '{key}' reference is missing from this install ({rel}).")
        if key == "excel":
            where = ("Not pre-included anywhere: #Include it (a body from ..\\..\\lib\\, a "
                     "macro from ..\\lib\\).")
        else:
            where = "Pre-included in run_ahk_snippet; a body #Includes it from ..\\..\\lib\\."
        note = ("Generated from the library source just now. Under each "
                "signature, '->' is what it returns (the empty / failure "
                "value and any &out-param included). Signatures are "
                "exactly as defined: ':=' marks an optional parameter, '&' a "
                "ByRef out-param (pass &var, e.g. UiaFindAll(hwnd, \"OK\", 3000, "
                "0, &why)). " + where)
        if only is not None:
            note += (" Only the helpers meant for automations are listed; the file's "
                     "other functions are VoiceKit's own.")
        if find:
            # No description, file or rules preamble here: the catalogue and a
            # whole read say them, and a caller looking up several helpers
            # would pay for them on every call.
            got = _library_find(rel, preamble, find, only=only, brief=brief)
            out = {"name": key, "kind": "library", "functions": got["functions"],
                   "of": got["of"]}
            if brief:
                out["brief"] = True
            if got.get("rules"):
                out.update(chars=len(got["code"]), code=got["code"],
                           note=f"The rules that hold for every function in the '{key}' "
                                f"reference (no function matched '{find}'). " + note)
                return out
            if not got["functions"]:
                close = ", ".join(got["close"]) or "none"
                out["note"] = (f"No function in the '{key}' reference mentions '{find}' in its "
                               f"signature or comment. Close names: {close}. Try a shorter "
                               f"find, or none for the whole reference.")
                return out
            if got.get("also"):
                lead = f"Only {find}; also mentioning it: {', '.join(got['also'])}. "
                out["also"] = got["also"]
            else:
                lead = f"Only the {got['functions']} of {got['of']} functions that mention '{find}'. "
            rules = (f"'->' is what it returns. The rules that hold for every function: "
                     f"read_reference('{key}', find='rules that hold') (once is enough).")
            out.update(chars=len(got["code"]), code=got["code"], note=lead + rules)
            return out
        if brief:
            blines: list = []
            _text, count = _library_reference(rel, preamble, only=only, brief=blines)
            code = _ref_tidy("\n".join(("\n" + b) if b.startswith("== ") and i else b
                                       for i, b in enumerate(blines)))
            return {"name": key, "kind": "library", "brief": True, "functions": count,
                    "chars": len(code), "code": code,
                    "note": "One line per function: its signature, then '->' what it returns. "
                            "The comments and the rules that hold for every function: "
                            f"read_reference('{key}', find='<name>') / find='rules that "
                            "hold'. " + where}
        text, count = _library_reference(rel, preamble, only=only)
        return {"name": key, "kind": "library", "description": desc, "file": str(path),
                "functions": count, "chars": len(text), "code": text, "note": note}
    if key not in REFERENCES:
        raise VoiceKitError(
            f"No reference called '{name}'. Available: "
            f"{', '.join(_reference_names())} (call with no name for the catalogue).")
    rel, desc = REFERENCES[key]
    path = REPO_ROOT / rel
    if not path.exists():
        raise VoiceKitError(f"The '{key}' reference is missing from this install ({rel}).")
    code = _read_text_any(path)
    note = ("Copy this into hotkeys\\bodies\\<Base>.body.ahk (create the "
            "module first with create_hotkey_module, then edit_hotkey_module "
            "or a full replace), and change the CONFIGURE ME block. Its "
            "#Include paths are already right for that folder.")
    if find:
        ignored.append(f"find='{find}'")
    if brief:
        ignored.append("brief")
    if ignored:
        note += (f" ({' and '.join(ignored)} {'is' if len(ignored) == 1 else 'are'} ignored "
                 f"for an example: it is always returned whole.)")
    return {"name": key, "kind": "example", "description": desc, "file": str(path),
            "chars": len(code), "code": code, "note": note}


def read_module_status(name: str) -> dict:
    """One module's answer to "is it still going, and how far in?".

    The two halves that answer it live apart — the status LINE a body
    published (body_status) and whether its process is alive (list_running) —
    and either alone misleads: a fresh-looking line from a body that died at
    3 a.m. reads as progress, and a running body with no line reads as
    nothing happening. This joins them and says which case it is."""
    rows = _body_processes()
    # A running body answers to its own name first, and a body or registry
    # line left behind by a deleted module is still that module's: neither
    # falls through to the name without 'open '.
    base = _running_body(name, rows)
    if not base:
        def is_left(b: str) -> bool:
            return b.lower() not in RESERVED_MODULE_BASES and (
                _module_file(b).exists() or (REPO_ROOT / _body_rel(b)).exists()
                or _module_registered(b))
        try:
            base = _require_module(name, "checked", changing=False)[1]
        except VoiceKitError:
            b = _lookup_name(name, is_left, changing=False)[1]
            if not is_left(b):
                raise
            base = b
    if _scan_failed(rows):
        raise VoiceKitError(f"Couldn't check whether '{base}' is running (the process check "
                            f"didn't answer) — try again in a moment.")
    procs = [p for p in rows if p["base"].lower() == base.lower()]
    st = body_status(base)
    # No echoed name (base is the resolved one) and no empty pids list.
    out = {"base": base, "running": bool(procs), "status": st}
    # The last REAL run (a press or a workflow's module step, never a test
    # or dry run), and whether the body changed since (C4, 2026-12-23).
    out.update(_lastrun_fields(base, with_run=True))
    if procs:
        out["pids"] = [p["pid"] for p in procs]
        out["started_at"] = procs[0]["started"]
        age = _age_seconds(procs[0]["started"])
        if age is not None:
            out["running_seconds"] = age
    # The four states, named — the whole point of joining the two halves.
    if procs and st:
        out["note"] = (f"Running for {out.get('running_seconds', '?')} s; last reported "
                       f"{st.get('age_seconds', '?')} s ago. A status line that stops "
                       f"getting newer while the process lives means it is stuck, not done.")
    elif procs:
        out["note"] = ("Running, but it has never published a status line — add "
                       f'BodyStatus("{base}", "...") to see progress.')
    elif st:
        out["note"] = (f"Not running. Its last line was written {st.get('age_seconds', '?')} s "
                       f"ago — that is where it got to, whether it finished or died.")
    else:
        out["note"] = "Not running, and it has never published a status line."
    # Alive is not the same as working: a body on a dialog (AutoHotkey's
    # uncaught-error dialog above all) waits for a click nobody sees, and
    # its single-instance guard turns every later press away meanwhile.
    dialogs = _process_dialogs(out["pids"]) if procs else []
    if dialogs:
        out["dialog"] = dialogs[0]
        if len(dialogs) > 1:
            out["dialogs"] = dialogs
        out["note"] = _dialog_note(dialogs[0]) + " " + out["note"]
    return out


def list_running() -> dict:
    """The lifecycle view: which isolated-module bodies are executing NOW.

    press_hotkey starts a body; this shows it running (pid, start time, how
    long, and the latest BodyStatus line it published); stop_module ends it.
    Before this, 'is it still going?' meant hand-rolled Win32_Process
    pattern-matching from a shell."""
    rows = _body_processes()
    if _scan_failed(rows):
        raise VoiceKitError("Couldn't list the running modules (the process check didn't "
                            "answer) — try again in a moment.")
    running = []
    for p in rows:
        e = {"name": space_out(p["base"]), "base": p["base"], "pid": p["pid"],
             "started_at": p["started"]}
        age = _age_seconds(p["started"])
        if age is not None:
            e["running_seconds"] = age
        st = body_status(p["base"])
        if st:
            e["last_status"] = st
        running.append(e)
    # One window scan for every body (read_module_status explains why).
    blocked = []
    for d in _process_dialogs([e["pid"] for e in running]) if running else []:
        e = next((r for r in running if _as_int(r["pid"], 0) == d["pid"]), None)
        if e is not None and "dialog" not in e:
            e["dialog"] = d
            e["note"] = _dialog_note(d)
            blocked.append(e["name"])
    # A note only when it says something about THIS answer (how stop_module
    # stops a body is in its own description).
    out: dict = {"running": running}
    # The automations this server (or an earlier run of it) launched and
    # that still run: read_job / stop_job take their job_id.
    runs = []
    for jid in _job_ids():
        meta = _job_meta(jid)
        if _job_kind(meta) == "automation" and meta.get("pid") and _job_running(jid, meta):
            runs.append({"job_id": jid, "name": meta.get("name", ""),
                         "mode": meta.get("mode", ""), "pid": meta["pid"],
                         "started": meta.get("started", "")})
    if runs:
        out["runs"] = runs
    if not running and not runs:
        out["note"] = ("Nothing running (only isolated module bodies and MCP-launched runs "
                       "show here; an isolate=False module runs inside the resident VoiceKit).")
    if blocked:
        out["note"] = (f"{', '.join(blocked)}: sitting on a dialog (see its 'dialog') — "
                       f"its key does nothing until that is closed or stop_module ends it.")
    return out


def _running_body(name: str, rows) -> str:
    """The base of a running module body (from a _body_processes scan) that
    answers to `name` as given — its base is the name with only whitespace
    and letter case differing — or "". A failed scan finds none."""
    if _scan_failed(rows):
        return ""
    lit = re.sub(r"\s", "", _given(name)).lower()
    if not lit or lit in RESERVED_MODULE_BASES:
        return ""
    for p in rows:
        if str(p.get("base", "")).lower() == lit:
            return p["base"]
    return ""


STOP_KILL_WAIT_S = 5        # stop_module: how long a force-killed body may take to go
STOP_SCAN_RESERVE_S = 5     # stop_module: its process scans (before + the blind re-check)


def stop_module(name: str, grace_s: int = 5) -> dict:
    """Stop a module's running body: cooperative first, force-kill fallback.

    Drops logs\\body-stop-<Base>.flag (which BodyStopRequested() in
    _Common.ahk consumes — generated bodies document the check), waits up to
    grace_s for the process(es) to exit, then TerminateProcess whatever
    remains — scoped to the module's own PIDs, never a name pattern. The
    flag is removed afterwards in every path, so a stop request can never
    leak into the module's next run. A process that is still there at the
    end (one this server may not end, e.g. running elevated) is reported
    with stopped=False and still_running, never as stopped."""
    def is_module(b: str) -> bool:
        return b.lower() not in RESERVED_MODULE_BASES and (
            _module_file(b).exists() or (REPO_ROOT / _body_rel(b)).exists()
            or _module_registered(b))

    # The running bodies first: a body whose base is the name as given is
    # stopped whether or not its module file or registry lines are still
    # there, and the reply names it as the process does.
    rows = _body_processes()
    running = _running_body(name, rows)
    if running:
        base = running
        phrase = space_out(base)
    else:
        phrase, base = _lookup_name(name, is_module, changing=True, verb="stop",
                                    module_tool=True)
        if is_module(base):                 # as the files spell it ('OpenZq', not 'Openzq')
            base = _resolve_existing_base(base, "hotkey_module")
    if _scan_failed(rows):
        raise VoiceKitError(f"Couldn't check whether '{base}' is running (the process check "
                            f"didn't answer), so nothing was stopped — try again in a moment.")
    procs = [p for p in rows if p["base"].lower() == base.lower()]
    if not procs and not is_module(base):
        # A body that IS running is stopped even when its module file is
        # gone; with none, a name that is no module is named as such.
        raise VoiceKitError(
            f"'{_given(name)}' isn't a hotkey module, so there is no body to stop — "
            f"only an isolated hotkey module runs as its own process (list_running "
            f"shows what does).{_near_miss(base, 'hotkey_module')}"
            + (f" {_phrase_module_note(name, 'stop')}" if _modules_by_phrase(name) else ""))
    if not procs:
        raise VoiceKitError(
            f"'{base}' has no body process running — list_running shows what does. "
            f"(Only isolated modules run as their own process.)")
    # Capped like every other wait (max_wait_s), less what the call spends
    # around it: the process scans before and after (a PowerShell CIM query
    # each) and the post-kill wait. It used to be clamped at 60 — on its own
    # already past a remote bridge's 60 s, which then gave up without ever
    # seeing the result.
    grace_s, grace_capped = _cap_wait(grace_s, "grace_s", 5,
                                      "call stop_module again (it drops the stop flag again)",
                                      reserve=STOP_KILL_WAIT_S + STOP_SCAN_RESERVE_S)
    pids = [p["pid"] for p in procs]
    flag = _body_stop_file(base)
    how = "killed"
    # Handles are opened BEFORE the flag is written: a body that exits the
    # instant it sees the flag can't have its pid recycled out from under us,
    # and waiting on a handle reports the exit the moment it happens (the old
    # loop spawned a PowerShell every 0.4 s to ask).
    import ctypes
    from ctypes import wintypes
    k = _kernel32()
    handles: list = []           # [(pid, handle)]
    unopened: list = []          # alive, but we may not wait on or end it
    blind: list = []             # refused even a look (access denied)
    for pid in map(int, pids):
        h = k.OpenProcess(_SYNCHRONIZE | _PROCESS_TERMINATE
                          | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        denied = not h and ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        if h:
            handles.append((pid, h))
        elif _pid_image(pid) is not None:
            # A pid that won't open for SYNCHRONIZE|TERMINATE but still
            # answers QUERY_LIMITED (which works across integrity levels) is
            # alive and out of reach — typically a body running elevated.
            # It used to count as "already gone": the flag was deleted before
            # it could see it and the call reported a stop that never happened.
            unopened.append(pid)
        elif denied:
            # Refused even QUERY_LIMITED (a protected process, or one this
            # server may not look at). Not "gone" — a gone pid fails with
            # ERROR_INVALID_PARAMETER, not ACCESS_DENIED: the scan listed it a
            # moment ago, and only the scan can say whether it still runs.
            blind.append(pid)

    def _alive_unopened() -> list:
        return [p for p in unopened if _pid_image(p) is not None]

    def _alive_blind() -> list:
        if not blind:
            return []
        rows = _body_processes()
        if _scan_failed(rows):
            return list(blind)      # the scan can't say they're gone: still running
        listed = {int(p["pid"]) for p in rows}
        return [p for p in blind if p in listed]

    def _handle_alive(h) -> bool:
        code = wintypes.DWORD()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == _STILL_ACTIVE

    def _wait_all(ms: int) -> bool:
        """Everything exited within `ms`? Handles are waited on; a pid with
        no handle can only be polled, so the wait goes in 200 ms slices."""
        deadline = time.monotonic() + max(0, ms) / 1000
        arr = (wintypes.HANDLE * len(handles))(*[h for _, h in handles]) if handles else None
        while True:
            left = max(0, int((deadline - time.monotonic()) * 1000))
            step = min(200, left) if (unopened or blind) else left
            done = True
            if handles:
                done = k.WaitForMultipleObjects(len(handles), arr, True, step) < len(handles)
            # A blind pid can't be polled cheaply (only the process scan sees
            # it), so it gets the whole wait and is checked once at the end.
            pending = bool(_alive_unopened()) or (bool(blind) and left > 0)
            if done and not pending:
                return not _alive_blind()
            if left == 0:
                return False
            if done:                     # only the unopened ones left: poll
                time.sleep(step / 1000)

    refused: list = []           # TerminateProcess said no
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("stop\n", encoding="utf-8")
        if _wait_all(grace_s * 1000):
            how = "graceful"
        else:
            ended = False
            for pid, h in handles:       # scoped to this module's own processes
                if not _handle_alive(h):
                    continue
                if k.TerminateProcess(h, 1):
                    ended = True
                else:
                    refused.append(pid)
            if ended:                    # nothing was ended: nothing new to wait for
                _wait_all(STOP_KILL_WAIT_S * 1000)
        survivors = sorted({pid for pid, h in handles if _handle_alive(h)}
                           | set(_alive_unopened()) | set(_alive_blind()))
    finally:
        for _pid, h in handles:
            k.CloseHandle(h)
        try:
            flag.unlink(missing_ok=True)
        except OSError:
            pass
    unreachable = sorted(set(unopened) | set(blind))
    if survivors:
        out_of_reach = bool(refused) or bool(set(survivors) & set(unreachable))
        why = ("Windows refused to end them" if refused
               else "could not open process (access denied?)" if set(survivors) <= set(blind)
               else "this server isn't allowed to end them" if out_of_reach
               else "they were ended but still hadn't exited 5 s later")
        if out_of_reach:
            why += (" — usually because they run elevated (as administrator) and this "
                    "server doesn't. End them from an elevated Task Manager")
        log(f"stop module | {phrase} | FAILED | still running {survivors} | pids {pids}")
        out = {"stopped": False, "phrase": phrase, "base": base, "pids": pids,
               "still_running": survivors, "how": "failed",
               "note": f"Couldn't stop pid(s) {', '.join(map(str, survivors))}: {why}."}
        if unreachable:
            out["could_not_open"] = unreachable
        if grace_capped:
            out["grace_capped"] = grace_capped
        return out
    if how == "graceful" and unreachable:
        # Gone — but a process this server couldn't open is one it couldn't
        # watch either: whether it saw the flag or ended some other way can't
        # be told, so it is never reported as a graceful stop.
        how = "exited"
    log(f"stop module | {phrase} | {how} | pids {pids}")
    if how == "graceful":
        note = "It saw the stop flag and exited on its own."
    elif how == "exited":
        note = (f"pid(s) {', '.join(map(str, unreachable))}: could not open process (access "
                f"denied?), so this server couldn't watch it. It is gone now, but whether it "
                f"saw the stop flag can't be told.")
    else:
        note = (f"It didn't stop within {grace_s} s (no BodyStopRequested check, or a "
                f"blocking call), so it was force-killed.")
    out = {"stopped": True, "phrase": phrase, "base": base, "pids": pids, "how": how,
           "note": note}
    if unreachable:
        out["could_not_open"] = unreachable
    if grace_capped:
        out["grace_capped"] = grace_capped
    return out


def _uia_probe() -> Path:
    """mcp\\uia_probe.ahk — the read-only out-of-process UIA inspector."""
    return REPO_ROOT / "mcp" / "uia_probe.ahk"


def _run_uia_probe(args: list, timeout: int = 30) -> str:
    """Run the probe and return its UTF-8 report text.

    The probe writes to a temp FILE rather than stdout: AutoHotkey is a
    GUI-subsystem exe and its stdout is only trustworthy through a real
    redirect (the same trap AhkValidate works around). An "error=..." line in
    the report is an answer; a nonzero exit or a missing report is a failure.
    """
    # The vk-probe- prefix makes the folder readable (privacy._TEMP_READABLE).
    with tempfile.TemporaryDirectory(prefix="vk-probe-", ignore_cleanup_errors=True) as d:
        out = Path(d) / "probe.txt"
        so, se = Path(d) / "probe-stdout.txt", Path(d) / "probe-stderr.txt"
        # A bounded child like any other (_run_bounded): a cancelled request
        # ends the probe too instead of leaving it walking a huge tree.
        r = _run_bounded([AHK_EXE, "/ErrorStdOut", str(_uia_probe()), str(out),
                          *map(str, args)], timeout, cwd=d, out_path=so, err_path=se,
                         label="UIA probe (inspect_focus / dump_uia_tree)")
        if r["timed_out"] or r["cancelled"]:
            raise VoiceKitError(f"UIA probe didn't finish within {timeout} s and was stopped "
                                f"— the window may be hung, or its tree is huge (lower "
                                f"max_depth, or add name_filter).")
        if r["exit_code"] != 0 or not out.exists():
            ansi = _ansi_codec()           # AutoHotkey's own text: ANSI, not OEM
            detail = (_decode_output(so.read_bytes(), ansi)
                      or _decode_output(se.read_bytes(), ansi)).strip()
            raise VoiceKitError(
                f"UIA probe failed (exit {r['exit_code']})"
                + (f": {detail}" if detail else ""))
        return out.read_text(encoding="utf-8-sig")


def _parse_kv(text: str) -> dict:
    """key=value lines -> dict (first '=' splits; later ones stay in the value)."""
    rec = {}
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            rec[k] = v
    return rec


def inspect_focus() -> dict:
    """What currently has keyboard focus, read over UI Automation.

    Read-only: no clicks, no keystrokes, no focus changes. The report is the
    element as UIA sees it — name, control type, value, rect — plus up to
    three ancestors and the window it lives in. The name a FOCUSED element
    reports often differs from the text you'd copy off the page (measured on
    listing tiles: copied text said '<title> in <City>, ST', the focused
    name was '<title>, $price, <City>, ST, listing <id>'), which is exactly
    the mismatch this exists to show before a matching predicate is written.
    """
    rec = _parse_kv(_run_uia_probe(["focus"], timeout=20))
    if "error" in rec:
        return {"focused": False, "note": rec["error"]}
    out = {"focused": True,
           "name": rec.get("name", ""),
           "control_type": rec.get("control_type", ""),
           "value": rec.get("value", ""),
           "automation_id": rec.get("automation_id", ""),
           "enabled": rec.get("enabled") == "1"}
    try:
        out["control_type_id"] = int(rec.get("control_type_id", "0"))
    except ValueError:
        out["control_type_id"] = 0
    parts = rec.get("rect", "").split(",")
    if len(parts) == 4 and all(p.lstrip("-").isdigit() for p in parts):
        x, y, w, h = (int(p) for p in parts)
        out["rect"] = {"x": x, "y": y, "w": w, "h": h}
    else:
        out["rect"] = None
    out["ancestry"] = [rec[k] for k in ("ancestor_1", "ancestor_2", "ancestor_3")
                       if k in rec]
    for k in ("window_title", "window_class", "window_exe"):
        if k in rec:
            out[k] = rec[k]
    return out


DUMP_MAX_DEPTH = 100     # cap on dump_uia_tree's max_depth (was 25 until
                         # 2026-10-12: a tax-software page's inputs sat deeper,
                         # and the depth cap silently became "nothing there").
                         # The node budget, time cap and max_lines bound the walk.


DUMP_SHOW_MODES = ("names", "values", "lengths")
_DUMP_TYPE_RE = re.compile(r"[A-Za-z]{1,30}|\d{5}")


def _dump_control_types(control_types) -> str:
    """dump_uia_tree's control_types as the probe's comma list ("" = every
    type). Each entry is a type name (letters) or a 5-digit id; the probe
    refuses an unknown name by its position. An error names the entry's
    position, never its text (an argument error never echoes a value)."""
    if control_types is None:
        return ""
    if isinstance(control_types, str) or not isinstance(control_types, (list, tuple)):
        raise VoiceKitError("control_types is a list of control type names, e.g. "
                            "['Button', 'Edit'].")
    out = []
    for i, t in enumerate(control_types, 1):
        t = t.strip() if isinstance(t, str) else ""
        if not _DUMP_TYPE_RE.fullmatch(t):
            raise VoiceKitError(f"control_types entry {i} is not a control type: a name "
                                f"such as 'Button' or 'DataItem' (letters only), or a "
                                f"5-digit id such as 50000.")
        out.append(t)
    return ",".join(out)


def dump_uia_tree(window: str | None = None, max_depth: int = 8,
                  name_filter: str | None = None, max_lines: int = 150,
                  root_id: str | None = None, root_name: str | None = None,
                  positions: bool = False, visible_only: bool = False,
                  include_browser_ui: bool = False, named_only: bool = False,
                  control_types: list | None = None, start_line: int = 1,
                  show: str = "names") -> dict:
    """A window's UIA tree as an indented text outline — 'what am I looking at'.

    Read-only, same probe as inspect_focus. `window` is an AutoHotkey WinTitle
    (empty = the active window); the probe matches titles as substrings. The
    walk is bounded (depth, output lines, visited-node budget, a time cap), so
    a browser's enormous tree costs a capped report, never a stall — and a
    report that was cut short SAYS so (`note`), above all when a name_filter
    matched nothing: an incomplete walk is not "nothing there".

    `nodes` / `cut_at_depth` / `budget_hit` / `fingerprint` describe the walk
    (lib\\UIA.ahk UiaDumpTree's stats). The fingerprint covers every visited
    node and ignores name_filter and max_lines, so two calls on the same
    window at the same max_depth agree unless the content changed — even
    when the window title didn't. Only a walk that ended on its own is
    comparable: a time-cut walk (time_hit) has NO fingerprint (where a slow
    provider stops varies call to call), and a budget-cut one covers only
    the first nodes — the note says which.

    Cost: the walk doesn't stop at max_lines (that is what makes the counts
    and the fingerprint whole), so an unfiltered dump of a big page walks
    to the node budget or the time cap — seconds, not milliseconds. Lower
    max_depth for a quick look.

    2026-10-14 feedback (a 1,500-line browser module built by hand-rolled
    subtree walks): root_id / root_name start the dump at ONE element of the
    window (the first with that automation id / exact name — with both, the
    one that has both) instead of the window — max_depth, the counts and the fingerprint then
    cover that subtree, and `root` says which element it was; a root that
    isn't there is an error naming it. positions=True ends each line with
    ' @x,y wxh' (screen pixels) or ' @none' (no rectangle). visible_only=True
    lists only elements with a visible part (UiaVisibleRect's rules: a
    rectangle, not IsOffscreen, not clipped away by a scroll container or
    their window, on a monitor) — a line
    filter like name_filter: the walk and the fingerprint are unchanged, and
    a visible_only dump that lists nothing says the element may simply be
    scrolled out of view.

    The outline is indented ONE space per level (the probe writes two; the
    second was about a third of a typical reply).

    2026-12 field feedback (a Chrome dump that was 119 lines of the
    browser's own toolbar and bookmarks, URLs with session keys included;
    hand-written length/checksum snippets; repeating a capped dump):
    - include_browser_ui=False (the default) starts a real web browser's
      dump at the page's Document (`scope` 'page', `root` the Document), and
      root_id / root_name are searched inside the page; True dumps the whole
      window as before. No page in the tree is an error in page mode, a note
      with include_browser_ui (the probe looks twice, 600 ms apart). Not a
      browser (Electron apps included): no change.
    - named_only, control_types, start_line and show are LINE options like
      name_filter: the walk, the counts and the fingerprint are the same
      with them. start_line continues a dump cut at max_lines (`next_line`,
      only when it was cut). show='values' appends each element's value
      (page content: masking covers paths in it, not names or figures);
      show='lengths' prints every value and every name as [N chars] except
      the names of the types in DUMP_LENGTHS_KEEP (the program's own
      captions); the probe redacts the tree, and window_title and the root
      line are made lengths here too, whatever the probe sent. It hides
      content, not structure: types, AutomationIds and those captions stay.
      name_filter / root_name are refused with it. A password box never
      shows its value.
    """
    max_depth = max(1, min(_as_int(max_depth, 8), DUMP_MAX_DEPTH))
    max_lines = max(1, min(_as_int(max_lines, 150), 2000))
    start_line = max(1, min(_as_int(start_line, 1), 10_000_000))
    show = (show or "names").strip().lower() if isinstance(show, str) else ""
    if show not in DUMP_SHOW_MODES:
        raise VoiceKitError("show is 'names' (the default), 'values' or 'lengths'.")
    types = _dump_control_types(control_types)
    root_id = (root_id or "").strip()
    root_name = (root_name or "").strip()
    for what, v in (("root_id", root_id), ("root_name", root_name)):
        if "\n" in v or "\r" in v:
            raise VoiceKitError(f"{what} is one line: an automation id or an exact name.")
    # A window title comes back masked ('<file#..> - Excel', privacy
    # TEXT_FIELDS): handed back as `window` (or as root_name, which can be a
    # title too) it must still find the window.
    if window and "<" in window:
        window = privacy.expand_tokens(window, REPO_ROOT)
    if "<" in root_name:
        root_name = privacy.expand_tokens(root_name, REPO_ROOT)
    # The probe refuses these too (a match would confirm a hidden name);
    # refused here first, in its words, so no probe has to be trusted.
    if show == "lengths" and (name_filter or "").strip():
        raise VoiceKitError("name_filter can't be used with show='lengths': it would match "
                            "the names that mode hides (use control_types, or show='names')")
    if show == "lengths" and root_name:
        raise VoiceKitError("root_name can't be used with show='lengths': it would match "
                            "the names that mode hides (use root_id, or show='names')")
    # The probe's argument contract (mcp\uia_probe.ahk, tree mode), every
    # position always sent: window, max_depth, max_lines, name_filter,
    # root_id, root_name, positions 0|1, visible_only 0|1,
    # include_browser_ui 0|1 (sent at all = the page check runs), named_only
    # 0|1, control types (comma list), start_line, show.
    txt = _run_uia_probe(
        ["tree", window or "", max_depth, max_lines, name_filter or "",
         root_id, root_name, 1 if positions else 0, 1 if visible_only else 0,
         1 if include_browser_ui else 0, 1 if named_only else 0, types, start_line, show])
    header, _, tree = txt.partition("\n\n")
    rec = _parse_kv(header)
    if "error" in rec:
        raise VoiceKitError(rec["error"])
    out = {"window_title": rec.get("window_title", ""),
           "window_class": rec.get("window_class", ""),
           "window_exe": rec.get("window_exe", ""),
           "lines": _as_int(rec.get("lines"), 0),
           "nodes": _as_int(rec.get("visited"), 0),
           "cut_at_depth": _as_int(rec.get("cut_at_depth"), 0),
           "budget_hit": rec.get("budget_hit") == "1",
           "fingerprint": rec.get("fingerprint", ""),
           "tree": re.sub(r"(?m)^( +)", lambda m: " " * (len(m.group(1)) // 2),
                          tree.rstrip("\n"))}
    if rec.get("scope") == "page":
        out["scope"] = "page"
    if rec.get("root"):
        out["root"] = rec["root"]
    elif root_id or root_name:
        # A probe that ignored the root arguments (older than this contract)
        # dumped the WHOLE window: never let that pass as the subtree.
        raise VoiceKitError("The UIA probe didn't report the root element it started from "
                            "(mcp\\uia_probe.ahk is older than root_id/root_name) — this "
                            "dump would be the whole window, not that subtree.")
    if show == "lengths":
        _dump_lengths_header(out)
    if rec.get("time_hit") == "1":
        out["time_hit"] = True
        out["fingerprint"] = ""     # not reproducible — see the note
    lines_hit = rec.get("lines_hit") == "1"
    if lines_hit:
        out["next_line"] = start_line + out["lines"]
    note = _dump_note(out, max_depth, max_lines, name_filter,
                      lines_hit=lines_hit, visible_only=bool(visible_only),
                      control_types=types, start_line=start_line, show=show,
                      page_why=rec.get("page_why", ""),
                      lines_known="lines_hit" in rec)
    if note:
        out["note"] = note
    return out


# The control types whose names show='lengths' keeps: the program's own
# captions (lib\UIA.ahk _UiaDumpKeepsName, which the probe applies).
DUMP_LENGTHS_KEEP = ("Button", "SplitButton", "MenuItem", "Menu", "MenuBar", "ToolBar",
                     "CheckBox", "RadioButton", "Header", "HeaderItem", "ScrollBar")


def _dump_lengths_header(out: dict) -> None:
    """show='lengths': the header's own text as lengths too, whatever the
    probe sent (review 2026-12-23: the window title went out in clear while
    the tree's Window line showed it as [N chars]). window_title becomes
    '[N chars]', and the root line's name does unless its type keeps one."""
    t = out.get("window_title", "")
    if t and not re.fullmatch(r"\[\d+ chars\]", t):
        out["window_title"] = f"[{len(t)} chars]"
    root = out.get("root", "")
    m = re.match(r'^(\S+) "(.*)"((?: <id=[^>]*>)?)$', root)
    if m and m.group(1) not in DUMP_LENGTHS_KEEP:
        out["root"] = f"{m.group(1)} [{len(m.group(2))} chars]{m.group(3)}"
    elif not m and root.split(" ", 1)[0] not in DUMP_LENGTHS_KEEP:
        # Another shape (an id with '>', positions after it): everything
        # from its first quote to its last goes as a length, never in clear.
        root = re.sub(r'".*"', lambda q: f"[{len(q.group()) - 2} chars]", root, flags=re.S)
        if '"' in root:                 # an unclosed quote: from it to the end
            i = root.index('"')
            root = f"{root[:i]}[{len(root) - i - 1} chars]"
        out["root"] = root


def _dump_note(out: dict, max_depth: int, max_lines: int, name_filter: str | None,
               lines_hit: bool = False, visible_only: bool = False,
               control_types: str = "", start_line: int = 1, show: str = "names",
               page_why: str = "", lines_known: bool = True) -> str:
    """The plain-words verdict on how complete a dump_uia_tree walk was.

    Empty when nothing was cut. The reason this exists (2026-10-12): a dump
    capped at depth 25 showed a form's inputs as empty groups and a filtered
    dump came back with zero lines and no warning, which read as "the field
    isn't there". A subtree dump (out['root']) speaks of that subtree, and
    an empty visible_only dump never says "not there" — offscreen elements
    were walked and only hidden from the listing. A browser window whose
    tree has no page yet (page_why, the probe's fixed sentence) says so
    first: a complete walk of the browser's own UI is not the page (2026-12
    feedback: 278 nodes, cut 0, no note, and no page in them)."""
    parts = []
    if page_why:
        parts.append(f"The page is missing from this walk, however complete it looks: "
                     f"{page_why.rstrip('.')}.")
    cut, nodes = out.get("cut_at_depth", 0), out.get("nodes", 0)
    incomplete = bool(cut or out.get("budget_hit") or out.get("time_hit"))
    where = (f"under {out['root']}" if out.get("root") else "in the tree")
    # The probe sends no count of matching lines, so past start_line=1 an
    # empty listing can't tell "fewer than N matched" from "none matched",
    # and after a cut walk it can't say the listing ends (review 2026-12-23).
    if out.get("lines", 0) == 0 and start_line > 1 and not lines_hit:
        filtered = bool(name_filter or visible_only or control_types)
        if incomplete:
            parts.append(f"Nothing was listed from start_line={start_line} in what was "
                         f"walked — the walk was INCOMPLETE (below), so the listing may go "
                         f"on past it.")
        elif filtered:
            parts.append(f"Nothing was listed from start_line={start_line}: fewer than "
                         f"{start_line} lines pass these filters, perhaps none at all — "
                         f"start_line=1 tells which.")
        else:
            parts.append(f"Nothing at start_line={start_line}: with these arguments the "
                         f"listing ends before it.")
    elif out.get("lines", 0) == 0 and (name_filter or visible_only or control_types):
        what = (f"name_filter {name_filter!r} matched nothing" if name_filter else
                "Nothing of the types in control_types was listed" if control_types else
                "Nothing was listed")
        if visible_only:
            what += (" VISIBLE" if name_filter else " (visible_only)")
        if incomplete:
            parts.append(f"{what} — but the walk was INCOMPLETE, so that does not mean it "
                         f"isn't there:")
        elif visible_only:
            parts.append(f"{what} in the complete walk ({nodes} nodes) — visible_only hides "
                         f"elements that have no rectangle, are offscreen, are clipped away "
                         f"by a scrolling panel or their window, or are on no monitor, so it "
                         f"may be there but scrolled out of view: dump again without "
                         f"visible_only, or scroll it into view.")
        else:
            parts.append(f"{what} in the complete walk ({nodes} nodes) — it isn't {where} "
                         f"right now (web pages virtualize: scroll it into view, then dump "
                         f"again).")
    if cut:
        parts.append(f"{cut} subtree{'s were' if cut != 1 else ' was'} cut off at "
                     f"max_depth={max_depth} — the match may be deeper; raise max_depth"
                     + (f" (up to {DUMP_MAX_DEPTH})." if max_depth < DUMP_MAX_DEPTH else
                        "; at the cap, search in a snippet (UiaFindAll / UiaFindEdit) "
                        "instead."))
    if out.get("budget_hit"):
        parts.append(f"The walk stopped at its node budget ({nodes} nodes) — later parts "
                     f"of the tree were not visited; lower max_depth to spend it higher "
                     f"up, or search in a snippet (UiaFindAll) instead.")
    if out.get("time_hit"):
        parts.append(f"The walk stopped at its time limit after {nodes} nodes — the "
                     f"window answers slowly; the rest of the tree was not visited. No "
                     f"fingerprint: where a slow walk stops varies from call to call, so "
                     f"it could not be compared; lower max_depth so the walk completes.")
    elif out.get("budget_hit") and out.get("fingerprint"):
        parts.append(f"The fingerprint covers only those first {nodes} nodes — a change "
                     f"further on won't show in it.")
    narrow = ("name_filter (a name to look for), control_types, named_only, root_id / "
              "root_name (start at one element), or a lower max_depth")
    if lines_hit and out.get("next_line"):
        parts.append(f"Output hit max_lines={max_lines}: continue with "
                     f"start_line={out['next_line']} and the same arguments (a different "
                     f"fingerprint means the page changed and lines may have shifted), or "
                     f"narrow it: {narrow}."
                     + (" Continuing is unreliable here: the walk stopped early, so the "
                        "next call may list other lines." if out.get("time_hit") else ""))
    elif lines_hit:
        parts.append(f"Output hit max_lines={max_lines}, so later lines were cut. Narrow "
                     f"it: {narrow} — or raise max_lines.")
    elif not lines_known and out.get("lines", 0) >= max_lines:
        # Only a probe that doesn't report lines_hit: a listing that exactly
        # fills max_lines can't be told from a cut one (review 2026-12-23).
        parts.append(f"Output reached max_lines={max_lines}, so later lines may have been "
                     f"cut. Narrow it: {narrow} — or raise max_lines.")
    # Excel's grid (2026-12 feedback: 357 lines of cell addresses, no
    # values): its DataItems are the cells on screen, named by address.
    # Whether Excel's cells report a value over UIA is not measured here, so
    # the sentence says what the dump showed, not what Excel can do.
    if str(out.get("window_exe", "")).casefold() == "excel.exe" and \
            re.search(r"(?m)^ *DataItem\b", out.get("tree", "")):
        if show != "values":
            parts.append("Excel lists only the cells on screen, named by their address — "
                         "a dump shows no contents (show='values' adds what UI Automation "
                         "reports as a cell's value). Read a workbook over COM instead: "
                         "read_reference('excel').")
        elif not re.search(r"(?m)^ *DataItem\b.* = ", out.get("tree", "")):
            parts.append("Excel's cells reported no values over UI Automation. Read the "
                         "workbook over COM instead: read_reference('excel').")
    return " ".join(parts)


def _companion_combos(entries: list | None = None) -> dict:
    """{parent base, lowercased: combo} for every companion hotkey in the
    bridge map — the one fold list_automations and create_workflow's
    "hotkey" both read, so the two can't disagree about an automation's key."""
    if entries is None:
        entries = get_bridge_map()["entries"]
    out = {}
    for e in entries:
        parent = _companion_parent(e["file"])
        if parent:
            out[parent.lower()] = e["combo"]
    return out


LIST_KINDS = {"workflow": "workflows", "launch_macro": "launch_macros",
              "ai_action": "ai_actions", "hotkey_module": "hotkey_modules",
              "snippet": "snippets", "tool": "voicekit_tools"}
# A body's status line older than this is left out of the listing (it read
# as current beside this week's, 2026-12-23); read_module_status shows any age.
STATUS_LIST_MAX_AGE_S = 7 * 24 * 3600


def list_automations(kind: str | None = None, name_contains: str | None = None) -> dict:
    """Everything sayable/typable, in the same categories the Voice Kit home
    window shows: workflows, launch macros (+ what they open or do), AI
    actions (+ prompt preview), hotkey modules (+ combo, and not_loaded when
    one isn't wired in), snippets (+ expansion), and VoiceKit's own tools,
    compact (LIST_NOTE says once how each is said). An automation the user gave a
    companion hotkey (the home window's Hotkey button) carries it as
    "hotkey" on its own entry — the companion module isn't listed twice.

    kind (a LIST_KINDS key) keeps one category; name_contains keeps the
    entries whose name, base, voice phrase or abbreviation holds it (case
    ignored). A filtered reply leaves out a category with no match, and one
    that matched nothing says so with close names (the 'is this name free'
    check). A hotkey module's status line shows only when under
    STATUS_LIST_MAX_AGE_S old; not_run_since_edit marks a body changed since
    its last real run (_lastrun_fields)."""
    if kind is not None and kind not in LIST_KINDS:
        raise VoiceKitError("kind is one of " + ", ".join(LIST_KINDS) + ".")
    want_kind = kind        # `kind` is each macro's own kind below
    entries = get_bridge_map()["entries"]
    combos = {e["file"]: e for e in entries}
    # Companion hotkeys fold into their automation's entry (mirrors the
    # home window) instead of listing as modules of their own.
    companion_combo = _companion_combos(entries)

    def _with_hotkey(entry: dict, base: str) -> dict:
        combo = companion_combo.get(base.lower())
        if combo:
            entry["hotkey"] = combo
        return entry

    # Each entry carries only what can't be worked out from its name: 'base'
    # (the file stem) when it isn't the name without spaces, 'voice_phrase'
    # when it isn't the rule LIST_NOTE states once. The read_* tools give
    # the file.
    def _entry(base: str) -> dict:
        disp = space_out(base)
        e = {"name": disp}
        if base != disp.replace(" ", ""):
            e["base"] = base
        return e

    macros_dir = REPO_ROOT / "macros"
    launch, workflows, ai_actions, tools = [], [], [], []
    for f in sorted(macros_dir.glob("*.ahk")):
        base = f.stem
        _path, txt, kind = _macro_info(base)
        entry = _entry(base)
        if kind == "tool":
            if base.lower() == "voicekithome":
                entry["voice_phrase"] = "open voice kit"
            tools.append(_with_hotkey(entry, base))
            continue
        if kind == "workflow_stub":
            workflows.append(_with_hotkey(entry, base))
            continue
        if kind == "ai_action":
            preview = _lf(_read_text_any(_prompt_file(base))).strip()
            entry["prompt_preview"] = preview[:120]
            ai_actions.append(_with_hotkey(entry, base))
            continue
        # The kind is explicit now. It used to be inferable only from a
        # MISSING 'opens' field, which left a full interactive application
        # (Split Pages) reading as just another one-line opener.
        entry["kind"] = kind
        if kind == "opens":
            entry["opens"] = _OPENS_RE.search(txt).group(1).strip()
        else:
            desc = _macro_summary(txt)
            if desc:
                entry["description"] = desc
        launch.append(_with_hotkey(entry, base))

    hotkeys = []
    combos_lower = {k.lower(): e for k, e in combos.items()}
    mods = index_modules()
    active = [m.lower() for m in mods["active"]]
    parked = [m.lower() for m in mods["quarantined"]]
    for f in _hotkey_module_files():
        entry = _entry(f.stem)
        bm = combos_lower.get(f"hotkeys\\{f.stem}.ahk".lower())
        if bm:
            entry["combo"] = bm["combo"]
            if bm["phrase"] != entry["name"]:
                entry["voice_phrase"] = bm["phrase"]
        # A module file that isn't wired in must not look like a working one.
        entry.update(_module_wiring(f.stem, active, parked, combos_lower))
        st = body_status(f.stem)
        if st and st.get("age_seconds", 0) < STATUS_LIST_MAX_AGE_S:
            entry["status"] = st        # what a long-running body last reported
        entry.update(_lastrun_fields(f.stem))
        if _draft_file(f.stem).exists():
            entry["has_draft"] = True     # code no press runs yet (enable_module)
        hotkeys.append(entry)

    snippets = []
    snip = _snippets_file()
    if snip.exists():
        for line in _read_text_any(snip).splitlines():
            m = re.match(r"^:\*?[^:]*:(.+?)::(.*)$", line.strip())
            if m:
                exp = m.group(2).strip()
                s = {"abbrev": m.group(1)}
                if exp in ("{", ""):
                    s["dynamic"] = True          # a code block: no text to preview
                else:
                    s["expansion_preview"] = exp[:80]
                snippets.append(s)

    out = {"note": LIST_NOTE, "workflows": workflows, "launch_macros": launch,
           "ai_actions": ai_actions, "hotkey_modules": hotkeys, "snippets": snippets,
           "voicekit_tools": tools}
    if want_kind is not None or (name_contains or "").strip():
        out = _list_filtered(out, want_kind, (name_contains or "").strip())
        hotkeys = out.get("hotkey_modules", [])
    if any("not_loaded" in h or "unregistered" in h for h in hotkeys):
        out["note"] += (" A hotkey module with not_loaded does nothing when its key is "
                        "pressed (unregistered: press_hotkey can't find its key); "
                        "read_hotkey_module says how to wire it in.")
    gone = missing_module_files_problem()
    if gone:
        out["note"] += " " + gone
    return out


def _list_filtered(out: dict, kind: str | None, needle: str) -> dict:
    """list_automations' reply cut to `kind` and to the entries whose name,
    base, voice_phrase or snippet abbreviation holds `needle` (caseless). A
    category with nothing left is left out; nothing left at all says so,
    with close names when a needle was given."""
    low = needle.lower()
    # Also with the spaces taken out on both sides, so the spelling a file,
    # the bridge map or a log line shows ('InvoiceScrape', the file stem)
    # finds 'Invoice Scrape' (review 2026-12-23).
    squashed = re.sub(r"\s+", "", low)

    def hit(e: dict) -> bool:
        vals = [str(e.get(k, "")).lower() for k in ("name", "base", "voice_phrase", "abbrev")]
        return any(low in v or (squashed and squashed in re.sub(r"\s+", "", v)) for v in vals)

    keys = [LIST_KINDS[kind]] if kind else list(LIST_KINDS.values())
    cut = {"note": out["note"]}
    for k in keys:
        rows = [e for e in out[k] if not low or hit(e)]
        if rows:
            cut[k] = rows
    if len(cut) == 1:
        what = f" of kind {kind}" if kind else ""
        close = ""
        if low:
            try:
                close = _close_matches(clean_phrase(needle).replace(" ", ""), "any")
            except Exception:           # noqa: BLE001 — a suggestion is optional
                close = ""
        cut["note"] = "Nothing" + what + (" has that in its name." if low else " exists.") \
            + close
    return cut


# list_automations' one statement of how every entry is said, so no entry
# needs to repeat it.
LIST_NOTE = ("Say a workflow, launch macro, AI action or tool as \"open <name>\" (a "
             "workflow's loop: \"open loop <name>\"); a hotkey module by the phrase paired "
             "to its combo in Voice Access (its name unless voice_phrase says otherwise). "
             "voice_phrase appears only where the phrase differs.")

# Header lines the generators write (create_launch_macro, New Automation),
# which say nothing about what a macro does.
_GENERATED_HEADER_RE = re.compile(
    r"^(?:.*\s{2,}\((?:created|workflow, saved) [^)]*\)|Trigger by voice:.*|"
    r"Runs top to bottom.*|\(or its companion hotkey.*|Opens:.*)$", re.I)


def _macro_summary(txt: str, cap: int = 160) -> str:
    """One line on what a hand-written macro does, for the listing: its
    '; About:' line when it has one, else the first header line that isn't
    one a generator writes (name and date, 'Trigger by voice:', 'Runs top to
    bottom'), cut at `cap`. "" when the header holds only generated lines."""
    lines = _macro_description(txt, cap=100_000).splitlines()
    about = next((ln[6:].strip() for ln in lines if ln.lower().startswith("about:")), None)
    s = about if about is not None else \
        next((ln for ln in lines if not _GENERATED_HEADER_RE.match(ln)), "")
    return s if len(s) <= cap else s[:cap].rstrip() + " …"


def read_workflow(name: str) -> dict:
    base = _workflow_base(name)
    steps_file = _steps_file(base)
    if not steps_file.exists():
        raise VoiceKitError(f"No workflow named '{_given(name)}' (looked for "
                            f"{steps_file.name}).{_near_miss(base, 'workflow')}")
    steps = []
    for line in _read_text_any(steps_file).splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        parts = line.split("|")
        while len(parts) < 4:
            parts.append("")
        steps.append({"type": parts[0],
                      "a": wf_decode(parts[1]),
                      "b": wf_decode(parts[2]),
                      "c": wf_decode(parts[3])})
    # A password's suggested answer is never shown: the engine never stores
    # one any more (the recorder, Add Step and create_workflow refuse it),
    # but a steps file written by hand or by an older version may hold one.
    # The engine asks an "ASK" or "Ask" line too (WfAskLabels compares the
    # type with `!=`, which folds A-Z), so the type is compared the same way.
    hid = 0
    for s in steps:
        if _ahk_caseless(s["type"]) == "ask" and s["b"] != "" and is_secret_input(_ahk_trim(s["a"])):
            s["b"] = SECRET_SHOWN
            hid += 1
    # inputs: what a run asks for up front and a batch row must answer — the
    # ask labels, then every {{Name}} no step sets (lib\Workflow.ahk
    # WfAskLabels; test_input_labels_match_the_engine pins the two together).
    inputs = _input_labels(steps)
    # Named as the steps file spells it; base only when it isn't the name
    # without spaces (list_automations' rule).
    base = _disk_base(steps_file, base)
    out = {"name": space_out(base)}
    if base != space_out(base).replace(" ", ""):
        out["base"] = base
    out.update({"steps": steps, "inputs": inputs,
                "secret_inputs": [l for l in inputs if is_secret_input(l)]})
    if hid:
        out["note"] = ("A password's suggested answer is never shown, so it reads (hidden). "
                       "Leave it empty if you send these steps back: a password is asked on the "
                       "user's screen each run and never saved.")
    return out


def get_bridge_map() -> dict:
    mapfile = _bridge_map_file()
    entries = []
    if mapfile.exists():
        for line in _read_text_any(mapfile).splitlines():
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            # Trim each field like the GUI does (VoiceKitHome.ahk) — the file is
            # the user's hand-maintained recreate list, so padded fields happen.
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 3:
                entries.append({"combo": parts[0], "phrase": parts[1], "file": parts[2],
                                "created": parts[3] if len(parts) > 3 else ""})
    # Free = the same rule the allocator and the GUI's key dropdown use, so a
    # commented-out registration still holds its key (see _used_bridge_keys).
    used = _used_bridge_keys()
    free = [k for k in BRIDGE_POOL if k not in used]
    return {"entries": entries, "free_keys": free, "reserved_keys": list(RESERVED_BRIDGE_KEYS)}


# ---------------------------------------------------------------------------
# Run / trigger / delete
# ---------------------------------------------------------------------------
def _run_args(args, line_breaks: bool = False) -> list[str]:
    """run_automation's / run_process's `args`, checked: a list of plain
    strings (each becomes one argv entry — no shell is involved, so spaces,
    & and quotes arrive exactly as given). NUL is always refused (no command
    line can hold one). Line breaks are refused unless `line_breaks`
    (run_automation keeps the refusal it always had). run_process passes
    True — CreateProcess with a list2cmdline-quoted argument hands \r and \n
    back unchanged to a C runtime argv parser (measured: python -c with a
    three-line program, and 'q"\r\nz', arrive intact)."""
    if args is None:
        return []
    if isinstance(args, str) or not isinstance(args, (list, tuple)):
        raise VoiceKitError("'args' is a list of strings, one per argument — e.g. "
                            "[\"%TEMP%\\\\sample.pdf\"].")
    out = []
    for a in args:
        if not isinstance(a, str):
            raise VoiceKitError(f"Every argument must be a string (got {type(a).__name__}).")
        if "\0" in a:
            raise VoiceKitError("An argument can't contain a NUL character.")
        if not line_breaks and any(ch in a for ch in "\r\n"):
            raise VoiceKitError("An argument can't contain a line break.")
        out.append(a)
    return out


def _workflow_file_args(args: list[str]) -> list[str]:
    """A workflow's arguments stand in for the File Explorer selection
    ({{selected_file}} / {{selected_files}}), so each must be an existing file
    or folder. Returned as full paths (%USERPROFILE% / %TEMP% forms expanded)."""
    out = []
    for a in args:
        p = expand_user_paths(a.strip())
        path = Path(p) if p else None
        if not path or not path.is_absolute() or not (path.is_file() or path.is_dir()):
            raise VoiceKitError(
                f"'{a}' isn't an existing file or folder (give a full path). A workflow's "
                f"arguments are files standing in for the File Explorer selection — its "
                f"{{{{selected_file}}}} / {{{{selected_files}}}} values. Try it on a fixture: "
                f"create a sample file under %TEMP% (run_ahk_snippet can write one) rather "
                f"than pointing at a real client document." + _missing_hint(a))
        out.append(str(path.resolve()))
    return out


# Fields where the engine resolves {{Name}} (lib\Workflow.ahk WfSubstFieldIdx,
# which WfSubstStep / WfStepSubstText follow), in field order: "a" = paramA,
# "b" = paramB, "c" = paramC (read_workflow's keys). A `module` step has none:
# which program a run starts is fixed when the workflow is written; neither
# does a name (set/capture/waitfile paramA) or any seconds / create flag.
# test_subst_fields_match_the_engine compares every type with the engine.
_SUBST_FIELDS = {**{t: ("a",) for t in ("text", "keys", "run", "waitwin", "move", "close", "drag")},
                 **{t: ("a", "b") for t in ("focus", "click", "dblclick", "rclick", "hover",
                                             "if", "waitfor", "renamefile", "movefile")},
                 **{t: ("b",) for t in ("collect", "set", "capture", "waitfile")},
                 "fill": ("a", "b", "c")}     # fill's value is the one substituted paramC
# The substituted fields where a {{Name}} nothing defines is NOT an input
# (lib\Workflow.ahk WfInputExcepted): a keys step (its own syntax is braces),
# a capture's command line (code — {{.State}} templates are not questions),
# and a renamefile/movefile's FILE (an unknown name there is a typo of a
# waitfile name; asking "Downlaod:" for a path would hide it).
_INPUT_EXCEPT = {"keys": ("a", "b", "c"), "capture": ("b",), "renamefile": ("a",),
                 "movefile": ("a",)}
# The step types whose paramA DEFINES a name (lib\Workflow.ahk WfVarNames).
# The one list: every "is this name set by the workflow?" question uses it.
_DEFINING_TYPES = ("ask", "collect", "set", "capture", "waitfile")
# lib\Workflow.ahk WfBuiltinNames — plus every name starting "date:"
# (_is_builtin_value_name). {{file_name}} is not one: it exists only inside a
# renamefile's new name (_step_provides).
_BUILTIN_VALUE_NAMES = frozenset({"clipboard", "date", "time", "datetime", "selected_file",
                                  "selected_files", "downloads", "documents", "desktop"})
# The step types that change a file on disk (rename it, move it).
_FILE_CHANGE_TYPES = ("renamefile", "movefile")


def _is_builtin_value_name(name: str) -> bool:
    """lib\\Workflow.ahk WfIsBuiltinName: a built-in value's name (any case),
    or any name starting "date:" — checked as a name, never read. As the
    engine does it: StrLower, then `=` (A-Z only) for the prefix and `==`
    for the names."""
    n = _ahk_strlower(str(name))
    return _ahk_caseless(_utf16_slice(n, 0, 5)) == "date:" or n in _BUILTIN_VALUE_NAMES


def _input_fields(t: str) -> tuple:
    """The fields of a step type where an unknown {{Name}} is an input:
    _SUBST_FIELDS minus _INPUT_EXCEPT."""
    ex = _INPUT_EXCEPT.get(t, ())
    return tuple(f for f in _SUBST_FIELDS.get(t, ()) if f not in ex)


def _step_provides(t: str, field: str, name: str) -> bool:
    """lib\\Workflow.ahk WfStepProvides: {{file_name}} in a renamefile's new
    name is the file's current name — the step provides it."""
    return t == "renamefile" and field == "b" and _ahk_strlower(_ahk_trim(name)) == "file_name"


def _defined_names(steps: list[dict]) -> list[str]:
    """Every name the workflow defines, in step order, each once (caseless) —
    lib\\Workflow.ahk WfVarNames, with its blank-label fallbacks. Steps are
    read_workflow dicts."""
    out, seen = [], set()
    for s in steps:
        if s["type"] not in _DEFINING_TYPES:
            continue
        nm = _ahk_trim(s.get("a", "")) or {"ask": "Input", "collect": "Collected"}.get(s["type"], "")
        if nm and _ahk_caseless(nm) not in seen:
            seen.add(_ahk_caseless(nm))
            out.append(nm)
    return out


def _selection_usage(steps: list[dict]) -> tuple[bool, bool]:
    """(single, plural): whether the workflow uses {{selected_file}} /
    {{selected_files}} without defining that name itself — lib\\Workflow.ahk
    WfSelectionUsage (every substituted field counts)."""
    defined = {_ahk_caseless(n) for n in _defined_names(steps)}
    single = plural = False
    for s in steps:
        for f in _SUBST_FIELDS.get(s["type"], ()):
            for m in _VAR_RE.finditer(s.get(f, "")):
                # The engine: nm := StrLower(name), then a caseless Map and
                # `=` (both fold A-Z only).
                nm = _ahk_caseless(_ahk_strlower(m.group(1)))
                if nm in defined:
                    continue
                single = single or nm == "selected_file"
                plural = plural or nm == "selected_files"
    return single, plural


def _changes_selected_files(steps: list[dict]) -> bool:
    """True when a workflow takes the File Explorer selection AND renames or
    moves files: started from here without a fixture (a plain run, a batch,
    a loop, its companion hotkey) it would act on whatever the user happens
    to have selected — the file it renames may be the selected one or one
    found from it, so both count."""
    return any(_selection_usage(steps)) and any(s["type"] in _FILE_CHANGE_TYPES for s in steps)


def _selection_change_refusal(base: str, what: str, steps: list[dict] | None = None) -> str:
    """The fixed refusal for _changes_selected_files: never a batch or loop
    over MCP — a fixture in args (test=True or dry_run=True), or the user's
    own voice. A workflow with inputs can't be test-run or dry-run (a dialog
    would ask for them), so then the fixture route goes through a copy whose
    inputs are set steps, and no dry run is offered. Every call a refusal
    advises is one run_automation allows (a conformance test makes each)."""
    disp = space_out(base)
    # A test run really waits for a new file: one watching Downloads (or a
    # folder outside %TEMP%) is refused under test=True, so then the copy
    # must watch %TEMP% too, and the original gets only a dry run.
    real = steps is not None and _test_moves_real_files(steps)
    watch = ", and whose Wait for a new file step watches a folder under %TEMP%" if real else ""
    if steps is not None and _input_labels(steps):
        fixture = (f"Try it on a fixture instead: it has inputs, which a test run can't answer, "
                   f"so make a copy whose inputs are set steps{watch}, create a sample file under "
                   f"%TEMP% and call run_automation('<copy>', args=['<that file>'], test=True) "
                   f"— args stand in for the selection.")
    elif real:
        fixture = (f"Preview it instead: run_automation('{disp}', dry_run=True) logs its steps "
                   f"without waiting for, renaming or moving anything. A test run would really "
                   f"wait for a new file in Downloads (or a folder outside %TEMP%), so to test it "
                   f"make a copy whose Wait for a new file step watches a folder under %TEMP%, "
                   f"create a sample file under %TEMP% and call run_automation('<copy>', "
                   f"args=['<that file>'], test=True) — args stand in for the selection.")
    else:
        fixture = (f"Try it on a fixture instead: create a sample file under %TEMP% and call "
                   f"run_automation('{disp}', args=['<that file>'], test=True) — args stand in "
                   f"for the selection; dry_run=True logs its steps without renaming or moving "
                   f"anything.")
    # One file at a time ({{selected_file}} and not {{selected_files}}):
    # with several selected, "open <name>" asks once and then runs once per
    # file. A workflow that takes them all at once just gets them all.
    one_by_one = steps is not None and _selection_usage(steps) == (True, False)
    return (f"'{disp}' uses the file selected in File Explorer and renames or moves files, so "
            f"{what} would act on whatever the user happens to have selected right now. "
            f"{fixture} To run it on real files, the user selects them in File Explorer and "
            f"says 'open {disp}'"
            + (" (with several files selected it asks once, then does them one by one)"
               if one_by_one else "") + ".")


def _test_moves_real_files(steps: list[dict]) -> bool:
    """True when a TEST run (not a dry run) of these steps could rename or
    move a file that isn't a fixture: the workflow renames or moves files
    and one of its Wait for a new file steps watches Downloads (no folder
    given), a folder written with a {{value}}, or a literal folder outside
    %TEMP%. A test run really waits and really renames — so a file the user
    downloads meanwhile would be the one renamed. Judged by the TEXT only."""
    if not any(s["type"] in _FILE_CHANGE_TYPES for s in steps):
        return False
    tmp = os.path.normcase(privacy.temp_dir().rstrip("\\")) + "\\"
    for s in steps:
        if s["type"] != "waitfile":
            continue
        w = where_parts(s.get("b", ""))
        folder = w["folder"]
        if w["downloads"] or "{{" in folder or not path_root_len(folder):
            return True
        if not os.path.normcase(folder + "\\").startswith(tmp):
            return True
    return False


def _real_files_test_refusal(base: str, steps: list[dict] | None = None) -> str:
    """The refusal for _test_moves_real_files. A dry run is offered only to
    a workflow without inputs: one with inputs is refused a dry run as well
    (a dialog would ask for them), so then the copy is the only way.
    run_automation refuses a workflow with inputs earlier (_refuse_untestable),
    so its branch is a guard for any other caller."""
    disp = space_out(base)
    lead = (f"'{disp}' waits for a new file in Downloads (or in a folder outside %TEMP%) and "
            f"renames or moves it, and a test run really does its file steps — a file that "
            f"arrived there meanwhile would be renamed or moved. ")
    if steps is not None and _input_labels(steps):
        return lead + ("Test a copy instead: its Wait for a new file step watching a folder under "
                       "%TEMP%, and its inputs made set steps (a test run can't answer an input).")
    return lead + (f"Preview it with run_automation('{disp}', dry_run=True) (file steps are logged, "
                   f"nothing is waited for, renamed or moved), or test a copy whose Wait for a "
                   f"new file step watches a folder under %TEMP%.")


def _workflow_uses_selected_file(base: str) -> bool:
    """True when a workflow references the SINGULAR {{selected_file}} and no
    step of its own defines that name (mirrors WfSelectionNeeds = 2). Such a
    run refuses to start unless exactly one file is selected — with a modal
    popup on the user's desktop — so run_automation checks the args count
    first and refuses instead."""
    return _selection_usage(read_workflow(base)["steps"])[0]


def run_automation(name: str, wait_seconds: int = 0, args: list | None = None,
                   test: bool = False, dry_run: bool = False, background: bool = False) -> dict:
    """Trigger any spoken automation (workflow, launch macro, AI action, or
    VoiceKit tool) by launching its macro — the same thing Voice Access does
    when the user says 'open <name>', including the working directory (the
    macro's own folder, like its Start Menu shortcut). A 'loop <name>' phrase
    starts a workflow's loop companion (repeats until stopped — the floating
    Stop Looping button, Ctrl+Alt+Shift+X, or a failing step). With
    wait_seconds > 0, waits that long for the script to finish and reports how
    it went; otherwise fire-and-forget.

    `args` are passed to the script as its command-line arguments (A_Args), as
    an argv list — no shell. For a workflow they must be existing files or
    folders: they become its selection ({{selected_file}} / {{selected_files}})
    instead of whatever File Explorer has selected. A raw script decides what
    its arguments mean (a %USERPROFILE% / %TEMP% form or a privacy token in one
    arrives as the real path — WP9). Refused for Workflow Studio (its argument means 'load
    this file' / '/record') and for 'loop <name>' phrases.

    Every run it WAITS on (wait_seconds > 0, or test=True) can hand values
    back: each VkResult(value) call in the macro (lib\\_Common.ahk) becomes one
    entry of `result`, in order, and the macro's stdout (FileAppend(x, "*"))
    and stderr ("**") come back as `stdout` / `stderr` — each only when
    non-empty. The channel is the launched script's alone
    (%VOICEKIT_RUN_SCRIPT%): what it Run()s inherits the variables but
    VkResult / VkTestMode ignore them there. A fire-and-forget run is
    launched exactly as before.

    test=True — a QUIET test run: lib\\TestShim.ahk is loaded ahead of the
    macro, so MsgBox / TrayTip / InputBox / ToolTip / FileSelect / DirSelect
    are recorded in `dialogs` instead of shown (MsgBox answers its default
    button — what Enter would; InputBox and the file pickers are cancelled;
    ToolTip returns a real, invisible window); the macro's own OnError
    handlers run as on a voice run, and an error none of them handles comes
    back as `uncaught_error` with no dialog (exit 3); load errors (exit 2)
    as `load_errors`, anything else on stderr as `stderr`; VkTestMode() is
    true in the macro. wait_seconds 0 means "up to the cap" — a test run always
    reports — and on timeout the run and everything it started are KILLED
    (`killed`), unlike a normal run. NOT covered — it is quiet, not
    sandboxed: custom Gui windows still appear, anything the macro Run()s in
    another process is untouched, and real side effects (file writes,
    keystrokes, clicks, emails) really happen — a workflow's waitfile really
    waits (bounded by the cap) and its renamefile / movefile really rename
    and move. Refused for Workflow Studio, VoiceKit's own tools, 'loop
    <name>', a workflow with inputs (ask steps, or a {{Name}} no step sets),
    a workflow that renames or moves files after waiting for a new file in
    Downloads or any folder outside %TEMP% (use dry_run=True), and a macro
    with a dialog-mode #Warn line. The pattern: a fixture under %TEMP%
    passed in args, test=True, and VkResult for what to check.

    A workflow that uses the File Explorer selection and renames or moves
    files is refused without args (test or not — from here it would act on
    whatever the user has selected; dry_run=True is fine when it has no
    inputs), and so are
    'loop <name>', run_workflow_batch (except a dry_run, rows or source,
    which launches nothing) and press_hotkey on its companion hotkey.

    dry_run=True (implies test=True) — the same quiet run under
    lib\\DryRunShim.ahk: keystrokes, clicks, mouse moves and control writes
    (Send*, Click, MouseClick/Drag/Move, ControlSend/SendText/Click/SetText/
    Focus/SetChecked/ChooseIndex/ChooseString, EditPaste) and lib\\UIA.ahk's
    UiaSetValue / UiaInvoke / UiaFocus are LOGGED instead of performed and
    come back in order as `actions` (a paste records the clipboard it would
    have pasted). For a workflow their typed text is withheld like its
    popups (lengths only). NOT covered: what the script Run()s, its file
    and clipboard writes, window commands, and COM / DllCall it makes
    itself — VkDryRun() is true in the script so it can skip those. A
    workflow's own file steps ARE covered (logged with their step number,
    nothing waited for, renamed or moved); its capture commands still run.

    test / dry_run also take the name of an ISOLATED hotkey module: its body
    (hotkeys\\bodies\\<Base>.body.ahk) runs directly under the shim in its
    own folder. Refused for a module that runs inside VoiceKit (isolate=
    False), for a body that is already running, and without test/dry_run
    (press_hotkey triggers a module for real)."""
    given = _given(name)
    name = _run_lookup_name(name)
    took = _fallback_note(given, name) if name != given else ""

    def noted(r: dict) -> dict:             # the reply says when 'open ' was dropped
        if took and isinstance(r, dict):
            r["name_note"] = took
        return r

    phrase, base = _as_given(name)          # a literal 'Zq!' runs Zq!.ahk, not Zq.ahk
    argv = _run_args(args)
    arg_tokens = _input_tokens(argv)        # remembered past the call (_remember_tokens)
    dry_run = bool(dry_run)
    test = bool(test) or dry_run
    background = bool(background)
    if background and not test:
        raise VoiceKitError("background=True is for test and dry runs. A real run is already in "
                            "the background with wait_seconds=0: its job_id is in the reply "
                            "(read_job / stop_job).")
    macro = _macro_file(base)
    if macro.exists():
        if test and base.lower() == "workflowstudio":
            _refuse_untestable(macro, base, False)
        if argv and base.lower() == "workflowstudio":
            raise VoiceKitError("Workflow Studio doesn't take arguments here — its argument "
                                "means 'load this steps file' or '/record'. Run it without args.")
        # Workflow Studio is #SingleInstance Force: relaunching it would kill an
        # open session and lose unsaved recorded steps (the GUI's OpenStudioSafely
        # guards this; do the same headlessly by refusing rather than clobbering).
        # Deliberately NOT anchored on REPO_ROOT: here a false "running" only
        # refuses a launch, while a false "not running" destroys a session.
        # A failed scan (None) refuses too: it may be open.
        if base.lower() == "workflowstudio":
            studio = _ahk_script_running("WorkflowStudio.ahk", anchored=False)
            if studio is None:
                raise VoiceKitError("Couldn't check whether Workflow Studio is already open (the "
                                    "process check didn't answer), so it wasn't launched — "
                                    "launching over an open one would discard any unsaved "
                                    "recorded steps. Try again in a moment.")
            if studio:
                raise VoiceKitError("Workflow Studio is already open — launching it again would "
                                    "discard any unsaved recorded steps. Ask the user to save or "
                                    "close it first.")
        is_workflow = _steps_file(base).exists()
        if argv and not is_workflow:
            # What a masked response showed (a privacy token, %USERPROFILE%)
            # is what an agent passes back; the script gets the real path.
            argv = [expand_user_paths(a) for a in argv]
        if argv and is_workflow:
            argv = _workflow_file_args(argv)
            # The engine would refuse too — but with a modal popup on the
            # user's desktop that nobody here can dismiss. Refuse first.
            if len(argv) != 1 and _workflow_uses_selected_file(base):
                raise VoiceKitError(
                    f"This workflow uses {{{{selected_file}}}} — exactly one file — but "
                    f"{len(argv)} arguments were given. Pass one file, or use "
                    f"{{{{selected_files}}}} in the workflow to take several.")
        wf_steps = read_workflow(base)["steps"] if is_workflow else []
        if test:
            _refuse_untestable(macro, base, is_workflow, dry_run)
            # A TEST run (not a dry run) really waits, renames and moves: a
            # Wait for a new file step on Downloads would pick up a real file.
            if is_workflow and not dry_run and _test_moves_real_files(wf_steps):
                raise VoiceKitError(_real_files_test_refusal(base, wf_steps))
        # A run of a workflow that uses the selection and renames or moves
        # files, with no fixture in args, would act on the user's real
        # selection — test run or not: started from here, nobody chose what
        # is selected for it (2026-11-10: only test runs were refused). A dry
        # run logs file steps instead of doing them.
        if is_workflow and not dry_run and not argv and _changes_selected_files(wf_steps):
            raise VoiceKitError(_selection_change_refusal(
                base, "a test run without args" if test else "a run started from here without "
                "args", wf_steps))
        since = datetime.now().strftime("%Y%m%d%H%M%S")
        # cwd = the macro's folder: what its Start Menu shortcut sets, so a
        # script using relative paths behaves the same here as by voice.
        if test:
            r = _test_run(macro, argv, wait_seconds, is_workflow, space_out(base),
                          tokens=arg_tokens, dry_run=dry_run, background=background,
                          base=base, since=since)
            if background:
                if argv:
                    r["args"] = argv
                return noted(r)
        else:
            r = _launch_and_report([AHK_EXE, str(macro), *argv], space_out(base), str(macro),
                                   wait_seconds, cwd=str(macro.parent), tokens=arg_tokens,
                                   base=base, mode="run", is_workflow=is_workflow, since=since)
        if argv:
            r["args"] = argv
        # A workflow's generated stub always exits 0, so its exit code says
        # nothing — but the engine records what the run did. Non-workflow
        # macros (AI actions, tools) leave no record and report as before.
        if is_workflow:
            r = _workflow_test_outcome(r, base, since) if test else _attach_outcome(r, base, since)
        if test:
            _record_test_run(space_out(base), base, "dry_run" if dry_run else "test",
                             is_workflow, since, r, arg_tokens)
        return noted(r)
    # An isolated hotkey module, by name: its body under the test shims.
    mod_base = _run_module_target(name, base)
    if mod_base:
        return noted(_run_module_test(mod_base, argv, wait_seconds, test, dry_run, arg_tokens,
                                      background=background))
    # 'loop <name>': the workflow's loop companion (same target as its
    # 'loop <name>.lnk' — lib\LoopRunner.ahk resolves the steps file itself).
    if phrase.lower().startswith("loop ") and phrase[5:].strip():
        wf_base = to_base(phrase[5:])
        if _steps_file(wf_base).exists():
            # First, so neither refusal below steers it to run_workflow_batch.
            wf_steps = read_workflow(wf_base)["steps"]
            if _changes_selected_files(wf_steps):
                raise VoiceKitError(_selection_change_refusal(wf_base, "a loop started from here",
                                                              wf_steps))
            if test:
                raise VoiceKitError(
                    "A loop can't be test-run: it repeats until someone stops it (and shows a "
                    "floating Stop Looping window), so there is no single outcome to wait for. "
                    f"Test one pass: run_automation('{space_out(wf_base)}', test=True); for rows "
                    "of inputs use run_workflow_batch.")
            if argv:
                raise VoiceKitError("A loop doesn't take arguments (LoopRunner's own arguments "
                                    "are the workflow and a batch file). Run the workflow once "
                                    "with args, or use run_workflow_batch for rows of inputs.")
            _refuse_if_loop_running()
            since = datetime.now().strftime("%Y%m%d%H%M%S")
            r = _launch_and_report(
                [AHK_EXE, str(REPO_ROOT / "lib" / "LoopRunner.ahk"), wf_base],
                f"loop {space_out(wf_base)}", str(REPO_ROOT / "lib" / "LoopRunner.ahk"),
                wait_seconds, cwd=str(REPO_ROOT), base=wf_base, mode="loop",
                is_workflow=True, since=since)
            if not r.get("finished"):
                r["note"] = ("Looping until stopped — the floating Stop Looping button, "
                             "saying 'click stop looping', or Ctrl+Alt+Shift+X ends it; "
                             "it also stops itself if a step fails.")
            return noted(_attach_outcome(r, wf_base, since, exit_codes=True))
        raise VoiceKitError(f"No workflow named '{space_out(wf_base)}' to loop — "
                            f"list_automations shows what exists."
                            f"{_near_miss(wf_base, 'workflow')}")
    raise VoiceKitError(f"No automation named '{given}' to run — "
                        f"list_automations shows what exists.{_near_miss(base, 'any')}")


def _run_answers(name: str) -> bool:
    """Whether run_automation has something to run for `name` exactly as
    given: a macro, an isolated-or-not hotkey module (by name or voice
    phrase), or a workflow's 'loop <name>'."""
    try:
        phrase, base = _as_given(name)
    except VoiceKitError:
        return False
    if _macro_file(base).exists() or _run_module_target(name, base):
        return True
    rest = _prefix_rest(phrase, "loop")
    return bool(rest) and _steps_file(to_base(rest)).exists()


def _run_lookup_name(name: str) -> str:
    """The name run_automation acts on: as given when something answers to
    it (a real 'Open Pad' wins), else without a leading 'open ' — the voice
    phrase list_automations shows ('open Email', 'open loop Email')."""
    n = _given(name)
    rest = _prefix_rest(n, "open")
    # Not as given when it is ANY automation (_exists_as_anything), even
    # one there is nothing to run for: the not-found error then says what.
    if not rest or _run_answers(n) or _exists_as_anything(n):
        return n
    try:
        _require_name(rest)
    except VoiceKitError:
        return n
    # 'open loop X' with both a 'Loop X' automation and workflow X: the
    # phrase means either one, so neither is run.
    inner = _prefix_rest(rest, "loop")
    if inner:
        try:
            own = _as_given(rest)[1]
            wf = _as_given(inner)[1]
        except VoiceKitError:
            own = wf = ""
        if own and wf and _macro_file(own).exists() and _steps_file(wf).exists():
            loop_name, wf_name = space_out(own), space_out(wf)
            raise VoiceKitError(
                f"'{n}' could mean two automations: the launch macro '{loop_name}' "
                f"(run_automation('{loop_name}') runs it) or the loop of workflow "
                f"'{wf_name}', which can't be started by name while that macro exists — "
                f"rename one of them (run_workflow_batch('{wf_name}', rows=...) feeds the "
                f"workflow's loop rows). Nothing was run.")
    return rest


def _launch_and_report(cmd: list, launched: str, file: str, wait_seconds: int,
                       cwd: str | None = None, tokens: tuple = (), *, base: str = "",
                       mode: str = "run", is_workflow: bool = False, since: str = "") -> dict:
    # cwd: what the voice shortcut would use (a macro's own folder; the repo
    # root for a loop) — without it a launch ran in the MCP server's cwd.
    # NOT a _ProcTree: this is the user's automation, launched the way their
    # voice shortcut launches it, and it must outlive this server and any
    # cancelled request. It is a RUN RECORD in the jobs folder (see "Run
    # records"): read_job / stop_job know it by its job_id.
    result = {"launched": launched, "file": file}
    wait_seconds, capped = _cap_wait(
        wait_seconds, "wait_seconds", 0,
        "pass 0 and poll — read_job(job_id) for a run, read_workflow_sheet for a batch or loop")
    if capped:
        result["wait_capped"] = capped
    # Every launch gets the result channel (VkResult -> `result`, VkStatus,
    # VkAlert) and a stdout: all THREE std handles are given, stdout/stderr
    # to files — redirecting just one would hand the child the server's
    # other two, the MCP protocol pipe among them — so a macro's
    # FileAppend(x, "*") works (a launched macro has no console, and that
    # call used to crash it).
    jid, folder = _new_job_dir("automation")
    env = _run_env(VOICEKIT_RESULT_FILE=str(folder / "result.txt"),
                   VOICEKIT_RUN_SCRIPT=_run_script(file))
    try:
        with open(folder / "stdout.txt", "wb") as fo, open(folder / "stderr.txt", "wb") as fe:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=fo, stderr=fe)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    _remember_tokens(proc.pid, tokens)
    entry = _record_run(jid, folder, proc, launched=launched, base=base, mode=mode,
                        is_workflow=is_workflow, since=since, file=file, cwd=cwd, tokens=tokens)
    if wait_seconds <= 0:
        result["finished"] = False
        result["job_id"] = jid
        result["note"] = ("Running on the desktop now; a failing step shows a popup naming it. "
                          f"read_job('{jid}') reports how it ends; stop_job('{jid}') ends it.")
        return result
    try:
        rc = proc.wait(timeout=wait_seconds)
    except subprocess.TimeoutExpired:
        rc = None
    if rc is not None:
        result["finished"] = True
        result["exit_code"] = rc
        result["note"] = ("Finished cleanly." if rc == 0 else
                          f"Exited with code {rc} — something in it failed.")
        _attach_run_outputs(result, folder)
        st = _status_line(folder / "status.txt")
        if st:
            result["status"] = st
        _read_alerts(folder, result)
        with entry["lock"]:
            _write_json_once(folder / "exit.json", {"state": "exited", "exit_code": rc,
                                                    "ended": _now_text(),
                                                    "ended_epoch": time.time()})
            if st:
                # status.txt goes below: the record keeps the last line, so
                # read_job still says how far a failed run got.
                rec = _read_json(folder / "exit.json")
                if rec is not None:
                    rec["status"] = st
                    _write_json(folder / "exit.json", rec)
        # The reply carried them: no second copy of its values sits in %TEMP%.
        for f in _RUN_FILES:
            try:
                (folder / f).unlink(missing_ok=True)
            except OSError:
                pass
        return result
    result["finished"] = False
    result["job_id"] = jid
    # It keeps running (it is the user's automation, not ours to kill) —
    # but say exactly which processes are still going, so a caller never
    # mistakes them for its own work later, and what it is waiting on.
    result["still_running"] = _tree_of(proc.pid)
    _run_live_fields(result, folder,
                     [p["pid"] for p in result["still_running"]] or [proc.pid], is_workflow)
    dl = result.get("dialog") or (result.get("dialogs") or [None])[0]
    result["note"] = ((_run_dialog_note(dl, jid) + " ") if dl else "") + (
        f"Still running after {wait_seconds}s and left running; read_job('{jid}') reports how "
        f"it ends (exit code, VkResult values, its status line, a dialog it waits on) and "
        f"stop_job('{jid}') ends it.")
    return result


# ---------------------------------------------------------------------------
# Quiet test runs + the result channel (2026-10-01)
#
# From a session that used run_automation(args=...) as "the safe way to test":
# the macro's error MsgBox still appeared on the user's desktop (they stopped
# the run), and the macro had no way to hand a value back — FileAppend(x, "*")
# crashed it, a launched macro has no console. Now:
#  - every run run_automation WAITS on gets %VOICEKIT_RESULT_FILE% (lib\
#    _Common.ahk VkResult appends one JSON line per value) and stdout/stderr
#    redirected to files; the reply carries `result` and `stdout`.
#  - test=True loads lib\TestShim.ahk ahead of the macro (AutoHotkey's
#    /include switch): MsgBox / TrayTip / InputBox / ToolTip / FileSelect /
#    DirSelect are written to %VOICEKIT_TEST_LOG% instead of shown, an
#    uncaught error is logged and exits 3 instead of popping its dialog, and
#    %VOICEKIT_TEST%=1 lets the macro skip side effects (VkTestMode()). A test
#    run is a bounded child (_run_bounded): on timeout or a cancelled request
#    its whole tree is KILLED — unlike a normal run, it never outlives the
#    call that asked for it.
# ---------------------------------------------------------------------------
RUNS_ROOT: Path | None = None       # tests retarget; None = %TEMP%\VoiceKit\runs
RUN_KEEP_S = 24 * 3600              # an abandoned run folder (timed-out run) is pruned after this
RESULT_CAP_RECORDS = 200            # VkResult values returned per run
DIALOG_CAP_RECORDS = 100            # suppressed dialogs returned per run
DIALOG_TEXT_CAP = 2000              # characters of one dialog's text
_WARN_LINE_RE = re.compile(r"^.+ \(\d+\) : ==> Warning: ")
_LOAD_ERR_RE = re.compile(r"^.+ \(\d+\) : ==> ")      # AutoHotkey's /ErrorStdOut load error


_RUN_VARS = ("VOICEKIT_TEST", "VOICEKIT_TEST_LOG", "VOICEKIT_RESULT_FILE", "VOICEKIT_RUN_SCRIPT")


def _run_script(path) -> str:
    """%VOICEKIT_RUN_SCRIPT%: the full path of the ONE script a run's
    variables are for. AutoHotkey's Run() hands the environment to every
    child, so without it a macro the run started — or a master reloaded from
    a Home window a waited run opened, and everything THAT launched later —
    reported into this run's result file (deleted once the run ends, so its
    VkResult threw a dialog on a voice run) or believed it was under test.
    lib\\_Common.ahk's VkResult / VkTestMode act only when A_ScriptFullPath
    is this path (compared caseless, as full long paths)."""
    return os.path.abspath(str(path))


def _runs_dir() -> Path:
    return Path(RUNS_ROOT) if RUNS_ROOT else Path(tempfile.gettempdir()) / "VoiceKit" / "runs"


def _run_env(**set_vars: str) -> dict:
    """The server's environment for a launched automation, with the run's
    own variables set — and any of them this server happened to inherit
    removed first (names caseless, like Windows), so a run never reports
    into another run's files or believes it is under test when it isn't.
    Nothing else is added: the user's automation sees what a voice launch
    would, plus these."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in _RUN_VARS}
    env.update(set_vars)
    return env


def _new_run_dir() -> Path:
    """A fresh folder for one run's result / stdout / stderr / test-log
    files. Folders left by earlier runs (a run that outlived its wait keeps
    its files open) are pruned once they are a day old."""
    root = _runs_dir()
    root.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for old in root.iterdir():
        try:
            if old.is_dir() and now - old.stat().st_mtime > RUN_KEEP_S:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    while True:
        d = root / f"r{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        try:
            d.mkdir()
            return d
        except FileExistsError:
            continue


def _read_json_lines(path: Path, cap: int) -> tuple[list, int]:
    """(records, total) from a file of one-JSON-value-per-line records — a
    line that isn't JSON comes back as its text. At most `cap` records."""
    try:
        text = path.read_bytes().decode("utf-8-sig", "replace")
    except OSError:
        return [], 0
    out, total = [], 0
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if not line.strip():
            continue
        total += 1
        if len(out) >= cap:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            out.append(line)
    return out, total


def _split_warnings(stdout: str) -> tuple[list[str], str]:
    """(warnings, the rest): lib\\TestShim.ahk sends AutoHotkey's load-time
    warnings (#Warn VarUnset / Unreachable, StdOut) to stdout, where they
    come first — each a '<file> (<line>) : ==> Warning: ...' line plus any
    indented 'Specifically:' lines under it."""
    lines = stdout.split("\n")
    warnings: list[str] = []
    i = 0
    while i < len(lines) and _WARN_LINE_RE.match(lines[i]):
        block = [lines[i]]
        i += 1
        while i < len(lines) and lines[i].startswith((" ", "\t")) and lines[i].strip():
            block.append(lines[i].strip())
            i += 1
        warnings.append("  ".join(block))
    return warnings, "\n".join(lines[i:])


def _attach_run_outputs(result: dict, folder: Path) -> list[str]:
    """Add `result` (VkResult values, in order) and `stdout` / `stderr`
    (capped) to a finished run's reply, each only when non-empty. Returns
    the warnings split off stdout (a test run reports them)."""
    vals, total = _read_json_lines(folder / "result.txt", RESULT_CAP_RECORDS)
    if vals:
        result["result"] = vals
        if total > len(vals):
            result["result_truncated"] = f"{total} values in all — the first {len(vals)} are shown."
    # AutoHotkey, not a console program: FileAppend(x, "*") with no encoding
    # writes the ANSI code page, so that is the fallback after UTF-8.
    stdout, n_out, cut = _read_capped(folder / "stdout.txt", fallback=_ansi_codec())
    warnings, stdout = _split_warnings(stdout)
    if stdout.strip():
        result["stdout"] = stdout
        if cut:
            result["stdout_truncated"] = (f"{n_out} bytes in all — the first and last "
                                          f"{OUTPUT_CAP_BYTES // 2048} KB are shown.")
    stderr, _n, _cut = _read_capped(folder / "stderr.txt", fallback=_ansi_codec())
    if stderr.strip():
        result["stderr"] = stderr
    return warnings


def _warn_dialog_line(source: str) -> str:
    """The first '#Warn' line whose warnings show a DIALOG (no mode, or
    MsgBox) — '' when there is none. Such a line overrides lib\\TestShim.ahk's
    '#Warn ..., StdOut' and pops its dialog at load, before any code (the
    shim's included) runs: measured 2026-10-01."""
    for n, line in enumerate(source.splitlines(), 1):
        m = re.match(r"^\s*#Warn\b([^;]*)", line, re.IGNORECASE)
        if not m:
            continue
        parts = [p.strip().lower() for p in m.group(1).split(",")]
        mode = parts[1] if len(parts) > 1 else ""
        if mode in ("", "msgbox"):
            return f"line {n}: {line.strip()}"
    return ""


def _refuse_untestable(macro: Path, base: str, is_workflow: bool,
                       dry_run: bool = False) -> None:
    """What test mode can't run quietly — refused before anything launches,
    each with why and what to do instead (dry_run: the call asked for a dry
    run, so the advice names dry runs)."""
    low = base.lower()
    if low == "workflowstudio":
        raise VoiceKitError(
            "Workflow Studio can't be test-run: it is an editor window, not an automation, "
            "and launching it closes an open Studio session (#SingleInstance Force) with any "
            "unsaved recorded steps. Test the workflow itself: run_automation('<workflow>', "
            "test=True).")
    if low in _BUILTINS_LOWER:
        raise VoiceKitError(
            f"'{space_out(base)}' is one of VoiceKit's own tools — a window for the user, with "
            f"nothing for test mode to quiet (its windows are Gui windows, which test mode "
            f"doesn't hide). Run it without test=True if the user wants it open.")
    if is_workflow:
        steps = read_workflow(base)["steps"]
        labels = _input_labels(steps)
        if labels:
            # Every input, not just ask steps: since 2026-11-10 a {{Name}} no
            # step sets is asked up front in the same dialog window.
            asked = (f"This workflow has inputs ({', '.join(labels[:5])}"
                     f"{', ...' if len(labels) > 5 else ''}) — ask steps or {{{{Name}}}}s no "
                     f"step sets — and a run asks for them in a dialog window, which test mode "
                     f"can't answer: it would sit on the desktop until killed. ")
            if _changes_selected_files(steps):
                # Never steered to a batch: it would act on the live selection.
                # A copy still waiting in Downloads would be refused a test run.
                watch = (", its Wait for a new file step watching a folder under %TEMP%,"
                         if _test_moves_real_files(steps) else "")
                raise VoiceKitError(
                    asked + f"A batch isn't the way either: it uses the file selected in File "
                    f"Explorer and renames or moves files, so a batch would act on whatever the "
                    f"user has selected. The user can run it by voice ('open {space_out(base)}'), or test "
                    f"a copy whose inputs are set steps{watch} with run_automation('<copy>', "
                    f"args=['<a sample file under %TEMP%>'], test=True).")
            # Every way named here either launches nothing or says plainly
            # that it really runs: a batch types and clicks on the desktop.
            nm = space_out(base)
            raise VoiceKitError(
                asked + f"To check rows of answers without running anything: "
                f"run_workflow_batch('{nm}', rows=[{{...}}], dry_run=True). To "
                f"{'dry-run' if dry_run else 'test'} the steps, save a copy with set steps in "
                f"place of the inputs and run_automation('<copy>', "
                f"{'dry_run' if dry_run else 'test'}=True). run_workflow_batch without "
                f"dry_run really runs it on the desktop, one pass per row.")
        return
    try:
        source = macro.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return
    warn = _warn_dialog_line(source)
    if warn:
        raise VoiceKitError(
            f"This macro has a #Warn directive ({warn}) whose warnings show a dialog when the "
            f"script loads — before test mode's shim can catch anything, so it would appear on "
            f"the desktop. Remove it (VoiceKit's macros don't use #Warn), or make it "
            f"'#Warn All, StdOut' so warnings come back in the test run's output; "
            f"update_macro / edit_macro change it.")


_WITHHELD_TEXT = "(withheld: it can hold filled-in values; `run` says what happened)"

# What a dry run does NOT stop, as one short sentence — the reply's general
# warning when a script's source can't tell which of these it does (the full
# explanation is read_reference('testing')).
_DRY_NOT_COVERED = ("Not covered (these really happen): Run, file and clipboard writes, window "
                    "commands, PostMessage/SendMessage, its own COM/DllCall.")
# ...and for a workflow whose steps include them (2026-11-10): the engine
# logs a file step (one `actions` entry: fn + step number) and does nothing.
_DRY_WORKFLOW_NOTE = ("Its waitfile / renamefile / movefile steps were logged, not done: nothing "
                      "was waited for, renamed or moved.")
# What a macro's or body's own source shows it does that a dry run doesn't
# stop (_dry_not_covered). A match in a comment or a string only adds a
# warning, which is the safe side.
_DRY_EFFECTS = (
    ("Run", re.compile(r"\bRun(?:Wait|OrActivate|Ahk)?\b")),
    ("file writes", re.compile(
        r"\b(?:FileAppend|FileDelete|FileMove|FileCopy|FileRecycle\w*|FileSet\w+|FileOpen|"
        r"FileCreateShortcut|FileInstall|Dir(?:Create|Delete|Move|Copy)|Ini(?:Write|Delete)|"
        r"Reg(?:Write|Delete\w*)|Download|RobustMove)\b")),
    ("clipboard writes", re.compile(r"\bA_Clipboard\s*:=|\bClip[A-Z]\w*\s*\(")),
    ("window commands", re.compile(r"\bWin(?:Activate|Close|Kill|Minimize\w*|Maximize|Restore|"
                                   r"Move|Hide|Show|Redraw|Set\w+)\b|\bProcessClose\b")),
    ("PostMessage/SendMessage", re.compile(r"\b(?:PostMessage|SendMessage)\b")),
    ("its own COM/DllCall", re.compile(r"\b(?:ComObject\w*|ComCall|DllCall)\b")),
)
# The steps of a workflow that really act under a dry run.
_DRY_REAL_STEPS = (("run", "run steps start their programs"),
                   ("capture", "capture steps run their commands"),
                   ("close", "close steps close their windows"),
                   ("move", "move steps move their windows"),
                   ("module", "a module step's body still does its own Run, file and window "
                              "work"))


def _dry_not_covered(script: Path, is_workflow: bool) -> str:
    """The dry-run warning for THIS script: what it does that a dry run
    doesn't stop, when its source can tell — "" when it shows none of it
    and includes nothing but lib\\_Common.ahk — or the short general
    warning when it can't tell (unreadable, or other #Included code)."""
    if is_workflow:
        try:
            steps = read_workflow(script.stem)["steps"]
        except Exception:      # noqa: BLE001 — no steps to read: say it all
            return _DRY_NOT_COVERED
        types = {_ahk_caseless(s.get("type", "")) for s in steps}
        bits = []
        if types & {"waitfile", "renamefile", "movefile"}:
            bits.append(_DRY_WORKFLOW_NOTE)
        real = [txt for t, txt in _DRY_REAL_STEPS if t in types]
        if any(_ahk_caseless(s.get("type", "")) == "focus" and str(s.get("b", "")).strip()
               for s in steps):
            real.append("a focus step launches its program when the window is missing")
        if real:
            bits.append("Really done even in a dry run: " + "; ".join(real) + ".")
        return " ".join(bits)
    try:
        src = script.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return _DRY_NOT_COVERED
    code = re.sub(r"(?m)(^|\s);.*$", r"\1", src)
    found = [label for label, rx in _DRY_EFFECTS if rx.search(code)]
    other_inc = [ln for ln in re.findall(r"(?im)^\s*#Include\b(.*)$", code)
                 if not re.search(r"(?i)\\_Common\.ahk\W*$", ln.strip())]
    if not found:
        return _DRY_NOT_COVERED if other_inc else ""
    return (f"Not covered, and this script does it: {', '.join(found)} — that really happens"
            f"{' (and whatever its #Included code does)' if other_inc else ''}.")

# A workflow's module step runs a body under the same shim and test log; an
# uncaught error THERE is the body's, not the run's (TestShim's record names
# its script), and its text — like everything a workflow's run shows — may
# hold a filled-in value: only its type and line come back.
_WITHHELD_ERROR = ("(withheld — in a workflow run an error's text can carry filled-in "
                   "values; `run` says which step failed)")

# Dry runs (2026-10-12): lib\DryRunShim.ahk writes one {"kind":"input",...}
# record per keystroke / click / control write / UIA action it intercepted.
ACTION_CAP_RECORDS = 200          # dry-run actions returned per run
TEST_LOG_CAP_RECORDS = 5000         # test-log records parsed per run (dialogs + actions)
# A workflow's typed text, control text and clipboard are its filled-in
# values — withheld exactly like its popups. Only these fields survive, and
# keys/text become their lengths: a whitelist, so a field added to the shim
# later stays withheld until someone decides otherwise.
# "step": a file step's dry-run record ({"fn": "waitfile"|"renamefile"|
# "movefile", "step": N}) carries only its step number — never a path.
_WORKFLOW_ACTION_FIELDS = ("fn", "button", "count", "x", "y", "x2", "y2", "coordmode",
                           "relative", "updown", "process", "type", "index", "setting",
                           "clipboard_len", "step")
_WITHHELD_ACTIONS = ("Typed text is withheld (it holds filled-in values): *_len are lengths.")


def _dry_action(rec: dict, is_workflow: bool) -> dict:
    """One dry-run record as an `actions` entry: fn first, no `kind`, text
    capped — or, for a workflow, only the whitelisted fields, with keys and
    text as their lengths."""
    out: dict = {"fn": str(rec.get("fn", ""))}
    for k, v in rec.items():
        if k in ("kind", "fn"):
            continue
        if is_workflow:
            if k in ("keys", "text"):
                out[f"{k}_len"] = len(str(v))
                continue
            if k not in _WORKFLOW_ACTION_FIELDS:
                continue
        out[k] = v if isinstance(v, (int, float)) else str(v)[:DIALOG_TEXT_CAP]
    return out


def _test_run(macro: Path, argv: list[str], wait_seconds, is_workflow: bool,
              launched: str, tokens: tuple = (), dry_run: bool = False,
              background: bool = False, base: str = "", since: str = "") -> dict:
    """run_automation(test=True): the macro under lib\\TestShim.ahk, bounded
    and killed on timeout (see the section comment). dry_run=True loads
    lib\\DryRunShim.ahk instead — it #Includes TestShim itself, because
    AutoHotkey takes only ONE /include switch (measured 2026-10-12: two exit
    2 with no output and run nothing)."""
    shims = [REPO_ROOT / "lib" / "TestShim.ahk"]
    if dry_run:
        shims.append(REPO_ROOT / "lib" / "DryRunShim.ahk")
    for shim in shims:
        if not shim.is_file():
            raise VoiceKitError(f"{'Dry-run' if dry_run else 'Test'} mode needs {shim}, which is "
                                f"missing — reinstall VoiceKit (Install-VoiceKit.cmd) to restore it.")
    shim = shims[-1]
    asked = _as_int(wait_seconds, 0)
    if background:
        return _test_run_background(macro, argv, asked, is_workflow, launched, tokens, dry_run,
                                    shim, base or macro.stem, since)
    if asked > 0:
        wait, capped = _cap_wait(asked, "wait_seconds", 0, "test a shorter piece, or run it "
                                 "without test=True (fire-and-forget) and poll")
    else:
        wait, capped = max_wait_s(), ""      # 0 = up to the cap: a test run always reports
    folder = _new_run_dir()
    log_p, res_p = folder / "test-log.txt", folder / "result.txt"
    env = _run_env(VOICEKIT_TEST="1", VOICEKIT_TEST_LOG=str(log_p),
                   VOICEKIT_RESULT_FILE=str(res_p), VOICEKIT_RUN_SCRIPT=_run_script(macro))
    cmd = [AHK_EXE, "/ErrorStdOut=UTF-8", "/include", str(shim), str(macro), *argv]
    try:
        r = _run_bounded(cmd, wait, cwd=str(macro.parent), env=env,
                         out_path=folder / "stdout.txt", err_path=folder / "stderr.txt",
                         label=f"run_automation test: {macro.name}", leftovers="keep",
                         tokens=tokens)
    except OSError as e:
        shutil.rmtree(folder, ignore_errors=True)
        raise VoiceKitError(f"Couldn't start AutoHotkey for the test run: {e}") from None
    try:
        return _test_report(folder, r, macro, is_workflow, dry_run, launched, wait, capped)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _test_report(folder: Path, r: dict, macro: Path, is_workflow: bool, dry_run: bool,
                 launched: str, wait: int, capped: str, bg: bool = False,
                 ended_by: str = "") -> dict:
    """A test or dry run's reply from its folder (result / stdout / stderr /
    test-log) and _run_bounded's answer `r` — the same for a foreground run
    and a background one read later (bg: its lifetime, not a call, ended it;
    ended_by: what ended it instead, e.g. stop_job)."""
    log_p = folder / "test-log.txt"
    # Only what tells the caller something: no echo of test=True, no false
    # timed_out or empty killed / result / dialogs / actions, and no `file`
    # for a workflow (its macro is the generated stub, never edited by hand —
    # the steps are the source: read_workflow / create_workflow).
    res: dict = {"launched": launched,
                 **({} if is_workflow else {"file": str(macro)}),
                 **({"dry_run": True} if dry_run else {}),
                 "finished": r["exit_code"] is not None, "exit_code": r["exit_code"],
                 "duration_s": r["duration_s"]}
    if r["timed_out"]:
        res["timed_out"] = True
    if r["killed"]:
        res["killed"] = r["killed"]
    if capped:
        res["wait_capped"] = capped
    if r["left_running"]:
        res["left_running"] = r["left_running"]
    if r["possibly_left_running"]:
        res["possibly_left_running"] = r["possibly_left_running"]
    if r["cancelled"]:
        res["cancelled"] = True
    warnings = _attach_run_outputs(res, folder)
    # stderr is a load error only when it IS one: AutoHotkey exits 2 and
    # writes '<file> (<line>) : ==> ...' (measured). A macro's own
    # FileAppend(x, "**") goes to the same file after a clean load — that is
    # `stderr`, and the run is judged on its exit code and errors as usual.
    load_errors = ""
    stderr_text = res.get("stderr", "").strip()
    if stderr_text and r["exit_code"] == 2 and _LOAD_ERR_RE.match(stderr_text):
        load_errors = res.pop("stderr").strip()
        res["load_errors"] = _explain_ahk_error(load_errors, script=macro)
    if warnings:
        res["warnings"] = warnings
    # EVERY line is read, not the first TEST_LOG_CAP_RECORDS: the uncaught
    # error's record is written LAST (TestShim, just before it ends the
    # process), so a long dry run (thousands of Send records) would lose it,
    # and the action count would be understated. Past the caps a line is
    # only counted — parsed only when it could be that error record.
    try:
        log_text = log_p.read_bytes().decode("utf-8-sig", "replace")
    except OSError:
        log_text = ""
    dialogs, uncaught, actions, module_errors = [], None, [], []
    n_dialogs = n_actions = parsed = 0
    for line in log_text.split("\n"):
        line = line.strip()
        if not line:
            continue
        if parsed >= TEST_LOG_CAP_RECORDS or (
                len(actions) >= ACTION_CAP_RECORDS and '"kind":"input"' in line):
            if '"kind":"input"' in line:
                n_actions += 1
                continue
            if '"kind":"error"' not in line:
                n_dialogs += 1
                continue
        parsed += 1
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kind = str(rec.get("kind", ""))
        if kind == "input":
            n_actions += 1
            if len(actions) < ACTION_CAP_RECORDS:
                actions.append(_dry_action(rec, is_workflow))
            continue
        if kind == "error":
            err = {k: rec[k] for k in ("type", "message", "extra", "file", "line", "what",
                                       "stack") if rec.get(k) not in (None, "")}
            if "line" in err:
                err["line"] = _as_int(err["line"])
            if is_workflow:
                for k in ("message", "extra", "stack"):
                    if k in err:
                        err[k] = _WITHHELD_ERROR
            script = str(rec.get("script", ""))
            if script and not _same_path(script, macro):
                # A module step's body (it shares the log): its error failed
                # that step, not the run's own script.
                err["script"] = Path(script).name
                module_errors.append(err)
            else:
                if "file" in err and _same_path(str(err["file"]), macro):
                    del err["file"]           # the run's own script: `file` says it once
                uncaught = err
            continue
        n_dialogs += 1
        if len(dialogs) >= DIALOG_CAP_RECORDS:
            continue
        d = {"kind": kind, "title": str(rec.get("title", "")),
             "text": str(rec.get("text", ""))[:DIALOG_TEXT_CAP]}
        for k in ("options", "returned", "default"):
            if str(rec.get(k, "")):
                d[k] = str(rec[k])
        if is_workflow:
            # The engine's failure popup can hold a filled-in {{value}} or a
            # capture's stderr tail — LOCAL-only text by the engine's own
            # rule (WfRunFail's `detail`); the run record says what failed.
            # Its options (icon, always-on-top flag) tell the caller nothing.
            d["text"] = _WITHHELD_TEXT
            d.pop("default", None)
            d.pop("options", None)
        dialogs.append(d)
    if dialogs:
        res["dialogs"] = dialogs
    if n_dialogs > len(dialogs):
        res["dialogs_truncated"] = f"{n_dialogs} records in all — the first {len(dialogs)} are shown."
    if dry_run:
        if actions:
            res["actions"] = actions
        if n_actions > len(actions):
            res["actions_truncated"] = (f"{n_actions} actions in all — the first "
                                        f"{len(actions)} are shown.")
        if is_workflow and actions:
            res["actions_withheld"] = _WITHHELD_ACTIONS
    if uncaught:
        res["uncaught_error"] = uncaught
    if module_errors:
        res["module_errors"] = module_errors[:DIALOG_CAP_RECORDS]
    res["ok"] = (r["exit_code"] == 0 and not uncaught and not load_errors
                 and not r["timed_out"] and not r["cancelled"] and not ended_by)
    st = _status_line(folder / "status.txt")
    if st:
        res["status"] = st                       # its last VkStatus line
    notes = []
    if ended_by:
        notes.append(ended_by)
    elif r["cancelled"]:
        notes.append("The request was cancelled, so the run and everything it started were ended.")
    elif r["timed_out"]:
        notes.append(f"Killed after {wait} s with everything it had started (killed lists them) "
                     f"— a {'background test run never outlives its lifetime' if bg else 'test run never outlives its call'}. "
                     f"A window test mode can't hide (a Gui) or a long wait is the usual cause.")
        if r["possibly_left_running"]:
            notes.append(COM_STRAY_NOTE)
    elif load_errors:
        notes.append("It didn't load — load_errors says why (nothing ran).")
    elif uncaught:
        at = f" at line {uncaught['line']}" if uncaught.get("line") else ""
        notes.append(f"An uncaught error ended it (uncaught_error: "
                     f"{uncaught.get('message', '')}{at}); no error dialog was shown.")
    elif is_workflow:
        pass        # a stub exits 0 whatever its steps did: the run record says how it went
    elif r["exit_code"]:
        notes.append(f"Exited with code {r['exit_code']}.")
    else:
        notes.append("Finished cleanly.")
    if module_errors:
        notes.append(f"A module step's body hit an uncaught error ({len(module_errors)}; "
                     f"module_errors gives its script, type and line) — that step failed, "
                     f"and `run` says which.")
    if dialogs and not is_workflow:
        # (A workflow's dialog is the engine's failure popup: `run` says it.)
        notes.append(f"{len(dialogs)} dialog(s) suppressed (`dialogs`: what each returned).")
    if dry_run:
        # One short sentence; the full list of what a dry run doesn't stop
        # is in read_reference('testing'). Only the warnings that apply to
        # THIS script are added when its source can tell (_dry_not_covered).
        notes.append(" ".join(s for s in (
            (f"Dry run: {n_actions} keyboard/mouse/control/UIA action(s) logged in `actions`, "
             f"none sent." if n_actions else
             "Dry run: it made no keyboard/mouse/control/UIA action at all."),
            _dry_not_covered(macro, is_workflow)) if s))
    if r["left_running"]:
        notes.append(f"It left {len(r['left_running'])} process(es) running (left_running) — "
                     f"something it Run() on purpose, which test mode doesn't stop.")
    if notes:
        res["note"] = " ".join(notes)
    return res


BACKGROUND_TEST_LIFETIME_S = 600     # a background test run's lifetime when wait_seconds is 0


def _test_run_background(macro: Path, argv: list[str], asked: int, is_workflow: bool,
                         launched: str, tokens: tuple, dry_run: bool, shim: Path, base: str,
                         since: str) -> dict:
    """run_automation(test/dry_run, background=True): the same quiet run as
    a background JOB (a _ProcTree: caller-supplied code stays in a job
    object), ended at its lifetime — wait_seconds, or 600 s for 0. read_job
    returns the report _test_report makes once it has ended."""
    lifetime = min(asked if asked > 0 else BACKGROUND_TEST_LIFETIME_S, JOB_MAX_LIFETIME_S)
    mode = "dry_run" if dry_run else "test"
    jid, d = _new_job_dir("test_run")
    env = _run_env(VOICEKIT_TEST="1", VOICEKIT_TEST_LOG=str(d / "test-log.txt"),
                   VOICEKIT_RESULT_FILE=str(d / "result.txt"),
                   VOICEKIT_RUN_SCRIPT=_run_script(macro))
    try:
        job = _start_job(AHK_EXE, ["/ErrorStdOut=UTF-8", "/include", str(shim), str(macro), *argv],
                         str(macro.parent), env, None, lifetime, tokens,
                         meta_extra={"kind": "test_run", "name": launched, "mode": mode,
                                     "macro": str(macro), "is_workflow": bool(is_workflow),
                                     "dry_run": bool(dry_run), "base": base, "since": since},
                         job=(jid, d))
    except OSError as e:
        raise VoiceKitError(f"Couldn't start AutoHotkey for the test run: {e}") from None
    log(f"mcp run | {launched} | {mode} background | {jid}")
    what = "dialogs, result, uncaught_error" + (", actions" if dry_run else "")
    return {"launched": launched, **({"dry_run": True} if dry_run else {}), "job_id": jid,
            "pid": job["pid"], "started": job["started"], "lifetime_s": lifetime,
            "note": (f"A quiet {'dry' if dry_run else 'test'} run in the background: "
                     f"read_job('{jid}') returns its report ({what}) once it has ended; "
                     f"stop_job('{jid}') ends it. Killed after {lifetime} s at the latest. "
                     + _AWAKE_NOTE)}


def _background_test_report(d: Path, meta: dict, ex: dict) -> dict:
    """_finished_report's maker for a background test run."""
    state = ex.get("state", "")
    t0, t1 = meta.get("started_epoch"), ex.get("ended_epoch")
    r = {"exit_code": ex.get("exit_code"), "timed_out": state == "killed", "cancelled": False,
         "killed": ex.get("killed") or [], "left_running": [], "possibly_left_running": [],
         "duration_s": round(t1 - t0, 2) if isinstance(t0, (int, float)) and
         isinstance(t1, (int, float)) else None}
    is_wf = bool(meta.get("is_workflow"))
    res = _test_report(d, r, Path(str(meta.get("macro", ""))), is_wf, bool(meta.get("dry_run")),
                       str(meta.get("name", "")), _as_int(meta.get("lifetime_s")), "", bg=True,
                       ended_by="Stopped by stop_job." if state == "stopped" else "")
    if is_wf and meta.get("base"):
        res = _workflow_test_outcome(res, str(meta["base"]), str(meta.get("since", "")))
    res.pop("launched", None)               # the record's `name` says it
    res.pop("finished", None)               # its `state` says it
    if res.get("duration_s") is None:
        res.pop("duration_s", None)
    return res


def _workflow_test_outcome(r: dict, base: str, since: str) -> dict:
    """A workflow's test or dry run: the engine's own record says how it
    went (_attach_outcome), and the test run's note keeps only what the
    record can't say."""
    test_note = r.get("note", "")
    r = _attach_outcome(r, base, since)
    if (r.get("uncaught_error") or r.get("load_errors") or r.get("timed_out")
            or r.get("cancelled")):
        # The run never finished on its own: what test mode saw is the
        # answer ("nothing recorded yet" would invite a wait for a run that
        # was killed).
        r["ok"] = False
        r["note"] = test_note
    elif r.get("run") and test_note:
        # `run` says how it went; the test run's own note adds only what
        # `run` can't (the dry-run sentence, module errors).
        r["note"] = test_note
    elif not r.get("run"):
        r["note"] = (test_note + f" No run record was written; read_log('runs', "
                     f"filter='{base}') shows its steps.").strip()
    return r


# ---------------------------------------------------------------------------
# Test / dry runs of an isolated hotkey module (2026-10-12)
#
# From a session that shipped a paste sequence untested end to end: a body
# could only be run by pressing its key — for real, into a live client
# return. run_automation(test=True / dry_run=True) now takes a module's name
# and runs its BODY directly under the shims, in the body's folder, with the
# same result / dialog / actions channels as a macro. Only an isolated
# module: an isolate=False one is code inside VoiceKit.ahk, with no script of
# its own to run.
# ---------------------------------------------------------------------------
def _run_module_target(name: str, base: str) -> str:
    """The module base run_automation should run for `name`, or "" when it
    names no hotkey module. Resolved like read_hotkey_module (the module's
    own name) and resolve_bridge (its voice phrase) — but never a bare key
    letter, which would let a typo run some module, nor a companion hotkey
    (that one's name is its automation's, a macro found earlier)."""
    if base.lower() not in RESERVED_MODULE_BASES and _module_file(base).exists():
        return base
    if len(name.strip()) <= 1:
        return ""
    try:
        hit = resolve_bridge(name)
    except VoiceKitError:
        return ""
    m = re.match(r"(?i)^hotkeys\\([^\\]+)\.ahk$", hit["module"])
    if not m or _companion_parent(hit["module"]):
        return ""
    found = m.group(1)
    if found.lower() in RESERVED_MODULE_BASES or not _module_file(found).exists():
        return ""
    return found


def _body_mutex_held(base: str) -> bool:
    """Whether a run of the body holds BodySingleInstance's mutex
    (lib\\_Common.ahk: "Local\\VoiceKitBody_" + the base with every
    character outside [A-Za-z0-9_-] removed — AutoHotkey's \\w is ASCII)."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenMutexW.restype = wintypes.HANDLE
    k.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    name = "Local\\VoiceKitBody_" + re.sub(r"[^\w\-]", "", base, flags=re.ASCII)
    h = k.OpenMutexW(_SYNCHRONIZE, False, name)
    if not h:
        # ERROR_ACCESS_DENIED: it exists, held by a process we may not open
        # (an elevated body) — that is still "running".
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
    k.CloseHandle(h)
    return True


def _run_module_test(base: str, argv: list[str], wait_seconds, test: bool, dry_run: bool,
                     tokens: tuple, background: bool = False) -> dict:
    """run_automation(<module name>, test=True | dry_run=True): the isolated
    module's body under the shims (see the section comment)."""
    disp = space_out(base)
    if not test:
        raise VoiceKitError(
            f"'{disp}' is a hotkey module, not a spoken automation — press_hotkey('{disp}') "
            f"triggers it for real. To try its body without the user's desktop seeing "
            f"dialogs, pass test=True; to also log its keystrokes and clicks instead of "
            f"sending them, dry_run=True.")
    body = REPO_ROOT / _body_rel(base)
    if not body.exists():
        raise VoiceKitError(
            f"'{disp}' runs inside the resident VoiceKit (isolate=False), so there is no "
            f"script of its own to test-run — only an isolated module's body "
            f"(hotkeys\\bodies\\<Base>.body.ahk) can be. press_hotkey triggers it for real; "
            f"recreating it with isolate=True (create_hotkey_module, same name — the key and "
            f"its Voice Access pairing are kept) makes it testable.")
    # The body's own guards would end the test instance at once and read as a
    # clean pass: BodySingleInstance exits 0 when the mutex is taken, and
    # #SingleInstance Ignore leaves quietly (Force would kill the user's run).
    held = _body_mutex_held(base)
    bodies = [] if held else _body_processes()
    if _scan_failed(bodies):
        raise VoiceKitError(
            f"Couldn't check whether '{disp}' is running (the process check didn't answer), so "
            f"it wasn't test-run — a test of a running body would exit at once and look like a "
            f"pass. Try again in a moment.")
    if held or any(p["base"].lower() == base.lower() for p in bodies):
        raise VoiceKitError(
            f"'{disp}' is running right now (list_running shows it). A test run of the same "
            f"body would exit at once on its single-instance guard and look like a pass. "
            f"Wait for it to finish, or stop_module('{disp}') first.")
    argv = [expand_user_paths(a) for a in argv]
    _refuse_untestable(body, base, False)
    # A draft, while there is one, is what a test or dry run tries (C1): the
    # code no press runs yet. Its BodySingleInstance(<Base>) is the body's
    # mutex, so the running-body refusal above covers it too.
    draft = _draft_file(base)
    script = draft if draft.exists() else body
    since = datetime.now().strftime("%Y%m%d%H%M%S")
    r = _test_run(script, argv, wait_seconds, False, disp, tokens=tokens, dry_run=dry_run,
                  background=background, base=base, since=since)
    if not background:
        _record_test_run(disp, base, "dry_run" if dry_run else "test", False, since, r, tokens)
    if script is draft:
        r["draft"] = True
    r["module"] = True
    key = _module_bridge_key(base)
    if key:
        r["hotkey"] = f"Ctrl+Alt+Shift+{key}"
    if argv:
        r["args"] = argv
    return r


# ---------------------------------------------------------------------------
# What a run actually did
#
# The exit code used to be the only signal, and lib\LoopRunner.ahk exited 0
# unconditionally — so every batch reported "Finished cleanly", including the
# ones that died at step 7 and collected nothing. The engine now records each
# run (logs\workflow-runs.ini, plus a step-by-step logs\workflow-runs.log) and
# these read it back.
# ---------------------------------------------------------------------------
_RUN_OUTCOMES = {
    "ok":        "Every step ran.",
    "failed":    "A step failed and the run stopped there.",
    "stopped":   "Stopped early — the Stop Looping button, Ctrl+Alt+Shift+X, or a cancelled dialog.",
    "cancelled": "Cancelled before any step ran.",
    "error":     "It never got as far as running.",
    "running":   "Still running.",
}

# lib\Workflow.ahk WfSelectionHandOver's record reason, word for word.
_HANDED_OVER_REASON = ("Several files are selected - handed over to the loop, which asks first "
                       "and then runs it once for each file.")
_HANDED_OVER_NOTE = ("Handed over to the loop: 'cancelled' here means the selected files went to "
                     "the loop, not that the user said no. The loop asks on the user's screen "
                     "first, and its own record follows.")

# lib\LoopRunner.ahk's exit codes — the fallback when no record was written.
_LOOP_EXIT = {
    0: ("ok", "Every planned pass finished."),
    1: ("failed", "A step failed and the run stopped there."),
    2: ("stopped", "Stopped early — the Stop Looping button, Ctrl+Alt+Shift+X, or a cancelled dialog."),
    3: ("error", "It never got as far as running."),
}


def _as_int(v, default: int = 0) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def read_run_record(base: str) -> dict:
    """A workflow's last recorded run, from logs\\workflow-runs.ini (written by
    lib\\Workflow.ahk — UTF-16LE with a BOM, like everything AutoHotkey's
    IniWrite creates). {} when there is no record for it."""
    if not _runs_ini().exists():
        return {}
    import configparser
    cp = configparser.RawConfigParser()   # Raw: a reason string may hold a '%'
    try:
        cp.read_string(_read_text_any(_runs_ini()))
    except Exception:
        return {}
    for section in cp.sections():
        if section.lower() == base.lower():
            return dict(cp.items(section))
    return {}


TRACE_LINES = 20       # trace lines a run report carries (read_log('runs') has the rest)


def _run_trace(base: str, limit: int = TRACE_LINES) -> list[str]:
    """The part of logs\\workflow-runs.log covering this workflow's last run —
    from its final '---- run started' marker on — shaped for a reply: each
    line starts with its time only (the date and the base were the same 32
    characters on every line), the start marker is left out (steps_total
    says the count), and so is the closing '---- run failed' line when a
    FAILED line already says why. At most `limit` lines: the first failure
    and the last steps, with one line saying how many were left out and
    which read_log call has them all."""
    if not _runs_log().exists():
        return []
    try:
        lines = [l for l in _read_text_any(_runs_log()).splitlines() if f"  {base}  " in l]
    except Exception:
        return []
    start = 0
    for i, line in enumerate(lines):
        if "---- run started" in line:
            start = i
    head = re.compile(r"^\d{4}-\d{2}-\d{2} (\d{2}:\d{2}:\d{2})  " + re.escape(base) + "  ")
    shaped: list[str] = []
    for line in lines[start:]:
        m = head.match(line)
        body = line[m.end():] if m else line
        if body.startswith("---- run started"):
            continue
        if body.startswith("---- run failed") and any("FAILED at step" in s for s in shaped):
            continue
        shaped.append(f"{m.group(1)}  {body}" if m else body)
    limit = max(3, limit)
    if len(shaped) <= limit:
        return shaped
    tail = shaped[-(limit - 2):]
    first_fail = next((s for s in shaped[:-(limit - 2)] if "FAILED at step" in s), None)
    keep = [first_fail] if first_fail else []
    cut = len(shaped) - len(tail) - len(keep)
    return keep + [f"... {cut} line(s) left out; read_log('runs', filter='{base}') has all "
                   f"of them"] + tail


def _run_report(base: str, since: str = "") -> dict:
    """The last run of `base`, as a reportable block.

    `since` is an AutoHotkey YYYYMMDDHH24MISS stamp taken just before launching:
    a record older than that belongs to an EARLIER run, and reporting a stale
    outcome as this run's would be worse than reporting none at all."""
    rec = read_run_record(base)
    if not rec:
        return {}
    if since and rec.get("started", "") < since:
        return {}
    outcome = rec.get("outcome", "")
    # ok rides once, at the top of the reply (_attach_outcome); the log's
    # path is no use to a caller — read_log('runs', filter=base) reads it.
    out = {
        "outcome": outcome,
        "what_happened": _RUN_OUTCOMES.get(outcome, outcome),
        "steps_total": _as_int(rec.get("steps_total")),
        "started": rec.get("loop_started_text") or rec.get("started_text", ""),
    }
    if _as_int(rec.get("failed_step")):
        out["failed_step"] = _as_int(rec.get("failed_step"))
        out["step"] = rec.get("step", "")
    if rec.get("reason"):
        out["reason"] = rec["reason"]
        # A plain run with several files selected hands them to the loop and
        # records itself as cancelled (lib\Workflow.ahk WfSelectionHandOver,
        # fixed words): that is not the user saying no.
        if outcome == "cancelled" and rec["reason"] == _HANDED_OVER_REASON:
            out["what_happened"] = _HANDED_OVER_NOTE
    if _as_int(rec.get("passes_total")) or _as_int(rec.get("passes_done")):
        out["passes_done"] = _as_int(rec.get("passes_done"))
        out["passes_total"] = _as_int(rec.get("passes_total"))
    if outcome != "ok":
        trace = _run_trace(base)
        if trace:
            out["trace"] = trace
    return out


def _run_note(run: dict) -> str:
    """One sentence saying how a run went, for the tool response's note."""
    bits = [run["what_happened"]]
    if run.get("failed_step"):
        bits.append(f"Step {run['failed_step']} of {run['steps_total']}: "
                    f"{run.get('step', '')} — {run.get('reason', '')}")
    elif run.get("reason"):
        bits.append(run["reason"])
    if "passes_total" in run:
        bits.append(f"{run['passes_done']} of {run['passes_total']} pass(es) completed.")
    return " ".join(b for b in bits if b)


def _attach_outcome(r: dict, base: str, since: str, exit_codes: bool = False) -> dict:
    """Replace exit-code guesswork with what the run recorded about itself.
    `exit_codes` says the launched process reports one meaningfully (only
    lib\\LoopRunner.ahk does — a generated workflow stub always exits 0)."""
    run = _run_report(base, since)
    if run and run.get("outcome") != "running":
        # `run` says what happened, once (what_happened, the failing step and
        # its reason). The launch's own note goes: for a workflow stub it was
        # "Finished cleanly." even when a step failed (a stub exits 0).
        r["run"] = run
        r["ok"] = run["outcome"] == "ok"
        r.pop("note", None)
        return r
    if exit_codes and r.get("finished") and isinstance(r.get("exit_code"), int):
        outcome, note = _LOOP_EXIT.get(r["exit_code"], ("error", f"Exited with code {r['exit_code']}."))
        r["ok"] = outcome == "ok"
        r["outcome"] = outcome
        r["note"] = (f"{note} (No run record was written; read_log('runs', filter='{base}') "
                     f"shows its steps.)")
    elif not r.get("finished"):
        r["note"] = (r.get("note", "") + f" Nothing recorded yet: read_workflow_sheet("
                     f"'{space_out(base)}') shows last_run once it ends.").strip()
    return r


def _workflow_labels(base: str, step_type: str) -> list[str]:
    """Unique labels of a workflow's ask or collect steps, in step order
    (mirrors lib\\Workflow.ahk WfAskLabels / WfCollectLabels, including the
    blank-label fallbacks)."""
    steps = read_workflow(base)["steps"]
    if step_type == "ask":
        return _input_labels(steps)
    labels: list[str] = []
    seen: set[str] = set()
    for s in steps:
        if _ahk_caseless(s["type"]) != step_type:      # WfCollectLabels' `!=` folds A-Z
            continue
        lab = _ahk_trim(s["a"]) or ("Input" if step_type == "ask" else "Collected")
        if _ahk_caseless(lab) not in seen:              # a caseless Map: A-Z only
            seen.add(_ahk_caseless(lab))
            labels.append(lab)
    return labels


# A SECRET input (a password): lib\Workflow.ahk WfIsSecretInput, the one
# rule — a label containing "password", "passcode" or "passphrase", or the
# word "PIN", case ignored. The engine's regex is PCRE as AutoHotkey builds
# it: `\b` is ASCII-only and caseless matching folds A-Z only (measured: the
# long s, the Kelvin sign, a dotless or dotted I and full-width letters never
# match, and "épin" counts as the word PIN because "é" isn't a word
# character there). re.ASCII gives Python exactly those answers;
# test_secret_input_rule_matches_the_engine pins the two together.
# A secret input is asked on the user's screen, masked, every run (a loop:
# once, before the first pass) — so nothing here ever takes, reads back or
# saves its value.
_SECRET_INPUT_RE = re.compile(r"password|passcode|passphrase|\bpin\b", re.I | re.A)
SECRET_SHOWN = "(hidden)"       # what stands in for a stored secret (the engine's word)


def is_secret_input(label: str) -> bool:
    """lib\\Workflow.ahk WfIsSecretInput: is this input a password?"""
    return bool(_SECRET_INPUT_RE.search(str(label)))


def _input_labels(steps: list[dict]) -> list[str]:
    """A workflow's INPUTS in order (mirrors lib\\Workflow.ahk WfAskLabels):
    every unique ask label in step order, then every {{Name}} that no step
    defines (_DEFINING_TYPES) and no built-in covers, in step order, fields
    a, b, c within a step (WfValueInputNames) — in every substituted field
    except the ones _INPUT_EXCEPT lists, and not {{file_name}} in a
    renamefile's new name. Each is asked up front on a single run and is a
    column of a batch / the inputs sheet. Steps are read_workflow dicts."""
    labels: list[str] = []
    seen: set[str] = set()
    for s in steps:
        # `!=` in WfAskLabels folds A-Z: a hand-edited "ASK" line is an ask.
        # (WfVarNames' switch is case-sensitive, so _defined_names is not.)
        if _ahk_caseless(s["type"]) == "ask":
            lab = _ahk_trim(s.get("a", "")) or "Input"
            if _ahk_caseless(lab) not in seen:
                seen.add(_ahk_caseless(lab))
                labels.append(lab)
    defined = {_ahk_caseless(n) for n in _defined_names(steps)}
    for s in steps:
        t = s["type"]
        for f in _input_fields(t):
            for m in _VAR_RE.finditer(s.get(f, "")):
                nm = m.group(1)
                k = _ahk_caseless(nm)
                # "{{ }}" names nothing: it stays literal (the engine's ^\s+$).
                if k in defined or k in seen or _is_builtin_value_name(nm) or \
                        _step_provides(t, f, nm) or re.fullmatch(_WS + "+", nm, re.A):
                    continue
                seen.add(k)
                labels.append(nm)
    return labels


# ---------------------------------------------------------------------------
# Batch rows from a CSV or Excel range (roadmap WP7)
#
# Everything happens HERE, in Python: any source (a CSV in any of the
# encodings Excel saves, or a range of an .xlsx tab) is normalized into the
# same logs\mcp-batch-<stamp>-<pid>.csv that lib\LoopRunner.ahk already reads
# through WfLoopCsvRows — so the AHK side, its CSV dialect and every on-disk
# format stay byte-for-byte unchanged (no lockstep). Python also does ALL the
# row skipping, and writes a metadata column holding each row's source row
# number: a record with a non-blank cell is never dropped by WfLoopCsvRows, so
# pass N is always the Nth row written, and that row names where it came from.
#
# Cell VALUES are client data (invoice amounts, names): nothing here puts one in
# a response or an error, except the dry_run preview the caller asks for.
# ---------------------------------------------------------------------------
BATCH_CSV_EXTS = (".csv", ".tsv", ".txt")
BATCH_XLSX_EXTS = (".xlsx", ".xlsm")
# The extra column every source-mode batch file carries (WfLoopCsvRows ignores
# columns that aren't ask labels). A label with this name is refused.
BATCH_META_COLUMN = "VoiceKit source row"
# What Excel shows (and saves into a CSV) for a formula that failed. Typing
# "#N/A" into a submitted form is worse than stopping, so these are refused.
EXCEL_ERRORS = frozenset({
    "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A",
    "#GETTING_DATA", "#SPILL!", "#CALC!", "#FIELD!", "#BLOCKED!", "#CONNECT!",
    "#BUSY!", "#UNKNOWN!",
})
_CELL_RANGE_RE = re.compile(
    r"^\$?([A-Z]{1,3})?\$?(\d+)?(?::\$?([A-Z]{1,3})?\$?(\d+)?)?$", re.IGNORECASE)
_MAX_COL = 16384                       # XFD — Excel's last column


def _col_num(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letter(n: int) -> str:
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _parse_cell_range(text: str | None) -> tuple:
    """(sheet or "", first col, first row, last col or None, last row or None).
    'A2:C40', 'A:C' (every row), 'A2:C' (open-ended: to the last used row),
    optionally prefixed 'Sheet!' / "'Sheet name'!". Empty = the whole used
    area. None for a last col/row means "as far as the data goes"."""
    text = (text or "").strip()
    sheet = ""
    if "!" in text:
        sheet, text = text.rsplit("!", 1)
        sheet = sheet.strip()
        if len(sheet) >= 2 and sheet[0] == sheet[-1] == "'":
            sheet = sheet[1:-1].replace("''", "'")
        text = text.strip()
    if not text:
        return sheet, 1, 1, None, None
    m = _CELL_RANGE_RE.match(text)
    if not m or ":" not in text or not (m.group(1) and m.group(3)):
        raise VoiceKitError(
            f"cell_range '{text}' isn't a range VoiceKit reads. Use two corners with column "
            f"letters: 'A2:C40', 'A2:C' (from row 2 to the last used row) or 'A:C' (every row).")
    c1, c2 = _col_num(m.group(1)), _col_num(m.group(3))
    r1 = int(m.group(2)) if m.group(2) else 1
    r2 = int(m.group(4)) if m.group(4) else None
    if r1 < 1 or (r2 is not None and r2 < 1):
        raise VoiceKitError(f"cell_range '{text}': rows start at 1.")
    if max(c1, c2) > _MAX_COL:
        raise VoiceKitError(f"cell_range '{text}' goes past Excel's last column (XFD).")
    c1, c2 = min(c1, c2), max(c1, c2)          # 'C2:A40' means what it obviously means
    if r2 is not None and r2 < r1:
        r1, r2 = r2, r1
    return sheet, c1, r1, c2, r2


def _range_text(c1: int, r1: int, c2: int, r2: int | None) -> str:
    return f"{_col_letter(c1)}{r1}:{_col_letter(c2)}{'' if r2 is None else r2}"


def _is_excel_error(text: str) -> bool:
    return text.strip().upper() in EXCEL_ERRORS


def _num_text(v: float) -> str:
    """A float as a person would type it: integers without '.0', no exponent,
    and at Excel's own precision (15 significant digits) so float noise
    (1234.4999999999998, 0.30000000000000004) reads as Excel displays it."""
    if v != v or v in (float("inf"), float("-inf")):
        return repr(v)
    if v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    from decimal import Decimal
    s = format(Decimal(f"{v:.15g}"), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _xlsx_cell_text(cell, date_format: str) -> tuple[str, bool]:
    """(text, is_error) for one openpyxl cell (read_only, data_only)."""
    from datetime import date as _date, time as _time, timedelta as _td
    v = getattr(cell, "value", None)
    if v is None:
        return "", False
    if getattr(cell, "data_type", "") == "e" or (isinstance(v, str) and _is_excel_error(v)):
        return str(v).strip(), True
    if isinstance(v, bool):
        return ("TRUE" if v else "FALSE"), False
    if isinstance(v, datetime):
        if date_format:
            return v.strftime(date_format), False
        return v.strftime("%Y-%m-%d" if v.time() == _time(0) else "%Y-%m-%d %H:%M:%S"), False
    if isinstance(v, _date):
        return v.strftime(date_format or "%Y-%m-%d"), False
    if isinstance(v, _time):
        return v.strftime("%H:%M:%S"), False
    if isinstance(v, _td):
        return str(v), False
    if isinstance(v, (int, float)):
        s = str(v) if isinstance(v, int) else _num_text(v)
        # An ID or ZIP formatted "00000" keeps the zeros Excel shows — the one
        # number format that changes WHAT the value is, not how it looks.
        fmt = str(getattr(cell, "number_format", "") or "")
        if re.fullmatch(r"0+", fmt) and re.fullmatch(r"\d+", s):
            s = s.zfill(len(fmt))
        return s, False
    return str(v), False


def _openpyxl():
    try:
        import openpyxl
    except ImportError:
        raise VoiceKitError(
            "Reading an .xlsx needs the openpyxl package, which this MCP server's Python "
            "doesn't have. Install it into mcp\\.venv — pip install openpyxl, i.e. "
            f"\"{REPO_ROOT / 'mcp' / '.venv' / 'Scripts' / 'python.exe'}\" -m pip install "
            "openpyxl (or re-run mcp\\Setup-MCP.bat) — then reconnect the server. A CSV "
            "works without it: in Excel, File > Save As > 'CSV UTF-8'.") from None
    return openpyxl


def _xlsx_grid(path: Path, sheet: str, c1: int, r1: int, c2, r2, date_format: str) -> dict:
    openpyxl = _openpyxl()
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except PermissionError:
        raise VoiceKitError(f"Couldn't read {path.name} — another program has it locked. "
                            f"Close it (or save a copy) and try again.") from None
    except Exception as e:  # noqa: BLE001 — a corrupt/encrypted workbook, a renamed .xls
        raise VoiceKitError(f"Couldn't open {path.name} as an Excel workbook "
                            f"({type(e).__name__}). Only .xlsx / .xlsm are read; save an "
                            f"old .xls as .xlsx first.") from None
    try:
        names = list(wb.sheetnames)
        if sheet:
            hit = next((n for n in names if n.lower() == sheet.strip().lower()), None)
            if hit is None:
                raise VoiceKitError(f"{path.name} has no tab named '{sheet}'. "
                                    f"Its tabs: {', '.join(names)}.")
            ws = wb[hit]
        else:
            ws = wb.active
            if ws is None or not hasattr(ws, "iter_rows"):
                ws = wb[names[0]]
        if not hasattr(ws, "iter_rows"):
            raise VoiceKitError(f"'{ws.title}' in {path.name} is a chart, not a sheet of cells.")
        if r2 is None or c2 is None:
            # Read-only mode trusts the file's recorded <dimension>, and some
            # writers record just "A1" — an open-ended range would then stop
            # at row/column 1. Forget it and read to where the rows really end.
            try:
                ws.reset_dimensions()
            except AttributeError:
                pass
        rows = []
        for i, row in enumerate(ws.iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2)):
            rows.append((r1 + i, [_xlsx_cell_text(c, date_format) for c in row]))
        return {"kind": "xlsx", "sheet": ws.title, "rows": rows}
    finally:
        wb.close()


def _sniff_delimiter(text: str, suffix: str) -> str:
    """Conservative: .tsv, or a tab in the deciding line, is tab-separated;
    else a comma there means comma; semicolons and no comma is European-locale
    Excel's ';'. Quoted parts are ignored."""
    if suffix == ".tsv":
        return "\t"
    # The FIRST LINE THAT HAS ANY of them decides; lines with none are
    # skipped, so a title line ('Invoice detail') above a ';' table can't make it
    # read as one column. No delimiter anywhere = one column (comma).
    for line in text.split("\n", 50)[:50]:
        line = re.sub(r'"[^"]*"', "", line)
        if "\t" in line:
            return "\t"
        if "," in line:
            return ","
        if ";" in line:
            return ";"
    return ","


def _csv_decode(raw: bytes) -> tuple[str, str]:
    """(text, encoding). UTF-16 by BOM (Excel's 'Unicode Text'), UTF-8 with
    or without BOM, else Windows-1252 — what Excel's plain 'CSV (Comma
    delimited)' writes on a US machine."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        # A byte Windows-1252 leaves undefined: not text in either encoding.
        # Refuse rather than type a replacement character into a return.
        raise VoiceKitError("That file isn't UTF-8 or Windows-1252 text. In Excel: File > "
                            "Save As > 'CSV UTF-8 (Comma delimited)', then try again.") from None


def _csv_grid(path: Path, c1: int, r1: int, c2, r2) -> dict:
    try:
        raw = path.read_bytes()
    except PermissionError:
        raise VoiceKitError(f"Couldn't read {path.name} — another program has it locked. "
                            f"Close it and try again.") from None
    text, enc = _csv_decode(raw)
    delim = _sniff_delimiter(text, path.suffix.lower())
    recs = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    rows = []
    for n, rec in enumerate(recs, start=1):     # row N = CSV record N (a quoted
        if n < r1 or (r2 is not None and n > r2):   # newline doesn't start one)
            continue
        cells = rec[c1 - 1:] if c2 is None else rec[c1 - 1:c2]
        if c2 is not None:
            cells = cells + [""] * (c2 - c1 + 1 - len(cells))
        rows.append((n, [(c, _is_excel_error(c)) for c in cells]))
    # A closed range reaching past the file's end stops where the file does —
    # as an xlsx range does (openpyxl yields no rows past the data), so both
    # report the same skips and the same next_cell_range, and 'A2:C1048576'
    # doesn't build a million phantom blank rows.
    return {"kind": "csv", "encoding": enc,
            "delimiter": {"\t": "tab", ",": "comma", ";": "semicolon"}[delim], "rows": rows}


def _read_batch_source(path: Path, sheet: str, cell_range: str, date_format: str) -> dict:
    """The source's cells inside the range: {'rows': [(row number, [(text,
    is_error), ...]), ...], 'c1', 'c2', 'r1', 'r2' (None = open-ended), plus
    kind/sheet/encoding/delimiter}. Every row is the same width. An open end
    is trimmed to the last row / column holding something."""
    rsheet, c1, r1, c2, r2 = _parse_cell_range(cell_range)
    if rsheet and sheet and rsheet.lower() != sheet.lower():
        raise VoiceKitError(f"sheet='{sheet}' and cell_range names '{rsheet}' — pick one.")
    sheet = sheet or rsheet
    ext = path.suffix.lower()
    if ext in BATCH_XLSX_EXTS:
        g = _xlsx_grid(path, sheet, c1, r1, c2, r2, date_format)
    else:
        if sheet:
            raise VoiceKitError(f"sheet= is for an Excel workbook; {path.name} is a text file "
                                f"with one table.")
        g = _csv_grid(path, c1, r1, c2, r2)

    def filled(cells) -> bool:
        return any(t.strip() or err for t, err in cells)
    rows = g["rows"]
    if r2 is None:
        while rows and not filled(rows[-1][1]):
            rows.pop()
    if c2 is None:
        width = 0
        for _, cells in rows:
            for j in range(len(cells) - 1, -1, -1):
                if cells[j][0].strip() or cells[j][1]:
                    width = max(width, j + 1)
                    break
        width = max(width, 1)
        c2 = c1 + width - 1
    width = c2 - c1 + 1
    g["rows"] = [(n, (cells + [("", False)] * width)[:width]) for n, cells in rows]
    g.update(c1=c1, c2=c2, r1=r1, r2=r2)
    return g


def _value_like(t: str) -> bool:
    """A cell that reads like DATA, not a column title: a number or amount,
    a date, an ID-ish digit run, an e-mail address, or long text."""
    t = (t or "").strip()
    if not t:
        return False
    if len(t) > 40 or "@" in t or re.search(r"\d{3}", t):
        return True
    if re.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", t):
        return True
    num = re.sub(r"[\s$,%()]", "", t).lstrip("-+")
    return bool(num) and bool(re.fullmatch(r"\d*\.?\d+", num))


def _header_row_looks_real(hcells: list, data: list, labels: list, columns: dict | None) -> bool:
    """Whether the row read as the header can be QUOTED in an error. Cell
    values are client data, and when a range starts one row too low its
    'header' is the first client's row — so header names are only listed when
    the row looks like titles: a cell names an ask label or a `columns`
    header, or (no cell reads like data) some column has data-like values
    below its title. An all-text grid can't be told apart — not listed."""
    texts = [t.strip() for t, _e in hcells]
    wanted = {l.casefold() for l in labels}
    wanted |= {str(v).strip().casefold() for v in (columns or {}).values()
               if isinstance(v, str) and not re.match(r"(?i)col\s*:", v.strip())}
    if any(t and t.casefold() in wanted for t in texts):
        return True
    if any(_value_like(t) for t in texts):
        return False
    for j, t in enumerate(texts):
        if t and any(j < len(cells) and _value_like(cells[j][0]) for _n, cells in data[:5]):
            return True
    return False


def _resolve_source_col(spec, headers: dict, g: dict, what: str, header: bool,
                        headers_ok: bool = True) -> int:
    """An absolute column number for a header name, 'col:C' or a 1-based
    column number (A = 1). `headers` maps lower-cased header -> column.
    headers_ok=False: the header row may be data, so errors name column
    letters only, never its cells."""
    c1, c2 = g["c1"], g["c2"]
    span = f"{_col_letter(c1)}-{_col_letter(c2)}" if c1 != c2 else _col_letter(c1)

    def available() -> str:
        if header and headers and headers_ok:
            # A header that names a password is never quoted: when the range
            # starts one row too low, that "header" is a client's password.
            names = [f"{'(a password column)' if is_secret_input(h) else h} ({_col_letter(c)})"
                     for h, c in headers.values()]
            return f"Headers in this range: {', '.join(names)}."
        if header and headers:
            return (f"Row {g.get('_header_row', '?')} — read as the header — doesn't look like "
                    f"a header row, so its cells aren't listed (they may be client data): set "
                    f"header=False or give columns= by letter, e.g. columns={{'Amount': "
                    f"'col:A'}}. This range spans {span}.")
        return (f"header=False, so name columns as 'col:B' or a number (A = 1); this "
                f"range spans {span}.")
    col = None
    if isinstance(spec, bool):
        spec = str(spec)
    if isinstance(spec, int):
        col = spec
    else:
        s = str(spec).strip()
        m = re.fullmatch(r"(?i)col\s*:\s*([A-Z]{1,3}|\d+)", s)
        if m:
            v = m.group(1)
            col = int(v) if v.isdigit() else _col_num(v)
        elif header and s.lower() in headers:
            col = headers[s.lower()][1]
        else:
            raise VoiceKitError(f"No column for {what} '{s}'. {available()}")
    if not (c1 <= col <= c2):
        raise VoiceKitError(f"{what} is mapped to column {_col_letter(col) or col}, outside "
                            f"the range ({span}). {available()}")
    return col


def _compress_rows(nums: list[int]) -> str:
    """[3,4,5,9] -> '3-5, 9' — row lists stay short in a response."""
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


# Why a batch from another file never reads a password column.
SECRET_COLUMN_REASON = ("A batch never reads a password from a file: the loop asks the user for "
                        "it once, on their screen, before the first row. For a different "
                        "password on each row, the user types them into the workflow's own "
                        "inputs sheet by hand and runs that sheet. Nothing was run.")


def _map_batch_source(g: dict, labels: list[str], header: bool, columns: dict | None,
                      require: list | None, skip_if_filled: list | None,
                      skip_blank: bool) -> dict:
    """Map a source grid onto the ask labels and filter it. Returns
    {'runs': [(row number, [values in label order])], 'columns', 'done_columns',
    'header_row', 'data_rows', 'skipped': {reason: [row numbers]}}. Raises on
    an unresolvable label or an Excel error cell (by row + column, never value)."""
    rows = list(g["rows"])
    headers: dict = {}
    header_row = None
    if header:
        if not rows:
            raise VoiceKitError("The range is empty — there's no header row to read.")
        header_row, hcells = rows.pop(0)
        for j, (t, _err) in enumerate(hcells):
            h = t.strip()
            if h and h.lower() not in headers:          # first of a duplicate wins (as in AHK)
                headers[h.lower()] = (h, g["c1"] + j)
        if not headers:
            raise VoiceKitError(
                f"Row {header_row} — the first row of the range, read as the header — is "
                f"empty. Start cell_range at the header row (e.g. 'A4:C'), or pass "
                f"header=False and map columns as 'col:B'.")
    headers_ok = bool(header) and _header_row_looks_real(hcells, rows, labels, columns)
    g["_header_row"] = header_row
    cmap = {str(k).strip().lower(): v for k, v in (columns or {}).items()}
    unknown = [k for k in (columns or {}) if str(k).strip().lower() not in
               {l.lower() for l in labels}]
    if unknown:
        raise VoiceKitError(f"columns names {', '.join(repr(str(k)) for k in unknown)}, which "
                            f"isn't an ask label of this workflow. Its labels: "
                            f"{', '.join(labels)}.")
    resolved: dict = {}
    col_of: dict = {}

    def secret_column(col: int, what: str) -> None:
        # A column whose header names a password is never read, whichever way
        # it was picked ('col:C', a number). Only a real header row can say so.
        if header and headers_ok:
            h = g["rows"][0][1][col - g["c1"]][0].strip()
            if is_secret_input(h):
                # The header itself is never quoted: when the range starts one
                # row too low, that cell is a client's password.
                raise VoiceKitError(f"{what} points at column {_col_letter(col)}, whose header "
                                    f"names a password. " + SECRET_COLUMN_REASON)
    for lab in labels:
        spec = cmap.get(lab.lower(), lab)
        if lab.lower() not in cmap and not header:
            raise VoiceKitError(
                f"header=False, so every ask label needs a column in `columns` — '{lab}' has "
                f"none. e.g. columns={{'{lab}': 'col:A'}}.")
        col = _resolve_source_col(spec, headers, g, f"the label '{lab}'", header, headers_ok)
        secret_column(col, f"The label '{lab}'")
        col_of[lab] = col
        hdr = g["rows"][0][1][col - g["c1"]][0].strip() if header else ""
        # The header cell is quoted back only when the row reads as titles
        # (a data row's cell is client data).
        resolved[lab] = {"column": _col_letter(col),
                         **({"header": hdr} if header and headers_ok else {})}
    done_cols = []
    for spec in (skip_if_filled or []):
        col = _resolve_source_col(spec, headers, g, "skip_if_filled column", header,
                                  headers_ok)
        secret_column(col, "skip_if_filled")
        done_cols.append(col)
    req = []
    for r in (require or []):
        hit = next((l for l in labels if l.lower() == str(r).strip().lower()), None)
        if hit is None:
            raise VoiceKitError(f"require names '{r}', which isn't an ask label. Its labels: "
                                f"{', '.join(labels)}.")
        req.append(hit)

    skipped: dict = {"already_done": [], "blank": [], "required_blank": []}
    runs, bad = [], []
    c1 = g["c1"]
    for n, cells in rows:
        done = [cells[c - c1] for c in done_cols]
        for c, (t, err) in zip(done_cols, done):
            if err:
                bad.append(f"row {n} (column {_col_letter(c)}: {t})")
        if any(t.strip() for t, err in done if not err):
            skipped["already_done"].append(n)
            continue
        vals = {lab: cells[col_of[lab] - c1] for lab in labels}
        if skip_blank and not any(t.strip() or err for t, err in vals.values()):
            skipped["blank"].append(n)
            continue
        if any(not vals[lab][0].strip() and not vals[lab][1] for lab in req):
            skipped["required_blank"].append(n)
            continue
        for lab in labels:
            t, err = vals[lab]
            if err:
                bad.append(f"row {n} (column {_col_letter(col_of[lab])}: {t.strip()})")
        runs.append((n, [vals[lab][0] for lab in labels]))
    if bad:
        more = f", and {len(bad) - 10} more" if len(bad) > 10 else ""
        raise VoiceKitError(
            f"The source has Excel error values where the workflow would read them: "
            f"{'; '.join(bad[:10])}{more}. Nothing was run — fix those cells (or skip the "
            f"rows with require / skip_if_filled / cell_range) and try again.")
    return {"runs": runs, "columns": resolved, "done_columns": done_cols, "require": req,
            "header_row": header_row, "data_rows": len(rows),
            "skipped": {k: v for k, v in skipped.items() if v}}


def _refuse_secret_source_args(secrets: list[str], columns: dict | None, require: list | None,
                               skip_if_filled: list | None) -> None:
    """A batch from another file never maps or reads a password column:
    `columns` naming a password (as the input or as the header it reads),
    `require` naming one, `skip_if_filled` naming a password header — each
    refused with the reason, before the file is read."""
    secret_of = {l.lower() for l in secrets}

    def named(v) -> bool:
        t = str(v).strip()
        if isinstance(v, (int, bool)) or re.fullmatch(r"(?i)col\s*:\s*([A-Z]{1,3}|\d+)", t):
            return False                    # a column letter or number names no header
        return is_secret_input(t) or t.lower() in secret_of
    for k, v in (columns or {}).items():
        if named(k) or named(v):
            raise VoiceKitError(f"columns maps '{str(k).strip() if named(k) else str(v).strip()}', "
                                f"which is a password. " + SECRET_COLUMN_REASON)
    for r in (require or []):
        if named(r):
            raise VoiceKitError(f"require names '{str(r).strip()}', which is a password — a batch "
                                f"never reads one, so it can't require it. " + SECRET_COLUMN_REASON)
    for c in (skip_if_filled or []):
        if named(c):
            raise VoiceKitError(f"skip_if_filled names '{str(c).strip()}', which is a password "
                                f"column. " + SECRET_COLUMN_REASON)


def _own_sheet_rows(sheet: Path, labels: list[str], secrets: list[str] = ()) -> dict:
    """The workflow's own inputs sheet, read the way WfLoopCsvRows reads it
    (UTF-8, comma, header names every label, a record skipped only when EVERY
    cell is blank after Trim) — so pass N here is pass N there.
    secrets: the password inputs. Their column is not required (the loop
    asks for a missing one), and when it's there the loop reads it itself:
    here a cell is only ever seen as filled or empty ('secret_filled':
    label -> [bool per run]) — never put in a value, never checked for an
    Excel error. 'asks': the passwords the loop will ask for on screen (no
    column, or an empty cell in some row)."""
    try:
        raw = sheet.read_bytes()
    except PermissionError:
        raise VoiceKitError(f"Couldn't read {sheet.name} — another program has it locked. "
                            f"Close it and try again.") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise VoiceKitError(
            f"{sheet.name} isn't saved as UTF-8 (Excel's plain 'CSV' is ANSI), and the loop "
            f"reads its own sheet as UTF-8 — accented text would arrive garbled. In Excel: "
            f"File > Save As > 'CSV UTF-8 (Comma delimited)', then try again.") from None
    recs = list(csv.reader(io.StringIO(text, newline="")))
    if len(recs) < 2:
        raise VoiceKitError(f"{sheet.name} needs a header row plus at least one row.")
    cols: dict = {}
    for j, h in enumerate(recs[0]):
        if h.strip(" \t") and h.strip(" \t").lower() not in cols:
            cols[h.strip(" \t").lower()] = (h.strip(" \t"), j)
    missing = [l for l in labels if l.lower() not in cols]
    if missing:
        raise VoiceKitError(f"{sheet.name} is missing a column for: {', '.join(missing)}.")
    secret_filled = {l: [] for l in secrets if l.lower() in cols}
    runs, bad = [], []
    for n, rec in enumerate(recs[1:], start=2):
        if not any(c.strip(" \t") for c in rec):
            continue
        for l, f in secret_filled.items():
            j = cols[l.lower()][1]
            f.append(j < len(rec) and rec[j] != "")
        vals = []
        for lab in labels:
            j = cols[lab.lower()][1]
            v = rec[j] if j < len(rec) else ""
            if _is_excel_error(v):
                bad.append(f"row {n} (column {_col_letter(j + 1)}: {v.strip()})")
            vals.append(v)
        runs.append((n, vals))
    if bad:
        raise VoiceKitError(f"{sheet.name} has Excel error values: {'; '.join(bad[:10])}. "
                            f"Nothing was run.")
    if not runs:
        raise VoiceKitError(f"{sheet.name} has a header row but no rows of answers.")
    asks = [l for l in secrets if l not in secret_filled or not all(secret_filled[l])]
    return {"runs": runs, "data_rows": len(recs) - 1, "secret_filled": secret_filled,
            "asks": asks,
            "columns": {l: {"column": _col_letter(cols[l.lower()][1] + 1),
                            "header": cols[l.lower()][0]} for l in labels}}


def _write_batch_csv(header: list[str], rows: list[list[str]]) -> Path:
    """The per-run batch file LoopRunner reads (earlier ones are cleared —
    callers have already checked no loop is running). utf-8-sig, RFC-4180,
    CRLF: the dialect WfCsvParse reads."""
    logs = REPO_ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for old in list(logs.glob("mcp-batch*.csv")):
        try:
            old.unlink()
        except OSError:
            pass
    batch = logs / f"mcp-batch-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}.csv"
    with open(batch, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return batch


def _batch_target(name: str, preview: bool = False) -> tuple[str, list[str], list[str]]:
    """(base, inputs a batch feeds, secret inputs) of a workflow a batch can
    feed, or a clear refusal. A secret input (is_secret_input — a password)
    is never fed: the loop asks for it once, on the user's screen, before
    the first row (lib\\WorkflowLoop.ahk WfLoopFillSecrets), so the batch
    file never holds it. preview: a batch's dry_run (rows or source), which
    launches nothing — a workflow that uses the selection and renames or moves files
    may be previewed."""
    base = _workflow_base(name)
    steps_file = _steps_file(base)
    if not steps_file.exists():
        raise VoiceKitError(f"No workflow named '{_given(name)}' (looked for "
                            f"{steps_file.name}).{_near_miss(base, 'workflow')}")
    steps = read_workflow(base)["steps"]
    if not preview and _changes_selected_files(steps):
        raise VoiceKitError(_selection_change_refusal(base, "a batch", steps))
    inputs = _input_labels(steps)
    if not inputs:
        raise VoiceKitError(
            f"'{space_out(base)}' has no inputs (no ask steps, and no {{{{Name}}}} that no "
            f"step sets), so there's nothing to feed "
            f"rows into — run it with run_automation('loop {space_out(base)}') instead.")
    secrets = [l for l in inputs if is_secret_input(l)]
    labels = [l for l in inputs if not is_secret_input(l)]
    if not labels:
        raise VoiceKitError(
            f"'{space_out(base)}' has no inputs a batch can fill: its only input is a password "
            f"({', '.join(secrets)}), which is asked on the user's screen and never passed in. "
            f"Run it with run_automation('loop {space_out(base)}') instead.")
    return base, labels, secrets


def _launch_batch(base: str, batch: Path, n: int, wait_seconds: int,
                  asks: list[str] = ()) -> dict:
    """asks: the secret inputs the loop will ask for on the user's screen
    before the first row (the batch file can't carry them)."""
    since = datetime.now().strftime("%Y%m%d%H%M%S")
    r = _launch_and_report(
        [AHK_EXE, str(REPO_ROOT / "lib" / "LoopRunner.ahk"), base, str(batch)],
        f"loop {space_out(base)} — batch of {n} row(s)",
        str(REPO_ROOT / "lib" / "LoopRunner.ahk"), wait_seconds, cwd=str(REPO_ROOT),
        base=base, mode="batch", is_workflow=True, since=since)
    r["rows"] = n
    collects = _workflow_labels(base, "collect")
    if collects:
        r["collects"] = collects
        # A collected value whose name says password or PIN goes into the
        # sheet for the user, but read_workflow_sheet shows it as (hidden):
        # never tell the caller it can read those back.
        shown = [c for c in collects if not is_secret_input(c)]
        kept = [c for c in collects if is_secret_input(c)]
        note = f"This workflow collects: {', '.join(collects)}."
        if shown:
            note += (f" When the loop finishes, call read_workflow_sheet('{space_out(base)}') "
                     f"to read {'the values' if not kept else 'the ' + _and_list(shown) + ' values'} "
                     f"back.")
        if kept:
            note += (f" {_and_list(kept)} {'is' if len(kept) == 1 else 'are'} kept in the sheet "
                     f"for the user and never shown to you, because the name says password or PIN.")
        r["results_note"] = note
    if not r.get("finished"):
        r["note"] = ("Running one pass per row; it stops by itself after the last row. "
                     "The user can end it early with the Stop Looping button or Ctrl+Alt+Shift+X.")
    if asks:
        r["asks_on_screen"] = list(asks)
        r["asks_note"] = _asks_note(asks)
    return _attach_outcome(r, base, since, exit_codes=True)


def _asks_note(asks) -> str:
    """The one sentence a batch reply carries when the loop asks for a
    password first: the batch waits for the user, so finished=False then
    means it's waiting for that answer."""
    return (f"Before the first row the loop asks the user for {_and_list(asks)} on their "
            f"screen (typed into a masked box, never saved), and the batch waits until they "
            f"answer — so tell them to look for that question.")


def _and_list(items) -> str:
    items = [f"'{i}'" for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def run_workflow_batch(name: str, rows: list | None = None, wait_seconds: int = 0, *,
                       source: str | None = None, sheet: str | None = None,
                       cell_range: str | None = None, header: bool = True,
                       columns: dict | None = None, require: list | None = None,
                       skip_if_filled: list | None = None, skip_blank: bool = True,
                       date_format: str | None = None, dry_run: bool = False,
                       preview_rows: int = 10) -> dict:
    """Run a workflow's loop once per row, headlessly — no chooser dialog, no
    per-pass questions. The rows come from EXACTLY ONE of:

    - `rows`: a list of dicts answering every input — the ask labels and
      every {{Name}} no step sets, as read_workflow's `inputs` lists them
      (case-insensitive keys; extras are ignored). An all-blank row is refused.
    - `source`: a .csv/.tsv/.txt or .xlsx/.xlsm file, optionally narrowed to a
      `sheet` and `cell_range`, with `columns` mapping labels to headers /
      'col:C' / column numbers, and rows skipped by `skip_blank`, `require`
      and `skip_if_filled` — all in Python, so pass N is the Nth row kept and
      the response names its source row. `dry_run` maps and filters and
      returns a preview WITHOUT launching anything.

    The rows are written to a per-run logs\\mcp-batch-<stamp>.csv and
    lib\\LoopRunner.ahk is launched with it as its second argument; the
    floating Stop Looping bar still shows, so the user keeps control. Where
    collected values land: the workflow's own sheet as `source` fills them in
    beside each row; every other batch appends them to that sheet as new rows
    (inputs used + values collected). The source file is never written.

    Refused while any loop is running: LoopRunner is #SingleInstance Force,
    so a second launch used to kill the running batch mid-run (an agent
    retrying after finished=False was enough) — and a shared batch file was
    rewritten underneath it. Refused for a workflow that takes the File
    Explorer selection and renames or moves files (2026-11-10): every pass
    would act on whatever the user has selected. (The real follow-up is a
    batch of named files — docs\\backlog.md, run_workflow_batch(files=).)"""
    source_args = {"sheet": sheet, "cell_range": cell_range, "columns": columns,
                   "require": require, "skip_if_filled": skip_if_filled,
                   "date_format": date_format}
    if (rows is None) == (source is None or not str(source).strip()):
        raise VoiceKitError("Give exactly one of rows (a list of label -> value objects) or "
                            "source (a CSV / Excel file path).")
    if rows is not None:
        given = [k for k, v in source_args.items() if v] + \
            [k for k, v in (("header", header is not True),
                            ("skip_blank", skip_blank is not True)) if v]
        if given:
            raise VoiceKitError(
                f"{_and_list(given).replace(chr(39), '')} only "
                f"{'applies' if len(given) == 1 else 'apply'} to a source file; with rows=, "
                f"leave {'it' if len(given) == 1 else 'them'} out and pass only the rows you "
                f"want run.")
        out = _run_batch_rows(name, rows, wait_seconds, dry_run=bool(dry_run))
    else:
        out = _run_batch_source(name, str(source), wait_seconds, sheet or "", cell_range or "",
                                bool(header), columns, require, skip_if_filled,
                                bool(skip_blank), date_format or "", bool(dry_run), preview_rows)
    took = _workflow_fallback_note(name, _workflow_base(name))
    if took and isinstance(out, dict):
        out["name_note"] = took
    return out


def _run_batch_rows(name: str, rows: list, wait_seconds: int, dry_run: bool = False) -> dict:
    """rows=: every row is checked before anything is written or launched.
    dry_run: the same checks, then the plan — nothing is written or launched
    (a workflow that renames or moves the selected files may be previewed,
    as with a source dry run)."""
    base, labels, secrets = _batch_target(name, preview=dry_run)
    if not isinstance(rows, list) or not rows:
        raise VoiceKitError("Give at least one row of inputs (a list of objects, "
                            f"each answering: {', '.join(labels)}).")
    # A password is never passed through a batch — the batch is a file. Every
    # row is checked before any is used, so nothing is written or launched.
    secret_of = {l.lower(): l for l in secrets}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise VoiceKitError(f"Row {i + 1} isn't an object of label -> value.")
        for k, v in row.items():
            key = str(k).strip()
            if (is_secret_input(key) or key.lower() in secret_of) and                     v is not None and str(v).strip() != "":
                raise VoiceKitError(_secret_value_refusal(secret_of.get(key.lower(), key), i + 1))
    clean_rows = []
    for i, row in enumerate(rows):
        got = {str(k).strip().lower(): ("" if v is None else str(v)) for k, v in row.items()}
        missing = [l for l in labels if l.lower() not in got]
        if missing:
            raise VoiceKitError(f"Row {i + 1} is missing: {', '.join(missing)}. "
                                f"Every row must answer all inputs: {', '.join(labels)}.")
        # read_workflow_sheet shows these values path-normalized; a row passed
        # back as shown must type the real path, not "%USERPROFILE%\...".
        vals = [expand_user_paths(got[l.lower()]) for l in labels]
        if not any(v.strip() for v in vals):
            # The loop reader skips blank rows, so pass N would no longer be
            # row N — and an all-blank row is almost always a caller mistake.
            raise VoiceKitError(f"Row {i + 1} has no values — every input "
                                f"({', '.join(labels)}) is blank. Drop the row or fill it in.")
        clean_rows.append(vals)
    # A key that answers no input is ignored by the loop — usually a typo of
    # a label, so the reply names it (the key only, never its value).
    known = {l.lower() for l in labels} | set(secret_of)
    ignored = list(dict.fromkeys(str(k).strip() for row in rows for k in row
                                 if str(k).strip().lower() not in known))
    if dry_run:
        return _batch_rows_preview(base, labels, secrets, len(clean_rows), ignored)
    _refuse_if_loop_running()
    batch = _write_batch_csv(labels, clean_rows)
    r = _launch_batch(base, batch, len(clean_rows), wait_seconds, secrets)
    if ignored:
        r["ignored_keys"] = ignored
    return r


def _batch_rows_preview(base: str, labels: list[str], secrets: list[str], n: int,
                        ignored: list[str]) -> dict:
    """run_workflow_batch(rows=..., dry_run=True): the rows passed every check
    a launch makes; this is the plan. Nothing is written or launched, and
    the values are not echoed back (the caller sent them)."""
    out: dict = {"dry_run": True, "launched": False, "passes": n,      # no echoed name
                 "each_row_answers": labels}
    if ignored:
        out["ignored_keys"] = ignored
    note = (f"Dry run: nothing was launched. The rows are valid: {n} pass(es) would run, one "
            f"per row, in order.")
    if ignored:
        note += " ignored_keys answer no input and would be ignored — check their spelling."
    collects = _workflow_labels(base, "collect")
    if collects:
        out["collects"] = collects
    if _loop_running():
        note += " A loop is running right now, so a real run would be refused."
    if _changes_selected_files(read_workflow(base)["steps"]):
        note += (" A real run would be refused: this workflow uses the file selected in File "
                 "Explorer and renames or moves files.")
    if secrets:
        out["asks_on_screen"] = list(secrets)
        note += " In a real run: " + _asks_note(secrets)
    note += " Without dry_run the batch really runs on the desktop: it types and clicks."
    out["note"] = note
    return out


def _secret_value_refusal(label: str, row: int) -> str:
    """rows= gave a value for a password: refused by label and row number,
    never repeating the value."""
    return (f"Row {row} gives a value for '{label}', which is a password. A password is never "
            f"passed through a batch, because the batch is written to a file — leave it out: "
            f"the loop asks the user for it once, on their screen, before the first row. "
            f"Nothing was run.")


def _run_batch_source(name, source, wait_seconds, sheet, cell_range, header, columns,
                      require, skip_if_filled, skip_blank, date_format, dry_run,
                      preview_rows) -> dict:
    base, labels, secrets = _batch_target(name, preview=dry_run)
    asks = list(secrets)            # what the loop will ask for on screen
    if any(l.lower() == BATCH_META_COLUMN.lower() for l in labels):
        raise VoiceKitError(f"An ask label is named '{BATCH_META_COLUMN}', which a source "
                            f"batch uses for its own bookkeeping column. Rename that step.")
    path = Path(expand_user_paths(source.strip().strip('"')))
    if not path.is_absolute():
        raise VoiceKitError(f"source must be a full path (got '{source}'); "
                            f"%USERPROFILE%\\... and %TEMP%\\... are fine.")
    if not path.is_file():
        raise VoiceKitError(f"No file at {path}." + _missing_hint(source))
    ext = path.suffix.lower()
    if ext not in BATCH_CSV_EXTS + BATCH_XLSX_EXTS:
        raise VoiceKitError(f"{path.name}: only .csv / .tsv / .txt and .xlsx / .xlsm are read "
                            f"(an old .xls: save it as .xlsx first).")
    if date_format:
        try:
            probe = datetime(2026, 3, 15, 14, 30).strftime(date_format)
        except (ValueError, TypeError):
            probe = ""
        if "%" not in date_format or not probe or probe == date_format:
            raise VoiceKitError(f"date_format '{date_format}' isn't a strftime pattern — "
                                f"e.g. '%m/%d/%Y' (03/15/2026) or '%Y-%m-%d'.")
    try:
        preview_rows = max(0, min(int(preview_rows), 50))
    except (TypeError, ValueError):
        preview_rows = 10
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        mtime = ""
    out: dict = {"base": base, "name": space_out(base), "source": str(path),
                 "source_modified": mtime}
    lock = path.with_name("~$" + path.name)
    if lock.exists():
        out["open_in_excel"] = True
        out["open_note"] = ("It's open in Excel: this read the last SAVED version. Save it "
                            "first if it has edits you want run.")
    own = Path(os.path.abspath(REPO_ROOT / "workflows" / f"{base}.inputs.csv"))
    notes: list[str] = []
    try:                        # samefile also catches a short-name / mapped-drive spelling
        is_own = own.is_file() and os.path.samefile(path, own)
    except OSError:
        is_own = False
    if is_own or os.path.normcase(os.path.abspath(path)) == os.path.normcase(str(own)):
        extra = [k for k, v in (("sheet", sheet), ("cell_range", cell_range),
                                ("columns", columns), ("require", require),
                                ("skip_if_filled", skip_if_filled), ("date_format", date_format),
                                ("header", not header), ("skip_blank", not skip_blank)) if v]
        if extra:
            raise VoiceKitError(
                f"That's this workflow's own inputs sheet, which runs as-is so collected "
                f"values are written back beside each row — {', '.join(extra)} can't apply "
                f"to it. To run part of it, copy those rows to another file and pass that "
                f"(results are then appended to the sheet as new rows).")
        m = _own_sheet_rows(path, labels, secrets)
        runs = m["runs"]
        asks = m["asks"]
        out.update(source_kind="workflow_sheet", columns=m["columns"],
                   source_rows=m["data_rows"])
        skipped = {}
        blanks = m["data_rows"] - len(runs)
        if blanks:
            skipped["blank"] = {"count": blanks}
        batch_header, batch_rows = None, None
        out["results_land"] = (f"Collected values are written into {path.name} beside each row "
                               f"(into {base}.results.csv instead if the sheet is open in Excel).")
    else:
        _refuse_secret_source_args(secrets, columns, require, skip_if_filled)
        g = _read_batch_source(path, sheet, cell_range, date_format)
        m = _map_batch_source(g, labels, header, columns, require, skip_if_filled, skip_blank)
        runs = m["runs"]
        out["source_kind"] = g["kind"]
        if g["kind"] == "xlsx":
            out["sheet"] = g["sheet"]
        else:
            out["encoding"], out["delimiter"] = g["encoding"], g["delimiter"]
            if date_format:
                notes.append("date_format applies to Excel date cells; a CSV's text is "
                             "passed exactly as written.")
        last_read = (g["rows"][-1][0] if g["rows"] else g["r1"])
        # The range as actually read: an open end shows where the data stopped.
        out["cell_range"] = _range_text(g["c1"], g["r1"], g["c2"],
                                        g["r2"] if g["r2"] is not None else last_read)
        if m["header_row"]:
            out["header_row"] = m["header_row"]
        out["columns"] = m["columns"]
        if m["done_columns"]:
            out["skip_if_filled"] = [_col_letter(c) for c in m["done_columns"]]
        out["source_rows"] = m["data_rows"]
        skipped = {k: {"count": len(v), "rows": _compress_rows(v)}
                   for k, v in m["skipped"].items()}
        batch_header = labels + [BATCH_META_COLUMN]
        batch_rows = [vals + [str(n)] for n, vals in runs]
        out["_resume"] = (g, m, last_read)
        out["results_land"] = (
            f"Collected values are appended to workflows\\{base}.inputs.csv as new rows "
            f"(inputs used + values collected), or to {base}.results.csv if that sheet is "
            f"open in Excel. {path.name} is never written.")
    out["passes"] = len(runs)
    out["pass_rows"] = _compress_rows([n for n, _ in runs])
    out["skipped"] = skipped
    if not _workflow_labels(base, "collect"):
        out.pop("results_land", None)
    if notes:
        out["notes"] = notes
    resume = out.pop("_resume", None)

    def set_resume(start_row: int):
        if not resume:
            return
        g, m, _ = resume
        end = g["r2"] if (g["r2"] is not None and start_row <= g["r2"]) else None
        rng = _range_text(g["c1"], start_row, g["c2"], end)
        out["next_cell_range"] = rng
        # A resumed range starts below the header, so it maps by column letter.
        out["resume_with"] = {
            "cell_range": rng, "header": False,
            "columns": {lab: "col:" + v["column"] for lab, v in m["columns"].items()},
            **({"sheet": out["sheet"]} if out.get("sheet") else {}),
            **({"skip_if_filled": ["col:" + _col_letter(c) for c in m["done_columns"]]}
               if m["done_columns"] else {}),
            **({"require": m["require"]} if m["require"] else {}),
            **({"skip_blank": False} if not skip_blank else {}),
            **({"date_format": date_format} if date_format else {}),
        }
    if resume:
        set_resume(resume[2] + 1)

    if dry_run:
        out["dry_run"] = True
        out["launched"] = False
        # The own sheet's password cells show only whether they're filled.
        filled = m.get("secret_filled", {})
        out["preview"] = [{"source_row": n, **dict(zip(labels, vals)),
                           **{l: (SECRET_SHOWN if f[k] else "") for l, f in filled.items()}}
                          for k, (n, vals) in enumerate(runs[:preview_rows])]
        out["note"] = (f"Dry run — nothing launched. {len(runs)} pass(es) would run"
                       f"{' (rows ' + out['pass_rows'] + ')' if runs else ''}. The preview "
                       f"shows cell values; a real run's response never does.")
        if _loop_running():
            out["note"] += " A loop is running right now, so a real run would be refused."
        if _changes_selected_files(read_workflow(base)["steps"]):
            out["note"] += (" A real run would be refused: this workflow uses the file selected "
                            "in File Explorer and renames or moves files.")
        if asks:
            out["asks_on_screen"] = asks
            out["note"] += " In a real run: " + _asks_note(asks)
        return out
    if not runs:
        raise VoiceKitError(
            "No rows left to run after skipping ("
            + (", ".join(f"{k}: {v['count']}" for k, v in skipped.items()) or "the range is empty")
            + "). Check cell_range, columns and the skip options with dry_run=True.")
    _refuse_if_loop_running()
    # The own sheet goes over in its canonical spelling (the loop compares
    # full paths to decide it's the sheet and write results beside rows).
    batch = own if batch_rows is None else _write_batch_csv(batch_header, batch_rows)
    r = _launch_batch(base, batch, len(runs), wait_seconds, asks)
    r.pop("rows", None)
    out.update(r)
    if out.get("results_land") and out.get("results_note"):
        # One note on where collected values go and how to read them back
        # (results_land stays on a dry run, which has no results_note).
        out["results_note"] = out.pop("results_land") + " " + out["results_note"]
    run = r.get("run") or {}
    done = run.get("passes_done")
    if resume and isinstance(done, int) and 0 <= done < len(runs) and run.get("outcome") != "ok":
        set_resume(runs[done][0])
        out["resume_note"] = (f"{done} of {len(runs)} pass(es) finished; next_cell_range "
                              f"starts at source row {runs[done][0]}, the first that didn't.")
    return out


def _running_loops() -> list[str] | None:
    """Workflow bases of THIS tree's running loops / batches
    (lib\\LoopRunner.ahk <Base> [batch.csv]); "?" when the base can't be read.
    None when the process scan failed."""
    procs = _ahk_processes()
    if _scan_failed(procs):
        return None
    out = []
    for p in procs:
        if _script_matches(p["cmd"], "lib\\LoopRunner.ahk"):
            m = re.search(r'(?i)\\lib\\LoopRunner\.ahk"?\s+"?([^"\s]+)', p["cmd"])
            out.append(m.group(1) if m else "?")
    return out


def _loop_running() -> bool | None:
    """True while a loop / batch (lib\\LoopRunner.ahk) is running — the poll
    signal for batches too long to block on (see max_wait_s). None when the
    process scan failed."""
    loops = _running_loops()
    return None if loops is None else bool(loops)


def _refuse_if_loop_running() -> None:
    """LoopRunner is #SingleInstance Force: launching a loop while one runs
    REPLACES it, cutting that run short (its completed rows are journaled,
    but the rest of the batch never runs). So refuse, naming the loop — and
    refuse when the process scan failed, since one may be running."""
    loops = _running_loops()
    if loops is None:
        raise VoiceKitError(
            "Couldn't check whether a loop is already running (the process check didn't "
            "answer), so nothing was started — starting a second loop would cut a running one "
            "short. Try again in a moment.")
    if loops:
        names = ", ".join(f"'{space_out(b)}'" if b != "?" else "one" for b in loops)
        raise VoiceKitError(
            f"A loop is already running ({names}). Only one loop runs at a time, and "
            f"starting another would cut that one short. Wait for it to finish — "
            f"read_workflow_sheet reports loop_running — or have the user stop it (the "
            f"Stop Looping button or Ctrl+Alt+Shift+X), then try again.")


SHEET_ROWS_CAP = 1000      # rows= of read_workflow_sheet: the most it returns per file


def read_workflow_sheet(name: str, rows: int = 50) -> dict:
    """A workflow's data files, parsed: the inputs sheet
    (workflows\\<Base>.inputs.csv — ask columns plus any collect columns runs
    have filled in) and, if present, <Base>.results.csv (the overflow file
    written when the sheet itself was locked, e.g. open in Excel). Also
    reports loop_running — poll this after a fire-and-forget batch: results
    are written when the loop ends, so loop_running=False means the data
    here is final. A column whose header names a password (is_secret_input
    — the header alone decides) keeps its place, but every filled cell of it
    reads "(hidden)" and an empty one stays empty, so a caller can still see
    which rows leave it for the loop to ask; each file lists those columns
    as hidden_columns.

    rows: how many rows of each file come back — the most recent ones
    (rows_total counts them all; up to SHEET_ROWS_CAP). A row is an object
    keyed by column; an empty cell is left out except in an input's column
    (so a row passes back to run_workflow_batch(rows=) as it is) and a
    password column (whose empty cell means the loop asks)."""
    want = max(1, min(_as_int(rows, 50), SHEET_ROWS_CAP))
    base = _workflow_base(name)
    if not _steps_file(base).exists():
        raise VoiceKitError(f"No workflow named '{_given(name)}'."
                            f"{_near_miss(base, 'workflow')}")
    out: dict = {"base": base, "loop_running": _loop_running()}     # base: the resolved name
    hidden_any = False
    input_cols = {_ahk_caseless(l) for l in _input_labels(read_workflow(base)["steps"])}
    for key, fname in (("sheet", f"{base}.inputs.csv"), ("results", f"{base}.results.csv")):
        p = REPO_ROOT / "workflows" / fname
        if not p.exists():
            out[key] = None
            continue
        # _read_text_any, not a strict utf-8 open: Excel saves a CSV as ANSI
        # unless told otherwise, and that used to raise here.
        recs = list(csv.reader(io.StringIO(_read_text_any(p), newline="")))
        header = [h.strip() for h in recs[0]] if recs else []
        hidden = [i for i, h in enumerate(header) if is_secret_input(h)]
        keep_empty = {i for i, h in enumerate(header)
                      if i in hidden or _ahk_caseless(h) in input_cols}
        recs = [rec for rec in recs[1:] if any(c.strip() for c in rec)]
        kept = []
        for rec in recs[-want:]:          # the most recent rows
            rec = rec + [""] * (len(header) - len(rec))
            for i in hidden:
                if rec[i] != "":
                    rec[i] = SECRET_SHOWN
            kept.append({h: rec[i] for i, h in enumerate(header)
                         if h and (rec[i] != "" or i in keep_empty)})
        out[key] = {"file": str(p), "columns": header, "rows_total": len(recs), "rows": kept,
                    "hidden_columns": list(dict.fromkeys(header[i] for i in hidden))}
        if len(recs) > len(kept):
            out[key]["rows_note"] = (f"The last {len(kept)} of {len(recs)} rows; pass "
                                     f"rows={min(len(recs), SHEET_ROWS_CAP)} to see more.")
        hidden_any = hidden_any or bool(hidden)
    # What the last run did, when this workflow has a run record — "the sheet
    # is empty" and "the sheet is stale" need the same evidence to tell apart.
    run = _run_report(base)
    if run:
        out["last_run"] = run
    if hidden_any:
        # Two kinds of column can match the rule: a password INPUT (an empty
        # cell there is one the loop asks for on screen) and a COLLECTED value
        # whose name says password or PIN (the engine writes it to the sheet
        # for the user; it is hidden here all the same). Say only what holds.
        collect_keys = {_ahk_caseless(c) for c in _workflow_labels(base, "collect")}
        cols = {h for k in ("sheet", "results") if out[k] for h in out[k]["hidden_columns"]}
        note = "Passwords are never shown: a filled cell of a password column reads (hidden)."
        if any(_ahk_caseless(h) not in collect_keys for h in cols):
            note += " An empty cell of a password input means the loop asks the user for it on screen."
        if any(_ahk_caseless(h) in collect_keys for h in cols):
            note += (" A collected value whose name says password or PIN stays in the sheet for "
                     "the user and is never shown here.")
        out["note"] = note
    # No sheet is three different situations, and they used to read identically.
    if out["sheet"] is None and out["results"] is None:
        if not run:
            out["note"] = ("No data, and no record of this workflow ever running on this machine. "
                           "The sheet appears once inputs are batched or a run collects values.")
        elif run["outcome"] != "ok":
            out["note"] = "No data because the last run didn't finish (last_run says why)."
        elif not _workflow_labels(base, "collect"):
            out["note"] = ("The last run finished, but this workflow has no collect steps, "
                           "so it never produces data. Add one to capture a value.")
        else:
            out["note"] = ("The last run finished but saved nothing — its collect steps came "
                           "back empty. Check that they point at the right selection or box.")
    if out["loop_running"]:
        # The loop writes its results when it ends: what is here now is not
        # the batch's answer yet, and last_run may be an earlier run's.
        out["note"] = ("A loop is still running, so this data is not final: the results are "
                       "written when it ends. Read again once loop_running is false. "
                       + out.get("note", "")).strip()
    for key in ("sheet", "results"):        # a file that isn't there is simply left out
        if out[key] is None:
            del out[key]
    took = _workflow_fallback_note(name, base)
    if took:
        out["name_note"] = took
    return out


# ---------------------------------------------------------------------------
# Child processes: ONE primitive for every bounded run (2026-10-01)
#
# From a session that drove VoiceKit through a remote bridge whose per-call
# limit is 60 s: run_ahk_snippet accepted timeout_s up to 120, the bridge gave
# up at 60, and the snippet — with the python it had started through cmd /c —
# ran on unseen, holding its log file open, so every later run wrote an empty
# log. subprocess.run(timeout=) only ever killed AutoHotkey itself; its
# grandchildren were orphaned. The rules since:
#  1. Every bounded child runs in a Windows job object (_ProcTree), started
#     SUSPENDED and resumed only once it is in the job, so nothing it starts
#     can slip out before the job exists. A timeout ends the whole tree and the
#     reply names what was killed (pid + image). What it did NOT start itself
#     is not in the job: an out-of-process COM server it drives (EXCEL.EXE for
#     Excel.Application — started by DcomLaunch, measured) or an app it hands
#     work to through the shell. After a timeout, COM servers started during
#     the run are reported as possibly_left_running (_com_strays).
#  2. Every bounded child is registered under the MCP request that started it
#     (CURRENT_REQUEST, set by server._guard); server.py's patched cancel calls
#     kill_request, so a client or bridge that gives up stops the work too.
#  3. No wait a caller chooses blocks longer than max_wait_s() (MAX_WAIT_S =
#     50 by default — under a remote bridge's 60 s): a longer request is
#     clamped and the reply says so; a call with fixed work around its wait
#     reserves it (_cap_wait(reserve=), stop_module). Long work is a
#     background job (run_process(background=True) + read_job) or a
#     fire-and-forget launch plus polling. (Not capped: a create/update that
#     reloads VoiceKit — its load checks and the reload have their own
#     bounds, LAUNCHER_WAIT_S and VALIDATE_TIMEOUT_S.)
# The user's own automations (run_automation, press_hotkey, loops, batches)
# are deliberately NOT put in a job: they are launched the way a voice
# shortcut launches them and must outlive this server.
# ---------------------------------------------------------------------------
MAX_WAIT_S = 50                 # default cap on any blocking wait, seconds
MAX_WAIT_LIMITS = (5, 230)      # what [MCP] MaxWaitSeconds may set it to
_MCP_SETTINGS_CACHE: dict = {}


def max_wait_s() -> int:
    """The longest any tool blocks one call: [MCP] MaxWaitSeconds in
    logs\\settings.ini (clamped to MAX_WAIT_LIMITS), else MAX_WAIT_S. Read the
    way privacy.settings reads [Privacy] — mtime-cached, UTF-16 (AutoHotkey's
    IniWrite) or UTF-8, section and key caseless. A value that isn't a
    number is ignored."""
    ini = REPO_ROOT / "logs" / "settings.ini"
    try:
        st = ini.stat()
        stamp = (str(ini), st.st_mtime_ns, st.st_size)
    except OSError:
        return MAX_WAIT_S
    hit = _MCP_SETTINGS_CACHE.get("max_wait")
    if hit and hit[0] == stamp:
        return hit[1]
    val = MAX_WAIT_S
    try:
        # privacy.read_ini: the one lenient reader (IniRead's rules), so a
        # junk line elsewhere in the shared file doesn't drop this setting.
        sect = privacy.read_ini(ini)[0].get("mcp") or {}
        n = _as_int((sect.get("maxwaitseconds", "") or "").strip().strip('"'), 0)
        if n > 0:
            val = max(MAX_WAIT_LIMITS[0], min(n, MAX_WAIT_LIMITS[1]))
    except OSError:             # an unreadable settings file means the default
        val = MAX_WAIT_S
    _MCP_SETTINGS_CACHE["max_wait"] = (stamp, val)
    return val


def _cap_wait(seconds, what: str, default: int, longer: str,
              reserve: int = 0) -> tuple[int, str]:
    """(seconds to block, note): a blocking wait clamped at max_wait_s(). The
    note is '' unless the request was over the cap — a clamp is never
    silent, or the caller would believe it waited as long as it asked.
    `reserve` is what the call itself still spends AROUND this wait (a
    process scan, a post-kill wait): the wait is capped that much lower, so
    the whole call stays inside max_wait_s(), not just the wait."""
    total = max_wait_s()
    cap = max(1, total - max(0, reserve))
    n = max(0, _as_int(seconds, default))
    if n <= cap:
        return n, ""
    spent = f" ({total} s, less {reserve} s the call needs around the wait)" if reserve else ""
    return cap, (f"{what}={n} was capped to {cap} s — the longest this server blocks one "
                 f"call{spent} (a remote bridge gives up at 60 s and the work would run on "
                 f"unseen; [MCP] MaxWaitSeconds in logs\\settings.ini sets it, "
                 f"{MAX_WAIT_LIMITS[0]}-{MAX_WAIT_LIMITS[1]}). For longer work, {longer}.")


def _cap_timeout(seconds, default: int, longer: str) -> tuple[int, str]:
    """A foreground timeout_s: None = `default`, 0 (or less) = up to the cap
    — the meaning wait_seconds=0 has for a test run, and the nearest thing
    to the 'no limit' a background job's 0 means. (0 used to become a
    1-second timeout: a caller who dropped background=True but kept
    timeout_s=0 had the program and its whole tree killed after 1 s, with
    nothing in the reply saying why.) Otherwise _cap_wait."""
    if seconds is not None and _as_int(seconds, default) <= 0:
        return max_wait_s(), ""
    n, note = _cap_wait(seconds, "timeout_s", default, longer)
    return max(1, n), note


_CREATE_SUSPENDED = 0x00000004
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000    # (_CREATE_NO_WINDOW is near the top)
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_SUSPEND_RESUME = 0x0800
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_INFO_PID_LIST = 3              # JobObjectBasicProcessIdList
_JOB_INFO_EXTENDED_LIMITS = 9       # JobObjectExtendedLimitInformation
_JOBAPI: dict = {}
_JOBAPI_LOCK = threading.Lock()


def _jobapi() -> dict:
    """kernel32 / ntdll entry points and the structures job objects need,
    declared once (ctypes, no pywin32)."""
    with _JOBAPI_LOCK:
        if _JOBAPI:
            return _JOBAPI
        import ctypes
        from ctypes import wintypes

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in
                        ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes",
                         "OtherBytes")]

        class _Ext(ctypes.Structure):
            _fields_ = [("Basic", _Basic), ("Io", _Io),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class _PidList(ctypes.Structure):
            _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD),
                        ("ids", ctypes.c_size_t * 1024)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              wintypes.DWORD)
        k.QueryInformationJobObject.restype = wintypes.BOOL
        k.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                wintypes.DWORD, ctypes.c_void_p)
        k.AssignProcessToJobObject.restype = wintypes.BOOL
        k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k.TerminateJobObject.restype = wintypes.BOOL
        k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.GetProcessTimes.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(ctypes.c_uint64),) * 4
        nt = ctypes.WinDLL("ntdll")
        nt.NtResumeProcess.restype = ctypes.c_long
        nt.NtResumeProcess.argtypes = (wintypes.HANDLE,)
        _JOBAPI.update(ctypes=ctypes, k=k, nt=nt, Ext=_Ext, PidList=_PidList)
        return _JOBAPI


def _process_created(pid) -> int:
    """A process's creation time (FILETIME ticks), 0 when it can't be read.
    With the pid it identifies one process for good — a pid alone can be
    reused by an unrelated program once the first one exits."""
    pid = _as_int(pid)
    if not pid:
        return 0
    api = _jobapi()
    k, ct = api["k"], api["ctypes"]
    h = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return 0
    try:
        times = [ct.c_uint64() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ct.byref(t) for t in times]):
            return 0
        return int(times[0].value)
    finally:
        k.CloseHandle(h)


def _same_process_alive(pid, created) -> bool:
    """True while THAT process (pid + creation time) is still running."""
    pid = _as_int(pid)
    if not pid or _pid_image(pid) is None:
        return False
    return not created or _process_created(pid) == _as_int(created)


def _image_name(pid: int) -> str:
    img = _pid_image(pid)
    return os.path.basename(img) if img else "?"


class _ProcTree:
    """One child process and everything it starts, held in a Windows job
    object so the whole tree can be listed and ended at once.

    The child is created SUSPENDED and resumed (NtResumeProcess — Popen has
    already closed the main thread's handle) only after it is in the job, so
    nothing it starts can escape the job in the gap (a COM server it drives
    is started by Windows, not by it, and is never in the job — see the
    section comment). kill_on_close=True (every
    bounded run) makes Windows end the tree if this server dies holding it;
    release(keep_running=True) clears that first for a tree whose leftovers
    are meant to live on. If the job APIs fail, the tree still runs and
    kill() falls back to taskkill /T on the main pid.

    breakaway=True (background jobs) also asks Windows to start the child
    outside the job this server itself may run in — a client that puts its
    MCP server in a kill-on-close job would otherwise take every background
    job down with it — and quietly retries without when that job forbids it.

    The child never inherits the server's std handles: all three are always
    given (DEVNULL when unused) — an inherited stdout would be the MCP
    protocol pipe."""

    def __init__(self, cmd, *, cwd=None, env=None, stdin=None, stdout=None, stderr=None,
                 kill_on_close: bool = True, breakaway: bool = False, label: str = ""):
        self.label = label
        self.kill_on_close = kill_on_close
        self.job = None
        self.cancelled = False
        self.request = None
        self.tokens: tuple = ()      # privacy tokens its inputs carried (_input_tokens)
        self.created = 0
        self._lock = threading.RLock()
        kw = {"cwd": cwd, "env": env,
              "stdin": subprocess.DEVNULL if stdin is None else stdin,
              "stdout": subprocess.DEVNULL if stdout is None else stdout,
              "stderr": subprocess.DEVNULL if stderr is None else stderr}
        flags = _CREATE_SUSPENDED | _CREATE_NO_WINDOW
        self.proc = None
        if breakaway:
            try:
                self.proc = subprocess.Popen(cmd, creationflags=flags | _CREATE_BREAKAWAY_FROM_JOB,
                                             **kw)
            except OSError as e:
                if getattr(e, "winerror", None) != 5:     # 5: this job forbids breakaway
                    raise
        if self.proc is None:
            self.proc = subprocess.Popen(cmd, creationflags=flags, **kw)
        self.pid = self.proc.pid
        try:
            self._attach()
        except BaseException:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.release()
            raise

    def _attach(self) -> None:
        api = _jobapi()
        k, nt, ct = api["k"], api["nt"], api["ctypes"]
        h = k.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_SUSPEND_RESUME
                          | _PROCESS_QUERY_LIMITED_INFORMATION, False, self.pid)
        if not h:
            raise OSError(f"couldn't open the new process {self.pid} "
                          f"(error {ct.get_last_error()})")
        status = -1
        try:
            job = k.CreateJobObjectW(None, None)
            if job:
                ok = True
                if self.kill_on_close:
                    info = api["Ext"]()
                    info.Basic.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    ok = bool(k.SetInformationJobObject(job, _JOB_INFO_EXTENDED_LIMITS,
                                                        ct.byref(info), ct.sizeof(info)))
                if ok and k.AssignProcessToJobObject(job, h):
                    self.job = job
                else:
                    k.CloseHandle(job)          # no job: kill() falls back to taskkill /T
            times = [ct.c_uint64() for _ in range(4)]
            if k.GetProcessTimes(h, *[ct.byref(t) for t in times]):
                self.created = int(times[0].value)
        finally:
            status = nt.NtResumeProcess(h)
            k.CloseHandle(h)
        if status != 0:
            raise OSError(f"couldn't resume the new process (NTSTATUS {status & 0xFFFFFFFF:#x})")

    def pids(self) -> list[int]:
        """Every live process in the tree (the main one included while it
        runs). Without a job: the main pid while it runs."""
        with self._lock:
            if self.job:
                api = _jobapi()
                ct = api["ctypes"]
                buf = api["PidList"]()
                if api["k"].QueryInformationJobObject(self.job, _JOB_INFO_PID_LIST,
                                                      ct.byref(buf), ct.sizeof(buf), None):
                    return [int(buf.ids[i]) for i in range(min(int(buf.listed), 1024))]
        return [self.pid] if self.proc.poll() is None else []

    def processes(self) -> list[dict]:
        """[{pid, image}] for the tree's live processes. conhost.exe is left
        out: Windows attaches one to every console program — it is not
        something the program started, and it exits with it."""
        out = []
        for pid in self.pids():
            img = _pid_image(pid)
            if img is None:
                continue
            name = os.path.basename(img) or "?"
            if name.lower() != "conhost.exe":
                out.append({"pid": pid, "image": name})
        return out

    def kill(self, wait: bool = True) -> list[dict]:
        """End the whole tree. Returns what was running ([{pid, image}]).
        wait=False returns at once (server.py's cancel runs on the event
        loop); otherwise waits up to 5 s for the processes to go."""
        with self._lock:
            victims = self.processes()
            if self.job:
                _jobapi()["k"].TerminateJobObject(self.job, 1)
            elif self.proc.poll() is None:
                _kill_tree(self.pid)        # no job: taskkill /T from the main pid
            try:
                self.proc.kill()
            except OSError:
                pass
        if wait:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and \
                    any(_pid_image(v["pid"]) is not None for v in victims):
                time.sleep(0.05)
        return victims

    def settle(self, seconds: float = 0.5) -> list[dict]:
        """What is still running a moment after the main process exited —
        a console host or a just-finishing child needs that moment."""
        deadline = time.monotonic() + seconds
        rest = self.processes()
        while rest and time.monotonic() < deadline:
            time.sleep(0.05)
            rest = self.processes()
        return rest

    def release(self, keep_running: bool = False) -> None:
        """Close the job handle. With kill_on_close that ends whatever is
        still in it — unless keep_running clears the flag first."""
        with self._lock:
            job, self.job = self.job, None
            if not job:
                return
            api = _jobapi()
            try:
                if keep_running and self.kill_on_close:
                    info = api["Ext"]()              # LimitFlags 0: closing kills nothing
                    api["k"].SetInformationJobObject(job, _JOB_INFO_EXTENDED_LIMITS,
                                                     api["ctypes"].byref(info),
                                                     api["ctypes"].sizeof(info))
            finally:
                api["k"].CloseHandle(job)


# The MCP request a tool call is serving — server._guard sets it from the
# FastMCP context ((id(session), request id) — the same pair server.py's
# patched cancel sees); None when the writer is used directly. FastMCP runs
# sync tools through anyio.to_thread.run_sync, which carries contextvars into
# the worker thread.
CURRENT_REQUEST: contextvars.ContextVar = contextvars.ContextVar("voicekit_request",
                                                                 default=None)
_LIVE: dict = {}                # id(tree) -> _ProcTree: every bounded run in flight
_LIVE_LOCK = threading.Lock()
# Requests cancelled while still in flight -> when (monotonic). A cancel can
# land while the tool's thread is still getting ready (expanding tokens,
# pruning run folders, Popen) — before its tree is in _LIVE, where
# kill_request would find nothing; _track then ends the tree the moment it
# registers. Dropped by request_done when the call returns (server._guard),
# and after CANCELLED_KEEP_S in any case.
_CANCELLED: dict = {}
CANCELLED_KEEP_S = 600


# --- Names that came in as tokens, remembered past the call ------------------
# The bare-name pass masks a name the answer shows WITHOUT its path only when
# the same answer shows the path, or the current call expanded it from a
# token (privacy.take_expanded). A later read_job / list_processes call has
# neither: a background job handed '<file#..>.pdf' that printed the bare file
# name, or a command line carrying it, came back in clear -- no unmask, no
# audit line (found in review, 2026-10-01). So every launch remembers the
# TOKENS its inputs carried (never the names): a background job in its
# meta.json, a bounded run on its tree, a run_automation launch here by pid;
# read_job / stop_job / list_processes re-expand them (_recall_tokens), which
# puts the names into this call's `known` set and masks them in the answer.
_LAUNCH_TOKENS: dict = {}          # pid -> tokens, run_automation launches (this server's life)
_LAUNCH_TOKENS_CAP = 500


def _input_tokens(*values) -> tuple:
    """Every privacy token in the given inputs (strings, lists, dict values)."""
    found: set = set()

    def walk(v):
        if isinstance(v, str):
            found.update(privacy.find_tokens(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
    for v in values:
        walk(v)
    return tuple(sorted(found))


def _remember_tokens(pid, tokens) -> None:
    if not tokens or not pid:
        return
    with _LIVE_LOCK:
        _LAUNCH_TOKENS[int(pid)] = tuple(tokens)
        while len(_LAUNCH_TOKENS) > _LAUNCH_TOKENS_CAP:
            _LAUNCH_TOKENS.pop(next(iter(_LAUNCH_TOKENS)))


def _recall_tokens(tokens) -> None:
    """Note `tokens` as expanded by this call (privacy._note_expanded via
    expand_tokens), so _guard masks the names behind them wherever this
    answer shows them bare. A token the map no longer knows is skipped."""
    for t in set(tokens or ()):
        try:
            privacy.expand_tokens(str(t), REPO_ROOT)
        except Exception:           # noqa: BLE001 -- unknown/one-way: nothing to mask
            pass


def _track(tree: _ProcTree) -> None:
    tree.request = CURRENT_REQUEST.get()
    with _LIVE_LOCK:
        _LIVE[id(tree)] = tree
        late = tree.request is not None and tree.request in _CANCELLED
    if late:                    # cancelled before it existed: it never runs on
        tree.cancelled = True
        try:
            tree.kill(wait=False)
        except Exception:           # noqa: BLE001
            pass


def request_cancelled(request=None) -> bool:
    """Has this request (default: the current one) been cancelled?"""
    request = CURRENT_REQUEST.get() if request is None else request
    with _LIVE_LOCK:
        return request is not None and request in _CANCELLED


def request_done(request) -> None:
    """The call serving `request` has returned: forget its cancellation."""
    if request is None:
        return
    with _LIVE_LOCK:
        _CANCELLED.pop(request, None)


def _untrack(tree: _ProcTree) -> None:
    with _LIVE_LOCK:
        _LIVE.pop(id(tree), None)


def kill_request(request) -> list[dict]:
    """End every bounded child started while serving `request` — what
    server.py's patched RequestResponder.cancel calls when a client (or a
    remote bridge that gave up) cancels the call, so the work stops instead
    of running on unseen and holding files open. Returns what was running
    ([{pid, image}]). Never raises and never waits (it runs on the event
    loop); the tool's own thread sees `cancelled` and reaps."""
    if request is None:
        return []
    with _LIVE_LOCK:
        now = time.monotonic()
        for k, when in list(_CANCELLED.items()):
            if now - when > CANCELLED_KEEP_S:
                del _CANCELLED[k]
        _CANCELLED[request] = now      # a tree that registers later is ended too (_track)
        trees = [t for t in _LIVE.values() if t.request == request]
    killed: list = []
    for t in trees:
        t.cancelled = True
        try:
            killed += t.kill(wait=False)
        except Exception:           # noqa: BLE001
            pass
    return killed


def _run_bounded(cmd: list, timeout_s: float, *, cwd: str, out_path: Path, err_path: Path,
                 env: dict | None = None, stdin_path: Path | None = None, label: str = "",
                 leftovers: str = "kill", tokens: tuple = ()) -> dict:
    """Run `cmd` to completion or `timeout_s`, stdout/stderr to FILES (no pipe
    a grandchild could hold open, no reader thread to wedge). On timeout or a
    cancelled request the whole tree is killed. When the main process exits
    on its own, anything it left running is killed too (leftovers='kill') or
    left running and reported (leftovers='keep' — run_ahk_snippet, whose code
    may Run() an app on purpose). Returns {exit_code (None when killed),
    timed_out, cancelled, killed, left_running, possibly_left_running,
    duration_s}. possibly_left_running is only looked for after a timeout
    (_com_strays): out-of-process COM servers started while it ran, which
    are never in the job."""
    t0 = time.monotonic()
    started_at = datetime.now()
    if request_cancelled():
        # The caller already gave up: start nothing (and say so the way a
        # cancel during the run does — the reply is suppressed anyway).
        out_path.write_bytes(b"")
        err_path.write_bytes(b"")
        return {"exit_code": None, "timed_out": False, "cancelled": True, "killed": [],
                "left_running": [], "possibly_left_running": [], "duration_s": 0.0}
    fin = open(stdin_path, "rb") if stdin_path else None
    try:
        with open(out_path, "wb") as fo, open(err_path, "wb") as fe:
            tree = _ProcTree(cmd, cwd=cwd, env=env, stdin=fin, stdout=fo, stderr=fe,
                             kill_on_close=True, label=label)
    finally:
        if fin:
            fin.close()
    tree.tokens = tuple(tokens)
    _track(tree)
    killed: list = []
    left: list = []
    timed_out = False
    try:
        try:
            rc = tree.proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            rc = None
        if rc is None or tree.cancelled:
            timed_out = not tree.cancelled
            killed = tree.kill()
            try:
                tree.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            rc = None
        else:
            rest = tree.settle()
            if rest:
                if leftovers == "keep":
                    left = rest
                    for p in rest:      # outlives the run: list_processes still masks
                        _remember_tokens(p.get("pid"), tokens)
                else:
                    killed = tree.kill()
    finally:
        _untrack(tree)
        tree.release(keep_running=(leftovers == "keep"))
    strays = _com_strays(started_at, {v["pid"] for v in killed}) if timed_out else []
    return {"exit_code": rc, "timed_out": timed_out, "cancelled": tree.cancelled,
            "killed": killed, "left_running": left, "possibly_left_running": strays,
            "duration_s": round(time.monotonic() - t0, 2)}


COM_STRAY_NOTE = ("possibly_left_running: COM servers started while it ran (e.g. EXCEL.EXE "
                  "for Excel.Application). Windows starts those itself (DcomLaunch), outside "
                  "the program's process tree, so the timeout couldn't end them — a hidden "
                  "one can still hold a workbook open. Check them with list_processes(name="
                  "'<image>') and "
                  "end them with run_process('taskkill', ['/PID', '<pid>', '/F']) if they "
                  "are this run's.")


def _com_strays(since: datetime, exclude: set) -> list[dict]:
    """Out-of-process COM servers ('-Embedding' / '/automation' on the
    command line — EXCEL.EXE, WINWORD.EXE, ...) created since `since`: what a
    timed-out run may have left behind OUTSIDE its job object. Excel.Application
    from python's win32com, PowerShell's New-Object -ComObject or AutoHotkey's
    ComObject() is started by the DcomLaunch service, not by the caller
    (measured 2026-10-01: EXCEL.EXE's parent is svchost, so the job — and the
    reply's `killed` — never had it). Reported, never killed: one started in
    the same seconds may be the user's own. One process scan, only after a
    timeout. Windows' own brokers start the same way all the time
    (RuntimeBroker, unsecapp, Terminal, widgets — a dozen on an idle PC,
    measured): a program under %WINDIR% or in a Store package folder
    (\\WindowsApps\\) is never counted."""
    stamp = (since - timedelta(seconds=1)).strftime("%Y%m%d%H%M%S")
    rows = _cim_processes("CommandLine LIKE '%-Embedding%' OR CommandLine LIKE '%/automation%'")
    windir = (os.environ.get("WINDIR") or os.environ.get("SystemRoot")
              or "C:\\Windows").rstrip("\\").lower() + "\\"
    out = []
    for r in rows:
        if not (r["started"] and r["started"] >= stamp and r["pid"] not in exclude
                and re.search(r"(?i)(?:^|\s)[-/](?:Embedding|automation)\b", r["cmd"])):
            continue
        m = re.match(r'\s*"([^"]*)"|\s*(\S+)', r["cmd"])
        exe = ((m.group(1) or m.group(2) or "") if m else "").lower()
        if exe.startswith(windir) or "\\windowsapps\\" in exe:
            continue
        out.append({"pid": r["pid"], "image": r["name"]})
    return out


def _tree_of(pid: int) -> list[dict]:
    """A running process and its descendants ([{pid, image}]) from one
    process scan — for launches that are NOT in a job (the user's
    automations), so a reply can say what is still running. A child must
    have started after its parent, or its ppid is a reused pid."""
    rows = _cim_processes()
    root = next((r for r in rows if r["pid"] == pid), None)
    if not root:
        return []
    kids: dict = {}
    for r in rows:
        kids.setdefault(r["ppid"], []).append(r)
    out, todo, seen = [], [root], set()
    while todo:
        r = todo.pop(0)
        if r["pid"] in seen:
            continue
        seen.add(r["pid"])
        if r["name"].lower() != "conhost.exe":
            out.append({"pid": r["pid"], "image": r["name"]})
        todo += [c for c in kids.get(r["pid"], []) if c["started"] >= r["started"]]
    return out


# --- A child's output, decoded and capped ----------------------------------
OUTPUT_CAP_BYTES = 100 * 1024      # per stream: the first and last half are kept
_OEM_CODEC: list = []
_ANSI_CODEC: list = []


def _ansi_codec() -> str:
    """Python's name for the ANSI code page ('cp1252', ...): what AutoHotkey
    writes with FileAppend(x, "*") when no encoding is given (A_FileEncoding
    defaults to CP0 — measured: 'café —' arrives as 63 61 66 E9 20 97).
    A launched macro's stdout/stderr fall back to it, never to the console's
    OEM code page, which turned those bytes into 'cafΘ ù'."""
    if not _ANSI_CODEC:
        name = "cp1252"
        try:
            import codecs
            import ctypes
            n = int(ctypes.windll.kernel32.GetACP())
            cand = "utf-8" if n == 65001 else f"cp{n}"
            codecs.lookup(cand)
            name = cand
        except Exception:           # noqa: BLE001
            pass
        _ANSI_CODEC.append(name)
    return _ANSI_CODEC[0]


def _oem_codec() -> str:
    """Python's name for the console's OEM code page ('cp437', 'cp850', ...),
    '' when it can't be had. Console programs that don't choose an encoding
    write in it."""
    if not _OEM_CODEC:
        name = ""
        try:
            import codecs
            import ctypes
            n = int(ctypes.windll.kernel32.GetOEMCP())
            name = "utf-8" if n == 65001 else f"cp{n}"
            codecs.lookup(name)
        except Exception:           # noqa: BLE001
            name = ""
        _OEM_CODEC.append(name)
    return _OEM_CODEC[0]


def _trim_utf8_start(raw: bytes) -> bytes:
    """Drop continuation bytes a cut left at the start (at most 3)."""
    i = 0
    while i < min(3, len(raw)) and 0x80 <= raw[i] <= 0xBF:
        i += 1
    return raw[i:]


def _trim_utf8_end(raw: bytes) -> bytes:
    """Drop a multi-byte character a cut split at the end."""
    for back in range(1, min(4, len(raw)) + 1):
        b = raw[-back]
        if b < 0x80:
            return raw
        if b >= 0xC0:              # a lead byte: is its sequence complete?
            need = 2 if b < 0xE0 else 3 if b < 0xF0 else 4
            return raw if back >= need else raw[:-back]
    return raw


def _pick_codec(head: bytes, tail: bytes = b"", head_cut: bool = False,
                tail_cut: bool = False, fallback: str = "") -> str:
    """How a child's output is decoded: UTF-16 (a BOM, or the
    NUL-every-other-byte shape Windows tools write), else UTF-8 when it
    decodes, else `fallback` when given (an AutoHotkey macro: the ANSI code
    page, _ansi_codec), else the console's OEM code page (what a console
    program writes), else cp1252. head_cut / tail_cut: the bytes are a
    slice — the head was cut at its end, the tail at its start — so a
    character split there doesn't fail the UTF-8 test."""
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    sample = head[:400]
    odd, even = sample[1::2], sample[0::2]
    if len(sample) >= 4 and odd.count(0) >= 0.9 * len(odd) and even.count(0) < 0.5 * len(even):
        return "utf-16-le"
    try:
        (_trim_utf8_end(head) if head_cut else head).decode("utf-8")
        (_trim_utf8_start(tail) if tail_cut else tail).decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    return fallback or _oem_codec() or "cp1252"


def _decode_with(raw: bytes, codec: str, cut_start: bool = False, cut_end: bool = False) -> str:
    if codec.startswith("utf-16"):
        if cut_start and len(raw) % 2:
            raw = raw[1:]              # a slice ending at the file's end: realign
        if codec == "utf-16" and not cut_start:
            return raw.decode("utf-16", "replace")
        return raw.decode("utf-16-le", "replace")
    if codec == "utf-8":
        raw = _trim_utf8_start(raw) if cut_start else raw
        raw = _trim_utf8_end(raw) if cut_end else raw
        return raw.decode("utf-8" if cut_start else "utf-8-sig", "replace")
    return raw.decode(codec, "replace")


def _decode_output(raw: bytes, fallback: str = "") -> str:
    """A whole child output as text, line endings as \\n (see _pick_codec)."""
    if not raw:
        return ""
    return _lf(_decode_with(raw, _pick_codec(raw, fallback=fallback)))


def _read_capped(path: Path, cap: int = OUTPUT_CAP_BYTES,
                 fallback: str = "") -> tuple[str, int, bool]:
    """(text, total bytes, truncated) for one output file: everything up to
    `cap`, else its first and last cap/2 bytes around a
    '... N bytes omitted ...' line — the head says how it started, the
    tail how it ended (usually where the error is)."""
    try:
        size = path.stat().st_size
    except OSError:
        return "", 0, False
    with open(path, "rb") as f:
        if size <= cap:
            return _decode_output(f.read(), fallback), size, False
        half = cap // 2
        head = f.read(half)
        f.seek(max(half, size - half))
        tail = f.read(half)
    codec = _pick_codec(head, tail, head_cut=True, tail_cut=True, fallback=fallback)
    omitted = size - len(head) - len(tail)
    return (_lf(_decode_with(head, codec, cut_end=True)) + f"\n... {omitted} bytes omitted ...\n"
            + _lf(_decode_with(tail, codec, cut_start=True)), size, True)


def _tail_lines(path: Path, n: int, cap: int = OUTPUT_CAP_BYTES) -> tuple[str, int, bool]:
    """(last n lines, total bytes, more_before) of an output file that may
    still be growing — at most `cap` bytes are read."""
    try:
        size = path.stat().st_size
    except OSError:
        return "", 0, False
    with open(path, "rb") as f:
        head = f.read(400)
        f.seek(max(0, size - cap))
        tail = f.read(cap)
    cut = size > cap
    codec = _pick_codec(head, tail, head_cut=size > len(head), tail_cut=cut)
    text = _lf(_decode_with(tail, codec, cut_start=cut))
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines[-n:]), size, cut or len(lines) > n


# --- run_process: a program, directly, no shell ----------------------------
_PROGRAM_EXTS = (".exe", ".com")
STDIN_CAP_BYTES = 10 * 1024 * 1024


def _not_a_program(path: str) -> VoiceKitError:
    """Why a non-.exe target is refused, with the explicit form that runs it."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".bat", ".cmd"):
        return VoiceKitError(
            f"'{os.path.basename(path)}' is a batch file, and run_process starts programs "
            f"directly — batch arguments go through cmd.exe's own parsing, which makes passing "
            f"them safely impossible to do for you (the 'BatBadBut' problem). Run it "
            f"explicitly: exe='cmd.exe', args=['/d', '/c', r'{path}', 'arg1', ...] — cmd.exe "
            f"then parses that line itself (& | < > ^ % are special to it), so keep arguments "
            f"plain or escape them for cmd.")
    if ext == ".ps1":
        return VoiceKitError(
            f"'{os.path.basename(path)}' is a PowerShell script. Run it explicitly: "
            f"exe='powershell.exe', args=['-NoProfile', '-NonInteractive', '-ExecutionPolicy', "
            f"'Bypass', '-File', r'{path}', 'arg1', ...].")
    if ext in (".py", ".pyw"):
        return VoiceKitError(
            f"'{os.path.basename(path)}' is a Python script. Run it with the interpreter: "
            f"exe='python' (or a full python.exe path), args=[r'{path}', 'arg1', ...].")
    if ext in (".vbs", ".js", ".wsf"):
        return VoiceKitError(
            f"'{os.path.basename(path)}' is a Windows Script Host file. Run it explicitly: "
            f"exe='cscript.exe', args=['//NoLogo', r'{path}', ...].")
    if ext == ".ahk":
        return VoiceKitError(
            f"'{os.path.basename(path)}' is an AutoHotkey script: run_automation runs a "
            f"VoiceKit macro, run_ahk_snippet runs code, or exe='{AHK_EXE}', args=['/ErrorStdOut', "
            f"r'{path}', ...] runs any script file.")
    return VoiceKitError(
        f"'{os.path.basename(path)}' isn't a program (.exe / .com). Run it with the program "
        f"that opens it, e.g. exe='<that program>', args=[r'{path}'].")


def _resolve_program(exe: str) -> str:
    """The full path of the program to start: a full path as given (the
    %USERPROFILE% / %TEMP% forms and privacy tokens expanded), or a bare name
    looked up on PATH like a shell would (shutil.which, PATHEXT included —
    so 'npm' finds npm.cmd and is refused with the explicit form)."""
    raw = (exe or "").strip().strip('"').strip()
    if not raw:
        raise VoiceKitError("exe is required: a program name on PATH ('python', 'git') or a "
                            "full path to an .exe.")
    if any(ch in raw for ch in "\r\n\0"):
        raise VoiceKitError("exe can't contain a line break.")
    raw = expand_user_paths(raw)
    if any(ch in raw for ch in "\\/:"):
        p = Path(raw)
        if not p.is_absolute():
            raise VoiceKitError(f"'{exe}' is a relative path — give a full path, or a bare "
                                f"program name to find on PATH.")
        if p.is_dir():
            raise VoiceKitError(f"'{exe}' is a folder, not a program.")
        if not p.is_file():
            if not p.suffix and p.with_name(p.name + ".exe").is_file():
                p = p.with_name(p.name + ".exe")
            else:
                raise VoiceKitError(f"'{exe}' doesn't exist (check the path; a masked path "
                                    f"is passed back exactly as a response showed it)."
                                    + _missing_hint(exe))
        path = str(p)
    else:
        found = shutil.which(raw)
        if not found:
            raise VoiceKitError(f"'{raw}' wasn't found on this PC's PATH. Give the full path "
                                f"to the .exe instead.")
        path = found
    if os.path.splitext(path)[1].lower() not in _PROGRAM_EXTS:
        raise _not_a_program(path)
    return path


def _child_env(env) -> dict:
    """The server's environment with `env` merged over it (names
    caseless, like Windows; a None value removes a variable), values
    expanded like every path a tool takes, and PYTHONIOENCODING=utf-8 +
    PYTHONUNBUFFERED=1 unless something already sets them (see below)."""
    merged = dict(os.environ)
    if env is not None:
        if not isinstance(env, dict):
            raise VoiceKitError("env is an object of NAME -> value strings.")
        for name, value in env.items():
            if not isinstance(name, str) or not name.strip() or "=" in name or "\0" in name:
                raise VoiceKitError(f"{name!r} isn't a valid environment variable name.")
            for old in [k for k in merged if k.upper() == name.upper()]:
                del merged[old]
            if value is None:
                continue
            if not isinstance(value, str) or "\0" in value:
                # The value is never echoed: env is where secrets go.
                raise VoiceKitError(f"env {name}: the value must be a string without NUL "
                                    f"characters.")
            merged[name] = expand_user_paths(value) or ""
    # Python defaults, unless the caller's env names the variable (even to
    # remove it) or the server's own environment already sets it:
    #  - PYTHONIOENCODING=utf-8: prints any character instead of dying with
    #    UnicodeEncodeError on a cp1252 file;
    #  - PYTHONUNBUFFERED=1: stdout to a FILE is block-buffered (~8 KB), so a
    #    running job's read_job tail stayed empty for the whole run and a
    #    timed-out run lost everything it had printed — a hard kill never
    #    flushes (found in review: an agent polling a 90 s job saw nothing).
    named = {k.upper() for k in (env or {})}
    for var, val in (("PYTHONIOENCODING", "utf-8"), ("PYTHONUNBUFFERED", "1")):
        if var not in named and not any(k.upper() == var for k in merged):
            merged[var] = val
    return merged


def _run_cwd(cwd) -> str | None:
    if cwd is None or not str(cwd).strip():
        return None
    c = expand_user_paths(str(cwd).strip().strip('"'))
    p = Path(c)
    if not p.is_absolute() or not p.is_dir():
        raise VoiceKitError(f"cwd '{cwd}' isn't an existing folder (give a full path)."
                            + (_missing_hint(cwd) if p.is_absolute() else ""))
    return str(p)


def run_process(exe: str, args: list | None = None, cwd: str | None = None,
                timeout_s: int | None = None, stdin: str | None = None,
                env: dict | None = None, background: bool = False) -> dict:
    """Run a program directly — no shell, no AutoHotkey, no quoting layers —
    and return its exit code, stdout and stderr (foreground), or start it as
    a background JOB and return its id at once (background=True).

    The feedback that asked for it: every 'run python' went through
    run_ahk_snippet as a cmd /c line inside an AHK string — two quoting
    languages deep — and cmd redirects to get the output back.

    `args` is an argv list (each entry exactly one argument; spaces, quotes
    and & need no escaping). exe/args/cwd/env values take the %USERPROFILE% /
    %TEMP% forms and privacy tokens a response showed. A .bat/.cmd/.ps1/.py
    target is refused with the explicit form that runs it. Runs hidden
    (CREATE_NO_WINDOW), stdin empty unless given, and in a job object: a
    foreground run that times out — or is cancelled — ends with its whole
    tree, and so does anything it leaves running when it exits (a
    foreground run owns its tree; start something meant to keep running
    with background=True). Foreground cwd defaults to %TEMP%, a background
    job's to its own folder."""
    tokens = _input_tokens(exe, args, cwd, env)
    path = _resolve_program(exe)
    # Multi-line arguments are fine for a program (python -c "<several
    # lines>"), but cmd.exe stops reading its command line at the first line
    # break, so for cmd they would be silently cut: refused there only.
    is_cmd = os.path.basename(path).lower() == "cmd.exe"
    try:
        argv = [expand_user_paths(a) for a in _run_args(args, line_breaks=not is_cmd)]
    except VoiceKitError as e:
        if "line break" not in str(e):
            raise
        raise VoiceKitError("cmd.exe stops reading its command line at the first line break, "
                            "so the rest would be silently dropped. Run the program directly "
                            "(exe='python', args=['-c', '<multi-line code>'] works), or write "
                            "a script file and pass its path.") from None
    cwd_ = _run_cwd(cwd)
    child_env = _child_env(env)
    if stdin is not None and not isinstance(stdin, str):
        raise VoiceKitError("stdin is text (it is sent as UTF-8).")
    stdin_bytes = stdin.encode("utf-8") if stdin else None
    if stdin_bytes and len(stdin_bytes) > STDIN_CAP_BYTES:
        raise VoiceKitError(f"stdin is over {STDIN_CAP_BYTES // (1024 * 1024)} MB — write it to "
                            f"a file and pass the path instead.")
    if background:
        try:
            return _start_job(path, argv, cwd_, child_env, stdin_bytes, timeout_s, tokens)
        except OSError as e:
            raise VoiceKitError(f"Couldn't start {os.path.basename(path)}: {e}") from None
    timeout, capped = _cap_timeout(timeout_s, 30, "use background=True and poll read_job")
    with tempfile.TemporaryDirectory(prefix="vk-run-", ignore_cleanup_errors=True) as d:
        out_p, err_p = Path(d) / "stdout.txt", Path(d) / "stderr.txt"
        in_p = None
        if stdin_bytes:
            in_p = Path(d) / "stdin.txt"
            in_p.write_bytes(stdin_bytes)
        run_dir = cwd_ or tempfile.gettempdir()
        try:
            r = _run_bounded([path, *argv], timeout, cwd=run_dir, env=child_env,
                             stdin_path=in_p, out_path=out_p, err_path=err_p,
                             label="run_process", leftovers="kill", tokens=tokens)
        except OSError as e:
            # e.g. "%1 is not a valid Win32 application" — say which program,
            # not "couldn't run AutoHotkey" (the generic OSError text).
            raise VoiceKitError(f"Couldn't start {os.path.basename(path)}: {e}") from None
        stdout, n_out, cut_out = _read_capped(out_p)
        stderr, n_err, cut_err = _read_capped(err_p)
    # stderr and killed only when there is something in them.
    # exe is the program as resolved (which one ran); the folder is the
    # caller's own cwd or the documented %TEMP% default, so not repeated.
    res = {"exe": path, "exit_code": r["exit_code"], "stdout": stdout,
           **({"stderr": stderr} if stderr else {}), "timed_out": r["timed_out"],
           **({"killed": r["killed"]} if r["killed"] else {}),
           "duration_s": r["duration_s"]}
    for key, n, cut in (("stdout", n_out, cut_out), ("stderr", n_err, cut_err)):
        if cut:
            res[f"{key}_truncated"] = (f"{n} bytes in all — the first and last "
                                       f"{OUTPUT_CAP_BYTES // 2048} KB are shown.")
    if capped:
        res["timeout_capped"] = capped
    if r["cancelled"]:
        res["cancelled"] = True
        res["note"] = "The request was cancelled, so the program and everything it started were ended."
    elif r["timed_out"]:
        res["note"] = (f"Killed after {timeout} s, with everything it had started (killed lists "
                       f"them). For longer work use background=True, then read_job.")
        if r["possibly_left_running"]:
            res["possibly_left_running"] = r["possibly_left_running"]
            res["note"] += " " + COM_STRAY_NOTE
    elif r["killed"]:
        res["note"] = (f"Exited with code {r['exit_code']} but left {len(r['killed'])} "
                       f"process(es) running; they were ended with it (a foreground run owns "
                       f"its whole tree — start something meant to keep running with "
                       f"background=True).")
    elif r["exit_code"]:
        res["note"] = f"Exited with code {r['exit_code']} — stderr usually says why."
    return res


# --- Background jobs ---------------------------------------------------------
# A VoiceKit "job" (not to be confused with the Windows job object it runs
# in): a run_process(background=True) child whose output goes to files in
# %TEMP%\VoiceKit\jobs\<id>\ (stdout.txt, stderr.txt, meta.json, and
# exit.json once it ends). Jobs are not tied to this server — no
# kill-on-close — so they survive a server restart; their tree stays
# killable through the job object this server holds, and after a restart
# through pid + creation time + taskkill /T.
JOBS_ROOT: Path | None = None           # tests retarget; None = %TEMP%\VoiceKit\jobs
JOB_DEFAULT_LIFETIME_S = 3600           # a background job's timeout_s when none is given
JOB_MAX_LIFETIME_S = 7 * 24 * 3600
JOB_KEEP_DAYS = 7                       # finished job folders older than this are pruned
JOB_KEEP_MAX = 50                       # ...and never more than this many folders kept
_JOB_ID_RE = re.compile(r"^j\d{8}-\d{6}-[0-9a-f]{4}$")
_JOBS: dict = {}                        # job id -> {tree, lock, stopped, released, ...}
_JOBS_LOCK = threading.Lock()


def _jobs_dir() -> Path:
    return Path(JOBS_ROOT) if JOBS_ROOT else Path(tempfile.gettempdir()) / "VoiceKit" / "jobs"


def _write_json(path: Path, obj: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_job_dir(kind: str = "process") -> tuple[str, Path]:
    """(id, folder) for a new record of `kind` in the jobs folder: lifetimes
    that ran out are enforced and old records pruned first, keeping room
    for this one among its own kind (_prune_jobs)."""
    _enforce_orphan_lifetimes()
    _prune_jobs(room_for=kind)
    root = _jobs_dir()
    root.mkdir(parents=True, exist_ok=True)
    while True:
        jid = f"j{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        d = root / jid
        try:
            d.mkdir()
            return jid, d
        except FileExistsError:
            continue


def _start_job(path: str, argv: list, cwd: str | None, env: dict, stdin_bytes: bytes | None,
               lifetime_s, tokens: tuple = (), meta_extra: dict | None = None,
               job: tuple | None = None) -> dict:
    """A background job (see the section comment). `job` is an (id, folder)
    from _new_job_dir when the caller had to write into the folder first (a
    test run's log, a snippet's script); meta_extra's `kind` says what it is."""
    lifetime = JOB_DEFAULT_LIFETIME_S if lifetime_s is None else max(0, _as_int(lifetime_s, 0))
    lifetime = min(lifetime, JOB_MAX_LIFETIME_S)
    jid, d = job or _new_job_dir((meta_extra or {}).get("kind", "process"))
    out_p, err_p = d / "stdout.txt", d / "stderr.txt"
    fin = None
    if stdin_bytes:
        (d / "stdin.txt").write_bytes(stdin_bytes)
        fin = open(d / "stdin.txt", "rb")
    try:
        with open(out_p, "wb") as fo, open(err_p, "wb") as fe:
            tree = _ProcTree([path, *argv], cwd=cwd or str(d), env=env, stdin=fin, stdout=fo,
                             stderr=fe, kill_on_close=False, breakaway=True, label=f"job {jid}")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    finally:
        if fin:
            fin.close()
    tree.tokens = tuple(tokens)
    # exe is the FULL path: the reply's path pass then sees (and masks) a
    # program that lives in a client folder; tokens are what its inputs
    # carried, re-expanded by every later read (_recall_tokens).
    # server_pid / server_created: the server whose watcher enforces the
    # lifetime; another server leaves the job alone while that one lives.
    meta = {"id": jid, "pid": tree.pid, "created": tree.created, "exe": path,
            "started": _now_text(), "started_epoch": time.time(), "lifetime_s": lifetime,
            "cwd": cwd or str(d), "tokens": list(tokens),
            "server_pid": os.getpid(), "server_created": _process_created(os.getpid())}
    meta.update(meta_extra or {})       # what started it (ensure_python_env: its env folder)
    _write_json(d / "meta.json", meta)
    entry = {"tree": tree, "lock": threading.RLock(), "stopped": False, "released": False,
             "dir": d, "t0": time.monotonic(), "lifetime": lifetime}
    with _JOBS_LOCK:
        _JOBS[jid] = entry
    threading.Thread(target=_watch_job, args=(jid, entry), daemon=True,
                     name=f"voicekit-job-{jid}").start()
    out = {"job_id": jid, "pid": tree.pid, "exe": path, "started": meta["started"],
           "lifetime_s": lifetime, "folder": str(d)}
    if not _same_path(meta["cwd"], d):
        out["cwd"] = meta["cwd"]              # said only when it isn't the job's folder
    out["note"] = (f"read_job('{jid}') shows its state and output; stop_job('{jid}') ends its "
                   f"tree. " + (f"Ended after {lifetime} s at the latest. " if lifetime else
                                "No time limit. ")
                   + "It outlives a server restart (its exit code then can't be known). "
                   + (_AWAKE_NOTE if lifetime else _AWAKE_NOTE_NO_LIMIT.format(jid=jid)))
    return out


# B9 (2026-12-23 feedback: a 20-minute job died when the laptop went to
# sleep). While a background job runs, its watcher thread asks Windows to
# keep the system awake: ES_CONTINUOUS | ES_SYSTEM_REQUIRED, released when
# the job ends (and by Windows when the thread or this server ends). Not
# ES_DISPLAY_REQUIRED (the screen may still turn off), and never for the
# user's own runs (_watch_run): their power settings decide. A closed lid
# or Start > Sleep still sleeps the PC.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_AWAKE_NOTE = "While it runs the PC doesn't go to sleep on its own (a closed lid still sleeps it)."
_AWAKE_NOTE_NO_LIMIT = ("The PC doesn't go to sleep on its own until it ends or stop_job('{jid}') "
                        "ends it (a closed lid still sleeps it).")


def _set_exec_state(flags: int) -> int:
    """kernel32 SetThreadExecutionState for the calling thread: the previous
    state, 0 when the call failed (a seam: tests record the calls)."""
    try:
        api = _jobapi()
        k, u32 = api["k"], api["ctypes"].c_uint32
        k.SetThreadExecutionState.restype = u32
        k.SetThreadExecutionState.argtypes = (u32,)
        return int(k.SetThreadExecutionState(flags) or 0)
    except Exception:           # noqa: BLE001 -- a courtesy: never fails a job
        return 0


def _watch_job(jid: str, entry: dict) -> None:
    """Record a background job's exit, and enforce its lifetime on the whole
    tree — descendants that outlive the main process included (they stay
    stoppable until they end or the lifetime does)."""
    tree, lifetime = entry["tree"], entry["lifetime"]
    deadline = entry["t0"] + lifetime if lifetime else None
    exit_p = entry["dir"] / "exit.json"
    entry["awake"] = _set_exec_state(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    held = [True]

    def wake_off():
        if held:
            held.clear()
            _set_exec_state(_ES_CONTINUOUS)      # this thread no longer holds the PC awake
    try:
        try:
            rc = tree.proc.wait(timeout=None if deadline is None
                                else max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            rc = None
        # The hold is for the job's MAIN program only: what it leaves
        # running (a Notepad, a dev server) may live for days, and must not
        # override the user's sleep setting all that time.
        wake_off()
        with entry["lock"]:
            if entry["stopped"]:
                return
            if rc is None:
                killed = tree.kill()
                entry["stopped"] = True
                _write_json(exit_p, {"state": "killed", "exit_code": None, "ended": _now_text(),
                                     "ended_epoch": time.time(), "killed": killed,
                                     "reason": f"Its lifetime ({lifetime} s) ran out, so it was "
                                               f"ended with everything it had started."})
                tree.release()
                entry["released"] = True
                return
            _write_json(exit_p, {"state": "exited", "exit_code": rc, "ended": _now_text(),
                                 "ended_epoch": time.time()})
        while True:
            with entry["lock"]:
                if entry["stopped"] or entry["released"]:
                    return
                rest = tree.processes()
                if not rest:
                    tree.release()
                    entry["released"] = True
                    return
                if deadline is not None and time.monotonic() >= deadline:
                    killed = tree.kill()
                    rec = _read_json(exit_p) or {}
                    rec["leftovers_killed"] = killed
                    _write_json(exit_p, rec)
                    tree.release()
                    entry["released"] = True
                    entry["stopped"] = True
                    return
            time.sleep(1.0)
    except Exception:               # noqa: BLE001 — a watcher must never take the server down
        pass
    finally:
        wake_off()


def _job_ids() -> list[str]:
    root = _jobs_dir()
    if not root.is_dir():
        return []
    return sorted((p.name for p in root.iterdir() if p.is_dir() and _JOB_ID_RE.match(p.name)),
                  reverse=True)


# How long past its lifetime a job another server started is left alone, so
# that server's own watcher (which ends the whole job object) acts first.
_JOB_ORPHAN_GRACE_S = 5


# The most one call spends ending such jobs (read_job, stop_job and a new
# job run it first); what is left is ended by the next call.
_JOB_ORPHAN_BUDGET_S = 4.0


def _filetime_stamp(ticks: int) -> str:
    """FILETIME ticks (UTC) -> local yyyyMMddHHmmss, the form a process scan's
    `started` has, so the two can be compared."""
    try:
        utc = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks // 10)
        return utc.astimezone().strftime("%Y%m%d%H%M%S")
    except (OverflowError, ValueError, OSError):
        return ""


def _end_exact_process(pid: int, created: int = 0, started: str = "",
                       wait_ms: int = 1000) -> bool:
    """End THAT process and no other: its creation time is read from the
    same handle that ends it, and must equal `created` (FILETIME ticks) or,
    for a process known only from a scan, `started` (yyyyMMddHHmmss) — so a
    pid reused by an unrelated program is left alone. True when this call
    ended it; False when it wasn't there any more, couldn't be identified,
    or couldn't be ended."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.GetProcessTimes.restype = wintypes.BOOL
    k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(ctypes.c_uint64),) * 4
    k.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    h = k.OpenProcess(_SYNCHRONIZE | _PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION,
                      False, int(pid))
    if not h:
        return False
    try:
        t = [ctypes.c_uint64() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return False
        if created:
            if t[0].value != created:
                return False            # the pid now belongs to another process
        elif not started or _filetime_stamp(t[0].value) != started[:14]:
            return False                # can't tell it is the same one: leave it
        if not k.TerminateProcess(h, 1):
            return False
        return k.WaitForSingleObject(h, max(0, int(wait_ms))) == 0
    finally:
        k.CloseHandle(h)


def _write_json_once(path: Path, obj: dict) -> bool:
    """Write a JSON record only if none is there yet (a record another server
    just wrote wins). The text goes to a temp file first and is linked into
    place, so a reader never sees half a record. False when one existed."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        except OSError:
            # No hard links on this volume: exclusive create instead.
            try:
                with open(path, "x", encoding="utf-8") as f:
                    f.write(json.dumps(obj, indent=1))
                return True
            except FileExistsError:
                return False
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _enforce_orphan_lifetimes() -> list[str]:
    """End background jobs whose lifetime ran out while no watcher was there
    to enforce it — the server that started them restarted (clients restart
    servers routinely), so a 1-hour job would otherwise run until someone
    called stop_job. Run lazily from read_job, stop_job and every new job.

    Only a job with no exit record, not started by this server, whose owning
    server (meta server_pid + server_created) is gone — a live owner's
    watcher enforces the lifetime itself, on its own monotonic clock —
    whose pid still runs THAT process (creation time recorded and matching),
    and whose started time + lifetime (+ a short grace) has passed by the
    wall clock, the only clock two servers share. It is ended from its pid
    and the descendants one process scan finds (each started after its
    parent; each ended only if its creation time still matches), never with
    taskkill /T, which follows parent-pid links a reused pid can fake. The
    reason is recorded unless an exit record appeared meanwhile. At most
    _JOB_ORPHAN_BUDGET_S per call. Returns the ids ended."""
    now = time.time()
    t0 = time.monotonic()
    ended = []
    for jid in _job_ids():
        if time.monotonic() - t0 > _JOB_ORPHAN_BUDGET_S:
            break
        if jid in _JOBS:
            continue
        d = _jobs_dir() / jid
        if (d / "exit.json").exists():
            continue
        meta = _read_json(d / "meta.json") or {}
        life = _as_int(meta.get("lifetime_s"), 0)
        start = meta.get("started_epoch")
        pid, created = _as_int(meta.get("pid")), _as_int(meta.get("created"))
        if (not life or not pid or not created or not isinstance(start, (int, float))
                or now < start + life + _JOB_ORPHAN_GRACE_S):
            continue
        owner = _as_int(meta.get("server_pid"))
        if owner and owner != os.getpid() and _same_process_alive(owner,
                                                                   meta.get("server_created")):
            continue
        if not _same_process_alive(pid, created):
            continue
        image = _image_name(pid)
        # The descendants first, from one scan (bounded short: this runs
        # inside another call), so they are known before the root goes.
        rows = _cim_processes(timeout_s=5)
        kids: dict = {}
        for r in rows:
            kids.setdefault(r["ppid"], []).append(r)
        root = next((r for r in rows if r["pid"] == pid), None)
        tree, todo, seen = [], ([root] if root else []), set()
        while todo:
            r = todo.pop(0)
            if r["pid"] in seen:
                continue
            seen.add(r["pid"])
            if r is not root:
                tree.append(r)
            todo += [c for c in kids.get(r["pid"], []) if c["started"] >= r["started"]]
        if (d / "exit.json").exists():
            continue                    # its owner recorded the end meanwhile
        killed = []
        if _end_exact_process(pid, created=created):
            killed.append({"pid": pid, "image": image})
        for r in tree:
            if _end_exact_process(r["pid"], started=r["started"], wait_ms=200):
                killed.append({"pid": r["pid"], "image": r["name"]})
        try:
            _write_json_once(d / "exit.json", {
                "state": "killed", "exit_code": None, "ended": _now_text(),
                "ended_epoch": time.time(), "killed": killed,
                "reason": f"Its lifetime ({life} s) ran out after the server that started it "
                          f"had restarted or stopped, so it was ended from its pid and the "
                          f"processes it started."})
        except OSError:
            pass
        ended.append(jid)
    return ended


# --- Run records (2026-12-23 field feedback) ----------------------------------
# Eighteen MCP launches in one session left nothing behind: no id, no line in
# the activity log, and a run that outlived its wait could be neither read nor
# stopped. Every MCP launch is now a RECORD in the jobs folder, next to the
# background jobs and read by the same read_job / stop_job:
#   kind 'process'    run_process(background=True), ensure_python_env (as before)
#   kind 'automation' run_automation / a loop / a batch (_launch_and_report), and
#                     a foreground test or dry run (a two-file record). The
#                     user's own automation is a plain process, NEVER in a
#                     Windows job object: it must outlive this server.
#   kind 'test_run'   run_automation(test/dry_run, background=True), a job
#   kind 'snippet'    run_ahk_snippet(background=True), a job
# A run's folder is its result channel: result.txt (VkResult), status.txt
# (VkStatus, one line), alerts.txt (VkAlert / VkFinish, JSON lines), stdout /
# stderr. A run the call waited out deletes them (the reply carried them);
# one that outlived its wait keeps them for read_job.
RUN_KEEP_MAX = 100                  # run records kept, apart from the 50 process jobs
_RUN_KINDS = ("automation", "test_run", "snippet")
_RUN_FILES = ("result.txt", "stdout.txt", "stderr.txt", "status.txt", "alerts.txt",
              "test-log.txt")
ALERT_CAP_RECORDS = 20              # VkAlert / VkFinish messages returned per run
ALERT_TEXT_CAP = 2000               # characters of one
# What stop_job never ends: an editor holding unsaved steps, VoiceKit itself.
_UNSTOPPABLE_SCRIPTS = ("workflowstudio.ahk", "voicekit.ahk", "voicekitlauncher.ahk")
_AHK_IMAGES = ("autohotkey64.exe", "autohotkey32.exe", "autohotkey.exe",
               "autohotkeyux.exe", "autohotkeyu64.exe", "autohotkeyu32.exe")
STOP_SCAN_S = 5                     # stop_job's process scan bound (reserved from grace_s)
EXIT_RECORD_GIVE_UP_S = 10.0        # an ended job with no exit.json by then reads 'exited'


def _job_meta(jid: str) -> dict:
    return _read_json(_jobs_dir() / jid / "meta.json") or {}


def _job_kind(meta: dict) -> str:
    k = str(meta.get("kind") or "process")
    return k if k in _RUN_KINDS else "process"


def _job_running(jid: str, meta: dict | None = None) -> bool:
    """True while the job's tree has anything running (main or leftovers);
    for an automation record, while its process runs."""
    entry = _JOBS.get(jid)
    if entry and entry.get("tree") is not None and not entry["released"]:
        return bool(entry["tree"].processes())
    if entry and entry.get("proc") is not None:
        return entry["proc"].poll() is None
    meta = _job_meta(jid) if meta is None else meta
    if _job_kind(meta) != "process" and (_jobs_dir() / jid / "exit.json").exists():
        return False
    return _same_process_alive(meta.get("pid"), meta.get("created"))


def _prune_jobs(keep: int = JOB_KEEP_MAX, room_for: str | None = None) -> None:
    """Finished job folders older than JOB_KEEP_DAYS go, and never more than
    `keep` process jobs and RUN_KEEP_MAX run records stay (oldest finished
    first; room_for keeps room in that kind's group for the one about to be
    made). A running job's folder is never touched."""
    ids = sorted(_job_ids())                       # oldest first (ids start with a stamp)
    metas = {j: _job_meta(j) for j in ids}
    finished = [j for j in ids if not _job_running(j, metas[j])]
    now = time.time()
    victims = set()
    for j in finished:
        d = _jobs_dir() / j
        try:
            newest = max((p.stat().st_mtime for p in d.iterdir() if p.is_file()),
                         default=d.stat().st_mtime)
        except OSError:
            continue
        if now - newest > JOB_KEEP_DAYS * 86400:
            victims.add(j)
    for is_proc, cap in ((True, keep), (False, RUN_KEEP_MAX)):
        group = {j for j in ids if (_job_kind(metas[j]) == "process") == is_proc}
        room = 1 if room_for and (_job_kind({"kind": room_for}) == "process") == is_proc else 0
        over = len(group - victims) - (cap - room)
        for j in finished:
            if over <= 0:
                break
            if j in group and j not in victims:
                victims.add(j)
                over -= 1
    for j in victims:
        shutil.rmtree(_jobs_dir() / j, ignore_errors=True)
        with _JOBS_LOCK:
            _JOBS.pop(j, None)


def _require_job(job_id) -> str:
    jid = str(job_id or "").strip()
    if not _JOB_ID_RE.match(jid) or not (_jobs_dir() / jid).is_dir():
        raise VoiceKitError(f"No job '{job_id}' — read_job() with no id lists the jobs this PC "
                            f"has (finished ones are kept {JOB_KEEP_DAYS} days).")
    return jid


def _handle_created(proc) -> int:
    """The creation time of a process this server started, read from the
    Popen's own handle (still valid after a quick exit), else by pid."""
    h = getattr(proc, "_handle", None)
    if h:
        try:
            api = _jobapi()
            ct = api["ctypes"]
            times = [ct.c_uint64() for _ in range(4)]
            if api["k"].GetProcessTimes(int(h), *[ct.byref(t) for t in times]):
                return int(times[0].value)
        except Exception:           # noqa: BLE001
            pass
    return _process_created(getattr(proc, "pid", 0))


def _record_run(jid: str, d: Path, proc, *, launched: str, base: str, mode: str,
                is_workflow: bool, since: str, file: str, cwd: str | None,
                tokens: tuple) -> dict:
    """meta.json for an automation run this server just started, its entry,
    the watcher that writes exit.json when it ends, and the activity line."""
    meta = {"id": jid, "kind": "automation", "name": launched, "mode": mode, "base": base,
            "is_workflow": bool(is_workflow), "since": since, "file": str(file),
            "pid": proc.pid, "created": _handle_created(proc), "started": _now_text(),
            "started_epoch": time.time(), "lifetime_s": 0, "cwd": cwd or "",
            "tokens": list(tokens), "server_pid": os.getpid(),
            "server_created": _process_created(os.getpid())}
    _write_json(d / "meta.json", meta)
    entry = {"proc": proc, "kind": "automation", "lock": threading.RLock(), "stopped": False,
             "released": True, "dir": d}
    with _JOBS_LOCK:
        _JOBS[jid] = entry
    threading.Thread(target=_watch_run, args=(jid, entry), daemon=True,
                     name=f"voicekit-run-{jid}").start()
    log(f"mcp run | {launched} | {mode} | {jid}")
    return entry


def _watch_run(jid: str, entry: dict) -> None:
    """Record how an automation run ended (exit.json, once). No lifetime and
    no tree: it is the user's automation, not this server's to end."""
    try:
        rc = entry["proc"].wait()
        with entry["lock"]:
            if not entry["stopped"]:
                _write_json_once(entry["dir"] / "exit.json",
                                 {"state": "exited", "exit_code": rc, "ended": _now_text(),
                                  "ended_epoch": time.time()})
    except Exception:               # noqa: BLE001 — a watcher must never take the server down
        pass


def _record_test_run(launched: str, base: str, mode: str, is_workflow: bool, since: str,
                     res: dict, tokens: tuple) -> None:
    """The two-file record a FOREGROUND test or dry run leaves (meta + how it
    ended): read_job() lists it beside the other launches. Its logs are gone
    already — the reply carried them."""
    try:
        jid, d = _new_job_dir("automation")
        dur = float(res.get("duration_s") or 0)
        _write_json(d / "meta.json", {
            "id": jid, "kind": "automation", "name": launched, "mode": mode, "base": base,
            "is_workflow": bool(is_workflow), "since": since, "pid": 0, "created": 0,
            "started": datetime.fromtimestamp(time.time() - dur).strftime("%Y-%m-%d %H:%M:%S"),
            "started_epoch": time.time() - dur, "lifetime_s": 0, "tokens": list(tokens)})
        state = ("cancelled" if res.get("cancelled") else
                 "killed" if res.get("timed_out") else "exited")
        _write_json(d / "exit.json", {"state": state, "exit_code": res.get("exit_code"),
                                      "ok": bool(res.get("ok")), "ended": _now_text(),
                                      "ended_epoch": time.time()})
        log(f"mcp run | {launched} | {mode} | {jid}")
    except OSError:
        pass


def _read_alerts(folder: Path, result: dict) -> None:
    """`alerts`: what the script raised with VkAlert / VkFinish on an MCP run
    (alerts.txt, one JSON object per line: {title, text[, final]}), capped."""
    vals, total = _read_json_lines(folder / "alerts.txt", ALERT_CAP_RECORDS)
    out = []
    for v in vals:
        if not isinstance(v, dict):
            v = {"text": str(v)}
        # Both capped (a title is a dialog's title: the dialog scan's cap).
        a = {"title": _cap_text(str(v.get("title", "")), _DIALOG_TEXT_CAP),
             "text": _cap_text(str(v.get("text", "")), ALERT_TEXT_CAP)}
        if not a["title"]:
            del a["title"]
        if v.get("final"):
            a["final"] = True
        out.append(a)
    if out:
        result["alerts"] = out
        if total > len(out):
            result["alerts_truncated"] = f"{total} in all — the first {len(out)} are shown."


def _run_live_fields(result: dict, folder: Path, pids: list, is_workflow: bool) -> None:
    """A run that is still going: its last VkStatus line, the alerts so far,
    and a dialog it sits on (only these pids' — never another program's)."""
    st = _status_line(folder / "status.txt")
    if st:
        result["status"] = st
    _read_alerts(folder, result)
    dialogs = _process_dialogs(pids)
    for dl in dialogs:
        dl.pop("pid", None)
        if is_workflow:
            # The engine's failure popup carries WfRunFail's LOCAL-only
            # detail (a filled-in value, a capture's stderr): `run` says
            # what failed.
            dl["text"] = _WITHHELD_TEXT
            dl.pop("failing_line", None)
    if len(dialogs) == 1:
        result["dialog"] = dialogs[0]
    elif dialogs:
        result["dialogs"] = dialogs


def _run_dialog_note(d: dict, jid: str) -> str:
    what = {"error": "an error dialog", "warning": "a warning dialog"}.get(d.get("kind"),
                                                                          "a dialog")
    return (f"It is waiting on {what} ({d.get('title') or 'untitled'!r}) on the user's screen "
            f"— a click there, or stop_job('{jid}'), ends it.")


def _job_status(jid: str, brief: bool = False) -> dict:
    """One job's state from its files plus, when this server started it, its
    live tree (or process). brief: the listing's cheap form (no dialog scan,
    no workflow record, no finished report)."""
    d = _jobs_dir() / jid
    meta = _job_meta(jid)
    _recall_tokens(meta.get("tokens"))
    kind = _job_kind(meta)
    ex = _read_json(d / "exit.json")
    entry = _JOBS.get(jid)
    if kind == "process":
        out: dict = {"job_id": jid, "exe": meta.get("exe", "?"), "pid": meta.get("pid"),
                     "started": meta.get("started", "")}
    else:
        out = {"job_id": jid, "kind": kind}
        if meta.get("name"):
            out["name"] = meta["name"]
        if meta.get("mode") and kind == "automation":
            out["mode"] = meta["mode"]
        if meta.get("pid"):
            out["pid"] = meta["pid"]
        out["started"] = meta.get("started", "")
    notes = []
    tree = entry.get("tree") if entry else None
    proc = entry.get("proc") if entry else None
    if tree is not None:
        main_running = tree.proc.poll() is None
        alive = [] if entry["released"] else tree.processes()
    elif proc is not None:
        main_running = proc.poll() is None
        alive = []
    else:
        main_running = (not (kind != "process" and ex)
                        and _same_process_alive(meta.get("pid"), meta.get("created")))
        alive = ([{"pid": meta.get("pid"), "image": os.path.basename(str(meta.get("exe", "?")))}]
                 if main_running and kind == "process" else [])
    t_start = meta.get("started_epoch")
    gave_up = False
    if not main_running and not ex and entry and not entry.get("stopped"):
        # Exited this instant: its watcher writes exit.json right after the
        # wait returns. Give it a moment — a report is made only from a
        # complete exit record (one cached without an exit code stayed
        # 'not ok' for good, review 2026-12-23). A watcher that never
        # writes it (a failed write) is given up on EXIT_RECORD_GIVE_UP_S
        # after the end was first seen: 'exited', never 'exiting' for good.
        seen = entry.setdefault("ended_seen", time.monotonic())
        deadline = min(time.monotonic() + 2.0, seen + EXIT_RECORD_GIVE_UP_S)
        while ex is None and time.monotonic() < deadline:
            time.sleep(0.05)
            ex = _read_json(d / "exit.json")
        gave_up = ex is None and time.monotonic() >= seen + EXIT_RECORD_GIVE_UP_S
    if main_running:
        out["state"] = "running"
        out["exit_code"] = None
        if not entry:
            notes.append("Started by an earlier run of this server: it is still running, but "
                         "its exit code won't be known (stop_job still ends it" +
                         ("; its lifetime limit is checked whenever read_job, stop_job or a "
                          "new job runs)." if kind != "automation" else ")."))
    elif ex:
        out["state"] = ex.get("state", "exited")
        out["exit_code"] = ex.get("exit_code")
        out["ended"] = ex.get("ended", "")
        if ex.get("reason"):
            notes.append(ex["reason"])
        for k in ("killed", "leftovers_killed", "left_running"):
            if ex.get(k):
                out[k] = ex[k]
        if "ok" in ex:
            out["ok"] = bool(ex["ok"])
    elif gave_up:
        # No exit record will come: the exit code from the process itself,
        # and no report (none is made without an exit record).
        p = tree.proc if tree is not None else proc
        out["state"] = "exited"
        out["exit_code"] = p.poll() if p is not None else None
        notes.append("Its exit record wasn't written, so only its exit code is known.")
    elif entry:
        # Still no exit record: it is ending now. Never a report (or an ok)
        # from half the facts.
        out["state"] = "exiting"
        out["exit_code"] = None
        notes.append("It is ending this instant; read_job again for how it ended.")
    else:
        out["state"] = "exited"
        out["exit_code"] = None
        notes.append("Its exit code is unknown — this server restarted while it ran, and only "
                     "the server that starts a job sees how it ends.")
    end = time.time() if main_running else (ex or {}).get("ended_epoch")
    if isinstance(t_start, (int, float)) and isinstance(end, (int, float)):
        out["duration_s"] = round(end - t_start, 1)
    rest = [p for p in alive if p.get("pid") != meta.get("pid")]
    if rest and not main_running:
        out["still_running"] = rest
        notes.append(f"The program exited but left {len(rest)} process(es) running "
                     f"(still_running); stop_job ends them.")
    # brief (the listing, a stop's state): no run fields at all. A finished
    # report is made only from a complete exit record (ex): without one the
    # exit code is unknown, and a report made then would be cached as not ok.
    if brief:
        pass
    elif kind == "automation":
        _automation_fields(out, d, meta, ex, main_running, brief, notes)
    elif kind == "test_run":
        if main_running:
            st = _status_line(d / "status.txt")
            if st:
                out["status"] = st
        elif ex:
            _finished_report(out, d, meta, ex, _background_test_report)
    elif kind == "snippet" and not main_running and ex:
        _finished_report(out, d, meta, ex, _background_snippet_report)
    if notes:
        out["note"] = " ".join(notes)
    return out


def _automation_fields(out: dict, d: Path, meta: dict, ex: dict | None, running: bool,
                       brief: bool, notes: list) -> None:
    """What an automation record adds: VkResult values, its status line and
    alerts, a dialog it waits on (while running), a workflow's own record."""
    vals, total = _read_json_lines(d / "result.txt", RESULT_CAP_RECORDS)
    if vals:
        out["result"] = vals
        if total > len(vals):
            out["result_truncated"] = f"{total} values in all — the first {len(vals)} are shown."
    is_wf = bool(meta.get("is_workflow"))
    if running and not brief:
        pid = _as_int(meta.get("pid"))
        pids = [p["pid"] for p in _tree_of(pid)] or [pid]
        _run_live_fields(out, d, pids, is_wf)
        dl = out.get("dialog") or (out.get("dialogs") or [None])[0]
        if dl:
            notes.append(_run_dialog_note(dl, out["job_id"]))
    else:
        # A waited run's status.txt is gone (its reply carried it): the
        # exit record keeps the line.
        st = _status_line(d / "status.txt")
        kept = (ex or {}).get("status")
        if not st and isinstance(kept, dict) and kept.get("text"):
            st = {"text": _cap_text(str(kept["text"]), ALERT_TEXT_CAP),
                  "when": str(kept.get("when", ""))}
            age = _age_seconds(st["when"])
            if age is not None:
                st["age_seconds"] = age
        if st:
            out["status"] = st
        _read_alerts(d, out)
    if is_wf and meta.get("base") and not brief:
        run = _run_report(str(meta["base"]), str(meta.get("since", "")))
        if run:
            out["run"] = run
            if run.get("outcome") != "running":
                out["ok"] = run["outcome"] == "ok"
        if (ex or {}).get("state") == "stopped" and (not run or run.get("outcome") == "running"):
            notes.append("Ended by stop_job before the engine recorded an outcome.")


def _finished_report(out: dict, d: Path, meta: dict, ex: dict | None, make) -> None:
    """A finished background test run's or snippet's report, made ONCE from
    its files (report.json), which then go: the report holds what they said."""
    rep = _read_json(d / "report.json")
    if rep is None:
        try:
            rep = make(d, meta, ex or {})
        except Exception as e:      # noqa: BLE001 — the state still reads
            out["note"] = f"Its report couldn't be read: {e}"
            return
        try:
            _write_json(d / "report.json", rep)
            for f in _RUN_FILES + ("snippet-out.txt", "snippet-err.txt", "snippet.ahk"):
                (d / f).unlink(missing_ok=True)
        except OSError:
            pass
    for k, v in rep.items():
        if k not in ("job_id", "pid", "started", "state"):
            out[k] = v


_LISTING_KEYS = ("job_id", "kind", "name", "exe", "mode", "state", "started", "pid")


def read_job(job_id: str | None = None, tail_lines: int = 50) -> dict:
    """A background job's or run record's state and the tail of its output —
    or, with no id, every job and run record this PC has (newest first)."""
    _enforce_orphan_lifetimes()
    if not str(job_id or "").strip():
        _prune_jobs()
        # Brief, newest first: what each one is and its state. Its values,
        # status line, alerts and output are in its own read_job, masked
        # there — a listing of up to 150 records must not carry them all
        # (one long status line made a listing 300,000 characters, and the
        # listing's text went out unmasked: review 2026-12-23).
        jobs = []
        for jid in _job_ids():
            st = _job_status(jid, brief=True)
            jobs.append({k: st[k] for k in _LISTING_KEYS if k in st})
        return ({"count": len(jobs), "jobs": jobs} if jobs else
                {"count": 0, "jobs": [], "note": "No background jobs."})
    jid = _require_job(job_id)
    n = max(1, min(_as_int(tail_lines, 50), 500))
    st = _job_status(jid)
    d = _jobs_dir() / jid
    process = _job_kind(_job_meta(jid)) == "process"
    streams = ["stdout", "stderr"]
    if not process and (d / "snippet-out.txt").exists():
        streams.insert(0, "output")         # running, or ended with no report made yet
    for stream in streams:
        f = d / ("snippet-out.txt" if stream == "output" else f"{stream}.txt")
        text, size, more = _tail_lines(f, n)
        if not process and not text:
            continue                    # a run's empty or finished stream: nothing to say
        st[f"{stream}_tail"] = text
        if process:
            st[f"{stream}_bytes"] = size
        if more:
            st[f"{stream}_more"] = f"Only the last {n} line(s) are shown (tail_lines)."
    st["folder"] = str(d)
    return st


def _ahk_main_windows(pid: int) -> list:
    """The hidden main window(s) ('AutoHotkey' class) of an AutoHotkey
    process, visible or not."""
    out: list = []
    try:
        api = _user32()
        u, ct, wt = api["u"], api["ctypes"], api["wintypes"]

        def on_top(h, _lp):
            p = wt.DWORD()
            u.GetWindowThreadProcessId(h, ct.byref(p))
            if p.value == pid and _win_class(h) == "AutoHotkey":
                out.append(h)
            return True
        u.EnumWindows(api["proto"](on_top), 0)
    except Exception:               # noqa: BLE001
        return []
    return out


def _post_close(pid: int) -> bool:
    """Ask an AutoHotkey script to exit the way closing it would: WM_CLOSE
    posted (never sent — a hung script must not hang this call) to its main
    window, which runs its OnExit (ExitReason 'Close'). True if posted."""
    hwnds = _ahk_main_windows(pid)
    if not hwnds:
        return False
    api = _user32()
    u, wt = api["u"], api["wintypes"]
    u.PostMessageW.restype = wt.BOOL
    u.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    return any(bool(u.PostMessageW(h, 0x0010, 0, 0)) for h in hwnds)


def _descendants(pid: int, created: int, rows: list, stop_at=None) -> list[dict]:
    """The processes `pid` (identified by its creation time) started, and
    theirs, from one scan: each child started after its parent, so a reused
    parent pid is never followed. Works after the root itself has gone.
    stop_at(row) true: that row is listed but what IT started is not walked."""
    kids: dict = {}
    for r in rows:
        kids.setdefault(r["ppid"], []).append(r)
    root = {"pid": pid, "started": _filetime_stamp(created) if created else ""}
    out, todo, seen = [], [root], set()
    while todo:
        r = todo.pop(0)
        if r["pid"] in seen:
            continue
        seen.add(r["pid"])
        if r is not root:
            out.append(r)
            if stop_at is not None and stop_at(r):
                continue
        todo += [c for c in kids.get(r["pid"], []) if r["started"] and
                 c["started"] >= r["started"] and c["pid"] != pid]
    return out


# stop_job on a run never ends these, wherever they sit in its tree (review
# 2026-12-23: Home's Edit opens the Studio as Home's child, and a reload from
# Home or New Automation starts the master as theirs, so stopping the run
# that opened Home killed the Studio's unsaved steps, or every hotkey): the
# Studio, the master, its launcher and watchdog, and VoiceKit's own windows.
# Told by the script a command line runs, never a window title.
_STOP_KEEP_SCRIPTS = frozenset(_UNSTOPPABLE_SCRIPTS + ("watchdog.ahk",)) | frozenset(
    f"{b}.ahk" for b in _DELETE_PROTECTED_LOWER)
_STOP_KEEP_VK = "VoiceKit's own script: never stopped from here."
_STOP_KEEP_OTHER = "Another run's script: stop_job on that run ends it."
_STOP_KEEP_UNKNOWN = ("Its script couldn't be told for certain from its command line, so it "
                      "isn't known to be this run's.")
_AHK_ARG_SWITCHES = ("/include", "/ilib")      # AutoHotkey switches that take a value


def _long_path(p: str) -> str:
    """p's long form (8.3 short names resolved); '' when it can't be had."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetLongPathNameW(p, buf, 1024)
        return buf.value if 0 < n < 1024 else ""
    except Exception:               # noqa: BLE001 — unknown, never a guess
        return ""


def _ahk_script_args(cmd: str) -> list[str]:
    """[script, its arguments...] from an AutoHotkey command line: after
    the exe (an unquoted exe path with spaces included) and its switches
    (/include and /iLib take a value), the script as its full long path.
    [] when the script can't be told for certain: no exe found, no script,
    a token ending in .exe, or one that names no existing .ahk file by a
    full path (a short name that won't resolve included)."""
    ms = list(re.finditer(r'"([^"]*)"|(\S+)', cmd or ""))
    toks = [m.group(1) if m.group(1) is not None else m.group(2) for m in ms]
    i = 0                                # the exe: tokens joined up to the first '.exe'
    while i < len(toks) and not " ".join(toks[:i + 1]).lower().endswith(".exe"):
        i += 1
    if i >= len(toks):
        return []
    if i and (any(m.group(1) is not None for m in ms[:i + 1]) or
              os.path.basename(" ".join(toks[:i + 1])).lower() not in _AHK_IMAGES):
        return []                        # an unquoted exe path that isn't plainly AutoHotkey's
    i += 1
    while i < len(toks) and toks[i].startswith("/"):
        i += 2 if toks[i].lower() in _AHK_ARG_SWITCHES else 1
    if i >= len(toks):
        return []
    script = toks[i].replace("/", "\\")
    if (not script.lower().endswith(".ahk") or not re.match(r"^(?:[A-Za-z]:\\|\\\\)", script)
            or not os.path.isfile(script)):
        return []
    long = _long_path(script)            # an 8.3 short name read as the file's own name
    if not long:
        return []
    return [long] + toks[i + 1:]


def _stop_keep_reason(row: dict, base: str, others: set) -> str:
    """Why stop_job leaves this AutoHotkey process of a run's tree running,
    '' when it is the run's own. `others`: (pid, started) of every other
    run record's process. A line that can't be read is unknown: left."""
    if (row["pid"], str(row.get("started", ""))[:14]) in others:
        return _STOP_KEEP_OTHER
    parts = _ahk_script_args(row.get("cmd") or "")
    if not parts:
        return _STOP_KEEP_UNKNOWN
    script = parts[0].replace("/", "\\").rsplit("\\", 1)[-1].lower()
    if script in _STOP_KEEP_SCRIPTS:
        return _STOP_KEEP_VK
    if script == "looprunner.ahk" and (len(parts) < 2 or not base
                                       or parts[1].lower() != base.lower()):
        return _STOP_KEEP_OTHER         # a loop of another workflow
    return ""


def _other_run_roots(jid: str) -> set:
    """(pid, started stamp) of every run record's process but `jid`'s."""
    out = set()
    for j in _job_ids():
        if j == jid:
            continue
        m = _job_meta(j)
        pid, created = _as_int(m.get("pid")), _as_int(m.get("created"))
        if _job_kind(m) != "process" and pid and created:
            out.add((pid, _filetime_stamp(created)))
    return out


def _stop_run(jid: str, d: Path, meta: dict, entry: dict | None, grace_s) -> dict:
    """stop_job for an automation record: THAT process (pid + creation time —
    a reused pid is never touched), asked to close first when grace_s > 0,
    then ended with the AutoHotkey processes it started. Anything else it
    started (an Excel, a Notepad the user may now be working in) is
    reported as left_running, never ended."""
    name = str(meta.get("name") or jid)
    if Path(str(meta.get("file", ""))).name.lower() in _UNSTOPPABLE_SCRIPTS:
        raise VoiceKitError(f"'{name}' isn't stopped from here: Workflow Studio may hold unsaved "
                            f"recorded steps and VoiceKit itself runs every hotkey. Ask the user "
                            f"to close it.")
    pid, created = _as_int(meta.get("pid")), _as_int(meta.get("created"))
    out: dict = {"job_id": jid}
    alive = bool(pid and created) and _same_process_alive(pid, created)
    if entry and entry.get("proc") is not None:
        alive = alive and entry["proc"].poll() is None
    if not alive:
        out["stopped"] = False
        out["state"] = _job_status(jid, brief=True)["state"]
        out["note"] = ("Nothing to stop — it had already finished (read_job shows how it ended)."
                       if pid and created else
                       "Nothing to stop: this record names no process that can be identified.")
        return out
    # Who it started first (one bounded scan), while the root still runs.
    grace, capped = _cap_wait(grace_s, "grace_s", 0, "call stop_job again",
                              reserve=STOP_SCAN_S + 5)
    if capped:
        out["grace_capped"] = capped
    rows = _cim_processes(timeout_s=STOP_SCAN_S)
    # Only the run's OWN AutoHotkey scripts are ended: one that runs the
    # Studio, the master or a VoiceKit window, another run's, or one whose
    # script can't be told for certain is left running with its reason, and what
    # it started is not walked (it is that process's, not the run's).
    keep: dict = {}
    base = str(meta.get("base") or "")
    others = _other_run_roots(jid) if not _scan_failed(rows) else set()

    def kept(r):
        if r["name"].lower() not in _AHK_IMAGES:
            return False
        why = _stop_keep_reason(r, base, others)
        if why:
            keep[r["pid"]] = why
        return bool(why)
    kids = _descendants(pid, created, rows, stop_at=kept) if not _scan_failed(rows) else []
    lock = entry["lock"] if entry else threading.RLock()
    with lock:
        if entry:
            entry["stopped"] = True       # its watcher writes no 'exited' over this
        closed = False
        if grace and _post_close(pid):
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline and _same_process_alive(pid, created):
                time.sleep(0.1)
            closed = not _same_process_alive(pid, created)
        image = _image_name(pid)
        killed, left = [], []
        if not closed and _end_exact_process(pid, created=created, wait_ms=5000):
            killed.append({"pid": pid, "image": image})
        for r in kids:
            if r["name"].lower() == "conhost.exe":
                continue
            if r["pid"] in keep:
                if _pid_image(r["pid"]) is not None:
                    left.append({"pid": r["pid"], "image": r["name"], "reason": keep[r["pid"]]})
            elif r["name"].lower() in _AHK_IMAGES:
                if _end_exact_process(r["pid"], started=r["started"], wait_ms=500):
                    killed.append({"pid": r["pid"], "image": r["name"]})
            elif _pid_image(r["pid"]) is not None:
                left.append({"pid": r["pid"], "image": r["name"]})
        # Stopped only if the run's own process is really gone: a record
        # that said 'stopped' over a live one was read as finished (and
        # could be pruned) after a restart.
        ended = closed or bool(killed and killed[0]["pid"] == pid) or \
            not _same_process_alive(pid, created)
        if ended:
            rc = entry["proc"].poll() if entry and entry.get("proc") is not None else None
            rec = {"state": "stopped", "exit_code": rc, "ended": _now_text(),
                   "ended_epoch": time.time(), "killed": killed,
                   "reason": "Stopped by stop_job" + (" (it closed when asked)." if closed
                                                      else ".")}
            if left:
                rec["left_running"] = left
            try:
                _write_json(d / "exit.json", rec)
            except OSError:
                pass
        elif entry:
            entry["stopped"] = False      # its watcher records the end when it comes
    n_kept = sum(1 for p in left if "reason" in p)
    n_other = len(left) - n_kept
    if not ended:
        log(f"stop run | {name} | {jid} | still running")
        out["stopped"] = False
        out["state"] = "running"
        out["still_running"] = [{"pid": pid, "image": image}]
        if killed:
            out["killed"] = killed
        if left:
            out["left_running"] = left
        out["note"] = ("It couldn't be ended (Windows refused, or it didn't exit in time) and is "
                       "still running" + (f"; {len(killed)} process(es) it started were ended"
                                          if killed else "") +
                       f". Try stop_job('{jid}') again, or ask the user to close it.")
        return out
    how = "closed" if closed else "ended"
    log(f"stop run | {name} | {jid} | {how}" + (f" | left {len(left)}" if left else ""))
    out["stopped"] = True
    if closed:
        out["closed"] = True
    if killed:
        out["killed"] = killed
    if left:
        out["left_running"] = left
    out["state"] = "stopped"
    bits = ["Closed when asked (its OnExit ran)." if closed else
            f"Stopped; {len(killed)} process(es) ended."]
    if closed and killed:
        bits.append(f"{len(killed)} AutoHotkey process(es) it started were ended.")
    if n_kept:
        bits.append(f"{n_kept} AutoHotkey script(s) it started that aren't the run's own were "
                    f"left running (left_running says why).")
    if n_other:
        bits.append(f"{n_other} other program(s) it started were left running (left_running): "
                    f"they may be windows the user now works in — end one only if it is the "
                    f"run's, with run_process('taskkill', ['/PID', '<pid>']).")
    out["note"] = " ".join(bits)
    return out


def stop_job(job_id: str, grace_s: int = 0) -> dict:
    """End a background job and everything it started; report what was
    killed. grace_s first waits that long for it to finish on its own. For
    an automation run: see _stop_run."""
    jid = _require_job(job_id)
    _enforce_orphan_lifetimes()
    d = _jobs_dir() / jid
    exit_p = d / "exit.json"
    meta = _job_meta(jid)
    _recall_tokens(meta.get("tokens"))
    entry = _JOBS.get(jid)
    if _job_kind(meta) == "automation":
        return _stop_run(jid, d, meta, entry, grace_s)
    grace, capped = _cap_wait(grace_s, "grace_s", 0, "call stop_job again")
    out: dict = {"job_id": jid}
    restart_note = ""
    if capped:
        out["grace_capped"] = capped
    if entry:
        tree = entry["tree"]
        if grace and tree.proc.poll() is None:
            try:
                tree.proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                pass
        with entry["lock"]:
            was_running = tree.proc.poll() is None
            killed = [] if entry["released"] else tree.kill()
            entry["stopped"] = True
            tree.release()
            entry["released"] = True
            if was_running:
                _write_json(exit_p, {"state": "stopped", "exit_code": None, "ended": _now_text(),
                                     "ended_epoch": time.time(), "killed": killed,
                                     "reason": "Stopped by stop_job."})
            elif killed:
                rec = _read_json(exit_p) or {"state": "exited", "exit_code": tree.proc.poll()}
                rec["leftovers_killed"] = killed
                _write_json(exit_p, rec)
    else:
        was_running = _same_process_alive(meta.get("pid"), meta.get("created"))
        killed = []
        if was_running:
            pid = int(meta["pid"])
            killed = [{"pid": pid, "image": _image_name(pid)}]
            _kill_tree(pid)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and _pid_image(pid) is not None:
                time.sleep(0.05)
            _write_json(exit_p, {"state": "stopped", "exit_code": None, "ended": _now_text(),
                                 "ended_epoch": time.time(), "killed": killed,
                                 "reason": "Stopped by stop_job after a server restart "
                                           "(taskkill /T from its pid)."})
            restart_note = (" It was started by an earlier run of this server, so it was "
                            "ended with taskkill /T from its pid: processes it started that "
                            "had already outlived their own parent can't be traced.")
    out["stopped"] = bool(was_running or killed)
    if killed:                                   # only when something was ended
        out["killed"] = killed
    out["state"] = _job_status(jid, brief=True)["state"]
    if not out["stopped"]:
        out["note"] = "Nothing to stop — it had already finished (read_job shows how it ended)."
    elif was_running:
        out["note"] = f"Stopped; {len(killed)} process(es) ended." + restart_note
    else:
        out["note"] = (f"It had already exited; {len(killed)} process(es) it left running were "
                       f"ended.")
    return out


# --- ensure_python_env: Python packages a module can use ----------------------
# 2026-10-14 feedback ("Karbon File"): a body's combined-PDF step needed
# pypdf, and the agent hand-built a venv under tools\ rather than touch
# VoiceKit's own Python. This makes that the supported way: one virtual
# environment per name at <root>\tools\python\<env>\, made from the BASE
# interpreter of the server's own Python (never a pip install into
# mcp\.venv — the server's dependencies are not a module's to change), and
# a body finds it with VkPythonExe(env) in lib\_Common.ahk (the same path,
# the same name sanitizing). Every child — the check, venv creation, pip —
# is a _ProcTree: the checks run bounded (_run_bounded); the install runs
# as a background JOB the call waits on up to max_wait_s(), so a slow
# download carries on (read_job / stop_job) instead of being killed
# half-installed, and a cancelled call stops it.
PYENV_LIFETIME_S = 1800          # an install job is ended after this at the latest
PYENV_CHECK_TIMEOUT_S = 15
PYENV_MAX_PACKAGES = 30
_PYENV_STRIP_RE = re.compile(r"[^\w\-.]", re.ASCII)      # = VkPythonExe's sanitize
_PYREQ_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_PYREQ_VER = r"(?:~=|===|==|!=|<=|>=|<|>)[ \t]*[A-Za-z0-9.*+!_-]+"
# A requirement spec, and nothing else a pip argument could be: a name,
# optional [extras], optional comma-separated version specifiers. No URL
# ('@' / '://'), no path, no marker (';'), no option ('-...').
_PYREQ_RE = re.compile(
    rf"^{_PYREQ_NAME}"
    rf"(?:[ \t]*\[[ \t]*{_PYREQ_NAME}(?:[ \t]*,[ \t]*{_PYREQ_NAME})*[ \t]*\])?"
    rf"(?:[ \t]*{_PYREQ_VER}(?:[ \t]*,[ \t]*{_PYREQ_VER})*)?$")
# pip takes a "name" ending in an archive extension as a FILE to install
# (its ARCHIVE_EXTENSIONS; review 2026-10-14: 'evil.whl' passed _PYREQ_RE
# and pip's parser said "looks like a filename"), so such a name is refused.
_PYREQ_ARCHIVE_RE = re.compile(
    r"\.(?:whl|zip|tar|tar\.gz|tgz|tar\.bz2|tbz|tar\.xz|txz|tlz|tar\.lz|tar\.lzma)$",
    re.IGNORECASE)
_PYENV_JOBS: dict = {}           # env folder key -> job id of an install still running
_PYENV_LOCK = threading.Lock()

# Run by the ENV's python (-I): which requested specs are satisfied, read
# from the installed metadata with pip's own vendored 'packaging'. An extra
# counts only when the dependencies it adds are installed too.
_PYENV_CHECK = r'''
import json, sys
from importlib import metadata
try:
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name
except Exception:
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

def version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None

def satisfied(req, depth=0):
    v = version(req.name)
    if v is None or (req.specifier and not req.specifier.contains(v, prereleases=True)):
        return False, v
    if req.extras and depth < 3:
        for dep in metadata.requires(req.name) or []:
            d = Requirement(dep)
            if d.marker is None or d.marker.evaluate({"extra": ""}):
                continue
            if any(d.marker.evaluate({"extra": e}) for e in req.extras):
                if not satisfied(d, depth + 1)[0]:
                    return False, v
    return True, v

out = {}
for spec in sys.argv[1:]:
    req = Requirement(spec)
    ok, v = satisfied(req)
    out[spec] = {"name": canonicalize_name(req.name), "version": v, "satisfied": ok}
print(json.dumps({"python": sys.version.split()[0], "packages": out}))
'''

# Run by the BASE interpreter (-I) as the install job: make the environment
# when it is missing, then pip install the specs into IT (its own python
# -m pip, so nothing can land in another environment).
_PYENV_DRIVER = r'''
import os, subprocess, sys, venv
env_dir, args = sys.argv[1], sys.argv[2:]
py = os.path.join(env_dir, "Scripts", "python.exe")
if not os.path.isfile(py):
    print("Creating the environment " + env_dir, flush=True)
    venv.EnvBuilder(with_pip=True).create(env_dir)
upgrade = args[:1] == ["--upgrade"]
specs = args[1:] if upgrade else args
if specs:
    cmd = [py, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
           "--prefer-binary"] + (["--upgrade"] if upgrade else []) + specs
    print("pip install " + " ".join(specs), flush=True)
    sys.exit(subprocess.call(cmd))
'''


def _pyenv_name(env) -> str:
    """The environment's folder name: [A-Za-z0-9_.-] only — what
    VkPythonExe(env) derives from the same text, so a body asking for the
    name it was told finds this folder."""
    name = _PYENV_STRIP_RE.sub("", str(env or "").strip())
    if not name or set(name) <= {"."}:
        raise VoiceKitError("env is a short name made of letters, digits, '_', '-' and '.' "
                            "(e.g. 'pdf') — it names the folder tools\\python\\<env>.")
    if len(name) > 64:
        raise VoiceKitError("env is at most 64 characters.")
    return name


def _pyenv_new_name(env) -> str:
    """The name ensure_python_env makes an environment under: exactly what
    was asked for, or a plain refusal — never cleaned into another name, so
    a typo ('../x') creates nothing. Letters, digits, '_', '-' and '.', not
    starting with a dot, no '..'. Any name that passes is one _pyenv_name
    (and so VkPythonExe) leaves unchanged, so the mirrored pair still
    agrees on every folder this makes."""
    s = str(env if env is not None else "").strip()
    if s and (_PYENV_STRIP_RE.search(s) or s.startswith(".") or ".." in s):
        raise VoiceKitError(
            f"'{s[:64]}' can't be an env name: use letters, digits, '_', '-' and '.' only, "
            f"not starting with a dot and without '..' (e.g. 'pdf') — it names the folder "
            f"tools\\python\\<env>. Nothing was created.")
    return _pyenv_name(s)


def _pyenv_dir(name: str) -> Path:
    return REPO_ROOT / "tools" / "python" / name


def _pyenv_specs(packages) -> list[str]:
    """The requirement specs, validated: plain names with optional [extras]
    and version specifiers. Everything else pip accepts — a URL, a path, a
    VCS link, an option — is refused: this tool installs from the package
    index, nothing more."""
    if packages is None:
        return []
    if isinstance(packages, str):
        packages = [packages]
    if not isinstance(packages, (list, tuple)):
        raise VoiceKitError("packages is a list of requirement specs, e.g. ['pypdf', "
                            "'openpyxl>=3.1'].")
    if len(packages) > PYENV_MAX_PACKAGES:
        raise VoiceKitError(f"At most {PYENV_MAX_PACKAGES} packages per call.")
    out: list[str] = []
    for p in packages:
        s = str(p if p is not None else "").strip()
        if not s:
            continue
        if s.startswith("-"):
            raise VoiceKitError(f"'{s}' looks like a pip option — only package specs are "
                                f"taken ('name', 'name[extra]', 'name>=1.2').")
        name_part = re.match(_PYREQ_NAME, s)
        if (len(s) > 120 or not _PYREQ_RE.match(s)
                or (name_part and _PYREQ_ARCHIVE_RE.search(name_part.group(0)))):
            raise VoiceKitError(
                f"'{s[:120]}' isn't a plain package spec. Allowed: a name from the package "
                f"index with optional [extras] and version specifiers — 'pypdf', "
                f"'pypdf==5.1.0', 'requests[socks]>=2.31,<3'. URLs, file paths, archive "
                f"file names (.whl, .zip, .tar.gz), VCS links and environment markers are "
                f"refused.")
        s = re.sub(r"[ \t]+", "", s)
        if s.lower() not in (o.lower() for o in out):
            out.append(s)
    return out


def _base_python() -> str:
    """The interpreter the server's own Python was made from — never the
    server's venv python itself (sys._base_executable; measured 2026-10-14:
    from mcp\\.venv it is the base install's python.exe)."""
    import sys
    for cand in (getattr(sys, "_base_executable", ""), str(Path(sys.base_prefix) / "python.exe"),
                 sys.executable):
        if cand and Path(cand).is_file():
            return str(cand)
    raise VoiceKitError("Couldn't find the Python interpreter this server runs on.")


def _pyenv_check_s() -> int:
    """How long one package check may take: PYENV_CHECK_TIMEOUT_S, but at
    most a third of max_wait_s(), so a call's check + install wait + check
    stays inside the cap whatever [MCP] MaxWaitSeconds says (code review
    2026-10-14: two fixed 15 s checks around a wait floored at 1 s ran a call
    to ~31 s under a 10 s cap)."""
    return max(1, min(PYENV_CHECK_TIMEOUT_S, max_wait_s() // 3))


def _pyenv_check(py: Path, specs: list[str], timeout_s: int | None = None) -> dict:
    """{python, packages: {spec: {name, version, satisfied}}} from the env."""
    with tempfile.TemporaryDirectory(prefix="vk-pyenv-", ignore_cleanup_errors=True) as d:
        so, se = Path(d) / "out.txt", Path(d) / "err.txt"
        r = _run_bounded([str(py), "-I", "-c", _PYENV_CHECK, *specs],
                         timeout_s or _pyenv_check_s(),
                         cwd=d, out_path=so, err_path=se, env=_pyenv_child_env(),
                         label="ensure_python_env check")
        if r["cancelled"]:
            raise VoiceKitError("The request was cancelled.")
        text = so.read_bytes().decode("utf-8", "replace").strip()
        if r["exit_code"] != 0 or not text:
            err = se.read_bytes().decode("utf-8", "replace").strip()[-600:]
            raise VoiceKitError(
                f"Couldn't read what is installed in {py.parent.parent} "
                + ("(the check timed out)" if r["timed_out"] else f"(exit {r['exit_code']})")
                + (f": {err}" if err else "") + " — a broken environment can be deleted "
                  "(its folder) and made again with ensure_python_env.")
        try:
            return json.loads(text.splitlines()[-1])
        except ValueError:
            raise VoiceKitError(f"The environment check printed something unexpected: "
                                f"{text[-300:]}") from None


def _pyenv_child_env() -> dict:
    """The server's environment minus whatever would point a child at
    ANOTHER Python (the server's own venv above all)."""
    return _child_env({"PYTHONPATH": None, "PYTHONHOME": None, "VIRTUAL_ENV": None,
                       "PYTHONSTARTUP": None, "PIP_REQUIRE_VIRTUALENV": None,
                       "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"})


def _pyenv_usage(name: str, py: Path) -> str:
    return (f'py := VkPythonExe("{name}")   ; "" when the environment is missing\n'
            f'if (py = "")\n'
            f'    throw Error("Python environment \'{name}\' is missing - run '
            f'ensure_python_env")\n'
            f'code := RunWait(\'"\' py \'" "\' A_ScriptDir \'\\..\\..\\tools\\my_script.py" '
            f'"\' inFile \'"\', , "Hide")')


def ensure_python_env(env: str, packages: list | None = None, upgrade: bool = False,
                      wait_s: int | None = None) -> dict:
    """Make sure the virtual environment <root>\\tools\\python\\<env>\\ exists
    and has the given packages; return its python path, the installed
    versions of the requested packages, and how a body uses it.

    Read-only when the environment already satisfies every spec (and
    upgrade is False): one bounded check, no pip. Otherwise one background
    job creates the environment if needed and runs pip install; the call
    waits for it up to the cap and, if it is still going, returns its
    job_id (read_job / stop_job) instead of killing a half-done install."""
    t0 = time.monotonic()
    name = _pyenv_new_name(env)
    specs = _pyenv_specs(packages)
    env_dir = _pyenv_dir(name)
    py = env_dir / "Scripts" / "python.exe"
    out: dict = {"env": name, "folder": str(env_dir), "python": str(py)}
    # One decision at a time: two calls for one environment must not both
    # start a pip (the lock is held through the check and the job's start,
    # never through the wait).
    with _PYENV_LOCK:
        done, jid, wait, capped = _pyenv_start(out, name, specs, env_dir, py, upgrade,
                                               wait_s, t0)
    if done is not None:
        return done
    return _await_python_env(out, name, specs, env_dir, py, jid, wait, capped)


def _pyenv_start(out, name, specs, env_dir, py, upgrade, wait_s, t0) -> tuple:
    """(final answer, None, 0, '') when there is nothing to install (or an
    install is already running), else (None, job id, seconds to wait, cap
    note) for the job it started. Called under _PYENV_LOCK."""
    running = _PYENV_JOBS.get(_path_key(env_dir))
    if running and not _job_running(running):
        _PYENV_JOBS.pop(_path_key(env_dir), None)
        running = None
    if not running:
        running = _pyenv_job_on_disk(env_dir)
    if running:
        out.update(ok=False, state="installing", job_id=running,
                   note=(f"Job {running} is still setting this environment up. read_job("
                         f"'{running}') shows its progress; call ensure_python_env again once "
                         f"it has exited (then it only checks)."))
        return out, None, 0, ""
    check_s = _pyenv_check_s()
    if py.is_file() and not upgrade:
        check = _pyenv_check(py, specs, check_s)
        if all(v.get("satisfied") for v in check["packages"].values()):
            return _pyenv_report(out, name, py, specs, check, changed=False), None, 0, ""
    # Something to do: one job makes the environment (if missing) and installs.
    # The WHOLE call stays inside max_wait_s(): the wait is what is left after
    # the time already spent (the check above) and the check that follows it;
    # unset or 0 = as long as that allows. It may be 0 — the job is then
    # handed back at once.
    longer = "it carries on as a background job — poll read_job, then call again"
    left = max(0, int(max_wait_s() - (time.monotonic() - t0)) - check_s)
    if _as_int(wait_s, 0) > 0:
        wait, capped = _cap_wait(wait_s, "wait_s", 0, longer, reserve=check_s)
        wait = min(wait, left)
    else:
        wait, capped = left, ""
    argv = ["-I", "-c", _PYENV_DRIVER, str(env_dir)] + (["--upgrade"] if upgrade else []) + specs
    env_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        job = _start_job(_base_python(), argv, str(env_dir.parent), _pyenv_child_env(), None,
                         PYENV_LIFETIME_S, meta_extra={"pyenv": _path_key(env_dir)})
    except OSError as e:
        raise VoiceKitError(f"Couldn't start Python to set up the environment: {e}") from None
    _PYENV_JOBS[_path_key(env_dir)] = job["job_id"]
    return None, job["job_id"], wait, capped


def _pyenv_job_on_disk(env_dir: Path) -> str:
    """The id of a still-running install job for this environment that THIS
    server's memory doesn't know — one started before a server restart, or
    by another server instance (a second MCP client): jobs outlive both
    (review 2026-10-14: a second pip would otherwise start into the same
    folder). Read from the job's meta.json ('pyenv'); '' when there is none."""
    key = _path_key(env_dir)
    for jid in _job_ids():
        meta = _read_json(_jobs_dir() / jid / "meta.json") or {}
        if meta.get("pyenv") == key and _job_running(jid):
            return jid
    return ""


def _await_python_env(out, name, specs, env_dir, py, jid, wait, capped) -> dict:
    """Wait (up to `wait` s) for the install job, then report what is there."""
    entry = _JOBS.get(jid)
    deadline = time.monotonic() + wait
    rc = None
    while entry is not None:
        rc = entry["tree"].proc.poll()
        if rc is not None or time.monotonic() >= deadline:
            break
        if request_cancelled():
            stop_job(jid)
            with _PYENV_LOCK:
                _PYENV_JOBS.pop(_path_key(env_dir), None)
            raise VoiceKitError("The request was cancelled, so the install job was stopped.")
        try:
            entry["tree"].proc.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            pass
    if capped:
        out["wait_capped"] = capped
    if rc is None:
        out.update(ok=False, state="installing", job_id=jid,
                   note=(f"Still installing after {wait} s; it carries on as background job "
                         f"{jid}. read_job('{jid}') shows pip's progress and stop_job('{jid}') "
                         f"cancels it. Call ensure_python_env again with the same arguments "
                         f"once it has exited — then it only checks."))
        return out
    with _PYENV_LOCK:
        _PYENV_JOBS.pop(_path_key(env_dir), None)
    d = _jobs_dir() / jid
    tail = "\n".join(t for t in (_tail_lines(d / "stdout.txt", 25)[0],
                                 _tail_lines(d / "stderr.txt", 25)[0]) if t)
    if rc != 0 or not py.is_file():
        out.update(ok=False, state="failed", exit_code=rc, job_id=jid, output_tail=tail,
                   note=("Setting up the environment failed — output_tail is the end of "
                         "pip's output (a misspelt package, no network, or a package with no "
                         "build for this Python are the usual causes). Nothing else changed."))
        if py.is_file():
            out["installed"] = _pyenv_installed(_pyenv_check(py, specs))
        return out
    check = _pyenv_check(py, specs)
    rep = _pyenv_report(out, name, py, specs, check, changed=True)
    rep["job_id"] = jid
    if tail and not rep["ok"]:
        rep["output_tail"] = tail
    return rep


def _pyenv_installed(check: dict) -> list[str]:
    return [f"{v['name']}=={v['version']}" for v in check.get("packages", {}).values()
            if v.get("version")]


def _pyenv_report(out: dict, name: str, py: Path, specs: list, check: dict,
                  changed: bool) -> dict:
    missing = [s for s, v in check.get("packages", {}).items() if not v.get("satisfied")]
    out.update(ok=not missing, state="ready" if not missing else "incomplete",
               changed=changed, python_version=check.get("python", ""),
               installed=_pyenv_installed(check))
    if changed:
        # The usage code once, when the environment is made or changed — a
        # repeat call is a check, and its caller already has it.
        out["how_to_use"] = _pyenv_usage(name, py)
    if missing:
        out["missing"] = missing
        out["note"] = (f"pip finished, but {', '.join(missing)} still isn't satisfied — "
                       f"check the spelling and version, or call again with upgrade=True.")
    elif changed:
        out["note"] = (f"Set up: a body runs this environment's python through "
                       f"VkPythonExe(\"{name}\") (lib\\_Common.ahk; \"\" when it is missing) — "
                       f"see how_to_use. To try a script from here: run_process(exe='{py}', "
                       f"args=[...]).")
    else:
        out["note"] = (f"Already in place (nothing was run but a check). A body runs it with "
                       f"VkPythonExe(\"{name}\"); run_process(exe=python) tries a script.")
    return out


# --- list_processes ----------------------------------------------------------
def _voicekit_tags(rows: list) -> dict:
    """pid -> what VoiceKit knows the process to be."""
    tags: dict = {}
    me = os.getpid()
    py = [{"pid": r["pid"], "ppid": r["ppid"], "cmd": r["cmd"], "started": r["started"]}
          for r in rows if r["name"].lower().startswith("python")]
    for s in _mcp_server_processes(py):
        t = "this MCP server" if s["this_server"] else "VoiceKit MCP server (other instance)"
        for pid in s["pids"]:
            tags[pid] = t
    tags[me] = "this MCP server"
    ahk = os.path.basename(AHK_EXE).lower()
    root = re.escape(str(REPO_ROOT))
    for r in rows:
        if r["name"].lower() != ahk:
            continue
        c = r["cmd"]
        if _script_matches(c, "VoiceKit.ahk"):
            t = "VoiceKit master"
        elif _script_matches(c, "VoiceKitLauncher.ahk"):
            t = "VoiceKit launcher"
        elif _script_matches(c, "lib\\Watchdog.ahk"):
            t = "VoiceKit watchdog"
        elif _script_matches(c, "lib\\LoopRunner.ahk"):
            m = re.search(r'(?i)\\lib\\LoopRunner\.ahk"?\s+"?([^"\s]+)', c)
            t = f"loop {space_out(m.group(1))}" if m else "loop"
        elif _script_matches(c, "mcp\\uia_probe.ahk"):
            t = "UIA probe (inspect_focus / dump_uia_tree)"
        else:
            m = re.search(root + r"\\hotkeys\\bodies\\([^\\/:*?\"<>|]+)\.body\.ahk", c, re.I)
            m2 = re.search(root + r"\\macros\\([^\\/:*?\"<>|]+)\.ahk", c, re.I)
            if m:
                t = f"module body {space_out(m.group(1))}"
            elif m2:
                t = f"macro {space_out(m2.group(1))}"
            else:
                continue
        tags[r["pid"]] = t
    with _LIVE_LOCK:
        live = list(_LIVE.values())
    for t in live:
        for pid in t.pids():
            tags[pid] = t.label or "bounded run"
    for jid in _job_ids():
        entry = _JOBS.get(jid)
        if entry and entry.get("tree") is not None and not entry["released"]:
            for pid in entry["tree"].pids():
                tags[pid] = f"job {jid}"
        elif not entry or entry.get("proc") is not None:
            meta = _job_meta(jid)
            if (entry or _job_kind(meta) == "process" or not (_jobs_dir() / jid /
                                                              "exit.json").exists()) and \
                    _same_process_alive(meta.get("pid"), meta.get("created")):
                pid = int(meta["pid"])
                # An MCP launch of an automation: 'macro <name> (job <id>)'.
                tags[pid] = (f"{tags[pid]} (job {jid})" if pid in tags and
                             _job_kind(meta) == "automation" else f"job {jid}")
    for r in rows:
        if r["ppid"] == me and r["pid"] not in tags:
            tags[r["pid"]] = "started by this MCP server"
    return tags


def list_processes(name: str | None = None, include_command_line: bool | None = None,
                   max_rows: int = 50) -> dict:
    """VoiceKit's own processes — this server, other server instances, the
    master, module bodies, macros, loops, snippets, run_process runs and
    background jobs, tagged in `voicekit` — and, when `name` is given, every
    other process whose image name contains it. Each row: pid, parent pid,
    image, start time, and the command line: by default (None) only on
    VoiceKit's own rows, True on every row, False on none. A full listing of
    every process ran to about 60K characters, so the others are only
    counted unless `name` asks for them. One process scan (_cim_processes)."""
    rows = _cim_processes()
    if not rows:
        raise VoiceKitError("Couldn't list processes (the PowerShell process query failed).")
    tags = _voicekit_tags(rows)
    # A command line can carry a name that came in as a token (an argument,
    # a cwd): re-expand what every launch this server knows of carried, so
    # the answer masks those names (over-masking an unrelated row is safe).
    with _LIVE_LOCK:
        known = [t.tokens for t in _LIVE.values()] + list(_LAUNCH_TOKENS.values())
    known += [e["tree"].tokens for e in list(_JOBS.values()) if e.get("tree") is not None]
    for jid in _job_ids():
        known.append((_read_json(_jobs_dir() / jid / "meta.json") or {}).get("tokens") or ())
    for toks in known:
        _recall_tokens(toks)
    needle = (name or "").strip().lower()
    if needle:
        hits = [r for r in rows if needle in r["name"].lower()]
    else:
        hits = [r for r in rows if r["pid"] in tags]
    others = 0 if needle else len(rows) - len(hits)
    hits.sort(key=lambda r: (0 if r["pid"] in tags else 1, r["name"].lower(), r["pid"]))
    cap = max(1, min(_as_int(max_rows, 50), 2000))
    procs = []
    for r in hits[:cap]:
        e = {"pid": r["pid"], "ppid": r["ppid"], "image": r["name"],
             "started": _stamp_text(r["started"])}
        if include_command_line or (include_command_line is None and r["pid"] in tags):
            c = r["cmd"]
            e["command_line"] = c if len(c) <= 2000 else c[:2000] + " ..."
        if r["pid"] in tags:
            e["voicekit"] = tags[r["pid"]]
        procs.append(e)
    out = {"processes": procs, "matched": len(hits), "shown": len(procs),
           "this_server_pid": os.getpid()}
    notes = []
    if len(hits) > cap:
        notes.append(f"{len(hits) - cap} more not shown (raise max_rows, or narrow with name=).")
    if others:
        out["others_not_listed"] = others
        notes.append(f"Only VoiceKit's own processes are listed; {others} other(s) are not — "
                     f"pass name= (part of an image name, e.g. 'excel') to list those.")
    if any(p["image"].lower().startswith("python") for p in procs):
        # The trap behind this tool: a ProcessExist("python.exe") check
        # matched VoiceKit's own server.
        notes.append("python.exe includes this MCP server: track your program by its pid or "
                     "read_job, never a bare image-name match like ProcessExist('python.exe').")
    if notes:
        out["note"] = " ".join(notes)
    return out


# --- run_ahk_snippet(include_module=...): a module's definitions only --------
# 2026-10-14 feedback ("Karbon File"): to try ONE function of a 1,500-line
# body read-only, the agent FileRead the body, cut it at a comment marker,
# wrote a temp file and #Included that — about 15 times. Including the whole
# body would run its startup code (BodySingleInstance, then the automation
# itself, on the user's live page), so there is deliberately no such mode:
# include_module always includes the DEFINITIONS (functions and classes) and
# blanks everything else, line for line, so an error's line number is the
# real file's. The scanner below reads AutoHotkey v2 well enough for real
# module code — quoted strings with backtick escapes, ';' comments (at a
# line start or after whitespace), /* */ blocks, continuation sections,
# bracket continuation, leading-operator continuation lines, fat-arrow
# one-liners, hotkeys/hotstrings with braced blocks — and the tests in
# test_conformance.py (test_snippet_module_definitions_*) pin each shape.
_SNIP_DEF_START_RE = re.compile(r"^[ \t]*([A-Za-z_]\w*)\(")
_SNIP_CLASS_RE = re.compile(r"^[ \t]*class[ \t]+([A-Za-z_]\w*)\b", re.IGNORECASE)
# :options:abbreviation::replacement
_SNIP_HOTSTRING_RE = re.compile(r"^[ \t]*:([^:\r\n]*):(.+?)::(.*)$")
# KeyName:: / ~^!a:: / a & b:: / F1 up:: — no quote, paren or space in the key
_SNIP_HOTKEY_RE = re.compile(
    r"^[ \t]*([^\s:\"'(][^\s\"'(]*?(?:[ \t]+&[ \t]+[^\s\"'(]+?)?(?:[ \t]+up)?)::(.*)$",
    re.IGNORECASE)
_SNIP_DIRECTIVE_RE = re.compile(r"^[ \t]*#([A-Za-z]\w*)")
_SNIP_LABEL_RE = re.compile(r"^[ \t]*[A-Za-z_]\w*:[ \t]*(?:[ \t];.*)?$")
# A line that continues the one above (v2: it starts with ',' or an
# expression operator other than ++ / --). Hotkeys and hotstrings are ruled
# out before this is asked; '/*' / '*/' are comment markers, not operators.
_SNIP_CONT_LINE_RE = re.compile(
    r"^(?:,|\.(?![.=])|\+(?!\+)|-(?!-)|\*(?!/)|/(?!\*)|&&|\|\||\?\?|\?|:(?!:)|==?|<|>|!=|"
    r"~=|&|\||\^|(?:and|or|is|in|contains)\b)", re.IGNORECASE)
_SNIP_ASSIGN_RE = re.compile(
    r"(?<![\w.%])([A-Za-z_]\w*)[ \t]*(?::=|\+=|-=|\*=|//=|/=|\.=|\|=|&=|\^=|>>>=|>>=|<<=|\?\?=)")
_SNIP_MAX_NAMES = 200       # functions / classes / unset globals listed in the reply


def _ahk_scan(code: str, quote: str = "") -> tuple[int, str, int]:
    """(bracket depth change, quote still open at the end, '{' opened) for
    one line of AutoHotkey code: quotes with '`' escapes, a ';' comment at
    the start or after whitespace ends the line. `quote` is a string carried
    open from the line above (it continues into a continuation section)."""
    depth = opened = 0
    j = 0
    while j < len(code):
        ch = code[j]
        if quote:
            if ch == "`":
                j += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ";" and (j == 0 or code[j - 1] in " \t"):
            break
        elif ch in "([{":
            depth += 1
            opened += ch == "{"
        elif ch in ")]}":
            depth -= 1
        j += 1
    return depth, quote, opened


def _ahk_code_only(code: str) -> str:
    """One line with its quoted strings emptied and its comment cut — what
    the assignment scan reads, so a ':=' inside a string never counts."""
    out, quote, j = [], "", 0
    while j < len(code):
        ch = code[j]
        if quote:
            if ch == "`":
                j += 2
                continue
            if ch == quote:
                quote = ""
                out.append(ch)
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif ch == ";" and (j == 0 or code[j - 1] in " \t"):
            break
        else:
            out.append(ch)
        j += 1
    return "".join(out)


def _ahk_is_cont_section(line: str) -> bool:
    """A continuation section opens with a line starting '(' that has no ')'
    on it (a line like '(a + b).Call()' is an expression)."""
    s = line.strip()
    return s.startswith("(") and ")" not in s


def _ahk_is_hotkey_line(s: str) -> bool:
    return bool(_SNIP_HOTSTRING_RE.match(s) or
                (not s.startswith(":") and _SNIP_HOTKEY_RE.match(s)))


def _ahk_next_code_line(lines: list, k: int) -> int:
    """Index of the first line after k that isn't blank or a ';' comment, or -1."""
    for j in range(k + 1, len(lines)):
        s = lines[j].strip()
        if s and not s.startswith(";"):
            return j
    return -1


def _ahk_def_kind(lines: list, i: int):
    """(kind, last line, code after the parameter list) when lines[i] starts
    a function definition — kind 'braced' or 'arrow' — else None (a call).
    The parameter list may wrap; the '{' may sit on a later line."""
    m = _SNIP_DEF_START_RE.match(lines[i])
    if not m or m.group(1).lower() in _AHK_KEYWORDS:
        return None
    depth, quote, k = 0, "", i
    line = lines[i].rstrip("\r")
    j = m.end() - 1
    while True:
        if j >= len(line):
            if quote or k - i >= _DEF_MAX_SIG_LINES or k + 1 >= len(lines):
                return None
            k += 1
            line, j = lines[k].rstrip("\r"), 0
            continue
        ch = line[j]
        if quote:
            if ch == "`":
                j += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ";" and (j == 0 or line[j - 1] in " \t"):
            j = len(line)
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        j += 1
    rest = line[j + 1:]
    head = _ahk_strip_comment(rest).strip()
    if head.startswith("=>"):
        return "arrow", k, rest
    if head.startswith("{"):
        return "braced", k, rest
    if head == "":
        nxt = _ahk_next_code_line(lines, k)
        if nxt >= 0 and lines[nxt].strip().startswith("{"):
            return "braced", k, rest
    return None


def _ahk_definitions_only(text: str) -> dict:
    """A module's source with ONLY its function and class definitions left:
    every other line — top-level statements (blocks included), hotkeys and
    hotstrings with their blocks, labels, directives — becomes an empty line,
    so the copy has the same line numbers as the file. #Include lines are
    left as written and listed in `includes` (line indexes) for the caller
    to resolve. Returns {lines, functions [(name, line)], classes [(name,
    line)], includes, dropped (code lines blanked), assigned (names
    top-level code assigns, in order)}."""
    lines = text.split("\n")
    n = len(lines)
    out = [""] * n
    functions: list = []
    classes: list = []
    includes: list = []
    assigned: list = []
    comment_idx: set = set()
    cont_idx: set = set()  # continuation-section lines (opener, text, closer)
    hotkey_idx: set = set()    # hotkey / hotstring lines (their '::' part)
    mode = None            # None (between statements) | "def" | "top"
    top_kind = ""          # "stmt" | "hotkey" (a hotkey's block is a function: locals)
    depth, quote = 0, ""
    in_block = in_cont = False
    awaiting = False       # a definition whose '{' is still to come
    arrow = False
    need_more = False      # 'F() =>' with its expression on the next code line
    hotkey_pending = False

    def note_assignments(code: str) -> None:
        c = _ahk_code_only(code)
        g = re.match(r"^[ \t]*global[ \t]+(.*)$", c, re.IGNORECASE)
        names = []
        if g:
            names += re.findall(r"(?:^|,)[ \t]*([A-Za-z_]\w*)", g.group(1))
        names += _SNIP_ASSIGN_RE.findall(c)
        f = re.match(r"^[ \t]*for[ \t]+([\w \t,]+?)[ \t]+in\b", c, re.IGNORECASE)
        if f:
            names += re.findall(r"[A-Za-z_]\w*", f.group(1))
        for nm in names:
            if nm.lower() not in _AHK_KEYWORDS and nm not in assigned:
                assigned.append(nm)

    def ends_here(i: int) -> bool:
        nonlocal quote, depth, awaiting, need_more
        if need_more:
            return False
        nxt = _ahk_next_code_line(lines, i)
        nline = lines[nxt] if nxt >= 0 else ""
        if quote:
            if nxt >= 0 and _ahk_is_cont_section(nline):
                return False            # the string goes on in a continuation section
            quote = ""                  # unterminated: AutoHotkey refuses it anyway
        if awaiting:
            if nxt >= 0 and nline.strip().startswith("{"):
                return False
            awaiting = False            # no '{' coming after all: don't swallow the file
        if depth > 0:
            return False
        depth = 0
        if mode == "def" and not arrow:
            return True                 # a braced body closed
        if nxt >= 0:
            s = nline.strip()
            if _ahk_is_cont_section(nline):
                return False
            if not _ahk_is_hotkey_line(s) and _SNIP_CONT_LINE_RE.match(s):
                return False
        return True

    i = 0
    while i < n:
        raw = lines[i]
        line = raw.rstrip("\r")
        s = line.strip()
        keep = mode == "def"
        if in_block:
            if keep:
                out[i] = raw
            comment_idx.add(i)
            if s.startswith("*/") or s.endswith("*/"):
                in_block = False
            i += 1
            continue
        if in_cont:
            if keep:
                out[i] = raw
            cont_idx.add(i)
            if s.startswith(")"):
                in_cont = False
                d, quote, opened = _ahk_scan(line[line.index(")") + 1:], quote)
                depth += d
                if opened:
                    awaiting = False
                if mode and ends_here(i):
                    mode, arrow = None, False
            i += 1
            continue
        if not quote and s.startswith("/*"):
            if keep:
                out[i] = raw
            comment_idx.add(i)
            in_block = not (len(s) >= 4 and s.endswith("*/"))
            i += 1
            continue
        if _ahk_is_cont_section(line):
            if keep:
                out[i] = raw
            cont_idx.add(i)
            in_cont = True
            if mode is None:            # a section with nothing before it (a hotstring's text)
                mode, top_kind = "top", "stmt"
                hotkey_pending = False
            i += 1
            continue

        if mode is None:
            if not s or s.startswith(";"):
                i += 1
                continue
            hs = _SNIP_HOTSTRING_RE.match(line)
            hk = None if s.startswith(":") else _SNIP_HOTKEY_RE.match(line)
            if hs or hk:
                hotkey_idx.add(i)
                if hs:
                    act = _ahk_strip_comment(hs.group(3)).strip()
                    literal = "x" not in hs.group(1).lower()   # replacement TEXT, not code
                else:
                    act = _ahk_strip_comment(hk.group(2)).strip()
                    literal = bool(re.fullmatch(r"[^\s(\"'{]+", act))   # a remap: a::b
                if act == "":
                    hotkey_pending = True       # its '{' block (or a stacked hotkey) follows
                    i += 1
                    continue
                hotkey_pending = False
                if literal:
                    i += 1
                    continue
                mode, top_kind = "top", "hotkey"
                depth, quote, _o = _ahk_scan(act, "")
                if ends_here(i):
                    mode = None
                i += 1
                continue
            dm = _SNIP_DIRECTIVE_RE.match(line)
            if dm:
                hotkey_pending = False
                if dm.group(1).lower() in ("include", "includeagain"):
                    out[i] = raw
                    includes.append(i)
                i += 1
                continue
            if _SNIP_LABEL_RE.match(line) and not s.lower().startswith(("default:", "case ")):
                i += 1
                continue
            cm = _SNIP_CLASS_RE.match(line)
            if cm:
                hotkey_pending = False
                classes.append((cm.group(1), i + 1))
                mode, arrow, awaiting = "def", False, True
                depth, quote, opened = _ahk_scan(line, "")
                if opened:
                    awaiting = False
                out[i] = raw
                if ends_here(i):
                    mode = None
                i += 1
                continue
            dk = _ahk_def_kind(lines, i)
            if dk:
                hotkey_pending = False
                kind, last, rest = dk
                functions.append((_SNIP_DEF_START_RE.match(line).group(1), i + 1))
                for j in range(i, last + 1):
                    out[j] = lines[j]
                mode, arrow = "def", kind == "arrow"
                body = rest.lstrip()
                if arrow:
                    body = body[2:]
                depth, quote, opened = _ahk_scan(body, "")
                awaiting = (not arrow) and not opened
                # 'F(x) =>' with the expression on the next line: that line
                # belongs to the definition whatever it starts with.
                need_more = arrow and not _ahk_strip_comment(body).strip()
                if ends_here(last):
                    mode, arrow = None, False
                i = last + 1
                continue
            # Anything else is a top-level statement: blanked to its end.
            mode = "top"
            top_kind = "hotkey" if hotkey_pending and s.startswith("{") else "stmt"
            hotkey_pending = False
            if top_kind == "stmt":
                note_assignments(line)
            depth, quote, opened = _ahk_scan(line, "")
            if ends_here(i):
                mode = None
            i += 1
            continue

        # Inside a definition (kept) or a top-level statement (blanked).
        if keep:
            out[i] = raw
        elif top_kind == "stmt" and s and not s.startswith(";"):
            note_assignments(line)
        if s and not s.startswith(";"):
            d, quote, opened = _ahk_scan(line, quote)
            depth += d
            need_more = False
            if opened:
                awaiting = False
            if ends_here(i):
                mode, arrow = None, False
        i += 1

    defined = {nm.lower() for nm, _ in functions + classes}
    dropped = sum(1 for j in range(n)
                  if not out[j] and lines[j].strip() and j not in comment_idx
                  and not lines[j].strip().startswith(";"))
    return {"lines": out, "functions": functions, "classes": classes,
            "includes": includes, "dropped": dropped,
            "assigned": [a for a in assigned if a.lower() not in defined],
            "comment_idx": comment_idx, "cont_idx": cont_idx, "hotkey_idx": hotkey_idx}


def _path_key(p) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def _include_chain_files(roots) -> set:
    """Every file the given scripts pull in through #Include, themselves
    included, as _path_key()s."""
    seen: set = set()
    todo = [Path(r) for r in roots]
    while todo and len(seen) < 64:
        f = todo.pop(0)
        k = _path_key(f)
        if k in seen:
            continue
        seen.add(k)
        for spec in _ahk_file_defs(f)[1]:
            t = _resolve_include(spec, f, f)
            if t is not None:
                todo.append(t)
    return seen


# The script's own built-in variables. In the snippet they would name the
# snippet's temp files, so a module function that builds a path from them
# (a client-folder list next to the body, a tools\*.py) quietly read the
# wrong folder, and a helper #Including "%A_ScriptDir%\..." failed to load
# (review of the 2026-10-14 build, measured). The copies get the REAL
# values instead: as string literals in code, as text in a directive.
_SCRIPT_VARS = ("A_ScriptDir", "A_ScriptFullPath", "A_ScriptName", "A_LineFile")
_SCRIPT_VAR_RE = re.compile(r"(?<![\w.&%])A_(?:ScriptDir|ScriptFullPath|ScriptName|LineFile)\b",
                            re.IGNORECASE)
_SCRIPT_VAR_PCT_RE = re.compile(r"%(A_(?:ScriptDir|ScriptFullPath|ScriptName|LineFile))%",
                                re.IGNORECASE)
_SNIP_WORD_RE = re.compile(r"\w+")


def _ahk_subst_script_vars(line: str, values: dict) -> tuple[str, list]:
    """(line, names replaced) with every A_ScriptDir-type variable in CODE
    replaced by values[name.lower()] (an AutoHotkey string literal). Quoted
    strings, a ';' comment, a property (obj.A_ScriptDir), a reference
    (&A_ScriptDir), a double-deref (%...%) and an object-literal key
    ({A_ScriptDir: 1}) are left alone."""
    out, names, quote, j, n = [], [], "", 0, len(line)
    while j < n:
        ch = line[j]
        if quote:
            if ch == "`":
                out.append(line[j:j + 2])
                j += 2
                continue
            if ch == quote:
                quote = ""
            out.append(ch)
            j += 1
            continue
        if ch in "\"'":
            quote = ch
        elif ch == ";" and (j == 0 or line[j - 1] in " \t"):
            out.append(line[j:])
            break
        elif ch.isalnum() or ch == "_":
            w = _SNIP_WORD_RE.match(line, j).group(0)
            lw = w.lower()
            if lw in values and not (j and line[j - 1] in ".&%"):
                prev = line[:j].rstrip()[-1:]
                nxt = line[j + len(w):].lstrip()
                if not (prev in ("{", ",") and nxt.startswith(":") and not nxt.startswith(":=")):
                    out.append(values[lw])
                    names.append(w)
                    j += len(w)
                    continue
            out.append(w)
            j += len(w)
            continue
        out.append(ch)
        j += 1
    return "".join(out), names


def _ahk_script_var_mentions(line: str) -> int:
    return len(_SCRIPT_VAR_RE.findall(_ahk_code_only(line)))


def _ahk_static_inits(lines: list, skip: set) -> list:
    """[(class, line)] for every class-level `static x := ...` / `static
    __New(` in kept class code — AutoHotkey runs those when the script LOADS
    (measured by the 2026-10-14 review: an unreferenced class's static
    initializer still ran), so 'definitions only' doesn't mean 'nothing
    ran'. Static LOCALS inside a method run at its first call and aren't
    listed."""
    found, stack, names = [], [], []
    pending = ""
    for i, raw in enumerate(lines):
        if not raw.strip() or i in skip:
            continue
        code = _ahk_code_only(raw.rstrip("\r"))
        cm = _SNIP_CLASS_RE.match(code)
        if stack and stack[-1] == "class" and re.match(
                r"^[ \t]*static[ \t]+(?:[A-Za-z_]\w*[ \t]*:=|__New[ \t]*\()", code, re.I):
            found.append((names[-1] if names else "?", i + 1))
        if cm:
            pending = cm.group(1)
        for ch in code:
            if ch == "{":
                if pending:
                    stack.append("class")
                    names.append(pending)
                    pending = ""
                else:
                    stack.append("other")
            elif ch == "}" and stack:
                if stack.pop() == "class" and names:
                    names.pop()
    return found


def _snip_include_spec(raw: str, cur: Path, inc_dir: Path, ctx: dict) -> dict:
    """One #Include line resolved the way AutoHotkey would for the REAL
    script: {kind: 'lib' | 'unresolved' | 'raw' | 'dir' | 'file', path, again,
    star_i, spec, script_var}. %A_LineFile% is `cur`; %A_ScriptDir% /
    %A_ScriptFullPath% / %A_ScriptName% the real script's; a relative path
    is taken from inc_dir. Another variable (%A_AppData%...) means the same
    in the snippet, so that line is kept as written ('raw')."""
    line = raw.rstrip("\r")
    m = _AHK_INCLUDE_RE.match(line)
    if not m:
        return {"kind": "unresolved", "spec": line.strip()}
    spec = m.group(1).strip()
    r = {"spec": spec,
         "again": bool(re.match(r"^[ \t]*#IncludeAgain\b", line, re.IGNORECASE)),
         "star_i": bool(re.search(r"#Include(?:Again)?[ \t]+\*i[ \t]", line, re.IGNORECASE)),
         "script_var": bool(re.search(r"%A_Script(?:Dir|FullPath|Name)%", spec, re.I))}
    if spec.startswith("<"):                        # a function library: AutoHotkey finds it
        return dict(r, kind="lib")
    vals = {"a_linefile": str(cur), "a_scriptdir": str(ctx["script_dir"]),
            "a_scriptfullpath": str(ctx["script_full"]),
            "a_scriptname": ctx["script_full"].name}
    s = _SCRIPT_VAR_PCT_RE.sub(lambda mm: vals[mm.group(1).lower()], spec)
    if "%" in s:
        return dict(r, kind="raw", resolved=s)
    p = Path(s)
    if not p.is_absolute():
        p = inc_dir / p
    p = Path(os.path.normpath(str(p)))
    return dict(r, kind="dir" if p.is_dir() else "file", path=p)


def _snip_include_line(r: dict, target: Path) -> str:
    return (f"#Include{'Again' if r['again'] else ''} {'*i ' if r['star_i'] else ''}"
            f"\"{target}\"")


def _snip_helper(p: Path, ctx: dict, depth: int = 1) -> Path:
    """The file to #Include for a helper the module includes: the helper
    itself, or — when it names the script (an #Include or a directive with
    %A_ScriptDir%, code using A_ScriptDir / A_ScriptFullPath / A_ScriptName)
    or includes a file that had to be copied — a copy beside the module's
    with the real values written in (its A_LineFile too, since the copy
    moved). Included WHOLE either way: a helper's top-level code runs."""
    key = _path_key(p)
    if key in ctx["memo"]:
        return ctx["memo"][key]
    ctx["memo"][key] = p                            # a cycle includes the original
    if depth > 8 or not p.is_file():
        return p
    try:
        text = _read_text_any(p)
    except OSError:
        return p
    if text.startswith("﻿"):
        text = text[1:]
    parsed = _ahk_definitions_only(text)
    src = text.split("\n")
    new = list(src)
    needs = False
    inc_dir = p.parent
    incs = set(parsed["includes"])
    for idx in parsed["includes"]:
        r = _snip_include_spec(src[idx], p, inc_dir, ctx)
        if r["kind"] == "dir":
            inc_dir = r["path"]
            new[idx] = ""
            needs = needs or r["script_var"]
        elif r["kind"] == "raw" and r["script_var"]:
            new[idx] = _snip_include_line(r, r["resolved"])
            needs = True
        elif r["kind"] == "file":
            if _path_key(r["path"]) in ctx["prelude"]:
                new[idx] = ""
            else:
                t = _snip_helper(r["path"], ctx, depth + 1)
                new[idx] = _snip_include_line(r, t)
                needs = needs or r["script_var"] or t != r["path"]
    vals = dict(ctx["values"], a_linefile=ahk_str_lit(str(p)))
    pct = dict(ctx["pct"], a_linefile=str(p))
    replaced, unreplaced = [], []
    skip = parsed["comment_idx"] | parsed["cont_idx"] | parsed["hotkey_idx"]
    for i, line in enumerate(src):
        if i in incs or not line.strip():
            continue
        if i in skip:
            if i not in parsed["comment_idx"] and _SCRIPT_VAR_RE.search(line):
                unreplaced.append(i + 1)
            continue
        cur = line
        if line.lstrip().startswith("#"):
            cur = _SCRIPT_VAR_PCT_RE.sub(lambda mm: pct[mm.group(1).lower()], cur)
            if re.search(r"%A_Script(?:Dir|FullPath|Name)%", line, re.I):
                needs = True
        cur, names = _ahk_subst_script_vars(cur, vals)
        if cur != line:
            new[i] = cur
            replaced.append(i + 1)
            needs = needs or any(nm.lower() != "a_linefile" for nm in names)
    rel = _vk_rel(p)
    ctx["not_replaced"] += [f"{rel} line {n}" for n in unreplaced]
    if not needs:
        return p
    ctx["replaced"] += [f"{rel} line {n}" for n in replaced]
    copy = ctx["copy_dir"] / f"inc{len(ctx['copies']) + 1}" / p.name
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text("\n".join(new), encoding="utf-8-sig", newline="")
    ctx["memo"][key] = copy
    ctx["copies"].append((copy, p))
    ctx["rewritten"].append(rel)
    return copy


_NOT_INCLUDABLE = {
    "workflow_stub": "a workflow's generated stub, which defines nothing (its steps file is the "
                     "workflow: read_workflow)",
    "ai_action": "an AI action's generated script (its behaviour is its prompt: read_ai_prompt)",
    "opens": "a no-code launch macro that only opens something and defines no functions",
}


def _snippet_include_target(name: str) -> tuple[Path, bool, dict]:
    """(source file, isolated, report fields) of what include_module names:
    a hotkey module first, exactly as before — its draft when it has one
    (C1, report draft: true), its body, or an in-process module's file —
    else a macro in macros\\ (E10, 2026-12-23: a session built argument
    hooks into a macro to test its pure functions), whose own script is the
    macro itself, so A_ScriptDir is macros\\ (report kind: 'macro'). A
    workflow stub, an AI action and a no-code opener are refused: nothing
    of theirs is code to try."""
    try:
        _phrase, base, module = _require_module(name, "included", changing=False)
    except VoiceKitError as e:
        mbase = _lookup_name(name, lambda b: _macro_file(b).exists(), changing=False)[1]
        macro, _txt, kind = _macro_info(mbase)
        if not kind:
            msg = str(e)
            if msg.startswith("No hotkey module "):
                msg = "No hotkey module or macro " + msg[len("No hotkey module "):]
            raise VoiceKitError(msg) from None
        if kind in _NOT_INCLUDABLE:
            raise VoiceKitError(f"'{space_out(mbase)}' is {_NOT_INCLUDABLE[kind]}, so there is "
                                f"nothing of it to include.")
        return macro, True, {"kind": "macro"}
    body = REPO_ROOT / _body_rel(base)
    if body.exists():
        draft = _draft_file(base)
        if draft.exists():
            return draft, True, {"draft": True}
        return body, True, {}
    return module, False, {}


def _snippet_module_copy(name: str, dest: Path) -> tuple[Path, Path, dict, list]:
    """(copy, real file, report, [(helper copy, real helper)]) for
    run_ahk_snippet's include_module: the
    module's body (isolated) or module file (in-process) reduced to its
    definitions by _ahk_definitions_only, written into `dest` under the real
    file's name. Its #Include lines are made absolute — %A_ScriptDir% is the
    body's folder (VoiceKit's for an in-process module, whose script is
    VoiceKit.ahk), %A_LineFile% the file itself, a relative path is taken
    from the file's folder (measured 2026-10-14: AutoHotkey 2.0.26 resolves a
    nested relative #Include from the INCLUDING file's folder) or from the
    folder a directory #Include set — and one the snippet prelude already
    includes is dropped (AutoHotkey dedupes two spellings of one path, also
    measured, but a junction or 8.3 name would not dedupe: two copies of
    _Common.ahk would define everything twice). A_ScriptDir / A_ScriptFullPath
    / A_ScriptName / A_LineFile in the kept code get the REAL script's values
    (_ahk_subst_script_vars), and an included helper that names the script is
    included as a rewritten copy (_snip_helper)."""
    src, isolated, extra = _snippet_include_target(name)
    # The name as it is on disk: 'IncProbeZz' typed as one word comes back
    # from clean_phrase as 'Incprobezz', and NTFS opens it either way — but
    # an error report should name the file the way the user sees it.
    try:
        src = next((src.parent / f for f in os.listdir(src.parent)
                    if f.lower() == src.name.lower()), src)
    except OSError:
        pass
    text = _read_text_any(src)
    if text.startswith("﻿"):
        text = text[1:]
    parsed = _ahk_definitions_only(text)
    lines = parsed["lines"]
    prelude = _include_chain_files([REPO_ROOT / "lib" / f for f in
                                    ("_Common.ahk", "Browser.ahk", "ExplorerSel.ahk")])
    script_full = src if isolated else REPO_ROOT / "VoiceKit.ahk"
    copy_dir = dest / "module"
    copy_dir.mkdir(parents=True, exist_ok=True)
    pct = {"a_scriptdir": str(script_full.parent), "a_scriptfullpath": str(script_full),
           "a_scriptname": script_full.name}
    ctx = {"script_dir": script_full.parent, "script_full": script_full, "prelude": prelude,
           "copy_dir": copy_dir, "memo": {}, "copies": [], "rewritten": [], "replaced": [],
           "not_replaced": [], "pct": pct,
           "values": {k: ahk_str_lit(v) for k, v in pct.items()}}
    inc_dir = src.parent
    already, kept, unresolved = [], [], []
    for idx in parsed["includes"]:
        r = _snip_include_spec(lines[idx], src, inc_dir, ctx)
        if r["kind"] == "unresolved":
            lines[idx] = ""
            unresolved.append(f"line {idx + 1}")
        elif r["kind"] in ("lib", "raw"):           # AutoHotkey resolves these the same here
            if r["kind"] == "raw" and r["script_var"]:
                lines[idx] = _snip_include_line(r, r["resolved"])
            kept.append(r["spec"])
        elif r["kind"] == "dir":                    # sets the folder later includes use
            inc_dir = r["path"]
            lines[idx] = ""
        elif _path_key(r["path"]) in prelude:
            lines[idx] = ""
            already.append(_vk_rel(r["path"]))
        else:
            lines[idx] = _snip_include_line(r, _snip_helper(r["path"], ctx))
            kept.append(_vk_rel(r["path"]))
    # The module's own code: A_ScriptDir & co. as the real script's values.
    vals = dict(ctx["values"], a_linefile=ahk_str_lit(str(src)))
    incs = set(parsed["includes"])
    rel = _vk_rel(src)
    mod_replaced, mod_not = [], []
    for i, line in enumerate(lines):
        if not line.strip() or i in incs or i in parsed["comment_idx"]:
            continue
        if i in parsed["cont_idx"]:
            if _SCRIPT_VAR_RE.search(line):
                mod_not.append(f"{rel} line {i + 1}")
            continue
        new, names = _ahk_subst_script_vars(line, vals)
        if names:
            lines[i] = new
            mod_replaced.append(f"{rel} line {i + 1}")
        if _ahk_script_var_mentions(line) > len(names):
            mod_not.append(f"{rel} line {i + 1}")
    statics = _ahk_static_inits(lines, parsed["comment_idx"] | parsed["cont_idx"])
    copy = copy_dir / src.name
    copy.write_text("\n".join(lines), encoding="utf-8-sig", newline="")
    fns = [nm for nm, _ in parsed["functions"]]
    cls = [nm for nm, _ in parsed["classes"]]
    unset = parsed["assigned"]
    # Compact (2026-12-23): counts, not the name lists (part='outline' of
    # read_hotkey_module gives them), and only the warnings this module
    # earns — the fixed rules (startup code blanked, A_ScriptDir & co. the
    # real body's, A_WorkingDir a temp folder) are the modules guide's, said
    # once there instead of on every call.
    rep = {"file": str(src), **extra, "functions": len(fns),
           "top_level_lines_dropped": parsed["dropped"]}
    if cls:
        rep["classes"] = len(cls)
    if not isolated:
        rep["isolated"] = False
    if unset:
        rep["unset_globals"] = unset[:_SNIP_MAX_NAMES]
        if len(unset) > _SNIP_MAX_NAMES:
            rep["unset_globals_more"] = len(unset) - _SNIP_MAX_NAMES
    if already:
        rep["includes_already_in_snippet"] = already
    if kept:
        rep["includes"] = kept
    if unresolved:
        rep["includes_dropped"] = unresolved
    if ctx["rewritten"]:
        rep["includes_rewritten"] = ctx["rewritten"]
    not_replaced = mod_not + ctx["not_replaced"]
    if not_replaced:
        rep["script_vars_not_replaced"] = not_replaced[:50]
        if len(not_replaced) > 50:
            rep["script_vars_not_replaced_more"] = len(not_replaced) - 50
    if statics:
        rep["static_initializers"] = [f"{c} line {ln}" for c, ln in statics][:50]
    notes = []
    if not isolated:
        notes.append("It runs inside VoiceKit (isolate=False): names it uses from "
                     "lib\\Theme.ahk or other modules aren't here.")
    if not fns and not cls:
        notes.append("It defines no functions or classes, so nothing of it is callable.")
    if unresolved:
        notes.append("Some #Include lines couldn't be resolved and were left out "
                     "(includes_dropped).")
    if not_replaced:
        notes.append("A_ScriptDir & co. couldn't be replaced where script_vars_not_replaced "
                     "says (a continuation section, a hotkey line, a property or object "
                     "key): there they name the snippet's temp copy.")
    if notes:
        rep["note"] = " ".join(notes)
    return copy, src, rep, ctx["copies"]


# The prelude every snippet runs behind. Placeholders (__OUT__ / __ERR__ /
# __PRELUDE_LINES__) are substituted per run — none of them changes the line
# count, so __PRELUDE_LINES__ can be computed from this very text.
#
# _SnipFmt: Out() used to be a bare FileAppend, and handing it an OBJECT — the
# natural move with UiaRect's {x,y,w,h} — THREW inside Out, which fed the
# uncaught-error hole below. Now any value prints readably (arrays, Maps,
# object props one level deep; COM wrappers fall back to their type name).
#
# _SnipUncaught: an uncaught AHK error in a GUI-subsystem process pops a MODAL
# dialog (measured 2026-08-03 — /ErrorStdOut covers load errors only), so the
# snippet hung the full timeout and reported nothing; a real session lost 20
# minutes binary-searching its own code with Out() markers. OnError turns that
# into an immediate exit 3 carrying the message, the failing line (numbered in
# the SNIPPET's own lines), and everything Out() wrote before it.
#
# _SnipErrText (E14, 2026-12-23): the one sentence for an Error, shared by
# the uncaught path and Out(err) — a CAUGHT error printed through Out used to
# go through the generic object branch and came out as '@635', its place
# lost. Out(err) now prints that sentence and up to 8 lines of err.Stack
# (measured 2026-12-23 on 2.0.26: '<file> (<line>) : [<function>] <code>'
# per frame, then '> Auto-execute'), the snippet's frames as 'snippet line N'.
_SNIPPET_PRELUDE = (
    "#Requires AutoHotkey v2.0\n"
    # v2's load-time warnings (VarUnset, Unreachable) are MODAL MsgBoxes shown
    # before any code runs: `Out(zz)` or a trailing `return` sat the whole
    # timeout with nothing in output or errors. Off — a real unset read still
    # throws at run time and exits 3 through OnError with the variable named.
    "#Warn All, Off\n"
    "; VoiceKit run_ahk_snippet — runs once, in its own process, then exits.\n"
    '#Include "__COMMON__"\n'
    '#Include "__BROWSER__"\n'    # Browser.ahk includes UIA.ahk itself
    '#Include "__EXPLORERSEL__"\n'   # ExplorerSelectedFiles — self-contained
    "_SnipErrText(err) {\n"
    "    msg := Type(err)\n"
    '    try msg .= ": " err.Message\n'
    "    try {\n"
    '        if (err.Extra != "")\n'
    '            msg .= " (" err.Extra ")"\n'
    "    }\n"
    '    try msg .= (err.File = A_ScriptFullPath && err.Line > __PRELUDE_LINES__) ? " — snippet line " (err.Line - __PRELUDE_LINES__) : " — " err.File " line " err.Line\n'
    "    try {\n"
    '        if (err.What != "")\n'
    '            msg .= " [in " err.What "]"\n'
    "    }\n"
    "    return msg\n"
    "}\n"
    "_SnipFmt(v, depth := 0) {\n"
    "    if !IsObject(v)\n"
    "        return String(v)\n"
    "    if (v is Error) {\n"
    "        s := _SnipErrText(v), kept := 0, own := A_ScriptFullPath \" (\"\n"
    "        try {\n"
    '            for ln in StrSplit(v.Stack, "`n", "`r") {\n'
    '                if (ln = "" || ln = ">")\n'
    "                    continue\n"
    "                if (SubStr(ln, 1, StrLen(own)) = own && RegExMatch(SubStr(ln, StrLen(own) + 1), \"^(\\d+)\\)(.*)$\", &m) && m[1] > __PRELUDE_LINES__)\n"
    '                    ln := "snippet line " (m[1] - __PRELUDE_LINES__) m[2]\n'
    '                s .= "`n  " ln\n'
    "                if (++kept >= 8)\n"
    "                    break\n"
    "            }\n"
    "        }\n"
    "        return s\n"
    "    }\n"
    "    if (depth >= 2)\n"
    "        return Type(v)\n"
    '    parts := ""\n'
    "    try {\n"
    "        if (v is Array) {\n"
    "            for item in v {\n"
    '                parts .= (parts = "" ? "" : ", ") _SnipFmt(item, depth + 1)\n'
    "                if (A_Index >= 20) {\n"
    '                    parts .= ", ..."\n'
    "                    break\n"
    "                }\n"
    "            }\n"
    '            return "[" parts "]"\n'
    "        }\n"
    "        if (v is Map) {\n"
    "            for k, item in v {\n"
    '                parts .= (parts = "" ? "" : ", ") _SnipFmt(k, depth + 1) ": " _SnipFmt(item, depth + 1)\n'
    "                if (A_Index >= 20) {\n"
    '                    parts .= ", ..."\n'
    "                    break\n"
    "                }\n"
    "            }\n"
    '            return "Map{" parts "}"\n'
    "        }\n"
    "        for k, item in v.OwnProps() {\n"
    '            parts .= (parts = "" ? "" : ", ") k ": " _SnipFmt(item, depth + 1)\n'
    "            if (A_Index >= 20) {\n"
    '                parts .= ", ..."\n'
    "                break\n"
    "            }\n"
    "        }\n"
    '        return (Type(v) = "Object" ? "" : Type(v) " ") "{" parts "}"\n'
    "    }\n"
    "    return Type(v)\n"
    "}\n"
    "Out(text) {\n"
    '    try FileAppend(_SnipFmt(text) "`n", "__OUT__", "UTF-8")\n'
    "}\n"
    "_SnipUncaught(err, mode) {\n"
    "    if (err is Error) {\n"
    '        msg := "UNCAUGHT " _SnipErrText(err)\n'
    # Raised in an included module or a library: also the snippet line that
    # called it, the first of the stack's frames in the snippet (review
    # 2026-12-23: only the module's file and line were named).
    "        try {\n"
    "            if !(err.File = A_ScriptFullPath && err.Line > __PRELUDE_LINES__) {\n"
    '                own := A_ScriptFullPath " ("\n'
    '                for ln in StrSplit(err.Stack, "`n", "`r") {\n'
    "                    if (SubStr(ln, 1, StrLen(own)) = own && RegExMatch(SubStr(ln, StrLen(own) + 1), \"^(\\d+)\\)\", &m) && m[1] > __PRELUDE_LINES__) {\n"
    '                        msg .= ", called from snippet line " (m[1] - __PRELUDE_LINES__)\n'
    "                        break\n"
    "                    }\n"
    "                }\n"
    "            }\n"
    "        }\n"
    "    } else {\n"
    '        msg := "UNCAUGHT " Type(err)\n'
    '        try msg .= ": " _SnipFmt(err)\n'
    "    }\n"
    '    try FileAppend(msg "`n", "__OUT__", "UTF-8")\n'
    '    try FileAppend(msg "`n", "__ERR__", "UTF-8")\n'
    "    ExitApp(3)\n"
    "}\n"
    # -1: run BEFORE _Common.ahk's LogUncaughtError (registered during its
    # include). A snippet error is already fully reported through this
    # channel — without the -1 it would ALSO land in the user's real
    # logs\errors.log, turning every failed probe (and every deliberate
    # conformance-test error) into a line in their error history.
    "OnError(_SnipUncaught, -1)\n"
)


def run_ahk_snippet(code: str, timeout_s: int = 15, include_module: str | None = None,
                    background: bool = False) -> dict:
    """Run a one-off AutoHotkey v2 snippet in its own throwaway process.

    The Tab Probe case from the scrape feedback: a 25-second diagnostic
    used to cost a real bridge key, registry lines, Voice Access pairing
    notes and a delete_automation afterwards. This costs nothing: the code is
    written to a temp folder, run once, and gone.

    What the snippet gets, so a probe needs zero path knowledge: lib\\
    _Common.ahk, lib\\Browser.ahk and lib\\ExplorerSel.ahk pre-included (Browser
    pulls in lib\\UIA.ahk, so UiaFocused / UiaFind / UiaDumpTree / BodyStatus /
    BrowserGrabPage / BrowserTypeVerified / ExplorerSelectedFiles are all in
    scope), and an Out(text)
    helper that appends a line to the report this call returns — the reliable channel, since
    AutoHotkey is a GUI-subsystem exe whose stdout only works through a real
    redirect. Out() takes any value: objects (UiaRect's {x,y,w,h} among them)
    print readably instead of throwing. An ExitApp after the code keeps 'runs
    once' true even when the snippet declares hotkeys or GUIs, and the temp
    folder is the working directory so relative file writes vanish with it.

    Errors never vanish (2026-08-03 feedback: they used to): a snippet that
    won't LOAD returns exit 2 with the syntax error in 'errors'; an UNCAUGHT
    runtime error exits 3 immediately — no modal dialog, no timeout wait —
    with the message and failing snippet line in both 'output' (in sequence
    with the Out() lines that preceded it) and 'errors'.

    On timeout the process is killed and the report still carries whatever
    Out() wrote — for a wedged probe, the partial log IS the diagnostic.

    Privacy tokens (<dir#..>/<file#..>, WP9) in the code are expanded to the
    real names locally, but only inside quoted string literals (escaped for
    AHK; that literal's %USERPROFILE% / %TEMP% expand too) — a token
    anywhere else is refused. The code stays in the temp folder only.

    include_module (2026-10-14 feedback): a hotkey module's DEFINITIONS are
    included too — the isolated body, or the in-process module file —
    reduced by _snippet_module_copy to its functions and classes, line for
    line, so a function can be tried without its startup code running. There
    is no whole-file mode on purpose: that would run the automation itself.
    The reply's `included_module` says what came in, which globals are unset
    and which class static initializers still ran; A_ScriptDir & co. in the
    module's code are the real body's; an error inside the module names the
    REAL file and line.

    background=True (2026-12-23 feedback: the 50 s cap split one fixture
    suite into six calls): the same script as a background JOB in its own
    folder, ended at timeout_s (0 = BACKGROUND_SNIPPET_LIFETIME_S); read_job
    shows Out()'s lines while it runs and this same report once it ends."""
    if not (code or "").strip():
        raise VoiceKitError("No code to run.")
    tokens = _input_tokens(code)          # list_processes masks them later too
    code = privacy.expand_ahk_code(code, REPO_ROOT)
    if background:
        return _snippet_background(code, timeout_s, include_module, tokens)
    timeout_s, capped = _cap_timeout(timeout_s, 15, "use background=True and poll read_job")
    # ignore_cleanup_errors: a child the snippet Run() on purpose may still
    # have the folder as its working directory.
    # The vk-snippet- prefix makes the folder and the files below readable
    # (privacy._TEMP_READABLE): 'snippet' was masked in prose otherwise.
    with tempfile.TemporaryDirectory(prefix="vk-snippet-", ignore_cleanup_errors=True) as d:
        ctx = _snippet_files(code, Path(d), include_module)
        # In a job object (_run_bounded): a timeout or a cancelled request
        # ends the snippet AND whatever it started — subprocess.run(timeout=)
        # used to kill only AutoHotkey and orphan its cmd/python children.
        # Anything still running after a normal exit is left alone (a snippet
        # may Run() an app on purpose) and reported in left_running.
        std_out, std_err = Path(d) / "ahk-stdout.txt", Path(d) / "ahk-stderr.txt"
        r = _run_bounded([AHK_EXE, "/ErrorStdOut=UTF-8", str(ctx["script"])], timeout_s, cwd=d,
                         out_path=std_out, err_path=std_err, label="snippet",
                         leftovers="keep", tokens=tokens)
        return _snippet_report(ctx, r, timeout_s, capped, std_out, std_err)


BACKGROUND_SNIPPET_LIFETIME_S = 600   # a background snippet's lifetime when timeout_s is 0


def _snippet_files(code: str, d: Path, include_module: str | None) -> dict:
    """Write the snippet's script (the prelude, the module copy, the code)
    into folder `d`; what _snippet_report needs to read the run back."""
    out_file = d / "snippet-out.txt"
    err_file = d / "snippet-err.txt"
    script = d / "snippet.ahk"
    template = _SNIPPET_PRELUDE
    mod_report: dict = {}
    copies: list = []
    if (include_module or "").strip():
        mod_copy, mod_src, mod_report, copies = _snippet_module_copy(include_module, d)
        copies = [(mod_copy, mod_src)] + copies
        # Part of the prelude: the snippet's own line numbers stay its own.
        template += f'#Include "{mod_copy}"\n'
    n_prelude = template.count("\n")
    prelude = (template
               .replace("__COMMON__", str(REPO_ROOT / "lib" / "_Common.ahk"))
               .replace("__BROWSER__", str(REPO_ROOT / "lib" / "Browser.ahk"))
               .replace("__EXPLORERSEL__", str(REPO_ROOT / "lib" / "ExplorerSel.ahk"))
               .replace("__OUT__", str(out_file))
               .replace("__ERR__", str(err_file))
               .replace("__PRELUDE_LINES__", str(n_prelude)))
    script.write_text(prelude + f"{code}\n" + "ExitApp(0)\n", encoding="utf-8-sig", newline="")
    return {"script": script, "out_file": out_file, "err_file": err_file,
            "n_prelude": n_prelude, "copies": copies, "mod_report": mod_report, "code": code,
            "code_start": len(prelude)}


def _snippet_report(ctx: dict, r: dict, timeout_s: int, capped: str, std_out: Path,
                    std_err: Path, bg: bool = False, ended_by: str = "") -> dict:
    """The snippet's reply from its files and _run_bounded's answer `r` (bg:
    a background snippet read after it ended; ended_by: what ended it)."""
    script, out_file, err_file = ctx["script"], ctx["out_file"], ctx["err_file"]
    n_prelude, copies, mod_report, code = (ctx["n_prelude"], ctx["copies"], ctx["mod_report"],
                                           ctx["code"])
    timed_out = r["timed_out"]
    exit_code = r["exit_code"]
    errors = ""
    if exit_code is not None:
        errors = (_bytes_of(std_out).decode("utf-8", "replace").strip()
                  or _bytes_of(std_err).decode("utf-8", "replace").strip())
    # A load error names the line in the GENERATED file — "line 67" of a
    # two-line snippet. Re-number past the prelude so it points at the
    # snippet's own line. Anchored to the script filename so a "(42)"
    # inside the quoted code excerpt is never touched.
    if errors:
        errors = re.sub(
            re.escape(script.name) + r" \((\d+)\)",
            lambda m: (f"{script.name} (snippet line {int(m.group(1)) - n_prelude})"
                       if int(m.group(1)) > n_prelude else m.group(0)),
            errors)
        # The script ends with the server's own "ExitApp(0)" line; an
        # unclosed bracket on the snippet's last line makes AutoHotkey
        # join it on, and the excerpt showed it as the caller's code.
        errors = re.sub(r"(?m)^(\s*Specifically:.*?)\s*\bExitApp\(0\)[ \t]*$", r"\1",
                        errors)
    # Runtime errors report through a FILE like Out() does — the pipe is
    # only trustworthy for load errors, which are written before the GUI
    # subsystem matters.
    if err_file.exists():
        runtime_err = _read_text_any(err_file).strip()
        if runtime_err:
            errors = f"{errors}\n{runtime_err}".strip() if errors else runtime_err
    output = ""
    if out_file.exists():
        output = _read_text_any(out_file).rstrip("\n")
    if errors:
        # Name clashes / v1 quotes get a plain-English hint (WP1) — load
        # errors (exit 2) and runtime ones (exit 3) alike. Explained while
        # the script is still on disk: its #Include chain is the index.
        errors = _explain_ahk_error(errors, code=code, script=script,
                                    prelude_lines=n_prelude)
        # The throwaway file's full temp path is noise (it is gone when
        # this returns) and carries the Windows user name.
        errors = errors.replace(str(script), script.name)
    for c_path, c_real in copies:
        # A copy has the real file's line numbers: an error in it is
        # reported against the REAL file, which is the one to edit.
        errors = errors.replace(str(c_path), str(c_real))
        output = output.replace(str(c_path), str(c_real))
    result = {"exit_code": exit_code, "output": output,
              **({"errors": errors} if errors else {}), "timed_out": timed_out}
    if mod_report:
        result["included_module"] = mod_report
    if r["killed"]:
        result["killed"] = r["killed"]
    if r["left_running"]:
        result["left_running"] = r["left_running"]
    if r["possibly_left_running"]:
        result["possibly_left_running"] = r["possibly_left_running"]
    if capped:
        result["timeout_capped"] = capped
    if ended_by:
        result["note"] = ended_by
    elif r["cancelled"]:
        result["cancelled"] = True
        result["note"] = ("The request was cancelled, so the snippet and everything it "
                          "started were ended.")
    elif timed_out and bg:
        result["note"] = (f"Its lifetime ({timeout_s} s) ran out, so it was ended with "
                          f"everything it had started ('killed' lists them); 'output' holds "
                          f"what Out() wrote before that.")
    elif timed_out:
        result["note"] = (f"Killed after {timeout_s} s, together with everything it had "
                          f"started ('killed' lists them). 'output' holds what "
                          f"Out() wrote before that — for a wedged probe the "
                          f"partial log is the diagnostic. An uncaught error "
                          f"can't be the cause (those exit immediately with "
                          f"code 3), so the code was still busy or blocked — "
                          f"an endless loop, a wait that never returned, or "
                          f"a dialog it opened itself. To run a program for "
                          f"longer, use run_process(background=True).")
        if r["possibly_left_running"]:
            result["note"] += " " + COM_STRAY_NOTE
    elif r["left_running"]:
        result["note"] = (f"The snippet finished but left {len(r['left_running'])} "
                          f"process(es) it started running (left_running) — on purpose "
                          f"if it Run() an app; otherwise end them, or start the program "
                          f"with run_process, which owns and reports its whole tree.")
    elif exit_code == 3 and errors:
        result["note"] = ("The snippet hit an uncaught AHK error — the "
                          "UNCAUGHT line in 'output'/'errors' names it and "
                          "the failing snippet line.")
    elif exit_code and errors:
        result["note"] = "The snippet failed to load or run — see 'errors'."
    return result


def _bytes_of(p: Path) -> bytes:
    try:
        return p.read_bytes()
    except OSError:
        return b""


def _snippet_background(code: str, timeout_s, include_module: str | None,
                        tokens: tuple) -> dict:
    """run_ahk_snippet(background=True): the script in a job folder, run as
    a background job (a _ProcTree, so a lifetime or stop_job ends what it
    started); timeout_s is its lifetime, 0 = BACKGROUND_SNIPPET_LIFETIME_S."""
    n = _as_int(timeout_s, 0)
    lifetime = min(n if n > 0 else BACKGROUND_SNIPPET_LIFETIME_S, JOB_MAX_LIFETIME_S)
    jid, d = _new_job_dir("snippet")
    try:
        ctx = _snippet_files(code, d, include_module)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    meta = {"kind": "snippet", "name": "snippet", "n_prelude": ctx["n_prelude"],
            "code_start": ctx["code_start"],
            "copies": [[str(a), str(b)] for a, b in ctx["copies"]],
            "included_module": ctx["mod_report"]}
    try:
        job = _start_job(AHK_EXE, ["/ErrorStdOut=UTF-8", str(ctx["script"])], str(d),
                         _run_env(), None, lifetime, tokens, meta_extra=meta, job=(jid, d))
    except OSError as e:
        raise VoiceKitError(f"Couldn't start AutoHotkey for the snippet: {e}") from None
    log(f"mcp run | snippet | background | {jid}")
    out = {"job_id": jid, "pid": job["pid"], "started": job["started"], "lifetime_s": lifetime}
    if ctx["mod_report"]:
        out["included_module"] = ctx["mod_report"]
    out["note"] = (f"Running in the background: read_job('{jid}') shows what Out() wrote so "
                   f"far (output_tail) and this tool's report once it has ended; "
                   f"stop_job('{jid}') ends it. Ended after {lifetime} s at the latest. "
                   + _AWAKE_NOTE)
    return out


def _background_snippet_report(d: Path, meta: dict, ex: dict) -> dict:
    """_finished_report's maker for a background snippet."""
    script = d / "snippet.ahk"
    text = script.read_text(encoding="utf-8-sig")
    code = text[_as_int(meta.get("code_start")):]
    if code.endswith("ExitApp(0)\n"):
        code = code[:-len("ExitApp(0)\n")]
    ctx = {"script": script, "out_file": d / "snippet-out.txt", "err_file": d / "snippet-err.txt",
           "n_prelude": _as_int(meta.get("n_prelude")),
           # The same included_module block a foreground run returns.
           "mod_report": meta.get("included_module") or {},
           "copies": [(Path(a), Path(b)) for a, b in meta.get("copies") or []],
           "code": code.rstrip("\n")}
    state = ex.get("state", "")
    r = {"exit_code": ex.get("exit_code"), "timed_out": state == "killed", "cancelled": False,
         "killed": ex.get("killed") or [], "left_running": [], "possibly_left_running": []}
    return _snippet_report(ctx, r, _as_int(meta.get("lifetime_s")), "", d / "stdout.txt",
                           d / "stderr.txt", bg=True,
                           ended_by="Stopped by stop_job; 'output' holds what Out() wrote "
                                    "before that." if state == "stopped" else "")


def _run_inline_ahk(script: str, timeout: int = 15) -> None:
    """Run a short throwaway AHK v2 script via stdin (AutoHotkey's `*` mode) —
    no temp files."""
    subprocess.run([AHK_EXE, "/ErrorStdOut", "*"], input=script,
                   capture_output=True, text=True, timeout=timeout, check=True)


def resolve_bridge(name_or_key: str) -> dict:
    """Find a bridge-map entry by voice phrase, module name, or bare key
    (e.g. 'Toggle Timer', 'ToggleTimer', or 'A'). Raises if there's no match.

    Matches in PRECEDENCE order — module base (its own name, or a companion's
    automation), then exact phrase, then bare key letter — across all
    entries, so an automation whose OWN name is the input wins over another
    module that merely has it as its Voice Access phrase (read_hotkey_module
    and run_automation read a name the same way), and a coincidental
    single-letter key match never beats an entry whose actual phrase/name
    equals the input."""
    entries = get_bridge_map()["entries"]
    want = name_or_key.strip()
    # A file spelled as given wins over its cleaned twin ('Zq!' is
    # hotkeys\Zq!.ahk, never Zq's key), as every other lookup reads it.
    want_base = _literal_stem(want) or to_base(clean_phrase(want))

    def rows():
        for e in entries:
            key = e["combo"].rsplit("+", 1)[-1]
            # A companion (hotkeys\<Base>.hotkey.ahk) answers to its PARENT's
            # name — the name list_automations shows it under.
            mod_base = (_companion_parent(e["file"])
                        or re.sub(r"(?i)^hotkeys\\|\.ahk$", "", e["file"]))
            yield e, key, mod_base

    for match in (
        lambda e, key, mb: want_base and want_base.lower() == mb.lower(),
        lambda e, key, mb: want.lower() == e["phrase"].lower(),
        lambda e, key, mb: len(want) == 1 and want.upper() == key.upper(),
    ):
        for e, key, mb in rows():
            if match(e, key, mb):
                return {"combo": e["combo"], "phrase": e["phrase"], "key": key, "module": e["file"]}
    raise VoiceKitError(f"No hotkey module matches '{name_or_key}' — "
                        f"get_bridge_map shows what exists.")


def press_hotkey(name_or_key: str) -> dict:
    """Trigger an always-on hotkey module by synthesizing its Ctrl+Alt+Shift
    combo (SendLevel 1, so VoiceKit's hook hotkeys hear it — the same way the
    home window's Run button does it). Only combos registered in bridge-map.txt
    can be pressed. Requires the resident VoiceKit master to be running."""
    fell_back = ""
    try:
        hit = resolve_bridge(name_or_key)
    except VoiceKitError as first:
        # The voice-phrase form list_automations shows ('open Toggle Timer'):
        # tried only after the name as given matched nothing, and never as a
        # bare key letter ('open A' must not press A).
        # Nor when the name as given is some other automation
        # (_exists_as_anything): 'Open X' must never press X.
        rest = _prefix_rest(_given(name_or_key), "open")
        if len(rest) <= 1:
            raise
        if _exists_as_anything(_given(name_or_key)):
            try:
                what = _near_miss(_require_name(_given(name_or_key))[1])
            except VoiceKitError:
                what = ""
            raise VoiceKitError(f"{first}{what}") from None
        try:
            hit = resolve_bridge(rest)
        except VoiceKitError:
            raise first from None
        fell_back = rest
    # The key comes from bridge-map.txt (rsplit on '+'). Even though the file is
    # ours, constrain it to ONE character of the bridge pool (letters, digits
    # and the measured-safe punctuation) before it enters an executed Send
    # string — a tampered/garbled combo field must never inject keystrokes.
    # Membership in the pool, not a character class: it is the tighter test
    # (one known character, never a sequence) and it stays correct as the pool
    # grows, which a hand-written regex would not.
    if len(hit["key"]) != 1 or hit["key"].upper() not in BRIDGE_POOL:
        raise VoiceKitError(f"Refusing to press a malformed bridge key '{hit['key']}' "
                            f"(from {hit['combo']}). Check bridge-map.txt.")
    # Mid-reload the old master is gone and the new one may not have its
    # hotkeys yet: a press now would land nowhere and still report success.
    # Wait briefly for the new master, and say "restarting" if it's slow —
    # never "not running", which it isn't.
    # A workflow's companion hotkey runs the workflow on whatever is
    # selected in File Explorer: refused like a plain run without args.
    parent = _companion_parent(hit["module"])
    if parent and _steps_file(parent).exists():
        wf_steps = read_workflow(parent)["steps"]
        if _changes_selected_files(wf_steps):
            raise VoiceKitError(_selection_change_refusal(
                parent, f"pressing its hotkey ({hit['combo']}) from here", wf_steps))
    restarted = _await_master_after_restart()
    if restarted is False:
        raise VoiceKitError(
            f"VoiceKit is restarting (a reload is in progress), so {hit['combo']} isn't "
            f"registered yet — try again in a few seconds.")
    running = voicekit_running() if restarted is None else True
    if running is None:
        # Unknown: the keys would go to whatever app has the focus if VoiceKit
        # isn't there to catch them, so refuse rather than guess.
        raise VoiceKitError(
            f"Couldn't tell whether VoiceKit is running (the process check didn't answer), so "
            f"{hit['combo']} wasn't pressed — try again in a moment.")
    if not running:
        raise VoiceKitError(
            "VoiceKit isn't running, so its hotkeys aren't registered — pressing "
            f"{hit['combo']} would do nothing. Start it first (VoiceKitLauncher.ahk).")
    _run_inline_ahk(
        "#Requires AutoHotkey v2.0\n"
        "SendLevel 1\n"
        f'Send "^!+{hit["key"].lower()}"\n'
        "Sleep 150\n"
        "ExitApp\n")
    out = {"pressed": hit["combo"], "phrase": hit["phrase"], "module": hit["module"],
           "note": ("The combo was sent to the resident VoiceKit. An isolated module's "
                    "steps run in their own process — list_running / read_module_status "
                    "show it.")}
    if fell_back:
        out["name_note"] = _fallback_note(name_or_key, fell_back)
    return out


def _remove_matching_lines(path: Path, predicate) -> int:
    """Rewrite a file (UTF-8 BOM, LF) dropping lines for which predicate(line)
    is True. Returns the number removed; the file is left untouched when
    nothing matched (no churn on unrelated deletes).

    The BOM is kept because the AHK side of this operation keeps it:
    _Common.ahk RemoveLinesContaining rewrites through FileOpen(.., "w",
    "UTF-8"), which writes EF BB BF (measured). Stripping it here meant an
    MCP delete silently changed bridge-map.txt / _index.ahk in a way the GUI
    doing the same delete did not."""
    if not path.exists():
        return 0
    # Universal newlines, since the rewrite is LF: a CRLF file (saved by an
    # older Notepad) would otherwise keep a \r on every surviving line.
    text = _lf(_read_text_strict(path))           # rewritten below
    kept, removed = [], 0
    for line in text.split("\n"):
        if predicate(line):
            removed += 1
        else:
            kept.append(line)
    if removed:
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("\n".join(kept))
    return removed


# ---- Matching an EXISTING artifact's lines and files -----------------------
# clean_phrase is lossy for a CamelCase base ('WebScrapeDemo' -> 'Webscrapedemo')
# and NTFS is case-insensitive, so a delete used to unlink the file (the
# filesystem ignores case) while case-sensitive substring tests left its
# #Include and bridge-map line behind — and the dangling #Include then refused
# every reload. Lines are therefore matched on the exact FIELD, caselessly,
# and names resolve to the real on-disk stem before anything is derived
# from them (SpaceOut for .lnk names needs the real capitals).
def _include_targets(line: str, rel: str) -> bool:
    """True if `line` is an #Include (live or parked) of repo-relative `rel`
    ('hotkeys\\Foo.ahk'): the include's path is `rel` or ends in '\\'+rel,
    compared caselessly. A longer name that merely contains it never counts."""
    m = re.search(r'(?i)#Include\s+(?:"([^"]+)"|(\S+))', line)
    if not m:
        return False
    target = (m.group(1) or m.group(2)).lower()
    rel = rel.lower()
    return target == rel or target.endswith("\\" + rel)


def _map_line_targets(line: str, rel: str) -> bool:
    """True if a bridge-map line (live or commented) registers file `rel`:
    the trimmed FILE field (third) equals it, caselessly."""
    parts = [p.strip() for p in line.split("|")]
    return len(parts) >= 3 and parts[2].lower() == rel.lower()


def _name_keys(name: str) -> list[str]:
    """Lower-case stems a typed name can mean, most canonical first: the
    CleanPhrase base ('Web Scrape Demo' -> 'webscrapedemo'), then the name with
    only whitespace removed (a name holding punctuation clean_phrase strips)."""
    keys = []
    for k in (to_base(clean_phrase(name)).lower(), re.sub(r"\s", "", name).lower()):
        if k and k not in keys:
            keys.append(k)
    return keys


def _resolve_existing_base(name: str, type: str) -> str:
    """The real on-disk stem an existing automation of `type` goes by, or the
    canonical to_base(clean_phrase(name)) when nothing matches (so a new name
    still gets CleanPhrase). Compared caselessly against the stems of the
    files that type owns — and, for a hotkey module, against the registry
    lines too, so a module whose file is already gone still resolves. A
    file whose stem is the literal name (only whitespace removed) wins over
    its cleaned twin, whatever kind it is (_literal_stem: 'Web-Scrape' is
    never macros\\WebScrape.ahk while macros\\Web-Scrape.ahk exists); when
    only the cleaned twin exists, the name still resolves to it."""
    lit = _literal_stem(name)
    if lit:
        return lit
    stems: list[str] = []
    if type == "hotkey_module":
        hk = REPO_ROOT / "hotkeys"
        if hk.is_dir():
            stems += [p.stem for p in hk.glob("*.ahk")]
        mods = index_modules()
        for rel in mods["active"] + mods["quarantined"]:
            stems.append(re.sub(r"(?i)^hotkeys\\|\.ahk$", "", rel))
        stems += [re.sub(r"(?i)^hotkeys\\|\.ahk$", "", e["file"])
                  for e in get_bridge_map()["entries"]]
        # Never a companion (Foo.hotkey) or a nested path.
        stems = [s for s in stems if "." not in s and "\\" not in s]
    else:
        for folder, suffix in (("macros", ".ahk"), ("workflows", ".steps.txt"),
                               ("prompts", ".prompt.txt")):
            d = REPO_ROOT / folder
            if d.is_dir():
                stems += [p.name[:-len(suffix)] for p in d.iterdir()
                          if p.name.lower().endswith(suffix)]
    # A leading underscore is VoiceKit's own (hotkeys\_index.ahk, the module
    # manifest): clean_phrase can never produce one, and the whitespace key
    # must not make it reachable either.
    stems = [s for s in stems if not s.startswith("_")]
    for key in _name_keys(name):
        for st in stems:
            if st.lower() == key:
                return st
    return to_base(clean_phrase(name))


def _remove_companion_hotkey(base: str, result: dict, ops: "_DeleteOps") -> None:
    """The home window's Hotkey button can give any automation a companion
    Ctrl+Alt+Shift key: hotkeys\\<Base>.hotkey.ahk, registered in _index.ahk and
    bridge-map.txt. Deleting the automation must retire all three (mirroring the
    GUI's delete parity), or a live key keeps pointing at a ghost and its bridge
    key stays allocated forever. The file goes into the delete's kept copy."""
    module = REPO_ROOT / _companion_rel(base)
    existed = module.exists()
    if existed:
        ops.code(module)
    rel = _companion_rel(base)
    n = ops.lines(_hotkeys_index(), lambda ln: _include_targets(ln, rel))
    n += ops.lines(_bridge_map_file(), lambda ln: _map_line_targets(ln, rel))
    if existed or n:
        # So the companion key stops working now.
        result.update(ops.reload("the companion hotkey's removal"))
        ops.paired = True


# ---- The kept copy of a delete (C3, 2026-12-23) ----------------------------
# delete_automation removed everything at once, the saved versions included,
# so a delete made in auto mode could not be taken back. Now the CODE files
# it removes (module, body, draft, macro, steps file, prompt, companion
# hotkey, the saved versions) are moved into logs\deleted\<yyyyMMdd-HHmmss>-
# <Base>\ under their paths relative to the VoiceKit folder, with
# restore.json listing them, the registry and snippet lines removed and the
# Start Menu entries deleted. Data files (a workflow's inputs and results
# sheets, loop journals) and status / stop / last-run files are deleted as
# before: the user asked for them gone, and they hold client data. Kept
# copies older than DELETED_KEEP_DAYS go on the next delete. Like the saved
# versions, the copy lives under logs\ only and is never shipped. Home's own
# delete (lib\_Common.ahk DeleteHotkeyModuleArtifacts / DeleteMacroArtifacts)
# keeps no copy (backlog).
DELETED_KEEP_DAYS = 30
_DELETED_DIR_RE = re.compile(r"(\d{8}-\d{6})-.+")
_CONFIRM_NOTE = ("ConfirmDeletes is on in VoiceKit's settings: nothing was changed. Ask the "
                 "user, then call again with confirm=True.")


def _deleted_root() -> Path:
    return REPO_ROOT / "logs" / "deleted"


def _confirm_from(raw: bytes) -> tuple[bool, bool]:
    """(ConfirmDeletes is on, the read is whole) of one settings.ini read.
    Never weaker than any reading of the file (CLAUDE.md, the privacy
    settings' rule, through privacy.parse_ini's every=): on when ANY value
    written in any [MCP] section says yes, the Win32 call's reading
    included, so a second [MCP] section, a repeated key or a BOM that hides
    the first section never turns it off. A trailing ' ; comment' is not
    part of the value (the Win32 call keeps it; a user writing one meant the
    value before it). Not whole: bytes that aren't text after a BOM, a
    ConfirmDeletes= with nothing after it, or a last line with no line end
    that may be a cut one: the start of the key in [MCP], or the start of an
    '[MCP]' header (a file caught mid-save)."""
    text, hidden, suspect = privacy._ini_text(raw)
    every: dict = {}
    sections, _skipped = privacy.parse_ini(text, first_line_hidden=hidden, every=every)
    vals = list((every.get("mcp") or {}).get("confirmdeletes", []))
    seen = (sections.get("mcp") or {}).get("confirmdeletes")
    if seen is not None:
        vals.append(seen)
    clean = [privacy.unquote(re.split(r"\s;", v, maxsplit=1)[0]).lower() for v in vals]
    on = any(v in privacy._YES for v in clean)
    whole = not suspect and all(clean)
    if whole and text and not text.endswith("\n"):
        cur = None
        lines = text.splitlines()
        for line in lines[:-1]:
            s = line.strip().lstrip("\ufeff")
            if s.startswith("["):
                end = s.find("]")
                cur = (s[1:end] if end >= 0 else s[1:]).strip().lower()
        tail = re.sub(r"\s+", "", lines[-1].lstrip("\ufeff")).lower() if lines else ""
        cut_key = cur == "mcp" and "=" not in tail and "confirmdeletes".startswith(tail)
        cut_head = tail.startswith("[") and "[mcp]".startswith(tail)
        whole = not (tail and (cut_key or cut_head))
    return on, whole


_CONFIRM_LAST_GOOD: dict = {}        # str(ini) -> the last clean read's answer
_CONFIRM_HELD: dict = {}             # str(ini) -> (stamp, raw, monotonic) of a weaker read


def confirm_deletes() -> bool:
    """[MCP] ConfirmDeletes=1 in logs\\settings.ini: delete_automation then
    only previews (would_remove) until called with confirm=True. Off by
    default (no file, no key). Only the file sets it: no tool changes it.

    Read like the privacy settings (privacy.settings): never weaker than the
    file says (_confirm_from). A file that is there but can't be read (a
    sharing violation, retried), or reads damaged or cut short, counts as
    ON and is never cached. A clean read that turns it off after a clean
    read had it on may be a rewrite cut at a line end: it counts as on until
    a call after privacy._SUSPECT_HOLD_S reads the same bytes again. Only a
    clean read is cached (against the file's stamp)."""
    ini = REPO_ROOT / "logs" / "settings.ini"
    key = str(ini)
    try:
        st = ini.stat()
        stamp = (key, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    hit = _MCP_SETTINGS_CACHE.get("confirm_deletes")
    if hit and hit[0] == stamp:
        return hit[1]
    raw = None
    for attempt in range(privacy._READ_TRIES):
        if attempt:
            time.sleep(privacy._READ_RETRY_S)
        try:
            raw = ini.read_bytes()
        except FileNotFoundError:
            return False
        except OSError:
            raw = None
            continue
        on, whole = _confirm_from(raw)
        if whole:
            break
    if raw is None:
        return True
    on, whole = _confirm_from(raw)
    if not whole:
        return True
    if not on and _CONFIRM_LAST_GOOD.get(key):
        held = _CONFIRM_HELD.get(key)
        if not (held and held[0] == stamp and held[1] == raw
                and time.monotonic() - held[2] >= privacy._SUSPECT_HOLD_S):
            if not (held and held[0] == stamp and held[1] == raw):
                _CONFIRM_HELD[key] = (stamp, raw, time.monotonic())
            return True
    _CONFIRM_HELD.pop(key, None)
    _CONFIRM_LAST_GOOD[key] = on
    _MCP_SETTINGS_CACHE["confirm_deletes"] = (stamp, on)
    return on


def _prune_deleted(now: datetime | None = None) -> None:
    """Remove kept delete copies older than DELETED_KEEP_DAYS, by the stamp
    in their name; only folders named like one, directly in logs\\deleted\\."""
    root = _deleted_root()
    try:
        names = os.listdir(root)
    except OSError:
        return
    cut = (now or datetime.now()) - timedelta(days=DELETED_KEEP_DAYS)
    for nm in names:
        m = _DELETED_DIR_RE.fullmatch(nm)
        p = root / nm
        if not m or not p.is_dir():
            continue
        try:
            if datetime.strptime(m.group(1), "%Y%m%d-%H%M%S") < cut:
                shutil.rmtree(p, ignore_errors=True)
        except ValueError:
            continue


def _move_retrying(src: Path, dst: Path) -> None:
    """os.replace, retried briefly while something holds the file (an editor,
    an AV scan) — RobustMove's rule: never a copy then a delete."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + _SWAP_RETRY_S
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


class _DeleteOps:
    """Every change delete_automation makes goes through here, so ONE code
    path both does a delete (moving code into the kept copy) and previews it
    (ConfirmDeletes on, confirm not given: nothing is touched, `removed`
    collects what would go)."""

    # All or nothing (review 2026-12-23: a body held open by an editor left
    # the module file moved, no restore.json and the registry still listing
    # it). Until the reload, every change can be undone: code and data files
    # are MOVED (data into a staging folder inside the kept copy, deleted for
    # good in finish), registry files are snapshotted before their lines go,
    # and Start Menu entries are removed only in finish. A failure before the
    # reload puts everything back (undo) and says nothing was deleted.
    _STAGE = ".removing"

    def __init__(self, base: str, type_: str, result: dict, preview: bool,
                 made: list | None = None):
        self.base, self.type, self.result, self.preview = base, type_, result, preview
        self.dir: Path | None = None
        self.kept: list[str] = []
        self.lines_removed: dict = {}
        self.lnks: list[str] = []
        self.lnk_files: list[Path] = []
        self.moved: list[tuple[Path, Path]] = []       # (from, to), in order
        self.snaps: list[_FileSnapshot] = []
        self.reloaded = False
        self.paired = False
        if made is not None:
            made.append(self)

    def _copy_dir(self) -> Path:
        if self.dir is None:
            if not _store_base_ok(self.base):
                raise VoiceKitError("That name can't be kept as a deleted copy.")
            _prune_deleted()
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            d = _deleted_root() / f"{stamp}-{self.base}"
            n = 2
            while d.exists():
                d = _deleted_root() / f"{stamp}-{self.base}-{n}"
                n += 1
            d.mkdir(parents=True)
            self.dir = d
        return self.dir

    def code(self, path: Path) -> None:
        """A file or folder of code: moved into the kept copy."""
        self.result["removed"].append(str(path))
        if self.preview:
            return
        rel = path.relative_to(REPO_ROOT)
        dst = self._copy_dir() / rel
        _move_retrying(path, dst)
        self.moved.append((path, dst))
        self.kept.append(str(rel))

    def data(self, path: Path, quiet: bool = False) -> None:
        """A data or state file: deleted (quiet: a failure is skipped) — moved
        into the staging folder now, gone for good in finish."""
        if self.preview:
            if path.exists():
                self.result["removed"].append(str(path))
            return
        if not path.exists():
            return
        try:
            dst = self._copy_dir() / self._STAGE / path.relative_to(REPO_ROOT)
            _move_retrying(path, dst)
        except FileNotFoundError:
            return
        except OSError:
            if not quiet:
                raise
            return
        self.moved.append((path, dst))
        self.result["removed"].append(str(path))

    def undo(self) -> list[str]:
        """Put back everything this delete changed (before its reload): the
        moved files in reverse order, the registry files' bytes, and the
        kept copy's folder when nothing is left in it. Returns the relative
        names of files that could not be moved back (they stay in the kept
        copy, with a restore.json naming them)."""
        stuck: list[str] = []
        for src, dst in reversed(self.moved):
            try:
                src.parent.mkdir(parents=True, exist_ok=True)
                os.replace(dst, src)
            except OSError:
                stuck.append(str(src.relative_to(REPO_ROOT)))
        self.moved.clear()
        for snap in reversed(self.snaps):
            snap.restore()
        self.snaps.clear()
        if self.dir is not None:
            if stuck:
                try:
                    with open(self.dir / "restore.json", "w", encoding="utf-8", newline="") as f:
                        json.dump({"deleted": "not deleted (a failed delete)", "base": self.base,
                                   "files": stuck,
                                   "note": "Move each file back to the same place under the "
                                           "VoiceKit folder."}, f, ensure_ascii=False, indent=1)
                except OSError:
                    pass
            else:
                shutil.rmtree(self.dir, ignore_errors=True)
        return stuck

    def versions(self, kind: str) -> None:
        """The base's saved versions and the old one-step backup. The folder
        is named after the base, so a base that isn't a plain file name never
        names one (_store_base_ok: an empty base would be the whole store)."""
        paths = [_backup_file(kind, self.base)]
        if _store_base_ok(self.base):
            paths.append(_versions_dir(kind, self.base))
        for p in paths:
            if p.exists():
                self.code(p)

    def lines(self, path: Path, predicate) -> int:
        """Registry lines: recorded for restore.json, then removed."""
        if not path.exists():
            return 0
        hit = [ln for ln in _lf(_read_text_any(path)).split("\n") if predicate(ln)]
        if hit:
            self.lines_removed.setdefault(_rel_path(str(path)), []).extend(hit)
        if self.preview:
            return len(hit)
        if hit:
            self.snaps.append(_FileSnapshot(path))
        return _remove_matching_lines(path, predicate)

    def lnk(self, display_name: str) -> None:
        """A Start Menu entry: removed in finish (it can't be put back)."""
        lnk = VOICE_MACROS / f"{display_name}.lnk"
        if lnk.exists():
            self.result["removed"].append(str(lnk))
            self.lnks.append(lnk.name)
            if not self.preview:
                self.lnk_files.append(lnk)

    def reload(self, what: str) -> dict:
        if self.preview:
            return {}
        self.reloaded = True           # from here on nothing is undone
        return _reload_reply(_reload_outcome(what))

    def log(self, text: str) -> None:
        if self.preview:
            return
        try:
            log(text)
        except OSError:
            if not self.reloaded:
                raise                      # before the reload: undone, nothing deleted
            # Past the reload the delete is done: a missing activity line
            # is said, never a failed call (or an error naming the log).
            self.result["note"] = ((self.result.get("note", "") + " ").lstrip()
                                   + "Its line in logs\\created.log couldn't be written.")

    def finish(self, name: str) -> dict:
        """The reply: a preview's would_remove, or the delete's own with
        kept_copy (and restore.json written beside the moved files)."""
        res = self.result
        if self.preview:
            out = {"type": res["type"], "would_remove": list(res["removed"]),
                   "note": _CONFIRM_NOTE}
            return out
        self.reloaded = True               # past undo: the files go for good now
        if self.dir is not None:
            shutil.rmtree(self.dir / self._STAGE, ignore_errors=True)
        left = []
        for lnk in self.lnk_files:
            try:
                lnk.unlink(missing_ok=True)
            except OSError:
                left.append(lnk)
        for lnk in left:
            res["removed"].remove(_rel_path(str(lnk)))
            self.lnks.remove(lnk.name)
            res["note"] = ((res.get("note", "") + " ").lstrip()
                           + f"Its Start Menu entry '{lnk.stem}' couldn't be removed "
                             f"(in use): delete it by hand.")
        if self.dir is not None and not (self.kept or self.lines_removed):
            shutil.rmtree(self.dir, ignore_errors=True)
        if self.kept or self.lines_removed:
            d = self._copy_dir()
            info = {"deleted": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "type": self.type, "name": name, "base": self.base,
                    "files": self.kept,
                    "note": ("To restore: move each file back to the same place under the "
                             "VoiceKit folder, put the lines back in their files, then "
                             "reload VoiceKit. Removed Start Menu entries are made again by "
                             "saving the automation (or New Automation).")}
            if self.lines_removed:
                info["lines"] = self.lines_removed
            if self.lnks:
                info["start_menu"] = self.lnks
            try:
                with open(d / "restore.json", "w", encoding="utf-8", newline="") as f:
                    json.dump(info, f, ensure_ascii=False, indent=1)
                where = "(restore.json says where each file was)"
            except OSError:                # done already: said, never raised with its path
                where = ("(its restore.json couldn't be written: each file sits under the "
                         "same folders it came from)")
            res["kept_copy"] = _rel_path(str(d))
            res["note"] = ((res.get("note", "") + " ").lstrip()
                           + f"Its code is kept for {DELETED_KEEP_DAYS} days in kept_copy "
                             f"{where}.")
        if self.paired:
            res["voice_pairing"] = ("Remove its Voice Access shortcut by hand (say \"show "
                                    "voice shortcuts\"): no tool can.")
        return res


class _Removed(list):
    """delete_automation's 'removed' list: each file as a short name a caller
    can read ('macros\\X.ahk', 'Start Menu: X.lnk' — _rel_path), never the full
    path; other entries ('snippet /sig') as they are."""

    def append(self, item):
        super().append(_rel_path(item) if isinstance(item, str) and os.path.isabs(item)
                       else item)


_DELETE_TYPES =("launch_macro", "workflow", "hotkey_module", "snippet", "ai_action")


def _delete_kind_hit(name: str, t: str) -> bool:
    """Whether an automation of type `t` exists under `name` exactly (no
    prefix handling) — what delete_automation would find to remove. Read
    only. Snippets.ahk is read where it is, never seeded, and VoiceKit's own
    hotkeys\\ files never count as a module."""
    n = _given(name)
    if t == "snippet":
        abbrev = re.sub(r"\s", "", n)
        snip = REPO_ROOT / "hotkeys" / "Snippets.ahk"
        if not abbrev or not snip.exists():
            return False
        return bool(re.search(rf"^[ \t]*:[^:\n]*:{re.escape(abbrev)}::", _read_text_any(snip),
                              re.MULTILINE | re.IGNORECASE))
    if _twin_only(n):
        return False            # 'Zq!' with no file spelled so: Zq is another automation
    try:
        base = _resolve_existing_base(n, t)
    except VoiceKitError:
        return False
    if not base:
        return False
    if t == "hotkey_module":
        # A module whose file is gone still answers to its own name while
        # its registry lines remain (what the delete removes).
        return base.lower() not in RESERVED_MODULE_BASES and (
            _module_file(base).exists() or _module_registered(base))
    kind = _macro_info(base)[2]
    if t == "workflow":
        return _steps_file(base).exists() or kind == "workflow_stub"
    if t == "ai_action":
        return kind == "ai_action" or (not kind and _prompt_file(base).exists())
    return kind in ("opens", "raw_script", "tool")          # launch_macro


def _modules_by_phrase(name: str) -> list[str]:
    """Stems of the hotkey modules whose Voice Access phrase in
    bridge-map.txt is `name` (caseless, runs of spaces as one) but whose
    own name isn't — the module a run of that phrase would start. A
    companion (Foo.hotkey) or a nested path is never one."""
    want = re.sub(r"\s+", " ", _given(name)).lower()
    if not want:
        return []
    try:
        own = _resolve_existing_base(name, "hotkey_module").lower()
    except VoiceKitError:
        own = ""
    out: list[str] = []
    for e in get_bridge_map()["entries"]:
        st = re.sub(r"(?i)^hotkeys\\|\.ahk$", "", e.get("file", ""))
        if (re.sub(r"\s+", " ", str(e.get("phrase", ""))).strip().lower() == want
                and st and "." not in st and "\\" not in st and not st.startswith("_")
                and st.lower() != own and st.lower() not in [o.lower() for o in out]):
            out.append(st)
    return out


def _delete_target(name: str, type: str | None) -> tuple[str, str]:
    """(name, type) delete_automation acts on.

    Only the name AS GIVEN is ever deleted — never the name without a
    leading 'open ': a retried, stale or mistaken 'Open X' must not land on
    X once 'Open X' is gone. When nothing answers to the name as given but
    the name without 'open ' (or 'open loop ') exists, the call is refused
    saying what to pass (_phrase_refusal), also when that one is another
    type (the type to pass is named).

    With a type: the name as given (a name that is another kind is refused
    by the type's branch, saying what it is). Without one (None / ""): the
    candidates are the automations whose own name is the name as given, of
    any kind, plus a hotkey module whose Voice Access PHRASE (bridge-map.txt)
    is that name; exactly one own-name candidate is deleted. Several, or a
    phrase match, are refused listing each with the name and type= to pass,
    and nothing is deleted. Nothing at all: the not-found sentence with
    close names. Never a guess: what is deleted is always an automation the
    caller named, and what is protected is unchanged."""
    given = _given(name)
    t = str(type).strip() if type is not None else ""
    if t != "snippet":
        spacing = _spacing_refusal(given, "delete")
        if spacing:
            raise VoiceKitError(spacing)
    if t:
        if t in _DELETE_TYPES and t != "snippet":
            # 'Zq!' with no file spelled so: its cleaned twin is another one.
            twin = _twin_refusal(given, "delete", [t])
            if twin:
                raise VoiceKitError(twin)
        if t in _DELETE_TYPES and not _delete_kind_hit(given, t):
            if not _exists_as_anything(given):
                rest = _stripped_existing(given)
                if rest:
                    raise VoiceKitError(_phrase_refusal(given, rest, "delete", t,
                                                        module_tool=t == "hotkey_module"))
            # A module's Voice Access phrase: that module is named (by its own
            # name), also when the phrase is another kind's name — never a
            # leftover body of this name, which the delete removes.
            lit = re.sub(r"\s", "", given).lower()
            note = (_phrase_module_note(given, "delete")
                    if t == "hotkey_module"
                    and not any(s.lower() == lit for s in _body_stems()) else "")
            if note:
                kinds = _kinds_of(given)
                if kinds:
                    disp = _existing_display(given, kinds)
                    raise VoiceKitError(
                        f"No hotkey module named '{given}' to delete. '{disp}' exists "
                        f"({_kind_phrase(disp, kinds)}), not a hotkey module. {note} "
                        f"Nothing was changed.")
                raise VoiceKitError(f"Nothing named '{given}' to delete. {note} "
                                    f"Nothing was changed.")
        return name, t
    found = [(given, k) for k in _DELETE_TYPES if _delete_kind_hit(given, k)]
    by_phrase = _modules_by_phrase(given)
    if not found and not by_phrase:
        twin = _twin_refusal(given, "delete", "any")
        if twin:
            raise VoiceKitError(twin)
        # A module body left behind after its module went answers to its
        # own name: deleting it removes that leftover, never another module.
        try:
            left_base = _require_name(given)[1]
        except VoiceKitError:
            left_base = ""
        lit = re.sub(r"\s", "", given).lower()
        if any(s.lower() in (lit, left_base.lower()) for s in _body_stems()) \
                and not _twin_only(given):
            return given, "hotkey_module"
    if len(found) == 1 and not by_phrase:
        return found[0]
    if found or by_phrase:
        def shown(nm: str, k: str) -> str:      # a snippet by its abbreviation
            return re.sub(r"\s", "", nm) if k == "snippet" else nm

        listed = [f"{_KIND_WORDS[k]} named '{shown(nm, k)}' — delete_automation('{nm}', "
                  f"type='{k}')" for nm, k in found]
        listed += [f"a hotkey module '{space_out(st)}' whose Voice Access phrase is "
                   f"'{given}' — delete_automation('{space_out(st)}', type='hotkey_module')"
                   for st in by_phrase]
        rest = _stripped_existing(given)
        if rest and not found:
            listed += [f"{_KIND_WORDS[k]} named '{rest}' — delete_automation('{rest}', "
                       f"type='{k}')" for k in _kinds_of(rest)]
        if len(listed) == 1:
            raise VoiceKitError(
                f"'{given}' isn't the name of an automation: it is {listed[0]}. "
                f"Nothing was deleted.")
        raise VoiceKitError(
            f"'{given}' matches more than one automation: {'; '.join(listed)}. Nothing was "
            f"deleted — call it again with the name and type of the one to remove.")
    rest = _stripped_existing(given)
    if rest:
        raise VoiceKitError(_phrase_refusal(given, rest, "delete"))
    try:
        base = _require_name(given)[1]
    except VoiceKitError:
        base = ""
    raise VoiceKitError(f"Nothing named '{given}' to delete — list_automations shows what "
                        f"exists.{_close_matches(base, 'any') if base else ''}")


@_serialized
def delete_automation(name: str, type: str | None = None, confirm: bool = False) -> dict:
    """Remove an automation and its artifacts (including a companion hotkey
    assigned in the home window). `type` is one of
    launch_macro | workflow | hotkey_module | snippet | ai_action, or None /
    "" when the name matches exactly one kind (_delete_target).

    Its code is moved into a kept copy (_DeleteOps: logs\\deleted\\, 30 days,
    kept_copy in the reply); data and state files are deleted. With [MCP]
    ConfirmDeletes=1 (confirm_deletes) a call without confirm=True only says
    what would go (would_remove) and changes nothing."""
    name, type = _delete_target(name, type)
    result = {"type": type, "removed": _Removed()}
    preview = confirm is not True and confirm_deletes()
    made: list = []
    try:
        return _delete_run(name, type, result, preview, made)
    except BaseException as e:
        # All or nothing (_DeleteOps): before its reload, a delete that fails
        # puts back what it moved and says nothing was deleted — no path in
        # the text (the files are named in the reply's own fields only).
        # Every op not yet past its reload is undone — also one whose first
        # move failed, so its empty kept-copy folder goes too.
        ops = [o for o in made if not o.preview and not o.reloaded]
        stuck = [s for o in ops for s in o.undo()]
        why = (e.strerror if isinstance(e, OSError) and e.strerror else
               str(e) if isinstance(e, VoiceKitError) else _exc_name(e))
        if stuck:
            raise VoiceKitError(
                f"The delete failed partway ({why}) and {len(stuck)} file(s) couldn't be "
                f"put back; they are in logs\\deleted\\ with a restore.json saying where each "
                f"belongs. Nothing else was deleted.") from None
        if isinstance(e, VoiceKitError) or not (ops or isinstance(e, Exception)):
            raise
        if any(not o.preview and o.reloaded for o in made):
            raise VoiceKitError(
                f"It was deleted, but a step after that failed ({why}); its code is in "
                f"logs\\deleted\\ for {DELETED_KEEP_DAYS} days.") from None
        raise VoiceKitError(
            f"Nothing was deleted: one of its files couldn't be moved ({why} — another "
            f"program may have it open). Close it and try again.") from None


def _exc_name(e: BaseException) -> str:
    return type(e).__name__


def _delete_run(name: str, type: str, result: dict, preview: bool, made: list) -> dict:
    """delete_automation's work, every change through a _DeleteOps listed in
    `made` (so a failure can be undone)."""
    if type == "snippet":
        abbrev = re.sub(r"\s", "", name.strip())
        snip = _snippets_file()
        text = _read_text_any(snip) if snip.exists() else ""
        # Case-insensitive like the GUI (hotstrings themselves fire caselessly).
        pat = re.compile(rf"^:[^:]*:{re.escape(abbrev)}::(.*)$", re.IGNORECASE)
        matches = [m for m in (pat.match(ln.strip()) for ln in text.split("\n")) if m]
        if not matches:
            raise VoiceKitError(f"No snippet '{abbrev}' found.")
        # A code-block snippet's line is ':*:abbrev:: {' — removing just that
        # line orphans the block, Snippets.ahk stops loading, and the reload
        # below would take down EVERY hotkey and snippet. Refuse, like Home does.
        if any(m.group(1).strip() in ("{", "") for m in matches):
            raise VoiceKitError(
                f"'{abbrev}' is a code-block (dynamic) snippet — deleting its line would break "
                f"Snippets.ahk and every hotkey with it. Edit hotkeys\\Snippets.ahk by hand "
                f"and remove the whole block instead.")
        ops = _DeleteOps(re.sub(r"[^\w\-]", "", abbrev, flags=re.A) or "snippet", type,
                         result, preview, made)
        snap = _FileSnapshot(snip)              # roll back — never reload a broken file
        try:
            ops.lines(snip, lambda ln: pat.match(ln.strip()) is not None)
            if not preview:
                ok, err = validate_ahk(str(snip))
                if not ok:
                    raise VoiceKitError(f"Removing '{abbrev}' would break Snippets.ahk, so it "
                                        f"was rolled back:\n{err}")
        except BaseException:
            snap.restore()
            raise
        result["removed"].append(f"snippet {abbrev}")
        result.update(ops.reload("the removal"))
        ops.log(f"deleted snippet | {abbrev}")
        return ops.finish(abbrev)

    # The real on-disk stem, not clean_phrase's: 'WebScrapeDemo' must stay
    # 'WebScrapeDemo' (not 'Webscrapedemo') for .lnk names and line matches.
    base = _resolve_existing_base(name, type)
    # The protection is for the tool's script in macros\ (as on the AHK
    # side): a hotkey module that happens to share the name is the user's own,
    # and a workflow of that name loses its own files below, never the tool.
    tool = base.lower() in _DELETE_PROTECTED_LOWER
    if tool and type in ("launch_macro", "ai_action"):
        raise VoiceKitError(f"'{base}' is part of VoiceKit itself and can't be deleted"
                            + (" (it can still be changed with update_macro / edit_macro)."
                               if base.lower() not in _BUILTINS_LOWER else "."))
    ops = _DeleteOps(base, type, result, preview, made)

    if type == "hotkey_module":
        # Checked before anything is touched: hotkeys\Snippets.ahk holds every
        # snippet the user has, and deleting it as a "module" would wipe them all.
        if base.lower() in RESERVED_MODULE_BASES:
            raise VoiceKitError(
                f"'{base}' is one of VoiceKit's own files in hotkeys\\ and can't be deleted "
                f"as a module — hotkeys\\Snippets.ahk holds every snippet you have. Delete "
                f"a single snippet with type='snippet'.")
        module = _module_file(base)
        existed = module.exists()
        rel = f"hotkeys\\{base}.ahk"
        # Refused before anything is touched (its body, backup, status): a
        # name that is no module — no file and no registry line — never
        # loses a same-named body file to a mistyped `type`.
        body = REPO_ROOT / _body_rel(base)
        draft = REPO_ROOT / _draft_rel(base)
        # Its last status line, any pending stop flag and its last-run record
        # too (the AHK side, DeleteHotkeyModuleArtifacts, does the same): a
        # module later given this name must not show the deleted one's
        # progress as its own.
        state = (_body_status_file(base), _body_stop_file(base), _body_lastrun_file(base))
        if not existed and not any(
                any(match(ln, rel) for ln in _read_text_any(f).splitlines())
                for f, match in ((_hotkeys_index(), _include_targets),
                                 (_bridge_map_file(), _map_line_targets)) if f.exists()):
            if not body.exists() or _macro_info(base)[2] or _steps_file(base).exists():
                # Another kind by this name keeps a stray body file: a
                # mistyped `type` removes nothing of it.
                raise VoiceKitError(f"No hotkey module '{base}' found — nothing was deleted."
                                    f"{_near_miss(base, 'hotkey_module')}")
            # Only the body of a module that is gone is left: it goes (with
            # its draft, versions, status and stop files), and nothing else
            # is touched.
            ops.code(body)
            if draft.exists():
                ops.code(draft)
            ops.versions(_MODULE_BACKUPS)
            for leftover in state:
                ops.data(leftover, quiet=True)
            result["note"] = ("Only a leftover body was there: the module file and its "
                              "registry lines were already gone.")
            ops.log(f"deleted hotkey body leftover | {base}")
            return ops.finish(name)
        if existed:
            ops.code(module)
        for code_file in (body, draft):      # isolated modules keep their steps here
            if code_file.exists():
                ops.code(code_file)
        ops.versions(_MODULE_BACKUPS)        # the saved versions (and the old backup)
        for leftover in state:
            ops.data(leftover, quiet=True)
        n = ops.lines(_hotkeys_index(), lambda ln: _include_targets(ln, rel))
        n += ops.lines(_bridge_map_file(), lambda ln: _map_line_targets(ln, rel))
        if not existed and n == 0:
            raise VoiceKitError(f"No hotkey module '{base}' found — nothing was deleted.")
        if n:
            result["removed"].append(f"{n} registry line(s) for {rel} "
                                     f"(hotkeys\\_index.ahk, bridge-map.txt)")
        ops.paired = True
        result.update(ops.reload("the removal"))
        ops.log(f"deleted hotkey | {base}")
        return ops.finish(name)

    if type == "workflow":
        steps_file = _steps_file(base)
        macro, _txt, kind = _macro_info(base)
        is_stub = kind == "workflow_stub"
        # Cross-guard BEFORE touching anything: a same-named launch macro / AI
        # action must not lose its Start Menu shortcut to a mistyped `type`.
        if kind and not is_stub and not tool:
            hint = "ai_action" if kind == "ai_action" else "launch_macro"
            raise VoiceKitError(f"'{base}' isn't a workflow — delete it with type='{hint}'.")
        if not steps_file.exists() and (tool or not is_stub):
            raise VoiceKitError(f"No workflow named '{base}' found — nothing was deleted."
                                f"{_near_miss(base, 'workflow')}")
        if steps_file.exists():
            ops.code(steps_file)
        for data in (f"{base}.inputs.csv", f"{base}.results.csv"):   # sheet + results overflow
            ops.data(REPO_ROOT / "workflows" / data)
        # Unsaved loop results (lib\WorkflowLoop.ahk's journal): left behind they
        # would be merged into the sheet of the NEXT workflow given this name.
        jdir = REPO_ROOT / "logs" / "loop-journal"
        if jdir.is_dir():
            for p in jdir.glob(f"{base}.*.jnl"):
                if re.fullmatch(re.escape(base) + r"\.\d{14}-\d+\.jnl", p.name, re.I):
                    # a live loop may be appending right now; never let that
                    # abort the delete midway
                    ops.data(p, quiet=True)
        # A tool's name (lib\_Common.ahk DeleteWorkflowArtifacts' rule) keeps
        # the tool's script, its Start Menu entry and its companion hotkey;
        # only the workflow's own files and its loop entry go.
        if is_stub and not tool:
            ops.code(macro)
        disp = space_out(base)
        if not tool:
            ops.lnk(disp)
        ops.lnk(f"loop {disp}")                  # companion loop entry
        if not tool:
            _remove_companion_hotkey(base, result, ops)   # companion hotkey, if assigned
        ops.log(f"deleted workflow | {disp}")
        return ops.finish(name)

    if type == "ai_action":
        macro = _macro_file(base)
        prompt_file = _prompt_file(base)
        if not macro.exists() and not prompt_file.exists():
            raise VoiceKitError(f"No AI action '{base}' found.{_near_miss(base, 'ai_action')}")
        kind = _macro_info(base)[2] if macro.exists() else ""
        # Cross-guard, as the workflow and launch_macro branches have: a
        # same-named macro that ISN'T an AI action is never deleted as one.
        if kind and kind != "ai_action":
            hint = "workflow" if kind == "workflow_stub" else "launch_macro"
            what = "a workflow" if kind == "workflow_stub" else "a launch macro"
            if not prompt_file.exists():
                raise VoiceKitError(f"'{base}' is {what}, not an AI action — delete it with "
                                    f"type='{hint}'.")
            # Only a stray prompt file by its name: that goes, the macro stays.
            ops.code(prompt_file)
            result["note"] = (f"Only the prompt file went: macros\\{base}.ahk is {what}, "
                              f"not an AI action, and was kept (type='{hint}' deletes it).")
            ops.log(f"deleted ai-action prompt | {base}")
            return ops.finish(name)
        for code_file in (macro, prompt_file):
            if code_file.exists():
                ops.code(code_file)
        ops.versions(_MACRO_BACKUPS)
        for nm in _lnk_names(name, base):
            ops.lnk(nm)
        _remove_companion_hotkey(base, result, ops)
        ops.log(f"deleted ai-action | {base}")
        return ops.finish(name)

    if type == "launch_macro":
        macro, _txt, kind = _macro_info(base)
        if not kind:
            raise VoiceKitError(f"No launch macro '{base}' found."
                                f"{_near_miss(base, 'macro')}")
        if kind == "workflow_stub":
            raise VoiceKitError(f"'{base}' is a workflow, not a launch macro — "
                                f"delete it with type='workflow'.")
        if kind == "ai_action":
            raise VoiceKitError(f"'{base}' is an AI action — delete it with "
                                f"type='ai_action' so its prompt file goes too.")
        ops.code(macro)
        ops.versions(_MACRO_BACKUPS)          # the saved versions (and the old backup)
        # Launch shortcut may be named by phrase or SpaceOut(base); try both.
        for nm in _lnk_names(name, base):
            ops.lnk(nm)
        _remove_companion_hotkey(base, result, ops)
        ops.log(f"deleted macro | {base}")
        return ops.finish(name)

    raise VoiceKitError(f"Unknown automation type '{type}'.")


def _lnk_names(name: str, base: str) -> set:
    """The Start Menu entry names a deleted macro `base` may have: its
    SpaceOut name, and the cleaned phrase of the name given — only when that
    phrase IS this macro's (a literal 'Zq!' deleting macros\\Zq!.ahk must
    not take Zq.lnk, which belongs to macros\\Zq.ahk)."""
    names = {space_out(base)}
    phrase = clean_phrase(name)
    if to_base(phrase).lower() == base.lower():
        names.add(phrase)
    return names
