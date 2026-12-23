# iPixel Status Sign Implementation Plan

> The step-by-step test-first plan this project was built from, kept for
> reference. Later changes (no BUSY pulse, larger text, letter spacing, Pillow's
> built-in font, stale-BUSY blanking) are described in the design doc.

**Goal:** A Linux service that shows BUSY / FOCUS / FREE on an iPixel Color BLE LED panel, driven by Reclaim.ai or Google Calendar, configured entirely from `.env`, publishable as a public GitHub repo.

**Architecture:** A pure state function decides the status from provider-neutral `CalendarEvent`s. Two providers (Reclaim over httpx, Google over google-api-python-client) produce those events. An async service loop polls the provider, renders the status to an image with Pillow, and sends it to the panel through `pypixelcolor` only when the status changes; it blanks the panel on stop and before suspend (logind inhibitor over dbus-fast).

**Tech Stack:** Python 3.9+, pypixelcolor 0.5.x (bleak, Pillow), httpx, python-dotenv, dbus-fast, google-api-python-client + google-auth-oauthlib (optional extra `google`), pytest + pytest-asyncio, ruff.

**Spec:** `docs/design/2026-12-23-busy-signal-design.md`

## Global Constraints

- Repo: `~/dev/ipixel-status-sign`, package `ipixel_status_sign` (src layout), console script `ipixel-status-sign`. Public; license MIT.
- Every configurable value comes from environment / `.env`. **No defaults in code.** Missing or invalid variables raise one `ConfigError` listing every problem.
- Provider-only variables are required only for the selected provider.
- Never log or persist: API keys, OAuth tokens, event titles, descriptions, attendees, emails.
- Never commit: `.env`, OAuth client JSON, token directories, real calendar data, real MAC addresses, real calendar IDs, employer names. Tests use synthetic data only.
- The panel connection is opened only to send, then closed.
- Panel content is sent **only when the `Status` changes** (kind or `until`). No periodic re-send.
- Blank (power off) the panel on SIGTERM/SIGINT and before suspend; re-send current status on start and resume.
- `requires-python = ">=3.9"`: every module starts with `from __future__ import annotations`; no `match`, no `dataclass(slots=...)`.
- Exceptions: catch specific ones; document raised errors in docstrings. Lint clean with `ruff check` and `ruff format --check`.
- Git: conventional commits; feature branches off `develop`.

## Review Focus

1. Calendar API down or credentials expired mid-meeting: service keeps the current display, logs a warning each failed poll, recovers on the next good poll; Google refresh failure names the `google-login <account>` command. (Tests in Task 6 and Task 7.)
2. Panel out of range / BLE error while sending: no crash; status is retried on the next poll because `last_sent` is not updated. (Task 7.)
3. DST and mixed time zones: events are compared as aware datetimes; "til" is shown in `TIMEZONE`. (Task 3 `format_until` DST test.)
4. Custom text wider than the panel (e.g. long `FREE_TEXT`): renders clipped and centered, no exception. (Task 3.)
5. Boundary times: an event ending exactly at `now` is not current; meetings separated by exactly `BUSY_MERGE_GAP_MINUTES` merge, one minute more does not. (Task 2.)

---

### Task 1: Repository, packaging, and config loader

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `LICENSE`, `README.md` (stub: one paragraph + "work in progress"), `src/ipixel_status_sign/__init__.py`, `src/ipixel_status_sign/config.py`
- Move in: spec to `docs/design/2026-12-23-busy-signal-design.md`, this plan to `docs/plans/2026-12-23-status-sign-plan.md`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces (in `config.py`):
  - `class ConfigError(Exception)` with attribute `problems: list[str]`; `str()` joins them one per line.
  - `@dataclass(frozen=True) class DisplayConfig: busy_text: str; focus_text: str; free_text: str; busy_color: tuple[int, int, int]; focus_color: tuple[int, int, int]; free_color: tuple[int, int, int]; time_format: str  # "12h" | "24h"; timezone: ZoneInfo`
  - `@dataclass(frozen=True) class ReclaimConfig: api_key: str; calendar_ids: tuple[int, ...]`
  - `@dataclass(frozen=True) class GoogleCalendarRef: account: str; calendar_id: str`
  - `@dataclass(frozen=True) class GoogleConfig: oauth_client_file: Path; token_dir: Path; calendars: tuple[GoogleCalendarRef, ...]; focus_title_pattern: re.Pattern[str]`
  - `@dataclass(frozen=True) class Config: provider: str  # "reclaim" | "google"; panel_address: str; panel_brightness: int; poll_interval_seconds: int; busy_merge_gap: timedelta; log_level: str; display: DisplayConfig; reclaim: ReclaimConfig | None; google: GoogleConfig | None`
  - `def load_config(env: Mapping[str, str]) -> Config` — raises `ConfigError`.

- [ ] **Step 1: Create the repo and branches**

```bash
mkdir -p ~/dev/ipixel-status-sign && cd ~/dev/ipixel-status-sign
git init -b main
# add LICENSE (MIT, "Copyright (c) 2026 Stephane Minisini"), .gitignore, README stub
git add -A && git commit -m "chore: initial repository skeleton"
git branch develop
S=$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')
git worktree add .worktrees/status-sign-$S -b feature/status-sign-$S develop
```
`.gitignore` must contain at least: `.env`, `*.token.json`, `tokens/`, `client_secret*.json`, `.venv/`, `__pycache__/`, `.worktrees/`, `.pytest_cache/`, `.ruff_cache/`, `*.egg-info/`. All later work happens in the worktree.

- [ ] **Step 2: Write `pyproject.toml`**

hatchling build; `requires-python = ">=3.9"`; dependencies `pypixelcolor>=0.5,<0.6`, `httpx>=0.27`, `python-dotenv>=1.0`, `dbus-fast>=2.0; sys_platform == 'linux'`, `Pillow>=10`; extras `google = ["google-api-python-client>=2.100", "google-auth-oauthlib>=1.2"]`, `dev = ["pytest>=8", "pytest-asyncio>=0.23", "ruff>=0.6"]`; script `ipixel-status-sign = "ipixel_status_sign.cli:main"`; `[tool.pytest.ini_options] asyncio_mode = "auto"`; `[tool.ruff] line-length = 100`, lint select `E,F,I,B,UP`.
Create `.venv` with `python3 -m venv .venv && .venv/bin/pip install -e ".[google,dev]"`.

- [ ] **Step 3: Write `.env.example`**

Every variable from the spec's Configuration table, each preceded by a `#` comment explaining it and its allowed values, with placeholder values only (`PANEL_BLE_ADDRESS=AA:BB:CC:DD:EE:FF`, `RECLAIM_API_KEY=replace-me`, `RECLAIM_CALENDAR_IDS=111111,222222`, `GOOGLE_CALENDARS=work:primary,other:primary`, `BUSY_COLOR=#FF0000`, `FOCUS_COLOR=#8000FF`, `FREE_COLOR=#00C000`, `GOOGLE_FOCUS_TITLE_PATTERN=(?i)^focus time$`). Variable names exactly:
`CALENDAR_PROVIDER, PANEL_BLE_ADDRESS, PANEL_BRIGHTNESS, TIMEZONE, TIME_FORMAT, POLL_INTERVAL_SECONDS, BUSY_MERGE_GAP_MINUTES, BUSY_TEXT, FOCUS_TEXT, FREE_TEXT, BUSY_COLOR, FOCUS_COLOR, FREE_COLOR, LOG_LEVEL, RECLAIM_API_KEY, RECLAIM_CALENDAR_IDS, GOOGLE_OAUTH_CLIENT_FILE, GOOGLE_TOKEN_DIR, GOOGLE_CALENDARS, GOOGLE_FOCUS_TITLE_PATTERN`.

- [ ] **Step 4: Write failing tests in `tests/test_config.py`**

Use a helper `base_env()` returning a valid Reclaim env dict (synthetic values) and `google_env(tmp_path)` (creates a dummy client file).
- `test_valid_reclaim_env_loads`: `cfg.provider == "reclaim"`, `cfg.reclaim.calendar_ids == (111111, 222222)`, `cfg.google is None`, `cfg.display.busy_color == (255, 0, 0)`, `cfg.busy_merge_gap == timedelta(minutes=5)`.
- `test_valid_google_env_loads`: `cfg.google.calendars == (GoogleCalendarRef("work", "primary"), GoogleCalendarRef("other", "primary"))`, `cfg.reclaim is None`, pattern matches `"Focus time"`.
- `test_empty_env_lists_every_common_variable`: `load_config({})` raises `ConfigError`; each of the 14 common names appears in `problems`.
- `test_reclaim_vars_not_required_for_google` and `test_google_vars_not_required_for_reclaim`.
- `test_invalid_values_reported_together`: brightness `"abc"`, brightness `"101"`, address `"nope"`, timezone `"Mars/Base"`, colour `"red"`, time format `"am"`, poll interval `"0"`, provider `"outlook"`, `RECLAIM_CALENDAR_IDS="1,x"`, `GOOGLE_CALENDARS="noseparator"`, pattern `"("`, client file missing — one `ConfigError` whose `problems` names each offending variable.
- `test_blank_value_counts_as_missing`: `BUSY_TEXT="  "` is reported.
- `test_error_messages_never_echo_secret`: invalid env with `RECLAIM_API_KEY="sekrit"` plus another error → `"sekrit"` not in `str(err)`.

- [ ] **Step 5: Run and see them fail**

Run: `.venv/bin/pytest tests/test_config.py -v` — Expected: FAIL (ImportError).

- [ ] **Step 6: Implement `load_config`**

Validation: provider in {reclaim, google}; MAC `^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$`; brightness int 0-100 (pypixelcolor's range); `ZoneInfo(name)` succeeds; time format in {12h, 24h}; poll interval int >= 15; merge gap int >= 0; colours `^#[0-9A-Fa-f]{6}$`; log level in {DEBUG, INFO, WARNING, ERROR}; texts non-blank (stripped); Reclaim IDs comma-separated ints, at least one; Google calendars comma-separated `label:calendar_id`, label `^[a-z0-9_-]+$`, at least one; pattern compiles; client file exists. Collect all problems, then raise once.

- [ ] **Step 7: Run tests and lint**

Run: `.venv/bin/pytest -v && .venv/bin/ruff check . && .venv/bin/ruff format --check .` — Expected: all pass, no warnings.

- [ ] **Step 8: Commit**

`git commit -m "feat: add env-only config loader with full validation"` (include pyproject, .env.example, docs moves).

---

### Task 2: Event model and status rules

**Files:**
- Create: `src/ipixel_status_sign/status.py`
- Test: `tests/test_status.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class CalendarEvent: start: datetime; end: datetime; all_day: bool; marked_free: bool; has_other_attendees: bool; self_declined: bool; is_focus: bool` (start/end timezone-aware).
  - `class StatusKind(str, Enum): BUSY = "busy"; FOCUS = "focus"; FREE = "free"`
  - `@dataclass(frozen=True) class Status: kind: StatusKind; until: datetime | None` (`until` set only for BUSY).
  - `def decide_status(events: Sequence[CalendarEvent], now: datetime, merge_gap: timedelta) -> Status`

- [ ] **Step 1: Write failing tests** (helper `ev(start_min, end_min, **flags)` builds events relative to a fixed aware `NOW`)
- `test_no_events_is_free` → `Status(FREE, None)`.
- `test_meeting_with_others_is_busy_until_end`.
- `test_declined_meeting_is_free`; `test_meeting_without_other_attendees_is_free`; `test_all_day_event_is_free`; `test_marked_free_meeting_is_free`.
- `test_focus_block_is_focus`; `test_focus_marked_free_is_free`.
- `test_busy_beats_focus` (overlapping).
- `test_event_ending_exactly_now_is_not_current`; `test_event_starting_exactly_now_is_current`.
- `test_back_to_back_meetings_merge` (0–30, 30–60 → until 60).
- `test_gap_equal_to_merge_gap_merges` (gap 5, 0–30 and 35–60 → until 60); `test_gap_larger_than_merge_gap_does_not_merge` (36–60 → until 30).
- `test_overlapping_meetings_use_latest_end`; `test_future_meeting_alone_is_not_busy`.
- `test_mixed_timezones_compare_correctly` (one event in UTC, one in America/Los_Angeles).

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_status.py -v` — Expected: FAIL.

- [ ] **Step 3: Implement**

Current = `start <= now < end`. Busy event = `not all_day and not marked_free and has_other_attendees and not self_declined`. Focus event = `is_focus and not marked_free and not all_day`. Busy run end:
```python
until = max(e.end for e in current_busy)
for e in sorted(busy_events, key=lambda e: e.start):
    if e.start <= until + merge_gap and e.end > until:
        until = e.end
```

- [ ] **Step 4: Run tests + ruff** — Expected: PASS, clean.

- [ ] **Step 5: Commit** `feat: add calendar event model and status rules`

---

### Task 3: Rendering

**Files:**
- Create: `src/ipixel_status_sign/render.py`, `src/ipixel_status_sign/fonts/` (bundled pixel font + its license file)
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `Status`, `StatusKind` (Task 2); `DisplayConfig` (Task 1).
- Produces:
  - `@dataclass(frozen=True) class RenderedImage: data: bytes; extension: str  # ".gif" | ".png"`
  - `def format_until(until: datetime, tz: ZoneInfo, time_format: str) -> str` → `"til 8:00"` (12h, no am/pm, no leading zero) or `"til 20:00"` (24h).
  - `def render_status(status: Status, display: DisplayConfig, width: int, height: int) -> RenderedImage`

- [ ] **Step 1: Write failing tests**
- `test_format_until_12h` (20:00 local → `"til 8:00"`), `test_format_until_24h` (`"til 20:00"`), `test_format_until_converts_timezone` (UTC input shown in America/Los_Angeles), `test_format_until_across_dst` (2026-03-08 10:30 UTC → `"til 3:30"` in America/Los_Angeles).
- `test_free_renders_static_png_of_panel_size` (64x16 and 32x32): open with Pillow, size matches, extension `.png`.
- `test_free_text_uses_configured_colour`: at least one pixel equals `free_color`; every non-black pixel equals `free_color` (text drawn without anti-aliasing, `draw.fontmode = "1"`).
- `test_busy_renders_animated_gif`: `.gif`, `n_frames >= 4`, size matches, includes pixels of `busy_color` at full brightness in some frame.
- `test_focus_renders_in_focus_colour`.
- `test_text_wider_than_panel_is_clipped_not_raised`: `FREE_TEXT="AVAILABLE FOR A CHAT NOW"` on 64x16 → returns image of 64x16.

- [ ] **Step 2: Run** — Expected: FAIL.

- [ ] **Step 3: Implement**

Black background. Use a bundled bitmap/pixel TTF with an MIT/OFL/public-domain license that is crisp at 7-8 px glyph height (record the font name and license in `fonts/LICENSE-<font>.txt` and README credits). Layout: FOCUS/FREE single centered line; BUSY two centered lines (`busy_text`, `format_until(...)`) when `height >= 16`, else one line `busy_text` only. Pulse: 8 frames, brightness ramp 40%→100%→40%, 150 ms per frame, loop forever. Clipping: draw centered; Pillow clips at the canvas edge.

- [ ] **Step 4: Run tests + ruff** — PASS, clean. Also write `/tmp/ipixel-preview/*.png|gif` via a throwaway snippet and look at them (Read tool) to confirm legibility.

- [ ] **Step 5: Commit** `feat: render status images for the panel`

---

### Task 4: Panel adapter

**Files:**
- Create: `src/ipixel_status_sign/panel.py`
- Test: `tests/test_panel.py`

**Interfaces:**
- Consumes: `RenderedImage` (Task 3).
- Produces:
  - `class PanelError(Exception)`
  - `class Panel(Protocol): async def resolution(self) -> tuple[int, int]; async def show(self, image: RenderedImage) -> None; async def blank(self) -> None`
  - `class IPixelPanel` implementing `Panel`: `__init__(self, address: str, brightness: int, client_factory: Callable[[str], Any] = <pypixelcolor AsyncClient>)`. (The factory is an injection seam for tests, not a config default.)

- [ ] **Step 1: Write failing tests** with a `FakeClient` recording calls (`connect`, `get_device_info` returning an object with `width=64, height=16`, `set_power`, `set_brightness`, `send_image`, `disconnect`).
- `test_resolution_reads_device_info_once_and_caches`.
- `test_show_powers_on_sets_brightness_sends_and_disconnects` (call order `connect, set_power(True), set_brightness(b), send_image(path ending in .gif or .png, save_slot=0), disconnect`; temp file deleted afterwards).
- `test_blank_powers_off_and_disconnects`.
- `test_disconnect_happens_even_when_send_fails`.
- `test_ble_errors_are_wrapped_in_panel_error` (fake raises `bleak.exc.BleakError` and `asyncio.TimeoutError` → `PanelError`).

- [ ] **Step 2: Run** — FAIL.

- [ ] **Step 3: Implement** with `pypixelcolor.client.AsyncClient`; write image bytes to a `tempfile.NamedTemporaryFile(suffix=image.extension, delete=False)`, send, then unlink; wrap each operation in `asyncio.wait_for(..., 60)`; `finally: disconnect`. Catch `BleakError`, `asyncio.TimeoutError`, `OSError` only.

- [ ] **Step 4: Run tests + ruff** — PASS, clean.

- [ ] **Step 5: Live check** (maintainer's panel; phone app closed): a throwaway script sends a FREE image, waits 5 s, blanks, waits 5 s, sends BUSY. Confirm visually what the panel showed at each step. Measure and note send duration for each.

- [ ] **Step 6: Commit** `feat: add BLE panel adapter`

---

### Task 5: Reclaim provider

**Files:**
- Create: `src/ipixel_status_sign/providers/__init__.py` (defines `ProviderError` and `class CalendarProvider(Protocol): async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]`), `src/ipixel_status_sign/providers/reclaim.py`
- Test: `tests/test_reclaim.py`, `tests/fixtures/reclaim_events.json` (synthetic)

**Interfaces:**
- Consumes: `ReclaimConfig` (Task 1), `CalendarEvent` (Task 2).
- Produces: `ProviderError(Exception)`, `CalendarProvider`, `class ReclaimProvider: __init__(self, cfg: ReclaimConfig, http: httpx.AsyncClient)`.

- [ ] **Step 1: Verify the API (needs a real Reclaim API key in `.env`)**

Create a key in Reclaim's developer settings and adds `RECLAIM_API_KEY` and `RECLAIM_CALENDAR_IDS` to the worktree `.env`. Probe read-only with httpx from a scratch script outside the repo (bearer auth, base `https://api.app.reclaim.ai`), starting with `GET /api/events` over a two-day range, then the other paths the community docs list (`/api/events/v2`, `/api/planner/events/list`). Print **only field names and enum values**, never titles/emails. Confirm fields for: calendar ID, start, end, all-day, free/busy (transparency), attendees with self flag and response status, focus category.
**Stop condition:** if any of those is missing or unreliable, stop and report back (spec). Record the chosen endpoint, params, and field mapping in a short section of `docs/providers.md`.

- [ ] **Step 2: Build the synthetic fixture** mirroring the real response shape: one busy meeting, one declined, one all-day, one marked free, one focus block, one event on a non-configured calendar, one with no other attendees. Fake IDs/emails (`a@example.com`).

- [ ] **Step 3: Write failing tests** using `httpx.MockTransport`:
- `test_maps_fixture_to_calendar_events` (count, flags per event as designed above).
- `test_filters_to_configured_calendars`.
- `test_sends_bearer_token_and_date_range`.
- `test_http_error_raises_provider_error` (401, 500, `httpx.ConnectError`), and message contains the status code but not the key.
- `test_malformed_payload_raises_provider_error`.

- [ ] **Step 4: Run** — FAIL. **Step 5: Implement** per the recorded mapping; 30 s timeout. **Step 6: Run tests + ruff** — PASS, clean.

- [ ] **Step 7: Commit** `feat: add Reclaim calendar provider`

---

### Task 6: Google provider and login command

**Files:**
- Create: `src/ipixel_status_sign/providers/google.py`
- Test: `tests/test_google.py`

**Interfaces:**
- Consumes: `GoogleConfig`, `GoogleCalendarRef` (Task 1); `CalendarEvent` (Task 2); `ProviderError` (Task 5).
- Produces:
  - `class GoogleProvider: __init__(self, cfg: GoogleConfig, service_factory: Callable[[str], Any])` — factory takes an account label and returns a Calendar v3 service.
  - `def build_service(cfg: GoogleConfig, account: str) -> Any` — loads `<token_dir>/<account>.token.json`, refreshes, raises `ProviderError("... run: ipixel-status-sign google-login <account>")` if missing or refresh fails.
  - `def google_login(cfg: GoogleConfig, account: str) -> Path` — `InstalledAppFlow.from_client_secrets_file(..., scopes=["https://www.googleapis.com/auth/calendar.readonly"]).run_local_server(port=0)`; writes token file with mode 0600, creating `token_dir` with mode 0700.

- [ ] **Step 1: Write failing tests** with a fake service returning canned `events().list().execute()` pages (synthetic):
- `test_maps_google_fields`: `start.date` → `all_day`; `transparency == "transparent"` → `marked_free`; attendees excluding `self` and `resource` → `has_other_attendees`; self `responseStatus == "declined"` → `self_declined`; `eventType == "focusTime"` or summary matches pattern → `is_focus`; `status == "cancelled"` skipped.
- `test_queries_each_configured_calendar_with_single_events`: asserts `calendarId`, `singleEvents=True`, RFC3339 `timeMin`/`timeMax`, and a `fields` mask limited to `items(start,end,transparency,eventType,status,summary,attendees(self,responseStatus,resource)),nextPageToken`.
- `test_follows_pagination`.
- `test_http_error_raises_provider_error` (`googleapiclient.errors.HttpError`).
- `test_missing_token_tells_user_to_run_login` (`build_service` on empty token dir).

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement**; run blocking API calls via `asyncio.to_thread`. **Step 4: Run tests + ruff** — PASS, clean.

- [ ] **Step 5: Commit** `feat: add Google Calendar provider and login`

---

### Task 7: Service loop, suspend/stop blanking, CLI

**Files:**
- Create: `src/ipixel_status_sign/service.py`, `src/ipixel_status_sign/sleep.py`, `src/ipixel_status_sign/cli.py`, `src/ipixel_status_sign/logging_setup.py`
- Test: `tests/test_service.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `class StatusService: __init__(self, cfg: Config, provider: CalendarProvider, panel: Panel, clock: Callable[[], datetime])`; `async def tick(self) -> None` (one poll); `async def run(self, stop: asyncio.Event) -> None` (loop `tick` every `poll_interval_seconds` until `stop`, then `blank`); `async def on_suspend(self) -> None` (blank, forget `last_sent`); `async def on_resume(self) -> None` (forget `last_sent`, `tick`).
  - `class SleepWatcher: __init__(self, on_suspend: Callable[[], Awaitable[None]], on_resume: Callable[[], Awaitable[None]])`; `async def start(self) -> None`; `async def stop(self) -> None` — holds a logind `delay` inhibitor (`what="sleep"`) via `org.freedesktop.login1.Manager.Inhibit`, listens to `PrepareForSleep`, releases the fd after `on_suspend`, re-takes it after resume.
  - `def configure_logging(level: str) -> None` — JSON-lines to stderr (journal captures it): `ts, level, event, ...fields`.
  - `def make_provider(cfg: Config) -> CalendarProvider` in `cli.py` (Reclaim with an `httpx.AsyncClient`, or Google with `build_service`).
  - CLI `main(argv: list[str] | None = None) -> int` with subcommands `run`, `status` (prints `kind` and `until` only; no panel), `google-login <account>`. Loads `.env` from the working directory with `load_dotenv()` (existing environment wins), then `load_config(os.environ)`; on `ConfigError` prints problems to stderr and returns 2.

- [ ] **Step 1: Write failing tests** with `FakeProvider` (scripted results/exceptions), `FakePanel` (records calls, can raise `PanelError`), controllable clock:
- `test_first_tick_sends_status`; `test_unchanged_status_is_not_resent`; `test_busy_until_change_is_resent`.
- `test_provider_error_keeps_display_and_logs_warning` (no panel call; next good tick sends if changed).
- `test_panel_error_retries_next_tick` (first `show` raises, second tick calls `show` again).
- `test_stop_blanks_panel`; `test_suspend_blanks_and_resume_resends` (after resume, same status is sent again).
- `test_fetch_window_covers_merge_lookahead`: provider called with `start <= now - 1 day` and `end >= now + 1 day`.
- `test_logs_contain_no_event_titles`: fake events carry no titles, so instead assert log records contain only keys from an allow-list (`kind, until, error_type, provider`).
- CLI: `test_cli_config_error_exits_2_and_lists_problems`; `test_cli_status_prints_kind` (monkeypatched `make_provider`).

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement**. SIGTERM/SIGINT set `stop` via `loop.add_signal_handler`. Blank on stop is best effort with a 15 s timeout; failures logged. If `SleepWatcher.start()` fails (no logind), log a warning and continue. **Step 4: Run all tests + ruff** — PASS, clean.

- [ ] **Step 5: Live check (Reclaim)**: `ipixel-status-sign status` prints the expected kind for "now" per the real calendar; then `ipixel-status-sign run` in the foreground for 3 polls; confirm the panel shows the right status; Ctrl-C blanks the panel.

- [ ] **Step 6: Commit** `feat: add status service, suspend blanking, and CLI`

---

### Task 8: systemd unit, README, publish check

**Files:**
- Create: `systemd/ipixel-status-sign.service`, `docs/providers.md` (finish), `scripts/check-publishable.sh`
- Modify: `README.md`

- [ ] **Step 1: systemd user unit**

`Type=simple`, `WorkingDirectory=%h/dev/ipixel-status-sign` (README says to adjust), `ExecStart=<WorkingDirectory>/.venv/bin/ipixel-status-sign run`, `Restart=on-failure`, `RestartSec=30`, `KillSignal=SIGTERM`, `TimeoutStopSec=30`, `After=bluetooth.target`, `WantedBy=default.target`. The CLI reads `.env` from the working directory.

- [ ] **Step 2: README**

Sections: what it does (with the three states), hardware (iPixel Color BLE panels; tested 64x16), install, `.env` setup (point to `.env.example`), Reclaim key creation, Google OAuth client creation + `google-login` per account, finding the panel address (`bluetoothctl devices`), running in foreground, installing the user service (`systemctl --user enable --now`), troubleshooting (phone app must be closed while updating; weak signal), privacy notes (what is read, nothing logged), credits (`pypixelcolor`, font), unofficial/not affiliated, license.

- [ ] **Step 3: `scripts/check-publishable.sh`**

Fails (exit 1) if `git grep` over the tree **and** `git log -p --all` finds: any email not `@example.com`, a MAC address other than `AA:BB:CC:DD:EE:FF`, the strings in an ignored local file `.publish-denylist` (real calendar IDs, domains, device address; the file itself is git-ignored), or tracked files matching `.env`, `*token*.json`, `client_secret*.json`. Run it; Expected: exit 0.

- [ ] **Step 4: Install and run as a service on the maintainer's desktop**; check `journalctl --user -u ipixel-status-sign -f` for one state change; `systemctl --user stop` blanks the panel; suspend/resume once while watching the panel.

- [ ] **Step 5: Commit** `docs: add README, systemd unit, and publish check`; then merge the feature branch into `develop` locally. Publishing (creating the GitHub repo, pushing, merging to `main`) is a separate manual step.
