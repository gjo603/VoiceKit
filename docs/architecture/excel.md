# lib\Excel.ahk — Excel through COM

> Written 2026-12-23 with the library. The rules live in the file's header
> comment and in `read_reference('excel')`, generated from the source like
> `uia` and `browser` (its rules preamble is `LIBRARY_REFERENCES['excel']` in
> `mcp\voicekit_writer.py`: an error cell reads as Excel's own text, and
> `ExcelQuit` goes in a `finally` with no `VkFinish` inside that `try`, since
> `VkFinish` skips `finally` blocks); this note says why the library is
> shaped the way it is.

## Why it exists

Field sessions in 2026-12 built three Excel automations, and each copied the
same plumbing: attach to the running Excel, find a workbook, retry while
Excel is busy, read a range into rows, find columns by header text, and start
a hidden instance for a test workbook. The parts they got wrong were the busy
retry (one session saw at least seven refused calls while a cell was being
edited) and quitting the hidden instance (a leftover `EXCEL.EXE` holding a
fixture open). `lib\Excel.ahk` is the one copy.

## Where it may run

Out-of-process scripts only: a hotkey module body, a launch macro, a
`run_ahk_snippet` probe. Never `VoiceKit.ahk`: a busy Excel holds a COM call
for seconds, which inside the resident master would block every hotkey. The
file includes nothing and needs nothing from `lib\_Common.ahk`, so it loads
(and `/validate`s) on its own. It is not in `run_ahk_snippet`'s prelude: a
snippet `#Include`s it by path, so the `Excel*` names don't join the
taken-names list in the session instructions.

## The shape

- **Nothing throws.** A miss is `""` / `0` / `false` / an empty array, and a
  trailing `&why` says why, the same contract as `lib\UIA.ahk`. Every public
  function's comment block, directly above it, has a `Returns ` line.
- **Every COM touch goes through `ExcelTry(fn, timeoutMs, &why)`**, which
  retries while the error is one of the busy codes (`0x80010001`,
  `0x8001010A`, `0x800AC472`) and stops at once on anything else.
  `ExcelErrorText` turns a code into a sentence for a status line. COM errors
  reach AutoHotkey as a plain `Error` whose `Message` starts `(0x800A03EC) `
  (measured 2026-12-23), so `ExcelErrorCode` reads the code from the text, or
  from a `Number` when there is one (an `OSError`, or the suite's fakes).
- **A workbook is picked by its file name** (`ExcelWorkbook`), because a
  workbook synced from OneDrive / SharePoint has a web address as its
  `FullName` (reported by field sessions).
- **`ExcelAttach` refuses an invisible instance by default.**
  `ComObjActive("Excel.Application")` returns whichever instance is
  registered, and with only a hidden automation instance running it returned
  that one (measured 2026-12-23). Windows has no cheap way to list every
  instance, so the library can't promise "the user's" Excel; it can refuse
  one nobody can see.
- **`ExcelHidden` starts a NEW instance and checks that it is new, failing
  closed**: the `EXCEL.EXE` process ids are listed before and after, and the
  instance is used only when its process (from its window) is in the second
  list and not the first, is an `EXCEL.EXE`, and is invisible, not under the
  user's control and has no workbook open. When the first list can't be made
  (WMI failed) nothing is started; any other refusal only releases the
  object — never `Quit`, never ends a process, since it might be the user's
  Excel. Releasing a new automation instance ends it by itself (measured
  2026-12-23: gone within a few seconds, no `Quit`). Before 2026-12-23 a
  failed list read as "no Excel running", so a handed-back user's Excel would
  have been hidden and later quit. The suite makes the list fail through a
  function it defines, `_ExcelPidsSeam`, which `_ExcelPids` looks up by name
  (inert without one). It turns off alerts, events and macros
  (`AutomationSecurity` 3) for anything it opens.
- **`ExcelQuit` only takes a handle from `ExcelHidden`** (it carries the
  process id it started and a process handle `ExcelHidden` opened on it,
  `_ExcelProcess`), so it can't quit the user's Excel. It waits on and ends
  only that process handle, never the id: while the handle is held Windows
  can't give the id to another process, and once the process reads as ended
  the handle is released and nothing is touched again. Before 2026-12-23 it
  went by the id alone, so an instance that had already gone, whose id
  Windows had since reused for an Excel the user opened, could have been
  waited on and ended with the user's work in it. It closes the
  workbooks without saving, quits, drops its reference, waits for the
  process, and ends it if something still holds a reference: measured
  2026-12-23, a held workbook object kept the process running 1.5 s after
  `Quit`; with every reference released it was gone within 2 s.
- **`ExcelFixture` writes a made-up workbook** (headers, rows, an optional
  table) under `%TEMP%` only, never replacing a file. The path is made
  canonical before the check (`GetFullPathNameW`: `..`, `.`, forward slashes,
  a trailing dot or space on the name; then `GetLongPathNameW` for an 8.3
  spelling, because `%TEMP%` can be a short path while Excel reports long
  ones), and a folder between `%TEMP%` and the file that is a link (a junction
  or symbolic link) is refused. Until 2026-12-23 only the long form was taken,
  and `GetLongPathNameW` leaves `..` in place, so `%TEMP%\..\..\x.xlsx`
  passed the check. A `\\?\` spelling is refused (it never starts with
  `%TEMP%`), and so is a name holding `< > : " | ? *` (a `:` would be a
  stream). A trailing dot or space on a folder in the middle of the path is
  kept by `GetFullPathNameW` (measured): such a folder doesn't exist, so the
  call is refused or stays inside `%TEMP%`.
- **A grid holds only text, numbers and `""`.** An error cell (`#N/A`,
  `#DIV/0!`, `#REF!`, ...) comes back from `Range.Value` as a `VT_ERROR`
  `ComValue`, and `String()` of one throws, so a header with a `#REF!` used to
  end a body with an uncaught error. `ExcelGrid` / `ExcelGridFrom` turn it
  into Excel's own text (`#ERROR!` for a code Excel doesn't name);
  `ExcelHeaderMap` counts an error cell by that text and any other object as
  blank. A cell whose text is `#N/A` reads the same as the error: a caller who
  must tell them apart reads `Range.Text` or `WorksheetFunction.IsError`.
  The other public functions refuse an object where they want a name or a
  number instead of throwing.
- **`ExcelState`** answers the diagnostic question a session spent several
  calls on (which workbooks are open, in how many windows, what is selected,
  whether Excel is busy, manual calculation, AutoSave). It reads only, and it
  leaves paths and web addresses out: a workbook's name is enough to pick it.
  Edit mode can't be asked directly; a refused call or `Ready` false is
  reported as `busy`. There is no MCP tool for it yet: it would put workbook
  (client) names into replies before the privacy layer masks names outside
  paths, so a caller runs `Out(ExcelState())` from a snippet, which goes
  through `_guard` like any other output.

## COM facts and how they are known

| Fact | Known from |
|---|---|
| A COM write clears Excel's undo history | reported by field sessions 2026-12 |
| A formula written into the first row of an empty table column fills the column when `AutoCorrect.AutoFillFormulasInLists` is on | measured 2026-12-23, hidden instance, Excel 16.0 build 20625: the setting was **on** in a new automation instance and the column filled. The sessions reported it off in theirs, so read the setting; `tests\excel-selftest.ahk` checks "fills exactly when on" |
| A synced workbook's `FullName` is a web address | reported by field sessions 2026-12; not measured here (no synced workbook in a test) |
| A Range's `Value` is a 1-based SAFEARRAY for several cells, a bare value for one; an empty cell is `""`; a date comes back as text in the PC's short date form | measured 2026-12-23 |
| `Application.Calculation` with no workbook open gives no number (a `ComValue`) | measured 2026-12-23; `ExcelState` reports `""` then |
| An error cell's `Value` is a `VT_ERROR` `ComValue` (vt 10) holding `0x800A0000` plus Excel's `xlErr*` number (`=NA()` 2042, `=1/0` 2007, `#REF!` 2023, `#VALUE!` 2015, `#NAME?` 2029), alone or in the SAFEARRAY; a currency cell comes back as text | measured 2026-12-23 on a hidden instance |
| A new automation instance is invisible, `UserControl` false, no workbook, and `/automation` is on its command line; released without `Quit` it ends by itself | measured 2026-12-23 |

## Testing

`tests\excel-selftest.ahk`: the pure helpers always; Excel only through
`ExcelHidden` and a fixture under `%TEMP%` — never `ComObjActive`, so
`ExcelAttach` and `ExcelState()` without an app are not called. A busy Excel
can't be produced on a hidden instance, so `ExcelTry` is tested with fake
functions that throw an `Error` carrying a busy code. Without Excel the Excel
checks say SKIP and the suite still ends ALL PASSED. The Excel part runs in
a `try` whose `finally` quits what is still open and then ends what is left
of the instances `ExcelHidden` handed the suite, through a process handle
the suite opened on each while `ExcelHidden`'s own still held the id, so a
throw anywhere can't leave a hidden Excel behind for a later `ComObjActive`
to pick up. It never ends any other Excel: an automation instance a child
of the suite starts meanwhile (standing in for another program) must still
be running after the cleanup (until 2026-12-23 the cleanup ended every new
`/automation` `EXCEL.EXE`). It counts the `EXCEL.EXE` processes at the
start and asserts the same number at the end, and removes its fixture
folders before the verdict. Without Excel, `ExcelQuit`'s identity rule is
still checked on two throwaway processes: an instance already ended whose id
names a live process returns at once and leaves that process alone, and a
handle without the process `ExcelHidden` opened is refused.
