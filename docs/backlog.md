# VoiceKit backlog

Running list of known gaps and requested capabilities — **open items only**.
Shipped work moves to `docs\CHANGELOG.md`. Newest session at the top.
Each item: what went wrong, why it matters, and the proposed fix. File pointers are
starting points taken from CLAUDE.md — verify against current code before building.

---

## Open

### 2026-12-23 — Feedback from three working sessions

What shipped: `docs\CHANGELOG.md`, 2026-12-23. Left open:

**Decisions for the owner** (each changes a default or what an automation
is, so only the opt-in half was built, or nothing):

1. **Should `delete_automation` ask first by default?** Today it deletes at
   once, keeping a copy of the code in `logs\deleted\` for 30 days;
   `[MCP] ConfirmDeletes=1` makes it preview and wait for `confirm=True`.
   Making that the default changes what every existing caller gets.
2. **Should module changes be drafts by default?** `draft=True` is opt-in;
   live writes are still the default. Draft-by-default means every change
   needs an `enable_module` before a key runs it.
3. **One rule for "the name already exists" across the create tools.**
   `create_launch_macro` refuses, `create_hotkey_module` and
   `create_workflow` replace in place. An `on_exists='refuse'` parameter on
   the two that replace would change no default; a shared default would.
   Saved versions (`restore='previous'`) and `list_automations(name_contains=)`
   now cover most of the risk.
4. **Helper files beside an automation** (a Python worker, a JSON table)
   that the read / edit / version tools manage: `helpers\<Base>\<file>`,
   per-user, never shipped. Not built: it decides where existing workers
   live. Until then a worker is edited through `run_process`, with no load
   check, hash or history. The same question covers a user library shared by
   several macros (functions are copied between them today).
5. **An on-screen notice when a run starts or ends over the MCP.** Nothing
   appears today unless the macro shows something. Anything drawn during a
   run can sit under a click point or occlude the window being driven (both
   were measured), so the design is a click-through, never-activated corner
   window behind `[MCP] RunNotice` (off by default). Not built.
6. **A second layer of bridge keys.** Every letter key is taken on a busy
   install. A leader key plus a second key, or one launcher module that
   takes a typed or dictated name. Not designed.
7. **`inspect_excel` as a tool.** `lib\Excel.ahk` has `ExcelState()` (what
   Excel is doing: workbooks, sheets, selection, saved, edit mode) for a
   snippet to call. A tool of its own would return workbook and sheet names
   that no path rule masks; it waits for the term list (item 12).
8. **`VkFinish` and `finally`.** `VkFinish` ends the script with `ExitApp`,
   which does not unwind, so a `finally` around it never runs (documented:
   call it last, outside any `try`). Measured alternative: `SetTimer(() =>
   ExitApp(code), -1)` then `Exit` unwinds every enclosing `finally` and
   still ends with the right code. Open before adopting it: the notice would
   start before the caller's cleanup, a blocking `finally` would hold the
   mutex, a throwing one reaches the exit-3 path, other threads can run in
   between, and both shims need the same treatment.

**Confirm on a live browser or a live Excel** (no test may drive the user's
own, so these are built from reports and reading, not measured here):

9. **Browsers.** Which Document `UiaPageDocument` picks in a real Chrome /
   Edge window with a side panel, docked DevTools or Reading Mode, and in
   Firefox; whether the probe's 600 ms second look really brings a late page
   in; that the default dump starts at the page; that the probe's time
   budget ends a dump of a very large page inside its 25 s backstop (only
   the mechanism is tested); how Chromium exposes HTML
   table rows and cells (`templates\web-table-body.ahk`'s CONFIGURE ME block
   holds guesses); `BrowserOpenWindow` with session restore or a profile
   picker; the "a Hyperlink's value is its address" note in `UiaValueOnly`'s
   comment (as reported, not measured). A click on a browser's pop-up menu
   or list is still refused: accepting one needs a measured rule (the
   element's visible rect inside the pop-up window, a MenuItem / ListItem
   under a Menu / List / ComboBox, never an autofill list over the page),
   possibly a `UiaSelect` on SelectionItemPattern with a `UiaDryRun` hook.
10. **Excel.** `ExcelAttach` and `ExcelState()` against a running Excel;
    `ExcelTry` against a real edit-mode refusal (tested with fakes); a synced
    workbook's `FullName` being a web address and a COM write clearing the
    undo history (both marked "reported" in the library's header); whether a
    grid's cells report a value over UI Automation (`show='values'`), which
    decides the wording of the dump's Excel note.
11. **Runs.** That `SetThreadExecutionState` really keeps this PC from idle
    sleep (only "the call returns nonzero" is measured); that `WM_CLOSE`
    reaches a macro whose main window is hidden on every AutoHotkey build;
    what `left_running` reads like for a run that opened Excel or a browser;
    the title rules against real Chrome, Edge and Excel titles (SharePoint,
    AutoSave and "- Saved" forms); drafts, `enable_module`, `restore` and
    `warnings` through a reconnected Claude client.

**Privacy, still open:**

12. **A term list for names that never appear in a path.** Still not built.
    What now gets masked outside a path is a file name with an extension
    (status, log, alert and dialog text) and the document part of a window
    title. Not masked: a client name with no extension (`Done: Smith John`),
    figures in a dialog, sheet cells, page and UI Automation text, `VkResult`
    values, and in strict mode an InputBox's default and returned value.
    `dump_uia_tree(show='lengths')` keeps button, menu and header captions
    readable, and a caption can name a record.
13. **Dialog text in paths mode.** In strict mode a script's own message box
    and a `VkAlert` go out as their length only. In paths mode the text is
    sent (file names masked): `read_module_status`'s diagnostic depends on
    it. Withholding it there, or sending length only, is the owner's call.
14. **Known costs of the list-free rules** (in the privacy guide too): a
    client folder typed all in lowercase leaves its Capitalised spelling in
    prose; a one-word client name that is also an everyday word stays where
    it stands alone; a status name holding a status verb (`Found Objects
    Ltd.pdf`) keeps only the part after the verb masked, and words before a
    name that are not verbs are taken into the token (`Saved 3 files to
    Smith Jane.pdf` becomes `Saved <file#..>.pdf`); an extension starting
    with a digit (`.7z`) is not caught; a title using another separator
    (`Smith John | Portal`) is sent as is unless the name was masked
    elsewhere in the reply; a dotted name ending in a program extension
    (`smith.jane.ahk`) keeps `.jane`; and the path pass over-masks a key
    that follows an unquoted path with a space before it
    (`sheet=%TEMP%\x.csv out="C:\..."` takes ` out=` into the file's token).

**Smaller gaps:**

15. **Commit the new files before building the installer**: `lib\Excel.ahk`
    (on the must list), `templates\web-table-body.ahk`,
    `docs\architecture\excel.md`, and the three new suites with their
    targets (`tests\excel-selftest.ahk`, `tests\theme-selftest.ahk`,
    `tests\ai-selftest.ahk`), with the files item 1 of 2026-11-27 lists.
16. **The tool list is close to its cap**: 33,868 of 34,100 characters after
    this build (it was 31,383). The next parameter has to replace text.
17. **Home does not know about the new store.** Home's delete (the AHK
    `Delete*Artifacts` path) removes the saved versions and a draft but
    keeps no copy in `logs\deleted\`; Home has no way to switch a draft in;
    no tool restores a kept copy (by hand, from `restore.json`).
18. **The watchdog.** The restart line does not name the last hotkey
    dispatched (the master would have to stamp every dispatch, which changes
    generated launchers). A hung master (still running, not heartbeating) is
    restarted over, not ended first. The watchdog's handle on the master
    lives in memory, so a watchdog restarted between a crash and its
    detection says "exit code unknown". `read_log` no longer folds restart
    lines, since each now carries its own cause.
19. **Runs.** `press_hotkey` leaves no run record. `stop_job` on a run that
    IS Home or New Automation (started with `run_automation`) still ends it;
    only Workflow Studio, the master and the launcher are refused as the run
    itself. A draft has no saved versions of its own (only the live body is
    versioned). A change that is rolled back after its version pushed the
    store past 10 cannot bring the dropped oldest version back. A delete of
    a macro, workflow or AI action that fails only at its activity-log line
    is undone with the "one of its files couldn't be moved" sentence, which
    is not the real reason.
    `not_run_since_edit` is on the listing and `read_module_status`, not on
    `read_hotkey_module`. The lint works on text inside functions and hotkey
    blocks only; top-level name clashes stay with the load check.
20. **`lib\Excel.ahk` reads; it does not write.** Table writes that keep the
    undo warning in view, and re-checking a row before writing it, were left
    out of this first version.
21. **Reading a window.** After a miss in a browser, the check for "no page
    in the tree yet" runs at most once per window per 2 s, also for a caller
    that asked for no reason (AutoHotkey can't tell an omitted `&why` from a
    fresh variable, and the find signatures are pinned). When a filtered
    dump lists nothing past `start_line`, the note can't tell "fewer than N
    matches" from "none": the probe sends no match count.

### 2026-11-27 — Claude in one click, a lighter MCP server

What shipped: `docs\CHANGELOG.md`, 2026-11-27. Left open:

1. **Commit the new files before building the installer.**
   `lib\ClaudeConnect.ahk`, `mcp\guides.py` and `mcp\constraints.txt` are on
   `build\Build-Installer.ps1`'s must list, and the build stages only files
   git tracks, so it stops until they are added (with
   `tests\claudeconnect-selftest.ahk` and `tests\claudeconnect-target.ahk`).
   `test_build_must_list` prints a NOTE until then. An installed Home without
   `lib\ClaudeConnect.ahk` would not load.
2. **The reload lock waits without a bound** (`_RELOAD_LOCK`, the
   `@_serialized` tools). A timeout would turn a queued change into a
   refusal, and one normal reload (up to a 20 s load check plus
   `LAUNCHER_WAIT_S` = 30 s) can already exceed `max_wait_s()`, so a bound
   needs a design, not a number.
3. **`stop_module` can run past the wait cap**: its process scans use the
   30 s deciding bound while it keeps only 5 s for them
   (`STOP_SCAN_RESERVE_S`). Normal scans take about 1.2 s; a hung one pushes
   the call past `max_wait_s()`.
4. **`settings.ini` folding leftovers** (`ClaudeConnectIniFold`). It drops
   keys that appear only in a later `[MCP]` section (and a later-only
   non-privacy `[Privacy]` key) instead of commenting them out; it dedupes
   MaskRoots folders by text only (`D:\X` and `D:\X\` both stay; the server
   dedupes them); it skips an ANSI file with non-ASCII text and big-endian
   UTF-16; a folder list changed by a fold isn't re-checked before the save.
   A UTF-8-with-BOM file holding bytes that aren't text masks at strict
   until it is fixed (the note says why).
5. **A token in a step's path field is accepted and saved as the real
   path** (`_expand_step_paths`; `create_launch_macro(opens=)` the same), so
   `read_workflow` / `read_macro_source` show the name in clear later. The
   privacy guide tells Claude never to do this; refusing tokens there would
   enforce it, but changes what `create_workflow` accepts. Belongs with the
   2026-11-10 item "Mask path fields in `read_workflow`".
6. **Lenient reads that feed a write.** `read_workflow` reads a steps file
   leniently, so a damaged one shows U+FFFD and a read → `create_workflow`
   round trip saves it: either `create_workflow` refuses U+FFFD or
   `read_workflow` reads strictly. `update_macro` / `update_hotkey_module`
   read the current file leniently for `expected_sha256` / `against=`, so a
   concurrent change confined to undecodable bytes isn't noticed.
7. **Connect Claude dialog (`lib\ClaudeConnect.ahk`):**
   - A setup still running when the dialog or Home closes finishes, but
     leaves `%TEMP%\vk-connect-<pid>-<n>.out` / `.err` behind.
   - Connect is the Default button, so Enter in the wait or folders box
     starts Connect, not Save Settings.
   - Not tested: the real setup command's quoting, the 20-minute kill, the
     path where a program can't start, a real Open Log (Notepad), the Add
     Folder picker, and the save read-back mismatch. Home's seven-button row
     (760 px) was measured, never seen on screen.
   - The dialog is 673 of the allowed 680 logical px high: a new row needs a
     matching cut.
   - While the log is open the dialog finds Notepad by the title
     `mcp-setup.log`; another editor means always-on-top comes back only
     after 10 s.
8. **Setup (`mcp\Setup-MCP.bat`, `build\Install-VoiceKit.cmd`):**
    - Python from the Microsoft Store is not looked for (it can't be tested
      on the development PC).
    - Python 3.15 and ARM64 were only dry-run resolved; the
      `python_version < "3.15"` pin marker is untested on a real 3.15 (the
      retry without pins covers it if wrong).
    - Taking the lock starts one or two PowerShell processes (the owner
      file, the staleness check), about 0.5-1 s per setup or refresh; when
      PowerShell fails, no owner file is written and the 25-minute age rule
      applies.
    - A pip failure's cause is a match on pip's English messages.
    - `test_setup_mcp_quiet_exit_codes` now takes 75 to 165 s (was about
      47 s), close enough to its 240 s limit to watch.
    - No test runs the real `Setup-MCP.bat` or a real connect (a temp copy
      with a stub `connect_claude.py` stands in).
9. **Name lookup leftovers.** A `module` step's name (`module_step_target`
    / `WfModuleResolve`, a mirrored pair) ignores a leading "open " on both
    sides of the phrase compare instead of following the read/run tools'
    rule (fall back only when the name as given is nothing). A workflow
    named like one of VoiceKit's tools, deleted without `type`, is refused
    as ambiguous (deliberate). The changing tools never take the "open "
    fallback, so a caller that passes the spoken form gets a refusal naming
    the name to pass and must call again.
    **Files put there by hand whose names differ only by a space**
    (`macros\Zq 2.ahk` beside `Zq2.ahk`; VoiceKit itself never saves a
    space or punctuation in a file name): while both exist each name
    reaches its own file, but once `Zq 2` is deleted a retried delete or
    update of 'Zq 2' acts on `Zq2`, a create given 'Zq 2' can replace `Zq2`
    of another kind, and `stop_module` / `read_module_status` for a running
    body whose base holds a space can answer for the twin. A leftover body
    file with a space or punctuation in its name is not seen by delete. The
    punctuated case (`Zq!` beside `Zq`) is refused; after `Zq!` is gone the
    refusal's "Call again with 'Zq'" names the twin. Two such files also
    list under one name. The code before 2026-11-27 did the same or worse
    in each of these.
    Smaller: `update_macro` and the creates save under the caller's
    letter case (`Zq2.ahk` becomes `ZQ2.ahk` for 'Z q2'); an update retried
    with the same text overwrites the one backup of the version before;
    `hotkeys\_index.ahk` is left without a final line end after a create,
    so a line added by hand runs onto the last `#Include`.
10. **Reply leftovers.** `list_automations`' snippet `expansion_preview`
    shows the stored encoded form (there is no Python mirror of
    `SnipDecode`). `update_ai_prompt` of a prompt over 3,000 characters
    neither returns nor banks the old one, so there is no undo unless it was
    read first. `read_module_status` / `list_running` carry both `name` and
    `base`. `list_processes(name='python')` still shows long command lines
    on VoiceKit's own rows (the server's). Small echoes and empty fields
    remain: `read_workflow`'s `secret_inputs: []`, `read_module_status`'s `pids: []` / `status: null`,
    `stop_job`'s `killed: []`, `run_process`'s `exe`, the batch dry run's
    `name` / `dry_run`. `LOG_FILES`' descriptions in `mcp\voicekit_writer.py`
    are no longer sent anywhere.
11. **fastmcp internals to check on an upgrade.** `_drop_listed_meta` relies
    on `Tool.to_mcp_tool` honouring a `_meta` override (true in 3.4.4;
    `test_tool_list_stays_small` notices if the meta comes back);
    `_NoArgValues` rewrites only fastmcp's "Invalid arguments for tool"
    records, the only ones carrying values today; the cancel patch reaches
    into `mcp.shared.session`.
12. **Small test gaps.** `press_hotkey`'s "Couldn't tell whether VoiceKit is
    running" refusal has no test. The orphan-job sweep still compares the
    wall clock with `started_epoch` (only for jobs whose server is gone).
13. **Left open by the final verification.**
    - A `waitfile` pattern with no wildcard (`pdf`, blank folder) is accepted
      silently and waits for a file named exactly that; a pattern given with
      a folder must already hold `*` or `?`. Fix it in `WfFileStepProblem`
      and its mirror `file_step_problem` together.
    - A load error in a hotkey body names the line in the generated file
      (the header comes first), not the line of the `ahk_body` sent.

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
   (lazy; since 2026-11-27 an update refreshes an existing `mcp\.venv`'s
   packages, and Connect Claude installs them; see `docs\CHANGELOG.md`).
   Still open from it: rows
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
   the design's `privacy-terms.txt` idea). (The mode, the folders to mask
   and the wait limit are set in Home → Connect Claude since 2026-11-27.)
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
