# VoiceKit changelog

What shipped, newest first — moved here from `docs\backlog.md` on 2026-09-30
so the backlog can lead with what is still open. Each entry keeps the
what-happened / why / what-shipped record it was written with; file pointers
were accurate when written (check `CLAUDE.md` and the code for the current
names).

---

### 2026-12-23 — Feedback from three working sessions (unreleased)

Three long sessions built and ran automations over the MCP (two launch
macros against a web page and a workbook, one hotkey module that writes a
workbook, and a platform review) and wrote down what got in the way. This is
what was built from those notes; what was held back is in `docs\backlog.md`,
2026-12-23.

**What you notice first:**

- **A run Claude starts can be followed and stopped.** Every run started
  over the MCP leaves a record. A run that has not finished when the call
  returns gives a `job_id`; `read_job(job_id)` shows how far it got (the
  script's `VkStatus` line), the messages it raised with `VkAlert`, and any
  dialog it is waiting on (a workflow's popup text stays on this PC).
  A finished run's reply carries its last status line too.
  `stop_job(job_id)` asks the run to close, then ends it and the AutoHotkey
  scripts that belong to it. Everything else the run started is left running
  and listed with the reason: any other program, Workflow Studio, the
  resident VoiceKit with its launcher and watchdog, VoiceKit's own windows
  (Home, New Automation, Sort Files, Split Pages), another run's script, and
  any script it can't identify for certain from its command line. What
  those started is not touched either, and a stop never says `stopped`
  while the run's process is alive. `list_running` lists these runs. `read_job()` with no id is a short
  list, newest first: name, kind, state and start time only.
- **Test runs and snippets in the background.**
  `run_automation(test=True or dry_run=True, background=True)` and
  `run_ahk_snippet(background=True)` return a `job_id` at once and
  `read_job` gives the usual report when they end, so a long suite no longer
  has to be cut into calls that fit the wait cap. The PC is kept from going
  to sleep on its own while a background job's main process runs. A job
  read in the instant it ends says `exiting` rather than guessing its
  result.
- **Three helpers for a script's messages** (`lib\_Common.ahk`):
  `VkStatus("Page 3 of 7")` reports progress; `VkAlert(text)` shows a box on
  a voice run and, on a run Claude started, records the message and answers
  the box's default button instead (a box there would take the focus and the
  next keystroke); `VkFinish(text)` ends a run with a final message and
  frees a hotkey at once — a `MsgBox` at the end of a body used to hold the
  key until someone clicked it. `VkFinish` ends the script on the spot, so
  call it last, outside any `try`: a `finally` around it does not run. New
  hotkey bodies end their placeholder this way.
- **Changes keep what they replace.** Every change to a macro or hotkey
  module saves the replaced file as a version before the new one goes live
  (if that save fails, nothing changes); the last 10 are kept, each content
  once, under `logs\macro-backups\<Base>\` and `logs\module-backups\<Base>\`.
  `read_macro_source` / `read_hotkey_module(version='list')` lists them,
  `version='previous'` or an id reads one, and `update_macro` /
  `update_hotkey_module(restore=...)` puts one back (keeping what that
  replaces). An edit's reply no longer carries an undo block: the undo is
  `restore='previous'`. A module's version remembers whether it was the
  isolated body or the in-process module file, and is restored only into
  that kind of file. Reading a version changes no file.
- **Try a module change before a key runs it.** `draft=True` on the module
  create / edit / update tools writes `hotkeys\bodies\<Base>.draft.ahk`
  after the usual load check. No key press runs a draft; test runs, dry runs
  and `run_ahk_snippet(include_module=)` do. `enable_module(name)` switches
  it in (load-checked, the old body kept as a version); `discard=True`
  throws it away. A module created as a draft gets its key at once with a
  placeholder that says it isn't switched on yet, and a workflow's `module`
  step fails on that placeholder (exit code 4) rather than carrying on.
  Replacing a module as in-process while it has a draft is refused: switch
  the draft in or discard it first.
- **Deletes keep a copy.** `delete_automation` moves the code files into
  `logs\deleted\<stamp>-<Base>\` with a `restore.json` (original paths, the
  index and bridge-map lines) for 30 days, and removes everything it says or
  nothing: a file another program holds open refuses the delete with
  everything put back. Data files (input and results sheets, journals) are
  deleted as before. `[MCP] ConfirmDeletes=1` in `logs\settings.ini` makes
  it say what would go and delete only with `confirm=True`; the default is
  unchanged. The setting is read like the privacy settings: a file that
  can't be read, or says yes anywhere, counts as on.
- **Privacy masking is less clumsy and covers more.** It no longer rewrites
  ordinary text: an argument key in front of a path (`sheet=%TEMP%\...`)
  stays, VoiceKit's own temp files and your automations' own names stay
  readable, and everyday words used as folder names (`out`, `index`) are not
  masked on their own. And it now masks file names that appear outside a
  path: in a hotkey body's status line, in log lines, in dialog and alert
  text (whatever punctuation follows the name), the document part of a
  window title (`<file#..> - Excel`; the masked title still finds the window
  when passed back) and the page title at the top of a page dump. In strict mode a
  script's message box or `VkAlert` goes out as its length only.
  `server_info` says what the current mode does not mask.
- **The watchdog says why.** A restart line in `logs\errors.log` now carries
  the heartbeat's age, the master's uptime, its exit code in plain words
  (`0xC0000005 = an access violation`, `still running but not
  heartbeating`), whether a reload had just been started, and what became of
  the previous restart. It no longer restarts VoiceKit a second time while
  the first restart's launcher is still load-checking (the "second restart
  21 seconds later"), and it enters safe mode after three restarts in a row
  with no master that stayed up 60 s, however slow the launcher is.
- **Dark mode reads properly.** Check box and option button captions are
  light on dark windows (they could be black), and a drop-down's text box
  and list are dark instead of white.

**Reading a window (UI Automation):**

- **A browser dump starts at the page.** `dump_uia_tree` leaves the
  browser's own tabs, toolbars and bookmarks out unless
  `include_browser_ui=True`, and when the page is not in the tree yet it
  says so with the two known causes (Chromium publishes a page's tree only
  after something asks; a covered or minimised window is treated like a
  background tab) instead of returning a complete-looking walk of the
  toolbar. A window-level find that times out in a browser says the same.
- **Dump options**: `named_only` drops nameless layout panes,
  `control_types` lists chosen types, `start_line` continues a dump cut at
  `max_lines` (the reply's `next_line` says where), `show='values'` adds
  each element's value and `show='lengths'` shows the structure with content
  replaced by its length: only a program's own captions stay readable
  (buttons, menus, check boxes, headers), while the window title, tab
  titles, input labels and every value print as `[N chars]`, and
  `name_filter` / `root_name` are refused with it. A password box never
  shows its value; none of them changes the walk or its fingerprint. A dump
  of an Excel grid says that cells are named by address and points at
  reading the workbook over COM. The probe now budgets its own time, so a
  slow page gives a cut dump that says so instead of a timeout.
- **New library helpers**: `UiaFindAncestorOfType`, `UiaFindRegex` /
  `UiaFindAllRegex` (they say when a look checked only the first N of M
  elements, at its node budget or its time limit, rather than report a
  plain miss), `UiaPageDocument` / `UiaIsWebBrowser`, more
  control-type constants, `retryMs` on `UiaClickEl` and the helpers built on
  it (the fixed reason prefixes stay first), and `BrowserOpenWindow` /
  `BrowserWindows`. A script's own progress ToolTip no longer blocks its own
  click. A click on a browser's pop-up menu is still refused, but the reason
  now says why and points at the keyboard or `UiaInvoke`.
- **`templates\web-table-body.ahk`** (`read_reference('web-table')`): a
  worked body that reads a paginated table in place, resumes after a stop
  without saving a row twice, and keeps two identical rows as two rows. Its
  guesses about how a browser exposes rows and cells are in one block marked
  to confirm with `dump_uia_tree` first.

**Writing automations:**

- **`lib\Excel.ahk`** (`read_reference('excel')`), for scripts that work with
  Excel: attach to the running Excel and pick a workbook by file name (a
  synced workbook's full name is a web address), retry while Excel is busy
  and explain its error codes in plain words, read a range or table into
  rows in one call (an error cell reads as Excel's own text), find columns by
  header, and — for tests — start a hidden Excel of its own on a made-up
  workbook under `%TEMP%` and always quit it. It never touches an Excel it
  cannot prove it started: it holds the process it started by a handle, not
  by its id.
- **Big files in parts.** `part='outline'`, `'N-M'`, `'find:<text>'`, a
  function's name or `'fn:<name>'` on the two read tools (a part is capped
  at 20,000 characters and says what it cut); the hash is still the whole
  file's, so `expected_sha256` works on the edit that follows.
- **`list_automations(kind=, name_contains=)`** (a name typed as its file
  stem, `InvoiceScrape`, finds `Invoice Scrape`), and a miss names the
  closest existing names. A body changed since its last real press is marked
  `not_run_since_edit`; `read_module_status` shows the last real run.
- **`read_reference`**: `brief=True` (one line per function: signature and
  what it returns; the UIA reference is about 17 K characters that way
  instead of 79 K), `'common'` (the `lib\_Common.ahk` helpers meant for
  automations), `'excel'`, `'web-table'`, and `'instructions'` (the session
  instructions, for a client whose bridge dropped them). Library references
  no longer list private helpers. `brief=True` with `find=` on a guide gives
  each matching heading with its first matching line.
- **Warnings for traps a reading can spot.** The create / update / edit
  tools return `warnings` — advice, never a refusal — for a variable that
  hides a function its own function calls (`gui := Gui()`), one variable
  written in two casings, and `base:` given a variable, inside functions and
  hotkey blocks. A load error from
  `m["a"] ?? 0` now explains itself.
- **`run_ahk_snippet(include_module=)` takes a macro too**, its report is
  shorter, and `Out(e)` on a caught error prints its type, message, line and
  stack. An uncaught error raised inside the included file also names the
  snippet line that called it.
- **`VkDryRun("what would happen")`** puts that sentence into a dry run's
  list of actions; **`VkFixtureDir()`** makes a fresh test folder under
  `%TEMP%\VoiceKit-fixtures` in long-path form.
- **The activity log reads as what happened**: `macro |` (was `launch |`,
  which read as "it was launched"), `deleted macro |`, `hotkey edited |`,
  and old -> new hashes on every code change. A reload Claude starts is
  stamped the way a local one is.
- **AI capture and the recorder** no longer take the taskbar on a second
  monitor, or the newer Windows shell pop-ups, for the app to act on.

**Checked before it was called done:** every area was reviewed by a second,
independent pass that tried to break it, and what that found was fixed —
among others, a stop that would have ended Workflow Studio when the stopped
run had started it, names that the new masking rules let through
(`Smith, Jane.pdf`, a name before `=`, a one-word name in another case), a
previous version saved after the swap instead of before, a delete that
could stop halfway, a `lengths` dump that still printed the window title,
and a watchdog that could have restarted forever behind a slow launcher.
A last pass re-checked those fixes one by one and found fourteen smaller
gaps, fixed as well — among them a stop that could not identify Workflow
Studio when it had been started with an unquoted program path, four more
shapes of file name the masking let through (`smith.jane.pdf`, a name
inside curly quotes), and an `ExcelQuit` that went by process id alone.

**Not confirmed on a live browser or a live Excel** (no test may drive the
user's own): which Document a real Chrome, Edge or Firefox window exposes as
the page; how Chromium exposes table rows and cells; real window-title
shapes; `ExcelAttach` and `ExcelState` against a running Excel. These are
listed in the backlog.

---

### 2026-11-27 — Claude in one click, a lighter MCP server (unreleased)

Connecting Claude to VoiceKit no longer means running a batch file and
editing a JSON config, and the MCP server costs Claude far less of its
context: a smaller tool list, the detail in guides it reads when it needs
them, and replies that carry each fact once.

**What you notice first:**

- **Connect Claude.** A new **Connect Claude** button in the home window
  (and a **Connect Claude** item in the tray menu, which opens the home
  window with the dialog up) connects Claude Desktop and Claude Code with no
  file to edit. Three status lines say where things stand (*VoiceKit server:
  Ready / Not ready / Not set up yet / Couldn't be checked*; *Claude
  Desktop* and *Claude Code: Connected / Not connected / Connected to another
  copy of VoiceKit / Not installed*), and a note under them always ends with
  what to click next. **Connect** sets the server up first when it isn't
  (Python environment, packages, a self-check) and then connects;
  **Disconnect** asks first and removes only the entries that point at this
  copy; **Test Connection** starts the server the way Claude does and says
  *Working — N tools ready.* Every program runs hidden, so the window keeps
  answering voice and clicks; a click made while a step runs is kept and
  runs next (*One moment — the last step is still running. Connecting
  next…*). When Claude Desktop must restart to see the change, it says to
  quit it from its tray icon, because closing the window is not enough.
- **The server's settings in the same dialog**, no `settings.ini` editing:
  *Hide file and folder names from Claude* (**Yes (recommended)** = paths,
  **Yes, and ID numbers too** = strict, **No** = off), *Also hide names
  inside these folders* (with **Add Folder**), and *Longest wait for one
  request (seconds)* (5 to 230, normally 50). **Save Settings** writes only
  what you changed, reads it back, and says so if the file reads back
  differently. Changes apply to Claude's next request. A `settings.ini`
  saved as UTF-8 is converted to the UTF-16 file Windows' own settings calls
  edit in place, crash-safely and with every other line kept, so a save never
  adds a second `[Privacy]` section.
- **Setup explains itself.** `mcp\Setup-MCP.bat quiet` (what the dialog
  runs) writes everything to `logs\mcp-setup.log` and ends with one exit
  code the dialog turns into a sentence and, where it helps, an **Install
  Python** or **Open Log** button: 0 connected, 10 no Python 3.10 or newer,
  11 the Python environment couldn't be made, 12 the packages couldn't be
  installed (the log's *Likely cause:* line says locked by Claude Desktop,
  network, this Python, or other), 13 the server failed its self-check, 14
  no Claude app found, 15 a Claude app was found but connecting failed, 16
  another setup is already running. A broken `.venv` is rebuilt; a working
  one is used without hunting for Python; Python is also looked for where
  the per-user installers and the py launcher put it. After **Install
  Python** the dialog waits for that window to close, checks again by itself
  and says what changed; programs it starts get the PATH Windows has now, so
  a Python or `claude` installed after VoiceKit started is found.
- **`mcp\connect_claude.py`** does the connecting for both apps:
  `--status`, `--connect`, `--remove`, `--check`, each with `--json` (exactly
  one JSON line on every path, `--help` and a wrong argument included).
  Claude Code is registered with `--scope user`. Another copy's `voicekit`
  entry is replaced and the message says where it pointed; a Claude Desktop
  installed but never opened gets its config; the config is re-read just
  before it is replaced, so a change Claude made meanwhile is kept; backups
  are one per distinct content, the newest three kept. `--status` reads the
  environment from disk: about 0.2 s, was about 2.7 s.
- **Install, update and uninstall.** The installer's last lines say to open
  VoiceKit and click Connect Claude. An update refreshes an existing
  `mcp\.venv`'s packages and says to restart Claude Desktop only when Claude
  Desktop is running this copy's server and something changed. Uninstall
  disconnects Claude before it deletes the folder (with any Python 3 when the
  folder's own can't run), and says how to remove the entry by hand when
  nothing can.
- **Package versions.** `mcp\requirements.txt` now needs fastmcp 3.4 or newer
  below 4 (fastmcp 3 runs the server's tools on worker threads, which
  cancelling a call and answering two calls at once need; fastmcp 2 doesn't)
  and mcp 1.28 up to 1.30. The new `mcp\constraints.txt` pins the tested fastmcp,
  mcp, pydantic and openpyxl; when those can't be installed on a Python,
  setup tries once more without the pins.

**What Claude notices:**

- **A tool list about a third the size**: 95,109 → 36,432 characters
  (about 24K → 9K tokens, measured the same way for both) for the 37 tools. Descriptions keep the first-call
  safety facts (test runs aren't a sandbox, loops only when asked, passwords
  never in a batch, never delete-and-recreate a hotkey module) and point at
  guides for the rest. No output schemas, no empty `_meta`, every tool
  annotated (read-only, destructive, idempotent); `reveal` is deliberately
  not marked read-only, so a client keeps asking before it runs. The session
  instructions went from 3,987 to 2,702 characters.
- **Guides on demand.** `read_reference` serves six guides —
  `workflow-steps`, `testing`, `batch`, `modules`, `privacy`, `processes`
  (`mcp\guides.py`) — next to the examples and library references, and takes
  `find=`: the matching functions of a library (`find='UiaClickEl'` is 2,439
  characters of the 69,070-character `uia` reference, without repeating the
  rules preamble) or the matching sections of a guide. Every catalogue entry
  and reply carries `kind` and `chars`.
- **Replies that say each thing once**: text only (no second structured
  copy), no echoed input, no empty fields, and VoiceKit's health only on
  `server_info` and `list_automations` or when something is wrong. Measured:
  `list_automations` on a real install 5,782 → 2,215 characters;
  `list_processes()` 78,708 → 3,445 (only VoiceKit's own processes listed,
  the rest counted); `get_bridge_map` 1,400 → 530; `create_workflow` 488 →
  53; `read_log('errors')` 5,682 → 1,963; a failing workflow test run 1,442
  → 832.
- **Workflows round-trip.** `read_workflow` returns steps in
  `create_workflow`'s own fields, so Claude can change one step and send them
  all back; `create_workflow` returns the workflow's `inputs`.
- **Names that resolve, and never to the wrong automation.** The read and
  run tools take "open X" (or "open loop X" for a workflow's loop) as X when
  nothing of any kind is named "open X", and the reply names what they
  found. A tool that changes or deletes something takes only the name as
  `list_automations` shows it: given "open X" when only X exists, it changes
  nothing and says to call again with "X", so a retried or stale name can
  never land on another automation. A create given a lowercase "open X"
  makes X only when X is new (and says so in `name_note`, which also appears
  whenever the saved name differs from the one asked for); when X exists it
  says to pass "X" to replace it. Of two files whose names differ only by
  punctuation (Web-Scrape and WebScrape), the one named exactly wins. A name
  that isn't found gets up to three close names of the same kind (*Did you
  mean 'Write Email'?*); nothing acts on a guess. `delete_automation` no
  longer needs `type`: it deletes the one automation the name can mean and
  refuses, listing them, when more than one could be meant;
  `type='ai_action'` refuses a macro that isn't an AI action.
- **A batch preview.** `run_workflow_batch(rows=..., dry_run=True)` checks
  the rows as a launch would (every input answered, no password) and
  launches nothing; `run_automation(dry_run=True)` on a workflow with inputs
  points there instead of at a real batch.
- **Plainer errors.** A bad argument gets one sentence built from the tool's
  own parameters (*read_reference was given an unknown parameter. It takes:
  name, find.*), naming the closest parameter when one is close (*Did you
  mean preview_rows?*), never the value or key sent; a list given as a string shows the
  list form; an unknown step type lists all 26. A step type, condition or
  position in the wrong case is accepted. Each step type refuses the fields
  it doesn't use, by name. Only a missing AutoHotkey mentions AutoHotkey; a
  file error names the file. Other refusals made plain: an empty snippet
  expansion and an `ensure_python_env` name it would have had to change. An
  edit whose load check fails after it dropped an `#Include` while still
  calling a function from it gets one more sentence naming the line to put
  back.
- **The server starts quiet and offline**: no update check, no banner, and
  its own log at `logs\mcp-server.log` (start line, startup problems,
  uncaught tool errors; it may hold unmasked paths and never ships).

**Safety and robustness:**

- **The privacy setting can't read weaker than you chose.** Mode is the
  strictest value written anywhere in `[Privacy]`; an unknown word reads as
  strict; values in quotes are read as the Windows settings calls read them;
  a file that can't be read just now is retried, then read as the last good
  settings or as strict, and never kept as a good read; a damaged,
  half-written or unreadable file never grants the blanket unmask, even when
  the last good read did, and costs one retry cycle, not one per call. A
  settings.ini saved by Notepad (no final line end) with no `[Privacy]`
  section reads as the default. Until now one junk line could
  turn `strict` into `paths`.
- **A process scan that fails is never read as "not running."** Pressing a
  hotkey, starting a loop or batch, stopping a module, opening Workflow
  Studio and test-running a module body refuse with a plain sentence
  instead; `health()`'s `master_running` reads null.
- **Argument values are never logged**: fastmcp's "Invalid arguments" log
  line keeps only the tool name.
- **Setup retries** once without the version pins, refuses to run twice at
  once (`logs\mcp-setup.lock`), and quotes every path, so a folder with a
  space or an `&` works.
- Also: a create whose Start Menu shortcut fails is undone and says so;
  PowerShell calls are bounded at 30 s with no window; a file VoiceKit reads
  and writes back (the index, the bridge map, Snippets, an edited macro or
  module) is refused, unchanged, when it holds bytes that aren't text;
  reading never fails on a bad byte elsewhere; a background job's lifetime
  holds after the server restarts, and only its own processes are ended;
  `server_info` tells servers that belong to a running Claude from orphaned
  ones, reports `ahk_found` and install `problems`, names the hotkey modules
  VoiceKit doesn't load, and says each field once.

**Removed, renamed or changed — for anyone scripting against the server:**

- Every reply: no `structuredContent`; the health block only on `server_info`
  / `list_automations`, else a slim block when something is wrong.
- Arguments: null for an optional, non-true/false parameter means left out;
  null for a true/false parameter is refused.
- `read_workflow`: steps in `create_workflow`'s fields, not `type/a/b/c` (a
  line that can't be expressed comes back with `raw: true` and `steps_note`);
  a password ask's stored suggestion is left out.
- Reads report names as spelled on disk (`AskAI`, not `AskAi`); `base` only
  when it differs from the name without spaces.
- `list_automations`: no `file`; `base` / `voice_phrase` only when they
  differ; the loop phrase once, in a top-level note; hotkey modules may carry
  `not_loaded` / `unregistered` (so does `read_hotkey_module`).
- Creates: no `type`, `phrase`, `file`, `shortcut`, paths or fixed notes;
  `create_workflow` also loses `steps_file`, `stub`, `loop_shortcut`,
  `step_count`, `loop_voice_phrase` and gains `inputs` (+ `secret_inputs`);
  `create_hotkey_module` loses `body_file`, `isolated`, and has `replaced`
  only on a replace and `voice_pairing` (four steps) only when new.
- Edits and updates: only the new hash plus the previous one (updates) or an
  undo — `undo_edits` for a small batch, else `undo` pointing at
  `read_*(previous=True)`; gone are `updated`, `edited`, `edits_applied`,
  the lengths, first lines and backup paths. `read_macro_source` loses
  `description`; `read_ai_prompt` loses `phrase` and `prompt_file`;
  `update_ai_prompt` returns `previous_prompt_length` instead of the old
  prompt above 3,000 characters.
- Reloads: `reload_status` only (its sentence in `note` when it is news); no
  `reloaded` / `reload_note`.
- `delete_automation`: `type` optional; `removed` lists relative names
  (`Start Menu: X.lnk`).
- `read_log`: `tail` 20 (was 50, max 500, at least 1), repeated lines
  folded; no `file` / `description`.
- `dump_uia_tree`: `max_lines` 150 (was 300); one space of indent per level.
- `list_processes`: without `name=` only VoiceKit's own processes, the rest
  counted in `others_not_listed`; `max_rows` 50 (was 200); command lines only
  on VoiceKit's rows unless `include_command_line` is given; `truncated`
  became a sentence in `note`.
- `read_workflow_sheet`: `rows` (50 newest, max 1,000) with `rows_total` /
  `rows_note`; absent `sheet` / `results` left out, not null; empty cells
  left out except in input and password columns.
- Runs: `last_run` loses `run.ok` / `run.log`; trace lines are `HH:MM:SS
  text`, at most 20. Quiet runs lose the `test` echo, empty `killed` /
  `dialogs` / `actions` / `result`, `timed_out: false`, `file` for a
  workflow, and a dialog's `options` / `default`.
- `run_workflow_batch`: a rows dry run is new; a rows launch may carry
  `ignored_keys`; a source launch folds `results_land` into `results_note`.
- `run_process`: empty `stderr` / `killed` left out; a background reply's
  `cwd` left out when it is the job folder. `read_job`'s list loses `folder`
  and its fixed note. `run_ahk_snippet` leaves out an empty `errors`.
  `list_running` has a note only when nothing runs or a body sits on a
  dialog. `ensure_python_env` returns `how_to_use` only when it changed
  something, and refuses an env name instead of cleaning it.
- New: `name_note` (creates), `server_info.ahk_found`, `problems` (health
  and `server_info`), `client` / `client_alive` per running server.

Not done (in `docs\backlog.md`, 2026-11-27): the new files must be added to
git before the installer builds, the server descriptions that still name
removed reply fields, the reload lock's unbounded wait, Microsoft Store
Python, and the smaller items listed there.

---

### 2026-11-11 — Recording made simple, names that replay, Sort Files and the Rename card (unreleased)

The second half of the recording redesign, for people who work by voice: Stop now ends in one review window instead of a raw step list,
downloads made while recording become the file steps of 2026-11-10, a
password typed while recording is never written down, recorded clicks find
the same control again (and never click into a window in front of it), and
two no-recording ways to file documents — Sort Files and the Rename Selected
Files card.

**Behaviour that changed — read this first:**

*Recording*

- **Stop opens Recording Finished.** Stop on the REC bar and Ctrl+Alt+Shift+X
  bring the Studio back with a small window: how many steps, what was tidied
  away (window switches you only passed through, Alt+Tab presses, typing
  corrections, typing split by a pause, pauses at the start or end), notes,
  the words you typed that may change each run (tick them and name them —
  at most six), a name when the workflow has none, and **Save** / **Keep
  Editing** / **Keep every step exactly as recorded**. Save saves at once,
  with no second name prompt; a name you typed is offered again by the next
  Save. Test, Save and closing the Studio still stop without the window, and
  a take that captured nothing shows only the old hint.
- **Save's name rules and Recording Finished's are one rule**, with the same
  plain sentences. One order changed: a new name that matches a workflow
  whose macro is hand-written is refused before the "replace it?" question
  instead of after it. A new name whose "open loop \<name\>" phrase already
  belongs to another automation is refused too (*The phrase "open loop
  \<name\>" is already taken — pick another name.*); a re-save never is.
- **A download made while recording becomes a "Wait for a new file" step**,
  and renaming or moving it in File Explorer becomes Rename / Move steps
  instead of a replay of your File Explorer clicks. When VoiceKit can't tell
  which steps handled the file, it keeps them as recorded and says so. A
  browser's Save As box gets a note; a Downloads folder on a network drive is
  not watched (Recording Finished says so). The time you sat watching a
  download is not replayed after that step: the pause recorded there keeps
  only what came after the file was ready (counted from the last look at the
  Downloads folder that didn't yet see it) and goes when that is too short to
  keep, and Recording Finished says *The time you waited for it is left out —
  that step waits as long as the download takes.* Raw-input recording, and
  *Keep every step exactly as recorded*, do none of this.
- **Typing into a password box is not recorded.** In a box Windows marks as
  a password box the take gets an Ask step named *Password* (*Password 2*
  for a second box) instead of the typing, and every run asks for it masked.
  Pausing, Backspace / arrows / Home / End, Ctrl+A/C/V/X/Y/Z, a paste or an
  AltGr character keep it one question. Clicking inside the same box — or
  its "show password" eye — part-way through no longer makes a second
  question, and a box whose password is shown is still left out when its
  name says it is a password box. A different secret box a page shows in
  the same place afterwards (a PIN or security code on the next page) gets
  its own question. Not recognised (the password IS recorded):
  Remote Desktop / Citrix windows, Java programs, custom-drawn boxes, a
  password manager that types for you, and an app that moves the focus into
  the password box by itself mid-typing.
- **The five recording options moved behind an Options button**, and the
  REC bar no longer lists the keys (Help does). **Record clicks by position
  only** is no longer remembered: it starts unticked every time the Studio
  opens, and a saved "on" is switched off once.
- **Saying "record" or pressing F9 while Recording Finished (or another
  Studio dialog) is up does nothing**, instead of starting a take that would
  be overwritten. Stopping while an Ask or Collect dialog is opening no
  longer leaves that dialog popping up afterwards.
- **A click on a web page records a name from the first click**: recording
  wakes the open browser windows when it starts (and a new one when it first
  comes to the front). A click over something that can't be named usefully
  (a pane, a list's label, the window's title) asks UI Automation once for
  the element's or row's own name, else it is recorded by position.
- **Record My Steps in New Automation starts recording straight away**
  instead of opening Workflow Studio first.
- **Three Add Step labels are shorter** (Wait, Fill, Module), so they fit at
  150 % scaling. Insert Value lists a new built-in, *the Desktop folder*
  (`{{desktop}}`).

*Replaying clicks*

- **A recorded click with a name and a position uses the thing with that
  name at the recorded spot**, or the nearest one when several share the
  name (the run log says so); it lands at the recorded point when the name is
  found there, else at the element's centre.
- **A named click, double-click, right-click or hover never clicks into a
  window in front of the element**, with or without a recorded position:
  another program, VoiceKit's own windows (the Stop Looping bar), a dialog of
  the same program, or a second window of the same program (another File
  Explorer, Chrome or Excel window). The program's own pop-ups (an owned
  dialog, a menu, a drop-down) still count when the thing under the pointer
  has the step's name. Covered, it waits up to 10 s, then stops with
  *Couldn't find anything named "…" in that window.*; only the local popup
  adds "It is on the screen, but another window is in front of it…".
- **A named step never clicks a point off the edge of the screen**; it used
  to click whatever sat at the edge. It waits, then stops; the local popup
  says it is off the edge of the screen.
- **A name that belongs to a whole window, panel, page, list, table or tree**
  (a window title, or "Chrome Legacy Window" from an old recording) no longer
  counts as found: such a step stops with the message instead of clicking
  whatever is under the spot. Old recordings of a list's label need that
  click re-recorded.
- **When the name can't be found**: the same name under the spot clicks the
  spot (logged *Used the recorded position (same name)*); anything else at
  the spot means the step keeps looking for up to 10 s and then fails. A
  dry run doesn't wait for a covered element — it logs "Another window is in
  front of it. A real run would wait for it to be uncovered." and carries on.
  With nothing in front, a named step clicks exactly as before.

*Files and rename rules*

- **A rename that can never work is refused when the step is written** — in
  the Studio, Draft With AI, the Rename card and Claude Desktop's
  `create_workflow`: an empty `{{ }}` (only spaces or invisible characters
  between the braces) in any file-step field; a new name Windows reserves
  ("The new name isn't a valid file name — Windows reserves that name." —
  `CON`, `lpt1`, `NUL.txt`, `CON.{{Client}}`; `CON{{Client}}`, `console` or
  `COM0` are fine); a new name whose own text is over 255 characters ("The
  new name is too long — Windows allows at most 255 characters in a file
  name."). A tab at either end of a new name is no longer refused (the
  rename trims it).

*Several files and loops*

- **"open \<name\>" with several files selected now runs the workflow once
  per file**, for a workflow that works on one selected file: it hands over
  to the loop, which asks once and then runs it for each file — you no longer
  say "open loop \<name\>" (which still works). The run's record says
  *cancelled* — "Several files are selected - handed over to the loop, which
  asks first and then runs it once for each file." — and the loop's own
  record follows; no popup of its own. If a loop is already running, nothing
  starts: "A loop is already running. Stop it first (the Stop Looping button,
  or Ctrl+Alt+Shift+X), then say: open \<phrase\>". If the selection has
  changed by the time the loop reads it, the loop starts nothing and asks you
  to select the files again. A quiet run, a test or dry run, files passed on
  the command line, the Studio's Test, a workflow that also uses
  `{{selected_files}}`, and zero or one selected file behave as before.

*Passwords everywhere*

- **An input named with "password", "passcode", "passphrase" or the word
  "PIN" is a secret** wherever it comes from: its box is masked, no suggested
  answer is stored (the recorder keeps none, Add Step refuses one, a draft
  drops one), and it is never written to a sheet, the results file, the
  journal, the log or a run record — `(hidden)` appears instead, also in a
  dry run's log. A loop asks for it once, before the first row ("Used for
  every row of \<phrase\>. Not saved anywhere."); a value you put in your own
  inputs sheet is used as it is.

*Sort Files and the editable tools*

- **"open sort files" works on an upgraded install**: VoiceKit makes the
  Sort Files (and Split Pages) Start Menu entry once at its next start, tries
  again later if it couldn't, and never remakes an entry you deleted.
- **An edited Split Pages or Sort Files survives an upgrade**: the new
  version is installed and yours is kept as its previous version
  (`logs\macro-backups\<Name>.prev.ahk`); if that copy can't be saved, the
  upgrade stops before replacing anything.
- **Home describes the tools in a plain sentence** (Sort Files "files the
  documents you select into folders, one click each"), not "runs its steps".
  Sort Files can't be deleted from Home or over the MCP, but its script can
  be opened and changed, like Split Pages.

*Claude Desktop (MCP)*

- **Tool names**: a new workflow, launch macro or AI action can't take the
  name of one of VoiceKit's own tools (whether or not the tool's file is
  there); a hotkey module you named Sort Files can be deleted; deleting a
  workflow named like a tool removes only the workflow.
- **The refusal for a workflow that renames or moves the File Explorer
  selection** now ends with what to do on real files: select them in File
  Explorer and say "open \<name\>". With inputs it no longer suggests a dry
  run; when the workflow also waits for a new file in Downloads it suggests
  only a dry run of the original, or a copy that watches a folder under
  `%TEMP%`. The real-files test refusal tells a workflow with inputs to test
  a copy that watches `%TEMP%` with its inputs turned into set steps.
- **A plain `run_automation` (no `args`) of a workflow on one selected file,
  with several selected**, hands over to the loop like a voice run: the
  loop's question appears on the user's screen, the run records *cancelled*,
  and the reply's `what_happened` says that means handed over, not "the user
  said no". A workflow that renames or moves the selection is still refused
  before anything starts.
- **Passwords never go through Claude's tools.** `create_workflow` refuses
  a suggested answer for a password input; `read_workflow` lists them as
  `secret_inputs` and shows a stored suggestion as `(hidden)`;
  `read_workflow_sheet` shows a filled password cell as `(hidden)` — a
  collected value named like a password too, which stays in the sheet for
  the user only. A batch never takes a password from Claude (a `rows` value
  for one is refused, naming the label and row, before anything runs) or
  from another spreadsheet (its password columns are never read and their
  headers never quoted): the loop asks once on the user's screen before the
  first row, and the reply says so (`asks_on_screen`). A batch from the
  workflow's own inputs sheet uses the passwords the user typed there. A
  workflow whose only input is a password can't be run as a batch. Quiet
  test runs and dry runs show `(hidden)` wherever the password would appear,
  a pasted clipboard excerpt and its length included.
- The descriptions of `run_automation`, `run_workflow_batch`, `press_hotkey`,
  `create_workflow`, `WorkflowStep.seconds` ("Whole seconds") and
  `WorkflowStep.xy` say what is actually allowed.

**New:**

- **Recording Finished** (`lib\RecReview.ahk`, `RecReviewDialog`) and the
  Stop flow in `macros\WorkflowStudio.ahk` (`StopRecording(review)`,
  `RecFinishTake`, `RecStopHint`, `RecPositionNote`, `WorkflowNameProblem`,
  `recPendingName`); take metadata (`recMeta`, `RecPush` / `RecRewrite`).
- **`lib\RecTidy.ahk`** — `RecTidy`, pure: drops Alt+Tab presses a focus step
  covers, folds typing corrections, joins split typing, drops pass-through
  windows, merges pauses, trims edge pauses; one summary sentence.
- **`lib\RecFiles.ahk`** — watches Downloads during a take
  (`RecFilesBegin` / `RecFilesPoll` / `RecFilesFinish`, read-only, polled
  about once a second and every ~10 s after a slow poll) and turns what
  arrived into waitfile / renamefile / movefile steps (`RecFilesApply`);
  the pause after an added wait is counted from when the file was ready
  (`RecFilesTrimPauses`, `readyAfterTick`).
- **Password boxes while recording**: `RecFocusRead` (classic class +
  `ES_PASSWORD` first, UIA's password mark or a password-like name second,
  under `Critical`), `RecPwBegin` / `RecPwStartKind` with the same-box rule
  (`RecPwAfterOk`, `RecPwSameSpot`), `recPwBurst`,
  `RecPwEditKey` / `RecPwStartKey`, `RecPasswordName`; the key observer is
  `InputHook("V L0")` and the Studio runs `KeyHistory(0)`, so no copy of
  typed keys is kept.
- **Secret inputs in the engine** (`lib\Workflow.ahk`): `WfIsSecretInput`,
  `WfHideSecrets` / `wfRunSecrets`, `WfDryRunSafe`; masked boxes in every
  input dialog; `WfLoopFillSecrets` in the loop.
- **The Options dialog** (`OptionsDialog`, `opt*` globals); a shorter Help
  that lists the hotkeys and the password rule with its gaps.
- **Names that replay**: `RecNameUsable` (recorder and Pick element),
  `CaptureTarget` with one UIA lookup at most, browser warm-up
  (`RecWarmAll`, `RecWarmBrowser`); on the engine side `WfFindElementNear`,
  `WfSpotHasName`, the window rule `WfSpotClear` / `WfSpotReach` /
  `WfSpotOffScreen`, and `AccNodesNear` / `AccIsContainer` in `lib\Acc.ahk`.
- **The hand-over**: `WfSelectionHandOver` starts `lib\LoopRunner.ahk
  "<Base>" "" "handover"`; `WfScriptRunning` refuses a second loop;
  `WfLoopHandOverGone` ends a handed-over loop whose files are gone.
- **Rename rules**: `WfEmptyToken` (Python `_empty_token`) and the reserved /
  255-character checks in `WfFileStepProblem` / `file_step_problem`; the
  writer's `_WS` mirrors AutoHotkey's `\s`.
- **Sort Files** (`macros\SortFiles.ahk`, `lib\SortRules.ahk`,
  `lib\pdf_match.py`) — files selected documents one at a time into the
  subfolders of one folder, by voice ("click James"); optional rules in an
  Excel sheet on the file name or the words inside a PDF, Sort All Matches,
  rename as it files, New Folder, Skip, Undo; never replaces, never
  deletes, never makes a missing folder again; a click right after the next
  file (or the folder buttons) appears is ignored, and a click ignored while
  it is still working says "Still working — try that again in a moment."
  An editable tool (`VkEditableTools`), with `ToolShortcutsOnce` for its
  Start Menu entry and an `; About:` line Home shows (`MacroDetail`).
- **New Automation → Rename Selected Files** (`NewRenameFiles`,
  `RenamePatternProblem`, `RenameExample`, `RenameDoneNote`): a one-step
  rename workflow from a pattern with Add Date / Add Old Name / Add a
  Question and a live example, written by `NewWorkflowFiles` — byte for
  byte what `create_workflow` writes (`test_new_workflow_files_match_the_writer`);
  both refuse a new workflow whose "open loop" entry is taken. Seven cards.
- **The build and the installer**: the must-ship list adds the three
  recorder libraries, Sort Files and its helpers and `lib\split_pdf.py`
  (`test_build_must_list` also follows `#Include`s); `Install-VoiceKit.cmd`
  keeps an edited editable tool (`test_installer_keeps_an_edited_tool`).
- **Tests** (new): `studio-stop`, `studio-door`, `studio-recorder`,
  `secret-inputs`, `recfiles`, `rectidy`, `recreview`, `engine-clickspot`
  and `engine-clickspot2`, `engine-clickguard` and `engine-clickguard2`
  (shared setup in `*-shared.ahk`), `engine-handover`,
  `newautomation-cards`, `sortfiles`, `sortrules`; `engine-files`,
  `studio-steps`, `engine-capture`, `dryrun` and `mcp\test_conformance.py`
  follow the new rules. `tests\Run-Tests.ps1` takes a per-suite time limit
  from a `; test-timeout: N` line among a suite's first 12 lines (30-600 s;
  `sortfiles` uses 240).

Not done (in `docs\backlog.md`, 2026-11-11): form filling recorded as
`fill` steps, the gaps where a password is still recorded, the window rule
for the fill step's own click, clicking the visible part of a partly
off-screen element, a Stop Looping bar that steps aside, and the smaller
items listed there.

---

### 2026-11-10 — File steps: wait for a download, rename, move (unreleased)

Recording should handle the paperwork around a download — wait for the
file, give it a proper name, file it into the client's folder — and
"inputs are columns, runs are rows" should hold everywhere. This gives the engine and every authoring surface that
vocabulary; the recorder does not emit these steps yet.

**Behaviour that changed — read this first:**

- **A `{{Name}}` that nothing sets is now an INPUT of the workflow wherever
  it is written** — a Type step, a window or element name, a Set value, a
  file name, a folder — not only in a fill value. A run asks for it up front
  (one box per name, after the Ask questions), it is a column of the inputs
  sheet and of a `run_workflow_batch` row, and `read_workflow` lists it under
  `inputs`. Until now such a name was typed out literally, braces and all,
  with a save-time warning. Three places keep the old behaviour (left as
  written, warned about at save): a `keys` step, a `capture` step's command
  line, and the file box of `renamefile` / `movefile`. **Typing literal
  double braces** needs a small recipe now: a Set step whose value is just
  `{{` (`set|Open|{{|`), then `{{Open}}x}}`, which types `{{x}}` and asks for
  nothing. The old trick `set|Braces|{{x}}` now asks for `x`.
- **A plain "open \<name\>" with several files selected** in File Explorer,
  for a workflow that uses `{{selected_file}}` (and not `{{selected_files}}`),
  still refuses — but now says `N files are selected, and "open <name>" works
  on one file at a time. To run it once for each selected file, say:  open
  loop <name>`. Files dropped on the shortcut (or passed as
  `run_automation(args=...)`) keep the old "Select exactly one file…" text.
  (Replaced on 2026-11-11: a plain run now hands over to the loop; this
  refusal is only the fallback when the hand-over can't happen.)
- **A value in a folder stands for one folder name** (2026-11-10 review).
  `C:\Clients\{{Client}}` with a sheet cell `James\Smith` (or `N/A`) now
  stops the step — *The value {{Client}} holds a "\", which would add a
  folder level here.* — instead of filing into `James\Smith`. A value that is
  the whole folder or its whole first part may still be a path. In a wait
  step's pattern a value holding `*` or `?` is refused too.
- **MCP refuses more runs that would touch real files** (2026-11-10 review):
  a workflow that uses the File Explorer selection and renames or moves files
  is refused by a plain `run_automation` without `args` (not only a test
  run) and by `press_hotkey` on its companion; a test run (not a dry run) of
  a workflow that renames or moves what a wait step finds in Downloads or a
  folder outside `%TEMP%` is refused. `run_workflow_batch(source=…,
  dry_run=True)` of such a workflow is now allowed (it launches nothing).
- **A failure popup under an MCP test run or dry run** (`test=True`,
  `dry_run=True`) shows only the recorded reason and the step as written: no
  resolved detail (folders, a capture's stderr tail, a fill's typed-vs-held)
  and no "with values filled in". The popup is written to the test log in
  those runs, and that log travels; a normal run's popup is unchanged.

**New:**

- **Three step types** (all five lockstep places: engine, Studio, writer,
  server schema, Draft With AI):
  - `waitfile|<name>|<where>|<seconds>` — wait for a NEW, finished file and
    keep its full path as `{{name}}`. `<where>` blank = the Downloads folder;
    `*.pdf` = that pattern there; `C:\Scans` or `C:\Scans\*.pdf` elsewhere.
    New = not in the folder's listing taken when the run started (or changed
    since); finished = no partial name or partial sibling, nobody writing it,
    size and time steady across two polls. Default 120 s, at most 3600.
  - `renamefile|<file>|<new name>|` — the file type is always kept;
    `{{file_name}}` there is the current name.
  - `movefile|<file>|<to folder>|<create>` — a missing folder stops the run
    unless the last field is `create`.
  - Neither ever replaces a file (a clash adds " (2)"), a move between
    drives deletes its copy again when the original can't be removed, and
    when `<file>` is one `{{Name}}` that
    value follows the file to its new place.
- **"open loop \<name\>" runs once per selected file.** With several files
  selected and a workflow that uses `{{selected_file}}` alone: one local
  confirmation (the first five names; default No above 20 files), then one
  pass per file, inputs asked per file (each dialog names its file and starts
  with the previous answers), the bar counting `file i/N`. A failed pass
  stops the rest. For a workflow that renames or moves files, selected
  folders are left out (only folders selected = refused).
- **A value can never redirect a file.** Folders built from values are
  normalised (" Smith" and "Smith." mean the folder "Smith") and refused when
  a part is empty, only dots, holds `/` or another character no folder name
  may have, or is a reserved device name; the file to act on is checked as
  text before the disk is asked. A sheet cell like `..` or `N/A` stops the
  run instead of filing a document elsewhere. A blank or unset value in a
  file step stops it too.
- **New built-in values:** `{{downloads}}`, `{{documents}}`, `{{desktop}}`
  (the real known folders) and `{{date:FORMAT}}` built from YYYY, YY, MMMM,
  MMM, MM, M, DD, D (any case; any other letter leaves it as written).
- **What travels:** a file step's reason in the run record, the log and the
  MCP is fixed wording plus the step as written; the resolved folder or file
  goes to the local popup only.
- **Workflow Studio:** three Action rows (*Wait for a new file (a
  download)*, *Rename a file*, *Move a file to a folder*); the file box
  prefilled with the nearest wait step's name or `{{selected_file}}`; a
  *Create the folder if it's missing* check box; *Browse for Folder...*
  (writing `{{downloads}}` / `{{documents}}` / `{{desktop}}` for a folder in
  one of those); an **Insert Value** drop-down and button for every step that
  takes values, so no one has to say double braces; a save-time line *This
  workflow asks for: … — each time it runs, or from your sheet.*; **Esc stops
  a Studio test**. One authoring check (`WfFileStepProblem`) serves the
  Studio, Draft With AI and — mirrored, compared character for character by
  a conformance test — the MCP writer.
- **Draft With AI** accepts `waitfile` and `renamefile` and refuses
  `movefile` by name (it can't know your folders).
- **MCP:** `create_workflow` takes the three types (`waitfile` with separate
  `folder` and `pattern`); a literal Downloads / Documents / Desktop prefix in
  a file step's path is stored as the built-in; `read_workflow` returns
  `inputs`; `run_workflow_batch`, `run_automation("loop …")` and a test run
  without `args` refuse a workflow that renames or moves the File Explorer
  selection; a dry run logs file steps and changes nothing.
- **Tests:** `tests\engine-files-selftest.ahk` and
  `tests\studio-steps-selftest.ahk` (new); `engine-vars`, `engine-capture`,
  `engine-runlog` and `mcp\test_conformance.py` follow the new rules.

**Review fixes (2026-11-10, before release):** a rename keeps the file's
real long name (a trailing dot or an 8.3 short name no longer loses the
extension or arrives short); a waitfile ignores hidden and system files; a
cross-drive move blocked by a same-named folder numbers " (2)" instead of
failing; a batch over one selected file renames it once per row against a
fresh copy of the selection, not the already-renamed file; a file loop cut
short says how far it got; inputs whose name is only spaces are ignored; a
Downloads/Documents/Desktop kept at a drive root is not shortened to the
built-in. The authoring check refuses stray `{{`/`}}`, a file box that is
not a full file path, a folder with values that starts nowhere, and a line
break in a name — the MCP writer mirrors every rule, now with the engine's
case folding (`StrLower` = `CharLowerBuffW`) and UTF-16 lengths, and checks
a path before shortening it. The server refuses a field a file step doesn't
take, by name. Workflow Studio: Insert Value with no box clicked goes to the
end of the last box; every input of the workflow is listed, plus *a new
value I'll type each time...* which asks for the name; a second Test press
during a test is refused; a re-save's status line is one line; a name only
in a rename/move's file box gets its own save warning. Draft With AI's
movefile refusal reads "Add → Move a file to a folder".

Not done (in `docs\backlog.md`): a plain run handing off to the loop by
itself, `run_workflow_batch(files=[...])`, masking literal folders in
`read_workflow`, an interruptible cross-drive copy, and a voice-clickable
"Stop Waiting".

---

### 2026-11-10 — Easier install, and a first run that doesn't dead-end

A simplicity / user-experience pass with the install path as the first
priority; built on branch `easier-install`.

- **One-line install with no SmartScreen prompt** — `build\install.ps1`
  (Win+R, paste one `irm … | iex` line): downloads the latest release's
  `VoiceKit-Setup.zip` and runs the same `Install-VoiceKit.cmd`. Fetched from
  `master`, so it is live once that branch has it.
- **VoiceKit is in Windows' installed-apps list** — `Install-VoiceKit.cmd`
  writes the per-user `Uninstall\VoiceKit` key (skipped for a `VK_TARGET` test
  install); its Uninstall runs the shipped `Uninstall.bat`.
- **Uninstall now sticks.** `Uninstall.bat` stopped only the process whose
  command line held `VoiceKit.ahk`, by force — not a clean exit, so the
  watchdog (never stopped) restarted VoiceKit about 20 s later. It now stops
  every AutoHotkey process run out of its own folder, removes the apps-list
  entry, and offers (second question, never in a git checkout) to delete the
  folder too.
- **The MCP server works on an installed copy.** `voicekit_writer.AHK_EXE`
  looked only under Program Files, which an installed copy (bundled
  interpreter) doesn't have; it now prefers `AutoHotkey64.exe` beside
  `VoiceKit.ahk`. `VOICEKIT_AHK` still overrides.
- **`mcp\Setup-MCP.bat` finishes the job** — finds Python (`python`, then
  `py -3`; offers winget), reuses an existing `.venv`, and runs the new
  `mcp\connect_claude.py`, which registers the server with Claude Desktop
  (config backed up, other settings kept, invalid JSON left alone) and Claude
  Code (`claude mcp add --scope user`). Already-connected clients are skipped.
- **A tray menu** (`BuildTrayMenu` in `VoiceKit.ahk`): Open VoiceKit (the
  default — double-click), New Automation, Open VoiceKit Folder, Window Spy,
  Reload VoiceKit (through `ReloadMasterNotify`; the stock "Reload Script"
  skipped the preflight), Exit VoiceKit.
- **Welcome window**: says so on a Windows without Voice Access, names the
  tray icon as the no-voice way in, and Finish opens the home window.
- **Plainer words**: the empty-name / reserved-name message, the "no free
  keys" messages, delete confirmations, the first-save message, the AI cards
  ("Optional — needs an AI key"), Home's empty-search and brand-new-install
  status lines; Escape closes the Studio's Add Step and Save dialogs.
- **README**: four overlapping install sections became one.

---

### 2026-10-14 — "Karbon File" feedback (a 1,500-line Chrome body built live over MCP)

An agent spent two days building a hotkey module that files Karbon email
threads (open hidden parts, download attachments, print to PDF, file into a
client folder), with about 40 live edits made while the user kept pressing
the key. It said most of the lost time came from #1, #2 and #4. Twelve items
and three small notes; all built on branch `feedback-karbon-file`.

- **#1 An error dialog in a body killed the hotkey silently.** AutoHotkey's
  error dialog held the process (and its `BodySingleInstance` mutex) open, so
  every later press was refused and the user saw "it's hung". Now, in
  `lib\_Common.ahk`, without regenerating any body (every body calls
  `BodySingleInstance` first, and that is where it identifies itself): an
  uncaught error is logged as before, the body's own `OnError` handlers still
  decide first, and if none takes it the WH_CBT hook ends the body (exit 3)
  as AutoHotkey creates its dialog. The user instead gets a 30 s always-on-top
  notice from a separate process (`lib\BodyErrorNotice.ahk`): which module
  stopped, the message and line, that it's in `errors.log`, and that pressing
  the key again retries. A final `BodyStatus` line says it stopped. The hook now recognises the error
  dialog positively (`CREATESTRUCT.hInstance` 0, measured), so a body's own
  MsgBox / InputBox / FileSelect / DirSelect are never mistaken for it. On
  the MCP side, `read_module_status` and `list_running` report a live body
  sitting on a dialog (`dialog: {title, text, kind, failing_line}`) and say
  presses are ignored until it closes. Suite: `tests\body-error-selftest.ahk`.
- **#2/#3 `UiaClickEl` clicked blind.** Chrome reports rectangles for
  elements scrolled out of an inner panel or under a pinned header, and on a
  three-monitor desk a download click landed on another monitor.
  `UiaVisibleRect` clips only by scroll containers, the element's own
  top-level window and a real monitor (never the desktop root, which is the
  primary monitor's box). Its window is the nearest ancestor that is a
  window root (`UiaClipChain`, `UiaIsWindowRoot`, `UiaNativeHwnd`), because
  UIA lists an owned dialog under its owner (measured); a walk that stops
  short is a refusal. `UiaClickEl` (and so `UiaInvoke`'s fallback, `UiaClickCenter`,
  `UiaClickName`, `BrowserTypeVerified` and the `fill` step) clicks the centre
  of the VISIBLE part. It first hit-tests that point (`UiaElementAtPoint`,
  `UiaHitTest`). If the element is hidden or covered, it tries ScrollIntoView,
  checks again, and then refuses without clicking. Its `&why` gives the reason
  with no window or program names; those go in a new `&detail`.
  It works in per-monitor-v2 DPI so mixed-scale monitors agree.
  `UiaClickablePoint` answers the question without clicking. The `fill` step
  no longer sets a covered box through ValuePattern: its fallback is only for
  "nowhere visible to click".
- **#4 Multi-step edits.** `edit_hotkey_module` / `edit_macro` take
  `edits=[...]` (applied in order, one load check, one write; the reply
  carries the inverse batch). Load checks no longer hang on AutoHotkey's
  default warnings. `AhkValidate` / `validate_ahk` `/include
  lib\ValidateWarnings.ahk` (VarUnset + Unreachable to StdOut), and any
  `==> Warning:` now fails the check in about 0.1 s, with its text and a Hint
  (it used to time out after 20 s). The preflight parks a module that warns.
- **#5 Concurrent sessions.** `expected_sha256` on edit/update of modules
  and macros. Every read, create, edit and update returns the same hash
  (`_text_sha256`). A change that lands during the load check is refused too.
- **#6 A press mid-edit.** Live edits and create-replaces check a non-`.ahk`
  copy beside the file and `os.replace` it in (`_swap_validated*`). A press
  sees the whole old file or the whole new one.
- **#7 `run_ahk_snippet(include_module="Karbon File")`** includes only the
  module's functions and classes. Top-level statements are blanked, so line
  numbers match the real file. The module's own `A_ScriptDir` / `A_LineFile`
  are the real ones, and the reply lists the names its startup code would have
  set.
- **#8 `dump_uia_tree`** takes `root_id` / `root_name`, `positions` and
  `visible_only`. `UiaDumpSubtree` is the library half. The fingerprint and
  node counts don't change with any of them.
- **#9** `UiaFindAncestorById` / `UiaFindAncestorByName` walk up from a
  known element.
- **#10** `UiaName(el, true)` / `UiaStripIcons` drop private-use (icon-font)
  characters. Dumps show them as `<U+E611>`.
- **#11** Code saved over MCP that assigns a string or number to `.base`
  (or an object-literal `base:`) is refused with the line number. A runtime
  error from it gets a Hint.
- **#12 `ensure_python_env(env, packages)`** makes a per-module virtual
  environment at `tools\python\<env>\` (gitignored, never shipped, never
  inside `mcp\.venv`), and `VkPythonExe(env)` finds it from a body. A long
  install continues as a background job.
- **Small notes.** Tool texts state the real 50 s cap (`max_wait_s`).
  `create_hotkey_module` explains how to change the spoken phrase in Voice
  Access, or add an alternate one ("Carbon"), without touching the key.

Left out / still open: see `docs\backlog.md` (2026-10-14).

### 2026-10-12 — ProConnect-session feedback (UIA diagnosis, relative fill, module step, dry run)

An agent automated a tax-preparation web app (Intuit ProConnect) in Chrome
through VoiceKit's MCP and ranked nine items by the time each cost. Its top
two — a tree dump that silently stopped at depth 25, and finds that came back
empty with no way to tell why — were UIA diagnosis gaps. All nine are built,
on branch `feedback-quiet-harness`; what was left out follows the items.

- **#1, #2, #3, #9 UIA diagnosis (`lib\UIA.ahk`, `mcp\uia_probe.ahk`,
  `dump_uia_tree`).** Every find (`UiaFromWindow`, `UiaFindFirst`,
  `UiaFindElements`, `UiaFindCond`, `UiaFindAllCond` and their wrappers)
  takes a trailing optional `&why`: no window / closed window / own process /
  no UIA root (with the HRESULT) / no condition / the search threw (its error,
  never swallowed) / no match — the retrying ones with `after N ms (K
  attempts)`. A search from a sub-element is checked to stay inside it
  (`UiaIsWithin`); a provider answer from outside (Chrome returned the same
  wrong box for three different start points) falls back to walking the
  start element's own subtree (`UiaFindFirstWalk`), and `UiaFindElements`
  drops strays — both say so in `why`. `UiaDumpTree` gains `&stats`
  (visited, cut-at-depth, budget/time/line caps, a CRC-32 `fingerprint` over
  every visited node that ignores the filter, so a changed page shows under
  an unchanged title) and `UiaTreeFingerprint`; `dump_uia_tree`'s depth cap
  is 100 (was 25), it returns `nodes` / `cut_at_depth` / `budget_hit` /
  `fingerprint`, and its note says plainly when subtrees were cut — above all
  when a `name_filter` matched nothing in an incomplete walk. Details:
  `docs\architecture\uia-and-browser.md`.
- **#4 `fill` by the text before the box: `after "Insurance"`.** Every input
  on the ProConnect screen was named "expanded detail input", so no label
  could pick one and Send Number became a code module. A fill label (paramB)
  starting `after "` is now the RELATIVE form: `after "Insurance"` is the
  first input after the element saying Insurance, `after "Deductions" >
  "Insurance"` finds Insurance WITHIN Deductions (a section), and `#N` after
  the last quote picks the Nth input after it. `>` is a real bound when the
  section's element contains its content (`WfFillSectionEnd`: its subtree
  holds an input or a named element other than its own text — a group named
  after its heading): the next text and the box are searched only inside
  it, and a miss fails `No "Insurance" inside "Deductions"` / `Only K inputs
  come after … inside …` instead of filling the next section's box (the
  first cut only ordered the search, so that is exactly what it did). A
  bare heading (nothing inside, or only its own text node) keeps the
  ordered search and the run log says so. Same syntax, no Python change. A param-format change, so the
  five-way lockstep: `WfFillLabel` → `WfFillAfterLabel` (mirrored by
  `fill_label` → `_fill_after_label`; the shared `FILL_LABELS` table now
  carries the anchors), `WfFillAfterFind` in the engine, `WfDesc`, the
  Studio's fill hint, `DraftSystemPrompt` (with an example; `ParseDraft`
  already defers to `WfFillLabel`), the MCP `WorkflowStep` description, and
  `create_workflow`'s guard (named `Step N:` parse errors: unquoted text, an
  unclosed quote, an empty text, a dangling `>`, stray text, `#0`). The
  lookup is ONE `FindAll(TrueCondition)` from the window root (never a
  search from a sub-element — #3), budget-bounded; exact name first, else
  the first name containing the text; in a browser it starts after the page's
  Document, because the tab strip carries the page title and the first input
  after a TAB is the address bar. After "found it" it is the label fill's own
  `WfFillUia` (enabled check, real click, focus gate, readback, privacy).
  Existing labels are untouched — only one starting `after "` changes
  meaning. `engine-fill-selftest` (target: two sections of same-named boxes,
  plus a window of child-Gui container sections for `>` = within)
  + `engine-capture-selftest` (`ParseDraft`) + conformance (table, guard,
  `STEPS`). Details: "Filling a box by its label" in
  `docs\architecture\workflow-engine.md`.
- **#5 A workflow can wait for a hotkey module: the `module` step.** Pressing
  a module's key only STARTS it, so a workflow could never hold off until
  the module had worked — the whole Send Number sequence had to move into the
  module. `module|<module phrase>|<seconds>|` runs an ISOLATED module's body
  (`hotkeys\bodies\<Base>.body.ahk`, through the interpreter like the
  launcher, plus `/ErrorStdOut`) and waits: exit code 0 carries on, anything
  else stops the run; seconds default 60 (at most 3600), and a timeout or
  Stop ends the whole tree (`WfKillTree`, as `capture` does). Refused, with a
  message, for an in-process module (nothing to wait on), a companion
  shortcut, an unknown name, and a body already holding its
  `BodySingleInstance` mutex (`BodyMutexHeld` — the new instance would exit 0
  at once and read as success). The record says only `Module '<phrase>'
  failed (exit code N)` / `didn't finish within N s`; the body's error text
  and its last `BodyStatus` line (written during this run) go to the local
  popup only. The body side: an uncaught error in a body THIS step started
  ends it with exit 3 instead of a modal dialog — `LogUncaughtError` notes it
  (errors.log as usual, plus a note file for the popup) and arms a WH_CBT
  hook that ends the process as AutoHotkey creates its error dialog, so the
  body's own OnError handlers still decide first. Scoped like `VkRunScoped`
  (`VOICEKIT_MODULE_SCRIPT` must name the script — `VkModuleScoped`), so a
  voice press is untouched. Measured: a load error with `/ErrorStdOut` and no
  stdout = exit 2, no dialog (without it: a dialog); `/ErrorStdOut` does NOT
  stop a runtime error dialog; the hook = exit 3, nothing on screen; a later
  handler returning 1 = no kill, exit 0 — and a handler's own MsgBox /
  InputBox is told apart from the error dialog by its module
  (`CREATESTRUCT.hInstance`), so showing one no longer reads as a crash.
  The scope variables are dropped from the body's environment at load, so
  nothing it starts inherits them; a body that stops on a stop request
  (`ExitApp()` = exit 0) fails the step ("was stopped before it finished").
  Under a test / dry run of the workflow the body runs under the same shim
  AS a test run (`VkTestMode()` true, out of `errors.log`, its uncaught
  error reported as `module_errors` with the text withheld), so a dry run
  never types through a module. Name lookup (`WfModuleResolve`, mirrored by
  `module_step_target`): exact phrase, then ignoring a leading "open ", then
  the module's file base; `create_workflow` stores the bridge-map phrase. A
  new step type, so the five-way lockstep: engine (`WfModuleRun`, `WfDesc`;
  never substituted), Studio (a dropdown of the isolated modules +
  the timeout box), writer (`STEP_TYPES`, guard), server (`module` field,
  `to_abc`), NewAutomation (refused by name — a drafter can't know module
  names). Body authors: end with `ExitApp(1)` when it failed. Two traps found
  on the way: `lib\Workflow.ahk` loads without `_Common.ahk` in the probes
  (so it reaches `_Common` helpers through `WfCommonFn`), and `{base: ...}`
  in an object literal sets the prototype ("Invalid base."). New
  `tests\engine-module-selftest.ahk` (a sandbox bridge map + throwaway bodies:
  success, ExitApp(1), uncaught error, a handled error, a load error, timeout
  and Stop killing the tree, the refusals, a dry-run host) +
  `engine-capture-selftest` (`ParseDraft` refuses it) + conformance
  (`STEPS`, `test_module_step_target_matches_the_engine`,
  `test_create_workflow_module_step_guards`, the schema test). Details: "Running a
  hotkey module and waiting for it" in `docs\architecture\workflow-engine.md`.
- **#6 A dry run: `run_automation(dry_run=True)`.** The body's paste sequence
  shipped untested because running it meant typing into a live client
  return. `lib\DryRunShim.ahk` (loaded with `/include`; it `#Include`s
  TestShim, since AutoHotkey takes only ONE `/include` — measured) replaces
  `Send*`, `Click`, `MouseClick`/`Drag`/`Move`, `ControlSend`/`SendText`/
  `Click`/`SetText`/`Focus`/`SetChecked`/`ChooseIndex`/`ChooseString`/
  `AddItem`/`DeleteItem`/`SetEnabled`/`Show`/`Hide`/`Move`/`SetStyle`/
  `SetExStyle`/`ShowDropDown`/`HideDropDown`, `EditPaste` and `MenuSelect`:
  each logs one `input` record and sends nothing, returns what
  the real one returns, and the `Control*` ones still throw the real
  `TargetError` for a missing control; a paste records the clipboard it
  would paste. `lib\UIA.ahk`'s `UiaSetValue` / `UiaInvoke` / `UiaFocus` ask
  `UiaDryRun` (a by-name lookup of the shim's hook, inert and silent in a
  normal run — measured) and log instead of acting; `VkDryRun()` in
  `_Common.ahk` lets a script skip what can't be intercepted (`Run`, file
  and clipboard writes, window commands, `PostMessage`/`SendMessage`, its
  own COM/`DllCall` — every dry-run reply says so). The reply
  carries `actions` in order (a workflow's typed text as lengths only, like
  its popups). `test=True` / `dry_run=True` also take an **isolated hotkey
  module's name** and run its body directly under the shim, refusing a
  body that is already running (its `BodySingleInstance` mutex would end
  the test at once and read as a pass), an isolate=False module, and a
  plain run of a module name. `tests\dryrun-selftest.ahk` (new) +
  three `test_run_automation_dry_run_*` conformance tests. Details: "Dry
  runs" in `docs\architecture\mcp.md`.
- **#7 `create_workflow` says what a replace kept.** The result carries
  `"hotkey"` (the companion combo, e.g. `Ctrl+Alt+Shift+V`) whenever the
  workflow has one — read through `_companion_combos`, the same fold
  `list_automations` uses, so the two can't disagree; absent when there is
  none, as in the listing — and the note says it was kept. `replaced` was
  already there. The docstring now states that a replace changes only the
  steps and stub. `test_create_workflow_replace_reports_the_kept_companion_hotkey`.
- **#8 `read_reference('uia')` / `('browser')`: the function list, generated.**
  A library reference is built from `lib\UIA.ahk` / `lib\Browser.ahk` on every
  read (`_library_reference`): each top-level definition's signature exactly
  as written (`&why?` / `&stats?` included, constants with their values) and
  the comment block above it, in file order, section banners as headings,
  under a short preamble of the rules that hold for all of them. Nothing is
  hand-listed, so it cannot drift; the catalogue marks entries `example` or
  `library`, and the session instructions and the UIA-discussing tool
  descriptions point at it. Public UIA functions whose comment didn't say
  what they return got a one-line "Returns …" (comment-only edits).
  `test_library_references_are_generated_from_the_source` parses the library
  independently and checks every signature is there.
- **Not done, and known limits** (deliberate unless marked open — the open
  ones are in `docs\backlog.md`):
  - **Nothing here was run against live Chrome.** The scope check (#3) and the
    relative fill (#4) are proven on Win32 targets plus an injected
    out-of-scope hit. If Chrome's elements for a child window and its content
    ever don't compare equal, a correct hit would be rejected and found again
    by the walk — right answer, slower (open: confirm on the real site).
  - `UiaFindElements` checks a 32-hit sample before checking every hit, so a
    stray in the unsampled middle of a long answer can survive (documented in
    `lib\UIA.ahk`). Unfiltered dumps are slower than before: they walk to the
    node/time cap like filtered ones, with two more reads per node for the
    fingerprint.
  - A relative fill's `>` chain sets where counting STARTS, not where a
    section ends — `#3` can run into the next section; a plain label can no
    longer begin with `after "`; there is no MSAA fallback for the relative
    form. Each lookup reads every element's name up to the 6,000-node budget.
  - The `module` step: deleting a module a workflow still names isn't blocked
    (the run fails with "No hotkey module answers…"); a body whose own
    OnError handler shows a plain MsgBox while handling is ended with exit 3;
    a body that pops a `#Warn` load dialog blocks until the step's timeout.
    The Studio's module dropdown passed its load check but its layout has not
    been looked at on screen (open).
  - The dry run is not a sandbox: a script's own `Run`, file writes,
    clipboard WRITES, window commands, `PostMessage`/`SendMessage` and its own
    COM/`DllCall` calls happen for real (every reply says so; `VkDryRun()` lets
    a script skip them); `UiaScrollIntoView` stays live; a workflow dry run
    stops at the first step that checks an effect (a fill's readback, a
    `collect`, a wait after a click), because nothing on screen changed. The
    paste preview (clipboard, first 200 characters) is returned unmasked for
    macros and modules, like their dialog text.
  - The session instructions stand at 3,994 of the 4,000 characters
    `test_instructions_names_exist` allows — new text there must replace old.
- **`CLAUDE.md` leaves the repository.** It is a local development aid: now
  gitignored and untracked (the rules stay on disk for whoever develops
  here; the design notes it indexes are `docs\architecture\`). The build's
  dev-only drop list keeps it as a backstop.

### 2026-10-01 — quiet-harness feedback: run programs, an honest cap, quiet test runs — BUILT

An agent drove VoiceKit's MCP through a remote bridge (per-call limit 60 s)
to build and test a Python-backed macro. Its verdict: the read/patch tools
were safe, but most of the session went on launching Python through
`cmd /c` inside AHK strings, on processes that outlived their call, and on a
"safe" fixture test that popped a dialog on the user's desktop. Its own
ranking: "if you can only do two things, do #1 and #3". Branch
`feedback-quiet-harness`; details in `docs\architecture\mcp.md`
("Processes: one primitive, an honest cap, background jobs", "Quiet test
runs and a result channel", "reveal / unmask", "check_path", "Server
identity").

- **#1 No way to run a program directly → `run_process`.** `exe` + an
  `args` list, no shell, no AHK quoting; returns `exit_code`, `stdout`,
  `stderr` (decoded — UTF-16, UTF-8, the console code page — and capped at
  100 KB each, head + tail kept), `timed_out`, `killed`, `duration_s`.
  `.bat`/`.cmd`/`.ps1`/`.py` are refused with the explicit form (`cmd.exe /d
  /c`, `powershell -File`, the interpreter) — batch arguments can't be passed
  safely through cmd's own parsing. Paths and args accept `%USERPROFILE%` /
  `%TEMP%` forms and privacy tokens.
- **#2 Timeouts that lied, and processes left running.**
  - **One honest cap**: `max_wait_s()` — 50 s by default (the bridge gives up
    at 60), `[MCP] MaxWaitSeconds` in `logs\settings.ini` (5–230) for a
    client that waits longer. Every blocking wait clamps to it
    (`run_ahk_snippet` / `run_process` `timeout_s`, `run_automation` /
    `run_workflow_batch` `wait_seconds`, `stop_job` `grace_s`), the reply says
    when it did (`timeout_capped`, `wait_capped`, `grace_capped`), and the
    parameter descriptions state it. The scattered 120 s limit is gone.
  - **The whole tree ends**: every bounded child (snippets, `run_process`,
    the UIA probe) starts suspended inside a Windows job object (`_ProcTree`),
    so a timeout kills the program *and everything it started* — the old
    `subprocess.run(timeout=)` only ever killed AutoHotkey — and names what it
    killed. A cancelled request (a bridge giving up) now ends its processes
    too: the request id travels in a contextvar from `_guard` to the patched
    cancel. A snippet that leaves an app running on purpose reports it in
    `left_running`; the user's own automations are never put in a job.
  - **Background jobs**: `run_process(background=True)` returns a `job_id` at
    once; `read_job` (state, exit code, output tails, leftovers; no id = the
    list) and `stop_job`. Output in `%TEMP%\VoiceKit\jobs\<id>\`; a lifetime
    (default 1 h); jobs survive a server restart.
- **#3 A fixture test popped a dialog → `run_automation(test=True)` and
  `VkResult`.** Test mode loads `lib\TestShim.ahk` ahead of the macro with
  AutoHotkey's `/include` switch, and its `MsgBox` / `TrayTip` / `InputBox` /
  `ToolTip` / `FileSelect` / `DirSelect` replace the built-ins for the whole
  script: each is logged instead of shown. MsgBox answers its default button
  (what Enter would — the table measured against real dialogs); InputBox,
  FileSelect and DirSelect are cancelled; ToolTip returns a real, invisible
  window. The macro's own `OnError` handlers run first; an error none of
  them handles is logged and exits 3, never a dialog and never the user's
  `errors.log`. The reply carries `ok`, `exit_code`, `result`, `dialogs`,
  `uncaught_error`, `stdout`, `stderr`, `warnings`, `load_errors`; a timeout or cancel
  kills the tree. A workflow runs quietly too (the engine's failure popup
  included, its text withheld as the engine's privacy rule requires).
  **`VkResult(value)`** in `lib\_Common.ahk` is the standard way to hand a
  value back (one JSON line per call; text, numbers, arrays, maps) — returned
  as `result` by any run `run_automation` waits on, a no-op on a voice run;
  `VkTestMode()` lets a macro skip a real side effect. `FileAppend(x, "*")` now
  works in a waited run too (stdout goes to a file, returned as `stdout`).
- **#4 Tool names changed mid-session; "registered 3 times".** `server_info`
  now names the session's own client (`connected_client`, from MCP
  `clientInfo`), lists `same_client_duplicates` — only registrations ONE
  client loads twice (Claude Code's user / project / `.mcp.json` scopes
  worked out, a same-named narrower entry replacing the wider one) — and
  says plainly that entries in different clients are normal. It and the
  session instructions explain that the `mcp__<server>__` prefix comes from
  the client or a bridge: it can change on a reconnect, the names after it
  are stable — re-list and retry.
- **#5 `unmask=True` was too broad → scoped (the user's decision).**
  `run_ahk_snippet`, `run_process` and `read_job` take `unmask=['<file#..>',
  ...]`: the answer is masked as usual and only those exact tokens are shown
  in clear (`unmasked` / `unmask_unused` list tokens, never names). An unknown
  or one-way token refuses the call before anything runs; a blanket
  `unmask=True` is refused unless `[Privacy] AllowBlanketUnmask=1`. Audited by
  token, as before.
- **#6 "Doesn't exist" was ambiguous → `check_path`.** Says whether a masked
  path's tokens expanded (`tokens_resolved` / `unknown_tokens`) and, if they
  did, whether anything is there — for a missing path the deepest part that
  exists and the first part that doesn't, both masked (the missing part is
  cut from the masked path, so even `JD` or `40017788` stays masked). The "isn't there"
  errors of `run_automation` (workflow args), a batch `source` and
  `run_process` (`exe`, `cwd`) say which case it is.
- **#7 `ProcessExist("python.exe")` matched VoiceKit's server →
  `list_processes`**: pid, parent, image, start time, command line, and a
  `voicekit` tag on VoiceKit's own processes (this server, other instances,
  the master, bodies, macros, loops, snippets, `run_process` runs, jobs).
- **Discoverable**: the session instructions gained one line each for
  `run_process` + the cap + background jobs, quiet tests + `VkResult`,
  `list_processes`, `check_path` / scoped unmask, and the prefix rule.
- **Deliberately not done**:
  - #4's renaming itself — the prefix is the client's or the bridge's;
    VoiceKit can't keep a name stable across a reconnect it doesn't see.
  - A distinct process name for the server (a renamed `python.exe` copy, or a
    launcher exe) — it would have to ship and be kept in step with every
    venv; `list_processes` tags the server instead.
  - Quieting `Gui` windows in test mode — replacing `Gui` would change what
    the macro *is*. Test mode is quiet, not sandboxed: custom windows still
    appear, programs the macro `Run()`s are untouched, and real side effects
    happen (use a `%TEMP%` fixture and `VkTestMode()`). A workflow with inputs
    and VoiceKit's own Gui tools are refused in test mode.
  - Confirm-on-the-desktop before unmasking a client folder — considered;
    the user chose scoped tokens + an opt-in setting instead.
  - A generic dry-run flag (still none — VoiceKit can't know what "dry"
    means for a raw script). Superseded 2026-10-12: `dry_run=True` doesn't
    ask the script, it replaces the input built-ins (see above).
- **Review fixes (same branch, before merge)** — each a confirmed finding:
  - `stop_module`'s `grace_s` was clamped at 60, so one call could outlast the
    bridge: it goes through `_cap_wait` now, with the time the call spends
    around the wait (scans, the post-kill wait) reserved, and says so
    (`grace_capped`). `_cap_wait(reserve=)` is how a call with fixed overhead
    stays inside the cap.
  - `VOICEKIT_RESULT_FILE` / `VOICEKIT_TEST` leaked to every process a run
    started (AutoHotkey's `Run()` hands the environment on) — so a macro it
    launched, or a master reloaded from a Home window a waited run opened,
    wrote into a run folder deleted when the run ended (`VkResult` threw: an
    error dialog on a voice run), or believed it was under test. They now
    carry `VOICEKIT_RUN_SCRIPT` and act only in that script (`VkRunScoped`,
    compared as full long paths); `VkResult` on a gone run folder returns
    false instead of throwing.
  - A cancel that landed before the tool's tree existed was lost (the run
    went its full timeout): cancelled requests are remembered until the
    call returns (`request_done`), a run not started yet starts nothing, and
    a tree that registers after the cancel is ended as it registers.
  - "Kills everything it started" overclaimed: a COM server the program
    drives (`Excel.Application`) is started by DcomLaunch, outside the job
    (measured). Said in the docs; after a timeout such servers started during
    the run come back as `possibly_left_running` (never killed).
  - Background jobs and `list_processes` showed names that came in as
    tokens in clear (a later call had no record of them): every launch
    remembers the tokens its inputs carried (a job in `meta.json`, never the
    names) and those calls re-expand them, so the names are masked.
  - `check_path`'s `missing_part` showed a short or digit-only name its
    `missing_path` masked: it is now cut from the masked path
    (`privacy.protect(segment_fields=)`).
  - Test mode: the macro's own `OnError` handlers were bypassed (the shim
    exited first) and an `OnExit` that refused the exit let the stock error
    dialog through. The shim now notes the error first and lets the chain
    run; only when AutoHotkey creates its error dialog does a CBT hook end
    the run (exit 3) before the dialog exists — measured: the OnError chain
    is fixed when the error is raised, and `ExitApp` from a handler is
    vetoable. A test run's `OnExit` callbacks are skipped after an uncaught
    error.
  - The docs said InputBox is "answered as Enter would"; it is cancelled
    (deliberately — a test supplies values through `args`). Reworded.
  - The shim's `ToolTip` returned 0, so a macro that moved or faded its
    tooltip by HWND failed its test: it returns a real window (zero-size,
    alpha 0, one per tooltip number, destroyed on hide — as measured on the
    real one).
  - `read_job` showed nothing while a Python job ran, and a timed-out run lost
    its output (a file stdout is block-buffered): `PYTHONUNBUFFERED=1` unless
    the caller's env names it.
  - A macro's `FileAppend(x, "**")` was reported as `load_errors` ("It didn't
    load") after a clean run: stderr is a load error only on exit 2 with
    AutoHotkey's `<file> (<line>) : ==>` text; otherwise it is `stderr`.
  - A macro's `stdout` decoded ANSI text as the OEM code page (`café —` came
    back as `cafΘ ù`): AutoHotkey output falls back to the ANSI code page.
  - `run_process` refused multi-line arguments, blocking `python -c` with a
    few lines — CreateProcess passes them intact (measured); only `cmd.exe`,
    which stops at the first line break, still refuses them.
  - `timeout_s=0` meant "no limit" for a job but a 1-second kill in the
    foreground: it now means "up to the cap" for `run_process` and
    `run_ahk_snippet`.
- Tests: conformance adds the process primitive (grandchildren killed on
  timeout and on a cancel over the wire, output capping, refusals, jobs,
  `list_processes`, the cap), test mode (a dialog watcher sees no `#32770`
  window; results round-trip; a workflow; refusals), scoped unmask,
  `check_path`, and `server_info`'s client grouping + `connected_client`
  over the wire; `common-selftest` section 15 pins `VkResult` / `VkTestMode`
  (scoped to the run's script, a gone run folder) and the shim's whole
  MsgBox default table in a child process, plus a macro whose own OnError
  handler runs, a vetoing OnExit, a grandchild that inherits the run's
  variables, and ToolTip's window. The review fixes add
  `test_a_cancel_before_the_tree_exists_still_ends_it`,
  `test_python_children_print_unbuffered`,
  `test_foreground_timeout_zero_means_up_to_the_cap`,
  `test_stop_module_grace_is_capped_with_the_call`,
  `test_com_servers_left_by_a_timeout_are_reported`,
  `test_background_jobs_and_list_processes_keep_token_names_masked`,
  `test_run_automation_test_mode_stderr_ansi_and_handled_errors`, and a
  digit-only `missing_part` in the `check_path` test.

---

### 2026-09-30 — privacy masking of MCP results (WP9 phase 2) — BUILT

An office that handles client documents keeps client names in its file and
folder names (`Documents\Clients\Smith John\2025 Invoice Smith.pdf`), and every MCP tool
result goes to a cloud model. Phase 1 already hid the Windows user name;
phase 2 hides the names.

- **On by default**: `logs\settings.ini [Privacy] Mode=paths` (the default
  when absent) turns every file and folder name under the profile — and
  under each extra `MaskRoots=` root (a drive folder, a UNC client share) —
  into a stable token that keeps the extension:
  `%USERPROFILE%\Documents\<dir#1c2e>\<dir#9b07>\<file#3a9f>.pdf`. The
  well-known profile folders, the VoiceKit folder (an installed copy
  lives under the profile) and its automation names, the Voice Macros Start
  Menu folder and Python/program folders stay readable. A name hidden in a
  path is also hidden where it appears bare in the same response.
- `strict` adds SSN / EIN masking (and nine bare digits only after an ID
  label) as one-way `<ssn#..>` / `<ein#..>` tokens; `off` keeps phase 1 only.
  No tool can change the mode.
- **Round trips**: tokens handed back where a tool acts on a path or value
  (run_automation args, batch rows/source — a `read_workflow_sheet` row as
  shown —, opens, run/focus/capture steps, quoted strings in snippet code)
  expand to the real names locally; unknown or tampered tokens are errors.
  Tokens in saved code, prompts, snippets or other step fields are refused.
- **When the name is needed**: `reveal(token)` and
  `run_ahk_snippet(unmask=True)`, both audited in `logs\privacy-audit.log`
  (token and time, never the name). Key and map (`logs\privacy.key`,
  `logs\privacy-tokens.json`) never leave the PC — `logs\` is gitignored and
  the build now drops a staged `logs\` outright.
- **Value leaks scrubbed at the source**: a workflow failure reason in the
  run record/log names a `{{Name}}`-filled window or element as written
  (`WfUnsubst`), never the value; `run_workflow_batch`'s mapping error quotes
  header cells only when the row looks like titles.
- Honest scope, in the README: this stops incidental leakage, not a snippet
  that deliberately `Out()`s a document's text; authored source reads are
  returned verbatim, so don't hard-code client names in automations.
- **Adversarial review** closed: a missing name beside a sibling that merely
  starts the same (`Smith` vs `Smith Jane.pdf`) and quoted paths no longer
  leave the tail readable; `file:///…%20…` URLs, `%APPDATA%` /
  `%LOCALAPPDATA%` / `%OneDrive%` / `~\` spellings and `Path` values are
  masked; Desktop/Documents redirected to a server share are masked like a
  MaskRoot; a name that came IN as a token is masked where it goes out bare;
  every result type and every exception (not just the writer's own) goes
  through the pipeline; tokens are 6 hex (4 collided routinely), ids dropped
  by the map cap are retired rather than reissued, and a map that won't read
  is never replaced by an empty one. The bare-name pass is dict-based (5 000
  masked paths in one log: 3 s → 0.3 s).

---

### 2026-09-30 — `fill` step: put a value in a box by its label and check it took (WP8) — BUILT

The form-entry case: an office types invoice figures into a web-based form
app's input screens, and the agent driving it had fallen back on a Ctrl+F trick to reach
each box — with nothing to say whether the value landed, or where.
`fill|<window>|<label>[#N]|<value>` is the step for that.

- **Finds the input by its label** (its accessible name), UIA first and
  input kinds only (Edit, ComboBox, Spinner — never the Text label sharing
  the name, never a page's Document), MSAA as the fallback for desktop boxes
  only it can see. `"Amount#2"` is the 2nd box with that label; `##` is a
  literal `#`; several matches and no `#N` fill the first and say so in the
  run log. A duplicate-label decision was taken GENERIC on purpose — to be
  tuned from a real form's `dump_uia_tree`.
- **Clicks it for real**, then a **focus gate**: nothing is typed unless the
  keyboard focus sits on that box (`UiaSameElement`). `^a` + `SendText`, no
  `{Esc}`.
- **Reads it back**: `WfFillMatches` accepts reformatting (`1234.5` =
  `1,234.50`, `123456789` = `123-45-6789`) and never a different value
  (`1.5` ≠ `15`, `01234` ≠ `1234`). A password box is filled, not read back.
- **Private by construction**: no failure reason, log note or run record
  contains the value — typed-vs-held shows only in the local popup.
- **Fill values declare inputs**: a `{{Name}}` in a fill value that nothing
  defines is an input of the workflow — asked up front, a sheet column, a
  batch column — so `run_workflow_batch` over an invoice tab reaches fill steps
  without an `ask` step typing each value somewhere else.
- `fill`'s paramC (the value) is the first substituted paramC. Five-way
  lockstep: engine, Studio ("Fill in a box by its label"; Pick element now
  falls back to UIA, so it reads web inputs), writer + server, Draft With AI.
- New `UiaIsPassword` (element slot 35) and `UiaSameElement`
  (CompareElements, IUIAutomation slot 3), both proved in `uia-selftest`;
  `AccInputNodes`/`AccRole`/`AccState`/`AccWindowOf` in `Acc.ahk`.
- Tests: new `engine-fill-selftest` (73 checks) against a separate target
  form; `engine-vars-selftest`, `engine-capture-selftest` (ParseDraft) and
  `uia-selftest` extended; conformance adds the fill round trip, guards,
  schema mapping, and two AHK-vs-Python parity checks (`fill_label`,
  `_input_labels`).
- Review fixes: `WfFillMatches` takes a comma only as a properly placed
  thousands separator (`1,5` no longer equals `15`); the MSAA focus gate's
  window test only vouches for a node that is its own window (a windowless
  box can't pass because a sibling in the same host has focus); Pick element
  doubles `#` in a picked fill label; an unreadable box ends as "couldn't
  read it back", not a mismatch; the stray BOM added to `Acc.ahk` removed.
- Not built: the SetValue no-rectangle rescue has no test (a rect-less box
  with a ValuePattern is hard to stage with Win32 controls); a
  password-manager drop-down is not detected (no `{Esc}` is ever sent — the
  focus gate refuses if one takes the focus).

### 2026-09-30 — `collect` reads browser boxes; faster browser lookups (WP6) — BUILT

`collect|<label>|<box name>|` read a box through MSAA only, and current Chrome
publishes no page content over MSAA — so every collect inside a web app (the
read half of the fill-and-verify story) failed with "Couldn't find a box".

- **`WfFieldValue`** (`lib\Workflow.ahk`) backs collect-from-a-named-box with
  the click path's interleaved MSAA→UIA lookup. MSAA first every round, and
  its value wins — desktop workflows read the same box as before. The UIA
  half asks for the **Edit** of that name (`UiaFindEdit`), so the label that
  shares its name is never what gets read, via `UiaValueOnly(el, &has)` (no
  Name fallback). Found-but-empty stays a legitimate empty value at the
  deadline; not found stays a step failure.
- **Needles are trimmed** in `WfFindElement`/`WfUiaRect`/`WfElementPresent`
  (MSAA always trimmed; UIA's exact match did not).
- **Browser pacing**: a `Chrome_WidgetWin_1` / `MozillaWindowClass` window
  gets one MSAA walk per round instead of the 400 ms retry turn
  (`WfIsBrowserWindow`) — a UIA-only button in a pretend Chrome window went
  from ~580 ms to ~45 ms. Desktop windows are untouched.
- Tests: `engine-hybrid-selftest` grew a form window whose deep panel only
  UIA can see (nine nested child windows, past MSAA's depth-14 walk), the
  label-vs-input trap, a decoy proving MSAA still wins, and a pretend
  browser window of the real Chromium class.

### 2026-09-30 — batch a workflow from any CSV or Excel range (WP7) — BUILT

The form-entry case again: a *Send Amount* workflow typed each amount into the
web form app by walking an Excel sheet with hard-coded arrow keys — one misplaced
cell and every later amount lands in the wrong box. Now the sheet feeds the
workflow's ask labels directly, one pass per row. Details: "Batch from any
CSV or Excel range" in `docs\architecture\mcp.md`.

- **`run_workflow_batch(source=...)`** — exactly one of `rows` (unchanged) or
  `source`: a `.csv`/`.tsv`/`.txt` or `.xlsx`/`.xlsm`, with `sheet`,
  `cell_range` (`A2:C40`, `A2:C`, `A:C`), `header`, `columns` (label → header
  / `col:C` / column number), `require`, `skip_if_filled` (a "done" column),
  `skip_blank`, `date_format`, `dry_run` (+ `preview_rows`).
- **Pass N is source row N.** Python does every skip before launch and writes
  each kept row's source row number into the batch file's extra
  `VoiceKit source row` column — which also keeps `WfLoopCsvRows` from
  dropping any row. The reply names the rows that ran (`pass_rows`), each
  skip by reason and row, the column each label read, the file's
  modified time, and `next_cell_range` / `resume_with` for the next call
  (from the first unfinished pass when a waited run stopped partway).
- **Values.** CSV text exactly as written (`00123` stays); UTF-8, else
  Windows-1252; `,`/`;`/tab detected. xlsx through openpyxl (read-only,
  cached values): ints without `.0`, floats at Excel's 15-digit precision,
  `00000`-formatted numbers keep their zeros, dates `YYYY-MM-DD` or
  `date_format`. An Excel error cell (`#N/A`, …) refuses the batch, by row.
- **Privacy.** No reply or error carries a cell value except the explicit
  `dry_run` preview (path-normalized like everything else).
- **Results.** The workflow's own inputs sheet as source runs in place (values
  filled in beside each row); any other source appends results to that sheet.
  The source file is never written.
- **Fixed in review.** A headless batch handed the workflow's own sheet never
  recognized it (`lib\WorkflowLoop.ahk` compared LoopRunner's
  `lib\..\workflows\` spelling as a plain string), so "write back beside each
  row" silently appended a copy of every row — now `WfLoopIsOwnSheet` compares
  full paths. An open-ended xlsx range whose file records a wrong `<dimension>`
  (just `A1`) read only row 1 — now read to the real end. A title line above a
  `;` table no longer decides the delimiter; bytes undefined in Windows-1252
  are refused instead of typed as `?`; a closed CSV range past the file's end
  no longer invents blank rows; `resume_with` carries `date_format` and
  `skip_blank`.
- **Dependency.** `openpyxl` (3.1.5 verified) joins `mcp\requirements.txt`,
  imported only when an xlsx is read; `Setup-MCP.bat` installs and verifies
  it. An existing `mcp\.venv` — and a second PC's installed copy, after a
  rebuilt installer — needs `pip install openpyxl` once; without it an xlsx
  request says exactly that and a CSV still works.
- **Also:** `run_ahk_snippet` now pre-includes `lib\ExplorerSel.ahk`
  (`ExplorerSelectedFiles`), listed in the session instructions and the
  taken-names scope (`Explorer*`; no clashes). Not built:
  `run_workflow_batch(files=[...])` — per-pass files need a per-pass
  selection in the engine.
- **Tests:** 12 new `test_batch_*` cases in `mcp\test_conformance.py`, one of
  them a round trip through the real `WfLoopCsvRows`
  (`mcp\_conformance\batchrows.ahk`).

---

### 2026-09-30 — the `capture` step: run a command, keep its output (WP4) — BUILT

The last piece of the document-extraction case: select the PDF, say "open
Extract Invoice", and a workflow of about five steps runs a Python extractor on
it and types the result where it belongs. Details: "The `capture` step" in
`docs\architecture\workflow-engine.md`.

- **`capture|<name>|<command line>|<seconds>`** runs a cmd.exe command line
  hidden, from the VoiceKit folder (the install root on an installed copy),
  and keeps what it printed as `{{name}}` — run-local like `set`, never a
  sheet column. stdout and stderr are kept apart (a warning can't end up in
  the value), output is read as UTF-8 (`chcp 65001` in a nested cmd +
  `PYTHONIOENCODING=utf-8`; not-UTF-8 falls back to the ANSI code page),
  trailing whitespace is trimmed, more than 1 MB fails. The timeout (default
  30 s) and Stop Looping kill the whole process tree; a Stop ends the run as
  `stopped`.
- **What a failure says, and where.** A nonzero exit stops the run. The run
  record, the log and MCP results say only "Command exited with code N" — no
  stderr, no filled-in command, because a traceback or a resolved
  `{{selected_file}}` names a client's file. The last ~10 stderr lines appear
  only in the local failure popup.
- **The selection is quoted for you in a command.** In a capture command or a
  run target, `{{selected_file}}` / `{{selected_files}}` always arrive
  correctly quoted — written bare or inside quotes — so a client file name
  with spaces or `&` is one argument. Elsewhere `{{selected_file}}` is still
  the bare path.
- **Five-way lockstep.** Engine, Studio ("Run a command and save its output",
  timeout in the timeout box → paramC), MCP writer guards (name without
  braces, a command, a positive timeout) and `WorkflowStep` (`command` +
  `seconds`). Draft With AI refuses a `capture` step by name — a model's
  draft must not carry a shell command — and the old blank-paramC catch-all
  in `ParseDraftInner` became an explicit `paramCless` list (an unlisted type
  is now refused instead of silently losing paramC).
- **Trust.** A workflow can now run programs: the README says to share one
  like a script, and the Studio shows each command in the step list.
- Tests: `tests\engine-capture-selftest.ahk` (+ its command-line child),
  conformance STEPS/guards/schema, and the args → `{{selected_file}}` →
  capture → later step round trip through `run_automation`.
- **Review fixes (same day).** (1) Quoting follows cmd's quote parity:
  inside a quoted argument the author opened (`"--in={{selected_file}}"`)
  the path now goes in bare — the first cut only handled quotes hugging the
  placeholder and broke that form. (2) A capture command's stdin is NUL, so
  one that prompts (`set /p`, `input()`, `pause`) fails or continues at once
  instead of sitting to its timeout on a console nobody can see. (3) A failed
  `run` step records its target as written — `run|{{selected_file}}` used to
  put the client's path in the run record. (4) `run_automation` refuses
  several `args` for a workflow that uses the singular `{{selected_file}}`
  (the engine's refusal would be a popup on the user's desktop).

### 2026-09-30 — selected files and run arguments (WP2, WP3, WP5) — BUILT

For the document-extraction case: select a client's PDF in File Explorer, say
"open Extract Invoice". Details: "The File Explorer selection" in
`docs\architecture\workflow-engine.md`.

- **One tab-correct Explorer lookup** — `lib\ExplorerSel.ahk`
  (`ExplorerSelectedFiles`, `ExplorerFolderPath`). The two old copies (the
  recorder's `ExplorerSelection`/`ExplorerPath`, Split Pages'
  `ExplorerSelectedFile`) matched Shell windows on HWND alone, and Windows 11
  tabs all share one — measured: the list put the BACKGROUND tab first, so
  the old code read the wrong tab's file. The active tab is the entry whose
  `IShellBrowser::GetWindow` equals `ShellTabWindowClass1`; only file-system
  items count (not a file inside a `.zip`). Both old copies now delegate;
  Split Pages refuses several selected files instead of taking the first.
  `tests\explorer-selftest.ahk` verifies it live on its own window (only
  when no Explorer window is open).
- **`{{selected_file}}` / `{{selected_files}}`** — built-in values from one
  snapshot taken before any ask dialog or step. The singular with 0 or
  several items selected refuses to start (outcome `error`, "Select exactly
  one file in File Explorer first — found N"); the plural is every path,
  quoted, space-joined. Studio's Add dialog lists them; Draft With AI knows
  them.
- **`run_automation(args=[...])`** — arguments as an argv list (no shell);
  every launch now uses the voice shortcut's working directory. A workflow's
  arguments must be existing files and become its selection (the stub's
  `A_Args`, no stub change), so a selected-file workflow is testable on a
  fixture. Refused for Workflow Studio and `loop <name>`. Raw scripts get a
  documented convention (`files := A_Args.Length ? A_Args :
  ExplorerSelectedFiles()`) and an optional script-owned `/dry` — no generic
  dry-run flag.

### 2026-09-30 — agent developer experience (WP1, WP9 phase 1, WP10) — SHIPPED

From the document-extraction feedback (backlog items 1, 7 and 8; plan in
`docs\roadmap-extraction.md`). Details: "Written for an agent" in
`docs\architecture\mcp.md`.

- **Name clashes explain themselves.** `LOG := ...` at the top of a script
  fails because `Log` is an AutoHotkey built-in (reproduced with no include —
  a VK_ prefix would not have helped, so none was added). Every user-facing
  load error from the MCP (create/update/edit of macros, modules, bodies,
  workflow stubs; snippets; in-master clashes; `run_ahk_snippet` exit 2 and
  exit 3) now ends with a `Hint:` naming the owner — an AutoHotkey built-in,
  `lib\_Common.ahk line N`, the snippet's `Out()` — and the fix (rename, or
  move the code into a function). A v1-style `""` quote gets the `` `" `` rule.
- **Session instructions** for the MCP client: what is pre-included where,
  the taken names (generated from the libraries at start), the quote rule,
  edit/update-don't-recreate, and the path tokens. Tool descriptions for
  `run_ahk_snippet`, `create_hotkey_module`, `create_launch_macro` and
  `update_macro` point at them.
- **Which server is this?** Root `VERSION` (build-stamped with the commit and
  date), `health()` carries `version`, `install_root` and `server_stale`, and
  the new read-only `server_info` tool lists running VoiceKit servers and
  every client config that registers one (command + args, never `env`).
- **No user name in responses.** Every MCP response (and error) shows the
  profile and temp folders as `%USERPROFILE%` / `%TEMP%`, except authored
  source reads; path-taking inputs (including `run_workflow_batch` row
  values) accept that form back.
- **A snippet can no longer wedge on a warning.** v2's load-time warnings
  (an unset variable, unreachable code) are modal message boxes, so
  `Out(zz)` or a trailing `return` in `run_ahk_snippet` used to sit out the
  whole timeout with nothing reported. The prelude turns them off; an unset
  read now exits 3 naming the variable.

### 2026-09-30 — cleanup reviewer follow-ups — SHIPPED

- A legacy workflow under a tool's name no longer retires the tool's
  companion hotkey on delete (`DeleteWorkflowArtifacts`; RecordMySteps'
  shipped `^!+W` was the one at risk). The writer already refused such a
  delete outright; both sides are now pinned by a test.
- Log trims (`LogTrimIfOver`, `WfLogTrim`, Python `_log_trim_if_over`) write
  a temp file and move it over the log instead of delete-then-append.
- `stop_module` never calls a stop "graceful" when a pid couldn't be opened
  (`could_not_open`, `how: "exited"`), and checks a fully access-denied pid by
  the process scan instead of assuming it gone. `press_hotkey` waits out a
  reload hand-over and says "restarting" rather than "not running";
  `health()` carries `master_restarting`. A first-use seed of a live file is
  logged from Python like AHK logs it.
- `server.py`'s quiet cancel also patches `respond()`: a real race let a
  cancelled sync tool's late result trip "Request already responded to" (the
  wire test's one flake).
- A direct launch of `VoiceKit.ahk` that seeded the manifest exits as soon as
  its replacement is launched. The Theme placement helpers read the HWND
  before `Show`. The installer build lists tracked files with
  `core.quotepath=off` so non-ASCII paths ship.

### 2026-09-30 — cleanup batches A–E (the 2026-09-29 audit) — SHIPPED

The audit (`docs\roadmap-extraction.md` carries its roadmap) found three
start-stopping bugs and a list of drift; batches A–D2 fixed the bugs,
consolidated the duplicated helpers and closed the test gaps. Batch E was
hygiene:

- **Upgrades don't wire up newly shipped hotkeys — FIXED.** (Logged
  2026-07-27, below.) The per-user files are now split: git tracks
  `hotkeys\_index.default.ahk`, `bridge-map.default.txt` and
  `hotkeys\Snippets.default.ahk`; the live files are gitignored and never
  shipped. `SeedUserFiles` (`lib\_Common.ahk`, first step of
  `MasterPreflight`, so the launcher, every reload and the MCP all run it;
  mirrored by `voicekit_writer.seed_user_files`) creates a missing live file
  from its default and appends any shipped `_index` include / bridge-map line
  the live file lacks — keyed by module file, never duplicating or reordering
  user lines, never resurrecting a commented-out one, and holding a shipped
  hotkey back when its key is already taken. The RecordMySteps `^!+W`
  companion is the canonical case. Snippets are seeded only, never merged.
- The sample automations (ToggleTimer, MeetingNotes, MorningTabs, WorkLayout,
  CleanScreenshots, OpenPublicUserFolder) moved to `templates\examples\`;
  new installs no longer get key A taken by a placeholder.
- The build stages only index-tracked files, ships the defaults (never the
  live files), and `/validate`s the staged master before zipping.
- `.gitattributes` now matches the generators (LF for source and data, CRLF
  for `.bat`/`.cmd`/`.ps1`).
- `logs\errors.log` and `logs\created.log` are capped like
  `workflow-runs.log` (both writers).
- `mcp\README.md` documents all 29 tools (a conformance test keeps it so)
  and its security section names every immediate-effect tool.
- `CLAUDE.md` split into a rules file plus `docs\architecture\*.md`.

### 2026-08-12 — update_hotkey_module: full-file module rewrite over MCP — SHIPPED

Built from a pasted build spec asking for a read/update pair mirroring
`read_ai_prompt`/`update_ai_prompt`. The read half (`read_hotkey_module`, incl.
`bridge_key` and near-miss errors) and the splice (`edit_hotkey_module`) already
existed — the spec predated 2026-08-02 — so what actually shipped is the one
genuine gap: a full-file write that ROUND-TRIPS with read. A
`create_hotkey_module` replace wraps the passed code in a fresh generated
header, so restoring a banked backup or applying a whole-file rewrite meant
hand-stripping headers; `update_hotkey_module(name, code)` instead writes
exactly the file `read_hotkey_module` returns (the body, for an isolated
module), verbatim. Validate with byte-exact rollback; previous text banked in
the same `logs\module-backups\` slot a create replace uses, so
`read_hotkey_module(previous=True)` restores in one call (its note now says
so); no reload for isolated bodies, master reload + quarantine un-parking for
in-process modules. In-process code must still define the registered
`^!+<key>` combo (any modifier order) or the write is refused before touching
disk — the in-process file IS the key binding, and dropping it would strand
the hand-made Voice Access pairing. Deliberate deviations from the spec, per
existing repo decisions: previous code is banked + hashed, never echoed
(2026-08-02 token-sink measurement), and the backup lives in
`logs\module-backups\`, not a `.bak` beside the module.

Verified: `test_update_hotkey_module_replaces_verbatim_and_guards` (verbatim
write, rollback, bank survives a failed update, combo guard incl. reordered
modifiers, reload rules, empty/reserved/unknown guards).

### 2026-08-03 — Scrape feedback #9: worked web-scrape reference — SHIPPED (checklist COMPLETE)

Ninth and last item of `docs\feedback-web-scrape.md`.
`templates\web-scrape-body.ahk` is a complete, load-checked scraper body
distilled from the session's own 384-line fifth attempt: search term ->
keyboard walk of the results -> background-tab capture -> dedupe file ->
resumable queue, with varied pacing and a stop that answers both Esc and
`stop_module`. Half the original's length, because the machinery it
hand-rolled is now `lib\Browser.ahk` and `lib\_Common.ahk`. Its header names
what each guard is for, in the "its absence cost a failed run" form.

Two decisions worth recording:

- **It is served through the MCP** (`read_reference(name)`, catalogue when
  called bare) rather than pointed at on disk — the item-2 lesson again: an
  MCP-only client (Claude Desktop) has no filesystem access, so "it's in
  `templates\`" would be no answer. `create_hotkey_module`'s description
  points scraping jobs at it.
- **It is NOT a generator template.** Nothing fills it in; there are no
  `{{PLACEHOLDER}}`s. It lives in `templates\` for neighbourliness, and the
  five site-specific lines sit in one CONFIGURE ME block at the top.

Verified: `test_reference_bodies_are_readable_and_load` reads every
catalogued reference through the writer and load-checks it **as a body** —
building a `hotkeys\bodies\` layout with the three libs, since the file
carries a body's `..\..\lib\` include paths and would fail `/validate` in
place. A worked example that doesn't parse is worse than none. Full suite
green: 8 AHK suites + 31/31 conformance.

**All nine feedback items are now shipped.** The hourly loop that worked
through them ends here.

### 2026-08-03 — Scrape feedback #8: `read_module_status` — SHIPPED

Eighth item of `docs\feedback-web-scrape.md`. Its documentation half
(a `BodyStatus` line in `create_hotkey_module`'s description) shipped with
item 2; this is the tool.

`read_module_status(name)` **joins the two halves that answer "is it still
going, and how far in?"** — the status line the body published and whether
its process is alive. Neither alone is an answer: a fresh-looking line from a
body that died at 3 a.m. reads as progress, and a running body that has never
published reads as nothing happening. The response names which of the four
states you are in, and for a live body points out that a line which stops
getting newer means stuck, not done. Poll it instead of scheduling something
to notice a long run finishing — the workaround the report describes.

**The optional `BodyLog()` ring buffer was deliberately NOT built.** The
report marks it optional, and the two channels it would sit between already
exist: `BodyStatus` for "where am I now" (one overwritten line — cheap enough
to call every iteration) and, for anything a body wants to keep, a plain
`FileAppend` it already has. A third mechanism with its own trimming rules
and a second AHK-writes/Python-reads seam earns its keep only once something
actually needs replay, and nothing here does.

Verified: `test_read_module_status_joins_line_and_liveness` walks all four
states against REAL processes — never-ran, line-without-process (a body that
published then exited: the misleading case), running-with-line (both halves
plus `running_seconds`), and an unknown module raising. Full suite green:
8 AHK suites + 30/30 conformance.

### 2026-08-03 — Scrape feedback #7: `lib\Browser.ahk` + helper docs — SHIPPED

Seventh item of `docs\feedback-web-scrape.md` (theme 4 + theme 5.1).
Four incidents, four helpers, one new lib that `#Include`s `UIA.ahk` itself:

- **`BrowserEnsureDomain(hwnd, fragment, timeoutMs)`** — the "are you sure?"
  keystroke automation doesn't have. Reads the omnibox, navigates and polls
  if the fragment isn't there, false if it never arrives (an error page's URL
  won't contain it). This is what stops a query becoming a Google search.
- **`BrowserGrabPage`** — select-all/copy, retried once after `{Esc}` when the
  result looks like a stranded-omnibox URL (`BrowserLooksLikeUrlOnly`).
  **`BrowserUrl`** documents the ordering trap it recovers from.
- **`BrowserTypeVerified`** — find via `UiaFindEdit`, click for real, `{Esc}`
  the password-manager dropdown, select-all, type, read back.

**The readback got stronger than the report proposed, because the test caught
the report's version failing.** Verifying by select-all/copy checks *whatever
has focus*: with the pretend browser's `Esc` bouncing focus to the page, the
text landed in a different control and the check reported SUCCESS — the exact
false pass §4.3 exists to prevent. So verification now asks the element:
`UiaValueOnly(el)` (new in `UIA.ahk` — ValuePattern with no Name fallback,
since a check satisfiable by a label is not a check), with the clipboard
readback kept only for controls that expose no ValuePattern. `UiaValue` is
now a two-line wrapper over it.

Naming: everything carries the `Browser`/`Uia` prefix — a bare `TypeVerified`
in AHK's one shared namespace is a collision waiting to happen. Sends go out
at SendLevel 1, which real browsers can't distinguish but an AHK pretend
browser can hear — that is what makes the suite possible without touching a
real browser. §4.4's Tab-walk recipe stays documentation (site-specific).

Discoverability (theme 5.1) — the helper list now rides where an agent will
meet it: `create_hotkey_module`'s tool description lists all three libs with
their functions and the traps (`UiaFindEdit` for form fields; `UiaInvoke`
does nothing to many inputs; verify before Enter), and `run_ahk_snippet`
pre-includes `Browser.ahk` too.

New suite `tests\browser-selftest.ahk` (20 checks) against a separate
pretend-browser process that emulates `^l`/`Esc`/`Enter` and can stage an
unreachable site; 3 new UIA checks for `UiaValueOnly`. Full suite green:
8 AHK suites (browser 20, uia 79) + 29/29 conformance.

Two traps confirmed en route, both already in the traps list in spirit: a
control HWND passed to `ControlFocus` throws on a miss, and an uncaught throw
in a test pops a modal that reads as a timeout (the first version of the
strand check did exactly that); and `\U` inside a non-raw Python docstring is
a unicode escape — the tool-description edit broke `server.py`'s import until
the backslashes were doubled.

### 2026-08-03 — Scrape feedback #6: duplicate-instance bug — INVESTIGATED and FIXED

Sixth item of `docs\feedback-web-scrape.md`, and its one suspected
real bug: two `ScraperBody.body.ahk` processes ran at once despite
`#SingleInstance Ignore`. All three of the report's hypotheses were tested
with throwaway scripts; the evidence:

| Experiment | Result |
|---|---|
| E1 idle instance, second launch 1 s later | 1 process — detection works |
| E2 file REPLACED mid-run, then second launch | 1 process — hypothesis (a) **refuted**: a rewrite doesn't change the script path, and the path is the identity |
| E3 two launches with no gap | **2 processes — reproduced** |
| E4 instance blocked in a raw `DllCall("Sleep")` (no message pump), second launch 1 s later | 1 process — the busy-instance theory refuted too |

**Root cause:** `#SingleInstance` compares hidden-window titles, and a
starting script only creates that window once loading finishes. Two launches
inside that window-creation gap both look around, see nothing, and both
live. `press_hotkey` twice in quick succession (an agent retrying) fits the
gap comfortably. Hypothesis (c) — the launcher bypassing the directive — is
cleared by the same evidence: E1/E2/E4 all detect fine through the launcher's
plain `Run()`.

**Fix:** `BodySingleInstance(base)` in `_Common.ahk` — a kernel mutex
(`Local\VoiceKitBody_<Base>`), claimed atomically, so the second process
ALWAYS sees it regardless of timing. Loser exits 0 quietly (Ignore
semantics); handle held for process lifetime; a CreateMutex failure never
blocks real work. Generated bodies call it right after their include (both
generators, mirrored); the `#SingleInstance Ignore` directive stays as belt.
Existing bodies are untouched and can add the one-line call.

**Found en route, now in the traps list:** a v2 script with NO
`#SingleInstance` directive defaults to *Prompt* — the second instance sits
on a modal "replace it?" dialog. The first version of the mutex test omitted
the directive and its second instance wedged on that dialog before the mutex
line ever ran, which read exactly like the mutex failing. The shipped test
uses `#SingleInstance Off` so the mutex is proven ALONE: second launch of
the same base exits 0 before the body's code runs, the holder keeps running,
a different base sails through — all against real processes
(`test_body_single_instance_mutex`).

Full suite green: 7 AHK suites + 29/29 conformance.

### 2026-08-03 — Scrape feedback #5: `list_running` / `stop_module` — SHIPPED

Fifth item of `docs\feedback-web-scrape.md`. Stopping the harvester
meant PowerShell process-hacking by command-line substring — fragile, and far
outside the API. Now:

- **`list_running`** — every executing isolated-module body: name, pid,
  start time, running_seconds, and the latest `BodyStatus` line. Matching is
  anchored (our interpreter's basename + the `\hotkeys\bodies\*.body.ahk`
  path shape), not a loose substring.
- **`stop_module(name, grace_s)`** — graceful first, force-kill fallback,
  scoped to the module's own PIDs, never a name pattern.
- **The cooperative-stop convention the feedback asked to see documented**:
  `logs\body-stop-<Base>.flag`. Python write side `_body_stop_file`; AHK read
  side `BodyStopFile`/`BodyStopRequested` in `_Common.ahk` (same sanitize and
  root default as the BodyStatus pair — the two sides must derive the same
  name or graceful can never happen). `BodyStopRequested` CONSUMES the flag
  (one request = one stop) and `stop_module` deletes it in every path, so a
  stale flag can't kill the next press. Generated body headers now show the
  check (both generators, kept mirrored); existing bodies untouched — a body
  that never checks is force-killed after the grace period, no worse than
  before.

Verified: `test_list_running_and_stop_module` runs both paths against REAL
processes — a polite body (includes the real `_Common.ahk`, polls
`BodyStopRequested`) exits 0 within the grace and reports `how: graceful`,
which is the AHK-reads/Python-writes flag seam proven end to end; a body that
never checks reports `how: killed` with a nonzero exit; the flag never leaks.
Full suite green: 7 AHK suites + 28/28 conformance.

### 2026-08-03 — Scrape feedback #4: `run_ahk_snippet` — SHIPPED

Fourth item of `docs\feedback-web-scrape.md`. The session's "Tab
Probe" — 25 seconds of diagnostics — cost a real bridge key, `_index.ahk` and
`bridge-map.txt` lines, Voice Access pairing notes, and a `delete_automation`
call. `run_ahk_snippet(code, timeout_s)` runs AHK v2 once in a throwaway
process and costs nothing.

Shape worth keeping:

- **Zero path knowledge needed**: `lib\_Common.ahk` and `lib\UIA.ahk` are
  pre-included by absolute path, so `UiaFocused()` / `UiaDumpTree()` /
  `BodyStatus()` work on line one — the probes the feedback describes are
  one-liners now.
- **`Out(text)` is the report channel**, appending to a temp file the call
  returns as `output`. Deliberately not stdout: AutoHotkey is a GUI-subsystem
  exe and its stdout only works through a real redirect (the `AhkValidate`
  trap) — `/ErrorStdOut` load errors DO come back, as `errors`.
- **A trailing `ExitApp` keeps "runs once" true** even when the code declares
  hotkeys, timers or GUIs — a persistent script is a module's job, not a
  snippet's. cwd is the temp folder, so relative writes vanish with it.
- **A timeout kills the snippet but keeps the partial log** — for a wedged
  probe, what `Out()` said before the wedge is exactly the diagnostic.
  Bounded 1–120 s, default 15.
- The tool description points read-only probes at `inspect_focus` /
  `dump_uia_tree` first, and reminds that snippet code really drives the
  desktop.

No AHK-side change at all — the preamble is generated text, so the five-way
step lockstep and the selftests are untouched. Verified:
`test_run_ahk_snippet_runs_and_reports` (output round trip, ExitApp code
pass-through, lib pre-include proven via `UiaControlTypeName`, load-error
reporting, timeout-with-partial-log, empty-code guard). Full suite green:
7 AHK suites + 27/27 conformance.

### 2026-08-02 — Scrape feedback #3: `edit_hotkey_module` splice — SHIPPED

Third item of `docs\feedback-web-scrape.md`. Most of the session's
five body rewrites changed ONE function (the tile-matching predicate), and
each cost a full-body resend. `edit_hotkey_module(name, old_string,
new_string)` is the file-Edit-tool answer: old_string must match the current
code exactly once (0 matches and ambiguous matches are distinct errors;
whitespace exact; CRLF is normalized to LF first so a body the user touched
in Notepad still matches an agent's `\n` strings).

Safety and semantics worth keeping:

- **The edited file must still load** — `/validate` + rollback, proven in the
  test with a real parse-breaking splice. For an in-process module that guard
  is mandatory (the master includes it); for a body it turns a wasted press
  into an immediate error.
- **A body edit is live with NO master reload** — the body runs fresh on each
  press. Only an isolate=False edit reloads. (A replace always reloads; for
  the iterate-on-a-scraper loop this is the faster path twice over.)
- **Undo is the same call with the strings swapped** — a splice is its own
  inverse, so there is deliberately no backup file like the replace path
  keeps, and no `replace_all` option either (the feedback asked for an
  exact-match splice; uniqueness-or-error is the whole contract).
- Reserved names (`Snippets`) and missing modules are refused; the response
  carries `body_sha256`/`body_length` so an agent can confirm state without
  re-reading.

Verified: `test_edit_hotkey_module_splices_and_rolls_back` (splice, all five
guards, real-rollback, undo round trip, and the reload rule for both module
kinds — the temp root seeds `lib\_Common.ahk` so body validation resolves its
include). Full suite green: 7 AHK suites + 26/26 conformance.

### 2026-08-02 — Scrape feedback #2: replace echoes a hash, not the whole body — SHIPPED

Second item of `docs\feedback-web-scrape.md`. Replacing a hotkey
module returned the ENTIRE previous body in the response, so iterating on a
~300-line body five times paid for the old body's length every single time —
measured as the largest token sink of the session that produced the report.

Shipped: a replace now banks the overwritten file in
`logs\module-backups\<Base>.prev.ahk` (one per module, one step deep, written
only on a replace that succeeded — a failed load rolls back and leaves the
previous backup pointing at the last real overwrite) and returns
`previous_body_sha256` / `previous_body_length` / `previous_body_first_lines`
/ `previous_body_backup`. The undo promise survives THROUGH THE MCP SURFACE:
`read_hotkey_module(name, previous=True)` returns the banked version — the
feedback assumed plain `read_hotkey_module` could recover it, but that reads
the NEW body after a replace, and an MCP-only client (Claude Desktop) has no
filesystem access to the backup path, so without the parameter the hash-only
response would have quietly killed undo. Delete removes the backup with the
module. `update_ai_prompt` still echoes its previous prompt — deliberately;
prompts are short and it is a different tool.

Rode along (noted under item 8, which stays open for `read_module_status`):
the `create_hotkey_module` tool description now says long-running bodies
should report progress via `BodyStatus()` — the one-line doc fix §1.2 asked
for.

Verified: `test_hotkey_replace_returns_hash_not_body` (hash/length/lines
match the pre-replace read, backup round-trips exactly, no backup before a
first replace, delete removes it), and the older replace test now proves undo
via the new path. Full suite green: 7 AHK suites + 25/25 conformance. Also
fixed en route: the item-1 conformance test now `wait()`s for its target
process after `terminate()` — cleanup of the temp dir could race the dying
process's file handle (measured: one flaky failure in the first full-suite
run).

### 2026-08-02 — Scrape feedback #1: `inspect_focus` / `dump_uia_tree` — SHIPPED

First item of `docs\feedback-web-scrape.md` (the web-scraping
session's report; the rest of its checklist is being worked through
item by item). The agent driving that session was blind: to learn what a
focused listing tile calls itself it had to create, register and delete a
throwaway "Tab Probe" hotkey module — a real bridge key spent on one question,
"what am I looking at?".

Shipped as two read-only MCP tools backed by one committed probe script:

- **`inspect_focus`** — the focused element as UIA sees it (name, control
  type, value, rect, enabled, automation id), up to three ancestors, and the
  foreground window's title/class/exe. The tool description says why it
  matters: a focused element's accessible name routinely differs from its
  copied-text form, and matching against the wrong one is the classic
  silent-miss (measured in the session: tiles say
  `<title>, $price, <City>, ST, listing <id>` when focused, but
  `<title> in <City>, ST` when copied).
- **`dump_uia_tree`** — a window's tree as an indented `Type "Name" <id=…>`
  outline, with `max_depth` / `max_lines` / `name_filter`, all bounded by the
  node budget so a browser tree costs a capped report, never a stall.
- **`mcp\uia_probe.ahk`** — runs out of process (the UIA rule), reports to a
  temp FILE (AutoHotkey's GUI-subsystem stdout is only trustworthy through a
  real redirect), and an `error=` line is an answer, not a crash.
- **`lib\UIA.ahk` grew the structural walkers** the probe needed: `UiaParent`
  / `UiaFirstChild` / `UiaNextSibling` on the raw-view TreeWalker (raw view
  deliberately — Find* match the full tree, so a control-view dump could hide
  the very element a find would return), `UiaControlTypeName`, `UiaDumpTree`.
  New verified offsets, all taken from the SDK header and then measured:
  IUIAutomation 16 get_RawViewWalker; IUIAutomationTreeWalker 3
  GetParentElement, 4 GetFirstChildElement, 6 GetNextSiblingElement.

Deliberately NOT built: the feedback's optional `screenshot()` — image
plumbing far beyond "what am I looking at", and the two shipped tools are
what collapsed its debugging loop.

Verified: 25 new checks in `tests\uia-selftest.ahk` (76 total — every new
offset exercised, parent chain climbs to the window element, caps and filter
proven) and two new conformance tests, including a real end-to-end dump of a
throwaway GUI in another process. Full suite green: 7 AHK suites + 24/24
conformance.

From building and debugging a Chrome-driving scraper (hotkey body + `lib\UIA.ahk`)
against a public records site. Every item cost real failed runs.

- **1. The engine was blind in modern Chrome.** Element steps went through MSAA
  only, and current Chrome publishes **no page content** there — measured, an MSAA
  dump of a data-rich Chrome window gave ~109 descendants, all browser chrome; the
  same window over UIA gave the whole page. This closed the earlier open item B,
  which proposed a *diagnostic* ("your browser isn't exposing page content"). Once
  the measurement came in, a diagnostic was the wrong fix: it explains the failure
  instead of removing it. `WfFindElement` now tries **Acc first, then UIA**,
  interleaved in short passes so the total budget stays the 3 s it always was and
  browser clicks don't pay 3 s of futile MSAA walking first. Conditions
  (`elementexists`, `textvisible`) split their short budget the same way. No steps
  file changes; saved workflows that stopped working start working again.
- **2. Randomness primitives.** `wait|600-1400` pauses a random amount in that
  span, and named-element clicks land a few pixels off centre (clamped inside the
  rect, so a click can never miss; position-only clicks, drags and hovers stay
  exact). A looped workflow with metronome timing and pixel-identical clicks is
  the cheapest bot signal there is. Off switch: `[Workflow] ClickJitter` in
  `logs\settings.ini`, surfaced as the Studio's fifth checkbox.
- **3. Finding the right element.** `UiaFindAll`, an `occurrence` parameter, and
  int-property conditions (`UiaIntCondition` + `UiaAndCondition`) giving
  `UiaFindEdit` / `UiaFindOfType`. The trap is real and now reproduced in the
  self-test: a label and its input share one accessible name, `UiaFind` returns
  the label, and `UiaValue` falling back to the Name means nothing about the
  result tells you so.
- **4. `UiaTextPresent` + `UiaDumpText`.** Reading a page no longer means `^a`/`^c`
  (focus-dependent, clobbers the clipboard). Both bounded like `AccNodeOnce`.
- **5. `UiaClickCenter` / `UiaClickEl`.** Invoke is right for buttons, wrong for
  form fields — it moves no mouse, focuses nothing, and many inputs expose no
  InvokePattern, so it silently does nothing. These click for real and restore the
  caller's `CoordMode`.
- **6. Body status channel.** `logs\body-status-<Base>.txt`, written with
  `BodyStatus()`, read by the home window (with "how long ago") and by
  `list_automations`. A body that runs for hours could previously only talk to a
  ToolTip. Generated bodies now include `_Common.ahk` and carry the example.
- **7. The Git Bash `/ErrorStdOut` quirk** — documented in CLAUDE.md's traps
  section rather than worked around: from MSYS it exits 2 with empty output even
  for a good script. `AhkValidate` goes through `cmd /c` and is unaffected.

Also shipped as a **guard, not just a doc line**: the documented "never point UIA
at your own process" deadlock is refused at all three entrances — `UiaFromWindow`
(own-process window), `UiaFromPoint` (point over one), `UiaFocused` (one is
foreground) — each returning a quiet `""` instead of wedging. Every other
window-scoped call funnels through `UiaFromWindow`.

The danger notes from the report (never search-and-click a generic name like
"Close"; password-manager menus eat Enter/Tab; verify form input by reading it
back; detect pages by landmark text, not field names) are recorded in CLAUDE.md.

Found en route, by the new tests: `UiaJitter(max, extent)` — a **parameter**
shadowing the `Max()` built-in, which load-checks clean and fails at run time with
"Integer has no method named Call". Same namespace family as the earlier
`WfLogDir`/`wfLogDir` collision; both are in the traps list now.

Two new suites (`engine-hybrid-selftest` with its own target process,
`engine-pacing-selftest`), 25 new UIA checks including the own-process guard, and
two new conformance tests (the `wait`-range guard, and the body-status
AHK-writes/Python-reads seam). Full suite: 209 AHK checks + 22/22 conformance.

### 2026-08-01 — run evidence (#1 batch success lies, #2 no run log, #5 "no data yet") — SHIPPED

Three symptoms, one cause: **a run left no evidence**. `lib\LoopRunner.ahk` called
`ExitApp()` unconditionally, and the MCP's only success signal was that exit code —
so a batch that failed at step 7 and collected nothing reported `exit_code 0`,
`"Finished cleanly"`. The reason string existed the whole time; it went into a
MsgBox and was dropped.

Shipped:

- **A run record** — `logs\workflow-runs.ini`, one section per workflow, with
  outcome (ok / failed / stopped / cancelled / error), the failing step's number,
  description and reason, step and pass counts. Written **before** the failure
  popup, so a caller that gave up waiting can still see what happened.
- **A run log** — `logs\workflow-runs.log`, one line per step, rolling (newest
  half kept at 1 MB). Steps are logged **as written**, not with `{{Name}}`
  resolved: an ask answer may be a password.
- **Every failing step funnels through `WfRunFail`**, so ok/failed/stopped/
  cancelled are distinct instead of one bare `false`.
- **Meaningful exit codes** from `LoopRunner.ahk` (0/1/2/3), and `run_workflow_batch`
  / `run_automation` now report `ok`, `outcome`, `failed_step`, `reason`,
  `passes_done`/`passes_total` and a step `trace` — with a `since` stamp so a
  stale record can't be reported as this run's.
- **Quiet mode for headless batches** — the failure popup and the "Done, open it
  now?" prompt become TrayTips. A modal blocks *inside* the loop process, which is
  the other half of why `proc.wait()` said "finished cleanly".
- **`read_workflow_sheet` tells the three states apart** — never ran / ran and
  failed / ran but collected nothing — and always carries `last_run`.

Verified end to end: a failing 2-row batch reports `ok:false`, `failed_step:2`,
the reason and a 5-line trace, exit 1; a passing 2-row batch reports `ok:true`,
2/2 passes, exit 0; all three empty-sheet notes differ. 34 new engine checks and a
conformance test across the AHK-writes/Python-reads seam (`IniWrite` emits
UTF-16LE with a BOM); full suite 130 AHK checks + 20/20 conformance.

Found en route: `WfLogDir()` collided with a `wfLogDir` global — the shared
case-insensitive namespace trap, caught by the suite, fixed by renaming the
variable `wfLogFolder`.

Details in CLAUDE.md (engine bullet, "Run log and run record"; the MCP section).

### 2026-07-31 — #1 (blast radius) and #3 (workflow variables) — SHIPPED

**#1.** Named the three ways a module actually kills the master and fixed each:
won't-compile → `ReloadMasterNotify` load-checks and quarantines before every reload,
plus `VoiceKitLauncher.ahk` for boot; throws → `OnError` logs instead of leaving a
modal dialog; crashes hard → `lib\Watchdog.ahk` restarts from outside (heartbeat-based,
with crash-loop safe mode), and new custom module code runs out-of-process in
`hotkeys\bodies\`. Health now rides on **every** MCP response. Note: wrapping bodies in
`try/catch` — the literal ask — only covers the middle case; the crash that started this
was uncatchable by design.

**#3.** `{{Name}}` values in workflows, sourced from every ask label, collect label and
the new `set` step, with `{{clipboard}}/{{date}}/{{time}}/{{datetime}}` built in. No
on-disk format change and unknown names stay literal, so existing workflows are
untouched. Loop and MCP batch rows feed values for free.

Verified end to end: quarantine of a genuinely broken module, watchdog recovery of a
killed master (~23 s), clean-exit standdown, crash-loop safe mode, a crashing isolated
body leaving the master untouched, 26/26 engine checks for values, 17/17 conformance.

Details in CLAUDE.md ("Surviving a bad module", "Isolated module bodies", "Named values").

### 2026-07-31 — #2 (modules can't be overwritten) — SHIPPED

`create_hotkey_module` now **replaces in place** on an existing name, like
`create_workflow` — no more delete-confirm-recreate, no more name sprawl. The replace
keeps the module's bridge key (its Voice Access pairing is manual and unrecreatable),
adds no duplicate registry lines, switches a quarantined `#Include` back on, rolls back
on a failed load check, and returns `previous_body` so an unwanted overwrite is undoable.
Added `read_hotkey_module` so the loop is read → edit → replace rather than rewrite-blind.
`Snippets` is reserved (overwriting it would wipe every snippet).

Also fixed while in here: MCP deletes were stripping the UTF-8 BOM from `bridge-map.txt`
and `hotkeys\_index.ahk`, while the AHK side of the same operation preserves it — a
silent write-side parity break, now matched and covered by a conformance assertion.

Details in CLAUDE.md ("Modules are replaceable").

### 2026-07-31 — #4 (static waits and blind steps) — SHIPPED

New `waitfor` step: waits until something is actually true, continues the instant it is,
and on timeout fails saying *what never happened* instead of pressing on. Conditions are
shared with `if` via `WfEvalCond`, so the two vocabularies can't drift — element appears
/ disappears, window opens / closes, **text visible / not visible**, and (waitfor-only)
**clipboard changed**. Timeout defaults to 10 s and lives in paramC beside the condType.

`textvisible` is the "find matched nothing" detector the note asked for: a
case-insensitive substring search over the window, for when you know the words on screen
but not any element's exact name.

Measured on a throwaway window: element-appears returned in 1219 ms (not its 15 s
timeout), element-disappears in 1954 ms, clipboard-changed in 937 ms.

Details in CLAUDE.md (engine bullet, "Event waits / `waitfor`").

### 2026-07-31 — #5 (take-what-you're-given hotkeys) — SHIPPED

The pool now ends with punctuation — `[];',./-=\` — so `[` is available, and you can
**ask** for a key instead of being handed one: MCP `create_hotkey_module(key='[')`, and
New Automation's hotkey dialog offers the free list in a dropdown rather than assigning
silently. A taken key is refused by name; a replace keeps the key it already had.

Each symbol was measured rather than assumed: generated module loads, `Hotkey()`
registers it, and a synthesized SendLevel-1 press actually fires it. `"`, backtick, `|`,
Space and Enter failed one of those and stayed out.

**Found and fixed en route:** the AHK isolated-module generator emitted a broken file —
single-quoted AHK strings still process backtick escapes, so `` `n `` became a real
newline and left a `TrayTip("…` unterminated. New Automation → Custom code could not
create a module at all (it failed its own load check, so nothing broken was ever wired
in). The Python generator was unaffected, which is why every earlier MCP test passed —
a genuine two-implementation parity break. Conformance now byte-compares the two pools.

Details in CLAUDE.md ("Choosing a key", and the new backtick trap).

### 2026-08-01 — #6 (ship a UIA helper) — SHIPPED

`lib\UIA.ahk`: find by Name or AutomationId, read Name/Value/rect/enabled, set a
value outright via ValuePattern, invoke via InvokePattern (falling back to a click),
element-from-point, focused element, wait-for. Everything returns empty instead of
throwing, so a module built on it can be wrong without being fatal.

Every vtable offset is written down next to the interface it belongs to and exercised
by `tests\uia-selftest.ahk` — 30 checks, run against a **separate** target process.

Two things learned the hard way and now documented rather than rediscovered:

- **UIA against your own process hangs.** It calls back into the provider on the
  thread already blocked inside the UIA call. Timing-dependent: a small probe passed,
  the fuller test wedged forever. No timeout, nothing to catch. Automate other apps.
- A VARIANT argument is passed **by reference** on x64 — same trap as `accLocation`
  in Acc.ahk.

The workflow engine deliberately does NOT use it: the engine stays on MSAA so
recording and playback share one path. This is an escape hatch for hand-written
modules, and it belongs in a module body (out of process), never in VoiceKit.ahk.

Details in CLAUDE.md ("lib\UIA.ahk — the UI Automation escape hatch").

---

## 2026-07-31 — session notes (module authoring via MCP)

Six issues surfaced while hand-building hotkey modules that use MSAA/UIA. Ordered
roughly by impact. **All six are done — see above.**

### 1. One bad module kills the entire resident master — ~~HIGH~~ DONE

**What happened.** An MSAA bug in a single injected module didn't just fail on its
own: it took down *every* always-on hotkey and snippet the user owns, and the master
stayed dead until it was manually restarted.

**Why it matters.** A per-module authoring mistake becomes a whole-layer outage, and
nothing surfaces that it happened — the user finds out when a hotkey silently does
nothing.

**Proposed fix.**
- Wrap or isolate injected module bodies so a Critical Error in one can't nuke the
  layer.
- Report master health in **every** tool response, not as an occasional aside.

**Where this lives.** `VoiceKit.ahk` (resident master), `hotkeys\_index.ahk` (include
manifest), `mcp\server.py` (tool responses).

### 2. Modules can't be overwritten, but workflows can — ~~HIGH~~ DONE

**What happened.** The asymmetry forced delete-confirm-recreate cycles. Five throwaway
modules got churned through in one evening, partly because *replacing* a module costs
more than *creating a new one* — which produced real name sprawl.

**Why it matters.** The cheapest action should be the correct one. Right now it isn't.

**Proposed fix.** Give modules the same re-create semantics as workflows, or add an
explicit update call.

**Where this lives.** `mcp\server.py` (`create_hotkey_module`), `mcp\voicekit_writer.py`.

### 3. No variables in workflows — ~~HIGH~~ DONE

**What happened.** `ask` answers are typed at one position and the clipboard is the
only carrier, so using a single value in two places forced extra Excel↔Chrome round
trips.

**Why it matters.** Called out in the notes as *the single biggest capability unlock
available*.

**Proposed fix.** Named values — settable from `ask`, `collect`, or the clipboard, and
usable inside `text` / `keys` / element-name fields.

**Where this lives.** `lib\Workflow.ahk` (`RunWorkflowSteps`, the inline `ask`/`collect`
cases). Note this touches the three-way lockstep: engine, `voicekit_writer.STEP_TYPES`,
and `server.py`'s `WorkflowStep` schema — plus `DraftSystemPrompt`/`ParseDraft` in
`macros\NewAutomation.ahk` if step semantics change.

### 4. Static waits and blind steps — ~~MEDIUM~~ DONE

**What happened.** Milliseconds were hand-tuned by trial, and the workflow still can't
detect "find matched nothing" before typing into the void.

**Why it matters.** Workflows fail *fast* instead of failing *safe*.

**Proposed fix.**
- Event waits: window-changed, element-appeared, clipboard-changed.
- Richer `if` conditions: text visible, element exists.

**Where this lives.** `lib\Workflow.ahk` — `WfEvalCond` (currently `winexists` /
`winnotexists` / `elementexists` / `elementnotexists`), `WfSleep`, `WfWinWait`. Any new
condition must keep honoring the `wfRunAbortCheck` abort hook.

### 5. Hotkey allocation is take-what-you're-given — ~~LOW (cheap)~~ DONE

**What happened.** Allocation hands out letters and digits only. The user wanted `[`
and there was no path to it.

**Proposed fix.** An optional requested-key parameter, validated against the free list.

**Where this lives.** `BridgeKeyPool()` / `BridgeFreeKeys()` in `lib\_Common.ahk`
(source of truth), mirrored by `BRIDGE_POOL` in `mcp\voicekit_writer.py` — both sides
must change together.

### 6. Ship a UIA helper library that modules can include — ~~MEDIUM~~ DONE

**What happened.** ComCall vtable offsets were hand-rolled, and that's what crashed the
master while learning which approach actually works.

**Why it matters.** Nobody should have to pay that cost twice — and item 1 means paying
it is expensive.

**Proposed fix.** A shipped UIA helper in `lib\`, alongside the existing MSAA wrapper
(`lib\Acc.ahk`), that modules can `#Include`.

---

---

## Previously logged

### Upgrades don't wire up newly shipped hotkeys

The installer's upgrade guard preserves `_index.ahk` and `bridge-map.txt`, so a **new**
shipped companion hotkey (e.g. `Ctrl+Alt+Shift+W` → RecordMySteps) never registers on an
upgraded machine — dead key, and the allocator may hand that key away to something else.
Diagnosed live on a second machine on 2026-07-27 and fixed there by hand.

**FIXED 2026-09-30** (see the top entry) — by the per-user file split and
`SeedUserFiles`, a data-driven version of the agreed fix.

*Originally agreed fix:* A `VoiceKit.ahk` startup self-heal that appends missing
shipped-companion lines, mirroring the existing Start-Menu self-heal.
