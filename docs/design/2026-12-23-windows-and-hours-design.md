# Windows Support and Active Hours - Design

Status: Draft

## Intent

The project is public and today runs only on Linux. Windows users should be
able to install it with a few terminal steps from a per-platform install guide.
To keep Windows simple and avoid platform-specific power hooks, the panel gets
**active hours**: outside them it is blank, inside them it shows BUSY / FOCUS /
FREE as today. This replaces sleep/shutdown detection on Windows.

macOS is out of scope for now (it hides Bluetooth MAC addresses and needs a
Bluetooth permission flow; revisit later).

## Goals

- Runs on Windows 10/11 with Python 3.10+ and the panel over Bluetooth LE.
- Active hours on every platform: blank outside them, normal status inside.
- A `scan` command that finds the panel and prints its Bluetooth address.
- Starts automatically at sign-in on Windows with no console window.
- Install guides per platform: `docs/install-windows.md` and
  `docs/install-linux.md`; the README keeps the overview and links to both.
- Unit tests pass on Linux and Windows in GitHub Actions.

## Non-goals

- macOS.
- Blanking on Windows sleep, sign-out or shutdown. Accepted by the owner: if the
  PC sleeps or shuts down before the hours end, the panel keeps its last status
  until the app runs again (possibly overnight).
- Blanking when the background app is stopped on Windows. Accepted by the
  owner: it is stopped from Task Manager or `Stop-Process`, which kills it, so
  the panel keeps its last status until the app runs again. The guide says so.
- A packaged installer (exe/MSI). Users install with Python and pip.
- Windows service (runs without a signed-in user; BLE from a service is
  unreliable; needs admin).
- Overnight hours ranges (end earlier than start).

## Anti-goals

- No new behaviour that only shows up on Windows and is untested on Linux CI.
- No default values: every new setting is required in `.env`, like the rest.
- No admin rights needed to install or auto-start on Windows.

## Approaches considered

1. **Hours only, accept the overnight gap (chosen by owner).** Least code;
   same behaviour on every platform.
2. Hours plus blanking at Windows shutdown/sign-out via a hidden window.
   Reliable for end-of-day shutdowns, but more Windows-only code.
3. Full Windows power handling (sleep, wake, shutdown). Sleep notifications
   give about 2 seconds; blanking takes 4-5, so sleep blanking is best effort.
   Rejected in favour of hours.

## Behaviour

### Active hours

- New required settings:
  - `ACTIVE_HOURS=HH:MM-HH:MM` (24-hour, start < end), in `TIMEZONE`. The end
    may be `24:00`, so `00:00-24:00` means always active (builder call).
  - `ACTIVE_DAYS`: comma-separated day names and ranges, `Mon`..`Sun`, e.g.
    `Mon-Fri` or `Mon,Wed,Fri` or `Mon-Thu,Sat`.
- "Active" means today (in `TIMEZONE`) is an active day and
  `start <= local time < end`.
- On each tick, if not active: do not call the calendar; if the panel is not
  already blank, blank it once and log `panel_blanked_off_hours`. The
  send-only-on-change rule still holds (no repeated blanks).
- If active: current behaviour. The first active tick always sends (the panel
  was blank).
- Transitions happen on the next poll, so up to `POLL_INTERVAL_SECONDS` late.
- A BUSY whose "til" time is after the end of hours is shown as is; the panel
  blanks at the end of hours anyway.
- The `status` command prints `off` outside active hours.
- Linux keeps its existing blank-before-sleep and blank-on-stop behaviour.
  Waking up outside hours leaves the panel blank.

### Windows support

- Ctrl+C stops the app cleanly and blanks the panel. `loop.add_signal_handler`
  is not available on Windows; fall back to `signal.signal` for SIGINT there.
- The Linux sleep watcher (`dbus-fast`) is imported only on Linux.
- `PANEL_BLE_ADDRESS` stays a MAC address (Windows exposes real MACs).
- `scan` command: scans for about 10 seconds and prints the name and address of
  each nearby device whose name starts with `LED_BLE_`; prints a hint if none
  are found. Works on Linux too. Needs no `.env` (it runs before setup).
- Windowless entry point: a `gui-scripts` entry `ipixel-busy-light-bg` (same
  `main`), so the startup shortcut opens no console window.
- Logging without a console: new setting `LOG_FILE`, **required on Windows**,
  path of a log file (JSON lines, rotated at 1 MB, 3 backups). On Linux it is
  not used (logs go to stderr and the journal); if set on Linux, it is rejected
  as unknown for that platform so nobody wonders why the file stays empty.
- Auto-start: a shortcut in the user's Startup folder, created by a PowerShell
  snippet in the guide, with "Start in" set to the install folder (so `.env`
  is found). No admin needed. No restart-on-crash on Windows (each tick already
  survives errors; a crash needs a sign-out/sign-in or a manual start).

### Install guides

- `docs/install-windows.md`: install Python (python.org or `winget`), download
  the repo (git or zip), create a venv, `pip install`, copy `.env.example` to
  `.env` and fill it in, `scan` for the panel, test with `run`, create the
  Startup shortcut, how to stop/uninstall, where the log is, troubleshooting
  (Bluetooth off, panel connected to the phone app, not found by scan).
- `docs/install-linux.md`: the current README install/service/sleep content
  moves here.
- `README.md`: overview, status table, hardware, a "Install" section linking to
  both guides, configuration reference (now including the new settings),
  support, credits, license.

## Testing

- Unit tests for the hours parser (valid forms, bad times, start >= end, bad
  day names, empty) and for the active check (boundaries, inactive days,
  time zone).
- Service tests: off-hours blanks once and skips the calendar; entering hours
  sends; leaving hours blanks; Linux resume during off-hours stays blank.
- CLI tests: `status` prints `off`; `scan` with a mocked scanner; SIGINT
  fallback path chosen when `add_signal_handler` raises `NotImplementedError`.
- Config tests: `LOG_FILE` required on Windows, rejected on Linux (platform
  injected, not read from the real OS).
- GitHub Actions: `pytest` and `ruff` on `ubuntu-latest` and `windows-latest`.
- Real-device check on Windows is done by the owner or a volunteer; it cannot
  be done from the development machine.

### Calls made during review

- One copy at a time is not enforced. The Windows guide tells users to stop
  the background copy before running `run` in a console.
- Windows needs `tzdata` for `ZoneInfo`; add it as a `sys_platform == 'win32'`
  dependency.
- Tests that need `dbus-fast` are skipped on Windows.

## Left to the builder

- Module layout for the hours logic.
- Exact scan duration and output format.
- Log file handler details beyond size and backup count.
- GitHub Actions workflow details (Python versions to test).
