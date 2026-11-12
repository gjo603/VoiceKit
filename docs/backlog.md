# VoiceKit backlog

Running list of known gaps and requested capabilities — **open items only**.
Shipped work moves to `docs\CHANGELOG.md`. Newest session at the top.
Each item: what went wrong, why it matters, and the proposed fix. File pointers are
starting points taken from CLAUDE.md — verify against current code before building.

---

## Open

### 2026-11-11 — Recording made simple, names that replay, Sort Files, the Rename card

What shipped: `docs\CHANGELOG.md`, 2026-11-11. Left open on purpose, or
found and not fixed:

1. **Form filling is not recorded as `fill` steps yet.** A recorded form is
   still a click followed by a Type step per box. Turning a recorded
   click-then-type into a label-based `fill` step (the label from the box the
   click landed in) is the next increment of the recording work; until then
   the user adds Fill steps by hand for a checked entry.
2. **`{{time}}` / `{{datetime}}` in a new name are refused even when the
   workflow sets its own value named `time`** (which would run: the
   workflow's value wins). Refusing built-in names as ask / set / capture /
   collect names, the way a waitfile name already is, would close it — but
   "Date" and "Time" are natural labels for a question, so that is worse.
   Noted in the comment above `WfFileStepProblem`; open until it is decided
   which of the two is worse.
3. **A plain `<name>.lnk` that points somewhere else is left alone** when a
   new workflow of that name is created by `NewWorkflowFiles` (and the
   Studio's Save) or Python `create_workflow`: they make the entry only when
   it is missing, so "open \<name\>" keeps opening the older target. The
   Rename card refuses the name before that (`ClaimNewMacroName`). Refusing
   it in the writer pair too would close it; existing callers and tests may
   rely on today's behaviour, so check them first.
4. **The Python wait and position patterns (`WAIT_MS_RE`, `_XY_RE`,
   `_DRAG_RE` in `mcp\voicekit_writer.py`) still use Python's `\s`**, which
   matches more than AutoHotkey's (vertical tab, Unicode spaces). The
   file-step checks were moved to the exact mirror `_WS`; these three are
   older. A row such as `600\v-1400` in `test_wait_step_guard_matches_the_engine`
   would show whether the verdicts differ; then use `_WS` there too.
5. **New Automation's chooser has 19 px of headroom** at 1080 px / 150 %
   with seven cards. An eighth card needs a scrolling or two-column layout.
6. **Two suites each failed once without a found cause.**
   `tests\sortfiles-selftest.ahk` stalled once in six whole-suite runs (every
   click after file 4 did nothing; Close still worked); it now writes the
   window's state at the first click with no effect, so the next occurrence
   names the hang. `tests\studio-steps-selftest.ahk` once reported "the child
   finished without an error" (no DONE line within 5 s), in a run that
   touched none of what it covers; giving that wait more room, or a signal
   instead of a time, would close it.
7. **Where a typed password IS still recorded** — the recorder can't see a
   password box there: Remote Desktop / Citrix windows, Java programs,
   custom-drawn boxes, a password manager that types for the user, and an
   app that moves the focus into the password box by itself in the middle of
   a burst of typing (the burst is decided at its first character; a click,
   Tab, Enter or 1.5 s without typing starts a new burst, which reads the
   focus again, so only a move in the MIDDLE of typing is missed). The
   Studio's Help and header name all five. Nothing short of reading the
   remote or custom-drawn screen would close the first three; the last needs
   the focus read again when it changes during a burst — open because
   reading it on every character across processes was measured at 2.5-3.2 ms
   and a focus-change hook would be new machinery.
8. **The recorder's password check asks UIA with no time limit**
   (`RecFocusRead`, at the start of a burst and after a pause inside a
   password burst): a target app that hangs holds
   typing up until it answers (characters are held by `Critical`, not lost).
   UIA calls can't be bounded in-process; a watchdog thread or an
   out-of-process probe would be needed.
9. **An AltGr character typed outside a password box is recorded twice** (a
   key step and the text). Older than 2026-11-11; only matters on keyboards
   with AltGr. `RecKeyDown` could skip a Ctrl+Alt+character that `RecChar`
   also receives.
10. **A batch started from Claude Desktop for a workflow with a password**
    shows the masked question on the user's screen and waits there before
    the first row (`WfLoopFillSecrets`). That is the point — the password
    never travels — and the reply says so (`asks_on_screen`), but an
    unattended batch stays at `finished: false` until someone answers.
11. **A password the user types into their own inputs sheet stays in that
    plain-text file** and is used as it is; VoiceKit never puts one there
    itself (a sheet it creates has no column for it). The Studio's Help says
    the file is plain text. Not fixable without encrypting the sheet.
12. **A value set by a `set` step may be named Password**; it is an ordinary
    value (a typed `text` step could hold a password anyway). The promise is
    about what is recorded and what is asked; decided, not a bug.
13. **The loop's Stop Looping bar could step aside** when it covers a click
    target. Today a named step behind it waits up to 10 s, then stops with
    "another window is in front of it" in the local popup.
14. **The fill step's own click (`WfFillAcc`, the box's full-rectangle
    centre) and the steps that go to a recorded point with no name** (a
    position-only click, double-click, right-click or hover, and a drag) do
    not use the window rule of the named pointer steps (`WfSpotClear`) yet:
    a window in front of the target takes the click. (2026-10-14 item 2 is the visible-part half of the same
    work.)
15. **A named step whose element is partly off the screen** fails after
    10 s ("off the edge of the screen" in the local popup); it used to be
    clicked at the screen's edge, often on the same element by luck. It
    could click the element's visible part instead, like `UiaClickEl`.
16. **A pop-up of the same program that has a title bar and no owner**
    counts as another window in front of the target (`WfSpotReach`), so a
    named step into it waits and stops. No recorded workflow is known to
    need one; if one appears, the pop-up test needs a second signal.
17. **Measure the named-step lookup on a real browser.** Each round of a long
    wait is a UIA FindAll of up to 64 elements from the window root
    (`WfFindElementNear`); its cost on a big Chromium page is unmeasured, and
    two of its branches (an MSAA-only name at the spot, the 4-level ancestor
    limit) only arise in a browser's page tree and have no test.
18. **Small follow-ups.** Stop during the double-click Explorer lookup
    leaves that double-click a `dblclick` step instead of an Open step
    (nothing is lost). The loop chooser's **Edit my sheet** creating its
    header without a password column is untested (driving it opens the
    user's own Excel or Notepad).
19. **A collected value named like a password is still written in plain
    text.** A collect step whose name passes `WfIsSecretInput` (one named
    "IP PIN", say) is hidden from Claude (`read_workflow_sheet` shows
    `(hidden)`), but the engine writes the value into the workflow's own
    sheet or results file like any collected value (`WfSheetApplyResults`).
    Open until it is decided whether such a collect step should be refused
    when it is written (the Studio, Draft With AI, `create_workflow`) or its
    value simply not written; either closes it.
20. **Two accepted limits of the recorder's same-box rule.** Two password
    boxes WITHOUT an accessible name, shown one after the other at the same
    place, are taken for one box (one question instead of two); and a box
    rebuilt as a different element that moves more than half its height and
    loses both the password mark and a password-like name is recorded as
    typed text after the "show password" eye click (`RecPwSameSpot`). A
    second signal beyond the name and the rectangle would close both; none
    is known that a page can't also change.
21. **A quiet test run sends real keystrokes.** `run_automation(test=True)`
    quiets dialogs but types every keystroke a run sends into whatever has
    the focus — a password the run holds included (its records show
    `(hidden)`, the keys are real); only `dry_run=True` logs instead. Older
    than 2026-11-11. A headless test mode for typing steps, or refusing
    `test=True` for anything that types an asked value, would close it.
22. **A download that re-uses a freed name can look older than the
    recording.** Windows gives a file created under a name freed less than
    about 15 s earlier the OLD file's creation time (NTFS "tunneling",
    measured 2026-11-11; its last-write time is fresh). The recorder treats a
    new file created over 2 s before the take began, never seen as a
    browser's partial download, as "older than the recording"
    (`RecFilesAccept`), so: delete a download, record again within about
    15 s, and download a same-named file fast enough that no look sees its
    partial file, and the take gets that note instead of a "Wait for a new
    file" step. Conservative, not wrong. Accepting a file whose NAME was not
    in the folder when the recording began AND whose last-write time lies
    inside the recording would close it — open because a file a program
    saves again must stay in doubt and a download's write time isn't fresh
    in every browser, so the browser cases need measuring first. A replay is
    unaffected: `WfWaitFile` never uses the creation time to decide what is
    new (it only orders several finished files).
23. **Which step judges the floor of a trimmed pause.** A pause after an
    added wait for a file is trimmed against the floor of the next ACTION
    (`RecFilesPauseFloor`). When a window coming up ended the pause and
    typing follows, that is 700 ms, where the recorder used 1500 ms when it
    wrote the pause — so slightly more pause can be kept, never less.
    Judging by the step right after the pause would match the recorder
    exactly; open until it is decided which reading is wanted.
24. **Housekeeping.** `WfIsFullPath` and its mirror `is_full_path` are
    reached only by their tests (the engine's comment and `mcp.md` still
    list them as guards): remove both sides together or relabel both. The
    constant `MSG_SEVEN` in `lib\RecReview.ahk` holds the message for a
    limit that is now six. The Rename card and Workflow Studio word the
    same two refusals (a tool's name, a taken "open loop" phrase)
    differently; each wording is pinned by its own suite.

### 2026-11-10 — File steps (wait for a download, rename, move)

What shipped: `docs\CHANGELOG.md`, 2026-11-10. The hand-off of a plain
"open \<name\>" with several files
selected to the loop was built on 2026-11-11 (`WfSelectionHandOver`), and
`WorkflowStep.seconds` now says "Whole seconds". Still open:

1. **`run_workflow_batch(files=[...])`** — a batch that names the files, one
   pass per file as `{{selected_file}}`. The engine now has a per-pass
   selection (the loop's file mode pins `wfSelection` to one file per pass),
   so this is mostly the MCP side: today a workflow that uses the selection
   and renames or moves files is refused by `run_workflow_batch` and
   `run_automation("loop …")` altogether.
2. **Mask path fields in `read_workflow`.** `read_workflow` returns steps
   verbatim (`NORMALIZE_EXEMPT`), so a folder written literally into a step
   (`D:\Clients\Zebra Holdings`, picked with Browse) comes back as written
   wherever it is, even under the profile or a `[Privacy] MaskRoots` root
   (the docs said otherwise until the 2026-11-10 review). The README tells the user to keep the client part a value;
   a step's path fields could be masked like any path, or the Studio could
   offer to turn the client part into a `{{Client}}` input.
3. **An interruptible cross-drive copy.** A move to another drive copies with
   `CopyFileW`, which blocks the engine thread: a Stop click (or Esc in a
   Studio test) isn't seen until the copy ends. `CopyFileExW` with a progress
   callback that returns `PROGRESS_CANCEL` when `WfAborted()` would fix it
   (`WfFileCopyMove`).
4. **A voice-clickable "Stop Waiting" on the waiting note.** A plain run
   ("open \<name\>") has no stop key, so a waitfile that will never see a file
   can only time out (120 s by default). The note is a ToolTip with fixed
   wording (`WfFileNote`); a small native window with a captioned button would
   let the user say "click Stop Waiting".
5. **The waiting note's position is fixed** (16 px from the left, 140 px
   above the bottom of the primary screen, `WfFileNote`): not work-area
   anchored like the loop's Stop bar, and not checked against a taskbar on
   the left or a second monitor.
6. **A folder newly created for a move that then fails is left behind.**
   With *Create the folder if it's missing*, `WfMoveFile` creates the folder
   first; if the move then fails (the file is open elsewhere, error 5, …) the
   new, empty client folder stays. Removing it again (only when it is still
   empty and this step made it) would undo the half-done step.
7. **The Studio's folder picker is untested at run time.** `Browse for
   Folder...`'s `DirSelect` was only load-checked: no test may launch the
   Studio, and `tests\studio-steps-selftest.ahk` tests the text the picker
   writes (`WfWhereWithFolder`, `WfKnownFolderShorten`), not the picker.
   (`TestRun`'s Esc stop is now tested in a lifted child.) Also not seen on
   screen: whether the rename row's long new-name label wraps or clips in its
   one-line box.
8. **The Insert Value drop-down can show the same caption twice** (nit). A Set step named `today's date` lists next to the built-in
   "today's date", and a user value called `date` and the built-in item both
   insert `{{date}}` (which then means the user's value). Voice Access clicks
   by caption, so a duplicate is ambiguous: skip a user name equal to a
   built-in's label or token, or caption user names as "value: <name>".

### 2026-10-14 — "Karbon File" feedback (a 1,500-line Chrome body built live over MCP)

All twelve items are built on branch `feedback-karbon-file` (what shipped:
`docs\CHANGELOG.md`, 2026-10-14). Still open:

1. **Confirm the click safety net on live Chrome.** It is proven only on
   throwaway Win32 windows, on one monitor. Not yet measured:
   - Do Chrome's inner scroll panels and the Document expose ScrollPattern?
   - Does IsOffscreen follow clipping?
   - What does ElementFromPoint return over a styled box the tree ignores? A
     hit that comes back as the panel or the Document itself is now refused:
     a false refusal, never a wrong click, but it could refuse clicks that
     used to work.
   - Does ScrollIntoView clear a pinned header?
   - Does a real mixed-scale three-monitor desk now line up?
   Try it with the Karbon body.
2. **The engine's own clicks still aim at the full rectangle, not its
   visible part.** Since 2026-11-11 a named click / dblclick / rclick / hover
   acts only when the point reaches its own window and lies on a monitor
   (`WfSpotClear`, `WfSpotOffScreen`), but it still aims at the recorded spot
   or the full-rect centre (`WfClickPoint`), never the visible part that
   `UiaVisibleRect` finds, and `WfFillAcc` (the fill step's own click) has
   neither (see the 2026-11-11 items). The UIA half could ask
   `UiaClickablePoint` inside `UiaDpiPhysical`/`UiaDpiRestore`. This changes
   what a saved workflow's click does, so measure it first on recorded
   workflows.
3. **Smaller follow-ups:**
   - The lint checks only `base`; no other reserved property names were
     surveyed.
   - `ensure_python_env` was tested offline only (no real index install, no
     upgrade path).
   - The body-error notice's 30 s auto-close and always-on-top placement are
     not measured, because tests never show it.
   - Errors in hotkey threads and Critical threads of a body are untested.
   - `AhkValidate` has no `provided` tolerance for an in-process module that
     calls a library function. Nothing on the AHK side checks one today.

### 2026-10-12 — ProConnect-session feedback (an agent automated a tax web app in Chrome)

Nine items, all built on branch `feedback-quiet-harness`; what shipped and
what was deliberately left out is in `docs\CHANGELOG.md` (2026-10-12).

1. ~~**`dump_uia_tree` silently stopped at depth 25 (#1).**~~ **BUILT** — cap
   100, and the dump reports `cut_at_depth` / `budget_hit` with a plain-words
   note, loudest when a `name_filter` found nothing in a cut walk.
2. ~~**Empty UIA finds couldn't say why (#2).**~~ **BUILT** — a trailing
   `&why` on every find in `lib\UIA.ahk`.
3. ~~**A find from a sub-element returned an element outside it (#3).**~~
   **BUILT** — containment check + walk fallback (`UiaIsWithin`,
   `UiaFindFirstWalk`), a header warning, tests. **Still open: confirm on
   live Chrome** — only Win32 targets and an injected stray were tested.
4. ~~**`fill` by position relative to a label (#4).**~~ **BUILT** —
   `after "Deductions" > "Insurance"#N`; `>` means within (2026-10-12): a
   section whose element contains its content bounds the search and a miss
   fails by name. Still open: a section the page doesn't group (a bare
   heading, sibling content) is only ORDERED, so `#3` can still run past it
   there (logged) — not yet tried on the live site, where whether
   ProConnect's sections are containers is unmeasured.
5. ~~**A workflow can't wait for a hotkey module (#5).**~~ **BUILT** — the
   `module` step. Still open: deleting a module that a workflow names isn't
   blocked or warned about (the run fails with "No hotkey module
   answers…"); glance at the Studio's module dropdown layout on screen.
6. ~~**No dry run for bodies (#6).**~~ **BUILT** — `run_automation(dry_run=True)`,
   also for an isolated module by name.
7. ~~**Replace's companion hotkey undocumented (#7).**~~ **BUILT** —
   `create_workflow` returns `hotkey`.
8. ~~**UIA function list only in the source (#8).**~~ **BUILT** —
   `read_reference('uia')` / `('browser')`, generated from the source.
9. ~~**Nothing flags a changed page (#9).**~~ **BUILT** — the dump's
   `fingerprint` (`UiaTreeFingerprint` for snippets).

### 2026-10-01 — quiet-harness feedback (an agent tested a Python-backed macro through a remote bridge)

Seven items, the agent's own ranking first ("if you can only do two things,
do #1 and #3"). All built on branch `feedback-quiet-harness`; what shipped
and what was deliberately left out is in `docs\CHANGELOG.md` (2026-10-01).

1. ~~**Run a program directly (#1).**~~ **BUILT 2026-10-01** — `run_process`
   (argv, no shell, stdout/stderr/exit code; `.bat`/`.cmd`/`.ps1`/`.py`
   refused with the explicit form).
2. ~~**Timeouts that lied; processes left running (#2).**~~ **BUILT
   2026-10-01** — one cap (`max_wait_s()`, 50 s, `[MCP] MaxWaitSeconds`),
   clamps reported; a timeout or a cancelled request ends the whole process
   tree (job object); background jobs (`run_process(background=True)`,
   `read_job`, `stop_job`).
3. ~~**Quiet fixture tests + a result channel (#3).**~~ **BUILT 2026-10-01** —
   `run_automation(test=True)` (`lib\TestShim.ahk` via `/include`: MsgBox /
   TrayTip / InputBox / ToolTip / pickers logged, uncaught errors exit 3),
   `VkResult(value)` / `VkTestMode()`. Still open: **custom `Gui` windows are
   not quieted** (replacing `Gui` would change what the macro is), so a
   workflow with inputs (its ask dialog is a Gui) and VoiceKit's own Gui
   tools are refused in test mode — feed a workflow's inputs through
   `run_workflow_batch` instead. A headless ask (inputs passed as test
   values) would close that gap if a real case needs it.
4. ~~**Tool names changed mid-session; "registered 3 times" (#4).**~~
   **SHIPPED 2026-10-01** — `server_info` names the connected client and
   only the same-client duplicates; it and the session instructions say the
   prefix is the client's / bridge's and the names after it are stable. Not
   fixable here: the renaming itself happens in the client or bridge.
5. ~~**`unmask=True` too broad (#5).**~~ **BUILT 2026-10-01** — scoped
   `unmask=[tokens]` on `run_ahk_snippet` / `run_process` / `read_job`;
   blanket refused unless `[Privacy] AllowBlanketUnmask=1`. Considered and
   not chosen (the user's decision): a confirm-on-the-desktop prompt before
   unmasking anything inside a client folder.
6. ~~**A masked path said "doesn't exist" (#6).**~~ **BUILT 2026-10-01** —
   `check_path` (token expanded vs. nothing there, without revealing), and
   the tools' "not there" errors say which.
7. ~~**`ProcessExist("python.exe")` matched VoiceKit's server (#7).**~~
   **BUILT 2026-10-01** — `list_processes` with command lines and a
   `voicekit` tag. Not done: a distinct process name for the server (a
   renamed interpreter or launcher exe to ship and keep in step with every
   venv) — the tag answers the question without it.

### 2026-09-29 — document-extraction feedback (an agent built a PDF data extractor via the MCP)

The session ran on a second PC's **installed** copy, so everything here
reaches it only through a rebuilt installer (`build\Build-Installer.ps1`).
The sequenced plan — what each item touches, its tests and lockstep cost — is
**`docs\roadmap-extraction.md`** (WP1–WP10, copied from the 2026-09-29 audit).
Priority order is the user's; WP numbers point into the roadmap.

1. ~~**Namespace explainer (WP1).**~~ **SHIPPED 2026-09-30** — load errors
   name the owner of a clashing name, the server instructions list the taken
   names (see `docs\CHANGELOG.md`).
2. ~~**Selected files — HIGH (WP2, WP3).**~~ **BUILT 2026-09-30** —
   `{{selected_file}}` / `{{selected_files}}` from the active Explorer tab
   (`lib\ExplorerSel.ahk`, tab-correct); 0 or several files with the
   singular form refuses to start (see `docs\CHANGELOG.md`).
3. ~~**Run-and-capture step — HIGH (WP4).**~~ **BUILT 2026-09-30** —
   `capture|<name>|<command>|<seconds>` runs a command hidden and keeps its
   stdout as a run-local value; failures record only the exit code; the
   selection names arrive quoted in commands; Draft With AI refuses it (see
   `docs\CHANGELOG.md`).
4. ~~**Batch from any CSV or Excel range — MEDIUM (WP7).**~~ **BUILT
   2026-09-30** — `run_workflow_batch(source=...)` from any CSV/xlsx range
   with column mapping, row skipping by source row, a `dry_run` preview and
   `next_cell_range` for resuming; `openpyxl` added to `mcp\requirements.txt`
   (lazy) — an existing `mcp\.venv` needs `pip install openpyxl` once, and
   a second PC's installed copy gets it only through a rebuilt installer
   plus that pip step (see `docs\CHANGELOG.md`). Still open from it: rows
   hidden by an Excel filter are not detected, and
   `run_workflow_batch(files=[...])` (one pass per file as
   `{{selected_file}}`) is not built — the engine's per-pass selection now
   exists (2026-11-10, the loop's one-pass-per-file mode; see the 2026-11-10
   items above).
5. ~~**Fill-by-label step — MEDIUM (WP8).**~~ **BUILT 2026-09-30** —
   `fill|<window>|<label>[#N]|<value>`: find, click, focus gate, type, read
   back; `#N` for duplicate labels; fill-value `{{names}}` are workflow
   inputs so a batch reaches them (see `docs\CHANGELOG.md`). Partly answered
   2026-10-12: on the tax web app every input's accessible name was the same
   ("expanded detail input"), so the labels are NOT the inputs' names there —
   the relative `after "…"` form was built for that. Still open: whether its
   boxes reformat in a way `WfFillMatches` doesn't cover.
6. ~~**`run_automation` args / dry-run — MEDIUM (WP5).**~~ **BUILT
   2026-09-30** — `args` (argv list; a workflow's args are its selection),
   voice-launch working directory, documented `/dry` convention, no generic
   flag (a generic one, which replaces the input built-ins rather than
   trusting the script, shipped 2026-10-12: `run_automation(dry_run=True)`,
   see `docs\CHANGELOG.md`). Phase 2 (`run_workflow_batch(files=...)`) not built.
   Since 2026-11-10 "open loop \<name\>" with several files selected runs
   one pass per file (the selection pinned to that file each pass), but a
   batch still shares one snapshot for all its rows; batch rows feed the
   workflow's inputs (ask labels and any `{{Name}}` nothing sets) — so a
   workflow can take a path as an input and batch over a CSV of paths.
7. ~~**PII masking — MEDIUM (WP9).**~~ **BUILT 2026-09-30** (both phases) —
   always-on `%USERPROFILE%` / `%TEMP%` normalization, then `mcp\privacy.py`:
   `[Privacy] Mode=paths` by default (every name under the profile → a stable
   `<dir#..>` / `<file#..>.ext` token, VoiceKit's own names readable),
   `strict` (+ one-way SSN/EIN tokens), `off`; `MaskRoots`; tokens expand back
   on input; `reveal` + `run_ahk_snippet(unmask=True)`, both audited. See
   `docs\CHANGELOG.md`. Still open, deliberately not built: a term list for
   client names that never appear inside a path (window titles, form text —
   the design's `privacy-terms.txt` idea), and a Home / AI Settings toggle
   for the mode (the user edits `logs\settings.ini`).
8. ~~**Small MCP polish (WP10).**~~ **SHIPPED 2026-09-30** — one reload-note
   wording, build-stamped `VERSION`, `server_stale`, `server_info()`.

### 2026-08-01 — session notes (MCP field use, reported by another agent)

Five issues from an agent driving VoiceKit through the MCP add-on. Items 1, 2 and
5 turned out to be one problem — a run left no evidence — and shipped together
(see `docs\CHANGELOG.md`). Item B (Chrome web content invisible to element steps) has since
shipped too, as an Acc→UIA fallback rather than the diagnostic proposed there.
Item A below is real but needs a design decision, so it stays logged rather than
guessed at.

#### A. `run <url>` and window steps can disagree about the browser — MEDIUM

**What happened.** `run|<url>` is a plain `Run()`, so the URL opens in the system
default browser (Edge on the reporter's machine). But `ClassifyWindow` records
whatever was actually on screen when recording, e.g. `ahk_exe chrome.exe`. A
workflow can therefore open the page in one browser and then wait forever for the
other — and with `waitfor` it now fails cleanly instead of hanging, which makes the
mismatch visible but doesn't fix it.

**Why it matters.** It's silent at authoring time and looks like a flaky workflow
at run time. Nothing in the Studio or the docs warns that the two halves are
resolved by different mechanisms.

**Options, roughly in order of cost.**
- Cheapest and safest: an **authoring-time warning** — if a workflow has a `run`
  step with an `http(s)` URL and any window criterion naming a *different*
  browser exe, say so on Save/Test (the same shape as the existing
  `WfUndefinedVars` warning, which warns and never blocks).
- Middle: give the `run` step an optional browser choice, so a URL can be opened
  with the exe the rest of the workflow targets.
- Most invasive: have the engine resolve a URL against the workflow's own window
  steps automatically. Rejected on first look — it makes `run` non-obvious, and
  guessing wrong is worse than the current honest mismatch.

**Where this lives.** `lib\Workflow.ahk` (`WfRunStep`'s `run` case),
`macros\WorkflowStudio.ahk` (`ClassifyWindow`, `BlockBalanceError` /
`UndefinedVarsOk` as the warning precedent), `mcp\voicekit_writer.py`
(`create_workflow` guards) if the warning becomes a shared rule.

*(Item B — "element steps against Chrome web content can silently never work" —
has SHIPPED, and not as the diagnostic proposed here. See `docs\CHANGELOG.md`, 2026-08-01.)*
