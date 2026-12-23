# Windows Support and Active Hours Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add active hours (blank outside them) on every platform and make the app install and run on Windows, with one install guide per platform.

**Architecture:** A new pure module `hours.py` parses `ACTIVE_HOURS`/`ACTIVE_DAYS` and answers "is this instant active?". `StatusService._tick` checks it first and blanks once when inactive. Windows support is small, platform-guarded changes in `cli.py`/`logging_setup.py`/`config.py`, a new `scan.py`, a windowless `gui-scripts` entry, and docs. GitHub Actions runs the suite on Linux and Windows.

**Tech Stack:** Python 3.9+, asyncio, bleak (via pypixelcolor), python-dotenv, pytest + pytest-asyncio, ruff, GitHub Actions.

**Spec:** `docs/design/2026-12-23-windows-and-hours-design.md`

## Global Constraints

- Every setting is required in `.env`; no default values. `LOG_FILE` is required on Windows and rejected elsewhere.
- Config error messages name the variable and never echo its value (existing `_Reader` behaviour).
- `requires-python >=3.9`; ruff target py39, line length 100; `from __future__ import annotations` in every module.
- No new runtime dependency except `tzdata; sys_platform == 'win32'`.
- No admin rights needed on Windows; no Windows service; no installer; no macOS work.
- Never use non-ASCII characters in code, comments or docs.
- Nothing personal in the repo (run `scripts/check-publishable.sh` before every commit that touches docs).
- Commits: conventional messages, personal identity already configured in the repo; no AI attribution.

## Review Focus

1. `ACTIVE_DAYS` written loosely (`mon - fri`, `MON,tue`, `Fri-Mon`) - accepted case-insensitively with spaces; wrap-around ranges accepted. Pinned in Task 1.
2. App started during off-hours while the panel still shows a status from a killed process - the first tick blanks it. Pinned in Task 3.
3. Day boundary in the configured time zone, not UTC (Monday 02:00 UTC is Sunday evening in New York) - decided in `TIMEZONE`. Pinned in Task 1.
4. Panel unreachable when the hours end - the blank is retried on the next tick until it succeeds. Pinned in Task 3.
5. Hour edge forms: `8:00` and `24:00` accepted; `00:00-24:00` is always active; `17:00-08:00`, `08:00-08:00`, `24:30`, `08:60` rejected. Pinned in Task 1.

---

### Task 1: Active hours model

**Files:**
- Create: `src/ipixel_busy_light/hours.py`
- Test: `tests/test_hours.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class ActiveHours: start_minute: int; end_minute: int; days: frozenset[int]` (minutes since local midnight, `end_minute` may be 1440; days use `datetime.weekday()`, Mon=0).
  - `ActiveHours.is_active(self, now: datetime, tz: ZoneInfo) -> bool` - `now` is timezone-aware; converts to `tz`, true when the local weekday is in `days` and `start_minute <= minute_of_day < end_minute`.
  - `parse_hours(value: str) -> tuple[int, int]` - raises `ValueError`.
  - `parse_days(value: str) -> frozenset[int]` - raises `ValueError`.

- [ ] **Step 1: Write the failing tests** in `tests/test_hours.py`:

```python
NY = ZoneInfo("America/New_York")
MON_FRI = frozenset(range(5))


@pytest.mark.parametrize(
    "value,expected",
    [
        ("08:00-17:00", (480, 1020)),
        ("8:00-17:30", (480, 1050)),
        ("00:00-24:00", (0, 1440)),
        (" 09:15 - 12:00 ", (555, 720)),
    ],
)
def test_parse_hours_valid(value, expected):
    assert parse_hours(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "17:00-08:00",
        "08:00-08:00",
        "24:00-24:00",
        "08:00-24:30",
        "08:60-09:00",
        "0800-1700",
        "08:00",
        "",
        "a-b",
        "08:00-17:00-18:00",
    ],
)
def test_parse_hours_invalid(value):
    with pytest.raises(ValueError):
        parse_hours(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Mon-Fri", MON_FRI),
        ("mon - fri", MON_FRI),
        ("MON,tue", frozenset({0, 1})),
        ("Mon-Thu,Sat", frozenset({0, 1, 2, 3, 5})),
        ("Fri-Mon", frozenset({4, 5, 6, 0})),
        ("Sun", frozenset({6})),
        ("Mon-Sun", frozenset(range(7))),
    ],
)
def test_parse_days_valid(value, expected):
    assert parse_days(value) == expected


@pytest.mark.parametrize("value", ["", "Monday", "Mon-", "Mon,,Tue", "Xyz", "Mon-Fri-Sat"])
def test_parse_days_invalid(value):
    with pytest.raises(ValueError):
        parse_days(value)


def at(y, mo, d, h, mi, tz=NY):
    return datetime(y, mo, d, h, mi, tzinfo=tz)


HOURS = ActiveHours(480, 1020, MON_FRI)  # 2026-12-23 is a Wednesday


def test_active_inside_hours():
    assert HOURS.is_active(at(2026, 12, 23, 10, 0), NY)


def test_start_is_inclusive():
    assert HOURS.is_active(at(2026, 12, 23, 8, 0), NY)


def test_end_is_exclusive():
    assert not HOURS.is_active(at(2026, 12, 23, 17, 0), NY)


def test_inactive_day():
    assert not HOURS.is_active(at(2026, 12, 26, 10, 0), NY)  # Saturday


def test_uses_configured_timezone_for_day_and_time():
    # Monday 2026-12-28 02:00 UTC is Sunday 21:00 in New York.
    assert not ActiveHours(0, 1440, MON_FRI).is_active(at(2026, 12, 28, 2, 0, timezone.utc), NY)


def test_all_day_is_active_at_last_minute():
    assert ActiveHours(0, 1440, MON_FRI).is_active(at(2026, 12, 23, 23, 59), NY)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_hours.py -q` - Expected: FAIL (module not found).

- [ ] **Step 3: Implement `hours.py`.** Hours format: `H:MM` or `HH:MM`, hour 0-24, minute 0-59, `24` only with `00`; spaces around `-` allowed; require `start < end`. Days: comma-separated items, each a three-letter name (`Mon Tue Wed Thu Fri Sat Sun`, case-insensitive) or `A-B` range walking forward with wrap-around (`Fri-Mon` = Fri, Sat, Sun, Mon); empty items rejected.

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_hours.py -q` - Expected: all pass. Then `.venv/bin/ruff check . && .venv/bin/ruff format --check .`.

- [ ] **Step 5: Commit** `feat: parse active hours and days`

### Task 2: Config for hours and log file

**Files:**
- Modify: `src/ipixel_busy_light/config.py`, `tests/conftest.py`, `tests/test_config.py`, `.env.example`

**Interfaces:**
- Consumes: `ActiveHours`, `parse_hours`, `parse_days` (Task 1).
- Produces:
  - `Config.active_hours: ActiveHours` and `Config.log_file: Path | None` (new fields, appended after `log_level`).
  - `load_config(env: Mapping[str, str], platform: str = sys.platform) -> Config` - `platform` is injectable for tests only.

- [ ] **Step 1: Write the failing tests** in `tests/test_config.py`. Add `"ACTIVE_HOURS": "08:00-17:00"` and `"ACTIVE_DAYS": "Mon-Fri"` to `base_env()` and both names to `COMMON_VARS`. New tests:

```python
def test_active_hours_loaded():
    cfg = load_config(base_env(), platform="linux")
    assert (cfg.active_hours.start_minute, cfg.active_hours.end_minute) == (480, 1020)
    assert cfg.active_hours.days == frozenset(range(5))


def test_invalid_hours_and_days_reported_together():
    env = base_env() | {"ACTIVE_HOURS": "17:00-08:00", "ACTIVE_DAYS": "Funday"}
    text = "\n".join(problems_of(env))
    assert "ACTIVE_HOURS" in text and "ACTIVE_DAYS" in text
    assert "17:00-08:00" not in text and "Funday" not in text


def test_log_file_required_on_windows():
    assert any("LOG_FILE" in p for p in problems_of_platform(base_env(), "win32"))


def test_log_file_loaded_on_windows(tmp_path):
    cfg = load_config(base_env() | {"LOG_FILE": str(tmp_path / "x.log")}, platform="win32")
    assert cfg.log_file == tmp_path / "x.log"


def test_log_file_rejected_on_linux(tmp_path):
    problems = problems_of_platform(base_env() | {"LOG_FILE": str(tmp_path / "x.log")}, "linux")
    assert any("LOG_FILE" in p and "Windows" in p for p in problems)


def test_log_file_absent_on_linux_is_none():
    assert load_config(base_env(), platform="linux").log_file is None
```

(`problems_of_platform(env, platform)` is a helper next to `problems_of`. Note `dict | dict` needs Python 3.9 - fine.) Update `tests/conftest.py` `cfg` fixture with `active_hours=ActiveHours(0, 1440, frozenset(range(7)))` and `log_file=None` so existing service tests stay always-active.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config.py -q` - Expected: new tests FAIL.

- [ ] **Step 3: Implement.** In `load_config`: read `ACTIVE_HOURS` (expected text: `HH:MM-HH:MM with start before end, e.g. 08:00-17:00`) and `ACTIVE_DAYS` (expected: `day names or ranges, e.g. Mon-Fri or Mon,Wed,Fri`). `LOG_FILE`: when `platform == "win32"` it is required, parsed as `Path(value).expanduser()`; otherwise, if present and non-blank, add the problem `LOG_FILE is only used on Windows; remove it (logs go to stderr)`. Update `.env.example`: add `ACTIVE_HOURS=08:00-17:00` and `ACTIVE_DAYS=Mon-Fri` with a comment (local time in TIMEZONE; `00:00-24:00` and `Mon-Sun` mean always on), and a commented Windows-only block `# LOG_FILE=${LOCALAPPDATA}/ipixel-busy-light/busy-light.log`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` - Expected: whole suite passes. `ruff check` and `ruff format --check` clean.

- [ ] **Step 5: Commit** `feat: add ACTIVE_HOURS, ACTIVE_DAYS and Windows LOG_FILE settings`

### Task 3: Blank outside active hours

**Files:**
- Modify: `src/ipixel_busy_light/service.py`, `src/ipixel_busy_light/cli.py`
- Test: `tests/test_service.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `Config.active_hours`, `ActiveHours.is_active` (Tasks 1-2).
- Produces: `StatusService._blank(reason: str) -> bool` (now returns whether the blank succeeded); log event `panel_blanked_off_hours`; `status` CLI prints `off`.

- [ ] **Step 1: Write the failing tests.** In `tests/test_service.py`, helper `office(cfg)` returns `dataclasses.replace(cfg, active_hours=ActiveHours(480, 1020, frozenset(range(5))))`. `NOW` is Wed 10:00 New York (active); use `Clock` to move time.

```python
async def test_off_hours_blanks_once_and_skips_calendar(cfg):
    panel, provider, clock = FakePanel(), FakeProvider([]), Clock()
    clock.now = NOW + timedelta(hours=8)          # 18:00 local
    svc = service(office(cfg), provider, panel, clock)
    await svc.tick(); await svc.tick()
    assert panel.calls == ["blank"] and provider.windows == []

async def test_entering_hours_sends_status(cfg): ...
    # start at 18:00 (blank), move clock to next day 10:00 -> calls == ["blank", "show"]

async def test_leaving_hours_blanks(cfg): ...
    # tick at NOW (show), move to 17:00 local (NOW + 7h) -> calls == ["show", "blank"]

async def test_off_hours_blank_retried_until_it_succeeds(cfg):
    # FakePanel whose blank() raises PanelError once; two off-hours ticks
    # -> blank attempted twice, a third tick attempts nothing more

async def test_resume_during_off_hours_stays_blank(cfg):
    # tick at NOW (show), on_suspend, clock -> 18:00, on_resume -> "show" not in calls after suspend
```

(Extend `FakePanel` with an optional `blank_fail_times` counter, mirroring `fail_times`.) In `tests/test_cli.py`:

```python
def test_cli_status_prints_off_outside_hours(monkeypatch, capsys):
    for k, v in (base_env() | {"ACTIVE_HOURS": "00:00-00:01", "ACTIVE_DAYS": "Mon"}).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cli, "_now", lambda: datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(cli, "make_provider", lambda cfg: pytest.fail("calendar called"))
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "off"
```

Existing CLI tests that expect `free` must not depend on the wall clock: set `ACTIVE_HOURS=00:00-24:00` and `ACTIVE_DAYS=Mon-Sun` for them (a `always_env()` helper in `test_cli.py`).

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_service.py tests/test_cli.py -q` - Expected: new tests FAIL.

- [ ] **Step 3: Implement.** At the top of `_tick`, after `now = self._clock()`: if not `self._cfg.active_hours.is_active(now, self._cfg.display.timezone)`, then unless already blanked for off-hours or suspended, call `self._blank("off_hours")` and remember success in a new `self._off_hours_blanked: bool`; return. When active, reset that flag to False and continue as today. `_blank` returns True on success, False on failure (callers that ignore it are unchanged). In `cli._status`, print `off` and return 0 before building the provider when inactive.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` - Expected: all pass. ruff clean.

- [ ] **Step 5: Commit** `feat: blank the panel outside active hours`

### Task 4: Log to a file when LOG_FILE is set

**Files:**
- Modify: `src/ipixel_busy_light/logging_setup.py`, `src/ipixel_busy_light/cli.py`
- Test: `tests/test_logging.py` (create)

**Interfaces:**
- Consumes: `Config.log_file` (Task 2).
- Produces: `configure_logging(level: str, log_file: Path | None) -> None`; constants `LOG_FILE_MAX_BYTES = 1_000_000`, `LOG_FILE_BACKUPS = 3`.

- [ ] **Step 1: Write the failing tests** in `tests/test_logging.py` (restore root handlers in a fixture):

```python
def test_log_file_receives_json_lines(tmp_path):
    path = tmp_path / "logs" / "busy.log"  # parent does not exist yet
    configure_logging("INFO", path)
    logging.getLogger("x").info("status_sent", extra={"kind": "free"})
    for h in logging.getLogger().handlers:
        h.flush()
    line = json.loads(path.read_text().splitlines()[-1])
    assert line["event"] == "status_sent" and line["kind"] == "free"


def test_log_file_is_rotating(tmp_path):
    configure_logging("INFO", tmp_path / "busy.log")
    (h,) = logging.getLogger().handlers
    assert isinstance(h, RotatingFileHandler)
    assert (h.maxBytes, h.backupCount) == (1_000_000, 3)


def test_no_log_file_logs_to_stderr():
    configure_logging("INFO", None)
    (h,) = logging.getLogger().handlers
    assert isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_logging.py -q` - Expected: FAIL (signature).

- [ ] **Step 3: Implement.** With a path: create parent directories, use only a `RotatingFileHandler` (UTF-8) with `JsonFormatter`; without: today's stderr handler. Update the call in `cli.main` to `configure_logging(cfg.log_level, cfg.log_file)`. Update the module docstring (stderr or a rotating file).

- [ ] **Step 4: Run** `.venv/bin/pytest -q` - Expected: all pass. ruff clean.

- [ ] **Step 5: Commit** `feat: write logs to a rotating file when LOG_FILE is set`

### Task 5: Windows runtime and panel scan

**Files:**
- Create: `src/ipixel_busy_light/scan.py`, `tests/test_scan.py`
- Modify: `src/ipixel_busy_light/cli.py`, `pyproject.toml`, `tests/test_cli.py`, `tests/test_sleep.py`

**Interfaces:**
- Produces:
  - `scan.SCAN_SECONDS = 10.0`, `scan.PANEL_PREFIX = "LED_BLE_"`.
  - `async def find_panels(discover: Callable[..., Awaitable[list[Any]]] = BleakScanner.discover, timeout: float = SCAN_SECONDS) -> list[tuple[str, str]]` - `(name, address)` for devices whose name starts with `PANEL_PREFIX`, sorted by name; devices with no name are skipped. Raises `BleakError` unchanged.
  - `cli._install_stop_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event, register: Callable[..., Any] = signal.signal) -> None`.
  - CLI subcommand `scan` (runs before `.env` is loaded; exit 0 when panels found, 1 when none or on `BleakError`).
  - `pyproject.toml`: `[project.gui-scripts] ipixel-busy-light-bg = "ipixel_busy_light.cli:main"`; dependency `"tzdata; sys_platform == 'win32'"`.

- [ ] **Step 1: Write the failing tests.**

`tests/test_scan.py`:
```python
class Dev:
    def __init__(self, name, address):
        self.name, self.address = name, address


async def test_find_panels_filters_and_sorts():
    async def discover(timeout):
        return [Dev("LED_BLE_2", "B"), Dev(None, "N"), Dev("Phone", "P"), Dev("LED_BLE_1", "A")]

    assert await find_panels(discover) == [("LED_BLE_1", "A"), ("LED_BLE_2", "B")]


async def test_find_panels_passes_timeout():
    seen = []

    async def discover(timeout):
        seen.append(timeout)
        return []

    await find_panels(discover, timeout=3.0)
    assert seen == [3.0]
```

`tests/test_cli.py`:
```python
def test_scan_prints_panels_without_env(monkeypatch, capsys):
    async def fake():
        return [("LED_BLE_1", "AA:BB:CC:DD:EE:FF")]

    monkeypatch.setattr(cli, "find_panels", fake)
    assert cli.main(["scan"]) == 0  # no .env, no config errors
    out = capsys.readouterr().out
    assert "LED_BLE_1" in out and "AA:BB:CC:DD:EE:FF" in out


def test_scan_with_no_panels_exits_1_with_hint(monkeypatch, capsys):
    async def fake():
        return []

    monkeypatch.setattr(cli, "find_panels", fake)
    assert cli.main(["scan"]) == 1
    assert "No panel found" in capsys.readouterr().err


def test_scan_bluetooth_error_exits_1(monkeypatch, capsys):
    async def fake():
        raise BleakError("adapter off")

    monkeypatch.setattr(cli, "find_panels", fake)
    assert cli.main(["scan"]) == 1
    assert "Bluetooth" in capsys.readouterr().err


def test_stop_handlers_fall_back_to_signal_module_on_windows():
    class NoSignals:
        def add_signal_handler(self, *a):
            raise NotImplementedError

        def call_soon_threadsafe(self, fn):
            fn()

    registered = {}
    stop = asyncio.Event()
    cli._install_stop_handlers(
        NoSignals(), stop, register=lambda sig, h: registered.setdefault(sig, h)
    )
    assert signal.SIGINT in registered
    registered[signal.SIGINT](signal.SIGINT, None)
    assert stop.is_set()


def test_stop_handlers_use_loop_when_supported():
    calls = []

    class Loop:
        def add_signal_handler(self, sig, cb):
            calls.append(sig)

    cli._install_stop_handlers(
        Loop(), asyncio.Event(), register=lambda *a: pytest.fail("fallback used")
    )
    assert set(calls) == {signal.SIGTERM, signal.SIGINT}
```

`tests/test_sleep.py`: add `pytest.importorskip("dbus_fast")` before importing `ipixel_busy_light.sleep`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_scan.py tests/test_cli.py -q` - Expected: new tests FAIL.

- [ ] **Step 3: Implement.**
  - `scan.py` as in Interfaces.
  - `cli.py`: import `find_panels` at module level (tests patch `cli.find_panels`); `scan` subcommand handled right after `parse_args`, before `load_dotenv`; prints one `NAME  ADDRESS` line per panel plus `Put the address in PANEL_BLE_ADDRESS in .env.`; none found prints to stderr `No panel found. Check that Bluetooth is on, the panel is powered, and the phone app is closed (the panel accepts one connection).`; `BleakError` prints `error: Bluetooth scan failed: <message>` to stderr.
  - `_install_stop_handlers`: for SIGTERM and SIGINT try `loop.add_signal_handler(sig, stop.set)`; on `NotImplementedError` call `register(sig, lambda *_: loop.call_soon_threadsafe(stop.set))`. `_run` uses it.
  - Import `SleepWatcher` inside `_run` only when `sys.platform.startswith("linux")`; elsewhere skip the watcher entirely (no warning).
  - `pyproject.toml` changes from Interfaces; reinstall with `.venv/bin/pip install -q -e ".[google,dev]"`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` - Expected: all pass. ruff clean. `.venv/bin/ipixel-busy-light scan` on this machine lists the real panel (live check; the panel must not be busy with the running service - stop it first with `systemctl --user stop ipixel-busy-light`, start it again afterwards).

- [ ] **Step 5: Commit** `feat: Windows stop handling, scan command and windowless launcher`

### Task 6: Install guides per platform

**Files:**
- Create: `docs/install-linux.md`, `docs/install-windows.md`
- Modify: `README.md`

- [ ] **Step 1: `docs/install-linux.md`** - move the README's Install, Run, service, linger and "Blanking before sleep" content here unchanged in substance; add `scan` as the way to find the address.

- [ ] **Step 2: `docs/install-windows.md`** - PowerShell steps, in order:
  1. Install Python 3.9+ (`winget install -e --id Python.Python.3.12`, or python.org with "Add to PATH").
  2. Get the code (`git clone https://github.com/stephaneminisini/ipixel-busy-light.git` or download ZIP), `cd` into it.
  3. `py -m venv .venv` then `.venv\Scripts\pip install .` (`".[google]"` for Google Calendar).
  4. Close the iPixel phone app, then `.venv\Scripts\ipixel-busy-light scan`.
  5. `copy .env.example .env`, `notepad .env`; fill every value including `LOG_FILE` (example `${LOCALAPPDATA}/ipixel-busy-light/busy-light.log`); link to the README configuration reference.
  6. Test: `.venv\Scripts\ipixel-busy-light run`, Ctrl+C to stop (panel blanks).
  7. Start at sign-in: PowerShell snippet creating `ipixel-busy-light.lnk` in `$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup` with `TargetPath` `"$PWD\.venv\Scripts\ipixel-busy-light-bg.exe"`, `Arguments` `run`, `WorkingDirectory` `"$PWD"`; start it now with `Start-Process` on the shortcut.
  8. Stop: `Stop-Process -Name ipixel-busy-light-bg` - the panel keeps its last status; it is blanked at the next start or outside active hours. Stop the background copy before running `run` in a console.
  9. Logs: `Get-Content $env:LOCALAPPDATA\ipixel-busy-light\busy-light.log -Tail 20 -Wait`.
  10. Uninstall: stop it, delete the shortcut and the folder.
  11. Troubleshooting: config errors only show when run in a console; scan finds nothing (Bluetooth off, panel off, phone app connected); sleep or shutdown before the end of hours leaves the last status shown.

- [ ] **Step 3: README** - keep title, badge, description, status table, Hardware; replace the install/run/service sections with an "Install" section linking both guides; add `ACTIVE_HOURS`, `ACTIVE_DAYS`, `LOG_FILE` (Windows only) to the configuration reference; add a line to the status table: outside active hours the panel is blank.

- [ ] **Step 4: Verify** `scripts/check-publishable.sh` prints `OK`; every relative link in the three files resolves (`ls` each target).

- [ ] **Step 5: Commit** `docs: per-platform install guides for Linux and Windows`

### Task 7: CI on Linux and Windows

**Files:**
- Create: `.github/workflows/tests.yml`

- [ ] **Step 1: Write the workflow.** Trigger on push and pull_request. Matrix `os: [ubuntu-latest, windows-latest]`, Python: the oldest available 3.9+ version on the runners and the newest stable. Steps: checkout, setup-python, `pip install -e ".[google,dev]"`, `ruff check .`, `ruff format --check .`, `pytest -q`.

- [ ] **Step 2: Commit** `ci: run tests on Linux and Windows`

- [ ] **Step 3: Push the branch and open a PR into `develop`** with the personal GitHub account (push with the `gh auth token --user stephaneminisini` credential helper used before; `GH_TOKEN` from the same for `gh pr create`). Expected: CI green on both OSes. A Windows-only failure is fixed with a RED->GREEN test like any other bug.

### Deployment note (after merge, owner involved)

The running Linux service reads the repo-root `.env`. After merging, that file needs `ACTIVE_HOURS` and `ACTIVE_DAYS` (ask the owner for the values) before the service restarts, or it will refuse to start. Append them without reading the file (it holds the API key), then `systemctl --user restart ipixel-busy-light` and check the journal.
