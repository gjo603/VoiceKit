# VoiceKit for Claude

This folder lets Claude (Claude Desktop or Claude Code) build and run VoiceKit
automations for you: you describe what you want in plain words, and Claude
makes the workflow, snippet, hotkey or launch macro and can try it out. It is
an optional add-on — Workflow Studio and New Automation work the same without
it. Everything stays on your PC: Claude talks to a small local program (an MCP
server) that only it starts, with no listening port and no cloud service of
its own.

## Connect

1. Open **VoiceKit Home** (say "open voice kit"), or right-click the VoiceKit
   tray icon.
2. Click **Connect Claude**. The Connect Claude window opens.
3. Click **Connect**.

The first time, Connect sets everything up (a minute or two): it finds
Python, makes VoiceKit's own Python environment, installs the packages the
server needs, starts the server once to check it, and then adds VoiceKit to
Claude Desktop and Claude Code — whichever of them is on this PC. **No file
ever needs editing**: Claude Desktop's settings file is backed up and changed
for you (every other setting in it is kept), and Claude Code is set up for
your user with its own `claude` command.

The window shows three lines and, under them, what to do next:

| The window says | What to do |
|---|---|
| VoiceKit server: **Not set up yet** | Click **Connect**. |
| VoiceKit server: **Not ready** | Click **Connect** to repair it. The note says what is wrong. |
| All three lines: **Couldn't be checked** | Click **Test Connection** to try the server, or **Connect** to repair it. |
| VoiceKit server: **Ready** | Nothing — the server is fine. |
| Claude Desktop / Claude Code: **Not connected** | Click **Connect**. |
| … **Connected to another copy of VoiceKit** | Click **Connect** to point it at this copy. |
| … **Not installed** | Nothing, unless you want that app. With neither installed: install Claude Desktop from claude.ai/download, open it once, then click Connect. |
| … **Connected** | Done. |

After connecting, **restart Claude Desktop** when the window asks you to: quit
it from its tray icon (right-click it, then Quit) and open it again — closing
the window is not enough. In Claude Code, start a new session.

If setup stops, the window says why in one sentence and what to click next
(often **Install Python** or **Open Log**) — see [Troubleshooting](#troubleshooting).
A click while a step is still running is kept and runs next ("One moment —
the last step is still running. Connecting next…").

**Disconnect** removes VoiceKit from both Claude apps (it asks first). It only
removes entries that point at this copy of VoiceKit.

## Check it works

Click **Test Connection**. It starts the server the way Claude does and
counts its tools: "Working — N tools ready." means Claude can use it.

Then ask Claude something that uses VoiceKit, for example:

> "What VoiceKit automations do I have?"

Claude should answer from VoiceKit (it calls `list_automations`) with your
workflows, macros, hotkeys and snippets and the exact phrase to say for each.

## Things to ask Claude

- **A workflow:** "Make a workflow called Morning Setup that opens Notepad,
  waits for its window, types 'stand-up notes', then snaps it to the left half
  of the screen." Then say **"open morning setup"**.
- **A file workflow:** "Make a workflow that waits for a new PDF in my
  Downloads, renames it to today's date plus the client name I type in, and
  moves it into C:\Clients\{{Client}}."
- **A snippet:** "Make a snippet so typing /addr types 1 Main Street,
  Springfield."
- **A hotkey:** "Make a hotkey module called Toggle Timer that starts and stops
  a timer and shows the time." Claude gives you the one-time Voice Access
  pairing steps; that part you do by hand.
- **A batch:** "Run my Send Invoice workflow once for every row of
  Invoices.xlsx where column B is empty — show me a dry run first."
- **Testing:** "Do a dry run of Morning Setup and tell me what it would type
  and click."
- **Fixing something broken:** "My Split Pages tool stopped working — read the
  error log and fix it." / "Rename Selected Files did nothing — what happened?"
- **Finding names on screen:** "What is the Save button called in this
  window? I want a workflow to click it."

Claude changes an existing automation in place rather than deleting and
re-creating it, so a hotkey keeps its key and its Voice Access pairing.

## Security

**VoiceKit's tools create and run code with your privileges.** That is what
VoiceKit is for, but over this connection an AI decides when to call them, so
treat it accordingly.

### What Claude can see

Tool results go to Claude, and so to Anthropic. That includes your automation
names and code, log lines (`read_log`), workflow sheets (`read_workflow_sheet`)
and a batch's dry-run preview of cell values (`run_workflow_batch`), on-screen
text (`inspect_focus`, `dump_uia_tree`), what a snippet or program prints
(`run_ahk_snippet`, `run_process`), and VoiceKit's own processes' command lines
(`list_processes`). If the screen or the files hold client data, assume it can
end up in the conversation.

**Masking** hides file and folder names. Your profile folder always shows as
`%USERPROFILE%` and the temp folder as `%TEMP%`, so your Windows user name
never reaches Claude. On top of that, with masking on (the default), every
file and folder name under your profile becomes a token that keeps its type:

```
%USERPROFILE%\Documents\<dir#1c2e>\<file#3a9f>.pdf
```

The well-known folders (Desktop, Documents, Downloads, Pictures, …, OneDrive,
AppData), the VoiceKit folder and everything in it, and program folders stay
readable — so don't name an automation after a client. Tokens are the same
every time, so Claude can still say "page 7 of `<file#3a9f>.pdf` failed", and
when Claude passes one back to a tool that acts on it, it is turned back into
the real name on this PC. `reveal` shows one real name when Claude needs it;
each reveal is written to `logs\privacy-audit.log` (the token and the time,
never the name). `check_path` tells whether a masked path exists without
revealing anything.

The three masking choices, as the Connect Claude window words them under
**Hide file and folder names from Claude**:

| Choice | Setting | What it does |
|---|---|---|
| Yes (recommended) | `paths` | Names under your profile (and the folders you add) become tokens. |
| Yes, and ID numbers too | `strict` | As above, plus SSNs (`123-45-6789`) and EINs (`12-3456789`) become tokens that can never be revealed. |
| No | `off` | Only `%USERPROFILE%` / `%TEMP%` are shortened; names are shown. |

**Masking is not data-loss prevention.** It stops names leaking by accident in
listings, errors and logs. A snippet that prints a document's contents, a
screen read of a client's form, or a client name that never appears in a path
is sent as it is. Code Claude saves is never masked when it is read back, so
it should never hard-code a client's name — a workflow keeps that part a
`{{value}}` you type in. `read_reference('privacy')` has the details.

**Passwords are never taken or shown.** An input whose name says password,
passcode, passphrase or PIN is asked for on your screen, in a masked box, each
time the workflow runs. Claude can't pass one in, read one back, put one in a
batch, or save a suggested answer for one, and every log and run record shows
`(hidden)` in its place.

### What Claude can do on your PC

These tools have an **immediate effect**:

- `run_ahk_snippet` — runs AutoHotkey code on your desktop right now;
- `run_process` — runs any program with your privileges (a background job
  keeps running until it ends, its time limit runs out, or `stop_job` ends it);
- `stop_job` — ends a background job and everything it started;
- `ensure_python_env` — downloads Python packages from the package index into
  a separate environment under `tools\python\`, which a hotkey module can use;
- `run_automation` and `run_workflow_batch` — run an automation now, including
  a loop that repeats until you stop it;
- `press_hotkey` — presses a registered VoiceKit hotkey (only keys in the
  bridge map, never arbitrary keys);
- `stop_module` — ends a hotkey module's running program;
- `update_macro`, `edit_macro`, `edit_hotkey_module`, `update_hotkey_module` —
  change code that is already tied to a voice phrase or a key, so the next
  "open …" or key press runs the new code (with `draft=True` a module's change
  goes into a draft no key press runs, and `enable_module` makes the draft
  live);
- everything that reloads VoiceKit: `create_hotkey_module`, `create_snippet`
  (a new snippet fires as soon as you type it), and `delete_automation` for
  hotkeys and snippets.

`create_launch_macro`, `create_workflow` and `create_ai_action` only act when
you (or `run_automation`) trigger them later. An AI action sends the selected
text to OpenRouter under your own key when it runs; creating one calls no
network.

Every script Claude writes is load-checked before it is kept, and a failed
check changes nothing — but that only proves the code loads, not that it is
safe. There is deliberately no list of allowed commands. A create, edit or
update reply may also carry `warnings`: code that loads but fails when it runs
(a variable named like the function it calls, `s := S(v)`; one variable
written in two casings; `base:` in an object literal). They are advice; the
code is saved either way.

**What you should do:**

1. **Keep Claude's tool-approval prompts on** for VoiceKit. Read what a
   `create_*` / `update_*` / `edit_*` call will save, what `run_ahk_snippet`
   and `run_process` will run, and approve `run_automation`, `press_hotkey`,
   `stop_module` and `stop_job` knowingly.
2. **Watch the tool calls** in a conversation where Claude reads untrusted
   content (a web page, an email, a file): hidden instructions in it could
   ask Claude to make or run an automation.
3. **Don't put secrets in automations.** They are plain text on disk, and the
   read tools show them to Claude.

The server's packages come from the Python package index (`fastmcp>=3.4,<4`,
`mcp`, `openpyxl`; tested versions in `constraints.txt`). It makes no network
call when it starts (no update check).

## Settings

The Connect Claude window has three settings. **Save Settings** writes them;
they apply to Claude's next request.

- **Hide file and folder names from Claude:** Yes (recommended) / Yes, and ID
  numbers too / No — see [What Claude can see](#what-claude-can-see).
- **Also hide names inside these folders (separate them with ;):** folders
  outside your profile where client files live, such as `D:\Clients` or
  `\\server\clients`; **Add Folder** picks one. Desktop, Documents and the
  other known folders that Windows redirects to another drive or a server are
  hidden automatically.
- **Longest wait for one request (seconds):** 5 to 230, normally 50. No call
  waits longer; longer work runs in the background. After changing it,
  Claude's tool list shows the new number once Claude reconnects.

For people who want the file: the settings live in `logs\settings.ini` in the
VoiceKit folder. No tool can change them — only that window and the file.

| Section | Key | Values |
|---|---|---|
| `[Privacy]` | `Mode` | `paths` (default), `strict` or `off`. A word VoiceKit doesn't know reads as `strict`; a key written twice reads as the strictest. |
| `[Privacy]` | `MaskRoots` | Extra folders to mask, `;`-separated full paths. |
| `[Privacy]` | `AllowBlanketUnmask` | `1` lets a tool show a whole answer unmasked (`unmask=True`). Default `0`: only named tokens can be shown. Not in the window. |
| `[MCP]` | `MaxWaitSeconds` | 5 to 230; default 50. |

## Troubleshooting

**Claude doesn't list VoiceKit.** Open Connect Claude and read the status
lines. Click **Connect** for any app that says Not connected or Connected to
another copy. If it says Connected, restart the app: quit Claude Desktop from
its tray icon (right-click it, then Quit) and open it again, or start a new
Claude Code session. **Test Connection** says whether the server itself
starts.

**"Python 3.10 or newer isn't installed."** Click **Install Python**. It opens
the setup window, which offers to install Python 3.12 for you (through
winget), or install it yourself from https://www.python.org/downloads/windows/
(tick "Add python.exe to PATH"). When the setup window closes, Connect Claude
checks again by itself and says what changed; then click **Connect**.

**Setup failed.** The window gives one sentence and, where it helps, an
**Open Log** button. The full story is in `logs\mcp-setup.log` in the VoiceKit
folder (for an installed copy, `%LOCALAPPDATA%\Programs\VoiceKit\logs\`). The
setup's exit codes:

| Code | Meaning | Fix |
|---|---|---|
| 0 | Set up, and at least one Claude app is connected. | — |
| 10 | No Python 3.10 or newer was found. | Install Python (above). |
| 11 | VoiceKit's Python environment couldn't be created. | Open Log; install Python 3.12 from python.org and click Connect. |
| 12 | Installing the packages failed. The log's `Likely cause:` line says why: `locked` (usually Claude Desktop holding the files), `network`, `python` (no packages for this Python yet) or `other`. | Locked: quit Claude Desktop from its tray icon, then Connect. Network: check the internet connection. Python: install Python 3.12. |
| 13 | The server was set up but didn't pass its self-check. | Open Log. |
| 14 | Set up, but neither Claude Desktop nor Claude Code was found. | Install Claude Desktop from claude.ai/download, open it once, then Connect. |
| 15 | Set up, but connecting to a Claude app failed. | The window shows each app's reason (a settings file that isn't valid or is read-only, for example). Fix that, then Connect. |
| 16 | Another setup is already running. | Give it a minute, then Connect. |

Running setup again is always safe: a client that is already connected is
left alone, and a broken Python environment is rebuilt.

**VoiceKit's tools appear twice, or one is missing.** Ask Claude to call
`server_info`. Each registration starts its own server, so two entries in one
app mean two sets of tools; `server_info` lists every registration it finds
and says which app loads one twice (`same_client_duplicates`). **Disconnect**
then **Connect** leaves one entry per app for this copy; an entry in a
project's `.mcp.json` has to be removed there. If it reports `server_stale`,
the server's code changed after it started: restart Claude Desktop, or run
`/mcp` in Claude Code to reconnect. The tool-name prefix
(`mcp__voicekit__…`) comes from the Claude app and can change when it
reconnects; the names after it don't.

**Hotkeys or snippets stopped working.** Ask Claude to call `server_info`. It
says whether VoiceKit is running, whether it is in safe mode, which module was
parked because it failed to load, which hotkey modules aren't loaded at all,
and the last error — then Claude can fix the
module, and VoiceKit reloads with the fix.

## Reference

### Tools

The tool descriptions and the `read_reference` guides below hold the detail;
this is the map.

**Create and change**

| Tool | Does |
|---|---|
| `create_launch_macro` | A script with a Start Menu entry: say "open \<name\>". Opens an app, file, folder or URL, or runs AutoHotkey code. |
| `read_macro_source` | A macro's full source and its `source_sha256`. `version='list'` lists the last 10 versions a change replaced, `version='previous'` or an id reads one; `part=` reads an outline, lines `N-M`, `find:<text>` or one function (the hash is still the whole file's). |
| `update_macro` | Replace a macro's whole source, or put a saved version back (`restore='previous'` or an id: the undo of an edit). |
| `edit_macro` | Exact-match splices in a macro (one, or several as `edits=[...]`). |
| `create_ai_action` | A saved AI prompt with its own phrase: select text, say it, the answer replaces the text. |
| `read_ai_prompt` | An AI action's full prompt. |
| `update_ai_prompt` | Replace an AI action's prompt. |
| `create_hotkey_module` | A module on `Ctrl+Alt+Shift+<key>`, by default in its own process; a same name replaces it and keeps its key. Returns the Voice Access pairing steps. `draft=True` puts the code in the module's draft instead (a new module's key runs a placeholder until then). |
| `read_hotkey_module` | A module's code and its `body_sha256`; `version=` and `part=` as for `read_macro_source`; `version='draft'` reads the draft (`has_draft` says one exists). |
| `edit_hotkey_module` | Exact-match splices in a module (`draft=True`: in its draft). |
| `update_hotkey_module` | Replace a module's whole file, or `restore=` a saved version; its key is kept (`draft=True`: into its draft). |
| `enable_module` | Make a module's draft its live body (load-checked; the body it replaces is kept as a saved version), or `discard=True` to delete the draft. A key press never runs a draft; test and dry runs and `include_module` do. |
| `create_snippet` | Typing an abbreviation types the text (`/addr` → an address). |
| `create_workflow` | A step workflow, as the recorder makes it; a same name replaces it. Steps: `read_reference('workflow-steps')`. |
| `delete_automation` | Delete an automation with its files, shortcuts and companion hotkey. `type` is optional: the one kind the name matches; a name that matches several kinds is refused, listing them. VoiceKit's own tools are protected. The code is kept for 30 days under `logs\deleted\` (`kept_copy`, with a `restore.json`); with `[MCP] ConfirmDeletes=1` in `logs\settings.ini` it first says what would go and deletes on `confirm=True`. |

**Look**

| Tool | Returns |
|---|---|
| `list_automations` | Everything you can say or type, with exact phrases, plus VoiceKit's health; `kind=` and `name_contains=` narrow it. A module changed since its last real run says `not_run_since_edit`. |
| `read_workflow` | A workflow's steps in `create_workflow`'s shape, its `inputs` and its password inputs (`secret_inputs`). |
| `read_workflow_sheet` | A workflow's inputs sheet and results — the newest 50 rows unless `rows` says otherwise — and whether a loop is running. Password columns read `(hidden)`. |
| `get_bridge_map` | The hotkey registry: keys in use, free and reserved. |
| `read_log` | The last lines of the activity, errors or runs log (20 unless `tail` says otherwise); repeated lines are folded. |
| `inspect_focus` | What has keyboard focus, over UI Automation. |
| `dump_uia_tree` | A window's UI Automation tree as an outline, one space of indent per level (150 lines unless `max_lines` says otherwise): what things on screen are really called. A browser's dump starts at the page (`include_browser_ui` adds its tabs and toolbars); `named_only`, `control_types` and `start_line` (a cut dump's `next_line`) narrow or continue it; `show='values'` adds each value, `show='lengths'` shows every value and name as `[N chars]`, the window title included, except a program's own captions (buttons, menus, headers...): it hides content, not structure. |
| `list_running` | Hotkey module bodies running now, and any dialog one is stuck on; `runs`: automations started from here that are still going. |
| `read_module_status` | One module body: still running, its last status line, and its last real run (`last_real_run`). |
| `list_processes` | VoiceKit's own processes (others are only counted, `others_not_listed`), or with `name=` every process whose name matches; 50 rows unless `max_rows` says otherwise. Command lines only on VoiceKit's own rows unless `include_command_line` asks. |
| `server_info` | VoiceKit's health, this server's version and folder, other VoiceKit servers running, and the Claude configs that register one. |
| `read_reference` | The guides, library function lists and examples below; `find=` narrows one, `brief=True` is one line per function (a guide: its headings, and with `find` each matching heading with its first matching line). |
| `reveal` | The real name behind a privacy token (audited). |
| `check_path` | Does a masked path exist, without revealing a name. |

**Run and stop**

| Tool | Does |
|---|---|
| `run_automation` | Run an automation now, as if you said "open \<name\>"; `test=True` is a quiet run, `dry_run=True` logs keys and clicks instead of sending them (`background=True`: a `job_id` at once). A run that hasn't finished when the call returns gives a `job_id`, with its status line, alerts and any dialog it waits on. |
| `run_workflow_batch` | Run a workflow once per row, from `rows` or a CSV / Excel `source`; `dry_run=True` checks the rows (and previews a source's values) and launches nothing. |
| `press_hotkey` | Press a registered hotkey. |
| `run_ahk_snippet` | Run throwaway AutoHotkey code once (`background=True`: a `job_id` at once); `include_module=` brings in a hotkey module's (its draft's) or a macro's functions without running its startup code. |
| `run_process` | Run a program directly (no shell); `background=True` for long work. |
| `read_job` | A background job's or run's state and output (`tail_lines`; no `job_id`: a brief list of every job): a run's status line, alerts, a dialog it waits on, or its finished report. |
| `stop_job` | End a background job, or a run started from here (asked to close first; only AutoHotkey processes are ended, other programs it opened are listed in `left_running`). |
| `ensure_python_env` | A Python environment with packages for a hotkey module. |
| `stop_module` | Stop a module body that is running. |

### Guides

`read_reference(name)` serves these; `find=` returns only the parts that
mention a word, `brief=True` one line per function or a guide's headings, and
no name lists them all.

| Name | Covers |
|---|---|
| `workflow-steps` | Every step type and its fields, `{{Name}}` values and inputs, built-ins such as `{{date}}`, file steps, selected files, conditions, passwords. |
| `testing` | Quiet test runs and dry runs: what each returns, refuses and doesn't cover. |
| `batch` | Batches from rows or a CSV / Excel range, column mapping, skips, value rules, results, and how a loop ends. |
| `modules` | Writing hotkey modules and launch macros with code, includes, a module's Python. |
| `privacy` | Masked paths and tokens, passing them back, `check_path`, `reveal`, `unmask`. |
| `processes` | `run_process`, background jobs, the wait limit and cancelling. |
| `uia`, `browser`, `excel` | The UI Automation, browser and Excel function references, generated from the library source (public functions only). |
| `common` | The `lib\_Common.ahk` helpers meant for automations (progress, alerts, the final message, test checks, fixtures, Python). |
| `web-scrape` | A complete scraper body to copy. |
| `web-table` | A body that reads a paginated table in place, to copy. |
| `instructions` | The session instructions this server sends at connect, for a client that never showed them. |

### Replies

- **Text only, and short:** a reply leaves out empty fields and doesn't repeat
  what was asked. A wrong argument gets a plain sentence saying what the tool
  takes.
- **Names:** a tool that changes or deletes something (the update, edit and
  delete tools, `stop_module`, a create that would replace) takes the name
  exactly as `list_automations` shows it. Given "open Morning Setup" when only
  Morning Setup exists, it changes nothing and says to call again with
  "Morning Setup". The read and run tools also take "open Morning Setup" (and
  "open loop Morning Setup" for a workflow's loop), but only when nothing at
  all is named "open Morning Setup", and the reply names what it found. A
  create given "open Morning Setup" makes Morning Setup only when that name is
  new; when it exists it says to pass "Morning Setup" to replace it. A name
  that is another kind of automation is refused with what it is, and a name
  that isn't found gets "Did you mean …?" with close names of the same kind.
  Nothing is ever done on a guess.
- **Health:** `server_info` and `list_automations` always carry VoiceKit's
  health (the `voicekit` block, with the masking mode). Other replies carry it
  only when something is wrong — VoiceKit not running, safe mode, a parked
  module, an error, or a server whose code changed since it started.
- **Paths** show as `%USERPROFILE%` / `%TEMP%` and, with masking on, as
  tokens; a tool that acts on a path takes them back as shown. Saved code and
  workflow steps (`read_macro_source`, `read_hotkey_module`, `read_workflow`,
  `read_ai_prompt`) come back exactly as stored.
- **Waits are capped** at 50 seconds unless `MaxWaitSeconds` says otherwise
  (5 to 230, see Settings). A longer value is cut
  to the limit and the reply says so (`wait_capped`, `timeout_capped`,
  `grace_capped`); longer work runs as a background job. When Claude cancels a
  call, the programs that call started are ended too — your own automations
  keep running.

### Setting it up by hand

Only when the Connect Claude window can't do it, or for another MCP client.
`<VoiceKit>` is the VoiceKit folder (`%LOCALAPPDATA%\Programs\VoiceKit` for an
installed copy).

1. Make the Python environment, in `<VoiceKit>\mcp`:

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install --upgrade -r requirements.txt -c constraints.txt
   ```

   If the install fails, run it again without `-c constraints.txt`.
   `Setup-MCP.bat` in this folder does all of this (and the connecting) with
   prompts; `Setup-MCP.bat quiet` does it silently and exits with the codes
   above.

2. **Claude Desktop:** in Claude Desktop open Settings, then Developer, then
   Edit Config, and add this under `mcpServers` (note the doubled
   backslashes):

   ```json
   {
     "mcpServers": {
       "voicekit": {
         "command": "<VoiceKit>\\mcp\\.venv\\Scripts\\python.exe",
         "args": ["<VoiceKit>\\mcp\\server.py"]
       }
     }
   }
   ```

3. **Claude Code:**

   ```
   claude mcp add --scope user voicekit -- "<VoiceKit>\mcp\.venv\Scripts\python.exe" "<VoiceKit>\mcp\server.py"
   ```

   If an old entry is in the way, run `claude mcp remove voicekit --scope user`
   first.

`connect_claude.py` (run with the `.venv` python) does steps 2 and 3:
`--status` says whether each app is connected and the server is ready,
`--connect` connects both, `--remove` removes only this copy's entries,
`--check` starts the server the way Claude does and counts its tools; `--json`
prints one JSON line. The server finds the rest from its own folder;
`VOICEKIT_ROOT` and `VOICEKIT_AHK` override the VoiceKit folder and the
AutoHotkey program for unusual setups.

### Uninstalling

**Disconnect** in the Connect Claude window removes VoiceKit from both Claude
apps. `Uninstall.bat` in the VoiceKit folder does the same before it deletes
the folder. If it can't (no Python could run it), remove it by hand: in Claude
Desktop open Settings, then Developer, then Edit Config, and delete the
`voicekit` entry; for Claude Code run `claude mcp remove voicekit --scope user`.

### Maintenance

`voicekit_writer.py` mirrors VoiceKit's on-disk format (a deliberate second
copy of the AutoHotkey write side), and `test_conformance.py` keeps them
honest by feeding the writer's output through the real AutoHotkey engine. Run
the whole suite after any change, from this folder:

```
powershell -NoProfile -ExecutionPolicy Bypass -File ..\tests\Run-Tests.ps1
```

or just the conformance half:

```
.venv\Scripts\python test_conformance.py
```
