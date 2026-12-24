"""Connect this VoiceKit install to Claude Desktop and Claude Code.

Standard library only, so it runs on any Python 3.10+; Setup-MCP.bat and the
Connect Claude dialog run it with this folder's .venv python. It registers ONE
server entry named "voicekit" per client, pointing at this folder's .venv and
server.py:

  * Claude Desktop: claude_desktop_config.json gets the entry. Its previous
    content is backed up beside it first (one backup per distinct content,
    the newest three kept), every other setting in it is kept, a file that
    isn't valid JSON is left untouched, and a file that changes between the
    read and the replace is read again (twice: it fails, writing nothing).
    An entry that points at another copy of VoiceKit is replaced, and the
    reply says where it pointed.
  * Claude Code: the `claude` command adds it for this user (--scope user),
    after removing a user-scope "voicekit" entry that points at another copy.

A client that already has this exact entry is left alone, so running it
again is safe.

  connect_claude.py            connect both clients, plain text (Setup-MCP.bat)
  connect_claude.py --status   is each client connected, is the server ready
  connect_claude.py --connect  connect both clients
  connect_claude.py --remove   remove only the entries that point at this copy
  connect_claude.py --check    start the server the way Claude does and list its tools
  connect_claude.py --status --needs-restart
                               only: does Claude Desktop need a restart to load an
                               update of this copy (the installer asks this)
  add --json to any of them for exactly one JSON line on stdout - also for
  --help ({"help": ...}) and a wrong argument ({"error": ...}, exit 2).

Exit code 0 unless the requested action failed. --connect (and no flag): 0 =
at least one client is connected, 2 = no Claude app was found, 1 = it failed.
--status --needs-restart: 0 = Claude Desktop is connected to this copy and
running (restart it to load an update), 1 = it isn't (or that couldn't be
found out), 2 = a wrong argument.
--status decides server_ready from the files on disk (fast); --check is the
real proof that the server starts.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = HERE / ".venv" / "Scripts" / "python.exe"
SERVER = HERE / "server.py"
NAME = "voicekit"
CHECK_TIMEOUT_S = 30.0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOT_FOUND_ADVICE = ("Install Claude Desktop from claude.ai/download, open it once, "
                    "then run this again.")
RESTART_ADVICE = ("Claude Desktop is open: quit it from the tray icon (right-click > Quit) "
                  "and open it again - closing the window is not enough.")


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------
def _same(a: str, b: Path) -> bool:
    try:
        return Path(a).resolve() == b.resolve()
    except (OSError, ValueError):
        return str(a).lower() == str(b).lower()


def _is_ours(spec) -> bool:
    """True when a server entry already runs this install's server.py with this venv."""
    if not isinstance(spec, dict):
        return False
    args = [a for a in (spec.get("args") or []) if isinstance(a, str)]
    return _same(str(spec.get("command") or ""), PYTHON) and any(_same(a, SERVER) for a in args)


def _describe(spec) -> str:
    """Where an entry points, for a message: its server.py when it names one."""
    if not isinstance(spec, dict):
        return "an entry VoiceKit doesn't recognise"
    args = [a for a in (spec.get("args") or []) if isinstance(a, str)]
    for a in args:
        if a.lower().replace("/", "\\").endswith("server.py"):
            return a
    return " ".join([str(spec.get("command") or "")] + args).strip() or "an empty entry"


def _our_spec() -> dict:
    return {"command": str(PYTHON), "args": [str(SERVER)]}


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _env_path(var: str) -> Path | None:
    v = os.environ.get(var, "")
    return Path(v) if v else None


# ---------------------------------------------------------------------------
# Claude Desktop
# ---------------------------------------------------------------------------
def _desktop_folder() -> Path | None:
    appdata = _env_path("APPDATA")
    return appdata / "Claude" if appdata else None


def _desktop_config() -> Path | None:
    folder = _desktop_folder()
    return folder / "claude_desktop_config.json" if folder else None


def desktop_installed() -> bool:
    """Claude Desktop has run here (its settings folder exists), or it is
    installed but was never opened: the Microsoft Store package's folder, or
    the older installer's %LOCALAPPDATA%\\AnthropicClaude."""
    folder = _desktop_folder()
    if folder and folder.is_dir():
        return True
    local = _env_path("LOCALAPPDATA")
    if not local:
        return False
    if (local / "AnthropicClaude").is_dir():
        return True
    try:
        return any(p.is_dir() for p in (local / "Packages").glob("Claude_*"))
    except OSError:
        return False


def _process_paths() -> list[str]:
    """The full executable path of every process this user can query."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                               wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD)]
    n = 4096
    while True:
        pids = (wintypes.DWORD * n)()
        got = wintypes.DWORD()
        if not k32.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(got)):
            return []
        if got.value < ctypes.sizeof(pids):
            break
        n *= 2
    out = []
    for pid in pids[:got.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                out.append(buf.value)
        finally:
            k32.CloseHandle(h)
    return out


def _is_desktop_exe(path: str) -> bool:
    """Claude Desktop's own executable, told apart by its FOLDER: Claude Code's
    binary is also claude.exe, so the image name alone would match it too."""
    p = path.lower().replace("/", "\\")
    if not p.endswith("\\claude.exe"):
        return False
    if "\\windowsapps\\claude_" in p:
        return True
    local = os.environ.get("LOCALAPPDATA", "").lower().rstrip("\\")
    return bool(local) and p.startswith(local + "\\anthropicclaude\\")


def desktop_running() -> bool:
    try:
        return any(_is_desktop_exe(p) for p in _process_paths())
    except (OSError, AttributeError, ValueError):
        return False


def _read_raw(cfg: Path):
    """The file's bytes, or None when it doesn't exist."""
    try:
        return cfg.read_bytes()
    except FileNotFoundError:
        return None


def _load_desktop(cfg: Path, out: list):
    """(data, servers, raw) from the config file, or None (said in out) when
    it can't be used. raw is the bytes read (None: no file), which the write
    compares against so a change made meanwhile is never overwritten. A
    missing or empty file is an empty settings object."""
    data = {}
    try:
        raw = _read_raw(cfg)
        text = raw.decode("utf-8-sig") if raw is not None else ""
    except (OSError, UnicodeDecodeError) as e:
        out.append(f"Claude Desktop: couldn't read {cfg} ({e}).")
        return None
    if text.strip():
        try:
            data = json.loads(text)
        except ValueError as e:
            out.append(f"Claude Desktop: {cfg} isn't valid JSON ({e}). Left it untouched - "
                       "see mcp\\README.md to add VoiceKit by hand.")
            return None
        if not isinstance(data, dict):
            out.append(f"Claude Desktop: {cfg} isn't a settings object - left untouched.")
            return None
    servers = data.get("mcpServers")
    if servers is None:
        servers = data["mcpServers"] = {}
    if not isinstance(servers, dict):
        out.append(f"Claude Desktop: 'mcpServers' in {cfg} has an unexpected shape - left untouched.")
        return None
    return data, servers, raw


BACKUP_TAG = ".before-voicekit-"
BACKUPS_KEPT = 3
CHANGED = "changed"                     # _write_desktop: the file changed after it was read


def _backups(cfg: Path) -> list:
    """This file's backups, oldest first (by the time and counter in the name)."""
    def key(p: Path):
        stamp = p.name[len(cfg.name) + len(BACKUP_TAG):]
        base, _, n = stamp.partition("-n")
        return (base, int(n) if n.isdigit() else 0)
    try:
        found = [p for p in cfg.parent.glob(cfg.name + BACKUP_TAG + "*") if p.is_file()]
    except OSError:
        return []
    return sorted(found, key=key)


def _backup(cfg: Path, raw: bytes) -> None:
    """Keep the previous content beside the file: one backup per distinct
    content (a content already backed up isn't copied again), named with the
    time and, when that name is taken within the same second, a counter;
    only the newest BACKUPS_KEPT are kept."""
    old = _backups(cfg)
    for p in old:
        try:
            if p.read_bytes() == raw:
                return
        except OSError:
            pass
    stamp = cfg.name + BACKUP_TAG + time.strftime("%Y%m%d-%H%M%S")
    # Past every counter this second already used (a pruned name is not
    # reused: it would sort as the oldest and be pruned at once).
    used = [1 if p.name == stamp else int(p.name[len(stamp) + 2:])
            for p in old if p.name == stamp or (p.name.startswith(stamp + "-n")
                                                 and p.name[len(stamp) + 2:].isdigit())]
    for n in range(max(used, default=0) + 1, max(used, default=0) + 100):
        path = cfg.with_name(stamp if n == 1 else f"{stamp}-n{n}")
        try:
            with open(path, "xb") as f:                 # never overwrites an earlier backup
                f.write(raw)
            break
        except FileExistsError:
            continue
    for p in _backups(cfg)[:-BACKUPS_KEPT]:
        try:
            p.unlink()
        except OSError:
            pass


def _write_desktop(cfg: Path, data: dict, raw, out: list):
    """Backup beside the file, then an atomic replace - but only while the
    file still holds `raw` (the bytes it was read with; None = no file):
    it is read again right before the replace, and when it changed nothing
    is written and CHANGED is returned, so the caller reads it again.
    Returns True, False (said in out) or CHANGED. Never leaves the temp file."""
    tmp = cfg.with_name(cfg.name + ".voicekit-tmp")
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if _read_raw(cfg) != raw:
            tmp.unlink()
            return CHANGED
        if raw is not None:
            _backup(cfg, raw)
        os.replace(tmp, cfg)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        out.append(f"Claude Desktop: couldn't write {cfg} ({e}).")
        return False
    return True


def _changed_twice(cfg: Path, out: list) -> str:
    out.append(f"Claude Desktop: {cfg} changed while VoiceKit was editing it (twice) - "
               "nothing was written. Run this again.")
    return "failed"


def desktop_status() -> dict:
    running = desktop_running()
    if not desktop_installed():
        return {"state": "not_installed", "running": running}
    cfg = _desktop_config()
    loaded = _load_desktop(cfg, []) if cfg else None
    servers = loaded[1] if loaded else {}
    if any(_is_ours(s) for s in servers.values()):
        state = "connected"
    elif NAME in servers:
        state = "other_copy"
    else:
        state = "not_connected"
    return {"state": state, "running": running}


def connect_desktop(out: list) -> str:
    """Returns 'connected', 'already', 'replaced', 'absent' (not installed) or 'failed'."""
    cfg = _desktop_config()
    if not cfg or not desktop_installed():
        out.append("Claude Desktop: not found on this PC - skipped.")
        return "absent"
    for attempt in (1, 2):               # once more when the file changed meanwhile
        loaded = _load_desktop(cfg, out)
        if loaded is None:
            return "failed"
        data, servers, raw = loaded
        ours = [k for k, v in servers.items() if _is_ours(v)]
        foreign = NAME in servers and not _is_ours(servers[NAME])
        if ours and not foreign:
            extra = "" if NAME in ours else f" (as '{ours[0]}')"
            out.append(f"Claude Desktop: already connected{extra}.")
            return "already"
        old = _describe(servers.get(NAME)) if foreign else ""
        for k in ours:                   # ours under another name: one entry, not two
            del servers[k]
        servers[NAME] = _our_spec()
        done = _write_desktop(cfg, data, raw, out)
        if done is not CHANGED:
            break
    else:
        return _changed_twice(cfg, out)
    if not done:
        return "failed"
    if foreign:
        out.append(f"Claude Desktop: replaced the VoiceKit entry that pointed at {old} - "
                   "it now uses this copy.")
        return "replaced"
    out.append("Claude Desktop: connected.")
    return "connected"


def remove_desktop(out: list) -> str:
    """Returns 'removed', 'absent' (no entry of ours), 'other_copy' (the
    voicekit entry is another copy's and was left alone) or 'failed'."""
    cfg = _desktop_config()
    if not cfg or not cfg.exists():
        out.append("Claude Desktop: no VoiceKit entry - nothing to remove.")
        return "absent"
    for attempt in (1, 2):               # once more when the file changed meanwhile
        loaded = _load_desktop(cfg, out)
        if loaded is None:
            return "failed"
        data, servers, raw = loaded
        ours = [k for k, v in servers.items() if _is_ours(v)]
        if not ours:
            if NAME in servers:
                out.append(f"Claude Desktop: its VoiceKit entry points at another copy "
                           f"({_describe(servers[NAME])}) - left alone.")
                return "other_copy"
            out.append("Claude Desktop: no VoiceKit entry - nothing to remove.")
            return "absent"
        for k in ours:
            del servers[k]
        done = _write_desktop(cfg, data, raw, out)
        if done is not CHANGED:
            break
    else:
        return _changed_twice(cfg, out)
    if not done:
        return "failed"
    out.append("Claude Desktop: disconnected from VoiceKit.")
    return "removed"


# ---------------------------------------------------------------------------
# Claude Code
# ---------------------------------------------------------------------------
def _code_servers() -> dict:
    """The user-scope servers in ~/.claude.json (empty when unreadable)."""
    home = _env_path("USERPROFILE")
    if not home:
        return {}
    try:
        data = _read_json(home / ".claude.json")
    except (OSError, ValueError):
        return {}
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return servers if isinstance(servers, dict) else {}


# Where Claude Code's installers put the `claude` command, for when it isn't
# on this process's PATH (a PATH is fixed when a process starts, so Claude
# Code installed after VoiceKit started is only found here). Each is checked
# for existence only, never run. Claude Desktop's own claude.exe (under
# %LOCALAPPDATA%\AnthropicClaude or WindowsApps) is never one of them.
_CLAUDE_PLACES = (("USERPROFILE", (".local", "bin", "claude.exe")),        # the native installer
                  ("APPDATA", ("npm", "claude.cmd")),                       # npm install -g
                  ("LOCALAPPDATA", ("Microsoft", "WinGet", "Links", "claude.exe")))  # winget


def _claude_exe() -> str | None:
    """The `claude` command: from PATH, else from where its installers put it."""
    found = shutil.which("claude")
    if found:
        return found
    for var, parts in _CLAUDE_PLACES:
        base = _env_path(var)
        if not base:
            continue
        p = base.joinpath(*parts)
        try:
            if p.is_file() and not _is_desktop_exe(str(p)):
                return str(p)
        except OSError:
            continue
    return None


def _claude_cmd(exe: str, *args: str) -> list[str] | str:
    """The command for subprocess. A .cmd shim (npm installs) needs the shell,
    so then it is one command line with EVERY argument quoted: a path with a
    space or an '&' stays one argument."""
    cmd = [exe, *args]
    if exe.lower().endswith((".cmd", ".bat")):
        return " ".join(f'"{a}"' for a in cmd)
    return cmd


def _run_claude(exe: str, *args: str):
    """(ok, last line of its output)."""
    cmd = _claude_cmd(exe, *args)
    try:
        r = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=60, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"couldn't run the claude command ({e})"
    why = (r.stderr or r.stdout or "").strip().splitlines()
    return r.returncode == 0, (why[-1] if why else "")


def _code_add_args() -> list[str]:
    return ["mcp", "add", "--scope", "user", NAME, "--", str(PYTHON), str(SERVER)]


def _code_remove_args(name: str = NAME) -> list[str]:
    return ["mcp", "remove", name, "--scope", "user"]


def code_status() -> dict:
    servers = _code_servers()
    if any(_is_ours(s) for s in servers.values()):
        return {"state": "connected"}
    if NAME in servers:
        return {"state": "other_copy"}
    return {"state": "not_connected" if _claude_exe() else "not_installed"}


def connect_code(out: list) -> str:
    """Returns 'connected', 'already', 'replaced', 'absent' (no `claude` command) or 'failed'."""
    servers = _code_servers()
    if any(_is_ours(s) for s in servers.values()):
        out.append("Claude Code: already connected.")
        return "already"
    exe = _claude_exe()
    if not exe:
        out.append("Claude Code: not found on this PC - skipped.")
        return "absent"
    foreign = NAME in servers
    by_hand = [f'claude mcp add --scope user {NAME} -- "{PYTHON}" "{SERVER}"']
    if foreign:
        by_hand.insert(0, f"claude mcp remove {NAME} --scope user")
        ok, why = _run_claude(exe, *_code_remove_args())
        if not ok:
            out.append("Claude Code: not connected - the VoiceKit entry of another copy couldn't "
                       "be removed" + (f" ({why})" if why else "") + ". To do it by hand, run: "
                       + " then ".join(by_hand))
            return "failed"
    ok, why = _run_claude(exe, *_code_add_args())
    if not ok:
        out.append("Claude Code: not connected" + (f" - {why}" if why else "")
                   + ". To do it by hand, run: " + " then ".join(by_hand))
        return "failed"
    if foreign:
        out.append(f"Claude Code: replaced the VoiceKit entry that pointed at "
                   f"{_describe(servers[NAME])} - it now uses this copy. "
                   "Start a new Claude Code session to use it.")
        return "replaced"
    out.append("Claude Code: connected. Start a new Claude Code session to use it.")
    return "connected"


def remove_code(out: list) -> str:
    """Returns 'removed', 'absent', 'other_copy' or 'failed'."""
    servers = _code_servers()
    ours = [k for k, v in servers.items() if _is_ours(v)]
    if not ours:
        if NAME in servers:
            out.append(f"Claude Code: its VoiceKit entry points at another copy "
                       f"({_describe(servers[NAME])}) - left alone.")
            return "other_copy"
        out.append("Claude Code: no VoiceKit entry - nothing to remove.")
        return "absent"
    exe = _claude_exe()
    if not exe:
        out.append("Claude Code: the claude command wasn't found, so its VoiceKit entry couldn't "
                   f"be removed. Run: claude mcp remove {ours[0]} --scope user")
        return "failed"
    for k in ours:
        ok, why = _run_claude(exe, *_code_remove_args(k))
        if not ok:
            out.append("Claude Code: couldn't remove its VoiceKit entry"
                       + (f" ({why})" if why else "") + f". Run: claude mcp remove {k} --scope user")
            return "failed"
    out.append("Claude Code: disconnected from VoiceKit.")
    return "removed"


# ---------------------------------------------------------------------------
# Server readiness
# ---------------------------------------------------------------------------
def ahk_exe() -> str:
    """The AutoHotkey interpreter the server will use. Same lookup as
    voicekit_writer.AHK_EXE (VOICEKIT_AHK, else the bundled AutoHotkey64.exe
    beside VoiceKit.ahk, else the Program Files v2 install), repeated here so
    this script needs nothing beyond the standard library."""
    env = os.environ.get("VOICEKIT_AHK")
    if env:
        return env
    root = Path(os.environ.get("VOICEKIT_ROOT") or HERE.parent)
    bundled = root / "AutoHotkey64.exe"
    if bundled.is_file():
        return str(bundled)
    return os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                        "AutoHotkey", "v2", "AutoHotkey64.exe")


# The distributions server.py imports. --status reads their metadata from the
# venv's site-packages instead of importing them (an import of fastmcp takes
# about 2 s; reading folder names takes milliseconds). --check is the real proof.
REQUIRED_DISTS = ("fastmcp", "mcp", "pydantic", "openpyxl")


def _dist_key(name: str) -> str:
    """A distribution name the way packaging compares them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _venv_cfg(venv: Path) -> dict:
    """pyvenv.cfg as a dict of lower-case keys (empty when unreadable)."""
    out = {}
    try:
        text = (venv / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            out[k.strip().lower()] = v.strip()
    return out


def installed_dists(site: Path) -> dict:
    """{normalised name: version} from the *.dist-info folders in site-packages."""
    found = {}
    try:
        entries = list(site.glob("*.dist-info"))
    except OSError:
        return found
    for p in entries:
        name, sep, ver = p.name[:-len(".dist-info")].rpartition("-")
        if sep and name and p.is_dir():
            found[_dist_key(name)] = ver
    return found


def server_ready() -> tuple[bool, str]:
    """(ready, problem), decided from what is on disk without starting a
    process: the venv python exists, the Python it was made from (pyvenv.cfg
    'home') is still there and is 3.10 or newer, and every distribution the
    server imports has its metadata in the venv's site-packages, with
    fastmcp 3 or newer."""
    if not PYTHON.exists():
        return False, "VoiceKit's Python environment isn't set up yet - run mcp\\Setup-MCP.bat."
    venv = PYTHON.parent.parent
    cfg = _venv_cfg(venv)
    broken = ("VoiceKit's Python environment is broken (the Python it was made from "
              "is gone) - run mcp\\Setup-MCP.bat to rebuild it.")
    home = cfg.get("home", "")
    if not home or not (Path(home) / "python.exe").is_file():
        return False, broken
    ver = re.match(r"(\d+)\.(\d+)", cfg.get("version_info") or cfg.get("version") or "")
    if ver and (int(ver.group(1)), int(ver.group(2))) < (3, 10):
        return False, "VoiceKit's Python environment is older than Python 3.10 - run mcp\\Setup-MCP.bat."
    have = installed_dists(venv / "Lib" / "site-packages")
    missing = [d for d in REQUIRED_DISTS if d not in have]
    if missing:
        return False, (f"A package the server needs is missing ({', '.join(missing)}) - "
                       "run mcp\\Setup-MCP.bat.")
    major = re.match(r"\d+", have["fastmcp"])
    if not major or int(major.group(0)) < 3:
        return False, "VoiceKit's MCP needs fastmcp 3 or newer - run mcp\\Setup-MCP.bat."
    return True, ""


def status() -> dict:
    ready, problem = server_ready()
    ahk = ahk_exe()
    ahk_found = Path(ahk).is_file()
    if not ahk_found and not problem:
        problem = f"AutoHotkey v2 wasn't found at {ahk} - install it or set VOICEKIT_AHK."
    return {"server_ready": ready, "problem": problem, "ahk_found": ahk_found,
            "desktop": desktop_status(), "code": code_status()}


def needs_restart() -> bool:
    """Claude Desktop is connected to THIS copy and running: it has this
    copy's server loaded, so an update of the server's code or packages
    reaches it only after Claude Desktop is restarted."""
    d = desktop_status()
    return d["state"] == "connected" and bool(d["running"])


def _kill_tree(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                       creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


def check(timeout_s: float = CHECK_TIMEOUT_S) -> dict:
    """Start exactly the registered command (this venv's python + server.py)
    on stdio pipes, as Claude does, and do initialize, notifications/initialized
    and tools/list. Bounded: past timeout_s the server's whole process tree is
    ended. A failure names the server's last stderr line."""
    t0 = time.monotonic()

    def result(ok: bool, tools: int = 0, error: str = "") -> dict:
        return {"ok": ok, "tools": tools, "seconds": round(time.monotonic() - t0, 2), "error": error}

    if not PYTHON.exists():
        return result(False, error=f"The Python environment is missing ({PYTHON}). "
                                   "Run mcp\\Setup-MCP.bat first.")
    try:
        proc = subprocess.Popen([str(PYTHON), str(SERVER)], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(HERE),
                                creationflags=_NO_WINDOW)
    except OSError as e:
        return result(False, error=f"The server couldn't start ({e}).")
    replies: queue.Queue = queue.Queue()
    errs: deque = deque(maxlen=40)

    def read_out():
        for raw in proc.stdout:
            try:
                replies.put(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                pass
        replies.put(None)                               # the server closed its output

    def read_err():
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                errs.append(line)

    for fn in (read_out, read_err):
        threading.Thread(target=fn, daemon=True).start()
    deadline = t0 + timeout_s

    def send(obj):
        proc.stdin.write(json.dumps(obj).encode("utf-8") + b"\n")
        proc.stdin.flush()

    def last_err() -> str:
        return f": {errs[-1]}" if errs else ""

    def wait_for(rid):
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            try:
                m = replies.get(timeout=left)
            except queue.Empty:
                raise TimeoutError from None
            if m is None:
                raise EOFError
            if isinstance(m, dict) and m.get("id") == rid:
                return m

    try:
        try:
            send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "voicekit-connect-check", "version": "1"}}})
            m = wait_for(1)
            if "error" in m:
                return result(False, error=f"The server refused to start a session: "
                                           f"{m['error'].get('message', m['error'])}")
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools, cursor, rid = 0, None, 2
            while True:
                send({"jsonrpc": "2.0", "id": rid, "method": "tools/list",
                      "params": {"cursor": cursor} if cursor else {}})
                m = wait_for(rid)
                if "error" in m:
                    return result(False, error=f"The server couldn't list its tools: "
                                               f"{m['error'].get('message', m['error'])}")
                res = m.get("result") or {}
                tools += len(res.get("tools") or [])
                cursor = res.get("nextCursor")
                rid += 1
                if not cursor:
                    break
            if not tools:
                return result(False, error="The server started but offered no tools.")
            return result(True, tools)
        except TimeoutError:
            return result(False, error=f"The server didn't answer within {timeout_s:g} s{last_err()}")
        except (EOFError, OSError):
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            return result(False, error=f"The server stopped before it answered{last_err()}")
    finally:
        try:
            proc.stdin.close()                              # the server exits on end of input
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_tree(proc.pid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------
_CONNECTED = ("connected", "already", "replaced")


def connect() -> tuple[dict, int]:
    out: list = []
    if not PYTHON.exists():
        out.append(f"The Python environment is missing ({PYTHON}). Run mcp\\Setup-MCP.bat first.")
        return {"desktop": "failed", "code": "failed", "restart_desktop": False,
                "messages": out}, 1
    d = connect_desktop(out)
    c = connect_code(out)
    restart = d in ("connected", "replaced") and desktop_running()
    if restart:
        out.append(RESTART_ADVICE)
    elif d in ("connected", "replaced"):
        out.append("Open Claude Desktop to see the VoiceKit tools.")
    if d == "absent" and c == "absent":
        out.append("Neither Claude Desktop nor Claude Code was found. " + NOT_FOUND_ADVICE)
        rc = 2
    elif d in _CONNECTED or c in _CONNECTED:
        if d in ("already", "absent") and c in ("already", "absent"):
            out.append("VoiceKit is already connected - nothing to change.")
        rc = 0
    else:
        rc = 1
    return {"desktop": d, "code": c, "restart_desktop": restart, "messages": out}, rc


def remove() -> tuple[dict, int]:
    out: list = []
    d = remove_desktop(out)
    c = remove_code(out)
    if d == "removed" and desktop_running():
        out.append("Claude Desktop is open: quit it from the tray icon (right-click > Quit) "
                   "so it stops starting VoiceKit.")
    rc = 1 if "failed" in (d, c) else 0
    return {"desktop": d, "code": c, "messages": out}, rc


def _human_status(s: dict) -> list[str]:
    words = {"connected": "connected", "other_copy": "points at another copy of VoiceKit",
             "not_connected": "not connected", "not_installed": "not found on this PC"}
    lines = [f"Server: {'ready' if s['server_ready'] else 'not ready'}"
             + (f" - {s['problem']}" if s["problem"] else ""),
             f"AutoHotkey: {'found' if s['ahk_found'] else 'not found'} ({ahk_exe()})",
             f"Claude Desktop: {words[s['desktop']['state']]}"
             + (" (open now)" if s["desktop"]["running"] else ""),
             f"Claude Code: {words[s['code']['state']]}"]
    return lines


class _Parser(argparse.ArgumentParser):
    """With --json anywhere on the command line, a wrong argument and --help
    print their one JSON line too ({"error": ...} exit 2 / {"help": ...} exit 0)."""
    json_mode = False

    def error(self, message):
        if self.json_mode:
            print(json.dumps({"error": message}), flush=True)
            self.exit(2)
        super().error(message)

    def print_help(self, file=None):
        if self.json_mode:
            print(json.dumps({"help": self.format_help()}), flush=True)
            return
        super().print_help(file)


def _safe_text_output() -> None:
    """Plain text never fails on a character the output can't encode (a user
    name outside the code page in a path): a console replaces it; a file or a
    pipe (Setup-MCP.bat's log) gets UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if reconf is None:
            continue
        try:
            if stream.isatty():
                reconf(errors="replace")
            else:
                reconf(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in args
    if not want_json:
        _safe_text_output()
    ap = _Parser(
        prog="connect_claude.py",
        description="Connect this VoiceKit to Claude Desktop and Claude Code. "
                    "With no option it connects both and prints what it did.")
    act = ap.add_mutually_exclusive_group()
    act.add_argument("--status", action="store_true",
                     help="say whether each Claude app is connected and the server is ready")
    act.add_argument("--connect", action="store_true", help="connect both Claude apps")
    act.add_argument("--remove", action="store_true",
                     help="remove the VoiceKit entries that point at this copy (others are left alone)")
    act.add_argument("--check", action="store_true",
                     help="start the server the way Claude does and count its tools (30 s at most)")
    ap.add_argument("--needs-restart", action="store_true",
                    help="with --status: answer only whether Claude Desktop needs a restart to load "
                         "an update of this copy - exit 0 = it is connected to this copy and "
                         "running, 1 = it isn't")
    ap.add_argument("--json", action="store_true", help="print exactly one JSON line and nothing else")
    ap.json_mode = want_json
    try:
        a = ap.parse_args(args)
        if a.needs_restart and not a.status:
            ap.error("--needs-restart goes with --status")
    except SystemExit as e:                             # --help, or a wrong argument
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 2)

    if a.needs_restart:
        try:
            yes = needs_restart()
        except Exception:                               # not known: no restart advice
            yes = False
        if a.json:
            print(json.dumps({"needs_restart": yes}), flush=True)
        else:
            print("  " + ("Claude Desktop is running this copy's VoiceKit server - restart it to "
                          "load an update." if yes else
                          "Claude Desktop isn't running this copy's VoiceKit server."))
        return 0 if yes else 1

    try:
        if a.status:
            data, rc = status(), 0
            lines = _human_status(data)
        elif a.remove:
            data, rc = remove()
            lines = data["messages"]
        elif a.check:
            data = check()
            rc = 0 if data["ok"] else 1
            if data["ok"]:
                lines = [f"VoiceKit server OK: {data['tools']} tools ({data['seconds']:g} s)."]
            else:
                lines = [f"VoiceKit server check FAILED: {data['error']}"]
            ahk = ahk_exe()
            if not Path(ahk).is_file():
                lines.append(f"AutoHotkey v2 wasn't found at {ahk} - install it or set VOICEKIT_AHK.")
        else:
            data, rc = connect()
            lines = data["messages"]
    except Exception as e:                              # one JSON line even then
        if a.json:
            print(json.dumps({"error": f"{type(e).__name__}: {e}"}), flush=True)
            return 1
        raise
    if a.json:
        print(json.dumps(data, ensure_ascii=True), flush=True)
    else:
        for ln in lines:
            print("  " + ln)
    return rc


if __name__ == "__main__":
    sys.exit(main())
