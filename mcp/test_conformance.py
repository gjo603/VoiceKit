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
    orig = (vk.REPO_ROOT, vk.VOICE_MACROS, vk.reload_voicekit)
    vk.REPO_ROOT, vk.VOICE_MACROS = d, d / "startmenu"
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
        vk.REPO_ROOT, vk.VOICE_MACROS, vk.reload_voicekit = orig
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

        assert rep["outcome"] == "failed" and rep["ok"] is False, rep
        assert rep["failed_step"] == 2, rep          # not 1, not 3 — the `if` step
        assert rep["steps_total"] == 3, rep
        assert "notacondition" in rep["reason"], rep  # the string the popup used to eat
        assert rep["passes_done"] == 2 and rep["passes_total"] == 5, rep
        assert any("FAILED at step 2/3" in l for l in rep["trace"]), rep["trace"]
        assert not any("step 3/3" in l for l in rep["trace"]), "step after the failure ran"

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
        assert sent[-1] == ["tree", "ahk_exe chrome.exe", 8, 300, "", "triage-panel", "", 1, 1], \
            sent[-1]
        assert r["root"] == 'Pane "Triage" <id=triage-panel>' and "note" not in r, r
        vk.dump_uia_tree("x", root_name="Inbox")
        assert sent[-1][5:] == ["", "Inbox", 0, 0], sent[-1]
        vk.dump_uia_tree("x")                     # no root: no 'root', defaults sent
        assert sent[-1][5:] == ["", "", 0, 0], sent[-1]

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
        assert Path(got["file"]).exists(), got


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
        listing = {e["base"]: e for e in vk.list_automations()["launch_macros"]}
        for base, about in (("SplitPages", "About: splits the PDF you select"),
                            ("SortFiles", "About: files the documents you select into folders")):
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
        assert "SortFiles" not in [t["base"] for t in vk.list_automations()["voicekit_tools"]]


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
              "lib\\RecTidy.ahk", "lib\\RecReview.ahk", "lib\\RecFiles.ahk", "lib\\split_pdf.py"):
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
        assert again["replaced"] and (sm / "loop James.lnk").exists(), (got, again)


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
        assert str(status) in got["removed"], got["removed"]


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


def test_list_and_bridge_resolution():
    """list_automations categories exist; VoiceKit's tools are separated out;
    bridge entries resolve by phrase and by key letter."""
    listing = vk.list_automations()
    for k in ("workflows", "launch_macros", "ai_actions", "hotkey_modules",
              "snippets", "voicekit_tools"):
        assert k in listing, f"missing category {k}"
    tool_bases = {t["base"] for t in listing["voicekit_tools"]}
    if (vk.REPO_ROOT / "macros" / "VoiceKitHome.ahk").exists():
        assert "VoiceKitHome" in tool_bases
        home = next(t for t in listing["voicekit_tools"] if t["base"] == "VoiceKitHome")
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
                 if e["base"].lower() not in vk._DELETE_PROTECTED_LOWER]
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
        wf = next(w for w in listing["workflows"] if w["base"] == base)
        assert wf.get("hotkey") == "Ctrl+Alt+Shift+K", "companion must fold into its automation"
        assert all(not h["base"].lower().endswith(".hotkey")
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
        assert "hotkey" not in plain and plain["replaced"] is False, plain

        base = "KeepComboZz"
        first = vk.create_workflow("Keep Combo Zz", [("wait", "100", "", "")])
        assert first["replaced"] is False and "hotkey" not in first, first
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
        listed = next(w for w in vk.list_automations()["workflows"] if w["base"] == base)
        assert listed.get("hotkey") == again["hotkey"], "create and list must agree"
        assert comp.exists(), "the companion module must survive a replace"
        assert (d / "hotkeys" / "_index.ahk").read_text(encoding="utf-8") == idx
        assert (d / "bridge-map.txt").read_text(encoding="utf-8") == bmap, \
            "a replace must keep the companion's bridge key"
        assert "wait|200" in (d / "workflows" / f"{base}.steps.txt").read_text(encoding="utf-8-sig")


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
        assert first["replaced"] is False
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
        assert not second["voice_pairing"], "a replace needs no re-pairing"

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
        assert got["previous_body_length"] == len(prev)
        assert got["previous_body_first_lines"] == prev.splitlines()[:3]

        back = vk.read_hotkey_module("Hash Probe Zz", previous=True)
        assert back["body"] == prev, "the backup must hold the exact overwritten text"
        assert Path(got["previous_body_backup"]).exists()

        vk.delete_automation("Hash Probe Zz", "hotkey_module")
        assert not Path(got["previous_body_backup"]).exists(), \
            "delete must remove the backup with the module"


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
        assert got["isolated"] is True and "reloaded" not in got
        assert not reloads, "a body edit must not reload the master"
        assert got["body_sha256"] == hashlib.sha256(after.encode("utf-8")).hexdigest()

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
        assert got["isolated"] is False and got["reloaded"] is True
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
        assert got["updated"] is True and got["isolated"] is True
        assert "reloaded" not in got and not reloads, \
            "a body update must not reload the master"
        assert got["bridge_key"].startswith("Ctrl+Alt+Shift+")
        assert "previous_body" not in got, "the full old body must not be echoed"
        assert got["previous_body_sha256"] == \
            hashlib.sha256(before.encode("utf-8")).hexdigest()
        assert vk.read_hotkey_module("Upd Probe Zz", previous=True)["body"] == before, \
            "the bank must hold the exact overwritten text"

        # --- a breaking rewrite is rolled back by the real load check,
        #     and the bank still holds the last GOOD previous ---
        vk.update_hotkey_module("Upd Probe Zz", after)   # banks `after`
        try:
            vk.update_hotkey_module(
                "Upd Probe Zz", after.replace('TrayTip("two")', 'TrayTip("two"'))
            assert False, "a rewrite that kills the parse must be refused"
        except vk.VoiceKitError as e:
            assert "left exactly as it was" in str(e), e
        assert vk.read_hotkey_module("Upd Probe Zz")["body"] == after, \
            "the file must be byte-identical after the failed update"
        assert vk.read_hotkey_module("Upd Probe Zz", previous=True)["body"] == after, \
            "a failed update must not touch the bank"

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
        assert got["isolated"] is False and got["reloaded"] is True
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
    nothing; the reply's undo is replayed before it is offered."""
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
        assert got["edits_applied"] == 2 and got["body_sha256"] == vk._text_sha256(after)
        # The offered undo is the reversed, swapped list — and it really undoes.
        assert got["undo_edits"] == [{"old_string": func[1], "new_string": func[0]},
                                     {"old_string": call[1], "new_string": call[0]}], got
        vk.edit_hotkey_module("Batch Probe Zz", edits=got["undo_edits"])
        assert vk.read_hotkey_module("Batch Probe Zz")["body"] == before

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

        # An undo that couldn't match exactly once is not promised: a
        # deletion (empty new_string) has nothing to find again.
        got = vk.edit_hotkey_module("Batch Probe Zz", 'TrayTip("g2")\n', "")
        assert "undo_edits" not in got and "No exact inverse" in got["undo"], got
        assert got["undo"].startswith("No exact inverse")
        got = vk.edit_hotkey_module("Batch Probe Zz", "Go()\nGo() {", "Go()\nGo() {\n    x := 1")
        assert got["undo"] == ("Call edit_hotkey_module again with old_string and "
                               "new_string swapped."), got

        # edit_macro takes the same batch.
        mac = d / "macros" / "BatchMacZz.ahk"
        mac.write_bytes(b'#Requires AutoHotkey v2.0\nGo()\nGo() {\n    TrayTip("go")\n}\n')
        _refused(lambda: vk.edit_macro("Batch Mac Zz", *call), "==> Warning:", "edits=[")
        got = vk.edit_macro("Batch Mac Zz", edits=[
            {"old_string": call[0], "new_string": call[1]},
            {"old_string": func[0], "new_string": func[1]}])
        src = vk.read_macro_source("Batch Mac Zz")["source"]
        assert got["edits_applied"] == 2 and "Later(x) {" in src
        assert got["source_sha256"] == vk._text_sha256(src)
        vk.edit_macro("Batch Mac Zz", edits=got["undo_edits"])
        assert "Later" not in vk.read_macro_source("Batch Mac Zz")["source"]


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
        assert got["isolated"] is False, got
        got = vk.edit_hotkey_module("Inproc Notify Zz", 'Notify("hi")',
                                    'Notify("hi")\n    EnsureDir(A_Temp)')
        assert got["edited"] is True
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
        assert im["file"] == str(body) and im["isolated"] is True, im
        assert im["functions"] == ["IncAdd", "IncCfg", "IncBoom"], im
        assert im["classes"] == ["IncThing"] and im["unset_globals"] == ["Cfg"], im
        assert im["includes_already_in_snippet"] == ["lib\\_Common.ahk"], im
        assert im["includes"] == ["hotkeys\\bodies\\IncHelperZz.ahk"], im
        # 1-2, 5-10, 22 (the dropped #Include is reported on its own, above)
        assert im["top_level_lines_dropped"] == 9, im
        assert "UNSET" in im["note"] and "startup statements didn't run" in im["note"], im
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
                assert len(im["functions"]) >= 3, (src, im)
            else:
                assert im["functions"] == [] and "defines no functions" in im["note"], im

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
        assert im["script_vars_replaced"] == ["hotkeys\\bodies\\ScriptVarZz.body.ahk line 4",
                                              "hotkeys\\bodies\\ScriptVarZz.body.ahk line 5",
                                              "hotkeys\\bodies\\SvHelperZz.ahk line 2"], im
        assert im["script_vars_not_replaced"] == [
            "hotkeys\\bodies\\ScriptVarZz.body.ahk line 10"], im
        assert im["static_initializers"] == ["SvCls line 15", "SvCls line 16"], im
        assert "static initializers DO run" in im["note"] and "writes THERE" in im["note"], im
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
        self.proc = subprocess.Popen(
            [str(py), str(mcp_dir / "server.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(mcp_dir))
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
        assert "stable" in data["tool_name_prefixes"], data
        assert isinstance(data["same_client_duplicates"], list), data
    finally:
        w.close()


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
    with _patched(max_wait_s=lambda: 5):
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
    assert got["exit_code"] == 3 and got["timed_out"] is False and got["killed"] == [], got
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
        assert Path(r["folder"]).parent == root and Path(r["cwd"]) == Path(r["folder"]), r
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
    one = vk.list_processes(max_rows=1)
    assert one["shown"] == 1 and "truncated" in one, one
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
    for name, lib in (("uia", "UIA.ahk"), ("browser", "Browser.ahk")):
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
        assert len(defs) > 5 and got["functions"] == len(defs), (name, got["functions"], len(defs))
        lines = got["code"].splitlines()
        for sig in defs:
            assert any(ln.startswith(sig) for ln in lines), f"{name}: missing signature {sig}"
        # The taken-names index parses definitions its own way; both must
        # see the same functions, or one of them is dropping some.
        idx, _ = vk._ahk_file_defs(vk.REPO_ROOT / "lib" / lib)
        taken = {v[0] for v in idx.values() if v[1] == "function"}
        assert taken == {s.split("(")[0] for s in defs}, (name, taken ^ {s.split("(")[0] for s in defs})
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
    for name, lib in (("uia", "UIA.ahk"), ("browser", "Browser.ahk")):
        defs = _public_lib_defs(lib)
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
        raw_e = next(e for e in listing["launch_macros"] if e["base"] == "RawProbeZz")
        assert raw_e["kind"] == "raw_script", raw_e
        assert "hand-written interactive tool" in raw_e.get("description", ""), raw_e
        assert "====" not in raw_e.get("description", ""), "banner borders must be dropped"
        opens_e = next(e for e in listing["launch_macros"] if e["base"] == "OpensProbeZz")
        assert opens_e["kind"] == "opens", opens_e
        assert opens_e["opens"] == "https://example.com/x", opens_e

        # Read: full source plus what the thing IS.
        got = vk.read_macro_source("Raw Probe Zz")
        assert got["kind"] == "raw_script" and 'TrayTip("one")' in got["source"], got
        assert "hand-written interactive tool" in got.get("description", ""), got
        got = vk.read_macro_source("Stub Probe Zz")
        assert got["kind"] == "workflow_stub", got
        assert "steps file is canonical" in got["note"], got

        # No backup before the first update.
        try:
            vk.read_macro_source("Raw Probe Zz", previous=True)
            assert False, "no backup may exist before the first update"
        except vk.VoiceKitError as e:
            assert "hasn't been updated" in str(e), e

        # Update: banked, hashed, undoable; live source replaced. (Two
        # TrayTip lines so the ambiguous-splice guard below has a real
        # ambiguity to refuse.)
        prev = vk.read_macro_source("Raw Probe Zz")["source"]
        got = vk.update_macro("Raw Probe Zz",
                              '#Requires AutoHotkey v2.0\nTrayTip("two")\n'
                              'TrayTip("keep me")\n')
        assert got["updated"] is True, got
        assert "previous_source" not in got, "the old source must not be echoed"
        # The one content hash (_text_sha256: CRLF -> LF) — the same value
        # read_macro_source reported as source_sha256 for that text.
        assert got["previous_source_sha256"] == vk._text_sha256(prev), got
        assert got["previous_source_length"] == len(prev), got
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
        assert got["edited"] is True, got
        after = vk.read_macro_source("Raw Probe Zz")["source"]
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

        # Delete parity: the undo snapshot goes with the macro.
        assert Path(got_backup := vk._macro_backup_file("RawProbeZz")).exists()
        vk.delete_automation("Raw Probe Zz", "launch_macro")
        assert not Path(got_backup).exists(), \
            "delete must remove the update_macro backup with the macro"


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
        assert got["log"] == "activity" and len(got["lines"]) == 50, got
        assert got["total_lines"] == 62, got
        assert "note" in got, "a truncated read must say so"

        got = vk.read_log("activity", tail=10, filter="SPLIT-PAGES")
        assert got["matched_lines"] == 2, got
        assert [l for l in got["lines"]] == [
            "2026-08-05 09:00 | split-pages | 3 of 12 | a.pdf",
            "2026-08-05 09:30 | split-pages | 7 of 12 | a.pdf"], got

        got = vk.read_log("errors")
        assert got["lines"] == [] and "doesn't exist yet" in got["note"], got

        got = vk.read_log("activity", tail=99999)
        assert len(got["lines"]) == 62, "tail clamps to 500, not below the file size"

        try:
            vk.read_log("no-such-log")
            assert False, "an unknown log name must raise"
        except vk.VoiceKitError as e:
            assert "created.log" in str(e), "the error must list what exists"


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
        names = [e["base"] for e in vk.list_automations()["hotkey_modules"]]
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
              "run_process", "stop_job"):
        assert f"`{t}`" in sec, f"the security section must name immediate-effect tool {t}"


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
        assert first["replaced"] is False and "reloaded" not in first, first
        assert "nothing needs reloading" in first["note"], first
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
        assert got["step_count"] == 11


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
        assert not vk._module_backup_file("BodyProbeZz").exists(), \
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
        assert made["reloaded"] is True and "live now" in made["note"], made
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
        assert not vk._module_backup_file("ClashUpdZz").exists(), "a rolled-back update banks nothing"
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
        assert Path(got["previous_source_backup"]).read_bytes() == raw, \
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

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=()):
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
        assert r["test"] is True and r["exit_code"] == 3 and r["ok"] is False, r
        assert r["timed_out"] is False and not r["killed"], r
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
            and isinstance(ue["line"], int) and ue["file"].endswith("QuietProbeZz.ahk"), ue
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
    """Any run run_automation WAITS on gets the result channel and a stdout:
    VkResult values (one with a newline) and FileAppend(x, "*") come back
    without test=True; VkTestMode() is false there. Fire-and-forget launches
    exactly as before — nothing redirected, no run folder."""
    with _sandbox(libs=_TEST_LIBS) as d, _patched(RUNS_ROOT=None):
        vk.RUNS_ROOT = d / "runs"
        vk.create_launch_macro("Result Probe Zz", ahk_body=(
            'VkResult("a`nb")\nVkResult(VkTestMode())\nFileAppend("out", "*", "UTF-8")\n'))
        r = vk.run_automation("Result Probe Zz", wait_seconds=20)
        assert r.get("finished") and r["exit_code"] == 0, r
        assert r["result"] == ["a\nb", 0] and r["stdout"] == "out", r
        assert "test" not in r and "dialogs" not in r, r
        launched: list = []

        class _P:
            pid = 0

        def fake_popen(cmd, **kw):
            launched.append(kw)
            return _P()
        with _patched(subprocess=type("S", (), {"Popen": staticmethod(fake_popen),
                                                "DEVNULL": subprocess.DEVNULL,
                                                "TimeoutExpired": subprocess.TimeoutExpired})):
            r = vk.run_automation("Result Probe Zz")
        assert launched == [{"cwd": str(d / "macros")}], launched
        assert "result" not in r and r["finished"] is False, r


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

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=()):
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

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=()):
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
            assert r["test"] is True and r["dry_run"] is True and r["ok"] is True, r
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
    # Tools whose result never depends on a reload say so, instead of a bare
    # reloaded:false.
    with _sandbox(), _patched(make_shortcut=lambda *a, **k: None):
        got = vk.create_launch_macro("Note Probe Zz", ahk_body='TrayTip("x")')
        assert "reloaded" not in got and "nothing needs reloading" in got["note"], got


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
        assert got["type"] == "launch_macro"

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
                 "read_reference('uia')"):
        assert must in text, must
    assert len(text) < 4000, "instructions load every session — keep them short"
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
            assert vk.server_info()["server_stale"] is True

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
    pre = info["tool_name_prefixes"]
    assert "mcp__remote-devices__voicekit__" in pre and "stable" in pre and "re-list" in pre, pre
    try:
        import server
    except ImportError:
        print("      (server half skipped: fastmcp not importable)")
        return
    assert getattr(server.mcp, "version", vk.VERSION) == vk.VERSION
    assert callable(getattr(server, "server_info", None))
    assert server._connected_client() is None, "outside a request there is no client"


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
    assert i["same_client_duplicates"] == [] and "never twice in the same client" in i["note"] \
        and "normal" in i["note"], i["note"]
    i = info_with([(D, "voicekit", None), (D, "voicekit-old", None)],
                  {"name": "claude-ai", "version": "0.9"})
    assert "Claude Desktop — the client with the duplicate registration" in i["note"], i["note"]
    i = info_with([(U, "voicekit", None)], {"name": "remote-devices", "version": "1"})
    assert "bridge" in i["note"] and "'remote-devices'" in i["note"], i["note"]
    i = info_with([(U, "voicekit", None)], None)
    assert i["note"].startswith("One VoiceKit server, registered once"), i["note"]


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

        def fake_launch(cmd, launched_as, file, wait, cwd=None, tokens=()):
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
        assert "%TEMP%" in r["voicekit"]["install_root"], r["voicekit"]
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

    def fake(cmd, launched_as, file, wait, cwd=None, tokens=()):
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
            assert "never written" in r["results_land"] and "appended" in r["results_land"], r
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
        assert "beside each row" in r["results_land"], r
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
                 "require, dry_run only apply with source=")
        vk.run_workflow_batch("Send Amount Zz", [{"amount": "1,5", "LABEL": "x"}])
        assert Path(launched[-1][3]).read_bytes() == b'\xef\xbb\xbfAmount,Label\r\n"1,5",x\r\n'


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


def test_privacy_mask_roots_and_settings_reload():
    """MaskRoots adds roots outside the profile (a drive folder, a UNC share):
    the root stays, every name under it is masked; a sibling that merely
    starts with the root's name is not. The mode is re-read when the file
    changes; an unknown Mode falls back to paths and says so."""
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
        assert pv.mode(s.root) == "off"
        assert _pv(str(s.inv)) == "%USERPROFILE%\\Documents\\Clients\\Smith John\\2025 Invoice Smith.pdf", \
            "off: phase-1 normalization only"
        ini_p.write_text("[Privacy]\nMode=none\n", encoding="utf-8")
        os.utime(ini_p, ns=(time.time_ns(), time.time_ns() + 20_000_000))
        assert pv.mode(s.root) == "paths" and "using paths" in pv.settings(s.root)["note"]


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

        def fake(cmd, launched_as, file, wait, cwd=None, tokens=()):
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
                assert g["voicekit"]["privacy"] == "paths", g["voicekit"]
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
        # A batch edit's undo_edits are the caller's own splices, sent back
        # verbatim — a masked path there would be refused as saved code.
        g = server._guard(vk.edit_macro, "Raw Zz", edits=[
            {"old_string": "; hand-written", "new_string": f"; from {s.inv}"},
            {"old_string": f"; from {s.inv}", "new_string": f"; from {s.inv} (2)"}])
        assert g["undo_edits"][1]["old_string"] == f"; from {s.inv}", g["undo_edits"]
        server._guard(vk.edit_macro, "Raw Zz", edits=g["undo_edits"])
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
        assert "voicekit" in e and e["voicekit"]["privacy"] == "paths", e.get("voicekit")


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
                             {"Client": "James", "Portal password": "", "PIN": "", "Result": ""}], s
        assert s["hidden_columns"] == ["Portal password", "PIN"], s
        assert r["results"]["rows"][0]["State Passcode"] == "(hidden)", r["results"]
        assert r["results"]["hidden_columns"] == ["State Passcode"], r["results"]
        assert "never shown" in r["note"], r
        (d / "workflows" / "SheetZz.results.csv").unlink()
        (d / "workflows" / "SheetZz.inputs.csv").write_text("Client,Result\nSmith,ok\n", encoding="utf-8")
        r = vk.read_workflow_sheet("Sheet Zz")
        assert r["sheet"]["hidden_columns"] == [] and "note" not in r, r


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
