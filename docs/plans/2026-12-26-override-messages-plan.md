# Override Messages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the owner override the panel with a custom (still or scrolling) message or a forced BUSY from `say` / `busy` / `clear` commands.

**Architecture:** Commands write `.override.json` next to `.env`; the service polls it every 2 s and shows the override ahead of the calendar until it expires. A new `override.py` holds the file format, parsing and expiry; `render.py` gains `render_message` (PNG when it fits, scrolling GIF otherwise, rotated for the mount); `hours.py` gains `next_change` for the active-hours expiry.

**Tech Stack:** Python 3.10+, asyncio, Pillow (GIF), pypixelcolor, pytest + pytest-asyncio, ruff.

**Spec:** `docs/design/2026-12-26-override-messages-design.md`

## Global Constraints

- Every `.env` setting is required, no defaults; the only new one is `MESSAGE_COLOR` (`#RRGGBB`).
- Scroll: 2 px per frame, 130 ms per frame, text enters from the right edge and leaves on the left, loops; refuse a scrolling GIF over 16,000 bytes (as the app encodes it).
- Message text: non-empty, Latin-1 only.
- `--color`: `#RRGGBB`, `RRGGBB`, or `red green blue yellow orange purple pink cyan white`.
- `--for`: `30m`, `2h`, `1h30m`; `--until`: `HH:MM` 24-hour, today in `TIMEZONE`, must be in the future; mutually exclusive, both optional.
- Override expires at the earliest of: typed end, `clear`, next active-hours change after it was set. `til` on a forced BUSY shows only the typed end.
- The command never talks to the panel. Message text never appears in logs.
- Same behaviour on Linux and Windows; CI runs both.
- ruff (target py310, line length 100) clean; `from __future__ import annotations` in every module; ASCII only.
- Run `scripts/check-publishable.sh` before committing docs.

## Review Focus

1. A malformed or half-edited `.override.json` - ignored and logged once per change, service keeps running. Pinned in Task 5.
2. Service restarted while an override is set - the override shows again on the first tick unless expired. Pinned in Task 5.
3. Override expired while the Linux computer slept - on resume the calendar status shows and the file is deleted. Pinned in Task 5.
4. `--until 25:00`, `--until 2pm`, a past time, `--for 0m`, `--for 5x`, both flags - exit 2, nothing written. Pinned in Task 6.
5. Set Friday 23:00 with hours 08:00-17:00 Mon-Fri - expires Monday 08:00 local, including across a DST change. Pinned in Task 1.

---

### Task 1: Next active-hours change

**Files:**
- Modify: `src/ipixel_busy_light/hours.py`
- Test: `tests/test_hours.py`

**Interfaces:**
- Produces: `ActiveHours.next_change(self, now: datetime, tz: ZoneInfo) -> datetime | None` - the first instant after `now` at which `is_active` flips; `None` when it never flips (always on, or never active).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_hours.py`; `NY`, `MON_FRI`, `HOURS`, `at()` already exist):

```python
def test_next_change_during_hours_is_end_of_day_window():
    assert HOURS.next_change(at(2026, 12, 23, 10, 0), NY) == at(2026, 12, 23, 17, 0)


def test_next_change_before_hours_is_start():
    assert HOURS.next_change(at(2026, 12, 23, 6, 0), NY) == at(2026, 12, 23, 8, 0)


def test_next_change_friday_night_is_monday_start():
    assert HOURS.next_change(at(2026, 12, 25, 23, 0), NY) == at(2026, 12, 28, 8, 0)


def test_next_change_across_dst_uses_local_wall_time():
    # Sat 2027-03-13 (DST starts Sun 03-14 in New York); next start is Mon 08:00 EDT.
    result = HOURS.next_change(at(2027, 3, 13, 12, 0), NY)
    assert result == datetime(2027, 3, 15, 8, 0, tzinfo=NY)
    assert result.utcoffset() == timedelta(hours=-4)


def test_next_change_always_on_is_none():
    assert (
        ActiveHours(0, 1440, frozenset(range(7))).next_change(at(2026, 12, 23, 10, 0), NY) is None
    )


def test_next_change_all_day_on_weekdays_flips_at_saturday_midnight():
    hours = ActiveHours(0, 1440, MON_FRI)
    assert hours.next_change(at(2026, 12, 25, 10, 0), NY) == at(2026, 12, 26, 0, 0)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_hours.py -q` - Expected: new tests FAIL (no attribute).

- [ ] **Step 3: Implement.** Candidate instants: for each local date from today through today + 8 days, local midnight, `start_minute` and `end_minute` (1440 means next midnight) as aware datetimes in `tz`; return the earliest candidate `> now` whose `is_active` differs from `is_active(now)`; `None` if none. Build local times with `datetime.combine(date, time, tzinfo=tz)` so DST is wall-clock.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` and ruff - Expected: all pass, clean.

- [ ] **Step 5: Commit** `feat: find the next change of active hours`

### Task 2: Override model, parsing and files

**Files:**
- Create: `src/ipixel_busy_light/override.py`, `tests/test_override.py`
- Modify: `.gitignore` (add `.override.json`, `.panel.json`)

**Interfaces:**
- Consumes: `ActiveHours.next_change` (Task 1), `RGB` from `config`.
- Produces:
  - `OVERRIDE_FILE = ".override.json"`, `PANEL_FILE = ".panel.json"`, `COLOR_NAMES: dict[str, RGB]`.
  - `@dataclass(frozen=True) class Override: kind: str; text: str; color: RGB; expires: datetime | None; shown_until: datetime | None; set_at: datetime` (`kind` is `"message"` or `"busy"`; `text` is `""` for busy).
  - `Override.is_expired(self, now: datetime) -> bool` (`expires is not None and now >= expires`).
  - `class OverrideFileError(Exception)`.
  - `parse_duration(value: str) -> timedelta`, `parse_until(value: str, now: datetime, tz: ZoneInfo) -> datetime`, `parse_color(value: str) -> RGB` - all raise `ValueError`.
  - `compute_expires(now: datetime, shown_until: datetime | None, hours: ActiveHours, tz: ZoneInfo) -> datetime | None` - min of the non-None of `shown_until` and `hours.next_change(now, tz)`.
  - `write_override(path: Path, override: Override) -> None` (atomic: temp file in same dir + `os.replace`), `read_override(path: Path) -> Override | None` (None if missing; `OverrideFileError` if unreadable/malformed), `clear_override(path: Path) -> bool` (True if a file was removed).
  - `write_panel_size(path: Path, width: int, height: int) -> None`, `read_panel_size(path: Path) -> tuple[int, int] | None` (None if missing or malformed).

- [ ] **Step 1: Write the failing tests** in `tests/test_override.py`:

```python
NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 23, 10, 0, tzinfo=NY)  # Wednesday
OFFICE = ActiveHours(480, 1020, frozenset(range(5)))


@pytest.mark.parametrize("value,minutes", [("30m", 30), ("2h", 120), ("1h30m", 90), ("90m", 90)])
def test_parse_duration(value, minutes):
    assert parse_duration(value) == timedelta(minutes=minutes)


@pytest.mark.parametrize("value", ["0m", "5x", "", "h", "1.5h", "-5m", "30"])
def test_parse_duration_invalid(value):
    with pytest.raises(ValueError):
        parse_duration(value)


def test_parse_until_today():
    assert parse_until("14:00", NOW, NY) == datetime(2026, 12, 23, 14, 0, tzinfo=NY)


@pytest.mark.parametrize("value", ["09:00", "10:00", "25:00", "2pm", "14", "14:60"])
def test_parse_until_invalid_or_past(value):
    with pytest.raises(ValueError):
        parse_until(value, NOW, NY)


@pytest.mark.parametrize(
    "value,rgb",
    [
        ("#FF8800", (255, 136, 0)),
        ("ff8800", (255, 136, 0)),
        ("Red", (255, 0, 0)),
        ("purple", COLOR_NAMES["purple"]),
    ],
)
def test_parse_color(value, rgb):
    assert parse_color(value) == rgb


@pytest.mark.parametrize("value", ["#FF88", "mauve", "", "#GG0000"])
def test_parse_color_invalid(value):
    with pytest.raises(ValueError):
        parse_color(value)


def test_color_names_cover_the_documented_set():
    assert set(COLOR_NAMES) == {
        "red",
        "green",
        "blue",
        "yellow",
        "orange",
        "purple",
        "pink",
        "cyan",
        "white",
    }


def test_expires_is_end_of_hours_without_typed_end():
    assert compute_expires(NOW, None, OFFICE, NY) == datetime(2026, 12, 23, 17, 0, tzinfo=NY)


def test_expires_is_typed_end_when_earlier():
    typed = datetime(2026, 12, 23, 14, 0, tzinfo=NY)
    assert compute_expires(NOW, typed, OFFICE, NY) == typed


def test_expires_is_end_of_hours_when_typed_end_is_later():
    typed = datetime(2026, 12, 23, 19, 0, tzinfo=NY)
    assert compute_expires(NOW, typed, OFFICE, NY) == datetime(2026, 12, 23, 17, 0, tzinfo=NY)


def test_expires_none_when_always_on_and_no_typed_end():
    assert compute_expires(NOW, None, ActiveHours(0, 1440, frozenset(range(7))), NY) is None


def test_round_trip(tmp_path):
    ov = Override("message", "Back at 2", (255, 136, 0), NOW + timedelta(hours=4), None, NOW)
    write_override(tmp_path / OVERRIDE_FILE, ov)
    assert read_override(tmp_path / OVERRIDE_FILE) == ov
    assert [p.name for p in tmp_path.iterdir()] == [OVERRIDE_FILE]  # no temp file left


def test_read_missing_is_none(tmp_path):
    assert read_override(tmp_path / OVERRIDE_FILE) is None


@pytest.mark.parametrize("content", ["", "{", "[]", '{"kind": "dance"}', '{"kind": "busy"}'])
def test_read_malformed_raises(tmp_path, content):
    (tmp_path / OVERRIDE_FILE).write_text(content)
    with pytest.raises(OverrideFileError):
        read_override(tmp_path / OVERRIDE_FILE)


def test_clear(tmp_path):
    write_override(tmp_path / OVERRIDE_FILE, Override("busy", "", (255, 0, 0), None, None, NOW))
    assert clear_override(tmp_path / OVERRIDE_FILE) is True
    assert clear_override(tmp_path / OVERRIDE_FILE) is False


def test_is_expired():
    ov = Override("busy", "", (255, 0, 0), NOW, None, NOW - timedelta(hours=1))
    assert ov.is_expired(NOW) and not ov.is_expired(NOW - timedelta(seconds=1))


def test_panel_size_round_trip_and_missing(tmp_path):
    assert read_panel_size(tmp_path / PANEL_FILE) is None
    write_panel_size(tmp_path / PANEL_FILE, 64, 16)
    assert read_panel_size(tmp_path / PANEL_FILE) == (64, 16)
    (tmp_path / PANEL_FILE).write_text("nope")
    assert read_panel_size(tmp_path / PANEL_FILE) is None
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_override.py -q` - Expected: FAIL (module missing).

- [ ] **Step 3: Implement `override.py`.** JSON fields: `kind`, `text`, `color` (list of 3 ints 0-255), `expires`, `shown_until`, `set_at` (ISO 8601 with offset or null). Validation on read: kind in {message, busy}; message needs non-empty text; color valid; datetimes aware. Durations: `^(?:(\d+)h)?(?:(\d+)m)?$`, at least one part, total > 0. Colour names: red `#FF0000`, green `#00C000`, blue `#0060FF`, yellow `#FFD000`, orange `#FF8000`, purple `#8000FF`, pink `#FF40A0`, cyan `#00D0FF`, white `#FFFFFF`. Add both file names to `.gitignore` under "Local configuration".

- [ ] **Step 4: Run** `.venv/bin/pytest -q` and ruff - Expected: all pass, clean.

- [ ] **Step 5: Commit** `feat: override file format, parsing and expiry`

### Task 3: MESSAGE_COLOR setting

**Files:**
- Modify: `src/ipixel_busy_light/config.py`, `tests/conftest.py`, `tests/test_config.py`, `.env.example`

**Interfaces:**
- Produces: `DisplayConfig.message_color: RGB` (new field after `free_color`).

- [ ] **Step 1: Failing tests.** Add `"MESSAGE_COLOR": "#FFFFFF"` to `linux_env()` in `tests/test_config.py` and `"MESSAGE_COLOR"` to `COMMON_VARS`; add `message_color=(255, 255, 255)` to the `cfg` fixture. New test:

```python
def test_message_color_loaded():
    assert load_config(linux_env(), platform="linux").display.message_color == (255, 255, 255)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config.py -q` - Expected: FAIL.

- [ ] **Step 3: Implement.** Parse `MESSAGE_COLOR` with the existing `_color` alongside the other colours. `.env.example`: after the status colours, `# Colour for messages from "say" when --color is not given, as #RRGGBB` and `MESSAGE_COLOR=#FFFFFF`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` and ruff - Expected: all pass, clean.

- [ ] **Step 5: Commit** `feat: add MESSAGE_COLOR setting`

### Task 4: Render a message (still or scrolling)

**Files:**
- Modify: `src/ipixel_busy_light/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `DisplayConfig.rotation`, existing `_text_mask`, `_stacked_glyphs`, `_layout_mask`, `_stacked_mask`, `_to_panel`, `_colorize`.
- Produces:
  - Constants `SCROLL_STEP_PX = 2`, `SCROLL_FRAME_MS = 130`, `MAX_ANIMATION_BYTES = 16_000`.
  - `class MessageTooLong(Exception)`.
  - `message_fits(text: str, display: DisplayConfig, width: int, height: int) -> bool`.
  - `render_message(text: str, color: RGB, display: DisplayConfig, width: int, height: int) -> RenderedImage` - PNG (`.png`) when it fits, GIF (`.gif`) otherwise. Raises `MessageTooLong` when the GIF exceeds `MAX_ANIMATION_BYTES`.

- [ ] **Step 1: Failing tests** in `tests/test_render.py` (use `dataclasses.replace(display, rotation=...)` on the fixture's display):

```python
def frames(img):
    return [f.copy() for f in ImageSequence.Iterator(Image.open(io.BytesIO(img.data)))]


def test_short_message_is_still_png(cfg):
    img = render_message("Hi", (255, 136, 0), cfg.display, 64, 16)
    assert img.extension == ".png"
    assert (255, 136, 0) in {
        c for _, c in Image.open(io.BytesIO(img.data)).convert("RGB").getcolors()
    }


def test_long_message_scrolls_as_gif(cfg):
    img = render_message("Hello there friend", (255, 136, 0), cfg.display, 64, 16)
    assert img.extension == ".gif"
    fs = frames(img)
    assert fs[0].size == (64, 16)
    assert Image.open(io.BytesIO(img.data)).info["duration"] == 130
    assert fs[0].convert("RGB").getbbox() is None  # starts off the right edge
    assert len(fs) == (text_width("Hello there friend") + 64 + 1) // 2


def test_scroll_frames_turned_for_rotation_180(cfg):
    upright = frames(render_message("Hello there friend", (255, 0, 0), cfg.display, 64, 16))
    turned = frames(
        render_message(
            "Hello there friend", (255, 0, 0), replace(cfg.display, rotation=180), 64, 16
        )
    )
    assert len(upright) == len(turned)
    assert list(turned[10].convert("RGB").getdata()) == list(
        upright[10].convert("RGB").transpose(Image.Transpose.ROTATE_180).getdata()
    )


def test_stacked_mount_scrolls_vertically(cfg):
    img = render_message("Hello there", (255, 0, 0), replace(cfg.display, rotation=90), 64, 16)
    assert img.extension == ".gif" and frames(img)[0].size == (64, 16)


def test_message_fits_rules(cfg):
    assert message_fits("Back at 2", cfg.display, 64, 16)
    assert not message_fits("Back at 2 - in the garden", cfg.display, 64, 16)


def test_about_28_characters_is_the_limit(cfg):
    render_message("Back at 2 - in the garden, k", (0, 192, 0), cfg.display, 64, 16)  # no raise
    with pytest.raises(MessageTooLong):
        render_message("Back at 2 - in the garden, knock loudly", (0, 192, 0), cfg.display, 64, 16)
```

(`text_width(text)` is a test helper returning `_text_mask(text).width`.)

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_render.py -q` - Expected: new tests FAIL.

- [ ] **Step 3: Implement.**
  - Fit rule: at rotation 0/180, `_text_mask(text).width <= width`; at 90/270, the stacked glyphs at factor 1 with gap 1 fit the viewer height (`width` of the panel).
  - Still: reuse the status path (`_layout_mask([text], ...)` or `_stacked_mask(text, height, width)`), colourise, `_to_panel`, PNG.
  - Scroll at 0/180: strip = `width` blank + text mask (vertically centred) + `width` blank; frame `k` is the `width`-wide window at `x = k * SCROLL_STEP_PX` for `x` in `range(0, text_width + width, SCROLL_STEP_PX)`. At 90/270: build the stacked column (glyphs at factor 1, gap 1, centred in the viewer width = panel height) and scroll upward the same way along the viewer height (= panel width). Each frame colourised, `_to_panel`, converted to palette (`colors=4`). Save GIF with `save_all`, `duration=SCROLL_FRAME_MS`, `loop=0`. Raise `MessageTooLong` if `len(data) > MAX_ANIMATION_BYTES`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` and ruff - Expected: all pass, clean.

- [ ] **Step 5: Commit** `feat: render override messages, scrolling long ones`

### Task 5: Service shows overrides

**Files:**
- Modify: `src/ipixel_busy_light/service.py`, `src/ipixel_busy_light/logging_setup.py`, `src/ipixel_busy_light/cli.py` (`_run` wiring only)
- Test: `tests/test_service.py`

**Interfaces:**
- Consumes: `read_override`, `clear_override`, `write_panel_size`, `Override`, `OverrideFileError` (Task 2); `render_message`, `MessageTooLong` (Task 4).
- Produces:
  - `StatusService(cfg, provider, panel, clock, override_path: Path, panel_file: Path)` (two new required keyword-capable params).
  - `StatusService.check_override(self) -> None` - reads the file; if the override state changed (appeared, changed, removed, expired, became invalid), re-evaluates immediately. Never raises.
  - `OVERRIDE_CHECK_SECONDS = 2`; `run()` calls `check_override()` every 2 s and `tick()` every `poll_interval_seconds`.
  - Log events: `override_shown` (kind, until), `override_ended` (reason: `expired` | `cleared`), `override_invalid` (error_type). `ALLOWED_FIELDS` gains `reason`.

- [ ] **Step 1: Failing tests** in `tests/test_service.py`. Update the `service()` helper to pass `override_path=tmp/OVERRIDE_FILE, panel_file=tmp/PANEL_FILE` (add a `tmp_path` parameter or fixture). `FakePanel.show` records `"show:" + image.extension`-style entries only in the new tests via a new list `shown: list[RenderedImage]` (keep `calls` unchanged for existing tests).

```python
def msg(text="Back at 2", expires=None, shown_until=None):
    return Override("message", text, (255, 136, 0), expires, shown_until, NOW)


async def test_override_wins_over_calendar(cfg, tmp_path):
    write_override(tmp_path / OVERRIDE_FILE, msg())
    panel = FakePanel()
    svc = service(cfg, FakeProvider([meeting(-5, 30)]), panel, tmp_path=tmp_path)
    await svc.tick()
    assert panel.calls == ["show"] and panel.shown[-1].extension == ".png"


async def test_same_override_not_resent(cfg, tmp_path):
    ...
    # write msg, tick, check_override, tick -> calls == ["show"]


async def test_check_override_shows_new_override_without_waiting(cfg, tmp_path):
    ...
    # tick (calendar FREE shown), write msg, check_override -> calls == ["show", "show"]


async def test_expired_override_resends_calendar_and_deletes_file(cfg, tmp_path):
    clock = Clock()
    write_override(tmp_path / OVERRIDE_FILE, msg(expires=NOW + timedelta(minutes=5)))
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel, clock, tmp_path=tmp_path)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=5)
    await svc.check_override()
    assert panel.calls == ["show", "show"] and not (tmp_path / OVERRIDE_FILE).exists()


async def test_cleared_override_resends_calendar(cfg, tmp_path):
    ...
    # write, tick, clear_override, check_override -> calls == ["show", "show"]


async def test_override_outside_hours_shown_then_blank_on_expiry(cfg, tmp_path):
    ...
    # office(cfg), clock at EVENING, override expiring EVENING+5m: tick -> ["show"];
    # clock +5m, check_override -> ["show", "blank"]


async def test_malformed_override_ignored_and_logged_once(cfg, tmp_path, caplog):
    (tmp_path / OVERRIDE_FILE).write_text("{")
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel, tmp_path=tmp_path)
    with caplog.at_level(logging.WARNING):
        await svc.tick()
        await svc.check_override()
        await svc.check_override()
    assert panel.calls == ["show"]  # calendar status
    assert [r.getMessage() for r in caplog.records].count("override_invalid") == 1


async def test_override_survives_restart(cfg, tmp_path):
    ...
    # write msg; a fresh service's first tick shows it (shown[-1] is the message PNG, not FREE)


async def test_resume_after_expiry_shows_calendar(cfg, tmp_path):
    ...
    # write msg expiring NOW+5m, tick, on_suspend, clock NOW+1h, on_resume
    # -> last call "show" of calendar status, file deleted


async def test_forced_busy_shows_typed_end_only(cfg, tmp_path, monkeypatch):
    ...
    # capture render_status args via monkeypatch on service.render_status:
    # Override("busy", "", BUSY, expires=NOW+7h, shown_until=None) -> Status(BUSY, None);
    # with shown_until=NOW+1h -> Status(BUSY, NOW+1h)


async def test_panel_size_recorded_on_first_send(cfg, tmp_path):
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel, tmp_path=tmp_path)
    await svc.tick()
    assert read_panel_size(tmp_path / PANEL_FILE) == (64, 16)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_service.py -q` - Expected: new tests FAIL.

- [ ] **Step 3: Implement.**
  - Keep the current override in `self._override` and the last raw file content (bytes or None) to detect changes; `_load_override(now) -> bool` (changed?) handles: missing -> None; malformed -> log `override_invalid` only when the raw content changed, treat as None; expired -> `clear_override`, log `override_ended` reason `expired`, None; previously active and now missing -> log reason `cleared`.
  - `_tick`: `_load_override(now)` first; if an override is active, show it (unless suspended or equal to `_last_sent`) and set `_off_hours_blanked = False`; return. Otherwise the existing logic.
  - Showing: `busy` -> `render_status(Status(BUSY, ov.shown_until), ...)`; `message` -> `render_message(ov.text, ov.color, ...)`. `MessageTooLong` -> log `override_invalid` (error_type) and fall back to the calendar. `_last_sent` may hold a `Status` or an `Override`.
  - After any successful `resolution()`, write the panel size file once per service lifetime. In `run()`, before the loop, try `resolution()` once (log `panel_unavailable` on `PanelError`) so the size is known even when starting outside active hours.
  - `run()`: loop every `OVERRIDE_CHECK_SECONDS` calling `check_override()`; call `tick()` on the first pass and whenever `poll_interval_seconds` have passed since the last tick (measure with `asyncio.get_running_loop().time()`).
  - `cli._run`: pass `override_path=Path.cwd() / OVERRIDE_FILE`, `panel_file=Path.cwd() / PANEL_FILE`.
  - `logging_setup.ALLOWED_FIELDS` += `"reason"`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` and ruff - Expected: all pass (existing service tests updated only for the new constructor args), clean.

- [ ] **Step 5: Commit** `feat: show overrides ahead of the calendar`

### Task 6: say, busy and clear commands

**Files:**
- Modify: `src/ipixel_busy_light/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: Tasks 1-4 (`parse_duration`, `parse_until`, `parse_color`, `compute_expires`, `write_override`, `read_override`, `clear_override`, `read_panel_size`, `render_message`, `MessageTooLong`, `format_until`).
- Produces: subcommands `say TEXT [--color C] [--for D | --until HH:MM]`, `busy [--for D | --until HH:MM]`, `clear`; `status` prints an active override.

- [ ] **Step 1: Failing tests** in `tests/test_cli.py` (env via the existing `always_env()` plus `MESSAGE_COLOR`; `cli._now` patched to `datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)` = 10:00 New York; write `.panel.json` with `write_panel_size` where needed; cwd is `tmp_path`):

```python
def test_say_writes_override_and_confirms(...):
    assert cli.main(["say", "Back at 2", "--for", "30m"]) == 0
    ov = read_override(tmp_path / OVERRIDE_FILE)
    assert (ov.kind, ov.text, ov.color) == ("message", "Back at 2", (255, 255, 255))
    assert ov.shown_until == datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc)
    assert 'showing "Back at 2" until 10:30' in capsys.readouterr().out

def test_say_color_option(...):            # --color orange -> COLOR_NAMES["orange"]
def test_say_without_panel_size_exits_2(...):   # no .panel.json -> 2, "start the service once", no file
def test_say_too_long_exits_2(...):         # 40-char text -> 2, "too long", no file
def test_say_rejects_non_latin1(...):       # "Back ☕" -> 2, no file
@pytest.mark.parametrize("args", [["--until", "25:00"], ["--until", "2pm"], ["--until", "09:00"],
                                  ["--for", "0m"], ["--for", "5x"], ["--for", "1h", "--until", "14:00"]])
def test_bad_times_exit_2_and_write_nothing(args, ...):   # argparse mutual exclusion also exits 2
def test_busy_without_end_has_no_shown_until(...):  # always-on hours -> expires None, shown_until None
def test_clear_removes_override(...):       # prints "back to the calendar"; second clear prints "no override"
def test_status_shows_override(...):        # after say --until 14:00 -> 'message "Back at 2" until 2:00'
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cli.py -q` - Expected: new tests FAIL.

- [ ] **Step 3: Implement.** argparse: `say` (positional `text`, `--color`), `busy`, both with a mutually exclusive group `--for` / `--until`; `clear`. After config loads: parse and validate everything before writing; any `ValueError` / `MessageTooLong` / missing panel size prints `error: ...` to stderr and returns 2. Times in output use the configured `TIME_FORMAT` via the clock part of `format_until` (factor out `format_clock(dt, tz, fmt) -> str` in `render.py`, used by `format_until`). Confirmation: `showing "<text>" until <typed end>` or `showing BUSY until <typed end>`; with no typed end: `... until the end of active hours (<time>)` or `... until you run clear` when `expires` is None. `status` checks the override first (ignoring malformed or expired files) and prints `message "<text>"[ until <t>]` or `busy (override)[ until <t>]` using `shown_until`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` and ruff - Expected: all pass, clean.

- [ ] **Step 5: Commit** `feat: say, busy and clear commands`

### Task 7: Docs, live check, PR

**Files:**
- Modify: `README.md`, `docs/install-windows.md`, `docs/install-linux.md`

- [ ] **Step 1: README** - new "Messages and overrides" section: the three commands with examples, `--color` names, `--for` / `--until`, when an override ends, the ~28-character scroll limit, `MESSAGE_COLOR`. A "Shortcut" sub-section with:

```bash
# Linux: add to ~/.bashrc
sign() { (cd ~/dev/ipixel-busy-light && .venv/bin/ipixel-busy-light "$@"); }
```
```powershell
# Windows: add to your PowerShell profile (notepad $PROFILE); change the path
function sign { Push-Location "$HOME\ipixel-busy-light"; & .\.venv\Scripts\ipixel-busy-light.exe @args; Pop-Location }
```

Both install guides: one line pointing to that section, and `MESSAGE_COLOR` in the configure step (it is in `.env.example`).

- [ ] **Step 2: Verify** `scripts/check-publishable.sh` prints `OK`; relative links resolve.

- [ ] **Step 3: Commit** `docs: messages, overrides and the sign shortcut`

- [ ] **Step 4: Live check (owner watching).** Add `MESSAGE_COLOR=#FFFFFF` to the live `.env` by appending (never read the file). From the worktree, stop the service, run it from the worktree venv (`.venv/bin/ipixel-busy-light run` in the background with the live `.env` copied by symlink), then: `say "Hi"` (still), `say "Back at 2 - in the garden" --color orange` (scroll), `busy --for 1m` (expires to the calendar status), `clear`. Then stop it and restart the systemd service. Record what the owner saw in the ledger.

- [ ] **Step 5: Push and open a PR into `develop`** with the personal GitHub account (credential helper with `gh auth token --user stephaneminisini`; `GH_TOKEN` from the same for `gh pr create`). Expected: CI green on Linux and Windows.

### Deployment note (after merge)

The live `.env` must contain `MESSAGE_COLOR` before the service restarts on the new code (added in Task 7 Step 4). Pull `develop` in `~/dev/ipixel-busy-light`, `pip install -e .`, restart the service, check the journal.
