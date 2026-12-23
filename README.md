# ipixel-busy-light

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/stephaneminisini)

Turn an iPixel Color LED panel into a calendar-driven busy light: BUSY / FOCUS /
FREE from Reclaim.ai or Google Calendar.

| Status | Shown when |
|---|---|
| **BUSY** (with "til 3:30") | a timed meeting with other people that you have not declined is happening now |
| **FOCUS** | a focus-time block is happening now |
| **FREE** | anything else |

The sign follows the scheduled times on your calendar. It updates the panel
only when the status changes, turns the panel off when the service stops or
the computer goes to sleep, and comes back when it starts or wakes. A blank
panel means "status unknown".

Calendar source is either [Reclaim.ai](https://reclaim.ai) or Google Calendar.

> Unofficial project, not affiliated with iPixel Color or Reclaim.ai. Panel
> control uses the unofficial [pypixelcolor](https://github.com/lucagoc/pypixelcolor)
> library.

## Hardware

- An iPixel Color BLE LED panel, controlled by the iPixel Color phone app.
  Tested with this [64x16 panel on Amazon](https://www.amazon.com/dp/B0FRN4ZBMS?tag=stephaneminis-20)
  (affiliate link). There is no size setting: the service reads the size the
  panel reports and lays the text out to fit.
- A Linux computer with Bluetooth (BlueZ) in range of the panel. It must be on
  for the sign to update.

As an Amazon Associate I earn from qualifying purchases.

## Install

```bash
git clone https://github.com/stephaneminisini/ipixel-busy-light.git ~/dev/ipixel-busy-light
cd ~/dev/ipixel-busy-light
python3 -m venv .venv
.venv/bin/pip install -e .            # Reclaim only
.venv/bin/pip install -e ".[google]"  # with Google Calendar support
cp .env.example .env && chmod 600 .env
```

## Configure

Every setting lives in `.env`; there are no defaults. `.env.example` lists and
explains each variable. If anything is missing or invalid the program stops
and lists every problem.

Find your panel's address (close the iPixel phone app first):

```bash
bluetoothctl devices | grep LED_BLE
```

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

Upgrading from a version without `PANEL_ROTATION`: add it to `.env` (use `0`
to keep the panel as it was) before restarting, or the service refuses to
start.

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
   .venv/bin/ipixel-busy-light google-login work
   ```

A Google Workspace admin may block OAuth apps they have not approved.

Focus time is Google's native Focus time event type, or any event whose title
matches `GOOGLE_FOCUS_TITLE_PATTERN` (useful for focus blocks created by tools
such as Reclaim).

## Run

```bash
.venv/bin/ipixel-busy-light status   # print the current status, panel untouched
.venv/bin/ipixel-busy-light run      # run in the foreground; Ctrl-C blanks the panel
```

### As a service

```bash
cp systemd/ipixel-busy-light.service ~/.config/systemd/user/
# edit WorkingDirectory and ExecStart if you cloned somewhere else
systemctl --user daemon-reload
systemctl --user enable --now ipixel-busy-light
journalctl --user -u ipixel-busy-light -f
```

To keep it running while you are logged out: `loginctl enable-linger $USER`.

### Blanking before sleep

Before the computer sleeps, the service turns the panel off. Linux waits at
most `InhibitDelayMaxSec` (default 5 seconds) for that, and a Bluetooth update
can take about as long. To give it more time:

```bash
sudo mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nInhibitDelayMaxSec=15\n' | sudo tee /etc/systemd/logind.conf.d/ipixel-busy-light.conf
sudo systemctl restart systemd-logind   # or reboot; restarting logind may end your desktop session
```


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
- Logs (JSON lines on stderr, captured by the journal) contain only the status,
  its end time, and error types.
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
