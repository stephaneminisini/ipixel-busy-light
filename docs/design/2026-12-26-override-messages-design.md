# Override Messages - Design

Status: Draft

## Intent

The owner sometimes wants the panel to show something other than what the
calendar says: a custom message ("Back at 2", "Recording - do not knock") or
simply BUSY while the calendar says FREE. They set it from a command (which
they will shorten with a shell alias), and a long message scrolls.

## Goals

- `ipixel-busy-light say TEXT [--color C] [--for D | --until HH:MM]` shows a
  message; `busy [--for D | --until HH:MM]` forces BUSY; `clear` returns to
  the calendar.
- A message that fits on the panel is shown still; a longer one scrolls.
- The scroll respects `PANEL_ROTATION` and uses the same lettering as BUSY /
  FOCUS / FREE.
- The panel reacts within a few seconds of the command (plus Bluetooth send
  time: 3-4 s for a still image, up to about 7 s for the longest scroll).
- Works the same on Linux and Windows.
- README shows a ready-made shell function (Linux) and PowerShell function
  (Windows) so the owner can type `sign say "Back at 2"`.

## Non-goals

- Setting overrides from the calendar, a phone, or over the network.
- A queue or schedule of messages; there is one override at a time.
- Emoji or characters outside Latin-1 (the font cannot draw them).
- Showing the message text in logs.

## Anti-goals

- A forgotten override must not come back the next working day.
- The command must never talk to the panel directly (the panel accepts one
  Bluetooth connection; the service owns it).
- No new required setting beyond `MESSAGE_COLOR`; no default values.

## Approaches considered

How the command reaches the running service:

1. **Override file watched by the service (chosen by owner).** The command
   writes a small JSON file next to `.env`; the service checks it every 2
   seconds. Cross-platform, no new settings, survives a service restart.
2. Local network connection to the service. Instant, but needs a port
   setting, access protection and more code, for about 1-2 s of gain.
3. Sending a signal to the service. Rejected: does not work on Windows.

How a long message scrolls:

1. **The app renders the scroll as an animated GIF (chosen).** Same font as
   the statuses, rotated for the mount. Measured on the real panel (64x16).
2. The panel's own text scrolling (pypixelcolor `send_text`). Rejected: the
   panel draws text in its own orientation and font, so it is upside down at
   `PANEL_ROTATION=180` (the owner's planned mount) and sideways at 90/270.

## Measured on the real panel (2026-12-26)

Scroll: text enters from the right edge, moves 2 px every 130 ms, leaves on
the left, then loops. The owner approved this speed.

| Message | Frames | GIF bytes (ours) | Result |
|---|---|---|---|
| 11 chars | 66 | 7,735 | scrolls |
| 20 chars | 89 | 11,324 | scrolls |
| 28 chars | 113 | 15,666 | scrolls fully |
| 32 chars | 126 | 17,838 | froze on the first word |

Send time was 5-7 s for these sizes. Limit: refuse a scrolling message whose
GIF (as the app encodes it) is over **16,000 bytes** (about 28 characters).

## Behaviour

### Commands

- `say TEXT`: TEXT must be non-empty and Latin-1. `--color` accepts
  `#RRGGBB`, `RRGGBB`, or one of `red green blue yellow orange purple pink
  cyan white`; without it, `MESSAGE_COLOR` (new required setting, `#RRGGBB`)
  is used.
- `busy`: shows BUSY in `BUSY_COLOR`; when the owner typed `--for`/`--until`
  it shows `til <that time>` under it like a calendar BUSY, otherwise BUSY
  alone. The automatic end of active hours is never shown on the panel
  (review call).
- `--for` takes `30m`, `2h`, `1h30m`; `--until` takes `HH:MM` (local time in
  `TIMEZONE`, today; a time already passed is an error). They are mutually
  exclusive; both are optional.
- `clear`: removes the override; prints a note if there was none.
- The confirmation line names the typed end, if any, and the automatic end,
  e.g. `showing "Back at 2" until 14:00` or `showing BUSY until the end of
  active hours (17:00)`.
- All three load `.env` from the working directory like the other commands,
  write the result, print one line saying what will show and until when, and
  exit 0. Bad input exits 2 with a clear message and writes nothing.
- `say` checks the length before writing: it needs the panel size, which the
  service records (see below). If the service has never connected, `say`
  exits 2 with "start the service once so the panel size is known".
- `status` prints the override when one is active, e.g.
  `message "Back at 2" until 14:00` or `busy (override) until 14:00`,
  otherwise today's output.

### When an override ends

At the earliest of: its `--for`/`--until` time, `clear`, or the next change of
active hours after it was set (the end of hours if set during them, the start
of hours if set outside them). With always-on hours (`00:00-24:00`,
`Mon-Sun`) only the first two apply. The command computes this single
`expires` instant when writing the file.

### Service

- Override file: `.override.json` in the working directory (next to `.env`),
  written atomically (temp file + replace). Fields: kind (`message`|`busy`),
  text, color (RGB), expires (ISO instant or null: the earliest end, used to
  clear it), shown_until (ISO instant or null: only the end the owner typed,
  used for `til` and in `status`), set_at.
- Panel size file: `.panel.json` in the working directory, written by the
  service after it first reads the panel's size: width, height.
- Both files are git-ignored.
- A watcher in the service reads the override file every 2 seconds; on any
  change (new, changed, removed, expired) it re-evaluates at once instead of
  waiting for the next calendar poll.
- While an override is active it is shown regardless of calendar status and
  active hours; the calendar is still polled but not sent. When it ends, the
  current calendar status is sent (or the panel blanks if outside active
  hours), and an expired file is deleted.
- An unreadable or malformed override file is logged (`override_invalid`) and
  ignored, never crashing the service.
- Send-only-on-change still holds: the same override is not re-sent.
- Linux sleep: blank on suspend as today; on resume, re-evaluate (a still-valid
  override shows again).
- Logs: `override_shown` (kind, until), `override_ended` (reason); never the
  text.

### Rendering

- A message is shown still, centred on one line at the largest integer scale,
  when it fits the panel width at scale 1; otherwise it scrolls as above.
- Rotation 0/180: horizontal scroll, image turned as for statuses.
- Rotation 90/270 (panel on its side, letters stacked): the stacked letters
  scroll upward from the bottom, same speed and size limit (builder call on
  exact framing, same 16,000-byte limit).

## Testing

- Unit: duration and `--until` parsing; colour parsing; expiry computation
  across active-hour boundaries (inside, outside, always-on, across
  midnight); override file round-trip and malformed file; size limit
  (accept at limit, refuse over it); still vs scroll decision; GIF frame count
  and timing; rotation applied to every frame.
- Service: override wins over calendar; ends at expiry and resends status;
  outside-hours override shown then blank on expiry; same override not
  re-sent; malformed file ignored; watcher notices change within one cycle
  (fake clock / injected interval).
- CLI: each command's output and exit codes; `say` without `.panel.json`;
  `status` with an override.
- Live: owner checks a still message, a scrolling one, `busy --for 1m` expiry
  and `clear` on the real panel.

## Left to the builder

- Module layout (e.g. `override.py` for the file and expiry logic).
- The exact still-vs-scroll fit rule beyond "fits at scale 1".
- Framing of the vertical scroll at 90/270.
