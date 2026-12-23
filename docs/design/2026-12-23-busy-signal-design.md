# Calendar Status Sign for iPixel LED Panels - Design

Date: 2026-12-23
Status: Implemented

## Intent

Turn an iPixel Color BLE LED matrix panel into an automatic availability
sign driven by the user's work calendars:

- **BUSY** during a scheduled meeting with other participants.
- **FOCUS** during focus time.
- **FREE** otherwise.

Developed and tested with a 64x16 panel and two work calendars on two
Google Workspace accounts, with Reclaim.ai on top. The project is a
**public repository**, so it must work for anyone and contain no
personal data or secrets.

The sign follows the **scheduled** time of events, not actual call
presence (decided).

## Goals

- State changes within about one poll interval of a meeting or focus
  block starting or ending, with no manual action.
- Calendar source selectable per install: **Reclaim.ai** or **Google
  Calendar**.
- Every key, ID, address, and tunable lives in a `.env` file. The code
  has **no default values**: a missing or invalid variable stops the
  program at startup with a message listing every problem.
- Runs unattended on a Linux desktop as a systemd user service and
  survives reboots, Bluetooth drops, and calendar API errors.
- Safe to publish: nothing personal or secret is ever committed.

## Non-goals

- Detecting real call presence (mic/camera, Meet join).
- Manual override commands, a UI, or multiple panels.
- Calendar sources other than Reclaim and Google.
- Non-Linux service setup (the Python code itself should stay portable).

## Anti-goals

- Showing BUSY for declined meetings or for all-day / "free" events: a
  sign that lies is worse than none.
- Logging or storing event titles, descriptions, or attendees. Only
  calendars listed in `.env` are ever read.
- Holding the BLE connection open: the iPixel phone app must be able to
  connect between updates.
- Any secret, calendar ID, email, device address, or real calendar data
  in the repository, including docs, tests, fixtures, and commit history.

## Constraints

- **Panel:** iPixel Color BLE panels (tested with 64x16; one
  connection at a time). Controlled with
  `pypixelcolor` (MIT, unofficial; 0.5.0 tested). It reports the panel's
  width and height via `get_device_info()` after `connect()`, which
  returns None. It supports `send_image` (images and GIFs into a save
  slot), `send_text`, `show_slot`, `set_brightness`, `set_power`.
  Rendering must adapt to the reported resolution.
- **Reclaim.ai:** REST API at `https://api.app.reclaim.ai`, personal API
  key as a bearer token. Unofficial and community-documented; the events
  endpoint must be verified first. Reclaim covers every calendar the user
  has connected to it with one key and tags events (`FOCUS`, `EXTERNAL`,
  `ONE_ON_ONE`, Reclaim buffers).
- **Google Calendar:** official API. Each Google account needs its own
  OAuth consent and token; users supply their own OAuth client (from
  their own Google Cloud project) because a public repo cannot ship one.
  A Workspace admin may block unapproved apps. Focus time is either
  Google's native focus-time event type or, for Reclaim-created focus
  blocks, recognisable only by title.
- Python 3.9+ (pypixelcolor's floor).
- The host must be on and in BLE range for the sign to update.

## Approaches considered

1. **Reclaim API.** One key covers all calendars and Reclaim already
   classifies focus time. Unofficial, may change.
2. **Google Calendar API.** Official and stable; per-account OAuth; focus
   detection by event type or title pattern.
3. **Rejected:** private ICS feeds (can lag hours, often disabled by
   admins).

**Decided:** support both 1 and 2 behind one calendar-provider
interface, chosen by `.env`. Each provider turns raw events into the same
neutral event shape; the state rules are written once against that shape.

## Decided behaviour

### State rules (evaluated at "now", over configured calendars only)

- **BUSY** if any current event is timed (not all-day), not marked free,
  has at least one attendee other than the user, and the user has not
  declined it (accepted, tentative, and no response all count).
- Else **FOCUS** if any current event is focus time (Reclaim `FOCUS`
  category, or for Google the native focus-time type or a title matching
  the configured pattern) and is not marked free.
- Else **FREE**.

Precedence: BUSY > FOCUS > FREE.

### Display

- BUSY: the BUSY text in the BUSY colour, plus "til <time>", as a
  static image (no pulse; decided after seeing it on the panel). The time is the end of the whole continuous run of BUSY
  events (overlapping or separated by at most the configured gap), i.e.
  when the user is actually next free.
- FOCUS and FREE: their text in their colour, enlarged by the largest
  whole factor that fits the panel (single-size text was too small to
  read; decided after seeing it on the panel).
- Layout adapts to the panel resolution reported by the device.

### Runtime

- A long-running process run as a systemd user service polls the
  configured provider every poll interval.
- It sends to the panel **only when the displayed content changes**
  (state change, or the BUSY "til" time changes); it never re-sends an
  unchanged status, so changes made from the phone app stick until the
  next status change (decided).
- It connects to the panel only to send an update, then disconnects.
- **Blank when not vouching (decided):** on service stop (SIGTERM) and
  before the host suspends, it turns the panel display off, so a blank
  panel means "status unknown". On start and on resume it re-reads the
  calendar and sends the current status. Known gap: a crash, power loss,
  or the panel being out of range at that moment cannot blank it.
- While the calendar is unreachable the panel keeps its last status,
  except that a BUSY whose end time has passed is blanked ("status
  unknown") until the calendar can be read again.
- Unexpected errors are logged and never stop the loop.
- Logs are structured and go to the journal; never the API key, tokens,
  or event content.

## Configuration (`.env`)

All variables are required unless marked "provider only", in which case
they are required when that provider is selected. No variable has a
default in code. The repo ships `.env.example` with every variable,
placeholder values, and a comment per variable; `.env` itself is
git-ignored.

| Variable | Meaning |
|---|---|
| `CALENDAR_PROVIDER` | `reclaim` or `google` |
| `PANEL_BLE_ADDRESS` | Panel Bluetooth MAC address |
| `PANEL_BRIGHTNESS` | Panel brightness level |
| `TIMEZONE` | IANA timezone for displayed times |
| `TIME_FORMAT` | `12h` or `24h` |
| `POLL_INTERVAL_SECONDS` | How often to check the calendar |
| `BUSY_MERGE_GAP_MINUTES` | Max gap that still joins meetings into one run for "til" |
| `BUSY_TEXT`, `FOCUS_TEXT`, `FREE_TEXT` | Words shown on the panel (Latin-1 only; the panel font's range) |
| `BUSY_COLOR`, `FOCUS_COLOR`, `FREE_COLOR` | Hex colours, e.g. red, purple, green |
| `LOG_LEVEL` | Logging level |
| `RECLAIM_API_KEY` | Reclaim only: personal API key |
| `RECLAIM_CALENDAR_IDS` | Reclaim only: comma-separated Reclaim calendar IDs to read |
| `GOOGLE_OAUTH_CLIENT_FILE` | Google only: path to the user's OAuth client JSON |
| `GOOGLE_TOKEN_DIR` | Google only: directory for per-account tokens (outside the repo) |
| `GOOGLE_CALENDARS` | Google only: comma-separated `account_label:calendar_id` pairs |
| `GOOGLE_FOCUS_TITLE_PATTERN` | Google only: regex marking focus blocks by title |

Google accounts are
authorised once per label with a one-off login command that stores the
token in `GOOGLE_TOKEN_DIR`.

## Publishing rules

- `.gitignore` covers `.env`, token directories, and OAuth client files.
- Tests and fixtures use synthetic events, addresses, and IDs only.
- README covers: hardware, install, creating the Reclaim key or Google
  OAuth client, `.env` setup, the Google login step, and the systemd
  unit. It credits `pypixelcolor` and states the project is unofficial.
- License: MIT (matches `pypixelcolor`).

## Left to the builder

- Verifying the Reclaim events endpoint and fields (category,
  transparency, attendees, own response, all-day) with a real key, first.
  If a field the rules need is missing or unreliable, stop and report
  back; do not loosen the rules.
- Rendering details (font, layout per resolution),
  slot strategy, and upload timing.
- Retry and backoff for BLE and API failures, and what the panel shows
  while the calendar API is unreachable.
- How "display off" is done (power off vs clear) and how suspend is
  detected (e.g. a logind sleep inhibitor).
- `.env` loading mechanism, module layout, tests (pure state function,
  mocked providers and BLE), packaging, and the systemd unit file.
