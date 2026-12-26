# ipixel-busy-light

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/stephaneminisini)

Turn an iPixel Color LED panel into a calendar-driven busy light: BUSY / FOCUS /
FREE from Reclaim.ai or Google Calendar.

![The panel cycling through FREE, BUSY til 10:30 and FOCUS](docs/media/demo.gif)

| Status | Shown when |
|---|---|
| **BUSY** (with "til 3:30") | a timed meeting with other people that you have not declined is happening now |
| **FOCUS** | a focus-time block is happening now |
| **FREE** | anything else |
| *your message*, or BUSY | you set it by hand with a [command](#messages-and-overrides) |
| *(blank)* | outside your active hours, or status unknown |

The sign follows the scheduled times on your calendar, during the active hours
you set (for example 08:00-17:00, Mon-Fri). It updates the panel only when the
status changes. On Linux it also turns the panel off when the service stops or
the computer goes to sleep.

Calendar source is either [Reclaim.ai](https://reclaim.ai) or Google Calendar.

> Unofficial project, not affiliated with iPixel Color or Reclaim.ai. Panel
> control uses the unofficial [pypixelcolor](https://github.com/lucagoc/pypixelcolor)
> library.

## Hardware

- An iPixel Color BLE LED panel, controlled by the iPixel Color phone app.
  Tested with this [64x16 panel on Amazon](https://www.amazon.com/dp/B0FRN4ZBMS?tag=stephaneminis-20)
  (affiliate link). There is no size setting: the service reads the size the
  panel reports and lays the text out to fit.
- A Linux or Windows 10/11 computer with Bluetooth in range of the panel. It
  must be on for the sign to update. macOS is not supported yet.

As an Amazon Associate I earn from qualifying purchases.

## Install

- [Windows](docs/install-windows.md)
- [Linux](docs/install-linux.md)

## Configure

Every setting lives in `.env`; there are no defaults. `.env.example` lists and
explains each variable. If anything is missing or invalid the program stops
and lists every problem.

Find your panel's address with `ipixel-busy-light scan` (close the iPixel
phone app first); the install guides show the exact command.

### Active hours

The panel shows a status only during active hours and is blank otherwise.

- `ACTIVE_HOURS`: local time in `TIMEZONE`, `HH:MM-HH:MM`, e.g. `08:00-17:00`.
  The end may be `24:00`.
- `ACTIVE_DAYS`: `Mon Tue Wed Thu Fri Sat Sun`, as a list and/or ranges, e.g.
  `Mon-Fri` or `Mon,Wed,Fri`.
- Always on: `ACTIVE_HOURS=00:00-24:00` and `ACTIVE_DAYS=Mon-Sun`.

The panel changes at the next calendar check, so up to `POLL_INTERVAL_SECONDS`
after the hour. If the computer sleeps or shuts down before the hours end, the
panel keeps its last status until the app runs again.

### Windows only

- `LOG_FILE`: where the background app writes its log, e.g.
  `${LOCALAPPDATA}/ipixel-busy-light/busy-light.log`. Leave it out on Linux.

### Mounting

`PANEL_ROTATION` is how far the panel is turned clockwise from its normal
position, seen from the front: `0`, `90`, `180` or `270`. At `90` and `270` the
panel stands on its side, so the letters are stacked top to bottom and the
BUSY end time is left out. Restart the service after changing it.

For the tested panel, whose cable is on the right in its normal position:

| `PANEL_ROTATION` | Cable is on the | Text |
|---|---|---|
| `0` | right | normal |
| `90` | bottom | stacked |
| `180` | left | normal |
| `270` | top | stacked |

Upgrading from an older version: add `PANEL_ROTATION` (use `0` to keep the
panel as it was) and `MESSAGE_COLOR` (e.g. `#FFFFFF`) to `.env` if they are
missing before restarting, or the service refuses to start.

### Reclaim.ai

1. In Reclaim, create an API key in the developer settings.
2. Put it in `RECLAIM_API_KEY` and set `CALENDAR_PROVIDER=reclaim`.
3. Set `RECLAIM_CALENDAR_IDS` to the Reclaim IDs of the calendars to read.
   See [docs/providers.md](docs/providers.md) for how to find them.

Reclaim's API is not officially documented; see `docs/providers.md` for what
this project relies on.

Focus time is Reclaim's own Focus category.

### Google Calendar

1. In your own Google Cloud project, enable the Google Calendar API and create
   an OAuth client of type **Desktop app**. Download its JSON.
2. Set `CALENDAR_PROVIDER=google`, `GOOGLE_OAUTH_CLIENT_FILE` (path to the JSON)
   and `GOOGLE_TOKEN_DIR` (a directory outside the repo).
3. Set `GOOGLE_CALENDARS` to `label:calendar_id` pairs, one label per Google
   account, e.g. `work:primary,side:primary`.
4. Sign in once per label (opens a browser):

   ```bash
   .venv/bin/ipixel-busy-light google-login work     # Linux
   .venv\Scripts\ipixel-busy-light google-login work  # Windows
   ```

A Google Workspace admin may block OAuth apps they have not approved.

Focus time is Google's native Focus time event type, or any event whose title
matches `GOOGLE_FOCUS_TITLE_PATTERN` (useful for focus blocks created by tools
such as Reclaim).

## Messages and overrides

Show something other than the calendar status, from the project folder:

```bash
.venv/bin/ipixel-busy-light say "Back at 2"                        # until active hours end
.venv/bin/ipixel-busy-light say "Lunch" --color orange --for 45m
.venv/bin/ipixel-busy-light say "Recording - do not knock" --until 15:00
.venv/bin/ipixel-busy-light busy --for 1h30m                       # BUSY whatever the calendar says
.venv/bin/ipixel-busy-light clear                                  # back to the calendar
```

On Windows, use `.venv\Scripts\ipixel-busy-light`. The commands only leave a
note for the running service, which updates the panel a few seconds later. A
new message replaces the previous one.

- **Length:** a message that fits is shown still; a longer one scrolls, up to
  about 28 characters on a 64x16 panel (about 20 when it is mounted on its
  side). Longer messages are refused.
- **Characters:** Latin-1 only, so no emoji.
- **Colour:** `--color` takes `#RRGGBB` (in quotes, because of the `#`) or
  `red`, `green`, `blue`, `yellow`, `orange`, `purple`, `pink`, `cyan` or
  `white`. Without it, `MESSAGE_COLOR` from `.env` is used.
- **End:** `--for` takes `30m`, `2h` or `1h30m`; `--until` takes a 24-hour time
  later today. Even without them, an override ends by itself when your active
  hours next end, or next start if you set it outside them, so a forgotten
  message is not there the next day. With always-on hours it stays until
  `clear`.

The service must have reached the panel at least once before you can use `say`,
because it needs the panel's size.

### Shortcut

Linux: add this to `~/.bashrc` (change the path if you cloned somewhere else),
then open a new terminal:

```bash
sign() { (cd ~/dev/ipixel-busy-light && .venv/bin/ipixel-busy-light "$@"); }
```

Windows: run `notepad $PROFILE`, add this with the path to your folder, then
open a new PowerShell window:

```powershell
function sign { Push-Location "$HOME\ipixel-busy-light"; & .\.venv\Scripts\ipixel-busy-light.exe @args; Pop-Location }
```

Now `sign say "Back at 2"`, `sign busy --for 1h` and `sign clear` work from
anywhere.

## Troubleshooting

- **Panel does not update:** the panel accepts one Bluetooth connection at a
  time. Close the iPixel phone app. The service connects only while sending.
- **Weak signal:** move the panel closer to the computer; sends take a few
  seconds even when the signal is good.
- **Calendar errors:** the service retries every poll. The panel keeps its last
  status, except that a BUSY whose end time has passed is turned off ("status
  unknown") until the calendar can be read again. For Google, an expired sign-in says which `google-login` command
  to run.

## Privacy

- Only the calendars listed in `.env` are read.
- Event titles are used only to recognise Google focus blocks and are never
  stored or logged. Attendees are reduced to "someone else is invited" and
  "I declined".
- Logs (JSON lines: the systemd journal on Linux, `LOG_FILE` on Windows)
  contain only the status, its end time, and error types. The text of your own
  messages is never logged; the current one is kept in `.override.json` in the
  project folder until it ends.
- `scripts/check-publishable.sh` checks the repository for personal data before
  you publish a fork.

## Development

```bash
.venv/bin/pip install -e ".[google,dev]"
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Design and plan: [docs/design](docs/design), [docs/plans](docs/plans).

## Support

If this project is useful to you, you can [buy me a coffee](https://buymeacoffee.com/stephaneminisini).

## Credits

- [pypixelcolor](https://github.com/lucagoc/pypixelcolor) (MIT) for panel control.
- Text is drawn with Pillow's built-in bitmap font.

## License

MIT, see [LICENSE](LICENSE).
