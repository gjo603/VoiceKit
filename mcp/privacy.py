"""VoiceKit MCP privacy masking (WP9 phase 2).

Tool results go to a cloud model, and on a PC that handles client files the names of files
and folders ARE client data (`Documents\\Clients\\Smith John\\2025 Invoice
Smith.pdf`). Phase 1 (voicekit_writer.normalize_paths, always on) already
turns the profile / temp prefixes into %USERPROFILE% / %TEMP%; this module is
phase 2, applied once, in server._guard, to every response and every error:

  * paths mode (the DEFAULT when settings.ini says nothing): every file and
    folder name under the user profile (and under each extra MaskRoot) becomes
    a stable token that keeps the extension — <dir#1c2e>, <file#3a9f>.pdf.
    Readable on purpose: the well-known profile folders (Desktop, Documents,
    AppData, OneDrive - <org>, ...), the VoiceKit root and everything under it
    (macro/workflow/module names are the user's automation names, and the agent
    needs them to work), the Voice Macros Start Menu folder, and Python /
    program folders. The same names are then masked where they appear BARE
    elsewhere in the same response (an Out() that prints just the file name)
    — never an argument key before '=', never inside a readable path, a
    one-word name only as spelled or in ALL CAPS, and never an everyday word
    or an automation's own name. Fields that name files outside any path
    (status lines, log lines, dialogs, window titles: protect's
    text_fields) have their file names and a title's document part masked.
  * strict mode = paths + SSN / EIN patterns -> <ssn#..> / <ein#..>, one-way.
  * off = phase 1 only.

The mode lives in logs\\settings.ini [Privacy] Mode=paths|strict|off, plus
MaskRoots=D:\\Clients;\\\\server\\share (semicolon list). No tool can change
it — only the file. Tokens are HMAC-SHA256 of the case-folded name under a
per-install random key (logs\\privacy.key); the token -> name map lives in
logs\\privacy-tokens.json so a token handed back as INPUT expands to the real
name locally (expand_tokens). reveal() is the audited way to read one; a
tool's unmask=[tokens] shows just those tokens in clear in its own answer
(unmask_spec + protect), and a blanket unmask=True is refused unless
[Privacy] AllowBlanketUnmask=1.

What this is NOT: data-loss prevention. It stops INCIDENTAL leakage (paths in
listings, errors, logs, snippet output). A snippet that deliberately Out()s a
document's text sends that text, and a client name that never appears as part
of a masked path, nor as a file name or window title in a text field, is not
caught (strict mode adds the ID patterns, and a script's own message box as
its length only).

Deliberately free of any voicekit_writer import: the writer imports this
module (expand_user_paths), and the server uses both.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import tempfile
import threading
from urllib.parse import unquote
import time
from datetime import datetime
from pathlib import Path, PurePath

DEFAULT_ROOT = Path(os.environ.get("VOICEKIT_ROOT", Path(__file__).resolve().parent.parent))

# Test hooks: a fake profile / temp folder (None = the real ones). The
# conformance tests point these at a sandbox so they never depend on (or
# write tokens for) the real profile.
PROFILE_OVERRIDE: str | None = None
TEMP_OVERRIDE: str | None = None

MODES = ("off", "paths", "strict")
DEFAULT_MODE = "paths"
TOKEN_MIN_HEX = 6          # grows per name, only on a collision (6 hex: a
                           # collision is rare even at the map cap, which
                           # matters if the map is ever rebuilt — see _assign)
TOKEN_MAX_HEX = 12
ID_TOKEN_HEX = 6
MAP_CAP = 20000            # names kept in privacy-tokens.json (oldest dropped)
RETIRED_CAP = 100000       # trimmed token ids never handed out again
AUDIT_CAP_BYTES = 262144   # privacy-audit.log: past this, keep the newest half
REVEAL_MAX_CHARS = 4096

KEY_FILE = "privacy.key"
MAP_FILE = "privacy-tokens.json"
AUDIT_FILE = "privacy-audit.log"


class PrivacyError(ValueError):
    """A token that can't be used where it was passed (unknown, one-way, or
    baked into saved code). A ValueError, so server._guard turns it into a
    ToolError like every other bad input."""


# ---------------------------------------------------------------------------
# Where things are
# ---------------------------------------------------------------------------
def _clean_dir(p: str) -> str:
    p = (p or "").strip().strip('"')
    if len(p) > 3:
        p = p.rstrip("\\/")
    return p


def profile_dir() -> str:
    if PROFILE_OVERRIDE:
        return _clean_dir(PROFILE_OVERRIDE)
    return _clean_dir(os.environ.get("USERPROFILE", "") or str(Path.home()))


def temp_dir() -> str:
    if TEMP_OVERRIDE:
        return _clean_dir(TEMP_OVERRIDE)
    return _clean_dir(tempfile.gettempdir())


# Test hook: the shell folders' real locations (None = read the registry).
KNOWN_FOLDERS_OVERRIDE: list | None = None
_KNOWN_FOLDERS_CACHE: dict = {}
# HKCU ...\Explorer\User Shell Folders values for Desktop, Documents,
# Downloads, Pictures, Videos, Music.
_SHELL_FOLDER_VALUES = ("Desktop", "Personal", "{374DE290-123F-4565-9164-39C4925E467B}",
                        "My Pictures", "My Video", "My Music")


def redirected_folders(profile: str) -> list[str]:
    """The user's Desktop / Documents / Downloads / ... when they are NOT
    under the profile — folder redirection to a server share (common in
    offices on a domain) or to another drive. They hold the same client files
    as a local Documents would, so they are masked like an implicit MaskRoot.
    Read once per process (a redirection change needs a restart anyway)."""
    if KNOWN_FOLDERS_OVERRIDE is not None:
        found = list(KNOWN_FOLDERS_OVERRIDE)
    else:
        if "real" not in _KNOWN_FOLDERS_CACHE:
            got = []
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                                    r"\User Shell Folders") as k:
                    for v in _SHELL_FOLDER_VALUES:
                        try:
                            val, _t = winreg.QueryValueEx(k, v)
                        except OSError:
                            continue
                        if isinstance(val, str) and val.strip():
                            got.append(_clean_dir(os.path.expandvars(val)))
            except (ImportError, OSError):
                pass
            _KNOWN_FOLDERS_CACHE["real"] = got
        found = _KNOWN_FOLDERS_CACHE["real"]
    pn = _norm(profile)
    return [f for f in found if f and not _under(_norm(f), pn)
            and (re.match(r"^[A-Za-z]:\\.", f) or f.startswith("\\\\"))]


def _logs(root) -> Path:
    return Path(root or DEFAULT_ROOT) / "logs"


def _norm(p: str) -> str:
    """Caseless, backslashed, no trailing separator — for prefix compares."""
    p = (p or "").replace("/", "\\")
    if len(p) > 3:
        p = p.rstrip("\\")
    return p.casefold()


def _under(p: str, q: str) -> bool:
    """p is q or inside it (both already _norm'd)."""
    return bool(q) and (p == q or p.startswith(q.rstrip("\\") + "\\"))


# ---------------------------------------------------------------------------
# Settings: logs\settings.ini [Privacy] — read at each call, mtime-cached
# ---------------------------------------------------------------------------
_SETTINGS_CACHE: dict = {}
_LOCK = threading.RLock()


def _decode_any(raw: bytes) -> str:
    """AutoHotkey's IniWrite creates settings.ini as UTF-16LE with a BOM; a
    hand edit in Notepad may leave UTF-8 or ANSI. Never raises: a bad byte
    after a BOM, or a UTF-16 file caught mid-rewrite (odd length), decodes
    with U+FFFD there instead."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_ini(text: str, first_line_hidden: bool = False,
              every: dict | None = None) -> tuple[dict, list]:
    """logs\\settings.ini read the way AutoHotkey's IniRead (the Win32
    GetPrivateProfileString) reads it, so the MCP never sees a different
    setting than VoiceKit does. That file is shared by every part of VoiceKit
    (Studio, AI, Theme, ...), so one odd line must not cost the rest. Rules,
    each checked against the Win32 call: section names and keys are caseless
    and trimmed; a line starting with ';' or '#' is a comment; a line that
    isn't [Section] or Name=value, and a key above the first section, are
    skipped; text after a header's ']' is ignored, and a header with no ']'
    names the section with the rest of its line ('[Privacy' is Privacy); on a
    duplicate key the FIRST value wins, and a section written a second time
    is ignored entirely. Values are trimmed, nothing else (quotes are the
    caller's: see unquote).

    first_line_hidden: the file starts with a UTF-8 byte-order mark, which
    the Win32 call reads as three ANSI characters, so line 1 is not a header
    to it.

    every: when a dict is passed, it is filled with EVERY value of every key
    in every occurrence of a section, hidden line 1 included, as
    {section_lower: {key_lower: [values in file order]}} \u2014 so a caller can
    refuse to let a duplicate weaken a setting.

    Returns ({section_lower: {key_lower: value}} as the Win32 call sees it,
    [(section_lower, line number) of each skipped line])."""
    sections: dict = {}
    skipped: list = []
    cur = None                  # the section the Win32 call puts this line in
    cur_all = None              # the header written above this line
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip().lstrip("\ufeff")
        if not s or s[0] in ";#":
            continue
        if s.startswith("["):
            end = s.find("]")
            name = (s[1:end] if end >= 0 else s[1:]).strip().lower()
            cur_all = name
            if every is not None:
                every.setdefault(name, {})
            if n == 1 and first_line_hidden:
                cur = None
            elif name in sections:
                cur = ""                # a repeated section: the Win32 call skips it
            else:
                cur = name
                sections[name] = {}
            continue
        key, eq, val = s.partition("=")
        key = key.strip().lower()
        if not eq or not key or cur_all is None:
            skipped.append((cur_all or "", n))
            continue
        if every is not None:
            every[cur_all].setdefault(key, []).append(val.strip())
        if cur:
            sections[cur].setdefault(key, val.strip())
    return sections, skipped


def unquote(value: str) -> str:
    """A value the way the Win32 profile call hands it over: one matching
    pair of ' or " around it is removed. Then trimmed, which the call does
    not do inside the quotes \u2014 the looser reading, so Mode=" strict " is
    strict rather than an unknown word."""
    v = (value or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    return v.strip()


def _ini_text(raw: bytes) -> tuple[str, bool, bool]:
    """(decoded text, line 1 hidden from the Win32 call, the read is suspect:
    a BOM'd file held bytes that aren't text \u2014 a hand edit gone wrong, or
    a UTF-16 file caught mid-save)."""
    text = _decode_any(raw)
    bom8 = raw[:3] == b"\xef\xbb\xbf"
    suspect = "\ufffd" in text and (bom8 or raw[:2] in (b"\xff\xfe", b"\xfe\xff"))
    return text, bom8, suspect


def read_ini(path) -> tuple[dict, list]:
    """parse_ini of a file in any encoding VoiceKit meets (UTF-16 from
    IniWrite, UTF-8, ANSI). Raises OSError when the file can't be read."""
    text, hidden, _suspect = _ini_text(Path(path).read_bytes())
    return parse_ini(text, first_line_hidden=hidden)


def _expand_env(s: str) -> str:
    def sub(m):
        k = m.group(1).upper()
        if k == "USERPROFILE":
            return profile_dir()
        if k in ("TEMP", "TMP"):
            return temp_dir()
        return os.environ.get(m.group(1), m.group(0))
    return re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", sub, s)


_SETTINGS_LAST_GOOD: dict = {}     # str(ini) -> the settings of its last clean read
_SETTINGS_SUSPECT: dict = {}       # str(ini) -> (cache key, settings, monotonic time)
_SUSPECT_HOLD_S = 2.0              # a damaged file costs one retry cycle per this long
_STRICTNESS = {"off": 0, "paths": 1, "strict": 2}
_READ_TRIES = 3                    # a sharing violation (an AV scan, a backup) is brief
_READ_RETRY_S = 0.05
_YES = ("1", "true", "yes", "on")


def _join_note(*parts) -> str:
    return " ".join(p for p in parts if p)


def _weaker(a: dict, b: dict) -> bool:
    """a protects less than b: a looser mode, one of b's mask roots gone, or
    a blanket unmask b did not grant."""
    if _STRICTNESS[a["mode"]] < _STRICTNESS[b["mode"]]:
        return True
    if a["allow_blanket_unmask"] and not b["allow_blanket_unmask"]:
        return True
    have = {r.casefold() for r in a["mask_roots"]}
    return any(r.casefold() not in have for r in b["mask_roots"])


def _half_written(text: str, hidden: bool) -> str:
    """Why one decoded settings.ini looks like a file caught mid-save, or ''
    when it reads as whole. A rewrite empties the file and then writes it
    again, so a read in between can see: a [Privacy] header with nothing
    after it; Mode= with no value yet; or a last line with no line end that
    could be a cut privacy setting (inside the [Privacy] section, or a
    header that may be the start of '[Privacy]'). Only '\\n' ends a line
    here: a lone final '\\r' is a CRLF cut between its two characters.
    IniWrite (the Connect Claude dialog) always ends the file with a line
    end and never leaves it empty; Notepad saves without a final line end.
    So an empty file, and a last line with no line end anywhere else, are
    whole. A file with no [Privacy] section is a fresh install: whole, and
    read as the default. A cut that lands exactly at a line end looks whole
    here; settings() catches the one that would weaken the last clean read."""
    if not text.lstrip("﻿").strip():
        return ""
    every: dict = {}
    parse_ini(text, first_line_hidden=hidden, every=every)
    if any(not unquote(v) for v in (every.get("privacy") or {}).get("mode", [])):
        return "settings.ini [Privacy] has Mode= with no value"
    cur = None                  # the section of the line being read
    for line in text.splitlines():
        s = line.strip().lstrip("﻿")
        if s.startswith("["):
            end = s.find("]")
            cur = (s[1:end] if end >= 0 else s[1:]).strip().lower()
    lines = [ln.strip().lstrip("﻿") for ln in text.splitlines()]
    while lines and (not lines[-1] or lines[-1][0] in ";#"):
        lines.pop()
    if cur == "privacy" and lines and lines[-1].startswith("["):
        return "settings.ini ends right after its [Privacy] header"
    if not text.endswith("\n"):
        tail = re.sub(r"\s+", "", (text.splitlines() or [""])[-1].lstrip("﻿")).lower()
        if cur == "privacy" or (tail.startswith("[") and "[privacy]".startswith(tail)):
            return "settings.ini ends in the middle of a line"
    return ""


def _privacy_from(text: str, hidden: bool) -> dict:
    """The [Privacy] settings of one decoded settings.ini. Never weaker than
    any reading of the file: VoiceKit's own dialog reads it through the Win32
    call (the first section, the first value), a hand edit can leave a second
    [Privacy] section or a duplicate key, and a UTF-8 byte-order mark hides
    the first section from the Win32 call (so the dialog's IniWrite appends a
    second one). So: Mode is the strictest of every value written and of the
    Win32 call's reading (missing = the default, paths); AllowBlanketUnmask
    holds only when the Win32 call's reading and every value written allow
    it; MaskRoots is every root of every value."""
    every: dict = {}
    sections, skipped = parse_ini(text, first_line_hidden=hidden, every=every)
    seen = sections.get("privacy") or {}
    allv = every.get("privacy") or {}
    notes = []
    bad = [n for s, n in skipped if s == "privacy"]
    if bad:
        notes.append(f"settings.ini [Privacy] line {bad[0]} isn't Name=value — ignored.")
    first = (text.splitlines() or [""])[0].strip().lstrip("﻿").lower()
    if hidden and first.startswith("[") and \
            (first[1:first.find("]")] if "]" in first else first[1:]).strip() == "privacy":
        notes.append("settings.ini starts with a UTF-8 byte-order mark, which hides its first "
                     "[Privacy] section from VoiceKit's own settings — using the stricter reading.")
    twice = [k for k in ("mode", "maskroots", "allowblanketunmask") if len(allv.get(k, ())) > 1]
    if twice:
        names = {"mode": "Mode", "maskroots": "MaskRoots", "allowblanketunmask": "AllowBlanketUnmask"}
        notes.append(f"settings.ini sets [Privacy] {' and '.join(names[k] for k in twice)} more "
                     f"than once — using the strictest.")
    modes = []
    for v in allv.get("mode", []) + ([] if "mode" in seen else [DEFAULT_MODE]):
        m = unquote(v).lower()
        if m in MODES:
            modes.append(m)
        elif not m:
            modes.append(DEFAULT_MODE)          # Mode= with nothing: the default
        else:
            # Someone plainly meant to set something: the strictest reading.
            modes.append("strict")
            notes.append(f"settings.ini [Privacy] Mode='{m}' isn't one of off / paths / strict "
                         f"— using strict.")
    mode_ = max(modes, key=_STRICTNESS.get)
    roots: list = []
    for v in allv.get("maskroots", []):
        for part in unquote(v).split(";"):
            r = _clean_dir(_expand_env(part.strip().strip('"')))
            if not r:
                continue
            if not (re.match(r"^[A-Za-z]:[\\/]?", r) or r.startswith("\\\\")):
                notes.append(f"MaskRoots entry '{part.strip()}' isn't a full path — ignored.")
                continue
            if re.fullmatch(r"[A-Za-z]:[\\/]?", r):
                r = r[:2]                   # a whole drive: 'D:'
            r = r.replace("/", "\\")
            if r.casefold() not in {x.casefold() for x in roots}:
                roots.append(r)
    # AllowBlanketUnmask=1 lets a tool's unmask=True return a whole response
    # without name tokens. Anything else (absent, 0, a typo, a second value
    # saying no) keeps it refused — only the scoped token-list form works.
    blanket = "allowblanketunmask" in seen and all(
        unquote(v).lower() in _YES for v in allv.get("allowblanketunmask", []))
    return {"mode": mode_, "mask_roots": roots, "note": _join_note(*dict.fromkeys(notes)),
            "allow_blanket_unmask": blanket}


def _stricter(a: dict, b: dict) -> dict:
    """The stricter of two settings: the stricter mode, every root, a blanket
    unmask only when both allow it."""
    roots = list(a["mask_roots"])
    for r in b["mask_roots"]:
        if r.casefold() not in {x.casefold() for x in roots}:
            roots.append(r)
    return {"mode": max(a["mode"], b["mode"], key=_STRICTNESS.get), "mask_roots": roots,
            "note": a["note"],
            "allow_blanket_unmask": a["allow_blanket_unmask"] and b["allow_blanket_unmask"]}


def settings(root=None) -> dict:
    """{'mode': off|paths|strict, 'mask_roots': [real paths], 'note': str,
    'allow_blanket_unmask': bool ([Privacy] AllowBlanketUnmask=1)}.
    A missing file / section / key means the default, paths. Reading the
    file never yields a weaker setting than the user chose: duplicates and an
    unknown Mode word read strict-side (see _privacy_from), and a file that
    exists but can't be read just now (a sharing violation) is retried, then
    read as the last settings read from it, or as strict when there are none
    — never as the default. AllowBlanketUnmask is granted only by a clean
    read whose bytes are the same a moment later. A read weaker than the last clean one (a looser
    mode, a mask root gone, a blanket unmask it did not grant) is suspect
    too, whatever its last character: a rewrite cut exactly at a line end
    looks whole. It is retried, and used only when a later call, after the
    hold and with the file not written again since, reads the same bytes
    (the user really saved it); until then
    the stricter last setting holds, with no blanket unmask. Only a clean
    read (or a missing file) is cached and kept as the last good settings;
    a suspect or failed read is remembered for _SUSPECT_HOLD_S against the
    same file stamp, so a damaged file costs one retry cycle, not one per
    call."""
    ini = _logs(root) / "settings.ini"
    missing = False
    try:
        st = ini.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        stamp, missing = None, True
    except OSError:
        stamp = None                # there, but not even its size can be read
    key = (str(ini), stamp, PROFILE_OVERRIDE, TEMP_OVERRIDE)
    with _LOCK:
        hit = _SETTINGS_CACHE.get(str(ini))
        if hit and hit[0] == key:
            return hit[1]
        held = _SETTINGS_SUSPECT.get(str(ini))
        if held and held[0] == key and time.monotonic() - held[2] < _SUSPECT_HOLD_S:
            return held[1]
        # The bytes of a weaker read held before, once its hold has run out
        # with the file's stamp unchanged. A file written again in between
        # is a new read: a rewrite loop passes through the same cut twice.
        pending = held[3] if held and held[0] == key else None
        last = _SETTINGS_LAST_GOOD.get(str(ini))
    default = {"mode": DEFAULT_MODE, "mask_roots": [], "note": "", "allow_blanket_unmask": False}
    if missing:
        with _LOCK:
            _SETTINGS_CACHE[str(ini)] = (key, default)
        return default
    text = raw = None
    suspect = hidden = False

    def weakens() -> bool:
        # Weaker than the last clean read, and not the same bytes a held
        # read already saw: maybe a rewrite cut exactly at a line end.
        return bool(last) and raw != pending and _weaker(_privacy_from(text, hidden), last)
    for attempt in range(_READ_TRIES):
        if attempt:
            time.sleep(_READ_RETRY_S)
        try:
            raw = ini.read_bytes()
        except FileNotFoundError:
            return default          # deleted since the stat: the next call caches that
        except OSError:
            text = raw = None
            continue
        text, hidden, suspect = _ini_text(raw)
        if not suspect and not _half_written(text, hidden) and not weakens():
            break                   # a file cut short, or weakened, is read again too

    def hold(out: dict, weak_raw: bytes | None = None) -> dict:
        with _LOCK:
            _SETTINGS_SUSPECT[str(ini)] = (key, out, time.monotonic(), weak_raw)
        return out
    # A damaged or unreadable file is never weaker than the default either:
    # the Win32 call (VoiceKit's own dialog) reads one as having no setting.
    floor = lambda m: max(m, DEFAULT_MODE, key=_STRICTNESS.get)
    if text is None:
        if last:
            return hold(dict(last, mode=floor(last["mode"]), allow_blanket_unmask=False,
                             note=_join_note(last["note"], "settings.ini couldn't be read just "
                                             "now — using the privacy settings last read from "
                                             "it.")))
        return hold(dict(default, mode="strict", note="settings.ini couldn't be read — "
                                                        "masking at strict until it can be."))
    out = _privacy_from(text, hidden)
    half = "" if suspect else _half_written(text, hidden)
    if not suspect and not half and weakens():
        # Weaker than the last clean read through every retry: a real save
        # of a weaker setting, or a rewrite stalled at a line end. The
        # stricter last setting holds for this hold period; the same bytes
        # read on a later call are the user's choice and are used.
        out = _stricter(out, last)
        out["mode"] = floor(out["mode"])
        out["allow_blanket_unmask"] = False
        out["note"] = _join_note(out["note"], "settings.ini now reads weaker than when it was "
                                 "last read (it may be mid-save) — using the stricter reading "
                                 "for a moment.")
        return hold(out, raw)
    if suspect or half:
        # Bytes that aren't text after a BOM, or a file cut short: maybe a
        # file caught mid-save. Not cached, not kept as the last good
        # settings; never weaker than the last clean read (nor than the
        # default) or, with none, than strict. No blanket unmask: only a
        # clean read of the whole file grants it.
        out = _stricter(out, last) if last else dict(out, mode="strict")
        out["mode"] = floor(out["mode"])
        out["allow_blanket_unmask"] = False
        why = (half + " (it may be mid-save)") if half else \
            "settings.ini holds bytes that aren't text (it may be mid-save)"
        out["note"] = _join_note(out["note"], why + " — using the stricter reading.")
        return hold(out)
    if out["allow_blanket_unmask"]:
        # A rewrite cut exactly at a line end looks whole, and the rest of
        # the file may take the blanket unmask back. Grant it only when the
        # same bytes are there a moment later; a file read once per save.
        time.sleep(_READ_RETRY_S)
        try:
            again = ini.read_bytes()
        except OSError:
            again = None
        if again != raw:
            return hold(dict(out, allow_blanket_unmask=False, note=_join_note(
                out["note"], "settings.ini changed while it was being read — no blanket "
                             "unmask until it reads the same twice.")))
    with _LOCK:
        _SETTINGS_CACHE[str(ini)] = (key, out)
        _SETTINGS_LAST_GOOD[str(ini)] = out
        _SETTINGS_SUSPECT.pop(str(ini), None)
    return out


def mode(root=None) -> str:
    return settings(root)["mode"]


# ---------------------------------------------------------------------------
# The key and the token map
# ---------------------------------------------------------------------------
_KEY_CACHE: dict = {}


def _key(root, create: bool = True) -> bytes | None:
    """The per-install HMAC key (logs\\privacy.key, 32 random bytes as hex).
    Created on first use — lazily, so a response with nothing to mask never
    writes it — with O_EXCL, so two servers starting together agree on one."""
    p = _logs(root) / KEY_FILE
    with _LOCK:
        if str(p) in _KEY_CACHE and p.exists():
            return _KEY_CACHE[str(p)]
        for _attempt in range(3):
            try:
                txt = p.read_text(encoding="ascii", errors="replace").strip()
                if txt:
                    k = bytes.fromhex(txt) if re.fullmatch(r"[0-9a-fA-F]{32,}", txt) \
                        else txt.encode("utf-8")
                    _KEY_CACHE[str(p)] = k
                    return k
            except FileNotFoundError:
                pass
            except OSError:
                time.sleep(0.05)
                continue
            if not create:
                return None
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0))
                try:
                    os.write(fd, secrets.token_hex(32).encode("ascii") + b"\n")
                finally:
                    os.close(fd)
            except FileExistsError:
                time.sleep(0.05)          # the other writer is mid-write: read it next pass
            except OSError:
                return None
        return None


def _digest(key: bytes, text: str, salt: str = "") -> str:
    return hmac.new(key, (salt + text.casefold()).encode("utf-8"), hashlib.sha256).hexdigest()


class _TokenMap:
    """hex -> {'t': real name, 'p': [parents seen], 's': epoch}, plus the
    reverse index folded name -> hex. Loaded from disk when its stamp
    changes; written under a cross-process lock (merge-on-write) so two
    VoiceKit servers never hand out one token for two different names."""

    def __init__(self, path: Path):
        self.path = path
        self.stamp = None
        self.tokens: dict = {}
        self.rev: dict = {}
        self.retired: set = set()
        self.ok = True              # False: the file exists but couldn't be read

    def _file_stamp(self):
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def load(self, force: bool = False):
        stamp = self._file_stamp()
        if not force and stamp == self.stamp:
            return
        tokens, retired = {}, []
        if stamp is not None:
            data, err = None, None
            for _ in range(5):
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    break
                except OSError as e:          # locked (AV, a writer mid-replace): retry
                    err = e
                    time.sleep(0.05)
                except ValueError as e:       # truncated / hand-edited
                    err = e
                    time.sleep(0.05)
            if data is None:
                # NEVER fall back to an empty map here: the next save would
                # overwrite every token issued so far, and a later name could
                # be handed an id an agent still holds for a different file.
                # Keep what's in memory and refuse to assign (_assign fails
                # closed) until the file reads again.
                self.ok = False
                self.err = err
                return
            if isinstance(data, dict):
                tokens = data.get("tokens", {}) if isinstance(data.get("tokens"), dict) else {}
                retired = data.get("retired", []) if isinstance(data.get("retired"), list) else []
        self.tokens = {h: v for h, v in tokens.items()
                       if isinstance(v, dict) and isinstance(v.get("t"), str)}
        self.rev = {v["t"].casefold(): h for h, v in self.tokens.items()}
        self.retired = {h for h in retired if isinstance(h, str)}
        self.ok = True
        self.stamp = stamp

    def save(self):
        if len(self.tokens) > MAP_CAP:
            keep = dict(sorted(self.tokens.items(), key=lambda kv: kv[1].get("s", 0),
                               reverse=True)[: int(MAP_CAP * 0.9)])
            # A trimmed id is RETIRED, never reissued: an agent may still hold
            # it, and handing it to a new name would expand it to the wrong
            # file. The retired id just reads as unknown/expired.
            self.retired |= {h for h in self.tokens if h not in keep}
            if len(self.retired) > RETIRED_CAP:
                self.retired = set(sorted(self.retired)[-RETIRED_CAP:])
            self.tokens = keep
            self.rev = {v["t"].casefold(): h for h, v in self.tokens.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
        tmp.write_text(json.dumps({"version": 1, "tokens": self.tokens,
                                   "retired": sorted(self.retired)}, ensure_ascii=False,
                                  separators=(",", ":")), encoding="utf-8")
        for i in range(20):
            try:
                os.replace(tmp, self.path)
                break
            except OSError:
                if i == 19:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    raise
                time.sleep(0.05)
        self.stamp = self._file_stamp()


_MAPS: dict = {}


def _map(root) -> _TokenMap:
    p = _logs(root) / MAP_FILE
    with _LOCK:
        m = _MAPS.get(str(p))
        if m is None:
            m = _MAPS[str(p)] = _TokenMap(p)
        m.load()
        return m


class _FileLock:
    """logs\\privacy-tokens.lock, O_EXCL — held only around assign+save."""

    def __init__(self, root):
        self.path = _logs(root) / "privacy-tokens.lock"
        self.held = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + 5
        while True:
            try:
                fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 15:
                        self.path.unlink()          # a crashed holder's leftover
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    return self                     # proceed unlocked rather than hang
                time.sleep(0.05)
            except OSError:
                return self

    def __exit__(self, *exc):
        if self.held:
            try:
                self.path.unlink()
            except OSError:
                pass


def _assign(root, names: dict) -> dict:
    """{folded: (real text, parent, kind)} -> {folded: hex}. New names are added
    under the file lock; a name already mapped keeps its token forever (until
    the map is trimmed or the key rotates)."""
    if not names:
        return {}
    m = _map(root)
    out = {f: m.rev[f] for f in names if f in m.rev}
    todo = {f: v for f, v in names.items() if f not in out}
    if not todo:
        return out
    key = _key(root)
    if key is None:
        raise PrivacyError("Couldn't create logs\\privacy.key, so names can't be masked.")
    with _LOCK, _FileLock(root):
        m.load(force=True)
        if not m.ok:
            raise PrivacyError(f"logs\\{MAP_FILE} exists but can't be read "
                               f"({type(getattr(m, 'err', None)).__name__}); nothing new is "
                               f"masked until it reads again (move it aside if it's damaged — "
                               f"old tokens then stop expanding, they never expand wrongly).")
        now = int(time.time())
        changed = False
        for f, (text, parent, *_rest) in todo.items():
            if f in m.rev:
                out[f] = m.rev[f]
                continue
            full = _digest(key, text)
            for n in range(TOKEN_MIN_HEX, TOKEN_MAX_HEX + 1):
                h = full[:n]
                if h in m.retired:
                    continue
                cur = m.tokens.get(h)
                if cur is None or cur["t"].casefold() == f:
                    break
            m.tokens[h] = {"t": text, "p": [parent] if parent else [], "s": now}
            m.rev[f] = h
            out[f] = h
            changed = True
        if changed:
            try:
                m.save()
            except OSError:
                pass            # tokens still correct in memory; the next save retries
    return out


# ---------------------------------------------------------------------------
# Tokens in text
# ---------------------------------------------------------------------------
# Anything TOKEN-SHAPED (any hex length) is recognized, so a truncated or
# hand-typed token is refused as unknown rather than silently passed through
# as literal text; only tokens this map issued (TOKEN_MIN_HEX..MAX) expand.
TOKEN_RE = re.compile(r"<(dir|file|ssn|ein)#([0-9a-f]{1,16})>")
# What the bare-name and ID passes must never rewrite.
_PROTECT_RE = re.compile(TOKEN_RE.pattern + r"|%(?:USERPROFILE|TEMP|TMP)%", re.IGNORECASE)


def find_tokens(s) -> list[str]:
    return [m.group(0) for m in TOKEN_RE.finditer(s)] if isinstance(s, str) else []


def _lookup(root, kind: str, hexpart: str, note: bool = True) -> str:
    """The real name behind one path token — verified: the stored name must
    HMAC to the token, so a corrupted or edited map can never expand a token
    to somebody else's file."""
    tok = f"<{kind}#{hexpart}>"
    if kind in ("ssn", "ein"):
        raise PrivacyError(f"{tok} is a one-way ID mask (strict privacy mode) — the number "
                           f"never left this PC and no tool can turn it back. Have the "
                           f"automation read it where it lives (the sheet, the form).")
    m = _map(root)
    ent = m.tokens.get(hexpart)
    key = _key(root, create=False)
    if ent is None or key is None or not _digest(key, ent["t"]).startswith(hexpart):
        raise PrivacyError(f"Unknown privacy token {tok} — this PC didn't issue it (it isn't "
                           f"in the token map, logs\\{MAP_FILE}), so it can't be expanded. "
                           f"Tokens come only from this VoiceKit's own responses; re-read the "
                           f"listing or path that showed it and pass that token exactly. "
                           f"check_path(path) tells a token that won't expand from a file "
                           f"that is really gone.")
    if note:
        _note_expanded(kind, ent["t"])
    return ent["t"]


# Names this call expanded from tokens in its INPUT (per thread: server._guard
# runs the writer call in its own thread). The answer is then masked for them
# too — a script handed '<file#..>.pdf' that echoes just the file name must
# not send the name straight back.
_CALL = threading.local()


def start_call() -> None:
    _CALL.seen = {}


def take_expanded() -> dict:
    """{folded name: (name, kind)} expanded since start_call(); resets."""
    seen = getattr(_CALL, "seen", None) or {}
    _CALL.seen = None
    return seen


def _note_expanded(kind: str, name: str) -> None:
    seen = getattr(_CALL, "seen", None)
    if seen is not None and isinstance(name, str):
        seen.setdefault(name.casefold(), (name, kind))


def expand_tokens(s, root=None):
    """Every <dir#..>/<file#..> in `s` replaced by the real name it stands
    for. An unknown token, or a one-way <ssn#..>/<ein#..>, raises."""
    if not isinstance(s, str) or "<" not in s:
        return s
    return TOKEN_RE.sub(lambda m: _lookup(root, m.group(1), m.group(2)), s)


def refuse_tokens(s, what: str) -> None:
    """Saved code and steps must not carry tokens: the read tools return
    authored source verbatim, and a macro that types '<file#3a9f>.pdf' is
    broken anyway."""
    toks = find_tokens(s)
    if toks:
        raise PrivacyError(
            f"{what} contains the privacy token {toks[0]}. Tokens stand for client file/folder "
            f"names that stay on this PC; they're expanded only where a tool ACTS on a path or "
            f"value (run_automation args, run_workflow_batch rows/source, create_launch_macro "
            f"opens, a workflow run target / focus launch / capture command / waitfile folder "
            f"/ renamefile or movefile file / movefile folder — not a new name, string literals "
            f"in run_ahk_snippet code) — never baked into saved code, steps or text. Have the "
            f"automation find the file itself (the File Explorer selection, A_Args), or ask "
            f"the user; reveal() returns a real name when you truly need it.")


# AHK string literals in run_ahk_snippet code ------------------------------
def _ahk_escape(text: str) -> str:
    """Literal-safe inside either quote style: backtick, ;, ', " escaped
    (all four are valid v2 escapes in both — measured)."""
    return (text.replace("`", "``").replace(";", "`;").replace("'", "`'")
            .replace('"', '`"'))


def _string_spans(line: str) -> tuple[list, int]:
    """[(start, end)] of the quoted string literals on one AHK line, and the
    index where a ; comment starts (len(line) when none)."""
    spans, i, n = [], 0, len(line)
    while i < n:
        ch = line[i]
        if ch == ";" and (i == 0 or line[i - 1] in " \t"):
            return spans, i
        if ch in "\"'":
            q, j = ch, i + 1
            while j < n:
                if line[j] == "`":
                    j += 2
                    continue
                if line[j] == q:
                    break
                j += 1
            spans.append((i + 1, min(j, n)))
            i = j + 1
            continue
        i += 1
    return spans, n


def expand_ahk_code(code: str, root=None) -> str:
    """Tokens in run_ahk_snippet code: expanded ONLY inside quoted string
    literals (escaped for AHK, and that literal's %USERPROFILE% / %TEMP%
    expanded too, so a masked path pasted back as a string just works) and
    inside continuation sections. A token anywhere else in code is refused —
    it can't mean anything there. Comments are left alone."""
    if not isinstance(code, str) or not TOKEN_RE.search(code):
        return code
    out, in_block, in_cont = [], False, False
    for ln_no, line in enumerate(code.split("\n"), 1):
        body = line.rstrip("\r")
        t = body.strip()
        if in_block:
            out.append(line)
            if "*/" in t:
                in_block = False
            continue
        if t.startswith("/*"):
            in_block = "*/" not in t[2:]
            out.append(line)
            continue
        if in_cont:
            if t.startswith(")"):
                in_cont = False
            else:
                line = _expand_literal(line, root)
            out.append(line)
            continue
        if t.startswith("(") and ")" not in t:
            in_cont = True
            out.append(line)
            continue
        spans, comment_at = _string_spans(body)
        pieces, pos = [], 0
        for a, b in spans:
            pieces.append(("code", body[pos:a]))
            pieces.append(("str", body[a:b]))
            pos = b
        pieces.append(("code", body[pos:]))
        rebuilt = []
        cursor = 0
        for kind, text in pieces:
            start = cursor
            cursor += len(text)
            if kind == "code":
                m = TOKEN_RE.search(text)
                if m and start + m.start() < comment_at:
                    raise PrivacyError(
                        f"Line {ln_no}: the privacy token {m.group(0)} is outside a string "
                        f"literal. Put the masked path in quotes (\"%USERPROFILE%\\...\\"
                        f"{m.group(0)}\") — it's expanded locally — or pass it as a "
                        f"run_automation argument.")
                rebuilt.append(text)
            else:
                rebuilt.append(_expand_literal(text, root))
        out.append("".join(rebuilt) + line[len(body):])
    return "\n".join(out)


def _expand_literal(text: str, root) -> str:
    """One piece of string-literal text holding a token: every token -> its
    real name, and the literal's %USERPROFILE% / %TEMP% -> the real folders,
    each escaped for AHK (a name may hold ' or ; or a backtick)."""
    if not TOKEN_RE.search(text):
        return text

    def one(m):
        if m.group("tok"):
            return _ahk_escape(_lookup(root, m.group("kind"), m.group("hex")))
        return _ahk_escape(profile_dir() if m.group("var").upper() == "USERPROFILE"
                           else temp_dir())
    return _LITERAL_RE.sub(one, text)


_LITERAL_RE = re.compile(r"(?P<tok><(?P<kind>dir|file|ssn|ein)#(?P<hex>[0-9a-f]{1,16})>)"
                         r"|%(?P<var>USERPROFILE|TEMP|TMP)%", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Masking
# ---------------------------------------------------------------------------
_SEP = r"(?:\\\\|\\|/)"
# A segment char: a token, a URL %XX escape (file:///...%20...), or any
# character a Windows name may hold except '%' (which starts %VAR% text).
_SEGCH = r"(?:%s|%%[0-9A-Fa-f]{2}|[^\\/:*?\"<>|\r\n\t%%])" % TOKEN_RE.pattern.replace("(", "(?:")
_BOUNDARY = set(" \t.,;:)]'!?\"(")
_EXT_OK = re.compile(r"\.(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{1,8}")

# Well-known profile folders whose OWN name stays readable (their children
# are masked), relative to the profile, caseless full matches.
_READABLE_LEVELS = [re.compile(p, re.IGNORECASE) for p in (
    r"Desktop|Documents|Downloads|Pictures|Videos|Music|Favorites|Links|Contacts"
    r"|Saved Games|Searches|3D Objects|OneDrive(?: - [^\\]+)?",
    r"OneDrive(?: - [^\\]+)?\\(?:Desktop|Documents|Pictures|Downloads|Music|Videos)",
    r"AppData|AppData\\(?:Local|Roaming|LocalLow)",
    r"AppData\\Local\\(?:Temp|Programs|Microsoft|Packages)",
    r"AppData\\Roaming\\Microsoft(?:\\Windows(?:\\Start Menu(?:\\Programs)?)?)?",
)]
# Whole subtrees that stay readable (relative to the profile): program and
# Python folders, VoiceKit's own Start Menu folders, the MCP clients' configs.
_READABLE_TREES = (
    r"AppData\Local\Programs\Python", r"AppData\Roaming\Python",
    r"AppData\Local\Microsoft\WindowsApps",
    r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Voice Macros",
    r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup",
    r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs\AutoHotkey",
    r"AppData\Roaming\Claude", r"AppData\Local\AnthropicClaude", r".claude", r".claude.json",
)
# Under %TEMP%: run_process's background-job folders, by name only —
# %TEMP%\VoiceKit\jobs\<job id>\ and the files VoiceKit itself writes there.
# A job id masked as <dir#..> (and then, by the bare-name pass, in the
# job_id field itself) made read_job / stop_job unusable over MCP. Anything
# ELSE in a job folder (it is a background job's default cwd, so a program
# may write client-named files there) stays masked. Since the run records
# (2026-12-23) a job folder also holds a run's result / status / alerts /
# test-log files, a finished report.json and a background snippet's files.
#
# Since 2026-12-23 also the other folders VoiceKit itself makes there, by
# their exact shapes (field feedback: run_ahk_snippet's own 'snippet.ahk'
# was masked, and the bare-name pass then turned "The snippet failed" into
# "The <file#..> failed"): a test run's %TEMP%\VoiceKit\runs\r<stamp>-<hex>
# and its four files, and the vk-snippet- / vk-run- / vk-pyenv- / vk-probe-
# folders of tempfile (prefix + exactly 8 of [a-z0-9_]) with the files the
# writer puts in them. A folder that merely starts the same ('vk-snip') and
# anything else in these folders stays masked.
_TEMP_READABLE = re.compile(
    r"VoiceKit(?:\\(?:jobs(?:\\j\d{8}-\d{6}-[0-9a-f]{4}"
    r"(?:\\(?:(?:stdout|stderr|stdin|result|status|alerts|test-log|snippet-out|snippet-err)"
    r"\.txt|(?:meta|exit|report)\.json|snippet\.ahk))?)?"
    r"|runs(?:\\r\d{8}-\d{6}-[0-9a-f]{6}"
    r"(?:\\(?:result|stdout|stderr|test-log|status|alerts)\.txt)?)?))?",
    re.IGNORECASE)
# The tempfile folders: tempfile names them in LOWER case ([a-z0-9_]) and the
# writer names their files in lower case, so the match is case-SENSITIVE
# (review 2026-12-23: 'VK-SNIPPET-SMITHJAN' or a folder someone else made
# in another case is not VoiceKit's and stays masked).
_TEMP_READABLE_VK = re.compile(
    r"vk-(?:snippet|run|pyenv|probe)-[a-z0-9_]{8}"
    r"(?:\\(?:snippet\.ahk|snippet-(?:out|err)\.txt|ahk-std(?:out|err)\.txt"
    r"|std(?:out|err|in)\.txt|(?:out|err|probe|probe-stdout|probe-stderr)\.txt))?")
# Folder names a bare-name pass must never rewrite (they're readable above).
_KNOWN_WORDS = {w.casefold() for w in (
    "Desktop Documents Downloads Pictures Videos Music Favorites Links Contacts Searches "
    "OneDrive AppData Local Roaming LocalLow Temp Programs Microsoft Packages Windows "
    "Python Startup").split()} | {"start menu", "saved games", "3d objects", "voice macros"}
# ('Claude' is a readable folder too, but also a given name: it is no stop
# word — review 2026-12-23. Its folder stays readable by _READABLE_TREES.)
# VoiceKit's own file and folder names (the temp files above, its logs):
# never rewritten by the bare-name pass, never taken for a client's file.
_VK_OWN_WORDS = frozenset(w.casefold() for w in (
    "snippet snippet-out snippet-err ahk-stdout ahk-stderr stdout stderr stdin probe "
    "probe-stdout probe-stderr result test-log meta exit report status alerts runs "
    "voicekit bridge-map "
    "created errors activity workflow-runs privacy-tokens privacy-audit master-status "
    "settings").split())
# Everyday English and generic file/data words. A ONE-WORD name in this list
# ('out', 'index', 'Final' as a fixture folder) is masked in paths but never
# replaced where it stands bare in prose (field feedback 2026-12-23: a folder
# called 'out' turned "2 out of 3" into "2 <dir#..> of 3"). Deliberately no
# word that is also a surname or a given name (Brown, Green, Price, Young;
# since the review of 2026-12-23 also not Page, Pages, Book, List, Sample,
# Sheets, Job, Jobs - test_privacy_stop_words_hold_no_names lists the
# names checked) and no 'client' / 'clients'.
_COMMON_WORDS = frozenset((
    "the a an and or of to in on at by for from with into out up as is it be not no yes "
    "all any new old my our this that here there then than data input inputs output "
    "outputs temp tmp test tests samples fixture fixtures sheet "
    "workbook report reports result results file files folder folders doc docs index "
    "lists table tables log logs backup backups archive export exports import imports "
    "scan scans inbox draft drafts final done work misc other notes source target copy "
    "copies tax taxes run runs script scripts module modules macro "
    "macros workflow workflows step steps config settings cache build lib").split())
# Wraps text the path pass left readable ON PURPOSE (a VoiceKit path, a
# readable tree outside the profile) so the bare-name pass can't rewrite a
# name inside it; stripped from every reply before it leaves protect().
_KEEP_A, _KEEP_B = "\ue000", "\ue001"
_KEEP_RE = re.compile("\ue000([^\ue001]*)\ue001")
_BARE_SKIP_RE = re.compile("\ue000[^\ue001]*\ue001|" + _PROTECT_RE.pattern, re.IGNORECASE)
# A path placeholder (collect()'s '\0kind\0folded\0' + the extension it kept).
_PLACEHOLDER = r"\0(?:dir|file)\0[^\0]*\0(?:%s)?" % _EXT_OK.pattern
_FIELD_SKIP_RE = re.compile(_PLACEHOLDER + "|\ue000[^\ue001]*\ue001|" + _PROTECT_RE.pattern,
                            re.IGNORECASE)
# A ONE-WORD name: letters only (no space, digit, '_', '-', '&', '.', ...).
_ONE_WORD_RE = re.compile(r"[^\W\d_]+")
# The 'status' text-field pass (protect(text_fields=)): a file extension —
# 1-5 characters starting with a letter, at a word's end: all lower or all
# upper case ('.pdf', '.XLSX'), or in any case when it is a document
# extension (_STATUS_DOC_EXTS: '.Xlsx', '.Pdf'), so '.Next' in 'Done.Next'
# and '.3' in 'v1.3' are none. Program, config and web endings are not
# documents. A one-letter one before a '.' is an abbreviation ('e.g.').
# It ends at anything but a letter, digit, '_', a path separator or '@'
# (review 2026-12-23: a closing curly quote, '|', '-' and '}' after it
# left the name in clear).
_STATUS_EXT_RE = re.compile(r"\.([A-Za-z][A-Za-z0-9]{0,4})(?![\w\\/@])")
_STATUS_EXT_SKIP = frozenset(
    "ahk exe dll sys py pyw bat cmd ps1 vbs lnk ini log md com org net io gov edu uk us "
    "app dev ai".split())
_STATUS_DOC_EXTS = frozenset(
    "pdf doc docx docm dot dotx rtf odt txt csv tsv xls xlsx xlsm xlsb xltx ods ppt pptx "
    "odp jpg jpeg png gif bmp tif tiff heic webp msg eml zip rar xml json html htm "
    "qbw qbb qbm qbo iif ofx qfx tax pages numbers key".split())
# How far back a status file name may reach: the Windows name limit. A stem
# that would run further is cut there (masking from the cut): every pass
# over one name is bounded, so a long line costs linear time (review
# 2026-12-23: a 40,000-character word took 5 s).
_STATUS_NAME_MAX = 255
# What ends a status file name on its left (scanning back from the
# extension): a field delimiter, a path separator, an opening double quote,
# an opening single quote (one that starts a word), ': '. NOT ', ', '; ',
# '. ', '(' or '[' — 'Smith, Jane.pdf', 'Smith Jane (2025).xlsx' and 'Smith
# J. 2025.pdf' are whole client names (review 2026-12-23).
_STATUS_HARD_LEFT = frozenset("|<=>\u2192\t\n\r\"\u201c\u2018\\/")
_STATUS_OPENERS = {"(": ")", "[": "]", "{": "}"}
# Words a status line puts before a file name ('Wrote ', 'written to '):
# the name starts after the LAST verb, then past any leading lead word. A
# name that itself holds one of the verbs ('Found Objects Ltd.pdf') keeps
# only the part after it masked — the documented cost of a list-free rule.
_STATUS_VERBS = frozenset(w.casefold() for w in (
    "Wrote Written Writing Saved Saving Pasted Opened Opening Read Reading Created Moved "
    "Copied Exported Printed Skipped Loaded Processing Processed Updated Checked Found Sent "
    "Uploaded Downloaded Renamed Deleted Attached Matched Filed").split())
_STATUS_LEAD_WORDS = _STATUS_VERBS | frozenset(
    "file to into from as the a an of in on for with and".split())
# (A relative folder in a status line - 'logs\\x.txt' - is VoiceKit's own
# only when that file exists under the install root: _readable_dir_before.)
# Window titles that name no document.
_TITLE_PLAIN = frozenset(("untitled", "new tab", "book1", "document1", "home", "this pc",
                          "quick access", "gallery", "network", "recycle bin", "file explorer",
                          "program manager", "start", "search"))
# Dialog kinds a SCRIPT showed (read_module_status' 'message', a test run's
# MsgBox / InputBox / TrayTip / ToolTip): strict mode sends only their length.
_MESSAGE_KINDS = frozenset(("message", "MsgBox", "InputBox", "TrayTip", "ToolTip"))


def _status_ext_ok(ext: str) -> bool:
    """A status extension that names a document: not a program/config/web
    ending, and all lower, all upper or a document extension in any case."""
    return ext.lower() not in _STATUS_EXT_SKIP and (
        ext.islower() or ext.isupper() or ext.lower() in _STATUS_DOC_EXTS)


def _keep(text: str) -> str:
    return _KEEP_A + text + _KEEP_B if text else text


def _defang(s: str) -> str:
    """Incoming U+E000 / U+E001 become U+FFFD (protect()'s first step)."""
    if _KEEP_A in s or _KEEP_B in s:
        return s.replace(_KEEP_A, "\ufffd").replace(_KEEP_B, "\ufffd")
    return s


def _unkeep(s):
    return _KEEP_RE.sub(r"\1", s) if isinstance(s, str) and _KEEP_A in s else s


_OWN_NAMES: dict = {}


def _vk_own_names(root) -> frozenset:
    """The casefolded names of this install's own automations: the stems of
    macros\\*.ahk, workflows\\*.steps.txt, hotkeys\\*.ahk,
    hotkeys\\bodies\\*.body.ahk and prompts\\*.prompt.txt, each CamelCase one
    also split into words ('ReconcileOrders' -> 'reconcile orders'). The
    bare-name pass never rewrites one of them: an automation's name is shown
    by list_automations anyway, and masking it shredded the automation's own
    path in a reply (field feedback 2026-12-23). Cached on the folders' mtimes."""
    base = Path(root or DEFAULT_ROOT)
    dirs = [(base / "macros", ".ahk"), (base / "workflows", ".steps.txt"),
            (base / "hotkeys", ".ahk"), (base / "hotkeys" / "bodies", ".body.ahk"),
            (base / "prompts", ".prompt.txt")]
    stamp = []
    for d, _suf in dirs:
        try:
            stamp.append(d.stat().st_mtime_ns)
        except OSError:
            stamp.append(None)
    key = str(base)
    hit = _OWN_NAMES.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    names = set()
    for d, suf in dirs:
        try:
            files = os.listdir(d)
        except OSError:
            continue
        for fn in files:
            if not fn.lower().endswith(suf) or len(fn) <= len(suf):
                continue
            stem = fn[:-len(suf)]
            names.add(stem.casefold())
            words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem)
            if words != stem:
                names.add(words.casefold())
    out = frozenset(names)
    _OWN_NAMES[key] = (stamp, out)
    return out


class _Ctx:
    """One response's masking pass."""

    def __init__(self, root, cfg: dict, normalize):
        self.root = Path(root or DEFAULT_ROOT)
        self.cfg = cfg
        self.normalize = normalize
        self.profile = profile_dir()
        self.temp = temp_dir()
        self.found: dict = {}          # folded -> (real text, parent, kind)
        self.bare: dict = {}           # folded bare form -> (folded key, suffix, text)
        self._readable: dict = {}
        self.tokens: dict = {}         # folded -> hex (after _assign)
        self.listing: dict = {}
        pn = _norm(self.profile)
        tn = _norm(self.temp)
        trees = [_norm(str(self.root.resolve()) if self.root.exists() else str(self.root))]
        for p in {sys.prefix, sys.base_prefix, os.path.dirname(sys.executable)}:
            if p:
                trees.append(_norm(p))
        ahk = os.environ.get("VOICEKIT_AHK", "")
        if ahk:
            trees.append(_norm(os.path.dirname(ahk)))
        # A readable tree that CONTAINS the profile (a Python or VoiceKit
        # living directly in it, a drive root) would unmask everything.
        trees = [t for t in trees if t and not _under(pn, t) and not _under(tn, t)]
        trees += [_norm(os.path.join(self.profile, t)) for t in _READABLE_TREES]
        self.trees = trees
        self.pn = pn
        self.mask_roots = [_norm(r) for r in cfg.get("mask_roots", [])]
        # Anchors: the phase-1 forms, plus the other env-var spellings of
        # folders inside the profile (an AHK message or a script's own text may
        # say %APPDATA%\...), plus '~' starting a word.
        anchors = [(r"%USERPROFILE%", self.profile), (r"%TEMP%", self.temp),
                   (r"%TMP%", self.temp)]
        for var, dflt in (("APPDATA", "AppData\\Roaming"), ("LOCALAPPDATA", "AppData\\Local"),
                          ("ONEDRIVE", None), ("ONEDRIVECOMMERCIAL", None),
                          ("ONEDRIVECONSUMER", None)):
            real = None if PROFILE_OVERRIDE else os.environ.get(var)
            if not real and dflt:
                real = os.path.join(self.profile, dflt)
            if real and _under(_norm(real), pn):
                anchors.append((f"%{var}%", _clean_dir(real)))
        alts = [re.escape(a) for a, _ in anchors]
        self.anchor_base = {a.casefold(): b for a, b in anchors}
        self.anchor_base["~"] = self.profile
        root_alts = []
        for r in list(cfg.get("mask_roots", [])) + redirected_folders(self.profile):
            rn = _norm(r)
            if _under(rn, pn) or _under(rn, tn):
                continue           # inside the profile: masked by the profile rules already
            if rn not in self.mask_roots:
                self.mask_roots.append(rn)
            for spelled in {r, r.replace("\\", "/"), r.replace("\\", "\\\\")}:
                self.anchor_base[spelled.casefold()] = r
                root_alts.append(re.escape(spelled))
        alts.sort(key=len, reverse=True)
        root_alts.sort(key=len, reverse=True)
        # %VAR% anchors are unambiguous wherever they sit (phase 1 replaces
        # the profile prefix mid-word too); a MaskRoot like 'Q:\Clients' must
        # not match inside 'XQ:\Clients'; '~' only starts a word.
        anchor = "(?:%s)" % "|".join(alts)
        if root_alts:
            anchor += r"|(?<![A-Za-z0-9])(?:%s)" % "|".join(root_alts)
        anchor += r"""|(?<![^\s"'(=,\[])~(?=[\\/])"""
        self.rx = re.compile(r"(?P<anchor>%s)(?P<tail>(?:%s%s*)+)" % (anchor, _SEP, _SEGCH),
                             re.IGNORECASE)
        # The readable trees the anchors above never see (the install root on
        # a PC where it isn't under the profile, a Python or AutoHotkey
        # folder elsewhere): a path in one is kept whole (_keep), so the
        # bare-name pass can't rewrite a segment of it.
        outside = []
        for t in trees:
            if _under(t, pn) or _under(t, tn) or len(t) <= 3:
                continue
            for spelled in {t, t.replace("\\", "/"), t.replace("\\", "\\\\")}:
                outside.append(re.escape(spelled))
        outside.sort(key=len, reverse=True)
        self.tree_rx = re.compile(
            r"(?<![A-Za-z0-9])(?P<root>%s)(?![A-Za-z0-9_.\-])(?P<tail>(?:%s[^\\/:*?\"<>|\r\n\t%%\0]*)*)"
            % ("|".join(outside), _SEP), re.IGNORECASE) if outside else None
        # Names the bare-name pass leaves alone: well-known folders, VoiceKit's
        # own words and automation names, everyday words.
        self.skip = _KNOWN_WORDS | _VK_OWN_WORDS | _COMMON_WORDS | _vk_own_names(self.root)
        self.spell: dict = {}          # lower bare text -> the spellings it was found in

    # -- disk ---------------------------------------------------------------
    def _entries(self, d: str):
        if not d or d.startswith("\\\\"):       # never stat a network share per response
            return None
        k = _norm(d)
        if k not in self.listing:
            try:
                self.listing[k] = os.listdir(d)
            except OSError:
                self.listing[k] = None
        return self.listing[k]

    # -- policy -------------------------------------------------------------
    def readable(self, full: str) -> bool:
        # Cached on the exact spelling: the tempfile shapes are matched
        # case-sensitively, so 'VK-SNIPPET-X' must not answer for 'vk-snippet-x'.
        hit = self._readable.get(full)
        if hit is None:
            hit = self._readable[full] = self._readable_uncached(full, _norm(full))
        return hit

    def _readable_uncached(self, full: str, f: str) -> bool:
        for t in self.trees:
            if _under(f, t) or _under(t, f):
                return True
        for mr in self.mask_roots:
            if _under(f, mr) and f != mr:
                return False
        tn = _norm(self.temp)
        if _under(f, tn) and f != tn:
            rel = full.replace("/", "\\")[len(self.temp):].strip("\\")
            if _TEMP_READABLE.fullmatch(rel) or _TEMP_READABLE_VK.fullmatch(rel):
                return True
        if _under(f, self.pn) and f != self.pn:
            rel = full.replace("/", "\\")[len(self.profile):].strip("\\")
            return any(p.fullmatch(rel) for p in _READABLE_LEVELS)
        return False

    # -- one path -----------------------------------------------------------
    def inside_tree(self, full: str) -> bool:
        f = _norm(full)
        hit = self._readable.get(("in", f))
        if hit is None:
            hit = self._readable[("in", f)] = any(_under(f, t) for t in self.trees)
        return hit

    def rewrite_tail(self, base: str, tail: str, token_for, closed: bool = False) -> str:
        """closed: the path was followed by a closing quote / delimiter, so
        its last segment runs exactly to the end of the name."""
        parts = re.split(r"(\\\\|\\|/)", tail)
        out = [parts[0]]
        real = base                      # real folder the next segment lives in (None = unknown)
        full = base
        i = 1
        while i < len(parts):
            sep, seg = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
            last = i + 2 >= len(parts)
            out.append(sep)
            i += 2
            if seg in ("", ".", ".."):
                out.append(seg)
                if seg == ".." and real:
                    real = os.path.dirname(real)
                    full = real
                continue
            if TOKEN_RE.search(seg):
                # Already masked (a response re-read). Follow it for real-dir
                # tracking when the map knows it; never re-mask.
                out.append(seg)
                try:
                    name = expand_tokens(seg, self.root)
                except PrivacyError:
                    name = None
                full = os.path.join(full, name) if name else full + "\\?"
                real = full if name else None
                continue
            if last and self.inside_tree(full):
                # Everything in a readable tree is readable — and kept from
                # the bare-name pass, but only the part that is surely the
                # name (name_part): prose after it is not.
                n = self.name_part(seg, real, closed)
                out.append(_keep(seg[:n]) + seg[n:])
                continue
            if last:
                name, rest, kind = self._resolve_last(seg, real, closed)
            else:
                name, rest, kind = seg, "", "dir"
            path = os.path.join(full, name) if name else full
            if name and not self.readable(path):
                out.append(token_for(kind, name, full) + rest)
            elif name:
                out.append(_keep(name) + rest)  # readable: no later pass rewrites it
            else:
                out.append(seg)
            full = path
            real = path if real else None
        return "".join(out)

    def _resolve_last(self, seg: str, real, closed: bool = False):
        """The last segment may run into prose ('...\\Invoice.pdf to disk'). The
        folder's listing says where the name ends when it exists; otherwise a
        closing quote, then the last extension, ends it.

        The listing is trusted only when what follows reads as prose: a
        message may name a file that is NOT there ('Smith Jane.pdf' moved
        away, 'Smith John Jr' never made) beside one that merely starts the
        same ('Smith'), and cutting at the sibling would leave ' Jane.pdf' in
        the clear. So the longer reading wins when it ends in an extension,
        when the path was closed by a quote (the whole segment is the name),
        or when the next word starts with a capital or a digit. When unsure
        this masks too much, never too little."""
        fb = self._fallback(seg)
        ents = self._entries(real) if real else None
        if ents:
            low = seg.casefold()
            best = None
            for e in ents:
                el = e.casefold()
                if low.startswith(el) and (len(el) == len(low) or seg[len(el)] in _BOUNDARY):
                    if best is None or len(e) > len(best):
                        best = e
            if best:
                rest = seg[len(best):]
                longer = len(fb[0]) > len(best)
                if not (longer and (fb[2] == "file" or closed
                                    or re.match(r"[ \t]+[A-Z0-9&(#]", rest))):
                    kind = "dir" if os.path.isdir(os.path.join(real, best)) else "file"
                    return seg[:len(best)], rest, kind
        if closed and not fb[1].strip(" \t.,;:)]!?"):
            return fb
        if closed:
            s2 = seg.rstrip(" \t\r\n\f\v.,;:)]!?")     # no regex: linear on any input
            return s2, seg[len(s2):], fb[2]
        return fb

    @staticmethod
    def _fallback(seg: str):
        cut = len(seg)
        m = re.search(r"'(?=\s|$|[.,;:)\]!?])", seg)
        if m:
            cut = m.start()
        s = seg[:cut]
        exts = list(re.finditer(_EXT_OK.pattern + r"(?=$|[\s.,;:)\]'!?(])", s))
        if exts:
            e = exts[-1].end()
            return s[:e], s[e:] + seg[cut:], "file"
        s2 = s.rstrip(" \t\r\n\f\v.,;:)]!?(")          # no regex: linear on any input
        if len(s2) < len(s):
            return s2, s[len(s2):] + seg[cut:], "dir"
        return s, seg[cut:], "dir"

    def _listed(self, seg: str, real) -> int:
        """The longest entry of folder `real` that `seg` starts with (ending
        at a boundary), as a length; 0 when none or no listing."""
        ents = self._entries(real) if real else None
        best = 0
        if ents:
            low = seg.casefold()
            for e in ents:
                el = e.casefold()
                if low.startswith(el) and (len(el) == len(low) or seg[len(el)] in _BOUNDARY):
                    best = max(best, len(e))
        return best

    def name_part(self, seg: str, real, closed: bool = False) -> int:
        """How much of a READABLE last segment is surely the name (the rest
        may be prose that followed the path): the longest entry the folder
        lists; else, when a closing delimiter ended the path, the segment
        without trailing punctuation; else a name that runs, without a space,
        to its FIRST extension ('notes.txt was read'); else nothing. Used only
        to keep a readable name from the bare-name pass, so when unsure it
        keeps nothing (review 2026-12-23: '...\\Python312 crashed reading
        <a client>' had the client's name kept whole)."""
        best = self._listed(seg, real)
        if best:
            return best
        if closed:
            return len(seg.rstrip(" \t\r\n\f\v.,;:)]!?"))
        m = _EXT_OK.search(seg)
        if m and not any(ch.isspace() for ch in seg[:m.end()]):
            # an extension ends the name only where a boundary follows it
            e = m.end()
            if e == len(seg) or seg[e] in _BOUNDARY or seg[e].isspace():
                return e
        return 0

    def keep_trees(self, s: str) -> str:
        """Every path in a readable tree outside the profile, kept — the
        root, each folder segment and the part of the last segment that is
        surely the name (name_part); the rest still gets the bare-name pass."""
        if self.tree_rx is None:
            return s

        def one(m):
            real = m.group("root")
            parts = re.split(r"(\\\\|\\|/)", m.group("tail"))
            closed = m.end() < len(m.string) and m.string[m.end()] in '"<>|'
            out, kept = [], [real]          # kept: the run of text to keep
            i = 1
            while i < len(parts):
                sep, seg = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
                last = i + 2 >= len(parts)
                i += 2
                kept.append(sep)
                if seg in ("", ".", ".."):
                    kept.append(seg)
                    real = os.path.dirname(real) if seg == ".." else real
                    continue
                # A folder segment ends at a separator: it is a name. Only the
                # last segment can run into prose.
                n = self.name_part(seg, real, closed) if last else len(seg)
                kept.append(seg[:n])
                if n < len(seg):
                    out.append(_keep("".join(kept)))
                    out.append(seg[n:])
                    kept = []
                real = os.path.join(real, seg)
            out.append(_keep("".join(kept)))
            return "".join(out)
        return self.tree_rx.sub(one, s)

    # -- names in status, log and dialog text, and window titles -------------
    def bare_ok(self, text: str) -> bool:
        return _bare_ok(text) and text.strip().casefold() not in self.skip

    def own_stem(self, stem: str) -> bool:
        """A VoiceKit file name's stem: its own words, an automation's name,
        or one of those with VoiceKit's inner suffix ('X.steps', 'X.body')."""
        f = stem.strip().casefold()
        if f in self.skip or f.startswith("body-status-"):
            return True
        base = re.sub(r"\.(?:steps|inputs|results|body|prompt)$", "", f)
        return base in self.skip

    def mask_status(self, s: str) -> str:
        """kind 'status': every FILE NAME WITH AN EXTENSION in a status line,
        a log line or a dialog's text ('Pasted Smith Jane.xlsx') becomes a
        placeholder (a token after finish()), so the bare-name pass masks the
        same name wherever else the reply shows it. Program/config/web
        extensions, VoiceKit's own files and automations, everyday words and
        a name inside a readable tree are left alone."""
        if not isinstance(s, str) or "." not in s:
            return s
        return _protected(s, self._status_chunk, _FIELD_SKIP_RE)

    def _status_chunk(self, t: str) -> str:
        """One chunk of a status field (no placeholder, marker or token in
        it). Every step is bounded by _STATUS_NAME_MAX, so a line costs
        linear time whatever it holds."""
        out, pos, lo = [], 0, 0
        n = len(t)
        for m in _STATUS_EXT_RE.finditer(t):
            e = m.start()
            ext = m.group(1)
            if e <= lo or t[e - 1].isspace():
                continue
            if ext.lower() in _STATUS_EXT_SKIP:
                lo = m.end()                    # a program file: the next name starts after it
                continue
            if not _status_ext_ok(ext):
                continue                        # 'Done.Next': no extension
            if len(ext) == 1 and m.end() < n and t[m.end()] == ".":
                continue                        # 'e.g.', 'i.e.'
            if m.end() < n and t[m.end()] == ".":
                nx = _STATUS_EXT_RE.match(t, m.end())
                if nx and _status_ext_ok(nx.group(1)):
                    continue                    # 'smith.jane.pdf': the name runs to '.pdf'
            # Back to the name's left end: a hard delimiter, a path
            # separator, an opening quote that starts a word, or ': '.
            floor = max(lo, e - _STATUS_NAME_MAX)
            i = e
            capped = False
            while True:
                if i <= floor:
                    capped = floor > lo
                    break
                c = t[i - 1]
                if c in _STATUS_HARD_LEFT:
                    break
                if c in "'\u2018" and (i - 1 == lo or t[i - 2].isspace() or t[i - 2] in "([{"):
                    break
                if c == " " and i - 2 >= lo and t[i - 2] == ":":
                    break
                i -= 1
            if capped:
                # Longer than any file name: it starts within the last
                # _STATUS_NAME_MAX characters — at a word if there is one.
                sp = next((k for k in range(i, e) if t[k].isspace()), -1)
                if sp >= 0:
                    i = sp + 1
            if i > lo and t[i - 1] in "\\/" and self._readable_dir_before(
                    t, i - 1, lo, t[i:m.end()]):
                lo = m.end()
                continue
            # 'Wrote ', 'written to ' are not the name: start after the last
            # verb a status line puts before a file name, then past any
            # leading 'to ' / 'the '. (\S+ alone, no lookahead: linear.)
            seg = t[i:e]
            start = i
            words = [(w.start(), w.end(), w.group(0)) for w in re.finditer(r"\S+", seg)]
            for ws, we, w in words:
                if we < len(seg) and w.casefold() in _STATUS_VERBS:
                    start = i + we
            for ws, we, w in words:
                if i + ws < start:
                    continue
                if we < len(seg) and w.casefold() in _STATUS_LEAD_WORDS:
                    start = i + we
                    continue
                start = i + ws
                break
            stem = t[start:e]
            if not any(ch.isalpha() for ch in stem):
                # 'Smith Jane wrote 2025.pdf': a stem with no letter is no
                # name on its own — the name runs back to the boundary.
                start, stem = i, seg
            # An opening bracket the stem never closes is not part of it.
            while stem[:1] in _STATUS_OPENERS and _STATUS_OPENERS[stem[0]] not in stem:
                start += 1
                stem = t[start:e]
                while stem[:1].isspace():
                    start += 1
                    stem = t[start:e]
            if (len(stem.strip()) < 2 or not any(ch.isalpha() for ch in stem)
                    or self.own_stem(stem) or stem.strip().casefold() in _KNOWN_WORDS):
                lo = m.end()
                continue
            out.append(t[pos:start])
            out.append(self.collect("file", stem + m.group(0), ""))
            pos = lo = m.end()
        if not out:
            return t
        out.append(t[pos:])
        return "".join(out)

    def _readable_dir_before(self, t: str, sep_at: int, lo: int, fname: str) -> bool:
        """The folder text before a file name ends at sep_at: a full path in a
        readable tree, or a path relative to the install root that names a
        file that EXISTS there ('logs\\created.log'). A relative folder is
        never VoiceKit's by its name alone (review 2026-12-23: 'Saved
        docs\\<a client>.pdf' was left in clear)."""
        k = sep_at
        floor = max(lo, sep_at - 1024)
        while k > floor and not t[k - 1].isspace() and t[k - 1] not in "\"'([|=><":
            k -= 1
        if k == floor and floor > lo:
            return False                        # longer than a path: not one
        d = t[k:sep_at]
        if re.match(r"[A-Za-z]:[\\/]|\\\\", d):
            return self.inside_tree(d)
        if not d or d[0] in "\\/" or ".." in re.split(r"[\\/]", d):
            return False
        p = os.path.join(str(self.root), d, fname)
        try:
            return _under(_norm(p), _norm(str(self.root))) and os.path.isfile(p)
        except (OSError, ValueError):
            return False

    def mask_title(self, s: str, parent) -> str:
        """kind 'title': the DOCUMENT part of a window title ('2026 Plan -
        Smith 1222 - Excel' -> '<file#..> - Excel'): everything before the
        last ' - ' / em / en dash (a left-to-right or right-to-left mark
        beside it counts as a space), when what follows is a short app name.
        A title with no app part is masked whole only for File Explorer (it
        is the folder's name); for any other program, and for every
        AutoHotkey window (a body's MsgBox or GUI), the status rule runs over
        it instead, so a file name with an extension in it is still masked
        (review 2026-12-23) — a name with no extension there is not."""
        if not isinstance(s, str) or not s.strip():
            return s
        exe = str(parent.get("window_exe", "") if isinstance(parent, dict) else "").casefold()
        if exe.startswith("autohotkey") or _FIELD_SKIP_RE.search(s):
            # (a title the path pass already rewrote: only the status rule)
            return self.mask_status(s)
        s2 = s.replace("\u200e", " ").replace("\u200f", " ")   # same length: indexes agree
        cut = max(s2.rfind(sep) for sep in (" - ", " \u2014 ", " \u2013 "))
        doc, kind = s, "file"
        if cut > 0:
            app = s[cut + 3:]
            if len(app) <= 40 and len(app.split()) <= 4:
                doc = s[:cut]
        elif exe == "explorer.exe":
            kind = "dir"
        else:
            return self.mask_status(s)
        return self._mask_doc(s, doc, kind)

    def _mask_doc(self, s: str, doc: str, kind: str) -> str:
        """s with its document part doc (a prefix of s) masked, past a
        leading '*' and spaces; a plain or VoiceKit name is left as it is."""
        lead = re.match(r"[*\s]*", doc).end()
        name = doc[lead:].rstrip(" \t\r\n\f\v\u200e\u200f")
        f = name.casefold()
        if (len(name) < 2 or not any(ch.isalpha() for ch in name) or f in self.skip
                or f in _TITLE_PLAIN or self.own_stem(os.path.splitext(name)[0])):
            return s
        # A file name inside the document part ('Smith Jane.xlsx - Saved' in
        # Excel's title) is found too, so the bare-name pass masks it where
        # the reply repeats it alone (inspect_focus' ancestry).
        self.mask_status(name)
        return doc[:lead] + self.collect(kind, name, "") + s[lead + len(name):]

    def mask_uia_root(self, s: str, parent) -> str:
        """kind 'uia_root': a dump line naming a page's Document (dump_uia_tree's
        'root' in page mode: 'Document "<page title>" <id=..> @x,y wxh'). Its
        name IS the page title, with no app part after it, so it is masked
        WHOLE (review 2026-12-23: the title rule's app-part split kept a
        title's ' - Smith Jane' end in clear) — the type, the <id=..>, a
        value and the position stay. Any other element's line is page
        content and is left as it is (lengths mode prints no name)."""
        if not isinstance(s, str) or not s.startswith('Document "'):
            return s
        a = len('Document "')
        b = s.find('" <id=', a)
        if b < 0:
            b = s.find('" = ', a)
        if b < 0:
            b = s.find('" @', a)
        if b < 0:
            b = s.rfind('"')
        if b < a:
            return s
        name = s[a:b]
        if not name.strip():
            return s
        if _FIELD_SKIP_RE.search(name):
            # (a title the path pass already rewrote: only the status rule)
            return s[:a] + self.mask_status(name) + s[b:]
        return s[:a] + self._mask_doc(name, name, "file") + s[b:]

    # -- tokens -------------------------------------------------------------
    def collect(self, kind: str, name: str, parent: str) -> str:
        """Record one name to mask; returns a placeholder that finish() turns
        into the token once every name in the response has one."""
        text, ext = _split_name(kind, name)
        f = text.casefold()
        if f not in self.found:
            self.found[f] = (text, self.normalize_parent(parent), kind)
        self.add_bare(f, text, ext)
        if "%" in text:                     # a file:/// URL's name: its decoded form too
            dec = unquote(text)
            if dec != text:
                self.add_bare(f, dec, "")
        return "\0" + kind + "\0" + f + "\0" + ext

    def add_bare(self, f: str, text: str, ext: str = "") -> None:
        """One name for the bare-name pass (and the spelling it was seen in —
        a one-word name is matched only in that case or in ALL CAPS)."""
        if not self.bare_ok(text):
            return
        self.bare.setdefault(text.casefold(), (f, "", text))
        self.spell.setdefault(text.lower(), set()).add(text)
        if ext:
            self.bare.setdefault((text + ext).casefold(), (f, ext, text + ext))

    def normalize_parent(self, parent: str) -> str:
        p = parent
        for anchor, base in (("%TEMP%", self.temp), ("%USERPROFILE%", self.profile)):
            if _under(_norm(p), _norm(base)):
                return anchor + p[len(base):]
        return p


def _split_name(kind: str, name: str) -> tuple[str, str]:
    if kind != "file":
        return name, ""
    stem, ext = os.path.splitext(name)
    if stem and stem.strip() and _EXT_OK.fullmatch(ext or ""):
        return stem, ext
    return name, ""


def _bare_ok(text: str) -> bool:
    """Worth a bare-name pass: 3+ chars with a letter, not a well-known
    folder name (masking 'Documents' everywhere would help nobody)."""
    t = text.strip()
    return (len(t) >= 3 and any(ch.isalpha() for ch in t)
            and t.casefold() not in _KNOWN_WORDS)


_KEY_BEFORE = set("\"'([{,;/-")
# An argument key is one identifier-shaped word...
_KEY_WORD_RE = re.compile(r"[\w-]+")
# ...and what follows its '=', quoted or not, is a path or a token: a drive
# or UNC root, %VAR%, a token, a kept-readable path, '~\'. A quote alone is
# no path (review 2026-12-23: 'Zebraholdings="1,234.56"' went out in clear).
_KEY_VALUE_RE = re.compile(r"""["']?(?:[A-Za-z]:[\\/]|\\\\|%[A-Za-z_][\w()]*%|<(?:dir|file)#|\ue000|~[\\/])""")


def _bare_matcher(entries, token_for, spell=None):
    """chunk -> chunk with every whole-word occurrence of an entry's text
    (longest first, not inside a longer ASCII word) replaced by its token.
    Built from dicts, not one big regex alternation: Python's re
    tries an N-name alternation at every position, which made a log with
    thousands of distinct masked names take seconds. Per candidate start: the
    3-char prefix picks the (few) distinct name LENGTHS to try, and each is
    one dict lookup — so names sharing a prefix ('2025 Invoice ...', 'Client
    0001', ...) cost no more than names that don't.

    Since 2026-12-23 (field feedback, then its review): a MULTI-PART name (a
    space, digit, '_', '-', '&', '.', an extension...) is matched caseless,
    as before. A ONE-WORD name found ALL LOWERCASE (a technical folder:
    'zephyr', 'out') is matched only in that spelling or in ALL CAPS, so
    'Zephyr rows' stays prose; one found in any other spelling (Capitalised,
    ALL CAPS, MixedCase - how people name client folders) is matched
    caseless. And a hit that is an argument KEY is skipped: one
    identifier-shaped word (no space) followed by '=' (not '==') and then a
    path or a token, quoted or not (_KEY_VALUE_RE), at the chunk's
    start or after a space or one of " ' ( [ { , ; / - — 'sheet=%TEMP%\\...'
    is a name=value argument, 'Smith=1,234.56' and 'Smith="1"' are names. sub(chunk, after)
    takes the text that follows the chunk in the string, since a token or
    %TEMP% after the '=' is outside the chunk."""
    table: dict = {}
    lens: dict = {}
    firsts = set()
    spell = spell or {}
    for f, ext, text in entries:
        if len(text) < 3:
            continue
        low = text.lower()
        cases = None
        if not ext and _ONE_WORD_RE.fullmatch(text):
            seen = spell.get(low) or (text,)
            if all(sp == sp.lower() for sp in seen):
                cases = frozenset(seen)
        table.setdefault(low, (f, ext, cases))
        lens.setdefault(text[:3].lower(), set()).add(len(text))
        firsts.add(text[0])
    if not table:
        return None
    lens = {k: sorted(v, reverse=True) for k, v in lens.items()}
    starts = re.compile(r"(?<![A-Za-z0-9])[%s]" % "".join(re.escape(c) for c in sorted(firsts)),
                        re.IGNORECASE)

    def sub(chunk: str, after: str = "") -> str:
        out, pos, n = [], 0, len(chunk)
        for m in starts.finditer(chunk):
            i = m.start()
            if i < pos:
                continue
            for ln in lens.get(chunk[i:i + 3].lower(), ()):
                j = i + ln
                if j > n or (j < n and chunk[j].isascii() and chunk[j].isalnum()):
                    continue
                hit = table.get(chunk[i:j].lower())
                if hit is None:
                    continue
                f, ext, cases = hit
                if cases is not None:
                    cand = chunk[i:j]
                    if cand not in cases and not cand.isupper():
                        continue
                if (j < n and chunk[j] == "=" and chunk[j + 1:j + 2] != "="
                        and (i == 0 or chunk[i - 1].isspace() or chunk[i - 1] in _KEY_BEFORE)
                        and _KEY_WORD_RE.fullmatch(chunk[i:j])
                        and _KEY_VALUE_RE.match((chunk[j + 1:j + 25] + after)[:24])):
                    continue
                out.append(chunk[pos:i])
                out.append(token_for(f, ext))
                pos = j
                break
        if not out:
            return chunk
        out.append(chunk[pos:])
        return "".join(out)
    return sub


def _walk(obj, fn, exempt=(), keys=True):
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, PurePath):          # serialized as text later — mask it as text now
        return fn(str(obj))
    if isinstance(obj, dict):
        return {(fn(k) if keys and isinstance(k, str) else k):
                (v if k in exempt else _walk(v, fn, (), keys)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_walk(v, fn, (), keys) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_walk(v, fn, (), keys) for v in obj)
    return obj


_OVERRIDE_RULES: dict = {}


def _override_norm(s: str) -> str:
    """With a test profile/temp configured, their prefixes become
    %USERPROFILE% / %TEMP% first (the real ones are voicekit_writer's job)."""
    if not (PROFILE_OVERRIDE or TEMP_OVERRIDE) or not isinstance(s, str):
        return s
    k = (temp_dir(), profile_dir())
    rx = _OVERRIDE_RULES.get(k)
    if rx is None:
        pairs = []
        for base, tok in ((k[0], "%TEMP%"), (k[1], "%USERPROFILE%")):
            for spelled in {base, base.replace("\\", "/"), base.replace("\\", "\\\\")}:
                pairs.append((spelled, tok))
        pairs.sort(key=lambda st: -len(st[0]))
        rx = re.compile("(?:%s)" % "|".join("(%s)" % re.escape(sp) for sp, _t in pairs)
                        + r"(?![\w.\-~$])", re.IGNORECASE)
        _OVERRIDE_RULES.clear()
        _OVERRIDE_RULES[k] = (rx, [t for _sp, t in pairs])
        rx = _OVERRIDE_RULES[k]
    pat, toks = rx
    return pat.sub(lambda m: toks[m.lastindex - 1], s)


# SSN: 3-2-4 with dashes; EIN: 2-7. Never part of a longer digit/dash run, so
# dates (2025-10-15), phones (555-123-4567) and amounts (12-3456) don't match.
_SSN_RE = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")
_EIN_RE = re.compile(r"(?<![\d-])\d{2}-\d{7}(?![\d-])")
# Nine bare digits only right after an ID label ("SSN: 123456789",
# "TIN 123 45 6789", "EIN#123456789") — a bare 9-digit number alone is far
# more often an account or invoice number.
_LABELLED_RE = re.compile(
    r"(?P<label>\b(?:SSN|ITIN|TIN|F?EIN|Social\s+Security(?:\s+(?:Number|No\.?|#))?"
    r"|Tax(?:payer)?\s+ID(?:entification)?(?:\s+(?:Number|No\.?|#))?)"
    r"(?:\s*(?:No\.?|Number|#))?)[\s:#=.\-]{0,4}"
    r"(?P<num>(?<!\d)\d{3}[ ]?\d{2}[ ]?\d{4}(?!\d))",
    re.IGNORECASE)


def _mask_ids(s: str, key: bytes) -> str:
    def tok(kind, digits):
        d = re.sub(r"\D", "", digits)
        return f"<{kind}#{_digest(key, d, kind + ':')[:ID_TOKEN_HEX]}>"

    def one(chunk: str) -> str:
        chunk = _LABELLED_RE.sub(
            lambda m: m.group(0)[: m.start("num") - m.start()] + tok(
                "ein" if re.search(r"EIN", m.group("label"), re.IGNORECASE) else "ssn",
                m.group("num")), chunk)
        chunk = _SSN_RE.sub(lambda m: tok("ssn", m.group(0)), chunk)
        return _EIN_RE.sub(lambda m: tok("ein", m.group(0)), chunk)
    return _protected(s, one)


def _protected(s: str, fn, rx=_PROTECT_RE) -> str:
    """Apply fn to the parts of s that aren't tokens / %VAR% prefixes (or
    whatever else `rx` matches)."""
    out, pos = [], 0
    for m in rx.finditer(s):
        out.append(fn(s[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(fn(s[pos:]))
    return "".join(out)


def _has_id_shape(s: str) -> bool:
    return bool(_SSN_RE.search(s) or _EIN_RE.search(s) or _LABELLED_RE.search(s))


# ---------------------------------------------------------------------------
# unmask: scoped (a list of tokens) or blanket (True, only when allowed)
# ---------------------------------------------------------------------------
UNMASK_MAX_TOKENS = 50

BLANKET_REFUSED = (
    "unmask=True (every name in the answer in clear) is turned off on this PC. Pass the "
    "tokens you need instead — unmask=['<file#3a9f>'] or a whole masked path like "
    "'%USERPROFILE%\\Documents\\<dir#1c2e>\\<file#3a9f>.pdf' (every token in it counts) — "
    "and only those are shown in clear; everything else stays masked (audited, token "
    "only). A blanket unmask needs [Privacy] AllowBlanketUnmask=1 in logs\\settings.ini, "
    "which only the user can set.")


def unmask_spec(unmask, root=None):
    """A tool's `unmask` argument, checked BEFORE the tool runs: None (no
    unmask), True (blanket — only when [Privacy] AllowBlanketUnmask=1), or a
    tuple of the exact token strings to show in clear. Accepts True/False, one
    string, or a list of strings; each string is a token or a whole masked
    path (every token in it is taken). Raises PrivacyError naming every
    one-way (<ssn#..>/<ein#..>) or unknown token — nothing is unmasked
    unless every requested token is one this PC issued."""
    if unmask is None or unmask is False:
        return None
    if unmask is True:
        if not settings(root)["allow_blanket_unmask"]:
            raise PrivacyError(BLANKET_REFUSED)
        return True
    items = [unmask] if isinstance(unmask, str) else unmask
    if not isinstance(items, (list, tuple)) or not all(isinstance(i, str) for i in items):
        raise PrivacyError("unmask takes a list of privacy tokens (or masked paths), e.g. "
                           "['<file#3a9f>'] — or False.")
    if not items:
        return None
    toks: list = []
    for it in items:
        if len(it) > REVEAL_MAX_CHARS:
            raise PrivacyError(f"An unmask entry is {len(it)} characters — give tokens or "
                               f"masked paths (up to {REVEAL_MAX_CHARS} each).")
        found = find_tokens(it)
        if not found:
            raise PrivacyError("Every unmask entry must hold a privacy token, e.g. "
                               "'<file#3a9f>' or a masked path like "
                               "'%USERPROFILE%\\Documents\\<dir#1c2e>'. A real name or path "
                               "isn't masked to begin with.")
        toks.extend(found)
    toks = list(dict.fromkeys(toks))
    if len(toks) > UNMASK_MAX_TOKENS:
        raise PrivacyError(f"unmask names {len(toks)} tokens — at most {UNMASK_MAX_TOKENS}. "
                           f"Ask only for the names you need.")
    one_way = [t for t in toks if t.startswith(("<ssn#", "<ein#"))]
    if one_way:
        raise PrivacyError(f"{', '.join(one_way)}: one-way ID mask(s) (strict privacy mode) — "
                           f"the number never left this PC and no tool can show it. Nothing "
                           f"was run; drop {'it' if len(one_way) == 1 else 'them'} from unmask.")
    unknown = []
    for t in toks:
        m = TOKEN_RE.fullmatch(t)
        try:
            _lookup(root, m.group(1), m.group(2), note=False)
        except PrivacyError:
            unknown.append(t)
    if unknown:
        raise PrivacyError(f"unmask: {', '.join(unknown)} "
                           f"{'is' if len(unknown) == 1 else 'are'} not a token this PC "
                           f"issued (not in logs\\{MAP_FILE}, or retired). Nothing was run. "
                           f"Pass tokens exactly as a response showed them.")
    return tuple(toks)


def _unmask_tokens(obj, toks, root, exempt, report: dict | None):
    """The scoped unmask, applied to an ALREADY MASKED response: every exact
    occurrence of a requested token string becomes its real name; any other
    token — including a longer or shorter one that shares hex digits, or the
    same hex under the other kind — stays as it is. One regex pass, so a
    revealed name is never rescanned. Real names come from _lookup, which
    re-verifies each against its HMAC (raises -> the caller fails closed)."""
    names = {}
    for t in toks:
        m = TOKEN_RE.fullmatch(t)
        names[t] = _lookup(root, m.group(1), m.group(2), note=False)
    shown: dict = {}

    def one(m):
        t = m.group(0)
        if t in names:
            shown[t] = True
            return names[t]
        return t

    def rep(s):
        if not isinstance(s, str) or "<" not in s:
            return s
        return TOKEN_RE.sub(one, s)
    obj = _walk(obj, rep, exempt)
    if report is not None:
        report["unmasked"] = [t for t in toks if t in shown]
        report["unused"] = [t for t in toks if t not in shown]
    return obj


def protect(obj, root=None, normalize=None, exempt=(), unmask=False,
            known: dict | None = None, report: dict | None = None, path_fields=(),
            segment_fields=(), text_fields=()):
    """The whole outbound pipeline for one response (dict/list/str):
    phase-1 normalization, then (paths/strict) path-segment tokens and the
    bare-name pass, then the scoped unmask, then (strict) ID masks. `exempt`
    top-level keys are left byte-for-byte. `known` ({folded: (name, kind)},
    from take_expanded) are names this call's input carried as tokens: they
    get the bare-name pass here even if no path in the answer shows them.
    `path_fields` top-level keys hold exactly one path each (check_path's
    answers): a path that runs to the end of such a value is masked to its
    very end, never cut short as if prose followed it. `segment_fields`
    ((field, path_field) pairs) are top-level fields that hold the LAST
    segment of a path field: they are re-derived from that field AFTER it
    is masked, never masked on their own — a bare segment only gets the
    bare-name pass, which skips short and digit-only names ('JD',
    '40017788'), so check_path's missing_part showed exactly the name its
    missing_path masked (found in review, 2026-10-01).

    `text_fields` ((key_path, kind) pairs, voicekit_writer.TEXT_FIELDS) are
    fields whose text names files OUTSIDE any path. key_path is a tuple of
    dict keys from the top of the reply, '*' standing for every item of a
    list ('hotkey_modules', '*', 'status', 'text'). kind 'status': every file
    name with an extension in it is masked ('Pasted <file#..>.xlsx'); kind
    'title' (a window title; reads the sibling 'window_exe'): the document
    part before the last ' - ' when an app name follows ('<file#..> -
    Excel'; no app part, or an AutoHotkey window: the status rule); kind
    'uia_root' (a dump line): a Document's name, the page title, through the
    title rule; kind 'dialog' (the path ends at a dialog's dict): in strict mode
    only, a dialog the script itself showed (_MESSAGE_KINDS) keeps
    'text_chars' (its length) instead of 'text'; kind 'alert' (a VkAlert
    record's dict) the same, always. A name found this way is
    then masked wherever else the reply shows it (the bare-name pass).

    unmask: False/None = mask everything. A tuple/list of token strings (from
    unmask_spec) = mask as usual, then show ONLY those exact tokens in clear;
    `report` (a dict) gets 'unmasked' (shown) and 'unused' (requested but not
    in the answer). True = skip the path tokens (normalization and, in strict
    mode, the ID masks still apply) — only when [Privacy] AllowBlanketUnmask=1,
    re-checked here so a caller that skipped unmask_spec still fails closed."""
    cfg = settings(root)
    if unmask is True and not cfg.get("allow_blanket_unmask"):
        raise PrivacyError(BLANKET_REFUSED)
    scoped = tuple(unmask) if isinstance(unmask, (list, tuple)) else ()
    if report is not None:
        report["unmasked"], report["unused"] = [], list(scoped)
    norm = (lambda s: normalize(_override_norm(s))) if normalize else _override_norm
    # FIRST, before any pass: the kept-readable markers can come only from
    # protect() itself. A page, a file name or program output that carries
    # U+E000 / U+E001 would otherwise shield a name from the bare pass, and
    # the markers were then stripped without a trace (review 2026-12-23).
    obj = _walk(obj, lambda s: norm(_defang(s)), exempt)
    md = cfg["mode"]
    if md == "off":
        return _derive_segments(obj, segment_fields)
    if md == "strict":
        for path, kind in text_fields:
            if kind == "dialog":
                _apply_field(obj, path, exempt, _message_length_only)
            elif kind == "alert":
                _apply_field(obj, path, exempt, _alert_length_only)
    if unmask is not True:
        ctx = _Ctx(root, cfg, norm)

        def scan(s, whole=False):
            if not isinstance(s, str):
                return s
            hit = ctx.rx.search(s)
            tree = ctx.tree_rx is not None and ctx.tree_rx.search(s)
            if not (hit or tree):
                return s
            # whole: the value IS one path (a path_fields entry), so a path
            # running to the end of it ends exactly at the end of its name —
            # no prose can follow, and the last segment is masked entire.
            if hit:
                s = ctx.rx.sub(lambda m: m.group("anchor") + ctx.rewrite_tail(
                    ctx.anchor_base[m.group("anchor").casefold()], m.group("tail"), ctx.collect,
                    closed=(m.end() < len(m.string) and m.string[m.end()] in '"<>|')
                    or (whole and m.start() == 0 and m.end() == len(m.string))), s)
            return ctx.keep_trees(s) if tree else s
        if path_fields and isinstance(obj, dict):
            # _walk's top level, with the path fields scanned as whole paths.
            marked = {(scan(k) if isinstance(k, str) else k):
                      (v if k in exempt else
                       scan(v, True) if k in path_fields and isinstance(v, str) else
                       _walk(v, scan)) for k, v in obj.items()}
        else:
            marked = _walk(obj, scan, exempt)
        # Names outside any path, in the fields that carry them (A2,
        # 2026-12-23): file names in status / log / dialog text, the document
        # part of a window title. Placeholders now, tokens after finish().
        for path, kind in text_fields:
            if kind == "status":
                _apply_field(marked, path, exempt, lambda s, _p: ctx.mask_status(s))
            elif kind == "title":
                _apply_field(marked, path, exempt, ctx.mask_title)
            elif kind == "uia_root":
                _apply_field(marked, path, exempt, ctx.mask_uia_root)
        for f, (name, kind) in (known or {}).items():
            ctx.found.setdefault(f, (name, "", kind))
            ctx.add_bare(f, name)
        if ctx.found:
            ctx.tokens = _assign(root, ctx.found)
            bare_sub = _bare_matcher(
                ctx.bare.values(),
                lambda f, ext: f"<{ctx.found[f][2]}#{ctx.tokens[f]}>{ext}",
                ctx.spell) if ctx.bare else None

            def finish(s):
                if not isinstance(s, str):
                    return s
                if "\0" in s:
                    s = re.sub(r"\0(dir|file)\0([^\0]*)\0",
                               lambda m: f"<{m.group(1)}#{ctx.tokens[m.group(2)]}>", s)
                return s

            def bare(s):
                if not isinstance(s, str) or bare_sub is None:
                    return s
                # _protected, but each chunk sees what follows it (a key's
                # '=' may be followed by a token or %TEMP%: _bare_matcher).
                out, pos = [], 0
                for m in _BARE_SKIP_RE.finditer(s):
                    out.append(bare_sub(s[pos:m.start()], m.group(0)[:24]))
                    out.append(m.group(0))
                    pos = m.end()
                out.append(bare_sub(s[pos:]))
                return "".join(out)
            obj = _walk(marked, finish, exempt)
            obj = _walk(obj, bare, exempt, keys=False)
        else:
            obj = marked
        # The kept-readable markers go on EVERY branch, before the unmask
        # and the ID pass (an ID inside a readable path is still masked).
        obj = _walk(obj, _unkeep, exempt)
        if scoped:
            obj = _unmask_tokens(obj, scoped, root, exempt, report)
    if md == "strict":
        def ids(s):
            if not isinstance(s, str) or not _has_id_shape(s):
                return s
            key = _key(root)
            return _mask_ids(s, key) if key else s
        obj = _walk(obj, ids, exempt)
    return _derive_segments(obj, segment_fields)


def _apply_field(obj, path, exempt, fn) -> None:
    """fn(value, parent dict) on every value at key_path `path` ('*' = each
    list item), in place. Only the containers protect() itself built are
    touched (_walk copies them); an exempt top-level key is never entered."""
    if not path:
        return
    head, rest = path[0], tuple(path[1:])
    if head == "*":
        if not isinstance(obj, list):
            return
        keys = range(len(obj))
    else:
        if not isinstance(obj, dict) or head not in obj or head in exempt:
            return
        keys = (head,)
    for k in keys:
        if rest:
            _apply_field(obj[k], rest, (), fn)
        else:
            obj[k] = fn(obj[k], obj)


def _message_length_only(d, _parent):
    """kind 'dialog' (strict mode): a message the SCRIPT showed is sent as its
    length only — it may quote a client's figures; AutoHotkey's error dialog
    (kind 'error' / 'warning') keeps its text, which is the script's source."""
    if isinstance(d, dict) and d.get("kind") in _MESSAGE_KINDS and isinstance(d.get("text"), str):
        d = dict(d)
        d["text_chars"] = len(d.pop("text"))
    return d


def _alert_length_only(d, _parent):
    """kind 'alert' (strict mode): a VkAlert / VkFinish record is a message
    the script showed (a MsgBox on a voice run), so it goes out as
    _message_length_only sends one: its title (masked by the status rule)
    and 'text_chars'."""
    if isinstance(d, dict) and isinstance(d.get("text"), str):
        d = dict(d)
        d["text_chars"] = len(d.pop("text"))
    return d


def _derive_segments(obj, segment_fields):
    """Each (field, path_field): field = the last segment of the (already
    protected) path_field — see protect()."""
    if not segment_fields or not isinstance(obj, dict):
        return obj
    for field, src in segment_fields:
        if field in obj and isinstance(obj.get(src), str):
            obj[field] = re.split(r"[\\/]", obj[src].rstrip("\\/"))[-1]
    return obj


def protect_text(s: str, root=None, normalize=None, unmask=False) -> str:
    return protect(s, root=root, normalize=normalize, unmask=unmask)


def mask_ids_text(s: str, root=None) -> str:
    """Strict mode's ID pass alone (reveal applies it to what it returns)."""
    if settings(root)["mode"] != "strict" or not isinstance(s, str) or not _has_id_shape(s):
        return s
    key = _key(root)
    return _mask_ids(s, key) if key else s


# ---------------------------------------------------------------------------
# reveal + audit
# ---------------------------------------------------------------------------
def audit(root, tool: str, what: str) -> None:
    """One line in logs\\privacy-audit.log: when, which tool, which tokens —
    never the revealed value. Capped (the newest half is kept). Never raises."""
    p = _logs(root) / AUDIT_FILE
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} | {tool} | {what}\n"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > AUDIT_CAP_BYTES:
            text = p.read_text(encoding="utf-8", errors="replace")
            cut = text.find("\n", len(text) // 2)
            tmp = p.with_name(f"{p.name}.tmp-{os.getpid()}")
            tmp.write_text(text[cut + 1:] if cut >= 0 else "", encoding="utf-8")
            os.replace(tmp, p)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def reveal(text: str, root=None) -> dict:
    """The real text behind every <dir#..>/<file#..> in `text` (a single token
    or a whole masked path). One-way ID tokens are refused; the call is
    audited by token, never by value."""
    if not isinstance(text, str) or not text.strip():
        raise PrivacyError("Pass the token to reveal, e.g. '<file#3a9f>' or a whole masked "
                           "path like '%USERPROFILE%\\Documents\\<dir#1c2e>\\<file#3a9f>.pdf'.")
    if len(text) > REVEAL_MAX_CHARS:
        raise PrivacyError(f"That's {len(text)} characters — reveal takes one token or one "
                           f"path (up to {REVEAL_MAX_CHARS}).")
    toks = find_tokens(text)
    if not toks:
        raise PrivacyError("No privacy token in that text — tokens look like <dir#1c2e> or "
                           "<file#3a9f>.pdf.")
    for t in toks:
        if t.startswith(("<ssn#", "<ein#")):
            _lookup(root, t[1:4], "0" * TOKEN_MIN_HEX)          # raises the one-way message
    real = expand_tokens(text, root)
    audit(root, "reveal", ", ".join(dict.fromkeys(toks)))
    return {"text": real, "tokens": list(dict.fromkeys(toks))}
