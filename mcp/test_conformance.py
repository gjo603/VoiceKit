"""Conformance test: prove voicekit_writer's output is byte-compatible with the
real AutoHotkey engine, and that the naming/encoding ports match AHK exactly.

Non-invasive: it only writes temp files and reads existing committed artifacts —
it never creates automations in macros\\, hotkeys\\, or the Start Menu. Every
test that writes goes through _sandbox(), which retargets REPO_ROOT *and*
VOICE_MACROS at a temp tree; and VOICE_MACROS is pointed away from the real
Start Menu for the whole run anyway, so even a guard test that slips past its
refusal can't reach the user's 'Voice Macros' folder.

Run:  python test_conformance.py     (prints PASS/FAIL, exit 1 on failure)
Also collectable by pytest (test_* functions).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import voicekit_writer as vk

REAL_ROOT = vk.REPO_ROOT
REAL_COMMON = REAL_ROOT / "lib" / "_Common.ahk"
HARNESS = REAL_ROOT / "mcp" / "_conformance" / "roundtrip.ahk"
RUN_HARNESS = REAL_ROOT / "mcp" / "_conformance" / "runrecord.ahk"
BODY_HARNESS = REAL_ROOT / "mcp" / "_conformance" / "bodystatus.ahk"
GEN_HARNESS = REAL_ROOT / "mcp" / "_conformance" / "generators.ahk"
BATCH_HARNESS = REAL_ROOT / "mcp" / "_conformance" / "batchrows.ahk"

# Never the real Start Menu, not even by accident (see the module docstring).
vk.VOICE_MACROS = Path(tempfile.gettempdir()) / "vk-conformance-startmenu"


@contextlib.contextmanager
def _sandbox(reload=lambda: "not_running", libs=("_Common.ahk",)):
    """A throwaway VoiceKit tree: REPO_ROOT and VOICE_MACROS (the Start Menu
    folder) retargeted at a temp dir, reload_voicekit stubbed (pass
    reload=None to keep the real one), and the named lib\\ files copied in —
    a generated body #Includes ..\\..\\lib\\_Common.ahk, so creating or
    editing an isolated module load-checks against it. Yields the root."""
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    d = Path(tmp.name)
    orig = (vk.REPO_ROOT, vk.VOICE_MACROS, vk.reload_voicekit, vk.JOBS_ROOT)
    vk.REPO_ROOT, vk.VOICE_MACROS = d, d / "startmenu"
    # Every MCP launch leaves a run record (2026-12-23): a test's go in
    # its own jobs folder, never the PC's %TEMP%\VoiceKit\jobs.
    vk.JOBS_ROOT = d / "jobs"
    jobs_before = set(vk._JOBS)
    if reload is not None:
        vk.reload_voicekit = reload
    try:
        for sub in ("macros", "hotkeys", "workflows", "prompts", "logs", "startmenu"):
            (d / sub).mkdir()
        if libs:
            (d / "lib").mkdir()
            for lib in libs:
                shutil.copyfile(REAL_ROOT / "lib" / lib, d / "lib" / lib)
        yield d
    finally:
        for jid in set(vk._JOBS) - jobs_before:   # its run records go with it
            vk._JOBS.pop(jid, None)
        vk.REPO_ROOT, vk.VOICE_MACROS, vk.reload_voicekit, vk.JOBS_ROOT = orig
        tmp.cleanup()


@contextlib.contextmanager
def _patched(**attrs):
    """Temporarily replace voicekit_writer attributes (restored on exit)."""
    orig = {k: getattr(vk, k) for k in attrs}
    for k, v in attrs.items():
        setattr(vk, k, v)
    try:
        yield
    finally:
        for k, v in orig.items():
            setattr(vk, k, v)


def _lbase(entry: dict) -> str:
    """A list_automations entry's file stem: 'base' when the listing gives
    one (it differs from the name), else the name without spaces."""
    return entry.get("base") or entry["name"].replace(" ", "")

# Adversarial params: pipe, percent, newline, tab, quotes, backslashes, GUID path.
STEPS = [
    ("focus", "Notepad ahk_exe notepad.exe", "notepad.exe", ""),
    ("text", "a|b%c\nsecond\tline & 100%", "", ""),
    ("click", "Untitled - Notepad", "File | Save As...", "120,44"),
    ("hover", "Untitled - Notepad", "Format", ""),          # hover by element name
    ("hover", "ahk_exe notepad.exe", "", "50,60"),          # hover by position only
    ("drag", "ahk_exe notepad.exe", "", "10,20,300,220"),   # drag: press/travel/release path
    ("run", 'explorer.exe "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}"', "", ""),
    ("run", r'C:\Program Files\App "x".exe', "", ""),
    ("keys", "^s", "", ""),
    ("wait", "800", "", ""),
    # A wait may also be a RANGE, which the engine turns into Random(lo, hi) —
    # so a looped workflow doesn't pause identically every pass. The writer
    # must let it through untouched, and the engine must read it back.
    ("wait", "600-1400", "", ""),
    ("ask", "Customer name", "Acme, Inc", ""),              # input, with a suggestion
    ("collect", "Order number", "", ""),                    # collect the selection
    ("collect", "Total | price", "Amount box", ""),         # collect a named box's value
    # set: names a value; the value may reference other names, and carries the
    # same adversarial characters as any other param.
    ("set", "Greeting", "Hi {{Customer name}} | 100% done\nline two", ""),
    # capture: name | cmd.exe command line (quotes, pipe, percent, {{...}}) |
    # timeout seconds — and the blank-timeout form (the engine's 30 s).
    ("capture", "Invoice Data", r'python "C:\x y\invoice.py" {{selected_files}} | findstr 100%', "90"),
    ("capture", "Stamp", "echo %DATE%", ""),
    # module: a hotkey module's phrase (a | and % in it must survive) + the
    # wait in paramB, and the blank-wait form (the engine's 60 s).
    ("module", "send | number 100%", "120", ""),
    ("module", "open toggle timer", "", ""),
    # fill: window | label (with an occurrence suffix and a literal ##) |
    # VALUE in paramC — the one paramC the engine substitutes — plus the
    # empty value that clears a box.
    ("fill", "ahk_exe chrome.exe", "Amount | Line ##1#2", "{{Amount}} 1,234.50 | 100%"),
    ("fill", "ahk_exe chrome.exe", "Memo", ""),
    # the relative label (2026-10-12): quotes, a > chain, a | and % inside an
    # anchor, and an occurrence - all must survive the round trip.
    ("fill", "ahk_exe chrome.exe", 'after "Deductions | 100%" > "Insurance"#2', "{{Ins}}"),
    # waitfor: condType alone, condType + seconds, and the windowless clipboard
    # wait — paramC carries both halves and must survive the round trip.
    ("waitfor", "ahk_exe notepad.exe", "Save | As...", "elementexists"),
    ("waitfor", "ahk_exe notepad.exe", "No results found", "textnotvisible,30"),
    ("waitfor", "", "", "clipboardchanged,5"),
    # the file steps (2026-11-10): a | % and {{...}} in the where / new name /
    # folder, a date token, the blank-where and blank-seconds forms, and the
    # create flag in paramC — all must survive the round trip.
    ("waitfile", "Download", r"C:\Scans | 100%\{{Client}}\*.pdf", "90"),
    ("waitfile", "Scan", "", ""),
    ("renamefile", "{{Download}}", "{{date:MM-DD-YYYY}} {{Client}} | 100% W-2 {{}}", ""),
    ("movefile", "{{selected_file}}", r"\\srv\share\{{Client}} | 100%", "create"),
    ("movefile", "{{Download}}", r"{{documents}}\Clients", ""),
    ("text", "{{Greeting}} for {{Order number}}", "", ""),  # {{...}} survives encoding
    # if/else/endif branching (condType in paramC): must round-trip too.
    ("if", "ahk_exe notepad.exe", "", "winexists"),
    ("text", "then branch", "", ""),
    ("else", "", "", ""),
    ("text", "else branch", "", ""),
    ("endif", "", "", ""),
    ("if", "Untitled - Notepad", "File | Save", "elementexists"),
    ("endif", "", "", ""),
]


def _expected_line(step) -> str:
    t, a, b, c = (list(step) + ["", "", ""])[:4]
    return f"{t}|{vk.wf_encode(a)}|{vk.wf_encode(b)}|{vk.wf_encode(c)}\n"


def test_workflow_roundtrip_through_real_engine():
    """Python emits .steps.txt -> real WorkflowLoad parses it -> re-emit -> match."""
    with tempfile.TemporaryDirectory() as d:
        in_file = Path(d) / "in.steps.txt"
        out_file = Path(d) / "out.txt"
        vk._write_new(in_file, vk.steps_to_text("Round Trip", STEPS))  # BOM+LF, as create_workflow writes

        r = subprocess.run(
            [vk.AHK_EXE, "/ErrorStdOut", str(HARNESS), str(in_file), str(out_file)],
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, f"harness failed: {r.stdout}{r.stderr}"

        got = out_file.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        want = "".join(_expected_line(s) for s in STEPS)
        assert got == want, f"round-trip mismatch:\n--- got ---\n{got}\n--- want ---\n{want}"


def test_run_record_reads_back_what_the_engine_wrote():
    """The engine records a run; the writer reads it back the same way.

    This is a two-implementation seam like every other one here: AutoHotkey's
    IniWrite creates the file as UTF-16LE with a BOM, and the reason string it
    stores is what run_workflow_batch reports instead of the exit code (which
    is always 0 and always said "Finished cleanly")."""
    with tempfile.TemporaryDirectory() as d:
        name = "ConformanceRunRecord"
        r = subprocess.run(
            [vk.AHK_EXE, "/ErrorStdOut", str(RUN_HARNESS), d, name],
            capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 0, f"harness failed: {r.stdout}{r.stderr}"

        ini = Path(d) / "workflow-runs.ini"
        log = Path(d) / "workflow-runs.log"
        assert ini.exists(), "engine wrote no run record"
        assert ini.read_bytes()[:2] == b"\xff\xfe", "expected AHK's UTF-16LE BOM"
        assert log.exists(), "engine wrote no run log"

        orig_ini, orig_log = vk._runs_ini, vk._runs_log
        try:
            vk._runs_ini = lambda: ini
            vk._runs_log = lambda: log
            rec = vk.read_run_record(name)
            assert rec, "writer read no record back"
            rep = vk._run_report(name)
        finally:
            vk._runs_ini, vk._runs_log = orig_ini, orig_log

        assert rep["outcome"] == "failed" and "ok" not in rep and "log" not in rep, rep
        assert rep["failed_step"] == 2, rep          # not 1, not 3 — the `if` step
        assert rep["steps_total"] == 3, rep
        assert "notacondition" in rep["reason"], rep  # the string the popup used to eat
        assert rep["passes_done"] == 2 and rep["passes_total"] == 5, rep
        assert any("FAILED at step 2/3" in l for l in rep["trace"]), rep["trace"]
        assert not any("step 3/3" in l for l in rep["trace"]), "step after the failure ran"
        # Each trace line starts with its time only; no start marker, and no
        # closing 'run failed' line repeating the FAILED line's reason.
        assert all(re.match(r"\d\d:\d\d:\d\d  ", l) for l in rep["trace"]), rep["trace"]
        assert not any(name in l or "---- run started" in l or "---- run failed" in l
                       for l in rep["trace"]), rep["trace"]

        # A record older than `since` belongs to an earlier run and must not be
        # reported as this one's.
        try:
            vk._runs_ini, vk._runs_log = lambda: ini, lambda: log
            assert vk._run_report(name, since="29990101000000") == {}
            assert vk._run_report(name, since=rec["started"]) != {}

            # A plain run after a loop replaces the loop's record WHOLE: no
            # stale pass counts or loop start time reported as this run's.
            stale = vk.read_run_record(name + "Stale")
            assert stale.get("outcome") == "ok", stale
            for k in ("passes_done", "passes_total", "collected_rows",
                      "loop_started", "loop_started_text"):
                assert k not in stale, f"stale loop key {k!r} survived: {stale}"
            srep = vk._run_report(name + "Stale")
            assert "passes_total" not in srep, srep
            assert srep["started"] == stale["started_text"], srep
            # ...and writing one section never disturbs another's.
            assert vk.read_run_record(name).get("outcome") == "failed"
        finally:
            vk._runs_ini, vk._runs_log = orig_ini, orig_log


def test_body_status_reads_back_what_ahk_wrote():
    """A long-running hotkey body publishes progress; the writer reads it back.

    Another AHK-writes / Python-reads seam: BodyStatus() in _Common.ahk writes
    "<yyyyMMddHHmmss>|<text>" as UTF-8, and body_status() parses it here. Both
    sides implement the format independently, which is exactly the arrangement
    that drifts unless a real round trip pins it."""
    with tempfile.TemporaryDirectory() as d:
        base, text = "ConformanceBodyZz", "3 / 766 - Acme Holdings"
        r = subprocess.run(
            [vk.AHK_EXE, "/ErrorStdOut", str(BODY_HARNESS), d, base, text],
            capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 0, f"harness failed: {r.stdout}{r.stderr}"

        # The AHK side chose this path from the base alone; the Python side
        # must choose the same NAME, or the read half looks at the wrong file.
        written = Path(d) / "logs" / f"body-status-{base}.txt"
        assert written.exists(), f"the AHK helper wrote no status file: {list(Path(d).rglob('*'))}"
        assert written.name == vk._body_status_file(base).name, "the two sides name it differently"

        orig = vk._body_status_file
        try:
            vk._body_status_file = lambda b: Path(d) / "logs" / f"body-status-{b}.txt"
            st = vk.body_status(base)
        finally:
            vk._body_status_file = orig

        assert st, "writer read no status back"
        assert st["text"] == text, st
        assert re.fullmatch(r"\d{14}", st["when"]), st       # AHK's A_Now stamp
        assert 0 <= st["age_seconds"] < 120, st              # just written
        assert vk.body_status("NoSuchBodyZz") is None

    # The names each side derives must match, not just the contents.
    assert vk._body_status_file("MyModule").name == "body-status-MyModule.txt"


def test_uia_probe_tree_reads_a_real_window():
    """dump_uia_tree end to end: the committed probe (mcp\\uia_probe.ahk on top
    of lib\\UIA.ahk) walks a real window in ANOTHER process and the writer
    parses the report back. One more AHK-writes / Python-reads seam — the
    header / blank line / tree layout and its UTF-8 encoding are implemented
    independently on both sides, which is the arrangement that drifts."""
    with tempfile.TemporaryDirectory() as d:
        target = Path(d) / "target.ahk"
        target.write_text(
            '#Requires AutoHotkey v2.0\n'
            '#SingleInstance Off\n'
            'g := Gui("+AlwaysOnTop", "VKConformanceUia_ZZ")\n'
            'g.AddText("w220", "Probe Label Zz")\n'
            'g.AddButton("w220", "Probe Button Zz")\n'
            # A row two levels down (window > list > row): what max_depth=1 cuts.
            'g.AddListView("w220 h60", ["Col"]).Add(, "Deep Row Zz")\n'
            'g.Show("x0 y0 NoActivate")\n'          # do not steal the user's focus
            'SetTimer(() => ExitApp(0), -60000)\n',
            encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(target)])
        try:
            got = vk.dump_uia_tree("VKConformanceUia_ZZ", max_depth=6, max_lines=100)
            assert got["window_title"] == "VKConformanceUia_ZZ", got
            assert 'Button "Probe Button Zz"' in got["tree"], got["tree"]
            assert got["lines"] >= 3, got
            assert "note" not in got, got            # nowhere near the cap

            # The walk's own numbers come back (2026-10-12): nothing was cut
            # in a three-control window, and the fingerprint is 8 hex digits.
            assert got["nodes"] >= 3 and got["cut_at_depth"] == 0, got
            assert got["budget_hit"] is False, got
            assert re.fullmatch(r"[0-9a-f]{8}", got["fingerprint"]), got

            # The filter narrows the report but keeps the walk (and the indent).
            filt = vk.dump_uia_tree("VKConformanceUia_ZZ", name_filter="Probe Button")
            assert 'Button "Probe Button Zz"' in filt["tree"], filt["tree"]
            assert "Probe Label Zz" not in filt["tree"], filt["tree"]
            # ...so the fingerprint ignores the filter (same depth, same page).
            same = vk.dump_uia_tree("VKConformanceUia_ZZ", max_depth=8,
                                    name_filter="Probe Button")
            assert same["fingerprint"] == vk.dump_uia_tree(
                "VKConformanceUia_ZZ", max_depth=8)["fingerprint"], same

            # A filter that matches nothing in a COMPLETE walk says so...
            none = vk.dump_uia_tree("VKConformanceUia_ZZ", name_filter="NoSuchNameZzQ")
            assert none["lines"] == 0 and "complete walk" in none["note"], none
            # ...and a walk cut by max_depth says THAT, not "nothing there".
            shallow = vk.dump_uia_tree("VKConformanceUia_ZZ", max_depth=1,
                                       name_filter="Deep Row Zz")
            assert shallow["lines"] == 0 and shallow["cut_at_depth"] >= 1, shallow
            assert "INCOMPLETE" in shallow["note"], shallow["note"]
            assert "cut off at max_depth=1" in shallow["note"], shallow["note"]
            found = vk.dump_uia_tree("VKConformanceUia_ZZ", max_depth=6,
                                     name_filter="Deep Row Zz")
            assert found["lines"] >= 1 and "note" not in found, found
            # A deeper walk of a tree shallower than both depths visits the
            # same nodes, so it agrees — the fingerprint tracks content only.
            deep = vk.dump_uia_tree("VKConformanceUia_ZZ", max_depth=60)
            assert deep["fingerprint"] == got["fingerprint"], (deep, got)

            # A window that doesn't exist is an error, not an empty dump.
            try:
                vk.dump_uia_tree("NoSuchWindowZzQ_13579")
                assert False, "a missing window must raise"
            except vk.VoiceKitError as e:
                assert "not found" in str(e).lower()
        finally:
            p.terminate()
            p.wait(timeout=10)      # the temp dir can't be removed while the
                                    # target still holds its script file


def test_dump_uia_tree_says_when_the_walk_was_cut():
    """2026-10-12 feedback: a dump capped at depth 25 showed a form's inputs
    as empty groups, and a name_filter for a field's label came back with zero
    lines and NO warning — nearly concluded "it isn't there". The writer
    parses the probe's walk stats and turns them into a plain-words note. A
    fake probe report drives every branch (a live page deep enough to cut
    isn't something a test can conjure)."""
    sent = []

    def fake(header: str, tree: str = ""):
        def run(args, timeout=30):
            sent.append(args)
            return header + "\n\n" + tree
        return run

    orig = vk._run_uia_probe
    try:
        base = ("window_title=Return\nwindow_class=Chrome_WidgetWin_1\n"
                "window_exe=chrome.exe\nmax_depth={d}\nvisited={v}\ncut_at_depth={c}\n"
                "budget_hit={b}\ntime_hit={t}\nlines_hit=0\nfingerprint=1a2b3c4d\nlines={n}")
        # A filtered dump that matched nothing because the walk was cut.
        vk._run_uia_probe = fake(base.format(d=25, v=4100, c=37, b=0, t=0, n=0))
        r = vk.dump_uia_tree("ahk_exe chrome.exe", max_depth=25, name_filter="insurance")
        assert (r["nodes"], r["cut_at_depth"], r["budget_hit"], r["fingerprint"]) == \
            (4100, 37, False, "1a2b3c4d"), r
        assert "INCOMPLETE" in r["note"] and "37 subtrees were cut off at max_depth=25" \
            in r["note"] and "raise max_depth" in r["note"], r["note"]
        assert "time_hit" not in r, r
        # The cap is 100 now, not 25 — and above it, clamps to 100.
        vk.dump_uia_tree("x", max_depth=80)
        vk.dump_uia_tree("x", max_depth=500)
        assert [a[2] for a in sent[-2:]] == [80, vk.DUMP_MAX_DEPTH] and vk.DUMP_MAX_DEPTH == 100, sent
        # At the cap, the advice changes (it can't be raised further).
        vk._run_uia_probe = fake(base.format(d=100, v=900, c=1, b=0, t=0, n=0))
        r = vk.dump_uia_tree("x", max_depth=100, name_filter="zz")
        assert "1 subtree was cut off at max_depth=100" in r["note"] and "snippet" in r["note"], r
        # The node budget and the time cap are named too.
        vk._run_uia_probe = fake(base.format(d=40, v=6000, c=0, b=1, t=0, n=0))
        r = vk.dump_uia_tree("x", max_depth=40, name_filter="zz")
        assert r["budget_hit"] is True and "node budget (6000 nodes)" in r["note"], r
        # A cut walk's fingerprint is not a page-change detector: a budget
        # cut covers only the first nodes (said), a time cut is not
        # reproducible at all (withheld, even from a probe that sent one).
        assert r["fingerprint"] == "1a2b3c4d" and "covers only those first 6000 nodes" \
            in r["note"], r
        vk._run_uia_probe = fake(base.format(d=40, v=2500, c=0, b=0, t=1, n=0))
        r = vk.dump_uia_tree("x", max_depth=40)
        assert r.get("time_hit") is True and "time limit after 2500 nodes" in r["note"], r
        assert r["fingerprint"] == "" and "No fingerprint" in r["note"], r
        # A complete walk that matched nothing says it really isn't there.
        vk._run_uia_probe = fake(base.format(d=8, v=120, c=0, b=0, t=0, n=0))
        r = vk.dump_uia_tree("x", name_filter="zz")
        assert "complete walk (120 nodes)" in r["note"] and "INCOMPLETE" not in r["note"], r
        # A complete walk with matches needs no note at all.
        vk._run_uia_probe = fake(base.format(d=8, v=120, c=0, b=0, t=0, n=1), 'Edit "zz"')
        r = vk.dump_uia_tree("x", name_filter="zz")
        assert "note" not in r and r["tree"] == 'Edit "zz"', r
        # The reply indents one space per level (the probe writes two), and a
        # dump cut at max_lines names the ways to narrow it.
        vk._run_uia_probe = fake(base.replace("lines_hit=0", "lines_hit=1").format(
            d=8, v=120, c=0, b=0, t=0, n=3), 'Pane "p"\n  Button "b"\n    Text "  two  "')
        r = vk.dump_uia_tree("x")
        assert r["tree"] == 'Pane "p"\n Button "b"\n  Text "  two  "', r["tree"]
        assert "max_lines=150" in r["note"] and "name_filter" in r["note"] and \
            "root_id / root_name" in r["note"], r["note"]
        # An older probe (no stats lines) still parses: zeros, no note.
        vk._run_uia_probe = fake("window_title=T\nlines=1", 'Button "b"')
        r = vk.dump_uia_tree("x")
        assert (r["nodes"], r["cut_at_depth"], r["budget_hit"], r["fingerprint"]) == \
            (0, 0, False, ""), r
        assert "note" not in r, r
    finally:
        vk._run_uia_probe = orig


def test_dump_uia_tree_root_positions_visible_only():
    """2026-10-14 feedback: dump_uia_tree could only start from a window, so
    one panel's subtree with positions meant a hand-rolled walk every time.
    root_id / root_name / positions / visible_only reach the probe in its
    argument order (window, max_depth, max_lines, name_filter, root_id,
    root_name, positions 0|1, visible_only 0|1); the probe's root= header
    comes back as 'root'; and the note speaks of the subtree — and never
    calls an empty visible_only dump "not there" (offscreen elements were
    walked, only hidden from the listing). A fake probe drives it."""
    sent = []

    def fake(header: str, tree: str = ""):
        def run(args, timeout=30):
            sent.append(args)
            return header + "\n\n" + tree
        return run

    orig = vk._run_uia_probe
    try:
        base = ("window_title=Karbon\nvisited={v}\ncut_at_depth={c}\nbudget_hit=0\ntime_hit=0\n"
                "lines_hit=0\nfingerprint=0badf00d\nlines={n}{root}")
        root = '\nroot=Pane "Triage" <id=triage-panel>'
        vk._run_uia_probe = fake(base.format(v=40, c=0, n=1, root=root),
                                 'Pane "Triage" @10,20 300x400')
        r = vk.dump_uia_tree("ahk_exe chrome.exe", root_id="triage-panel", positions=True,
                             visible_only=True)
        # 2026-12: every trailing position is sent, the five new ones too
        # (include_browser_ui, named_only, types, start_line, show).
        assert sent[-1] == ["tree", "ahk_exe chrome.exe", 8, 150, "", "triage-panel", "", 1, 1,
                            0, 0, "", 1, "names"], sent[-1]
        assert r["root"] == 'Pane "Triage" <id=triage-panel>' and "note" not in r, r
        vk.dump_uia_tree("x", root_name="Inbox")
        assert sent[-1][5:] == ["", "Inbox", 0, 0, 0, 0, "", 1, "names"], sent[-1]
        vk.dump_uia_tree("x")                     # no root: no 'root', defaults sent
        assert sent[-1][5:] == ["", "", 0, 0, 0, 0, "", 1, "names"], sent[-1]

        # A subtree walk that matched nothing: "under <root>", not "in the tree".
        vk._run_uia_probe = fake(base.format(v=40, c=0, n=0, root=root))
        r = vk.dump_uia_tree("x", root_id="triage-panel", name_filter="Download")
        assert "isn't under Pane \"Triage\" <id=triage-panel> right now" in r["note"], r["note"]
        # visible_only with nothing listed: maybe scrolled away — never "not there".
        r = vk.dump_uia_tree("x", root_id="triage-panel", name_filter="Download",
                             visible_only=True)
        assert "matched nothing VISIBLE" in r["note"] and "scrolled out of view" in r["note"], r
        assert "isn't under" not in r["note"], r["note"]
        r = vk.dump_uia_tree("x", root_id="triage-panel", visible_only=True)
        assert r["note"].startswith("Nothing was listed (visible_only)"), r["note"]
        # ...and with a cut walk, INCOMPLETE wins.
        vk._run_uia_probe = fake(base.format(v=40, c=3, n=0, root=root))
        r = vk.dump_uia_tree("x", root_id="triage-panel", visible_only=True)
        assert "INCOMPLETE" in r["note"], r["note"]

        # A root the probe can't find is its error= answer, raised as is.
        vk._run_uia_probe = fake("error=No element with AutomationId 'nope' in that window: "
                                 "no match after 3000 ms")
        _raises(lambda: vk.dump_uia_tree("x", root_id="nope"), "AutomationId 'nope'",
                exc=vk.VoiceKitError)
        # A probe that ignored the root (no root= line) must not pass its
        # whole-window dump off as the subtree.
        vk._run_uia_probe = fake(base.format(v=40, c=0, n=1, root=""), 'Window "w"')
        _raises(lambda: vk.dump_uia_tree("x", root_name="Inbox"), "whole window",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.dump_uia_tree("x", root_id="a\nb"), "one line",
                exc=vk.VoiceKitError)
    finally:
        vk._run_uia_probe = orig


def test_dump_uia_tree_subtree_of_a_real_window():
    """The same against the real probe (mcp\\uia_probe.ahk, the UIA agent's
    side of the contract) and a throwaway window: a dump rooted at a named
    control, with positions on every line, visible_only keeping an on-screen
    control, and a missing root an error that names it."""
    with tempfile.TemporaryDirectory() as d:
        target = Path(d) / "target.ahk"
        target.write_text(
            '#Requires AutoHotkey v2.0\n'
            '#SingleInstance Off\n'
            'g := Gui("+AlwaysOnTop", "VKConformanceUiaRoot_ZZ")\n'
            'g.AddText("w220", "Root Label Zz")\n'
            'g.AddButton("w220", "Root Button Zz")\n'
            # Outside the window's own box (it is shown 260 wide): in the
            # tree, with a rectangle, but nothing of it can be seen.
            'g.AddButton("x600 y10 w100", "Clipped Button Zz")\n'
            'g.Show("x0 y0 w260 h120 NoActivate")\n'
            'SetTimer(() => ExitApp(0), -60000)\n', encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(target)])
        try:
            got = vk.dump_uia_tree("VKConformanceUiaRoot_ZZ", root_name="Root Button Zz",
                                   positions=True)
            assert "Root Button Zz" in got.get("root", ""), got
            lines = got["tree"].split("\n")
            assert lines and "Root Button Zz" in lines[0], got
            assert "Root Label Zz" not in got["tree"], "a subtree dump stays in the subtree"
            assert all(re.search(r" @(-?\d+,-?\d+ \d+x\d+|none)$", ln) for ln in lines), lines
            # visible_only filters LINES: the clipped button is in a plain dump
            # and gone from a visible_only one, while the walk itself — node
            # count and fingerprint — is the same (review 2026-10-14: the old
            # check passed with the flag ignored).
            plain = vk.dump_uia_tree("VKConformanceUiaRoot_ZZ")
            vis = vk.dump_uia_tree("VKConformanceUiaRoot_ZZ", visible_only=True)
            assert "Clipped Button Zz" in plain["tree"], plain
            assert "Root Button Zz" in vis["tree"], vis
            assert "Clipped Button Zz" not in vis["tree"], vis
            assert vis["nodes"] == plain["nodes"] and vis["fingerprint"] == plain["fingerprint"] \
                and plain["fingerprint"], (plain, vis)
            _raises(lambda: vk.dump_uia_tree("VKConformanceUiaRoot_ZZ",
                                             root_name="No Such Root Zz"),
                    "No Such Root Zz", exc=vk.VoiceKitError)
        finally:
            p.terminate()
            p.wait(timeout=10)


def test_dump_uia_tree_page_and_line_options():
    """2026-12 field feedback (a Chrome dump that was 119 lines of the
    browser's own toolbar and bookmarks, then a complete-looking walk with no
    page in it; hand-written length / checksum snippets; repeating a capped
    dump; Excel's grid as 357 cell addresses): include_browser_ui, named_only,
    control_types, start_line and show reach the probe in its argument
    order; `scope`, `next_line` and the notes come back; a bad control_types
    entry or show is refused without echoing it. A fake probe drives it."""
    sent = []

    def fake(header: str, tree: str = ""):
        def run(args, timeout=30):
            sent.append(args)
            return header + "\n\n" + tree
        return run

    base = ("window_title=Return - Google Chrome\nwindow_class=Chrome_WidgetWin_1\n"
            "window_exe=chrome.exe\n{extra}max_depth=8\nvisited=40\ncut_at_depth=0\n"
            "budget_hit=0\ntime_hit={t}\nlines_hit={lh}\nfingerprint=0badf00d\nlines={n}")
    orig = vk._run_uia_probe
    try:
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=1), 'Button "b"')
        vk.dump_uia_tree("x", include_browser_ui=True, named_only=True,
                         control_types=["Button", " edit ", "50029"], start_line=7,
                         show="LENGTHS")
        assert sent[-1][9:] == [1, 1, "Button,edit,50029", 7, "lengths"], sent[-1]
        vk.dump_uia_tree("x", start_line=0, control_types=[])
        assert sent[-1][9:] == [0, 0, "", 1, "names"], sent[-1]          # clamped to 1
        # Refusals name the position, never the text the caller sent.
        n = len(sent)
        for bad in (["Button", "Bu tton; zz"], ["Button", ""], ["x" * 31], [7]):
            msg = _raises(lambda: vk.dump_uia_tree("x", control_types=bad), "control_types entry",
                          exc=vk.VoiceKitError)
            assert "tton; zz" not in msg and "xxxx" not in msg, msg
        assert "entry 2" in _raises(lambda: vk.dump_uia_tree("x", control_types=["A", "B C"]),
                                    exc=vk.VoiceKitError)
        _raises(lambda: vk.dump_uia_tree("x", control_types="Button"), "is a list",
                exc=vk.VoiceKitError)
        msg = _raises(lambda: vk.dump_uia_tree("x", show="secretzz"), "'names'",
                      exc=vk.VoiceKitError)
        assert "secretzz" not in msg, msg
        assert len(sent) == n, "a refused argument never runs the probe"
        # The probe's own refusal (an unknown type name) is raised as is.
        vk._run_uia_probe = fake("error=Unknown control type (entry 2 of control_types); "
                                 "known: Button, Calendar")
        _raises(lambda: vk.dump_uia_tree("x", control_types=["Button", "Buttton"]),
                "entry 2 of control_types", exc=vk.VoiceKitError)

        # Page mode: scope 'page', root = the Document, no note.
        vk._run_uia_probe = fake(base.format(extra='scope=page\nroot=Document "Return" '
                                             '<id=RootWebArea>\n', t=0, lh=0, n=1),
                                 'Document "Return" <id=RootWebArea>')
        r = vk.dump_uia_tree("ahk_exe chrome.exe")
        assert r["scope"] == "page" and r["root"].startswith("Document") and "note" not in r, r
        # A plain (non-browser) dump carries no scope.
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=1), 'Button "b"')
        assert "scope" not in vk.dump_uia_tree("x")
        # No page in a whole-window dump: the note says so first.
        why = ("no web page in this browser window's UI Automation tree yet. Two known "
               "causes: Chromium publishes ... (try again in a moment); and a covered, "
               "minimised or locked-screen window is treated like a background tab (bring "
               "it to the front, then retry)")
        vk._run_uia_probe = fake(base.format(extra=f"page_why={why}\n", t=0, lh=0, n=1),
                                 'Window "w"')
        r = vk.dump_uia_tree("x", include_browser_ui=True)
        assert r["note"].startswith("The page is missing from this walk") and \
            "background tab" in r["note"] and "page_why" not in r, r
        # ...and page mode without a page is the probe's error.
        vk._run_uia_probe = fake("error=No web page in this browser window's UI Automation "
                                 "tree yet. Two known causes: ... Only the browser's own tabs "
                                 "and toolbars are there (include_browser_ui dumps them)")
        _raises(lambda: vk.dump_uia_tree("x"), "include_browser_ui dumps them",
                exc=vk.VoiceKitError)

        # next_line only when the listing was cut, = start_line + lines.
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=1, n=3),
                                 'Pane "p"\n  Button "b"\n  Button "c"')
        r = vk.dump_uia_tree("x", start_line=4)
        assert r["next_line"] == 7, r
        assert "continue with start_line=7 and the same arguments" in r["note"] and \
            "max_lines=150" in r["note"] and "control_types" in r["note"] and \
            "Continuing is unreliable" not in r["note"], r["note"]
        vk._run_uia_probe = fake(base.format(extra="", t=1, lh=1, n=3), 'Pane "p"')
        r = vk.dump_uia_tree("x")
        assert r["next_line"] == 4 and "Continuing is unreliable" in r["note"], r
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=2), 'Pane "p"\n  Button "b"')
        assert "next_line" not in vk.dump_uia_tree("x", start_line=5)
        # A start_line past the end of an unfiltered listing says so.
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=0))
        r = vk.dump_uia_tree("x", start_line=500)
        assert "Nothing at start_line=500" in r["note"] and "matched" not in r["note"], r
        # Review 2026-12-23 (F5): with a filter the probe can't tell "fewer
        # than N matched" from "none matched" (it sends no match count), so
        # the note never claims either; after a cut walk it never says the
        # listing ends.
        r = vk.dump_uia_tree("x", start_line=500, name_filter="zz")
        assert "Nothing was listed from start_line=500" in r["note"] and "perhaps none at " \
            "all" in r["note"] and "start_line=1" in r["note"] and "ends before" not in \
            r["note"], r["note"]
        vk._run_uia_probe = fake(base.format(extra="", t=1, lh=0, n=0))
        r = vk.dump_uia_tree("x", start_line=3)
        assert "in what was walked" in r["note"] and "ends before" not in r["note"], r["note"]
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=0))
        r = vk.dump_uia_tree("x", control_types=["Table"])
        assert "Nothing of the types in control_types was listed in the complete walk" \
            in r["note"], r["note"]
        # Review 2026-12-23 (F1): a listing that exactly fills max_lines is
        # not cut when the probe says lines_hit=0 — no note, no next_line.
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=2), 'Pane "p"\n  Button "b"')
        r = vk.dump_uia_tree("x", max_lines=2)
        assert "note" not in r and "next_line" not in r, r
        # A probe with no lines_hit line at all: "may have been cut", never "were".
        vk._run_uia_probe = fake(base.replace("lines_hit={lh}\n", "").format(extra="", t=0, n=2),
                                 'Pane "p"\n  Button "b"')
        r = vk.dump_uia_tree("x", max_lines=2)
        assert "may have been cut" in r["note"] and "were cut" not in r["note"], r
        # F2: in lengths mode the reply carries no window title and no root
        # name, whatever the probe sends; kept captions stay; name_filter /
        # root_name are refused before the probe runs, never echoed.
        vk._run_uia_probe = fake(base.format(extra='root=TabItem "Smith John 2025" <id=t1>\n',
                                             t=0, lh=0, n=1), 'TabItem [15 chars] <id=t1>')
        r = vk.dump_uia_tree("x", root_id="t1", show="lengths")
        assert r["window_title"] == "[22 chars]" and r["root"] == "TabItem [15 chars] <id=t1>" \
            and "Smith" not in json.dumps(r) and "Chrome" not in r["window_title"], r
        vk._run_uia_probe = fake(base.format(extra='root=Button "Pay now"\n', t=0, lh=0, n=1),
                                 'Button "Pay now"')
        r = vk.dump_uia_tree("x", root_id="b", show="lengths")
        assert r["root"] == 'Button "Pay now"', r
        # A root line of another shape (an id with '>', positions after it,
        # an unclosed quote) never goes out with its name in clear.
        for raw, want in (('Text "Smith" <id=a>b> @1,2 3x4', "Text [5 chars] <id=a>b> @1,2 3x4"),
                          ('Text "Smith <id=a>', "Text [12 chars]")):
            got = {"root": raw}
            vk._dump_lengths_header(got)
            assert got["root"] == want, got
        r = vk.dump_uia_tree("x", root_id="b")
        assert r["window_title"] == "Return - Google Chrome", "names mode is unchanged"
        n = len(sent)
        for kw in ({"name_filter": "Smithzz"}, {"root_name": "Smithzz"}):
            msg = _raises(lambda: vk.dump_uia_tree("x", show="lengths", **kw),
                          "can't be used with show='lengths'", exc=vk.VoiceKitError)
            assert "Smithzz" not in msg, msg
        assert len(sent) == n, "refused before the probe"

        # Excel's grid (D7): a sentence only for Excel, pointing at COM.
        xl = base.replace("Chrome_WidgetWin_1", "XLMAIN").replace("chrome.exe", "EXCEL.EXE")
        vk._run_uia_probe = fake(xl.format(extra="", t=0, lh=0, n=3),
                                 'Pane "Grid"\n  DataItem "A1"\n  DataItem "B1"')
        r = vk.dump_uia_tree("x")
        assert "cells on screen" in r["note"] and "read_reference('excel')" in r["note"], r
        r = vk.dump_uia_tree("x", show="values")
        assert "reported no values" in r["note"], r["note"]
        vk._run_uia_probe = fake(xl.format(extra="", t=0, lh=0, n=2),
                                 'Pane "Grid"\n  DataItem "A1" = "Smith"')
        assert "note" not in vk.dump_uia_tree("x", show="values")
        vk._run_uia_probe = fake(base.format(extra="", t=0, lh=0, n=2),
                                 'Pane "Grid"\n  DataItem "A1"')
        assert "note" not in vk.dump_uia_tree("x"), "never for another program"
    finally:
        vk._run_uia_probe = orig


def test_dump_uia_tree_values_are_page_content():
    """What show='values' sends: an element's value is page content, so the
    reply's masking treats it like any UIA text - a path under the profile in
    it becomes %USERPROFILE% and tokens, a name or figure is sent as it is
    (the privacy guide says so, and points at show='lengths', which redacts
    in the probe). The default stays show='names'."""
    with _privacy_sandbox() as s:
        prof = str(pv.profile_dir()).rstrip("\\")
        tree = ('Pane "Form"\n  Edit "Client" = "Zebra Holdings 1234.50"\n'
                f'  Edit "File" = "{prof}\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf"')
        hdr = ("window_title=Form - Notepad\nwindow_class=Notepad\nwindow_exe=notepad.exe\n"
               "visited=3\ncut_at_depth=0\nbudget_hit=0\ntime_hit=0\nlines_hit=0\n"
               "fingerprint=ab\nlines=3")
        sent = []

        def run(args, timeout=30):
            sent.append(args)
            return hdr + "\n\n" + tree
        with _patched(_run_uia_probe=run):
            r = _pv(vk.dump_uia_tree(None, show="values"),
                    text_fields=vk.TEXT_FIELDS["dump_uia_tree"])
            assert sent[-1][-1] == "values", sent[-1]
            vk.dump_uia_tree(None)
            assert sent[-1][-1] == "names", "the default is today's names-only output"
        assert '= "Zebra Holdings 1234.50"' in r["tree"], r["tree"]
        assert "Smith" not in r["tree"] and "%USERPROFILE%\\Documents\\" in r["tree"], r["tree"]
        assert re.search(rf"<file#{_T}>\.pdf", r["tree"]), r["tree"]
    g = vk.read_reference("privacy", find="show='values'")
    assert g["sections"] >= 1 and "show='lengths'" in g["code"], g


def test_dump_uia_tree_options_on_a_real_window():
    """The new options against the real probe and a throwaway window: show
    'lengths' redacts in the probe (the label's text never arrives, a
    button's name does), 'values' adds an edit's text and never a password
    box's, control_types and named_only filter lines without changing the
    walk, start_line continues a cut dump, and the probe-only seam
    VOICEKIT_PROBE_AS_BROWSER drives the page branch on a Win32 window
    (page mode: an error; include_browser_ui: a note)."""
    with tempfile.TemporaryDirectory() as d:
        target = Path(d) / "target.ahk"
        target.write_text(
            '#Requires AutoHotkey v2.0\n'
            '#SingleInstance Off\n'
            'g := Gui("+AlwaysOnTop", "VKConformanceUiaOpts_ZZ")\n'
            # The edits first: an edit after a Text would take its name.
            'g.AddEdit("w220 vAmt", "1234.50")\n'
            'g.AddEdit("w220 Password", "hunter2zz")\n'
            'g.AddButton("w220", "Opts Button Zz")\n'
            'g.AddText("w220", "Opts Label Zz")\n'
            'g.Show("x0 y0 NoActivate")\n'
            'SetTimer(() => ExitApp(0), -90000)\n', encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(target)])
        win = "VKConformanceUiaOpts_ZZ"
        try:
            plain = vk.dump_uia_tree(win, max_lines=100)
            assert "Opts Label Zz" in plain["tree"] and "scope" not in plain, plain
            low = vk.dump_uia_tree(win, max_lines=100, show="lengths")
            assert "Opts Label Zz" not in json.dumps(low), low
            # Review 2026-12-23 (F2): nor the window's own title, anywhere.
            assert win not in json.dumps(low) and low["window_title"] == f"[{len(win)} chars]", low
            assert re.search(r"(?m)^ *Text \[13 chars\]", low["tree"]), low["tree"]
            assert 'Button "Opts Button Zz"' in low["tree"], low["tree"]
            assert "hunter2zz" not in json.dumps(low) and "1234.50" not in low["tree"], low
            val = vk.dump_uia_tree(win, max_lines=100, show="values")
            assert '= "1234.50"' in val["tree"] and "= (password)" in val["tree"], val["tree"]
            assert "hunter2zz" not in json.dumps(val), val
            only = vk.dump_uia_tree(win, max_lines=100, control_types=["Button"])
            lines = only["tree"].split("\n")
            assert lines and all(ln.strip().startswith("Button ") for ln in lines), lines
            named = vk.dump_uia_tree(win, max_lines=100, named_only=True)
            for got in (low, val, only, named):
                assert (got["nodes"], got["fingerprint"]) == (plain["nodes"],
                                                              plain["fingerprint"]), got
            # A cut dump continued from next_line lists exactly the rest.
            first = vk.dump_uia_tree(win, max_lines=2)
            assert first["lines"] == 2 and first["next_line"] == 3, first
            rest = vk.dump_uia_tree(win, max_lines=100, start_line=first["next_line"])
            assert first["tree"].split("\n") + rest["tree"].split("\n") == \
                plain["tree"].split("\n"), (first["tree"], rest["tree"], plain["tree"])
            assert rest["fingerprint"] == first["fingerprint"] == plain["fingerprint"]
            assert "next_line" not in rest, rest
            msg = _raises(lambda: vk.dump_uia_tree(win, control_types=["Button", "Buttton"]),
                          "entry 2 of control_types", exc=vk.VoiceKitError)
            assert "Buttton" not in msg, msg
            # The page branch, through the probe's own test seam.
            old = os.environ.get("VOICEKIT_PROBE_AS_BROWSER")
            os.environ["VOICEKIT_PROBE_AS_BROWSER"] = "1"
            try:
                _raises(lambda: vk.dump_uia_tree(win), "No web page",
                        "include_browser_ui dumps them", exc=vk.VoiceKitError)
                whole = vk.dump_uia_tree(win, max_lines=100, include_browser_ui=True)
                assert whole["note"].startswith("The page is missing from this walk") and \
                    "Opts Button Zz" in whole["tree"] and "scope" not in whole, whole
            finally:
                if old is None:
                    os.environ.pop("VOICEKIT_PROBE_AS_BROWSER", None)
                else:
                    os.environ["VOICEKIT_PROBE_AS_BROWSER"] = old
        finally:
            p.terminate()
            p.wait(timeout=10)


def test_dump_lengths_keeps_the_library_types_and_the_guide_names_them():
    """Review 2026-12-23 (F2): the types whose names show='lengths' keeps are
    lib\\UIA.ahk's _UiaDumpKeepsName; the writer's DUMP_LENGTHS_KEEP (which
    redacts the root line) and the modules guide's list are the same set."""
    src = (vk.REPO_ROOT / "lib" / "UIA.ahk").read_text(encoding="utf-8-sig")
    names = dict((int(i), n) for i, n in re.findall(r'(5\d{4}), "(\w+)"', src))
    body = src.split("_UiaDumpKeepsName(tid) {", 1)[1].split("\n}", 1)[0]
    ids = [int(i) for i in re.findall(r"(5\d{4}), 1", body)]
    assert ids and {names[i] for i in ids} == set(vk.DUMP_LENGTHS_KEEP), \
        (sorted(names[i] for i in ids), vk.DUMP_LENGTHS_KEEP)
    g = " ".join(vk.read_reference("modules", find="show='lengths'")["code"].split())
    para = g.split("show='lengths' prints", 1)[1].split("It hides content", 1)[0]
    listed = set(re.findall(r"\b([A-Z][A-Za-z]+)\b", para.split("except the names of", 1)[1]
                            .split("(", 1)[0]))
    assert listed == set(vk.DUMP_LENGTHS_KEEP), (listed, vk.DUMP_LENGTHS_KEEP)


def test_uia_probe_focus_report_parses():
    """inspect_focus returns a parseable report about the REAL desktop (it is
    read-only, so running it here is safe). Whatever happens to hold focus
    while the suite runs, the shape must hold: focused=True with the element
    fields, or focused=False with a note saying why."""
    got = vk.inspect_focus()
    assert isinstance(got, dict) and "focused" in got, got
    if got["focused"]:
        for k in ("name", "control_type", "control_type_id", "value",
                  "automation_id", "enabled", "rect", "ancestry"):
            assert k in got, f"missing {k}: {got}"
        assert isinstance(got["ancestry"], list), got
    else:
        assert got.get("note"), got


def test_created_files_have_bom_and_lf():
    """AHK writes newly-created files with a UTF-8 BOM and LF endings."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.txt"
        vk._write_new(p, "line1\nline2\n")
        raw = p.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), "missing UTF-8 BOM on created file"
        assert b"\r\n" not in raw, "created file must use LF, not CRLF"


_GEN_DATE = "2031-02-03"            # pinned on both sides; never today's date
_GEN_BODY = 'MsgBox("x")\nSleep(10)   ; a comment\nx := "a `;b"'
_GEN_CASES = [
    ("launcher", "Morning Tabs", "MorningTabs", "Q", _GEN_DATE),
    ("launcher", 'Say "hi" `now', "SayHiNow", "[", _GEN_DATE),
    ("launcher", "Plan 9", "Plan9", "7", _GEN_DATE),
    ("body", "Morning Tabs", "MorningTabs", "Q", "", _GEN_DATE),
    ("body", 'Say "hi" `now', "SayHiNow", "[", "", _GEN_DATE),
    ("body", "Scrape Queue", "ScrapeQueue", "K", _GEN_BODY, _GEN_DATE),
    ("opens", "Team Board", "https://example.com/x?a=1&b=2", _GEN_DATE),
    ("opens", "Semi Colon", "https://example.com/?q=a ;b", _GEN_DATE),
    ("opens", "Progs", r"C:\Program Files", _GEN_DATE),         # exists + space: quoted
    ("opens", "Win Dir", r"C:\Windows", _GEN_DATE),
    ("opens", "Missing Dir", r"C:\No Such Dir Zz 7f3a", _GEN_DATE),
    ("opens", "Quote Tick", 'notepad.exe "C:\\a b\\c.txt" `x', _GEN_DATE),
    ("stub", "Open Public User Folder", "OpenPublicUserFolder", _GEN_DATE),
    ("stub", "Plan 9 Tabs", "Plan9Tabs", _GEN_DATE),
    ("clean", "meeting notes"), ("clean", "MEETING NOTES"), ("clean", "open2tabs"),
    ("clean", "meeting-notes!!"), ("clean", "  multiple   spaces\tand tabs  "),
    ("clean", "Caf\u00e9 na\u00efve \u2014 plan"), ("clean", " \n foo bar \n "), ("clean", "! foo !"), ("clean", ""),
    ("spaceout", "OpenPublicUserFolder"), ("spaceout", "Plan9Tabs"),
    ("spaceout", "VoiceKitHome"), ("spaceout", "ABCDef"), ("spaceout", "x"),
    ("snipenc", "a;b"), ("snipenc", "``"), ("snipenc", "line1\r\nline2\rline3\nline4"),
    ("snipenc", "tab\there ; not a comment"), ("snipenc", "caf\u00e9 \u2014 \u2713"),
    ("snipenc", "`n stays literal"), ("snipenc", "{"),
    ("errmod", 'C:\\Automations\\VoiceKit\\hotkeys\\Foo.ahk (12) : ==> Missing "}"\n     Specifically: blah'),
    ("errmod", 'C:\\My Voice Kit\\hotkeys\\Bar Baz.ahk (3) : ==> Missing ")"'),
    ("errmod", 'C:\\Automations\\VoiceKit\\lib\\Acc.ahk (40) : ==> Missing "}"'),
    ("errmod", ""),
    ("errmod", 'C:\\VK\\hotkeys\\_index.ahk (3) : ==> #Include file "C:\\VK\\hotkeys\\Gone Module.ahk" cannot be opened.'),
    ("errmod", 'C:\\VK\\hotkeys\\Foo.ahk (2) : ==> #Include file "C:\\VK\\hotkeys\\helper.ahk" cannot be opened.'),
    ("errmod", 'C:\\VK\\hotkeys\\_index.ahk (4) : ==> Missing "}"'),
]


def _gen_python(case):
    kind, args = case[0], case[1:]
    if kind == "stub":
        return vk.workflow_stub(*args)
    if kind in ("clean", "spaceout", "snipenc", "errmod"):
        return {"clean": vk.clean_phrase, "spaceout": vk.space_out,
                "snipenc": vk.snip_encode, "errmod": vk._error_module}[kind](args[0])
    date = args[-1]
    with _patched(_today=lambda: date):
        if kind == "launcher":
            return vk._hotkey_launcher_content(*args[:-1])
        if kind == "body":
            return vk._hotkey_body_content(*args[:-1])
        if kind == "opens":
            return vk._opens_content(*args[:-1])
    raise AssertionError(f"no Python generator for {kind}")


def test_generators_match_ahk():
    """Every generator the MCP mirrors, run on BOTH sides and byte-compared:
    the isolated-module launcher and body, the Open Something macro, the
    workflow stub, and the CleanPhrase / SpaceOut / SnipEncode /
    MasterErrorModule ports. The AHK half runs the real functions through
    mcp\\_conformance\\generators.ahk with the same inputs and a pinned date
    (the stub is WfStubContent, the function the Studio's save calls). Then
    every generated script is load-checked in a sandbox tree laid out like
    the real one, since matching bytes are no use if the bytes don't load."""
    with _sandbox(libs=tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))) as d:
        src, out = d / "cases.txt", d / "out.txt"
        src.write_bytes("\x1d".join("\x1e".join(c) for c in _GEN_CASES).encode("utf-8"))
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(GEN_HARNESS), str(src), str(out)],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"generators.ahk failed ({r.returncode}): {r.stdout}{r.stderr}"
        got = out.read_bytes().decode("utf-8").split("\x1d")
        assert len(got) == len(_GEN_CASES), (len(got), len(_GEN_CASES))
        for case, ahk in zip(_GEN_CASES, got):
            py = _gen_python(case)
            assert ahk == py, (f"{case[0]} drifted for {case[1:]!r}:\n--- AHK ---\n{ahk}\n"
                               f"--- Python ---\n{py}")
        # The generated scripts load, each where it would really live.
        (d / "hotkeys" / "bodies").mkdir()
        where = {"launcher": d / "hotkeys", "body": d / "hotkeys" / "bodies",
                 "opens": d / "macros", "stub": d / "macros"}
        for i, (case, text) in enumerate(zip(_GEN_CASES, got)):
            if case[0] not in where:
                continue
            f = where[case[0]] / f"gen{i}.ahk"
            f.write_bytes(text.encode("utf-8"))
            ok, err = vk.validate_ahk(str(f))
            assert ok, f"generated {case[0]} {case[1:]!r} doesn't load:\n{err}"
        assert vk.STUDIO_MARKER in got[[c[0] for c in _GEN_CASES].index("stub")]


def test_naming_and_encoding_parity():
    assert vk.clean_phrase("meeting notes") == "Meeting Notes"
    assert vk.clean_phrase("MEETING NOTES") == "Meeting Notes"
    assert vk.clean_phrase("open2tabs") == "Open2tabs"          # StrTitle: no cap after digit
    assert vk.clean_phrase("meeting-notes!!") == "Meetingnotes"  # punctuation deleted, not spaced
    assert vk.to_base("Meeting Notes") == "MeetingNotes"
    assert vk.space_out("OpenPublicUserFolder") == "Open Public User Folder"
    for r in ("CON", "prn", "Nul", "COM1", "LPT9"):
        assert vk.is_reserved(r), r
    for ok in ("Notes", "Com", "Con1", ""):
        assert not vk.is_reserved(ok) or ok == "", ok
    # WfEncode/WfDecode inverse on nasty input
    for s in ("a|b%c\r\nx", "100% | done", "plain", "%25%7C%0A"):
        assert vk.wf_decode(vk.wf_encode(s)) == s


def test_allocate_bridge_key_is_free_and_in_pool():
    """Against a sandbox map (never the user's live one): taken keys —
    active or commented out — are skipped, and the answer is in the pool."""
    with _sandbox() as d:
        (d / "bridge-map.txt").write_text(
            "; map\nCtrl+Alt+Shift+A|a|hotkeys\\A.ahk|x\n"
            ";Ctrl+Alt+Shift+B|b|hotkeys\\B.ahk|x\n", encoding="utf-8")
        k = vk.allocate_bridge_key()
        assert k in vk.BRIDGE_POOL
        used = (d / "bridge-map.txt").read_text(encoding="utf-8-sig")
        assert f"Ctrl+Alt+Shift+{k}|" not in used, "allocator returned an in-use key"
        assert k not in "ABENRXHIC", f"allocator handed out a taken/reserved key: {k}"


def test_ai_template_validates_and_fills():
    """The committed AI-action template must load-check as-is (placeholders live
    only in comments/strings), and the fill must leave no {{...}} behind."""
    tpl = vk.REPO_ROOT / "templates" / "ai-template.ahk"
    ok, err = vk.validate_ahk(str(tpl))
    assert ok, f"ai-template.ahk failed /validate: {err}"
    filled = vk._ai_action_content("Fix Grammar", "FixGrammar")
    assert "{{" not in filled and "}}" not in filled, "unfilled placeholder left in AI action"
    assert '"open Fix Grammar"' in filled
    assert "FixGrammar.prompt.txt" in filled


def test_template_fill_preserves_line_endings():
    """Template-filled macros (AI action + placeholder launch/hotkey) must carry
    the SAME line endings the template has on disk — the AHK generators fill via
    FileRead+FileAppend with no EOL translation, so byte parity requires it."""
    def tpl_is_crlf(name):
        return b"\r\n" in (vk.REPO_ROOT / "templates" / name).read_bytes()

    ai = vk._ai_action_content("Fix Grammar", "FixGrammar")
    assert ("\r\n" in ai) == tpl_is_crlf("ai-template.ahk"), \
        "AI-action macro endings diverge from the template AHK reads"
    launch = vk._launch_content("Test Ping", None)          # None => template path
    assert ("\r\n" in launch) == tpl_is_crlf("launch-template.ahk"), \
        "launch placeholder endings diverge from its template"
    hotkey = vk._hotkey_content("Test Bridge", "A", None)   # None => template path
    assert ("\r\n" in hotkey) == tpl_is_crlf("hotkey-template.ahk"), \
        "hotkey placeholder endings diverge from its template"


def test_opens_guards():
    """opens rejects line breaks / empties (injection + dead-macro guards).
    (press_hotkey's malformed-key guard is exercised for real in
    test_fix_regressions_via_monkeypatch.)"""
    for bad in ("", "   ", "https://x\nMsgBox(1)", "a\rb"):
        try:
            vk.create_launch_macro("Guard Probe", opens=bad)
            assert False, f"opens={bad!r} should be rejected"
        except vk.VoiceKitError:
            pass


def test_ahk_str_lit_and_opens_content():
    """ahk_str_lit mirrors NewAutomation.ahk AhkStrLit; _opens_content keeps the
    ';  Opens:' header line the home window parses."""
    assert vk.ahk_str_lit('say "hi"') == '"say `"hi`""'
    assert vk.ahk_str_lit("tick`mark") == '"tick``mark"'
    assert vk.ahk_str_lit("a\r\nb") == '"a`nb"'
    assert vk.ahk_str_lit("a ;b") == '"a `;b"', "a space-preceded ';' starts a comment"
    c = vk._opens_content("Team Board", "https://example.com/x")
    assert ";  Opens:  https://example.com/x\n" in c
    assert 'Run("https://example.com/x")\n' in c
    # An existing path containing a space gets embedded quotes (Run needs them).
    spaced = r"C:\Program Files"
    if Path(spaced).exists():
        c2 = vk._opens_content("Progs", spaced)
        assert f'Run("`"{spaced}`"")' in c2


_STRLIT_CASES = [
    "plain", 'say "hi"', "tick`mark", "a\r\nb", "SELECT 1 ; SELECT 2",
    "https://example.com/?q=a ;b", "semi;colon", "`;", "``", '"', "tab\there",
    "C:\\Program Files\\x.exe", "multi\nline ; text `n literal",
]


def _run_common_probe(d: Path, body: str, *args: str) -> None:
    """Run a throwaway script that #Includes the SANDBOX copy of _Common.ahk
    (its uncaught-error logger then writes beside it, never into the user's
    errors.log)."""
    script = d / "probe.ahk"
    script.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                      f'#Include "{d / "lib" / "_Common.ahk"}"\n' + body + "\nExitApp(0)\n",
                      encoding="utf-8")
    r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script), *args],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr


# One table for both implementations of the fill label rule (the AHK suite
# tests\engine-fill-selftest.ahk checks the same rows against the engine).
FILL_LABELS = ["Amount", "Amount#2", "Amount #2", "Line ##4", "Line ###4", "Box #A",
               "A##B", "  Name  ", "#3", "Amount#0", "Tax # 12", "x#1234567", "##", "a#b#3",
               # the relative form (WfFillAfterLabel / _fill_after_label)
               'after "Insurance"', 'AFTER"Insurance"', '  after  " Insurance "  ',
               'after "Deductions" > "Insurance"', 'after "Deductions">"Insurance" #2',
               'after "Line #4 > x"#3', 'after "a"#0', 'after "a"#1234567', 'after Insurance',
               'after "Insurance', 'after ""', 'after "  "', 'after "a" >', 'after "a" > ',
               'after "a" "b"', 'after "a" > b', 'after "say "hi""', 'after "a"#x', 'after "a"##2',
               'afterwards "x"', 'After', 'after "a" > "" > "b"',
               # whitespace / line-end parity (review 2026-10-12): a vertical
               # tab is not whitespace to PCRE, and #N must END the label
               'after\v"a"', 'after "a"\v', 'after "a"#2\r\n', 'after "a"#2\r',
               'after "a"#2\n', 'after\r\n"a"']


def test_fill_label_matches_the_engine():
    """fill_label is a second implementation of lib\\Workflow.ahk WfFillLabel
    (the writer's guard refuses what the engine would refuse at run time).
    Run the REAL AHK function on the same labels and compare field by field."""
    sep = "\x1e"
    with tempfile.TemporaryDirectory() as d:
        src, out, script = Path(d) / "in.txt", Path(d) / "out.txt", Path(d) / "probe.ahk"
        src.write_bytes(sep.join(FILL_LABELS).encode("utf-8"))   # bytes: no LF -> CRLF
        script.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n#NoTrayIcon\n"
            f'#Include "{REAL_ROOT / "lib" / "Workflow.ahk"}"\n'
            "o := ''\n"
            f'for s in StrSplit(FileRead(A_Args[1], "UTF-8"), Chr({ord(sep)})) {{\n'
            "    L := WfFillLabel(s)\n"
            "    a := ''\n"
            "    for x in L.anchors\n"
            "        a .= (A_Index > 1 ? Chr(31) : '') x\n"
            # A name may hold a CR / LF / VT (an error keeps the input): spelled out.
            "    nm := StrReplace(StrReplace(StrReplace(L.name, '`r', '<CR>'), '`n', '<LF>'), "
            "Chr(11), '<VT>')\n"
            "    o .= nm '|' L.occ '|' (L.explicit ? 1 : 0) '|' (L.err != '' ? 1 : 0) '|' a '`n'\n"
            "}\n"
            'FileAppend(o, A_Args[2], "UTF-8")\nExitApp(0)\n', encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script), str(src), str(out)],
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        got = out.read_text(encoding="utf-8-sig").split("\n")[:len(FILL_LABELS)]
    for raw, line in zip(FILL_LABELS, got):
        py = vk.fill_label(raw)
        nm = py["name"].replace("\r", "<CR>").replace("\n", "<LF>").replace("\v", "<VT>")
        want = (f"{nm}|{py['occ']}|{1 if py['explicit'] else 0}|{1 if py['err'] else 0}|"
                + "\x1f".join(py["anchors"]))
        assert line == want, (raw, line, want)


def _engine_ask_labels(steps) -> list[str]:
    """The REAL engine's WfAskLabels on `steps`, through the real WorkflowLoad."""
    with tempfile.TemporaryDirectory() as d:
        sf, out, script = Path(d) / "x.steps.txt", Path(d) / "out.txt", Path(d) / "probe.ahk"
        vk._write_new(sf, vk.steps_to_text("Probe", steps))
        script.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n#NoTrayIcon\n"
            f'#Include "{REAL_ROOT / "lib" / "Workflow.ahk"}"\n'
            "o := ''\n"
            "for l in WfAskLabels(WorkflowLoad(A_Args[1]))\n"
            "    o .= l '`n'\n"
            'FileAppend(o, A_Args[2], "UTF-8")\nExitApp(0)\n', encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script), str(sf), str(out)],
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        return out.read_text(encoding="utf-8-sig").split("\n")[:-1]


def test_input_labels_match_the_engine():
    """A {{Name}} that nothing defines is an INPUT of the workflow wherever a
    value goes (2026-11-10; until then only a fill VALUE's names counted) —
    except in a keys step, a capture's command line and a rename/move step's
    FILE, and {{file_name}} inside a renamefile's new name. _input_labels
    decides what a batch must answer and read_workflow reports as `inputs`;
    the engine's WfAskLabels decides what a run asks and the loop reads —
    run both on the same workflows, through the real WorkflowLoad, and
    compare. The original fill-only fixture stays as the first case."""
    fill_case = [("ask", "Client", "", ""), ("set", "Later", "x", ""),
                 ("collect", "Seen", "", ""),
                 ("fill", "w", "{{Label Only}}", "{{Client}} {{Box 1}} {{Later}} {{date}} {{box 1}}"),
                 ("fill", "w", "Other", "{{ Box 2 }}|{{Seen}}"), ("text", "{{Typo}}", "", ""),
                 ("ask", "", "", ""), ("fill", "w", "Z", "{{selected_file}}{{Input}}")]
    mixed = [("text", "{{Typed}} and {{date:MM-DD-YYYY}} and {{DATE:nonsense}}", "", ""),
             ("keys", "{{KeysOnly}}{Enter}", "", ""),                       # excepted
             ("capture", "Out", "echo {{CmdOnly}} {{.State}}", "{{Secs}}"),  # b excepted, c not substituted
             ("waitfile", "Download", r"{{downloads}}\{{Inbox}}\*.pdf", ""),
             ("renamefile", "{{Downlaod}}", "{{file_name}} {{Client Name}} {{Download}}", ""),
             ("movefile", "{{Download}}", r"C:\Clients\{{Client Name}}\{{Tax Year}}", "create"),
             ("ask", "Tax Year", "", ""),                                   # asks come first
             ("set", "Composite", "{{Typed}} {{From Set}}", ""),
             ("click", "{{Win}}", "{{Button}}", ""), ("waitfor", "w", "{{Wait Text}}", "textvisible"),
             ("run", "{{Program}} {{selected_files}}", "", ""),
             ("module", "{{NotAValue}}", "", ""),                            # never substituted
             ("if", "{{IfWin}}", "", "winexists"), ("endif", "", "", ""),
             ("fill", "w", "{{documents}} {{file_name}}", "{{Out}} {{typed}}"),  # file_name is plain here
             ("renamefile", "{{selected_file}}", "{{ FILE_NAME }}-{{desktop}}", "")]
    braces = [("set", "Open", "{{", ""), ("text", "{{Open}}x}}", "", ""),  # the literal-braces recipe
              ("text", "{{ }} and {{\t}}", "", "")]                   # "{{ }}" names nothing
    # Case folding as the engine does it: a caseless Map and `=` fold A-Z
    # only, StrLower is Windows' (the Kelvin sign stays itself, so
    # "DES\u212aTOP" is NOT the built-in desktop; Python's lower would say it is).
    folding = [("ask", "\u00c9bc", "", ""), ("ask", "\u00e9bc", "", ""), ("text", "{{\u00c9BC}}", "", ""),
               ("text", "{{DES\u212aTOP}} {{Stra\u00dfe}} {{STRASSE}} {{T\u0130ME}} {{t\u0131me}}", "", ""),
               ("renamefile", "{{selected_file}}", "{{FILE_N\u212aME}} {{\u212a}} {{k}}", "")]
    # A hand-edited type in another case: WfAskLabels' `!=` folds A-Z (an
    # "ASK" line is an ask, a password among them), WfVarNames' switch does
    # not (so it defines nothing there).
    cased = [("ASK", "Password", "Zebrasecret", ""), ("Ask", "PIN", "", ""), ("aSK", "", "", ""),
             ("text", "{{Password}} {{Other}}", "", ""), ("COLLECT", "Seen", "", ""),
             ("text", "{{Seen}}", "", "")]
    want = {0: ["Client", "Input", "Label Only", "Box 1", "Box 2", "Typo"],
            1: ["Tax Year", "Typed", "Inbox", "Client Name", "From Set", "Win", "Button",
                "Wait Text", "Program", "IfWin", "file_name"],
            2: [],
            3: ["\u00c9bc", "\u00e9bc", "DES\u212aTOP", "Stra\u00dfe", "STRASSE", "T\u0130ME",
                "t\u0131me", "FILE_N\u212aME", "\u212a", "k"],
            4: ["Password", "PIN", "Input", "Other", "Seen"]}
    for n, steps in enumerate((fill_case, mixed, braces, folding, cased)):
        py = vk._input_labels([{"type": t, "a": a, "b": b, "c": c} for t, a, b, c in steps])
        assert py == want[n], (n, py)
        ahk = _engine_ask_labels(steps)
        assert ahk == py, (n, ahk, py)
    # read_workflow carries the same list as `inputs`.
    with _sandbox():
        sf = vk._steps_file("InputsProbeZz")
        vk._write_new(sf, vk.steps_to_text("Inputs Probe Zz", mixed))
        assert vk.read_workflow("Inputs Probe Zz")["inputs"] == want[1]


def _wf_probe(body: str, recs: list, prelude: str = "") -> list[list[str]]:
    """Run `body` against the REAL lib\\Workflow.ahk (loaded alone, as the
    engine allows) over `recs` — a list of string lists, handed over as
    `recs` (an Array of Arrays) through a file, so any character survives.
    The body calls cfEmit(fields*) once per answer; returns the answers as
    string lists. Records are split by Chr(30), fields by Chr(31)."""
    with tempfile.TemporaryDirectory() as d:
        src, out, script = Path(d) / "in.txt", Path(d) / "out.txt", Path(d) / "probe.ahk"
        src.write_bytes("\x1e".join("\x1f".join(r) for r in recs).encode("utf-8"))
        script.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n#NoTrayIcon\n"
            f'#Include "{REAL_ROOT / "lib" / "Workflow.ahk"}"\n'
            # An uncaught error would be a DIALOG (a hang until the timeout):
            # write it where the test can read it and end at once instead.
            "cfErr(e, mode) {\n"
            "    FileAppend(e.Message ' (line ' e.Line ')', A_Args[2] '.err', 'UTF-8')\n"
            "    ExitApp(9)\n}\nOnError(cfErr)\n"
            "global cfOut := ''\n"
            "cfEmit(fields*) {\n    global cfOut\n    s := ''\n"
            "    for f in fields\n        s .= (A_Index > 1 ? Chr(31) : '') f\n"
            "    cfOut .= s Chr(30)\n}\n"
            # StrSplit("") is an EMPTY array: an all-empty record stays one field.
            "recs := []\n"
            'for r in StrSplit(FileRead(A_Args[1], "UTF-8"), Chr(30)) {\n'
            "    f := StrSplit(r, Chr(31))\n"
            "    recs.Push(f.Length ? f : [''])\n}\n"
            "if !recs.Length\n    recs.Push([''])\n"
            + prelude + body +
            '\nFileAppend(cfOut, A_Args[2], "UTF-8")\nExitApp(0)\n', encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script), str(src), str(out)],
                           capture_output=True, text=True, timeout=60)
        err = Path(str(out) + ".err")
        assert r.returncode == 0, (r.stdout + r.stderr
                                   + (err.read_text(encoding="utf-8-sig") if err.exists() else ""))
        got = out.read_text(encoding="utf-8-sig").split("\x1e")[:-1]
    return [g.split("\x1f") for g in got]


def test_selection_usage_matches_the_engine():
    """_selection_usage decides which MCP runs are refused for acting on the
    File Explorer selection; the engine's WfSelectionUsage decides what a
    run takes. Same workflows through both, through the real engine: every
    substituted field counts, a name a step defines doesn't, case folds the
    engine's way (StrLower, then A-Z only — so "\u017f" and "\u0130" never
    fold into selected_file)."""
    cases = [
        [("run", "{{selected_file}}", "", "")],
        [("text", "{{ SELECTED_FILES }}", "", "")],
        [("set", "selected_file", "x", ""), ("text", "{{selected_file}}", "", "")],
        [("ask", "Selected_Files", "", ""), ("text", "{{selected_files}} {{selected_file}}", "", "")],
        [("capture", "selected_file", "echo", ""), ("renamefile", "{{selected_file}}", "n", "")],
        [("keys", "{{selected_file}}", "", "")],
        [("module", "{{selected_file}}", "", "")],
        [("capture", "Out", "type {{selected_files}}", "{{selected_file}}")],
        [("fill", "w", "Label", "{{Selected_File}}")],
        [("waitfile", "Download", "{{selected_file}}", "")],
        [("movefile", "{{Download}}", r"C:\x\{{selected_files}}", "")],
        [("click", "{{selected_file}}", "{{selected_files}}", "")],
        [("text", "{{\u017felected_file}} {{SELECTED_F\u0130LE}} {{selected_fi\u212ae}}", "", "")],
        [("text", "{{selected_file }x}}", "", "")],
        [("text", "plain", "", "")],
    ]
    recs = [[f for st in c for f in st] for c in cases]
    got = _wf_probe(
        "for r in recs {\n"
        "    steps := [], i := 1\n"
        "    while (i + 3 <= r.Length)\n"
        "        steps.Push([r[i], r[i + 1], r[i + 2], r[i + 3]]), i += 4\n"
        "    u := WfSelectionUsage(steps)\n"
        "    cfEmit(u.single ? 1 : 0, u.plural ? 1 : 0)\n"
        "}\n", recs)
    assert len(got) == len(cases), got
    for c, g in zip(cases, got):
        py = vk._selection_usage([{"type": t, "a": a, "b": b, "c": cc} for t, a, b, cc in c])
        assert g == [str(int(py[0])), str(int(py[1]))], (c, g, py)
    # the rules themselves
    one = lambda c: vk._selection_usage([{"type": t, "a": a, "b": b, "c": cc}  # noqa: E731
                                         for t, a, b, cc in c])
    assert one(cases[0]) == (True, False) and one(cases[1]) == (False, True)
    assert one(cases[2]) == (False, False) and one(cases[6]) == (False, False)
    assert one(cases[12]) == (False, False)


def test_subst_fields_match_the_engine():
    """Which of a / b / c the engine resolves {{Name}} in, for EVERY step
    type: the engine's real WfSubstStep is run on [t, {{A}}, {{B}}, {{C}}]
    and what changed is compared with _SUBST_FIELDS — and the engine's own
    table (WfSubstFieldIdx) and the input exceptions (WfInputExcepted) with
    _INPUT_EXCEPT. A type the engine substitutes in but the writer doesn't
    know (or the other way round) would make an input unreachable."""
    got = _wf_probe(
        "vars := Map('A', '1', 'B', '2', 'C', '3')\n"
        "for r in recs {\n"
        "    t := r[1], out := WfSubstStep([t, '{{A}}', '{{B}}', '{{C}}'], vars)\n"
        "    ch := (out[2] == '1' ? 'a' : '') (out[3] == '2' ? 'b' : '') (out[4] == '3' ? 'c' : '')\n"
        "    idx := ''\n"
        "    for i in WfSubstFieldIdx(t)\n"
        "        idx .= SubStr('abc', i - 1, 1)\n"
        "    ex := ''\n"
        "    for i in [2, 3, 4]\n"
        "        ex .= WfInputExcepted(t, i) ? SubStr('abc', i - 1, 1) : ''\n"
        "    cfEmit(t, ch, idx, ex)\n"
        "}\n", [[t] for t in vk.STEP_TYPES])
    assert len(got) == len(vk.STEP_TYPES), got
    for t, changed, idx, ex in got:
        want = "".join(vk._SUBST_FIELDS.get(t, ()))
        assert changed == want, f"{t}: the engine substitutes '{changed}', _SUBST_FIELDS '{want}'"
        assert idx == want, f"{t}: WfSubstFieldIdx '{idx}' vs _SUBST_FIELDS '{want}'"
        want_ex = "".join(f for f in "abc" if f in vk._INPUT_EXCEPT.get(t, ()))
        assert ex == want_ex, f"{t}: WfInputExcepted '{ex}' vs _INPUT_EXCEPT '{want_ex}'"
    # the rules themselves, so a shared mistake can't pass as agreement
    assert vk._SUBST_FIELDS["waitfile"] == ("b",) and vk._SUBST_FIELDS["movefile"] == ("a", "b")
    assert "module" not in vk._SUBST_FIELDS
    assert [t for t, f in vk._SUBST_FIELDS.items() if "c" in f] == ["fill"], \
        "fill's value is the one substituted paramC"


def test_defining_types_match_the_engine():
    """The step types whose paramA DEFINES a name (WfVarNames vs
    _DEFINING_TYPES / _defined_names), with the blank-label fallbacks:
    every type is given a name in paramA and the engine says which count."""
    steps = [[t, f"N {t}", "x", ""] for t in vk.STEP_TYPES] + \
        [["ask", "  ", "", ""], ["collect", "", "", ""], ["set", " n SET ", "", ""],
         ["waitfile", "Download", "", ""], ["capture", "download", "x", ""]]
    got = _wf_probe(
        "steps := []\nfor r in recs\n    steps.Push(r)\n"
        "for nm in WfVarNames(steps)\n    cfEmit(nm)\n", steps)
    ahk = [g[0] for g in got]
    py = vk._defined_names([{"type": t, "a": a, "b": b, "c": c} for t, a, b, c in steps])
    assert ahk == py, (ahk, py)
    assert {t for t in vk.STEP_TYPES if f"N {t}" in ahk} == set(vk._DEFINING_TYPES), ahk
    assert "Input" in py and "Collected" in py and py.count("Download") == 1, py


# Names WfIsBuiltinName is asked about: the list, case, the date: prefix,
# near misses, and file_name (a built-in only inside a rename's new name).
_BUILTIN_PROBES = ["clipboard", "DATE", "time", "datetime", "selected_file", "Selected_Files",
                   "downloads", "Documents", "DESKTOP", "date:", "date:MM-DD-YYYY", "DATE:junk",
                   "date :x", "dates", "file_name", "download", "desktop ", " date", "clip",
                   "datetime2", "date:\t", "Ｄate",
                   # case folding the engine's way (StrLower = Windows'): the
                   # Kelvin sign is NOT a K there, dotless/dotted i and sharp
                   # s fold into nothing ASCII, accented capitals stay accented
                   "DES\u212aTOP", "desktop\u212a", "T\u0130ME", "t\u0131me", "D\u00c1TE", "D\u00c4te",
                   "Stra\u00dfe", "\u212alipboard", "D\u0130te:x", "DATE:\u212a", "\u00c9"]


def test_builtin_names_match_the_engine():
    """THE list of built-in value names (WfBuiltinNames / WfIsBuiltinName)
    vs _BUILTIN_VALUE_NAMES / _is_builtin_value_name: a name on one side
    only would be an input on the other."""
    got = _wf_probe(
        "for nm in WfBuiltinNames()\n    cfEmit('list', nm)\n"
        "for r in recs\n    cfEmit('is', WfIsBuiltinName(r[1]) ? 1 : 0)\n",
        [[n] for n in _BUILTIN_PROBES])
    names = [g[1] for g in got if g[0] == "list"]
    assert sorted(names) == sorted(vk._BUILTIN_VALUE_NAMES), (names, vk._BUILTIN_VALUE_NAMES)
    flags = [g[1] for g in got if g[0] == "is"]
    for n, f in zip(_BUILTIN_PROBES, flags):
        assert (f == "1") == vk._is_builtin_value_name(n), (n, f)
    assert not vk._is_builtin_value_name("file_name") and vk._is_builtin_value_name("date:x")


# WfFileStepProblem's corpus — the engine suite's own (tests\engine-files-
# selftest.ahk, section 1, stepProbs) plus adversarial additions. Every row is
# run through both implementations and the MESSAGES compared character for
# character; the engine's expected texts are pinned for a few rows below.
_FILE_STEP_CASES = [
    ("waitfile", "", "", ""), ("waitfile", "  ", "*.pdf", ""), ("waitfile", "{{Download}}", "", ""),
    ("waitfile", "Down}load", "", ""), ("waitfile", "Down|load", "", ""),
    ("waitfile", "Download", r"{{Inbox}}\{{date:DDD}}", ""),
    ("waitfile", "Download", r"C:\Scans\{{ DATE:yyyy-mmmmm }}\*.pdf", ""),
    ("waitfile", "Download", r"Scans\x", ""), ("waitfile", "Download", r"C:x\*.pdf", ""),
    ("waitfile", "Download", r"C:\Scans\..\*.pdf", ""), ("waitfile", "Download", r"C:\Sc:ans\*.pdf", ""),
    ("waitfile", "Download", r"C:\a/b\*.pdf", ""), ("waitfile", "Download", r"C:\Scans\CON\*.pdf", ""),
    ("waitfile", "Download", "*.pdf", "3601"), ("waitfile", "Download", "*.pdf", "1e3"),
    ("waitfile", "Download", r"{{Inbox}}\..\*.pdf", ""), ("waitfile", "Download", "", "120"),
    ("waitfile", "Download", r"C:\Scans\{{date:YYYY}}", ""), ("waitfile", " Scan ", r"\\srv\share\*.pdf", " 5"),
    ("waitfile", "Download", "statement.pdf", ""), ("waitfile", "Download", r"C:\Scans\ Smith.\*.pdf", ""),
    ("renamefile", "", "x", ""), ("renamefile", "{{ Selected_Files }}", "x", ""),
    ("renamefile", "{{Download}}", " ", ""), ("renamefile", "{{Download}}", "{{Client}} {{TIME}}", ""),
    ("renamefile", "{{Download}}", "{{ datetime }}", ""), ("renamefile", "{{Download}}", "{{date:MMMMM}} x", ""),
    ("renamefile", "{{Download}}", "{{date:MM/DD/YYYY}} x", ""),
    ("renamefile", "{{Download}}", "{{Client}}: W-2", ""), ("renamefile", "{{Download}}", "a{{x}}?", ""),
    ("renamefile", "{{Download}}", "x", "create"), ("renamefile", "{{Download}}", "{{Client}} {{Form}}", ""),
    ("renamefile", "{{Download}}", "{{date:MM-DD-YYYY}} {{Client}} W-2", ""),
    ("renamefile", "{{selected_file}}", "{{file_name}} - signed", ""),
    ("renamefile", r"C:\x\a.pdf", "2025.11.10 Smith", ""),
    ("movefile", " ", r"C:\x", ""), ("movefile", "{{selected_files}}", r"C:\x", ""),
    ("movefile", "{{Download}}", "", ""), ("movefile", "{{Download}}", r"C:\Clients\{{date:YYY}}", ""),
    ("movefile", "{{Download}}", r"Clients\Smith", ""), ("movefile", "{{Download}}", r"\Clients", ""),
    ("movefile", "{{Download}}", r"C:\Clients\..", ""), ("movefile", "{{Download}}", r"C:\Clients\N/A", ""),
    ("movefile", "{{Download}}", r"C:\Clients\a\\b", ""), ("movefile", "{{Download}}", r"C:\Clients\Smith *", ""),
    ("movefile", "{{Download}}", r"C:\Clients\Smith", "yes"),
    ("movefile", "{{Download}}", r"C:\Clients\Smith", " create"),
    ("movefile", "{{Download}}", '"C:\\Clients\\Smith\\"', "create"),
    ("movefile", "{{Download}}", r"C:\Clients\Smith", "CREATE"),
    ("movefile", "{{Download}}", r"C:\Clients\{{Client}}", "create"), ("movefile", "{{Download}}", "C:\\", ""),
    ("movefile", "{{Download}}", r"C:\Clients\ Smith.", " "),
    ("movefile", "{{Download}}", r"{{documents}}\{{Client}}", ""),
    ("text", "", "", ""), ("capture", "", "", ""),
    # adversarial additions (2026-11-10, the MCP side)
    ("waitfile", "\tDownload\t", "", ""), ("waitfile", "Down\u00a0load", "", ""),
    ("waitfile", "Download", "", "\t7\t"), ("waitfile", "Download", "", ".5"),
    ("waitfile", "Download", "", "0"), ("waitfile", "Download", "", "-5"),
    ("waitfile", "Download", "", "3600.0"), ("waitfile", "Download", "", "\u0665"),
    ("waitfile", "Download", "", "5\n"), ("waitfile", "Download", "", "1,5"),
    ("waitfile", "Download", "{{date:dd/mm}}\\x", ""), ("waitfile", "Download", "C:\\", ""),
    ("waitfile", "Download", r"\\srv\share", ""), ("waitfile", "Download", r"\\?\C:\x\*.pdf", ""),
    ("waitfile", "Download", r'"C:\Scans\st?.pdf"', ""), ("waitfile", "Download", "C:\\a\\b\tc\\*.pdf", ""),
    ("waitfile", "Download", r"C:\a\ . \*.pdf", ""), ("waitfile", "Download", "{{ date: MM-DD }}", ""),
    ("waitfile", "Download", "{{date:MM-DD}}{{date:Q}}", ""), ("waitfile", "Download", "{{date:}}", ""),
    ("waitfile", "Down{load", "x|y", "z"), ("waitfile", "Download", r"C:\Scans\{{x\*.pdf", ""),
    ("renamefile", "{{\tSELECTED_FILES\t}}", "x", ""), ("renamefile", "{{selected_filesX}}", "x", ""),
    ("renamefile", "{{Download}}", "{{date:M.D}} {{date:YYYY}}", ""),
    ("renamefile", "{{Download}}", "{{date:MM\tDD}}", ""), ("renamefile", "{{Download}}", "{{date:MM|DD}}", ""),
    ("renamefile", "{{Download}}", "{{ Date:mm-dd-yyyy }} x", ""), ("renamefile", "{{Download}}", "{{times}} x", ""),
    ("renamefile", "{{Download}}", "{{date:DDD}} {{time}}", ""), ("renamefile", "{{Download}}", "a{{b}c}}d", ""),
    ("renamefile", "{{Download}}", "a\x01b", ""), ("renamefile", "{{Download}}", "<{{x}}>", ""),
    ("renamefile", "{{Download}}", "x", " \t "), ("renamefile", "{{Download}}", "{{x}}", "x"),
    ("renamefile", "{{Download}}", "con", ""), ("renamefile", "{{Download}}", "a.", ""),
    ("movefile", "{{Download}}", r"\\srv\share", ""), ("movefile", "{{Download}}", r"\\srv", ""),
    ("movefile", "{{Download}}", r"\\.\C:\x", ""), ("movefile", "{{Download}}", r"C:\a\.. .", ""),
    ("movefile", "{{Download}}", "C:\\a\\x\u00a0", ""), ("movefile", "{{Download}}", r"C:\Clients\Smith", "Create"),
    ("movefile", "{{Download}}", r"C:\Clients\Smith", "create "), ("movefile", "{{Download}}", r"C:\Clients\Smith", "creat"),
    ("movefile", "{{Download}}", r"C:\x", "create\n"), ("movefile", "{{Download}}", r"C:\x", "\tcreate"),
    ("movefile", "{{Download}}", r"  C:\x\nul.txt\  ", ""), ("movefile", "{{Download}}", r"C:\x\{{date:Q}}", ""),
    ("movefile", "{{Download}}", r"C:/x", ""), ("movefile", "{{Download}}", "C:\\x\\a\x7fb", ""),
    ("WAITFILE", "", "", ""), ("renamefile", "{{Download}}", "{{date:MM/DD}}", "x"),
    # 2026-11-10 review: the name, braces, folders with values, the file
    ("waitfile", "Down\tload", "", ""), ("waitfile", "Down\nload", "", ""),
    ("waitfile", "Date", "", ""), ("waitfile", "file_name", "", ""),
    ("waitfile", "SELECTED_FILE", "", ""), ("waitfile", "date:x", "", ""),
    ("waitfile", "DES\u212aTOP", "", ""), ("waitfile", "T\u0130ME", "", ""), ("waitfile", "FILE_N\u212aME", "", ""),
    ("waitfile", "Download", "C:\\Scans\\{{x}", ""), ("waitfile", "Download", "{{x}}}}", ""),
    ("waitfile", "Download", "{{x}}{{", ""),
    ("waitfile", "Download", r"Clients\{{Client}}\*.pdf", ""),
    ("waitfile", "Download", r"{{Inbox}}\*.pdf", ""),
    ("waitfile", "Download", r"C:\Scans\{{Client}}*\*.pdf", ""),
    ("waitfile", "Download", r"C:\Scans\{{Client}}\..\*.pdf", ""),
    ("waitfile", "Download", r"C:\Scans\\{{Client}}\*.pdf", ""),
    ("waitfile", "Download", r"C:/Scans\{{Client}}\*.pdf", ""),
    ("waitfile", "Download", r"\\srv\share\{{Client}}\*.pdf", ""),
    ("waitfile", "Download", r"{{downloads}}\CON\*.pdf", ""),
    ("waitfile", "Download", "a/b.pdf", ""), ("waitfile", "Download", "C:x.pdf", ""),
    ("waitfile", "Download", 'st"x.pdf', ""), ("waitfile", "Download", "a<b", ""),
    ("waitfile", "Download", "{{Client}}|x", ""), ("waitfile", "Download", "a\x01b", ""),
    ("waitfile", "Download", "{{a/b}}.pdf", ""), ("waitfile", "Download", "{{Client}} *.pdf", ""),
    ("renamefile", "Download", "x", ""), ("renamefile", "{{Download}", "x", ""),
    ("renamefile", "Download}}", "x", ""), ("renamefile", r"C:\x\..", "x", ""),
    ("renamefile", "C:\\x\\a.pdf\\", "x", ""), ("renamefile", r'"C:\x\a.pdf"', "x", ""),
    ("renamefile", r"x\a.pdf", "x", ""), ("renamefile", r"C:\x\a?.pdf", "x", ""),
    ("renamefile", "{{Download}}", "{{x}", ""), ("renamefile", "{{Download}}", "a}}b", ""),
    ("renamefile", "{{Download}}", "{{x}}{{", ""),
    ("movefile", "{{Download}}", r"C:\Clients\{{Client}", ""),
    ("movefile", "{{Download}}", r"Clients\{{Client}}", ""),
    ("movefile", "{{Download}}", r"C:\Clients\{{Client}}*", ""),
    ("movefile", "{{Download}}", r"C:\Clients\{{Client}}\..", ""),
    ("movefile", "{{Download}}", r"C:\Clients\\{{Client}}", ""),
    ("movefile", "{{Download}}", r"{{documents}}\a/b", ""),
    ("movefile", "{{Download}}", r"{{documents}}\a\NUL", ""),
    ("movefile", "{{Download}}", r"{{documents}}\ . ", ""),
    ("movefile", "{{Download}}", r"\\srv\share\{{Client}}", ""),
    ("movefile", "{{Download}}", r"{{Client}}", ""), ("movefile", "{{Download}}", "{{Client}}\\", ""),
    ("movefile", r"C:\x\a.pdf", r"C:\y", ""), ("movefile", "x.pdf", r"C:\y", ""),
    ("movefile", "{{Download}}", "{{Client}}\\x\u0001", ""),
    # A rename's new name that no run could ever give a file (an empty {{ }},
    # a name Windows reserves, too long), next to names just inside each rule;
    # an empty {{ }} in every other field that holds values; and rows that
    # break two rules at once, so the ORDER of the checks is compared too.
    ("renamefile", "{{Download}}", "x {{ }} y", ""), ("renamefile", "{{Download}}", "{{  }}", ""),
    ("renamefile", "{{Download}}", "{{\t}}", ""), ("renamefile", "{{Download}}", "a {{\n}} b", ""),
    ("renamefile", "{{ }}", "x", ""), ("movefile", "{{\t}}", r"C:\x", ""),
    ("movefile", "{{Download}}", r"C:\Clients\{{ }}", ""), ("movefile", "{{Download}}", "{{ }}", ""),
    ("waitfile", "Download", r"C:\Scans\{{ }}*.pdf", ""), ("waitfile", "Download", "{{ }}", ""),
    ("waitfile", "Download", "{{ }}{{", ""), ("waitfile", "Download", r"{{date:Q}}\{{ }}", ""),
    ("renamefile", "{{ }}", "{{ }}", ""), ("renamefile", "{{selected_files}} {{ }}", "x", ""),
    ("renamefile", "{{ }} {{x}", "x", ""), ("movefile", "{{Download}}", r"C:\x\{{ }}\{{y", ""),
    ("renamefile", "{{Download}}", "{{ }} {{x}", ""), ("renamefile", "{{Download}}", "a:{{ }}", ""),
    ("renamefile", "{{Download}}", "{{date:Q}} {{ }}", ""),
    ("renamefile", "{{Download}}", "{{ Selected_File }}", ""),
    ("renamefile", "{{Download}}", "{{clipboard}} W-2", ""), ("renamefile", "{{Download}}", "{{downloads}}", ""),
    ("renamefile", "{{Download}}", "{{file_name}}", ""),
    ("renamefile", "{{Download}}", "CON", ""), ("renamefile", "{{Download}}", "lpt1", ""),
    ("renamefile", "{{Download}}", "NUL.txt", ""), ("renamefile", "{{Download}}", "con .pdf", ""),
    ("renamefile", "{{Download}}", "CON.{{Client}}", ""), ("renamefile", "{{Download}}", "  CON", ""),
    ("renamefile", "{{Download}}", "CON ", ""), ("renamefile", "{{Download}}", "com9.{{date}} x", ""),
    ("renamefile", "{{Download}}", "CON{{Client}}", ""), ("renamefile", "{{Download}}", "{{Client}}", ""),
    ("renamefile", "{{Download}}", "Report.", ""), ("renamefile", "{{Download}}", ".pdf", ""),
    ("renamefile", "{{Download}}", "console", ""), ("renamefile", "{{Download}}", "COM0", ""),
    ("renamefile", "{{Download}}", "{{Client}}.CON", ""), ("renamefile", "{{Download}}", "{{ Client }}CON", ""),
    ("renamefile", "{{Download}}", "CON.{{x}", ""), ("renamefile", "{{Download}}", "CON{{ }}", ""),
    ("renamefile", "{{Download}}", "CON?", ""), ("renamefile", "{{Download}}", "CON", "x"),
    ("renamefile", "{{Download}}", "a" * 255, ""), ("renamefile", "{{Download}}", "a" * 256, ""),
    ("renamefile", "{{Download}}", "  " + "a" * 255 + "  ", ""),
    ("renamefile", "{{Download}}", "{{Client}} " + "a" * 255, ""),
    ("renamefile", "{{Download}}", "{{Client}}" + "a" * 128 + "{{Form}}" + "a" * 127, ""),
    ("renamefile", "{{Download}}", "{{Client}}" + "a" * 128 + "{{Form}}" + "a" * 128, ""),
    ("renamefile", "{{Download}}", "a" * 253 + "\U0001F600", ""),
    ("renamefile", "{{Download}}", "a" * 254 + "\U0001F600", ""),
    ("renamefile", "{{Download}}", "CON." + "a" * 260, ""), ("renamefile", "{{Download}}", "a" * 256, "x"),
    ("renamefile", "{{Download}}", "a" * 256 + "{{ }}", ""), ("renamefile", "{{Download}}", "a" * 200, ""),
    # A value never completes a reserved word: each stands in as "_", so
    # "AU{{Client}}" (a run gave AUZebra.pdf) is fine, like "CO{{x}}".
    ("renamefile", "{{Download}}", "AU{{Client}}", ""), ("renamefile", "{{Download}}", "aU{{n}}", ""),
    ("renamefile", "{{Download}}", "Au{{x}}.pdf", ""), ("renamefile", "{{Download}}", "CO{{x}}", ""),
    ("renamefile", "{{Download}}", "LPT{{n}}", ""), ("renamefile", "{{Download}}", "NU{{x}}.txt", ""),
    # An empty {{ }} after a good token, in every field (each token is
    # looked at, not the first only).
    ("renamefile", "{{Download}}", "{{Client}} {{ }}", ""), ("renamefile", "{{Client}} {{ }}", "x", ""),
    ("movefile", "{{Client}}{{ }}", r"C:\x", ""), ("movefile", "{{Download}}", r"C:\{{Client}}\{{ }}", ""),
    ("waitfile", "Download", r"C:\x\{{Client}}{{ }}*.pdf", ""),
    # AutoHotkey's Trim and \s: spaces and tabs only — an ideographic space
    # stays, so "CON　" isn't reserved and 255 a's plus one is too long.
    ("renamefile", "{{Download}}", "CON\u3000", ""), ("renamefile", "{{Download}}", "a" * 255 + "\u3000", ""),
    ("renamefile", "{{Download}}", " " * 256, ""),
    # A vertical tab is not \s to AutoHotkey; a token holding only control
    # characters (or one inside spaces) names nothing, in every field.
    ("renamefile", "{{Download}}", "{{ \x0b }}", ""), ("renamefile", "{{ \x0b }}", "x", ""),
    ("movefile", "{{Download}}", "C:\\{{ \x0b }}", ""), ("waitfile", "Download", "C:\\x\\{{ \x0b }}*.pdf", ""),
    ("renamefile", "{{Download}}", "{{\x0btime}}", ""), ("renamefile", "{{\x0bselected_files}}", "x", ""),
    ("renamefile", "{{Download}}", "{{\x0bdate:MM/DD}}", ""), ("renamefile", "{{Download}}", "{{\x01}}", ""),
    ("renamefile", "{{Download}}", "x {{\r\n}} y", ""), ("renamefile", "{{Download}}", "{{a\tb}}", ""),
    # Tabs at either end of a new name are trimmed by the rename; inside, a
    # tab is a control character no file name may hold.
    ("renamefile", "{{Download}}", "\t{{Client}}\t", ""), ("renamefile", "{{Download}}", "\tSmith", ""),
    ("renamefile", "{{Download}}", "Sm\tith", ""),
]

# Known differences between the engine and the writer, each pinned as
# (engine answer, writer answer). Empty: the two found on 2026-11-10 (a
# seconds value "5\n" that threw in the engine, and a folder name ".. ."
# the engine normalised in one pass to "..") were fixed in the engine, so
# those rows now have to agree exactly. Add a row only for a difference
# that is deliberate and reported.
_ENGINE_DIVERGES = {}


def test_file_step_problem_matches_the_engine():
    """file_step_problem is the Python half of THE authoring check of a file
    step (lib\\Workflow.ahk WfFileStepProblem — the Studio's OK button and
    Draft With AI call the engine's, create_workflow this one): the same
    message for every row of one corpus, character for character."""
    got = _wf_probe("for r in recs\n    cfEmit(WfFileStepProblem(r[1], r[2], r[3], r[4]))\n",
                    [list(c) for c in _FILE_STEP_CASES])
    assert len(got) == len(_FILE_STEP_CASES), (len(got), len(_FILE_STEP_CASES))
    for case, (ahk,) in zip(_FILE_STEP_CASES, got):
        py = vk.file_step_problem(*case)
        if case in _ENGINE_DIVERGES:
            assert (ahk, py) == _ENGINE_DIVERGES[case], (case, ahk, py)
            continue
        assert py == ahk, f"{case!r}:\n  engine: {ahk!r}\n  python: {py!r}"
    # Pinned texts, so a shared mistake can't pass as agreement.
    p = vk.file_step_problem
    assert p("renamefile", "{{Download}}", "{{Client}}: W-2") == \
        'The new name isn\'t a valid file name — it contains ":".'
    assert p("movefile", "{{Download}}", r"C:\Clients\N/A") == \
        'The folder to move it to isn\'t a valid folder — it contains "/".'
    assert p("waitfile", "Download", "*.pdf", "3601") == vk.WAITFILE_SECS_ERR
    assert p("movefile", "{{Download}}", r"C:\Clients\Smith", " create").endswith('not " create".')
    assert p("renamefile", "{{Download}}", "{{date:MM/DD/YYYY}} x").startswith(
        '"{{date:MM/DD/YYYY}}" would put "/" in the file name')
    empty = " has an empty {{ }} — put a name between the braces, or take them out."
    assert p("renamefile", "{{Download}}", "x {{ }} y") == "The new name" + empty
    assert p("waitfile", "Download", r"C:\Scans\{{ }}*.pdf") == "The folder or pattern to watch" + empty
    assert p("renamefile", "{{\t}}", "x") == "The file to rename" + empty
    assert p("movefile", "{{ }}", r"C:\x") == "The file to move" + empty
    assert p("movefile", "{{Download}}", r"C:\Clients\{{ }}") == "The folder to move it to" + empty
    assert p("renamefile", "{{Download}}", "{{Client}} {{ }}") == "The new name" + empty
    assert p("renamefile", "{{Download}}", "a {{\n}} b") == "The new name" + empty
    assert p("renamefile", "{{ \x0b }}", "x") == "The file to rename" + empty
    for bad in ("CON", "lpt1", "NUL.txt", "con .pdf", "CON.{{Client}}", "  CON"):
        assert p("renamefile", "{{Download}}", bad) == \
            "The new name isn't a valid file name — Windows reserves that name.", bad
    for fine in ("CON{{Client}}", "{{Client}}", "Report.", ".pdf", "console", "{{ Selected_File }}",
                 "{{clipboard}} W-2", "a" * 253 + "\U0001F600", "  " + "a" * 255 + "  ",
                 "AU{{Client}}", "Au{{x}}.pdf", "CON\u3000", "\t{{Client}}\t", "{{a\tb}}"):
        assert p("renamefile", "{{Download}}", fine) == "", fine
    too_long = "The new name is too long — Windows allows at most 255 characters in a file name."
    assert p("renamefile", "{{Download}}", "a" * 256) == too_long
    assert p("renamefile", "{{Download}}", "a" * 254 + "\U0001F600") == too_long   # 256 UTF-16 units
    assert p("renamefile", "{{Download}}", "a" * 255 + "\u3000") == too_long
    refused = sum(1 for c in _FILE_STEP_CASES if p(*c))
    assert 60 <= refused < len(_FILE_STEP_CASES), refused


def test_file_step_validators_match_the_engine():
    """The helpers behind the file steps, one corpus each, against the real
    engine: WfFileNameProblem, WfIsFullPath, WfFolderProblem (+ the
    normalised folder), WfSourcePathProblem, WfWaitfileSecs, WfDateFormat's
    verdict, WfWhereParts and WfPathRootLen."""
    names = ["CON", "con.pdf", "COM1.txt", "COM0", "LPT9", "CON .txt", "CONSOLE.pdf", "a.", "a ",
             " a", "a/b", "a:b?", 'a"b', "a|b", "a\tb", "", "2025.11.10 Smith.pdf", ".x", "nul",
             "Smith (2).pdf", "a\x7fb", "\u00e9t\u00e9.pdf"]
    paths = ["C:\\x", "C:\\", r"\\srv\share\x", r"\\srv\share", "\\\\srv\\share\\", "C:x", "\\x",
             "x\\y", "C:\\a\\..\\b", "C:\\a/b", "C:/x", "C:\\x\\", "C:\\a\\\\b", r"\\?\C:\x",
             r"\\.\C:\x", r"\\srv", "", "C:\\Clients\\.hidden", "C:\\a b\\ c", "C:\\*.pdf",
             "C:\\a\\b?", r"\\srv\share\..", "C:\\a\\...\\b", "c:\\Clients\\Smith", "C:\\a\\b.pdf:s",
             "C:\\a\\ b.pdf", "C:\\a\\<b>.pdf", "C:\\a\\ \\b", "C:\\Clients\\ Smith . \\2025\\",
             r"\\srv\share\ A \b.", "C:\\a\\nul", "C:\\a\\COM1.x", "C:\\a\\CON. ", "C:\\a\\.. .",
             "C:\\a\\b\tc", "Clients\\Smith", "\\\\srv\\share\\\\x", "C:\\x\n", "C:\\..\n",
             "C:\\a\\..\n\\b", "C:\\a\\.\r", "C:\\a\\..\r\\b", "C:\\a\\. . .", "C:\\a\\ . \\b",
             "C:\\a\\.. . .\\b", "C:\\a\\. .x"]
    secs = ["", "0", "0.5", ".5", "3600", "3601", "1e3", " 5", "\t5\t", "junk", "-5", "5.", "1,5",
            "\u0665", "5\n", "0.0001", "3600.0000001", "007"]
    dates = ["YYYY-MM-DD", "mm-dd-yyyy", "M/D/YY", "MMMM D, YYYY", "MMM", "", "YYYYMMDD",
             "dd.mm.yyyy", "  YY  ", "Mm-Dd-yYyY", "D", "M", "YYYY_MM", "Client", "YYY", "HH:mm",
             "MM-DD-YYYYx", "Time", "DDD", "MMMMM", "YYYYY", "Y", "ddd", "MMMMMM-DD", "\u00c9",
             "MM\u00e9DD", "\tDD\t", "M M", "1234"]
    wheres = ["", "*.pdf", "statement.pdf", "C:\\Scans", "C:\\Scans\\", "C:\\Scans\\*.pdf",
              "C:\\*.pdf", '  "C:\\Scans\\st?.pdf"  ', "C:\\Scans\\{{Client}}", "Scans\\x",
              r"\\srv\share\*.pdf", '"', '""', "\t*.pdf\t", "C:\\a*\\b"]
    recs = ([["name", x] for x in names] + [["path", x] for x in paths]
            + [["secs", x] for x in secs] + [["date", x] for x in dates]
            + [["where", x] for x in wheres])
    # Each answer in a try: a throw would be an error DIALOG (a hang), and is
    # itself a disagreement worth seeing ("THROW").
    got = _wf_probe(
        "for r in recs {\n"
        "    k := r[1], x := r[2]\n"
        "    try {\n"
        "    if (k = 'name')\n        cfEmit(WfFileNameProblem(x))\n"
        "    else if (k = 'path') {\n"
        "        t := WfFolderProblem(x, &norm)\n"
        "        cfEmit(WfIsFullPath(x) ? 1 : 0, t, norm, WfSourcePathProblem(x), WfPathRootLen(x))\n"
        "    } else if (k = 'secs') {\n"
        "        v := WfWaitfileSecs(x, &e)\n        cfEmit(v + 0, e)\n"
        "    } else if (k = 'date') {\n"
        "        WfDateFormat(x, &ok)\n        cfEmit(ok ? 1 : 0)\n"
        "    } else {\n"
        "        w := WfWhereParts(x)\n        cfEmit(w.folder, w.pattern, w.downloads ? 1 : 0)\n"
        "    }\n"
        "    } catch\n        cfEmit('THROW')\n"
        "}\n", recs)
    assert len(got) == len(recs), (len(got), len(recs))
    for (k, x), g in zip(recs, got):
        if k == "name":
            py = [vk.file_name_problem(x)]
        elif k == "path":
            tail, norm = vk.folder_problem(x)
            py = ["1" if vk.is_full_path(x) else "0", tail, norm, vk.source_path_problem(x),
                  str(vk.path_root_len(x))]
        elif k == "secs":
            v, e = vk.waitfile_secs(x)
            if g != ["THROW"]:
                g = [str(float(g[0])), g[1]]
            py = [str(float(v)), e]
        elif k == "date":
            py = ["1" if vk.date_format_ok(x) else "0"]
        else:
            w = vk.where_parts(x)
            py = [w["folder"], w["pattern"], "1" if w["downloads"] else "0"]
        if (k, x) in _ENGINE_DIVERGES:
            assert (g, py) == _ENGINE_DIVERGES[(k, x)], (k, x, g, py)
            continue
        assert g == py, f"{k} {x!r}: engine {g!r}, python {py!r}"
    # the rules themselves
    assert vk.file_name_problem("con.pdf") == "Windows reserves that name"
    assert not vk.is_full_path("C:x") and vk.is_full_path(r"\\srv\share\x")
    assert vk.folder_problem("C:\\Clients\\ Smith.") == ("", "C:\\Clients\\Smith")
    assert vk.waitfile_secs("1e3")[1] and not vk.date_format_ok("DDD")


def test_known_folder_shorten_matches_the_engine():
    """known_folder_shorten (the writer's twin of WfKnownFolderShorten) on
    the same paths, with the same three folders: Downloads is redirected to
    a throwaway folder on BOTH sides; Documents and Desktop are read as
    names only (never listed). The folders themselves must agree too."""
    with tempfile.TemporaryDirectory() as d:
        dl = str(Path(d) / "Dl Zz")
        got = _wf_probe(
            "cfEmit(WfDocumentsDir(), WfDesktopDir())\n"
            "for r in recs\n    cfEmit(WfKnownFolderShorten(r[1]))\n",
            [[x] for x in ("",)], prelude=f'wfDownloadsOverride := "{dl}"\n')
        docs, desk = got[0]
        assert [vk._known_folder(g) for _k, g, _n in vk._KNOWN_FOLDER_IDS[1:]] == [docs, desk], \
            "the writer resolves Documents/Desktop where the engine does"
        paths = ["", dl, dl + r"\x\y.pdf", dl.upper() + r"\x", dl + "\\", dl + r"2\x",
                 docs + r"\Clients", desk, docs + "x", r"Q:\Elsewhere\x", r"{{downloads}}\x",
                 " " + dl, desk.lower() + r"\A\B"]
        got = _wf_probe("for r in recs\n    cfEmit(WfKnownFolderShorten(r[1]))\n",
                        [[p] for p in paths], prelude=f'wfDownloadsOverride := "{dl}"\n')
        with _patched(KNOWN_FOLDERS_OVERRIDE={"downloads": dl, "documents": docs, "desktop": desk}):
            for p, (ahk,) in zip(paths, got):
                assert vk.known_folder_shorten(p) == ahk, (p, ahk, vk.known_folder_shorten(p))
            assert vk.known_folder_shorten(dl + r"\x") == r"{{downloads}}\x"
            # a known folder inside another: the longest wins on both sides
            with _patched(KNOWN_FOLDERS_OVERRIDE={"downloads": docs + r"\Downloads",
                                                  "documents": docs, "desktop": desk}):
                assert vk.known_folder_shorten(docs + r"\Downloads\a") == r"{{downloads}}\a"
                assert vk.known_folder_shorten(docs + r"\Down\a") == r"{{documents}}\Down\a"
        # A Downloads folder that is a drive or share ROOT is never shortened
        # ("{{downloads}}\x" would mean "Q:\\x"), on both sides; and the
        # folders compare the engine's way (StrLower: the Kelvin sign is not
        # a K, so a folder named with K never matches a path spelled with it).
        for root in ("Q:\\", r"\\srv\share"):
            rpaths = [root.rstrip("\\") + r"\Clients\x", root, root.rstrip("\\")]
            got = _wf_probe("for r in recs\n    cfEmit(WfKnownFolderShorten(r[1]))\n",
                            [[p] for p in rpaths], prelude=f'wfDownloadsOverride := "{root}"\n')
            with _patched(KNOWN_FOLDERS_OVERRIDE={"downloads": root, "documents": docs,
                                                  "desktop": desk}):
                for p, (ahk,) in zip(rpaths, got):
                    assert vk.known_folder_shorten(p) == ahk == p, (p, ahk)
        dlk = str(Path(d) / "Dl Kz")
        kpaths = [dlk.replace("Kz", "\u212az") + r"\x", dlk.replace("Kz", "kz") + r"\x",
                  dlk.replace("Dl", "D\u0130") + r"\x", dlk + "\U00010400"]
        got = _wf_probe("for r in recs\n    cfEmit(WfKnownFolderShorten(r[1]))\n",
                        [[p] for p in kpaths], prelude=f'wfDownloadsOverride := "{dlk}"\n')
        with _patched(KNOWN_FOLDERS_OVERRIDE={"downloads": dlk, "documents": docs, "desktop": desk}):
            for p, (ahk,) in zip(kpaths, got):
                assert vk.known_folder_shorten(p) == ahk, (p, ahk, vk.known_folder_shorten(p))
            assert vk.known_folder_shorten(kpaths[0]) == kpaths[0], "the Kelvin sign is not a K"
            assert vk.known_folder_shorten(kpaths[1]) == r"{{downloads}}\x"


def test_create_workflow_file_step_guards_and_paths():
    """create_workflow's file-step guard is file_step_problem, prefixed
    'Step N:'; good steps are stored as written, path fields expanded and a
    literal Downloads / Documents / Desktop prefix stored as the built-in.
    The known folders are throwaway ones (never the user's real folders)."""
    ok = ("wait", "100", "", "")
    for step in [("waitfile", "", "", ""), ("waitfile", "Download", r"C:\Scans\..\*.pdf", ""),
                 ("waitfile", "Download", "*.pdf", "1e3"), ("renamefile", "{{selected_files}}", "x", ""),
                 ("renamefile", "{{Download}}", "{{time}}", ""), ("renamefile", "{{Download}}", "a:b", ""),
                 ("renamefile", "{{Download}}", "x", "create"), ("movefile", "{{Download}}", r"Clients\X", ""),
                 ("movefile", "{{Download}}", r"C:\Clients\N/A", ""),
                 ("movefile", "{{Download}}", r"C:\Clients", "yes"), ("movefile", "{{Download}}", "", "")]:
        try:
            vk.create_workflow("File Guard Zz", [ok, step])
            assert False, f"must refuse {step}"
        except vk.VoiceKitError as e:
            assert str(e) == "Step 2: " + vk.file_step_problem(*step), (step, str(e))
    with _sandbox(), tempfile.TemporaryDirectory() as kf, \
            _patched(make_shortcut=lambda *a, **k: None, make_loop_shortcut=lambda *a, **k: "",
                     validate_ahk=lambda *a, **k: (True, ""),
                     KNOWN_FOLDERS_OVERRIDE={"downloads": kf + r"\Downloads",
                                             "documents": kf + r"\Docs", "desktop": kf + r"\Desk"}):
        steps = [("waitfile", "Download", kf + r"\DOWNLOADS\*.pdf", "30"),
                 ("renamefile", "{{Download}}", "{{date:MM-DD-YYYY}} {{Client}} W-2", ""),
                 ("movefile", "{{Download}}", kf + r"\Docs\Clients\{{Client}}", "create"),
                 ("waitfile", "Scan", r"%TEMP%\Scans Zz", ""),
                 ("movefile", "{{Scan}}", r"\\srv\share\{{Client}}", "")]
        # The check reads a folder as GIVEN, before it is shortened to
        # {{documents}}\...: a literal folder under Documents gets the full
        # folder check like one anywhere else.
        for bad, tail in ((kf + r"\Docs\Clients\..\x", "one of its folder names is only dots"),
                          (kf + r"\Docs\Clients\CON", "Windows reserves one of its folder names")):
            _raises(lambda: vk.create_workflow("File Bad Zz", [("movefile", "{{Download}}", bad, "")]),
                    "Step 1: The folder to move it to isn't a valid folder — " + tail)
        assert not vk._steps_file("FileBadZz").exists()
        vk.create_workflow("File Steps Zz", steps)
        got = vk.read_workflow("File Steps Zz")
        tmp = vk.privacy.temp_dir().rstrip("\\")
        assert [(s["type"], s["a"], s["b"], s["c"]) for s in got["steps"]] == [
            ("waitfile", "Download", r"{{downloads}}\*.pdf", "30"),
            ("renamefile", "{{Download}}", "{{date:MM-DD-YYYY}} {{Client}} W-2", ""),
            ("movefile", "{{Download}}", r"{{documents}}\Clients\{{Client}}", "create"),
            ("waitfile", "Scan", tmp + r"\Scans Zz", ""),
            ("movefile", "{{Scan}}", r"\\srv\share\{{Client}}", "")], got["steps"]
        assert got["inputs"] == ["Client"], got["inputs"]
        # a capture command / run target is never rewritten (not auto-quoted there)
        vk.create_workflow("Run Path Zz", [("run", kf + r"\Docs\a b.txt", "", "")])
        assert vk.read_workflow("Run Path Zz")["steps"][0]["a"] == kf + r"\Docs\a b.txt"


def test_file_step_tokens_expand_only_in_path_fields():
    """A masked %TEMP%\\<dir#..> (what a response showed) as a movefile
    folder or a waitfile folder is stored EXPANDED — a path to act on; the
    same token in a renamefile's new name is refused (a name, never a path,
    and read_workflow returns steps verbatim)."""
    libs = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))
    with _privacy_sandbox(libs=libs) as s, \
            _patched(make_shortcut=lambda *a, **k: None, make_loop_shortcut=lambda *a, **k: "",
                     KNOWN_FOLDERS_OVERRIDE={"downloads": str(s.prof / "Downloads"),
                                             "documents": str(s.prof / "Documents"),
                                             "desktop": str(s.prof / "Desktop")}):
        inbox = s.temp / "Zebra Holdings Inbox"
        inbox.mkdir()
        shown = _pv(str(inbox))
        assert "<dir#" in shown and "Zebra" not in shown, shown
        shown_client = _pv(str(s.client))                 # under Documents
        assert "<dir#" in shown_client, shown_client
        vk.create_workflow("Token Files Zz", [
            ("waitfile", "Download", shown + r"\*.pdf", ""),
            ("movefile", "{{Download}}", shown, ""),
            ("movefile", "{{Download}}", shown_client, "")])
        st = vk.read_workflow("Token Files Zz")["steps"]
        assert st[0]["b"] == str(inbox) + r"\*.pdf" and st[1]["b"] == str(inbox), st
        assert st[2]["b"] == r"{{documents}}\Clients\Smith John", st
        _raises(lambda: vk.create_workflow("Token Name Zz", [
            ("renamefile", "{{Download}}", shown.rsplit("\\", 1)[-1], "")]),
            "privacy token", "renamefile")
        assert not vk._steps_file("TokenNameZz").exists()


# One bridge map for both implementations of the module-step lookup
# (WfModuleResolve / module_step_target). Each case is a name a step could
# carry; every precedence rule and refusal kind is in here.
_MODULE_MAP = ("; a comment\n"
               "Ctrl+Alt+Shift+A|open send number|hotkeys\\SendNumber.ahk|2026-10-12\n"
               "Ctrl+Alt+Shift+B|send number|hotkeys\\Other.ahk|2026-10-12\n"
               "Ctrl+Alt+Shift+D|Toggle Timer|hotkeys\\ToggleTimer.ahk|2026-10-12\n"
               "Ctrl+Alt+Shift+F|open mod companion|hotkeys\\Thing.hotkey.ahk|2026-10-12\n"
               "Ctrl+Alt+Shift+G|  padded phrase  |  hotkeys\\Padded.ahk  |2026-10-12\n"
               "; Ctrl+Alt+Shift+J|parked one|hotkeys\\Parked.ahk|2026-10-12\n")
_MODULE_BODIES = ("SendNumber", "Other", "Padded", "Parked")      # ToggleTimer: in-process
_MODULE_NAMES = ["open send number", "OPEN SEND NUMBER", "  send number  ", "Send Number",
                 "open other", "SendNumber", "Other", "toggle timer", "open toggle timer",
                 "ToggleTimer", "open mod companion", "mod companion", "padded phrase",
                 "open padded phrase", "parked one", "Parked", "nothing", "", "open",
                 "open   send number", "send-number!", "Thing.hotkey"]


def test_module_step_target_matches_the_engine():
    """module_step_target is a second implementation of lib\\Workflow.ahk
    WfModuleResolve (create_workflow refuses what the engine would refuse
    mid-run). Run the REAL AHK function on the same names against the same
    sandbox map and compare kind / phrase / module / body field by field."""
    sep = "\x1e"
    with _sandbox() as d:
        (d / "bridge-map.txt").write_text(_MODULE_MAP, encoding="utf-8")
        (d / "hotkeys" / "bodies").mkdir()
        for b in _MODULE_BODIES:
            (d / "hotkeys" / "bodies" / f"{b}.body.ahk").write_text("ExitApp(0)\n", encoding="utf-8")
        src, out, script = d / "in.txt", d / "out.txt", d / "probe.ahk"
        src.write_text(sep.join(_MODULE_NAMES), encoding="utf-8")
        script.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n#NoTrayIcon\n"
            f'#Include "{REAL_ROOT / "lib" / "_Common.ahk"}"\n'
            f'#Include "{REAL_ROOT / "lib" / "Workflow.ahk"}"\n'
            f'wfModuleRoot := "{d}"\n'
            "o := ''\n"
            f'for s in StrSplit(FileRead(A_Args[1], "UTF-8"), Chr({ord(sep)})) {{\n'
            "    m := WfModuleResolve(s)\n"
            "    o .= m.kind '|' m.phrase '|' m.module '|' m.body '`n'\n"
            "}\n"
            'FileAppend(o, A_Args[2], "UTF-8")\nExitApp(0)\n', encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script), str(src), str(out)],
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        got = out.read_text(encoding="utf-8-sig").split("\n")[:len(_MODULE_NAMES)]
        py = {n: vk.module_step_target(n) for n in _MODULE_NAMES}
    for name, line in zip(_MODULE_NAMES, got):
        m = py[name]
        assert line == f"{m['kind']}|{m['phrase']}|{m['module']}|{m['body']}", (name, line, m)
    # the rules themselves, so a shared mistake can't pass as agreement
    assert py["open send number"]["module"] == "SendNumber"
    assert py["  send number  "]["module"] == "Other", "an exact phrase beats an 'open '-less one"
    assert py["open other"]["kind"] == "unknown", "'open other' is no phrase, and no base 'OpenOther'"
    assert py["Other"]["module"] == "Other"                                # by file base
    assert py["toggle timer"]["kind"] == "inprocess"
    assert py["open mod companion"]["kind"] == "companion"
    assert py["padded phrase"]["module"] == "Padded"
    assert py["parked one"]["kind"] == "unknown", "a commented-out line is no module"
    assert py["open   send number"]["module"] == "SendNumber"           # pass 2: open\s+
    assert py[""]["kind"] == "unknown" and py["open"]["kind"] == "unknown"


def test_create_workflow_module_step_guards():
    """The writer refuses a module step the engine would refuse mid-run (no
    module, an in-process one, a companion, an unknown name, a bad wait) and
    stores a found one as its bridge-map phrase."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d, _patched(make_shortcut=lambda *a, **k: None):
        (d / "bridge-map.txt").write_text(_MODULE_MAP, encoding="utf-8")
        (d / "hotkeys" / "bodies").mkdir()
        for b in _MODULE_BODIES:
            (d / "hotkeys" / "bodies" / f"{b}.body.ahk").write_text("ExitApp(0)\n", encoding="utf-8")

        def refused(step, *words):
            try:
                vk.create_workflow("Module Probe Zz", [("wait", "100", "", ""), step])
            except vk.VoiceKitError as e:
                assert str(e).startswith("Step 2:") and all(w in str(e) for w in words), e
                return
            raise AssertionError(f"accepted {step}")

        refused(("module", "", "", ""), "needs the hotkey module")
        refused(("module", "toggle timer", "", ""), "isolate=False")
        refused(("module", "open mod companion", "", ""), "companion")
        refused(("module", "no such thing", "", ""), "no hotkey module answers", "list_automations")
        for bad in ("0", "-5", "abc", "3601", "1e3", "nan"):
            refused(("module", "SendNumber", bad, ""), "positive number of seconds")
        vk.create_workflow("Module Probe Zz", [("module", "SendNumber", "3600", ""),
                                               ("module", "  SEND NUMBER ", "", "")])
        got = vk.read_workflow("Module Probe Zz")["steps"]
        assert [(s["type"], s["a"], s["b"]) for s in got] == \
            [("module", "open send number", "3600"), ("module", "send number", "")], got


def test_ahk_str_lit_matches_ahk():
    """ahk_str_lit is a second implementation of lib\\_Common.ahk AhkStrLit
    (every generated Run()/SendText() literal on both sides goes through
    one of them). Run the REAL AHK function on the same inputs and compare —
    and prove every result actually loads, ';' included: an unescaped ' ;'
    starts a comment even inside a string, which is how a Type Text hotkey
    for 'SELECT 1 ; SELECT 2' used to be wired in and then parked."""
    sep = "\x1e"
    with _sandbox() as d:
        src, out = d / "in.txt", d / "out.txt"
        src.write_text(sep.join(_STRLIT_CASES), encoding="utf-8", newline="")
        _run_common_probe(
            d,
            's := ""\n'
            'for v in StrSplit(FileRead(A_Args[1], "UTF-8"), Chr(30))\n'
            '    s .= (A_Index > 1 ? Chr(30) : "") AhkStrLit(v)\n'
            'f := FileOpen(A_Args[2], "w", "UTF-8-RAW"), f.Write(s), f.Close()',
            str(src), str(out))
        got = out.read_text(encoding="utf-8").split(sep)
        want = [vk.ahk_str_lit(v) for v in _STRLIT_CASES]
        for case, a, p in zip(_STRLIT_CASES, got, want):
            assert a == p, f"AhkStrLit drifted for {case!r}:\n  AHK   : {a}\n  Python: {p}"
        assert len(got) == len(want), (len(got), len(want))
        # Every literal loads, as an assignment and inside a Run() call.
        lits = d / "lits.ahk"
        lits.write_text("#Requires AutoHotkey v2.0\n" + "".join(
            f"v{i} := {lit}\nif false\n    Run({lit})\n" for i, lit in enumerate(want)),
            encoding="utf-8")
        ok, err = vk.validate_ahk(str(lits))
        assert ok, f"a generated literal doesn't load:\n{err}"
        # ...and the opener that used to be unreachable now gets created.
        got = vk.create_launch_macro("Semi Probe Zz", opens="https://example.com/?q=a ;b")
        assert (d / "macros" / "SemiProbeZz.ahk").exists(), got


def test_builtin_tools_match_ahk():
    """VoiceKit's own tools are listed twice: lib\\_Common.ahk VkBuiltinTools /
    VkEditableTools (Home's tool rows, the Studio's refusal to save a workflow
    over a tool, Home's delete guard) and voicekit_writer._BUILTINS /
    _DELETE_PROTECTED_LOWER (list_automations' kind, the delete and edit
    guards). Nothing pinned them together, and both missed Split Pages. Run
    the AHK lists and compare."""
    with _sandbox() as d:
        out = d / "tools.txt"
        _run_common_probe(
            d,
            's := ""\n'
            'for k in VkBuiltinTools()\n    s .= "B|" k "`n"\n'
            'for k in VkEditableTools()\n    s .= "E|" k "`n"\n'
            's .= "caseless|" VkDeleteProtected("askai") VkDeleteProtected("SPLITPAGES")'
            ' VkDeleteProtected("MorningTabs") VkDeleteProtected("sortFILES") "`n"\n'
            'f := FileOpen(A_Args[1], "w", "UTF-8-RAW"), f.Write(s), f.Close()',
            str(out))
        rows = [ln.split("|", 1) for ln in out.read_text(encoding="utf-8").splitlines() if ln]
        builtins = {v for k, v in rows if k == "B"}
        editable = {v for k, v in rows if k == "E"}
        assert builtins == vk._BUILTINS, f"builtin tools drifted:\n  AHK   : {sorted(builtins)}\n  Python: {sorted(vk._BUILTINS)}"
        both = {b.lower() for b in builtins | editable}
        assert both == vk._DELETE_PROTECTED_LOWER, (sorted(both), sorted(vk._DELETE_PROTECTED_LOWER))
        assert "splitpages" in both and "splitpages" not in vk._BUILTINS_LOWER, \
            "Split Pages is delete-protected but stays editable"
        assert "sortfiles" in both and "sortfiles" not in vk._BUILTINS_LOWER, \
            "Sort Files is delete-protected but stays editable"
        assert "SortFiles" in editable and "SortFiles" not in builtins, rows
        assert dict(rows)["caseless"] == "1101", dict(rows)["caseless"]


def test_editable_tools_list_as_raw_scripts_and_refuse_delete():
    """Split Pages and Sort Files are shipped, hand-written tools: listed as
    raw scripts (their '; About:' header line must not make them look like a
    no-code opener or a workflow stub), readable, and refused by
    delete_automation with the note that they can still be changed."""
    with _sandbox() as d:
        for base in ("SplitPages", "SortFiles"):
            shutil.copyfile(REAL_ROOT / "macros" / f"{base}.ahk", d / "macros" / f"{base}.ahk")
        listing = {_lbase(e): e for e in vk.list_automations()["launch_macros"]}
        # The listing shows the '; About:' line, without its label.
        for base, about in (("SplitPages", "splits the PDF you select"),
                            ("SortFiles", "files the documents you select into folders")):
            e = listing[base]
            assert e["kind"] == "raw_script" and "opens" not in e, e
            assert about in e.get("description", ""), e
            src = vk.read_macro_source(vk.space_out(base))
            assert src["kind"] == "raw_script", src["kind"]
            try:
                vk.delete_automation(vk.space_out(base), "launch_macro")
                assert False, f"deleting {base} must be refused"
            except vk.VoiceKitError as err:
                assert "part of VoiceKit itself" in str(err) and \
                    "can still be changed with update_macro / edit_macro" in str(err), err
            assert (d / "macros" / f"{base}.ahk").exists()
        assert "SortFiles" not in [_lbase(t) for t in vk.list_automations()["voicekit_tools"]]


def _build_must_list() -> list[str]:
    """The paths in build\\Build-Installer.ps1's must-exist check (the
    `foreach ($must in ...)` list that aborts the build when one is missing)."""
    text = (REAL_ROOT / "build" / "Build-Installer.ps1").read_text(encoding="utf-8-sig")
    m = re.search(r"foreach \(\$must in (.*?)\) \{", text, re.S)
    assert m, "the must-exist list wasn't found in Build-Installer.ps1"
    return re.findall(r"'([^']+)'", m.group(1))


def test_build_must_list():
    """Every file the installer build insists on is really in the tree (an
    entry that isn't there aborts every build), apart from the ones the
    build itself makes: the bundled interpreter, the installer it copies in
    from build\\, and the stamped VERSION. And the files Sort Files, the
    recorder's libraries and Split Pages need are on the list."""
    must = _build_must_list()
    made_at_build = {"AutoHotkey64.exe", "Install-VoiceKit.cmd", "VERSION"}
    missing = [p for p in must if p not in made_at_build and not (REAL_ROOT / p).is_file()]
    assert not missing, f"the build would abort: not in the tree: {missing}"
    assert (REAL_ROOT / "build" / "Install-VoiceKit.cmd").is_file()
    for p in ("macros\\SortFiles.ahk", "lib\\SortRules.ahk", "lib\\pdf_match.py",
              "lib\\RecTidy.ahk", "lib\\RecReview.ahk", "lib\\RecFiles.ahk", "lib\\split_pdf.py",
              # read_reference('excel') is generated from it on the installed copy.
              "lib\\Excel.ahk"):
        assert p in must, f"{p} isn't on the build's must-exist list"
    # Every lib\ file a listed script #Includes (and what those include in
    # turn) is listed too: a package without one has a tool that won't load.
    inc_re = re.compile(r'(?im)^[ \t]*#Include\s+"(\*i\s+)?%A_(ScriptDir|LineFile)%\\(.*?)"')
    # (hotkeys\ is left out: its index names the per-user modules, which the
    # master's preflight handles.)
    todo, seen, unlisted = [p for p in must if p.lower().endswith(".ahk")
                            and not p.lower().startswith("hotkeys\\")], set(), []
    while todo:
        p = todo.pop()
        if p in seen or not (REAL_ROOT / p).is_file():
            continue
        seen.add(p)
        folder = p.split("\\")[:-1]
        for opt, var, rel in inc_re.findall((REAL_ROOT / p).read_text(encoding="utf-8-sig")):
            if opt:
                continue                                  # optional (*i): the per-user index
            # %A_ScriptDir% is the script's folder; %A_LineFile% is the file
            # itself, so its first ".." is that same folder.
            parts = folder + rel.split("\\")[1 if var == "LineFile" else 0:]
            out = []
            for part in parts:
                if part == "..":
                    out.pop()
                elif part:
                    out.append(part)
            target = "\\".join(out)
            if target not in must:
                unlisted.append(f"{target} (included by {p})")
            todo.append(target)
    assert not unlisted, f"included but not on the must-exist list: {unlisted}"
    # The build packs what git TRACKS. A listed file git doesn't track yet
    # aborts the real build; said here (not failed: a new file is tracked by
    # the maintainer when it ships) so it is never a surprise.
    try:
        r = subprocess.run(["git", "ls-files", "--", *[p.replace("\\", "/") for p in must]],
                           cwd=REAL_ROOT, capture_output=True, text=True, timeout=30)
        tracked = {ln.replace("/", "\\") for ln in r.stdout.splitlines()} if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        tracked = None
    if tracked is not None:
        untracked = [p for p in must if p not in made_at_build and p not in tracked]
        if untracked:
            print(f"      NOTE: not tracked by git yet, so a build would abort: {untracked}")


def _installer_keep_block() -> str:
    """The part of build\\Install-VoiceKit.cmd that keeps the user's copy of an
    editable tool before the package is copied over it."""
    text = (REAL_ROOT / "build" / "Install-VoiceKit.cmd").read_text(encoding="ascii")
    m = re.search(r'(?ms)^set "KEEPFAIL="\r?$.*?^if defined KEEPFAIL goto :keepfail\r?$', text)
    assert m, "the edited-tool backup wasn't found in Install-VoiceKit.cmd"
    assert m.start() < text.index("robocopy "), "the backup must run before the copy"
    return m.group(0)


def test_installer_keeps_an_edited_tool():
    """An upgrade copies the shipped Split Pages / Sort Files over the
    installed ones (robocopy replaces a file that differs). Before it does,
    Install-VoiceKit.cmd keeps an installed copy that differs from the
    shipped one as logs\\macro-backups\\<Name>.prev.ahk — the previous
    version read_macro_source(previous=True) shows — so the user's edits (or
    their own macro of that name) can be put back. The block is lifted and run
    against throwaway folders: the installer itself never runs."""
    block = _installer_keep_block()
    tools = re.search(r"for %%N in \(([^)]*)\)", block).group(1).split()
    assert {t.lower() for t in tools} == vk._DELETE_PROTECTED_LOWER - vk._BUILTINS_LOWER, \
        f"the installer's tool list {tools} isn't the editable tools"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src, tgt = Path(tmp) / "pkg dir", Path(tmp) / "install dir"
        for d in (src / "macros", tgt / "macros"):
            d.mkdir(parents=True)
        wrapper = Path(tmp) / "keep.cmd"
        wrapper.write_bytes(("@echo off\r\nsetlocal enableextensions\r\n"
                             f'set "SRC={src}"\r\nset "TARGET={tgt}"\r\n'
                             + block.replace("\r\n", "\n").replace("\n", "\r\n") +
                             "\r\necho KEPT\r\nexit /b 0\r\n:keepfail\r\necho KEEPFAIL\r\nexit /b 1\r\n"
                             ).encode("ascii"))

        def run():
            r = subprocess.run(["cmd", "/d", "/c", str(wrapper)], capture_output=True,
                               text=True, timeout=60)
            return r.stdout.strip()

        backups = tgt / "logs" / "macro-backups"
        shipped = b"; shipped Sort Files\nx := 2\n"
        (src / "macros" / "SortFiles.ahk").write_bytes(shipped)
        (src / "macros" / "SplitPages.ahk").write_bytes(b"; shipped Split Pages\n")
        assert run() == "KEPT" and not backups.exists(), "a fresh install has nothing to keep"
        edited = b"; Sort Files, changed by the user for Zebra Holdings\nx := 1\n"
        (tgt / "macros" / "SortFiles.ahk").write_bytes(edited)
        (tgt / "macros" / "SplitPages.ahk").write_bytes(b"; shipped Split Pages\n")
        assert run() == "KEPT"
        assert (backups / "SortFiles.prev.ahk").read_bytes() == edited, "the edited tool wasn't kept"
        assert not (backups / "SplitPages.prev.ahk").exists(), "an unchanged tool needs no copy"
        assert (tgt / "macros" / "SortFiles.ahk").read_bytes() == edited, "the block itself copies nothing in"
        # An older backup is replaced by the newer edit.
        edited2 = b"; changed again\n"
        (tgt / "macros" / "SortFiles.ahk").write_bytes(edited2)
        assert run() == "KEPT" and (backups / "SortFiles.prev.ahk").read_bytes() == edited2
        # A backup that can't be written stops the install before the copy.
        shutil.rmtree(backups)
        backups.write_bytes(b"a file where the folder should be")
        assert run() == "KEEPFAIL", "a failed backup must stop the install"


@contextlib.contextmanager
def _connect_sandbox(claude_exe=None, running=False):
    """mcp\\connect_claude.py against throwaway folders, never the real Claude
    configs: APPDATA, LOCALAPPDATA and USERPROFILE point at a temp dir, "this
    copy" is a fake install there (a folder name with a space and an '&'),
    the claude command is `claude_exe` (None = not installed) and every call
    to it is recorded instead of run, and Claude Desktop's running check
    answers `running`. Yields (connect_claude module, temp root, calls)."""
    import connect_claude as cc
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    d = Path(tmp.name)
    env_keys = ("APPDATA", "LOCALAPPDATA", "USERPROFILE")
    old_env = {k: os.environ.get(k) for k in env_keys}
    attrs = ("PYTHON", "SERVER", "_claude_exe", "_run_claude", "desktop_running")
    old = {k: getattr(cc, k) for k in attrs}
    calls: list = []
    try:
        for k in env_keys:
            (d / k).mkdir()
            os.environ[k] = str(d / k)
        inst = d / "Voice Kit & Co" / "mcp"
        (inst / ".venv" / "Scripts").mkdir(parents=True)
        cc.PYTHON = inst / ".venv" / "Scripts" / "python.exe"
        cc.PYTHON.write_bytes(b"")
        cc.SERVER = inst / "server.py"
        cc.SERVER.write_text("# the server\n", encoding="utf-8")
        cc._claude_exe = lambda: claude_exe

        def run(exe, *args):
            calls.append(list(args))
            return True, ""
        cc._run_claude = run
        cc.desktop_running = lambda: running
        yield cc, d, calls
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for k, v in old.items():
            setattr(cc, k, v)
        tmp.cleanup()


def _desktop_cfg(d: Path) -> Path:
    return d / "APPDATA" / "Claude" / "claude_desktop_config.json"


def _desktop_backups(d: Path) -> list:
    return sorted((d / "APPDATA" / "Claude").glob("claude_desktop_config.json.before-voicekit-*"))


def test_connect_claude_desktop_status_and_connect():
    """Claude Desktop's side of connect_claude.py, in throwaway folders: not
    installed; installed but never opened (the Store package folder only: the
    config is created); a config with other settings (kept, backed up, and a
    second run changes nothing); an entry of ANOTHER copy (replaced, and the
    message says where it pointed); invalid JSON (left byte for byte)."""
    other = {"command": r"D:\Old VoiceKit\mcp\.venv\Scripts\python.exe",
             "args": [r"D:\Old VoiceKit\mcp\server.py"]}
    with _connect_sandbox() as (cc, d, _):
        out: list = []
        assert cc.desktop_status() == {"state": "not_installed", "running": False}
        assert cc.connect_desktop(out) == "absent" and not _desktop_cfg(d).exists()
        # Installed from the Store, never opened: no %APPDATA%\Claude yet.
        (d / "LOCALAPPDATA" / "Packages" / "Claude_pzs8sxrjxfjjc").mkdir(parents=True)
        assert cc.desktop_status()["state"] == "not_connected"
        assert cc.connect_desktop(out) == "connected", out
        data = json.loads(_desktop_cfg(d).read_text(encoding="utf-8"))
        assert data == {"mcpServers": {"voicekit": {"command": str(cc.PYTHON),
                                                    "args": [str(cc.SERVER)]}}}, data
        assert not _desktop_backups(d), "there was nothing to back up"
        assert cc.desktop_status()["state"] == "connected"
        # Other settings are kept; a backup is made; a second run is a no-op.
        _desktop_cfg(d).write_text(json.dumps(
            {"globalShortcut": "Ctrl+Space", "mcpServers": {"files": {"command": "npx"}}}),
            encoding="utf-8")
        assert cc.connect_desktop(out) == "connected"
        data = json.loads(_desktop_cfg(d).read_text(encoding="utf-8"))
        assert data["globalShortcut"] == "Ctrl+Space" and data["mcpServers"]["files"] == {"command": "npx"}
        assert cc._is_ours(data["mcpServers"]["voicekit"])
        assert len(_desktop_backups(d)) == 1
        before = _desktop_cfg(d).read_bytes()
        out.clear()
        assert cc.connect_desktop(out) == "already", out
        assert _desktop_cfg(d).read_bytes() == before and len(_desktop_backups(d)) == 1
        # Ours under another name counts: no second entry.
        _desktop_cfg(d).write_text(json.dumps({"mcpServers": {"VoiceKit-dev": cc._our_spec()}}),
                                   encoding="utf-8")
        assert cc.connect_desktop(out) == "already"
        assert "voicekit" not in json.loads(_desktop_cfg(d).read_text(encoding="utf-8"))["mcpServers"]
        # Another copy's entry: reported, then replaced, saying where it pointed.
        _desktop_cfg(d).write_text(json.dumps({"mcpServers": {"voicekit": other, "files": {}}}),
                                   encoding="utf-8")
        assert cc.desktop_status()["state"] == "other_copy"
        out.clear()
        assert cc.connect_desktop(out) == "replaced"
        assert any(r"D:\Old VoiceKit\mcp\server.py" in m for m in out), out
        servers = json.loads(_desktop_cfg(d).read_text(encoding="utf-8"))["mcpServers"]
        assert cc._is_ours(servers["voicekit"]) and servers["files"] == {}
        # Invalid JSON: status still answers, connect fails and leaves it alone.
        bad = b'{"mcpServers": {"voicekit": '
        _desktop_cfg(d).write_bytes(bad)
        n = len(_desktop_backups(d))
        assert cc.desktop_status()["state"] == "not_connected"
        out.clear()
        assert cc.connect_desktop(out) == "failed" and "untouched" in out[-1], out
        assert _desktop_cfg(d).read_bytes() == bad and len(_desktop_backups(d)) == n


def test_connect_claude_desktop_backups_and_concurrent_change():
    """The Claude Desktop config is never written over a change made after
    it was read (re-read right before the replace: one retry, then a failure
    that writes nothing); backups are one per distinct previous content, the
    newest three, never overwritten within the same second; and a failed
    write leaves no .voicekit-tmp behind."""
    import stat
    with _connect_sandbox() as (cc, d, _):
        cfg = _desktop_cfg(d)
        cfg.parent.mkdir(parents=True)
        tmp_file = cfg.with_name(cfg.name + ".voicekit-tmp")

        def ours_on():
            return any(cc._is_ours(s) for s in json.loads(cfg.read_text(encoding="utf-8"))
                       ["mcpServers"].values())
        # Connect / disconnect / connect within one second: each previous
        # content is kept once, under its own name.
        # (written the way connect_claude writes it, so the disconnect
        # brings back exactly these bytes and they are not kept twice)
        cfg.write_text(json.dumps({"mcpServers": {"files": {"command": "npx"}}}, indent=2) + "\n",
                       encoding="utf-8")
        original = cfg.read_bytes()
        out: list = []
        assert cc.connect_desktop(out) == "connected", out
        assert cc.remove_desktop(out) == "removed", out
        assert cc.connect_desktop(out) == "connected", out
        backups = _desktop_backups(d)
        contents = [p.read_bytes() for p in backups]
        assert original in contents, "the user's original config must be kept"
        assert len(contents) == len(set(contents)) == 2, [p.name for p in backups]
        # Many more writes: only the newest three backups stay.
        for i in range(5):
            cfg.write_text(json.dumps({"n": i, "mcpServers": {}}), encoding="utf-8")
            assert cc.connect_desktop(out) == "connected"
        backups = _desktop_backups(d)
        assert len(backups) == cc.BACKUPS_KEPT, [p.name for p in backups]
        assert json.loads(backups[-1].read_text(encoding="utf-8"))["n"] == 4, "the newest must be kept"
        assert not tmp_file.exists()
        # Another program writes the file between our read and our replace:
        # it is read again, and its change survives next to ours.
        cfg.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        real_read = cc._read_raw
        state = {"n": 0}

        def racing(path, every=False):
            state["n"] += 1
            if state["n"] == 2 or (every and state["n"] % 2 == 0):
                data = json.loads(path.read_text(encoding="utf-8"))
                data["mcpServers"][f"other{state['n']}"] = {"command": "npx"}
                path.write_text(json.dumps(data), encoding="utf-8")
            return real_read(path)
        cc._read_raw = racing
        try:
            out.clear()
            assert cc.connect_desktop(out) == "connected", out
            servers = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]
            assert "other2" in servers and ours_on(), servers
            # It keeps changing: nothing is written, the message says so.
            cfg.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
            state["n"] = 0
            cc._read_raw = lambda p: racing(p, every=True)
            out.clear()
            assert cc.connect_desktop(out) == "failed", out
            assert "changed while VoiceKit was editing it" in out[-1], out
            assert not ours_on() and not tmp_file.exists()
        finally:
            cc._read_raw = real_read
        # A file that can't be replaced (read-only): failed, no temp file left.
        cfg.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        os.chmod(cfg, stat.S_IREAD)
        try:
            out.clear()
            assert cc.connect_desktop(out) == "failed" and "couldn't write" in out[-1], out
            assert not tmp_file.exists(), "a failed write left its temp file"
        finally:
            os.chmod(cfg, stat.S_IREAD | stat.S_IWRITE)


def test_connect_claude_connect_result_and_restart():
    """connect(): restart_desktop only when Claude Desktop was changed AND is
    running (found by its executable's folder, never by the name claude.exe,
    which Claude Code's binary has too), 'nothing found' says to install
    Claude Desktop and exits 2, and an unchanged connection says so."""
    with _connect_sandbox(running=True) as (cc, d, _):
        res, rc = cc.connect()
        assert rc == 2 and res["desktop"] == "absent" and res["code"] == "absent", res
        assert cc.NOT_FOUND_ADVICE in res["messages"][-1] and "claude.ai/download" in cc.NOT_FOUND_ADVICE
        assert res["restart_desktop"] is False
        (d / "APPDATA" / "Claude").mkdir()
        res, rc = cc.connect()
        assert rc == 0 and res["desktop"] == "connected" and res["restart_desktop"] is True, res
        assert cc.RESTART_ADVICE in res["messages"] and "tray icon" in cc.RESTART_ADVICE
        res, rc = cc.connect()
        assert rc == 0 and res["desktop"] == "already" and res["restart_desktop"] is False, res
        assert "already connected" in res["messages"][-1]
        assert set(res) == {"desktop", "code", "restart_desktop", "messages"}
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            assert cc.main(["--connect", "--json"]) == 0
        assert len(buf.getvalue().splitlines()) == 1 and json.loads(buf.getvalue())["desktop"] == "already"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            assert cc.main([]) == 0
        assert "already connected" in buf.getvalue() and not buf.getvalue().lstrip().startswith("{")
    local = os.environ.get("LOCALAPPDATA", r"C:\Users\x\AppData\Local")
    import connect_claude as cc
    assert cc._is_desktop_exe(r"C:\Program Files\WindowsApps\Claude_6.28899.6.0_x64__pzs8sxrjxfjjc\app\Claude.exe")
    assert cc._is_desktop_exe(local + r"\AnthropicClaude\app-0.9.3\claude.exe")
    assert not cc._is_desktop_exe(r"C:\Users\x\.local\bin\claude.exe"), "Claude Code's binary"
    assert not cc._is_desktop_exe(local + r"\Programs\claude\claude.exe")


def test_connect_claude_remove_drops_only_ours():
    """--remove (Uninstall.bat runs it before deleting the folder) takes out
    only entries that point at THIS copy: Desktop's with a backup and the
    other servers kept, Code's through `claude mcp remove <name> --scope
    user`. Another copy's 'voicekit' entry is reported and left alone."""
    other = {"command": r"D:\Old\mcp\.venv\Scripts\python.exe", "args": [r"D:\Old\mcp\server.py"]}
    with _connect_sandbox(claude_exe=r"C:\npm\claude.cmd") as (cc, d, calls):
        out: list = []
        assert cc.remove_desktop(out) == "absent" and cc.remove_code(out) == "absent"
        assert not calls
        _desktop_cfg(d).parent.mkdir(parents=True)
        _desktop_cfg(d).write_text(json.dumps(
            {"theme": "dark", "mcpServers": {"voicekit": cc._our_spec(), "files": {"command": "npx"}}}),
            encoding="utf-8")
        assert cc.remove_desktop(out) == "removed", out
        data = json.loads(_desktop_cfg(d).read_text(encoding="utf-8"))
        assert data == {"theme": "dark", "mcpServers": {"files": {"command": "npx"}}}, data
        assert len(_desktop_backups(d)) == 1
        _desktop_cfg(d).write_text(json.dumps({"mcpServers": {"voicekit": other}}), encoding="utf-8")
        before = _desktop_cfg(d).read_bytes()
        assert cc.remove_desktop(out) == "other_copy" and _desktop_cfg(d).read_bytes() == before
        code_cfg = d / "USERPROFILE" / ".claude.json"
        code_cfg.write_text(json.dumps({"mcpServers": {"voicekit": other}}), encoding="utf-8")
        assert cc.remove_code(out) == "other_copy" and not calls
        ours = {"command": str(cc.PYTHON).replace("\\", "/"), "args": [str(cc.SERVER).replace("\\", "/")]}
        code_cfg.write_text(json.dumps({"mcpServers": {"voicekit": ours}}), encoding="utf-8")
        assert cc.remove_code(out) == "removed"
        assert calls == [["mcp", "remove", "voicekit", "--scope", "user"]], calls
        res, rc = cc.remove()
        assert set(res) == {"desktop", "code", "messages"} and rc == 0, res


def test_connect_claude_code_commands():
    """Claude Code's side: a user-scope 'voicekit' of another copy is removed
    first (an add on the taken name fails), then added with --scope user;
    the by-hand fix it prints carries --scope user (without it the CLI adds
    for the current folder only). An npm .cmd shim gets one command line with
    every argument quoted, so a path with a space or '&' stays one argument."""
    other = {"command": r"D:\Old\mcp\.venv\Scripts\python.exe", "args": [r"D:\Old\mcp\server.py"]}
    with _connect_sandbox() as (cc, d, calls):
        out: list = []
        assert cc.code_status() == {"state": "not_installed"}
        assert cc.connect_code(out) == "absent" and not calls
    with _connect_sandbox(claude_exe=r"C:\npm\claude.cmd") as (cc, d, calls):
        out = []
        add = ["mcp", "add", "--scope", "user", "voicekit", "--", str(cc.PYTHON), str(cc.SERVER)]
        assert cc.code_status() == {"state": "not_connected"}
        assert cc.connect_code(out) == "connected" and calls == [add], calls
        code_cfg = d / "USERPROFILE" / ".claude.json"
        code_cfg.write_text(json.dumps({"mcpServers": {"voicekit": other}}), encoding="utf-8")
        assert cc.code_status() == {"state": "other_copy"}
        calls.clear()
        out.clear()
        assert cc.connect_code(out) == "replaced", out
        assert calls == [["mcp", "remove", "voicekit", "--scope", "user"], add], calls
        assert r"D:\Old\mcp\server.py" in out[-1]
        code_cfg.write_text(json.dumps({"mcpServers": {"voicekit": cc._our_spec()}}), encoding="utf-8")
        calls.clear()
        assert cc.connect_code(out) == "already" and not calls
        assert cc.code_status() == {"state": "connected"}
        # A failed add prints a by-hand fix that would work.
        code_cfg.write_text(json.dumps({"mcpServers": {"voicekit": other}}), encoding="utf-8")
        cc._run_claude = lambda exe, *args: (args[1] == "remove", "MCP server voicekit already exists")
        out.clear()
        assert cc.connect_code(out) == "failed"
        assert "claude mcp remove voicekit --scope user then claude mcp add --scope user voicekit -- " \
            in out[-1], out
        line = cc._claude_cmd(r"C:\Users\Smith & Co\npm\claude.cmd", *add)
        assert isinstance(line, str) and line.startswith('"C:\\Users\\Smith & Co\\npm\\claude.cmd" "mcp" "add"')
        assert line.endswith(f'"--" "{cc.PYTHON}" "{cc.SERVER}"'), line
        assert cc._claude_cmd(r"C:\bin\claude.exe", "mcp", "list") == [r"C:\bin\claude.exe", "mcp", "list"]


def test_connect_claude_json_is_one_line():
    """--json makes stdout exactly ONE JSON line (the Connect Claude dialog
    parses it), for --status and --remove, run as the real script with the
    Claude folders pointed at an empty temp dir (nothing there to change)."""
    import sys
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        env = dict(os.environ)
        for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE"):
            (Path(tmp) / k).mkdir()
            env[k] = str(Path(tmp) / k)
        script = str(REAL_ROOT / "mcp" / "connect_claude.py")
        for flag, keys in (("--status", {"server_ready", "problem", "ahk_found", "desktop", "code"}),
                           ("--remove", {"desktop", "code", "messages"})):
            r = subprocess.run([sys.executable, script, flag, "--json"], capture_output=True,
                               text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
            lines = r.stdout.splitlines()
            assert len(lines) == 1, f"{flag}: {r.stdout!r} {r.stderr!r}"
            data = json.loads(lines[0])
            assert set(data) == keys and r.returncode == 0, (flag, data, r.returncode)
            if flag == "--status":
                assert data["desktop"]["state"] == "not_installed", data
                assert set(data["desktop"]) == {"state", "running"} and set(data["code"]) == {"state"}
                assert data["code"]["state"] in ("not_connected", "not_installed")
            else:
                assert data["desktop"] == "absent" and data["code"] == "absent", data
        assert not list((Path(tmp) / "APPDATA").iterdir()), "a status or remove wrote something"


def test_connect_claude_json_on_every_path():
    """--json gives exactly one JSON line even for --help ({"help"}, exit 0)
    and wrong arguments ({"error"}, exit 2); and plain text written to a
    file (Setup-MCP.bat's log) never fails on a character outside the code
    page, such as a user name in a path (it is written as UTF-8)."""
    import io
    import sys
    import connect_claude as cc
    for argv, rc, key in ((["--help", "--json"], 0, "help"), (["--json", "--bogus"], 2, "error"),
                          (["--status", "--check", "--json"], 2, "error")):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            got = cc.main(argv)
        lines = buf.getvalue().splitlines()
        assert got == rc and len(lines) == 1 and set(json.loads(lines[0])) == {key}, \
            (argv, got, buf.getvalue(), err.getvalue())
        assert err.getvalue() == "", (argv, err.getvalue())
        if key == "help":
            assert "--status" in json.loads(lines[0])["help"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE"):
            (Path(tmp) / k).mkdir()
            env[k] = str(Path(tmp) / k)
        env["VOICEKIT_AHK"] = "C:\\Tools\\Zebra Holdings \u0141\u00f3d\u017a\\AutoHotkey64.exe"
        script = str(REAL_ROOT / "mcp" / "connect_claude.py")
        r = subprocess.run([sys.executable, script, "--status"], capture_output=True, env=env,
                           stdin=subprocess.DEVNULL, timeout=60)
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
        assert "Zebra Holdings \u0141\u00f3d\u017a" in r.stdout.decode("utf-8"), r.stdout
        r = subprocess.run([sys.executable, script, "--bogus"], capture_output=True, env=env,
                           stdin=subprocess.DEVNULL, timeout=60)
        assert r.returncode == 2 and b"unrecognized arguments" in r.stderr, r


def test_connect_claude_needs_restart_answer():
    """`--status --needs-restart` (the installer's restart advice) answers
    by its exit code alone: 0 only when Claude Desktop is connected to THIS
    copy and running; 1 when it isn't running, isn't connected, or points
    at another copy; 2 without --status. --json gives one line."""
    import io
    other = {"command": r"D:\Old\mcp\.venv\Scripts\python.exe", "args": [r"D:\Old\mcp\server.py"]}

    def ask(cc, *extra):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            rc = cc.main(["--status", "--needs-restart", *extra])
        return rc, buf.getvalue()

    for running in (True, False):
        with _connect_sandbox(running=running) as (cc, d, _):
            assert ask(cc)[0] == 1, "Claude Desktop isn't installed"
            _desktop_cfg(d).parent.mkdir(parents=True)
            assert ask(cc)[0] == 1, "installed, not connected"
            _desktop_cfg(d).write_text(json.dumps({"mcpServers": {"voicekit": other}}), encoding="utf-8")
            assert ask(cc)[0] == 1, "connected to another copy"
            _desktop_cfg(d).write_text(json.dumps({"mcpServers": {"voicekit": cc._our_spec()}}),
                                       encoding="utf-8")
            rc, out = ask(cc)
            assert rc == (0 if running else 1) and len(out.splitlines()) == 1, (running, rc, out)
            rc, out = ask(cc, "--json")
            assert rc == (0 if running else 1) and json.loads(out) == {"needs_restart": running}, out
            buf, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
                assert cc.main(["--needs-restart", "--json"]) == 2
            assert set(json.loads(buf.getvalue())) == {"error"}, buf.getvalue()


def test_connect_claude_finds_claude_code_off_path():
    """Claude Code installed after VoiceKit started isn't on the PATH it
    inherited, so `claude` is also looked for where its installers put it:
    %USERPROFILE%\\.local\\bin\\claude.exe (the native installer),
    %APPDATA%\\npm\\claude.cmd (npm) and the winget links folder - by
    existence only, in throwaway profile folders. Claude Desktop's own
    claude.exe is never taken for it."""
    import connect_claude as cc
    real = cc._claude_exe
    with _connect_sandbox() as (_cc, d, _):
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(d / "empty")
        try:
            assert real() is None
            npm =d / "APPDATA" / "npm" / "claude.cmd"
            npm.parent.mkdir(parents=True)
            npm.write_text("@echo off\r\n", encoding="ascii")
            assert real() == str(npm)
            native = d / "USERPROFILE" / ".local" / "bin" / "claude.exe"
            native.parent.mkdir(parents=True)
            native.write_bytes(b"")
            assert real() == str(native), "the native installer's command comes first"
            native.unlink()
            npm.unlink()
            wg = d / "LOCALAPPDATA" / "Microsoft" / "WinGet" / "Links" / "claude.exe"
            wg.parent.mkdir(parents=True)
            wg.write_bytes(b"")
            assert real() == str(wg)
            wg.unlink()
            desk = d / "LOCALAPPDATA" / "AnthropicClaude" / "app-1.0.0" / "claude.exe"
            desk.parent.mkdir(parents=True)
            desk.write_bytes(b"")
            assert real() is None, "Claude Desktop's claude.exe is not Claude Code"
            (d / "USERPROFILE" / ".local" / "bin" / "claude.exe").mkdir(parents=True)
            assert real() is None, "a folder named claude.exe is not the command"
            # On PATH it is found there first, as before.
            onpath = d / "bin"
            onpath.mkdir()
            (onpath / "claude.exe").write_bytes(b"")
            os.environ["PATH"] = str(onpath)
            assert Path(real()).parent == onpath
        finally:
            os.environ["PATH"] = old_path


def _fake_venv(root: Path, dists=("fastmcp-3.4.4", "mcp-1.28.1", "pydantic-2.13.4",
                                  "openpyxl-3.1.5"), version="3.12.10") -> Path:
    """A venv laid out on disk the way python -m venv + pip leave it (empty
    files, no interpreter that runs). Returns its python.exe."""
    base = root / "Base Python"
    base.mkdir(parents=True, exist_ok=True)
    (base / "python.exe").write_bytes(b"")
    venv = root / ".venv"
    (venv / "Scripts").mkdir(parents=True, exist_ok=True)
    (venv / "Scripts" / "python.exe").write_bytes(b"")
    (venv / "pyvenv.cfg").write_text(f"home = {base}\ninclude-system-site-packages = false\n"
                                     f"version = {version}\n", encoding="utf-8")
    site = venv / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for dist in dists:
        (site / f"{dist}.dist-info").mkdir()
    return venv / "Scripts" / "python.exe"


def test_connect_claude_status_reads_the_disk():
    """--status decides server_ready from the files on disk, starting no
    process (the dialog waits on it): the venv python, the Python it was made
    from (pyvenv.cfg 'home'), and each distribution's metadata in
    site-packages, fastmcp 3 or newer. The real --status stays well under a
    second; --check stays the real proof."""
    import connect_claude as cc
    orig = cc.PYTHON
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        try:
            root = Path(tmp)
            cc.PYTHON = root / "none" / "python.exe"
            ok, why = cc.server_ready()
            assert not ok and "isn't set up yet" in why
            cc.PYTHON = _fake_venv(root / "good")
            assert cc.server_ready() == (True, ""), cc.server_ready()
            cc.PYTHON = _fake_venv(root / "slim", dists=("fastmcp_slim-3.4.4", "mcp-1.28.1",
                                                         "pydantic-2.13.4", "openpyxl-3.1.5"))
            ok, why = cc.server_ready()
            assert not ok and "missing (fastmcp)" in why, why
            cc.PYTHON = _fake_venv(root / "old", dists=("fastmcp-2.14.0", "mcp-1.28.1",
                                                        "pydantic-2.13.4", "openpyxl-3.1.5"))
            ok, why = cc.server_ready()
            assert not ok and "fastmcp 3 or newer" in why, why
            cc.PYTHON = _fake_venv(root / "noxl", dists=("fastmcp-3.4.4", "MCP-1.28.1", "pydantic-2.13.4"))
            ok, why = cc.server_ready()
            assert not ok and "missing (openpyxl)" in why, why
            cc.PYTHON = _fake_venv(root / "gone")
            (root / "gone" / "Base Python" / "python.exe").unlink()
            ok, why = cc.server_ready()
            assert not ok and "is gone" in why, why
            cc.PYTHON = _fake_venv(root / "py39", version="3.9.13")
            ok, why = cc.server_ready()
            assert not ok and "older than Python 3.10" in why, why
        finally:
            cc.PYTHON = orig
    if cc.PYTHON.exists():
        t0 = time.perf_counter()
        s = cc.status()
        took = time.perf_counter() - t0
        print(f"      (status() on the real venv: {took * 1000:.0f} ms, server_ready {s['server_ready']})")
        assert took < 1.5, f"--status took {took:.2f} s"
        assert set(s) == {"server_ready", "problem", "ahk_found", "desktop", "code"}


def _server_tool_count() -> int:
    import ast
    src = (REAL_ROOT / "mcp" / "server.py").read_text(encoding="utf-8")
    n = 0
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(target, ast.Attribute) and target.attr == "tool" \
                        and isinstance(target.value, ast.Name) and target.value.id == "mcp":
                    n += 1
    return n


def test_connect_claude_check_starts_the_real_server():
    """--check starts exactly the registered command (this folder's venv
    python + server.py) on stdio pipes and does initialize ->
    notifications/initialized -> tools/list: the real server answers with
    every tool. A server that dies names its last stderr line; one that
    never answers is ended, whole tree, at the bound."""
    import connect_claude as cc
    if not cc.PYTHON.exists():
        print("      (skipped: mcp\\.venv isn't set up)")
        return
    res = cc.check()
    assert res["ok"] and res["error"] == "", res
    assert res["tools"] == _server_tool_count(), (res, _server_tool_count())
    assert 0 < res["seconds"] < cc.CHECK_TIMEOUT_S
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        dies = Path(tmp) / "dies.py"
        dies.write_text("import sys\nsys.stderr.write('ImportError: no fastmcp here\\n')\nsys.exit(1)\n",
                        encoding="utf-8")
        pidfile = Path(tmp) / "pids.txt"
        hangs = Path(tmp) / "hangs.py"
        hangs.write_text(
            "import subprocess, sys, time\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            f"open({str(pidfile)!r}, 'w').write(f'{{c.pid}}')\n"
            "sys.stdin = None\ntime.sleep(120)\n", encoding="utf-8")
        orig = cc.SERVER
        try:
            cc.SERVER = dies
            res = cc.check()
            assert not res["ok"] and "no fastmcp here" in res["error"], res
            cc.SERVER = hangs
            t0 = time.monotonic()
            res = cc.check(timeout_s=4)
            assert not res["ok"] and "didn't answer within 4 s" in res["error"], res
            assert time.monotonic() - t0 < 25, "the bound wasn't kept"
        finally:
            cc.SERVER = orig
        grandchild = int(pidfile.read_text())
        deadline = time.time() + 10
        while time.time() < deadline and vk._pid_image(grandchild):
            time.sleep(0.2)
        assert not vk._pid_image(grandchild), "the server's child outlived the check"


def test_connect_claude_ahk_lookup_matches_the_writer():
    """--status's ahk_found uses the same AutoHotkey lookup as
    voicekit_writer.AHK_EXE, repeated in connect_claude.py so that script
    stays standard-library only."""
    import connect_claude as cc
    assert cc.ahk_exe() == vk.AHK_EXE or os.environ.get("VOICEKIT_AHK"), (cc.ahk_exe(), vk.AHK_EXE)
    old = os.environ.get("VOICEKIT_AHK")
    os.environ["VOICEKIT_AHK"] = r"C:\Tools\AutoHotkey64.exe"
    try:
        assert cc.ahk_exe() == r"C:\Tools\AutoHotkey64.exe"
    finally:
        if old is None:
            os.environ.pop("VOICEKIT_AHK", None)
        else:
            os.environ["VOICEKIT_AHK"] = old


def _pip_line(text: str) -> str:
    m = re.search(r"-m pip install ([^\r\n>]*)", text)
    assert m, "no pip install line"
    return m.group(1).strip()


def test_setup_installs_the_tested_set():
    """requirements.txt no longer admits fastmcp 2 (its sync tools run on the
    event loop: cancelling and concurrent calls stop working) and bounds the
    mcp SDK the cancel patch was verified on; constraints.txt pins the tested
    versions of what the server's behaviour depends on - unconditionally only
    pure-Python packages (an exact pin of a compiled one has no ready-made
    package on a newer Python or on ARM64, and setup failed there), and
    pydantic/pydantic-core only up to a Python version; Setup-MCP.bat and
    the installer's refresh use the same pip line, and both retry once
    without the constraints; the batch files stay ASCII with CRLF; quiet
    mode's exit codes are all there; the installer says to restart Claude
    Desktop only when it is running this copy's server and something changed;
    and Uninstall.bat disconnects Claude (with any Python 3 when the folder's
    own can't run) before it deletes the folder."""
    from importlib import metadata
    mcp_dir = REAL_ROOT / "mcp"
    req = (mcp_dir / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"(?m)^fastmcp>=3\.4,<4$", req) and re.search(r"(?m)^mcp>=1\.\d+,<1\.\d+$", req), req
    pinned = re.findall(r"(?m)^([A-Za-z0-9_.\-]+)==([^\s;]+)[ \t]*(?:;(.*))?$",
                        (mcp_dir / "constraints.txt").read_text(encoding="utf-8"))
    norm = {re.sub(r"[-_.]+", "-", k).lower(): v for k, v, _ in pinned}
    markers = {re.sub(r"[-_.]+", "-", k).lower(): (m or "").strip() for k, _, m in pinned}
    for pkg in ("fastmcp", "fastmcp-slim", "mcp", "openpyxl"):
        assert pkg in norm and not markers[pkg], f"constraints.txt doesn't pin {pkg}"
    for pkg in ("pydantic", "pydantic-core"):
        assert pkg in norm and re.fullmatch(r'python_version\s*<\s*"3\.\d+"', markers[pkg]), \
            f"{pkg} must be pinned only up to a Python version: {markers.get(pkg)!r}"
    for pkg in ("cryptography", "rpds-py", "pyyaml", "pywin32", "cffi", "watchfiles"):
        assert pkg not in norm, f"{pkg} is compiled: an exact pin breaks setup on a newer Python or ARM64"
    try:
        from packaging.markers import Marker
    except ImportError:
        Marker = None
    for pkg, pin in norm.items():
        try:
            have = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            continue
        if markers[pkg] and (Marker is None or not Marker(markers[pkg]).evaluate()):
            continue
        assert have == pin, f"{pkg} {have} is installed but constraints.txt pins {pin}"
        if not markers[pkg]:
            compiled = [str(f) for f in (metadata.files(pkg) or []) if str(f).endswith(".pyd")]
            assert not compiled, f"{pkg} is pinned on every Python but isn't pure Python: {compiled}"
    assert int(norm["fastmcp"].split(".")[0]) == 3
    lo, hi = re.search(r"(?m)^mcp>=([\d.]+),<([\d.]+)$", req).groups()
    ver = tuple(int(x) for x in norm["mcp"].split("."))
    assert tuple(int(x) for x in lo.split(".")) <= ver < tuple(int(x) for x in hi.split("."))
    setup = (mcp_dir / "Setup-MCP.bat").read_bytes()
    installer = (REAL_ROOT / "build" / "Install-VoiceKit.cmd").read_bytes()
    uninstall = (REAL_ROOT / "Uninstall.bat").read_bytes()
    for name, raw in (("Setup-MCP.bat", setup), ("Install-VoiceKit.cmd", installer),
                      ("Uninstall.bat", uninstall)):
        raw.decode("ascii")
        assert b"\n" not in raw.replace(b"\r\n", b""), f"{name} must keep CRLF endings"
    setup_t, inst_t, un_t = (b.decode("ascii") for b in (setup, installer, uninstall))
    line = _pip_line(setup_t)
    assert line == _pip_line(inst_t), "the installer's refresh must use Setup-MCP.bat's pip line"
    assert "--upgrade" in line and "-r requirements.txt -c constraints.txt" in line
    for name, text in (("Setup-MCP.bat", setup_t), ("Install-VoiceKit.cmd", inst_t)):
        lines = [m.strip() for m in re.findall(r"-m pip install ([^\r\n>]*)", text)]
        assert lines == [line, line.replace(" -c constraints.txt", "")], \
            f"{name}: one install with the constraints, then one retry without: {lines}"
    for code in (10, 11, 12, 13, 14, 15, 16):
        assert f"exit /b {code}" in setup_t, f"Setup-MCP.bat never exits {code}"
        assert re.search(rf"(?m)^rem +{code} ", setup_t), f"Setup-MCP.bat's header doesn't explain {code}"
    assert "Likely cause: %PIPCAUSE%" in setup_t
    assert "connect_claude.py --check" in setup_t and "connect_claude.py --connect" in setup_t
    assert r'logs\mcp-setup.lock' in setup_t and r'logs\mcp-setup.lock' in inst_t, "one lock for both"
    lock_ps = [ln for ln in setup_t.splitlines() if ln.startswith("powershell") and "$env:LOCK" in ln]
    assert len(lock_ps) == 2 and lock_ps == [ln for ln in inst_t.splitlines()
                                             if ln.startswith("powershell") and "$env:LOCK" in ln], \
        "the installer must take and release the setup lock exactly as Setup-MCP.bat does"
    assert 'rmdir /s /q "%LOCK%"' in setup_t and 'rmdir /s /q "%LOCK%"' in inst_t
    assert "connect_claude.py --status --needs-restart" in inst_t and "findstr /r" not in inst_t, \
        "the restart advice asks connect_claude.py for an exit code, never matches its JSON text"
    restart = [ln for ln in inst_t.splitlines() if "Restart Claude Desktop" in ln]
    assert len(restart) == 1 and restart[0].startswith("if defined DRESTART echo"), restart
    assert "Quit Claude Desktop" not in inst_t.split("\r\n:mcpfail\r\n", 1)[1].split("\r\n:mcpbusy\r\n", 1)[0], \
        "a failure that isn't a locked file must not blame Claude Desktop"
    assert un_t.index("call :disconnect") < un_t.index("rmdir /s /q \"%HERE%\"")
    assert '%* "%HERE%\\mcp\\connect_claude.py" --remove' in un_t
    assert "call :disconnect py -3" in un_t and "call :disconnect python" in un_t
    assert "claude mcp remove voicekit --scope user" in un_t, "what to do when nothing could run it"
    assert "click Connect Claude" in inst_t


def _pid_alive(pid: int) -> bool:
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x101000, False, pid)        # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0x102   # WAIT_TIMEOUT: still running
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _start_ticks(pid: int) -> str:
    """A process's start time the way Setup-MCP.bat's lock records it."""
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-Process -Id {pid}).StartTime.ToUniversalTime().Ticks"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    assert r.stdout.strip().isdigit(), (r.stdout, r.stderr)
    return r.stdout.strip()


def test_setup_mcp_quiet_exit_codes():
    """`Setup-MCP.bat quiet` run for real on a COPY in a temp folder whose
    name has a space and an '&': empty requirements, and a stub
    connect_claude.py whose --check / --connect exit codes are set per run;
    pip never reaches the network (PIP_NO_INDEX). It never pauses, writes
    everything to <root>\\logs\\mcp-setup.log, and exits 0 / 13 / 14 (no
    Claude app) / 15 (connecting failed) / 16 (another setup holds the lock,
    which a stale one doesn't: its owner has ended, or it has no owner file
    and is 25 minutes old - a live owner's lock is never taken); the lock
    names its owner and is always removed. A working venv is
    used without looking for a base Python (none on PATH); a failed install
    is retried without the constraints, and one that still fails exits 12
    with a 'Likely cause:' line, a 'python' cause making the next run look
    for a better Python and rebuild; a venv whose base Python is gone is
    rebuilt. Then the installer's refresh block is lifted and run against
    the same copy: the restart advice only when Claude Desktop runs this
    copy's server and something changed; the lock is respected."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp) / "Voice Kit & Co"
        mcp_dir = root / "mcp"
        mcp_dir.mkdir(parents=True)
        shutil.copyfile(REAL_ROOT / "mcp" / "Setup-MCP.bat", mcp_dir / "Setup-MCP.bat")
        req, cons = mcp_dir / "requirements.txt", mcp_dir / "constraints.txt"
        req.write_text("# nothing to install\n", encoding="ascii")
        cons.write_text("", encoding="ascii")
        # The stub's exit code comes from VK_STUB_<its last flag>; with
        # VK_STUB_SHOWLOCK it also prints the setup lock's owner file.
        (mcp_dir / "connect_claude.py").write_text(
            "import os, sys\n"
            "flag = sys.argv[-1][2:].replace('-', '_') if len(sys.argv) > 1 else 'none'\n"
            "print(f'stub {flag}')\n"
            "if os.environ.get('VK_STUB_SHOWLOCK'):\n"
            "    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'logs',\n"
            "                     'mcp-setup.lock', 'owner')\n"
            "    print('owner=' + (open(p).read().strip() if os.path.exists(p) else 'none'))\n"
            "sys.exit(int(os.environ.get('VK_STUB_' + flag.upper(), '0')))\n",
            encoding="utf-8")
        log = root / "logs" / "mcp-setup.log"
        lock = root / "logs" / "mcp-setup.lock"
        base_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("VK_STUB")}
        base_env["PIP_NO_INDEX"] = "1"

        def run(**env):
            e = dict(base_env, **env)
            r = subprocess.run(f'cmd.exe /d /s /c ""{mcp_dir / "Setup-MCP.bat"}" quiet"',
                               capture_output=True, text=True, env=e, stdin=subprocess.DEVNULL,
                               timeout=240)
            assert r.stdout.strip() == "", f"quiet mode printed: {r.stdout!r}"
            text = log.read_text(encoding="mbcs", errors="replace") if log.exists() else ""
            if r.returncode != 16:
                assert not lock.exists(), f"exit {r.returncode} left the lock behind"
            return r.returncode, text

        rc, text = run()
        if rc == 10:
            print("      (skipped: no Python 3.10+ that Setup-MCP.bat can find on PATH)")
            return
        assert rc == 0, (rc, text)
        assert "stub check" in text and "stub connect" in text, text
        assert (mcp_dir / ".venv" / "Scripts" / "python.exe").is_file()
        rc, text = run(VK_STUB_CHECK="1")
        assert rc == 13 and "stub connect" not in text, (rc, text)
        rc, text = run(VK_STUB_CONNECT="2")
        assert rc == 14, (rc, text)
        rc, text = run(VK_STUB_CONNECT="1")
        assert rc == 15, (rc, text)
        # The venv works, so no base Python is needed: none on PATH, none
        # where the installers put one (a window opened before the install).
        empty = Path(tmp) / "empty"
        empty.mkdir()
        sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        # (os.environ's keys are upper case here; a mixed-case key would be a second entry)
        rc, text = run(PATH=sysdir, LOCALAPPDATA=str(empty), PROGRAMFILES=str(empty))
        assert rc == 0 and "Using the existing Python environment" in text, (rc, text)
        assert "Looking for Python" not in text, text
        # The lock names its owner (the setup's cmd.exe: id and start time),
        # which has ended once the setup has.
        rc, text = run(VK_STUB_SHOWLOCK="1")
        own = re.search(r"owner=(\d+) (\d+)", text)
        assert rc == 0 and own, (rc, text)
        assert own.group(1) != str(os.getpid()) and not _pid_alive(int(own.group(1))), own.group(0)
        # Another setup holds the lock: 16, nothing touched. A lock with no
        # owner file (an older VoiceKit's, or one being made this instant)
        # is stale only after 25 minutes.
        lock.mkdir()
        before = log.read_bytes()
        rc, _ = run()
        assert rc == 16 and lock.is_dir() and log.read_bytes() == before, rc
        old = time.time() - 3600
        os.utime(lock, (old, old))
        rc, text = run()
        assert rc == 0 and not lock.exists(), (rc, text)
        # A lock whose owner still runs is never taken, however old it is.
        live = f"{os.getpid()} {_start_ticks(os.getpid())}"
        lock.mkdir()
        (lock / "owner").write_text(live, encoding="ascii")
        os.utime(lock, (old, old))
        rc, _ = run()
        assert rc == 16 and (lock / "owner").read_text(encoding="ascii") == live, rc
        # Its owner has ended (a setup stopped by the dialog's time limit, a
        # window closed mid-way), or the id now belongs to another process
        # (the start time differs): taken over at once.
        gone = subprocess.Popen(["cmd", "/d", "/c", "exit"], stdin=subprocess.DEVNULL)
        gone.wait()
        for owner in (f"{gone.pid} 1", f"{os.getpid()} 1"):
            shutil.rmtree(lock, ignore_errors=True)
            lock.mkdir()
            (lock / "owner").write_text(owner, encoding="ascii")
            rc, text = run()
            assert rc == 0 and not lock.exists(), (owner, rc, text)
            assert not list(lock.parent.glob("mcp-setup.lock.stale-*")), "a stale lock was left renamed"
        # The tested versions can't be installed: retried without them.
        cons.write_text("this is not a requirement ===\n", encoding="ascii")
        rc, text = run()
        assert rc == 0 and "trying again with the newest versions" in text, (rc, text)
        assert text.count("Installing the tested versions") == 1, text
        # Still failing: 12, with the cause, and a 'python' cause makes the
        # next run look for a better Python and rebuild the venv.
        req.write_text("zebra-holdings-no-such-package==1.0\n", encoding="ascii")
        rc, text = run()
        assert rc == 12 and "Likely cause: python - " in text, (rc, text)
        assert (mcp_dir / ".venv" / "voicekit-rebuild").exists()
        req.write_text("# nothing to install\n", encoding="ascii")
        cons.write_text("", encoding="ascii")
        rc, text = run()
        assert rc == 0 and "Looking for Python" in text and "rebuilding" in text, (rc, text)
        assert not (mcp_dir / ".venv" / "voicekit-rebuild").exists()
        cfg = mcp_dir / ".venv" / "pyvenv.cfg"
        cfg.write_text(re.sub(r"(?m)^home = .*$", r"home = C:\\NoSuchPython",
                              cfg.read_text(encoding="utf-8")), encoding="utf-8")
        rc, text = run()
        assert rc == 0 and "broken" in text, (rc, text)

        # The installer's refresh, lifted, on this copy (TARGET = root).
        inst = (REAL_ROOT / "build" / "Install-VoiceKit.cmd").read_text(encoding="ascii")
        m = re.search(r'(?ms)^if not exist "%TARGET%\\mcp\\\.venv\\Scripts\\python\.exe" goto :mcpdone\r?$'
                      r'.*?^:mcpdone\r?$', inst)
        assert m, "the installer's refresh block wasn't found"
        wrapper = Path(tmp) / "refresh.cmd"
        wrapper.write_bytes(("@echo off\r\nsetlocal enableextensions\r\n"
                             f'set "TARGET={root}"\r\n'
                             + m.group(0).replace("\r\n", "\n").replace("\n", "\r\n")
                             + "\r\nexit /b 0\r\n").encode("ascii"))

        def refresh(**env):
            r = subprocess.run(["cmd", "/d", "/c", str(wrapper)], capture_output=True, text=True,
                               env=dict(base_env, **env), stdin=subprocess.DEVNULL, timeout=240)
            assert not lock.exists(), "the refresh left the lock behind"
            return r.stdout

        # connect_claude.py --status --needs-restart: exit 0 = Claude Desktop
        # is connected to this copy and running.
        running, stopped = {"VK_STUB_NEEDS_RESTART": "0"}, {"VK_STUB_NEEDS_RESTART": "1"}
        out = refresh(**running)
        assert "Updating the Claude connection" in out and "Restart" not in out, out
        out = refresh(**running, MCPNEW="1")
        assert "Restart Claude Desktop" in out, out
        out = refresh(**stopped, MCPNEW="1")
        assert "Restart" not in out, out
        cons.write_text("this is not a requirement ===\n", encoding="ascii")
        out = refresh(**running)
        assert "couldn't be updated" not in out, out
        assert "trying again without constraints.txt" in log.read_text(encoding="mbcs", errors="replace")
        req.write_text("zebra-holdings-no-such-package==1.0\n", encoding="ascii")
        out = refresh()
        assert "couldn't be updated" in out and "Quit Claude Desktop" not in out, out
        req.write_text("# nothing to install\n", encoding="ascii")
        lock.mkdir()
        try:
            r = subprocess.run(["cmd", "/d", "/c", str(wrapper)], capture_output=True, text=True,
                               env=base_env, stdin=subprocess.DEVNULL, timeout=60)
            assert "being set up right now" in r.stdout and lock.is_dir(), r.stdout
            # A setup that has ended doesn't stop the refresh.
            (lock / "owner").write_text(f"{gone.pid} 1", encoding="ascii")
            out = refresh()
            assert "Updating the Claude connection" in out and "being set up" not in out, out
        finally:
            shutil.rmtree(lock, ignore_errors=True)


def test_uninstall_disconnects_with_any_python():
    """Uninstall.bat's disconnect, lifted and run against a throwaway folder
    with a stub connect_claude.py: when the folder's own venv python can't
    run (the Python it was made from is gone: the launcher exits 103), it
    disconnects with another Python 3; a failed removal says so; and when no
    Python can run it, it says Claude may still list VoiceKit and how to
    remove it there. It waits for a key before the folder is deleted."""
    import sys
    text = (REAL_ROOT / "Uninstall.bat").read_text(encoding="ascii")
    main = re.search(r'(?ms)^if not exist "%HERE%\\mcp\\connect_claude\.py" goto :unregistered\r?$'
                     r'.*?^:unregistered\r?$', text)
    sub = re.search(r"(?ms)^:disconnect\r?$.*?^exit /b 0\r?$", text)
    assert main and sub, "Uninstall.bat's disconnect wasn't found"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        here = Path(tmp) / "Voice Kit & Co"
        scripts = here / "mcp" / ".venv" / "Scripts"
        scripts.mkdir(parents=True)
        launcher = Path(sys.executable)
        if (launcher.parent.parent / "pyvenv.cfg").is_file():
            shutil.copyfile(launcher, scripts / "python.exe")      # the venv launcher itself
            (scripts.parent / "pyvenv.cfg").write_text("home = C:\\NoSuchPython\n"
                                                       "include-system-site-packages = false\n",
                                                       encoding="ascii")
        (here / "mcp" / "connect_claude.py").write_text(
            "import os, sys\nprint('stub', ' '.join(sys.argv[1:]))\n"
            "sys.exit(int(os.environ.get('VK_STUB_REMOVE', '0')))\n", encoding="ascii")
        wrapper = Path(tmp) / "disconnect.cmd"
        body = (main.group(0) + "\r\necho END\r\nexit /b 0\r\n" + sub.group(0))
        wrapper.write_bytes(("@echo off\r\nsetlocal enableextensions\r\n"
                             f'set "HERE={here}"\r\n'
                             + body.replace("\r\n", "\n").replace("\n", "\r\n")).encode("ascii"))
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("VK_STUB")}
        base_dir = Path(sys.base_prefix)

        def run(**extra):
            r = subprocess.run(["cmd", "/d", "/c", str(wrapper)], input="\r\n\r\n", capture_output=True,
                               text=True, env=dict(env, **extra), timeout=120)
            assert "END" in r.stdout, r.stdout
            return r.stdout

        sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        # Only a base Python on PATH (as 'python'): the broken venv is skipped.
        out = run(PATH=f"{sysdir};{base_dir}")
        assert "stub --remove" in out and "No Python could run" not in out, out
        assert "Press any key" in out, "the result must stay on screen before the delete"
        out = run(PATH=f"{sysdir};{base_dir}", VK_STUB_REMOVE="1")
        assert "couldn't be disconnected" in out, out
        out = run(PATH=sysdir)
        assert "stub" not in out and "No Python could run" in out, out
        assert "claude mcp remove voicekit --scope user" in out and "Edit Config" in out, out


def test_tool_names_refused_and_delete_protection_is_for_the_tool():
    """Delete protection is for the tool's script in macros\\ (lib\\_Common.ahk
    DeleteMacroArtifacts / DeleteWorkflowArtifacts): a hotkey module named
    Sort Files is the user's own and deletes; a workflow named like a tool
    loses its own steps and loop entry while the tool, its entry and its
    companion hotkey stay. And no new launch macro, AI action or workflow
    may take a tool's name, whether or not the tool's file is there (the
    next upgrade copies the tool over it)."""
    with _sandbox() as d:
        for name in ("Sort Files", "SORT FILES", "split pages"):
            for make in (lambda n: vk.create_workflow(n, [["wait", "100", "", ""]]),
                         lambda n: vk.create_launch_macro(n, opens="notepad.exe"),
                         lambda n: vk.create_ai_action(n, "Fix the grammar.")):
                try:
                    make(name)
                    assert False, f"{name!r} must be refused (no tool file in the sandbox)"
                except vk.VoiceKitError as e:
                    assert "is the name of one of VoiceKit's own tools" in str(e), e
        assert not list((d / "macros").iterdir()) and not list((d / "workflows").iterdir())
        assert not list((d / "startmenu").iterdir())
        # A hotkey module of that name is the user's and can be deleted.
        hk = d / "hotkeys"
        (hk / "SortFiles.ahk").write_text("; the user's module\n", encoding="utf-8")
        (hk / "_index.ahk").write_text(
            '#Requires AutoHotkey v2.0\n#Include "%A_ScriptDir%\\hotkeys\\SortFiles.ahk"\n',
            encoding="utf-8")
        (d / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+A|sort files|hotkeys\\SortFiles.ahk|2026-11-11\n", encoding="utf-8")
        vk.delete_automation("Sort Files", "hotkey_module")
        assert not (hk / "SortFiles.ahk").exists()
        assert "SortFiles" not in (d / "bridge-map.txt").read_text(encoding="utf-8")
        # A workflow of that name: its own files go, the tool stays.
        tool = d / "macros" / "SortFiles.ahk"
        tool.write_text("; the tool\n", encoding="utf-8")
        (d / "workflows" / "SortFiles.steps.txt").write_text("; wf\nwait|100||\n", encoding="utf-8")
        (d / "workflows" / "SortFiles.inputs.csv").write_text("x\n", encoding="utf-8")
        sm = d / "startmenu"
        (sm / "Sort Files.lnk").write_bytes(b"x")
        (sm / "loop Sort Files.lnk").write_bytes(b"x")
        got = vk.delete_automation("SORT FILES", "workflow")
        assert tool.exists() and (sm / "Sort Files.lnk").exists(), got
        assert not (d / "workflows" / "SortFiles.steps.txt").exists()
        assert not (d / "workflows" / "SortFiles.inputs.csv").exists()
        assert not (sm / "loop Sort Files.lnk").exists(), got
        try:
            vk.delete_automation("Sort Files", "workflow")
            assert False, "no workflow is left to delete"
        except vk.VoiceKitError as e:
            assert "No workflow named" in str(e), e
        assert tool.exists() and (sm / "Sort Files.lnk").exists()
        for t in ("launch_macro", "ai_action"):
            try:
                vk.delete_automation("Sort Files", t)
                assert False, f"the tool must not be deleted as {t}"
            except vk.VoiceKitError as e:
                assert "part of VoiceKit itself" in str(e), e
        assert tool.exists()


def test_new_workflow_refuses_a_taken_loop_entry():
    """Creating workflow 'Smith' makes 'loop Smith.lnk'. When that entry
    already exists for something else, a NEW workflow is refused and nothing
    changes (it used to be overwritten, so 'open loop smith' quietly ran the
    new workflow). A replace keeps its own loop entry as before.
    NewAutomation.ahk NewWorkflowFiles refuses the same
    (tests\\newautomation-cards-selftest.ahk)."""
    with _sandbox(libs=tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))) as d:
        sm = d / "startmenu"
        (sm / "loop Smith.lnk").write_bytes(b"x")
        try:
            vk.create_workflow("Smith", [["wait", "100", "", ""]])
            assert False, "a taken loop entry must be refused"
        except vk.VoiceKitError as e:
            assert '"open loop Smith" is already taken' in str(e), e
        assert (sm / "loop Smith.lnk").read_bytes() == b"x"
        assert not (d / "workflows" / "Smith.steps.txt").exists() and not (d / "macros" / "Smith.ahk").exists()
        assert not (sm / "Smith.lnk").exists()
        got = vk.create_workflow("James", [["wait", "100", "", ""]])
        again = vk.create_workflow("James", [["wait", "200", "", ""]])
        assert again.get("replaced") and "replaced" not in got and \
            (sm / "loop James.lnk").exists(), (got, again)


def _shortcut_fields(lnk: Path, root: Path) -> tuple:
    """(target, arguments, working dir) of a .lnk, with the VoiceKit root
    written as <root> so two sandboxes compare equal."""
    r = vk._run_powershell(
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + vk._ps_quote(str(lnk)) + ");"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$s.TargetPath; $s.Arguments; $s.WorkingDirectory")
    lines = r.stdout.splitlines()
    return tuple(ln.replace(str(root), "<root>") for ln in lines[:3])


def test_new_workflow_files_match_the_writer():
    """New Automation's Rename Selected Files card writes its workflow with
    NewWorkflowFiles (macros\\NewAutomation.ahk). Lifted into a child and run
    against a sandbox root, it must leave what create_workflow leaves for the
    same name, steps and date: the steps file and the stub byte for byte, the
    two Start Menu entries pointing the same way, and the same created.log
    line. A text step with a pipe, a percent sign and a line break rides along
    to prove the encoding agrees too."""
    date = "2031-02-03"
    phrase = "Zebra Holdings Rename 9"
    steps = [("renamefile", "{{selected_file}}", "{{date}} {{Client}} 100% %7C {{file_name}}", ""),
             ("text", "a|b%c\nsecond line", "", "")]
    src = (REAL_ROOT / "macros" / "NewAutomation.ahk").read_text(encoding="utf-8-sig")
    m = re.search(r"(?ms)^NewWorkflowFiles\(.*?^\}", src)
    assert m, "NewWorkflowFiles wasn't found in NewAutomation.ahk"
    libs = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))
    with _sandbox(libs=libs) as d:
        ahk_root, ahk_sm = d / "ahk-root", d / "ahk-startmenu"
        for sub in ("macros", "workflows", "logs", "lib"):
            (ahk_root / sub).mkdir(parents=True)
        for lib in libs:
            shutil.copyfile(REAL_ROOT / "lib" / lib, ahk_root / "lib" / lib)
        cases, out = d / "nwf-cases.txt", d / "nwf-out.txt"
        cases.write_bytes("\x1e".join([phrase, vk.to_base(phrase), date] +
                                      ["\x1f".join(s) for s in steps]).encode("utf-8"))
        child = d / "nwf-probe.ahk"
        child.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n#NoTrayIcon\n"
            f'#Include "{ahk_root / "lib" / "_Common.ahk"}"\n'
            f'#Include "{ahk_root / "lib" / "Workflow.ahk"}"\n'
            + m.group(0) + "\n"
            "VoiceMacrosDir(A_Args[3])\n"
            'recs := StrSplit(FileRead(A_Args[1], "UTF-8"), Chr(0x1E))\n'
            "steps := []\n"
            "loop recs.Length - 3 {\n"
            "    f := StrSplit(recs[A_Index + 3], Chr(0x1F))\n"
            "    steps.Push([f[1], f[2], f[3], f[4]])\n"
            "}\n"
            "ok := NewWorkflowFiles(A_Args[2], recs[2], recs[1], steps, &err, recs[3])\n"
            'h := FileOpen(A_Args[4], "w", "UTF-8-RAW"), h.Write(ok ? "OK" : "ERR|" err), h.Close()\n'
            "ExitApp(0)\n", encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(child), str(cases), str(ahk_root),
                            str(ahk_sm), str(out)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        assert out.read_text(encoding="utf-8") == "OK", out.read_text(encoding="utf-8")
        with _patched(_today=lambda: date):
            got = vk.create_workflow(phrase, [list(s) for s in steps])
        base = vk.to_base(phrase)
        disp = vk.space_out(base)
        for rel in (f"workflows\\{base}.steps.txt", f"macros\\{base}.ahk"):
            a, p = (ahk_root / rel).read_bytes(), (d / rel).read_bytes()
            assert a == p, f"{rel} differs:\n--- AHK ---\n{a!r}\n--- Python ---\n{p!r}"
            assert a.startswith(b"\xef\xbb\xbf") and b"\r" not in a, rel
        for name in (f"{disp}.lnk", f"loop {disp}.lnk"):
            a = _shortcut_fields(ahk_sm / name, ahk_root)
            p = _shortcut_fields(Path(vk.VOICE_MACROS) / name, d)
            assert a == p and len(a) == 3 and a[0], (name, a, p)
        strip = lambda f: [ln.split(" | ", 1)[1] for ln in
                           f.read_text(encoding="utf-8-sig").splitlines() if " | " in ln]
        assert strip(ahk_root / "logs" / "created.log") == strip(d / "logs" / "created.log") \
            == [f"workflow | {phrase} | workflows\\{base}.steps.txt"]
        assert got["voice_phrase"] == f"open {disp}"


def test_snippet_abbrev_backtick_is_refused():
    """A backtick is AHK's escape character: ':*:ab`::hi' is 'Invalid hotkey',
    and the preflight would then park Snippets.ahk — every snippet the user
    has. Refused up front, like lib\\_Common.ahk SnippetValidate does."""
    with _sandbox() as d:
        snip = d / "hotkeys" / "Snippets.ahk"
        snip.write_text("#Requires AutoHotkey v2.0\n:*:/keep::kept\n", encoding="utf-8")
        before = snip.read_bytes()
        for bad in ("ab`c", "`x", "a:b"):
            try:
                vk.create_snippet(bad, "hello")
                assert False, f"abbreviation {bad!r} must be refused"
            except vk.VoiceKitError as e:
                assert "backtick" in str(e) or "colon" in str(e), e
        assert snip.read_bytes() == before, "a refused snippet must not touch the file"


def test_delete_module_takes_its_status_and_stop_files():
    """Deleting a hotkey module takes its body-status line and any pending stop
    flag with it (lib\\_Common.ahk DeleteHotkeyModuleArtifacts does the same):
    a module later given the same name must not show the old one's progress."""
    with _sandbox() as d:
        hk = d / "hotkeys"
        (hk / "StatusProbeZz.ahk").write_text("statusProbe := 1\n", encoding="utf-8")
        (hk / "_index.ahk").write_text(
            '#Requires AutoHotkey v2.0\n#Include "%A_ScriptDir%\\hotkeys\\StatusProbeZz.ahk"\n',
            encoding="utf-8")
        (d / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+Q|status probe zz|hotkeys\\StatusProbeZz.ahk|2026-09-30\n",
            encoding="utf-8")
        status = d / "logs" / "body-status-StatusProbeZz.txt"
        stop = d / "logs" / "body-stop-StatusProbeZz.flag"
        other = d / "logs" / "body-status-StatusProbeZzOther.txt"
        for f in (status, stop, other):
            f.write_text("20260930000000|766 done\n", encoding="utf-8")
        got = vk.delete_automation("StatusProbeZz", "hotkey_module")
        assert not status.exists() and not stop.exists(), got
        assert other.exists(), "another module's status line must stay"
        # Short names, never full paths.
        assert "logs\\body-status-StatusProbeZz.txt" in got["removed"], got["removed"]
        assert "hotkeys\\StatusProbeZz.ahk" in got["removed"], got["removed"]
        assert not any(str(d).lower() in r.lower() for r in got["removed"]), got["removed"]


def test_snippet_guards_reject_before_writing():
    """The brace-block and duplicate guards fire before any file is touched
    (so these calls are safe in a conformance run)."""
    snip = vk.REPO_ROOT / "hotkeys" / "Snippets.ahk"
    before = snip.read_bytes() if snip.exists() else b""
    try:
        vk.create_snippet("/conformance_probe", "{")
        assert False, "a lone '{' expansion must be rejected"
    except vk.VoiceKitError:
        pass
    existing = vk.list_automations()["snippets"]
    if existing:
        for variant in (existing[0]["abbrev"], existing[0]["abbrev"].upper()):
            try:
                vk.create_snippet(variant, "dup")
                assert False, f"duplicate abbreviation must be rejected ({variant})"
            except vk.VoiceKitError:
                pass  # caseless like the GUI — hotstrings fire caselessly
    after = snip.read_bytes() if snip.exists() else b""
    assert before == after, "guards must not modify Snippets.ahk"


def test_wait_step_guard_matches_the_engine():
    """create_workflow accepts exactly the waits WfWaitMs accepts.

    A `wait` may be whole milliseconds or a range ("600-1400") the engine
    turns into Random(lo, hi). Both sides parse it independently, so the
    accepted set has to be pinned on the Python side too — a wait the writer
    lets through but the engine rejects fails halfway into a run instead of
    at create time. (The guard fires before any file is written, so these
    calls are safe in a conformance run.)"""
    for good in ("0", "1500", "600-1400", " 250 ", "600 - 1400"):
        assert vk.WAIT_MS_RE.match(good.strip()), f"should be accepted: {good!r}"
    for bad in ("", "soon", "1.5", "600-", "-600", "600-1400-2000", "1,500"):
        assert not vk.WAIT_MS_RE.match(bad.strip()), f"should be rejected: {bad!r}"
    for bad in ("soon", "", "1.5"):
        try:
            vk.create_workflow("Conformance Wait Probe Zz", [("wait", bad, "", "")])
            assert False, f"a wait of {bad!r} must be rejected"
        except vk.VoiceKitError as e:
            assert "wait" in str(e), e


def test_list_automations_is_compact_and_flags_unwired_modules():
    """A listing entry
    carries only what its name doesn't say — no file path, base only when it
    isn't the name without spaces, voice_phrase only where it isn't "open
    <name>" (one top-level note states the rule) — and a hotkey module whose
    file exists but isn't wired in says so instead of looking like a working
    one: not_loaded (not in hotkeys\\_index.ahk, or quarantined there) or
    unregistered (loads, but no bridge-map.txt line). read_hotkey_module
    says the same and how to wire it in again."""
    with _sandbox() as d:
        hk = d / "hotkeys"
        for stem in ("WiredZz", "LooseZz", "ParkedZz", "UnregZz"):
            (hk / f"{stem}.ahk").write_text(f"; {stem}\n", encoding="utf-8")
        (hk / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n"
            '#Include "%A_ScriptDir%\\hotkeys\\WiredZz.ahk"\n'
            '; #Include "%A_ScriptDir%\\hotkeys\\ParkedZz.ahk"   ; quarantined 2026-11-01\n'
            '#Include "%A_ScriptDir%\\hotkeys\\UnregZz.ahk"\n', encoding="utf-8")
        (d / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+Q|Wired Zz|hotkeys\\WiredZz.ahk|2026-11-01\n"
            "Ctrl+Alt+Shift+R|say parked|hotkeys\\ParkedZz.ahk|2026-11-01\n", encoding="utf-8")
        (d / "workflows" / "SmithFlowZz.steps.txt").write_text("; p\nwait|100||\n", encoding="utf-8")
        (d / "macros" / "SmithFlowZz.ahk").write_text(vk.workflow_stub("Smith Flow Zz", "SmithFlowZz"),
                                                      encoding="utf-8")
        (d / "macros" / "MadeByMcpZz.ahk").write_text(
            vk._launch_content("Made By Mcp Zz", 'TrayTip("x")'), encoding="utf-8")

        listing = vk.list_automations()
        assert 'open <name>' in listing["note"] and 'open loop <name>' in listing["note"], listing
        assert "not_loaded" in listing["note"], "an unwired module's flag is explained once"
        blob = json.dumps(listing)
        assert str(d).replace("\\", "\\\\") not in blob and '"file":' not in blob, \
            "no entry carries a file path"
        assert listing["workflows"] == [{"name": "Smith Flow Zz"}], listing["workflows"]
        made = next(e for e in listing["launch_macros"] if e["name"] == "Made By Mcp Zz")
        assert made == {"name": "Made By Mcp Zz", "kind": "raw_script"}, \
            f"a generated header is no description: {made}"
        mods = {e["name"]: e for e in listing["hotkey_modules"]}
        assert mods["Wired Zz"] == {"name": "Wired Zz", "combo": "Ctrl+Alt+Shift+Q"}, mods
        assert mods["Loose Zz"]["not_loaded"] == "not in hotkeys\\_index.ahk", mods
        assert "quarantined" not in mods["Parked Zz"]["not_loaded"] and \
            "failed load" in mods["Parked Zz"]["not_loaded"], mods
        assert mods["Parked Zz"]["voice_phrase"] == "say parked", "a differing phrase is kept"
        assert "not_loaded" not in mods["Unreg Zz"] and \
            mods["Unreg Zz"]["unregistered"] == "no line in bridge-map.txt", mods

        loose = vk.read_hotkey_module("Loose Zz")
        assert loose["not_loaded"] == "not in hotkeys\\_index.ahk", loose
        assert "does nothing" in loose["note"] and "create_hotkey_module" in loose["note"], loose
        wired = vk.read_hotkey_module("Wired Zz")
        assert not {"not_loaded", "unregistered", "note", "base"} & set(wired), wired
        assert wired["bridge_key"] == "Ctrl+Alt+Shift+Q" and wired["name"] == "Wired Zz", wired
        unreg = vk.read_hotkey_module("Unreg Zz")
        assert unreg["unregistered"] and "does nothing" not in unreg["note"], unreg


def test_list_and_bridge_resolution():
    """list_automations categories exist; VoiceKit's tools are separated out;
    bridge entries resolve by phrase and by key letter."""
    listing = vk.list_automations()
    for k in ("workflows", "launch_macros", "ai_actions", "hotkey_modules",
              "snippets", "voicekit_tools"):
        assert k in listing, f"missing category {k}"
    tool_bases = {_lbase(t) for t in listing["voicekit_tools"]}
    if (vk.REPO_ROOT / "macros" / "VoiceKitHome.ahk").exists():
        assert "VoiceKitHome" in tool_bases
        home = next(t for t in listing["voicekit_tools"] if _lbase(t) == "VoiceKitHome")
        assert home["voice_phrase"] == "open voice kit"
    entries = vk.get_bridge_map()["entries"]
    if entries:
        e = entries[0]
        key = e["combo"].rsplit("+", 1)[-1]
        assert vk.resolve_bridge(e["phrase"])["combo"] == e["combo"]
        assert vk.resolve_bridge(key)["combo"] == e["combo"]
    try:
        vk.resolve_bridge("No Such Hotkey Exists Xyz")
        assert False, "unknown hotkey must raise"
    except vk.VoiceKitError:
        pass


def test_builtins_protected_from_delete():
    try:
        vk.delete_automation("Voice Kit Home", "launch_macro")
        assert False, "deleting a builtin must be refused"
    except vk.VoiceKitError as e:
        assert "part of VoiceKit" in str(e)


def test_tool_named_workflow_delete_keeps_the_tools_companion():
    """A legacy workflow saved under a tool's name shares the tool's base, so
    retiring 'its' companion hotkey would take the TOOL's shipped one
    (RecordMySteps.hotkey.ahk, ^!+W). AHK DeleteWorkflowArtifacts skips the
    retire for a tool, and so does the writer: the workflow's own steps go,
    the tool's companion hotkey stays."""
    with _sandbox() as d:
        comp = d / "hotkeys" / "RecordMySteps.hotkey.ahk"
        comp.write_text("; companion\n", encoding="utf-8")
        line = "Ctrl+Alt+Shift+W|open record my steps|hotkeys\\RecordMySteps.hotkey.ahk|2026-07-23"
        (d / "bridge-map.txt").write_text(f"; map\n{line}\n", encoding="utf-8")
        (d / "hotkeys" / "_index.ahk").write_text(
            '#Include "%A_ScriptDir%\\hotkeys\\RecordMySteps.hotkey.ahk"\n', encoding="utf-8")
        steps = d / "workflows" / "RecordMySteps.steps.txt"
        steps.write_text("wait|100||\n", encoding="utf-8")
        vk.delete_automation("Record My Steps", "workflow")
        assert not steps.exists(), "the workflow's own steps file goes"
        assert comp.exists() and line in (d / "bridge-map.txt").read_text(encoding="utf-8")
        assert "RecordMySteps.hotkey.ahk" in (d / "hotkeys" / "_index.ahk").read_text(
            encoding="utf-8"), "the companion's include must stay wired"


def test_delete_guards_are_nondestructive():
    """Every guard that protects against a bad delete fires BEFORE any file is
    touched (safe to exercise against the real repo)."""
    # Dynamic code-block snippet (/date ships in the repo): refuse, don't corrupt.
    snip = vk.REPO_ROOT / "hotkeys" / "Snippets.ahk"
    if snip.exists() and ":/date::" in snip.read_text(encoding="utf-8-sig"):
        before = snip.read_bytes()
        try:
            vk.delete_automation("/date", "snippet")
            assert False, "dynamic snippet delete must be refused"
        except vk.VoiceKitError as e:
            assert "code-block" in str(e)
        assert snip.read_bytes() == before, "guard must not modify Snippets.ahk"
    # Nonexistent names raise instead of reporting success.
    for typ in ("workflow", "hotkey_module"):
        try:
            vk.delete_automation("Never Existed Xyz Q", typ)
            assert False, f"{typ} delete of a nonexistent name must raise"
        except vk.VoiceKitError as e:
            assert "No " in str(e)
    # A non-workflow macro must not lose its .lnk to type='workflow'.
    listing = vk.list_automations()
    guardable = [e for e in listing["launch_macros"] + listing["ai_actions"]
                 if _lbase(e).lower() not in vk._DELETE_PROTECTED_LOWER]
    if guardable:
        try:
            vk.delete_automation(guardable[0]["name"], "workflow")
            assert False, "workflow delete must cross-guard non-workflow macros"
        except vk.VoiceKitError as e:
            assert "isn't a workflow" in str(e)


def test_fix_regressions_via_monkeypatch():
    """Regression tests for the reviewed fixes, isolated by monkeypatching."""
    # 1. run_automation refuses to relaunch a running Workflow Studio.
    orig_running = vk._ahk_script_running
    vk._ahk_script_running = lambda *a, **k: True
    try:
        vk.run_automation("Workflow Studio")
        assert False, "must refuse to clobber a running Studio"
    except vk.VoiceKitError as e:
        assert "already open" in str(e)
    finally:
        vk._ahk_script_running = orig_running
    # 2. resolve_bridge precedence: exact phrase beats an earlier key-letter hit.
    orig_map = vk.get_bridge_map
    vk.get_bridge_map = lambda: {"entries": [
        {"combo": "Ctrl+Alt+Shift+A", "phrase": "Toggle Timer",
         "file": "hotkeys\\ToggleTimer.ahk", "created": ""},
        {"combo": "Ctrl+Alt+Shift+B", "phrase": "A", "file": "hotkeys\\A.ahk", "created": ""},
    ], "free_keys": [], "reserved_keys": []}
    try:
        assert vk.resolve_bridge("A")["combo"] == "Ctrl+Alt+Shift+B", \
            "exact phrase must beat a coincidental key-letter match"
        assert vk.resolve_bridge("Toggle Timer")["combo"] == "Ctrl+Alt+Shift+A"
    finally:
        vk.get_bridge_map = orig_map
    # 3. press_hotkey rejects a malformed key before anything runs.
    orig_resolve = vk.resolve_bridge
    vk.resolve_bridge = lambda n: {"combo": 'Ctrl+Alt+Shift+a" "^!+c', "phrase": "x",
                                   "key": 'a" "^!+c', "module": "hotkeys\\X.ahk"}
    try:
        vk.press_hotkey("x")
        assert False, "malformed bridge key must be refused"
    except vk.VoiceKitError as e:
        assert "malformed" in str(e)
    finally:
        vk.resolve_bridge = orig_resolve
    # 4. 'loop <name>' resolves through run_automation (unknown -> clean error).
    try:
        vk.run_automation("loop no such workflow zz")
        assert False, "unknown loop target must raise"
    except vk.VoiceKitError as e:
        assert "to loop" in str(e)


def test_companion_hotkey_folds_into_listing_and_delete_cleans_up():
    """A companion hotkey (hotkeys\\<Base>.hotkey.ahk + _index + bridge-map
    lines, written by the home window's Hotkey button) must (a) appear as the
    automation's own "hotkey" field — never as a separate hotkey module, (b)
    count its key as used, and (c) be retired when the automation is deleted."""
    with _sandbox(reload=lambda: False) as d:
        base = "CompanionProbeZz"
        (Path(d) / "workflows" / f"{base}.steps.txt").write_text(
            "; probe\nwait|100||\n", encoding="utf-8")
        (Path(d) / "macros" / f"{base}.ahk").write_text(
            f";  {vk.STUDIO_MARKER}\n", encoding="utf-8")
        (Path(d) / "hotkeys" / f"{base}.hotkey.ahk").write_text(
            "#Requires AutoHotkey v2.0\n^!+K:: {\n}\n", encoding="utf-8")
        (Path(d) / "hotkeys" / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n"
            f'#Include "%A_ScriptDir%\\hotkeys\\{base}.hotkey.ahk"',
            encoding="utf-8")
        (Path(d) / "bridge-map.txt").write_text(
            f"Ctrl+Alt+Shift+K|open companion probe zz|hotkeys\\{base}.hotkey.ahk|2026-07-15\n",
            encoding="utf-8")

        listing = vk.list_automations()
        wf = next(w for w in listing["workflows"] if _lbase(w) == base)
        assert wf.get("hotkey") == "Ctrl+Alt+Shift+K", "companion must fold into its automation"
        assert all(not _lbase(h).lower().endswith(".hotkey")
                   for h in listing["hotkey_modules"]), \
            "companion must not be listed as a hotkey module of its own"
        assert "K" not in vk.get_bridge_map()["free_keys"], "companion key must count as used"

        vk.delete_automation("Companion Probe Zz", "workflow")
        assert not (Path(d) / "hotkeys" / f"{base}.hotkey.ahk").exists(), \
            "delete must remove the companion module"
        assert f"{base}.hotkey.ahk" not in (Path(d) / "hotkeys" / "_index.ahk").read_text(
            encoding="utf-8-sig"), "delete must unwire the companion from _index.ahk"
        assert f"{base}.hotkey.ahk" not in (Path(d) / "bridge-map.txt").read_text(
            encoding="utf-8-sig"), "delete must free the companion's bridge key"


def test_create_workflow_replace_reports_the_kept_companion_hotkey():
    """2026-10-12 feedback: a replace kept the companion hotkey but said
    nothing, so the caller ran list_automations to check. The result carries
    "hotkey" exactly as list_automations shows it (same fold), says it was
    kept, and leaves the companion's files and key alone; a workflow with no
    companion has no "hotkey" field (list_automations omits it too)."""
    with _sandbox(reload=lambda: False) as d, _patched(make_shortcut=lambda *a, **k: None,
                                                       validate_ahk=lambda *a, **k: (True, "")):
        plain = vk.create_workflow("No Companion Zz", [("wait", "100", "", "")])
        assert "hotkey" not in plain and "replaced" not in plain, plain

        base = "KeepComboZz"
        first = vk.create_workflow("Keep Combo Zz", [("wait", "100", "", "")])
        assert "replaced" not in first and "hotkey" not in first, first
        comp = d / "hotkeys" / f"{base}.hotkey.ahk"
        comp.write_text("#Requires AutoHotkey v2.0\n^!+V:: {\n}\n", encoding="utf-8")
        idx = (f'#Requires AutoHotkey v2.0\n'
               f'#Include "%A_ScriptDir%\\hotkeys\\{base}.hotkey.ahk"\n')
        bmap = f"Ctrl+Alt+Shift+V|open keep combo zz|hotkeys\\{base}.hotkey.ahk|2026-10-12\n"
        (d / "hotkeys" / "_index.ahk").write_text(idx, encoding="utf-8")
        (d / "bridge-map.txt").write_text(bmap, encoding="utf-8")

        again = vk.create_workflow("Keep Combo Zz", [("wait", "200", "", "")])
        assert again["replaced"] is True, again
        assert again.get("hotkey") == "Ctrl+Alt+Shift+V", again
        assert "Ctrl+Alt+Shift+V was kept" in again["note"], again["note"]
        listed = next(w for w in vk.list_automations()["workflows"] if _lbase(w) == base)
        assert listed.get("hotkey") == again["hotkey"], "create and list must agree"
        assert comp.exists(), "the companion module must survive a replace"
        assert (d / "hotkeys" / "_index.ahk").read_text(encoding="utf-8") == idx
        assert (d / "bridge-map.txt").read_text(encoding="utf-8") == bmap, \
            "a replace must keep the companion's bridge key"
        assert "wait|200" in (d / "workflows" / f"{base}.steps.txt").read_text(encoding="utf-8-sig")


def test_update_that_drops_the_include_names_the_line():
    """An update_hotkey_module that dropped the body's #Include of
    lib\\_Common.ahk while still calling VkResult() fails its load check on a
    'variable never assigned' warning that never says what went missing. The
    failure now ends with one sentence naming the dropped line, the file and
    the function, and the body is left as it was. Code that keeps the line,
    or no longer needs it, saves."""
    with _sandbox(reload=lambda: False) as d:
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        vk.create_hotkey_module("Include Check Zz", "VkResult(1)")
        body = d / vk._body_rel("IncludeCheckZz")
        before = body.read_bytes()
        inc = next(ln for ln in before.decode("utf-8-sig").splitlines()
                   if ln.lstrip().lower().startswith("#include"))
        _raises(lambda: vk.update_hotkey_module(
            "Include Check Zz", "#Requires AutoHotkey v2.0\nVkResult(1)\n"),
            "left exactly as it was", "VkResult() among them", "_Common.ahk",
            inc.strip(), "Put that line back (read_hotkey_module", exc=vk.VoiceKitError)
        assert body.read_bytes() == before
        # Calls only: the name in a comment or a string doesn't count.
        vk.update_hotkey_module("Include Check Zz",
                                '#Requires AutoHotkey v2.0\n; VkResult(1) used to be here\n'
                                'MsgBox("VkResult(2)")\n')
        vk.update_hotkey_module("Include Check Zz",
                                f"#Requires AutoHotkey v2.0\n{inc}\nVkResult(3)\n")
        # An edit that drops the line fails the same way, with the same sentence.
        _raises(lambda: vk.edit_hotkey_module("Include Check Zz", inc + "\n", ""),
                "VkResult() among them", "Put that line back", exc=vk.VoiceKitError)


# New macro code for a file that #Includes lib\_Common.ahk and calls Notify():
# every shape here loads, so a save never stops it, whatever it does with the
# include. The dropped-include sentence only ever joins a load check that failed.
_INC_LINE = '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"'
_INC_OLD = _INC_LINE + '\nNotify("hi")\n'
_INC_LOADS = {
    "own K&R": 'Notify(m) {\n    ToolTip(m)\n}\nNotify("hi")\n',
    "own Allman": 'Notify(m)\n{\n    ToolTip(m)\n}\nNotify("hi")\n',
    "own Allman, comment between": 'Notify(m)  ; shows it\n; explained here\n{\n    ToolTip(m)\n}\nNotify("hi")\n',
    "own Allman, blank line": 'Notify(m)\n\n{\n    ToolTip(m)\n}\nNotify("hi")\n',
    "own, signature over 2 lines": 'Notify(m,\n       t := 1) {\n    ToolTip(m)\n}\nNotify("hi")\n',
    "own fat arrow": 'Notify(m) => ToolTip(m)\nNotify("hi")\n',
    "own fat arrow, indented": '  Notify(m) => ToolTip(m)\nNotify("hi")\n',
    "nested function": 'Outer() {\n    Notify(m) {\n        ToolTip(m)\n    }\n    Notify("hi")\n}\nOuter()\n',
    "method call only": 'o := {}\no.Notify := (this, m) => ToolTip(m)\no.Notify("hi")\n',
    "class static method": 'class T {\n    static Notify(m) => ToolTip(m)\n}\nT.Notify("hi")\n',
    "string only": 'x := "Notify(1)"\nMsgBox(x)\n',
    "string with escaped quote": 'x := "say `"Notify(1)`" now"\nMsgBox(x)\n',
    "single-quoted string": "x := 'Notify(1)'\nMsgBox(x)\n",
    "line comment": 'MsgBox(1) ; Notify("hi")\n',
    "block comment": '/*\nNotify("hi")\n*/\nMsgBox(1)\n',
    "block comment, one line": '/* Notify("hi") */\nMsgBox(1)\n',
    "continuation section": 'x := "\n(\nNotify(1)\n)"\nMsgBox(x)\n',
    "continuation with options": 'x := "\n( LTrim Join`n\n    Notify(1)\n)"\nMsgBox(x)\n',
    "property / map key": 'o := {Notify: 1}\nm := Map("Notify", 2)\nMsgBox(o.Notify m["Notify"])\n',
    "include re-spelled relative": '#Include "..\\lib\\_Common.ahk"\nNotify("hi")\n',
    "include re-spelled A_LineFile": '#Include "%A_LineFile%\\..\\..\\lib\\_Common.ahk"\nNotify("hi")\n',
    "include unquoted": '#Include %A_ScriptDir%\\..\\lib\\_Common.ahk\nNotify("hi")\n',
    "include forward slashes": '#Include "%A_ScriptDir%/../lib/_Common.ahk"\nNotify("hi")\n',
    "include upper case path": '#Include "%A_ScriptDir%\\..\\LIB\\_COMMON.AHK"\nNotify("hi")\n',
    "include with comment": _INC_LINE + '  ; the library\nNotify("hi")\n',
    "include moved lower": 'Notify("hi")\n' + _INC_LINE + '\n',
    "folder include, then the file": '#Include "%A_ScriptDir%\\..\\lib"\n#Include _Common.ahk\nNotify("hi")\n',
    "library no longer called": 'MsgBox("plain")\n',
    "dynamic call by name": 'f := "Notify"\ntry %f%("hi")\n',
    "own def + apostrophe string": "Notify(m) {\n    ToolTip(m)\n}\nNotify(\"it's fine\")\n",
    "built-in Log": 'x := Log(10)\nMsgBox(x)\n',
}
# ...and these drop the include and still need it: each fails to load, and the
# failure names the dropped line.
_INC_BREAKS = {
    "top-level call": ('Notify("hi")\n', "Notify"),
    "call in a function": ('F() {\n    Notify("hi")\n}\nF()\n', "Notify"),
    "call in a hotkey": ('^!+F12::Notify("hi")\n', "Notify"),
    "call in an expression": ('x := 1\nEnsureDir(A_Temp) , x += 1\n', "EnsureDir"),
    "include misspelled": ('#Include "%A_ScriptDir%\\..\\lib\\_Commn.ahk"\nNotify("hi")\n', ""),
}


def test_dropped_include_never_blocks_code_that_loads():
    """No reading of the source decides whether a dropped #Include still
    matters: the load check does. Every valid shape — the function defined
    in the new code in any brace style or over two lines, a class's static
    method of the same name, a folder #Include followed by a relative one,
    the name only in a comment, a string or a continuation section, the
    include re-spelled or moved — saves; code that really lost the functions
    it calls fails to load, keeps the file's bytes, and is told which line
    went missing."""
    with _sandbox() as d:
        f = d / "macros" / "IncZz.ahk"
        for label, code in _INC_LOADS.items():
            f.write_text(_INC_OLD, encoding="utf-8")
            try:
                vk.update_macro("IncZz", code)
            except vk.VoiceKitError as e:
                raise AssertionError(f"{label}: valid code was not saved: {e}")
            assert f.read_text(encoding="utf-8-sig") == code, label
        for label, (code, fn) in _INC_BREAKS.items():
            f.write_text(_INC_OLD, encoding="utf-8")
            before = f.read_bytes()
            msg = _raises(lambda: vk.update_macro("IncZz", code),
                          "left exactly as it was", f"no longer has the line {_INC_LINE}",
                          "lib\\_Common.ahk defines", "Put that line back (read_macro_source",
                          exc=vk.VoiceKitError)
            if fn:
                assert f"({fn}() among them)" in msg, (label, msg)
            assert f.read_bytes() == before, label
        # A load failure with every include kept carries no such sentence.
        f.write_text(_INC_OLD, encoding="utf-8")
        msg = _raises(lambda: vk.update_macro("IncZz", _INC_LINE + "\nNotify(\n"),
                      exc=vk.VoiceKitError)
        assert "no longer has the line" not in msg, msg


def test_hotkey_module_replace_keeps_key_and_guards_reserved_names():
    """Re-creating a module REPLACES it (like create_workflow) instead of
    erroring — the asymmetry that used to force delete-then-recreate. The
    replace must keep the registered key (its Voice Access pairing is manual
    and can't be recreated), must not duplicate registry lines, and must
    un-quarantine a parked #Include. Reserved names stay refused."""
    with _sandbox(reload=lambda: False) as d:
        (Path(d) / "hotkeys" / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (Path(d) / "bridge-map.txt").write_text("; map\n", encoding="utf-8")

        first = vk.create_hotkey_module("Replace Probe Zz", 'MsgBox("one")')
        key = first["bridge_key"]
        assert "replaced" not in first
        assert first["voice_pairing"], "a new module must return pairing steps"

        second = vk.create_hotkey_module("Replace Probe Zz", 'MsgBox("two")')
        assert second["replaced"] is True, "re-creating must replace, not raise"
        assert second["bridge_key"] == key, \
            "a replace must keep the key — the Voice Access pairing is manual"
        assert 'MsgBox("one")' in vk.read_hotkey_module(
            "Replace Probe Zz", previous=True)["body"], \
            "the overwritten body must stay retrievable so a replace can be undone"
        assert 'MsgBox("two")' in (Path(d) / vk._body_rel("ReplaceProbeZz")).read_text(
            encoding="utf-8-sig"), "the new body must be on disk"
        assert "voice_pairing" not in second, "a replace needs no re-pairing"

        idx = (Path(d) / "hotkeys" / "_index.ahk").read_text(encoding="utf-8-sig")
        bmap = (Path(d) / "bridge-map.txt").read_text(encoding="utf-8-sig")
        assert idx.count("ReplaceProbeZz.ahk") == 1, "replace duplicated an #Include"
        assert bmap.count("ReplaceProbeZz.ahk") == 1, "replace duplicated a bridge-map line"

        # Deleting must leave the registry files byte-compatible with what
        # the AHK side writes: RemoveLinesContaining keeps the UTF-8 BOM.
        (Path(d) / "bridge-map.txt").write_bytes(
            b"\xef\xbb\xbf; map\nCtrl+Alt+Shift+Z|Other|hotkeys\\Other.ahk|2026-01-01\n")
        vk._remove_matching_lines(Path(d) / "bridge-map.txt",
                                  lambda ln: "Other.ahk" in ln)
        assert (Path(d) / "bridge-map.txt").read_bytes().startswith(b"\xef\xbb\xbf"), \
            "a delete must not strip the BOM the AHK side preserves"

        # A module parked by the load-failure quarantine comes back on when
        # it is re-created — that IS the "I fixed it" signal.
        vk._comment_out_include("hotkeys\\ReplaceProbeZz.ahk", "quarantined test")
        assert vk.index_modules()["quarantined"] == ["hotkeys\\ReplaceProbeZz.ahk"]
        third = vk.create_hotkey_module("Replace Probe Zz", 'MsgBox("three")')
        assert vk.index_modules()["active"] == ["hotkeys\\ReplaceProbeZz.ahk"], \
            "re-creating a quarantined module must switch its #Include back on"
        assert third["bridge_key"] == key
        assert (Path(d) / "hotkeys" / "_index.ahk").read_text(
            encoding="utf-8-sig").count("ReplaceProbeZz.ahk") == 1

        # "Snippets" is refused before anything is written — replacing it
        # would wipe every snippet the user has. (_index needs no guard:
        # clean_phrase strips the underscore, so that name is unreachable.)
        (Path(d) / "hotkeys" / "Snippets.ahk").write_text(
            ":*:/keepme::still here\n", encoding="utf-8")
        try:
            vk.create_hotkey_module("Snippets", 'MsgBox("clobber")')
            assert False, "'Snippets' must be refused as a module name"
        except vk.VoiceKitError as e:
            assert "VoiceKit's own files" in str(e)
        assert "/keepme" in (Path(d) / "hotkeys" / "Snippets.ahk").read_text(
            encoding="utf-8-sig"), "the guard must not touch Snippets.ahk"
        assert vk._require_name("_index")[1] == "Index", \
            "clean_phrase must keep '_index' unreachable as a module base"


def test_bridge_pool_matches_ahk_and_honours_a_requested_key():
    """BRIDGE_POOL is a second implementation of lib\\_Common.ahk BridgeKeyPool
    and must not drift from it. Also: a caller can ask for a specific key
    (the pool has symbols now), a taken key is refused, and a replace keeps
    the key it already had rather than moving it."""
    ahk_src = (vk.REPO_ROOT / "lib" / "_Common.ahk").read_text(encoding="utf-8-sig")
    m = re.search(r"BridgeKeyPool\(\)\s*\{\s*return\s+\"([^\"]*)\"", ahk_src)
    assert m, "couldn't find BridgeKeyPool() in lib\\_Common.ahk"
    assert m.group(1) == vk.BRIDGE_POOL, (
        f"bridge pool drifted:\n  AHK   : {m.group(1)}\n  Python: {vk.BRIDGE_POOL}")
    for reserved in "ENRXHIC":
        assert reserved not in vk.BRIDGE_POOL, f"{reserved} is reserved by VoiceKit"
    assert "|" not in vk.BRIDGE_POOL, "'|' would break the bridge-map delimiter"
    assert '"' not in vk.BRIDGE_POOL and "`" not in vk.BRIDGE_POOL, \
        "quote/backtick would break the generated AHK string literals"

    # normalize_bridge_key: tolerant input, strict output.
    assert vk.normalize_bridge_key("j") == "J"
    assert vk.normalize_bridge_key("Ctrl+Alt+Shift+[") == "["
    assert vk.normalize_bridge_key(" ] ") == "]"
    for bad in ("E", "|", "F13", "", "ab"):
        try:
            vk.normalize_bridge_key(bad)
            assert False, f"'{bad}' must not be accepted as a bridge key"
        except vk.VoiceKitError:
            pass

    with _sandbox(reload=lambda: False) as d:
        (Path(d) / "hotkeys" / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (Path(d) / "bridge-map.txt").write_text("; map\n", encoding="utf-8")

        got = vk.create_hotkey_module("Bracket Probe Zz", 'TrayTip("x")', key="[")
        assert got["bridge_key"] == "Ctrl+Alt+Shift+[", got["bridge_key"]
        assert "[" not in vk.get_bridge_map()["free_keys"], "the key must now read as used"

        try:
            vk.create_hotkey_module("Other Probe Zz", 'TrayTip("y")', key="[")
            assert False, "a taken key must be refused"
        except vk.VoiceKitError as e:
            assert "already taken" in str(e)

        # A replace keeps its key; asking for a different one is refused
        # rather than silently stranding the Voice Access pairing.
        same = vk.create_hotkey_module("Bracket Probe Zz", 'TrayTip("z")')
        assert same["bridge_key"] == "Ctrl+Alt+Shift+["
        try:
            vk.create_hotkey_module("Bracket Probe Zz", 'TrayTip("z")', key="J")
            assert False, "re-keying via replace must be refused"
        except vk.VoiceKitError as e:
            assert "keeps that key" in str(e)


def test_hotkey_replace_returns_hash_not_body():
    """A replace reports the overwritten body as sha256 + length + first lines
    and banks the full text in logs\\module-backups\\, instead of echoing it
    back — the echo was the single largest token sink of a real session (a
    ~300-line body replaced five times paid for the OLD body every time).
    read_hotkey_module(previous=True) is the undo path, so the promise the
    response used to carry still holds; delete removes the backup with the
    module."""
    import hashlib
    with _sandbox(reload=lambda: True):
        vk.create_hotkey_module("Hash Probe Zz", 'TrayTip("one")')
        try:
            vk.read_hotkey_module("Hash Probe Zz", previous=True)
            assert False, "no backup may exist before the first replace"
        except vk.VoiceKitError as e:
            assert "replaced" in str(e).lower(), e
        prev = vk.read_hotkey_module("Hash Probe Zz")["body"]

        got = vk.create_hotkey_module("Hash Probe Zz", 'TrayTip("two")')
        assert got["replaced"] is True, got
        assert "previous_body" not in got, "the full body must not be echoed"
        assert got["previous_body_sha256"] == hashlib.sha256(prev.encode("utf-8")).hexdigest()
        # Only the hash: no length, first lines or backup path in the reply.
        assert not [k for k in got if k.startswith("previous_body_") and
                    k != "previous_body_sha256"], got

        back = vk.read_hotkey_module("Hash Probe Zz", previous=True)
        assert back["body"] == prev, "the backup must hold the exact overwritten text"
        # Saved versions (2026-12-23): a folder, not the one .prev.ahk file.
        vdir = vk._versions_dir("module-backups", "HashProbeZz")
        assert vdir.is_dir() and not vk._module_backup_file("HashProbeZz").exists()

        got = vk.delete_automation("Hash Probe Zz", "hotkey_module")
        assert not vdir.exists(), "delete must remove the saved versions with the module"
        kept = vk.REPO_ROOT / got["kept_copy"]
        assert (kept / "logs" / "module-backups" / "HashProbeZz").is_dir(), \
            "the saved versions go into the delete's kept copy"


def test_edit_hotkey_module_splices_and_rolls_back():
    """edit_hotkey_module: exact-match splice with file-Edit-tool semantics.
    The uniqueness guards, the load-check-and-roll-back on a breaking edit,
    the swap-the-strings undo, and the no-reload rule for isolated bodies all
    get proven here — against the real /validate, so the rollback path runs
    for real."""
    import hashlib
    reloads = []
    with _sandbox(reload=lambda: reloads.append(1) or True):

        vk.create_hotkey_module("Edit Probe Zz",
                                'TrayTip("one")\nTrayTip("keep me")')
        before = vk.read_hotkey_module("Edit Probe Zz")["body"]
        reloads.clear()

        got = vk.edit_hotkey_module("Edit Probe Zz",
                                    'TrayTip("one")', 'TrayTip("two")')
        after = vk.read_hotkey_module("Edit Probe Zz")["body"]
        assert 'TrayTip("two")' in after and 'TrayTip("keep me")' in after
        assert 'TrayTip("one")' not in after
        assert "reload_status" not in got and "reloaded" not in got
        assert not reloads, "a body edit must not reload the master"
        assert got["body_sha256"] == hashlib.sha256(after.encode("utf-8")).hexdigest()
        # A single splice with an exact inverse: only the hash comes back.
        assert set(got) == {"body_sha256"}, got

        # Guards: no match / ambiguous / identical / reserved / missing.
        for bad, why in [
            (('TrayTip("gone")', "x"), "doesn't appear"),
            (("TrayTip", "x"), "times"),
            (('TrayTip("two")', 'TrayTip("two")'), "identical"),
        ]:
            try:
                vk.edit_hotkey_module("Edit Probe Zz", *bad)
                assert False, f"must refuse: {why}"
            except vk.VoiceKitError as e:
                assert why in str(e), (why, str(e))
        for name in ("Snippets", "No Such Module Zz"):
            try:
                vk.edit_hotkey_module(name, "a", "b")
                assert False, f"must refuse editing '{name}'"
            except vk.VoiceKitError:
                pass

        # A breaking edit is rolled back by the real load check.
        try:
            vk.edit_hotkey_module("Edit Probe Zz",
                                  'TrayTip("two")', 'TrayTip("two"')
            assert False, "a splice that kills the parse must be refused"
        except vk.VoiceKitError as e:
            assert "nothing was written" in str(e), e
        assert vk.read_hotkey_module("Edit Probe Zz")["body"] == after, \
            "the file must be exactly as it was before the bad edit"

        # Undo is the same call with the strings swapped.
        vk.edit_hotkey_module("Edit Probe Zz", 'TrayTip("two")', 'TrayTip("one")')
        assert vk.read_hotkey_module("Edit Probe Zz")["body"] == before

        # In-process module: the module file is the target, and the master
        # IS reloaded (that's where isolate=False code runs).
        vk.create_hotkey_module("Inline Probe Zz", 'MsgBox("aa")', isolate=False)
        reloads.clear()
        got = vk.edit_hotkey_module("Inline Probe Zz", 'MsgBox("aa")', 'MsgBox("bb")')
        assert got["reload_status"] == "reloaded" and "note" not in got, got
        assert reloads, "an in-process edit must reload the master"
        assert 'MsgBox("bb")' in vk.read_hotkey_module("Inline Probe Zz")["body"]


def test_update_hotkey_module_replaces_verbatim_and_guards():
    """update_hotkey_module: the full-file counterpart of edit_hotkey_module.
    The file read_hotkey_module returns is written VERBATIM (no re-wrapping,
    unlike a create replace — so read -> tweak -> update can never nest one
    generated header inside another), load-checked with byte-exact rollback,
    and the overwritten text banked in the same module-backups slot a create
    replace uses. An in-process module must keep defining its registered
    combo (any modifier order), or the write is refused before touching disk."""
    import hashlib
    reloads = []
    with _sandbox(reload=lambda: reloads.append(1) or True):

        # --- isolated module: the BODY is replaced verbatim, no reload ---
        vk.create_hotkey_module("Upd Probe Zz", 'TrayTip("one")')
        before = vk.read_hotkey_module("Upd Probe Zz")["body"]
        new_body = before.replace('TrayTip("one")', 'TrayTip("two")')
        reloads.clear()
        got = vk.update_hotkey_module("Upd Probe Zz", new_body)
        after = vk.read_hotkey_module("Upd Probe Zz")["body"]
        assert after == new_body, "the file must be written verbatim (no re-wrap)"
        assert "reload_status" not in got and not reloads, \
            "a body update must not reload the master"
        assert got["body_sha256"] == vk._text_sha256(new_body), got
        assert "previous_body" not in got, "the full old body must not be echoed"
        assert got["previous_body_sha256"] == \
            hashlib.sha256(before.encode("utf-8")).hexdigest()
        assert vk.read_hotkey_module("Upd Probe Zz", previous=True)["body"] == before, \
            "the bank must hold the exact overwritten text"

        # --- the same code again is no write and keeps nothing (an update
        #     retried with the same text used to overwrite the one backup of
        #     the version before, backlog 2026-11-27 #9) ---
        same = vk.update_hotkey_module("Upd Probe Zz", after)
        assert same["unchanged"] is True and "previous_body_sha256" not in same, same
        assert vk.read_hotkey_module("Upd Probe Zz", previous=True)["body"] == before
        # --- a breaking rewrite is rolled back by the real load check,
        #     and the saved versions are untouched ---
        try:
            vk.update_hotkey_module(
                "Upd Probe Zz", after.replace('TrayTip("two")', 'TrayTip("two"'))
            assert False, "a rewrite that kills the parse must be refused"
        except vk.VoiceKitError as e:
            assert "left exactly as it was" in str(e), e
        assert vk.read_hotkey_module("Upd Probe Zz")["body"] == after, \
            "the file must be byte-identical after the failed update"
        assert vk.read_hotkey_module("Upd Probe Zz", previous=True)["body"] == before, \
            "a failed update must not touch the bank"
        assert len(vk.read_hotkey_module("Upd Probe Zz", version="list")["versions"]) == 1

        # --- guards: empty code / reserved name / unknown name ---
        for name, code, why in [
            ("Upd Probe Zz", "   \n", "empty"),
            ("Snippets", 'TrayTip("x")', "VoiceKit's own"),
            ("No Such Module Zz", 'TrayTip("x")', "No hotkey module"),
        ]:
            try:
                vk.update_hotkey_module(name, code)
                assert False, f"must refuse: {why}"
            except vk.VoiceKitError as e:
                assert why in str(e), (why, str(e))

        # --- in-process: the combo must survive, and the master reloads ---
        made = vk.create_hotkey_module("Inline Upd Zz", 'MsgBox("aa")',
                                       isolate=False)
        key = made["bridge_key"].rsplit("+", 1)[-1]
        src = vk.read_hotkey_module("Inline Upd Zz")["body"]
        try:
            vk.update_hotkey_module(
                "Inline Upd Zz",
                '#Requires AutoHotkey v2.0\nMsgBox("no binding")')
            assert False, "must refuse in-process code that drops the combo"
        except vk.VoiceKitError as e:
            assert f"Ctrl+Alt+Shift+{key}" in str(e), e
        assert vk.read_hotkey_module("Inline Upd Zz")["body"] == src, \
            "a combo rejection must happen before anything is written"
        reloads.clear()
        got = vk.update_hotkey_module(
            "Inline Upd Zz", src.replace('MsgBox("aa")', 'MsgBox("bb")'))
        assert got["reload_status"] == "reloaded", got
        assert reloads, "an in-process update must reload the master"
        assert 'MsgBox("bb")' in vk.read_hotkey_module("Inline Upd Zz")["body"]
        # A different modifier ORDER still counts as defining the combo.
        vk.update_hotkey_module(
            "Inline Upd Zz",
            src.replace('MsgBox("aa")', 'MsgBox("cc")')
               .replace(f"^!+{key}::", f"!+^{key}::"))
        assert 'MsgBox("cc")' in vk.read_hotkey_module("Inline Upd Zz")["body"]


def test_edit_batches_apply_together_with_one_load_check():
    """Karbon File feedback item 4a: a change that only loads once every part
    is in (a call plus the function it calls) used to need careful
    sequencing — the half-way file failed its check (or hung 20 s on a
    warning dialog). edits=[...] applies every splice to an in-memory copy,
    then one check, one write; a failing splice names itself and changes
    nothing. Since 2026-12-23 the reply echoes nothing back (it carried the
    inverse splices, undo_edits): every edit keeps the file it overwrote as a
    saved version, and restore='previous' undoes it."""
    body = 'Go()\nGo() {\n    TrayTip("go")\n}'
    call = ('TrayTip("go")', 'TrayTip("go")\n    Later(1)')
    func = ("Go() {", "Later(x) {\n    return x\n}\nGo() {")
    with _sandbox(reload=lambda: True) as d:
        made = vk.create_hotkey_module("Batch Probe Zz", body)
        assert made["voice_pairing"][-1] == vk.VOICE_PHRASE_LATER, made["voice_pairing"]
        assert "show voice shortcuts" in vk.VOICE_PHRASE_LATER
        before = vk.read_hotkey_module("Batch Probe Zz")["body"]

        # The half-way state alone: refused FAST, with the warning text and
        # a hint pointing at edits=[...] (it used to hang 20 s on a dialog).
        t0 = time.monotonic()
        e = _refused(lambda: vk.edit_hotkey_module("Batch Probe Zz", *call),
                     "==> Warning:", "Later", "edits=[", "nothing was written")
        assert time.monotonic() - t0 < 8, "a warning must fail the check at once"
        assert vk.VALIDATE_BLOCKED not in e, e
        assert vk.read_hotkey_module("Batch Probe Zz")["body"] == before

        # Both together: one call, applied.
        got = vk.edit_hotkey_module("Batch Probe Zz", edits=[
            {"old_string": call[0], "new_string": call[1]},
            {"old_string": func[0], "new_string": func[1]}])
        after = vk.read_hotkey_module("Batch Probe Zz")["body"]
        assert "Later(1)" in after and "Later(x) {" in after, after
        assert got["body_sha256"] == vk._text_sha256(after)
        # Nothing but the new hash comes back; the undo is a restore.
        assert set(got) == {"body_sha256"}, got
        back = vk.update_hotkey_module("Batch Probe Zz", restore="previous")
        assert vk.read_hotkey_module("Batch Probe Zz")["body"] == before
        assert back["restored"] == vk._text_sha256(before)[:12], back
        assert back["previous_body_sha256"] == vk._text_sha256(after), back

        # A splice that misses names itself; nothing changes.
        _refused(lambda: vk.edit_hotkey_module("Batch Probe Zz", edits=[
            {"old_string": call[0], "new_string": call[1]},
            {"old_string": "NoSuchText()", "new_string": "x"}]),
            "Edit 2 of 2", "as edit 1 left it", "doesn't appear", "Nothing was changed")
        assert vk.read_hotkey_module("Batch Probe Zz")["body"] == before
        # Later edits see what earlier ones did: edit 2 matches edit 1's text.
        vk.edit_hotkey_module("Batch Probe Zz", edits=[
            {"old_string": 'TrayTip("go")', "new_string": 'TrayTip("g1")'},
            {"old_string": 'TrayTip("g1")', "new_string": 'TrayTip("g2")'}])
        assert 'TrayTip("g2")' in vk.read_hotkey_module("Batch Probe Zz")["body"]

        # Form errors: both forms, neither, an empty list, a malformed item.
        _refused(lambda: vk.edit_hotkey_module("Batch Probe Zz", "a", "b",
                                               edits=[{"old_string": "a", "new_string": "b"}]),
                 "not both")
        _refused(lambda: vk.edit_hotkey_module("Batch Probe Zz"), "old_string and new_string")
        _refused(lambda: vk.edit_hotkey_module("Batch Probe Zz", edits=[]), "non-empty")
        _refused(lambda: vk.edit_hotkey_module("Batch Probe Zz", edits=[{"old_string": "x"}]),
                 "Edit 1 of 1", "both text")

        # A deletion (empty new_string) can't be undone by swapping the
        # strings; the saved version undoes it all the same.
        was = vk.read_hotkey_module("Batch Probe Zz")["body"]
        got = vk.edit_hotkey_module("Batch Probe Zz", 'TrayTip("g2")\n', "")
        assert set(got) == {"body_sha256"}, got
        assert vk.read_hotkey_module("Batch Probe Zz", version="previous")["body"] == was
        vk.update_hotkey_module("Batch Probe Zz", restore="previous")   # the undo works
        assert vk.read_hotkey_module("Batch Probe Zz")["body"] == was
        # A big batch: still only the hash, still a saved version.
        big = "; " + "x" * 1600
        was = vk.read_hotkey_module("Batch Probe Zz")["body"]
        got = vk.edit_hotkey_module("Batch Probe Zz", edits=[
            {"old_string": "Go()\nGo() {", "new_string": f"{big}\nGo()\nGo() {{"},
            {"old_string": "TrayTip(\"g2\")", "new_string": "TrayTip(\"g3\")"}])
        assert set(got) == {"body_sha256"}, got
        assert vk.read_hotkey_module("Batch Probe Zz", version="previous")["body"] == was

        # edit_macro takes the same batch.
        mac = d / "macros" / "BatchMacZz.ahk"
        mac.write_bytes(b'#Requires AutoHotkey v2.0\nGo()\nGo() {\n    TrayTip("go")\n}\n')
        _refused(lambda: vk.edit_macro("Batch Mac Zz", *call), "==> Warning:", "edits=[")
        got = vk.edit_macro("Batch Mac Zz", edits=[
            {"old_string": call[0], "new_string": call[1]},
            {"old_string": func[0], "new_string": func[1]}])
        src = vk.read_macro_source("Batch Mac Zz")["source"]
        assert "edits_applied" not in got and "Later(x) {" in src
        assert got["source_sha256"] == vk._text_sha256(src) and set(got) == {"source_sha256"}
        vk.update_macro("Batch Mac Zz", restore="previous")
        assert "Later" not in vk.read_macro_source("Batch Mac Zz")["source"]


def test_versions_keep_ten_and_restore():
    """The saved versions (2026-12-23): every update and edit keeps the file
    it overwrote under logs\\macro-backups\\<Base>\\ (module-backups for a
    module), the last VERSIONS_KEEP, the same text once; ids are the read
    hashes' first 12 characters; version= lists and reads them, restore=
    writes one back through the same checks and keeps what it replaces; the
    old one-step <Base>.prev.ahk is moved in on first touch; delete takes the
    folder into its kept copy."""
    def src(n):
        return f'#Requires AutoHotkey v2.0\nTrayTip("v{n}")\n'
    with _sandbox(reload=lambda: True) as d:
        mac = d / "macros" / "VerProbeZz.ahk"
        mac.write_text(src(0), encoding="utf-8")
        # The old one-step backup is listed and read IN PLACE (review
        # 2026-12-23: these reads are readOnlyHint, and a version= read used
        # to move and delete it): the store's folder is byte-identical after
        # every kind of version read. The first write migrates it.
        legacy = vk._macro_backup_file("VerProbeZz")
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(src("old").encode("utf-8"))
        os.utime(legacy, (time.time() - 86400, time.time() - 86400))

        def store_state():
            root = d / "logs" / "macro-backups"
            return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in sorted(root.rglob("*")) if p.is_file()}, \
                sorted(str(p.relative_to(root)) for p in root.rglob("*"))
        before = store_state()
        listed = vk.read_macro_source("Ver Probe Zz", version="list")["versions"]
        assert len(listed) == 1, listed
        assert listed[0]["id"] == vk._text_sha256(src("old"))[:12], listed
        got = vk.read_macro_source("Ver Probe Zz", version="previous")
        assert got["source"] == src("old"), got
        vk.read_macro_source("Ver Probe Zz", version=listed[0]["id"], part="2-2")
        assert store_state() == before and legacy.exists(), "a version read changed files"
        vk.update_macro("Ver Probe Zz", src(0) + "; same\n")      # a write migrates it
        assert not legacy.exists(), "the first write moves the old backup in"
        assert vk._text_sha256(src("old"))[:12] in [
            h for _s, h, _p in vk._version_files("macro-backups", "VerProbeZz")]
        vk.update_macro("Ver Probe Zz", src(0))
        for n in range(1, 13):
            got = vk.update_macro("Ver Probe Zz", src(n))
            assert got["previous_source_sha256"] == vk._text_sha256(src(n - 1)), got
        files = vk._version_files("macro-backups", "VerProbeZz")
        assert len(files) == vk.VERSIONS_KEEP == 10, files
        vers = vk.read_macro_source("Ver Probe Zz", version="list")["versions"]
        # Newest first: v11 (overwritten by v12) down to v2; v0, v1 and the
        # migrated one are gone.
        assert [v["id"] for v in vers] == [vk._text_sha256(src(n))[:12]
                                           for n in range(11, 1, -1)], vers
        assert [v["chars"] for v in vers] == [len(src(n)) for n in range(11, 1, -1)], vers
        assert all(re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", v["saved"])
                   for v in vers), vers
        # Reading one: 'previous' is the newest; an id prefix of 6+ names one.
        prev = vk.read_macro_source("Ver Probe Zz", version="previous")
        assert prev["source"] == src(11) and prev["version"] == vers[0]["id"], prev
        assert "restore=" in prev["note"], prev
        five = vk.read_macro_source("Ver Probe Zz", version=vers[6]["id"][:6])
        assert five["source"] == src(5), five
        full = vk.read_macro_source("Ver Probe Zz", version=vk._text_sha256(src(5)))
        assert full["source"] == src(5), full
        _refused(lambda: vk.read_macro_source("Ver Probe Zz", version="abcdef0123"),
                 "has that id", vers[0]["id"])
        _refused(lambda: vk.read_macro_source("Ver Probe Zz", version="abc"), "6 or more")
        _refused(lambda: vk.read_macro_source("Ver Probe Zz", version="soon"), "'list'")
        # A part of a saved version.
        part = vk.read_macro_source("Ver Probe Zz", version="previous", part="2-2")
        assert part["code"] == 'TrayTip("v11")' and "source" not in part, part

        # restore: through the checks, keeping what it replaces; undoable.
        back = vk.update_macro("Ver Probe Zz", restore=vers[6]["id"])
        assert mac.read_text(encoding="utf-8-sig") == src(5), "restore writes that version"
        assert back["restored"] == vers[6]["id"], back
        assert back["previous_source_sha256"] == vk._text_sha256(src(12)), back
        assert vk.read_macro_source("Ver Probe Zz", version="previous")["source"] == src(12)
        vk.update_macro("Ver Probe Zz", restore="previous")          # undo the restore
        assert mac.read_text(encoding="utf-8-sig") == src(12)
        # The same content is kept once: v5 and v12 traded places, no duplicates.
        ids = [h for _s, h, _p in vk._version_files("macro-backups", "VerProbeZz")]
        assert len(ids) == len(set(ids)) == 10 and ids[0] == vk._text_sha256(src(5))[:12], ids
        # Identical text: no write, nothing kept.
        same = vk.update_macro("Ver Probe Zz", src(12))
        assert same["unchanged"] is True and "previous_source_sha256" not in same, same
        assert [h for _s, h, _p in vk._version_files("macro-backups", "VerProbeZz")] == ids
        # Both forms, or a restore of a version that wouldn't load: refused.
        _refused(lambda: vk.update_macro("Ver Probe Zz", src(1), restore="previous"), "not both")
        bad = d / "logs" / "macro-backups" / "VerProbeZz" / "20200101-000000-000_0123456789ab.ahk"
        bad.write_text('TrayTip("unterminated\n', encoding="utf-8")
        _refused(lambda: vk.update_macro("Ver Probe Zz", restore="0123456789ab"),
                 "left exactly as it was")
        assert mac.read_text(encoding="utf-8-sig") == src(12), "a failed restore changes nothing"
        # The log line says which state replaced which.
        logtxt = (d / "logs" / "created.log").read_text(encoding="utf-8-sig")
        assert f"macro updated | VerProbeZz | {vk._text_sha256(src(5))[:12]} -> " \
               f"{vk._text_sha256(src(12))[:12]}" in logtxt, logtxt[-600:]
        assert f"| restored {vk._text_sha256(src(12))[:12]}" in logtxt, logtxt[-600:]

        # A module the same way: an edit keeps a version, restore undoes it.
        vk.create_hotkey_module("Ver Mod Zz", 'TrayTip("a")')
        _refused(lambda: vk.read_hotkey_module("Ver Mod Zz", version="previous"),
                 "No saved version")
        assert "versions" not in vk.read_hotkey_module("Ver Mod Zz", version="list")
        before = vk.read_hotkey_module("Ver Mod Zz")["body"]
        vk.edit_hotkey_module("Ver Mod Zz", 'TrayTip("a")', 'TrayTip("b")')
        r = vk.update_hotkey_module("Ver Mod Zz", restore="previous")
        assert vk.read_hotkey_module("Ver Mod Zz")["body"] == before and r["restored"], r
        # Delete takes the versions folder with it (into the kept copy).
        vdir = vk._versions_dir("macro-backups", "VerProbeZz")
        got = vk.delete_automation("Ver Probe Zz", "launch_macro")
        assert not vdir.exists() and (vk.REPO_ROOT / got["kept_copy"] / "logs" / "macro-backups"
                                      / "VerProbeZz").is_dir(), got
        # A base that isn't a plain file name never names a folder.
        for b in ("", " . ", "..", "a\\b", "x:y"):
            assert not vk._store_base_ok(b), b
            _raises(lambda: vk._versions_dir("macro-backups", b), "can't", exc=vk.VoiceKitError)


def test_partial_source_reads():
    """part= on read_macro_source / read_hotkey_module (2026-12-23): an
    outline with line ranges, a line range (capped), the lines around a text
    (merged, capped) and one function with its comment block. The hash in
    every reply is the WHOLE file's, and a piece of `code` works as
    old_string."""
    text = ("#Requires AutoHotkey v2.0\n"                   # 1
            '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"\n'  # 2
            "^!+F9::Go()\n"                                  # 3
            "\n"                                             # 4
            "; Adds one.\n"                                  # 5
            "; Returns n + 1.\n"                             # 6
            "AddOne(n) {\n"                                  # 7
            "    return n + 1\n"                             # 8
            "}\n"                                            # 9
            "Arrow(x) => x * 2\n"                            # 10
            "class Thing {\n"                                # 11
            "    Go() {\n"                                   # 12
            '        return "excel"\n'                       # 13
            "    }\n"                                        # 14
            "}\n"                                            # 15
            "Go() {\n"                                       # 16
            '    MsgBox("Excel " AddOne(1))\n'               # 17
            "}\n")                                           # 18
    with _sandbox() as d:
        (d / "macros" / "PartProbeZz.ahk").write_text(text, encoding="utf-8")
        whole = vk.read_macro_source("Part Probe Zz")
        sha = whole["source_sha256"]
        out = vk.read_macro_source("Part Probe Zz", part="outline")
        assert out["outline"] == ['2 #Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"',
                                  "3 ^!+F9::Go()", "7-9 AddOne(n)", "10 Arrow(x) => x * 2",
                                  "11-15 class Thing", "16-18 Go()"], out["outline"]
        assert out["lines"] == 18 and out["source_sha256"] == sha and "source" not in out, out
        fn = vk.read_macro_source("Part Probe Zz", part="addone")
        assert fn["code"] == "; Adds one.\n; Returns n + 1.\nAddOne(n) {\n    return n + 1\n}", fn
        assert (fn["start_line"], fn["end_line"]) == (5, 9) and fn["source_sha256"] == sha, fn
        cls = vk.read_macro_source("Part Probe Zz", part="Thing")
        assert (cls["start_line"], cls["end_line"]) == (11, 15), cls
        _refused(lambda: vk.read_macro_source("Part Probe Zz", part="AddOn"), "Close: AddOne")
        rng = vk.read_macro_source("Part Probe Zz", part="16-99")
        assert (rng["start_line"], rng["end_line"]) == (16, 18) and rng["code"].startswith("Go() {")
        _refused(lambda: vk.read_macro_source("Part Probe Zz", part="40-50"), "18 lines")
        _refused(lambda: vk.read_macro_source("Part Probe Zz", part="9-3"), "no larger")
        hits = vk.read_macro_source("Part Probe Zz", part="find:EXCEL")
        # Lines 13 and 17 match; their 3-line contexts (10-16, 14-18) merge.
        assert hits["matching_lines"] == 2 and hits["hits"] == [
            {"line": 10, "code": "\n".join(text.split("\n")[9:18])}], hits
        none = vk.read_macro_source("Part Probe Zz", part="find:nowhere")
        assert "hits" not in none and "No line" in none["note"], none
        # A big file: the range and the hit list are capped.
        big = "\n".join(f"x{i} := {i}  ; hit" for i in range(1, 1001)) + "\n"
        (d / "macros" / "BigProbeZz.ahk").write_text(big, encoding="utf-8")
        r = vk.read_macro_source("Big Probe Zz", part="1-1000")
        assert r["end_line"] == vk.SOURCE_PART_MAX_LINES and "next part" in r["note"], r
        h = vk.read_macro_source("Big Probe Zz", part="find:hit")
        assert h["matching_lines"] == 1000 and "first 20" in h["note"], h
        assert h["hits"][0]["line"] == 1 and h["hits"][-1]["code"].endswith("x23 := 23  ; hit"), h
        # Capped in characters too (review 2026-12-23: a 200,000-character
        # line came back whole): a find shows a long line's start, a range
        # stops before the cap, a line past the cap alone is cut, each with
        # a note saying so and where the rest is.
        long_line = 'js := "' + "a" * 200_000 + '"'
        wide = "x := 1\n" + long_line + "\n" + "".join(
            f'y{i} := "{"b" * 900}"\n' for i in range(40))
        (d / "macros" / "WideProbeZz.ahk").write_text(wide, encoding="utf-8")
        f = vk.read_macro_source("Wide Probe Zz", part="find:js :=")
        assert len(f["hits"][0]["code"]) < 5 * vk.SOURCE_LINE_MAX_CHARS and "Line 2 is longer" \
            in f["note"], (len(f["hits"][0]["code"]), f.get("note"))
        one = vk.read_macro_source("Wide Probe Zz", part="2-2")
        assert one["code"] == long_line[:vk.SOURCE_PART_MAX_CHARS] and "Read without part" \
            in one["note"], one["note"]
        rng = vk.read_macro_source("Wide Probe Zz", part="3-42")
        assert len(rng["code"]) <= vk.SOURCE_PART_MAX_CHARS and rng["end_line"] < 42 and \
            f"lines {rng['end_line'] + 1}-42 are the next part" in rng["note"], rng["note"]
        # The first group of hits and the outline are capped too (the first
        # group went out whole: 46,000 characters).
        (d / "macros" / "DenseProbeZz.ahk").write_text("".join(
            f"v{i} := 'zz{'q' * 3000}'\n" for i in range(30)), encoding="utf-8")
        g = vk.read_macro_source("Dense Probe Zz", part="find:zz")
        assert sum(len(h["code"]) for h in g["hits"]) <= vk.SOURCE_PART_MAX_CHARS, g["note"]
        stop = g["hits"][0]["line"] + g["hits"][0]["code"].count("\n") + 1
        assert f"part='{stop}-" in g["note"], g["note"]
        (d / "macros" / "ManyProbeZz.ahk").write_text("".join(
            f"Fn{i}{'a' * 80}() {{\n}}\n" for i in range(400)), encoding="utf-8")
        o = vk.read_macro_source("Many Probe Zz", part="outline")
        assert sum(len(x) + 1 for x in o["outline"]) <= vk.SOURCE_PART_MAX_CHARS and \
            "the outline stops before line" in o["note"], o.get("note")
        # A function named like a part word reads by 'fn:<name>'.
        (d / "macros" / "OlProbeZz.ahk").write_text(
            "#Requires AutoHotkey v2.0\nOutline() {\n    return 1\n}\n", encoding="utf-8")
        ol = vk.read_macro_source("Ol Probe Zz", part="outline")
        assert ol["outline"] == ["2-4 Outline()"] and "fn:Outline" in ol["note"], ol
        assert vk.read_macro_source("Ol Probe Zz", part="fn:outline")["code"] == \
            "Outline() {\n    return 1\n}"
        # A piece of code is an old_string, and the whole-file hash still works.
        got = vk.edit_macro("Part Probe Zz", fn["code"].split("\n")[3],
                            "    return n + 2", expected_sha256=sha)
        assert got["source_sha256"] == vk.read_macro_source("Part Probe Zz")["source_sha256"]
        # The same on a hotkey module's body.
        vk.create_hotkey_module("Part Mod Zz", "PmHelp() {\n    return 1\n}")
        m = vk.read_hotkey_module("Part Mod Zz", part="PmHelp")
        assert m["code"] == "PmHelp() {\n    return 1\n}" and "body" not in m, m
        assert m["body_sha256"] == vk.read_hotkey_module("Part Mod Zz")["body_sha256"], m


def test_list_automations_filters_by_kind_and_name():
    """list_automations(kind=, name_contains=) (2026-12-23): one category,
    entries whose name / base / voice phrase / abbreviation hold the text,
    empty categories left out, and a filter that matches nothing says so
    with close names (the 'is this name free' check)."""
    with _sandbox() as d:
        (d / "macros" / "SmithReportZz.ahk").write_text(
            vk._launch_content("Smith Report Zz", 'TrayTip("x")'), encoding="utf-8")
        (d / "macros" / "JamesNotesZz.ahk").write_text(
            vk._launch_content("James Notes Zz", 'TrayTip("x")'), encoding="utf-8")
        (d / "hotkeys" / "SmithKeyZz.ahk").write_text("; k\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+Q|zebra holdings|hotkeys\\SmithKeyZz.ahk|2026-12-23\n",
            encoding="utf-8")
        (d / "hotkeys" / "Snippets.ahk").write_text(":*:/smithsig::Regards, Smith\n",
                                                    encoding="utf-8")
        got = vk.list_automations(name_contains="smith")
        assert set(got) == {"note", "launch_macros", "hotkey_modules", "snippets"}, got
        assert [e["name"] for e in got["launch_macros"]] == ["Smith Report Zz"], got
        assert got["snippets"] == [{"abbrev": "/smithsig", "expansion_preview": "Regards, Smith"}]
        # A voice phrase counts.
        assert [e["name"] for e in vk.list_automations(name_contains="ZEBRA")["hotkey_modules"]] \
            == ["Smith Key Zz"]
        only = vk.list_automations(kind="launch_macro")
        assert set(only) == {"note", "launch_macros"} and len(only["launch_macros"]) == 2, only
        both = vk.list_automations(kind="hotkey_module", name_contains="james")
        assert set(both) == {"note"} and "Nothing of kind hotkey_module" in both["note"], both
        free = vk.list_automations(name_contains="Smith Reprot Zz")
        assert set(free) == {"note"} and "Did you mean 'Smith Report Zz'" in free["note"], free
        # The file stem's spelling (no spaces, any case) finds it too (review
        # 2026-12-23: 'InvoiceScrape' said nothing had it, and a create of that
        # name would have replaced it).
        for stem in ("SmithReportZz", "smithreportzz", "Smith ReportZz"):
            got = vk.list_automations(name_contains=stem)
            assert [e["name"] for e in got.get("launch_macros", [])] == ["Smith Report Zz"], \
                (stem, got)
        free = vk.list_automations(name_contains="SmithReprotZz")
        assert set(free) == {"note"} and "Did you mean 'Smith Report Zz'" in free["note"], free
        _refused(lambda: vk.list_automations(kind="macro"), "kind is one of")
        full = vk.list_automations()
        assert "workflows" in full and "voicekit_tools" in full, "no filter: every category"


def test_listing_flags_a_body_not_run_since_edit():
    """C4 (2026-12-23): BodySingleInstance records each REAL run of a body
    (logs\\body-lastrun-<Base>.txt: when|body mtime|press or workflow). The
    listing marks a body changed since (or never run for real)
    not_run_since_edit, read_module_status adds last_real_run, and a status
    line a week old is left out of the listing (read_module_status still
    shows it)."""
    from datetime import datetime, timedelta
    with _sandbox() as d:
        bodies = d / "hotkeys" / "bodies"
        bodies.mkdir()
        for b in ("RanZz", "EditedZz", "NeverZz"):
            (d / "hotkeys" / f"{b}.ahk").write_text("; launcher\n", encoding="utf-8")
            (bodies / f"{b}.body.ahk").write_text("TrayTip(1)\n", encoding="utf-8")

        def stamp(p):
            return datetime.fromtimestamp(int(p.stat().st_mtime)).strftime("%Y%m%d%H%M%S")
        for b in ("RanZz", "EditedZz"):
            vk._body_lastrun_file(b).write_text(
                f"20261223101500|{stamp(bodies / f'{b}.body.ahk')}|press", encoding="utf-8-sig")
        later = time.time() + 120
        os.utime(bodies / "EditedZz.body.ahk", (later, later))     # edited since its run
        old = (datetime.now() - timedelta(days=8)).strftime("%Y%m%d%H%M%S")
        vk._body_status_file("RanZz").write_text(f"{old}|Page 3 of 7", encoding="utf-8")
        vk._body_status_file("NeverZz").write_text(
            datetime.now().strftime("%Y%m%d%H%M%S") + "|working", encoding="utf-8")
        mods = {e["name"]: e for e in vk.list_automations()["hotkey_modules"]}
        assert "not_run_since_edit" not in mods["Ran Zz"] and "status" not in mods["Ran Zz"], mods
        assert mods["Edited Zz"]["not_run_since_edit"] is True, mods
        assert mods["Never Zz"]["not_run_since_edit"] is True and \
            mods["Never Zz"]["status"]["text"] == "working", mods
        st = vk.read_module_status("Ran Zz")
        assert st["last_real_run"] == {"when": "20261223101500", "via": "press"}, st
        assert "not_run_since_edit" not in st and st["status"]["text"] == "Page 3 of 7", st
        assert vk.read_module_status("Never Zz")["not_run_since_edit"] is True
        assert "last_real_run" not in vk.read_module_status("Never Zz")


def test_body_lastrun_file_matches_ahk():
    """BodyLastRunFile (lib\\_Common.ahk) and _body_lastrun_file are a
    mirrored pair: the body writes the file, the MCP reads it, so both must
    name the same file for a tricky base (AutoHotkey's \\w is ASCII)."""
    names = ["Plain", "My Module!", "Café Zz", "a-b_c", "x.y", "Ünï"]
    sep = "\x1e"
    with _sandbox() as d:
        src, out = d / "names.txt", d / "out.txt"
        src.write_text(sep.join(names), encoding="utf-8", newline="")
        _run_common_probe(
            d,
            's := ""\n'
            'for v in StrSplit(FileRead(A_Args[1], "UTF-8"), Chr(30))\n'
            '    s .= (A_Index > 1 ? Chr(30) : "") BodyLastRunFile(v, A_Args[3])\n'
            'f := FileOpen(A_Args[2], "w", "UTF-8-RAW"), f.Write(s), f.Close()',
            str(src), str(out), str(d))
        got = out.read_text(encoding="utf-8").split(sep)
        for nm, a in zip(names, got):
            assert _path_key_t(a) == _path_key_t(vk._body_lastrun_file(nm)), (nm, a)


def test_delete_keeps_a_restorable_copy():
    """C3 (2026-12-23): a delete moves the CODE files into logs\\deleted\\
    <stamp>-<Base>\\ under their own relative paths, with restore.json
    (files, registry lines, Start Menu entries); data and state files are
    deleted as before; a module's reply says to remove its Voice Access
    shortcut by hand; a kept copy past 30 days goes on the next delete (only
    folders named like one); a module's draft, versions and last-run file go
    with it."""
    from datetime import datetime
    with _sandbox(reload=lambda: True,
                  libs=tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))) as d:
        vk.create_hotkey_module("Keep Probe Zz", 'TrayTip("one")')
        vk.edit_hotkey_module("Keep Probe Zz", 'TrayTip("one")', 'TrayTip("two")')
        bodies = d / "hotkeys" / "bodies"
        draft = bodies / "KeepProbeZz.draft.ahk"
        draft.write_text("; draft\n", encoding="utf-8")
        lastrun = vk._body_lastrun_file("KeepProbeZz")
        lastrun.write_text("20261223101500|20261223101400|press", encoding="utf-8")
        status = vk._body_status_file("KeepProbeZz")
        status.write_text("20261223101500|done", encoding="utf-8")
        body_text = (bodies / "KeepProbeZz.body.ahk").read_bytes()
        index_line = next(ln for ln in (d / "hotkeys" / "_index.ahk").read_text(
            encoding="utf-8-sig").splitlines() if "KeepProbeZz" in ln)
        # An old kept copy and a folder that only looks old: only the first goes.
        old = d / "logs" / "deleted" / "20200101-000000-OldZz"
        old.mkdir(parents=True)
        (old / "restore.json").write_text("{}", encoding="utf-8")
        other = d / "logs" / "deleted" / "notes"
        other.mkdir()
        got = vk.delete_automation("Keep Probe Zz", "hotkey_module")
        kept = d / got["kept_copy"]
        assert got["kept_copy"].startswith("logs\\deleted\\") and kept.is_dir(), got
        assert not old.exists() and other.exists(), "prune only kept copies past 30 days"
        assert (kept / "hotkeys" / "bodies" / "KeepProbeZz.body.ahk").read_bytes() == body_text
        assert (kept / "hotkeys" / "KeepProbeZz.ahk").is_file()
        assert (kept / "hotkeys" / "bodies" / "KeepProbeZz.draft.ahk").is_file()
        assert (kept / "logs" / "module-backups" / "KeepProbeZz").is_dir()
        for f in (draft, lastrun, status, bodies / "KeepProbeZz.body.ahk"):
            assert not f.exists(), f
        assert not (kept / "logs" / lastrun.name).exists(), "state files are deleted, not kept"
        info = json.loads((kept / "restore.json").read_text(encoding="utf-8"))
        assert info["type"] == "hotkey_module" and info["base"] == "KeepProbeZz", info
        assert "hotkeys\\bodies\\KeepProbeZz.draft.ahk" in info["files"], info
        assert info["lines"]["hotkeys\\_index.ahk"] == [index_line], info
        assert len(info["lines"]["bridge-map.txt"]) == 1, info
        assert "by hand" in got["voice_pairing"] and "30 days" in got["note"], got
        assert "hotkeys\\bodies\\KeepProbeZz.draft.ahk" in got["removed"], got

        # A launch macro: the macro and its Start Menu entry name; a workflow:
        # the steps file kept, its sheet deleted.
        vk.create_launch_macro("Keep Mac Zz", 'TrayTip("x")')
        got = vk.delete_automation("Keep Mac Zz", "launch_macro")
        info = json.loads((d / got["kept_copy"] / "restore.json").read_text(encoding="utf-8"))
        assert info["files"] == ["macros\\KeepMacZz.ahk"] and \
            info["start_menu"] == ["Keep Mac Zz.lnk"], info
        assert "voice_pairing" not in got, got
        vk.create_workflow("Keep Flow Zz", [("wait", "100", "", "")])
        sheet = d / "workflows" / "KeepFlowZz.inputs.csv"
        sheet.write_text("Name\nSmith\n", encoding="utf-8")
        got = vk.delete_automation("Keep Flow Zz", "workflow")
        kept = d / got["kept_copy"]
        assert (kept / "workflows" / "KeepFlowZz.steps.txt").is_file() and not sheet.exists()
        assert not (kept / "workflows" / sheet.name).exists(), "a sheet holds client data"

        # The 30-day prune by the stamp in the name, with a patched clock.
        young = d / "logs" / "deleted" / "20261201-120000-YoungZz"
        young.mkdir()
        vk._prune_deleted(datetime(2026, 12, 30))
        assert young.exists()
        vk._prune_deleted(datetime(2027, 1, 1))
        assert not young.exists()


def test_confirm_deletes_setting_previews_first():
    """[MCP] ConfirmDeletes=1 (logs\\settings.ini, set by the user only):
    delete_automation without confirm=True says what would go and changes
    nothing; with confirm=True it deletes. Off by default."""
    with _sandbox(reload=lambda: True) as d:
        vk.create_launch_macro("Ask Probe Zz", 'TrayTip("x")')
        mac = d / "macros" / "AskProbeZz.ahk"
        assert vk.confirm_deletes() is False
        ini = d / "logs" / "settings.ini"
        ini.write_text("[MCP]\nConfirmDeletes=1\n", encoding="utf-8")
        assert vk.confirm_deletes() is True
        got = vk.delete_automation("Ask Probe Zz", "launch_macro")
        assert set(got) == {"type", "would_remove", "note"} and "confirm=True" in got["note"], got
        assert "macros\\AskProbeZz.ahk" in got["would_remove"], got
        assert mac.exists() and not (d / "logs" / "deleted").exists(), "a preview changes nothing"
        # A snippet and a module preview the same way.
        (d / "hotkeys" / "Snippets.ahk").write_text(":*:/zzsig::Regards\n", encoding="utf-8")
        snip = vk.delete_automation("/zzsig", "snippet")
        assert snip["would_remove"] == ["snippet /zzsig"], snip
        assert "/zzsig" in (d / "hotkeys" / "Snippets.ahk").read_text(encoding="utf-8")
        vk.create_hotkey_module("Ask Mod Zz", 'TrayTip("x")')
        m = vk.delete_automation("Ask Mod Zz", "hotkey_module")
        assert any("registry line" in r for r in m["would_remove"]), m
        assert (d / "hotkeys" / "AskModZz.ahk").exists()
        done = vk.delete_automation("Ask Probe Zz", "launch_macro", confirm=True)
        assert not mac.exists() and done["kept_copy"], done
        # Turned off after a clean read had it on: held on (a rewrite cut at a
        # line end looks the same) until the same bytes read again after the hold.
        with _patched_attr(vk.privacy, "_SUSPECT_HOLD_S", 0.3):
            ini.write_text("[MCP]\nConfirmDeletes=0\n", encoding="utf-8")
            assert vk.confirm_deletes() is True, "the first weaker read is held"
            time.sleep(0.4)
            assert vk.confirm_deletes() is False, "the same bytes after the hold: off"
        assert "kept_copy" in vk.delete_automation("Ask Mod Zz", "hotkey_module")


def test_confirm_deletes_is_never_read_weaker_than_the_file():
    """Review 2026-12-23: ConfirmDeletes is read like the privacy settings —
    on when any value written says yes (a second [MCP] section, a repeated
    key, the Win32 reading of a BOM'd file), a trailing ' ; comment' ignored,
    UTF-16LE read; a file that can't be read, or reads damaged or cut short,
    counts as on and is never cached."""
    with _sandbox() as d:
        ini = d / "logs" / "settings.ini"
        cases = [
            ("utf-16le", "[Privacy]\r\nMode=paths\r\n[MCP]\r\nConfirmDeletes=1\r\n"
                         .encode("utf-16"), True),
            ("bom, [MCP] first", b"\xef\xbb\xbf[MCP]\r\nConfirmDeletes=1\r\n", True),
            ("repeated key, 0 then 1", b"[MCP]\nConfirmDeletes=0\nConfirmDeletes=1\n", True),
            ("second [MCP] section", b"[MCP]\nMaxWaitSeconds=30\n[Privacy]\nMode=paths\n"
                                     b"[MCP]\nConfirmDeletes=1\n", True),
            ("inline comment", b"[MCP]\nConfirmDeletes=1 ; ask first\n", True),
            ("quoted, spaced", b'[mcp]\n confirmdeletes = "Yes" \n', True),
            ("cut in the key", b"[MCP]\nConfirmDel", True),
            ("cut after =", b"[MCP]\nConfirmDeletes=", True),
            ("cut in the header", b"[Privacy]\nMode=paths\n[MC", True),
            ("off", b"[MCP]\nConfirmDeletes=0\n", False),
            ("off, no final line end", b"[MCP]\nConfirmDeletes=0", False),
            ("no key", b"[MCP]\nMaxWaitSeconds=30\n", False),
        ]
        for label, raw, want in cases:
            # A fresh file each time (no earlier clean read to hold against).
            vk._MCP_SETTINGS_CACHE.clear()
            vk._CONFIRM_LAST_GOOD.clear()
            vk._CONFIRM_HELD.clear()
            ini.write_bytes(raw)
            assert vk.confirm_deletes() is want, label
        # A damaged or cut read is never cached: the same stamp read whole later.
        vk._MCP_SETTINGS_CACHE.clear()
        ini.write_bytes(b"[MCP]\nConfirmDel")
        assert vk.confirm_deletes() is True and "confirm_deletes" not in vk._MCP_SETTINGS_CACHE
        # A file that is there but can't be read: on, not cached.
        ini.unlink()
        ini.mkdir()
        try:
            assert vk.confirm_deletes() is True
            assert "confirm_deletes" not in vk._MCP_SETTINGS_CACHE
        finally:
            ini.rmdir()
        assert vk.confirm_deletes() is False, "no file: the default, off"


_ALL_LIBS = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))


def _block_store(kind: str, base: str) -> Path:
    """A FILE where logs\\<kind>\\<Base>\\ (the versions folder) must go, so
    the next bank fails (FileExistsError)."""
    p = vk.REPO_ROOT / "logs" / kind / base
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("not a folder", encoding="utf-8")
    return p


def test_every_change_banks_the_old_file_before_the_swap():
    """Review 2026-12-23: the file a change replaces is kept as a saved
    version BEFORE it is swapped in (_banker, after the load check), on every
    write path; a bank that fails refuses the change with the file exactly as
    it was. Before, the new code went live and then the save failed: an
    error for a change that had happened, and the old code gone."""
    with _sandbox(reload=lambda: True, libs=_ALL_LIBS) as d:
        mac = d / "macros" / "BankMacZz.ahk"
        mac.write_text('#Requires AutoHotkey v2.0\nTrayTip("one")\n', encoding="utf-8")
        vk.create_hotkey_module("Bank Mod Zz", 'TrayTip("one")')
        vk.create_hotkey_module("Bank In Zz", 'TrayTip("one")', isolate=False)
        vk.edit_hotkey_module("Bank Mod Zz", 'TrayTip("one")', 'TrayTip("draft")', draft=True)
        body = d / "hotkeys" / "bodies" / "BankModZz.body.ahk"
        inproc = d / "hotkeys" / "BankInZz.ahk"
        blocks = [_block_store("macro-backups", "BankMacZz"),
                  _block_store("module-backups", "BankModZz"),
                  _block_store("module-backups", "BankInZz")]
        files = {p: p.read_bytes() for p in (mac, body, inproc, d / "hotkeys" / "BankModZz.ahk")}
        calls = {
            "update_macro": lambda: vk.update_macro("Bank Mac Zz",
                                                    '#Requires AutoHotkey v2.0\nTrayTip("2")\n'),
            "edit_macro": lambda: vk.edit_macro("Bank Mac Zz", '"one"', '"two"'),
            "edit_hotkey_module": lambda: vk.edit_hotkey_module("Bank Mod Zz", '"one"', '"two"'),
            "update_hotkey_module": lambda: vk.update_hotkey_module(
                "Bank Mod Zz", body.read_text(encoding="utf-8-sig") + "; more\n"),
            "enable_module": lambda: vk.enable_module("Bank Mod Zz"),
            "create replace": lambda: vk.create_hotkey_module("Bank Mod Zz", 'TrayTip("two")'),
            "edit in-process": lambda: vk.edit_hotkey_module("Bank In Zz", '"one"', '"two"'),
            "create replace in-process": lambda: vk.create_hotkey_module(
                "Bank In Zz", 'TrayTip("two")', isolate=False),
        }
        for label, call in calls.items():
            msg = _refused(call, "couldn't be saved first", "nothing changed")
            assert str(d) not in msg, (label, msg)
            for p, raw in files.items():
                assert p.read_bytes() == raw, (label, p.name)
        assert (d / "hotkeys" / "bodies" / "BankModZz.draft.ahk").exists(), "enable kept the draft"
        # With the store writable again, the old text is a version first.
        for b in blocks:
            b.unlink()
        got = vk.update_macro("Bank Mac Zz", '#Requires AutoHotkey v2.0\nTrayTip("2")\n')
        prev = vk.read_macro_source("Bank Mac Zz", version="previous")
        assert prev["source"] == files[mac].decode("utf-8") and got["previous_source_sha256"], prev


def test_a_delete_is_all_or_nothing():
    """Review 2026-12-23: a delete that fails partway (a body held open by
    an editor) put the module file in the kept copy with no restore.json and
    left the registry listing it. Now every file is moved (data into a
    staging folder, gone for good only at the end) and a failure before the
    reload puts everything back and says nothing was deleted, naming no
    path."""
    with _sandbox(reload=lambda: True, libs=_ALL_LIBS) as d:
        vk.create_hotkey_module("Lock Mod Zz", 'TrayTip("one")')
        module = d / "hotkeys" / "LockModZz.ahk"
        body = d / "hotkeys" / "bodies" / "LockModZz.body.ahk"
        status = vk._body_status_file("LockModZz")
        status.write_text("20261223101500|done", encoding="utf-8")
        index = (d / "hotkeys" / "_index.ahk").read_bytes()
        bmap = (d / "bridge-map.txt").read_bytes()
        with open(body, "rb"):                      # no delete sharing: the move fails
            msg = _refused(lambda: vk.delete_automation("Lock Mod Zz", "hotkey_module",
                                                        confirm=True),
                           "Nothing was deleted", "another program may have it open")
        assert str(d) not in msg and "hotkeys" not in msg, msg
        assert module.exists() and body.exists() and status.exists()
        assert (d / "hotkeys" / "_index.ahk").read_bytes() == index
        assert (d / "bridge-map.txt").read_bytes() == bmap
        deleted = d / "logs" / "deleted"
        assert not deleted.exists() or not any(deleted.iterdir()), list(deleted.iterdir())
        # The FIRST move failing (the module file; a launch macro's only
        # file): the same sentence, no path, and no empty kept-copy folder
        # (it raised the raw PermissionError with both paths).
        vk.create_launch_macro("Lock Mac Zz", ahk_body='TrayTip("one")\n')
        mac = d / "macros" / "LockMacZz.ahk"
        for locked, args in ((module, ("Lock Mod Zz", "hotkey_module")),
                             (mac, ("Lock Mac Zz", "launch_macro"))):
            with open(locked, "rb"):
                msg = _refused(lambda: vk.delete_automation(*args, confirm=True),
                               "Nothing was deleted", "another program may have it open")
            assert str(d) not in msg and locked.name not in msg, msg
            assert locked.exists() and (not deleted.exists() or not any(deleted.iterdir())), \
                (args, list(deleted.iterdir()))
        assert (d / "hotkeys" / "_index.ahk").read_bytes() == index and body.exists()
        assert list(vk.VOICE_MACROS.glob("Lock Mac Zz.lnk")), "its Start Menu entry stays"
        # A workflow: its sheet was staged before the stub's move failed — back too.
        vk.create_workflow("Lock Flow Zz", [("wait", "100", "", "")])
        sheet = d / "workflows" / "LockFlowZz.inputs.csv"
        sheet.write_text("Name\nSmith\n", encoding="utf-8")
        stub = d / "macros" / "LockFlowZz.ahk"
        steps = d / "workflows" / "LockFlowZz.steps.txt"
        lnks = sorted(p.name for p in vk.VOICE_MACROS.glob("*Lock Flow Zz*.lnk"))
        with open(stub, "rb"):
            _refused(lambda: vk.delete_automation("Lock Flow Zz", "workflow"), "Nothing was deleted")
        assert steps.exists() and stub.exists() and sheet.read_text(encoding="utf-8") == "Name\nSmith\n"
        assert sorted(p.name for p in vk.VOICE_MACROS.glob("*Lock Flow Zz*.lnk")) == lnks
        assert not deleted.exists() or not any(deleted.iterdir()), list(deleted.iterdir())
        # Unlocked, both go, and the staging folder never stays behind.
        got = vk.delete_automation("Lock Flow Zz", "workflow")
        assert not sheet.exists() and not stub.exists(), got
        assert not (d / got["kept_copy"] / ".removing").exists(), got
        assert not any(vk.VOICE_MACROS.glob("*Lock Flow Zz*.lnk"))
        # Past the reload, a failed activity-log line (and at the end a failed
        # restore.json) is said in the note, never raised with a path: it is done.

        def no_log(_text):
            raise PermissionError(13, "Access is denied", str(d / "logs" / "created.log"))
        with _patched(log=no_log):
            got = vk.delete_automation("Lock Mod Zz", "hotkey_module")
        assert not module.exists() and not status.exists() and \
            (d / got["kept_copy"] / "restore.json").is_file(), got
        assert "created.log couldn't be written" in got["note"] and str(d) not in got["note"], got
        real_open = open

        def no_restore(p, *a, **kw):
            if str(p).endswith("restore.json"):
                raise PermissionError(13, "Access is denied", str(p))
            return real_open(p, *a, **kw)
        vk.open = no_restore
        try:
            got = vk.delete_automation("Lock Mac Zz", "launch_macro")
        finally:
            del vk.open
        assert not mac.exists() and "restore.json couldn't be written" in got["note"], got
        assert str(d) not in json.dumps(got) and got["kept_copy"].startswith("logs"), got


def test_restore_goes_only_into_the_kind_of_file_it_came_from():
    """Review 2026-12-23: a module's saved version records which file it came
    from (<stamp>_<sha12>.body.ahk / .module.ahk); a restore into the other
    kind (an in-process module file into a body, or back) is refused with
    how to get there, and a create replace that switches kind doesn't promise
    a restore. An old version without the record is told by its content. A
    replace with isolate=False while a draft exists is refused (the draft
    went with no copy)."""
    with _sandbox(reload=lambda: True, libs=_ALL_LIBS) as d:
        name = "Kind Probe Zz"
        body = d / "hotkeys" / "bodies" / "KindProbeZz.body.ahk"
        module = d / "hotkeys" / "KindProbeZz.ahk"
        vk.create_hotkey_module(name, 'TrayTip("iso")')
        # F5: a draft blocks an in-process replace.
        vk.edit_hotkey_module(name, '"iso"', '"draftcode"', draft=True)
        draft = d / "hotkeys" / "bodies" / "KindProbeZz.draft.ahk"
        live = body.read_bytes()
        _refused(lambda: vk.create_hotkey_module(name, 'TrayTip("inproc")', isolate=False),
                 "enable_module(name, discard=True)", "Nothing was changed")
        assert draft.exists() and body.read_bytes() == live
        vk.enable_module(name, discard=True)
        # isolated -> in-process: the body is kept as a 'body' version.
        r = vk.create_hotkey_module(name, 'TrayTip("inproc")', isolate=False)
        assert "restore='previous'" not in r["note"] and "isolate=True" in r["note"], r
        assert r["previous_body_sha256"] == vk._text_sha256(live.decode("utf-8-sig")), r
        names = [p.name for _s, _h, p in vk._version_files("module-backups", "KindProbeZz")]
        assert names and names[0].endswith(".body.ahk"), names
        inproc = module.read_bytes()
        _refused(lambda: vk.update_hotkey_module(name, restore="previous"),
                 "an isolated body", "isolate=True", "Nothing was changed")
        assert module.read_bytes() == inproc and not body.exists()
        rd = vk.read_hotkey_module(name, version="previous")
        assert "recreate" in rd["note"] and "restore=" not in rd["note"], rd
        # in-process -> isolated: the module file is kept as a 'module' version.
        r = vk.create_hotkey_module(name, 'TrayTip("iso again")')
        assert "isolate=False" in r["note"] and "restore='previous'" not in r["note"], r
        again = body.read_bytes()
        _refused(lambda: vk.update_hotkey_module(name, restore="previous"),
                 "in-process module file", "isolate=False")
        _refused(lambda: vk.update_hotkey_module(name, restore="previous", draft=True),
                 "in-process module file")
        assert body.read_bytes() == again and "TrayTip(\"inproc\")" not in again.decode("utf-8-sig")
        # The same kind still restores: an edit of the body, undone.
        vk.edit_hotkey_module(name, '"iso again"', '"iso 3"')
        back = vk.update_hotkey_module(name, restore="previous")
        assert body.read_bytes().decode("utf-8-sig") == again.decode("utf-8-sig"), back
        assert "told from its content" not in back.get("note", ""), back
        # A version from before the record: told by its content (the combo).
        vdir = vk._versions_dir("module-backups", "KindProbeZz")
        key = vk._module_bridge_key("KindProbeZz")
        old_mod = f"^!+{key}:: {{\n    TrayTip(\"old\")\n}}\n"
        old_body = body.read_text(encoding="utf-8-sig").replace('"iso again"', '"older"')
        for n, txt in enumerate((old_mod, old_body), 1):
            (vdir / f"20200101-00000{n}-000_{vk._text_sha256(txt)[:12]}.ahk") \
                .write_text(txt, encoding="utf-8")
        _refused(lambda: vk.update_hotkey_module(name, restore=vk._text_sha256(old_mod)[:12]),
                 "in-process module file")
        ok = vk.update_hotkey_module(name, restore=vk._text_sha256(old_body)[:12])
        assert "told from its content" in ok["note"] and '"older"' in body.read_text(
            encoding="utf-8-sig"), ok
        # With no bridge-map key (a hand-wired in-process module) there is no
        # combo to find: the body is told by its BodySingleInstance call, and
        # an old in-process version is a module (it was read as a body, and
        # its restore refused).
        untagged = Path("20200101-000003-000_abcdef012345.ahk")
        assert vk._version_kind(untagged, 'F13::TrayTip("old")\n', "") == ("module", True)
        assert vk._version_kind(untagged, old_body, "") == ("body", True)
        assert vk._version_kind(untagged, old_mod, key) == ("module", True)


def _run_body_for_real(body: Path) -> subprocess.CompletedProcess:
    """Run a sandbox body as a workflow's module step runs it (a REAL run,
    VkModuleScoped: no notice window, BodySingleInstance writes its last-run
    line), never a test or dry run."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("VOICEKIT_TEST", "VOICEKIT_RUN_SCRIPT", "VOICEKIT_RESULT_FILE")}
    env["VOICEKIT_MODULE_SCRIPT"] = str(body)
    return subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(body)], env=env,
                          capture_output=True, text=True, timeout=30)


def test_a_draft_only_modules_placeholder_fails_a_module_step():
    """Review 2026-12-23: a module created as a draft gets a placeholder
    body until enable_module. It ends with DRAFT_PLACEHOLDER_EXIT (not 0), so
    a workflow's module step stops ('Module ... failed (exit code 4)')
    instead of carrying on, and it leaves no last-run line (the real
    AutoHotkey run here)."""
    with _sandbox(reload=lambda: True, libs=_ALL_LIBS) as d:
        vk.create_hotkey_module("Place Probe Zz", 'TrayTip("real")', draft=True)
        body = d / "hotkeys" / "bodies" / "PlaceProbeZz.body.ahk"
        r = _run_body_for_real(body)
        assert r.returncode == vk.DRAFT_PLACEHOLDER_EXIT != 0, (r.returncode, r.stdout)
        assert not vk._body_lastrun_file("PlaceProbeZz").exists(), "the placeholder left a last run"
        mod = next(e for e in vk.list_automations()["hotkey_modules"]
                   if e["name"] == "Place Probe Zz")
        assert mod.get("not_run_since_edit") is True, mod


def test_lastrun_stamp_ahk_writes_reads_as_run_in_python():
    """Review 2026-12-23: the last-run line's body mtime is written by the
    REAL AutoHotkey (BodySingleInstance: FileGetTime(A_ScriptFullPath, 'M'))
    and compared by _lastrun_fields. A body run for real after an edit must
    read as run, for a summer and a winter mtime alike (AutoHotkey and
    Python can disagree by the daylight-saving hour; the tolerance absorbs
    it), and an edit after the run must read as not run since."""
    from datetime import datetime
    with _sandbox(reload=lambda: True, libs=_ALL_LIBS) as d:
        vk.create_hotkey_module("Stamp Probe Zz", "x := 1")
        body = d / "hotkeys" / "bodies" / "StampProbeZz.body.ahk"
        for when in (datetime(2026, 7, 1, 12, 0, 0), datetime(2026, 1, 15, 12, 0, 0)):
            t = when.timestamp()
            os.utime(body, (t, t))
            r = _run_body_for_real(body)
            assert r.returncode == 0, r.stdout + r.stderr
            got = vk._lastrun_fields("StampProbeZz", with_run=True)
            assert "not_run_since_edit" not in got, (when, got,
                                                     vk._body_lastrun_file("StampProbeZz")
                                                     .read_text(encoding="utf-8-sig"))
            assert got["last_real_run"]["via"] == "workflow", got
            os.utime(body, (t + 120, t + 120))
            assert vk._lastrun_fields("StampProbeZz")["not_run_since_edit"] is True


def test_validate_fails_fast_on_a_load_warning_and_parks_its_module():
    """Karbon File feedback item 4b: AutoHotkey v2 shows DEFAULT load
    warnings as a dialog even under /validate, so a check of a file that
    used a never-assigned name hung its full bound and blamed #Warn. With
    lib\\ValidateWarnings.ahk passed by /include the warning comes back as
    text at once and fails the check; a file with its own #Warn keeps the old
    behaviour (its directive wins); the master's preflight parks a module
    whose warning fails it exactly like a load error."""
    with _sandbox() as d:
        hk = d / "hotkeys"
        f = d / "fx_unassigned.ahk"
        f.write_text("#Requires AutoHotkey v2.0\nx := 1\nMsgBox(neverAssignedW)\n", encoding="utf-8")
        t0 = time.monotonic()
        ok, err = vk.validate_ahk(str(f))
        assert time.monotonic() - t0 < 8, "a warning must not wait out the bound"
        assert not ok and f"{f} (3) : ==> Warning:" in err and "neverAssignedW" in err, err
        assert not err.startswith(vk.VALIDATE_BLOCKED), err
        hinted = vk._explain_ahk_error(err)
        assert "Hint:" in hinted and "edits=[" in hinted, hinted
        # Its own #Warn decides: here, warnings off — the check passes.
        f.write_text("#Requires AutoHotkey v2.0\n#Warn All, Off\nMsgBox(neverAssignedW)\n",
                     encoding="utf-8")
        assert vk.validate_ahk(str(f)) == (True, "")
        # Load errors are unchanged (exit 2, text first).
        f.write_text('#Requires AutoHotkey v2.0\nMsgBox("a"\n', encoding="utf-8")
        ok, err = vk.validate_ahk(str(f))
        assert not ok and err.startswith(f"{f} (2) : ==> "), err
        # _error_module reads a warning line like a load error.
        line = "C:\\VK\\hotkeys\\Foo.ahk (12) : ==> Warning: This global variable appears..."
        assert vk._error_module(line) == "hotkeys\\Foo.ahk"

        (d / "VoiceKit.ahk").write_text(
            '#Requires AutoHotkey v2.0\n#Include "%A_ScriptDir%\\hotkeys\\_index.ahk"\n',
            encoding="utf-8")
        (hk / "Keep.ahk").write_text("keepProbe := 1\n", encoding="utf-8")
        (hk / "Unassigned.ahk").write_text("unProbe := neverAssignedW2\n", encoding="utf-8")
        (hk / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n"
            '#Include "%A_ScriptDir%\\hotkeys\\Keep.ahk"\n'
            '#Include "%A_ScriptDir%\\hotkeys\\Unassigned.ahk"\n', encoding="utf-8")
        reasons: dict = {}
        t0 = time.monotonic()
        ok, parked, err = vk.master_preflight(reasons)
        assert ok and parked == ["hotkeys\\Unassigned.ahk"], (ok, parked, err)
        assert time.monotonic() - t0 < 15, "parking a warning must not wait out the bound"
        assert "==> Warning:" in reasons["hotkeys\\Unassigned.ahk"], reasons
        txt = (hk / "_index.ahk").read_text(encoding="utf-8-sig")
        assert '; #Include "%A_ScriptDir%\\hotkeys\\Unassigned.ahk"' in txt, txt
        assert '\n#Include "%A_ScriptDir%\\hotkeys\\Keep.ahk"' in txt, txt


def test_inprocess_module_checked_alone_may_call_what_the_master_defines():
    """An in-process module (isolate=False) is load-checked ON ITS OWN, but
    runs inside VoiceKit.ahk beside lib\\_Common.ahk — a call to Notify there
    reads as a never-assigned variable when the file is checked alone
    (measured on a real module). With load warnings now failing the check,
    a warning about a name the master's include chain defines is let
    through (the master reload checks it in context); any other name still
    fails, at once, with the warning text."""
    with _sandbox(reload=lambda: True) as d:
        (d / "VoiceKit.ahk").write_text(
            '#Requires AutoHotkey v2.0\n#Include "%A_ScriptDir%\\lib\\_Common.ahk"\n'
            '#Include "%A_ScriptDir%\\hotkeys\\_index.ahk"\n', encoding="utf-8")
        assert "notify" in vk._master_provided()
        got = vk.create_hotkey_module("Inproc Notify Zz", 'Notify("hi")', isolate=False)
        assert got["reload_status"] == "reloaded", got
        assert not (d / vk._body_rel("InprocNotifyZz")).exists(), "in-process: no body file"
        got = vk.edit_hotkey_module("Inproc Notify Zz", 'Notify("hi")',
                                    'Notify("hi")\n    EnsureDir(A_Temp)')
        assert got["body_sha256"], got
        t0 = time.monotonic()
        e = _refused(lambda: vk.edit_hotkey_module("Inproc Notify Zz", 'Notify("hi")',
                                                   'Notify("hi")\n    NoSuchHelperZz(1)'),
                     "==> Warning:", "NoSuchHelperZz", "nothing was written")
        assert time.monotonic() - t0 < 8
        # The Notify warning that came with it is the master's name, not the
        # problem: left out of the text, and the Hint names the real one.
        assert "Specifically: Notify" not in e, e
        assert "Hint: nothing defines or assigns 'NoSuchHelperZz'" in e, e
        cur = vk.read_hotkey_module("Inproc Notify Zz")["body"]
        vk.update_hotkey_module("Inproc Notify Zz", cur.replace('Notify("hi")', 'Notify("ho")'))
        # The chain holds THIS module as it is on disk: renaming a function it
        # still calls must be refused here, not pass on the stale definition
        # (and then park + roll back + reload twice at the master reload).
        key = vk.read_hotkey_module("Inproc Notify Zz")["bridge_key"][-1].lower()
        vk.update_hotkey_module(
            "Inproc Notify Zz",
            f"#Requires AutoHotkey v2.0\nInprocHelperZz() {{\n    Notify(\"x\")\n}}\n"
            f"^!+{key}:: {{\n    InprocHelperZz()\n}}\n")
        assert "inprochelperzz" in vk._master_provided()
        target = d / "hotkeys" / "InprocNotifyZz.ahk"
        assert "inprochelperzz" not in vk._master_provided(exclude=target)
        before = target.read_bytes()
        e = _refused(lambda: vk.edit_hotkey_module("Inproc Notify Zz", "InprocHelperZz() {",
                                                   "InprocHelperRenamedZz() {"),
                     "InprocHelperZz", "nothing was written")
        assert target.read_bytes() == before, e
        # The same names in a file checked as itself (no master around it) fail.
        f = d / "fx_alone.ahk"
        f.write_text("#Requires AutoHotkey v2.0\nF() {\n  Notify(1)\n}\n", encoding="utf-8")
        assert not vk.validate_ahk(str(f))[0]
        assert vk.validate_ahk(str(f), provided=vk._master_provided())[0]


def test_live_edits_check_a_copy_and_move_it_into_place():
    """Karbon File feedback item 6: an edit used to write the module in place
    and THEN load-check it — a press during the check ran the unchecked file
    (a user got 'local variable not assigned' between two splices). Now the
    copy beside it (not .ahk, so no scanner sees it) is checked and moved
    over the file only once it passed; the error names the real file at the
    line the real file has; no copy is ever left behind."""
    seen = []
    real_validate = vk.validate_ahk

    def spy(path, *a, **k):
        p = Path(path)
        seen.append((p, live.read_bytes() if live.exists() else None))
        return real_validate(path, *a, **k)

    with _sandbox(reload=lambda: True) as d:
        vk.create_hotkey_module("Swap Probe Zz", 'TrayTip("one")')
        live = d / "hotkeys" / "bodies" / "SwapProbeZz.body.ahk"
        before = live.read_bytes()
        with _patched(validate_ahk=spy):
            vk.edit_hotkey_module("Swap Probe Zz", 'TrayTip("one")', 'TrayTip("two")')
        (checked, during), = seen
        assert checked.parent == live.parent and checked.name.endswith(".vkcheck.tmp"), checked
        assert checked.name.startswith(live.name) and checked.suffix != ".ahk"
        assert during == before, "the live file must be untouched while its copy is checked"
        assert b'TrayTip("two")' in live.read_bytes()

        # A breaking edit: the error names the REAL file at the real line,
        # the copy's name never appears, and the file is byte-identical.
        good = live.read_bytes()
        n = live.read_text(encoding="utf-8-sig").split("\n").index('TrayTip("two")') + 1
        e = _refused(lambda: vk.edit_hotkey_module("Swap Probe Zz", 'TrayTip("two")',
                                                   'TrayTip("two"'),
                     f"{live} ({n}) : ==>", "nothing was written")
        assert ".vkcheck" not in e, e
        assert live.read_bytes() == good
        # The hints still work on a copy: they read the failing line from the
        # copy the error names (the real file still holds the old text).
        e = _refused(lambda: vk.edit_hotkey_module("Swap Probe Zz", 'TrayTip("two")',
                                                   'TrayTip("say ""hi""")'),
                     "nothing was written", vk._QUOTE_HINT)
        assert ".vkcheck" not in e, e

        # Someone else's write landing DURING the load check (two sessions are
        # two server processes): re-read before the rename, refused, theirs kept.
        def racing(path, *a, **k):
            if ".vkcheck" in str(path):
                live.write_bytes(live.read_bytes().replace(b'TrayTip("two")', b'TrayTip("x")'))
            return real_validate(path, *a, **k)
        with _patched(validate_ahk=racing):
            _refused(lambda: vk.edit_hotkey_module("Swap Probe Zz", 'TrayTip("two")',
                                                   'TrayTip("mine")'),
                     "changed while this change was being load-checked", "Nothing was changed",
                     "read_hotkey_module")
        assert b'TrayTip("x")' in live.read_bytes() and b"mine" not in live.read_bytes()
        live.write_bytes(good)

        # A create REPLACE rewrites a live module too: launcher and body are
        # checked as copies, the live files untouched until both passed.
        launcher = d / "hotkeys" / "SwapProbeZz.ahk"
        lb = launcher.read_bytes()
        seen.clear()
        with _patched(validate_ahk=spy):
            rep = vk.create_hotkey_module("Swap Probe Zz", 'TrayTip("five")')
        assert len(seen) == 2 and all(p.name.endswith(".vkcheck.tmp") and during == good
                                      for p, during in seen), seen
        assert rep["body_sha256"] == vk.read_hotkey_module("Swap Probe Zz")["body_sha256"]
        _refused(lambda: vk.create_hotkey_module("Swap Probe Zz", 'TrayTip("six"'),
                 "nothing was changed")
        assert launcher.read_bytes() == lb and b'TrayTip("five")' in live.read_bytes()

        # update_hotkey_module / update_macro / edit_macro go the same way.
        mac = d / "macros" / "SwapMacZz.ahk"
        mac.write_bytes(b'#Requires AutoHotkey v2.0\nTrayTip("one")\n')
        seen.clear()
        live = mac
        with _patched(validate_ahk=spy):
            vk.update_macro("Swap Mac Zz", '#Requires AutoHotkey v2.0\nTrayTip("two")\n')
            vk.edit_macro("Swap Mac Zz", 'TrayTip("two")', 'TrayTip("three")')
            live = d / "hotkeys" / "bodies" / "SwapProbeZz.body.ahk"
            cur = vk.read_hotkey_module("Swap Probe Zz")["body"]
            vk.update_hotkey_module("Swap Probe Zz", cur.replace("five", "four"))
        assert b"four" in live.read_bytes()
        assert len(seen) == 3 and all(p.name.endswith(".vkcheck.tmp") for p, _ in seen), seen
        assert seen[0][1] == b'#Requires AutoHotkey v2.0\nTrayTip("one")\n'
        e = _refused(lambda: vk.update_macro("Swap Mac Zz", '#Requires AutoHotkey v2.0\nx := (\n'),
                     str(mac), "left exactly as it was")
        assert ".vkcheck" not in e, e
        leftovers = [p for p in d.rglob("*") if ".vkcheck" in p.name]
        assert not leftovers, leftovers

    # A workflow replace too (steps file + stub): both written as copies, the
    # stub's copy checked, and only then both moved into place.
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d, _patched(make_shortcut=lambda *a, **k: None):
        vk.create_workflow("Swap Flow Zz", [("wait", "100", "", "")])
        live = d / "workflows" / "SwapFlowZz.steps.txt"
        stub = d / "macros" / "SwapFlowZz.ahk"
        sb = live.read_bytes()
        seen.clear()
        with _patched(validate_ahk=spy):
            vk.create_workflow("Swap Flow Zz", [("wait", "200", "", "")])
        (checked, during), = seen
        assert checked.parent == stub.parent and checked.name.startswith(stub.name), seen
        assert checked.name.endswith(".vkcheck.tmp") and during == sb, seen
        assert "200" in live.read_text(encoding="utf-8-sig")
        assert not [p for p in d.rglob("*") if ".vkcheck" in p.name]


def test_expected_sha256_refuses_a_file_changed_since_it_was_read():
    """Karbon File feedback item 5: two sessions editing one module collided
    unnoticed. The read tools return the hash every edit already returned
    (LF, no BOM, UTF-8 — so a CRLF re-save keeps it), and edit/update take it
    back as expected_sha256: a mismatch refuses with nothing changed."""
    with _sandbox(reload=lambda: True) as d:
        vk.create_hotkey_module("Sha Probe Zz", 'TrayTip("one")')
        r = vk.read_hotkey_module("Sha Probe Zz")
        assert r["body_sha256"] == vk._text_sha256(r["body"])
        got = vk.edit_hotkey_module("Sha Probe Zz", 'TrayTip("one")', 'TrayTip("two")',
                                    expected_sha256=r["body_sha256"])
        assert got["body_sha256"] == vk.read_hotkey_module("Sha Probe Zz")["body_sha256"]
        live = d / "hotkeys" / "bodies" / "ShaProbeZz.body.ahk"
        # Someone else edits it (and saves CRLF — the hash ignores that).
        live.write_bytes(live.read_bytes().replace(b'TrayTip("two")', b'TrayTip("theirs")')
                         .replace(b"\n", b"\r\n"))
        theirs = live.read_bytes()
        for call in (
                lambda: vk.edit_hotkey_module("Sha Probe Zz", 'TrayTip("theirs")', "x := 1",
                                              expected_sha256=got["body_sha256"]),
                lambda: vk.update_hotkey_module("Sha Probe Zz", 'TrayTip("mine")',
                                                expected_sha256=got["body_sha256"].upper())):
            _refused(call, "changed since you read it", "Nothing was changed",
                     "read_hotkey_module")
            assert live.read_bytes() == theirs
        fresh = vk.read_hotkey_module("Sha Probe Zz")["body_sha256"]
        assert fresh == vk._text_sha256(theirs.decode("utf-8-sig"))
        up = vk.update_hotkey_module("Sha Probe Zz", vk.read_hotkey_module("Sha Probe Zz")["body"]
                                     .replace("theirs", "mine"), expected_sha256=fresh)
        assert up["body_sha256"] == vk.read_hotkey_module("Sha Probe Zz")["body_sha256"]

        mac = d / "macros" / "ShaMacZz.ahk"
        mac.write_bytes(b'#Requires AutoHotkey v2.0\r\nTrayTip("one")\r\n')
        h = vk.read_macro_source("Sha Mac Zz")["source_sha256"]
        assert h == vk._text_sha256('#Requires AutoHotkey v2.0\nTrayTip("one")\n')
        e1 = vk.edit_macro("Sha Mac Zz", 'TrayTip("one")', 'TrayTip("two")', expected_sha256=h)
        _refused(lambda: vk.update_macro("Sha Mac Zz", 'TrayTip("x")', expected_sha256=h),
                 "changed since you read it", "read_macro_source")
        u = vk.update_macro("Sha Mac Zz", '#Requires AutoHotkey v2.0\nTrayTip("3")\n',
                            expected_sha256=e1["source_sha256"])
        assert u["source_sha256"] == vk.read_macro_source("Sha Mac Zz")["source_sha256"]
        _refused(lambda: vk.edit_macro("Sha Mac Zz", 'TrayTip("3")', 'TrayTip("4")',
                                       expected_sha256=e1["source_sha256"]),
                 "changed since you read it")
        # Omitted (or blank) means "don't check" — today's behaviour.
        vk.edit_macro("Sha Mac Zz", 'TrayTip("3")', 'TrayTip("4")', expected_sha256="")

        # The creates return the same hash, so a first edit needs no read.
        c = vk.create_launch_macro("Sha New Zz", ahk_body='TrayTip("n")')
        assert c["source_sha256"] == vk.read_macro_source("Sha New Zz")["source_sha256"]
        vk.edit_macro("Sha New Zz", 'TrayTip("n")', 'TrayTip("m")',
                      expected_sha256=c["source_sha256"])
        c = vk.create_hotkey_module("Sha New Hk Zz", 'TrayTip("n")', isolate=False)
        assert c["body_sha256"] == vk.read_hotkey_module("Sha New Hk Zz")["body_sha256"]


def test_saved_code_refuses_a_string_assigned_to_base():
    """Karbon File feedback item 11: `obj.base := "text"` passes the load
    check and fails at run time (measured: TypeError 'Expected an Object but
    got a String.'; an object literal's `base: "x"` -> ValueError 'Invalid
    base.'). Code the MCP saves is checked for it statically; an object on
    the right, a Map key, a comment or a string mentioning it are fine, and
    an edit is never blocked by such a line it didn't write."""
    flagged = ['o.base := "text"', "o.Base := 5", 'cfg.base:=""',
               'o := {kind: "x", base: "y"}', "o := {base: 3}", '    base: "x",',
               'x := 1, o.base := "t"  ; trailing']
    clean = ["o.base := proto", "o.base := {}", 'm["base"] := "fine"', '; o.base := "x"',
             's := "o.base := 1"', "o := {base: proto}", "x := c ? base : 1",
             '/*\no.base := "x"\n*/', "o.baseName := 'x'", "o.base := Object()",
             # A continuation section is text (a browser body's JS/JSON).
             "js := \"\n(\nconst cfg = {\n  base: 'https://x',\n};\n)\"",
             "html := \"\n( Join`n\n  {base: 1}\n)\""]
    for c in flagged:
        assert vk._base_assignments(c), c
    for c in clean:
        assert not vk._base_assignments(c), c
    # ... but code after the section's ')' is code again.
    assert vk._base_assignments("t := \"\n(\nbase: 1\n)\"\no.base := 2") == [(5, "o.base := 2")]
    with _sandbox(reload=lambda: True) as d:
        _refused(lambda: vk.create_hotkey_module("Base Probe Zz", 'x := 1\no := {}\no.base := "t"'),
                 "line 3 of ahk_body", "prototype", "Nothing was changed")
        assert not (d / "hotkeys" / "BaseProbeZz.ahk").exists()
        _refused(lambda: vk.create_launch_macro("Base Mac Zz", ahk_body='o := {base: "x"}'),
                 "line 1 of ahk_body", "Invalid base.")
        assert not (d / "macros" / "BaseMacZz.ahk").exists()
        vk.create_hotkey_module("Base Probe Zz", 'o := {}\nTrayTip("one")')
        e = _refused(lambda: vk.edit_hotkey_module("Base Probe Zz", 'TrayTip("one")',
                                                   'o.base := "t"'),
                     "assigns a value to 'base'", 'o.base := "t"')
        cur = vk.read_hotkey_module("Base Probe Zz")["body"]
        _refused(lambda: vk.update_hotkey_module("Base Probe Zz", cur + 'o.base := "u"\n'),
                 "of code")
        # A file that already has such a line can still be edited elsewhere.
        mac = d / "macros" / "BaseOldZz.ahk"
        mac.write_bytes(b'#Requires AutoHotkey v2.0\nf() {\n  o := {}\n  o.base := "t"\n}\n'
                        b'TrayTip("one")\n')
        vk.edit_macro("Base Old Zz", 'TrayTip("one")', 'TrayTip("two")')
        _refused(lambda: vk.edit_macro("Base Old Zz", 'TrayTip("two")',
                                       'TrayTip("two")\nf2() {\n  p := {}\n  p.base := 1\n}'),
                 "line 9 of BaseOldZz.ahk")
        _refused(lambda: vk.update_macro("Base Old Zz", '#Requires AutoHotkey v2.0\no := {base: 1}'),
                 "line 2 of ahk_source")
    # A snippet that does it gets a Hint naming base as the prototype.
    out = vk._explain_ahk_error("UNCAUGHT TypeError: Expected an Object but got a String. "
                                "— snippet line 2", code='o := {}\no.base := "t"')
    assert "Hint:" in out and "prototype" in out, out
    out = vk._explain_ahk_error("UNCAUGHT TypeError: Expected an Object but got a String. "
                                "— snippet line 1", code='x := StrLen(5).y')
    assert "prototype" not in out, out
    r = vk.run_ahk_snippet('o := {}\no.base := "t"', 20)
    assert r["exit_code"] == 3 and "prototype" in (r.get("errors") or ""), r


def test_run_ahk_snippet_runs_and_reports():
    """run_ahk_snippet: one-off code in a throwaway process, reporting through
    the Out() file channel (GUI-subsystem stdout is not trustworthy). Uses the
    REAL repo root so the pre-included lib files resolve; the snippet itself
    only writes inside its temp folder, so this stays non-invasive."""
    got = vk.run_ahk_snippet('Out("hello " (1+1))\nOut("second line")')
    assert got["exit_code"] == 0 and got["timed_out"] is False, got
    assert got["output"] == "hello 2\nsecond line", got

    # ExitApp code comes back as-is.
    assert vk.run_ahk_snippet("ExitApp(7)")["exit_code"] == 7

    # The pre-included libs really are there (UiaControlTypeName needs no COM).
    got = vk.run_ahk_snippet('Out(UiaControlTypeName(50000))')
    assert got["output"] == "Button", got

    # A snippet that won't load reports the error instead of pretending.
    got = vk.run_ahk_snippet("this is not ahk(")
    assert got["exit_code"] not in (0, None), got
    assert got["errors"], "the load error text must come back"
    # An unclosed bracket on the last line: AutoHotkey joins the server's own
    # closing ExitApp(0) on, and the excerpt must not show it as the caller's.
    got = vk.run_ahk_snippet('Out("a" "b"')
    assert got["exit_code"] == 2 and "Specifically" in got["errors"], got
    assert "ExitApp" not in got["errors"], got["errors"]
    assert "errors" not in vk.run_ahk_snippet("Out(1)"), "no empty errors field"

    # A wedged snippet is killed at the timeout, and the partial log survives.
    got = vk.run_ahk_snippet('Out("started")\nSleep(60000)', timeout_s=2)
    assert got["timed_out"] is True, got
    assert got["output"] == "started", got

    try:
        vk.run_ahk_snippet("   ")
        assert False, "empty code must be refused"
    except vk.VoiceKitError:
        pass


def test_run_ahk_snippet_surfaces_uncaught_errors():
    """2026-08-03 feedback: an uncaught AHK error left NOTHING behind — a
    GUI-subsystem process pops a modal error dialog (measured: /ErrorStdOut
    covers load errors only), so the snippet sat the whole timeout and the
    report was empty; a real session lost 20 minutes binary-searching its own
    code with Out() markers. The prelude's OnError must turn that into an
    immediate exit 3 that names the error and the SNIPPET's own line, keeps
    everything Out() wrote before it, and never waits for the timeout."""
    t0 = time.time()
    got = vk.run_ahk_snippet('Out("step1")\nv := ""\nv.NoSuchMethod()\nOut("never")',
                             timeout_s=30)
    assert time.time() - t0 < 20, "an uncaught error must exit at once, not wait out the timeout"
    assert got["timed_out"] is False and got["exit_code"] == 3, got
    assert got["output"].startswith("step1\n"), "Out() lines before the error must survive"
    assert "never" not in got["output"], got
    assert "NoSuchMethod" in got["output"] and "snippet line 3" in got["output"], got
    assert "NoSuchMethod" in got["errors"], "the error must also land in 'errors'"
    assert "uncaught" in got.get("note", "").lower(), got

    # The reported case verbatim: StrSplit on an object (what UiaRect returns).
    got = vk.run_ahk_snippet('StrSplit({x: 1}, ",")')
    assert got["exit_code"] == 3 and "StrSplit" in got["errors"], got
    assert "snippet line 1" in got["errors"], got

    # Load errors point at the snippet's own line too, not line ~67 of the
    # generated wrapper file.
    got = vk.run_ahk_snippet('Out("fine")\nif (')
    assert got["exit_code"] == 2, got
    assert "snippet line 2" in got["errors"], got


def test_run_ahk_snippet_out_serializes_objects():
    """Out() takes any value now. It used to be a bare FileAppend, so the
    natural move — Out(UiaRect(el)) — THREW inside Out and fed the silent
    uncaught-error hole above. Objects print their properties (alphabetical:
    OwnProps enumeration order), arrays and Maps their items, and COM
    wrappers at least their type name instead of a crash."""
    got = vk.run_ahk_snippet(
        'Out({x: 12, y: 34, w: 100, h: 40})\n'
        'Out([1, 2, "three"])\n'
        'Out(Map("a", 1))\n'
        'Out(3.5)')
    assert got["exit_code"] == 0 and got["timed_out"] is False, got
    lines = got["output"].split("\n")
    assert lines[0].startswith("{") and lines[0].endswith("}"), got
    for prop in ("x: 12", "y: 34", "w: 100", "h: 40"):
        assert prop in lines[0], got
    assert lines[1] == "[1, 2, three]", got
    assert lines[2] == "Map{a: 1}", got
    assert lines[3] == "3.5", got


# A module written to trip a naive cutter: strings and continuation sections
# holding braces, parens and quotes, a call that looks like a definition, a
# definition whose '{' sits below a comment, wrapped parameter lists, an
# object-literal default, fat arrows continued on the next line, a nested
# function inside a TOP-LEVEL block, hotkeys (one-line, braced, stacked
# above a block, remaps) and hotstrings (text, a section of text, X), labels,
# directives and block comments at the top level.
_MODULE_TRICKY = r'''#Requires AutoHotkey v2.0
#SingleInstance Force
#Include "%A_ScriptDir%\..\..\lib\_Common.ahk"
BodySingleInstance("Karbon")
global CFG := Map("a", 1), Other := 2
count := 0, total := "x := 1"
msg := "
(
  a line with ( and { and "quotes
  KF_Fake() {
)"
Persistent()
if !FileExist("x") {
    made := 1
    Foo() {      ; nested function in a block - top level code
    }
}
/*
Commented() {
}
*/
^!k:: {
    local1 := 1
    KF_Go()
}
F2::KF_Go()
a::b
::btw::by the way (
:X:qq::KF_Go()
Label1:
KF_Go(x := "a;b", y := {k: 1}) {   ; a def with an object default
    s := "brace } in string"
    t := 'it''s'
    return x
}
KF_Arrow(a, b) => a
    + b
KF_Arrow2(a) =>
    a * 2
KF_Wrap(a,
        b := ")")
{
    return a b
}
class KF_Thing extends Object {
    static v := "{"
    M() => 1
}
class KF_Next
{
    x := 1
}
KF_Fn() {
    x := "
    (
    } not a brace ) really
    )"
    return x
}
#HotIf WinActive("ahk_exe chrome.exe")
^!j::
^!l::
{
    Nested() {
        return 1
    }
}
#HotIf
::sig::
(
Best regards,
  Gav (the "boss") {
)
Later(a)   ; a call, then a def with its brace after a comment
KF_Late(a)
; the brace is below
{
    /* a block comment inside
    } fake */
    return a
}
KF_Arr(a) => a
    ; a comment between
    . "x"
items := [
    "a",
    "b"
]
ExitApp(0)
'''


def test_snippet_module_definitions_only_keeps_line_numbers():
    """run_ahk_snippet(include_module=...) includes a module's DEFINITIONS
    only (2026-10-14 feedback: a body was cut at a comment marker by hand ~15
    times to try one function). The cutter must keep every function and
    class whole, blank everything else line for line, and never be fooled by
    braces in strings, continuation sections, hotkey blocks or comments."""
    r = vk._ahk_definitions_only(_MODULE_TRICKY)
    src = _MODULE_TRICKY.split("\n")
    assert len(r["lines"]) == len(src), "line numbers must survive"
    kept = {i + 1 for i, ln in enumerate(r["lines"]) if ln}
    # Line 3: the #Include, left for the caller to resolve; 31-59: KF_Go to
    # KF_Fn; 75-84: KF_Late (its '{' below a comment) and KF_Arr (continued
    # past a comment line). Nothing else.
    want = {3} | set(range(31, 60)) | set(range(75, 85))
    assert kept == want, (sorted(kept - want), sorted(want - kept))
    for i in kept:                                      # kept lines are verbatim
        assert r["lines"][i - 1] == src[i - 1], i
    assert r["functions"] == [("KF_Go", 31), ("KF_Arrow", 36), ("KF_Arrow2", 38),
                              ("KF_Wrap", 40), ("KF_Fn", 53), ("KF_Late", 75),
                              ("KF_Arr", 82)], r["functions"]
    assert r["classes"] == [("KF_Thing", 45), ("KF_Next", 49)], r["classes"]
    # Top-level code's globals (a hotkey block's locals are not among them).
    assert r["assigned"] == ["CFG", "Other", "count", "total", "msg", "made", "items"], \
        r["assigned"]
    assert r["includes"] == [2], r["includes"]
    # Every blanked code line is counted (comments and blank lines aren't).
    code_lines = {i + 1 for i, ln in enumerate(src) if ln.strip()
                  and not ln.strip().startswith(";")} - set(range(18, 22))
    assert r["dropped"] == len(code_lines - kept), (r["dropped"], len(code_lines - kept))
    # Small shapes on their own.
    one = vk._ahk_definitions_only("F() {\n}\nG() => 1\n-1\nx := 2\n")
    assert [bool(x) for x in one["lines"]] == [True, True, True, True, False, False], one
    assert one["assigned"] == ["x"], one       # '-1' continued G's expression (v2's rule)
    call = vk._ahk_definitions_only("Setup()\nRun2()\n")
    assert call["functions"] == [] and call["dropped"] == 2, call
    crlf = vk._ahk_definitions_only("x := 1\r\nF() {\r\n  return 1\r\n}\r\n")
    assert crlf["lines"][1:4] == ["F() {\r", "  return 1\r", "}\r"], crlf


def _snippet_libs():
    return ("_Common.ahk", "Browser.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")


def test_run_ahk_snippet_include_module():
    """include_module end to end, in a sandbox: the body's functions and
    class are callable, its startup code never runs (a marker file stays
    absent, the hotkey's block too), a global its startup would have set is
    reported unset and works once the snippet sets it, its #Include of
    _Common.ahk is dropped (the prelude has it) while a helper include is
    made absolute, and an error INSIDE the module names the real file and
    line — never the temp copy. An isolate=False module includes its module
    file. The snippet's own line numbers still count from its first line."""
    with _sandbox(reload=None, libs=_snippet_libs()) as d:
        bodies = Path(d) / "hotkeys" / "bodies"
        bodies.mkdir(parents=True)
        (Path(d) / "hotkeys" / "IncProbeZz.ahk").write_text("; launcher\n", encoding="utf-8")
        (bodies / "IncHelperZz.ahk").write_text('IncHelper() => "helped"\n', encoding="utf-8")
        body = bodies / "IncProbeZz.body.ahk"
        body.write_text(
            '#Requires AutoHotkey v2.0\n'                                  # 1
            '#SingleInstance Ignore\n'                                     # 2
            '#Include "%A_ScriptDir%\\..\\..\\lib\\_Common.ahk"\n'         # 3
            '#Include "%A_ScriptDir%\\IncHelperZz.ahk"\n'                  # 4
            'BodySingleInstance("IncProbeZz")\n'                           # 5
            'FileAppend("STARTUP RAN`n", A_ScriptDir "\\startup-ran.txt")\n'   # 6
            'Cfg := Map("k", "from startup")\n'                            # 7
            '^!F12:: {\n'                                                  # 8
            '    FileAppend("HOTKEY`n", A_ScriptDir "\\startup-ran.txt")\n'    # 9
            '}\n'                                                          # 10
            'IncAdd(a, b) => a + b\n'                                      # 11
            'IncCfg() {\n'                                                 # 12
            '    return Cfg["k"]\n'                                        # 13
            '}\n'                                                          # 14
            'IncBoom() {\n'                                                # 15
            '    x := 1\n'                                                 # 16
            '    return x.NoSuchMethodZz()\n'                              # 17
            '}\n'                                                          # 18
            'class IncThing {\n'                                           # 19
            '    static Hi() => "hi from class"\n'                         # 20
            '}\n'                                                          # 21
            'ExitApp(0)\n', encoding="utf-8")                              # 22
        got = vk.run_ahk_snippet('Out(IncAdd(2, 3))\nOut(IncThing.Hi())\nOut(IncHelper())\n'
                                 'Cfg := Map("k", "set by snippet")\nOut(IncCfg())',
                                 include_module="Inc Probe Zz")
        assert got["exit_code"] == 0, got
        assert got["output"].split("\n") == ["5", "hi from class", "helped", "set by snippet"], got
        assert not (bodies / "startup-ran.txt").exists(), "the body's startup code ran"
        im = got["included_module"]
        # Compact (2026-12-23): counts, no echo of the name, and no note when
        # nothing is out of the ordinary (the rules are the modules guide's).
        assert im["file"] == str(body) and "isolated" not in im and "name" not in im, im
        assert im["functions"] == 3 and im["classes"] == 1, im
        assert im["unset_globals"] == ["Cfg"], im
        assert im["includes_already_in_snippet"] == ["lib\\_Common.ahk"], im
        assert im["includes"] == ["hotkeys\\bodies\\IncHelperZz.ahk"], im
        # 1-2, 5-10, 22 (the dropped #Include is reported on its own, above)
        assert im["top_level_lines_dropped"] == 9, im
        assert "note" not in im, im
        assert "static_initializers" not in im and "script_vars_replaced" not in im, im

        # A runtime error inside the module: the REAL file and line.
        boom = vk.run_ahk_snippet("IncBoom()", include_module="IncProbeZz")
        assert boom["exit_code"] == 3, boom
        assert f"{body} line 17" in boom["errors"], boom["errors"]
        assert "module\\IncProbeZz" not in boom["errors"] + boom["output"], boom
        # A function reading a global nobody set fails by name, not silently.
        unset = vk.run_ahk_snippet("Out(IncCfg())", include_module="IncProbeZz")
        assert unset["exit_code"] == 3 and "Cfg" in unset["errors"], unset

        # The snippet's own errors still count from ITS first line.
        own = vk.run_ahk_snippet('Out(1)\nx := (', include_module="IncProbeZz")
        assert own["exit_code"] == 2 and "snippet line 2" in own["errors"], own

        # A load error inside the module: the real file and line.
        (Path(d) / "hotkeys" / "BadIncZz.ahk").write_text("; launcher\n", encoding="utf-8")
        bad = bodies / "BadIncZz.body.ahk"
        bad.write_text('x := 1\nGood() => 1\nBroken() {\n    y := "unterminated\n}\n',
                       encoding="utf-8")
        got = vk.run_ahk_snippet("Out(Good())", include_module="Bad Inc Zz")
        assert got["exit_code"] == 2 and f"{bad} (4)" in got["errors"], got["errors"]

        # isolate=False: the module file itself.
        (Path(d) / "hotkeys" / "InProcZz.ahk").write_text(
            '^!F11::InProcHello()\nInProcHello() {\n    return "hello in-process"\n}\n',
            encoding="utf-8")
        got = vk.run_ahk_snippet("Out(InProcHello())", include_module="In Proc Zz")
        assert got["output"] == "hello in-process", got
        assert got["included_module"]["isolated"] is False, got
        assert "Theme.ahk" in got["included_module"]["note"], got

        # Real code: the shipped scraper body (a few hundred lines of top-level
        # config, hotkeys and functions) and the ToggleTimer example module (a
        # hotkey block and nothing else) reduce to copies that LOAD.
        for base, src, is_body in (("RefScrapeZz", "web-scrape-body.ahk", True),
                                   ("RefTableZz", "web-table-body.ahk", True),
                                   ("RefTimerZz", "examples/ToggleTimer.ahk", False)):
            text = (REAL_ROOT / "templates" / src).read_text(encoding="utf-8-sig")
            (Path(d) / "hotkeys" / f"{base}.ahk").write_text(
                "; launcher\n" if is_body else text, encoding="utf-8")
            if is_body:
                (bodies / f"{base}.body.ahk").write_text(text, encoding="utf-8")
            got = vk.run_ahk_snippet('Out("loaded")', include_module=base)
            assert got["exit_code"] == 0 and got["output"] == "loaded", (src, got)
            im = got["included_module"]
            if is_body:
                assert im["functions"] >= 3, (src, im)
            else:
                assert im["functions"] == 0 and "defines no functions" in im["note"], im

        _raises(lambda: vk.run_ahk_snippet("Out(1)", include_module="No Such Module Zz"),
                "No hotkey module", exc=vk.VoiceKitError)
        # Without include_module nothing changes: no included_module field.
        assert "included_module" not in vk.run_ahk_snippet("Out(1)")


def test_run_ahk_snippet_include_module_script_vars():
    """The 2026-10-14 review of include_module: in the snippet, A_ScriptDir
    & co. named the snippet's TEMP copy, so a module function reading files
    beside the body (the feedback's 'matching client folders') read the
    wrong folder, and a helper the body includes that itself #Includes
    "%A_ScriptDir%\\..." failed to load (measured: exit 2, "cannot be
    opened"). Now the kept code gets the REAL values — in code, never inside
    a string, a comment or a continuation section — a helper naming the
    script is included as a rewritten copy (errors still name the real
    file), a helper that only uses A_LineFile is included as itself, and
    class static initializers (which DO run at load, also measured) are
    reported instead of the note claiming nothing ran."""
    with _sandbox(reload=None, libs=_snippet_libs()) as d:
        bodies = Path(d) / "hotkeys" / "bodies"
        bodies.mkdir(parents=True)
        (Path(d) / "hotkeys" / "ScriptVarZz.ahk").write_text("; launcher\n", encoding="utf-8")
        (bodies / "SvHelperZz.ahk").write_text(
            '#Include "%A_ScriptDir%\\SvDeepZz.ahk"\n'                      # 1
            'SvHelperDir() => A_ScriptDir "|" A_LineFile\n'                 # 2
            'SvHelperBoom() {\n'                                            # 3
            '    x := 1\n'                                                  # 4
            '    return x.NoSuchMethodZz()\n'                               # 5
            '}\n', encoding="utf-8")
        (bodies / "SvDeepZz.ahk").write_text('SvDeep() => "deep"\n', encoding="utf-8")
        (bodies / "SvPlainZz.ahk").write_text('SvPlain() => A_LineFile\n', encoding="utf-8")
        body = bodies / "ScriptVarZz.body.ahk"
        body.write_text(
            '#Requires AutoHotkey v2.0\n'                                   # 1
            '#Include "%A_ScriptDir%\\SvHelperZz.ahk"\n'                    # 2
            '#Include "SvPlainZz.ahk"\n'                                    # 3
            'SvWhere() => A_ScriptDir\n'                                    # 4
            'SvSelf() => A_LineFile "|" A_ScriptName "|" A_ScriptFullPath\n'   # 5
            'SvStr() => "A_ScriptDir stays text"   ; A_ScriptDir in a comment\n'   # 6
            'SvCont() {\n'                                                  # 7
            '    t := "\n'                                                  # 8
            '    (\n'                                                       # 9
            '    A_ScriptDir in a section\n'                                # 10
            '    )"\n'                                                      # 11
            '    return t\n'                                                # 12
            '}\n'                                                           # 13
            'class SvCls {\n'                                               # 14
            '    static Made := 1\n'                                        # 15
            '    static __New() {\n'                                        # 16
            '    }\n'                                                       # 17
            '    Inst() {\n'                                                # 18
            '        static cnt := 0\n'                                     # 19
            '        return cnt\n'                                          # 20
            '    }\n'                                                       # 21
            '}\n'                                                           # 22
            'SvBody := A_ScriptDir\n', encoding="utf-8")                    # 23
        got = vk.run_ahk_snippet(
            'Out(SvWhere())\nOut(SvSelf())\nOut(SvHelperDir())\nOut(SvDeep())\n'
            'Out(SvPlain())\nOut(SvStr())\nOut(Trim(SvCont(), "`n "))\nOut(A_ScriptName)',
            include_module="ScriptVarZz")
        assert got["exit_code"] == 0, got
        out = got["output"].split("\n")
        assert out == [str(bodies),
                       f"{body}|{body.name}|{body}",
                       f"{bodies}|{bodies / 'SvHelperZz.ahk'}",
                       "deep",
                       str(bodies / "SvPlainZz.ahk"),
                       "A_ScriptDir stays text",
                       "A_ScriptDir in a section",
                       "snippet.ahk"], out           # the snippet's OWN code is untouched
        im = got["included_module"]
        assert im["includes_rewritten"] == ["hotkeys\\bodies\\SvHelperZz.ahk"], im
        assert im["includes"] == ["hotkeys\\bodies\\SvHelperZz.ahk",
                                  "hotkeys\\bodies\\SvPlainZz.ahk"], im
        # The replaced lines are no longer listed (the output above proves
        # them, and the modules guide states the rule); what couldn't be
        # replaced still is, with its sentence.
        assert "script_vars_replaced" not in im, im
        assert im["script_vars_not_replaced"] == [
            "hotkeys\\bodies\\ScriptVarZz.body.ahk line 10"], im
        assert im["static_initializers"] == ["SvCls line 15", "SvCls line 16"], im
        assert "temp copy" in im["note"], im
        # An error inside the rewritten helper names the REAL helper and line.
        boom = vk.run_ahk_snippet("SvHelperBoom()", include_module="ScriptVarZz")
        assert boom["exit_code"] == 3, boom
        assert f"{bodies / 'SvHelperZz.ahk'} line 5" in boom["errors"], boom["errors"]
        assert "\\inc1\\" not in boom["errors"] + boom["output"], boom

        # isolate=False: the script is VoiceKit.ahk at the root.
        (Path(d) / "hotkeys" / "InDirZz.ahk").write_text(
            'InDirWhere() => A_ScriptDir "|" A_ScriptName\n', encoding="utf-8")
        got = vk.run_ahk_snippet("Out(InDirWhere())", include_module="InDirZz")
        assert got["output"] == f"{Path(d)}|VoiceKit.ahk", got


def test_mcp_cancellation_is_not_connection_fatal():
    """2026-08-03 feedback, the costliest failure: ONE client-side cancel of a
    slow dump_uia_tree killed the MCP connection for the rest of the session.
    The SDK answered the cancelled id with an error reply ("Request
    cancelled"); the client had already dropped the id, took the orphaned
    reply as a protocol fault, and closed the pipes — every later call was
    -32000 Connection closed. server.py now suppresses that reply (the spec's
    position: after a cancellation the receiver SHOULD NOT respond), and this
    proves it ON THE WIRE against the real server over real stdio: cancel an
    in-flight tools/call and assert (a) no response for that id is ever
    written — not even once the abandoned worker finishes — and (b) the same
    connection still answers afterwards."""
    w = _WireServer.start()
    if w is None:
        print("      (skipped: fastmcp not importable — the MCP add-on isn't installed)")
        return
    send, wait_for_id, diagnostics, stderr_lines = (w.send, w.wait_for_id, w.diagnostics,
                                                     w.stderr_lines)
    try:
        w.initialize()

        # Slow enough that the cancellation always lands while the call is in
        # flight (the notification goes out within milliseconds; the snippet
        # costs an AHK process spawn plus 1.5 s) — but SHORT enough that the
        # abandoned worker is finished well inside the orphan window below,
        # so its teardown can never coincide with the follow-up request.
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "run_ahk_snippet",
                         "arguments": {"code": "Sleep 1500", "timeout_s": 20}}})
        send({"jsonrpc": "2.0", "method": "notifications/cancelled",
              "params": {"requestId": 2, "reason": "client cancelled"}})

        # The 8 s window outlives the worker — a reply arriving after the
        # thread finishes would be the same connection-killer.
        late = wait_for_id(2, 8)
        assert late is None, (
            f"a cancelled request must never be answered — this orphaned reply "
            f"is what killed real sessions: {late}")

        # And the connection is still a connection.
        send({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        listing = wait_for_id(3, 30)
        assert listing, f"no reply to tools/list after a cancellation — {diagnostics()}"
        assert listing.get("result", {}).get("tools"), (
            f"tools/list answered but not with tools: {listing} — {diagnostics()}")
        # The one flake this test ever had was the server tripping over its
        # own cancel ("Request already responded to", a real race — see
        # test_quiet_cancel_survives_a_late_respond): a traceback in stderr
        # is a failure even when the connection happened to survive it.
        bad = [ln for ln in stderr_lines if "already responded" in ln or "Traceback" in ln]
        assert not bad, f"the server raised while handling the cancel — {diagnostics()}"
    finally:
        w.close()


class _WireServer:
    """The real server.py over real stdio pipes (mcp\\.venv's python when it
    exists), for the wire tests. start() returns None when fastmcp isn't
    importable — the MCP is an optional add-on."""

    @classmethod
    def start(cls):
        import sys
        mcp_dir = vk.REPO_ROOT / "mcp"
        py = mcp_dir / ".venv" / "Scripts" / "python.exe"
        if not py.exists():
            py = Path(sys.executable)
        if subprocess.run([str(py), "-c", "import fastmcp"],
                          capture_output=True).returncode != 0:
            return None
        return cls(py, mcp_dir)

    def __init__(self, py: Path, mcp_dir: Path):
        import threading
        # The server's own log goes to a temp file, never the install's logs\.
        self.log = Path(tempfile.gettempdir()) / f"vk-wire-mcp-{os.getpid()}-{id(self)}.log"
        self.proc = subprocess.Popen(
            [str(py), str(mcp_dir / "server.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(mcp_dir), env={**os.environ, "VOICEKIT_MCP_LOG": str(self.log)})
        self.replies: list = []
        self.stderr_lines: list = []
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self):
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                self.replies.append(msg)

    def _read_err(self):
        # Drained so the server can't block on a full stderr pipe; kept so a
        # failure can SHOW the server's own traceback instead of a bare
        # "no reply" (the cancel test failed exactly once, under full-suite
        # load, with nothing to say for itself — never again).
        for raw in self.proc.stderr:
            self.stderr_lines.append(raw.decode("utf-8", "replace").rstrip())

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def wait_for_id(self, rid, deadline_s):
        deadline = time.time() + deadline_s
        while time.time() < deadline:
            with self.lock:
                for m in self.replies:
                    if m.get("id") == rid:
                        return m
            time.sleep(0.1)
        return None

    def diagnostics(self):
        tail = [ln for ln in self.stderr_lines if ln.strip()][-8:]
        with self.lock:
            seen = [m.get("id") for m in self.replies]
        return f"reply ids seen: {seen}; server stderr tail: {tail}"

    def initialize(self):
        self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                              "clientInfo": {"name": "vk-conformance", "version": "0"}}})
        assert self.wait_for_id(1, 30), \
            f"server never answered initialize — {self.diagnostics()}"
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for p in (self.log, self.log.with_name(self.log.name + ".1")):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def test_cancel_ends_the_request_tree_on_the_wire():
    """Feedback #2, end to end: a remote bridge gave up on a call at 60 s and
    the program it had started ran on unseen, holding its log file open.
    Now the patched cancel ends every process the cancelled request started.
    Over real pipes: a run_process call starts python, which starts its own
    child and writes both pids to a file; the client cancels; both must be
    gone within seconds, no reply may arrive for the id, and the connection
    must still answer."""
    import sys
    w = _WireServer.start()
    if w is None:
        print("      (skipped: fastmcp not importable — the MCP add-on isn't installed)")
        return
    pidfile = Path(tempfile.gettempdir()) / f"vk-wire-cancel-{os.getpid()}.txt"
    pidfile.unlink(missing_ok=True)
    pids: list = []
    try:
        w.initialize()
        code = ("import subprocess, sys, time, os; "
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(f'{os.getpid()} {c.pid}'); "
                "time.sleep(60)")
        w.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "run_process",
                           "arguments": {"exe": sys.executable,
                                         "args": ["-c", code, str(pidfile)],
                                         "timeout_s": 40}}})
        deadline = time.time() + 20
        while time.time() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
            time.sleep(0.1)
        assert pidfile.exists(), f"the program never started — {w.diagnostics()}"
        pids = [int(p) for p in pidfile.read_text().split()]
        assert len(pids) == 2 and all(vk._pid_image(p) for p in pids), pids
        w.send({"jsonrpc": "2.0", "method": "notifications/cancelled",
                "params": {"requestId": 2, "reason": "bridge gave up"}})
        deadline = time.time() + 10
        while time.time() < deadline and any(vk._pid_image(p) is not None for p in pids):
            time.sleep(0.1)
        alive = [p for p in pids if vk._pid_image(p) is not None]
        assert not alive, (f"cancelling the request must end the program AND its child; "
                           f"still running: {alive} — {w.diagnostics()}")
        assert w.wait_for_id(2, 3) is None, "a cancelled request must never be answered"
        w.send({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert w.wait_for_id(3, 30), f"no reply after the cancel — {w.diagnostics()}"
        bad = [ln for ln in w.stderr_lines if "Traceback" in ln]
        assert not bad, f"the server raised while handling the cancel — {w.diagnostics()}"
    finally:
        for p in pids:
            if vk._pid_image(p) is not None:
                vk._kill_tree(p)
        w.close()
        pidfile.unlink(missing_ok=True)


def test_server_info_names_the_connected_client_on_the_wire():
    """Feedback #4, over real pipes: server_info's connected_client is the
    clientInfo the session sent at initialize (read from the FastMCP context
    in the tool's worker thread), and the reply explains tool-name prefixes."""
    w = _WireServer.start()
    if w is None:
        print("      (skipped: fastmcp not importable — the MCP add-on isn't installed)")
        return
    try:
        w.initialize()
        w.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "server_info", "arguments": {}}})
        reply = w.wait_for_id(2, 60)
        assert reply and "result" in reply, f"no server_info reply — {w.diagnostics()}"
        res = reply["result"]
        data = res.get("structuredContent")
        if not isinstance(data, dict):
            data = json.loads(res["content"][0]["text"])
        data = data.get("result", data) if "connected_client" not in data else data
        assert data["connected_client"] == {"name": "vk-conformance", "version": "0"}, data
        assert "stable" in data["tool_name_prefixes"], data      # an unknown client
        # ...which may not have shown the session instructions either.
        assert "read_reference('instructions')" in data["note"], data["note"]
        assert data.get("same_client_duplicates", [None]), "only sent when there is one"
    finally:
        w.close()


def _mcp_text(res) -> str:
    """The text of a CallToolResult (in-memory client) or its wire dict."""
    content = res.get("content") if isinstance(res, dict) else res.content
    out = []
    for c in content or []:
        out.append(c.get("text", "") if isinstance(c, dict) else getattr(c, "text", ""))
    return "".join(out)


def test_wire_middleware_text_only_replies_and_plain_argument_errors():
    """The VkWire middleware, proven in memory AND over real stdio: tools/list
    has no outputSchema and no anyOf-null noise; a reply is its text content
    only (no structuredContent copy); a call that fails argument validation
    is answered in plain words naming parameters and allowed values, never
    an argument's value, never a key the caller sent that the schema doesn't
    have, and never a pydantic URL; and two coercions happen before
    validation (null = omitted for an optional non-boolean parameter, a
    Literal that differs only by case — a step's type included). A string
    where a list is wanted and null for a true/false flag are refused, not
    repaired."""
    import asyncio
    import sys
    server = _server_or_none()
    if server is None:
        return
    from fastmcp import Client

    bad_calls = [
        ("read_reference", {"topic": "Zebra Holdings"},
         "read_reference was given an unknown parameter. It takes: name, find, brief."),
        ("read_log", {"log": "Zebra Holdings"}, "read_log: log must be one of activity, errors, runs."),
        ("run_process", {"exe": "x", "args": 123},
         "run_process: args must be a list, one entry per argument, e.g. ['-c', 'print(1)']."),
        ("delete_automation", {"type": "snippet"}, "delete_automation needs name."),
        ("read_log", {"tail": 0}, "read_log: tail must be 1 or more."),
        ("create_workflow", {"name": "Zz", "steps": [{"type": "waitwin", "window": "Zebra",
                                                      "timeout": 5}]},
         "step 1 has an unknown field - a 'waitwin' step uses window, seconds"),
        ("dump_uia_tree", {"max_depth": "Zebra"}, "dump_uia_tree: max_depth must be a whole number."),
        ("run_ahk_snippet", {"code": "x", "unmask": 5}, "run_ahk_snippet: unmask must be"),
        # A string for a list is refused with the list form, never run as one argument.
        ("run_process", {"exe": "x", "args": "--flag Zebra"},
         "run_process: args must be a list, one entry per argument, e.g. ['-c', 'print(1)']."),
        ("ensure_python_env", {"env": "e", "packages": "Zebra"}, "packages must be a list"),
        # null for a safety flag is refused, never its default (a real run).
        ("run_automation", {"name": "Zebra Holdings", "dry_run": None},
         "run_automation: dry_run can't be null - give true or false"),
        ("run_workflow_batch", {"name": "Zebra Holdings", "dry_run": None},
         "run_workflow_batch: dry_run can't be null"),
        # A caller's unknown key is never echoed (it may be a path or a name).
        ("read_log", {"Zebra Holdings": 1}, "read_log was given an unknown parameter. It takes:"),
        # A near miss names the schema's own nearest name, never the key
        # sent; a far one names none.
        ("run_workflow_batch", {"name": "Zebra Holdings", "preview_row": 3},
         "run_workflow_batch was given an unknown parameter. Did you mean preview_rows? It takes:"),
        ("run_process", {"exe": "Zebra", "timeout": 5}, "Did you mean timeout_s?"),
        ("run_workflow_batch", {"name": "Zebra", "WAIT_SECS": 3}, "Did you mean wait_seconds?"),
        ("create_workflow", {"name": "Zz", "steps": [{"type": "click", "window": "Zebra",
                                                      "elemnt": "Zebra"}]},
         "a 'click' step uses window, element, xy. Did you mean element? See"),
        ("create_workflow", {"name": "Zz", "steps": [{"type": "clik", "window": "Zebra"}]},
         "move, close, if, else, endif. Did you mean click?"),
        ("create_workflow", {"name": "Zz", "steps": [{"type": "close", "window": "w",
                                                      "Zebra": 1}]},
         "step 1 has an unknown field - a 'close' step uses window"),
        ("edit_macro", {"name": "x", "edits": [{"old_string": "a", "new_string": "b",
                                                "Zebra": 1}]},
         "edit_macro: edits entry 1 has an unknown field."),
        # Odd shapes never crash the formatter.
        ("create_workflow", {"name": "Zz", "steps": [{"type": ["click"], "Zebra": 1}]},
         "step 1: type must be one of"),
        ("create_workflow", {"name": "Zz", "steps": [{"type": {"Zebra": 1}}]},
         "step 1: type must be one of"),
        ("create_workflow", {"name": "Zz", "steps": ["Zebra", 5]}, "step 1: it must be an object."),
        # An unknown step type's error lists every type, the last ones included.
        ("create_workflow", {"name": "Zz", "steps": [{"type": "Zebra"}]},
         "move, close, if, else, endif."),
    ]

    def check_error(name, text, want):
        assert want in text, (name, text)
        assert "Zebra" not in text and "pydantic" not in text and len(text) <= 300, (name, text)

    async def in_memory():
        async with Client(server.mcp) as c:
            tools = await c.list_tools()
            for t in tools:
                assert t.outputSchema is None, t.name
                for pname, p in (t.inputSchema.get("properties") or {}).items():
                    # (a dict's VALUE schema keeps its null: run_process's env
                    # removes a variable with null)
                    assert {"type": "null"} not in p.get("anyOf", []), (t.name, pname)
                    assert "default" not in p or p["default"] is not None, (t.name, pname)
            rl = next(t for t in tools if t.name == "read_log").inputSchema["properties"]["filter"]
            assert rl.get("type") == "string" and "default" not in rl, rl
            # The parameters the writer changed, as listed (defaults, caps, wording).
            by = {t.name: t for t in tools}

            def prop(tool, p):
                return by[tool].inputSchema["properties"][p]
            assert "type" not in (by["delete_automation"].inputSchema.get("required") or []), \
                "delete_automation's type is optional"
            assert "default" not in prop("delete_automation", "type") and \
                "one kind only" in prop("delete_automation", "type")["description"]
            assert prop("read_workflow_sheet", "rows")["default"] == 50 and \
                str(vk.SHEET_ROWS_CAP) in prop("read_workflow_sheet", "rows")["description"]
            assert "default" not in prop("list_processes", "include_command_line") and \
                prop("list_processes", "max_rows")["default"] == 50
            assert "only VoiceKit's own are listed and the rest counted" in \
                " ".join(by["list_processes"].description.split())
            tail = prop("read_log", "tail")
            assert tail["default"] == 20 and tail.get("minimum") == 1 and \
                str(vk.LOG_TAIL_MAX) in tail["description"], tail
            assert "folded" in by["read_log"].description
            assert prop("dump_uia_tree", "max_lines")["default"] == 150 and \
                "one space per level" in " ".join(by["dump_uia_tree"].description.split())
            assert "Check the rows" in prop("run_workflow_batch", "dry_run")["description"]
            assert "run_workflow_batch(rows=..., dry_run=True)" in \
                prop("run_automation", "dry_run")["description"]
            # A call with no type reaches the writer (which says nothing matched).
            r = await c.call_tool_mcp("delete_automation", {"name": "Nothing Here Zz"})
            assert r.isError and "Nothing named 'Nothing Here Zz'" in _mcp_text(r), _mcp_text(r)
            for name, args, want in bad_calls:
                r = await c.call_tool_mcp(name, args)
                assert r.isError, (name, r)
                check_error(name, _mcp_text(r), want)
            r = await c.call_tool_mcp("read_log", {"log": "Errors", "tail": None, "filter": None})
            assert not r.isError and r.structuredContent is None, r
            data = json.loads(_mcp_text(r))
            assert data["log"] == "errors", data
            r = await c.call_tool_mcp("run_process", {"exe": sys.executable, "args": ["--version"],
                                                      "timeout_s": 20, "stdin": None})
            assert not r.isError and r.structuredContent is None, r
            data = json.loads(_mcp_text(r))
            assert data["exit_code"] == 0 and "Python" in (data["stdout"] + data.get("stderr", "")), data
            # A step's type, condition and position are case-folded like a
            # top-level Literal; other fields are left alone.
            cw = (await server.mcp.get_tool("create_workflow")).parameters
            got = server._coerce_args(cw, {"name": "Zz", "steps": [
                {"type": "WaitFor", "condition": "WinExists", "window": "Zebra"},
                {"type": "Move", "window": "Zebra", "position": "Max"}, "Zebra"]})
            assert got["steps"] == [
                {"type": "waitfor", "condition": "winexists", "window": "Zebra"},
                {"type": "move", "window": "Zebra", "position": "max"}, "Zebra"], got
            # The argument-error text goes through the privacy pipeline.
            real = server._arg_error_text
            tmp = tempfile.gettempdir()
            server._arg_error_text = lambda *a, **k: f"probe {tmp}\\x.txt"
            try:
                r = await c.call_tool_mcp("read_log", {"tail": "Zebra"})
            finally:
                server._arg_error_text = real
            assert r.isError and "%TEMP%" in _mcp_text(r) and tmp not in _mcp_text(r), _mcp_text(r)
            # The formatter itself never raises, whatever pydantic hands it.
            for errs in ([{"loc": [object(), {}], "type": None}], "x", [None, 5],
                         [{"loc": ("steps", 0, ["x"], 1), "type": "extra_forbidden"}],
                         [{"loc": ("steps", "a"), "type": "missing"}]):
                text = server._arg_error_text("create_workflow", cw, errs, {"steps": "x"})
                assert text.startswith("create_workflow") and len(text) <= 300, (errs, text)

    with _sandbox():
        asyncio.run(in_memory())
    # The same over the real stdio wire (server.py as Claude starts it).
    w = _WireServer.start()
    if w is None:
        return
    try:
        w.initialize()
        w.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        listing = w.wait_for_id(2, 30)
        assert listing and listing["result"]["tools"], w.diagnostics()
        assert not any("outputSchema" in t for t in listing["result"]["tools"]), "no outputSchema"
        assert all(t.get("annotations") for t in listing["result"]["tools"]), "every tool annotated"
        rid = 3
        for name, args, want in bad_calls[:3]:
            w.send({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                    "params": {"name": name, "arguments": args}})
            reply = w.wait_for_id(rid, 30)
            assert reply and reply["result"]["isError"], (name, reply, w.diagnostics())
            check_error(name, _mcp_text(reply["result"]), want)
            rid += 1
        w.send({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                "params": {"name": "get_bridge_map", "arguments": {}}})
        reply = w.wait_for_id(rid, 30)
        assert reply and not reply["result"].get("isError"), (reply, w.diagnostics())
        assert "structuredContent" not in reply["result"], reply["result"]
        assert isinstance(json.loads(_mcp_text(reply["result"])), dict), reply
        rid += 1
        w.send({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                "params": {"name": "run_process", "arguments": {"exe": sys.executable,
                                                                 "args": ["--version"], "cwd": None}}})
        reply = w.wait_for_id(rid, 30)
        assert reply and not reply["result"].get("isError"), (reply, w.diagnostics())
        assert json.loads(_mcp_text(reply["result"]))["exit_code"] == 0, reply
        bad = [ln for ln in w.stderr_lines if "Traceback" in ln]
        assert not bad, w.diagnostics()
        # fastmcp's own 'Invalid arguments' warning reached stderr (a client's
        # MCP log) without the values: the bad calls above all carried Zebra.
        assert any("Invalid arguments" in ln for ln in w.stderr_lines), w.diagnostics()
        assert not [ln for ln in w.stderr_lines if "Zebra" in ln], w.diagnostics()
    finally:
        w.close()


def test_failed_argument_validation_logs_no_values():
    """fastmcp logs a call that fails argument validation with pydantic's
    error list, which holds every rejected input value — here a password in
    a batch row sent as a JSON string, and a profile path. That log goes to
    stderr, which a client keeps on disk. server.py's filter leaves the tool
    name only, for every record on that logger, whatever its shape."""
    import asyncio
    import logging
    server = _server_or_none()
    if server is None:
        return
    from fastmcp import Client
    marker = "Pw-Marker-7f3a"
    seen: list = []

    class Grab(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    grab = Grab(level=logging.DEBUG)
    lg = logging.getLogger("fastmcp.server.server")
    lg.addHandler(grab)
    try:
        async def calls():
            async with Client(server.mcp) as c:
                r = await c.call_tool_mcp("run_workflow_batch", {
                    "name": "Zz", "rows": json.dumps([{"Client": "Smith", "Password": marker}])})
                assert r.isError and marker not in _mcp_text(r), _mcp_text(r)
                r = await c.call_tool_mcp("dump_uia_tree", {
                    "max_depth": str(Path.home() / "Documents" / marker)})
                assert r.isError and marker not in _mcp_text(r), _mcp_text(r)
        with _sandbox():
            asyncio.run(calls())
    finally:
        lg.removeHandler(grab)
    invalid = [m for m in seen if "Invalid arguments" in m]
    assert len(invalid) >= 2, seen
    assert "'run_workflow_batch'" in invalid[0] and "'dump_uia_tree'" in invalid[1], invalid
    assert not [m for m in seen if marker in m or str(Path.home()) in m], seen
    # A pre-formatted record (another fastmcp version) is cut the same way.
    rec = logging.LogRecord("fastmcp.server.server", logging.WARNING, __file__, 1,
                            f"Invalid arguments for tool 'read_log': [{{'input': '{marker}'}}]",
                            None, None)
    assert server._ARG_LOG_FILTER.filter(rec) is True
    assert marker not in rec.getMessage() and "'read_log'" in rec.getMessage(), rec.getMessage()
    other = logging.LogRecord("fastmcp.server.server", logging.INFO, __file__, 1,
                              "Some other line %s", ("x",), None)
    assert server._ARG_LOG_FILTER.filter(other) and other.getMessage() == "Some other line x"


def _alive(pid: int) -> bool:
    return vk._pid_image(int(pid)) is not None


def _reap(*pids) -> None:
    """Test cleanup: end any of these processes (and their trees) still running."""
    for p in pids:
        if p and _alive(p):
            vk._kill_tree(int(p))


def _gone_within(pids, seconds: float = 5.0) -> list:
    """The pids still alive after waiting up to `seconds` for them to exit."""
    deadline = time.time() + seconds
    while time.time() < deadline and any(_alive(p) for p in pids):
        time.sleep(0.05)
    return [p for p in pids if _alive(p)]


def test_max_wait_cap_and_setting():
    """Feedback #2: run_ahk_snippet took timeout_s up to 120 while the remote
    bridge gave up at 60, so the work ran on unseen. One cap now
    (max_wait_s: MAX_WAIT_S = 50, or [MCP] MaxWaitSeconds clamped 5..230,
    read UTF-16 like AHK's IniWrite writes it), every blocking wait clamps
    against it, and a clamp is never silent."""
    import sys
    assert vk.MAX_WAIT_S == 50 and vk.MAX_WAIT_LIMITS == (5, 230)
    with _sandbox() as d:
        ini = d / "logs" / "settings.ini"
        assert vk.max_wait_s() == 50, "no settings file: the default"
        for text, want in (("[MCP]\r\nMaxWaitSeconds=120\r\n", 120),
                           ("[mcp]\r\nmaxwaitseconds = 1\r\n", 5),
                           ("[MCP]\r\nMaxWaitSeconds=999\r\n", 230),
                           ("[MCP]\r\nMaxWaitSeconds=soon\r\n", 50),
                           ("[Privacy]\r\nMode=paths\r\n", 50)):
            ini.write_text(text, encoding="utf-16")         # what IniWrite makes
            vk._MCP_SETTINGS_CACHE.clear()
            assert vk.max_wait_s() == want, (text, vk.max_wait_s())
        ini.write_text("[MCP]\nMaxWaitSeconds=60\n", encoding="utf-8")
        vk._MCP_SETTINGS_CACHE.clear()
        assert vk.max_wait_s() == 60
    vk._MCP_SETTINGS_CACHE.clear()
    with _patched(max_wait_s=lambda: 50):
        n, note = vk._cap_wait(120, "timeout_s", 15, "use background=True")
        assert n == 50 and "capped to 50" in note and "background=True" in note, note
        assert vk._cap_wait(30, "timeout_s", 15, "x") == (30, "")
        assert vk._cap_wait(None, "timeout_s", 15, "x") == (15, "")
        # run_ahk_snippet: clamped AND says so.
        got = vk.run_ahk_snippet('Out("ok")', timeout_s=120)
        assert got["output"] == "ok" and "capped to 50" in got.get("timeout_capped", ""), got
        # run_process: same.
        got = vk.run_process(sys.executable, ["-c", "print(1)"], timeout_s=500)
        assert got["exit_code"] == 0 and "capped to 50" in got.get("timeout_capped", ""), got
    # run_automation / run_workflow_batch: _launch_and_report clamps wait_seconds.
    # (A sandbox: each launch writes a run record and an activity line.)
    with _sandbox(), _patched(max_wait_s=lambda: 5):
        r = vk._launch_and_report([sys.executable, "-c", "pass"], "probe", "probe", 500)
        assert r["finished"] is True and "capped to 5" in r.get("wait_capped", ""), r
        # A wait that runs out leaves the run going (it is the user's
        # automation) and names every process still running.
        code = ("import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                "time.sleep(30)\n")
        r = None
        try:
            r = vk._launch_and_report([sys.executable, "-c", code], "probe", "probe", 2)
            assert r["finished"] is False, r
            running = r.get("still_running", [])
            assert len(running) >= 2 and all(_alive(p["pid"]) for p in running), r
            assert all(p["image"].lower().startswith("python") for p in running), running
            assert "left running" in r["note"], r
        finally:
            for p in (r or {}).get("still_running", []):
                _reap(p["pid"])


def test_run_process_foreground():
    """Feedback #1: run a program directly — no shell, no AHK string, no cmd
    redirects. argv entries arrive exactly as given (spaces, quotes, &),
    stdout/stderr come back decoded (non-ASCII included: PYTHONIOENCODING is
    utf-8 unless set), with the exit code; cwd, env and stdin apply; a child
    waiting for input gets EOF instead of hanging."""
    import sys
    py = sys.executable
    got = vk.run_process(py, ["-c", "import sys; print('héllo ✓ 中', sys.argv[1:]); "
                                    "print('oops', file=sys.stderr); sys.exit(3)",
                              "a b", 'say "hi"', "x&y", ""])
    assert got["exit_code"] == 3 and got["timed_out"] is False and "killed" not in got, got
    assert got["stdout"] == "héllo ✓ 中 ['a b', 'say \"hi\"', 'x&y', '']\n", got["stdout"]
    assert got["stderr"] == "oops\n", got
    assert "code 3" in got["note"], got
    with tempfile.TemporaryDirectory() as d:
        got = vk.run_process(py, ["-c", "import os; print(os.getcwd())"], cwd=d)
        assert Path(got["stdout"].strip()).resolve() == Path(d).resolve(), got
    # Default cwd: %TEMP%, never the server's (or the repo's) folder.
    got = vk.run_process(py, ["-c", "import os; print(os.getcwd())"])
    assert Path(got["stdout"].strip()).resolve() == Path(tempfile.gettempdir()).resolve(), got
    # env merges over the server's, expands %TEMP%, and can remove a name.
    os.environ["VK_RP_DROP_ME"] = "1"
    try:
        got = vk.run_process(py, ["-c", "import os; print(os.environ.get('VK_RP_X')); "
                                        "print(os.environ.get('VK_RP_DROP_ME')); "
                                        "print(os.environ.get('PYTHONIOENCODING')); "
                                        "print(bool(os.environ.get('PATH')))"],
                             env={"VK_RP_X": "%TEMP%\\x", "VK_RP_DROP_ME": None})
    finally:
        os.environ.pop("VK_RP_DROP_ME", None)
    lines = got["stdout"].splitlines()
    assert lines[0].lower() == (tempfile.gettempdir().rstrip("\\") + "\\x").lower(), lines
    # PYTHONIOENCODING: utf-8 unless the server's own environment already says
    # something (this one may run with utf-8:surrogateescape).
    assert lines[1] == "None" and lines[2].startswith("utf-8") and lines[3] == "True", lines
    got = vk.run_process(py, ["-c", "import sys; d = sys.stdin.read(); print(len(d), d.upper())"],
                         stdin="line1\nlínea2")
    assert got["stdout"] == "12 LINE1\nLÍNEA2\n", got
    t0 = time.time()
    got = vk.run_process(py, ["-c", "import sys; print(repr(sys.stdin.read()))"], timeout_s=20)
    assert got["stdout"].strip() == "''" and time.time() - t0 < 15, got
    # A bare name is found on PATH (here cmd.exe, with no extension given).
    got = vk.run_process("cmd", ["/d", "/c", "echo hi there"])
    assert got["exit_code"] == 0 and got["stdout"].strip() == "hi there", got
    assert got["exe"].lower().endswith("cmd.exe"), got


def test_run_process_refusals_and_expansion():
    """Batch files are refused with the explicit form (BatBadBut: cmd.exe
    re-parses batch arguments, so they can't be passed safely), and so are
    .ps1/.py; paths must be full; args can't hold NUL (nor, for cmd.exe,
    a line break -- cmd stops reading there). %TEMP% forms
    and privacy tokens in exe/args/cwd arrive as the real path — and the
    output, through _guard, is masked again."""
    import sys
    with tempfile.TemporaryDirectory() as d:
        dd = Path(d)
        for name, needles in (("build.bat", ("batch file", "exe='cmd.exe'", "/c")),
                              ("go.cmd", ("batch file",)),
                              ("x.ps1", ("PowerShell", "-File")),
                              ("x.py", ("Python script", "exe='python'")),
                              ("notes.txt", ("isn't a program",))):
            (dd / name).write_text("x", encoding="utf-8")
            e = _raises(lambda: vk.run_process(str(dd / name)), *needles,
                        exc=vk.VoiceKitError)
            assert "BatBadBut" in e or not name.endswith((".bat", ".cmd")), e
        _raises(lambda: vk.run_process("sub\\prog.exe"), "relative path", exc=vk.VoiceKitError)
        _raises(lambda: vk.run_process(str(dd / "missing.exe")), "doesn't exist",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.run_process(str(dd)), "folder", exc=vk.VoiceKitError)
        (dd / "fake.exe").write_text("not a program", encoding="utf-8")
        _raises(lambda: vk.run_process(str(dd / "fake.exe")), "Couldn't start fake.exe",
                exc=vk.VoiceKitError)
        with _jobs_sandbox() as jr:
            _raises(lambda: vk.run_process(str(dd / "fake.exe"), background=True),
                    "Couldn't start fake.exe", exc=vk.VoiceKitError)
            assert not list(jr.iterdir()), "a job that never started leaves no folder"
        _raises(lambda: vk.run_process("vk-no-such-program-zz"), "PATH", exc=vk.VoiceKitError)
        _raises(lambda: vk.run_process(""), "exe is required", exc=vk.VoiceKitError)
        # Multi-line arguments reach a program intact (review finding: they
        # were refused, which blocked the commonest case, python -c with a
        # few lines). cmd.exe would silently drop everything after the first
        # line break, so it alone refuses them; NUL can't be carried at all.
        got = vk.run_process(sys.executable, ["-c", "import sys\nfor a in sys.argv[1:]:\n"
                                                    "    print(repr(a))", "x\ny", 'q"\r\nz'])
        assert got["exit_code"] == 0, got
        assert got["stdout"] == "'x\\ny'\n'q\"\\r\\nz'\n", got["stdout"]
        _raises(lambda: vk.run_process("cmd.exe", ["/d", "/c", "echo a\necho b"]),
                "cmd.exe stops reading", "python", exc=vk.VoiceKitError)
        _raises(lambda: vk.run_process(sys.executable, ["a\0b"]), "NUL",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.run_process(sys.executable, "-c pass"), "list of strings",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.run_process(sys.executable, cwd=str(dd / "nope")),
                "isn't an existing folder", exc=vk.VoiceKitError)
        e = _raises(lambda: vk.run_process(sys.executable, env={"VK_SECRET": "a\0b"}),
                    "VK_SECRET", exc=vk.VoiceKitError)
        assert "a\0b" not in e, "an env value is never echoed"
        # %TEMP% forms expand in args and cwd.
        fx = dd / "fixture & co.txt"
        fx.write_text("x", encoding="utf-8")
        tmp = tempfile.gettempdir().rstrip("\\")
        shown = str(fx)
        if shown.lower().startswith(tmp.lower() + "\\"):
            shown = "%TEMP%" + shown[len(tmp):]
        got = vk.run_process(sys.executable, ["-c", "import os, sys; print(os.path.isfile("
                                                    "sys.argv[1]), os.getcwd())", shown],
                             cwd="%TEMP%")
        ok, cwd_seen = got["stdout"].strip().split(" ", 1)
        assert ok == "True" and Path(cwd_seen).resolve() == Path(tmp).resolve(), got
    # Privacy tokens: a masked path handed back reaches the program real,
    # and what the program prints comes back masked. (server is imported
    # OUTSIDE the sandbox: its import reads the libraries for the session
    # instructions, which test_instructions_names_exist compares.)
    server = _server_or_none()
    with _privacy_sandbox() as s:
        shown = _pv(str(s.inv))
        assert "<file#" in shown, shown
        got = vk.run_process(sys.executable, ["-c", "import os, sys; print(os.path.isfile("
                                                    "sys.argv[1]), sys.argv[1])", shown])
        assert got["stdout"].startswith("True ") and str(s.inv) in got["stdout"], got
        if server:
            g = server._guard(vk.run_process, sys.executable,
                              ["-c", "import sys; print(sys.argv[1])", shown])
            assert "Smith" not in json.dumps(g) and "<file#" in g["stdout"], g
            from fastmcp.exceptions import ToolError
            _raises(lambda: server.run_process(sys.executable, unmask=True),
                    "AllowBlanketUnmask", exc=ToolError)
            # The scoped unmask: the file's own token in clear, its folders
            # still masked (the same code path as run_ahk_snippet's).
            ftok = re.search(rf"<file#{_T}>", shown).group(0)
            g = server.run_process(sys.executable, ["-c", "import sys; print(sys.argv[1])", shown],
                                   unmask=[ftok])
            assert "2025 Invoice Smith.pdf" in g["stdout"] and "Smith John" not in g["stdout"], g
            assert "<dir#" in g["stdout"] and g["unmasked"] == [ftok], g


def test_run_process_timeout_kills_the_grandchild():
    """The orphan that held the field agent's log file open: a timeout ends
    the program AND everything it started (cmd -> ping; python -> python),
    and says which; output written before the kill still comes back. A
    foreground run owns its tree, so anything left running after a normal
    exit is ended too."""
    import sys
    t0 = time.time()
    got = vk.run_process("cmd.exe", ["/d", "/c", "echo before & ping -n 60 127.0.0.1 >nul"],
                         timeout_s=2)
    assert got["timed_out"] is True and got["exit_code"] is None, got
    assert time.time() - t0 < 15, "the timeout must not wait for the grandchild"
    images = sorted(p["image"].lower() for p in got["killed"])
    assert images == ["cmd.exe", "ping.exe"], got["killed"]
    assert not _gone_within([p["pid"] for p in got["killed"]]), got["killed"]
    assert got["stdout"].strip() == "before" and "Killed after 2 s" in got["note"], got
    # python -> python: the grandchild's pid is printed before the timeout.
    # (Multi-line code on stdin - 'python -' - works as well as -c.)
    code = ("import subprocess, sys, time\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print(c.pid, flush=True)\n"
            "time.sleep(60)\n")
    got = vk.run_process(sys.executable, ["-"], stdin=code, timeout_s=3)
    grand = int(got["stdout"].split()[0])
    try:
        assert got["timed_out"] and grand in [p["pid"] for p in got["killed"]], got
        assert not _gone_within([grand]), "the grandchild must be gone"
    finally:
        _reap(grand)
    # Left running after a normal exit: ended with it, and said so.
    code = ("import subprocess, sys; "
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print(c.pid, flush=True)")
    got = vk.run_process(sys.executable, ["-c", code], timeout_s=20)
    left = int(got["stdout"].split()[0])
    try:
        assert got["exit_code"] == 0 and got["timed_out"] is False, got
        # (A venv's python.exe is a launcher with the real interpreter as its
        # child, so the left-behind child may be two processes.)
        assert left in [p["pid"] for p in got["killed"]], got
        assert "process(es) running; they were ended with it" in got["note"], got
        assert not _gone_within([left])
    finally:
        _reap(left)


def test_run_process_output_is_capped_head_and_tail():
    """Each stream is capped at 100 KB — the first and last 50 KB around a
    '... N bytes omitted ...' line, flagged — and decoding survives the cut:
    UTF-8 characters split at either edge are dropped, not mojibaked. UTF-16
    output (a BOM, or the NUL-every-other-byte shape) and console-code-page
    output decode too."""
    import sys
    code = "import sys; sys.stdout.write('HEAD' + 'x' * 300000 + 'TAIL')"
    got = vk.run_process(sys.executable, ["-c", code])
    out = got["stdout"]
    assert out.startswith("HEAD") and out.endswith("TAIL"), (out[:20], out[-20:])
    assert "bytes omitted" in out and len(out) < 110 * 1024, len(out)
    assert "300008 bytes" in got.get("stdout_truncated", ""), got.get("stdout_truncated")
    assert "stderr_truncated" not in got
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "o.txt"
        for shift in (0, 1, 2):          # 3-byte characters: both cuts land mid-character
            f.write_bytes(b"a" * shift + ("中" * 100000).encode("utf-8"))
            text, size, cut = vk._read_capped(f)
            assert cut and size == 300000 + shift and "\ufffd" not in text, text[:40]
            assert set(text.split("\n")[-1]) == {"中"}, "the tail decodes as UTF-8"
        f.write_bytes("hé\r\nthere".encode("utf-16"))           # BOM
        assert vk._read_capped(f)[0] == "hé\nthere"
        f.write_bytes("plain words".encode("utf-16-le"))        # no BOM
        assert vk._read_capped(f)[0] == "plain words"
    oem = vk._oem_codec()
    if oem and oem != "utf-8":
        assert vk._decode_output("café".encode(oem)) == "café"
    # Not UTF-8 -> the console code page (a whole output: no edge trimming).
    assert vk._decode_output(b"caf\xe9") == "caf" + b"\xe9".decode(oem or "cp1252", "replace")
    # read_job's tail reader: last N lines of a big file, partial first line dropped.
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.txt"
        f.write_text("".join(f"line {i}\n" for i in range(50000)), encoding="utf-8")
        text, size, more = vk._tail_lines(f, 3)
        assert text == "line 49997\nline 49998\nline 49999" and more, text


@contextlib.contextmanager
def _jobs_sandbox():
    """Background jobs in a throwaway folder (JOBS_ROOT), every process they
    started ended afterwards — whatever the test did."""
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    orig = vk.JOBS_ROOT
    vk.JOBS_ROOT = Path(tmp.name)
    before = set(vk._JOBS)
    try:
        yield Path(tmp.name)
    finally:
        for jid in set(vk._JOBS) - before:
            e = vk._JOBS.pop(jid, None)
            if e:
                e["stopped"] = True
                try:
                    e["tree"].kill()
                    e["tree"].release()
                except Exception:       # noqa: BLE001
                    pass
        vk.JOBS_ROOT = orig
        tmp.cleanup()


def _poll(fn, seconds: float = 10.0):
    deadline = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > deadline:
            return v
        time.sleep(0.1)


def test_a_job_with_no_exit_record_reads_exited_in_the_end():
    """A job whose watcher couldn't write exit.json read 'exiting' for good,
    each read waiting 2 s (review 2026-12-23). EXIT_RECORD_GIVE_UP_S after
    its end was first seen it reads 'exited' with the process's own exit
    code, and no report is made."""
    import sys
    real_write = vk._write_json

    def no_exit_record(p, *a, **kw):
        if Path(p).name == "exit.json":
            raise PermissionError(13, "Access is denied", str(p))
        return real_write(p, *a, **kw)
    with _jobs_sandbox() as root, _patched(_write_json=no_exit_record,
                                           EXIT_RECORD_GIVE_UP_S=3.0):
        q = vk.run_process(sys.executable, ["-c", "raise SystemExit(5)"], background=True)
        jid = q["job_id"]
        assert _poll(lambda: vk._JOBS[jid]["tree"].proc.poll() is not None, 10)
        t0 = time.monotonic()
        first = vk.read_job(jid)
        assert first["state"] == "exiting" and time.monotonic() - t0 < 2.5, first
        st = _poll(lambda: (lambda s: s if s["state"] == "exited" else None)(vk.read_job(jid)), 8)
        assert st and st["exit_code"] == 5 and "exit record wasn't written" in st["note"], st
        assert not (root / jid / "exit.json").exists() and not (root / jid / "report.json").exists()
        t0 = time.monotonic()
        assert vk.read_job(jid)["state"] == "exited" and time.monotonic() - t0 < 1.0, \
            "no wait once given up"


def test_stop_keeps_a_script_it_cannot_tell_for_certain():
    """stop_job ends an AutoHotkey descendant only when its script is KNOWN
    and not protected (review 2026-12-23: an exe path with spaces and no
    quotes read 'Files\\AutoHotkey\\...' as the script, and an 8.3 short name
    wasn't recognised, so a Studio could be ended). An unquoted AutoHotkey
    exe path is skipped; a short name is read by its long name; a script
    token that ends in .exe, names no existing .ahk file, or isn't a full
    path is unknown (left running)."""
    import ctypes
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        studio, own = t / "WorkflowStudio.ahk", t / "OwnZz.ahk"
        for f in (studio, own):
            f.write_text("x", encoding="utf-8")
        unq = r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe"

        def why(cmd, base=""):
            return vk._stop_keep_reason({"pid": 1, "started": "", "cmd": cmd}, base, set())
        assert why(f'{unq} "{studio}"') == vk._STOP_KEEP_VK
        assert why(f'{unq} /ErrorStdOut "{own}"') == ""
        assert why(f'"{unq}" "{own}"') == "" and why(f'"x.exe" "{own}"') == ""
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(studio), buf, 1024)
        if "~" in buf.value:                         # 8.3 names on this volume
            assert why(f'"{unq}" "{buf.value}"') == vk._STOP_KEEP_VK, buf.value
        for cmd in (f'"{unq}" "{t}\\WORKFL~9.AHK"',            # a short name that won't resolve
                    f'"{unq}" "{t}\\Missing.ahk"',
                    f'"{unq}" "{t}\\OwnZz.exe"',
                    f'"{unq}" "OwnZz.ahk"',                    # relative: whose folder?
                    f'C:\\Program Files\\Other Tool\\run.exe "{own}"',
                    f'"{unq}"', ""):
            assert why(cmd) == vk._STOP_KEEP_UNKNOWN, cmd


def test_background_job_start_read_stop():
    """run_process(background=True): a job id at once, output to files,
    read_job (one, and the list), stop_job ending the WHOLE tree (cmd ->
    ping), a quick job's exit code, the lifetime limit killing a job, the
    after-a-restart fallback (pid + creation time + taskkill /T), id
    validation, and pruning (old finished folders go; at most 50 kept;
    a running job's folder never)."""
    import sys
    with _jobs_sandbox() as root:
        r = vk.run_process("cmd.exe", ["/d", "/c", "echo started & ping -n 60 127.0.0.1 >nul"],
                           background=True)
        jid = r["job_id"]
        assert re.fullmatch(r"j\d{8}-\d{6}-[0-9a-f]{4}", jid) and r["lifetime_s"] == 3600, r
        assert Path(r["folder"]).parent == root and "cwd" not in r, \
            "the cwd is said only when it isn't the job's own folder"
        st = _poll(lambda: (lambda s: s if "started" in s["stdout_tail"] else None)(
            vk.read_job(jid)))
        assert st and st["state"] == "running" and st["exit_code"] is None, st
        listing = vk.read_job()
        assert [j["job_id"] for j in listing["jobs"]] == [jid], listing
        pings = _poll(lambda: [p for p in vk.list_processes("ping")["processes"]
                               if p.get("voicekit") == f"job {jid}"])
        assert pings, "list_processes tags the job's grandchild with the job id"
        s = vk.stop_job(jid)
        images = sorted(p["image"].lower() for p in s["killed"])
        assert s["stopped"] and images == ["cmd.exe", "ping.exe"], s
        assert not _gone_within([p["pid"] for p in s["killed"]]), s
        st = vk.read_job(jid)
        assert st["state"] == "stopped" and st["stdout_tail"].strip() == "started", st
        assert vk.stop_job(jid)["stopped"] is False, "a second stop has nothing to stop"
        # A quick job: exit code and output, written by the watcher.
        q = vk.run_process(sys.executable, ["-c", "print('quick'); raise SystemExit(4)"],
                           background=True, timeout_s=0)
        st = _poll(lambda: (lambda s: s if s["state"] != "running" else None)(
            vk.read_job(q["job_id"])))
        assert st["state"] == "exited" and st["exit_code"] == 4, st
        assert st["stdout_tail"] == "quick" and q["lifetime_s"] == 0, (st, q)
        # The lifetime ends the job.
        k = vk.run_process(sys.executable, ["-c", "import time; time.sleep(60)"],
                           background=True, timeout_s=2)
        st = _poll(lambda: (lambda s: s if s["state"] != "running" else None)(
            vk.read_job(k["job_id"])), 15)
        assert st["state"] == "killed" and "lifetime" in st["note"], st
        assert not _gone_within([k["pid"]])
        # After a server restart (no handle in memory): still found running by
        # pid + creation time, stoppable through taskkill /T.
        g = vk.run_process(sys.executable, ["-c", "import time; time.sleep(60)"],
                           background=True)
        entry = vk._JOBS.pop(g["job_id"])
        entry["stopped"] = True            # this process's watcher stands down, as a restart would
        try:
            st = vk.read_job(g["job_id"])
            assert st["state"] == "running" and "earlier run" in st["note"], st
            s = vk.stop_job(g["job_id"])
            assert s["stopped"] and [p["pid"] for p in s["killed"]] == [g["pid"]], s
            assert "taskkill" in s["note"] and not _gone_within([g["pid"]]), s
        finally:
            entry["tree"].release()
            _reap(g["pid"])
        # ids are validated (no path tricks), unknown ones refused.
        for bad in ("..\\x", "j20260101-000000-zzzz", "", "j20260101-000000-abcd"):
            if bad:
                _raises(lambda: vk.read_job(bad), "No job", exc=vk.VoiceKitError)
        _raises(lambda: vk.stop_job("..\\..\\Windows"), "No job", exc=vk.VoiceKitError)
        # Pruning: finished folders older than 7 days go; never over 50.
        old = time.time() - 9 * 86400
        for i in range(55):
            d = root / f"j20250101-0000{i:02d}-abcd"
            d.mkdir()
            (d / "meta.json").write_text(json.dumps({"pid": 0}), encoding="utf-8")
            (d / "exit.json").write_text(json.dumps({"state": "exited", "exit_code": 0}),
                                         encoding="utf-8")
            if i < 3:
                for f in d.iterdir():
                    os.utime(f, (old, old))
        live = vk.run_process(sys.executable, ["-c", "import time; time.sleep(30)"],
                              background=True)
        ids = vk._job_ids()
        assert len(ids) == vk.JOB_KEEP_MAX, len(ids)
        assert not any(i in ids for i in (f"j20250101-0000{n:02d}-abcd" for n in range(3))), \
            "folders older than 7 days are pruned"
        assert "j20250101-000054-abcd" in ids and jid in ids, "the newest are kept"
        assert live["job_id"] in ids, "the job just started is never pruned"
        vk.stop_job(live["job_id"])


def test_background_job_lifetime_survives_a_server_restart():
    """A job's lifetime was enforced only by a watcher thread of the server
    that started it, so after a restart a 1-hour job ran forever. read_job,
    stop_job and a new job now end any job past its lifetime that no live
    server watches — only THAT process (pid + creation time), never a job
    with an exit record, one still in its lifetime, or a reused pid."""
    import sys

    def fake_job(root, jid, proc, lifetime, age, created=None):
        d = root / jid
        d.mkdir()
        (d / "stdout.txt").write_bytes(b"")
        (d / "stderr.txt").write_bytes(b"")
        meta = {"id": jid, "pid": proc.pid,
                "created": vk._process_created(proc.pid) if created is None else created,
                "exe": sys.executable, "started": "x", "started_epoch": time.time() - age,
                "lifetime_s": lifetime, "cwd": str(d), "tokens": []}
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
    procs = [subprocess.Popen(sleeper, creationflags=vk._CREATE_NO_WINDOW) for _ in range(3)]
    try:
        with _jobs_sandbox() as root:
            fake_job(root, "j20260101-000001-aaaa", procs[0], lifetime=1, age=100)
            fake_job(root, "j20260101-000002-bbbb", procs[1], lifetime=3600, age=100)
            fake_job(root, "j20260101-000003-cccc", procs[2], lifetime=1, age=100, created=12345)
            st = vk.read_job("j20260101-000002-bbbb")
            assert st["state"] == "running", st
            assert not _gone_within([procs[0].pid]), "past its lifetime: ended"
            st = vk.read_job("j20260101-000001-aaaa")
            assert st["state"] == "killed" and "lifetime" in st["note"] \
                and "restarted" in st["note"], st
            assert _alive(procs[1].pid), "a job inside its lifetime is left alone"
            assert _alive(procs[2].pid), "a pid whose creation time differs is not that job"
            assert vk.read_job("j20260101-000003-cccc")["state"] == "exited"
    finally:
        for p in procs:
            _reap(p.pid)


def test_orphan_job_ends_only_its_own_tree_and_keeps_an_exit_record():
    """The orphan-lifetime sweep could end a job that a LIVE server
    still watches (a wall-clock step), used taskkill /T (which follows
    parent-pid links a reused pid can fake), overwrote an exit record the
    owner had just written, and waited up to 20 s per job inside read_job.
    Now: a job whose server is alive is left to that server; the tree is
    ended pid by pid, each checked by creation time on its own handle; an
    existing exit record wins; the sweep stops after its budget."""
    import sys
    spawner = [sys.executable, "-c",
               "import subprocess, sys, time\n"
               "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
               "print(c.pid, flush=True)\n"
               "time.sleep(60)\n"]
    sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
    owner = subprocess.Popen(sleeper, creationflags=vk._CREATE_NO_WINDOW)
    watched = subprocess.Popen(sleeper, creationflags=vk._CREATE_NO_WINDOW)
    job = subprocess.Popen(spawner, stdout=subprocess.PIPE, creationflags=vk._CREATE_NO_WINDOW)
    child = int(job.stdout.readline().strip())

    def fake_job(root, jid, proc, server=None):
        d = root / jid
        d.mkdir()
        meta = {"id": jid, "pid": proc.pid, "created": vk._process_created(proc.pid),
                "exe": sys.executable, "started": "x", "started_epoch": time.time() - 100,
                "lifetime_s": 1, "cwd": str(d), "tokens": []}
        if server is not None:
            meta.update(server_pid=server.pid, server_created=vk._process_created(server.pid))
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return d
    try:
        assert not vk._end_exact_process(watched.pid, created=12345), "another creation time"
        assert _alive(watched.pid)
        with _jobs_sandbox() as root:
            fake_job(root, "j20260101-000001-aaaa", watched, server=owner)
            fake_job(root, "j20260101-000002-bbbb", job)
            ended = vk._enforce_orphan_lifetimes()
            assert ended == ["j20260101-000002-bbbb"], ended
            assert _alive(watched.pid), "a job its live server watches is that server's to end"
            assert not _gone_within([job.pid, child]), "the job and what it started are ended"
            rec = json.loads((root / "j20260101-000002-bbbb" / "exit.json").read_text("utf-8"))
            assert {job.pid, child} <= {k["pid"] for k in rec["killed"]}, rec
            assert "restarted" in rec["reason"] and "taskkill" not in rec["reason"], rec
            # The owner gone: now it is an orphan too.
            owner.kill()
            owner.wait(timeout=10)
            assert vk._enforce_orphan_lifetimes() == ["j20260101-000001-aaaa"]
            assert not _gone_within([watched.pid])
            # An exit record that is already there is never overwritten.
            p = root / "j20260101-000001-aaaa" / "exit.json"
            mine = p.read_bytes()
            assert vk._write_json_once(p, {"state": "other"}) is False and p.read_bytes() == mine
            fresh = root / "j20260101-000001-aaaa" / "fresh.json"
            assert vk._write_json_once(fresh, {"a": 1}) and json.loads(fresh.read_text()) == {"a": 1}
            assert not list((root / "j20260101-000001-aaaa").glob("*.tmp")), "no temp left"
    finally:
        _reap(owner.pid, watched.pid, job.pid, child)


def test_python_children_print_unbuffered():
    """Review finding: a python child writing to a FILE block-buffers its
    stdout (~8 KB), so read_job showed an empty tail for a whole running job
    and a timed-out run_process lost everything printed before the kill (a
    hard kill never flushes). PYTHONUNBUFFERED=1 is now set unless the
    caller's env names it -- even to remove it."""
    import sys
    code = "import time\nfor i in range(40):\n    print('tick', i)\n    time.sleep(0.25)\n"
    with _jobs_sandbox():
        j = vk.run_process(sys.executable, ["-c", code], background=True)
        st = _poll(lambda: (lambda s: s if "tick 2" in s["stdout_tail"] else None)(
            vk.read_job(j["job_id"])), 6)
        assert st and st["state"] == "running", st
    got = vk.run_process(sys.executable, ["-c", code], timeout_s=2)
    assert got["timed_out"] and "tick 0\ntick 1" in got["stdout"], got
    got = vk.run_process(sys.executable, ["-c", "import os; print(os.environ.get("
                                               "'PYTHONUNBUFFERED', 'unset'))"],
                         env={"PYTHONUNBUFFERED": None})
    assert got["stdout"] == "unset\n", got


def test_foreground_timeout_zero_means_up_to_the_cap():
    """Review finding: timeout_s=0 meant 'no limit' for a background job but
    a 1-second kill in the foreground (max(1, 0)), with nothing saying why.
    0 now means up to the cap in the foreground -- what wait_seconds=0
    means for a test run -- for run_process and run_ahk_snippet alike."""
    import sys
    with _patched(max_wait_s=lambda: 6):
        got = vk.run_process(sys.executable, ["-c", "import time; time.sleep(2); print('done')"],
                             timeout_s=0)
        assert got["exit_code"] == 0 and got["stdout"] == "done\n", got
        assert "timeout_capped" not in got, got
        got = vk.run_ahk_snippet('Sleep(1500)\nOut("done")', timeout_s=0)
        assert got["exit_code"] == 0 and got["output"] == "done", got
        n, note = vk._cap_timeout(None, 30, "x")
        assert n == 6 and "capped to 6" in note, note
        assert vk._cap_timeout(0, 30, "x") == (6, "")
        assert vk._cap_timeout(-5, 30, "x") == (6, "")
        assert vk._cap_timeout(3, 30, "x") == (3, "")


def test_stop_module_grace_is_capped_with_the_call():
    """Review finding: stop_module clamped grace_s at 60 -- alone already past
    a remote bridge's 60 s -- and spends process scans and a post-kill wait
    around it. It now goes through _cap_wait with that time reserved, so the
    WHOLE call stays inside max_wait_s(), and says so (grace_capped)."""
    import sys
    with _patched(max_wait_s=lambda: 50):
        n, note = vk._cap_wait(60, "grace_s", 5, "call it again",
                               reserve=vk.STOP_KILL_WAIT_S + vk.STOP_SCAN_RESERVE_S)
        assert n == 50 - vk.STOP_KILL_WAIT_S - vk.STOP_SCAN_RESERVE_S, n
        assert "capped to" in note and "less" in note and "call it again" in note, note
        assert vk._cap_wait(60, "x", 5, "y", reserve=100)[0] == 1, "never below 1 s"
    body = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                            creationflags=vk._CREATE_NO_WINDOW)
    try:
        with _sandbox(), _patched(max_wait_s=lambda: 12,
                                  _body_processes=lambda: [{"pid": body.pid, "base": "CapProbeZz",
                                                            "cmd": "", "started": ""}]):
            t0 = time.time()
            r = vk.stop_module("Cap Probe Zz", grace_s=60)
            took = time.time() - t0
        assert r["stopped"] is True and r["how"] == "killed", r
        assert "capped to 2" in r.get("grace_capped", ""), r
        assert took < 12, f"the call took {took:.1f} s, past the cap"
    finally:
        _reap(body.pid)


def test_com_servers_left_by_a_timeout_are_reported():
    """Review finding: a timeout ends the program's whole job, but an
    out-of-process COM server it drove (Excel.Application) is started by
    DcomLaunch, outside the job -- killed listed python, and a hidden
    EXCEL.EXE kept the workbook locked. Such servers started during the run
    are now reported as possibly_left_running (never killed: one could be
    the user's own). _com_strays is driven with a fake process list here --
    a test never starts the user's Office apps."""
    import sys
    from datetime import datetime
    since = datetime(2026, 10, 1, 12, 0, 0)
    rows = [
        {"pid": 11, "ppid": 4, "name": "EXCEL.EXE", "cmd": '"EXCEL.EXE" /automation -Embedding',
         "started": "20261001120005"},
        {"pid": 12, "ppid": 4, "name": "WINWORD.EXE", "cmd": '"WINWORD.EXE" -Embedding',
         "started": "20261001115000"},                       # before the run: not ours
        {"pid": 13, "ppid": 4, "name": "EXCEL.EXE", "cmd": '"EXCEL.EXE" -Embedding',
         "started": "20261001120010"},                       # one the run already killed
        {"pid": 14, "ppid": 4, "name": "notepad.exe", "cmd": "notepad x-Embeddingish.txt",
         "started": "20261001120010"},                       # not a COM server flag
        {"pid": 15, "ppid": 4, "name": "RuntimeBroker.exe",
         "cmd": os.environ.get("WINDIR", "C:\\Windows") + "\\System32\\RuntimeBroker.exe -Embedding",
         "started": "20261001120010"},                       # Windows' own broker
        {"pid": 16, "ppid": 4, "name": "OpenConsole.exe",
         "cmd": '"C:\\Program Files\\WindowsApps\\Microsoft.WindowsTerminal_1_x64\\'
                'OpenConsole.exe" -Embedding', "started": "20261001120010"},   # a Store package
        {"pid": 17, "ppid": 4, "name": "WINWORD.EXE",
         "cmd": '"C:\\Program Files\\Microsoft Office\\root\\Office16\\WINWORD.EXE" '
                '/Automation -Embedding', "started": "20261001120011"},
    ]
    with _patched(_cim_processes=lambda where="": rows):
        assert vk._com_strays(since, {13}) == [{"pid": 11, "image": "EXCEL.EXE"},
                                               {"pid": 17, "image": "WINWORD.EXE"}]
    stray = [{"pid": 4242, "image": "EXCEL.EXE"}]
    with _patched(_com_strays=lambda since, exclude: stray):
        got = vk.run_process(sys.executable, ["-c", "import time; time.sleep(20)"], timeout_s=1)
        assert got["timed_out"] and got["possibly_left_running"] == stray, got
        assert "possibly_left_running" in got["note"] and "DcomLaunch" in got["note"], got
        got = vk.run_ahk_snippet("Sleep(20000)", timeout_s=1)
        assert got["timed_out"] and got["possibly_left_running"] == stray, got
        got = vk.run_process(sys.executable, ["-c", "print(1)"])
        assert "possibly_left_running" not in got, "only looked for after a timeout"


def test_ensure_python_env_refuses_bad_names_and_specs():
    """ensure_python_env (2026-10-14 feedback: a module needed pypdf and its
    author hand-built a venv) takes plain requirement specs only — a name,
    optional [extras], optional version specifiers. Anything else pip would
    accept (an option, a URL, a path, a VCS link, a marker) is refused before
    any process starts. The env name is cleaned the way VkPythonExe cleans
    it, and a name that cleans to nothing (or to dots) is refused."""
    assert vk._pyenv_name("pdf") == "pdf"
    assert vk._pyenv_name(" my env/x ") == "myenvx"
    assert vk._pyenv_name("a.b-c_1") == "a.b-c_1"
    for bad in ("", "  ", "..", ".", "/\\", None):
        _raises(lambda b=bad: vk._pyenv_name(b), "short name", exc=vk.VoiceKitError)
    assert vk._pyenv_specs(["pypdf", "pypdf==5.1.0", "requests[socks, http2] >= 2.31, <3",
                            "Foo_Bar.baz", "a~=1.0", " PyPDF "]) == \
        ["pypdf", "pypdf==5.1.0", "requests[socks,http2]>=2.31,<3", "Foo_Bar.baz", "a~=1.0"]
    assert vk._pyenv_specs(None) == [] and vk._pyenv_specs("pypdf") == ["pypdf"]
    for bad in ("-r requirements.txt", "--index-url=https://evil", "-e .",
                "git+https://github.com/x/y", "pkg @ https://x/pkg.whl", "https://x/pkg.whl",
                "./local", "C:\\wheels\\x.whl", "pkg; python_version<'3.9'", "a b",
                "pkg==1.0 --hash=sha256:00", "pkg[extra",
                # pip installs a "name" ending in an archive extension as a
                # FILE (review 2026-10-14) — refused whatever the case.
                "evil.whl", "pkg-1.0-py3-none-any.whl", "thing.tar.gz", "x.zip", "X.ZIP",
                "a.tgz", "a.tar", "a.tar.bz2", "a.tbz", "a.tar.xz", "a.txz", "evil.whl==1"):
        _raises(lambda b=bad: vk._pyenv_specs([b]), "", exc=vk.VoiceKitError)
    # ...but a dotted name that merely CONTAINS such a word is a name.
    assert vk._pyenv_specs(["zope.interface", "backports.zoneinfo", "tarfile-x"]) == \
        ["zope.interface", "backports.zoneinfo", "tarfile-x"]
    _raises(lambda: vk._pyenv_specs(["p"] * (vk.PYENV_MAX_PACKAGES + 1)), "At most",
            exc=vk.VoiceKitError)
    # The interpreter an environment is made from is the BASE install, never
    # the server's own venv python (measured from mcp\.venv 2026-10-14).
    import sys
    base = Path(vk._base_python())
    assert base.is_file(), base
    if sys.prefix != sys.base_prefix:                  # running in a venv (mcp\.venv)
        assert _path_key_t(base.parent) != _path_key_t(Path(sys.prefix) / "Scripts"), base


def test_ensure_python_env_refuses_a_name_it_would_change():
    """ensure_python_env('../x') used
    to clean the name to '..x' and build a venv there. A name that isn't
    already plain (letters, digits, '_', '-', '.'; no leading dot; no '..')
    is refused in plain words and nothing is created. _pyenv_name itself —
    the mirror of VkPythonExe — still cleans the same way."""
    with _sandbox() as d:
        for bad in ("../x", "..x", ".hidden", "a..b", "my env", "pdf/x", "é"):
            _raises(lambda b=bad: vk.ensure_python_env(b, []), "can't be an env name",
                    "Nothing was created", exc=vk.VoiceKitError)
        assert not (d / "tools").exists()
        for good in ("pdf", "a.b-c_1", "UPPER.v2", "_"):
            assert vk._pyenv_new_name(good) == good
        _raises(lambda: vk._pyenv_new_name(""), "short name", exc=vk.VoiceKitError)
        assert vk._pyenv_name("../x") == "..x"       # the mirror is unchanged


def _path_key_t(p) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


_PYENV_NAMES = ["pdf", " my env/x ", "a.b-c_1", "Karbon File", "UPPER.v2", "..", ".", "",
                "/\\", "..\\..", "a/../b", "é", "naïve", "x" * 64, "x" * 65,
                "tab\there", "semi;colon", "-dash-", "_"]


def test_vk_python_exe_matches_the_writer():
    """VkPythonExe (lib\\_Common.ahk) and _pyenv_name/_pyenv_dir are a
    mirrored pair (review 2026-10-14): a body asks for the env by the name
    it was told and must land on the folder ensure_python_env made. Run the
    REAL AHK function on the same names against environments made where the
    writer would make them, and compare. A name the writer refuses has no
    folder, so VkPythonExe must say "" for it — non-ASCII letters included
    (both sides keep ASCII [\\w-.] only)."""
    sep = "\x1e"
    with _sandbox() as d:
        want = []
        for nm in _PYENV_NAMES:
            try:
                exe = vk._pyenv_dir(vk._pyenv_name(nm)) / "Scripts" / "python.exe"
            except vk.VoiceKitError:
                want.append("")
                continue
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"")
            want.append(_path_key_t(exe))
        # A name the writer refuses only for its LENGTH still sanitizes to a
        # folder name: plant that folder, so VkPythonExe must refuse the name
        # itself rather than pass because nothing is there (code review).
        long_exe = vk._pyenv_dir("x" * 65) / "Scripts" / "python.exe"
        long_exe.parent.mkdir(parents=True, exist_ok=True)
        long_exe.write_bytes(b"")
        src, out = d / "names.txt", d / "out.txt"
        src.write_text(sep.join(_PYENV_NAMES), encoding="utf-8", newline="")
        _run_common_probe(
            d,
            's := ""\n'
            'for v in StrSplit(FileRead(A_Args[1], "UTF-8"), Chr(30))\n'
            '    s .= (A_Index > 1 ? Chr(30) : "") VkPythonExe(v, A_Args[3])\n'
            'f := FileOpen(A_Args[2], "w", "UTF-8-RAW"), f.Write(s), f.Close()',
            str(src), str(out), str(d))
        got = out.read_text(encoding="utf-8").split(sep)
        assert len(got) == len(want), (got, want)
        for nm, a, p in zip(_PYENV_NAMES, got, want):
            assert (_path_key_t(a) if a else "") == p, \
                f"VkPythonExe drifted for {nm!r}:\n  AHK   : {a!r}\n  Python: {p!r}"


def test_ensure_python_env_makes_reuses_and_hands_off():
    """End to end, OFFLINE, in a sandboxed VoiceKit folder and jobs folder:
    the first call makes tools\\python\\<env>\\ from the base interpreter
    (pyvenv.cfg's home is the base install, not mcp\\.venv) through an
    install job and reports 'pip' installed; the second call is read-only
    (no job, nothing changed); an install that outlasts wait_s comes back as
    a running job (and a second call meanwhile points at the same job)
    instead of being killed; and a pip failure (no index allowed) is a
    'failed' answer with pip's own words. What needs the network — a real
    package from the index — isn't tested here."""
    import sys
    with _sandbox(reload=None, libs=None) as d, _jobs_sandbox() as jobs:
        got = vk.ensure_python_env("probe", ["pip"])
        assert got["ok"] is True and got["state"] == "ready" and got["changed"] is True, got
        py = Path(d) / "tools" / "python" / "probe" / "Scripts" / "python.exe"
        assert Path(got["python"]) == py and py.is_file(), got
        assert any(s.startswith("pip==") for s in got["installed"]), got
        assert 'VkPythonExe("probe")' in got["how_to_use"] and got.get("job_id"), got
        cfg = (py.parent.parent / "pyvenv.cfg").read_text(encoding="utf-8")
        home = re.search(r"(?m)^home\s*=\s*(.+)$", cfg).group(1).strip()
        assert _path_key_t(home) == _path_key_t(Path(vk._base_python()).parent), cfg
        assert _path_key_t(home) != _path_key_t(Path(sys.prefix) / "Scripts"), cfg

        # Read-only the second time: no job is started.
        n_jobs = len(list(jobs.iterdir()))
        again = vk.ensure_python_env("probe", ["pip"])
        assert again["ok"] and again["changed"] is False and "job_id" not in again, again
        assert "nothing was run but a check" in again["note"], again
        assert len(list(jobs.iterdir())) == n_jobs, "a satisfied environment starts no job"

        # An install that outlasts the wait: handed back as a job, not killed.
        slow = vk.ensure_python_env("slow", [], wait_s=1)
        assert slow["state"] == "installing" and slow["ok"] is False, slow
        jid = slow["job_id"]
        mid = vk.ensure_python_env("slow", [])
        assert mid["state"] == "installing" and mid["job_id"] == jid, (mid, slow)
        # A server restart (or a second server) has no _PYENV_JOBS entry: the
        # job's meta.json still names its environment, so no second pip starts.
        with vk._PYENV_LOCK:
            vk._PYENV_JOBS.clear()
        n_jobs = len(list(jobs.iterdir()))
        restarted = vk.ensure_python_env("slow", [])
        assert restarted["state"] == "installing" and restarted["job_id"] == jid, restarted
        assert len(list(jobs.iterdir())) == n_jobs, "a second install job was started"
        st = _poll(lambda: (lambda s: s if s["state"] != "running" else None)(
            vk.read_job(jid)), 120)
        assert st and st["exit_code"] == 0, st
        done = vk.ensure_python_env("slow", [])
        assert done["ok"] and done["changed"] is False, done

        # A failing pip: the answer says so with pip's own output.
        old = os.environ.get("PIP_NO_INDEX")
        os.environ["PIP_NO_INDEX"] = "1"           # offline and fast: no index at all
        try:
            bad = vk.ensure_python_env("probe", ["nosuchpackagezzq"])
        finally:
            if old is None:
                os.environ.pop("PIP_NO_INDEX", None)
            else:
                os.environ["PIP_NO_INDEX"] = old
        assert bad["ok"] is False and bad["state"] == "failed" and bad["exit_code"], bad
        assert "nosuchpackagezzq" in bad["output_tail"].lower(), bad
        assert bad["installed"] == [], bad        # only the REQUESTED packages are listed
        assert not vk._PYENV_JOBS, vk._PYENV_JOBS


def test_background_jobs_and_list_processes_keep_token_names_masked():
    """Review finding: a name that came in as a token was masked when the
    SAME call echoed it (privacy.take_expanded), but a background job's
    read_job, and list_processes' command lines, are later calls -- a job
    handed '<file#..>.pdf' that printed the bare file name, or a command
    line carrying it, came back in clear. Every launch now remembers the
    TOKENS its inputs carried (never the names) and those calls re-expand
    them, so the names are masked there too."""
    import sys
    server = _server_or_none()

    def guarded(fn, *a, **kw):
        if server is not None:
            return server._guard(fn, *a, **kw)
        pv.start_call()
        return _pv(fn(*a, **kw), known=pv.take_expanded())

    with _privacy_sandbox() as s, _jobs_sandbox():
        script = s.temp / "pb.py"
        script.write_text("import os, sys, time\n"
                          "print('Processing', os.path.basename(sys.argv[1]), flush=True)\n"
                          "time.sleep(int(sys.argv[2]))\n", encoding="utf-8")
        shown = _pv(str(s.inv))
        ftok = re.search(rf"<file#{_T}>\.pdf", shown).group(0)
        g = guarded(vk.run_process, sys.executable, [str(script), shown, "0"])
        assert g["exit_code"] == 0 and "<file#" in g["stdout"], g
        assert "Smith" not in json.dumps(g), "the foreground case (same call) was already masked"
        # (The sandbox's jobs folder is a random name under %TEMP%, so the
        # reply masks job ids here: they are taken from _JOBS instead.)
        before = set(vk._JOBS)
        b = guarded(vk.run_process, sys.executable, [str(script), shown, "30"], background=True)
        jid = (set(vk._JOBS) - before).pop()
        assert "tokens" not in b, "tokens are kept in meta.json, not handed out"
        meta = json.loads((vk._jobs_dir() / jid / "meta.json").read_text(encoding="utf-8"))
        assert meta["tokens"] and all(t.startswith(("<dir#", "<file#")) for t in meta["tokens"])
        assert "Smith" not in json.dumps(meta["tokens"]), "never the names"
        st = _poll(lambda: (lambda x: x if "Processing" in x.get("stdout_tail", "") else None)(
            guarded(vk.read_job, jid)))
        assert st and "<file#" in st["stdout_tail"], st
        assert "Smith" not in json.dumps(st) and "Invoice" not in json.dumps(st), st
        # A bare token argument, cwd a masked client folder: the command line
        # list_processes shows carries the name -- masked.
        before = set(vk._JOBS)
        guarded(vk.run_process, sys.executable, [str(script), ftok, "30"],
                cwd=_pv(str(s.client)), background=True)
        jid2 = (set(vk._JOBS) - before).pop()
        rows = _poll(lambda: [p for p in guarded(vk.list_processes, "python")["processes"]
                              if p.get("voicekit", "").startswith("job ")])
        assert rows, "the job's python shows up"
        blob = json.dumps(rows)
        assert "Smith" not in blob and "Invoice" not in blob, rows
        assert "<file#" in blob, rows
        st = guarded(vk.read_job, jid2)
        assert "Smith" not in json.dumps(st) and "Invoice" not in json.dumps(st), st
        s1 = guarded(vk.stop_job, jid)
        assert s1["stopped"] and "Smith" not in json.dumps(s1), s1
        guarded(vk.stop_job, jid2)


def test_list_processes_tags_voicekit():
    """Feedback #7: a ProcessExist("python.exe") check matched VoiceKit's own
    server. list_processes lists everything with command lines and tags
    VoiceKit's own processes (this server first), so a caller checks a pid
    instead of an image name."""
    import sys
    got = vk.list_processes("python")
    me = [p for p in got["processes"] if p["pid"] == os.getpid()]
    assert me and me[0]["voicekit"] == "this MCP server", got["processes"][:3]
    assert got["processes"][0].get("voicekit"), "VoiceKit's own processes come first"
    assert "ProcessExist('python.exe')" in got["note"] and got["this_server_pid"] == os.getpid()
    assert all("command_line" not in p
               for p in vk.list_processes("python", include_command_line=False)["processes"])
    one = vk.list_processes("e", max_rows=1)
    assert one["shown"] == 1 and "more not shown" in one["note"], one
    # The default is short: VoiceKit's own rows only (others counted), and
    # command lines only on those rows unless include_command_line asks.
    short = vk.list_processes()
    assert short["processes"] and all(p.get("voicekit") for p in short["processes"]), short
    assert short["others_not_listed"] > 0 and "pass name=" in short["note"], short
    assert all("command_line" in p for p in short["processes"]), short["processes"][:2]
    # The scan's own PowerShell is never a row.
    assert not [p for p in vk.list_processes("powershell", max_rows=2000)["processes"]
                if "Get-CimInstance Win32_Process" in str(p.get("command_line", ""))
                and p.get("voicekit")], "list_processes listed its own scan"
    named = vk.list_processes("e", max_rows=2000)
    assert any("command_line" not in p for p in named["processes"] if not p.get("voicekit"))
    assert all("command_line" in p for p in named["processes"] if p.get("voicekit"))
    assert all("command_line" in p for p in
               vk.list_processes("e", include_command_line=True, max_rows=30)["processes"])
    # A live run_process / snippet tree is tagged while it runs.
    import threading
    box: dict = {}
    t = threading.Thread(target=lambda: box.setdefault(
        "r", vk.run_process(sys.executable, ["-c", "import time; time.sleep(4)"], timeout_s=20)))
    t.start()
    try:
        tagged = _poll(lambda: [p for p in vk.list_processes("python")["processes"]
                                if p.get("voicekit") == "run_process"], 8)
        assert tagged, "a running run_process child is tagged"
    finally:
        t.join(30)
    # The tag rules, on synthetic rows (no real master/body/macro needed).
    root = str(vk.REPO_ROOT)
    ahk = os.path.basename(vk.AHK_EXE)
    rows = [{"pid": 900001, "ppid": 1, "name": ahk, "started": "20260101000000",
             "cmd": f'"{vk.AHK_EXE}" "{root}\\VoiceKit.ahk"'},
            {"pid": 900002, "ppid": 1, "name": ahk, "started": "20260101000000",
             "cmd": f'"{vk.AHK_EXE}" "{root}\\hotkeys\\bodies\\WebScrape.body.ahk"'},
            {"pid": 900003, "ppid": 1, "name": ahk, "started": "20260101000000",
             "cmd": f'"{vk.AHK_EXE}" "{root}\\macros\\SplitPages.ahk" "C:\\x.pdf"'},
            {"pid": 900004, "ppid": 1, "name": ahk, "started": "20260101000000",
             "cmd": f'"{vk.AHK_EXE}" "{root}\\lib\\LoopRunner.ahk" "SendAmount"'},
            {"pid": 900005, "ppid": 1, "name": "python.exe", "started": "20260101000000",
             "cmd": f'python.exe "{root}\\mcp\\server.py"'},
            {"pid": 900006, "ppid": 1, "name": ahk, "started": "20260101000000",
             "cmd": f'"{vk.AHK_EXE}" "C:\\elsewhere\\VoiceKit.ahk"'},
            {"pid": 900007, "ppid": os.getpid(), "name": "powershell.exe",
             "started": "20260101000000", "cmd": "powershell -Command x"}]
    tags = vk._voicekit_tags(rows)
    assert tags[900001] == "VoiceKit master", tags
    assert tags[900002] == "module body Web Scrape", tags
    assert tags[900003] == "macro Split Pages", tags
    assert tags[900004] == "loop Send Amount", tags
    assert tags[900005] == "VoiceKit MCP server (other instance)", tags
    assert 900006 not in tags, "another tree's master is not this VoiceKit's"
    assert tags[900007] == "started by this MCP server", tags


def test_run_ahk_snippet_timeout_kills_the_tree():
    """The reported case: a snippet whose Run() child outlived the timeout
    and held its log open. A timeout now ends the snippet AND what it
    started; a snippet that finishes normally keeps what it Run() on purpose
    and reports it (left_running)."""
    got = vk.run_ahk_snippet('Run("ping -n 60 127.0.0.1",, "Hide", &pid)\nOut(pid)\n'
                             'Sleep(60000)', timeout_s=3)
    ping = int(got["output"].strip())
    try:
        assert got["timed_out"] is True, got
        images = [p["image"].lower() for p in got["killed"]]
        assert os.path.basename(vk.AHK_EXE).lower() in images, images
        assert ping in [p["pid"] for p in got["killed"]], got
        assert not _gone_within([ping]), "the snippet's child must be gone"
    finally:
        _reap(ping)
    got = vk.run_ahk_snippet('Run("ping -n 60 127.0.0.1",, "Hide", &pid)\nOut(pid)')
    ping = int(got["output"].strip())
    try:
        assert got["exit_code"] == 0 and got["timed_out"] is False, got
        assert [p["pid"] for p in got.get("left_running", [])] == [ping], got
        assert _alive(ping), "a child the snippet Run() on purpose is left running"
        assert "left_running" in got["note"], got
    finally:
        _reap(ping)


def test_kill_request_ends_a_requests_tree():
    """The cancel hook, without fastmcp: work started under one request id
    (CURRENT_REQUEST, which server._guard sets) is ended by
    kill_request(that id) — and only that request's work."""
    import sys
    import threading
    key, other = (12345, "7"), (12345, "8")
    assert vk.kill_request(None) == []
    box: dict = {}

    def call():
        vk.CURRENT_REQUEST.set(key)
        box["r"] = vk.run_process(sys.executable, ["-c", "import time; time.sleep(40)"],
                                  timeout_s=45)
    t = threading.Thread(target=call)
    t0 = time.time()
    t.start()
    try:
        tree = _poll(lambda: next((tr for tr in list(vk._LIVE.values())
                                   if tr.request == key and tr.pids()), None), 10)
        assert tree, "the run registers under its request"
        assert vk.kill_request(other) == [], "another request's id kills nothing"
        killed = vk.kill_request(key)
        assert tree.pid in [p["pid"] for p in killed], killed
        t.join(20)
        r = box["r"]
        assert r["cancelled"] is True and r["exit_code"] is None and r["timed_out"] is False, r
        assert time.time() - t0 < 20 and "cancelled" in r["note"], r
        assert not _gone_within([tree.pid])
    finally:
        t.join(30)
    assert vk.CURRENT_REQUEST.get() is None, "the request id never leaks into another context"


def test_a_cancel_before_the_tree_exists_still_ends_it():
    """Review finding (2026-10-01): kill_request only saw trees already in
    _LIVE, so a cancel that landed while the tool's thread was still getting
    ready (token expansion, run-folder pruning, Popen) killed nothing and the
    run went its full timeout. A cancelled request is now remembered: a run
    not yet started starts nothing, and one that registers after the cancel
    is ended as it registers. request_done (server._guard's finally) forgets
    it."""
    import sys
    key = (54321, "late-1")
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    with tempfile.TemporaryDirectory() as d:
        out, err = Path(d) / "o.txt", Path(d) / "e.txt"
        tok = vk.CURRENT_REQUEST.set(key)
        try:
            assert vk.kill_request(key) == [], "nothing was running yet"
            assert vk.request_cancelled(key)
            # 1. cancelled before _run_bounded: nothing starts
            t0 = time.time()
            r = vk._run_bounded(sleeper, 20, cwd=d, out_path=out, err_path=err)
            assert r["cancelled"] is True and r["exit_code"] is None, r
            assert time.time() - t0 < 2, "started anyway"
            # 2. the cancel lands between that check and _track (the race the
            # review measured): the tree is ended the moment it registers
            real = vk.request_cancelled
            vk.request_cancelled = lambda request=None: False
            try:
                t0 = time.time()
                r = vk._run_bounded(sleeper, 20, cwd=d, out_path=out, err_path=err)
            finally:
                vk.request_cancelled = real
            assert r["cancelled"] is True and r["timed_out"] is False, r
            assert time.time() - t0 < 10, f"ran on for {time.time() - t0:.1f} s"
            # 3. the call returned: its cancellation is forgotten
            vk.request_done(key)
            assert not vk.request_cancelled(key)
            r = vk._run_bounded([sys.executable, "-c", "print('ran')"], 20, cwd=d,
                                out_path=out, err_path=err)
            assert r["exit_code"] == 0 and not r["cancelled"], r
        finally:
            vk.request_done(key)
            vk.CURRENT_REQUEST.reset(tok)


def test_quiet_cancel_survives_a_late_respond():
    """The race behind the wire test's one flake ("Request already responded
    to" in the server's stderr): a sync tool runs in a worker thread that a
    cancel can't interrupt, so the handler can come back from it and reach
    respond() with no checkpoint in between — AFTER cancel() marked the
    request completed. Stock respond() asserts on that, and the assertion
    escaped into the server's task group. Driven deterministically here on
    a real RequestResponder: cancel, then respond — nothing may raise, no
    reply may be written, and the request leaves the in-flight table once."""
    import asyncio
    import importlib
    import sys
    try:
        import anyio  # noqa: F401
        from mcp.shared.session import RequestResponder
    except Exception:
        print("      (skipped: the mcp SDK isn't importable here)")
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        server = importlib.import_module("server")
    except Exception as e:  # noqa: BLE001
        print(f"      (skipped: server.py not importable here: {e})")
        return
    # Importing server.py installed the patch; a False here would mean the
    # SDK's shape moved and the stock (reply-sending, asserting) path is live.
    assert (getattr(RequestResponder.respond, "__name__", "") == "_respond_unless_cancelled"
            and getattr(RequestResponder.cancel, "__name__", "") == "_cancel_without_reply"), \
        "the SDK shape changed — server.py's quiet-cancel patch no longer applies"

    sent, completed = [], []

    class FakeSession:
        async def _send_response(self, request_id, response):
            sent.append((request_id, response))

    async def scenario():
        r = RequestResponder(request_id=7, request_meta=None, request=None,
                             session=FakeSession(), on_complete=completed.append)
        with r:
            await r.cancel()                 # the client's notifications/cancelled
            await r.respond({"late": True})  # the worker finished anyway
        return r

    r = asyncio.run(scenario())
    assert sent == [], f"a cancelled request must never be answered: {sent}"
    assert completed == [r], "the request must leave the in-flight table exactly once"

    # An uncancelled request still answers normally.
    async def normal():
        r2 = RequestResponder(request_id=8, request_meta=None, request=None,
                              session=FakeSession(), on_complete=completed.append)
        with r2:
            await r2.respond({"ok": True})
    asyncio.run(normal())
    assert sent == [(8, {"ok": True})], sent


def test_list_running_and_stop_module():
    """The lifecycle pair, against REAL processes. The graceful path is the
    AHK-reads/Python-writes seam for the stop flag: stop_module (Python,
    _body_stop_file) drops the flag, BodyStopRequested (_Common.ahk,
    BodyStopFile) must derive the SAME name, consume it, and the body exits
    0 — if the two sides ever disagree, 'graceful' becomes 'killed' and this
    fails. The kill path proves a body that never checks still stops, scoped
    to its own PID."""
    with _sandbox(reload=None) as d:
        bodies = Path(d) / "hotkeys" / "bodies"
        bodies.mkdir(parents=True)
        # Name parity first — cheaper to diagnose than a failed stop.
        assert vk._body_stop_file("My Module!").name == "body-stop-MyModule.flag"

        polite = bodies / "StopProbeZz.body.ahk"
        polite.write_text(
            "#Requires AutoHotkey v2.0\n"
            f'#Include "{REAL_COMMON}"\n'
            "root := A_Args[1]\n"
            "Loop 300 {\n"
            '    if BodyStopRequested("StopProbeZz", root)\n'
            "        ExitApp(0)\n"
            "    Sleep(100)\n"
            "}\n"
            "ExitApp(9)\n", encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(polite), d])
        try:
            deadline = time.monotonic() + 15
            seen = None
            while time.monotonic() < deadline:
                seen = next((e for e in vk.list_running()["running"]
                             if e["base"] == "StopProbeZz"), None)
                if seen:
                    break
            assert seen, "the launched body never showed up in list_running"
            assert seen["pid"] == p.pid, seen
            assert seen["name"] == "Stop Probe Zz", seen

            got = vk.stop_module("Stop Probe Zz", grace_s=20)
            assert got["how"] == "graceful", got
            assert p.wait(timeout=10) == 0, "a graceful stop must exit via ExitApp(0)"
            assert not vk._body_stop_file("StopProbeZz").exists(), \
                "the flag must not leak into the next run"
            assert not any(e["base"] == "StopProbeZz"
                           for e in vk.list_running()["running"])
            try:
                vk.stop_module("Stop Probe Zz")
                assert False, "stopping a stopped module must say so"
            except vk.VoiceKitError as e:
                assert "no body process" in str(e)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)

        # A body that never checks the flag: killed, exit code nonzero.
        rude = bodies / "KillProbeZz.body.ahk"
        rude.write_text("#Requires AutoHotkey v2.0\nSleep(120000)\nExitApp(0)\n",
                        encoding="utf-8")
        p2 = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(rude)])
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if any(e["base"] == "KillProbeZz"
                       for e in vk.list_running()["running"]):
                    break
            got = vk.stop_module("Kill Probe Zz", grace_s=1)
            assert got["how"] == "killed", got
            assert p2.wait(timeout=10) != 0, "a force-kill can't exit 0"
            assert not vk._body_stop_file("KillProbeZz").exists()
        finally:
            if p2.poll() is None:
                p2.kill()
                p2.wait(timeout=10)


def test_body_single_instance_mutex():
    """BodySingleInstance: the duplicate-instance fix, against real processes.

    #SingleInstance compares hidden-window titles and a starting script only
    creates that window once loading finishes, so two quick launches both
    pass the check (measured — that race is how a session ended up with two
    scrapers walking the same grid). The kernel mutex is atomic: with the
    first instance holding it, a second launch of the same base must exit 0
    quietly BEFORE reaching the body's code, while a different base sails
    through."""
    with tempfile.TemporaryDirectory() as d:
        # #SingleInstance Off on purpose: the directive must not help, so a
        # second exit-0 here proves the MUTEX alone stops the duplicate. (Off
        # also avoids v2's DEFAULT — Prompt — whose modal dialog would wedge
        # the second instance before the mutex line ever ran; measured.)
        marker = Path(d) / "ran.txt"
        script = Path(d) / "MutexProbeZz.ahk"
        script.write_text(
            "#Requires AutoHotkey v2.0\n"
            "#SingleInstance Off\n"
            f'#Include "{REAL_COMMON}"\n'
            'BodySingleInstance("MutexProbeZz")\n'
            f'FileAppend("ran`n", "{marker}", "UTF-8")\n'
            'DllCall("Sleep", "UInt", 30000)\n', encoding="utf-8")
        p1 = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(script)])
        p2 = None
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not marker.exists():
                time.sleep(0.1)
            assert marker.exists(), "the first instance never claimed the mutex"

            p2 = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(script)])
            assert p2.wait(timeout=15) == 0, \
                "the losing instance must exit 0 quietly, like #SingleInstance Ignore"
            assert p1.poll() is None, "the holder must keep running"
            assert marker.read_text(encoding="utf-8-sig") == "ran\n", \
                "the losing instance must exit BEFORE the body's code runs"

            # A different base is a different mutex — it must not be blocked.
            other_marker = Path(d) / "other.txt"
            other = Path(d) / "OtherProbeZz.ahk"
            other.write_text(
                "#Requires AutoHotkey v2.0\n"
                "#SingleInstance Off\n"
                f'#Include "{REAL_COMMON}"\n'
                'BodySingleInstance("OtherProbeZz")\n'
                f'FileAppend("ran`n", "{other_marker}", "UTF-8")\n'
                "ExitApp(0)\n", encoding="utf-8")
            p3 = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(other)])
            assert p3.wait(timeout=15) == 0
            assert other_marker.exists(), "a different base must not be blocked"
        finally:
            for p in (p1, p2):
                if p is not None and p.poll() is None:
                    p.kill()
                    p.wait(timeout=10)


def test_read_module_status_joins_line_and_liveness():
    """read_module_status names the four states. The one that matters is
    "line but no process": a body that died leaves a status line behind, and
    reporting that line without the liveness check reads as progress."""
    with _sandbox(reload=None) as d:
        bodies = Path(d) / "hotkeys" / "bodies"
        bodies.mkdir(parents=True)
        (Path(d) / "hotkeys" / "StatProbeZz.ahk").write_text("; launcher\n", encoding="utf-8")
        # Never ran: no process, no line.
        got = vk.read_module_status("Stat Probe Zz")
        assert got["running"] is False and got["status"] is None, got
        assert "never published" in got["note"], got

        # A body that publishes, then exits: line WITHOUT a process.
        body = bodies / "StatProbeZz.body.ahk"
        body.write_text(
            "#Requires AutoHotkey v2.0\n"
            "#SingleInstance Off\n"
            f'#Include "{REAL_COMMON}"\n'
            'BodyStatus("StatProbeZz", "12 / 766 - Acme", A_Args[1])\n'
            "ExitApp(0)\n", encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(body), d],
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        got = vk.read_module_status("Stat Probe Zz")
        assert got["running"] is False, got
        assert got["status"]["text"] == "12 / 766 - Acme", got
        assert "Not running" in got["note"], got

        # Running WITH a line: both halves, and the stuck-vs-working hint.
        live = bodies / "LiveProbeZz.body.ahk"
        (Path(d) / "hotkeys" / "LiveProbeZz.ahk").write_text("; launcher\n", encoding="utf-8")
        live.write_text(
            "#Requires AutoHotkey v2.0\n"
            "#SingleInstance Off\n"
            f'#Include "{REAL_COMMON}"\n'
            'BodyStatus("LiveProbeZz", "3 / 9 - working", A_Args[1])\n'
            'DllCall("Sleep", "UInt", 30000)\n', encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(live), d])
        try:
            deadline = time.monotonic() + 15
            got = {}
            while time.monotonic() < deadline:
                got = vk.read_module_status("Live Probe Zz")
                if got["running"] and got["status"]:
                    break
                time.sleep(0.3)
            assert got["running"] is True and got["pids"] == [p.pid], got
            assert got["status"]["text"] == "3 / 9 - working", got
            assert "running_seconds" in got and "stuck" in got["note"], got
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)

        try:
            vk.read_module_status("No Such Module Zz")
            assert False, "an unknown module must raise"
        except vk.VoiceKitError as e:
            assert "No hotkey module" in str(e)


def test_module_status_says_when_a_body_sits_on_a_dialog():
    """2026-10-14 feedback: an uncaught error in a body showed AutoHotkey's
    error dialog, the process lived on behind it, and every later press was
    turned away by the single-instance guard — read_module_status said only
    "running". Now both status tools read the body's visible dialogs. Real
    processes in a sandbox (their own throwaway windows): one body hits an
    uncaught error with NO handler (AutoHotkey's own dialog: kind 'error',
    the message, the failing line), one waits on a MsgBox (kind 'message'),
    and a body with no dialog gets no 'dialog' field at all."""
    with _sandbox(reload=None, libs=None) as d:
        bodies = Path(d) / "hotkeys" / "bodies"
        bodies.mkdir(parents=True)
        scripts = {
            "DlgErrZz": ("x := 1\n"
                         "y := x.NoSuchMethodZz()\n"),
            "DlgMsgZz": 'MsgBox("Waiting for you zz", "Dialog Probe Zz")\n',
            "DlgNoneZz": 'DllCall("Sleep", "UInt", 30000)\n',
        }
        procs = {}
        try:
            for base, code in scripts.items():
                (Path(d) / "hotkeys" / f"{base}.ahk").write_text("; launcher\n", encoding="utf-8")
                f = bodies / f"{base}.body.ahk"
                f.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n" + code,
                             encoding="utf-8")
                procs[base] = subprocess.Popen([vk.AHK_EXE, str(f)])
            err = _poll(lambda: (lambda s: s if s.get("dialog") else None)(
                vk.read_module_status("Dlg Err Zz")), 15)
            assert err and err["running"], err
            dlg = err["dialog"]
            assert dlg["kind"] == "error" and dlg["pid"] == procs["DlgErrZz"].pid, dlg
            assert dlg["title"] == "DlgErrZz.body.ahk", dlg
            assert 'no method named "NoSuchMethodZz"' in dlg["text"], dlg
            assert "Show call stack" not in dlg["text"], dlg
            assert dlg["failing_line"].endswith("y := x.NoSuchMethodZz()"), dlg
            assert {"ExitApp", "Continue"} <= set(dlg["buttons"]), dlg
            assert err["note"].startswith("Alive, but sitting on an error dialog"), err["note"]
            assert "stop_module ends it" in err["note"], err["note"]

            msg = _poll(lambda: (lambda s: s if s.get("dialog") else None)(
                vk.read_module_status("Dlg Msg Zz")), 15)
            assert msg["dialog"]["kind"] == "message", msg
            assert msg["dialog"]["text"] == "Waiting for you zz", msg
            assert msg["dialog"]["title"] == "Dialog Probe Zz", msg
            assert msg["note"].startswith("Alive, but sitting on a dialog"), msg["note"]

            none = vk.read_module_status("Dlg None Zz")
            assert none["running"] and "dialog" not in none, none
            assert not none["note"].startswith("Alive, but"), none

            # list_running: the same, per entry, and named in the note.
            lr = vk.list_running()
            by = {e["base"]: e for e in lr["running"]}
            assert by["DlgErrZz"]["dialog"]["kind"] == "error", by
            assert by["DlgMsgZz"]["dialog"]["kind"] == "message", by
            assert "dialog" not in by["DlgNoneZz"], by
            assert "Dlg Err Zz" in lr["note"] and "sitting on a dialog" in lr["note"], lr
        finally:
            for p in procs.values():
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=10)
    # The classifier on its own: a warning dialog, a long text capped.
    w = vk._dialog_report("x.ahk", [], ["Warning: This local variable appears to never be "
                                        "assigned a value.\r\n\r\nShow call stack »"],
                          ["&ExitApp", "&Continue"])
    assert w["kind"] == "warning" and w["text"].startswith("Warning:"), w
    m = vk._dialog_report("t", ["a" * 5000], [], ["OK"])
    assert m["kind"] == "message" and len(m["text"]) <= vk._DIALOG_TEXT_CAP + 4, m
    assert vk._process_dialogs([]) == [] and vk._process_dialogs(None) == []


def test_reference_bodies_are_readable_and_load():
    """Every shipped reference must be readable through the MCP surface AND
    actually load. A reference body carries a BODY's ..\\..\\lib\\ include
    paths, so it only load-checks from a hotkeys\\bodies\\ folder — which is
    exactly where it gets copied, and the reason this test builds that layout
    instead of validating it in place. A worked example that doesn't parse
    would be worse than none."""
    cat = vk.read_reference()
    assert any(r["name"] == "web-scrape" for r in cat["references"]), cat
    tbl = next(r for r in cat["references"] if r["name"] == "web-table")
    assert tbl["kind"] == "example" and "paginated table" in tbl["description"], tbl
    try:
        vk.read_reference("no-such-reference-zz")
        assert False, "an unknown reference must raise"
    except vk.VoiceKitError as e:
        assert "Available" in str(e)

    libs = ("_Common.ahk", "UIA.ahk", "Clip.ahk", "Browser.ahk")   # Browser.ahk includes UIA + Clip
    for entry in cat["references"]:
        if entry["kind"] != "example":
            continue            # a generated library reference — the next test
        got = vk.read_reference(entry["name"])
        assert got["code"].startswith("#Requires AutoHotkey v2.0"), entry
        with tempfile.TemporaryDirectory() as d:
            bodies = Path(d) / "hotkeys" / "bodies"
            bodies.mkdir(parents=True)
            (Path(d) / "lib").mkdir()
            for lib in libs:
                (Path(d) / "lib" / lib).write_bytes((vk.REPO_ROOT / "lib" / lib).read_bytes())
            copy = bodies / "RefProbeZz.body.ahk"
            copy.write_text(got["code"], encoding="utf-8-sig", newline="")
            ok, err = vk.validate_ahk(str(copy))
            assert ok, f"reference '{entry['name']}' does not load as a body: {err}"


def test_library_references_are_generated_from_the_source():
    """read_reference('uia') / ('browser') are GENERATED from the library on
    each read, so they can't drift: every top-level function definition in
    the file (parsed independently here) appears with its parameter list
    exactly as written — &why out-params included — and the catalogue lists
    both. A function added to the library is in the reference with no edit."""
    cat = {r["name"]: r for r in vk.read_reference()["references"]}
    for name, lib in (("uia", "UIA.ahk"), ("browser", "Browser.ahk"), ("excel", "Excel.ahk"),
                      ("common", "_Common.ahk")):
        assert cat.get(name, {}).get("kind") == "library", cat
        got = vk.read_reference(name)
        assert got["kind"] == "library" and got["name"] == name, got
        src = (vk.REPO_ROOT / "lib" / lib).read_text(encoding="utf-8-sig")
        defs = []
        for line in src.splitlines():
            # A trailing '; comment' after the '{' is still a definition.
            m = re.match(r"^([A-Za-z_]\w*)\((.*)\)\s*(\{\s*(?:;.*)?$|=>)", line)
            if m:
                # A one-liner's params end at the FIRST ')' before '=>'.
                if m.group(3) == "=>":
                    m = re.match(r"^([A-Za-z_]\w*)\((.*?)\)\s*=>", line)
                defs.append(f"{m.group(1)}({m.group(2)})")
        # _private helpers are the file's own plumbing and are left out
        # (2026-12: UIA.ahk's reference had grown 28 of them); 'common' is
        # limited to the helpers meant for automations.
        only = vk._library_entry(name)[3]
        listed = [d for d in defs if not d.startswith("_")
                  and (only is None or d.split("(")[0] in only)]
        if only is not None:
            assert {d.split("(")[0] for d in listed} == set(only), \
                ("an allow-listed helper isn't defined", set(only) - {d.split("(")[0] for d in listed})
        assert len(listed) > 5 and got["functions"] == len(listed), \
            (name, got["functions"], len(listed))
        lines = got["code"].splitlines()
        for sig in listed:
            assert any(ln.startswith(sig) for ln in lines), f"{name}: missing signature {sig}"
        assert not any(re.match(r"^_\w*\(", ln) for ln in lines), f"{name}: a _private is listed"
        sigs = [ln for ln in lines if re.match(r"^[A-Za-z]\w*\(", ln)]
        assert len(sigs) == len(listed), f"{name}: lists a function outside its list"
        # The taken-names index parses definitions its own way; both must
        # see the same functions, or one of them is dropping some.
        idx, _ = vk._ahk_file_defs(vk.REPO_ROOT / "lib" / lib)
        taken = {v[0] for v in idx.values() if v[1] == "function"}
        assert taken == {s.split("(")[0] for s in defs}, (name, taken ^ {s.split("(")[0] for s in defs})
    common = vk.read_reference("common")
    assert "VkLongPath(" in common["code"] and "WatchdogDecide(" not in common["code"], common
    assert "== " not in common["code"] and "VoiceKit's own" in common["note"], common["note"]
    assert "Not pre-included" in vk.read_reference("excel")["note"]
    uia = vk.read_reference("UIA")["code"]                     # names are case-insensitive
    assert "UiaFindAll(hwnd, name, timeoutMs := 3000, maxItems := 0, &why?)" in uia
    assert "UiaFindAllCond(hwnd, cond, timeoutMs := 3000, maxItems := 0, &why?)" in uia
    assert "UIA_PROP_NAME() => 30005" in uia, "constants are listed with their values"
    # Each signature's doc is the comment directly above it, indented under it.
    i = uia.splitlines().index("UiaRect(el)")
    assert "{x, y, w, h}" in uia.splitlines()[i + 1], uia.splitlines()[i:i + 3]
    for rule in ("own process", "&why", "ComValue", "IsObject", "SUB-element"):
        assert rule in uia.split("\n== ")[0], f"preamble must state: {rule}"
    assert "; ====" not in uia and "WHY THIS EXISTS" not in uia, "the file header is left out"
    try:
        vk.read_reference("no-such-reference-zz")
        assert False
    except vk.VoiceKitError as e:
        assert "uia" in str(e) and "web-scrape" in str(e), e


def test_library_reference_parses_every_definition_style():
    """The generated reference must not silently drop a definition the house
    style allows (a review found three it missed — none in UIA.ahk today, so
    a fixture file pins them): a trailing '; comment' after the '{'
    (lib\\_Common.ahk, lib\\Json.ahk use it), a backtick-escaped quote in a
    default value, a parameter list wrapped over two lines, and a one-line
    body. A column-0 comment INSIDE a body is the function's own note — never
    a loose note, never the next function's doc. A top-level call is not a
    definition."""
    src = "\n".join([
        "; ---- Things ----",
        "; doc of A1",
        "A1(x) {",
        "    return x",
        "}",
        "",
        "; doc of B1",
        "B1(x) {   ; trailing comment",
        "; column-0 note inside B1's body",
        "    s := \"{ not a brace\"",
        "    return x",
        "}",
        "",
        "; doc of A2",
        "A2(q := \"`\"(\") {",
        "    return q",
        "}",
        "",
        "; doc of A3",
        "A3(a,",
        "    b := 1) {",
        "    return a",
        "}",
        "Call(1)",
        "; doc of C1",
        "C1() => 5",
        "; doc of D1",
        "D1(n) { return n + 1 }",
        "",
    ])
    tmp = Path(tempfile.mkdtemp(prefix="vk-libref-"))
    try:
        f = tmp / "Fixture.ahk"
        f.write_text(src, encoding="utf-8")
        text, count = vk._library_reference(str(f), "PRE")
        lines = text.splitlines()
        assert count == 6, (count, text)
        for sig, doc in (("A1(x)", "doc of A1"), ("B1(x)", "doc of B1"),
                         ('A2(q := "`"(")', "doc of A2"), ("A3(a, b := 1)", "doc of A3"),
                         ("D1(n)", "doc of D1")):
            assert sig in lines, (sig, text)
            assert lines[lines.index(sig) + 1].strip() == doc, (sig, text)
        assert "C1() => 5" in lines, text
        assert "column-0 note" not in text, "a comment inside a body leaked out: " + text
        assert not any(ln.startswith("Call(") for ln in lines), text
        assert not any(ln.strip().startswith("->") for ln in lines), \
            "no 'Returns' line, no '->' line: " + text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


GUIDE_TOPICS = ("workflow-steps", "testing", "batch", "modules", "privacy", "processes")

# What each guide must still say: the rules the tool descriptions and the
# session instructions point at (whitespace-insensitive).
GUIDE_MUSTS = {
    "workflow-steps": ("{{Name}}", "is an INPUT", "{{selected_file}}", "{{selected_files}}",
                       "arrive correctly quoted", "{{date:FORMAT}}", "{{clipboard}}",
                       "{{downloads}}", "{{file_name}}", "single-pass", "secret_inputs",
                       "word \"PIN\"", "NO suggestion (a suggestion is refused)","after \"Insurance\"#2",
                       "after \"Deductions\" > \"Insurance\"", "'##' is a literal '#'",
                       "Command exited with code N", "ExitApp(1)", "isolate=False",
                       "exit 3", "ms_max", "create=True", "' (2)'", "{{time}} / {{datetime}}",
                       "a capture command", "Prefer it over `xy`", "waits up to 10 s",
                       "default 120, at most 3600", "default 30", "default 60",
                       "every `if` needs its `endif`", "(YYYY-MM-DD)", "(HH:mm, 24-hour)",
                       "in the ACTIVE window", "More than 1 MB", "ANSI code page",
                       "that value follows the file through a rename or move",
                       "uses {{selected_file}} and not {{selected_files}}"),
    "testing": ("test=True", "dry_run=True", "uncaught_error", "dialogs", "VkResult(value)",
                "VkTestMode()", "VkDryRun()", "WinActivate", "PostMessage", "actions",
                "possibly_left_running", "fixture under %TEMP%", "never a client document",
                "a copy whose inputs are set steps", "dialog-mode #Warn", "load_errors",
                "isolate=False module", "KILLED", "quiet, not a sandbox", "args",
                "left_running lists programs", "answers its default button",
                "any of its waitfile steps watches Downloads, a folder written with a {{value}}",
                "popup on the user's screen", "VkFixtureDir(\"label\")", "VkDryRun(\"Summary rows",
                "{fn: 'VkDryRun', what: ...}", "VkStatus(\"Page 3 of 7\")", "alerts.txt",
                "VkFinish(text) is the last line", "leaves a record", "\"final\": true",
                "is left running and listed in left_running", "background=True returns job_id",
                # Review 2026-12-23 (F3): what the AHK helpers do now.
                "returns the box's DEFAULT button", "a finally around it never runs",
                "call it last, outside any try", "a root not named VoiceKit-fixtures returns \"\""),
    "batch": ("Invoices.xlsx", "skip_if_filled", "require", "cell_range", "col:A",
              "asks_on_screen", "loop_running", "pass_rows", "next_cell_range", "resume_with",
              "#N/A", "15-digit", "never written", "read_workflow_sheet", "(hidden)",
              "hidden_columns", "dry_run=True", "Windows-1252", "openpyxl",
              "REPEATS UNTIL THE USER STOPS IT", "Ctrl+Alt+Shift+X",
              "dry_run=True checks the rows the same way and launches nothing"),
    "modules": ("isolate=False module runs inside VoiceKit.ahk","Theme.ahk",
                "A hand-written macro includes what its source says", "ExplorerSelectedFiles()",
                "A_Args.Length ? A_Args : ExplorerSelectedFiles()", "VkResult(value)",
                "VkTestMode()", "include_module", "unset_globals", "BodyStatus",
                "BodyStopRequested", "ExitApp(1)", "expected_sha256", "voice_pairing",
                "restore=\"previous\"", "version='list'", "part='outline'",
                "WHOLE file's, so expected_sha256 works", "logs\\deleted\\, 30 days",
                "included_module gives counts", "edit_hotkey_module", "update_hotkey_module",
                "'^!+<key>::'", "VkPythonExe", "IsObject()", "&why", "web-scrape",
                "Never delete and recreate", "read_reference('web-table')",
                "read_reference('common')", "('excel')", "brief=True",
                "#Include \"%A_ScriptDir%\\..\\lib\\_Common.ahk\"", "from line 10",
                "name=value", "not intercepted", "without its BOM", "CRLF turned into LF",
                "VkLongPath(p)", "8.3 short path", "include_browser_ui=True",
                "show='lengths'", "masking covers only paths in it",
                "It hides content, not structure", "HeaderItem and ScrollBar",
                # 2026-12-23: drafts (C1), lint warnings (E12), macros in
                # include_module (E10), a caught error through Out (E14).
                "draft=True", "enable_module(name)", "version='draft'", "has_draft",
                "`warnings`", "kind: macro", "Out(e)",
                "exits with code 4, so a workflow's module step using it stops",
                "a finally around it never runs: call it last, outside any try",
                "then 'called from snippet line N'"),
    "privacy": ("%USERPROFILE%", "%TEMP%", "EnvGet(\"USERPROFILE\")", "<file#3a9f>.pdf",
                "exactly as shown", "INSIDE a quoted string", "Never write a token into "
                "saved code","check_path", "unknown_tokens", "deepest_existing",
                "reveal(token)", "unmask=[...]", "unmask_unused", "privacy-audit.log",
                "AllowBlanketUnmask=1", "MaskRoots", "strict", "<ssn#..>",
                "No tool can change these", "INCIDENTAL leakage", "never touched",
                "as an ARGUMENT of a tool that acts on it now", "stored as the REAL path",
                "C:\\Clients\\{{Client}}", "show='values' included",
                "it hides content, not structure"),
    "processes": ("run_process(exe, args)", "no shell", "background=True", "read_job",
                  "stop_job", "list_processes", "ProcessExist(\"python.exe\")",
                  "MaxWaitSeconds", "job object", "possibly_left_running", "100 KB",
                  "exe='cmd.exe'", "taskkill /T", "timeout_capped", "never put in a job",
                  "ensure_python_env", "ended only on a cancel",
                  "an argument with a line break is refused",
                  "doesn't go to sleep on its own", "100 run records"),
}


def test_guide_references_are_served():
    """read_reference serves the guides (mcp\\guides.py) as kind 'guide': each
    one is in the catalogue and reads back whole, each still states the rules
    the tool descriptions and the session instructions point at, every
    read_reference('<topic>') named in server.py, guides.py or the
    instructions is a real topic, and `find` narrows a library reference and
    a guide (and a find that matches nothing is a short answer, not an
    error)."""
    cat = vk.read_reference()
    by = {r["name"]: r for r in cat["references"]}
    assert "find=" in cat["note"], cat["note"]
    for r in cat["references"]:
        assert r["kind"] in ("guide", "example", "library", "session") and r["chars"] > 0, r
    assert "brief=True" in cat["note"], cat["note"]
    import guides
    assert set(guides.GUIDES) == set(GUIDE_TOPICS) == set(GUIDE_MUSTS), sorted(guides.GUIDES)
    for topic in GUIDE_TOPICS:
        assert by.get(topic, {}).get("kind") == "guide" and by[topic]["description"], by.get(topic)
        got = vk.read_reference(topic.upper())             # names are case-insensitive
        assert got["kind"] == "guide" and got["name"] == topic, got
        assert got["code"].strip() and got["chars"] == len(got["code"]) == by[topic]["chars"]
        assert "\n== " in got["code"], f"{topic}: no '== ' sections for find to narrow"
        flat = " ".join(got["code"].split())
        missing = [m for m in GUIDE_MUSTS[topic] if " ".join(m.split()) not in flat]
        assert not missing, f"guide '{topic}' no longer says: {missing}"
        # Each guide ends with a short pointer at what is relevant next.
        last = got["code"].rsplit("\n== ", 1)[1]
        assert last.startswith("See also ==") and len(last) < 400, f"{topic}: {last[:80]!r}"
    # Review 2026-12-23 (F3): the library references' rules say it too.
    com = " ".join(vk.read_reference("common")["code"].split())
    assert "answers the box's DEFAULT button" in com and "a finally around it never runs" \
        in com and "call it last, outside any try" in com, com[:600]
    xl = " ".join(vk.read_reference("excel")["code"].split())
    assert "reads as Excel's own text" in xl and "VkFinish skips finally blocks" in xl, xl[:900]
    # The privacy guide and the instructions agree: a token is passed back as
    # a tool's argument, never saved (a step's path field would store the
    # real name, which read_workflow returns in clear).
    priv = vk.read_reference("privacy")["code"]
    section = priv.split("== Passing paths back ==\n")[1].split("\n== ")[0]
    where = section.split("\n\n")[0]            # the paragraph listing where to pass one
    assert "ARGUMENT" in where and "run target" not in where and "capture" not in where, where
    assert "never in saved code or steps" in " ".join(vk.server_instructions().split())
    # A guide or privacy.py changed on disk makes the server report itself
    # stale, like a change to the writer or server.py: all four are imported
    # once and kept.
    assert {p.name for p in vk._CODE_FILES} == {"voicekit_writer.py", "server.py",
                                                "privacy.py", "guides.py"}, vk._CODE_FILES
    assert all(p.is_file() for p in vk._CODE_FILES), vk._CODE_FILES
    # The workflow guide's field table names every step type, condition and
    # position the writer accepts.
    steps = vk.read_reference("workflow-steps")["code"]
    table = steps.split("== Fields per step type ==")[1].split("\n== ")[0]
    for t in vk.STEP_TYPES:
        assert re.search(rf"(?m)^  (?:\w+ / )*{t}\b", table), f"step type '{t}' is not in the table"
    for c in vk.WAIT_CONDS + vk.MOVE_POSITIONS:
        assert c in steps, f"'{c}' is not in the workflow guide"
    # Every pointer at a topic names one that exists.
    names = set(vk._reference_names())
    mention = re.compile(r"read_reference\(\s*(?:name\s*=\s*)?['\"]([^'\"]+)['\"]")
    sources = {"server.py": (REAL_ROOT / "mcp" / "server.py").read_text(encoding="utf-8"),
               "guides.py": (REAL_ROOT / "mcp" / "guides.py").read_text(encoding="utf-8"),
               "the instructions": vk.server_instructions()}
    for where, text in sources.items():
        bad = sorted({m for m in mention.findall(text) if m.lower() not in names})
        assert not bad, f"{where} points at read_reference topics that don't exist: {bad}"
    assert all(f"read_reference('{t}')" in sources["guides.py"] + sources["the instructions"]
               or t in sources["the instructions"] for t in GUIDE_TOPICS)
    # The unknown-name error lists every name, guides included.
    try:
        vk.read_reference("no-such-reference-zz")
        assert False, "an unknown reference must raise"
    except vk.VoiceKitError as e:
        assert all(n in str(e) for n in names), e
    # find narrows a library reference: one function by its exact name (any
    # case), or every function that mentions a word.
    whole = vk.read_reference("uia")
    # Headings carry no date, and a find sits under its own.
    heads = re.findall(r"(?m)^== (.*) ==$", whole["code"])
    assert heads and not [h for h in heads if re.search(r"\(\d{4}-\d{2}-\d{2}\)", h)], heads
    ff = vk.read_reference("uia", find="UiaFindFirst")["code"]
    assert ff.startswith("== finding elements"), ff[:120]
    one = vk.read_reference("uia", find="uiaclickel")
    assert one["functions"] == 1 and one["of"] == whole["functions"], one.get("note")
    assert "UiaClickEl(el, " in one["code"] and one["chars"] < whole["chars"] / 5, one["chars"]
    # A find leaves out the fixed text (description, file,
    # the rules preamble) and points at one find that returns the rules alone.
    pre = whole["code"].split("\n== ")[0].rstrip()
    assert "Rules that hold" not in one["code"] and not ({"description", "file", "find"} & set(one))
    assert "find='rules that hold'" in one["note"], one["note"]
    rules = vk.read_reference("uia", find="rules that hold")
    assert rules["code"].strip() == pre.strip() and rules["functions"] == 0, rules
    assert "UiaClickCenter" in one.get("also", []), one.get("also")
    some = vk.read_reference("uia", find="Click")
    assert 1 < some["functions"] < whole["functions"], some["functions"]
    assert "UiaClickCenter(" in some["code"] and "UiaClickEl(" in some["code"]
    assert some["chars"] < whole["chars"] / 2, (some["chars"], whole["chars"])
    sigs = [ln for ln in some["code"].splitlines() if re.match(r"^[A-Za-z_]\w*\(", ln)]
    assert len(sigs) == some["functions"], (len(sigs), some["functions"])
    # ...and a guide, to the sections holding the text.
    g = vk.read_reference("testing", find="vkdryrun")
    gw = vk.read_reference("testing")
    assert 1 <= g["sections"] < g["of"] and "VkDryRun()" in g["code"], g.get("sections")
    assert g["chars"] < gw["chars"] and g["code"].startswith(gw["code"].split("\n== ")[0].rstrip())
    # A find that matches nothing is a short answer naming what is there.
    miss = vk.read_reference("uia", find="UiaClikEl")
    assert miss["functions"] == 0 and "code" not in miss and "UiaClickEl" in miss["note"], miss
    assert len(json.dumps(miss)) < 2000, len(json.dumps(miss))
    gmiss = vk.read_reference("batch", find="zz-nothing-here-zz")
    assert gmiss["sections"] == 0 and "Passwords" in gmiss["note"], gmiss
    assert len(gmiss["code"]) < 600, len(gmiss["code"])
    # An example is always whole; find is ignored with a note.
    ex = vk.read_reference("web-scrape", find="anything")
    assert ex["kind"] == "example" and ex["code"] == vk.read_reference("web-scrape")["code"]
    assert "ignored" in ex["note"], ex["note"]
    ex = vk.read_reference("web-table", brief=True)
    assert ex["code"] == vk.read_reference("web-table")["code"] and "brief is ignored" \
        in ex["note"], ex["note"]

    # brief (2026-12 feedback: uia is ~70 KB): a library is one line per
    # function - its signature and '->' sentence - under its headings; a
    # guide is its headings. With find, the match is still on the comments.
    b = vk.read_reference("uia", brief=True)
    assert b["brief"] is True and b["functions"] == whole["functions"], b.get("functions")
    assert b["chars"] < whole["chars"] / 3, (b["chars"], whole["chars"])
    blines = [ln for ln in b["code"].splitlines() if ln.strip()]
    assert all(ln.startswith("== ") or re.match(r"^[A-Za-z]\w*\(", ln) for ln in blines), \
        [ln for ln in blines if not (ln.startswith("== ") or re.match(r"^[A-Za-z]\w*\(", ln))][:5]
    assert len([ln for ln in blines if not ln.startswith("== ")]) == whole["functions"]
    assert any(ln.startswith("UiaRect(el)  -> ") and "{x, y, w, h}" in ln for ln in blines), \
        "the Returns sentence rides on the signature's line"
    assert "UIA_PROP_NAME() => 30005" in blines, "a constant keeps its value"
    bf = vk.read_reference("uia", find="uiaclickel", brief=True)
    assert bf["functions"] == 1 and bf["code"].count("\n") <= 3 and \
        bf["code"].splitlines()[-1].startswith("UiaClickEl(el, "), bf["code"]
    bfc = vk.read_reference("uia", find="Click", brief=True)
    assert bfc["functions"] == some["functions"] and bfc["chars"] < some["chars"] / 2, bfc["chars"]
    gb = vk.read_reference("testing", brief=True)
    assert gb["brief"] is True and gb["code"].splitlines() == re.findall(
        r"(?m)^== .*? ==$", gw["code"]), gb["code"]
    # Review 2026-12-23 (F7): brief with find gives each matching heading
    # plus its first line holding the text, and nothing matched is said in
    # the note with no code field at all (it was a bare '\n').
    gbf = vk.read_reference("testing", find="vkdryrun", brief=True)
    gl = gbf["code"].splitlines()
    assert gbf["sections"] == g["sections"] == len([ln for ln in gl if ln.startswith("== ")]), gl
    assert all(ln.startswith("== ") or (ln.startswith("  ") and "vkdryrun" in ln.casefold()
                                        and len(ln) <= 162) for ln in gl), gl
    assert sum(1 for ln in gl if ln.startswith("  ")) >= 1 and "drop brief" in gbf["note"], gbf
    for topic in GUIDE_TOPICS:
        nb = vk.read_reference(topic, find="zzqq-nothing", brief=True)
        assert nb["sections"] == 0 and "code" not in nb and "chars" not in nb and \
            nb["note"].startswith("Nothing matched") and "opening" not in nb["note"], nb

    # read_reference('instructions'): exactly what this server sends at
    # connect, for a client whose bridge drops them; find narrows it to the
    # paragraphs that mention a word.
    ins = vk.read_reference("Instructions")
    assert ins["kind"] == "session" and ins["code"] == vk.server_instructions(), ins
    assert ins["version"] == vk.VERSION and by["instructions"]["kind"] == "session", ins
    insf = vk.read_reference("instructions", find="unmask")
    assert insf["paragraphs"] == 1 < insf["of"] and "unmask" in insf["code"], insf
    insm = vk.read_reference("instructions", find="zz-nothing-zz")
    assert insm["paragraphs"] == 0 and "code" not in insm and "No paragraph" in insm["note"]
    assert "ignored" in vk.read_reference("instructions", brief=True)["note"]


def _public_lib_defs(lib: str) -> list:
    """(name, comment_lines) for every public function lib\\<lib> defines —
    not _private, not a UIA_*() constant — parsed independently of the
    generator: the ';' lines directly above the definition line."""
    lines = (vk.REPO_ROOT / "lib" / lib).read_text(encoding="utf-8-sig").splitlines()
    out = []
    for i, line in enumerate(lines):
        m = re.match(r"^([A-Za-z_]\w*)\(.*\)\s*(\{|=>)", line)
        if not m or m.group(1).startswith("_") or m.group(1).upper().startswith("UIA_"):
            continue
        k, block = i - 1, []
        while k >= 0 and lines[k].startswith(";"):
            block.insert(0, lines[k])
            k -= 1
        out.append((m.group(1), block))
    return out


def test_library_functions_state_what_they_return():
    """Feedback item 8 (2026-10-12): read_reference('uia') was to give
    signatures AND return types, but returns were prose some functions never
    stated (UiaFindById, UiaValue's empty case, UiaIsPassword's false case
    ...). Every public lib\\UIA.ahk / lib\\Browser.ahk function's comment
    block (directly above it) now carries a line starting 'Returns ', so a
    new function can't ship without one, and the generated reference shows
    that sentence as a '->' line right under the signature."""
    for name, lib in (("uia", "UIA.ahk"), ("browser", "Browser.ahk"), ("excel", "Excel.ahk"),
                      ("common", "_Common.ahk")):
        defs = _public_lib_defs(lib)
        only = vk._library_entry(name)[3]
        if only is not None:                  # 'common': the author helpers only
            defs = [(n, b) for n, b in defs if n in only]
            assert {n for n, _ in defs} == set(only), set(only) - {n for n, _ in defs}
        assert len(defs) > 5, (lib, defs)
        missing = [n for n, block in defs
                   if not any(re.match(r"^;\s*Returns\s", b) for b in block)]
        assert not missing, (f"lib\\{lib}: these public functions have no '; Returns ...' "
                             f"line in the comment directly above them: {missing}")
        lines = vk.read_reference(name)["code"].splitlines()
        for fn, _ in defs:
            i = next(j for j, ln in enumerate(lines) if ln.startswith(fn + "("))
            arrow = lines[i + 1]
            assert arrow.startswith("    -> ") and len(arrow.strip()) > 6, (fn, lines[i:i + 3])
            assert not arrow.strip()[3:].startswith("Returns"), (fn, arrow)
    uia = vk.read_reference("uia")["code"].splitlines()

    def arrow_of(fn):
        return uia[next(j for j, ln in enumerate(uia) if ln.startswith(fn + "(")) + 1]
    # The cases the feedback named: the empty / false answer and the &out.
    assert '""' in arrow_of("UiaFindById") and "why" in arrow_of("UiaFindById")
    assert '""' in arrow_of("UiaValue") and "Name" in arrow_of("UiaValue")
    assert "false" in arrow_of("UiaIsPassword")
    assert '""' in arrow_of("UiaTrueCondition") and '""' in arrow_of("UiaAndCondition")
    assert "array" in arrow_of("UiaFindAll") and "empty" in arrow_of("UiaFindAll")
    assert "has" in arrow_of("UiaValueOnly"), "a ByRef out is part of the return"
    # A multi-line 'Returns' sentence is joined onto the one '->' line.
    assert arrow_of("UiaFindCond").rstrip().endswith("how long it tried."), arrow_of("UiaFindCond")
    assert vk._returns_sentence("Intro.\nReturns a\nb.\nMore.") == "a b."
    assert vk._returns_sentence("Returns x.\nnext") == "x."
    assert vk._returns_sentence("no such line") == ""


def test_get_bridge_map_strips_padded_fields():
    """Hand-padded bridge-map lines (the file is the user's recreate list) must
    parse like the GUI, which Trim()s every field."""
    with _sandbox(reload=None) as d:
        (Path(d) / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+B | Mute Mic | hotkeys\\MuteMic.ahk | 2026-01-02\n",
            encoding="utf-8")
        bm = vk.get_bridge_map()
        assert bm["entries"][0]["combo"] == "Ctrl+Alt+Shift+B"
        assert bm["entries"][0]["phrase"] == "Mute Mic"
        assert "B" not in bm["free_keys"], "padded key must count as used"
        assert vk.resolve_bridge("Mute Mic")["key"] == "B"


def test_reads_name_files_as_they_are_spelled_on_disk():
    """clean_phrase title-cases
    a name ('Ask AI' -> 'AskAi'), and Windows finds the file whatever the
    case, so the reads used to report 'AskAi' / macros\\AskAi.ahk while the
    file and list_automations said AskAI. Every read now names the file as
    the folder spells it, the way the listing does."""
    with _sandbox() as d:
        (d / "macros" / "ZebraCSV.ahk").write_text(
            "#Requires AutoHotkey v2.0\n; hand-written\nTrayTip(1)\n", encoding="utf-8")
        (d / "hotkeys" / "SmithIO.ahk").write_text("; module\n", encoding="utf-8")
        (d / "workflows" / "JamesPDF.steps.txt").write_text("; p\nwait|100||\n", encoding="utf-8")
        (d / "prompts" / "ZebraFAQ.prompt.txt").write_text("Answer it.\n", encoding="utf-8")
        listed = {e["name"] for cat in vk.list_automations().values() if isinstance(cat, list)
                  for e in cat if isinstance(e, dict) and "name" in e}

        m = vk.read_macro_source("Zebra CSV")
        assert m["name"] == "Zebra CSV" and Path(m["file"]).name == "ZebraCSV.ahk", m
        assert "Zebra CSV" in listed, listed
        h = vk.read_hotkey_module("Smith IO")
        assert h["name"] == "Smith IO" and Path(h["file"]).name == "SmithIO.ahk", h
        w = vk.read_workflow("James PDF")
        assert w["name"] == "James PDF" and "base" not in w, w
        p = vk.read_ai_prompt("Zebra FAQ")
        assert p == {"name": "Zebra FAQ", "prompt": "Answer it."}, p


def test_macro_source_read_update_edit_and_kinds():
    """2026-08-05 feedback (the Split Pages debugging run), items 1 + 3: the
    MCP could not read a macro's .ahk source (a human pasted 250 lines into
    chat) nor write a fix back (the patch was hand-applied), and the listing
    showed a full interactive application as just another launch macro,
    distinguishable only by a MISSING 'opens' field. read_macro_source /
    update_macro / edit_macro close the loop; list_automations now carries an
    explicit kind and surfaces a raw script's header comment."""
    import hashlib
    with _sandbox(reload=lambda: False) as d:
        raw = Path(d) / "macros" / "RawProbeZz.ahk"
        raw.write_text(
            "#Requires AutoHotkey v2.0\n"
            "#SingleInstance Force\n"
            "; ============================================================\n"
            ";  Raw Probe Zz — a hand-written interactive tool.\n"
            ";  It cycles pages and asks questions, like Split Pages.\n"
            "; ============================================================\n"
            'TrayTip("one")\n', encoding="utf-8")
        opens = Path(d) / "macros" / "OpensProbeZz.ahk"
        opens.write_text(vk._opens_content("Opens Probe Zz", "https://example.com/x"),
                         encoding="utf-8")
        (Path(d) / "workflows" / "StubProbeZz.steps.txt").write_text(
            "; probe\nwait|100||\n", encoding="utf-8")
        stub = Path(d) / "macros" / "StubProbeZz.ahk"
        stub.write_text(vk.workflow_stub("Stub Probe Zz", "StubProbeZz"),
                        encoding="utf-8")
        (Path(d) / "macros" / "AskAI.ahk").write_text("; builtin stand-in\n",
                                                      encoding="utf-8")

        # The taxonomy tells the truth now: explicit kind, header surfaced.
        listing = vk.list_automations()
        raw_e = next(e for e in listing["launch_macros"] if _lbase(e) == "RawProbeZz")
        assert raw_e["kind"] == "raw_script", raw_e
        assert "hand-written interactive tool" in raw_e.get("description", ""), raw_e
        assert "====" not in raw_e.get("description", ""), "banner borders must be dropped"
        # Compact: no file path, no base equal to the name without spaces, no
        # voice_phrase that is just "open <name>" (the listing's note says so).
        assert not {"file", "base", "voice_phrase"} & set(raw_e), raw_e
        assert "open <name>" in listing["note"], listing["note"]
        opens_e = next(e for e in listing["launch_macros"] if _lbase(e) == "OpensProbeZz")
        assert opens_e["kind"] == "opens", opens_e
        assert opens_e["opens"] == "https://example.com/x", opens_e

        # Read: full source plus what the thing IS.
        got = vk.read_macro_source("Raw Probe Zz")
        assert got["kind"] == "raw_script" and 'TrayTip("one")' in got["source"], got
        # The header is in the source; no separate description, no fixed note.
        assert "description" not in got and "note" not in got, got
        got = vk.read_macro_source("Stub Probe Zz")
        assert got["kind"] == "workflow_stub", got
        assert "steps file is canonical" in got["note"], got

        # No backup before the first update.
        try:
            vk.read_macro_source("Raw Probe Zz", previous=True)
            assert False, "no backup may exist before the first update"
        except vk.VoiceKitError as e:
            assert "No saved version" in str(e) and "updated" in str(e), e

        # Update: banked, hashed, undoable; live source replaced. (Two
        # TrayTip lines so the ambiguous-splice guard below has a real
        # ambiguity to refuse.)
        prev = vk.read_macro_source("Raw Probe Zz")["source"]
        got = vk.update_macro("Raw Probe Zz",
                              '#Requires AutoHotkey v2.0\nTrayTip("two")\n'
                              'TrayTip("keep me")\n')
        assert "previous_source" not in got, "the old source must not be echoed"
        # The one content hash (_text_sha256: CRLF -> LF) — the same value
        # read_macro_source reported as source_sha256 for that text.
        assert got["previous_source_sha256"] == vk._text_sha256(prev), got
        assert set(got) == {"source_sha256", "previous_source_sha256"}, got
        assert 'TrayTip("two")' in vk.read_macro_source("Raw Probe Zz")["source"]
        back = vk.read_macro_source("Raw Probe Zz", previous=True)
        assert back["source"] == prev, "the backup must hold the exact overwritten text"

        # A breaking update is rolled back by the real load check.
        before_bytes = raw.read_bytes()
        try:
            vk.update_macro("Raw Probe Zz", 'TrayTip("unterminated\n')
            assert False, "a source that fails /validate must be refused"
        except vk.VoiceKitError as e:
            assert "left exactly as it was" in str(e), e
        assert raw.read_bytes() == before_bytes, "rollback must restore exact bytes"

        # Guards: builtins, generated stubs, nonexistent, empty.
        for bad_name, why in [("Ask AI", "part of VoiceKit"),
                              ("Stub Probe Zz", "GENERATED stub"),
                              ("Never Existed Zz", "No macro named")]:
            try:
                vk.update_macro(bad_name, "#Requires AutoHotkey v2.0\n")
                assert False, f"update of '{bad_name}' must be refused"
            except vk.VoiceKitError as e:
                assert why in str(e), (bad_name, str(e))
        try:
            vk.update_macro("Raw Probe Zz", "   ")
            assert False, "an empty source must be refused"
        except vk.VoiceKitError as e:
            assert "empty" in str(e), e

        # Splice: applied, validated, rolled back, undone by swapping.
        got = vk.edit_macro("Raw Probe Zz", 'TrayTip("two")', 'TrayTip("three")')
        after = vk.read_macro_source("Raw Probe Zz")["source"]
        assert got == {"source_sha256": vk._text_sha256(after)}, got
        assert 'TrayTip("three")' in after and 'TrayTip("keep me")' in after
        assert 'TrayTip("two")' not in after
        try:
            vk.edit_macro("Raw Probe Zz", 'TrayTip("three")', 'TrayTip("three"')
            assert False, "a splice that kills the parse must be refused"
        except vk.VoiceKitError as e:
            assert "nothing was written" in str(e), e
        assert vk.read_macro_source("Raw Probe Zz")["source"] == after
        for bad, why in [(('TrayTip("gone")', "x"), "doesn't appear"),
                         (("TrayTip", "x"), "times"),
                         (("", "x"), "empty"),
                         (('TrayTip("three")', 'TrayTip("three")'), "identical")]:
            try:
                vk.edit_macro("Raw Probe Zz", *bad)
                assert False, f"must refuse: {why}"
            except vk.VoiceKitError as e:
                assert why in str(e), (why, str(e))

        # Delete parity: the saved versions go with the macro (into the
        # delete's kept copy; lib\_Common.ahk DeleteMacroArtifacts deletes them).
        assert (got_backup := vk._versions_dir("macro-backups", "RawProbeZz")).is_dir()
        gone = vk.delete_automation("Raw Probe Zz", "launch_macro")
        assert not got_backup.exists(), \
            "delete must remove the update_macro backup with the macro"
        assert "logs\\macro-backups\\RawProbeZz" in gone["removed"], gone


def test_read_log_tails_and_filters():
    """2026-08-05 feedback item 2: Split Pages logged 'saved of pageCount'
    every run, and no tool could read it — the varying-failure-point
    signature of its race sat unread in created.log while the bug was
    reconstructed by interview. read_log: filter BEFORE tail (so a tool's
    last N runs survive unrelated traffic), clamped tail, and a missing file
    is an answer, not an error."""
    with _sandbox(reload=None) as d:
        logs = Path(d) / "logs"
        logs.mkdir(exist_ok=True)
        lines = [f"2026-08-05 10:{i:02d} | noise | line {i}" for i in range(60)]
        lines.insert(10, "2026-08-05 09:00 | split-pages | 3 of 12 | a.pdf")
        lines.insert(30, "2026-08-05 09:30 | split-pages | 7 of 12 | a.pdf")
        (logs / "created.log").write_text("\n".join(lines) + "\n", encoding="utf-8")

        got = vk.read_log()
        assert got["log"] == "activity" and len(got["lines"]) == 20, got
        assert got["total_lines"] == 62, got
        assert "note" in got, "a truncated read must say so"
        assert "file" not in got and "description" not in got, "no fixed text per call"

        got = vk.read_log("activity", tail=10, filter="SPLIT-PAGES")
        assert got["matched_lines"] == 2, got
        assert [l for l in got["lines"]] == [
            "2026-08-05 09:00 | split-pages | 3 of 12 | a.pdf",
            "2026-08-05 09:30 | split-pages | 7 of 12 | a.pdf"], got

        got = vk.read_log("errors")
        assert got["lines"] == [] and "doesn't exist yet" in got["note"], got

        got = vk.read_log("activity", tail=99999)
        assert len(got["lines"]) == 62, "tail clamps to 500, not below the file size"
        assert "capped at 500" in got["note"], got

        try:
            vk.read_log("no-such-log")
            assert False, "an unknown log name must raise"
        except vk.VoiceKitError as e:
            assert "created.log" in str(e), "the error must list what exists"
        for bad in (0, -5):
            _refused(lambda: vk.read_log("activity", tail=bad), "tail must be 1 or more")

        # Identical lines in a row (apart from the time) fold into one with a
        # count; total_lines still counts the file's real lines.
        rep = ([f"2026-09-0{i} 0{i}:00:00 | watchdog | master was gone" for i in range(1, 6)]
               + ["2026-09-06 01:00:00 | macro | Smith Invoice | boom"]
               + ["2026-09-07 01:00:00 | watchdog | master was gone"] * 2)
        (logs / "errors.log").write_text("\n".join(rep) + "\n", encoding="utf-8")
        got = vk.read_log("errors")
        assert got["total_lines"] == 8 and got["lines"] == [
            "2026-09-05 05:00:00 | watchdog | master was gone  (x5 since 2026-09-01 01:00:00)",
            "2026-09-06 01:00:00 | macro | Smith Invoice | boom",
            "2026-09-07 01:00:00 | watchdog | master was gone  (x2 since 2026-09-07 01:00:00)"], got
        got = vk.read_log("errors", tail=1, filter="watchdog")
        assert got["matched_lines"] == 7 and got["lines"] == [
            "2026-09-07 01:00:00 | watchdog | master was gone  (x7 since 2026-09-01 01:00:00)"], got


def test_near_miss_errors_name_what_the_name_is():
    """2026-08-05 feedback item 4: "Looked for SplitPages.steps.txt" told the
    mechanism but not that the index KNEW SplitPages existed as a raw script.
    Errors that know about near-miss entities save entire reasoning loops:
    every not-found path now says what the name IS and which tool reads it."""
    with _sandbox(reload=None) as d:
        (Path(d) / "macros" / "RawProbeZz.ahk").write_text(
            "#Requires AutoHotkey v2.0\n; a tool\nTrayTip(1)\n", encoding="utf-8")
        (Path(d) / "hotkeys" / "HkProbeZz.ahk").write_text("; module\n", encoding="utf-8")
        (Path(d) / "workflows" / "WfProbeZz.steps.txt").write_text(
            "; wf\nwait|100||\n", encoding="utf-8")

        # The SplitPages case verbatim: a workflow tool pointed at a script.
        try:
            vk.read_workflow("Raw Probe Zz")
            assert False
        except vk.VoiceKitError as e:
            assert "hand-written script" in str(e) and "read_macro_source" in str(e), e
        for fn in (vk.read_workflow_sheet,
                   lambda n: vk.run_workflow_batch(n, [{"x": "1"}])):
            try:
                fn("Raw Probe Zz")
                assert False
            except vk.VoiceKitError as e:
                assert "read_macro_source" in str(e), e

        # A macro tool pointed at a hotkey module, and the reverse.
        try:
            vk.read_macro_source("Hk Probe Zz")
            assert False
        except vk.VoiceKitError as e:
            assert "hotkey module" in str(e) and "read_hotkey_module" in str(e), e
        try:
            vk.read_hotkey_module("Raw Probe Zz")
            assert False
        except vk.VoiceKitError as e:
            assert "read_macro_source" in str(e), e

        # run_automation on a module: the trigger tool is press_hotkey.
        try:
            vk.run_automation("Hk Probe Zz")
            assert False
        except vk.VoiceKitError as e:
            assert "press_hotkey" in str(e), e

        # A workflow reachable only by its steps file still gets named.
        try:
            vk.read_macro_source("Wf Probe Zz")
            assert False
        except vk.VoiceKitError as e:
            assert "read_workflow" in str(e), e

        # A name that matches nothing keeps the plain error.
        try:
            vk.read_workflow("Truly Nothing Zz")
            assert False
        except vk.VoiceKitError as e:
            assert "does exist" not in str(e), e


def test_not_found_errors_suggest_close_names_of_that_kind():
    """'Wrte Email' while 'Write
    Email' exists used to cost a whole list_automations call. A not-found
    error now names up to three close names of the kind the tool looks for,
    quotes the name as the caller gave it, and never acts on the guess."""
    with _sandbox() as d:
        (d / "workflows" / "WriteEmail.steps.txt").write_text("wait|100||\n", encoding="utf-8")
        (d / "macros" / "QuickCheck.ahk").write_text(
            "#Requires AutoHotkey v2.0\nMsgBox(1)\n", encoding="utf-8")
        (d / "hotkeys" / "ToggleTimer.ahk").write_text("; module\n", encoding="utf-8")
        msg = _raises(lambda: vk.read_workflow("Wrte Email"), "Did you mean 'Write Email'?",
                      "'Wrte Email'", exc=vk.VoiceKitError)
        assert "Quick" not in msg, msg              # only names of that kind
        _raises(lambda: vk.read_workflow_sheet("Wrte Email"), "'Write Email'",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.read_macro_source("Qick Check"), "Did you mean 'Quick Check'?",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.update_macro("Qick Check", "MsgBox(2)\n"), "'Quick Check'",
                exc=vk.VoiceKitError)
        _raises(lambda: vk.read_hotkey_module("Toggle Tmer"), "'Toggle Timer'",
                exc=vk.VoiceKitError)
        # run_automation looks across kinds — and runs nothing on a guess.
        _raises(lambda: vk.run_automation("Qick Check"), "No automation named 'Qick Check'",
                "'Quick Check'", exc=vk.VoiceKitError)
        # Far from everything: no suggestion at all.
        msg = _raises(lambda: vk.read_workflow("Zebra Holdings Report"), "No workflow named",
                      exc=vk.VoiceKitError)
        assert "Did you mean" not in msg, msg
        # A same-named entity of another kind keeps the cross-kind hint.
        _raises(lambda: vk.read_workflow("Quick Check"), "does exist", "read_macro_source",
                exc=vk.VoiceKitError)


def test_open_prefixed_names_resolve_and_creates_drop_the_prefix():
    """list_automations shows voice
    phrases ('open Email'), and every read/run/edit/delete tool failed on
    them. One resolver (_lookup_name) tries the name as given first — so a
    real 'Open Pad' still wins — then, for a tool that only reads or runs,
    without 'open ' (and, for a workflow, 'open loop X'). A tool that
    changes something never drops it: it refuses, naming what to pass. A
    create given lowercase 'open X' makes X (when nothing is named X) and
    says so; a capital 'Open Pad' is kept as written."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d, _patched(make_shortcut=lambda *a, **k: None):
        made = vk.create_launch_macro("open Calc Probe Zz", opens="calc.exe")
        assert "Saved as 'Calc Probe Zz'" in made["name_note"], made
        assert "'open ' is what you say" in made["name_note"], made
        assert (d / "macros" / "CalcProbeZz.ahk").exists()
        assert not (d / "macros" / "OpenCalcProbeZz.ahk").exists()
        kept = vk.create_launch_macro("Open Pad Probe Zz", opens="notepad.exe")
        assert "name_note" not in kept, kept
        assert (d / "macros" / "OpenPadProbeZz.ahk").exists()

        # Reads: the phrase form, and the as-given name first.
        assert vk.read_macro_source("open Calc Probe Zz")["source"].strip()
        assert "OpenPadProbeZz" in vk.read_macro_source("Open Pad Probe Zz")["file"]
        assert "OpenPadProbeZz" in vk.read_macro_source("open Pad Probe Zz")["file"], \
            "an automation literally named that way resolves before the stripped name"
        assert vk._run_lookup_name("open Calc Probe Zz") == "Calc Probe Zz"
        assert vk._run_lookup_name("Open Pad Probe Zz") == "Open Pad Probe Zz"
        assert vk._run_lookup_name("open Pad Probe Zz") == "open Pad Probe Zz"
        _raises(lambda: vk.read_macro_source("open Nothing Zzq"), "'open Nothing Zzq'",
                exc=vk.VoiceKitError)

        # Workflows: 'open X' and 'open loop X'; a create with the loop phrase
        # is refused in plain words; a name the file naming changes is noted.
        (d / "workflows" / "SendInvoiceZz.steps.txt").write_text("wait|100||\n",
                                                                  encoding="utf-8")
        for nm in ("open Send Invoice Zz", "open loop Send Invoice Zz", "loop Send Invoice Zz"):
            assert vk.read_workflow(nm)["steps"][0]["type"] == "wait", nm
        _raises(lambda: vk.create_workflow("open loop Billing Zz", [("wait", "100", "", "")]),
                "name the workflow 'Billing Zz'", exc=vk.VoiceKitError)
        assert not (d / "workflows" / "LoopBillingZz.steps.txt").exists()
        wf = vk.create_workflow("Notepad Hello 2", [("wait", "100", "", "")])
        assert "Saved as 'Notepad Hello2', not 'Notepad Hello 2'" in wf["name_note"], wf
        assert 'Say "open Notepad Hello2"' in wf["name_note"], wf
        plain = vk.create_workflow("Zebra Holdings Zz", [("wait", "100", "", "")])
        assert "name_note" not in plain, plain

        # A hotkey module by its phrase form; a bare key after 'open ' is
        # never pressed.
        (d / "hotkeys" / "ToggleTimer.ahk").write_text("; module\n", encoding="utf-8")
        assert vk.read_hotkey_module("open Toggle Timer")["body"].strip() == "; module"
        (d / "bridge-map.txt").write_text(_MODULE_MAP, encoding="utf-8")
        _raises(lambda: vk.press_hotkey("open A"), "No hotkey module matches 'open A'",
                exc=vk.VoiceKitError)

        # Delete: the phrase form is refused with the name to pass; that
        # name removes the one it names, nothing else.
        _raises(lambda: vk.delete_automation("open Calc Probe Zz", "launch_macro"),
                "Nothing named 'open Calc Probe Zz' to delete",
                "'Calc Probe Zz' exists (a launch macro)", "Call again with 'Calc Probe Zz'",
                exc=vk.VoiceKitError)
        assert (d / "macros" / "CalcProbeZz.ahk").exists()
        gone = vk.delete_automation("Calc Probe Zz", "launch_macro")
        assert not (d / "macros" / "CalcProbeZz.ahk").exists(), gone
        assert (d / "macros" / "OpenPadProbeZz.ahk").exists()


def test_delete_without_a_type_takes_the_one_kind_that_matches():
    """delete_automation's type may be
    left out when the name matches exactly one kind. Several matches are
    refused with the kinds listed and nothing deleted; no match names close
    names; what is protected stays protected."""
    with _sandbox() as d:
        (d / "workflows" / "GreetProbeZz.steps.txt").write_text("wait|100||\n",
                                                                 encoding="utf-8")
        (d / "macros" / "DualZz.ahk").write_text("#Requires AutoHotkey v2.0\nMsgBox(1)\n",
                                                 encoding="utf-8")
        (d / "hotkeys" / "Snippets.ahk").write_text(
            "#Requires AutoHotkey v2.0\n:*:DualZz::hello\n", encoding="utf-8")
        msg = _raises(lambda: vk.delete_automation("Dual Zz"), "more than one automation",
                      "launch_macro", "snippet", "Nothing was deleted", exc=vk.VoiceKitError)
        assert (d / "macros" / "DualZz.ahk").exists(), msg
        assert "DualZz::hello" in (d / "hotkeys" / "Snippets.ahk").read_text(encoding="utf-8")
        _raises(lambda: vk.delete_automation("Greet Prob Zz", ""), "Nothing named",
                "Did you mean 'Greet Probe Zz'?", exc=vk.VoiceKitError)
        assert (d / "workflows" / "GreetProbeZz.steps.txt").exists()
        _raises(lambda: vk.delete_automation("open Greet Probe Zz", None),
                "'Greet Probe Zz' exists (a workflow)", "Call again with 'Greet Probe Zz'",
                exc=vk.VoiceKitError)
        assert (d / "workflows" / "GreetProbeZz.steps.txt").exists()
        r = vk.delete_automation("Greet Probe Zz", None)
        assert r["type"] == "workflow", r
        assert not (d / "workflows" / "GreetProbeZz.steps.txt").exists(), r
        # A tool still can't be deleted, typed or not.
        (d / "macros" / "AskAI.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        _raises(lambda: vk.delete_automation("Ask AI"), "part of VoiceKit itself",
                exc=vk.VoiceKitError)
        assert (d / "macros" / "AskAI.ahk").exists()


_ZQ_TYPE = {"launch_macro": "launch_macro", "workflow": "workflow", "ai_action": "ai_action",
            "hotkey_module": "hotkey_module", "hotkey_gone": "hotkey_module"}


def _zq_make(d: Path, kind: str, label: str, key: str) -> None:
    """One automation of `kind` named `label` in a _sandbox. 'hotkey_gone'
    is a module whose file is gone while its _index.ahk and bridge-map.txt
    lines remain."""
    base = label.replace(" ", "")
    if kind == "launch_macro":
        vk.create_launch_macro(label, opens="notepad.exe")
    elif kind == "workflow":
        vk.create_workflow(label, [("wait", "100", "", "")])
    elif kind == "ai_action":
        vk.create_ai_action(label, "Fix the grammar.")
    else:
        if kind == "hotkey_module":
            (d / "hotkeys" / f"{base}.ahk").write_text(f"; module {base}\n", encoding="utf-8")
        with open(d / "hotkeys" / "_index.ahk", "a", encoding="utf-8") as f:
            f.write(f'#Include "%A_ScriptDir%\\hotkeys\\{base}.ahk"\n')
        with open(d / "bridge-map.txt", "a", encoding="utf-8") as f:
            f.write(f"Ctrl+Alt+Shift+{key}|{label}|hotkeys\\{base}.ahk|2026-10-12\n")


def _zq_snapshot(d: Path) -> dict:
    """Every file of the automations a delete or overwrite can touch:
    macros, workflows, prompts, hotkeys (the index included), the bridge
    map and the Start Menu folder. logs\\ (backups, created.log) is not."""
    snap = {}
    for p in d.rglob("*"):
        rel = p.relative_to(d).as_posix()
        if p.is_file() and rel.split("/")[0] in ("macros", "workflows", "prompts", "hotkeys",
                                                 "startmenu", "bridge-map.txt"):
            snap[rel] = p.read_bytes()
    return snap


def _zq_restore(d: Path, snap: dict) -> None:
    now = _zq_snapshot(d)
    for rel in now:
        if rel not in snap:
            (d / rel).unlink()
    for rel, data in snap.items():
        if now.get(rel) != data:
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_bytes(data)


def _zq_changes_only(before: dict, after: dict, owner: str) -> list:
    """What changed that is NOT automation `owner`'s own: files whose stem
    isn't the owner's, and registry lines that don't name hotkeys\\<owner>.ahk."""
    bad = []
    rel_line = f"hotkeys\\{owner}.ahk".lower()
    for rel in set(before) | set(after):
        if before.get(rel) == after.get(rel):
            continue
        name = rel.split("/")[-1]
        if name in ("_index.ahk", "bridge-map.txt"):
            lines = lambda b: set((b or b"").decode("utf-8-sig", "replace").splitlines())
            bad += [f"{rel}: {ln}" for ln in lines(before.get(rel)) ^ lines(after.get(rel))
                    if ln.strip() and rel_line not in ln.lower()]
            continue
        if rel.startswith("startmenu/"):
            stem = re.sub(r"(?i)^loop ", "", name[:-len(".lnk")]).replace(" ", "")
        else:
            stem = name.split(".")[0]
        if stem.lower() != owner.lower():
            bad.append(rel)
    return bad


def _zq_tools():
    """Patches for the name-lookup tests: shortcuts are plain files (so the
    Start Menu entries are in the snapshot), load checks pass (the tests are
    about WHICH file changes), and no process scan runs."""
    return _patched(make_shortcut=lambda link, *a, **k: Path(link).write_text("lnk"),
                    validate_ahk=lambda *a, **k: (True, ""),
                    _body_processes=lambda: [])


def test_open_fallback_never_lands_on_another_automation():
    """2026-11-27: a tool that changes something resolves only the name as
    given, and a tool that reads or runs drops 'open ' only when the name as
    given is NOTHING AT ALL. Each case below is a name where dropping 'open '
    would land on a different automation; what the tools answered before the
    fallback existed (b35af41) is noted with it. Nothing may change in the
    refused cases; the typeless delete and the gone module remove only
    OpenZq's own files and lines."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")

    def case(setup, call, *needles):
        with _sandbox(libs=wf_libs) as d, _zq_tools():
            shutil.copytree(REAL_ROOT / "templates", d / "templates")
            setup(d)
            before = _zq_snapshot(d)
            msg = _raises(call, *needles, exc=vk.VoiceKitError)
            assert _zq_snapshot(d) == before, (msg, "something changed")
            return msg

    # b35af41: "'OpenZq' isn't a workflow — delete it with type='launch_macro'."
    # Workflow Zq and its stub must survive.
    case(lambda d: (_zq_make(d, "launch_macro", "Open Zq", "K"),
                    _zq_make(d, "workflow", "Zq", "L")),
         lambda: vk.delete_automation("Open Zq", "workflow"),
         "'OpenZq' isn't a workflow", "type='launch_macro'")
    # b35af41: "'OpenZq' is a workflow, not a launch macro — delete it with
    # type='workflow'." Launch macro Zq must survive.
    case(lambda d: (_zq_make(d, "workflow", "Open Zq", "K"),
                    _zq_make(d, "launch_macro", "Zq", "L")),
         lambda: vk.delete_automation("Open Zq", "launch_macro"),
         "'OpenZq' is a workflow, not a launch macro", "type='workflow'")
    # A typeless delete of 'open Zq' takes the one automation by that name
    # (workflow OpenZq, as b35af41 did); launch macro Zq is never a candidate.
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "workflow", "Open Zq", "K")
        _zq_make(d, "launch_macro", "Zq", "L")
        before = _zq_snapshot(d)
        r = vk.delete_automation("open Zq", None)
        assert r["type"] == "workflow", r
        assert not _zq_changes_only(before, _zq_snapshot(d), "OpenZq"), r
        assert not (d / "workflows" / "OpenZq.steps.txt").exists(), r
        assert (d / "macros" / "Zq.ahk").exists() and (d / "startmenu" / "Zq.lnk").exists()
    # b35af41: "No macro named 'OpenZq' to update ... 'OpenZq' does exist,
    # as a hotkey module". Macro Zq must not be overwritten.
    case(lambda d: ((d / "hotkeys" / "OpenZq.ahk").write_text("; module\n", encoding="utf-8"),
                    _zq_make(d, "launch_macro", "Zq", "L")),
         lambda: vk.update_macro("Open Zq", "#Requires AutoHotkey v2.0\nMsgBox(1)\n"),
         "No macro named 'Open Zq'", "does exist, as a hotkey module")
    # b35af41: "No hotkey module 'Open Zq'" (_require_name only). Module Zq
    # must not be rewritten.
    case(lambda d: (_zq_make(d, "launch_macro", "Open Zq", "K"),
                    _zq_make(d, "hotkey_module", "Zq", "L")),
         lambda: vk.update_hotkey_module("Open Zq", "; replaced\n"),
         "No hotkey module 'Open Zq'", "launch macro")
    # b35af41 deleted the plain launch macro OpenZq as an 'AI action'. Now
    # refused, naming the kind.
    case(lambda d: _zq_make(d, "launch_macro", "Open Zq", "K"),
         lambda: vk.delete_automation("Open Zq", "ai_action"),
         "'OpenZq' is a launch macro, not an AI action", "type='launch_macro'")

    # A module whose file is gone: only its own registry lines go; module Zq
    # and its key line L (a Voice Access pairing code can't recreate) stay.
    with _sandbox() as d:
        _zq_make(d, "hotkey_gone", "Open Zq", "K")
        _zq_make(d, "hotkey_module", "Zq", "L")
        r = vk.delete_automation("Open Zq", "hotkey_module")
        assert (d / "hotkeys" / "Zq.ahk").exists(), r
        bmap = (d / "bridge-map.txt").read_text(encoding="utf-8-sig")
        assert bmap.strip() == "Ctrl+Alt+Shift+L|Zq|hotkeys\\Zq.ahk|2026-10-12", bmap
        idx = (d / "hotkeys" / "_index.ahk").read_text(encoding="utf-8-sig")
        assert "OpenZq" not in idx and "hotkeys\\Zq.ahk" in idx, idx
        assert any("registry line" in x for x in r["removed"]), r

    # The other resolvers ask the same question (_exists_as_anything): a
    # press, a run, a workflow read / sheet / batch never fall past 'Open Zq'
    # when it is another kind — and do fall back when it is nothing.
    class _WouldPress(Exception):
        pass

    def would_press():
        raise _WouldPress()

    with _sandbox(libs=wf_libs) as d, _zq_tools(), \
            _patched(_await_master_after_restart=would_press):
        _zq_make(d, "launch_macro", "Open Zq", "K")
        _zq_make(d, "hotkey_module", "Zq", "L")
        _zq_make(d, "workflow", "Zq", "M")
        _raises(lambda: vk.press_hotkey("Open Zq"), "No hotkey module matches 'Open Zq'",
                "launch macro", exc=vk.VoiceKitError)
        _raises(lambda: vk.press_hotkey("open Zq"), "launch macro", exc=vk.VoiceKitError)
    with _sandbox(libs=wf_libs) as d, _zq_tools(), \
            _patched(_await_master_after_restart=would_press):
        _zq_make(d, "hotkey_module", "Zq", "L")
        _raises(lambda: vk.press_hotkey("open Zq"), exc=_WouldPress)    # nothing else: Zq
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        _zq_make(d, "hotkey_gone", "Open Zq", "K")
        _zq_make(d, "launch_macro", "Zq", "L")
        _zq_make(d, "workflow", "Zq Flow", "M")
        assert vk._run_lookup_name("Open Zq") == "Open Zq"
        assert vk._run_lookup_name("open Zq") == "open Zq"
        _raises(lambda: vk.read_macro_source("open Zq"), "No macro named 'open Zq'",
                "file is gone", exc=vk.VoiceKitError)
        (d / "macros" / "OpenZqFlow.ahk").write_text("#Requires AutoHotkey v2.0\n",
                                                    encoding="utf-8")
        assert vk._workflow_base("open Zq Flow") == "OpenZqFlow"
        assert vk._workflow_base("open loop Zq Flow") == "ZqFlow"
        _raises(lambda: vk.read_workflow_sheet("open Zq Flow"), "No workflow named 'open Zq Flow'",
                "hand-written script", exc=vk.VoiceKitError)
        _raises(lambda: vk.run_workflow_batch("open Zq Flow", rows=[{}]),
                "No workflow named 'open Zq Flow'", exc=vk.VoiceKitError)


def test_name_lookup_matrix_changes_only_the_named_automation():
    """2026-11-27: for every two kinds K1, K2 (a module also with its file
    gone but its registry lines left), 'Open Zq' as K1 and 'Zq' as K2, every
    destructive or overwriting tool called with 'Open Zq', 'open Zq' and
    'Zq' changes nothing but the automation whose own name was given — run
    once, then again straight after (a retry), and again after 'Open Zq' was
    deleted (a stale name): 'Open Zq' / 'open Zq' never reach Zq. Names
    holding characters name cleaning removes ('Zq!', 'Open-Zq'), which no
    file is spelled as, change nothing at all through the changing tools:
    their cleaned twins are other automations. Compared over every file of
    the sandbox, line by line for the index and the bridge map."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    kinds = list(_ZQ_TYPE)
    failures = []
    punct = ("Zq!", "Open-Zq")
    owners = {"open zq": "OpenZq", "zq": "Zq", "zq!": "Zq!", "open-zq": "Open-Zq"}
    for k1 in kinds:
        for k2 in kinds:
            with _sandbox(libs=wf_libs) as d, _zq_tools():
                shutil.copytree(REAL_ROOT / "templates", d / "templates")
                _zq_make(d, k1, "Open Zq", "K")
                _zq_make(d, k2, "Zq", "L")
                start = _zq_snapshot(d)
                vk.delete_automation("Open Zq", _ZQ_TYPE[k1])
                assert not _zq_changes_only(start, _zq_snapshot(d), "OpenZq"), (k1, k2)
                gone = _zq_snapshot(d)              # 'Open Zq' deleted, Zq left
                _zq_restore(d, start)
                for nm, state in (("Open Zq", start), ("open Zq", start), ("Zq", start),
                                  ("Open Zq", gone), ("open Zq", gone), ("Zq!", start),
                                  ("Open-Zq", start), ("Open-Zq", gone)):
                    owner = owners[nm.lower()]

                    def src(read, fallback):
                        try:
                            return read(nm) + "\n; edited\n"
                        except vk.VoiceKitError:
                            return fallback

                    calls = [
                        (f"delete type={_ZQ_TYPE[k1]}", lambda: vk.delete_automation(nm, _ZQ_TYPE[k1])),
                        (f"delete type={_ZQ_TYPE[k2]}", lambda: vk.delete_automation(nm, _ZQ_TYPE[k2])),
                        ("delete typeless", lambda: vk.delete_automation(nm)),
                        ("update_macro", lambda: vk.update_macro(nm, src(
                            lambda n: vk.read_macro_source(n)["source"],
                            "#Requires AutoHotkey v2.0\nMsgBox(2)\n"))),
                        ("edit_macro", lambda: vk.edit_macro(
                            nm, "#Requires AutoHotkey v2.0", "#Requires AutoHotkey v2.0 ")),
                        ("update_hotkey_module", lambda: vk.update_hotkey_module(nm, src(
                            lambda n: vk.read_hotkey_module(n)["body"], "; replaced\n"))),
                        ("edit_hotkey_module", lambda: vk.edit_hotkey_module(
                            nm, "; module", "; mod")),
                        ("update_ai_prompt", lambda: vk.update_ai_prompt(nm, "Fix the spelling.")),
                        ("stop_module", lambda: vk.stop_module(nm, 0)),
                        ("create_workflow", lambda: vk.create_workflow(
                            nm, [("wait", "200", "", "")])),
                        ("create_launch_macro", lambda: vk.create_launch_macro(
                            nm, opens="notepad.exe")),
                        ("create_ai_action", lambda: vk.create_ai_action(nm, "Fix it.")),
                        ("create_hotkey_module", lambda: vk.create_hotkey_module(
                            nm, ahk_body="MsgBox(5)")),
                    ]
                    for label, call in calls:
                        if nm in punct and label.startswith("create_"):
                            continue    # a create saves the cleaned name: its own test
                        _zq_restore(d, state)
                        for attempt in ("", " (again)"):
                            before = _zq_snapshot(d)
                            try:
                                call()
                                outcome = "ok"
                            except vk.VoiceKitError as e:
                                outcome = f"refused: {str(e)[:90]}"
                            bad = _zq_changes_only(before, _zq_snapshot(d), owner)
                            if bad:
                                failures.append(
                                    f"{k1}/{k2}{'' if state is start else ' Open Zq gone'} "
                                    f"{label}({nm!r}){attempt} [{outcome}] changed {bad}")
                _zq_restore(d, start)
    assert not failures, "\n".join(failures[:40])


def test_open_phrase_still_finds_the_one_automation_it_names():
    """The friendly case the fallback is for: only 'Zq' exists, and the
    phrase list_automations shows ('open Zq') reads it and resolves for a
    run — of every kind, the reply naming Zq. A tool that changes something
    refuses the phrase form, naming 'Zq' and its kind, and changes nothing;
    'Zq' itself then works."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")

    def refused(call, kind):
        before = _zq_snapshot(d)
        _raises(call, "Nothing named 'open Zq' to", f"'Zq' exists ({kind})",
                "'open ' is only what you say before its name", exc=vk.VoiceKitError)
        assert _zq_snapshot(d) == before, kind

    with _sandbox(libs=wf_libs) as d, _zq_tools():
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "launch_macro", "Zq", "L")
        r = vk.read_macro_source("open Zq")
        assert r["file"].endswith("Zq.ahk") and r["name"] == "Zq", r
        assert vk._run_lookup_name("open Zq") == "Zq"
        refused(lambda: vk.edit_macro("open Zq", "#Requires AutoHotkey v2.0",
                                      "#Requires AutoHotkey v2.0 "), "a launch macro")
        refused(lambda: vk.update_macro("open Zq", "#Requires AutoHotkey v2.0\n"),
                "a launch macro")
        refused(lambda: vk.delete_automation("open Zq"), "a launch macro")
        vk.edit_macro("Zq", "#Requires AutoHotkey v2.0", "#Requires AutoHotkey v2.0 ")
        assert vk.delete_automation("Zq")["type"] == "launch_macro"
        assert not (d / "macros" / "Zq.ahk").exists()

        _zq_make(d, "workflow", "Zq", "L")
        assert vk.read_workflow("open Zq")["name"] == "Zq"
        assert vk.read_workflow("open loop Zq")["steps"][0]["type"] == "wait"
        assert vk._run_lookup_name("open Zq") == "Zq"
        refused(lambda: vk.delete_automation("open Zq", "workflow"), "a workflow")
        assert vk.delete_automation("Zq", "workflow")["type"] == "workflow"
        assert not (d / "workflows" / "Zq.steps.txt").exists()

        _zq_make(d, "ai_action", "Zq", "L")
        assert vk.read_ai_prompt("open Zq") == {"name": "Zq", "prompt": "Fix the grammar."}
        refused(lambda: vk.update_ai_prompt("open Zq", "Fix the spelling."), "an AI action")
        vk.update_ai_prompt("Zq", "Fix the spelling.")
        assert vk.delete_automation("Zq")["type"] == "ai_action"
        assert not (d / "prompts" / "Zq.prompt.txt").exists()

        _zq_make(d, "hotkey_module", "Zq", "L")
        r = vk.read_hotkey_module("open Zq")
        assert r["body"].strip() == "; module Zq" and r["name"] == "Zq", r
        refused(lambda: vk.edit_hotkey_module("open Zq", "; module", "; mod"), "a hotkey module")
        refused(lambda: vk.stop_module("open Zq", 0), "a hotkey module")
        refused(lambda: vk.delete_automation("open Zq", "hotkey_module"), "a hotkey module")
        vk.edit_hotkey_module("Zq", "; module", "; mod")
        assert vk.delete_automation("Zq", "hotkey_module")["type"] == "hotkey_module"
        assert not (d / "hotkeys" / "Zq.ahk").exists()

        _zq_make(d, "hotkey_gone", "Zq", "L")
        refused(lambda: vk.delete_automation("open Zq"), "a hotkey module")
        assert vk.delete_automation("Zq")["type"] == "hotkey_module"
        assert "Zq" not in (d / "bridge-map.txt").read_text(encoding="utf-8-sig")


def test_a_retried_or_stale_open_name_never_reaches_the_other_automation():
    """'Open Zq' and 'Zq' of the same kind: deleting 'Open Zq' twice (a
    client retry after a timeout, a re-run plan, a stale listing) removes
    OpenZq once and then refuses, naming 'Zq' — Zq, its Start Menu entry and
    its bridge-map line survive. Every changing tool given 'Open Zq' after
    that refuses too, with any letter case."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    words = {"launch_macro": "a launch macro", "workflow": "a workflow",
             "ai_action": "an AI action", "hotkey_module": "a hotkey module"}
    for kind in ("launch_macro", "workflow", "ai_action", "hotkey_module"):
        with _sandbox(libs=wf_libs) as d, _zq_tools():
            shutil.copytree(REAL_ROOT / "templates", d / "templates")
            _zq_make(d, kind, "Open Zq", "K")
            _zq_make(d, kind, "Zq", "L")
            start = _zq_snapshot(d)
            r = vk.delete_automation("Open Zq", kind)
            assert not _zq_changes_only(start, _zq_snapshot(d), "OpenZq"), (kind, r)
            for nm in ("Open Zq", "open Zq", "OPEN ZQ", "open  Zq"):
                for t in (kind, None):
                    before = _zq_snapshot(d)
                    _raises(lambda: vk.delete_automation(nm, t), "to delete",
                            f"'Zq' exists ({words[kind]})", "Call again with 'Zq'",
                            exc=vk.VoiceKitError)
                    assert _zq_snapshot(d) == before, (kind, nm, t)
            calls = [
                lambda: vk.update_macro("Open Zq", "#Requires AutoHotkey v2.0\nMsgBox(3)\n"),
                lambda: vk.edit_macro("Open Zq", "#Requires AutoHotkey v2.0",
                                      "#Requires AutoHotkey v2.0 "),
                lambda: vk.update_hotkey_module("Open Zq", "; replaced\n"),
                lambda: vk.edit_hotkey_module("Open Zq", "; module", "; mod"),
                lambda: vk.update_ai_prompt("Open Zq", "Fix the spelling."),
                lambda: vk.stop_module("Open Zq", 0),
            ]
            for call in calls:
                before = _zq_snapshot(d)
                _raises(call, "Nothing named 'Open Zq' to", f"'Zq' exists ({words[kind]})",
                        exc=vk.VoiceKitError)
                assert _zq_snapshot(d) == before, kind
            snap = _zq_snapshot(d)
            assert any(k.startswith(("macros/Zq.", "workflows/Zq.", "prompts/Zq.",
                                     "hotkeys/Zq.")) for k in snap), (kind, sorted(snap))
            if kind != "hotkey_module":
                assert "startmenu/Zq.lnk" in snap, (kind, sorted(snap))
            else:
                assert "|Zq|hotkeys\\Zq.ahk|" in snap["bridge-map.txt"].decode("utf-8-sig")
    # A typed delete whose stripped name is ANOTHER type states what it is
    # and gives no call to make: the caller was deleting a workflow.
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "launch_macro", "Zq", "L")
        before = _zq_snapshot(d)
        msg = _raises(lambda: vk.delete_automation("open Zq", "workflow"),
                      "'Zq' exists (a launch macro), not a workflow", exc=vk.VoiceKitError)
        assert "Call again" not in msg and "type=" not in msg, msg
        # stop_module on a name that is no hotkey module.
        _raises(lambda: vk.stop_module("Zq", 0), "'Zq' isn't a hotkey module",
                exc=vk.VoiceKitError)
        msg = _raises(lambda: vk.update_hotkey_module("open Zq", "; x\n"),
                      "'Zq' exists (a launch macro), which this tool doesn't update",
                      exc=vk.VoiceKitError)
        assert "Call again" not in msg, msg
        assert _zq_snapshot(d) == before


def test_a_name_with_punctuation_acts_on_its_own_file_not_its_cleaned_twin():
    """Two files whose names differ only by what name cleaning removes
    (macros\\Web-Scrape.ahk and macros\\WebScrape.ahk; Zq!.ahk and Zq.ahk):
    the file whose stem is the name as given wins for every tool, and
    deleting it leaves the twin's Start Menu entry. When only the cleaned
    twin exists, a read still resolves to it (as b35af41 did), but a tool
    that changes something refuses, naming the twin: a retried delete of
    'Zq!' must never remove Zq."""
    raw = "#Requires AutoHotkey v2.0\nMsgBox(9)\n"
    with _sandbox() as d, _zq_tools(), _patched(_launch_and_report=lambda cmd, *a, **k:
                                                  {"launched_file": cmd[-1]}):
        def setup():
            for f in list((d / "macros").iterdir()) + list((d / "startmenu").iterdir()):
                f.unlink()
            for stem in ("Zq!", "Zq", "Web-Scrape", "WebScrape"):
                (d / "macros" / f"{stem}.ahk").write_text(raw, encoding="utf-8")
            (d / "startmenu" / "Zq.lnk").write_text("lnk")
            (d / "startmenu" / "Web Scrape.lnk").write_text("lnk")

        for lit, twin in (("Zq!", "Zq"), ("Web-Scrape", "WebScrape")):
            setup()
            assert vk.read_macro_source(lit)["file"].endswith(f"{lit}.ahk")
            assert vk.run_automation(lit)["launched_file"].endswith(f"{lit}.ahk")
            twin_bytes = (d / "macros" / f"{twin}.ahk").read_bytes()
            vk.update_macro(lit, raw + "; changed\n")
            vk.edit_macro(lit, "MsgBox(9)", "MsgBox(8)")
            assert (d / "macros" / f"{twin}.ahk").read_bytes() == twin_bytes, lit
            for t in ("launch_macro", None):
                setup()
                r = vk.delete_automation(lit, t)
                assert r["removed"][0] == f"macros\\{lit}.ahk", (lit, t, r)
                assert not any(twin + "." in x or x.endswith(".lnk") for x in r["removed"]), r
                assert (d / "macros" / f"{twin}.ahk").exists(), (lit, t)
                assert len(list((d / "startmenu").iterdir())) == 2, (lit, t)
        # Only the cleaned twin: a read still finds it, a change refuses.
        setup()
        (d / "macros" / "Web-Scrape.ahk").unlink()
        assert vk.read_macro_source("Web-Scrape")["file"].endswith("WebScrape.ahk")
        before = _zq_snapshot(d)
        _raises(lambda: vk.delete_automation("Web-Scrape", "launch_macro"),
                "Nothing named 'Web-Scrape' to delete. 'Web Scrape' exists (a launch macro). "
                "Call again with 'Web Scrape'. Nothing was changed.", exc=vk.VoiceKitError)
        assert _zq_snapshot(d) == before


def _twin_literal(d: Path, kind: str, stem: str) -> None:
    """An automation of `kind` whose file stem holds characters name
    cleaning removes ('Zq!'), written by hand as such files are; a module
    with its registry lines on key K."""
    if kind == "launch_macro":
        (d / "macros" / f"{stem}.ahk").write_text("#Requires AutoHotkey v2.0\nMsgBox(1)\n",
                                                  encoding="utf-8")
    elif kind == "workflow":
        (d / "workflows" / f"{stem}.steps.txt").write_text("wait|100||\n", encoding="utf-8")
    else:
        _zq_make(d, "hotkey_module", stem, "K")


def test_a_retried_change_of_a_punctuated_name_never_reaches_its_cleaned_twin():
    """'Zq!' next to 'Zq' (and 'Web-Scrape' / 'Web Scrape', 'Open-Zq' /
    'Open Zq'), for a launch macro, a workflow and a hotkey module with its
    bridge-map line: deleting the punctuated one removes only it; the same
    delete again (typed or not) refuses, naming the twin, and so does every
    other changing tool. The twin, its Start Menu entry and its key line
    survive — a Voice Access pairing can't be recreated by code."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    words = {"launch_macro": "a launch macro", "workflow": "a workflow",
             "hotkey_module": "a hotkey module"}
    for lit, twin in (("Zq!", "Zq"), ("Web-Scrape", "Web Scrape"), ("Open-Zq", "Open Zq")):
        for kind in ("launch_macro", "workflow", "hotkey_module"):
            for first in (kind, None):
                with _sandbox(libs=wf_libs) as d, _zq_tools():
                    shutil.copytree(REAL_ROOT / "templates", d / "templates")
                    _zq_make(d, kind, twin, "L")
                    _twin_literal(d, kind, lit)
                    start = _zq_snapshot(d)
                    r = vk.delete_automation(lit, first)
                    assert r["type"] == kind, (lit, kind, r)
                    bad = _zq_changes_only(start, _zq_snapshot(d), lit)
                    assert not bad, (lit, kind, first, bad)
                    after = _zq_snapshot(d)
                    for t in (kind, None):
                        _raises(lambda: vk.delete_automation(lit, t),
                                f"Nothing named '{lit}' to delete. '{twin}' exists "
                                f"({words[kind]}). Call again with '{twin}'. Nothing was changed.",
                                exc=vk.VoiceKitError)
                    others = [t for t in ("launch_macro", "workflow", "hotkey_module")
                              if t != kind]
                    for t in others:
                        msg = _raises(lambda: vk.delete_automation(lit, t),
                                      f"'{twin}' exists ({words[kind]}), not",
                                      exc=vk.VoiceKitError)
                        assert "Call again" not in msg, msg
                    fits = {"update_macro": "launch_macro", "edit_macro": "launch_macro",
                            "update_hotkey_module": "hotkey_module",
                            "edit_hotkey_module": "hotkey_module",
                            "stop_module": "hotkey_module",
                            "enable_module": "hotkey_module"}
                    calls = {
                        "update_macro": lambda: vk.update_macro(
                            lit, "#Requires AutoHotkey v2.0\nMsgBox(3)\n"),
                        "edit_macro": lambda: vk.edit_macro(lit, "#Requires AutoHotkey v2.0",
                                                            "#Requires AutoHotkey v2.0 "),
                        "update_hotkey_module": lambda: vk.update_hotkey_module(lit, "; x\n"),
                        "edit_hotkey_module": lambda: vk.edit_hotkey_module(lit, "; module",
                                                                            "; mod"),
                        "stop_module": lambda: vk.stop_module(lit, 0),
                        "enable_module": lambda: vk.enable_module(lit),
                    }
                    for label, call in calls.items():
                        msg = _raises(call, f"Nothing named '{lit}' to",
                                      f"'{twin}' exists ({words[kind]})", "Nothing was changed",
                                      exc=vk.VoiceKitError)
                        # A launch macro's stub twin of a workflow is a macro too.
                        if fits[label] == kind:
                            assert f"Call again with '{twin}'" in msg, (label, msg)
                        elif not (kind == "workflow" and fits[label] == "launch_macro"):
                            assert "Call again" not in msg, (label, msg)
                    assert _zq_snapshot(d) == after, (lit, kind, first)
                    snap = _zq_snapshot(d)
                    base = twin.replace(" ", "")
                    if kind == "hotkey_module":
                        assert f"hotkeys/{base}.ahk" in snap, (lit, kind)
                        assert f"Ctrl+Alt+Shift+L|{twin}|hotkeys\\{base}.ahk|" in \
                            snap["bridge-map.txt"].decode("utf-8-sig")
                    else:
                        assert f"startmenu/{twin}.lnk" in snap, (lit, kind, sorted(snap))
                        assert f"macros/{base}.ahk" in snap, (lit, kind)


def test_every_listed_name_is_accepted_back_by_the_changing_tools():
    """Every 'name' list_automations shows — several words, mixed case,
    digits, an ampersand, an apostrophe, a hand-named file — is taken back
    by the tools that change that kind, and by a typed and a typeless
    delete: only characters name cleaning REMOVES make a name another
    automation's, never whitespace or letter case."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")

    def build(d):
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        vk.create_launch_macro("Zebra Holdings", opens="notepad.exe")
        vk.create_workflow("Report 2 Go", [("wait", "100", "", "")])
        vk.create_ai_action("Smith Notes", "Fix the grammar.")
        for label, key in (("Smith Timer", "K"), ("ACMEClock", "M")):
            _zq_make(d, "hotkey_module", label, key)
            (d / "hotkeys" / f"{label.replace(' ', '')}.ahk").write_text(
                f"; module\n^!+{key}::MsgBox(1)\n", encoding="utf-8")
        for stem in ("Smith&James", "James's", "ACMEFiles", "Zebra2go"):
            (d / "macros" / f"{stem}.ahk").write_text(
                "#Requires AutoHotkey v2.0\nMsgBox(1)\n", encoding="utf-8")

    with _sandbox(libs=wf_libs) as d, _zq_tools():
        build(d)
        listing = vk.list_automations()
        names = {"launch_macro": [e["name"] for e in listing["launch_macros"]],
                 "workflow": [e["name"] for e in listing["workflows"]],
                 "ai_action": [e["name"] for e in listing["ai_actions"]],
                 "hotkey_module": [e["name"] for e in listing["hotkey_modules"]]}
        assert len(names["launch_macro"]) == 5 and names["workflow"] == ["Report2 Go"], names
        for nm in names["launch_macro"]:
            src = vk.read_macro_source(nm)["source"]
            vk.update_macro(nm, src + "; changed\n")
            vk.edit_macro(nm, "; changed", "; edited")
        for nm in names["ai_action"]:
            vk.update_ai_prompt(nm, "Fix the spelling.")
        for nm in names["hotkey_module"]:
            vk.edit_hotkey_module(nm, "; module", "; mod")
            vk.update_hotkey_module(nm, vk.read_hotkey_module(nm)["body"] + "; changed\n")
            _raises(lambda: vk.stop_module(nm, 0), "has no body process running",
                    exc=vk.VoiceKitError)
    for typed in (True, False):
        with _sandbox(libs=wf_libs) as d, _zq_tools():
            build(d)
            listing = vk.list_automations()
            for key, kind in (("launch_macros", "launch_macro"), ("workflows", "workflow"),
                              ("ai_actions", "ai_action"), ("hotkey_modules", "hotkey_module")):
                for e in listing[key]:
                    r = vk.delete_automation(e["name"], kind if typed else None)
                    assert r["type"] == kind, (e, r)
            after = vk.list_automations()
            assert not any(after[k] for k in ("launch_macros", "workflows", "ai_actions",
                                              "hotkey_modules")), after


def test_a_file_name_with_spaces_or_punctuation_is_the_one_named():
    """A hand-named file keeps its spaces ('Zq 2.ahk', 'Zq & Co.ahk') and is
    listed so: that listed name reaches IT, never the twin the name cleans
    to (Zq2.ahk, ZqCo.ahk) — for update, edit and delete. When several files
    differ from the name only in spacing and none is spelled as given, a
    change is refused naming both. press_hotkey on a punctuated module's
    name presses that module's own key, not its cleaned twin's, and a
    create given the name of an existing punctuated automation refuses,
    naming it (never its twin as the thing to replace)."""
    raw = "#Requires AutoHotkey v2.0\nMsgBox(9)\n"
    for lit, twin in (("Zq 2", "Zq2"), ("Zq & Co", "ZqCo"), ("Zq  Double", "ZqDouble")):
        for with_twin in (True, False):
            with _sandbox() as d, _zq_tools():
                (d / "macros" / f"{lit}.ahk").write_text(raw, encoding="utf-8")
                if with_twin:
                    (d / "macros" / f"{twin}.ahk").write_text(raw, encoding="utf-8")
                    twin_bytes = (d / "macros" / f"{twin}.ahk").read_bytes()
                listed = [e["name"] for e in vk.list_automations()["launch_macros"]]
                assert lit in listed, listed
                assert vk.read_macro_source(lit)["file"].endswith(f"{lit}.ahk")
                vk.update_macro(lit, raw + "; changed\n")
                vk.edit_macro(lit, "; changed", "; edited")
                assert (d / "macros" / f"{lit}.ahk").read_text("utf-8-sig").endswith(
                    "; edited\n")
                r = vk.delete_automation(lit, "launch_macro")
                assert r["removed"][0] == f"macros\\{lit}.ahk", r
                if with_twin:
                    assert (d / "macros" / f"{twin}.ahk").read_bytes() == twin_bytes, lit
    # Two files that differ only in spacing, neither spelled as given.
    with _sandbox() as d, _zq_tools():
        for stem in ("Zq 2", "Zq2"):
            (d / "macros" / f"{stem}.ahk").write_text(raw, encoding="utf-8")
        before = _zq_snapshot(d)
        for call in (lambda: vk.update_macro("Z q2", raw + "; x\n"),
                     lambda: vk.edit_macro("Z q2", "MsgBox(9)", "MsgBox(8)"),
                     lambda: vk.delete_automation("Z q2", "launch_macro"),
                     lambda: vk.delete_automation("Z q2")):
            _raises(call, "'Zq 2' and 'Zq2' differ from it only in spacing",
                    "Nothing was changed", exc=vk.VoiceKitError)
        assert _zq_snapshot(d) == before
    # press_hotkey: the module spelled as given, not its cleaned twin.
    pressed = []
    with _sandbox() as d, _zq_tools(), _patched(
            _await_master_after_restart=lambda *a, **k: True,
            voicekit_running=lambda *a, **k: True,
            _run_inline_ahk=lambda code, *a, **k: pressed.append(code)):
        _zq_make(d, "hotkey_module", "Zq", "L")
        _zq_make(d, "hotkey_module", "Zq!", "K")
        r = vk.press_hotkey("Zq!")
        assert r["module"] == "hotkeys\\Zq!.ahk" and r["pressed"] == "Ctrl+Alt+Shift+K", r
        assert '"^!+k"' in pressed[-1], pressed
        assert vk.press_hotkey("Zq")["module"] == "hotkeys\\Zq.ahk"
        # A create given 'Zq!' never offers Zq as the thing to replace.
        before = _zq_snapshot(d)
        msg = _raises(lambda: vk.create_hotkey_module("Zq!", ahk_body="MsgBox(3)"),
                      "'Zq!' already exists (a hotkey module)",
                      "update_hotkey_module('Zq!'", "Nothing was created",
                      exc=vk.VoiceKitError)
        assert "pass 'Zq'" not in msg and "replace it, or" not in msg, msg
        assert _zq_snapshot(d) == before
    # The same for a workflow: create_workflow('Zq!') never replaces Zq.
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "workflow", "Zq", "L")
        shutil.copyfile(d / "workflows" / "Zq.steps.txt", d / "workflows" / "Zq!.steps.txt")
        before = _zq_snapshot(d)
        msg = _raises(lambda: vk.create_workflow("Zq!", [("wait", "200", "", "")]),
                      "'Zq!' already exists (a workflow)", "read_workflow('Zq!')",
                      "Nothing was created", exc=vk.VoiceKitError)
        assert "pass 'Zq'" not in msg and "replace it" not in msg, msg
        assert _zq_snapshot(d) == before


def test_stop_module_stops_a_running_body_whose_module_is_gone():
    """A body still running after its module was deleted is stopped by its
    own name — no refusal pointing at another module, and the reply names
    the process's own base. read_module_status answers for it too, and a
    body left in hotkeys\\bodies\\ keeps 'Open Zq' from falling to Zq: a
    delete removes that leftover, never module Zq."""
    import sys
    from datetime import datetime
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        rows = lambda: [{"base": "OpenZq", "pid": child.pid,
                         "started": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}]
        with _sandbox() as d, _zq_tools(), _patched(_body_processes=rows,
                                                    _process_dialogs=lambda pids: []):
            _zq_make(d, "hotkey_module", "Zq", "L")
            before = _zq_snapshot(d)
            st = vk.read_module_status("Open Zq")
            assert st["base"] == "OpenZq" and st["running"], st
            r = vk.stop_module("Open Zq", 0)
            assert r["base"] == "OpenZq" and child.pid in [int(p) for p in r["pids"]], r
            assert _zq_snapshot(d) == before
        assert child.wait(timeout=10) is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
    with _sandbox() as d, _zq_tools():
        _zq_make(d, "hotkey_module", "Zq", "L")
        body = d / "hotkeys" / "bodies" / "OpenZq.body.ahk"
        body.parent.mkdir(parents=True, exist_ok=True)
        body.write_text("#Requires AutoHotkey v2.0\nMsgBox(1)\n", encoding="utf-8")
        assert vk.read_module_status("Open Zq")["base"].lower() == "openzq"
        _raises(lambda: vk.stop_module("Open Zq", 0), "has no body process running",
                exc=vk.VoiceKitError)
        start = _zq_snapshot(d)
        r = vk.delete_automation("Open Zq", "hotkey_module")
        assert r["removed"] == ["hotkeys\\bodies\\OpenZq.body.ahk"], r
        assert not _zq_changes_only(start, _zq_snapshot(d), "OpenZq"), r
        assert (d / "hotkeys" / "Zq.ahk").exists()


def test_a_changing_tools_refusal_advises_only_what_the_caller_meant():
    """A refusal says 'Call again with X' only when X is the kind the tool
    (or the typed delete) works on. A module whose Voice Access phrase is
    the name given is named by its own name; a Start Menu entry left with no
    automation behind it is named as a leftover; 'open loop ' is a
    workflow's loop phrase only when X is a workflow. A create given 'open
    X' names X's kind and offers a replace only where that create replaces
    that kind."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "launch_macro", "Zq", "L")
        (d / "hotkeys" / "Snippets.ahk").write_text("#Requires AutoHotkey v2.0\n:*:OpenZq::hi\n",
                                                    encoding="utf-8")
        vk.delete_automation("Open Zq", "snippet")
        msg = _raises(lambda: vk.delete_automation("Open Zq", "snippet"),
                      "'Zq' exists (a launch macro), not a snippet", exc=vk.VoiceKitError)
        assert "Call again" not in msg, msg
        msg = _raises(lambda: vk.delete_automation("open loop Zq", "launch_macro"),
                      "'Zq' exists (a launch macro)", exc=vk.VoiceKitError)
        assert "Call again" not in msg and "'open loop '" not in msg, msg
        # A Start Menu entry with no macro behind it.
        (d / "startmenu" / "Open Zq.lnk").write_text("lnk")
        before = _zq_snapshot(d)
        for t in ("launch_macro", None):
            msg = _raises(lambda: vk.delete_automation("Open Zq", t),
                          "Only a Start Menu entry ('Open Zq.lnk') is left of 'Open Zq'",
                          exc=vk.VoiceKitError)
            assert "Call again" not in msg, msg
        assert _zq_snapshot(d) == before
    # Module Foo's phrase is 'open Zq'; Zq is a launch macro, then a module.
    for zq_kind in ("launch_macro", "hotkey_module"):
        with _sandbox(libs=wf_libs) as d, _zq_tools():
            shutil.copytree(REAL_ROOT / "templates", d / "templates")
            _zq_make(d, "hotkey_module", "Foo", "K")
            bm = d / "bridge-map.txt"
            bm.write_text(bm.read_text(encoding="utf-8").replace("|Foo|", "|open Zq|"),
                          encoding="utf-8")
            _zq_make(d, zq_kind, "Zq", "L")
            before = _zq_snapshot(d)
            for verb, call in (
                    ("delete", lambda: vk.delete_automation("open Zq", "hotkey_module")),
                    ("update", lambda: vk.update_hotkey_module("open Zq", "; x\n")),
                    ("edit", lambda: vk.edit_hotkey_module("open Zq", "; module", "; mod")),
                    ("stop", lambda: vk.stop_module("open Zq", 0))):
                msg = _raises(call, "'open Zq' is the Voice Access phrase of hotkey module "
                              f"'Foo' — call again with 'Foo' to {verb} it",
                              exc=vk.VoiceKitError)
                assert "Call again with 'Zq'" not in msg, msg
            assert _zq_snapshot(d) == before
    # Module Foo's phrase is 'Zq', the own name of a launch macro: a typed
    # module delete names Foo and states the macro as a fact.
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        _zq_make(d, "hotkey_module", "Foo", "K")
        bm = d / "bridge-map.txt"
        bm.write_text(bm.read_text(encoding="utf-8").replace("|Foo|", "|Zq|"), encoding="utf-8")
        _zq_make(d, "launch_macro", "Zq", "L")
        before = _zq_snapshot(d)
        msg = _raises(lambda: vk.delete_automation("Zq", "hotkey_module"),
                      "'Zq' exists (a launch macro), not a hotkey module",
                      "'Zq' is the Voice Access phrase of hotkey module 'Foo' — call again "
                      "with 'Foo' to delete it", exc=vk.VoiceKitError)
        assert "Call again with 'Zq'" not in msg, msg
        assert _zq_snapshot(d) == before
    # VoiceKit's own tools: never 'call again' to delete one, nor to change
    # one that can't be changed; Sort Files can be edited.
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        for tool in ("VoiceKitHome", "SortFiles"):
            (d / "macros" / f"{tool}.ahk").write_text(
                (REAL_ROOT / "macros" / f"{tool}.ahk").read_text(encoding="utf-8-sig"),
                encoding="utf-8")
        before = _zq_snapshot(d)
        for call, said in (
                (lambda: vk.delete_automation("open Voice Kit Home"), "can't be deleted"),
                (lambda: vk.delete_automation("open Sort Files", "launch_macro"),
                 "can't be deleted"),
                (lambda: vk.delete_automation("Sort-Files"), "can't be deleted"),
                (lambda: vk.update_macro("open Voice Kit Home", "; x\n"), "can't be updated"),
                (lambda: vk.edit_macro("Voice-Kit-Home", "a", "b"), "can't be edited")):
            msg = _raises(call, "(one of VoiceKit's own tools), which " + said,
                          exc=vk.VoiceKitError)
            assert "Call again" not in msg, msg
        _raises(lambda: vk.update_macro("open Sort Files", "; x\n"),
                "Call again with 'Sort Files'", exc=vk.VoiceKitError)
        assert _zq_snapshot(d) == before
    # create_* given 'open Zq' when Zq is another kind, or a tool.
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "hotkey_module", "Zq", "L")
        msg = _raises(lambda: vk.create_workflow("open Zq", [("wait", "100", "", "")]),
                      "'Zq' already exists (a hotkey module) — choose another name",
                      exc=vk.VoiceKitError)
        assert "replace" not in msg.split("Nothing was created")[0], msg
        msg = _raises(lambda: vk.create_launch_macro("open Zq", opens="notepad.exe"),
                      "'Zq' already exists (a hotkey module) — choose another name",
                      exc=vk.VoiceKitError)
        assert "read_macro_source" not in msg, msg
        vk.delete_automation("Zq", "hotkey_module")
        _zq_make(d, "workflow", "Zq", "L")
        _raises(lambda: vk.create_workflow("open Zq", [("wait", "100", "", "")]),
                "'Zq' already exists (a workflow) — pass 'Zq' to replace it",
                exc=vk.VoiceKitError)
        (d / "macros" / "SortFiles.ahk").write_text(
            (REAL_ROOT / "macros" / "SortFiles.ahk").read_text(encoding="utf-8-sig"),
            encoding="utf-8")
        msg = _raises(lambda: vk.create_workflow("open Sort Files", [("wait", "100", "", "")]),
                      "'Sort Files' already exists (one of VoiceKit's own tools) — choose "
                      "another name", exc=vk.VoiceKitError)
        # A punctuated create that would be saved as an existing workflow.
        before = _zq_snapshot(d)
        _raises(lambda: vk.create_workflow("Zq!", [("wait", "200", "", "")]),
                "'Zq' already exists (a workflow) — pass 'Zq' to replace it",
                "'Zq!' would be saved as 'Zq'", exc=vk.VoiceKitError)
        assert _zq_snapshot(d) == before


def test_a_read_or_run_that_drops_open_says_so():
    """A read or run that took the name without 'open ' says what it read
    the name as, in one name_note; an exact name gets none. A name's own
    automation wins over another module's Voice Access phrase for a press, a
    module test run and the module reads alike. 'open loop X' with both a
    'Loop X' macro and workflow X refuses naming both; 'loop X' runs the
    macro."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    launched = []

    def fake_launch(cmd, launched_as, file, *a, **k):
        launched.append(Path(file).name)
        return {"launched": launched_as, "file": file, "finished": False}

    pressed = []
    with _sandbox(libs=wf_libs) as d, _zq_tools(), _patched(
            _launch_and_report=fake_launch, _attach_outcome=lambda r, *a, **k: r,
            _loop_running=lambda: False, _refuse_if_loop_running=lambda: None,
            _await_master_after_restart=lambda *a, **k: True,
            voicekit_running=lambda *a, **k: True,
            _run_inline_ahk=lambda code, *a, **k: pressed.append(code)):
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        _zq_make(d, "workflow", "Zq", "L")
        _zq_make(d, "launch_macro", "Zebra", "M")
        r = vk.run_automation("open Zebra")
        assert r["name_note"].startswith("'open Zebra' was taken as 'Zebra'"), r
        assert "name_note" not in vk.run_automation("Zebra")
        r = vk.read_workflow_sheet("open loop Zq")
        assert "'open loop Zq' was taken as 'Zq'" in r["name_note"], r
        assert "'open loop '" in r["name_note"], r
        assert "name_note" not in vk.read_workflow_sheet("Zq")
        (d / "workflows" / "Ask.steps.txt").write_text("ask|Who||\nwait|100||\n",
                                                       encoding="utf-8")
        r = vk.run_workflow_batch("open Ask", rows=[{"Who": "Smith"}], dry_run=True)
        assert r["name_note"].startswith("'open Ask' was taken as 'Ask'"), r
        assert "name_note" not in vk.run_workflow_batch("Ask", rows=[{"Who": "Smith"}],
                                                        dry_run=True)
        # 'open loop Zq' with a 'Loop Zq' macro beside workflow Zq.
        (d / "macros" / "LoopZq.ahk").write_text("#Requires AutoHotkey v2.0\nMsgBox(1)\n",
                                                 encoding="utf-8")
        launched.clear()
        _raises(lambda: vk.run_automation("open loop Zq"), "could mean two automations",
                "the launch macro 'Loop Zq'", "the loop of workflow 'Zq'", "Nothing was run",
                exc=vk.VoiceKitError)
        assert not launched
        vk.run_automation("loop Zq")
        assert launched == ["LoopZq.ahk"], launched
        # A press: the module named so wins over Foo's phrase; the phrase
        # alone still presses Foo; the fallback says so.
        _zq_make(d, "hotkey_module", "Foo", "K")
        _zq_make(d, "hotkey_module", "Bar", "B")
        bm = d / "bridge-map.txt"
        bm.write_text(bm.read_text(encoding="utf-8").replace("|Foo|", "|Bar|"), encoding="utf-8")
        assert vk.press_hotkey("Bar")["module"] == "hotkeys\\Bar.ahk"
        assert vk.read_hotkey_module("Bar")["name"] == "Bar"
        bm.write_text(bm.read_text(encoding="utf-8").replace("|Bar|hotkeys\\Foo",
                                                              "|open Zq|hotkeys\\Foo"),
                      encoding="utf-8")
        _zq_make(d, "hotkey_module", "Zq Two", "P")
        hit = vk.press_hotkey("open Zq")
        assert hit["module"] == "hotkeys\\Foo.ahk" and "name_note" not in hit, hit
        assert vk.read_hotkey_module("open Zq")["name"] == "Foo"
        hit = vk.press_hotkey("open Zq Two")
        assert hit["module"] == "hotkeys\\ZqTwo.ahk", hit
        assert hit["name_note"].startswith("'open Zq Two' was taken as 'Zq Two'"), hit


def test_a_create_given_open_x_makes_x_only_when_nothing_is_named_x():
    """create_* given lowercase 'open X': nothing named 'open X' or 'X' —
    X is created and name_note says so; X already exists (any kind) — refused
    and nothing changes (a stripped name never replaces). create_hotkey_module
    never drops 'open ' (a module's phrase has no 'open ' in front)."""
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    creates = {
        "launch_macro": lambda n: vk.create_launch_macro(n, opens="notepad.exe"),
        "workflow": lambda n: vk.create_workflow(n, [("wait", "300", "", "")]),
        "ai_action": lambda n: vk.create_ai_action(n, "Fix the grammar."),
    }
    for kind, create in creates.items():
        with _sandbox(libs=wf_libs) as d, _zq_tools():
            shutil.copytree(REAL_ROOT / "templates", d / "templates")
            r = create("open Zq")
            assert "Saved as 'Zq'" in r["name_note"], (kind, r)
            assert not list(d.rglob("OpenZq*")), kind
            for other in ("launch_macro", "workflow", "ai_action", "hotkey_module"):
                with _sandbox(libs=wf_libs) as d2, _zq_tools():
                    shutil.copytree(REAL_ROOT / "templates", d2 / "templates")
                    _zq_make(d2, other, "Zq", "L")
                    before = _zq_snapshot(d2)
                    _raises(lambda: create("open Zq"), "'Zq' already exists",
                            "Nothing was created", exc=vk.VoiceKitError)
                    assert _zq_snapshot(d2) == before, (kind, other)
    with _sandbox(libs=wf_libs) as d, _zq_tools():
        (d / "hotkeys" / "Snippets.ahk").write_text("#Requires AutoHotkey v2.0\n:*:Zq::hi\n",
                                                    encoding="utf-8")
        _raises(lambda: vk.create_workflow("open Zq", [("wait", "300", "", "")]),
                "'Zq' already exists", exc=vk.VoiceKitError)
    with _sandbox() as d, _zq_tools():
        _zq_make(d, "hotkey_module", "Zq", "L")
        zq = (d / "hotkeys" / "Zq.ahk").read_bytes()
        r = vk.create_hotkey_module("open Zq", ahk_body="MsgBox(5)")
        assert "replaced" not in r or not r["replaced"], r
        assert (d / "hotkeys" / "OpenZq.ahk").exists(), r
        assert (d / "hotkeys" / "Zq.ahk").read_bytes() == zq
        bmap = (d / "bridge-map.txt").read_text(encoding="utf-8-sig")
        assert "Ctrl+Alt+Shift+L|Zq|hotkeys\\Zq.ahk|" in bmap, bmap
        assert not any(ln.startswith("Ctrl+Alt+Shift+L|") and "OpenZq" in ln
                       for ln in bmap.splitlines()), bmap


def test_a_modules_voice_phrase_makes_a_typeless_delete_ambiguous():
    """A hotkey module whose Voice Access phrase is the name given counts as
    a candidate of a typeless delete, so 'open Zq' (module Foo's phrase)
    next to a launch macro Zq is refused listing both, and a phrase alone is
    refused pointing at the module's own name. A snippet whose abbreviation
    is the name given is something too: a read never falls past it."""
    with _sandbox() as d, _zq_tools():
        (d / "hotkeys" / "Foo.ahk").write_text("; module Foo\n", encoding="utf-8")
        (d / "hotkeys" / "_index.ahk").write_text(
            '#Include "%A_ScriptDir%\\hotkeys\\Foo.ahk"\n', encoding="utf-8")
        (d / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+K|open Zq|hotkeys\\Foo.ahk|2026-10-12\n", encoding="utf-8")
        before = _zq_snapshot(d)
        _raises(lambda: vk.delete_automation("open Zq"), "isn't the name of an automation",
                "delete_automation('Foo', type='hotkey_module')", exc=vk.VoiceKitError)
        _zq_make(d, "launch_macro", "Zq", "L")
        before = _zq_snapshot(d)
        _raises(lambda: vk.delete_automation("open Zq"), "more than one automation",
                "whose Voice Access phrase is 'open Zq'", "delete_automation('Zq', "
                "type='launch_macro')", "Nothing was deleted", exc=vk.VoiceKitError)
        assert _zq_snapshot(d) == before
        # A snippet named OpenZq: 'Open Zq' is something, so reads don't fall to Zq.
        (d / "hotkeys" / "Snippets.ahk").write_text(
            "#Requires AutoHotkey v2.0\n:*:OpenZq::hello\n", encoding="utf-8")
        assert vk._exists_as_anything("Open Zq")
        _raises(lambda: vk.read_macro_source("Open Zq"), "No macro named 'Open Zq'",
                exc=vk.VoiceKitError)
        assert vk._run_lookup_name("Open Zq") == "Open Zq"


def test_snippet_spaces_are_noted_and_an_empty_expansion_is_refused():
    """The GUI
    (NewAutomation.ahk NewSnippet) joins an abbreviation's spaces away, so
    create_snippet keeps joining — and now says so in name_note. An empty
    expansion is refused in plain words (SnippetValidate's rule) before any
    load check, leaving Snippets.ahk untouched."""
    with _sandbox() as d:
        snip = d / "hotkeys" / "Snippets.ahk"
        snip.write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        r = vk.create_snippet("/sig two", "Best,\nSmith")
        assert r["abbrev"] == "/sigtwo", r
        assert "Saved as '/sigtwo', not '/sig two'" in r["name_note"], r
        assert "name_note" not in vk.create_snippet("/zz", "James")
        before = snip.read_bytes()
        for empty in ("", "  \n\t", None):
            _raises(lambda e=empty: vk.create_snippet("/e", e), "The expansion is empty",
                    exc=vk.VoiceKitError)
        assert snip.read_bytes() == before


def _ahk_procs_mentioning(text: str) -> list:
    """PIDs of AutoHotkey / cmd processes whose command line contains `text`."""
    # A literal for a single-quoted PowerShell -like pattern: wildcards get a
    # backtick, a single quote is doubled.
    lit = re.sub(r"([`*?\[\]])", r"`\1", str(text)).replace("'", "''")
    r = vk._run_powershell(
        "Get-CimInstance Win32_Process -Filter \"Name='AutoHotkey64.exe' or Name='cmd.exe'\" | "
        "Where-Object { $_.CommandLine -like '*" + lit + "*' } | "
        "ForEach-Object { $_.ProcessId }", check=False)
    return [x for x in (r.stdout or "").split() if x.strip().isdigit()]


def test_delete_camelcase_module_leaves_no_dangling_lines():
    """clean_phrase('WebScrapeDemo') is 'Webscrapedemo'. NTFS ignores case, so
    the file used to be deleted while the case-sensitive line matchers kept its
    #Include and bridge-map line — and the dangling #Include then made every
    later reload fail its load check. Lines must match caselessly on the exact
    field (a longer name that merely CONTAINS it stays), and names resolve to
    the real on-disk stem (so the .lnk name keeps its capitals)."""
    with _sandbox() as d:
        hk = d / "hotkeys"
        (hk / "bodies").mkdir()
        (d / "VoiceKit.ahk").write_text(
            '#Requires AutoHotkey v2.0\n#Include "%A_ScriptDir%\\hotkeys\\_index.ahk"\n',
            encoding="utf-8")
        (hk / "WebScrapeDemo.ahk").write_text("demoProbe := 1\n", encoding="utf-8")
        (hk / "bodies" / "WebScrapeDemo.body.ahk").write_text("x := 1\n", encoding="utf-8")
        (hk / "WebScrapeDemoExtra.ahk").write_text("demoExtra := 1\n", encoding="utf-8")
        (hk / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n"
            '#Include "%A_ScriptDir%\\hotkeys\\WebScrapeDemo.ahk"\n'
            '#Include "%A_ScriptDir%\\hotkeys\\WebScrapeDemoExtra.ahk"\n', encoding="utf-8")
        (d / "bridge-map.txt").write_text(
            "; map\n"
            "Ctrl+Alt+Shift+Q | web scrape demo | hotkeys\\WebScrapeDemo.ahk | 2026-09-01\n"
            "Ctrl+Alt+Shift+V|web scrape demo extra|hotkeys\\WebScrapeDemoExtra.ahk|2026-09-01\n",
            encoding="utf-8")

        got = vk.delete_automation("WebScrapeDemo", "hotkey_module")
        idx = (hk / "_index.ahk").read_text(encoding="utf-8-sig")
        bm = (d / "bridge-map.txt").read_text(encoding="utf-8-sig")
        assert not (hk / "WebScrapeDemo.ahk").exists(), got
        assert not (hk / "bodies" / "WebScrapeDemo.body.ahk").exists(), got
        assert "WebScrapeDemo.ahk\"" not in idx, f"dangling #Include left behind:\n{idx}"
        assert "WebScrapeDemoExtra.ahk" in idx, "a longer name must not be caught"
        assert "hotkeys\\WebScrapeDemo.ahk" not in bm, f"bridge-map line left behind:\n{bm}"
        assert "WebScrapeDemoExtra.ahk" in bm
        ok, err = vk.validate_ahk(str(d / "VoiceKit.ahk"))
        assert ok, f"the sandbox master must still load after the delete:\n{err}"

        # A CamelCase WORKFLOW: its shortcuts are named by SpaceOut of the REAL
        # stem ('Demo Flow Zz'), which clean_phrase's 'Demoflowzz' can't recover.
        (d / "workflows" / "DemoFlowZz.steps.txt").write_text("wait|100||\n", encoding="utf-8")
        (d / "macros" / "DemoFlowZz.ahk").write_text(
            f";  {vk.STUDIO_MARKER}\n", encoding="utf-8")
        for lnk in ("Demo Flow Zz.lnk", "loop Demo Flow Zz.lnk"):
            (d / "startmenu" / lnk).write_bytes(b"")
        # An unsaved loop-results journal (lib\WorkflowLoop.ahk) goes with the
        # workflow — a same-named workflow created later must not inherit its
        # rows — while another workflow's journal is left alone.
        jdir = d / "logs" / "loop-journal"
        jdir.mkdir(parents=True, exist_ok=True)
        (jdir / "DemoFlowZz.20260930000000-1234.jnl").write_text("0|0|0\n", encoding="utf-8")
        (jdir / "DemoFlowZzOther.20260930000000-1234.jnl").write_text("0|0|0\n", encoding="utf-8")
        vk.delete_automation("DemoFlowZz", "workflow")
        assert not any((d / "startmenu").iterdir()), \
            f"shortcuts left behind: {list((d / 'startmenu').iterdir())}"
        assert not (d / "workflows" / "DemoFlowZz.steps.txt").exists()
        assert not (jdir / "DemoFlowZz.20260930000000-1234.jnl").exists(), "journal left behind"
        assert (jdir / "DemoFlowZzOther.20260930000000-1234.jnl").exists(), "wrong journal removed"


def test_delete_snippets_module_is_refused_untouched():
    """hotkeys\\Snippets.ahk holds every snippet the user has; deleting it as a
    'hotkey_module' must be refused before any file or line is touched."""
    with _sandbox() as d:
        snip = d / "hotkeys" / "Snippets.ahk"
        snip.write_text(":*:/zz::probe\n", encoding="utf-8")
        idx = d / "hotkeys" / "_index.ahk"
        idx.write_text('#Include "%A_ScriptDir%\\hotkeys\\Snippets.ahk"\n', encoding="utf-8")
        before = (snip.read_bytes(), idx.read_bytes())
        for name in ("Snippets", "snippets", " SNIPPETS "):
            try:
                vk.delete_automation(name, "hotkey_module")
                assert False, f"deleting {name!r} as a module must be refused"
            except vk.VoiceKitError as e:
                assert "snippet" in str(e).lower(), e
            assert (snip.read_bytes(), idx.read_bytes()) == before, "nothing may be touched"
        # The manifest itself stays unreachable too (no leading-underscore stems).
        try:
            vk.delete_automation("_index", "hotkey_module")
            assert False, "_index must never resolve to the manifest"
        except vk.VoiceKitError:
            pass
        assert idx.read_bytes() == before[1]


def test_preflight_parks_missing_and_warn_modules():
    """Python mirror of MasterPreflight: (1) a module whose FILE is gone makes
    AutoHotkey blame _index.ahk ('#Include file ... cannot be opened'), which
    can't park itself — the missing module's line must be parked instead;
    (2) a #Warn warning pops a (hidden) dialog even under /validate, so the
    check is bounded, the tree is killed, and the #Warn module is parked;
    (3) the rewritten manifest keeps LF endings like the AHK side."""
    orig_timeout = vk.VALIDATE_TIMEOUT_S
    with _sandbox() as d:
        vk.VALIDATE_TIMEOUT_S = 3
        try:
            hk = d / "hotkeys"
            (d / "VoiceKit.ahk").write_text(
                '#Requires AutoHotkey v2.0\n#Include "%A_ScriptDir%\\hotkeys\\_index.ahk"\n',
                encoding="utf-8")
            (hk / "Keep.ahk").write_text("keepProbe := 1\n", encoding="utf-8")
            (hk / "_index.ahk").write_text(
                "#Requires AutoHotkey v2.0\n"
                '#Include "%A_ScriptDir%\\hotkeys\\Keep.ahk"\n'
                '#Include "%A_ScriptDir%\\hotkeys\\Gone Module.ahk"\n', encoding="utf-8")
            miss = ('C:\\VK\\hotkeys\\_index.ahk (3) : ==> #Include file '
                    '"C:\\VK\\hotkeys\\Gone Module.ahk" cannot be opened.')
            assert vk._error_module(miss) == "hotkeys\\Gone Module.ahk"
            assert vk._error_module('C:\\VK\\hotkeys\\_index.ahk (4) : ==> Missing "}"') == ""
            inner = ('C:\\VK\\hotkeys\\Foo.ahk (2) : ==> #Include file '
                     '"C:\\VK\\hotkeys\\helper.ahk" cannot be opened.')
            assert vk._error_module(inner) == "hotkeys\\Foo.ahk"

            ok, parked, err = vk.master_preflight()
            raw = (hk / "_index.ahk").read_bytes()
            assert ok and parked == ["hotkeys\\Gone Module.ahk"], (ok, parked, err)
            assert b"\r" not in raw, "the parked manifest must stay LF, like the AHK side"
            txt = raw.decode("utf-8-sig")
            assert '; #Include "%A_ScriptDir%\\hotkeys\\Gone Module.ahk"' in txt, txt
            assert "missing" in txt and '\n#Include "%A_ScriptDir%\\hotkeys\\Keep.ahk"' in txt

            warn = d / "fx_warn_py.ahk"
            warn.write_text("#Requires AutoHotkey v2.0\n#Warn\nMsgBox(neverAssignedPy)\n",
                            encoding="utf-8")
            t0 = time.monotonic()
            ok, err = vk.validate_ahk(str(warn))
            took = time.monotonic() - t0
            assert not ok and err.startswith(vk.VALIDATE_BLOCKED) and "#Warn" in err, err
            assert took < 12, f"the bound didn't hold: {took:.1f}s"
            time.sleep(0.3)
            assert not _ahk_procs_mentioning("fx_warn_py.ahk"), "a blocked check left a process"
            t0 = time.monotonic()
            assert vk.validate_ahk(str(hk / "Keep.ahk"))[0] and time.monotonic() - t0 < 5

            (hk / "Warny.ahk").write_text("#Warn\nwarnProbe := neverAssignedPy2\n",
                                          encoding="utf-8")
            with open(hk / "_index.ahk", "a", encoding="utf-8", newline="") as f:
                f.write('#Include "%A_ScriptDir%\\hotkeys\\Warny.ahk"\n')
            ok, parked, err = vk.master_preflight()
            assert ok and parked == ["hotkeys\\Warny.ahk"], (ok, parked, err)
            assert '; #Include "%A_ScriptDir%\\hotkeys\\Warny.ahk"' in \
                (hk / "_index.ahk").read_text(encoding="utf-8-sig")
            assert not _ahk_procs_mentioning(str(d)), "preflight left a process behind"
        finally:
            vk.VALIDATE_TIMEOUT_S = orig_timeout


def test_validate_reads_error_text_as_utf8():
    """validate_ahk used bare /ErrorStdOut (ANSI) while run_ahk_snippet reads
    UTF-8: the 'Specifically:' excerpt of non-Latin code came back as '?'."""
    with tempfile.TemporaryDirectory() as d:
        bad = Path(d) / "fx_utf8.ahk"
        bad.write_text('#Requires AutoHotkey v2.0\nx := "日本語 Ωmega\n', encoding="utf-8-sig")
        ok, err = vk.validate_ahk(str(bad))
        assert not ok and "日本語" in err, err


def test_missing_autohotkey_is_named_and_writes_roll_back():
    """No interpreter at AHK_EXE is not a broken script: validate_ahk raises
    VoiceKitError with one plain AutoHotkey sentence (it used to return the
    WinError text, which create_snippet then showed as 'that snippet would
    break Snippets.ahk'), every write that hit it is undone, and health() /
    server_info name the problem. A root without lib\\_Common.ahk is named
    too, and anything server.py puts in STARTUP_PROBLEMS reaches the note."""
    with _sandbox() as d, _patched(AHK_EXE=str(d / "no-ahk" / "AutoHotkey64.exe"),
                                   make_shortcut=lambda *a, **k: None):
        p = d / "ok.ahk"
        p.write_text("#Requires AutoHotkey v2.0\nx := 1\n", encoding="utf-8")
        msg = _raises(lambda: vk.validate_ahk(str(p)), "AutoHotkey v2 wasn't found", "VOICEKIT_AHK",
                      "autohotkey.com", exc=vk.VoiceKitError)
        assert "WinError" not in msg and "break" not in msg, msg
        snip = vk._snippets_file()
        before = snip.read_bytes() if snip.exists() else None
        _raises(lambda: vk.create_snippet("zzq", "hello there"), "AutoHotkey v2 wasn't found",
                exc=vk.VoiceKitError)
        assert (snip.read_bytes() if snip.exists() else None) == before, "snippet rolled back"
        _raises(lambda: vk.create_launch_macro("No Ahk Zz", opens="notepad.exe"),
                "AutoHotkey v2 wasn't found", exc=vk.VoiceKitError)
        assert not vk._macro_file("NoAhkZz").exists(), "macro rolled back"
        h = vk.health()
        assert any("AutoHotkey v2 wasn't found" in s for s in h["problems"]), h
        assert "nothing can be created or run" in h["note"], h
        with _patched(_python_processes=lambda: [], _client_config_files=lambda: []):
            info = vk.server_info()
            server = _server_or_none()
            wire = server._guard(vk.server_info) if server else None
        assert info["ahk_found"] is False, info
        # Said once: the install problem rides in the full health block
        # server_info's reply carries, not in server_info's own fields too.
        assert "AutoHotkey v2 wasn't found" not in json.dumps(info), info
        if wire:
            assert any("AutoHotkey v2 wasn't found" in p for p in wire["voicekit"]["problems"]), wire
    with _sandbox(libs=()):
        h = vk.health()
        assert any("isn't a VoiceKit folder" in s for s in h.get("problems", [])), h
    # A missing path under the profile is masked, and a token
    # runs on to the next '.word' — so each sentence ends with its path and
    # still reads whole after masking (here: a fake profile).
    with _privacy_sandbox(libs=()) as s, _patched(
            AHK_EXE=str(s.prof / "AppData" / "Local" / "Programs" / "AutoHotkey Zz" /
                        "AutoHotkey64.exe")):
        got = [_pv(p) for p in vk.install_problems()]
        assert len(got) == 2, got
        assert got[0].startswith("AutoHotkey v2 wasn't found — install it from autohotkey.com "
                                 "or set VOICEKIT_AHK; nothing can be created or run until then. "
                                 "Looked for: %USERPROFILE%\\AppData\\Local\\Programs\\<dir#"), got
        assert got[1] == ("This server's folder isn't a VoiceKit folder (it has no "
                          "lib\\_Common.ahk) — set VOICEKIT_ROOT to the VoiceKit folder, or run "
                          "Setup-MCP.bat from the VoiceKit you use. The folder: "
                          "%USERPROFILE%\\AppData\\Local\\Programs\\VoiceKit"), got
    with _sandbox():
        assert "problems" not in vk.health(), "a sound install has no problems"
        vk.STARTUP_PROBLEMS.append("Probe startup problem Zz.")
        try:
            h = vk.health()
            assert "Probe startup problem Zz." in h["note"], h
        finally:
            vk.STARTUP_PROBLEMS.remove("Probe startup problem Zz.")


def test_powershell_helper_is_bounded_and_creates_roll_back():
    """_run_powershell (Start Menu shortcuts) had no timeout, inherited the
    server's stdin (the MCP pipe) and turned a failure into a bare
    CalledProcessError. Now: stdin is empty, a hang is stopped with a plain
    sentence, a failure says what failed with PowerShell's stderr tail — and
    a create whose shortcut fails is undone (no half-made automation that a
    retry calls 'already exists'), while a replace puts the old one back."""
    _raises(lambda: vk._run_powershell("[Console]::Error.WriteLine('boom here'); exit 3",
                                       what="Making a probe"),
            "Making a probe failed", "exit code 3", "boom here", exc=vk.VoiceKitError)
    _raises(lambda: vk._run_powershell("Start-Sleep -Seconds 20", what="A slow probe",
                                       timeout_s=3),
            "A slow probe didn't finish within 3 s", exc=vk.VoiceKitError)
    assert vk._run_powershell("exit 2", check=False).returncode == 2
    r = vk._run_powershell("[Console]::In.ReadToEnd().Length", timeout_s=20)
    assert r.stdout.strip() == "0", "stdin is empty, never the server's own"

    def broken(*a, **k):
        raise vk.VoiceKitError("Creating the Start Menu shortcut 'x.lnk' failed (PowerShell "
                               "exit code 1): access denied")

    def loop_breaks(link, *a, **k):         # makes the plain entry, fails on the loop one
        if Path(link).name.startswith("loop "):
            broken()
        Path(link).write_bytes(b"lnk")
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d:
        sm = d / "startmenu"
        # The error says what was undone, so nobody takes it for saved.
        with _patched(make_shortcut=broken):
            _raises(lambda: vk.create_launch_macro("Lnk Fail Zz", opens="notepad.exe"),
                    "Start Menu shortcut", "Nothing was kept", exc=vk.VoiceKitError)
            assert not vk._macro_file("LnkFailZz").exists()
        with _patched(make_shortcut=loop_breaks):
            _raises(lambda: vk.create_workflow("Lnk Flow Zz", [("wait", "100", "", "")]),
                    "Start Menu shortcut", "Nothing was kept", exc=vk.VoiceKitError)
        assert not vk._steps_file("LnkFlowZz").exists() and not vk._macro_file("LnkFlowZz").exists()
        assert not (sm / "Lnk Flow Zz.lnk").exists(), "the shortcut this call made is removed"
        with _patched(make_shortcut=lambda link, *a, **k: Path(link).write_bytes(b"lnk")):
            vk.create_workflow("Lnk Flow Zz", [("wait", "100", "", "")])
        old = vk._steps_file("LnkFlowZz").read_bytes()
        with _patched(make_shortcut=broken):
            _raises(lambda: vk.create_workflow("Lnk Flow Zz", [("wait", "200", "", "")]),
                    "Start Menu shortcut", "The previous version was put back",
                    exc=vk.VoiceKitError)
        assert vk._steps_file("LnkFlowZz").read_bytes() == old, "a replace puts the old one back"
        assert (sm / "Lnk Flow Zz.lnk").exists() and (sm / "loop Lnk Flow Zz.lnk").exists(), \
            "shortcuts it didn't make are kept"


def test_health_reports_only_current_state():
    """health() rides on every response, so stale state there is noise that
    reads as current: last_error only when this master generation hit it (with
    its age), safe mode from the flag file alone, and a refused reload
    forgotten once a master has started since."""
    orig = (vk.voicekit_running, vk._LAST_RELOAD_ERROR, vk._LAST_RELOAD_ERROR_AT)
    with _sandbox() as d:
        vk.voicekit_running = lambda: True
        try:
            ini = d / "logs" / "master-status.ini"

            def status(**kv):
                body = "[Master]\r\n" + "".join(f"{k}={v}\r\n" for k, v in kv.items())
                ini.write_bytes(b"\xff\xfe" + body.encode("utf-16-le"))   # IniWrite's form

            status(pid=1, started="20260901120000", heartbeat="20260901120000",
                   last_error="old boom", last_error_at="20260801000000", safe_mode=1)
            h = vk.health()
            assert "last_error" not in h, "an error from an earlier master is not news"
            assert "safe_mode" not in h, "safe mode is the flag file, not a stale ini value"

            status(pid=1, started="20260901120000", heartbeat="20260901120000",
                   last_error="new boom", last_error_at="20260901130000")
            (d / "logs" / "safe-mode.flag").write_text("x", encoding="utf-8")
            h = vk.health()
            assert h.get("last_error") == "new boom" and "last_error_age_s" in h, h
            assert h.get("safe_mode") is True

            vk._LAST_RELOAD_ERROR, vk._LAST_RELOAD_ERROR_AT = "refused x", "20260901110000"
            assert "last reload was refused" not in vk.health().get("note", ""), \
                "a master started after the refusal clears it"
            vk._LAST_RELOAD_ERROR, vk._LAST_RELOAD_ERROR_AT = "refused y", "20260901130000"
            assert "last reload was refused" in vk.health().get("note", "")
        finally:
            vk.voicekit_running, vk._LAST_RELOAD_ERROR, vk._LAST_RELOAD_ERROR_AT = orig


def test_health_caches_the_fallback_process_scan():
    """When the status file can't answer (no master has run yet, a master
    died, a stale heartbeat after sleep) health() fell back to a PowerShell
    CIM scan on EVERY reply (~1.2 s each). health() now reuses that answer
    for _HEALTH_SCAN_TTL_S; voicekit_running (reload decisions) stays live."""
    scans = []

    def scan(*a, **k):
        scans.append(1)
        return False
    vk._HEALTH_SCAN_CACHE.clear()
    with _sandbox(), _patched(_master_alive=lambda: None, _ahk_script_running=scan):
        for _ in range(5):
            assert vk.health()["master_running"] is False
        assert len(scans) == 1, f"five health() calls scanned {len(scans)} times"
        vk.voicekit_running()
        vk.voicekit_running()
        assert len(scans) == 3, "voicekit_running never uses the cache"
        with _patched(_HEALTH_SCAN_TTL_S=0.0):
            vk.health()
        assert len(scans) == 4, "an expired answer is scanned again"
    with _sandbox(), _patched(_master_alive=lambda: None, _ahk_script_running=scan):
        vk.health()
        assert len(scans) == 5, "another install root never reuses this one's answer"
    vk._HEALTH_SCAN_CACHE.clear()


def test_a_failed_process_scan_is_never_read_as_not_running():
    """A process scan that timed out (or PowerShell failed) returned
    [], read as "nothing running": run_automation would launch Workflow
    Studio over an open session (#SingleInstance Force: unsaved recorded
    steps lost), a reload was skipped and a second loop could cut a running
    one short. A failed scan is now a _FailedScan, and every caller that
    decides on it takes the safe answer."""
    def timed_out(*a, **k):
        raise subprocess.TimeoutExpired("powershell", 1)
    with _patched_attr(vk.subprocess, "run", timed_out):
        rows = vk._cim_processes()
    assert rows == [] and vk._scan_failed(rows), "failed, and still an empty list for display"
    assert not vk._scan_failed([]), "nothing matched is not a failure"
    failed = lambda where="", timeout_s=None: vk._FailedScan()      # noqa: E731
    vk._HEALTH_SCAN_CACHE.clear()
    with _sandbox(reload=None) as d, _patched(_cim_processes=failed, _master_alive=lambda: None):
        assert vk._scan_failed(vk._ahk_processes()) and vk._scan_failed(vk._body_processes())
        assert vk._ahk_script_running("VoiceKit.ahk") is None
        assert vk.voicekit_running() is None, "unknown, not 'not running'"
        h = vk.health()
        assert h["master_running"] is None and "Couldn't tell whether VoiceKit is running" in \
            h["note"] and "isn't running" not in h["note"], h
        assert not vk._HEALTH_SCAN_CACHE, "a failed scan is never cached"
        # Reload: unknown reloads (the launcher load-checks first) instead of
        # leaving a running master on the old code.
        launched = []
        with _patched(_wait_for_last_launcher=lambda: None,
                      master_preflight=lambda reasons=None: (True, [], ""),
                      _launch_master=lambda target: launched.append(target)):
            assert vk.reload_voicekit() == "reloaded" and launched, launched
        # The Studio guard refuses rather than launch over a session.
        (d / "macros" / "WorkflowStudio.ahk").write_text("#Requires AutoHotkey v2.0\n",
                                                         encoding="utf-8")

        def no_launch(*a, **k):
            raise AssertionError("must not launch the Studio on an unknown answer")
        with _patched(_launch_and_report=no_launch):
            _raises(lambda: vk.run_automation("Workflow Studio"),
                    "Couldn't check whether Workflow Studio is already open", exc=vk.VoiceKitError)
        assert vk._loop_running() is None
        _raises(vk._refuse_if_loop_running, "Couldn't check whether a loop is already running",
                exc=vk.VoiceKitError)
        _raises(vk.list_running, "Couldn't list the running modules", exc=vk.VoiceKitError)
    vk._HEALTH_SCAN_CACHE.clear()


def test_text_reader_never_raises_on_a_bad_byte():
    """_decode_any (writer and privacy) decoded strictly after a BOM: one bad
    byte in a BOM'd lib\\_Common.ahk made server_instructions() raise (the
    server then started with no instructions), and a UTF-16 status file read
    mid-rewrite (odd length) dropped the health block."""
    for dec in (vk._decode_any, pv._decode_any):
        assert dec(b"\xef\xbb\xbfab\xffcd") == "ab�cd"
        assert dec(b"\xff\xfe" + "ok".encode("utf-16-le") + b"x").startswith("ok")
        assert dec(b"plain \xe9") == "plain \xe9", "no BOM, not UTF-8: ANSI as before"
    with _sandbox() as d:
        common = d / "lib" / "_Common.ahk"
        raw = common.read_bytes()
        if not raw.startswith(b"\xef\xbb\xbf"):
            raw = b"\xef\xbb\xbf" + raw
        common.write_bytes(raw + b"\n; stray byte \xff here\n")
        text = vk.server_instructions()
        assert text and "AutoHotkey v2" in text, text[:200]
        st = d / "logs" / "master-status.ini"
        st.write_bytes(b"\xff\xfe" + "[Master]\r\npid=1\r\n".encode("utf-16-le") + b"\x00\xd8")
        assert vk.read_master_status().get("pid") == "1"
        assert "master_running" in vk.health()


def test_write_back_paths_refuse_bytes_that_are_not_text():
    """With the lenient decoder, a read-modify-write saved U+FFFD
    over a byte it couldn't decode — the quarantine rewrote a BOM'd
    _index.ahk holding 'caf\\xe9' as 'caf\\xef\\xbf\\xbd' for good. Paths that
    write the text back (the quarantine and its undo, line removals from
    the bridge map / Snippets / index, macro and module splices) now read
    strictly and refuse, naming the file, with its bytes untouched; reads
    that only show text stay lenient."""
    bad = b"\xef\xbb\xbf; caf\xe9 notes\n"
    with _sandbox() as d:
        idx = d / "hotkeys" / "_index.ahk"
        idx.write_bytes(bad + b'#Include "%A_ScriptDir%\\hotkeys\\ProbeZz.ahk"\n'
                              b'; #Include "%A_ScriptDir%\\hotkeys\\GoneZz.ahk"\n')
        before = idx.read_bytes()
        for fn in (lambda: vk._comment_out_include("hotkeys\\ProbeZz.ahk", "parked"),
                   lambda: vk._uncomment_include("hotkeys\\GoneZz.ahk"),
                   lambda: vk._remove_matching_lines(idx, lambda ln: "ProbeZz" in ln)):
            _raises(fn, "_index.ahk", "aren't valid text", "wasn't changed", exc=vk.VoiceKitError)
            assert idx.read_bytes() == before, "the file keeps its bytes"
        assert "caf�" in vk._read_text_any(idx), "a read that only shows text stays lenient"
        macro = d / "macros" / "ByteProbeZz.ahk"
        macro.write_bytes(b"\xef\xbb\xbf#Requires AutoHotkey v2.0\n; caf\xe9\nx := 1\n")
        mb = macro.read_bytes()
        _raises(lambda: vk.edit_macro("Byte Probe Zz", "x := 1", "x := 2"), "ByteProbeZz.ahk",
                "aren't valid text", exc=vk.VoiceKitError)
        assert macro.read_bytes() == mb
        # No BOM and not UTF-8 is ANSI, as before: read, never refused.
        ansi = d / "bridge-map.txt"
        ansi.write_bytes(b"; caf\xe9\nCtrl+Alt+Shift+K|probe|hotkeys\\ProbeZz.ahk|2026-01-01\n")
        assert vk._remove_matching_lines(ansi, lambda ln: "ProbeZz" in ln) == 1
        assert "caf\xe9" in vk._read_text_strict(ansi)


def test_process_matching_is_scoped_to_this_tree():
    """A body running under ANOTHER VoiceKit tree (the installed copy, a test
    root) must not be listed — or stopped — as this tree's."""
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        bodies = Path(a) / "hotkeys" / "bodies"
        bodies.mkdir(parents=True)
        probe = bodies / "ScopeProbeZz.body.ahk"
        probe.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\nSleep(30000)\nExitApp\n",
                         encoding="utf-8")
        orig_root = vk.REPO_ROOT
        p = subprocess.Popen([vk.AHK_EXE, "/ErrorStdOut", str(probe)])
        try:
            vk.REPO_ROOT = Path(a)
            deadline = time.monotonic() + 15
            seen = False
            while time.monotonic() < deadline and not seen:
                seen = any(e["base"] == "ScopeProbeZz" for e in vk._body_processes())
            assert seen, "its own tree must see it"
            vk.REPO_ROOT = Path(b)
            assert not any(e["base"] == "ScopeProbeZz" for e in vk._body_processes()), \
                "another tree must not"
            assert not vk._ahk_script_running("VoiceKit.ahk"), \
                "a master is only 'running' when it is THIS tree's"
        finally:
            vk.REPO_ROOT = orig_root
            p.kill()
            p.wait(timeout=10)


def test_used_bridge_keys_match_ahk():
    """ONE rule for "is this bridge key taken", implemented twice: Python
    _used_bridge_keys (allocator, get_bridge_map's free list, a key= request)
    and AHK BridgeFreeKeys (New Automation's key dropdown, Home's Hotkey
    button). The two used to disagree — the allocator missed a hand-padded
    'Ctrl+Alt+Shift+B | ...' line, get_bridge_map ignored commented-out
    lines — so one key could be handed out twice. Both run on the same
    tricky map here and must return the same free list."""
    fixture = "\r\n".join([
        "; VoiceKit bridge map - mentions Ctrl+Alt+Shift+E (reserved anyway)",
        "Ctrl+Alt+Shift+A|Alpha|hotkeys\\Alpha.ahk|2026-01-01",
        "Ctrl+Alt+Shift+B | Padded | hotkeys\\Padded.ahk | 2026-01-02",
        "; Ctrl+Alt+Shift+D|Parked|hotkeys\\Parked.ahk|2026-01-03",
        ";Ctrl+Alt+Shift+F  |  Parked padded | hotkeys\\PP.ahk",
        "\t  Ctrl+Alt+Shift+G|Indented|hotkeys\\G.ahk|",
        "ctrl+alt+shift+j|lower|hotkeys\\Lower.ahk|",
        "Ctrl+Alt+Shift+[|Bracket|hotkeys\\Bracket.ahk|",
        "Ctrl+Alt+Shift+;|Semi|hotkeys\\Semi.ahk|",
        "Ctrl+Alt+Shift+\\|Backslash|hotkeys\\Bs.ahk|",
        "note: the old combo was Ctrl+Alt+Shift+K|, see above",
        "Ctrl+Alt+Shift+LongName|Not a key|hotkeys\\Long.ahk|",
        "Ctrl+Alt+Shift+M",
        "Ctrl+Alt+Shift+ 5 |space before the key|hotkeys\\Five.ahk|",
        ""])
    with _sandbox() as d:
        mapfile = d / "bridge-map.txt"
        mapfile.write_bytes(b"\xef\xbb\xbf" + fixture.encode("utf-8"))
        used = vk._used_bridge_keys()
        assert used == set("ABDFGJ[;\\KM5"), sorted(used)
        py_free = "".join(vk.get_bridge_map()["free_keys"])
        assert vk.allocate_bridge_key() == py_free[0] == "L", \
            "the allocator must skip every used key, padded and commented ones included"

        script, out = d / "freekeys.ahk", d / "freekeys.txt"
        # The SANDBOX copy of _Common: its uncaught-error logger writes beside
        # itself, so a failure here can never land in the user's errors.log.
        script.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
            f'#Include "{d / "lib" / "_Common.ahk"}"\n'
            's := ""\nfor k in BridgeFreeKeys(A_Args[1])\n    s .= k\n'
            'FileAppend(s, A_Args[2], "UTF-8")\nExitApp(0)\n', encoding="utf-8")
        r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script), str(mapfile), str(out)],
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        ahk_free = out.read_text(encoding="utf-8-sig")
        assert ahk_free == py_free, f"free keys drifted:\n  AHK   : {ahk_free}\n  Python: {py_free}"

        # A requested key held only by a COMMENTED line is taken too.
        try:
            vk.create_hotkey_module("Dee Probe Zz", 'TrayTip("x")', key="D")
            assert False, "a key held by a commented-out line must be refused"
        except vk.VoiceKitError as e:
            assert "already taken" in str(e), e
    assert vk.get_bridge_map()["reserved_keys"] == list(vk.RESERVED_BRIDGE_KEYS)
    assert not set(vk.RESERVED_BRIDGE_KEYS) & set(vk.BRIDGE_POOL)


_SEED_INC_S = '#Include "%A_ScriptDir%\\hotkeys\\Snippets.ahk"'
_SEED_INC_W = '#Include "%A_ScriptDir%\\hotkeys\\Ship.hotkey.ahk"'
_SEED_REC_W = "Ctrl+Alt+Shift+W|open ship|hotkeys\\Ship.hotkey.ahk|2026-01-01"
# Each case: the live files before the run (None = missing). The defaults and
# the shipped module are the same for every case.
_SEED_CASES = {
    "fresh": (None, None, None),
    "upgrade": ("; manifest\n" + _SEED_INC_S + "\n" + '#Include "%A_ScriptDir%\\hotkeys\\Mine.ahk"',
                "; map\nCtrl+Alt+Shift+A|mine|hotkeys\\Mine.ahk|2026-02-02\n",
                "; my snippets only\n"),
    "commented": ("; manifest\n" + _SEED_INC_S + "\n; " + _SEED_INC_W + "    parked by me\n",
                  "; map\n; " + _SEED_REC_W + "\n", None),
    "rekeyed": ("; manifest\n" + _SEED_INC_S + "\n" + _SEED_INC_W + "\n",
                "; map\nCtrl+Alt+Shift+Q|open ship|hotkeys\\Ship.hotkey.ahk|2026-03-03\n", None),
    "key_taken": ("; manifest\n" + _SEED_INC_S + "\n",
                  "; map\nCtrl+Alt+Shift+W|other|hotkeys\\Other.ahk|2026-04-04\n", None),
    "crlf": ("; manifest\r\n" + _SEED_INC_S + "\r\n", "; map\r\n", None),
}
_SEED_LIVE = ("hotkeys/_index.ahk", "bridge-map.txt", "hotkeys/Snippets.ahk")


def _seed_fixture(d: Path, live: tuple) -> None:
    (d / "hotkeys").mkdir(exist_ok=True)
    put = lambda rel, text: (d / rel).write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    put("hotkeys/_index.default.ahk", "; manifest\n" + _SEED_INC_S + "\n\n" + _SEED_INC_W + "\n")
    put("bridge-map.default.txt", "; map\n" + _SEED_REC_W + "\n")
    put("hotkeys/Snippets.default.ahk", "; snippets\n:*:/d::x\n")
    put("hotkeys/Ship.hotkey.ahk", "; shipped companion\n")
    for rel, text in zip(_SEED_LIVE, live):
        if text is not None:
            put(rel, text)


def test_seed_user_files_matches_ahk():
    """The live per-user files (hotkeys\\_index.ahk, bridge-map.txt,
    hotkeys\\Snippets.ahk) are gitignored and made from their shipped
    *.default copies, with newly shipped lines merged in — by AHK
    SeedUserFiles on every master start and by Python seed_user_files before
    an MCP reload. Two implementations of one rule: run both on identical
    sandboxes, case by case, and require identical files and reports."""
    for name, live in _SEED_CASES.items():
        with _sandbox() as d:
            ahk_root = d / "ahk"
            ahk_root.mkdir()
            _seed_fixture(ahk_root, live)
            py_root = d / "py"
            py_root.mkdir()
            _seed_fixture(py_root, live)
            out = d / "seed.txt"
            _run_common_probe(
                d,
                "r := SeedUserFiles(A_Args[1])\n"
                's := JoinList(r.created, ",") "`n" JoinList(r.merged, ",") "`n" (r.indexChanged ? 1 : 0)\n'
                'FileAppend(s, A_Args[2], "UTF-8-RAW")',
                str(ahk_root), str(out))
            ahk_created, ahk_merged, ahk_changed = out.read_text(encoding="utf-8").split("\n")
            with _patched(REPO_ROOT=py_root):
                r = vk.seed_user_files()
            assert ahk_created == ",".join(r["created"]), (name, ahk_created, r["created"])
            assert ahk_merged == ",".join(r["merged"]), (name, ahk_merged, r["merged"])
            assert ahk_changed == ("1" if r["index_changed"] else "0"), (name, ahk_changed, r)
            for rel in _SEED_LIVE:
                a, p = (ahk_root / rel).read_bytes(), (py_root / rel).read_bytes()
                assert a == p, f"{name}: {rel} drifted:\n  AHK   : {a!r}\n  Python: {p!r}"
            idx = (py_root / "hotkeys/_index.ahk").read_bytes().decode("utf-8-sig")   # CRLF kept
            bm = (py_root / "bridge-map.txt").read_text(encoding="utf-8-sig")
            if name in ("fresh", "upgrade", "crlf"):
                assert idx.count("Ship.hotkey.ahk") == 1 and bm.count("Ship.hotkey.ahk") == 1, (name, idx, bm)
            if name == "upgrade":
                assert 'Mine.ahk"\n' + _SEED_INC_W in idx, idx
                assert (py_root / "hotkeys/Snippets.ahk").read_text(
                    encoding="utf-8-sig") == "; my snippets only\n", "Snippets.ahk is never merged"
            if name in ("commented", "rekeyed"):
                assert not r["merged"], (name, r)
            if name == "key_taken":
                assert "Ship.hotkey.ahk" not in idx, "a hotkey whose key is taken must be held back"
            if name == "crlf":
                assert _SEED_INC_S + "\r\n" + _SEED_INC_W + "\r\n" in idx, repr(idx)
            with _patched(REPO_ROOT=py_root):
                again = vk.seed_user_files()
            assert not again["created"] and not again["merged"], (name, again)


def test_live_files_seed_on_first_use_and_defaults_start():
    """A fresh clone has no live per-user files. The writer's path accessors
    make a missing one from its default on first use, the listing never
    shows a *.default file as a module, and — the build's promise — a tree
    holding only the shipped defaults starts: VoiceKit.ahk load-checks with
    the manifest seeded from hotkeys\\_index.default.ahk, which wires the
    RecordMySteps companion and nothing that doesn't ship (ToggleTimer is an
    example now, so key A is free on a new install)."""
    real_idx = (REAL_ROOT / "hotkeys" / "_index.default.ahk").read_text(encoding="utf-8-sig")
    real_map = (REAL_ROOT / "bridge-map.default.txt").read_text(encoding="utf-8-sig")
    assert "RecordMySteps.hotkey.ahk" in real_idx and "RecordMySteps.hotkey.ahk" in real_map
    assert "ToggleTimer" not in real_idx + real_map, "ToggleTimer moved to templates\\examples"
    for rel in vk.index_modules.__globals__["_INCLUDE_RE"].findall(real_idx):
        assert (REAL_ROOT / rel.replace("\\", "/")).exists(), f"default manifest includes missing {rel}"
    with _sandbox(libs=("_Common.ahk", "Theme.ahk")) as d:
        for rel in ("hotkeys/_index.default.ahk", "bridge-map.default.txt",
                    "hotkeys/Snippets.default.ahk", "hotkeys/RecordMySteps.hotkey.ahk", "VoiceKit.ahk"):
            shutil.copyfile(REAL_ROOT / rel, d / rel)
        assert not (d / "bridge-map.txt").exists()
        assert vk._bridge_map_file().exists(), "the accessor must seed a missing live file"
        assert (d / "bridge-map.txt").read_bytes() == (d / "bridge-map.default.txt").read_bytes()
        vk._bridge_map_file()                       # already there: no second seed, no second line
        created_log = (d / "logs" / "created.log").read_text(encoding="utf-8-sig")
        assert created_log.count("seeded | bridge-map.txt | created from its shipped default") == 1, \
            f"a first-use seed is logged like AHK SeedUserFilesLogged, once:\n{created_log}"
        assert vk.index_modules()["active"] == ["hotkeys\\Snippets.ahk",
                                                "hotkeys\\RecordMySteps.hotkey.ahk"], vk.index_modules()
        assert vk._snippets_file().exists()
        names = [_lbase(e) for e in vk.list_automations()["hotkey_modules"]]
        assert not any(n.lower().endswith(".default") for n in names), names
        ok, err = vk.validate_ahk(str(d / "VoiceKit.ahk"))
        assert ok, f"a tree of shipped defaults must start:\n{err}"
        assert vk.allocate_bridge_key() == "A", "key A is free on a new install"


def test_log_cap_matches_ahk():
    """logs\\errors.log and logs\\created.log are capped the way the engine
    caps workflow-runs.log: past the cap the oldest half goes, cut at a line
    boundary. created.log has two writers (AHK Log, Python log), so the two
    trims must agree byte for byte — run both on one oversized log (a small
    cap stands in for the real 1 MB) and compare."""
    lines = "".join(f"2026-09-30 10:{i:02d} | line {i} with some text — ünïcode\n"
                    for i in range(60))
    with _sandbox() as d:
        a, p = d / "ahk.log", d / "py.log"
        for f in (a, p):
            f.write_bytes(b"\xef\xbb\xbf" + lines.encode("utf-8"))
        _run_common_probe(d, "LogTrimIfOver(A_Args[1], 1000)", str(a))
        assert vk._log_trim_if_over(p, 1000)
        assert a.read_bytes() == p.read_bytes(), "the AHK and Python log trims drifted"
        kept = p.read_text(encoding="utf-8-sig")
        assert kept and lines.endswith(kept) and kept.startswith("2026-"), \
            "the newest half must survive, starting at a whole line"
        assert len(kept) < len(lines) * 0.6
        # Under the cap nothing is touched.
        before = p.read_bytes()
        assert not vk._log_trim_if_over(p, 10 ** 6) and p.read_bytes() == before
        # Crash-safe: the kept half is written beside the log and moved over
        # it, never delete-then-append. A log held open without delete-
        # sharing (Python's open() shares none) refuses the move — both
        # trims must then leave it byte-for-byte as it was, temp file gone.
        for f in (a, p):
            f.write_bytes(b"\xef\xbb\xbf" + lines.encode("utf-8"))
        full = p.read_bytes()
        with open(a, "rb"), open(p, "rb"):
            _run_common_probe(d, "LogTrimIfOver(A_Args[1], 1000)", str(a))
            assert not vk._log_trim_if_over(p, 1000)
        assert a.read_bytes() == full and p.read_bytes() == full, \
            "a refused trim must leave the log whole"
        assert not list(d.glob("*.tmp-*")), f"temp files left: {list(d.glob('*.tmp-*'))}"
    assert vk.LOG_CAP_BYTES == 1048576


def test_every_tool_is_in_the_readme():
    """mcp\\README.md is the tool list a human reads before wiring the server
    into a client — and its security section is the only place the
    immediate-effect tools are called out. It had drifted to 18 of 29 tools
    (the audit, 2026-09-29). Every @mcp.tool function name must appear in it,
    backticked; parsed from server.py's source, so this runs without fastmcp."""
    import ast
    src = (REAL_ROOT / "mcp" / "server.py").read_text(encoding="utf-8")
    tools = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(target, ast.Attribute) and target.attr == "tool" \
                        and isinstance(target.value, ast.Name) and target.value.id == "mcp":
                    tools.append(node.name)
    assert len(tools) >= 29, f"found only {len(tools)} @mcp.tool functions — parser drift?"
    readme = (REAL_ROOT / "mcp" / "README.md").read_text(encoding="utf-8")
    missing = [t for t in tools if f"`{t}`" not in readme]
    assert not missing, f"mcp\\README.md doesn't document: {', '.join(missing)}"
    sec = readme[readme.index("## Security"):]
    for t in ("run_ahk_snippet", "stop_module", "update_macro", "edit_macro",
              "edit_hotkey_module", "update_hotkey_module", "run_automation", "press_hotkey",
              "run_process", "stop_job", "enable_module"):
        assert f"`{t}`" in sec, f"the security section must name immediate-effect tool {t}"


def test_tool_list_stays_small():
    """tools/list is what every session pays for before its first call (97 K
    characters before the descriptions moved into read_reference guides).
    Pinned: the total of description + input schema over all tools, a cap
    per tool, no outputSchema, and annotations on every tool."""
    import asyncio
    server = _server_or_none()
    if server is None:
        return
    from fastmcp import Client
    # About 10% above the sizes measured 2026-11-27 (30,966 description +
    # schema; 36,013 as listed, annotations included; create_workflow 4,871).
    TOTAL_CAP = 34_100
    WIRE_CAP = 39_600
    TOOL_CAP = {"create_workflow": 5_350}
    DEFAULT_CAP = 2_800

    async def listing():
        async with Client(server.mcp) as c:
            return await c.list_tools()

    tools = asyncio.run(listing())
    sizes = {t.name: len(t.description or "") + len(json.dumps(t.inputSchema)) for t in tools}
    total = sum(sizes.values())
    assert total < TOTAL_CAP, f"tools/list grew to {total} characters (cap {TOTAL_CAP})"
    wire = sum(len(json.dumps(t.model_dump(exclude_none=True, by_alias=True))) for t in tools)
    assert wire < WIRE_CAP, f"tools/list as sent grew to {wire} characters (cap {WIRE_CAP})"
    assert not [t.name for t in tools if t.meta], "no tool carries fastmcp's empty _meta"
    # The text repeated across tools is said once and named in a few words.
    blob = json.dumps([t.model_dump(exclude_none=True, by_alias=True) for t in tools])
    assert blob.count("Capped at") <= 8 and "a larger value is clamped" not in blob
    assert blob.count("refused unless the user allowed it") == 0
    over = {n: s for n, s in sizes.items() if s > TOOL_CAP.get(n, DEFAULT_CAP)}
    assert not over, f"over their cap: {over}"
    assert not [t.name for t in tools if t.outputSchema], "no tool advertises an outputSchema"
    assert all(t.annotations is not None for t in tools), "every tool carries annotations"
    reveal = next(t for t in tools if t.name == "reveal")
    assert not reveal.annotations.readOnlyHint, "reveal keeps the host's permission prompt"


def test_tool_descriptions_keep_first_call_safety_facts():
    """The short descriptions still carry what a caller must know BEFORE its
    first call, without reading a guide: what a dry run really does, how a
    test run answers dialogs, that a loop runs until the user stops it, where
    an included module writes, how to read a batch's outcome, which step
    timeouts are capped, what the UIA fingerprint is for, that a real run's
    failure leaves a popup, and where VoiceKit's health is."""
    import asyncio
    server = _server_or_none()
    if server is None:
        return
    from fastmcp import Client

    async def listing():
        async with Client(server.mcp) as c:
            return await c.list_tools()

    tools = {t.name: json.dumps(t.model_dump(exclude_none=True, by_alias=True)) for t in
             asyncio.run(listing())}
    want = {
        "run_automation": ("PostMessage/SendMessage", "own COM/DllCall", "VkDryRun()",
                           "answers its default button", "file pickers are cancelled",
                           "repeats until the user stops it", "Ctrl+Alt+Shift+X",
                           "popup on the user's screen", "the macro's own folder",
                           "exit_code is not success"),
        "run_ahk_snippet": ("its globals start unset", "A_ScriptDir",
                            "read_reference('modules')"),
        "run_workflow_batch": ("never exit_code", "finished: false", "asks_on_screen"),
        "create_workflow": ("module and waitfile at most 3600",),
        "dump_uia_tree": ("fingerprint", "not the walk"),
        "server_info": ("health", "quarantined", "hotkeys or snippets stopped working"),
        "list_automations": ("health",),
    }
    for tool, phrases in want.items():
        for p in phrases:
            assert p in tools[tool], f"{tool}'s description must say {p!r}"


def test_create_replies_carry_what_the_next_step_needs():
    """A create reply
    carries the phrase once, the hash for a first edit and what a run will
    ask for — no Start Menu or stub paths, no step count echoed back, no
    fixed 'live now' note. create_workflow says its inputs (a {{Custmer}}
    typo shows up there at once) and, when there are any, its passwords;
    a new hotkey module's voice_pairing is the steps the user must do."""
    with _sandbox(libs=tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))) as d, \
            _patched(make_shortcut=lambda *a, **k: None):
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        got = vk.create_workflow("Typo Probe Zz", [
            ("ask", "Customer", "", ""), ("ask", "Portal password", "", ""),
            ("text", "Dear {{Custmer}}", "", "")])
        assert got == {"voice_phrase": "open Typo Probe Zz",
                       "inputs": ["Customer", "Portal password", "Custmer"],
                       "secret_inputs": ["Portal password"]}, got
        plain = vk.create_workflow("Plain Probe Zz", [("wait", "100", "", "")])
        assert plain == {"voice_phrase": "open Plain Probe Zz", "inputs": []}, plain

        mac = vk.create_launch_macro("Smith Notes Zz", opens="notepad.exe")
        assert mac == {"voice_phrase": "open Smith Notes Zz",
                       "source_sha256": vk.read_macro_source("Smith Notes Zz")["source_sha256"]}, mac
        ai = vk.create_ai_action("Zebra Fix Zz", "Fix the grammar.")
        assert set(ai) == {"voice_phrase", "source_sha256", "note"} and \
            "OpenRouter" in ai["note"], ai
        # update_ai_prompt: the replaced prompt is the undo, and nothing else.
        assert vk.update_ai_prompt("Zebra Fix Zz", "Fix the spelling.") == \
            {"previous_prompt": "Fix the grammar."}
        long_prompt = "Rewrite it. " * 400
        vk.update_ai_prompt("Zebra Fix Zz", long_prompt)
        big = vk.update_ai_prompt("Zebra Fix Zz", "Short again.")
        assert "previous_prompt" not in big and \
            big["previous_prompt_length"] == len(long_prompt.strip()), big

        mod = vk.create_hotkey_module("James Key Zz", 'TrayTip("x")')
        steps = mod["voice_pairing"]
        assert steps[0].startswith('Say "show voice shortcuts"') and \
            steps[1] == "When I say: James Key Zz" and \
            steps[2] == f"Action: press keys Ctrl + Alt + Shift + {mod['bridge_key'][-1]}", steps
        assert sum(len(s) for s in steps) < 300, steps
        blob = json.dumps([got, plain, mac, ai, mod])
        assert str(d).replace("\\", "\\\\") not in blob and ".lnk" not in blob, blob
        snip = vk.create_snippet("/zzsig", "Best, Smith")
        assert snip == {"abbrev": "/zzsig", "reload_status": "not_running",
                        "note": snip.get("note")} and "isn't running" in snip["note"], snip
        (d / "startmenu" / "Plain Probe Zz.lnk").write_bytes(b"x")   # make_shortcut is stubbed
        gone = vk.delete_automation("Plain Probe Zz", "workflow")
        assert "workflows\\PlainProbeZz.steps.txt" in gone["removed"] and \
            "macros\\PlainProbeZz.ahk" in gone["removed"] and \
            "Start Menu: Plain Probe Zz.lnk" in gone["removed"], gone


def test_create_workflow_rollback_restores_the_previous_workflow():
    """A replace whose stub fails its load check (a lib file mid-edit is
    enough) used to DELETE the workflow it was replacing. Now both files go
    back to their exact previous bytes — also when the check itself raises —
    and a brand-new workflow leaves nothing behind."""
    def failing(*a, **k):
        return False, "boom (simulated load failure)"

    def raising(*a, **k):
        raise RuntimeError("simulated: AutoHotkey went away")

    with _sandbox() as d, _patched(make_shortcut=lambda *a, **k: None,
                                   validate_ahk=lambda *a, **k: (True, "")):
        first = vk.create_workflow("Roll Probe Zz", [("wait", "100", "", "")])
        assert "replaced" not in first and "reload_status" not in first, first
        steps, stub = d / "workflows" / "RollProbeZz.steps.txt", d / "macros" / "RollProbeZz.ahk"
        # Hand-touched bytes (CRLF, no BOM): the restore must be byte-exact.
        steps.write_bytes(b"; mine\r\nwait|250||\r\n")
        before = (steps.read_bytes(), stub.read_bytes())
        for bad in (failing, raising):
            vk.validate_ahk = bad
            try:
                vk.create_workflow("Roll Probe Zz", [("wait", "999", "", "")])
                assert False, "a failed load check must fail the create"
            except (vk.VoiceKitError, RuntimeError) as e:
                assert "boom" in str(e) or "went away" in str(e), e
            assert (steps.read_bytes(), stub.read_bytes()) == before, \
                f"the replaced workflow must come back byte for byte ({bad.__name__})"
        vk.validate_ahk = failing
        try:
            vk.create_workflow("Fresh Probe Zz", [("wait", "100", "", "")])
            assert False
        except vk.VoiceKitError:
            pass
        assert not (d / "workflows" / "FreshProbeZz.steps.txt").exists()
        assert not (d / "macros" / "FreshProbeZz.ahk").exists()

        # VoiceKit's own tool names are refused, whatever the case.
        (d / "macros" / "WorkflowStudio.ahk").write_text("; the Studio\n", encoding="utf-8")
        for nm in ("Workflow Studio", "workflow studio"):
            try:
                vk.create_workflow(nm, [("wait", "100", "", "")])
                assert False, "a tool name must be refused"
            except vk.VoiceKitError as e:
                assert "VoiceKit's own tools" in str(e), e


def test_create_workflow_owns_every_step_guard():
    """The MCP schema's to_abc used to be the only place some rules lived
    (click needs a name or a position, a drag needs four numbers, a move
    needs a position), so the directly imported writer let a malformed step
    through. Every guard is the writer's now, and names its step."""
    ok = ("wait", "100", "", "")
    cases = [
        (("run", "", "", ""), "needs a target"),
        (("focus", "", "x.exe", ""), "needs a window"),
        (("text", "", "", ""), "something to type"),
        (("keys", "", "", ""), "something to send"),
        (("click", "ahk_exe x.exe", "", ""), "element name"),
        (("click", "ahk_exe x.exe", "", "12;40"), "'x,y'"),
        (("hover", "", "Menu", ""), "needs a window"),
        (("drag", "ahk_exe x.exe", "", "1,2,3"), "x1,y1,x2,y2"),
        (("move", "ahk_exe x.exe", "middle", ""), "needs a position"),
        (("if", "ahk_exe x.exe", "", "clipboardchanged"), "only works on a waitfor"),
        (("capture", "", "echo hi", ""), "needs a name"),
        (("capture", "{{Inv}}", "echo hi", ""), "without braces"),
        (("capture", "Inv", "  ", ""), "needs a command"),
        (("capture", "Inv", "echo hi", "0"), "positive number"),
        (("capture", "Inv", "echo hi", "abc"), "positive number"),
        (("capture", "Inv", "echo hi", "-5"), "positive number"),
        (("capture", "Inv", "echo hi", "nan"), "positive number"),
        (("fill", "", "Amount", "1"), "needs a window"),
        (("fill", "w", "", "1"), "has no label"),
        (("fill", "w", "#3", "1"), "has no label"),
        (("fill", "w", "Amount#0", "1"), "'#0'"),
        (("fill", "w", "Amount", None), "needs a value"),
        (("fill", "w", "Amount"), "needs a value"),
        (("fill", "w", "Amount", "two\nlines"), "line break"),
        (("fill", "w", "Amount", "cr\rhere"), "line break"),
        (("fill", "w", 'after "Deductions" > Insurance', "1"), "double quotes"),
        (("fill", "w", 'after "Insurance', "1"), "never closes"),
        (("fill", "w", 'after "  "', "1"), "empty after"),
        (("fill", "w", 'after "Deductions" >', "1"), "ends with '>'"),
        (("fill", "w", 'after "say "hi""', "1"), "unexpected text"),
        (("fill", "w", 'after "Insurance"#0', "1"), "'#0'"),
    ]
    for step, why in cases:
        try:
            vk.create_workflow("Guard Probe Zz", [ok, step])
            assert False, f"must refuse {step}"
        except vk.VoiceKitError as e:
            assert str(e).startswith("Step 2:") and why in str(e), (step, str(e))
    # ...and the well-formed versions pass the guards (then stop at the
    # sandbox's missing lib — any error but a step error is fine here).
    with _sandbox(), _patched(make_shortcut=lambda *a, **k: None,
                              validate_ahk=lambda *a, **k: (True, "")):
        got = vk.create_workflow("Guard Probe Zz", [
            ok, ("click", "ahk_exe x.exe", "", "12,40"), ("drag", "w", "", "1,2,3,4"),
            ("move", "w", "max", ""), ("text", " ", "", ""), ("hover", "w", "Menu", ""),
            ("capture", "Inv", "echo hi", ""), ("capture", "Inv2", "echo {{Inv}}", "1.5"),
            ("fill", "w", "Amount#2", "{{Inv2}}"), ("fill", "w", "Memo", ""),
            ("fill", "w", 'after "Deductions" > "Insurance"#2', "{{Inv}}")])
        # Every {{Name}} is defined by a capture step, so a run asks nothing.
        assert got["inputs"] == [] and "step_count" not in got, got


def test_isolated_create_load_checks_the_body():
    """create_hotkey_module(isolate=True) used to check only the launcher, so
    a body that can never load (here: assigning to _Common's Log function)
    came back 'live now' and failed later as a dialog in a process nobody
    watched. The body is checked too, and a failed check changes nothing."""
    with _sandbox() as d:
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        idx0, map0 = (d / "hotkeys" / "_index.ahk").read_bytes(), (d / "bridge-map.txt").read_bytes()
        try:
            vk.create_hotkey_module("Body Probe Zz", 'LOG := "x"')
            assert False, "a body that can't load must be refused"
        except vk.VoiceKitError as e:
            assert "steps failed to load" in str(e), e
        assert not (d / "hotkeys" / "BodyProbeZz.ahk").exists()
        assert not (d / vk._body_rel("BodyProbeZz")).exists()
        assert (d / "hotkeys" / "_index.ahk").read_bytes() == idx0
        assert (d / "bridge-map.txt").read_bytes() == map0

        vk.create_hotkey_module("Body Probe Zz", 'TrayTip("fine")')
        files = (d / "hotkeys" / "BodyProbeZz.ahk", d / vk._body_rel("BodyProbeZz"))
        before = [f.read_bytes() for f in files]
        try:
            vk.create_hotkey_module("Body Probe Zz", 'LOG := "x"')
            assert False
        except vk.VoiceKitError:
            pass
        assert [f.read_bytes() for f in files] == before, "a failed replace changes nothing"
        assert not vk._module_backup_file("BodyProbeZz").exists() and \
            not vk._version_files("module-backups", "BodyProbeZz"), \
            "a failed replace banks nothing"


def test_inprocess_clash_is_rolled_back_not_reported_live():
    """An in-process module loads fine ON ITS OWN and still breaks the master
    — a hotkey or function another loaded file also defines only clashes
    when VoiceKit.ahk compiles everything together. The reload's preflight
    parks it; the response used to say 'live now' anyway. Now the write is
    rolled back and the call fails with the load error. Runs the REAL
    reload (preflight included) against a sandbox master; only the final
    launch is stubbed."""
    launches: list = []
    with _sandbox(reload=None) as d, _patched(voicekit_running=lambda: True,
                                              _launch_master=launches.append):
        (d / "lib" / "fakecommon.ahk").write_text(
            "ClashNotifyZz(msg) {\n    return msg\n}\n", encoding="utf-8")
        (d / "VoiceKit.ahk").write_text(
            "#Requires AutoHotkey v2.0\n"
            '#Include "%A_ScriptDir%\\lib\\fakecommon.ahk"\n'
            '#Include "%A_ScriptDir%\\hotkeys\\_index.ahk"\n', encoding="utf-8")
        (d / "hotkeys" / "Other.ahk").write_text("^!+a:: {\n}\n", encoding="utf-8")
        (d / "hotkeys" / "_index.ahk").write_text(
            "#Requires AutoHotkey v2.0\n"
            '#Include "%A_ScriptDir%\\hotkeys\\Other.ahk"\n', encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")

        # (1) Brand new, and its allocated key A duplicates Other.ahk's
        #     unregistered hotkey: nothing may be kept.
        try:
            vk.create_hotkey_module("Clash Probe Zz", 'MsgBox("x")', isolate=False)
            assert False, "a module the master can't load must not be reported live"
        except vk.VoiceKitError as e:
            assert "wouldn't load with it" in str(e) and "nothing was kept" in str(e), e
        assert not (d / "hotkeys" / "ClashProbeZz.ahk").exists()
        assert "ClashProbeZz" not in (d / "hotkeys" / "_index.ahk").read_text(encoding="utf-8-sig")
        assert "ClashProbeZz" not in (d / "bridge-map.txt").read_text(encoding="utf-8-sig")

        # (2) A working module updated into a function clash: the previous
        #     bytes come back and it is switched back on.
        made = vk.create_hotkey_module("Clash Upd Zz", 'MsgBox("ok")', isolate=False, key="Q")
        assert made["reload_status"] == "reloaded", made
        mod = d / "hotkeys" / "ClashUpdZz.ahk"
        before = mod.read_bytes()
        src = vk.read_hotkey_module("Clash Upd Zz")["body"]
        try:
            vk.update_hotkey_module("Clash Upd Zz",
                                    src + "\nClashNotifyZz(msg) {\n    return msg\n}\n")
            assert False, "an update that clashes must be rolled back"
        except vk.VoiceKitError as e:
            assert "wouldn't load with it" in str(e) and "put back" in str(e), e
        assert mod.read_bytes() == before, "the previous version must come back byte for byte"
        assert "hotkeys\\ClashUpdZz.ahk" in vk.index_modules()["active"], \
            "a module that was live before must be switched back on"
        assert not vk._module_backup_file("ClashUpdZz").exists() and \
            not vk._version_files("module-backups", "ClashUpdZz"), "a rolled-back update banks nothing"
        assert vk.validate_ahk(str(d / "VoiceKit.ahk"))[0], "the sandbox master must load again"


def test_back_to_back_reloads_wait_for_the_launcher():
    """A rolled-back clash reloads twice within a fraction of a second. The
    second VoiceKitLauncher.ahk used to start while the first was still
    load-checking — and with no #SingleInstance directive (v2's default is
    Prompt) it sat on an 'already running, replace it?' modal on the user's
    desktop, holding up the reload the rollback depended on. Now a reload
    waits for the previous launcher, and the launcher says Off anyway. Runs
    REAL launchers (against a sandbox master that exits at once)."""
    assert re.search(r"(?im)^#SingleInstance\s+Off\b",
                     (REAL_ROOT / "VoiceKitLauncher.ahk").read_text(encoding="utf-8-sig")), \
        "the launcher must not default to #SingleInstance Prompt"

    # (1) The contract, with the process stubbed: the previous handle is
    #     waited on (bounded) BEFORE the next launch.
    events: list = []

    class FakeProc:
        def __init__(self, n):
            self.n = n

        def wait(self, timeout=None):
            events.append(("wait", self.n, timeout))

    def fake_launch(target):
        events.append(("launch", len([e for e in events if e[0] == "launch"]) + 1))
        return FakeProc(events[-1][1])

    with _sandbox(reload=None, libs=None) as d, \
            _patched(voicekit_running=lambda: True, _launch_master=fake_launch,
                     master_preflight=lambda reasons=None: (True, [], ""), _LAST_LAUNCH=None):
        (d / "VoiceKitLauncher.ahk").write_text("; stub\n", encoding="utf-8")
        assert vk.reload_voicekit() == "reloaded"
        assert vk.reload_voicekit() == "reloaded"
        assert events == [("launch", 1), ("wait", 1, vk.LAUNCHER_WAIT_S), ("launch", 2)], events

    # (2) For real: two launchers back to back; each must have exited
    #     before the next starts, and none may be left behind (a Prompt
    #     modal is exactly what would be left behind).
    real_launch = vk._launch_master
    procs: list = []

    def launch_and_check(target):
        assert all(p.poll() is not None for p in procs), \
            "the previous launcher must have exited before the next launch"
        p = real_launch(target)
        procs.append(p)
        return p

    with _sandbox(reload=None) as d, \
            _patched(voicekit_running=lambda: True, _launch_master=launch_and_check,
                     _LAST_LAUNCH=None):
        shutil.copyfile(REAL_ROOT / "VoiceKitLauncher.ahk", d / "VoiceKitLauncher.ahk")
        (d / "VoiceKit.ahk").write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Force\n"
            '#Include "%A_ScriptDir%\\hotkeys\\_index.ahk"\nExitApp(0)\n', encoding="utf-8")
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n",
                                                   encoding="utf-8")
        try:
            assert vk.reload_voicekit() == "reloaded"
            assert vk.reload_voicekit() == "reloaded"
            assert len(procs) == 2
            procs[-1].wait(timeout=vk.LAUNCHER_WAIT_S)
            assert [p.returncode for p in procs] == [0, 0], [p.returncode for p in procs]
            left = [p for p in vk._ahk_processes() if str(d).lower() in p["cmd"].lower()]
            assert not left, f"nothing from the sandbox may still be running: {left}"
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
            for p in vk._ahk_processes():         # the sandbox master, should it linger
                if str(d).lower() in p["cmd"].lower():
                    subprocess.run(["taskkill", "/f", "/pid", str(p["pid"])],
                                   capture_output=True)


def test_rollback_reload_that_parks_again_is_not_reported_live():
    """When the rollback's own reload parks the RESTORED version too, the
    clash is with some other file — the error must say the module is off,
    not 'VoiceKit reloaded with it'."""
    with _sandbox() as d:
        rel = "hotkeys\\Mod.ahk"
        mod = d / "hotkeys" / "Mod.ahk"
        mod.write_text("old\n", encoding="utf-8")
        (d / "hotkeys" / "_index.ahk").write_text(
            f'; #Include "%A_ScriptDir%\\{rel}"\n', encoding="utf-8")
        snap = vk._FileSnapshot(mod)
        mod.write_text("new\n", encoding="utf-8")
        vk._LAST_PARKED.clear()
        vk._LAST_PARKED[rel.lower()] = "clash"

        def reload_parks_again():
            vk._LAST_PARKED[rel.lower()] = "clash again"
            return "reloaded"
        vk.reload_voicekit = reload_parks_again     # _sandbox restores it
        try:
            vk._undo_if_parked(rel, snap, was_parked=False)
            assert False, "must raise"
        except vk.VoiceKitError as e:
            assert "turned off" in str(e) and "reloaded with it" not in str(e), e
        assert mod.read_text(encoding="utf-8") == "old\n"
        vk._LAST_PARKED.clear()


def test_stop_module_reports_a_process_it_cannot_reach():
    """A body pid that won't open for SYNCHRONIZE|TERMINATE (e.g. running
    elevated) but is still alive used to count as 'already gone': the flag
    was deleted before the body could see it and stopped=True came back.
    Simulated by denying OpenProcess for that pid only."""
    with _sandbox() as d:
        (d / "hotkeys" / "Probe.ahk").write_text("; stub\n", encoding="utf-8")
        probe = d / "sleeper.ahk"
        probe.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                         'DllCall("Sleep", "UInt", 30000)\n', encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, str(probe)])
        real_k = vk._kernel32

        class Denying:
            def __init__(self):
                self._k = real_k()

            def __getattr__(self, name):
                return getattr(self._k, name)

            def OpenProcess(self, access, inherit, pid):
                if pid == p.pid and access & vk._PROCESS_TERMINATE:
                    import ctypes
                    ctypes.set_last_error(vk._ERROR_ACCESS_DENIED)   # what Windows says
                    return None
                return self._k.OpenProcess(access, inherit, pid)
        try:
            with _patched(_body_processes=lambda: [{"base": "Probe", "pid": p.pid,
                                                    "started": ""}],
                          _kernel32=Denying):
                t0 = time.perf_counter()
                r = vk.stop_module("Probe", 1)
                took = time.perf_counter() - t0
            assert r["stopped"] is False and r["still_running"] == [p.pid], r
            assert took >= 0.9, f"the grace period must still be waited out ({took:.2f} s)"
            assert not vk._body_stop_file("Probe").exists(), "the flag is cleaned up"
            assert p.poll() is None, "an unreachable pid is reported, not somehow ended"
            assert r.get("could_not_open") == [p.pid], r

            # Refused EVERY open (access denied, not "no such pid"): not
            # observable at all, so only the scan speaks for it — and it must
            # never read as gone, let alone as a graceful stop.
            import ctypes

            class Blind(Denying):
                def OpenProcess(self, access, inherit, pid):
                    if pid == p.pid:
                        ctypes.set_last_error(vk._ERROR_ACCESS_DENIED)
                        return None
                    return self._k.OpenProcess(access, inherit, pid)
            with _patched(_body_processes=lambda: [{"base": "Probe", "pid": p.pid,
                                                    "started": ""}],
                          _kernel32=Blind):
                r = vk.stop_module("Probe", 1)
            assert r["stopped"] is False and r["still_running"] == [p.pid], r
            assert "could not open process" in r["note"], r
            assert p.poll() is None
        finally:
            p.kill()
            p.wait(timeout=10)

        # An unreachable pid that goes away during the grace period stopped —
        # but this server couldn't watch it, so it is never called graceful.
        quick = d / "quick.ahk"
        quick.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                         'DllCall("Sleep", "UInt", 1500)\n', encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, str(quick)])
        try:
            with _patched(_body_processes=lambda: [{"base": "Probe", "pid": p.pid,
                                                    "started": ""}],
                          _kernel32=Denying):
                r = vk.stop_module("Probe", 10)
            assert r["stopped"] is True and r["how"] == "exited", r
            assert "could not open process" in r["note"] and r["could_not_open"] == [p.pid], r
        finally:
            p.kill()
            p.wait(timeout=10)


def test_update_combo_check_is_a_real_hotkey_definition():
    """update_hotkey_module's 'must still define ^!+<key>' guard was a bare
    substring test: Send("^!+b"), a comment about the old binding and
    ^!+backspace:: all passed it, silently stranding the Voice Access pairing."""
    yes = ["^!+b:: {\n}", "!+^B::MsgBox(1)", "~$^!+b::", "  +^!b ::",
           'Hotkey("^!+b", Go)', "x := 1\nHotkey('~^+!b', Go, 'On')"]
    no = ['Send("^!+b")', "; ^!+b:: was the old binding", "^!+backspace::",
          '; Hotkey("^!+b", Go)', 'x := 1 ; Hotkey("^!+b", Go)',
          "/*\n^!+b::\n*/", "^!b::", "^!+c::", 's := "^!+b::"']
    for code in yes:
        assert vk._defines_combo(code, "B"), code
    for code in no:
        assert not vk._defines_combo(code, "B"), code
    assert vk._defines_combo("^!+[:: {\n}", "[") and vk._defines_combo("^!+;::", ";")


def test_rollbacks_and_backups_are_byte_exact():
    """A failed edit used to 'roll back' by re-writing a decoded snapshot, so
    a CRLF or BOM-less file came back re-encoded while the error said nothing
    changed; a load check that RAISED skipped the rollback entirely; and the
    banked backup was re-encoded too. All three are byte-exact now."""
    raw = b'#Requires AutoHotkey v2.0\r\nTrayTip("one")\r\nTrayTip("two")\r\n'
    with _sandbox() as d:
        mac = d / "macros" / "BytesProbeZz.ahk"
        mac.write_bytes(raw)
        try:
            vk.edit_macro("Bytes Probe Zz", 'TrayTip("one")', 'TrayTip("one"')
            assert False
        except vk.VoiceKitError as e:
            assert "nothing was written" in str(e), e
        assert mac.read_bytes() == raw, "a failed edit must leave the exact bytes"

        def raising(*a, **k):
            raise RuntimeError("simulated: load check blew up")
        with _patched(validate_ahk=raising):
            for call in (lambda: vk.update_macro("Bytes Probe Zz", 'TrayTip("x")'),
                         lambda: vk.edit_macro("Bytes Probe Zz", 'TrayTip("two")', 'TrayTip("2")')):
                try:
                    call()
                    assert False
                except RuntimeError:
                    pass
                assert mac.read_bytes() == raw, "a raising load check must still roll back"

        got = vk.update_macro("Bytes Probe Zz", '#Requires AutoHotkey v2.0\nTrayTip("new")\n')
        assert vk._version_files("macro-backups", "BytesProbeZz")[0][2].read_bytes() == raw, \
            "the banked version must be the raw previous bytes"
        assert vk.read_macro_source("Bytes Probe Zz", previous=True)["source"] == \
            raw.decode("utf-8")


def test_batch_refuses_while_a_loop_runs_and_uses_its_own_file():
    """LoopRunner is #SingleInstance Force, so a second batch (an agent
    retrying after finished=False was enough) killed the running one, and
    both shared logs\\mcp-batch.csv. Now: refused while any loop runs,
    naming it; a per-run batch file; and an all-blank row is refused."""
    with _sandbox() as d:
        (d / "workflows" / "BatchProbeZz.steps.txt").write_text(
            "; probe\nask|Name||\ntext|{{Name}}||\n", encoding="utf-8")
        legacy = d / "logs" / "mcp-batch.csv"
        legacy.write_text("Name\r\nold\r\n", encoding="utf-8")
        loop_row = [{"pid": 4242, "started": "",
                     "cmd": f'"{vk.AHK_EXE}" "{d}\\lib\\LoopRunner.ahk" OtherFlowZz'}]
        with _patched(_ahk_processes=lambda: loop_row):
            for call in (lambda: vk.run_workflow_batch("Batch Probe Zz", [{"Name": "a"}]),
                         lambda: vk.run_automation("loop Batch Probe Zz")):
                try:
                    call()
                    assert False, "a loop launch must be refused while one runs"
                except vk.VoiceKitError as e:
                    assert "already running" in str(e) and "Other Flow Zz" in str(e), e
            assert legacy.exists(), "a refused batch must not touch anything"
        # Another tree's loop is not ours to protect.
        other = [{"pid": 4242, "started": "",
                  "cmd": f'"{vk.AHK_EXE}" "C:\\Elsewhere\\lib\\LoopRunner.ahk" X'}]
        launched: list = []

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=(), **_run):
            launched.append(cmd)
            return {"launched": launched_as, "file": file, "finished": False, "note": ""}
        with _patched(_ahk_processes=lambda: other, _launch_and_report=fake_launch):
            try:
                vk.run_workflow_batch("Batch Probe Zz", [{"Name": "a"}, {"name": "  "}])
                assert False, "an all-blank row must be refused"
            except vk.VoiceKitError as e:
                assert "Row 2 has no values" in str(e), e
            got = vk.run_workflow_batch("loop Batch Probe Zz", [{"Name": "a, b"}, {"NAME": "c"}])
        assert got["rows"] == 2, got
        batch = Path(launched[-1][3])
        assert re.fullmatch(r"mcp-batch-\d{14}-\d+\.csv", batch.name), batch.name
        assert batch.read_bytes() == b'\xef\xbb\xbfName\r\n"a, b"\r\nc\r\n', batch.read_bytes()
        assert not legacy.exists(), "an earlier batch file is cleared once no loop runs"


def test_run_automation_passes_args_and_cwd():
    """run_automation(args=[...]) (WP5): arguments reach the script as its
    A_Args verbatim (an argv list — spaces and & need no quoting), the launch
    runs in the macro's own folder like its voice shortcut, and a WORKFLOW's
    arguments stand in for the File Explorer selection — {{selected_file}} /
    {{selected_files}} resolve to them, so a selected-file workflow can be
    tested on a fixture with Explorer never consulted. Refusals happen before
    anything launches. Nothing here touches the desktop: the workflows only
    `run` (and `capture` the output of) throwaway AHK probes that record their
    own arguments — the Extract-Invoice shape, args -> capture -> a later step."""
    libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=libs) as d:
        # 1. a raw script: argv verbatim, cwd = macros\ (what its .lnk sets)
        vk.create_launch_macro("Args Probe Zz", ahk_body=(
            's := A_WorkingDir "`n"\nfor a in A_Args\n    s .= a "`n"\n'
            'FileAppend(s, A_ScriptDir "\\..\\logs\\args-probe.txt", "UTF-8")\n'))
        args = [r"C:\Some Folder\Invoice & Co.pdf", "plain", "two words"]
        r = vk.run_automation("Args Probe Zz", wait_seconds=20, args=args)
        assert r.get("finished") and r.get("exit_code") == 0, r
        lines = (d / "logs" / "args-probe.txt").read_text(encoding="utf-8-sig").splitlines()
        assert lines[0].lower() == str(d / "macros").lower(), f"cwd was {lines[0]}"
        assert lines[1:] == args, lines

        # 2. a workflow: its args ARE the selection
        fx = d / "fixtures"
        fx.mkdir()
        f1, f2 = fx / "Invoice & Co 2025.pdf", fx / "b.pdf"
        f1.write_text("x", encoding="utf-8")
        f2.write_text("y", encoding="utf-8")
        probe = d / "logs" / "sel-probe.ahk"
        seen = d / "logs" / "sel-probe.txt"
        probe.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
            "s := A_Args.Length\nfor a in A_Args\n    s .= \"|\" a\n"
            "FileAppend(s \"`n\", A_ScriptDir \"\\sel-probe.txt\", \"UTF-8\")\n",
            encoding="utf-8")
        cmd = f'"{vk.AHK_EXE}" "{probe}" '
        vk.create_workflow("Sel One Zz", [("run", cmd + '"{{selected_file}}"', "", "")])
        vk.create_workflow("Sel Many Zz", [("run", cmd + "{{selected_files}}", "", "")])

        def probe_lines(n):
            deadline = time.time() + 15
            while time.time() < deadline:
                if seen.exists():
                    got = seen.read_text(encoding="utf-8-sig").splitlines()
                    if len(got) >= n:
                        return got
                time.sleep(0.2)
            return seen.read_text(encoding="utf-8-sig").splitlines() if seen.exists() else []

        # the %TEMP% form a response shows is accepted as the path
        tmp = tempfile.gettempdir().rstrip("\\")
        f1_arg = str(f1)
        if f1_arg.lower().startswith(tmp.lower() + "\\"):
            f1_arg = "%TEMP%" + f1_arg[len(tmp):]
        r = vk.run_automation("Sel One Zz", wait_seconds=30, args=[f1_arg])
        assert r.get("ok") is True and r["run"]["outcome"] == "ok", r
        assert [Path(a) for a in r["args"]] == [f1.resolve()], r["args"]
        got = probe_lines(1)
        assert got and got[0].lower() == f"1|{f1.resolve()}".lower(), got
        r = vk.run_automation("Sel Many Zz", wait_seconds=30, args=[str(f1), str(f2)])
        assert r.get("ok") is True and r["run"]["outcome"] == "ok", r
        got = probe_lines(2)
        assert len(got) >= 2 and got[1].lower() == \
            f"2|{f1.resolve()}|{f2.resolve()}".lower(), got

        # 2b. the Extract-Invoice shape (WP4): args -> {{selected_file}} -> a capture
        # command (bare placeholder: it arrives quoted, spaces and & intact) ->
        # its printed output -> a later step. set/capture/run only: nothing
        # touches the desktop.
        echo = d / "logs" / "echo-probe.ahk"
        echo.write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
            "FileAppend(\"got:\" A_Args.Length \":\" A_Args[1], \"*\", \"UTF-8\")\n",
            encoding="utf-8")
        vk.create_workflow("Sel Cap Zz", [
            ("capture", "Got", f'"{vk.AHK_EXE}" "{echo}" {{{{selected_file}}}}', "20"),
            ("run", cmd + '"{{Got}}"', "", "")])
        r = vk.run_automation("Sel Cap Zz", wait_seconds=30, args=[str(f1)])
        assert r.get("ok") is True and r["run"]["outcome"] == "ok", r
        got = probe_lines(3)
        assert len(got) >= 3 and got[2].lower() == f"1|got:1:{f1.resolve()}".lower(), got

        # (A FAILING capture is pinned by tests\engine-capture-selftest.ahk, in
        # quiet mode: through run_automation the stub would pop its failure
        # MsgBox on the user's desktop and sit there.)

        # 3. refusals — all before anything launches
        launched: list = []

        def fake_launch(*a, **k):
            launched.append(a)
            return {"finished": False}
        (d / "macros" / "WorkflowStudio.ahk").write_text("; dummy\n", encoding="utf-8")
        refusals = [
            (lambda: vk.run_automation("Sel One Zz", args=[str(fx / "missing.pdf")]),
             "isn't an existing file"),
            (lambda: vk.run_automation("Sel One Zz", args=["b.pdf"]), "full path"),
            # singular + 2 files: the engine would refuse with a desktop popup
            (lambda: vk.run_automation("Sel One Zz", args=[str(f1), str(f2)]),
             "exactly one file"),
            (lambda: vk.run_automation("Workflow Studio", args=[str(f1)]),
             "doesn't take arguments"),
            (lambda: vk.run_automation("loop Sel One Zz", args=[str(f1)]),
             "doesn't take arguments"),
            (lambda: vk.run_automation("Args Probe Zz", args=str(f1)), "list of strings"),
            (lambda: vk.run_automation("Args Probe Zz", args=["a\nb"]), "line break"),
        ]
        with _patched(_launch_and_report=fake_launch, _ahk_script_running=lambda *a, **k: False,
                      _ahk_processes=lambda: []):
            for call, why in refusals:
                try:
                    call()
                    assert False, f"must refuse: {why}"
                except vk.VoiceKitError as e:
                    assert why in str(e), (why, str(e))
        assert not launched, "a refused run must launch nothing"



class _DialogWatch:
    """Polls (every 50 ms, on a thread) for a VISIBLE top-level dialog
    (#32770 — MsgBox, InputBox and AutoHotkey's error dialog all are one)
    whose title contains `marker`, for as long as the with-block runs.
    `seen` lists the titles that appeared: a quiet test run must leave it
    empty."""

    def __init__(self, marker: str):
        self.marker = marker
        self.seen: list[str] = []
        self._stop = False
        self._t = None

    def _poll(self):
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(h, _l):
            if u.IsWindowVisible(h):
                cls = ctypes.create_unicode_buffer(64)
                u.GetClassNameW(h, cls, 64)
                if cls.value == "#32770":
                    title = ctypes.create_unicode_buffer(256)
                    u.GetWindowTextW(h, title, 256)
                    if self.marker in title.value and title.value not in self.seen:
                        self.seen.append(title.value)
            return True
        cb = proc(each)
        while not self._stop:
            u.EnumWindows(cb, 0)
            time.sleep(0.05)

    def __enter__(self):
        import threading
        self._t = threading.Thread(target=self._poll, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop = True
        self._t.join(5)
        return False


_TEST_LIBS = ("_Common.ahk", "TestShim.ahk")
_TEST_WF_LIBS = _TEST_LIBS + ("Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")


def test_run_automation_test_mode_is_quiet():
    """run_automation(test=True) (feedback #3): a macro's MsgBox, InputBox and
    TrayTip are recorded in `dialogs` instead of shown — no #32770 window
    appears — each answering as Enter would (YesNo -> 'Yes', seen through
    VkResult by the macro itself); VkResult values (newlines, quotes,
    numbers, Arrays, Maps) come back in order in `result`; FileAppend(x, "*")
    comes back in `stdout` (it used to crash a launched macro); AutoHotkey's
    load-time warnings come back as `warnings` instead of a dialog; and an
    uncaught error is reported as `uncaught_error`, exit 3, with no dialog
    and nothing after it run. The macro's arguments still arrive."""
    with _sandbox(libs=_TEST_LIBS) as d, _patched(RUNS_ROOT=None):
        runs = d / "runs"
        vk.RUNS_ROOT = runs
        fixture = d / "fixture & co.txt"
        fixture.write_text("x", encoding="utf-8")
        vk.create_launch_macro("Quiet Probe Zz", ahk_body=(
            'r := MsgBox("Proceed?`nLine two", "Shim Probe Zz", "YesNo Icon?")\n'
            'VkResult(r)\n'
            'VkResult("multi`nline `"q`" \\ tab`t end")\n'
            'VkResult(VkTestMode())\n'
            'VkResult([1, "two", Map("k", "v")])\n'
            'TrayTip("hello tray", "Shim Probe Zz")\n'
            'ib := InputBox("Name?", "Shim Probe Zz")\n'
            'VkResult(ib.Result "|" ib.Value)\n'
            'FileAppend("to stdout`nsecond", "*", "UTF-8")\n'
            'VkResult(A_Args.Length ? A_Args[1] : "no args")\n'
            'm := Map()\n'
            'gone := m["missing key"]\n'
            'VkResult("never")\n'))
        # Unreachable code draws a load-time warning, which AutoHotkey shows
        # as a DIALOG by default — so it goes in after create_launch_macro's
        # own load check (which would show it), straight into the file.
        mp = d / "macros" / "QuietProbeZz.ahk"
        mp.write_text(mp.read_text(encoding="utf-8-sig")
                      + "Unused() {\n    return 1\n    zz := 2\n}\n", encoding="utf-8")
        with _DialogWatch("Zz") as watch:
            r = vk.run_automation("Quiet Probe Zz", test=True, args=[str(fixture)])
        assert not watch.seen, f"a test run showed a dialog: {watch.seen}"
        # No echoes or empties: no test=True, no false timed_out, no empty killed.
        assert "test" not in r and r["exit_code"] == 3 and r["ok"] is False, r
        assert "timed_out" not in r and "killed" not in r, r
        assert r["result"] == ["Yes", 'multi\nline "q" \\ tab\t end', 1,
                               [1, "two", {"k": "v"}], "Cancel|", str(fixture)], r["result"]
        kinds = [(x["kind"], x.get("returned", "")) for x in r["dialogs"]]
        assert kinds == [("MsgBox", "Yes"), ("TrayTip", ""), ("InputBox", "Cancel")], kinds
        mb = r["dialogs"][0]
        assert mb["title"] == "Shim Probe Zz" and mb["text"] == "Proceed?\nLine two" \
            and mb["options"] == "YesNo Icon?", mb
        assert r["stdout"].rstrip("\n") == "to stdout\nsecond", repr(r["stdout"])
        assert len(r["warnings"]) == 1 and "never execute" in r["warnings"][0], r["warnings"]
        ue = r["uncaught_error"]
        assert ue["type"] == "UnsetItemError" and ue["extra"] == "missing key" \
            and isinstance(ue["line"], int) and "file" not in ue, ue
        assert r["file"].endswith("QuietProbeZz.ahk"), "the script's file is said once, at the top"
        assert "no error dialog" in r["note"], r["note"]
        assert "load_errors" not in r, r
        assert not (d / "logs" / "errors.log").exists(), \
            "a test run's error never reaches the user's errors.log"
        assert not any(runs.iterdir()), "a finished test run removes its run folder"

        # A load error comes back as text (/ErrorStdOut) — never a dialog.
        (d / "macros" / "QuietProbeZz.ahk").write_text(
            '#Requires AutoHotkey v2.0\nx := "unterminated\n', encoding="utf-8")
        with _DialogWatch("QuietProbeZz") as watch:
            r = vk.run_automation("Quiet Probe Zz", test=True)
        assert not watch.seen, watch.seen
        assert r["ok"] is False and "load_errors" in r and "didn't load" in r["note"], r


def test_run_automation_test_mode_stderr_ansi_and_handled_errors():
    """Review findings on test mode: (1) a macro's own FileAppend(x, "**")
    went into load_errors, with ok=False and 'It didn't load' after a clean
    run -- stderr is a load error only when AutoHotkey exits 2 with its
    '<file> (<line>) : ==>' text; otherwise it is `stderr`. (2) FileAppend(x,
    "*") with no encoding writes the ANSI code page and was decoded as the
    console's OEM one ('cafe' + e-acute arrived as 'caf' + Greek Theta). (3) A
    macro's own OnError handler never ran (the shim exited first), so a
    macro that handles its errors failed its test; now it runs, and the run
    goes on. (4) ToolTip returns a real window handle a macro can use."""
    with _sandbox(libs=_TEST_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_launch_macro("Stderr Probe Zz", ahk_body=(
            'FileAppend("café — ok`n", "*")\n'
            'FileAppend("diag line`n", "**")\n'
            'OnError(Handled)\n'
            'Handled(e, m) {\n'
            '    VkResult("handled " e.Extra)\n'
            '    return -1\n'
            '}\n'
            'x := Map()["k1"]\n'
            'tt := ToolTip("busy")\n'
            'WinSetTransparent(200, "ahk_id " tt)\n'
            'ToolTip()\n'
            'VkResult("done")\n'))
        with _DialogWatch("Zz") as watch:
            r = vk.run_automation("Stderr Probe Zz", test=True)
        assert not watch.seen, watch.seen
        assert r["exit_code"] == 0 and r["ok"] is True, r
        assert r["result"] == ["handled k1", "done"], r
        assert r["stdout"].rstrip("\n") == "café — ok", repr(r["stdout"])
        assert r["stderr"].rstrip("\n") == "diag line", r
        assert "load_errors" not in r and "uncaught_error" not in r, r
        assert r["note"].startswith("Finished cleanly"), r["note"]
        assert [x["kind"] for x in r["dialogs"]] == ["ToolTip"], r["dialogs"]
        # A real load error is still a load error.
        (d / "macros" / "StderrProbeZz.ahk").write_text(
            '#Requires AutoHotkey v2.0\nx := "unterminated\n', encoding="utf-8")
        r = vk.run_automation("Stderr Probe Zz", test=True)
        assert r["exit_code"] == 2 and "load_errors" in r and "stderr" not in r, r
        assert "didn't load" in r["note"], r


def test_run_automation_result_channel_without_test_mode():
    """Any run run_automation launches gets the result channel and a stdout:
    VkResult values (one with a newline) and FileAppend(x, "*") come back
    without test=True; VkTestMode() is false there. Since the run records
    (2026-12-23) a fire-and-forget launch gets the same channel — all three
    std handles given (none inherited from the server: the MCP pipe), the
    run's variables set, its result file in its record's folder — and a
    job_id that read_job reads its values and stdout from once it ends. A
    waited run that finished keeps only meta + exit: the reply carried the
    rest."""
    import types
    with _sandbox(libs=_TEST_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_launch_macro("Result Probe Zz", ahk_body=(
            'VkResult("a`nb")\nVkResult(VkTestMode())\nFileAppend("out", "*", "UTF-8")\n'
            'VkStatus("Page 3 of 7")\n'))
        r = vk.run_automation("Result Probe Zz", wait_seconds=20)
        assert r.get("finished") and r["exit_code"] == 0, r
        assert r["result"] == ["a\nb", 0] and r["stdout"] == "out", r
        assert "test" not in r and "dialogs" not in r and "job_id" not in r, r
        # The last VkStatus line is in a finished run's reply, and its record
        # keeps it once status.txt is gone (review 2026-12-23: both lost).
        assert r["status"]["text"] == "Page 3 of 7", r
        recs = vk.read_job()["jobs"]
        assert len(recs) == 1 and recs[0]["kind"] == "automation", recs
        assert recs[0]["state"] == "exited" and recs[0]["mode"] == "run", recs
        kept = sorted(p.name for p in (d / "jobs" / recs[0]["job_id"]).iterdir())
        assert kept == ["exit.json", "meta.json"], kept
        assert vk.read_job(recs[0]["job_id"])["status"]["text"] == "Page 3 of 7"
        # Status text and alert titles are capped (they were unbounded).
        vk.create_launch_macro("Long Status Zz", ahk_body=(
            's := ""\nLoop 3000\n    s .= "x"\nVkStatus(s)\nVkAlert("t", s)\nExitApp(1)\n'))
        g = vk.run_automation("Long Status Zz", wait_seconds=20)
        assert g["finished"] and g["exit_code"] == 1, g
        assert g["status"]["text"] == "x" * vk.ALERT_TEXT_CAP + " ...", len(g["status"]["text"])
        assert g["alerts"][0]["title"] == "x" * vk._DIALOG_TEXT_CAP + " ...", g["alerts"]
        launched: list = []
        real = subprocess.Popen

        def spy(cmd, **kw):
            launched.append(kw)
            return real(cmd, **kw)
        fake = types.SimpleNamespace(**{k: getattr(subprocess, k) for k in dir(subprocess)
                                        if not k.startswith("__")})
        fake.Popen = spy
        with _patched(subprocess=fake):
            r = vk.run_automation("Result Probe Zz")
        jid = r["job_id"]
        assert r["finished"] is False and "result" not in r and f"read_job('{jid}')" in r["note"], r
        kw = launched[0]
        assert kw["cwd"] == str(d / "macros") and kw["stdin"] is subprocess.DEVNULL, kw
        assert kw["stdout"] is not None and kw["stderr"] is not None, kw
        assert kw["env"]["VOICEKIT_RESULT_FILE"] == str(d / "jobs" / jid / "result.txt"), kw["env"]
        assert os.path.normcase(kw["env"]["VOICEKIT_RUN_SCRIPT"]) == \
            os.path.normcase(str(d / "macros" / "ResultProbeZz.ahk")), kw["env"]
        st = _poll(lambda: (lambda s: s if s["state"] != "running" else None)(vk.read_job(jid)))
        assert st and st["state"] == "exited" and st["exit_code"] == 0, st
        assert st["result"] == ["a\nb", 0] and st["stdout_tail"] == "out", st
        assert st["name"] == "Result Probe Zz" and "stderr_tail" not in st, st
        log = (d / "logs" / "created.log").read_text(encoding="utf-8-sig")
        assert f"| mcp run | Result Probe Zz | run | {jid}" in log, log


def test_a_run_left_on_a_dialog_says_so():
    """B1-B4 (2026-12-23): a real run whose wait ends while it sits on a box
    says so — `dialog` (title, text, kind), its VkStatus line as `status`,
    its VkAlert messages as `alerts` (shown nowhere on an MCP run) and a
    job_id — and read_job says the same while it runs; stop_job ends it. A
    workflow stuck on its failure popup carries `run` (what failed) and the
    popup with its text withheld (WfRunFail's detail is local-only)."""
    with _sandbox(libs=_TEST_WF_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_launch_macro("Dialog Probe Zz", ahk_body=(
            'VkStatus("Page 3 of 7")\nVkAlert("Smith totals checked", "Zz Alert")\n'
            'MsgBox("Smith totals", "Zz Probe Box")\n'))
        r = vk.run_automation("Dialog Probe Zz", wait_seconds=4)
        jid = r.get("job_id", "")
        try:
            assert r["finished"] is False and jid, r
            assert r["dialog"]["title"] == "Zz Probe Box" and r["dialog"]["kind"] == "message", r
            assert r["dialog"]["text"] == "Smith totals" and "pid" not in r["dialog"], r["dialog"]
            assert r["status"]["text"] == "Page 3 of 7" and "when" in r["status"], r
            assert r["alerts"] == [{"title": "Zz Alert", "text": "Smith totals checked"}], r
            assert "waiting on a dialog ('Zz Probe Box')" in r["note"], r["note"]
            assert f"stop_job('{jid}')" in r["note"] and "left running" in r["note"], r["note"]
            st = vk.read_job(jid)
            assert st["state"] == "running" and st["dialog"]["title"] == "Zz Probe Box", st
            assert st["status"]["text"] == "Page 3 of 7" and st["alerts"] == r["alerts"], st
            assert [x["job_id"] for x in vk.list_running().get("runs", [])] == [jid]
            s = vk.stop_job(jid)
            assert s["stopped"] and r["still_running"][0]["pid"] in [k["pid"] for k in s["killed"]], s
            assert not _gone_within([p["pid"] for p in r["still_running"]]), s
            st = vk.read_job(jid)
            assert st["state"] == "stopped" and "dialog" not in st, st
            assert st["status"]["text"] == "Page 3 of 7", "the record keeps how far it got"
        finally:
            for p in r.get("still_running", []):
                _reap(p["pid"])
        # A workflow on its failure popup: `run` says what failed; the text is withheld.
        vk.create_workflow("Wf Popup Zz", [("capture", "Out", "cmd /c exit 3", "10")])
        r = vk.run_automation("Wf Popup Zz", wait_seconds=6)
        try:
            assert r["finished"] is False and r["job_id"], r
            assert r["ok"] is False and r["run"]["failed_step"] == 1, r
            assert r["dialog"]["title"] == "VoiceKit workflow", r
            assert r["dialog"]["text"].startswith("(withheld"), r["dialog"]
            st = vk.read_job(r["job_id"])
            assert st["run"]["outcome"] == "failed" and st["dialog"]["text"].startswith("(withheld")
            assert vk.stop_job(r["job_id"])["stopped"]
        finally:
            for p in r.get("still_running", []):
                _reap(p["pid"])


def test_stop_job_ends_a_run_it_launched_and_nothing_else():
    """B4: stop_job on a run record ends THAT process (pid + creation time)
    and the AutoHotkey scripts it started; any other program it started is
    left running and reported (left_running). grace_s first posts WM_CLOSE
    to the script's main window, so its OnExit runs (measured here). A
    record whose pid now belongs to another process is never acted on, and
    Workflow Studio is refused."""
    import sys
    with _sandbox(libs=_TEST_LIBS) as d:
        child = d / "child.ahk"
        child.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\nPersistent\n"
                         "Sleep(60000)\n", encoding="utf-8")
        marker = d / "onexit.txt"
        py = sys.executable
        vk.create_launch_macro("Stop Probe Zz", ahk_body=(
            f'OnExit((why, *) => FileAppend(why, "{marker}"))\n'
            f'Run(\'"\' A_AhkPath \'" "{child}"\', , , &apid)\n'
            f'Run(\'"{py}" -c "import time; time.sleep(60)"\', , "Hide", &ppid)\n'
            'VkResult(apid)\nVkResult(ppid)\nSleep(60000)\n'))
        r = vk.run_automation("Stop Probe Zz")
        jid = r["job_id"]
        pids: list = []
        try:
            st = _poll(lambda: (lambda s: s if len(s.get("result", [])) == 2 else None)(
                vk.read_job(jid)), 15)
            assert st, vk.read_job(jid)
            apid, ppid = st["result"]
            pids = [st["pid"], apid, ppid]
            s = vk.stop_job(jid, grace_s=5)
            assert s["stopped"] and s.get("closed") is True, s
            assert _poll(lambda: marker.exists(), 5), "WM_CLOSE ran the macro's OnExit"
            assert marker.read_text(encoding="utf-8-sig").strip() == "Close"
            pids += [p["pid"] for p in s.get("left_running", [])]
            assert [k["pid"] for k in s["killed"]] == [apid], s
            # (a venv's python.exe starts the base python: both are left)
            left = [p["pid"] for p in s["left_running"]]
            assert ppid in left and _alive(ppid), s
            assert all(p["image"].lower() == "python.exe" for p in s["left_running"]), s
            assert not _gone_within([st["pid"], apid]), s
            rec = vk.read_job(jid)
            assert rec["state"] == "stopped" and rec["left_running"] == s["left_running"], rec
            assert vk.stop_job(jid)["stopped"] is False, "a second stop has nothing to stop"
            log = (d / "logs" / "created.log").read_text(encoding="utf-8-sig")
            assert f"| stop run | Stop Probe Zz | {jid} | closed | left {len(left)}" in log, log
        finally:
            _reap(*pids)
        # A recycled pid: the record's creation time doesn't match the live
        # process that has its pid now, so nothing is touched.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            fake = d / "jobs" / "j20260101-000000-abcd"
            fake.mkdir(parents=True)
            fake_meta = {"kind": "automation", "name": "Old Zz", "file": str(d / "macros" / "X.ahk"),
                         "pid": other.pid, "created": vk._process_created(other.pid) + 1}
            (fake / "meta.json").write_text(json.dumps(fake_meta), encoding="utf-8")
            s = vk.stop_job(fake.name)
            assert s["stopped"] is False and other.poll() is None, s
            fake_meta.update(file=str(d / "macros" / "WorkflowStudio.ahk"),
                             created=vk._process_created(other.pid))
            (fake / "meta.json").write_text(json.dumps(fake_meta), encoding="utf-8")
            _raises(lambda: vk.stop_job(fake.name), "Workflow Studio", exc=vk.VoiceKitError)
            assert other.poll() is None
        finally:
            _reap(other.pid)
            shutil.rmtree(fake, ignore_errors=True)
        # Only the run's OWN AutoHotkey scripts are ended (review 2026-12-23:
        # Home's Edit starts the Studio as Home's child, a reload from Home
        # starts the master as its child, and stopping the run killed them).
        # Fake scripts of those names, wherever they sit in the tree, are
        # left running with a reason, and what they started is not walked;
        # a loop of another workflow too; a command line that can't be read
        # is unknown, so it is left; the run's own child is ended.
        fakes = d / "fakeapps"
        fakes.mkdir()
        hold = "#Requires AutoHotkey v2.0\n#SingleInstance Off\nPersistent\nSleep(60000)\n"
        for n in ("WorkflowStudio.ahk", "VoiceKit.ahk", "Watchdog.ahk", "LoopRunner.ahk",
                  "OwnZz.ahk", "OwnUnreadZz.ahk", "GrandZz.ahk"):
            (fakes / n).write_text(hold, encoding="utf-8")
        (fakes / "VoiceKitHome.ahk").write_text(
            "#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
            f'Run(\'"\' A_AhkPath \'" "{fakes}\\GrandZz.ahk"\', , , &g)\n'
            f'FileAppend(g, "{fakes}\\grand.pid")\nPersistent\nSleep(60000)\n', encoding="utf-8")

        def runs(script, args=""):
            return (f'Run(\'"\' A_AhkPath \'" "{fakes}\\{script}"{args}\', , , &p)\n'
                    'VkResult(p)\n')
        vk.create_launch_macro("Tree Probe Zz", ahk_body=(
            runs("WorkflowStudio.ahk") + runs("VoiceKit.ahk") + runs("Watchdog.ahk")
            + runs("VoiceKitHome.ahk") + runs("LoopRunner.ahk", ' "OtherWorkflowZz"')
            + runs("OwnZz.ahk") + runs("OwnUnreadZz.ahk") + "Sleep(60000)\n"))
        r = vk.run_automation("Tree Probe Zz")
        jid = r["job_id"]
        pids = []
        try:
            st = _poll(lambda: (lambda s: s if len(s.get("result", [])) == 7 and
                                (fakes / "grand.pid").exists() else None)(vk.read_job(jid)), 20)
            assert st, vk.read_job(jid)
            studio, master, dog, home, loop, own, unread = st["result"]
            grand = int((fakes / "grand.pid").read_text(encoding="utf-8-sig"))
            pids = [st["pid"], studio, master, dog, home, loop, own, unread, grand]
            real_scan = vk._cim_processes

            def scan(*a, **kw):                  # one command line Windows didn't give
                rows = real_scan(*a, **kw)
                for row in rows:
                    if row["pid"] == unread:
                        row["cmd"] = ""
                return rows
            with _patched(_cim_processes=scan):
                s = vk.stop_job(jid)
            assert s["stopped"] and sorted(k["pid"] for k in s["killed"]) == sorted(
                [st["pid"], own]), s
            why = {p["pid"]: p.get("reason") for p in s["left_running"]}
            for p in (studio, master, dog, home):
                assert why.get(p) == vk._STOP_KEEP_VK and _alive(p), (p, s)
            assert why.get(loop) == vk._STOP_KEEP_OTHER and _alive(loop), s
            assert why.get(unread) == vk._STOP_KEEP_UNKNOWN and _alive(unread), s
            assert grand not in why and _alive(grand), "what Home started is Home's, not walked"
            assert "left_running says why" in s["note"], s["note"]
            assert not _gone_within([st["pid"], own]), s
        finally:
            _reap(*pids)
        # Another run's process is that run's (by pid + start time), and a
        # loop runner of the run's OWN workflow is the run's.
        row = {"pid": 4242, "started": "20261223100000", "cmd": f'"x.exe" "{fakes}\\OwnZz.ahk"'}
        assert vk._stop_keep_reason(row, "", {(4242, "20261223100000")}) == vk._STOP_KEEP_OTHER
        assert vk._stop_keep_reason(row, "", set()) == ""
        row["cmd"] = f'"x.exe" /ErrorStdOut=UTF-8 /include "{fakes}\\a.ahk" "{fakes}\\LoopRunner.ahk" "Mine" "" "handover"'
        assert vk._stop_keep_reason(row, "Mine", set()) == ""
        assert vk._stop_keep_reason(row, "Other", set()) == vk._STOP_KEEP_OTHER
        # A run whose own process can't be ended is never recorded 'stopped'
        # (review 2026-12-23: it said stopped: true and wrote 'stopped', so a
        # restarted server read a live run as finished).
        vk.create_launch_macro("Stuck Probe Zz", ahk_body="Sleep(60000)\n")
        r = vk.run_automation("Stuck Probe Zz")
        jid = r["job_id"]
        root = vk._JOBS[jid]["proc"].pid
        try:
            with _patched(_end_exact_process=lambda *a, **kw: False):
                s = vk.stop_job(jid)
            assert s["stopped"] is False and s["state"] == "running", s
            assert s["still_running"][0]["pid"] == root and _alive(root), s
            assert not (d / "jobs" / jid / "exit.json").exists(), "no 'stopped' over a live run"
            assert vk.read_job(jid)["state"] == "running"
            assert vk.stop_job(jid)["stopped"] is True and not _gone_within([root])
        finally:
            _reap(root)


def test_a_real_run_is_in_no_job_and_outlives_its_call():
    """A user's automation run is a plain process, never in a Windows job
    object (IsProcessInJob false — a _ProcTree would end it with the call),
    and it keeps running when the call's wait times out or the request is
    cancelled (review 2026-12-23: only the Popen arguments were checked)."""
    import ctypes

    def in_job(pid):
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        assert h, f"can't open {pid}"
        res = ctypes.c_int()
        try:
            assert k.IsProcessInJob(ctypes.c_void_p(h), None, ctypes.byref(res))
        finally:
            k.CloseHandle(ctypes.c_void_p(h))
        return bool(res.value)
    with _sandbox(libs=_TEST_LIBS):
        vk.create_launch_macro("Outlive Probe Zz", ahk_body="Sleep(60000)\n")
        # Two macros: a second start of the same one replaces the first
        # (#SingleInstance Force in the generated header).
        vk.create_launch_macro("Outlive Cancel Zz", ahk_body="Sleep(60000)\n")
        pids = []
        try:
            r = vk.run_automation("Outlive Probe Zz", wait_seconds=2)
            assert r["finished"] is False, r
            root = vk._JOBS[r["job_id"]]["proc"].pid
            pids.append(root)
            assert in_job(root) is False, "a real run is in a job object"
            assert _alive(root), "the wait timed out and it kept running"
            req = ("outlive-probe", 1)
            tok = vk.CURRENT_REQUEST.set(req)
            try:
                c = vk.run_automation("Outlive Cancel Zz")
                pids.append(vk._JOBS[c["job_id"]]["proc"].pid)
                vk.kill_request(req)
            finally:
                vk.CURRENT_REQUEST.reset(tok)
                vk.request_done(req)
            time.sleep(1)
            assert _alive(pids[1]) and in_job(pids[1]) is False, "a cancel ended a real run"
            assert _alive(pids[0]), "the timed-out run still runs"
            for j in (r["job_id"], c["job_id"]):
                assert vk.stop_job(j)["stopped"]
        finally:
            _reap(*pids)


def test_background_test_run_and_snippet_report_through_read_job():
    """B5: run_automation(test/dry_run, background=True) returns a job_id at
    once; read_job, once it has ended, returns the SAME report a foreground
    run gives (dialogs, result, ok), made once (report.json) — its logs then
    go; the lifetime ends it. background without test is refused. And
    run_ahk_snippet(background=True): Out() lines while it runs
    (output_tail), the snippet's report once it ends. C2: a generated body's
    placeholder now ends in VkFinish — logged like a MsgBox under test."""
    with _sandbox(libs=_TEST_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_launch_macro("Bg Probe Zz", ahk_body=(
            'VkStatus("half")\nMsgBox("hi", "Zz T")\nVkResult(42)\n'))
        fg = vk.run_automation("Bg Probe Zz", test=True)
        assert fg["ok"] and fg["status"]["text"] == "half", fg
        r = vk.run_automation("Bg Probe Zz", test=True, background=True)
        jid = r["job_id"]
        assert "dialogs" not in r and r["lifetime_s"] == vk.BACKGROUND_TEST_LIFETIME_S, r
        st = _poll(lambda: (lambda s: s if s["state"] != "running" else None)(vk.read_job(jid)), 30)
        assert st and st["state"] == "exited" and st["ok"] is True, st
        assert st["dialogs"] == fg["dialogs"] and st["result"] == fg["result"] == [42], (st, fg)
        folder = d / "jobs" / jid
        assert (folder / "report.json").exists() and not (folder / "test-log.txt").exists()
        again = vk.read_job(jid)
        assert again["dialogs"] == st["dialogs"], "the report reads back the same"
        _raises(lambda: vk.run_automation("Bg Probe Zz", background=True),
                "background=True is for test", exc=vk.VoiceKitError)
        # The lifetime (wait_seconds) ends a background test run.
        vk.create_launch_macro("Bg Slow Zz", ahk_body="Sleep(60000)\n")
        k = vk.run_automation("Bg Slow Zz", test=True, background=True, wait_seconds=2)
        st = _poll(lambda: (lambda s: s if s["state"] != "running" else None)(
            vk.read_job(k["job_id"])), 20)
        assert st["state"] == "killed" and st["ok"] is False and st["timed_out"] is True, st
        assert not _gone_within([k["pid"]]), st
    # A background snippet (its prelude includes Browser, UIA, Clip, ExplorerSel).
    with _sandbox(libs=("_Common.ahk", "Browser.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")) as d:
        s = vk.run_ahk_snippet('Out("a")\nSleep(2500)\nOut("b")', timeout_s=30, background=True)
        sid = s["job_id"]
        mid = _poll(lambda: (lambda x: x if "a" in x.get("output_tail", "") or
                             x["state"] != "running" else None)(vk.read_job(sid)), 10)
        assert mid, vk.read_job(sid)
        st = _poll(lambda: (lambda x: x if x["state"] != "running" else None)(vk.read_job(sid)), 20)
        assert st["output"] == "a\nb" and st["exit_code"] == 0 and "errors" not in st, st
        assert not (d / "jobs" / sid / "snippet.ahk").exists(), "its code goes with the report"
        bad = vk.run_ahk_snippet('x := 1\ny := (', background=True)
        st = _poll(lambda: (lambda x: x if x["state"] != "running" else None)(
            vk.read_job(bad["job_id"])), 20)
        assert st["exit_code"] == 2 and "snippet line" in st["errors"], st
        # Its finished report keeps included_module, as a foreground run's
        # does (review 2026-12-23: the background report dropped it).
        vk.create_launch_macro("Inc Bg Zz", ahk_body="IncBgZz() => 7\n")
        inc = vk.run_ahk_snippet("Out(IncBgZz())", background=True, include_module="Inc Bg Zz")
        assert inc.get("included_module"), inc
        st = _poll(lambda: (lambda x: x if x["state"] != "running" else None)(
            vk.read_job(inc["job_id"])), 20)
        assert st["output"] == "7" and st["included_module"] == inc["included_module"], st
        # A report is made only from a complete exit record: read in the
        # instant between the exit and the watcher's exit.json (widened here
        # past read_job's own short wait), the job is 'exiting' with no
        # report, never a cached exit_code None (review 2026-12-23).
        real_watch = vk._watch_job

        def slow_watch(jid, entry):
            time.sleep(4)
            real_watch(jid, entry)
        with _patched(_watch_job=slow_watch):
            q = vk.run_ahk_snippet('Out("quick")', background=True)
        assert _poll(lambda: vk._JOBS[q["job_id"]]["tree"].proc.poll() is not None, 10)
        st = vk.read_job(q["job_id"])
        assert st["state"] == "exiting" and st["exit_code"] is None and "output" not in st, st
        assert not (d / "jobs" / q["job_id"] / "report.json").exists()
        st = _poll(lambda: (lambda x: x if x["state"] == "exited" else None)(
            vk.read_job(q["job_id"])), 15)
        assert st and st["exit_code"] == 0 and st["output"] == "quick", st
    with _sandbox(libs=_TEST_LIBS) as d:
        # C2: the placeholder body of a module with no code ends in VkFinish.
        vk.create_hotkey_module("Zz Placeholder", isolate=True)
        body = (d / "hotkeys" / "bodies" / "ZzPlaceholder.body.ahk").read_text(encoding="utf-8-sig")
        assert "VkFinish(\"'Zz Placeholder' is wired up!" in body and "MsgBox(" not in body
        t = vk.run_automation("Zz Placeholder", test=True)
        assert t["exit_code"] == 0 and t["ok"], t
        assert t["dialogs"][0]["text"].startswith("'Zz Placeholder' is wired up"), t["dialogs"]


def test_background_job_keeps_the_pc_awake():
    """B9: a background job's watcher thread asks Windows to keep the PC
    awake (ES_CONTINUOUS | ES_SYSTEM_REQUIRED — the call returns nonzero,
    measured here) and clears it when the job ends; the start reply says so
    once. A foreground run_process and a user's automation run never hold
    it."""
    import sys
    import threading
    calls: list = []
    real = vk._set_exec_state

    def rec(flags):
        got = real(flags)
        calls.append((flags, threading.current_thread().name, got))
        return got
    with _jobs_sandbox(), _patched(_set_exec_state=rec):
        vk.run_process(sys.executable, ["-c", "pass"])
        assert calls == [], "a foreground run holds nothing"
        j = vk.run_process(sys.executable, ["-c", "import time; time.sleep(1)"], background=True)
        assert "doesn't go to sleep on its own" in j["note"], j["note"]
        assert _poll(lambda: len(calls) >= 2, 15), calls
        thread = f"voicekit-job-{j['job_id']}"
        assert [c[0] for c in calls] == [0x80000001, 0x80000000], calls
        assert all(c[1] == thread for c in calls), calls
        assert calls[0][2] != 0, "SetThreadExecutionState answered 0 (failed)"
        # The hold is the MAIN program's: released when it exits, while what
        # it left running still runs (review 2026-12-23: a leftover held the
        # PC awake for as long as it lived). A no-limit job says once that
        # the PC stays awake until it ends or stop_job.
        calls.clear()
        left = vk.run_process(sys.executable, ["-c", (
            "import subprocess, sys; subprocess.Popen([sys.executable, '-c', "
            "'import time; time.sleep(30)'])")], background=True, timeout_s=0)
        try:
            assert "until it ends or stop_job" in left["note"], left["note"]
            assert _poll(lambda: len(calls) >= 2, 15), calls
            assert [c[0] for c in calls] == [0x80000001, 0x80000000], calls
            tree = vk._JOBS[left["job_id"]]["tree"]
            assert tree.proc.poll() is not None and tree.processes(), \
                "released while the leftover still runs"
        finally:
            vk.stop_job(left["job_id"])


def test_prune_keeps_process_jobs_and_run_records_apart():
    """Run records (automation / test_run / snippet) and process jobs are
    kept apart: at most JOB_KEEP_MAX process jobs and RUN_KEEP_MAX records,
    so a session of runs never prunes a background job away."""
    with _jobs_sandbox() as root:
        def mk(name, kind):
            p = root / name
            p.mkdir()
            meta = {"pid": 0} if kind == "process" else {"pid": 0, "kind": kind}
            (p / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            (p / "exit.json").write_text(json.dumps({"state": "exited"}), encoding="utf-8")
        for i in range(3):
            mk(f"j20250101-0000{i:02d}-aaaa", "process")
        for i in range(vk.RUN_KEEP_MAX + 5):
            mk(f"j20250102-{i:06d}-bbbb", "automation" if i % 2 else "test_run")
        vk._prune_jobs()
        ids = vk._job_ids()
        procs = [j for j in ids if j.endswith("aaaa")]
        runs = [j for j in ids if j.endswith("bbbb")]
        assert len(procs) == 3 and len(runs) == vk.RUN_KEEP_MAX, (len(procs), len(runs))
        assert "j20250102-000000-bbbb" not in runs, "the oldest records go first"


def test_activity_log_names_what_happened():
    """B8: created.log says what happened in words that can't be misread —
    a macro's creation is 'macro |' (it used to be 'launch |', which read as
    'it was launched'), a delete 'deleted macro |', an edit 'hotkey edited'
    — and every change of code ends 'old12 -> new12', the first 12 hex of
    the hashes the read tools return, so one edit is told from another."""
    with _sandbox(libs=_TEST_LIBS) as d:
        vk.create_launch_macro("Log Probe Zz", ahk_body="x := 1\n")
        made = vk.create_hotkey_module("Log Key Zz", ahk_body="y := 1\n", isolate=True)
        ed = vk.edit_hotkey_module("Log Key Zz", "y := 1", "y := 2")
        again = vk.create_hotkey_module("Log Key Zz", ahk_body="y := 3\n", isolate=True)
        vk.delete_automation("Log Probe Zz", "launch_macro")
        log = (d / "logs" / "created.log").read_text(encoding="utf-8-sig")
        assert "| macro | Log Probe Zz | macros\\LogProbeZz.ahk\n" in log, log
        assert "| launch |" not in log and "| deleted macro | LogProbeZz\n" in log, log
        old, new = made["body_sha256"][:12], ed["body_sha256"][:12]
        assert f"| hotkey edited | Log Key Zz | LogKeyZz.body.ahk | {old} -> {new}\n" in log, log
        assert f"| replaced {new} -> {again['body_sha256'][:12]}\n" in log, log


def test_created_log_macro_line_matches_new_automation():
    """B8's 'macro |' line is written on two sides: New Automation's Open
    Something save path (macros\\NewAutomation.ahk, its Log(root, ...) line
    lifted and run in a child with the same values) and create_launch_macro
    (opens=...). The two lines are the same, character for character
    (review 2026-12-23: only the Python side was pinned)."""
    src = (REAL_ROOT / "macros" / "NewAutomation.ahk").read_text(encoding="utf-8-sig")
    hits = re.findall(r'^\s*(Log\(root, "macro \| ".*\))\s*$', src, re.M)
    assert len(hits) == 1, hits
    target = "https://example.com/zz"
    with _sandbox(libs=_TEST_LIBS) as d:
        vk.create_launch_macro("Log Opens Zz", opens=target)
        log = (d / "logs" / "created.log").read_text(encoding="utf-8-sig")
        py = [ln.split(" | ", 1)[1] for ln in log.splitlines() if " | macro | " in ln]
        assert len(py) == 1, log
        out = d / "ahk-line.txt"
        script = d / "logline.ahk"
        script.write_text(
            "#Requires AutoHotkey v2.0\n#NoTrayIcon\n"
            f'Log(root, text) => FileAppend(text, "{out}", "UTF-8")\n'
            f'root := "{d}", disp := "Log Opens Zz", target := "{target}"\n'
            'nm := {fileBase: "LogOpensZz", phrase: "log opens zz"}\n'
            + hits[0].strip() + "\n", encoding="utf-8")
        subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script)], timeout=30, check=True)
        assert out.read_text(encoding="utf-8-sig") == py[0], (out.read_text("utf-8-sig"), py)


def test_reload_stamps_reload_at():
    """reload_voicekit writes [Master] reload_at (yyyyMMddHHmmss) into
    logs\\master-status.ini just before it launches — as lib\\_Common.ahk's
    ReloadMasterNotify does, so the watchdog's restart line can say a
    reload was started — keeping IniWrite's UTF-16LE-with-BOM file and its
    other keys (AutoHotkey's IniRead reads the stamp back), and only when
    the file exists."""
    with _sandbox(reload=None, libs=()) as d:
        ini = d / "logs" / "master-status.ini"
        script = d / "ini.ahk"
        out = d / "ini-out.txt"
        script.write_text(
            "#Requires AutoHotkey v2.0\n#NoTrayIcon\n"
            f'IniWrite("4242", "{ini}", "Master", "pid")\n'
            f'IniWrite("x", "{ini}", "Other", "k")\n', encoding="utf-8")
        subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script)], timeout=30, check=True)
        assert ini.read_bytes().startswith(b"\xff\xfe"), "IniWrite makes it UTF-16LE"
        ino = os.stat(ini).st_ino
        launched: list = []
        with _patched(voicekit_running=lambda: True,
                      master_preflight=lambda reasons=None: (True, [], ""),
                      _launch_master=lambda target: launched.append(target)):
            assert vk.reload_voicekit() == "reloaded" and launched
        raw = ini.read_bytes()
        assert raw.startswith(b"\xff\xfe"), raw[:4]
        text = raw[2:].decode("utf-16-le")
        m = re.search(r"\[Master\]\r\npid=4242\r\nreload_at=(\d{14})\r\n", text)
        assert m and "[Other]\r\nk=x" in text, text
        # Written in place, as IniWrite writes (WritePrivateProfileStringW):
        # the same file, never a replacement that could drop a key the
        # master wrote meanwhile (review 2026-12-23).
        assert os.stat(ini).st_ino == ino, "the status file was replaced, not written in place"
        script.write_text(
            "#Requires AutoHotkey v2.0\n#NoTrayIcon\n"
            f'FileAppend(IniRead("{ini}", "Master", "reload_at", "none") "|" '
            f'IniRead("{ini}", "Master", "pid", "none"), "{out}", "UTF-8")\n', encoding="utf-8")
        subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(script)], timeout=30, check=True)
        assert out.read_text(encoding="utf-8-sig") == f"{m.group(1)}|4242"
        ini.unlink()
        with _patched(voicekit_running=lambda: True,
                      master_preflight=lambda reasons=None: (True, [], ""),
                      _launch_master=lambda target: None):
            vk.reload_voicekit()
        assert not ini.exists(), "no status file: nothing is created"
        # A UTF-8 file can't be edited in place by that call (it appends a
        # second section): it is left alone.
        ini.write_bytes(b"\xef\xbb\xbf[Master]\r\npid=1\r\n")
        assert vk._stamp_reload_at() is False
        assert ini.read_bytes() == b"\xef\xbb\xbf[Master]\r\npid=1\r\n"


def test_run_automation_test_mode_kills_the_tree_on_timeout():
    """A test run that outlives its wait is KILLED with everything it started
    (unlike a normal run, which is left running) — and the values it handed
    back before that still arrive."""
    with _sandbox(libs=_TEST_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        grand = d / "grandchild.ahk"
        grand.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\nPersistent\n"
                         "Sleep(60000)\n", encoding="utf-8")
        vk.create_launch_macro("Slow Probe Zz", ahk_body=(
            f'Run(\'"\' A_AhkPath \'" "{grand}"\', , , &gpid)\n'
            'VkResult(gpid)\nSleep(60000)\n'))
        t0 = time.time()
        r = vk.run_automation("Slow Probe Zz", test=True, wait_seconds=4)
        took = time.time() - t0
        gpid = r["result"][0] if r.get("result") else 0
        try:
            assert r["timed_out"] is True and r["ok"] is False and r["exit_code"] is None, r
            assert took < 20, f"took {took:.1f} s"
            assert isinstance(gpid, int) and gpid, r
            killed = {k["pid"] for k in r["killed"]}
            assert gpid in killed and len(killed) >= 2, r["killed"]
            assert not _gone_within([gpid]), "the grandchild must be gone"
            assert "Killed after 4 s" in r["note"], r["note"]
        finally:
            _reap(gpid)


def test_run_automation_test_mode_quiets_a_workflow():
    """A WORKFLOW under test=True: the engine's failure popup (a MsgBox) is
    suppressed like any other — its text withheld, since the engine keeps
    that text local (it can carry filled-in values) — and the run record
    still says what failed (_attach_outcome)."""
    with _sandbox(libs=_TEST_WF_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_workflow("Wf Quiet Zz", [("set", "Greeting", "hi", ""),
                                           ("capture", "Out", "cmd /c exit 3", "10")])
        with _DialogWatch("VoiceKit workflow") as watch:
            r = vk.run_automation("Wf Quiet Zz", test=True)
        assert not watch.seen, watch.seen
        assert r["ok"] is False and r["run"]["outcome"] == "failed", r
        assert r["run"]["failed_step"] == 2 and "code 3" in r["run"]["reason"], r["run"]
        assert [x["kind"] for x in r["dialogs"]] == ["MsgBox"], r["dialogs"]
        assert r["dialogs"][0]["title"] == "VoiceKit workflow"
        assert r["dialogs"][0]["text"].startswith("(withheld"), r["dialogs"]
        assert r["dialogs"][0]["returned"] == "OK" and r["exit_code"] == 0, r


def test_run_automation_test_mode_refusals():
    """What test mode can't run quietly is refused before anything launches,
    each saying why: a loop, Workflow Studio, VoiceKit's own tools, a
    workflow that asks for input (its dialog is a Gui), and a macro with a
    dialog-mode #Warn line (its warnings pop at load, before the shim)."""
    with _sandbox(libs=_TEST_WF_LIBS) as d:
        vk.create_workflow("Ask Zz", [("ask", "Customer", "", ""), ("text", "{{Customer}}", "", "")])
        vk.create_workflow("Plain Zz", [("wait", "10", "", "")])
        (d / "macros" / "WorkflowStudio.ahk").write_text("; dummy\n", encoding="utf-8")
        (d / "macros" / "AskAI.ahk").write_text("; dummy\n", encoding="utf-8")
        vk.create_launch_macro("Warn Zz", ahk_body="x := 1\n")
        src = (d / "macros" / "WarnZz.ahk").read_text(encoding="utf-8-sig")
        (d / "macros" / "WarnZz.ahk").write_text(src.replace("x := 1", "#Warn  ; strict\nx := 1"),
                                                 encoding="utf-8")
        launched: list = []

        def fake(*a, **k):
            launched.append(a)
            return {"exit_code": 0}
        with _patched(_run_bounded=fake, _launch_and_report=fake,
                      _ahk_script_running=lambda *a, **k: False, _ahk_processes=lambda: []):
            for call, why in [
                    (lambda: vk.run_automation("loop Plain Zz", test=True), "can't be test-run"),
                    (lambda: vk.run_automation("Workflow Studio", test=True), "editor window"),
                    (lambda: vk.run_automation("Ask AI", test=True), "VoiceKit's own tools"),
                    (lambda: vk.run_automation("Ask Zz", test=True), "has inputs (Customer)"),
                    (lambda: vk.run_automation("Warn Zz", test=True),
                     "has a #Warn directive (line "),
            ]:
                try:
                    call()
                    assert False, f"must refuse: {why}"
                except vk.VoiceKitError as e:
                    assert why in str(e), (why, str(e))
        assert not launched, "a refused test run must launch nothing"
    # Which #Warn lines pop a dialog (the measured rule): no mode / MsgBox do.
    assert vk._warn_dialog_line("#Warn") and vk._warn_dialog_line("  #warn VarUnset, MsgBox")
    assert vk._warn_dialog_line("#Warn All") and not vk._warn_dialog_line("; #Warn")
    assert not vk._warn_dialog_line("#Warn All, StdOut\n#Warn VarUnset, Off")
    assert not vk._warn_dialog_line("#Warn All, OutputDebug ; quiet")


def test_selection_file_changers_are_refused_over_mcp():
    """A workflow that takes the File Explorer selection AND renames or moves
    files must never be run from here on the live selection: a batch, a loop,
    its companion hotkey, and a run (test or plain) with no fixture in args
    would act on whatever the user happens to have selected. Each refusal
    points at a fixture (test=True / dry_run=True) or the user's voice — and
    never steers to run_workflow_batch; with inputs, the fixture route goes
    through a copy whose inputs are set steps. A source batch's dry run
    (it launches nothing) is a preview and allowed. A workflow whose
    selection name is its OWN value, or that only reads the selection, is
    untouched; a {{Name}} input from the wider rule feeds a batch like an
    ask label does."""
    with _sandbox(libs=_TEST_WF_LIBS) as d:
        def mk(base, *lines):
            (d / "workflows" / f"{base}.steps.txt").write_text(
                "; probe\n" + "\n".join(lines) + "\n", encoding="utf-8")
            (d / "macros" / f"{base}.ahk").write_text("; stub\n", encoding="utf-8")
        mk("RenSelZz", "renamefile|{{selected_file}}|{{Client}} W-2|")
        mk("RenFixedZz", "renamefile|{{ Selected_File }}|Fixed Name|")
        mk("MoveAllZz", "text|{{selected_files}}||", "movefile|{{Download}}|C:\\x|")
        mk("OwnSelZz", "set|selected_file|C:\\x\\a.pdf|", "renamefile|{{selected_file}}|New|")
        mk("ReadSelZz", "text|{{selected_file}}||")
        mk("AskOnlyZz", "text|{{Client}}||")
        (d / "bridge-map.txt").write_text(
            "Ctrl+Alt+Shift+F|open ren fixed zz|hotkeys\\RenFixedZz.hotkey.ahk|2026-11-10\n"
            "Ctrl+Alt+Shift+G|open read sel zz|hotkeys\\ReadSelZz.hotkey.ahk|2026-11-10\n",
            encoding="utf-8")
        fx = d / "fixture.pdf"
        fx.write_bytes(b"%PDF fixture")
        rows_csv = d / "rows.csv"
        rows_csv.write_text("Client\nSmith\n", encoding="utf-8")
        launched: list = []

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=(), **_run):
            launched.append(cmd)
            return {"launched": launched_as, "file": file, "finished": False, "note": ""}

        def fake_test(macro, argv, *a, **k):
            launched.append([str(macro), *argv])
            return {"launched": "test", "finished": False, "note": ""}
        pressed: list = []
        with _patched(_launch_and_report=fake_launch, _test_run=fake_test,
                      _ahk_processes=lambda: [], _ahk_script_running=lambda *a, **k: False,
                      _await_master_after_restart=lambda: True,
                      _run_inline_ahk=lambda code: pressed.append(code)):
            refusals = [
                (lambda: vk.run_workflow_batch("Move All Zz", [{"x": "1"}]), "a batch"),
                (lambda: vk.run_automation("loop Ren Fixed Zz"), "a loop started from here"),
                (lambda: vk.run_automation("loop Ren Fixed Zz", test=True), "a loop started from here"),
                (lambda: vk.run_automation("loop Ren Fixed Zz", args=[str(fx)]),
                 "a loop started from here"),
                (lambda: vk.run_automation("Ren Fixed Zz", test=True), "a test run without args"),
                (lambda: vk.run_automation("Ren Fixed Zz"), "a run started from here without args"),
                (lambda: vk.run_automation("Ren Fixed Zz", wait_seconds=5),
                 "a run started from here without args"),
                (lambda: vk.press_hotkey("Ren Fixed Zz"),
                 "pressing its hotkey (Ctrl+Alt+Shift+F) from here"),
            ]
            for call, how in refusals:
                e = _raises(call, "uses the file selected in File Explorer and renames or moves "
                            "files", f"so {how} would", "test=True", "args=", "dry_run=True")
                assert "run_workflow_batch" not in e, e
                # The voice route: one phrase, and "one by one" only for a
                # workflow that takes one file at a time.
                one = "Move All" not in e
                assert ("selects them in File Explorer and says 'open " in e
                        and ("it asks once, then does them one by one" in e) == one
                        and "open loop" not in e), e
            assert not pressed, pressed
            # With inputs, the fixture route is a copy whose inputs are set
            # steps — and no dry run is offered: it would be refused too.
            e = _raises(lambda: vk.run_workflow_batch("Ren Sel Zz", [{"Client": "Smith"}]),
                        "a batch would", "make a copy whose inputs are set steps",
                        "run_automation('<copy>'", "test=True", "says 'open Ren Sel Zz' (with several")
            assert "run_automation('Ren Sel Zz', args" not in e and "dry_run" not in e, e
            # A source batch's dry run launches nothing: a preview, allowed,
            # and it says a real run would be refused.
            prev = vk.run_workflow_batch("Ren Sel Zz", source=str(rows_csv), dry_run=True)
            assert prev["launched"] is False and "A real run would be refused" in prev["note"], prev
            _raises(lambda: vk.run_workflow_batch("Ren Sel Zz", source=str(rows_csv)), "a batch")
            # Inputs AND a selection change: the inputs refusal must not offer a batch.
            e = _raises(lambda: vk.run_automation("Ren Sel Zz", test=True), "has inputs (Client)",
                        "A batch isn't the way either")
            assert "run_workflow_batch" not in e, e
            # Several files for a singular workflow: refused, as before.
            _raises(lambda: vk.run_automation("Ren Fixed Zz", args=[str(fx), str(fx)]),
                    "exactly one file", "2 arguments")
            assert not launched, launched
            # Allowed: a fixture in args, under test=True or not; a dry run
            # (its file steps are logged, not done); a workflow whose
            # selected_file is its own value; the companion of a workflow
            # that only reads the selection.
            vk.run_automation("Ren Fixed Zz", test=True, args=[str(fx)])
            vk.run_automation("Ren Fixed Zz", dry_run=True)
            vk.run_automation("Ren Fixed Zz", args=[str(fx)])
            vk.run_automation("loop Own Sel Zz")
            vk.run_automation("Own Sel Zz", test=True)
            vk.run_automation("loop Read Sel Zz")
            assert len(launched) == 6, launched
            vk.press_hotkey("Read Sel Zz")
            assert len(pressed) == 1 and "^!+g" in pressed[0], pressed
            # A wider-rule input: refused under test=True WITH the batch offer,
            # and a batch row answers it.
            _raises(lambda: vk.run_automation("Ask Only Zz", test=True), "has inputs (Client)",
                    "run_workflow_batch('Ask Only Zz'")
            vk.run_workflow_batch("Ask Only Zz", [{"client": "Smith"}])
            assert "LoopRunner.ahk" in str(launched[-1][1]), launched[-1]
            _raises(lambda: vk.run_workflow_batch("Read Sel Zz", [{"x": "1"}]), "has no inputs",
                    "no {{Name}} that no step sets")
    # The rule itself, on read_workflow dicts.
    st = lambda *ss: [{"type": t, "a": a, "b": b, "c": ""} for t, a, b in ss]  # noqa: E731
    assert vk._changes_selected_files(st(("movefile", "{{selected_file}}", r"C:\x")))
    assert vk._changes_selected_files(st(("run", "x {{selected_files}}", ""), ("renamefile", "{{D}}", "n")))
    assert not vk._changes_selected_files(st(("keys", "{{selected_file}}", ""), ("text", "x", "")))
    assert not vk._changes_selected_files(st(("ask", "Selected_File", ""),
                                             ("renamefile", "{{selected_file}}", "n")))
    assert vk._selection_usage(st(("keys", "{{selected_file}}", ""))) == (True, False), \
        "every substituted field counts for the selection, the input exceptions don't apply"


def test_refusal_advice_is_a_call_that_is_allowed():
    """A refusal tells an AI caller what to do instead, and the caller acts
    on it — so each call a file-step refusal advises is MADE here and must
    be allowed, and the advice a refusal no longer gives (a dry run of a
    workflow with inputs) must really be refused. Covers the selection
    refusal (with and without inputs) and the Downloads test refusal (with
    and without inputs). Launches are stubbed: nothing runs."""
    with _sandbox(libs=_TEST_WF_LIBS) as d:
        def mk(base, *lines):
            (d / "workflows" / f"{base}.steps.txt").write_text(
                "; probe\n" + "\n".join(lines) + "\n", encoding="utf-8")
            (d / "macros" / f"{base}.ahk").write_text("; stub\n", encoding="utf-8")
        inbox = d / "Inbox"
        inbox.mkdir()
        mk("RenFixedZz", "renamefile|{{selected_file}}|Fixed Name|")
        mk("RenSelZz", "renamefile|{{selected_file}}|{{Client}} W-2|")
        mk("RenSelCopyZz", "set|Client|Smith|", "renamefile|{{selected_file}}|{{Client}} W-2|")
        mk("DlRenZz", "waitfile|Download||1", "renamefile|{{Download}}|James Statement|")
        mk("DlRenCopyZz", f"waitfile|Download|{inbox}\\*.pdf|1",
           "renamefile|{{Download}}|James Statement|")
        mk("DlAskZz", "waitfile|Download||1", "renamefile|{{Download}}|{{Client}} Statement|")
        mk("DlAskCopyZz", "set|Client|Smith|", f"waitfile|Download|{inbox}\\*.pdf|1",
           "renamefile|{{Download}}|{{Client}} Statement|")
        # The selection AND a wait in Downloads: a test run of it is refused
        # on both counts, so its advice may name only a dry run or a copy
        # that watches %TEMP% (with set steps when it has inputs).
        sel_dl = ("renamefile|{{selected_file}}|Fixed Name|", "waitfile|Download||1",
                  r"movefile|{{Download}}|C:\Zz Never|")
        mk("SelDlZz", *sel_dl)
        mk("SelDlCopyZz", sel_dl[0], f"waitfile|Download|{inbox}\\*.pdf|1", sel_dl[2])
        mk("SelDlAskZz", "renamefile|{{selected_file}}|{{Client}} W-2|", *sel_dl[1:])
        mk("SelDlAskCopyZz", "set|Client|Smith|", "renamefile|{{selected_file}}|{{Client}} W-2|",
           f"waitfile|Download|{inbox}\\*.pdf|1", sel_dl[2])
        fx = d / "Zebra Holdings.pdf"
        fx.write_bytes(b"%PDF fixture")
        launched: list = []

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=(), **_run):
            launched.append(cmd)
            return {"launched": launched_as, "file": file, "finished": False, "note": ""}

        def fake_test(macro, argv, *a, **k):
            launched.append([str(macro), *argv])
            return {"launched": "test", "finished": False, "note": ""}

        def allowed(call):
            n = len(launched)
            call()
            assert len(launched) == n + 1, "the advised call must launch"
        with _patched(_launch_and_report=fake_launch, _test_run=fake_test,
                      _ahk_processes=lambda: [], _ahk_script_running=lambda *a, **k: False,
                      _attach_outcome=lambda r, *a, **k: r):
            # The selection refusal, no inputs: a fixture under test=True, or a dry run.
            e = _raises(lambda: vk.run_automation("Ren Fixed Zz"), "a run started from here")
            assert "run_automation('Ren Fixed Zz', args=['<that file>'], test=True)" in e, e
            assert "dry_run=True logs its steps" in e, e
            allowed(lambda: vk.run_automation("Ren Fixed Zz", args=[str(fx)], test=True))
            allowed(lambda: vk.run_automation("Ren Fixed Zz", dry_run=True))
            # ...with inputs: a copy whose inputs are set steps, with a fixture.
            e = _raises(lambda: vk.run_workflow_batch("Ren Sel Zz", [{"Client": "Smith"}]), "a batch")
            assert ("make a copy whose inputs are set steps" in e
                    and "run_automation('<copy>', args=['<that file>'], test=True)" in e
                    and "dry_run" not in e), e
            allowed(lambda: vk.run_automation("Ren Sel Copy Zz", args=[str(fx)], test=True))
            # The advice it no longer gives is refused.
            _raises(lambda: vk.run_automation("Ren Sel Zz", dry_run=True), "has inputs (Client)")
            # The Downloads test refusal, no inputs: a dry run, or a copy watching %TEMP%.
            e = _raises(lambda: vk.run_automation("Dl Ren Zz", test=True),
                        "waits for a new file in Downloads")
            assert "run_automation('Dl Ren Zz', dry_run=True)" in e and "under %TEMP%" in e, e
            allowed(lambda: vk.run_automation("Dl Ren Zz", dry_run=True))
            allowed(lambda: vk.run_automation("Dl Ren Copy Zz", test=True))
            # ...with inputs: the inputs refusal comes first; the Downloads
            # text for it offers no dry run, only the copy.
            _raises(lambda: vk.run_automation("Dl Ask Zz", test=True), "has inputs (Client)")
            e = vk._real_files_test_refusal("DlAskZz", vk.read_workflow("Dl Ask Zz")["steps"])
            assert "dry_run" not in e and "Test a copy" in e and "under %TEMP%" in e \
                and "set steps" in e, e
            allowed(lambda: vk.run_automation("Dl Ask Copy Zz", test=True))
            _raises(lambda: vk.run_automation("Dl Ask Zz", dry_run=True), "has inputs (Client)")
            # The selection and a wait in Downloads, no inputs: the fixture
            # test of the original is refused (it would wait in Downloads),
            # so the advice is a dry run, or a copy watching %TEMP%.
            e = _raises(lambda: vk.run_automation("Sel Dl Zz"), "a run started from here")
            assert "run_automation('Sel Dl Zz', args=['<that file>'], test=True)" not in e, e
            assert "run_automation('Sel Dl Zz', dry_run=True)" in e, e
            assert "watches a folder under %TEMP%" in e \
                and "run_automation('<copy>', args=['<that file>'], test=True)" in e, e
            _raises(lambda: vk.run_automation("Sel Dl Zz", args=[str(fx)], test=True),
                    "waits for a new file in Downloads")
            allowed(lambda: vk.run_automation("Sel Dl Zz", dry_run=True))
            allowed(lambda: vk.run_automation("Sel Dl Copy Zz", args=[str(fx)], test=True))
            # ...with inputs: the copy takes set steps AND watches %TEMP%.
            for call, refusal in ((lambda: vk.run_workflow_batch("Sel Dl Ask Zz", [{"Client": "Smith"}]),
                                   "a batch"),
                                  (lambda: vk.run_automation("Sel Dl Ask Zz", test=True),
                                   "has inputs (Client)")):
                e = _raises(call, refusal)
                assert "set steps" in e and "watch" in e and "under %TEMP%" in e \
                    and "dry_run" not in e, e
            _raises(lambda: vk.run_automation("Sel Dl Ask Zz", args=[str(fx)], test=True),
                    "has inputs (Client)")
            allowed(lambda: vk.run_automation("Sel Dl Ask Copy Zz", args=[str(fx)], test=True))


def test_file_steps_really_run_under_test_and_are_logged_under_dry_run():
    """The recommended path, end to end through the real engine: under
    test=True with a fixture in args, renamefile / movefile really act on
    THAT file (and the selection value follows it); a waitfile really waits
    and fails by its fixed reason; under dry_run=True the three file steps
    come back as `actions` carrying only fn + step number, nothing is done,
    and the note says so. Every path is a sandbox fixture."""
    with _sandbox(libs=_TEST_WF_LIBS + ("DryRunShim.ahk",)) as d, _patched(
            RUNS_ROOT=None, make_shortcut=lambda *a, **k: None,
            make_loop_shortcut=lambda *a, **k: ""):
        vk.RUNS_ROOT = d / "runs"
        fx_dir = d / "Zebra Holdings"
        fx_dir.mkdir()
        fx = fx_dir / "Quokka 1099.pdf"
        fx.write_bytes(b"%PDF fixture")
        out = fx_dir / "Filed"
        vk.create_workflow("Ren Fx Zz", [("renamefile", "{{selected_file}}", "Renamed {{date:YYYY}}", ""),
                                         ("movefile", "{{selected_file}}", str(out), "create")])
        r = vk.run_automation("Ren Fx Zz", test=True, args=[str(fx)])
        assert r["ok"] is True and r["run"]["outcome"] == "ok", r
        year = time.strftime("%Y")
        assert (out / f"Renamed {year}.pdf").is_file() and not fx.exists(), list(fx_dir.rglob("*"))
        # waitfile really waits (here 1 s), then fails by its fixed reason.
        inbox = fx_dir / "Inbox"
        inbox.mkdir()
        where = str(inbox) + "\\*.pdf"
        vk.create_workflow("Wait Fx Zz", [("waitfile", "Download", where, "1")])
        t0 = time.time()
        r = vk.run_automation("Wait Fx Zz", test=True)
        assert time.time() - t0 >= 1, "the waitfile returned before its time limit"
        assert r["run"]["outcome"] == "failed" and r["run"]["failed_step"] == 1, r["run"]
        assert r["run"]["reason"] == f'No new file matching "{where}" showed up within 1 s.', r["run"]
        assert all(x["text"].startswith("(withheld") for x in r["dialogs"]), r["dialogs"]
        # dry run: logged with the step number only, nothing done.
        dest = fx_dir / "Never Made"
        vk.create_workflow("Dry Files Zz", [("waitfile", "Download", where, ""),
                                            ("renamefile", "{{Download}}", "New Name", ""),
                                            ("movefile", "{{Download}}", str(dest), "create")])
        with _dry_launch_only() as launched:
            r = vk.run_automation("Dry Files Zz", dry_run=True)
        assert launched
        assert r["ok"] is True and r["run"]["outcome"] == "ok", r
        assert r["actions"] == [{"fn": "waitfile", "step": 1}, {"fn": "renamefile", "step": 2},
                                {"fn": "movefile", "step": 3}], r["actions"]
        assert not dest.exists() and not any(inbox.iterdir())
        assert vk._DRY_WORKFLOW_NOTE in r["note"], r["note"]
        assert r["duration_s"] < 30, "a dry run's waitfile must not wait"
        # A TEST run (not a dry run) really renames: one whose waitfile
        # watches Downloads, a {{value}} folder or a folder outside %TEMP%
        # is refused before anything launches; one watching %TEMP% is not.
        st = lambda *ss: [{"type": t, "a": a, "b": b, "c": ""} for t, a, b in ss]  # noqa: E731
        assert not vk._test_moves_real_files(vk.read_workflow("Dry Files Zz")["steps"])
        assert vk._test_moves_real_files(st(("waitfile", "D", ""), ("renamefile", "{{D}}", "n")))
        assert vk._test_moves_real_files(st(("waitfile", "D", r"{{documents}}\x\*.pdf"),
                                            ("movefile", "{{D}}", r"C:\y")))
        assert vk._test_moves_real_files(st(("waitfile", "D", r"Q:\Scans\*.pdf"),
                                            ("renamefile", "{{D}}", "n")))
        assert not vk._test_moves_real_files(st(("waitfile", "D", ""), ("text", "{{D}}", "")))
        vk.create_workflow("Dl Files Zz", [("waitfile", "Download", "*.pdf", "1"),
                                           ("renamefile", "{{Download}}", "New Name", "")])
        with _dry_launch_only() as launched:
            _raises(lambda: vk.run_automation("Dl Files Zz", test=True),
                    "waits for a new file in Downloads", "dry_run=True", "under %TEMP%")
            assert not launched


_DRY_LIBS = _TEST_LIBS + ("DryRunShim.ahk", "UIA.ahk")


@contextlib.contextmanager
def _dry_launch_only():
    """Every launch inside must load DryRunShim, or it is refused BEFORE the
    process starts. The dry-run tests run scripts that send keys and clicks;
    if a regression ever dropped the shim from the command line (a reordered
    shim list, dry_run not passed through), the asserts would fail only
    after real input had gone to whatever window was active. This makes the
    failure happen first."""
    real = vk._run_bounded
    seen: list = []

    def guarded(cmd, *a, **k):
        args = [str(x) for x in cmd]
        i = args.index("/include") if "/include" in args else -1
        if i < 0 or i + 1 >= len(args) or \
                not args[i + 1].lower().endswith("\\lib\\dryrunshim.ahk"):
            raise AssertionError(f"refused to launch a dry run without DryRunShim: {args}")
        seen.append(args)
        return real(cmd, *a, **k)
    with _patched(_run_bounded=guarded):
        yield seen


def test_run_automation_dry_run_logs_instead_of_sending():
    """run_automation(dry_run=True) (2026-10-12 feedback #6: a body's paste
    sequence shipped untested because the only way to run it typed into a
    live client return): keystrokes, clicks, control writes and UiaSetValue
    come back in order as `actions` and NOTHING arrives — a throwaway target
    window's edit box still holds its text, read back by the macro itself
    (ControlGetText reads; it isn't replaced). UiaSetValue on nothing stays
    false (no element, nothing logged), VkDryRun() is true, and the run is
    quiet (TestShim came along)."""
    with _sandbox(libs=_DRY_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        title = "VK Dry Conf Target Zz"
        tgt = d / "target.ahk"
        tgt.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                       f'g := Gui(, "{title}")\ng.AddEdit("w200", "orig")\n'
                       'g.Show("NoActivate")\nSetTimer(() => ExitApp(), -60000)\n',
                       encoding="utf-8")
        tp = subprocess.Popen([vk.AHK_EXE, str(tgt)])
        try:
            vk.create_launch_macro("Dry Probe Zz", ahk_body=(
                '#Include "%A_ScriptDir%\\..\\lib\\UIA.ahk"\n'
                f'win := "{title}"\n'
                'WinWait(win, , 10)\n'
                # Fail closed: without the shim every call below is real input.
                'for f in [Send, SendText, MouseClick, ControlSend, ControlSetText]\n'
                '    if !VkDryRun() || f.IsBuiltIn\n'
                '        ExitApp(4)\n'
                'Send("secret keys")\n'
                'SendText("typed value")\n'
                'MouseClick("Left", 10, 10)\n'
                'ControlSend("cs", "Edit1", win)\n'
                'ControlSetText("set", "Edit1", win)\n'
                'VkResult(ControlGetText("Edit1", win))\n'
                'el := UiaFindCond(WinExist(win), UiaIntCondition(UIA_PROP_CONTROLTYPE(), '
                'UIA_TYPE_EDIT()), 3000)\n'
                'VkResult(UiaSetValue(el, "uia value"))\n'
                'VkResult(UiaSetValue("", "nothing"))\n'
                'VkResult(ControlGetText("Edit1", win))\n'
                'VkResult(VkDryRun())\n'
                'MsgBox("dry done", "Dry Probe Zz")\n'))
            with _DialogWatch("Zz") as watch, _dry_launch_only() as launched:
                r = vk.run_automation("Dry Probe Zz", dry_run=True)
            assert launched, "the run went through the guarded launcher"
            assert not watch.seen, watch.seen
            assert r["dry_run"] is True and r["ok"] is True, r
            assert r["result"] == ["orig", 1, 0, "orig", 1], r["result"]
            fns = [a["fn"] for a in r["actions"]]
            assert fns == ["Send", "SendText", "MouseClick", "ControlSend", "ControlSetText",
                           "UiaSetValue"], fns
            a = r["actions"]
            assert a[0]["keys"] == "secret keys" and a[1]["text"] == "typed value", a
            assert a[2]["x"] == 10 and a[2]["button"] == "Left", a[2]
            assert a[3]["control"] == "Edit1" and a[3]["window"] == title \
                and a[3]["process"].lower().startswith("autohotkey"), a[3]
            assert a[5]["text"] == "uia value" and "type" in a[5], a[5]
            assert all("kind" not in x for x in a), a
            assert [x["kind"] for x in r["dialogs"]] == ["MsgBox"], r["dialogs"]
            assert "Dry run: 6 " in r["note"], r["note"]
        finally:
            tp.kill()


def test_run_automation_dry_run_withholds_workflow_text():
    """A WORKFLOW's dry run: the engine's typed text is a filled-in value, so
    `actions` keeps only its kind and length (a whitelist — keys, text and
    the clipboard never appear), exactly as its popups' text is withheld.
    The run record still says every step ran. The steps are aimed at a
    throwaway window (a focus step that fails if it is missing), and the
    launch is refused unless it loads DryRunShim — never a bare text/keys
    step into whatever the user has active."""
    with _sandbox(libs=_TEST_WF_LIBS + ("DryRunShim.ahk",)) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        title = "VK Dry Wf Target Zz"
        tgt = d / "wftarget.ahk"
        tgt.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                       f'g := Gui(, "{title}")\ng.AddEdit("w200", "")\n'
                       'g.Show("NoActivate")\nSetTimer(() => ExitApp(), -60000)\n',
                       encoding="utf-8")
        tp = subprocess.Popen([vk.AHK_EXE, str(tgt)])
        try:
            vk.create_workflow("Wf Dry Zz", [("waitwin", title, "10", ""),
                                             ("focus", title, "", ""),
                                             ("set", "Secret", "hunter2", ""),
                                             ("text", "{{Secret}} typed", "", ""),
                                             ("keys", "{End}", "", "")])
            with _dry_launch_only() as launched:
                r = vk.run_automation("Wf Dry Zz", dry_run=True)
            assert launched, "the run went through the guarded launcher"
        finally:
            tp.kill()
        assert r["dry_run"] is True and r["ok"] is True and r["run"]["outcome"] == "ok", r
        fns = [a["fn"] for a in r["actions"]]
        assert fns == ["SendText", "Send"], r["actions"]
        assert r["actions"][0] == {"fn": "SendText", "text_len": len("hunter2 typed")}, r["actions"]
        assert r["actions"][1] == {"fn": "Send", "keys_len": 5}, r["actions"]
        assert "hunter2" not in json.dumps(r), "a workflow's typed value must not ride out"
        assert "withheld" in r["actions_withheld"], r
    # The whitelist itself: an unknown field is dropped, text becomes length.
    got = vk._dry_action({"kind": "input", "fn": "ControlSetText", "text": "abc",
                          "control": "Edit1", "window": "Client Smith", "clipboard": "x",
                          "clipboard_len": 1, "new_field": "y", "x": 5}, True)
    assert got == {"fn": "ControlSetText", "text_len": 3, "clipboard_len": 1, "x": 5}, got
    got = vk._dry_action({"kind": "input", "fn": "Send", "keys": "k" * 3000}, False)
    assert len(got["keys"]) == vk.DIALOG_TEXT_CAP, len(got["keys"])


def test_dry_run_long_log_keeps_the_final_error():
    """A long dry run (each keystroke call is a record) must still report
    the uncaught error TestShim writes LAST, and count every action — the
    reader used to stop parsing at TEST_LOG_CAP_RECORDS lines."""
    n = vk.TEST_LOG_CAP_RECORDS + 1000
    fake_macro = Path(tempfile.gettempdir()) / "VkLongDryZz.ahk"

    def fake_run(cmd, wait, **k):
        log = Path(k["env"]["VOICEKIT_TEST_LOG"])
        with log.open("w", encoding="utf-8") as f:
            for i in range(n):
                f.write('{"fn":"Send","keys":"k%d","kind":"input"}\n' % i)
            f.write('{"kind":"MsgBox","returned":"OK","text":"late","title":"t"}\n')
            f.write('{"kind":"error","line":42,"message":"Boom Zz","type":"Error"}\n')
        return {"exit_code": 3, "timed_out": False, "killed": [], "duration_s": 1,
                "left_running": [], "possibly_left_running": [], "cancelled": False}
    with _patched(_run_bounded=fake_run):
        r = vk._test_run(fake_macro, [], 5, False, "test", dry_run=True)
    assert r["uncaught_error"]["message"] == "Boom Zz" and r["uncaught_error"]["line"] == 42, r
    assert f"{n} actions in all" in r["actions_truncated"], r.get("actions_truncated")
    assert len(r["actions"]) == vk.ACTION_CAP_RECORDS, len(r["actions"])
    assert "Boom Zz" in r["note"], r["note"]
    # The not-covered list rides on EVERY dry-run reply — also one that logged
    # no action at all (a script whose only effects are WinClose / Run).
    assert "Not covered" in r["note"] and "PostMessage/SendMessage" in r["note"], r["note"]
    n = 0
    with _patched(_run_bounded=fake_run):
        r = vk._test_run(fake_macro, [], 5, False, "test", dry_run=True)
    assert "no keyboard/mouse/control/UIA action" in r["note"] and "Not covered" in r["note"] \
        and "window commands" in r["note"], r["note"]


def test_dry_run_warning_names_what_this_script_does():
    """The dry-run reply's 'not covered' warning is about THIS script: what
    its source shows it does that a dry run doesn't stop (Run, file writes,
    window commands...), nothing when it shows none of it and includes only
    lib\\_Common.ahk, and the short general warning when it can't tell. For
    a workflow it names the step types that really act."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "DryNoteZz.ahk"
        common = '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"\n'
        p.write_text(common + 'Run("notepad.exe")\nFileAppend("x", A_Temp "\\y.txt")\n'
                     'WinClose("A")\n; DllCall in a comment only\n', encoding="utf-8")
        got = vk._dry_not_covered(p, False)
        assert got.startswith("Not covered, and this script does it: Run, file writes, "
                              "window commands —"), got
        assert "DllCall" not in got and "#Included" not in got, got
        p.write_text(common + 'Send("abc")\nVkResult(1)\n', encoding="utf-8")
        assert vk._dry_not_covered(p, False) == "", "nothing to warn about"
        p.write_text(common + '#Include "%A_ScriptDir%\\helper.ahk"\nSend("abc")\n',
                     encoding="utf-8")
        assert vk._dry_not_covered(p, False) == vk._DRY_NOT_COVERED, "it can't tell"
        assert vk._dry_not_covered(Path(td) / "missing.ahk", False) == vk._DRY_NOT_COVERED
    with _sandbox(libs=_TEST_WF_LIBS):
        vk.create_workflow("Dry Note Wf Zz", [("focus", "ahk_exe notepad.exe", "notepad.exe", ""),
                                              ("capture", "Out", "cmd /c echo 1", "5"),
                                              ("keys", "{Enter}", "", "")])
        got = vk._dry_not_covered(vk._macro_file("DryNoteWfZz"), True)
        assert "capture steps run their commands" in got and "focus step launches" in got, got
        assert vk._DRY_WORKFLOW_NOTE not in got, "no file steps, no file-step sentence"
        vk.create_workflow("Dry Note Wf2 Zz", [("keys", "{Enter}", "", "")])
        assert vk._dry_not_covered(vk._macro_file("DryNoteWf2Zz"), True) == ""


def test_workflow_test_run_withholds_error_text_and_tells_a_module_body_apart():
    """A workflow's test run shares its test log with any module step's body
    (WfModuleRun runs it under the same shim, as a test run of its own). An
    uncaught error there failed that STEP, not the run's script — and like
    everything a workflow shows, its text may carry a filled-in value. So:
    the body's error comes back as module_errors (script, type, line; text
    withheld), never as the run's uncaught_error; the stub's own error text
    is withheld too; a plain macro's error is unchanged."""
    fake_macro = Path(tempfile.gettempdir()) / "VkWfErrZz.ahk"
    body = r"C:\VK\hotkeys\bodies\Paste.body.ahk"
    lines: list = []

    def fake_run(cmd, wait, **k):
        Path(k["env"]["VOICEKIT_TEST_LOG"]).write_text("".join(lines), encoding="utf-8")
        return {"exit_code": 1, "timed_out": False, "killed": [], "duration_s": 1,
                "left_running": [], "possibly_left_running": [], "cancelled": False}
    lines[:] = [json.dumps({"kind": "error", "type": "Error", "message": "Client Smith 123",
                            "line": 7, "script": body, "file": body}) + "\n"]
    with _patched(_run_bounded=fake_run):
        r = vk._test_run(fake_macro, [], 5, True, "test")
    assert "uncaught_error" not in r, r
    me = r["module_errors"][0]
    assert me["script"] == "Paste.body.ahk" and me["line"] == 7 and me["type"] == "Error", me
    assert "Smith" not in json.dumps(r), "a workflow's error text must not ride out"
    assert "module step's body" in r["note"], r["note"]
    # The stub's OWN uncaught error: reported, text withheld.
    lines[:] = [json.dumps({"kind": "error", "type": "Error", "message": "Client Smith 123",
                            "line": 9, "script": str(fake_macro)}) + "\n"]
    with _patched(_run_bounded=fake_run):
        r = vk._test_run(fake_macro, [], 5, True, "test")
    assert r["uncaught_error"]["line"] == 9 and "Smith" not in json.dumps(r), r
    # A plain macro: its own error text comes back as it was.
    with _patched(_run_bounded=fake_run):
        r = vk._test_run(fake_macro, [], 5, False, "test")
    assert r["uncaught_error"]["message"] == "Client Smith 123", r


def test_run_automation_dry_run_runs_a_module_body():
    """test=True / dry_run=True take an ISOLATED hotkey module's name: its
    body runs directly under the shims, in its own folder, with the result
    and actions channels, and the reply names its hotkey. Refused, before
    anything launches: a plain run of a module name (press_hotkey runs it),
    an isolate=False module (no script of its own), and a body already
    running (its BodySingleInstance mutex is held — the test instance would
    exit 0 at once and read as a pass). A bare key letter never resolves."""
    import ctypes
    with _sandbox(libs=_DRY_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        vk.create_hotkey_module("Dry Mod Zz", (
            'VkResult(VkDryRun())\n'
            'VkResult(A_WorkingDir)\n'
            'if VkDryRun()\n'
            '    Send("{Tab}abc")\n'))
        key = vk._module_bridge_key("DryModZz")
        with _dry_launch_only():
            r = vk.run_automation("Dry Mod Zz", dry_run=True)
        assert r["module"] is True and r["dry_run"] is True and r["ok"] is True, r
        assert r["result"] == [1, str(d / "hotkeys" / "bodies")], r["result"]
        assert r["actions"] == [{"fn": "Send", "keys": "{Tab}abc"}], r["actions"]
        assert r["hotkey"] == f"Ctrl+Alt+Shift+{key}", (r.get("hotkey"), key)
        assert r["file"].endswith("DryModZz.body.ahk"), r["file"]
        r = vk.run_automation("Dry Mod Zz", test=True)
        assert r["ok"] is True and r["result"][0] == 0 and "actions" not in r \
            and "dry_run" not in r, r
        assert vk._run_module_target(key, key) == "", "a bare key letter must not resolve"

        (d / "hotkeys" / "InprocZz.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        _refused(lambda: vk.run_automation("Dry Mod Zz"), "hotkey module", "press_hotkey")
        _refused(lambda: vk.run_automation("Inproc Zz", dry_run=True),
                 "inside the resident VoiceKit", "isolate=True")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        k32.CloseHandle.argtypes = (ctypes.c_void_p,)
        h = k32.CreateMutexW(None, 0, "Local\\VoiceKitBody_DryModZz")
        try:
            assert vk._body_mutex_held("DryModZz") and not vk._body_mutex_held("NoSuchZz")
            _refused(lambda: vk.run_automation("Dry Mod Zz", dry_run=True),
                     "running right now", "stop_module")
        finally:
            k32.CloseHandle(h)
        assert not vk._body_mutex_held("DryModZz")


def test_module_draft_is_tested_not_pressed():
    """C1 (2026-12-23: a new body was live for a minute with a bug that
    would have written into a client workbook). draft=True writes
    hotkeys\\bodies\\<Base>.draft.ahk, which no press runs: a new module
    is wired in with a placeholder body, an existing one keeps its body.
    Test and dry runs and include_module take the draft (draft: true);
    enable_module swaps it in through the load check and keeps the old
    body as a saved version; discard deletes it; an in-process module has
    no draft. The default (draft=False) is unchanged."""
    with _sandbox(libs=tuple(dict.fromkeys(_DRY_LIBS + _snippet_libs()))) as d, \
            _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        name = "Draft Mod Zz"
        body = d / "hotkeys" / "bodies" / "DraftModZz.body.ahk"
        draft = d / "hotkeys" / "bodies" / "DraftModZz.draft.ahk"
        got = vk.create_hotkey_module(name, 'DraftHello() => "hello v1"\nVkResult(DraftHello())\n',
                                      draft=True)
        assert "draft_sha256" in got and "body_sha256" not in got, got
        assert "enable_module(name)" in got["note"] and got["voice_pairing"], got
        assert "isn't switched on yet" in body.read_text(encoding="utf-8-sig"), "placeholder body"
        assert "hello v1" not in body.read_text(encoding="utf-8-sig")
        assert "hello v1" in draft.read_text(encoding="utf-8-sig")
        assert "hotkeys\\DraftModZz.ahk" in (d / "hotkeys" / "_index.ahk").read_text(encoding="utf-8")
        # Reads: the body by default (has_draft), the draft by version='draft'.
        r = vk.read_hotkey_module(name)
        assert r["has_draft"] is True and "hello v1" not in r["body"], r
        rd = vk.read_hotkey_module(name, version="draft")
        assert rd["draft_sha256"] == got["draft_sha256"] and "hello v1" in rd["body"], rd
        assert rd["file"] == str(draft) and "body_sha256" not in rd, rd
        mod = next(e for e in vk.list_automations()["hotkey_modules"] if e["name"] == name)
        assert mod.get("has_draft") is True, mod
        # A test run and a dry run run the draft; a test never names it twice.
        t = vk.run_automation(name, test=True)
        assert t["draft"] is True and t["result"] == ["hello v1"] and t["ok"] is True, t
        with _dry_launch_only():
            t = vk.run_automation(name, dry_run=True)
        assert t["draft"] is True and t["result"] == ["hello v1"], t
        # A draft edit checks the draft's hash; the body is never touched.
        before = body.read_bytes()
        e = vk.edit_hotkey_module(name, "hello v1", "hello v2", draft=True,
                                  expected_sha256=got["draft_sha256"])
        assert set(e) == {"draft_sha256"}, e
        _refused(lambda: vk.edit_hotkey_module(name, "hello v2", "hello v9", draft=True,
                                               expected_sha256=got["draft_sha256"]),
                 "changed since you read it")
        _refused(lambda: vk.update_hotkey_module(name, "x := (\n", draft=True),
                 "wouldn't load", "live body is untouched")
        assert body.read_bytes() == before
        new_code = draft.read_text(encoding="utf-8-sig") + "; checked\n"
        assert set(vk.update_hotkey_module(name, new_code, draft=True)) == {"draft_sha256"}
        same = vk.update_hotkey_module(name, new_code, draft=True)
        assert same["unchanged"] is True, same
        # include_module includes the draft's definitions.
        s = vk.run_ahk_snippet("Out(DraftHello())", include_module=name)
        assert s["exit_code"] == 0 and s["output"] == "hello v2", s
        assert s["included_module"]["draft"] is True and \
            s["included_module"]["file"] == str(draft), s
        # enable_module: the draft becomes the body, the old body a version.
        en = vk.enable_module(name)
        assert en["body_sha256"] == vk._text_sha256(body.read_text(encoding="utf-8-sig")), en
        assert en["previous_body_sha256"] == vk._text_sha256(before.decode("utf-8-sig")), en
        assert not draft.exists() and "hello v2" in body.read_text(encoding="utf-8-sig")
        assert len(vk.read_hotkey_module(name, version="list")["versions"]) == 1
        t = vk.run_automation(name, test=True)
        assert "draft" not in t and t["result"] == ["hello v2"], t
        assert "has_draft" not in vk.read_hotkey_module(name)
        _refused(lambda: vk.enable_module(name), "has no draft")
        _refused(lambda: vk.enable_module(name, discard=True), "has no draft")
        _refused(lambda: vk.read_hotkey_module(name, version="draft"), "has no draft")
        # A first draft edit starts from the body; discard leaves the body.
        live = body.read_bytes()
        e = vk.edit_hotkey_module(name, "hello v2", "hello v3", draft=True)
        assert "stands beside the live body" in e["note"], e
        assert "hello v3" in draft.read_text(encoding="utf-8-sig") and body.read_bytes() == live
        assert vk.enable_module(name, discard=True) == {"discarded": True}
        assert not draft.exists() and body.read_bytes() == live
        # A create of the EXISTING module as a draft: body, wiring and reload alone.
        index = (d / "hotkeys" / "_index.ahk").read_bytes()
        c = vk.create_hotkey_module(name, 'DraftHello() => "hello v5"\n', draft=True)
        assert set(c) == {"bridge_key", "draft_sha256", "note"}, c
        assert body.read_bytes() == live and (d / "hotkeys" / "_index.ahk").read_bytes() == index
        assert "hello v5" in draft.read_text(encoding="utf-8-sig")
        again = vk.create_hotkey_module(name, 'DraftHello() => "hello v6"\n', draft=True)
        assert "replaced the one before it" in again["note"], again
        # update(draft=True, restore=...) puts a saved version of the body (the
        # placeholder enable_module replaced) in the draft.
        u = vk.update_hotkey_module(name, restore="previous", draft=True)
        assert u["restored"] and "isn't switched on yet" in draft.read_text(encoding="utf-8-sig"), u
        assert body.read_bytes() == live
        # An in-process module has no draft.
        (d / "hotkeys" / "InprocDraftZz.ahk").write_text("#Requires AutoHotkey v2.0\n",
                                                         encoding="utf-8")
        _refused(lambda: vk.edit_hotkey_module("Inproc Draft Zz", "v2.0", "v2.0 ", draft=True),
                 "isolate=False")
        _refused(lambda: vk.create_hotkey_module("New Inproc Zz", "x := 1", isolate=False,
                                                 draft=True), "isolate=True")
        # A delete takes the draft with the module.
        vk.delete_automation(name, "hotkey_module")
        assert not draft.exists() and not body.exists()


def test_run_ahk_snippet_includes_a_macro():
    """E10: include_module also takes a macro: its functions without its
    top-level code (a marker it would write stays absent), A_ScriptDir its
    macros\\ folder, an error in it named by the real file and line, and
    kind: 'macro' in the report. A workflow stub, an AI action and a no-code
    opener are refused by name; a name that is nothing says both kinds."""
    with _sandbox(reload=None, libs=tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))) \
            as d, _patched(make_shortcut=lambda *a, **k: None):
        shutil.copytree(REAL_ROOT / "templates", d / "templates")
        macros = d / "macros"
        macros.mkdir(exist_ok=True)
        mac = macros / "IncMacroZz.ahk"
        mac.write_text(
            '#Requires AutoHotkey v2.0\n'                                    # 1
            '#SingleInstance Force\n'                                        # 2
            '#Include "%A_ScriptDir%\\..\\lib\\_Common.ahk"\n'               # 3
            'FileAppend("RAN`n", A_ScriptDir "\\macro-ran.txt")\n'           # 4
            'MacTotal(a, b) => a + b\n'                                      # 5
            'MacWhere() => A_ScriptDir\n'                                    # 6
            'MacBoom() {\n'                                                  # 7
            '    x := 1\n'                                                   # 8
            '    return x.NoSuchMethodZz()\n'                                # 9
            '}\n', encoding="utf-8")
        got = vk.run_ahk_snippet("Out(MacTotal(2, 5))\nOut(MacWhere())",
                                 include_module="Inc Macro Zz")
        assert got["exit_code"] == 0, got
        assert got["output"].split("\n") == ["7", str(macros)], got
        assert not (macros / "macro-ran.txt").exists(), "the macro's top-level code ran"
        im = got["included_module"]
        assert im["kind"] == "macro" and im["file"] == str(mac) and im["functions"] == 3, im
        assert im["includes_already_in_snippet"] == ["lib\\_Common.ahk"], im
        boom = vk.run_ahk_snippet("MacBoom()", include_module="IncMacroZz")
        assert boom["exit_code"] == 3 and f"{mac} line 9" in boom["errors"], boom
        # Review 2026-12-23 (F6): an uncaught error raised in the module also
        # names the snippet line that called it (the stack's first frame in
        # the snippet); one raised in the snippet itself is unchanged.
        boom = vk.run_ahk_snippet("Out(1)\nOut(2)\nMacBoom()", include_module="IncMacroZz")
        assert boom["exit_code"] == 3 and f"{mac} line 9" in boom["errors"] and \
            "called from snippet line 3" in boom["errors"] and \
            "called from snippet line 3" in boom["output"], boom
        own = vk.run_ahk_snippet("Out(1)\nx := 1\nx.NopeZz()")
        assert own["exit_code"] == 3 and "— snippet line 3" in own["errors"] and \
            "called from" not in own["errors"], own
        # A caught error from the macro's function names the real file too (E14).
        caught = vk.run_ahk_snippet("try MacBoom()\ncatch as e\n    Out(e)",
                                    include_module="IncMacroZz")
        assert caught["exit_code"] == 0 and f"{mac} line 9" in caught["output"], caught
        assert "module\\IncMacroZz" not in caught["output"], caught
        # What can't be included is refused by what it is.
        vk.create_launch_macro("Opens Pad Zz", opens="notepad.exe")
        _refused(lambda: vk.run_ahk_snippet("Out(1)", include_module="Opens Pad Zz"),
                 "only opens something", "nothing of it to include")
        (macros / "StubZz.ahk").write_text(vk.workflow_stub("Stub Zz", "StubZz"), encoding="utf-8")
        _refused(lambda: vk.run_ahk_snippet("Out(1)", include_module="Stub Zz"),
                 "workflow's generated stub")
        vk.create_ai_action("Ai Inc Zz", "Fix it.")
        _refused(lambda: vk.run_ahk_snippet("Out(1)", include_module="Ai Inc Zz"),
                 "AI action")
        _refused(lambda: vk.run_ahk_snippet("Out(1)", include_module="Nothing Here Zz"),
                 "No hotkey module or macro")


_LINT_TRAPS = '''G(v) {
    s := S(v)
    return s
}
S(v) => v
Jitter(max, extent) {
    return Max(0, extent)
}
H() {
    rb := 1
    rB := 2
    someVar := "x"
    o := {kind: "x", base: someVar}
    gui := Gui()
}
'''

_LINT_CLEAN = '''F(x) {
    count := 0
    type_ := Type(x)
    return count
}
K() {
    global x
    x := 1
    x()
}
C() {
    fn := Func("F")
    fn()
    g := (a) => a
    g(1)
    o := {}
    o.S(1)
    t := "s := S(1)"   ; s := S(1) in a comment
    hWnd := WinExist()
    WinActivate(hwnd)
    p := {base: Foo.Prototype}
    txt := "
    (
    gui := Gui()
    )"
}
AllGlobal() {
    global
    s := S(1)
}
S(v) => v
class Foo {
    S(v) => v
    M() {
        s := 1
        return s
    }
}
'''


def test_lint_warnings_name_traps():
    """E12 (2026-12-23: three lost runs in one session were traps a reading
    of the text decides). _lint_warnings is advice, never a refusal: a local
    that the same function calls by its name when that name is a function
    or class (s := S(v); gui := Gui(); a parameter max with Max(...) — all
    measured to fail at run time on 2.0.26), one variable assigned in two
    casings, and base: with a non-literal value. Quiet on legitimate code:
    a declared global, a closure, a method call, text in strings, comments
    and continuation sections, an assume-global function, a class's own
    methods, a Prototype as base — and on every .ahk file in the repo. The
    create / update / edit replies carry them as `warnings`, an edit only
    those its change added."""
    w = vk._lint_warnings(_LINT_TRAPS)
    text = "\n".join(w)
    assert len(w) == 5, w
    assert "line 2: in G(), s is a local variable (assigned on line 2), so S(...)" in text, w
    assert "in Jitter(), max is a parameter, so Max(...)" in text, w
    assert "in H(), rB and rb are the same variable" in text, w
    assert "base: someVar sets the object's PROTOTYPE" in text, w
    assert "gui is a local variable (assigned on line 14), so Gui(...)" in text, w
    assert vk._lint_warnings(_LINT_CLEAN) == [], vk._lint_warnings(_LINT_CLEAN)
    # A hotkey's braced block runs as a function (review 2026-12-23: an
    # in-process module, all of whose code is in one, got no warnings); its
    # brace may be on the next line. A one-line hotkey and a hotstring are not
    # scopes, and the block's names don't leak into the code after it.
    hk = ("^!+k:: {\n    gui := Gui()\n    gui.Show()\n}\n"
          "F9::\n{\n    max := 1\n    return Max(max, 2)\n}\n"
          "^!+j::Go()\n:*:zzq::Regards\ngui2 := Gui()\n")
    got = vk._lint_warnings(hk)
    assert len(got) == 2, got
    assert "line 2: in the ^!+k hotkey, gui is a local variable" in got[0], got
    assert "in the F9 hotkey, max is a local variable" in got[1], got
    # create_hotkey_module(isolate=False) lints the module file as saved.
    with _sandbox(reload=lambda: True) as d:
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        r = vk.create_hotkey_module("Lint Inproc Zz", "gui := Gui()\ngui.Show()", isolate=False)
        assert any("hotkey, gui is a local variable" in x for x in r.get("warnings", [])), r
    # Only what an edit added, and at most LINT_MAX with a count.
    assert vk._lint_warnings(_LINT_TRAPS, before=_LINT_TRAPS) == []
    added = _LINT_TRAPS + "T(type) {\n    return Type(type)\n}\n"
    new = vk._lint_warnings(added, before=_LINT_TRAPS)
    assert len(new) == 1 and "in T(), type is a parameter" in new[0], new
    many = "".join(f"F{i}(max) {{\n    return Max(max, 1)\n}}\n" for i in range(8))
    capped = vk._lint_warnings(many)
    assert len(capped) == vk.LINT_MAX + 1 and capped[-1] == "(and 3 more)", capped
    # Zero false warnings on the repo's own code: every tracked .ahk, and the
    # not-yet-tracked ones of lib\, templates\, tests\ (never the user's own
    # macros\ or hotkeys\, whose bugs are not this test's to fail on).
    hits = []
    try:
        listed = subprocess.run(["git", "ls-files", "*.ahk"], cwd=REAL_ROOT, capture_output=True,
                                text=True, timeout=30).stdout.split()
    except (OSError, subprocess.SubprocessError):
        listed = []
    files = {(REAL_ROOT / f).resolve() for f in listed}
    files |= {p.resolve() for sub in ("lib", "templates", "tests")
              for p in (REAL_ROOT / sub).rglob("*.ahk")}
    files = sorted(p for p in files if p.is_file())
    for p in files:
        for f in vk._lint_findings(p.read_text(encoding="utf-8-sig", errors="replace"), p):
            hits.append(f"{p.relative_to(REAL_ROOT)}: {f[3]}")
    assert len(files) > 100 and not hits, hits[:10]
    # The replies.
    with _sandbox(), _patched(make_shortcut=lambda *a, **k: None):
        (vk.REPO_ROOT / "hotkeys").mkdir(exist_ok=True)
        (vk.REPO_ROOT / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n",
                                                             encoding="utf-8")
        (vk.REPO_ROOT / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        mac = vk.create_launch_macro("Lint Mac Zz", ahk_body=_LINT_TRAPS)
        assert len(mac["warnings"]) == 5, mac
        clean = vk.create_launch_macro("Lint Clean Zz", ahk_body="F() {\n    return 1\n}\n")
        assert "warnings" not in clean, clean
        e = vk.edit_macro("Lint Mac Zz", "    return s\n", "    return s\n}\nQ(max) {\n"
                          "    return Max(max, 1)\n")
        assert e["warnings"] == [next(x for x in vk._lint_warnings(
            vk.read_macro_source("Lint Mac Zz")["source"]) if "in Q()" in x)], e
        u = vk.update_macro("Lint Mac Zz", vk.read_macro_source("Lint Mac Zz")["source"]
                            + "; same traps\n")
        assert "warnings" not in u, u
        m = vk.create_hotkey_module("Lint Mod Zz", "Z(v) {\n    s := S(v)\n    return s\n}\n"
                                    "S(v) => v\n")
        assert len(m["warnings"]) == 1 and "in Z()" in m["warnings"][0], m
        e = vk.edit_hotkey_module("Lint Mod Zz", "    return s\n", "    gui := Gui()\n"
                                  "    return s\n")
        assert len(e["warnings"]) == 1 and "gui is a local" in e["warnings"][0], e


def test_snippet_errors_name_their_place_and_explain_two_traps():
    """E14: Out(err) of a CAUGHT error prints its type, message, extra, the
    snippet line it names and its stack — it used to come out as an object
    ('@635'), its place lost (an uncaught one raised in an included module
    also names the calling snippet line: test_run_ahk_snippet_includes_a_macro).
    And two
    hints in _explain_ahk_error (measured 2026-12-23 on 2.0.26): '??' after
    an item or a property fails to load as 'Syntax error. Specifically: ??',
    and a local that hides the function its own line calls fails at run
    time as 'This local variable has not been assigned a value'."""
    got = vk.run_ahk_snippet('Inner() {\n    throw ValueError("bad", -1, "xtra")\n}\n'
                             'try Inner()\ncatch as e\n    Out(e)\n'
                             'try {\n    zz := 1\n    zz.Nope()\n} catch as e {\n    Out(e)\n}')
    assert got["exit_code"] == 0, got
    out = got["output"]
    assert out.startswith("ValueError: bad (xtra) — snippet line 4 [in Inner]"), out
    assert "\n  snippet line 2 : [Inner]" in out, out
    assert "MethodError: " in out and "— snippet line 9" in out, out
    assert "snippet.ahk (" not in out, "a stack frame of the snippet names its own line"
    # The prelude's helpers are taken names too.
    assert "_snipfmt" in vk._snippet_scope_defs() and "_sniperrtext" in vk._snippet_scope_defs()
    nn = vk.run_ahk_snippet('m := Map()\nx := m["a"] ?? 0\nOut(x)')
    assert nn["exit_code"] == 2 and "left side of ?? must be a plain variable" in nn["errors"], nn
    hid = vk.run_ahk_snippet("G(v) {\n    s := S(v)\n    return s\n}\nS(v) => v\nOut(G(1))")
    assert hid["exit_code"] == 3 and "s is assigned in that function" in hid["errors"], hid
    gui = vk.run_ahk_snippet("F() {\n    gui := Gui()\n}\nF()")
    assert gui["exit_code"] == 3 and "Gui(...) calls that variable" in gui["errors"], gui
    # A plain unset local with no call of its name gets no such hint.
    plain = vk.run_ahk_snippet("F() {\n    y := q\n    q := 1\n}\nF()")
    assert plain["exit_code"] == 3 and "calls that variable" not in plain["errors"], plain



def test_press_hotkey_resolves_a_companion_by_its_listed_name():
    """list_automations folds a companion hotkey onto its automation ('Record
    My Steps'), and press_hotkey is documented to press it — but resolved it
    only by the raw phrase or 'RecordMySteps.hotkey'."""
    entries = [{"combo": "Ctrl+Alt+Shift+W", "phrase": "record my steps (keyboard)",
                "file": "hotkeys\\RecordMySteps.hotkey.ahk", "created": ""},
               {"combo": "Ctrl+Alt+Shift+Q", "phrase": "toggle timer",
                "file": "hotkeys\\ToggleTimer.ahk", "created": ""}]
    with _patched(get_bridge_map=lambda: {"entries": entries, "free_keys": [],
                                          "reserved_keys": []}):
        assert vk.resolve_bridge("Record My Steps")["key"] == "W"
        assert vk.resolve_bridge("RecordMySteps")["key"] == "W"
        assert vk.resolve_bridge("Toggle Timer")["key"] == "Q"


def test_reload_notes_are_consistent():
    """'Did the reload happen' used to be worded four ways, two of them wrong
    ('not running' when the reload was refused), and tools that never reload
    returned a bare reloaded:false with no note."""
    subj = "the hotkey"
    assert "is live now" in vk._reload_note("reloaded", subj)
    assert "isn't running" in vk._reload_note("not_running", subj) and \
        "VoiceKitLauncher.ahk" in vk._reload_note("not_running", subj)
    assert "refused" in vk._reload_note("refused", subj)
    orig_err = vk._LAST_RELOAD_ERROR
    try:
        for stub, want in ((lambda: "refused", "refused"), (lambda: True, "reloaded"),
                           (lambda: "not_running", "not_running")):
            with _patched(reload_voicekit=stub):
                got = vk._reload_outcome(subj)
                assert got["reload_status"] == want and \
                    got["reloaded"] is (want == "reloaded"), got
        vk._LAST_RELOAD_ERROR = "files won't load"
        with _patched(reload_voicekit=lambda: False):       # an old-style bool stub
            assert vk._reload_outcome(subj)["reload_status"] == "refused"
        vk._LAST_RELOAD_ERROR = ""
        with _patched(reload_voicekit=lambda: False):
            assert vk._reload_outcome(subj)["reload_status"] == "not_running"
    finally:
        vk._LAST_RELOAD_ERROR = orig_err
    # Tools whose result never depends on a reload carry no reload field at
    # all (not a bare reloaded:false), and no fixed note saying so.
    with _sandbox(), _patched(make_shortcut=lambda *a, **k: None):
        got = vk.create_launch_macro("Note Probe Zz", ahk_body='TrayTip("x")')
        assert not {"reloaded", "reload_status", "note"} & set(got), got
    # A reload's reply: reload_status, and its sentence in note only when it
    # is news (anything but a reload that worked); never reload_note too.
    ok = vk._reload_reply({"reload_status": "reloaded", "reload_note": "x is live now."})
    assert ok == {"reload_status": "reloaded"}, ok
    off = vk._reload_reply({"reload_status": "not_running",
                            "reload_note": vk._reload_note("not_running", subj)}, "Also this.")
    assert off["note"].startswith("VoiceKit isn't running") and off["note"].endswith("Also this."), off
    assert "reload_note" not in off and "reloaded" not in off, off


def test_server_schema_matches_the_writer():
    """server.py's WorkflowStep carries hand-written Literals for the step
    types, conditions and move positions — item 4 of the five-way lockstep,
    which no test compared. (Skipped when the MCP add-on isn't installed.)"""
    import typing
    try:
        import server
    except ImportError:
        print("      (skipped: fastmcp not importable — the MCP add-on isn't installed)")
        return

    with _sandbox():     # every create_workflow below must be refused; if one isn't, it lands here
        def literal_values(ann):
            if typing.get_origin(ann) is typing.Literal:
                return set(typing.get_args(ann))
            for a in typing.get_args(ann):
                if typing.get_origin(a) is typing.Literal:
                    return set(typing.get_args(a))
            raise AssertionError(f"no Literal in {ann}")

        f = server.WorkflowStep.model_fields
        assert literal_values(f["type"].annotation) == set(vk.STEP_TYPES)
        assert literal_values(f["condition"].annotation) == set(vk.WAIT_CONDS)
        assert literal_values(f["position"].annotation) == set(vk.MOVE_POSITIONS)
        # to_abc only maps; the writer owns the rules and names the step.
        abc = server.WorkflowStep(type="click", window="ahk_exe x.exe").to_abc()
        try:
            vk.create_workflow("Schema Probe Zz", [("wait", "100", "", ""), abc])
            assert False
        except vk.VoiceKitError as e:
            assert str(e).startswith("Step 2:") and "element name" in str(e), e
        assert server.WorkflowStep(type="drag", window="w", xy="1, 2, 3 ,4").to_abc() == \
            ("drag", "w", "", "1,2,3,4")
        assert server.WorkflowStep(type="waitfor", window="w", condition="textvisible",
                                   element="Done", seconds=5).to_abc() == \
            ("waitfor", "w", "Done", "textvisible,5")
        assert server.WorkflowStep(type="capture", label="Invoice Data", command="python invoice.py",
                                   seconds=90).to_abc() == ("capture", "Invoice Data", "python invoice.py", "90")
        assert server.WorkflowStep(type="capture", label="Inv", command="x").to_abc() == \
            ("capture", "Inv", "x", "")
        assert server.WorkflowStep(type="fill", window="w", element="Amount#2",
                                   value="{{Box 1}}").to_abc() == ("fill", "w", "Amount#2", "{{Box 1}}")
        assert server.WorkflowStep(type="fill", window="w", element="Memo", value="").to_abc() == \
            ("fill", "w", "Memo", "")
        abc = server.WorkflowStep(type="fill", window="w", element="Amount").to_abc()   # no value
        try:
            vk.create_workflow("Schema Probe Zz", [abc])
            assert False, "a fill with no value must be refused, not turned into a clear"
        except vk.VoiceKitError as e:
            assert "needs a value" in str(e), e
        assert server.WorkflowStep(type="module", module="send number", seconds=120).to_abc() == \
            ("module", "send number", "120", "")
        assert server.WorkflowStep(type="module", module="x").to_abc() == ("module", "x", "", "")
        abc = server.WorkflowStep(type="module").to_abc()                    # no module
        try:
            vk.create_workflow("Schema Probe Zz", [abc])
            assert False
        except vk.VoiceKitError as e:
            assert "needs the hotkey module" in str(e), e
        abc = server.WorkflowStep(type="capture", label="Inv").to_abc()      # no command
        try:
            vk.create_workflow("Schema Probe Zz", [abc])
            assert False
        except vk.VoiceKitError as e:
            assert "needs a command" in str(e), e
        # The file steps: waitfile's separate folder + pattern join into <where>
        # (and the two joins the engine would read differently are refused while
        # the halves are still apart); rename/move map their own fields.
        W = server.WorkflowStep
        assert W(type="waitfile", label="Download").to_abc() == ("waitfile", "Download", "", "")
        assert W(type="waitfile", label="D", pattern="*.pdf", seconds=30).to_abc() == \
            ("waitfile", "D", "*.pdf", "30")
        assert W(type="waitfile", label="D", folder=r"C:\Scans").to_abc() == ("waitfile", "D", r"C:\Scans", "")
        assert W(type="waitfile", label="D", folder="C:\\Scans\\", pattern="st?.pdf").to_abc() == \
            ("waitfile", "D", r"C:\Scans\st?.pdf", "")
        assert W(type="waitfile", label="D", folder='"C:\\Scans"', pattern="*").to_abc()[2] == \
            "C:\\Scans\\*", "one pair of quotes around the folder is dropped before the join"
        assert W(type="waitfile", label="D", folder="C:\\", pattern="*.pdf").to_abc()[2] == r"C:\*.pdf"
        for folder, pattern, needle in ((r"C:\Scans", "statement.pdf", "statement*.pdf"),
                                        (r"C:\Scans\*.pdf", None, "`pattern`")):
            try:
                W(type="waitfile", label="D", folder=folder, pattern=pattern).to_abc()
                assert False, (folder, pattern)
            except ValueError as e:
                assert needle in str(e), e
        assert vk.where_parts(W(type="waitfile", label="D", folder=r"C:\A b", pattern="*.pdf")
                              .to_abc()[2]) == {"folder": r"C:\A b", "pattern": "*.pdf", "downloads": False}
        assert W(type="renamefile", file="{{Download}}", new_name="{{date}} W-2").to_abc() == \
            ("renamefile", "{{Download}}", "{{date}} W-2", "")
        assert W(type="movefile", file="{{Download}}", folder=r"C:\C\{{Client}}", create=True).to_abc() == \
            ("movefile", "{{Download}}", r"C:\C\{{Client}}", "create")
        assert W(type="movefile", file="{{Download}}", folder=r"C:\C").to_abc() == \
            ("movefile", "{{Download}}", r"C:\C", "")
        abc = W(type="renamefile", file="{{Download}}").to_abc()               # no new name
        try:
            vk.create_workflow("Schema Probe Zz", [abc])
            assert False
        except vk.VoiceKitError as e:
            assert str(e).startswith("Step 1: Type the new name"), e
        # A field a file step doesn't use is refused by NAME (a rename given a
        # folder must not silently become a rename in place), never echoing a
        # value; a waitfile folder error never echoes the folder.
        for kw, needle in (({"type": "renamefile", "file": "{{D}}", "new_name": "n",
                             "folder": r"C:\Zebra"}, "a 'renamefile' step doesn't take folder"),
                           ({"type": "movefile", "file": "{{D}}", "folder": r"C:\x",
                             "new_name": "Quokka"}, "a 'movefile' step doesn't take new_name"),
                           ({"type": "waitfile", "label": "D", "file": r"C:\Zebra\a.pdf",
                             "create": True}, "a 'waitfile' step doesn't take file, create"),
                           ({"type": "waitfile", "label": "D", "folder": r"C:\Zebra\Quokka*"},
                            "`pattern`")):
            try:
                W(**kw).to_abc()
                assert False, kw
            except ValueError as e:
                assert needle in str(e) and "Zebra" not in str(e) and "Quokka" not in str(e), e
        assert W(type="movefile", file="{{D}}", folder=r"C:\x", create=False).to_abc() == \
            ("movefile", "{{D}}", r"C:\x", "")
        # The tool's own step errors go through the privacy pipeline.
        sp = server._protect_error
        seen = []
        server._protect_error = lambda msg, fn, known=None: seen.append((msg, fn)) or "PROTECTED"
        try:
            try:
                getattr(server.create_workflow, "fn", server.create_workflow)("Schema Probe Zz", [W(type="renamefile", file="{{D}}",
                                                                new_name="n", folder=r"C:\x")])
                assert False
            except Exception as e:      # noqa: BLE001
                assert str(e) == "PROTECTED", e
        finally:
            server._protect_error = sp
        assert seen and seen[0][1] == "create_workflow" and seen[0][0].startswith("Step 1: "), seen


def test_server_tool_defaults_match_the_writer():
    """Every tool parameter the writer function also has carries the writer's
    default, and is optional or required on both sides alike: the server's
    signature is what a caller sees, the writer's is what runs, and the two
    drifted (read_log's tail, read_workflow_sheet's rows, list_processes,
    dump_uia_tree's max_lines, delete_automation's type)."""
    import asyncio
    import inspect
    server = _server_or_none()
    if server is None:
        return
    # read_reference maps an omitted name/find (None) to the writer's "".
    allowed = {("read_reference", "name"), ("read_reference", "find")}
    bad = []
    for tool in asyncio.run(server.mcp.list_tools()):
        fn, w = getattr(tool, "fn", None), getattr(vk, tool.name, None)
        if fn is None or w is None:
            continue
        sp, wp = inspect.signature(fn).parameters, inspect.signature(w).parameters
        for p, s in sp.items():
            if p not in wp or (tool.name, p) in allowed:
                continue
            sd, wd = s.default, wp[p].default
            if (sd is inspect.Parameter.empty) != (wd is inspect.Parameter.empty) or sd != wd:
                bad.append(f"{tool.name}.{p}: server {sd!r}, writer {wd!r}")
    assert not bad, bad


def test_workflow_step_refuses_fields_its_type_doesnt_use():
    """A field the step's type doesn't use is refused by name (never its
    value), for every type: a set given text= used to save an empty value and
    a waitwin given ms= the 10 s default, without a word. An unknown field is
    refused by the schema itself. The field table is the one the step
    schema's docstring is generated from."""
    server = _server_or_none()
    if server is None:
        return
    W = server.WorkflowStep
    fields = set(W.model_fields) - {"type"}
    assert set(server._STEP_FIELDS) == set(vk.STEP_TYPES), "every step type has a field list"
    for t, used in server._STEP_FIELDS.items():
        assert set(used) <= fields, (t, used)
        assert t in W.__doc__, f"the step docstring must list '{t}'"
    assert "read_reference('workflow-steps')" in W.__doc__
    for kw, needle in (({"type": "set", "label": "Greeting", "text": "Zebra"},
                        "a 'set' step doesn't take text — it uses label, value"),
                       ({"type": "collect", "label": "Total", "text": "Zebra"},
                        "a 'collect' step doesn't take text"),
                       ({"type": "waitwin", "window": "w", "ms": 5000},
                        "a 'waitwin' step doesn't take ms — it uses window, seconds"),
                       ({"type": "focus", "window": "w", "target": "Zebra.exe"},
                        "a 'focus' step doesn't take target"),
                       ({"type": "capture", "label": "C", "command": "x", "ms": 100},
                        "a 'capture' step doesn't take ms"),
                       ({"type": "ask", "label": "Name", "value": "Smith"},
                        "an 'ask' step doesn't take value"),
                       ({"type": "endif", "window": "Zebra"},
                        "an 'endif' step doesn't take window — it takes no fields")):
        try:
            W(**kw).to_abc()
            assert False, kw
        except ValueError as e:
            assert needle in str(e) and "Zebra" not in str(e) and "Smith" not in str(e), e
    # element stays accepted on waitfor/if with any condition (dropped where unused).
    assert W(type="waitfor", window="w", condition="winexists", element="x").to_abc() == \
        ("waitfor", "w", "", "winexists")
    assert W(type="if", window="w", condition="textvisible", element="No matches").to_abc() == \
        ("if", "w", "No matches", "textvisible")
    # What a client fills in as a harmless default ("", false, 0) carries
    # nothing and is not a stray field; true, a number or text still is.
    assert W(type="run", target="calc.exe", window="").to_abc() == ("run", "calc.exe", "", "")
    assert W(type="click", window="w", element="OK", create=False, seconds=0, ms=0, text="",
             xy="").to_abc() == ("click", "w", "OK", "")
    for kw, needle in (({"type": "click", "window": "w", "create": True}, "doesn't take create"),
                       ({"type": "click", "window": "w", "seconds": 5}, "doesn't take seconds"),
                       ({"type": "close", "window": "w", "ms": -1}, "doesn't take ms"),
                       ({"type": "set", "label": "a", "value": "b", "text": " "},
                        "doesn't take text")):
        try:
            W(**kw).to_abc()
            assert False, kw
        except ValueError as e:
            assert needle in str(e), (kw, e)
    from pydantic import ValidationError
    for model, kw in ((W, {"type": "waitwin", "window": "w", "timeout": 5}),
                      (server.SpliceEdit, {"old_string": "a", "new_string": "b", "count": 2})):
        try:
            model(**kw)
            assert False, kw
        except ValidationError as e:
            assert "extra_forbidden" in str(e) or "Extra inputs" in str(e), e
    assert W.model_json_schema().get("additionalProperties") is False


def test_read_workflow_steps_round_trip_through_create_workflow():
    """read_workflow returns each step in create_workflow's named fields (the
    inverse of to_abc, empty fields left out), so read -> change -> send back
    saves the same file. Every STEPS row maps back exactly; a sandboxed
    create -> read -> create reproduces the steps file byte for byte; a line
    the fields can't express (hand-edited) is shown raw, and a stored password
    suggestion stays (hidden)."""
    server = _server_or_none()
    if server is None:
        return
    W = server.WorkflowStep
    for abc in STEPS:
        d = server._from_abc(*abc)
        assert W(**d).to_abc() == tuple(abc), (abc, d)
        assert server._step_for_caller(dict(zip(("type", "a", "b", "c"), abc))) == d, abc
    assert server._from_abc("click", "w", "OK", "") == {"type": "click", "window": "w", "element": "OK"}
    assert server._from_abc("fill", "w", "Memo", "") == \
        {"type": "fill", "window": "w", "element": "Memo", "value": ""}, "'' clears a box: kept"
    assert server._from_abc("wait", "600-1400") == {"type": "wait", "ms": 600, "ms_max": 1400}
    assert server._from_abc("waitfor", "w", "Done", "textvisible,5") == \
        {"type": "waitfor", "window": "w", "element": "Done", "condition": "textvisible", "seconds": 5}
    assert server._from_abc("movefile", "{{D}}", r"C:\x", "create")["create"] is True
    raw = server._step_for_caller({"type": "waitwin", "a": "w", "b": "soon", "c": ""})
    assert raw == {"type": "waitwin", "a": "w", "b": "soon", "c": "", "raw": True}, raw
    wf_libs = ("_Common.ahk", "Workflow.ahk", "Acc.ahk", "UIA.ahk", "Clip.ahk", "ExplorerSel.ahk")
    with _sandbox(libs=wf_libs) as d, _patched(make_shortcut=lambda *a, **k: None):
        # Every fixture row the writer accepts on its own (module steps need
        # a registered module; some fixture paths are refused by design).
        steps = [s for s in STEPS if s[0] != "module"]
        for _ in range(len(steps)):
            try:
                vk.create_workflow("Round Trip Zz", steps)
                break
            except vk.VoiceKitError as e:
                m = re.match(r"Step (\d+):", str(e))
                assert m, e
                del steps[int(m.group(1)) - 1]
        assert len(steps) >= 25, len(steps)
        f = d / "workflows" / "RoundTripZz.steps.txt"
        before = f.read_bytes()
        got = server.read_workflow("Round Trip Zz")
        assert "steps_note" not in got and not any(s.get("raw") for s in got["steps"]), got
        assert all(set(s) <= set(W.model_fields) for s in got["steps"]), got["steps"]
        server.create_workflow("Round Trip Zz", [W(**s) for s in got["steps"]])
        assert f.read_bytes() == before, "create -> read -> create must save the same bytes"
        (d / "workflows" / "PwProbeZz.steps.txt").write_text(
            "; p\nask|Password|hunter2|\nwaitwin|w|soon|\n", encoding="utf-8")
        pw = server.read_workflow("Pw Probe Zz")
        # A password can't have a suggestion (create_workflow refuses one), so
        # the stored one is left out of the step and steps_note says so once.
        assert pw["steps"][0] == {"type": "ask", "label": "Password"}, pw["steps"]
        assert pw["steps"][1].get("raw") and "Step(s) 2" in pw["steps_note"], pw
        assert "Step(s) 1: a password ask" in pw["steps_note"], pw["steps_note"]
        assert "hunter2" not in json.dumps(pw), pw
        # ... and the steps go back as they are once the raw line is rewritten.
        back = [pw["steps"][0], {"type": "waitwin", "window": "w"}]
        server.create_workflow("Pw Probe Zz", [W(**s) for s in back])
        saved = (d / "workflows" / "PwProbeZz.steps.txt").read_text(encoding="utf-8-sig")
        assert "ask|Password||" in saved and "hunter2" not in saved, saved
        # A non-password ask keeps its suggestion, (hidden) or not.
        (d / "workflows" / "NotPwZz.steps.txt").write_text(
            "; p\nask|Client|Smith|\n", encoding="utf-8")
        np = server.read_workflow("Not Pw Zz")
        assert np["steps"][0] == {"type": "ask", "label": "Client", "suggestion": "Smith"}, np
        assert "steps_note" not in np, np


def test_master_liveness_reads_the_status_file():
    """health() rides on every tool response and used to spawn a PowerShell
    CIM scan each time (~0.5 s, measured). The master already publishes its
    pid and a 5-second heartbeat; _master_alive checks that pid through
    kernel32 instead, and only an ambiguous answer falls back to the scan."""
    with _sandbox() as d:
        ini = d / "logs" / "master-status.ini"

        def status(**kv):
            body = "[Master]\r\n" + "".join(f"{k}={v}\r\n" for k, v in kv.items())
            ini.write_bytes(b"\xff\xfe" + body.encode("utf-16-le"))

        assert vk._master_alive() is None, "no status file: can't tell"
        now = time.strftime("%Y%m%d%H%M%S")
        probe = d / "alive.ahk"
        probe.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                         'DllCall("Sleep", "UInt", 30000)\n', encoding="utf-8")
        p = subprocess.Popen([vk.AHK_EXE, str(probe)])
        try:
            status(pid=p.pid, heartbeat=now, clean_exit=0)
            assert vk._master_alive() is True

            def no_scan():
                raise AssertionError("health() must not fall back to the process scan")
            with _patched(_ahk_processes=no_scan):
                t0 = time.perf_counter()
                h = vk.health()
                took = time.perf_counter() - t0
            # Loose bound: the real guarantee is "no scan"; this only catches
            # something heavy creeping back in (a scan costs ~0.5 s).
            assert h["master_running"] is True and took < 2.0, (h, took)
            status(pid=p.pid, heartbeat="20200101000000", clean_exit=0)
            assert vk._master_alive() is None, "alive pid, stale heartbeat: ambiguous"
            import os
            status(pid=os.getpid(), heartbeat=now, clean_exit=0)
            assert vk._master_alive() is False, "a pid running something else isn't the master"
        finally:
            p.kill()
            p.wait(timeout=10)
        status(pid=p.pid, heartbeat="20200101000000", clean_exit=0)
        assert vk._master_alive() is False, "a dead pid with a stale heartbeat is a dead master"
        status(pid=p.pid, heartbeat=now, clean_exit=1)
        assert vk._master_alive() is False, "a dead pid that exited cleanly is a dead master"
        # Dead pid, FRESH heartbeat, no clean exit: a reload mid-handover
        # (Force killed the old master, the new one hasn't written its pid).
        # Not "definitely down" — the scan decides, and finds no sandbox master.
        status(pid=p.pid, heartbeat=now, clean_exit=0)
        assert vk._master_alive() is None, "the reload handover must not read as 'not running'"
        assert vk.voicekit_running() is False
        # ...and it is NAMED: health says restarting, and a caller that needs
        # the hotkeys (press_hotkey) waits for the new master, then says
        # "restarting" rather than "not running" if it never reports in.
        assert vk._master_restarting() is True
        assert vk.health().get("master_restarting") is True
        t0 = time.perf_counter()
        assert vk._await_master_after_restart(0.5) is False
        assert time.perf_counter() - t0 >= 0.45, "the restart wait must actually wait"
        (d / "bridge-map.txt").write_text(
            "; map\nCtrl+Alt+Shift+Q|zz probe|hotkeys\\ZzProbe.ahk|x\n", encoding="utf-8")
        with _patched(_await_master_after_restart=lambda: False):
            try:
                vk.press_hotkey("Q")
                assert False, "press_hotkey mid-restart must not claim a press"
            except vk.VoiceKitError as e:
                assert "restarting" in str(e), e
        for kv in ({"clean_exit": 1}, {"heartbeat": "20200101000000"}):
            status(**{"pid": p.pid, "heartbeat": now, "clean_exit": 0, **kv})
            assert vk._master_restarting() is False, kv
            assert vk._await_master_after_restart(5) is None, "no restart: no wait"
            assert "master_restarting" not in vk.health()


def _run_bare_ahk(body: str, timeout: int = 30) -> str:
    """Run a script with NO VoiceKit includes (so only true built-ins exist)
    and return what it FileAppend-ed to its report file."""
    with tempfile.TemporaryDirectory() as d:
        rep = Path(d) / "out.txt"
        script = Path(d) / "bare.ahk"
        script.write_text("#Requires AutoHotkey v2.0\n#SingleInstance Off\n"
                          + body.replace("__OUT__", str(rep)) + "\nExitApp(0)\n",
                          encoding="utf-8-sig")
        subprocess.run([vk.AHK_EXE, "/ErrorStdOut=UTF-8", str(script)],
                       capture_output=True, timeout=timeout)
        return vk._read_text_any(rep) if rep.exists() else ""


def _builtins_resolved(names) -> dict:
    """{name_lower: Type} for each name, resolved in a bare AutoHotkey v2
    process — 'Func' / 'Class' for a real built-in, 'ERR' otherwise."""
    with tempfile.TemporaryDirectory() as d:
        lst = Path(d) / "names.txt"
        lst.write_text("\n".join(names), encoding="utf-8", newline="")
        out = _run_bare_ahk(
            'for n in StrSplit(FileRead("' + str(lst) + '", "UTF-8"), "`n", "`r ") {\n'
            '    if (n = "")\n'
            '        continue\n'
            '    try t := Type(%n%)\n'
            '    catch\n'
            '        t := "ERR"\n'
            '    FileAppend(n "|" t "`n", "__OUT__", "UTF-8")\n'
            '}')
    return {ln.split("|")[0].lower(): ln.split("|")[1]
            for ln in out.splitlines() if "|" in ln}


def test_load_error_names_the_line_of_the_callers_ahk_body():
    """A load error in a body or macro made from ahk_body
    named a line of the generated file (header included). The reply now adds
    the matching line of the code the caller sent."""
    bad = 'x := 1\ny := 2\nz := "unterminated'
    with _sandbox(reload=lambda: False) as d, _patched(make_shortcut=lambda *a, **k: None):
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        _raises(lambda: vk.create_hotkey_module("Bad Line Zz", bad),
                "That is line 3 of your ahk_body", exc=vk.VoiceKitError)
        _raises(lambda: vk.create_launch_macro("Bad Line Mac Zz", ahk_body="\n\n" + bad),
                "That is line 5 of your ahk_body", exc=vk.VoiceKitError)
        assert not vk._macro_file("BadLineMacZz").exists()


def test_load_error_explains_name_clash():
    """WP1 (the extraction feedback): a top-level `LOG := ...` failed with "This Func
    cannot be used as an output variable. Specifically: LOG" and nothing said
    Log is an AutoHotkey BUILT-IN — or that Notify comes from lib\\_Common.ahk,
    or that Out is run_ahk_snippet's own helper. Every user-facing load error
    now carries a Hint line naming the owner; the raw error stays first."""
    # The curated built-in list is real: every name resolves in a bare v2.
    got = _builtins_resolved(sorted(vk.AHK_BUILTINS))
    bad = [n for n in sorted(vk.AHK_BUILTINS) if got.get(n) not in ("Func", "Class")]
    assert not bad, f"not AutoHotkey built-ins on this interpreter: {bad}"
    for n in vk._AHK_BUILTIN_CLASSES:
        assert got.get(n) == "Class", (n, got.get(n))

    with _sandbox(), _patched(make_shortcut=lambda *a, **k: None):
        common = (vk.REPO_ROOT / "lib" / "_Common.ahk").read_text(encoding="utf-8-sig")
        notify_line = next(i for i, ln in enumerate(common.splitlines(), 1)
                           if ln.startswith("Notify("))
        # (1) Built-in: Log (which _Common also defines — the name is taken
        # either way, and the hint says both).
        try:
            vk.create_launch_macro("Clash Log Zz", ahk_body='LOG := "x"')
            assert False, "LOG := must fail to load"
        except vk.VoiceKitError as e:
            msg = str(e)
            assert "Specifically: LOG" in msg or "Specifically: Log" in msg, msg
            assert "built-in" in msg and "Hint:" in msg and "logText" in msg, msg
            assert msg.index("==>") < msg.index("Hint:"), "the raw error stays first"
        assert not (vk.REPO_ROOT / "macros" / "ClashLogZz.ahk").exists()
        # (2) Notify from lib\_Common.ahk, with its real line number.
        try:
            vk.create_launch_macro("Clash Notify Zz", ahk_body="Notify := 1")
            assert False
        except vk.VoiceKitError as e:
            assert f"lib\\_Common.ahk line {notify_line}" in str(e), str(e)
        # (3) A function-local variable of the same name still loads.
        got = vk.create_launch_macro("Local Log Zz",
                                     ahk_body="F() {\n    log := 1\n    return log\n}\nF()")
        assert got["voice_phrase"] == "open Local Log Zz", got

    # A plain file with no includes: Log is purely the built-in.
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "bare.ahk"
        p.write_text("#Requires AutoHotkey v2.0\nLOG := 1\n", encoding="utf-8-sig")
        ok, err = vk.validate_ahk(str(p))
        assert not ok
        hint = vk._explain_ahk_error(err, script=p)
        assert "an AutoHotkey built-in function" in hint, hint
        # _error_module (the quarantine parser) still reads an explained error.
        fake = hint.replace(str(p), r"C:\VK\hotkeys\Zz.ahk")
        with _patched(REPO_ROOT=Path(r"C:\VK")):
            assert vk._error_module(fake) == r"hotkeys\Zz.ahk", fake
        assert vk._explain_ahk_error(hint) == hint, "explaining twice adds nothing"
        assert vk._explain_ahk_error("some other error") == "some other error"

    # (4) Out, the snippet prelude's helper.
    got = vk.run_ahk_snippet("out := 1")
    assert got["exit_code"] == 2, got
    assert "Out() helper run_ahk_snippet predefines" in got["errors"], got
    # A declaration clash names the OTHER definition, not the snippet's own.
    got = vk.run_ahk_snippet("Notify(a) {\n}")
    assert got["exit_code"] == 2 and "lib\\_Common.ahk line" in got["errors"], got
    # Function-local: fine.
    got = vk.run_ahk_snippet("F() {\n    log := 1\n    return log\n}\nOut(F())")
    assert got["exit_code"] == 0 and got["output"] == "1", got
    # (5) v1-style doubled quotes.
    for code in ('x := "a ""b"""', 'MsgBox "a""b"'):
        got = vk.run_ahk_snippet(code)
        assert got["exit_code"] == 2 and "backtick" in got["errors"], (code, got)
    # Runtime clashes (exit 3) are explained too.
    got = vk.run_ahk_snippet("x := Log + 1")
    assert got["exit_code"] == 3 and "Hint:" in got["errors"] and "'Log'" in got["errors"], got
    got = vk.run_ahk_snippet("F(max) {\n    return Max(1, max)\n}\nOut(F(2))")
    assert got["exit_code"] == 3 and "hides the function" in got["errors"], got
    # A load-time #Warn is a MODAL MsgBox: an unset variable or unreachable
    # code used to wedge the snippet for the whole timeout with no report.
    got = vk.run_ahk_snippet("Out(1)\nreturn", 10)
    assert got["exit_code"] == 0 and got["output"] == "1", got
    got = vk.run_ahk_snippet("Out(zzUnset)", 10)
    assert got["exit_code"] == 3 and "zzUnset" in got["errors"], got
    # A called string isn't a hidden function: no false Max-trap hint.
    got = vk.run_ahk_snippet('foo := "abc"\nfoo()')
    assert got["exit_code"] == 3 and "Hint:" not in got["errors"], got
    # The snippet's throwaway path (and with it the user name) is gone.
    for g in (vk.run_ahk_snippet("out := 1"), vk.run_ahk_snippet("x := Log + 1")):
        assert "snippet.ahk" in g["errors"] or "snippet line" in g["errors"], g
        assert tempfile.gettempdir().lower() not in g["errors"].lower(), g
        assert os.environ.get("USERPROFILE", "?").lower() not in g["errors"].lower(), g


def test_instructions_names_exist():
    """The FastMCP instructions list the names a caller's AHK code can't
    reuse. They are generated from the libraries at server start, and every
    name listed must really be taken: a VoiceKit definition in lib\\ (or the
    snippet's Out), or an AutoHotkey built-in on the installed interpreter."""
    text = vk.server_instructions()

    def listed(label: str) -> list[str]:
        line = next(ln for ln in text.splitlines() if ln.startswith(label))
        body = line[len(label):].split(" (and every")[0].rstrip(".")
        return [w.strip() for w in body.split(",") if w.strip()]
    builtins = listed("AutoHotkey built-ins:")
    ours = listed("VoiceKit functions:")
    fams = listed("VoiceKit prefix families (every name starting with):")
    assert "Log" in builtins and "Out" in ours and "Notify" in ours, text
    for f in ("Uia*", "Browser*", "Body*", "Hotkey*", "Bridge*", "Master*", "Wf*"):
        assert f in fams, (f, fams)
    got = _builtins_resolved(builtins)
    assert all(got.get(b.lower()) in ("Func", "Class") for b in builtins), got
    defs = set()
    for f in (REAL_ROOT / "lib").glob("*.ahk"):
        defs |= {m.group(1) for m in re.finditer(r"(?m)^([A-Za-z_]\w*)\(.*\)\s*(?:\{|=>)",
                                                 f.read_text(encoding="utf-8-sig"))}
    prelude = {m.group(1) for m in re.finditer(r"(?m)^([A-Za-z_]\w*)\(.*\)\s*\{",
                                               vk._SNIPPET_PRELUDE)}
    missing = [n for n in ours if n not in defs | prelude]
    assert not missing, f"instructions list names no library defines: {missing}"
    for f in fams:
        assert any(d.startswith(f[:-1]) for d in defs), f"no definition starts with {f}"
    for must in ("`\"", "single quotes", "edit_hotkey_module", "update_macro",
                 "server_info", "%USERPROFILE%", "_Common.ahk", "Browser.ahk",
                 # 2026-10-01: the quiet-harness capabilities, discoverable
                 # without reading every docstring, and the honest cap.
                 "run_process", "background=True", "read_job", "test=True", "VkResult",
                 "list_processes", "check_path", "unmask=[", f"over {vk.max_wait_s()} s",
                 "prefixes", "re-list",
                 # 2026-10-12: where the library function lists live.
                 "read_reference('uia')", "find=",
                 # The depth lives in the guides; the instructions point there
                 # (what moved is asserted in test_guide_references_are_served).
                 "read_reference('privacy')", "read_reference('testing')",
                 "workflow-steps", "batch", "modules", "processes", "fixture under %TEMP%",
                 "Never delete-and-recreate"):
        assert must in text, must
    # About 10% above the 2,702 characters of 2026-11-27: a real budget,
    # since every session pays for this text. New text replaces old text.
    assert len(text) < 3000, f"instructions load every session — keep them short ({len(text)})"
    try:
        import server
    except ImportError:
        print("      (server half skipped: fastmcp not importable)")
        return
    assert server.mcp.instructions == text


def test_server_info_and_version():
    """WP10: which server is this? VERSION (build-stamped in an install, which
    has no .git), a stale-code flag when server.py / voicekit_writer.py
    changed after the server started, and server_info — other server
    processes and every client config that registers VoiceKit, the likely
    cause of "two sets of VoiceKit tool names"."""
    assert (REAL_ROOT / "VERSION").exists(), "the repo ships a VERSION file"
    assert vk.VERSION == vk.read_version(REAL_ROOT) and vk.VERSION != "unknown"
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assert vk.read_version(root) == "unknown"
        (root / "VERSION").write_text("9.9.9-test\n", encoding="utf-8")
        assert vk.read_version(root) == "9.9.9-test", "no .git: the file as written"
        (root / "VERSION").write_text("9.9.9+abc1234.20260930\n", encoding="utf-8")
        assert vk.read_version(root) == "9.9.9+abc1234.20260930", "a stamp is final"
    build = (REAL_ROOT / "build" / "Build-Installer.ps1").read_text(encoding="utf-8")
    assert "'VERSION'" in build and "rev-parse --short HEAD" in build, \
        "the installer build must stamp VERSION into the staged copy"

    with _sandbox():
        h = vk.health()
        assert h["version"] == vk.VERSION and h["install_root"] == str(vk.REPO_ROOT), h
        assert h["server_stale"] is False, h
        first = next(iter(vk._CODE_STAMPS))
        with _patched(_CODE_STAMPS={**vk._CODE_STAMPS, first: 1}):
            h = vk.health()
            assert h["server_stale"] is True and "reconnect" in h.get("note", ""), h
            # server_info's own reply carries version, install_root and
            # server_stale (so they arrive even when the health block can't
            # be built); the stale-code note stays in that block.
            with _patched(_python_processes=lambda: [], _client_config_files=lambda: []):
                si = vk.server_info()
            assert si["server_stale"] is True and si["version"] == vk.VERSION \
                and si["install_root"].endswith(vk.REPO_ROOT.name), si
            assert "started before its code changed" not in si["note"], si["note"]

    # One server per registration: a venv launcher and its child fold into
    # one entry; this process is marked; a non-VoiceKit server.py is ignored.
    me, parent = os.getpid(), os.getppid()
    srv = str(REAL_ROOT / "mcp" / "server.py")
    rows = [
        {"pid": 101, "ppid": 1, "cmd": f"venv\\python.exe {srv}", "started": "a"},
        {"pid": 102, "ppid": 101, "cmd": f"python.exe {srv}", "started": "a"},
        {"pid": parent, "ppid": 1, "cmd": f'"venv\\python.exe" "{srv}"', "started": "b"},
        {"pid": me, "ppid": parent, "cmd": f'python.exe "{srv}"', "started": "b"},
        {"pid": 300, "ppid": 1, "cmd": r"python.exe C:\other\thing\server.py", "started": "c"},
    ]
    got = vk._mcp_server_processes(rows)
    assert [g["pids"] for g in got] == [[101, 102], sorted({parent, me})], got
    assert [g["this_server"] for g in got] == [False, True], got
    assert got[0]["script"] == srv, got

    # Client configs: every VoiceKit registration, with command + args only
    # (never env — it can hold secrets), and whether it points at this install.
    with tempfile.TemporaryDirectory() as d:
        code_cfg = Path(d) / ".claude.json"
        code_cfg.write_text(json.dumps({
            "mcpServers": {"voicekit": {"command": "py.exe", "args": [srv],
                                        "env": {"SECRET_TOKEN": "hunter2"}},
                           "other": {"command": "node", "args": ["x.js"]}},
            "projects": {"C:/p": {"mcpServers": {"VoiceKit-dev": {
                "command": "py.exe", "args": [r"D:\elsewhere\voicekit\mcp\server.py"]}}}},
        }), encoding="utf-8")
        desk = Path(d) / "claude_desktop_config.json"
        desk.write_text(json.dumps({"mcpServers": {"voicekit": {
            "command": "py.exe", "args": [srv]}}}), encoding="utf-8")
        with _patched(_client_config_files=lambda: [("Claude Code (user)", code_cfg),
                                                    ("Claude Desktop", desk),
                                                    ("missing", Path(d) / "nope.json")],
                      _python_processes=lambda: rows):
            info = vk.server_info()
    assert info["server_pid"] == me and info["version"] == vk.VERSION, info
    # A running server's script and interpreter stand for its command line.
    assert info["running_servers"] and all(
        "command" not in s and s["script"] for s in info["running_servers"]), info
    assert [s["python"] for s in info["running_servers"]] == \
        ["venv\\python.exe", "venv\\python.exe"], info["running_servers"]
    regs = info["registrations"]
    assert [r["name"] for r in regs] == ["voicekit", "VoiceKit-dev", "voicekit"], regs
    assert [r["this_install"] for r in regs] == [True, False, True], regs
    assert regs[1]["project"] == "C:/p", regs
    assert "hunter2" not in json.dumps(info) and "SECRET_TOKEN" not in json.dumps(info)
    assert "registered 3 times" in info["note"] and "two sets" in info["note"], info["note"]
    assert "%TEMP%" in regs[0]["config"], "server_info normalizes its own paths"
    # Feedback #4: say WHICH registrations collide. The user-scope 'voicekit'
    # and C:/p's 'VoiceKit-dev' both load in C:/p — one client, two sets; the
    # Desktop entry is a different client — normal.
    assert info["same_client_duplicates"] == [
        {"client": "Claude Code", "where": "project C:/p", "names": ["voicekit", "VoiceKit-dev"]}
    ], info["same_client_duplicates"]
    assert "ONE client" in info["note"] and "'VoiceKit-dev'" in info["note"] \
        and "different clients" in info["note"], info["note"]
    assert info["connected_client"] is None, "no request: no client"
    # The prefix text (the session instructions carry it) only for a client
    # that may come through a bridge — test_server_info_registrations_by_client.
    assert "tool_name_prefixes" not in info, info
    pre = vk.TOOL_PREFIX_NOTE
    assert "mcp__remote-devices__voicekit__" in pre and "stable" in pre and "re-list" in pre, pre
    try:
        import server
    except ImportError:
        print("      (server half skipped: fastmcp not importable)")
        return
    assert getattr(server.mcp, "version", vk.VERSION) == vk.VERSION
    assert callable(getattr(server, "server_info", None))
    assert server._connected_client() is None, "outside a request there is no client"


def test_server_start_is_quiet_offline_and_logged():
    """The server starts with no network call and no banner (fastmcp's update
    check and banner off before it is imported), logs one start line to its
    own file (never stdout), records startup problems where health() and
    server_info read them, and falls back to short instructions when the full
    ones can't be built."""
    import sys
    server = _server_or_none()
    if server is None:
        return
    log = Path(tempfile.gettempdir()) / f"vk-mcp-start-{os.getpid()}.log"
    log.unlink(missing_ok=True)
    code = ("import os, sys; os.environ['VOICEKIT_MCP_LOG'] = sys.argv[1]; "
            "import server, fastmcp; "
            "assert fastmcp.settings.check_for_updates == 'off', fastmcp.settings.check_for_updates; "
            "assert fastmcp.settings.show_server_banner is False; "
            "assert server._setup_file_log(); server._log_start(); "
            "import logging; [h.flush() for h in logging.getLogger('voicekit').handlers]")
    try:
        r = subprocess.run([sys.executable, "-c", code, str(log)], capture_output=True, text=True,
                           cwd=str(REAL_ROOT / "mcp"), timeout=120)
        assert r.returncode == 0, r.stderr[-2000:]
        assert r.stdout == "", f"nothing may reach stdout (the MCP pipe): {r.stdout!r}"
        text = log.read_text(encoding="utf-8")
        assert "start: python" in text and "fastmcp" in text and "AutoHotkey" in text, text
    finally:
        log.unlink(missing_ok=True)
    # Startup problems: appended to vk.STARTUP_PROBLEMS, made when missing.
    had = hasattr(vk, "STARTUP_PROBLEMS")
    saved = list(vk.STARTUP_PROBLEMS) if had else None
    try:
        if had:
            del vk.STARTUP_PROBLEMS
        server._startup_problem("Probe problem Zz.")
        server._startup_problem("Probe problem Zz.")
        assert vk.STARTUP_PROBLEMS == ["Probe problem Zz."], vk.STARTUP_PROBLEMS
        with _patched(server_instructions=lambda: (_ for _ in ()).throw(UnicodeDecodeError(
                "utf-8", b"\xff", 0, 1, "invalid start byte"))):
            m = server._make_server()
        assert m.instructions == server._FALLBACK_INSTRUCTIONS, m.instructions
        assert any("instructions couldn't be built" in p for p in vk.STARTUP_PROBLEMS)
    finally:
        if had:
            vk.STARTUP_PROBLEMS = saved
        elif hasattr(vk, "STARTUP_PROBLEMS"):
            del vk.STARTUP_PROBLEMS


def test_server_info_registrations_by_client():
    """Feedback #4 ("server_info showed VoiceKit registered three times with
    two server processes"): a count alone can't tell the real problem — two
    entries the SAME client loads, so it shows every tool twice — from the
    normal case of one entry per client. Claude Code's scopes: user entries
    load everywhere, a projects[P] entry only in P, the repo's .mcp.json only
    here, and a same-named narrower entry replaces the wider one. The
    connected client (MCP clientInfo) is named, and a client whose config
    isn't read here (a bridge) is said to be one."""
    def regs(*entries):
        out = []
        for client, name, project in entries:
            e = {"client": client, "config": "x", "name": name, "command": "py",
                 "args": [], "this_install": True}
            if project:
                e["project"] = project
            out.append(e)
        return out
    dup = vk._same_client_duplicates
    U, D, M = "Claude Code (user)", "Claude Desktop", "Claude Code (project)"
    # One per client: normal.
    assert dup(regs((U, "voicekit", None), (D, "voicekit", None))) == []
    # Same name narrower: replaces, never doubles.
    assert dup(regs((U, "voicekit", None), (U, "VoiceKit", "C:/p"))) == []
    # Two user-scope entries: every project; the project that only repeats
    # them isn't reported again.
    got = dup(regs((U, "voicekit", None), (U, "vk2", None), (U, "voicekit", "C:/p")))
    assert got == [{"client": "Claude Code", "where": "every project",
                    "names": ["vk2", "voicekit"]}], got
    # The repo's .mcp.json and a projects[] entry for the same folder (any
    # spelling) are one place.
    root = str(vk.REPO_ROOT)
    got = dup(regs((U, "voicekit", None), (M, "voicekit-dev", None),
                   (U, "vk-local", root.replace("\\", "/"))))
    assert len(got) == 1 and got[0]["names"] == ["vk-local", "voicekit", "voicekit-dev"], got
    # Desktop: every entry loads.
    got = dup(regs((D, "voicekit", None), (D, "voicekit-old", None)))
    assert got == [{"client": "Claude Desktop", "where": "every chat",
                    "names": ["voicekit", "voicekit-old"]}], got

    def info_with(entries, client):
        rs = regs(*entries)
        with _patched(_client_config_files=lambda: [("cfg", Path(__file__))],
                      _registrations_in=lambda c, p: rs, _python_processes=lambda: []):
            return vk.server_info(connected_client=client)
    i = info_with([(U, "voicekit", None), (D, "voicekit", None)],
                  {"name": "claude-code", "version": "2.1.0"})
    assert i["connected_client"] == {"name": "claude-code", "version": "2.1.0"}, i
    assert "same_client_duplicates" not in i and "never twice in the same client" in i["note"] \
        and "normal" in i["note"], i["note"]
    assert "tool_name_prefixes" not in i, "a known client: the instructions already say it"
    i = info_with([(D, "voicekit", None), (D, "voicekit-old", None)],
                  {"name": "claude-ai", "version": "0.9"})
    assert "Claude Desktop — the client with the duplicate registration" in i["note"], i["note"]
    i = info_with([(U, "voicekit", None)], {"name": "remote-devices", "version": "1"})
    assert "bridge" in i["note"] and "'remote-devices'" in i["note"], i["note"]
    assert "stable" in i["tool_name_prefixes"], i
    i = info_with([(U, "voicekit", None)], None)
    assert i["note"].startswith("One VoiceKit server, registered once"), i["note"]


def test_server_info_names_modules_voicekit_does_not_load():
    """server_info is the first stop for "hotkeys stopped working": it names
    the modules VoiceKit doesn't load (the same _module_wiring check
    list_automations makes, first ten and a count) and points at
    read_hotkey_module; nothing when every module is wired in. A module
    whose index and bridge-map lines remain with its file gone is named too
    ("file missing"), by server_info and list_automations alike, and
    delete_automation removes those lines."""
    with _sandbox(reload=lambda: False) as d, \
            _patched(_python_processes=lambda: [], _client_config_files=lambda: []):
        (d / "hotkeys" / "_index.ahk").write_text("#Requires AutoHotkey v2.0\n", encoding="utf-8")
        (d / "bridge-map.txt").write_text("; map\n", encoding="utf-8")
        vk.create_hotkey_module("Wired Probe Zz", 'MsgBox("x")')
        assert "problems" not in vk.server_info(), "all wired: nothing to say"
        for i in range(12):
            (d / "hotkeys" / f"LooseZz{i:02}.ahk").write_text("#Requires AutoHotkey v2.0\n",
                                                             encoding="utf-8")
        info = vk.server_info()
        (p,) = info["problems"]
        assert p.startswith("12 hotkey module(s) VoiceKit doesn't load") and "LooseZz00" in p \
            and "LooseZz09" in p and "LooseZz10" not in p and "and 2 more" in p, p
        assert "WiredProbeZz" not in p and "read_hotkey_module" in p, p
        listed = [h["name"] for h in vk.list_automations()["hotkey_modules"] if "not_loaded" in h]
        assert len(listed) == 12, listed
        assert "file missing" not in p, p
        # Lines left for a file that is gone.
        idx, bm = d / "hotkeys" / "_index.ahk", d / "bridge-map.txt"
        with open(idx, "a", encoding="utf-8") as fh:
            fh.write('\n#Include "%A_ScriptDir%\\hotkeys\\GoneSmithZz.ahk"\n')
        with open(bm, "a", encoding="utf-8") as fh:
            fh.write("\nCtrl+Alt+Shift+Q|gone smith zz|hotkeys\\GoneSmithZz.ahk|2026-11-27\n")
        (p,) = vk.server_info()["problems"]
        assert "1 hotkey module(s) are still listed" in p and "(file missing): GoneSmithZz." in p \
            and "delete_automation" in p and p.startswith("12 hotkey module(s)"), p
        assert "(file missing): GoneSmithZz." in vk.list_automations()["note"]
        vk.delete_automation("gone smith zz", type="hotkey_module")
        assert "GoneSmithZz" not in idx.read_text(encoding="utf-8-sig") + \
            bm.read_text(encoding="utf-8-sig")
        assert "file missing" not in vk.server_info()["problems"][0]
        for i in range(12):
            (d / "hotkeys" / f"LooseZz{i:02}.ahk").unlink()
        # Only the lines left: the sentence stands alone, bounded like the rest.
        with open(idx, "a", encoding="utf-8") as fh:
            fh.writelines(f'\n#Include "%A_ScriptDir%\\hotkeys\\GoneZz{i:02}.ahk"'
                          for i in range(12))
        (p,) = vk.server_info()["problems"]
        assert p.startswith("12 hotkey module(s) are still listed") and "GoneZz09" in p \
            and "GoneZz10" not in p and "and 2 more" in p, p


def test_server_info_tells_orphans_from_live_clients():
    """server_info blamed 'registered twice' whenever another server.py ran,
    but Claude Desktop runs two processes per server (venv launcher +
    interpreter) and may start more than one copy from one entry. Each
    running server now names its client (the parent's image) and whether it
    is alive; the note calls a live client's copies normal, an orphan safe
    to end, and mentions double registration only for a same-client
    duplicate. A parent created after the server is a reused pid: orphaned."""
    import sys
    srv = str(REAL_ROOT / "mcp" / "server.py")
    gone = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=vk._CREATE_NO_WINDOW)
    gone.wait(timeout=30)
    newer = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                             creationflags=vk._CREATE_NO_WINDOW)
    try:
        assert vk._server_client(newer.pid, os.getpid()) == \
            (os.path.basename(sys.executable), True)
        assert vk._server_client(os.getpid(), newer.pid) == ("", False), "a reused parent pid"
        assert vk._server_client(os.getpid(), gone.pid) == ("", False)
        rows = [
            {"pid": 901, "ppid": os.getpid(), "cmd": f"venv\\python.exe {srv}", "started": "a"},
            {"pid": 902, "ppid": 901, "cmd": f"python.exe {srv}", "started": "a"},
            {"pid": 903, "ppid": gone.pid, "cmd": f"python.exe {srv}", "started": "b"},
        ]
        got = vk._mcp_server_processes(rows)
        assert [(g["pids"], g["client_alive"]) for g in got] == [([901, 902], True), ([903], False)]
        assert got[0]["client"] == os.path.basename(sys.executable) and got[1]["client"] == ""
        with _patched(_client_config_files=lambda: [], _python_processes=lambda: rows):
            note = vk.server_info()["note"]
        assert "belong to a running client" in note and "normal" in note, note
        assert "orphaned, pids 903" in note and "safe to end" in note, note
        assert "two sets" not in note and "registered" not in note, \
            "no double-registration talk without a same-client duplicate"
    finally:
        _reap(newer.pid)


def test_paths_normalized_in_responses():
    """WP9 phase 1 (always on): no response carries C:\\Users\\<name>. The
    profile and temp prefixes become %USERPROFILE% / %TEMP% everywhere —
    except authored source a caller will send back — and tools that take a
    path accept that form again."""
    prof = os.environ.get("USERPROFILE") or str(Path.home())
    tmp = tempfile.gettempdir()
    sample = {
        "a": prof + r"\Documents\Invoice.pdf",
        "b": prof.replace("\\", "/").upper() + "/Desktop",
        "c": tmp + r"\vk\snippet.ahk (3)",
        "d": [prof + "2\\x", {"e": "see " + prof}],
        "esc": prof.replace("\\", "\\\\") + "\\\\x",
        prof + r"\key": 1,
        "n": 5,
    }
    got = vk.normalize_paths(sample)
    assert got["a"] == r"%USERPROFILE%\Documents\Invoice.pdf", got
    assert got["b"] == "%USERPROFILE%/Desktop", got
    assert got["c"] == r"%TEMP%\vk\snippet.ahk (3)", "temp before profile: most specific wins"
    assert got["d"] == [prof + "2\\x", {"e": "see %USERPROFILE%"}], \
        "a longer user name that merely starts with the profile's is not the profile"
    assert got["esc"].startswith("%USERPROFILE%"), got
    assert r"%USERPROFILE%\key" in got and got["n"] == 5, got
    kept = vk.normalize_paths({"source": prof, "file": prof}, exempt=("source",))
    assert kept == {"source": prof, "file": "%USERPROFILE%"}, kept
    assert vk.expand_user_paths(r"%userprofile%\Documents") == prof + r"\Documents"
    assert vk.expand_user_paths(r"%TEMP%\x") == tmp.rstrip("\\") + r"\x"
    assert vk.expand_user_paths(r"C:\real\path") == r"C:\real\path"

    with _sandbox(libs=tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))) as d, \
            _patched(make_shortcut=lambda *a, **k: None, make_loop_shortcut=lambda *a, **k: ""):
        # Path-taking tools accept what a response showed them.
        vk.create_launch_macro("Open Docs Zz", opens=r"%USERPROFILE%\Documents")
        body = (d / "macros" / "OpenDocsZz.ahk").read_text(encoding="utf-8-sig")
        assert (prof + r"\Documents").lower() in body.lower() and "%USERPROFILE%" not in body
        vk.create_workflow("Temp Open Zz", [("run", r"%TEMP%\zz.txt", "", ""),
                                            ("focus", "ahk_exe notepad.exe",
                                             r"notepad %USERPROFILE%\a.txt", "")])
        steps = vk.read_workflow("Temp Open Zz")["steps"]
        assert steps[0]["a"] == tmp.rstrip("\\") + r"\zz.txt", steps
        assert steps[1]["b"] == f"notepad {prof}\\a.txt", steps
        # read_workflow_sheet shows a row's path normalized; handing that row
        # back to run_workflow_batch must type the REAL path.
        (d / "workflows" / "PathBatchZz.steps.txt").write_text(
            "; probe\nask|File||\ntext|{{File}}||\n", encoding="utf-8")
        launched: list = []

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=(), **_run):
            launched.append(cmd)
            return {"launched": launched_as, "file": file, "finished": False, "note": ""}
        with _patched(_ahk_processes=lambda: [], _launch_and_report=fake_launch):
            vk.run_workflow_batch("Path Batch Zz", [{"File": r"%USERPROFILE%\Invoice.pdf"}])
        sent = Path(launched[-1][3]).read_text(encoding="utf-8-sig")
        assert (prof + r"\Invoice.pdf").lower() in sent.lower() and "%USERPROFILE%" not in sent, sent
        # update_ai_prompt's previous_prompt is its undo text: exempt like read_ai_prompt.
        assert "previous_prompt" in vk.NORMALIZE_EXEMPT.get("update_ai_prompt", ()), \
            "update_ai_prompt's undo text must round-trip"
        # A source read keeps the real text; its path fields don't.
        try:
            import server
        except ImportError:
            print("      (server half skipped: fastmcp not importable)")
            return
        r = server._guard(vk.read_macro_source, "Open Docs Zz")
        assert r["source"] == vk.read_macro_source("Open Docs Zz")["source"], \
            "authored source must round-trip byte-for-byte"
        assert prof.lower() in r["source"].lower()
        assert r["file"].startswith("%TEMP%"), r["file"]
        # The full health block (server_info / list_automations) carries the
        # install root normalized; other replies carry a slim one without it.
        assert "install_root" not in r.get("voicekit", {}), r.get("voicekit")
        li = server._guard(vk.list_automations)
        assert "%TEMP%" in li["voicekit"]["install_root"], li["voicekit"]
        w = server._guard(vk.read_workflow, "Temp Open Zz")
        assert w["steps"][0]["a"] == steps[0]["a"], "read_workflow steps are exempt too"
        r = server._guard(vk.create_launch_macro, "Open Tmp Zz", None, tmp)
        assert prof.lower() not in json.dumps(r).lower(), r
        from fastmcp.exceptions import ToolError
        def boom():
            raise vk.VoiceKitError("couldn't open " + prof + r"\x.pdf")
        try:
            server._guard(boom)
            assert False
        except ToolError as e:
            assert "%USERPROFILE%" in str(e) and prof.lower() not in str(e).lower(), str(e)


def test_guard_health_block_rides_only_when_needed():
    """server_info and list_automations carry the full health block; every
    other reply carries nothing while all is well, and only the abnormal
    fields plus the note when something is wrong (a master that went down
    must still be news on the next reply of any tool)."""
    server = _server_or_none()
    if server is None:
        return

    def probe():
        return {"ok": True}

    healthy = {"master_running": True, "modules_loaded": 3, "version": "9.9", "install_root":
               str(vk.REPO_ROOT), "server_stale": False, "pid": "1", "heartbeat_age_s": 2}
    down = {**healthy, "master_running": False, "note": "VoiceKit isn't running, so no hotkey "
            "or snippet works."}
    with _sandbox():
        with _patched(health=lambda: dict(healthy)):
            assert "voicekit" not in server._guard(probe), "all well: no block"
            full = server._guard(vk.list_automations)["voicekit"]
            assert full["version"] == "9.9" and full["privacy"] and "install_root" in full, full
            # server_info says version / install_root / server_stale itself,
            # once: its health block leaves them out.
            with _patched(_python_processes=lambda: [], _client_config_files=lambda: []):
                si = server._guard(vk.server_info)
            assert si["version"] == vk.VERSION and "server_stale" in si \
                and si["install_root"], si
            assert not ({"version", "install_root", "server_stale"} & set(si["voicekit"])) \
                and si["voicekit"]["master_running"] is True, si["voicekit"]
        with _patched(health=lambda: (_ for _ in ()).throw(RuntimeError("x"))), \
                _patched(_python_processes=lambda: [], _client_config_files=lambda: []):
            si = server._guard(vk.server_info)
            assert "voicekit" not in si and si["version"] == vk.VERSION and si["install_root"], \
                "version and install_root arrive even when the health block can't be built"
        with _patched(health=lambda: dict(down)):
            slim = server._guard(probe)["voicekit"]
            assert slim["master_running"] is False and "isn't running" in slim["note"], slim
            assert not ({"version", "install_root", "pid", "modules_loaded"} & set(slim)), slim
            full = server._guard(vk.list_automations)["voicekit"]
            assert full["master_running"] is False and full["modules_loaded"] == 3, full
        with _patched(health=lambda: (_ for _ in ()).throw(RuntimeError("x"))):
            assert server._guard(probe) == {"ok": True}, "health is never a reason to fail"


def test_guard_os_errors_name_the_file_not_autohotkey():
    """Only a missing AutoHotkey gets the 'is AutoHotkey installed?' hint; any
    other file error says which file and that it may be open elsewhere or
    read-only; a failed command carries the tail of its stderr. All of it
    through the privacy pipeline."""
    server = _server_or_none()
    if server is None:
        return
    from fastmcp.exceptions import ToolError

    def failing(exc):
        def fn():
            raise exc
        return fn

    def text(exc):
        try:
            server._guard(failing(exc))
        except ToolError as e:
            return str(e)
        raise AssertionError("no error")

    with _sandbox() as d:
        locked = str(d / "workflows" / "Sheet.inputs.csv")
        t = text(PermissionError(13, "Permission denied", locked))
        assert "AutoHotkey" not in t and "open in another program" in t, t
        assert str(d) not in t and "%TEMP%" in t, "the path goes through the privacy pipeline"
        t = text(FileNotFoundError(2, "No such file or directory", str(d / "templates" / "x.ahk")))
        assert "AutoHotkey" not in t and "isn't there" in t, t
        t = text(FileNotFoundError(2, "The system cannot find the file specified", vk.AHK_EXE))
        assert "Is AutoHotkey v2 installed" in t and "VOICEKIT_AHK" in t, t
        t = text(subprocess.CalledProcessError(1, ["powershell"], stderr=b"New-Object : access denied"))
        assert "exit code 1" in t and "access denied" in t and "AutoHotkey" not in t, t
    # A missing name under the profile is masked into a token
    # that runs on to the next '.word', so each sentence ends with its path
    # and still reads whole after masking (a fake profile here).
    with _privacy_sandbox(libs=()) as s:
        gone = s.prof / "Documents" / "Zebra Holdings Zz" / "Smith ledger.xlsx"
        t = text(FileNotFoundError(2, "No such file or directory", str(gone)))
        assert t.startswith("File error: a file isn't there (No such file or directory). "
                            "The file: %USERPROFILE%\\Documents\\<dir#"), t
        assert "Zebra" not in t and "Smith" not in t, t
        t = text(PermissionError(13, "Permission denied", str(gone)))
        assert t.startswith("File error (PermissionError): Permission denied. Is it open in "
                            "another program, or read-only? The file: %USERPROFILE%\\Documents\\"
                            "<dir#"), t
        ahk = str(s.prof / "AppData" / "Local" / "Programs" / "AutoHotkey Zz" / "AutoHotkey64.exe")
        with _patched(AHK_EXE=ahk):
            t = text(FileNotFoundError(2, "The system cannot find the file specified", ahk))
        assert t.startswith("Couldn't run AutoHotkey (The system cannot find the file "
                            "specified). Is AutoHotkey v2 installed? Set the VOICEKIT_AHK env var "
                            "if it's somewhere else. Looked for: %USERPROFILE%\\AppData\\Local\\"
                            "Programs\\<dir#"), t


# ---------------------------------------------------------------------------
# run_workflow_batch(source=...) — batch from a CSV or Excel range (WP7).
# Nothing here launches LoopRunner or touches the desktop: every run goes
# through a fake _launch_and_report, and the AHK half is the batchrows.ahk
# harness reading the file with the REAL WfLoopCsvRows.
# ---------------------------------------------------------------------------
def _batch_workflow(d: Path, base: str = "SendAmountZz", labels=("Amount", "Label"),
                    collect: bool = False) -> str:
    lines = ["; probe"] + [f"ask|{l}||" for l in labels] + ["text|{{Amount}}||"]
    if collect:
        lines.append("collect|Result||")
    (d / "workflows" / f"{base}.steps.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base


@contextlib.contextmanager
def _fake_batch_launch(loops=()):
    """Every launch recorded, none performed; `loops` = LoopRunner cmd lines
    to pretend are running."""
    launched: list = []

    def fake(cmd, launched_as, file, wait, cwd=None, tokens=(), **_run):
        launched.append(cmd)
        return {"launched": launched_as, "file": file, "finished": False, "note": ""}
    procs = [{"pid": 4242, "started": "", "cmd": c} for c in loops]
    with _patched(_ahk_processes=lambda: procs, _launch_and_report=fake):
        yield launched


def _batch_records(path: Path) -> list:
    import csv as _csv
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(_csv.reader(f))


def _refused(fn, *needles) -> str:
    try:
        fn()
    except vk.VoiceKitError as e:
        for n in needles:
            assert n in str(e), (n, str(e))
        return str(e)
    raise AssertionError(f"expected a refusal mentioning {needles}")


def _openpyxl_or_skip():
    try:
        import openpyxl  # noqa: F401
        return openpyxl
    except ImportError:
        print("      (skipped: openpyxl not importable in this interpreter — run under "
              "mcp\\.venv, where requirements.txt installs it)")
        return None


def test_batch_source_csv_encodings_delimiters_and_leading_zeros():
    """A CSV is read as UTF-8 (with or without BOM) and falls back to
    Windows-1252 — Excel's plain 'CSV (Comma delimited)'; ';' (European
    Excel) and tab are detected from the first line; text passes exactly as
    written, so '00123' keeps its zeros."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        base = _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_bytes("Amount,Label\r\n00123,\"Jos\u00e9 \u2013 1,234\"\r\n".encode("utf-8-sig"))
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True)
        assert (r["encoding"], r["delimiter"]) == ("utf-8", "comma"), r
        assert r["preview"] == [{"source_row": 2, "Amount": "00123",
                                 "Label": "Jos\u00e9 \u2013 1,234"}], r["preview"]
        src.write_bytes("Amount,Label\r\n7,\"Jos\u00e9 \u2013 1,234\"\r\n".encode("cp1252"))
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True)
        assert r["encoding"] == "cp1252", r
        assert r["preview"][0]["Label"] == "Jos\u00e9 \u2013 1,234", r["preview"]
        src.write_text("Amount;Label\n1234,50;Box 1\n0042;Box 2\n", encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True)
        assert r["delimiter"] == "semicolon", r
        assert [p["Amount"] for p in r["preview"]] == ["1234,50", "0042"], r["preview"]
        # A title line with no delimiter above a ';' table doesn't decide it.
        src.write_text("Invoice detail\n\nAmount;Label\n5;Box 1\n", encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                  cell_range="A3:B")
        assert r["delimiter"] == "semicolon" and r["preview"][0]["Label"] == "Box 1", r
        # A one-column file stays one column.
        (d / "one.csv").write_text("Amount\n5\n", encoding="utf-8")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(d / "one.csv"),
                                               dry_run=True), "No column for the label 'Label'")
        # Bytes undefined in Windows-1252 are refused, never typed as '?'.
        src.write_bytes(b"Amount,Label\r\n7,\x81\x8d\xff\xfe\r\n")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True),
                 "isn't UTF-8 or Windows-1252")
        tsv = d / "amounts.tsv"
        tsv.write_text("Label\tAmount\nBox, one\t5\n", encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(tsv), dry_run=True)
        assert r["delimiter"] == "tab" and r["preview"][0] == \
            {"source_row": 2, "Amount": "5", "Label": "Box, one"}, r
        assert not launched, "a dry run launches nothing"
        assert base


def test_batch_source_header_mapping_is_caseless_and_errors_list_headers():
    """columns maps a label to a header name case-insensitively; a label left
    out matches a header of its own name; an unresolvable label says which
    headers exist; a columns key that isn't a label is refused."""
    with _sandbox() as d, _fake_batch_launch():
        _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_text("amt ,DONE,label\n5,,Box 1\n", encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                  columns={"AMOUNT": "AMT"})
        assert r["columns"] == {"Amount": {"column": "A", "header": "amt"},
                                "Label": {"column": "C", "header": "label"}}, r["columns"]
        assert r["preview"][0] == {"source_row": 2, "Amount": "5", "Label": "Box 1"}
        e = _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src),
                                                   dry_run=True),
                     "No column for the label 'Amount'", "amt (A)", "DONE (B)", "label (C)")
        assert "5" not in e.split("Headers")[0], e
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                               columns={"Amount": "Total"}),
                 "No column for the label 'Amount'", "'Total'")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                               columns={"Amount": "amt", "Price": "col:A"}),
                 "'Price'", "isn't an ask label")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                               columns={"Amount": "amt"}, require=["Nope"]),
                 "require names 'Nope'")


def test_batch_source_col_letters_numbers_and_open_ended_range():
    """header=False maps by 'col:C' or column number (A = 1); an open-ended
    range under a title block runs to the last used row (trailing blank rows
    trimmed, not reported as skips); a column outside the range is refused."""
    with _sandbox() as d, _fake_batch_launch():
        _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_text("Invoice amounts for client\n\nAmount,Done,Label\n10,,Box 1\n20,x,Box 2\n"
                       "30,,Box 3\n,,\n,,\n", encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                  cell_range="A3:C")
        assert r["cell_range"] == "A3:C6" and r["header_row"] == 3, r
        assert r["source_rows"] == 3 and r["passes"] == 3 and r["pass_rows"] == "4-6", r
        assert r["skipped"] == {}, r["skipped"]
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                  cell_range="a4:c", header=False,
                                  columns={"Amount": "col:A", "Label": 3})
        assert r["columns"] == {"Amount": {"column": "A"}, "Label": {"column": "C"}}, r
        assert [(p["source_row"], p["Amount"], p["Label"]) for p in r["preview"]] == \
            [(4, "10", "Box 1"), (5, "20", "Box 2"), (6, "30", "Box 3")], r["preview"]
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                  cell_range="A:C", header=False,
                                  columns={"Amount": "col:A", "Label": "col:C"})
        assert r["cell_range"] == "A1:C6", r
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                               cell_range="A4:B", header=False,
                                               columns={"Amount": "col:A", "Label": "col:C"}),
                 "outside the range")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                               cell_range="A4:C", header=False,
                                               columns={"Amount": "col:A"}),
                 "'Label' has none")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                               cell_range="4:9"), "isn't a range")


def test_batch_source_skips_report_exact_source_rows():
    """skip_blank drops a row whose MAPPED cells are all blank even when an
    unmapped column is filled (the case WfLoopCsvRows alone would run);
    require and skip_if_filled drop theirs; every skip is reported by source
    row number, and pass N is the Nth kept row."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_text("Amount,Done,Label,Note\n"
                       "10,,Box 1,\n"          # 2 runs
                       ",,,just a note\n"       # 3 blank (mapped cells)
                       "20,yes,Box 2,\n"       # 4 already done
                       ",,Box 3,\n"             # 5 required Amount blank
                       "40,,Box 4,\n"           # 6 runs
                       "50,x,,\n"               # 7 already done
                       ",,,\n"                  # 8 blank
                       "80,,,\n",               # 9 runs
                       encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src),
                                  require=["amount"], skip_if_filled=["done"])
        assert r["pass_rows"] == "2, 6, 9" and r["passes"] == 3, r
        assert r["skipped"] == {"already_done": {"count": 2, "rows": "4, 7"},
                                "blank": {"count": 2, "rows": "3, 8"},
                                "required_blank": {"count": 1, "rows": "5"}}, r["skipped"]
        assert r["skip_if_filled"] == ["B"], r
        recs = _batch_records(Path(launched[-1][3]))
        assert recs[0] == ["Amount", "Label", vk.BATCH_META_COLUMN], recs
        assert recs[1:] == [["10", "Box 1", "2"], ["40", "Box 4", "6"], ["80", "", "9"]], recs
        # skip_blank=False keeps the all-blank rows (the metadata column keeps
        # WfLoopCsvRows from dropping them, so the pass numbering still holds).
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), skip_blank=False,
                                  skip_if_filled=["col:B"])
        assert r["pass_rows"] == "2-3, 5-6, 8-9", r
        recs = _batch_records(Path(launched[-1][3]))
        assert recs[2] == ["", "", "3"], recs


def test_batch_source_excel_errors_are_refused_by_row():
    """A cell holding an Excel error value (#N/A, #REF!, ...) the workflow
    would read refuses the whole batch, naming row and column — while one in
    a row that's skipped anyway doesn't."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_text("Amount,Done,Label\n10,,Box 1\n#N/A,,Box 2\n#REF!,x,Box 3\n"
                       "5,,#DIV/0!\n", encoding="utf-8")
        e = _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src),
                                                   skip_if_filled=["Done"]),
                     "row 3 (column A: #N/A)", "row 5 (column C: #DIV/0!)", "Nothing was run")
        assert "row 4" not in e, "a row skipped as done isn't read, so its error is moot"
        assert "Box" not in e, "an error never carries cell values"
        assert not launched


def test_batch_source_xlsx_values_dates_and_errors():
    """xlsx via openpyxl (read_only, data_only): ints without '.0', floats at
    Excel's precision, dates ISO by default or per date_format, booleans,
    a '00000'-formatted number keeping its zeros, tabs by name, gap rows —
    and an error cell refused with its row. Skips politely without openpyxl."""
    openpyxl = _openpyxl_or_skip()
    if openpyxl is None:
        return
    import datetime as _dt
    with _sandbox() as d, _fake_batch_launch() as launched:
        _batch_workflow(d, labels=("Amount", "Label", "When"))
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Summary"
        ws["A1"] = "not this tab"
        inv = wb.create_sheet("Inv-2025")
        inv.append(["Invoice detail"])
        inv.append([])
        inv.append(["Amount", "Done", "Label", "When"])
        inv.append([1234.5, None, "Box 1", _dt.date(2026, 3, 15)])       # row 4
        inv.append([7.0, None, True, _dt.datetime(2026, 4, 1, 9, 30)])   # row 5
        inv.append([None, None, None, None])                             # row 6 gap
        inv.append([123, "x", "zip", None])                              # row 7 done
        inv["A7"].number_format = "00000"
        inv.append([0.1 + 0.2, None, "Box 3", None])                     # row 8
        inv.append([42, None, "Box 4", None])                            # row 9
        inv["A9"].number_format = "00000"
        inv.append(["#N/A", "x", "skipped anyway", None])               # row 10
        p = d / "Invoice workbook.xlsx"
        wb.save(p)
        r = vk.run_workflow_batch("Send Amount Zz", source=str(p), sheet="inv-2025",
                                  cell_range="A3:D", skip_if_filled=["col:B"], dry_run=True)
        assert r["source_kind"] == "xlsx" and r["sheet"] == "Inv-2025", r
        assert r["cell_range"] == "A3:D10" and r["source_rows"] == 7, r
        assert r["pass_rows"] == "4-5, 8-9", r
        assert r["skipped"] == {"already_done": {"count": 2, "rows": "7, 10"},
                                "blank": {"count": 1, "rows": "6"}}, r["skipped"]
        got = [(p_["Amount"], p_["Label"], p_["When"]) for p_ in r["preview"]]
        assert got == [("1234.5", "Box 1", "2026-03-15"), ("7", "TRUE", "2026-04-01 09:30:00"),
                       ("0.3", "Box 3", ""), ("00042", "Box 4", "")], got
        r = vk.run_workflow_batch("Send Amount Zz", source=str(p),
                                  cell_range="'Inv-2025'!A3:D5", date_format="%m/%d/%Y",
                                  dry_run=True)
        assert [p_["When"] for p_ in r["preview"]] == ["03/15/2026", "04/01/2026"], r["preview"]
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(p), sheet="Inv-2025",
                                               cell_range="A3:D", dry_run=True),
                 "row 10 (column A: #N/A)")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(p), sheet="Inv2025",
                                               dry_run=True), "no tab named 'Inv2025'", "Summary, Inv-2025")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(p), sheet="Inv-2025",
                                               date_format="mm/dd", dry_run=True),
                 "isn't a strftime pattern")
        # The default tab is the active one. Its lone cell can't be told from
        # data (no label named, nothing data-like under it), so the error
        # names letters only, never the cell (WP9: cells are client data).
        e = _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(p),
                                                   dry_run=True),
                     "No column for the label 'Amount'", "doesn't look like a header row",
                     "header=False", "col:A")
        assert "not this tab" not in e, e
        assert not launched
    assert vk._num_text(1234.4999999999998) == "1234.5"
    assert vk._num_text(1e-7) == "0.0000001" and vk._num_text(1.5e20) == "150000000000000000000"
    assert vk._num_text(-0.0) == "0" and vk._num_text(-2.50) == "-2.5"


def test_batch_source_xlsx_with_a_wrong_recorded_dimension_reads_every_row():
    """openpyxl's read-only mode trusts the sheet's recorded <dimension>, and
    some writers record just 'A1'. An open-ended range must still read to
    where the data really ends (reset_dimensions), not stop at row 1."""
    openpyxl = _openpyxl_or_skip()
    if openpyxl is None:
        return
    import zipfile
    with _sandbox() as d, _fake_batch_launch():
        _batch_workflow(d)
        wb = openpyxl.Workbook()
        for row in (["Amount", "Label"], [1, "a"], [2, "b"], [None, None], [4, "d"]):
            wb.active.append(row)
        good = d / "good.xlsx"
        wb.save(good)
        bad = d / "bad.xlsx"
        with zipfile.ZipFile(good) as zin, zipfile.ZipFile(bad, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.startswith("xl/worksheets/sheet"):
                    data, n = re.subn(rb'<dimension ref="[^"]*"', b'<dimension ref="A1"', data)
                    assert n == 1, "fixture: no <dimension> to break"
                zout.writestr(item, data)
        for p in (good, bad):
            r = vk.run_workflow_batch("Send Amount Zz", source=str(p), cell_range="A:B",
                                      dry_run=True)
            assert r["pass_rows"] == "2-3, 5" and r["cell_range"] == "A1:B5", (p.name, r)
            assert [x["Label"] for x in r["preview"]] == ["a", "b", "d"], r["preview"]
            r = vk.run_workflow_batch("Send Amount Zz", source=str(p), dry_run=True)
            assert r["passes"] == 3, (p.name, r)


def test_batch_source_missing_openpyxl_names_the_fix():
    """openpyxl is imported lazily: a CSV never needs it, and an .xlsx without
    it gets a clear 'pip install openpyxl into mcp\\.venv' — not a traceback."""
    import sys as _sys
    with _sandbox() as d, _fake_batch_launch():
        _batch_workflow(d)
        (d / "k.xlsx").write_bytes(b"PK\x03\x04 not really")
        csvf = d / "k.csv"
        csvf.write_text("Amount,Label\n1,a\n", encoding="utf-8")
        saved = _sys.modules.get("openpyxl", "absent")
        _sys.modules["openpyxl"] = None          # import openpyxl -> ImportError
        try:
            _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(d / "k.xlsx"),
                                                   dry_run=True),
                     "pip install openpyxl", "mcp\\.venv")
            assert vk.run_workflow_batch("Send Amount Zz", source=str(csvf),
                                         dry_run=True)["passes"] == 1
        finally:
            if saved == "absent":
                del _sys.modules["openpyxl"]
            else:
                _sys.modules["openpyxl"] = saved
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(d / "k.xls")),
                 "No file")
        (d / "k.xls").write_bytes(b"x")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(d / "k.xls")),
                 "save it as .xlsx")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source="k.csv"),
                 "full path")


def test_batch_source_dry_run_launches_nothing_and_hides_values_otherwise():
    """dry_run maps and previews — the ONLY response that carries cell values
    — and launches nothing, writes no batch file, and isn't refused by a
    running loop (it says a real run would be). A real run's response never
    contains a value. Through the server, the preview is path-normalized."""
    try:
        import server        # OUTSIDE the sandbox: its instructions are built at import
    except ImportError:
        server = None
    with _sandbox() as d:
        _batch_workflow(d, collect=True)
        prof = os.environ.get("USERPROFILE", "") or str(Path.home())
        src = d / "amounts.csv"
        src.write_text("Amount,Label\nSENTINEL-4471," + prof + "\\client.pdf\n11,Box\n"
                       + "".join(f"{i},Row {i}\n" for i in range(20)), encoding="utf-8")
        loop = [f'"{vk.AHK_EXE}" "{d}\\lib\\LoopRunner.ahk" OtherFlowZz']
        with _fake_batch_launch(loops=loop) as launched:
            r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                      preview_rows=3)
            assert r["dry_run"] is True and r["launched"] is False, r
            assert len(r["preview"]) == 3 and r["preview"][0]["Amount"] == "SENTINEL-4471"
            assert "would be refused" in r["note"], r["note"]
            assert not launched and not list((d / "logs").glob("mcp-batch*.csv"))
            _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src)),
                     "already running")
        with _fake_batch_launch() as launched:
            r = vk.run_workflow_batch("Send Amount Zz", source=str(src))
            assert launched and r["passes"] == 22, r
            assert "SENTINEL" not in json.dumps(r) and "client.pdf" not in json.dumps(r), r
            assert "never written" in r["results_note"] and "appended" in r["results_note"], r
            assert "results_land" not in r, "one note on where results go, not two"
            if server is None:
                print("      (server half skipped: fastmcp not importable)")
                return
            g = server._guard(vk.run_workflow_batch, "Send Amount Zz", None, 0,
                              source=str(src), dry_run=True)
            # Phase 1 normalizes the prefix; phase 2 (privacy masking, on by
            # default) tokenizes the name under it — and the token expands back.
            lab = g["preview"][0]["Label"]
            assert re.fullmatch(r"%USERPROFILE%\\<file#[0-9a-f]{4,12}>\.pdf", lab), lab
            assert vk.expand_user_paths(lab).lower() == (prof + "\\client.pdf").lower(), lab
            assert g["source"].startswith("%TEMP%"), g["source"]
            # The server passes every new parameter through by name.
            g = server.run_workflow_batch.fn("Send Amount Zz", source=str(src),
                                             cell_range="A1:B3", dry_run=True) \
                if hasattr(server.run_workflow_batch, "fn") else \
                server.run_workflow_batch("Send Amount Zz", source=str(src),
                                          cell_range="A1:B3", dry_run=True)
            assert g["pass_rows"] == "2-3" and g["cell_range"] == "A1:B3", g


def test_batch_source_next_cell_range_and_resume():
    """next_cell_range starts after the last row read (open-ended, or the
    original end while rows remain); when a waited run stops partway it
    starts at the first pass that didn't finish, and resume_with maps by
    column letter because a resumed range has no header row."""
    with _sandbox() as d:
        _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_text("Amount,Done,Label\n" + "".join(f"{i},,Box {i}\n" for i in range(1, 9)),
                       encoding="utf-8")
        with _fake_batch_launch():
            r = vk.run_workflow_batch("Send Amount Zz", source=str(src), cell_range="A1:C",
                                      dry_run=True)
            assert r["next_cell_range"] == "A10:C", r
            r = vk.run_workflow_batch("Send Amount Zz", source=str(src), cell_range="A1:C20",
                                      dry_run=True)
            # A closed range past the file's end stops where the data does
            # (like xlsx): no phantom blank skips, and the unread remainder
            # of the asked-for range is what resumes.
            assert r["next_cell_range"] == "A10:C20" and r["skipped"] == {}, r
            assert r["resume_with"] == {"cell_range": "A10:C20", "header": False,
                                        "columns": {"Amount": "col:A", "Label": "col:C"}}, r
            r = vk.run_workflow_batch("Send Amount Zz", source=str(src), cell_range="A1:C5",
                                      dry_run=True, skip_blank=False, date_format="%d.%m.%Y")
            assert r["next_cell_range"] == "A6:C", r
            assert r["resume_with"]["date_format"] == "%d.%m.%Y" and                 r["resume_with"]["skip_blank"] is False, r["resume_with"]

        def partial(base, since=""):
            return {"outcome": "failed", "ok": False, "what_happened": "A step failed.",
                    "steps_total": 2, "passes_done": 3, "passes_total": 7}
        with _fake_batch_launch(), _patched(_run_report=partial):
            r = vk.run_workflow_batch("Send Amount Zz", source=str(src), cell_range="A1:C9",
                                      skip_if_filled=["Done"], require=["Amount"],
                                      wait_seconds=5)
        # Passes ran for rows 2..8 (row 9 = 8th data row... all 8 kept); 3 done.
        assert r["passes"] == 8 and r["next_cell_range"] == "A5:C9", r
        assert r["resume_with"]["skip_if_filled"] == ["col:B"], r["resume_with"]
        assert r["resume_with"]["require"] == ["Amount"], r["resume_with"]
        assert "source row 5" in r["resume_note"], r
        # Feeding resume_with back runs exactly the rest.
        with _fake_batch_launch():
            r2 = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                       **r["resume_with"])
        assert r2["pass_rows"] == "5-9", r2


def test_batch_source_own_sheet_runs_in_place():
    """The workflow's own inputs sheet goes straight to LoopRunner (no batch
    file), so the loop's fromSheet write-back fills collected values beside
    each row; filters are refused on it (they'd break that mapping), and an
    ANSI-saved sheet is refused because the loop reads it as UTF-8."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        base = _batch_workflow(d, collect=True)
        sheet = d / "workflows" / f"{base}.inputs.csv"
        sheet.write_bytes("\ufeffAmount,Label,Result\r\n5,Box 1,\r\n,,\r\n6,Box 2,done\r\n"
                          .encode("utf-8"))
        r = vk.run_workflow_batch("Send Amount Zz", source=str(sheet).upper())
        assert launched and launched[-1][3] == os.path.abspath(sheet), launched
        assert not list((d / "logs").glob("mcp-batch*.csv")), "no copy of the sheet is made"
        # ...and the REAL loop, which spells the sheet "<root>\lib\..\workflows\",
        # recognizes what we passed as its own sheet (a plain string compare
        # didn't, so every "write back beside each row" run appended instead).
        def is_own(batch_path: str) -> str:
            out = d / "ownsheet.txt"
            p = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(BATCH_HARNESS), "/ownsheet",
                                batch_path, str(out), str(d), base],
                               capture_output=True, text=True, timeout=30)
            assert p.returncode == 0, f"harness failed: {p.stdout}{p.stderr}"
            return out.read_text(encoding="utf-8-sig")
        assert is_own(launched[-1][3]) == "1"
        assert is_own(str(d / "amounts.csv")) == "0"
        assert r["source_kind"] == "workflow_sheet" and r["pass_rows"] == "2, 4", r
        assert r["skipped"] == {"blank": {"count": 1}}, r
        assert "beside each row" in r["results_note"] and "results_land" not in r, r
        assert "next_cell_range" not in r
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(sheet),
                                               require=["Amount"]),
                 "own inputs sheet", "require")
        sheet.write_bytes("Amount,Label\r\nJos\u00e9,Box\r\n".encode("cp1252"))
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(sheet)),
                 "isn't saved as UTF-8")


def test_batch_source_file_round_trips_through_real_wflooprows():
    """The Python-writes / AHK-reads seam: the batch file a source run writes,
    read by the REAL WfLoopCsvRows (mcp\\_conformance\\batchrows.ahk). Every
    row arrives — including one whose inputs are all blank (skip_blank=False)
    — in order, and commas, quotes, newlines, unicode, leading zeros and
    dates survive exactly."""
    openpyxl = _openpyxl_or_skip()
    import datetime as _dt
    with _sandbox() as d, _fake_batch_launch() as launched:
        _batch_workflow(d, labels=("Amount", "Label"))
        src = d / "amounts.csv"
        tricky = ['00123', 'a, "b"\nline two', 'Jos\u00e9 \u2603 \u2013', ' padded ', '#hash; semi']
        import csv as _csv
        with open(src, "w", encoding="utf-8-sig", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["Amount", "Label"])
            for i, t in enumerate(tricky):
                if i == 2:
                    w.writerow(["", ""])       # an all-blank row mid-range (source row 4)
                w.writerow([t, t[::-1]])

        def check(rows, src_rows):
            # Read right away: the next batch run clears earlier batch files.
            batch = Path(launched[-1][3])
            out = d / "ahk-rows.txt"
            r = subprocess.run([vk.AHK_EXE, "/ErrorStdOut", str(BATCH_HARNESS), str(batch),
                                str(out), "Amount", "Label"],
                               capture_output=True, text=True, timeout=30)
            assert r.returncode == 0, f"harness failed: {r.stdout}{r.stderr}"
            lines = out.read_text(encoding="utf-8-sig").split("\n")[:-1]
            assert lines and not lines[0].startswith("ERR|"), lines
            got = [tuple(vk.wf_decode(v) for v in ln.split("|")[1:]) for ln in lines]
            assert got == rows, (got, rows)
            # srcRec is the batch record; the metadata column names the source row.
            assert [ln.split("|")[0] for ln in lines] == [str(i) for i in range(2, len(rows) + 2)]
            assert [r_[-1] for r_ in _batch_records(batch)[1:]] == src_rows

        vk.run_workflow_batch("Send Amount Zz", source=str(src), skip_blank=False)
        want = [(t, t[::-1]) for t in tricky]
        check(want[:2] + [("", "")] + want[2:], [str(n) for n in range(2, 8)])
        if openpyxl is not None:
            wb = openpyxl.Workbook()
            wb.active.append(["Amount", "Label"])
            wb.active.append([_dt.date(2026, 3, 15), "0042"])
            wb.active.append([1234.5, "x"])
            p = d / "k.xlsx"
            wb.save(p)
            vk.run_workflow_batch("Send Amount Zz", source=str(p), date_format="%m/%d/%Y")
            check([("03/15/2026", "0042"), ("1234.5", "x")], ["2", "3"])


def test_batch_rows_and_source_are_exclusive_and_rows_mode_is_unchanged():
    """Exactly one of rows / source; the source-only options are refused with
    rows (rows are filtered by the caller); rows mode writes the same file as
    before (no metadata column)."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        _batch_workflow(d)
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz"), "exactly one of rows")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", [{"Amount": 1, "Label": 2}],
                                               source=str(d / "x.csv")), "exactly one of rows")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", [{"Amount": 1, "Label": 2}],
                                               require=["Amount"], dry_run=True),
                 "require only applies to a source file", "leave it out")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", [{"Amount": 1, "Label": 2}],
                                               require=["Amount"], sheet="S"),
                 "sheet and require only apply to a source file", "leave them out")
        vk.run_workflow_batch("Send Amount Zz", [{"amount": "1,5", "LABEL": "x"}])
        assert Path(launched[-1][3]).read_bytes() == b'\xef\xbb\xbfAmount,Label\r\n"1,5",x\r\n'


def test_batch_rows_dry_run_previews_without_launching():
    """run_workflow_batch(rows=..., dry_run=True) used to be refused, and the
    refusal (like run_automation's dry-run refusal for a workflow with
    inputs) pointed at a REAL batch. Now it checks the rows exactly as a
    launch does — a missing input, an all-blank row and a password value are
    refused; a key that answers no input is named — and replies with the
    plan, writing and launching nothing. run_automation's refusal names only
    ways that launch nothing, or says plainly that a batch really runs."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        _batch_workflow(d, collect=True)
        rows = [{"Amount": "1", "Label": "a"}, {"amount": "2", "LABEL": "b", "Labl": "x"}]
        r = vk.run_workflow_batch("Send Amount Zz", rows, dry_run=True)
        assert r["dry_run"] is True and r["launched"] is False and r["passes"] == 2, r
        assert r["each_row_answers"] == ["Amount", "Label"] and r["ignored_keys"] == ["Labl"], r
        assert r["collects"] == ["Result"] and "really runs on the desktop" in r["note"], r
        assert "Smith" not in json.dumps(r) and '"1"' not in json.dumps(r), "values not echoed"
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", [{"Amount": "1"}],
                                               dry_run=True), "Row 1 is missing: Label")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", [{"Amount": "", "Label": " "}],
                                               dry_run=True), "Row 1 has no values")
        assert not launched and not list((d / "logs").glob("mcp-batch*.csv")), launched
        # A password input: refused as a value, asked on screen in the plan.
        _batch_workflow(d, "SignInZz", labels=("Amount", "Password"))
        _refused(lambda: vk.run_workflow_batch("Sign In Zz", [{"Amount": "1", "Password": "Zebra"}],
                                               dry_run=True), "which is a password")
        p = vk.run_workflow_batch("Sign In Zz", [{"Amount": "1"}], dry_run=True)
        assert p["asks_on_screen"] == ["Password"] and p["each_row_answers"] == ["Amount"], p
        assert not launched, launched
        # run_automation's dry-run refusal names a preview, not a real batch.
        (d / "macros" / "SendAmountZz.ahk").write_text("; stub\n", encoding="utf-8")
        e = _refused(lambda: vk.run_automation("Send Amount Zz", dry_run=True), "has inputs",
                     "rows=[{...}], dry_run=True)", "dry_run=True). run_workflow_batch without "
                     "dry_run really runs it")
        assert "runs quietly" not in e, e
        assert "test=True" in _refused(lambda: vk.run_automation("Send Amount Zz", test=True))


# ---------------------------------------------------------------------------
# WP9 phase 2 — privacy masking (mcp/privacy.py). Every test runs against a
# FAKE profile (privacy.PROFILE_OVERRIDE) with VoiceKit installed inside it —
# a typical installed copy's layout — so nothing here depends on, or writes tokens for,
# the real profile.
# ---------------------------------------------------------------------------
import privacy as pv  # noqa: E402

_T = r"[0-9a-f]{4,12}"


@contextlib.contextmanager
def _privacy_sandbox(settings: str | None = None, libs=("_Common.ahk",)):
    """A fake user profile: VoiceKit INSTALLED under it
    (AppData\\Local\\Programs\\VoiceKit, like %LOCALAPPDATA%\\Programs\\VoiceKit
    on an installed copy), a client's invoice under Documents, an org OneDrive.
    REPO_ROOT and privacy's profile/temp point there for the duration."""
    from types import SimpleNamespace
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    base = Path(tmp.name)
    prof = base / "Users" / "TestUser"
    temp = prof / "AppData" / "Local" / "Temp"
    root = prof / "AppData" / "Local" / "Programs" / "VoiceKit"
    orig = (vk.REPO_ROOT, vk.VOICE_MACROS, vk.reload_voicekit,
            pv.PROFILE_OVERRIDE, pv.TEMP_OVERRIDE)
    try:
        for sub in ("macros", "hotkeys", "workflows", "prompts", "logs", "startmenu", "lib"):
            (root / sub).mkdir(parents=True)
        temp.mkdir(parents=True, exist_ok=True)
        for lib in libs:
            shutil.copyfile(REAL_ROOT / "lib" / lib, root / "lib" / lib)
        client = prof / "Documents" / "Clients" / "Smith John"
        client.mkdir(parents=True)
        inv = client / "2025 Invoice Smith.pdf"
        inv.write_bytes(b"%PDF-1.4 fixture")
        (prof / "Downloads").mkdir()
        (prof / "OneDrive - Example Corp" / "Documents" / "Doe LLC").mkdir(parents=True)
        if settings is not None:
            (root / "logs" / "settings.ini").write_text(settings, encoding="utf-8")
        vk.REPO_ROOT, vk.VOICE_MACROS = root, root / "startmenu"
        vk.reload_voicekit = lambda: "not_running"
        pv.PROFILE_OVERRIDE, pv.TEMP_OVERRIDE = str(prof), str(temp)
        yield SimpleNamespace(base=base, prof=prof, temp=temp, root=root, client=client, inv=inv)
    finally:
        (vk.REPO_ROOT, vk.VOICE_MACROS, vk.reload_voicekit,
         pv.PROFILE_OVERRIDE, pv.TEMP_OVERRIDE) = orig
        pv._MAPS.clear()
        pv._KEY_CACHE.clear()
        pv._SETTINGS_CACHE.clear()
        pv._SETTINGS_LAST_GOOD.clear()
        pv._SETTINGS_SUSPECT.clear()
        tmp.cleanup()


def _pv(obj, **kw):
    """What server._guard does to a response (without needing fastmcp)."""
    return pv.protect(obj, root=vk.REPO_ROOT, normalize=vk.normalize_paths_text, **kw)


def _raises(fn, *needles, exc=Exception) -> str:
    try:
        fn()
    except exc as e:          # noqa: BLE001
        for n in needles:
            assert n in str(e), (n, str(e))
        return str(e)
    raise AssertionError(f"expected an error mentioning {needles}")


def _server_or_none():
    try:
        import server
        return server
    except ImportError:
        print("      (server half skipped: fastmcp not importable)")
        return None


def test_privacy_paths_mode_masks_names_under_the_profile():
    """The default mode (no [Privacy] section at all): every file and folder
    name under the profile becomes a token that keeps the extension; the
    well-known folders, the VoiceKit install root (itself under the profile
    on an installed copy), the Voice Macros Start Menu folder and %TEMP%'s own
    name stay readable; prose after a path is left alone."""
    with _privacy_sandbox() as s:
        inv = str(s.inv)
        vm = s.prof / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / \
            "Programs" / "Voice Macros" / "open send invoice.lnk"
        r = _pv({"file": inv, "dl": str(s.prof / "Downloads"),
                 "od": str(s.prof / "OneDrive - Example Corp" / "Documents" / "Doe LLC" / "t.xlsx"),
                 "vk": str(s.root / "macros" / "Send Invoice.ahk"),
                 "tmp": str(s.temp / "vk-snip" / "out.txt"),
                 "lnk": str(vm), "n": 5})
        assert re.fullmatch(rf"%USERPROFILE%\\Documents\\<dir#{_T}>\\<dir#{_T}>\\<file#{_T}>\.pdf",
                            r["file"]), r["file"]
        blob = json.dumps(r)
        assert "Smith" not in blob and "Clients" not in blob and "Doe" not in blob, blob
        assert r["dl"] == "%USERPROFILE%\\Downloads", r["dl"]
        assert re.fullmatch(rf"%USERPROFILE%\\OneDrive - Example Corp\\Documents\\<dir#{_T}>"
                            rf"\\<file#{_T}>\.xlsx", r["od"]), r["od"]
        assert r["vk"] == "%USERPROFILE%\\AppData\\Local\\Programs\\VoiceKit\\macros\\Send Invoice.ahk", \
            "the install root and automation names stay readable"
        assert re.fullmatch(rf"%TEMP%\\<dir#{_T}>\\<file#{_T}>\.txt", r["tmp"]), r["tmp"]
        assert r["lnk"].endswith("\\Voice Macros\\open send invoice.lnk"), r["lnk"]
        assert r["n"] == 5
        # Prose around a path: an existing file ends where its name ends; a
        # quoted folder ends at the closing quote; a missing file at its extension.
        note = _pv(f"Saved {inv} to disk; '{s.client}' is the folder. "
                   f"{s.client / '2026 Draft Smith.docx'} was not found.")
        assert re.fullmatch(rf"Saved %USERPROFILE%\\Documents\\<dir#{_T}>\\<dir#{_T}>\\<file#{_T}>\.pdf"
                            rf" to disk; '%USERPROFILE%\\Documents\\<dir#{_T}>\\<dir#{_T}>' is the "
                            rf"folder\. %USERPROFILE%\\Documents\\<dir#{_T}>\\<dir#{_T}>\\<file#{_T}>"
                            rf"\.docx was not found\.", note), note
        # Forward slashes, and a JSON-escaped (doubled backslash) spelling.
        fwd = _pv(inv.replace("\\", "/"))
        assert re.fullmatch(rf"%USERPROFILE%/Documents/<dir#{_T}>/<dir#{_T}>/<file#{_T}>\.pdf", fwd), fwd
        esc = _pv(json.dumps({"p": inv}))
        assert "Smith" not in esc and "<file#" in esc, esc
        # Stable: the same name, the same token, every call; masking a masked
        # response again changes nothing.
        assert _pv({"x": inv})["x"] == r["file"]
        assert _pv(r["file"]) == r["file"]
        assert _pv({"k": inv.upper()})["k"].split("\\")[-1].lower() == \
            r["file"].split("\\")[-1].lower(), \
            "case-folded: the same name in another case is the same token"


def test_privacy_tokens_are_stable_across_processes_and_the_key_is_made_once():
    """A token handed out yesterday must still mean the same file today: the
    per-install key is created once (and only when something is masked), the
    map persists, and a fresh process derives the very same token."""
    with _privacy_sandbox() as s:
        key = s.root / "logs" / pv.KEY_FILE
        tmap = s.root / "logs" / pv.MAP_FILE
        _pv({"a": "no paths here", "b": str(s.prof / "Documents"), "c": str(s.root / "macros")})
        assert not key.exists() and not tmap.exists(), \
            "nothing to mask -> no key and no map written"
        first = _pv(str(s.inv))
        assert key.exists() and tmap.exists()
        key_bytes = key.read_bytes()
        assert re.fullmatch(rb"[0-9a-f]{64}\r?\n", key_bytes), key_bytes
        pv._MAPS.clear()
        pv._KEY_CACHE.clear()               # as a restarted server would start
        assert _pv(str(s.inv)) == first
        assert key.read_bytes() == key_bytes, "the key is reused, never rewritten"
        import sys
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import privacy as pv; "
                "pv.PROFILE_OVERRIDE, pv.TEMP_OVERRIDE = sys.argv[2], sys.argv[3]; "
                "print(pv.protect(sys.argv[4], root=sys.argv[5]))")
        out = subprocess.run([sys.executable, "-c", code, str(REAL_ROOT / "mcp"), str(s.prof),
                              str(s.temp), str(s.inv), str(s.root)],
                             capture_output=True, text=True, timeout=60)
        assert out.stdout.strip() == first, (out.stdout, out.stderr, first)
        assert key.read_bytes() == key_bytes
        data = json.loads(tmap.read_text(encoding="utf-8"))
        names = {v["t"] for v in data["tokens"].values()}
        assert {"Clients", "Smith John", "2025 Invoice Smith"} <= names, names
        # A different install (another key) gets different tokens.
        with _privacy_sandbox() as s2:
            assert _pv(str(s2.inv)) != first


def test_privacy_bare_names_are_masked_in_the_same_response():
    """A snippet that prints the path and then just the file name must not
    leak the name the path already hid — in any field of the same response.
    A longer word that merely starts with the name is left alone."""
    with _privacy_sandbox() as s:
        r = _pv({"output": f"{s.inv}\n2025 Invoice Smith.pdf\nfolder: Smith John\nSmith Johnson "
                           f"stays\n2025 Invoice SMITH",
                 "note": "Opened Smith John's file", "Smith John": "keys are left alone"})
        lines = r["output"].split("\n")
        toks = re.findall(rf"<(?:dir|file)#{_T}>", lines[0])
        assert len(toks) == 3, lines[0]
        assert lines[1] == toks[2] + ".pdf", lines
        assert lines[2] == "folder: " + toks[1], lines
        assert lines[3] == "Smith Johnson stays", "whole names only"
        assert lines[4] == toks[2], "caseless"
        assert r["note"] == f"Opened {toks[1]}'s file", r["note"]
        assert "Smith John" in r, "dict keys never get the bare-name pass"
        # A name that only ever appears bare is NOT caught (documented limit).
        assert _pv({"t": "Client: Smith John"})["t"] == "Client: Smith John"


def test_privacy_bare_pass_spares_keys_own_names_and_everyday_words():
    """2026-12-23 field feedback: the bare-name pass rewrote an argument KEY
    ('sheet=%TEMP%\\...\\sheet.csv' came back '<file#..>=...'), a sentence's
    subject ('Zephyr rows ...' after a 'zephyr.csv' fixture), a readable
    macro path ('macros\\<dir#..>.ahk' because a %TEMP% folder had the
    automation's name) and VoiceKit's own temp names ('The <file#..> failed
    to load'). Now: keys before '=' stay; a one-word name is replaced only in
    a case it was found in or in ALL CAPS, and never when it is an everyday
    file/data word or an automation's own name; text the path pass left
    readable is never rewritten; VoiceKit's own temp folders and files are
    readable by their exact shapes. Multi-part names keep the caseless
    whole-word match (test_privacy_bare_names_are_masked_in_the_same_response)."""
    old_ahk = os.environ.get("VOICEKIT_AHK")
    libs = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))
    try:
        _privacy_bare_pass_cases(libs)
    finally:
        if old_ahk is None:
            os.environ.pop("VOICEKIT_AHK", None)
        else:
            os.environ["VOICEKIT_AHK"] = old_ahk


def _privacy_bare_pass_cases(libs):
    with _privacy_sandbox(libs=libs) as s:
        tok = rf"<(?:dir|file)#{_T}>"
        # (1) An argument key is never a name.
        r = _pv({"args": [f"sheet={s.temp}\\rr_fixture\\sheet.csv",
                          f"--zephyr={s.temp}\\rr_fixture\\zephyr.csv"],
                 "note": "Zephyr rows came from a test file.", "o": "read zephyr.csv; sheet 2",
                 "z": "zephyr: 3 rows, ZEPHYR done, zephyr==x"})
        a0, a1 = r["args"]
        assert re.fullmatch(rf"sheet=%TEMP%\\<dir#{_T}>\\<file#{_T}>\.csv", a0), a0
        assert re.fullmatch(rf"--zephyr=%TEMP%\\<dir#{_T}>\\<file#{_T}>\.csv", a1), a1
        ztok = re.findall(tok, a1)[1]
        assert r["note"] == "Zephyr rows came from a test file.", \
            "a one-word name in another case is an ordinary word"
        assert r["o"] == f"read {ztok}.csv; sheet 2", r["o"]
        assert r["z"] == f"{ztok}: 3 rows, {ztok} done, {ztok}==x", \
            "the found case and ALL CAPS are masked; '==' is no key"
        # (2) An automation's own name, and a readable path, are never rewritten.
        (s.root / "macros" / "ReconcileOrders.ahk").write_text("; x\n", encoding="utf-8")
        mpath = "%USERPROFILE%\\AppData\\Local\\Programs\\VoiceKit\\macros\\ReconcileOrders.ahk"
        r = _pv({"a": str(s.temp / "ReconcileOrders" / "r.html"),
                 "b": str(s.root / "macros" / "ReconcileOrders.ahk"),
                 "c": "ReconcileOrders finished", "d": "Reconcile Orders finished"})
        assert re.fullmatch(rf"%TEMP%\\<dir#{_T}>\\<file#{_T}>\.html", r["a"]), r["a"]
        assert r["b"] == mpath, r["b"]
        assert r["c"] == "ReconcileOrders finished" and r["d"] == "Reconcile Orders finished", r
        # A readable path whose name equals a masked client folder stays
        # readable; the same name in prose elsewhere is still masked.
        os.environ["VOICEKIT_AHK"] = "Q:\\AhkTools\\AutoHotkey64.exe"     # a tree outside the profile
        # (Since the review of 2026-12-23 a readable name with a space is kept
        # only when its folder lists it: test_privacy_review_findings_stay_closed.)
        (s.root / "logs" / "Smith John.txt").write_text("x", encoding="utf-8")
        r = _pv({"p": str(s.inv), "l": str(s.root / "logs" / "Smith John.txt"),
                 "q": "Q:\\AhkTools\\Smith John\\notes.txt was read", "x": "Smith John called"})
        dtok = re.findall(tok, r["p"])[1]
        assert r["l"] == "%USERPROFILE%\\AppData\\Local\\Programs\\VoiceKit\\logs\\Smith John.txt", r
        assert r["q"] == "Q:\\AhkTools\\Smith John\\notes.txt was read", r["q"]
        assert r["x"] == f"{dtok} called", r["x"]
        assert "\ue000" not in json.dumps(r) and "\ue001" not in json.dumps(r)
        # Nothing to mask at all: still no marker left behind.
        r = _pv({"l": str(s.root / "logs" / "a.txt")})
        assert r["l"] == "%USERPROFILE%\\AppData\\Local\\Programs\\VoiceKit\\logs\\a.txt", r
        # (3) VoiceKit's own temp folders and files are readable by exact shape.
        own = {"n": "The snippet failed to load or run - see 'errors'.",
               "e": f"{s.temp}\\vk-snippet-abcd_123\\snippet.ahk (snippet line 2)",
               "p": f"{s.temp}\\vk-probe-k2j4h6g8\\probe-stdout.txt",
               "r": f"{s.temp}\\VoiceKit\\runs\\r20261223-101500-a1b2c3\\test-log.txt",
               "j": f"{s.temp}\\VoiceKit\\runs\\r20261223-101500-a1b2c3\\Smith.txt",
               "w": f"{s.temp}\\vk-snippet-abcd123\\snippet.ahk",
               "x": f"{s.temp}\\vk-snippet-abcd_123\\Smith.xlsx"}
        r = _pv(own)
        assert r["n"] == own["n"], r["n"]
        assert r["e"] == "%TEMP%\\vk-snippet-abcd_123\\snippet.ahk (snippet line 2)", r["e"]
        assert r["p"] == "%TEMP%\\vk-probe-k2j4h6g8\\probe-stdout.txt", r["p"]
        assert r["r"] == "%TEMP%\\VoiceKit\\runs\\r20261223-101500-a1b2c3\\test-log.txt", r["r"]
        assert re.fullmatch(rf"%TEMP%\\VoiceKit\\runs\\r20261223-101500-a1b2c3\\<file#{_T}>\.txt",
                            r["j"]), "anything else in a run folder stays masked"
        assert re.fullmatch(rf"%TEMP%\\<dir#{_T}>\\<file#{_T}>\.ahk", r["w"]), \
            "only the exact 8-character suffix is VoiceKit's"
        assert re.fullmatch(rf"%TEMP%\\vk-snippet-abcd_123\\<file#{_T}>\.xlsx", r["x"]), r["x"]
        # (4) Everyday words as folder names don't shred prose.
        for nm in ("out", "Final", "index", "Smith"):
            (s.prof / "Documents" / nm).mkdir()
        r = _pv({"f": [str(s.prof / "Documents" / nm / "a.pdf") for nm in ("out", "Final",
                                                                          "index", "Smith")],
                 "t": "2 out of 3 done; Final check; index rebuilt; FINAL",
                 "s1": "Smith called", "s2": "SMITH called", "s3": "smith called"})
        assert all("<dir#" in f for f in r["f"]), r["f"]
        stok = re.findall(tok, r["f"][3])[0]
        assert r["t"] == "2 out of 3 done; Final check; index rebuilt; FINAL", r["t"]
        assert r["s1"] == f"{stok} called" and r["s2"] == f"{stok} called", r
        # Changed by the review of 2026-12-23: a one-word name found
        # Capitalised is matched caseless (only one found all lowercase,
        # 'zephyr' above, keeps prose in other cases).
        assert r["s3"] == f"{stok} called", "a Capitalised one-word name: caseless"
        # (5) Through the server: a snippet's own temp folder is readable.
        server = _server_or_none()
        if server is not None:
            g = server._guard(vk.run_ahk_snippet, "Out(A_ScriptDir)\nOut(A_ScriptName)", 30)
            assert re.fullmatch(r"%TEMP%\\vk-snippet-[a-z0-9_]{8}\nsnippet\.ahk", g["output"]), g
            g = server._guard(vk.run_ahk_snippet, "x := (", 30)
            assert "snippet.ahk" in g.get("errors", "") and "<file#" not in json.dumps(g), g
            assert "The snippet failed" in g.get("note", ""), g


def test_privacy_status_titles_and_dialogs_mask_file_names():
    """2026-12-23 field feedback: a hotkey body's status line ('Pasted <a
    client's file>.xlsx'), an activity-log line, a dialog's text and the
    window title of inspect_focus / dump_uia_tree ('2026 Plan - <name> -
    Excel') carried client names outside any path, so only the lines that
    happened to hold a full path came back masked. Now the fields listed in
    voicekit_writer.TEXT_FIELDS mask every file name with an extension
    (status, log and dialog text) and the document part of a window title
    (the app name kept); the same name is then masked wherever else the
    reply shows it; a masked title handed back as dump_uia_tree's window
    still finds the window; and in strict mode a message the script itself
    showed is sent as its length only."""
    tok = rf"<file#{_T}>"
    with _privacy_sandbox() as s:
        tf = vk.TEXT_FIELDS["list_automations"]
        texts = ["Wrote 2025 Ownership Map - Smith.html", "Pasted Smith Jane.xlsx into Summary",
                 "Page 3 of 7", "Saved SplitPages.ahk at v1.3, e.g. example.com",
                 "Read Report.pdf; wrote result.txt and logs\\body-status-Zz.txt",
                 "Done: Smith John", "Opened ReconcileOrders.steps.txt"]
        (s.root / "workflows" / "ReconcileOrders.steps.txt").write_text("; p\n", encoding="utf-8")
        r = _pv({"hotkey_modules": [{"status": {"text": t}} for t in texts],
                 "x": "2025 Ownership Map - Smith.html sent; smith jane.xlsx"}, text_fields=tf)
        got = [m["status"]["text"] for m in r["hotkey_modules"]]
        assert re.fullmatch(rf"Wrote {tok}\.html", got[0]), got[0]
        assert re.fullmatch(rf"Pasted {tok}\.xlsx into Summary", got[1]), got[1]
        assert got[2:] == texts[2:], "no file name, a program file, VoiceKit's own files, " \
                                     "an everyday word and an automation stay as they are"
        assert r["x"] == got[0][6:] + " sent; " + got[1][7:-13], \
            "the same names elsewhere in the reply (multi-part: caseless)"
        assert "Smith" not in json.dumps(r["x"]), r
        # Through the server: list_automations with a real status file.
        (s.root / "hotkeys" / "ExportZz.ahk").write_text("; module\n", encoding="utf-8")
        (s.root / "logs" / "body-status-ExportZz.txt").write_text(
            "2026-12-23 10:00:00|Wrote Smith Jane.xlsx (3 sheets)", encoding="utf-8")
        (s.root / "logs" / "created.log").write_text(
            "2026-12-23 10:00:01 | Split Pages | Saved Statement Smith.pdf (3 pages)\n",
            encoding="utf-8")
        server = _server_or_none()
        if server is not None:
            g = server._guard(vk.list_automations)
            st = next(m for m in g["hotkey_modules"] if m["name"] == "Export Zz")["status"]["text"]
            assert re.fullmatch(rf"Wrote {tok}\.xlsx \(3 sheets\)", st), st
            assert "Smith" not in json.dumps(g), "every name in the listing is masked"
            lg = server._guard(vk.read_log, "activity", 10, None)
            assert re.fullmatch(rf"2026-12-23 10:00:01 \| Split Pages \| Saved {tok}\.pdf "
                                rf"\(3 pages\)", lg["lines"][0]), lg
        # Window titles: the document part, the app kept; a masked title
        # handed back as dump_uia_tree's window finds the real window.
        sent: list = []
        title = "2026 Plan - Smith 1222 - Excel"

        def probe(header):
            def run(args, timeout=30):
                sent.append(args)
                return header + "\n\n" + f'Window "{title}"\n  Edit "Name Box"'
            return run
        hdr = (f"window_title={title}\nwindow_class=XLMAIN\nwindow_exe=EXCEL.EXE\nvisited=2\n"
               f"cut_at_depth=0\nbudget_hit=0\ntime_hit=0\nlines_hit=0\nfingerprint=ab\nlines=2")
        tf = vk.TEXT_FIELDS["dump_uia_tree"]
        with _patched(_run_uia_probe=probe(hdr)):
            r = _pv(vk.dump_uia_tree(None), text_fields=tf)
            assert re.fullmatch(rf"{tok} - Excel", r["window_title"]), r["window_title"]
            assert r["tree"].startswith(f'Window "{r["window_title"]}"'), r["tree"]
            assert "Smith" not in json.dumps(r), r
            _raises(lambda: vk.dump_uia_tree(r["window_title"], root_name=r["window_title"]),
                    "didn't report the root element")      # the fake probe names no root
            assert sent[-1][1] == title and sent[-1][6] == title, sent[-1]
            if server is not None:
                g = server._guard(vk.dump_uia_tree, r["window_title"])
                assert sent[-1][1] == title and g["window_title"] == r["window_title"], g
        for t, exe, kept in (("Book1 - Excel", "EXCEL.EXE", True),
                             ("New Tab - Google Chrome", "chrome.exe", True),
                             ("Smith John", "explorer.exe", False),
                             ("Documents", "explorer.exe", True),
                             ("Smith John", "notepad.exe", True),
                             ("Zebra Holdings - Workflow Studio", "AutoHotkey64.exe", True)):
            r = _pv({"window_title": t, "window_exe": exe}, text_fields=tf)
            assert (r["window_title"] == t) == kept, (t, exe, r)
        r = _pv({"window_title": "Smith John", "window_exe": "explorer.exe"}, text_fields=tf)
        assert re.fullmatch(rf"<dir#{_T}>", r["window_title"]), r
        # Dialogs: file names in their text and title masked; the text kept in
        # paths mode (it is read_module_status' diagnostic).
        dialogs = [{"title": "Export Zz", "text": "Totals 12,345.67 written to Smith Jane.xlsx",
                    "kind": "message", "buttons": ["OK"], "pid": 7},
                   {"title": "ExportZz.body.ahk", "text": "Error: no such file\n\u25b6 012: x()",
                    "kind": "error", "buttons": ["ExitApp", "Continue"], "pid": 7}]
        rows = [{"base": "ExportZz", "pid": 7, "started": "2026-12-23 10:00:00"}]
        tf = vk.TEXT_FIELDS["read_module_status"]
        with _patched(_body_processes=lambda: rows, _process_dialogs=lambda pids: dialogs):
            r = _pv(vk.read_module_status("Export Zz"), text_fields=tf)
            assert re.fullmatch(rf"Totals 12,345\.67 written to {tok}\.xlsx",
                                r["dialog"]["text"]), r["dialog"]
            assert r["dialogs"][1]["text"] == dialogs[1]["text"], r["dialogs"]
            if server is not None:
                g = server._guard(vk.read_module_status, "Export Zz")
                assert "Smith" not in json.dumps(g) and "12,345.67" in g["dialog"]["text"], g
    with _privacy_sandbox(settings="[Privacy]\nMode=strict\n") as s:
        (s.root / "hotkeys" / "ExportZz.ahk").write_text("; module\n", encoding="utf-8")
        with _patched(_body_processes=lambda: rows, _process_dialogs=lambda pids: dialogs):
            r = _pv(vk.read_module_status("Export Zz"), text_fields=tf)
        d0, d1 = r["dialogs"]
        assert "text" not in d0 and d0["text_chars"] == len(dialogs[0]["text"]), d0
        assert "text" not in r["dialog"] and r["dialog"]["title"] == "Export Zz", r["dialog"]
        assert d1["text"] == dialogs[1]["text"], "AutoHotkey's error dialog keeps its text"
        r = _pv({"dialogs": [{"kind": "MsgBox", "title": "T", "text": "Smith owes 40"},
                             {"kind": "FileSelect", "title": "", "text": "C:\\Scans"}]},
                text_fields=vk.TEXT_FIELDS["run_automation"])
        assert r["dialogs"][0] == {"kind": "MsgBox", "title": "T", "text_chars": 13}, r
        assert r["dialogs"][1]["text"] == "C:\\Scans", r
        # A VkAlert / VkFinish record is a message the script showed: in
        # strict mode its text goes as its length too, in every run reply
        # (review 2026-12-23: it went out in full); its title keeps the
        # status rule.
        alert = {"title": "Smith Jane.xlsx", "text": "Totals 12,345.67 checked"}
        for tool in ("run_automation", "read_job", "run_workflow_batch"):
            r = _pv({"alerts": [dict(alert, final=True)]}, text_fields=vk.TEXT_FIELDS[tool])
            a = r["alerts"][0]
            assert "text" not in a and a["text_chars"] == len(alert["text"]), (tool, a)
            assert re.fullmatch(rf"{tok}\.xlsx", a["title"]) and a["final"], (tool, a)
    with _privacy_sandbox():
        r = _pv({"alerts": [dict(alert)]}, text_fields=vk.TEXT_FIELDS["read_job"])
        assert r["alerts"][0]["text"] == alert["text"], "paths mode keeps an alert's text"


def test_privacy_review_findings_stay_closed():
    """The review of 2026-12-23 (after the field-feedback changes to the
    bare pass and the new status / title rules) found names that went out in
    clear. Each is pinned here; every assertion failed before its fix.
    F1/F9 the status rule cut a client file name at ', ' '; ' '. ' '(' '['
    and took any relative folder named like one of VoiceKit's as VoiceKit's;
    F2 a readable tree's last segment kept the prose after it from the bare
    pass; F3 any name before '=' was skipped as an argument key; F4 a
    one-word name was masked only in the found spelling; F5 incoming U+E000
    / U+E001 shielded a name; F7 a title with no app part, or an AutoHotkey
    window's, was sent as it is; F11 a temp folder in another case read as
    VoiceKit's; and dump_uia_tree's page-mode root carried the page title.
    Its verification found four more: D1 an extension followed by a curly
    quote, '|', '-' or '}'; D2 'smith.jane.pdf' kept '.jane'; D3 the page
    root kept a title's ' - Smith Jane' end; D4 'Smith="1"' read as a key."""
    tok = rf"<(?:dir|file)#{_T}>"
    with _privacy_sandbox() as s:
        inv = str(s.inv)                        # ...\Clients\Smith John\2025 Invoice Smith.pdf
        tf = vk.TEXT_FIELDS["read_log"]

        def line(t):
            return _pv({"lines": [t]}, text_fields=tf)["lines"][0]
        # F1: the usual client file shapes are masked whole.
        for t, kept in (("Saved Smith, Jane.pdf", "Saved "),
                        ("Wrote Smith & James, LLC.xlsx", "Wrote "),
                        ("Pasted Smith Jane (2025).xlsx", "Pasted "),
                        ("Wrote Smith J. 2025.pdf", "Wrote "),
                        ("Wrote Smith Jane [final].pdf", "Wrote "),
                        ("Wrote Smith Jane.Xlsx", "Wrote "),
                        ("Smith Jane wrote 2025.pdf", ""),
                        ("Alive, on a dialog ('Smith Jane.pdf') - x", "Alive, on a dialog ('")):
            got = line(t)
            assert got.startswith(kept) and "Smith" not in got and "James" not in got \
                and "Jane" not in got and re.search(tok, got), (t, got)
        # D1 (verify 2026-12-23): an extension ends at any punctuation — a
        # closing curly quote, '|', '-', '}', '>', a dash — not only . , ; : ) ].
        for t, end in (("Saved \u201cSmith Jane.pdf\u201d ok", "\u201d ok"),
                       ("Saved \u2018Smith Jane.pdf\u2019 ok", "\u2019 ok"),
                       ("Saved Smith Jane.pdf|42", "|42"), ("Saved Smith Jane.pdf-done", "-done"),
                       ("Saved Smith Jane.pdf}", "}"), ("Saved Smith Jane.pdf>x", ">x"),
                       ("Saved Smith Jane.xlsx\u2014done", "\u2014done")):
            got = line(t)
            assert re.fullmatch(r"Saved \S?" + tok + r"\.(?:pdf|xlsx)" + re.escape(end), got), (t, got)
        # D2: a dotted name in one case runs to its LAST extension.
        for t, ext in (("Saved smith.jane.pdf", "pdf"), ("Saved SMITH.JANE.PDF", "PDF"),
                       ("Saved james.smith.xlsx", "xlsx"), ("Saved jane.smith.final.csv", "csv"),
                       ("Saved Smith, Jane & James (2025) v2.final.xlsx", "xlsx")):
            got = line(t)
            assert re.fullmatch(rf"Saved {tok}\.{ext}", got), (t, got)
        # ...and an abbreviation, a version, a program file and a web name are no file.
        for t in ("Saved SplitPages.ahk at v1.3, e.g. example.com", "Mr.Smith arrived",
                  "Read Report.pdf; wrote result.txt and logs\\body-status-Zz.txt",
                  "Built v1.2-beta and 3.5-4.0", "an index.html-like page",
                  "see example.com/x, mail jane@example.com", "Saved Report.pdf.Next"):
            assert line(t) == t, (t, line(t))
        # F9: a relative folder is VoiceKit's only when the file is there.
        for t in ("Saved docs\\Smith Jane.pdf", "Moved to tests/Smith Jane 2025.xlsx",
                  "Saved logs\\Smith Jane.txt"):
            got = line(t)
            assert "Smith" not in got and re.search(tok, got), (t, got)
        (s.root / "logs" / "Kept Name.txt").write_text("x", encoding="utf-8")
        assert line("Saved logs\\Kept Name.txt") == "Saved logs\\Kept Name.txt"
        # F2: prose after a readable path still gets the bare pass.
        r = _pv({"p": inv,
                 "u": str(s.prof / "AppData" / "Local" / "Programs" / "Python") +
                 "\\Python312 crashed reading Smith John",
                 "v": str(s.root / "macros" / "Nope") + " was sent to Smith John",
                 "w": str(s.root / "macros" / "Nope.ahk") + " was sent to Smith John"})
        dtok = re.findall(tok, r["p"])[1]
        assert r["u"].endswith(f"\\Python312 crashed reading {dtok}"), r["u"]
        assert r["v"].endswith(f"\\macros\\Nope was sent to {dtok}"), r["v"]
        assert r["w"].endswith(f"\\macros\\Nope.ahk was sent to {dtok}"), r["w"]
        old_ahk = os.environ.get("VOICEKIT_AHK")
        os.environ["VOICEKIT_AHK"] = "Q:\\AhkTools\\AutoHotkey64.exe"
        try:
            r = _pv({"p": inv, "q": "Q:\\AhkTools\\lib crashed for Smith John",
                     "o": "Q:\\AhkTools\\notes.txt was read by Smith John"})
        finally:
            if old_ahk is None:
                os.environ.pop("VOICEKIT_AHK", None)
            else:
                os.environ["VOICEKIT_AHK"] = old_ahk
        assert r["q"] == f"Q:\\AhkTools\\lib crashed for {dtok}", r["q"]
        assert r["o"] == f"Q:\\AhkTools\\notes.txt was read by {dtok}", r["o"]
        # F3: only an identifier before '=' and a path or quoted value is a key.
        (s.prof / "Documents" / "Smith").mkdir()
        r = _pv({"p": [inv, str(s.prof / "Documents" / "Smith" / "a.pdf")],
                 "t": ["Smith John=1,234.56 James=2", "Smith=1,234.56",
                       f"Smith={s.temp}\\a.csv", f"x Smith John={s.temp}\\a.csv",
                       # D4: a quote alone is no path; a quoted path or a path is.
                       'Smith="1,234.56"', "smith='x' y", 'x (SMITH="12")',
                       f'Smith="{s.temp}\\zq9 x.csv"', 'Smith="C:\\Temp\\a b.csv"',
                       "Smith=C:\\Temp\\a.csv"]})
        stok = re.findall(tok, r["p"][1])[0]
        assert r["t"][0] == f"{dtok}=1,234.56 James=2", r["t"]
        assert r["t"][1] == f"{stok}=1,234.56", r["t"]
        assert re.fullmatch(rf"Smith=%TEMP%\\{tok}\.csv", r["t"][2]), r["t"]
        assert r["t"][3].startswith(f"x {dtok}=%TEMP%"), "a name with a space is never a key"
        assert r["t"][4:7] == [f'{stok}="1,234.56"', f"{stok}='x' y", f'x ({stok}="12")'], r["t"]
        assert re.fullmatch(rf'Smith="%TEMP%\\{tok}\.csv"', r["t"][7]), r["t"]
        assert r["t"][8:] == ['Smith="C:\\Temp\\a b.csv"', "Smith=C:\\Temp\\a.csv"], r["t"]
        # F4: a one-word name found Capitalised or in capitals: caseless.
        for nm in ("SMITHJAMES", "jamesltd", "Zebraholdings"):
            (s.prof / "Documents" / nm).mkdir()
        r = _pv({"p": [str(s.prof / "Documents" / nm / "a.pdf") for nm in
                       ("SMITHJAMES", "jamesltd", "Zebraholdings")],
                 "t": "Smithjames called; SmithJames; Jamesltd paid; JAMESLTD; jamesltd; zebraholdings, ZebraHoldings"})
        t1, t2, t3 = (re.findall(tok, p)[0] for p in r["p"])
        assert r["t"] == (f"{t1} called; {t1}; Jamesltd paid; {t2}; {t2}; {t3}, {t3}"), r["t"]
        # F5: incoming markers shield nothing and never vanish unseen.
        r = _pv({"p": inv, "t": "page says \ue000Smith John\ue001 owes",
                 "\ue000k\ue001": ["\ue001", "\ue000"]})
        assert r["t"] == f"page says \ufffd{dtok}\ufffd owes", r["t"]
        blob = json.dumps(r, ensure_ascii=False)
        assert "\ue000" not in blob and "\ue001" not in blob and "\ufffdk\ufffd" in r, r
        assert _pv("\ue000Smith John\ue001 " + inv).startswith(f"\ufffd{dtok}\ufffd "), \
            "error text (a plain string) too"
        # F7: titles with no app part, and AutoHotkey windows, get the status rule.
        tt = vk.TEXT_FIELDS["inspect_focus"]
        for title, exe in (("Smith Jane.xlsx", "EXCEL.EXE"), ("Smith Jane.pdf", "AutoHotkey64.exe"),
                           ("Smith Jane.jpg \u200e- Photos", "Photos.exe")):
            r = _pv({"window_title": title, "window_exe": exe, "ancestry": ["Smith Jane.xlsx"]},
                    text_fields=tt)
            assert "Smith" not in json.dumps(r), (title, r)
        r = _pv({"window_title": "Smith Jane.xlsx  -  Saved - Excel", "window_exe": "EXCEL.EXE",
                 "ancestry": ["Smith Jane.xlsx"]}, text_fields=tt)
        assert "Smith" not in json.dumps(r), r
        assert re.fullmatch(rf"{tok}\.jpg \u200e- Photos", _pv(
            {"window_title": "Smith Jane.jpg \u200e- Photos", "window_exe": "Photos.exe"},
            text_fields=tt)["window_title"]), "the app part stays"
        # F11: the tempfile folders are VoiceKit's only in tempfile's own case.
        r = _pv({"a": f"{s.temp}\\VK-SNIPPET-SMITHJAN\\snippet.ahk",
                 "b": f"{s.temp}\\vk-snippet-smithjan\\SNIPPET.AHK",
                 "c": f"{s.temp}\\vk-snippet-smithjan\\snippet.ahk"})
        assert re.fullmatch(rf"%TEMP%\\{tok}\\{tok}\.ahk", r["a"]), r["a"]
        assert re.fullmatch(rf"%TEMP%\\vk-snippet-smithjan\\{tok}\.AHK", r["b"]), r["b"]
        assert r["c"] == "%TEMP%\\vk-snippet-smithjan\\snippet.ahk", r["c"]
        # The page-mode root: the page title in it is masked WHOLE (D3: the
        # title rule's app-part split kept ' - Smith Jane' at its end).
        td = vk.TEXT_FIELDS["dump_uia_tree"]
        for root, rest in (('Document "Smith Jane - Example Portal" <id=RootWebArea>',
                            '" <id=RootWebArea>'),
                           ('Document "Invoice 1234 - Smith Jane" <id=RootWebArea>',
                            '" <id=RootWebArea>'),
                           ('Document "Portal - Zebra Holdings Smith" @1,2 3x4', '" @1,2 3x4'),
                           ('Document "Account \u2014 James Smith" = "https://x" @none',
                            '" = "https://x" @none'),
                           ('Document "Smith Jane.pdf" = "https://x" @1,2 30x40',
                            '.pdf" = "https://x" @1,2 30x40'),
                           ('Document "Smith Jane.pdf" @none', '.pdf" @none')):
            hdr = ("window_title=Return - Google Chrome\nwindow_class=Chrome_WidgetWin_1\n"
                   f"window_exe=chrome.exe\nscope=page\nroot={root}\nvisited=2\ncut_at_depth=0\n"
                   "budget_hit=0\ntime_hit=0\nlines_hit=0\nfingerprint=ab\nlines=2")
            with _patched(_run_uia_probe=lambda args, timeout=30, h=hdr, t=root:
                          h + "\n\n" + t + '\n  Button "b"'):
                r = _pv(vk.dump_uia_tree("ahk_exe chrome.exe"), text_fields=td)
            assert re.fullmatch(rf'Document "{tok}' + re.escape(rest), r["root"]), r["root"]
            assert not re.search("Smith|James|Zebra", json.dumps(r)), r
        # ...with the window title's document part as the same token.
        r = _pv({"window_title": "Invoice 1234 - Smith Jane - Google Chrome", "window_exe": "chrome.exe",
                 "root": 'Document "Invoice 1234 - Smith Jane" <id=x>'}, text_fields=td)
        wtok = re.fullmatch(rf"({tok}) - Google Chrome", r["window_title"]).group(1)
        assert r["root"] == f'Document "{wtok}" <id=x>', r
        assert _pv({"root": 'Document "New Tab" @none', "window_exe": "chrome.exe"},
                   text_fields=td)["root"] == 'Document "New Tab" @none'
        r = _pv({"root": 'Document [13 chars] <id=RootWebArea>', "window_exe": "chrome.exe"},
                text_fields=td)
        assert r["root"] == 'Document [13 chars] <id=RootWebArea>', r


def test_privacy_long_lines_stay_linear():
    """Review 2026-12-23: the status rule backtracked over a whole word at
    every start (a 40,000-character word took 5 s, 80,000 about 20 s). Every
    pass is linear now: a 200,000-character line of one word, of 'a.b.c...',
    of 'x=x=...' and of a long word ending '.pdf' each take under a second,
    in a status field, a plain field and a key, with a name found in the same
    reply so the bare pass runs too. The 5,000-path bound is
    test_privacy_adversarial_leaks_stay_closed's."""
    with _privacy_sandbox() as s:
        (s.prof / "Documents" / "xab").mkdir()
        tf = vk.TEXT_FIELDS["read_log"]
        for label, text in (("one word", "a" * 200_000), ("a.b.c", "a." * 100_000),
                            ("x=x=", "x=" * 100_000), ("word.pdf", "ab" * 100_000 + ".pdf"),
                            ("ab.", "ab." * 66_000 + "pdf"), ("spaces.pdf", "x .pdf" * 33_000),
                            ("dots.", "." * 199_999 + "x")):
            t0 = time.perf_counter()
            _pv({"p": [str(s.inv), str(s.prof / "Documents" / "xab" / "a.pdf")], "lines": [text],
                 "t": text, text[:60_000]: 1, "q": str(s.root / "macros") + "\\" + text},
                text_fields=tf)
            took = time.perf_counter() - t0
            assert took < 1.0, f"{label}: {took:.2f} s"


def test_privacy_stop_words_hold_no_names():
    """Review 2026-12-23: the bare pass never replaces a word on its stop
    lists, so a client folder 'Page' left 'Page called, PAGE' in clear. No
    stop word may be a common surname or given name."""
    names = ("Page Pages Book Bill Mark Rose Price Field Banks Cash Day Post Stone Reed Wood "
             "Hall Lane King Law Long Small Young Gray Grey Brown White Green Black Jobs Job "
             "List Sample Sheets Claude Bell Ward Cook Baker Hunter Archer Fisher Mason Porter "
             "Carter Turner Walker Parker Cooper Hill Moore Rice Little Major Short Strong "
             "Sharp Wise Best Good Love May June April Grace Hope Faith Joy Victor Frank Will "
             "Bob Pat Sue Art Gene Dawn Summer Winter Spring Snow Frost Rain Storm Bird Fox "
             "Wolf Lamb Swan Crane Drake Finch Nash Ray Lee Reid Case Chase Cross Dean Fry Gold "
             "Silver Hart Hunt Jordan Kay Knight Lord Marsh Miles Noble Page Park Payne Pope "
             "Read Rich Ross Sage Shepherd Steel Sterling Street Tanner Tucker Wells West "
             "North South Bond Burns Hand Head Holmes Story Temple Bush Forest Glass Penny "
             "Ball Bank Barber Bishop Booth Chamberlain Clay Coffee Cotton Dock Fields Ford "
             "Fortune Gates Hale Hammer Hay Hood Horn Lake Land Lowe Mann Moon Rivers Root "
             "Salt Sands Ship Sparks Spears Star Sweet Tower Waters Wing Woods").split()
    stop = pv._KNOWN_WORDS | pv._VK_OWN_WORDS | pv._COMMON_WORDS
    found = sorted({n for n in names if n.casefold() in stop})
    assert not found, f"surnames or given names on a stop list: {found}"
    with _privacy_sandbox() as s:
        (s.prof / "Documents" / "Page").mkdir()
        r = _pv({"p": str(s.prof / "Documents" / "Page" / "a.pdf"), "t": "Page called, PAGE"})
        ptok = re.findall(rf"<dir#{_T}>", r["p"])[0]
        assert r["t"] == f"{ptok} called, {ptok}", r


def _text_field_values(obj, path):
    """Every value at key_path `path` ('*' = each list item) in obj."""
    if not path:
        return [obj]
    head, rest = path[0], path[1:]
    if head == "*":
        return [v for it in (obj if isinstance(obj, list) else []) for v in
                _text_field_values(it, rest)]
    if isinstance(obj, dict) and head in obj:
        return _text_field_values(obj[head], rest)
    return []


def test_privacy_text_fields_hit_every_reply_shape():
    """vk.TEXT_FIELDS names reply fields by key path, and a path that
    matches nothing masks nothing, silently. So every listed tool must still
    exist (a writer function the server routes through _guard), and the
    reply shapes that carry status, alert and dialog text are BUILT here by
    the writer itself (a run record and its listing, a running record on a
    dialog, a finished background test run, a test run's report, a live
    run's fields, list_running, the page-mode dump): each listed path is hit
    by at least one of them, and a file name put in every such field comes
    back masked."""
    server_src = (REAL_ROOT / "mcp" / "server.py").read_text(encoding="utf-8")
    for name in vk.TEXT_FIELDS:
        assert callable(getattr(vk, name, None)), f"TEXT_FIELDS lists '{name}': no such tool"
        assert f"_guard(vk.{name}" in server_src, f"TEXT_FIELDS lists '{name}': no server tool"
    nm = "Smith Jane.xlsx"
    hit: dict = {}

    def check(tool, reply, keep=()):
        for path, _kind in vk.TEXT_FIELDS[tool]:
            if _text_field_values(reply, path):
                hit.setdefault(tool, set()).add(path)
        out = _pv(reply, text_fields=vk.TEXT_FIELDS[tool])
        blob = json.dumps(out, ensure_ascii=False)
        assert "Smith" not in blob, (tool, blob)
        return out

    def dialog(i):
        return {"title": f"T{i} {nm}", "text": f"Saved {nm}", "kind": "MsgBox",
                "buttons": ["OK"], "pid": 999_990 + i, "default": nm, "returned": nm}
    with _privacy_sandbox() as s, _jobs_sandbox() as jobs, \
            _patched(_enforce_orphan_lifetimes=lambda: [], _same_process_alive=lambda p, c: False):
        def record(kind, files, ex=True, **meta):
            jid = f"j20261223-1000{len(list(jobs.iterdir())):02d}-abcd"
            d = jobs / jid
            d.mkdir()
            (d / "meta.json").write_text(json.dumps({"id": jid, "kind": kind, "name": "Zz",
                                                     "mode": "run", "pid": 999_999, "created": 1,
                                                     "started": "2026-12-23 10:00:00",
                                                     "started_epoch": time.time() - 5, **meta}),
                                         encoding="utf-8")
            if ex:
                (d / "exit.json").write_text(json.dumps({"state": "exited", "exit_code": 0,
                                                         "ended": "2026-12-23 10:00:05",
                                                         "ended_epoch": time.time()}),
                                             encoding="utf-8")
            for f, text in files.items():
                (d / f).write_text(text, encoding="utf-8")
            return jid
        status = {"status.txt": time.strftime("%Y%m%d%H%M%S") + f"|Wrote {nm}",
                  "alerts.txt": json.dumps({"title": nm, "text": f"Saved {nm}"}) + "\n"}
        jid = record("automation", status)
        report = {"uncaught_error": {"message": f"Can't open {nm}", "extra": nm},
                  "module_errors": [{"message": f"Can't open {nm}", "extra": nm,
                                     "script": "Zz.body.ahk"}],
                  "dialogs": [dialog(1), dialog(2)], "dialog": dialog(3),
                  "status": {"text": f"Wrote {nm}"}, "alerts": [{"title": nm, "text": nm}]}
        jid2 = record("test_run", {"report.json": json.dumps(report)})
        check("read_job", vk.read_job(jid))
        check("read_job", vk.read_job(jid2))
        # The listing is brief (review 2026-12-23: it carried every record's
        # status, alerts and values, unmasked and unbounded): no text at all.
        listing = check("read_job", vk.read_job(None))
        assert listing["count"] == 2 and [j["job_id"] for j in listing["jobs"]] == [jid2, jid]
        for j in listing["jobs"]:
            assert set(j) <= set(vk._LISTING_KEYS) and j["name"] == "Zz", j
        # A record still running, on one dialog and on two.
        jid3 = record("automation", status, ex=False)
        for dl in ([dialog(4)], [dialog(5), dialog(6)]):
            with _patched(_same_process_alive=lambda p, c: True, _tree_of=lambda pid: [{"pid": pid}],
                          _process_dialogs=lambda pids, dl=dl: [dict(d) for d in dl]):
                out = check("read_job", vk.read_job(jid3))
            assert "Smith" not in out.get("note", "x"), out
        # A test run's report (run_automation, run_workflow_batch: the same
        # top level), and a live run's fields.
        folder = s.temp / "rr"
        folder.mkdir()
        lines = [{"kind": "MsgBox", "title": nm, "text": f"Saved {nm}"},
                 {"kind": "InputBox", "title": "Client", "text": "Name?", "default": nm,
                  "returned": nm},
                 {"kind": "error", "message": f"Can't open {nm}", "extra": nm},
                 {"kind": "error", "message": f"Can't open {nm}", "extra": nm,
                  "script": str(s.root / "hotkeys" / "bodies" / "Zz.body.ahk")}]
        (folder / "test-log.txt").write_text("\n".join(json.dumps(x) for x in lines),
                                             encoding="utf-8")
        (folder / "status.txt").write_text(time.strftime("%Y%m%d%H%M%S") + f"|Wrote {nm}", encoding="utf-8")
        (folder / "alerts.txt").write_text(status["alerts.txt"], encoding="utf-8")
        macro = s.root / "macros" / "Zz.ahk"
        r = {"exit_code": 0, "duration_s": 1.0, "timed_out": False, "killed": [],
             "left_running": [], "possibly_left_running": [], "cancelled": False}
        rep = vk._test_report(folder, r, macro, False, False, "Zz", 5, "")
        for tool in ("run_automation", "run_workflow_batch"):
            for dl in ([dialog(7)], [dialog(8), dialog(9)]):
                live = dict(rep)
                with _patched(_process_dialogs=lambda pids, dl=dl: [dict(d) for d in dl]):
                    vk._run_live_fields(live, folder, [1], False)
                check(tool, live)
        # list_running: a body's status line and the dialog it sits on.
        rows = [{"base": "Zz", "pid": 999_990 + 10, "started": "2026-12-23 10:00:00"}]
        with _patched(_body_processes=lambda: rows, _process_dialogs=lambda pids: [dialog(10)],
                      body_status=lambda b: {"text": f"Wrote {nm}", "when": "x", "age_seconds": 1}):
            check("list_running", vk.list_running())
            (s.root / "hotkeys" / "Zz.ahk").write_text("; m\n", encoding="utf-8")
            with _patched(_process_dialogs=lambda pids: [dialog(10), dialog(11)]):
                check("read_module_status", vk.read_module_status("Zz"))
        (s.root / "logs" / "body-status-Zz.txt").write_text(time.strftime("%Y%m%d%H%M%S") + f"|Wrote {nm}",
                                                           encoding="utf-8")
        check("list_automations", vk.list_automations())
        (s.root / "logs" / "created.log").write_text(f"2026-12-23 | x | Saved {nm}\n",
                                                     encoding="utf-8")
        check("read_log", vk.read_log("activity", 10, None))
        check("inspect_focus", {"window_title": f"{nm} - Excel", "window_exe": "EXCEL.EXE"})
        hdr = ("window_title=Example - Google Chrome\nwindow_class=Chrome_WidgetWin_1\n"
               f"window_exe=chrome.exe\nscope=page\nroot=Document \"{nm} - Example\" <id=R>\n"
               "visited=2\ncut_at_depth=0\nbudget_hit=0\ntime_hit=0\nlines_hit=0\n"
               "fingerprint=ab\nlines=1")
        with _patched(_run_uia_probe=lambda args, timeout=30: hdr + "\n\nButton \"b\""):
            check("dump_uia_tree", vk.dump_uia_tree("x"))
    for tool, fields in vk.TEXT_FIELDS.items():
        missed = [p for p, _k in fields if p not in hit.get(tool, set())]
        assert not missed, f"{tool}: TEXT_FIELDS paths no built reply has: {missed}"


def test_privacy_health_says_what_is_not_masked():
    """2026-12-23 field feedback: 'privacy: paths' next to the health block
    read as 'everything private is hidden'. server_info's block (only there:
    it is read once a session) carries one fixed sentence per mode saying
    what is NOT masked and where the guide says more; list_automations' full
    block and every slim block never do. The guide's 'What masking is not'
    names the one-word and everyday-word rules, and the testing guide asks
    for sample names in fixtures."""
    import guides
    server = _server_or_none()
    text = guides.PRIVACY
    for needle in ("one-word name", "everyday", "file name with an extension",
                   "document part of a window title", "never appear in a path"):
        assert needle in " ".join(text.split()), needle
    assert "Zebra Holdings" in guides.TESTING and "never a name read off" in \
        " ".join(guides.TESTING.split())
    if server is None:
        return
    for mode in ("paths", "strict", "off"):
        assert server._PRIVACY_NOT_MASKED[mode] and len(server._PRIVACY_NOT_MASKED[mode]) < 330
    assert "find='masking is not'" in server._PRIVACY_NOT_MASKED["paths"]
    # The review of 2026-12-23: the sentence claimed 'cell text (only file
    # names in them are)', which no field does. It claims what protect() does.
    for mode in ("paths", "strict"):
        said = server._PRIVACY_NOT_MASKED[mode]
        assert "sheet cells" in said and "file names with an extension" in said, said
        assert "cell text" not in said, said
    for needle in ("sheet cells", "starts with a digit", "all lowercase",
                   "another separator", "AutoHotkey window", "page dump's root"):
        assert needle in " ".join(text.split()), needle
    part = vk.read_reference("privacy", find="masking is not")
    assert part.get("sections") == 1 and "== What masking is not ==" in part["code"], part
    healthy = {"master_running": True, "modules_loaded": 3, "version": "9.9", "install_root":
               "x", "server_stale": False, "pid": "1", "heartbeat_age_s": 2}
    down = {**healthy, "master_running": False, "note": "VoiceKit isn't running."}
    for ini, mode in ((None, "paths"), ("[Privacy]\nMode=strict\n", "strict"),
                      ("[Privacy]\nMode=off\n", "off")):
        with _privacy_sandbox(settings=ini), _patched(health=lambda: dict(healthy)), \
                _patched(_python_processes=lambda: [], _client_config_files=lambda: []):
            si = server._guard(vk.server_info)["voicekit"]
            assert si["privacy"] == mode and \
                si["privacy_not_masked"] == server._PRIVACY_NOT_MASKED[mode], si
            assert "privacy_not_masked" not in server._guard(vk.list_automations)["voicekit"]
        with _privacy_sandbox(settings=ini), _patched(health=lambda: dict(down)):
            slim = server._guard(lambda: {"ok": True})["voicekit"]
            assert "privacy_not_masked" not in slim, slim


def test_privacy_mask_roots_and_settings_reload():
    """MaskRoots adds roots outside the profile (a drive folder, a UNC share):
    the root stays, every name under it is masked; a sibling that merely
    starts with the root's name is not. The mode is re-read when the file
    changes; an unknown Mode reads as strict and says so."""
    ini = "[Privacy]\nMode=paths\nMaskRoots=Q:\\Clients; \\\\srv\\share\\clients ;relative\\x\n"
    with _privacy_sandbox(settings=ini) as s:
        cfg = pv.settings(s.root)
        assert cfg["mask_roots"] == ["Q:\\Clients", "\\\\srv\\share\\clients"], cfg
        assert "isn't a full path" in cfg["note"], cfg
        r = _pv({"a": "Q:\\Clients\\Doe LLC\\2025 statement.pdf",
                 "b": "\\\\srv\\share\\clients\\Lee Family\\statement.pdf",
                 "c": "Q:\\Clientsx\\y.pdf", "d": "Q:\\Other\\z.pdf",
                 "e": "q:/clients/Doe LLC/notes.txt"})
        assert re.fullmatch(rf"Q:\\Clients\\<dir#{_T}>\\<file#{_T}>\.pdf", r["a"]), r["a"]
        assert re.fullmatch(rf"\\\\srv\\share\\clients\\<dir#{_T}>\\<file#{_T}>\.pdf", r["b"]), r["b"]
        assert r["c"] == "Q:\\Clientsx\\y.pdf" and r["d"] == "Q:\\Other\\z.pdf", r
        assert re.fullmatch(rf"q:/clients/<dir#{_T}>/<file#{_T}>\.txt", r["e"]), r["e"]
        assert r["a"].split("\\")[2] == r["e"].split("/")[2], "same folder, same token"
        ini_p = s.root / "logs" / "settings.ini"
        ini_p.write_text("[privacy]\nmode = OFF\n", encoding="utf-16")   # AHK IniWrite's encoding
        os.utime(ini_p, ns=(time.time_ns(), time.time_ns() + 10_000_000))
        assert pv.mode(s.root) == "paths", "a weaker save is held for a moment first"
        assert _settings_saved(s.root)["mode"] == "off"
        assert _pv(str(s.inv)) == "%USERPROFILE%\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf", \
            "off: phase-1 normalization only"
        ini_p.write_text("[Privacy]\nMode=none\n", encoding="utf-8")
        os.utime(ini_p, ns=(time.time_ns(), time.time_ns() + 20_000_000))
        # An unknown word: the user meant to set something, so the strictest.
        assert pv.mode(s.root) == "strict" and "using strict" in pv.settings(s.root)["note"]


def test_settings_ini_is_read_like_iniread():
    """logs\\settings.ini is shared by all of VoiceKit, and a strict parse of
    the whole file made ONE junk line anywhere (or a key above the first
    section) fall back to every default: Mode=strict became paths (masking
    failed open) and MaxWaitSeconds was dropped, while AutoHotkey's IniRead
    kept reading the file. Both readers now share privacy.read_ini: junk
    lines skipped, the FIRST value of a duplicate key wins (as with IniRead),
    UTF-16 (IniWrite) / UTF-8 / ANSI; 'couldn't be read' only for a real
    read failure."""
    def write(p, text, enc="utf-8"):
        p.write_text(text, encoding=enc)
        os.utime(p, ns=(time.time_ns(), time.time_ns() + 10_000_000 * (1 + write.n)))
        write.n += 1
        vk._MCP_SETTINGS_CACHE.clear()
    write.n = 0
    with _privacy_sandbox() as s:
        ini = s.root / "logs" / "settings.ini"
        write(ini, "stray=1\n[Studio]\nTheme=dark\nthis is junk\n[Privacy]\nMode=strict\n"
                   "[MCP]\nMaxWaitSeconds=30\n[Recorder]\nbare word\n")
        cfg = pv.settings(s.root)
        assert cfg["mode"] == "strict" and cfg["note"] == "", cfg
        assert vk.max_wait_s() == 30
        write(ini, "[Privacy]\nMode=off\nMode=strict\n[privacy]\nmode=paths\n")
        assert pv.mode(s.root) == "strict", "a duplicate never weakens the mode: the strictest"
        write(ini, "[Privacy]\nMode strict\nMode=strict\n")
        cfg = pv.settings(s.root)
        assert cfg["mode"] == "strict" and "line 2" in cfg["note"], cfg
        # What AutoHotkey's IniWrite makes: UTF-16LE with a BOM.
        ini.write_bytes(b"\xff\xfe" + "[Studio]\r\nx=1\r\n[Privacy]\r\nMode=strict\r\n"
                        "[MCP]\r\nMaxWaitSeconds=45\r\n".encode("utf-16-le"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 900_000_000))
        vk._MCP_SETTINGS_CACHE.clear()
        assert pv.mode(s.root) == "strict" and vk.max_wait_s() == 45
        write(ini, "[Privacy]\nMode=strict\n", enc="cp1252")
        assert pv.mode(s.root) == "strict"
    vk._MCP_SETTINGS_CACHE.clear()
    # The Win32 call's view: '[B' (no ']') names section B; a section written
    # a second time is skipped whole. `every` keeps each value written.
    every: dict = {}
    sections, skipped = pv.parse_ini("top=1\n[A]\nk = v \n; c\n# c\n[B\nz=2\n[a]\nk=w\nj=3\n",
                                     every=every)
    assert sections == {"a": {"k": "v"}, "b": {"z": "2"}} and [n for _s, n in skipped] == [1], \
        (sections, skipped)
    assert every == {"a": {"k": ["v", "w"], "j": ["3"]}, "b": {"z": ["2"]}}, every
    assert pv.parse_ini("[P]\nk=1\n", first_line_hidden=True)[0] == {}, \
        "a UTF-8 BOM hides line 1's header from the Win32 call"
    assert [pv.unquote(v) for v in ("'strict'", '" strict "', '"strict', "a\"b\"", '""')] == \
        ["strict", "strict", '"strict', 'a"b"', ""]


def _settings_saved(root) -> dict:
    """privacy.settings once the hold on a weaker save is over: the first
    read after a change that weakens the last clean read keeps the stricter
    setting, and a later call that reads the same bytes again uses them."""
    with _patched_attr(pv, "_SUSPECT_HOLD_S", 0.0), _patched_attr(pv, "_READ_RETRY_S", 0.0):
        pv.settings(root)
        return pv.settings(root)


def _profile_api():
    """kernel32's GetPrivateProfileStringW / WritePrivateProfileStringW —
    what AutoHotkey's IniRead / IniWrite call, so the Connect Claude dialog's
    view of settings.ini can be checked without running AutoHotkey."""
    import ctypes
    k = ctypes.WinDLL("kernel32")

    def read(path, sect, key):
        buf = ctypes.create_unicode_buffer(4096)
        k.GetPrivateProfileStringW(sect, key, "", buf, 4096, str(path))
        return buf.value

    def write(path, sect, key, value):
        assert k.WritePrivateProfileStringW(sect, key, value, str(path))
    return read, write


def test_settings_ini_never_reads_weaker_than_the_user_chose():
    """A duplicate [Privacy] section or key, an unclosed '[Privacy'
    header, quotes, an unknown word and a UTF-8 byte-order mark (which hides
    the first section from IniRead, so the Connect Claude dialog's IniWrite
    appends a second one) each read WEAKER than the dialog shows. Now Mode
    is the strictest of every value written and of IniRead's reading;
    AllowBlanketUnmask needs every value to allow it; MaskRoots is the
    union; a setting written more than once says so in the note."""
    order = {"off": 0, "paths": 1, "strict": 2}
    api_read, api_write = _profile_api()
    bom8, bom16 = b"\xef\xbb\xbf", b"\xff\xfe"
    cases = [
        # (label, bytes, expected mode, a note fragment or "")
        ("plain", b"[Privacy]\r\nMode=strict\r\n", "strict", ""),
        ("off", b"[Privacy]\r\nMode=off\r\n", "off", ""),
        ("dup key", b"[Privacy]\r\nMode=off\r\nMode=strict\r\n", "strict", "more than once"),
        ("dup section", b"[Privacy]\r\nMode=off\r\n[Studio]\r\nA=1\r\n[Privacy]\r\nMode=strict\r\n",
         "strict", "more than once"),
        ("first section has no Mode",
         b"[Privacy]\r\nMaskRoots=Q:\\x\r\n[Privacy]\r\nMode=off\r\n", "paths", ""),
        ("unclosed header", b"[Privacy\r\nMode=strict\r\n", "strict", ""),
        ("single quotes", b"[Privacy]\r\nMode='strict'\r\n", "strict", ""),
        ("double quotes, spaces", b"[Privacy]\r\nMode=\" strict \"\r\n", "strict", ""),
        ("unknown word", b"[Privacy]\r\nMode=tight\r\n", "strict", "using strict"),
        ("inline comment", b"[Privacy]\r\nMode=strict ; tighter\r\n", "strict", "using strict"),
        ("UTF-8 BOM off", bom8 + b"[Privacy]\r\nMode=off\r\n", "paths", "byte-order mark"),
        ("UTF-8 BOM off, then the dialog's strict",
         bom8 + b"[Privacy]\r\nMode=off\r\n[Privacy]\r\nMode=strict\r\n", "strict", "more than once"),
        ("UTF-16LE", bom16 + "[Privacy]\r\nMode=off\r\n".encode("utf-16-le"), "off", ""),
        ("UTF-16LE dup", bom16 + "[Privacy]\r\nMode=off\r\n[Privacy]\r\nMode=paths\r\n"
                                 .encode("utf-16-le"), "paths", "more than once"),
        ("UTF-16LE torn mid-save", bom16 + "[Privacy]\r\nMode=off\r\n".encode("utf-16-le")[:-1],
         "strict", "mid-save"),
    ]
    with _privacy_sandbox() as s:
        ini = s.root / "logs" / "settings.ini"
        for n, (label, raw, want, note) in enumerate(cases):
            ini.write_bytes(raw)
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 10_000_000 * (n + 1)))
            pv._SETTINGS_LAST_GOOD.clear()
            cfg = pv.settings(s.root)
            assert cfg["mode"] == want, (label, cfg)
            assert note in cfg["note"], (label, cfg)
            # Never weaker than what IniRead (the dialog) sees.
            seen = pv.unquote(api_read(ini, "Privacy", "Mode")).lower()
            seen = seen if seen in order else ("paths" if not seen else "strict")
            assert order[cfg["mode"]] >= order[seen], (label, seen, cfg)
        # AllowBlanketUnmask: every value must allow it; MaskRoots: the union.
        ini.write_bytes(b"[Privacy]\r\nAllowBlanketUnmask=1\r\nMaskRoots=Q:\\A\r\n"
                        b"[Privacy]\r\nAllowBlanketUnmask=0\r\nMaskRoots=\"Q:\\B; q:\\a\"\r\n")
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 900_000_000))
        cfg = pv.settings(s.root)
        assert cfg["allow_blanket_unmask"] is False and cfg["mask_roots"] == ["Q:\\A", "Q:\\B"], cfg
        assert "MaskRoots and AllowBlanketUnmask more than once" in cfg["note"], cfg
        ini.write_bytes(b"[Privacy]\r\nAllowBlanketUnmask=\"1\"\r\n")
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 950_000_000))
        assert _settings_saved(s.root)["allow_blanket_unmask"] is True, "a quoted 1 is a 1"
        # What IniWrite does to each encoding (the Win32 call behind it), and
        # every result reads strict here as in IniRead.
        for label, start in (("UTF-16LE", bom16 + "[Privacy]\r\nMode=off\r\n".encode("utf-16-le")),
                             ("ANSI", "[Privacy]\r\nMode=off\r\n".encode("cp1252")),
                             ("UTF-8 BOM", bom8 + b"[Privacy]\r\nMode=off\r\n")):
            ini.write_bytes(start)
            api_write(ini, "Privacy", "Mode", "strict")
            api_write(ini, "MCP", "MaxWaitSeconds", "30")
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 990_000_000))
            vk._MCP_SETTINGS_CACHE.clear()
            raw = ini.read_bytes()
            assert api_read(ini, "Privacy", "Mode") == "strict", label
            assert pv.mode(s.root) == "strict" and vk.max_wait_s() == 30, (label, raw)
            assert "mid-save" not in pv.settings(s.root)["note"], ("IniWrite's file is whole",
                                                                   label, raw)
            if label == "UTF-8 BOM":
                assert raw.count(b"[Privacy]") == 2, "IniWrite can't see the BOM'd section"
            else:
                assert raw.count("[Privacy]".encode("utf-16-le" if label == "UTF-16LE"
                                                    else "cp1252")) == 1, (label, raw)
    vk._MCP_SETTINGS_CACHE.clear()


def test_unreadable_settings_ini_is_never_read_weaker():
    """A read that fails (a sharing violation from a virus scanner or a
    backup leaves the mtime alone) is retried, then read as the last clean
    settings or, with none, as strict, never as the default 'paths', and it
    is never cached as a clean read. A UTF-16 file caught mid-save reads
    stricter, with a note. Neither grants AllowBlanketUnmask."""
    real = Path.read_bytes
    calls = {"n": 0, "fail": 0}

    def flaky(self):
        if self.name == "settings.ini" and calls["fail"]:
            calls["n"] += 1
            calls["fail"] -= 1
            raise PermissionError(32, "The process cannot access the file")
        return real(self)
    with _privacy_sandbox(settings="[Privacy]\nMode=off\nAllowBlanketUnmask=1\n") as s, \
            _patched_attr(Path, "read_bytes", flaky), _patched_attr(pv, "_READ_RETRY_S", 0.0), \
            _patched_attr(pv, "_SUSPECT_HOLD_S", 0.0):
        ini = s.root / "logs" / "settings.ini"
        calls["fail"] = 99
        cfg = pv.settings(s.root)
        assert cfg["mode"] == "strict" and "couldn't be read" in cfg["note"], cfg
        assert calls["n"] == pv._READ_TRIES, "retried before giving up"
        calls["fail"] = 2                      # fails twice, then reads
        assert pv.settings(s.root)["mode"] == "off", "a brief lock is retried through"
        calls["fail"] = 0
        assert pv.settings(s.root)["mode"] == "off", "the failure was not cached"
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 50_000_000))
        calls["fail"], calls["n"] = 99, 0
        cfg = pv.settings(s.root)
        # The last clean read, but never weaker than the default: IniRead of a
        # file it can't open is the default too.
        assert cfg["mode"] == "paths" and "last read" in cfg["note"], cfg
        assert cfg["allow_blanket_unmask"] is False, "a failed read never grants the blanket form"
        calls["fail"] = 0
        cfg = pv.settings(s.root)
        assert cfg["note"] == "" and cfg["allow_blanket_unmask"] is True, \
            "the next clean read is used again"
        # A torn UTF-16 read: stricter of it and the last clean read, not cached.
        ini.write_bytes(b"\xff\xfe" + "[Privacy]\r\nMode=strict\r\n".encode("utf-16-le"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 60_000_000))
        assert pv.mode(s.root) == "strict"
        ini.write_bytes(b"\xff\xfe" + "[Privacy]\r\nMode=off\r\n".encode("utf-16-le")[:-1])
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 70_000_000))
        cfg = pv.settings(s.root)
        assert cfg["mode"] == "strict" and "mid-save" in cfg["note"], cfg
        assert str(ini) not in pv._SETTINGS_CACHE or \
            pv._SETTINGS_CACHE[str(ini)][1]["mode"] == "strict", "a suspect read isn't cached"
    # A file that may be half written (Mode= with no value, a [Privacy]
    # header with nothing after it, a last line with no line end inside
    # [Privacy] or that may be a cut '[Privacy]' header) is suspect: not
    # cached, not kept as last good, never weaker than the last good, strict
    # with no blanket unmask when there is none. An empty file, or a last line
    # with no line end anywhere else (Notepad saves that way), is whole;
    # after a last good read that protected more, it is held as weaker.
    u16 = lambda t: b"\xff\xfe" + t.encode("utf-16-le")
    half = [("Mode= with no value", u16("[Privacy]\r\nMode=\r\n")),
            ("Mode='' quoted empty", b"[Privacy]\r\nMode=''\r\n"),
            ("header only", u16("[Privacy]\r\n")),
            ("cut inside [Privacy]", u16("[Privacy]\r\nMode=off")),
            ("cut [Privacy] header", u16("[AI]\r\nKey=abc\r\n[Pri")),
            ("cut to a lone [", u16("[AI]\r\nKey=abc\r\n[")),
            ("cut header, spaced", b"[AI]\r\nKey=abc\r\n [ PRIV"),
            ("blanket, cut", u16("[Privacy]\r\nAllowBlanketUnmask=1\r\nMode=off")),
            ("blanket, torn UTF-16",
             u16("[Privacy]\r\nAllowBlanketUnmask=1\r\nMode=off\r\n")[:-1])]
    weaker_only = [("empty", b""), ("BOM only", b"\xff\xfe"),
                   ("cut before [Privacy]", u16("[AI]\r\nKey=abc"))]
    with _privacy_sandbox() as s, _patched_attr(pv, "_READ_RETRY_S", 0.0):
        ini = s.root / "logs" / "settings.ini"
        for n, (label, raw) in enumerate(half + weaker_only):
            pv._SETTINGS_LAST_GOOD.clear()
            pv._SETTINGS_CACHE.clear()
            if (label, raw) in half:
                ini.write_bytes(raw)
                os.utime(ini, ns=(time.time_ns(), time.time_ns() + 10_000_000 * (n + 1)))
                cfg = pv.settings(s.root)
                assert cfg["mode"] == "strict" and cfg["allow_blanket_unmask"] is False, \
                    (label, cfg)
                assert "mid-save" in cfg["note"], (label, cfg)
                assert str(ini) not in pv._SETTINGS_CACHE and \
                    str(ini) not in pv._SETTINGS_LAST_GOOD, (label, "a suspect read isn't kept")
            # With a clean strict read before it: still strict, not 'paths'.
            ini.write_bytes(u16("[Privacy]\r\nMode=strict\r\nAllowBlanketUnmask=1\r\n"))
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 10_000_000 * (n + 1) + 1_000_000))
            assert pv.mode(s.root) == "strict"
            ini.write_bytes(raw)
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 10_000_000 * (n + 1) + 2_000_000))
            cfg = pv.settings(s.root)
            assert cfg["mode"] == "strict", (label, "never weaker than the last good")
            assert cfg["allow_blanket_unmask"] is False, (label, "blanket only from a whole read")
            assert "mid-save" in cfg["note"], (label, cfg)
            assert pv._SETTINGS_LAST_GOOD[str(ini)]["mode"] == "strict", label
        # A blanket unmask the last clean read allowed is not granted by a
        # torn read, even one whose text allows it too.
        pv._SETTINGS_LAST_GOOD.clear()
        ini.write_bytes(u16("[Privacy]\r\nAllowBlanketUnmask=1\r\n"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 500_000_000))
        assert pv.settings(s.root)["allow_blanket_unmask"] is True
        ini.write_bytes(u16("[Privacy]\r\nMode=off\r\nAllowBlanketUnmask=1"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 510_000_000))
        assert pv.settings(s.root)["allow_blanket_unmask"] is False
        # Whole files: a fresh install with no [Privacy] section reads as the
        # default and is cached, whether or not its last line has a line end
        # (Notepad's save), in every encoding, and so does an empty file with
        # no clean read before it; so does a cut last line in a section AFTER
        # a whole [Privacy] one, and an empty [Privacy] header with another
        # section after it.
        notepad = "[Studio]\r\nX=1"
        for n, (label, raw, want) in enumerate([
                ("fresh install, no [Privacy]", u16("[AI]\r\nKey=abc\r\n"), "paths"),
                ("no [Privacy], no final line end, UTF-16", u16(notepad), "paths"),
                ("no [Privacy], no final line end, UTF-8 BOM",
                 b"\xef\xbb\xbf" + notepad.encode(), "paths"),
                ("no [Privacy], no final line end, UTF-8", notepad.encode(), "paths"),
                ("no [Privacy], no final line end, ANSI", notepad.encode("cp1252"), "paths"),
                ("cut to another header", u16("[AI]\r\nKey=abc\r\n[Stu"), "paths"),
                ("empty", b"", "paths"), ("BOM only", b"\xff\xfe", "paths"),
                ("cut after a whole [Privacy]", u16("[Privacy]\r\nMode=off\r\n[AI]\r\nKey=ab"), "off"),
                ("empty [Privacy], more after", u16("[Privacy]\r\n[AI]\r\nKey=abc\r\n"), "paths"),
                ("UTF-8, LF", b"[Privacy]\nMode=off\n", "off")]):
            pv._SETTINGS_LAST_GOOD.clear()
            pv._SETTINGS_CACHE.clear()
            ini.write_bytes(raw)
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 600_000_000 + 10_000_000 * n))
            cfg = pv.settings(s.root)
            assert cfg["mode"] == want and "mid-save" not in cfg["note"], (label, cfg)
            assert pv._SETTINGS_CACHE[str(ini)][1] is cfg, (label, "a whole read is cached")


def test_suspect_settings_read_is_held_briefly():
    """A settings.ini that reads as suspect (cut inside [Privacy]) or can't
    be read at all is retried once per file stamp and the result held for
    _SUSPECT_HOLD_S: every tool call reads the settings at least twice, and
    paying the retry sleeps on each would slow every call. A new stamp, or
    the hold running out, reads the file again; a clean read replaces it."""
    real = Path.read_bytes
    calls = {"n": 0, "fail": False}

    def counted(self):
        if self.name == "settings.ini":
            calls["n"] += 1
            if calls["fail"]:
                raise PermissionError(32, "The process cannot access the file")
        return real(self)
    u16 = lambda t: b"\xff\xfe" + t.encode("utf-16-le")
    with _privacy_sandbox() as s, _patched_attr(Path, "read_bytes", counted), \
            _patched_attr(pv, "_READ_RETRY_S", 0.0):
        ini = s.root / "logs" / "settings.ini"
        for n, fail in enumerate((False, True)):
            ini.write_bytes(u16("[Privacy]\r\nMode=strict\r\nAllowBlanketUnmask=1"))
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 100_000_000 * (n + 1)))
            calls["n"], calls["fail"] = 0, fail
            first = pv.settings(s.root)
            assert first["mode"] == "strict" and first["allow_blanket_unmask"] is False, first
            assert calls["n"] == pv._READ_TRIES, (fail, calls)
            for _ in range(5):
                assert pv.settings(s.root) is first, "held against the same stamp"
            assert calls["n"] == pv._READ_TRIES, ("no retry cycle per call", fail, calls)
            with _patched_attr(pv, "_SUSPECT_HOLD_S", 0.0):
                pv.settings(s.root)
            assert calls["n"] == 2 * pv._READ_TRIES, ("read again once the hold ends", calls)
        calls["fail"] = False
        ini.write_bytes(u16("[Privacy]\r\nMode=off\r\n"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 900_000_000))
        cfg = pv.settings(s.root)
        assert cfg["mode"] == "off" and cfg["note"] == "", "a new stamp reads the file again"
        assert str(ini) not in pv._SETTINGS_SUSPECT, "a clean read drops the held one"
    # The time the hold saves, with the real retry sleep.
    with _privacy_sandbox() as s:
        ini = s.root / "logs" / "settings.ini"
        ini.write_bytes(u16("[Privacy]\r\nMode=of"))
        pv.settings(s.root)
        t0 = time.perf_counter()
        for _ in range(20):
            pv.settings(s.root)
        per_call = (time.perf_counter() - t0) / 20
    assert per_call < 0.01, f"a held suspect read costs {per_call * 1000:.1f} ms per call"


def test_settings_cut_at_a_line_end_never_reads_weaker_than_the_last_read():
    """A rewrite empties settings.ini and writes it again, so a read can
    catch it cut exactly at a line end, where it looks whole: the setting
    below the cut (Mode, MaskRoots) is simply gone. A read weaker than the
    last clean read is retried and held at the stricter setting, with no
    blanket unmask; the same bytes read again after the hold are the user's
    real save and are used, cached and kept. A lone final CR (a CRLF cut
    between its two characters) is a cut too, so the blanket unmask needs
    the whole last line. Every even cut of each file, after a clean read of
    the whole file: never weaker than that read, than the strictest value
    written, or than GetPrivateProfileStringW's reading of the same bytes."""
    order = pv._STRICTNESS
    api_read, _api_write = _profile_api()
    u16 = lambda t: b"\xff\xfe" + t.encode("utf-16-le")

    def mode_of(v):
        v = pv.unquote(v).lower()
        return v if v in pv.MODES else ("paths" if not v else "strict")
    files = [u16("[Privacy]\r\nAllowBlanketUnmask=0\r\nMode=strict\r\n"),
             u16("[Studio]\r\nX=1\r\n[Privacy]\r\nMaskRoots=D:\\\r\nMode=strict\r\n"),
             u16("[Privacy]\r\nMode=strict\r\nMaskRoots=D:\\;E:\\\r\n[AI]\r\nModel=x\r\n"),
             u16("[Studio]\r\nX=1\r\n[Privacy]\r\nMode=strict\r\nAllowBlanketUnmask=1\r\n"),
             u16("[Privacy]\r\nMode=off\r\nAllowBlanketUnmask=1\r\n")]
    with _privacy_sandbox() as s, _patched_attr(pv, "_READ_RETRY_S", 0.0):
        ini = s.root / "logs" / "settings.ini"
        n = 0
        for src in files:
            for cut in range(2, len(src) + 1, 2):
                n += 1
                pv._SETTINGS_CACHE.clear()
                pv._SETTINGS_LAST_GOOD.clear()
                pv._SETTINGS_SUSPECT.clear()
                ini.write_bytes(src)
                os.utime(ini, ns=(time.time_ns(), time.time_ns() + 1_000_000 * n))
                last = pv.settings(s.root)
                raw = src[:cut]
                ini.write_bytes(raw)
                os.utime(ini, ns=(time.time_ns(), time.time_ns() + 1_000_000 * n + 500_000))
                cfg = pv.settings(s.root)
                label = (raw[2:].decode("utf-16-le", "replace"), cfg)
                assert not pv._weaker(cfg, last), ("weaker than the last clean read", label)
                # Missing reads as "" here, which is the default, paths.
                assert order[cfg["mode"]] >= order[mode_of(api_read(ini, "Privacy", "Mode"))], \
                    ("weaker than GetPrivateProfileStringW", label)
                text, hidden, _suspect = pv._ini_text(raw)
                every: dict = {}
                pv.parse_ini(text, first_line_hidden=hidden, every=every)
                for v in (every.get("privacy") or {}).get("mode", []):
                    assert order[cfg["mode"]] >= order[mode_of(v)], ("weaker than a value", label)
                if cut < len(src):
                    assert cfg["allow_blanket_unmask"] is False, ("blanket from a cut", label)
                if pv._weaker(pv._privacy_from(text, hidden), last) and \
                        not pv._half_written(text, hidden):
                    assert "mid-save" in cfg["note"] and pv._SETTINGS_LAST_GOOD[str(ini)] is last \
                        and pv._SETTINGS_CACHE[str(ini)][1] is last, ("held, not kept", label)
                    again = _settings_saved(s.root)
                    assert pv._SETTINGS_CACHE[str(ini)][1] is again, ("the same bytes again", label)
                    assert pv._SETTINGS_LAST_GOOD[str(ini)] is again, label
                    assert again["mode"] == pv._privacy_from(text, hidden)["mode"], label
        # A lone final CR: cut, so no blanket unmask, with or without a read before.
        whole = u16("[Privacy]\r\nMode=strict\r\nAllowBlanketUnmask=1\r\n")
        for prime in (None, whole):
            pv._SETTINGS_CACHE.clear()
            pv._SETTINGS_LAST_GOOD.clear()
            pv._SETTINGS_SUSPECT.clear()
            if prime:
                ini.write_bytes(prime)
                os.utime(ini, ns=(time.time_ns(), time.time_ns() + 900_000_000))
                assert pv.settings(s.root)["allow_blanket_unmask"] is True
            ini.write_bytes(whole[:-2])
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 910_000_000))
            cfg = pv.settings(s.root)
            assert cfg["mode"] == "strict" and cfg["allow_blanket_unmask"] is False, (prime, cfg)
            assert "mid-save" in cfg["note"], cfg
        # The same weaker bytes written again inside the hold (a new stamp)
        # are a new read and stay held: a rewrite loop passes through the
        # same cut on every rewrite.
        pv._SETTINGS_CACHE.clear()
        pv._SETTINGS_LAST_GOOD.clear()
        pv._SETTINGS_SUSPECT.clear()
        ini.write_bytes(files[2])
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 930_000_000))
        last = pv.settings(s.root)
        assert last["mask_roots"] == ["D:", "E:"], last
        for k in (1, 2, 3):
            ini.write_bytes(u16("[Privacy]\r\nMode=strict\r\n"))
            os.utime(ini, ns=(time.time_ns(), time.time_ns() + 930_000_000 + 1_000_000 * k))
            cfg = pv.settings(s.root)
            assert cfg["mask_roots"] == ["D:", "E:"] and "mid-save" in cfg["note"], (k, cfg)
            assert pv._SETTINGS_LAST_GOOD[str(ini)] is last, k
        # A read that would grant the blanket unmask is read once more: a
        # file that changed in between (cut at a line end the first time)
        # does not grant it and is not cached.
        pv._SETTINGS_CACHE.clear()
        pv._SETTINGS_LAST_GOOD.clear()
        pv._SETTINGS_SUSPECT.clear()
        full = u16("[Privacy]\r\nAllowBlanketUnmask=1\r\nAllowBlanketUnmask=0\r\n")
        ini.write_bytes(full)
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 950_000_000))
        reads = iter([full[:len(u16("[Privacy]\r\nAllowBlanketUnmask=1\r\n"))]])
        real_read = Path.read_bytes
        with _patched_attr(Path, "read_bytes", lambda self: next(reads, None) or real_read(self)):
            cfg = pv.settings(s.root)
        assert cfg["allow_blanket_unmask"] is False and "twice" in cfg["note"], cfg
        assert str(ini) not in pv._SETTINGS_CACHE, "a read that changed underneath isn't cached"
        # A fresh install reads paths and is cached.
        pv._SETTINGS_CACHE.clear()
        pv._SETTINGS_LAST_GOOD.clear()
        pv._SETTINGS_SUSPECT.clear()
        ini.write_bytes(u16("[Studio]\r\nX=1\r\n[AI]\r\nModel=abc"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 920_000_000))
        cfg = pv.settings(s.root)
        assert cfg["mode"] == "paths" and pv._SETTINGS_CACHE[str(ini)][1] is cfg, cfg
    # A weaker read costs one retry cycle per hold period, and a stricter one
    # nothing: the real retry sleep, counted reads.
    real = Path.read_bytes
    calls = {"n": 0}

    def counted(self):
        if self.name == "settings.ini":
            calls["n"] += 1
        return real(self)
    with _privacy_sandbox() as s, _patched_attr(Path, "read_bytes", counted):
        ini = s.root / "logs" / "settings.ini"
        ini.write_bytes(u16("[Privacy]\r\nMode=strict\r\n"))
        assert pv.mode(s.root) == "strict"
        ini.write_bytes(u16("[Privacy]\r\n[AI]\r\nModel=x\r\n"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 100_000_000))
        calls["n"] = 0
        first = pv.settings(s.root)
        assert first["mode"] == "strict" and calls["n"] == pv._READ_TRIES, (first, calls)
        for _ in range(20):
            assert pv.settings(s.root) is first, "held for the hold period"
        assert calls["n"] == pv._READ_TRIES, ("one retry cycle per hold period", calls)
        with _patched_attr(pv, "_SUSPECT_HOLD_S", 0.0):
            cfg = pv.settings(s.root)
        assert cfg["mode"] == "paths" and calls["n"] == pv._READ_TRIES + 1, \
            ("the same bytes after the hold: read once and used", cfg, calls)
        ini.write_bytes(u16("[Privacy]\r\nMode=strict\r\n"))
        os.utime(ini, ns=(time.time_ns(), time.time_ns() + 200_000_000))
        calls["n"] = 0
        assert pv.mode(s.root) == "strict" and calls["n"] == 1, ("a stricter save: one read", calls)


@contextlib.contextmanager
def _patched_attr(obj, name, value):
    """Temporarily replace one attribute of any object (restored on exit)."""
    orig = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, orig)


def test_privacy_off_mode_writes_nothing():
    with _privacy_sandbox(settings="[Privacy]\nMode=off\n") as s:
        r = _pv({"f": str(s.inv), "t": "SSN 123-45-6789"})
        assert r == {"f": "%USERPROFILE%\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf",
                     "t": "SSN 123-45-6789"}, r
        assert not (s.root / "logs" / pv.KEY_FILE).exists()


def test_privacy_strict_masks_ssn_and_ein_one_way():
    """strict = paths + SSN/EIN. Conservative on purpose: bare nine digits
    only right after an ID label; dates, phone numbers, amounts and longer
    digit runs are left alone. ID tokens are never stored, revealed or
    expanded."""
    with _privacy_sandbox(settings="[Privacy]\nMode=strict\n") as s:
        txt = ("SSN 123-45-6789, EIN 12-3456789, SSN: 987654321, TIN 123 45 6780, "
               "Social Security Number 222-33-4444. Not these: 2025-10-15, 555-123-4567, "
               "12-3456, $1,234.56, invoice 123456789, 123-45-67890, 12-34567890, "
               "2025-12-31T10:00, ZIP 12345-6789")
        r = _pv({"t": txt, "f": str(s.inv)})
        t = r["t"]
        for gone in ("123-45-6789,", "EIN 12-3456789", "987654321", "123 45 6780", "222-33-4444"):
            assert gone not in t, (gone, t)
        assert t.count("<ssn#") == 4 and t.count("<ein#") == 1, t
        for kept in ("2025-10-15", "555-123-4567", "12-3456,", "$1,234.56", "invoice 123456789",
                     "123-45-67890", "12-34567890", "2025-12-31T10:00", "12345-6789"):
            assert kept in t, (kept, t)
        assert re.fullmatch(rf"%USERPROFILE%\\Documents\\<dir#{_T}>\\<dir#{_T}>\\<file#{_T}>\.pdf",
                            r["f"]), "strict includes paths mode"
        assert _pv("123-45-6789") == _pv("id 123-45-6789").split(" ")[1], "stable per number"
        ssn = re.search(r"<ssn#[0-9a-f]+>", t).group(0)
        _raises(lambda: vk.reveal(ssn), "one-way")
        _raises(lambda: vk.expand_user_paths(f"x {ssn}"), "one-way")
        assert "6789" not in (s.root / "logs" / pv.MAP_FILE).read_text(encoding="utf-8")
        # A labelled ID is masked even with the label in another case.
        assert "<ssn#" in _pv("ssn#123456789")


def test_privacy_tokens_round_trip_through_tool_inputs():
    """What a masked response showed, handed back as input, acts on the REAL
    file: run_automation args (raw script and workflow), run_workflow_batch
    rows (a read_workflow_sheet row as shown), create_launch_macro opens and
    a workflow run step. An unknown token is an error, never a guess; a
    token in saved code or a non-path step field is refused."""
    libs = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))
    with _privacy_sandbox(libs=libs) as s, \
            _patched(make_shortcut=lambda *a, **k: None, make_loop_shortcut=lambda *a, **k: ""):
        shown = _pv(str(s.inv))
        assert "<file#" in shown
        launched: list = []

        def fake(cmd, launched_as, file, wait, cwd=None, tokens=(), **_run):
            launched.append(cmd)
            return {"launched": launched_as, "file": file, "finished": False, "note": ""}
        (s.root / "macros" / "ArgsZz.ahk").write_text("; raw\n", encoding="utf-8")
        (s.root / "workflows" / "SelZz.steps.txt").write_text(
            "; probe\ntext|{{selected_file}}||\n", encoding="utf-8")
        (s.root / "macros" / "SelZz.ahk").write_text("; stub\n", encoding="utf-8")
        with _patched(_launch_and_report=fake):
            vk.run_automation("Args Zz", args=[shown, "plain", "%TEMP%\\x"])
            assert launched[-1][2:] == [str(s.inv), "plain", str(s.temp) + "\\x"], launched[-1]
            vk.run_automation("Sel Zz", args=[shown])
            assert Path(launched[-1][2]).resolve() == s.inv.resolve(), launched[-1]
            server = _server_or_none()
            if server:
                g = server._guard(vk.run_automation, "Args Zz", 0, [shown])
                assert g["args"] == [shown], "the reply masks the args it echoes"
                full = server._guard(vk.list_automations)["voicekit"]
                assert full["privacy"] == "paths", full
        # Batch rows — exactly what read_workflow_sheet shows for a row.
        _batch_workflow(s.root)
        (s.root / "workflows" / "SendAmountZz.inputs.csv").write_text(
            f"Amount,Label\n5,{s.inv}\n", encoding="utf-8-sig")
        sheet_rows = _pv(vk.read_workflow_sheet("Send Amount Zz"))["sheet"]["rows"]
        assert sheet_rows == [{"Amount": "5", "Label": shown}], sheet_rows
        with _fake_batch_launch() as bl:
            vk.run_workflow_batch("Send Amount Zz", sheet_rows)
        sent = Path(bl[-1][3]).read_text(encoding="utf-8-sig")
        assert str(s.inv) in sent and "<file#" not in sent, sent
        # opens + a workflow's run step (both land in saved files, expanded).
        vk.create_launch_macro("Open Invoice Zz", opens=shown)
        body = (s.root / "macros" / "OpenInvoiceZz.ahk").read_text(encoding="utf-8-sig")
        assert str(s.inv) in body and "<file#" not in body
        vk.create_workflow("Open Invoice Flow Zz", [("run", shown, "", ""),
                                               ("capture", "Out", f'type "{shown}"', "")])
        steps = vk.read_workflow("Open Invoice Flow Zz")["steps"]
        assert steps[0]["a"] == str(s.inv) and steps[1]["b"] == f'type "{s.inv}"', steps
        # Unknown / forged tokens: an error, never a guess.
        _raises(lambda: vk.run_automation("Args Zz", args=["%USERPROFILE%\\<file#ffff>.pdf"]),
                "Unknown privacy token <file#ffff>")
        tok = re.search(rf"<file#{_T}>", shown).group(0)
        tmap = s.root / "logs" / pv.MAP_FILE
        data = json.loads(tmap.read_text(encoding="utf-8"))
        data["tokens"][tok[6:-1]]["t"] = "Someone Else"          # a tampered map entry
        tmap.write_text(json.dumps(data), encoding="utf-8")
        _raises(lambda: vk.expand_user_paths(shown), "Unknown privacy token")
        pv._MAPS.clear()
        # Tokens never get baked into saved code, text or other step fields.
        _raises(lambda: vk.create_launch_macro("Bad Zz", ahk_body=f'Run("{shown}")'),
                "privacy token", "ahk_body")
        _raises(lambda: vk.create_workflow("Bad Flow Zz", [("text", shown, "", "")]),
                "privacy token")
        _raises(lambda: vk.create_snippet("/bz", shown), "privacy token")
        assert not (s.root / "macros" / "BadZz.ahk").exists()


def test_privacy_snippet_code_tokens_unmask_and_reveal_are_audited():
    """run_ahk_snippet: a masked path inside a quoted string is expanded
    (escaped — names may hold ' ; or a backtick) and the code really opens the
    file; a token outside a string is refused. The output comes back masked,
    or unmasked with unmask=True — only once [Privacy] AllowBlanketUnmask=1
    allows it — audited, like every reveal, by token and tool, never by the
    name."""
    libs = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))
    with _privacy_sandbox(libs=libs) as s:
        odd = s.prof / "Documents" / "O'Brien; Pat`s"
        odd.mkdir()
        (odd / "notes.txt").write_text("x", encoding="utf-8")
        shown = _pv(str(s.inv))
        shown_odd = _pv(str(odd / "notes.txt"))
        assert "Brien" not in shown_odd
        code = (f'Out(FileExist("{shown}") ? "found" : "missing")\n'
                f"Out(FileExist('{shown_odd}') ? \"found2\" : \"missing2\")  ; {shown}\n"
                f'Out("{shown}")\n'
                f'SplitPath("{shown}", &nm)\nOut(nm)')
        got = vk.run_ahk_snippet(code, timeout_s=30)
        lines = got["output"].splitlines()
        assert lines[:2] == ["found", "found2"], got
        assert lines[2] == str(s.inv) and lines[3] == s.inv.name, got
        _raises(lambda: vk.run_ahk_snippet(f"x := 1\nOut({shown})", timeout_s=5),
                "outside a string literal")
        server = _server_or_none()
        audit = s.root / "logs" / pv.AUDIT_FILE
        if server:
            g = server._guard(vk.run_ahk_snippet, code, 30)
            assert "Smith" not in json.dumps(g), g["output"]
            gl = g["output"].splitlines()
            assert gl[2] == shown and gl[3] == shown.split("\\")[-1], gl
            assert not audit.exists(), "a masked call audits nothing"
            # A blanket unmask is refused unless the user allowed it.
            from fastmcp.exceptions import ToolError
            _raises(lambda: server._guard(vk.run_ahk_snippet, code, 30, _unmask=True),
                    "AllowBlanketUnmask=1", exc=ToolError)
            assert not audit.exists(), "a refused unmask audits nothing"
            (s.root / "logs" / "settings.ini").write_text(
                "[Privacy]\nAllowBlanketUnmask=1\n", encoding="utf-8")
            u = server._guard(vk.run_ahk_snippet, code, 30, _unmask=True)
            assert "%USERPROFILE%\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf" in u["output"]
            a = audit.read_text(encoding="utf-8")
            assert "run_ahk_snippet | unmask=True" in a and "Smith" not in a, a
            (s.root / "logs" / "settings.ini").unlink()
        # reveal: one token, or a whole masked path.
        ftok = re.search(rf"<file#{_T}>", shown).group(0)
        assert vk.reveal(ftok)["text"] == "2025 Invoice Smith"
        r = vk.reveal(shown)
        assert r["text"] == "%USERPROFILE%\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf", r
        assert len(r["tokens"]) == 3
        a = audit.read_text(encoding="utf-8")
        assert f"| reveal | {ftok}" in a and "Smith" not in a and "2025 Invoice" not in a, a
        _raises(lambda: vk.reveal("%USERPROFILE%\\<dir#abcdef12>"), "Unknown privacy token")
        _raises(lambda: vk.reveal("plain text"), "No privacy token")
        if server:
            g = server._guard(vk.reveal, shown)
            assert g["text"] == r["text"], "reveal's answer is not masked again"


def test_privacy_scoped_unmask_shows_only_the_listed_tokens():
    """Feedback #5: unmask=True on one call also sent a client workbook's
    sheet names. Now unmask is a LIST: the answer is masked as usual and only
    the exact tokens listed are shown in clear — a masked path counts as all
    of its tokens; a token sharing hex digits, or the same hex under the
    other kind, stays masked; a listed token not in the answer comes back in
    unmask_unused; an unknown or one-way token refuses the call before
    anything runs; the audit line carries tokens, never names; and if the
    unmask itself fails, nothing unmasked leaves (fail closed)."""
    import sys
    server = _server_or_none()
    with _privacy_sandbox() as s:
        other = s.prof / "Documents" / "Clients" / "Doe Jane" / "Doe Jane Taxes.xlsx"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"x")
        shown = _pv(str(s.inv))
        shown_other = _pv(str(other))
        dtok, ftok = re.findall(rf"<(?:dir|file)#{_T}>", shown)[1:]
        otok = re.search(rf"<file#{_T}>", shown_other).group(0)
        # privacy-level: the spec, then protect.
        assert pv.unmask_spec(False, s.root) is None and pv.unmask_spec([], s.root) is None
        assert pv.unmask_spec(ftok, s.root) == (ftok,)
        assert pv.unmask_spec([shown], s.root) == tuple(re.findall(rf"<(?:dir|file)#{_T}>", shown))
        rep: dict = {}
        hexpart = ftok[6:-1]
        lookalikes = f"<file#{hexpart}0> <dir#{hexpart}> <file#{hexpart[:-1]}>"
        r = _pv({"out": f"{s.inv}\n{other}\n2025 Invoice Smith.pdf\n{lookalikes}",
                 "n": 3}, unmask=(ftok,), report=rep)
        lines = r["out"].split("\n")
        assert lines[0] == shown.replace(ftok, "2025 Invoice Smith"), lines[0]
        assert lines[1] == shown_other and "Doe" not in r["out"], "another token stays masked"
        assert lines[2] == "2025 Invoice Smith.pdf", "a bare echo of the asked-for name"
        assert lines[3] == lookalikes, "only the EXACT token string is replaced"
        assert rep == {"unmasked": [ftok], "unused": []}, rep
        # Validation: unknown, one-way, not-a-token and blanket refusals.
        _raises(lambda: pv.unmask_spec(["<file#ffffff>", ftok, "<dir#eeeeee>"], s.root),
                "<file#ffffff>, <dir#eeeeee>", "not a token this PC issued",
                exc=pv.PrivacyError)
        _raises(lambda: pv.unmask_spec(["<ssn#abcdef>"], s.root), "<ssn#abcdef>", "one-way",
                exc=pv.PrivacyError)
        _raises(lambda: pv.unmask_spec(["2025 Invoice Smith"], s.root), "privacy token",
                exc=pv.PrivacyError)
        _raises(lambda: pv.unmask_spec(True, s.root), "AllowBlanketUnmask=1",
                exc=pv.PrivacyError)
        _raises(lambda: _pv({"x": str(s.inv)}, unmask=True), "AllowBlanketUnmask=1",
                exc=pv.PrivacyError)
        if server is None:
            return
        from fastmcp.exceptions import ToolError
        audit = s.root / "logs" / pv.AUDIT_FILE
        printer = ["-c", "import sys; print('\\n'.join(sys.argv[1:]))"]
        # Through the server: a whole masked path as the unmask entry.
        g = server.run_process(sys.executable, printer + [shown, shown_other], unmask=[shown])
        out = g["stdout"].splitlines()
        assert out[0] == "%USERPROFILE%\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf", g
        ctok = re.search(rf"<dir#{_T}>", shown).group(0)          # 'Clients', shared
        assert out[1] == shown_other.replace(ctok, "Clients"),             "the other client's own folder and file stay masked; the shared folder was asked for"
        assert "Doe" not in json.dumps(g) and "unmask_unused" not in g, g
        assert sorted(g["unmasked"]) == sorted(set(re.findall(rf"<(?:dir|file)#{_T}>", shown)))
        a = audit.read_text(encoding="utf-8")
        assert "| run_process | unmask " in a and ftok in a and dtok in a, a
        assert "Smith" not in a and "Invoice" not in a and "Clients" not in a, a
        # A listed token that isn't in the answer: harmless, reported.
        g = server.run_process(sys.executable, printer + [shown], unmask=[ftok, otok])
        assert g["unmasked"] == [ftok] and g["unmask_unused"] == [otok], g
        assert "Doe" not in json.dumps(g)
        assert f"not in the output: {otok}" in audit.read_text(encoding="utf-8")
        # Refused BEFORE anything runs: an unknown or a one-way token.
        marker = s.temp / "ran.txt"
        touch = ["-c", f"open(r'{marker}', 'w').write('x')"]
        for bad, needle in (("<file#ffffff>", "not a token this PC issued"),
                            ("<ein#abcdef>", "one-way")):
            e = _raises(lambda: server.run_process(sys.executable, touch, unmask=[ftok, bad]),
                        bad, needle, exc=ToolError)
            assert "Smith" not in e
            assert not marker.exists(), f"{bad}: the program ran despite the refusal"
        # read_job takes the same unmask, through the same path.
        with _jobs_sandbox():
            vk.JOBS_ROOT = s.temp / "VoiceKit" / "jobs"         # where a real job lives
            j = server.run_process(sys.executable, printer + [shown], background=True)
            assert re.fullmatch(r"j\d{8}-\d{6}-[0-9a-f]{4}", j["job_id"]), \
                f"a job id must survive masking, or read_job can't use it: {j['job_id']}"
            assert j["folder"] == f"%TEMP%\\VoiceKit\\jobs\\{j['job_id']}", j["folder"]
            inside = _pv(str(vk.JOBS_ROOT / j["job_id"] / "Smith John.xlsx"))
            assert re.fullmatch(rf"%TEMP%\\VoiceKit\\jobs\\{j['job_id']}\\<file#{_T}>\.xlsx",
                                inside), f"what a job writes in its folder stays masked: {inside}"
            rj = _poll(lambda: (lambda r: r if r.get("state") != "running" else None)(
                server.read_job(j["job_id"], unmask=[ftok])), 20)
        assert rj, "the job never finished"
        blob = json.dumps(rj)
        assert "2025 Invoice Smith" in blob and "Smith John" not in blob, rj
        assert rj["unmasked"] == [ftok], rj
        # Fail closed: the map changes between the check and the answer (the
        # stored name no longer HMACs to the token) -> the answer is withheld.
        tmap = s.root / "logs" / pv.MAP_FILE

        def tamper_then_answer():
            data = json.loads(tmap.read_text(encoding="utf-8"))
            data["tokens"][hexpart]["t"] = "Someone Else"
            tmap.write_text(json.dumps(data), encoding="utf-8")
            return {"out": str(s.inv)}
        tamper_then_answer.__name__ = "run_process"
        e = _raises(lambda: server._guard(tamper_then_answer, _unmask=[ftok]), "withheld",
                    exc=ToolError)
        assert "Smith" not in e and "Someone" not in e, e
        assert audit.read_text(encoding="utf-8").count("| run_process |") == 2, \
            "a withheld answer is not audited as unmasked"


def test_check_path_tells_unknown_tokens_from_missing_files():
    """Feedback #6: a masked path handed back said "doesn't exist", and the
    agent couldn't tell a token that didn't expand from a file that was
    really gone. check_path answers exists / kind / size / items without
    revealing a name: unknown_tokens names a token this PC never issued;
    an expanded-but-missing path gives deepest_existing and missing_part,
    both masked — even a missing name that merely starts like an existing
    sibling. The 'not there' errors of the path-taking tools say the same."""
    server = _server_or_none()
    with _privacy_sandbox() as s:
        shown = _pv(str(s.inv))
        shown_dir = _pv(str(s.client))
        gone = s.client / "2024 Invoice Smith.pdf"
        gone.write_bytes(b"old")
        shown_gone = _pv(str(gone))
        gone.unlink()
        # Writer level (real paths; the server masks them).
        r = vk.check_path(f'"{shown}"')
        assert r["exists"] is True and r["kind"] == "file" and r["size"] == s.inv.stat().st_size, r
        assert r["tokens_resolved"] is True and r["unknown_tokens"] == [] and r["modified"], r
        r = vk.check_path(shown_dir)
        assert r["kind"] == "dir" and r["items"] == 1, r
        r = vk.check_path(shown_gone)
        assert r["exists"] is False and r["kind"] == "missing" and r["tokens_resolved"], r
        assert r["deepest_existing"] == str(s.client) and r["missing_part"] == gone.name, r
        assert "spelled right" in r["note"], r
        # missing_part is re-derived from the masked missing_path by
        # protect(segment_fields=) -- even for a name the bare-name pass skips.
        nd = s.client.parent / "40017788"
        nd.mkdir()
        masked = _pv(str(nd / "y"))
        nd.rmdir()
        g = _pv(vk.check_path(masked), path_fields=vk.PATH_FIELDS["check_path"],
                segment_fields=vk.SEGMENT_FIELDS["check_path"])
        assert g["missing_part"] == g["missing_path"].split("\\")[-1] != "40017788", g
        assert "40017788" not in json.dumps(g), g
        r = vk.check_path("%USERPROFILE%\\Documents\\<dir#ffffff>\\x.pdf")
        assert r["kind"] == "unresolved" and r["exists"] is None, r
        assert r["unknown_tokens"] == ["<dir#ffffff>"] and r["tokens_resolved"] is False, r
        assert r["deepest_existing"] == str(s.prof / "Documents"), r
        assert "NOT the same as the file being gone" in r["note"], r
        _raises(lambda: vk.check_path("Documents\\x.pdf"), "full path", exc=vk.VoiceKitError)
        _raises(lambda: vk.check_path("  "), "Pass the path", exc=vk.VoiceKitError)
        # The path-taking tools' "not there" errors say the tokens expanded.
        e = _raises(lambda: vk._workflow_file_args([shown_gone]), "tokens all expanded",
                    "check_path", exc=vk.VoiceKitError)
        _raises(lambda: vk._run_cwd(shown_gone), "tokens all expanded", exc=vk.VoiceKitError)
        _raises(lambda: vk._workflow_file_args(["%USERPROFILE%\\<file#ffffff>.pdf"]),
                "Unknown privacy token <file#ffffff>", "check_path")
        if server is None:
            return
        from fastmcp.exceptions import ToolError
        e = _raises(lambda: server._guard(vk._workflow_file_args, [shown_gone]),
                    "tokens all expanded", exc=ToolError)
        assert "Smith" not in e, e
        g = server.check_path(shown)
        assert g["exists"] is True and g["path"] == shown, g
        g = server.check_path(shown_gone)
        assert g["deepest_existing"] == shown_dir and g["missing_path"] == shown_gone, g
        assert g["missing_part"] == shown_gone.split("\\")[-1], g
        assert "Smith" not in json.dumps(g) and "2024" not in json.dumps(g), g
        # A missing name that starts like an existing sibling ('Smith John'
        # exists; 'Smith John and jane' doesn't) is masked whole.
        g = server.check_path(str(s.client.parent / "Smith John and jane" / "a.pdf"))
        blob = json.dumps(g)
        assert "jane" not in blob and "Smith" not in blob and " and" not in blob, g
        assert re.fullmatch(rf"<dir#{_T}>", g["missing_part"]), g
        # A digit-only or short missing name (an account number, initials):
        # missing_part is the last segment of the MASKED missing_path -- the
        # bare-name pass it used to rely on skips such names, so it showed
        # them in clear (review finding).
        for nm in ("40017788", "JD"):
            nd = s.client.parent / nm
            nd.mkdir()
            (nd / "x.pdf").write_bytes(b"x")
            masked = _pv(str(nd / "x.pdf"))
            shutil.rmtree(nd)
            g = server.check_path(masked)
            assert g["kind"] == "missing" and g["missing_path"] == masked.rsplit("\\", 1)[0], g
            assert g["missing_part"] == g["missing_path"].split("\\")[-1], g
            assert re.fullmatch(rf"<dir#{_T}>", g["missing_part"]) and nm not in json.dumps(g), g
        g = server.check_path("%USERPROFILE%\\Documents\\Clients\\<dir#ffffff>\\x.pdf")
        assert g["unknown_tokens"] == ["<dir#ffffff>"] and g["kind"] == "unresolved", g
        assert re.fullmatch(rf"%USERPROFILE%\\Documents\\<dir#{_T}>", g["deepest_existing"]), g
        assert "Clients" not in json.dumps(g), g
        assert not (s.root / "logs" / pv.AUDIT_FILE).exists(), "check_path reveals nothing"


def test_privacy_exempt_fields_and_logs_through_the_server():
    """Authored source round-trips byte-for-byte even when it holds a client
    path; everything around it is masked — including read_log('errors'),
    whose AHK error lines carry full file paths."""
    server = _server_or_none()
    if server is None:
        return
    with _privacy_sandbox() as s:
        src = f'; hand-written\nRun("{s.inv}")\n'
        (s.root / "macros" / "RawZz.ahk").write_text(src, encoding="utf-8")
        (s.root / "workflows" / "RawFlowZz.steps.txt").write_text(
            f"; p\ntext|{s.inv}||\n", encoding="utf-8")
        r = server._guard(vk.read_macro_source, "Raw Zz")
        assert r["source"] == vk.read_macro_source("Raw Zz")["source"] and str(s.inv) in r["source"]
        # A part read's code and hits are the file's own text, sent back as
        # old_string — a masked path there would be refused as saved code.
        h = server._guard(vk.read_macro_source, "Raw Zz", part="find:Run(")
        assert str(s.inv) in h["hits"][0]["code"], h
        c = server._guard(vk.read_macro_source, "Raw Zz", part="2-2")
        assert c["code"] == f'Run("{s.inv}")', c
        g = server._guard(vk.edit_macro, "Raw Zz", c["code"], c["code"] + " ; x")
        assert set(g) - {"voicekit"} == {"source_sha256"}, g    # health: only when wrong
        server._guard(vk.update_macro, "Raw Zz", restore="previous")
        assert vk.read_macro_source("Raw Zz")["source"] == src
        w = server._guard(vk.read_workflow, "Raw Flow Zz")
        assert w["steps"][0]["a"] == str(s.inv), "read_workflow steps are exempt"
        (s.root / "logs" / "errors.log").write_text(
            f"2026-09-30 10:00:00 | SplitPages.ahk | Error: Couldn't open {s.inv} "
            f"[{s.client}\\split.ahk line 12]\n", encoding="utf-8")
        e = server._guard(vk.read_log, "errors", 10, None)
        blob = json.dumps(e)
        assert "Smith" not in blob and "<file#" in blob, blob
        # A ToolError's text goes through the same pipeline.
        _batch_workflow(s.root)
        missing = s.client / "missing.csv"
        ex = _raises(lambda: server._guard(vk.run_workflow_batch, "Send Amount Zz", None, 0,
                                           source=str(missing)), "No file at")
        assert "Smith" not in ex and "<dir#" in ex, ex
        full = server._guard(vk.list_automations)
        assert "voicekit" in full and full["voicekit"]["privacy"] == "paths", full.get("voicekit")


def test_privacy_adversarial_leaks_stay_closed():
    """The review's leak hunt, pinned: a missing name beside a sibling that
    merely starts the same ('Smith' vs 'Smith Jane.pdf'), a quoted path, a
    file:/// URL, %APPDATA% and '~' spellings, a Path object, redirected
    shell folders, a readable tree that would contain the profile, a name
    that came IN as a token and goes out bare, an exception outside the
    writer's own error types, a non-dict result, trimmed tokens never
    reissued, a damaged map never overwritten, and the bare-name pass staying
    fast with thousands of names."""
    import sys
    libs = tuple(p.name for p in (REAL_ROOT / "lib").glob("*.ahk"))
    with _privacy_sandbox(libs=libs) as s:
        (s.client / "Smith").write_text("x", encoding="utf-8")
        leaky = ("Jane", "Smith", "Clients", "Jr", "Invoice", "Brown")

        def clean(v):
            blob = json.dumps(v, default=str)
            for w in leaky:
                assert w not in blob, (w, blob)
            return v
        clean(_pv({"f": f"{s.client / 'Smith Jane.pdf'} was not found",
                   "d": f"{s.client / 'Smith Jane'} Moved",
                   "q": f'Folder "{s.client.parent / "Smith John Jr"}" is missing',
                   "e": str(s.client.parent / "Smith John Jr"),
                   "u": "file:///" + str(s.inv).replace("\\", "/").replace(" ", "%20"),
                   "a": "%APPDATA%\\Clients\\Smith John\\x.pdf",
                   "t": "~\\Documents\\Clients\\Smith John",
                   "p": s.inv}))
        # Existing names followed by prose still end where the name ends.
        r = _pv(f"{s.client / 'Smith'} is here")
        assert r.endswith(" is here") and "Smith" not in r, r
        # A Documents folder redirected to a share / another drive is masked
        # like a MaskRoot (the root itself stays readable).
        pv.KNOWN_FOLDERS_OVERRIDE = ["\\\\filer\\home$\\testuser\\Documents", "R:\\Docs"]
        try:
            r = clean(_pv({"a": "\\\\filer\\home$\\testuser\\Documents\\Clients\\Smith John\\x.pdf",
                           "b": "R:\\Docs\\Brown LLC\\statement.pdf"}))
            assert r["a"].startswith("\\\\filer\\home$\\testuser\\Documents\\<dir#"), r
            assert r["b"].startswith("R:\\Docs\\<dir#"), r
        finally:
            pv.KNOWN_FOLDERS_OVERRIDE = None
        # A "readable" tree that contains the profile must not unmask it.
        old_ahk = os.environ.get("VOICEKIT_AHK")
        os.environ["VOICEKIT_AHK"] = str(s.prof / "AutoHotkey64.exe")
        try:
            clean(_pv(str(s.inv)))
        finally:
            if old_ahk is None:
                os.environ.pop("VOICEKIT_AHK", None)
            else:
                os.environ["VOICEKIT_AHK"] = old_ahk
        shown = _pv(str(s.inv))
        ftok = re.search(rf"<file#{_T}>", shown).group(0)
        assert len(ftok) - len("<file#>") >= 6, "6+ hex: collisions stay rare at the map cap"
        # A name that came IN as a token is masked where it goes out bare.
        pv.start_call()
        vk.expand_user_paths(f"{ftok}.pdf")
        assert _pv("cannot open 2025 Invoice Smith.pdf", known=pv.take_expanded()) == \
            f"cannot open {ftok}.pdf"
        server = _server_or_none()
        if server:
            from fastmcp.exceptions import ToolError

            def boom():
                raise KeyError(str(s.inv))
            clean(_raises(lambda: server._guard(boom), "Internal error", exc=ToolError))
            clean(server._guard(lambda: [str(s.inv)]))
            clean(server._guard(lambda: str(s.inv)))
            got = server._guard(vk.run_ahk_snippet, f'Out("{ftok}.pdf")', 30)
            assert got["output"].strip() == f"{ftok}.pdf", got["output"]
        # Trimmed ids are retired, never handed to a new name.
        tmap = s.root / "logs" / pv.MAP_FILE
        old_cap = pv.MAP_CAP
        pv.MAP_CAP = 5
        try:
            for i in range(8):
                _pv(str(s.prof / "Documents" / f"Brown {i:02d}"))
            data = json.loads(tmap.read_text(encoding="utf-8"))
            assert data["retired"] and not set(data["retired"]) & set(data["tokens"]), data
            gone = data["retired"][0]
            _raises(lambda: vk.expand_user_paths(f"<dir#{gone}>"), "Unknown privacy token")
        finally:
            pv.MAP_CAP = old_cap
        # A damaged map fails closed and is never overwritten with a fresh one.
        tmap.write_text("{damaged", encoding="utf-8")
        pv._MAPS.clear()
        _raises(lambda: _pv(str(s.prof / "Documents" / "Brown New")), "can't be read",
                exc=pv.PrivacyError)
        assert tmap.read_text(encoding="utf-8") == "{damaged"
        tmap.unlink()
        pv._MAPS.clear()
        # Thousands of distinct masked names in one big log stay cheap.
        big = "\n".join(f"2026-09-30 | x | {s.client}\\Client {i:04d}.pdf missing (Client {i:04d})"
                        for i in range(5000))
        t0 = time.perf_counter()
        out = _pv({"lines": big})["lines"]
        took = time.perf_counter() - t0
        assert "Client 0" not in out, out[:300]
        assert took < 10, f"masking 5000 paths took {took:.1f} s"
        print(f"      (5000-path log masked in {took * 1000:.0f} ms)")
    sys.stdout.flush()


def test_batch_header_errors_never_quote_a_data_row():
    """WP9 7b: when the row read as the header is really the first client's
    row, the mapping error names column letters only — never its cells."""
    with _sandbox() as d, _fake_batch_launch():
        _batch_workflow(d)
        src = d / "amounts.csv"
        src.write_text("Smith John,1234.50\nDoe LLC,6\n", encoding="utf-8")
        e = _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src),
                                                   dry_run=True),
                     "No column for the label 'Amount'", "doesn't look like a header row",
                     "header=False", "A-B")
        assert "Smith" not in e and "1234" not in e and "Doe" not in e, e
        # A real header (titles over numbers) is still listed, to help map it.
        src.write_text("Client,Amt\nSmith John,5\n", encoding="utf-8")
        _refused(lambda: vk.run_workflow_batch("Send Amount Zz", source=str(src),
                                               dry_run=True),
                 "Headers in this range: Client (A), Amt (B)")
        # ...and a data-row "header" mapped by letter isn't echoed as a header.
        src.write_text("Smith John,1234.50\nDoe LLC,6\n", encoding="utf-8")
        r = vk.run_workflow_batch("Send Amount Zz", source=str(src), dry_run=True,
                                  columns={"Amount": "col:B", "Label": "col:A"})
        assert r["columns"] == {"Amount": {"column": "B"}, "Label": {"column": "A"}}, r["columns"]
    assert vk._value_like("1,234.50") and vk._value_like("2025-10-15") and \
        vk._value_like("123-45-6789") and not vk._value_like("Amount") and \
        not vk._value_like("Box 1")


# ---------------------------------------------------------------------------
# Passwords (secret inputs) on the Claude Desktop side: the rule mirrored from
# lib\Workflow.ahk WfIsSecretInput, and every tool that could show, take or
# write one. The made-up password is a long unusual word, easy to search for.
# ---------------------------------------------------------------------------
_PW = "Zanzibarquokka77"
_PIN = "Quillfeather"

# Label -> what the engine answers (measured through the real engine; the
# test below re-measures it every run). AutoHotkey's PCRE folds A-Z only and
# its \b is ASCII: the long s, Kelvin sign, dotless/dotted I and full-width
# letters never match, and a non-ASCII letter next to "pin" is no word
# character, so "épin" is the word PIN there.
_SECRET_CORPUS = [
    ("Password", True), ("password", True), ("PASSWORD", True), ("PassWord", True),
    ("Password 2", True), ("Portal PASSWORD", True), ("My password hint", True),
    ("Pass", False), ("Pass word", False), ("Pass-word", False), ("Passwort", False),
    ("Passcode", True), ("State passcode", True), ("Passphrase", True), ("PASSCODE", True),
    ("PIN", True), ("pin", True), ("Self-Select PIN", True), ("ERO PIN", True),
    ("PIN 2", True), ("PIN2", False), ("PIN_code", False), ("PIN-code", True), ("(PIN)", True),
    ("Pinned", False), ("Spin", False), ("Shipping", False), ("Opinion", False),
    ("Passport number", False), ("épin", True), ("pinñ", True), ("àpin", True),
    ("PIN code", True), ("pin​", True), ("", False), ("   ", False),
    ("ＰＡＳＳＷＯＲＤ", False), ("ＰＩＮ", False),
    ("paſſword", False), ("PASſWORD", False), ("paſſcode", False),
    ("Kelvin PIN", True), ("PINK", True), ("PAKSWORD", False),
    ("pın", False), ("PİN", False), ("İpin", True), ("pinı", True),
    ("pa​ssword", False), ("pass\tword", False), ("{{Password}}", True),
    ("9pin", False), ("pin9", False), ("_pin", False), ("pinK", False),
    ("pin\U0001F511", True), ("\U0001D40FIN", False),
]


def test_secret_input_rule_matches_the_engine():
    """is_secret_input answers exactly what the engine's WfIsSecretInput
    answers, for every label of one corpus run through the real engine — and
    the answers themselves are pinned, so a change to the rule shows on both
    sides."""
    labels = [l for l, _ in _SECRET_CORPUS]
    got = _wf_probe("for r in recs\n    cfEmit(WfIsSecretInput(r[1]) ? '1' : '0')\n",
                    [[l] for l in labels])
    ahk = [g[0] == "1" for g in got]
    py = [vk.is_secret_input(l) for l in labels]
    diff = [(ascii(l), a, p) for l, a, p in zip(labels, ahk, py) if a != p]
    assert not diff and len(ahk) == len(labels), diff
    wrong = [ascii(l) for (l, want), a in zip(_SECRET_CORPUS, ahk) if a != want]
    assert not wrong, f"the engine's answers changed: {wrong}"


def _pw_workflow(d: Path, base: str = "SignInZz", suggestion: str = "") -> str:
    """Client (ask), Portal password (ask, maybe with a stored suggestion, as
    an older version could leave it), PIN (a {{Name}} input in a fill) and a
    collect step."""
    (d / "workflows" / f"{base}.steps.txt").write_text(
        "; probe\nask|Client||\n"
        f"ask|Portal password|{suggestion}|\ntext|{{{{Client}}}}||\n"
        "fill|w|Box|{{PIN}}\ncollect|Result||\n", encoding="utf-8")
    return base


def _files_holding(root: Path, *words) -> list:
    """Every file under root holding any of words, as UTF-8 or UTF-16."""
    hits = []
    for p in root.rglob("*"):
        if p.is_file():
            b = p.read_bytes()
            if any(w.encode("utf-8") in b or w.encode("utf-16-le") in b for w in words):
                hits.append(str(p.relative_to(root)))
    return hits


def test_read_workflow_lists_secret_inputs_and_hides_a_stored_suggestion():
    """read_workflow's secret_inputs: the inputs that are passwords, in input
    order, always present. A password's suggestion an older steps file still
    holds reads (hidden), with one note; an empty one stays empty, and an
    ordinary suggestion is shown as it is."""
    with _sandbox() as d:
        _pw_workflow(d, suggestion=_PW)
        r = vk.read_workflow("Sign In Zz")
        assert r["inputs"] == ["Client", "Portal password", "PIN"], r
        assert r["secret_inputs"] == ["Portal password", "PIN"], r
        assert r["steps"][1]["b"] == "(hidden)", r["steps"]
        assert _PW not in json.dumps(r), r
        assert "(hidden)" in r["note"] and "empty" in r["note"], r
        _pw_workflow(d)
        r = vk.read_workflow("Sign In Zz")
        assert r["steps"][1]["b"] == "" and "note" not in r, r
        (d / "workflows" / "PlainZz.steps.txt").write_text("ask|Client|Smith|\n", encoding="utf-8")
        r = vk.read_workflow("Plain Zz")
        assert r["secret_inputs"] == [] and r["steps"][0]["b"] == "Smith" and "note" not in r, r
        # A hand-edited type in another case is still an ask to the engine
        # (WfAskLabels folds A-Z), and a suggestion of a single space is a
        # suggestion all the same.
        (d / "workflows" / "CaseZz.steps.txt").write_text(
            f"ASK|Password|{_PW}|\nAsk|PIN|4455|\nask|Portal password| |\n", encoding="utf-8")
        r = vk.read_workflow("Case Zz")
        assert [s["b"] for s in r["steps"]] == ["(hidden)"] * 3, r["steps"]
        assert r["inputs"] == r["secret_inputs"] == ["Password", "PIN", "Portal password"], r
        assert _PW not in json.dumps(r) and "4455" not in json.dumps(r), r


def test_create_workflow_refuses_a_password_suggestion():
    """create_workflow refuses an ask step whose label is a password and whose
    suggestion isn't empty — by step number, saying why and what to do,
    never repeating the suggestion; steps sent back as read_workflow showed
    them ("(hidden)") get the same answer. Nothing is written. An empty
    suggestion, an ordinary label's suggestion, a set step named Password
    and a text step are all fine. Through the server too."""
    with _sandbox(libs=_TEST_WF_LIBS) as d:
        for sug in (_PW, "(hidden)", " "):
            e = _refused(lambda: vk.create_workflow("Pw Zz", [("text", "x", "", ""),
                                                              ("ask", "Portal password", sug, "")]),
                         "Step 2:", "password", "never saved", "Leave the suggestion empty")
            assert _PW not in e
        e = _refused(lambda: vk.create_workflow("Pw Zz", [("ask", "ERO PIN", "1234", "")]),
                     "Step 1:", "'ERO PIN'")
        assert "1234" not in e
        assert not (d / "workflows" / "PwZz.steps.txt").exists()
        vk.create_workflow("Pw Zz", [("ask", "Portal password", "", ""), ("ask", "Client", "Smith", ""),
                                     ("set", "Password", "{{Portal password}}", ""),
                                     ("text", "Password: {{Password}}", "", "")])
        r = vk.read_workflow("Pw Zz")
        assert r["steps"][1]["b"] == "Smith" and r["secret_inputs"] == ["Portal password"], r
        try:
            import server
        except ImportError:
            return
        fn = server.create_workflow.fn if hasattr(server.create_workflow, "fn") else server.create_workflow
        try:
            fn("Pw Zz", [server.WorkflowStep(type="ask", label="Password", suggestion=_PW)])
            raise AssertionError("the server let a password suggestion through")
        except Exception as e:      # noqa: BLE001 — a ToolError
            assert "never saved" in str(e) and _PW not in str(e), str(e)


def test_read_workflow_sheet_hides_password_columns():
    """In both files read_workflow_sheet reads, a column whose HEADER is a
    password keeps its place, every filled cell reads (hidden) and an empty
    one stays empty; hidden_columns lists them and one note says why. The
    header alone decides (the workflow's steps don't matter)."""
    with _sandbox() as d:
        (d / "workflows" / "SheetZz.steps.txt").write_text("ask|Client||\n", encoding="utf-8")
        (d / "workflows" / "SheetZz.inputs.csv").write_text(
            f"Client,Portal password,PIN,Result\nSmith,{_PW},{_PIN},ok\nJames,,,\n", encoding="utf-8")
        (d / "workflows" / "SheetZz.results.csv").write_text(
            f"Client,State Passcode,Result\nSmith,{_PW},ok\n", encoding="utf-8")
        r = vk.read_workflow_sheet("Sheet Zz")
        assert _PW not in json.dumps(r) and _PIN not in json.dumps(r), r
        s = r["sheet"]
        assert s["columns"] == ["Client", "Portal password", "PIN", "Result"], s
        assert s["rows"] == [{"Client": "Smith", "Portal password": "(hidden)", "PIN": "(hidden)",
                              "Result": "ok"},
                             {"Client": "James", "Portal password": "", "PIN": ""}], s
        assert s["rows_total"] == 2 and "rows_note" not in s, s
        assert s["hidden_columns"] == ["Portal password", "PIN"], s
        assert r["results"]["rows"][0]["State Passcode"] == "(hidden)", r["results"]
        assert r["results"]["hidden_columns"] == ["State Passcode"], r["results"]
        assert "never shown" in r["note"], r
        (d / "workflows" / "SheetZz.results.csv").unlink()
        (d / "workflows" / "SheetZz.inputs.csv").write_text("Client,Result\nSmith,ok\n", encoding="utf-8")
        r = vk.read_workflow_sheet("Sheet Zz")
        assert r["sheet"]["hidden_columns"] == [] and "note" not in r, r
        assert "results" not in r, "a file that isn't there is left out"


def test_read_workflow_sheet_is_bounded_and_says_when_it_is_not_final():
    """read_workflow_sheet returns the most recent `rows` rows of each file
    (rows_total counts them all, rows_note says how to see more), leaves an
    empty cell out except in an input's column — so a row still passes back
    to run_workflow_batch(rows=) — and, while a loop runs, says plainly that
    the data is not final yet."""
    with _sandbox() as d:
        (d / "workflows" / "BigZz.steps.txt").write_text("ask|Client||\ncollect|Result||\n",
                                                         encoding="utf-8")
        (d / "workflows" / "BigZz.inputs.csv").write_text(
            "Client,Result\n" + "".join(f"Smith {i},{'ok' if i % 2 else ''}\n" for i in range(120))
            + ",\n", encoding="utf-8")
        r = vk.read_workflow_sheet("Big Zz")
        s = r["sheet"]
        assert s["rows_total"] == 120 and len(s["rows"]) == 50, s["rows_total"]
        assert s["rows"][0] == {"Client": "Smith 70"} and s["rows"][-1] == \
            {"Client": "Smith 119", "Result": "ok"}, (s["rows"][0], s["rows"][-1])
        assert "rows=120" in s["rows_note"], s
        assert len(vk.read_workflow_sheet("Big Zz", rows=5)["sheet"]["rows"]) == 5
        assert len(vk.read_workflow_sheet("Big Zz", rows=500)["sheet"]["rows"]) == 120
        assert "loop_running" in r and r["loop_running"] is False and "not final" not in \
            r.get("note", ""), r.get("note")
        with _patched(_loop_running=lambda: True):
            r = vk.read_workflow_sheet("Big Zz", rows=1)
        assert r["loop_running"] is True and "not final" in r["note"], r


def test_collected_password_values_stay_hidden_and_the_notes_say_so():
    """A COLLECTED value whose name matches the rule ('IP PIN') is hidden by
    read_workflow_sheet like a password input's column, and every note says
    only what is true for it: the sheet's note doesn't claim the loop asks
    for an empty one, and a batch reply doesn't tell the caller to read it
    back (only the other collected values)."""
    with _sandbox() as d, _fake_batch_launch():
        (d / "workflows" / "CollectZz.steps.txt").write_text(
            "ask|Client||\ncollect|IP PIN||\ncollect|Result||\n", encoding="utf-8")
        (d / "workflows" / "CollectZz.inputs.csv").write_text(
            "Client,IP PIN,Result\nSmith,445566,ok\nJames,,\n", encoding="utf-8")
        r = vk.read_workflow_sheet("Collect Zz")
        assert "445566" not in json.dumps(r), r
        assert r["sheet"]["rows"][0]["IP PIN"] == "(hidden)" and r["sheet"]["rows"][1]["IP PIN"] == ""
        assert "stays in the sheet for the user" in r["note"], r["note"]
        assert "asks the user" not in r["note"], r["note"]
        r = vk.run_workflow_batch("Collect Zz", [{"Client": "Smith"}])
        n = r["results_note"]
        assert "read the 'Result' values back" in n and "'IP PIN' is kept in the sheet" in n, n
        assert "never shown to you" in n, n
        # A password input and a collected PIN together: both sentences.
        (d / "workflows" / "CollectZz.steps.txt").write_text(
            "ask|Client||\nask|Portal password||\ncollect|IP PIN||\n", encoding="utf-8")
        (d / "workflows" / "CollectZz.inputs.csv").write_text(
            "Client,Portal password,IP PIN\nSmith,,445566\n", encoding="utf-8")
        r = vk.read_workflow_sheet("Collect Zz")
        assert "asks the user" in r["note"] and "stays in the sheet" in r["note"], r["note"]
        r = vk.run_workflow_batch("Collect Zz", [{"Client": "Smith"}])
        assert "read_workflow_sheet" not in r["results_note"], r["results_note"]


def test_batch_rows_never_take_a_password():
    """rows=: a password is not required; a row that gives one a value is
    refused — the whole call, by label and row number, never repeating the
    value, before anything is written or launched; the batch file has no
    password column; "every input is blank" is judged on the other inputs;
    the launch reply names what the loop asks for on screen and says the
    batch waits for it. A workflow whose only input is a password is
    refused like one with no inputs."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        _pw_workflow(d)
        for row in ({"Client": "Smith", "Portal password": _PW},
                    {"Client": "Smith", "pin": _PW},                 # any case
                    {"Client": "Smith", "Bank password": _PW}):      # not even an input
            e = _refused(lambda: vk.run_workflow_batch("Sign In Zz", [{"Client": "James"}, row]),
                         "Row 2", "password", "never passed through a batch", "on their screen")
            assert _PW not in e
        assert not launched and not list((d / "logs").glob("mcp-batch*.csv"))
        _refused(lambda: vk.run_workflow_batch("Sign In Zz", [{"Client": "", "PIN": ""}]),
                 "Row 1 has no values", "(Client)")
        r = vk.run_workflow_batch("Sign In Zz", [{"Client": "Smith"}, {"client": "James", "PIN": ""}])
        assert Path(launched[-1][3]).read_bytes() == b'\xef\xbb\xbfClient\r\nSmith\r\nJames\r\n'
        assert r["asks_on_screen"] == ["Portal password", "PIN"], r
        assert "waits" in r["asks_note"] and "'Portal password' and 'PIN'" in r["asks_note"], r
        (d / "workflows" / "OnlyPwZz.steps.txt").write_text("ask|Password||\ntext|{{Password}}||\n",
                                                            encoding="utf-8")
        _refused(lambda: vk.run_workflow_batch("Only Pw Zz", [{"Password": ""}]),
                 "only input is a password", "run_automation('loop Only Pw Zz')")
        (d / "workflows" / "NoPwZz.steps.txt").write_text("ask|Client||\n", encoding="utf-8")
        r = vk.run_workflow_batch("No Pw Zz", [{"Client": "Smith"}])
        assert "asks_on_screen" not in r and "asks_note" not in r, r


def test_batch_source_never_reads_a_password_column():
    """source= another file: a password input is never mapped (no header
    match, so the batch file and the dry-run preview never have it);
    `columns` naming a password as the input or as the header it reads,
    `require` naming one and `skip_if_filled` naming a password header (by
    name, or by letter under a real header row) are refused with the reason;
    an Excel error in the unread password column refuses nothing."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        _pw_workflow(d)
        src = d / "clients.csv"
        src.write_text(f"Client,Portal password,PIN,Done\nSmith,{_PW},{_PIN},\nJames,#N/A,#REF!,\n",
                       encoding="utf-8")
        r = vk.run_workflow_batch("Sign In Zz", source=str(src), dry_run=True)
        assert r["preview"] == [{"source_row": 2, "Client": "Smith"},
                                {"source_row": 3, "Client": "James"}], r["preview"]
        assert list(r["columns"]) == ["Client"], r["columns"]
        assert r["asks_on_screen"] == ["Portal password", "PIN"] and "waits" in r["note"], r
        for kw in ({"columns": {"Portal password": "col:B"}}, {"columns": {"pin": "PIN"}},
                   {"columns": {"Client": "Portal password"}}, {"require": ["PIN"]},
                   {"skip_if_filled": ["Portal password"]}, {"skip_if_filled": ["col:B"]},
                   {"columns": {"Client": "col:C"}}, {"columns": {"Client": 2}}):
            e = _refused(lambda: vk.run_workflow_batch("Sign In Zz", source=str(src), dry_run=True,
                                                       **kw),
                         "password", "never reads a password", "Nothing was run")
            assert _PW not in e and _PIN not in e, (kw, e)
        # A source whose first row is a client's, not titles: it still reads
        # as a header row (a date below), and a cell there that matches the
        # rule is a password -- no reply quotes it, the header list included.
        nohdr = d / "nohdr.csv"
        nohdr.write_text("Smith,Password1!,Pending\nJames,Quokka,2026-02-07\n", encoding="utf-8")
        for kw, want in (({}, "(a password column) (B)"),
                         ({"columns": {"Client": "Name"}}, "(a password column) (B)"),
                         ({"columns": {"Client": "col:B"}}, "never reads a password"),
                         ({"columns": {"Client": "col:A"}, "skip_if_filled": ["col:B"]},
                          "never reads a password")):
            e = _refused(lambda: vk.run_workflow_batch("Sign In Zz", source=str(nohdr),
                                                       dry_run=True, **kw), want)
            assert "Password1!" not in e, (kw, e)
        # A first row that reads as data (an amount in it) is never judged as
        # headers: a cell there that happens to match the rule refuses
        # nothing, and a column picked by letter is read as asked.
        datarow = d / "datarow.csv"
        datarow.write_text("Smith,Pin 4455,12.50\nJames,Zebra,13.00\n", encoding="utf-8")
        r = vk.run_workflow_batch("Sign In Zz", source=str(datarow), dry_run=True,
                                  columns={"Client": "col:B"})
        assert r["preview"] == [{"source_row": 2, "Client": "Zebra"}], r["preview"]
        r = vk.run_workflow_batch("Sign In Zz", source=str(src))
        assert _batch_records(Path(launched[-1][3])) == [["Client", "VoiceKit source row"],
                                                         ["Smith", "2"], ["James", "3"]]
        assert r["asks_on_screen"] == ["Portal password", "PIN"] and "waits" in r["asks_note"], r
        assert _PW not in json.dumps(r) and _PIN not in json.dumps(r), r


def test_batch_own_sheet_with_a_password_column():
    """source= the workflow's own sheet: the password column is not
    required; when it is there the loop reads it itself, so the reply and
    the dry-run preview show only (hidden) / "" for its cells, an Excel
    error there refuses nothing, and the reply claims the loop asks only
    when some row leaves it empty (or the column is missing)."""
    with _sandbox() as d, _fake_batch_launch() as launched:
        base = _pw_workflow(d)
        sheet = d / "workflows" / f"{base}.inputs.csv"
        sheet.write_text("Client,Result\nSmith,\n", encoding="utf-8")
        r = vk.run_workflow_batch("Sign In Zz", source=str(sheet), dry_run=True)
        assert r["preview"] == [{"source_row": 2, "Client": "Smith"}], r
        assert r["asks_on_screen"] == ["Portal password", "PIN"], r
        sheet.write_text(f"Client,Portal password,PIN\nSmith,{_PW},#N/A\nJames,,{_PIN}\n",
                         encoding="utf-8")
        r = vk.run_workflow_batch("Sign In Zz", source=str(sheet), dry_run=True)
        assert r["preview"] == [{"source_row": 2, "Client": "Smith", "Portal password": "(hidden)",
                                 "PIN": "(hidden)"},
                                {"source_row": 3, "Client": "James", "Portal password": "",
                                 "PIN": "(hidden)"}], r["preview"]
        assert r["asks_on_screen"] == ["Portal password"], r
        r = vk.run_workflow_batch("Sign In Zz", source=str(sheet))
        assert launched[-1][3] == os.path.abspath(sheet) and r["asks_on_screen"] == ["Portal password"]
        assert _PW not in json.dumps(r) and _PIN not in json.dumps(r), r
        sheet.write_text(f"Client,Portal password,PIN\nSmith,{_PW},{_PIN}\n", encoding="utf-8")
        r = vk.run_workflow_batch("Sign In Zz", source=str(sheet))
        assert "asks_on_screen" not in r and "asks_note" not in r, r
        # A cell holding only a space is filled, as the engine reads it
        # (WfLoopCsvRows keeps the raw cell, WfLoopFillSecrets asks only for
        # an empty one): nothing is claimed to be asked, the preview hides it.
        sheet.write_text(f"Client,Portal password,PIN\nSmith, ,{_PIN}\n", encoding="utf-8")
        r = vk.run_workflow_batch("Sign In Zz", source=str(sheet), dry_run=True)
        assert "asks_on_screen" not in r, r
        assert r["preview"][0]["Portal password"] == "(hidden)", r["preview"]


def test_batches_leave_no_password_in_any_file_or_reply():
    """Every batch path, through the server's privacy chokepoint (replies
    and error texts) and directly: no reply, error, batch file, created.log,
    privacy map or other file VoiceKit writes holds the password (searched
    in UTF-8 and UTF-16) — only the fixtures the test wrote itself do."""
    try:
        import server
    except ImportError:
        server = None
    with _sandbox() as d, _fake_batch_launch():
        base = _pw_workflow(d)
        src = d / "fixture-clients.csv"
        src.write_text(f"Client,Portal password,PIN\nSmith,{_PW},{_PIN}\n", encoding="utf-8")
        sheet = d / "workflows" / f"{base}.inputs.csv"
        sheet.write_text(f"Client,Portal password,PIN\nSmith,{_PW},{_PIN}\n", encoding="utf-8")
        calls = [lambda: vk.run_workflow_batch("Sign In Zz", [{"Client": "Smith", "PIN": _PIN}]),
                 lambda: vk.run_workflow_batch("Sign In Zz", [{"Client": "Smith"}]),
                 lambda: vk.run_workflow_batch("Sign In Zz", source=str(src)),
                 lambda: vk.run_workflow_batch("Sign In Zz", source=str(src), dry_run=True),
                 lambda: vk.run_workflow_batch("Sign In Zz", source=str(src), columns={"PIN": "PIN"}),
                 lambda: vk.run_workflow_batch("Sign In Zz", source=str(sheet), dry_run=True),
                 lambda: vk.run_workflow_batch("Sign In Zz", source=str(sheet)),
                 lambda: vk.read_workflow_sheet("Sign In Zz")]
        for c in calls:
            try:
                out = json.dumps(c())
            except vk.VoiceKitError as e:
                out = str(e)
            assert _PW not in out and _PIN not in out, out
        if server is not None:
            for args, kw in ((("Sign In Zz", [{"Client": "Smith", "Portal password": _PW}], 0), {}),
                             (("Sign In Zz", None, 0), {"source": str(src), "dry_run": True}),
                             (("Sign In Zz", None, 0), {"source": str(sheet), "dry_run": True})):
                try:
                    out = json.dumps(server._guard(vk.run_workflow_batch, *args, **kw))
                except Exception as e:      # noqa: BLE001 — a ToolError
                    out = str(e)
                assert _PW not in out and _PIN not in out, out
            out = json.dumps(server._guard(vk.read_workflow_sheet, "Sign In Zz"))
            assert _PW not in out and _PIN not in out, out
        left = [p for p in _files_holding(d, _PW, _PIN)
                if p not in (src.name, str(sheet.relative_to(d)))]
        assert not left, left


def test_run_report_says_a_hand_over_is_not_a_no():
    """A plain run with several files selected hands them to the loop and
    records itself as cancelled with the engine's fixed reason: the report
    says that 'cancelled' means handed over, not that the user said no. Any
    other cancel reads as before."""
    with _sandbox():
        rec = {"outcome": "cancelled", "reason": vk._HANDED_OVER_REASON, "started": "1"}
        with _patched(read_run_record=lambda base: rec):
            run = vk._run_report("X")
        assert run["what_happened"].startswith("Handed over to the loop") and \
            "not that the user said no" in run["what_happened"], run
        assert vk._HANDED_OVER_REASON in vk._run_note(run), vk._run_note(run)
        rec = {"outcome": "cancelled", "reason": "Cancelled at the loop input chooser.", "started": "1"}
        with _patched(read_run_record=lambda base: rec):
            assert vk._run_report("X")["what_happened"] == "Cancelled before any step ran."
    # The reply says it once: no run.ok (the reply's top-level ok is the one)
    # and no log path; the launch's own note ("Finished cleanly." from a
    # stub that always exits 0) is dropped.
    rec = {"outcome": "failed", "failed_step": "2", "step": "Click Save", "steps_total": "2",
           "reason": "Command exited with code 3.", "started": "1"}
    with _sandbox(), _patched(read_run_record=lambda base: rec):
        r = vk._attach_outcome({"finished": True, "exit_code": 0, "note": "Finished cleanly."},
                               "X", "")
    assert r["ok"] is False and "note" not in r and "ok" not in r["run"], r
    assert json.dumps(r).count("Command exited with code 3.") == 1, r
    assert r["run"]["what_happened"] == vk._RUN_OUTCOMES["failed"], r
    # Not finished yet: the pointer is a tool, not a file path.
    with _sandbox(), _patched(read_run_record=lambda base: {}):
        r = vk._attach_outcome({"finished": False, "note": "Running."}, "SendAmountZz", "")
    assert "read_workflow_sheet('Send Amount Zz')" in r["note"] and ".ini" not in r["note"], r
    # The trace is bounded: the first failure, the last steps, and a line
    # saying how many were left out and which read_log call has them.
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "workflow-runs.log"
        lines = ["2026-11-27 09:00:00  LongZz  ---- run started: 60 steps",
                 "2026-11-27 09:00:01  LongZz  FAILED at step 1/60: Window not found."]
        lines += [f"2026-11-27 09:00:{i:02d}  LongZz  step {i}/60  Wait 1 s" for i in range(2, 60)]
        lines += ["2026-11-27 09:01:00  OtherZz  step 1/1  Wait 1 s"]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with _patched(_runs_log=lambda: log):
            tr = vk._run_trace("LongZz")
    assert len(tr) == vk.TRACE_LINES and tr[0] == "09:00:01  FAILED at step 1/60: Window not found."
    assert tr[1] == ("... 40 line(s) left out; read_log('runs', filter='LongZz') has all of "
                     "them"), tr[1]
    assert tr[-1] == "09:00:59  step 59/60  Wait 1 s" and not any("OtherZz" in l for l in tr), tr
    # The reason is the engine's own text, word for word.
    src = (REAL_ROOT / "lib" / "Workflow.ahk").read_text(encoding="utf-8")
    m = re.search(r'WfRunRecordSimple\(wfRunName, "cancelled", "(Several files[^"]*)"\s*\n\s*\. "([^"]*)"\)',
                  src)
    assert m and m.group(1) + m.group(2) == vk._HANDED_OVER_REASON, m and m.groups()


def test_quiet_runs_never_log_a_password():
    """run_automation(test=True) and dry_run=True of a hand-written macro
    that runs a workflow with a password input (answered by the engine's
    test seam, never typed): while the run holds the password the macro
    shows popups and — under the dry run, where nothing is sent — types it
    and pastes it; nothing in the reply (dialogs, actions, result, stdout,
    stderr) and no file the run leaves holds the password. (A macro is not
    a workflow, so its dialogs and actions come back in full: the shims
    themselves hide it.)"""
    with _sandbox(libs=_TEST_WF_LIBS + ("DryRunShim.ahk",)) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_launch_macro("Pw Quiet Zz", ahk_body=(
            '#Include "%A_ScriptDir%\\..\\lib\\Workflow.ahk"\n'
            f'secret := "{_PW}"\n'
            'wfLogFolder := A_ScriptDir "\\..\\logs"\n'
            'dry := VkDryRun()\n'
            # Fail closed: the typing calls run only when really replaced.
            'if dry\n    for f in [Send, SendText]\n        if f.IsBuiltIn\n            ExitApp(4)\n'
            'Answer(label, suggestion, context) => {text: secret}\n'
            'wfFileModeSeam := {Answer: Answer}\n'
            'Emit() {\n    global secret, dry\n    static done := false\n'
            '    if done\n        return false\n    done := true\n'
            '    MsgBox("Signed in as Smith with " secret, "Portal " secret)\n'
            '    TrayTip("Tray " secret, "VoiceKit")\n'
            '    if dry {\n        SendText("forgot " secret)\n        Send("{Text}" secret)\n    }\n'
            '    return false\n}\n'
            'wfRunAbortCheck := Emit\n'
            'steps := dry ? [["ask", "Portal password", "", ""], ["text", "x {{Portal password}}", "", ""],'
            ' ["set", "Copy", "{{Portal password}}", ""]] : [["set", "Copy", "{{Portal password}}", ""]]\n'
            'VkResult(RunWorkflowSteps(steps))\n'))
        for dry in (False, True):
            if dry:
                with _dry_launch_only():
                    r = vk.run_automation("Pw Quiet Zz", dry_run=True)
            else:
                r = vk.run_automation("Pw Quiet Zz", test=True)
            out = json.dumps(r)
            assert r["exit_code"] == 0 and r["result"] == [1], r
            assert _PW not in out, out
            assert any(dl["text"] == "Signed in as Smith with (hidden)" and
                       dl["title"] == "Portal (hidden)" for dl in r["dialogs"]), r["dialogs"]
            if dry:
                acts = [a.get("text", a.get("keys")) for a in r["actions"]]
                assert "forgot (hidden)" in acts and "{Text}(hidden)" in acts and \
                    "x (hidden)" in acts, acts
        left = _files_holding(d, _PW)
        assert left == [str(Path("macros") / "PwQuietZz.ahk")], left


def _run_all():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {t.__name__}\n      {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return failed


if __name__ == "__main__":
    import sys
    sys.exit(1 if _run_all() else 0)
